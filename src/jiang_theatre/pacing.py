"""Speech-safe timing, semantic dialogue chunking, and episode budget fitting."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

from jiang_theatre.models import EngineOptions, Scene, SourceLine

MAX_SPEECH_CPS = 7.6
MIN_SEGMENT_SECONDS = 5.0
FIT_MIN = 0.22
FIT_MAX = 2.4
_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_SENTENCE_PUNCTUATION = "。！？!?；;…．."


@dataclass(frozen=True)
class PacePreset:
    key: str
    cps: float
    gap: float
    action_seconds: float
    shot_seconds: float


PRESETS = {
    "vertical": PacePreset("vertical", 6.2, 0.25, 1.15, 2.1),
    "standard": PacePreset("standard", 5.2, 0.50, 1.70, 2.8),
    "horizontal": PacePreset("horizontal", 4.3, 0.85, 2.50, 4.0),
}
_ASPECT_PRESET = {"9:16": "vertical", "16:9": "horizontal", "4:3": "standard", "1:1": "standard"}


@dataclass(frozen=True)
class Piece:
    """A traceable utterance/action chunk; one source line may own several chunks."""

    chunk_id: str
    line: SourceLine
    part: int
    text: str
    base_seconds: float

    def seconds(self, fit: float) -> float:
        if self.line.kind == "dialogue":
            cjk, other = character_counts(self.text)
            floor = max(0.7, cjk / MAX_SPEECH_CPS + other / 20 + 0.10)
            return max(floor, self.base_seconds * fit)
        return max(0.5, self.base_seconds * fit)


@dataclass(frozen=True)
class Bucket:
    pieces: tuple[Piece, ...]

    def seconds(self, fit: float) -> float:
        return sum(piece.seconds(fit) for piece in self.pieces)


@dataclass(frozen=True)
class EpisodePlan:
    fit: float
    natural_seconds: float
    effective_seconds: float
    shortest_seconds: float
    feasible: bool


def pace_for(options: EngineOptions) -> PacePreset:
    key = options.pace_mode if options.pace_mode != "auto" else _ASPECT_PRESET[options.aspect]
    return PRESETS[key]


def character_counts(text: str) -> tuple[int, int]:
    cjk = len(_CJK_RE.findall(text))
    return cjk, max(0, len(text) - cjk)


def split_dialogue(text: str, max_chars: int) -> tuple[str, ...]:
    """Split before timing, so no dialogue is ever compressed into an impossible cap."""

    remaining = text.strip()
    if not remaining:
        return ()
    chunks: list[str] = []
    while len(remaining) > max_chars:
        window = remaining[: max_chars + 1]
        minimum = max(8, int(max_chars * 0.45))
        candidates = [window.rfind(mark, minimum) + 1 for mark in _SENTENCE_PUNCTUATION]
        cut = max(candidates)
        if cut <= 0:
            cut = window.rfind(" ", minimum)
        if cut <= 0:
            cut = max_chars
        chunks.append(remaining[:cut].strip())
        remaining = remaining[cut:].strip()
    if remaining:
        chunks.append(remaining)
    return tuple(chunk for chunk in chunks if chunk)


def line_base_seconds(line: SourceLine, text: str, pace: PacePreset) -> float:
    if line.kind == "action":
        cjk, other = character_counts(text)
        descriptive = cjk / 18 + other / 36
        return max(pace.action_seconds, descriptive)
    cjk, other = character_counts(text)
    return max(0.8, cjk / pace.cps + other / 13 + pace.gap)


def pieces_for_scene(scene: Scene, options: EngineOptions) -> tuple[Piece, ...]:
    pace = pace_for(options)
    pieces: list[Piece] = []
    for line in scene.lines:
        texts = (
            split_dialogue(line.text, options.max_dialogue_chars)
            if line.kind == "dialogue"
            else (line.text,)
        )
        for part, text in enumerate(texts, start=1):
            pieces.append(
                Piece(
                    chunk_id=f"{line.line_id}.{part}",
                    line=line,
                    part=part,
                    text=text,
                    base_seconds=line_base_seconds(line, text, pace),
                )
            )
    return tuple(pieces)


def build_buckets(
    pieces: tuple[Piece, ...], options: EngineOptions, fit: float
) -> tuple[Bucket, ...]:
    if not pieces:
        return ()
    buckets: list[Bucket] = []
    current: list[Piece] = []
    elapsed = 0.0
    threshold = options.segment_seconds * 0.92
    for piece in pieces:
        current.append(piece)
        elapsed += piece.seconds(fit)
        if elapsed >= threshold:
            buckets.append(Bucket(tuple(current)))
            current = []
            elapsed = 0.0
    if current:
        buckets.append(Bucket(tuple(current)))
    if len(buckets) >= 2:
        last_duration = buckets[-1].seconds(fit)
        combined = buckets[-2].seconds(fit) + last_duration
        if (
            last_duration < options.segment_seconds * 0.45
            and combined <= options.segment_seconds * 1.25
        ):
            merged = Bucket(buckets[-2].pieces + buckets[-1].pieces)
            buckets = [*buckets[:-2], merged]
    return tuple(buckets)


def projected_seconds(scenes: tuple[Scene, ...], options: EngineOptions, fit: float) -> float:
    total = 0.0
    for scene in scenes:
        for bucket in build_buckets(pieces_for_scene(scene, options), options, fit):
            total += max(MIN_SEGMENT_SECONDS, bucket.seconds(fit))
    return total


def fit_episode(scenes: tuple[Scene, ...], options: EngineOptions) -> EpisodePlan:
    natural = projected_seconds(scenes, options, 1.0)
    shortest = projected_seconds(scenes, options, FIT_MIN)
    if natural <= options.episode_target_seconds or natural == 0:
        return EpisodePlan(
            1.0, natural, natural, shortest, natural <= options.episode_target_seconds
        )

    low, high = FIT_MIN, 1.0
    for _ in range(18):
        middle = (low + high) / 2
        if projected_seconds(scenes, options, middle) <= options.episode_target_seconds:
            low = middle
        else:
            high = middle
    fit = round(low, 4)
    effective = projected_seconds(scenes, options, fit)
    return EpisodePlan(
        fit=fit,
        natural_seconds=natural,
        effective_seconds=effective,
        shortest_seconds=shortest,
        feasible=effective <= options.episode_target_seconds + 0.11,
    )


def stable_int(*parts: object) -> int:
    payload = "\x1f".join(str(part) for part in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")


def round_tenth(value: float) -> float:
    return math.floor(value * 10 + 0.5) / 10
