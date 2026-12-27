"""Separate creative changes from harmless ripple edits. Never infer a remote job."""

from __future__ import annotations

from collections import defaultdict
from itertools import pairwise
from typing import Any

from jiang_theatre.director.contracts import Facet, Impact, ShotChange
from jiang_theatre.director.timeline import Timeline
from jiang_theatre.production.contracts import ProductionGroup, Requirement
from jiang_theatre.production.plan import ProductionPlan


def _binding(t: Timeline, r: Requirement) -> tuple[Any, ...]:
    # A different offset in a shared table alone must not invalidate a take.
    entry = t.entries[r.media_index - 1] if r.media_index else None
    return (
        r.kind,
        r.number,
        r.character_id,
        r.card_id,
        r.revision,
        r.status,
        r.layout_digest,
        entry,
    )


def _compare_group(
    a: ProductionGroup,
    b: ProductionGroup,
    left: Timeline,
    right: Timeline,
    fields: dict[int, set[Facet]],
) -> None:
    first, last = b.shot_ids[0], b.shot_ids[-1]
    if a.opening != b.opening:
        fields[first].add("boundary")
    if a.closing != b.closing:
        fields[last].add("boundary")
    for x, y in zip(a.pieces, b.pieces, strict=True):
        if (
            x.text,
            x.frame_id,
            x.shot_id,
            x.timing_id,
            x.line_id,
            x.source_line,
            x.part,
            x.span,
            x.speaker,
            x.speaker_id,
            x.voice,
            x.emotion,
        ) != (
            y.text,
            y.frame_id,
            y.shot_id,
            y.timing_id,
            y.line_id,
            y.source_line,
            y.part,
            y.span,
            y.speaker,
            y.speaker_id,
            y.voice,
            y.emotion,
        ):
            raise ValueError("修订破坏了原文、发言人或片段归属")
        if x.channel != y.channel:
            fields[y.shot_id].add("camera")
        if x.end_ms - x.start_ms != y.end_ms - y.start_ms:
            fields[y.shot_id].add("timing")
        if tuple(_binding(left, a.images[n - 1]) for n in x.images) != tuple(
            _binding(right, b.images[n - 1]) for n in y.images
        ) or (_binding(left, a.audios[x.audio_number - 1]) if x.audio_number else None) != (
            _binding(right, b.audios[y.audio_number - 1]) if y.audio_number else None
        ):
            fields[y.shot_id].add("references")
    for issue in set(a.problems).symmetric_difference(b.problems):
        # Group capacity/budget is not an individual shot change. Missing files
        # are already attributed to their exact consumers, not the first row.
        if issue.frame_id and issue.level != "media":
            fields[right.frames[issue.frame_id - 1].shot_id].add("issues")


def _conflicts(
    base: ProductionPlan, before: Timeline, after: Timeline, fields: dict[int, set[Facet]]
) -> tuple[str, ...]:
    problems = []
    for key in before.locks:
        if key in fields:
            problems.append(f"C{key} 已锁定，不能直接或间接修改；请先单独解锁")
    limits = base.options
    for a, b in zip(before.groups, after.groups, strict=True):
        existing = set(a.problems)
        for problem in b.problems:
            if problem.level == "error" and problem not in existing:
                where = (
                    f" · C{after.frames[problem.frame_id - 1].shot_id}" if problem.frame_id else ""
                )
                desc = (
                    problem.subject
                    if problem.code == "spatial" and problem.subject
                    else problem.code
                )
                problems.append(f"G{b.group_id}{where} 新增阻断：{desc}")
        if b.duration_ms < min(a.duration_ms, limits.min_ms) or b.duration_ms > max(
            a.duration_ms, limits.max_ms
        ):
            problems.append(
                f"G{b.group_id} 当前 {b.duration_ms} ms，须满足 {limits.min_ms}–{limits.max_ms} ms，不能跨组借时"
            )
        if len(b.images) > max(limits.max_images, len(a.images)) or len(b.audios) > max(
            limits.max_audios, len(a.audios)
        ):
            problems.append(f"G{b.group_id} 参考数量超限：{len(b.images)} 图、{len(b.audios)} 音")
    return tuple(dict.fromkeys(problems))


def compare(
    base: ProductionPlan, left: Timeline, right: Timeline, *, enforce: bool = False
) -> Impact:
    fields: dict[int, set[Facet]] = defaultdict(set)
    for a, b in zip(left.shots, right.shots, strict=True):
        if a is b:
            continue
        if a.duration_ms != b.duration_ms:
            fields[b.shot_id].add("timing")
        if (a.size, a.movement, a.angle, a.purpose, a.focus, a.establishing, a.audio) != (
            b.size,
            b.movement,
            b.angle,
            b.purpose,
            b.focus,
            b.establishing,
            b.audio,
        ):
            fields[b.shot_id].add("camera")
    for f1, f2 in zip(left.frames, right.frames, strict=True):
        if f1 is f2:
            continue
        if (f1.actors, f1.props, f1.rig) != (f2.actors, f2.props, f2.rig):
            fields[f2.shot_id].add("stage")
        if f1.issues != f2.issues:
            fields[f2.shot_id].add("issues")
    rebuild = []
    shifted = []
    for old, new in zip(left.groups, right.groups, strict=True):
        if (old.group_id, old.shot_ids, old.scene, old.episode) != (
            new.group_id,
            new.shot_ids,
            new.scene,
            new.episode,
        ):
            raise ValueError("历史分组不能重排")
        if old is not new or left.entries is not right.entries:
            _compare_group(old, new, left, right, fields)
        if any(k in fields for k in new.shot_ids) or new.problems != old.problems:
            rebuild.append(new.group_id)
        elif old.start_ms != new.start_ms:
            shifted.append(new.group_id)
    dirty = set(rebuild)
    neighbors = tuple(
        b.group_id
        for a, b in pairwise(right.groups)
        if a.group_id in dirty and b.group_id not in dirty and b.previous_group == a.group_id
    )
    return Impact(
        changes=tuple(
            ShotChange(shot_id=k, facets=tuple(sorted(v))) for k, v in sorted(fields.items())
        ),
        shifted_shots=tuple(
            b.shot_id
            for a, b in zip(left.shots, right.shots, strict=True)
            if b.shot_id not in fields and a.start_ms != b.start_ms
        ),
        rebuild_groups=tuple(rebuild),
        shifted_groups=tuple(shifted),
        review_groups=neighbors,
        locked=tuple(sorted(set(right.locks) - set(left.locks))),
        unlocked=tuple(sorted(set(left.locks) - set(right.locks))),
        before_ms=left.total_ms,
        after_ms=right.total_ms,
        blocked_groups=right.blocked_groups,
        conflicts=_conflicts(base, left, right, fields) if enforce else (),
    )
