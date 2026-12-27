"""Integration acceptance for 3D: a floor mark is never a new line, cast or timecode."""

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
    ActorMark,
    BlockingOptions,
    BlockingPlan,
    CameraMark,
    CameraOptions,
    Decision,
    EngineOptions,
    Point,
    StageFrame,
    TimingOptions,
    analyze_continuity,
    analyze_pipeline,
    blocking_markdown,
    blocking_svg,
    build_asset_pack,
    build_blocking_plan,
    build_camera_plan,
    build_timing_plan,
)
from jiang_theatre.blocking import Performer, bearing, screen_order, side
from jiang_theatre.blocking.contracts import CastLine
from jiang_theatre.blocking.inputs import roster
from jiang_theatre.blocking.plan import _context
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_script


def _codes(p: BlockingPlan) -> set[str]:
    return {issue.code for f in p.frames for issue in f.issues}


def _actor(f: StageFrame, name: str) -> Performer:
    return next(x for x in f.actors if x.name == name)


def _pt(x: int, y: int) -> Point:
    return Point(x=x, y=y)


def _check(p: BlockingPlan) -> None:
    pieces = list(p.camera.timing.iter_pieces())
    assert len(pieces) == len(p.frames)
    assert p.frames[0].start_ms == 0 and p.frames[-1].end_ms == p.total_ms == p.camera.total_ms
    for fragment, f in zip(pieces, p.frames, strict=True):
        assert (
            fragment.source_line,
            fragment.line_id,
            fragment.span,
            fragment.part,
            fragment.duration_ms,
        ) == (f.source_line, f.line_id, f.span, f.part, f.end_ms - f.start_ms)
        shot = p.camera.shots[f.shot_id - 1]
        assert f.timing_id in shot.timing_ids and (f.episode, f.scene, f.segment_id) == (
            shot.episode,
            shot.scene,
            shot.segment_id,
        )
        rig = f.rig
        assert rig.heading_start == bearing(rig.start, rig.aim_start)
        assert rig.order_end == screen_order(
            {a.name: a.end for a in f.actors}, rig.end, rig.aim_end
        )
        if rig.axis:
            a, b = (_actor(f, n) for n in rig.axis)
            assert (
                side(a.start, b.start, rig.start) == rig.side_start
                and side(a.end, b.end, rig.end) == rig.side_end
            )
        for a in f.actors:
            if a.gaze_point:
                assert a.gaze_angle == bearing(a.end, a.gaze_point)
            for node in a.via:
                assert f.events[node.event - 1].kind in ("enter", "exit", "move")
        for obj in f.props:
            if obj.holder:
                assert _actor(f, obj.holder).end == obj.point
    for before, after in pairwise(p.frames):
        assert before.end_ms == after.start_ms
        if before.shot_id == after.shot_id:
            assert before.rig.end == after.rig.start
        if before.scene == after.scene:
            for a in before.actors:
                if not a.leaving:
                    b = _actor(after, a.name)
                    assert b.placement == "inherited" and b.start == a.end and b.pose_in == a.pose
    saved = p.model_dump_json(exclude_none=True)
    assert (
        BlockingPlan.model_validate_json(saved)
        == p
        == BlockingPlan.model_validate(json.loads(saved))
    )


@pytest.fixture
def keys(fixtures_dir: Path) -> BlockingPlan:
    text = read_script(fixtures_dir / "blocking.md")
    camera = build_camera_plan(
        text, timing_options=TimingOptions(segment_ms=8000, pace_mode="standard")
    )
    return build_blocking_plan(camera, original=text, strict=True)


def test_held_prop_delivery_and_cast_lifecycle(keys: BlockingPlan) -> None:
    assert (len(keys.frames), len(keys.camera.shots), keys.total_ms) == (18, 17, 36440)
    assert not _codes(keys)
    assert not any(a.name == "值班员" for f in keys.frames for a in f.actors)
    assert keys.frames[0].actors[0].start == keys.frames[0].actors[0].end == _pt(255, 565)
    assert not keys.frames[0].actors[0].via
    assert keys.frames[2].actors[-1].basis == "entrance"
    assert _actor(keys.frames[4], "林晓").gaze_basis == "explicit"
    assert _actor(keys.frames[4], "程舟").gaze_basis == "dialogue"
    assert all(
        f.rig.side_end == -1 and f.rig.order_end == ("林晓", "程舟") for f in keys.frames[2:15]
    )
    before, after = keys.trace_shot(7)
    assert (before.source_line, after.source_line) == (10, 11)
    assert before.props[0].holder == "程舟" and after.props[0].holder == "林晓"
    assert before.rig.end == after.rig.start and after.rig.aim_start == before.rig.aim_end
    assert after.rig.aim_end == _actor(after, "林晓").end
    table = keys.trace_shot(9)[0]
    assert table.props[0].holder is None and table.props[0].point == _pt(500, 425)
    assert _actor(table, "林晓").end == _pt(500, 335)
    assert _actor(keys.trace_shot(10)[0], "林晓").pose == "坐姿"
    assert _actor(keys.trace_shot(13)[0], "林晓").pose == "站立"
    assert _actor(keys.trace_shot(14)[0], "林晓").leaving
    assert [a.name for a in keys.trace_shot(15)[0].actors] == ["程舟"]
    assert keys.trace_shot(15)[0].props == table.props
    assert keys.trace_shot(16)[0].actors == keys.trace_shot(16)[0].props == ()
    assert keys.frames[-1].actors[0].placement == "proposal"
    _check(keys)


def test_pov_not_synthesized_as_an_extra_camera(fixtures_dir: Path) -> None:
    src = read_script(fixtures_dir / "camera.md")
    cam = build_camera_plan(src, timing_options=TimingOptions(pace_mode="standard"))
    p = build_blocking_plan(cam, strict=True)
    assert p.total_ms == 44295 and p.camera == cam
    f = p.trace_shot(9)[0]
    assert cam.shots[8].angle == "主观" and f.rig.start == _actor(f, "林晓").start
    assert f.rig.aim_end == f.props[0].point == _pt(500, 615)
    assert f.rig.path == "touch" and not f.issues
    assert p.trace_shot(8)[0].rig.side_end == p.trace_shot(10)[0].rig.side_start
    assert p.trace_shot(15)[0].actors == ()
    assert len(_actor(p.trace_shot(12)[0], "程舟").via) == 2
    bad = build_blocking_plan(
        cam, options=BlockingOptions(cameras=(CameraMark(shot_id=9, start=_pt(800, 550)),))
    )
    assert "pov_unresolved" in _codes(bad)
    _check(p)


def test_placed_camera_crosses_a_cut_and_never_gets_silently_replaced(keys: BlockingPlan) -> None:
    pin = CameraMark(shot_id=6, start=_pt(161, 612))
    bad = build_blocking_plan(keys.camera, options=BlockingOptions(cameras=(pin,)))
    a, b = bad.trace_shot(5)[0], bad.trace_shot(6)[0]
    assert b.rig.start == pin.start and b.rig.source == "layout" and b.rig.path == "clear"
    assert a.rig.side_end == -b.rig.side_start == -1 and b.rig.order_end == a.rig.order_end[::-1]
    assert {i.code for i in b.issues} == {"axis_cross", "screen_flip"}
    assert "越过对话轴" in blocking_markdown(bad)
    with pytest.raises(ValueError, match="C6"):
        bad.require_clear()
    _check(bad)


def test_camera_actually_crosses_mid_take_and_pin_can_be_repaired(keys: BlockingPlan) -> None:
    start, end = _pt(161, 518), _pt(161, 612)
    bad = build_blocking_plan(
        keys.camera, options=BlockingOptions(cameras=(CameraMark(shot_id=6, start=start, end=end),))
    )
    assert bad.trace_shot(6)[0].rig.path == "cross"
    assert {"motion_mismatch", "axis_cross", "screen_flip"} <= _codes(bad)
    restored = build_blocking_plan(
        keys.camera,
        options=BlockingOptions(cameras=(CameraMark(shot_id=6, start=start),)),
        strict=True,
    )
    assert restored.trace_shot(6)[0].rig.path == "clear" and restored.total_ms == bad.total_ms
    assert (
        restored.camera_digest == bad.camera_digest
        and restored.context_digest != bad.context_digest
    )


@pytest.mark.parametrize(
    ("pin", "expected"),
    [((305, 565), "camera_no_aim"), ((500, 565), "axis_touch"), ((255, 565), "camera_on_actor")],
)
def test_invalid_geometry_on_fixed_layout_is_reported(
    keys: BlockingPlan, pin: tuple[int, int], expected: str
) -> None:
    opts = BlockingOptions(cameras=(CameraMark(shot_id=5, start=_pt(*pin)),))
    p = build_blocking_plan(keys.camera, options=opts)
    assert expected in _codes(p)


def test_foreground_shoulder_is_mandatory(keys: BlockingPlan) -> None:
    opts = BlockingOptions(cameras=(CameraMark(shot_id=6, start=_pt(270, 400)),))
    assert "shoulder_conflict" in _codes(build_blocking_plan(keys.camera, options=opts))


def test_motion_crossing_and_same_mark_are_distinct() -> None:
    text = "人物：甲、乙\n（甲在左侧，乙在右侧。）\n（甲走向右侧，乙走向左侧。）"
    p = build_blocking_plan(text)
    assert {"axis_degenerate", "path_collision"} <= _codes(p)
    assert not any(i.code == "overlap" for i in p.frames[-1].issues)
    opts = BlockingOptions(
        actors=tuple(ActorMark(scene=1, name=name, point=_pt(500, 300)) for name in ("甲", "乙"))
    )
    q = build_blocking_plan("甲：你好。\n乙：再见。", options=opts)
    assert "overlap" in _codes(q) and q.frames[-1].rig.path == "degenerate"
    with pytest.raises(ValueError, match="空间冲突"):
        build_blocking_plan(text, strict=True)


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("（甲走进房间。）\n（甲推门而入。）", "duplicate_entry"),
        ("（甲离开房间。）\n甲：我在。", "missing_entry"),
        ("（甲看向乙。）", "missing_target"),
        ("（甲看向甲。）", "gaze_conflict"),
        ("（他拿起手机。）", "unknown_actor"),
        ("（他拿起手机。）", "unresolved_prop"),
        ("（甲拿起两部手机。）", "ambiguous_prop"),
        ("（甲走向海市蜃楼。）", "unresolved_move"),
        ("（甲坐下。）\n（甲走向门口。）", "pose_transition"),
        ("（甲拿起手机。）\n（乙将手机递给甲。）", "holder_mismatch"),
        ("（甲拿起手机。）\n（甲将手机递给甲。）", "holder_mismatch"),
        ("（甲将手机递给乙。）", "handoff_reach"),
    ],
)
def test_uncertain_or_contradictory_directions(script: str, expected: str) -> None:
    p = build_blocking_plan("人物：甲、乙\n" + script)
    assert expected in _codes(p)
    _check(p)


def test_exit_removes_held_prop_and_allows_explicit_reentry() -> None:
    p = build_blocking_plan(
        "人物：甲、乙\n（甲拿起手机。）\n（甲离开房间。）\n乙：人呢？\n（甲推门而入。）"
    )
    assert p.frames[1].props and p.frames[1].actors[0].leaving
    assert not p.frames[2].props and [a.name for a in p.frames[2].actors] == ["乙"]
    assert _actor(p.frames[3], "甲").basis == "entrance" and "missing_entry" not in _codes(p)
    _check(p)


@pytest.mark.parametrize(
    "text",
    [
        "甲没有拿起手机。",
        "如果甲走进来，乙会看向他。",
        "甲梦想着回家。",
        "“甲走进门。”",
        "甲打算拿起钥匙。",
        "甲的照片摆在墙上。",
        "她说“甲已经坐下了”。",
    ],
)
def test_cast_does_not_imply_presence(text: str) -> None:
    p = build_blocking_plan(f"出场人物：甲、乙\n（{text}）\n乙（电话里）：请问是甲吗？")
    assert all(not frame.actors for frame in p.frames)


def test_no_presence_inferred_from_gaze_target_or_voice() -> None:
    p = build_blocking_plan(
        "人物：甲、乙、丙\n（甲看向乙的照片。）\n乙（门外）：你在吗？\n丙内心OS：他还在等。"
    )
    assert all([a.name for a in f.actors] == ["甲"] for f in p.frames)
    assert p.frames[0].actors[0].gaze == "照片"
    assert all(not f.rig.axis for f in p.frames)


def test_cast_can_name_a_silent_actor_but_does_not_prepopulate() -> None:
    text = "内 屋 日\n人物：甲、乙、值班员\n（风吹过。）\n（甲在左侧。）\n（乙跪下。）"
    camera = build_camera_plan(text)
    empty = build_blocking_plan(camera)
    p = build_blocking_plan(camera, original=text)
    assert not empty.cast and not any(f.actors for f in empty.frames)
    assert not p.frames[0].actors and p.frames[1].actors[0].name == "甲"
    assert {a.name for a in p.frames[-1].actors} == {"甲", "乙"}
    p.verify_source(text)
    with pytest.raises(ValueError):
        p.verify_source(text.replace("甲", "丙"))
    with pytest.raises(ValueError):
        p.verify_camera(build_camera_plan("甲：再见。"))


def test_silent_and_remote_pieces_are_processed_independently() -> None:
    p = build_blocking_plan("甲（电话里）：来。\n甲（拿起手机）：走。")
    assert len(p.frames) == 2 and p.frames[0].timing_id == p.frames[1].timing_id
    assert p.frames[0].actors == p.frames[0].props == ()
    assert p.frames[1].props[0].holder == p.frames[1].actors[0].name == "甲"
    _check(p)


def test_pose_hold_across_segments_and_correct_entrance(rain_script: str) -> None:
    c = build_camera_plan(rain_script, timing_options=TimingOptions(segment_ms=8000))
    p = build_blocking_plan(c, strict=True)
    assert _actor(p.frames[0], "林晚").pose == "跪姿"
    assert not any(a.name == "周衍" for f in p.frames if f.source_line < 11 for a in f.actors)
    first = next(f for f in p.frames if f.source_line == 8)
    assert _actor(first, "林晚").pose_in == "跪姿" and _actor(first, "林晚").pose == "站立"
    assert len(first.props) == 1 and first.props[0].condition == "damaged"
    assert "prop_alias" in _codes(p)
    assert _actor(next(f for f in p.frames if f.source_line == 13), "林晚").basis == "entrance"
    assert _actor(next(f for f in p.frames if f.source_line == 31), "周衍").gaze == "林晚"
    _check(p)


def test_single_name_does_not_disambiguate_a_second_prop() -> None:
    p = build_blocking_plan("人物：甲、乙\n（甲拿起手机。）\n（乙拿起手机。）")
    assert "ambiguous_prop" in _codes(p) and p.frames[-1].props[0].holder == "甲"
    q = build_blocking_plan("人物：甲、乙\n（甲拿起手机。）\n（乙从甲手里接过手机。）")
    assert q.frames[-1].props[0].holder == "乙"


def test_same_reviewed_object_changes_name_and_version_once() -> None:
    text = "人物：甲\n（甲拿起手机。）\n（甲摔碎智能手机。）"
    review = analyze_continuity(text).review.model_copy(
        update={"decisions": (Decision(left="p2.1", right="p3.1", decision="same"),)}
    )
    pack = build_asset_pack(text, review=review)
    camera = build_camera_plan(analyze_pipeline(text, pack=pack).plan)
    p = build_blocking_plan(camera, pack=pack)
    assert p.frames[0].props[0].card_id == "prop.p2.1.v1"
    assert len(p.frames[-1].props) == 1 and p.frames[-1].props[0].card_id == "prop.p2.1.v2"
    assert p.frames[-1].props[0].condition == "damaged" and p.frames[-1].props[0].holder is None
    _check(p)


def test_no_delivery_to_one_person_from_a_plural_recipient() -> None:
    p = build_blocking_plan("人物：甲、乙、丙\n（甲拿起钥匙。）\n（甲把钥匙递给乙和丙。）")
    assert "unresolved_prop" in _codes(p) and p.frames[-1].props[0].holder == "甲"


def test_gaze_at_handheld_item_is_not_gaze_at_self() -> None:
    combined = build_blocking_plan("甲：等一下。\n（甲拿起手机。）\n（甲看向手机。）", strict=True)
    # The original insert takes precedence in a merged shot. Never cut it just
    # to turn the second action into a POV, or flag the actor looking at an item.
    assert combined.camera.shots[-1].angle == "俯拍" and not _codes(combined)
    assert combined.frames[-1].rig.start == combined.frames[-2].rig.start
    p = build_blocking_plan(
        "甲：等一下。\n（甲拿起手机。）\n甲：有新消息。\n（甲看向手机。）", strict=True
    )
    last = p.frames[-1]
    assert p.camera.shots[-1].angle == "主观"
    assert last.rig.aim_end == last.actors[0].gaze_point != last.actors[0].end
    assert last.rig.start == last.actors[0].end and not _codes(p)


def test_group_gaze_does_not_claim_a_single_target() -> None:
    p = build_blocking_plan("人物：甲、乙、丙\n（甲看向乙、丙。）")
    assert p.frames[0].actors[0].gaze is None and "missing_target" in _codes(p)


def test_camera_relative_turn_tracks_the_actual_rig() -> None:
    p = build_blocking_plan("甲：早。\n乙：好久不见。\n甲（转身，背对镜头）：再见。")
    f = p.frames[-1]
    a = _actor(f, "甲")
    assert a.facing == bearing(f.rig.end, a.end)
    assert _actor(p.frames[1], "甲").gaze == "乙"


def test_actor_pins_cannot_create_a_person() -> None:
    text = "人物：甲、乙\n（甲站在窗边。）"
    for name in ("乙", "姓名未登记"):
        opts = BlockingOptions(actors=(ActorMark(name=name, scene=1, point=_pt(400, 400)),))
        with pytest.raises(ValueError):
            build_blocking_plan(text, options=opts)
    opts = BlockingOptions(actors=(ActorMark(name="甲", scene=1, point=_pt(400, 400)),))
    p = build_blocking_plan(text, options=opts)
    assert "position_conflict" in _codes(p) and p.frames[0].actors[0].start == _pt(400, 400)
    with pytest.raises(ValueError):
        build_blocking_plan(
            text, options=BlockingOptions(cameras=(CameraMark(shot_id=2, start=_pt(300, 400)),))
        )


@pytest.mark.parametrize("n", [0, -1, True, 1.0, 18])
def test_shot_and_fragment_are_positive_and_bound(keys: BlockingPlan, n: Any) -> None:
    with pytest.raises(ValueError):
        keys.trace_shot(n)
    with pytest.raises(ValueError):
        blocking_svg(keys, 7, step=n)


@pytest.mark.parametrize(
    "opts",
    [
        {"preferred_side": 0},
        {"preferred_side": True},
        {"clearance": False},
        {"clearance": 201},
        {"clearance": 0},
        {"clearance": 65.0},
        {"revision": 1},
        {"cameras": [{"shot_id": 0, "start": {"x": 5, "y": 1}}]},
        {"actors": [{"scene": 1, "name": " ", "point": {"x": 0, "y": 4}}]},
    ],
)
def test_layout_rejects_bad_options(opts: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        BlockingOptions.model_validate(opts)


def test_duplicate_marks() -> None:
    camera = CameraMark(shot_id=1, start=_pt(200, 100))
    actor = ActorMark(scene=1, name="甲", point=_pt(200, 100))
    with pytest.raises(ValueError):
        BlockingOptions(cameras=(camera, camera))
    with pytest.raises(ValueError):
        BlockingOptions(actors=(actor, actor))


@pytest.mark.parametrize(
    "case",
    [
        "digest",
        "camera",
        "option",
        "cast",
        "events",
        "span",
        "line",
        "t",
        "time",
        "end",
        "scene",
        "pose",
        "start",
        "via",
        "missing",
        "duplicate",
        "order",
        "axis",
        "rig",
        "heading",
        "issues",
        "prop",
        "sound",
        "holder",
        "extra",
    ],
)
def test_replay_rejects_corruption(keys: BlockingPlan, case: str) -> None:
    obj = keys.model_dump(mode="json", exclude_none=True)
    frames = obj["frames"]
    f = frames[5]
    match case:
        case "digest":
            obj["camera_digest"] = "0" * 64
        case "camera":
            obj["camera"]["shots"][1]["reasons"][0] = "不应有此改动。"
        case "option":
            obj["options"]["clearance"] = 66
        case "cast":
            obj["cast"][0]["names"].append("龙套")
        case "events":
            frames[0]["events"][0]["actor"] = "程舟"
        case "span":
            frames[0]["events"][0]["span"][0] += 1
        case "line":
            f["line_id"] += 1
        case "t":
            f["timing_id"] = 1
        case "time":
            f["start_ms"] += 1
        case "end":
            frames[-1]["end_ms"] += 1
        case "scene":
            f["scene"] = 2
        case "pose":
            f["actors"][0]["pose_in"] = "跪姿"
        case "start":
            f["actors"][0]["start"]["x"] += 1
        case "via":
            frames[2]["actors"][1]["via"][0]["event"] = 999
        case "missing":
            del frames[5]
        case "duplicate":
            f["actors"].append(f["actors"][0])
        case "order":
            f["rig"]["order_end"].reverse()
        case "axis":
            f["rig"]["axis"] = ["甲", "乙"]
        case "rig":
            frames[7]["rig"]["start"]["x"] += 2
        case "heading":
            f["rig"]["heading_end"] = 359
        case "issues":
            f["issues"] = [{"code": "axis_cross", "severity": "error"}]
        case "prop":
            frames[6]["props"][0]["point"]["y"] += 12
        case "sound":
            obj["camera"]["shots"][4]["speaker"] = "乙"
        case "holder":
            frames[7]["props"][0]["holder"] = "值班员"
        case "extra":
            obj["trusted"] = True
    with pytest.raises(ValidationError):
        BlockingPlan.model_validate(obj)


def test_upstream_arguments_and_strict_overbudget(rain_script: str) -> None:
    timing = build_timing_plan(rain_script, options=TimingOptions(target_ms=1000))
    a = build_blocking_plan(timing)
    assert a == build_blocking_plan(build_camera_plan(timing)) and not timing.feasible
    with pytest.raises(ValueError, match="超预算"):
        build_blocking_plan(timing, strict=True)
    with pytest.raises(ValueError):
        build_blocking_plan(timing, engine_options=EngineOptions())
    with pytest.raises(ValueError):
        build_blocking_plan(rain_script, original=rain_script)
    assert "上游提示" in blocking_markdown(a)


def test_cast_data_replay_and_external_verification(keys: BlockingPlan) -> None:
    for row in [
        CastLine(scene=3, source_line=3, names=("甲",)),
        CastLine(scene=1, source_line=4, names=("甲",)),
        CastLine(scene=1, source_line=2, names=("甲",)),
    ]:
        with pytest.raises(ValueError):
            roster(keys.camera, (row,), None)
    bad = keys.cast[0].model_copy(update={"names": ("甲",)})
    raw = keys.model_dump(mode="json")
    raw["cast"] = [bad.model_dump(mode="json")]
    raw["context_digest"] = _context(keys.options, (bad,), None)
    plan = BlockingPlan.model_validate(raw)
    with pytest.raises(ValueError, match="出场表"):
        plan.verify_source(read_script(Path(__file__).parent / "fixtures" / "blocking.md"))


def test_wrong_pack_and_no_cross_scene_carry() -> None:
    text = "内 房间 日\n人物：甲、乙\n（甲拿起手机。）\n外 路口 夜\n（乙离开房间。）"
    pack = build_asset_pack(text)
    with pytest.raises(ValueError):
        build_blocking_plan(text, pack=pack)
    p = build_blocking_plan(build_timing_plan(analyze_pipeline(text, pack=pack).plan), pack=pack)
    assert p.frames[0].props[0].card_id and not p.frames[1].props
    assert not any(a.name == "甲" for a in p.frames[1].actors)
    with pytest.raises(ValueError):
        build_blocking_plan(p.camera, pack=build_asset_pack("乙：再见。"))
    _check(p)


def test_svg_is_local_text_and_shot_specific(keys: BlockingPlan) -> None:
    first = blocking_svg(keys, 7, step=1)
    second = blocking_svg(keys, 7)
    assert first != second and second == blocking_svg(keys, 7, step=2)
    assert "钥匙 / 程舟" in first and "钥匙 / 林晓" in second
    assert "02 程舟" in blocking_svg(keys, 15)
    for i in range(1, len(keys.camera.shots) + 1):
        diagram = blocking_svg(keys, i)
        doc = fromstring(diagram)
        assert all(
            e.tag.rsplit("}", 1)[-1]
            in (
                "svg",
                "title",
                "desc",
                "g",
                "defs",
                "pattern",
                "marker",
                "path",
                "rect",
                "text",
                "circle",
            )
            for e in doc.iter()
        )
        assert not any(
            key.lower().startswith(("on", "href")) for e in doc.iter() for key in e.attrib
        )
    p = build_blocking_plan("内 <script>alert(1)</script> 夜\n甲：你好。")
    assert "<script>" not in blocking_svg(p, 1) and "<script>" not in blocking_markdown(p)
    assert "&lt;script&gt;" in blocking_svg(p, 1)
    assert "对话轴" in blocking_svg(keys, 6) and "交接" in blocking_markdown(keys)


def test_unattributed_subtitles_remain_unlocated(tmp_path: Path) -> None:
    path = tmp_path / "line.srt"
    path.write_text("1\n00:00:00,000 --> 00:00:01,000\n甲走进房间，拿起手机。\n", encoding="utf-8")
    doc = read_document(path)
    p = build_blocking_plan(doc.text, source_map=doc.mapping)
    assert (
        not p.frames[0].actors
        and not p.frames[0].props
        and p.camera.trace_shot(1)[0].origin.cue == 1
    )
    assert "无已定位人物" in blocking_markdown(p)


@settings(max_examples=28, deadline=None)
@given(
    st.lists(
        st.sampled_from(
            [
                "甲：你好。",
                "乙：是谁？",
                "（甲坐下。）",
                "（乙起身。）",
                "（甲走向门口。）",
                "（乙离开房间。）",
                "（乙推门而入。）",
                "（甲看向乙。）",
                "（甲拿起手机。）",
                "（甲把手机递给乙。）",
                "（乙把手机放在桌上。）",
                "甲（电话里）：喂。",
                "乙内心OS：好。",
            ]
        ),
        min_size=1,
        max_size=12,
    ),
    st.sampled_from(["dense", "sparse", "auto"]),
)
def test_replay_does_not_retime_or_rewrite(rows: list[str], density: str) -> None:
    text = "内 室 日\n人物：甲、乙\n" + "\n".join(rows)
    cam = build_camera_plan(
        text, options=CameraOptions(density=density), timing_options=TimingOptions(segment_ms=4000)
    )
    snapshot = cam.model_dump_json()
    a = build_blocking_plan(cam, original=text)
    assert cam.model_dump_json() == snapshot and a == build_blocking_plan(cam, original=text)
    _check(a)
