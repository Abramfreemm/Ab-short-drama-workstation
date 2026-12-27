from typing import Literal

import pytest
from pydantic import ValidationError

from jiang_theatre.models import ContractModel
from jiang_theatre.pacing import PRESETS, PacePreset
from jiang_theatre.timing.meter import Estimate, measure, protected_spans


def _time(
    text: str,
    *,
    kind: Literal["dialogue", "action"] = "dialogue",
    emotion: str | None = None,
    reaction: bool = False,
    pace: PacePreset = PRESETS["standard"],
    first: bool = True,
    last: bool = True,
) -> Estimate:
    return measure(
        text, kind=kind, emotion=emotion, reaction=reaction, pace=pace, first=first, last=last
    )


def test_protected_spans_use_source_offsets_and_the_meter_token_rules() -> None:
    text = "🕑A转身，Dr. Lee can't pay 1,024,567.50 U.S. dollars; ９．５ / ００７ 3。静默"
    speech = list(protected_spans(text, kind="dialogue"))
    assert [text[a:b] for a, b in speech] == [
        "Dr.",
        "Lee",
        "can't",
        "pay",
        "1,024,567.50",
        "U.S.",
        "dollars",
        "９．５",
        "００７",
    ]
    stage = list(protected_spans(text, kind="action"))
    assert stage == sorted(stage) and set(speech) <= set(stage)
    assert [text[a:b] for a, b in stage if (a, b) not in speech] == ["转身", "静默"]
    assert all(0 <= a < b - 1 < len(text) for a, b in stage)
    for token in ("x" * 100_000, "8" * 100_000, "a-" * 49_999 + "b", "A." * 50_000):
        assert list(protected_spans(token, kind="dialogue")) == [(0, len(token))]
    assert not list(protected_spans("1！？ 我走 A", kind="dialogue"))


def test_estimate_is_strict_frozen_and_checks_both_clocks() -> None:
    result = _time("别走！", reaction=True)
    assert isinstance(result, ContractModel)
    assert Estimate.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValidationError):
        result.natural_ms = 1
    for change in (
        {"natural_ms": 0},
        {"minimum_ms": 0},
        {"minimum_ms": result.natural_ms + 1},
        {"minimum_ms": result.pause_ms + result.reaction_ms - 1},
        {"pause_ms": -1},
        {"reaction_ms": False},
        {"words": 1.0},
        {"digits": "2"},
        {"cjk": -1},
        {"actions": -1},
        {"delivery": "suspicious"},
        {"unknown": 0},
    ):
        with pytest.raises(ValidationError):
            Estimate.model_validate({**result.model_dump(), **change})


def test_rates_are_additive_and_round_up_before_fixed_budgets() -> None:
    result = _time("啊" * 32 + "００1٢34 " + "one two three four five six we go!", reaction=True)
    assert (result.cjk, result.digits, result.words, result.actions) == (32, 6, 8, 0)
    assert (result.pause_ms, result.reaction_ms) == (780, 450)
    # 38 spoken characters at 7.6/s plus eight words at 3.2/s, then fixed time.
    assert result.minimum_ms == 5000 + 2500 + 780 + 450
    assert result.natural_ms == 7308 + 3419 + 780 + 450
    fractional = _time("哈go", first=False, last=False)
    assert fractional.minimum_ms == 132 + 313


@pytest.mark.parametrize("pace", list(PRESETS.values()))
def test_preset_and_hard_speed_limits_apply_even_in_a_rush(pace: PacePreset) -> None:
    line = "再说一次！" * 20 + " I hear you. " * 20 + "123456789" * 20
    result = _time(line, pace=pace, emotion="愤怒抢白", reaction=True)
    body = result.minimum_ms - result.pause_ms - result.reaction_ms
    assert body * 76 * 32 >= 10_000 * (32 * (result.cjk + result.digits) + 76 * result.words)
    assert result.minimum_ms <= result.natural_ms
    assert (
        result.model_dump_json()
        == _time(line, pace=pace, emotion="愤怒抢白", reaction=True).model_dump_json()
    )


def test_words_decimals_thousands_and_abbreviations_are_not_sentence_breaks() -> None:
    speech = _time("Dr. Lee can't pay 1,024.50 U.S. dollars at 3.30 p.m.", last=False)
    assert (speech.words, speech.digits, speech.pause_ms) == (8, 9, 0)
    assert _time("we’re well-known", last=False).words == 2
    assert _time("U.K. e.g. Mr. Jones", last=False).words == 4
    assert _time("Mr. Hunt arrived. Then she left.", last=False).pause_ms == 480
    assert _time("3.14", last=False).minimum_ms == _time("三点一四", last=False).minimum_ms
    assert _time("3.14", last=False).minimum_ms > _time("314", last=False).minimum_ms
    assert _time("32，14", last=False).pause_ms > 0


def test_pause_runs_do_not_charge_once_per_mark_or_swallow_real_breaks() -> None:
    one = _time("你……我？", last=False)
    assert one == _time("你…！？ … ”！？我？！", last=False)
    assert one.pause_ms == 480 + 280
    assert _time("你...我?", last=False) == one
    assert _time("你，我；他。", last=False).pause_ms == 130 + 190 + 240
    assert _time("问" + "?!" * 50_000) == _time("问?")
    assert _time("a" + " " * 99_998 + "b") == _time("a b")


@pytest.mark.parametrize(
    "text", ["", " \t\n" * 20_000, "…" * 100_000, "？！" * 50_000, "（）…", "“”"]
)
def test_pure_punctuation_and_blank_fragments_are_bounded_silent_beats(text: str) -> None:
    for kind in ("dialogue", "action"):
        result = _time(text, kind=kind, first=False, last=False, reaction=True)
        assert result.delivery == "silence"
        assert (
            result.actions == result.words == result.digits == result.cjk == result.reaction_ms == 0
        )
        assert 0 < result.minimum_ms == result.natural_ms == result.pause_ms <= 480


def test_long_runs_and_other_scripts_cannot_disappear_or_be_read_as_one_short_word() -> None:
    digits = _time("0" * 100_000, last=False)
    assert digits.digits == 100_000 and digits.minimum_ms * 76 >= 100_000 * 10_000
    long_word = _time("a" * 100_000, last=False)
    assert long_word.words == 1
    assert long_word.minimum_ms > _time("a" * 50_000).minimum_ms > 4000
    assert _time("x-" * 40_000 + "y").minimum_ms > 4000
    assert _time("A." * 50_000).minimum_ms > 4000
    assert _time("𠀀〇中").cjk == 3
    for glyph in ("🙂", "あ", "한", "Я", "ก", "☀️", "👩‍💻"):
        assert _time(glyph * 100).minimum_ms > _time(glyph).minimum_ms > 0


@pytest.mark.parametrize(
    ("emotion", "delivery"),
    [
        ("低声", "quiet"),
        ("Whispering", "quiet"),
        ("哭腔", "choked"),
        ("哽咽", "choked"),
        ("紧张", "tense"),
        ("nervously", "tense"),
        ("愤怒抢白", "angry"),
        ("shouting", "angry"),
    ],
)
def test_style_persists_across_slices_but_entry_and_exit_are_charged_once(
    emotion: str, delivery: str
) -> None:
    line = "请让我重新说一遍，我要亲口告诉你。"
    entry = _time(line, emotion=emotion, reaction=True, last=False)
    middle = _time(line, emotion=emotion, reaction=True, first=False, last=False)
    exit_ = _time(line, emotion=emotion, reaction=True, first=False)
    whole = _time(line, emotion=emotion, reaction=True)
    assert entry.delivery == middle.delivery == exit_.delivery == whole.delivery == delivery
    assert whole.reaction_ms == entry.reaction_ms > 450
    assert middle.reaction_ms == exit_.reaction_ms == 0
    assert entry.pause_ms == middle.pause_ms == 130 + 240
    assert whole.pause_ms == exit_.pause_ms == middle.pause_ms + 500
    for row in (entry, exit_, whole):
        fixed = row.reaction_ms + row.pause_ms - middle.pause_ms
        assert row.natural_ms == middle.natural_ms + fixed
        assert row.minimum_ms == middle.minimum_ms + fixed
    assert middle.natural_ms != _time(line, first=False, last=False).natural_ms


def test_spoken_recollections_and_quoted_emotions_are_not_stage_directions() -> None:
    line = "她说自己很紧张，转身冲出门外，低声叫我别走。"
    plain = _time(line)
    assert plain.actions == plain.reaction_ms == 0 and plain.delivery == "neutral"
    assert _time(line, emotion="画外音") == plain
    assert _time(line, emotion="转身，低声").reaction_ms > _time(line, emotion="低声").reaction_ms
    assert _time(line, emotion="转身，低声", first=False).reaction_ms == 0
    assert _time(line, emotion="停顿").reaction_ms > 0
    assert _time(line, emotion="停顿", first=False).reaction_ms == 0
    assert (
        _time(line, emotion="哽咽").natural_ms
        > _time(line, emotion="低声").natural_ms
        > plain.natural_ms
    )
    assert (
        _time(line, emotion="愤怒").natural_ms
        < _time(line, emotion="紧张").natural_ms
        < plain.natural_ms
    )


def test_action_clauses_and_motion_density_are_not_charged_twice() -> None:
    nod = _time("（她点头。）", kind="action")
    chase = _time("（她追逐。）", kind="action")
    sequence = _time("（她起身，推门，离开。）", kind="action")
    assert nod.delivery == sequence.delivery == "action"
    assert nod.pause_ms == sequence.pause_ms == 0
    assert nod.actions == chase.actions == 1 and sequence.actions == 3
    assert nod.minimum_ms == 500 < chase.minimum_ms < sequence.minimum_ms
    assert nod.natural_ms == 1700 < chase.natural_ms < sequence.natural_ms
    assert _time("她起身推门离开", kind="action").actions == 3
    assert _time("（风吹过）\r\n（雨落下）", kind="action").actions == 2
    assert _time("（她点头。）", kind="action", last=False) == nod
    assert _time("（她点头。）", kind="action", first=False, reaction=True) == nod
    assert _time("（她点头。）", kind="action", reaction=True).minimum_ms == 950
    assert _time("风" * 1000, kind="action").minimum_ms > 4000


def test_silent_holds_are_preserved_in_action_and_do_not_hijack_speech() -> None:
    held = _time("（她沉默。）", kind="action", reaction=True)
    assert held.delivery == "silence" and held.actions == 0
    assert held.minimum_ms == held.natural_ms == held.pause_ms + held.reaction_ms == 1450
    assert _time("(Silence.)", kind="action").pause_ms == 1000
    mixed = _time("（她沉默，随后摇头。）", kind="action")
    assert mixed.actions == 1 and mixed.minimum_ms >= 1000 + 500
    spoken = _time("她沉默", last=False)
    assert spoken.delivery == "neutral" and spoken.pause_ms == 0


def test_whole_line_floors_are_not_repeated_for_short_dialogue_slices() -> None:
    vertical = PRESETS["vertical"]
    whole = _time("走", pace=vertical)
    assert (whole.natural_ms, whole.minimum_ms) == (800, 700)
    assert _time("走", pace=vertical, first=False, last=False).minimum_ms < 700
    for pace in PRESETS.values():
        for line in ("走！", "Hello!", "啊……", "🚆", "1", "？"):
            result = _time(line, pace=pace, emotion="哭腔，停顿", reaction=True)
            assert 0 < result.minimum_ms <= result.natural_ms <= 4000
        for stage in ("转身", "冲出", "（她起身，离开。）", "（She nods.）"):
            result = _time(stage, kind="action", pace=pace, reaction=True)
            assert 0 < result.minimum_ms <= result.natural_ms <= 4000
    for line in ("告诉我你是谁", "Where are you going?"):
        assert (
            _time(line, pace=vertical).natural_ms
            < _time(line).natural_ms
            < _time(line, pace=PRESETS["horizontal"]).natural_ms
        )
