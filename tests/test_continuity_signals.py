import pytest

from jiang_theatre.continuity.signals import character_signals, prop_signals

_NAMES = ("林", "林晚", "林小姐", "周", "周衍", "保安")


def _prop(
    text: str, word: str = "手机", speaker: str | None = None
) -> list[tuple[str, str, str | None]]:
    start = text.index(word)
    return list(prop_signals(text, start, start + len(word), _NAMES, speaker))


def test_character_descriptions_keep_the_local_subject_and_source_order() -> None:
    text = "（林晚身穿白衬衫，左手受伤。周衍（28岁）换上黑色风衣，林小姐伤势已痊愈。）"
    assert list(character_signals(text, _NAMES)) == [
        ("林晚", "look", "白衬衫"),
        ("林晚", "injury", "左手受伤"),
        ("周衍", "age", "28岁"),
        ("周衍", "look", "黑色风衣"),
        ("林小姐", "injury", "痊愈"),
    ]


def test_clothes_hair_and_makeup_are_separate_facts() -> None:
    assert list(character_signals("（林晚身穿白衬衫，化着淡妆，扎起马尾。）", _NAMES)) == [
        ("林晚", "look", "白衬衫"),
        ("林晚", "makeup", "淡妆"),
        ("林晚", "hair", "马尾"),
    ]
    assert list(character_signals("扎着高马尾，周衍化了浓妆", _NAMES, "林晚")) == [
        ("林晚", "hair", "高马尾"),
        ("周衍", "makeup", "浓妆"),
    ]
    assert list(character_signals("（林晚未化淡妆，周衍想扎起马尾。）", _NAMES)) == []


def test_directions_use_only_a_known_speaker_and_yield_to_an_explicit_name() -> None:
    text = "现年28岁，穿着一件白衬衫，周衍右臂骨折"
    assert list(character_signals(text, _NAMES, "林晚")) == [
        ("林晚", "age", "28岁"),
        ("林晚", "look", "白衬衫"),
        ("周衍", "injury", "右臂骨折"),
    ]
    assert list(character_signals("低声，左手受伤", _NAMES, "林晚")) == [
        ("林晚", "injury", "左手受伤")
    ]
    assert _prop("拿起手机", speaker="林晚") == [("holder", "林晚", None)]
    assert _prop("周衍接过手机", speaker="林晚") == [("holder", "周衍", None)]
    assert _prop("把手机递给周衍", speaker="林晚") == [("holder", "周衍", "林晚")]
    for speaker in (None, "陌生人"):
        assert list(character_signals("身穿白衬衫，左手受伤", _NAMES, speaker)) == []
        assert _prop("拿起手机", speaker=speaker) == []


@pytest.mark.parametrize(
    ("text", "word", "expected"),
    [
        ("（林晚拿起手机。）", "手机", ("holder", "林晚", None)),
        ("（林小姐将手机递给周衍。）", "手机", ("holder", "周衍", "林小姐")),
        ("（周衍接过手机。）", "手机", ("holder", "周衍", None)),
        ("（周衍摔碎手机。）", "手机", ("condition", "damaged", None)),
        ("（周衍修好手机。）", "手机", ("condition", "restored", None)),
        ("（周衍撕毁合同。）", "合同", ("condition", "damaged", None)),
        ("（周衍喝光药水。）", "药水", ("condition", "consumed", None)),
        ("林晚从包里掏出手机", "手机", ("holder", "林晚", None)),
        ("林晚把合同撕碎了", "合同", ("condition", "damaged", None)),
        ("手机被周衍修好了", "手机", ("condition", "restored", None)),
        ("林晚从周衍手中接过手机", "手机", ("holder", "林晚", "周衍")),
    ],
)
def test_prop_changes(text: str, word: str, expected: tuple[str, str, str | None]) -> None:
    assert _prop(text, word) == [expected]


@pytest.mark.parametrize("separator", ["，", ",", "；", "。", "。）\n（"])
def test_prop_changes_are_specific_to_the_exact_occurrence(separator: str) -> None:
    text = f"（🚉。林晚拿起一部手机{separator}周衍拿起另一部手机。）"
    first, second = text.index("手机"), text.rindex("手机")
    assert list(prop_signals(text, first, first + 2, _NAMES)) == [("holder", "林晚", None)]
    assert list(prop_signals(text, second, second + 2, _NAMES)) == [("holder", "周衍", None)]
    text = "（林晚将手机交给周衍，保安摔碎手机。）"
    assert _prop(text) == [("holder", "周衍", "林晚")]
    second = text.rindex("手机")
    assert list(prop_signals(text, second, second + 2, _NAMES)) == [("condition", "damaged", None)]


@pytest.mark.parametrize(
    "marker",
    ["未", "没有", "不曾", "否认", "计划", "准备", "想", "打算", "试图", "差点", "可能", "并非"],
)
def test_non_events_do_not_change_state(marker: str) -> None:
    assert list(character_signals(f"（林晚{marker}身穿白衬衫，左手受伤。）", _NAMES)) == []
    assert _prop(f"（林晚{marker}拿起手机。）") == []
    assert _prop(f"（周衍{marker}把手机递给林晚。）") == []
    assert _prop(f"（周衍{marker}摔碎手机。）") == []


@pytest.mark.parametrize(
    "text",
    [
        "（林晚左手受伤，周衍拿起手机？）",
        "（如果林晚左手受伤，周衍摔碎手机。）",
        "（林晚左手受伤的话，周衍拿起手机。）",
        "（林晚看向左手受伤的周衍，陌生人拿起手机。）",
        "（林晚的朋友身穿白衬衫，保安看见周衍拿起手机。）",
        "（林晚看向周衍，左手受伤。林晚把手机交给周衍的助手。）",
        "（林晚拿起手机壳，周衍的伤尚未痊愈。）",
        "（林晚想起28岁那年，手机没有被修好。）",
        "（林晚看着保安，拿起手机。）",
    ],
)
def test_no_inference_from_mentions_or_hypotheses(text: str) -> None:
    assert list(character_signals(text, _NAMES, "林晚")) == []
    assert _prop(text, speaker="林晚") == []


def test_negative_clause_does_not_hide_a_different_explicit_action() -> None:
    text = "（林晚没有拿起手机，周衍接过手机。林晚尚未痊愈，周衍左手受伤。）"
    assert _prop(text) == []
    start = text.rindex("手机")
    assert list(prop_signals(text, start, start + 2, _NAMES)) == [("holder", "周衍", None)]
    assert list(character_signals(text, _NAMES)) == [("周衍", "injury", "左手受伤")]
    assert list(character_signals("林晚好了。周衍的伤口已经愈合了。", _NAMES)) == [
        ("周衍", "injury", "痊愈")
    ]


def test_literal_names_and_unusable_spans() -> None:
    names = ("林", "林+", "林+晚")
    assert list(character_signals("林+晚左手受伤", names)) == [("林+晚", "injury", "左手受伤")]
    text = "林+晚拿起手机"
    assert list(prop_signals(text, 5, 7, names)) == [("holder", "林+晚", None)]
    for start, end in ((-1, 2), (0, 0), (6, 5), (5, 8)):
        assert list(prop_signals(text, start, end, names)) == []
    huge = "如果" + "甲" * 50_000 + "，林晚拿起手机。"
    assert _prop(huge) == []
