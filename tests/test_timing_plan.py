"""3B budgets, strict contracts, and character-level conservation across every new slot."""

from collections import defaultdict
from itertools import pairwise
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from jiang_theatre import (
    EngineOptions,
    EpisodeTarget,
    ReviewSheet,
    TimingOptions,
    TimingPlan,
    analyze_beats,
    analyze_pipeline,
    build_asset_pack,
    build_timing_plan,
    generate,
    parse_script,
    timing_markdown,
)
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object, read_script
from jiang_theatre.timing import Estimate, TimedPiece
from jiang_theatre.timing.meter import protected_spans
from jiang_theatre.timing.schedule import fit_lengths, segment_slices


def _assert_lossless(plan: TimingPlan) -> None:
    parts: dict[int, list[TimedPiece]] = defaultdict(list)
    for p in plan.iter_pieces():
        parts[p.line_id].append(p)
    expected = [
        i
        for ep in plan.beats.episodes
        for scene in ep.scene_numbers
        for i in plan.beats.scenes[scene - 1].line_ids
    ]
    assert list(parts) == expected
    for unit in plan.beats.units:
        for row in unit.lines:
            pieces = parts[row.line_id]
            assert "".join(p.text for p in pieces) == row.text
            pos = 0
            for i, p in enumerate(pieces, 1):
                assert (p.part, p.unit_id, p.source_line, p.span) == (
                    i,
                    unit.unit_id,
                    row.source_line,
                    (pos, pos + len(p.text)),
                )
                assert p.text == row.text[slice(*p.span)]
                if row.kind == "dialogue":
                    assert len(p.text) <= plan.options.max_dialogue_chars
                    speech = p.duration_ms - p.estimate.pause_ms - p.estimate.reaction_ms
                    assert speech * 76 * 32 >= 10000 * (
                        32 * (p.estimate.cjk + p.estimate.digits) + 76 * p.estimate.words
                    )
                pos = p.span[1]
            assert pieces[-1].cut == "line_end"
    assert plan.total_ms == sum(p.duration_ms for p in plan.iter_pieces())
    assert plan.total_ms == sum(e.duration_ms for e in plan.episodes)
    assert [s.segment_id for s in plan.segments] == list(range(1, len(plan.segments) + 1))
    assert [s.shot_id for s in plan.shots] == list(range(1, len(plan.shots) + 1))
    assert all(0 < s.duration_ms <= plan.options.segment_ms for s in plan.segments)
    assert all(a.end_ms == b.start_ms for a, b in pairwise(plan.shots))
    assert plan.shots[0].start_ms == 0 and plan.shots[-1].end_ms == plan.total_ms
    assert all(
        p.estimate.minimum_ms <= p.duration_ms <= p.estimate.natural_ms for p in plan.iter_pieces()
    )
    assert TimingPlan.model_validate_json(plan.model_dump_json()) == plan


def test_3a_join_keeps_input_and_old_camera_ids_separate(rain_script: str) -> None:
    analysis = analyze_pipeline(rain_script)
    before = analysis.plan.model_dump_json(), analysis.result.model_dump_json()
    options = TimingOptions(
        segment_ms=8000, target_ms=50000, targets=(EpisodeTarget(episode=2, target_ms=15000),)
    )
    plan = build_timing_plan(analysis.plan, options=options)
    first, second = plan.episodes
    assert plan.source_sha256 == analysis.plan.source_sha256
    assert first.duration_ms == 50000 and first.minimum_ms < first.duration_ms < first.natural_ms
    assert (
        not second.feasible
        and second.minimum_ms == second.duration_ms == second.shortfall_ms + 15000
    )
    assert not plan.feasible and first.feasible and first.shortfall_ms == 0
    assert second.start_ms == first.end_ms
    assert all(
        p.duration_ms == p.estimate.minimum_ms
        for s in second.segments
        for shot in s.shots
        for p in shot.pieces
    )
    assert len(analysis.plan.shots) == 26 and plan.beats.shots == analysis.plan.shots
    assert (analysis.plan.model_dump_json(), analysis.result.model_dump_json()) == before
    assert analysis.result.result == generate(rain_script)
    plan.verify_source(rain_script)
    plan.verify_beats(analysis.plan)
    _assert_lossless(plan)
    sliced = [t for shot in plan.shots for t in plan.trace_shot(shot.shot_id) if t.source_line == 8]
    assert [(t.unit_id, t.span, t.speaker) for t in sliced] == [
        ("u6", (0, 21), "林晚"),
        ("u6", (21, 39), "林晚"),
    ]
    assert sliced[0].end_ms == sliced[1].start_ms and sliced[0].shot_id != sliced[1].shot_id
    assert any("预算不足" in w for w in plan.warnings)
    with pytest.raises(ValueError, match="第2集"):
        build_timing_plan(analysis.plan, options=options, strict=True)
    with pytest.raises(ValueError, match="找不到"):
        plan.trace_shot(10000)
    with pytest.raises(ValueError):
        plan.verify_source(rain_script + "\n甲：是吗？")
    with pytest.raises(ValueError):
        plan.verify_beats(analyze_beats(rain_script))
    with pytest.raises(ValueError):
        build_timing_plan(analysis.plan, engine_options=EngineOptions(seed="other"))


def test_inherit_settings_without_mutating_existing_contract() -> None:
    text = "内 门厅 日\n甲：" + "天亮了，你该走了。" * 12
    options = EngineOptions(
        aspect="16:9",
        segment_seconds=17.0009,
        episode_target_seconds=45.8879,
        max_dialogue_chars=29,
    )
    b = analyze_beats(text, options=options)
    p = build_timing_plan(b)
    assert (
        p
        == build_timing_plan(text, engine_options=options)
        == build_timing_plan(parse_script(text), engine_options=options)
    )
    assert p.options == TimingOptions(
        pace_mode="horizontal", segment_ms=17000, target_ms=45887, max_dialogue_chars=29
    )
    assert p.beats.options == options
    assert (
        p.episodes[0].natural_ms
        > build_timing_plan(b, options=TimingOptions(pace_mode="vertical")).episodes[0].natural_ms
    )
    _assert_lossless(p)


def test_targets_on_each_side_of_exact_floor_do_not_round_down() -> None:
    src = "内 客厅 日\n" + "甲：" + "明天会更好！" * 19 + "\n（他沉默。）\n乙：走。"
    base = build_timing_plan(src)
    floor = base.episodes[0].minimum_ms
    durations = []
    for target in [
        floor - 1,
        floor,
        floor + 1,
        base.total_ms - 1,
        base.total_ms,
        base.total_ms + 1,
    ]:
        timed = build_timing_plan(src, options=TimingOptions(target_ms=target))
        episode = timed.episodes[0]
        assert episode.shortfall_ms == max(0, floor - target)
        assert timed.feasible == (target >= floor)
        assert timed.total_ms == max(floor, min(target, base.total_ms))
        assert [(p.text, p.span, p.estimate) for p in timed.iter_pieces()] == [
            (p.text, p.span, p.estimate) for p in base.iter_pieces()
        ]
        assert next(p.duration_ms for p in timed.iter_pieces() if p.source_line == 3) == 1000
        durations.append(timed.total_ms)
    assert durations == sorted(durations)


def test_unpunctuated_line_is_balanced_instead_of_orphaning_the_last_syllable() -> None:
    p = build_timing_plan("甲：" + "雨" * 23 + "。", options=TimingOptions(segment_ms=4000))
    assert [len(x.text) for x in p.iter_pieces()] == [12, 12]
    assert all(1500 < s.duration_ms < 4000 for s in p.segments)
    action = build_timing_plan("△" + "走" * 271)
    assert [len(x.text) for x in action.iter_pieces()] == [136, 135]
    _assert_lossless(action)


def test_minimum_segment_count_then_avoid_fragmenting_complete_units() -> None:
    text = "甲：一。\n甲：二。\n乙：一。\n乙：二。\n乙：三。\n丙：一。\n丙：二。\n丙：三。"
    p = build_timing_plan(text, options=TimingOptions(segment_ms=4000))
    groups = [[pc.unit_id for sh in seg.shots for pc in sh.pieces] for seg in p.segments]
    assert len(groups) == 2 and groups == [["u1", "u1", "u2", "u2", "u2"], ["u3", "u3", "u3"]]
    _assert_lossless(p)


def test_absolutely_shortest_budget_is_accepted_and_one_ms_less_is_not(rain_script: str) -> None:
    beats = analyze_beats(rain_script)
    for target in [19696, 19697]:
        options = TimingOptions(
            segment_ms=8000, target_ms=50000, targets=(EpisodeTarget(episode=2, target_ms=target),)
        )
        p = build_timing_plan(beats, options=options)
        assert p.episodes[1].shortfall_ms == 19697 - target
        assert p.feasible == (target == 19697)
        if target == 19696:
            assert "至少调至 **19.697 秒**" in timing_markdown(p)
            with pytest.raises(ValueError, match="目标差 1 ms"):
                build_timing_plan(beats, options=options, strict=True)
        else:
            assert build_timing_plan(beats, options=options, strict=True) == p


def test_saved_file_cannot_drop_trailing_episode_even_if_totals_reconciled(
    rain_script: str,
) -> None:
    data = build_timing_plan(rain_script).model_dump(mode="json")
    data["episodes"].pop()
    data["total_ms"] = data["episodes"][0]["duration_ms"]
    with pytest.raises(ValidationError, match="末尾"):
        TimingPlan.model_validate(data)


def test_equal_residues_are_awarded_in_source_order_and_fixed_silence_is_not_scaled() -> None:
    base = next(build_timing_plan("甲：你好。").iter_pieces()).estimate
    sample = base.model_copy(update={"natural_ms": 1200, "minimum_ms": 900})
    fixed = base.model_copy(update={"natural_ms": 1000, "minimum_ms": 1000, "pause_ms": 1000})
    assert fit_lengths([sample, fixed, sample, sample], 3702) == [901, 1000, 901, 900]
    assert fit_lengths([fixed], 999) == [1000] and fit_lengths([], 99) == []


@pytest.mark.parametrize("cap", [4000, 5000, 8000, 15000, 30000, 45000])
def test_long_dialogue_and_actions_never_overflow_and_have_one_owner(cap: int) -> None:
    text = (
        "内 走廊 夜\n甲："
        + "啊" * 5000
        + "\n△"
        + "走" * 1800
        + "\n（"
        + "追逐，起身，停顿，离开。" * 15
        + "）"
    )
    p = build_timing_plan(
        text, options=TimingOptions(segment_ms=cap, max_dialogue_chars=120, target_ms=30000)
    )
    assert not p.feasible and p.total_ms >= 5000 * 1000 / 7.6
    assert len(p.beats.source_body_lines) == 3
    assert (
        len([s for s in p.segments if any(pc.line_id == 2 for sh in s.shots for pc in sh.pieces)])
        >= 2
    )
    assert all(s.scene == 1 for s in p.segments)
    _assert_lossless(p)


@pytest.mark.parametrize(
    "speech",
    [
        "a" * 24 + ".  GO",
        "🚉……再见。  Hello!\t世界。" * 14,
        "👩‍💻" * 40,
        "x" * 420,
        "1234567890" * 30,
        "你问我？！" * 30,
        "明天  明天！  重复同一句。" * 40,
        "A." * 65,
        "a" + " " * 80 + "b",
        "去\u0301吧" * 40,
    ],
)
def test_no_character_trim_or_shift(speech: str) -> None:
    p = build_timing_plan(
        "甲：" + speech, options=TimingOptions(max_dialogue_chars=24, segment_ms=4000)
    )
    _assert_lossless(p)
    pieces = list(p.iter_pieces())
    assert "".join(piece.text for piece in pieces) == speech
    if speech == "x" * 420:
        assert all(piece.cut == "forced" for piece in pieces[:-1]) and any(
            "强制切分" in w for w in p.warnings
        )
    if "👩" in speech:
        assert all(piece.span[1] % 3 == 0 for piece in pieces)


def test_clock_abbreviation_and_currency_are_not_sentence_cuts() -> None:
    speech = ("At 12:35:59, Dr. Lee paid 1,024.50 dollars.  I can’t believe it! " * 10).rstrip()
    p = build_timing_plan(
        "ANN: " + speech, options=TimingOptions(segment_ms=5000, max_dialogue_chars=24)
    )
    _assert_lossless(p)
    fragments = list(p.iter_pieces())
    assert all(
        not any(a < pc.span[1] < b for a, b in protected_spans(speech, kind="dialogue"))
        for pc in fragments
    )
    assert not any(pc.cut == "sentence" and pc.text.rstrip().endswith("Dr.") for pc in fragments)
    assert sum(pc.estimate.digits for pc in fragments) == 120
    assert next(build_timing_plan("甲：20:30").iter_pieces()).estimate.pause_ms == 250


def test_mixed_sample_protects_emotion_silence_and_vo(fixtures_dir: Path) -> None:
    src = read_script(fixtures_dir / "timing.md")
    p = build_timing_plan(
        src,
        options=TimingOptions(
            segment_ms=4000, pace_mode="standard", max_dialogue_chars=24, target_ms=1000
        ),
    )
    _assert_lossless(p)
    group = defaultdict(list)
    for piece in p.iter_pieces():
        group[piece.source_line].append(piece)
    assert group[4][0].estimate.actions == 3
    assert {x.estimate.delivery for x in group[5]} == {"quiet"}
    assert len(group[6]) >= 2 and [x.estimate.reaction_ms for x in group[6]] == [590] + [0] * (
        len(group[6]) - 1
    )
    assert group[7][0].estimate.delivery == "silence" and group[7][0].duration_ms == 1000
    assert {x.estimate.delivery for x in group[12]} == {"angry"}
    assert {x.estimate.delivery for x in group[13]} == {"choked"}
    assert "画外音" in timing_markdown(p) and "哽咽" in timing_markdown(p)
    assert (
        next(x for sh in p.shots for x in p.trace_shot(sh.shot_id) if x.source_line == 8).voice
        == "vo"
    )
    spoken = build_timing_plan("甲：昨天我愣住了。")
    assert next(spoken.iter_pieces()).estimate.reaction_ms == 0


def test_source_order_repeated_episode_numbers_empty_episodes_and_scene_boundaries() -> None:
    p = build_timing_plan(
        "第1集\n内 门厅 日\n甲：早。\n第2集\n内 门厅 日\n乙：走。\n第1集\n外 走廊 日\n甲：再见。"
    )
    assert [s.scene for s in p.segments] == [1, 3, 2]
    assert [x.line_id for x in p.iter_pieces()] == [1, 3, 2]
    _assert_lossless(p)
    p = build_timing_plan("第1集 空站\n内 大厅 日\n第2集 到站\n外 站台 夜\n甲：我来了。")
    assert p.episodes[0].segments == () and p.episodes[0].duration_ms == p.episodes[1].start_ms == 0
    assert "无正文" in timing_markdown(p) and len(p.shots) == 1
    assert p.total_ms < 4000
    with pytest.raises(ValueError):
        build_timing_plan("第1集\n内 门厅 日")


def test_trace_multi_piece_slot_is_contiguous() -> None:
    p = build_timing_plan("甲：好。\n甲：走。\n甲：来。")
    traces = p.trace_shot(1)
    assert len(traces) >= 2
    assert traces[0].start_ms == 0 and traces[-1].end_ms == p.shots[0].end_ms
    assert all(a.end_ms == b.start_ms for a, b in pairwise(traces))
    assert [t.origin.start for t in traces] == [t.source_line for t in traces]


@pytest.mark.parametrize("ext", ["srt", "pdf", "docx", "fdx", "fountain", "csv"])
def test_origin_trace_across_formats(fixtures_dir: Path, ext: str) -> None:
    doc = read_document(fixtures_dir / f"imports/station.{ext}")
    p = build_timing_plan(doc.text, source_map=doc.mapping)
    p.verify_source(doc.text, source_map=doc.mapping)
    trace = p.trace_shot(1)[0]
    assert trace.origin == doc.source_map.locate(trace.source_line)
    assert trace.text == "Keep the key." and trace.speaker == "ALICE"
    if ext == "srt":
        assert trace.origin.start_ms == 1200 and trace.start_ms == 0
        assert (trace.origin.start, trace.origin.end) == (7, 8)
    with pytest.raises(ValueError):
        p.verify_source(doc.text)
    _assert_lossless(p)


def test_plan_preserves_old_asset_evidence_without_reassigning_to_new_shots(
    fixtures_dir: Path,
) -> None:
    src = read_script(fixtures_dir / "continuity.md")
    pack = build_asset_pack(
        src,
        review=ReviewSheet.model_validate(
            read_json_object(fixtures_dir / "continuity.review.json")
        ),
        strict=True,
    )
    analysis = analyze_pipeline(src, pack=pack)
    p = build_timing_plan(analysis.plan)
    assert p.beats.pack_digest == pack.fingerprint()
    assert "prop.p5.1.v2" in p.beats.shots[-1].card_ids
    assert not any("card_ids" in s.model_dump() for s in p.shots)
    p.verify_source(src)
    with pytest.raises(ValueError):
        p.verify_beats(analyze_pipeline(src).plan)


@pytest.mark.parametrize(
    "bad",
    [
        {"target_ms": True},
        {"target_ms": 0},
        {"target_ms": 3600001},
        {"segment_ms": "5000"},
        {"segment_ms": 3999},
        {"segment_ms": 45001},
        {"segment_ms": float("inf")},
        {"pace_mode": "auto"},
        {"max_dialogue_chars": 23},
        {"unknown": True},
    ],
)
def test_reject_invalid_settings(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TimingOptions.model_validate(bad)


def test_reject_overrun_or_duplicate_episode_override() -> None:
    target = EpisodeTarget(episode=19, target_ms=5000)
    with pytest.raises(ValidationError):
        TimingOptions(targets=(target, target))
    with pytest.raises(ValueError, match="不存在"):
        build_timing_plan("甲：你好。", options=TimingOptions(targets=(target,)))
    with pytest.raises(ValueError):
        list(segment_slices(list(build_timing_plan("甲：早啊。").iter_pieces()), 1))


def test_safe_markdown_handles_embedded_markup_and_long_previews() -> None:
    plan = build_timing_plan("甲：<script>|[link](file:path) *text*\n△" + "风" * 120)
    md = timing_markdown(plan)
    assert "<script>" not in md and r"\|" in md and "[link](" not in md and "…" in md
    assert "风" * 120 not in md and "风" * 120 in plan.model_dump_json()


@pytest.mark.parametrize(
    "key",
    [
        "extra",
        "version",
        "beat",
        "clock",
        "overlap",
        "gap",
        "segment_id",
        "shot_id",
        "unit",
        "scene",
        "line",
        "span",
        "part",
        "cut",
        "order",
        "missing",
        "source_line",
        "text",
        "duration",
        "count",
        "multiple_reaction",
        "budget",
        "total",
        "target",
        "feasible",
        "warnings",
        "shortfall",
        "cap",
        "replay",
    ],
)
def test_tampered_schedules_are_rejected(key: str, rain_script: str) -> None:
    data = build_timing_plan(rain_script).model_dump(mode="json")
    ep = data["episodes"][0]
    segment = ep["segments"][0]
    shot = segment["shots"][0]
    piece = shot["pieces"][0]
    match key:
        case "extra":
            piece["camera"] = "invented"
        case "version":
            data["rules_version"] = "2.0"
        case "beat":
            data["beat_digest"] = "0" * 64
        case "clock":
            shot["end_ms"] += 1
        case "overlap":
            segment["start_ms"] += 1
        case "gap":
            segment["end_ms"] += 1
        case "segment_id":
            segment["segment_id"] = 2
        case "shot_id":
            shot["shot_id"] = 9
        case "unit":
            piece["unit_id"] = "u9"
        case "scene":
            segment["scene"] = 2
        case "line":
            piece["line_id"] = 3
        case "span":
            piece["span"][1] += 1
        case "part":
            piece["part"] = 2
        case "cut":
            piece["cut"] = "word"
        case "order":
            ep["segments"].reverse()
        case "missing":
            ep["segments"].pop()
        case "source_line":
            piece["source_line"] += 1
        case "text":
            piece["text"] = "错" + piece["text"][1:]
        case "duration":
            piece["duration_ms"] += 1
        case "count":
            piece["estimate"]["words"] += 1
        case "multiple_reaction":
            second = next(
                p for s in ep["segments"] for h in s["shots"] for p in h["pieces"] if p["part"] > 1
            )
            second["estimate"]["reaction_ms"] = 1
        case "budget":
            ep["minimum_ms"] += 1
        case "total":
            data["total_ms"] += 100
        case "target":
            ep["target_ms"] += 1
        case "feasible":
            data["feasible"] = False
        case "warnings":
            data["warnings"].append("fake")
        case "shortfall":
            ep["shortfall_ms"] = 1
        case "cap":
            data["options"]["segment_ms"] = 4000
        case "replay":
            data["options"]["pace_mode"] = "horizontal"
    with pytest.raises(ValidationError):
        TimingPlan.model_validate(data)


@settings(max_examples=44, deadline=None)
@given(
    st.lists(
        st.sampled_from(
            [
                "时间",
                "  ",
                "中英混排！",
                "…",
                "🧑🏽‍💻",
                "3.14",
                "👩",
                "ABC. ",
                "U.S.",
                "\t",
                "…再见",
                "No!",
                "她犹豫，",
                "“停下。”",
            ]
        ),
        min_size=1,
        max_size=70,
    ),
    st.integers(4000, 30000),
    st.integers(1, 90000),
)
def test_random_conservation_and_determinism(tokens: list[str], cap: int, budget: int) -> None:
    text = "内 客厅 日\n甲（低声）：等一下，" + "".join(tokens) + "再见。\n乙：知道了。"
    options = TimingOptions(segment_ms=cap, target_ms=budget)
    plan = build_timing_plan(text, options=options)
    _assert_lossless(plan)
    assert plan.model_dump_json() == build_timing_plan(text, options=options).model_dump_json()


@settings(max_examples=50, deadline=None)
@given(
    st.lists(st.tuples(st.integers(500, 9000), st.integers(0, 6000)), max_size=65),
    st.integers(1, 250000),
)
def test_arbitrary_elastic_budgets_sum_exactly(inputs: list[tuple[int, int]], budget: int) -> None:
    estimates = [
        Estimate(
            natural_ms=minimum + room,
            minimum_ms=minimum,
            pause_ms=250,
            reaction_ms=50,
            cjk=0,
            words=0,
            digits=0,
            actions=0,
            delivery="neutral",
        )
        for minimum, room in inputs
    ]
    durations = fit_lengths(estimates, budget)
    assert all(e.minimum_ms <= d <= e.natural_ms for e, d in zip(estimates, durations, strict=True))
    assert sum(durations) == max(
        sum(e.minimum_ms for e in estimates), min(budget, sum(e.natural_ms for e in estimates))
    )
