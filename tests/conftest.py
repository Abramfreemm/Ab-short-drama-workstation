from pathlib import Path

import pytest


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"


@pytest.fixture
def rain_script(fixtures_dir: Path) -> str:
    return (fixtures_dir / "rain_night.txt").read_text(encoding="utf-8")
