"""Explicit local media I/O for the CLI. Check containers, not decoded pixels or sound."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import struct
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from jiang_theatre.asset_pack.contracts import AssetPack, CardId
from jiang_theatre.production.media import (
    MEDIA_KINDS,
    MediaEntry,
    MediaKind,
    MediaManifest,
    validate_media_path,
    verify_manifest,
)

_MAX_FILE = 32 * 1024 * 1024
_MAX_TOTAL = 512 * 1024 * 1024
_MAX_DIRECTORY_ENTRIES = 100_000
_MAX_CHUNKS = 65_536
_CARD_ID = TypeAdapter(CardId)
_JPEG_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
_PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("媒体格式不支持、文件头错误或文件结构不完整")


def _dimensions(width: int, height: int) -> None:
    _require(0 < width <= 16_384 and 0 < height <= 16_384 and width * height <= 64_000_000)


def _png(data: bytes) -> None:
    _require(data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"))
    width, height, depth, color, compression, filtering, interlace = struct.unpack_from(
        ">IIBBBBB", data, 16
    )
    _dimensions(width, height)
    _require(
        depth in _PNG_DEPTHS.get(color, ()) and compression == filtering == 0 and interlace <= 1
    )

    view = memoryview(data)
    pos = 8
    palette = started = ended = False
    compressed = 0
    header = b""
    for _ in range(_MAX_CHUNKS):
        size, tag = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + size
        _require(end + 4 <= len(data) and tag.isalpha() and tag[2:3].isupper())
        _require(zlib.crc32(view[pos + 4 : end]) == struct.unpack_from(">I", data, end)[0])
        if tag == b"IHDR":
            _require(pos == 8)
        elif tag == b"PLTE":
            _require(not palette and not started and color not in (0, 4))
            _require(0 < size <= 768 and size % 3 == 0 and (color != 3 or size <= 3 << depth))
            palette = True
        elif tag == b"IDAT":
            _require(not ended and (color != 3 or palette))
            started = True
            compressed += size
            if len(header) < 2:
                header += bytes(view[pos + 8 : end][: 2 - len(header)])
        elif tag == b"IEND":
            _require(size == 0 and end + 4 == len(data) and compressed >= 8)
            # Check the zlib envelope only; never inflate untrusted image data.
            _require(header[0] & 15 == 8 and header[0] < 128 and not header[1] & 32)
            _require(int.from_bytes(header, "big") % 31 == 0)
            return
        else:
            _require(tag[:1].islower())
            ended = started
        pos = end + 4
    raise ValueError("PNG 数据块过多")


def _jpeg(data: bytes) -> None:
    _require(data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"))
    pos = 2
    components = 0
    scanned = False
    for _ in range(_MAX_CHUNKS):
        _require(data.startswith(b"\xff", pos))
        while data.startswith(b"\xff", pos):
            pos += 1
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            _require(scanned and pos == len(data))
            return
        size = struct.unpack_from(">H", data, pos)[0]
        end = pos + size
        _require(size >= 2 and end <= len(data))
        if marker in (0xC0, 0xC1, 0xC2):
            _require(not components and size >= 8)
            bits, height, width, components = struct.unpack_from(">BHHB", data, pos + 2)
            _dimensions(width, height)
            _require(bits in (8, 12) and 1 <= components <= 4 and size == 8 + 3 * components)
        elif marker == 0xDA:
            _require(size >= 6 and 1 <= data[pos + 2] <= components)
            _require(size == 6 + 2 * data[pos + 2])
            # Stuffed FF00 and restart markers are part of the entropy stream.
            next_marker = _JPEG_MARKER.search(data, end)
            if next_marker is None or next_marker.start() == end:
                raise ValueError("JPEG 扫描数据不完整")
            end = next_marker.start()
            scanned = True
        else:
            _require(marker in (0xC4, 0xDB, 0xDD, 0xFE) or 0xE0 <= marker <= 0xEF)
        pos = end
    raise ValueError("JPEG 数据段过多")


def _riff(data: bytes, form: bytes) -> Iterator[tuple[bytes, memoryview]]:
    magic, length, kind = struct.unpack_from("<4sI4s", data)
    _require(magic == b"RIFF" and length + 8 == len(data) and kind == form)
    view = memoryview(data)
    pos = 12
    for _ in range(_MAX_CHUNKS):
        tag, size = struct.unpack_from("<4sI", data, pos)
        end = pos + 8 + size
        _require(end <= len(data) and (not size % 2 or data[end : end + 1] == b"\x00"))
        yield tag, view[pos + 8 : end]
        pos = end + size % 2
        if pos == len(data):
            return
    raise ValueError("RIFF 数据块过多")


def _wav(data: bytes) -> None:
    alignment = 0
    samples = False
    for tag, chunk in _riff(data, b"WAVE"):
        if tag == b"fmt ":
            _require(not alignment and len(chunk) in (16, 18) and not any(chunk[16:]))
            codec, channels, rate, byte_rate, alignment, bits = struct.unpack_from("<HHIIHH", chunk)
            _require(codec == 1 and channels in (1, 2) and 8_000 <= rate <= 192_000)
            _require(bits in (8, 16, 24, 32) and alignment == channels * bits // 8)
            _require(byte_rate == rate * alignment)
        elif tag == b"data":
            _require(
                not samples and alignment > 0 and len(chunk) > 0 and len(chunk) % alignment == 0
            )
            samples = True
    _require(samples)


def _webp(data: bytes) -> None:
    canvas = None
    image = None
    for index, (tag, chunk) in enumerate(_riff(data, b"WEBP")):
        if tag == b"VP8X":
            _require(
                index == 0 and len(chunk) == 10 and not chunk[0] & 0xC3 and not any(chunk[1:4])
            )
            canvas = (
                1 + int.from_bytes(chunk[4:7], "little"),
                1 + int.from_bytes(chunk[7:], "little"),
            )
        elif tag == b"VP8 ":
            _require(image is None and len(chunk) > 10 and bytes(chunk[3:6]) == b"\x9d\x01\x2a")
            frame = int.from_bytes(chunk[:3], "little")
            _require(not frame & 1 and 0 < frame >> 5 <= len(chunk) - 10)
            w, h = struct.unpack_from("<HH", chunk, 6)
            image = (w & 0x3FFF, h & 0x3FFF)
        elif tag == b"VP8L":
            _require(image is None and len(chunk) > 5 and chunk[0] == 0x2F and chunk[4] < 32)
            bits = int.from_bytes(chunk[1:5], "little")
            image = (1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF))
        else:
            _require(tag not in (b"ANIM", b"ANMF") and index > 0)
    if image is None or (canvas is not None and canvas != image):
        raise ValueError("WebP 缺少静态图像或尺寸不一致")
    _dimensions(*image)


_CHECKS = {"png": _png, "jpg": _jpeg, "jpeg": _jpeg, "webp": _webp, "wav": _wav}


@contextmanager
def _safe_errors() -> Iterator[None]:
    try:
        yield
    except (OSError, UnicodeError):
        raise ValueError("媒体目录或文件不存在或不可读") from None
    except struct.error:
        raise ValueError("媒体文件头或数据块不完整") from None


def _stat(path: Path, *, directory: bool) -> os.stat_result:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("媒体目录及文件不允许链接或重解析点")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("媒体目录无效")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("媒体必须是非链接的普通文件")
    return info


def _root(root: Path) -> Path:
    if not isinstance(root, Path) or str(root).startswith(("\\\\", "//")) or "\0" in str(root):
        raise ValueError("须显式指定本地媒体目录")
    base = root.absolute()
    for parent in reversed(base.parents):
        _stat(parent, directory=True)
    _stat(base, directory=True)
    return base


def _opener(path: str, flags: int) -> int:
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


def _inspect(
    base: Path, relative: str, remaining: int, expected: int | None = None
) -> tuple[int, str]:
    *parents, name = relative.split("/")
    for part in parents:
        base /= part
        _stat(base, directory=True)
    path = base / name
    info = _stat(path, directory=False)
    if not 0 < info.st_size <= min(_MAX_FILE, remaining):
        raise ValueError("媒体为空、单文件超过 32 MiB 或合计超过 512 MiB")
    if expected is not None and info.st_size != expected:
        raise ValueError("媒体文件大小与清单不符")
    with open(path, "rb", opener=_opener) as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("媒体文件已被替换")
        data = stream.read(info.st_size + 1)
        if len(data) != info.st_size or os.fstat(stream.fileno()).st_mtime_ns != info.st_mtime_ns:
            raise ValueError("读取期间媒体文件已改变")
    _CHECKS[name.rpartition(".")[2].lower()](data)
    return len(data), hashlib.sha256(data).hexdigest()


def scan_media(pack: AssetPack, root: Path) -> MediaManifest:
    """Index only top-level <card.id>.<extension> files. An empty directory is valid."""
    cards = {card.id: card for card in pack.cards}
    entries: list[MediaEntry] = []
    remaining = _MAX_TOTAL
    with _safe_errors():
        base = _root(root)
        with os.scandir(base) as files:
            for index, file in enumerate(files):
                if index >= _MAX_DIRECTORY_ENTRIES:
                    raise ValueError("媒体目录条目过多")
                stem, _, extension = file.name.rpartition(".")
                kind = MEDIA_KINDS.get(extension.lower())
                if kind is None:
                    continue
                card = cards.get(stem)
                if card is None:
                    try:
                        _CARD_ID.validate_python(stem.lower())
                    except ValidationError:
                        continue
                    raise ValueError("媒体文件对应未知资产卡")
                if kind == "audio" and card.kind != "character":
                    raise ValueError("只有人物身份卡可绑定参考音频")
                size, sha256 = _inspect(base, file.name, remaining)
                remaining -= size
                entries.append(
                    MediaEntry(
                        card_id=card.id,
                        revision=card.revision,
                        kind=kind,
                        path=file.name,
                        sha256=sha256,
                        size=size,
                    )
                )
    return MediaManifest(
        kind="jiang-theatre-production-media",
        schema_version="1.0",
        pack_digest=pack.fingerprint(),
        entries=tuple(sorted(entries, key=lambda entry: entry.path)),
    )


def verify_media(pack: AssetPack, manifest: MediaManifest, root: Path) -> None:
    """Recheck an explicit manifest under an explicit local root, never from a JSON root."""
    verify_manifest(pack, manifest)
    verify_files(manifest.entries, root)


def inspect_take(
    pack: AssetPack, card_id: str, kind: MediaKind, relative: str, root: Path
) -> MediaEntry:
    """Read one selected alternate after lexical, type and card checks."""
    card = next((c for c in pack.cards if c.id == card_id), None)
    if not card or (kind == "audio" and card.kind != "character"):
        raise ValueError("媒体类型或目标卡不匹配")
    validate_media_path(relative, kind)
    with _safe_errors():
        size, checksum = _inspect(_root(root), relative, _MAX_FILE)
    return MediaEntry(
        card_id=card_id,
        revision=card.revision,
        kind=kind,
        path=relative,
        size=size,
        sha256=checksum,
    )


def verify_files(entries: tuple[MediaEntry, ...], root: Path) -> None:
    """Byte checks for already bound entries, including distinct local takes of one card."""
    remaining = _MAX_TOTAL
    with _safe_errors():
        base = _root(root)
        for item in entries:
            entry = MediaEntry.model_validate(item)
            size, sha256 = _inspect(base, entry.path, remaining, entry.size)
            if sha256 != entry.sha256:
                raise ValueError("媒体文件摘要与清单不符")
            remaining -= size
