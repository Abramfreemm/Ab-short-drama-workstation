"""Immutable edit journal: v1 is the exact production plan, undo appends a new revision."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from jiang_theatre.director.contracts import DirectorSheet, Impact, Revision
from jiang_theatre.director.impact import compare
from jiang_theatre.director.timeline import Timeline, initial, transform
from jiang_theatre.models import ContractModel
from jiang_theatre.production.plan import ProductionPlan
from jiang_theatre.provenance import Digest, digest


def _hash(model: BaseModel) -> str:
    return digest(model.model_dump_json(exclude_none=True))


def _state(t: Timeline) -> str:
    # Fingerprint ordered, immutable decisions, never private paths or process hashes.
    return digest(
        "\n".join(
            [
                _hash(t.layout),
                str(t.locks),
                *(_hash(x) for x in t.shots),
                *(_hash(f) for f in t.frames),
                *(_hash(g) for g in t.groups),
                *(_hash(m) for m in t.entries),
                *(_hash(o) for o in t.overrides),
            ]
        )
    )


def _limit(base: ProductionPlan, count: int) -> None:
    size = sum(1 + len(f.actors) + len(f.props) + len(f.events) for f in base.blocking.frames)
    if count > 128 or size * count > 1_500_000:
        raise ValueError("修订重放规模超限，请按集建立导演本")


@dataclass(frozen=True, slots=True)
class Proposal:
    before: Timeline
    after: Timeline
    record: Revision

    @property
    def impact(self) -> Impact:
        return self.record.impact

    def require_safe(self) -> None:
        if self.impact.conflicts:
            raise ValueError(self.impact.conflicts[0])


def _plan(
    base: ProductionPlan, current: Timeline, sheet: DirectorSheet, target: Timeline | None
) -> Proposal:
    # Restore the creative decisions, never roll back the current lock policy.
    new = (
        replace(target, locks=current.locks)
        if target is not None
        else transform(base, current, sheet)
    )
    if new == current:
        raise ValueError("修订或恢复没有实际变化，不创建空版本")
    effect = compare(base, current, new, enforce=True)
    result = _state(new)
    revision = digest("director/1.0\n" + _hash(sheet) + "\n" + _hash(effect) + "\n" + result)
    return Proposal(
        current,
        new,
        Revision(
            kind="jiang-theatre-director-preview",
            schema_version="1.0",
            sheet=sheet,
            impact=effect,
            result_digest=result,
            head=revision,
        ),
    )


def _play(base: ProductionPlan, history: tuple[Revision, ...], root: str) -> Timeline:
    _limit(base, len(history))
    previous = root
    now = initial(base)
    # Retain only named restore points until their last consumer.
    last = {r.sheet.restore: k for k, r in enumerate(history, 1) if r.sheet.restore}
    saved: dict[int, Timeline] = {}
    for version, r in enumerate(history, 1):
        sheet = r.sheet
        if sheet.expected_revision != version or sheet.expected_head != previous:
            raise ValueError("修订链断开或顺序不符")
        if version in last:
            saved[version] = now
        target = saved[sheet.restore] if sheet.restore else None
        if sheet.restore and last[sheet.restore] == version:
            del saved[sheet.restore]
        proposal = _plan(base, now, sheet, target)
        proposal.require_safe()
        if proposal.record != r:
            raise ValueError("历史变更、影响范围或版本摘要与重放不一致")
        previous = r.head
        now = proposal.after
    return now


class DirectorBook(ContractModel):
    """Only the base and journal persist. Effective shots and groups are rebuilt, not trusted."""

    model_config = ConfigDict(hide_input_in_errors=True)
    kind: Literal["jiang-theatre-director-book"]
    schema_version: Literal["1.0"]
    rules_version: Literal["1.0"]
    base: ProductionPlan
    base_digest: Digest
    history: tuple[Revision, ...] = Field(default=(), max_length=128)
    head: Digest
    _cut: Timeline = PrivateAttr()

    @model_validator(mode="after")
    def replay(self) -> Self:
        if self.base_digest != _hash(self.base) or self.head != (
            self.history[-1].head if self.history else self.base_digest
        ):
            raise ValueError("原生产计划或所选版本摘要不一致")
        self._cut = _play(self.base, self.history, self.base_digest)
        return self

    @property
    def revision(self) -> int:
        return len(self.history) + 1

    @property
    def current(self) -> Timeline:
        return self._cut

    def at(self, version: int) -> Timeline:
        if type(version) is not int or not 1 <= version <= self.revision:
            raise ValueError("历史版本不存在")
        return (
            self.current
            if version == self.revision
            else _play(self.base, self.history[: version - 1], self.base_digest)
        )

    def diff(self, old: int, new: int) -> Impact:
        return compare(self.base, self.at(old), self.at(new))

    def verify_base(self, base: ProductionPlan) -> None:
        if self.base != base:
            raise ValueError("外部生产计划不是本修订链的基线")


def start_direction(base: ProductionPlan) -> DirectorBook:
    fingerprint = _hash(base)
    return DirectorBook(
        kind="jiang-theatre-director-book",
        schema_version="1.0",
        rules_version="1.0",
        base=base,
        base_digest=fingerprint,
        head=fingerprint,
    )


def preview_revision(book: DirectorBook, sheet: DirectorSheet) -> Proposal:
    # Reject unchecked model_copy updates on nested user instructions as well.
    valid = DirectorSheet.model_validate(sheet.model_dump(mode="python"))
    if (
        valid != sheet
        or valid.expected_revision != book.revision
        or valid.expected_head != book.head
    ):
        raise ValueError("修订表已过期或属于另一分支，请按当前版本重新预览")
    _limit(book.base, book.revision)
    target = book.at(valid.restore) if valid.restore else None
    return _plan(book.base, book.current, valid, target)


def apply_revision(
    book: DirectorBook,
    sheet: DirectorSheet,
    *,
    expected_result: str | None = None,
    strict: bool = False,
) -> DirectorBook:
    proposal = preview_revision(book, sheet)
    proposal.require_safe()
    if expected_result is not None and proposal.record.head != expected_result:
        raise ValueError("预览结果已改变，请重新核对修订")
    if strict:
        proposal.after.require_clear()
    return DirectorBook(
        kind=book.kind,
        schema_version=book.schema_version,
        rules_version=book.rules_version,
        base=book.base,
        base_digest=book.base_digest,
        history=(*book.history, proposal.record),
        head=proposal.record.head,
    )


def adopt_preview(book: DirectorBook, record: Revision, *, strict: bool = False) -> DirectorBook:
    """Replay every preview field, including indirect changes, before accepting it."""
    revised = apply_revision(book, record.sheet, expected_result=record.head, strict=strict)
    if revised.history[-1] != record:
        raise ValueError("预览回执与重放不一致，未写入")
    return revised


def restore_sheet(book: DirectorBook, version: int, reason: str) -> DirectorSheet:
    return DirectorSheet(
        expected_revision=book.revision, expected_head=book.head, reason=reason, restore=version
    )
