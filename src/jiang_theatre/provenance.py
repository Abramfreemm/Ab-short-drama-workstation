"""File-independent coordinates for decoded screenplay lines."""

from __future__ import annotations

import hashlib
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from jiang_theatre.text import MAX_SCRIPT_LINES, validate_script_text

Positive = Annotated[int, Field(strict=True, ge=1)]
Millis = Annotated[int, Field(strict=True, ge=0)]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Format = Literal[
    "txt",
    "md",
    "markdown",
    "srt",
    "vtt",
    "ass",
    "ssa",
    "csv",
    "tsv",
    "fountain",
    "fdx",
    "docx",
    "docm",
    "dotx",
    "doc",
    "rtf",
    "pdf",
    "json",
]
Encoding = Literal["utf-8", "utf-8-sig", "utf-16le", "utf-16be", "gb18030", "big5", "binary", "rtf"]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Origin(_Frozen):
    """Inclusive coordinates in format-specific units. No absolute paths or source text."""

    start: Positive
    end: Positive
    page: Positive | None = None
    record: Positive | None = None
    table: Positive | None = None
    cue: Positive | None = None
    start_ms: Millis | None = None
    end_ms: Millis | None = None

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if self.end < self.start:
            raise ValueError("来源范围倒置")
        if self.cue is not None:
            if self.start_ms is None or self.end_ms is None or self.end_ms <= self.start_ms:
                raise ValueError("字幕必须有完整且递增的起止时间")
        elif self.start_ms is not None or self.end_ms is not None:
            raise ValueError("时间范围缺少字幕序号")
        return self


Row = tuple[str, Origin]


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SourceMap(_Frozen):
    format: Format
    encoding: Encoding
    raw_sha256: Digest
    source_sha256: Digest
    origins: tuple[Origin, ...] = Field(min_length=1, max_length=MAX_SCRIPT_LINES)
    warnings: tuple[
        Annotated[
            str, Field(pattern=r"^第 [0-9]{1,3} 页无文本层，已跳过；如有图像文字请另做 OCR$")
        ],
        ...,
    ] = Field(default=(), max_length=500)

    @model_validator(mode="after")
    def check_units(self) -> Self:
        if (self.encoding == "binary") != (
            self.format in {"doc", "docx", "docm", "dotx", "pdf"}
        ) or (self.encoding == "rtf") != (self.format == "rtf"):
            raise ValueError("编码和文件类型不匹配")
        for index, origin in enumerate(self.origins, 1):
            if self.format in {"txt", "md", "markdown"} and (
                origin.start != index or origin.end != index
            ):
                raise ValueError("纯文本原文行号必须逐行对应")
            if (origin.page is not None) != (self.format == "pdf"):
                raise ValueError("页码和文档类型不一致")
            if (origin.cue is not None) != (self.format in {"srt", "vtt", "ass", "ssa"}):
                raise ValueError("字幕坐标和文档类型不一致")
            if origin.table is not None and self.format not in {"docx", "docm", "dotx"}:
                raise ValueError("表格号和文档类型不一致")
            if (origin.record is not None) != (
                self.format in {"csv", "tsv"} or origin.table is not None
            ):
                raise ValueError("表格记录号和文档类型不一致")
        return self

    def verify(self, sha256: str, lines: int) -> None:
        if self.source_sha256 != sha256 or len(self.origins) != lines:
            raise ValueError("来源映射与规范文本的摘要或行数不匹配")

    def locate(self, source_line: int) -> Origin:
        if not 1 <= source_line <= len(self.origins):
            raise ValueError("规范文本行号越界")
        return self.origins[source_line - 1]


class ScriptDocument(_Frozen):
    kind: Literal["jiang-theatre-document"]
    schema_version: Literal["1.0"]
    text: str = Field(repr=False)
    source_map: SourceMap

    @model_validator(mode="after")
    def check_text(self) -> Self:
        if validate_script_text(self.text) != self.text:
            raise ValueError("文档正文必须是规范化文本")
        self.source_map.verify(digest(self.text), self.text.count("\n") + 1)
        return self

    @property
    def mapping(self) -> SourceMap | None:
        # Existing plain-text 1.0 files use direct physical line numbers.
        if (
            self.source_map.format in {"txt", "md", "markdown"}
            and self.source_map.encoding == "utf-8"
        ):
            return None
        return self.source_map
