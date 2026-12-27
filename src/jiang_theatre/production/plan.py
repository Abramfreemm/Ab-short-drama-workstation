"""Read-only generation groups derived from one validated 3D staging snapshot."""

from __future__ import annotations

from collections import defaultdict
from itertools import chain
from typing import Literal, Self

from pydantic import Field, model_validator

from jiang_theatre.asset_pack import AssetPack, build_asset_pack
from jiang_theatre.beats import analyze_pipeline
from jiang_theatre.blocking import BlockingPlan, StageFrame, build_blocking_plan
from jiang_theatre.camera import build_camera_plan
from jiang_theatre.models import ContractModel, EngineOptions
from jiang_theatre.production.bindings import Pick, Slice, resolve
from jiang_theatre.production.boundary import close_frame, open_frame, render_layout
from jiang_theatre.production.contracts import (
    Basis,
    Problem,
    ProductionGroup,
    ProductionPiece,
    Requirement,
)
from jiang_theatre.production.grouping import Cut, ProductionOptions, cut_groups
from jiang_theatre.production.media import MediaManifest, verify_manifest
from jiang_theatre.provenance import Digest, SourceMap, digest


def stage_digest(stage: BlockingPlan) -> str:
    return digest(stage.model_dump_json(exclude_none=True))


def _context(options: ProductionOptions, manifest: MediaManifest | None) -> str:
    return digest(
        options.model_dump_json() + "\n" + (manifest.model_dump_json() if manifest else "-")
    )


def link_pack(
    stage: BlockingPlan, pack: AssetPack, original: str, *, source_map: SourceMap | None = None
) -> BlockingPlan:
    """Explicitly build a new 3A-D branch, never mutate or retrofit the old plan."""
    stage.verify_source(original, source_map=source_map)
    timing = stage.camera.timing
    if timing.beats.pack_digest and timing.beats.pack_digest != pack.fingerprint():
        raise ValueError("上游已经核对另一版资产包，不能换绑")
    if pack.options != timing.beats.options or pack.source_map != source_map:
        raise ValueError("原稿映射或引擎参数与资产包不一致")
    if build_asset_pack(original, previous=pack, source_map=source_map) != pack:
        raise ValueError("原文重放得到不同的资产证据，请先核对资产包")
    beats = analyze_pipeline(original, pack=pack, source_map=source_map).plan
    camera = build_camera_plan(beats, options=stage.camera.options, timing_options=timing.options)
    if camera.shots != stage.camera.shots or camera.timing.episodes != timing.episodes:
        raise ValueError("重建关联改变了时钟、切片或摄影内容")
    return build_blocking_plan(
        camera, original=original, source_map=source_map, options=stage.options, pack=pack
    )


def _numbered(
    items: tuple[Slice, ...],
    revisions: dict[str, int],
    entries: dict[tuple[str, str], int],
    *,
    audio: bool = False,
) -> tuple[tuple[Requirement, ...], dict[str, int]]:
    ordered: dict[str, Pick] = {}
    frames: dict[str, dict[int, None]] = defaultdict(dict)
    bases: dict[str, dict[Basis, None]] = defaultdict(dict)
    for item in items:
        picks = ((item.audio,) if item.audio else ()) if audio else item.images
        for pick in picks:
            ordered.setdefault(pick.key, pick)
            frames[pick.key][item.number] = None
            bases[pick.key][pick.reason] = None
    # Stable sort: scene, people by first actual need, then props by first operation.
    rank = {"scene": 0, "person": 1, "prop": 2, "audio": 3}
    refs = []
    numbers = {}
    for i, pick in enumerate(sorted(ordered.values(), key=lambda p: rank[p.kind]), 1):
        numbers[pick.key] = i
        index = entries.get(("audio" if audio else "image", pick.card_id)) if pick.card_id else None
        refs.append(
            Requirement(
                number=i,
                kind=pick.kind,
                label=pick.label,
                character_id=pick.identity,
                card_id=pick.card_id,
                revision=revisions[pick.card_id] if pick.card_id else None,
                frames=tuple(frames[pick.key]),
                reasons=tuple(bases[pick.key]),
                status="unresolved" if not pick.card_id else "listed" if index else "unlisted",
                media_index=index,
            )
        )
    return tuple(refs), numbers


def _piece(
    item: Slice, start: int, images: dict[str, int], audio: dict[str, int], layout: int | None
) -> ProductionPiece:
    f = item.frame
    row = item.row
    keys = {images[pick.key] for pick in item.images}
    if layout:
        keys.add(layout)
    return ProductionPiece(
        frame_id=item.number,
        shot_id=f.shot_id,
        timing_id=f.timing_id,
        source_line=f.source_line,
        line_id=f.line_id,
        part=f.part,
        span=f.span,
        start_ms=f.start_ms,
        end_ms=f.end_ms,
        local_start_ms=f.start_ms - start,
        local_end_ms=f.end_ms - start,
        kind=row.kind,
        text=row.text[slice(*f.span)],
        emotion=row.emotion if f.part == 1 else None,
        speaker=row.speaker,
        voice=row.voice,
        channel=item.channel,
        speaker_id=item.speaker_id,
        images=tuple(sorted(keys)),
        audio_number=audio[item.audio.key] if item.audio else None,
    )


def _group(
    stage: BlockingPlan,
    group_id: int,
    cut: Cut,
    items: tuple[Slice, ...],
    layout: bool,
    revisions: dict[str, int],
    entries: dict[tuple[str, str], int],
    *,
    frames: tuple[StageFrame, ...] | None = None,
) -> ProductionGroup:
    head = items[0].frame
    last = items[-1].frame
    source_frames = stage.frames if frames is None else frames
    prior = source_frames[items[0].number - 2] if items[0].number > 1 else None
    opening = open_frame(head, prior)
    closing = close_frame(last)
    pictures, indices = _numbered(items, revisions, entries)
    audios, voices = _numbered(items, revisions, entries, audio=True)
    layout_id = None
    if layout:
        layout_id = len(pictures) + 1
        pictures += (
            Requirement(
                number=layout_id,
                kind="layout",
                label="组首站位",
                frames=(items[0].number,),
                reasons=("layout",),
                status="derived",
                layout_digest=digest(render_layout(opening, group_id, pictures)),
            ),
        )
    pieces = tuple(
        _piece(item, head.start_ms, indices, voices, layout_id if item is items[0] else None)
        for item in items
    )
    errors = [Problem.model_validate({"code": code, "level": "error"}) for code in cut.violations]
    if not stage.pack:
        errors.append(Problem(code="no_pack", level="error"))
    for item in items:
        errors.extend(item.problems)
    for ref in (*pictures, *audios):
        if ref.status == "unresolved":
            if stage.pack and ref.kind not in ("audio", "prop"):
                errors.append(
                    Problem(
                        code="no_card", level="error", frame_id=ref.frames[0], subject=ref.label
                    )
                )
        elif ref.status == "unlisted":
            errors.append(
                Problem(
                    code="missing_audio" if ref.kind == "audio" else "missing_image",
                    level="media",
                    frame_id=ref.frames[0],
                    subject=ref.card_id,
                )
            )
    return ProductionGroup(
        group_id=group_id,
        episode=head.episode,
        scene=head.scene,
        segments=tuple(dict.fromkeys(item.frame.segment_id for item in items)),
        shot_ids=cut.shot_ids,
        previous_group=group_id - 1 if prior and prior.scene == head.scene else None,
        start_ms=head.start_ms,
        end_ms=last.end_ms,
        opening=opening,
        closing=closing,
        pieces=pieces,
        images=pictures,
        audios=audios,
        problems=tuple(dict.fromkeys(errors)),
    )


def _compile(
    stage: BlockingPlan, settings: ProductionOptions, manifest: MediaManifest | None
) -> tuple[ProductionGroup, ...]:
    if manifest:
        if not stage.pack:
            raise ValueError("调度计划未采用资产包，不可套用媒体清单")
        verify_manifest(stage.pack, manifest)
    revisions = {card.id: card.revision for card in stage.pack.cards} if stage.pack else {}
    entries: dict[tuple[str, str], int] = (
        {(m.kind, m.card_id): i for i, m in enumerate(manifest.entries, 1)} if manifest else {}
    )
    buckets, demands = resolve(stage, settings, manifest)
    cuts = cut_groups(stage.camera, demands, settings)
    result = []
    for number, cut in enumerate(cuts, 1):
        items = tuple(chain.from_iterable(buckets[s - 1] for s in cut.shot_ids))
        layout = settings.include_layout and demands[cut.shot_ids[0] - 1].layout
        result.append(_group(stage, number, cut, items, layout, revisions, entries))
    return tuple(result)


class ProductionPlan(ContractModel):
    kind: Literal["jiang-theatre-production-plan"]
    schema_version: Literal["1.0"]
    rules_version: Literal["1.0"]
    blocking_digest: Digest
    context_digest: Digest
    blocking: BlockingPlan
    options: ProductionOptions
    manifest: MediaManifest | None = None
    groups: tuple[ProductionGroup, ...] = Field(min_length=1)

    @property
    def total_ms(self) -> int:
        return self.blocking.total_ms

    @property
    def blocked_groups(self) -> tuple[int, ...]:
        return tuple(g.group_id for g in self.groups if any(p.level == "error" for p in g.problems))

    @property
    def missing(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            dict.fromkeys(
                ("audio" if r.kind == "audio" else "image", r.card_id)
                for g in self.groups
                for r in (*g.images, *g.audios)
                if r.status == "unlisted" and r.card_id
            )
        )

    def require_clear(self, *, media: bool = False) -> None:
        if self.blocked_groups:
            raise ValueError(f"存在生产计划错误，首处 G{self.blocked_groups[0]}；请先查看预检报告")
        if media and (not self.manifest or self.missing):
            raise ValueError("清单缺少所需参考媒体，请先补齐图片和必需音频")

    def trace_group(self, group_id: int) -> ProductionGroup:
        if type(group_id) is not int or not 1 <= group_id <= len(self.groups):
            raise ValueError("不存在该生成组")
        return self.groups[group_id - 1]

    def verify_source(self, text: str, *, source_map: SourceMap | None = None) -> None:
        self.blocking.verify_source(text, source_map=source_map)
        pack = self.blocking.pack
        if pack and build_asset_pack(text, previous=pack, source_map=source_map) != pack:
            raise ValueError("资产包与外部原稿重放不一致")

    def verify_blocking(self, blocking: BlockingPlan) -> None:
        if self.blocking != blocking:
            raise ValueError("调度版本或素材依据与生产计划不匹配")

    @model_validator(mode="after")
    def validate_handoff(self) -> Self:
        if self.blocking_digest != stage_digest(self.blocking) or self.context_digest != _context(
            self.options, self.manifest
        ):
            raise ValueError("调度、参数或媒体清单版本不符")
        cursor = 0
        piece_id = 0
        next_shot = 1
        prior = None
        for number, group in enumerate(self.groups, 1):
            if (
                group.group_id != number
                or group.start_ms != cursor
                or group.shot_ids[0] != next_shot
            ):
                raise ValueError("生成组编号、原镜号或时码不连续")
            if prior and prior.scene == group.scene:
                opened = {a.name: a for a in group.opening.actors}
                if (
                    group.previous_group != prior.group_id
                    or any(opened.get(a.name) != a for a in prior.closing.actors)
                    or group.opening.props != prior.closing.props
                ):
                    raise ValueError("相邻组的人员、道具或接戏来源断开")
            elif group.previous_group or group.opening.props:
                raise ValueError("新场不能继承前一场的站位或道具")
            for piece in group.pieces:
                piece_id += 1
                if piece.frame_id != piece_id or piece_id > len(self.blocking.frames):
                    raise ValueError("调度片遗漏或重复")
                f = self.blocking.frames[piece_id - 1]
                if (
                    group.episode,
                    group.scene,
                    piece.shot_id,
                    piece.timing_id,
                    piece.start_ms,
                    piece.end_ms,
                ) != (f.episode, f.scene, f.shot_id, f.timing_id, f.start_ms, f.end_ms):
                    raise ValueError("生成组跨场或调度片引用、时钟不符")
            next_shot = group.shot_ids[-1] + 1
            prior = group
            cursor = group.end_ms
        if (
            piece_id != len(self.blocking.frames)
            or cursor != self.total_ms
            or next_shot != len(self.blocking.camera.shots) + 1
        ):
            raise ValueError("尾镜或原文片未完整覆盖")
        if self.groups != _compile(self.blocking, self.options, self.manifest):
            raise ValueError("图位、台词、接戏或预检结果与生产规则复算不符")
        return self


def build_production_plan(
    source: str | BlockingPlan,
    *,
    options: ProductionOptions | None = None,
    manifest: MediaManifest | None = None,
    pack: AssetPack | None = None,
    engine_options: EngineOptions | None = None,
    source_map: SourceMap | None = None,
    strict: bool = False,
) -> ProductionPlan:
    if isinstance(source, str):
        selected = pack or build_asset_pack(source, source_map=source_map, options=engine_options)
        if pack and build_asset_pack(source, previous=pack, source_map=source_map) != pack:
            raise ValueError("资产包无法从原文复算")
        analysis = analyze_pipeline(
            source, source_map=source_map, options=engine_options, pack=selected
        )
        stage = build_blocking_plan(
            build_camera_plan(analysis.plan), original=source, source_map=source_map, pack=selected
        )
    else:
        if (
            source_map is not None
            or engine_options is not None
            or (pack is not None and pack != source.pack)
        ):
            raise ValueError("已有调度不支持更换原稿参数或资产包；请先显式重建关联")
        stage = source
    settings = (
        ProductionOptions.model_validate(options) if options is not None else ProductionOptions()
    )
    groups = _compile(stage, settings, manifest)
    plan = ProductionPlan(
        kind="jiang-theatre-production-plan",
        schema_version="1.0",
        rules_version="1.0",
        blocking_digest=stage_digest(stage),
        context_digest=_context(settings, manifest),
        blocking=stage,
        options=settings,
        manifest=manifest,
        groups=groups,
    )
    if strict:
        plan.require_clear()
    return plan


def production_layout_svg(plan: ProductionPlan, group_id: int) -> str:
    group = plan.trace_group(group_id)
    if group.images[-1].kind != "layout":
        raise ValueError("本组未分配组首站位图")
    return render_layout(group.opening, group_id, group.images[:-1])
