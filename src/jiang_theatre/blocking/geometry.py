"""Floor and camera share [0, 1000] × [0, 700]; +x right, +y upstage (up on a plan).

Positions are integer marks, not pixels or physical lens measurements. Only the
reported bearing uses trigonometry; all path decisions use exact integer signs.
"""

from __future__ import annotations

from collections.abc import Iterator
from math import atan2, degrees, isqrt
from typing import Literal

from pydantic import Field

from jiang_theatre.models import ContractModel

_WIDTH, _DEPTH = 1000, 700
_DISTANCE = {
    "大远景": 340,
    "远景": 300,
    "全景": 260,
    "中景": 210,
    "近景": 160,
    "特写": 115,
    "大特写": 80,
}
_Vector = tuple[int, int]


class Point(ContractModel):
    x: int = Field(strict=True, ge=0, le=_WIDTH)
    y: int = Field(strict=True, ge=0, le=_DEPTH)


def offset(point: Point, dx: int, dy: int) -> Point:
    """Clip each component to the floor; at a wall this can return the same mark."""
    return Point(x=min(_WIDTH, max(0, point.x + dx)), y=min(_DEPTH, max(0, point.y + dy)))


def _vector(a: Point, b: Point) -> _Vector:
    return b.x - a.x, b.y - a.y


def _cross(u: _Vector, v: _Vector) -> int:
    return u[0] * v[1] - u[1] * v[0]


def _dot(u: _Vector, v: _Vector) -> int:
    return u[0] * v[0] + u[1] * v[1]


def _sign(value: int) -> int:
    return (value > 0) - (value < 0)


def side(a: Point, b: Point, camera: Point) -> int:
    """Positive to the left of directed AB; collinearity and A == B give zero."""
    return _sign(_cross(_vector(a, b), _vector(a, camera)))


def screen_order(points: dict[str, Point], camera: Point, aim: Point) -> tuple[str, ...]:
    """Project onto camera-right (dy, -dx). Ties, including zero aim, keep input order."""
    dx, dy = _vector(camera, aim)
    return tuple(sorted(points, key=lambda name: points[name].x * dy - points[name].y * dx))


def bearing(origin: Point, target: Point) -> int | None:
    """Nearest whole degree counterclockwise from +x; no heading at zero length."""
    dx, dy = _vector(origin, target)
    return round(degrees(atan2(dy, dx))) % 360 if dx or dy else None


def _along(anchor: Point, direction: _Vector, distance: int) -> Point:
    """Scale a nonzero vector to floor distance, rounding each component half away."""
    norm2 = _dot(direction, direction)

    def component(n: int) -> int:
        # floor(2 * abs(n) * distance / norm), without truncating the norm itself.
        doubled = isqrt((2 * n * distance) ** 2 // norm2)
        return _sign(n) * ((doubled + 1) // 2)

    return offset(anchor, component(direction[0]), component(direction[1]))


def _placements(
    aim: Point,
    angle: str,
    distance: int,
    axis: tuple[Point, Point] | None,
    preferred: int,
    shoulder: Point | None,
) -> Iterator[Point]:
    if angle == "过肩" and shoulder is not None and shoulder != aim:
        # Back up from the foreground actor, trying both shoulders. Clipping at a
        # wall can put a nominal retreat *in front*, so check the actual projection.
        x, y = _vector(aim, shoulder)
        for direction in ((2 * x - y, 2 * y + x), (2 * x + y, 2 * y - x)):
            camera = _along(shoulder, direction, distance // 2)
            dx, dy = _vector(shoulder, camera)
            # Limit only the forward component so that x*dx + y*dy stays positive.
            if x * dx < 0 < y * dy:
                dx = _sign(dx) * min(abs(dx), (y * dy - 1) // abs(x))
            elif y * dy < 0 < x * dx:
                dy = _sign(dy) * min(abs(dy), (x * dx - 1) // abs(y))
            if x * dx + y * dy > 0:
                yield offset(shoulder, dx, dy)
        # With no room behind the actor, stay near a shoulder rather than the aim.
        for direction in ((-y, x), (y, -x)):
            camera = _along(shoulder, direction, distance // 2)
            if camera != shoulder:
                yield camera

    if axis is not None:
        a, b = axis
        x, y = _vector(a, b)
        nx, ny = -y * preferred, x * preferred
        if angle == "侧面":
            yield _along(aim, (nx + x, ny + y), distance)
        elif angle == "背面":
            # Back off along the axis away from the other actor, retaining a lateral bias.
            away = 1 if _dot(_vector(a, aim), (x, y)) * 2 >= x * x + y * y else -1
            yield _along(aim, (nx + 3 * away * x, ny + 3 * away * y), distance)
        yield _along(aim, (nx, ny), distance)
        # The aim (e.g. a prop) can be far across the axis. Retry from the axis itself.
        middle = Point(x=(a.x + b.x) // 2, y=(a.y + b.y) // 2)
        yield _along(middle, (nx, ny), distance)
        yield _along(aim, (-nx, -ny), distance)
        # A narrow wedge at a wall may need an extreme mark or its nearest neighbour.
        corner = offset(aim, nx * _WIDTH, ny * _DEPTH)
        yield corner
        yield offset(corner, -1 if corner.x else 1, 0)
        yield offset(corner, 0, -1 if corner.y else 1)
    elif angle == "侧面":
        yield offset(aim, -distance, 0)
        yield offset(aim, distance, 0)
    elif angle == "背面":
        yield offset(aim, 0, distance)
    yield offset(aim, 0, -distance)
    yield offset(aim, 0, distance)


def place_camera(
    aim: Point,
    *,
    angle: str,
    size: str,
    axis: tuple[Point, Point] | None,
    preferred: int,
    shoulder: Point | None = None,
    observer: Point | None = None,
) -> Point:
    """Prefer the requested cross-product sign, never displace a real POV to keep it.

    Coincident observer and aim have no heading: separate them by one floor unit.
    Otherwise favour an off-axis view if a wall makes the requested side impossible.
    Missing/collapsed axes default to looking upstage. Tilt only changes ground range.
    """
    if angle == "主观" and observer is not None:
        return observer if observer != aim else offset(aim, 0, -1 if aim.y else 1)
    if axis is not None and axis[0] == axis[1]:
        axis = None
    distance = _DISTANCE.get(size, _DISTANCE["中景"])
    if angle == "俯拍":
        distance = distance * 2 // 3
    elif angle == "仰拍":
        distance = distance * 9 // 10
    wanted = _sign(preferred)
    fallback = None
    for point in _placements(aim, angle, distance, axis, wanted or -1, shoulder):
        if point == aim:
            continue
        if axis is None:
            return point
        actual = side(*axis, point)
        if actual and (not wanted or actual == wanted):
            return point
        if actual and fallback is None:
            fallback = point
    return fallback or offset(aim, 0, -distance if aim.y else distance)


def axis_path(
    a0: Point,
    b0: Point,
    c0: Point,
    a1: Point,
    b1: Point,
    c1: Point,
) -> Literal["clear", "cross", "touch", "degenerate"]:
    """Classify the entire synchronous linear move, not just the two still frames.

    AB collapse takes precedence. Any interior change of sign is a crossing, even
    with a second root at an endpoint. A tangency, endpoint alone or entire move
    on the axis is contact without a crossing.
    """
    u0, u1 = _vector(a0, b0), _vector(a1, b1)
    # AB(t) is the segment u0..u1 in vector space. Does it contain the origin?
    if _cross(u0, u1) == 0 and _dot(u0, u1) <= 0:
        return "degenerate"
    v0, v1 = _vector(a0, c0), _vector(a1, c1)
    start, end = _cross(u0, v0), _cross(u1, v1)
    # q(t) = cross(AB(t), AC(t)) = start + linear*t + quadratic*t².
    quadratic = _cross((u1[0] - u0[0], u1[1] - u0[1]), (v1[0] - v0[0], v1[1] - v0[1]))
    linear = end - start - quadratic
    signs = [_sign(start), _sign(end)]
    if linear * (linear + 2 * quadratic) < 0:
        # Opposite endpoint derivatives put the vertex strictly inside (0, 1).
        # Multiply q(vertex) by positive 4*quadratic² to retain its exact sign.
        signs.append(_sign(quadratic * (4 * quadratic * start - linear**2)))
    if -1 in signs and 1 in signs:
        return "cross"
    return "touch" if 0 in signs else "clear"


def collision(a0: Point, a1: Point, b0: Point, b1: Point, clearance: int) -> bool:
    """Strict distance test at the closest *shared* time in [0, 1]."""
    if clearance <= 0:
        return False
    r0, r1 = _vector(a0, b0), _vector(a1, b1)
    velocity = r1[0] - r0[0], r1[1] - r0[1]
    if _dot(r0, velocity) >= 0:  # Includes zero relative velocity.
        return _dot(r0, r0) < clearance**2
    if _dot(r1, velocity) <= 0:
        return _dot(r1, r1) < clearance**2
    # Interior projection: squared perpendicular distance = cross² / |velocity|².
    return _cross(r0, r1) ** 2 < clearance**2 * _dot(velocity, velocity)
