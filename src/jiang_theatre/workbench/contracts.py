"""Minimal wire views. Only a shot query returns script text; no contract grants permission."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from jiang_theatre.asset_pack.contracts import CardId
from jiang_theatre.blocking.geometry import Point
from jiang_theatre.camera.contracts import Angle, Audio, Focus, Move, Purpose, Size
from jiang_theatre.director import Revision
from jiang_theatre.models import ContractModel
from jiang_theatre.production.contracts import Label, ProductionPiece
from jiang_theatre.provenance import Digest, Millis, Positive, digest

ProjectKey = Annotated[
    str, Field(strict=True, min_length=1, max_length=48, pattern=r"^[a-z0-9][a-z0-9_-]*$")
]


class Slot(ContractModel):
    number: Positive
    kind: Literal["scene", "person", "prop", "layout", "audio"]
    label: Label
    character_id: CardId | None = None
    card_id: CardId | None = None
    revision: Positive | None = None
    status: Literal["unresolved", "unlisted", "listed", "derived"]
    frames: tuple[Positive, ...] = Field(min_length=1)
    checksum: Digest | None = None

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (self.status in ("listed", "derived")) != (self.checksum is not None) or (
            self.kind == "layout"
        ) != (self.status == "derived"):
            raise ValueError("素材状态、类型或摘要不符")
        if (self.card_id is None) != (self.revision is None) or (
            self.status in ("listed", "unlisted")
        ) != (self.card_id is not None):
            raise ValueError("图位或音位缺少对应卡号与版本")
        return self


class Moment(ContractModel):
    frame_id: Positive
    start_ms: Millis
    end_ms: Positive
    speaker: Label | None = None
    channel: Audio
    start: Point
    end: Point
    aim_start: Point
    aim_end: Point


class ProjectHead(ContractModel):
    project: ProjectKey
    revision: Positive
    head: Digest


class ShotDesign(ContractModel):
    shot_id: Positive
    group_id: Positive
    episode: Positive
    scene: Positive
    locked: StrictBool
    focus: Focus
    purpose: Purpose
    angle: Angle
    size: Size
    movement: Move
    start_ms: Millis
    end_ms: Positive
    moments: tuple[Moment, ...] = Field(min_length=1)
    images: tuple[Slot, ...] = Field(min_length=1)
    audios: tuple[Slot, ...]

    @model_validator(mode="after")
    def scoped(self) -> Self:
        cursor = self.start_ms
        frames = set()
        for m in self.moments:
            if m.start_ms != cursor or m.end_ms <= cursor or m.frame_id in frames:
                raise ValueError("镜内时码或片号不一致")
            frames.add(m.frame_id)
            cursor = m.end_ms
        if cursor != self.end_ms:
            raise ValueError("镜头时长不符")
        for audio, slots in ((False, self.images), (True, self.audios)):
            numbers = [r.number for r in slots]
            if numbers != sorted(set(numbers)) or any(
                (r.kind == "audio") != audio or not frames.issuperset(r.frames) for r in slots
            ):
                raise ValueError("引用超出本镜或编号不符")
        return self


class ShotView(ProjectHead):
    kind: Literal["jiang-theatre-workbench-shot"] = "jiang-theatre-workbench-shot"
    schema_version: Literal["1.0"] = "1.0"
    shot: ShotDesign
    pieces: tuple[ProductionPiece, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def aligned(self) -> Self:
        if len(self.pieces) != len(self.shot.moments):
            raise ValueError("原文片数量不符")
        for p, m in zip(self.pieces, self.shot.moments, strict=True):
            if p.shot_id != self.shot.shot_id or (
                p.frame_id,
                p.start_ms,
                p.end_ms,
                p.channel,
                p.speaker,
            ) != (m.frame_id, m.start_ms, m.end_ms, m.channel, m.speaker):
                raise ValueError("原文片与镜号、时码或声音不符")
            if p.images != tuple(r.number for r in self.shot.images if p.frame_id in r.frames) or (
                (p.audio_number,) if p.audio_number else ()
            ) != tuple(r.number for r in self.shot.audios if p.frame_id in r.frames):
                raise ValueError("单镜图位或音位不符")
        return self


class DesignChange(ContractModel):
    before: ShotDesign
    after: ShotDesign


class ChangePreview(ContractModel):
    kind: Literal["jiang-theatre-workbench-preview"] = "jiang-theatre-workbench-preview"
    schema_version: Literal["1.0"] = "1.0"
    project: ProjectKey
    scope: Digest
    record: Revision
    changes: tuple[DesignChange, ...]
    review_id: Digest

    @classmethod
    def create(
        cls, project: str, scope: str, record: Revision, changes: tuple[DesignChange, ...]
    ) -> Self:
        # Only the internal draft lacks an ID. Validate the full payload before it can leave.
        draft = cls.model_construct(project=project, scope=scope, record=record, changes=changes)
        return cls.model_validate({**draft.model_dump(), "review_id": draft.fingerprint()})

    @property
    def applicable(self) -> bool:
        return not self.record.impact.conflicts and not self.record.impact.blocked_groups

    def fingerprint(self) -> str:
        return digest(
            "workbench/1.0\n" + self.model_dump_json(exclude={"review_id"}, exclude_none=True)
        )

    @model_validator(mode="after")
    def consistent(self) -> Self:
        impact = self.record.impact
        ids = tuple(sorted(set(impact.changed_shots + impact.locked + impact.unlocked)))
        if (
            tuple(c.before.shot_id for c in self.changes) != ids
            or tuple(c.after.shot_id for c in self.changes) != ids
        ):
            raise ValueError("预览影响范围与变更清单不符")
        if self.review_id != self.fingerprint():
            raise ValueError("预览内容已改变，请重新预览")
        return self


class CommitReceipt(ProjectHead):
    kind: Literal["jiang-theatre-workbench-receipt"] = "jiang-theatre-workbench-receipt"
    schema_version: Literal["1.0"] = "1.0"
    previous_head: Digest
    review_id: Digest
    changed_shots: tuple[Positive, ...]
    rebuild_groups: tuple[Positive, ...]
    shifted_groups: tuple[Positive, ...]
    review_groups: tuple[Positive, ...]
    locked: tuple[Positive, ...]
    unlocked: tuple[Positive, ...]
    restored_from: Positive | None = None
