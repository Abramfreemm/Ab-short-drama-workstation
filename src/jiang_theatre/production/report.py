"""Local handoff views. No implicit media access and no rendering service payloads."""

from __future__ import annotations

from typing import Any

from jiang_theatre.blocking.contracts import StageFrame
from jiang_theatre.camera.contracts import CameraShot
from jiang_theatre.production.contracts import Boundary, Problem, ProductionGroup, Requirement
from jiang_theatre.production.media import MediaEntry
from jiang_theatre.production.plan import ProductionPlan, production_layout_svg
from jiang_theatre.timing.report import _clock, _plain, seconds

_PROBLEMS = {
    "too_long": "单镜超过组时长上限，回到排时或摄影调整，不截断台词",
    "too_short": "当前组达不到最短时长，尝试同场重组或调整上游预算",
    "too_many_images": "单镜图片需求超限，核对站位或更换容量配置",
    "too_many_audios": "单镜音频需求超限，核对声源和容量配置",
    "version_conflict": "单镜内出现同一身份的不同造型或同一实物的不同状态，需重新划分摄影镜",
    "no_pack": "上游未采用资产包，请用原件和对应包重建关联",
    "no_card": "缺少唯一的现场人物或场景卡，需先核对身份",
    "no_voice": "原发言人没有唯一身份卡，不用画面主体替代",
    "anonymous": "未署名；请核实原发言人",
    "missing_image": "缺少清单图片",
    "missing_audio": "缺少清单参考音频",
    "pending_identity": "本场存在待确认身份或同名实物，请先核对确认表",
    "continuity": "原资产包存在状态冲突",
    "spatial": "调度复核",
    "budget": "原排时超出本集预算",
    "ambiguous": "同一人物的当前妆造不唯一",
    "missing_performer": "镜头人物未在调度中定位",
    "unknown_prop": "没有唯一的本片道具版本，请核对原文和道具卡",
}
_LEVEL = {"warning": "提示", "error": "阻断", "media": "待备料"}
_KIND = {"scene": "场景", "person": "人物", "prop": "道具", "layout": "站位", "audio": "发言人"}
_STATE = {"unlisted": "待备料", "unresolved": "未关联", "derived": "本地派生", "listed": "清单已列"}
_BASIS = {
    "scene": "场头",
    "primary": "主体",
    "partner": "对手",
    "action": "现场动作",
    "contact": "操作或交接",
    "prop": "实物",
    "gaze": "视线",
    "detail": "局部",
    "layout": "开场坐标",
    "voice": "原发言",
}


def _range(prefix: str, values: tuple[int, ...]) -> str:
    return (
        f"{prefix}{values[0]}" if len(values) == 1 else f"{prefix}{values[0]}–{prefix}{values[-1]}"
    )


def _state(b: Boundary) -> str:
    people = (
        "、".join(f"{_plain(a.name)} ({a.point.x},{a.point.y}) {a.pose}" for a in b.actors)
        or "无已定位人物"
    )
    props = (
        "；".join(
            _plain(x.name)
            + "："
            + _plain(x.holder or x.anchor or "待核")
            + ("（损坏）" if x.condition == "damaged" else "")
            for x in b.props
        )
        or "无已知物件"
    )
    return f"{people}。{props}。机位 ({b.camera.x},{b.camera.y})。"


def _problem(p: Problem, plan: ProductionPlan) -> str:
    label = _LEVEL[p.level]
    at = ""
    if p.frame_id:
        f = plan.blocking.frames[p.frame_id - 1]
        at = f" · C{f.shot_id} / 行 {f.source_line}.{f.part}"
    return f"{label}{at}：{_PROBLEMS[p.code]}" + (" · " + _plain(p.subject) if p.subject else "")


def _slot(ref: Requirement, plan: ProductionPlan) -> str:
    key = "音" if ref.kind == "audio" else "图"
    source = f"`{ref.card_id}` · r{ref.revision}" if ref.card_id else "—"
    if ref.character_id and ref.card_id != ref.character_id:
        source += f"（身份 `{ref.character_id}`）"
    reason = "、".join(_BASIS[tag] for tag in ref.reasons)
    status = _STATE[ref.status]
    if ref.media_index and plan.manifest:
        status += "：" + _plain(plan.manifest.entries[ref.media_index - 1].path)
    rows = "、".join(
        dict.fromkeys(
            f"{plan.blocking.frames[k - 1].source_line}.{plan.blocking.frames[k - 1].part}"
            for k in ref.frames
        )
    )
    return f"| {key}{ref.number} | {_KIND[ref.kind]} · {_plain(ref.label)} | {source} | {reason} · {rows} | {status} |"


def _details(g: ProductionGroup, plan: ProductionPlan) -> list[str]:
    shots = _range("C", g.shot_ids)
    out = [
        f"## G{g.group_id:02d} · 第 {g.episode} 集 / 场 {g.scene} · {shots} · {seconds(g.duration_ms)} 秒",
        "",
        f"{_clock(g.start_ms)} → {_clock(g.end_ms)}　·　原段 {_range('', g.segments)}　·　"
        + (f"接 G{g.previous_group:02d}" if g.previous_group else "新场，独立起始"),
        "",
        "- **开场**：" + _state(g.opening),
        "- **收尾**：" + _state(g.closing),
        "",
        "| 组内编号 | 所需对象 | 卡号与修订 | 依据 · 规范行.片 | 状态 |",
        "|---|---|---|---|---|",
        *(_slot(ref, plan) for ref in (*g.images, *g.audios)),
        "",
        "| 组内秒 | 镜号 · 规范行.片 | 摄影 | 使用图位 | 声音 | 原文 |",
        "|---|---|---|---|---|---|",
    ]
    for p in g.pieces:
        shot = plan.blocking.camera.shots[p.shot_id - 1]
        sound = (
            (_plain(p.speaker) + " · " if p.speaker else "")
            + p.channel
            + (f" · 音{p.audio_number}" if p.audio_number else "")
        )
        original = (
            "（" + _plain(p.emotion) + "）" if p.emotion and p.voice != "vo" else ""
        ) + _plain(p.text)
        refs = "、".join(f"图{i}" for i in p.images)
        design = f"{_plain(shot.focus.label)} · {shot.size} / {shot.angle} / {shot.movement}"
        out.append(
            f"| {seconds(p.local_start_ms)}–{seconds(p.local_end_ms)} | C{p.shot_id} / T{p.timing_id} · {p.source_line}.{p.part} | {design} | {refs} | {sound} | {original} |"
        )
    out.extend(
        [
            "",
            *(f"- {_problem(problem, plan)}" for problem in g.problems if problem.level != "media"),
            "",
        ]
    )
    return out


def production_markdown(plan: ProductionPlan) -> str:
    opt = plan.options
    out = [
        "# 视频生产计划 · 分组与参考清单",
        "",
        f"**{len(plan.groups)} 组 · {len(plan.blocking.camera.shots)} 镜 · {len(plan.blocking.frames)} 片 · {seconds(plan.total_ms)} 秒**",
        "",
        f"计划阻断 {len(plan.blocked_groups)} 组，待补媒体 {len(plan.missing)} 项（按卡和类型去重）。参考音频"
        + ("必需" if opt.require_audio else "可选")
        + "。",
        "",
        f"每组 {seconds(opt.min_ms)}–{seconds(opt.max_ms)} 秒，最多 {opt.max_shots} 镜、{opt.max_images} 图、{opt.max_audios} 音。"
        + ("遵守原分段。" if opt.preserve_segments else "允许同场重组。"),
        "",
        "图号与音号按组重新编号。组首站位由开场快照派生，不是上一镜末图或实拍。表内在场状态不代表入镜。此报告不读取磁盘媒体，不代表已经生成或提交。",
        "",
        "| 生成组 | 集 / 场 | 摄影镜 | 秒数 | 图 / 音 | 预检 |",
        "|---|---|---|---:|---:|---|",
    ]
    for g in plan.groups:
        counts = [
            f"{_LEVEL[level]} {count}"
            for level in ("error", "media", "warning")
            if (count := sum(p.level == level for p in g.problems))
        ]
        out.append(
            f"| G{g.group_id:02d} | {g.episode} / {g.scene} | {_range('C', g.shot_ids)} | {seconds(g.duration_ms)} | {len(g.images)} / {len(g.audios)} | {'、'.join(counts) or '清单完整'} |"
        )
    out.append("")
    if plan.missing:
        out.extend(
            [
                "## 待补媒体",
                "",
                "以下是按卡号扫描时的建议文件名，非已存在的素材。图片也可用 JPEG 或 WebP。",
                "",
            ]
        )
        for kind, card in plan.missing:
            out.append(f"- `{card}.{'png' if kind == 'image' else 'wav'}`")
        out.append("")
    for problem in plan.blocking.camera.warnings:
        out.append("- 上游提示：" + _plain(problem))
    out.append("")
    for g in plan.groups:
        out.extend(_details(g, plan))
    return "\n".join(out).rstrip() + "\n"


def group_payload(plan: ProductionPlan, group_id: int) -> dict[str, Any]:
    """Return a scoped, read-only handoff. Exclude unrelated script text and media paths."""
    group = plan.trace_group(group_id)
    return _handoff(
        plan,
        group,
        plan.blocking.camera.shots,
        plan.blocking.frames,
        plan.manifest.entries if plan.manifest else (),
        production_layout_svg(plan, group_id) if group.images[-1].kind == "layout" else None,
    )


def _handoff(
    plan: ProductionPlan,
    group: ProductionGroup,
    camera: tuple[CameraShot, ...],
    frames: tuple[StageFrame, ...],
    entries: tuple[MediaEntry, ...],
    svg: str | None,
) -> dict[str, Any]:
    beats = plan.blocking.camera.timing.beats
    refs = (*group.images, *group.audios)
    # Include only the chosen card revisions and their final design text, not
    # unrelated cards, history, other groups' usages or private workstation paths.
    chosen = {r.card_id for r in refs if r.card_id}
    visual = {r.card_id for r in group.images if r.card_id}
    cards = (
        [
            {
                "id": c.id,
                "kind": c.kind,
                "name": c.name,
                "revision": c.revision,
                "parent_id": c.parent_id,
                # An offscreen-only speaker needs identity metadata, not a face prompt.
                "prompts": c.prompts.model_dump(mode="json") if c.id in visual else None,
            }
            for c in plan.blocking.pack.cards
            if c.id in chosen
        ]
        if plan.blocking.pack
        else []
    )
    indices = sorted({r.media_index for r in refs if r.media_index})
    files = [{"index": i, "entry": entries[i - 1].model_dump(mode="json")} for i in indices]
    shots = []
    for key in group.shot_ids:
        shot = camera[key - 1]
        shots.append(shot.model_dump(mode="json", exclude_none=True))
    origins = [
        {
            "frame_id": p.frame_id,
            "origin": beats.locate(p.source_line).model_dump(mode="json", exclude_none=True),
        }
        for p in group.pieces
    ]
    return {
        "kind": "jiang-theatre-production-group",
        "schema_version": "1.0",
        "blocking_digest": plan.blocking_digest,
        "context_digest": plan.context_digest,
        "source_sha256": beats.source_sha256,
        "group": group.model_dump(mode="json", exclude_none=True),
        "camera": shots,
        "origins": origins,
        "stage_frames": [
            frames[p.frame_id - 1].model_dump(mode="json", exclude_none=True) for p in group.pieces
        ],
        "options": plan.options.model_dump(mode="json"),
        "pack_digest": beats.pack_digest,
        "cards": cards,
        "media": files,
        "layout_svg": svg,
    }
