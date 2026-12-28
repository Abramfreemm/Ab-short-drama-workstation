"""Exercise all public acting commands using only local, synthetic fixtures."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jiang_theatre import (
    ActingOptions,
    ActingPlan,
    EngineOptions,
    ReviewSheet,
    acting_group_payload,
    acting_markdown,
    acting_trace,
    build_asset_pack,
    build_grade_plan,
    build_lighting_plan,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.storage import ProjectStore


def run(*args: object) -> int:
    return main(["acting", *map(str, args)])


def test_cli_round_trip_and_clear(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = fixtures_dir / "acting.md"
    original = src.read_bytes()
    p, manual, changes, report, diff, group, off, cleared, reset, bad = (
        tmp_path / name
        for name in (
            "a.json",
            "b.json",
            "pin.json",
            "acting.md",
            "diff.md",
            "group.json",
            "disable.json",
            "reset.json",
            "c.json",
            "rejected.json",
        )
    )
    assert not run("plan", src, "--strict", "-o", p)
    assert not run("check", p, "--source", src, "--strict")
    snapshot = p.read_bytes()
    args = [
        "--frame",
        "7",
        "--actor",
        "林晓",
        "--tone",
        "shock",
        "--intensity",
        "46",
        "--reason",
        "听到旧信时短暂停顿",
    ]
    assert not run("tune", p, *args, "-o", changes)
    assert not run("plan", src, "--options", changes, "--strict", "-o", manual)
    assert not run("check", manual, "--options", changes, "--source", src, "--strict")
    assert (
        run("check", p, "--options", changes) == 2
        and run("check", p, "--source", fixtures_dir / "camera.md") == 2
    )
    new = ActingPlan.model_validate(read_json_object(manual))
    mark = new.frame(7).actors[0]
    assert (
        mark.tone == "shock"
        and mark.intensity == 46
        and len(mark.suggestions) == 2
        and mark.role == "listener"
    )
    assert not run("report", manual, "-o", report) and report.read_text(
        encoding="utf-8"
    ) == acting_markdown(new)
    assert not run("diff", p, manual, "-o", diff) and "1 片变化" in diff.read_text(encoding="utf-8")
    assert not run("export", manual, "--group", 2, "--strict", "-o", group) and read_json_object(
        group
    ) == acting_group_payload(new, 2)
    capsys.readouterr()
    assert not run("trace", manual, "--shot", 7)
    assert json.loads(capsys.readouterr().out) == acting_trace(new, 7)
    assert run("tune", manual, *args, "-o", bad) == 2
    assert not run("tune", manual, "--frame", 7, "--actor", "林晓", "--clear", "-o", cleared)
    assert not run("plan", src, "--options", cleared, "--strict", "-o", reset)
    assert (
        ActingPlan.model_validate(read_json_object(reset)).track
        == ActingPlan.model_validate_json(snapshot).track
    )
    assert not run("plan", src, "--disable", "--strict", "-o", off)
    assert all(
        not a.suggestions
        for f in ActingPlan.model_validate(read_json_object(off)).frames
        for a in f.actors
    )
    assert run("report", p, "-o", p) == 2 and p.read_bytes() == snapshot
    assert run("plan", src, "-o", src) == 2 and src.read_bytes() == original
    assert (
        run("trace", p, "--shot", 0) == 2
        and run("export", manual, "--group", 99, "-o", bad) == 2
        and not bad.exists()
    )


def test_conflict_guard_and_partial_tune(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "acting.md"
    base, opt, second, pin, broken, never = (
        tmp_path / (n + ".json") for n in ("base", "opt", "second", "pin", "broken", "never")
    )
    assert not run("plan", src, "-o", base)
    assert not run(
        "tune",
        base,
        "--frame",
        6,
        "--actor",
        "程舟",
        "--suppress",
        "breath",
        "--reason",
        "保留眼神",
        "-o",
        opt,
    )
    assert not run("plan", src, "--options", opt, "--strict", "-o", second)
    assert not run(
        "tune",
        second,
        "--frame",
        16,
        "--actor",
        "林晓",
        "--intensity",
        100,
        "--reason",
        "反例",
        "-o",
        pin,
    )
    assert len(ActingOptions.model_validate(read_json_object(pin)).edits) == 2
    assert run("plan", src, "--options", pin, "--strict", "-o", never) == 2
    assert not run("plan", src, "--options", pin, "-o", broken)
    assert (
        not run("check", broken)
        and run("check", broken, "--strict") == 2
        and run("export", broken, "--group", 2, "--strict", "-o", never) == 2
    )
    bad = ActingPlan.model_validate(read_json_object(broken))
    assert [i.frame_id for i in bad.track.issues] == [16]
    assert [s.channel for s in bad.frame(6).actors[0].suggestions] == ["eyes"]
    for params in [
        ("--clear",),
        ("--intensity", 67),
        ("--clear", "--tone", "shock"),
        ("--disable", "--tone", "anger", "--reason", "冲突"),
        ("--reason", "没有参数"),
        ("--intensity", 101, "--reason", "超限"),
    ]:
        assert run("tune", base, "--frame", 6, "--actor", "程舟", *params, "-o", never) == 2
    assert (
        run(
            "tune",
            base,
            "--frame",
            7,
            "--actor",
            "程舟",
            "--disable",
            "--reason",
            "未出镜",
            "-o",
            never,
        )
        == 2
    )
    assert not never.exists()


def test_upstream_adapters_and_stale_context(tmp_path: Path, fixtures_dir: Path) -> None:
    doc = read_document(fixtures_dir / "acting.md")
    lighting = build_lighting_plan(doc.text, source_map=doc.mapping)
    grade = build_grade_plan(lighting)
    files = [
        write_contract_atomic(tmp_path / f"p{i}.json", item)
        for i, item in enumerate((grade, lighting, lighting.book, lighting.book.base))
    ]
    base, opts, fail = (tmp_path / n for n in ("base.json", "opts.json", "bad.json"))
    assert not run("plan", "--parent", files[0], "--strict", "-o", base)
    for f in files:
        assert not run("check", base, "--parent", f, "--strict")
    stale = write_contract_atomic(tmp_path / "stale.json", build_grade_plan("内 客厅 夜\n甲：早。"))
    assert not run(
        "tune", base, "--frame", 7, "--actor", "林晓", "--disable", "--reason", "留白", "-o", opts
    )
    assert (
        run("plan", "--parent", stale, "--options", opts, "-o", fail) == 2
        and run("check", base, "--parent", stale) == 2
    )
    assert run("plan", "--parent", base, "-o", fail) == 2
    assert run("plan", "--parent", files[0], "--id", "1", "-o", fail) == 2 and not fail.exists()


def test_library_and_approved_pack(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "blocking.md"
    doc = read_document(src)
    review = ReviewSheet.model_validate(read_json_object(fixtures_dir / "blocking.review.json"))
    pack = build_asset_pack(doc.text, source_map=doc.mapping, review=review, strict=True)
    file = write_contract_atomic(tmp_path / "pack.json", pack)
    snapshot = file.read_bytes()
    store = ProjectStore(tmp_path / "library.json")
    project = store.create(
        "试镜", script=doc, options=EngineOptions(seed="stored", segment_seconds=20)
    )
    store.create("别的", script="甲：早。")
    data = store.path.read_bytes()
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    assert not run("plan", "--library", store.path, "--id", project.id, "-o", first)
    assert (
        ActingPlan.model_validate(
            read_json_object(first)
        ).grade.lighting.book.base.blocking.camera.timing.beats.options.seed
        == "stored"
    )
    assert not run("plan", src, "--pack", file, "--strict", "-o", second)
    assert (
        ActingPlan.model_validate(read_json_object(second)).grade.lighting.book.base.blocking.pack
        == pack
    )
    assert data == store.path.read_bytes() and snapshot == file.read_bytes()


@pytest.mark.parametrize(
    "source",
    [
        '{"kind":"x","kind":"y"}',
        '{"api_key":"redact-sentinel"}',
        '{"unknown":"redact-sentinel"}',
        '{"level":Infinity}',
        "[]",
    ],
)
def test_no_silent_fallback_or_untrusted_echo(
    tmp_path: Path, source: str, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "bad.json"
    out = tmp_path / "bad.md"
    path.write_text(source, encoding="utf-8")
    assert run("report", path, "-o", out) == 2 and not out.exists()
    assert "redact-sentinel" not in capsys.readouterr().err
