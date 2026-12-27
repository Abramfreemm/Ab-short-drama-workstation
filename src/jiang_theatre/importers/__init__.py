"""Read local files into a validated document, without touching the production engine."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, cast, get_args

from jiang_theatre.provenance import (
    Encoding,
    Format,
    Origin,
    Row,
    ScriptDocument,
    SourceMap,
    digest,
)
from jiang_theatre.security import MAX_JSON_BYTES, parse_json, read_bounded
from jiang_theatre.text import (
    MAX_SCRIPT_BYTES,
    MAX_SCRIPT_LINES,
    InputSecurityError,
    validate_script_text,
)

FORMATS = frozenset(get_args(Format))
ENCODINGS = ("auto", "utf-8", "gb18030", "big5", "utf-16le", "utf-16be")
_BINARY = {"pdf", "docx", "docm", "dotx", "doc", "rtf"}


def _decode(raw: bytes, encoding: str) -> tuple[str, Encoding]:
    if encoding not in ENCODINGS:
        raise InputSecurityError("不支持该编码")
    if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        raise InputSecurityError("请将 UTF-32 转换成 UTF-8")
    if encoding == "auto":
        encoding = "utf-8"
        if raw.startswith(b"\xff\xfe"):
            encoding = "utf-16le"
        elif raw.startswith(b"\xfe\xff"):
            encoding = "utf-16be"
    if encoding == "utf-8" and raw.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    try:
        text = raw.decode(encoding).removeprefix("\ufeff")
    except UnicodeDecodeError as exc:
        raise InputSecurityError("文本解码失败；请检查编码或显式指定 --encoding") from exc
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text.count("\n") > 350_000:
        raise InputSecurityError("输入文本物理行数过多")
    if "\x00" in text or text.startswith("\ufffe"):
        raise InputSecurityError("文本包含空字节或字节序错误")
    return text, cast(Encoding, encoding)


def _plain_rows(text: str) -> Iterator[Row]:
    for index, line in enumerate(text.split("\n"), 1):
        yield line, Origin(start=index, end=index)


def _json_rows(value: Any) -> Iterator[Row]:
    if isinstance(value, dict):
        if len(value) != 1 or not {"script", "lines", "dialogues"}.intersection(value):
            raise InputSecurityError("JSON 剧本必须只包含 script、lines 或 dialogues 中的一项")
        key, value = next(iter(value.items()))
        if (key == "script" and not isinstance(value, str)) or (
            key != "script" and not isinstance(value, list)
        ):
            raise InputSecurityError("JSON 剧本字段类型不正确")
    if isinstance(value, str):
        yield from _plain_rows(validate_script_text(value))
        return
    if not isinstance(value, list):
        raise InputSecurityError("JSON 剧本必须是字符串或行数组")
    speakers = {"speaker", "role", "name", "character", "who", "人物", "角色"}
    contents = {"line", "text", "dialogue", "content", "台词", "对白"}
    for number, item in enumerate(value, 1):
        if isinstance(item, str):
            line = item
        elif isinstance(item, dict):
            names = speakers.intersection(item)
            lines = contents.intersection(item)
            if len(names) > 1 or len(lines) != 1 or item.keys() - speakers - contents:
                raise InputSecurityError(f"JSON 第 {number} 条字段不明确")
            speaker = item[next(iter(names))] if names else ""
            line = item[next(iter(lines))]
            if not isinstance(speaker, str) or not isinstance(line, str) or not line.strip():
                raise InputSecurityError(f"JSON 第 {number} 条角色或正文无效")
            if speaker.strip():
                speaker = speaker.strip()
                line = speaker + (": " if speaker.isascii() else "：") + line.strip()
        else:
            raise InputSecurityError(f"JSON 第 {number} 条不是有效剧本行")
        yield line, Origin(start=number, end=number)


def _rows(raw: bytes, fmt: Format, text: str, warnings: list[str]) -> Iterable[Row]:
    if fmt in {"txt", "md", "markdown"}:
        return _plain_rows(validate_script_text(text))
    if fmt in {"srt", "vtt", "ass", "ssa"}:
        from .subtitles import subtitle_rows

        return subtitle_rows(text, fmt)
    if fmt in {"csv", "tsv"}:
        from .tables import table_rows

        return table_rows(text, fmt)
    if fmt in {"fdx", "fountain"}:
        from .screenplay import fdx_rows, fountain_rows

        return fdx_rows(text) if fmt == "fdx" else fountain_rows(text)
    if fmt == "doc":
        from .legacy_word import doc_rows

        return doc_rows(raw)
    if fmt in _BINARY:
        from .office import pdf_rows, rtf_rows, word_rows

        if fmt == "pdf":
            return pdf_rows(raw, warnings)
        return rtf_rows(raw) if fmt == "rtf" else word_rows(raw)
    raise InputSecurityError("未知的剧本格式")


def _assemble(
    rows: Iterable[Row], fmt: Format, encoding: Encoding, raw: bytes, warnings: list[str]
) -> ScriptDocument:
    lines: list[str] = []
    origins: list[Origin] = []
    size = 0
    for line, origin in rows:
        if "\r" in line or "\n" in line:
            raise InputSecurityError("一条来源记录中不能含未拆分的换行")
        size += len(line.encode("utf-8")) + int(bool(lines))
        if size > MAX_SCRIPT_BYTES or len(lines) >= MAX_SCRIPT_LINES:
            raise InputSecurityError("规范剧本超过 2 MiB 或 50000 行")
        lines.append(line)
        origins.append(origin)
    text = "\n".join(lines)
    if not text.strip() and fmt not in {"txt", "md", "markdown"}:
        if fmt == "pdf":
            raise InputSecurityError("PDF 没有可用文本层，扫描件请先 OCR")
        raise InputSecurityError("未提取到有效剧本内容")
    mapping = SourceMap(
        format=fmt,
        encoding=encoding,
        raw_sha256=hashlib.sha256(raw).hexdigest(),
        source_sha256=digest(text),
        origins=tuple(origins),
        warnings=tuple(warnings),
    )
    return ScriptDocument(
        kind="jiang-theatre-document", schema_version="1.0", text=text, source_map=mapping
    )


def read_document(path: str | Path, *, encoding: str = "auto") -> ScriptDocument:
    """Decode by declared extension. BOM is authoritative in auto mode; never guess legacy encodings."""
    source = Path(path)
    fmt = cast(Format, source.suffix.lower().lstrip("."))
    if fmt not in FORMATS:
        raise InputSecurityError("不支持该剧本文件扩展名")
    limit = MAX_SCRIPT_BYTES if fmt in {"txt", "md", "markdown"} else 8 * MAX_SCRIPT_BYTES
    raw = read_bounded(source, MAX_JSON_BYTES if fmt == "json" else limit)
    warnings: list[str] = []
    if fmt in _BINARY:
        if encoding != "auto":
            raise InputSecurityError("二进制文档和 RTF 不接受文本编码参数")
        text = ""
        codec: Encoding = "rtf" if fmt == "rtf" else "binary"
    else:
        text, codec = _decode(raw, encoding)
    rows: Iterable[Row]
    try:
        if fmt == "json":
            data = parse_json(text)
            if isinstance(data, dict) and data.get("kind") == "jiang-theatre-document":
                return ScriptDocument.model_validate(data)
            rows = _json_rows(data)
        else:
            rows = _rows(raw, fmt, text, warnings)
        return _assemble(rows, fmt, codec, raw, warnings)
    except InputSecurityError:
        raise
    except (ValueError, LookupError, OverflowError, RecursionError) as exc:
        raise InputSecurityError(f"{fmt.upper()} 内容或来源契约无效") from exc
