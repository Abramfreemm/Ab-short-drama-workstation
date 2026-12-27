"""An effective director's cut. Only touched scenes replay staging; G and C IDs stay put."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import groupby

from jiang_theatre.blocking.contracts import BlockingOptions, StageFrame
from jiang_theatre.blocking.rig import CameraTrack
from jiang_theatre.blocking.state import Stage, actor_pins
from jiang_theatre.camera.contracts import CameraShot
from jiang_theatre.director.contracts import DirectorSheet
from jiang_theatre.director.materials import MediaEdit, apply_media, merge_media
from jiang_theatre.director.shots import edit_shots, piece_lengths
from jiang_theatre.production.bindings import Resolver, Slice
from jiang_theatre.production.boundary import open_frame, render_layout
from jiang_theatre.production.contracts import Basis, ProductionGroup, Requirement
from jiang_theatre.production.grouping import Cut, ProductionOptions
from jiang_theatre.production.media import MediaEntry
from jiang_theatre.production.plan import ProductionPlan, _group
from jiang_theatre.provenance import digest


@dataclass(frozen=True, slots=True)
class Timeline:
    shots: tuple[CameraShot, ...]
    frames: tuple[StageFrame, ...]
    layout: BlockingOptions
    raw_groups: tuple[ProductionGroup, ...]
    groups: tuple[ProductionGroup, ...]
    entries: tuple[MediaEntry, ...]
    overrides: tuple[MediaEdit, ...] = ()
    locks: tuple[int, ...] = ()

    @property
    def total_ms(self) -> int:
        return self.shots[-1].end_ms

    @property
    def blocked_groups(self) -> tuple[int, ...]:
        return tuple(g.group_id for g in self.groups if any(p.level == "error" for p in g.problems))

    @property
    def required_files(self) -> tuple[MediaEntry, ...]:
        used = {r.media_index for g in self.groups for r in (*g.images, *g.audios) if r.media_index}
        return tuple(self.entries[i - 1] for i in sorted(used))

    @property
    def missing(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            dict.fromkeys(
                ("audio" if r.kind == "audio" else "image", r.card_id)
                for g in self.groups
                for r in (*g.images, *g.audios)
                if r.status == "unlisted" and r.card_id
            )
        )

    def require_clear(self, *, media: bool = False) -> None:
        if self.blocked_groups:
            raise ValueError(f"导演版仍有阻断，首处 G{self.blocked_groups[0]}")
        if media and (self.missing or not self.required_files):
            raise ValueError("导演版仍缺少所需媒体记录")

    def group(self, number: int) -> ProductionGroup:
        if type(number) is not int or not 1 <= number <= len(self.groups):
            raise ValueError("不存在该生成组")
        return self.groups[number - 1]


def initial(base: ProductionPlan) -> Timeline:
    return Timeline(
        base.blocking.camera.shots,
        base.blocking.frames,
        base.blocking.options,
        base.groups,
        base.groups,
        base.manifest.entries if base.manifest else (),
    )


def _layout(
    previous: Timeline, sheet: DirectorSheet, resolver: Resolver
) -> tuple[BlockingOptions, set[int]]:
    layout = previous.layout
    registry = resolver.registry
    actors = {(a.scene, registry.resolve(a.scene, a.name)): a for a in layout.actors}
    cameras = {c.shot_id: c for c in layout.cameras}
    updated: set[tuple[int, str]] = set()
    scenes = set()
    for mark in sheet.actors:
        key = mark.scene, registry.resolve(mark.scene, mark.name)
        if key in updated:
            raise ValueError("同一人物不得按别名重复定位")
        if key in actors and actors[key].point == mark.point:
            raise ValueError("指定的站位没有变化")
        actors[key] = mark
        updated.add(key)
        scenes.add(mark.scene)
    for camera in sheet.cameras:
        if camera.shot_id > len(previous.shots):
            raise ValueError("指定机位的 C 镜不存在")
        if camera == cameras.get(camera.shot_id):
            raise ValueError("指定机位没有变化")
        scenes.add(previous.shots[camera.shot_id - 1].scene)
        cameras[camera.shot_id] = camera
    return BlockingOptions(
        actors=tuple(actors.values()),
        cameras=tuple(cameras.values()),
        preferred_side=layout.preferred_side,
        clearance=layout.clearance,
    ), scenes


def _stage_frames(
    before: Timeline,
    layout: BlockingOptions,
    shots: tuple[CameraShot, ...],
    lengths: tuple[int, ...],
    scenes: set[int],
    resolver: Resolver,
) -> tuple[StageFrame, ...]:
    registry = resolver.registry
    pins = actor_pins(layout, registry)
    targets = {(scene, name) for scene, names in pins.items() if scene in scenes for name in names}
    marks = {m.shot_id: m for m in layout.cameras}
    result = []
    cursor = 0
    for scene, chunk in groupby(zip(before.frames, lengths, strict=True), lambda x: x[0].scene):
        if scene in scenes:
            stage = Stage(scene, registry, pins.get(scene, {}), layout.clearance)
            track = CameraTrack(layout, marks)
        for old, length in chunk:
            shot = shots[old.shot_id - 1]
            stop = cursor + length
            if scene not in scenes:
                frame = (
                    old
                    if cursor == old.start_ms
                    else old.model_copy(update={"start_ms": cursor, "end_ms": stop})
                )
            else:
                # The source, event sequence, clauses and T/C coverage never change.
                visible = resolver.subjects.get((old.line_id, old.part), ())
                actors = stage.update(
                    shot, old.timing_id, resolver.rows[old.line_id], visible, old.events
                )
                rig = track.plan(stage, shot, actors, cursor, stop)
                actors = stage.face_camera(old.events, actors, rig.end)
                for actor in actors:
                    if actor.placement == "layout":
                        targets.discard((scene, actor.name))
                frame = StageFrame(
                    episode=old.episode,
                    scene=scene,
                    segment_id=old.segment_id,
                    shot_id=old.shot_id,
                    timing_id=old.timing_id,
                    line_id=old.line_id,
                    source_line=old.source_line,
                    part=old.part,
                    span=old.span,
                    events=old.events,
                    start_ms=cursor,
                    end_ms=stop,
                    actors=actors,
                    props=tuple(stage.props.values()),
                    rig=rig,
                    issues=tuple(stage.issues.items),
                )
            if not shot.start_ms <= cursor < stop <= shot.end_ms:
                raise ValueError("修订后的镜长与原片不一致")
            result.append(old if frame == old else frame)
            cursor = stop
    if targets:
        raise ValueError("指定站位的人物没有实际出场，或其位置不能在此处覆盖")
    if cursor != shots[-1].end_ms:
        raise ValueError("修订后时钟不守恒")
    return tuple(result)


def _cut(
    ids: tuple[int, ...], items: tuple[Slice, ...], layout: bool, limits: ProductionOptions
) -> Cut:
    errors = []
    length = items[-1].frame.end_ms - items[0].frame.start_ms
    images = [image for item in items for image in item.images]
    if length < limits.min_ms:
        errors.append("too_short")
    if length > limits.max_ms:
        errors.append("too_long")
    if len({i.key for i in images}) + int(layout) > limits.max_images:
        errors.append("too_many_images")
    if len({i.audio.key for i in items if i.audio}) > limits.max_audios:
        errors.append("too_many_audios")
    versions: dict[str, str] = {}
    for image in images:
        if image.version:
            identity, version = image.version
            if versions.setdefault(identity, version) != version:
                errors.append("version_conflict")
                break
    return Cut(ids, tuple(errors))


def _shift(group: ProductionGroup, delta: int) -> ProductionGroup:
    if not delta:
        return group
    pieces = tuple(
        p.model_copy(update={"start_ms": p.start_ms + delta, "end_ms": p.end_ms + delta})
        for p in group.pieces
    )
    return group.model_copy(
        update={
            "pieces": pieces,
            "start_ms": group.start_ms + delta,
            "end_ms": group.end_ms + delta,
        }
    )


def _rebuild(
    base: ProductionPlan, before: Timeline, sheet: DirectorSheet
) -> tuple[
    tuple[CameraShot, ...], tuple[StageFrame, ...], BlockingOptions, tuple[ProductionGroup, ...]
]:
    if not (sheet.shots or sheet.cameras or sheet.actors):
        return before.shots, before.frames, before.layout, before.raw_groups
    resolver = Resolver(base.blocking, base.options, base.manifest)
    layout, scenes = _layout(before, sheet, resolver)
    shots = (
        edit_shots(base, before.shots, before.frames, sheet.shots, registry=resolver.registry)
        if sheet.shots
        else before.shots
    )
    for edit in sheet.shots:
        scenes.add(shots[edit.shot_id - 1].scene)
    lengths = piece_lengths(base, shots)
    frames = _stage_frames(before, layout, shots, lengths, scenes, resolver)
    revs = {key: c.revision for key, c in resolver.cards.items()}
    entries: dict[tuple[str, str], int] = (
        {(m.kind, m.card_id): i for i, m in enumerate(base.manifest.entries, 1)}
        if base.manifest
        else {}
    )
    groups = []
    for old in before.raw_groups:
        first = old.pieces[0].frame_id - 1
        if old.scene not in scenes:
            groups.append(_shift(old, frames[first].start_ms - old.start_ms))
            continue
        # Stateful wardrobe selection is chronological even across G boundaries.
        items = tuple(
            resolver.piece(p.frame_id, frames[p.frame_id - 1], revised=shots[p.shot_id - 1])
            for p in old.pieces
        )
        opening = open_frame(frames[first], frames[first - 1] if first else None)
        include = (
            base.options.include_layout
            and len(opening.actors) >= 2
            and any(p.kind == "person" for p in items[0].images)
        )
        cut = _cut(old.shot_ids, items, include, base.options)
        updated = _group(
            base.blocking, old.group_id, cut, items, include, revs, entries, frames=frames
        )
        groups.append(old if old == updated else updated)
    return shots, frames, layout, tuple(groups)


def director_svg(group: ProductionGroup) -> str:
    if group.images[-1].kind != "layout":
        raise ValueError("本组没有开场站位图")
    # One identity may have several local takes. Label by its first appearance.
    refs: dict[str, Requirement] = {}
    for r in group.images:
        if r.kind == "person":
            refs.setdefault(r.character_id or r.label, r)
    return render_layout(group.opening, group.group_id, tuple(refs.values()))


def _fix_layout(group: ProductionGroup) -> ProductionGroup:
    last = group.images[-1]
    if last.kind != "layout":
        return group
    checksum = digest(director_svg(group))
    if checksum == last.layout_digest:
        return group
    return group.model_copy(
        update={"images": (*group.images[:-1], last.model_copy(update={"layout_digest": checksum}))}
    )


def _local_evidence(
    base: ProductionPlan,
    shots: tuple[CameraShot, ...],
    frames: tuple[StageFrame, ...],
    groups: tuple[ProductionGroup, ...],
) -> tuple[ProductionGroup, ...]:
    """An alternate must not inherit the reasons of another shot using the same identity."""
    split = {
        g.group_id
        for g in groups
        if len([r for r in g.images if r.card_id])
        != len({r.card_id for r in g.images if r.card_id})
    }
    if not split:
        return groups
    resolver = Resolver(base.blocking, base.options, base.manifest)
    scenes = {groups[k - 1].scene for k in split}
    reasons: dict[tuple[int, str], list[Basis]] = {}
    for n, frame in enumerate(frames, 1):
        if frame.scene not in scenes:
            continue
        item = resolver.piece(n, frame, revised=shots[frame.shot_id - 1])
        for pick in item.images:
            if pick.card_id:
                reasons.setdefault((n, pick.card_id), []).append(pick.reason)
    revised = list(groups)
    for k in sorted(split):
        group = groups[k - 1]
        images = []
        for ref in group.images:
            if ref.card_id:
                scope = tuple(dict.fromkeys(b for n in ref.frames for b in reasons[n, ref.card_id]))
                if scope != ref.reasons:
                    ref = ref.model_copy(update={"reasons": scope})
            images.append(ref)
        revised[k - 1] = group.model_copy(update={"images": tuple(images)})
    return tuple(revised)


def transform(base: ProductionPlan, before: Timeline, sheet: DirectorSheet) -> Timeline:
    if any(k > len(before.shots) for k in (*sheet.lock, *sheet.unlock)):
        raise ValueError("锁定或解锁目标 C 镜不存在")
    locked = set(before.locks)
    if locked.intersection(sheet.lock) or set(sheet.unlock) - locked:
        raise ValueError("镜头已经锁定或尚未上锁")
    locks = tuple(sorted((locked | set(sheet.lock)) - set(sheet.unlock)))
    if not (sheet.shots or sheet.actors or sheet.cameras or sheet.media):
        return replace(before, locks=locks)
    shots, frames, layout, raw = _rebuild(base, before, sheet)
    active = merge_media(base, before.overrides, sheet.media) if sheet.media else before.overrides
    if active:
        final, entries = apply_media(base, raw, active)
        final = _local_evidence(base, shots, frames, final)
        final = tuple(_fix_layout(g) if g is not raw[g.group_id - 1] else g for g in final)
    else:
        final = raw
        entries = base.manifest.entries if base.manifest else ()
    reused = tuple(a if a == b else b for a, b in zip(before.groups, final, strict=True))
    return Timeline(shots, frames, layout, raw, reused, entries, active, locks)
