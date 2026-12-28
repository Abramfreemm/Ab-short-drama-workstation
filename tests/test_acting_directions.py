"""Performance stays local to a visible person and the camera's readable scale."""

from itertools import product
from typing import get_args

import pytest
from pydantic import ValidationError

from jiang_theatre.acting.directions import (
    Channel,
    Role,
    Suggestion,
    Tone,
    budget,
    intensity_for,
    propose,
)
from jiang_theatre.camera.contracts import Size
from jiang_theatre.grading.signals import BASE, Axes


def test_intensity_uses_each_axis_relative_to_its_own_baseline() -> None:
    for axis in Axes.model_fields:
        peak = Axes.model_validate({**BASE.model_dump(), axis: 100})
        assert intensity_for(peak, "speaker", "近景") == 100
        assert intensity_for(peak, "actor", "特写") == 75
        assert intensity_for(peak, "listener", "近景") == 80
        assert intensity_for(peak, "partner", "大特写") == 37
    warmth = Axes(tension=16, pressure=14, intimacy=58)
    assert intensity_for(warmth, "actor", "中景") == 50


def test_neutral_low_and_punctuation_only_leave_room_for_no_direction() -> None:
    marks = Axes(tension=BASE.tension + 4, pressure=BASE.pressure + 3, intimacy=BASE.intimacy)
    for role, size in product(get_args(Role), get_args(Size)):
        assert intensity_for(BASE, role, size) == 0
        assert intensity_for(Axes(tension=0, pressure=0, intimacy=0), role, size) == 0
        score = intensity_for(marks, role, size)
        assert type(score) is int and 0 <= score < 12
        assert not propose(tone="shock", role=role, size=size, intensity=score)
        assert not propose(tone="neutral", role=role, size=size, intensity=100)


@pytest.mark.parametrize("tone", [t for t in get_args(Tone) if t != "neutral"])
def test_readable_choices_are_bounded_replayable_and_only_removed_when_blocked(tone: Tone) -> None:
    for role, size in product(get_args(Role), get_args(Size)):
        cues = propose(tone=tone, role=role, size=size, intensity=100)
        assert cues == propose(tone=tone, role=role, size=size, intensity=100)
        assert 1 <= len(cues) <= budget(size, role) <= (1 if role == "partner" else 2)
        channels = frozenset(c.channel for c in cues)
        assert len(channels) == len({c.text for c in cues}) == len(cues)
        if size in ("大远景", "远景", "全景"):
            assert channels == {"body"}
        if size in ("特写", "大特写"):
            assert len(cues) == 1 and "body" not in channels
        if role in ("listener", "partner"):
            speaker = propose(tone=tone, role="speaker", size=size, intensity=100)
            assert channels <= {"eyes", "breath", "body"}
            assert not {c.text for c in cues}.intersection(c.text for c in speaker)
        for blocked in (channels, *(frozenset({c}) for c in get_args(Channel))):
            remaining = propose(tone=tone, role=role, size=size, intensity=100, blocked=blocked)
            assert remaining == tuple(c for c in cues if c.channel not in blocked)


def test_reaction_tone_changes_without_borrowing_speech_or_adding_blocking() -> None:
    roles: tuple[Role, ...] = ("listener", "partner")
    for role, size in product(roles, get_args(Size)):
        reactions = {
            propose(tone=tone, role=role, size=size, intensity=50) for tone in get_args(Tone)
        }
        assert len(reactions) == len(get_args(Tone))
        for reaction in reactions:
            for cue in reaction:
                assert not set("嘴唇口说喊答看望转走触碰，。；").intersection(cue.text)


def test_intensity_thresholds_and_contract_round_trip() -> None:
    def near(value: int) -> tuple[Suggestion, ...]:
        return propose(tone="anger", role="speaker", size="近景", intensity=value)

    brow = Suggestion(channel="expression", text="眉心微微收紧")
    assert not near(11)
    assert near(12) == near(39) == (brow,)
    assert near(40) == (brow, Suggestion(channel="breath", text="呼气稍短"))
    assert Suggestion.model_validate_json(brow.model_dump_json()) == brow
    with pytest.raises(ValidationError):
        Suggestion(channel="body", text="  ")
    for bad in (-1, 101, True):
        with pytest.raises(ValueError, match="整数"):
            near(bad)
