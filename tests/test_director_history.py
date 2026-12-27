"""Regression tests for local replays, including changes that cross a G boundary."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from jiang_theatre import (
    BlockingOptions,
    CameraMark,
    DirectorBook,
    DirectorSheet,
    Point,
    ProductionOptions,
    ReviewSheet,
    ShotEdit,
    Subject,
    TimingOptions,
    apply_revision,
    build_asset_pack,
    build_blocking_plan,
    build_camera_plan,
    build_production_plan,
    diff_markdown,
    director_markdown,
    director_payload,
    director_svg,
    link_pack,
    preview_markdown,
    preview_revision,
    restore_sheet,
    start_direction,
)
from jiang_theatre.director import Timeline
from jiang_theatre.director.impact import compare
from jiang_theatre.importers import read_document
from jiang_theatre.provenance import digest
from jiang_theatre.security import read_json_object


@pytest.fixture(scope="module")
def keys() -> DirectorBook:
    base = Path(__file__).parent / "fixtures"
    doc = read_document(base / "blocking.md")
    review = ReviewSheet.model_validate(read_json_object(base / "blocking.review.json"))
    pack = build_asset_pack(doc.text, source_map=doc.mapping, review=review, strict=True)
    cam = build_camera_plan(
        doc.text,
        source_map=doc.mapping,
        timing_options=TimingOptions(segment_ms=8000, pace_mode="standard"),
    )
    source = build_blocking_plan(cam, original=doc.text, source_map=doc.mapping)
    stage = link_pack(source, pack, doc.text, source_map=doc.mapping)
    return start_direction(
        build_production_plan(
            stage, options=ProductionOptions(max_ms=8000, require_audio=True), strict=True
        )
    )


def sheet(book: DirectorBook, **patch: Any) -> DirectorSheet:
    return DirectorSheet.model_validate(
        {
            "expected_revision": book.revision,
            "expected_head": book.head,
            "reason": "只调整本镜，保留所有原词。",
            **patch,
        }
    )


def change(book: DirectorBook, **values: Any) -> DirectorBook:
    return apply_revision(book, sheet(book, **values), strict=True)


def _conserved(book: DirectorBook) -> None:
    time = book.current
    before = book.base
    cursor = 0
    assert len(time.shots) == len(before.blocking.camera.shots)
    assert [g.shot_ids for g in time.groups] == [g.shot_ids for g in before.groups]
    for x, y in zip(before.blocking.frames, time.frames, strict=True):
        assert (x.events, x.span, x.source_line, x.line_id, x.part, x.timing_id, x.shot_id) == (
            y.events,
            y.span,
            y.source_line,
            y.line_id,
            y.part,
            y.timing_id,
            y.shot_id,
        )
        assert y.start_ms == cursor
        cursor = y.end_ms
    assert cursor == time.total_ms
    for old, new in zip(before.groups, time.groups, strict=True):
        assert (
            new.group_id == old.group_id and old.scene == new.scene and old.episode == new.episode
        )
        assert (
            new.start_ms == time.shots[new.shot_ids[0] - 1].start_ms
            and new.end_ms == time.shots[new.shot_ids[-1] - 1].end_ms
        )
        if new.previous_group:
            prior = time.group(new.previous_group)
            assert all(a in new.opening.actors for a in prior.closing.actors)
            assert new.opening.props == prior.closing.props
        else:
            assert not new.opening.props
        if new.images[-1].kind == "layout":
            assert new.images[-1].layout_digest == digest(director_svg(new))
        for p, q in zip(old.pieces, new.pieces, strict=True):
            assert (
                p.frame_id,
                p.text,
                p.speaker,
                p.speaker_id,
                p.part,
                p.emotion,
                p.voice,
                p.span,
            ) == (q.frame_id, q.text, q.speaker, q.speaker_id, q.part, q.emotion, q.voice, q.span)
            assert (
                q.start_ms - new.start_ms == q.local_start_ms
                and q.end_ms - new.start_ms == q.local_end_ms
            )
            assert (
                q.start_ms == time.frames[q.frame_id - 1].start_ms
                and q.end_ms == time.frames[q.frame_id - 1].end_ms
            )
    raw = book.model_dump_json(exclude_none=True)
    assert DirectorBook.model_validate_json(raw) == book
    assert DirectorBook.model_validate(json.loads(raw)) == book
    assert "current" not in json.loads(raw) and "_cut" not in json.loads(raw)


def test_reaction_is_local_and_preserves_handoff(keys: DirectorBook) -> None:
    frozen = keys.base.model_dump_json()
    assert keys.revision == 1 and not keys.history
    original = keys.current
    req = sheet(
        keys,
        shots=[{"shot_id": 7, "subject": {"kind": "reaction", "name": "林晓"}, "size": "近景"}],
        lock=[12],
    )
    p = preview_revision(keys, req)
    assert (
        p == preview_revision(keys, req)
        and p.impact.rebuild_groups == (3,)
        and p.impact.review_groups == (4,)
    )
    assert p.impact.changed_shots == (7, 8) and p.impact.changes[1].facets == ("references",)
    assert all(
        old is new
        for old, new in zip(original.groups, p.after.groups, strict=True)
        if old.group_id != 3
    )
    assert original.shots[7] is p.after.shots[7] and original.frames[8] is p.after.frames[8]
    assert (
        p.after.group(3).opening.props == () and p.after.group(3).closing.props[0].holder == "林晓"
    )
    assert p.after.group(3).closing == original.group(3).closing
    assert (
        p.after.group(3).pieces[-1].images == (1, 2)
        and p.after.group(3).pieces[-1].speaker == "林晓"
    )
    assert [a.framing for a in p.after.frames[6].actors] == ["primary", "off"]
    assert "林晓　/　图2" in director_svg(p.after.group(3))
    assert p.after.total_ms == 36440 and not p.impact.conflicts
    b = apply_revision(keys, req, expected_result=p.record.head)
    assert b.current == p.after and b.current.locks == (12,) and b.head == p.record.head
    assert (
        keys.base.model_dump_json() == frozen
        and keys.current == original
        and keys.current.locks == ()
    )
    assert "林晓 · 反应" in preview_markdown(p) and "G03" in diff_markdown(b, 1, 2)
    assert "明天开门的人就不是我了。" in director_markdown(b)
    doc = director_payload(b, 3)
    assert (
        doc["kind"] == "jiang-theatre-director-group"
        and doc["revision"] == 2
        and doc["head"] == b.head
    )
    assert (
        doc["camera"][0]["focus"]["label"] == "林晓"
        and doc["stage_frames"][0]["actors"][0]["framing"] == "primary"
    )
    assert len(doc["origins"]) == 3 and "我上车了" not in json.dumps(doc, ensure_ascii=False)
    assert director_payload(b, 5)["locked"] == [12]
    assert all(c["prompts"] is None for c in director_payload(b, 6)["cards"] if c["name"] == "林晓")
    with pytest.raises(ValueError):
        director_svg(b.current.group(6))
    _conserved(b)


def test_retime_is_not_reproduction_and_preserves_locks(keys: DirectorBook) -> None:
    a = change(keys, lock=[12, 17])
    b = change(a, shots=[{"shot_id": 7, "duration_ms": 3000}])
    d = b.history[-1].impact
    assert d.changed_shots == (7,) and d.shifted_shots == tuple(range(8, 18))
    assert d.rebuild_groups == (3,) and d.shifted_groups == (4, 5, 6) and d.review_groups == (4,)
    assert b.current.total_ms == 36040 and b.current.locks == (12, 17)
    for k in (12, 17):
        before = a.current.shots[k - 1]
        now = b.current.shots[k - 1]
        assert (
            before.model_copy(
                update={"start_ms": before.start_ms - 400, "end_ms": before.end_ms - 400}
            )
            == now
        )
    assert [v.end_ms - v.start_ms for v in b.current.frames[6:8]] == [1500, 1500]
    with pytest.raises(ValueError):
        change(b, shots=[{"shot_id": 8, "duration_ms": 2187}])
    with pytest.raises(ValueError):
        change(b, shots=[{"shot_id": 7, "duration_ms": 3401}])
    _conserved(b)


def test_lock_and_cross_group_block_do_not_publish(keys: DirectorBook) -> None:
    b = change(keys, lock=[8, 12])
    old = b.model_dump_json()
    for patch, label in [
        ({"shots": [{"shot_id": 7, "subject": {"kind": "reaction", "name": "林晓"}}]}, "C8 已锁定"),
        ({"shots": [{"shot_id": 12, "size": "特写"}]}, "C12 已锁定"),
        ({"actors": [{"scene": 1, "name": "林晓", "point": {"x": 250, "y": 560}}]}, "C12 已锁定"),
        ({"cameras": [{"shot_id": 6, "start": {"x": 161, "y": 612}}]}, "越过对话轴"),
    ]:
        req = sheet(b, **patch)
        p = preview_revision(b, req)
        assert p.impact.conflicts and label in preview_markdown(p)
        with pytest.raises(ValueError):
            apply_revision(b, req)
        assert b.model_dump_json() == old
    unlocked = change(b, unlock=[12])
    assert unlocked.current.locks == (8,)
    c = change(unlocked, shots=[{"shot_id": 12, "size": "特写"}])
    assert c.revision == 4
    assert c.current.shots[11].size == "特写" and c.current.shots[7] == keys.current.shots[7]
    _conserved(c)


def test_batch_rollback_and_diagnostic_repair(keys: DirectorBook) -> None:
    bad = sheet(
        keys, shots=[{"shot_id": 13, "movement": "固定"}, {"shot_id": 2, "duration_ms": 12}]
    )
    with pytest.raises(ValueError):
        apply_revision(keys, bad)
    assert keys.current.shots[12].movement == "跟拍" and not keys.history
    cam = CameraMark(shot_id=6, start=Point(x=161, y=612))
    source = keys.base.blocking
    stage = build_blocking_plan(
        source.camera, options=BlockingOptions(cameras=(cam,)), pack=source.pack
    )
    broken = start_direction(build_production_plan(stage, options=keys.base.options))
    assert broken.current.blocked_groups == (2,)
    with pytest.raises(ValueError):
        change(broken, lock=[17])
    soft = apply_revision(broken, sheet(broken, lock=[17]))
    assert soft.current.blocked_groups == (2,)
    repaired = change(soft, cameras=[{"shot_id": 6, "start": {"x": 155, "y": 425}}])
    assert not repaired.current.blocked_groups
    assert repaired.current.frames[5].rig.source == "layout" and repaired.current.frames[
        5
    ].rig.start == Point(x=155, y=425)
    assert repaired.current.group(6) == broken.current.group(6)
    assert repaired.current.group(2).problems != broken.current.group(2).problems
    with pytest.raises(ValueError):
        apply_revision(repaired, restore_sheet(repaired, 1, "不得重新引入越轴"))
    _conserved(repaired)


def test_placement_replays_only_the_affected_scene(keys: DirectorBook) -> None:
    req = sheet(keys, actors=[{"scene": 2, "name": "程舟", "point": {"x": 420, "y": 350}}])
    p = preview_revision(keys, req)
    assert p.impact.rebuild_groups == (6,) and p.impact.changed_shots == (17,)
    assert all(a is b for a, b in zip(p.after.frames[:-2], keys.current.frames[:-2], strict=True))
    b = apply_revision(keys, req)
    assert b.current.frames[-1].actors[0].start == Point(x=420, y=350)
    assert b.current.frames[-1].actors[0].placement == "layout"
    with pytest.raises(ValueError):
        change(b, actors=req.actors)
    with pytest.raises(ValueError):
        change(keys, actors=[{"scene": 1, "name": "值班员", "point": {"x": 50, "y": 175}}])
    with pytest.raises(ValueError):
        change(keys, cameras=[{"shot_id": 19, "start": {"x": 12, "y": 12}}])
    pinned = change(keys, cameras=[{"shot_id": 7, "start": {"x": 431, "y": 481}}])
    with pytest.raises(ValueError):
        change(pinned, cameras=pinned.current.layout.cameras)
    _conserved(b)


def test_restore_preserves_locks_no_branch_reuse_or_rollback(keys: DirectorBook) -> None:
    b = change(keys, shots=[{"shot_id": 13, "movement": "固定"}])
    locked = change(b, lock=[13])
    with pytest.raises(ValueError):
        apply_revision(locked, restore_sheet(locked, 1, "不能绕过锁定"))
    un = change(locked, unlock=[13])
    returned = apply_revision(un, restore_sheet(un, 1, "恢复跟拍"))
    assert (
        returned.current == keys.current and returned.head != keys.head and returned.revision == 5
    )
    assert (
        returned.at(2) == b.current
        and returned.at(3) == locked.current
        and returned.at(4) == un.current
    )
    assert not returned.diff(1, 5).changes and returned.diff(2, 1).changed_shots == (13,)
    redo = apply_revision(returned, restore_sheet(returned, 3, "重用内容而不恢复旧锁"))
    assert redo.current == b.current and not redo.current.locks
    other = change(redo, lock=[12])
    back = apply_revision(other, restore_sheet(other, 1, "恢复并保留当前镜头锁"))
    assert back.current.locks == (12,) and back.current.shots == keys.current.shots
    assert back.at(5) == returned.current and back.at(6) == redo.current
    with pytest.raises(ValueError, match="没有实际"):
        apply_revision(back, restore_sheet(back, 1, "重复恢复"))
    _conserved(back)


def test_expired_sheets_and_bad_clocks_rejected(keys: DirectorBook) -> None:
    old = sheet(keys, lock=[7])
    a = apply_revision(keys, old)
    b = change(keys, lock=[8])
    assert a.revision == b.revision and a.head != b.head
    with pytest.raises(ValueError, match="过期"):
        apply_revision(a, old)
    with pytest.raises(ValueError, match="过期"):
        apply_revision(a, sheet(b, lock=[9]))
    with pytest.raises(ValueError, match="预览"):
        apply_revision(keys, old, expected_result="0" * 64)
    with pytest.raises(ValueError):
        apply_revision(a, sheet(a, lock=[7]))
    with pytest.raises(ValueError):
        change(keys, unlock=[1])
    with pytest.raises(ValueError):
        change(keys, lock=[999])
    with pytest.raises(ValueError):
        preview_revision(keys, old.model_copy(update={"lock": (False,)}))
    with pytest.raises(ValueError):
        keys.verify_base(build_production_plan("甲：说吧。"))
    for k in (True, 0, -1, 5):
        with pytest.raises(ValueError):
            a.at(k)
        with pytest.raises(ValueError):
            director_payload(keys, k if k != 5 else 7)
    keys.verify_base(keys.base)


@pytest.mark.parametrize(
    "paths",
    [
        ("head",),
        ("schema_version",),
        ("rules_version",),
        ("base_digest",),
        ("base", "groups", 1, "start_ms"),
        ("history", 0, "head"),
        ("history", 0, "result_digest"),
        ("history", 0, "sheet", "expected_revision"),
        ("history", 0, "sheet", "expected_head"),
        ("history", 0, "sheet", "reason"),
        ("history", 0, "impact", "locked"),
        ("history", 0, "impact", "conflicts"),
        ("history", 1, "impact", "changes"),
        ("history", 1, "impact", "shifted_groups"),
        ("history", 1, "sheet", "shots", 0, "duration_ms"),
    ],
)
def test_corrupt_replay_never_becomes_a_new_baseline(
    keys: DirectorBook, paths: tuple[Any, ...]
) -> None:
    edited = change(change(keys, lock=[12]), shots=[{"shot_id": 7, "duration_ms": 3000}])
    data = edited.model_dump(mode="json", exclude_none=True)
    node = data
    for key in paths[:-1]:
        node = node[key]
    last = paths[-1]
    value = node[last]
    node[last] = (
        value + 1
        if isinstance(value, int)
        else ("修改理由" if last == "reason" else "f" * 64)
        if isinstance(value, str)
        else []
        if value
        else ["修改标记"]
    )
    with pytest.raises(ValidationError):
        DirectorBook.model_validate(data)


@pytest.mark.parametrize(
    "patch",
    [
        {},
        {"lock": [0]},
        {"lock": [True]},
        {"lock": ["1"]},
        {"unlock": [1], "lock": [2]},
        {"lock": [1, 1]},
        {"unlock": [2], "shots": [{"shot_id": 3, "movement": "固定"}]},
        {"shots": [{"shot_id": 3, "movement": "固定"}] * 2},
        {"restore": True},
        {"restore": 1},
        {"actors": [{"scene": 1, "name": "程舟", "point": {"x": 1024, "y": 2}}]},
        {"reason": " ", "lock": [12]},
        {"shots": [{"shot_id": False, "size": "特写"}]},
        {"actor": "注入", "lock": [7]},
        {"shots": [{"shot_id": 1, "text": "不能改词"}]},
    ],
)
def test_sheet_contract_is_strict(keys: DirectorBook, patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        sheet(keys, **patch)


def test_media_status_and_layout_not_confused_with_actor_identity(keys: DirectorBook) -> None:
    def take(gid: int, shot: int | None, name: str, n: int) -> dict[str, Any]:
        key = "character.c1.1"
        return {
            "group_id": gid,
            "kind": "image",
            "shot_id": shot,
            "card_id": key,
            "entry": {
                "kind": "image",
                "card_id": key,
                "revision": 1,
                "size": 77,
                "sha256": f"{n:064x}",
                "path": name + ".png",
            },
        }

    alt = take(3, 8, "替镜", 1)
    a = change(keys, media=[alt])
    b = change(a, media=[take(3, None, "通用", 2)])
    g = b.current.group(3)
    assert len(g.images) == 6 and len(b.current.required_files) == 2
    assert [r.frames for r in g.images if r.card_id == "character.c1.1"] == [(8,), (9,)]
    assert [r.reasons for r in g.images if r.card_id == "character.c1.1"] == [
        ("contact",),
        ("primary",),
    ]
    assert "林晓　/　图3" in director_svg(g)
    assert b.diff(1, 3).rebuild_groups == (3,) and b.current.entries[0].path == "通用.png"
    assert "通用.png" in director_markdown(b) and "替镜.png" in director_markdown(b)
    assert "替镜.png" not in json.dumps(director_payload(b, 4), ensure_ascii=False)
    with pytest.raises(ValueError):
        b.current.require_clear(media=True)
    other = change(b, lock=[8])
    blocked = preview_revision(other, sheet(other, media=[take(3, 8, "再改", 3)]))
    assert blocked.impact.conflicts
    # A projected index can shift without changing the media of the locked take.
    new = change(other, media=[take(1, 2, "前组", 4)])
    assert (
        new.history[-1].impact.rebuild_groups == (1,)
        and new.current.group(3).images[3].media_index != g.images[3].media_index
    )
    cleared = change(b, media=[{**alt, "entry": None}])
    assert len(cleared.current.group(3).images) == 5
    _conserved(new)
    _conserved(cleared)


def test_html_and_markdown_are_data_not_actions(keys: DirectorBook) -> None:
    b = change(keys, lock=[3], reason="锁定 | <script> [外链](x) *动作*")
    report = director_markdown(b)
    assert "<script>" not in report and "&lt;script&gt;" in report and "\\|" in report
    assert "锁定 | <script>" not in json.dumps(director_payload(b, 1), ensure_ascii=False)


def test_comparison_checks_original_rows_and_group_membership(keys: DirectorBook) -> None:
    t = keys.current
    g = t.groups[0]
    bad = g.pieces[0].model_copy(update={"text": "坏"})
    variants: list[dict[str, Any]] = [{"pieces": (bad, *g.pieces[1:])}, {"shot_ids": (1, 2)}]
    for overrides in variants:
        invalid: Timeline = replace(t, groups=(g.model_copy(update=overrides), *t.groups[1:]))
        with pytest.raises(ValueError):
            compare(keys.base, t, invalid)


def test_approved_alias_keeps_the_source_cue_and_voice(fixtures_dir: Path) -> None:
    text = (fixtures_dir / "continuity.md").read_text(encoding="utf-8")
    review = ReviewSheet.model_validate(read_json_object(fixtures_dir / "continuity.review.json"))
    p = build_production_plan(
        text,
        pack=build_asset_pack(text, review=review, strict=True),
        options=ProductionOptions(require_audio=True),
        strict=True,
    )
    b = start_direction(p)
    changed = change(
        b,
        shots=[
            {"shot_id": 6, "subject": {"kind": "reaction", "name": "林晚"}},
            {"shot_id": 8, "subject": {"kind": "reaction", "name": "林晚"}},
        ],
    )
    assert changed.current.shots[5].focus.label == "林总"
    assert changed.current.shots[7].speaker == "林总" and changed.current.shots[7].audio == "同期"
    g = changed.current.group(3)
    assert g.audios[0].card_id == "character.c1.1" and g.images[1].card_id == "look.c1.1.v2"
    assert all(
        a.name == "林晚" for a in changed.current.frames[-1].actors if a.framing == "primary"
    )
    second = change(changed, shots=[{"shot_id": 8, "size": "特写"}])
    assert second.current.shots[7].speaker == "林总"
    _conserved(second)


def test_listener_keeps_real_voice_with_only_the_listener_visible(keys: DirectorBook) -> None:
    revised = change(
        keys,
        shots=[{"shot_id": 6, "subject": {"kind": "listener", "name": "林晓"}, "angle": "侧面"}],
    )
    c = revised.current.shots[5]
    g = revised.current.group(2)
    p = g.pieces[-1]
    assert c.focus.label == "林晓" and c.speaker == "程舟" and p.channel == "画外续声"
    assert p.speaker == "程舟" and p.audio_number == 1 and g.audios[0].label == "程舟"
    assert [g.images[n - 1].label for n in p.images] == ["值班室", "林晓"]
    assert revised.history[-1].impact.rebuild_groups == (2,) and revised.history[
        -1
    ].impact.review_groups == (3,)
    _conserved(revised)


def test_group_floor_blocks_even_when_fragment_floor_is_safe(keys: DirectorBook) -> None:
    base = build_production_plan(
        keys.base.blocking, options=ProductionOptions(max_ms=8000, min_ms=4700, require_audio=True)
    )
    b = start_direction(base)
    req = sheet(b, shots=[{"shot_id": 7, "duration_ms": 1250}])
    p = preview_revision(b, req)
    assert p.impact.blocked_groups == (3, 6)
    assert p.after.group(3).duration_ms == 4106 and "4106 ms" in preview_markdown(p)
    assert b.current.blocked_groups == (6,)
    with pytest.raises(ValueError):
        apply_revision(b, req)


def test_lock_and_restore_do_not_reengineer_the_base(
    keys: DirectorBook, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failed(*args: Any, **kw: Any) -> None:
        pytest.fail("unexpected file access")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", failed)
        patch.setattr(Path, "stat", failed)
        revised = change(keys, lock=[7])
        unlocked = change(revised, unlock=[7])
        assert unlocked.current == keys.current
        assert "解锁 C7" in director_markdown(unlocked)
        assert (
            preview_revision(
                unlocked, sheet(unlocked, shots=[{"shot_id": 7, "duration_ms": 3000}])
            ).impact.after_ms
            == 36040
        )


def test_replay_bound_and_noop_rejected() -> None:
    b = start_direction(build_production_plan("甲：好。"))
    with pytest.raises(ValueError):
        DirectorBook.model_validate({**b.model_dump(), "kind": "jiang-theatre-production-plan"})
    data = b.model_dump()
    data.pop("kind")
    with pytest.raises(ValidationError):
        DirectorBook.model_validate(data)
    with pytest.raises(ValueError):
        preview_revision(b, sheet(b, shots=[{"shot_id": 1, "size": b.current.shots[0].size}]))


@settings(max_examples=14, deadline=None)
@given(st.integers(1000, 3399))
def test_safe_local_duration_conservation(keys: DirectorBook, ms: int) -> None:
    e = ShotEdit(shot_id=7, duration_ms=ms, subject=Subject(kind="reaction", name="林晓"))
    b = change(keys, shots=[e])
    assert b.current.total_ms == 36440 - 3400 + ms
    assert b.current.group(3).duration_ms == ms + 2856 and b.current.group(3).shot_ids == (7, 8)
    assert b.current.frames[6].end_ms - b.current.frames[6].start_ms == (ms + 1) // 2
    _conserved(b)
