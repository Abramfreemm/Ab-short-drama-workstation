"""Fit once in integer milliseconds. Packing never alters a piece's clock."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from itertools import groupby

from jiang_theatre.beats import BeatPlan, NarrativeUnit
from jiang_theatre.pacing import PRESETS
from jiang_theatre.timing.contracts import (
    TimedEpisode,
    TimedPiece,
    TimedSegment,
    TimedShot,
    TimingOptions,
)
from jiang_theatre.timing.meter import Estimate
from jiang_theatre.timing.splitter import Fragment, split_line


def fit_lengths(estimates: Sequence[Estimate], target_ms: int) -> list[int]:
    """Distribute only elastic time, with largest remainders and source-order ties."""
    floors = [e.minimum_ms for e in estimates]
    available = target_ms - sum(floors)
    if available <= 0:
        return floors
    room = [e.natural_ms - e.minimum_ms for e in estimates]
    capacity = sum(room)
    if available >= capacity:
        return [e.natural_ms for e in estimates]
    remainders = []
    for i, elastic in enumerate(room):
        extra, residue = divmod(available * elastic, capacity)
        floors[i] += extra
        remainders.append(residue)
    residual = target_ms - sum(floors)
    for index in sorted(range(len(room)), key=remainders.__getitem__, reverse=True)[:residual]:
        floors[index] += 1
    return floors


def segment_slices(pieces: Sequence[TimedPiece], cap: int) -> Iterator[Sequence[TimedPiece]]:
    """Minimize segment count, then unit splits, then imbalance and awkward breaks."""
    # Splitting an intact unit just to even out segment lengths is never necessary.
    # A fixed cap and positive piece floors bound the width of the backward pass.
    best = [(0, 0, 0)]
    starts = [0]
    for end in range(1, len(pieces) + 1):
        choice: tuple[int, int, int] | None = None
        duration = 0
        chosen = 0
        for start in range(end - 1, -1, -1):
            duration += pieces[start].duration_ms
            if duration > cap:
                break
            count, splits, cost = best[start]
            inside = start > 0 and pieces[start].unit_id == pieces[start - 1].unit_id
            awkward = inside and pieces[start - 1].cut in ("forced", "word")
            score = (
                count + 1,
                splits + int(inside),
                cost + (cap - duration) ** 2 + ((cap // 4) ** 2 if awkward else 0),
            )
            if choice is None or score < choice:
                choice, chosen = score, start
        if choice is None:
            raise ValueError("存在无法放入单段的片段")
        starts.append(chosen)
        best.append(choice)
    end = len(pieces)
    bounds = []
    while end:
        start = starts[end]
        bounds.append((start, end))
        end = start
    for start, end in reversed(bounds):
        yield pieces[start:end]


def _shots(
    pieces: Sequence[TimedPiece], start_ms: int, shot_id: int, desired_ms: int
) -> Iterator[TimedShot]:
    """Make timing slots, not camera decisions. Never span two different units."""
    cursor = start_ms
    pending: list[TimedPiece] = []
    for piece in pieces:
        current = cursor - start_ms
        if pending and (
            pending[-1].unit_id != piece.unit_id
            or abs(current - desired_ms) <= abs(current + piece.duration_ms - desired_ms)
        ):
            yield TimedShot(
                shot_id=shot_id, start_ms=start_ms, end_ms=cursor, pieces=tuple(pending)
            )
            shot_id += 1
            start_ms = cursor
            pending.clear()
        pending.append(piece)
        cursor += piece.duration_ms
    if pending:
        yield TimedShot(shot_id=shot_id, start_ms=start_ms, end_ms=cursor, pieces=tuple(pending))


def _piece(fragment: Fragment, length: int) -> TimedPiece:
    row = fragment.row
    return TimedPiece(
        unit_id=fragment.unit.unit_id,
        line_id=row.line_id,
        source_line=row.source_line,
        part=fragment.part,
        span=(fragment.start, fragment.end),
        text=row.text[fragment.start : fragment.end],
        cut=fragment.cut,
        estimate=fragment.estimate,
        duration_ms=length,
    )


def schedule(beats: BeatPlan, options: TimingOptions) -> tuple[TimedEpisode, ...]:
    targets = {t.episode: t.target_ms for t in options.targets}
    if targets.keys() - {e.number for e in beats.episodes}:
        raise ValueError("逐集目标引用了剧本中不存在的集号")
    units_by_episode: dict[int, list[NarrativeUnit]] = {e.number: [] for e in beats.episodes}
    for unit in beats.units:
        units_by_episode[unit.episode].append(unit)
    desired_ms = round(PRESETS[options.pace_mode].shot_seconds * 1000)
    cursor = 0
    segment_id = shot_id = 1
    episodes = []
    for episode in beats.episodes:
        start_ms = cursor
        target = targets.get(episode.number, options.target_ms)
        fragments = [
            fragment
            for unit in units_by_episode[episode.number]
            for line in unit.lines
            for fragment in split_line(unit, line, options)
        ]
        estimates = [f.estimate for f in fragments]
        minimum = sum(e.minimum_ms for e in estimates)
        lengths = fit_lengths(estimates, target)
        segments = []
        paired = zip(fragments, lengths, strict=True)
        for scene, group in groupby(paired, key=lambda pair: pair[0].unit.scene):
            pieces = [_piece(f, ms) for f, ms in group]
            for window in segment_slices(pieces, options.segment_ms):
                shots = tuple(_shots(window, cursor, shot_id, desired_ms))
                segment = TimedSegment(
                    segment_id=segment_id,
                    scene=scene,
                    start_ms=cursor,
                    end_ms=shots[-1].end_ms,
                    shots=shots,
                )
                segments.append(segment)
                cursor = segment.end_ms
                shot_id += len(shots)
                segment_id += 1
        episodes.append(
            TimedEpisode(
                episode=episode.number,
                start_ms=start_ms,
                end_ms=cursor,
                target_ms=target,
                minimum_ms=minimum,
                natural_ms=sum(e.natural_ms for e in estimates),
                duration_ms=cursor - start_ms,
                shortfall_ms=max(0, minimum - target),
                feasible=minimum <= target,
                segments=tuple(segments),
            )
        )
    return tuple(episodes)
