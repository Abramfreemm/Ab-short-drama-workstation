"""Split fields by offset, never with strip/split/join or substring lookups."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from unicodedata import category

from jiang_theatre.beats import NarrativeUnit
from jiang_theatre.models import SourceLine
from jiang_theatre.pacing import PRESETS
from jiang_theatre.timing.contracts import Cut, TimingOptions
from jiang_theatre.timing.meter import Estimate, measure, protected_spans

_SENTENCE = "。！？!?；;…．."
_CLAUSE = "、，,：:—"
_CLOSING = '”’」』）】)]》〉"'
_OPENING = "“‘「『（【([《〈"


@dataclass(frozen=True, slots=True)
class Fragment:
    unit: NarrativeUnit
    row: SourceLine
    part: int
    start: int
    end: int
    cut: Cut
    estimate: Estimate


def _boundaries(row: SourceLine) -> list[Cut]:
    """Classify each possible end offset once; keep lexical tokens together if possible."""
    text = row.text
    size = len(text)
    cuts: list[Cut] = ["forced"] * (size + 1)
    protected = bytearray(size + 1)
    abbreviated = set()
    for start, end in protected_spans(text, kind=row.kind):
        protected[start + 1 : end] = b"\x01" * (end - start - 1)
        if end < size and text[end - 1] in ".．":
            abbreviated.add(end)
    for i in range(1, size):
        before = text[i - 1]
        if protected[i]:
            continue
        if before in _SENTENCE and i not in abbreviated:
            cuts[i] = "sentence"
        elif before in _CLAUSE:
            cuts[i] = "clause"
        elif before.isspace() or before in _CLOSING:
            cuts[i] = cuts[i - 1] if cuts[i - 1] in ("sentence", "clause") else "space"
        else:
            cuts[i] = "word"
    for i in range(1, size):
        a, b = text[i - 1], text[i]
        if (
            a in _OPENING
            or b in _CLOSING + _SENTENCE + _CLAUSE
            or a == "\u200d"
            or b == "\u200d"
            or category(b) in {"Mn", "Mc", "Me", "Sk"}
            or b.isspace()
        ):
            cuts[i] = "forced"
    cuts[size] = "line_end"
    return cuts


def split_line(unit: NarrativeUnit, row: SourceLine, options: TimingOptions) -> Iterator[Fragment]:
    """Prefer real breaks. A measured hard cut is permitted for an oversized token."""
    text = row.text
    size = len(text)
    pace = PRESETS[options.pace_mode]
    limit = options.max_dialogue_chars if row.kind == "dialogue" else 256
    reaction = any(
        b.line_id == row.line_id
        and b.kind == "reaction"
        and (b.field == "emotion" or row.kind == "action")
        for b in unit.beats
    )
    start = 0
    part = 1
    cuts = _boundaries(row)
    soft_ms = min(options.segment_ms, round(pace.shot_seconds * 2000))

    def estimate(end: int) -> Estimate:
        return measure(
            text[start:end],
            kind=row.kind,
            emotion=row.emotion,
            reaction=reaction,
            pace=pace,
            first=start == 0,
            last=end == size,
        )

    while start < size:
        high = min(size, start + limit)
        upper = estimate(high)
        # Search only the bounded candidate window, then measure the actual chosen slice.
        # A partial abbreviation can cost more than a whole word. Never assume a fit
        # without checking it, even when the binary probe landed near a delimiter.
        if upper.natural_ms > options.segment_ms:
            lo = start
            while high - lo > 1:
                mid = (lo + high) // 2
                probe = estimate(mid)
                if probe.natural_ms <= options.segment_ms:
                    lo = mid
                else:
                    high = mid
            high = lo
            if high == start:
                raise ValueError(f"第{row.source_line}行的最小计时片超过单段上限")
            upper = estimate(high)
        end = high
        if high < size or upper.natural_ms > soft_ms:
            # Use a sentence/clause near the desired shot length. If all remaining
            # text fits, don't split just because a word or a character boundary exists.
            width = high - start
            goal = max(1, min(width, width * soft_ms // upper.natural_ms))
            # Without punctuation the longest prefix can leave just one syllable in
            # the final shot. Share that tail across the remaining windows instead.
            remaining = size - start
            windows = (remaining + width - 1) // width
            balanced = (remaining + windows - 1) // windows
            candidates: list[tuple[int, int, int]] = []
            for stop in range(start + 1, high + 1):
                label = cuts[stop]
                if label in ("line_end", "forced"):
                    continue
                consumed = stop - start
                if label in ("sentence", "clause"):
                    if consumed * 3 < goal and high == size:
                        continue
                    priority = 0 if label == "sentence" else 1
                    if consumed * 3 < goal and label == "clause":
                        priority = 3
                    distance = abs(consumed - goal)
                elif high < size:
                    priority = 2 if label == "space" else 4
                    distance = abs(balanced - consumed)
                else:
                    continue
                candidates.append((priority, distance, -stop))
            for _, _, negative in sorted(candidates):
                stop = -negative
                # A clause at the very end need not orphan the next full stop.
                if high == size and (size - stop < 2 or not text[stop:high].strip()):
                    continue
                probe = estimate(stop) if stop != high else upper
                if probe.natural_ms <= options.segment_ms:
                    end, upper = stop, probe
                    break
        yield Fragment(unit, row, part, start, end, cuts[end], upper)
        start = end
        part += 1
