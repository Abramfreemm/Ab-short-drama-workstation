"""Exercise all eight grade commands through the public CLI and persisted data."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jiang_theatre import (
    EngineOptions,
    GradeOptions,
    GradePlan,
    ReviewSheet,
    build_asset_pack,
    build_lighting_plan,
    grade_group_payload,
    grade_markdown,
    grade_svg,
    grade_trace,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.storage import ProjectStore


def run(*args: object) -> int:
    return main(["grade", *map(str, args)])


def test_first_party_example_roundtrip(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = fixtures_dir / "grading.md"
    original = src.read_bytes()
    base, opt, pinned, report, chart, group, delta, fail = (
        tmp_path / name
        for name in [
            "a.json",
            "opt.json",
            "new.json",
            "report.md",
            "chart.svg",
            "g.json",
            "diff.md",
            "none.json",
        ]
    )
    assert not run("plan", src, "--strict", "-o", base)
    assert not run("check", base, "--source", src, "--strict")
    assert not run(
        "tune",
        base,
        "--frame",
        5,
        "--pressure",
        98,
        "--accent",
        "request",
        "--reason",
        "把压迫峰放在说出真话时",
        "-o",
        opt,
    )
    assert not run("plan", src, "--options", opt, "--strict", "-o", pinned)
    assert not run("check", pinned, "--source", src, "--options", opt, "--strict")
    q = GradePlan.model_validate(read_json_object(pinned))
    assert q.frame(5).accent == "compression" and q.frame(5).manual
    assert not run("report", pinned, "-o", report) and report.read_text(
        encoding="utf-8"
    ) == grade_markdown(q)
    assert not run("chart", pinned, "--scene", 1, "-o", chart) and chart.read_text(
        encoding="utf-8"
    ) == grade_svg(q, 1)
    assert not run("export", pinned, "--group", 2, "--strict", "-o", group) and read_json_object(
        group
    ) == grade_group_payload(q, 2)
    assert not run("diff", base, pinned, "-o", delta) and "目标 1 片" in delta.read_text(
        encoding="utf-8"
    )
    capsys.readouterr()
    assert not run("trace", pinned, "--shot", 5)
    assert json.loads(capsys.readouterr().out) == grade_trace(q, 5)
    assert (
        run(
            "tune",
            pinned,
            "--frame",
            5,
            "--pressure",
            98,
            "--accent",
            "request",
            "--reason",
            "把压迫峰放在说出真话时",
            "-o",
            fail,
        )
        == 2
    )
    assert run("plan", src, "--options", opt, "--strength", 60, "-o", fail) == 2
    assert (
        run("check", base, "--options", opt) == 2
        and run("check", pinned, "--source", fixtures_dir / "illumination.md") == 2
    )
    assert run("plan", src, "-o", src) == 2 and src.read_bytes() == original
    prior = base.read_bytes()
    assert run("report", pinned, "-o", base) == 2 and base.read_bytes() == prior
    assert run("chart", pinned, "--scene", 1, "-o", fail) == 2
    assert run("export", pinned, "--group", 0, "-o", fail) == 2
    assert run("trace", pinned, "--shot", 333) == 2 and not fail.exists()


def test_parent_modes_and_unallowed_cross_context(tmp_path: Path, fixtures_dir: Path) -> None:
    doc = read_document(fixtures_dir / "grading.md")
    p = build_lighting_plan(doc.text, source_map=doc.mapping)
    files = [
        write_contract_atomic(tmp_path / f"p{k}.json", obj)
        for k, obj in enumerate((p, p.book, p.book.base))
    ]
    out = tmp_path / "g.json"
    assert not run("plan", "--parent", files[0], "--strict", "-o", out)
    for file in files:
        assert not run("check", out, "--parent", file, "--strict")
    stale = write_contract_atomic(
        tmp_path / "different.json", build_lighting_plan("内 大厅 夜\n甲：早。")
    )
    fail = tmp_path / "fail.json"
    assert run("check", out, "--parent", stale) == 2
    assert run("plan", "--parent", files[0], "--pack", files[1], "-o", fail) == 2
    assert run("plan", "--parent", files[0], "--id", 1, "-o", fail) == 2
    assert run("plan", "--parent", out, "-o", fail) == 2 and not fail.exists()


def test_pending_issues_and_explicit_removal(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "grading.md"
    base, opt, second, pin, both, undo, clean, fail = (
        tmp_path / (name + ".json")
        for name in ("base", "opt", "b", "pin", "both", "undo", "clean", "bad")
    )
    assert not run(
        "plan",
        src,
        "--strength",
        92,
        "--max-accents",
        1,
        "--gap-ms",
        1200,
        "--attack-ms",
        500,
        "--release-ms",
        2100,
        "--peak-threshold",
        55,
        "-o",
        base,
    )
    assert not run("tune", base, "--frame", 7, "--accent", "off", "--reason", "不强调", "-o", opt)
    assert not run("plan", src, "--options", opt, "--strict", "-o", second)
    assert not run(
        "tune", second, "--frame", 13, "--accent", "request", "--reason", "测试黑场", "-o", pin
    )
    sheet = GradeOptions.model_validate(read_json_object(pin))
    assert sheet.strength == 92 and sheet.gap_ms == 1200 and len(sheet.edits) == 2
    assert run("plan", src, "--options", pin, "--strict", "-o", fail) == 2 and not fail.exists()
    assert not run("plan", src, "--options", pin, "-o", both)
    assert not run("check", both) and run("check", both, "--strict") == 2
    assert run("export", both, "--group", 1, "--strict", "-o", fail) == 2 and not fail.exists()
    assert not run("tune", both, "--frame", 13, "--clear", "-o", undo)
    assert read_json_object(undo) == read_json_object(opt)
    assert (
        not run("plan", src, "--options", undo, "--strict", "-o", clean)
        and clean.read_bytes() == second.read_bytes()
    )
    for args in [
        ("--frame", 1, "--clear"),
        ("--frame", 2, "--reason", "空调整"),
        ("--frame", 7, "--clear", "--pressure", 40),
        ("--frame", 77, "--clear"),
        ("--frame", 1, "--intimacy", 20),
        ("--frame", 1, "--reason", "超限", "--intimacy", 120),
    ]:
        assert run("tune", both, *args, "-o", fail) == 2 and not fail.exists()


def test_library_and_pack_are_read_only(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "blocking.md"
    doc = read_document(src)
    review = ReviewSheet.model_validate(read_json_object(fixtures_dir / "blocking.review.json"))
    pack = build_asset_pack(doc.text, source_map=doc.mapping, review=review, strict=True)
    file = write_contract_atomic(tmp_path / "pack.json", pack)
    asset = file.read_bytes()
    library = ProjectStore(tmp_path / "library.json")
    v = library.create("本地", script=doc, options=EngineOptions(seed="one", segment_seconds=20))
    library.create("另外", script="甲：等我。")
    data = library.path.read_bytes()
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    assert not run("plan", "--library", library.path, "--id", v.id, "-o", a)
    assert (
        GradePlan.model_validate(
            read_json_object(a)
        ).lighting.book.base.blocking.camera.timing.beats.options.seed
        == "one"
    )
    assert not run("plan", src, "--pack", file, "--strict", "-o", b)
    assert GradePlan.model_validate(read_json_object(b)).lighting.book.base.blocking.pack == pack
    assert library.path.read_bytes() == data and file.read_bytes() == asset


@pytest.mark.parametrize(
    "text",
    [
        '{"kind":"x","kind":"y"}',
        '{"api_key":"redact-sentinel"}',
        '{"path":"redact-sentinel"}',
        '{"strength":Infinity}',
        "[]",
    ],
)
def test_unsafe_file_or_invalid_kind_does_not_leak(
    text: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "bad.json"
    src.write_text(text, encoding="utf-8")
    out = tmp_path / "refused.md"
    assert run("report", src, "-o", out) == 2 and not out.exists()
    assert "redact-sentinel" not in capsys.readouterr().err
