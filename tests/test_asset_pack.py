import json
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre import (
    AssetPack,
    Decision,
    Edit,
    EditSheet,
    EngineOptions,
    ReviewSheet,
    analyze_continuity,
    build_asset_pack,
    compare_packs,
    generate,
    pack_markdown,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import (
    read_json_object,
    read_script,
    result_envelope,
    write_contract_atomic,
)
from jiang_theatre.storage import ProjectStore


@pytest.fixture
def station(fixtures_dir: Path) -> str:
    return read_script(fixtures_dir / "continuity.md")


@pytest.fixture
def review(fixtures_dir: Path) -> ReviewSheet:
    return ReviewSheet.model_validate(read_json_object(fixtures_dir / "continuity.review.json"))


@pytest.fixture
def pack(station: str, review: ReviewSheet) -> AssetPack:
    return build_asset_pack(station, review=review, strict=True)


def _edits(pack: AssetPack, *changes: Edit) -> EditSheet:
    return EditSheet(
        kind="jiang-theatre-card-edits",
        schema_version="1.0",
        base_digest=pack.fingerprint(),
        edits=changes,
    )


def test_pack_keeps_aliases_versions_and_explicit_evidence(station: str, pack: AssetPack) -> None:
    assert Counter(c.kind for c in pack.cards) == {"character": 4, "look": 2, "scene": 2, "prop": 2}
    index = {c.id: c for c in pack.cards}
    assert index["character.c1.1"].aliases == ("林小姐", "林总")
    assert [c.name for c in pack.cards].count("保安") == 2
    assert not index["character.c1.1"].traits
    assert [u.source_line for u in index["scene.s1.v1"].uses] == [2, 14]
    assert "正在下雨" in index["scene.s1.v2"].prompts.natural
    assert [u.source_line for u in index["look.c1.1.v1"].uses] == [4, 5, 11]
    assert [(t.value, t.source_line) for t in index["look.c1.1.v2"].traits] == [
        ("左手受伤", 4),
        ("黑色风衣", 16),
    ]
    assert index["prop.p5.1.v1"].traits == ()
    assert index["prop.p5.1.v2"].traits[0].basis == "rule"
    assert any("第12行" in warning for warning in pack.warnings)
    assert all(c.manual.locked is False and c.prompts == c.generated for c in pack.cards)
    for card in pack.cards:
        for trait in card.traits:
            if trait.basis == "literal":
                assert trait.value in station.splitlines()[trait.source_line - 1]
    assert pack.locate(17).start == 17
    assert len(pack.shots) == 6
    assert {c.id for c in pack.for_shot(6)} == {
        "scene.s1.v1",
        "character.c1.1",
        "character.c1.2",
        "look.c1.1.v2",
        "prop.p5.1.v2",
    }
    with pytest.raises(ValueError):
        pack.for_shot(999)
    with pytest.raises(ValueError):
        pack.locate(0)
    pack.verify_result(result_envelope(generate(station)))


def test_bundled_art_direction_replays_without_touching_evidence(
    station: str, pack: AssetPack, fixtures_dir: Path
) -> None:
    sheet = EditSheet.model_validate(read_json_object(fixtures_dir / "pack.edits.json"))
    result = build_asset_pack(station, previous=pack, edits=sheet, strict=True)
    diff = compare_packs(pack, result)
    assert len(diff.changed) == 8 and not diff.changed_shots
    assert all(
        a.traits == b.traits and a.uses == b.uses
        for a, b in zip(pack.cards, result.cards, strict=True)
    )
    assert [c.id for c in result.cards if c.manual.locked] == ["character.c1.1", "scene.s1.v2"]
    assert result == build_asset_pack(station, previous=result, edits=result.template())
    assert len(result.template().edits) == 10
    with pytest.raises(ValueError, match="卡名"):
        build_asset_pack(
            station, previous=pack, edits=_edits(pack, Edit(card_id="character.c1.1", name="别人"))
        )


def test_action_details_and_same_scene_look_changes() -> None:
    script = (
        "外 站台 日 晴\n人物：小林\n（小林鹅蛋脸，身材高挑，左眼角有一颗痣。）\n"
        "（站台左侧有一排木质长椅，右侧立着一座老式站钟。）\n（小林身穿白衬衫，化着淡妆，扎起马尾。）\n"
        "（小林拿起一部黑色金属手机。）\n小林：到了。\n（小林换上黑色风衣。）\n小林：走吧。\n外 站台 夜 雨\n（大雨倾盆。）"
    )
    result = build_asset_pack(script)
    index = {c.id: c for c in result.cards}
    assert {t.value for t in index["character.c1.1"].traits} == {
        "鹅蛋脸",
        "身材高挑",
        "左眼角有一颗痣",
    }
    early, late = index["look.c1.1.v1"], index["look.c1.1.v2"]
    assert "黑色风衣" not in early.prompts.natural and all(u.source_line < 8 for u in early.uses)
    assert "白衬衫" not in late.prompts.natural and all(u.source_line >= 8 for u in late.uses)
    assert all(term in late.prompts.natural for term in ["鹅蛋脸", "马尾", "淡妆", "黑色风衣"])
    assert {t.value for t in index["prop.p6.1.v1"].traits} == {"黑色", "金属"}
    for name in ["scene.s1.v1", "scene.s1.v2"]:
        assert "老式站钟" in index[name].prompts.natural
        assert any(t.field == "layout" and t.source_line == 4 for t in index[name].traits)


def test_pending_and_conflicts_block_strict_mode(station: str) -> None:
    assert len(build_asset_pack(station).pending) == 7
    with pytest.raises(ValueError, match="严格模式"):
        build_asset_pack(station, strict=True)
    text = "人物：小林\n（小林喝光药水。）\n（小林拿起药水。）"
    decision = Decision(left="p2.1", right="p3.1", decision="same")
    review = analyze_continuity(text).review.model_copy(update={"decisions": (decision,)})
    report = build_asset_pack(text, review=review)
    assert report.conflicts[0].code == "use_after_consumption"
    assert any("已耗尽" in w for w in report.warnings)
    assert [u.source_line for c in report.cards if c.kind == "prop" for u in c.uses] == [2]
    with pytest.raises(ValueError, match="严格模式"):
        build_asset_pack(text, review=review, strict=True)


def test_dialogue_voice_cast_negation_do_not_imply_visibility() -> None:
    script = "人物：小林、阿宁\n小林（V.O.）：手机在哪？\n（阿宁没有拿起手机。）\n（如果下雨，阿宁拿起雨伞。）"
    report = build_asset_pack(script)
    assert not any(c.kind in {"look", "prop"} for c in report.cards)
    assert all(shot.card_ids == ("scene.s1.v1",) for shot in report.shots)
    scene = next(c for c in report.cards if c.kind == "scene")
    assert not scene.traits and "白天" not in scene.prompts.natural
    assert all(
        "青年" not in c.prompts.natural and "都市正装" not in c.prompts.natural
        for c in report.cards
    )


def test_conflicting_portraits_not_silently_chosen() -> None:
    result = build_asset_pack("人物：小林\n（小林鹅蛋脸。）\n（小林圆脸。）")
    person = result.cards[0]
    assert {t.value for t in person.traits} == {"鹅蛋脸", "圆脸"}
    assert all(t.value not in person.prompts.natural for t in person.traits)
    assert any("face" in note for note in result.warnings)


def test_manual_design_propagates_but_locked_child_preserves_old_version(
    station: str, pack: AssetPack
) -> None:
    v2 = build_asset_pack(
        station,
        previous=pack,
        edits=_edits(
            pack,
            Edit(card_id="character.c1.1", design="眉尾有一颗小痣"),
            Edit(card_id="look.c1.1.v1", locked=True),
            Edit(card_id="scene.s1.v2", natural="夜雨空站，远处灯影映在积水里。"),
        ),
    )
    assert v2.version == 2 and v2.previous_digest == pack.fingerprint()
    cards = {c.id: c for c in v2.cards}
    assert not cards["character.c1.1"].traits
    assert cards["character.c1.1"].manual.design == "眉尾有一颗小痣"
    assert cards["look.c1.1.v1"].inherited_design == "眉尾有一颗小痣"
    assert cards["scene.s1.v2"].prompts.natural != cards["scene.s1.v2"].generated.natural
    v3 = build_asset_pack(
        station,
        previous=v2,
        options=EngineOptions(style="hk_retro"),
        edits=_edits(v2, Edit(card_id="character.c1.1", design="左眼角有一颗小痣")),
    )
    revised = {c.id: c for c in v3.cards}
    assert cards["look.c1.1.v1"] == revised["look.c1.1.v1"]
    assert (
        "左眼角" in revised["look.c1.1.v2"].prompts.natural
        and "眉尾" not in revised["look.c1.1.v2"].prompts.natural
    )
    assert revised["scene.s1.v2"].prompts.natural == cards["scene.s1.v2"].prompts.natural
    assert any("已锁定" in w for w in v3.warnings)
    assert "沿用的人物人工设定" in pack_markdown(v3)
    diff = compare_packs(v2, v3)
    assert diff.changed_settings == ("style",) and not diff.changed_shots
    assert "look.c1.1.v1" not in {c.card_id for c in diff.changed}
    assert build_asset_pack(station, previous=v3, edits=v3.template()) == v3
    with pytest.raises(ValueError, match="锁定"):
        build_asset_pack(
            station, previous=v3, edits=_edits(v3, Edit(card_id="look.c1.1.v1", design="红领结"))
        )
    v4 = build_asset_pack(
        station,
        previous=v3,
        edits=_edits(
            v3,
            Edit(card_id="look.c1.1.v1", locked=False),
            Edit(card_id="scene.s1.v2", clear=("natural",)),
        ),
    )
    assert next(c for c in v4.cards if c.id == "look.c1.1.v1").style == "hk_retro"
    assert all(c.prompts == c.generated for c in v4.cards)
    assert v4.version == 4 and v4.previous_digest == v3.fingerprint()


def test_revision_binding_and_stale_identity_refusal(station: str, pack: AssetPack) -> None:
    edits = _edits(pack, Edit(card_id=pack.cards[0].id, negative="oversaturated, text"))
    updated = build_asset_pack(station, previous=pack, edits=edits)
    assert updated.cards[0].revision == 2 and updated.cards[1:] == pack.cards[1:]
    with pytest.raises(ValueError, match="修订表"):
        build_asset_pack(station, previous=updated, edits=edits)
    with pytest.raises(ValueError, match="修订表"):
        build_asset_pack(station, edits=edits)
    with pytest.raises(ValueError, match="不存在"):
        build_asset_pack(
            station, previous=pack, edits=_edits(pack, Edit(card_id="character.c99.1", locked=True))
        )
    with pytest.raises(ValueError, match="身份决定"):
        build_asset_pack(station, previous=pack, review=analyze_continuity(station).review)
    with pytest.raises(ValueError, match="确认表"):
        build_asset_pack(station + "\n外 公园 日", previous=pack)
    with pytest.raises(ValueError):
        compare_packs(pack, build_asset_pack(station))
    with pytest.raises(ValueError):
        pack.verify_result(result_envelope(generate(station, EngineOptions(seed="another"))))


def test_review_sheet_and_continuity_report_must_be_reproducible(
    station: str, pack: AssetPack, review: ReviewSheet
) -> None:
    report = analyze_continuity(station, review=review)
    assert build_asset_pack(station, continuity=report) == pack
    with pytest.raises(ValueError, match="只需提供一项"):
        build_asset_pack(station, review=review, continuity=report)
    altered = report.model_copy(update={"source_lines": 100})
    with pytest.raises(ValueError, match="重建结果"):
        build_asset_pack(station, continuity=altered)


@pytest.mark.parametrize(
    "invalid",
    [
        {"tags": " "},
        {"locked": "false"},
        {"traits": []},
        {"clear": ["tags", "tags"]},
        {"clear": ["tags"], "tags": "new"},
        {"locked": 1},
    ],
)
def test_invalid_edit_rejected(invalid: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Edit.model_validate({"card_id": "character.c1.1", **invalid})


def test_pack_rejects_broken_links_and_generated_override(pack: AssetPack) -> None:
    for field, bad in [
        ("parent_id", "character.c1.2"),
        ("revision", 4),
        ("kind", "scene"),
        ("uses", []),
    ]:
        payload = pack.model_dump(mode="json")
        payload["cards"][1][field] = bad
        with pytest.raises(ValidationError):
            AssetPack.model_validate(payload)
    payload = pack.model_dump(mode="json")
    payload["shots"][0]["card_ids"].pop()
    with pytest.raises(ValidationError):
        AssetPack.model_validate(payload)
    payload = pack.model_dump(mode="json")
    payload["cards"][0]["prompts"]["natural"] = "不可绕过修订直接写入"
    with pytest.raises(ValidationError):
        AssetPack.model_validate(payload)
    with pytest.raises(ValidationError):
        _edits(pack, Edit(card_id=pack.cards[0].id), Edit(card_id=pack.cards[0].id))


def test_cli_project_options_and_source_coordinates(tmp_path: Path, fixtures_dir: Path) -> None:
    doc = read_document(fixtures_dir / "imports/station.pdf")
    store = ProjectStore(tmp_path / "library.json")
    project = store.create(
        "站台", script=doc, options=EngineOptions(style="cel_comic", seed="local")
    )
    store.create("其他项目")
    before = store.path.read_bytes()
    result = tmp_path / "result.json"
    package = tmp_path / "pack.json"
    assert (
        main(
            [
                "project",
                "--library",
                str(store.path),
                "build",
                "--id",
                project.id,
                "-o",
                str(result),
            ]
        )
        == 0
    )
    assert (
        main(
            ["pack", "build", "--library", str(store.path), "--id", project.id, "-o", str(package)]
        )
        == 0
    )
    pack = AssetPack.model_validate(read_json_object(package))
    assert pack.options == project.options and pack.locate(3).page == 2
    assert store.path.read_bytes() == before
    assert main(["pack", "check", str(package), "--result", str(result)]) == 0
    assert all(c.style == "cel_comic" for c in pack.cards)


def test_cli_pack_lifecycle(
    tmp_path: Path, fixtures_dir: Path, station: str, review: ReviewSheet
) -> None:
    source = str(fixtures_dir / "continuity.md")
    report = write_contract_atomic(
        tmp_path / "continuity.json", analyze_continuity(station, review=review)
    )
    v1, v2, template, output, diff = (
        tmp_path / file for file in ("v1.json", "v2.json", "sheet.json", "copy.md", "diff.json")
    )
    build = ["pack", "build", source, "--strict"]
    assert main([*build, "-o", str(v1)]) == 2 and not v1.exists()
    assert main([*build, "--continuity", str(report), "-o", str(v1)]) == 0
    assert main(["pack", "template", str(v1), "-o", str(template)]) == 0
    data = read_json_object(template)
    data["edits"][0].update({"natural": "围栏测试\n```\n# 非标题", "locked": True})
    template.write_text(json.dumps(data), encoding="utf-8")
    prior = v1.read_bytes()
    assert main([*build, "--previous", str(v1), "--edits", str(template), "-o", str(v2)]) == 0
    assert v1.read_bytes() == prior
    assert main(["pack", "diff", str(v1), str(v2), "-o", str(diff)]) == 0
    assert [c["card_id"] for c in read_json_object(diff)["changed"]] == ["character.c1.1"]
    delta = read_json_object(diff)["changed"][0]["prompts"]
    assert len(delta) == 1 and delta[0]["track"] == "natural"
    assert "三视图" in delta[0]["before"] and "围栏测试" in delta[0]["after"]
    assert main(["pack", "export", str(v2), "-o", str(output)]) == 0
    assert "````text\n围栏测试" in output.read_text(encoding="utf-8")
    assert main(["pack", "export", str(v2), "-o", str(output)]) == 2
    assert (
        main(
            [
                *build,
                "--previous",
                str(v2),
                "--edits",
                str(template),
                "-o",
                str(tmp_path / "v3.json"),
            ]
        )
        == 2
    )
    assert not (tmp_path / "v3.json").exists()
