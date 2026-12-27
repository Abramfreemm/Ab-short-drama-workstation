"""A replayable camera proposal, with no duplication of dialogue or historical bindings."""

from __future__ import annotations

from collections import Counter
from typing import Literal, Self

from pydantic import Field, model_validator

from jiang_theatre.beats import BeatPlan
from jiang_theatre.camera.contracts import CameraChange, CameraOptions, CameraShot, ChangeField
from jiang_theatre.camera.grammar import direct
from jiang_theatre.camera.visibility import is_remote
from jiang_theatre.models import ContractModel, EngineOptions, ParseResult
from jiang_theatre.provenance import Digest, SourceMap, digest
from jiang_theatre.timing import ShotTrace, TimedShot, TimingOptions, TimingPlan, build_timing_plan


def timing_fingerprint(timing: TimingPlan) -> str:
    return digest(timing.model_dump_json(exclude_none=True))


def _check_evidence(shot: CameraShot, slots: tuple[TimedShot, ...], timing: TimingPlan) -> None:
    pieces = [piece for slot in slots for piece in slot.pieces]
    if tuple(dict.fromkeys(p.source_line for p in pieces)) != shot.source_lines:
        raise ValueError("摄影镜的原文行序不符")
    if any(p.unit_id != pieces[0].unit_id for p in pieces):
        raise ValueError("摄影镜不能跨叙事单元")
    unit = timing.beats.units[int(pieces[0].unit_id[1:]) - 1]
    rows = {row.line_id: row for row in unit.lines}
    scene = timing.beats.scenes[shot.scene - 1]
    for cue in shot.cues:
        start, end = cue.span
        if cue.field == "header":
            if (
                not shot.establishing
                or cue.line_id is not None
                or cue.source_line != scene.source_line
            ):
                raise ValueError("场头线索不能跨场或进入非建立镜头")
            text = scene.header
        else:
            if (
                cue.line_id is None
                or cue.line_id not in rows
                or rows[cue.line_id].source_line != cue.source_line
            ):
                raise ValueError("摄影依据不属于这个单元")
            row = rows[cue.line_id]
            if cue.field == "emotion":
                if not any(p.line_id == cue.line_id and p.part == 1 for p in pieces):
                    raise ValueError("表演括注只能作为首片证据")
                text = row.emotion or ""
            else:
                if not any(
                    p.line_id == cue.line_id and p.span[0] <= start < end <= p.span[1]
                    for p in pieces
                ):
                    raise ValueError("摄影线索超出当前排时片")
                text = row.text
        if not 0 <= start < end <= len(text) or text[start:end] != cue.excerpt:
            raise ValueError("摄影依据不是原文对应区间的字面值")


class CameraPlan(ContractModel):
    kind: Literal["jiang-theatre-camera-plan"]
    schema_version: Literal["1.0"]
    rules_version: Literal["1.0"]
    timing_digest: Digest
    timing: TimingPlan
    options: CameraOptions
    shots: tuple[CameraShot, ...] = Field(min_length=1)

    @property
    def total_ms(self) -> int:
        return self.timing.total_ms

    @property
    def source_sha256(self) -> str:
        return self.timing.source_sha256

    @property
    def warnings(self) -> tuple[str, ...]:
        notes = list(self.timing.warnings)
        unexpected = sum(s.audio == "未署名" for s in self.shots)
        if unexpected:
            notes.append(f"有 {unexpected} 个未署名对白镜头，未指定可见人物。")
        if any(s.audio == "混合声源" for s in self.shots):
            notes.append("同一排时镜有声源切换，需按原片段括注核对声画衔接。")
        if any(s.movement == "小弧环绕" for s in self.shots):
            notes.append("小弧环绕为候选，执行前请核对人物站位和轴线。")
        return tuple(notes)

    @model_validator(mode="after")
    def verify(self) -> Self:
        if self.timing_digest != timing_fingerprint(self.timing):
            raise ValueError("排时版本不符")
        slots = self.timing.shots
        locations = [
            (ep.episode, seg.scene, seg.segment_id)
            for ep in self.timing.episodes
            for seg in ep.segments
            for _ in seg.shots
        ]
        covered = cursor = last_scene = 0
        moves: Counter[int] = Counter()
        for num, shot in enumerate(self.shots, 1):
            if (
                shot.shot_id != num
                or shot.timing_ids[0] != covered + 1
                or shot.timing_ids[-1] > len(slots)
            ):
                raise ValueError("镜号或排时引用有重复、遗漏、倒序或越界")
            stop = shot.timing_ids[-1]
            if any(
                loc != (shot.episode, shot.scene, shot.segment_id)
                for loc in locations[covered:stop]
            ):
                raise ValueError("摄影镜集场归属错误或跨生成分段")
            if (
                shot.start_ms != cursor
                or shot.end_ms != slots[stop - 1].end_ms
                or shot.establishing != (last_scene != shot.scene)
            ):
                raise ValueError("摄影时码或场次建立点偏离排时")
            if shot.focus.context_id:
                ref = shot.focus.context_id - 1
                if locations[ref][1] != shot.scene:
                    raise ValueError("不能引用另一场的对手")
                anchor = slots[ref].pieces[-1]
                owner = self.timing.beats.units[int(anchor.unit_id[1:]) - 1]
                row = owner.lines[anchor.line_id - owner.lines[0].line_id]
                name = shot.focus.label if shot.focus.role == "listener" else shot.focus.partner
                if (
                    row.speaker != name
                    or is_remote(row)
                    or shot.start_ms - slots[ref].end_ms > 6000
                ):
                    raise ValueError("对手需要近期同场的真实发言依据")
            if shot.movement != "固定":
                moves[shot.segment_id] += 1
                if moves[shot.segment_id] > 2 or (
                    last_scene == shot.scene and self.shots[num - 2].movement != "固定"
                ):
                    raise ValueError("同场连续运镜或本段运镜超出限额")
            _check_evidence(shot, slots[covered:stop], self.timing)
            covered, cursor, last_scene = stop, shot.end_ms, shot.scene
        if covered != len(slots) or cursor != self.total_ms:
            raise ValueError("尾部排时未覆盖")
        if self.shots != direct(self.timing, self.options):
            raise ValueError("摄影决策、依据或理由与规则复算不符")
        return self

    def verify_timing(self, timing: TimingPlan) -> None:
        if self.timing != timing:
            raise ValueError("摄影方案与指定排时不一致")

    def trace_shot(self, shot_id: int) -> tuple[ShotTrace, ...]:
        if (
            isinstance(shot_id, bool)
            or not isinstance(shot_id, int)
            or not 1 <= shot_id <= len(self.shots)
        ):
            raise ValueError("不存在该摄影镜号")
        return tuple(
            t for key in self.shots[shot_id - 1].timing_ids for t in self.timing.trace_shot(key)
        )


def build_camera_plan(
    source: str | ParseResult | BeatPlan | TimingPlan,
    *,
    options: CameraOptions | None = None,
    source_map: SourceMap | None = None,
    engine_options: EngineOptions | None = None,
    timing_options: TimingOptions | None = None,
    strict: bool = False,
) -> CameraPlan:
    if isinstance(source, TimingPlan):
        if source_map is not None or engine_options is not None or timing_options is not None:
            raise ValueError("已有排时不能在摄影层替换来源或重新拟合")
        timing = source
    else:
        timing = build_timing_plan(
            source, source_map=source_map, engine_options=engine_options, options=timing_options
        )
    if strict and not timing.feasible:
        raise ValueError("排时存在预算不足的集，请先调整逐集目标")
    settings = options or CameraOptions()
    return CameraPlan(
        kind="jiang-theatre-camera-plan",
        schema_version="1.0",
        rules_version="1.0",
        timing_digest=timing_fingerprint(timing),
        timing=timing,
        options=settings,
        shots=direct(timing, settings),
    )


def compare_camera_plans(before: CameraPlan, after: CameraPlan) -> tuple[CameraChange, ...]:
    """A cut can move the C numbering. Align proposals on immutable T slots instead."""
    before.verify_timing(after.timing)
    left = (s for s in before.shots for _ in s.timing_ids)
    right = (s for s in after.shots for _ in s.timing_ids)
    result = []
    for key, (a, b) in enumerate(zip(left, right, strict=True), 1):
        diff: list[ChangeField] = []
        if a.timing_ids != b.timing_ids:
            diff.append("切点")
        if a.purpose != b.purpose:
            diff.append("目的")
        if a.focus != b.focus:
            diff.append("主体")
        if a.audio != b.audio:
            diff.append("声音")
        if a.size != b.size:
            diff.append("景别")
        if a.angle != b.angle:
            diff.append("机位")
        if a.movement != b.movement:
            diff.append("运镜")
        if diff:
            result.append(
                CameraChange(
                    timing_id=key, before_id=a.shot_id, after_id=b.shot_id, fields=tuple(diff)
                )
            )
    return tuple(result)
