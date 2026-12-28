"""Punctuation and emphasis within one timed piece, in original line coordinates."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Literal, Self
from unicodedata import category

from pydantic import Field, model_validator

from jiang_theatre.beats.signals import _END, mask_quotes
from jiang_theatre.grading.signals import _HYPOTHESIS, Cue
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Positive
from jiang_theatre.timing.contracts import Offset
from jiang_theatre.timing.meter import _PAUSE, _TOKEN, _scan, protected_spans

_MAX_STRESS = 24
# Unlike camera visibility, keep negation itself. Reject uncertainty by whole sentence.
_CONDITIONAL = re.compile(
    r"如果|假如|假设|假使|假定|要是|倘|万一|一旦|的话|假装|假扮|是否|能否|会不会|吗|"
    r"想象|想像|幻想|设想|假想|梦见|梦到|梦里|仿佛|好像|似乎|也许|(?<!不)可能|"
    r"\b(?:if|unless|suppose|imagines?|dreams?|might|would)\b",
    re.I,
)
# Prefer complete negations. Avoid e.g. 对不起, 不锈钢, 别人, No. 12 and embedded English.
_NEGATION = re.compile(
    r"并非|从未|未曾|绝不|从不|没有|不(?:可能|可以|是|会|能|要|许|准|肯|愿|想|敢|该|再|必|行)|"
    r"不(?!起|锈钢|仅|但|过|管|论|如|然|错|得不)|(?<![淹吞沉出埋覆隐])没(?!收|落)|"
    r"别(?=动|说|去|来|怕|走|哭|再|碰|想|忘|问|闹|急|担心)|"
    r"\b(?:no(?!\.?\s*\d)|not|never|cannot|"
    r"(?:is|are|was|were|do|does|did|ca|wo|has|have|had|must|need|should)n['’]t)\b",
    re.I,
)


class Pause(ContractModel):
    span: tuple[Offset, Positive]
    excerpt: str = Field(strict=True, min_length=1, pattern=r"\S")
    ms: Positive

    @model_validator(mode="after")
    def check_span(self) -> Self:
        if self.span[1] - self.span[0] != len(self.excerpt):
            raise ValueError("停顿区间与原文长度不符")
        return self


class Stress(ContractModel):
    span: tuple[Offset, Positive]
    excerpt: str = Field(strict=True, min_length=1, max_length=_MAX_STRESS)
    basis: Literal["beat", "negation", "manual"]

    @model_validator(mode="after")
    def check_span(self) -> Self:
        if self.span[1] - self.span[0] != len(self.excerpt):
            raise ValueError("重音区间与原文长度不符")
        if not any(c.isalnum() for c in self.excerpt):
            raise ValueError("重音须包含正文，不能只选标点或空白")
        return self


def _runs(text: str) -> Iterator[tuple[int, int]]:
    """Locate the first and last charged marks of each breath counted by 3B."""
    start = end = 0
    for match in _TOKEN.finditer(text):
        kind = match.lastgroup
        if kind == "ellipsis" or (kind == "other" and match[0] in _PAUSE):
            if start == end:
                start = match.start()
            end = match.end()
        elif kind == "space" or (kind == "other" and category(match[0])[0] not in "LNS"):
            continue  # Quotation marks and whitespace do not restart the breath.
        elif start < end:
            yield start, end
            start = end
    if start < end:
        yield start, end


def pauses(text: str, *, offset: int, budget_ms: int) -> tuple[Pause, ...]:
    """Charge in reading order, clipping the last breath; never spend a line-end gap."""
    if type(offset) is not int or offset < 0 or type(budget_ms) is not int or budget_ms < 0:
        raise ValueError("正文偏移和停顿预算须为非负整数")
    result = []
    for start, end in _runs(text):
        if not budget_ms:
            break
        excerpt = text[start:end]
        ms = min(budget_ms, _scan(excerpt).pause)
        result.append(Pause(span=(offset + start, offset + end), excerpt=excerpt, ms=ms))
        budget_ms -= ms
    return tuple(result)


def negative_mask(text: str, quotes: list[str]) -> str:
    """Hide quoted and hypothetical speech before slicing a line; carry the quote stack."""
    clean = mask_quotes(text, quotes)
    chars = list(clean)
    # The period in "If Dr. Lee ..." must not end the conditional early.
    protected_stops = {
        m.end() - 1
        for m in _TOKEN.finditer(clean)
        if m.lastgroup in ("abbr", "ellipsis") and m[0].endswith(".")
    }
    start = 0
    for stop in _END.finditer(clean):
        end = stop.start()
        if end in protected_stops:
            continue
        if (
            "?" in stop[0]
            or "？" in stop[0]
            or _HYPOTHESIS.search(clean, start, end)
            or _CONDITIONAL.search(clean, start, end)
        ):
            chars[start:end] = " " * (end - start)
        start = stop.end()
    return "".join(chars)


def stress(
    text: str,
    *,
    offset: int,
    cues: tuple[Cue, ...],
    manual: tuple[int, int] | None = None,
    negative_text: str | None = None,
) -> Stress | None:
    """Choose one verbatim emphasis: manual range, then local cue, then a negation."""
    if type(offset) is not int or offset < 0:
        raise ValueError("正文偏移须为非负整数")
    if manual is not None:
        if (
            not isinstance(manual, tuple)
            or len(manual) != 2
            or any(type(n) is not int for n in manual)
            or not offset <= manual[0] < manual[1] <= offset + len(text)
            or manual[1] - manual[0] > _MAX_STRESS
        ):
            raise ValueError("人工重音须完整位于本片正文且不超过 24 个字符")
        excerpt = text[manual[0] - offset : manual[1] - offset]
        return Stress(span=manual, excerpt=excerpt, basis="manual")

    # A cue may be assigned to this piece by its *last* character. Never clip it,
    # or search for another occurrence of the same word in the piece.
    inside = {i for a, b in protected_spans(text, kind="dialogue") for i in range(a + 1, b)}
    local = negative_mask(text, [])
    for cue in cues:
        a, b = cue.span[0] - offset, cue.span[1] - offset
        if (
            cue.field == "text"
            and cue.kind != "punctuation"
            and 0 <= a < b <= len(text)
            and b - a <= _MAX_STRESS
            and a not in inside
            and b not in inside
            and local[a:b] == cue.excerpt == text[a:b]
            and any(c.isalpha() for c in cue.excerpt)
            and not any(c.isdigit() for c in cue.excerpt)
        ):
            return Stress(span=cue.span, excerpt=cue.excerpt, basis="beat")

    masked = local if negative_text is None else negative_text
    if len(masked) != len(text):
        raise ValueError("否定词遮罩须与本片正文等长")
    for word in _NEGATION.finditer(masked):
        a, b = word.span()
        if a not in inside and b not in inside and word[0] == text[a:b]:
            return Stress(span=(offset + a, offset + b), excerpt=text[a:b], basis="negation")
    return None
