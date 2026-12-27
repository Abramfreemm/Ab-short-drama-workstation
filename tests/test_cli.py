import json
from pathlib import Path

from jiang_theatre.cli import main
from jiang_theatre.security import read_result


def test_build_and_validate_round_trip(tmp_path: Path, rain_script: str) -> None:
    source = tmp_path / "script.txt"
    source.write_text(rain_script, encoding="utf-8")
    destination = tmp_path / "result.json"
    assert main(["build", str(source), "-o", str(destination)]) == 0
    assert main(["validate", str(destination)]) == 0
    envelope = read_result(destination)
    assert len(envelope.result.parse.episodes) == 2
    assert envelope.result.storyboard.total_shots > 0


def test_batch_processes_external_corpus(tmp_path: Path, fixtures_dir: Path) -> None:
    output = tmp_path / "corpus"
    assert main(["batch", str(fixtures_dir), str(output), "--pattern", "*.txt"]) == 0
    results = sorted(output.glob("*.json"))
    assert len(results) == 3
    for result in results:
        assert read_result(result).kind == "jiang-theatre-result"


def test_schema_generation_matches_committed_contracts(tmp_path: Path) -> None:
    assert main(["schemas", "--out", str(tmp_path)]) == 0
    generated = sorted(tmp_path.glob("*.schema.json"))
    committed = sorted((Path(__file__).parents[1] / "schemas").glob("*.schema.json"))
    assert [path.name for path in generated] == [path.name for path in committed]
    for new, old in zip(generated, committed, strict=True):
        assert json.loads(new.read_text(encoding="utf-8")) == json.loads(
            old.read_text(encoding="utf-8")
        )


def test_bad_input_format_returns_clean_cli_error(tmp_path: Path) -> None:
    source = tmp_path / "script.doc"
    source.write_bytes(b"unsupported")
    assert main(["build", str(source), "-o", str(tmp_path / "out.json")]) == 2
    assert not (tmp_path / "out.json").exists()
