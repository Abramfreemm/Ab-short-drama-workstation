"""The 3B interchange file is self-contained and replayable without the original filesystem."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Literal, Self

from pydantic import Field, StrictBool, model_validator

from jiang_theatre.beats import BeatPlan, analyze_beats
from jiang_theatre.models import ContractModel, EngineOptions, ParseResult
from jiang_theatre.provenance import Digest, Positive, SourceMap, digest
from jiang_theatre.text import MAX_SCRIPT_BYTES, MAX_SCRIPT_LINES
from jiang_theatre.timing.contracts import (
    ShotTrace,
    TimedEpisode,
    TimedPiece,
    TimedSegment,
    TimedShot,
    TimingOptions,
)
from jiang_theatre.timing.schedule import schedule


def _fingerprint(beats: BeatPlan) -> str:
    return digest(beats.model_dump_json(exclude_none=True))


def _check_size(beats: BeatPlan) -> None:
    if (
        beats.source_lines > MAX_SCRIPT_LINES
        or sum(len(row.text.encode("utf-8")) for unit in beats.units for row in unit.lines)
        > MAX_SCRIPT_BYTES
    ):
        raise ValueError("节拍正文超过剧本处理上限")


def _warnings(beats: BeatPlan, episodes: tuple[TimedEpisode, ...]) -> tuple[str, ...]:
    messages = list(beats.warnings)
    for ep in episodes:
        if not ep.feasible:
            messages.append(
                f"第{ep.episode}集预算不足 {ep.shortfall_ms} ms，已按可播下限保留全部正文。"
            )
        if not ep.segments:
            messages.append(f"第{ep.episode}集无正文，未创建空镜或计时。")
        forced = {
            p.source_line
            for s in ep.segments
            for shot in s.shots
            for p in shot.pieces
            if p.cut == "forced"
        }
        if forced:
            numbers = "、".join(str(n) for n in sorted(forced)[:10])
            messages.append(
                f"第{ep.episode}集有 {len(forced)} 行触发强制切分（规范行 {numbers}），请复核词内断点或连续标点。"
            )
    return tuple(messages)


class TimingPlan(ContractModel):
    kind: Literal["jiang-theatre-timing-plan"]
    schema_version: Literal["1.0"]
    rules_version: Literal["1.0"]
    beat_digest: Digest
    beats: BeatPlan
    options: TimingOptions
    episodes: tuple[TimedEpisode, ...] = Field(min_length=1)
    total_ms: Positive
    feasible: StrictBool
    warnings: tuple[str, ...]

    @property
    def source_sha256(self) -> str:
        return self.beats.source_sha256

    @property
    def segments(self) -> tuple[TimedSegment, ...]:
        return tuple(s for ep in self.episodes for s in ep.segments)

    @property
    def shots(self) -> tuple[TimedShot, ...]:
        return tuple(shot for segment in self.segments for shot in segment.shots)

    def iter_pieces(self) -> Iterator[TimedPiece]:
        for episode in self.episodes:
            for segment in episode.segments:
                for shot in segment.shots:
                    yield from shot.pieces

    @model_validator(mode="after")
    def verify_schedule(self) -> Self:
        _check_size(self.beats)
        if self.beat_digest != _fingerprint(self.beats):
            raise ValueError("节拍计划指纹不符")
        if self.total_ms != self.episodes[-1].end_ms or self.feasible != all(
            ep.feasible for ep in self.episodes
        ):
            raise ValueError("全剧排时总计不符")
        if self.warnings != _warnings(self.beats, self.episodes):
            raise ValueError("排时警告与实际状态不一致")
        self._verify_ranges()
        # Recompute the actual timings, counters and grouping; trusting a self-reported
        # floor or validating only sums would allow an edited file to hide missing text.
        if self.episodes != schedule(self.beats, self.options):
            raise ValueError("排时与节拍原文、估时规则或分段复算不一致")
        return self

    def _verify_ranges(self) -> None:
        by_scene = {scene.scene: scene.line_ids for scene in self.beats.scenes}
        owners = {row.line_id: (unit, row) for unit in self.beats.units for row in unit.lines}
        expected = iter(
            i for ep in self.beats.episodes for scene in ep.scene_numbers for i in by_scene[scene]
        )
        wanted = next(expected, None)
        position = 0
        part = 1
        for ep in self.episodes:
            for segment in ep.segments:
                if segment.duration_ms > self.options.segment_ms:
                    raise ValueError("分段时长超过上限")
                for shot in segment.shots:
                    for piece in shot.pieces:
                        if piece.line_id != wanted or piece.line_id not in owners:
                            raise ValueError("切片正文行遗漏或乱序")
                        unit, row = owners[piece.line_id]
                        start, end = piece.span
                        if (
                            (unit.episode, unit.scene, unit.unit_id, row.source_line)
                            != (ep.episode, segment.scene, piece.unit_id, piece.source_line)
                            or piece.part != part
                            or start != position
                            or piece.text != row.text[start:end]
                            or (piece.cut == "line_end") != (end == len(row.text))
                        ):
                            raise ValueError("原文切片位置、内容或集场归属不一致")
                        if end == len(row.text):
                            wanted = next(expected, None)
                            position, part = 0, 1
                        else:
                            position, part = end, part + 1
        if wanted is not None:
            raise ValueError("正文末尾缺少切片")

    def verify_beats(self, beats: BeatPlan) -> None:
        if self.beats != beats:
            raise ValueError("不是本次排时所使用的节拍计划，请核对版本和关联文件")

    def verify_source(self, text: str, *, source_map: SourceMap | None = None) -> None:
        # An external script can prove source coordinates and unit material, not the
        # optional storyboard or asset versions. Compare those with verify_beats().
        original = analyze_beats(text, source_map=source_map, options=self.beats.options)
        external = {"shots", "storyboard_digest", "pack_digest", "warnings"}
        if original.model_dump(exclude=external) != self.beats.model_dump(exclude=external):
            raise ValueError("排时与原剧本的内容、来源坐标或节拍证据不匹配")

    def trace_shot(self, shot_id: int) -> tuple[ShotTrace, ...]:
        """Trace a new timing slot, never a camera ID borrowed from the old storyboard."""
        for ep in self.episodes:
            for segment in ep.segments:
                for shot in segment.shots:
                    if shot.shot_id != shot_id:
                        continue
                    traces = []
                    cursor = shot.start_ms
                    for piece in shot.pieces:
                        unit = self.beats.units[int(piece.unit_id[1:]) - 1]
                        row = unit.lines[piece.line_id - unit.lines[0].line_id]
                        traces.append(
                            ShotTrace(
                                episode=ep.episode,
                                scene=segment.scene,
                                segment_id=segment.segment_id,
                                shot_id=shot_id,
                                start_ms=cursor,
                                end_ms=cursor + piece.duration_ms,
                                unit_id=unit.unit_id,
                                line_id=row.line_id,
                                source_line=row.source_line,
                                origin=self.beats.locate(row.source_line),
                                kind=row.kind,
                                speaker=row.speaker,
                                voice=row.voice,
                                emotion=row.emotion,
                                span=piece.span,
                                text=piece.text,
                            )
                        )
                        cursor += piece.duration_ms
                    return tuple(traces)
        raise ValueError("找不到排时镜号")


def build_timing_plan(
    source: str | ParseResult | BeatPlan,
    *,
    options: TimingOptions | None = None,
    source_map: SourceMap | None = None,
    engine_options: EngineOptions | None = None,
    strict: bool = False,
) -> TimingPlan:
    """Plan an existing BeatPlan, or run 3A first on normalized text or parsed input."""
    if isinstance(source, BeatPlan):
        if (source_map is not None and source_map != source.source_map) or (
            engine_options is not None and engine_options != source.options
        ):
            raise ValueError("不能替换原节拍计划的来源或引擎参数")
        beats = source
    else:
        beats = analyze_beats(source, source_map=source_map, options=engine_options)
    _check_size(beats)
    settings = options or TimingOptions.from_engine(beats.options)
    episodes = schedule(beats, settings)
    impossible = [ep for ep in episodes if not ep.feasible]
    if strict and impossible:
        ep = impossible[0]
        raise ValueError(
            f"严格模式：第{ep.episode}集至少需要 {ep.minimum_ms} ms，目标差 {ep.shortfall_ms} ms"
        )
    return TimingPlan(
        kind="jiang-theatre-timing-plan",
        schema_version="1.0",
        rules_version="1.0",
        beats=beats,
        beat_digest=_fingerprint(beats),
        options=settings,
        episodes=episodes,
        total_ms=episodes[-1].end_ms,
        feasible=not impossible,
        warnings=_warnings(beats, episodes),
    )
