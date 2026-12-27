"""A real project library, a 3A file, and normalized inputs use one timing engine."""

import json
from pathlib import Path

import pytest

from jiang_theatre import EngineOptions, TimingPlan, build_timing_plan, timing_markdown
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object
from jiang_theatre.storage import ProjectStore


def test_3a_files_replay_and_do_not_overwrite(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = str(fixtures_dir / "rain_night.txt")
    board, beats, plan, report, again, plain = (
        str(tmp_path / n)
        for n in ["board.json", "beats.json", "plan.json", "report.md", "again.json", "plain.json"]
    )
    assert main(["build", src, "-o", board]) == 0
    assert main(["beats", "plan", src, "--reconcile", board, "--strict", "-o", beats]) == 0
    assert main(["beats", "plan", src, "-o", plain]) == 0
    saved = {p: Path(p).read_bytes() for p in [src, board, beats]}
    args = [
        "timing",
        "plan",
        "--beats",
        beats,
        "--segment-seconds",
        "8",
        "--episode-target",
        "2=15",
        "--episode-target",
        "1=50.001",
    ]
    assert main([*args, "--strict", "-o", plan]) == 2 and not Path(plan).exists()
    assert main([*args, "-o", plan]) == 0
    assert main([*args, "-o", again]) == 0
    assert Path(plan).read_bytes() == Path(again).read_bytes()
    p = TimingPlan.model_validate(read_json_object(plan))
    assert p.episodes[0].duration_ms == 50001 and not p.feasible
    check = ["timing", "check", plan]
    assert main(check) == 0 and main([*check, "--strict"]) == 2
    assert main([*check, "--source", src, "--beats", beats]) == 0
    assert main([*check, "--beats", plain]) == 2
    assert main([*check, "--source", str(fixtures_dir / "english.txt")]) == 2
    assert main(["timing", "report", plan, "-o", report]) == 0
    assert Path(report).read_text(encoding="utf-8") == timing_markdown(p)
    assert main(["timing", "report", plan, "-o", report]) == 2
    capsys.readouterr()
    assert main(["timing", "trace", plan, "--shot", "7"]) == 0
    item = json.loads(capsys.readouterr().out)
    assert (item["span"], item["source_line"], item["speaker"]) == ([0, 21], 8, "林晚")
    assert main(["timing", "trace", plan, "--shot", "0"]) == 2
    assert main([*args, "--id", "wrong", "-o", str(tmp_path / "x.json")]) == 2
    for path, content in saved.items():
        assert main([*args, "-o", path]) == 2
        assert Path(path).read_bytes() == content


def test_library_uses_project_defaults_and_overrides_are_ephemeral(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    doc = read_document(fixtures_dir / "imports/station.pdf")
    store = ProjectStore(tmp_path / "library.json")
    proj = store.create(
        "test",
        script=doc,
        options=EngineOptions(
            pace_mode="horizontal",
            segment_seconds=22.322,
            episode_target_seconds=91.5,
            max_dialogue_chars=65,
        ),
    )
    store.create("active", script="小李：我来了。")
    snapshot = store.path.read_bytes()
    a, b, c = (str(tmp_path / name) for name in ["a.json", "b.json", "c.json"])
    cmd = ["timing", "plan", "--library", str(store.path)]
    assert main([*cmd, "--id", proj.id, "-o", a]) == 0
    plan = TimingPlan.model_validate(read_json_object(a))
    assert plan == build_timing_plan(doc.text, engine_options=proj.options, source_map=doc.mapping)
    assert (plan.options.target_ms, plan.options.segment_ms, plan.options.pace_mode) == (
        91500,
        22322,
        "horizontal",
    )
    assert plan.trace_shot(1)[0].origin.page == 1
    assert (
        main(
            [
                *cmd,
                "--id",
                proj.id,
                "--segment-seconds",
                "4.123",
                "--pace-mode",
                "standard",
                "--max-dialogue-chars",
                "32",
                "-o",
                b,
            ]
        )
        == 0
    )
    override = TimingPlan.model_validate(read_json_object(b))
    assert override.beats == plan.beats
    assert (
        override.options.segment_ms,
        override.options.target_ms,
        override.options.max_dialogue_chars,
        override.options.pace_mode,
    ) == (4123, 91500, 32, "standard")
    assert (
        main([*cmd, "-o", c]) == 0
        and TimingPlan.model_validate(read_json_object(c)).trace_shot(1)[0].speaker == "小李"
    )
    assert main([*cmd, "-o", str(store.path)]) == 2
    assert snapshot == store.path.read_bytes()


def test_srt_replay_requires_exact_original_coordinates(tmp_path: Path, fixtures_dir: Path) -> None:
    original = fixtures_dir / "imports/station.srt"
    shifted = tmp_path / "shifted.srt"
    shifted.write_text(
        original.read_text(encoding="utf-8").replace("01,200", "01,300"), encoding="utf-8"
    )
    assert read_document(original).text == read_document(shifted).text
    doc, plan = (str(tmp_path / name) for name in ["doc.json", "plan.json"])
    assert main(["ingest", str(original), "-o", doc]) == 0
    assert main(["timing", "plan", doc, "--strict", "-o", plan]) == 0
    assert main(["timing", "check", plan, "--strict", "--source", str(original)]) == 0
    assert main(["timing", "check", plan, "--source", str(shifted)]) == 2
    assert (
        TimingPlan.model_validate(read_json_object(plan)).trace_shot(1)[0].origin.start_ms == 1200
    )


def test_raw_text_encoding_and_no_implicit_script_leak(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "raw.txt"
    out = tmp_path / "plan.json"
    src.write_bytes("甲：这里是保密文本。".encode("gb18030"))
    assert main(["timing", "plan", str(src), "--encoding", "gb18030", "-o", str(out)]) == 0
    assert main(["timing", "check", str(out), "--source", str(src), "--encoding", "gb18030"]) == 0
    assert (
        main(
            [
                "timing",
                "plan",
                str(src),
                "--encoding",
                "gb18030",
                "--episode-target-seconds",
                "0.01",
                "--strict",
                "-o",
                str(tmp_path / "failed.json"),
            ]
        )
        == 2
    )
    captured = capsys.readouterr()
    assert "保密文本" not in captured.out + captured.err


@pytest.mark.parametrize(
    ("arg", "bad"),
    [("--segment-seconds", v) for v in ["nan", "0", "3.999", "45.001", "4.0001", "1e1"]]
    + [("--episode-target-seconds", v) for v in ["inf", "0", "x", "3600.001"]]
    + [("--episode-target", v) for v in ["1:20", "1=2=4", "1=-1", "3=20", "1=", "01=1", "0=4"]]
    + [("--max-dialogue-chars", "23"), ("--id", "not-here")],
)
def test_bad_limits_do_not_write(tmp_path: Path, fixtures_dir: Path, arg: str, bad: str) -> None:
    out = tmp_path / "plan.json"
    assert main(["timing", "plan", str(fixtures_dir / "timing.md"), arg, bad, "-o", str(out)]) == 2
    assert not out.exists()


def test_duplicate_episode_settings_refused(tmp_path: Path, fixtures_dir: Path) -> None:
    out = tmp_path / "out.json"
    assert (
        main(
            [
                "timing",
                "plan",
                str(fixtures_dir / "timing.md"),
                "--episode-target",
                "1=12",
                "--episode-target",
                "1=15",
                "-o",
                str(out),
            ]
        )
        == 2
    )
    assert not out.exists()


@pytest.mark.parametrize(
    "data",
    [
        '{"x":0,"x":1}',
        '{"api_key":"private"}',
        "[]",
        '{"kind":"jiang-theatre-timing-plan"}',
        '{"rules_version":NaN}',
    ],
)
def test_untrusted_files_do_not_create_reports(tmp_path: Path, data: str) -> None:
    src = tmp_path / "bad.json"
    out = tmp_path / "report.md"
    src.write_text(data, encoding="utf-8")
    assert main(["timing", "report", str(src), "-o", str(out)]) == 2
    assert main(["timing", "plan", "--beats", str(src), "-o", str(out)]) == 2
    assert not out.exists()
