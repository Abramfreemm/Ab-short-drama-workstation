"""Camera-only decisions. C (camera) IDs and T (timing) IDs are different namespaces."""

from __future__ import annotations

from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from jiang_theatre.camera.cues import VisualCue
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Millis, Positive

Size = Literal["大远景", "远景", "全景", "中景", "近景", "特写", "大特写"]
Angle = Literal["平视", "俯拍", "仰拍", "侧面", "过肩", "主观", "背面"]
Move = Literal["固定", "缓推", "后拉", "横移", "跟拍", "小弧环绕"]
Purpose = Literal[
    "建立",
    "发言",
    "双人关系",
    "反打",
    "听者",
    "反应",
    "动作",
    "道具",
    "细节",
    "画外音",
    "远端对白",
    "声源切换",
    "未署名",
    "留白",
]
Audio = Literal["无对白", "同期", "画外音", "画外续声", "远端", "混合声源", "未署名"]
Role = Literal[
    "speaker", "listener", "pair", "actor", "prop", "detail", "environment", "action", "anonymous"
]
Name = Annotated[str, Field(min_length=1, max_length=40)]


class CameraOptions(ContractModel):
    density: Literal["auto", "sparse", "dense"] = "auto"
    variant: int = Field(default=1, strict=True, ge=1, le=1000)
    seed: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"\S")


class Focus(ContractModel):
    """Pair only from recent on-site speech or an explicit gaze target in a stage note."""

    role: Role
    label: str = Field(min_length=1, max_length=240)
    partner: Name | None = None
    context_id: Positive | None = None

    @model_validator(mode="after")
    def check_context(self) -> Self:
        if (self.context_id and not self.partner) or self.partner == self.label:
            raise ValueError("关系主体缺少对手或人物相同")
        if self.partner and self.context_id is None and self.role != "pair":
            raise ValueError("只有括注明确点名的双人镜能省略历史发言依据")
        if self.role in ("pair", "listener") and not self.partner:
            raise ValueError("双人或听者构图缺少对手")
        if self.partner and self.role not in ("pair", "speaker", "listener"):
            raise ValueError("非对话构图不能指定对手")
        return self


class CameraShot(ContractModel):
    shot_id: Positive
    episode: Positive
    scene: Positive
    segment_id: Positive
    timing_ids: tuple[Positive, ...] = Field(min_length=1)
    source_lines: tuple[Positive, ...] = Field(min_length=1)
    start_ms: Millis
    end_ms: Positive
    establishing: StrictBool
    purpose: Purpose
    focus: Focus
    speaker: Name | None = None
    audio: Audio
    size: Size
    angle: Angle
    movement: Move
    cues: tuple[VisualCue, ...]
    reasons: tuple[Annotated[str, Field(min_length=1, max_length=240)], ...] = Field(min_length=3)

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @model_validator(mode="after")
    def check_design(self) -> Self:
        if self.end_ms <= self.start_ms or any(a + 1 != b for a, b in pairwise(self.timing_ids)):
            raise ValueError("摄影镜号范围或时间区间不连续")
        if self.focus.context_id and self.focus.context_id >= self.timing_ids[0]:
            raise ValueError("对手依据必须来自较早的同场排时镜")
        if (
            self.focus.partner
            and not self.focus.context_id
            and not any(
                c.kind == "actor" and c.field == "emotion" and c.excerpt == self.focus.partner
                for c in self.cues
            )
        ):
            raise ValueError("双人镜对手缺少当前括注或历史依据")
        if self.angle == "过肩" and (not self.focus.partner or self.focus.role != "speaker"):
            raise ValueError("过肩需要明确的对手和发言人")
        if self.angle == "主观" and not any(c.kind == "gaze" for c in self.cues):
            raise ValueError("主观机位须有视线依据")
        if self.movement == "跟拍" and not any(c.kind == "motion" for c in self.cues):
            raise ValueError("跟拍须有可见位移")
        if self.duration_ms < 1800 and self.movement != "固定":
            raise ValueError("短镜不能强加运镜")
        if self.focus.role == "prop" and not any(
            c.excerpt == self.focus.label and c.kind in ("prop", "interaction") for c in self.cues
        ):
            raise ValueError("道具主体缺少当前切片内的可见证据")
        if self.focus.role == "actor" and not any(
            c.kind == "actor" and c.excerpt == self.focus.label for c in self.cues
        ):
            raise ValueError("动作主体缺少姓名依据")
        if self.focus.role == "detail" and not any(
            c.kind == "detail" and c.excerpt == self.focus.label for c in self.cues
        ):
            raise ValueError("细节主体缺少当前动作依据")
        if self.focus.role == "listener" and (
            self.speaker != self.focus.partner or self.audio != "画外续声"
        ):
            raise ValueError("听者不能代替原发言人说话")
        if self.audio == "画外续声" and (
            self.speaker is None or self.focus.role not in ("listener", "prop", "detail")
        ):
            raise ValueError("画外续声需要原发言人及明确切出目标")
        if self.audio == "无对白" and self.speaker is not None:
            raise ValueError("有发言人时不得删除对白")
        if self.audio == "同期" and (
            self.speaker is None
            or self.focus.label != self.speaker
            or self.focus.role not in ("speaker", "pair")
        ):
            raise ValueError("同期对白与发言主体不符")
        if self.audio in ("画外音", "远端", "未署名", "混合声源") and self.focus.role not in (
            "environment",
            "anonymous",
        ):
            raise ValueError("语音不足以证明人物出镜")
        return self


ChangeField = Literal["切点", "目的", "主体", "声音", "景别", "机位", "运镜"]


class CameraChange(ContractModel):
    timing_id: Positive
    before_id: Positive
    after_id: Positive
    fields: tuple[ChangeField, ...] = Field(min_length=1)
