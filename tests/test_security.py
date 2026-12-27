import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre.pipeline import generate
from jiang_theatre.security import (
    InputSecurityError,
    inspect_json_payload,
    read_result,
    read_script,
    result_envelope,
    safe_output_path,
    validate_script_text,
    write_json_atomic,
)


def test_control_characters_and_non_string_input_are_rejected() -> None:
    with pytest.raises(InputSecurityError):
        validate_script_text("第1集\x00\n甲：你好")
    with pytest.raises(TypeError):
        validate_script_text(None)  # type: ignore[arg-type]


def test_unknown_and_binary_file_suffixes_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "script.doc"
    source.write_bytes(b"not a supported plain-text screenplay")
    with pytest.raises(InputSecurityError):
        read_script(source)


def test_invalid_utf8_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "script.txt"
    source.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(InputSecurityError):
        read_script(source)


def test_batch_output_cannot_escape_root(tmp_path: Path) -> None:
    with pytest.raises(InputSecurityError):
        safe_output_path(tmp_path, "../outside.json")
    with pytest.raises(InputSecurityError):
        safe_output_path(tmp_path, tmp_path / "absolute.json")


def test_secret_fields_and_duplicate_json_keys_are_rejected(
    tmp_path: Path, rain_script: str
) -> None:
    with pytest.raises(InputSecurityError):
        inspect_json_payload({"result": {}, "api_key": "never-export"})
    envelope = result_envelope(generate(rain_script))
    destination = write_json_atomic(tmp_path / "result.json", envelope)
    payload = json.loads(destination.read_text(encoding="utf-8"))
    payload["access_token"] = "never-export"
    destination.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(InputSecurityError):
        read_result(destination)


def test_round_trip_and_unknown_fields(tmp_path: Path, rain_script: str) -> None:
    envelope = result_envelope(generate(rain_script))
    destination = write_json_atomic(tmp_path / "result.json", envelope)
    assert read_result(destination) == envelope

    payload = json.loads(destination.read_text(encoding="utf-8"))
    payload["unexpected"] = True
    destination.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValidationError):
        read_result(destination)


def test_no_overwrite_by_default(tmp_path: Path, rain_script: str) -> None:
    envelope = result_envelope(generate(rain_script))
    destination = write_json_atomic(tmp_path / "result.json", envelope)
    with pytest.raises(FileExistsError):
        write_json_atomic(destination, envelope)
