import hashlib
import json
import struct
from pathlib import Path
from zipfile import ZipFile

import pytest
from pydantic import ValidationError
from pypdf import PdfReader, PdfWriter

from jiang_theatre import AssetIndex, generate, parse_script
from jiang_theatre.cli import main
from jiang_theatre.importers import FORMATS, read_document
from jiang_theatre.provenance import Origin, ScriptDocument
from jiang_theatre.security import InputSecurityError, read_json_object, read_result, read_script
from jiang_theatre.storage import ProjectStore

STATION = "INT. STATION - NIGHT\nALICE: Keep the key.\nBOB: Thank you."


def _legacy_doc(text: str) -> bytes:
    """Minimal synthetic Word 97 main-story piece table inside a two-stream CFB v3 file."""
    free, end, fat = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD
    header = bytearray(512)
    header[:8] = bytes.fromhex("D0CF11E0A1B11AE1")
    struct.pack_into("<5H", header, 24, 62, 3, 0xFFFE, 9, 6)
    struct.pack_into("<9I", header, 40, 0, 1, 1, 0, 4096, end, 0, end, 0)
    struct.pack_into("<109I", header, 76, 0, *([free] * 108))
    chain = [fat, end, *range(3, 10), end, *range(11, 18), end]
    allocation = struct.pack("<128I", *chain, *([free] * (128 - len(chain))))
    directory = bytearray(512)
    for idx, (name, sector) in enumerate(
        (("Root Entry", end), ("WordDocument", 2), ("1Table", 10))
    ):
        offset = 128 * idx
        label = (name + "\0").encode("utf-16le")
        directory[offset : offset + len(label)] = label
        struct.pack_into(
            "<HBBIII",
            directory,
            offset + 64,
            len(label),
            5 if not idx else 2,
            1,
            2 if idx == 1 else free,
            free,
            free if idx else 1,
        )
        struct.pack_into("<IQ", directory, offset + 116, sector, 4096 if idx else 0)
    word = bytearray(4096)
    content = (text.replace("\n", "\r") + "\r").encode("utf-16le")
    word[512 : 512 + len(content)] = content
    struct.pack_into("<HH", word, 0, 0xA5EC, 0xC1)
    struct.pack_into("<H", word, 10, 0x0200)
    struct.pack_into("<I", word, 76, len(content) // 2)
    struct.pack_into("<II", word, 0x1A2, 0, 21)
    table = struct.pack("<BIIIHIH", 2, 16, 0, len(content) // 2, 0, 512, 0).ljust(4096, b"\0")
    return bytes(header + allocation + directory + word + table)


def _station_files(root: Path, fixtures: Path) -> dict[str, Path]:
    supplied = fixtures / "imports"
    docs = {
        fmt: supplied / f"station.{fmt}" for fmt in ("csv", "docx", "fdx", "fountain", "pdf", "srt")
    }
    for fmt in (
        "txt",
        "md",
        "markdown",
        "docm",
        "dotx",
        "doc",
        "ass",
        "ssa",
        "vtt",
        "rtf",
        "json",
        "tsv",
    ):
        path = root / f"station.{fmt}"
        if fmt in {"docm", "dotx"}:
            # The adapter intentionally reads only word/document.xml, not the package metadata.
            path.write_bytes(docs["docx"].read_bytes())
        elif fmt == "doc":
            path.write_bytes(_legacy_doc(STATION))
        elif fmt in {"ass", "ssa"}:
            path.write_text(
                "[Events]\nFormat: Start, End, Name, Text\n"
                "Dialogue: 0:00:00.00,0:00:01.00,,INT. STATION - NIGHT\n"
                "Dialogue: 0:00:01.20,0:00:03.00,ALICE,Keep the key.\n"
                "Dialogue: 0:00:03.40,0:00:05.00,BOB,Thank you.",
                encoding="utf-8",
            )
        elif fmt == "vtt":
            path.write_text(
                "WEBVTT\n\n00:00.000 --> 00:01.000\nINT. STATION - NIGHT\n\n"
                "00:01.200 --> 00:03.000\n<v ALICE>Keep the key.</v>\n\n"
                "00:03.400 --> 00:05.000\n<v BOB>Thank you.</v>",
                encoding="utf-8",
            )
        elif fmt == "rtf":
            path.write_text(
                r"{\rtf1\ansi INT. STATION - NIGHT\par ALICE: Keep the key.\par BOB: Thank you.}",
                encoding="ascii",
            )
        elif fmt == "json":
            path.write_text(
                json.dumps(
                    {
                        "lines": [
                            "INT. STATION - NIGHT",
                            {"speaker": "ALICE", "text": "Keep the key."},
                            {"name": "BOB", "line": "Thank you."},
                        ]
                    }
                ),
                encoding="utf-8",
            )
        elif fmt == "tsv":
            path.write_text(
                "Scene\tSpeaker\tDialogue\nINT. STATION - NIGHT\tALICE\tKeep the key.\n\tBOB\tThank you.",
                encoding="utf-8",
            )
        else:
            path.write_text(STATION, encoding="utf-8")
        docs[fmt] = path
    return docs


def test_same_script_across_every_registered_extension(tmp_path: Path, fixtures_dir: Path) -> None:
    paths = _station_files(tmp_path, fixtures_dir)
    assert paths.keys() == FORMATS
    baseline = generate(STATION)
    for fmt, path in paths.items():
        doc = read_document(path)
        assert doc.source_map.format == fmt
        assert doc.text == STATION, fmt
        assert doc.source_map.raw_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
        assert doc.source_map.source_sha256 == baseline.parse.source_sha256
        assert generate(doc.text, source_map=doc.mapping) == baseline, fmt
        assert read_script(path) == STATION
        assert ScriptDocument.model_validate_json(doc.model_dump_json()) == doc


@pytest.mark.parametrize(
    ("fmt", "start", "end"),
    [
        ("srt", 7, 8),
        ("csv", 2, 3),
        ("fdx", 2, 3),
        ("fountain", 5, 6),
        ("docx", 2, 2),
        ("pdf", 2, 2),
    ],
)
def test_document_round_trip_and_trace_shot(
    fmt: str,
    start: int,
    end: int,
    tmp_path: Path,
    fixtures_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = fixtures_dir / "imports" / f"station.{fmt}"
    document = tmp_path / "doc.json"
    direct = tmp_path / "direct.json"
    output = tmp_path / "via-doc.json"
    assert main(["ingest", str(source), "-o", str(document)]) == 0
    assert main(["build", str(source), "-o", str(direct)]) == 0
    assert main(["build", str(document), "-o", str(output)]) == 0
    assert output.read_bytes() == direct.read_bytes()
    assert main(["validate", str(output)]) == 0
    env = read_result(output)
    assert env.schema_version == "1.1"
    assert env.source_map == read_document(source).source_map
    first = env.locate(2)
    assert (first.start, first.end) == (start, end)
    capsys.readouterr()
    assert main(["trace", str(output), "--shot", "1"]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [row["source_line"] for row in rows] == [2, 3]
    assert rows[0]["format"] == fmt
    if fmt == "pdf":
        assert [row["page"] for row in rows] == [1, 2]
    if fmt == "srt":
        assert (first.cue, first.start_ms, first.end_ms) == (2, 1200, 3000)
    if fmt == "csv":
        assert first.record == 2
    assert main(["trace", str(output), "--line", "0"]) == 2
    assert main(["trace", str(output), "--shot", "10"]) == 2


def test_trace_source_check_detects_changed_subtitle_times(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    original = fixtures_dir / "imports/station.srt"
    changed = tmp_path / "new.srt"
    changed.write_text(
        original.read_text(encoding="utf-8").replace("01,200", "01,300"), encoding="utf-8"
    )
    result = tmp_path / "story.json"
    assert main(["build", str(original), "-o", str(result)]) == 0
    trace = ["trace", str(result), "--shot", "1", "--source"]
    assert main([*trace, str(original)]) == 0
    assert main([*trace, str(changed)]) == 2
    before = changed.read_bytes()
    assert main(["build", str(changed), "-o", str(changed), "--overwrite"]) == 2
    assert changed.read_bytes() == before


def test_word_paragraph_table_order_and_cjk(fixtures_dir: Path) -> None:
    doc = read_document(fixtures_dir / "imports/station-table.docx")
    assert doc.text.splitlines() == [
        "第1集",
        "阿宁：手机在吗？",
        "小陈：在这里。",
        "（外面下起雨。）",
    ]
    assert doc.source_map.locate(2) == Origin(start=2, end=2, table=1, record=2)
    assert doc.source_map.locate(4) == Origin(start=2, end=2)


def test_legacy_word_reads_only_main_story_and_visible_fields(tmp_path: Path) -> None:
    path = tmp_path / "legacy.doc"
    path.write_bytes(_legacy_doc("第1集\n小陈：\x13private\x14手机\x15。"))
    assert read_script(path) == "第1集\n小陈：手机。"


def test_rtf_unicode_and_codepage(tmp_path: Path) -> None:
    path = tmp_path / "1.rtf"
    path.write_bytes(b"{\\rtf1\\ansi\\ansicpg936 \\'c4\\'e3\\'ba\\'c3\\par \\u20320?\\u22909?}")
    assert read_script(path) == "你好\n你好"


def test_unnamed_subtitle_stays_dialogue_even_after_project_copy_and_restore(
    tmp_path: Path,
) -> None:
    src = tmp_path / "scene.srt"
    src.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n你见到我的手机了吗？\n\n2\n00:00:03,100 --> 00:00:04,200\n[脚步声]",
        encoding="utf-8",
    )
    store = ProjectStore(tmp_path / "library.json")
    command = ["project", "--library", str(store.path)]
    assert main([*command, "new", "车站", "--script", str(src)]) == 0
    first = store.read().get()
    assert store.read().schema_version == "1.1"
    assert store.duplicate().source_map == first.source_map
    assert store.update(notes="再核对").source_map == first.source_map
    second = ProjectStore(tmp_path / "new-library.json")
    second.import_backup(store.export(tmp_path / "backup.json"))
    assert second.read().get().source_map == first.source_map
    result = tmp_path / "result.json"
    library = str(second.path)
    assert main(["project", "--library", library, "build", "-o", str(result)]) == 0
    env = read_result(result)
    assert env.source_map == first.source_map
    assert env.result.parse.dialogues[0].speaker is None
    assert env.result.parse.actions[0].text == "[脚步声]"
    assert env.result.parse.characters == ()
    idx = tmp_path / "assets.json"
    assert main(["assets", "--library", library, "-o", str(idx)]) == 0
    assets = AssetIndex.model_validate(read_json_object(idx))
    assert assets.source_map == env.source_map
    assert assets.props[0].references[0].basis == "dialogue"
    assert second.update(script="另一个版本").source_map is None
    assert main([*command, "edit", "--script", str(src)]) == 0
    assert store.read().get().source_map == first.source_map


@pytest.mark.parametrize("codec", ["utf-8-sig", "utf-16le", "utf-16be", "gb18030", "big5"])
def test_legacy_and_bom_encodings(tmp_path: Path, codec: str) -> None:
    text = "第1集\r\n\r\n小林：你好。"
    src = tmp_path / "中文.TXT"
    raw = ("\ufeff" + text if codec.startswith("utf-16") else text).encode(codec)
    src.write_bytes(raw)
    doc = read_document(src, encoding="auto" if codec.startswith("utf") else codec)
    assert doc.source_map.encoding == codec
    assert doc.text == text.replace("\r\n", "\n")
    assert doc.source_map.locate(3) == Origin(start=3, end=3)


@pytest.mark.parametrize(
    "invalid",
    [
        '{"script":"重复","script":"隐藏"}',
        '{"token":"不回显"}',
        '{"other":[]}',
        '{"dialogues":[{"name":"甲","text":2}]}',
        '[{"text":"hi","other":1}]',
        '{"lines":[1]}',
        '{"script":[]}',
        '{"lines":true}',
        "[]",
        "123",
    ],
)
def test_invalid_json_never_becomes_dialogue(tmp_path: Path, invalid: str) -> None:
    src = tmp_path / "input.json"
    src.write_text(invalid, encoding="utf-8")
    with pytest.raises(InputSecurityError):
        read_document(src)


def test_document_and_result_mapping_cannot_be_detached(tmp_path: Path, fixtures_dir: Path) -> None:
    doc = read_document(fixtures_dir / "imports/station.pdf")
    payload = doc.model_dump(mode="json")
    with pytest.raises(ValidationError):
        ScriptDocument.model_validate({**payload, "text": doc.text + "另一版"})
    with pytest.raises(ValueError):
        parse_script(STATION + "新内容", source_map=doc.source_map)
    for change in ({"start": False}, {"page": None}, {"cue": 1}, {"end": 0}, {"extra": 1}):
        changed = doc.model_dump(mode="json")
        changed["source_map"]["origins"][0].update(change)
        with pytest.raises(ValidationError):
            ScriptDocument.model_validate(changed)
    output = tmp_path / "result.json"
    assert main(["build", str(fixtures_dir / "imports/station.pdf"), "-o", str(output)]) == 0
    data = read_json_object(output)
    data["source_map"]["origins"].pop()
    output.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValidationError):
        read_result(output)


def test_pdf_blank_page_warning_and_no_text_error(tmp_path: Path, fixtures_dir: Path) -> None:
    src = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(src)
    with pytest.raises(InputSecurityError, match="OCR"):
        read_document(src)
    writer.add_page(PdfReader(fixtures_dir / "imports/station.pdf").pages[1])
    writer.write(src)
    doc = read_document(src)
    assert doc.source_map.locate(1).page == 2
    assert len(doc.source_map.warnings) == 1


def test_word_rejects_external_declarations(tmp_path: Path) -> None:
    path = tmp_path / "bad.docx"
    with ZipFile(path, "w") as z:
        z.writestr("word/document.xml", "<!DOCTYPE document><document/>")
    with pytest.raises(InputSecurityError):
        read_document(path)


def test_batch_mixed_formats_isolated_failure_and_no_recursion(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    out = tmp_path / "batch-output"
    for fmt in ("csv", "srt", "pdf", "docx"):
        (tmp_path / f"station.{fmt}").write_bytes(
            (fixtures_dir / f"imports/station.{fmt}").read_bytes()
        )
    (tmp_path / "ignore.dat").write_text("ignore")
    cmd = ["batch", str(tmp_path), str(out), "--all-formats", "--overwrite"]
    assert main(cmd) == main(cmd) == 0
    assert len(list(out.rglob("*.json"))) == 4
    (tmp_path / "invalid.rtf").write_text("bad")
    assert main(cmd) == 1
    assert not (out / "invalid.rtf.json").exists()
    assert main(["batch", str(tmp_path), str(out), "--pattern", "../*.txt"]) == 2
