import pytest

from jiang_theatre.importers.subtitles import subtitle_rows
from jiang_theatre.provenance import Origin
from jiang_theatre.text import InputSecurityError


def test_srt_ordinals_wraps_styles_and_numeric_text() -> None:
    text = (
        "87\n01:02:03,004 --> 01:02:05,000 X1:10 X2:15\n"
        r'{\an8}<font color="red">林晚: 你好，</font>'
        "\n<i>明天见。</i>\n \t\n"
        "01:02:04.009 --> 01:02:06.100\n2026\n"
    )
    assert list(subtitle_rows(text, "srt")) == [
        ("林晚：你好， 明天见。", Origin(start=3, end=4, cue=1, start_ms=3723004, end_ms=3725000)),
        ("2026", Origin(start=7, end=7, cue=2, start_ms=3724009, end_ms=3726100)),
    ]


def test_srt_multiple_speakers_and_unknown_turns() -> None:
    text = "1\n00:00:00,000 --> 00:00:01,000\n- Ada Lee：Hi!\n— 小河：在！\n- Hello?\n- Yes."
    rows = list(subtitle_rows(text, "srt"))
    assert [line for line, _ in rows] == ["Ada Lee: Hi!", "小河：在！", "- Hello?", "- Yes."]
    assert [o.start for _, o in rows] == [3, 4, 5, 6]
    assert {o.cue for _, o in rows} == {1}


def test_vtt_metadata_inline_voices_and_trace() -> None:
    text = (
        "\ufeffWEBVTT - Captions\nLanguage: zh\n\nNOTE edit\ncheck --> later\n\n"
        "STYLE\n::cue {color:lime}\n\nREGION\nid:here\n\n"
        "intro\n00:00.010 --> 00:03.020 align:start position:5%\n"
        "<v.main Ada Lee><c.red>One &amp; two</c>\n"
        "<00:01.020><b>more.</b></v> <v 林晚>三</v>\n\n"
        "00:00:05.000 --> 00:00:06.100\n风声"
    )
    assert list(subtitle_rows(text, "vtt")) == [
        ("Ada Lee: One & two more.", Origin(start=15, end=16, cue=1, start_ms=10, end_ms=3020)),
        ("林晚：三", Origin(start=16, end=16, cue=1, start_ms=10, end_ms=3020)),
        ("风声", Origin(start=19, end=19, cue=2, start_ms=5000, end_ms=6100)),
    ]


def test_vtt_unclosed_voice_is_local_to_cue() -> None:
    text = (
        "WEBVTT\n\n00:01.000 --> 00:02.000\n<v Ada>Ada: Hello.\n<v 李明>早。\n\n"
        "00:03.000 --> 00:04.000\n&lt;3&#10;See you&NewLine;soon."
    )
    assert [line for line, _ in subtitle_rows(text, "vtt")] == [
        "Ada: Hello.",
        "李明：早。",
        "<3 See you soon.",
    ]


def test_ass_reordered_fields_text_commas_escapes_and_comments() -> None:
    text = (
        "[V4+ Styles]\nFormat: Name, Fontname\nStyle: Default,Arial\n[Events]\n"
        "Format: End, Name, Text, Start\nComment: private\n; draft\n"
        r"Dialogue: 0:00:02.34,林晚,{\i1}你好,世界\N明天\n再\h见,0:00:01.23"
        "\n"
        "Dialogue: 0:00:03.45,,Ada：Hi, there.,0:00:02.34\n"
        "[Fonts]\nDialogue: ignored"
    )
    assert list(subtitle_rows(text, "ass")) == [
        ("林晚：你好,世界 明天 再 见", Origin(start=8, end=8, cue=1, start_ms=1230, end_ms=2340)),
        ("Ada: Hi, there.", Origin(start=9, end=9, cue=2, start_ms=2340, end_ms=3450)),
    ]


def test_ssa_default_format_drawing_and_blank_name() -> None:
    text = (
        "[Events]\n"
        r"Dialogue: Marked=0,0:00:00.00,0:00:01.00,Default,,0,0,0,,{\p1}m 0 0 l 1 1"
        "\n"
        "Dialogue: Marked=0,0:00:01.00,0:00:02.00,Default,,0,0,0,,无名\n"
        "Dialogue: Marked=0,0:00:02.00,0:00:03.00,Default,Bob,0,0,0,,Hello, world!"
    )
    assert list(subtitle_rows(text, "ssa")) == [
        ("无名", Origin(start=3, end=3, cue=2, start_ms=1000, end_ms=2000)),
        ("Bob: Hello, world!", Origin(start=4, end=4, cue=3, start_ms=2000, end_ms=3000)),
    ]


def test_empty_cues_advance_sequence_and_html_comments_are_hidden() -> None:
    text = (
        "8\n00:00:00,000 --> 00:00:01,000\n<b></b>\n\n"
        "9\n00:00:01,000 --> 00:00:02,000\n<!-- hidden -->Ada : Hello<br>again"
    )
    assert list(subtitle_rows(text, "srt")) == [
        ("Ada: Hello again", Origin(start=7, end=7, cue=2, start_ms=1000, end_ms=2000)),
    ]


def test_ass_format_changes_actor_name_and_multiple_turns() -> None:
    text = (
        "[Events]\nFormat: Text, Actor, Start, End\n"
        r"Dialogue: Ada: Hello\N李明：好, world!,,0:00:00.00,0:00:01.00"
        "\n"
        "Format: Start, End, Text, Name\n"
        r"Dialogue: 0:00:01.00,0:00:02.00,{\p1}m 0 0{\p0}Hi, Bob!,Ada"
    )
    rows = list(subtitle_rows(text, "ass"))
    assert [line for line, _ in rows] == ["Ada: Hello", "李明：好, world!", "Ada: Hi, Bob!"]
    assert [(o.start, o.end, o.cue) for _, o in rows] == [(3, 3, 1), (3, 3, 1), (5, 5, 2)]


def test_vtt_distinct_voices_and_unlabelled_text_on_one_line() -> None:
    text = "WEBVTT\n\n00:00.000 --> 00:01.000\n<v Ada><b>Hi</b></v>wind<v 李明>你好</v>"
    assert [line for line, _ in subtitle_rows(text, "vtt")] == ["Ada: Hi", "wind", "李明：你好"]


@pytest.mark.parametrize(
    ("fmt", "data"),
    [
        ("srt", "1\n00:00:01,000 --> 00:00:01,000\n"),
        ("srt", "1\n00:00:03,000 --> 00:00:02,000\n"),
        ("srt", "00:00:60,000 --> 00:05:15,000\n"),
        ("srt", "9" * 5000 + ":00:00,000 --> 00:05:15,000\n"),
        ("srt", "00:00:00,000 --> 00:00:01,000\nok\n\n2\n"),
        ("vtt", "WEBVTT\n\n00:01.100 --> 60:03.200\n"),
        ("vtt", "WEBVTT\n\nNOTE "),
        ("ass", "[Events]\nFormat: Name, Text\nDialogue: Ada,"),
        ("ass", "[Events]\nFormat: Start, End, Text, Text\nDialogue: "),
        ("ass", "[Events]\nFormat: Start, End, Text\nDialogue: 0:01:00.00,"),
        ("ssa", "[Events]\nFormat: Start, End, Text\nDialogue: 0:61:00.01,1:02:00.02,"),
        ("ssa", "[Script Info]\nDialogue: "),
        ("txt", ""),
    ],
)
def test_bad_input_is_not_echoed(fmt: str, data: str) -> None:
    with pytest.raises(InputSecurityError) as exc:
        list(subtitle_rows(data + "私人正文", fmt))
    assert "私人正文" not in str(exc.value)
