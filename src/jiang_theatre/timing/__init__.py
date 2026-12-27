"""Offline, verifiable 3B timing. No changes to the existing storyboard generator."""

from jiang_theatre.timing.contracts import (
    EpisodeTarget,
    ShotTrace,
    TimedEpisode,
    TimedPiece,
    TimedSegment,
    TimedShot,
    TimingOptions,
)
from jiang_theatre.timing.meter import Estimate, measure
from jiang_theatre.timing.plan import TimingPlan, build_timing_plan
from jiang_theatre.timing.report import timing_markdown

__all__ = [
    "EpisodeTarget",
    "Estimate",
    "ShotTrace",
    "TimedEpisode",
    "TimedPiece",
    "TimedSegment",
    "TimedShot",
    "TimingOptions",
    "TimingPlan",
    "build_timing_plan",
    "measure",
    "timing_markdown",
]
