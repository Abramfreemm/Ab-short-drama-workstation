from types import MappingProxyType

import pytest

from jiang_theatre.asset_pack.prompts import render_prompts


@pytest.mark.parametrize(
    ("kind", "tags", "prose", "avoid"),
    [
        ("character", ("front view", "side view", "back view"), "三视图", "inconsistent identity"),
        ("look", ("full-body", "head to toe"), "全身", "cropped feet"),
        ("scene", ("no people", "wide shot"), "无人物", "people"),
        ("prop", ("white background", "no hands"), "白底", "hands"),
    ],
)
def test_sparse_cards_keep_their_composition_without_inventing_traits(
    kind: str, tags: tuple[str, ...], prose: str, avoid: str
) -> None:
    positive, natural, negative = render_prompts(kind, "青禾", {}, style="都市电影感")
    assert all(tag in positive for tag in tags)
    assert len(positive.split(", ")) >= 5
    assert prose in natural and natural.endswith("。")
    assert {"text", "watermark", avoid} <= set(negative.split(", "))
    for prompt in (positive, natural, negative):
        assert prompt.strip() and "\n" not in prompt
        assert not any(word in prompt for word in ("{", "}", "未知", "待定", "None", "亚洲", "岁"))
    if kind in ("character", "look"):
        assert "consistent identity" in positive and "身份一致" in natural
        assert "no text" in positive and "姓名" in natural
        assert not any(word in positive for word in ("male", "Asian", "young", "years old"))
        assert not any(word in natural for word in ("青年", "女性", "男性", "鹅蛋脸", "黑发"))
    elif kind == "prop":
        assert "metal" not in positive and "材质" not in natural
    else:
        assert "daytime" not in positive and "室内" not in natural


def test_look_keeps_identity_and_current_state_in_stable_order() -> None:
    traits = {
        "face": "鹅蛋脸",
        "build": "身材高挑",
        "distinctive": "左眉尾有一道浅疤",
        "age": "28岁",
        "look": "黑色风衣",
        "makeup": "淡妆",
        "hair": "高马尾",
        "injury": "左手受伤",
    }
    actual = render_prompts("look", "林晚", MappingProxyType(traits), style="都市电影感")
    reverse = dict(reversed(traits.items()))
    assert render_prompts("look", "林晚", reverse, style="urban_cine") == actual
    tags, natural, _ = actual
    for term in (
        "林晚",
        "oval face",
        "左眉尾有一道浅疤",
        "28",
        "black trench coat",
        "high ponytail",
    ):
        assert term in tags
    assert all(value in natural for value in traits.values())
    assert "林晚" in natural and "28岁岁" not in natural
    identity = render_prompts("character", "林晚", {"face": "鹅蛋脸"}, style="urban_cine")
    assert "oval face" in identity[0] and "鹅蛋脸" in identity[1]
    assert "风衣" not in identity[1] and "三视图" not in natural


@pytest.mark.parametrize(
    ("period", "tag", "phrase"),
    [
        ("晨", "morning", "清晨"),
        ("日", "daytime", "白天"),
        ("黄昏", "dusk", "黄昏"),
        ("夜", "night", "夜"),
    ],
)
def test_scene_separates_time_weather_and_layout(period: str, tag: str, phrase: str) -> None:
    traits = {
        "location": "南桥站",
        "interior": "外景",
        "time": period,
        "weather": "雨",
        "layout": "左侧有一排木质长椅，右侧立着一座老式站钟",
        "furniture": "一排木质长椅",
    }
    tags, natural, _ = render_prompts("scene", "南桥站", traits, style="hk_retro")
    assert all(term in tags for term in (tag, "rain", "exterior", "Hong Kong"))
    assert all(term in natural for term in (phrase, "雨", "外景", "港", traits["layout"]))
    for text in (tags, natural):
        assert text.count("南桥站") == text.count("一排木质长椅") == 1
    indoor = render_prompts(
        "scene", "候车室", {"interior": "内景", "furniture": "藤椅"}, style="hk_retro"
    )
    assert "interior" in indoor[0] and "藤椅" in indoor[1]
    assert "rain" not in indoor[0].split(", ")


def test_prop_uses_only_the_current_condition_and_literal_details() -> None:
    traits = {
        "material": "金属",
        "color": "黑色",
        "size": "长约十厘米",
        "shape": "圆形",
        "detail": "刻有龙纹",
    }
    for value, zh, other in (("damaged", "损坏", "restored"), ("restored", "已修复", "damaged")):
        tags, natural, _ = render_prompts(
            "prop", "怀表", {**traits, "condition": value}, style="cel_comic"
        )
        assert value in tags and other not in tags
        assert zh in natural and ("已修复" if value == "damaged" else "损坏") not in natural
        assert all(
            word in tags for word in ("pocket watch", "metal", "black", "round", "cel-shaded")
        )
        assert all(word in natural for word in (*traits.values(), "怀表"))
    plain = render_prompts("prop", "怀表", {}, style="cel_comic")
    for unknown in ("", "  ", "unknown", "未明确", "unspecified", "consumed"):
        assert render_prompts("prop", "怀表", {"condition": unknown}, style="cel_comic") == plain
    assert "intact" not in plain[0] and "完好" not in plain[1]


def test_color_does_not_imply_material_or_condition() -> None:
    tags, natural, _ = render_prompts("prop", "戒指", {"color": "金色"}, style="都市电影感")
    assert "gold-colored" in tags.split(", ") and "gold" not in tags.split(", ")
    assert "金色" in natural and "材质" not in natural and "损坏" not in natural


def test_unlisted_weather_and_explicit_recovery_are_not_reinterpreted() -> None:
    tags, natural, _ = render_prompts("scene", "北桥", {"weather": "冻雨"}, style="都市电影感")
    assert "冻雨" in tags and "冻雨" in natural
    tags, natural, _ = render_prompts(
        "look", "甲", {"age": "23", "injury": "痊愈"}, style="都市电影感"
    )
    assert "23 years old" in tags and "fully healed" in tags and "injured" not in tags
    assert "23岁" in natural and "痊愈" in natural and "受伤" not in natural


def test_unspecified_fields_are_not_prompt_placeholders() -> None:
    empty = render_prompts("look", "甲", {}, style="guofeng_dark")
    facts = {"age": "不详", "face": "未知", "hair": "  ", "injury": "Unknown", "extra": "c1.2"}
    assert render_prompts("look", "甲", facts, style="guofeng_dark") == empty
    assert "ink" in empty[0] and "国风" in empty[1]


def test_custom_style_and_manual_additions_are_literal_in_both_positive_tracks() -> None:
    additions = ("领口别银杏叶胸针", "边缘用暖光勾勒")
    tags, natural, negative = render_prompts(
        "look", "甲", {}, style="纸雕拼贴", additions=additions
    )
    for positive in (tags, natural):
        assert "纸雕拼贴" in positive
        assert positive.index(additions[0]) < positive.index(additions[1])
    assert not any(value in negative for value in additions)
    assert "urban" not in tags and "都市电影感" not in natural


@pytest.mark.parametrize(("kind", "style"), [("item", "urban_cine"), ("look", "   ")])
def test_reject_invalid_kind_or_blank_style(kind: str, style: str) -> None:
    with pytest.raises(ValueError):
        render_prompts(kind, "甲", {}, style=style)
