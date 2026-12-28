"""Black-box validation of the offline voice direction entry points."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jiang_theatre import (
    EngineOptions,
    SoundOptions,
    SoundPlan,
    build_acting_plan,
    build_asset_pack,
    build_lighting_plan,
    sound_group_payload,
    sound_markdown,
    sound_trace,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.storage import ProjectStore


def run(*args: object) -> int:
    return main(["sound", *map(str, args)])


def test_fresh_voice_scope_and_release_handoff(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = fixtures_dir / "sound.md"
    old = src.read_bytes()
    a, b, pin, reset, restored, report, diff, group, off, bad = (
        tmp_path / n
        for n in (
            "a.json",
            "b.json",
            "pin.json",
            "reset.json",
            "c.json",
            "report.md",
            "diff.md",
            "group.json",
            "off.json",
            "never.json",
        )
    )
    assert not run("plan", src, "--strict", "-o", a)
    snap = a.read_bytes()
    req = ["--frame", 2, "--stress", 5, 10, "--extra-ms", 180, "--reason", "停在转折前"]
    assert not run("tune", a, *req, "-o", pin)
    assert not run("apply", a, "--options", pin, "--strict", "-o", b)
    p = SoundPlan.model_validate(read_json_object(b))
    f = p.frame(2)
    assert (
        f.manual and f.delivery and f.delivery.stress and f.delivery.stress.excerpt == "最后一班车"
    )
    assert p.frame(2).window.pauses[0].ms == 310 and p.frame(2).window.extra_ms == 180
    assert not run("check", b, "--source", src, "--options", pin, "--strict")
    assert (
        run("check", a, "--options", pin) == 2
        and run("check", a, "--source", fixtures_dir / "acting.md") == 2
    )
    assert not run("report", b, "-o", report) and report.read_text(
        encoding="utf-8"
    ) == sound_markdown(p)
    assert not run("diff", a, b, "-o", diff) and "1 片变化" in diff.read_text(encoding="utf-8")
    assert not run("export", b, "--group", 1, "--strict", "-o", group) and read_json_object(
        group
    ) == sound_group_payload(p, 1)
    capsys.readouterr()
    assert not run("trace", b, "--shot", 2)
    assert json.loads(capsys.readouterr().out) == sound_trace(p, 2)
    assert run("tune", b, *req, "-o", bad) == 2
    assert not run("tune", b, "--frame", 2, "--clear", "-o", reset)
    assert not run("plan", src, "--options", reset, "--strict", "-o", restored)
    assert (
        SoundPlan.model_validate(read_json_object(restored)).track
        == SoundPlan.model_validate_json(snap).track
    )
    assert not run("plan", src, "--disable", "-o", off) and not any(
        f.delivery for f in SoundPlan.model_validate(read_json_object(off)).frames
    )
    assert (
        run("report", b, "-o", a) == 2
        and a.read_bytes() == snap
        and run("apply", b, "--options", pin, "-o", src) == 2
        and src.read_bytes() == old
    )
    assert (
        run("trace", a, "--shot", 0) == 2
        and run("export", a, "--group", 99, "-o", bad) == 2
        and not bad.exists()
    )


def test_conflicting_edits_never_partially_commit(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "sound.md"
    a, edit, b, pin, c, fail = (tmp_path / f"{i}.json" for i in range(6))
    assert not run("plan", src, "-o", a)
    assert not run("tune", a, "--line", 10, "--disable", "--reason", "整句留白", "-o", edit)
    assert not run("apply", a, "--options", edit, "--strict", "-o", b)
    assert run("tune", b, "--frame", 8, "--no-stress", "--reason", "重叠", "-o", fail) == 2
    assert not run(
        "tune",
        b,
        "--frame",
        3,
        "--extra-ms",
        400,
        "--no-stress",
        "--reason",
        "超出片内余量",
        "-o",
        pin,
    )
    assert len(SoundOptions.model_validate(read_json_object(pin)).edits) == 2
    assert not run("apply", b, "--options", pin, "-o", c)
    assert run("apply", b, "--options", pin, "--strict", "-o", fail) == 2
    assert (
        run("check", c, "--strict") == 2
        and run("export", c, "--group", 2, "--strict", "-o", fail) == 2
    )
    assert SoundPlan.model_validate(read_json_object(c)).track.issues[0].code == "budget"
    for flags in [
        ("--clear",),
        ("--clear", "--reason", "不对"),
        ("--tone", "warm"),
        ("--stress", 0, 1, "--reason", "跨片"),
        ("--extra-ms", 0, "--reason", "无效"),
        ("--disable", "--tone", "quiet", "--reason", "冲突"),
    ]:
        assert run("tune", a, "--frame", 8, *flags, "-o", fail) == 2
    assert not fail.exists()


def test_adapter_preserves_old_digests_and_recovers_markers(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    src = fixtures_dir / "sound.md"
    doc = read_document(src)
    p = build_acting_plan(build_lighting_plan(doc.text, source_map=doc.mapping))
    g = p.grade
    b = g.lighting.book
    paths = [
        write_contract_atomic(tmp_path / f"parent{i}.json", model)
        for i, model in enumerate((p, g, g.lighting, b, b.base))
    ]
    a, probe, edit, bad = (tmp_path / n for n in ("sound", "no-source", "opt", "bad"))
    assert not run("plan", "--parent", paths[0], "--source", src, "--strict", "-o", a)
    for path in paths:
        assert not run("check", a, "--parent", path, "--strict")
    assert not run("plan", "--parent", paths[0], "-o", probe)
    assert SoundPlan.model_validate(read_json_object(probe)).frame(5).route == "offscreen"
    assert not run("tune", a, "--frame", 6, "--tone", "firm", "--reason", "直接说完", "-o", edit)
    assert run("apply", probe, "--options", edit, "-o", bad) == 2
    assert run("plan", "--parent", a, "-o", bad) == 2
    assert run("plan", "--parent", paths[0], "--id", "other", "-o", bad) == 2
    assert (
        run(
            "plan",
            "--parent",
            paths[0],
            "--source",
            fixtures_dir / "imports/station.srt",
            "-o",
            bad,
        )
        == 2
    )
    assert run("plan", src, "--source", src, "-o", bad) == 2 and not bad.exists()


def test_script_library_pack_and_unattributed(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "sound.md"
    doc = read_document(src)
    pack = build_asset_pack(doc.text, source_map=doc.mapping, strict=True)
    file = write_contract_atomic(tmp_path / "pack.json", pack)
    store = ProjectStore(tmp_path / "lib.json")
    proj = store.create("声音", script=doc, options=EngineOptions(seed="hear"))
    store.create("另一个", script="甲：你好。")
    old = store.path.read_bytes()
    assert not run("plan", "--library", store.path, "--id", proj.id, "-o", tmp_path / "voice.json")
    assert (
        SoundPlan.model_validate(
            read_json_object(tmp_path / "voice.json")
        ).acting.grade.lighting.book.base.blocking.camera.timing.beats.options.seed
        == "hear"
    )
    assert not run("plan", src, "--pack", file, "--strict", "-o", tmp_path / "pack-plan.json")
    assert (
        store.path.read_bytes() == old
        and SoundPlan.model_validate(
            read_json_object(tmp_path / "pack-plan.json")
        ).acting.grade.lighting.book.base.blocking.pack
        == pack
    )


@pytest.mark.parametrize(
    "source",
    [
        '{"kind":"x","kind":"y"}',
        '{"api_key":"local-sentinel"}',
        '{"unknown":"local-sentinel"}',
        '{"level":Infinity}',
        "[]",
    ],
)
def test_bad_input_has_no_output_or_evidence_leak(
    tmp_path: Path, source: str, capsys: pytest.CaptureFixture[str]
) -> None:
    p = tmp_path / "bad.json"
    target = tmp_path / "notes.md"
    p.write_text(source, encoding="utf-8")
    assert run("report", p, "-o", target) == 2 and not target.exists()
    result = capsys.readouterr()
    assert "local-sentinel" not in result.err + result.out
