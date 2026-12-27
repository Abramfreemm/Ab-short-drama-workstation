"""Ordered, scene-local replay. A vocabulary is never an instruction to put people on set."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, cast

from jiang_theatre.blocking.contracts import (
    Axis,
    BlockingOptions,
    PathPoint,
    Performer,
    Pose,
    PropMark,
)
from jiang_theatre.blocking.events import StageEvent
from jiang_theatre.blocking.geometry import Point, bearing, collision, offset
from jiang_theatre.blocking.inputs import Roster
from jiang_theatre.blocking.space import EDGE, Findings, anchor, beside, hand_target, home
from jiang_theatre.camera import CameraShot
from jiang_theatre.camera.visibility import is_remote
from jiang_theatre.models import SourceLine

Basis = Literal["speaker", "action", "entrance", "handoff", "carry"]
_POSES = {"站立", "坐姿", "跪姿", "躺姿", "蹲姿"}
_RELATIVE = {"左": (-150, 0), "右": (150, 0), "前": (0, -125), "后": (0, 125)}


@dataclass(slots=True)
class Person:
    name: str
    initial: Point
    pos: Point
    first_line: int
    basis: Basis
    placement: Literal["layout", "proposal", "inherited"]
    pose: Pose = "未说明"
    pose_in: Pose = "未说明"
    facing: int | None = None
    gaze: str | None = None
    gaze_basis: Literal["none", "explicit", "dialogue", "inherited"] = "none"
    leaving: bool = False
    via: list[PathPoint] = field(default_factory=list)

    def advance(self) -> None:
        self.initial = self.pos
        self.pose_in = self.pose
        self.via.clear()
        self.basis = "carry"
        self.placement = "inherited"
        if self.gaze:
            if self.gaze_basis == "dialogue":
                self.clear_gaze()
            else:
                self.gaze_basis = "inherited"

    def clear_gaze(self) -> None:
        self.gaze = None
        self.gaze_basis = "none"

    def move(self, point: Point, index: int) -> None:
        self.facing = bearing(self.pos, point) if self.pos != point else self.facing
        self.via.append(PathPoint(event=index, point=point))
        self.pos = point
        self.clear_gaze()


class Stage:
    """One independent set per scene. Preserve people outside the frame until an exit."""

    def __init__(self, scene: int, roster: Roster, pins: dict[str, Point], clearance: int) -> None:
        self.scene = scene
        self.clearance = clearance
        self.roster = roster
        self.pins = pins
        self.people: dict[str, Person] = {}
        self.props: dict[str, PropMark] = {}
        self.previous_props: dict[str, PropMark] = {}
        self.seen: dict[str, int] = {}
        self.axis: Axis | None = None
        self.issues = Findings()

    def name(self, name: str) -> str:
        return self.roster.resolve(self.scene, name)

    def _begin(self) -> None:
        self.issues = Findings()
        gone = {key for key, p in self.people.items() if p.leaving}
        for key in tuple(self.people):
            if key in gone:
                del self.people[key]
            else:
                actor = self.people[key]
                actor.advance()
                if actor.gaze in gone:
                    actor.clear_gaze()
        self.props = {k: v for k, v in self.props.items() if v.holder not in gone}
        self.previous_props = self.props.copy()
        if self.axis and gone.intersection(self.axis):
            self.axis = None

    def _ensure(self, label: str, line: int, basis: Basis) -> Person:
        name = self.name(label)
        actor = self.people.get(name)
        if actor:
            if basis == "entrance" and not actor.leaving:
                self.issues.add("duplicate_entry", name, error=True)
            if actor.leaving and basis != "entrance":
                self.issues.add("missing_entry", name, error=True)
            if basis == "entrance":
                actor.leaving = False
            return actor
        returning = name in self.seen
        if returning and basis != "entrance":
            self.issues.add("missing_entry", name, error=True)
        if not returning and len(self.seen) >= 24:
            raise ValueError("单场具名调度超过 24 人，请分场或按群像处理")
        index = self.seen.setdefault(name, len(self.seen))
        proposed = EDGE if basis == "entrance" else home(index)
        pin = self.pins.get(name) if not returning else None
        p = pin or proposed
        actor = Person(name, p, p, line, basis, "layout" if pin else "proposal")
        self.people[name] = actor
        return actor

    def _destination(self, label: str | None, person: Person) -> Point | None:
        if not label:
            return None
        target = self.people.get(self.name(label))
        if target and target is not person:
            return beside(target.pos, person.pos)
        if label in _RELATIVE:
            return offset(person.pos, *_RELATIVE[label])
        return anchor(label)

    def _prop(self, e: StageEvent, actor: Person | None, slot: int) -> None:
        if not e.prop:
            self.issues.add("ambiguous_prop")
            return
        name = e.prop
        card = self.roster.objects.get((slot, e.line_id, name.casefold()))
        old = self.props.get(name)
        previous_label = None
        if card and not old:
            # A reviewed alias or state revision is the same object only if the
            # historical base ID matches. Do not conflate same-category props.
            previous_label = next(
                (
                    key
                    for key, value in self.props.items()
                    if value.card_id and value.card_id.rsplit(".v", 1)[0] == card.rsplit(".v", 1)[0]
                ),
                None,
            )
            if previous_label:
                old = self.props[previous_label]
        if (
            not old
            and actor
            and not card
            and name in ("协议", "票")
            and e.kind in ("give", "damage", "place")
        ):
            possible = [
                key
                for key, p in self.props.items()
                if key.endswith(name) and p.holder == actor.name and not p.card_id
            ]
            if len(possible) == 1:
                key = possible[0]
                previous_label = key
                old = self.props[key]
                self.issues.add("prop_alias", key, name)
        if (
            old
            and old.card_id
            and card
            and old.card_id.rsplit(".v", 1)[0] != card.rsplit(".v", 1)[0]
        ):
            self.issues.add("ambiguous_prop", name)
            old = None
        holder = old.holder if old else None
        surface = old.anchor if old else None
        pos = old.point if old else None
        condition: Literal["unknown", "damaged"] = old.condition if old else "unknown"
        who = actor.name if actor else None
        if e.kind in ("give", "place", "damage") and holder and who and holder != who:
            self.issues.add("holder_mismatch", name, holder, who, error=True)
        if e.kind == "give":
            if not e.target or e.target not in self.roster.names[self.scene]:
                self.issues.add("unresolved_prop", name)
                return
            recipient = self._ensure(e.target, e.source_line, "handoff")
            if who == recipient.name:
                self.issues.add("holder_mismatch", name, recipient.name, error=True)
                return
            if (
                actor
                and (actor.pos.x - recipient.pos.x) ** 2 + (actor.pos.y - recipient.pos.y) ** 2
                > 180**2
            ):
                self.issues.add("handoff_reach", actor.name, recipient.name)
            holder, surface, pos = recipient.name, None, recipient.pos
        elif e.kind == "take":
            if not actor:
                self.issues.add("unresolved_prop", name)
                return
            if (
                holder
                and holder != actor.name
                and not any(word in e.excerpt for word in ("接过", "拿过", "取回", "receive"))
            ):
                # Two people independently picking up a phone are not necessarily
                # exchanging one object. Do not silently transfer the earlier one.
                self.issues.add("ambiguous_prop", name, holder, actor.name)
                return
            holder, surface, pos = actor.name, None, actor.pos
        elif e.kind == "place":
            holder, surface, pos = None, e.target, anchor(e.target, prop=True)
            if not pos:
                self.issues.add("unresolved_prop", name)
        elif e.kind == "damage":
            condition = "damaged"
            holder, surface = None, None
            if actor:
                pos = offset(actor.pos, 0, -55)
        elif not old:
            surface = e.target
            pos = anchor(e.target, prop=True)
        if previous_label and old:
            self.props.pop(previous_label)
            self.previous_props[name] = old
            for person in self.people.values():
                if person.gaze == previous_label:
                    person.gaze = name
        if name not in self.props and len(self.props) >= 32:
            raise ValueError("单场调度道具超过 32 项，请拆分场景")
        self.props[name] = PropMark(
            name=name,
            card_id=card or (old.card_id if old else None),
            holder=holder,
            anchor=surface,
            point=pos,
            condition=condition,
            source_line=e.source_line,
        )

    def _apply(self, e: StageEvent, index: int, slot: int) -> None:
        actor = (
            self._ensure(e.actor, e.source_line, "entrance" if e.kind == "enter" else "action")
            if e.actor
            else None
        )
        if not actor and e.kind not in ("show", "place"):
            self.issues.add("unknown_actor", e.excerpt[:40])
        if e.kind in ("take", "give", "place", "damage", "show"):
            self._prop(e, actor, slot)
        elif actor:
            if (
                e.kind in ("move", "exit")
                and actor.pose in ("躺姿", "蹲姿", "跪姿", "坐姿")
                and any(
                    v in e.excerpt for v in ("走", "跑", "冲", "迈", "离开", "walk", "run", "leave")
                )
            ):
                self.issues.add("pose_transition", actor.name)
                actor.pose = "未说明"
            if e.kind == "pose" and e.target in _POSES:
                actor.pose = cast(Pose, e.target)
            elif e.kind == "exit":
                actor.move(EDGE, index)
                actor.leaving = True
            elif e.kind == "enter":
                entry = self._destination(e.target, actor) or home(self.seen[actor.name])
                if actor.placement == "proposal" and not actor.via:
                    # Entry side is not a fact in the script: route the proposed start
                    # away from stationary performers before reporting a collision.
                    for start in (actor.initial, Point(x=880, y=20), Point(x=500, y=20)):
                        if all(
                            p is actor or not collision(start, entry, p.pos, p.pos, self.clearance)
                            for p in self.people.values()
                        ):
                            actor.pos = actor.initial = start
                            break
                actor.move(entry, index)
            elif e.kind == "move":
                destination = self._destination(e.target, actor)
                static = any(
                    word in e.excerpt
                    for word in (
                        "站在",
                        "坐在",
                        "跪在",
                        "躺在",
                        "位于",
                        "在左",
                        "在右",
                        "在窗",
                        "在桌",
                        "在门",
                    )
                )
                if destination and static and not actor.via and actor.placement != "inherited":
                    if actor.placement == "layout" and actor.pos != destination:
                        self.issues.add("position_conflict", actor.name)
                    else:
                        actor.initial = actor.pos = destination
                elif destination:
                    actor.move(destination, index)
                else:
                    self.issues.add("unresolved_move", actor.name)
            elif e.kind == "turn":
                actor.clear_gaze()
                point = self._destination(e.target, actor)
                if point:
                    actor.facing = bearing(actor.pos, point)
                elif e.target == "背面":
                    actor.facing = 90
                elif e.target == "镜头":
                    actor.facing = 270
                elif actor.facing is not None:
                    actor.facing = (actor.facing + 180) % 360
            elif e.kind == "gaze":
                if e.target:
                    actor.gaze = self.name(e.target)
                    actor.gaze_basis = "explicit"
                else:
                    actor.clear_gaze()
                    self.issues.add("missing_target", actor.name)

    def _pair(self, shot: CameraShot, events: tuple[StageEvent, ...]) -> None:
        focus = shot.focus
        pair: Axis | None = None
        if focus.partner:
            pair = (self.name(focus.label), self.name(focus.partner))
        elif (
            (
                look := next(
                    (e for e in reversed(events) if e.kind == "gaze" and e.actor and e.target), None
                )
            )
            and look.actor
            and look.target
            and self.name(look.target) in self.people
        ):
            pair = (self.name(look.actor), self.name(look.target))
        if pair:
            a, b = pair
            if a == b:
                self.issues.add("axis_degenerate", a, b, error=True)
                return
            if a not in self.people or b not in self.people:
                self.issues.add("missing_partner", a, b)
                return
            self.axis = (a, b) if self.seen[a] < self.seen[b] else (b, a)
            if focus.partner:
                for who, toward in ((a, b), (b, a)):
                    player = self.people[who]
                    if player.gaze_basis == "explicit" and player.gaze != toward:
                        self.issues.add("gaze_conflict", who, toward)
                    elif player.gaze_basis != "explicit":
                        player.gaze = toward
                        player.gaze_basis = "dialogue"
        elif len(self.people) == 2 and self.axis is None:
            left, right = self.people
            self.axis = left, right

    def _snapshot(self, p: Person, shot: CameraShot) -> Performer:
        gaze_point = None
        if p.gaze:
            if p.gaze in self.people:
                gaze_point = self.people[p.gaze].pos
            elif p.gaze in self.props:
                mark = self.props[p.gaze]
                gaze_point = hand_target(p.pos) if mark.holder == p.name else mark.point
            else:
                gaze_point = anchor(p.gaze)
            if p.gaze == p.name or (gaze_point and gaze_point == p.pos):
                self.issues.add("gaze_conflict", p.name, p.gaze, error=True)
            elif not gaze_point and p.gaze_basis == "explicit":
                self.issues.add("missing_target", p.name, p.gaze)
        gaze_angle = bearing(p.pos, gaze_point) if gaze_point else None
        if gaze_angle is not None and (
            p.facing is None or (p.gaze_basis in ("dialogue", "explicit") and not p.via)
        ):
            p.facing = gaze_angle
        framing: Literal["primary", "partner", "off"] = "off"
        if (
            shot.focus.role in ("actor", "speaker", "listener", "pair")
            and self.name(shot.focus.label) == p.name
        ):
            framing = "primary"
        elif (
            shot.focus.partner
            and self.name(shot.focus.partner) == p.name
            and (shot.focus.role == "pair" or shot.angle == "过肩")
        ):
            framing = "partner"
        return Performer(
            name=p.name,
            card_id=self.roster.card(self.scene, p.name),
            basis=p.basis,
            first_line=p.first_line,
            placement=p.placement,
            start=p.initial,
            end=p.pos,
            via=tuple(p.via),
            pose_in=p.pose_in,
            pose=p.pose,
            facing=p.facing,
            gaze=p.gaze,
            gaze_point=gaze_point,
            gaze_angle=gaze_angle,
            gaze_basis=p.gaze_basis,
            leaving=p.leaving,
            framing=framing,
        )

    def face_camera(
        self, events: tuple[StageEvent, ...], actors: tuple[Performer, ...], camera: Point
    ) -> tuple[Performer, ...]:
        relative: dict[str, str] = {}
        for e in events:
            if not e.actor:
                continue
            name = self.name(e.actor)
            if e.kind == "turn" and e.target in ("背面", "镜头", "camera"):
                relative[name] = e.target
            elif e.kind in ("enter", "exit", "move", "turn"):
                relative.pop(name, None)
        if not relative:
            return actors
        result = []
        for actor in actors:
            if actor.name in relative:
                angle = bearing(actor.end, camera)
                if angle is not None and relative[actor.name] == "背面":
                    angle = (angle + 180) % 360
                self.people[actor.name].facing = angle
                actor = actor.model_copy(update={"facing": angle})
            result.append(actor)
        return tuple(result)

    def update(
        self,
        shot: CameraShot,
        slot: int,
        row: SourceLine,
        visible: tuple[str, ...],
        events: tuple[StageEvent, ...],
    ) -> tuple[Performer, ...]:
        self._begin()
        entering = {e.actor for e in events if e.kind == "enter"}
        if (
            row.kind == "dialogue"
            and row.speaker
            and not is_remote(row)
            and row.speaker not in entering
        ):
            self._ensure(row.speaker, row.source_line, "speaker")
        for index, event in enumerate(events, 1):
            self._apply(event, index, slot)
        for label in visible:
            if self.name(label) not in self.people and not any(e.target == label for e in events):
                self._ensure(label, row.source_line, "action")
        for label, mark in self.props.items():
            if mark.holder:
                self.props[label] = mark.model_copy(update={"point": self.people[mark.holder].pos})
        self._pair(shot, events)
        return tuple(self._snapshot(p, shot) for p in self.people.values())


def actor_pins(options: BlockingOptions, registry: Roster) -> dict[int, dict[str, Point]]:
    pins: dict[int, dict[str, Point]] = {}
    for mark in options.actors:
        if mark.name not in registry.names.get(mark.scene, ()):
            raise ValueError("人物站位未匹配到该场的姓名")
        key = registry.resolve(mark.scene, mark.name)
        marks = pins.setdefault(mark.scene, {})
        if key in marks:
            raise ValueError("同一身份不能通过别名重复设置站位")
        marks[key] = mark.point
    return pins
