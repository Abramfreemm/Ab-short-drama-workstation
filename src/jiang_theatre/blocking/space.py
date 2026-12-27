"""Normalized floor marks. Every coordinate is a proposal or explicit layout pin."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from jiang_theatre.blocking.contracts import IssueCode, StageIssue
from jiang_theatre.blocking.geometry import Point, offset

CENTRE = Point(x=500, y=350)
DOOR = Point(x=120, y=115)
EDGE = Point(x=120, y=20)
TABLE = Point(x=500, y=425)
MARKS = {
    "门": DOOR,
    "窗": Point(x=255, y=565),
    "桌": Point(x=500, y=335),
    "栏杆": Point(x=500, y=560),
    "岸边": Point(x=780, y=510),
    "岸": Point(x=780, y=510),
    "路口": Point(x=850, y=380),
    "左": Point(x=215, y=350),
    "右": Point(x=785, y=350),
    "中央": CENTRE,
    "中间": CENTRE,
    "前": Point(x=500, y=180),
    "后": Point(x=500, y=535),
    "出口": DOOR,
    "入口": DOOR,
    "椅": Point(x=410, y=330),
    "沙发": Point(x=320, y=440),
    "床": Point(x=735, y=485),
    "door": DOOR,
    "window": Point(x=255, y=565),
    "table": Point(x=500, y=335),
    "left": Point(x=215, y=350),
    "right": Point(x=785, y=350),
    "center": CENTRE,
    "centre": CENTRE,
    "exit": DOOR,
    "chair": Point(x=410, y=330),
    "desk": Point(x=500, y=335),
    "front": Point(x=500, y=180),
    "back": Point(x=500, y=535),
    "railing": Point(x=500, y=560),
    "shore": Point(x=780, y=510),
}


def anchor(label: str | None, *, prop: bool = False) -> Point | None:
    if not label:
        return None
    word = label.casefold()
    if prop and ("桌" in word or word in ("table", "desk")):
        return TABLE
    if prop and ("栏杆" in word or word == "railing"):
        return Point(x=500, y=615)
    if prop and ("地" in word or word == "floor"):
        return Point(x=475, y=270)
    if word in MARKS:
        return MARKS[word]
    return next((p for term, p in MARKS.items() if word.startswith(term)), None)


def home(index: int) -> Point:
    if index == 0:
        return Point(x=305, y=350)
    if index == 1:
        return Point(x=695, y=380)
    columns = (500, 300, 700, 115, 885, 400, 600, 205, 795)
    return Point(
        x=columns[(index - 2) % len(columns)], y=(535, 205, 440)[(index - 2) // len(columns)]
    )


def mean(points: Iterable[Point]) -> Point:
    coords = tuple(points)
    if not coords:
        return CENTRE
    return Point(
        x=sum(p.x for p in coords) // len(coords), y=sum(p.y for p in coords) // len(coords)
    )


def hand_target(mark: Point) -> Point:
    # Depth convention for looking down at an item carried at the same floor mark.
    return offset(mark, 0, 45 if mark.y <= 650 else -45)


def beside(target: Point, start: Point) -> Point:
    return offset(target, 100 if start.x >= target.x else -100, 0)


def lerp(a: Point, b: Point, n: int, d: int) -> Point:
    return Point(
        x=(a.x * (d - n) + b.x * n + d // 2) // d, y=(a.y * (d - n) + b.y * n + d // 2) // d
    )


class Findings:
    def __init__(self) -> None:
        self.items: dict[StageIssue, None] = {}

    def add(self, code: IssueCode, *subjects: str, error: bool = False) -> None:
        level: Literal["error", "warning"] = "error" if error else "warning"
        self.items[StageIssue(code=code, subjects=tuple(subjects), severity=level)] = None
