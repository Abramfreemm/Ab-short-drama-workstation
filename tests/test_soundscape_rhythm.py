"""Speech marks are bounded, verbatim annotations of a single original piece."""

from typing import Literal

import pytest
from pydantic import ValidationError

from jiang_theatre.grading.signals import Cue
from jiang_theatre.pacing import PRESETS
from jiang_theatre.soundscape.rhythm import Pause, Stress, negative_mask, pauses, stress
from jiang_theatre.timing.meter import measure


def _cue(word: str, start: int, field: Literal["text", "emotion"] = "text") -> Cue:
    return Cue(
        kind="reveal",
        label="揭示",
        field=field,
        span=(start, start + len(word)),
        excerpt=word,
        line_id=1,
        source_line=2,
    )


def test_pauses_are_meter_breaths_not_every_mark_or_trailing_space() -> None:
    text = "🚉你…！？ … ”！？我？！  他、你，没错；再说：走。  "
    marks = pauses(text, offset=9, budget_ms=5000)
    assert [(p.excerpt, p.ms) for p in marks] == [
        ("…！？ … ”！？", 480),
        ("？！", 280),
        ("、", 130),
        ("，", 130),
        ("；", 190),
        ("：", 190),
        ("。", 240),
    ]
    assert marks[0].span[0] == 11
    assert all(text[a - 9 : b - 9] == p.excerpt for p in marks for a, b in [p.span])
    assert all(p.span[1] < q.span[0] for p, q in zip(marks, marks[1:], strict=False))


@pytest.mark.parametrize(
    "text",
    [
        "Dr. Lee can't pay 1,024,567.50 U.S. dollars at 9:03:02 p.m.",
        "Mr. Smith, meet Prof. Jones at ８：３０; bring ９．５ kg... OK?",
        "U.K. 3.14 10:30:40 e.g. Mrs. Doe 10,000.00",
        "等……我！\n？——好～我到站了。",
        "（她说：‘好！’）……我，知道了……",
        "啊，🕑，かな，안녕，Я，🕊️。",
        "？！" * 500,
    ],
)
def test_spending_agrees_with_timing_after_removing_the_gap(text: str) -> None:
    pace = PRESETS["standard"]
    estimate = measure(
        text, kind="dialogue", emotion=None, reaction=False, pace=pace, first=True, last=True
    )
    expected = estimate.pause_ms - round(pace.gap * 1000)
    marks = pauses(text, offset=0, budget_ms=estimate.pause_ms)
    assert sum(m.ms for m in marks) == expected
    assert pauses(text, offset=0, budget_ms=expected) == marks
    for m in marks:
        assert text[slice(*m.span)] == m.excerpt
    for budget in [0, 1, 129, 130, 131, 300, expected, 10000]:
        limited = pauses(text, offset=0, budget_ms=budget)
        assert sum(m.ms for m in limited) <= min(expected, budget)
        assert all(
            0 < m.ms <= full.ms and m.span == full.span
            for m, full in zip(limited, marks, strict=False)
        )


def test_no_charges_inside_tokens_or_for_unallocated_silence() -> None:
    for text in ("", "\n  \t", "“”", "Hello", "Dr. Li at ９：３０ p.m. for 1,024.50 U.S. dollars"):
        assert not pauses(text, offset=3, budget_ms=9999)
    assert pauses("对，走！", offset=10, budget_ms=131) == (
        Pause(span=(11, 12), excerpt="，", ms=130),
        Pause(span=(13, 14), excerpt="！", ms=1),
    )
    assert pauses("，", offset=4, budget_ms=240) == (Pause(span=(4, 5), excerpt="，", ms=130),)


@pytest.mark.parametrize("bad", [-1, False, True])
def test_invalid_clocks_and_positions_are_rejected_even_without_marks(bad: int) -> None:
    with pytest.raises(ValueError):
        pauses("", offset=bad, budget_ms=0)
    with pytest.raises(ValueError):
        pauses("", offset=0, budget_ms=bad)
    with pytest.raises(ValueError):
        stress("", offset=bad, cues=())


def test_stress_uses_one_exact_spoken_cue_and_never_relocates_a_repeat() -> None:
    text = "🚉其实，其实，不是我！"
    marks = (
        _cue("其实", 11, "emotion"),
        _cue("🚉其实", 8),  # assigned upstream by its last character, but crosses the cut
        _cue("其实", 1),
        _cue("原来", 11),
        _cue("其实", 14),
        _cue("其实", 21),
    )
    assert stress(text, offset=10, cues=marks) == Stress(
        span=(14, 16), excerpt="其实", basis="beat"
    )
    assert stress(text, offset=10, cues=marks, negative_text=" " * len(text)) == Stress(
        span=(14, 16), excerpt="其实", basis="beat"
    )
    assert stress(text, offset=10, cues=marks[:4]) == Stress(
        span=(17, 19), excerpt="不是", basis="negation"
    )
    assert stress("用公款", offset=4, cues=(_cue("挪用公款", 3),)) is None
    assert stress("其实", offset=4, cues=(_cue("其实", 6),)) is None


def test_auto_emphasis_rejects_punctuation_quotes_hypotheses_and_partial_tokens() -> None:
    mark = Cue(
        kind="punctuation",
        label="标点",
        field="text",
        span=(1, 2),
        excerpt="！",
        line_id=1,
        source_line=2,
    )
    assert stress("好！", offset=0, cues=(mark,)) is None
    for text, word in [
        ("他说：“其实。”", "其实"),
        ("如果你听见。", "听见"),
        ("proofreading", "proof"),
        ("discovery-proof", "proof"),
        ("Dr. Lee", "Dr"),
        ("1,024.50", "024"),
        ("7:38 PM", "38"),
        ("１２３", "１２３"),
        ("?!", "?!"),
    ]:
        assert stress(text, offset=6, cues=(_cue(word, 6 + text.index(word)),)) is None
    assert stress("The truth is out.", offset=3, cues=(_cue("The truth is", 3),)) == Stress(
        span=(3, 15), excerpt="The truth is", basis="beat"
    )


@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("原来，我没有。", "没有"),
        ("我没见过他。", "没"),
        ("我不走。", "不"),
        ("我不可能答应。", "不可能"),
        ("并非如此。", "并非"),
        ("No, thanks!", "No"),
        ("I did NOT say so.", "NOT"),
        ("I don't agree.", "don't"),
        ("We CAN’T stay.", "CAN’T"),
        ("He cannot stay.", "cannot"),
        ("She said ‘never’. I won't leave.", "won't"),
        ("如果他没来，就等。她没有来。", "没有"),
    ],
)
def test_negation_fallback_keeps_spelling_and_line_coordinates(text: str, word: str) -> None:
    pos = 11 + text.index(word)
    assert stress(text, offset=11, cues=()) == Stress(
        span=(pos, pos + len(word)), excerpt=word, basis="negation"
    )


@pytest.mark.parametrize(
    "text",
    [
        "他只说：『我没有！』",
        'He said "I do not agree."',
        "如果我不去，你怎么办。",
        "他没来吗？",
        "倘若不是她。",
        "也许他们从未见过。",
        "If Dr. Lee doesn't come, wait here.",
        "Perhaps she never left.",
        "I would not do that.",
        "No. 123 at 9:08 with 1,000.99",
        "notice notary cannotdo well-known no-show never-ending",
        "别人带来不锈钢。",
        "对不起。",
        "？！",
        "",
        "１２３",
    ],
)
def test_not_every_negative_looking_substring_is_a_spoken_negation(text: str) -> None:
    assert stress(text, offset=0, cues=()) is None


def test_whole_line_negative_mask_survives_cuts_and_cross_line_quotations() -> None:
    quotes: list[str] = []
    first = "她说：‘有人喊“别走！”我没有听清。"
    masked = negative_mask(first, quotes)
    assert len(first) == len(masked) and quotes == ["’"]
    second = "不要再说了。’如果他" + "停" * 100 + "没有来，就不要等。真的没有。"
    masked = negative_mask(second, quotes)
    assert not quotes and len(second) == len(masked)
    for a, b in [(0, 6), (second.index("没有"), second.index("真的"))]:
        assert stress(second[a:b], offset=a, cues=(), negative_text=masked[a:b]) is None
    pos = second.rindex("没有")
    assert stress(second[pos:], offset=pos, cues=(), negative_text=masked[pos:]) == Stress(
        span=(pos, pos + 2), excerpt="没有", basis="negation"
    )
    assert stress("没有", offset=5, cues=(), negative_text="  ") is None
    assert stress("当然", offset=5, cues=(), negative_text="没有") is None
    with pytest.raises(ValueError):
        stress("没有", offset=5, cues=(), negative_text=" ")


def test_manual_emphasis_is_a_verbatim_contiguous_line_slice_not_an_edit() -> None:
    text = "其实，我  不走！"
    assert stress(
        text, offset=12, cues=(_cue("其实", 12),), manual=(15, 20), negative_text=" " * len(text)
    ) == Stress(span=(15, 20), excerpt="我  不走", basis="manual")
    phrase = "一二三四" * 6
    assert stress(phrase, offset=100, cues=(), manual=(100, 124)) == Stress(
        span=(100, 124), excerpt=phrase, basis="manual"
    )


def test_manual_invalid_ranges_do_not_fall_back_to_a_cue() -> None:
    text = "其实，  ？！" + "字" * 25
    for span in [(0, 2), (9, 11), (10, 43), (10, 10), (14, 13), (12, 17), (13, 15), (17, 42)]:
        with pytest.raises(ValueError, match="重音"):
            stress(text, offset=10, cues=(_cue("其实", 10),), manual=span)
    with pytest.raises(ValueError):
        stress("真的", offset=0, cues=(), manual=(False, 1))


def test_contracts_are_frozen_strict_and_match_excerpt_length() -> None:
    pause = Pause(span=(2, 4), excerpt="……", ms=480)
    word = Stress(span=(4, 6), excerpt="其实", basis="beat")
    changes: list[dict[str, object]] = [
        {"span": (2, 5)},
        {"span": (True, 3)},
        {"excerpt": ""},
        {"extra": 1},
    ]
    for model in (pause, word):
        assert type(model).model_validate_json(model.model_dump_json()) == model
        with pytest.raises(ValidationError):
            model.excerpt = "其他"
        for change in changes:
            with pytest.raises(ValidationError):
                type(model).model_validate(model.model_dump() | change)
    for bad in (0, -1, True, 2.5, "5"):
        with pytest.raises(ValidationError):
            Pause.model_validate(pause.model_dump() | {"ms": bad})
    with pytest.raises(ValidationError):
        Stress.model_validate(word.model_dump() | {"basis": "emotion"})
