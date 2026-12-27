"""Camera evidence belongs to exact 3B pieces, not to every shot sharing a unit."""

from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre.beats import analyze_pipeline
from jiang_theatre.camera.cues import VisualCue, scan_cues
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Origin, SourceMap, digest
from jiang_theatre.security import read_script
from jiang_theatre.timing import TimingOptions, build_timing_plan


def _hits(text: str) -> list[tuple[str, str]]:
    return [
        (c.kind, c.excerpt) for shot in scan_cues(build_timing_plan(text)).values() for c in shot
    ]


def test_exact_spans_and_slot_coverage_including_empty_and_reordered_scenes(
    rain_script: str,
) -> None:
    p = build_timing_plan(analyze_pipeline(rain_script).plan)
    before = p.model_dump_json()
    evidence = scan_cues(p)
    assert list(evidence) == [s.shot_id for s in p.shots]
    assert len(evidence) != len(p.beats.shots)
    assert any(not cues for cues in evidence.values())
    rows = {row.line_id: row for unit in p.beats.units for row in unit.lines}
    first: dict[int, int] = {}
    for segment in p.segments:
        scene = p.beats.scenes[segment.scene - 1]
        first.setdefault(segment.scene, segment.shots[0].shot_id)
        for shot in segment.shots:
            cues = evidence[shot.shot_id]
            assert isinstance(cues, tuple)
            for cue in cues:
                if cue.field == "header":
                    assert cue.line_id is None and cue.source_line == scene.source_line
                    assert shot.shot_id == first[segment.scene]
                    text = scene.header
                else:
                    assert cue.line_id is not None
                    row = rows[cue.line_id]
                    assert row.source_line == cue.source_line
                    pieces = [pc for pc in shot.pieces if pc.line_id == row.line_id]
                    if cue.field == "emotion":
                        assert pieces[0].part == 1 and row.emotion
                        text = row.emotion
                    else:
                        assert any(
                            pc.span[0] <= cue.span[0] < cue.span[1] <= pc.span[1] for pc in pieces
                        )
                        text = row.text
                assert cue.excerpt == text[slice(*cue.span)]
    assert scan_cues(p) == evidence and p.model_dump_json() == before
    assert {(c.kind, c.excerpt) for c in evidence[7]} >= {
        ("interaction", "协议"),
        ("detail", "撕碎"),
        ("conflict", "撕碎"),
        ("reveal", "挪用公款"),
    }
    assert not evidence[8]
    assert any(c.kind == "interaction" and c.excerpt == "手机" for c in evidence[13])
    assert [(c.kind, c.excerpt) for c in evidence[20]] == [
        ("actor", "周衍"),
        ("reaction", "愣在"),
        ("actor", "林晚"),
        ("prop", "DNA报告"),
        ("interaction", "DNA报告"),
        ("secret", "报告原件"),
    ]
    assert any(c.kind == "prop" and c.excerpt == "转账截图" for c in evidence[25])
    assert not any(c.kind == "interaction" for c in evidence[25])


def test_header_only_on_first_slot_of_its_scene_not_segment_or_episode() -> None:
    p = build_timing_plan(
        "第1集\n外 空旷广场 夜\n甲："
        + "风" * 50
        + "\n第2集\n外 草原 日\n乙：早。\n第1集\n外 站台 晨\n丙：好。",
        options=TimingOptions(segment_ms=4000),
    )
    assert len(p.segments) > 3
    found = scan_cues(p)
    assert [(k, c.source_line, c.excerpt) for k, cues in found.items() for c in cues] == [
        (1, 2, "空旷"),
        (1, 2, "广场"),
        (len(found) - 1, 8, "站台"),
        (len(found), 5, "草原"),
    ]


def test_station_operations_have_new_shot_ids_and_object_not_verb(fixtures_dir: Path) -> None:
    timing = build_timing_plan(analyze_pipeline(read_script(fixtures_dir / "continuity.md")).plan)
    assert len(timing.beats.shots) == 6
    assert [
        (k, c.source_line, c.excerpt)
        for k, cues in scan_cues(timing).items()
        for c in cues
        if c.kind == "interaction"
    ] == [(2, 5, "手机"), (4, 11, "手机"), (7, 17, "手机")]


def test_literal_actors_only_in_directions_of_the_same_scene() -> None:
    text = (
        "内 站厅 日\n人物：陈姨\n△林晚与林走进来。陈姨看向钟表。\n林晚（望向林）：林，你看见小夏拿起手机？\n"
        "林：林晚拿起车票，愣住了。\n小夏（画外音，愣住，拿起手机）：林晚进门。\n"
        "小何（电话那头）：拿起手机。\n△小夏和小何走向窗边。\n内 客厅 夜\n△林晚拿起车票。"
    )
    cues = [cue for shot in scan_cues(build_timing_plan(text)).values() for cue in shot]
    assert [(c.field, c.source_line, c.excerpt) for c in cues if c.kind == "actor"] == [
        ("text", 3, "林晚"),
        ("text", 3, "林"),
        ("emotion", 4, "林"),
    ]
    assert not any(c.kind == "reaction" for c in cues)
    assert [c.source_line for c in cues if c.kind == "prop"] == [10]
    assert not any(c.source_line in (6, 7) for c in cues)


def test_anonymous_subtitle_never_implies_an_actor_or_action() -> None:
    text = "他愣住了，拿起手机，走出房间。"
    mapping = SourceMap(
        format="srt",
        encoding="utf-8",
        raw_sha256=digest(text),
        source_sha256=digest(text),
        origins=(Origin(start=3, end=3, cue=1, start_ms=0, end_ms=2000),),
    )
    plan = build_timing_plan(text, source_map=mapping)
    line = plan.beats.units[0].lines[0]
    assert line.kind == "dialogue" and line.speaker is None
    assert not any(scan_cues(plan).values())


def test_dialogue_keeps_3a_story_signals_but_not_visible_directions() -> None:
    text = "甲：愣住了。拿起手机走出门。闭嘴！原来是秘密。别怕。对不起。我要签字。记住！"
    assert set(_hits(text)) == {
        ("conflict", "闭嘴"),
        ("reveal", "原来"),
        ("discovery", "原来"),
        ("secret", "秘密"),
        ("tender", "别怕"),
        ("breakdown", "对不起"),
        ("decision", "我要"),
        ("closure", "记住"),
    }
    assert _hits("甲内心OS：我发现证据，拿起手机。") == [("discovery", "发现"), ("secret", "证据")]
    assert _hits("甲（震惊）：我看到的？") == [("reaction", "震惊")]
    assert _hits("甲（拒绝拿起手机）：我拒绝。") == [("decision", "拒绝")]
    assert _hits("（他拒绝拿起手机。）") == []


@pytest.mark.parametrize(
    "fragment",
    [
        "他没有拿起手机",
        "他未曾看见票据",
        "若他走进来就撕碎合同",
        "如果他摔碎手机，大家就离开",
        "他在想象众人退场",
        "他幻想她走进来拿起手机",
        "他准备拿起手机",
        "他想拿起手机",
        "无人走进房间",
        "他拒不放下手机",
        "She refuses to grab the phone.",
        "别走出房间",
        "他要拿起手机吗",
        "他摔碎手机？",
        "“他离开，拿起手机，摔碎合同。”",
        "If he walks in, he grabs a phone.",
        "She didn't pick up a phone.",
    ],
)
def test_non_events_do_not_become_visible_cues(fragment: str) -> None:
    assert _hits("△" + fragment) == []


def test_exclude_cross_slot_negation_trailing_questions_and_multiline_quotations() -> None:
    long = "风" * 350
    text = (
        f"内 门厅 日\n△如果{long}拿起手机。\n△没有{long}摔碎手机。\n△他看向车票{long}？\n"
        f"甲：“{long}闭嘴！\n△拿起手机。‘两人离开。’\n△{long}他摔碎手机。”随后拿起钥匙。\n"
        "△‘众人走出。\n外 小屋 夜\n△拿起戒指。"
    )
    assert _hits(text) == [
        ("prop", "钥匙"),
        ("interaction", "钥匙"),
        ("prop", "戒指"),
        ("interaction", "戒指"),
    ]


def test_complete_terms_and_both_halves_of_the_operation_must_fit_one_piece() -> None:
    # 257 action characters split at offset 129. Do not rematch the 手机 suffix.
    assert not _hits("△" + "风" * 127 + "智能手机" + "风" * 126)
    assert _hits("△" + "风" * 127 + "拿起手机" + "风" * 126) == [("prop", "手机")]
    assert _hits("△" + "风" * 126 + "把协议撕碎" + "风" * 126) == [
        ("prop", "协议"),
        ("conflict", "撕碎"),
        ("detail", "撕碎"),
    ]
    for n in (11, 12):
        p = build_timing_plan(
            "甲（愣住，拿起手机）：" + "雨" * n + "秘密" + "雨" * (22 - n),
            options=TimingOptions(segment_ms=4000),
        )
        assert [pc.span for pc in p.iter_pieces()] == [(0, 12), (12, 24)]
        by_id = scan_cues(p)
        assert [c.kind for c in by_id[1]] == ["reaction", "prop", "interaction"]
        assert [c.kind for c in by_id[2]] == (["secret"] if n == 12 else [])


def test_only_target_of_a_local_operation_not_every_prop() -> None:
    text = "△桌上有车票。她拿起离婚协议书，放下手机。\n甲：好。\n△投影上是转账截图。她盯着票据。"
    hits = _hits(text)
    assert [excerpt for k, excerpt in hits if k == "prop"] == [
        "车票",
        "离婚协议书",
        "手机",
        "转账截图",
        "票据",
    ]
    assert [excerpt for k, excerpt in hits if k == "interaction"] == ["离婚协议书", "手机"]
    assert _hits("△他拿起茶杯，手机摆在桌面。") == [("prop", "手机")]
    assert _hits("△她拿起手机旁的钥匙。") == [("prop", "手机"), ("prop", "钥匙")]
    assert _hits("△🚉. She places a PHONE on the table.") == [
        ("prop", "PHONE"),
        ("interaction", "PHONE"),
    ]


def test_visible_actions_include_specific_orientation_without_turn_as_motion() -> None:
    assert _hits("△两人转身，沉默。") == [("group", "两人"), ("silence", "沉默")]
    assert _hits("甲（居高临下，背对镜头）：好。") == [
        ("detail", "居高临下"),
        ("detail", "背对镜头"),
    ]
    assert _hits("△指尖颤抖，抬头仰望。") == [
        ("detail", "指尖"),
        ("detail", "抬头"),
        ("gaze", "仰望"),
    ]
    assert _hits("△低头俯视。") == [("detail", "低头"), ("gaze", "俯视")]
    for gaze in ("看向", "看见", "望向", "注视"):
        assert ("gaze", gaze) in _hits(f"△她{gaze}手机。")
    for verb in ("走出", "离开", "退场"):
        assert set(_hits(f"△她{verb}。")) == {("exit", verb), ("motion", verb)}
    assert set(_hits("△她推门而入。")) == {("entry", "推门而入"), ("motion", "推门而入")}


def test_dense_mentions_have_bounded_representatives_per_shot() -> None:
    p = build_timing_plan("甲：好。\n△" + "甲举起手机" * 1000)
    by_id = scan_cues(p)
    assert len(by_id) > 1 and by_id[1] == ()
    for cues in list(by_id.values())[1:]:
        counts = Counter(c.kind for c in cues)
        assert 1 <= counts["interaction"] <= 3 and max(counts.values()) <= 3


def test_visual_cue_is_a_strict_six_field_contract() -> None:
    cue = VisualCue(
        kind="prop", field="text", source_line=3, line_id=1, span=(0, 2), excerpt="手机"
    )
    assert isinstance(cue, ContractModel)
    assert len(VisualCue.model_fields) == 6
    assert VisualCue.model_validate_json(cue.model_dump_json()) == cue
    for patch in [
        {"kind": "action"},
        {"field": "speaker"},
        {"source_line": False},
        {"line_id": "1"},
        {"span": [False, 2]},
        {"span": [0, "2"]},
        {"span": [1, 1]},
        {"span": [0, 3]},
        {"line_id": None},
        {"field": "header"},
        {"subject": "甲"},
    ]:
        with pytest.raises(ValidationError):
            VisualCue.model_validate({**cue.model_dump(), **patch})
