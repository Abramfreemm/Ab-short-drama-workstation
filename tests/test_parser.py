from pathlib import Path

from jiang_theatre.parser import parse_script


def test_rain_script_structure_and_traceability(rain_script: str) -> None:
    result = parse_script(rain_script)
    assert len(result.episodes) == 2
    assert len(result.scenes) == 3
    assert len(result.dialogues) == 21
    assert {character.name for character in result.characters} == {
        "林晚",
        "周美云",
        "周衍",
        "股东甲",
    }
    assert result.scenes[0].location == "周氏集团总裁办公室"
    assert result.scenes[0].time_of_day == "夜"
    assert result.scenes[0].interior is True
    assert result.dialogues[2].voice == "vo"
    assert all(line.source_line > 0 for line in result.dialogues)
    assert len({line.line_id for line in result.dialogues}) == len(result.dialogues)


def test_metadata_toc_cast_and_trailer_are_separated(fixtures_dir: Path) -> None:
    result = parse_script((fixtures_dir / "metadata.txt").read_text(encoding="utf-8"))
    assert len(result.episodes) == 1
    assert len(result.scenes) == 1
    assert [line.text for line in result.dialogues] == ["这一次，我不会再沉默。", "我会陪着你。"]
    assert result.scenes[0].cast == ("林晚", "周衍")
    assert {line.reason for line in result.ignored} == {"metadata", "table_of_contents", "trailer"}


def test_english_slugline_dialogue_and_voice(fixtures_dir: Path) -> None:
    result = parse_script((fixtures_dir / "english.txt").read_text(encoding="utf-8"))
    assert result.language == "en"
    assert result.has_episodes is True
    assert result.scenes[0].location == "COFFEE SHOP"
    assert result.scenes[0].interior is True
    assert len(result.dialogues) == 3
    assert result.dialogues[1].voice == "vo"


def test_scene_code_can_create_episodes() -> None:
    result = parse_script("1-1 日 内 客厅\n甲：你好。\n2-1 夜 外 街道\n乙：再见。\n")
    assert result.has_episodes is True
    assert [episode.number for episode in result.episodes] == [1, 2]
    assert [scene.location for scene in result.scenes] == ["客厅", "街道"]


def test_empty_input_is_safe_and_explicit() -> None:
    result = parse_script("")
    assert result.scenes == ()
    assert result.stats.source_lines == 1
    assert result.warnings
