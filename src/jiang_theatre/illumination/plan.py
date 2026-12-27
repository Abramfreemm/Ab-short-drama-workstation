"""Replay the effective director cut against a forward-only, scene-local lighting track."""

from __future__ import annotations

from collections import defaultdict
from itertools import groupby
from typing import Literal, Self

from pydantic import Field, model_validator

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.blocking import StageFrame
from jiang_theatre.director import DirectorBook, start_direction
from jiang_theatre.illumination.contracts import (
    FrameLighting,
    LightIssue,
    LightOptions,
    LightState,
    LightView,
    PersonLight,
    SceneLighting,
)
from jiang_theatre.illumination.evidence import Evidence, SourceKind, extract_evidence
from jiang_theatre.illumination.geometry import project_light
from jiang_theatre.illumination.state import Cue, SetLights
from jiang_theatre.models import ContractModel, EngineOptions
from jiang_theatre.production import (
    ProductionGroup,
    ProductionPiece,
    ProductionPlan,
    build_production_plan,
)
from jiang_theatre.provenance import Digest, SourceMap, digest


def _allocate(
    book: DirectorBook, evidence: tuple[Evidence, ...]
) -> tuple[dict[int, list[Cue]], dict[int, list[Cue]], set[int]]:
    """Assign each complete phrase once. No use of a future fragment to light an earlier one."""
    headers: dict[int, list[Cue]] = defaultdict(list)
    by_line: dict[int, list[Cue]] = defaultdict(list)
    by_frame: dict[int, list[Cue]] = defaultdict(list)
    split: set[int] = set()
    for i, e in enumerate(evidence, 1):
        if e.line_id is None:
            headers[e.scene].append((i, e))
        else:
            by_line[e.line_id].append((i, e))
    for line, chunk in groupby(enumerate(book.current.frames, 1), lambda it: it[1].line_id):
        cues = by_line.pop(line, [])
        if not cues:
            continue
        frames = list(chunk)
        index = 0
        for n, e in sorted(cues, key=lambda it: (it[1].span[1], it[1].span[0], it[0])):
            if e.field == "emotion":
                by_frame[frames[0][0]].append((n, e))
                continue
            while index < len(frames) and frames[index][1].span[1] < e.span[1]:
                index += 1
            if index >= len(frames):
                raise ValueError("灯光词位超出最后一个原文片")
            fid, frame = frames[index]
            if e.span[0] < frame.span[0]:
                split.add(n)
            by_frame[fid].append((n, e))
    if by_line:
        raise ValueError("光照依据未分配到原文片")
    return headers, by_frame, split


def _view(
    state: LightState,
    frame: StageFrame,
    group: ProductionGroup,
    piece: ProductionPiece,
    previous: StageFrame | None,
    *,
    opening: bool,
) -> LightView:
    camera = frame.rig.start if opening else frame.rig.end
    aim = frame.rig.aim_start if opening else frame.rig.aim_end
    rays = tuple(project_light(source.placement, camera, aim) for source in state.sources)
    people = []
    if state.key:
        # A carried person, speaker or prop holder is not automatically on camera.
        refs = {
            r.character_id or r.label: r.number
            for i in piece.images
            if (r := group.images[i - 1]).kind == "person"
        }
        prior = (
            {a.name: a.facing for a in previous.actors if not a.leaving}
            if previous and previous.scene == frame.scene
            else {}
        )
        for actor in frame.actors:
            number = refs.get(actor.card_id or actor.name)
            if (
                not number
                or (opening and actor.basis == "entrance")
                or (not opening and actor.leaving)
            ):
                continue
            point = actor.start if opening else actor.end
            facing = prior.get(actor.name) if opening else actor.facing
            light = project_light(state.key.placement, camera, aim, subject=point, facing=facing)
            people.append(
                PersonLight(
                    name=actor.name,
                    character_id=actor.card_id,
                    image_number=number,
                    mark=point,
                    facing=facing,
                    light=light,
                )
            )
    return LightView(
        state_id=state.state_id, camera=camera, aim=aim, rays=rays, people=tuple(people)
    )


class LightingTrack(ContractModel):
    evidence: tuple[Evidence, ...]
    scenes: tuple[SceneLighting, ...] = Field(min_length=1)
    states: tuple[LightState, ...] = Field(min_length=1)
    frames: tuple[FrameLighting, ...] = Field(min_length=1)
    issues: tuple[LightIssue, ...]


def _configuration(state: LightState) -> tuple[object, ...]:
    # Repeated evidence is still recorded at the fragment; it is not another lamp cue.
    return (
        state.time,
        state.space,
        state.weather,
        state.power,
        state.mode,
        state.ratio_tenths,
        state.dark_percent,
        state.softness,
        state.manual_fields,
        tuple(s.model_copy(update={"evidence": ()}) for s in state.sources),
    )


def _compose(book: DirectorBook, options: LightOptions) -> LightingTrack:
    if options.expected_head is not None and options.expected_head != book.head:
        raise ValueError("布光表对应另一版本，请核对当前导演本")
    cut = book.current
    beats = book.base.blocking.camera.timing.beats
    edits = {row.scene: row for row in options.scenes}
    if edits.keys() - {s.scene for s in beats.scenes if s.body_count}:
        raise ValueError("人工布光场次不存在或没有正文")
    evidence = extract_evidence(beats)
    if len(evidence) > 20000:
        raise ValueError("光线事件过多，请按集处理")
    headers, triggers, split = _allocate(book, evidence)
    # A lamp explicitly switched on later cannot be proposed as already lit.
    # This is only a veto, never an inference of a future condition or a new source.
    pending: dict[int, dict[SourceKind, bool]] = defaultdict(dict)
    for frame_cues in triggers.values():
        opening = {
            (e.span, e.source) for _, e in frame_cues if e.kind == "switch" and e.value == "on"
        }
        for _, e in frame_cues:
            if e.source and e.kind in ("source", "switch"):
                pending[e.scene].setdefault(e.source, (e.span, e.source) in opening)
    groups: dict[int, list[ProductionGroup]] = defaultdict(list)
    for g in cut.groups:
        groups[g.scene].append(g)
    frames: list[FrameLighting] = []
    scenes: list[SceneLighting] = []
    states: list[LightState] = []
    diagnostics: list[LightIssue] = []
    cost = 0
    for scene in beats.scenes:
        sid = scene.scene
        local = groups[sid]
        header = tuple(headers[sid])
        set_up = SetLights(sid, scene.header, edits.get(sid))
        set_up.start(header)
        set_up.disabled.update(
            k for k, is_pending in pending[sid].items() if is_pending and k not in set_up.active
        )
        if not local:
            set_up.flag("empty_scene", "空场仅保留场头，不创建原文片或机位。")
        first_state = len(states) + 1
        first_frame = len(frames) + 1
        current = set_up.snapshot(first_state)
        states.append(current)
        for group in local:
            for p in group.pieces:
                f = cut.frames[p.frame_id - 1]
                previous = cut.frames[p.frame_id - 2] if p.frame_id > 1 else None
                set_up.frame = p.frame_id
                start = _view(current, f, group, p, previous, opening=True)
                cues = triggers[p.frame_id]
                steps = []
                for _, matched in groupby(cues, key=lambda item: (item[1].field, item[1].span)):
                    phrase = tuple(matched)
                    if any(n in split for n, _ in phrase):
                        set_up.flag(
                            "split_cue", "原词跨越切片，按末字所在片记录状态变更。", phrase[0][0]
                        )
                    set_up.observe(phrase)
                    # A phrase can specify source/colour/direction together. Commit once.
                    candidate = set_up.snapshot(len(states) + 1)
                    if _configuration(candidate) != _configuration(current):
                        current = candidate.model_copy(
                            update={"triggered_by": tuple(n for n, _ in phrase)}
                        )
                        states.append(current)
                        steps.append(current.state_id)
                        cost += 1 + len(current.sources)
                        if cost > 60_000:
                            raise ValueError("照明记录过多，请分集处理")
                end = _view(current, f, group, p, previous, opening=False)
                for view in (start, end):
                    cost += 1 + len(view.rays) + len(view.people)
                    if any(ray.relation == "未知" for ray in view.rays) or any(
                        a.light.relation == "未知" for a in view.people
                    ):
                        set_up.flag(
                            "projection",
                            "灯位与目标或机位与瞄点重合，无法可靠判定受光方向。",
                            error=True,
                        )
                if cost > 60_000:
                    raise ValueError("照明记录过多，请分集处理")
                frames.append(
                    FrameLighting(
                        frame_id=p.frame_id,
                        episode=group.episode,
                        scene=sid,
                        group_id=group.group_id,
                        shot_id=p.shot_id,
                        timing_id=p.timing_id,
                        line_id=p.line_id,
                        source_line=p.source_line,
                        part=p.part,
                        start_ms=p.start_ms,
                        end_ms=p.end_ms,
                        opening=start,
                        closing=end,
                        evidence=tuple(n for n, _ in cues),
                        steps=tuple(steps),
                    )
                )
        ref = local[0].images[0] if local else None
        scenes.append(
            SceneLighting(
                scene=sid,
                episode=scene.episode,
                source_line=scene.source_line,
                header=scene.header,
                profile=set_up.profile,
                card_id=ref.card_id if ref else None,
                revision=ref.revision if ref else None,
                header_evidence=tuple(n for n, _ in header),
                state_ids=tuple(range(first_state, len(states) + 1)),
                group_ids=tuple(g.group_id for g in local),
                frame_ids=tuple(range(first_frame, len(frames) + 1)),
            )
        )
        diagnostics.extend(set_up.finish())
    return LightingTrack(
        scenes=tuple(scenes),
        frames=tuple(frames),
        states=tuple(states),
        issues=tuple(diagnostics),
        evidence=evidence,
    )


class LightingPlan(ContractModel):
    kind: Literal["jiang-theatre-lighting-plan"]
    schema_version: Literal["1.0"]
    rules_version: Literal["1.0"]
    book: DirectorBook
    options: LightOptions
    context_digest: Digest
    track: LightingTrack

    @property
    def total_ms(self) -> int:
        return self.book.current.total_ms

    @property
    def frames(self) -> tuple[FrameLighting, ...]:
        return self.track.frames

    @property
    def errors(self) -> tuple[LightIssue, ...]:
        return tuple(i for i in self.track.issues if i.level == "error")

    def require_clear(self) -> None:
        if self.errors:
            raise ValueError(f"存在照明冲突：场 {self.errors[0].scene} · {self.errors[0].detail}")
        self.book.current.require_clear()

    def state(self, state_id: int) -> LightState:
        if type(state_id) is not int or not 1 <= state_id <= len(self.track.states):
            raise ValueError("不存在该灯态")
        return self.track.states[state_id - 1]

    def frame(self, frame_id: int) -> FrameLighting:
        if type(frame_id) is not int or not 1 <= frame_id <= len(self.frames):
            raise ValueError("不存在该原文片")
        return self.frames[frame_id - 1]

    def trace_shot(self, shot_id: int) -> tuple[FrameLighting, ...]:
        if type(shot_id) is not int or not 1 <= shot_id <= len(self.book.current.shots):
            raise ValueError("不存在该摄影镜")
        return tuple(f for f in self.frames if f.shot_id == shot_id)

    def verify_parent(self, other: DirectorBook | ProductionPlan) -> None:
        actual = other if isinstance(other, DirectorBook) else start_direction(other)
        if actual.head != self.book.head or actual != self.book:
            raise ValueError("输入计划与照明方案绑定的导演版不一致")

    @model_validator(mode="after")
    def validate_track(self) -> Self:
        if self.context_digest != _fingerprint(self.book, self.options):
            raise ValueError("照明设置或导演版本摘要不符")
        if self.track != _compose(self.book, self.options):
            raise ValueError("照明证据、灯态、投影或时码无法复算")
        return self


def _fingerprint(book: DirectorBook, options: LightOptions) -> str:
    return digest("lighting/1.0\n" + book.head + "\n" + options.model_dump_json(exclude_none=True))


def build_lighting_plan(
    source: str | DirectorBook | ProductionPlan,
    *,
    options: LightOptions | None = None,
    source_map: SourceMap | None = None,
    pack: AssetPack | None = None,
    engine_options: EngineOptions | None = None,
    strict: bool = False,
) -> LightingPlan:
    if isinstance(source, str):
        book = start_direction(
            build_production_plan(
                source, source_map=source_map, engine_options=engine_options, pack=pack
            )
        )
    else:
        if source_map is not None or pack is not None or engine_options is not None:
            raise ValueError("不能为已有计划更换原稿、资产包或引擎参数")
        book = source if isinstance(source, DirectorBook) else start_direction(source)
    settings = (
        LightOptions.model_validate(options.model_dump(mode="python"))
        if options is not None
        else LightOptions()
    )
    plan = LightingPlan(
        kind="jiang-theatre-lighting-plan",
        schema_version="1.0",
        rules_version="1.0",
        book=book,
        options=settings,
        context_digest=_fingerprint(book, settings),
        track=_compose(book, settings),
    )
    if strict:
        plan.require_clear()
    return plan
