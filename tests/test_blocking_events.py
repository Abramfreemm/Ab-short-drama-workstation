"""Stage events belong to a source field and one 3B piece, not a camera shot."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre.blocking.events import StageEvent, scan_events
from jiang_theatre.camera import CameraOptions, CameraPlan, build_camera_plan
from jiang_theatre.models import ContractModel
from jiang_theatre.security import read_script
from jiang_theatre.timing import TimingOptions


def _events(camera: CameraPlan, names: dict[int, tuple[str, ...]]) -> list[StageEvent]:
    result = scan_events(camera, names)
    assert list(result) == [s.shot_id for s in camera.timing.shots]
    rows = {row.line_id: row for unit in camera.timing.beats.units for row in unit.lines}
    for slot in camera.timing.shots:
        events = result[slot.shot_id]
        assert isinstance(events, tuple)
        owners = {(p.line_id, p.part): p for p in slot.pieces}
        assert list(events) == sorted(events, key=lambda e: (e.line_id, e.part, e.span[0]))
        for event in events:
            row = rows[event.line_id]
            piece = owners[event.line_id, event.part]
            assert event.source_line == row.source_line == piece.source_line
            start, end = event.span
            if event.field == "emotion":
                assert row.kind == "dialogue" and row.emotion and piece.part == 1
                text = row.emotion
            else:
                assert row.kind == "action" and piece.span[0] <= start < end <= piece.span[1]
                text = row.text
            assert event.excerpt == text[start:end]
    return [event for events in result.values() for event in events]


def _hits(
    text: str, names: tuple[str, ...] = ("甲", "乙", "丙")
) -> list[tuple[str, str | None, str | None, str | None]]:
    return [
        (e.kind, e.actor, e.target, e.prop) for e in _events(build_camera_plan(text), {1: names})
    ]


def test_original_timing_slots_empty_coverage_and_stable_replay(fixtures_dir: Path) -> None:
    camera = build_camera_plan(
        read_script(fixtures_dir / "camera.md"), options=CameraOptions(density="sparse")
    )
    before = camera.model_dump_json()
    names = {1: ("程舟", "林晓"), 2: ("林晓",)}
    indexed = scan_events(camera, names)
    assert len(indexed) > len(camera.shots) and any(not v for v in indexed.values())
    assert [(e.source_line, e.kind, e.actor, e.target, e.prop) for e in _events(camera, names)] == [
        (9, "take", "程舟", None, "钥匙"),
        (9, "place", "程舟", "栏杆", "钥匙"),
        (10, "gaze", "林晓", "钥匙", None),
        (13, "turn", "程舟", None, None),
        (13, "move", "程舟", "岸边", None),
        (13, "move", "程舟", "路口", None),
    ]
    assert indexed == scan_events(
        build_camera_plan(camera.timing, options=CameraOptions(density="dense")), names
    )
    assert before == camera.model_dump_json() and names == {1: ("程舟", "林晓"), 2: ("林晓",)}


def test_rain_night_posture_entry_and_damage_do_not_use_dialogue(rain_script: str) -> None:
    camera = build_camera_plan(rain_script)
    events = _events(camera, {s: ("周美云", "周衍", "林晚") for s in (1, 2, 3)})
    assert [
        (e.source_line, e.field, e.kind, e.actor, e.target, e.prop)
        for e in events
        if e.source_line <= 14
    ] == [
        (3, "text", "pose", "林晚", "跪姿", None),
        (3, "text", "take", "林晚", None, "离婚协议"),
        (8, "emotion", "pose", "林晚", "站立", None),
        (8, "emotion", "damage", "林晚", None, "协议"),
        (10, "text", "turn", "周美云", None, None),
        (11, "emotion", "enter", "周衍", None, None),
        (13, "text", "enter", "林晚", None, None),
        (14, "text", "take", "林晚", None, "手机"),
    ]
    assert any(e.kind == "turn" and e.target == "背面" for e in events)
    assert any(e.kind == "place" and e.prop == "文件" and e.source_line == 27 for e in events)
    assert {e.source_line for e in events}.isdisjoint({4, 6, 16, 18, 26, 28, 29})


def test_marks_turns_poses_and_scene_boundaries() -> None:
    assert _hits("△甲在左侧，乙在右侧。甲站在窗边，向右移动，转向乙。乙看向桌上的钥匙。") == [
        ("move", "甲", "左侧", None),
        ("move", "乙", "右侧", None),
        ("move", "甲", "窗边", None),
        ("pose", "甲", "站立", None),
        ("move", "甲", "右", None),
        ("turn", "甲", "乙", None),
        ("gaze", "乙", "钥匙", None),
    ]
    assert _hits("△甲走向窗边，来到桌边，坐下，起身，离开房间。甲再次走进，跪下，躺下，蹲下。") == [
        ("move", "甲", "窗边", None),
        ("move", "甲", "桌边", None),
        ("pose", "甲", "坐姿", None),
        ("pose", "甲", "站立", None),
        ("exit", "甲", None, None),
        ("enter", "甲", None, None),
        ("pose", "甲", "跪姿", None),
        ("pose", "甲", "躺姿", None),
        ("pose", "甲", "蹲姿", None),
    ]
    assert _hits("△甲走出电梯。乙从电梯里走出。丙冲出车站，追赶停在路口的客车。") == [
        ("enter", "甲", None, None),
        ("enter", "乙", None, None),
        ("move", "丙", None, None),
        ("move", "丙", "路口", None),
    ]


def test_literal_mentions_not_aliases_gaze_targets_or_sources(fixtures_dir: Path) -> None:
    camera = build_camera_plan(read_script(fixtures_dir / "continuity.md"))
    names = {1: ("林", "林晚"), 2: ("林", "周", "林小姐", "周衍"), 3: ("周衍", "林总")}
    assert [(e.actor, e.kind, e.target, e.prop) for e in _events(camera, names)] == [
        ("林晚", "take", None, "手机"),
        ("林小姐", "give", "周衍", "手机"),
        ("周衍", "damage", None, "手机"),
    ]
    assert _hits("△甲看向乙，转身。甲从乙手中接过手机，把手机放在桌上。乙摔碎手机。") == [
        ("gaze", "甲", "乙", None),
        ("turn", "甲", None, None),
        ("take", "甲", None, "手机"),
        ("place", "甲", "桌上", "手机"),
        ("damage", "乙", None, "手机"),
    ]
    assert _hits("△朝乙走去。看向乙。甲的助手坐下。乙看向甲。\n△走向窗边。") == [
        ("move", None, "乙", None),
        ("gaze", None, "乙", None),
        ("pose", None, "坐姿", None),
        ("gaze", "乙", "甲", None),
        ("move", None, "窗边", None),
    ]


def test_only_onsite_first_part_emotion_and_local_actor() -> None:
    text = (
        "内 大厅 日\n出场人物：甲、乙、丙\n甲（乙走向窗边，转身）："
        + "丙拿起手机。" * 50
        + "\n丙（画外音，走向门口）：甲离开。\n乙（电话里，拿起手机）：甲坐下。\n"
        "甲（看向乙）：甲走向窗边。\n甲（陌生人站起）：走！\n甲（把手机递给乙）：拿着。\n"
        "外 门口 夜\n△甲走进。"
    )
    camera = build_camera_plan(text, timing_options=TimingOptions(segment_ms=4000))
    assert len(camera.timing.segments) > 3
    events = _events(camera, {1: ("甲", "乙", "丙"), 2: ("乙",)})
    assert [(e.kind, e.actor, e.target) for e in events] == [
        ("move", "乙", "窗边"),
        ("turn", "乙", None),
        ("gaze", "甲", "乙"),
        ("pose", None, "站立"),
        ("give", "甲", "乙"),
        ("enter", None, None),
    ]
    assert [e.field for e in events] == ["emotion"] * 5 + ["text"]


def test_sentence_filter_survives_part_cuts_quoted_speech_and_scene_reset() -> None:
    long = "风" * 470
    text = (
        f"内 大厅 日\n△如果{long}甲拿起手机，乙离开。\n△甲没有{long}离开。\n△乙走向门口{long}？\n"
        f"甲：“{long}电话。\n乙（拿起车票）：签字。\n△乙走出房间。‘甲转身。’\n△{long}乙坐下。”甲站起。\n"
        "甲（拒绝拿起手机）：他要走。\n△乙准备站起。甲想把手机递给乙。\n△‘甲离开。\n外 门口 夜\n△乙起身。"
    )
    events = _events(build_camera_plan(text), {1: ("甲", "乙"), 2: ("乙",)})
    assert [(e.kind, e.actor, e.target) for e in events] == [
        ("pose", "甲", "站立"),
        ("pose", "乙", "站立"),
    ]


def test_number_and_identity_ambiguity_never_borrow_from_previous_shot() -> None:
    assert _hits("△甲拿起两部手机，放在桌面。甲拿起手机和手机。乙将它递给丙。\n△放在桌上。") == [
        ("take", "甲", None, None),
        ("place", "甲", "桌面", None),
        ("take", "甲", None, None),
        ("give", "乙", "丙", None),
        ("place", None, "桌上", None),
    ]
    assert _hits("△甲拿起手机壳。甲拿起离婚协议书。乙出示车票。丙接过文件夹。") == [
        ("take", "甲", None, "离婚协议书"),
        ("show", "乙", None, "车票"),
        ("take", "丙", None, "文件夹"),
    ]


def test_show_and_carry_require_a_real_unambiguous_object() -> None:
    assert _hits("△桌上放着手机。桌面有一把钥匙。文件在桌面。投影上是一张张转账截图。") == [
        ("show", None, "桌上", "手机"),
        ("show", None, "桌面", "钥匙"),
        ("show", None, "桌面", "文件"),
    ]
    assert _hits(
        "△甲拿起手机，把杯子放在桌上。甲拿起钥匙并将手机递给乙。甲转身把文件放在桌上。"
    ) == [
        ("take", "甲", None, "手机"),
        ("place", "甲", "桌上", None),
        ("take", "甲", None, "钥匙"),
        ("give", "甲", "乙", "手机"),
        ("turn", "甲", None, None),
        ("place", "甲", "桌上", "文件"),
    ]


def test_simple_english_preserves_surface_words_and_ascii_boundaries() -> None:
    text = (
        "△Alice enters, walks to the window, sits down, stands up and looks at Bob. "
        "Alice picks up a PHONE, hands it to Bob. Bob places the PHONE on the table. Bob exits.\n"
        "△Alice refuses to leave. Bob didn't pick up a key. If Alice enters, Bob leaves. Alex enters."
    )
    assert _hits(text, ("Alice", "Bob", "Al")) == [
        ("enter", "Alice", None, None),
        ("move", "Alice", "window", None),
        ("pose", "Alice", "坐姿", None),
        ("pose", "Alice", "站立", None),
        ("gaze", "Alice", "Bob", None),
        ("take", "Alice", None, "PHONE"),
        ("give", "Alice", "Bob", "PHONE"),
        ("place", "Bob", "table", "PHONE"),
        ("exit", "Bob", None, None),
        ("enter", None, None, None),
    ]


@pytest.mark.parametrize("start", [126, 127, 128, 129, 130])
def test_never_borrow_a_future_prop_or_split_verb(start: int) -> None:
    text = "风" * (start - 1) + "甲拿起手机" + "风" * (253 - start)
    camera = build_camera_plan("△" + text)
    first, second = camera.timing.iter_pieces()
    assert first.span[1] == second.span[0] and second.span[1] == 257
    events = _events(camera, {1: ("甲",)})
    if start < second.span[0]:
        assert events == []
    else:
        assert [(e.part, e.actor, e.prop) for e in events] == [(2, "甲", "手机")]
        assert "拿起手机" in events[0].excerpt


def test_split_fronted_prop_and_next_subject_are_not_borrowed() -> None:
    text = "风" * 126 + "甲把手机递给乙" + "风" * 124
    camera = build_camera_plan("△" + text)
    assert next(camera.timing.iter_pieces()).text.endswith("手")
    assert not _events(camera, {1: ("甲", "乙")})
    assert _hits("△甲走向窗边乙走向门口。甲转身乙看向丙。") == [
        ("move", "甲", "窗边", None),
        ("move", "乙", "门口", None),
        ("turn", "甲", None, None),
        ("gaze", "乙", "丙", None),
    ]


def test_dense_long_line_tracks_actual_occurrences_and_literal_longest_names() -> None:
    text = "林+晚看向林，林看向林+晚。" * 400
    camera = build_camera_plan("△" + text)
    events = _events(camera, {1: ("林", "林+晚")})
    assert len(events) == 800
    assert [(e.actor, e.target) for e in events] == [("林+晚", "林"), ("林", "林+晚")] * 400
    assert len({e.span for e in events}) == len(events)
    assert all(e.excerpt in ("林+晚看向林", "林看向林+晚") for e in events)
    assert len({e.part for e in events}) > 10


def test_strict_stage_event_contract_and_sparse_json() -> None:
    event = StageEvent(
        kind="turn", field="text", source_line=3, line_id=2, part=1, span=(0, 2), excerpt="转身"
    )
    assert isinstance(event, ContractModel)
    assert set(StageEvent.model_fields) == {
        "kind",
        "actor",
        "target",
        "prop",
        "field",
        "line_id",
        "source_line",
        "part",
        "span",
        "excerpt",
    }
    encoded = event.model_dump_json(exclude_none=True)
    assert (
        event
        == StageEvent.model_validate_json(encoded)
        == StageEvent.model_validate(json.loads(encoded))
    )
    invalid: list[dict[str, object]] = [
        {"kind": "motion"},
        {"kind": "pose", "target": "站起"},
        {"field": "header"},
        {"actor": 1},
        {"target": False},
        {"prop": b"key"},
        {"line_id": "1"},
        {"source_line": True},
        {"part": 0},
        {"part": False},
        {"field": "emotion", "part": 2},
        {"span": (False, 2)},
        {"span": (0, "2")},
        {"span": (-1, 1)},
        {"span": (0, 0)},
        {"span": (1, 2)},
        {"span": (0, 257), "excerpt": "风" * 257},
        {"scene": 1},
    ]
    for patch in invalid:
        with pytest.raises(ValidationError):
            StageEvent.model_validate({**event.model_dump(), **patch})
