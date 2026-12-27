"""4B. Offline dramatic signal curves and guarded, camera-independent image looks."""

from jiang_theatre.grading.contracts import (
    GradeEdit,
    GradeFrame,
    GradeIssue,
    GradeOptions,
    GradePoint,
    GradeScene,
    GradeTrack,
)
from jiang_theatre.grading.diagram import grade_svg
from jiang_theatre.grading.plan import GradePlan, build_grade_plan
from jiang_theatre.grading.report import (
    grade_diff_markdown,
    grade_group_payload,
    grade_markdown,
    grade_trace,
)
from jiang_theatre.grading.signals import BASE, Axes, Cue, Signal, extract_signals

__all__ = [
    "Axes",
    "BASE",
    "Cue",
    "GradeEdit",
    "GradeFrame",
    "GradeIssue",
    "GradeOptions",
    "GradePlan",
    "GradePoint",
    "GradeScene",
    "GradeTrack",
    "Signal",
    "build_grade_plan",
    "extract_signals",
    "grade_diff_markdown",
    "grade_group_payload",
    "grade_markdown",
    "grade_svg",
    "grade_trace",
]
