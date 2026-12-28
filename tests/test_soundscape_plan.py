"""Keep the voice, the pauses and the approved time of each original utterance."""

from __future__ import annotations

import json
from itertools import groupby
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from jiang_theatre import (
    ActingEdit,
    ActingOptions,
    DirectorSheet,
    EngineOptions,
    ProductionOptions,
    ReviewSheet,
    SoundPlan,
    acting_group_payload,
    acting_trace,
    apply_revision,
    build_acting_plan,
    build_asset_pack,
    build_lighting_plan,
    build_production_plan,
    build_sound_plan,
    restore_sheet,
    sound_diff_markdown,
    sound_group_payload,
    sound_markdown,
    sound_trace,
)
from jiang_theatre.importers import read_document
from jiang_theatre.pacing import PRESETS
from jiang_theatre.security import read_json_object
from jiang_theatre.soundscape import SoundFrame, VoiceMark, VoiceWindow
from jiang_theatre.soundscape.contracts import SoundEdit, SoundOptions


@pytest.fixture(scope="module")
def station() -> SoundPlan:
    return build_sound_plan(
        (Path(__file__).parent / "fixtures/sound.md").read_text(encoding="utf-8"), strict=True
    )


@pytest.fixture(scope="module")
def letter() -> SoundPlan:
    return build_sound_plan(
        (Path(__file__).parent / "fixtures/acting.md").read_text(encoding="utf-8"), strict=True
    )


def test_from_offscreen_to_sync_does_not_restart_the_line(letter: SoundPlan) -> None:
    a, b, c, d = letter.frames[5:9]
    assert [x.continued_from for x in (a, b, c, d)] == [None, 6, 7, 8]
    assert [x.channel for x in (a, b, c, d)] == ["同期", "画外续声", "同期", "同期"]
    assert letter.acting.frame(7).actors[0].name == "林晓"
    assert all(
        x.speaker == "程舟"
        and x.speaker_id == a.speaker_id
        and x.delivery
        and x.delivery.tone == "choked"
        for x in (a, b, c, d)
    )
    assert [x.window.gap_ms for x in (a, b, c, d)] == [0, 0, 0, 250]
    assert [x.window.reaction_ms for x in (a, b, c, d)] == [350, 0, 0, 0]
    assert [sum(p.ms for p in x.window.pauses) for x in (a, b, c, d)] == [240, 260, 130, 240]
    assert all(x.window.rate_percent == 100 for x in (a, b, c, d))
    assert letter.frame(16).delivery and letter.frame(16).text == "晚安。"
    assert letter.frame(17).route == "phone"


def test_original_voice_tags_and_environment(station: SoundPlan) -> None:
    assert station.total_ms == 37974
    assert [station.frame(k).route for k in (5, 6, 11, 16, 17, 18)] == [
        "os",
        "os",
        "phone",
        "broadcast",
        "radio",
        "vo",
    ]
    assert station.frame(5).marker == "OS" and station.frame(5).speaker == "苏禾"
    assert station.frame(4).content == station.frame(13).content == "hold"
    assert not station.frame(13).delivery and station.frame(13).window.speech_ms == 0
    assert station.frame(3).window.reaction_ms == 820
    assert station.frame(15).delivery and station.frame(15).channel == "同期"
    call = station.frame(11).delivery
    assert call and call.tone == "tense"
    assert {q.kind for f in station.frames for q in f.cues} == {
        "ambience",
        "effect",
        "breath",
        "pause",
        "silence",
    }
    assert len([c for f in station.frames for c in f.cues]) == 7
    response = station.frame(3).delivery
    assert response and response.stress and response.stress.excerpt == "没有"
    assert (response.tone, response.basis) == ("quiet", "explicit")
    assert (
        station.retune(opts(station, frame_id=3, tone="angry")).track.issues[0].code == "conflict"
    )


def opts(p: SoundPlan, **patch: Any) -> SoundOptions:
    return SoundOptions(
        expected_context=p.input_digest,
        edits=(SoundEdit.model_validate({"reason": "示范", **patch}),),
    )


def _invariants(p: SoundPlan) -> None:
    cut = p.acting.grade.lighting.book.current
    timing = p.acting.grade.lighting.book.base.blocking.camera.timing
    rows = {r.line_id: r for u in timing.beats.units for r in u.lines}
    pieces = (z for group in cut.groups for z in group.pieces)
    assert p.total_ms == cut.total_ms == sum(f.window.total_ms for f in p.frames)
    assert (
        p
        == SoundPlan.model_validate_json(p.model_dump_json(exclude_none=True))
        == p.retune(p.options)
    )
    for f, z, t in zip(p.frames, pieces, timing.iter_pieces(), strict=True):
        w = f.window
        e = t.estimate
        assert (
            f.frame_id,
            f.shot_id,
            f.timing_id,
            f.source_line,
            f.line_id,
            f.part,
            f.speaker,
            f.speaker_id,
            f.channel,
            f.audio_number,
        ) == (
            z.frame_id,
            z.shot_id,
            z.timing_id,
            z.source_line,
            z.line_id,
            z.part,
            z.speaker,
            z.speaker_id,
            z.channel,
            z.audio_number,
        )
        assert (f.span, f.text, f.start_ms, f.end_ms, f.direction) == (
            z.span,
            z.text,
            z.start_ms,
            z.end_ms,
            z.emotion,
        )
        assert w.total_ms == z.end_ms - z.start_ms and w.reaction_ms == e.reaction_ms
        assert w.minimum_speech_ms <= w.speech_ms <= w.natural_speech_ms
        if f.channel == "无对白":
            assert not f.delivery and not w.speech_ms and not w.gap_ms and not f.continued_from
        else:
            assert w.gap_ms == (
                round(PRESETS[timing.options.pace_mode].gap * 1000) if t.cut == "line_end" else 0
            )
            assert (
                sum(mark.ms for mark in w.pauses) + w.gap_ms + w.other_ms == e.pause_ms + w.extra_ms
            )
            if w.speech_ms:
                assert w.minimum_speech_ms == e.minimum_ms - e.pause_ms - e.reaction_ms
        if f.locked or not f.speaker_id or not p.options.enabled:
            assert f.delivery is None
        if f.delivery and f.delivery.stress:
            s = f.delivery.stress
            assert s.excerpt == rows[f.line_id].text[slice(*s.span)]
        if f.audio_number:
            assert cut.group(f.group_id).audios[f.audio_number - 1].card_id == f.speaker_id
    for line, frames in groupby(p.frames, lambda f: f.line_id):
        chain = list(frames)
        assert "".join(f.text for f in chain) == rows[line].text
        if rows[line].kind == "dialogue":
            assert len({(f.speaker, f.speaker_id, f.route) for f in chain}) == 1
            assert [x.continued_from for x in chain] == [None, *(x.frame_id for x in chain[:-1])]
            assert sum(bool(x.direction) for x in chain) <= 1
    for g in cut.groups:
        data = sound_group_payload(p, g.group_id)
        old = acting_group_payload(p.acting, g.group_id)
        assert data.pop("kind") == "jiang-theatre-sound-group"
        old.pop("kind")
        sub = data.pop("sound")
        assert data == old
        ids = [z.frame_id for z in g.pieces]
        assert [r["frame_id"] for r in sub["frames"]] == ids
        assert all(x["frame_id"] in ids for x in sub["issues"])
        assert all(
            x.get("frame_id") in ids or x.get("source_line") in {z.source_line for z in g.pieces}
            for x in sub["edits"]
        )


def test_clock_and_audio_across_group_boundaries(fixtures_dir: Path) -> None:
    src = read_document(fixtures_dir / "acting.md")
    q = build_production_plan(
        src.text, options=ProductionOptions(max_shots=1, require_audio=True), strict=True
    )
    p = build_sound_plan(q, strict=True)
    a, b, c = p.frames[5:8]
    assert (
        a.group_id != b.group_id != c.group_id
        and b.audio_number == 1
        and b.speaker == "程舟"
        and c.continued_from == 7
    )
    assert (
        q.groups[b.group_id - 1].audios[0].label == "程舟"
        and p.acting.frame(7).actors[0].name == "林晓"
    )
    assert "音1" in sound_markdown(p)
    hand = json.dumps(sound_group_payload(p, b.group_id), ensure_ascii=False)
    assert "其实我早就" not in hand and "我一直把它们" not in hand
    _invariants(p)


def test_real_edit_in_listener_piece_is_bound_to_voice_not_image(letter: SoundPlan) -> None:
    old = letter.frame(7)
    lo = old.span[0]
    adjusted = letter.retune(
        opts(letter, frame_id=7, stress=(lo, lo + 4), extra_ms=120), strict=True
    )
    f = adjusted.frame(7)
    assert (
        f.delivery
        and f.delivery.stress
        and f.delivery.stress.excerpt == "那年冬天"
        and f.delivery.stress.basis == "manual"
    )
    assert f.speaker == "程舟" and f.window.pauses[0].ms == 250 and f.window.extra_ms == 120
    assert f.window.speech_ms == old.window.speech_ms - 120 and f.window.rate_percent > 100
    assert f.window.total_ms == old.window.total_ms and f.manual and f.continued_from == 6
    assert adjusted.acting == letter.acting and [
        x.frame_id for x, y in zip(adjusted.frames, letter.frames, strict=True) if x != y
    ] == [7]
    diff = sound_diff_markdown(letter, adjusted)
    assert "1 片变化" in diff and "那年冬天" in diff and "120" in diff
    assert "已应用人工设置" in diff
    no_stress = letter.retune(opts(letter, source_line=9, no_stress=True), strict=True)
    assert sound_diff_markdown(letter, no_stress).count("已应用人工设置") == 4
    assert "无片级声音变化" in sound_diff_markdown(adjusted.retune(SoundOptions()), letter)
    _invariants(adjusted)


def test_trace_never_exposes_unrelated_manual_notes(station: SoundPlan) -> None:
    p = station.retune(
        opts(station, frame_id=3, no_stress=True, reason="秘密标记|<script>"), strict=True
    )
    note = p.frame(3).delivery
    assert note and not note.stress
    assert "<script>" not in sound_markdown(p) and "&lt;script&gt;" in sound_diff_markdown(
        station, p
    )
    for sid in (1, 3, 6, 10):
        local = sound_trace(p, sid)
        old = acting_trace(p.acting, sid)
        assert local.pop("kind") == "jiang-theatre-sound-trace"
        old.pop("kind")
        notes = local.pop("sound")
        assert local == old
        assert all(f["shot_id"] == sid for f in notes["frames"])
        assert ("秘密标记" in json.dumps(notes, ensure_ascii=False)) == (sid == 3)
    assert "秘密标记" not in json.dumps(sound_group_payload(p, 2), ensure_ascii=False)
    _invariants(p)


def test_row_level_edit_is_atomic_even_if_one_shot_is_locked(letter: SoundPlan) -> None:
    q = letter.retune(opts(letter, source_line=9, disable=True), strict=True)
    assert [f.frame_id for f in q.frames if f.manual] == [6, 7, 8, 9]
    assert all(not f.delivery and f.window.speech_ms for f in q.frames[5:9])
    book = letter.acting.grade.lighting.book
    sheet = DirectorSheet.model_validate(
        dict(expected_revision=1, expected_head=book.head, reason="听者镜锁定", lock=[7])
    )
    locked = build_sound_plan(apply_revision(book, sheet, strict=True))
    assert not locked.frame(7).delivery and locked.frame(7).locked
    failed = locked.retune(opts(locked, source_line=9, no_stress=True))
    assert (
        failed.track.issues[0].code == "protected"
        and failed.frame(6) == locked.frame(6)
        and failed.frames == locked.frames
    )
    assert "导演锁镜" in sound_markdown(failed) and "未采用" in sound_diff_markdown(locked, failed)
    with pytest.raises(ValueError):
        failed.require_clear()
    with pytest.raises(ValueError):
        locked.retune(q.options)
    _invariants(failed)


def test_budget_is_conserved_on_retime_and_restore(letter: SoundPlan) -> None:
    b = letter.acting.grade.lighting.book
    sheet = DirectorSheet.model_validate(
        dict(
            expected_revision=b.revision,
            expected_head=b.head,
            reason="加快首片",
            shots=[dict(shot_id=6, duration_ms=2500)],
        )
    )
    changed = apply_revision(b, sheet, strict=True)
    p = build_sound_plan(changed, strict=True)
    assert (
        p.total_ms == letter.total_ms - 487
        and p.frame(6).window.speech_ms == 1910
        and p.frame(6).window.rate_percent > 100
    )
    assert (
        p.frame(7).start_ms == letter.frame(7).start_ms - 487
        and p.frame(7).window == letter.frame(7).window
    )
    assert "00:10.613" in sound_diff_markdown(letter, p)
    remaining = p.frame(6).window.speech_ms - p.frame(6).window.minimum_speech_ms
    good = p.retune(opts(p, frame_id=6, extra_ms=remaining), strict=True)
    assert good.frame(6).window.speech_ms == good.frame(6).window.minimum_speech_ms
    bad = p.retune(opts(p, frame_id=6, extra_ms=remaining + 1, stress=(0, 2)))
    assert bad.track.issues[0].code == "budget" and bad.frames == p.frames
    with pytest.raises(ValueError):
        p.retune(bad.options, strict=True)
    restored = build_sound_plan(
        apply_revision(changed, restore_sheet(changed, 1, "恢复时长")), strict=True
    )
    assert restored.track == letter.track and restored.input_digest != letter.input_digest
    _invariants(good)


def test_changed_listener_is_not_a_new_performer(letter: SoundPlan) -> None:
    b = letter.acting.grade.lighting.book
    sheet = DirectorSheet.model_validate(
        dict(
            expected_revision=1,
            expected_head=b.head,
            reason="先拍林晓",
            shots=[dict(shot_id=6, subject=dict(kind="listener", name="林晓"), angle="侧面")],
        )
    )
    book = apply_revision(b, sheet, strict=True)
    acting = build_acting_plan(book, strict=True)
    p = build_sound_plan(acting)
    assert (
        p.frame(6).channel == "画外续声"
        and p.frame(6).speaker == "程舟"
        and p.acting.frame(6).actors[0].name == "林晓"
    )
    assert (
        p.frame(6).delivery == letter.frame(6).delivery
        and p.frame(8).window == letter.frame(8).window
    )
    effect = ActingEdit(frame_id=6, actor="林晓", reason="仅听者", tone="shock", intensity=46)
    changed = build_acting_plan(
        acting.grade,
        options=ActingOptions(expected_context=acting.grade.context_digest, edits=(effect,)),
        strict=True,
    )
    updated = build_sound_plan(changed)
    assert updated.track == p.track and updated.input_digest != p.input_digest
    with pytest.raises(ValueError):
        updated.verify_acting(acting)
    with pytest.raises(ValueError):
        updated.retune(opts(p, source_line=9, no_stress=True))
    _invariants(p)


def test_recover_only_verified_os_or_vo(station: SoundPlan, fixtures_dir: Path) -> None:
    text = read_document(fixtures_dir / "sound.md").text
    parent = station.acting
    bare = build_sound_plan(parent)
    assert bare.frame(5).route == "offscreen" and bare.frame(6).route == "os"
    assert build_sound_plan(parent, original=text) == station and "细类待核" in sound_markdown(bare)
    bare.verify_source(text)
    station.verify_source(text)
    with pytest.raises(ValueError):
        bare.retune(opts(station, frame_id=2, disable=True))
    with pytest.raises(ValueError):
        build_sound_plan(parent, original=text.replace("苏禾OS", "苏禾VO"))
    with pytest.raises(ValueError):
        build_sound_plan(text, original=text)
    with pytest.raises(ValueError):
        sound_diff_markdown(station, build_sound_plan("甲：早。"))
    changed = station.model_copy(update={"marks": (VoiceMark(source_line=8, marker="VO"),)})
    with pytest.raises(ValueError):
        changed.verify_source(text)
    assert [
        f.route
        for f in build_sound_plan(
            "甲OS：早。\n甲VO：早。\n甲（心声）：早。\n甲（O.S.）：早。\n甲（画外音）：早。\n甲（电话里）：早。\n旁白：早。\n甲（门外）：早。\n甲：电话里是我。"
        ).frames
    ] == ["os", "vo", "os", "os", "offscreen", "phone", "vo", "remote", "onsite"]
    _invariants(station)


def test_identity_alias_and_multiple_channels(fixtures_dir: Path) -> None:
    d = read_document(fixtures_dir / "continuity.md")
    r = ReviewSheet.model_validate(read_json_object(fixtures_dir / "continuity.review.json"))
    pack = build_asset_pack(d.text, source_map=d.mapping, review=r, strict=True)
    p = build_sound_plan(
        build_production_plan(
            d.text, source_map=d.mapping, pack=pack, options=ProductionOptions(require_audio=True)
        ),
        strict=True,
    )
    assert (
        p.frame(9).speaker == "林总"
        and p.acting.frame(9).actors[0].name == "林晚"
        and p.frame(9).audio_number
    )
    mixed = build_sound_plan(
        build_production_plan(
            "甲（电话里）：来。\n甲（拿起手机）：走。",
            options=ProductionOptions(require_audio=True),
        ),
        strict=True,
    )
    assert [f.channel for f in mixed.frames] == ["远端", "画外续声"] and [
        f.route for f in mixed.frames
    ] == ["phone", "onsite"]
    assert [f["frame_id"] for f in sound_trace(mixed, 1)["sound"]["frames"]] == [1, 2]
    assert (
        not mixed.frame(2).continued_from
        and mixed.frame(2).audio_number == mixed.frame(1).audio_number
    )
    _invariants(p)
    _invariants(mixed)


def test_subtitle_without_voice_identity_and_separate_original_time(tmp_path: Path) -> None:
    src = tmp_path / "anon.srt"
    src.write_text("1\n00:00:03,500 --> 00:00:08,000\nNever open that door.\n", encoding="utf-8")
    doc = read_document(src)
    p = build_sound_plan(build_lighting_plan(doc.text, source_map=doc.mapping), original=doc.text)
    f = p.frame(1)
    assert (
        f.route == "anonymous"
        and f.channel == "未署名"
        and not f.speaker
        and not f.delivery
        and f.window.speech_ms
    )
    assert (
        f.start_ms == 0 and sound_trace(p, 1)["grading"]["origins"][0]["origin"]["start_ms"] == 3500
    )
    p.verify_source(doc.text, source_map=doc.mapping)
    with pytest.raises(ValueError):
        p.verify_source(doc.text)
    assert "不分配声线" in sound_markdown(p)
    _invariants(p)


@pytest.mark.parametrize(
    ("label", "tone"),
    [
        ("轻声", "quiet"),
        ("坚定", "firm"),
        ("质问", "question"),
        ("平静", "restrained"),
        ("温柔", "warm"),
        ("紧张", "tense"),
        ("怒吼", "angry"),
        ("哽咽", "choked"),
    ],
)
def test_explicit_direction_wins_over_a_manual_reversal(label: str, tone: str) -> None:
    p = build_sound_plan(f"甲（{label}）：原来是你。")
    d = p.frame(1).delivery
    assert d and d.tone == tone and d.basis == "explicit"
    q = p.retune(opts(p, frame_id=1, tone="neutral", extra_ms=10))
    assert q.track.issues[0].code == "conflict" and q.frames == p.frames


def test_safe_failure_and_no_injected_direction(station: SoundPlan) -> None:
    empty = build_sound_plan("甲：真的")
    assert empty.retune(opts(empty, frame_id=1, extra_ms=1)).track.issues[0].code == "no_pause"
    p = station.retune(SoundOptions(enabled=False))
    assert not any(f.delivery for f in p.frames)
    assert all(
        x.window == y.window and x.cues == y.cues
        for x, y in zip(p.frames, station.frames, strict=True)
    )
    assert p.retune(opts(p, frame_id=13, tone="firm")).track.issues[0].code == "protected"
    invalid: list[dict[str, Any]] = [
        dict(frame_id=1, disable=True),
        dict(source_line=4, disable=True),
        dict(frame_id=999, tone="warm"),
        dict(source_line=2, disable=True),
        dict(frame_id=8, stress=(0, 3)),
        dict(frame_id=7, stress=(18, 21)),
        dict(frame_id=3, stress=(0, 8), extra_ms=1200),
        dict(frame_id=13, stress=(0, 1)),
    ]
    for arg in invalid:
        with pytest.raises(ValueError):
            station.retune(opts(station, **arg))
    x = SoundEdit(frame_id=2, reason="测试", disable=True)
    y = SoundEdit(source_line=5, reason="整行", tone="quiet")
    with pytest.raises(ValueError):
        SoundOptions(edits=(x,))
    with pytest.raises(ValueError):
        SoundOptions(expected_context=station.input_digest, edits=(x, x))
    with pytest.raises(ValueError):
        station.retune(SoundOptions(expected_context=station.input_digest, edits=(x, y)))
    for k in (0, True, 999):
        with pytest.raises(ValueError):
            station.frame(k)
    bad: Any = {"speaker": "甲"}
    with pytest.raises(ValueError):
        station.retune(bad)
    with pytest.raises(ValueError):
        build_sound_plan(station.acting, options=bad)
    with pytest.raises(ValueError):
        build_sound_plan(station.acting, strict=bad)
    with pytest.raises(ValueError):
        build_sound_plan(station.acting.model_copy(update={"context_digest": "0" * 64}))
    with pytest.raises(ValueError):
        station.retune(SoundOptions().model_copy(update={"enabled": 1}))
    with pytest.raises(ValueError):
        build_sound_plan("甲：真的", options=opts(empty, frame_id=1, extra_ms=9), strict=True)
    _invariants(p)


@pytest.mark.parametrize(
    "patch",
    [
        dict(),
        dict(reason=" ", disable=True),
        dict(disable=1),
        dict(extra_ms=0),
        dict(extra_ms=1201),
        dict(extra_ms="20"),
        dict(tone="hushed"),
        dict(tone="tense", disable=True),
        dict(source_line=8, disable=True),
        dict(stress=(1, 1)),
        dict(stress=(0, 25)),
        dict(stress=(0, 1), no_stress=True),
        dict(stress=(False, 1)),
        dict(frame_id=None, source_line=5, extra_ms=99),
        dict(frame_id=None, tone="firm"),
        dict(speaker="另一人"),
        dict(text="改台词"),
        dict(extra_ms=1.0),
        dict(no_stress=0),
        dict(frame_id=False, disable=True),
    ],
)
def test_edit_is_finite_and_cannot_replace_the_text(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SoundEdit.model_validate(dict(frame_id=1, reason="修订") | patch)


@pytest.mark.parametrize(
    "path",
    [
        ("context_digest",),
        ("marks", 0, "marker"),
        ("acting", "context_digest"),
        ("options", "enabled"),
        ("track", "frames"),
        ("track", "frames", 2, "part"),
        ("track", "frames", 2, "source_line"),
        ("track", "frames", 2, "start_ms"),
        ("track", "frames", 2, "line_id"),
        ("track", "frames", 2, "speaker"),
        ("track", "frames", 2, "speaker_id"),
        ("track", "frames", 2, "text"),
        ("track", "frames", 2, "route"),
        ("track", "frames", 2, "cues", 0, "excerpt"),
        ("track", "frames", 2, "window", "pause_ms"),
        ("track", "frames", 2, "window", "pauses", 0, "ms"),
        ("track", "frames", 2, "window", "pauses", 0, "excerpt"),
        ("track", "frames", 2, "delivery", "stress", "excerpt"),
        ("track", "frames", 2, "delivery", "tone"),
        ("track", "frames", 2, "delivery", "instruction"),
        ("track", "frames", 7, "continued_from"),
        ("track", "frames", 7, "manual"),
        ("track", "frames", 7, "locked"),
    ],
)
def test_untrusted_facts_and_edits_do_not_replay(station: SoundPlan, path: tuple[Any, ...]) -> None:
    doc = station.model_dump(mode="json", exclude_none=True)
    branch = doc
    for key in path[:-1]:
        branch = branch[key]
    k = path[-1]
    v = branch.get(k)
    branch[k] = (
        not v
        if isinstance(v, bool)
        else v + 1
        if isinstance(v, int)
        else "x" * len(v)
        if isinstance(v, str)
        else []
    )
    with pytest.raises(ValidationError):
        SoundPlan.model_validate(doc)


def test_bad_time_and_unprovable_source(station: SoundPlan) -> None:
    frame = station.frame(3).model_dump()
    w = frame["window"]
    for change in (dict(rate_percent=1), dict(extra_ms=999), dict(minimum_speech_ms=8000)):
        with pytest.raises(ValueError):
            VoiceWindow.model_validate(w | change)
    cases: list[dict[str, Any]] = [
        dict(speaker=None),
        dict(channel="无对白"),
        dict(continued_from=2),
        dict(continues=True),
        dict(content="action"),
        dict(cues=station.frame(4).cues),
        dict(locked=True),
    ]
    for patch in cases:
        with pytest.raises(ValueError):
            SoundFrame.model_validate(frame | patch)


def test_another_actors_cue_does_not_move_to_the_speaker() -> None:
    p = build_sound_plan("内 房间 日\n甲（乙低声）：你好吗？\n乙：好。")
    assert p.acting.frame(1).cues[0].actor == "乙"
    note = p.frame(1).delivery
    assert note and note.tone == "question" and note.basis == "dialogue"


def test_repeated_cross_line_routes_and_language_boundaries() -> None:
    src = "内 大厅 日\n甲：我听他说：“他没有回家，\n甲：所以不要等他。”\n乙：我没见过他。\nALICE (O.S.): Call Dr. Lu at 12:30.\nBOB (V.O.): Only 2.5 hours left!"
    p = build_sound_plan(src)
    assert all(not f.delivery or not f.delivery.stress for f in p.frames if f.source_line in (2, 3))
    assert [f.route for f in p.frames if f.speaker in ("ALICE", "BOB")] == ["os", "vo"]
    _invariants(p)


def test_provenance_and_parent_integrity_survive_public_adapters(station: SoundPlan) -> None:
    stale = station.model_copy(update={"marks": (VoiceMark(source_line=8, marker="VO"),)})
    with pytest.raises(ValueError):
        stale.retune(SoundOptions())
    bad: Any = 12
    with pytest.raises(ValueError):
        build_sound_plan(station.acting, original=bad)
    with pytest.raises(ValueError):
        station.retune(SoundOptions(), strict=bad)
    assert "不补充表达" in sound_markdown(station.retune(SoundOptions(enabled=False)))
    for arg in [
        "甲（内心OS）：我没有走。",
        "甲的内心OS：我没有走。",
        "甲心声：我没有走。",
        "甲O.S.：我没有走。",
        "甲内心独白：我没有走。",
        "心声：我没有走。",
    ]:
        assert build_sound_plan(arg).frame(1).route == "os"


def test_missing_attribution_limits_no_other_speakers() -> None:
    lines = "内 客厅 日\n甲（陌生人低声）：你好。\n乙（停顿，低声）：没有。\n甲（停顿，低声）：……"
    p = build_sound_plan(lines)
    d = p.frame(1).delivery
    assert d and d.basis != "explicit"
    q = p.frame(2).delivery
    assert q and q.tone == "quiet" and q.basis == "explicit"
    assert p.frame(3).window.speech_ms == 0 and not p.frame(3).delivery
    _invariants(p)


def test_disabled_and_mixed_dialogue_do_not_consume_more_time() -> None:
    text = "内 大厅 日\n甲：喂！\n乙：嗯。\n甲：别走。\n乙：真的？"
    p = build_sound_plan(text)
    q = p.retune(opts(p, source_line=2, tone="firm"), strict=True)
    d = q.frame(1).delivery
    assert q.frames[1:] == p.frames[1:] and d and d.tone == "firm" and d.basis == "manual"
    assert q.frame(1).window == p.frame(1).window
    assert q.retune(SoundOptions()).track == p.track
    _invariants(q)


def test_breath_does_not_add_time_or_override_held_breath(station: SoundPlan) -> None:
    assert (d := station.frame(12).delivery) and d.breath == "as_written"
    assert (d := station.frame(7).delivery) and d.breath == "at_pause"
    p = build_sound_plan("甲：" + "你再看看这封从前寄来的信" * 7)
    assert len(p.frames) > 1 and any(
        f.delivery and f.delivery.breath == "continuous" for f in p.frames[:-1]
    )
    assert sum(f.window.total_ms for f in p.frames) == p.total_ms
    assert "不在切点换气" in sound_markdown(p)


def test_an_open_quote_never_supplies_a_delivery_direction() -> None:
    p = build_sound_plan("内 大厅 夜\n甲：她说“\n甲（低声）：我不会走。”")
    d = p.frame(2).delivery
    assert d and d.basis == "plain" and not d.stress


def test_hard_limits_and_original_timing_in_rain(rain_script: str) -> None:
    p = build_sound_plan(rain_script)
    f = p.frame(4)
    assert (
        f.text == "周太太，我签。"
        and f.window.speech_ms == 807
        and f.window.minimum_speech_ms == 658
    )
    assert p.frame(5).route == "os" and p.frame(5).marker == "内心OS"
    for tone, ms in [("quiet", 120), ("firm", 20), ("restrained", 75)]:
        q = p.retune(opts(p, frame_id=4, tone=tone, stress=(4, 6), extra_ms=ms))
        s = q.frame(4)
        assert s.delivery and s.delivery.stress and s.delivery.stress.excerpt == "我签"
        assert (
            s.window.total_ms == 1677
            and s.window.speech_ms == 807 - ms
            and s.window.pauses[0].ms == 130 + ms
        )
        assert q.frames[:3] == p.frames[:3] and q.frames[4:] == p.frames[4:]
    with pytest.raises(ValueError):
        p.require_clear()
    assert p.retune(opts(p, frame_id=4, extra_ms=150)).track.issues[0].code == "budget"
    _invariants(p)


def test_pacing_preserves_actual_parent_milliseconds(fixtures_dir: Path) -> None:
    text = read_document(fixtures_dir / "acting.md").text
    p = build_sound_plan(
        build_lighting_plan(
            text, engine_options=EngineOptions(pace_mode="horizontal", episode_target_seconds=30)
        )
    )
    assert any(f.window.rate_percent > 100 for f in p.frames) and any(
        f.window.gap_ms == 850 for f in p.frames
    )
    _invariants(p)
