"""4B: deterministic dramatic envelopes over the effective, immutable 4A timeline."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import model_validator

from jiang_theatre.director import DirectorBook
from jiang_theatre.grading.contracts import (
    Accent,
    Axis,
    Gate,
    GradeFrame,
    GradeIssue,
    GradeOptions,
    GradePoint,
    GradeScene,
    GradeTrack,
)
from jiang_theatre.grading.curve import Sample, peaks, sample
from jiang_theatre.grading.signals import BASE, extract_signals
from jiang_theatre.grading.tones import original, protected, recommend, returnable
from jiang_theatre.illumination import LightingPlan, build_lighting_plan
from jiang_theatre.illumination.contracts import FrameLighting
from jiang_theatre.models import ContractModel
from jiang_theatre.production import ProductionPlan
from jiang_theatre.provenance import Digest, digest

GATES: dict[Gate, str] = {
    "ordinary": "非局部峰值",
    "disabled": "已禁用强调或动态强度为零",
    "blocked": "本场有未解决的照明冲突",
    "dark": "明确黑场或主光待核",
    "transition": "片内灯态切换，优先完成现场变化",
    "protected": "相关参数已由 4A 人工指定",
    "below_threshold": "平滑后的三轴未达门槛",
    "adjacent": "与已选强调处在同一或相邻摄影镜",
    "cooldown": "两次强调之间的净间隔不足",
    "quota": "本场强调名额已用完",
    "selected": "选用强调",
    "limited": "限幅后与常规影调相同，不计为有效强调",
}
_ACCENTS: dict[Axis, Accent] = {
    "tension": "contrast",
    "pressure": "compression",
    "intimacy": "warmth",
}


def _eligible(
    point: Sample, lighting: LightingPlan, opt: GradeOptions, blocked: bool
) -> Gate | None:
    f = point.frame
    state = lighting.state(f.closing.state_id)
    if not opt.strength or not opt.max_accents or (point.edit and point.edit.accent == "off"):
        return "disabled"
    if blocked:
        return "blocked"
    if f.steps:
        return "transition"
    if state.mode != "lit":
        return "dark"
    if point.score < opt.peak_threshold:
        return "below_threshold"
    locks = protected(state)
    if (
        (point.dominant == "intimacy" and "kelvin" in locks)
        or (point.dominant == "pressure" and "dark_percent" in locks)
        or (point.dominant == "tension" and "ratio_tenths" in locks and "softness" in locks)
    ):
        return "protected"
    return None


def _choose(
    points: list[Sample],
    tops: tuple[int, ...],
    lighting: LightingPlan,
    opt: GradeOptions,
    blocked: bool,
    quota: int,
    normal: dict[int, GradePoint],
) -> tuple[dict[int, Gate], dict[int, GradePoint]]:
    # A lighting cue is an editorial recommendation. No file access, randomness or flashing.
    candidates = set(tops)
    gates: dict[int, Gate] = {}
    ranked = []
    looks: dict[int, GradePoint] = {}
    for index, point in enumerate(points):
        frame = point.frame
        fid = frame.frame_id
        requested = point.edit is not None and point.edit.accent == "request"
        reason = _eligible(point, lighting, opt, blocked)
        if reason:
            gates[fid] = reason
        elif requested or fid in candidates:
            # A candidate can be assessed independently: the next fragment is
            # necessarily unaccented. Check both ramps before spending any quota.
            state = lighting.state(frame.closing.state_id)
            opening = normal[fid - 1] if index else original(state)
            look = recommend(
                state,
                point.end,
                opening,
                frame.end_ms - frame.start_ms,
                opt.strength,
                _ACCENTS[point.dominant],
            )
            if index + 1 < len(points):
                following = points[index + 1].frame
                look = returnable(
                    look, normal[following.frame_id], following.end_ms - following.start_ms
                )
            if look == normal[fid]:
                gates[fid] = "limited"
                continue
            looks[fid] = look
            ranked.append((not requested, -point.score, fid, point.frame))
        else:
            gates[fid] = "ordinary"
    chosen: list[FrameLighting] = []
    for _, _, fid, f in sorted(ranked, key=lambda x: x[:3]):
        if any(abs(f.shot_id - other.shot_id) <= 1 for other in chosen):
            gates[fid] = "adjacent"
        elif any(
            max(f.start_ms, other.start_ms) - min(f.end_ms, other.end_ms) < opt.gap_ms
            for other in chosen
        ):
            gates[fid] = "cooldown"
        elif len(chosen) >= quota:
            gates[fid] = "quota"
        else:
            chosen.append(f)
            gates[fid] = "selected"
    return gates, looks


def _normal(points: list[Sample], lighting: LightingPlan, strength: int) -> dict[int, GradePoint]:
    normal: dict[int, GradePoint] = {}
    for index, point in enumerate(points):
        f = point.frame
        state = lighting.state(f.closing.state_id)
        if f.steps or not strength:
            normal[f.frame_id] = original(state)
        else:
            prior = normal[f.frame_id - 1] if index else original(state)
            normal[f.frame_id] = recommend(
                state, point.end, prior, f.end_ms - f.start_ms, strength, None
            )
    return normal


def _compile(lighting: LightingPlan, opt: GradeOptions) -> GradeTrack:
    if opt.expected_context and opt.expected_context != lighting.context_digest:
        raise ValueError("调节表与当前照明方案不匹配，请重新核对原片号")
    edits = {edit.frame_id: edit for edit in opt.edits}
    if any(k > len(lighting.frames) for k in edits):
        raise ValueError("人工调节指定了不存在的 F 原文片")
    signals = extract_signals(lighting)
    if len(signals) != len(lighting.frames):
        raise ValueError("情绪记录与原文片数量不一致")
    blocked = {issue.scene for issue in lighting.errors}
    frames: list[GradeFrame] = []
    scenes = []
    issues = []
    for scene in lighting.track.scenes:
        points = []
        previous = BASE
        for fid in scene.frame_ids:
            point = sample(lighting.frame(fid), signals[fid - 1], previous, edits.get(fid), opt)
            points.append(point)
            previous = point.end
        tops = peaks(points, opt.peak_threshold)
        top_set = set(tops)
        # At most one slot per four C shots (rounded up), additionally bounded by user limit.
        quota = (
            min(opt.max_accents, (len({p.frame.shot_id for p in points}) + 3) // 4)
            if opt.strength
            else 0
        )
        normal = _normal(points, lighting, 0 if scene.scene in blocked else opt.strength)
        gates, looks = _choose(points, tops, lighting, opt, scene.scene in blocked, quota, normal)
        selected = []
        prior: GradePoint | None = None
        for point in points:
            f = point.frame
            fid = f.frame_id
            gate = gates[fid]
            first = lighting.state(f.opening.state_id)
            last = lighting.state(f.closing.state_id)
            opening = prior if prior is not None else original(first)
            if opening.state_id != first.state_id:
                raise ValueError("同场相邻片照明状态断开")
            accent = _ACCENTS[point.dominant] if gate == "selected" else None
            # No timestamp is invented for an intra-piece switch. Hold its source anchors;
            # the next stable fragment ramps from the actual closing setup, not a pre-cut look.
            steps = tuple(original(lighting.state(s)) for s in f.steps)
            closing = looks[fid] if accent else normal[fid]
            if accent:
                selected.append(fid)
            elif point.edit and point.edit.accent == "request":
                issues.append(GradeIssue(frame_id=fid, code=gate, detail=GATES[gate]))
            frames.append(
                GradeFrame(
                    frame_id=fid,
                    episode=f.episode,
                    scene=f.scene,
                    group_id=f.group_id,
                    shot_id=f.shot_id,
                    timing_id=f.timing_id,
                    source_line=f.source_line,
                    part=f.part,
                    start_ms=f.start_ms,
                    end_ms=f.end_ms,
                    signal=point.signal,
                    target=point.target,
                    start=point.start,
                    end=point.end,
                    manual=point.edit is not None,
                    dominant=point.dominant,
                    peak=fid in top_set,
                    gate=gate,
                    accent=accent,
                    opening=opening,
                    steps=steps,
                    closing=closing,
                    protected=protected(last),
                )
            )
            prior = closing
        scenes.append(
            GradeScene(
                scene=scene.scene,
                episode=scene.episode,
                frame_ids=scene.frame_ids,
                peaks=tops,
                accents=tuple(selected),
                quota=quota,
            )
        )
    return GradeTrack(frames=tuple(frames), scenes=tuple(scenes), issues=tuple(issues))


def _digest(lighting: LightingPlan, settings: GradeOptions) -> str:
    return digest(
        "grade/1.0\n" + lighting.context_digest + "\n" + settings.model_dump_json(exclude_none=True)
    )


class GradePlan(ContractModel):
    kind: Literal["jiang-theatre-grade-plan"]
    schema_version: Literal["1.0"]
    rules_version: Literal["1.0"]
    lighting: LightingPlan
    options: GradeOptions
    context_digest: Digest
    track: GradeTrack

    @property
    def frames(self) -> tuple[GradeFrame, ...]:
        return self.track.frames

    @property
    def total_ms(self) -> int:
        return self.lighting.total_ms

    def frame(self, frame_id: int) -> GradeFrame:
        if type(frame_id) is not int or not 1 <= frame_id <= len(self.frames):
            raise ValueError("原文片 F 不存在")
        return self.frames[frame_id - 1]

    def scene(self, number: int) -> GradeScene:
        if type(number) is not int or not 1 <= number <= len(self.track.scenes):
            raise ValueError("指定的场次不存在")
        return self.track.scenes[number - 1]

    def require_clear(self) -> None:
        if self.track.issues:
            first = self.track.issues[0]
            raise ValueError(f"F{first.frame_id} 人工强调未采用：{first.detail}")
        self.lighting.require_clear()

    def verify_lighting(self, other: LightingPlan) -> None:
        if other != self.lighting:
            raise ValueError("所选照明轨道与影调方案的父版本不一致")

    @model_validator(mode="after")
    def replay(self) -> Self:
        if self.context_digest != _digest(self.lighting, self.options):
            raise ValueError("影调参数或照明版本摘要不一致")
        if self.track != _compile(self.lighting, self.options):
            raise ValueError("依据、灯态、三轴曲线、强调或时钟与重放不一致")
        return self


def build_grade_plan(
    source: LightingPlan | DirectorBook | ProductionPlan | str,
    *,
    options: GradeOptions | None = None,
    strict: bool = False,
) -> GradePlan:
    if not isinstance(source, (LightingPlan, DirectorBook, ProductionPlan, str)):
        raise ValueError("请提供照明方案、导演本、生产计划或剧本正文")
    if type(strict) is not bool or (options is not None and not isinstance(options, GradeOptions)):
        raise ValueError("影调设置或严格模式类型错误")
    # Library callers can pass a model_copy(update=...) that bypassed Pydantic.
    # Check inherited clocks, cues and indices before using any as lookup keys.
    lighting = (
        LightingPlan.model_validate(source.model_dump(mode="python"))
        if isinstance(source, LightingPlan)
        else build_lighting_plan(source)
    )
    settings = (
        GradeOptions.model_validate(options.model_dump(mode="python"))
        if options is not None
        else GradeOptions()
    )
    plan = GradePlan(
        kind="jiang-theatre-grade-plan",
        schema_version="1.0",
        rules_version="1.0",
        lighting=lighting,
        options=settings,
        context_digest=_digest(lighting, settings),
        track=_compile(lighting, settings),
    )
    if strict:
        plan.require_clear()
    return plan
