"""End-to-end preflight. Temporary container fixtures are not real art or voice recordings."""

from __future__ import annotations

import json
import struct
import wave
import zlib
from pathlib import Path

import pytest
from defusedxml.ElementTree import fromstring

from jiang_theatre import (
    BlockingPlan,
    EngineOptions,
    ProductionPlan,
    group_payload,
    production_markdown,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object
from jiang_theatre.storage import ProjectStore


def _run(*args: str | Path) -> int:
    return main(["production", *map(str, args)])


def _png(sample: int) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes([0, sample])))
        + chunk(b"IEND", b"")
    )


def _fixture(tmp_path: Path, fixtures_dir: Path) -> tuple[Path, Path, Path, Path]:
    src, review = fixtures_dir / "blocking.md", fixtures_dir / "blocking.review.json"
    t, cam, old, pack, linked = [
        tmp_path / (n + ".json") for n in ("t", "cam", "old", "pack", "linked")
    ]
    assert not main(
        [
            "timing",
            "plan",
            str(src),
            "--pace-mode",
            "standard",
            "--segment-seconds",
            "8",
            "-o",
            str(t),
        ]
    )
    assert not main(["camera", "plan", "--timing", str(t), "-o", str(cam)])
    assert not main(
        ["blocking", "plan", "--camera", str(cam), "--source", str(src), "-o", str(old)]
    )
    assert not main(
        ["pack", "build", str(src), "--review", str(review), "--strict", "-o", str(pack)]
    )
    assert not _run("link", old, "--source", src, "--pack", pack, "-o", linked)
    return src, old, pack, linked


def test_link_then_check_export_and_overwrite_boundary(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src, old, pack, linked = _fixture(tmp_path, fixtures_dir)
    originals = {f: f.read_bytes() for f in (src, old, pack, linked)}
    data, report, svg, payload, failed = [
        tmp_path / f for f in ("plan.json", "report.md", "g3.svg", "g3.json", "failed.json")
    ]
    args = [
        "plan",
        "--blocking",
        linked,
        "--pack",
        pack,
        "--strict",
        "--require-audio",
        "--max-ms",
        "8000",
    ]
    assert not _run(*args, "-o", data)
    assert not _run(
        "check", data, "--blocking", linked, "--pack", pack, "--source", src, "--strict"
    )
    assert (
        _run("check", data, "--blocking", old) == 2
        and _run("check", data, "--source", fixtures_dir / "camera.md") == 2
    )
    assert not _run("report", data, "-o", report)
    p = ProductionPlan.model_validate(read_json_object(data))
    assert report.read_text(encoding="utf-8") == production_markdown(p)
    assert not _run("map", data, "--group", "3", "-o", svg)
    assert (
        fromstring(svg.read_bytes()).tag.endswith("svg")
        and _run("map", data, "--group", "1", "-o", tmp_path / "bad.svg") == 2
    )
    assert _run("map", data, "--group", "3", "-o", failed) == 2
    capsys.readouterr()
    assert not _run("trace", data, "--group", "3")
    trace = json.loads(capsys.readouterr().out)
    assert not _run("export", data, "--group", "3", "--strict", "-o", payload)
    assert read_json_object(payload) == trace == group_payload(p, 3)
    assert trace["layout_svg"] == svg.read_text(encoding="utf-8")
    assert _run("trace", data, "--group", "0") == 2
    assert (
        _run("link", old, "--source", fixtures_dir / "camera.md", "--pack", pack, "-o", failed) == 2
    )
    assert _run("plan", "--blocking", old, "--pack", pack, "-o", failed) == 2
    assert _run("plan", "--blocking", old, "--strict", "-o", failed) == 2
    assert _run("plan", "--blocking", linked, "--max-images", "1", "--strict", "-o", failed) == 2
    assert _run("plan", "--blocking", linked, "--min-ms", "4000", "--strict", "-o", failed) == 2
    assert (
        _run("export", data, "--group", "3", "--require-media", "-o", failed) == 2
        and not failed.exists()
    )
    assert _run("check", data, "--media-root", tmp_path) == 2
    for path, content in originals.items():
        assert _run(*args, "-o", path) == 2 and path.read_bytes() == content
    raw = read_json_object(data)
    raw["groups"][0]["images"][0]["revision"] += 1
    broken = tmp_path / "tamper.json"
    broken.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    assert _run("report", broken, "-o", failed) == 2 and not failed.exists()


def test_media_gate_never_confuses_metadata_with_verified_files(
    tmp_path: Path, fixtures_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, _, pack, linked = _fixture(tmp_path, fixtures_dir)
    refs = tmp_path / "素材"
    refs.mkdir()
    manifest, empty, out, bad, task = [
        tmp_path / n for n in ("media.json", "empty.json", "ok.json", "fail.json", "g.json")
    ]
    assert not _run("scan", "--pack", pack, "--media-root", refs, "-o", empty)
    assert not read_json_object(empty)["entries"]
    cmd = ["plan", "--blocking", linked, "--require-audio", "--media-root", refs, "--require-media"]
    assert _run(*cmd, "--manifest", empty, "-o", bad) == 2 and not bad.exists()
    b = BlockingPlan.model_validate(read_json_object(linked))
    assert b.pack
    for i, card in enumerate(b.pack.cards, 1):
        (refs / (card.id + ".png")).write_bytes(_png(i))
        if card.kind == "character":
            with wave.open(str(refs / (card.id + ".wav")), "wb") as audio:
                audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                audio.writeframes(b"\x00\x00" * i)
    assert _run("scan", "--pack", pack, "--media-root", refs, "-o", manifest) == 0
    assert not _run(*cmd, "--manifest", manifest, "-o", out)
    p = ProductionPlan.model_validate(read_json_object(out))
    assert not p.missing and not p.blocked_groups and p.manifest and len(p.manifest.entries) == 9
    assert not _run("check", out, "--manifest", manifest, "--media-root", refs, "--require-media")
    assert _run("check", out, "--manifest", empty) == 2
    assert _run("check", out, "--require-media") == 2
    assert not _run(
        "export", out, "--group", "6", "--require-media", "--media-root", refs, "-o", task
    )
    payload = read_json_object(task)
    assert {e["entry"]["path"] for e in payload["media"]} == {
        "scene.s2.v1.png",
        "character.c1.2.png",
        "character.c1.1.wav",
        "character.c1.2.wav",
    }
    assert str(tmp_path) not in task.read_text(encoding="utf-8")
    assert "清单已列" in production_markdown(p)
    assert all(
        (r.media_index and p.manifest.entries[r.media_index - 1].card_id == r.card_id)
        or r.kind == "layout"
        for g in p.groups
        for r in (*g.images, *g.audios)
    )
    # A syntactically valid, same-size PNG with different content must not pass.
    (refs / "scene.s2.v1.png").write_bytes(_png(76))
    capsys.readouterr()
    assert not _run("check", out, "--strict")
    assert "未读取本地媒体" in capsys.readouterr().out
    assert _run("check", out, "--media-root", refs) == 2
    assert (
        _run("export", out, "--group", "6", "--require-media", "--media-root", refs, "-o", bad) == 2
        and not bad.exists()
    )
    assert _run(*cmd, "--manifest", manifest, "-o", bad) == 2 and not bad.exists()


def test_direct_source_readonly_project_and_diagnostic_modes(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    src = fixtures_dir / "blocking.md"
    doc = read_document(src)
    library = ProjectStore(tmp_path / "library.json")
    first = library.create(
        "test", script=doc, options=EngineOptions(seed="repeatable", segment_seconds=20)
    )
    library.create("second", script="甲：你好。")
    snapshot = library.path.read_bytes()
    a, b, c, invalid = (tmp_path / (n + ".json") for n in "abcd")
    assert not _run(
        "plan", "--library", library.path, "--id", first.id, "--no-layout", "--regroup", "-o", a
    )
    p = ProductionPlan.model_validate(read_json_object(a))
    assert p.blocking.camera.timing.options.segment_ms == 20000
    assert not p.options.preserve_segments and all(
        r.kind != "layout" for g in p.groups for r in g.images
    )
    assert (
        _run("check", a, "--strict") == 2
        and _run("export", a, "--group", "1", "--strict", "-o", invalid) == 2
    )
    assert "待确认" in production_markdown(p)
    assert not _run("plan", "--library", library.path, "--strict", "-o", b)
    assert not _run("plan", src, "-o", c)
    assert _run("plan", src, "--id", "1", "-o", invalid) == 2 and not invalid.exists()
    assert _run("plan", src, "--min-ms", "4001", "--max-ms", "4000", "-o", invalid) == 2
    assert _run("plan", "--library", library.path, "-o", library.path) == 2
    assert library.path.read_bytes() == snapshot


@pytest.mark.parametrize(
    "payload",
    [
        '{"api_key":"SENSITIVE-VALUE"}',
        '{"revision":1,"revision":2}',
        '{"max_ms":Infinity}',
        '{"unknown":false}',
    ],
)
def test_json_boundaries_and_redaction(
    tmp_path: Path, payload: str, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "invalid.json"
    src.write_text(payload, encoding="utf-8")
    out = tmp_path / "hand.json"
    assert _run("export", src, "--group", "1", "-o", out) == 2
    assert not out.exists() and "SENSITIVE-VALUE" not in capsys.readouterr().err


def test_source_pack_mismatch_and_unknown_card_refused(tmp_path: Path, fixtures_dir: Path) -> None:
    src, old, pack, linked = _fixture(tmp_path, fixtures_dir)
    different = tmp_path / "other.json"
    data = tmp_path / "p.json"
    assert not main(["pack", "build", str(src), "-o", str(different)])
    assert not _run("plan", src, "--pack", pack, "--strict", "-o", data)
    assert _run("check", data, "--pack", different) == 2
    assert (
        _run("link", linked, "--source", src, "--pack", different, "-o", tmp_path / "out.json") == 2
    )
    assert not _run("plan", "--blocking", old, "-o", tmp_path / "unlinked.json")
    assert _run("check", tmp_path / "unlinked.json", "--strict") == 2
    assert not _run("link", old, "--source", src, "--pack", pack, "-o", tmp_path / "repeat.json")
    assert (tmp_path / "repeat.json").read_bytes() == linked.read_bytes()
