"""Shared application rules: current shot views, review, confirmation and receipts."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path

from jiang_theatre.director import (
    DirectorBook,
    DirectorSheet,
    Timeline,
    adopt_preview,
    preview_revision,
    start_direction,
)
from jiang_theatre.production import ProductionPlan
from jiang_theatre.production.contracts import ProductionGroup, ProductionPiece, Requirement
from jiang_theatre.provenance import digest
from jiang_theatre.security import (
    exclusive_writer,
    local_directory,
    local_stat,
    read_json_object,
    write_contract_atomic,
)
from jiang_theatre.workbench.contracts import (
    ChangePreview,
    CommitReceipt,
    DesignChange,
    Moment,
    ProjectHead,
    ShotDesign,
    ShotView,
    Slot,
)

Confirm = Callable[[ChangePreview], str | None]


def _design(cut: Timeline, group: ProductionGroup, shot_id: int) -> ShotDesign:
    shot = cut.shots[shot_id - 1]
    pieces = [p for p in group.pieces if p.shot_id == shot_id]

    def refs(items: tuple[Requirement, ...], numbers: set[int]) -> tuple[Slot, ...]:
        # The group's reasons and manifest indexes also describe other shots. Do not copy them.
        ids = {p.frame_id for p in pieces}
        return tuple(
            Slot(
                number=r.number,
                kind=r.kind,
                label=r.label,
                card_id=r.card_id,
                character_id=r.character_id,
                revision=r.revision,
                status=r.status,
                frames=tuple(i for i in r.frames if i in ids),
                checksum=cut.entries[r.media_index - 1].sha256
                if r.media_index
                else r.layout_digest,
            )
            for r in items
            if r.number in numbers
        )

    def moment(p: ProductionPiece) -> Moment:
        rig = cut.frames[p.frame_id - 1].rig
        return Moment(
            frame_id=p.frame_id,
            start_ms=p.start_ms,
            end_ms=p.end_ms,
            speaker=p.speaker,
            channel=p.channel,
            start=rig.start,
            end=rig.end,
            aim_start=rig.aim_start,
            aim_end=rig.aim_end,
        )

    return ShotDesign(
        shot_id=shot_id,
        group_id=group.group_id,
        episode=group.episode,
        scene=group.scene,
        locked=shot_id in cut.locks,
        focus=shot.focus,
        purpose=shot.purpose,
        angle=shot.angle,
        size=shot.size,
        movement=shot.movement,
        start_ms=shot.start_ms,
        end_ms=shot.end_ms,
        moments=tuple(moment(p) for p in pieces),
        images=refs(group.images, {i for p in pieces for i in p.images}),
        audios=refs(group.audios, {p.audio_number for p in pieces if p.audio_number}),
    )


def _supported(sheet: DirectorSheet) -> None:
    if (
        sheet.media
        or sheet.actors
        or sheet.cameras
        or len(sheet.shots) + len(sheet.lock) + len(sheet.unlock) + bool(sheet.restore) != 1
    ):
        raise ValueError("工作台一次只接受一镜摄影修订、加锁、解锁或一次恢复")


def _shot_view(project: str, book: DirectorBook, shot_id: int) -> ShotView:
    cut = book.current
    if type(shot_id) is not int or not 1 <= shot_id <= len(cut.shots):
        raise ValueError("摄影镜不存在")
    group = next(g for g in cut.groups if shot_id in g.shot_ids)
    return ShotView(
        project=project,
        revision=book.revision,
        head=book.head,
        shot=_design(cut, group, shot_id),
        pieces=tuple(p for p in group.pieces if p.shot_id == shot_id),
    )


def _review(project: str, scope: str, book: DirectorBook, sheet: DirectorSheet) -> ChangePreview:
    valid = DirectorSheet.model_validate(sheet)
    _supported(valid)
    candidate = preview_revision(book, valid)
    before, after = candidate.before, candidate.after
    if (
        before.overrides != after.overrides
        or before.layout != after.layout
        or set(after.required_files) - set(before.required_files)
    ):
        raise ValueError("涉及媒体或布局变动，请使用原导演命令核验并另存")
    impact = candidate.impact
    ids = sorted(set(impact.changed_shots + impact.locked + impact.unlocked))
    groups = {s: g.group_id for g in before.groups for s in g.shot_ids}
    changes = tuple(
        DesignChange(
            before=_design(before, before.group(groups[i]), i),
            after=_design(after, after.group(groups[i]), i),
        )
        for i in ids
    )
    return ChangePreview.create(project, scope, candidate.record, changes)


def _receipt(
    project: str, reviewed: ChangePreview, previous_head: str, revised: DirectorBook
) -> CommitReceipt:
    impact = reviewed.record.impact
    return CommitReceipt(
        project=project,
        revision=revised.revision,
        head=revised.head,
        previous_head=previous_head,
        review_id=reviewed.review_id,
        changed_shots=impact.changed_shots,
        rebuild_groups=impact.rebuild_groups,
        shifted_groups=impact.shifted_groups,
        review_groups=impact.review_groups,
        locked=impact.locked,
        unlocked=impact.unlocked,
        restored_from=reviewed.record.sheet.restore,
    )


class Workbench:
    """The trusted host selects one existing directory, one project and the approval UI."""

    def __init__(self, root: Path, project: str, *, confirm: Confirm | None = None) -> None:
        if (
            not isinstance(project, str)
            or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,47}", project)
            or re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[0-9]", project)
        ):
            raise ValueError("项目代号须为安全的小写标识，不可用路径或设备名")
        if not isinstance(root, Path) or ".." in root.parts:
            raise ValueError("请指定现有本地工作区")
        self._root = local_directory(root)
        self._identity = self._root.stat()
        self._project = project
        self._path = self._root / f"{project}.director.json"
        self._scope = digest(
            "workbench-project/1.0\n"
            + os.path.normcase(str(self._path))
            + f"\n{self._identity.st_dev}:{self._identity.st_ino}"
        )
        if confirm is not None and not callable(confirm):
            raise ValueError("确认入口必须是受信的本机回调")
        self._confirm = confirm

    def _directory(self) -> None:
        if not os.path.samestat(self._identity, local_directory(self._root).stat()):
            raise ValueError("工作区已被替换，请重新打开")

    def _read(self) -> DirectorBook:
        self._directory()
        local_stat(self._path, directory=False)
        return DirectorBook.model_validate(read_json_object(self._path))

    def initialize(self, source: ProductionPlan | DirectorBook) -> ProjectHead:
        if isinstance(source, ProductionPlan):
            book = start_direction(ProductionPlan.model_validate(source.model_dump(mode="python")))
        elif isinstance(source, DirectorBook):
            book = DirectorBook.model_validate(source.model_dump(mode="python"))
        else:
            raise ValueError("请提供生产计划或导演本")
        self._directory()
        write_contract_atomic(self._path, book)
        return ProjectHead(project=self._project, revision=book.revision, head=book.head)

    def shot(self, shot_id: int) -> ShotView:
        return _shot_view(self._project, self._read(), shot_id)

    def preview(self, sheet: DirectorSheet) -> ChangePreview:
        if not isinstance(sheet, DirectorSheet):
            raise ValueError("需要导演修订表")
        return self._preview(self._read(), sheet)

    def _preview(self, book: DirectorBook, sheet: DirectorSheet) -> ChangePreview:
        return _review(self._project, self._scope, book, sheet)

    def apply(self, preview: ChangePreview) -> CommitReceipt:
        if self._confirm is None:
            raise ValueError("未配置本机确认入口，不能采用")
        if not isinstance(preview, ChangePreview):
            raise ValueError("请提供工作台预览")
        reviewed = ChangePreview.model_validate(preview.model_dump(mode="python"))
        if reviewed.scope != self._scope or reviewed.project != self._project:
            raise ValueError("预览属于另一工作区或项目")
        current = self._preview(self._read(), reviewed.record.sheet)
        if current != reviewed:
            raise ValueError("预览与有效方案不一致，请重新预览")
        if not current.applicable:
            raise ValueError("当前方案存在锁冲突或生产阻断，不能采用")
        # Do not hold a file lock while a person reviews. Never accept an approval in proposal JSON.
        answer = self._confirm(current)
        if type(answer) is not str or answer != reviewed.review_id:
            raise ValueError("未确认本次预览，未写入")
        self._directory()
        with exclusive_writer(self._path):
            book = self._read()
            record = reviewed.record
            revised = adopt_preview(book, record, strict=True)
            receipt = _receipt(self._project, reviewed, book.head, revised)
            write_contract_atomic(self._path, revised, overwrite=True)
            return receipt
