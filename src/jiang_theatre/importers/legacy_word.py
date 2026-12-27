"""Word 97–2003: follow the main-story piece table, never scan deleted text or objects."""

from __future__ import annotations

from collections.abc import Iterator
from io import BytesIO
from struct import unpack_from

import olefile

from jiang_theatre.provenance import Origin, Row
from jiang_theatre.text import MAX_SCRIPT_BYTES, InputSecurityError


def _piece_text(word: bytes, table: bytes) -> str:
    # Offsets below are in the Word 97 FibBase, FibRgLw and FibRgFcLcb97 structures.
    main_chars = int.from_bytes(word[76:80], "little")
    start, size = unpack_from("<II", word, 0x1A2)
    if not 0 < main_chars <= MAX_SCRIPT_BYTES or start + size > len(table):
        raise InputSecurityError("DOC 正文或索引范围无效")
    clx = table[start : start + size]
    offset = 0
    while clx[offset : offset + 1] == b"\x01":
        offset += 3 + int.from_bytes(clx[offset + 1 : offset + 3], "little")
    if clx[offset : offset + 1] != b"\x02":
        raise InputSecurityError("该 DOC 没有受支持的正文分段表，请另存为 DOCX")
    length = int.from_bytes(clx[offset + 1 : offset + 5], "little")
    pieces = clx[offset + 5 :]
    count, remainder = divmod(length - 4, 12)
    if length != len(pieces) or remainder or not 1 <= count <= 100_000:
        raise InputSecurityError("DOC 分段表长度无效")
    output: list[str] = []
    position = 0
    for index in range(count):
        left, right = unpack_from("<II", pieces, index * 4)
        if left != position or right <= left:
            raise InputSecurityError("DOC 分段顺序无效")
        position = min(right, main_chars)
        fc = int.from_bytes(
            pieces[4 * (count + 1) + index * 8 + 2 : 4 * (count + 1) + index * 8 + 6], "little"
        )
        compressed = bool(fc & 0x40000000)
        offset = (fc & 0x3FFFFFFF) // (2 if compressed else 1)
        size = (position - left) * (1 if compressed else 2)
        if offset < 0x200 or offset + size > len(word):
            raise InputSecurityError("DOC 正文片段超出范围")
        output.append(word[offset : offset + size].decode("cp1252" if compressed else "utf-16-le"))
        if position == main_chars:
            return "".join(output)
    raise InputSecurityError("DOC 正文不完整")


def doc_rows(payload: bytes) -> Iterator[Row]:
    try:
        with olefile.OleFileIO(BytesIO(payload)) as container:
            word: bytes = container.openstream("WordDocument").read()
            if (
                len(word) < 0x1AA
                or word[:2] != b"\xec\xa5"
                or int.from_bytes(word[2:4], "little") < 0xC1
            ):
                raise InputSecurityError("仅支持 Word 97–2003 DOC，请另存为 DOCX")
            flags = int.from_bytes(word[10:12], "little")
            if flags & 0x8100:
                raise InputSecurityError("不支持加密 DOC，请提供未加密的副本")
            table = container.openstream("1Table" if flags & 0x0200 else "0Table").read()
            text = _piece_text(word, table)
    except InputSecurityError:
        raise
    except Exception as exc:
        raise InputSecurityError("无法读取 DOC 主文档，请先用 Word 另存为 DOCX") from exc
    # Omit field instructions, retaining the displayed result, not the linked target.
    modes: list[bool] = []
    hidden = 0
    visible: list[str] = []
    for char in text:
        if char == "\x13":
            modes.append(True)
            hidden += 1
        elif char == "\x14" and modes and modes[-1]:
            modes[-1] = False
            hidden -= 1
        elif char == "\x15" and modes:
            hidden -= int(modes.pop())
        elif not hidden and (char.isprintable() or char in "\r\n\t\v\f\x07"):
            visible.append(char)
    if modes:
        raise InputSecurityError("DOC 域不完整，请另存为 DOCX")
    for number, paragraph in enumerate("".join(visible).replace("\x07", "\r").splitlines(), 1):
        if paragraph.strip():
            yield paragraph, Origin(start=number, end=number)
