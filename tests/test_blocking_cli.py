"""3D CLI round-trip and the non-overwriting boundary for reports and SVG."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from defusedxml.ElementTree import fromstring

from jiang_theatre import (
    BlockingPlan,
    EngineOptions,
    blocking_markdown,
    blocking_svg,
    build_blocking_plan,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object
from jiang_theatre.storage import ProjectStore


def _run(*args: str | Path) -> int:
    return main(["blocking", *map(str, args)])


def _load(path: Path) -> BlockingPlan:
    return BlockingPlan.model_validate(read_json_object(path))


def test_read_only_roundtrip(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = fixtures_dir / "blocking.md"
    t, c, out, again, report, diagram = [
        tmp_path / n for n in ("t.json", "c.json", "b.json", "b2.json", "b.md", "b.svg")
    ]
    assert (
        main(
            [
                "timing",
                "plan",
                str(src),
                "--pace-mode",
                "standard",
                "--segment-seconds",
                "8",
                "-o",
                str(t),
            ]
        )
        == 0
    )
    assert main(["camera", "plan", "--timing", str(t), "-o", str(c)]) == 0
    before = {f: f.read_bytes() for f in (src, t, c)}
    assert not _run("plan", "--camera", c, "--source", src, "--strict", "-o", out)
    assert not _run("plan", "--timing", t, "--source", src, "--strict", "-o", again)
    assert out.read_bytes() == again.read_bytes()
    p = _load(out)
    assert p.total_ms == 36440
    assert not _run("check", out, "--camera", c, "--source", src, "--strict")
    assert _run("check", out, "--source", fixtures_dir / "camera.md") == 2
    assert _run("report", out, "-o", report) == 0 and report.read_text(
        encoding="utf-8"
    ) == blocking_markdown(p)
    assert _run("map", out, "--shot", "7", "--step", "2", "-o", diagram) == 0
    svg = diagram.read_text(encoding="utf-8")
    assert svg == blocking_svg(p, 7) and fromstring(svg).tag.endswith("svg")
    assert _run("map", out, "--shot", "7", "-o", diagram) == 2
    assert _run("report", out, "-o", report) == 2
    assert _run("map", out, "--shot", "7", "--step", "3", "-o", tmp_path / "bad.svg") == 2
    assert _run("map", out, "--shot", "7", "-o", tmp_path / "bad.htm") == 2
    assert not (tmp_path / "bad.svg").exists() and not (tmp_path / "bad.htm").exists()
    capsys.readouterr()
    assert not _run("trace", out, "--shot", "7")
    data = json.loads(capsys.readouterr().out)["steps"]
    assert [(v["source"]["source_line"], v["frame"]["props"][0]["holder"]) for v in data] == [
        (10, "程舟"),
        (11, "林晓"),
    ]
    assert _run("trace", out, "--shot", "-1") == 2
    for f, content in before.items():
        assert _run("plan", "--camera", c, "-o", f) == 2
        assert content == f.read_bytes()


def test_failed_strict_never_publishes_partial_output(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "blocking.md"
    layout = tmp_path / "layout.json"
    out = tmp_path / "out.json"
    layout.write_text('{"cameras":[{"shot_id":6,"start":{"x":161,"y":612}}]}', encoding="utf-8")
    args = ["plan", src, "--layout", layout, "-o", out]
    assert _run(*args, "--strict") == 2 and not out.exists()
    assert not _run(*args)
    assert not _run("check", out, "--layout", layout)
    assert _run("check", out, "--strict") == 2
    p = _load(out)
    assert p.error_count >= 2
    layout.write_text("{}", encoding="utf-8")
    assert _run("check", out, "--layout", layout) == 2
    other = tmp_path / "v2.json"
    assert not main(["camera", "plan", str(src), "--variant", "2", "-o", str(other)])
    assert _run("check", out, "--camera", other) == 2
    data = read_json_object(out)
    data["frames"][5]["issues"] = []
    out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert (
        _run("report", out, "-o", tmp_path / "tampered.md") == 2
        and not (tmp_path / "tampered.md").exists()
    )


@pytest.mark.parametrize(
    "invalid",
    [
        '{"password":"DO-NOT-ECHO"}',
        '{"clearance":1,"clearance":2}',
        '{"preferred_side":true}',
        '{"actors": [null]}',
        '{"surprise":3}',
        '{"clearance":NaN}',
    ],
)
def test_fail_closed_layout(
    tmp_path: Path, fixtures_dir: Path, invalid: str, capsys: pytest.CaptureFixture[str]
) -> None:
    layout = tmp_path / "layout.json"
    layout.write_text(invalid, encoding="utf-8")
    out = tmp_path / "bad.json"
    assert _run("plan", fixtures_dir / "blocking.md", "--layout", layout, "-o", out) == 2
    assert "DO-NOT-ECHO" not in capsys.readouterr().err and not out.exists()


def test_stored_options_and_current_project_are_preserved(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    doc = read_document(fixtures_dir / "blocking.md")
    store = ProjectStore(tmp_path / "library.json")
    first = store.create(
        "first", script=doc, options=EngineOptions(seed="north", segment_seconds=20)
    )
    store.create("last", script="甲：你好。")
    snapshot = store.path.read_bytes()
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    assert not _run("plan", "--library", store.path, "--id", first.id, "-o", a)
    assert _load(a) == build_blocking_plan(
        doc.text, source_map=doc.mapping, engine_options=first.options
    )
    assert not _run("plan", "--library", store.path, "-o", b)
    assert _load(b).frames[0].actors[0].name == "甲" and store.path.read_bytes() == snapshot
    assert (
        _run("plan", fixtures_dir / "camera.md", "--id", first.id, "-o", tmp_path / "illegal.json")
        == 2
    )
    assert (
        _run(
            "plan",
            fixtures_dir / "camera.md",
            "--source",
            fixtures_dir / "blocking.md",
            "-o",
            tmp_path / "illegal.json",
        )
        == 2
    )


def test_old_pack_version_and_action_only_people(tmp_path: Path, fixtures_dir: Path) -> None:
    src, review, edits = (
        str(fixtures_dir / n)
        for n in ["continuity.md", "continuity.review.json", "pack.edits.json"]
    )
    board, pack1, pack2, beats, camera, out = (
        str(tmp_path / n)
        for n in ["old.json", "v1.json", "v2.json", "beats.json", "camera.json", "out.json"]
    )
    assert not main(["build", src, "-o", board])
    assert not main(["pack", "build", src, "--review", review, "--strict", "-o", pack1])
    assert not main(
        ["pack", "build", src, "--previous", pack1, "--edits", edits, "--strict", "-o", pack2]
    )
    assert not main(
        ["beats", "plan", src, "--reconcile", board, "--pack", pack2, "--strict", "-o", beats]
    )
    assert not main(["camera", "plan", "--beats", beats, "-o", camera])
    original = {n: Path(n).read_bytes() for n in [src, board, pack1, pack2, beats, camera]}
    assert (
        _run("plan", "--camera", camera, "--pack", pack1, "-o", out) == 2 and not Path(out).exists()
    )
    assert not _run(
        "plan", "--camera", camera, "--source", src, "--pack", pack2, "--strict", "-o", out
    )
    p = _load(Path(out))
    assert not _run("check", out, "--camera", camera, "--pack", pack2, "--source", src, "--strict")
    assert _run("check", out, "--pack", pack1) == 2
    frames = {f.source_line: f for f in p.frames}
    assert frames[4].actors[0].name == "林晚" and not frames[4].props
    assert frames[5].props[0].holder == "林晚" and frames[5].props[0].card_id == "prop.p5.1.v1"
    assert frames[11].props[0].holder == "周衍" and frames[11].actors[0].name == "林晚"
    assert frames[11].actors[0].card_id == frames[16].actors[0].card_id == "character.c1.1"
    assert frames[12].props == frames[11].props and len(frames[12].props) == 1
    assert not frames[16].props and frames[17].props[0].condition == "damaged"
    assert frames[17].props[0].card_id == "prop.p5.1.v2"
    assert all(Path(k).read_bytes() == value for k, value in original.items())


def test_anonymous_and_shifted_timed_text(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "imports/station.srt"
    out = tmp_path / "sub.json"
    shift = tmp_path / "shift.srt"
    shift.write_text(src.read_text(encoding="utf-8").replace("01,200", "01,300"), encoding="utf-8")
    assert not _run("plan", src, "-o", out)
    p = _load(out)
    assert p.camera.trace_shot(1)[0].origin.start_ms == 1200
    assert _run("check", out, "--source", shift) == 2
    assert not _run("check", out, "--source", src)
