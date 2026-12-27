"""Partition whole camera shots without retiming them or resolving any media."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise
from typing import Self

from pydantic import ConfigDict, Field, StrictBool, model_validator

from jiang_theatre.camera.contracts import CameraShot
from jiang_theatre.camera.plan import CameraPlan
from jiang_theatre.models import ContractModel


class ProductionOptions(ContractModel):
    model_config = ConfigDict(revalidate_instances="always")
    max_ms: int = Field(default=15_000, strict=True, ge=4_000, le=45_000)
    min_ms: int = Field(default=0, strict=True, ge=0, le=45_000)
    max_shots: int = Field(default=12, strict=True, ge=1, le=64)
    max_images: int = Field(default=9, strict=True, ge=1, le=32)
    max_audios: int = Field(default=3, strict=True, ge=0, le=16)
    preserve_segments: StrictBool = True
    require_audio: StrictBool = False
    include_layout: StrictBool = True

    @model_validator(mode="after")
    def check_duration(self) -> Self:
        if self.min_ms > self.max_ms:
            raise ValueError("生成组最短时长不能超过最长时长")
        return self


@dataclass(frozen=True, slots=True)
class Demand:
    """Per-C-shot reference keys. A layout, if needed at group start, is extra."""

    images: tuple[str, ...] = ()
    audios: tuple[str, ...] = ()
    versions: tuple[tuple[str, str], ...] = ()
    layout: bool = False


@dataclass(frozen=True, slots=True)
class Cut:
    shot_ids: tuple[int, ...]
    violations: tuple[str, ...]


def _break_costs(camera: CameraPlan) -> list[int]:
    """Price the cut after each C shot using its final T piece, not the full source line."""
    slots = camera.timing.shots  # Flatten the timing plan just once.
    costs = {"line_end": 1, "sentence": 1, "clause": 2, "space": 3, "word": 4, "forced": 4}
    result = []
    for left, right in pairwise(camera.shots):
        if left.segment_id != right.segment_id:
            result.append(0)
        else:
            result.append(costs[slots[left.timing_ids[-1] - 1].pieces[-1].cut])
    result.append(0)
    return result


def _windows(
    shots: tuple[CameraShot, ...],
    demands: tuple[Demand, ...],
    options: ProductionOptions,
    start: int,
) -> Iterator[tuple[int, int, tuple[str, ...]]]:
    """Yield exclusive stop, duration and hard violations. Always retain the singleton."""
    first = shots[start]
    layout = int(options.include_layout and demands[start].layout)
    images: set[str] = set()
    audios: set[str] = set()
    versions: dict[str, str] = {}
    for i in range(start, min(len(shots), start + options.max_shots)):
        shot = shots[i]
        if (
            shot.episode != first.episode
            or shot.scene != first.scene
            or (options.preserve_segments and shot.segment_id != first.segment_id)
        ):
            break
        duration = shot.end_ms - first.start_ms
        demand = demands[i]
        images.update(demand.images)
        audios.update(demand.audios)
        errors = []
        if duration > options.max_ms:
            errors.append("too_long")
        if len(images) + layout > options.max_images:
            errors.append("too_many_images")
        if len(audios) > options.max_audios:
            errors.append("too_many_audios")
        for key, version in demand.versions:
            if versions.setdefault(key, version) != version:
                errors.append("version_conflict")
                break
        if errors:
            if i == start:
                yield i + 1, duration, tuple(errors)
            # The head (and thus layout charge) is fixed. No extension can repair this.
            break
        yield i + 1, duration, ()


def cut_groups(
    camera: CameraPlan, demands: tuple[Demand, ...], options: ProductionOptions
) -> tuple[Cut, ...]:
    """Minimize hard failures, short groups, missing ms, count, bad cuts and imbalance.

    Work backwards so each start has a fixed layout cost. Keep a single successor
    per suffix, not a copy of its path. Each demand enters at most max_shots windows.
    Audio availability is a binding decision; count the supplied keys in either mode.
    """
    shots = camera.shots
    size = len(shots)
    if len(demands) != size:
        raise ValueError("素材需求必须按顺序与摄影镜一一对应")
    breaks = _break_costs(camera)
    scores = [(0, 0, 0, 0, 0, 0)] * (size + 1)
    choices: list[tuple[int, tuple[str, ...]]] = [(0, ())] * size
    for start in range(size - 1, -1, -1):
        for stop, duration, errors in _windows(shots, demands, options, start):
            hard, short, missing, count, seams, imbalance = scores[stop]
            gap = max(0, options.min_ms - duration)
            score = (
                hard + int(bool(errors)),
                short + int(gap > 0),
                missing + gap,
                count + 1,
                seams + breaks[stop - 1],
                imbalance + duration * duration,
            )
            # The singleton always initializes this suffix. Keep the earlier cut on ties.
            if stop == start + 1 or score < scores[start]:
                scores[start] = score
                choices[start] = stop, ("too_short", *errors) if gap else errors

    result = []
    start = 0
    while start < size:
        stop, violations = choices[start]
        result.append(Cut(tuple(s.shot_id for s in shots[start:stop]), violations))
        start = stop
    return tuple(result)
