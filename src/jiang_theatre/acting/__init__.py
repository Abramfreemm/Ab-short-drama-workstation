"""4C. Actor-specific, optional performance beats for the approved cut."""

from jiang_theatre.acting.contracts import (
    ActingEdit,
    ActingFrame,
    ActingIssue,
    ActingMark,
    ActingOptions,
    ActingTrack,
)
from jiang_theatre.acting.evidence import ActingCue, extract_acting_cues
from jiang_theatre.acting.plan import ActingPlan, build_acting_plan
from jiang_theatre.acting.report import (
    acting_diff_markdown,
    acting_group_payload,
    acting_markdown,
    acting_trace,
)

__all__ = [
    "ActingCue",
    "ActingEdit",
    "ActingFrame",
    "ActingIssue",
    "ActingMark",
    "ActingOptions",
    "ActingPlan",
    "ActingTrack",
    "acting_diff_markdown",
    "acting_group_payload",
    "acting_markdown",
    "acting_trace",
    "build_acting_plan",
    "extract_acting_cues",
]
