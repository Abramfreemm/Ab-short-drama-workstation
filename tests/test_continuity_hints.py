import pytest

from jiang_theatre.continuity.hints import explicit_pairs, space_variant, title_surname
from jiang_theatre.parser import parse_script


@pytest.mark.parametrize(
    ("heading", "place", "weather"),
    [
        ("外 站台 夜 雨", "站台", "雨"),
        ("外 站台 日 晴", "站台", "晴"),
        ("外 站台 夜（雨天）", "站台", "雨"),
        ("外 站台（夜，雨天）", "站台", "雨"),
        ("外 站台 夜（天气：小雨）", "站台", "雨"),
        ("外夜市 夜", "夜市", None),
        ("场景：外滩 夜", "外滩", None),
        ("第一场：外景 站台·黄昏·大雾", "站台", "雾"),
        ("1-2 夜 外 站台（雪）", "站台", "雪"),
        ("场景：车站（东门） 夜", "车站（东门）", None),
        ("外站台 夜", "站台", None),
        ("EXT. STATION - NIGHT (RAIN)", "STATION", "雨"),
        ("INT./EXT. MAIN STATION - DAWN (heavy snow)", "MAIN STATION", "雪"),
        ("EXT. NIGHT MARKET - DAY", "NIGHT MARKET", None),
        ("EXT. RAIN FOREST - DAY", "RAIN FOREST", None),
        ("EXT. MOUNT SNOW - NIGHT (RAIN)", "MOUNT SNOW", "雨"),
        ("INT. COFFEE SHOP - NIGHT", "COFFEE SHOP", None),
        ("第3场", "未标注场景", None),
    ],
)
def test_heading_fields(heading: str, place: str, weather: str | None) -> None:
    scene = parse_script(f"第1集\n\n{heading}\n甲：下雨了！").scenes[0]
    assert space_variant(scene) == (place, weather, 3 if weather else None)


@pytest.mark.parametrize("place", ["雨花台", "夜市", "雪山", "日月潭", "晨光路", "雾都", "晴川阁"])
def test_recover_original_place_even_with_legacy_parser_loss(place: str) -> None:
    scene = parse_script(f"外 {place} 夜").scenes[0]
    assert space_variant(scene) == (place, None, None)
    legacy = scene.model_copy(update={"location": place[1:]})
    assert space_variant(legacy) == (place, None, None)


def test_header_precedes_action_and_evidence_uses_canonical_lines() -> None:
    scenes = parse_script(
        "第1集\r\n外 站台 日 晴\r\n△窗外大雨倾盆。\r\n外 站台 夜\r\n"
        "人物：林晚\r\n林晚：晴天。\r\n\r\n（暴雨敲窗。）\r\n△浓雾散去。"
    ).scenes
    assert [space_variant(s) for s in scenes] == [("站台", "晴", 2), ("站台", "雨", 8)]


@pytest.mark.parametrize(
    ("action", "weather"),
    [
        ("△天上下起了小雨。", "雨"),
        ("（雨声渐大。）", "雨"),
        ("△林晚在雪中奔跑。", "雪"),
        ("△阳光明媚。", "晴"),
        ("△浓雾笼罩站台。", "雾"),
        ("Rain falls.", "雨"),
        ("△小雨把雨伞收好，走过雨花台。", None),
        ("△林晚在雪山脚下等车。", None),
        ("△并没有下雨。", None),
        ("△林晚放下雨伞。", None),
        ("△林晚轻声说：“大雨来了。”", None),
        ("△明天可能下大雪。", None),
        ("A train arrives.", None),
    ],
)
def test_opening_without_heading(action: str, weather: str | None) -> None:
    scene = parse_script(f"第1集\n甲：下雪了！\n\n{action}").scenes[0]
    assert space_variant(scene) == ("未标注场景", weather, 4 if weather else None)


def test_dialogue_and_voice_are_not_weather_evidence() -> None:
    scene = parse_script(
        "外 站台 夜\n林晚（暴雨中）：外面下大雨。\n林晚内心OS：明天会下雪吗？"
    ).scenes[0]
    assert space_variant(scene) == ("站台", None, None)


def test_aliases_in_source_order_with_boundaries() -> None:
    text = (
        "△林晚又名林小姐。\r\n林晚（别名：林总）\n"
        "周衍：林晚就是周太太；林晚，化名阿宁。\n人物：欧阳宁 (别名: ‘小宁’)"
    )
    assert list(explicit_pairs(text)) == [
        ("林晚", "林小姐"),
        ("林晚", "林总"),
        ("林晚", "周太太"),
        ("林晚", "阿宁"),
        ("欧阳宁", "小宁"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "林晚\n又名阿宁",
        "林晚，化名\n阿宁",
        "林晚（林总）与周太太擦肩而过。",
        "人物：林晚、林小姐、林总、周太太",
        "林晚：周太太，您好！",
        "林晚就是周太太吗？",
        "林晚就是不想走。",
        "林晚：就是周太太！",
        "如果林晚就是周太太。",
        "林晚又叫周总进来。",
        "林晚就是周太太的女儿。",
        "林晚不是周太太。",
        "林晚又名林晚。",
    ],
)
def test_no_weak_or_cross_line_aliases(text: str) -> None:
    assert list(explicit_pairs(text)) == []


@pytest.mark.parametrize(
    ("name", "surname"),
    [
        ("林小姐", "林"),
        ("林总", "林"),
        ("周太太", "周"),
        ("欧阳先生", "欧阳"),
        ("上官女士", "上官"),
        (" 司马教授 ", "司马"),
        ("林晚", None),
        ("保安", None),
        ("林晚小姐", None),
        ("太太", None),
        ("总经理", None),
        ("副总", None),
        ("大小姐", None),
        ("Ms. Lin", None),
        ("", None),
    ],
)
def test_explicit_title_only(name: str, surname: str | None) -> None:
    assert title_surname(name) == surname
