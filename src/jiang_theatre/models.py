"""Public, versioned data contracts for the deterministic engine."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from jiang_theatre.provenance import Origin, SourceMap

SCHEMA_VERSION: Literal["1.0"] = "1.0"
ENGINE_VERSION = "0.3.0"
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class ContractModel(BaseModel):
    """Strict boundary model: unknown fields are never silently accepted."""

    model_config = ConfigDict(extra="forbid", frozen=True, validate_assignment=True)


class SourceLine(ContractModel):
    line_id: int = Field(ge=1)
    source_line: int = Field(ge=1)
    kind: Literal["dialogue", "action"]
    text: str = Field(min_length=1, max_length=100_000)
    speaker: str | None = Field(default=None, max_length=40)
    emotion: str | None = Field(default=None, max_length=80)
    voice: Literal["say", "vo"] = "say"

    @model_validator(mode="after")
    def reject_control_characters(self) -> SourceLine:
        if _CONTROL_RE.search(self.text):
            raise ValueError("正文包含不可见控制字符")
        return self


class Scene(ContractModel):
    number: int = Field(ge=1)
    episode: int = Field(ge=1)
    source_line: int = Field(ge=1)
    header: str = Field(max_length=200)
    location: str = Field(min_length=1, max_length=100)
    time_of_day: Literal["晨", "日", "黄昏", "夜"] = "日"
    interior: bool | None = None
    cast: tuple[str, ...] = ()
    lines: tuple[SourceLine, ...] = ()


class EpisodeInfo(ContractModel):
    number: int = Field(ge=1)
    title: str = Field(default="", max_length=120)
    source_line: int = Field(ge=1)
    scene_numbers: tuple[int, ...] = ()


class Character(ContractModel):
    name: str = Field(min_length=1, max_length=40)
    dialogue_count: int = Field(ge=0)
    first_source_line: int = Field(ge=1)
    scene_numbers: tuple[int, ...] = ()


class IgnoredLine(ContractModel):
    source_line: int = Field(ge=1)
    reason: Literal["metadata", "table_of_contents", "trailer"]
    text: str = Field(max_length=500)


class ParseStats(ContractModel):
    source_lines: int = Field(ge=0)
    body_lines: int = Field(ge=0)
    parsed_lines: int = Field(ge=0)
    ignored_lines: int = Field(ge=0)


class ParseResult(ContractModel):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    engine_version: str = ENGINE_VERSION
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    language: Literal["zh", "en", "mixed"]
    has_episodes: bool
    episodes: tuple[EpisodeInfo, ...]
    scenes: tuple[Scene, ...]
    characters: tuple[Character, ...]
    ignored: tuple[IgnoredLine, ...] = ()
    stats: ParseStats
    warnings: tuple[str, ...] = ()

    @property
    def dialogues(self) -> tuple[SourceLine, ...]:
        return tuple(
            line for scene in self.scenes for line in scene.lines if line.kind == "dialogue"
        )

    @property
    def actions(self) -> tuple[SourceLine, ...]:
        return tuple(line for scene in self.scenes for line in scene.lines if line.kind == "action")


class EngineOptions(ContractModel):
    aspect: Literal["9:16", "16:9", "4:3", "1:1"] = "9:16"
    pace_mode: Literal["auto", "vertical", "standard", "horizontal"] = "auto"
    segment_seconds: float = Field(default=15, ge=15, le=30)
    episode_target_seconds: float = Field(default=180, ge=30, le=3600)
    max_dialogue_chars: int = Field(default=72, ge=24, le=120)
    seed: str = Field(default="jiang-v1", min_length=1, max_length=128)
    style: str = Field(default="都市电影感", min_length=1, max_length=60)


class LightingDesign(ContractModel):
    beat: str
    signals: tuple[str, ...]
    tension: int = Field(ge=0, le=100)
    pressure: int = Field(ge=0, le=100)
    intimacy: int = Field(ge=0, le=100)
    light_ratio: float = Field(ge=2, le=12)
    color_temperature: int = Field(ge=2000, le=9000)
    darkness: float = Field(ge=0, le=1)
    shadow_softness: float = Field(ge=0, le=1)
    motivation: str = Field(min_length=1, max_length=500)


class Shot(ContractModel):
    shot_id: int = Field(ge=1)
    segment_id: int = Field(ge=1)
    index: int = Field(ge=1)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    duration: float = Field(gt=0)
    shot_size: Literal["远景", "全景", "中景", "近景", "特写", "细节"]
    movement: Literal["固定", "缓慢推近", "横移", "跟随", "手持", "缓慢拉远"]
    subject: str = Field(default="", max_length=40)
    line_ids: tuple[int, ...]
    description: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def validate_clock(self) -> Shot:
        if self.end <= self.start:
            raise ValueError("镜头结束时间必须晚于开始时间")
        if abs((self.end - self.start) - self.duration) > 0.11:
            raise ValueError("镜头时长与时间码不一致")
        return self


class Segment(ContractModel):
    segment_id: int = Field(ge=1)
    episode: int = Field(ge=1)
    scene: int = Field(ge=1)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    duration: float = Field(gt=0)
    line_ids: tuple[int, ...]
    presence: tuple[str, ...]
    shots: tuple[Shot, ...]
    lighting: LightingDesign

    @model_validator(mode="after")
    def validate_clock_and_coverage(self) -> Segment:
        if self.end <= self.start:
            raise ValueError("分段结束时间必须晚于开始时间")
        if abs((self.end - self.start) - self.duration) > 0.11:
            raise ValueError("分段时间码不一致")
        covered = tuple(line_id for shot in self.shots for line_id in shot.line_ids)
        if set(covered) != set(self.line_ids):
            raise ValueError("分段镜头未完整覆盖源剧本行")
        return self


class EpisodeTiming(ContractModel):
    episode: int = Field(ge=1)
    target_seconds: float = Field(gt=0)
    natural_seconds: float = Field(ge=0)
    effective_seconds: float = Field(ge=0)
    fit: float = Field(gt=0)
    compressed: bool
    feasible: bool


class Storyboard(ContractModel):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    engine_version: str = ENGINE_VERSION
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    options: EngineOptions
    segments: tuple[Segment, ...]
    episode_timings: tuple[EpisodeTiming, ...]
    total_seconds: float = Field(ge=0)
    total_shots: int = Field(ge=0)
    warnings: tuple[str, ...] = ()


class PipelineResult(ContractModel):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    parse: ParseResult
    storyboard: Storyboard


class ExportEnvelope(ContractModel):
    """The only accepted interchange envelope; it has no configuration or secrets."""

    kind: Literal["jiang-theatre-result"] = "jiang-theatre-result"
    schema_version: Literal["1.0", "1.1"] = SCHEMA_VERSION
    result: PipelineResult
    source_map: SourceMap | None = None

    @model_validator(mode="after")
    def check_mapping(self) -> ExportEnvelope:
        if (self.schema_version == "1.1") != (self.source_map is not None):
            raise ValueError("结果版本与来源映射不符")
        parse, board = self.result.parse, self.result.storyboard
        if parse.source_sha256 != board.source_sha256:
            raise ValueError("分镜与解析不属于同一份剧本")
        if self.source_map:
            self.source_map.verify(parse.source_sha256, parse.stats.source_lines)
            lines = [line for scene in parse.scenes for line in scene.lines]
            ids = {line.line_id for line in lines}
            if len(lines) != len(ids) or any(
                line.source_line > parse.stats.source_lines for line in lines
            ):
                raise ValueError("正文行号越界或 ID 重复")
            covered = {
                i for segment in board.segments for shot in segment.shots for i in shot.line_ids
            }
            if covered != ids:
                raise ValueError("分镜引用与正文行 ID 不一致")
        return self

    def locate(self, source_line: int) -> Origin:
        if self.source_map:
            return self.source_map.locate(source_line)
        if not 1 <= source_line <= self.result.parse.stats.source_lines:
            raise ValueError("原文行号越界")
        return Origin(start=source_line, end=source_line)

    def trace_shot(self, shot_id: int) -> tuple[tuple[int, Origin], ...]:
        matches = [
            shot
            for seg in self.result.storyboard.segments
            for shot in seg.shots
            if shot.shot_id == shot_id
        ]
        if len(matches) != 1:
            raise ValueError("找不到唯一对应的镜头")
        links = {
            line.line_id: line.source_line
            for scene in self.result.parse.scenes
            for line in scene.lines
        }
        try:
            numbers = dict.fromkeys(links[i] for i in matches[0].line_ids)
        except KeyError as exc:
            raise ValueError("镜头引用了不存在的正文行") from exc
        return tuple((n, self.locate(n)) for n in numbers)
