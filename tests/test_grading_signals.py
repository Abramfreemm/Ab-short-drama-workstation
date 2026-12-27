"""Only literal, frame-local evidence may move the three raw targets."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre.grading.signals import BASE, Axes, Cue, Signal, extract_signals
from jiang_theatre.illumination.plan import build_lighting_plan
from jiang_theatre.models import EngineOptions


def _read(script: str) -> tuple[Signal, ...]:
    plan = build_lighting_plan(script, engine_options=EngineOptions(max_dialogue_chars=24))
    before = plan.model_dump_json()
    signals = extract_signals(plan)
    assert extract_signals(plan) == signals and before == plan.model_dump_json()
    rows = {
        r.line_id: r for u in plan.book.base.blocking.camera.timing.beats.units for r in u.lines
    }
    for frame, signal in zip(plan.frames, signals, strict=True):
        assert signal.frame_id == frame.frame_id
        row = rows[frame.line_id]
        start, end = plan.book.current.frames[frame.frame_id - 1].span
        for cue in signal.cues:
            assert (cue.line_id, cue.source_line) == (frame.line_id, frame.source_line)
            if cue.field == "emotion":
                assert frame.part == 1 and row.emotion
                text = row.emotion
            else:
                assert start < cue.span[1] <= end
                text = row.text
            assert text[slice(*cue.span)] == cue.excerpt
        if not signal.cues:
            assert signal.raw == BASE
    return signals


def test_rain_night_and_key_return_have_different_evidence(
    rain_script: str, fixtures_dir: Path
) -> None:
    rain = _read(rain_script)
    turn = next(s for s in rain if any(c.excerpt == "撕碎" for c in s.cues))
    assert [(c.source_line, c.field, c.kind, c.excerpt) for c in turn.cues] == [
        (8, "emotion", "conflict", "撕碎"),
        (8, "text", "reveal", "挪用公款"),
    ]
    assert 80 <= turn.raw.tension <= 95 and turn.raw.pressure >= 70
    assert rain[turn.frame_id].raw == BASE
    assert all(70 <= s.raw.tension <= 95 for s in rain if any(c.kind == "conflict" for c in s.cues))
    key = _read((fixtures_dir / "blocking.md").read_text(encoding="utf-8"))
    assert max(s.raw.tension for s in key) < 40
    assert {c.kind for s in key for c in s.cues} == {"punctuation"}


def test_performance_directions_and_spoken_words(fixtures_dir: Path) -> None:
    found = _read((fixtures_dir / "grading.md").read_text(encoding="utf-8"))
    by_line = {c.source_line: s for s in found for c in s.cues}
    for line, words in [
        (8, ["声音发颤", "其实"]),
        (10, ["怒吼", "闭嘴"]),
        (12, ["哽咽", "对不起"]),
    ]:
        assert [c.excerpt for c in by_line[line].cues][:2] == words
        assert by_line[line].raw.tension >= 60
    tender = by_line[14]
    assert {c.excerpt for c in tender.cues} >= {"别怕", "我在", "谢谢"}
    assert tender.raw.tension < BASE.tension and tender.raw.intimacy > 60
    assert by_line[7].raw.tension < BASE.tension


def test_words_crossing_cuts_belong_only_to_their_final_piece() -> None:
    text = "🚉" * 22 + "挪用公款" + "风" * 18 + "挪用公款" + "风" * 2 + "挪用公款" + "风" * 18
    first, middle, last = _read("甲（哽咽）：" + text)
    assert [(c.field, c.span) for c in first.cues] == [("emotion", (0, 2))]
    assert [c.span for c in middle.cues] == [(22, 26), (44, 48)]
    assert [c.span for c in last.cues] == [(50, 54)]
    assert middle.raw == last.raw
    a, b = _read("△" + "风" * 127 + "挪用公款" + "风" * 126)
    assert not a.cues and b.cues[0].span == (127, 131)


def test_cross_line_quotes_reset_by_scene_and_negation_before_splitting() -> None:
    gap = "风" * 80
    script = (
        f"内 客厅 日\n甲：如果{gap}挪用公款。她没有{gap}威胁。\n△若她撕碎文件。\n"
        "甲：她说“闭嘴！\n乙（怒吼）：撕碎。”她说‘假如。\n△他砸碎杯子。\n"
        "外 站台 夜\n甲：原来是你。\nBOB: I didn't shout. If he shouts, leave. He could shout."
    )
    cues = [c for s in _read(script) for c in s.cues]
    assert [(c.source_line, c.kind, c.excerpt) for c in cues] == [(8, "reveal", "原来")]


def test_dialogue_and_remote_voices_are_not_stage_directions_or_light_cues() -> None:
    script = (
        "甲内心OS：台灯亮起。我找到证据。\n乙（电话里，哽咽）：我拥抱她。\n"
        "BOB (on the phone, furious): SHUT UP!\nALICE (V.O.): Thank you.\n△她拥抱他。"
    )
    plan = build_lighting_plan(script)
    assert not plan.track.evidence
    assert [(c.kind, c.excerpt) for s in extract_signals(plan) for c in s.cues] == [
        ("discovery", "找到"),
        ("secret", "证据"),
        ("breakdown", "哽咽"),
        ("anger", "furious"),
        ("conflict", "SHUT UP"),
        ("punctuation", "!"),
        ("tender", "Thank you"),
        ("action", "拥抱"),
    ]


def test_punctuation_and_repetition_are_bounded() -> None:
    single, repeated, question, neutral = _read(
        "甲：闭嘴。\n甲：闭嘴，闭嘴。\n甲：他撕碎了？！？？！！\n甲：嗯。"
    )
    assert single.raw == repeated.raw and len(repeated.cues) == 2
    assert [c.kind for c in question.cues] == ["punctuation"]
    assert question.raw.tension < 40 and neutral.raw == BASE


def test_strict_frozen_contracts() -> None:
    signal = _read("甲：闭嘴。")[0]
    assert Signal.model_validate_json(signal.model_dump_json()) == signal
    assert Axes(tension=0, pressure=100, intimacy=16).pressure == 100
    for field in Axes.model_fields:
        for bad in (-1, 101, True, 10.0, "10"):
            with pytest.raises(ValidationError):
                Axes.model_validate({**BASE.model_dump(), field: bad})
    patches: list[dict[str, object]] = [
        {"kind": "unknown"},
        {"label": "心理判断"},
        {"field": "header"},
        {"span": (-1, 1)},
        {"span": (True, 3)},
        {"span": (0, "2")},
        {"span": (2, 2)},
        {"excerpt": ""},
        {"line_id": 0},
        {"source_line": False},
        {"other": 1},
    ]
    for patch in patches:
        with pytest.raises(ValidationError):
            Cue.model_validate({**signal.cues[0].model_dump(), **patch})
    with pytest.raises(ValidationError):
        Signal.model_validate({**signal.model_dump(), "frame_id": True})
    with pytest.raises(ValidationError):
        signal.raw.tension = 1
