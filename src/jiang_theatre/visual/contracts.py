"""Immutable preferences, protected references and effective, per-piece style notes."""

from __future__ import annotations

from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, StrictBool, model_validator

from jiang_theatre.asset_pack.contracts import CardId
from jiang_theatre.camera.contracts import Angle, Move, Role, Size
from jiang_theatre.models import ContractModel
from jiang_theatre.production.contracts import Label
from jiang_theatre.provenance import Digest, Millis, Positive
from jiang_theatre.visual.evidence import StyleCue
from jiang_theatre.visual.profiles import StyleProfile

Reason = Annotated[str, Field(strict=True, min_length=1, max_length=240, pattern=r"\S")]
Scope = Literal["global", "scene", "shot"]
Basis = Literal["asset", "script", "global", "scene", "shot", "disabled", "protected", "unknown"]
Guard = Literal[
    "locked",
    "blackout",
    "unlit",
    "transition",
    "light_error",
    "mixed",
    "disabled",
    "unresolved",
    "unmapped",
    "conflict",
]
Code = Literal["protected", "medium", "treatment", "asset_lock", "unmapped"]


class StyleEdit(ContractModel):
    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    scene: Positive | None = None
    shot_id: Positive | None = None
    reason: Reason
    profile: StyleProfile | None = None
    disable: StrictBool = False

    @model_validator(mode="after")
    def one_target(self) -> Self:
        if (self.scene is None) == (self.shot_id is None):
            raise ValueError("请选择一个场次或摄影镜")
        if self.disable == (self.profile is not None):
            raise ValueError("请指定风格快照或仅关闭补充表达")
        return self


class StyleOptions(ContractModel):
    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    kind: Literal["jiang-theatre-style-options"] = "jiang-theatre-style-options"
    schema_version: Literal["1.0"] = "1.0"
    expected_context: Digest | None = None
    enabled: StrictBool = True
    profile: StyleProfile | None = None
    edits: tuple[StyleEdit, ...] = Field(default=(), max_length=512)

    @model_validator(mode="after")
    def bound(self) -> Self:
        if self.edits and not self.expected_context:
            raise ValueError("局部风格表必须绑定声音父版本")
        if len({(e.scene, e.shot_id) for e in self.edits}) != len(self.edits):
            raise ValueError("同一风格范围不能重复设置")
        if not self.enabled and (self.profile or self.edits):
            raise ValueError("全局关闭时不能同时指定风格或局部请求")
        return self


class StyleRevision(ContractModel):
    version: Positive
    reason: Reason
    restored_from: Positive | None = None
    options: StyleOptions
    head: Digest


class StyleBinding(ContractModel):
    """A visual reference, not proof of a visible face. Look and identity locks both count."""

    image_number: Positive
    card_id: CardId | None = None
    revision: Positive | None = None
    character_id: CardId | None = None
    locked: tuple[CardId, ...]


class StyleNote(ContractModel):
    profile_id: Digest
    surface: Label
    separation: Label
    palette_use: Label
    continuity: Label


class StyleFrame(ContractModel):
    frame_id: Positive
    episode: Positive
    scene: Positive
    group_id: Positive
    shot_id: Positive
    timing_id: Positive
    source_line: Positive
    line_id: Positive
    part: Positive
    start_ms: Millis
    end_ms: Positive
    size: Size
    angle: Angle
    movement: Move
    role: Role
    people: tuple[Label, ...]
    bindings: tuple[StyleBinding, ...]
    state_ids: tuple[Positive, ...] = Field(min_length=1)
    evidence: tuple[Positive, ...]
    basis: Basis
    guards: tuple[Guard, ...]
    note: StyleNote | None = None

    @model_validator(mode="after")
    def safe(self) -> Self:
        if self.end_ms <= self.start_ms:
            raise ValueError("视觉片时码无效")
        if bool(self.guards) == (self.note is not None):
            raise ValueError("受保护片不得附带风格建议；空建议必须说明原因")
        if self.note and self.basis in ("protected", "unknown", "disabled"):
            raise ValueError("建议与风格依据冲突")
        if len(set(self.people)) != len(self.people) or len(set(self.evidence)) != len(
            self.evidence
        ):
            raise ValueError("人物或原文依据重复")
        if any(b.image_number >= c.image_number for b, c in pairwise(self.bindings)):
            raise ValueError("图位必须有序且不重复")
        return self


class StyleIssue(ContractModel):
    scope: Scope
    target: Positive | None = None
    frame_id: Positive
    code: Code
    detail: Label


class StyleTrack(ContractModel):
    cues: tuple[StyleCue, ...] = Field(max_length=20000)
    profiles: tuple[StyleProfile, ...]
    frames: tuple[StyleFrame, ...] = Field(min_length=1)
    issues: tuple[StyleIssue, ...] = ()
