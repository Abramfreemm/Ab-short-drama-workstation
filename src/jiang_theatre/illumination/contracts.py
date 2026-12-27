"""Versioned, source-preserving environment lighting records. No physical measurements."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from jiang_theatre.asset_pack.contracts import CardId
from jiang_theatre.blocking.geometry import Point
from jiang_theatre.illumination.evidence import SourceKind, Space, TimeOfDay, Weather
from jiang_theatre.illumination.geometry import LightPlacement, LightProjection
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Digest, Millis, Positive

Kelvin = Annotated[int, Field(strict=True, ge=1500, le=12000)]
Percent = Annotated[int, Field(strict=True, ge=0, le=100)]
Ratio = Annotated[int, Field(strict=True, ge=10, le=160)]
ManualField = Literal["key", "placement", "kelvin", "ratio_tenths", "softness", "dark_percent"]
Tone = Literal["冷", "暖", "中性"]
Direction = Literal["左", "右", "前", "后", "顶"]
Profile = Literal[
    "办公",
    "医疗",
    "住宅",
    "餐饮",
    "站台",
    "车库",
    "车厢",
    "审讯",
    "古建",
    "教室",
    "滨水",
    "商业",
    "街道",
    "室内",
    "室外",
    "待定",
]


class SceneLightEdit(ContractModel):
    """Preferences are scoped to a scene. They never change source light switches."""

    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    scene: Positive
    reason: str = Field(min_length=1, max_length=240, pattern=r"\S")
    key: SourceKind | None = None
    placement: LightPlacement | None = None
    kelvin: Kelvin | None = None
    ratio_tenths: Ratio | None = None
    softness: Percent | None = None
    dark_percent: Percent | None = None

    @model_validator(mode="after")
    def scope(self) -> Self:
        if all(x is None for x in (self.key, self.ratio_tenths, self.softness, self.dark_percent)):
            raise ValueError("灯位和色温须指明光源；至少给出一项照明设置")
        if (self.placement or self.kelvin) and not self.key:
            raise ValueError("指定灯位或色温须选定光源")
        if self.dark_percent == 100:
            raise ValueError("有光时暗部不能为 100%，黑场须由剧本触发")
        return self


class LightOptions(ContractModel):
    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    kind: Literal["jiang-theatre-light-options"] = "jiang-theatre-light-options"
    schema_version: Literal["1.0"] = "1.0"
    expected_head: Digest | None = None
    scenes: tuple[SceneLightEdit, ...] = Field(default=(), max_length=512)

    @model_validator(mode="after")
    def bound(self) -> Self:
        if self.scenes and not self.expected_head:
            raise ValueError("人工布光需绑定当前导演版本摘要")
        if len({e.scene for e in self.scenes}) != len(self.scenes):
            raise ValueError("同一场的布光建议应合并为一项")
        return self


class Emitter(ContractModel):
    source: SourceKind
    basis: Literal["script", "proposal", "manual"]
    placement: LightPlacement
    placement_basis: Literal["rule", "side", "manual"]
    kelvin: Kelvin
    kelvin_basis: Literal["rule", "color", "manual"]
    color: Tone | None = None
    direction: Direction | None = None
    evidence: tuple[Positive, ...] = ()

    @model_validator(mode="after")
    def grounded(self) -> Self:
        if self.basis == "script" and not self.evidence:
            raise ValueError("明示光源缺少原词依据")
        if self.kelvin_basis == "color" and not self.color:
            raise ValueError("色调依据缺失")
        if self.placement_basis == "side" and not self.direction:
            raise ValueError("光向依据缺失")
        return self


class LightState(ContractModel):
    """One continuous setup. First emitter is key; no emitters means no invented key."""

    state_id: Positive
    scene: Positive
    space: Space | None = None
    time: TimeOfDay | None = None
    weather: Weather | None = None
    power: Literal["unknown", "on", "off"] = "unknown"
    mode: Literal["lit", "blackout", "unlit"]
    sources: tuple[Emitter, ...]
    ratio_tenths: Ratio | None = None
    softness: Percent | None = None
    dark_percent: Percent | None = None
    fill: str = Field(min_length=1, max_length=180)
    guidance: str = Field(min_length=1, max_length=240)
    evidence: tuple[Positive, ...] = ()
    manual_fields: tuple[ManualField, ...] = ()
    triggered_by: tuple[Positive, ...] = ()

    @property
    def key(self) -> Emitter | None:
        return self.sources[0] if self.sources else None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if len({x.source for x in self.sources}) != len(self.sources):
            raise ValueError("同一类光源重复")
        if self.mode == "lit":
            if (
                not self.sources
                or self.ratio_tenths is None
                or self.softness is None
                or self.dark_percent is None
                or self.dark_percent == 100
            ):
                raise ValueError("有光方案缺少来源或参考参数")
        elif (
            self.sources
            or self.ratio_tenths is not None
            or self.softness is not None
            or self.dark_percent != (100 if self.mode == "blackout" else None)
            or self.manual_fields
        ):
            raise ValueError("无可用主光时不可虚构光向、补光、光比或色温")
        return self


class SceneLighting(ContractModel):
    episode: Positive
    scene: Positive
    source_line: Positive
    header: str
    profile: Profile
    card_id: CardId | None = None
    revision: Positive | None = None
    header_evidence: tuple[Positive, ...]
    state_ids: tuple[Positive, ...] = Field(min_length=1)
    group_ids: tuple[Positive, ...]
    frame_ids: tuple[Positive, ...]


class PersonLight(ContractModel):
    name: str = Field(min_length=1, max_length=240)
    character_id: CardId | None = None
    image_number: Positive
    mark: Point
    facing: Annotated[int, Field(strict=True, ge=0, lt=360)] | None = None
    light: LightProjection


class LightView(ContractModel):
    state_id: Positive
    camera: Point
    aim: Point
    rays: tuple[LightProjection, ...]
    people: tuple[PersonLight, ...]

    @model_validator(mode="after")
    def unique(self) -> Self:
        if (self.people and not self.rays) or len({p.name for p in self.people}) != len(
            self.people
        ):
            raise ValueError("受光人物重复或光源缺失")
        return self


class FrameLighting(ContractModel):
    frame_id: Positive
    episode: Positive
    scene: Positive
    group_id: Positive
    shot_id: Positive
    timing_id: Positive
    line_id: Positive
    source_line: Positive
    part: Positive
    start_ms: Millis
    end_ms: Positive
    opening: LightView
    closing: LightView
    evidence: tuple[Positive, ...]
    steps: tuple[Positive, ...]

    @model_validator(mode="after")
    def continuity(self) -> Self:
        if (
            self.start_ms >= self.end_ms
            or self.opening.state_id + len(self.steps) != self.closing.state_id
            or any(s != self.opening.state_id + i for i, s in enumerate(self.steps, 1))
        ):
            raise ValueError("灯态序号或原片时钟断开")
        return self


IssueCode = Literal[
    "unknown_space",
    "unknown_time",
    "contradiction",
    "empty_scene",
    "no_key",
    "mains_off",
    "ambiguous",
    "flicker",
    "sun_at_night",
    "manual_conflict",
    "projection",
    "split_cue",
    "unused_key",
    "weather_change",
    "underground",
]


class LightIssue(ContractModel):
    level: Literal["warning", "error"]
    code: IssueCode
    scene: Positive
    frame_id: Positive | None = None
    evidence_id: Positive | None = None
    detail: str = Field(min_length=1, max_length=240)
