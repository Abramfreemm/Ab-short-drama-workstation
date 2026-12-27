from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from jiang_theatre import (
    BeatPlan,
    EngineOptions,
    NarrativeUnit,
    ReviewSheet,
    analyze_beats,
    analyze_pipeline,
    beat_totals,
    beats_markdown,
    build_asset_pack,
    build_beat_plan,
    generate,
    parse_script,
)
from jiang_theatre.importers import read_document
from jiang_theatre.models import ExportEnvelope
from jiang_theatre.security import read_json_object, read_script, result_envelope


def test_rain_plan_covers_source_lines_once_and_keeps_scenes(fixtures_dir: Path) -> None:
    source = read_script(fixtures_dir / "rain_night.txt")
    parsed = parse_script(source)
    plan = build_beat_plan(parsed)
    assert (len(plan.episodes), len(plan.scenes), len(plan.units), len(plan.source_body_lines)) == (
        2,
        3,
        26,
        27,
    )
    assert [(u.scene, u.episode, line) for u in plan.units for line in u.lines] == [
        (scene.number, scene.episode, row) for scene in parsed.scenes for row in scene.lines
    ]
    assert all(u.start_line <= u.end_line and u.estimated_seconds > 0 for u in plan.units)
    signals = {(b.source_line, b.kind, b.excerpt, b.field) for u in plan.units for b in u.beats}
    assert {
        (8, "conflict", "撕碎", "emotion"),
        (8, "reveal", "挪用公款", "text"),
        (9, "reaction", "脸色骤变", "emotion"),
        (20, "reveal", "这是原件", "text"),
        (26, "conflict", "拍桌", "emotion"),
        (27, "secret", "证据", "text"),
    } <= signals
    assert not any(
        i == 6 and tag == "action" or i == 16 and tag == "decision" for i, tag, _, _ in signals
    )
    assert plan.units[9].source_lines == (13, 14)
    assert plan.locate(8).start == 8 and not plan.shots
    assert BeatPlan.model_validate_json(plan.model_dump_json()) == plan == analyze_beats(source)
    with pytest.raises(ValueError):
        plan.locate(0)
    with pytest.raises(ValueError):
        plan.verify_parse(parse_script(source + "\n甲：下一句。"))


def test_same_line_id_can_span_many_shots_and_segments_but_has_one_owner() -> None:
    speech = "原来  the case is closed! 这份证据在这里。" * 40
    text = "第1集\n内 客厅 日\n甲：" + speech
    analysis = analyze_pipeline(text, options=EngineOptions(max_dialogue_chars=24))
    plan = analysis.plan
    assert len(plan.units) == 1 and plan.units[0].lines[0].text == speech
    assert len(plan.shots) > 2 and len({s.segment_id for s in plan.shots}) > 1
    assert all(s.unit_ids == ("u1",) and s.line_ids == (1,) for s in plan.shots)
    assert analysis.shots_for_lines(3) == plan.shots
    assert dict(beat_totals(plan))["secret"] == 40
    assert "…" in beats_markdown(plan) and speech not in beats_markdown(plan)
    assert BeatPlan.model_validate_json(plan.model_dump_json()) == plan


def test_scene_and_line_boundaries_are_not_merged() -> None:
    plan = analyze_beats("第1集\n内 客厅 日\n甲：签字。\n（甲转身。）\n外 站台 夜\n乙：别走。")
    assert [u.scene for u in plan.units] == [1, 1, 2]
    assert [u.source_lines for u in plan.units] == [(3,), (4,), (6,)]
    assert [u.boundary for u in plan.units] == ["scene_start", "mode_change", "scene_start"]


def test_unheaded_opening_empty_scenes_and_cast_gaps() -> None:
    plan = analyze_beats("甲：一。\n\n甲：二。\n外 站台 夜\n人物：乙\n内 门厅 日\n乙：三。")
    assert plan.source_body_lines == (1, 3, 7)
    assert plan.scenes[0].source_line == 1 and plan.units[0].start_line == 1
    assert [s.body_count for s in plan.scenes] == [2, 0, 1]
    assert "该场没有正文" in beats_markdown(plan)


def test_same_speaker_turn_cap_and_voice_split_are_independent_of_pacing() -> None:
    text = (
        "内 客厅 日\n"
        + "林晚：早上好。\n" * 5
        + "林晚：我决定签字。\n林晚：天亮了。\n林晚内心OS：出发。"
    )
    plans = [
        analyze_beats(text, options=EngineOptions(pace_mode=mode))
        for mode in ("vertical", "horizontal")
    ]
    assert [[u.boundary for u in p.units] for p in plans] == [
        ["scene_start", "limit", "turn", "turn", "mode_change"]
    ] * 2
    assert [len(u.lines) for u in plans[0].units] == [4, 1, 1, 1, 1]
    assert plans[0].units[-1].lines[0].voice == "vo"
    assert plans[1].units[0].estimated_seconds > plans[0].units[0].estimated_seconds


def test_long_dialogue_is_not_truncated_and_rule_evidence_is_not_a_preview() -> None:
    speech = "天气很好。" * 1000 + "她发现了证据。"
    plan = analyze_beats("第1集\n内 客厅 日\n甲：" + speech)
    assert len(plan.units) == 1 and plan.units[0].lines[0].text == speech
    assert plan.units[0].beats[0].span == (speech.index("证据"), speech.index("证据") + 2)


def test_quotes_can_span_rows_but_not_scenes() -> None:
    plan = analyze_beats(
        "内 客厅 日\n甲：他只说“秘密。\n甲：我签字。”她找到证据。\n甲：她说“不要走。\n甲：我答应。\n外 门口 夜\n乙：我拒绝。"
    )
    assert {(b.kind, b.source_line) for u in plan.units for b in u.beats} == {
        ("secret", 3),
        ("discovery", 3),
        ("decision", 7),
    }
    assert any("引号未闭合" in w for w in plan.warnings)
    assert len(plan.source_body_lines) == 5


def test_markdown_does_not_turn_dialogue_into_markup() -> None:
    plan = analyze_beats("内 客厅 日\n甲：<img onerror=x> | [x](file:abc) `x`")
    md = beats_markdown(plan)
    assert "<img" not in md and "&lt;img" in md and r"\|" in md and "[x](" not in md
    assert "未命中明确线索" in md and "分镜对照" not in md


def test_reconciliation_preserves_original_result_and_shared_shots(fixtures_dir: Path) -> None:
    text = read_script(fixtures_dir / "rain_night.txt")
    original = result_envelope(generate(text))
    snapshot = original.model_dump_json()
    analysis = analyze_pipeline(text)
    assert (
        analysis.plan
        == analyze_beats(text, result=original)
        == analyze_beats(original.result.parse, result=original)
    )
    assert analysis.result.model_dump_json() == original.model_dump_json() == snapshot
    assert [s.shot_id for s in analysis.shots_for_lines(10, 11)] == [8]
    assert [s.shot_id for s in analysis.shots_for_lines(13, 14)] == [9, 10]
    assert analysis.shots_for_lines(8)[0].line_ids == (6,)
    with pytest.raises(ValueError):
        analysis.shots_for_lines(2)


def test_assets_are_exact_shot_references_not_unit_wide(fixtures_dir: Path) -> None:
    text = read_script(fixtures_dir / "continuity.md")
    review = ReviewSheet.model_validate(read_json_object(fixtures_dir / "continuity.review.json"))
    pack = build_asset_pack(text, review=review, strict=True)
    analysis = analyze_pipeline(text, pack=pack)
    assert analysis.plan.pack_digest == pack.fingerprint()
    assert [s.card_ids for s in analysis.plan.shots] == [s.card_ids for s in pack.shots]
    assert analysis.shots_for_lines(17)[0].shot_id == 6
    assert "prop.p5.1.v2" in analysis.shots_for_lines(17)[0].card_ids
    assert "prop.p5.1.v1" not in analysis.plan.shots[0].card_ids
    assert "prop.p5.1.v2" in beats_markdown(analysis.plan)
    with pytest.raises(ValueError):
        analyze_beats(text, pack=pack)
    with pytest.raises(ValueError):
        analyze_pipeline(text, pack=pack, options=EngineOptions(seed="other"))
    pending = analyze_pipeline(text, pack=build_asset_pack(text))
    assert any("待审" in w for w in pending.plan.warnings)


@pytest.mark.parametrize("ext", ["srt", "pdf", "docx", "csv", "fdx", "fountain"])
def test_source_maps_survive_script_replay(fixtures_dir: Path, ext: str) -> None:
    doc = read_document(fixtures_dir / f"imports/station.{ext}")
    analysis = analyze_pipeline(doc.text, source_map=doc.mapping)
    p = analysis.plan
    assert p.locate(2) == doc.source_map.locate(2)
    assert [line.speaker for u in p.units for line in u.lines] == ["ALICE", "BOB"]
    assert p == build_beat_plan(
        analysis.result.result.parse, source_map=doc.mapping, result=analysis.result
    )
    if ext == "srt":
        assert p.locate(2).cue == 2 and p.locate(2).start_ms == 1200
    with pytest.raises(ValueError):
        analyze_beats(doc.text, result=analysis.result)


def test_unnamed_subtitle_and_stage_direction_are_kept_separate(tmp_path: Path) -> None:
    src = tmp_path / "anon.srt"
    src.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nStay.\n\n2\n00:00:01,000 --> 00:00:02,000\n(He turns.)\n",
        encoding="utf-8",
    )
    doc = read_document(src)
    plan = analyze_pipeline(doc.text, source_map=doc.mapping).plan
    assert [(r.kind, r.speaker) for u in plan.units for r in u.lines] == [
        ("dialogue", None),
        ("action", None),
    ]
    assert plan.units[1].beats[0].excerpt == "turns"


@pytest.mark.parametrize("text", ["", "第1集\n外 站台 夜", "第2集\n内 客厅 日\n出场人物：小林"])
def test_empty_parse_has_no_plan(text: str) -> None:
    with pytest.raises(ValueError, match="没有可分析"):
        analyze_beats(text)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("line_id", 2),
        ("source_line", 5),
        ("span", [3, 99]),
        ("excerpt", "证物"),
        ("count", 0),
        ("field", "emotion"),
    ],
)
def test_wrong_signal_evidence_is_rejected(field: str, value: object) -> None:
    data = analyze_beats("甲：证据。").units[0].model_dump(mode="json")
    data["beats"][0][field] = value
    with pytest.raises(ValidationError):
        NarrativeUnit.model_validate(data)


@pytest.mark.parametrize(
    "corruption",
    [
        "missing",
        "duplicate",
        "reverse",
        "header",
        "scene_ids",
        "source_lines",
        "line_id",
        "source_line",
        "unit_id",
        "boundary",
        "primary",
        "beat",
        "episode",
        "unknown",
        "time",
        "split",
    ],
)
def test_plan_rejects_tampering(corruption: str) -> None:
    data = analyze_beats("第1集\n内 客厅 日\n甲：签字。\n乙：再见。\n乙：天亮了。").model_dump(
        mode="json"
    )
    units = data["units"]
    match corruption:
        case "missing":
            units.pop()
        case "duplicate":
            units[1] = units[0]
        case "reverse":
            units.reverse()
        case "header":
            data["scenes"][0]["source_line"] = 3
        case "scene_ids":
            data["scenes"][0]["line_ids"].reverse()
        case "source_lines":
            data["source_body_lines"][0] = 2
        case "line_id":
            units[-1]["lines"][1]["line_id"] = 1
        case "source_line":
            units[-1]["lines"][0]["source_line"] = 3
        case "unit_id":
            units[-1]["unit_id"] = "u9"
        case "boundary":
            units[-1]["boundary"] = "turn"
        case "primary":
            units[0]["primary"] = "action"
        case "beat":
            units[0]["beats"] *= 2
        case "episode":
            data["episodes"][0]["scene_numbers"] = []
        case "unknown":
            data["debug"] = True
        case "time":
            units[0]["estimated_seconds"] = float("inf")
        case "split":
            units[1]["lines"][1]["speaker"] = "丙"
    with pytest.raises(ValidationError):
        BeatPlan.model_validate(data)


@pytest.mark.parametrize(
    "corruption",
    [
        "digest",
        "asset",
        "unit",
        "number",
        "segment",
        "reverse",
        "duplicate",
        "missing",
        "cross_scene",
        "repeat_action",
    ],
)
def test_rejects_forged_shot_links(corruption: str) -> None:
    plan = analyze_pipeline("内 客厅 日\n甲：好。\n乙：走。\n外 门口 夜\n（乙转身。）").plan
    data = plan.model_dump(mode="json")
    shots = data["shots"]
    assert len(shots) == 2
    match corruption:
        case "digest":
            data["storyboard_digest"] = None
        case "asset":
            shots[0]["card_ids"] = ["scene.s1.v1"]
        case "unit":
            shots[0]["unit_ids"] = ["u2"]
        case "number":
            shots[0]["shot_id"] = 2
        case "segment":
            shots[1]["segment_id"] = 1
        case "reverse":
            shots[0].update(line_ids=[2, 1], unit_ids=["u2", "u1"])
        case "duplicate":
            shots[0]["line_ids"] = [1, 1, 2]
        case "missing":
            shots.pop()
        case "cross_scene":
            shots[0].update(line_ids=[1, 2, 3], unit_ids=["u1", "u2", "u3"])
        case "repeat_action":
            shots.append({**shots[-1], "shot_id": 3})
    with pytest.raises(ValidationError):
        BeatPlan.model_validate(data)


@pytest.mark.parametrize(
    "failure", ["source", "options", "segment", "index", "cross", "count", "stats"]
)
def test_reconcile_guards_unmapped_external_results(failure: str) -> None:
    source = "内 客厅 日\n甲：好。\n乙：走。"
    original = result_envelope(generate(source))
    data = original.model_dump(mode="json")
    board = data["result"]["storyboard"]
    segment = board["segments"][0]
    options = EngineOptions()
    match failure:
        case "source":
            source += "\n小林：真的吗？"
        case "options":
            options = EngineOptions(style="different")
        case "segment":
            segment["line_ids"].reverse()
        case "index":
            segment["shots"][0]["index"] = 3
        case "cross":
            segment["scene"] = 2
        case "count":
            board["total_shots"] += 1
        case "stats":
            data["result"]["parse"]["stats"]["parsed_lines"] += 1
    envelope = ExportEnvelope.model_validate(data)
    with pytest.raises(ValueError):
        analyze_beats(source, result=envelope, options=options)


@settings(max_examples=35, deadline=None)
@given(
    st.lists(
        st.sampled_from(
            [
                "（林晚转身。）",
                "林晚：你好。",
                "林晚：我决定签字。",
                "林晚内心OS：走吧。",
                "周衍：证据在哪里？",
                "（他愣住。）",
            ]
        ),
        min_size=1,
        max_size=25,
    )
)
def test_random_dialogue_and_action_order_is_lossless(rows: list[str]) -> None:
    text = "内 客厅 日\n" + "\n\n".join(rows)
    plan = analyze_beats(text)
    assert plan.source_body_lines == tuple(range(2, len(rows) * 2 + 1, 2))
    assert (
        tuple(line for unit in plan.units for line in unit.lines)
        == parse_script(text).scenes[0].lines
    )
    assert plan.model_dump_json() == analyze_beats(text).model_dump_json()


def test_repeated_short_speech_cannot_masquerade_as_a_split() -> None:
    a = analyze_pipeline("内 客厅 日\n甲：早。")
    data = a.plan.model_dump(mode="json")
    data["shots"].append({**data["shots"][0], "shot_id": 2})
    with pytest.raises(ValidationError, match="台词块数"):
        BeatPlan.model_validate(data)


def test_combined_analysis_requires_matching_storyboard() -> None:
    a = analyze_pipeline("甲：话说回来。")
    other = analyze_pipeline("甲：话说回来。", options=EngineOptions(seed="different"))
    with pytest.raises(ValueError, match="未关联"):
        type(a)(a.plan, other.result)
    with pytest.raises(ValueError, match="未关联"):
        type(a)(analyze_beats(a.result.result.parse), a.result)


def test_scene_stats_do_not_substitute_for_actual_parse_rows() -> None:
    parsed = parse_script("甲：话说回来。")
    data = parsed.model_dump(mode="json")
    data["stats"]["parsed_lines"] = 2
    with pytest.raises(ValueError, match="统计"):
        build_beat_plan(type(parsed).model_validate(data))
