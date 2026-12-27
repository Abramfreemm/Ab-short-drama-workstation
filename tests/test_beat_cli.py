"""End-to-end CLI checks for scripts, stored projects, sidecars and published contracts."""

import json
from pathlib import Path

import pytest

from jiang_theatre import BeatPlan, EngineOptions, analyze_beats, beats_markdown
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object, read_result
from jiang_theatre.storage import ProjectStore


def test_cli_station_roundtrip_and_revision_scope(tmp_path: Path, fixtures_dir: Path) -> None:
    source = str(fixtures_dir / "continuity.md")
    review = str(fixtures_dir / "continuity.review.json")
    edits = str(fixtures_dir / "pack.edits.json")
    board, base, pack, plan, repeat, report = (
        str(tmp_path / n)
        for n in ("board.json", "v1.json", "v2.json", "plan.json", "repeat.json", "report.md")
    )
    assert main(["build", source, "-o", board]) == 0
    assert main(["pack", "build", source, "--review", review, "--strict", "-o", base]) == 0
    assert (
        main(
            ["pack", "build", source, "--previous", base, "--edits", edits, "--strict", "-o", pack]
        )
        == 0
    )
    snapshots = {p: Path(p).read_bytes() for p in (board, base, pack, source)}
    args = ["beats", "plan", source, "--reconcile", board, "--pack", pack, "--strict"]
    assert main([*args, "-o", plan]) == 0 and main([*args, "-o", repeat]) == 0
    assert Path(plan).read_bytes() == Path(repeat).read_bytes()
    model = BeatPlan.model_validate(read_json_object(plan))
    assert len(model.shots) == 6 and len(model.source_body_lines) == 9
    assert model.shots[-1].card_ids[-3:] == ("prop.p5.1.v2", "character.c1.1", "look.c1.1.v2")
    assert main(["beats", "report", plan, "-o", report]) == 0
    assert Path(report).read_text(encoding="utf-8") == beats_markdown(model)
    check = ["beats", "check", plan]
    assert main(check) == 0
    assert main([*check, "--source", source, "--result", board, "--pack", pack]) == 0
    assert main([*check, "--result", board, "--pack", pack]) == 0
    assert main([*check, "--result", board, "--pack", base]) == 2
    assert main([*check, "--source", source, "--result", board]) == 2
    assert main([*check, "--pack", pack]) == 2
    assert main(["beats", "report", plan, "-o", report]) == 2
    for old, content in snapshots.items():
        assert main([*args, "-o", old]) == 2
        assert Path(old).read_bytes() == content


def test_unlinked_cli_and_replay_against_source(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "english.txt"
    output = tmp_path / "plan.json"
    base = ["beats", "plan", str(src), "-o", str(output)]
    assert main([*base, "--strict"]) == 2 and not output.exists()
    assert main([*base, "--id", "not-a-library"]) == 2 and not output.exists()
    assert main([*base, "--encoding", "utf-8"]) == 0
    check = ["beats", "check", str(output), "--source", str(src)]
    assert main(check) == 0
    p = read_json_object(output)
    assert not p["shots"]
    p["units"][0]["lines"][0]["text"] = "unverified changes"
    output.write_text(json.dumps(p), encoding="utf-8")
    assert main(check) == 2


def test_strict_rebuild_detects_modified_camera_without_writing(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    source = str(fixtures_dir / "rain_night.txt")
    board = tmp_path / "board.json"
    target = tmp_path / "out.json"
    assert main(["build", source, "--seed", "custom", "-o", str(board)]) == 0
    data = read_json_object(board)
    shot = data["result"]["storyboard"]["segments"][0]["shots"][0]
    shot["movement"] = "固定" if shot["movement"] != "固定" else "跟随"
    board.write_text(json.dumps(data), encoding="utf-8")
    command = ["beats", "plan", source, "--reconcile", str(board), "-o", str(target)]
    assert main([*command, "--strict"]) == 2 and not target.exists()
    assert main(command) == 0 and read_json_object(target)["options"]["seed"] == "custom"
    assert main(["beats", "check", str(target), "--result", str(board)]) == 0
    assert (
        main(
            [
                "beats",
                "plan",
                str(fixtures_dir / "continuity.md"),
                "--reconcile",
                str(board),
                "-o",
                str(tmp_path / "wrong.json"),
            ]
        )
        == 2
    )
    assert not (tmp_path / "wrong.json").exists()


def test_project_specific_settings_mapping_and_no_active_project_change(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    doc = read_document(fixtures_dir / "imports/station.pdf")
    store = ProjectStore(tmp_path / "library.json")
    project = store.create(
        "station", script=doc, options=EngineOptions(pace_mode="horizontal", seed="offline")
    )
    store.create("other", script="甲：走吧。")
    original = store.path.read_bytes()
    board = tmp_path / "board.json"
    plan = tmp_path / "plan.json"
    assert (
        main(
            ["project", "--library", str(store.path), "build", "--id", project.id, "-o", str(board)]
        )
        == 0
    )
    args = [
        "beats",
        "plan",
        "--library",
        str(store.path),
        "--id",
        project.id,
        "--reconcile",
        str(board),
        "--strict",
    ]
    assert main([*args, "-o", str(plan)]) == 0
    assert main([*args, "-o", str(store.path)]) == 2
    current = BeatPlan.model_validate(read_json_object(plan))
    assert current.options == project.options and current.locate(3).page == 2
    assert current == analyze_beats(doc.text, source_map=doc.mapping, result=read_result(board))
    assert store.path.read_bytes() == original


def test_normalized_document_keeps_subtitle_coordinates(tmp_path: Path, fixtures_dir: Path) -> None:
    source = str(fixtures_dir / "imports/station.srt")
    doc, board, out = (str(tmp_path / n) for n in ("doc.json", "board.json", "out.json"))
    assert main(["ingest", source, "-o", doc]) == 0
    assert main(["build", source, "-o", board]) == 0
    assert main(["beats", "plan", doc, "--reconcile", board, "--strict", "-o", out]) == 0
    assert main(["beats", "check", out, "--source", source, "--result", board]) == 0
    assert BeatPlan.model_validate(read_json_object(out)).locate(2).start_ms == 1200


@pytest.mark.parametrize(
    "bad", ['{"secret":"demo"}', '{"id":1,"id":2}', "[]", '{"kind":"jiang-theatre-beat-plan"}']
)
def test_invalid_reports_are_not_written(tmp_path: Path, bad: str) -> None:
    plan = tmp_path / "untrusted.json"
    out = tmp_path / "report.md"
    plan.write_text(bad, encoding="utf-8")
    assert main(["beats", "report", str(plan), "-o", str(out)]) == 2
    assert not out.exists()
