"""Explicit SQLite workspace: lossless migration, journal integrity and recovery.

Also covers failure paths that must leave the JSON project library untouched.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from jiang_theatre import (
    DirectorBook,
    DirectorSheet,
    EngineOptions,
    ShotEdit,
    Subject,
    apply_revision,
    build_production_plan,
    start_direction,
)
from jiang_theatre.importers import read_document
from jiang_theatre.storage import (
    APPLICATION_ID,
    SCHEMA_VERSION,
    Project,
    ProjectLibrary,
    WorkspaceStore,
)
from jiang_theatre.storage import workspace as workspace_module

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def sample_text() -> str:
    return read_document(FIXTURES / "acting.md").text


@pytest.fixture(scope="module")
def sample_book(sample_text: str) -> DirectorBook:
    book = start_direction(build_production_plan(sample_text, strict=True))
    book = apply_revision(
        book,
        DirectorSheet(
            expected_revision=1,
            expected_head=book.head,
            reason="先看林晓的反应",
            shots=(
                ShotEdit(shot_id=6, angle="侧面", subject=Subject(kind="listener", name="林晓")),
            ),
        ),
        strict=True,
    )
    return apply_revision(
        book,
        DirectorSheet(
            expected_revision=2,
            expected_head=book.head,
            reason="保护后续引用",
            lock=(8,),
        ),
        strict=True,
    )


@pytest.fixture(scope="module")
def sample_library(sample_text: str) -> ProjectLibrary:
    normal = Project.new("最后一封信", script=sample_text, notes="保留原稿", pinned=True)
    documentary = read_document(FIXTURES / "imports/station.srt")
    mapped = Project.new("站台字幕", script=documentary.text, source_map=documentary.mapping)
    return ProjectLibrary.of((normal, mapped), normal.id)


def _raw(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def _copy(path: Path, tmp_path: Path, name: str) -> Path:
    destination = tmp_path / name
    shutil.copyfile(path, destination)
    return destination


def test_empty_workspace_identity_schema_and_no_json_yet(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "新工作区" / "studio.sqlite"
    store = WorkspaceStore.create(path)
    info = store.info()
    assert path.exists() and len(info.instance_id) == 32
    assert info.project_count == 0 and info.book_count == 0
    assert info.schema_version == SCHEMA_VERSION
    assert info.journal_mode in {"wal", "delete"}
    assert store.projects() == () and store.books() == ()
    with pytest.raises(ValueError, match="尚无项目"):
        store.export_library()
    store.verify()
    with closing(_raw(path)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables == {
            "schema_migrations",
            "project_inputs",
            "projects",
            "workspace",
            "director_books",
            "director_versions",
            "operation_receipts",
            "shot_projections",
            "workspace_tasks",
            "task_attempts",
            "generation_requests",
        }
        assert db.execute("PRAGMA application_id").fetchone() == (APPLICATION_ID,)
        assert db.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
        assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
    assert WorkspaceStore(path).info() == info
    with pytest.raises(FileExistsError):
        WorkspaceStore.create(path)
    assert capsys.readouterr().out == ""


def test_journal_compatibility_modes_are_explicit(tmp_path: Path) -> None:
    compatibility = WorkspaceStore.create(tmp_path / "delete.sqlite", journal_mode="delete")
    assert compatibility.info().journal_mode == "delete"
    compatibility.verify()
    if sqlite3.sqlite_version_info >= (3, 51, 3):
        modern = WorkspaceStore.create(tmp_path / "wal.sqlite", journal_mode="wal")
        assert modern.info().journal_mode == "wal"
        modern.verify()
    else:
        with pytest.raises(ValueError, match="WAL"):
            WorkspaceStore.create(tmp_path / "wal.sqlite", journal_mode="wal")
    with pytest.raises(ValueError, match="日志模式"):
        WorkspaceStore.create(tmp_path / "bad.sqlite", journal_mode="memory")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "name",
    ["..", "../outside.sqlite", "studio.sqlite-wal", "studio.sqlite-shm", "studio.sqlite-journal"],
)
def test_database_path_is_not_a_sidecar_or_parent_path(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError):
        WorkspaceStore.create(tmp_path / name)
    with pytest.raises(FileExistsError):
        WorkspaceStore.create(tmp_path)


def test_existing_links_sidecars_and_missing_files_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="不存在"):
        WorkspaceStore(tmp_path / "missing.sqlite")
    store = WorkspaceStore.create(tmp_path / "source.sqlite", journal_mode="delete")
    linked = tmp_path / "linked.sqlite"
    os.link(store.path, linked)
    with pytest.raises(ValueError, match="链接|普通文件"):
        WorkspaceStore(linked)
    sidecar = tmp_path / "with-sidecar.sqlite-wal"
    sidecar.write_text("left over", encoding="utf-8")
    with pytest.raises(ValueError, match="伴随文件"):
        WorkspaceStore.create(tmp_path / "with-sidecar.sqlite")
    assert not (tmp_path / "with-sidecar.sqlite").exists()
    plain = tmp_path / "not-a-workspace.sqlite"
    plain.write_bytes(b"plain text")
    with pytest.raises(ValueError, match="不是匠之剧场|结构不完整"):
        WorkspaceStore(plain)


def test_import_export_preserves_projects_sources_and_options(
    tmp_path: Path, sample_library: ProjectLibrary
) -> None:
    store = WorkspaceStore.create(tmp_path / "studio.sqlite")
    imported = store.import_library(sample_library)
    assert imported == sample_library
    assert store.projects() == sample_library.projects
    assert store.export_library() == sample_library
    for project in sample_library.projects:
        single = store.export_library(project_id=project.id)
        assert single.projects == (project,)
        assert single.active_id == project.id
    mapped = next(p for p in sample_library.projects if p.source_map is not None)
    assert store.projects()[-1].source_map == mapped.source_map
    with pytest.raises(ValueError, match="已有项目"):
        store.import_library(sample_library)
    with pytest.raises(ValueError, match="找不到"):
        store.export_library(project_id="0" * 32)
    store.verify()
    with closing(_raw(store.path)) as db:
        inputs = db.execute("SELECT COUNT(*) FROM project_inputs").fetchone()
        assert inputs == (2,)


def test_identical_input_text_with_independent_projects_is_shared_not_merged(
    tmp_path: Path,
) -> None:
    first = Project.new("甲", script="第1集\n程舟：你好。", notes="甲注")
    second = Project.new("乙", script="第1集\n程舟：你好。", notes="乙注", pinned=True)
    library = ProjectLibrary.of((first, second), second.id)
    store = WorkspaceStore.create(tmp_path / "same.sqlite")
    store.import_library(library)
    assert store.export_library() == library
    with closing(_raw(store.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM project_inputs").fetchone() == (1,)
    assert [p.title for p in store.projects()] == ["甲", "乙"]
    assert store.projects()[1].pinned is True


def test_book_import_roundtrip_is_append_only_and_bound_to_matching_source(
    tmp_path: Path, sample_library: ProjectLibrary, sample_book: DirectorBook
) -> None:
    project = sample_library.projects[0]
    store = WorkspaceStore.create(tmp_path / "letter.sqlite")
    store.import_library(sample_library)
    summary = store.add_book(sample_book, project_id=project.id)
    assert summary.revision == 3 and summary.head == sample_book.head
    assert store.books() == (summary,)
    assert store.books(project_id=project.id) == (summary,)
    assert store.book(summary.book_id) == sample_book
    store.verify()
    with pytest.raises(ValueError, match="已存在"):
        store.add_book(sample_book, project_id=project.id)
    with pytest.raises(ValueError, match="导演本 ID"):
        store.book("not-a-book-id")
    with pytest.raises(ValueError, match="找不到"):
        store.book("0" * 64)
    with pytest.raises(ValueError, match="项目 ID"):
        store.add_book(sample_book, project_id="bad")
    assert store.book(summary.book_id) == sample_book


def test_unlinked_book_can_be_preserved_and_reconstructed(
    tmp_path: Path, sample_book: DirectorBook
) -> None:
    store = WorkspaceStore.create(tmp_path / "unlinked.sqlite")
    summary = store.add_book(sample_book)
    assert summary.project_id is None and store.books() == (summary,)
    assert store.book(summary.book_id) == sample_book
    store.verify()
    with pytest.raises(ValueError, match="尚无项目"):
        store.export_library()
    with pytest.raises(ValueError, match="已存在"):
        store.add_book(sample_book)


def test_book_requires_same_source_parameters_and_mapping(
    tmp_path: Path, sample_text: str, sample_book: DirectorBook
) -> None:
    source_mismatch = Project.new("另一稿", script="另一份原稿")
    option_mismatch = Project.new(
        "另一参数", script=sample_text, options=EngineOptions(aspect="16:9")
    )
    store = WorkspaceStore.create(tmp_path / "mismatch.sqlite")
    library = ProjectLibrary.of((source_mismatch, option_mismatch), source_mismatch.id)
    store.import_library(library)
    with pytest.raises(ValueError, match="原稿"):
        store.add_book(sample_book, project_id=source_mismatch.id)
    with pytest.raises(ValueError, match="参数"):
        store.add_book(sample_book, project_id=option_mismatch.id)
    assert store.books() == ()
    store.verify()


def test_source_map_participates_in_identity(tmp_path: Path) -> None:
    # A book built from a document with provenance cannot bind to a plain-text copy.
    document = read_document(FIXTURES / "imports/station.docx")
    book = start_direction(
        build_production_plan(document.text, source_map=document.mapping, strict=False)
    )
    project = Project.new("文档", script=document.text)
    store = WorkspaceStore.create(tmp_path / "map.sqlite")
    store.import_library(ProjectLibrary.of((project,), project.id))
    with pytest.raises(ValueError, match="来源映射"):
        store.add_book(book, project_id=project.id)
    with closing(_raw(store.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM director_books").fetchone() == (0,)


def test_failed_import_rolls_back_projects_books_and_inputs(
    tmp_path: Path, sample_library: ProjectLibrary, sample_book: DirectorBook
) -> None:
    store = WorkspaceStore.create(tmp_path / "atomic.sqlite")
    with closing(_raw(store.path)) as db:
        db.execute(
            """CREATE TRIGGER fail_project BEFORE INSERT ON projects
               WHEN NEW.ordinal = 1 BEGIN SELECT RAISE(ABORT, '模拟项目失败'); END"""
        )
    with pytest.raises(ValueError, match="约束"):
        store.import_library(sample_library)
    assert store.projects() == () and store.info().project_count == 0
    store.verify()
    with closing(_raw(store.path)) as db:
        db.execute("DROP TRIGGER fail_project")
    store.import_library(sample_library)
    project = sample_library.projects[0]
    with closing(_raw(store.path)) as db:
        db.execute(
            """CREATE TRIGGER fail_version BEFORE INSERT ON director_versions
               WHEN NEW.revision = 2 BEGIN SELECT RAISE(ABORT, '模拟版本失败'); END"""
        )
    with pytest.raises(ValueError, match="约束"):
        store.add_book(sample_book, project_id=project.id)
    assert store.books() == () and store.info().book_count == 0
    store.verify()
    with closing(_raw(store.path)) as db:
        db.execute("DROP TRIGGER fail_version")
    assert store.add_book(sample_book, project_id=project.id).revision == 3
    store.verify()


def test_tampered_business_content_is_rejected_even_when_sqlite_is_healthy(
    tmp_path: Path, sample_library: ProjectLibrary, sample_book: DirectorBook
) -> None:
    store = WorkspaceStore.create(tmp_path / "tamper.sqlite")
    store.import_library(sample_library)
    project = sample_library.projects[0]
    summary = store.add_book(sample_book, project_id=project.id)
    with closing(_raw(store.path)) as db:
        integrity = [tuple(row) for row in db.execute("PRAGMA integrity_check")]
        assert integrity == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        db.execute("DROP TRIGGER director_versions_immutable_update")
        row = db.execute("SELECT record FROM director_versions WHERE revision = 2").fetchone()
        record = json.loads(row[0])
        record["sheet"]["reason"] = "被替换的历史理由"
        db.execute(
            "UPDATE director_versions SET record = ? WHERE revision = 2 AND book_id = ?",
            (json.dumps(record, ensure_ascii=False), summary.book_id),
        )
    with pytest.raises((ValueError, ValidationError)):
        store.book(summary.book_id)
    with pytest.raises((ValueError, ValidationError)):
        store.verify()
    with pytest.raises((ValueError, ValidationError)):
        store.backup(tmp_path / "must-not-exist.sqlite")
    assert not (tmp_path / "must-not-exist.sqlite").exists()


def test_tampered_project_input_and_active_pointer_are_rejected(tmp_path: Path) -> None:
    project = Project.new("项目", script="第1集\n程舟：你好。")
    store = WorkspaceStore.create(tmp_path / "input-tamper.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    with closing(_raw(store.path)) as db:
        db.execute("DROP TRIGGER project_inputs_immutable_update")
        row = db.execute("SELECT input_id, payload FROM project_inputs").fetchone()
        payload = json.loads(row[1])
        payload["script"] = "被替换的剧本"
        db.execute(
            "UPDATE project_inputs SET payload = ? WHERE input_id = ?",
            (
                json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                row[0],
            ),
        )
    with pytest.raises(ValueError, match="摘要"):
        store.projects()
    with pytest.raises(ValueError, match="摘要"):
        store.verify()


def test_schema_version_application_id_and_migration_checksum_are_checked(
    tmp_path: Path,
) -> None:
    original = WorkspaceStore.create(tmp_path / "original.sqlite", journal_mode="delete")
    for name, statement, message in (
        ("future.sqlite", "PRAGMA user_version=6", "更新版本"),
        ("wrong-app.sqlite", "PRAGMA application_id=0", "不是匠之剧场"),
        ("no-migrations.sqlite", "DELETE FROM schema_migrations", "迁移记录"),
    ):
        copy = _copy(original.path, tmp_path, name)
        with closing(_raw(copy)) as db:
            db.execute(statement)
        with pytest.raises(ValueError, match=message):
            WorkspaceStore(copy)
    assert not (tmp_path / "missing.sqlite").exists()


def test_immutable_history_triggers_refuse_direct_changes(
    tmp_path: Path, sample_library: ProjectLibrary, sample_book: DirectorBook
) -> None:
    store = WorkspaceStore.create(tmp_path / "triggers.sqlite")
    store.import_library(sample_library)
    project = sample_library.projects[0]
    summary = store.add_book(sample_book, project_id=project.id)
    with closing(_raw(store.path)) as db, pytest.raises(sqlite3.IntegrityError, match="不可改写"):
        db.execute("UPDATE director_versions SET record = '{}' WHERE revision = 2")
    with closing(_raw(store.path)) as db, pytest.raises(sqlite3.IntegrityError, match="不可删除"):
        db.execute("DELETE FROM project_inputs")
    assert store.book(summary.book_id) == sample_book


def test_backup_is_single_file_same_instance_and_restore_gets_new_instance(
    tmp_path: Path, sample_library: ProjectLibrary, sample_book: DirectorBook
) -> None:
    store = WorkspaceStore.create(tmp_path / "live.sqlite")
    store.import_library(sample_library)
    project = sample_library.projects[0]
    summary = store.add_book(sample_book, project_id=project.id)
    original_info = store.info()
    backup = store.backup(tmp_path / "backup" / "snapshot.sqlite")
    snapshot = WorkspaceStore(backup)
    assert snapshot.info().instance_id == original_info.instance_id
    assert snapshot.info().journal_mode == "delete"
    assert snapshot.export_library() == sample_library
    assert snapshot.book(summary.book_id) == sample_book
    snapshot.verify()
    with closing(_raw(backup)) as db:
        assert not db.execute("SELECT name FROM sqlite_master WHERE name LIKE '%-wal'").fetchall()
    with pytest.raises(FileExistsError):
        store.backup(backup)
    with pytest.raises(ValueError, match="备份本身"):
        WorkspaceStore.restore(backup, backup)
    restored = WorkspaceStore.restore(backup, tmp_path / "restored.sqlite")
    assert restored.info().instance_id != original_info.instance_id
    assert restored.info().journal_mode == "delete"
    assert restored.export_library() == sample_library
    assert restored.book(summary.book_id) == sample_book
    restored.verify()
    with pytest.raises(FileExistsError):
        WorkspaceStore.restore(backup, tmp_path / "restored.sqlite")
    assert store.export_library() == sample_library


def test_failed_backup_does_not_publish_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = WorkspaceStore.create(tmp_path / "live.sqlite", journal_mode="delete")
    publish = "rename" if os.name == "nt" else "link"
    monkeypatch.setattr(os, publish, _fail_os)
    with pytest.raises(OSError, match="模拟发布失败"):
        store.backup(tmp_path / "failed.sqlite")
    assert not (tmp_path / "failed.sqlite").exists()
    assert not list(tmp_path.glob(".jiang-workspace-*"))


def _fail_os(*_args: Any, **_kwargs: Any) -> None:
    raise OSError("模拟发布失败")


def test_runtime_capability_selects_compatible_journal_and_guards_wal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 36, 0))
    with pytest.raises(ValueError, match="3.37"):
        WorkspaceStore.create(tmp_path / "too-old.sqlite")
    assert not (tmp_path / "too-old.sqlite").exists()
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 45, 0))
    compatibility = WorkspaceStore.create(tmp_path / "auto.sqlite")
    assert compatibility.info().journal_mode == "delete"
    compatibility.verify()
    with pytest.raises(ValueError, match="WAL"):
        WorkspaceStore.create(tmp_path / "wal-old.sqlite", journal_mode="wal")
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 51, 3))
    wal = WorkspaceStore.create(tmp_path / "wal.sqlite", journal_mode="wal")
    assert wal.info().journal_mode == "wal"
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 45, 0))
    with pytest.raises(ValueError, match="3.51.3"):
        WorkspaceStore(tmp_path / "wal.sqlite")


def test_corrupted_records_and_missing_inputs_are_reported(
    tmp_path: Path, sample_library: ProjectLibrary, sample_book: DirectorBook
) -> None:
    store = WorkspaceStore.create(tmp_path / "bad-records.sqlite", journal_mode="delete")
    project = sample_library.projects[0]
    store.import_library(sample_library)
    store.add_book(sample_book, project_id=project.id)
    with closing(_raw(store.path)) as db:
        db.execute("DROP TRIGGER project_inputs_immutable_update")
        row = db.execute("SELECT input_id FROM project_inputs LIMIT 1").fetchone()
        db.execute("UPDATE project_inputs SET payload = '{broken' WHERE input_id = ?", (row[0],))
    with pytest.raises(ValueError):
        store.verify()
    with pytest.raises(ValueError):
        store.projects()


def test_restore_rejects_a_tampered_backup_and_cleans_targets(
    tmp_path: Path,
    sample_library: ProjectLibrary,
    sample_book: DirectorBook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = WorkspaceStore.create(tmp_path / "source.sqlite", journal_mode="delete")
    store.import_library(sample_library)
    summary = store.add_book(sample_book, project_id=sample_library.projects[0].id)
    backup = store.backup(tmp_path / "snapshot.sqlite")
    broken = _copy(backup, tmp_path, "broken.sqlite")
    with closing(_raw(broken)) as db:
        db.execute("DROP TRIGGER director_versions_immutable_update")
        db.execute('UPDATE director_versions SET record = \'{"kind":"wrong"}\' WHERE revision = 2')
    with pytest.raises((ValueError, ValidationError)):
        WorkspaceStore.restore(broken, tmp_path / "never.sqlite")
    assert not (tmp_path / "never.sqlite").exists()
    assert not list(tmp_path.glob(".jiang-workspace-*"))
    assert store.book(summary.book_id) == sample_book

    monkeypatch.setattr(workspace_module, "_publish", _fail_os)
    with pytest.raises(OSError, match="模拟发布失败"):
        WorkspaceStore.restore(backup, tmp_path / "never-published.sqlite")
    assert not (tmp_path / "never-published.sqlite").exists()
    assert not list(tmp_path.glob(".jiang-workspace-*"))


def test_invalid_python_inputs_and_same_path_backup_are_refused(
    tmp_path: Path, sample_library: ProjectLibrary, sample_book: DirectorBook
) -> None:
    store = WorkspaceStore.create(tmp_path / "inputs.sqlite", journal_mode="delete")
    with pytest.raises(ValueError, match="项目库"):
        store.import_library("not a library")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="导演本"):
        store.add_book("not a book")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="找不到"):
        store.add_book(sample_book, project_id="0" * 32)
    with pytest.raises(ValueError, match="不能覆盖"):
        store.backup(store.path)
    with pytest.raises(FileExistsError, match="已存在"):
        WorkspaceStore.restore(store.backup(tmp_path / "copy.sqlite"), store.path)
    assert store.projects() == () and store.books() == ()


def test_create_race_publishes_one_workspace(tmp_path: Path) -> None:
    path = tmp_path / "race.sqlite"
    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(lambda _: _try_create(path), range(4)))
    assert sorted(outcomes) == ["created", "exists", "exists", "exists"]
    store = WorkspaceStore(path)
    store.verify()


def _try_create(path: Path) -> str:
    try:
        WorkspaceStore.create(path, journal_mode="delete")
    except FileExistsError:
        return "exists"
    return "created"


def test_sqlite_errors_are_mapped_to_bounded_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = WorkspaceStore.create(tmp_path / "errors.sqlite", journal_mode="delete")

    def fail_with(error: sqlite3.Error) -> Any:
        def fail(*_args: Any, **_kwargs: Any) -> Any:
            raise error

        return fail

    for error, message in (
        (sqlite3.OperationalError("database is locked"), "正在写入|忙碌"),
        (sqlite3.DatabaseError("file is not a database"), "损坏|不是有效"),
        (sqlite3.IntegrityError("check failed"), "约束"),
    ):
        monkeypatch.setattr(workspace_module, "_open_raw", fail_with(error))
        with pytest.raises(ValueError, match=message):
            store.info()
