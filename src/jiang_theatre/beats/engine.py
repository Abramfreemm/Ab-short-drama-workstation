"""Scene-local narrative planning and read-only joins to the existing storyboard."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Literal

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.beats.contracts import (
    Beat,
    BeatPlan,
    Boundary,
    NarrativeUnit,
    ShotLink,
    boundaries,
    cut_before,
)
from jiang_theatre.beats.signals import signal_evidence
from jiang_theatre.models import EngineOptions, ExportEnvelope, ParseResult, Scene, SourceLine
from jiang_theatre.pacing import pieces_for_scene
from jiang_theatre.provenance import SourceMap, digest


def _signals(line: SourceLine, quotes: list[str]) -> tuple[Beat, ...]:
    found = []
    fields: tuple[tuple[Literal["emotion", "text"], str], ...] = (
        ("emotion", line.emotion or ""),
        ("text", line.text),
    )
    for field, text in fields:
        if not text:
            continue
        for kind, count, start, end in signal_evidence(
            text, quotes=quotes if field == "text" else None
        ):
            # A spoken recollection or voice-over is not a visible stage direction.
            if field == "text" and line.kind == "dialogue" and kind == "action":
                continue
            found.append(
                Beat(
                    kind=kind,
                    source_line=line.source_line,
                    line_id=line.line_id,
                    field=field,
                    span=(start, end),
                    count=count,
                    excerpt=text[start:end],
                )
            )
    return tuple(found)


def _scene_units(
    scene: Scene, options: EngineOptions, offset: int, warnings: list[str]
) -> Iterator[NarrativeUnit]:
    seconds: dict[int, float] = {}
    for piece in pieces_for_scene(scene, options):
        key = piece.line.line_id
        seconds[key] = seconds.get(key, 0.0) + piece.seconds(1.0)
    current: list[SourceLine] = []
    signals: list[Beat] = []
    reason: Boundary = "scene_start"
    quotes: list[str] = []

    def finish() -> NarrativeUnit:
        ordered = tuple(sorted(signals, key=Beat.sort_key))
        return NarrativeUnit(
            unit_id=f"u{offset + 1}",
            ordinal=offset + 1,
            episode=scene.episode,
            scene=scene.number,
            lines=tuple(current),
            beats=ordered,
            primary=ordered[0].kind if ordered else "neutral",
            boundary=reason,
            estimated_seconds=round(sum(seconds[row.line_id] for row in current), 1),
        )

    for line in scene.lines:
        if line.line_id not in seconds:
            raise ValueError("正文行缺少可计时的内容")
        marks = _signals(line, quotes)
        if current:
            boundary = cut_before(
                current[-1],
                line,
                len(current),
                any(s.kind != "action" for s in signals),
                any(m.kind != "action" for m in marks),
            )
            if boundary:
                yield finish()
                offset += 1
                current.clear()
                signals.clear()
                reason = boundary
        current.append(line)
        signals.extend(marks)
    if current:
        yield finish()
    if quotes:
        warnings.append(
            f"场 {scene.number} 的正文引号未闭合，已跳过引号内的节拍识别；正文仍完整保留。"
        )


def _reconcile(
    parsed: ParseResult,
    units: tuple[NarrativeUnit, ...],
    envelope: ExportEnvelope,
    source_map: SourceMap | None,
    pack: AssetPack | None,
) -> tuple[ShotLink, ...]:
    board = envelope.result.storyboard
    if (
        envelope.result.parse != parsed
        or envelope.source_map != source_map
        or board.source_sha256 != parsed.source_sha256
        or board.engine_version != parsed.engine_version
    ):
        raise ValueError("分镜与当前解析、来源坐标或引擎版本不匹配")
    if pack:
        pack.verify_result(envelope)
    cards = {s.shot_id: s.card_ids for s in pack.shots} if pack else {}
    owners = {i: u for u in units for i in u.line_ids}
    links: list[ShotLink] = []
    for pos, segment in enumerate(board.segments, 1):
        ids = tuple(dict.fromkeys(i for shot in segment.shots for i in shot.line_ids))
        if segment.segment_id != pos or not ids or ids != segment.line_ids:
            raise ValueError("分段编号或正文顺序不符")
        for index, shot in enumerate(segment.shots, 1):
            if (
                shot.segment_id != pos
                or shot.index != index
                or not shot.line_ids
                or any(
                    i not in owners
                    or (owners[i].episode, owners[i].scene) != (segment.episode, segment.scene)
                    for i in shot.line_ids
                )
            ):
                raise ValueError("镜头归属、次序或正文引用不符")
            links.append(
                ShotLink(
                    segment_id=pos,
                    shot_id=shot.shot_id,
                    line_ids=shot.line_ids,
                    unit_ids=tuple(dict.fromkeys(owners[i].unit_id for i in shot.line_ids)),
                    card_ids=cards.get(shot.shot_id, ()),
                )
            )
    if not links or len(links) != board.total_shots:
        raise ValueError("分镜总镜数不符或没有镜头")
    return tuple(links)


def build_beat_plan(
    parse: ParseResult,
    *,
    source_map: SourceMap | None = None,
    options: EngineOptions | None = None,
    result: ExportEnvelope | None = None,
    pack: AssetPack | None = None,
) -> BeatPlan:
    if pack and not result:
        raise ValueError("关联资产包需要对应的分镜结果")
    if not parse.stats.parsed_lines:
        raise ValueError("剧本没有可分析的正文")
    if result and options and options != result.result.storyboard.options:
        raise ValueError("指定参数与现有分镜不一致")
    settings = options or (result.result.storyboard.options if result else EngineOptions())
    rows: list[NarrativeUnit] = []
    warnings = list(parse.warnings)
    if source_map:
        source_map.verify(parse.source_sha256, parse.stats.source_lines)
        warnings.extend(source_map.warnings)
    for scene in parse.scenes:
        rows.extend(_scene_units(scene, settings, len(rows), warnings))
    units = tuple(rows)
    if sum(len(u.lines) for u in units) != parse.stats.parsed_lines:
        raise ValueError("正文统计与实际行数不一致")
    shots = _reconcile(parse, units, result, source_map, pack) if result else ()
    if pack and (pack.pending or pack.conflicts):
        warnings.append(
            f"资产包仍有 {len(pack.pending)} 项待审、{len(pack.conflicts)} 项连续性警告"
        )
    plan = BeatPlan(
        kind="jiang-theatre-beat-plan",
        schema_version="1.0",
        engine_version=parse.engine_version,
        source_sha256=parse.source_sha256,
        source_lines=parse.stats.source_lines,
        source_map=source_map,
        options=settings,
        episodes=parse.episodes,
        scenes=boundaries(parse),
        units=units,
        source_body_lines=tuple(line.source_line for scene in parse.scenes for line in scene.lines),
        shots=shots,
        storyboard_digest=digest(result.result.storyboard.model_dump_json(exclude_none=True))
        if result
        else None,
        pack_digest=pack.fingerprint() if pack else None,
        warnings=tuple(warnings),
    )
    plan.verify_parse(parse, source_map)
    return plan
