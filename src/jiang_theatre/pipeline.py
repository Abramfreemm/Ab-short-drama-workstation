"""Application use case: screenplay text to a versioned, deterministic result."""

from jiang_theatre.models import EngineOptions, PipelineResult
from jiang_theatre.parser import parse_script
from jiang_theatre.provenance import SourceMap
from jiang_theatre.storyboard import generate_storyboard


def generate(
    text: str, options: EngineOptions | None = None, *, source_map: SourceMap | None = None
) -> PipelineResult:
    parse = parse_script(text, source_map=source_map)
    storyboard = generate_storyboard(parse, options)
    return PipelineResult(parse=parse, storyboard=storyboard)
