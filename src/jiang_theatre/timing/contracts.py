"""Integer clocks for 3B. The timing namespace never reuses a legacy camera ID."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from jiang_theatre.beats.contracts import UnitId
from jiang_theatre.models import ContractModel, EngineOptions
from jiang_theatre.pacing import pace_for
from jiang_theatre.provenance import Millis, Origin, Positive
from jiang_theatre.timing.meter import Estimate

Offset = Annotated[int, Field(strict=True, ge=0)]
Budget = Annotated[int, Field(strict=True, ge=1, le=3_600_000)]
Cut = Literal["sentence", "clause", "space", "word", "forced", "line_end"]
Pace = Literal["vertical", "standard", "horizontal"]


class EpisodeTarget(ContractModel):
    episode: Positive
    target_ms: Budget


class TimingOptions(ContractModel):
    segment_ms: int = Field(default=15_000, strict=True, ge=4_000, le=45_000)
    target_ms: Budget = 180_000
    targets: tuple[EpisodeTarget, ...] = ()
    pace_mode: Pace = "vertical"
    max_dialogue_chars: int = Field(default=72, strict=True, ge=24, le=120)

    @model_validator(mode="after")
    def unique_targets(self) -> Self:
        ids = [t.episode for t in self.targets]
        if ids != sorted(set(ids)):
            raise ValueError("逐集目标须按集号升序且不能重复")
        return self

    @classmethod
    def from_engine(cls, options: EngineOptions) -> Self:
        return cls.model_validate(
            {
                # A fractional millisecond of an inherited upper bound cannot be spent.
                "segment_ms": int(Decimal(str(options.segment_seconds)) * 1000),
                "target_ms": int(Decimal(str(options.episode_target_seconds)) * 1000),
                "pace_mode": pace_for(options).key,
                "max_dialogue_chars": options.max_dialogue_chars,
            }
        )


class TimedPiece(ContractModel):
    """Half-open Python code point range into SourceLine.text. No stripped whitespace."""

    unit_id: UnitId
    line_id: Positive
    source_line: Positive
    part: Positive
    span: tuple[Offset, Positive]
    text: str = Field(min_length=1, max_length=100_000)
    cut: Cut
    estimate: Estimate
    duration_ms: Positive

    @model_validator(mode="after")
    def valid_range(self) -> Self:
        if self.span[1] - self.span[0] != len(self.text) or (self.part == 1) != (self.span[0] == 0):
            raise ValueError("字符切片长度或起始片序不符")
        if not self.estimate.minimum_ms <= self.duration_ms <= self.estimate.natural_ms:
            raise ValueError("片段超出可播区间")
        if self.part > 1 and self.estimate.reaction_ms:
            raise ValueError("非首片重复计入反应")
        return self


class TimedShot(ContractModel):
    shot_id: Positive
    start_ms: Millis
    end_ms: Positive
    pieces: tuple[TimedPiece, ...] = Field(min_length=1)

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @model_validator(mode="after")
    def validate_shot(self) -> Self:
        if self.duration_ms != sum(p.duration_ms for p in self.pieces):
            raise ValueError("排时镜头与片长不符")
        if any(p.unit_id != self.pieces[0].unit_id for p in self.pieces):
            raise ValueError("排时镜头跨叙事单元")
        return self


class TimedSegment(ContractModel):
    segment_id: Positive
    scene: Positive
    start_ms: Millis
    end_ms: Positive
    shots: tuple[TimedShot, ...] = Field(min_length=1)

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @model_validator(mode="after")
    def validate_segment(self) -> Self:
        cursor = self.start_ms
        for shot in self.shots:
            if shot.start_ms != cursor:
                raise ValueError("镜头时钟有空隙或重叠")
            cursor = shot.end_ms
        if cursor != self.end_ms:
            raise ValueError("镜头与分段终点不符")
        return self


class TimedEpisode(ContractModel):
    episode: Positive
    start_ms: Millis
    end_ms: Millis
    target_ms: Budget
    minimum_ms: Millis
    natural_ms: Millis
    duration_ms: Millis
    shortfall_ms: Millis
    feasible: StrictBool
    segments: tuple[TimedSegment, ...]

    @model_validator(mode="after")
    def validate_budget(self) -> Self:
        cursor = self.start_ms
        natural = minimum = 0
        for segment in self.segments:
            if segment.start_ms != cursor:
                raise ValueError("生成分段时间不连续")
            cursor = segment.end_ms
            for shot in segment.shots:
                for piece in shot.pieces:
                    natural += piece.estimate.natural_ms
                    minimum += piece.estimate.minimum_ms
        if (
            self.end_ms != cursor
            or self.duration_ms != cursor - self.start_ms
            or self.natural_ms != natural
            or self.minimum_ms != minimum
            or self.duration_ms != max(minimum, min(natural, self.target_ms))
            or self.shortfall_ms != max(0, minimum - self.target_ms)
            or self.feasible != (minimum <= self.target_ms)
        ):
            raise ValueError("集时长、可行性或预算差额不符")
        return self


class ShotTrace(ContractModel):
    episode: Positive
    scene: Positive
    segment_id: Positive
    shot_id: Positive
    start_ms: Millis
    end_ms: Positive
    unit_id: UnitId
    line_id: Positive
    source_line: Positive
    origin: Origin
    kind: Literal["dialogue", "action"]
    speaker: str | None
    voice: Literal["say", "vo"]
    emotion: str | None
    span: tuple[Offset, Positive]
    text: str
