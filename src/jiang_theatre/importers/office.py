"""Read-only Office adapters: Word body paragraphs, table rows, RTF and text-layer PDF."""

from __future__ import annotations

import re
from collections.abc import Iterator
from io import BytesIO
from typing import TYPE_CHECKING
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from defusedxml import ElementTree as safe_xml
from defusedxml.common import DefusedXmlException
from pypdf import PdfReader
from striprtf.striprtf import rtf_to_text

from jiang_theatre.importers.tables import is_script_header, table_records
from jiang_theatre.provenance import Origin, Row
from jiang_theatre.text import InputSecurityError

if TYPE_CHECKING:
    # Annotation only. All XML decoding goes through defusedxml with DTD disabled.
    from xml.etree.ElementTree import Element  # nosec B405

MAX_WORD_XML = 12 * 1024 * 1024
MAX_PDF_PAGES = 500
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_STRICT_W = "{http://purl.oclc.org/ooxml/wordprocessingml/main}"


def _word_body(payload: bytes) -> Element:
    try:
        with ZipFile(BytesIO(payload)) as package:
            if len(package.infolist()) > 2048:
                raise InputSecurityError("Word 包内条目过多")
            # Read only the main story; never extract paths, follow links or load macros.
            parts = [part for part in package.infolist() if part.filename == "word/document.xml"]
            if len(parts) != 1 or parts[0].flag_bits & 1 or parts[0].file_size > MAX_WORD_XML:
                raise InputSecurityError("Word 正文缺失、重复、加密或过大")
            with package.open(parts[0]) as handle:
                xml = handle.read(MAX_WORD_XML + 1)
        if len(xml) > MAX_WORD_XML:
            raise InputSecurityError("Word 正文解压后超过上限")
        root: Element = safe_xml.fromstring(xml, forbid_dtd=True)
    except InputSecurityError:
        raise
    except (
        BadZipFile,
        ZlibError,
        DefusedXmlException,
        safe_xml.ParseError,
        RuntimeError,
        OSError,
        ValueError,
        EOFError,
        LookupError,
    ) as exc:
        raise InputSecurityError("Word 文件不是可安全读取的 OOXML 文档") from exc
    if root.tag == _STRICT_W + "document":
        for node in root.iter():
            if node.tag.startswith(_STRICT_W):
                node.tag = _W + node.tag[len(_STRICT_W) :]
    body = root.find(_W + "body")
    if root.tag != _W + "document" or body is None:
        raise InputSecurityError("Word 文档没有正文区域")
    return body


def _paragraph(node: Element) -> str:
    parts = []
    for child in node.iter():
        if child.tag == _W + "t":
            parts.append(child.text or "")
        elif child.tag == _W + "tab":
            parts.append("\t")
        elif child.tag in {_W + "br", _W + "cr"}:
            parts.append("\n")
    return "".join(parts)


def _table_rows(table: Element, table_no: int) -> Iterator[Row]:
    if table.find(f".//{_W}tbl") is not None:
        raise InputSecurityError("请先将嵌套 Word 表格转换为普通表格")
    records = []
    for number, row in enumerate(table.iter(_W + "tr"), 1):
        cells = [
            "\n".join(_paragraph(p) for p in cell.iter(_W + "p")).strip()
            for cell in row.iter(_W + "tc")
        ]
        if any(cells):
            records.append((cells, Origin(start=number, end=number, table=table_no, record=number)))
    if records and is_script_header(records[0][0]):
        yield from table_records(records)
    else:
        for values, origin in records:
            yield "\t".join(v.replace("\n", " ") for v in values), origin


def word_rows(payload: bytes) -> Iterator[Row]:
    body = _word_body(payload)
    paragraphs = tables = 0
    # Content controls may surround body paragraphs. Do not walk table cells twice.
    stack = list(reversed(body))
    while stack:
        block = stack.pop()
        if block.tag == _W + "p":
            paragraphs += 1
            for text in _paragraph(block).split("\n"):
                if text.strip():
                    yield text, Origin(start=paragraphs, end=paragraphs)
        elif block.tag == _W + "tbl":
            tables += 1
            yield from _table_rows(block, tables)
        elif block.tag in {_W + "sdt", _W + "sdtContent", _W + "customXml", _W + "ins"}:
            stack.extend(reversed(block))


def rtf_rows(payload: bytes) -> Iterator[Row]:
    if not payload.startswith(b"{\\rtf") or not payload.rstrip().endswith(b"}"):
        raise InputSecurityError("RTF 文件头或结尾无效")
    codepage = re.search(rb"\\ansicpg(\d+)", payload[:1024])
    encoding = "cp" + codepage[1].decode("ascii") if codepage else "cp1252"
    try:
        content = payload.decode(encoding) if codepage else payload.decode("utf-8")
    except LookupError as exc:
        raise InputSecurityError("RTF 代码页不受支持") from exc
    except UnicodeDecodeError:
        if codepage:
            raise InputSecurityError("RTF 声明的编码与内容不符") from None
        content = payload.decode(encoding)
    try:
        text: str = rtf_to_text(content, encoding=encoding, errors="strict")  # type: ignore[no-untyped-call]  # striprtf has no signature
        # RTF represents characters outside the BMP with two signed UTF-16 units.
        text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
    except (ValueError, IndexError, LookupError, OverflowError) as exc:
        raise InputSecurityError("RTF 正文或代码页无效") from exc
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip():
            yield line, Origin(start=number, end=number)


def pdf_rows(payload: bytes, warnings: list[str]) -> Iterator[Row]:
    if not payload.startswith(b"%PDF-"):
        raise InputSecurityError("PDF 文件头无效")
    try:
        reader = PdfReader(BytesIO(payload), strict=True)
        if reader.is_encrypted:
            raise InputSecurityError("不支持加密 PDF，请提供未加密的副本")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise InputSecurityError("PDF 超过 500 页上限")
        for page_no, page in enumerate(reader.pages, 1):
            text = page.extract_text()
            if not text.strip():
                warnings.append(f"第 {page_no} 页无文本层，已跳过；如有图像文字请另做 OCR")
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    yield line.strip(), Origin(start=number, end=number, page=page_no)
    except InputSecurityError:
        raise
    except Exception as exc:
        # Different PDF filters raise different decoder exceptions. Never print source snippets.
        raise InputSecurityError("PDF 文本层无法解码，请检查文件或另行 OCR") from exc
