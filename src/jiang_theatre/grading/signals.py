"""Frame-local lexical hints, not inferences about people or light sources."""

from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import groupby
from typing import Annotated, Literal, Self, cast

from pydantic import Field, model_validator

from jiang_theatre.beats.signals import _END, _PATTERNS, LABELS, BeatTag
from jiang_theatre.camera.visibility import asserted, is_remote
from jiang_theatre.illumination.contracts import Percent
from jiang_theatre.illumination.plan import LightingPlan
from jiang_theatre.models import ContractModel, SourceLine
from jiang_theatre.provenance import Positive

_Kind = BeatTag | Literal["anger", "fear", "calm", "quiet", "punctuation"]
_Field = Literal["text", "emotion"]
_LABELS = {
    **LABELS,
    "anger": "愤怒",
    "fear": "惊惧",
    "calm": "平静",
    "quiet": "轻声",
    "punctuation": "标点",
}


class Axes(ContractModel):
    tension: Percent
    pressure: Percent
    intimacy: Percent


BASE = Axes(tension=32, pressure=28, intimacy=16)


class Cue(ContractModel):
    kind: _Kind
    label: str
    field: _Field
    span: tuple[Annotated[int, Field(strict=True, ge=0)], Positive]
    excerpt: str = Field(min_length=1)
    line_id: Positive
    source_line: Positive

    @model_validator(mode="after")
    def check_word(self) -> Self:
        if self.span[1] - self.span[0] != len(self.excerpt) or self.label != _LABELS[self.kind]:
            raise ValueError("情绪词位长度或标签不符")
        return self


class Signal(ContractModel):
    frame_id: Positive
    cues: tuple[Cue, ...]
    raw: Axes


# Match in 3A priority order, once per word (e.g. 原来 is not also a discovery).
# Ordinary blocking such as walking or taking a key is not an emotional signal.
_EXTRA: dict[_Kind, str] = {
    "conflict": r"滚开|怒斥|怒喝|大吼|\b(?:(?:scream|yell|shout)(?:s|ed|ing)?|slammed)\b",
    "reveal": r"揭穿|揭露|\b(?:reveals?|confesses?|embezzled)\b",
    "breakdown": r"抽泣|泣不成声|\b(?:sobbing|crying|breaks down)\b",
    "tender": r"爱你|温柔|柔声|安慰|\b(?:gently|tenderly|comforts?)\b",
    "reaction": r"颤声|声音发抖|\b(?:gasping|shocked|trembling)\b",
    "anger": r"愤怒|暴怒|气愤|怒气冲冲|\b(?:angry|angrily|furious|furiously)\b",
    "fear": r"惊恐|恐惧|害怕|惊慌|\b(?:terrified|afraid|frightened|panics?)\b",
    "calm": r"平静|镇定|\b(?:calm|calmly)\b",
    "quiet": r"低声|轻声|\b(?:softly|quietly|whispers?)\b",
    "action": r"拥抱|亲吻|\b(?:hugs?|kisses)\b",
}
_RULES: dict[_Kind, str] = {tag: p.pattern for tag, p in _PATTERNS if tag != "action"}
for _kind, _pattern in _EXTRA.items():
    _RULES[_kind] = f"{_RULES[_kind]}|{_pattern}" if _kind in _RULES else _pattern
_WORDS = re.compile("|".join(f"(?P<{k}>{p})" for k, p in _RULES.items()), re.I)
_HYPOTHESIS = re.compile(r"若|或许|\b(?:could|may|perhaps|maybe|supposing)\b", re.I)
_PUNCTUATION = re.compile(r"[！!？?]+")


def _matches(text: str) -> Iterator[tuple[_Kind, tuple[int, int]]]:
    # Use the same sentence ends as 3A, including for end-anchored phrases like 我在。
    start = 0
    for stop in _END.finditer(text):
        if not _HYPOTHESIS.search(text, start, stop.start()):
            for match in _WORDS.finditer(text, start, stop.start()):
                yield cast(_Kind, match.lastgroup), match.span()
        for mark in _PUNCTUATION.finditer(text, stop.start(), stop.end()):
            yield "punctuation", mark.span()
        start = stop.end()


def _cues(row: SourceLine, quotes: list[str]) -> Iterator[Cue]:
    fields: tuple[tuple[_Field, str], ...] = (
        ("emotion", row.emotion if row.emotion and not quotes else ""),
        ("text", row.text),
    )
    for field, text in fields:
        if not text:
            continue
        direction = row.kind == "action" or field == "emotion"
        clean = asserted(text, quotes if field == "text" else [], direction=direction)
        for kind, span in _matches(clean):
            if kind == "action" and (not direction or is_remote(row)):
                continue
            yield Cue(
                kind=kind,
                label=_LABELS[kind],
                field=field,
                span=span,
                excerpt=text[slice(*span)],
                line_id=row.line_id,
                source_line=row.source_line,
            )


# Signed offsets from BASE. Repetitions retain their own spans, not extra weight.
_WEIGHTS: dict[_Kind, tuple[int, int, int]] = {
    "conflict": (48, 44, -8),
    "reveal": (42, 32, 0),
    "secret": (20, 18, 0),
    "breakdown": (34, 26, 10),
    "tender": (-16, -14, 52),
    "closure": (16, 18, -2),
    "decision": (12, 10, 0),
    "discovery": (8, 6, 0),
    "reaction": (24, 20, 0),
    "action": (-12, -8, 32),
    "anger": (38, 34, -6),
    "fear": (28, 32, 0),
    "calm": (-6, -5, 0),
    "quiet": (-2, 2, 4),
    "punctuation": (4, 3, 0),
}


def _raw(cues: tuple[Cue, ...]) -> Axes:
    if not cues:
        return BASE
    shifts = [_WEIGHTS[k] for k in dict.fromkeys(c.kind for c in cues)]

    def axis(base: int, index: int) -> int:
        values = [v[index] for v in shifts]
        main = max(values, key=abs)
        return min(95, max(0, base + main + (sum(values) - main) // 4))

    return Axes(
        tension=axis(BASE.tension, 0),
        pressure=axis(BASE.pressure, 1),
        intimacy=axis(BASE.intimacy, 2),
    )


def extract_signals(plan: LightingPlan) -> tuple[Signal, ...]:
    """Assign original words to the frame containing their final character."""
    rows = {
        r.line_id: r for u in plan.book.base.blocking.camera.timing.beats.units for r in u.lines
    }
    cut = plan.book.current.frames
    quotes: list[str] = []
    scene = 0
    result = []
    cue_count = 0
    for line_id, frames in groupby(plan.frames, key=lambda f: f.line_id):
        parts = list(frames)
        if parts[0].scene != scene:
            quotes.clear()
            scene = parts[0].scene
        words = _cues(rows[line_id], quotes)
        word = next(words, None)
        for frame in parts:
            end = cut[frame.frame_id - 1].span[1]
            local = []
            while word and (word.field == "emotion" or word.span[1] <= end):
                cue_count += 1
                if cue_count > 20_000:
                    raise ValueError("情绪原词超过 20000 项，请按集处理")
                local.append(word)
                word = next(words, None)
            cues = tuple(local)
            result.append(Signal(frame_id=frame.frame_id, cues=cues, raw=_raw(cues)))
    return tuple(result)
