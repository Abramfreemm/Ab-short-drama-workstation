"""Acceptance boundaries for 4C. All scripts live in the source distribution."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from jiang_theatre import (
    ActingEdit,
    ActingOptions,
    ActingPlan,
    DirectorSheet,
    GradeEdit,
    GradeOptions,
    LightOptions,
    ProductionOptions,
    ReviewSheet,
    SceneLightEdit,
    acting_diff_markdown,
    acting_group_payload,
    acting_markdown,
    acting_trace,
    apply_revision,
    build_acting_plan,
    build_asset_pack,
    build_grade_plan,
    build_lighting_plan,
    build_production_plan,
    grade_group_payload,
    restore_sheet,
)
from jiang_theatre.acting import ActingFrame, ActingMark
from jiang_theatre.acting.directions import budget
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object


@pytest.fixture(scope="module")
def letter() -> ActingPlan:
    doc = read_document(Path(__file__).parent / "fixtures" / "acting.md")
    return build_acting_plan(build_lighting_plan(doc.text, source_map=doc.mapping), strict=True)


def _edit(p: ActingPlan, fid: int, name: str, **params: Any) -> ActingOptions:
    return ActingOptions(
        expected_context=p.grade.context_digest,
        edits=(
            ActingEdit.model_validate(
                {"frame_id": fid, "actor": name, "reason": "只处理本片", **params}
            ),
        ),
    )


def test_real_speaker_listener_and_same_line(letter: ActingPlan) -> None:
    assert [f.part for f in letter.frames if f.source_line == 9] == [1, 2, 3, 4]
    a, b, c, d = (letter.frame(k) for k in (6, 7, 8, 9))
    assert (
        a.actors[0].role == "speaker"
        and a.actors[0].name == "程舟"
        and a.actors[0].tone == "sorrow"
    )
    assert (
        b.channel == "画外续声"
        and b.speaker == "程舟"
        and [(v.name, v.role) for v in b.actors] == [("林晓", "listener")]
    )
    assert b.actors[0].tone != "sorrow" and not b.actors[0].cue_numbers
    assert a.actors[0].character_id == c.actors[0].character_id and c.channel == "同期"
    assert c.actors[0].continued_from == 6 and d.actors[0].continued_from == 8
    assert all(not f.cues and not f.actors[0].suggestions for f in (c, d))
    assert [q.excerpt for f in (a, b, c, d) for q in f.cues].count("哽咽") == 1


def test_cannot_sneak_reaction_into_blackout(letter: ActingPlan) -> None:
    dark = next(f for f in letter.frames if f.source_line == 16)
    assert dark.cues and dark.actors[0].name == "林晓" and "dark" in dark.actors[0].guards
    assert not dark.actors[0].suggestions
    opts = _edit(letter, dark.frame_id, "林晓", intensity=90)
    review = build_acting_plan(letter.grade, options=opts)
    assert not review.frame(dark.frame_id).actors[0].suggestions and review.track.issues
    with pytest.raises(ValueError):
        review.require_clear()
    with pytest.raises(ValueError):
        build_acting_plan(letter.grade, options=opts, strict=True)


def test_disable_is_local_and_preserves_source(letter: ActingPlan) -> None:
    old = letter.frame(6)
    opts = _edit(letter, 6, "程舟", disable=True)
    revised = build_acting_plan(letter.grade, options=opts, strict=True)
    assert old.actors[0].suggestions and revised.frame(6).actors[0].suggestions == ()
    assert old.cues == revised.frame(6).cues and revised.grade == letter.grade
    assert [f for f in revised.frames if f.frame_id != 6] == [
        f for f in letter.frames if f.frame_id != 6
    ]
    assert "F6" in acting_diff_markdown(letter, revised)


def test_facts_are_not_transferred_on_a_listener_shot(letter: ActingPlan) -> None:
    with pytest.raises(ValueError):
        build_acting_plan(letter.grade, options=_edit(letter, 7, "程舟", intensity=66))
    with pytest.raises(ValueError):
        build_acting_plan(
            letter.grade, options=_edit(letter, 6, "程舟", tone="warmth", intensity=68), strict=True
        )
    remote = next(f for f in letter.frames if f.channel == "远端")
    assert not remote.actors and not remote.cues
    assert remote.speaker == "小满"
    with pytest.raises(ValueError):
        build_acting_plan(
            letter.grade, options=_edit(letter, remote.frame_id, "小满", intensity=100)
        )


def _check(p: ActingPlan) -> None:
    grade = p.grade
    cut = grade.lighting.book.current
    assert p.total_ms == cut.total_ms and len(p.frames) == len(cut.frames)
    assert (
        ActingPlan.model_validate_json(p.model_dump_json(exclude_none=True))
        == p
        == build_acting_plan(grade, options=p.options)
    )
    for group in cut.groups:
        data = acting_group_payload(p, group.group_id)
        up = grade_group_payload(grade, group.group_id)
        assert data.pop("kind") == "jiang-theatre-acting-group"
        up.pop("kind")
        local = data.pop("acting")
        assert data == up
        ids = [q.frame_id for q in group.pieces]
        assert [r["frame_id"] for r in local["frames"]] == ids
        assert all(
            row["frame_id"] in ids for key in ("edits", "issues", "events") for row in local[key]
        )
        for piece in group.pieces:
            f = p.frame(piece.frame_id)
            stage = cut.frames[f.frame_id - 1]
            shot = cut.shots[f.shot_id - 1]
            g = grade.frame(f.frame_id)
            assert (
                f.shot_id,
                f.timing_id,
                f.line_id,
                f.source_line,
                f.part,
                f.start_ms,
                f.end_ms,
                f.speaker,
                f.speaker_id,
                f.channel,
            ) == (
                piece.shot_id,
                piece.timing_id,
                piece.line_id,
                piece.source_line,
                piece.part,
                piece.start_ms,
                piece.end_ms,
                piece.speaker,
                piece.speaker_id,
                piece.channel,
            )
            assert (f.angle, f.size, f.scene, f.episode) == (
                shot.angle,
                shot.size,
                stage.scene,
                stage.episode,
            )
            if f.channel in ("画外音", "远端") or shot.focus.role in (
                "prop",
                "environment",
                "detail",
            ):
                assert not f.actors
            for a in f.actors:
                assert a.image_number in piece.images
                ref = group.images[a.image_number - 1]
                assert ref.kind == "person" and a.character_id == ref.character_id
                original = next(x for x in stage.actors if x.name == a.name)
                assert original.framing != "off"
                assert (a.pose_in, a.pose, a.gaze, a.gaze_basis) == (
                    original.pose_in,
                    original.pose,
                    original.gaze,
                    original.gaze_basis,
                )
                assert (
                    a.present_start == (original.basis != "entrance")
                    and a.present_end != original.leaving
                )
                assert len(a.suggestions) <= budget(f.size, a.role)
                assert not {s.channel for s in a.suggestions}.intersection(a.blocked)
                assert not any(
                    c.kind in {s.channel for s in a.suggestions}
                    for c in f.cues
                    if c.actor == a.name
                )
                if (
                    not p.options.enabled
                    or f.shot_id in cut.locks
                    or not a.present_end
                    or any(v.mode != "lit" for v in (g.opening, *g.steps))
                ):
                    assert not a.suggestions
                if a.role == "speaker":
                    assert a.character_id == f.speaker_id and f.channel == "同期"
                if a.continued_from is not None:
                    old = p.frame(a.continued_from)
                    assert (
                        old.line_id == f.line_id
                        and old.scene == f.scene
                        and old.episode == f.episode
                    )
                    assert any(actor.name == a.name for actor in old.actors) or any(
                        c.actor == a.name for c in old.cues
                    )
                assert all(f.cues[i - 1].actor == a.name for i in a.cue_numbers)
                assert all(1 <= i <= len(stage.events) for i in a.event_numbers)


def test_shift_camera_and_lock_without_stealing_first_slice(letter: ActingPlan) -> None:
    book = letter.grade.lighting.book
    request = DirectorSheet.model_validate(
        {
            "expected_revision": 1,
            "expected_head": book.head,
            "reason": "首片拍林晓听话",
            "shots": [
                {"shot_id": 6, "subject": {"kind": "listener", "name": "林晓"}, "angle": "侧面"}
            ],
            "lock": [11],
        }
    )
    changed = apply_revision(book, request, strict=True)
    p = build_acting_plan(changed, strict=True)
    f = p.frame(6)
    assert f.channel == "画外续声" and f.speaker == "程舟" and f.actors[0].name == "林晓"
    assert f.cues[0].actor == "程舟" and f.cues[0].excerpt == "哽咽" and not f.actors[0].cue_numbers
    assert p.frame(7).actors[0].continued_from == 6 and not p.frame(7).actors[0].suggestions
    back = p.frame(8).actors[0]
    assert (back.name, back.continued_from, back.tone, back.suggestions) == (
        "程舟",
        6,
        "sorrow",
        (),
    )
    assert "locked" in p.frame(11).actors[0].guards and not p.frame(11).actors[0].suggestions
    with pytest.raises(ValueError):
        build_acting_plan(p.grade, options=_edit(p, 11, "林晓", intensity=90), strict=True)
    assert "非本片取景人物" in acting_markdown(p)
    assert "画外续声" in acting_diff_markdown(letter, p)
    with pytest.raises(ValueError):
        build_acting_plan(changed, options=_edit(letter, 6, "程舟", disable=True))
    restored = apply_revision(changed, restore_sheet(changed, 1, "恢复原版"))
    keep = build_acting_plan(restored)
    assert keep.frame(6) == letter.frame(6) and not keep.frame(11).actors[0].suggestions
    assert book.revision == 1 and changed.revision == 2 and restored.revision == 3
    _check(p)


def test_off_camera_direction_survives_a_cut_back_without_a_new_performance(
    letter: ActingPlan,
) -> None:
    book = letter.grade.lighting.book
    sheet = DirectorSheet.model_validate(
        dict(
            expected_revision=book.revision,
            expected_head=book.head,
            reason="看听者",
            shots=[dict(shot_id=6, subject=dict(kind="listener", name="林晓"), angle="侧面")],
        )
    )
    changed = build_acting_plan(apply_revision(book, sheet), strict=True)
    assert changed.frame(8).actors[0].continued_from == 6
    assert changed.frame(6).actors[0].name == "林晓" and changed.frame(8).actors[0].name == "程舟"
    assert not changed.frame(8).actors[0].suggestions and not changed.frame(8).cues
    request = _edit(changed, 8, "程舟", tone="warmth", intensity=90)
    with pytest.raises(ValueError):
        build_acting_plan(changed.grade, options=request, strict=True)


def test_full_recovery_without_lock(letter: ActingPlan) -> None:
    book = letter.grade.lighting.book
    sheet = DirectorSheet.model_validate(
        dict(
            expected_revision=1,
            expected_head=book.head,
            reason="试反打",
            shots=[dict(shot_id=6, subject=dict(kind="listener", name="林晓"), angle="侧面")],
        )
    )
    other = apply_revision(book, sheet, strict=True)
    restored = build_acting_plan(
        apply_revision(other, restore_sheet(other, 1, "恢复原版")), strict=True
    )
    assert restored.track == letter.track and restored.context_digest != letter.context_digest
    assert "无片级表演变化" in acting_diff_markdown(letter, restored)
    with pytest.raises(ValueError):
        restored.verify_grade(letter.grade)
    with pytest.raises(ValueError):
        acting_diff_markdown(letter, build_acting_plan("甲：早。"))


def test_cross_group_continuity_keeps_local_numbers(fixtures_dir: Path) -> None:
    src = (fixtures_dir / "acting.md").read_text(encoding="utf-8")
    p = build_acting_plan(build_production_plan(src, options=ProductionOptions(max_shots=1)))
    assert p.frame(6).group_id != p.frame(8).group_id and p.frame(8).actors[0].continued_from == 6
    assert p.frame(8).actors[0].tone == "sorrow" and not p.frame(8).actors[0].suggestions
    hand = json.dumps(acting_group_payload(p, p.frame(8).group_id), ensure_ascii=False)
    assert "其实我早就" not in hand and "哽咽" not in hand and "最后一封。" not in hand
    _check(p)


def test_alias_card_and_close_prop_do_not_claim_faces(fixtures_dir: Path) -> None:
    doc = read_document(fixtures_dir / "continuity.md")
    review = ReviewSheet.model_validate(read_json_object(fixtures_dir / "continuity.review.json"))
    pack = build_asset_pack(doc.text, source_map=doc.mapping, review=review, strict=True)
    p = build_acting_plan(
        build_lighting_plan(doc.text, source_map=doc.mapping, pack=pack), strict=True
    )
    assert not p.frame(8).actors and p.grade.frame(8).peak
    assert (
        p.frame(9).speaker == "林总"
        and p.frame(9).actors[0].name == "林晚"
        and p.frame(9).actors[0].role == "speaker"
    )
    with pytest.raises(ValueError):
        build_acting_plan(p.grade, options=_edit(p, 9, "林总", disable=True))
    assert not p.frame(9).actors[0].continued_from
    _check(p)


def test_no_live_actors_for_cutaways_voices_or_carry_only(fixtures_dir: Path) -> None:
    p = build_acting_plan((fixtures_dir / "camera.md").read_text(encoding="utf-8"))
    assert p.frame(9).cues and not p.frame(9).actors
    assert p.frame(13).channel == "画外音" and not p.frame(13).actors
    assert p.frame(15).channel == "远端" and not p.frame(15).actors
    with pytest.raises(ValueError):
        p.require_clear()
    _check(p)


def test_entry_exit_gaze_and_ambiguity(letter: ActingPlan) -> None:
    entering = letter.frame(3).actors[0]
    leaving = letter.frame(13).actors[0]
    assert not entering.present_start and entering.present_end and entering.event_numbers == (1, 2)
    assert leaving.present_start and not leaving.present_end and leaving.guards[0] == "exit"
    assert all(a.name != "程舟" for f in letter.frames[13:] for a in f.actors)
    assert (
        letter.frame(4).actors[1].gaze == "林晓"
        and letter.frame(4).actors[1].gaze_basis == "explicit"
    )
    assert (
        "eyes" in letter.frame(4).actors[1].blocked
        and "breath" in letter.frame(5).actors[0].blocked
    )
    p = build_acting_plan("内 客厅 夜\n甲：过来。\n乙（陌生人皱眉）：闭嘴！")
    assert p.frame(2).cues[0].actor is None and all(
        "ambiguous" in v.guards and not v.suggestions for v in p.frame(2).actors
    )
    assert "归属待核" in acting_markdown(p)
    _check(letter)


@pytest.mark.parametrize(
    "script,guard",
    [
        ("内 房间 日\n甲（背对镜头，怒吼）：你给我滚出去！", "back"),
        ("内 客厅 日\n甲：早。\n乙（怒吼）：闭嘴！我把证据交出去了。", "foreground"),
        ("内 房间 日\n甲：嗯\n乙：哎", "short"),
    ],
)
def test_invisible_face_and_short_budget(script: str, guard: str) -> None:
    p = build_acting_plan(script)
    actors = [a for f in p.frames for a in f.actors if guard in a.guards]
    assert actors
    for a in actors:
        assert len(a.suggestions) <= 1
        if guard != "short":
            assert {"eyes", "expression", "breath"} <= set(a.blocked)
    _check(p)


def test_manual_edits_are_atomic_and_scoped(letter: ActingPlan) -> None:
    opts = _edit(letter, 6, "程舟", tone="anger", suppress=["eyes"], reason="测试|<script>")
    p = build_acting_plan(letter.grade, options=opts)
    assert p.track.issues[0].code == "conflict" and p.frame(6) == letter.frame(6)
    assert "<script>" not in acting_markdown(p) and "&lt;script&gt;" in acting_diff_markdown(
        letter, p
    )
    assert "未采用" in acting_markdown(p) and "eyes" not in p.frame(6).actors[0].blocked
    assert "测试|" not in json.dumps(acting_group_payload(p, 1), ensure_ascii=False)
    assert [q["frame_id"] for q in acting_trace(p, 6)["acting"]["issues"]] == [6]
    unavailable = build_acting_plan(letter.grade, options=_edit(letter, 2, "林晓", intensity=98))
    assert unavailable.track.issues[0].code == "unavailable" and unavailable.frame(
        2
    ) == letter.frame(2)
    quiet = build_acting_plan(
        letter.grade, options=_edit(letter, 7, "林晓", intensity=0), strict=True
    )
    assert quiet.frame(7).actors[0].intensity == 0 and not quiet.frame(7).actors[0].suggestions
    off = build_acting_plan(letter.grade, options=ActingOptions(enabled=False), strict=True)
    assert [f.cues for f in off.frames] == [f.cues for f in letter.frames] and all(
        not a.suggestions for f in off.frames for a in f.actors
    )
    _check(p)


def test_grade_and_light_edits_never_turn_into_facts(letter: ActingPlan) -> None:
    light = letter.grade.lighting
    opts = GradeOptions(
        expected_context=light.context_digest,
        edits=(GradeEdit(frame_id=2, pressure=95, reason="暗示压迫"),),
    )
    grade = build_grade_plan(light, options=opts)
    p = build_acting_plan(grade)
    assert p.frame(2).actors[0].basis == "grade" and not p.frame(2).cues
    with pytest.raises(ValueError):
        build_acting_plan(grade, options=_edit(letter, 7, "林晓", disable=True))
    conflict = build_lighting_plan(
        light.book,
        options=LightOptions(
            expected_head=light.book.head,
            scenes=(SceneLightEdit(scene=1, key="sun", reason="夜场日光反例"),),
        ),
    )
    p = build_acting_plan(conflict)
    assert p.grade.lighting.errors and all(
        "lighting_conflict" in a.guards and not a.suggestions
        for f in p.frames
        if f.scene == 1
        for a in f.actors
    )
    with pytest.raises(ValueError):
        p.require_clear()
    _check(p)


def test_light_transition_and_dialogue_only_tone() -> None:
    p = build_acting_plan("内 值班室 夜\n甲：早。\n（甲微笑。屋内一片漆黑。）\n甲：你给我滚出去！")
    assert any("transition" in a.guards for f in p.frames for a in f.actors)
    assert (
        p.frames[-1].actors[0].basis == "dialogue"
        and p.frames[-1].actors[0].tone == "anger"
        and not p.frames[-1].actors[0].suggestions
    )
    _check(p)


@pytest.mark.parametrize(
    "patch",
    [
        {},
        dict(tone="angry"),
        dict(disable=1),
        dict(intensity="15"),
        dict(intensity=-1),
        dict(intensity=101),
        dict(intensity=0.0),
        dict(intensity=True),
        dict(intensity=20, disable=True),
        dict(intensity=50, tone="neutral"),
        dict(suppress=["voice"]),
        dict(suppress=["body", "body"]),
        dict(actor="", tone="fear"),
        dict(frame_id=0, disable=True),
        dict(reason=" ", disable=True),
        dict(reason="a" * 241, disable=True),
        dict(speaker="甲"),
        dict(placement=20),
        dict(text="强行改写"),
    ],
)
def test_invalid_edit(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ActingEdit.model_validate({"frame_id": 7, "actor": "林晓", "reason": "试镜", **patch})


def test_invalid_plans_and_hidden_type_coercions(letter: ActingPlan) -> None:
    e = ActingEdit(frame_id=7, actor="林晓", reason="测试", disable=True)
    with pytest.raises(ValueError):
        ActingOptions(edits=(e,))
    with pytest.raises(ValueError):
        ActingOptions(expected_context=letter.grade.context_digest, edits=(e, e))
    with pytest.raises(ValueError):
        build_acting_plan(letter.grade, options=_edit(letter, 999, "甲", disable=True))
    incorrect: Any = {"unknown": 1}
    with pytest.raises(ValueError):
        build_acting_plan(incorrect)
    with pytest.raises(ValueError):
        build_acting_plan(letter.grade, options=incorrect)
    with pytest.raises(ValueError):
        build_acting_plan(letter.grade, strict=incorrect)
    invalid: tuple[Any, ...] = (0, True, -1, 1.0, 999)
    for k in invalid:
        with pytest.raises(ValueError):
            letter.frame(k)
    forged = letter.grade.track.model_copy(update={"frames": letter.grade.frames[:-1]})
    with pytest.raises(ValueError):
        build_acting_plan(letter.grade.model_copy(update={"track": forged}))
    with pytest.raises(ValueError):
        build_acting_plan(letter.grade, options=ActingOptions().model_copy(update={"enabled": 3}))


@pytest.mark.parametrize(
    "path",
    [
        ("context_digest",),
        ("grade", "context_digest"),
        ("grade", "track", "frames", 5, "end", "pressure"),
        ("options", "enabled"),
        ("track", "frames"),
        ("track", "frames", 5, "shot_id"),
        ("track", "frames", 5, "group_id"),
        ("track", "frames", 5, "source_line"),
        ("track", "frames", 5, "timing_id"),
        ("track", "frames", 5, "start_ms"),
        ("track", "frames", 5, "speaker"),
        ("track", "frames", 5, "cues", 0, "excerpt"),
        ("track", "frames", 5, "cues", 0, "actor"),
        ("track", "frames", 5, "actors", 0, "intensity"),
        ("track", "frames", 5, "actors", 0, "manual"),
        ("track", "frames", 5, "actors", 0, "image_number"),
        ("track", "frames", 5, "actors", 0, "suggestions"),
        ("track", "frames", 5, "actors", 0, "suggestions", 0, "text"),
        ("track", "frames", 5, "actors", 0, "cue_numbers"),
        ("track", "frames", 7, "actors", 0, "continued_from"),
        ("track", "frames", 5, "actors", 0, "present_end"),
        ("track", "frames", 15, "actors", 0, "guards"),
    ],
)
def test_reject_forged_advice(letter: ActingPlan, path: tuple[Any, ...]) -> None:
    doc = letter.model_dump(mode="json", exclude_none=True)
    obj = doc
    for k in path[:-1]:
        obj = obj[k]
    k = path[-1]
    old = obj[k]
    obj[k] = (
        not old
        if isinstance(old, bool)
        else old + 1
        if isinstance(old, int)
        else old[:-1]
        if isinstance(old, list)
        else "x" * len(old)
    )
    with pytest.raises(ValidationError):
        ActingPlan.model_validate(doc)


def test_actor_constraints_do_not_require_full_replay(letter: ActingPlan) -> None:
    a = letter.frame(6).actors[0].model_dump()
    actor_patches: list[dict[str, Any]] = [
        dict(role="partner"),
        dict(intent="action"),
        dict(blocked=["eyes"]),
        dict(intensity=0),
        dict(cue_numbers=[]),
        dict(basis="carry"),
    ]
    for patch in actor_patches:
        with pytest.raises(ValueError):
            ActingMark.model_validate(a | patch)
    frame = letter.frame(6).model_dump()
    frame_patches: list[dict[str, Any]] = [
        dict(actors=[a, a]),
        dict(channel="远端"),
        dict(actors=[a | dict(continued_from=6)]),
        dict(actors=[a | dict(cue_numbers=[2])]),
    ]
    for patch in frame_patches:
        with pytest.raises(ValueError):
            ActingFrame.model_validate(frame | patch)


def test_no_pack_holds_unresolved_and_preserves_pose() -> None:
    from jiang_theatre import build_blocking_plan, build_camera_plan

    text = "内 书房 夜\n甲：早。\n（甲坐下。）\n甲：谢谢你。"
    raw = build_blocking_plan(build_camera_plan(text), original=text)
    p = build_acting_plan(build_production_plan(raw))
    assert all("unresolved" in a.guards and not a.suggestions for f in p.frames for a in f.actors)
    assert "未说明 → 坐姿" in acting_markdown(p)
    with pytest.raises(ValueError):
        p.require_clear()
    _check(p)


def test_retiming_only_uses_effective_clock(letter: ActingPlan) -> None:
    b = letter.grade.lighting.book
    sheet = DirectorSheet.model_validate(
        dict(
            expected_revision=b.revision,
            expected_head=b.head,
            reason="压缩首片",
            shots=[dict(shot_id=6, duration_ms=2500)],
        )
    )
    p = build_acting_plan(apply_revision(b, sheet, strict=True), strict=True)
    assert p.total_ms == letter.total_ms - 487 and p.frame(6).cues == letter.frame(6).cues
    assert p.frame(6).actors[0].intensity < letter.frame(6).actors[0].intensity
    assert "00:10.613" in acting_diff_markdown(letter, p)
    _check(p)
