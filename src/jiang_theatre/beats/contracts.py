"""Narrative units own body lines once; shots can share a long speech."""

from __future__ import annotations

from itertools import groupby, pairwise
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from jiang_theatre.asset_pack.contracts import CardId
from jiang_theatre.beats.signals import PRIORITY, BeatTag
from jiang_theatre.models import ContractModel, EngineOptions, EpisodeInfo, ParseResult, SourceLine
from jiang_theatre.pacing import split_dialogue
from jiang_theatre.provenance import Digest, Origin, Positive, SourceMap

Boundary = Literal["scene_start", "speaker_change", "mode_change", "turn", "limit"]
UnitId = Annotated[str, Field(pattern=r"^u[1-9][0-9]*$")]
MAX_UNIT_LINES = 4


def cut_before(
    last: SourceLine, line: SourceLine, count: int, previous_turn: bool, turn: bool
) -> Boundary | None:
    if (last.kind, last.voice) != (line.kind, line.voice):
        return "mode_change"
    if last.speaker != line.speaker or (line.kind == "dialogue" and not line.speaker):
        return "speaker_change"
    if previous_turn or turn:
        return "turn"
    if count >= MAX_UNIT_LINES:
        return "limit"
    return None


class Beat(ContractModel):
    kind: BeatTag
    source_line: Positive
    line_id: Positive
    field: Literal["text", "emotion"]
    span: tuple[Annotated[int, Field(strict=True, ge=0)], Positive]
    count: Positive
    excerpt: str = Field(min_length=1, max_length=240)

    def sort_key(self) -> tuple[int, int, bool, int]:
        return PRIORITY[self.kind], self.line_id, self.field == "text", self.span[0]


class SceneBoundary(ContractModel):
    episode: Positive
    scene: Positive
    source_line: Positive
    header: str = Field(max_length=200)
    body_count: Annotated[int, Field(strict=True, ge=0)]
    line_ids: tuple[Positive, ...]


class NarrativeUnit(ContractModel):
    unit_id: UnitId
    episode: Positive
    scene: Positive
    ordinal: Positive
    lines: tuple[SourceLine, ...] = Field(min_length=1, max_length=MAX_UNIT_LINES)
    beats: tuple[Beat, ...]
    primary: BeatTag | Literal["neutral"]
    boundary: Boundary
    estimated_seconds: float = Field(strict=True, gt=0, allow_inf_nan=False)

    @property
    def source_lines(self) -> tuple[int, ...]:
        return tuple(line.source_line for line in self.lines)

    @property
    def line_ids(self) -> tuple[int, ...]:
        return tuple(line.line_id for line in self.lines)

    @property
    def start_line(self) -> int:
        return self.lines[0].source_line

    @property
    def end_line(self) -> int:
        return self.lines[-1].source_line

    @property
    def is_turn(self) -> bool:
        return self.primary not in ("neutral", "action")

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        for a, b in pairwise(self.lines):
            if a.line_id + 1 != b.line_id or a.source_line >= b.source_line:
                raise ValueError("单元内正文顺序无效")
            if cut_before(a, b, 1, False, False):
                raise ValueError("同一单元不能混合动作、发言人或声音方式")
        seen = set()
        for beat in self.beats:
            index = beat.line_id - self.lines[0].line_id
            if (
                not 0 <= index < len(self.lines)
                or self.lines[index].source_line != beat.source_line
            ):
                raise ValueError("节拍依据不属于本单元")
            row = self.lines[index]
            text = row.text if beat.field == "text" else row.emotion or ""
            start, end = beat.span
            if (
                not start < end <= len(text)
                or text[start:end] != beat.excerpt
                or beat.count > len(text)
            ):
                raise ValueError("节拍词与原文位置不符")
            key = (beat.line_id, beat.field, beat.kind)
            if key in seen:
                raise ValueError("同一来源字段的同类节拍应合计")
            seen.add(key)
        if tuple(sorted(self.beats, key=Beat.sort_key)) != self.beats or self.primary != (
            self.beats[0].kind if self.beats else "neutral"
        ):
            raise ValueError("主节拍或顺序与依据不一致")
        if self.is_turn and len(self.lines) > 1:
            raise ValueError("带转折信号的正文须单独成单元")
        return self


class ShotLink(ContractModel):
    segment_id: Positive
    shot_id: Positive
    unit_ids: tuple[UnitId, ...] = Field(min_length=1)
    line_ids: tuple[Positive, ...] = Field(min_length=1)
    card_ids: tuple[CardId, ...] = ()


class BeatPlan(ContractModel):
    kind: Literal["jiang-theatre-beat-plan"]
    schema_version: Literal["1.0"]
    engine_version: str = Field(min_length=1)
    rules_version: Literal["1.0"] = "1.0"
    source_sha256: Digest
    source_lines: Positive
    source_map: SourceMap | None = None
    options: EngineOptions
    episodes: tuple[EpisodeInfo, ...] = Field(min_length=1)
    scenes: tuple[SceneBoundary, ...] = Field(min_length=1)
    units: tuple[NarrativeUnit, ...] = Field(min_length=1)
    source_body_lines: tuple[Positive, ...] = Field(min_length=1)
    shots: tuple[ShotLink, ...] = ()
    storyboard_digest: Digest | None = None
    pack_digest: Digest | None = None
    warnings: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_coverage(self) -> Self:
        if self.source_map:
            self.source_map.verify(self.source_sha256, self.source_lines)
        episodes = {e.number: e for e in self.episodes}
        if (
            len(episodes) != len(self.episodes)
            or any(e.source_line > self.source_lines for e in self.episodes)
            or any(a.source_line >= b.source_line for a, b in pairwise(self.episodes))
        ):
            raise ValueError("集标头重复、乱序或越界")
        grouped: dict[int, list[int]] = {n: [] for n in episodes}
        owners: dict[int, NarrativeUnit] = {}
        position = last_line = 0
        for number, scene in enumerate(self.scenes, 1):
            if (
                scene.scene != number
                or scene.episode not in episodes
                or not last_line < scene.source_line <= self.source_lines
                or scene.source_line < episodes[scene.episode].source_line
            ):
                raise ValueError("场头顺序或归属不正确")
            grouped[scene.episode].append(number)
            if len(scene.line_ids) != scene.body_count or any(
                i != expected for expected, i in enumerate(scene.line_ids, len(owners) + 1)
            ):
                raise ValueError("场次正文 ID 不是连续区间")
            # For an unheaded opening the synthetic heading shares the first body line.
            last_line = scene.source_line - int(scene.header == "开篇（无场次标头）")
            remaining = scene.body_count
            previous: NarrativeUnit | None = None
            while remaining > 0:
                if position >= len(self.units):
                    raise ValueError("缺少正文单元")
                unit = self.units[position]
                position += 1
                if (
                    unit.scene != number
                    or unit.episode != scene.episode
                    or unit.ordinal != position
                    or unit.unit_id != f"u{position}"
                ):
                    raise ValueError("叙事单元不连续或跨场")
                reason = (
                    "scene_start"
                    if previous is None
                    else cut_before(
                        previous.lines[-1],
                        unit.lines[0],
                        len(previous.lines),
                        previous.is_turn,
                        unit.is_turn,
                    )
                )
                if reason != unit.boundary:
                    raise ValueError("单元拆分依据不符")
                for line in unit.lines:
                    if (
                        line.line_id != len(owners) + 1
                        or not last_line < line.source_line <= self.source_lines
                    ):
                        raise ValueError("正文重复、遗漏、倒序或越界")
                    last_line = line.source_line
                    owners[line.line_id] = unit
                previous = unit
                remaining -= len(unit.lines)
            if remaining:
                raise ValueError("叙事单元超出场次范围")
            last_line = max(last_line, scene.source_line)
        if self.source_body_lines != tuple(
            row.source_line for unit in self.units for row in unit.lines
        ):
            raise ValueError("正文来源行清单与单元覆盖不一致")
        if position != len(self.units) or any(
            tuple(grouped[n]) != e.scene_numbers for n, e in episodes.items()
        ):
            raise ValueError("集场或正文覆盖不一致")
        self._verify_shots(owners)
        return self

    def _verify_shots(self, owners: dict[int, NarrativeUnit]) -> None:
        if bool(self.shots) != bool(self.storyboard_digest) or (
            self.pack_digest and not self.shots
        ):
            raise ValueError("分镜关联缺少摘要或记录")
        if not self.shots:
            return
        last_segment = last_scene = 0
        for number, shot in enumerate(self.shots, 1):
            if (
                shot.shot_id != number
                or any(i not in owners for i in shot.line_ids)
                or len(set(shot.line_ids)) != len(shot.line_ids)
            ):
                raise ValueError("镜头编号或正文引用无效")
            scene = owners[shot.line_ids[0]].scene
            if shot.segment_id not in (last_segment, last_segment + 1) or (
                scene != last_scene and shot.segment_id == last_segment
            ):
                raise ValueError("分段次序错误或跨场")
            last_scene, last_segment = scene, shot.segment_id
            if (
                any(owners[i].scene != scene for i in shot.line_ids)
                or tuple(dict.fromkeys(owners[i].unit_id for i in shot.line_ids)) != shot.unit_ids
            ):
                raise ValueError("镜头跨场或引用错误单元")
            if bool(shot.card_ids) != bool(self.pack_digest) or len(set(shot.card_ids)) != len(
                shot.card_ids
            ):
                raise ValueError("镜头资产重复、缺失或未核对")
        # The storyboard walks episodes in registration order, then scenes within each episode.
        expected = [
            i for e in self.episodes for n in e.scene_numbers for i in self.scenes[n - 1].line_ids
        ]
        ids = (i for shot in self.shots for i in shot.line_ids)
        observed = []
        for key, group in groupby(ids):
            observed.append(key)
            uses = sum(1 for _ in group)
            if uses > 1:
                unit = owners[key]
                line = unit.lines[key - unit.lines[0].line_id]
                if line.kind != "dialogue" or uses > len(
                    split_dialogue(line.text, self.options.max_dialogue_chars)
                ):
                    raise ValueError("重复镜头引用超过原正文可分配的台词块数")
        if observed != expected:
            raise ValueError("分镜中有遗漏、倒序或不连续的正文引用")

    def verify_parse(self, parsed: ParseResult, source_map: SourceMap | None = None) -> None:
        if (
            self.source_sha256 != parsed.source_sha256
            or self.engine_version != parsed.engine_version
            or self.source_lines != parsed.stats.source_lines
            or len(self.source_body_lines) != parsed.stats.parsed_lines
            or self.episodes != parsed.episodes
            or self.scenes != boundaries(parsed)
            or self.source_map != source_map
            or tuple(row for unit in self.units for row in unit.lines)
            != tuple(row for scene in parsed.scenes for row in scene.lines)
        ):
            raise ValueError("节拍计划与解析原件不符")

    def locate(self, line: int) -> Origin:
        if not 1 <= line <= self.source_lines:
            raise ValueError("行号越界")
        return self.source_map.locate(line) if self.source_map else Origin(start=line, end=line)


def boundaries(parsed: ParseResult) -> tuple[SceneBoundary, ...]:
    return tuple(
        SceneBoundary(
            episode=s.episode,
            scene=s.number,
            source_line=s.source_line,
            header=s.header,
            body_count=len(s.lines),
            line_ids=tuple(row.line_id for row in s.lines),
        )
        for s in parsed.scenes
    )
