"""Small, repeatable performance choices for one already visible person."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from jiang_theatre.camera.contracts import Size
from jiang_theatre.grading.signals import BASE, Axes
from jiang_theatre.models import ContractModel

Tone = Literal["anger", "fear", "shock", "sorrow", "warmth", "restraint", "neutral"]
Channel = Literal["expression", "eyes", "breath", "body"]
Role = Literal["speaker", "listener", "actor", "partner"]


class Suggestion(ContractModel):
    channel: Channel
    text: str = Field(min_length=1, pattern=r"\S")


_WIDE = ("大远景", "远景", "全景")
_CLOSE = ("特写", "大特写")


def budget(size: Size, role: Role) -> int:
    """A ceiling, never a quota: keep inserts and background reactions simple."""
    return 1 if role == "partner" or size in _WIDE or size in _CLOSE else 2


def intensity_for(axes: Axes, role: Role, size: Size) -> int:
    """Use the largest rise as a percentage of that axis's remaining headroom."""
    rise = max(
        0,
        (axes.tension - BASE.tension) * 100 // (100 - BASE.tension),
        (axes.pressure - BASE.pressure) * 100 // (100 - BASE.pressure),
        (axes.intimacy - BASE.intimacy) * 100 // (100 - BASE.intimacy),
    )
    if role == "partner":
        rise //= 2
    elif role == "listener":
        rise = rise * 4 // 5
    return rise * 3 // 4 if size in _CLOSE else rise


# One observable adjustment per channel; no speech, gaze targets or blocking.
_CUES: dict[Tone, dict[Channel, str]] = {
    "anger": {
        "expression": "眉心微微收紧",
        "eyes": "下眼睑略绷紧",
        "breath": "呼气稍短",
        "body": "肩背略绷紧",
    },
    "fear": {
        "expression": "眉头轻轻提起",
        "eyes": "眼睑轻颤一下",
        "breath": "呼吸稍浅",
        "body": "双肩微微内收",
    },
    "shock": {
        "expression": "眉峰微抬",
        "eyes": "上眼睑微抬",
        "breath": "吸气稍短",
        "body": "肩背短暂绷住",
    },
    "sorrow": {
        "expression": "眉头微蹙",
        "eyes": "眨眼稍慢",
        "breath": "呼气带一点颤动",
        "body": "肩线微沉",
    },
    "warmth": {
        "expression": "眉间轻轻舒展",
        "eyes": "眼角微弯",
        "breath": "呼气放缓",
        "body": "双肩稍放松",
    },
    "restraint": {
        "expression": "面颊略收紧",
        "eyes": "眨眼幅度收小",
        "breath": "呼吸放匀",
        "body": "肩线保持平稳",
    },
}

# Vary the response without transferring the speaker's expression or action.
_REACTION: dict[Tone, dict[Channel, str]] = {
    "anger": {"eyes": "眨眼晚半拍", "breath": "呼气放匀", "body": "肩部起伏收小"},
    "fear": {"eyes": "眨眼间隔略短", "breath": "呼气放轻", "body": "肩头微提"},
    "shock": {"eyes": "短促地眨一次眼", "breath": "呼气稍顿", "body": "背脊略挺直"},
    "sorrow": {"eyes": "下眼睑轻颤一下", "breath": "吸气放轻", "body": "肩背稍松"},
    "warmth": {"eyes": "眼睑轻轻放松", "breath": "吸气稍深", "body": "肩线缓缓落平"},
    "restraint": {"eyes": "眨眼节奏放匀", "breath": "呼吸起伏收小", "body": "肩颈略放松"},
}


def propose(
    *,
    tone: Tone,
    role: Role,
    size: Size,
    intensity: int,
    blocked: frozenset[Channel] = frozenset(),
) -> tuple[Suggestion, ...]:
    """Choose first, then suppress occupied channels without adding substitutes."""
    if type(intensity) is not int or not 0 <= intensity <= 100:
        raise ValueError("表演强度必须是 0–100 的整数")
    if tone == "neutral" or intensity < 12:
        return ()
    reacting = role in ("listener", "partner")
    cues = (_REACTION if reacting else _CUES)[tone]
    channels: tuple[Channel, ...]
    if size in _WIDE:
        channels = ("body",)
    elif size == "中景":
        channels = ("body", "eyes" if reacting else "expression")
    else:
        eyes = reacting or size == "大特写" or tone in ("fear", "shock", "sorrow")
        channels = ("eyes" if eyes else "expression", "breath")
    count = budget(size, role) if intensity >= 40 else 1
    return tuple(Suggestion(channel=c, text=cues[c]) for c in channels[:count] if c not in blocked)
