from pathlib import Path

import pytest

from jiang_theatre import generate
from jiang_theatre.cli import main
from jiang_theatre.security import read_result
from jiang_theatre.storage import ProjectStore


def test_cli_project_lifecycle_and_build(
    tmp_path: Path, fixtures_dir: Path, rain_script: str, capsys: pytest.CaptureFixture[str]
) -> None:
    store = ProjectStore(tmp_path / "剧本 库.json")
    cmd = ["project", "--library", str(store.path)]
    source = fixtures_dir / "rain_night.txt"
    assert main([*cmd, "new", "雨夜", "--script", str(source), "--aspect", "16:9"]) == 0
    original = store.read().get()
    assert main([*cmd, "edit", "--pin", "--notes", "焦点A", "--segment-seconds", "20"]) == 0
    assert main([*cmd, "copy"]) == 0
    copy = store.read().projects[0]
    assert main([*cmd, "switch", copy.id]) == 0
    assert main([*cmd, "edit", "--title", "改稿", "--notes", "无", "--no-pin"]) == 0
    assert main([*cmd, "list", "--query", "焦点a"]) == 0
    captured = capsys.readouterr()
    assert "[置顶] 雨夜" in captured.out and "改稿" not in captured.out
    assert "林晚" not in captured.out
    assert store.read().active_id == copy.id
    project = store.read().get(original.id)
    assert project.options.aspect == "16:9" and project.options.segment_seconds == 20
    result = tmp_path / "result.json"
    assert main([*cmd, "build", "--id", original.id, "-o", str(result)]) == 0
    assert read_result(result).result == generate(rain_script, project.options)
    direct = tmp_path / "direct.json"
    assert (
        main(
            ["build", str(source), "--aspect", "16:9", "--segment-seconds", "20", "-o", str(direct)]
        )
        == 0
    )
    assert direct.read_bytes() == result.read_bytes()
    assert main(["validate", str(result)]) == 0
    assert main([*cmd, "build", "-o", str(result)]) == 2
    assert main([*cmd, "delete", copy.id]) == 0
    assert store.read().get().id == original.id
    assert main([*cmd, "delete", original.id]) == 2


def test_cli_import_export_and_reload(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    library = tmp_path / "library.json"
    cmd = ["project", "--library", str(library)]
    assert main([*cmd, "import", str(fixtures_dir / "legacy_project_v2.json")]) == 0
    assert "请保留原备份" in capsys.readouterr().out
    backup = tmp_path / "backup.json"
    assert main([*cmd, "export", "-o", str(backup)]) == 0
    assert main([*cmd, "export", "-o", str(backup)]) == 2
    restored = tmp_path / "restored.json"
    assert main(["project", "--library", str(restored), "import", str(backup)]) == 0
    assert ProjectStore(restored).read() == ProjectStore(library).read()
    assert main(["validate", str(backup)]) == 2
    result = tmp_path / "result.json"
    assert main([*cmd, "build", "-o", str(result)]) == 0
    assert read_result(result).result.storyboard.total_shots != 999
    assert main([*cmd, "import", str(result)]) == 2


def test_empty_project_and_failed_edits_do_not_produce_results_or_echo_script(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "library.json"
    cmd = ["project", "--library", str(path)]
    assert main([*cmd, "new", "草稿"]) == 0
    out = tmp_path / "out.json"
    assert main([*cmd, "build", "-o", str(out)]) == 2
    assert not out.exists()
    assert main([*cmd, "edit"]) == 2
    assert main([*cmd, "edit", "--script", str(fixtures_dir / "rain_night.txt")]) == 0
    previous = path.read_bytes()
    bad = tmp_path / "bad.json"
    bad.write_text('{"kind":"jiang-theatre-projects","script":"不能回显的正文"}', encoding="utf-8")
    assert main([*cmd, "import", str(bad)]) == 2
    assert main([*cmd, "edit", "--episode-target-seconds", "2"]) == 2
    assert path.read_bytes() == previous
    errors = capsys.readouterr().err
    assert "不能回显的正文" not in errors and "林晚" not in errors and "Traceback" not in errors
