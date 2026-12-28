"""4C facts come from local stage directions, not dialogue or target scores."""

import pytest
from pydantic import ValidationError

from jiang_theatre.acting.evidence import ActingCue, extract_acting_cues
from jiang_theatre.asset_pack.engine import build_asset_pack
from jiang_theatre.blocking.inputs import roster
from jiang_theatre.continuity.contracts import Decision
from jiang_theatre.continuity.engine import analyze_continuity
from jiang_theatre.grading.contracts import GradeEdit, GradeOptions
from jiang_theatre.grading.plan import build_grade_plan
from jiang_theatre.illumination.plan import build_lighting_plan
from jiang_theatre.models import EngineOptions


def test_subject_changes_and_gaze_objects() -> None:
    plan = build_grade_plan(
        "内 客厅 日\n出场人物：林晓、程舟\n"
        "△林晓看向程舟，程舟皱眉。林晓屏住呼吸。\n△林晓看向程舟，皱眉。"
    )
    assert [(c.excerpt, c.actor, c.kind) for c in extract_acting_cues(plan)] == [
        ("看向", "林晓", "eyes"),
        ("皱眉", "程舟", "expression"),
        ("屏住呼吸", "林晓", "breath"),
        ("看向", "林晓", "eyes"),
        ("皱眉", "林晓", "expression"),
    ]


def test_only_local_voice_directions_are_evidence() -> None:
    plan = build_grade_plan(
        "林晓（怒吼）：你看向程舟，为什么皱眉？\n程舟（低声）：她哽咽。\n"
        "林晓（哽咽）：别说了。\n程舟（电话里，怒吼）：你说。\n林晓（VO，低声）：走。"
    )
    assert [(c.field, c.excerpt, c.actor, c.kind, c.tone) for c in extract_acting_cues(plan)] == [
        ("emotion", "怒吼", "林晓", "voice", "anger"),
        ("emotion", "低声", "程舟", "voice", "restraint"),
        ("emotion", "哽咽", "林晓", "voice", "sorrow"),
    ]


def test_explicit_channels_and_performance_notes() -> None:
    plan = build_grade_plan(
        "甲（平静）：嗯。\n乙（声音发颤）：嗯。\n（甲愣住。乙低头，闭眼，眼眶泛红。）\n"
        "甲（微笑，轻声）：嗯。\n乙（眼神冰冷，咬紧牙关）：嗯。\n△甲倒吸一口气，指尖微颤。"
    )
    assert [(c.actor, c.excerpt, c.kind, c.tone) for c in extract_acting_cues(plan)] == [
        ("甲", "平静", "voice", "restraint"),
        ("乙", "声音发颤", "voice", "fear"),
        ("甲", "愣住", "expression", "shock"),
        ("乙", "低头", "body", "neutral"),
        ("乙", "闭眼", "eyes", "neutral"),
        ("乙", "眼眶泛红", "eyes", "sorrow"),
        ("甲", "微笑", "expression", "warmth"),
        ("甲", "轻声", "voice", "warmth"),
        ("乙", "眼神冰冷", "eyes", "restraint"),
        ("乙", "咬紧牙关", "expression", "anger"),
        ("甲", "倒吸一口气", "breath", "shock"),
        ("甲", "指尖微颤", "body", "fear"),
    ]


def test_unresolved_subject_is_preserved_not_guessed() -> None:
    plan = build_grade_plan(
        "内 客厅 日\n出场人物：林、林晓、程舟\n林晓：嗯。\n"
        "△她皱眉。皱眉。林晓的助手皱眉。林晓和程舟皱眉。朝程舟微笑。\n"
        "△林晓看向程舟，陌生人皱眉。\n林晓（程舟低头）：嗯。\n林晓（看向程舟，低声）：嗯。\n"
        "外 站台 夜\n△林晓微笑。"
    )
    assert [(c.excerpt, c.actor) for c in extract_acting_cues(plan)] == [
        ("皱眉", None),
        ("皱眉", None),
        ("皱眉", None),
        ("皱眉", None),
        ("微笑", None),
        ("看向", "林晓"),
        ("皱眉", None),
        ("低头", "程舟"),
        ("看向", "林晓"),
        ("低声", "林晓"),
        ("微笑", None),
    ]


def test_object_is_not_an_actor_in_addresses_or_embedded_clauses() -> None:
    plan = build_grade_plan(
        "人物：甲、乙\n甲（对乙低声）：等等。\n△甲朝乙微笑。甲看着乙皱眉。甲发现乙闭眼。"
    )
    assert [(c.excerpt, c.actor) for c in extract_acting_cues(plan)] == [
        ("低声", "甲"),
        ("微笑", "甲"),
        ("看着", "甲"),
        ("皱眉", None),
        ("闭眼", None),
    ]


def test_stage_context_consumes_target_and_handles_subject_ellipsis() -> None:
    plan = build_grade_plan(
        "人物：甲、乙\n△甲走向乙，坐下，微笑。甲递给乙钥匙，皱眉。\n△看向乙，皱眉。甲微笑，乙闭眼。"
    )
    assert [(c.excerpt, c.actor) for c in extract_acting_cues(plan)] == [
        ("微笑", "甲"),
        ("皱眉", "甲"),
        ("看向", None),
        ("皱眉", None),
        ("微笑", "甲"),
        ("闭眼", "乙"),
    ]


def test_scene_local_reviewed_aliases_use_canonical_name() -> None:
    script = "内 客厅 日\n林晓：好。\n外 站台 夜\n小林（低声）：好。\n△小林皱眉。"
    review = analyze_continuity(script).review.model_copy(
        update={"decisions": (Decision(left="c1.1", right="c2.1", decision="same"),)}
    )
    pack = build_asset_pack(script, review=review)
    plan = build_grade_plan(build_lighting_plan(script, pack=pack))
    assert [(c.excerpt, c.actor) for c in extract_acting_cues(plan)] == [
        ("低声", "林晓"),
        ("皱眉", "林晓"),
    ]


@pytest.mark.parametrize(
    "script",
    [
        "△甲没有皱眉。若甲微笑，乙便低头。乙准备屏住呼吸。甲想象乙闭眼。甲微笑了吗？",
        "△甲转述乙低头。甲说程舟皱眉。听说甲怒吼。乙记得甲微笑。她提到他曾经哽咽。",
        "△电话那头，甲怒吼。屏幕里的乙皱眉。旁白低声。听筒里传来哽咽。",
        "甲（电话里，哽咽）：低头。\n乙（内心OS，低声）：看向甲。\n甲（画外音，皱眉）：闭眼。",
        "甲（假如皱眉）：看向乙。\n乙（没有哽咽）：怒吼。\n甲（转述乙怒吼）：闭眼。",
        "△甲指着‘皱眉’两个字。乙念道：“甲屏住呼吸。”甲：他说『低头』。",
        "△如果" + "风" * 300 + "甲皱眉。甲没有" + "雨" * 300 + "低头。乙轻声" + "雪" * 300 + "？",
        "ALICE (on the phone, whispering): Hello.\n△If Bob smiles, Alice nods. Bob didn't gasp.",
    ],
)
def test_exclude_non_local_non_assertions_and_reports(script: str) -> None:
    assert extract_acting_cues(build_grade_plan(script)) == ()


def test_cross_line_quotes_close_in_dialogue_and_reset_by_scene() -> None:
    script = (
        "内 客厅 日\n甲：她说“\n乙（怒吼）：你闭眼。\n△乙皱眉。\n甲：好。”\n△甲微笑。\n"
        "△‘乙屏住呼吸。\n外 站台 夜\n乙（低声）：好。"
    )
    assert [(c.source_line, c.excerpt) for c in extract_acting_cues(build_grade_plan(script))] == [
        (6, "微笑"),
        (9, "低声"),
    ]


def test_original_unicode_spans_once_even_across_cuts() -> None:
    text = "🚉" * 127 + "屏住呼吸" + "风" * 122 + "屏住呼吸"
    script = "甲（低头，低声）：" + "我怒吼。" * 20 + "\n△" + text
    plan = build_grade_plan(
        build_lighting_plan(script, engine_options=EngineOptions(max_dialogue_chars=24))
    )
    before = plan.model_dump_json()
    cues = extract_acting_cues(plan)
    assert cues == extract_acting_cues(plan) and plan.model_dump_json() == before
    assert [(c.line_id, c.source_line, c.span) for c in cues] == [
        (1, 1, (0, 2)),
        (1, 1, (3, 5)),
        (2, 2, (127, 131)),
        (2, 2, (253, 257)),
    ]
    frames = plan.lighting.book.current.frames
    assert frames[-2].span[1] < 131 and frames[-1].span[0] > 127
    assert [c.frame_id for c in cues] == [1, 1, len(frames), len(frames)]
    for cue in cues:
        raw = text if cue.field == "text" else "低头，低声"
        assert raw[slice(*cue.span)] == cue.excerpt


def test_grade_edits_are_not_performance_facts() -> None:
    plan = build_grade_plan("甲：闭嘴！\n△甲微笑。")
    options = GradeOptions(
        expected_context=plan.lighting.context_digest,
        edits=(
            GradeEdit(frame_id=1, pressure=100, reason="加强冲突"),
            GradeEdit(frame_id=2, intimacy=0, reason="反差"),
        ),
    )
    changed = build_grade_plan(plan.lighting, options=options)
    assert plan.frames != changed.frames
    assert extract_acting_cues(plan) == extract_acting_cues(changed)
    assert [c.excerpt for c in extract_acting_cues(changed)] == ["微笑"]


def test_english_quotes_and_speaker_directions_with_shared_roster() -> None:
    plan = build_grade_plan(
        'ALICE (whispering): "BOB smiles."\nBOB: He said "\n△ALICE frowns.\n'
        'BOB: Stop."\n△ALICE looks at BOB, BOB nods. ALICE holds her breath.\n'
        '△BOB says ALICE gasps. BOB reads "ALICE frowns."'
    )
    blocking = plan.lighting.book.base.blocking
    registry = roster(blocking.camera, blocking.cast, blocking.pack)
    cues = extract_acting_cues(plan, registry=registry)
    assert cues == extract_acting_cues(plan)
    assert [(c.excerpt, c.actor) for c in cues] == [
        ("whispering", "ALICE"),
        ("looks at", "ALICE"),
        ("nods", "BOB"),
        ("holds her breath", "ALICE"),
    ]


def test_repeated_words_are_not_deduplicated_or_silently_truncated() -> None:
    plan = build_grade_plan("△" + "皱眉" * 20_001)
    with pytest.raises(ValueError, match="20000"):
        extract_acting_cues(plan)


def test_rain_parenthetical_modifiers_keep_explicit_speaker(rain_script: str) -> None:
    cues = extract_acting_cues(build_grade_plan(rain_script))
    assert [(c.source_line, c.actor, c.excerpt) for c in cues if c.source_line in (4, 32)] == [
        (4, "周美云", "冷笑"),
        (32, "林晚", "露出一点笑意"),
    ]
    unknown = build_grade_plan("林晚（陌生人第一次微笑）：好。")
    assert extract_acting_cues(unknown)[0].actor is None


def test_strict_sparse_contract() -> None:
    cue = ActingCue(
        frame_id=1,
        line_id=2,
        source_line=3,
        field="text",
        span=(0, 2),
        excerpt="皱眉",
        kind="expression",
        tone="restraint",
    )
    assert cue.actor is None
    assert cue == ActingCue.model_validate_json(cue.model_dump_json(exclude_none=True))
    patches: list[dict[str, object]] = [
        {"frame_id": False},
        {"line_id": "1"},
        {"source_line": 0},
        {"span": (False, 2)},
        {"span": (-1, 1)},
        {"span": (0, 2.0)},
        {"span": (0, 1)},
        {"span": (0, 0)},
        {"excerpt": ""},
        {"actor": " "},
        {"actor": b"A"},
        {"field": "header"},
        {"kind": "conflict"},
        {"tone": "surprise"},
        {"extra": 1},
    ]
    for patch in patches:
        with pytest.raises(ValidationError):
            ActingCue.model_validate({**cue.model_dump(), **patch})
    with pytest.raises(ValidationError):
        cue.actor = "甲"
