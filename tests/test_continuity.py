import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre import ContinuityReport, Decision, ReviewSheet, analyze_continuity, parse_script
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object, read_script
from jiang_theatre.storage import ProjectStore


@pytest.fixture
def station(fixtures_dir: Path) -> str:
    return read_script(fixtures_dir / "continuity.md")


@pytest.fixture
def approved(fixtures_dir: Path) -> ReviewSheet:
    return ReviewSheet.model_validate(read_json_object(fixtures_dir / "continuity.review.json"))


def _review(text: str, *decisions: Decision) -> ReviewSheet:
    template = analyze_continuity(text).review.model_dump()
    return ReviewSheet.model_validate({**template, "decisions": decisions})


def _same(left: str, right: str) -> Decision:
    return Decision(left=left, right=right, decision="same")


def test_first_pass_never_confirmed_by_matching_names(station: str) -> None:
    result = analyze_continuity(station)
    assert len(result.identities) == 12 and len(result.pending) == 7
    assert not result.review.decisions
    assert all(len(group.observations) == 1 for group in result.identities)
    assert all(not group.observations[0].incoming for group in result.identities)
    pairs = {(p.left, p.right): p for p in result.pending}
    assert pairs["c1.1", "c2.1"].reason == "explicit_alias"
    assert pairs["c1.1", "c2.1"].evidence == (3, 9, 10)
    assert pairs["c1.1", "c3.1"].reason == "surname_title"
    assert pairs["c1.3", "c2.3"].reason == "same_name"
    assert not any("p12.1" in key for key in pairs)
    assert analyze_continuity(station, review=result.template()) == result
    assert result.model_dump_json() == analyze_continuity(station).model_dump_json()


def test_reviewed_identity_state_and_handoff(station: str, approved: ReviewSheet) -> None:
    report = analyze_continuity(station, review=approved)
    assert not report.pending and not report.conflicts
    groups = {i.id: i for i in report.identities}
    assert len(groups) == 6 and groups["c1.1"].names == ("林晚", "林小姐", "林总")
    assert groups["c1.3"].names == groups["c2.3"].names == ("保安",)
    first, second, third = groups["c1.1"].observations
    assert first.outgoing == second.incoming == second.outgoing == third.incoming
    assert {(f.field, f.value, f.source_line) for f in third.outgoing} == {
        ("look", "黑色风衣", 16),
        ("injury", "左手受伤", 4),
    }
    take, handoff, broken = groups["p5.1"].observations
    assert take.outgoing[0].value == "c1.1"
    assert handoff.changes[0].sender == "c1.1" and handoff.changes[0].value == "c1.2"
    assert broken.incoming == handoff.outgoing
    assert {(f.value, f.source_line) for f in broken.outgoing} == {("c1.2", 11), ("damaged", 17)}
    assert groups["p12.1"].observations[0].changes == ()
    assert report.locate(11).start == 11
    assert ContinuityReport.model_validate_json(report.model_dump_json()) == report
    assert analyze_continuity(station, review=report.template()) == report
    reversed_review = _review(station, *reversed(approved.decisions))
    assert analyze_continuity(station, review=reversed_review) == report


def test_location_variant_reuse_and_missing_locations(station: str) -> None:
    scenes = analyze_continuity(station).scenes
    assert [
        (v.location, v.time_of_day, v.weather, v.weather_line, v.variant_id) for v in scenes
    ] == [
        ("站台", "日", "晴", 2, "s1.v1"),
        ("站台", "夜", "雨", 8, "s1.v2"),
        ("站台", "日", "晴", 14, "s1.v1"),
    ]
    others = analyze_continuity("内 站台 日\n外 站台 日\n第2集\n林晚：你好。\n第3集\n保安：你好。")
    assert len({s.space_id for s in others.scenes}) == 4


@pytest.mark.parametrize(
    ("header", "place", "time"),
    [
        ("外 夜市 夜", "夜市", "夜"),
        ("外 日月潭 晨", "日月潭", "晨"),
        ("外 外滩 黄昏", "外滩", "黄昏"),
        ("外 晨光路 日", "晨光路", "日"),
    ],
)
def test_time_markers_not_inside_location_names(header: str, place: str, time: str) -> None:
    scene = parse_script(header).scenes[0]
    assert (scene.location, scene.time_of_day) == (place, time)


def test_review_rejects_transitive_conflict_and_stale_text(
    station: str, approved: ReviewSheet
) -> None:
    conflict = _review(
        station,
        _same("c1.1", "c2.1"),
        _same("c2.1", "c3.1"),
        Decision(left="c1.1", right="c3.1", decision="different"),
    )
    with pytest.raises(ValueError, match="冲突"):
        analyze_continuity(station, review=conflict)
    with pytest.raises(ValueError, match="确认表"):
        analyze_continuity(station + "\n新段落", review=approved)
    with pytest.raises(ValueError, match="不存在"):
        analyze_continuity(station, review=_review(station, _same("p5.1", "p999.1")))
    with pytest.raises(ValidationError):
        _review(station, _same("c1.1", "c2.1"), _same("c2.1", "c1.1"))
    with pytest.raises(ValidationError):
        _same("p5.1", "c1.1")
    with pytest.raises(ValidationError):
        _same("p5.1", "p5.1")
    with pytest.raises(ValidationError):
        ReviewSheet.model_validate({**approved.model_dump(), "unexpected": 1})


def test_disagreement_propagates_to_whole_group(station: str) -> None:
    review = _review(
        station, _same("c2.2", "c3.2"), Decision(left="c1.2", right="c3.2", decision="different")
    )
    result = analyze_continuity(station, review=review)
    assert not any("c1.2" in p.key for p in result.pending)
    assert len(result.template().decisions) == len(result.pending) + 2


def test_damage_repair_and_same_line_two_phones() -> None:
    source = "人物：林晚、周衍\n（林晚拿起手机，周衍拿起另一部手机。）\n（周衍摔碎手机。）\n（周衍修好手机。）"
    report = analyze_continuity(
        source, review=_review(source, _same("p2.2", "p3.1"), _same("p3.1", "p4.1"))
    )
    phones = [i for i in report.identities if i.category == "prop"]
    assert len(phones) == 2
    a = phones[0].observations[0]
    b, c, d = phones[1].observations
    assert a.span != b.span
    assert a.changes[0].value == "c1.1" and b.changes[0].value == "c1.2"
    assert c.changes[0].value == "damaged" and d.changes[0].value == "restored"
    assert d.incoming == c.outgoing and not report.conflicts


def test_appearance_and_recovery_in_silent_return() -> None:
    source = "小林：我来了。\n（小林今年28岁，穿着白衬衫，扎起马尾，化着淡妆，左手受伤。）\n第2集\n外 站台 夜\n（小林已痊愈。）"
    report = analyze_continuity(source, review=_review(source, _same("c1.1", "c2.1")))
    a, b = report.identities[0].observations
    assert a.outgoing == b.incoming
    assert {f.field: f.value for f in b.outgoing} == {
        "injury": "痊愈",
        "look": "白衬衫",
        "hair": "马尾",
        "makeup": "淡妆",
        "age": "28岁",
    }
    assert b.references[0].source_line == 5


def test_bilingual_hint_never_merges_or_removes_lines() -> None:
    s = "小林：你好。\nLIN: Hi.\n小林：再见。\nLIN: Goodbye."
    r = analyze_continuity(s)
    assert r.pending[0].reason == "bilingual" and r.pending[0].evidence == (1, 2, 3, 4)
    assert len(r.identities) == 2
    joined = analyze_continuity(s, review=_review(s, _same("c1.1", "c1.2")))
    assert len(joined.identities) == 1
    assert {
        ref.source_line for obs in joined.identities[0].observations for ref in obs.references
    } == {1, 2, 3, 4}


@pytest.mark.parametrize(
    ("actions", "code"),
    [
        ("（小林拿起手机。）\n（小陈将手机递给小林。）", "holder_mismatch"),
        ("（小林喝光药水。）\n（小林拿起药水。）", "use_after_consumption"),
    ],
)
def test_conflicts_require_identity_confirmation(actions: str, code: str) -> None:
    source = "人物：小林、小陈\n" + actions
    assert not analyze_continuity(source).conflicts
    checked = analyze_continuity(source, review=_review(source, _same("p2.1", "p3.1")))
    assert [(w.code, w.previous_line, w.source_line) for w in checked.conflicts] == [(code, 2, 3)]


def test_different_person_cannot_receive_own_prop_after_bad_merge() -> None:
    s = "人物：李明、老李\n（李明将手机交给老李。）"
    report = analyze_continuity(s, review=_review(s, _same("c1.1", "c1.2")))
    assert report.conflicts[0].code == "self_transfer"


def test_report_rejects_removed_approvals_forged_state_and_bad_coordinates(
    station: str, approved: ReviewSheet
) -> None:
    report = analyze_continuity(station, review=approved)
    data = report.model_dump(mode="json")
    data["review"]["decisions"] = []
    with pytest.raises(ValidationError):
        ContinuityReport.model_validate(data)
    data = report.model_dump(mode="json")
    data["identities"][0]["observations"][1]["incoming"] = []
    with pytest.raises(ValidationError):
        ContinuityReport.model_validate(data)
    data = report.model_dump(mode="json")
    data["scenes"][1]["weather_line"] = 4
    with pytest.raises(ValidationError):
        ContinuityReport.model_validate(data)
    with pytest.raises(ValueError):
        report.locate(0)


def test_bad_spatial_version_and_wrong_observation_id(station: str) -> None:
    report = analyze_continuity(station)
    data = report.model_dump(mode="json")
    data["scenes"][1]["variant_id"] = data["scenes"][0]["variant_id"]
    with pytest.raises(ValidationError):
        ContinuityReport.model_validate(data)
    data = report.model_dump(mode="json")
    data["identities"][0]["observations"][0]["id"] = "c99.1"
    with pytest.raises(ValidationError):
        ContinuityReport.model_validate(data)


@pytest.mark.parametrize("header", ["1-1 夜外 站台", "1-1 外夜 站台", "外 站台 雨夜"])
def test_compact_night_not_lost(header: str) -> None:
    scene = parse_script(header).scenes[0]
    assert scene.time_of_day == "夜" and scene.interior is False


def test_cli_project_review_preserves_original_and_provenance(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    script = fixtures_dir / "imports/station.srt"
    doc = read_document(script)
    store = ProjectStore(tmp_path / "library.json")
    selected = store.create("旧站台", script=doc)
    store.create("当前项目")
    before = store.path.read_bytes()
    template = tmp_path / "template.json"
    assert main(["continuity", str(script), "--template", "-o", str(template)]) == 0
    report_path = tmp_path / "report.json"
    args = [
        "continuity",
        "--library",
        str(store.path),
        "--id",
        selected.id,
        "--review",
        str(template),
        "-o",
        str(report_path),
    ]
    assert main(args) == 0 and main(args) == 2
    assert store.path.read_bytes() == before
    report = ContinuityReport.model_validate(read_json_object(report_path))
    assert report.locate(2).start_ms == 1200
    altered = tmp_path / "modified.srt"
    altered.write_text(
        script.read_text(encoding="utf-8").replace("01,200", "01,500"), encoding="utf-8"
    )
    output = tmp_path / "out.json"
    assert main(["continuity", str(altered), "--review", str(template), "-o", str(output)]) == 2
    assert not output.exists()


def test_cli_review_pending_and_invalid_edits(tmp_path: Path, fixtures_dir: Path) -> None:
    template = tmp_path / "sheet.json"
    cmd = ["continuity", str(fixtures_dir / "continuity.md")]
    assert main([*cmd, "--template", "-o", str(template)]) == 0
    doc = read_json_object(template)
    assert len(doc["decisions"]) == 7 and all(d["decision"] == "pending" for d in doc["decisions"])
    doc["decisions"][0]["decision"] = "same"
    template.write_text(json.dumps(doc), encoding="utf-8")
    output = tmp_path / "report.json"
    assert main([*cmd, "--review", str(template), "-o", str(output)]) == 0
    result = ContinuityReport.model_validate(read_json_object(output))
    assert len(result.review.decisions) == 1 and len(result.pending) == 6
    doc["decisions"][1]["decision"] = "yes"
    template.write_text(json.dumps(doc), encoding="utf-8")
    assert main([*cmd, "--review", str(template), "-o", str(tmp_path / "invalid.json")]) == 2
    assert not (tmp_path / "invalid.json").exists()
