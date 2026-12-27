"""Local camera overrides, anchored to the original C/T sequence and 3D evidence."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from itertools import chain
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, ValidationError, model_validator

from jiang_theatre.blocking.contracts import StageFrame
from jiang_theatre.blocking.inputs import Roster, roster
from jiang_theatre.camera.contracts import Angle, Audio, CameraShot, Focus, Move, Purpose, Size
from jiang_theatre.camera.coverage import _BACK, Partner
from jiang_theatre.models import ContractModel, SourceLine
from jiang_theatre.production.plan import ProductionPlan
from jiang_theatre.provenance import Positive
from jiang_theatre.timing.schedule import fit_lengths


class Subject(ContractModel):
    model_config = ConfigDict(hide_input_in_errors=True, revalidate_instances="always")

    kind: Literal["person", "reaction", "prop", "speaker", "listener", "pair", "environment"]
    name: Annotated[str, Field(strict=True, min_length=1, pattern=r"\S")] | None = None

    @model_validator(mode="after")
    def check_name(self) -> Self:
        if (self.kind in ("speaker", "environment")) != (self.name is None):
            raise ValueError("发言人和环境不指定姓名，其他主体须指定原名")
        return self


class ShotEdit(ContractModel):
    model_config = ConfigDict(hide_input_in_errors=True, revalidate_instances="always")

    shot_id: Positive
    size: Size | None = None
    angle: Angle | None = None
    movement: Move | None = None
    duration_ms: Positive | None = None
    subject: Subject | None = None

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        if all(
            x is None
            for x in (self.size, self.angle, self.movement, self.duration_ms, self.subject)
        ):
            raise ValueError("每项镜头修改至少指定一个变更")
        return self


def _source(shot: CameraShot) -> tuple[object, ...]:
    return (
        shot.shot_id,
        shot.episode,
        shot.scene,
        shot.segment_id,
        shot.timing_ids,
        shot.source_lines,
        shot.establishing,
        shot.speaker,
        shot.cues,
    )


def _lengths(
    base: ProductionPlan, shots: tuple[CameraShot, ...], edits: dict[int, ShotEdit]
) -> Iterator[tuple[int, ...]]:
    """One forward pass; never fit a segment or the rest of the episode to pay for a cut."""
    camera = base.blocking.camera
    if len(shots) != len(camera.shots):
        raise ValueError("摄影镜数与原计划不符")
    timing = camera.timing
    slots = timing.shots  # Computed property: flatten exactly once, not once per C or T.
    limits = {e.episode: max(e.target_ms, e.duration_ms) for e in timing.episodes}
    episodes: Counter[int] = Counter()
    segments: Counter[int] = Counter()
    for original, shot in zip(camera.shots, shots, strict=True):
        if shot is not original and (
            not isinstance(shot, CameraShot)
            or type(shot.start_ms) is not int
            or type(shot.end_ms) is not int
            or _source(shot) != _source(original)
        ):
            raise ValueError("摄影镜号、时码、集场、排时引用或原文依据与基线不符")
        edit = edits.get(shot.shot_id)
        length = edit.duration_ms if edit and edit.duration_ms is not None else shot.duration_ms
        pieces = [p for t in original.timing_ids for p in slots[t - 1].pieces]
        if length == original.duration_ms:
            # Global 3B rounding may differ from a fresh fit over only this shot.
            values = tuple(p.duration_ms for p in pieces)
        else:
            values = tuple(fit_lengths([p.estimate for p in pieces], length))
            if sum(values) != length:
                raise ValueError("镜长超出本镜原文片的可播下限或自然时长")
        episodes[shot.episode] += length
        segments[shot.segment_id] += length
        if episodes[shot.episode] > limits[shot.episode]:
            raise ValueError("镜长调整超过本集排时预算")
        if segments[shot.segment_id] > timing.options.segment_ms:
            raise ValueError("镜长调整超过原排时分段容量")
        yield values


def piece_lengths(base: ProductionPlan, shots: tuple[CameraShot, ...]) -> tuple[int, ...]:
    """Replay frame durations from shot durations alone, in the original 3D order."""
    return tuple(chain.from_iterable(_lengths(base, shots, {})))


def _frame_key(frame: StageFrame) -> tuple[object, ...]:
    return (
        frame.episode,
        frame.scene,
        frame.segment_id,
        frame.shot_id,
        frame.timing_id,
        frame.line_id,
        frame.source_line,
        frame.part,
        frame.span,
    )


def _require_present(frames: tuple[StageFrame, ...], name: str) -> None:
    if not all(any(a.name == name for a in f.actors) for f in frames):
        raise ValueError("人物须使用调度原名并在本镜每片都在场")


def _subject(
    original: CameraShot,
    current: CameraShot,
    frames: tuple[StageFrame, ...],
    target: Subject,
    angle: Angle,
    recent: dict[str, Partner],
    registry: Roster,
) -> tuple[Purpose, Focus, Audio]:
    kind, name = target.kind, target.name
    speaker = original.speaker

    def canonical(label: str) -> str:
        return registry.resolve(original.scene, label)

    onsite = original.audio in ("同期", "画外续声")
    if kind == "environment":
        if onsite:
            raise ValueError("现场对白不能以环境镜替换原声源")
        if original.focus.role == "environment":
            return original.purpose, original.focus, original.audio
        space = Focus(role="environment", label=f"场 {original.scene} 环境")
        return ("留白" if original.audio == "无对白" else original.purpose), space, original.audio
    if not onsite and original.audio != "无对白":
        raise ValueError("画外、远端、混合或未署名声音不能据此指定出镜主体")
    if kind == "prop" and name:
        if not any(c.kind in ("prop", "interaction") and c.excerpt == name for c in original.cues):
            raise ValueError("道具缺少本镜动作或括注中的原词依据")
        return "道具", Focus(role="prop", label=name), "画外续声" if onsite else "无对白"
    if name:
        _require_present(frames, name)
    if not onsite or not speaker:
        if kind not in ("person", "reaction") or not name:
            raise ValueError("本镜没有实名现场发言人")
        literal = next(
            (
                c.excerpt
                for c in original.cues
                if c.kind == "actor" and canonical(c.excerpt) == name
            ),
            None,
        )
        if not literal:
            raise ValueError("动作或反应主体缺少本镜姓名依据")
        return (
            ("反应" if kind == "reaction" else "动作"),
            Focus(role="actor", label=literal),
            "无对白",
        )

    _require_present(frames, canonical(speaker))
    if kind == "speaker" or (kind in ("person", "reaction") and name == canonical(speaker)):
        if original.focus.role == "speaker":
            focus = original.focus
            purpose = original.purpose
        else:
            focus = Focus(role="speaker", label=speaker)
            purpose = "发言"
        if angle == "过肩" and not focus.partner:
            # A selected pair or listener names the foreground; never guess from the cast.
            old = current.focus
            other = old.label if old.role == "listener" else old.partner
            if not other or other not in recent:
                raise ValueError("过肩机位须有明确的现场对手")
            focus = Focus(
                role="speaker", label=speaker, partner=other, context_id=recent[other].timing_id
            )
            purpose = "反打"
        return ("反应" if kind == "reaction" else purpose), focus, "同期"
    if not name or name == canonical(speaker):
        raise ValueError("听者或同框对手不能是当前发言人")
    if (
        kind == "pair"
        and any(
            c.kind == "actor" and c.field == "emotion" and c.excerpt == name for c in original.cues
        )
        and any(
            e.kind == "gaze" and e.field == "emotion" and e.actor == speaker and e.target == name
            for f in frames
            for e in f.events
        )
    ):
        return "双人关系", Focus(role="pair", label=speaker, partner=name), "同期"
    if name not in recent:
        raise ValueError("听者或对手缺少本场近期实名发言依据")
    context = recent[name].timing_id
    if kind == "pair":
        return (
            "双人关系",
            Focus(role="pair", label=speaker, partner=name, context_id=context),
            "同期",
        )
    listener = Focus(role="listener", label=name, partner=speaker, context_id=context)
    return ("反应" if kind == "reaction" else "听者"), listener, "画外续声"


def _check_direction(
    shot: CameraShot, frames: tuple[StageFrame, ...], rows: dict[int, SourceLine], registry: Roster
) -> None:
    """Don't transfer a camera direction from another player in the same shot."""
    focus = shot.focus

    def name(label: str | None) -> str:
        return registry.resolve(shot.scene, label) if label else ""

    subjects = (
        {name(focus.label)} if focus.role in ("speaker", "actor", "listener", "pair") else set()
    )
    if focus.partner and (focus.role == "pair" or shot.angle == "过肩"):
        _require_present(frames, name(focus.partner))
        subjects.add(name(focus.partner))
    if shot.angle == "过肩" and shot.duration_ms < 1500:
        raise ValueError("过肩机位需要足够镜长交代前景")
    if (
        shot.angle != "背面"
        and subjects
        and (
            (
                name(shot.speaker) in subjects
                and any(_BACK.search(rows[f.line_id].emotion or "") for f in frames)
            )
            or any(
                e.kind == "turn" and name(e.actor) in subjects and _BACK.search(e.excerpt)
                for f in frames
                for e in f.events
            )
        )
    ):
        raise ValueError("不能违背原文明示的背对镜头方向")
    if shot.angle == "主观" and not any(
        e.kind == "gaze"
        and name(e.target) == name(focus.label)
        and any(a.name == name(e.actor) for a in f.actors)
        for f in frames
        for e in f.events
    ):
        raise ValueError("主观机位需要本镜在场观察者对该主体的视线依据")
    if (
        shot.movement == "跟拍"
        and subjects
        and not any(
            e.kind in ("enter", "move", "exit")
            and name(e.actor) in subjects
            and any(
                c.kind == "motion"
                and c.line_id == e.line_id
                and c.field == e.field
                and e.span[0] <= c.span[0] < c.span[1] <= e.span[1]
                for c in shot.cues
            )
            for f in frames
            for e in f.events
        )
    ):
        raise ValueError("跟拍位移必须属于本镜取景人物")


def _design(shot: CameraShot) -> tuple[object, ...]:
    return (
        shot.purpose,
        shot.focus,
        shot.audio,
        shot.size,
        shot.angle,
        shot.movement,
        shot.duration_ms,
    )


def _shift(shot: CameraShot, start: int) -> CameraShot:
    if shot.start_ms == start:
        return shot
    return CameraShot.model_validate(
        {**vars(shot), "start_ms": start, "end_ms": start + shot.duration_ms}
    )


def _check_current(
    original: CameraShot, shot: CameraShot, frames: tuple[StageFrame, ...], registry: Roster
) -> None:
    """Direct callers can supply model_copy updates that skipped field validation."""
    if (
        not isinstance(shot.focus, Focus)
        or CameraShot.model_validate({**vars(shot), "focus": vars(shot.focus)}) != shot
    ):
        raise ValueError("当前镜头设计无效")
    channels = ("同期", "画外续声")
    if shot.audio != original.audio and not (shot.audio in channels and original.audio in channels):
        raise ValueError("不能替换现场、画外或远端声音来源")
    if shot.focus != original.focus:
        if shot.focus.role in ("speaker", "listener", "pair") and shot.audio not in channels:
            raise ValueError("对话构图需要现场发言人")
        if shot.focus.role in ("actor", "speaker", "listener", "pair"):
            _require_present(frames, registry.resolve(shot.scene, shot.focus.label))
        if shot.focus.partner:
            _require_present(frames, registry.resolve(shot.scene, shot.focus.partner))


def _edit(
    original: CameraShot,
    current: CameraShot,
    frames: tuple[StageFrame, ...],
    edit: ShotEdit,
    start: int,
    recent: dict[str, Partner],
    rows: dict[int, SourceLine],
    registry: Roster,
) -> CameraShot:
    size = edit.size or current.size
    angle = edit.angle or current.angle
    move = edit.movement or current.movement
    duration = edit.duration_ms or current.duration_ms
    purpose, focus, audio = current.purpose, current.focus, current.audio
    if edit.subject:
        purpose, focus, audio = _subject(
            original, current, frames, edit.subject, angle, recent, registry
        )
    design = purpose, focus, audio, size, angle, move, duration
    if design == _design(current):
        raise ValueError("本项未实际改变镜头设计或时长")
    if design == _design(original):
        return _shift(original, start)
    result = CameraShot(
        shot_id=original.shot_id,
        episode=original.episode,
        scene=original.scene,
        segment_id=original.segment_id,
        timing_ids=original.timing_ids,
        source_lines=original.source_lines,
        start_ms=start,
        end_ms=start + duration,
        establishing=original.establishing,
        purpose=purpose,
        focus=focus,
        speaker=original.speaker,
        audio=audio,
        size=size,
        angle=angle,
        movement=move,
        cues=original.cues,
        reasons=(
            f"人工构图建议：{purpose}；声音为{audio}，沿用原声源，不添加情绪或动作。",
            f"人工取景：{size}、{angle}，运镜为{move}。",
            f"本镜采用 {duration} 毫秒，保留全部原文片、词位和顺序。",
        ),
    )
    _check_direction(result, frames, rows, registry)
    return result


def edit_shots(
    base: ProductionPlan,
    current: tuple[CameraShot, ...],
    frames: tuple[StageFrame, ...],
    edits: tuple[ShotEdit, ...],
    *,
    registry: Roster | None = None,
) -> tuple[CameraShot, ...]:
    """Apply a batch atomically; the return value is not a replacement CameraPlan."""
    changes: dict[int, ShotEdit] = {}
    for item in edits:
        edit = ShotEdit.model_validate(item)
        if edit.shot_id > len(current) or edit.shot_id in changes:
            raise ValueError("摄影镜号不存在或重复")
        changes[edit.shot_id] = edit
    stage = base.blocking
    registry = registry or roster(stage.camera, stage.cast, stage.pack)
    if len(frames) != len(stage.frames):
        raise ValueError("调度片数与基线不符")
    rows = {r.line_id: r for unit in stage.camera.timing.beats.units for r in unit.lines}
    result: list[CameraShot] = []
    recent: dict[str, Partner] = {}
    moves: Counter[int] = Counter()
    cursor = offset = old_cursor = 0
    fitted = _lengths(base, current, changes)
    for original, shot, lengths in zip(stage.camera.shots, current, fitted, strict=True):
        if shot.start_ms != old_cursor:
            raise ValueError("当前摄影时码不连续")
        old_cursor = shot.end_ms
        stop = offset + len(lengths)
        local = frames[offset:stop]
        for f, source in zip(local, stage.frames[offset:stop], strict=True):
            if f is not source and (
                _frame_key(f) != _frame_key(source)
                or tuple(a.name for a in f.actors) != tuple(a.name for a in source.actors)
                or f.events != source.events
            ):
                raise ValueError("调度片原序、集场、词位或现场人物与基线不符")
        offset = stop
        if shot.establishing:
            recent.clear()
        try:
            if shot is not original:
                _check_current(original, shot, local, registry)
            if shot.shot_id in changes:
                revised = _edit(
                    original, shot, local, changes[shot.shot_id], cursor, recent, rows, registry
                )
            elif (
                shot.start_ms != cursor
                and cursor == original.start_ms
                and (_design(shot) == _design(original) and shot.reasons == original.reasons)
            ):
                revised = original
            else:
                revised = _shift(shot, cursor)
        except ValidationError as exc:
            # Keep the rule, never Pydantic's echoed input (which can contain script cues).
            error = exc.errors(include_input=False, include_context=False, include_url=False)[0]
            rule = (
                error["msg"].removeprefix("Value error, ")
                if error["type"] == "value_error"
                else "镜头设计参数无效"
            )
            raise ValueError(f"C{original.shot_id}：{rule}") from None
        focus = revised.focus
        if focus.context_id:
            who = focus.label if focus.role == "listener" else focus.partner
            other = recent.get(who) if who else None
            if not other or focus.context_id != other.timing_id or cursor - other.end_ms > 6000:
                raise ValueError("对手须有本场前 6000 毫秒内的实名现场发言依据")
        if revised.movement != "固定":
            moves[shot.segment_id] += 1
            if moves[shot.segment_id] > 2 or (
                result and result[-1].scene == shot.scene and result[-1].movement != "固定"
            ):
                raise ValueError("同场不能连续运镜，单个排时段最多两次运镜")
        cursor = revised.end_ms
        if original.speaker and original.audio in ("同期", "画外续声"):
            person = Partner(original.speaker, original.timing_ids[-1], cursor)
            recent[original.speaker] = person
            recent[registry.resolve(original.scene, original.speaker)] = person
        result.append(revised)
    return tuple(result)
