"""Independent, replayable floor plan. Neither camera nor asset inputs are mutated."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal, Self

from pydantic import Field, model_validator

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.blocking.contracts import BlockingOptions, CastLine, StageFrame
from jiang_theatre.blocking.events import StageEvent, scan_events
from jiang_theatre.blocking.inputs import action_subjects, cast_from_source, roster
from jiang_theatre.blocking.rig import CameraTrack
from jiang_theatre.blocking.state import Stage, actor_pins
from jiang_theatre.camera import CameraPlan, build_camera_plan
from jiang_theatre.models import ContractModel, EngineOptions
from jiang_theatre.provenance import Digest, SourceMap, digest
from jiang_theatre.timing import TimingPlan


def camera_fingerprint(camera: CameraPlan) -> str:
    return digest(camera.model_dump_json(exclude_none=True))


def _replay(
    camera: CameraPlan, options: BlockingOptions, cast: tuple[CastLine, ...], pack: AssetPack | None
) -> tuple[StageFrame, ...]:
    registry = roster(camera, cast, pack)
    pins = actor_pins(options, registry)
    used: set[tuple[int, str]] = set()
    marks = {mark.shot_id: mark for mark in options.cameras}
    if any(i > len(camera.shots) for i in marks):
        raise ValueError("布局包含不存在的摄影镜号")
    rows = {r.line_id: r for u in camera.timing.beats.units for r in u.lines}
    slots = camera.timing.shots
    by_slot = scan_events(camera, registry.names)
    subjects = action_subjects(camera, registry)
    result: list[StageFrame] = []
    stage: Stage | None = None
    count = 0
    for shot in camera.shots:
        if stage is None or shot.scene != stage.scene:
            stage = Stage(shot.scene, registry, pins.get(shot.scene, {}), options.clearance)
            track = CameraTrack(options, marks)
        for key in shot.timing_ids:
            grouped: dict[tuple[int, int], list[StageEvent]] = defaultdict(list)
            for event in by_slot[key]:
                grouped[event.line_id, event.part].append(event)
            slot = slots[key - 1]
            cursor = slot.start_ms
            for piece in slot.pieces:
                row = rows[piece.line_id]
                events = tuple(grouped.pop((row.line_id, piece.part), []))
                for event in events:
                    a, b = event.span
                    text = row.text if event.field == "text" else row.emotion or ""
                    if (
                        event.source_line != row.source_line
                        or not 0 <= a < b <= len(text)
                        or text[a:b] != event.excerpt
                        or (event.field == "emotion" and piece.part != 1)
                        or (event.field == "text" and not piece.span[0] <= a < b <= piece.span[1])
                    ):
                        raise ValueError("动作依据超出对应排时片")
                visible = subjects.get((piece.line_id, piece.part), ())
                actors = stage.update(shot, key, row, visible, events)
                count += len(actors) + len(stage.props) + len(events) + 1
                if count > 60000:
                    raise ValueError("调度记录过多，请分集处理")
                used.update((shot.scene, a.name) for a in actors if a.placement == "layout")
                end = cursor + piece.duration_ms
                rig = track.plan(stage, shot, actors, cursor, end)
                actors = stage.face_camera(events, actors, rig.end)
                result.append(
                    StageFrame(
                        episode=shot.episode,
                        scene=shot.scene,
                        segment_id=shot.segment_id,
                        shot_id=shot.shot_id,
                        timing_id=key,
                        line_id=row.line_id,
                        source_line=row.source_line,
                        part=piece.part,
                        span=piece.span,
                        start_ms=cursor,
                        end_ms=end,
                        actors=actors,
                        props=tuple(stage.props.values()),
                        events=events,
                        rig=rig,
                        issues=tuple(stage.issues.items),
                    )
                )
                cursor = end
            if grouped:
                raise ValueError("存在不属于当前排时镜的动作")
    if used != {(scene, name) for scene, points in pins.items() for name in points}:
        raise ValueError("布局含未实际进入调度的人物，不能靠坐标新增角色")
    return tuple(result)


def _context(options: BlockingOptions, cast: tuple[CastLine, ...], pack: AssetPack | None) -> str:
    # Include even unused declarations and layout constraints in the consistency seal.
    parts = [options.model_dump_json(exclude_none=True), pack.fingerprint() if pack else "-"]
    parts.extend(row.model_dump_json(exclude_none=True) for row in cast)
    return digest("\n".join(parts))


class BlockingPlan(ContractModel):
    kind: Literal["jiang-theatre-blocking-plan"]
    schema_version: Literal["1.0"]
    rules_version: Literal["1.0"]
    camera_digest: Digest
    context_digest: Digest
    camera: CameraPlan
    options: BlockingOptions
    cast: tuple[CastLine, ...]
    pack: AssetPack | None = None
    frames: tuple[StageFrame, ...] = Field(min_length=1)

    @property
    def total_ms(self) -> int:
        return self.camera.total_ms

    @property
    def error_count(self) -> int:
        return sum(issue.severity == "error" for frame in self.frames for issue in frame.issues)

    @property
    def warning_count(self) -> int:
        return sum(issue.severity == "warning" for frame in self.frames for issue in frame.issues)

    @model_validator(mode="after")
    def verify(self) -> Self:
        if self.camera_digest != camera_fingerprint(self.camera):
            raise ValueError("摄影计划版本不符")
        if self.context_digest != _context(self.options, self.cast, self.pack):
            raise ValueError("空间布局、出场表或素材版本不符")
        if self.frames[-1].end_ms != self.total_ms:
            raise ValueError("调度未覆盖完整时间轴")
        previous = None
        cursor = 0
        for frame in self.frames:
            if frame.start_ms != cursor:
                raise ValueError("调度时码存在空隙或重叠")
            if previous and frame.scene == previous.scene:
                if previous.shot_id == frame.shot_id and previous.rig.end != frame.rig.start:
                    raise ValueError("同一摄影镜的机位路径断开")
                carried = {a.name: a for a in previous.actors if not a.leaving}
                actual = {a.name: a for a in frame.actors if a.basis == "carry"}
                if carried.keys() != actual.keys() or any(
                    a.end != actual[n].start or a.pose != actual[n].pose_in
                    for n, a in carried.items()
                ):
                    raise ValueError("同场人物站位或姿态断开")
            previous = frame
            cursor = frame.end_ms
        if self.frames != _replay(self.camera, self.options, self.cast, self.pack):
            raise ValueError("调度、引用或诊断不符合原始动作与空间复算")
        return self

    def verify_camera(self, camera: CameraPlan) -> None:
        if self.camera != camera:
            raise ValueError("外部摄影计划与调度版本不匹配")

    def verify_source(self, text: str, *, source_map: SourceMap | None = None) -> None:
        found = cast_from_source(self.camera, text, source_map)
        if self.cast and self.cast != found:
            raise ValueError("出场表与原文不同")

    def trace_shot(self, shot_id: int) -> tuple[StageFrame, ...]:
        if type(shot_id) is not int or not 1 <= shot_id <= len(self.camera.shots):
            raise ValueError("找不到该摄影镜号")
        return tuple(frame for frame in self.frames if frame.shot_id == shot_id)

    def require_clear(self) -> None:
        if not self.camera.timing.feasible:
            raise ValueError("原排时存在超预算的集")
        if self.error_count:
            frame = next(f for f in self.frames if any(i.severity == "error" for i in f.issues))
            raise ValueError(
                f"空间冲突 {self.error_count} 项，首处 C{frame.shot_id} / T{frame.timing_id}；请先用普通模式查看报告"
            )


def build_blocking_plan(
    source: str | CameraPlan | TimingPlan,
    *,
    options: BlockingOptions | None = None,
    original: str | None = None,
    source_map: SourceMap | None = None,
    engine_options: EngineOptions | None = None,
    pack: AssetPack | None = None,
    strict: bool = False,
) -> BlockingPlan:
    if isinstance(source, str):
        if original is not None:
            raise ValueError("请只指定一次剧本")
        original = source
        camera = build_camera_plan(source, source_map=source_map, engine_options=engine_options)
    else:
        if engine_options is not None or (source_map is not None and original is None):
            raise ValueError("不得替换上游配置；来源映射需配合外部原稿")
        camera = source if isinstance(source, CameraPlan) else build_camera_plan(source)
    cast = cast_from_source(camera, original, source_map) if original is not None else ()
    settings = options or BlockingOptions()
    frames = _replay(camera, settings, cast, pack)
    plan = BlockingPlan(
        kind="jiang-theatre-blocking-plan",
        schema_version="1.0",
        rules_version="1.0",
        camera_digest=camera_fingerprint(camera),
        context_digest=_context(settings, cast, pack),
        camera=camera,
        options=settings,
        cast=cast,
        pack=pack,
        frames=frames,
    )
    if strict:
        plan.require_clear()
    return plan
