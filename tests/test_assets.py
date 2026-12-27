from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre import AssetIndex, extract_assets, generate, parse_script
from jiang_theatre.cli import main
from jiang_theatre.security import read_json_object
from jiang_theatre.storage import ProjectStore


def test_asset_evidence_links_to_the_same_source_and_shots(fixtures_dir: Path) -> None:
    source = (fixtures_dir / "traceability.md").read_text(encoding="utf-8")
    result = generate(source)
    assets = extract_assets(source)
    assert assets == extract_assets("\ufeff" + source.replace("\n", "\r\n"))
    assert assets.source_sha256 == result.parse.source_sha256 == result.storyboard.source_sha256
    assert [s.source_line for s in assets.scenes] == [5, 14]
    assert [s.time_of_day for s in assets.scenes] == ["黄昏", "夜"]
    people = {p.name: p.references for p in assets.characters}
    assert set(people) == {c.name for c in result.parse.characters}
    assert [(r.basis, r.source_line) for r in people["小陈"]] == [
        ("cast", 6),
        ("speaker", 11),
        ("speaker", 15),
    ]
    assert people["阿宁"][0].line_id is None
    assert [p.name for p in assets.props] == ["车钥匙", "手机"]
    assert [(r.basis, r.source_line) for r in assets.props[0].references] == [
        ("dialogue", 7),
        ("action", 12),
    ]
    lines = {
        line.line_id: (s.episode, s.number, line.source_line)
        for s in result.parse.scenes
        for line in s.lines
    }
    covered = {i for seg in result.storyboard.segments for shot in seg.shots for i in shot.line_ids}
    for candidate in (*assets.characters, *assets.props):
        for ref in candidate.references:
            if ref.line_id is not None:
                assert lines[ref.line_id] == (ref.episode, ref.scene, ref.source_line)
                assert ref.line_id in covered


def test_longest_match_and_distinct_evidence_types() -> None:
    source = "甲（摘下眼镜）：手机，手机。\n（放下智能手机和笔记本电脑。）\n乙：dna报告和DNA报告。"
    assets = extract_assets(source)
    assert {p.name: [r.basis for r in p.references] for p in assets.props} == {
        "手机": ["dialogue"],
        "眼镜": ["direction"],
        "智能手机": ["action"],
        "笔记本电脑": ["action"],
        "DNA报告": ["dialogue"],
    }
    assert assets == AssetIndex.model_validate_json(assets.model_dump_json())


def test_english_terms_only_match_whole_words(fixtures_dir: Path) -> None:
    text = (fixtures_dir / "english.txt").read_text(encoding="utf-8")
    assets = extract_assets(text + "\n(A monkey is staring at the keyboard.)\n")
    assert [(p.name, [r.source_line for r in p.references]) for p in assets.props] == [("key", [5])]
    assert parse_script(text).dialogues[1].voice == "vo"


@pytest.mark.parametrize(
    "patch",
    [
        {"episode": 2},
        {"scene": 99},
        {"source_line": 4},
        {"source_line": 1},
        {"basis": "speaker"},
        {"basis": "cast"},
        {"line_id": None},
        {"line_id": True},
        {"line_id": 300},
        {"source_line": "3"},
        {"unexpected": "x"},
    ],
)
def test_contract_rejects_inconsistent_evidence(patch: dict[str, object]) -> None:
    payload = extract_assets(
        "第1集\n内 客厅 日\n小林：手机。\n外 车站 夜\n小林：走吧。\n"
    ).model_dump(mode="json")
    payload["props"][0]["references"][0].update(patch)
    with pytest.raises(ValidationError):
        AssetIndex.model_validate(payload)


def test_contract_rejects_duplicate_items_and_refs() -> None:
    assets = extract_assets("甲：钥匙。")
    for key in ("characters", "scenes", "props"):
        payload = assets.model_dump(mode="json")
        payload[key] *= 2
        with pytest.raises(ValidationError):
            AssetIndex.model_validate(payload)
    payload = assets.model_dump(mode="json")
    payload["characters"][0]["references"] *= 2
    with pytest.raises(ValidationError):
        AssetIndex.model_validate(payload)


def test_cli_file_and_library_are_equivalent_and_read_only(
    tmp_path: Path, fixtures_dir: Path, rain_script: str
) -> None:
    source = fixtures_dir / "rain_night.txt"
    direct = tmp_path / "assets.json"
    via_project = tmp_path / "via-project.json"
    store = ProjectStore(tmp_path / "library.json")
    first = store.create("雨夜", script=rain_script)
    store.create("空项目")
    before = store.path.read_bytes()
    assert main(["assets", str(source), "-o", str(direct)]) == 0
    cmd = ["assets", "--library", str(store.path), "-o", str(via_project)]
    assert main(cmd) == 2
    assert not via_project.exists()
    assert main([*cmd, "--id", first.id]) == 0
    assert main([*cmd, "--id", first.id]) == 2
    assert (
        main(["assets", str(source), "--id", first.id, "-o", str(tmp_path / "invalid.json")]) == 2
    )
    assert store.path.read_bytes() == before
    assert direct.read_bytes() == via_project.read_bytes()
    index = AssetIndex.model_validate(read_json_object(direct))
    assert (len(index.characters), len(index.scenes), len(index.props)) == (4, 3, 4)
    assert {item.name: [ref.source_line for ref in item.references] for item in index.props} == {
        "离婚协议": [3],
        "手机": [14],
        "眼镜": [17, 21],
        "DNA报告": [18, 19],
    }
    assert "签了它" not in direct.read_text(encoding="utf-8")
