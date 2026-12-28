"""Acceptance tests: a change of visual language never rewrites the approved production."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from defusedxml import ElementTree
from pydantic import ValidationError

from jiang_theatre import (
    DirectorSheet,
    Edit,
    EditSheet,
    EngineOptions,
    GradeEdit,
    GradeOptions,
    LightOptions,
    ProductionOptions,
    ReviewSheet,
    SceneLightEdit,
    SoundEdit,
    SoundOptions,
    apply_revision,
    build_asset_pack,
    build_blocking_plan,
    build_camera_plan,
    build_grade_plan,
    build_lighting_plan,
    build_production_plan,
    build_sound_plan,
    restore_sheet,
    sound_group_payload,
    sound_trace,
    style_diff_markdown,
    style_group_payload,
    style_markdown,
    style_palette_svg,
    style_trace,
)
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object
from jiang_theatre.visual import PRESETS, StyleFrame
from jiang_theatre.visual.contracts import StyleEdit, StyleOptions
from jiang_theatre.visual.plan import StylePlan, build_style_plan
from jiang_theatre.visual.profiles import StyleProfile, preset


@pytest.fixture(scope="module")
def studio() -> StylePlan:
    return build_style_plan(
        read_document(Path(__file__).parent / "fixtures/visual.md").text, strict=True
    )


def _local(p: StylePlan, **patch: Any) -> StyleOptions:
    return StyleOptions(
        expected_context=p.sound.context_digest,
        profile=p.options.profile,
        edits=(StyleEdit.model_validate({"reason": "局部调整", **patch}),),
    )


def test_effective_references_not_group_union(studio: StylePlan) -> None:
    assert studio.total_ms == 20478 and len(studio.frames) == 12
    f, g = studio.frame(5), studio.frame(6)
    assert f.shot_id == g.shot_id == 4 and f.role == "prop" and g.role != "prop"
    assert any(r.card_id == "prop.p8.1.v1" for r in f.bindings) and not any(
        r.card_id == "prop.p8.1.v1" for r in g.bindings
    )
    assert not f.people and not g.people
    assert studio.frame(11).people == () and studio.sound.frame(11).speaker == "许宁"
    assert (
        studio.frame(9).note is None
        and "blackout" in studio.frame(9).guards
        and studio.sound.frame(9).text == "他就在门口。"
    )
    assert studio.frame(8).state_ids == (2, 3, 4) and "transition" in studio.frame(8).guards


def test_single_shot_changes_two_and_only_two_pieces(studio: StylePlan) -> None:
    next_plan = studio.revise(
        _local(studio, shot_id=4, profile=preset("cel")), reason="钥匙镜改为二维", strict=True
    )
    assert next_plan.revision == 2 and next_plan.sound == studio.sound
    assert [f.frame_id for f, g in zip(next_plan.frames, studio.frames, strict=True) if f != g] == [
        5,
        6,
    ]
    assert (
        next_plan.frame(5).note and next_plan.frame(6).note and next_plan.frame(5).basis == "shot"
    )
    restored = next_plan.restore(1, reason="退回最初设置", strict=True)
    assert (
        restored.revision == 3
        and restored.track == studio.track
        and restored.context_digest != studio.context_digest
    )
    assert restored.history[:2] == next_plan.history
    assert "2 片变化" in style_diff_markdown(studio, next_plan)
    assert "无片级风格变化" in style_diff_markdown(studio, restored)
    assert "恢复 V1" in style_markdown(restored)
    _check(restored)


def _check(p: StylePlan) -> None:
    assert p == StylePlan.model_validate_json(p.model_dump_json(exclude_none=True))
    assert p.total_ms == p.sound.total_ms == sum(f.end_ms - f.start_ms for f in p.frames)
    assert p.track == build_style_plan(p.sound, options=p.options).track
    profiles = {s.fingerprint for s in p.track.profiles}
    assert profiles == {f.note.profile_id for f in p.frames if f.note}
    b = p.sound.acting.grade.lighting.book
    cut = b.current
    for group in cut.groups:
        hand = style_group_payload(p, group.group_id)
        old = sound_group_payload(p.sound, group.group_id)
        assert hand.pop("kind") == "jiang-theatre-style-group"
        old.pop("kind")
        local = hand.pop("style")
        assert hand == old
        ids = [z.frame_id for z in group.pieces]
        assert [r["frame_id"] for r in local["frames"]] == ids
        assert {row["id"] for row in local["profiles"]} == {
            m.profile_id for i in ids if (m := p.frame(i).note)
        }
        assert {q["number"] for q in local["cues"]} == {
            i for fid in ids for i in p.frame(fid).evidence
        }
        assert all(i["frame_id"] in ids for i in local["issues"])
        for z in group.pieces:
            f = p.frame(z.frame_id)
            sh = cut.shots[z.shot_id - 1]
            grade = p.sound.acting.grade.frame(f.frame_id)
            assert (
                f.shot_id,
                f.timing_id,
                f.group_id,
                f.episode,
                f.scene,
                f.line_id,
                f.source_line,
                f.part,
                f.start_ms,
                f.end_ms,
            ) == (
                z.shot_id,
                z.timing_id,
                group.group_id,
                group.episode,
                group.scene,
                z.line_id,
                z.source_line,
                z.part,
                z.start_ms,
                z.end_ms,
            )
            assert f.state_ids == tuple(pt.state_id for pt in (grade.opening, *grade.steps))
            assert (f.angle, f.movement, f.size) == (sh.angle, sh.movement, sh.size)
            assert f.people == tuple(a.name for a in p.sound.acting.frame(f.frame_id).actors)
            for binding in f.bindings:
                assert binding.image_number in z.images
                ref = group.images[binding.image_number - 1]
                assert (ref.card_id, ref.revision, ref.character_id) == (
                    binding.card_id,
                    binding.revision,
                    binding.character_id,
                )
            if (
                f.shot_id in cut.locks
                or any(pt.mode != "lit" for pt in (grade.opening, *grade.steps))
                or not p.options.enabled
            ):
                assert f.note is None
            for n in f.evidence:
                cue = p.track.cues[n - 1]
                assert (
                    cue.scene == f.scene
                    and cue.source_line <= f.source_line
                    and (cue.frame_id or 0) <= f.frame_id
                )
    for shot in cut.shots:
        data = style_trace(p, shot.shot_id)
        old = sound_trace(p.sound, shot.shot_id)
        old.pop("kind")
        assert data.pop("kind") == "jiang-theatre-style-trace"
        view = data.pop("style")
        assert old == data and all(f["shot_id"] == shot.shot_id for f in view["frames"])


@pytest.mark.parametrize("key", tuple(PRESETS))
def test_every_medium_preserves_entire_parent(studio: StylePlan, key: str) -> None:
    raw = studio.sound.model_dump_json(exclude_none=True)
    p = build_style_plan(studio.sound, options=StyleOptions(profile=preset(key)), strict=True)
    assert p.sound.model_dump_json(exclude_none=True) == raw and p.track.cues == studio.track.cues
    assert p.track.profiles == (preset(key),) and len([f for f in p.frames if f.note]) == 10
    assert [f.frame_id for f in p.frames if not f.note] == [8, 9]
    hand = style_group_payload(p, 2)["style"]
    assert any(t["value"] == "黄铜" for c in hand["cards"] for t in c["traits"])
    assert any(t["value"] == "白衬衫" for c in hand["cards"] for t in c["traits"])
    assert "原有灯态顺序" in style_markdown(p) and "3000 K" in style_markdown(p)
    assert "蓝色外套" not in json.dumps(hand, ensure_ascii=False)
    note = p.frame(5).note
    assert note and ("灰阶" if key == "mono" else "不在道具上另加色") in note.palette_use
    assert (pair := p.frame(4).note) and (
        "灰阶" if key == "mono" else "避开肤色"
    ) in pair.palette_use
    assert (room := p.frame(1).note) and (
        "灰阶" if key == "mono" else "空间层次"
    ) in room.palette_use
    _check(p)


def test_scopes_and_clean_handoff(studio: StylePlan) -> None:
    edits = (
        StyleEdit(scene=1, profile=preset("retro"), reason="第一场原片"),
        StyleEdit(shot_id=4, profile=preset("ink"), reason="钥匙<标签>|局部"),
        StyleEdit(shot_id=8, disable=True, reason="第二场专有理由"),
    )
    options = StyleOptions(
        expected_context=studio.sound.context_digest, profile=preset("noir"), edits=edits
    )
    p = studio.revise(options, reason="整版私有注记", strict=True)
    assert [f.basis for f in p.frames] == ["scene"] * 4 + [
        "shot",
        "shot",
        "scene",
        "protected",
        "protected",
        "disabled",
        "global",
        "global",
    ]
    assert [s.name for s in p.track.profiles] == [preset(k).name for k in ("retro", "ink", "noir")]
    text = style_markdown(p)
    assert "&lt;标签&gt;" in text and "<标签>" not in text and "明确黑场" in text
    assert "钥匙<标签>" not in json.dumps(style_group_payload(p, 1), ensure_ascii=False)
    local = style_trace(p, 4)["style"]
    assert all(f["shot_id"] == 4 for f in local["frames"])
    assert "第一场原片" not in json.dumps(local, ensure_ascii=False)
    assert len(local["profiles"]) == 1 and local["profiles"][0]["id"] == preset("ink").fingerprint
    assert "整版私有注记" not in json.dumps(
        local, ensure_ascii=False
    ) and "第二场专有理由" not in json.dumps(local, ensure_ascii=False)
    _check(p)


def test_blackout_or_transition_never_restores_a_face(studio: StylePlan) -> None:
    for shot in (6, 7):
        request = _local(studio, shot_id=shot, profile=preset("cg"))
        bad = studio.revise(request, reason="反例")
        assert bad.frames == studio.frames and bad.track.issues[0].code == "protected"
        assert "未采用" in style_diff_markdown(studio, bad) and "未采用" in style_markdown(bad)
        with pytest.raises(ValueError):
            studio.revise(request, reason="暗态", strict=True)
        with pytest.raises(ValueError):
            bad.require_clear()
    clear = studio.revise(StyleOptions(enabled=False), reason="关闭")
    assert all(f.note is None and "disabled" in f.guards for f in clear.frames)
    assert not clear.track.profiles and "无附加风格" in style_markdown(clear)
    _check(clear)


def test_locked_camera_and_current_clock(studio: StylePlan) -> None:
    b = studio.sound.acting.grade.lighting.book
    sheet = DirectorSheet.model_validate(
        dict(
            expected_revision=b.revision,
            expected_head=b.head,
            reason="改第2镜，保留关键道具镜",
            shots=[dict(shot_id=2, angle="侧面")],
            lock=[4],
        )
    )
    changed = apply_revision(b, sheet, strict=True)
    p = build_style_plan(changed, options=StyleOptions(profile=preset("cg")), strict=True)
    assert [f.frame_id for f in p.frames if "locked" in f.guards] == [5, 6]
    assert not p.frame(5).note and not p.frame(6).note
    with pytest.raises(ValueError):
        p.revise(_local(p, shot_id=4, profile=preset("ink")), reason="不能解锁", strict=True)
    restored = apply_revision(changed, restore_sheet(changed, 1, "恢复机位，但保留锁"))
    assert restored.current.locks == (4,)
    with pytest.raises(ValueError):
        build_style_plan(restored, options=_local(studio, scene=1, disable=True))
    with pytest.raises(ValueError):
        style_diff_markdown(studio, p)
    _check(p)


def test_noir_cannot_replace_manual_illumination(studio: StylePlan) -> None:
    b = studio.sound.acting.grade.lighting.book
    opts = LightOptions(
        expected_head=b.head, scenes=(SceneLightEdit(scene=1, reason="锁定光比", ratio_tenths=36),)
    )
    light = build_lighting_plan(b, options=opts, strict=True)
    grade = build_grade_plan(
        light,
        options=GradeOptions(
            expected_context=light.context_digest,
            edits=(GradeEdit(frame_id=4, reason="压迫", pressure=91),),
        ),
    )
    p = build_style_plan(grade, options=StyleOptions(profile=preset("noir")), strict=True)
    assert p.sound.acting.grade == grade and grade.frame(4).closing.ratio_tenths == 36
    assert (note := p.frame(4).note) and "保留人工光影" in note.separation
    bad = build_lighting_plan(
        b,
        options=LightOptions(
            expected_head=b.head, scenes=(SceneLightEdit(scene=1, key="sun", reason="夜间日光"),)
        ),
    )
    conflict = build_style_plan(bad)
    assert all("light_error" in f.guards and not f.note for f in conflict.frames if f.scene == 1)
    with pytest.raises(ValueError):
        conflict.require_clear()
    _check(p)


def test_each_clock_only_changes_with_the_director(fixtures_dir: Path) -> None:
    text = read_document(fixtures_dir / "acting.md").text
    parent = build_sound_plan(text)
    b = parent.acting.grade.lighting.book
    sheet = DirectorSheet.model_validate(
        dict(
            expected_revision=b.revision,
            expected_head=b.head,
            reason="压缩第一片",
            shots=[dict(shot_id=6, duration_ms=2500)],
        )
    )
    p = build_style_plan(apply_revision(b, sheet, strict=True), strict=True)
    assert (
        p.total_ms == parent.total_ms - 487
        and p.frame(7).start_ms == parent.frame(7).start_ms - 487
    )
    f = p.frame(7)
    assert (
        f.people == ("林晓",)
        and p.sound.frame(7).speaker == "程舟"
        and f.note
        and "听者" in f.note.continuity
    )
    assert (
        p.sound.frame(8).continued_from == 7
        and p.sound.acting.frame(8).actors[0].continued_from == 6
    )
    assert not p.frame(16).note and p.sound.frame(16).text == "晚安。"
    assert not p.frame(17).people and not any(r.character_id for r in p.frame(17).bindings)
    _check(p)


def test_explicit_mode_switch_is_causal_and_reset_per_scene() -> None:
    src = "内 上海 1998年 夜\n甲：开机。\n（画面为黑白。）\n甲：走吧。\n（画面转为彩色。）\n甲：再见。\n外 南京 日\n乙：早。"
    p = build_style_plan(src, strict=True)
    lookup = {s.fingerprint: s for s in p.track.profiles}
    assert [lookup[f.note.profile_id].treatment for f in p.frames if f.note] == [
        "color",
        "monochrome",
        "monochrome",
        "color",
        "color",
        "color",
    ]
    assert [p.track.cues[n - 1].excerpt for n in p.frame(6).evidence] == ["南京"]
    assert "1998年" not in json.dumps(
        style_trace(p, p.frame(6).shot_id)["style"], ensure_ascii=False
    )
    b = p.revise(StyleOptions(profile=preset("cg")), reason="全剧试三维")
    assert [(i.code, i.frame_id) for i in b.track.issues] == [("treatment", 2), ("treatment", 3)]
    assert b.frames[1:3] == p.frames[1:3] and b.frame(4).basis == "global"
    with pytest.raises(ValueError):
        b.require_clear()
    fixed = b.revise(
        StyleOptions(
            expected_context=p.sound.context_digest,
            profile=preset("cg"),
            edits=tuple(
                StyleEdit(shot_id=n, reason="保留黑白", profile=preset("mono")) for n in (2, 3)
            ),
        ),
        reason="明确例外",
        strict=True,
    )
    assert fixed.frame(2).basis == "shot"
    _check(fixed)


def test_explicit_medium_and_treatment_are_independent() -> None:
    src = "内 客厅 日\n（画面为黑白。）\n（画面为二维动画。）\n甲：好。\n（画面为真人实拍。）\n甲：走。"
    p = build_style_plan(src, strict=True)
    lookup = {s.fingerprint: s for s in p.track.profiles}
    assert [lookup[f.note.profile_id].medium for f in p.frames if f.note] == [
        "live",
        "cel",
        "cel",
        "live",
        "live",
    ]
    assert all(s.treatment == "monochrome" for s in lookup.values())
    bad = p.revise(StyleOptions(profile=preset("cg")), reason="冲突")
    assert any(i.code == "medium" for i in bad.track.issues)
    mixed = build_style_plan("内 门厅 日\n（画面为黑白，画面转为彩色。）\n甲：好。")
    assert mixed.frame(1).guards == ("mixed",) and not mixed.frame(1).note and mixed.frame(2).note
    _check(p)


def test_empty_scene_never_assigns_a_style_to_the_next_scene() -> None:
    p = build_style_plan("内 上海 1998年 夜\n外 南京 日\n甲：好。")
    assert [c.excerpt for c in p.track.cues] == ["上海", "1998年", "南京"]
    assert p.frame(1).scene == 2 and p.frame(1).evidence == (3,)
    with pytest.raises(ValueError):
        p.revise(_local(p, scene=1, profile=preset("ink")), reason="无正文")
    with pytest.raises(ValueError):
        p.revise(_local(p, shot_id=999, disable=True), reason="不存在")


def test_out_of_order_parent_is_not_silently_repaired() -> None:
    text = "第1集\n内 上海 夜\n△她拿起黄铜钥匙。\n第2集\n外 江南 日\n△白衬衫。\n第1集\n外 香港 夜\n△蓝色工作服。"
    with pytest.raises(ValueError, match="片序"):
        build_style_plan(text)


def test_no_light_or_unknown_pack_never_fabricates_facts() -> None:
    text = "内 大厅 夜\n（台灯亮起。台灯熄灭。）\n甲：早。"
    p = build_style_plan(text)
    assert p.frame(2).guards == ("unlit",)
    q = p.revise(StyleOptions(profile=preset("cg")), reason="无灯")
    assert q.track.issues[0].code == "protected"
    unknown = build_style_plan(
        build_lighting_plan(
            "内 大厅 日\n甲：你好。", engine_options=EngineOptions(style="未知视觉稿")
        )
    )
    assert unknown.frame(1).guards == ("unmapped",) and "未映射" in style_markdown(unknown)
    with pytest.raises(ValueError):
        unknown.require_clear()
    revised = unknown.revise(StyleOptions(profile=preset("retro")), reason="明确指定", strict=True)
    assert revised.track.profiles == (preset("retro"),)
    bare = "内 大厅 日\n甲：早。"
    raw = build_blocking_plan(build_camera_plan(bare), original=bare)
    no_pack = build_style_plan(build_production_plan(raw))
    assert "unresolved" in no_pack.frame(1).guards and not no_pack.frame(1).note
    assert "本片使用的资产卡" not in style_markdown(no_pack)


@pytest.mark.parametrize("card", ["character.c1.1", "look.c1.1.v1", "prop.p8.1.v1", "scene.s1.v1"])
def test_lock_follows_identity_look_scene_or_prop_without_changing_assets(
    fixtures_dir: Path, card: str
) -> None:
    t = read_document(fixtures_dir / "visual.md").text
    base = build_asset_pack(t)
    sheet = EditSheet(
        kind="jiang-theatre-card-edits",
        schema_version="1.0",
        base_digest=base.fingerprint(),
        edits=(Edit(card_id=card, locked=True),),
    )
    pack = build_asset_pack(t, previous=base, edits=sheet)
    raw = pack.model_dump_json()
    p = build_style_plan(build_lighting_plan(t, pack=pack), strict=True)
    assert "已锁定" in style_markdown(p)
    changed = p.revise(StyleOptions(profile=preset("ink")), reason="换画风")
    assert changed.track.issues and all(i.code == "asset_lock" for i in changed.track.issues)
    assert all(
        any(card in r.locked for r in changed.frame(i.frame_id).bindings)
        for i in changed.track.issues
    )
    if card == "character.c1.1":
        q = p.revise(_local(p, shot_id=4, profile=preset("ink")), reason="整镜回退")
        assert q.frames == p.frames and q.track.issues[0].frame_id == 6
    assert pack.model_dump_json() == raw and changed.sound == p.sound
    _check(changed)


def test_locked_old_style_cannot_override_explicit_medium() -> None:
    text = "内 大厅 日\n（画面为二维动画。）\n甲：早。"
    pack = build_asset_pack(text)
    locked = build_asset_pack(
        text,
        previous=pack,
        edits=EditSheet(
            kind="jiang-theatre-card-edits",
            schema_version="1.0",
            base_digest=pack.fingerprint(),
            edits=(Edit(card_id="scene.s1.v1", locked=True),),
        ),
    )
    p = build_style_plan(build_lighting_plan(text, pack=locked))
    assert all("conflict" in f.guards and not f.note for f in p.frames)
    assert [(i.frame_id, i.code) for i in p.track.issues] == [(1, "asset_lock"), (2, "asset_lock")]
    with pytest.raises(ValueError):
        p.require_clear()
    _check(p)


def test_incomplete_framing_does_not_invent_people() -> None:
    from jiang_theatre.visual.constraints import _role

    assert _role("pair", ("林晓",), False) == "actor"
    assert _role("listener", (), False) == "anonymous"
    assert _role("speaker", (), False) == "anonymous"
    assert _role("pair", ("林晓", "程舟"), False) == "pair"


def test_scoped_failures_never_reveal_another_groups_reason(studio: StylePlan) -> None:
    p = studio.revise(
        _local(studio, shot_id=7, profile=preset("ink"), reason="不可见镜专有理由"),
        reason="全剧私人记录",
    )
    local = style_group_payload(p, 1)["style"]
    assert not local["issues"] and not local["edits"]
    assert "专有理由" not in json.dumps(local, ensure_ascii=False)
    assert "全剧私人记录" not in json.dumps(style_trace(p, 7), ensure_ascii=False)
    assert style_trace(p, 7)["style"]["issues"][0]["code"] == "protected"
    _check(p)


def test_anchored_profiles_across_three_episodes(fixtures_dir: Path) -> None:
    d = read_document(fixtures_dir / "continuity.md")
    review = ReviewSheet.model_validate(read_json_object(fixtures_dir / "continuity.review.json"))
    pack = build_asset_pack(d.text, source_map=d.mapping, review=review, strict=True)
    p = build_style_plan(
        build_production_plan(
            d.text,
            source_map=d.mapping,
            pack=pack,
            options=ProductionOptions(max_shots=1, require_audio=True),
        ),
        options=StyleOptions(profile=preset("retro")),
        strict=True,
    )
    assert {f.episode for f in p.frames} == {1, 2, 3} and p.track.profiles == (preset("retro"),)
    assert p.sound.frame(9).speaker == "林总" and p.frame(9).people == ("林晚",)
    assert any(
        b.card_id == "look.c1.1.v2" and b.character_id == "character.c1.1"
        for b in p.frame(9).bindings
    )
    assert "白衬衫" not in json.dumps(style_trace(p, 8)["style"], ensure_ascii=False)
    assert "黑色风衣" in json.dumps(style_trace(p, 8)["style"], ensure_ascii=False)
    _check(p)


def test_changed_parent_digest_blocks_old_local_choices(studio: StylePlan) -> None:
    s = studio.sound
    new = s.retune(
        SoundOptions(
            expected_context=s.input_digest,
            edits=(SoundEdit(frame_id=3, no_stress=True, reason="单独调整声音"),),
        ),
        strict=True,
    )
    assert s.context_digest != new.context_digest
    with pytest.raises(ValueError):
        studio.verify_sound(new)
    with pytest.raises(ValueError):
        build_style_plan(new, options=_local(studio, shot_id=2, disable=True))
    with pytest.raises(ValueError):
        style_diff_markdown(studio, build_style_plan(new))
    with pytest.raises(ValueError):
        studio.revise(studio.options, reason="重复")
    for k in (0, True, 3):
        with pytest.raises(ValueError):
            studio.restore(k, reason="不存在")
    for bad in (0, True, -1, 999):
        with pytest.raises(ValueError):
            studio.frame(bad)
    invalid: Any = {}
    with pytest.raises(ValueError):
        studio.revise(invalid, reason="无效")
    with pytest.raises(ValueError):
        build_style_plan(s, options=invalid)
    with pytest.raises(ValueError):
        build_style_plan(s, strict=invalid)
    with pytest.raises(ValueError):
        build_style_plan(s.model_copy(update={"context_digest": "0" * 64}))
    with pytest.raises(ValueError):
        studio.revise(StyleOptions().model_copy(update={"enabled": 2}), reason="类型")


@pytest.mark.parametrize(
    "changes",
    [
        {},
        dict(scene=1, disable=True),
        dict(shot_id=None, disable=True),
        dict(shot_id=True, disable=True),
        dict(shot_id=-1, disable=True),
        dict(disable=1),
        dict(disable=True, profile=preset("urban")),
        dict(reason="", disable=True),
        dict(reason="  ", disable=True),
        dict(reason="x" * 241, disable=True),
        dict(disable=True, script="改剧情"),
        dict(profile="cel"),
        dict(profile={"name": "错误"}),
        dict(shot_id=1.5, disable=True),
    ],
)
def test_invalid_choices(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        StyleEdit.model_validate({"shot_id": 1, "reason": "试稿", **changes})


def test_version_limits_and_scope_uniqueness(studio: StylePlan) -> None:
    x = StyleEdit(shot_id=1, disable=True, reason="停用")
    with pytest.raises(ValueError):
        StyleOptions(edits=(x,))
    with pytest.raises(ValueError):
        StyleOptions(expected_context=studio.sound.context_digest, edits=(x, x))
    with pytest.raises(ValueError):
        StyleOptions(enabled=False, profile=preset("retro"))
    with pytest.raises(ValueError):
        StyleOptions(expected_context=studio.sound.context_digest, edits=(x,) * 513)
    assert StyleOptions.model_validate_json(
        _local(studio, scene=1, disable=True).model_dump_json(exclude_none=True)
    ) == _local(studio, scene=1, disable=True)
    with pytest.raises(ValueError):
        StylePlan.model_validate(studio.model_dump() | dict(history=studio.history * 65))


@pytest.mark.parametrize(
    "path",
    [
        ("sound", "context_digest"),
        ("track", "frames"),
        ("track", "profiles"),
        ("track", "profiles", 0, "name"),
        ("track", "cues", 0, "excerpt"),
        ("track", "frames", 1, "evidence"),
        ("track", "frames", 1, "state_ids"),
        ("track", "frames", 1, "bindings", 1, "revision"),
        ("track", "frames", 1, "bindings", 1, "card_id"),
        ("track", "frames", 1, "note", "surface"),
        ("track", "frames", 1, "note", "profile_id"),
        ("track", "frames", 1, "start_ms"),
        ("track", "frames", 1, "part"),
        ("track", "frames", 1, "line_id"),
        ("track", "frames", 1, "shot_id"),
        ("track", "frames", 1, "source_line"),
        ("track", "frames", 1, "group_id"),
        ("track", "frames", 8, "guards"),
        ("history", 0, "head"),
        ("history", 0, "reason"),
        ("history", 0, "options", "enabled"),
        ("history", 0, "version"),
    ],
)
def test_tampering_never_replays(studio: StylePlan, path: tuple[Any, ...]) -> None:
    data = studio.model_dump(mode="json", exclude_none=True)
    d = data
    for key in path[:-1]:
        d = d[key]
    k = path[-1]
    value = d[k]
    d[k] = (
        not value
        if isinstance(value, bool)
        else value + 1
        if isinstance(value, int)
        else "x" * len(value)
        if isinstance(value, str)
        else value[:-1]
    )
    with pytest.raises(ValueError):
        StylePlan.model_validate(data)


def test_restoration_source_and_nested_frame_constraints(studio: StylePlan) -> None:
    p = studio.revise(StyleOptions(profile=preset("retro")), reason="初改").restore(
        1, reason="撤销"
    )
    data = p.model_dump(mode="json")
    data["history"][-1]["restored_from"] = 2
    with pytest.raises(ValueError):
        StylePlan.model_validate(data)
    f = studio.frame(4)
    bad: list[dict[str, Any]] = [
        dict(end_ms=f.start_ms),
        dict(basis="disabled"),
        dict(guards=["locked"]),
        dict(people=["甲", "甲"]),
        dict(bindings=f.bindings[::-1]),
    ]
    for patch in bad:
        with pytest.raises(ValueError):
            StyleFrame.model_validate(f.model_dump() | patch)


def test_palette_is_static_xml_and_reusable() -> None:
    svg = style_palette_svg()
    assert svg == style_palette_svg(tuple(PRESETS.values()))
    assert svg == (Path(__file__).parents[1] / "docs/style-palette.svg").read_text(encoding="utf-8")
    tree = ElementTree.fromstring(svg)
    assert len(tree.findall(".//{*}rect")) == 28
    assert all(
        key not in svg.lower() for key in ("<script", "href=", "url(", "<image", "javascript:")
    )
    for s in PRESETS.values():
        assert s.fingerprint[:12] in svg and all(c in svg for c in s.palette)
    custom = StyleProfile.model_validate(preset("cg").model_dump() | dict(name="风格" * 16))
    assert "…" in style_palette_svg((custom,))
    for rows in ((), (custom,) * 33, (custom.model_copy(update={"name": "<script>"}),)):
        with pytest.raises(ValueError):
            style_palette_svg(rows)
