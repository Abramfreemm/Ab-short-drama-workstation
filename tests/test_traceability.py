from pathlib import Path

import pytest

from jiang_theatre import parse_script
from jiang_theatre.models import ParseResult


@pytest.fixture
def traced(fixtures_dir: Path) -> ParseResult:
    return parse_script((fixtures_dir / "traceability.md").read_text(encoding="utf-8"))


def test_bio_and_trailer_are_not_cast_or_dialogue(traced: ParseResult) -> None:
    assert [row.source_line for row in traced.ignored] == [1, 2, 16, 17]
    assert [ep.source_line for ep in traced.episodes] == [4, 13]
    assert [(s.location, s.time_of_day, s.interior) for s in traced.scenes] == [
        ("站台", "黄昏", False),
        ("站台", "夜", False),
    ]


def test_first_line_is_cast_declaration_or_speaker_not_scene_header(traced: ParseResult) -> None:
    assert {c.name: c.first_source_line for c in traced.characters} == {
        "小陈": 6,
        "阿宁": 6,
        "外婆": 7,
        "CARLOS": 8,
        "JAMES": 9,
        "MARY JANE": 10,
    }


def test_voice_markers_are_not_substrings_of_names_or_emotions(traced: ParseResult) -> None:
    assert [(row.source_line, row.speaker, row.voice) for row in traced.dialogues] == [
        (7, "外婆", "say"),
        (8, "CARLOS", "say"),
        (9, "JAMES", "say"),
        (10, "MARY JANE", "vo"),
        (11, "小陈", "vo"),
        (15, "小陈", "say"),
    ]


def test_voice_suffixes_and_stage_directions_remain_distinct() -> None:
    parsed = parse_script("CARLOS V.O.: Hello.\n阿宁内心OS：等等。\n外公（低声）：走吧。\n△\n")
    assert [(row.speaker, row.voice) for row in parsed.dialogues] == [
        ("CARLOS", "vo"),
        ("阿宁", "vo"),
        ("外公", "say"),
    ]
    assert parsed.actions[0].text == "△"


def test_explicit_body_and_compact_scene_heads_preserve_dialogue() -> None:
    parsed = parse_script("角色小传\n外婆：花店老板。\n正文\n外婆：早。\n内花店 日\n小陈：早。")
    assert [row.source_line for row in parsed.dialogues] == [4, 6]
    assert parsed.scenes[1].location == "花店"
    assert parsed.scenes[1].interior is True


def test_cast_before_numbered_scene_is_not_swallowed_by_bio() -> None:
    parsed = parse_script(
        "剧本信息\n人物小传\n小陈：修理工。\n人物：小陈、阿宁\n小陈：好。\n2-1：夜 外 站台"
    )
    assert parsed.scenes[0].cast == ("小陈", "阿宁")
    assert parsed.dialogues[0].source_line == 5


def test_original_metadata_line_numbers(fixtures_dir: Path) -> None:
    result = parse_script((fixtures_dir / "metadata.txt").read_text(encoding="utf-8"))
    assert result.episodes[0].source_line == 9
    assert [c.first_source_line for c in result.characters] == [11, 11]


def test_cold_open_before_first_scene_is_not_lost() -> None:
    parsed = parse_script("人物小传\n甲：跑腿小哥。\n\n甲：别关门！\n第1场 内 车厢 日\n乙：请进。")
    assert [line.source_line for line in parsed.dialogues] == [4, 6]


def test_dialogue_after_bio_without_scene_is_preserved() -> None:
    parsed = parse_script("人物小传\n甲：20岁，学徒。\n甲：今天就出发。\n乙：等我。")
    assert [line.source_line for line in parsed.dialogues] == [3, 4]
    assert parsed.episodes[0].source_line == 3
