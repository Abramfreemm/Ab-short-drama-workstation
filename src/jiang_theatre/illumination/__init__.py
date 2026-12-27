"""4A. Evidence, world lighting, camera projection and offline handoffs."""

from jiang_theatre.illumination.contracts import (
    Emitter,
    FrameLighting,
    LightIssue,
    LightOptions,
    LightState,
    LightView,
    PersonLight,
    SceneLightEdit,
    SceneLighting,
)
from jiang_theatre.illumination.diagram import lighting_svg
from jiang_theatre.illumination.evidence import Evidence, SourceKind, extract_evidence
from jiang_theatre.illumination.geometry import LightPlacement, LightProjection, project_light
from jiang_theatre.illumination.plan import LightingPlan, LightingTrack, build_lighting_plan
from jiang_theatre.illumination.report import (
    light_diff_markdown,
    lighting_group_payload,
    lighting_markdown,
    lighting_trace,
)

__all__ = [
    "Emitter",
    "Evidence",
    "FrameLighting",
    "LightIssue",
    "LightOptions",
    "LightPlacement",
    "LightProjection",
    "LightState",
    "LightView",
    "LightingPlan",
    "LightingTrack",
    "PersonLight",
    "SceneLightEdit",
    "SceneLighting",
    "SourceKind",
    "build_lighting_plan",
    "extract_evidence",
    "light_diff_markdown",
    "lighting_group_payload",
    "lighting_markdown",
    "lighting_svg",
    "lighting_trace",
    "project_light",
]
