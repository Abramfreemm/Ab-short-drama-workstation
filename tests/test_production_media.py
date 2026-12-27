"""Temporary byte fixtures only; no image/audio libraries or external processes."""

import hashlib
import json
import struct
import sys
import zlib
from importlib import import_module
from pathlib import Path

import pytest

from jiang_theatre import production_files
from jiang_theatre.asset_pack.contracts import AssetPack
from jiang_theatre.asset_pack.engine import build_asset_pack
from jiang_theatre.production.media import MediaEntry, MediaManifest, verify_manifest
from jiang_theatre.production_files import scan_media, verify_media

_PERSON = "character.c1.1"
_SCENE = "scene.s1.v1"


@pytest.fixture(scope="module")
def pack() -> AssetPack:
    return build_asset_pack("外 站台 日\n人物：小林\n小林：到了。")


def _chunk(tag: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))


def _png(width: int = 1, depth: int = 8) -> bytes:
    header = struct.pack(">IIBBBBB", width, 1, depth, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(b"\0\0"))
        + _chunk(b"IEND", b"")
    )


def _riff(form: bytes, *chunks: tuple[bytes, bytes]) -> bytes:
    payload = form + b"".join(
        tag + struct.pack("<I", len(body)) + body + b"\0" * (len(body) % 2) for tag, body in chunks
    )
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


_PCM = struct.pack("<HHIIHH", 1, 1, 16000, 32000, 2, 16)
_WAV = _riff(b"WAVE", (b"fmt ", _PCM), (b"data", b"\0\0"))
_JPEG = bytes.fromhex("ffd8 ffc0 000b 08 0001 0001 01 011100 ffda 0008 01 0100 003f00 00 ffd9")
_WEBP = _riff(b"WEBP", (b"VP8L", b"/\x00\x00\x00\x00\x00"))
_LOSSY = _riff(b"WEBP", (b"VP8 ", bytes.fromhex("300000 9d012a 0100 0100 00 00")))


def _entry(path: str = "场景/站台.png", data: bytes = _png()) -> MediaEntry:
    return MediaEntry(
        card_id=_SCENE,
        revision=1,
        kind="image",
        path=path,
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )


def _manifest(pack: AssetPack, *entries: MediaEntry) -> MediaManifest:
    return MediaManifest(
        kind="jiang-theatre-production-media",
        schema_version="1.0",
        pack_digest=pack.fingerprint(),
        entries=entries,
    )


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/a.png",
        "//host/a.png",
        r"\\host\a.png",
        "D:/a.png",
        "D:a.png",
        "file:///a.png",
        "https://host/a.png",
        "dir/a:alt.png",
        "./a.png",
        "x/../a.png",
        "../a.png",
        "a//b.png",
        r"a\b.png",
        "a.png/",
        "x./a.png",
        "x /a.png",
        "a.png.",
        "a.png ",
        "NUL.png",
        "con .png",
        "Lpt³.txt/站台.png",
        "COM1.png",
        "conin$/a.png",
        "a\x00.png",
        "a\t.png",
        "a\n.png",
        "a\u202e.png",
        "a?.png",
        "*.png",
        "x|y.png",
        "a.wav",
        "a.gif",
        "a",
        "a" * 256 + ".png",
    ],
)
def test_portable_paths(path: str) -> None:
    with pytest.raises(ValueError) as error:
        _entry(path)
    assert "host" not in str(error.value)


def test_no_io_roundtrip_and_strict_versions(
    pack: AssetPack, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        pytest.fail("pure model validation accessed a file")

    monkeypatch.setattr(Path, "stat", fail)
    monkeypatch.setattr(Path, "open", fail)
    manifest = _manifest(pack, _entry("中文 名/站台.PNG"))
    payload = json.loads(manifest.model_dump_json(exclude_none=True))
    assert MediaManifest.model_validate(payload) == manifest
    verify_manifest(pack, manifest)
    for update in ({"schema_version": 1.0}, {"schema_version": "1.1"}, {"root": "私人目录"}):
        with pytest.raises(ValueError) as error:
            MediaManifest.model_validate(payload | update)
        assert "私人目录" not in str(error.value)
    for field in ({"revision": "1"}, {"revision": True}, {"size": 0}, {"sha256": "a" * 63}):
        with pytest.raises(ValueError):
            MediaEntry.model_validate(payload["entries"][0] | field)
    for card_id in (_SCENE, "look.c1.1.v1", "prop.p5.1.v1"):
        with pytest.raises(ValueError, match="人物身份卡"):
            MediaEntry.model_validate(
                payload["entries"][0] | {"card_id": card_id, "kind": "audio", "path": "x.wav"}
            )


def test_manifest_uniqueness_and_pack_binding(pack: AssetPack) -> None:
    first = _entry("X/a.png")
    second = _entry("b.jpg", _JPEG).model_copy(update={"card_id": _PERSON})
    for update in ({"card_id": _SCENE}, {"path": "x/A.PNG"}, {"sha256": first.sha256}):
        with pytest.raises(ValueError, match="重复"):
            _manifest(pack, first, second.model_copy(update=update))
    valid = _manifest(pack, first, second)
    verify_manifest(pack, valid)
    for altered in (
        valid.model_copy(update={"pack_digest": "0" * 64}),
        valid.model_copy(update={"schema_version": "2.0"}),
        valid.model_copy(update={"entries": (first.model_dump(),)}),
        _manifest(pack, first.model_copy(update={"revision": 2})),
        _manifest(pack, first.model_copy(update={"card_id": "scene.s88.v1"})),
    ):
        with pytest.raises(ValueError):
            verify_manifest(pack, altered)


def test_scans_are_shallow_bound_deterministic_and_portable(
    pack: AssetPack, tmp_path: Path
) -> None:
    assert scan_media(pack, tmp_path) == _manifest(pack)
    (tmp_path / "子目录").mkdir()
    (tmp_path / "子目录" / "scene.s9.v1.png").write_bytes(b"bad")
    for ignored in ("a.png", "notes.wav", _SCENE + ".gif", _PERSON + ".alt.jpg"):
        (tmp_path / ignored).write_bytes(b"unrelated")
    assert scan_media(pack, tmp_path).entries == ()
    for name, data in (
        (_SCENE + ".png", _png()),
        (_PERSON + ".wav", _WAV),
        (_PERSON + ".JPG", _JPEG),
    ):
        (tmp_path / name).write_bytes(data)
    result = scan_media(pack, tmp_path)
    assert result == scan_media(pack, tmp_path)
    assert [(e.card_id, e.kind) for e in result.entries] == [
        (_PERSON, "image"),
        (_PERSON, "audio"),
        (_SCENE, "image"),
    ]
    assert result.entries[-1] == _entry(_SCENE + ".png")
    assert str(tmp_path) not in result.model_dump_json()
    verify_media(pack, result, tmp_path)


@pytest.mark.parametrize(
    ("extension", "data"),
    [
        ("wav", _WAV),
        ("png", _png()),
        ("jpg", _JPEG),
        ("jpeg", _JPEG),
        ("webp", _WEBP),
        ("webp", _LOSSY),
    ],
)
def test_supported_containers_and_truncation(
    pack: AssetPack, tmp_path: Path, extension: str, data: bytes
) -> None:
    path = tmp_path / f"{_PERSON}.{extension}"
    path.write_bytes(data)
    result = scan_media(pack, tmp_path)
    assert result.entries[0].sha256 == hashlib.sha256(data).hexdigest()
    verify_media(pack, result, tmp_path)
    for damaged in (data[:-1], data[:12], data + b"junk", b"bad header", b""):
        path.write_bytes(damaged)
        with pytest.raises(ValueError):
            scan_media(pack, tmp_path)


def test_bad_containers_even_with_matching_hash(pack: AssetPack, tmp_path: Path) -> None:
    corrupt_crc = bytearray(_png())
    corrupt_crc[32] ^= 1
    for name, data in (
        ("a.png", bytes(corrupt_crc)),
        ("a.png", _png(0)),
        ("a.png", _png(20000)),
        ("a.png", _png(depth=9)),
        ("a.png", _png()[:33] + _chunk(b"IEND", b"")),
        ("a.jpg", b"\xff\xd8garbage\xff\xd9"),
        ("a.jpeg", _png()),
        ("a.webp", _riff(b"WEBP", (b"VP8X", b"\0" * 10))),
        ("a.webp", _WAV),
    ):
        (tmp_path / name).write_bytes(data)
        with pytest.raises(ValueError):
            verify_media(pack, _manifest(pack, _entry(name, data)), tmp_path)


def test_strict_pcm_wav(pack: AssetPack, tmp_path: Path) -> None:
    file = tmp_path / (_PERSON + ".wav")
    for index, value in enumerate((3, 0, 1, 123, 1, 12)):
        fields = list(struct.unpack("<HHIIHH", _PCM))
        fields[index] = value
        file.write_bytes(
            _riff(b"WAVE", (b"fmt ", struct.pack("<HHIIHH", *fields)), (b"data", b"\0\0"))
        )
        with pytest.raises(ValueError):
            scan_media(pack, tmp_path)
    fmt = (b"fmt ", _PCM)
    samples = (b"data", b"\0\0")
    for chunks in (
        (samples, fmt),
        (fmt, fmt, samples),
        (fmt, samples, samples),
        (fmt,),
        (fmt, (b"data", b"")),
        (fmt, (b"data", b"\0")),
    ):
        file.write_bytes(_riff(b"WAVE", *chunks))
        with pytest.raises(ValueError):
            scan_media(pack, tmp_path)


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("scene.s9.v1.jpg", _JPEG),
        (_SCENE + ".wav", _WAV),
        (_SCENE + ".jpeg", _JPEG),
        (_PERSON + ".png", _png()),
    ],
)
def test_scan_rejects_unknown_cards_invalid_audio_multiple_images_and_copies(
    pack: AssetPack, tmp_path: Path, name: str, data: bytes
) -> None:
    (tmp_path / (_SCENE + ".png")).write_bytes(_png())
    (tmp_path / name).write_bytes(data)
    with pytest.raises(ValueError):
        scan_media(pack, tmp_path)


def test_explicit_nested_root_tamper_and_redaction(pack: AssetPack, tmp_path: Path) -> None:
    entry = _entry()
    manifest = _manifest(pack, entry)
    path = tmp_path / entry.path
    with pytest.raises(ValueError) as error:
        verify_media(pack, manifest, tmp_path)
    assert str(tmp_path) not in str(error.value) and entry.path not in str(error.value)
    path.parent.mkdir()
    path.write_bytes(_png())
    verify_media(pack, manifest, tmp_path)
    for update in ({"size": 1}, {"sha256": "0" * 64}, {"path": "../x.png"}):
        unchecked = manifest.model_copy(update={"entries": (entry.model_copy(update=update),)})
        with pytest.raises(ValueError):
            verify_media(pack, unchecked, tmp_path)
    path.write_bytes(_png(2))
    with pytest.raises(ValueError, match="摘要"):
        verify_media(pack, manifest, tmp_path)
    with pytest.raises(ValueError):
        scan_media(pack, path)


def test_bounded_reads(pack: AssetPack, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / (_PERSON + ".png")).write_bytes(_png())
    (tmp_path / (_PERSON + ".wav")).write_bytes(_WAV)
    manifest = scan_media(pack, tmp_path)
    for name, limit in (("_MAX_TOTAL", len(_png())), ("_MAX_FILE", len(_png()) - 1)):
        with monkeypatch.context() as bounds:
            bounds.setattr(production_files, name, limit)
            with pytest.raises(ValueError, match="MiB"):
                scan_media(pack, tmp_path)
            with pytest.raises(ValueError, match="MiB"):
                verify_media(pack, manifest, tmp_path)


def test_links_and_intermediate_junctions(pack: AssetPack, tmp_path: Path) -> None:
    target = tmp_path / "原件"
    root = tmp_path / "核验"
    target.mkdir()
    root.mkdir()
    (target / "站台.png").write_bytes(_png())
    link = root / "场景"
    if sys.platform == "win32":
        import_module("_winapi").CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match="链接"):
        verify_media(pack, _manifest(pack, _entry()), root)
    with pytest.raises(ValueError, match="链接"):
        scan_media(pack, link)
    leaf = root / (_SCENE + ".png")
    if sys.platform == "win32":
        leaf.hardlink_to(target / "站台.png")
    else:
        leaf.symlink_to(target / "站台.png")
    with pytest.raises(ValueError, match="链接"):
        scan_media(pack, root)
    with pytest.raises(ValueError, match="链接"):
        verify_media(pack, _manifest(pack, _entry(leaf.name)), root)
