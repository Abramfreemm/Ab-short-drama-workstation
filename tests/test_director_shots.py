"""Local 3F camera decisions never buy time, names or spoken words from other shots."""

from __future__ import annotations

from itertools import pairwise

import pytest
from pydantic import ValidationError

from jiang_theatre.blocking.plan import build_blocking_plan
from jiang_theatre.camera.contracts import CameraOptions, CameraShot
from jiang_theatre.camera.plan import build_camera_plan
from jiang_theatre.director.shots import ShotEdit, Subject, edit_shots, piece_lengths
from jiang_theatre.production.plan import ProductionPlan, build_production_plan
from jiang_theatre.timing.contracts import TimingOptions
from jiang_theatre.timing.schedule import fit_lengths


def _plan(
    text: str, *, segment: int = 45000, budget: int = 180000, sparse: bool = False
) -> ProductionPlan:
    camera = build_camera_plan(
        text,
        options=CameraOptions(density="sparse" if sparse else "auto"),
        timing_options=TimingOptions(
            pace_mode="vertical" if sparse else "standard",
            segment_ms=segment,
            target_ms=budget,
            max_dialogue_chars=24 if sparse else 72,
        ),
    )
    return build_production_plan(build_blocking_plan(camera, original=text))


def _apply(p: ProductionPlan, *edits: ShotEdit) -> tuple[CameraShot, ...]:
    return edit_shots(p, p.blocking.camera.shots, p.blocking.frames, edits)


@pytest.fixture(scope="module")
def keys() -> ProductionPlan:
    # Independent input; no serialized plans or export directories required.
    return _plan(
        "第1集 还钥匙\n内 值班室 夜\n出场人物：林晓、程舟、值班员\n"
        "（林晓站在窗边。）\n林晓：我在这里等了整整一夜。\n（程舟走进房间，走到林晓身边。）\n"
        "程舟：车站的灯都灭了，你怎么还没走？\n林晓（看向程舟）：你把钥匙带来了吗？\n"
        "程舟：我一直带在身上。\n（程舟拿起钥匙。）\n（程舟将钥匙递给林晓。）\n"
        "林晓：明天开门的人就不是我了。\n外 站台 晨\n林晓（电话里）：我上车了。\n程舟：到了给我打电话。",
        segment=8000,
    )


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"shot_id": 1},
        {"shot_id": 1, "subject": None},
        {"shot_id": True, "size": "中景"},
        {"shot_id": "1", "angle": "侧面"},
        {"shot_id": 0, "size": "近景"},
        {"shot_id": -1, "movement": "固定"},
        {"shot_id": 1, "duration_ms": False},
        {"shot_id": 1, "duration_ms": 3.5},
        {"shot_id": 1, "duration_ms": 0},
        {"shot_id": 1, "duration_ms": "1000"},
        {"shot_id": 1, "size": "敏感测试原文"},
        {"shot_id": 1, "movement": "移动"},
        {"shot_id": 1, "angle": "正面"},
        {"shot_id": 1, "size": "中景", "speaker": "敏感测试原文"},
        {"shot_id": 1, "subject": {"kind": "person"}},
        {"shot_id": 1, "subject": {"kind": "reaction", "name": "　"}},
        {"shot_id": 1, "subject": {"kind": "speaker", "name": "敏感测试原文"}},
        {"shot_id": 1, "subject": {"kind": "environment", "name": "某人"}},
        {"shot_id": 1, "subject": {"kind": "prop", "name": ""}},
        {"shot_id": 1, "subject": {"kind": "listener", "name": 1}},
        {"shot_id": 1, "subject": {"kind": "pair", "name": "青", "alias": "敏感测试原文"}},
        {"shot_id": 1, "subject": {"kind": "actor", "name": "敏感测试原文"}},
    ],
)
def test_strict_edit_contracts(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError) as exc:
        ShotEdit.model_validate(bad)
    assert "敏感测试原文" not in str(exc.value)


def test_reject_duplicate_missing_noop_and_bypassed_inputs(keys: ProductionPlan) -> None:
    a = ShotEdit(shot_id=1, size="近景")
    for invalid in (
        (a, ShotEdit(shot_id=1, angle="侧面")),
        (a, ShotEdit(shot_id=999, size="中景")),
        (ShotEdit(shot_id=1, duration_ms=1700),),
        (a.model_copy(update={"size": "非法"}),),
        (a.model_copy(update={"shot_id": True}),),
    ):
        with pytest.raises(ValueError):
            _apply(keys, *invalid)
    assert _apply(keys) == keys.blocking.camera.shots


def test_reaction_accepts_cue_in_second_piece_only_and_reuses_objects(keys: ProductionPlan) -> None:
    original = keys.blocking.camera.shots
    shot = original[6]
    before = keys.model_dump_json()
    assert shot.source_lines == (10, 11)
    assert [c.source_line for c in shot.cues if c.kind == "actor" and c.excerpt == "林晓"] == [11]
    edit = ShotEdit(shot_id=7, subject=Subject(kind="reaction", name="林晓"), size="近景")
    revised = _apply(keys, edit)
    assert keys.model_dump_json() == before
    assert all(old is new for old, new in zip(original, revised, strict=True) if old.shot_id != 7)
    c7 = revised[6]
    assert (c7.purpose, c7.focus.role, c7.focus.label) == ("反应", "actor", "林晓")
    assert c7.speaker is None and c7.audio == "无对白" and c7.size == "近景"
    assert (c7.cues, c7.timing_ids, c7.source_lines) == (shot.cues, (7,), (10, 11))
    assert "人工" in c7.reasons[0] and not set(shot.reasons).intersection(c7.reasons)
    assert CameraShot.model_validate_json(c7.model_dump_json()) == c7
    restored = edit_shots(
        keys,
        revised,
        keys.blocking.frames,
        (ShotEdit(shot_id=7, subject=Subject(kind="prop", name="钥匙"), size=shot.size),),
    )
    assert restored == original and restored[6] is shot


def test_presence_and_literal_name_are_both_required() -> None:
    p = _plan(
        "甲：你来了。\n（乙拿起钥匙。）\n（乙将钥匙递给丙。）\n丙：你们在这里等我吗？\n乙：谢谢。"
    )
    assert [tuple(a.name for a in f.actors) for f in p.blocking.frames if f.shot_id == 2] == [
        ("甲", "乙"),
        ("甲", "乙", "丙"),
    ]
    for name in ("甲", "丙", "小乙", "敏感测试原文"):
        with pytest.raises(ValueError) as exc:
            _apply(p, ShotEdit(shot_id=2, subject=Subject(kind="reaction", name=name)))
        assert "敏感测试原文" not in str(exc.value)
    person = _apply(p, ShotEdit(shot_id=2, subject=Subject(kind="person", name="乙")))[1]
    assert (person.focus.label, person.focus.role, person.purpose) == ("乙", "actor", "动作")
    space = _apply(p, ShotEdit(shot_id=2, subject=Subject(kind="environment")))[1]
    assert space.focus.role == "environment" and space.audio == "无对白"


def test_switch_between_listener_speaker_pair_and_prop(keys: ProductionPlan) -> None:
    original = keys.blocking.camera.shots
    listener = _apply(keys, ShotEdit(shot_id=5, subject=Subject(kind="listener", name="程舟")))
    s = listener[4]
    assert (s.focus.role, s.focus.label, s.focus.context_id) == ("listener", "程舟", 4)
    assert s.speaker == s.focus.partner == "林晓" and s.audio == "画外续声"
    restored = edit_shots(
        keys,
        listener,
        keys.blocking.frames,
        (ShotEdit(shot_id=5, subject=Subject(kind="pair", name="程舟")),),
    )
    assert restored == original
    pair = _apply(
        keys, ShotEdit(shot_id=6, angle="平视", subject=Subject(kind="pair", name="林晓"))
    )
    assert pair[5].audio == "同期" and pair[5].speaker == pair[5].focus.label == "程舟"
    assert pair[5].focus.context_id == 5 and pair[5].focus.partner == "林晓"
    reaction = _apply(keys, ShotEdit(shot_id=5, subject=Subject(kind="reaction", name="程舟")))[4]
    assert reaction.focus.role == "listener" and reaction.purpose == "反应"
    assert reaction.speaker == "林晓" and reaction.audio == "画外续声"
    speaker = _apply(keys, ShotEdit(shot_id=5, subject=Subject(kind="reaction", name="林晓")))[4]
    assert speaker.focus.role == "speaker" and speaker.speaker == "林晓" and speaker.audio == "同期"
    shoulder = _apply(keys, ShotEdit(shot_id=5, subject=Subject(kind="speaker"), angle="过肩"))[4]
    assert shoulder.focus.context_id == 4 and shoulder.focus.partner == "程舟"
    p = _plan(
        "甲：我看见你们了。\n乙（拿起钥匙）：我没有找到手机。\n（甲拿起手机。）\n乙：我还要去上班。"
    )
    on = _apply(p, ShotEdit(shot_id=2, subject=Subject(kind="speaker")))
    assert on[1].audio == "同期" and on[1].speaker == on[1].focus.label == "乙"
    back = edit_shots(
        p, on, p.blocking.frames, (ShotEdit(shot_id=2, subject=Subject(kind="prop", name="钥匙")),)
    )
    assert back == p.blocking.camera.shots and back[1].audio == "画外续声"
    with pytest.raises(ValueError, match="道具"):
        _apply(p, ShotEdit(shot_id=2, subject=Subject(kind="prop", name="手机")))


@pytest.mark.parametrize(
    "edit",
    [
        ShotEdit(shot_id=7, subject=Subject(kind="speaker")),
        ShotEdit(shot_id=5, subject=Subject(kind="environment")),
        ShotEdit(shot_id=5, subject=Subject(kind="prop", name="钥匙")),
        ShotEdit(shot_id=5, subject=Subject(kind="listener", name="林晓")),
        ShotEdit(shot_id=1, subject=Subject(kind="person", name="值班员")),
        ShotEdit(shot_id=9, subject=Subject(kind="speaker")),
        ShotEdit(shot_id=9, subject=Subject(kind="reaction", name="林晓")),
        ShotEdit(shot_id=10, subject=Subject(kind="listener", name="林晓")),
        ShotEdit(shot_id=1, angle="过肩"),
        ShotEdit(shot_id=4, angle="主观"),
        ShotEdit(shot_id=7, movement="跟拍"),
        ShotEdit(shot_id=1, movement="缓推"),
        ShotEdit(shot_id=3, duration_ms=1799),
        ShotEdit(shot_id=3, subject=Subject(kind="person", name="林晓")),
        ShotEdit(shot_id=6, subject=Subject(kind="listener", name="林晓")),
        ShotEdit(shot_id=7, duration_ms=999),
        ShotEdit(shot_id=7, duration_ms=3401),
    ],
)
def test_invalid_combinations_fail_closed_without_exposing_script(
    keys: ProductionPlan, edit: ShotEdit
) -> None:
    with pytest.raises(ValueError) as exc:
        _apply(keys, edit)
    assert all(text not in str(exc.value) for text in ("林晓", "程舟", "走进房间", "input_value"))


def test_voice_only_or_channel_switch_never_supplies_a_face() -> None:
    for label in (
        "甲内心OS：我不想去。",
        "甲（电话里）：好。\n甲：再见。",
        "甲（电话里）：我很快就来。",
    ):
        p = _plan("甲：请你回来吧。\n乙：我先走了。\n" + label)
        s = p.blocking.camera.shots[-1]
        assert s.audio in ("画外音", "远端", "混合声源") and p.blocking.frames[-1].actors
        for sub in (
            Subject(kind="speaker"),
            Subject(kind="listener", name="乙"),
            Subject(kind="person", name="甲"),
        ):
            with pytest.raises(ValueError):
                _apply(p, ShotEdit(shot_id=s.shot_id, subject=sub))


def test_history_uses_the_new_clock_and_does_not_cross_scenes() -> None:
    p = _plan(
        "甲：今天的太阳很大。\n（甲站在窗边。）\n（甲坐下。）\n（甲站起。）\n（甲点头。）\n乙：还在这里等吗？"
    )
    edit = ShotEdit(shot_id=4, subject=Subject(kind="listener", name="甲"))
    with pytest.raises(ValueError, match="6000"):
        _apply(p, edit)
    revised = _apply(p, edit, ShotEdit(shot_id=3, duration_ms=2600))
    assert revised[3].start_ms - revised[0].end_ms == 6000
    with pytest.raises(ValueError, match="6000"):
        edit_shots(p, revised, p.blocking.frames, (ShotEdit(shot_id=3, duration_ms=2601),))
    fresh = _plan(
        "内 大厅 日\n甲：今天的太阳很大。\n外 门口 日\n（甲站在窗边。）\n乙：还在这里等吗？\n甲：是。"
    )
    assert any(a.name == "甲" for a in fresh.blocking.frames[2].actors)
    with pytest.raises(ValueError, match="实名"):
        _apply(fresh, ShotEdit(shot_id=3, subject=Subject(kind="listener", name="甲")))


def test_back_pov_mover_and_adjacency() -> None:
    p = _plan(
        "甲：请你回来吧。\n乙（背对镜头）：我在这里等了很久。\n（甲背对镜头。）\n甲：我们走吧。"
    )
    for key in (2, 3):
        with pytest.raises(ValueError, match="背对"):
            _apply(p, ShotEdit(shot_id=key, angle="仰拍"))
    p = _plan(
        "甲：我在这里等你。\n乙：我没有别的地方可以去。\n（甲看向乙。）\n（甲走向窗边，乙点头。）\n乙：那你就先回家吧。"
    )
    with pytest.raises(ValueError, match="视线"):
        _apply(p, ShotEdit(shot_id=3, angle="主观"))
    pov = _apply(p, ShotEdit(shot_id=3, subject=Subject(kind="person", name="乙"), angle="主观"))
    assert pov[2].angle == "主观" and pov[2].focus.label == "乙"
    with pytest.raises(ValueError, match="跟拍"):
        _apply(p, ShotEdit(shot_id=4, subject=Subject(kind="reaction", name="乙")))
    short = _apply(p, ShotEdit(shot_id=4, duration_ms=1500, movement="固定"))
    assert short[3].duration_ms == 1500
    p = _plan("内 屋 日\n" + "\n".join(f"{n}：我没有别的地方可以去。" for n in "甲乙丙丁戊"))
    m1, m2, m3, m5 = (ShotEdit(shot_id=n, movement="横移") for n in (1, 2, 3, 5))
    assert [s.shot_id for s in _apply(p, m1, m3) if s.movement != "固定"] == [1, 3]
    for edits in ((m1, m2), (m1, m3, m5)):
        with pytest.raises(ValueError, match="运镜"):
            _apply(p, *edits)


def test_per_shot_fit_preserves_other_pieces_and_restores_baseline(keys: ProductionPlan) -> None:
    original = keys.blocking.camera.shots
    frames = keys.blocking.frames
    lengths = tuple(f.end_ms - f.start_ms for f in frames)
    changed = _apply(keys, ShotEdit(shot_id=7, duration_ms=2901))
    assert piece_lengths(keys, changed) == (*lengths[:6], 1451, 1450, *lengths[8:])
    assert all(a.end_ms == b.start_ms for a, b in pairwise(changed))
    assert all(a is b for a, b in zip(original[:6], changed[:6], strict=True))
    for a, b in zip(original[7:], changed[7:], strict=True):
        assert a.start_ms - b.start_ms == 499
        assert a.model_dump(exclude={"start_ms", "end_ms"}) == b.model_dump(
            exclude={"start_ms", "end_ms"}
        )
    back = edit_shots(keys, changed, frames, (ShotEdit(shot_id=7, duration_ms=3400),))
    assert back == original and piece_lengths(keys, back) == lengths
    assert all(a is b for a, b in zip(back, original, strict=True))


def test_restore_preserves_original_global_rounding_and_sparse_slots() -> None:
    p = _plan(
        "内 屋 日\n甲：你先回去吧。\n（甲起身。）\n（甲站在门口。）\n甲：你先把文件给我。\n（甲走到门口，放下钥匙。）\n（甲离开。）\n乙：我已经没有别的地方可以去了。",
        budget=9050,
    )
    original = p.blocking.camera.shots
    c = original[3]
    slots = p.blocking.camera.timing.shots
    pieces = [piece for t in c.timing_ids for piece in slots[t - 1].pieces]
    assert [x.duration_ms for x in pieces] != fit_lengths(
        [x.estimate for x in pieces], c.duration_ms
    )
    changed = _apply(p, ShotEdit(shot_id=4, duration_ms=c.duration_ms - 1))
    restored = edit_shots(
        p, changed, p.blocking.frames, (ShotEdit(shot_id=4, duration_ms=c.duration_ms),)
    )
    assert piece_lengths(p, restored) == tuple(
        q.duration_ms for q in p.blocking.camera.timing.iter_pieces()
    )
    sparse = _plan(
        "内 室 日\n甲：" + "我们在站台上等了很久。" * 8 + "\n乙：后来呢？",
        segment=30000,
        sparse=True,
    )
    shots = sparse.blocking.camera.shots
    assert len(shots[0].timing_ids) > 1
    changed = _apply(sparse, ShotEdit(shot_id=1, duration_ms=shots[0].duration_ms - 10))
    assert [x.timing_ids for x in shots] == [x.timing_ids for x in changed]
    assert len(piece_lengths(sparse, changed)) == len(sparse.blocking.frames)
    assert changed[-1].focus.context_id == shots[-2].timing_ids[-1]


def test_no_borrowing_across_segments_or_episodes_and_no_worse_existing_shortfall() -> None:
    src = "甲：我在这里等你。\n乙：我没有别的地方可以去。"
    p = _plan(f"第1集\n内 屋 日\n{src}\n第2集\n内 屋 日\n{src}", budget=4000)
    first, _, third, _ = p.blocking.camera.shots
    shorter = ShotEdit(shot_id=1, duration_ms=first.duration_ms - 1)
    longer = ShotEdit(shot_id=3, duration_ms=third.duration_ms + 1)
    with pytest.raises(ValueError, match="本集"):
        _apply(p, shorter, longer)
    moved = _apply(p, shorter)
    assert moved[2].start_ms == 3999 and moved[2].duration_ms == third.duration_ms
    p = _plan(f"内 屋 日\n{src}\n{src}", segment=4000, budget=8000)
    with pytest.raises(ValueError, match="分段"):
        _apply(p, shorter, longer)
    p = _plan(src, budget=10)
    assert not p.blocking.camera.timing.feasible
    assert _apply(p, ShotEdit(shot_id=1, size="特写"))[-1].end_ms == p.total_ms
    with pytest.raises(ValueError, match="本集"):
        _apply(p, ShotEdit(shot_id=1, duration_ms=p.blocking.camera.shots[0].duration_ms + 1))


def test_reject_missing_swapped_or_rewritten_source_coordinates(keys: ProductionPlan) -> None:
    shots = keys.blocking.camera.shots
    frames = keys.blocking.frames
    for wrong in (
        shots[:-1],
        shots[::-1],
        (shots[0].model_copy(update={"timing_ids": (2,)}), *shots[1:]),
        (shots[0].model_copy(update={"speaker": "甲"}), *shots[1:]),
    ):
        with pytest.raises(ValueError):
            piece_lengths(keys, wrong)
        with pytest.raises(ValueError):
            edit_shots(keys, wrong, frames, ())
    for patch in (
        {"audio": "同期", "focus": shots[1].focus},
        {"angle": "敏感测试原文"},
        {"start_ms": "敏感测试原文"},
    ):
        bad = shots[8].model_copy(update=patch)
        with pytest.raises(ValueError) as exc:
            edit_shots(keys, (*shots[:8], bad, shots[9]), frames, ())
        assert "敏感测试原文" not in str(exc.value) and "林晓" not in str(exc.value)
    for bad_frames in (
        frames[:-1],
        frames[::-1],
        (frames[0].model_copy(update={"part": 2}), *frames[1:]),
    ):
        with pytest.raises(ValueError):
            edit_shots(keys, shots, bad_frames, ())
