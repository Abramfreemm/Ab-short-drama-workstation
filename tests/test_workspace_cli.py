"""CLI adapter for the explicit 5B.1 SQLite workspace; no background service."""

from __future__ import annotations

import json
from pathlib import Path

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
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore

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
        DirectorSheet(expected_revision=2, expected_head=book.head, reason="锁定 C8", lock=(8,)),
        strict=True,
    )


@pytest.fixture
def library(tmp_path: Path, sample_text: str) -> Path:
    project = Project.new("最后一封信", script=sample_text, notes="原始项目")
    return write_contract_atomic(
        tmp_path / "library.json", ProjectLibrary.of((project,), project.id)
    )


def test_workspace_cli_lifecycle_and_confirmations(
    tmp_path: Path, library: Path, sample_book: DirectorBook, capsys: pytest.CaptureFixture[str]
) -> None:
    project = ProjectLibrary.model_validate(read_json_object(library)).projects[0]
    db = tmp_path / "studio" / "workspace.sqlite"
    assert main(["workspace", "create", str(db), "--journal-mode", "delete"]) == 0
    captured = capsys.readouterr()
    assert "已创建空工作区" in captured.out and not captured.err
    assert main(["workspace", "info", str(db)]) == 0
    info_text = capsys.readouterr().out
    assert "项目：0" in info_text and "导演本：0" in info_text and "日志模式：delete" in info_text
    assert main(["workspace", "list", str(db)]) == 0
    assert "尚无项目" in capsys.readouterr().out
    assert main(["workspace", "books", str(db)]) == 0
    assert "没有导演本" in capsys.readouterr().out
    assert main(["workspace", "import", str(db), str(library)]) == 0
    captured = capsys.readouterr()
    assert "已导入 1 个项目" in captured.out and project.id in captured.out and not captured.err
    assert main(["workspace", "import", str(db), str(library)]) == 2
    assert "已有项目" in capsys.readouterr().err
    assert main(["workspace", "list", str(db)]) == 0
    listed = capsys.readouterr().out
    assert f"* {project.id}" in listed and "最后一封信" in listed

    book_file = write_contract_atomic(tmp_path / "letter.director.json", sample_book)
    assert main(["workspace", "import-book", str(db), str(book_file), "--project", project.id]) == 0
    imported = capsys.readouterr()
    assert "已导入导演本" in imported.out and "V3" in imported.out
    summary = WorkspaceStore(db).books()[0]
    assert main(["workspace", "books", str(db)]) == 0
    books_text = capsys.readouterr().out
    assert summary.book_id in books_text and "V3" in books_text and project.id in books_text
    assert main(["workspace", "verify", str(db)]) == 0
    assert "核验通过：1 个项目，1 本导演本" in capsys.readouterr().out

    exported = tmp_path / "exported.json"
    assert main(["workspace", "export", str(db), "-o", str(exported)]) == 0
    assert read_json_object(exported) == read_json_object(library)
    assert (
        main(
            [
                "workspace",
                "export",
                str(db),
                "--id",
                project.id,
                "-o",
                str(tmp_path / "single.json"),
            ]
        )
        == 0
    )
    assert (
        ProjectLibrary.model_validate(read_json_object(tmp_path / "single.json")).active_id
        == project.id
    )
    before = exported.read_bytes()
    assert main(["workspace", "export", str(db), "-o", str(exported)]) == 2
    assert "存在" in capsys.readouterr().err and exported.read_bytes() == before
    book_export = tmp_path / "book-export.json"
    assert (
        main(
            ["workspace", "export-book", str(db), "--book", summary.book_id, "-o", str(book_export)]
        )
        == 0
    )
    assert DirectorBook.model_validate(read_json_object(book_export)) == sample_book
    assert (
        main(
            [
                "workspace",
                "export-book",
                str(db),
                "--book",
                "0" * 64,
                "-o",
                str(tmp_path / "none.json"),
            ]
        )
        == 2
    )
    assert "找不到" in capsys.readouterr().err

    backup = tmp_path / "backup" / "snapshot.sqlite"
    assert main(["workspace", "backup", str(db), "-o", str(backup)]) == 0
    backup_text = capsys.readouterr().out
    assert "已备份工作区" in backup_text and "不包含外部媒体" in backup_text
    assert main(["workspace", "backup", str(db), "-o", str(backup)]) == 2
    assert "存在" in capsys.readouterr().err
    restored_path = tmp_path / "restored" / "workspace.sqlite"
    assert main(["workspace", "restore", str(backup), "-o", str(restored_path)]) == 0
    restored_text = capsys.readouterr().out
    assert "已恢复为新工作区" in restored_text
    before_restore = WorkspaceStore(db).info().instance_id
    restored = WorkspaceStore(restored_path)
    assert restored.info().instance_id != before_restore
    assert restored.book(summary.book_id) == sample_book
    assert main(["workspace", "verify", str(restored_path)]) == 0
    assert "核验通过" in capsys.readouterr().out


def test_workspace_cli_imports_legacy_browser_backup(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "legacy.sqlite"
    assert main(["workspace", "create", str(db), "--journal-mode", "delete"]) == 0
    capsys.readouterr()
    assert main(["workspace", "import", str(db), str(FIXTURES / "legacy_project_v2.json")]) == 0
    captured = capsys.readouterr()
    assert "已导入 1 个项目" in captured.out and "旧版仅迁移" in captured.out
    store = WorkspaceStore(db)
    assert store.projects()[0].title == "站台"
    assert store.projects()[0].options.style == "hk_retro"
    store.verify()
    assert main(["workspace", "info", str(db)]) == 0
    assert "项目：1" in capsys.readouterr().out


def test_workspace_cli_errors_are_clean_and_do_not_echo_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "empty.sqlite"
    assert main(["workspace", "create", str(db), "--journal-mode", "delete"]) == 0
    capsys.readouterr()
    assert main(["workspace", "create", str(db)]) == 2
    assert "存在" in capsys.readouterr().err
    bad = tmp_path / "private.json"
    bad.write_text(
        json.dumps(
            {
                "kind": "jiang-theatre-projects",
                "schema_version": "1.0",
                "active_id": "0" * 32,
                "projects": [],
                "api_key": "private-example",
            }
        ),
        encoding="utf-8",
    )
    assert main(["workspace", "import", str(db), str(bad)]) == 2
    captured = capsys.readouterr()
    assert "private-example" not in captured.out + captured.err
    assert "Traceback" not in captured.out + captured.err
    assert WorkspaceStore(db).projects() == ()
    assert main(["workspace", "import-book", str(db), str(bad)]) == 2
    assert "Traceback" not in capsys.readouterr().err
    assert main(["workspace", "info", str(tmp_path / "absent.sqlite")]) == 2
    assert "不存在" in capsys.readouterr().err
    assert (
        main(["workspace", "export-book", str(db), "--book", "bad", "-o", str(tmp_path / "x.json")])
        == 2
    )
    assert "导演本 ID" in capsys.readouterr().err
