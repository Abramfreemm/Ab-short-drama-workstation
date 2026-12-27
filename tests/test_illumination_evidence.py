"""Field-relative lighting evidence, before any allocation to shots or pieces."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre.beats import build_beat_plan
from jiang_theatre.illumination.evidence import Evidence, extract_evidence
from jiang_theatre.models import ContractModel
from jiang_theatre.parser import parse_script


def _read(script: str) -> tuple[Evidence, ...]:
    plan = build_beat_plan(parse_script(script))
    before = plan.model_dump_json()
    found = extract_evidence(plan)
    assert isinstance(found, tuple)
    assert found == extract_evidence(plan) and before == plan.model_dump_json()
    assert list(found) == sorted(found, key=lambda e: (e.source_line, e.span[0]))
    lines = {r.line_id: r for u in plan.units for r in u.lines}
    for e in found:
        scene = plan.scenes[e.scene - 1]
        if e.line_id is None:
            assert e.field == "header" and scene.source_line == e.source_line
            text = scene.header
        else:
            assert e.line_id in scene.line_ids
            row = lines[e.line_id]
            assert row.source_line == e.source_line and row.voice != "vo"
            if e.field == "emotion":
                assert row.emotion
                text = row.emotion
            else:
                assert row.kind == "action" and e.field == "text"
                text = row.text
        assert text[slice(*e.span)] == e.excerpt
    return found


def _facts(script: str) -> list[tuple[str, str, str | None]]:
    return [(e.kind, e.value, e.source) for e in _read(script)]


def test_rain_night_explicit_weather_headlights_and_visible_projection(rain_script: str) -> None:
    found = _read(rain_script)
    assert [(e.scene, e.kind, e.value) for e in found if e.field == "header"] == [
        (1, "place", "内"),
        (1, "time", "夜"),
        (2, "place", "外"),
        (2, "time", "夜"),
        (3, "place", "内"),
        (3, "time", "日"),
    ]
    assert [(e.source_line, e.kind, e.value, e.source) for e in found if e.field != "header"] == [
        (3, "weather", "雨", None),
        (13, "source", "headlights", "headlights"),
        (13, "switch", "on", "headlights"),
        (25, "source", "screen", "screen"),
    ]
    assert [e.excerpt for e in found if e.source_line in (3, 13, 25)] == [
        "暴雨敲窗",
        "远处车灯亮起",
        "远处车灯亮起",
        "投影上是一张张转账截图",
    ]


def test_platform_and_return_the_key_have_only_explicit_headers(fixtures_dir: Path) -> None:
    station = _read((fixtures_dir / "continuity.md").read_text(encoding="utf-8"))
    assert [(e.source_line, e.value) for e in station] == [
        (2, "外"),
        (2, "日"),
        (2, "晴"),
        (8, "外"),
        (8, "夜"),
        (8, "雨"),
        (14, "外"),
        (14, "日"),
        (14, "晴"),
    ]
    key = _read((fixtures_dir / "blocking.md").read_text(encoding="utf-8"))
    assert [(e.source_line, e.value) for e in key] == [(2, "内"), (2, "夜"), (20, "外"), (20, "晨")]
    assert all(e.field == "header" for e in station + key)


def test_heading_tokens_not_location_substrings_or_legacy_defaults() -> None:
    text = (
        "第1场 内景 夜市 雨夜\n第2场 外景 日月潭 傍晚 薄雾\n"
        "1-3：日内 手术室\n第4场 外滩 晨光街\n第5场 阳光花园\n"
        "INT. STATION - DAWN / OVERCAST\nEXT. PIER - NIGHT, THUNDERSTORM\n"
        "INT./EXT. CAR - DUSK\n△她拿起钥匙。"
    )
    assert [(e.scene, e.value) for e in _read(text)] == [
        (1, "内"),
        (1, "雨"),
        (1, "夜"),
        (2, "外"),
        (2, "黄昏"),
        (2, "雾"),
        (3, "日"),
        (3, "内"),
        (6, "内"),
        (6, "晨"),
        (6, "阴"),
        (7, "外"),
        (7, "夜"),
        (7, "雷雨"),
        (8, "黄昏"),
    ]
    assert not _read("△她走过去。")


def test_local_direction_only_and_quote_stack_reset_per_scene() -> None:
    text = (
        "甲（打开台灯）：车站的灯都灭了，窗外在下雨。\n"
        "甲（画外音，打开手电筒）：来电了。\n乙（电话里，打开顶灯）：停电。\n"
        "广播（灯光闪烁）：停电。\nBOB (on the phone, switches on a lamp): It's raining.\n"
        "甲：“屋里。\n乙（关灯）：回来。\n△蜡烛亮起。\n△关掉台灯。”右侧的蜡烛亮起。\n"
        "△‘车灯亮起。\n外 门口 夜\n△门外车灯亮起。"
    )
    assert [(e.source_line, e.field, e.kind, e.value) for e in _read(text)] == [
        (1, "emotion", "source", "lamp"),
        (1, "emotion", "switch", "on"),
        (9, "text", "source", "candle"),
        (9, "text", "switch", "on"),
        (9, "text", "side", "右"),
        (11, "header", "place", "外"),
        (11, "header", "time", "夜"),
        (12, "text", "source", "headlights"),
        (12, "text", "switch", "on"),
    ]


def test_non_events_not_promoted_to_live_cues_even_across_long_sentences() -> None:
    gap = "风" * 700
    text = (
        f"△如果{gap}停电，打开蜡烛。她没有{gap}打开台灯。车灯亮起{gap}？\n"
        "△他准备开灯。她正要关灯。假设暴雨敲窗。她回忆起灯光闪烁。\n"
        "△他计划打开台灯。她梦见下雪。电视里下起大雨。她提到停电。\n"
        "△他说道：“你吹灭蜡烛。”明天将要下雨。天气预报：暴雨。\n"
        "△She plans to switch on a desk lamp. If it rains, the lights go out. "
        "They didn't turn on the lamp. He imagines a blackout. She recalls the power outage."
    )
    assert not _read(text)


def test_objects_phone_calls_and_human_directions_do_not_light_the_scene() -> None:
    text = (
        "△她走到窗边，打开窗户，走过路灯，拿起手机，掏出手电筒。\n"
        "△他离开台灯，打开灯罩，去买蜡烛。她打开手机，按下录音键。\n"
        "△左手冰冷，右手握着暖水袋。她的左脸受伤，左侧放着一盏台灯。\n"
        "△屏幕上贴着贴纸。手机来电，来电显示陌生号码。手机亮起的是来电提醒。\n"
        "△她拿起雨伞，雨鞋上有泥，衣服被雨水打湿。\n"
        "△He holds a flashlight. She walks past a streetlight. There is a lamp on the table."
    )
    found = _read(text)
    assert [(e.kind, e.value) for e in found] == [("source", "screen"), ("switch", "on")]


def test_complete_switch_spans_distinguish_fixture_blackout_and_power() -> None:
    text = (
        "△左侧的暖色台灯亮起。停电。来电。右侧的蜡烛亮起。"
        "他关掉台灯。门外车灯亮起。一片漆黑。手电筒亮起。"
        "他把顶灯关掉。灯全灭。断电了。恢复供电。灯光恢复。黑场。"
    )
    found = _read(text)
    assert [(e.kind, e.value, e.source) for e in found] == [
        ("source", "lamp", "lamp"),
        ("switch", "on", "lamp"),
        ("side", "左", "lamp"),
        ("color", "暖", "lamp"),
        ("power", "off", None),
        ("power", "on", None),
        ("source", "candle", "candle"),
        ("switch", "on", "candle"),
        ("side", "右", "candle"),
        ("switch", "off", "lamp"),
        ("source", "headlights", "headlights"),
        ("switch", "on", "headlights"),
        ("blackout", "on", None),
        ("source", "flashlight", "flashlight"),
        ("switch", "on", "flashlight"),
        ("switch", "off", "ceiling"),
        ("blackout", "on", None),
        ("power", "off", None),
        ("power", "on", None),
        ("power", "on", None),
        ("blackout", "on", None),
    ]
    assert {e.excerpt for e in found[:4]} == {"左侧的暖色台灯亮起"}
    assert [e.excerpt for e in found if e.kind == "switch" and e.value == "off"] == [
        "关掉台灯",
        "把顶灯关掉",
    ]


def test_darkness_is_not_the_same_as_power_or_a_camera_direction() -> None:
    text = (
        "△断电，伸手不见五指。应急灯亮起。画面左侧的暖色台灯亮起。"
        "他关上窗户。日光灯亮了。手机来电，手机来电显示父亲的名字。"
    )
    assert _facts(text) == [
        ("power", "off", None),
        ("blackout", "on", None),
        ("source", "practical", "practical"),
        ("switch", "on", "practical"),
        ("source", "lamp", "lamp"),
        ("switch", "on", "lamp"),
        ("color", "暖", "lamp"),
        ("source", "ceiling", "ceiling"),
        ("switch", "on", "ceiling"),
    ]


def test_lamp_verb_scope_and_conjunctions() -> None:
    text = "△她左手打开台灯并关掉顶灯，右手点燃蜡烛。路灯全灭。霓虹灯闪烁。开灯。关灯。"
    assert [(e.excerpt, e.value, e.source) for e in _read(text) if e.kind != "source"] == [
        ("打开台灯", "on", "lamp"),
        ("关掉顶灯", "off", "ceiling"),
        ("点燃蜡烛", "on", "candle"),
        ("路灯全灭", "off", "street"),
        ("霓虹灯闪烁", "flicker", "neon"),
        ("开灯", "on", "practical"),
        ("关灯", "off", "practical"),
    ]


def test_light_motion_and_weather_do_not_depend_on_shot_allocation() -> None:
    text = (
        "△阳光从左侧照进来。天光从头顶洒下。窗光从正前方射入。月光从身后照来。"
        "路灯发出冷白色的光。火光映亮她的脸。投影上是一张张转账截图。\n"
        "△下起了大雪。浓雾弥漫。雷雨交加。天气晴朗。乌云密布。"
    )
    found = _read(text)
    assert [e.value for e in found if e.kind == "source"] == [
        "sun",
        "sky",
        "window",
        "moon",
        "street",
        "fire",
        "screen",
    ]
    assert [(e.value, e.source) for e in found if e.kind in ("side", "color")] == [
        ("左", "sun"),
        ("顶", "sky"),
        ("前", "window"),
        ("后", "moon"),
        ("冷", "street"),
    ]
    assert [e.value for e in found if e.kind == "weather"] == ["雪", "雾", "雷雨", "晴", "阴"]


def test_english_switches_and_attribution() -> None:
    text = (
        "△She switches on the warm desk lamp. He turns the lamp off. Headlights flicker. "
        "Moonlight streams from the left. It is raining. The power goes out. "
        "The power comes back on."
    )
    assert _facts(text) == [
        ("source", "lamp", "lamp"),
        ("switch", "on", "lamp"),
        ("color", "暖", "lamp"),
        ("switch", "off", "lamp"),
        ("source", "headlights", "headlights"),
        ("switch", "flicker", "headlights"),
        ("source", "moon", "moon"),
        ("side", "左", "moon"),
        ("weather", "雨", None),
        ("power", "off", None),
        ("power", "on", None),
    ]


def test_displayed_weather_and_lamps_are_not_physical_cues() -> None:
    assert _facts("△屏幕上是左侧的暖色台灯亮起，大雨倾盆。照片里车灯亮起。") == [
        ("source", "screen", "screen"),
    ]
    assert not _read("△小雨收起雨伞，手里握着一把手电筒。她要开灯。她以为会停电。")


def test_time_transition_and_english_complete_darkness() -> None:
    text = "△夜幕降临。所有灯都灭了。他打开手机手电筒。All the lights go out."
    assert _facts(text) == [
        ("time", "夜", None),
        ("blackout", "on", None),
        ("source", "flashlight", "flashlight"),
        ("switch", "on", "flashlight"),
        ("blackout", "on", None),
    ]


def test_repeated_words_never_relocated_to_first_occurrence_or_truncated() -> None:
    phrase = "打开台灯，关掉台灯。"
    text = "△" + "风" * 253 + phrase * 200
    found = [e for e in _read(text) if e.kind == "switch"]
    assert [e.span[0] for e in found] == [
        253 + i * len(phrase) + d for i in range(200) for d in (0, 5)
    ]
    assert [e.excerpt for e in found] == ["打开台灯", "关掉台灯"] * 200


def test_model_strict_coordinates_vocabulary_and_source_binding() -> None:
    e = Evidence(
        scene=1,
        source_line=3,
        line_id=2,
        field="emotion",
        span=(0, 4),
        excerpt="打开台灯",
        kind="switch",
        value="on",
        source="lamp",
    )
    assert isinstance(e, ContractModel)
    assert Evidence.model_validate_json(e.model_dump_json(exclude_none=True)) == e
    invalid: list[dict[str, object]] = [
        {"scene": True},
        {"line_id": "2"},
        {"line_id": None},
        {"field": "header"},
        {"source_line": 0},
        {"span": (False, 4)},
        {"span": (0, "4")},
        {"span": (-1, 3)},
        {"span": (0, 0)},
        {"span": (3, 1)},
        {"span": (0, 2)},
        {"excerpt": ""},
        {"value": "offf"},
        {"source": None},
        {"kind": "source", "value": "ceiling"},
        {"kind": "power"},
        {"kind": "blackout", "value": "off", "source": None},
        {"source": "torch"},
        {"value": b"on"},
        {"part": 2},
    ]
    for patch in invalid:
        with pytest.raises(ValidationError):
            Evidence.model_validate({**e.model_dump(), **patch})
