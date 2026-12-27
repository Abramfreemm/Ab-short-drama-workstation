"""Evaluate the camera and 180-degree line against scene-local actor paths."""

from __future__ import annotations

from itertools import combinations, pairwise
from typing import Literal

from jiang_theatre.blocking.contracts import Axis, BlockingOptions, CameraMark, Performer, Rig
from jiang_theatre.blocking.geometry import (
    Point,
    axis_path,
    bearing,
    collision,
    offset,
    place_camera,
    screen_order,
    side,
)
from jiang_theatre.blocking.space import CENTRE, hand_target, lerp, mean
from jiang_theatre.blocking.state import Stage
from jiang_theatre.camera import CameraShot

PathStatus = Literal["clear", "touch", "cross", "degenerate", "none"]
_RANK = {"none": 0, "clear": 1, "touch": 2, "cross": 3, "degenerate": 4}


def _knots(actors: tuple[Performer, ...]) -> list[dict[str, Point]]:
    """Each actor visits their own ordered waypoints; same-index legs run together."""
    paths = {a.name: [a.start, *(node.point for node in a.via)] for a in actors}
    steps = max(1, max((len(v) - 1 for v in paths.values()), default=0))
    return [
        {name: path[min(i, len(path) - 1)] for name, path in paths.items()}
        for i in range(steps + 1)
    ]


def _aim(
    stage: Stage, shot: CameraShot, points: dict[str, Point], *, initial: bool = False
) -> Point:
    focus = shot.focus
    name = stage.name(focus.label)
    if focus.role == "prop":
        prop = stage.previous_props.get(focus.label) if initial else None
        prop = prop or stage.props.get(focus.label)
        if prop and prop.holder in points and prop.holder is not None:
            if shot.angle == "主观" and stage.people[prop.holder].gaze == focus.label:
                # An object in the observer's own hands has a depth offset, even
                # though the actor and holder share a single floor mark.
                return hand_target(points[prop.holder])
            return points[prop.holder]
        if prop and prop.point:
            return prop.point
        stage.issues.add("missing_prop", focus.label)
    if focus.role == "pair" and focus.partner and name in points:
        other = points.get(stage.name(focus.partner))
        if other:
            return mean((points[name], other))
    if focus.role in ("actor", "speaker", "pair", "listener"):
        if name in points:
            return points[name]
        stage.issues.add("remote_focus", name)
    if focus.role == "detail" and shot.speaker and stage.name(shot.speaker) in points:
        return points[stage.name(shot.speaker)]
    return mean(points.values()) if points else CENTRE


def _pair(axis: Axis | None, points: dict[str, Point]) -> tuple[Point, Point] | None:
    return (points[axis[0]], points[axis[1]]) if axis else None


def _toward(start: Point, aim: Point, move: str) -> Point:
    dx, dy = aim.x - start.x, aim.y - start.y
    scale = max(1, abs(dx), abs(dy))
    if move in ("缓推", "后拉"):
        length = min(65, scale // 3) if move == "缓推" else -65
        return offset(start, dx * length // scale, dy * length // scale)
    if move in ("横移", "小弧环绕"):
        return offset(start, dy * 75 // scale, -dx * 75 // scale)
    return start


def _route_clear(
    knots: list[dict[str, Point]],
    axis: Axis | None,
    preferred: int,
    c0: Point,
    c1: Point,
    aim0: Point,
    aim1: Point,
) -> bool:
    if c0 == aim0 or c1 == aim1:
        return False
    legs = len(knots) - 1
    for i, (left, right) in enumerate(pairwise(knots)):
        start = lerp(c0, c1, i, legs)
        end = lerp(c0, c1, i + 1, legs)
        if axis:
            a, b = axis
            if (
                side(left[a], left[b], start) != preferred
                or axis_path(left[a], left[b], start, right[a], right[b], end) != "clear"
            ):
                return False
        if any(collision(left[name], right[name], start, end, 25) for name in left):
            return False
    if axis:
        a, b = axis
        for pts, cam, aim in ((knots[0], c0, aim0), (knots[-1], c1, aim1)):
            dx = pts[b].x - pts[a].x
            dy = pts[b].y - pts[a].y
            projection = dx * (aim.y - cam.y) - dy * (aim.x - cam.x)
            if projection * preferred >= 0:
                return False
    return True


class CameraTrack:
    """Keep one camera path per C shot, also across a held shot's T boundaries."""

    def __init__(self, options: BlockingOptions, marks: dict[int, CameraMark]) -> None:
        self.options = options
        self.marks = marks
        self.previous: Rig | None = None
        self.last_id = 0
        self.origin = CENTRE
        self.destination = CENTRE
        self.sides: dict[Axis, int] = {}
        self.orders: dict[Axis, tuple[str, ...]] = {}

    def _camera(
        self,
        stage: Stage,
        shot: CameraShot,
        points: dict[str, Point],
        a0: Point,
        a1: Point,
        observer: str | None,
        t0: int,
        t1: int,
    ) -> tuple[Point, Point]:
        move = shot.movement
        pin = self.marks.get(shot.shot_id)
        if shot.shot_id != self.last_id:
            self.last_id = shot.shot_id
            shoulder = (
                points.get(stage.name(shot.focus.partner))
                if shot.angle == "过肩" and shot.focus.partner
                else None
            )
            preferred = (
                self.sides.get(stage.axis, self.options.preferred_side)
                if stage.axis
                else self.options.preferred_side
            )
            self.origin = (
                pin.start
                if pin
                else place_camera(
                    a0,
                    angle=shot.angle,
                    size=shot.size,
                    axis=_pair(stage.axis, points),
                    preferred=preferred,
                    shoulder=shoulder,
                    observer=points.get(observer) if observer else None,
                )
            )
            self.destination = (pin.end or pin.start) if pin else _toward(self.origin, a0, move)
            if move == "小弧环绕":
                stage.issues.add("arc_approximation")
            if pin and move == "固定" and self.origin != self.destination:
                stage.issues.add("motion_mismatch", error=True)
        if move == "跟拍" and not pin:
            start = self.previous.end if self.previous and t0 != shot.start_ms else self.origin
            return start, offset(start, a1.x - a0.x, a1.y - a0.y)
        return (
            lerp(self.origin, self.destination, t0 - shot.start_ms, shot.duration_ms),
            lerp(self.origin, self.destination, t1 - shot.start_ms, shot.duration_ms),
        )

    def plan(
        self, stage: Stage, shot: CameraShot, actors: tuple[Performer, ...], t0: int, t1: int
    ) -> Rig:
        knots = _knots(actors)
        p0, p1 = knots[0], knots[-1]
        aim0, aim1 = _aim(stage, shot, p0, initial=True), _aim(stage, shot, p1)
        pov = shot.angle == "主观"
        observer = (
            next(
                (
                    a.name
                    for a in actors
                    if a.gaze == shot.focus.label and a.gaze_basis == "explicit"
                ),
                None,
            )
            if pov
            else None
        )
        if pov and not observer:
            stage.issues.add("pov_unresolved", shot.focus.label)
        c0, c1 = self._camera(stage, shot, p0, aim0, aim1, observer, t0, t1)
        # A static camera can cross the line when the actors move. Test the whole
        # first leg, then choose the nearest viable mark. Never move a pinned rig,
        # an observer, or an already rolling take to conceal a conflict.
        if (
            shot.shot_id not in self.marks
            and t0 == shot.start_ms
            and not pov
            and shot.angle != "过肩"
        ):
            preferred = (
                self.sides.get(stage.axis, self.options.preferred_side)
                if stage.axis
                else self.options.preferred_side
            )
            if not _route_clear(knots, stage.axis, preferred, c0, c1, aim0, aim1):
                for delta in (50, 100, 175, 250, 375, 500, 675):
                    candidates = [
                        offset(c0, dx * delta, dy * delta)
                        for dx, dy in (
                            (0, -1),
                            (-1, 0),
                            (1, 0),
                            (0, 1),
                            (-1, -1),
                            (1, -1),
                            (1, 1),
                            (-1, 1),
                        )
                    ]
                    adjusted = False
                    for candidate in candidates:
                        finish = (
                            offset(candidate, aim1.x - aim0.x, aim1.y - aim0.y)
                            if shot.movement == "跟拍"
                            else _toward(candidate, aim0, shot.movement)
                        )
                        end = (
                            lerp(candidate, finish, t1 - t0, shot.duration_ms)
                            if shot.movement != "跟拍"
                            else finish
                        )
                        if _route_clear(knots, stage.axis, preferred, candidate, end, aim0, aim1):
                            self.origin, self.destination = candidate, finish
                            c0, c1 = candidate, end
                            adjusted = True
                            break
                    if adjusted:
                        break
        if c0 == aim0 or c1 == aim1:
            stage.issues.add("camera_no_aim", error=True)
        if observer and shot.shot_id in self.marks and c0 != p0[observer]:
            stage.issues.add("pov_unresolved", observer, error=True)
        if shot.angle == "过肩" and shot.focus.partner:
            foreground = stage.name(shot.focus.partner)
            for points, cam, aim in ((p0, c0, aim0), (p1, c1, aim1)):
                mark = points.get(foreground)
                if (
                    not mark
                    or (cam.x - mark.x) * (aim.x - mark.x) + (cam.y - mark.y) * (aim.y - mark.y)
                    >= 0
                ):
                    stage.issues.add("shoulder_conflict", foreground, error=True)
        if shot.movement != "固定" and c1 == self.origin and t1 == shot.end_ms:
            stage.issues.add("motion_mismatch")
        axis = stage.axis
        order0 = screen_order(p0, c0, aim0)
        order1 = screen_order(p1, c1, aim1)
        status: PathStatus = "none" if not axis else "clear"
        legs = len(knots) - 1
        signs: set[int] = set()
        for i, (left, right) in enumerate(pairwise(knots)):
            start = lerp(c0, c1, i, legs)
            end = lerp(c0, c1, i + 1, legs)
            if axis:
                a, b = axis
                signs.update((side(left[a], left[b], start), side(right[a], right[b], end)))
                kind = axis_path(left[a], left[b], start, right[a], right[b], end)
                if _RANK[kind] > _RANK[status]:
                    status = kind
            for name in left:
                if name != observer and collision(left[name], right[name], start, end, 25):
                    stage.issues.add("camera_on_actor", name, error=True)
            for a, b in combinations(left, 2):
                if collision(left[a], right[a], left[b], right[b], self.options.clearance):
                    at_end = any(
                        (pts[a].x - pts[b].x) ** 2 + (pts[a].y - pts[b].y) ** 2
                        < self.options.clearance**2
                        for pts in (left, right)
                    )
                    stage.issues.add("overlap" if at_end else "path_collision", a, b, error=True)
        sign0 = sign1 = 0
        if axis:
            a, b = axis
            sign0, sign1 = side(p0[a], p0[b], c0), side(p1[a], p1[b], c1)
            if status == "degenerate":
                stage.issues.add("axis_degenerate", a, b, error=True)
            elif status == "cross" or {-1, 1} <= signs:
                status = "cross"
                stage.issues.add("axis_cross", a, b, error=True)
            elif status == "touch" and not pov:
                stage.issues.add("axis_touch", a, b)
            # An on-axis POV insert is neutral: it cannot erase a previous master side.
            if not pov and status != "degenerate":
                side_ref = self.sides.get(axis)
                if side_ref and sign0 and side_ref != sign0:
                    stage.issues.add("axis_cross", a, b, error=True)
                if sign1 or sign0:
                    self.sides[axis] = sign1 or sign0
                current = tuple(n for n in order0 if n in axis)
                final = tuple(n for n in order1 if n in axis)
                if self.orders.get(axis, current) != current or current != final:
                    stage.issues.add("screen_flip", a, b, error=True)
                self.orders[axis] = final
        for actor in actors:
            if actor.leaving:
                self.sides = {k: v for k, v in self.sides.items() if actor.name not in k}
                self.orders = {k: v for k, v in self.orders.items() if actor.name not in k}
        self.previous = Rig(
            source="layout" if shot.shot_id in self.marks else "proposal",
            start=c0,
            end=c1,
            aim_start=aim0,
            aim_end=aim1,
            heading_start=bearing(c0, aim0),
            heading_end=bearing(c1, aim1),
            axis=axis,
            side_start=sign0,
            side_end=sign1,
            path=status,
            order_start=order0,
            order_end=order1,
        )
        return self.previous
