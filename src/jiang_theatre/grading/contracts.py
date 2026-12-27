"""Immutable narrative recommendations, strictly separate from the physical lighting track."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, StrictBool, model_validator

from jiang_theatre.grading.signals import Axes, Signal
from jiang_theatre.illumination.contracts import Kelvin, Percent, Ratio
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Digest, Millis, Positive

Axis = Literal["tension", "pressure", "intimacy"]
Accent = Literal["contrast", "compression", "warmth"]
Gate = Literal[
    "ordinary",
    "disabled",
    "blocked",
    "dark",
    "transition",
    "protected",
    "below_threshold",
    "adjacent",
    "cooldown",
    "quota",
    "selected",
    "limited",
]


class GradeEdit(ContractModel):
    """Manual target values, not forced changes in source lighting or immediate jumps."""

    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    frame_id: Positive
    reason: str = Field(strict=True, min_length=1, max_length=240, pattern=r"\S")
    tension: Percent | None = None
    pressure: Percent | None = None
    intimacy: Percent | None = None
    accent: Literal["auto", "request", "off"] = "auto"

    @model_validator(mode="after")
    def active(self) -> Self:
        if (
            self.accent == "auto"
            and self.tension is None
            and self.pressure is None
            and self.intimacy is None
        ):
            raise ValueError("至少给出一个情绪目标或明确的强调选择")
        return self


class GradeOptions(ContractModel):
    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    kind: Literal["jiang-theatre-grade-options"] = "jiang-theatre-grade-options"
    schema_version: Literal["1.0"] = "1.0"
    expected_context: Digest | None = None
    edits: tuple[GradeEdit, ...] = Field(default=(), max_length=512)
    strength: Percent = 75
    attack_ms: int = Field(default=650, strict=True, ge=100, le=6000)
    release_ms: int = Field(default=1700, strict=True, ge=100, le=12000)
    peak_threshold: int = Field(default=56, strict=True, ge=40, le=100)
    max_accents: int = Field(default=2, strict=True, ge=0, le=8)
    gap_ms: int = Field(default=3000, strict=True, ge=0, le=60000)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if self.edits and not self.expected_context:
            raise ValueError("人工调节必须绑定当前照明方案")
        if len({item.frame_id for item in self.edits}) != len(self.edits):
            raise ValueError("同一个原文片只能设置一次")
        if self.attack_ms > self.release_ms:
            raise ValueError("回落时间不能短于起势时间")
        return self


class GradePoint(ContractModel):
    """An effective display recommendation. All source identities live in the referenced L."""

    state_id: Positive
    mode: Literal["lit", "blackout", "unlit"]
    look_kelvin: Kelvin | None = None
    ratio_tenths: Ratio | None = None
    softness: Percent | None = None
    dark_percent: Percent | None = None

    @model_validator(mode="after")
    def complete(self) -> Self:
        if self.mode == "lit":
            if (
                None in (self.look_kelvin, self.ratio_tenths, self.softness, self.dark_percent)
                or self.dark_percent == 100
            ):
                raise ValueError("有光时缺少影调参数")
        elif (
            self.look_kelvin is not None
            or self.ratio_tenths is not None
            or self.softness is not None
            or self.dark_percent != (100 if self.mode == "blackout" else None)
        ):
            raise ValueError("无主光时禁止新增影调参数")
        return self


class GradeFrame(ContractModel):
    frame_id: Positive
    scene: Positive
    episode: Positive
    shot_id: Positive
    group_id: Positive
    timing_id: Positive
    source_line: Positive
    part: Positive
    start_ms: Millis
    end_ms: Positive
    signal: Signal
    target: Axes
    start: Axes
    end: Axes
    manual: StrictBool
    dominant: Axis
    peak: StrictBool
    gate: Gate
    accent: Accent | None = None
    opening: GradePoint
    steps: tuple[GradePoint, ...]
    closing: GradePoint
    protected: tuple[Literal["kelvin", "ratio_tenths", "softness", "dark_percent"], ...] = ()

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.signal.frame_id != self.frame_id or self.end_ms <= self.start_ms:
            raise ValueError("情绪片号或时码不符")
        if (self.accent is not None) != (self.gate == "selected"):
            raise ValueError("强调与选择结果不符")
        if self.steps:
            if self.closing != self.steps[-1] or any(
                p.state_id != self.opening.state_id + i for i, p in enumerate(self.steps, 1)
            ):
                raise ValueError("片内灯态与影调顺序不一致")
        elif self.opening.state_id != self.closing.state_id:
            raise ValueError("缺少灯态过渡")
        if self.accent and (self.steps or self.closing.mode != "lit"):
            raise ValueError("无光或切换光源时不能叠加强调")
        return self


class GradeScene(ContractModel):
    scene: Positive
    episode: Positive
    frame_ids: tuple[Positive, ...]
    peaks: tuple[Positive, ...]
    accents: tuple[Positive, ...]
    quota: Annotated[int, Field(strict=True, ge=0, le=8)]


class GradeIssue(ContractModel):
    frame_id: Positive
    code: Gate
    detail: str = Field(min_length=1, max_length=240)


class GradeTrack(ContractModel):
    frames: tuple[GradeFrame, ...] = Field(min_length=1)
    scenes: tuple[GradeScene, ...] = Field(min_length=1)
    issues: tuple[GradeIssue, ...] = ()
