"""Scene-local staging proposals, grounded events and independently checkable geometry."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from jiang_theatre.asset_pack.contracts import CardId
from jiang_theatre.blocking.events import StageEvent
from jiang_theatre.blocking.geometry import Point
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Millis, Positive
from jiang_theatre.timing.contracts import Offset

Label = Annotated[str, Field(min_length=1, max_length=160, pattern=r"\S")]
Degrees = Annotated[int, Field(strict=True, ge=0, lt=360)]
Pose = Literal["站立", "坐姿", "跪姿", "躺姿", "蹲姿", "未说明"]
Axis = tuple[Label, Label]


class ActorMark(ContractModel):
    scene: Positive
    name: Label
    point: Point


class CameraMark(ContractModel):
    shot_id: Positive
    start: Point
    end: Point | None = None


class BlockingOptions(ContractModel):
    """Pins change proposed coordinates, never the source, clock, cut points or cast."""

    preferred_side: int = Field(default=-1, strict=True, ge=-1, le=1)
    clearance: int = Field(default=65, strict=True, ge=1, le=200)
    actors: tuple[ActorMark, ...] = ()
    cameras: tuple[CameraMark, ...] = ()

    @model_validator(mode="after")
    def unique_marks(self) -> Self:
        if self.preferred_side == 0:
            raise ValueError("轴侧应为 -1 或 1")
        if len({(m.scene, m.name) for m in self.actors}) != len(self.actors):
            raise ValueError("同一场的人物起始点不能重复")
        if len({m.shot_id for m in self.cameras}) != len(self.cameras):
            raise ValueError("同一摄影镜的机位不能重复")
        return self


class CastLine(ContractModel):
    scene: Positive
    source_line: Positive
    names: tuple[Label, ...] = Field(min_length=1)


class PathPoint(ContractModel):
    event: Positive
    point: Point


class Performer(ContractModel):
    name: Label
    card_id: CardId | None = None
    basis: Literal["speaker", "action", "entrance", "handoff", "carry"]
    first_line: Positive
    placement: Literal["layout", "proposal", "inherited"]
    start: Point
    end: Point
    via: tuple[PathPoint, ...] = ()
    pose_in: Pose
    pose: Pose
    facing: Degrees | None = None
    gaze: Label | None = None
    gaze_point: Point | None = None
    gaze_angle: Degrees | None = None
    gaze_basis: Literal["none", "explicit", "dialogue", "inherited"] = "none"
    leaving: StrictBool = False
    framing: Literal["primary", "partner", "off"]

    @model_validator(mode="after")
    def path(self) -> Self:
        if (self.via[-1].point if self.via else self.start) != self.end:
            raise ValueError("动线终点与人物落点不符")
        if self.gaze_point is not None and not self.gaze:
            raise ValueError("视线坐标没有目标")
        if (self.gaze is None) != (self.gaze_basis == "none"):
            raise ValueError("视线与来源不一致")
        return self


class PropMark(ContractModel):
    name: Label
    card_id: CardId | None = None
    holder: Label | None = None
    anchor: Label | None = None
    point: Point | None = None
    condition: Literal["unknown", "damaged"] = "unknown"
    source_line: Positive

    @model_validator(mode="after")
    def check_holder(self) -> Self:
        if self.holder and self.anchor:
            raise ValueError("道具不能同时在手上和台面上")
        return self


class Rig(ContractModel):
    source: Literal["layout", "proposal"]
    start: Point
    end: Point
    aim_start: Point
    aim_end: Point
    heading_start: Degrees | None = None
    heading_end: Degrees | None = None
    axis: Axis | None = None
    side_start: int = Field(strict=True, ge=-1, le=1)
    side_end: int = Field(strict=True, ge=-1, le=1)
    path: Literal["clear", "cross", "touch", "degenerate", "none"]
    order_start: tuple[Label, ...]
    order_end: tuple[Label, ...]


IssueCode = Literal[
    "unknown_actor",
    "missing_entry",
    "duplicate_entry",
    "missing_partner",
    "missing_target",
    "unresolved_move",
    "position_conflict",
    "prop_alias",
    "handoff_reach",
    "ambiguous_prop",
    "holder_mismatch",
    "overlap",
    "path_collision",
    "axis_cross",
    "axis_touch",
    "axis_degenerate",
    "screen_flip",
    "camera_on_actor",
    "camera_no_aim",
    "motion_mismatch",
    "pose_transition",
    "shoulder_conflict",
    "pov_unresolved",
    "arc_approximation",
    "missing_prop",
    "gaze_conflict",
    "unresolved_prop",
    "remote_focus",
]


class StageIssue(ContractModel):
    code: IssueCode
    severity: Literal["warning", "error"]
    subjects: tuple[Label, ...] = ()


class StageFrame(ContractModel):
    """One fragment, not one shot. Its C and T IDs point at unmodified parent objects."""

    episode: Positive
    scene: Positive
    segment_id: Positive
    shot_id: Positive
    timing_id: Positive
    line_id: Positive
    source_line: Positive
    part: Positive
    span: tuple[Offset, Positive]
    start_ms: Millis
    end_ms: Positive
    actors: tuple[Performer, ...]
    props: tuple[PropMark, ...]
    events: tuple[StageEvent, ...]
    rig: Rig
    issues: tuple[StageIssue, ...]

    @model_validator(mode="after")
    def check_frame(self) -> Self:
        names = {a.name for a in self.actors}
        if len(names) != len(self.actors) or self.start_ms >= self.end_ms:
            raise ValueError("人物重名或时间范围无效")
        if any(
            len(order) != len(names) or set(order) != names
            for order in (self.rig.order_start, self.rig.order_end)
        ):
            raise ValueError("画面投影未覆盖在场人物")
        if self.rig.axis and (len(set(self.rig.axis)) != 2 or not set(self.rig.axis) <= names):
            raise ValueError("对话轴需要两个不同的在场人物")
        if any(p.holder and p.holder not in names for p in self.props):
            raise ValueError("道具持有人不在本片")
        if len(set(self.issues)) != len(self.issues):
            raise ValueError("同一诊断重复出现")
        return self
