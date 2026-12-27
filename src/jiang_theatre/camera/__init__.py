"""Shot grammar on top of a validated 3B clock, with optional read-only card evidence."""

from jiang_theatre.camera.contracts import CameraChange, CameraOptions, CameraShot, Focus
from jiang_theatre.camera.cues import VisualCue, scan_cues
from jiang_theatre.camera.plan import CameraPlan, build_camera_plan, compare_camera_plans
from jiang_theatre.camera.references import reference_index, verify_pack
from jiang_theatre.camera.report import camera_diff_markdown, camera_markdown

__all__ = [
    "CameraChange",
    "CameraOptions",
    "CameraPlan",
    "CameraShot",
    "Focus",
    "VisualCue",
    "build_camera_plan",
    "camera_diff_markdown",
    "camera_markdown",
    "compare_camera_plans",
    "reference_index",
    "scan_cues",
    "verify_pack",
]
