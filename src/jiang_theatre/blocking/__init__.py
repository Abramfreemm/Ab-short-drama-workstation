"""Offline stage blocking and geometry for the 3C shot plan."""

from jiang_theatre.blocking.contracts import (
    ActorMark,
    BlockingOptions,
    CameraMark,
    Performer,
    PropMark,
    Rig,
    StageFrame,
    StageIssue,
)
from jiang_theatre.blocking.diagram import blocking_svg
from jiang_theatre.blocking.events import StageEvent, scan_events
from jiang_theatre.blocking.geometry import (
    Point,
    axis_path,
    bearing,
    collision,
    place_camera,
    screen_order,
    side,
)
from jiang_theatre.blocking.plan import BlockingPlan, build_blocking_plan
from jiang_theatre.blocking.report import blocking_markdown

__all__ = [
    "ActorMark",
    "BlockingOptions",
    "BlockingPlan",
    "CameraMark",
    "Performer",
    "Point",
    "PropMark",
    "Rig",
    "StageEvent",
    "StageFrame",
    "StageIssue",
    "axis_path",
    "bearing",
    "blocking_markdown",
    "blocking_svg",
    "build_blocking_plan",
    "collision",
    "place_camera",
    "scan_events",
    "screen_order",
    "side",
]
