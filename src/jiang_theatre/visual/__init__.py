"""4E. Replaceable visual references for an unchanged cut."""

from jiang_theatre.visual.contracts import (
    StyleBinding,
    StyleEdit,
    StyleFrame,
    StyleIssue,
    StyleNote,
    StyleOptions,
    StyleRevision,
    StyleTrack,
)
from jiang_theatre.visual.evidence import StyleCue, extract_visual_cues
from jiang_theatre.visual.palette import style_palette_svg
from jiang_theatre.visual.plan import StylePlan, build_style_plan
from jiang_theatre.visual.profiles import PRESETS, StyleProfile, preset
from jiang_theatre.visual.report import (
    style_diff_markdown,
    style_group_payload,
    style_markdown,
    style_trace,
)

__all__ = [
    "style_palette_svg",
    "StyleEdit",
    "StyleFrame",
    "StyleOptions",
    "StyleIssue",
    "StyleTrack",
    "StyleNote",
    "StyleRevision",
    "StyleBinding",
    "StyleCue",
    "extract_visual_cues",
    "StyleProfile",
    "PRESETS",
    "preset",
    "StylePlan",
    "build_style_plan",
    "style_markdown",
    "style_trace",
    "style_group_payload",
    "style_diff_markdown",
]
