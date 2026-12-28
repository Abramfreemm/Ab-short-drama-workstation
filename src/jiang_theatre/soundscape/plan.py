"""Follow the active cut and spend only the slack inside the current speech piece."""

from __future__ import annotations

from collections import defaultdict
from itertools import groupby
from typing import Literal, Self

from pydantic import model_validator

from jiang_theatre.acting import ActingPlan, build_acting_plan
from jiang_theatre.blocking.inputs import roster
from jiang_theatre.director import DirectorBook
from jiang_theatre.grading import GradePlan
from jiang_theatre.illumination import LightingPlan
from jiang_theatre.models import ContractModel
from jiang_theatre.pacing import PRESETS
from jiang_theatre.production import ProductionPlan
from jiang_theatre.production.contracts import ProductionPiece
from jiang_theatre.provenance import Digest, SourceMap, digest
from jiang_theatre.soundscape.contracts import (
    Basis,
    DeliveryNote,
    SoundEdit,
    SoundFrame,
    SoundIssue,
    SoundOptions,
    SoundTrack,
    Tone,
    VoiceMark,
    VoiceWindow,
    rate,
)
from jiang_theatre.soundscape.evidence import SoundCue, extract_sound_cues
from jiang_theatre.soundscape.rhythm import negative_mask, pauses, stress
from jiang_theatre.soundscape.voices import advice, route, tone_for, voice_marks
from jiang_theatre.timing.meter import Estimate


def _window(p: ProductionPiece, e: Estimate, gap: int) -> VoiceWindow:
    """3B owns the minima and fixed costs; 3F owns the actual number of milliseconds."""
    duration = p.end_ms - p.start_ms
    gap = gap if p.kind == "dialogue" else 0
    fixed = e.reaction_ms + e.pause_ms
    spoken = p.kind == "dialogue" and e.natural_ms > fixed
    marks = (
        pauses(p.text, offset=p.span[0], budget_ms=e.pause_ms - gap) if p.kind == "dialogue" else ()
    )
    speech = duration - fixed if spoken else 0
    natural = e.natural_ms - fixed if spoken else 0
    return VoiceWindow(
        reaction_ms=e.reaction_ms,
        pauses=marks,
        gap_ms=gap,
        speech_ms=speech,
        minimum_speech_ms=e.minimum_ms - fixed if spoken else 0,
        natural_speech_ms=natural,
        other_ms=duration - e.reaction_ms - speech - gap - sum(m.ms for m in marks),
        extra_ms=0,
        rate_percent=rate(natural, speech),
    )


def _extend(w: VoiceWindow, extra: int) -> VoiceWindow:
    first, *rest = w.pauses
    new = first.model_copy(update={"ms": first.ms + extra})
    speech = w.speech_ms - extra
    return w.model_copy(
        update={
            "speech_ms": speech,
            "rate_percent": rate(w.natural_speech_ms, speech),
            "pauses": (new, *rest),
            "extra_ms": extra,
        }
    )


def _rejection(
    e: SoundEdit,
    rows: list[tuple[ProductionPiece, VoiceWindow]],
    locked: set[int],
    enabled: bool,
    explicit: str | None,
) -> SoundIssue | None:
    for p, w in rows:
        if e.disable:
            continue
        if not enabled or not p.speaker_id or not w.speech_ms or p.shot_id in locked:
            return SoundIssue(
                frame_id=p.frame_id,
                code="protected",
                detail="关闭、锁镜、身份待核或无发声预算，未采用该范围的调节。",
            )
        if e.tone and explicit and e.tone != explicit:
            return SoundIssue(
                frame_id=p.frame_id, code="conflict", detail="指定语气与原发言人的明示语气冲突。"
            )
        if e.extra_ms:
            if not w.pauses:
                return SoundIssue(
                    frame_id=p.frame_id, code="no_pause", detail="本片无可延长的原有标点停顿。"
                )
            if w.speech_ms - e.extra_ms < w.minimum_speech_ms:
                return SoundIssue(
                    frame_id=p.frame_id,
                    code="budget",
                    detail=f"本片最多可让出 {w.speech_ms - w.minimum_speech_ms} ms，不能挪用相邻片或突破可播下限。",
                )
    return None


def _delivery(
    p: ProductionPiece,
    w: VoiceWindow,
    acting: ActingPlan,
    *,
    tone: Tone,
    basis: Basis,
    edit: SoundEdit | None,
    masked: str,
    final: bool,
    breath_written: bool,
) -> DeliveryNote:
    style = edit.tone if edit and edit.tone else tone
    peak = (
        None
        if edit and edit.no_stress
        else stress(
            p.text,
            offset=p.span[0],
            cues=acting.grade.frame(p.frame_id).signal.cues,
            manual=edit.stress if edit else None,
            negative_text=masked[slice(*p.span)],
        )
    )
    breath: Literal["as_written", "continuous", "at_pause", "none"] = "none"
    if breath_written:
        breath = "as_written"
    elif w.speech_ms >= 2500 and any(
        m.span[0] > p.span[0] and m.span[1] < p.span[1] for m in w.pauses
    ):
        breath = "at_pause"
    elif not final and not any(m.span[1] == p.span[1] for m in w.pauses):
        breath = "continuous"
    return DeliveryNote(
        tone=style,
        basis="manual" if edit and edit.tone else basis,
        stress=peak,
        instruction=advice(style, p.part, final),
        breath=breath,
    )


def _compile(acting: ActingPlan, opt: SoundOptions, marks: tuple[VoiceMark, ...]) -> SoundTrack:
    if opt.expected_context and opt.expected_context != _input_digest(acting, marks):
        raise ValueError("声音表与所选表演版本或原稿声源标记不一致")
    book = acting.grade.lighting.book
    base = book.base.blocking
    timing = base.camera.timing
    registry = roster(base.camera, base.cast, base.pack)
    cut = book.current
    rows = {r.line_id: r for unit in timing.beats.units for r in unit.lines}
    if marks and [m.source_line for m in marks] != [
        r.source_line for r in rows.values() if r.voice == "vo" and r.emotion == "画外音"
    ]:
        raise ValueError("原稿署名位置与旧版画外音记录不一致")
    tags = {m.source_line: m.marker for m in marks}
    effects: dict[int, list[SoundCue]] = defaultdict(list)
    for cue in extract_sound_cues(acting):
        effects[cue.frame_id].append(cue)
    locked = set(cut.locks)
    gap = round(PRESETS[timing.options.pace_mode].gap * 1000)
    edits_by_line = {e.source_line: e for e in opt.edits if e.source_line}
    edits_by_frame = {e.frame_id: e for e in opt.edits if e.frame_id}
    frames = []
    issues = []
    quotes: list[str] = []
    scene = 0
    pieces = (p for g in cut.groups for p in g.pieces)
    pairs = zip(pieces, timing.iter_pieces(), strict=True)
    for lid, line in groupby(pairs, key=lambda pair: pair[0].line_id):
        row = rows[lid]
        parts = [(p, _window(p, t.estimate, gap if t.cut == "line_end" else 0)) for p, t in line]
        first = acting.frame(parts[0][0].frame_id)
        if first.scene != scene:
            quotes.clear()
            scene = first.scene
        quoted = bool(quotes)
        masked = negative_mask(row.text, quotes)
        owner = registry.resolve(first.scene, row.speaker) if row.speaker else None
        tone, basis = tone_for(row, first, owner, quoted=quoted)
        breath_written = any(c.kind == "breath" for c in effects[first.frame_id])
        marker = tags.get(row.source_line)
        mode = route(row, marker, first.channel)
        whole = edits_by_line.pop(row.source_line, None)
        if whole and any(p.frame_id in edits_by_frame for p, w in parts):
            raise ValueError("同一行不能同时提交整行和单片调节")
        explicit = tone if basis == "explicit" else None
        if whole:
            if row.kind != "dialogue":
                raise ValueError("声音调节只能指定对白行")
            issue = _rejection(whole, parts, locked, opt.enabled, explicit)
            if issue:
                issues.append(issue)
                whole = None
        for p, w in parts:
            fid = p.frame_id
            f = acting.frame(fid)
            final = p.span[1] == len(row.text)
            edit = edits_by_frame.pop(fid, None)
            if edit:
                if p.kind != "dialogue":
                    raise ValueError("声音调节不能将动作片变成对白")
                # Invalid coordinates are structural errors even if the request is also over budget.
                if edit.stress:
                    stress(p.text, offset=p.span[0], cues=(), manual=edit.stress)
                issue = _rejection(edit, [(p, w)], locked, opt.enabled, explicit)
                if issue:
                    issues.append(issue)
                    edit = None
            else:
                edit = whole
            if edit and edit.extra_ms:
                w = _extend(w, edit.extra_ms)
            note = None
            is_locked = p.shot_id in locked
            if (
                w.speech_ms
                and p.speaker_id
                and opt.enabled
                and not is_locked
                and not (edit and edit.disable)
            ):
                note = _delivery(
                    p,
                    w,
                    acting,
                    tone=tone,
                    basis=basis,
                    edit=edit,
                    masked=masked,
                    final=final,
                    breath_written=breath_written,
                )
            frames.append(
                SoundFrame(
                    frame_id=fid,
                    group_id=f.group_id,
                    shot_id=p.shot_id,
                    timing_id=p.timing_id,
                    episode=f.episode,
                    scene=f.scene,
                    source_line=p.source_line,
                    line_id=lid,
                    part=p.part,
                    span=p.span,
                    start_ms=p.start_ms,
                    end_ms=p.end_ms,
                    text=p.text,
                    content="speech"
                    if w.speech_ms
                    else (
                        "hold"
                        if p.kind == "dialogue" or any(c.kind == "silence" for c in effects[fid])
                        else "action"
                    ),
                    speaker=p.speaker,
                    speaker_id=p.speaker_id,
                    audio_number=p.audio_number,
                    channel=p.channel,
                    route=mode,
                    marker=marker,
                    direction=p.emotion,
                    continued_from=fid - 1 if p.part > 1 and p.kind == "dialogue" else None,
                    continues=not final and p.kind == "dialogue",
                    locked=is_locked,
                    manual=edit is not None,
                    window=w,
                    cues=tuple(effects[fid]),
                    delivery=note,
                )
            )
    if edits_by_line or edits_by_frame:
        raise ValueError("规范行或原文片不存在")
    return SoundTrack(frames=tuple(frames), issues=tuple(issues))


def _input_digest(acting: ActingPlan, marks: tuple[VoiceMark, ...]) -> str:
    return digest(
        "sound-input/1.0\n"
        + acting.context_digest
        + "\n"
        + "\n".join(m.model_dump_json() for m in marks)
    )


def _digest(parent: str, opt: SoundOptions) -> str:
    return digest("sound/1.0\n" + parent + "\n" + opt.model_dump_json(exclude_none=True))


class SoundPlan(ContractModel):
    kind: Literal["jiang-theatre-sound-plan"]
    schema_version: Literal["1.0"]
    rules_version: Literal["1.0"]
    acting: ActingPlan
    marks: tuple[VoiceMark, ...]
    options: SoundOptions
    context_digest: Digest
    track: SoundTrack

    @property
    def input_digest(self) -> str:
        return _input_digest(self.acting, self.marks)

    @property
    def total_ms(self) -> int:
        return self.acting.total_ms

    @property
    def frames(self) -> tuple[SoundFrame, ...]:
        return self.track.frames

    def frame(self, frame_id: int) -> SoundFrame:
        if type(frame_id) is not int or not 1 <= frame_id <= len(self.frames):
            raise ValueError("声音片 F 不存在")
        return self.frames[frame_id - 1]

    def retune(self, options: SoundOptions, *, strict: bool = False) -> SoundPlan:
        if not isinstance(options, SoundOptions) or type(strict) is not bool:
            raise ValueError("声音调节参数无效")
        parent = SoundPlan.model_validate(self.model_dump(mode="python"))
        return _assemble(parent.acting, parent.marks, SoundOptions.model_validate(options), strict)

    def require_clear(self) -> None:
        if self.track.issues:
            issue = self.track.issues[0]
            raise ValueError(f"F{issue.frame_id} 声音调节未通过：{issue.detail}")
        self.acting.require_clear()

    def verify_acting(self, acting: ActingPlan) -> None:
        if self.acting != acting:
            raise ValueError("声音计划与指定的表演父版本不一致")

    def verify_source(self, text: str, *, source_map: SourceMap | None = None) -> None:
        base = self.acting.grade.lighting.book.base
        if base.blocking.camera.timing.beats.source_map != source_map:
            raise ValueError("原件来源映射与声音计划不符")
        markers = voice_marks(self.acting, text)
        if self.marks and markers != self.marks:
            raise ValueError("原件署名与声音计划不符")

    @model_validator(mode="after")
    def replay(self) -> Self:
        if self.context_digest != _digest(self.input_digest, self.options):
            raise ValueError("声音输入或设置摘要不符")
        if self.track != _compile(self.acting, self.options, self.marks):
            raise ValueError("声源、时钟、原词或建议重放不一致")
        return self


def build_sound_plan(
    source: ActingPlan | GradePlan | LightingPlan | DirectorBook | ProductionPlan | str,
    *,
    original: str | None = None,
    options: SoundOptions | None = None,
    strict: bool = False,
) -> SoundPlan:
    if type(strict) is not bool or (options is not None and not isinstance(options, SoundOptions)):
        raise ValueError("声音调节表或严格模式类型错误")
    if original is not None and not isinstance(original, str):
        raise ValueError("原稿必须是规范文本")
    if isinstance(source, str):
        if original is not None:
            raise ValueError("裸剧本不能另配一份原稿")
        original = source
    acting = (
        ActingPlan.model_validate(source.model_dump(mode="python"))
        if isinstance(source, ActingPlan)
        else build_acting_plan(source)
    )
    opt = SoundOptions.model_validate(options) if options is not None else SoundOptions()
    marks = voice_marks(acting, original) if original is not None else ()
    return _assemble(acting, marks, opt, strict)


def _assemble(
    acting: ActingPlan, marks: tuple[VoiceMark, ...], opt: SoundOptions, strict: bool
) -> SoundPlan:
    plan = SoundPlan(
        kind="jiang-theatre-sound-plan",
        schema_version="1.0",
        rules_version="1.0",
        acting=acting,
        marks=marks,
        options=opt,
        context_digest=_digest(_input_digest(acting, marks), opt),
        track=_compile(acting, opt, marks),
    )
    if strict:
        plan.require_clear()
    return plan
