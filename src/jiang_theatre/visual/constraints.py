"""Read the active camera and asset references; no preferences enter this pass."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass

from jiang_theatre.asset_pack.contracts import AssetCard
from jiang_theatre.camera.contracts import Role
from jiang_theatre.production.contracts import ProductionPiece, Requirement
from jiang_theatre.soundscape import SoundPlan
from jiang_theatre.visual.contracts import Guard, StyleBinding
from jiang_theatre.visual.evidence import StyleCue
from jiang_theatre.visual.profiles import Medium, Treatment

_AXES = {
    "monochrome": "treatment",
    "full_color": "treatment",
    "live": "medium",
    "cel": "medium",
    "cg": "medium",
    "era": "era",
    "region": "region",
}


@dataclass(frozen=True, slots=True)
class Context:
    piece: ProductionPiece
    bindings: tuple[StyleBinding, ...]
    people: tuple[str, ...]
    role: Role
    states: tuple[int, ...]
    guards: tuple[Guard, ...]
    evidence: tuple[int, ...]
    medium: Medium | None
    treatment: Treatment | None


def _bind(ref: Requirement, cards: dict[str, AssetCard]) -> StyleBinding:
    names = dict.fromkeys((ref.card_id, ref.character_id))
    return StyleBinding(
        image_number=ref.number,
        card_id=ref.card_id,
        revision=ref.revision,
        character_id=ref.character_id,
        locked=tuple(k for k in names if k and k in cards and cards[k].manual.locked),
    )


def _role(role: Role, people: tuple[str, ...], prop: bool) -> Role:
    if role == "prop" and not prop:
        return "action"
    if role in ("actor", "listener", "speaker", "pair") and not people:
        return "anonymous"
    if role == "pair" and len(people) < 2:
        return "actor"
    return role


def contexts(sound: SoundPlan, cues: tuple[StyleCue, ...]) -> Iterator[Context]:
    grade = sound.acting.grade
    light = grade.lighting
    cut = light.book.current
    pack = light.book.base.blocking.pack
    cards = {c.id: c for c in pack.cards} if pack else {}
    header: dict[int, list[int]] = defaultdict(list)
    local: dict[int, list[int]] = defaultdict(list)
    for i, cue in enumerate(cues, 1):
        if cue.frame_id is None:
            header[cue.scene].append(i)
        else:
            local[cue.frame_id].append(i)
    locks = set(cut.locks)
    errors = {i.scene for i in light.errors}
    active: dict[str, int] = {}
    scene = 0
    for group in cut.groups:
        slots = {r.number: _bind(r, cards) for r in group.images if r.kind != "layout"}
        for p in group.pieces:
            fid = p.frame_id
            f = grade.frame(fid)
            voice = sound.frame(fid)
            if (f.frame_id, f.scene, f.episode, f.source_line, voice.scene, voice.episode) != (
                fid,
                group.scene,
                group.episode,
                p.source_line,
                group.scene,
                group.episode,
            ):
                raise ValueError("父计划的片序与集场不一致，请合并重复集号后重新编排")
            shot = cut.shots[p.shot_id - 1]
            opening = scene != f.scene
            if opening:
                active.clear()
                scene = f.scene
            own = header[scene] + local[fid] if opening else local[fid]
            changed: dict[str, set[str]] = defaultdict(set)
            for n in own:
                kind = cues[n - 1].kind
                axis = _AXES.get(kind)
                if axis:
                    active[axis] = n
                    changed[axis].add(kind)
            facts = tuple(sorted(set(own).union(active.values())))
            medium: Medium | None = None
            treatment: Treatment | None = None
            if "medium" in active:
                m = cues[active["medium"] - 1].kind
                if m in ("live", "cel", "cg"):
                    medium = m
            if "treatment" in active:
                treatment = (
                    "monochrome" if cues[active["treatment"] - 1].kind == "monochrome" else "color"
                )
            guards: list[Guard] = []
            if shot.shot_id in locks:
                guards.append("locked")
            if f.scene in errors:
                guards.append("light_error")
            points = (f.opening, *f.steps)
            if any(pt.mode != "lit" for pt in points):
                guards.append(
                    "transition"
                    if f.steps
                    else "blackout"
                    if f.opening.mode == "blackout"
                    else "unlit"
                )
            if len(changed["medium"]) > 1 or len(changed["treatment"]) > 1:
                guards.append("mixed")
            refs = tuple(slots[k] for k in p.images if k in slots)
            if any(r.card_id is None for r in refs):
                guards.append("unresolved")
            people = tuple(a.name for a in sound.acting.frame(fid).actors)
            role = _role(
                shot.focus.role,
                people,
                any(r.card_id and r.card_id.startswith("prop.") for r in refs),
            )
            yield Context(
                p,
                refs,
                people,
                role,
                tuple(pt.state_id for pt in points),
                tuple(guards),
                facts,
                medium,
                treatment,
            )
