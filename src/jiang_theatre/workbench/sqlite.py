"""SQLite-backed service. Shot reads may hit derived views; commits replay the full book."""

from __future__ import annotations

from dataclasses import dataclass

from jiang_theatre.director import DirectorBook, DirectorSheet, adopt_preview
from jiang_theatre.provenance import digest
from jiang_theatre.storage import WorkspaceStore
from jiang_theatre.storage.workspace import (
    LinkedBook,
    OperationRecord,
    ProjectionStatus,
)
from jiang_theatre.workbench.contracts import ChangePreview, CommitReceipt, ShotView
from jiang_theatre.workbench.service import Confirm, _receipt, _review, _shot_view

PROJECTION_VERSION = "1.0"


@dataclass(frozen=True, slots=True)
class ShotIndexReport:
    project_id: str
    book_id: str
    head: str
    revision: int
    projection_version: str
    shot_count: int
    payload_bytes: int
    built: bool


def _scope(
    instance_id: str, project_id: str, input_id: str, book_id: str, rules_version: str
) -> str:
    return digest(
        "workbench-sqlite/1.0\n"
        + "\n".join((instance_id, project_id, input_id, book_id, rules_version))
    )


def _request_digest(preview: ChangePreview) -> str:
    return digest("workbench-sqlite-request/1.0\n" + preview.model_dump_json(exclude_none=True))


class SqliteWorkbench:
    """The trusted host selects one workspace, project, linked director book and approval UI."""

    def __init__(
        self,
        store: WorkspaceStore,
        project_id: str,
        book_id: str,
        *,
        confirm: Confirm | None = None,
    ) -> None:
        if not isinstance(store, WorkspaceStore):
            raise ValueError("需要显式的本地 SQLite 工作区")
        if confirm is not None and not callable(confirm):
            raise ValueError("确认入口必须是受信的本机回调")
        self._store = store
        self._project_id = project_id
        self._book_id = book_id
        self._confirm = confirm
        # Validate identifiers and linkage before the caller starts a review.
        self._read()

    def _read(self) -> tuple[LinkedBook, DirectorBook]:
        linked = self._store.linked_book(self._project_id, self._book_id)
        return linked, linked.book

    def _stored_receipt(self, record: OperationRecord) -> CommitReceipt:
        if record.book_id != self._book_id:
            raise ValueError("操作编号已用于另一导演本")
        try:
            receipt = CommitReceipt.model_validate_json(record.receipt_json)
        except ValueError:
            raise ValueError("持久化回执内容损坏，请核验工作区") from None
        if (
            receipt.project != self._project_id
            or receipt.revision != record.revision
            or receipt.head != record.head
            or receipt.previous_head != record.previous_head
            or receipt.review_id != record.review_id
        ):
            raise ValueError("持久化回执与版本链不一致，请核验工作区")
        book = self._store.book(self._book_id)
        if record.revision < 2 or record.revision > book.revision:
            raise ValueError("持久化回执版本不存在")
        history = book.history[record.revision - 2]
        impact = history.impact
        if (
            history.head != record.head
            or history.sheet.expected_head != record.previous_head
            or receipt.changed_shots != impact.changed_shots
            or receipt.rebuild_groups != impact.rebuild_groups
            or receipt.shifted_groups != impact.shifted_groups
            or receipt.review_groups != impact.review_groups
            or receipt.locked != impact.locked
            or receipt.unlocked != impact.unlocked
            or receipt.restored_from != history.sheet.restore
        ):
            raise ValueError("持久化回执与修订记录不一致，请核验工作区")
        return receipt

    def shot(self, shot_id: int) -> ShotView:
        if type(shot_id) is not int or shot_id < 1:
            raise ValueError("摄影镜不存在")
        cached = self._store.load_projection(
            self._project_id, self._book_id, shot_id, PROJECTION_VERSION
        )
        if cached is not None:
            try:
                view = ShotView.model_validate_json(cached.payload)
            except ValueError:
                view = None
            if (
                view is not None
                and view.project == self._project_id
                and view.revision == cached.revision
                and view.head == cached.head
                and view.shot.shot_id == shot_id
            ):
                return view
        _, book = self._read()
        return _shot_view(self._project_id, book, shot_id)

    def index_status(self) -> ProjectionStatus:
        return self._store.projection_status(self._project_id, self._book_id, PROJECTION_VERSION)

    def build_index(self, *, force: bool = False) -> ShotIndexReport:
        _, book = self._read()
        shots = len(book.current.shots)
        status = self._store.projection_status(self._project_id, self._book_id, PROJECTION_VERSION)
        if (
            not force
            and status.head == book.head
            and status.revision == book.revision
            and status.current_shots == shots
            and status.stale_shots == 0
            and status.min_shot_id == 1
            and status.max_shot_id == shots
        ):
            return ShotIndexReport(
                project_id=self._project_id,
                book_id=self._book_id,
                head=book.head,
                revision=book.revision,
                projection_version=PROJECTION_VERSION,
                shot_count=status.current_shots,
                payload_bytes=status.current_bytes,
                built=False,
            )
        rows = tuple(
            (
                shot_id,
                _shot_view(self._project_id, book, shot_id).model_dump_json(exclude_none=True),
            )
            for shot_id in range(1, shots + 1)
        )
        updated = self._store.replace_projections(
            self._project_id,
            self._book_id,
            head=book.head,
            rules_version=book.rules_version,
            projection_version=PROJECTION_VERSION,
            rows=rows,
        )
        return ShotIndexReport(
            project_id=self._project_id,
            book_id=self._book_id,
            head=updated.head,
            revision=updated.revision,
            projection_version=PROJECTION_VERSION,
            shot_count=updated.current_shots,
            payload_bytes=updated.current_bytes,
            built=True,
        )

    def clear_index(self) -> int:
        return self._store.clear_projections(self._project_id, self._book_id)

    def preview(self, sheet: DirectorSheet) -> ChangePreview:
        if not isinstance(sheet, DirectorSheet):
            raise ValueError("需要导演修订表")
        linked, book = self._read()
        scope = _scope(
            linked.instance_id,
            linked.project_id,
            linked.input_id,
            self._book_id,
            book.rules_version,
        )
        return _review(self._project_id, scope, book, sheet)

    def operation(self, operation_id: str) -> CommitReceipt | None:
        record = self._store.find_operation(self._project_id, operation_id)
        return None if record is None else self._stored_receipt(record)

    def apply(self, preview: ChangePreview, *, operation_id: str) -> CommitReceipt:
        if self._confirm is None:
            raise ValueError("未配置本机确认入口，不能采用")
        if not isinstance(preview, ChangePreview):
            raise ValueError("请提供工作台预览")
        reviewed = ChangePreview.model_validate(preview.model_dump(mode="python"))
        linked, book = self._read()
        scope = _scope(
            linked.instance_id,
            linked.project_id,
            linked.input_id,
            self._book_id,
            book.rules_version,
        )
        if reviewed.scope != scope or reviewed.project != self._project_id:
            raise ValueError("预览属于另一工作区、项目或导演本")
        request_digest = _request_digest(reviewed)
        existing = self._store.find_operation(self._project_id, operation_id)
        if existing is not None:
            if (
                existing.book_id != self._book_id
                or existing.request_digest != request_digest
                or existing.review_id != reviewed.review_id
            ):
                raise ValueError("操作编号已用于另一请求")
            return self._stored_receipt(existing)
        linked, book = self._read()
        scope = _scope(
            linked.instance_id,
            linked.project_id,
            linked.input_id,
            self._book_id,
            book.rules_version,
        )
        current = _review(self._project_id, scope, book, reviewed.record.sheet)
        if current != reviewed:
            raise ValueError("预览与有效方案不一致，请重新预览")
        if not current.applicable:
            raise ValueError("当前方案存在锁冲突或生产阻断，不能采用")
        # The callback may wait for a person. Do not hold a database transaction while it runs.
        answer = self._confirm(current)
        if type(answer) is not str or answer != reviewed.review_id:
            raise ValueError("未确认本次预览，未写入")
        revised = adopt_preview(book, current.record, strict=True)
        receipt = _receipt(self._project_id, current, book.head, revised)
        outcome = self._store.commit_revision(
            instance_id=linked.instance_id,
            project_id=self._project_id,
            book_id=self._book_id,
            input_id=linked.input_id,
            operation_id=operation_id,
            request_digest=request_digest,
            review_id=reviewed.review_id,
            expected_revision=book.revision,
            expected_head=book.head,
            record=current.record,
            receipt_json=receipt.model_dump_json(exclude_none=True),
        )
        if outcome.replayed:
            if outcome.receipt_json != receipt.model_dump_json(exclude_none=True):
                raise ValueError("操作编号已用于另一请求")
            return receipt
        stored = CommitReceipt.model_validate_json(outcome.receipt_json)
        if stored != receipt:
            raise ValueError("持久化回执与确认结果不一致，请查询当前版本")
        return stored
