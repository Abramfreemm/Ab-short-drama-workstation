"""Creative contrast recommendations. Never move, switch or replace the physical light."""

from __future__ import annotations

from typing import Literal

from jiang_theatre.grading.contracts import Accent, GradePoint
from jiang_theatre.grading.curve import nearest
from jiang_theatre.grading.signals import BASE, Axes
from jiang_theatre.illumination.contracts import LightState

Parameter = Literal["kelvin", "ratio_tenths", "softness", "dark_percent"]
PARAMETERS: tuple[Parameter, ...] = ("kelvin", "ratio_tenths", "softness", "dark_percent")


def protected(state: LightState) -> tuple[Parameter, ...]:
    if not state.key:
        return PARAMETERS
    return tuple(
        k
        for k in PARAMETERS
        if k in state.manual_fields or (k == "kelvin" and state.key.kelvin_basis == "manual")
    )


def original(state: LightState) -> GradePoint:
    return GradePoint(
        state_id=state.state_id,
        mode=state.mode,
        look_kelvin=state.key.kelvin if state.key else None,
        ratio_tenths=state.ratio_tenths,
        softness=state.softness,
        dark_percent=state.dark_percent,
    )


def _bound(low: int, value: int, high: int) -> int:
    return max(low, min(value, high))


def _move(start: int, goal: int, speed: int, ms: int) -> int:
    limit = max(1, speed * ms // 1000)
    return _bound(start - limit, goal, start + limit)


def returnable(candidate: GradePoint, following: GradePoint, ms: int) -> GradePoint:
    """A one-fragment accent must be able to rejoin the next ordinary endpoint."""
    if candidate.state_id != following.state_id or candidate.mode != "lit":
        return candidate

    def capped(start: int | None, goal: int | None, speed: int) -> int:
        if start is None or goal is None:
            raise ValueError("无法计算相邻有光端点")
        return _move(goal, start, speed, ms)

    return GradePoint(
        state_id=candidate.state_id,
        mode="lit",
        look_kelvin=capped(candidate.look_kelvin, following.look_kelvin, 240),
        ratio_tenths=capped(candidate.ratio_tenths, following.ratio_tenths, 12),
        dark_percent=capped(candidate.dark_percent, following.dark_percent, 8),
        softness=capped(candidate.softness, following.softness, 12),
    )


def recommend(
    state: LightState,
    axes: Axes,
    prior: GradePoint,
    duration_ms: int,
    strength: int,
    accent: Accent | None,
) -> GradePoint:
    """Apply a bounded deviation relative to the current physical setup, never cumulatively."""
    anchor = original(state)
    if not state.key or not strength:
        return anchor
    if prior.state_id != state.state_id:
        raise ValueError("调色起点与灯态不匹配")
    lock = protected(state)
    t = axes.tension - BASE.tension
    p = axes.pressure - BASE.pressure
    i = axes.intimacy - BASE.intimacy
    # Independent deltas around a neutral anchor; a local accent is a single extra push.
    contrast = nearest(4 * t + 2 * p - 3 * i, 8) + (8 if accent == "contrast" else 0)
    darkness = nearest(t + 2 * p - i, 9) + (4 if accent == "compression" else 0)
    softness = nearest(3 * i - 2 * p - 2 * t, 9) - (4 if accent == "contrast" else 0)
    shift = (
        5 * t
        + 6 * p
        - 10 * i
        + (-160 if accent == "warmth" else 90 if accent == "compression" else 0)
    )
    k = state.key.kelvin
    low, high = max(1500, k - 800), min(12000, k + 800)
    if state.key.color == "暖":
        high = min(high, 4000)
    if state.key.color == "冷":
        low = max(low, 5000)
    if state.key.color == "中性":
        low = max(low, 3600)
        high = min(high, 5200)
    # Restrict very warm practical sources to their characteristic range.
    if state.key.source in ("candle", "fire"):
        high = min(high, max(k, 3000))

    def value(
        field: Parameter,
        start: int | None,
        base: int | None,
        delta: int,
        speed: int,
        minimum: int,
        maximum: int,
    ) -> int:
        if start is None or base is None:
            raise ValueError("缺少有光场景的参考参数")
        if field in lock:
            return base
        return _move(
            start,
            _bound(minimum, base + nearest(delta * strength, 100), maximum),
            speed,
            duration_ms,
        )

    return GradePoint(
        state_id=state.state_id,
        mode=state.mode,
        look_kelvin=value("kelvin", prior.look_kelvin, k, shift, 240, low, high),
        ratio_tenths=value(
            "ratio_tenths", prior.ratio_tenths, state.ratio_tenths, contrast, 12, 10, 160
        ),
        softness=value("softness", prior.softness, state.softness, softness, 12, 0, 100),
        dark_percent=value(
            "dark_percent", prior.dark_percent, state.dark_percent, darkness, 8, 0, 99
        ),
    )
