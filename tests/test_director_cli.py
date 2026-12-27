"""The only edits allowed on disk are newly published files, never the old plan."""

from __future__ import annotations

import json
import struct
import wave
import zlib
from pathlib import Path

import pytest
from defusedxml.ElementTree import fromstring

from jiang_theatre import (
    DirectorBook,
    ProductionOptions,
    build_production_plan,
    director_markdown,
    director_payload,
    director_svg,
)
from jiang_theatre.cli import main
from jiang_theatre.production_files import scan_media
from jiang_theatre.security import read_json_object, write_contract_atomic


def call(*args: object) -> int:
    return main(["director", *map(str, args)])


def _png(v: int) -> bytes:
    def chunk(tag: bytes, buf: bytes) -> bytes:
        return struct.pack(">I", len(buf)) + tag + buf + struct.pack(">I", zlib.crc32(tag + buf))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes((0, v))))
        + chunk(b"IEND", b"")
    )


def _wav(dest: Path, num: int) -> None:
    with wave.open(str(dest), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x00\x00" * num)


def _plan(tmp: Path, *, listed: bool = False) -> Path:
    p = build_production_plan(
        "内 候车室 日\n人物：甲、乙\n（甲站在窗边，乙站在桌边。）\n甲：你回来了。\n乙：我到了。\n甲：请坐。",
        options=ProductionOptions(require_audio=True),
        strict=True,
    )
    if listed:
        root = tmp / "refs"
        root.mkdir()
        pack = p.blocking.pack
        assert pack
        for i, c in enumerate(pack.cards, 1):
            (root / (c.id + ".png")).write_bytes(_png(i))
            if c.kind == "character":
                _wav(root / (c.id + ".wav"), i)
        p = build_production_plan(
            p.blocking, options=p.options, manifest=scan_media(pack, root), strict=True
        )
    return write_contract_atomic(tmp / "base.json", p)


def _preview(base: Path, name: str, *args: object) -> tuple[Path, Path]:
    edits = base.parent / (name + "-edits.json")
    preview = base.parent / (name + "-preview.json")
    assert call("sheet", base, "--reason", "核对修订", *args, "-o", edits) == 0
    assert call("preview", base, "--sheet", edits, "-o", preview) == 0
    return edits, preview


def test_cli_journal_no_clobber_and_atomic_undo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _plan(tmp_path)
    snapshot = base.read_bytes()
    edits, receipt = _preview(base, "v2", "--shot", 2, "--size", "大特写", "--lock", 4)
    book, report, proof, g1, svg, diff, undone, fail = [
        tmp_path / n
        for n in [
            "v2.json",
            "v2.md",
            "proof.md",
            "group.json",
            "map.svg",
            "diff.md",
            "v3.json",
            "bad.json",
        ]
    ]
    assert not call("preview", base, "--sheet", edits, "--markdown", "-o", proof)
    assert read_json_object(receipt)["head"] in proof.read_text(encoding="utf-8")
    assert call("apply", base, "--preview", receipt, "--sheet", edits, "--strict", "-o", book) == 0
    b = DirectorBook.model_validate(read_json_object(book))
    assert b.revision == 2 and b.current.locks == (4,)
    assert (
        call("apply", base, "--preview", receipt, "-o", base) == 2 and base.read_bytes() == snapshot
    )
    assert call("apply", book, "--preview", receipt, "-o", fail) == 2 and not fail.exists()
    assert call("check", book, "--strict", "--base", base, "--head", b.head) == 0
    assert call("check", book, "--head", b.base_digest) == 2
    assert call("check", book, "--require-media", "--media-root", tmp_path) == 2
    assert call("export", book, "--group", 1, "--require-media", "-o", fail) == 2
    assert call("export", book, "--group", 1, "--strict", "-o", g1) == 0
    assert (
        read_json_object(g1) == director_payload(b, 1)
        and read_json_object(g1)["camera"][1]["size"] == "大特写"
    )
    assert call("map", book, "--group", 1, "-o", svg) == 0
    assert fromstring(svg.read_bytes()).tag.endswith("svg") and svg.read_text(
        encoding="utf-8"
    ) == director_svg(b.current.group(1))
    assert call("map", book, "--group", 1, "-o", fail) == 2
    assert call("report", book, "-o", report) == 0 and report.read_text(
        encoding="utf-8"
    ) == director_markdown(b)
    assert call("diff", book, "--from", 1, "-o", diff) == 0 and "V1 → V2" in diff.read_text(
        encoding="utf-8"
    )
    assert call("diff", book, "--from", 1, "--to", 0, "-o", fail) == 2
    assert call("diff", book, "--from", 1, "--to", 2, "-o", diff) == 2
    capsys.readouterr()
    assert call("history", book) == 0
    meta = json.loads(capsys.readouterr().out)
    assert meta["head"] == b.head and meta["locked"] == [4] and "base" not in meta
    _, restore = _preview(book, "undo", "--restore", 1)
    assert call("apply", book, "--preview", restore, "-o", undone) == 0
    last = DirectorBook.model_validate(read_json_object(undone))
    assert (
        last.current.shots == last.base.blocking.camera.shots
        and last.current.locks == (4,)
        and last.revision == 3
    )
    assert (
        call("apply", base, "--preview", receipt, "--sheet", readable_different(edits), "-o", fail)
        == 2
    )
    assert not fail.exists() and base.read_bytes() == snapshot


def readable_different(path: Path) -> Path:
    revision = read_json_object(path)
    revision["reason"] = "内容已变"
    other = path.with_name("changed.json")
    other.write_text(json.dumps(revision), encoding="utf-8")
    return other


def test_conflict_preview_writes_report_not_revision(tmp_path: Path) -> None:
    base = _plan(tmp_path)
    _, receipt = _preview(base, "protect", "--lock", 2)
    parent = tmp_path / "parent.json"
    assert not call("apply", base, "--preview", receipt, "-o", parent)
    bad = tmp_path / "conflicting.json"
    assert not call(
        "sheet",
        parent,
        "--shot",
        2,
        "--angle",
        "背面",
        "--size",
        "大特写",
        "--reason",
        "重试",
        "-o",
        bad,
    )
    out = tmp_path / "reject.json"
    report = tmp_path / "reject.md"
    result = tmp_path / "forbidden.json"
    assert (
        call("preview", parent, "--sheet", bad, "-o", out) == 2
        and read_json_object(out)["impact"]["conflicts"]
    )
    assert call(
        "preview", parent, "--sheet", bad, "--markdown", "-o", report
    ) == 2 and "C2 已锁定" in report.read_text(encoding="utf-8")
    assert call("apply", parent, "--preview", out, "-o", result) == 2 and not result.exists()
    _, ok = _preview(parent, "unprotect", "--unlock", 2)
    raw = read_json_object(ok)
    raw["impact"]["unlocked"] = []
    tamper = tmp_path / "tamper.json"
    tamper.write_text(json.dumps(raw), encoding="utf-8")
    assert call("apply", parent, "--preview", tamper, "-o", result) == 2 and not result.exists()
    assert call("apply", parent, "--preview", ok, "-o", result) == 0
    assert not DirectorBook.model_validate(read_json_object(result)).current.locks


def test_real_bytes_rechecked_no_saved_verification_flag(tmp_path: Path) -> None:
    base = _plan(tmp_path, listed=True)
    root = tmp_path / "refs"
    alternate = root / "alternate"
    alternate.mkdir()
    pic = alternate / "近景.png"
    pic.write_bytes(_png(71))
    _wav(alternate / "轻声.wav", 7)
    assert not call("check", base, "--require-media", "--media-root", root)
    edits, receipt = _preview(
        base,
        "picture",
        "--group",
        1,
        "--for-shot",
        2,
        "--card",
        "character.c1.1",
        "--kind",
        "image",
        "--media-root",
        root,
        "--file",
        "alternate/近景.png",
    )
    received = read_json_object(edits)["media"][0]["entry"]
    assert received["path"] == "alternate/近景.png" and received["size"] == pic.stat().st_size
    out, fail, second, payload, clear, restore = [
        tmp_path / (n + ".json")
        for n in ["pic", "forbidden", "sound", "payload", "clear", "restore"]
    ]
    assert call("apply", base, "--preview", receipt, "-o", fail) == 2
    pic.write_bytes(_png(72))
    assert call("apply", base, "--preview", receipt, "--media-root", root, "-o", fail) == 2
    pic.write_bytes(_png(71))
    assert (
        call(
            "apply", base, "--preview", receipt, "--media-root", root, "--require-media", "-o", out
        )
        == 0
    )
    _, audio = _preview(
        out,
        "voice",
        "--group",
        1,
        "--for-shot",
        4,
        "--card",
        "character.c1.1",
        "--kind",
        "audio",
        "--media-root",
        root,
        "--file",
        "alternate/轻声.wav",
    )
    assert not call(
        "apply", out, "--preview", audio, "--media-root", root, "--require-media", "-o", second
    )
    assert not call(
        "export", second, "--group", 1, "--media-root", root, "--require-media", "-o", payload
    )
    files = {row["entry"]["path"] for row in read_json_object(payload)["media"]}
    assert {
        "alternate/近景.png",
        "alternate/轻声.wav",
        "character.c1.1.png",
        "character.c1.1.wav",
    } <= files
    assert str(root) not in second.read_text(encoding="utf-8") and not read_json_object(second).get(
        "verified"
    )
    assert call("check", second, "--require-media") == 2
    _, drop = _preview(
        second,
        "remove",
        "--group",
        1,
        "--for-shot",
        2,
        "--card",
        "character.c1.1",
        "--kind",
        "image",
        "--clear",
    )
    assert call("apply", second, "--preview", drop, "--media-root", root, "-o", clear) == 0
    _, again = _preview(clear, "again", "--restore", 3)
    assert call("apply", clear, "--preview", again, "-o", fail) == 2
    assert call("apply", clear, "--preview", again, "--media-root", root, "-o", restore) == 0
    pic.write_bytes(_png(73))
    assert not call("check", restore, "--strict")
    assert (
        call("export", restore, "--group", 1, "--media-root", root, "-o", fail) == 2
        and not fail.exists()
    )
    assert call("check", restore, "--media-root", root) == 2
    assert call("check", clear, "--media-root", root) == 0


def test_camera_and_actor_options(tmp_path: Path) -> None:
    plan = write_contract_atomic(
        tmp_path / "stage.json", build_production_plan("内 大厅 日\n甲：明天见。\n乙：走吧。")
    )
    s = tmp_path / "layout.json"
    assert not call(
        "sheet",
        plan,
        "--actor-start",
        1,
        "甲",
        250,
        500,
        "--camera",
        1,
        250,
        260,
        "--camera-end",
        250,
        260,
        "--reason",
        "机位落点",
        "-o",
        s,
    )
    sheet = read_json_object(s)
    assert (
        sheet["actors"][0]["point"] == {"x": 250, "y": 500}
        and sheet["cameras"][0]["end"]["y"] == 260
    )
    preview = tmp_path / "proof.json"
    assert not call("preview", plan, "--sheet", s, "-o", preview)
    assert not call("apply", plan, "--preview", preview, "--strict", "-o", tmp_path / "done.json")


@pytest.mark.parametrize(
    "args",
    [
        ["--subject", "person"],
        ["--shot", "1", "--name", "甲"],
        ["--actor-start", "a", "甲", "1", "2"],
        ["--camera-end", 2, 2],
        ["--lock", 2, "--unlock", 1],
        ["--kind", "image"],
        ["--card", "character.c1.1", "--kind", "image"],
        ["--group", 1, "--card", "character.c1.1", "--kind", "audio"],
        ["--group", 1, "--for-shot", 999, "--kind", "audio", "--card", "character.c1.1", "--clear"],
        ["--group", 1, "--card", "character.c1.1", "--kind", "image", "--file", "x.png"],
    ],
)
def test_invalid_cli_combinations(tmp_path: Path, args: list[object]) -> None:
    base = _plan(tmp_path)
    out = tmp_path / "bad.json"
    assert call("sheet", base, *args, "--reason", "核对", "-o", out) == 2 and not out.exists()


@pytest.mark.parametrize(
    ("card", "kind", "path"),
    [
        ("character.c1.1", "image", "../escape.png"),
        ("character.c1.1", "audio", "/invalid.wav"),
        ("scene.s1.v1", "audio", "fake.wav"),
        ("scene.s10.v1", "image", "fake.png"),
        ("character.c1.1", "image", "https://bad/x.png"),
        ("character.c1.1", "image", "fake.wav"),
    ],
)
def test_alternate_is_local_and_requires_known_card(
    tmp_path: Path, card: str, kind: str, path: str
) -> None:
    base = _plan(tmp_path)
    out = tmp_path / "bad.json"
    assert (
        call(
            "sheet",
            base,
            "--reason",
            "无效选择",
            "--group",
            1,
            "--card",
            card,
            "--kind",
            kind,
            "--file",
            path,
            "--media-root",
            tmp_path,
            "-o",
            out,
        )
        == 2
        and not out.exists()
    )


def test_bad_journal_input_redacts_private_data(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    plan = _plan(tmp_path)
    bad = tmp_path / "draft.json"
    out = tmp_path / "out.json"
    for payload in [
        '{"head":"X","head":"PRIVATE-CONTENT"}',
        '{"api_key":"PRIVATE-CONTENT"}',
        '{"reason":"PRIVATE-CONTENT"}',
    ]:
        bad.write_text(payload, encoding="utf-8")
        assert call("preview", plan, "--sheet", bad, "-o", out) == 2 and not out.exists()
        assert "PRIVATE-CONTENT" not in capsys.readouterr().err
