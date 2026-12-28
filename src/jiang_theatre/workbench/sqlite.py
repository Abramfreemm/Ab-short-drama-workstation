"""SQLite-backed application service. It reuses the 5A views and receipt rules."""

from __future__ import annotations

from jiang_theatre.director import DirectorBook, DirectorSheet, adopt_preview
from jiang_theatre.provenance import digest
from jiang_theatre.storage import WorkspaceStore
from jiang_theatre.storage.workspace import LinkedBook, OperationRecord
from jiang_theatre.workbench.contracts import ChangePreview, CommitReceipt, ShotView
from jiang_theatre.workbench.service import Confirm, _receipt, _review, _shot_view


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
        _, book = self._read()
        return _shot_view(self._project_id, book, shot_id)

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
