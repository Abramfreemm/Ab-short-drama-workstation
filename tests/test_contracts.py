import pytest
from pydantic import ValidationError

from jiang_theatre.models import EngineOptions
from jiang_theatre.pipeline import generate


def test_options_reject_unknown_fields_and_invalid_ranges() -> None:
    with pytest.raises(ValidationError):
        EngineOptions.model_validate({"aspect": "9:16", "api_key": "must-not-survive"})
    with pytest.raises(ValidationError):
        EngineOptions(segment_seconds=2)
    with pytest.raises(ValidationError):
        EngineOptions(max_dialogue_chars=1)


def test_result_has_no_wall_clock_or_secret_fields(rain_script: str) -> None:
    result = generate(rain_script)
    payload = result.model_dump(mode="json")
    assert "at" not in payload["storyboard"]
    assert "created_at" not in payload
    assert "cfg" not in payload
    assert payload["schema_version"] == "1.0"
