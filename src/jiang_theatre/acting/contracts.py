"""4C contracts. A shot can have several fragments and several referenced people."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import ConfigDict, Field, StrictBool, model_validator

from jiang_theatre.acting.directions import Channel, Role, Suggestion, Tone
from jiang_theatre.acting.evidence import ActingCue
from jiang_theatre.asset_pack.contracts import CardId, Label
from jiang_theatre.blocking.contracts import Pose
from jiang_theatre.camera.contracts import Angle, Audio, Size
from jiang_theatre.illumination.contracts import Percent
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Digest, Millis, Positive


class ActingEdit(ContractModel):
    """Scoped, finite choices. No freeform action injection or speaker edits."""

    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    frame_id: Positive
    actor: Label
    reason: str = Field(min_length=1, max_length=240, pattern=r"\S")
    disable: StrictBool = False
    tone: Tone | None = None
    intensity: Percent | None = None
    suppress: tuple[Channel, ...] = ()

    @model_validator(mode="after")
    def meaningful(self) -> Self:
        changed = self.tone is not None or self.intensity is not None or bool(self.suppress)
        if self.tone == "neutral" and self.intensity:
            raise ValueError("中性留白不能要求正强度的补充表演")
        if self.disable == changed:
            raise ValueError("请在关闭补充表演或指定调节参数中选择一种")
        if len(set(self.suppress)) != len(self.suppress):
            raise ValueError("禁止的表演通道重复")
        return self


class ActingOptions(ContractModel):
    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    kind: Literal["jiang-theatre-acting-options"] = "jiang-theatre-acting-options"
    schema_version: Literal["1.0"] = "1.0"
    expected_context: Digest | None = None
    enabled: StrictBool = True
    edits: tuple[ActingEdit, ...] = Field(default=(), max_length=512)

    @model_validator(mode="after")
    def bound(self) -> Self:
        if self.edits and not self.expected_context:
            raise ValueError("人工表演表需要绑定原影调版本")
        if len({(e.frame_id, e.actor) for e in self.edits}) != len(self.edits):
            raise ValueError("同片同人只能设置一次")
        return self


Basis = Literal["direction", "dialogue", "reaction", "carry", "manual", "neutral", "grade"]
Guard = Literal[
    "unresolved",
    "dark",
    "transition",
    "back",
    "foreground",
    "explicit",
    "carry",
    "disabled",
    "short",
    "lighting_conflict",
    "ambiguous",
    "suppressed",
    "quiet",
    "exit",
    "locked",
]
Intent = Literal["deliver", "receive", "respond", "action", "support"]


class ActingMark(ContractModel):
    name: Label
    character_id: CardId | None = None
    image_number: Positive
    role: Role
    intent: Intent
    present_start: StrictBool
    present_end: StrictBool
    pose_in: Pose
    pose: Pose
    gaze: Label | None = None
    gaze_basis: Literal["explicit", "dialogue", "inherited", "none"]
    event_numbers: tuple[Positive, ...]
    cue_numbers: tuple[Positive, ...]
    continued_from: Positive | None = None
    tone: Tone
    basis: Basis
    intensity: Percent
    manual: StrictBool
    blocked: tuple[Channel, ...]
    guards: tuple[Guard, ...]
    suggestions: tuple[Suggestion, ...] = Field(max_length=2)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        channels = {s.channel for s in self.suggestions}
        if len(channels) != len(self.suggestions) or channels.intersection(self.blocked):
            raise ValueError("重复或已禁用的表演通道")
        if self.role in ("listener", "partner") and self.intent not in ("receive", "support"):
            raise ValueError("听者不能替代原发言人")
        if self.role == "speaker" and self.intent != "deliver":
            raise ValueError("同期说话人的任务不符")
        if self.basis == "direction" and not self.cue_numbers:
            raise ValueError("明示表演需要原词")
        if self.basis == "carry" and not self.continued_from:
            raise ValueError("接续缺少原片依据")
        if self.suggestions and (
            not self.intensity or self.tone == "neutral" or not self.present_end
        ):
            raise ValueError("不可向当前不可执行的角色追加表演")
        return self


class ActingFrame(ContractModel):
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
    size: Size
    angle: Angle
    speaker: str | None = None
    speaker_id: CardId | None = None
    channel: Audio
    cues: tuple[ActingCue, ...]
    actors: tuple[ActingMark, ...]

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start_ms >= self.end_ms or any(
            c.frame_id != self.frame_id
            or c.line_id != self.line_id
            or c.source_line != self.source_line
            for c in self.cues
        ):
            raise ValueError("表演片时码或证据位置不符")
        if len({a.name for a in self.actors}) != len(self.actors):
            raise ValueError("同片人物重复")
        for a in self.actors:
            if a.continued_from is not None and a.continued_from >= self.frame_id:
                raise ValueError("接续只能引用较早的原片")
            if any(i > len(self.cues) or self.cues[i - 1].actor != a.name for i in a.cue_numbers):
                raise ValueError("表演提示不能转给其他人")
            if a.role == "speaker" and (self.channel != "同期" or not self.speaker):
                raise ValueError("不能给非同期人物分配对白")
        return self


class ActingIssue(ContractModel):
    frame_id: Positive
    actor: Label
    code: Literal["protected", "conflict", "unavailable"]
    detail: str = Field(min_length=1, max_length=240)


class ActingTrack(ContractModel):
    frames: tuple[ActingFrame, ...] = Field(min_length=1)
    issues: tuple[ActingIssue, ...] = ()
