"""5B.3 derived shot projections: verified cache hits, invalidation, rebuild and migration."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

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
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore
from jiang_theatre.workbench import ChangePreview, ShotView
from jiang_theatre.workbench.sqlite import PROJECTION_VERSION, SqliteWorkbench

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def sample_text() -> str:
    return read_document(FIXTURES / "acting.md").text


@pytest.fixture(scope="module")
def base_book(sample_text: str) -> DirectorBook:
    return start_direction(build_production_plan(sample_text, strict=True))


@pytest.fixture
def setup(tmp_path: Path, sample_text: str, base_book: DirectorBook) -> tuple[Any, ...]:
    project = Project.new("最后一封信", script=sample_text)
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


def test_index_build_hit_matches_authoritative_view_and_is_optional(
    setup: tuple[Any, ...],
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id)
    assert w.index_status().current_shots == 0
    assert w.index_status().stale_shots == 0
    size_before = store.info().file_bytes
    view = w.shot(6)
    assert store.info().file_bytes == size_before
    assert w.clear_index() == 0
    assert store.load_projection(project.id, summary.book_id, 6, PROJECTION_VERSION) is None
    report = w.build_index()
    assert report.built is True and report.shot_count == 18 and report.payload_bytes > 0
    assert report.head == summary.head and report.revision == 1
    hit = store.load_projection(project.id, summary.book_id, 6, PROJECTION_VERSION)
    assert hit is not None and hit.revision == 1
    assert ShotView.model_validate_json(hit.payload) == view
    assert w.shot(6) == view
    assert w.index_status().current_shots == 18
    assert w.index_status().min_shot_id == 1 and w.index_status().max_shot_id == 18
    assert store.info().projection_count == 18 and store.info().file_bytes > 0
    second = w.build_index()
    assert second.built is False and second.shot_count == 18
    assert w.clear_index() == 18
    assert w.shot(6) == view
    assert w.index_status().current_shots == 0
    assert w.build_index(force=True).built is True
    store.verify()


def test_cache_hit_does_not_read_or_replay_the_full_book(
    setup: tuple[Any, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id)
    view = w.shot(6)
    w.build_index()

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("cache hit must not read the full director book")

    monkeypatch.setattr(store, "linked_book", fail)
    assert w.shot(6) == view
    assert w.shot(7).revision == 1
    w.clear_index()
    with pytest.raises(AssertionError, match="full director book"):
        w.shot(6)


def test_old_projection_never_masquerades_as_current_version(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    w.build_index()
    old_hit = store.load_projection(project.id, summary.book_id, 6, PROJECTION_VERSION)
    assert old_hit is not None
    w.apply(w.preview(listener(base_book)), operation_id="op-v2")
    assert w.shot(6).revision == 2
    assert w.shot(6).shot.focus.label == "林晓"
    assert w.index_status().current_shots == 0
    assert w.index_status().stale_shots == 0
    assert store.info().projection_count == 0
    # A deliberately restored old row is derived data only; the current head wins.
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            """INSERT INTO shot_projections(book_id, head, rules_version,
                projection_version, shot_id, payload) VALUES(?, ?, ?, ?, ?, ?)""",
            (
                summary.book_id,
                old_hit.head,
                old_hit.rules_version,
                old_hit.projection_version,
                6,
                old_hit.payload,
            ),
        )
    assert w.index_status().stale_shots == 1 and w.index_status().current_shots == 0
    current = w.shot(6)
    assert current.revision == 2 and current.shot.focus.label == "林晓"
    assert store.verify() is None
    rebuilt = w.build_index()
    assert rebuilt.built is True and rebuilt.revision == 2
    assert w.index_status().stale_shots == 0
    assert w.shot(6) == current
    store.verify()


def test_corrupt_projection_falls_back_and_force_repairs(setup: tuple[Any, ...]) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id)
    expected = w.shot(6)
    w.build_index()
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        db.execute(
            "UPDATE shot_projections SET payload = '{broken' WHERE book_id = ? AND shot_id = 6",
            (summary.book_id,),
        )
    assert w.shot(6) == expected
    with pytest.raises(ValueError, match="投影"):
        store.verify()
    assert w.build_index(force=False).built is False
    assert w.build_index(force=True).built is True
    assert w.shot(6) == expected
    store.verify()


def test_wrong_projection_version_is_ignored(setup: tuple[Any, ...]) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id)
    w.build_index()
    assert store.load_projection(project.id, summary.book_id, 6, "9.9") is None
    hit = store.load_projection(project.id, summary.book_id, 6, PROJECTION_VERSION)
    assert hit is not None
    assert w.shot(6) == ShotView.model_validate_json(hit.payload)


def test_replace_projections_validates_rows_and_rolls_back(
    setup: tuple[Any, ...], base_book: DirectorBook
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id)
    w.build_index()
    before = w.index_status()
    payload = store.load_projection(project.id, summary.book_id, 1, PROJECTION_VERSION)
    assert payload is not None
    with pytest.raises(ValueError, match="连续且非空"):
        store.replace_projections(
            project.id,
            summary.book_id,
            head=summary.head,
            rules_version="1.0",
            projection_version=PROJECTION_VERSION,
            rows=(),
        )
    with pytest.raises(ValueError, match="连续且非空"):
        store.replace_projections(
            project.id,
            summary.book_id,
            head=summary.head,
            rules_version="1.0",
            projection_version=PROJECTION_VERSION,
            rows=((2, payload.payload),),
        )
    with pytest.raises(ValueError, match="内容与项目"):
        store.replace_projections(
            project.id,
            summary.book_id,
            head=summary.head,
            rules_version="1.0",
            projection_version=PROJECTION_VERSION,
            rows=((1, '{"kind":"wrong"}'),),
        )
    with pytest.raises(ValueError, match="导演本已改变"):
        store.replace_projections(
            project.id,
            summary.book_id,
            head="0" * 64,
            rules_version="1.0",
            projection_version=PROJECTION_VERSION,
            rows=((1, payload.payload),),
        )
    assert w.index_status() == before
    assert store.verify() is None
    with pytest.raises(ValueError, match="项目 ID"):
        store.load_projection("bad", summary.book_id, 6, PROJECTION_VERSION)
    with pytest.raises(ValueError, match="请求无效"):
        store.load_projection(project.id, summary.book_id, 0, PROJECTION_VERSION)
    with pytest.raises(ValueError, match="投影版本"):
        store.load_projection(project.id, summary.book_id, 6, "")
    with pytest.raises(ValueError, match="未关联"):
        store.clear_projections("0" * 32, summary.book_id)


def test_index_backup_restore_and_clear(setup: tuple[Any, ...], tmp_path: Path) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id)
    view = w.shot(6)
    w.build_index()
    backup = store.backup(tmp_path / "with-index.sqlite")
    restored = WorkspaceStore.restore(backup, tmp_path / "restored.sqlite")
    assert restored.info().projection_count == 18
    w2 = SqliteWorkbench(restored, project.id, summary.book_id)
    assert w2.shot(6) == view
    assert w2.build_index().built is False
    assert w2.clear_index() == 18
    assert restored.info().projection_count == 0
    restored.verify()


def test_v2_to_v3_migration_preserves_receipts_and_backup(
    setup: tuple[Any, ...], base_book: DirectorBook, tmp_path: Path
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    receipt = w.apply(w.preview(listener(base_book)), operation_id="op-v2")
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        _downgrade_to_v2(db)
    with pytest.raises(ValueError, match="需要升级|workspace migrate"):
        WorkspaceStore(store.path)
    result = WorkspaceStore.migrate(store.path)
    assert result.previous_version == 2 and result.current_version == 5
    assert result.backup is not None and result.backup.name.endswith(".v2.backup.sqlite")
    with closing(sqlite3.connect(result.backup, isolation_level=None)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
    migrated = WorkspaceStore(store.path)
    assert migrated.book(summary.book_id).revision == 2
    assert migrated.find_operation(project.id, "op-v2") is not None
    assert w.operation("op-v2") == receipt
    assert migrated.info().projection_count == 0
    w2 = SqliteWorkbench(migrated, project.id, summary.book_id)
    assert w2.shot(6).revision == 2
    assert w2.build_index().built is True
    migrated.verify()
    from_backup = WorkspaceStore.restore(result.backup, tmp_path / "from-v2.sqlite")
    assert from_backup.info().schema_version == 5
    assert from_backup.info().projection_count == 0
    assert from_backup.find_operation(project.id, "op-v2") is None
    from_backup.verify()


def test_failed_v2_to_v3_migration_keeps_old_schema_and_backup(
    setup: tuple[Any, ...], tmp_path: Path
) -> None:
    store, project, summary, _ = setup
    w = SqliteWorkbench(store, project.id, summary.book_id, confirm=approve)
    w.apply(w.preview(listener(store.book(summary.book_id))), operation_id="op-v2")
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        _downgrade_to_v2(db)
        db.execute("CREATE TABLE shot_projections (x INTEGER)")
    backup = tmp_path / "before-v3.sqlite"
    with pytest.raises(ValueError, match="约束|失败"):
        WorkspaceStore.migrate(store.path, backup=backup)
    assert backup.exists()
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE name = 'shot_projections'"
        ).fetchone() == ("shot_projections",)
    # A stray table remains; removing it is a manual repair outside automatic migration.
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        db.execute("DROP TABLE shot_projections")
    result = WorkspaceStore.migrate(store.path, backup=tmp_path / "after-repair.sqlite")
    assert result.current_version == 5
    assert store.find_operation(project.id, "op-v2") is not None


def test_cli_index_and_info(setup: tuple[Any, ...], capsys: pytest.CaptureFixture[str]) -> None:
    store, project, summary, _ = setup
    base = ["--project-id", project.id, "--book-id", summary.book_id, str(store.path)]
    assert main(["workspace", "workbench", "index", *base]) == 0
    report = __import__("json").loads(capsys.readouterr().out)
    assert report["built"] is True and report["shot_count"] == 18
    assert main(["workspace", "workbench", "index", *base]) == 0
    assert __import__("json").loads(capsys.readouterr().out)["built"] is False
    assert main(["workspace", "workbench", "index", "--force", *base]) == 0
    assert __import__("json").loads(capsys.readouterr().out)["built"] is True
    assert main(["workspace", "info", str(store.path)]) == 0
    info = capsys.readouterr().out
    assert (
        "单镜投影：18" in info
        and "任务：0" in info
        and "数据文件：" in info
        and "结构版本：5" in info
    )
    assert main(["workspace", "workbench", "index", "--clear", *base]) == 0
    assert __import__("json").loads(capsys.readouterr().out) == {"cleared": 18}
    assert main(["workspace", "workbench", "shot", "--shot", "6", *base]) == 0
    shot = ShotView.model_validate_json(capsys.readouterr().out)
    assert shot.revision == 1
    assert main(["workspace", "workbench", "index", "--clear", "--force", *base]) == 2
    assert "不能同时" in capsys.readouterr().err
    store.verify()
