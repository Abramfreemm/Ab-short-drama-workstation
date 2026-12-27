"""Project a world-space light onto the same floor and camera axes as blocking.

Azimuth locates the source *from* the target (+x = 0°, +y = 90°). The incident
ray and the ground shadow run the other way. Elevation changes neither horizontal
bearing: only 90° removes the horizontal component altogether. These are direction
cues, not shadow lengths, photometry or an estimate of the height of a fixture.
"""

from __future__ import annotations

from math import atan2, cos, degrees, radians, sin
from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from jiang_theatre.blocking.contracts import Degrees
from jiang_theatre.blocking.geometry import Point, bearing
from jiang_theatre.models import ContractModel

_Side = Literal["画左", "画右", "居中", "顶光", "未知"]
_Relation = Literal["顺光", "前侧光", "侧光", "侧逆光", "逆光", "顶光", "未知"]
_BANDS: tuple[_Relation, ...] = ("顺光", "前侧光", "侧光", "侧逆光", "逆光")
_Vector = tuple[float, float]


class LightPlacement(ContractModel):
    """Either a distant direction or a fixed floor mark; never a screen side."""

    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    azimuth: Degrees | None = None
    point: Point | None = None
    elevation: int = Field(default=40, strict=True, ge=0, le=90)

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if (self.azimuth is None) == (self.point is None):
            raise ValueError("光源方位角与灯位坐标必须且只能指定一项")
        return self


class LightProjection(ContractModel):
    """Camera-relative labels, opposing floor bearings and a camera-independent face cue."""

    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    side: _Side
    relation: _Relation
    world_azimuth: Degrees | None = None
    shadow_azimuth: Degrees | None = None
    face_relation: _Relation = "未知"

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.world_azimuth is None:
            if (
                self.shadow_azimuth is not None
                or (self.side, self.relation) not in (("未知", "未知"), ("顶光", "顶光"))
                or self.face_relation not in ("未知", self.relation)
            ):
                raise ValueError("正顶或无水平方位时不能指定水平光影方向")
        elif self.shadow_azimuth != (self.world_azimuth + 180) % 360:
            raise ValueError("投影方位应与光源方位相反")
        elif (
            "顶光" in (self.side, self.relation, self.face_relation)
            or (self.side == "未知") != (self.relation == "未知")
            or (self.side == "居中" and self.relation not in ("顺光", "逆光"))
        ):
            raise ValueError("画面光位与受光关系不符")
        return self


def _ray(azimuth: int) -> _Vector:
    """Incoming unit vector, opposite the direction towards a source or viewer."""
    angle = radians(azimuth)
    return -cos(angle), -sin(angle)


def _relative(view: _Vector, ray: _Vector) -> tuple[_Side, _Relation]:
    dx, dy = view
    if not (dx or dy):
        return "未知", "未知"
    rx, ry = ray
    # Source offset (-rx, -ry) dotted with screen_order's right axis (dy, -dx).
    right = dx * ry - dy * rx
    forward = dx * rx + dy * ry
    # Point marks give exact integer products. Reject only trig noise at axial
    # alignments of unit vectors (well below one mark even on the longest view).
    side: _Side = "居中" if abs(right) < 1e-9 else ("画右" if right > 0 else "画左")
    # Nearest 45° sector; ties at 22.5°, 67.5°, 112.5°, 157.5° go towards backlight.
    angle = degrees(atan2(abs(right), forward))
    return side, _BANDS[int((angle + 22.5) // 45)]


def project_light(
    placement: LightPlacement,
    camera: Point,
    aim: Point,
    *,
    subject: Point | None = None,
    facing: int | None = None,
) -> LightProjection:
    """Sample at subject (default aim) without re-aiming the camera at a moving actor.

    A collapsed camera axis loses only camera labels. A coincident point lamp has
    no horizontal direction; explicit overhead light takes precedence in either case.
    Facing is the actor's outward normal, not an inferred look towards the camera.
    """
    if facing is not None and (type(facing) is not int or not 0 <= facing < 360):
        raise ValueError("人物朝向必须为 0 至 359 的整数")
    if placement.elevation == 90:
        return LightProjection(
            side="顶光", relation="顶光", face_relation="顶光" if facing is not None else "未知"
        )

    target = aim if subject is None else subject
    source = placement.point
    world = bearing(target, source) if source is not None else placement.azimuth
    if world is None:
        return LightProjection(side="未知", relation="未知")
    # Use raw coordinates for projection: a rounded bearing can hide a side change.
    ray: _Vector = (target.x - source.x, target.y - source.y) if source is not None else _ray(world)

    side, relation = _relative((aim.x - camera.x, aim.y - camera.y), ray)
    return LightProjection(
        side=side,
        relation=relation,
        world_azimuth=world,
        shadow_azimuth=(world + 180) % 360,
        face_relation=_relative(_ray(facing), ray)[1] if facing is not None else "未知",
    )
