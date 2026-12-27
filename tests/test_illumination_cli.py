"""Read-only source adapters and standalone lighting artifacts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from defusedxml.ElementTree import fromstring

from jiang_theatre import (
    DirectorSheet,
    EngineOptions,
    LightingPlan,
    LightOptions,
    ReviewSheet,
    ShotEdit,
    apply_revision,
    build_asset_pack,
    build_production_plan,
    lighting_group_payload,
    lighting_markdown,
    lighting_svg,
    lighting_trace,
    start_direction,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.storage import ProjectStore


def run(*args: object) -> int:
    return main(["lighting", *map(str, args)])


def test_script_to_handoff_and_comparison(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = fixtures_dir / "illumination.md"
    original = src.read_bytes()
    a, b, c, opts, opts2, proof, report, svg, export, bad = [
        tmp_path / x
        for x in [
            "a.json",
            "b.json",
            "c.json",
            "opts.json",
            "opts2.json",
            "diff.md",
            "plan.md",
            "lights.svg",
            "group.json",
            "bad.json",
        ]
    ]
    assert not run("plan", src, "--strict", "-o", a)
    assert not run("check", a, "--source", src, "--strict")
    assert not run(
        "tune",
        a,
        "--scene",
        1,
        "--key",
        "lamp",
        "--point",
        140,
        460,
        "--kelvin",
        3200,
        "--elevation",
        30,
        "--reason",
        "窗旁的暖灯",
        "-o",
        opts,
    )
    assert not run("plan", src, "--options", opts, "--strict", "-o", b)
    assert not run("check", b, "--options", opts, "--source", src, "--strict")
    assert run("check", a, "--options", opts) == 2
    assert run("check", b, "--source", fixtures_dir / "camera.md") == 2
    assert not run(
        "tune",
        b,
        "--scene",
        2,
        "--key",
        "sky",
        "--azimuth",
        42,
        "--ratio-tenths",
        22,
        "--dark-percent",
        29,
        "--softness",
        83,
        "--reason",
        "日出方向",
        "-o",
        opts2,
    )
    assert len(LightOptions.model_validate(read_json_object(opts2)).scenes) == 2
    assert not run("plan", src, "--options", opts2, "-o", c)
    assert not run("diff", a, b, "-o", proof) and "点位 (140,460)" in proof.read_text(
        encoding="utf-8"
    )
    p = LightingPlan.model_validate(read_json_object(b))
    assert not run("report", b, "-o", report) and report.read_text(
        encoding="utf-8"
    ) == lighting_markdown(p)
    assert not run("map", b, "--frame", 4, "--at", "opening", "-o", svg)
    assert svg.read_text(encoding="utf-8") == lighting_svg(p, 4, at="opening") and fromstring(
        svg.read_bytes()
    ).tag.endswith("svg")
    assert not run("export", b, "--group", 2, "--strict", "-o", export)
    assert read_json_object(export) == lighting_group_payload(
        p, 2
    ) and "关掉台灯" not in export.read_text(encoding="utf-8")
    capsys.readouterr()
    assert not run("trace", b, "--shot", 10)
    trace = json.loads(capsys.readouterr().out)
    assert trace == lighting_trace(p, 10) and len(trace["frames"]) == 2
    assert run("trace", b, "--shot", 0) == 2 and run("export", b, "--group", 3, "-o", bad) == 2
    assert run("map", b, "--frame", 1, "-o", bad) == 2
    assert run("tune", a, "--scene", 88, "--key", "lamp", "--reason", "核对", "-o", bad) == 2
    assert (
        run(
            "tune",
            a,
            "--scene",
            1,
            "--key",
            "lamp",
            "--elevation",
            35,
            "--reason",
            "核对",
            "-o",
            bad,
        )
        == 2
    )
    same = src.read_bytes()
    assert run("plan", src, "-o", src) == 2 and src.read_bytes() == same == original
    snapshot = b.read_bytes()
    assert run("report", b, "-o", b) == 2 and b.read_bytes() == snapshot
    assert not bad.exists()


def test_effective_book_and_stale_options(tmp_path: Path) -> None:
    base = build_production_plan("内 客厅 夜\n甲：我还在等车。\n乙：已经过站了。", strict=True)
    b = start_direction(base)
    c = base.blocking.camera.shots[0]
    q = base.blocking.camera.timing.shots[0].pieces[0]
    assert c.duration_ms > q.estimate.minimum_ms
    d = apply_revision(
        b,
        DirectorSheet(
            expected_revision=1,
            expected_head=b.head,
            reason="缩短首镜",
            shots=(ShotEdit(shot_id=1, duration_ms=c.duration_ms - 1),),
        ),
    )
    parent = write_contract_atomic(tmp_path / "p.json", base)
    current = write_contract_atomic(tmp_path / "d.json", d)
    a, bpath, config, error = [tmp_path / (n + ".json") for n in ("a", "b", "tune", "none")]
    assert not run("plan", "--parent", parent, "-o", a)
    assert not run("plan", "--parent", current, "--strict", "-o", bpath)
    assert not run("check", bpath, "--parent", current)
    assert run("check", bpath, "--parent", parent) == 2
    assert run("plan", "--parent", current, "--pack", parent, "-o", error) == 2
    assert run("plan", "--parent", current, "--id", "1", "-o", error) == 2
    assert not run("tune", a, "--scene", 1, "--reason", "测试", "--softness", 20, "-o", config)
    assert (
        run("plan", "--parent", current, "--options", config, "-o", error) == 2
        and not error.exists()
    )
    assert LightingPlan.model_validate(read_json_object(bpath)).total_ms == d.current.total_ms


def test_production_gate_and_bad_source_are_not_silently_ignored(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    raw = fixtures_dir / "rain_night.txt"
    other = fixtures_dir / "illumination.md"
    a, b, fail = [tmp_path / (n + ".json") for n in ("rain", "night", "refuse")]
    assert not run("plan", raw, "-o", a)
    assert (
        run("check", a, "--strict") == 2
        and run("export", a, "--group", 1, "--strict", "-o", fail) == 2
    )
    assert not run("plan", other, "-o", b) and run("diff", a, b, "-o", fail) == 2
    assert run("plan", other, "--id", 1, "-o", fail) == 2
    cfg = tmp_path / "override.json"
    assert not run(
        "tune",
        b,
        "--scene",
        1,
        "--key",
        "lamp",
        "--azimuth",
        0,
        "--kelvin",
        6800,
        "--reason",
        "测试冲突",
        "-o",
        cfg,
    )
    assert run("plan", other, "--options", cfg, "--strict", "-o", fail) == 2
    broken = tmp_path / "blocked.json"
    assert not run("plan", other, "--options", cfg, "-o", broken)
    assert run("check", broken, "--strict") == 2 and run("check", broken) == 0
    assert not fail.exists()


def test_project_reader_and_versioned_pack(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "blocking.md"
    doc = read_document(src)
    review = ReviewSheet.model_validate(read_json_object(fixtures_dir / "blocking.review.json"))
    pack = build_asset_pack(doc.text, source_map=doc.mapping, review=review, strict=True)
    path = write_contract_atomic(tmp_path / "pack.json", pack)
    out = tmp_path / "light.json"
    assert not run("plan", src, "--pack", path, "--strict", "-o", out)
    p = LightingPlan.model_validate(read_json_object(out))
    assert p.book.base.blocking.pack == pack
    store = ProjectStore(tmp_path / "library.json")
    project = store.create(
        "现场", script=doc, options=EngineOptions(seed="stored", segment_seconds=20)
    )
    store.create("其他", script="甲：我在。")
    snapshot = store.path.read_bytes()
    second = tmp_path / "library-plan.json"
    assert not run("plan", "--library", store.path, "--id", project.id, "-o", second)
    plan = LightingPlan.model_validate(read_json_object(second))
    assert plan.book.base.blocking.camera.timing.beats.options.seed == "stored"
    assert store.path.read_bytes() == snapshot and plan.book.current.blocked_groups


@pytest.mark.parametrize(
    "invalid",
    [
        '{"schema_version":"1.0","schema_version":"X"}',
        '{"api_key":"PRIVATE-FIXTURE"}',
        '{"kelvin":Infinity}',
        '{"bogus":"PRIVATE-FIXTURE"}',
    ],
)
def test_refuse_unsafe_input_and_redact(
    invalid: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "draft.json"
    path.write_text(invalid, encoding="utf-8")
    out = tmp_path / "output.json"
    assert run("report", path, "-o", out) == 2 and not out.exists()
    assert "PRIVATE-FIXTURE" not in capsys.readouterr().err
