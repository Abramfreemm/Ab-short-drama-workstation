"""World light, camera and face are three distinct reference frames."""

from typing import Any

import pytest
from pydantic import ValidationError

from jiang_theatre.blocking.geometry import Point, screen_order
from jiang_theatre.illumination.geometry import LightPlacement, LightProjection, project_light
from jiang_theatre.models import ContractModel

_AIM = Point(x=500, y=350)
_FRONT = Point(x=500, y=100)
_REVERSE = Point(x=500, y=600)


def test_placement_is_one_strict_source_even_at_the_zenith() -> None:
    direction = LightPlacement(azimuth=0)
    assert isinstance(direction, ContractModel)
    assert direction.elevation == 40 and direction.point is None
    lamp = LightPlacement(point=_FRONT, elevation=90)
    assert lamp.azimuth is None and lamp.point == _FRONT
    assert LightPlacement.model_validate_json(lamp.model_dump_json()) == lamp
    with pytest.raises(ValidationError, match="frozen"):
        direction.azimuth = 45
    with pytest.raises(ValidationError):
        LightPlacement.model_validate(direction.model_copy(update={"elevation": 90.0}))
    for invalid in (
        {},
        {"elevation": 90},
        {"point": None, "azimuth": None},
        {"point": _FRONT, "azimuth": 0},
        {"point": {"x": False, "y": 0}},
        {"point": {"x": 0, "y": 701}},
        {"point": {"x": 1001, "y": 0}},
        {"point": _FRONT, "side": "画左"},
    ):
        with pytest.raises(ValidationError):
            LightPlacement.model_validate(invalid)
    for invalid_angle in (-1, 360, False, 1.0, "0"):
        with pytest.raises(ValidationError):
            LightPlacement.model_validate({"azimuth": invalid_angle})
    for invalid_height in (-1, 91, True, 1.0, "90", None):
        with pytest.raises(ValidationError):
            LightPlacement.model_validate({"azimuth": 359, "elevation": invalid_height})


def test_projection_round_trip_and_impossible_combinations() -> None:
    p = project_light(LightPlacement(azimuth=0), _FRONT, _AIM, facing=180)
    assert isinstance(p, ContractModel)
    assert LightProjection.model_validate_json(p.model_dump_json()) == p
    with pytest.raises(ValidationError, match="frozen"):
        p.world_azimuth = 90
    with pytest.raises(ValidationError):
        LightProjection.model_validate(p.model_copy(update={"world_azimuth": False}))
    for patch in (
        {"world_azimuth": True},
        {"world_azimuth": "0"},
        {"world_azimuth": 0.0},
        {"world_azimuth": 360},
        {"shadow_azimuth": -1},
        {"shadow_azimuth": 180.0},
        {"shadow_azimuth": 0},
        {"shadow_azimuth": None},
        {"world_azimuth": None},
        {"side": "左"},
        {"side": "居中"},
        {"relation": "未知"},
        {"face_relation": "顶光"},
        {"side": "顶光", "relation": "顶光"},
        {"strength": 5},
    ):
        with pytest.raises(ValidationError):
            LightProjection.model_validate({**p.model_dump(), **patch})


@pytest.mark.parametrize("facing", [-1, 360, True, 1.0, "90"])
def test_facing_is_strict_even_on_early_returns(facing: Any) -> None:
    for light in (LightPlacement(point=_AIM), LightPlacement(azimuth=90, elevation=90)):
        with pytest.raises(ValueError, match="朝向"):
            project_light(light, _AIM, _AIM, facing=facing)


@pytest.mark.parametrize(
    ("azimuth", "side", "relation"),
    [
        (270, "居中", "顺光"),
        (315, "画右", "前侧光"),
        (0, "画右", "侧光"),
        (45, "画右", "侧逆光"),
        (90, "居中", "逆光"),
        (135, "画左", "侧逆光"),
        (180, "画左", "侧光"),
        (225, "画左", "前侧光"),
        (359, "画右", "侧光"),
    ],
)
def test_source_side_and_incident_direction(azimuth: int, side: str, relation: str) -> None:
    p = project_light(LightPlacement(azimuth=azimuth), _FRONT, _AIM)
    assert (p.side, p.relation) == (side, relation)
    assert (p.world_azimuth, p.shadow_azimuth) == (azimuth, (azimuth + 180) % 360)
    assert p.face_relation == "未知"


def test_sector_boundaries_and_wraparound_on_both_sides() -> None:
    camera = Point(x=800, y=350)  # Looking west: world 0° is front light.
    for boundary, lower, higher in (
        (22, "顺光", "前侧光"),
        (67, "前侧光", "侧光"),
        (112, "侧光", "侧逆光"),
        (157, "侧逆光", "逆光"),
    ):
        for sign, side in ((1, "画右"), (-1, "画左")):
            for offset, label in ((boundary, lower), (boundary + 1, higher)):
                light = LightPlacement(azimuth=(sign * offset) % 360)
                p = project_light(light, camera, _AIM, facing=0)
                assert (p.side, p.relation, p.face_relation) == (side, label, label)


@pytest.mark.parametrize("elevation", [0, 1, 40, 89])
def test_reverse_shot_keeps_world_shadow_and_face_not_screen(elevation: int) -> None:
    for light in (
        LightPlacement(azimuth=315, elevation=elevation),
        LightPlacement(point=Point(x=750, y=100), elevation=elevation),
    ):
        a = project_light(light, _FRONT, _AIM, facing=315)
        b = project_light(light, _REVERSE, _AIM, facing=315)
        assert (a.side, a.relation) == ("画右", "前侧光")
        assert (b.side, b.relation) == ("画左", "侧逆光")
        assert a.world_azimuth == b.world_azimuth == 315
        assert a.shadow_azimuth == b.shadow_azimuth == 135
        assert a.face_relation == b.face_relation == "顺光"
        turned = project_light(light, _REVERSE, _AIM, facing=135)
        assert turned.face_relation == "逆光"
        assert (turned.side, turned.relation) == (b.side, b.relation)


def test_moving_subject_changes_only_the_relative_bearing_of_a_fixed_lamp() -> None:
    lamp, distant = LightPlacement(point=_AIM), LightPlacement(azimuth=0)
    left, right = Point(x=150, y=350), Point(x=850, y=350)
    a = project_light(lamp, _FRONT, _AIM, subject=left, facing=0)
    b = project_light(lamp, _FRONT, _AIM, subject=right, facing=0)
    assert (a.world_azimuth, a.shadow_azimuth, a.face_relation) == (0, 180, "顺光")
    assert (b.world_azimuth, b.shadow_azimuth, b.face_relation) == (180, 0, "逆光")
    assert (a.side, b.side) == ("画右", "画左")
    assert a.relation == b.relation == "侧光"  # The camera still aims upstage.
    for target in (left, _AIM, right):
        assert project_light(distant, _FRONT, _AIM, subject=target, facing=0) == a
    assert lamp.point == _AIM


def test_point_light_keeps_full_precision_for_order_and_sectors() -> None:
    origin = Point(x=0, y=0)
    camera = Point(x=1000, y=0)
    # Both bearings round to 0° but a single unit off-axis is not a projection tie.
    p = project_light(LightPlacement(point=Point(x=999, y=1)), camera, origin)
    assert (p.world_azimuth, p.shadow_azimuth) == (0, 180)
    assert (p.side, p.relation) == ("画右", "顺光")
    # 414/1000 < tan(22.5°) < 415/1000: classify before reporting whole degrees.
    for y, label in ((414, "顺光"), (415, "前侧光")):
        p = project_light(LightPlacement(point=Point(x=1000, y=y)), camera, origin, facing=0)
        assert p.relation == p.face_relation == label
    # Oblique axes and an off-centre subject: world +x need not be screen-right.
    subject = Point(x=240, y=410)
    for view in (_FRONT, _REVERSE, Point(x=0, y=0), Point(x=950, y=500)):
        for source in (Point(x=340, y=210), Point(x=160, y=440), Point(x=240, y=230)):
            order = screen_order({"actor": subject, "lamp": source}, view, _AIM)
            p = project_light(LightPlacement(point=source), view, _AIM, subject=subject)
            if source.x == subject.x and view.x == _AIM.x:
                assert p.side == "居中"
            else:
                assert p.side == ("画右" if order[0] == "actor" else "画左")


def test_axial_diagonals_have_no_false_screen_side() -> None:
    camera = Point(x=200, y=50)
    for direction, source, relation in ((225, camera, "顺光"), (45, Point(x=700, y=550), "逆光")):
        p = project_light(LightPlacement(azimuth=direction), camera, _AIM)
        assert p == project_light(LightPlacement(point=source), camera, _AIM)
        assert (p.side, p.relation) == ("居中", relation)


def test_missing_view_does_not_destroy_physical_or_face_information() -> None:
    p = project_light(LightPlacement(point=_FRONT), _AIM, _AIM, facing=90)
    assert (p.side, p.relation) == ("未知", "未知")
    assert (p.world_azimuth, p.shadow_azimuth, p.face_relation) == (270, 90, "逆光")
    coincident = project_light(
        LightPlacement(point=_FRONT), _REVERSE, _AIM, subject=_FRONT, facing=0
    )
    assert coincident == LightProjection(side="未知", relation="未知")


def test_zenith_has_no_horizontal_shadow_even_when_marks_coincide() -> None:
    for placement in (
        LightPlacement(azimuth=359, elevation=90),
        LightPlacement(point=_AIM, elevation=90),
        LightPlacement(point=_FRONT, elevation=90),
    ):
        for camera in (_FRONT, _AIM, _REVERSE):
            p = project_light(placement, camera, _AIM, facing=359)
            assert p.side == p.relation == p.face_relation == "顶光"
            assert p.world_azimuth is p.shadow_azimuth is None
            assert project_light(placement, camera, _AIM).face_relation == "未知"
