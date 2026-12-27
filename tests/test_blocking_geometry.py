"""Floor conventions and continuous paths where endpoint or frame checks fail."""

from itertools import pairwise

import pytest
from pydantic import ValidationError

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
from jiang_theatre.models import ContractModel


def _p(x: int, y: int) -> Point:
    return Point(x=x, y=y)


def test_floor_marks_are_strict_bounded_immutable_contracts() -> None:
    p = _p(1000, 700)
    assert isinstance(p, ContractModel)
    assert Point.model_validate_json(p.model_dump_json()) == p
    assert offset(p, 800, -800) == _p(1000, 0)
    assert offset(p, -2000, -900) == _p(0, 0)
    assert offset(_p(0, 0), 60, 70) == _p(60, 70)
    for key, limit in (("x", 1000), ("y", 700)):
        for invalid in (-1, limit + 1, True, 1.0, "1", None):
            with pytest.raises(ValidationError):
                Point.model_validate({"x": 1, "y": 1, key: invalid})
    with pytest.raises(ValidationError):
        Point.model_validate({"x": 0, "y": 0, "z": 0})
    with pytest.raises(ValidationError, match="frozen"):
        p.x = 12


def test_directed_axis_and_bearing_are_not_image_pixel_coordinates() -> None:
    a, b, c = _p(100, 100), _p(400, 100), _p(250, 500)
    assert side(a, b, c) == 1 and side(b, a, c) == -1
    assert side(a, b, _p(650, 100)) == side(a, a, c) == 0
    assert side(a, _p(101, 101), b) == -1
    assert bearing(a, a) is None
    assert [bearing(a, target) for target in (b, _p(100, 200), _p(0, 100), _p(100, 0))] == [
        0,
        90,
        180,
        270,
    ]
    assert bearing(a, _p(103, 104)) == 53
    assert bearing(a, _p(103, 96)) == 307
    assert bearing(a, _p(1000, 99)) == 0  # Round and then wrap.


def test_projection_uses_camera_right_and_preserves_depth_ties() -> None:
    points = {"z": _p(200, 320), "a": _p(400, 520), "right": _p(540, 120), "left": _p(230, 500)}
    cam, aim = _p(100, 100), _p(300, 300)
    assert screen_order(points, cam, aim) == ("left", "z", "a", "right")
    assert screen_order(points, aim, cam) == ("right", "z", "a", "left")
    assert screen_order(points, cam, _p(100, 200)) == ("z", "left", "a", "right")
    assert screen_order(points, cam, _p(200, 100)) == ("a", "left", "z", "right")
    assert screen_order(points, cam, cam) == tuple(points)
    assert screen_order({}, cam, aim) == ()


def test_default_lens_ranges_and_floor_angles() -> None:
    aim = _p(500, 350)
    sizes = ("大远景", "远景", "全景", "中景", "近景", "特写", "大特写")
    cameras = [place_camera(aim, angle="平视", size=size, axis=None, preferred=1) for size in sizes]
    assert all(camera.x == aim.x and camera.y < aim.y for camera in cameras)
    assert all(a.y < b.y for a, b in pairwise(cameras))
    assert place_camera(aim, angle="平视", size="中景", axis=(aim, aim), preferred=-1) == cameras[3]
    high = place_camera(aim, angle="俯拍", size="中景", axis=None, preferred=1)
    side_view = place_camera(aim, angle="侧面", size="中景", axis=None, preferred=1)
    back = place_camera(aim, angle="背面", size="中景", axis=None, preferred=-1)
    assert cameras[3].y < high.y < aim.y < back.y
    assert side_view.y == aim.y and side_view.x != aim.x


@pytest.mark.parametrize("preferred", [-1, 1])
@pytest.mark.parametrize("angle", ["平视", "侧面", "背面", "仰拍", "俯拍"])
def test_camera_respects_directed_axis_after_clipping(angle: str, preferred: int) -> None:
    a, b = _p(100, 210), _p(580, 530)
    for axis in ((a, b), (b, a), (_p(950, 0), _p(950, 700))):
        for aim in (a, b, _p(0, 700), _p(1000, 0)):
            cam = place_camera(aim, angle=angle, size="近景", axis=axis, preferred=preferred)
            assert cam != aim and side(*axis, cam) == preferred


def test_only_one_available_mark_or_no_room_on_requested_side() -> None:
    # x+y<1 contains exactly one valid lattice point, far from the aim.
    axis = (_p(1, 0), _p(0, 1))
    assert place_camera(_p(900, 620), angle="平视", size="特写", axis=axis, preferred=1) == _p(0, 0)
    aim = _p(0, 0)
    for pair, wanted in ((axis, 1), ((aim, _p(1000, 0)), -1)):
        camera = place_camera(aim, angle="平视", size="全景", axis=pair, preferred=wanted)
        assert camera != aim and side(*pair, camera) == -wanted
    for corner in (aim, _p(1000, 0), _p(0, 700), _p(1000, 700)):
        for angle in ("平视", "主观", "过肩", "侧面", "背面"):
            camera = place_camera(
                corner, angle=angle, size="大远景", axis=None, preferred=0, shoulder=corner
            )
            assert camera != corner
            assert 0 <= camera.x <= 1000 and 0 <= camera.y <= 700


@pytest.mark.parametrize("preferred", [-1, 1])
def test_reverse_shots_stay_behind_the_foreground_actor(preferred: int) -> None:
    axis = (_p(300, 310), _p(740, 420))
    for aim, shoulder in (axis, axis[::-1]):
        cam = place_camera(
            aim, angle="过肩", size="近景", axis=axis, preferred=preferred, shoulder=shoulder
        )
        assert side(*axis, cam) == preferred
        dx, dy = cam.x - shoulder.x, cam.y - shoulder.y
        assert dx * (aim.x - shoulder.x) + dy * (aim.y - shoulder.y) < 0
        assert dx**2 + dy**2 < (cam.x - aim.x) ** 2 + (cam.y - aim.y) ** 2


def test_clipped_over_shoulder_does_not_move_in_front() -> None:
    # With an almost vertical sight line, one clipped diagonal lands in front.
    shoulder, aim = _p(400, 0), _p(420, 560)
    cam = place_camera(aim, angle="过肩", size="中景", axis=None, preferred=0, shoulder=shoulder)
    assert cam.y == 0 and cam.x < shoulder.x
    # With only one unit of room the requested shoulder still fits, but a raw
    # clamp of the desired lateral offset would put the lens ahead of the actor.
    shoulder = _p(400, 1)
    axis = (shoulder, aim)
    cam = place_camera(aim, angle="过肩", size="中景", axis=axis, preferred=-1, shoulder=shoulder)
    assert side(*axis, cam) == -1
    assert (cam.x - 400) * 20 + (cam.y - 1) * 559 < 0


def test_pov_does_not_invent_a_new_observer_for_axis_continuity() -> None:
    axis = (_p(50, 250), _p(700, 250))
    for observer in (axis[0], _p(900, 600)):
        cam = place_camera(
            axis[1], angle="主观", size="全景", axis=axis, preferred=-1, observer=observer
        )
        assert cam == observer and side(*axis, cam) != -1
    for same in (_p(0, 0), axis[1]):
        fallback = place_camera(
            same, angle="主观", size="近景", axis=axis, preferred=-1, observer=same
        )
        assert abs(fallback.x - same.x) + abs(fallback.y - same.y) == 1


def test_crossing_twice_between_frames_with_same_sign_even_at_midpoint() -> None:
    # All three move. AB=(497t-166,60), AC=-AB+(0,494t-165). The two roots
    # differ by only 1/245518, so even checking 100,000 uniform steps misses it.
    a0, b0, c0 = _p(200, 260), _p(34, 320), _p(366, 35)
    a1, b1, c1 = _p(500, 330), _p(831, 390), _p(169, 599)
    assert side(a0, b0, c0) == side(a1, b1, c1) == 1
    assert axis_path(a0, b0, c0, a1, b1, c1) == "cross"
    assert axis_path(b1, a1, c1, b0, a0, c0) == "cross"


def test_interior_tangent_without_a_collapsed_axis_and_one_unit_near_miss() -> None:
    # q(t)=(497t-166)^2, camera on the extension of AB at t=166/497.
    a0, b0, c0 = _p(200, 260), _p(34, 320), _p(366, 34)
    a1, b1, c1 = _p(500, 330), _p(831, 390), _p(169, 601)
    for dx, result in ((-1, "clear"), (0, "touch"), (1, "cross")):
        left, right = offset(c0, dx, 0), offset(c1, dx, 0)
        assert axis_path(a0, b0, left, a1, b1, right) == result
        assert axis_path(b0, a0, left, b1, a1, right) == result
    # Both real roots lie before the interval: a discriminant alone is insufficient.
    a = _p(300, 300)
    assert axis_path(a, _p(310, 360), _p(290, 245), a, _p(400, 360), _p(200, 335)) == "clear"


def test_linear_contacts_and_an_endpoint_plus_an_interior_crossing() -> None:
    a, b = _p(200, 320), _p(800, 320)
    on, above, below = _p(400, 320), _p(400, 500), _p(500, 200)
    assert axis_path(a, b, on, a, b, above) == "touch"
    assert axis_path(a, b, above, a, b, on) == "touch"
    assert axis_path(a, b, on, a, b, b) == "touch"
    assert axis_path(a, b, below, a, b, above) == "cross"
    assert axis_path(a, b, above, a, b, above) == "clear"
    # q(t)=500t*(400t-200): the interior crossing outranks the starting touch.
    assert (
        axis_path(_p(200, 260), a, _p(200, 0), _p(500, 330), _p(1000, 390), _p(0, 470)) == "cross"
    )


def test_collapsing_axis_at_one_third_outranks_camera_crossing() -> None:
    a0, b0, a1, b1 = _p(125, 325), _p(225, 375), _p(555, 550), _p(355, 450)
    c = _p(0, 650)
    assert side(a0, b0, c) == -side(a1, b1, c) != 0
    assert axis_path(a0, b0, c, a1, b1, c) == "degenerate"
    assert axis_path(a0, a0, c, a1, b1, c) == "degenerate"
    assert axis_path(a0, b0, c, b1, b1, c) == "degenerate"
    assert axis_path(a0, b0, c, a1, offset(b1, 0, 1), c) == "cross"


def test_synchronised_clearance_not_spatial_path_intersection() -> None:
    # The paths intersect at (400,300) at different times. Minimum squared
    # simultaneous separation is 8000, attained at t=9/20.
    a0, a1, b0, b1 = _p(0, 300), _p(800, 300), _p(400, 200), _p(400, 600)
    assert not collision(a0, a1, b0, b1, 89)
    assert collision(a0, a1, b0, b1, 90)
    assert collision(b1, b0, a1, a0, 90)
    assert collision(a0, a1, a1, a0, 1)
    assert not collision(a0, a1, a1, a0, 0)
    assert not collision(a0, a0, a0, a0, -1)


def test_strict_threshold_and_a_subframe_interior_minimum() -> None:
    a0, a1 = _p(0, 100), _p(998, 100)
    mid = _p(410, 165)
    assert not collision(a0, a1, mid, mid, 65)
    assert collision(a0, a1, mid, mid, 66)
    b = _p(0, 165)
    # Equality at t=0, then distance briefly dips below 65 at t=65/996005.
    assert collision(a0, offset(a1, 0, 1), b, b, 65)
    assert not collision(a0, a1, b, offset(b, 998, 0), 65)
    assert collision(a0, a1, b, offset(b, 998, 0), 66)
    for start, end in ((mid, a1), (a1, mid)):
        assert not collision(start, end, b, b, 410)
        assert collision(start, end, b, b, 411)
