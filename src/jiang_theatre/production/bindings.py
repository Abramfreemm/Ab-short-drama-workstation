"""Resolve what the frame needs, not everything still present on the floor."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby
from typing import Literal

from jiang_theatre.asset_pack import AssetCard
from jiang_theatre.beats.signals import mask_quotes
from jiang_theatre.blocking import BlockingPlan, StageFrame
from jiang_theatre.blocking.inputs import action_subjects, roster
from jiang_theatre.blocking.report import describe_issue
from jiang_theatre.camera.contracts import Audio, CameraShot
from jiang_theatre.camera.cues import _props
from jiang_theatre.camera.visibility import asserted, is_remote
from jiang_theatre.models import SourceLine
from jiang_theatre.production.boundary import open_frame
from jiang_theatre.production.contracts import Basis, Problem
from jiang_theatre.production.grouping import Demand, ProductionOptions
from jiang_theatre.production.media import MediaManifest


@dataclass(frozen=True, slots=True)
class Pick:
    kind: Literal["scene", "person", "prop", "audio"]
    label: str
    card_id: str | None
    reason: Basis
    identity: str | None = None

    @property
    def key(self) -> str:
        return self.kind + ":" + (self.card_id or "?" + self.label)

    @property
    def version(self) -> tuple[str, str] | None:
        if self.card_id:
            if self.kind == "person" and self.identity:
                return self.identity, self.card_id
            if self.kind == "prop":
                return self.card_id.rsplit(".v", 1)[0], self.card_id
        return None


@dataclass(frozen=True, slots=True)
class Slice:
    number: int
    frame: StageFrame
    row: SourceLine
    channel: Audio
    images: tuple[Pick, ...]
    audio: Pick | None
    speaker_id: str | None
    problems: tuple[Problem, ...]


def _unique(choices: set[str]) -> str | None:
    return next(iter(choices)) if len(choices) == 1 else None


def _visual_words(stage: BlockingPlan) -> dict[tuple[int, int], tuple[str, ...]]:
    """Use whole-line filters before allocating literal object spans to pieces."""
    result = {}
    quotes: list[str] = []
    rows = {r.line_id: r for unit in stage.camera.timing.beats.units for r in unit.lines}
    scene = 0
    for line_id, group in groupby(stage.frames, key=lambda f: f.line_id):
        frames = list(group)
        if frames[0].scene != scene:
            scene = frames[0].scene
            quotes.clear()
        row = rows[line_id]
        if row.kind == "dialogue":
            if row.emotion and not quotes and not is_remote(row):
                value = asserted(row.emotion, [], direction=True)
                result[line_id, 1] = tuple(value[a:b] for a, b, _ in _props(value))
            mask_quotes(row.text, quotes)
            continue
        value = asserted(row.text, quotes, direction=True)
        i = 0
        local: dict[int, list[str]] = defaultdict(list)
        for a, b, _ in _props(value):
            while a >= frames[i].span[1]:
                i += 1
            if b <= frames[i].span[1]:
                local[frames[i].part].append(value[a:b])
        for part, words in local.items():
            result[line_id, part] = tuple(words)
    return result


class Resolver:
    def __init__(
        self, stage: BlockingPlan, options: ProductionOptions, media: MediaManifest | None
    ) -> None:
        self.stage = stage
        self.settings = options
        self.registry = roster(stage.camera, stage.cast, stage.pack)
        self.subjects = action_subjects(stage.camera, self.registry)
        self.words = _visual_words(stage)
        self.rows = {r.line_id: r for unit in stage.camera.timing.beats.units for r in unit.lines}
        self.cards = {c.id: c for c in stage.pack.cards} if stage.pack else {}
        self.audio_ids = {m.card_id for m in media.entries if m.kind == "audio"} if media else set()
        self.overbudget = {e.episode for e in stage.camera.timing.episodes if not e.feasible}
        self.scenes: dict[int, AssetCard] = {}
        self.speakers: dict[int, set[str]] = defaultdict(set)
        self.wardrobe: dict[tuple[int, str], set[str]] = defaultdict(set)
        self.current: dict[str, str] = {}
        self.scene = 0
        self.conflicts = {c.source_line for c in stage.pack.conflicts} if stage.pack else set()
        self.pending: set[int] = set()
        if stage.pack:
            for pair in stage.pack.pending:
                self.pending.update(pair.evidence)
        self.uncertain_scenes: set[int] = set()
        for card in self.cards.values():
            for use in card.uses:
                if card.kind == "scene":
                    self.scenes[use.scene] = card
                if use.source_line in self.pending:
                    self.uncertain_scenes.add(use.scene)
                if use.line_id is None:
                    continue
                if (
                    card.kind == "character"
                    and use.basis in ("speaker", "voice")
                    and self.rows[use.line_id].speaker in (card.name, *card.aliases)
                ):
                    self.speakers[use.line_id].add(card.id)
                if card.kind == "look" and card.parent_id:
                    self.wardrobe[use.line_id, card.parent_id].add(card.id)

    def _look(
        self, frame: StageFrame, who: str, problems: list[Problem], number: int
    ) -> str | None:
        choices = self.wardrobe.get((frame.line_id, who), set())
        if len(choices) > 1:
            problems.append(Problem(code="ambiguous", level="error", subject=who, frame_id=number))
            return None
        if choices:
            card_id = next(iter(choices))
            # A look can be attached to the whole action. Do not introduce a new
            # costume on a fragment before the literal change is complete.
            row = self.rows[frame.line_id]
            if row.kind == "action" and frame.span[1] < len(row.text):
                changes = [
                    tr.value
                    for tr in self.cards[card_id].traits
                    if tr.source_line == frame.source_line
                ]
                if any(x not in row.text[: frame.span[1]] for x in changes):
                    return self.current.get(who, who)
            self.current[who] = card_id
        return self.current.get(who, who)

    def piece(self, number: int, frame: StageFrame, *, revised: CameraShot | None = None) -> Slice:
        if frame.scene != self.scene:
            self.scene = frame.scene
            self.current.clear()
        row = self.rows[frame.line_id]
        shot = revised or self.stage.camera.shots[frame.shot_id - 1]
        problems = []
        if frame.episode in self.overbudget:
            problems.append(Problem(code="budget", level="error"))
        if frame.scene in self.uncertain_scenes or frame.source_line in self.pending:
            problems.append(Problem(code="pending_identity", level="error"))
        if frame.source_line in self.conflicts:
            problems.append(Problem(code="continuity", level="error", frame_id=number))
        for issue in frame.issues:
            level: Literal["error", "warning"] = (
                "error"
                if issue.severity == "error"
                or issue.code
                in (
                    "ambiguous_prop",
                    "remote_focus",
                    "missing_partner",
                    "unknown_actor",
                    "unresolved_prop",
                )
                else "warning"
            )
            problems.append(
                Problem(
                    code="spatial",
                    level=level,
                    frame_id=number,
                    subject=describe_issue(issue)[:240],
                )
            )
        scene = self.scenes.get(frame.scene)
        header = self.stage.camera.timing.beats.scenes[frame.scene - 1].header
        picks = [
            Pick(
                "scene",
                scene.name if scene else header or f"场 {frame.scene}",
                scene.id if scene else None,
                "scene",
            )
        ]
        # Audio belongs to the actual dialogue row. A listener, prop or VO shot
        # can carry the speaker without requiring that speaker's visual reference.
        audio = None
        speaker_id = None
        channel: Audio = "无对白"
        if row.kind == "dialogue":
            if row.voice == "vo":
                channel = "画外音"
            elif is_remote(row):
                channel = "远端"
            elif not row.speaker:
                channel = "未署名"
            elif shot.audio == "混合声源":
                channel = "画外续声"
            else:
                channel = shot.audio
            if row.speaker:
                speaker_id = _unique(self.speakers[row.line_id])
                if not speaker_id:
                    problems.append(
                        Problem(
                            code="no_voice", level="error", frame_id=number, subject=row.speaker
                        )
                    )
                if self.settings.require_audio or speaker_id in self.audio_ids:
                    audio = Pick("audio", row.speaker, speaker_id, "voice", speaker_id)
            else:
                problems.append(
                    Problem(
                        code="anonymous",
                        level="error" if self.settings.require_audio else "warning",
                        frame_id=number,
                    )
                )
        actors = {a.name: a for a in frame.actors}
        needed: dict[str, Basis] = {}
        key = (frame.line_id, frame.part)
        # The photographer can hold an actor across two action rows. Only use
        # that framing in the piece which contains their literal action; do not
        # assign the prior subject to a new actor's movement in a later piece.
        for a in frame.actors:
            if a.framing != "off" and not is_remote(row):
                if (
                    row.kind == "action"
                    and shot.focus.role == "actor"
                    and (
                        revised is None
                        or revised.focus == self.stage.camera.shots[frame.shot_id - 1].focus
                    )
                    and not any(
                        c.kind == "actor"
                        and c.line_id == row.line_id
                        and self.registry.resolve(frame.scene, c.excerpt) == a.name
                        and frame.span[0] <= c.span[0] < c.span[1] <= frame.span[1]
                        for c in shot.cues
                    )
                ):
                    continue
                needed[a.name] = "primary" if a.framing == "primary" else "partner"
        onsite = not is_remote(row)
        if onsite:
            for label in self.subjects.get(key, ()):
                name = self.registry.resolve(frame.scene, label)
                if name in actors:
                    needed.setdefault(name, "action")
            for event in frame.events:
                if event.actor:
                    who = self.registry.resolve(frame.scene, event.actor)
                    if who in actors and not (shot.angle == "主观" and event.kind == "gaze"):
                        needed.setdefault(who, "contact" if event.prop else "action")
                if event.kind == "give" and event.target:
                    receiver = self.registry.resolve(frame.scene, event.target)
                    if receiver in actors:
                        needed.setdefault(receiver, "contact")
            if (
                row.speaker
                and row.emotion
                and frame.part == 1
                and any(
                    c.kind == "interaction" and c.field == "emotion" and c.line_id == row.line_id
                    for c in shot.cues
                )
                and not any(e.actor and e.actor != row.speaker and e.prop for e in frame.events)
            ):
                contact = self.registry.resolve(frame.scene, row.speaker)
                if contact in actors:
                    needed.setdefault(contact, "contact")
            if shot.focus.role == "detail" and row.speaker:
                label = self.registry.resolve(frame.scene, row.speaker)
                if label in actors:
                    needed.setdefault(label, "detail")
        if shot.angle == "主观":
            for a in frame.actors:
                if (
                    a.gaze_basis == "explicit"
                    and a.gaze == shot.focus.label
                    and needed.get(a.name) == "action"
                ):
                    needed.pop(a.name)
        if (
            shot.focus.partner
            and (shot.angle == "过肩" or shot.focus.role == "pair")
            and not any(a.framing == "partner" for a in frame.actors)
        ):
            problems.append(
                Problem(
                    code="missing_performer",
                    level="error",
                    frame_id=number,
                    subject=shot.focus.partner,
                )
            )
        if shot.focus.role in ("actor", "pair", "speaker", "listener") and not any(
            a.framing == "primary" for a in frame.actors
        ):
            problems.append(
                Problem(
                    code="missing_performer",
                    level="error",
                    frame_id=number,
                    subject=shot.focus.label,
                )
            )
        for actor in frame.actors:
            if actor.name not in needed:
                continue
            identity = actor.card_id
            image = self._look(frame, identity, problems, number) if identity else None
            picks.append(Pick("person", actor.name, image, needed[actor.name], identity))
        # The last known holder is not proof of a prop being visible. Admit only
        # this fragment's literal words and actions; never union every T candidate.
        objects: dict[str, Basis] = {word: "prop" for word in self.words.get(key, ())}
        for event in frame.events:
            if event.prop:
                objects[event.prop] = "contact"
            if event.kind == "gaze" and event.target in objects and event.target:
                objects[event.target] = "gaze"
        if shot.focus.role == "prop" and shot.focus.label not in objects:
            for cue in shot.cues:
                if cue.excerpt != shot.focus.label or cue.line_id != row.line_id:
                    continue
                if (cue.field == "emotion" and frame.part == 1) or (
                    cue.field == "text"
                    and frame.span[0] <= cue.span[0] < cue.span[1] <= frame.span[1]
                ):
                    objects[shot.focus.label] = "prop"
        for label, reason in objects.items():
            card = self.registry.objects.get((frame.timing_id, row.line_id, label.casefold()))
            if not card and any(e.prop == label and label not in e.excerpt for e in frame.events):
                card = next(
                    (
                        p.card_id
                        for p in frame.props
                        if p.name == label and p.source_line == frame.source_line
                    ),
                    None,
                )
            if not card and self.stage.pack:
                problems.append(
                    Problem(code="unknown_prop", level="error", subject=label, frame_id=number)
                )
            picks.append(Pick("prop", label, card, reason))
        return Slice(
            number,
            frame,
            row,
            channel,
            tuple(picks),
            audio,
            speaker_id,
            tuple(dict.fromkeys(problems)),
        )


def resolve(
    stage: BlockingPlan, options: ProductionOptions, media: MediaManifest | None
) -> tuple[tuple[tuple[Slice, ...], ...], tuple[Demand, ...]]:
    resolver = Resolver(stage, options, media)
    pieces = (resolver.piece(n, f) for n, f in enumerate(stage.frames, 1))
    buckets = []
    demands = []
    for _, group in groupby(pieces, key=lambda x: x.frame.shot_id):
        items = tuple(group)
        buckets.append(items)
        images = [pick for item in items for pick in item.images]
        head = items[0]
        previous = stage.frames[head.number - 2] if head.number > 1 else None
        opening = open_frame(head.frame, previous)
        layout = len(opening.actors) >= 2 and any(i.kind == "person" for i in head.images)
        demands.append(
            Demand(
                images=tuple(dict.fromkeys(i.key for i in images)),
                audios=tuple(dict.fromkeys(item.audio.key for item in items if item.audio)),
                versions=tuple(dict.fromkeys(i.version for i in images if i.version)),
                layout=layout,
            )
        )
    return tuple(buckets), tuple(demands)
