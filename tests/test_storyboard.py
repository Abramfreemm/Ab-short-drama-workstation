import json

from jiang_theatre.models import EngineOptions
from jiang_theatre.pacing import (
    MAX_SPEECH_CPS,
    character_counts,
    fit_episode,
    pieces_for_scene,
    split_dialogue,
)
from jiang_theatre.parser import parse_script
from jiang_theatre.pipeline import generate


def test_generation_is_byte_deterministic(rain_script: str) -> None:
    first = generate(rain_script)
    second = generate(rain_script)
    assert first.model_dump_json() == second.model_dump_json()
    assert first.storyboard.source_sha256 == first.parse.source_sha256
    assert first.storyboard.total_shots > 0


def test_every_source_line_is_covered_and_clock_is_monotonic(rain_script: str) -> None:
    result = generate(rain_script)
    source_ids = {line.line_id for scene in result.parse.scenes for line in scene.lines}
    output_ids = {line_id for segment in result.storyboard.segments for line_id in segment.line_ids}
    assert output_ids == source_ids

    shots = sorted(
        (shot for segment in result.storyboard.segments for shot in segment.shots),
        key=lambda shot: shot.shot_id,
    )
    previous_end = 0.0
    previous_subject = ""
    for shot in shots:
        assert abs(shot.start - previous_end) <= 0.11
        assert shot.end > shot.start
        if shot.subject and previous_subject:
            assert shot.subject != previous_subject
        previous_end = shot.end
        previous_subject = shot.subject


def test_long_dialogue_is_chunked_without_impossible_speech_rate() -> None:
    original = "第1集\n内 客厅 日\n张三：" + "啊" * 5000 + "\n"
    result = generate(original)
    assert len(result.parse.dialogues) == 1
    assert result.parse.dialogues[0].text == "啊" * 5000
    assert result.storyboard.total_seconds >= 5000 / MAX_SPEECH_CPS
    assert any("未强行截断台词" in warning for warning in result.storyboard.warnings)

    parse = parse_script(original)
    scene = parse.scenes[0]
    options = EngineOptions()
    plan = fit_episode((scene,), options)
    for piece in pieces_for_scene(scene, options):
        cjk, _ = character_counts(piece.text)
        assert piece.seconds(plan.fit) + 0.001 >= cjk / MAX_SPEECH_CPS


def test_split_dialogue_preserves_content() -> None:
    text = "第一句。" * 100
    chunks = split_dialogue(text, 40)
    assert "".join(chunks) == text
    assert all(len(chunk) <= 40 for chunk in chunks)


def test_horizontal_pacing_is_slower_than_vertical(rain_script: str) -> None:
    vertical = generate(rain_script, EngineOptions(aspect="9:16", episode_target_seconds=3600))
    horizontal = generate(rain_script, EngineOptions(aspect="16:9", episode_target_seconds=3600))
    assert horizontal.storyboard.total_seconds > vertical.storyboard.total_seconds


def test_json_serialization_is_valid_utf8_content(rain_script: str) -> None:
    serialized = json.dumps(generate(rain_script).model_dump(mode="json"), ensure_ascii=False)
    assert "雨夜对峙" in serialized
    assert "NaN" not in serialized
