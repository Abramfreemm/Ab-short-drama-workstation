"""Pure timing for one candidate fragment; splitting and fitting happen upstream."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from heapq import merge
from typing import Annotated, Literal, Self
from unicodedata import category

from pydantic import Field, model_validator

from jiang_theatre.models import ContractModel
from jiang_theatre.pacing import MAX_SPEECH_CPS, PacePreset

MAX_SPEECH_WPS = 3.2
Delivery = Literal["neutral", "quiet", "choked", "tense", "angry", "action", "silence"]
_Count = Annotated[int, Field(strict=True, ge=0)]


class Estimate(ContractModel):
    """Both clocks include the full pause and reaction budgets, never just speech."""

    natural_ms: int = Field(strict=True, gt=0)
    minimum_ms: int = Field(strict=True, gt=0)
    pause_ms: _Count
    reaction_ms: _Count
    cjk: _Count
    words: _Count
    digits: _Count
    actions: _Count
    delivery: Delivery

    @model_validator(mode="after")
    def check_clocks(self) -> Self:
        if not self.pause_ms + self.reaction_ms <= self.minimum_ms <= self.natural_ms:
            raise ValueError("估时须完整保留停顿和反应，且最低时长不能超过自然时长")
        return self


# Disjoint letter/connector runs. Never parse a run of digits as an integer.
_LATIN = r"[a-zA-ZÀ-ÖØ-öø-ÿĀ-ɏḀ-ỿＡ-Ｚａ-ｚ]"
_TOKEN = re.compile(
    r"(?P<han>[〇\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f\U00030000-\U000323af]+)"
    r"|(?P<clock>\d{1,2}[:：]\d{2}(?:[:：]\d{2})?(?!\d))"
    r"|(?P<number>\d+(?:(?:,(?=\d{3}(?!\d))|[.．])\d+)*)"
    r"|(?P<abbr>(?:[a-zA-Z]\.)+[a-zA-Z](?![a-zA-Z])\.?|(?i:mr|mrs|ms|dr|prof|jr|sr|st|vs|etc|ph\.d)\.)"
    rf"|(?P<word>{_LATIN}+(?:['’\-]{_LATIN}+)*)"
    r"|(?P<space>\s+)|(?P<ellipsis>\.{2,}|．{2,}|…+|‥+)|(?P<other>.)"
)
_PAUSE = {
    **dict.fromkeys("、，,", 130),
    **dict.fromkeys("；;：:", 190),
    **dict.fromkeys("。．.", 240),
    **dict.fromkeys("！？!?—–~～", 280),
}


@dataclass(slots=True)
class _Counts:
    cjk: int = 0
    words: int = 0
    digits: int = 0
    other: int = 0
    word_units: int = 0
    pause: int = 0
    breaks: int = 0

    @property
    def syllables(self) -> int:
        return self.cjk + self.digits + self.other


def _scan(text: str) -> _Counts:
    counts = _Counts()
    pending = 0
    newline = False
    for match in _TOKEN.finditer(text):
        token, kind = match[0], match.lastgroup
        if kind == "space":
            newline = newline or "\n" in token or "\r" in token
            continue
        if kind == "ellipsis":
            pending = 480
            continue
        if kind == "other":
            if token in _PAUSE:
                pending = max(pending, _PAUSE[token])
                continue
            if category(token)[0] not in "LNS":  # quotes, combining marks, joiners, controls
                continue
        # A punctuation run (even with intervening whitespace/quotes) costs one breath.
        if pending or newline:
            counts.pause += pending
            counts.breaks += int(bool(counts.syllables or counts.words))
            pending = 0
            newline = False
        if kind == "han":
            counts.cjk += len(token)
        elif kind == "clock":
            separators = token.count(":") + token.count("：")
            counts.digits += len(token) - separators
            counts.other += separators  # read the time separator, rather than pausing mid-number
        elif kind == "number":
            dots = token.count(".") + token.count("．")
            counts.digits += len(token) - dots - token.count(",")
            counts.other += dots  # decimal points are spoken, grouping commas are not
        elif kind in ("word", "abbr"):
            counts.words += 1
            # Six letter slots per spoken word; longer tokens keep growing, even unspaced.
            counts.word_units += max(6, len(token) - token.count("."))
        else:
            counts.other += 1  # other scripts and visible symbols
    counts.pause += pending
    return counts


# Explicit parentheticals only. Priority, delivery, duration %, one-off lead-in (ms).
_STYLES: tuple[tuple[re.Pattern[str], Delivery, int, int], ...] = (
    (
        re.compile(
            r"哽咽|哭腔|抽泣|啜泣|泣不成声|哭着|\b(?:sobbing|crying|choked|tearfully)\b", re.I
        ),
        "choked",
        135,
        350,
    ),
    (
        re.compile(
            r"愤怒|怒吼|怒斥|咆哮|大吼|生气|抢白|\b(?:angry|angrily|furious|shouting)\b", re.I
        ),
        "angry",
        88,
        70,
    ),
    (
        re.compile(
            r"紧张|急促|焦急|慌张|惊慌|声音发颤|\b(?:tense|nervous(?:ly)?|anxious|hurriedly)\b",
            re.I,
        ),
        "tense",
        95,
        140,
    ),
    (
        re.compile(
            r"低声|压低|轻声|小声|耳语|喃喃|\b(?:whisper(?:s|ing)?|quietly|softly|hushed)\b", re.I
        ),
        "quiet",
        118,
        120,
    ),
)
_HOLD = re.compile(
    r"静默|沉默|停顿|顿了顿|停了停|良久|无言|\b(?:silence|silent|pauses?|beat)\b", re.I
)
_MOVE = re.compile(
    r"(?P<complex>追赶|追逐|搏斗|扭打|打斗|翻滚|冲出|翻越|奔跑|冲向|飞扑|爆炸|追车|"
    r"\b(?:fights?|struggles?|sprints?|chases?|leaps?)\b)"
    r"|点头|摇头|回头|抬头|低头|抬眼|眨眼|皱眉|转身|走进|走出|走向|起身|站起|坐下|跪下|"
    r"推门|开门|关门|打开|关上|拿起|放下|递给|接过|掏出|取出|抓住|甩开|扔下|举起|挥手|"
    r"追上|离开|进入|拥抱|亲吻|跌倒|倒下|摔倒|撕碎|按下|拍桌|砸碎|"
    r"\b(?:nods?|turns?|walks?|enters?|opens?|closes?|grabs?|places?|stands?|sits?|leaves?)\b",
    re.I,
)


def protected_spans(text: str, *, kind: Literal["dialogue", "action"]) -> Iterator[tuple[int, int]]:
    """Yield intact lexical spans in source order, including overlong tokens and overlaps."""
    tokens = (
        match.span()
        for match in _TOKEN.finditer(text)
        if match.lastgroup in ("word", "abbr", "number", "clock")
        and match.end() - match.start() > 1
    )
    if kind == "dialogue":
        yield from tokens
    else:
        moves = (match.span() for match in _MOVE.finditer(text))
        holds = (match.span() for match in _HOLD.finditer(text))
        yield from merge(tokens, moves, holds)


def _ceil(value: int, divisor: int) -> int:
    return (value + divisor - 1) // divisor


def _speech(counts: _Counts, pace: PacePreset, percent: int) -> tuple[int, int]:
    # Integer thousandths of a unit/sec. Round each language upward, not each token.
    def elapsed(cps: int, wps: int) -> int:
        return _ceil(counts.syllables * 1_000_000, cps) + _ceil(
            counts.word_units * 1_000_000, 6 * wps
        )

    minimum = elapsed(round(MAX_SPEECH_CPS * 1000), round(MAX_SPEECH_WPS * 1000))
    natural = elapsed(round(pace.cps * 1000), round(pace.cps * 450))
    return _ceil(max(260, natural) * percent, 100), max(200, minimum)


def _movement(text: str, counts: _Counts, pace: PacePreset) -> tuple[int, int, int, int]:
    """Action descriptions are staged, not read aloud. Clauses and verbs overlap."""
    moves = complex_moves = 0
    for match in _MOVE.finditer(text):
        moves += 1
        complex_moves += int(match.lastgroup == "complex")
    holds = sum(1 for _ in _HOLD.finditer(text))
    actions = max(moves, counts.breaks + 1 - holds)
    # Keep dense, unpunctuated descriptions bounded below even without known verbs.
    units = counts.syllables + _ceil(counts.word_units, 2)
    natural = _ceil(units * 1000, 14)
    minimum = _ceil(units * 1000, 22)
    if not actions:
        # A silent beat isn't text to speak on top of the hold.
        return 0, 0, 0, max(natural, 1000 * holds)
    weight = 100 + 40 * (actions - 1) + 25 * complex_moves
    natural = max(natural, _ceil(round(pace.action_seconds * 1000) * weight, 100))
    minimum = max(minimum, 500 + 350 * (actions - 1) + 200 * complex_moves)
    return natural, minimum, actions, 1000 * holds


def measure(
    text: str,
    *,
    kind: Literal["dialogue", "action"],
    emotion: str | None,
    reaction: bool,
    pace: PacePreset,
    first: bool,
    last: bool,
) -> Estimate:
    """Measure a candidate without charging a line's entry or exit more than once."""
    counts = _scan(text)
    actions = 0
    reaction_ms = 450 if first and reaction else 0
    silent = not (counts.syllables or counts.words)
    delivery: Delivery = "silence" if silent else "neutral"
    pause_ms = max(240, counts.pause) if silent else counts.pause
    natural = minimum = 0
    if kind == "dialogue":
        percent = 100
        if emotion:
            for pattern, style, scale, lead in _STYLES:
                if pattern.search(emotion):
                    delivery, percent = style, scale
                    if first:
                        reaction_ms += lead
                    break
            if first and _HOLD.search(emotion):
                reaction_ms += 700
            elif first and _MOVE.search(emotion):
                reaction_ms += 250
        if last:
            pause_ms += round(pace.gap * 1000)
        if not silent:
            natural, minimum = _speech(counts, pace, percent)
            if first and last:
                # Preserve the legacy complete-utterance floor, not a surcharge per slice.
                minimum = max(minimum, 700 - pause_ms)
                natural = max(natural, 800 - pause_ms)
    elif not silent:
        natural, minimum, actions, pause_ms = _movement(text, counts, pace)
        delivery = "action" if actions else "silence"
    fixed = pause_ms + reaction_ms
    return Estimate(
        natural_ms=max(natural, minimum) + fixed,
        minimum_ms=minimum + fixed,
        pause_ms=pause_ms,
        reaction_ms=reaction_ms,
        cjk=counts.cjk,
        words=counts.words,
        digits=counts.digits,
        actions=actions,
        delivery=delivery,
    )
