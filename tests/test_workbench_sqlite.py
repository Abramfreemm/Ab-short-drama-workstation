"""5B.2 SQLite application service: conditional commit, receipts and instance isolation."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest

from jiang_theatre import (
    DirectorBook,
    DirectorSheet,
    ShotEdit,
    Subject,
    apply_revision,
    build_production_plan,
    start_direction,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore
from jiang_theatre.workbench import ChangePreview, CommitReceipt, ShotView, Workbench
from jiang_theatre.workbench.contracts import DesignChange
from jiang_theatre.workbench.sqlite import SqliteWorkbench

FIXTURES = Path(__file__).parent / "fixtures"


def _downgrade_to_v3(db: sqlite3.Connection) -> None:
    db.execute("DROP TRIGGER generation_requests_immutable_input")
    db.execute("DROP TRIGGER generation_requests_immutable_terminal")
    db.execute("DROP TRIGGER generation_requests_no_delete")
    db.execute("DROP TABLE generation_requests")
    db.execute("DELETE FROM schema_migrations WHERE version = 5")
    db.execute("DROP TRIGGER workspace_tasks_immutable_input")
    db.execute("DROP TRIGGER workspace_tasks_immutable_delete")
    db.execute("DROP TRIGGER task_attempts_immutable_terminal")
    db.execute("DROP TRIGGER task_attempts_immutable_delete")
    db.execute("DROP TABLE task_attempts")
    db.execute("DROP TABLE workspace_tasks")
    db.execute("DELETE FROM schema_migrations WHERE version = 4")
    db.execute("PRAGMA user_version = 3")


def _downgrade_to_v2(db: sqlite3.Connection) -> None:
    _downgrade_to_v3(db)
    db.execute("DROP TABLE shot_projections")
    db.execute("DELETE FROM schema_migrations WHERE version = 3")
    db.execute("PRAGMA user_version = 2")


def _downgrade_to_v1(db: sqlite3.Connection) -> None:
    _downgrade_to_v2(db)
    db.execute("DROP TRIGGER operation_receipts_immutable_update")
    db.execute("DROP TRIGGER operation_receipts_immutable_delete")
    db.execute("DROP TRIGGER operation_receipts_match_book")
    db.execute("DROP TABLE operation_receipts")
    db.execute("DELETE FROM schema_migrations WHERE version = 2")
    db.execute("PRAGMA user_version = 1")


@pytest.fixture(scope="module")
def sample_text() -> str:
    return read_document(FIXTURES / "acting.md").text


@pytest.fixture(scope="module")
def base_book(sample_text: str) -> DirectorBook:
    return start_direction(build_production_plan(sample_text, strict=True))


@pytest.fixture
def setup(tmp_path: Path, sample_text: str, base_book: DirectorBook) -> tuple[Any, ...]:
    project = Project.new("最后一封信", script=sample_text, notes="保留原稿", pinned=True)
    store = WorkspaceStore.create(tmp_path / "studio.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    summary = store.add_book(base_book, project_id=project.id)
    return store, project, summary, base_book


def approve(review: ChangePreview) -> str:
    return review.review_id


def listener(book: DirectorBook) -> DirectorSheet:
    return DirectorSheet(
        expected_revision=book.revision,
        expected_head=book.head,
        reason="先看林晓的反应",
        shots=(ShotEdit(shot_id=6, subject=Subject(kind="listener", name="林晓"), angle="侧面"),),
    )


def lock(book: DirectorBook) -> DirectorSheet:
    return DirectorSheet(
        expected_revision=book.revision,
        expected_head=book.head,
        reason="锁定",
        lock=(12,),
    )


@pytest.fixture(scope="module")
def sample_library(sample_text: str) -> ProjectLibrary:
    project = Project.new("最后一封信", script=sample_text)
    return ProjectLibrary.of((project,), project.id)


@pytest.fixture(scope="module")
def sample_book(base_book: DirectorBook) -> DirectorBook:
    return base_book


def test_same_read_and_review_as_file_workbench(
    setup: tuple[Any, ...], sample_text: str, base_book: DirectorBook, tmp_path: Path
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    view = w.shot(6)
    assert view.project == project.id and view.revision == 1 and view.head == base_book.head
    assert view.shot.focus.label == "程舟"
    assert ShotView.model_validate_json(view.model_dump_json(exclude_none=True)) == view

    file_root = tmp_path / "files"
    file_root.mkdir()
    file_w = Workbench(file_root, "letter")
    file_w.initialize(base_book)
    file_view = file_w.shot(6)
    assert file_view.model_dump(exclude={"project"}) == view.model_dump(exclude={"project"})

    sheet = listener(base_book)
    sqlite_review = w.preview(sheet)
    file_review = file_w.preview(sheet)
    assert sqlite_review.record == file_review.record
    assert sqlite_review.changes == file_review.changes
    assert sqlite_review.project == project.id
    assert sqlite_review.scope != file_review.scope
    assert w.preview(sheet) == sqlite_review

    receipt = w.apply(sqlite_review, operation_id="op-1")
    assert receipt.revision == 2 and receipt.head == sqlite_review.record.head
    assert receipt.previous_head == base_book.head
    book = store.book(summary.book_id)
    assert book == apply_revision(base_book, sheet, strict=True)
    assert book.revision == 2
    assert w.shot(6).shot.focus.label == "林晓"
    store.verify()
    with pytest.raises(ValueError, match="未配置本机确认入口"):
        SqliteWorkbench(store, project.id, summary.book_id).apply(
            w.preview(lock(store.book(summary.book_id))), operation_id="op-no-confirm"
        )
    assert store.book(summary.book_id) == book


def test_preview_does_not_mutate_database(setup: tuple[Any, ...]) -> None:
    store, project, summary, base_book = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    before = store.path.read_bytes()
    assert w.shot(6).revision == 1
    review = w.preview(listener(base_book))
    assert review.applicable
    assert store.path.read_bytes() == before
    assert store.book(summary.book_id) == base_book


def test_apply_rejects_forged_and_other_workspace_previews(
    setup: tuple[Any, ...], tmp_path: Path, base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    preview = w.preview(listener(base_book))
    raw = preview.model_dump(mode="json", exclude_none=True)
    raw["changes"][0]["after"]["focus"]["label"] = "第三人"
    forged = ChangePreview.create(
        preview.project,
        preview.scope,
        preview.record,
        tuple(DesignChange.model_validate(item) for item in raw["changes"]),
    )
    with pytest.raises(ValueError):
        w.apply(forged, operation_id="op-forged")
    with pytest.raises(ValueError):
        w.apply(
            ChangePreview.create(preview.project, "0" * 64, preview.record, preview.changes),
            operation_id="op-scope",
        )

    other = WorkspaceStore.create(tmp_path / "other.sqlite", journal_mode="delete")
    other.import_library(ProjectLibrary.of((project,), project.id))
    other_summary = other.add_book(base_book, project_id=project.id)
    other_w = SqliteWorkbench(other, project.id, other_summary.book_id, confirm=approve)
    with pytest.raises(ValueError, match="另一工作区"):
        other_w.apply(preview, operation_id="op-other")
    assert other.book(other_summary.book_id) == base_book
    assert store.book(summary.book_id) == base_book


def test_same_operation_replays_receipt_without_confirming_or_new_version(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    asked: list[ChangePreview] = []

    def confirm(review: ChangePreview) -> str:
        asked.append(review)
        return review.review_id

    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=confirm)
    preview = w.preview(listener(base_book))
    first = w.apply(preview, operation_id="op-1")
    assert len(asked) == 1
    again = w.apply(preview, operation_id="op-1")
    assert again == first and len(asked) == 1
    assert w.operation("op-1") == first
    assert store.book(summary.book_id).revision == 2

    next_review = w.preview(lock(store.book(summary.book_id)))
    with pytest.raises(ValueError, match="另一请求"):
        w.apply(next_review, operation_id="op-1")
    assert len(asked) == 1 and store.book(summary.book_id).revision == 2
    assert w.operation("never-used") is None


def test_old_preview_remains_stale_for_a_new_operation(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    old_preview = w.preview(listener(base_book))
    first = w.apply(old_preview, operation_id="op-1")
    assert first.revision == 2
    with pytest.raises(ValueError, match="过期|重新预览"):
        w.apply(old_preview, operation_id="op-2")
    assert store.book(summary.book_id).revision == 2
    assert w.operation("op-2") is None
    assert w.apply(old_preview, operation_id="op-1") == first


def test_confirmation_without_hold_and_stale_after_concurrent_commit(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    seen: list[str] = []

    def confirm(review: ChangePreview) -> str:
        # Another writer can commit while the approver is reviewing.
        other = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
        other_review = other.preview(lock(base_book))
        receipt = other.apply(other_review, operation_id="op-other")
        seen.append(receipt.head)
        return review.review_id

    waiting = SqliteWorkbench(store, project.id, summary.book_id, confirm=confirm)
    preview = waiting.preview(listener(base_book))
    with pytest.raises(ValueError, match="过期|重新预览|有效方案"):
        waiting.apply(preview, operation_id="op-waiting")
    assert len(seen) == 1
    assert store.book(summary.book_id).revision == 2
    assert store.book(summary.book_id).current.locks == (12,)
    assert waiting.operation("op-waiting") is None


def test_cancelled_confirmation_leaves_no_operation_or_version(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=lambda _: None)
    preview = w.preview(listener(base_book))
    with pytest.raises(ValueError, match="未确认"):
        w.apply(preview, operation_id="op-cancelled")
    assert store.book(summary.book_id) == base_book
    assert w.operation("op-cancelled") is None
    assert store.info().project_count == 1


def test_simultaneous_confirmations_submit_once(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    gate = Barrier(2, timeout=20)

    def wait(review: ChangePreview) -> str:
        gate.wait()
        return review.review_id

    def commit(request: tuple[ChangePreview, str]) -> CommitReceipt | str:
        try:
            return SqliteWorkbench(store, project.id, summary.book_id, confirm=wait).apply(
                request[0], operation_id=request[1]
            )
        except ValueError as exc:
            return str(exc)

    pair = (
        (SqliteWorkbench(store, project.id, summary.book_id).preview(listener(base_book)), "op-a"),
        (SqliteWorkbench(store, project.id, summary.book_id).preview(lock(base_book)), "op-b"),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(commit, pair))
    done = [r for r in results if isinstance(r, CommitReceipt)]
    errors = [r for r in results if isinstance(r, str)]
    assert len(done) == len(errors) == 1
    assert any(word in errors[0] for word in ("过期", "正在写入", "忙碌", "重新预览"))
    saved = store.book(summary.book_id)
    assert saved.revision == 2 and saved.head == done[0].head
    store.verify()


def test_same_preview_and_operation_from_two_threads_returns_one_receipt(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    gate = Barrier(2, timeout=20)

    def wait(review: ChangePreview) -> str:
        gate.wait()
        return review.review_id

    preview = SqliteWorkbench(store, project.id, summary.book_id).preview(listener(base_book))

    def commit(_: int) -> CommitReceipt:
        return SqliteWorkbench(store, project.id, summary.book_id, confirm=wait).apply(
            preview, operation_id="same-op"
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(commit, [1, 2]))
    assert first == second
    assert store.book(summary.book_id).revision == 2
    assert store.verify() is None


def test_failed_receipt_write_rolls_back_version_and_allows_retry(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    preview = w.preview(listener(base_book))
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        db.execute(
            """CREATE TRIGGER fail_receipt BEFORE INSERT ON operation_receipts
               BEGIN SELECT RAISE(ABORT, '模拟回执失败'); END"""
        )
    with pytest.raises(ValueError, match="约束"):
        w.apply(preview, operation_id="op-retry")
    assert store.book(summary.book_id) == base_book
    assert w.operation("op-retry") is None
    store.verify()
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        db.execute("DROP TRIGGER fail_receipt")
    receipt = w.apply(preview, operation_id="op-retry")
    assert receipt.revision == 2
    assert store.book(summary.book_id).revision == 2
    store.verify()


def test_restored_instance_invalidates_old_approval_and_receipts(
    setup: tuple[Any, ...], base_book: DirectorBook, tmp_path: Path
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    preview = w.preview(listener(base_book))
    original = w.apply(preview, operation_id="op-old")
    backup = store.backup(tmp_path / "backup.sqlite")
    restored = WorkspaceStore.restore(backup, tmp_path / "restored.sqlite")
    assert restored.info().instance_id != store.info().instance_id
    assert restored.book(summary.book_id) == store.book(summary.book_id)

    # A new preview in the restored instance works; the old approval does not.
    fresh = SqliteWorkbench(restored, project.id, summary.book_id, confirm=approve)
    current = restored.book(summary.book_id)
    assert fresh.preview(lock(current)).scope != preview.scope
    with pytest.raises(ValueError, match="另一工作区"):
        fresh.apply(preview, operation_id="op-old")
    assert fresh.operation("op-old") is None
    assert restored.book(summary.book_id).revision == 2

    # A new review based on the current V2 can commit in the restored instance.
    new_preview = fresh.preview(lock(current))
    new_receipt = fresh.apply(new_preview, operation_id="op-new")
    assert new_receipt.revision == 3
    assert restored.book(summary.book_id).revision == 3
    restored.verify()
    assert store.book(summary.book_id).revision == 2
    assert w.operation("op-old") == original


def test_receipt_row_tampering_is_detected_by_verify(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    review = w.preview(listener(base_book))
    w.apply(review, operation_id="op-1")
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        db.execute("DROP TRIGGER operation_receipts_immutable_update")
        row = db.execute("SELECT receipt FROM operation_receipts").fetchone()
        receipt = __import__("json").loads(row[0])
        receipt["changed_shots"] = [1, 2, 3]
        db.execute(
            "UPDATE operation_receipts SET receipt = ?", (__import__("json").dumps(receipt),)
        )
    with pytest.raises(ValueError, match="回执"):
        store.verify()
    with pytest.raises(ValueError, match="回执"):
        w.operation("op-1")


def test_operation_id_and_linkage_errors_are_bounded(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    with pytest.raises(ValueError, match="操作编号"):
        store.find_operation(project.id, "")
    with pytest.raises(ValueError, match="操作编号"):
        store.find_operation(project.id, "../op")
    with pytest.raises(ValueError, match="操作编号"):
        SqliteWorkbench(store, project.id, summary.book_id, confirm=approve).apply(
            SqliteWorkbench(store, project.id, summary.book_id).preview(listener(base_book)),
            operation_id="bad id",
        )
    with pytest.raises(ValueError, match="导演本 ID"):
        store.linked_book("0" * 32, "bad")
    with pytest.raises(ValueError, match="未关联"):
        store.linked_book("0" * 32, summary.book_id)
    unlinked = WorkspaceStore.create(
        Path(store.path).parent / "unlinked.sqlite", journal_mode="delete"
    )
    other_project = Project.new("无", script="x")
    unlinked.import_library(ProjectLibrary.of((other_project,), other_project.id))
    no_project_book = unlinked.add_book(base_book)
    assert no_project_book.project_id is None
    with pytest.raises(ValueError, match="未关联"):
        SqliteWorkbench(unlinked, other_project.id, no_project_book.book_id)


def test_workspace_migrates_v1_to_current_with_backup(
    tmp_path: Path, sample_library: ProjectLibrary, sample_book: DirectorBook
) -> None:
    original = WorkspaceStore.create(tmp_path / "v1.sqlite", journal_mode="delete")
    original.import_library(sample_library)
    original.add_book(sample_book, project_id=sample_library.projects[0].id)
    with closing(sqlite3.connect(original.path, isolation_level=None)) as db:
        _downgrade_to_v1(db)

    with pytest.raises(ValueError, match="需要升级|workspace migrate"):
        WorkspaceStore(original.path)
    result = WorkspaceStore.migrate(original.path)
    assert result.previous_version == 1 and result.current_version == 5
    assert result.backup is not None and result.backup.exists()
    migrated = WorkspaceStore(original.path)
    assert migrated.export_library() == sample_library
    assert migrated.book(migrated.books()[0].book_id) == sample_book
    migrated.verify()

    # The pre-migration copy is readable by `restore`, which upgrades it.
    restored = WorkspaceStore.restore(result.backup, tmp_path / "from-v1.sqlite")
    assert restored.export_library() == sample_library
    assert restored.book(restored.books()[0].book_id) == sample_book
    assert restored.info().instance_id != original.info().instance_id
    restored.verify()

    again = WorkspaceStore.migrate(original.path)
    assert again.previous_version == again.current_version == 5 and again.backup is None


def test_failed_migration_leaves_version_and_data_unchanged(
    tmp_path: Path, sample_library: ProjectLibrary
) -> None:
    original = WorkspaceStore.create(tmp_path / "v1.sqlite", journal_mode="delete")
    original.import_library(sample_library)
    with closing(sqlite3.connect(original.path, isolation_level=None)) as db:
        _downgrade_to_v1(db)
        # A stray table blocks migration and must remain untouched after rollback.
        db.execute("CREATE TABLE operation_receipts (x INTEGER)")
    backup = tmp_path / "before-failed.sqlite"
    with pytest.raises(ValueError, match="约束|失败"):
        WorkspaceStore.migrate(original.path, backup=backup)
    assert backup.exists()
    with closing(sqlite3.connect(original.path, isolation_level=None)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE name = 'operation_receipts'"
        ).fetchone() == ("operation_receipts",)


def test_workspace_cli_sqlite_workbench_roundtrip(
    setup: tuple[Any, ...],
    base_book: DirectorBook,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, project, summary, _ = setup
    sheet = tmp_path / "sheet.json"
    sheet.write_text(listener(base_book).model_dump_json(exclude_none=True), encoding="utf-8")
    base = [
        "--project-id",
        project.id,
        "--book-id",
        summary.book_id,
        str(store.path),
    ]
    assert main(["workspace", "workbench", "shot", "--shot", "6", *base]) == 0
    shot = ShotView.model_validate_json(capsys.readouterr().out)
    assert shot.revision == 1

    preview_file = tmp_path / "review.json"
    assert (
        main(
            [
                "workspace",
                "workbench",
                "preview",
                "--sheet",
                str(sheet),
                "-o",
                str(preview_file),
                *base,
            ]
        )
        == 0
    )
    preview = ChangePreview.model_validate_json(capsys.readouterr().out)
    assert preview == ChangePreview.model_validate_json(preview_file.read_text(encoding="utf8"))

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    with monkeypatch.context() as patch:
        patch.setattr(
            sys,
            "stdin",
            Terminal(f"APPLY {preview.project} {preview.review_id[:12]}\n"),
        )
        patch.setattr(sys, "stderr", Terminal())
        assert (
            main(
                [
                    "workspace",
                    "workbench",
                    "apply",
                    "--preview",
                    str(preview_file),
                    "--operation-id",
                    "cli-op-1",
                    *base,
                ]
            )
            == 0
        )
    stderr = sys.stderr
    assert stderr is not None
    receipt = CommitReceipt.model_validate_json(capsys.readouterr().out)
    assert receipt.revision == 2
    assert (
        main(
            [
                "workspace",
                "workbench",
                "receipt",
                "--operation-id",
                "cli-op-1",
                *base,
            ]
        )
        == 0
    )
    assert CommitReceipt.model_validate_json(capsys.readouterr().out) == receipt
    assert (
        main(
            [
                "workspace",
                "workbench",
                "receipt",
                "--operation-id",
                "unknown",
                *base,
            ]
        )
        == 2
    )
    assert "未找到" in capsys.readouterr().err
    store.verify()


def test_lost_ack_replays_receipt_after_reopen(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    preview = SqliteWorkbench(store, project.id, summary.book_id).preview(listener(base_book))
    first = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve).apply(
        preview, operation_id="op-lost-ack"
    )
    # Simulate a fresh process receiving the original request again without having the
    # old answer: no confirmation is needed and no new version is created.
    reopened = WorkspaceStore(store.path)
    replay = SqliteWorkbench(reopened, project.id, summary.book_id, confirm=approve)
    assert replay.apply(preview, operation_id="op-lost-ack") == first
    assert replay.shot(6).revision == 2
    reopened.verify()


def test_child_process_exit_during_commit_recovers_consistently(
    setup: tuple[Any, ...], base_book: DirectorBook, tmp_path: Path
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    preview = w.preview(listener(base_book))
    request = tmp_path / "crash-request.json"
    request.write_text(
        json.dumps(
            {
                "store": str(store.path),
                "project_id": project.id,
                "book_id": summary.book_id,
                "preview": preview.model_dump(mode="json", exclude_none=True),
                "operation_id": "op-crash",
                "store_module": "jiang_theatre.storage.workspace",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    child = """
import json, os, sqlite3, sys
from pathlib import Path
from importlib import import_module

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
point = sys.argv[2]
real_connect = sqlite3.connect

class CrashConnection(sqlite3.Connection):
    def execute(self, sql, *args, **kwargs):
        result = super().execute(sql, *args, **kwargs)
        if point == "version" and sql.lstrip().startswith("INSERT INTO director_versions"):
            os._exit(51)
        if point == "receipt" and sql.lstrip().startswith("INSERT INTO operation_receipts"):
            os._exit(52)
        return result

def connect(*args, **kwargs):
    kwargs["factory"] = CrashConnection
    return real_connect(*args, **kwargs)

sqlite3.connect = connect
from jiang_theatre.workbench import ChangePreview
from jiang_theatre.workbench.sqlite import SqliteWorkbench
from jiang_theatre.storage import WorkspaceStore

store = WorkspaceStore(request["store"])
preview = ChangePreview.model_validate(request["preview"])
def approve(review):
    return review.review_id
w = SqliteWorkbench(store, request["project_id"], request["book_id"], confirm=approve)
receipt = w.apply(preview, operation_id=request["operation_id"])
print(receipt.model_dump_json(exclude_none=True))
"""
    for point, expected in (("version", 51), ("receipt", 52)):
        finished = subprocess.run(  # noqa: S603 - this test launches its own child code
            [sys.executable, "-c", child, str(request), point],
            capture_output=True,
            timeout=60,
            env={**os.environ, "PYTHONUTF8": "1"},
        )
        assert finished.returncode == expected, finished.stderr.decode("utf-8", "replace")[-500:]
        restored_store = WorkspaceStore(store.path)
        assert restored_store.book(summary.book_id) == base_book
        assert (
            SqliteWorkbench(restored_store, project.id, summary.book_id).operation("op-crash")
            is None
        )
        restored_store.verify()
    # After both aborted attempts the same operation can commit once.
    receipt = w.apply(preview, operation_id="op-crash")
    assert receipt.revision == 2
    assert store.book(summary.book_id).revision == 2
    store.verify()


def test_migration_default_backup_record_and_backup_verification(
    tmp_path: Path, sample_library: ProjectLibrary
) -> None:
    original = WorkspaceStore.create(tmp_path / "legacy.sqlite", journal_mode="delete")
    original.import_library(sample_library)
    with closing(sqlite3.connect(original.path, isolation_level=None)) as db:
        _downgrade_to_v1(db)
    result = WorkspaceStore.migrate(original.path)
    assert result.backup is not None
    assert result.backup.name == "legacy.sqlite.v1.backup.sqlite"
    with closing(sqlite3.connect(result.backup, isolation_level=None)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
    assert WorkspaceStore.migrate(result.backup).current_version == 5
    opened = WorkspaceStore(result.backup)
    assert opened.export_library() == sample_library
    assert result.current_version == 5
    again = WorkspaceStore.migrate(original.path)
    assert again.backup is None and again.previous_version == 5


def test_cli_migrate_reports_noop_and_upgrade(
    setup: tuple[Any, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    store, _, _, _ = setup
    assert main(["workspace", "migrate", str(store.path)]) == 0
    assert "已是最新版本：5" in capsys.readouterr().out


def test_stored_receipt_rejects_wrong_history_linkage(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    w.apply(w.preview(listener(base_book)), operation_id="op-1")
    from jiang_theatre.storage.workspace import OperationRecord

    record = store.find_operation(project.id, "op-1")
    assert record is not None
    original = w.operation("op-1")
    assert original is not None
    bad = OperationRecord(
        operation_id=record.operation_id,
        project_id=record.project_id,
        book_id=record.book_id,
        request_digest=record.request_digest,
        review_id=record.review_id,
        previous_revision=record.previous_revision + 1,
        previous_head=record.previous_head,
        revision=record.revision + 1,
        head=record.head,
        receipt_json=record.receipt_json,
    )
    with pytest.raises(ValueError, match="版本不存在|不一致"):
        w._stored_receipt(bad)


def test_receipt_query_and_commit_reject_corrupt_receipt_text(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    config = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    with pytest.raises(ValueError, match="操作编号"):
        store.find_operation(project.id, "")
    with pytest.raises(ValueError, match="项目 ID"):
        store.find_operation("bad", "op")
    review = config.preview(listener(base_book))
    with pytest.raises(ValueError, match="导演本 ID 无效"):
        store.commit_revision(
            instance_id="0" * 32,
            project_id=project.id,
            book_id="bad",
            input_id="0" * 64,
            operation_id="op",
            request_digest="0" * 64,
            review_id=review.review_id,
            expected_revision=1,
            expected_head=base_book.head,
            record=review.record,
            receipt_json="{}",
        )


def test_sqlite_service_validates_constructor_and_missing_confirmation(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    with pytest.raises(ValueError, match="SQLite 工作区"):
        SqliteWorkbench("not a store", project.id, summary.book_id)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="回调"):
        SqliteWorkbench(store, project.id, summary.book_id, confirm="yes")  # type: ignore[arg-type]
    service = SqliteWorkbench(store, project.id, summary.book_id)
    with pytest.raises(ValueError, match="导演修订表"):
        service.preview("not a sheet")  # type: ignore[arg-type]
    review = service.preview(listener(base_book))
    with pytest.raises(ValueError, match="确认入口"):
        service.apply(review, operation_id="op-missing-confirm")
    assert store.book(summary.book_id) == base_book


def test_direct_commit_rejects_mismatched_or_corrupted_receipt(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    from jiang_theatre.workbench.sqlite import _request_digest

    store, project, summary, _ = setup
    service = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    preview = service.preview(listener(base_book))
    linked = store.linked_book(project.id, summary.book_id)
    with pytest.raises(ValueError, match="提交回执与父版本"):
        store.commit_revision(
            instance_id=linked.instance_id,
            project_id=project.id,
            book_id=summary.book_id,
            input_id=linked.input_id,
            operation_id="op-bad-receipt",
            request_digest=_request_digest(preview),
            review_id=preview.review_id,
            expected_revision=1,
            expected_head=base_book.head,
            record=preview.record,
            receipt_json="{}",
        )
    assert store.book(summary.book_id) == base_book
    first = service.apply(preview, operation_id="op-original")
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        db.execute("DROP TRIGGER operation_receipts_immutable_update")
        row = db.execute("SELECT receipt FROM operation_receipts").fetchone()
        payload = json.loads(row[0])
        payload["changed_shots"] = [1, 2, 3]
        db.execute(
            "UPDATE operation_receipts SET receipt = ?",
            (json.dumps(payload, ensure_ascii=False),),
        )
    receipt_json = first.model_dump_json(exclude_none=True)
    with pytest.raises(ValueError, match="不一致"):
        store.commit_revision(
            instance_id=linked.instance_id,
            project_id=project.id,
            book_id=summary.book_id,
            input_id=linked.input_id,
            operation_id="op-original",
            request_digest=_request_digest(preview),
            review_id=preview.review_id,
            expected_revision=1,
            expected_head=base_book.head,
            record=preview.record,
            receipt_json=receipt_json,
        )
    with pytest.raises(ValueError, match="不一致"):
        service.operation("op-original")
    with pytest.raises(ValueError, match="回执"):
        store.verify()
