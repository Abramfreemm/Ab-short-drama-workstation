from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from jiang_theatre.pipeline import generate


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.text(alphabet=st.characters(blacklist_categories=("Cc", "Cs")), max_size=300))
def test_arbitrary_unicode_text_never_crashes_engine(text: str) -> None:
    result = generate(text)
    assert result.parse.source_sha256 == result.storyboard.source_sha256
    source_ids = {line.line_id for scene in result.parse.scenes for line in scene.lines}
    output_ids = {line_id for segment in result.storyboard.segments for line_id in segment.line_ids}
    assert output_ids == source_ids
