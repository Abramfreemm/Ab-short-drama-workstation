"""4A acceptance: independent replay, causality, crew-facing output, no camera drift."""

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
    DirectorBook,
    DirectorSheet,
    EngineOptions,
    LightingPlan,
    LightOptions,
    Point,
    ProductionOptions,
    ReviewSheet,
    SceneLightEdit,
    TimingOptions,
    apply_revision,
    build_asset_pack,
    build_blocking_plan,
    build_camera_plan,
    build_lighting_plan,
    build_production_plan,
    director_payload,
    light_diff_markdown,
    lighting_group_payload,
    lighting_markdown,
    lighting_svg,
    lighting_trace,
    link_pack,
    project_light,
    restore_sheet,
    start_direction,
)
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object


@pytest.fixture(scope="module")
def night() -> LightingPlan:
    doc = read_document(Path(__file__).parent / "fixtures" / "illumination.md")
    return build_lighting_plan(doc.text, source_map=doc.mapping, strict=True)


@pytest.fixture(scope="module")
def keys() -> DirectorBook:
    files = Path(__file__).parent / "fixtures"
    doc = read_document(files / "blocking.md")
    review = ReviewSheet.model_validate(read_json_object(files / "blocking.review.json"))
    pack = build_asset_pack(doc.text, source_map=doc.mapping, review=review, strict=True)
    cam = build_camera_plan(
        doc.text,
        source_map=doc.mapping,
        timing_options=TimingOptions(segment_ms=8000, pace_mode="standard"),
    )
    raw = build_blocking_plan(cam, original=doc.text, source_map=doc.mapping)
    return start_direction(
        build_production_plan(
            link_pack(raw, pack, doc.text, source_map=doc.mapping),
            options=ProductionOptions(max_ms=8000, require_audio=True),
            strict=True,
        )
    )


def _edit(book: DirectorBook, **patch: Any) -> DirectorBook:
    return apply_revision(
        book,
        DirectorSheet.model_validate(
            dict(
                expected_revision=book.revision,
                expected_head=book.head,
                reason="保留其他摄影镜头",
                **patch,
            )
        ),
        strict=True,
    )


def _tune(plan: LightingPlan, **args: Any) -> LightOptions:
    return LightOptions(
        expected_head=plan.book.head,
        scenes=(SceneLightEdit.model_validate({"scene": 1, "reason": "核对近景主光", **args}),),
    )


def _check(p: LightingPlan) -> None:
    cut = p.book.current
    beats = p.book.base.blocking.camera.timing.beats
    assert p.total_ms == cut.total_ms == p.frames[-1].end_ms
    assert len(p.frames) == len(cut.frames)
    snapshot = p.model_dump_json(exclude_none=True)
    assert (
        LightingPlan.model_validate_json(snapshot)
        == p
        == LightingPlan.model_validate(json.loads(snapshot))
    )
    assert p.track == build_lighting_plan(p.book, options=p.options).track
    rows = {r.line_id: r for u in beats.units for r in u.lines}
    events = [x for s in p.track.scenes for x in s.header_evidence] + [
        x for f in p.frames for x in f.evidence
    ]
    assert sorted(events) == list(range(1, len(p.track.evidence) + 1))
    for event in p.track.evidence:
        if event.field == "header":
            text = beats.scenes[event.scene - 1].header
        else:
            assert event.line_id
            row = rows[event.line_id]
            text = row.text if event.field == "text" else row.emotion or ""
            assert row.source_line == event.source_line and (
                row.kind == "action" or event.field == "emotion"
            )
        assert text and text[slice(*event.span)] == event.excerpt
    assert [k for s in p.track.scenes for k in s.frame_ids] == list(range(1, len(p.frames) + 1))
    assert [k for s in p.track.scenes for k in s.state_ids] == list(
        range(1, len(p.track.states) + 1)
    )
    for old, new in pairwise(p.frames):
        assert old.end_ms == new.start_ms
        if old.scene == new.scene:
            assert old.closing.state_id == new.opening.state_id
        else:
            assert old.closing.state_id < new.opening.state_id
    for q, f, stage in zip(
        (piece for g in cut.groups for piece in g.pieces), p.frames, cut.frames, strict=True
    ):
        assert (
            f.frame_id,
            f.shot_id,
            f.timing_id,
            f.part,
            f.source_line,
            f.start_ms,
            f.end_ms,
        ) == (q.frame_id, q.shot_id, q.timing_id, q.part, q.source_line, q.start_ms, q.end_ms)
        assert (f.opening.camera, f.opening.aim, f.closing.camera, f.closing.aim) == (
            stage.rig.start,
            stage.rig.aim_start,
            stage.rig.end,
            stage.rig.aim_end,
        )
        assert all(set(p.state(k).triggered_by) <= set(f.evidence) for k in f.steps)
        for view in (f.opening, f.closing):
            s = p.state(view.state_id)
            assert s.scene == f.scene
            assert view.rays == tuple(
                project_light(em.placement, view.camera, view.aim) for em in s.sources
            )
            if s.mode != "lit":
                assert (
                    not view.rays
                    and not view.people
                    and not s.key
                    and s.softness is None
                    and s.ratio_tenths is None
                )
            for actor in view.people:
                assert actor.image_number in q.images and s.key
                ref = cut.group(f.group_id).images[actor.image_number - 1]
                assert ref.kind == "person" and actor.character_id == ref.character_id
                assert actor.light == project_light(
                    s.key.placement, view.camera, view.aim, subject=actor.mark, facing=actor.facing
                )
    for g in cut.groups:
        hand = lighting_group_payload(p, g.group_id)
        expected = director_payload(p.book, g.group_id)
        assert hand.pop("kind") == "jiang-theatre-lighting-group"
        expected.pop("kind")
        lighting = hand.pop("lighting")
        assert hand == expected
        assert [v["frame_id"] for v in lighting["frames"]] == [v.frame_id for v in g.pieces]
        assert all(e["cue"]["scene"] == g.scene for e in lighting["evidence"])


def test_night_switches_advance_at_phrases_not_camera_cuts(night: LightingPlan) -> None:
    assert night.total_ms == 18755 and len(night.frames) == 12
    assert not night.errors and not night.book.current.blocked_groups
    assert [s.mode for s in night.track.states] == [
        "lit",
        "lit",
        "unlit",
        "blackout",
        "lit",
        "lit",
        "lit",
        "lit",
        "lit",
    ]
    first, lamp, cut, dark, candle, power_back, restored, mist, car = night.track.states
    assert [s.source for s in power_back.sources] == ["lamp", "candle"] and night.frame(
        8
    ).steps == (6, 7)
    assert first.key and first.key.basis == "proposal" and first.key.source == "ceiling"
    assert (
        lamp.key
        and lamp.key.source == "lamp"
        and lamp.key.basis == "script"
        and lamp.key.direction == "左"
        and lamp.key.color == "暖"
    )
    assert (
        lamp.key.placement.azimuth == 180
        and lamp.key.kelvin == 3000
        and lamp.key.kelvin_basis == "color"
    )
    assert night.frame(2).steps == (2,) and len(lamp.triggered_by) == 4
    assert all(not night.frame(i).evidence for i in (1, 3, 4, 7, 9, 12))
    assert (
        cut.dark_percent is None
        and cut.mode == "unlit"
        and dark.dark_percent == 100
        and dark.mode == "blackout"
    )
    assert night.frame(5).steps == (3, 4) and night.frame(6).opening.state_id == 4
    assert (
        candle.key
        and candle.key.source == "candle"
        and candle.key.placement.azimuth == 0
        and candle.power == "off"
    )
    assert restored.power == "on" and restored.key == candle.key
    assert (
        mist.weather == "雾"
        and mist.time == "晨"
        and mist.key
        and mist.key.source == "sky"
        and mist.power == "unknown"
    )
    assert car.key and car.key.source == "headlights" and car.key.basis == "script"
    assert (
        [v.frame_id for v in night.trace_shot(10)] == [10, 11]
        and night.frame(10).steps == ()
        and night.frame(11).steps == (9,)
    )
    assert not night.frames[-1].closing.people
    assert not any(e.source_line in (6, 7) for e in night.track.evidence)
    assert "L2 → L3 → L4" in lighting_markdown(night)
    _check(night)


def test_day_night_repeat_card_and_alias_version(fixtures_dir: Path) -> None:
    text = (fixtures_dir / "continuity.md").read_text(encoding="utf-8")
    review = ReviewSheet.model_validate(read_json_object(fixtures_dir / "continuity.review.json"))
    p = build_lighting_plan(
        text, pack=build_asset_pack(text, review=review, strict=True), strict=True
    )
    assert [s.card_id for s in p.track.scenes] == ["scene.s1.v1", "scene.s1.v2", "scene.s1.v1"]
    assert [s.time for s in p.track.states] == ["日", "夜", "日"] and [
        s.weather for s in p.track.states
    ] == ["晴", "雨", "晴"]
    assert [s.key.source for s in p.track.states if s.key] == ["sun", "street", "sun"]
    assert p.state(1).key == p.state(3).key and p.state(1).evidence != p.state(3).evidence
    assert (
        p.frames[-1].closing.people[0].name == "林晚"
        and p.book.current.groups[-1].pieces[-1].speaker == "林总"
    )
    assert p.frames[-1].closing.people[0].image_number == 2
    assert not p.frame(4).closing.people and len(p.frame(5).closing.people) == 2
    _check(p)


def test_rain_in_office_does_not_cross_into_garage(rain_script: str) -> None:
    p = build_lighting_plan(rain_script)
    assert p.book.current.blocked_groups and not p.errors
    with pytest.raises(ValueError):
        p.require_clear()
    office, garage, meeting = p.track.scenes
    assert (office.profile, garage.profile, meeting.profile) == ("办公", "车库", "办公")
    end = p.state(office.state_ids[-1])
    assert end.weather == "雨" and end.space == "内" and "不假设室内有雨" in end.guidance
    start = p.state(garage.state_ids[0])
    assert (
        start.weather is None
        and start.space == "外"
        and start.key
        and start.key.source == "ceiling"
    )
    assert any(q.code == "underground" for q in p.track.issues)
    assert p.state(garage.state_ids[-1]).sources[0].source == "headlights"
    assert p.state(meeting.state_ids[-1]).sources[0].source == "screen"
    assert [e.source_line for e in p.track.evidence if e.kind == "source"] == [13, 25]
    assert "上游阻断组：G" in lighting_markdown(p)
    _check(p)


def test_active_director_not_embedded_base_and_recovery(keys: DirectorBook) -> None:
    baseline = build_lighting_plan(keys.base)
    baseline.verify_parent(keys)
    snapshot = keys.base.model_dump_json()
    assert len(baseline.track.states) == 2 and all(
        e.field == "header" for e in baseline.track.evidence
    )
    original = baseline.frame(5).closing
    reverse = baseline.frame(6).closing
    assert original.rays[0].world_azimuth == reverse.rays[0].world_azimuth == 225
    assert original.rays[0].shadow_azimuth == reverse.rays[0].shadow_azimuth == 45
    assert (original.rays[0].side, reverse.rays[0].side) == ("画左", "画右")
    assert not baseline.frame(3).opening.people and baseline.frame(3).closing.people
    assert baseline.frame(15).opening.people and not baseline.frame(15).closing.people
    assert baseline.frame(17).closing.people == () and [
        q.name for q in baseline.frame(18).closing.people
    ] == ["程舟"]
    changed = _edit(
        keys,
        shots=[
            {
                "shot_id": 7,
                "subject": {"kind": "reaction", "name": "林晓"},
                "size": "近景",
                "duration_ms": 3000,
            },
            {"shot_id": 13, "movement": "固定"},
        ],
        lock=[12],
    )
    b = build_lighting_plan(changed, strict=True)
    assert b.total_ms == 36040 and b.track.states == baseline.track.states
    assert (
        b.frame(7).closing.camera != baseline.frame(7).closing.camera
        and b.frame(14).opening.camera == b.frame(14).closing.camera
    )
    assert (
        b.frame(9).closing.people[0].image_number == 2
        and baseline.frame(9).closing.people[0].image_number == 3
    )
    assert "场景布光改变 0 镜" in light_diff_markdown(baseline, b)
    assert "时码改变 11 镜" in light_diff_markdown(baseline, b)
    assert lighting_group_payload(b, 3)["camera"][0]["focus"]["label"] == "林晓"
    assert "我上车了" not in json.dumps(lighting_group_payload(b, 3), ensure_ascii=False)
    with pytest.raises(ValueError):
        b.verify_parent(keys)
    with pytest.raises(ValueError):
        build_lighting_plan(changed, options=_tune(baseline, key="lamp"))
    with pytest.raises(ValueError):
        build_lighting_plan(keys, engine_options=EngineOptions())
    with pytest.raises(ValueError):
        light_diff_markdown(b, build_lighting_plan("甲：早。"))
    back = build_lighting_plan(apply_revision(changed, restore_sheet(changed, 1, "回到第一版")))
    assert back.track == baseline.track and "没有片级照明" in light_diff_markdown(baseline, back)
    assert keys.base.model_dump_json() == snapshot
    _check(b)


def test_light_follows_listener_not_audio(keys: DirectorBook) -> None:
    b = _edit(
        keys,
        shots=[{"shot_id": 6, "subject": {"kind": "listener", "name": "林晓"}, "angle": "侧面"}],
    )
    p = build_lighting_plan(b)
    assert [a.name for a in p.frame(6).closing.people] == ["林晓"]
    hand = lighting_group_payload(p, 2)
    assert (
        hand["group"]["pieces"][-1]["speaker"] == "程舟"
        and hand["group"]["pieces"][-1]["channel"] == "画外续声"
    )
    assert p.frame(6).closing.rays[0].side == "画左"
    assert not any(x.name == "程舟" for x in p.frame(6).opening.people)
    _check(p)


def test_switch_off_and_repeated_on_in_one_fragment() -> None:
    p = build_lighting_plan("内 客厅 夜\n（台灯亮起。台灯熄灭。台灯亮起。）")
    assert len(p.frames) == 1 and p.frames[0].steps == (2, 3, 4)
    assert [q.mode for q in p.track.states] == ["unlit", "lit", "unlit", "lit"]
    assert p.state(1).key is None and p.state(3).key is None
    assert lighting_trace(p, 1)["frames"][0]["steps"] == [2, 3, 4]
    _check(p)


def test_split_words_do_not_move_to_first_fragment() -> None:
    p = build_lighting_plan(
        "内 门厅 夜\n（" + "风" * 140 + "左侧的暖色台灯亮起" + "雨" * 140 + "。）"
    )
    assert len(p.frames) == 2 and not p.frame(1).evidence and p.frame(2).steps == (2,)
    assert len(p.frame(2).evidence) == 4 and any(i.code == "split_cue" for i in p.track.issues)
    assert p.state(1).sources[0].basis == "proposal" and p.state(2).sources[0].basis == "script"
    _check(p)


def test_parenthetical_once_long_speech_with_no_later_reactivation() -> None:
    p = build_lighting_plan("内 卧室 夜\n甲（关掉台灯）：" + ("明天我们就出发。" * 14))
    assert (
        len(p.frames) > 1
        and p.frame(1).steps
        and all(not f.evidence and f.closing.rays == () for f in p.frames[1:])
    )
    assert sum(e.kind == "switch" for e in p.track.evidence) == 1
    _check(p)


def test_does_not_treat_missing_header_as_daylight_or_empty_scene_as_a_shot() -> None:
    x = build_lighting_plan("甲：明天晚上会下雪。")
    assert (x.state(1).time, x.state(1).space, x.state(1).weather) == (None, None, None)
    assert {q.code for q in x.track.issues} == {"unknown_space", "unknown_time"}
    p = build_lighting_plan("内 医院 夜\n外 车站 晨\n甲：到了。")
    assert (
        not p.track.scenes[0].frame_ids
        and p.frames[0].scene == 2
        and any(q.code == "empty_scene" for q in p.track.issues)
    )
    with pytest.raises(ValueError):
        build_lighting_plan(p.book, options=_tune(p, key="ceiling"))
    _check(p)


def test_adjacent_groups_use_previous_lights_without_leaking_future_or_other_scripts() -> None:
    base = build_production_plan(
        "内 门厅 夜\n（台灯亮起。）\n甲：第一句。\n乙：第二句。\n（台灯熄灭。）\n甲：最后一句。",
        options=ProductionOptions(max_shots=1),
    )
    p = build_lighting_plan(base)
    assert len(p.track.states) == 3 and len(p.book.current.groups) == 5
    payload = lighting_group_payload(p, 3)
    s = json.dumps(payload, ensure_ascii=False)
    assert "台灯亮起" in s and "台灯熄灭" not in s and "第一句" not in s and "最后一句" not in s
    assert payload["lighting"]["states"][0]["sources"][0]["source"] == "lamp"
    assert len(payload["lighting"]["frames"]) == 1
    _check(p)


def test_authorized_scene_pins_keep_facts_not_writing_turn_on_early(night: LightingPlan) -> None:
    options = _tune(
        night,
        key="lamp",
        placement={"point": {"x": 140, "y": 460}, "elevation": 30},
        kelvin=3200,
        softness=0,
        dark_percent=0,
        ratio_tenths=45,
        reason="暖灯 | <script>",
    )
    p = build_lighting_plan(night.book, options=options, strict=True)
    assert p.state(1).key == night.state(1).key and p.track.evidence == night.track.evidence
    key = p.state(2).key
    assert (
        key
        and key.kelvin == 3200
        and key.kelvin_basis == key.placement_basis == "manual"
        and key.basis == "script"
    )
    assert p.state(2).ratio_tenths == 45 and p.state(2).dark_percent == p.state(2).softness == 0
    assert p.frame(5).closing.rays == () and p.state(p.frame(5).closing.state_id).mode == "blackout"
    assert p.frames[-1] == night.frames[-1] and p.state(2).sources[0].placement.point == Point(
        x=140, y=460
    )
    assert len({x.light.world_azimuth for x in p.frame(4).closing.people}) == 2
    assert "<script>" not in lighting_markdown(p) and "&lt;script&gt;" in lighting_markdown(p)
    assert "暖灯" not in json.dumps(lighting_group_payload(p, 2), ensure_ascii=False)
    _check(p)


@pytest.mark.parametrize(
    ("text", "last", "power"),
    [
        ("台灯亮起。停电。手机屏幕亮起。", "screen", "off"),
        ("投影仪亮起。停电。", None, "off"),
        ("台灯亮起。关掉唯一的灯。", None, "unknown"),
        ("台灯亮起。手机屏幕亮起。关灯。", "screen", "unknown"),
        ("停电。应急灯亮起。", "practical", "off"),
        ("停电。手电筒亮起。", "flashlight", "off"),
        ("窗光照进。停电。", "window", "off"),
        ("台灯亮起。停电。恢复供电。", "lamp", "on"),
        ("台灯亮起。停电。台灯熄灭。恢复供电。", None, "on"),
        ("蜡烛亮起。台灯亮起。关灯。", "candle", "unknown"),
        ("灯全灭。右侧的蜡烛亮起。", "candle", "unknown"),
        ("台灯亮起。关灯。", None, "unknown"),
        ("路灯闪烁。", "street", "unknown"),
    ],
)
def test_power_priority(text: str, last: str | None, power: str) -> None:
    p = build_lighting_plan("内 门厅 夜\n（" + text + "）")
    s = p.track.states[-1]
    assert not p.errors and (s.key.source if s.key else None) == last and s.power == power
    if "闪烁" in text:
        assert any(i.code == "flicker" for i in p.track.issues)
    _check(p)


@pytest.mark.parametrize(
    ("script", "issue"),
    [
        ("内 门厅 夜\n（停电。顶灯亮起。）", "contradiction"),
        ("外 站台 夜\n（阳光洒在地面。）", "sun_at_night"),
        ("内 门厅 夜\n（台灯亮起。顶灯亮起。关灯。）", "ambiguous"),
        ("内 门厅 日 夜\n甲：早。", "contradiction"),
    ],
)
def test_unsafe_lighting_retained_for_review_only(script: str, issue: str) -> None:
    p = build_lighting_plan(script)
    assert [i.code for i in p.errors] == [issue]
    with pytest.raises(ValueError):
        build_lighting_plan(script, strict=True)
    assert "阻断" in lighting_markdown(p)


@pytest.mark.parametrize(
    "option",
    [
        {"key": "lamp", "kelvin": 6000},
        {"key": "lamp", "placement": {"azimuth": 0}},
        {"key": "lamp", "placement": {"point": {"x": 960, "y": 400}}},
        {"key": "lamp", "placement": {"azimuth": 180, "elevation": 90}},
        {"key": "sun"},
    ],
)
def test_settings_cannot_override_literal_cues(night: LightingPlan, option: dict[str, Any]) -> None:
    p = build_lighting_plan(night.book, options=_tune(night, **option))
    assert p.errors
    with pytest.raises(ValueError):
        p.require_clear()
    assert p.track.evidence == night.track.evidence


def test_time_and_weather_transition_does_not_make_sunlight_persist_at_night() -> None:
    p = build_lighting_plan("外 海边 黄昏 晴\n（夕阳洒在水面上。夜幕降临。下起了大雨。路灯亮起。）")
    assert not p.errors
    assert p.track.states[-1].time == "夜" and p.track.states[-1].weather == "雨"
    assert not any(
        s.source == "sun" for phase in p.track.states if phase.time == "夜" for s in phase.sources
    )
    assert "weather_change" in {i.code for i in p.track.issues}
    _check(p)


def test_sourced_tones_and_lamps_use_separate_roles() -> None:
    p = build_lighting_plan("内 大堂 夜\n（冷白色的顶灯亮起。中性色台灯亮起。）")
    s = p.track.states[-1]
    assert [(r.source, r.kelvin) for r in s.sources] == [("ceiling", 5600), ("lamp", 4300)]
    assert "辅源" in lighting_svg(p, 1) and "其他光源" in lighting_markdown(p)
    _check(p)


def test_point_on_aim_and_overhead(night: LightingPlan) -> None:
    mark = night.frame(1).opening.aim
    p = build_lighting_plan(
        night.book, options=_tune(night, key="ceiling", placement={"point": mark})
    )
    assert any(i.code == "projection" for i in p.errors)
    q = build_lighting_plan(
        night.book, options=_tune(night, key="ceiling", placement={"point": mark, "elevation": 90})
    )
    assert not q.errors and q.frame(1).closing.rays[0].side == "顶光"
    assert "顶光" in lighting_svg(q, 1)
    _check(q)


@pytest.mark.parametrize(
    ("header", "profile", "source"),
    [
        ("内 医院 日", "医疗", "ceiling"),
        ("内 审讯室 夜", "审讯", "ceiling"),
        ("内 会议室 日", "办公", "window"),
        ("内 车厢 夜", "车厢", "screen"),
        ("内 候车室 夜", "站台", "ceiling"),
        ("内 客栈 夜", "古建", "candle"),
        ("内 餐厅 夜", "餐饮", "lamp"),
        ("内 教室 日", "教室", "window"),
        ("内 大堂 夜", "商业", "ceiling"),
        ("外 码头 夜 晴", "滨水", "moon"),
        ("外 街道 夜 雨", "街道", "street"),
        ("外 街道 日 雪", "街道", "sky"),
        ("外 街道 黄昏 晴", "街道", "sun"),
        ("外 医院 日", "室外", "sun"),
        ("INT. KITCHEN - NIGHT", "住宅", "lamp"),
        ("EXT. PLATFORM - NIGHT - RAIN", "站台", "street"),
    ],
)
def test_fallback_profiles_are_advice_not_facts(header: str, profile: str, source: str) -> None:
    p = build_lighting_plan(header + "\n甲：请等一下。")
    key = p.state(1).key
    assert (
        p.track.scenes[0].profile == profile
        and key
        and key.source == source
        and key.basis == "proposal"
        and not key.evidence
    )
    assert not any(e.kind == "source" for e in p.track.evidence)


@pytest.mark.parametrize(
    "patch",
    [
        {},
        {"scene": False, "key": "lamp"},
        {"kelvin": 3500},
        {"key": "lamp", "kelvin": True},
        {"key": "light"},
        {"key": "lamp", "kelvin": 12001},
        {"key": "lamp", "kelvin": 1499},
        {"key": "lamp", "placement": {"point": {"x": 1200, "y": 300}}},
        {"key": "lamp", "placement": {"azimuth": 45, "point": {"x": 10, "y": 20}}},
        {"softness": 101},
        {"dark_percent": 100},
        {"ratio_tenths": 9},
        {"ratio_tenths": 160.0},
        {"softness": True},
        {"reason": "  ", "key": "moon"},
        {"weather": "雨", "key": "sun"},
    ],
)
def test_invalid_sheet(night: LightingPlan, patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _tune(night, **patch)


@pytest.mark.parametrize(
    "path",
    [
        ("context_digest",),
        ("rules_version",),
        ("book", "head"),
        ("track", "scenes", 0, "header"),
        ("track", "scenes", 0, "card_id"),
        ("track", "scenes", 0, "state_ids"),
        ("track", "states", 1, "sources", 0, "kelvin"),
        ("track", "states", 1, "sources", 0, "basis"),
        ("track", "states", 1, "sources", 0, "placement", "azimuth"),
        ("track", "states", 1, "triggered_by"),
        ("track", "states", 3, "dark_percent"),
        ("track", "frames", 3, "start_ms"),
        ("track", "frames", 3, "source_line"),
        ("track", "frames", 3, "shot_id"),
        ("track", "frames", 3, "opening", "camera", "x"),
        ("track", "frames", 3, "closing", "people", 0, "image_number"),
        ("track", "frames", 3, "closing", "rays", 0, "shadow_azimuth"),
        ("track", "frames", 4, "steps"),
        ("track", "evidence", 0, "excerpt"),
        ("track", "issues"),
        ("track", "frames"),
        ("track", "states"),
    ],
)
def test_forged_decisions_never_survive_replay(night: LightingPlan, path: tuple[Any, ...]) -> None:
    data = night.model_dump(mode="json", exclude_none=True)
    obj = data
    for k in path[:-1]:
        obj = obj[k]
    k = path[-1]
    old = obj[k]
    obj[k] = (
        old + 1
        if type(old) is int
        else old[:-1]
        if isinstance(old, list)
        else "f" * 64
        if len(old) == 64
        else "X" * len(old)
    )
    with pytest.raises(ValidationError):
        LightingPlan.model_validate(data)


def test_xml_local_and_exclusive_numbers(night: LightingPlan) -> None:
    for f in night.frames:
        for at in ("opening", "closing"):
            xml = lighting_svg(night, f.frame_id, at=at)
            root = fromstring(xml)
            assert all(
                n.tag.split("}")[-1] in {"svg", "title", "g", "text", "circle", "path", "rect"}
                for n in root.iter()
            )
            assert "href=" not in xml and "javascript:" not in xml
    assert "明确黑场" in lighting_svg(night, 5) and "明确黑场" not in lighting_svg(
        night, 5, at="opening"
    )
    bad_ids: tuple[Any, ...] = (0, -4, True, 1.0, 1000)
    for invalid in bad_ids:
        for fn in (night.frame, night.state, night.trace_shot):
            with pytest.raises(ValueError):
                fn(invalid)
    value: Any = "middle"
    with pytest.raises(ValueError):
        lighting_svg(night, 1, at=value)
    edit = SceneLightEdit(scene=1, key="lamp", reason="夜灯")
    with pytest.raises(ValueError):
        LightOptions(scenes=(edit,))
    with pytest.raises(ValueError):
        LightOptions(expected_head=night.book.head, scenes=(edit, edit))
    with pytest.raises(ValueError):
        build_lighting_plan(
            night.book,
            options=LightOptions(
                expected_head=night.book.head, scenes=(edit.model_copy(update={"kelvin": -1}),)
            ),
        )


@settings(max_examples=17, deadline=None)
@given(
    st.lists(
        st.sampled_from(
            [
                "（左侧的台灯亮起。）",
                "（停电。）",
                "（恢复供电。）",
                "（台灯熄灭。）",
                "（手电筒亮起。）",
                "（灯全灭。）",
                "（蜡烛亮起。）",
                "甲：他昨天关了灯。",
                "甲（电话里）：天亮了。",
                "（屋里一片漆黑。）",
                "（霓虹灯闪烁。）",
            ]
        ),
        min_size=1,
        max_size=10,
    )
)
def test_piecewise_replay_is_stable(lines: list[str]) -> None:
    p = build_lighting_plan("内 办公室 夜\n" + "\n".join(lines))
    _check(p)
