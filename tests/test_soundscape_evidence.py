"""4D records only local sound words, in the coordinates of the original direction."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre.acting.contracts import ActingEdit, ActingOptions
from jiang_theatre.acting.plan import build_acting_plan
from jiang_theatre.illumination.plan import build_lighting_plan
from jiang_theatre.models import EngineOptions
from jiang_theatre.soundscape.evidence import SoundCue, extract_sound_cues


def test_sound_fixture_on_the_effective_cut(fixtures_dir: Path) -> None:
    script = (fixtures_dir / "sound.md").read_text(encoding="utf-8")
    cues = extract_sound_cues(build_acting_plan(script))
    assert [(c.frame_id, c.source_line, c.field, c.excerpt, c.kind) for c in cues] == [
        (1, 4, "text", "暴雨敲窗", "ambience"),
        (1, 4, "text", "脚步声", "effect"),
        (3, 6, "emotion", "停顿", "pause"),
        (4, 7, "text", "沉默", "silence"),
        (10, 11, "text", "手机铃声", "effect"),
        (12, 13, "emotion", "屏住呼吸", "breath"),
        (19, 21, "text", "汽笛声", "effect"),
    ]


def test_audible_does_not_require_visible(rain_script: str) -> None:
    cues = extract_sound_cues(build_acting_plan(rain_script))
    assert [(c.source_line, c.excerpt, c.kind, c.label) for c in cues] == [
        (3, "暴雨敲窗", "ambience", "雨声"),
        (10, "皮鞋声", "effect", "脚步声"),
        (13, "高跟鞋声", "effect", "脚步声"),
    ]


def test_one_cue_per_phrase_in_order_including_repeated_words() -> None:
    plan = build_acting_plan(
        "内 值班室 夜\n△风声，雨声，雷声。门外传来脚步声，脚步声渐近。\n"
        "△敲门声。手机铃声响起。门铃响了。\n"
        "甲（深吸一口气，停顿，叹气）：走廊一片寂静。\n"
        "△屋里一片寂静。四下无声，鸦雀无声。两人沉默，屏住呼吸，顿了顿。"
    )
    cues = extract_sound_cues(plan)
    assert [(c.excerpt, c.kind) for c in cues] == [
        ("风声", "ambience"),
        ("雨声", "ambience"),
        ("雷声", "ambience"),
        ("脚步声", "effect"),
        ("脚步声", "effect"),
        ("敲门声", "effect"),
        ("手机铃声", "effect"),
        ("门铃响了", "effect"),
        ("深吸一口气", "breath"),
        ("停顿", "pause"),
        ("叹气", "breath"),
        ("一片寂静", "silence"),
        ("无声", "silence"),
        ("鸦雀无声", "silence"),
        ("沉默", "silence"),
        ("屏住呼吸", "breath"),
        ("顿了顿", "pause"),
    ]
    assert [c.field for c in cues] == ["text"] * 8 + ["emotion"] * 3 + ["text"] * 6


def test_english_directions_keep_case_and_word_boundaries() -> None:
    plan = build_acting_plan(
        "INT. OFFICE - NIGHT\n△Rain patters on the window. FOOTSTEPS approach. A phone rings.\n"
        "ALICE (pauses, sighs): I heard footsteps.\n"
        "△Bob holds his breath. Silence. Alice gasps. She unpauses the timer."
    )
    assert [(c.excerpt, c.kind) for c in extract_sound_cues(plan)] == [
        ("Rain patters", "ambience"),
        ("FOOTSTEPS", "effect"),
        ("phone rings", "effect"),
        ("pauses", "pause"),
        ("sighs", "breath"),
        ("holds his breath", "breath"),
        ("Silence", "silence"),
        ("gasps", "breath"),
    ]


def test_audible_words_without_walking_or_weather_inference() -> None:
    plan = build_acting_plan(
        "△雨点敲打玻璃窗。她听到脚步，门口脚步响起。电话铃声响起。\n"
        "△她喘气，呼吸急促，轻叹一口气。两人一言不发。\n"
        "ALICE (holding her breath): Stop.\nBOB (beat): Okay.\n"
        "△Thunder rolls. The doorbell rings. The phone is ringing."
    )
    assert [c.excerpt for c in extract_sound_cues(plan)] == [
        "雨点敲打玻璃窗",
        "脚步",
        "脚步响起",
        "电话铃声",
        "喘气",
        "呼吸急促",
        "叹一口气",
        "一言不发",
        "holding her breath",
        "beat",
        "Thunder rolls",
        "doorbell rings",
        "phone is ringing",
    ]


@pytest.mark.parametrize(
    "script",
    [
        "甲：有雨声，我听到了脚步声。\n乙（低声）：这里鸦雀无声。\n甲：……",
        "△她复述铃声响了。甲说听见雨声。乙告诉她有脚步声。甲记得那时一片寂静。",
        "△如果响起门铃声，他就屏住呼吸。她准备叹气。听见脚步声了吗？他没有停顿。并非无声。",
        "△若有雨声。或许有风声。他打算沉默。他想象门外有皮鞋声。甲即将深呼吸。",
        "△甲指着‘雨声’两个字。她写着：『鸦雀无声』。乙念道：“停顿，吸气。”",
        "△手机屏幕上显示脚步声。屏幕里响起铃声。视频中一片寂静。录音里有呼吸声。",
        "△电话那头传来雨声。电话里有脚步声。听筒里传来叹气。远端传来门铃声。旁白停顿。",
        "甲（电话里，停顿）：喂。\n乙（内心OS，屏住呼吸）：嗯。\n甲（VO，吸气）：好。",
        "甲（没有停顿）：走。\n乙（复述脚步声）：嗯。\n甲（假如沉默）：好。",
        "△配乐中加入雨声。背景音乐渐入。BGM：脚步声。建议后期添加铃声。",
        "内 雷雨 夜\n△窗外下起暴雨。狂风大作。她走进来，放慢脚步，关门，开灯又关灯。手机亮起。",
        "ALICE (on the phone, sighs): Hello.\nBOB (V.O., pauses): Footsteps.\nBOB: Silence.",
        "△If Alice pauses, Bob sighs. He didn't gasp. Maybe footsteps. No rain sounds.",
        "△Alice said she heard footsteps. The phone screen shows footsteps. Music: a beat.",
        "△屏幕：雨声。手机上写着停顿。手机屏展示铃声。手机来电显示：脚步声。",
        "△电话另一头叹气。电话另一边的呼吸声。通话中听到脚步声。广播里传来脚步声。",
        "甲（电话，叹气）：喂。\n乙（广播中，停顿）：到了。\n甲（电话那端，沉默）：好。",
        "△VO中有雨声。BGM中有铃声。配乐：停顿。她说话时提及脚步声。",
        "△无脚步声。没有雨声。风声不再。铃声从未响起。她并未沉默。她没有屏住呼吸。",
        "△The radio plays footsteps. A caller sighs over the phone. She recalls a storm. It will thunder.",
        "△It is raining. He walks upstairs and switches off the light. He shuts the door.",
        "△他收到风声。她跟随他的脚步，走进走廊。灯光一闪，手机震动。",
        "△她打开铃声设置。手机调成无声模式。灯亮起，门缓缓打开。",
        "△She follows in his footsteps. He skips a beat. A silent film plays.",
        "△如果" + "风" * 300 + "有脚步声。没有" + "雨" * 300 + "铃声。风声" + "雪" * 300 + "？",
    ],
)
def test_exclude_nonlocal_nonasserted_or_inferred_sounds(script: str) -> None:
    assert extract_sound_cues(build_acting_plan(script)) == ()


def test_quotes_across_lines_and_reset_at_scene_boundary() -> None:
    plan = build_acting_plan(
        "内 客厅 夜\n甲：她说“\n乙（吸气）：好。\n△门铃响起。\n甲：走。”\n"
        "△雨声。‘风声。\n外 站台 晨\n乙（屏住呼吸）：好。\n△“脚步声”后是铃声。"
    )
    assert [(c.source_line, c.excerpt) for c in extract_sound_cues(plan)] == [
        (6, "雨声"),
        (8, "屏住呼吸"),
        (9, "铃声"),
    ]


def test_parenthetical_once_split_words_follow_last_character_not_first() -> None:
    text = "🚉" * 127 + "鸦雀无声" + "风" * 122 + "暴雨敲窗"
    script = "甲（屏住呼吸，停顿）：" + "门铃声。" * 20 + "\n△" + text
    plan = build_acting_plan(
        build_lighting_plan(script, engine_options=EngineOptions(max_dialogue_chars=24))
    )
    before = plan.model_dump_json()
    cues = extract_sound_cues(plan)
    assert cues == extract_sound_cues(plan) and before == plan.model_dump_json()
    assert [(c.line_id, c.source_line, c.span) for c in cues] == [
        (1, 1, (0, 4)),
        (1, 1, (5, 7)),
        (2, 2, (127, 131)),
        (2, 2, (253, 257)),
    ]
    frames = plan.grade.lighting.book.current.frames
    assert frames[-2].span[1] < 131 and frames[-1].span[0] > 127
    assert [c.frame_id for c in cues] == [1, 1, len(frames), len(frames)]
    for cue in cues:
        raw = text if cue.field == "text" else "屏住呼吸，停顿"
        assert raw[slice(*cue.span)] == cue.excerpt


def test_acting_suggestions_and_edit_reasons_are_not_facts() -> None:
    plan = build_acting_plan("内 客厅 日\n甲：请进。\n△雨声。")
    options = ActingOptions(
        expected_context=plan.grade.context_digest,
        edits=(
            ActingEdit(frame_id=1, actor="甲", reason="屏住呼吸，停顿", tone="shock", intensity=75),
        ),
    )
    changed = build_acting_plan(plan.grade, options=options)
    assert changed.frames != plan.frames and not changed.track.issues
    assert extract_sound_cues(changed) == extract_sound_cues(plan)
    assert [c.excerpt for c in extract_sound_cues(changed)] == ["雨声"]


def test_limit_is_inclusive_and_never_truncates_silently() -> None:
    assert len(extract_sound_cues(build_acting_plan("△" + "铃声" * 20_000))) == 20_000
    over = build_acting_plan("△" + "铃声" * 20_001)
    with pytest.raises(ValueError, match="20000"):
        extract_sound_cues(over)


def test_frozen_strict_contract() -> None:
    cue = SoundCue(
        frame_id=1,
        line_id=2,
        source_line=3,
        field="text",
        span=(0, 2),
        excerpt="风声",
        kind="ambience",
        label="风声",
    )
    assert cue == SoundCue.model_validate_json(cue.model_dump_json())
    patches: list[dict[str, object]] = [
        {"frame_id": True},
        {"line_id": "1"},
        {"source_line": 0},
        {"span": (False, 2)},
        {"span": (-1, 1)},
        {"span": (0, 2.0)},
        {"span": (0, 0)},
        {"span": (0, 1)},
        {"span": (4, 2)},
        {"excerpt": "  "},
        {"excerpt": b"xx"},
        {"field": "header"},
        {"kind": "music"},
        {"label": ""},
        {"label": " "},
        {"label": "wind"},
        {"label": "风声\n"},
        {"label": "声" * 50},
        {"label": b"xx"},
        {"extra": 1},
    ]
    for patch in patches:
        with pytest.raises(ValidationError):
            SoundCue.model_validate({**cue.model_dump(), **patch})
    with pytest.raises(ValidationError):
        cue.label = "雷声"
