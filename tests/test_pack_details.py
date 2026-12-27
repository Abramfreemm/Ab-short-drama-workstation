import pytest

from jiang_theatre.asset_pack.details import character_details, prop_details, scene_details


def _prop(text: str, word: str = "手机", *, last: bool = False) -> dict[str, str]:
    start = text.rindex(word) if last else text.index(word)
    return prop_details(text, start, start + len(word))


def test_character_requires_a_literal_subject_and_keeps_local_descriptions() -> None:
    text = "（林晚，二十八岁，长着一张鹅蛋脸，身材高挑，左眼角有一颗泪痣。小陈国字脸，体格健壮。）"
    assert character_details(text, "林晚") == {
        "face": "鹅蛋脸",
        "build": "身材高挑",
        "distinctive": "左眼角有一颗泪痣",
    }
    assert character_details(text, "小陈") == {"face": "国字脸", "build": "体格健壮"}
    assert not character_details(text, "林")
    assert not character_details(text, "")
    assert character_details("林+晚的脸型圆润。", "林+晚") == {"face": "脸型圆润"}


def test_speaker_directions_end_at_a_subject_or_sentence_change() -> None:
    text = "（身穿白衬衫，瓜子脸，身形清瘦，小陈眉心有颗红痣。鼻梁高挺。）"
    assert not character_details(text, "林晚")
    assert character_details(text, "林晚", speaker=True) == {
        "face": "瓜子脸",
        "build": "身形清瘦",
    }
    assert character_details(text, "小陈") == {"distinctive": "眉心有颗红痣"}
    assert character_details("林晚脸型方正，左手受伤，身穿黑色外套。", "林晚") == {
        "face": "脸型方正"
    }


@pytest.mark.parametrize(
    "text",
    [
        "林晚看向身材高挑的周衍，左眼角有一颗痣。",
        "林晚的妹妹瓜子脸，身形纤细。",
        "林晚和周衍，身材高挑。",
        "林晚身材高挑的朋友来了。",
        "林晚举起手机，圆脸，眉心有痣。",
        "周衍盯着林晚，身材魁梧。",
        "林晚没有黑痣，身形清瘦。",
        "林晚脸色发白，左脸受伤，穿着白衬衫。",
        "林晚左脸有一道刀疤，右手腕流血。",
        "林晚今年二十八岁，身穿白衬衫。",
        "林晚不是瓜子脸。",
        "林晚身材高挑吗？",
        "假如灯亮了，林晚身材高挑。",
        "小陈说：“林晚，瓜子脸，身材高挑。”",
        "林晚身材高挑的剪影仿佛在向她招手。",
    ],
)
def test_character_rejects_non_portraits_and_subject_drift(text: str) -> None:
    assert not character_details(text, "林晚")


@pytest.mark.parametrize(
    ("text", "word", "expected"),
    [
        ("林晚拿起一部黑色金属手机", "手机", {"color": "黑色", "material": "金属"}),
        ("小陈取出一把长约十厘米的银色钥匙", "钥匙", {"size": "长约十厘米", "color": "银色"}),
        ("一枚圆形玉佩", "玉佩", {"shape": "圆形"}),
        (
            "（她握着一枚直径2.5厘米的椭圆形玉佩。）",
            "玉佩",
            {"size": "直径2.5厘米", "shape": "椭圆形"},
        ),
        ("拿起一把刻有龙纹的黄铜钥匙。", "钥匙", {"detail": "刻有龙纹", "material": "黄铜"}),
        ("银色戒指上刻着花纹。", "戒指", {"color": "银色", "detail": "上刻着花纹"}),
        ("小陈接过一把不锈钢钥匙。", "钥匙", {"material": "不锈钢"}),
    ],
)
def test_prop_modifiers_are_verbatim(text: str, word: str, expected: dict[str, str]) -> None:
    assert _prop(text, word) == expected
    assert all(0 < len(value) <= 100 and value in text for value in expected.values())


def test_prop_offsets_disambiguate_objects_and_do_not_leak_across_quotes() -> None:
    text = "（🚉。林晚拿起一部黑色金属手机和一把银色钥匙，周衍接过另一部白色手机。）"
    assert _prop(text) == {"color": "黑色", "material": "金属"}
    assert _prop(text, "钥匙") == {"color": "银色"}
    assert _prop(text, last=True) == {"color": "白色"}
    text = "「她拿起一部黑色手机。她又取出一把银色钥匙。」林晚拿起一部白色手机。"
    assert not _prop(text)
    assert not _prop(text, "钥匙")
    assert _prop(text, last=True) == {"color": "白色"}
    assert not _prop("拿起黑色金属钥匙和手机。")
    assert not _prop("林晚拿起手机，钥匙上刻着花纹。")
    assert not _prop("林晚拿起黑色的包里的手机。")


@pytest.mark.parametrize(
    "text",
    [
        "林晚没拿起一部黑色手机。",
        "林晚并非拿起一部黑色手机。",
        "林晚没拿起银色钥匙、黑色手机。",
        "她拿起一部像木质玩具的黑色手机。",
        "林晚喊：“小心！黑色手机。",
        "林晚打算拿起一部黑色手机。",
        "如果灯亮了，林晚拿起一部黑色手机。",
        "林晚拿起一部黑色手机的话，怎么办？",
        "小陈：“她拿起一部黑色手机。”",
        '林晚喊："小心！黑色手机。"',
        "她拿起一部黑色手机壳。",
        "一部黑色手机在笑。",
        "林晚拿起一部黑色白色手机。",
    ],
)
def test_prop_rejects_ambiguous_or_inactive_events(text: str) -> None:
    assert not _prop(text)


def test_invalid_prop_offsets_are_not_python_negative_slices() -> None:
    for start, end in [(-2, 4), (0, 0), (2, 1), (2, 5)]:
        assert not prop_details("黑色手机", start, end)


def test_scene_layout_keeps_the_contiguous_static_clauses_only() -> None:
    text = "（站台左侧有一排木质长椅，右侧立着一座老式站钟。林晚坐在长椅上。）"
    assert scene_details(text) == {
        "layout": "站台左侧有一排木质长椅，右侧立着一座老式站钟",
        "furniture": "一排木质长椅",
    }
    assert scene_details("林晚走进房间，窗边摆着一张木桌，周衍拿起手机。") == {
        "layout": "窗边摆着一张木桌",
        "furniture": "一张木桌",
    }
    assert scene_details("地面铺着大理石，一张圆桌摆在客厅中央。") == {
        "layout": "地面铺着大理石，一张圆桌摆在客厅中央",
        "furniture": "一张圆桌",
    }
    text = "，".join(["站台左侧有一排木质长椅"] * 20)
    for value in scene_details(text).values():
        assert 0 < len(value) <= 100 and value in text


@pytest.mark.parametrize(
    "text",
    [
        "林晚坐在木质长椅上，周衍靠着老式站钟。",
        "长桌两侧坐满股东。",
        "站台左侧有一排木质长椅在叹气。",
        "站钟像老人一样弯下腰。",
        "林晚搬来一把木椅，放在房间中央。",
        "林晚手里有一把木椅。",
        "站台左侧没有长椅。",
        "如果停电，右侧有一座站钟。",
        "他说，右侧有一座站钟。",
        "‘右侧有一座站钟。’",
        "站台左侧有一排木质长椅？",
    ],
)
def test_scene_does_not_promote_speech_actions_or_metaphors(text: str) -> None:
    assert not scene_details(text)


def test_oversized_lines_are_declined_without_truncating_away_qualifiers() -> None:
    text = "如果" + "甲" * 100_000 + "，林晚鹅蛋脸，拿起一部黑色手机，右侧有一座站钟。"
    assert not character_details(text, "林晚")
    assert not _prop(text)
    assert not scene_details(text)
