"""Read-only 4C performance notes on the current director cut, not a second timeline."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal, Self, get_args

from pydantic import model_validator

from jiang_theatre.acting.contracts import (
    ActingEdit,
    ActingFrame,
    ActingIssue,
    ActingMark,
    ActingOptions,
    ActingTrack,
    Basis,
    Guard,
    Intent,
)
from jiang_theatre.acting.directions import Channel, Role, Tone, budget, intensity_for, propose
from jiang_theatre.acting.evidence import ActingCue, extract_acting_cues
from jiang_theatre.blocking.contracts import Performer, StageFrame
from jiang_theatre.blocking.inputs import Roster, roster
from jiang_theatre.camera.contracts import CameraShot
from jiang_theatre.director import DirectorBook
from jiang_theatre.grading import GradeFrame, GradePlan, build_grade_plan
from jiang_theatre.illumination import LightingPlan
from jiang_theatre.models import ContractModel
from jiang_theatre.production import ProductionPlan
from jiang_theatre.production.contracts import ProductionPiece
from jiang_theatre.provenance import Digest, digest

_CHANNELS: tuple[Channel, ...] = get_args(Channel)
_SPOKEN: dict[str, Tone] = {
    "conflict": "anger",
    "anger": "anger",
    "fear": "fear",
    "breakdown": "sorrow",
    "tender": "warmth",
    "reaction": "shock",
    **dict.fromkeys(("reveal", "secret", "calm", "decision", "closure"), "restraint"),
}


def _role(actor: Performer, p: ProductionPiece, shot: CameraShot) -> tuple[Role, Intent]:
    if actor.framing == "partner":
        return "partner", "support"
    if shot.focus.role == "listener":
        return "listener", "receive"
    speaker = p.speaker_id == actor.card_id if p.speaker_id else p.speaker == actor.name
    if speaker and p.channel == "同期":
        return "speaker", "deliver"
    return "actor", "respond" if shot.purpose == "反应" else "action"


def _tone(
    f: GradeFrame, role: Role, own: tuple[ActingCue, ...], prior: tuple[int, Tone] | None
) -> tuple[Tone, Basis]:
    # Directing notes take priority. A listener never inherits the speaker's verb or emotion.
    for cue in own:
        if cue.tone != "neutral":
            return cue.tone, "direction"
    if role in ("listener", "partner"):
        return (prior[1], "carry") if prior else ("restraint", "reaction")
    if role == "speaker" and (not prior or prior[1] == "neutral"):
        for word in f.signal.cues:
            if word.field == "text" and word.kind in _SPOKEN:
                return _SPOKEN[word.kind], "dialogue"
    if prior:
        return prior[1], "carry"
    if f.manual:
        return ("warmth" if f.dominant == "intimacy" else "restraint"), "grade"
    return "neutral", "neutral"


def _events(stage: StageFrame, registry: Roster) -> dict[str, list[int]]:
    actors: dict[str, list[int]] = defaultdict(list)
    for index, event in enumerate(stage.events, 1):
        if event.actor:
            actors[registry.resolve(stage.scene, event.actor)].append(index)
        if event.kind == "give" and event.target:
            target = registry.resolve(stage.scene, event.target)
            if not actors[target] or actors[target][-1] != index:
                actors[target].append(index)
    return actors


def _mark(
    *,
    f: GradeFrame,
    stage: StageFrame,
    p: ProductionPiece,
    shot: CameraShot,
    actor: Performer,
    image: int,
    cues: tuple[ActingCue, ...],
    event_ids: tuple[int, ...],
    previous: tuple[int, Tone] | None,
    inherited: tuple[ActingCue, ...],
    edit: ActingEdit | None,
    enabled: bool,
    conflict: bool,
    locked: bool,
    issues: list[ActingIssue],
) -> tuple[ActingMark, Tone]:
    role, intent = _role(actor, p, shot)
    own_ids = tuple(i for i, c in enumerate(cues, 1) if c.actor == actor.name)
    own = tuple(cues[i - 1] for i in own_ids)
    tone, basis = _tone(f, role, own, previous)
    natural = tone
    intensity = intensity_for(f.end, role, shot.size)
    deny: set[Channel] = set()
    guards: list[Guard] = []
    if not enabled or (edit and edit.disable):
        guards.append("disabled")
    if actor.card_id is None:
        guards.append("unresolved")
    if conflict:
        guards.append("lighting_conflict")
    if locked:
        guards.append("locked")
    if actor.leaving:
        guards.append("exit")
    if any(v.mode != "lit" for v in (f.opening, *f.steps)):
        guards.append("transition" if f.steps else "dark")
    if any(c.actor is None for c in cues):
        guards.append("ambiguous")
    if guards:
        deny.update(_CHANNELS)
    if shot.angle == "背面":
        guards.append("back")
        deny.update(("eyes", "expression", "breath"))
    if role == "partner" and shot.angle == "过肩":
        guards.append("foreground")
        deny.update(("eyes", "expression", "breath"))
    constraints = own + inherited
    for cue in constraints:
        if cue.kind != "voice":
            deny.add(cue.kind)
    for number in event_ids:
        kind = stage.events[number - 1].kind
        if kind in ("gaze", "turn"):
            deny.add("eyes")
        if kind != "gaze":
            deny.add("body")
    if actor.gaze_basis == "explicit":
        deny.add("eyes")
    if own or event_ids:
        guards.append("explicit")
    if f.end_ms - f.start_ms <= 800:
        guards.append("short")
    if basis == "carry":
        guards.append("carry")
    limit = budget(shot.size, role)
    if "short" in guards or actor.basis == "entrance":
        limit = min(limit, 1)
    occupied = {c.kind for c in own if c.kind != "voice"}
    for n in event_ids:
        occupied.add("eyes" if stage.events[n - 1].kind == "gaze" else "body")
    limit = max(0, limit - len(occupied))

    # Apply the whole per-actor edit or retain the original recommendation. An
    # impossible override must not suppress a channel or leak into a later cut.
    accepted = edit
    if edit and (edit.tone is not None or edit.intensity is not None):
        requested = edit.tone or tone
        level = edit.intensity if edit.intensity is not None else intensity
        if edit.tone and any(c.tone not in ("neutral", edit.tone) for c in constraints):
            issues.append(
                ActingIssue(
                    frame_id=f.frame_id,
                    actor=actor.name,
                    code="conflict",
                    detail="指定倾向与该人物原文表演冲突，保留原文。",
                )
            )
            accepted = None
        elif len(deny) == len(_CHANNELS):
            issues.append(
                ActingIssue(
                    frame_id=f.frame_id,
                    actor=actor.name,
                    code="protected",
                    detail="原片受出镜、灯态、动作或禁用条件保护，未采用新增表演。",
                )
            )
            accepted = None
        elif (
            edit.intensity != 0
            and edit.tone != "neutral"
            and not propose(
                tone=requested,
                role=role,
                size=shot.size,
                intensity=level,
                blocked=frozenset(deny.union(edit.suppress)),
            )[:limit]
        ):
            issues.append(
                ActingIssue(
                    frame_id=f.frame_id,
                    actor=actor.name,
                    code="unavailable",
                    detail="当前倾向、景别、原文动作或强度下没有可用的补充通道。",
                )
            )
            accepted = None
        else:
            tone, intensity, basis = requested, level, "manual"
    if accepted and accepted.suppress:
        guards.append("suppressed")
        deny.update(accepted.suppress)
    if "carry" in guards and basis != "manual":
        limit = 0
    suggestions = propose(
        tone=tone, role=role, size=shot.size, intensity=intensity, blocked=frozenset(deny)
    )[:limit]
    if not suggestions and not guards:
        guards.append("quiet")
    return ActingMark(
        name=actor.name,
        character_id=actor.card_id,
        image_number=image,
        role=role,
        intent=intent,
        present_start=actor.basis != "entrance",
        present_end=not actor.leaving,
        pose_in=actor.pose_in,
        pose=actor.pose,
        gaze=actor.gaze,
        gaze_basis=actor.gaze_basis,
        event_numbers=event_ids,
        cue_numbers=own_ids,
        continued_from=previous[0] if previous else None,
        tone=tone,
        basis=basis,
        intensity=intensity,
        manual=accepted is not None,
        blocked=tuple(k for k in _CHANNELS if k in deny),
        guards=tuple(guards),
        suggestions=suggestions,
    ), natural


def _compile(grade: GradePlan, opt: ActingOptions) -> ActingTrack:
    if opt.expected_context and opt.expected_context != grade.context_digest:
        raise ValueError("表演表属于另一影调或导演版本，请重新核对")
    edits = {(e.frame_id, e.actor): e for e in opt.edits}
    book = grade.lighting.book
    cut = book.current
    base = book.base.blocking
    registry = roster(base.camera, base.cast, base.pack)
    by_frame: dict[int, list[ActingCue]] = defaultdict(list)
    for cue in extract_acting_cues(grade, registry=registry):
        by_frame[cue.frame_id].append(cue)
    frames = []
    issues: list[ActingIssue] = []
    conflicts = {e.scene for e in grade.lighting.errors}
    locks = set(cut.locks)
    previous: dict[str, tuple[int, Tone]] = {}
    directions: dict[str, tuple[ActingCue, ...]] = {}
    line = 0
    for group in cut.groups:
        for p in group.pieces:
            fid = p.frame_id
            stage = cut.frames[fid - 1]
            shot = cut.shots[p.shot_id - 1]
            f = grade.frame(fid)
            if line != p.line_id:
                previous.clear()
                directions.clear()
                line = p.line_id
            actors = []
            cues = tuple(by_frame[fid])
            events = _events(stage, registry)
            # A contact image on a prop insert is not permission to stage a face.
            refs = {
                r.character_id or r.label: r.number
                for i in p.images
                if (r := group.images[i - 1]).kind == "person"
            }
            for actor in stage.actors:
                identity = actor.card_id or actor.name
                if actor.basis == "entrance" or actor.leaving:
                    previous.pop(identity, None)
                    directions.pop(identity, None)
                if (
                    actor.framing == "off"
                    or identity not in refs
                    or shot.focus.role not in ("speaker", "listener", "pair", "actor")
                ):
                    continue
                edit = edits.pop((fid, actor.name), None)
                mark, natural = _mark(
                    f=f,
                    stage=stage,
                    p=p,
                    shot=shot,
                    actor=actor,
                    image=refs[identity],
                    cues=cues,
                    event_ids=tuple(events[actor.name]),
                    previous=previous.get(identity),
                    inherited=directions.get(identity, ()),
                    edit=edit,
                    enabled=opt.enabled,
                    conflict=stage.scene in conflicts,
                    locked=shot.shot_id in locks,
                    issues=issues,
                )
                actors.append(mark)
                if not actor.leaving:
                    previous[identity] = (fid, natural)
            # A parenthetical can start on a listener cut. Retain its constraints
            # for the actual speaker without copying it to the listener or replaying it.
            if p.part == 1 and p.speaker and p.speaker_id and p.channel in ("同期", "画外续声"):
                owner = registry.resolve(stage.scene, p.speaker)
                literal = tuple(c for c in cues if c.actor == owner and c.field == "emotion")
                if literal and not any(a.name == owner and a.leaving for a in stage.actors):
                    directions[p.speaker_id] = literal
                    previous.setdefault(
                        p.speaker_id,
                        (fid, next((c.tone for c in literal if c.tone != "neutral"), "neutral")),
                    )
            frames.append(
                ActingFrame(
                    frame_id=fid,
                    episode=f.episode,
                    scene=f.scene,
                    group_id=f.group_id,
                    shot_id=f.shot_id,
                    timing_id=p.timing_id,
                    line_id=p.line_id,
                    source_line=f.source_line,
                    part=p.part,
                    start_ms=p.start_ms,
                    end_ms=p.end_ms,
                    size=shot.size,
                    angle=shot.angle,
                    speaker=p.speaker,
                    speaker_id=p.speaker_id,
                    channel=p.channel,
                    cues=cues,
                    actors=tuple(actors),
                )
            )
    if edits:
        raise ValueError("人工调节只能指定该 F 原文片实际取景且有本片图位的规范人物")
    return ActingTrack(frames=tuple(frames), issues=tuple(issues))


def _digest(grade: GradePlan, options: ActingOptions) -> str:
    return digest(
        "acting/1.0\n" + grade.context_digest + "\n" + options.model_dump_json(exclude_none=True)
    )


class ActingPlan(ContractModel):
    kind: Literal["jiang-theatre-acting-plan"]
    schema_version: Literal["1.0"]
    rules_version: Literal["1.0"]
    grade: GradePlan
    options: ActingOptions
    context_digest: Digest
    track: ActingTrack

    @property
    def frames(self) -> tuple[ActingFrame, ...]:
        return self.track.frames

    @property
    def total_ms(self) -> int:
        return self.grade.total_ms

    def frame(self, frame_id: int) -> ActingFrame:
        if type(frame_id) is not int or not 1 <= frame_id <= len(self.frames):
            raise ValueError("原文片 F 不存在")
        return self.frames[frame_id - 1]

    def require_clear(self) -> None:
        if self.track.issues:
            issue = self.track.issues[0]
            raise ValueError(f"F{issue.frame_id} 表演调节未通过：{issue.detail}")
        self.grade.require_clear()

    def verify_grade(self, other: GradePlan) -> None:
        if self.grade != other:
            raise ValueError("父影调方案与表演计划不一致")

    @model_validator(mode="after")
    def replay(self) -> Self:
        if self.context_digest != _digest(self.grade, self.options):
            raise ValueError("表演表或影调版本摘要不符")
        if self.track != _compile(self.grade, self.options):
            raise ValueError("表演依据、角色、接续、时码或建议无法重放")
        return self


def build_acting_plan(
    source: GradePlan | LightingPlan | DirectorBook | ProductionPlan | str,
    *,
    options: ActingOptions | None = None,
    strict: bool = False,
) -> ActingPlan:
    if type(strict) is not bool or (options is not None and not isinstance(options, ActingOptions)):
        raise ValueError("表演设置或严格模式类型错误")
    grade = (
        GradePlan.model_validate(source.model_dump(mode="python"))
        if isinstance(source, GradePlan)
        else build_grade_plan(source)
    )
    opt = ActingOptions.model_validate(options) if options is not None else ActingOptions()
    plan = ActingPlan(
        kind="jiang-theatre-acting-plan",
        schema_version="1.0",
        rules_version="1.0",
        grade=grade,
        options=opt,
        context_digest=_digest(grade, opt),
        track=_compile(grade, opt),
    )
    if strict:
        plan.require_clear()
    return plan
