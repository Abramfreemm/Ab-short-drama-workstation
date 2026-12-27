"""Director instructions are edits to an exact parent, not writable production snapshots."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from jiang_theatre.blocking.contracts import ActorMark, CameraMark
from jiang_theatre.director.materials import MediaEdit
from jiang_theatre.director.shots import ShotEdit
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Digest, Positive

Reason = Annotated[str, Field(min_length=1, max_length=300, pattern=r"\S", strict=True)]
Facet = Literal["camera", "timing", "stage", "references", "boundary", "issues"]


class DirectorSheet(ContractModel):
    """A user-authored transaction. An unlock is deliberately a separate revision."""

    model_config = ConfigDict(hide_input_in_errors=True, revalidate_instances="always")
    kind: Literal["jiang-theatre-director-edits"] = "jiang-theatre-director-edits"
    schema_version: Literal["1.0"] = "1.0"
    expected_revision: Positive
    expected_head: Digest
    reason: Reason
    shots: tuple[ShotEdit, ...] = Field(default=(), max_length=128)
    actors: tuple[ActorMark, ...] = Field(default=(), max_length=128)
    cameras: tuple[CameraMark, ...] = Field(default=(), max_length=128)
    media: tuple[MediaEdit, ...] = Field(default=(), max_length=128)
    lock: tuple[Positive, ...] = Field(default=(), max_length=512)
    unlock: tuple[Positive, ...] = Field(default=(), max_length=512)
    restore: Positive | None = None

    @model_validator(mode="after")
    def constraints(self) -> Self:
        operations = bool(self.shots or self.actors or self.cameras or self.media or self.lock)
        if sum((operations, bool(self.unlock), bool(self.restore))) != 1:
            raise ValueError("修改或加锁、单独解锁、恢复旧版三者必须且只能选择一类")
        if self.restore and self.restore >= self.expected_revision:
            raise ValueError("恢复目标必须是当前版本之前的历史版本")
        for keys in (
            self.lock,
            self.unlock,
            tuple(x.shot_id for x in self.shots),
            tuple(x.shot_id for x in self.cameras),
            tuple((m.scene, m.name) for m in self.actors),
            tuple((m.group_id, m.shot_id, m.kind, m.card_id) for m in self.media),
        ):
            if len(set(keys)) != len(keys):
                raise ValueError("修订表存在重复目标，请合并同一位置的操作")
        return self


class ShotChange(ContractModel):
    shot_id: Positive
    facets: tuple[Facet, ...] = Field(min_length=1)


class Impact(ContractModel):
    changes: tuple[ShotChange, ...]
    shifted_shots: tuple[Positive, ...]
    rebuild_groups: tuple[Positive, ...]
    shifted_groups: tuple[Positive, ...]
    review_groups: tuple[Positive, ...]
    locked: tuple[Positive, ...]
    unlocked: tuple[Positive, ...]
    before_ms: Positive
    after_ms: Positive
    blocked_groups: tuple[Positive, ...]
    conflicts: tuple[str, ...]

    @property
    def changed_shots(self) -> tuple[int, ...]:
        return tuple(c.shot_id for c in self.changes)


class Revision(ContractModel):
    kind: Literal["jiang-theatre-director-preview"]
    schema_version: Literal["1.0"]
    sheet: DirectorSheet
    impact: Impact
    result_digest: Digest
    head: Digest
