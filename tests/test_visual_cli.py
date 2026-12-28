"""Exercise standalone profiles, parent adapters and append-only visual plans offline."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jiang_theatre import (
    EngineOptions,
    StyleOptions,
    StylePlan,
    StyleProfile,
    build_asset_pack,
    build_sound_plan,
    style_group_payload,
    style_markdown,
    style_palette_svg,
    style_preset,
    style_trace,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.storage import ProjectStore


def run(*args: object) -> int:
    return main(["style", *map(str, args)])


def read(p: Path) -> StylePlan:
    return StylePlan.model_validate(read_json_object(p))


def test_profile_catalog_and_custom_palette(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert not run("catalog")
    catalog = json.loads(capsys.readouterr().out)
    assert len(catalog) == 9 and catalog["cg"]["medium"] == "cg"
    card, all_svg, p, svg, fail = (
        tmp_path / n for n in ("custom.json", "all.svg", "plan.json", "one.svg", "bad.json")
    )
    assert (
        not run("palette", "-o", all_svg)
        and all_svg.read_text(encoding="utf-8") == style_palette_svg()
    )
    assert not run(
        "profile",
        "--preset",
        "retro",
        "--name",
        "旧城 98",
        "--palette",
        "#24302A",
        "#E8D8BB",
        "#AC4229",
        "--contrast",
        "soft",
        "--depth",
        "selective",
        "-o",
        card,
    )
    profile = StyleProfile.model_validate(read_json_object(card))
    assert (
        profile.name == "旧城 98" and profile.texture == "grain" and profile.palette[0] == "#24302A"
    )
    assert not run("plan", fixtures_dir / "visual.md", "--profile", card, "--strict", "-o", p)
    assert not run("palette", p, "-o", svg) and svg.read_text(
        encoding="utf-8"
    ) == style_palette_svg((profile,))
    for args in [
        ("--name", "<script>"),
        ("--texture", "pbr"),
        ("--medium", "cg"),
        ("--treatment", "monochrome"),
        ("--palette", "#123456", "#123456", "#ABCDEF"),
    ]:
        assert run("profile", "--preset", "retro", *args, "-o", fail) == 2
    assert not fail.exists()


def test_complete_versioned_workflow(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = fixtures_dir / "visual.md"
    raw = src.read_bytes()
    parent = write_contract_atomic(
        tmp_path / "parent.json", build_sound_plan(read_document(src).text)
    )
    a, b, c, d, settings, other, restored, report, diff, group, fail = (
        tmp_path / n
        for n in (
            "a.json",
            "b.json",
            "c.json",
            "d.json",
            "settings.json",
            "other.json",
            "restored.json",
            "sheet.md",
            "diff.md",
            "group.json",
            "bad.json",
        )
    )
    assert not run(
        "plan", "--parent", parent, "--source", src, "--preset", "noir", "--strict", "-o", a
    )
    snap = a.read_bytes()
    assert not run(
        "tune", a, "--scene", 1, "--preset", "retro", "--reason", "夜景", "--strict", "-o", b
    )
    req = ["--shot", 4, "--preset", "cel", "--reason", "只调钥匙镜"]
    assert not run("tune", b, *req, "--strict", "-o", c)
    assert not run("tune", c, "--shot", 4, "--clear", "--reason", "改回场次", "-o", d)
    assert read(d).track == read(b).track
    assert not run("settings", c, "-o", settings)
    p = read(c)
    assert StyleOptions.model_validate(read_json_object(settings)) == p.options
    assert (
        p.revision == 3
        and p.frame(3).basis == "scene"
        and p.frame(5).basis == "shot"
        and p.frame(11).basis == "global"
    )
    assert (
        not run(
            "apply", a, "--options", settings, "--reason", "使用完整表", "--strict", "-o", other
        )
        and read(other).track == p.track
    )
    assert not run(
        "check", c, "--options", settings, "--source", src, "--parent", parent, "--strict"
    )
    assert not run("restore", c, "--version", 1, "--reason", "恢复全剧", "--strict", "-o", restored)
    recovered = read(restored)
    assert (
        recovered.revision == 4
        and recovered.track == read(a).track
        and recovered.context_digest != read(a).context_digest
    )
    assert not run("report", c, "-o", report) and report.read_text(
        encoding="utf-8"
    ) == style_markdown(p)
    assert not run("diff", b, c, "-o", diff) and "2 片变化" in diff.read_text(encoding="utf-8")
    assert not run("export", c, "--group", 2, "--strict", "-o", group) and read_json_object(
        group
    ) == style_group_payload(p, 2)
    capsys.readouterr()
    assert not run("trace", c, "--shot", 4)
    assert json.loads(capsys.readouterr().out) == style_trace(p, 4)
    assert (
        run("check", a, "--options", settings) == 2
        and run("check", c, "--source", fixtures_dir / "grading.md") == 2
    )
    assert (
        run("tune", c, *req, "-o", fail) == 2
        and run("restore", b, "--version", 2, "--reason", "拒绝", "-o", fail) == 2
    )
    assert run("tune", a, "--scene", 1, "--clear", "--reason", "没有记录", "-o", fail) == 2
    assert run("tune", c, "--global", "--disable", "--reason", "不能隐藏局部", "-o", fail) == 2
    assert run("trace", a, "--shot", 0) == 2 and run("export", c, "--group", 99, "-o", fail) == 2
    assert run("plan", src, "-o", src) == 2 and src.read_bytes() == raw
    assert run("tune", a, *req, "-o", a) == 2 and a.read_bytes() == snap and not fail.exists()


def test_disabled_and_rejected_requests_do_not_replace_plans(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    src = fixtures_dir / "visual.md"
    a, b, c, d, never, off, on = (tmp_path / f"{i}.json" for i in range(7))
    assert not run("plan", src, "--strict", "-o", a)
    args = ["tune", a, "--shot", 7, "--preset", "cg", "--reason", "黑场保护"]
    assert run(*args, "--strict", "-o", never) == 2 and not run(*args, "-o", b)
    assert not run("check", b) and run("check", b, "--strict") == 2
    assert (
        run("export", b, "--group", 1, "--strict", "-o", never) == 2
        and read(a).track.frames == read(b).track.frames
    )
    assert not run("tune", a, "--global", "--preset", "ink", "--reason", "水墨", "-o", c)
    assert (
        not run("tune", c, "--global", "--clear", "--reason", "恢复资产", "-o", d)
        and read(d).track == read(a).track
    )
    assert run("tune", a, "--global", "--clear", "--reason", "没有全剧设置", "-o", never) == 2
    assert not run("plan", src, "--disable", "-o", off) and not read(off).track.profiles
    assert run("palette", off, "-o", never) == 2
    assert not run(
        "tune", off, "--global", "--preset", "cg", "--reason", "重新开启", "-o", on
    ) and read(on).track.profiles == (style_preset("cg"),)
    assert not never.exists()


def test_cross_version_inputs_and_stale_edits(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "sound.md"
    s = build_sound_plan(read_document(src).text)
    a = s.acting
    g = a.grade
    b = g.lighting.book
    inputs = [
        write_contract_atomic(tmp_path / f"parent-{i}.json", p)
        for i, p in enumerate((s, a, g, g.lighting, b, b.base))
    ]
    for i, path in enumerate(inputs):
        dst = tmp_path / f"v{i}.json"
        assert not run("plan", "--parent", path, "--source", src, "--strict", "-o", dst)
        assert read(dst).sound == s and read(dst).sound.frame(5).route == "os"
    bad = tmp_path / "fail.json"
    assert run("plan", "--parent", inputs[0], "--id", "x", "-o", bad) == 2
    assert run("plan", "--parent", inputs[1], "--pack", inputs[0], "-o", bad) == 2
    assert (
        run("plan", "--parent", inputs[0], "--source", fixtures_dir / "acting.md", "-o", bad) == 2
    )
    assert (
        run("plan", src, "--source", src, "-o", bad) == 2
        and run("plan", "--parent", tmp_path / "v0.json", "-o", bad) == 2
    )
    edit = tmp_path / "edit.json"
    settings = tmp_path / "settings.json"
    assert not run(
        "tune", tmp_path / "v0.json", "--scene", 1, "--disable", "--reason", "例外", "-o", edit
    )
    assert not run("settings", edit, "-o", settings)
    assert (
        run("plan", fixtures_dir / "acting.md", "--options", settings, "-o", bad) == 2
        and not bad.exists()
    )


def test_existing_local_library_and_pack_are_read_only(tmp_path: Path, fixtures_dir: Path) -> None:
    src = fixtures_dir / "visual.md"
    d = read_document(src)
    opt = EngineOptions(style="cel_comic")
    store = ProjectStore(tmp_path / "library.json")
    proj = store.create("照相馆", script=d, options=opt)
    store.create("其他", script="甲：你好。")
    before = store.path.read_bytes()
    pack = write_contract_atomic(tmp_path / "pack.json", build_asset_pack(d.text, options=opt))
    snapshot = pack.read_bytes()
    a = tmp_path / "from-library.json"
    b = tmp_path / "from-pack.json"
    assert not run("plan", "--library", store.path, "--id", proj.id, "--strict", "-o", a)
    assert not run("plan", src, "--pack", pack, "--strict", "-o", b)
    assert read(a).track.profiles == read(b).track.profiles == (style_preset("cel"),)
    assert before == store.path.read_bytes() and snapshot == pack.read_bytes()


@pytest.mark.parametrize(
    "source",
    [
        '{"kind":"x","kind":"y"}',
        '{"api_key":"secret-sentinel"}',
        '{"unknown":"secret-sentinel"}',
        '{"x":Infinity}',
        "[]",
    ],
)
def test_no_sensitive_echo_or_unsafe_write(
    tmp_path: Path, source: str, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "untrusted.json"
    dest = tmp_path / "bad.md"
    data.write_text(source, encoding="utf-8")
    assert run("report", data, "-o", dest) == 2 and not dest.exists()
    result = capsys.readouterr()
    assert "secret-sentinel" not in result.err + result.out
