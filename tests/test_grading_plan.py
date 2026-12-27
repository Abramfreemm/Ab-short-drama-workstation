"""End-to-end invariants for scored cues, scene envelopes, safety gates and physical anchors."""

from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from defusedxml.ElementTree import fromstring
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from jiang_theatre import (
    DirectorSheet,
    GradeEdit,
    GradeOptions,
    GradePlan,
    LightingPlan,
    LightOptions,
    ProductionOptions,
    SceneLightEdit,
    ShotEdit,
    apply_revision,
    build_grade_plan,
    build_lighting_plan,
    build_production_plan,
    grade_diff_markdown,
    grade_group_payload,
    grade_markdown,
    grade_svg,
    grade_trace,
    lighting_group_payload,
    lighting_trace,
    restore_sheet,
    start_direction,
)
from jiang_theatre.grading import BASE, Axes, GradeFrame, GradePoint, Signal
from jiang_theatre.grading.curve import nearest, peaks, sample
from jiang_theatre.grading.tones import original, recommend, returnable
from jiang_theatre.importers import read_document


@pytest.fixture(scope="module")
def letter() -> GradePlan:
    src = read_document(Path(__file__).parent / "fixtures" / "grading.md")
    p = build_lighting_plan(src.text, source_map=src.mapping, strict=True)
    return build_grade_plan(p, strict=True)


def _sheet(light: LightingPlan, *rows: dict[str, Any], **settings: Any) -> GradeOptions:
    return GradeOptions.model_validate(
        dict(
            expected_context=light.context_digest,
            edits=[dict({"reason": "表演节拍"}, **row) for row in rows],
            **settings,
        )
    )


def _check(plan: GradePlan) -> None:
    p = plan.lighting
    stage = p.book.current
    source = p.book.base.blocking.camera.timing.beats
    assert len(plan.frames) == len(p.frames) and plan.total_ms == stage.total_ms
    assert GradePlan.model_validate_json(plan.model_dump_json(exclude_none=True)) == plan
    assert build_grade_plan(p, options=plan.options) == plan
    rows = {r.line_id: r for u in source.units for r in u.lines}
    for f, g in zip(p.frames, plan.frames, strict=True):
        assert (
            f.frame_id,
            f.group_id,
            f.shot_id,
            f.timing_id,
            f.scene,
            f.episode,
            f.start_ms,
            f.end_ms,
            f.part,
            f.source_line,
        ) == (
            g.frame_id,
            g.group_id,
            g.shot_id,
            g.timing_id,
            g.scene,
            g.episode,
            g.start_ms,
            g.end_ms,
            g.part,
            g.source_line,
        )
        assert f.frame_id == g.signal.frame_id and g.manual == any(
            e.frame_id == g.frame_id for e in plan.options.edits
        )
        assert g.opening.state_id == f.opening.state_id and g.closing.state_id == f.closing.state_id
        assert tuple(v.state_id for v in g.steps) == f.steps
        assert (g.gate == "selected") == (g.accent is not None)
        for c in g.signal.cues:
            assert c.line_id == f.line_id and c.source_line == f.source_line
            row = rows[c.line_id]
            text = row.text if c.field == "text" else row.emotion
            assert text and text[slice(*c.span)] == c.excerpt
            if c.field == "emotion":
                assert f.part == 1
            else:
                span = stage.frames[f.frame_id - 1].span
                assert span[0] < c.span[1] <= span[1]
        for v in (g.opening, *g.steps, g.closing):
            state = p.state(v.state_id)
            assert v.mode == state.mode
            if not state.key or not plan.options.strength:
                assert v == original(state)
            else:
                assert v.look_kelvin is not None and abs(v.look_kelvin - state.key.kelvin) <= 800
                for field in state.manual_fields:
                    if field in ("ratio_tenths", "softness", "dark_percent"):
                        assert getattr(v, field) == getattr(state, field)
                    if field == "kelvin":
                        assert v.look_kelvin == state.key.kelvin
        if g.steps:
            assert g.closing == g.steps[-1] and not g.accent
            assert g.steps == tuple(original(p.state(i)) for i in f.steps)
        elif g.closing.mode == "lit":
            for parameter, speed in [
                ("look_kelvin", 240),
                ("softness", 12),
                ("dark_percent", 8),
                ("ratio_tenths", 12),
            ]:
                assert abs(getattr(g.opening, parameter) - getattr(g.closing, parameter)) <= max(
                    1, speed * (g.end_ms - g.start_ms) // 1000
                )
        for name in ("tension", "pressure", "intimacy"):
            before = getattr(g.start, name)
            target = getattr(g.target, name)
            end = getattr(g.end, name)
            assert min(before, target) <= end <= max(before, target)
    for a, b in pairwise(plan.frames):
        assert a.end_ms == b.start_ms
        if a.scene == b.scene:
            assert a.closing == b.opening and a.end == b.start
        else:
            assert b.start == BASE and b.opening == original(p.state(b.opening.state_id))
    assert [n for s in plan.track.scenes for n in s.frame_ids] == list(
        range(1, len(plan.frames) + 1)
    )
    for s in plan.track.scenes:
        assert s.accents == tuple(i for i in s.frame_ids if plan.frame(i).accent)
        assert s.peaks == tuple(i for i in s.frame_ids if plan.frame(i).peak)
        assert len(s.accents) <= s.quota <= plan.options.max_accents
        for left, right in pairwise(s.accents):
            lf, rt = plan.frame(left), plan.frame(right)
            assert rt.shot_id - lf.shot_id >= 2 and rt.start_ms - lf.end_ms >= plan.options.gap_ms
        if s.frame_ids:
            svg = grade_svg(plan, s.scene)
            root = fromstring(svg)
            assert len(root.findall(".//{http://www.w3.org/2000/svg}polyline")) == 3
            assert "href=" not in svg and "<script" not in svg
    for group in stage.groups:
        hand = grade_group_payload(plan, group.group_id)
        expected = lighting_group_payload(p, group.group_id)
        assert hand.pop("kind") == "jiang-theatre-grade-group"
        expected.pop("kind")
        data = hand.pop("grading")
        assert hand == expected
        ids = [piece.frame_id for piece in group.pieces]
        assert (
            [row["frame_id"] for row in data["frames"]]
            == ids
            == [row["frame_id"] for row in data["origins"]]
        )
        assert all(row["frame_id"] in ids for row in data["edits"] + data["issues"])
    assert plan.total_ms == plan.frames[-1].end_ms


def test_first_letter_peaks_and_timing(letter: GradePlan) -> None:
    assert (
        letter.total_ms == 22460
        and len(letter.frames) == 13
        and len(letter.lighting.book.current.groups) == 2
    )
    assert letter.scene(1).peaks == (5, 7, 9, 11) and letter.scene(1).accents == (7, 11)
    a, b = letter.frame(7), letter.frame(11)
    assert a.accent == "contrast" and b.accent == "warmth" and letter.frame(9).gate == "cooldown"
    assert a.end.tension > b.end.tension and b.end.intimacy > a.end.intimacy
    assert a.closing.look_kelvin and 3000 < a.closing.look_kelvin <= 4000
    assert b.closing.look_kelvin and b.closing.look_kelvin < 3000
    assert (
        a.closing.ratio_tenths
        and b.closing.ratio_tenths
        and a.closing.ratio_tenths > 42 > b.closing.ratio_tenths
    )
    assert (
        a.closing.dark_percent
        and b.closing.dark_percent
        and a.closing.dark_percent > 48 > b.closing.dark_percent
    )
    assert (
        a.closing.softness and b.closing.softness and a.closing.softness < 60 < b.closing.softness
    )
    assert a.start == letter.frame(6).end and a.group_id != letter.frame(6).group_id
    assert (
        letter.frame(13).closing.mode == "blackout" and letter.frame(13).closing.dark_percent == 100
    )
    assert "L2 → L3 → L4" in grade_markdown(letter)
    assert "含暗态" in grade_svg(letter, 1)
    _check(letter)


def test_manual_pressure_does_not_rewrite_evidence_or_earlier_values(letter: GradePlan) -> None:
    parent = letter.lighting
    before = parent.model_dump_json()
    opt = _sheet(
        parent, dict(frame_id=5, pressure=98, accent="request", reason="提前施压 | <script>")
    )
    p = build_grade_plan(parent, options=opt, strict=True)
    f = p.frame(5)
    assert f.accent == "compression" and f.target.pressure == 98 and f.signal.raw.pressure != 98
    assert (
        f.end.pressure > letter.frame(5).end.pressure and f.target.tension == f.signal.raw.tension
    )
    assert [f.signal for f in p.frames] == [g.signal for g in letter.frames] and p.frames[
        :4
    ] == letter.frames[:4]
    assert p.frame(6).start == f.end and p.frame(6).opening == f.closing
    assert parent.model_dump_json() == before and p.lighting == letter.lighting
    report = grade_markdown(p)
    assert "提前施压" in report and "<script>" not in report and "&lt;script&gt;" in report
    diff = grade_diff_markdown(letter, p)
    assert "目标 1 片" in diff and "现场照明 0 片" in diff and "时码 0 片" in diff
    assert "提前施压" not in json.dumps(grade_group_payload(p, 2), ensure_ascii=False)
    trace = grade_trace(p, 5)
    assert trace.pop("kind") == "jiang-theatre-grade-trace"
    raw = lighting_trace(parent, 5)
    raw.pop("kind")
    grading = trace.pop("grading")
    assert trace == raw and grading["edits"][0]["pressure"] == 98
    assert grading["frames"][0]["signal"]["cues"][0]["field"] == "emotion"
    _check(p)


def test_zero_strength_and_disable_accents_are_different(letter: GradePlan) -> None:
    flat = build_grade_plan(letter.lighting, options=GradeOptions(strength=0))
    normal = build_grade_plan(letter.lighting, options=GradeOptions(max_accents=0))
    assert not flat.scene(1).accents and not normal.scene(1).accents
    assert flat.scene(1).peaks == normal.scene(1).peaks == letter.scene(1).peaks
    assert flat.frame(7).closing != normal.frame(7).closing != letter.frame(7).closing
    assert normal.frame(8).closing == letter.frame(8).closing
    assert "无片级变化" in grade_diff_markdown(letter, letter)
    _check(flat)
    _check(normal)


def test_no_phantom_accent_or_quota_charge_when_rate_limited(letter: GradePlan) -> None:
    opt = _sheet(
        letter.lighting, dict(frame_id=2, tension=20, pressure=8, intimacy=98, accent="request")
    )
    p = build_grade_plan(letter.lighting, options=opt)
    assert p.frame(2).gate == "limited" and not p.frame(2).accent
    assert p.scene(1).accents == (7, 11) and len(p.track.issues) == 1
    assert "未采用强调" in grade_markdown(p)
    with pytest.raises(ValueError, match="人工强调"):
        p.require_clear()
    _check(p)


@pytest.mark.parametrize(
    ("edits", "settings", "code"),
    [
        ([dict(frame_id=5, pressure=98), dict(frame_id=4, pressure=98)], {}, "adjacent"),
        (
            [
                dict(frame_id=7, tension=95, pressure=98, intimacy=0),
                dict(frame_id=9, tension=98, pressure=90, intimacy=0),
            ],
            {},
            "cooldown",
        ),
        (
            [
                dict(frame_id=3, tension=100),
                dict(frame_id=7, tension=100),
                dict(frame_id=11, intimacy=90),
            ],
            {},
            "quota",
        ),
        ([dict(frame_id=1, pressure=90)], {}, "transition"),
        ([dict(frame_id=13, pressure=90)], {}, "transition"),
        ([dict(frame_id=7, pressure=90)], dict(max_accents=0), "disabled"),
        ([dict(frame_id=7, pressure=90)], dict(strength=0), "disabled"),
        ([dict(frame_id=4, pressure=10)], {}, "below_threshold"),
    ],
)
def test_rejected_accent_is_explicit(
    letter: GradePlan, edits: list[dict[str, Any]], settings: dict[str, Any], code: str
) -> None:
    opt = _sheet(letter.lighting, *[dict(r, accent="request") for r in edits], **settings)
    p = build_grade_plan(letter.lighting, options=opt)
    assert [i.code for i in p.track.issues] == [code]
    with pytest.raises(ValueError):
        build_grade_plan(letter.lighting, options=opt, strict=True)
    _check(p)


def test_veto_is_not_an_error_or_a_different_emotion(letter: GradePlan) -> None:
    p = build_grade_plan(
        letter.lighting,
        options=_sheet(letter.lighting, dict(frame_id=7, accent="off")),
        strict=True,
    )
    assert (
        p.frame(7).gate == "disabled" and p.frame(7).peak and p.frame(7).end == letter.frame(7).end
    )
    assert not p.frame(7).accent and not p.track.issues
    _check(p)


def test_lighting_settings_are_strong_guards(letter: GradePlan) -> None:
    base = letter.lighting.book
    edit = SceneLightEdit(
        scene=1,
        key="lamp",
        kelvin=3100,
        softness=0,
        ratio_tenths=42,
        dark_percent=0,
        reason="锁定暖灯与影调",
    )
    locked = build_lighting_plan(
        base, options=LightOptions(expected_head=base.head, scenes=(edit,)), strict=True
    )
    p = build_grade_plan(locked, strict=True)
    assert all(f.closing == original(locked.state(f.closing.state_id)) for f in p.frames)
    assert all(f.gate == "protected" for f in p.frames if f.peak)
    assert not p.scene(1).accents and p.scene(1).peaks == letter.scene(1).peaks
    assert "保留人工设置" in grade_markdown(p)
    bad = build_grade_plan(locked, options=_sheet(locked, dict(frame_id=7, accent="request")))
    assert bad.track.issues[0].code == "protected"
    assert "现场照明 0 片" not in grade_diff_markdown(p, letter)
    with pytest.raises(ValueError):
        letter.verify_lighting(locked)
    with pytest.raises(ValueError):
        build_grade_plan(locked, options=_sheet(letter.lighting, dict(frame_id=7, tension=66)))
    _check(p)


def test_diagnostic_scene_contains_no_secondary_changes(letter: GradePlan) -> None:
    book = letter.lighting.book
    light = build_lighting_plan(
        book,
        options=LightOptions(
            expected_head=book.head,
            scenes=(SceneLightEdit(scene=1, key="lamp", kelvin=7200, reason="与暖色冲突"),),
        ),
    )
    p = build_grade_plan(light)
    assert light.errors and not p.scene(1).accents
    assert all(
        f.gate == "blocked" and f.closing == original(light.state(f.closing.state_id))
        for f in p.frames
    )
    with pytest.raises(ValueError):
        p.require_clear()
    _check(p)


def test_power_loss_and_candle_transitions_are_not_smoothed_into_fill(fixtures_dir: Path) -> None:
    light = build_lighting_plan((fixtures_dir / "illumination.md").read_text(encoding="utf-8"))
    opt = _sheet(light, *[dict(frame_id=k, tension=100, pressure=92) for k in range(2, 10)])
    p = build_grade_plan(light, options=opt, strict=True)
    assert [v.mode for v in p.frame(5).steps] == ["unlit", "blackout"]
    assert p.frame(5).closing == p.frame(6).opening and p.frame(6).closing.look_kelvin == 1900
    assert [v.look_kelvin for v in p.frame(8).steps] == [3000, 1900]
    assert (
        p.frame(10).start == BASE and p.frame(11).steps and p.frame(11).closing.look_kelvin == 4900
    )
    assert [f["frame_id"] for f in grade_trace(p, 10)["grading"]["frames"]] == [10, 11]
    _check(p)


def test_sustained_darkness_with_real_dialogue_never_brightens() -> None:
    p = build_grade_plan(
        "内 门厅 夜\n（屋内一片漆黑。）\n甲（怒吼）：你给我滚出去！\n乙：别怕，我在。"
    )
    assert all(
        not f.accent and f.closing.mode == "blackout" and f.closing.look_kelvin is None
        for f in p.frames
    )
    assert p.frame(2).end.tension > 55 and p.frame(2).gate == "dark"
    assert "明确黑场" in grade_markdown(p)
    _check(p)


def test_rain_split_dialogue_does_not_replay_source_in_new_cut(rain_script: str) -> None:
    p = build_grade_plan(rain_script)
    # The raw script uses natural durations, unlike the earlier 72 s reviewed timeline.
    assert p.total_ms == 79482 and len(p.frames) == 34 and p.lighting.book.current.blocked_groups
    a, b = p.frame(7), p.frame(8)
    assert a.source_line == b.source_line == 8 and a.peak and a.accent
    assert {"挪用公款", "撕碎"} <= {q.excerpt for q in a.signal.cues}
    assert (
        not b.signal.cues
        and b.signal.raw == BASE
        and a.end == b.start
        and a.end.tension > b.end.tension > BASE.tension
    )
    assert all(p.frame(k).start == BASE for k in (1, 12, 25))
    assert p.frame(25).gate == "transition" and p.frame(25).closing == original(p.lighting.state(6))
    with pytest.raises(ValueError):
        p.require_clear()
    _check(p)


def test_group_boundaries_do_not_reset_emotion_and_handoff_is_local() -> None:
    prod = build_production_plan(
        "内 大厅 夜\n甲：这张报告原件我拿到了。\n乙（怒吼）：闭嘴！你给我滚出去！\n甲：我明白了。\n乙：我明天再来。",
        options=ProductionOptions(max_shots=1),
    )
    p = build_grade_plan(prod)
    hand = grade_group_payload(p, 3)
    data = json.dumps(hand, ensure_ascii=False)
    assert "报告原件" not in data and "闭嘴" not in data and "我明天再来" not in data
    assert hand["grading"]["frames"][0]["start"]["tension"] > BASE.tension
    assert hand["grading"]["frames"][0]["signal"]["cues"] == []
    _check(p)


def test_effective_director_clock_and_recovery() -> None:
    prod = build_production_plan(
        "内 客厅 夜\n甲（怒吼）：你给我滚出去！\n乙：我知道了，我这就走。", strict=True
    )
    root = start_direction(prod)
    a = build_grade_plan(root)
    minimum = prod.blocking.camera.timing.shots[0].pieces[0].estimate.minimum_ms
    changed = apply_revision(
        root,
        DirectorSheet(
            expected_revision=1,
            expected_head=root.head,
            reason="在可播范围内压缩首镜",
            shots=(ShotEdit(shot_id=1, duration_ms=minimum),),
        ),
        strict=True,
    )
    b = build_grade_plan(changed)
    assert b.total_ms < a.total_ms and b.frame(1).end.tension < a.frame(1).end.tension
    assert a.frame(1).signal == b.frame(1).signal and "现场照明 0 片" in grade_diff_markdown(a, b)
    with pytest.raises(ValueError):
        build_grade_plan(changed, options=_sheet(a.lighting, dict(frame_id=1, pressure=88)))
    back = build_grade_plan(apply_revision(changed, restore_sheet(changed, 1, "还原时钟")))
    assert a.track == back.track and a.context_digest != back.context_digest
    with pytest.raises(ValueError):
        grade_diff_markdown(a, build_grade_plan("甲：你好。"))
    _check(b)


def test_empty_scene_and_reset() -> None:
    p = build_grade_plan("内 教室 日\n外 大街 夜\n甲：晚安。")
    assert p.track.scenes[0].quota == 0 and not p.scene(1).frame_ids
    assert "无原文片" in grade_markdown(p)
    with pytest.raises(ValueError):
        grade_svg(p, 1)
    invalid: tuple[Any, ...] = (0, 1000, True, 1.0, -2)
    for bad in invalid:
        for lookup in (p.scene, p.frame):
            with pytest.raises(ValueError):
                lookup(bad)
    _check(p)


@pytest.mark.parametrize(
    "kw",
    [
        {"strength": True},
        {"strength": -1},
        {"strength": 101},
        {"attack_ms": 99},
        {"attack_ms": 2000, "release_ms": 500},
        {"release_ms": 12001},
        {"peak_threshold": 39},
        {"peak_threshold": 101},
        {"max_accents": 9},
        {"gap_ms": 60001},
        {"gap_ms": False},
        {"expected_context": "short"},
        {"accent": "flash"},
        {"kelvin": 4100},
    ],
)
def test_invalid_options(kw: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        GradeOptions.model_validate(kw)


@pytest.mark.parametrize(
    "kw",
    [
        {},
        dict(frame_id=0, tension=60),
        dict(frame_id=1.1, pressure=87),
        dict(tension=True),
        dict(tension=101),
        dict(tension=-1),
        dict(pressure="70"),
        dict(intimacy=-1),
        dict(reason="   ", accent="off"),
        dict(reason="x" * 241, accent="off"),
        dict(placement=45),
        dict(temperature=4800),
        dict(accent="on"),
        dict(source="sun"),
    ],
)
def test_invalid_edit(kw: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        GradeEdit.model_validate({"frame_id": 1, "reason": "单片调节", **kw})


def test_duplicate_stale_and_forged_edits(letter: GradePlan) -> None:
    e = GradeEdit(frame_id=1, pressure=25, reason="低压")
    light = letter.lighting
    with pytest.raises(ValueError):
        GradeOptions(edits=(e,))
    with pytest.raises(ValueError):
        GradeOptions(expected_context=light.context_digest, edits=(e, e))
    with pytest.raises(ValueError):
        build_grade_plan(light, options=_sheet(light, dict(frame_id=999, tension=50)))
    with pytest.raises(ValueError):
        build_grade_plan(light, options=GradeOptions().model_copy(update={"strength": -1}))
    invalid: Any = {"text": "not an upstream contract"}
    with pytest.raises(ValueError):
        build_grade_plan(invalid)
    with pytest.raises(ValueError):
        build_grade_plan(light, options=invalid)
    with pytest.raises(ValueError):
        build_grade_plan(light, strict=invalid)


@pytest.mark.parametrize(
    "path",
    [
        ("context_digest",),
        ("rules_version",),
        ("lighting", "context_digest"),
        ("lighting", "track", "states", 1, "sources", 0, "kelvin"),
        ("lighting", "book", "head"),
        ("options", "strength"),
        ("track", "scenes", 0, "quota"),
        ("track", "scenes", 0, "peaks"),
        ("track", "scenes", 0, "accents"),
        ("track", "frames", 6, "start_ms"),
        ("track", "frames", 6, "group_id"),
        ("track", "frames", 6, "shot_id"),
        ("track", "frames", 6, "timing_id"),
        ("track", "frames", 6, "peak"),
        ("track", "frames", 6, "accent"),
        ("track", "frames", 6, "manual"),
        ("track", "frames", 6, "opening", "ratio_tenths"),
        ("track", "frames", 6, "closing", "look_kelvin"),
        ("track", "frames", 6, "end", "pressure"),
        ("track", "frames", 6, "start", "tension"),
        ("track", "frames", 6, "target", "intimacy"),
        ("track", "frames", 6, "signal", "raw", "tension"),
        ("track", "frames", 6, "signal", "cues", 0, "excerpt"),
        ("track", "frames", 6, "signal", "cues", 0, "source_line"),
        ("track", "frames", 6, "signal", "frame_id"),
        ("track", "frames", 12, "steps"),
        ("track", "frames", 12, "closing", "dark_percent"),
        ("track", "frames"),
        ("track", "scenes"),
    ],
)
def test_forged_grade_must_fail(letter: GradePlan, path: tuple[Any, ...]) -> None:
    doc = letter.model_dump(mode="json", exclude_none=True)
    cur = doc
    for key in path[:-1]:
        cur = cur[key]
    k = path[-1]
    old = cur[k]
    cur[k] = (
        not old
        if isinstance(old, bool)
        else old + 1
        if isinstance(old, int)
        else old[:-1]
        if isinstance(old, list)
        else "X" * len(old)
    )
    with pytest.raises(ValidationError):
        GradePlan.model_validate(doc)


@pytest.mark.parametrize(
    ("word", "low", "high"), [("冷白色", 5000, 6400), ("中性色", 3600, 5100), ("暖色", 2400, 4000)]
)
def test_color_boundaries_survive_extreme_targets(word: str, low: int, high: int) -> None:
    basis = build_lighting_plan(f"内 会议室 夜\n（{word}顶灯亮起。）\n甲：我知道。")
    state = basis.track.states[-1]
    assert state.key and state.key.color
    for axes in (
        Axes(tension=0, pressure=0, intimacy=100),
        Axes(tension=100, pressure=100, intimacy=0),
    ):
        result = recommend(state, axes, original(state), 6000, 100, "warmth")
        assert result.look_kelvin is not None and low <= result.look_kelvin <= high
    _check(build_grade_plan(basis))


def test_missing_and_forged_endpoints(letter: GradePlan) -> None:
    light = letter.lighting
    state = light.state(2)
    good = original(state)
    other = original(light.state(3))
    assert returnable(good, other, 200) == good
    invalid = good.model_copy(update={"softness": None})
    for bad in [invalid, other]:
        with pytest.raises(ValueError):
            recommend(state, BASE, bad, 1200, 75, None)
        with pytest.raises(ValueError):
            GradePoint.model_validate(bad.model_dump() | {"ratio_tenths": 35})
    with pytest.raises(ValueError):
        returnable(good, invalid, 500)
    stable = letter.frame(2).model_dump()
    switch = letter.frame(13).model_dump()
    for patch in [
        stable | {"gate": "selected"},
        stable | {"opening": other},
        switch | {"gate": "selected", "accent": "contrast"},
    ]:
        with pytest.raises(ValueError):
            GradeFrame.model_validate(patch)
    # A model_copy can bypass normal validation. Never index an untrusted upstream F.
    forged = light.track.model_copy(update={"frames": light.frames[:-1]})
    with pytest.raises(ValueError):
        build_grade_plan(light.model_copy(update={"track": forged}))


def test_many_cues_keep_full_trace_and_short_summary() -> None:
    p = build_grade_plan(
        "内 会议室 日\n甲（怒吼）：闭嘴！秘密，证据，原来，哽咽，怒吼，真相是，发现，震惊！"
    )
    n = len(p.frame(1).signal.cues)
    assert n > 5 and f"等 {n} 处" in grade_markdown(p)
    assert len(grade_trace(p, 1)["grading"]["frames"][0]["signal"]["cues"]) == n


def test_plateaus_first_peak_and_symmetric_rounding(letter: GradePlan) -> None:
    assert [nearest(x, 2) for x in (-5, -3, -1, 0, 1, 3, 5)] == [-3, -2, -1, 0, 1, 2, 3]

    def mk(idx: int, n: int) -> Any:
        axes = Axes(tension=n, pressure=0, intimacy=0)
        return sample(
            letter.lighting.frame(idx),
            Signal(frame_id=idx, cues=(), raw=axes),
            axes,
            None,
            letter.options,
        )

    assert peaks([mk(i, n) for i, n in enumerate([72, 72, 72, 44, 50, 50, 80, 80], 1)], 56) == (
        1,
        7,
    )
    assert peaks([], 56) == ()


@settings(max_examples=28, deadline=None)
@given(
    st.lists(
        st.tuples(st.integers(0, 100), st.integers(0, 100), st.integers(0, 100)),
        min_size=1,
        max_size=9,
    ),
    st.integers(0, 100),
)
def test_arbitrary_bounded_targets(values: list[tuple[int, int, int]], strength: int) -> None:
    p = build_lighting_plan(
        "内 大厅 日\n"
        + "\n".join(("甲" if i % 2 else "乙") + "：在这里。" for i in range(len(values)))
    )
    opts = _sheet(
        p,
        *[
            dict(frame_id=i, tension=t, pressure=v, intimacy=k)
            for i, (t, v, k) in enumerate(values, 1)
        ],
        strength=strength,
        gap_ms=0,
    )
    _check(build_grade_plan(p, options=opts))
