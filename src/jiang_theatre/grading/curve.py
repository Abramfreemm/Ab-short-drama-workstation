"""Time-aware three-axis envelopes and deterministic, scene-local peak selection."""

from __future__ import annotations

from dataclasses import dataclass

from jiang_theatre.grading.contracts import Axis, GradeEdit, GradeOptions
from jiang_theatre.grading.signals import BASE, Axes, Signal
from jiang_theatre.illumination.contracts import FrameLighting


@dataclass(frozen=True, slots=True)
class Sample:
    frame: FrameLighting
    signal: Signal
    edit: GradeEdit | None
    target: Axes
    start: Axes
    end: Axes
    dominant: Axis
    score: int


def nearest(numerator: int, denominator: int) -> int:
    """Nearest integer, ties away from zero; never use binary float rounding."""
    return (1 if numerator >= 0 else -1) * ((abs(numerator) * 2 + denominator) // (2 * denominator))


def _follow(value: int, target: int, base: int, elapsed: int, opt: GradeOptions) -> int:
    # The three baselines differ, so response is measured away from/resting toward each one.
    time = opt.attack_ms if abs(target - base) > abs(value - base) else opt.release_ms
    diff = target - value
    if not diff:
        return value
    amount = max(1, nearest(abs(diff) * elapsed, time + elapsed))
    return value + (amount if diff > 0 else -amount)


def sample(
    frame: FrameLighting, signal: Signal, prior: Axes, edit: GradeEdit | None, opt: GradeOptions
) -> Sample:
    target = signal.raw
    if edit:
        target = Axes.model_validate(
            {
                **target.model_dump(),
                **edit.model_dump(include={"tension", "pressure", "intimacy"}, exclude_none=True),
            }
        )
    dt = frame.end_ms - frame.start_ms
    end = Axes(
        tension=_follow(prior.tension, target.tension, BASE.tension, dt, opt),
        pressure=_follow(prior.pressure, target.pressure, BASE.pressure, dt, opt),
        intimacy=_follow(prior.intimacy, target.intimacy, BASE.intimacy, dt, opt),
    )
    # Use the absolute axis scores for a common threshold. Source-order ties favour tension.
    scores: tuple[tuple[Axis, int], ...] = (
        ("tension", end.tension),
        ("pressure", end.pressure),
        ("intimacy", end.intimacy),
    )
    dominant, score = max(scores, key=lambda pair: pair[1])
    return Sample(frame, signal, edit, target, prior, end, dominant, score)


def peaks(points: list[Sample], threshold: int) -> tuple[int, ...]:
    """Mark the earliest sample of a local-max plateau without inventing a post-cut boost."""
    result = []
    index = 0
    while index < len(points):
        p = points[index]
        stop = index + 1
        while stop < len(points) and points[stop].score == p.score:
            stop += 1
        left = points[index - 1].score if index else BASE.tension
        right = points[stop].score if stop < len(points) else BASE.tension
        if p.score >= threshold and p.score > max(left, right):
            result.append(p.frame.frame_id)
        index = stop
    return tuple(result)
