"""Scoped handoffs, reversible comparisons and a crew-readable acting sheet."""

from __future__ import annotations

from typing import Any

from jiang_theatre.acting.contracts import ActingEdit, ActingFrame, ActingMark
from jiang_theatre.acting.plan import ActingPlan
from jiang_theatre.grading import grade_group_payload, grade_trace
from jiang_theatre.timing.report import _clock, _plain, seconds

_ROLES = {"speaker": "同期说话人", "actor": "动作主体", "listener": "听者", "partner": "同框对手"}
_INTENT = {
    "receive": "接住画外对白",
    "deliver": "完成本句",
    "respond": "保留反应",
    "action": "完成本片动作",
    "support": "配合主体",
}
_TONES = {
    "anger": "愤怒",
    "fear": "惊惧",
    "shock": "惊讶",
    "restraint": "克制",
    "neutral": "中性",
    "sorrow": "伤感",
    "warmth": "温情",
}
_SOURCE = {
    "direction": "原词提示",
    "dialogue": "对白推定",
    "reaction": "反应建议",
    "manual": "人工",
    "carry": "同句接续",
    "grade": "影调推定",
    "neutral": "无倾向",
}
_CHANNELS = {
    "eyes": "眼神",
    "body": "肢体",
    "expression": "表情",
    "breath": "呼吸",
    "voice": "语气",
}
_GUARDS = {
    "dark": "黑场或主光待核",
    "transition": "片内含暗态",
    "unresolved": "身份待核",
    "exit": "离场",
    "back": "背面",
    "foreground": "过肩前景",
    "explicit": "优先原动作",
    "carry": "保留同句节奏",
    "disabled": "已禁用",
    "short": "短片限量",
    "lighting_conflict": "照明冲突",
    "ambiguous": "原词归属待核",
    "suppressed": "指定通道关闭",
    "quiet": "留白",
    "locked": "导演锁镜",
}


def _actor(a: ActingMark) -> str:
    return f"图{a.image_number} {_plain(a.name)} · {_ROLES[a.role]} · {_INTENT[a.intent]}"


def _note(a: ActingMark) -> str:
    return "；".join(f"{_CHANNELS[s.channel]}：{s.text}" for s in a.suggestions) or "不加动作"


def _basis(a: ActingMark) -> str:
    return f"{_TONES[a.tone]} · {a.intensity} · {_SOURCE[a.basis]}"


def _path(a: ActingMark) -> str:
    parts = []
    if not a.present_start:
        parts.append("入场")
    if a.pose_in != a.pose:
        parts.append(f"{a.pose_in} → {a.pose}")
    if a.gaze:
        source = {"explicit": "明示", "dialogue": "对话建议", "inherited": "继承"}[a.gaze_basis]
        parts.append(f"视线：{_plain(a.gaze)}（{source}）")
    if a.continued_from:
        parts.append(f"接 F{a.continued_from}")
    parts.extend(_GUARDS[g] for g in a.guards)
    return "；".join(parts) or "—"


def acting_markdown(plan: ActingPlan) -> str:
    book = plan.grade.lighting.book
    cut = book.current
    edits = {(e.frame_id, e.actor): e for e in plan.options.edits}
    issues = {(i.frame_id, i.actor): i for i in plan.track.issues}
    out = [
        "# 演员表演与接戏单",
        "",
        f"导演版 V{book.revision} · {len(cut.groups)} 组 · {len(cut.shots)} 镜 · {len(plan.frames)} 片 · {seconds(plan.total_ms)} 秒",
        "",
        f"补充建议：{'开启' if plan.options.enabled else '关闭'}；未采用表演调节 {len(issues)} 项；未采用影调请求 {len(plan.grade.track.issues)} 项；照明冲突 {len(plan.grade.lighting.errors)} 项；上游阻断 {len(cut.blocked_groups)} 组。",
        "",
        "先看原词和调度，再选补充建议。倾向和强度（0–100）是表演参考，不是人物心理事实。画外续声不转给听者；原词即使在黑场仍保留，但不表示画面可见。",
    ]
    for group in cut.groups:
        out.extend(
            [
                "",
                f"## G{group.group_id} · 第{group.episode}集 / 场{group.scene} · {_clock(group.start_ms)}–{_clock(group.end_ms)}",
                "",
                "| 摄影镜 / 原片 · 行.片 | 真实声源 | 取景人物与任务 | 倾向 · 强度 · 依据 | 补充建议 | 接戏与限制 |",
                "|---|---|---|---|---|---|",
            ]
        )
        notes = []
        for piece in group.pieces:
            f = plan.frame(piece.frame_id)
            fid = f.frame_id
            stage = cut.frames[fid - 1]
            for n, event in enumerate(stage.events, 1):
                notes.append(
                    f"- F{fid} · 调度 {n} · {_plain(event.actor or '主体待核')}：{_plain(event.excerpt)}"
                )
            prefix = f"| C{f.shot_id} / F{fid} · {f.source_line}.{f.part} · {f.size} / {f.angle} | {_plain(f.speaker or '—')} · {f.channel} |"
            if not f.actors:
                out.append(prefix + " — | — | 不加现场表演 | — |")
            for actor in f.actors:
                out.append(
                    prefix
                    + f" {_actor(actor)} | {_basis(actor)} | {_note(actor)} | {_path(actor)} |"
                )
                key = (fid, actor.name)
                if key in edits:
                    notes.append(
                        f"- F{fid} · {_plain(actor.name)} · 人工理由：{_plain(edits[key].reason)}"
                    )
                if key in issues:
                    notes.append(
                        f"- F{fid} · {_plain(actor.name)} · **未采用**：{issues[key].detail}"
                    )
            names = {a.name for a in f.actors}
            for c in f.cues:
                who = _plain(c.actor) if c.actor else "归属待核"
                if c.actor and c.actor not in names:
                    who += "（非本片取景人物）"
                field = "括注" if c.field == "emotion" else "动作"
                notes.append(
                    f"- F{fid} · 行 {c.source_line} {field}[{c.span[0]}:{c.span[1]}] · {who} · {_CHANNELS[c.kind]}「{_plain(c.excerpt)}」"
                )
        if notes:
            out.extend(["", "### 原词与修订", "", *notes])
    out.extend(
        [
            "",
            f"影调版本：`{plan.grade.context_digest}`",
            "",
            f"表演版本：`{plan.context_digest}`",
            "",
            "此表不改写台词、站位、机位、供电或时码，不生成视频。",
        ]
    )
    return "\n".join(out) + "\n"


def _subset(plan: ActingPlan, frames: tuple[ActingFrame, ...]) -> dict[str, Any]:
    ids = {f.frame_id for f in frames}
    cut = plan.grade.lighting.book.current
    return {
        "context_digest": plan.context_digest,
        "grade_context": plan.grade.context_digest,
        "rules_version": plan.rules_version,
        "enabled": plan.options.enabled,
        "frames": [f.model_dump(mode="json", exclude_none=True) for f in frames],
        "edits": [
            e.model_dump(mode="json", exclude_none=True)
            for e in plan.options.edits
            if e.frame_id in ids
        ],
        "issues": [i.model_dump(mode="json") for i in plan.track.issues if i.frame_id in ids],
        "events": [
            {
                "frame_id": f.frame_id,
                "events": [
                    e.model_dump(mode="json", exclude_none=True)
                    for e in cut.frames[f.frame_id - 1].events
                ],
            }
            for f in frames
            if cut.frames[f.frame_id - 1].events
        ],
    }


def acting_trace(plan: ActingPlan, shot_id: int) -> dict[str, Any]:
    data = grade_trace(plan.grade, shot_id)
    data["kind"] = "jiang-theatre-acting-trace"
    data["acting"] = _subset(plan, tuple(f for f in plan.frames if f.shot_id == shot_id))
    return data


def acting_group_payload(plan: ActingPlan, group_id: int) -> dict[str, Any]:
    data = grade_group_payload(plan.grade, group_id)
    data["kind"] = "jiang-theatre-acting-group"
    group = plan.grade.lighting.book.current.group(group_id)
    data["acting"] = _subset(plan, tuple(plan.frame(p.frame_id) for p in group.pieces))
    return data


def acting_diff_markdown(a: ActingPlan, b: ActingPlan) -> str:
    if a.grade.lighting.book.base_digest != b.grade.lighting.book.base_digest:
        raise ValueError("表演比较需要同一份生产计划")

    def describe(f: ActingFrame, edits: dict[tuple[int, str], ActingEdit]) -> str:
        def line(m: ActingMark) -> str:
            edit = edits.get((f.frame_id, m.name))
            reason = f" · 人工：{_plain(edit.reason)}" if edit else ""
            return f"{_actor(m)} · {_basis(m)} · {_note(m)} · {_path(m)}{reason}"

        notes = "；".join(line(m) for m in f.actors) or "无取景人物"
        return f"{_plain(f.speaker or '—')}（{f.channel}） · {notes}"

    before = {(e.frame_id, e.actor): e for e in a.options.edits}
    after = {(e.frame_id, e.actor): e for e in b.options.edits}
    changed = {key[0] for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    rows = []
    for x, y in zip(a.frames, b.frames, strict=True):
        if x == y and x.frame_id not in changed:
            continue
        clock = f"{_clock(x.start_ms)}–{_clock(x.end_ms)}"
        if (x.start_ms, x.end_ms) != (y.start_ms, y.end_ms):
            clock += f" → {_clock(y.start_ms)}–{_clock(y.end_ms)}"
        rows.append(
            f"| G{x.group_id} / C{x.shot_id} / F{x.frame_id} | {clock} | {x.size} {x.angle} · {describe(x, before)} | {y.size} {y.angle} · {describe(y, after)} |"
        )
    out = [
        "# 表演方案对照",
        "",
        f"`{a.context_digest[:12]}` → `{b.context_digest[:12]}` · {len(rows)} 片变化 · 未采用调节 {len(a.track.issues)} → {len(b.track.issues)} 项。",
        "",
    ]
    if rows:
        out.extend(["| 范围 | 时码 | 原方案 | 新方案 |", "|---|---|---|---|", *rows])
    else:
        out.append("无片级表演变化。")
    return "\n".join(out) + "\n"
