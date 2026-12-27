"""Acceptance for the offline, source-preserving 3E handoff."""

from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from defusedxml.ElementTree import fromstring
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from jiang_theatre import (
    BlockingOptions,
    CameraMark,
    CameraOptions,
    Decision,
    EditSheet,
    EngineOptions,
    MediaEntry,
    MediaManifest,
    Point,
    ProductionGroup,
    ProductionOptions,
    ProductionPlan,
    ReviewSheet,
    TimingOptions,
    analyze_pipeline,
    build_asset_pack,
    build_blocking_plan,
    build_camera_plan,
    build_production_plan,
    group_payload,
    link_pack,
    production_layout_svg,
    production_markdown,
)
from jiang_theatre.importers import read_document
from jiang_theatre.production import Requirement
from jiang_theatre.provenance import digest
from jiang_theatre.security import read_json_object


def _issues(plan: ProductionPlan) -> set[str]:
    return {issue.code for group in plan.groups for issue in group.problems}


def _visible(group: ProductionGroup, index: int) -> list[str]:
    return [
        group.images[i - 1].label
        for i in group.pieces[index].images
        if group.images[i - 1].kind == "person"
    ]


def _check(p: ProductionPlan) -> None:
    stage = p.blocking
    steps = [piece for g in p.groups for piece in g.pieces]
    original = list(stage.camera.timing.iter_pieces())
    assert [key for g in p.groups for key in g.shot_ids] == [s.shot_id for s in stage.camera.shots]
    assert [q.frame_id for q in steps] == list(range(1, len(stage.frames) + 1))
    assert p.groups[0].start_ms == 0 and p.groups[-1].end_ms == stage.total_ms == p.total_ms
    assert len(steps) == len(original) == len(stage.frames)
    assert [
        (q.text, q.line_id, q.source_line, q.span, q.part, q.end_ms - q.start_ms) for q in steps
    ] == [(t.text, t.line_id, t.source_line, t.span, t.part, t.duration_ms) for t in original]
    rows = {r.line_id: r for u in stage.camera.timing.beats.units for r in u.lines}
    for q, f in zip(steps, stage.frames, strict=True):
        row = rows[q.line_id]
        assert (q.start_ms, q.end_ms, q.shot_id, q.timing_id) == (
            f.start_ms,
            f.end_ms,
            f.shot_id,
            f.timing_id,
        )
        assert (q.speaker, q.voice) == (row.speaker, row.voice)
        assert q.emotion == (row.emotion if q.part == 1 else None)
    for g in p.groups:
        assert g.images[0].kind == "scene"
        assert g.pieces[0].local_start_ms == 0 and g.pieces[-1].local_end_ms == g.duration_ms
        assert all(
            tuple(r.number for r in refs) == tuple(range(1, len(refs) + 1))
            for refs in (g.images, g.audios)
        )
        assert all(
            (f.episode, f.scene) == (g.episode, g.scene)
            for f in stage.frames[g.pieces[0].frame_id - 1 : g.pieces[-1].frame_id]
        )
        if p.options.preserve_segments:
            assert len(g.segments) == 1
        if g.group_id not in p.blocked_groups:
            assert p.options.min_ms <= g.duration_ms <= p.options.max_ms
            assert len(g.images) <= p.options.max_images and len(g.audios) <= p.options.max_audios
            assert len(g.shot_ids) <= p.options.max_shots
        for ref in g.images:
            assert ref.frames == tuple(q.frame_id for q in g.pieces if ref.number in q.images)
            if ref.kind == "layout":
                assert (
                    ref.layout_digest == digest(production_layout_svg(p, g.group_id))
                    and ref == g.images[-1]
                )
        for ref in g.audios:
            assert ref.frames == tuple(q.frame_id for q in g.pieces if ref.number == q.audio_number)
            assert all(
                q.speaker_id == ref.card_id for q in g.pieces if q.audio_number == ref.number
            )
    for a, b in pairwise(p.groups):
        assert a.end_ms == b.start_ms
        if a.scene == b.scene:
            assert a.group_id == b.previous_group and a.closing.props == b.opening.props
            assert all(x in b.opening.actors for x in a.closing.actors)
        else:
            assert not b.previous_group and not b.opening.props
    raw = p.model_dump_json(exclude_none=True)
    assert (
        p
        == ProductionPlan.model_validate(json.loads(raw))
        == ProductionPlan.model_validate_json(raw)
    )


@pytest.fixture(scope="module")
def keys() -> ProductionPlan:
    base = Path(__file__).parent / "fixtures"
    d = read_document(base / "blocking.md")
    review = ReviewSheet.model_validate(read_json_object(base / "blocking.review.json"))
    pack = build_asset_pack(d.text, source_map=d.mapping, review=review, strict=True)
    camera = build_camera_plan(
        d.text,
        source_map=d.mapping,
        timing_options=TimingOptions(pace_mode="standard", segment_ms=8000),
    )
    old = build_blocking_plan(camera, original=d.text, source_map=d.mapping)
    snapshot = old.model_dump_json()
    stage = link_pack(old, pack, d.text, source_map=d.mapping)
    assert old.model_dump_json() == snapshot and not old.pack
    assert (
        old.camera.shots == stage.camera.shots
        and old.camera.timing.episodes == stage.camera.timing.episodes
    )
    return build_production_plan(
        stage, options=ProductionOptions(max_ms=8000, require_audio=True), strict=True
    )


def test_group_clocks_assets_and_one_reference_per_object(keys: ProductionPlan) -> None:
    assert (
        keys.total_ms == 36440
        and len(keys.groups) == 6
        and len(keys.missing) == 7
        and not keys.blocked_groups
    )
    assert [g.duration_ms for g in keys.groups] == [6744, 7816, 6256, 5822, 6205, 3597]
    assert all(r.label != "值班员" for g in keys.groups for r in g.images)
    g = keys.trace_group(3)
    assert g.shot_ids == (7, 8) and [x.source_line for x in g.pieces] == [10, 11, 12]
    assert [x.kind for x in g.images] == ["scene", "person", "person", "prop", "layout"]
    assert g.images[3].card_id == "prop.p10.1.v1" and g.images[3].frames == (7, 8)
    assert [x.images for x in g.pieces] == [(1, 2, 4, 5), (1, 2, 3, 4), (1, 3)]
    assert [x.audio_number for x in g.pieces] == [None, None, 1]
    assert g.audios[0].card_id == "character.c1.1"
    assert not g.opening.props and g.closing.props[0].holder == "林晓"
    assert keys.trace_group(4).closing.props[0].anchor == "桌上"
    assert not any(r.kind == "prop" for r in keys.trace_group(5).images)
    assert g.pieces[-1].text == "明天开门的人就不是我了。"
    assert keys.trace_group(6).pieces[0].channel == "远端" and keys.trace_group(6).pieces[
        0
    ].images == (1,)
    assert all(r.label != "林晓" for r in keys.trace_group(6).images)
    assert keys.trace_group(6).audios[0].label == "林晓"
    assert "待补媒体 7 项" in production_markdown(keys)
    keys.require_clear()
    with pytest.raises(ValueError, match="缺少"):
        keys.require_clear(media=True)
    _check(keys)


def test_layout_is_before_action_not_a_previous_or_later_ending(keys: ProductionPlan) -> None:
    g3 = production_layout_svg(keys, 3)
    g4 = production_layout_svg(keys, 4)
    assert "钥匙" not in g3 and "钥匙" in g4 and "桌上" not in g4
    assert "林晓　/　图3" in g3 and "程舟　/　图2" in g3
    assert "林晓　/　图2" in g4 and "程舟　/　图3" in g4
    assert keys.groups[0].opening.actors[0].pose == "站立"
    assert "程舟" not in [p.name for p in keys.groups[0].opening.actors]
    assert all(a.name != "林晓" for a in keys.groups[4].closing.actors)
    for svg in (g3, g4):
        root = fromstring(svg)
        assert all(
            node.tag.rsplit("}", 1)[-1] in {"svg", "title", "rect", "g", "text", "path", "circle"}
            for node in root.iter()
        )
    with pytest.raises(ValueError):
        production_layout_svg(keys, 1)
    without = build_production_plan(keys.blocking, options=ProductionOptions(include_layout=False))
    assert not any(r.kind == "layout" for g in without.groups for r in g.images)
    assert without.groups[2].opening == keys.groups[2].opening
    _check(without)


def test_first_static_pose_not_last_and_no_future_entrance() -> None:
    p = build_production_plan("人物：甲、乙\n（甲坐在窗边，站起，乙走进房间。）")
    g = p.groups[0]
    assert [(a.name, a.pose) for a in g.opening.actors] == [("甲", "坐姿")]
    assert g.closing.actors[0].pose == "站立" and len(g.closing.actors) == 2
    assert g.images[-1].kind != "layout"


def test_recut_keeps_all_original_speech(keys: ProductionPlan) -> None:
    p = build_production_plan(
        keys.blocking,
        options=ProductionOptions(preserve_segments=False, max_ms=15000, require_audio=True),
        strict=True,
    )
    assert [g.duration_ms for g in p.groups] == [6744, 14072, 12027, 3597]
    assert p.groups[1].segments == (2, 3) and p.groups[2].segments == (4, 5)
    assert p.total_ms == keys.total_ms and p.blocking_digest == keys.blocking_digest
    _check(p)


@pytest.mark.parametrize(
    ("tag", "changes"),
    [
        ("too_short", {"min_ms": 4000}),
        ("too_many_images", {"max_images": 2}),
        ("too_many_audios", {"require_audio": True, "max_audios": 0}),
    ],
)
def test_failures_are_diagnostic_without_omissions(
    keys: ProductionPlan, tag: str, changes: dict[str, Any]
) -> None:
    p = build_production_plan(keys.blocking, options=ProductionOptions.model_validate(changes))
    assert tag in _issues(p) and p.blocked_groups
    with pytest.raises(ValueError, match="阻断|生产计划错误"):
        p.require_clear()
    _check(p)


def test_long_singleton_preserved_and_budget_error(rain_script: str) -> None:
    c = build_camera_plan(
        rain_script,
        timing_options=TimingOptions(segment_ms=15000, target_ms=1000),
        options=CameraOptions(density="sparse"),
    )
    b = build_blocking_plan(c)
    p = build_production_plan(b, options=ProductionOptions(max_ms=4000))
    assert {"budget", "too_long", "no_pack"} <= _issues(p)
    assert all(len(g.shot_ids) == 1 for g in p.groups if g.duration_ms > 4000)
    assert p.total_ms == c.total_ms and "上游提示" in production_markdown(p)
    _check(p)


def test_missing_pack_does_not_guess_bindings() -> None:
    text = "甲：我不在这里。\n乙：知道了。"
    b = build_blocking_plan(text)
    p = build_production_plan(b)
    assert p.blocked_groups == (1,) and "no_pack" in _issues(p) and not p.missing
    assert all(not r.card_id for g in p.groups for r in g.images)
    with pytest.raises(ValueError):
        build_production_plan(b, pack=build_asset_pack(text))
    with pytest.raises(ValueError):
        build_production_plan(b, engine_options=EngineOptions())
    with pytest.raises(ValueError):
        build_production_plan(b, strict=True)
    with pytest.raises(ValueError):
        link_pack(b, build_asset_pack(text, options=EngineOptions(seed="x")), text)
    with pytest.raises(ValueError):
        link_pack(b, build_asset_pack(text), text + "改稿")
    with pytest.raises(ValueError):
        p.verify_blocking(build_blocking_plan("甲：换了。"))
    p.verify_blocking(b)


def test_station_look_and_prop_versions_are_piece_local(fixtures_dir: Path) -> None:
    text = (fixtures_dir / "continuity.md").read_text(encoding="utf-8")
    review = ReviewSheet.model_validate(read_json_object(fixtures_dir / "continuity.review.json"))
    v1 = build_asset_pack(text, review=review, strict=True)
    edits = EditSheet.model_validate(read_json_object(fixtures_dir / "pack.edits.json"))
    pack = build_asset_pack(text, previous=v1, edits=edits, strict=True)
    p = build_production_plan(
        text, pack=pack, options=ProductionOptions(max_ms=8000, require_audio=True), strict=True
    )
    assert len(p.groups) == 3 and p.total_ms == 12541
    ref_by_line = {
        x.source_line: [g.images[k - 1].card_id for k in x.images]
        for g in p.groups
        for x in g.pieces
    }
    assert ref_by_line[4] == ["scene.s1.v1", "look.c1.1.v1"] and "prop.p5.1.v1" in ref_by_line[5]
    assert ref_by_line[10] == ["scene.s1.v2"] and "prop.p5.1.v1" in ref_by_line[11]
    assert ref_by_line[12] == ["scene.s1.v2", "character.c2.3"]
    assert ref_by_line[16] == ["scene.s1.v1", "look.c1.1.v2"] and ref_by_line[18] == ref_by_line[16]
    assert ref_by_line[17] == ["scene.s1.v1", "character.c1.2", "prop.p5.1.v2"]
    assert (
        p.groups[-1].audios[0].card_id == "character.c1.1"
        and p.groups[-1].pieces[-1].speaker == "林总"
    )
    assert p.groups[0].audios[0].card_id != p.groups[1].audios[0].card_id
    revisions = {c.id: c.revision for c in pack.cards}
    assert all(
        r.revision == revisions[r.card_id]
        for g in p.groups
        for r in (*g.images, *g.audios)
        if r.card_id
    )
    assert any(r.revision == 2 for g in p.groups for r in g.images)
    with pytest.raises(ValueError):
        build_production_plan(p.blocking, pack=v1)
    with pytest.raises(ValueError):
        link_pack(p.blocking, v1, text)
    _check(p)


def test_listener_is_not_the_speaker_and_onsite_aliases_use_identity_audio() -> None:
    text = "甲：你先走吧。\n乙：好。我一直在这个地方等了你很久很久。这次我决定不再等下去了。"
    p = build_production_plan(text, options=ProductionOptions(require_audio=True), strict=True)
    g = p.groups[0]
    listener = g.pieces[-1]
    assert _visible(g, -1) == ["甲"] and listener.speaker == "乙" and listener.channel == "画外续声"
    assert g.audios[listener.audio_number - 1].label == "乙"
    assert (
        g.audios[listener.audio_number - 1].character_id
        != g.images[listener.images[-1] - 1].character_id
    )
    _check(p)


def test_remote_vo_and_mixed_voice_do_not_fill_a_face() -> None:
    p = build_production_plan(
        "内 大厅 日\n甲：他出门了。\n乙内心OS：我知道。\n（甲拿起手机。）",
        options=ProductionOptions(require_audio=True),
    )
    g = p.groups[0]
    assert (
        g.pieces[1].channel == "画外音" and g.pieces[1].images == (1,) and g.audios[1].label == "乙"
    )
    assert not any(ref.label == "乙" for ref in g.images)
    q = build_production_plan(
        "甲（电话里）：来。\n甲（拿起手机）：走。",
        options=ProductionOptions(require_audio=True),
        strict=True,
    )
    assert len(q.blocking.camera.shots) == 1 and [v.channel for v in q.groups[0].pieces] == [
        "远端",
        "画外续声",
    ]
    assert q.groups[0].pieces[0].images == (1,) and len(q.groups[0].pieces[1].images) == 3
    assert len(q.groups[0].audios) == 1
    _check(q)


def test_unattributed_subtitles_are_not_cast(tmp_path: Path) -> None:
    src = tmp_path / "n.srt"
    src.write_text("1\n00:00:01,000 --> 00:00:03,000\nThe phone is missing.\n", encoding="utf-8")
    doc = read_document(src)
    p = build_production_plan(doc.text, source_map=doc.mapping)
    assert "anonymous" in _issues(p) and not p.blocked_groups
    g = p.groups[0]
    assert not g.audios and len(g.images) == 1 and g.pieces[0].speaker is None
    assert group_payload(p, 1)["origins"][0]["origin"]["start_ms"] == 1000
    b = build_production_plan(p.blocking, options=ProductionOptions(require_audio=True))
    assert b.blocked_groups == (1,) and not b.groups[0].audios


def test_cannot_invent_a_speaker_for_a_wrist_or_a_prop() -> None:
    p = build_production_plan(
        "甲：他拿起手机了。\n乙：我知道。\n（乙没有拿起手机。）\n（甲说“拿起钥匙”。）"
    )
    assert not [r for g in p.groups for r in g.images if r.kind == "prop"]
    p = build_production_plan("甲（拿起手机）：" + ("我来把这件事说明白。" * 12))
    assert sum(r.kind == "prop" for g in p.groups for r in g.images) == 1
    assert sum(x.emotion is not None for g in p.groups for x in g.pieces) == 1
    assert all(x.part == 1 or len(x.images) == 2 for g in p.groups for x in g.pieces)
    _check(p)


def test_version_conflict_splits_between_shots_or_blocks_inside_a_shot() -> None:
    p = build_production_plan(
        "甲：等一下。\n（甲身穿白衬衫。）\n甲：我说的是昨天。\n（甲换上黑色风衣。）\n甲：今天我要出门。",
        strict=True,
    )
    assert [[r.card_id for r in g.images if r.kind == "person"] for g in p.groups] == [
        ["character.c1.1"],
        ["look.c1.1.v1"],
        ["look.c1.1.v2"],
    ]
    conflict = build_production_plan("甲：你好。\n甲（换上黑色风衣）：好。")
    assert "version_conflict" in _issues(conflict) and len(conflict.groups) == 1
    _check(conflict)


def test_actor_does_not_leak_to_the_next_piece_of_an_action_shot() -> None:
    p = build_production_plan("人物：甲、乙\n甲：他来了。\n（乙抬头。）\n（甲坐下。）\n乙：是他。")
    rows = {
        x.source_line: (x.shot_id, _visible(g, n)) for g in p.groups for n, x in enumerate(g.pieces)
    }
    assert rows[3][0] == rows[4][0] and rows[3][1] == ["乙"] and rows[4][1] == ["甲"]
    _check(p)


def test_split_action_does_not_introduce_future_clothes_early() -> None:
    text = "甲：你好。\n（甲走向窗边。" + ("风吹过窗台。" * 60) + "甲换上黑色风衣。）\n甲：好。"
    p = build_production_plan(text, options=ProductionOptions(max_shots=1))
    early = p.groups[1]
    later = p.groups[-2]
    assert early.pieces[0].source_line == later.pieces[0].source_line == 2
    assert early.images[1].card_id == "character.c1.1" and later.images[1].card_id == "look.c1.1.v1"
    assert "黑色风衣" in later.pieces[0].text
    _check(p)


def test_unseen_partner_and_missing_prop_require_review() -> None:
    p = build_production_plan("甲：你看。\n乙（看向丙）：就在这里。\n丙：什么？")
    assert "missing_performer" in _issues(p) and p.blocked_groups
    p = build_production_plan("甲：你好。\n（甲撕碎协议。）")
    assert "unknown_prop" in _issues(p) and p.groups[0].images[-1].status == "unresolved"
    with pytest.raises(ValueError):
        p.require_clear()


def test_look_at_a_prop_is_not_an_extra_face() -> None:
    p = build_production_plan("甲：请等我。\n（甲看向手机。）\n乙：你在等什么？")
    assert p.blocking.camera.shots[1].angle == "主观"
    assert not _visible(p.groups[0], 1) and p.groups[0].pieces[1].images[0] == 1
    _check(p)


def test_changed_prop_is_not_a_second_instance() -> None:
    text = "人物：甲、乙\n（甲拿起手机。）\n甲：收好。\n（甲摔碎手机。）"
    raw = build_asset_pack(text)
    review = raw.review.model_copy(
        update={"decisions": (Decision(left="p2.1", right="p4.1", decision="same"),)}
    )
    pack = build_asset_pack(text, review=review, strict=True)
    p = build_production_plan(text, pack=pack, strict=True)
    assert [[r.card_id for r in g.images if r.kind == "prop"] for g in p.groups] == [
        ["prop.p2.1.v1"],
        ["prop.p2.1.v2"],
    ]
    assert p.groups[-1].closing.props[0].condition == "damaged"
    assert p.groups[-1].opening.props[0].condition != "damaged"
    _check(p)


def test_unresolved_identity_and_spatial_issues_are_not_hidden() -> None:
    p = build_production_plan("人物：甲、乙\n（甲拿起钥匙。）\n（甲将钥匙递给乙。）")
    assert "pending_identity" in _issues(p) and p.blocked_groups
    text = "甲：你好。\n乙：我在这里。\n甲：你怎么了？"
    pack = build_asset_pack(text)
    cam = build_camera_plan(analyze_pipeline(text, pack=pack).plan)
    opts = BlockingOptions(cameras=(CameraMark(shot_id=3, start=Point(x=500, y=650)),))
    stage = build_blocking_plan(cam, options=opts, pack=pack)
    q = build_production_plan(stage)
    assert stage.error_count and q.blocked_groups and "spatial" in _issues(q)
    assert "越过对话轴" in production_markdown(q)


def test_packless_and_wrong_manifest_rejected(keys: ProductionPlan) -> None:
    pack = keys.blocking.pack
    assert pack
    entry = MediaEntry(
        card_id="character.c1.1", revision=1, kind="audio", path="ref.wav", size=8, sha256="0" * 64
    )
    m = MediaManifest(
        kind="jiang-theatre-production-media",
        schema_version="1.0",
        entries=(entry,),
        pack_digest=pack.fingerprint(),
    )
    with pytest.raises(ValueError):
        build_production_plan(build_blocking_plan("甲：再见。"), manifest=m)
    with pytest.raises(ValueError):
        build_production_plan(
            keys.blocking, manifest=m.model_copy(update={"pack_digest": "1" * 64})
        )
    p = build_production_plan(keys.blocking, manifest=m)
    assert p.groups[0].audios[0].status == "listed" and p.groups[0].audios[0].media_index == 1
    assert not any(k == "audio" for k, _ in p.missing)
    with pytest.raises(ValueError):
        p.require_clear(media=True)
    _check(p)


def test_hand_off_is_one_group_only(keys: ProductionPlan) -> None:
    payload = group_payload(keys, 3)
    text = json.dumps(payload, ensure_ascii=False)
    assert "我上车了" not in text and "我在这里等了" not in text
    assert "程舟将钥匙递给林晓" in text and "明天开门的人" in text
    assert [s["shot_id"] for s in payload["camera"]] == [7, 8]
    assert {r["id"] for r in payload["cards"]} == {
        "scene.s1.v1",
        "character.c1.1",
        "character.c1.2",
        "prop.p10.1.v1",
    }
    assert all("uses" not in r and "prompts" in r for r in payload["cards"])
    assert [f["source_line"] for f in payload["stage_frames"]] == [10, 11, 12]
    assert [s["origin"]["start"] for s in payload["origins"]] == [10, 11, 12]
    assert payload["layout_svg"] == production_layout_svg(keys, 3) and payload["media"] == []
    assert group_payload(keys, 1)["layout_svg"] is None
    remote = group_payload(keys, 6)
    assert next(x["prompts"] for x in remote["cards"] if x["id"] == "character.c1.1") is None
    with pytest.raises(ValueError):
        build_production_plan(
            keys.blocking, options=keys.options.model_copy(update={"max_shots": 0})
        )
    for n in [0, True, -1, 1.0, 7]:
        with pytest.raises(ValueError):
            keys.trace_group(n)


@pytest.mark.parametrize(
    "field",
    [
        "group",
        "cut",
        "scene",
        "id",
        "segment",
        "start",
        "end",
        "part",
        "origin",
        "speaker",
        "text",
        "time",
        "audio",
        "ref",
        "media_index",
        "basis",
        "opening",
        "closing",
        "cost",
        "missing",
        "dup",
        "group_id",
        "context_digest",
        "stage_digest",
        "options",
        "flag",
        "layout_digest",
        "holder",
        "wrong_card",
        "revision",
        "issue",
        "image_order",
        "time_gap",
        "local",
        "source_line",
    ],
)
def test_modified_proposal_is_rejected(keys: ProductionPlan, field: str) -> None:
    raw = keys.model_dump(mode="json", exclude_none=True)
    groups = raw["groups"]
    g = groups[2]
    s = g["pieces"][-1]
    r = g["images"][1]
    match field:
        case "group":
            g["previous_group"] = 1
        case "cut":
            g["shot_ids"] = [7, 9]
        case "scene":
            g["scene"] = 2
        case "id":
            s["frame_id"] = 4
        case "segment":
            g["segments"] = [1]
        case "start":
            g["start_ms"] += 1
        case "end":
            g["end_ms"] += 1
        case "part":
            s["part"] = 2
        case "origin":
            s["line_id"] = 3
        case "speaker":
            s["speaker"] = "程舟"
        case "text":
            s["text"] = "X" + s["text"][1:]
        case "time":
            s["end_ms"] += 10
        case "audio":
            s["audio_number"] = 99
        case "ref":
            r["frames"] = [1]
        case "media_index":
            r["media_index"] = 1
        case "basis":
            r["reasons"] = ["voice"]
        case "opening":
            g["opening"]["actors"][0]["point"]["x"] += 1
        case "closing":
            g["closing"]["camera"]["x"] += 1
        case "cost":
            s["images"] = [1, 5, 3]
        case "missing":
            groups.pop()
        case "dup":
            g["pieces"].append(s)
        case "group_id":
            g["group_id"] = 999
        case "context_digest":
            raw["context_digest"] = "0" * 64
        case "stage_digest":
            raw["blocking_digest"] = "1" * 64
        case "options":
            raw["options"]["max_ms"] = 12000
        case "flag":
            raw["ready"] = True
        case "layout_digest":
            g["images"][-1]["layout_digest"] = "0" * 64
        case "holder":
            g["closing"]["props"][0]["holder"] = "其他人"
        case "wrong_card":
            r["card_id"] = "look.c2.1.v1"
        case "revision":
            r["revision"] += 1
        case "issue":
            g["problems"] = []
        case "image_order":
            g["images"].reverse()
        case "time_gap":
            groups[0]["pieces"][0]["start_ms"] = 1
        case "local":
            s["local_start_ms"] += 1
        case "source_line":
            s["source_line"] = 99
    with pytest.raises(ValidationError):
        ProductionPlan.model_validate(raw)


@pytest.mark.parametrize(
    "args",
    [
        {"number": False},
        {"revision": False},
        {"frames": [2, 1]},
        {"status": "derived"},
        {"character_id": "scene.s1.v1"},
        {"card_id": "prop.p1.2.v1"},
        {"card_id": None},
        {"reasons": ["voice", "voice"]},
    ],
)
def test_requirement_is_strict(keys: ProductionPlan, args: dict[str, Any]) -> None:
    data = keys.groups[0].images[1].model_dump(mode="json")
    with pytest.raises(ValidationError):
        Requirement.model_validate({**data, **args})


@settings(max_examples=24, deadline=None)
@given(
    st.lists(
        st.sampled_from(
            [
                "甲：等一下。",
                "甲：你来了。",
                "乙（电话里）：早。",
                "（甲走到窗边。）",
                "（乙坐下。）",
                "（甲拿起手机。）",
                "乙内心OS：我还记得。",
                "（乙没有拿起手机。）",
                "（甲离开房间。）",
            ]
        ),
        min_size=1,
        max_size=12,
    ),
    st.integers(4000, 16000),
    st.booleans(),
)
def test_replay_is_lossless(lines: list[str], limit: int, hold: bool) -> None:
    text = "内 门厅 日\n人物：甲、乙\n" + "\n".join(lines)
    opts = ProductionOptions(max_ms=limit, require_audio=True, preserve_segments=hold)
    p = build_production_plan(text, options=opts)
    assert p == build_production_plan(p.blocking, options=opts)
    _check(p)
