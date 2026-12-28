"""4E facts are local words, not a rendering preset, projection or voice track."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre.illumination.plan import build_lighting_plan
from jiang_theatre.models import EngineOptions
from jiang_theatre.soundscape.contracts import SoundEdit, SoundOptions
from jiang_theatre.soundscape.plan import build_sound_plan
from jiang_theatre.visual.evidence import StyleCue, extract_visual_cues


def _words(script: str) -> list[tuple[str, str]]:
    return [(c.excerpt, c.kind) for c in extract_visual_cues(build_sound_plan(script))]


def test_visual_fixture_uses_original_fields_and_heading_line_not_first_frame(
    fixtures_dir: Path,
) -> None:
    script = (fixtures_dir / "visual.md").read_text(encoding="utf-8")
    sound = build_sound_plan(script)
    cues = extract_visual_cues(sound)
    assert [(c.scene, c.source_line, c.frame_id, c.excerpt, c.kind) for c in cues] == [
        (1, 2, None, "上海", "region"),
        (1, 2, None, "1998年", "era"),
        (1, 5, 2, "白衬衫", "color"),
        (1, 5, 2, "木质", "material"),
        (1, 8, 5, "黄铜", "material"),
        (2, 13, None, "上海", "region"),
        (2, 15, 10, "蓝色外套", "color"),
    ]
    beats = sound.acting.grade.lighting.book.base.blocking.camera.timing.beats
    rows = {r.line_id: r for u in beats.units for r in u.lines}
    for c in cues:
        scene = beats.scenes[c.scene - 1]
        if c.field == "header":
            assert c.line_id is c.frame_id is None and c.source_line == scene.source_line
            raw = scene.header
        else:
            assert c.field == "text" and c.line_id in scene.line_ids and c.frame_id is not None
            row = rows[c.line_id]
            assert c.source_line == row.source_line and row.kind == "action"
            assert sound.frame(c.frame_id).line_id == c.line_id
            raw = row.text
        assert raw[slice(*c.span)] == c.excerpt


def test_retained_empty_and_inline_headings_have_their_own_coordinates() -> None:
    sound = build_sound_plan(
        "第1集 内 民国时期 上海茶楼 夜\n\n第2场 外景 广州 1998年 日\n"
        "外 江南 水乡 晨\n△她走在桥上。\n第2集\n内 香港 餐厅 夜\n△她坐下。"
    )
    cues = extract_visual_cues(sound)
    assert [(c.scene, c.source_line, c.excerpt) for c in cues] == [
        (1, 1, "民国时期"),
        (1, 1, "上海"),
        (2, 3, "广州"),
        (2, 3, "1998年"),
        (3, 4, "江南"),
        (4, 7, "香港"),
    ]
    assert all(c.frame_id is None and c.line_id is None and c.field == "header" for c in cues)
    assert [c.span for c in cues[:2]] == [(2, 6), (7, 9)]


def test_cinema_location_is_not_a_film_within_the_scene() -> None:
    assert _words("内 上海电影院 1998年 夜\n△银幕上是黑白画面。") == [
        ("上海", "region"),
        ("1998年", "era"),
    ]


def test_repeat_episode_numbers_join_by_body_id_not_frame_order() -> None:
    sound = build_sound_plan(
        "第1集\n内 上海 夜\n△她拿起黄铜钥匙。\n第2集\n外 江南 日\n△白衬衫。\n"
        "第1集\n外 香港 夜\n△蓝色工作服。"
    )
    cues = extract_visual_cues(sound)
    assert [(c.scene, c.excerpt) for c in cues] == [
        (1, "上海"),
        (1, "黄铜"),
        (2, "江南"),
        (2, "白衬衫"),
        (3, "香港"),
        (3, "蓝色工作服"),
    ]
    for cue in cues:
        if cue.frame_id is not None:
            f = sound.frame(cue.frame_id)
            assert (cue.line_id, cue.source_line) == (f.line_id, f.source_line)
            assert f.text[slice(*cue.span)] == cue.excerpt


def test_fixture_material_next_to_color_and_costume_phrases(
    rain_script: str, fixtures_dir: Path
) -> None:
    assert _words(rain_script) == [("冷灰色", "color"), ("大理石", "material")]
    station = (fixtures_dir / "continuity.md").read_text(encoding="utf-8")
    assert _words(station) == [("白衬衫", "color"), ("黑色风衣", "color")]
    assert _words("△1998年，上海。她穿蓝色工作服，拿着红色丝绸和黄铜钥匙，靠在木质柜台旁。") == [
        ("1998年", "era"),
        ("上海", "region"),
        ("蓝色工作服", "color"),
        ("红色", "color"),
        ("丝绸", "material"),
        ("黄铜", "material"),
        ("木质", "material"),
    ]


def test_explicit_modes_are_ordered_facts_not_persistent_state() -> None:
    script = (
        "内 上海照相馆 夜 黑白画面\n△画面为真人实拍，画面为黑白，画面转为彩色。\n"
        "甲（画面为二维动画）：画面为黑白。\n△她走出去。\n△画面为三维动画。黑白画面。黑白画面。"
    )
    assert [
        (c.source_line, c.field, c.excerpt, c.kind)
        for c in extract_visual_cues(build_sound_plan(script))
    ] == [
        (1, "header", "上海", "region"),
        (1, "header", "黑白画面", "monochrome"),
        (2, "text", "画面为真人实拍", "live"),
        (2, "text", "画面为黑白", "monochrome"),
        (2, "text", "画面转为彩色", "full_color"),
        (3, "emotion", "画面为二维动画", "cel"),
        (5, "text", "画面为三维动画", "cg"),
        (5, "text", "黑白画面", "monochrome"),
        (5, "text", "黑白画面", "monochrome"),
    ]


def test_english_preserves_case_and_word_boundaries() -> None:
    script = (
        "INT. SHANGHAI, 1998 - NIGHT\n△The frame turns monochrome. The scene switches to full color.\n"
        "△The frame is live action. The frame is 2D animation. The scene is 3D animation.\n"
        "△She wears a WHITE shirt. A brass key lies on a wooden table beside RED silk.\n"
        "ALICE (wearing blue overalls): Go to Hong Kong.\n△Shanghaied. Brassy. Silky. Redwood."
    )
    assert _words(script) == [
        ("SHANGHAI", "region"),
        ("1998", "era"),
        ("The frame turns monochrome", "monochrome"),
        ("The scene switches to full color", "full_color"),
        ("The frame is live action", "live"),
        ("The frame is 2D animation", "cel"),
        ("The scene is 3D animation", "cg"),
        ("WHITE shirt", "color"),
        ("brass", "material"),
        ("wooden", "material"),
        ("RED", "color"),
        ("silk", "material"),
        ("blue overalls", "color"),
    ]


def test_intrinsic_colors_survive_illumination_and_an_inset_in_the_same_sentence() -> None:
    assert _words(
        "△红色灯光打在白衬衫上。冷白色的光照亮蓝色外套。蓝色工作服旁的电视里闪过黑白画面。\n"
        "△A red light falls on a blue dress. The frame is black and white."
    ) == [
        ("白衬衫", "color"),
        ("蓝色外套", "color"),
        ("蓝色工作服", "color"),
        ("blue dress", "color"),
        ("The frame is black and white", "monochrome"),
    ]


@pytest.mark.parametrize(
    "script",
    [
        "甲：画面为黑白，我穿白衬衫。\n乙：1998年我在上海买了红色丝绸。",
        "甲（电话里，白衬衫）：好。\n乙（内心OS，画面为黑白）：喂。\n丙（VO，白衬衫）：好。",
        "甲（电话，红色）：喂。\n乙（广播中，黄铜）：喂。\n△电话那头，甲身穿白衬衫。",
        "ALICE (on the phone, white shirt): Hello.\nBOB (V.O., blue coat): Red silk.",
        "△并非黑白画面。她没有穿白衬衫。未出现蓝色工作服。不要用黄铜。没有红色。",
        "△若有黄铜。假如她穿白衬衫。她准备穿蓝色外套。画面为三维动画吗？也许是上海。",
        "△如果"
        + "风" * 350
        + "画面为黑白。她没有"
        + "风" * 350
        + "穿白衬衫。红色"
        + "风" * 350
        + "？",
        "△他提到民国时期。他说是在上海。她记得是1998年。墙上写着香港。她复述红色。",
        "△他指着‘红色’。她念道：『白衬衫』。「画面为黑白」。她写下“民国时期的上海”。",
        "△She said he wore a white shirt. If she wears blue overalls, the frame turns monochrome.",
        "△Not a black and white frame. It isn't red. No brass key. Maybe silk. She wouldn't wear blue.",
        "△A frame without color. The frame could turn monochrome. He recalls Shanghai. Is it red?",
        "△电视屏幕上是黑白画面。照片里的画面为二维动画。投影显示画面为黑白。屏幕里画面转为彩色。",
        "△电影正在放映，画面为黑白。片中放映的是三维动画画面。黑白画面出现在电视上。",
        "△墙上照片里他穿白衬衫。视频中出现红色丝绸。手机上显示1998年的上海。",
        "△The TV shows a black and white frame. On the screen the scene is live action. A photo of Shanghai.",
        "△In the movie the frame turns monochrome. The projected image is 3D animation.",
        "△她身穿黑白相间的衣服。画面为黑白相间的条纹衬衫。画面为黑白照片。画面为彩色雨伞。",
        "△白纸黑字。黑白分明。彩色铅笔。画面中摆着二维动画海报。三维动画教学。真人实拍教程。",
        "△暖色台灯亮起。冷白色的灯光洒下来。红色霓虹灯亮起。灯光变为蓝色。灯光把墙照成红色。",
        "△A red desk lamp glows. The light turns blue. White light shines. A blue glow.",
        "△她穿旗袍，走在复古的街道上。民国风格的茶馆。江南风情。她喜欢上海风格。",
        "△她强调红色。重音：黄铜。建议画面为黑白。台词：上海。\n甲（转述红色）：好。",
        "内 ‘上海’ 夜\n△The frame 'is actually' turns monochrome. The silkiness remains.",
        "△非黑白画面。画面为黑白 相间的外套。画面为黑白色衬衫。画面为‘红’黑白。",
        "△录影带里画面为真人实拍。黑白画面显示在监视器里。电视上放映彩色画面。",
        "△灯光转成红色。蓝色的探照灯。暖黄色吊灯。红色的LED灯闪烁。光线呈暖黄色。",
        "△她走上海边。他走上海堤。他拿出上海地图。她拿起1998年的旧报纸。",
        "△There is a black and white frame on the table. She wears a black-and-white jacket.",
        "△她拿着编号1998的钥匙。编号是1998。He has 1998 keys. He has a 1998 newspaper.",
    ],
)
def test_exclude_nonlocal_nonasserted_inset_and_inferred_words(script: str) -> None:
    assert _words(script) == []


def test_quotes_across_dialogue_and_action_reset_at_scene_boundary() -> None:
    script = (
        "内 客厅 夜\n甲：她说“\n乙（白衬衫）：好。\n△画面为黑白。\n甲：走。”\n"
        "△黄铜。‘木质。\n外 广州 晨\n乙（蓝色工作服）：好。\n△“白衬衫”旁是红色丝绸。"
    )
    assert [(c.source_line, c.excerpt) for c in extract_visual_cues(build_sound_plan(script))] == [
        (6, "黄铜"),
        (7, "广州"),
        (8, "蓝色工作服"),
        (9, "红色"),
        (9, "丝绸"),
    ]


def test_unicode_spans_once_per_parenthetical_and_split_phrase_follows_last_character() -> None:
    text = "🚉" * 127 + "蓝色工作服" + "风" * 121 + "丝绸"
    script = "甲（白衬衫，黄铜）：" + "我是红色。" * 20 + "\n△" + text
    sound = build_sound_plan(
        build_lighting_plan(script, engine_options=EngineOptions(max_dialogue_chars=24))
    )
    before = sound.model_dump_json()
    cues = extract_visual_cues(sound)
    assert cues == extract_visual_cues(sound) and before == sound.model_dump_json()
    assert [(c.field, c.source_line, c.line_id, c.span) for c in cues] == [
        ("emotion", 1, 1, (0, 3)),
        ("emotion", 1, 1, (4, 6)),
        ("text", 2, 2, (127, 132)),
        ("text", 2, 2, (253, 255)),
    ]
    assert sound.frames[-2].span[1] < 132 and sound.frames[-1].span[0] > 127
    assert [c.frame_id for c in cues] == [1, 1, len(sound.frames), len(sound.frames)]
    for c in cues:
        raw = text if c.field == "text" else "白衬衫，黄铜"
        assert raw[slice(*c.span)] == c.excerpt


def test_style_user_reasons_and_spoken_stress_are_never_evidence() -> None:
    plan = build_sound_plan(
        build_lighting_plan(
            "内 客厅 夜\n甲：红色。\n△黄铜钥匙。",
            engine_options=EngineOptions(style="民国时期上海黑白画面"),
        )
    )
    revised = plan.retune(
        SoundOptions(
            expected_context=plan.input_digest,
            edits=(SoundEdit(frame_id=1, stress=(0, 2), reason="强调画面为三维动画"),),
        )
    )
    assert revised.frames != plan.frames
    assert extract_visual_cues(revised) == extract_visual_cues(plan)
    assert [c.excerpt for c in extract_visual_cues(plan)] == ["黄铜"]


def test_limit_is_inclusive_across_header_and_body_and_never_silently_truncates() -> None:
    plan = build_sound_plan("内 上海 夜\n△" + "红色" * 19_999)
    cues = extract_visual_cues(plan)
    assert len(cues) == 20_000 and cues[-1].span == (39_996, 39_998)
    over = build_sound_plan("内 上海 夜\n△" + "红色" * 20_000)
    with pytest.raises(ValueError, match="20000"):
        extract_visual_cues(over)


def test_strict_frozen_model_and_header_body_binding() -> None:
    header = StyleCue(
        scene=1, source_line=2, field="header", span=(2, 4), excerpt="上海", kind="region"
    )
    assert header == StyleCue.model_validate_json(header.model_dump_json(exclude_none=True))
    invalid: list[dict[str, object]] = [
        {"scene": False},
        {"scene": "1"},
        {"source_line": 0},
        {"source_line": True},
        {"line_id": 1},
        {"frame_id": 1},
        {"line_id": 1, "frame_id": 1},
        {"field": "title"},
        {"field": "text"},
        {"field": "emotion", "frame_id": 1},
        {"field": "text", "line_id": 1},
        {"field": "text", "line_id": "1", "frame_id": 1},
        {"field": "text", "line_id": 1, "frame_id": True},
        {"span": (False, 2)},
        {"span": (0, 2.0)},
        {"span": (0, 0)},
        {"span": (0, 1)},
        {"span": (4, 2)},
        {"excerpt": ""},
        {"excerpt": "  "},
        {"excerpt": b"xx"},
        {"kind": "style"},
        {"kind": "color"},
        {"excerpt": "伪词"},
        {"extra": 1},
    ]
    for patch in invalid:
        with pytest.raises(ValidationError):
            StyleCue.model_validate({**header.model_dump(), **patch})
    with pytest.raises(ValidationError):
        header.excerpt = "广州"
