"""Camera choices may change. The timed script, attribution and source coordinates may not."""

from collections import Counter
from itertools import pairwise
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from jiang_theatre import (
    CameraOptions,
    CameraPlan,
    EngineOptions,
    EpisodeTarget,
    TimingOptions,
    analyze_beats,
    build_camera_plan,
    build_timing_plan,
    camera_markdown,
    compare_camera_plans,
    generate,
    parse_script,
)
from jiang_theatre.camera import camera_diff_markdown
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_script


def _validate(plan: CameraPlan) -> None:
    timing = plan.timing
    assert [t for s in plan.shots for t in s.timing_ids] == [s.shot_id for s in timing.shots]
    assert [s.shot_id for s in plan.shots] == list(range(1, len(plan.shots) + 1))
    assert all(a.end_ms == b.start_ms for a, b in pairwise(plan.shots))
    assert sum(s.duration_ms for s in plan.shots) == plan.total_ms == timing.total_ms
    locations = {
        s.shot_id: (ep.episode, seg.scene, seg.segment_id)
        for ep in timing.episodes
        for seg in ep.segments
        for s in seg.shots
    }
    slots = timing.shots
    seen = set()
    for s in plan.shots:
        assert s.establishing == (s.scene not in seen)
        seen.add(s.scene)
        assert all(locations[t] == (s.episode, s.scene, s.segment_id) for t in s.timing_ids)
        assert (
            s.start_ms == slots[s.timing_ids[0] - 1].start_ms
            and s.end_ms == slots[s.timing_ids[-1] - 1].end_ms
        )
        assert len(s.reasons) >= 3 and all(s.reasons)
        assert len({p.unit_id for t in s.timing_ids for p in slots[t - 1].pieces}) == 1
        if s.duration_ms < 1800:
            assert s.movement == "固定"
        if s.angle == "过肩":
            assert s.focus.partner and s.focus.label == s.speaker
        if s.angle == "主观":
            assert any(c.kind == "gaze" for c in s.cues)
        if s.movement == "跟拍":
            assert any(c.kind == "motion" for c in s.cues)
        if s.focus.context_id:
            assert (
                s.focus.context_id < s.timing_ids[0] and locations[s.focus.context_id][1] == s.scene
            )
            context = timing.trace_shot(s.focus.context_id)[0]
            assert context.speaker == (
                s.focus.label if s.focus.role == "listener" else s.focus.partner
            )
            assert context.voice == "say"
        if s.audio == "画外续声":
            assert s.focus.role in ("listener", "prop", "detail") and s.speaker
        if s.audio == "同期":
            assert s.speaker == s.focus.label
    assert (
        max(Counter(s.segment_id for s in plan.shots if s.movement != "固定").values(), default=0)
        <= 2
    )
    assert not any(
        a.scene == b.scene and a.movement != "固定" and b.movement != "固定"
        for a, b in pairwise(plan.shots)
    )
    assert [t for s in plan.shots for t in plan.trace_shot(s.shot_id)] == [
        t for slot in slots for t in timing.trace_shot(slot.shot_id)
    ]
    assert CameraPlan.model_validate_json(plan.model_dump_json()) == plan


def test_rain_decisions_are_based_on_exact_slices(rain_script: str) -> None:
    time = build_timing_plan(
        rain_script,
        options=TimingOptions(
            segment_ms=8000, target_ms=50000, targets=(EpisodeTarget(episode=2, target_ms=22000),)
        ),
    )
    old = generate(rain_script).model_dump_json()
    snapshot = time.model_dump_json()
    plan = build_camera_plan(time, strict=True)
    _validate(plan)
    assert plan.total_ms == 72000 and plan.source_sha256 == time.source_sha256
    assert time.model_dump_json() == snapshot and generate(rain_script).model_dump_json() == old
    shots = {t: s for s in plan.shots for t in s.timing_ids}
    assert [k for k, v in shots.items() if v.establishing and v.timing_ids[0] == k] == [1, 12, 25]
    assert shots[2].angle == "仰拍" and shots[2].speaker == "周美云"
    assert shots[5].purpose == "画外音" and shots[5].focus.role == "environment"
    assert (
        shots[7].focus.label == "协议"
        and shots[7].audio == "画外续声"
        and shots[7].speaker == "林晚"
    )
    assert (
        shots[8].focus.label == "林晚" and shots[8].audio == "同期" and shots[8].movement == "缓推"
    )
    assert not any(c.field == "emotion" for c in shots[8].cues)
    assert shots[9].focus.label == "周美云" and shots[9].purpose == "反应"
    assert shots[13].focus.label == "手机" and shots[13].purpose == "道具"
    assert shots[18].purpose != "道具" and shots[20].focus.label == "DNA报告"
    assert shots[24].angle == "背面"
    assert (shots[26].purpose, shots[26].speaker) == ("反应", "周美云")
    assert not any(c.field == "emotion" for c in shots[27].cues)
    assert shots[33].focus.partner == "林晚" and shots[33].focus.context_id is None
    assert shots[33].focus.label == "周衍"
    assert plan == build_camera_plan(time, options=CameraOptions())
    assert plan.trace_shot(shots[7].shot_id)[0].span == (0, 21)
    for bad in (0, True, len(plan.shots) + 1):
        with pytest.raises(ValueError):
            plan.trace_shot(bad)


def test_conversation_and_visibility_fallbacks(fixtures_dir: Path) -> None:
    text = read_script(fixtures_dir / "camera.md")
    p = build_camera_plan(
        text,
        timing_options=TimingOptions(pace_mode="standard"),
        options=CameraOptions(density="dense"),
    )
    _validate(p)
    by_id = {s.shot_id: s for s in p.shots}
    assert by_id[1].purpose == "建立" and by_id[1].focus.role == "environment"
    assert by_id[3].purpose == "双人关系"
    assert by_id[4].purpose == "反打" and by_id[4].angle == "过肩"
    assert (
        by_id[5].purpose == "听者" and by_id[5].speaker == "林晓" and by_id[5].focus.label == "程舟"
    )
    assert by_id[5].audio == "画外续声" and by_id[5].focus.context_id == 3
    assert by_id[7].purpose == "反应"
    assert by_id[8].focus.label == by_id[9].focus.label == "钥匙"
    assert by_id[9].angle == "主观"
    assert by_id[10].movement == "缓推" and by_id[12].movement == "跟拍"
    assert by_id[13].audio == "画外音"
    assert by_id[15].audio == "远端" and by_id[15].focus.role == "environment"
    assert by_id[16].focus.partner is None and by_id[17].purpose == "留白"
    assert "沿视线看物件" in camera_markdown(p)


@pytest.mark.parametrize(
    "reset",
    [
        "（甲转身离开。）",
        "甲内心OS：我不能回去。",
        "甲（电话里）：你听得清吗？",
        "甲（门外）：等一下。",
        "甲（背对镜头）：你先走。",
        "甲（自言自语）：你先走。",
        "外 码头 夜",
    ],
)
def test_no_reverse_or_listener_after_break(reset: str) -> None:
    text = f"内 大厅 日\n甲：这件事你还记得吗？\n{reset}\n乙：那时候我并不知道。"
    last = build_camera_plan(text).shots[-1]
    assert last.focus.label == "乙" and not last.focus.partner and last.angle != "过肩"


def test_channel_switch_within_one_slot_does_not_make_a_remote_person_visible() -> None:
    p = build_camera_plan("内 大厅 日\n甲（电话里）：好。\n甲：再见。\n乙：你说了什么？")
    assert p.shots[0].audio == "混合声源" and p.shots[0].focus.role == "environment"
    assert p.shots[1].focus.partner is None and p.warnings
    assert [part.emotion for part in p.trace_shot(1)] == ["电话里", None]
    _validate(p)


def test_do_not_follow_a_departing_person_during_someone_elses_reaction() -> None:
    p = build_camera_plan(
        "甲：你好。\n（甲离开。乙愣住。）\n乙：再见。",
        timing_options=TimingOptions(pace_mode="standard"),
    )
    reaction = p.shots[1]
    assert (
        reaction.purpose == "反应" and reaction.focus.label == "乙" and reaction.movement == "固定"
    )
    assert not p.shots[2].focus.partner
    anonymous = build_camera_plan("甲：你好。\n（她愣住。）")
    assert anonymous.shots[1].focus.role == "action"
    assert build_camera_plan("甲：你好。\n甲：昨天他哭了。").shots[-1].purpose != "反应"


def test_do_not_infer_an_unseen_listener_from_departure_or_gaze_at_an_object() -> None:
    p = build_camera_plan("甲：我在等你。\n乙（看见甲离开）：再见。")
    assert p.shots[-1].focus.partner is None
    p = build_camera_plan("甲：我在等你。\n乙（看向甲的照片）：再见。")
    assert p.shots[-1].focus.label == "照片" and p.shots[-1].focus.partner is None
    p = build_camera_plan("甲：我在等你。\n乙（抬头望向门外）：再见。")
    assert p.shots[-1].audio == "同期"


def test_gaze_must_name_the_actual_person_not_a_seat_or_a_memory() -> None:
    p = build_camera_plan("甲：早。\n乙：早点回来。\n甲（看向丙的座位）：我们走吧。\n丙：再见。")
    assert p.shots[2].focus.partner is None
    p = build_camera_plan("甲：早。\n乙（看向甲、丙）：等一等。\n丙：好。")
    assert p.shots[1].focus.partner is None
    p = build_camera_plan("甲：在等谁？\n乙：我不知道。\n丙（看向甲）：等我吗？")
    assert p.shots[-1].focus.partner == "甲" and not p.shots[-1].focus.context_id


def test_multi_actor_motion_is_local_to_the_named_mover() -> None:
    p = build_camera_plan(
        "甲：你好。\n（甲低头，乙走向出口。）\n乙：我知道了。",
        timing_options=TimingOptions(pace_mode="standard"),
    )
    s = p.shots[1]
    assert s.focus.label == "乙" and s.movement == "跟拍" and s.angle != "俯拍"
    p = build_camera_plan("甲：早。\n（他拒绝拿起手机。）\n乙：好。")
    assert not any(s.purpose == "道具" for s in p.shots)


def test_third_person_resets_a_two_person_exchange() -> None:
    p = build_camera_plan("甲：你在等谁？\n乙：我在等一位朋友。\n丙：他已经走了。")
    assert p.shots[1].focus.partner == "甲"
    assert p.shots[-1].focus.partner is None


def test_voice_only_before_person_is_seen_and_long_monologue_do_not_invent_an_extra() -> None:
    p = build_camera_plan(
        "内 大厅 日\n人物：甲、乙\n甲内心OS：他应该到了。\n乙："
        + "那个下午，我们在海边一直等到天黑。" * 20
    )
    assert p.shots[0].audio == "画外音" and p.shots[0].establishing
    assert all(s.focus.label == "乙" and s.focus.partner is None for s in p.shots[1:])
    assert all((a.angle, a.size) != (b.angle, b.size) for a, b in pairwise(p.shots[1:]))
    _validate(p)


@pytest.mark.parametrize(
    ("src", "purpose"),
    [("甲（脸色骤变）：谁？", "反应"), ("（他摔碎手机。）", "道具"), ("（两人沉默。）", "留白")],
)
def test_only_slot_never_loses_the_only_visible_event(src: str, purpose: str) -> None:
    p = build_camera_plan(src)
    assert len(p.shots) == 1 and p.shots[0].establishing and p.shots[0].purpose == purpose
    if purpose != "留白":
        assert p.shots[0].size in ("近景", "特写", "大特写")
    _validate(p)


def test_anonymous_subtitles_are_not_a_performance_cast(tmp_path: Path) -> None:
    src = tmp_path / "voice.srt"
    src.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nI found the key.\n\n2\n00:00:01,100 --> 00:00:02,400\nWhere is it?\n",
        encoding="utf-8",
    )
    d = read_document(src)
    p = build_camera_plan(d.text, source_map=d.mapping)
    assert all(s.audio == "未署名" and s.focus.role == "anonymous" for s in p.shots)
    assert p.trace_shot(2)[0].origin.start_ms == 1100 and "未署名" in camera_markdown(p)
    _validate(p)


def test_density_uses_whole_slots_never_splits_or_overwrites() -> None:
    src = "内 客厅 日\n甲：" + "我们在站台上等了很久。" * 8 + "\n乙：后来呢？"
    t = build_timing_plan(src, options=TimingOptions(segment_ms=30000, max_dialogue_chars=24))
    dense = build_camera_plan(t, options=CameraOptions(density="dense"))
    sparse = build_camera_plan(t, options=CameraOptions(density="sparse"))
    normal = build_camera_plan(t)
    assert len(sparse.shots) < len(dense.shots) == len(t.shots)
    assert len(sparse.shots) <= len(normal.shots) <= len(dense.shots)
    assert any(len(s.timing_ids) > 1 for s in sparse.shots)
    for p in (normal, sparse, dense):
        _validate(p)
    changes = compare_camera_plans(dense, sparse)
    assert any("切点" in c.fields for c in changes)
    assert "切点" in camera_diff_markdown(dense, sparse)
    assert compare_camera_plans(dense, dense) == () and "0 个 T 镜" in camera_diff_markdown(
        dense, dense
    )
    with pytest.raises(ValueError):
        compare_camera_plans(normal, build_camera_plan(src))


def test_variant_rotates_valid_choices_without_changing_evidence(rain_script: str) -> None:
    a = build_camera_plan(rain_script, options=CameraOptions(seed="lake", variant=1))
    b = build_camera_plan(a.timing, options=CameraOptions(seed="lake", variant=2))
    c = build_camera_plan(a.timing, options=CameraOptions(seed="lake", variant=3))
    assert (
        a.model_dump_json() == build_camera_plan(rain_script, options=a.options).model_dump_json()
    )
    assert a.shots != b.shots != c.shots and c.shots != a.shots
    assert a.timing == b.timing and a.timing_digest == b.timing_digest
    assert all(set(item.fields) <= {"景别", "机位", "运镜"} for item in compare_camera_plans(a, b))
    assert [(s.focus, s.cues, s.speaker, s.audio) for s in a.shots] == [
        (s.focus, s.cues, s.speaker, s.audio) for s in b.shots
    ]
    _validate(b)


def test_entry_points_dont_replace_upstream_parameters(rain_script: str) -> None:
    engine = EngineOptions(aspect="16:9", seed="test-3c")
    a = build_camera_plan(rain_script, engine_options=engine)
    assert (
        a
        == build_camera_plan(parse_script(rain_script), engine_options=engine)
        == build_camera_plan(analyze_beats(rain_script, options=engine))
    )
    with pytest.raises(ValueError):
        build_camera_plan(a.timing, engine_options=engine)
    with pytest.raises(ValueError):
        build_camera_plan(a.timing, timing_options=TimingOptions())
    bad = build_timing_plan(rain_script, options=TimingOptions(target_ms=1000))
    assert not build_camera_plan(bad).timing.feasible and "预算不足" in camera_markdown(
        build_camera_plan(bad)
    )
    with pytest.raises(ValueError):
        build_camera_plan(bad, strict=True)
    with pytest.raises(ValueError):
        build_camera_plan("")


def test_long_two_shot_and_motion_budget_require_positive_evidence() -> None:
    options = TimingOptions(pace_mode="standard", segment_ms=30000)
    text = "甲：你来得很早。\n乙：谢谢你等了这么多年我也一直在这里等你回来。\n甲：我们走。"
    p = build_camera_plan(text, timing_options=options)
    assert p.shots[1].movement == "小弧环绕" and p.shots[1].purpose == "双人关系"
    assert any("轴线" in msg for msg in p.warnings)
    assert p.shots[-1].movement == "固定"
    _validate(p)
    # No visual event just because a character mentions one while speaking.
    other = build_camera_plan(
        "甲：你来得很早。\n乙：昨天她追着我跑了很久，还摔碎了一部手机。\n甲：然后呢？",
        timing_options=options,
    )
    assert not any(s.movement == "跟拍" or s.focus.role == "prop" for s in other.shots)


def test_no_context_can_use_future_source_or_cross_scenes() -> None:
    src = "内 大厅 日\n甲：你来得很早啊。\n乙：我在这里等了你很久。\n外 站台 夜\n乙：今天还会来吗？\n甲：我明天再来接你。"
    p = build_camera_plan(src)
    assert p.shots[-1].focus.context_id == 3
    for bad in [1, 2, 4, 99]:
        data = p.model_dump(mode="json")
        data["shots"][-1]["focus"]["context_id"] = bad
        with pytest.raises(ValidationError):
            CameraPlan.model_validate(data)


def test_no_repeat_of_stage_direction_or_beat_on_later_slice() -> None:
    text = "内 办公室 夜\n甲：你等一下。\n乙（拿起手机）：其实，" + "天气就要变了。" * 16
    p = build_camera_plan(text, timing_options=TimingOptions(max_dialogue_chars=24))
    relevant = [s for s in p.shots if s.speaker == "乙"]
    assert len(relevant) > 2 and relevant[0].focus.role == "prop"
    assert all(
        s.focus.role != "prop"
        and not any(c.field == "emotion" or c.kind == "reveal" for c in s.cues)
        for s in relevant[1:]
    )
    data = p.model_dump(mode="json")
    evidence = next(c for c in data["shots"][1]["cues"] if c["field"] == "emotion")
    data["shots"][2]["cues"].append(evidence)
    with pytest.raises(ValidationError, match="首片"):
        CameraPlan.model_validate(data)


def test_density_diff_follows_slots_not_camera_numbers(rain_script: str) -> None:
    p = build_camera_plan(
        rain_script,
        timing_options=TimingOptions(
            segment_ms=8000, target_ms=50000, targets=(EpisodeTarget(episode=2, target_ms=22000),)
        ),
    )
    q = build_camera_plan(p.timing, options=CameraOptions(density="sparse"))
    assert (len(p.shots), len(q.shots), q.total_ms) == (34, 31, 72000)
    assert [(s.shot_id, s.timing_ids) for s in q.shots if len(s.timing_ids) > 1] == [
        (15, (15, 16)),
        (17, (18, 19)),
        (28, (30, 31)),
    ]
    diff = compare_camera_plans(p, q)
    assert [c.timing_id for c in diff] == [15, 16, 18, 19, 30, 31]
    assert {"主体", "声音", "目的", "切点", "机位", "运镜", "景别"} == {
        f for change in diff for f in change.fields
    }
    assert [x.text for x in q.trace_shot(15)] == [x.text for c in (15, 16) for x in p.trace_shot(c)]
    assert q.trace_shot(31)[0].shot_id == 34


def test_alternating_faces_do_not_create_unsupported_targets() -> None:
    t = build_timing_plan("甲：我在这里等。\n乙：那天我根本没有等到你。\n甲：你先回去吧。")
    original = build_camera_plan(t)
    raw = original.model_dump(mode="json")
    raw["shots"][1]["focus"]["partner"] = "丙"
    with pytest.raises(ValidationError, match="真实发言"):
        CameraPlan.model_validate(raw)
    raw["shots"][1]["focus"]["context_id"] = None
    with pytest.raises(ValidationError, match="括注"):
        CameraPlan.model_validate(raw)


def test_directed_timing_does_not_grant_a_move_to_every_cut() -> None:
    text = "内 会议室 日\n甲：原来是你把我们大家约到这里来的。\n乙：其实他早就已经到了。\n甲：我决定留在这里等他回来。\n乙：原来这些都是你的主意。\n甲：为了明天我必须给他一个答复。\n乙：我答应你。"
    p = build_camera_plan(
        text, timing_options=TimingOptions(segment_ms=45000, pace_mode="standard")
    )
    assert len(p.timing.segments) == 1 and sum(s.movement != "固定" for s in p.shots) == 2
    assert any("本段已安排两次运镜" in s.reasons[-1] for s in p.shots)
    raw = p.model_dump(mode="json")
    raw["shots"][1]["movement"] = "横移"
    with pytest.raises(ValidationError, match="连续运镜"):
        CameraPlan.model_validate(raw)


def test_script_is_not_markdown_or_html() -> None:
    text = "甲：<img src=x> [a](file:script) `a` | *hi*\n△" + "风" * 200
    md = camera_markdown(build_camera_plan(text))
    assert "<img" not in md and "[a](" not in md and r"\|" in md and "&lt;img" in md and "…" in md
    assert "风" * 200 not in md


@pytest.mark.parametrize(
    "data",
    [
        {"variant": 0},
        {"variant": True},
        {"variant": 1.1},
        {"variant": "1"},
        {"variant": 1001},
        {"seed": " "},
        {"seed": "x" * 129},
        {"density": "unknown"},
        {"duration": 1},
    ],
)
def test_invalid_camera_parameters(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        CameraOptions.model_validate(data)


@pytest.mark.parametrize(
    "tamper",
    [
        "version",
        "rules",
        "digest",
        "unknown",
        "missing",
        "duplicate",
        "shuffle",
        "clock",
        "duration",
        "slot",
        "cross_segment",
        "cross_scene",
        "episode",
        "source",
        "purpose",
        "movement",
        "angle",
        "size",
        "reason",
        "subject",
        "mouth",
        "fake_partner",
        "fake_camera",
        "cue",
        "cue_source",
        "cue_range",
        "slot_order",
        "speaker",
        "establishing",
        "empty",
        "seed",
        "actor",
        "timecode",
    ],
)
def test_invalid_camera_file_is_rejected(rain_script: str, tamper: str) -> None:
    p = build_camera_plan(
        rain_script,
        options=CameraOptions(density="dense"),
        timing_options=TimingOptions(segment_ms=8000),
    )
    data = p.model_dump(mode="json")
    shots = data["shots"]
    s = shots[0]
    speaker = shots[1]
    cue = next(c for sh in shots for c in sh["cues"] if c["field"] == "text")
    match tamper:
        case "version":
            data["schema_version"] = "2.0"
        case "rules":
            data["rules_version"] = "2.0"
        case "digest":
            data["timing_digest"] = "0" * 64
        case "unknown":
            s["card_ids"] = ["prop.p1.1.v1"]
        case "missing":
            shots.pop()
        case "duplicate":
            shots.insert(1, s)
        case "shuffle":
            shots.reverse()
        case "clock":
            s["start_ms"] = 1
        case "duration":
            s["end_ms"] += 1
        case "slot":
            s["timing_ids"] = [5000]
        case "cross_segment":
            s["segment_id"] += 1
        case "cross_scene":
            s["scene"] += 1
        case "episode":
            s["episode"] += 1
        case "source":
            s["source_lines"] = [4]
        case "purpose":
            s["purpose"] = "反应"
        case "movement":
            s["movement"] = "缓推"
        case "angle":
            s["angle"] = "主观"
        case "size":
            s["size"] = "大特写"
        case "reason":
            s["reasons"][0] = "改写判断。"
        case "subject":
            s["focus"]["label"] = "其他人"
        case "mouth":
            speaker["audio"] = "无对白"
        case "fake_partner":
            speaker["focus"]["partner"] = "未来角色"
        case "fake_camera":
            s["angle"] = "过肩"
        case "cue":
            cue["excerpt"] = "伪造"
        case "cue_source":
            cue["line_id"] = 9999
        case "cue_range":
            cue["span"] = [0, 999]
        case "slot_order":
            s["timing_ids"] = [1, 3]
        case "speaker":
            speaker["speaker"] = "另一个人"
        case "establishing":
            s["establishing"] = False
        case "empty":
            s["timing_ids"] = []
        case "seed":
            data["options"]["variant"] = 2
        case "actor":
            s["focus"] = {"role": "prop", "label": "假道具"}
        case "timecode":
            data["timing"]["total_ms"] += 1
    with pytest.raises(ValidationError):
        CameraPlan.model_validate(data)


@settings(max_examples=30, deadline=None)
@given(
    st.lists(
        st.sampled_from(
            [
                "甲：你来了。",
                "乙：外面下雨了。",
                "丙（愣住）：你确定？",
                "甲内心OS：原来是他。",
                "（她拿起手机。）",
                "（甲离开。）",
                "甲（电话里）：明天见。",
                "（没有找到手机。）",
                "（两人沉默。）",
                "甲：" + "天黑以前，我们都要回家。" * 4,
            ]
        ),
        min_size=1,
        max_size=20,
    ),
    st.sampled_from(["auto", "dense", "sparse"]),
    st.integers(1, 1000),
)
def test_mixed_dialogue_and_actions_always_trace_back(
    rows: list[str], density: str, variant: int
) -> None:
    text = "内 大厅 夜\n" + "\n".join(rows)
    opts = CameraOptions(density=density, variant=variant)
    p = build_camera_plan(text, options=opts, timing_options=TimingOptions(segment_ms=5500))
    _validate(p)
    assert p == build_camera_plan(p.timing, options=opts)
