"""3C checks a 3A association; it never migrates the old shot bindings to 3B."""

from pathlib import Path

import pytest

from jiang_theatre import (
    AssetPack,
    Decision,
    EditSheet,
    EngineOptions,
    ReviewSheet,
    TimingOptions,
    TimingPlan,
    analyze_continuity,
    analyze_pipeline,
    build_asset_pack,
    build_timing_plan,
)
from jiang_theatre.camera.references import reference_index, verify_pack
from jiang_theatre.camera.visibility import is_remote
from jiang_theatre.models import SourceLine
from jiang_theatre.provenance import Origin, SourceMap, digest


def _timed(text: str, pack: AssetPack, cap: int = 15000) -> TimingPlan:
    analysis = analyze_pipeline(text, pack=pack, source_map=pack.source_map)
    return build_timing_plan(analysis.plan, options=TimingOptions(segment_ms=cap))


def test_station_shots_use_their_own_lines_and_reviewed_versions(fixtures_dir: Path) -> None:
    text = (fixtures_dir / "continuity.md").read_text(encoding="utf-8")
    review = ReviewSheet.model_validate_json((fixtures_dir / "continuity.review.json").read_bytes())
    edits = EditSheet.model_validate_json((fixtures_dir / "pack.edits.json").read_bytes())
    base = build_asset_pack(text, review=review, strict=True)
    pack = build_asset_pack(text, previous=base, edits=edits, strict=True)
    plan = _timed(text, pack)
    before = plan.model_dump_json(), pack.model_dump_json()
    assert len(pack.shots) == 6 and "prop.p5.1.v2" in pack.shots[5].card_ids
    assert plan.shots[0].pieces[0].unit_id == plan.shots[1].pieces[0].unit_id
    day, night = "scene.s1.v1", "scene.s1.v2"
    lin, zhou = "character.c1.1", "character.c1.2"
    early, late = "look.c1.1.v1", "look.c1.1.v2"
    expected = {
        1: (day, lin, early),
        2: (day, lin, early, "prop.p5.1.v1"),
        3: (day, "character.c1.3"),
        4: (night, lin, early, zhou, "prop.p5.1.v1"),
        5: (night, "character.c2.3"),
        6: (day, lin, late),
        7: (day, zhou, "prop.p5.1.v2"),
        8: (day, lin, late),
    }
    verify_pack(plan, pack)
    assert reference_index(plan, pack) == expected
    assert reference_index(_timed(text, base), base) == expected
    assert (
        reference_index(
            TimingPlan.model_validate_json(before[0]), AssetPack.model_validate_json(before[1])
        )
        == expected
    )
    assert before == (plan.model_dump_json(), pack.model_dump_json())
    with pytest.raises(ValueError, match="资产包"):
        reference_index(plan, base)  # same reviewed evidence and shots, wrong revision


def test_unassociated_timing_cannot_retrofit_a_pack() -> None:
    text = "甲：再见。"
    pack = build_asset_pack(text)
    for source in (text, analyze_pipeline(text).plan):
        with pytest.raises(ValueError, match="未关联"):
            reference_index(build_timing_plan(source), pack)


def test_action_slices_require_complete_local_names_and_longest_prop_tokens() -> None:
    text = "人物：林晚、阿宁\n（林晚拿起手机。" + "灯光扫过长廊。" * 8 + "阿宁拿起智能手机。）"
    pack = build_asset_pack(text)
    plan = _timed(text, pack, 4000)
    assert len(plan.beats.source_body_lines) == 1 and len(plan.shots) == 2
    assert reference_index(plan, pack) == {
        1: ("scene.s1.v1", "character.c1.1", "prop.p2.1.v1"),
        2: ("scene.s1.v1", "character.c1.2", "prop.p2.2.v1"),
    }
    text = "△" + "风" * 134 + "手机" + "风" * 134
    pack = build_asset_pack(text)
    plan = _timed(text, pack)
    assert plan.shots[0].pieces[0].text.endswith("手")
    assert "prop.p1.1.v1" in pack.shots[0].card_ids
    assert reference_index(plan, pack) == {1: ("scene.s1.v1",), 2: ("scene.s1.v1",)}


@pytest.mark.parametrize(("name", "other"), [("林晚", "林晚晴"), ("ANN", "JOANNE")])
def test_longer_names_exclude_partial_action_matches_without_adding_cast(
    name: str, other: str
) -> None:
    text = f"人物：{name}、{other}\n（{name}转身。" + "灯光扫过长廊。" * 8 + f"{other}停住。）"
    pack = build_asset_pack(text)
    assert reference_index(_timed(text, pack, 4000), pack) == {
        1: ("scene.s1.v1", "character.c1.1"),
        2: ("scene.s1.v1",),
    }


@pytest.mark.parametrize("reviewed", [False, True])
def test_same_word_cannot_distinguish_two_objects_or_versions(reviewed: bool) -> None:
    text = "人物：林晚、阿宁\n（林晚拿起手机。" + "灯光扫过长廊。" * 8 + "阿宁摔碎手机。）"
    decision = Decision(left="p2.1", right="p2.2", decision="same")
    review = analyze_continuity(text).review.model_copy(update={"decisions": (decision,)})
    pack = build_asset_pack(text, review=review if reviewed else None)
    assert ("prop.p2.1.v2" if reviewed else "prop.p2.2.v1") in pack.shots[0].card_ids
    assert reference_index(_timed(text, pack, 4000), pack) == {
        1: ("scene.s1.v1", "character.c1.1"),
        2: ("scene.s1.v1", "character.c1.2"),
    }


def test_aliases_on_different_rows_do_not_swap_versions() -> None:
    text = "人物：甲\n（甲拿起手机。）\n（甲摔碎智能手机。）"
    decision = Decision(left="p2.1", right="p3.1", decision="same")
    review = analyze_continuity(text).review.model_copy(update={"decisions": (decision,)})
    pack = build_asset_pack(text, review=review)
    assert reference_index(_timed(text, pack), pack) == {
        1: ("scene.s1.v1", "character.c1.1", "prop.p2.1.v1"),
        2: ("scene.s1.v1", "character.c1.1", "prop.p2.1.v2"),
    }


def test_direction_belongs_only_to_first_part_speaker_to_each_part() -> None:
    text = (
        "人物：林晚、阿宁\n林晚（身穿白衬衫，把手机递给阿宁）："
        + "保管好你的手机，别再弄丢了。" * 6
    )
    pack = build_asset_pack(text)
    plan = _timed(text, pack, 4000)
    refs = reference_index(plan, pack)
    spoken = ("scene.s1.v1", "character.c1.1", "look.c1.1.v1")
    assert len(refs) == len(plan.shots) > 1
    assert refs[1] == (*spoken, "character.c1.2", "prop.p2.1.v1")
    assert all(refs[s.shot_id] == spoken for s in plan.shots[1:])


def test_cast_never_fills_an_implicit_actor_or_a_dialogue_mention() -> None:
    text = "人物：甲、乙\n（她拿起手机。）\n甲：乙的手机放在门外。\n（如果乙拿起钱包。）"
    pack = build_asset_pack(text)
    assert reference_index(_timed(text, pack), pack) == {
        1: ("scene.s1.v1", "prop.p2.1.v1"),
        2: ("scene.s1.v1", "character.c1.1"),
        3: ("scene.s1.v1",),
    }


@pytest.mark.parametrize(
    "speaker",
    [
        "甲（V.O.）",
        "甲（门外）",
        "门外的甲",
        "甲（门外传来）",
        "甲（电话里）",
        "甲（广播中）",
        "广播",
        "旁白",
        "ALICE (on the phone)",
        "ALICE (O.S.)",
    ],
)
def test_offscreen_speaker_is_not_visible(speaker: str) -> None:
    text = f"{speaker}：走吧。"
    pack = build_asset_pack(text)
    plan = _timed(text, pack)
    assert is_remote(plan.beats.units[0].lines[0])
    assert reference_index(plan, pack) == {1: ("scene.s1.v1",)}


def test_remote_filter_is_piece_local_and_does_not_classify_spoken_words() -> None:
    text = "人物：林晚、阿宁\n林晚（门外，拿起手机）：来。\n林晚（拿起钱包）：走。"
    pack = build_asset_pack(text)
    plan = _timed(text, pack)
    assert len(plan.shots[0].pieces) == 2
    assert reference_index(plan, pack) == {1: ("scene.s1.v1", "character.c1.1", "prop.p3.1.v1")}
    for speaker in ("VS", "OO", "ANN"):
        row = SourceLine(
            line_id=1, source_line=1, kind="dialogue", speaker=speaker, text="门外有广播声。"
        )
        assert not is_remote(row)


@pytest.mark.parametrize("direction", ["抬头看向门外", "望向门外", "朝门外", "从门外走进来"])
def test_visible_action_is_not_an_offscreen_speaker(direction: str) -> None:
    text = f"甲（{direction}）：你来啦？"
    pack = build_asset_pack(text)
    plan = _timed(text, pack)
    assert not is_remote(plan.beats.units[0].lines[0])
    assert reference_index(plan, pack)[1] == ("scene.s1.v1", "character.c1.1")


@pytest.mark.parametrize(
    "action",
    [
        "甲不拿手机。",
        "甲拒绝拿起手机。",
        "她梦到甲拿起手机。",
        "甲提及手机。",
        "甲说‘拿起手机’。",
        "甲说“风吹过。乙拿起手机。记住。”",
    ],
)
def test_nonvisual_mentions_in_old_candidate_list_are_excluded(action: str) -> None:
    text = f"人物：甲、乙\n（{action}）"
    pack = build_asset_pack(text)
    assert "prop.p2.1.v1" in pack.shots[0].card_ids
    assert set(reference_index(_timed(text, pack), pack).values()) == {("scene.s1.v1",)}


@pytest.mark.parametrize("action", ["如果他点头，甲就拿起手机。", "甲要去拿手机吗？"])
def test_already_filtered_hypotheticals_do_not_reappear_as_references(action: str) -> None:
    text = f"人物：甲、乙\n（{action}）"
    pack = build_asset_pack(text)
    assert pack.shots[0].card_ids == ("scene.s1.v1",)
    assert reference_index(_timed(text, pack), pack) == {1: ("scene.s1.v1",)}


def test_phone_accessory_is_not_a_phone_reference() -> None:
    text = "人物：甲\n（甲拿起手机壳。）"
    pack = build_asset_pack(text)
    refs = reference_index(_timed(text, pack), pack)
    assert not any(key.startswith("prop.") for key in refs[1])


def test_quoted_actions_across_lines_and_unquoted_following_scene() -> None:
    text = "内 车站 日\n（纸条上写着：“请照做。）\n（甲拿起手机。）\n外 码头 日\n（甲拿起钱包。）"
    pack = build_asset_pack(text)
    assert any(c.name == "手机" for c in pack.cards)
    refs = reference_index(_timed(text, pack), pack)
    assert not any("prop.p3.1.v1" in ids for ids in refs.values())
    assert "prop.p5.1.v1" in refs[len(refs)]


def _repoint(plan: TimingPlan, other: AssetPack) -> TimingPlan:
    # Exercise the join even when an edited snapshot also updates the fingerprints.
    return build_timing_plan(plan.beats.model_copy(update={"pack_digest": other.fingerprint()}))


@pytest.mark.parametrize(
    "field", ["source", "source_lines", "engine", "options", "board", "mapping"]
)
def test_digest_is_not_a_substitute_for_provenance(field: str) -> None:
    text = "甲：走吧。"
    mapping = SourceMap(
        format="pdf",
        encoding="binary",
        raw_sha256="1" * 64,
        source_sha256=digest(text),
        origins=(Origin(start=2, end=3, page=1),),
    )
    pack = build_asset_pack(text, source_map=mapping)
    plan = _timed(text, pack)
    assert reference_index(plan, pack)[1] == ("scene.s1.v1", "character.c1.1")
    match field:
        case "source" | "engine":
            key = "source_sha256" if field == "source" else "engine_version"
            other = pack.model_copy(
                update={"review": pack.review.model_copy(update={key: "0" * 64})}
            )
        case "source_lines":
            other = pack.model_copy(update={"source_lines": 2})
        case "options":
            other = pack.model_copy(update={"options": EngineOptions(seed="other")})
        case "board":
            other = pack.model_copy(update={"storyboard_digest": "0" * 64})
        case _:
            other = build_asset_pack(
                text, source_map=mapping.model_copy(update={"raw_sha256": "2" * 64})
            )
    with pytest.raises(ValueError, match="来源"):
        reference_index(_repoint(plan, other), other)


@pytest.mark.parametrize("field", ["shot_id", "card_ids", "line_ids", "count", "scene"])
def test_even_a_valid_pack_must_match_every_old_shot(field: str) -> None:
    text = "内 门厅 日\n甲：快。\n乙（V.O.）：走。\n外 站台 夜\n（雨停了。）"
    pack = build_asset_pack(text)
    plan = _timed(text, pack)
    data = pack.model_dump(mode="json")
    first, second = data["shots"]
    match field:
        case "shot_id":
            first["shot_id"] = 7
        case "card_ids":
            first["card_ids"].reverse()
        case "line_ids":
            first["line_ids"].reverse()
        case "count":
            data["shots"].pop()
        case "scene":
            second["scene"] = 1
            second["card_ids"] = ["scene.s1.v1"]
    other = AssetPack.model_validate(data)
    with pytest.raises(ValueError, match="原分镜|原逐镜"):
        verify_pack(_repoint(plan, other), other)


@pytest.mark.parametrize(
    ("basis", "change"),
    [
        ("scene", {"source_line": 3}),
        ("cast", {"source_line": 1}),
        ("cast", {"source_line": 4}),
        ("cast", {"source_line": 7}),
        ("voice", {"line_id": 99}),
        ("voice", {"scene": 2}),
        ("speaker", {"source_line": 5}),
        ("speaker", {"basis": "direction"}),
        ("speaker", {"basis": "action"}),
    ],
)
def test_original_usage_coordinates_and_basis_are_checked(
    basis: str, change: dict[str, object]
) -> None:
    text = "第1集\n内 车站 日\n人物：甲、乙\n甲：快。\n乙（V.O.）：你好。\n外 车站 夜\n人物：丙\n丙：走。"
    pack = build_asset_pack(text)
    data = pack.model_dump(mode="json")
    use = next(u for c in data["cards"] for u in c["uses"] if u["basis"] == basis)
    use.update(change)
    other = AssetPack.model_validate(data)
    with pytest.raises(ValueError, match="资产包"):
        reference_index(_repoint(_timed(text, pack), other), other)
