"""Round-trip CLI checks, including external source checks and read-only pack reports."""

import json
from pathlib import Path

import pytest

from jiang_theatre import CameraPlan, EngineOptions, build_camera_plan, camera_markdown
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object
from jiang_theatre.storage import ProjectStore


def test_roundtrip_existing_timing_and_variant_diff(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = str(fixtures_dir / "rain_night.txt")
    t, a, b, again, r, d = [
        str(tmp_path / n)
        for n in ("t.json", "a.json", "b.json", "repeat.json", "report.md", "diff.md")
    ]
    assert (
        main(
            [
                "timing",
                "plan",
                src,
                "--segment-seconds",
                "8",
                "--episode-target",
                "1=50",
                "--episode-target",
                "2=22",
                "--strict",
                "-o",
                t,
            ]
        )
        == 0
    )
    inputs = {f: Path(f).read_bytes() for f in (t, src)}
    cmd = ["camera", "plan", "--timing", t, "--density", "dense", "--strict"]
    assert main([*cmd, "-o", a]) == 0 and main([*cmd, "-o", again]) == 0
    assert Path(a).read_bytes() == Path(again).read_bytes()
    assert main([*cmd, "--variant", "2", "-o", b]) == 0
    assert main(["camera", "diff", a, b, "-o", d]) == 0
    assert "景别" in Path(d).read_text(encoding="utf-8")
    assert main(["camera", "report", a, "-o", r]) == 0
    plan = CameraPlan.model_validate(read_json_object(a))
    assert Path(r).read_text(encoding="utf-8") == camera_markdown(plan)
    assert main(["camera", "check", a, "--timing", t, "--source", src, "--strict"]) == 0
    assert main(["camera", "check", a, "--source", str(fixtures_dir / "english.txt")]) == 2
    assert main(["camera", "check", a, "--timing", a]) == 2
    assert main(["camera", "report", a, "-o", r]) == 2
    capsys.readouterr()
    assert main(["camera", "trace", a, "--shot", "7"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["camera"]["speaker"] == "林晚" and info["camera"]["timing_ids"] == [7]
    assert info["pieces"][0]["span"] == [0, 21] and info["pieces"][0]["source_line"] == 8
    assert main(["camera", "trace", a, "--shot", "0"]) == 2
    for path, content in inputs.items():
        assert main([*cmd, "-o", path]) == 2
        assert Path(path).read_bytes() == content


def test_report_with_revision_and_exact_timed_candidates(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = str(fixtures_dir / "continuity.md")
    review = str(fixtures_dir / "continuity.review.json")
    edits = str(fixtures_dir / "pack.edits.json")
    board, v1, v2, beats, cam, report, fail = [
        str(tmp_path / n)
        for n in (
            "board.json",
            "v1.json",
            "v2.json",
            "beats.json",
            "cam.json",
            "view.md",
            "invalid.md",
        )
    ]
    assert main(["build", src, "-o", board]) == 0
    assert main(["pack", "build", src, "--review", review, "--strict", "-o", v1]) == 0
    assert (
        main(["pack", "build", src, "--previous", v1, "--edits", edits, "--strict", "-o", v2]) == 0
    )
    assert (
        main(["beats", "plan", src, "--reconcile", board, "--pack", v2, "--strict", "-o", beats])
        == 0
    )
    originals = {x: Path(x).read_bytes() for x in (board, v1, v2, beats)}
    assert main(["camera", "plan", "--beats", beats, "--density", "dense", "-o", cam]) == 0
    assert main(["camera", "report", cam, "--pack", v2, "-o", report]) == 0
    assert main(["camera", "check", cam, "--source", src, "--pack", v2]) == 0
    md = Path(report).read_text(encoding="utf-8")
    assert "prop.p5.1.v2" in md and "只供查阅" in md
    assert (
        main(["camera", "report", cam, "--pack", v1, "-o", fail]) == 2 and not Path(fail).exists()
    )
    assert main(["camera", "check", cam, "--pack", v1]) == 2
    assert main(["camera", "trace", cam, "--pack", v1, "--shot", "7"]) == 2
    for n in [1, 2, 6, 7]:
        capsys.readouterr()
        assert main(["camera", "trace", cam, "--pack", v2, "--shot", str(n)]) == 0
        result = json.loads(capsys.readouterr().out)
        cards = result["candidates"][0]["card_ids"]
        assert result["candidates"][0]["timing_id"] == n
        assert ("prop.p5.1.v2" in cards) == (n == 7)
        assert ("prop.p5.1.v1" in cards) == (n == 2)
    assert all(Path(path).read_bytes() == content for path, content in originals.items())


def test_strict_and_diagnostic_modes(tmp_path: Path, fixtures_dir: Path) -> None:
    source = str(fixtures_dir / "rain_night.txt")
    timing = str(tmp_path / "bad-t.json")
    cam = str(tmp_path / "cam.json")
    other = str(tmp_path / "other.json")
    diff = tmp_path / "diff.md"
    assert main(["timing", "plan", source, "--episode-target", "2=1", "-o", timing]) == 0
    cmd = ["camera", "plan", "--timing", timing, "-o", cam]
    assert main([*cmd, "--strict"]) == 2 and not Path(cam).exists()
    assert main(cmd) == 0
    assert main(["camera", "check", cam]) == 0 and main(["camera", "check", cam, "--strict"]) == 2
    assert main(["camera", "plan", source, "--variant", "2", "-o", other]) == 0
    assert main(["camera", "diff", cam, other, "-o", str(diff)]) == 2 and not diff.exists()


def test_library_is_read_only_and_uses_saved_project_fit(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    doc = read_document(fixtures_dir / "imports/station.pdf")
    store = ProjectStore(tmp_path / "project.json")
    first = store.create(
        "station", script=doc, options=EngineOptions(seed="keep", aspect="16:9", segment_seconds=20)
    )
    store.create("other", script="小林：你好。")
    saved = store.path.read_bytes()
    path = str(tmp_path / "a.json")
    current = str(tmp_path / "b.json")
    cmd = ["camera", "plan", "--library", str(store.path)]
    assert main([*cmd, "--id", first.id, "-o", path]) == 0
    a = CameraPlan.model_validate(read_json_object(path))
    assert a == build_camera_plan(doc.text, source_map=doc.mapping, engine_options=first.options)
    assert a.trace_shot(1)[0].origin.page == 1 and a.timing.options.segment_ms == 20000
    assert main([*cmd, "--seed", "look", "-o", current]) == 0
    b = CameraPlan.model_validate(read_json_object(current))
    assert (
        b.shots[0].speaker == "小林"
        and b.options.seed == "look"
        and b.timing.beats.options.seed != "look"
    )
    assert main([*cmd, "-o", str(store.path)]) == 2 and saved == store.path.read_bytes()


def test_normalized_document_and_source_coordinate_check(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    src = fixtures_dir / "imports/station.srt"
    shifted = tmp_path / "new.srt"
    shifted.write_text(
        src.read_text(encoding="utf-8").replace("01,200", "01,300"), encoding="utf-8"
    )
    doc = str(tmp_path / "doc.json")
    out = str(tmp_path / "cam.json")
    assert main(["ingest", str(src), "-o", doc]) == 0
    assert main(["camera", "plan", doc, "-o", out]) == 0
    assert main(["camera", "check", out, "--source", str(src)]) == 0
    assert main(["camera", "check", out, "--source", str(shifted)]) == 2
    assert CameraPlan.model_validate(read_json_object(out)).trace_shot(1)[0].origin.start_ms == 1200


@pytest.mark.parametrize(
    "args", [["--variant", "0"], ["--variant", "1001"], ["--seed", " "], ["--id", "bad"]]
)
def test_invalid_options_leave_no_artifact(
    tmp_path: Path, fixtures_dir: Path, args: list[str]
) -> None:
    out = tmp_path / "cam.json"
    assert main(["camera", "plan", str(fixtures_dir / "english.txt"), *args, "-o", str(out)]) == 2
    assert not out.exists()


@pytest.mark.parametrize(
    "raw", ["{}", "[]", '{"camera":1,"camera":2}', '{"seed":NaN}', '{"api_key":"private"}']
)
def test_untrusted_plans_fail_without_writing_or_printing_secrets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], raw: str
) -> None:
    src = tmp_path / "input.json"
    dst = tmp_path / "report.md"
    src.write_text(raw, encoding="utf-8")
    assert main(["camera", "report", str(src), "-o", str(dst)]) == 2
    assert main(["camera", "plan", "--timing", str(src), "-o", str(dst)]) == 2
    assert main(["camera", "plan", "--beats", str(src), "-o", str(dst)]) == 2
    captured = capsys.readouterr()
    assert not dst.exists() and "private" not in captured.out + captured.err
