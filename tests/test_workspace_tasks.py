"""5B.4 offline media-check tasks: leases, cancellation, attempts and recovery."""

from __future__ import annotations

import json
import sqlite3
import struct
import wave
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import pytest

from jiang_theatre import (
    DirectorBook,
    DirectorSheet,
    ShotEdit,
    Subject,
    build_production_plan,
    start_direction,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.production_files import scan_media
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore
from jiang_theatre.storage import workspace as workspace_module
from jiang_theatre.workbench import ChangePreview
from jiang_theatre.workbench.sqlite import SqliteWorkbench
from jiang_theatre.workbench.tasks import run_media_check_task

FIXTURE = Path(__file__).parent / "fixtures" / "acting.md"


def _chunk(tag: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))


def _png(index: int) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(bytes((0, index % 256))))
        + _chunk(b"IEND", b"")
    )


def _wav(path: Path, frames: int) -> None:
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\0\0" * frames)


def _listed_plan(tmp_path: Path) -> tuple[Any, Path]:
    text = read_document(FIXTURE).text
    base = build_production_plan(text, strict=True)
    pack = base.blocking.pack
    assert pack is not None
    root = tmp_path / "refs"
    root.mkdir()
    for index, card in enumerate(pack.cards):
        (root / (card.id + ".png")).write_bytes(_png(index))
        if card.kind == "character":
            _wav(root / (card.id + ".wav"), index + 1)
    manifest = scan_media(pack, root)
    plan = build_production_plan(
        base.blocking, options=base.options, manifest=manifest, strict=True
    )
    return start_direction(plan), root


@pytest.fixture
def listed(tmp_path: Path) -> tuple[WorkspaceStore, Project, Any, DirectorBook, Path]:
    book, root = _listed_plan(tmp_path)
    text = read_document(FIXTURE).text
    project = Project.new("任务测试", script=text)
    store = WorkspaceStore.create(tmp_path / "studio.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    summary = store.add_book(book, project_id=project.id)
    return store, project, summary, book, root


def _create(store: WorkspaceStore, project_id: str, book_id: str) -> Any:
    return store.create_task(project_id, book_id)


def _report(store: WorkspaceStore, task_id: str, attempt: int | None = None) -> dict[str, Any]:
    raw = store.task_result(task_id, attempt)
    assert raw is not None
    return cast(dict[str, Any], json.loads(raw))


def approve(review: ChangePreview) -> str:
    return review.review_id


def _listener(book: DirectorBook) -> DirectorSheet:
    return DirectorSheet(
        expected_revision=book.revision,
        expected_head=book.head,
        reason="先看林晓的反应",
        shots=(ShotEdit(shot_id=6, subject=Subject(kind="listener", name="林晓"), angle="侧面"),),
    )


def test_task_lifecycle_report_and_attempt_history(listed: tuple[Any, ...]) -> None:
    store, project, summary, _, root = listed
    task = _create(store, project.id, summary.book_id)
    assert task.status == "queued" and task.attempt == 0
    assert task.revision == 1 and task.head == summary.head
    assert len(task.input_digest) == 64 and task.result_digest is None
    assert store.tasks(project_id=project.id, status="queued") == (task,)
    done = run_media_check_task(store, task.task_id, root)
    assert done.status == "succeeded" and done.attempt == 1
    assert done.error is None and done.result_digest
    report = _report(store, task.task_id)
    assert report["kind"] == "jiang-theatre-media-check"
    assert report["ok"] is True and report["manifest_present"] is True
    assert report["required_count"] == 9 and report["missing_requirements"] == []
    assert report["root_error"] is None
    assert [item["status"] for item in report["files"]] == ["ok"] * 9
    attempts = store.task_attempts(task.task_id)
    assert attempts[0].result_json is not None
    assert str(root) not in attempts[0].result_json
    assert len(attempts) == 1 and attempts[0].status == "succeeded"
    assert attempts[0].finished_ms is not None and attempts[0].finished_ms >= attempts[0].started_ms
    assert store.task_result(task.task_id, 1) == store.task_result(task.task_id)
    with pytest.raises(ValueError, match="尝试编号"):
        store.task_result(task.task_id, 0)
    store.verify()


def test_missing_media_fails_and_retry_keeps_old_attempt(listed: tuple[Any, ...]) -> None:
    store, project, summary, book, root = listed
    required = book.current.required_files[0]
    original = (root / required.path).read_bytes()
    (root / required.path).unlink()
    task = _create(store, project.id, summary.book_id)
    failed = run_media_check_task(store, task.task_id, root)
    assert failed.status == "failed" and failed.attempt == 1
    assert failed.error == "媒体清单校验未通过"
    first = _report(store, task.task_id)
    assert first["ok"] is False
    assert any(
        item["path"] == required.path and item["status"] == "missing" for item in first["files"]
    )
    old_json = store.task_result(task.task_id)
    (root / required.path).write_bytes(original)
    queued = store.retry_task(task.task_id)
    assert queued.status == "queued" and queued.attempt == 1
    second = run_media_check_task(store, task.task_id, root)
    assert second.status == "succeeded" and second.attempt == 2
    attempts = store.task_attempts(task.task_id)
    assert [item.status for item in attempts] == ["failed", "succeeded"]
    assert store.task_result(task.task_id, 1) == old_json
    assert _report(store, task.task_id, 1)["ok"] is False
    assert _report(store, task.task_id, 2)["ok"] is True
    store.verify()


def test_missing_manifest_requirement_and_bad_root_are_diagnosed(
    tmp_path: Path, listed: tuple[Any, ...]
) -> None:
    store, project, summary, _, root = listed
    task = _create(store, project.id, summary.book_id)
    bad = run_media_check_task(store, task.task_id, tmp_path / "missing-root")
    assert bad.status == "failed"
    report = _report(store, task.task_id)
    assert report["ok"] is False and report["root_error"]
    assert all(item["status"] == "error" for item in report["files"])

    base = build_production_plan(read_document(FIXTURE).text, strict=True)
    unlisted_project = Project.new("无清单", script=read_document(FIXTURE).text)
    unlisted_store = WorkspaceStore.create(tmp_path / "unlisted.sqlite", journal_mode="delete")
    unlisted_store.import_library(ProjectLibrary.of((unlisted_project,), unlisted_project.id))
    unlisted_summary = unlisted_store.add_book(
        start_direction(base), project_id=unlisted_project.id
    )
    unlisted_task = _create(unlisted_store, unlisted_project.id, unlisted_summary.book_id)
    failed = run_media_check_task(unlisted_store, unlisted_task.task_id, root)
    assert failed.status == "failed"
    unlisted_report = _report(unlisted_store, unlisted_task.task_id)
    assert unlisted_report["manifest_present"] is False
    assert unlisted_report["missing_requirements"]
    assert unlisted_report["ok"] is False
    unlisted_store.verify()


def test_lease_expiry_reclaims_and_old_worker_cannot_write(
    listed: tuple[Any, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, project, summary, _, _ = listed
    task = _create(store, project.id, summary.book_id)
    first = store.claim_task(task.task_id, lease_ms=1000)
    assert first.task.status == "running" and first.task.attempt == 1
    base = workspace_module._now_ms()
    monkeypatch.setattr(workspace_module, "_now_ms", lambda: base + 2000)
    second = store.claim_task(task.task_id, lease_ms=1000)
    assert second.task.attempt == 2 and second.worker_token != first.worker_token
    attempts = store.task_attempts(task.task_id)
    assert attempts[0].status == "failed" and attempts[0].error == "执行租约已过期"
    with pytest.raises(ValueError, match="其他执行者"):
        store.finish_task(
            task.task_id,
            first.worker_token,
            status="failed",
            error="迟到结果",
        )
    done = store.finish_task(
        task.task_id,
        second.worker_token,
        status="succeeded",
        result_json='{"ok":true}',
    )
    assert done.status == "succeeded" and done.attempt == 2
    assert store.task_result(task.task_id, 1) is None
    assert _report(store, task.task_id, 2) == {"ok": True}
    store.verify()


def test_expired_finish_is_rejected_and_concurrent_claim_has_one_winner(
    listed: tuple[Any, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, project, summary, _, _ = listed
    task = _create(store, project.id, summary.book_id)
    claim = store.claim_task(task.task_id, lease_ms=1000)
    base = workspace_module._now_ms()
    monkeypatch.setattr(workspace_module, "_now_ms", lambda: base + 2000)
    with pytest.raises(ValueError, match="租约已过期"):
        store.finish_task(task.task_id, claim.worker_token, status="succeeded", result_json="{}")
    assert store.task(task.task_id).status == "running"
    second = _create(store, project.id, summary.book_id)

    def claim_once(_: int) -> str:
        try:
            store.claim_task(second.task_id, lease_ms=3000)
        except ValueError as exc:
            return str(exc)
        return "claimed"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(claim_once, [1, 2]))
    assert sorted(outcomes) == ["claimed", "任务正在执行，请稍后重试"]


def test_cancel_running_and_queued_then_retry(
    listed: tuple[Any, ...],
) -> None:
    store, project, summary, _, root = listed
    task = _create(store, project.id, summary.book_id)
    claim = store.claim_task(task.task_id, lease_ms=1000)
    cancelled = store.cancel_task(task.task_id)
    assert cancelled.status == "cancelled"
    assert store.task_attempts(task.task_id)[0].status == "cancelled"
    with pytest.raises(ValueError, match="其他执行者|状态已改变"):
        store.finish_task(task.task_id, claim.worker_token, status="failed", error="迟到")
    with pytest.raises(ValueError, match="已结束"):
        store.claim_task(task.task_id)
    assert store.cancel_task(task.task_id).status == "cancelled"
    requeued = store.retry_task(task.task_id)
    assert requeued.status == "queued" and requeued.attempt == 1
    done = run_media_check_task(store, task.task_id, root)
    assert done.status == "succeeded" and done.attempt == 2

    queued = _create(store, project.id, summary.book_id)
    assert store.cancel_task(queued.task_id).status == "cancelled"
    with pytest.raises(ValueError, match="已结束"):
        store.claim_task(queued.task_id)
    assert store.retry_task(queued.task_id).status == "queued"
    assert run_media_check_task(store, queued.task_id, root).status == "succeeded"


def test_task_attempt_immutability_and_tamper_detection(
    listed: tuple[Any, ...],
) -> None:
    store, project, summary, _, root = listed
    task = _create(store, project.id, summary.book_id)
    run_media_check_task(store, task.task_id, root)
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        with pytest.raises(sqlite3.DatabaseError, match="不可改写"):
            db.execute(
                "UPDATE task_attempts SET result_json = '{}' WHERE task_id = ?",
                (task.task_id,),
            )
        db.execute("DROP TRIGGER task_attempts_immutable_terminal")
        db.execute(
            "UPDATE task_attempts SET result_json = '{}' WHERE task_id = ?",
            (task.task_id,),
        )
    with pytest.raises(ValueError, match="任务结果与摘要不一致|任务"):
        store.verify()
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        with pytest.raises(sqlite3.DatabaseError, match="不可删除"):
            db.execute("DELETE FROM task_attempts WHERE task_id = ?", (task.task_id,))
        db.execute("DROP TRIGGER task_attempts_immutable_delete")
        db.execute("DELETE FROM task_attempts WHERE task_id = ?", (task.task_id,))
    # The deleted attempt makes the task invalid; verify reports the broken audit.
    with pytest.raises(ValueError, match="任务"):
        store.verify()


def test_task_is_bound_to_old_revision_after_new_commit(listed: tuple[Any, ...]) -> None:
    store, project, summary, book, root = listed
    task = _create(store, project.id, summary.book_id)
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    w.apply(w.preview(_listener(book)), operation_id="task-v2")
    assert store.book(summary.book_id).revision == 2
    done = run_media_check_task(store, task.task_id, root)
    assert done.status == "succeeded"
    report = _report(store, task.task_id)
    assert report["revision"] == 1 and report["head"] == summary.head
    store.verify()


def test_backup_restore_keeps_tasks_and_attempts(listed: tuple[Any, ...], tmp_path: Path) -> None:
    store, project, summary, _, root = listed
    task = _create(store, project.id, summary.book_id)
    run_media_check_task(store, task.task_id, root)
    backup = store.backup(tmp_path / "tasks.sqlite")
    restored = WorkspaceStore.restore(backup, tmp_path / "restored.sqlite")
    assert restored.info().task_count == 1
    assert restored.task(task.task_id) == store.task(task.task_id)
    assert restored.task_attempts(task.task_id) == store.task_attempts(task.task_id)
    assert restored.task_result(task.task_id) == store.task_result(task.task_id)
    restored.verify()


def test_v4_to_v5_migration_creates_generation_requests_and_keeps_history(
    listed: tuple[Any, ...], tmp_path: Path
) -> None:
    store, project, summary, book, root = listed
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    w.apply(w.preview(_listener(book)), operation_id="migration-v2")
    w.build_index()
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        db.execute("DROP TRIGGER workspace_tasks_immutable_input")
        db.execute("DROP TRIGGER workspace_tasks_immutable_delete")
        db.execute("DROP TRIGGER task_attempts_immutable_terminal")
        db.execute("DROP TRIGGER task_attempts_immutable_delete")
        db.execute("DROP TRIGGER generation_requests_immutable_input")
        db.execute("DROP TRIGGER generation_requests_immutable_terminal")
        db.execute("DROP TRIGGER generation_requests_no_delete")
        db.execute("DROP TABLE generation_requests")
        db.execute("DELETE FROM schema_migrations WHERE version = 5")
        db.execute("PRAGMA user_version = 4")
    with pytest.raises(ValueError, match="需要升级|workspace migrate"):
        WorkspaceStore(store.path)
    result = WorkspaceStore.migrate(store.path)
    assert result.previous_version == 4 and result.current_version == 5
    assert result.backup is not None and result.backup.name.endswith(".v4.backup.sqlite")
    migrated = WorkspaceStore(store.path)
    assert migrated.book(summary.book_id).revision == 2
    assert migrated.find_operation(project.id, "migration-v2") is not None
    assert migrated.info().task_count == 0
    assert migrated.info().schema_version == 5
    task = _create(migrated, project.id, summary.book_id)
    assert run_media_check_task(migrated, task.task_id, root).status == "succeeded"
    migrated.verify()
    from_backup = WorkspaceStore.restore(result.backup, tmp_path / "from-v3.sqlite")
    assert from_backup.info().schema_version == 5
    from_backup.verify()


def test_task_validation_and_cli_roundtrip(
    listed: tuple[Any, ...],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store, project, summary, _, root = listed
    with pytest.raises(ValueError, match="任务 ID"):
        store.task("bad")
    with pytest.raises(ValueError, match="项目 ID"):
        store.tasks(project_id="bad")
    with pytest.raises(ValueError, match="任务状态"):
        store.tasks(status="bad")
    with pytest.raises(ValueError, match="任务类型"):
        store.create_task(project.id, summary.book_id, task_type="unknown")
    with pytest.raises(ValueError, match="任务不存在"):
        store.task("0" * 32)
    with pytest.raises(ValueError, match="任务不存在"):
        store.cancel_task("0" * 32)
    with pytest.raises(ValueError, match="任务不存在"):
        store.retry_task("0" * 32)

    base = ["--project-id", project.id, "--book-id", summary.book_id, str(store.path)]
    assert main(["workspace", "task", "create", *base]) == 0
    created = json.loads(capsys.readouterr().out)
    assert created["status"] == "queued" and created["task_type"] == "media-check"
    task_id = created["task_id"]
    assert (
        main(
            [
                "workspace",
                "task",
                "run",
                "--task-id",
                task_id,
                "--media-root",
                str(root),
                str(store.path),
            ]
        )
        == 0
    )
    ran = json.loads(capsys.readouterr().out)
    assert ran["task"]["status"] == "succeeded" and ran["result"]["ok"] is True
    assert main(["workspace", "task", "show", "--task-id", task_id, str(store.path)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["task"]["task_id"] == task_id
    assert shown["attempts"] and "worker_token" not in shown["attempts"][0]
    assert main(["workspace", "task", "result", "--task-id", task_id, str(store.path)]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert main(["workspace", "task", "list", "--project-id", project.id, str(store.path)]) == 0
    listed_tasks = json.loads(capsys.readouterr().out)
    assert [item["task_id"] for item in listed_tasks["tasks"]] == [task_id]
    assert main(["workspace", "info", str(store.path)]) == 0
    assert "任务：1" in capsys.readouterr().out

    other = _create(store, project.id, summary.book_id)
    assert main(["workspace", "task", "cancel", "--task-id", other.task_id, str(store.path)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "cancelled"
    assert main(["workspace", "task", "retry", "--task-id", other.task_id, str(store.path)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "queued"
    store.verify()


def test_cli_failed_task_returns_two_and_keeps_report(
    listed: tuple[Any, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    store, project, summary, book, root = listed
    assert (
        main(
            [
                "workspace",
                "task",
                "create",
                "--project-id",
                project.id,
                "--book-id",
                summary.book_id,
                str(store.path),
            ]
        )
        == 0
    )
    task_id = json.loads(capsys.readouterr().out)["task_id"]
    required = book.current.required_files[0]
    (root / required.path).unlink()
    assert (
        main(
            [
                "workspace",
                "task",
                "run",
                "--task-id",
                task_id,
                "--media-root",
                str(root),
                str(store.path),
            ]
        )
        == 2
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["task"]["status"] == "failed" and payload["result"]["ok"] is False
    assert main(["workspace", "task", "result", "--task-id", task_id, str(store.path)]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert (
        main(
            ["workspace", "task", "result", "--task-id", task_id, "--attempt", "9", str(store.path)]
        )
        == 2
    )
    assert "尝试不存在" in capsys.readouterr().err
