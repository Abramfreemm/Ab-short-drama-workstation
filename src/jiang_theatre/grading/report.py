"""Explain dynamic recommendations without turning them into emitter settings."""

from __future__ import annotations

from typing import Any

from jiang_theatre.grading.contracts import GradeFrame, GradePoint
from jiang_theatre.grading.plan import GATES, GradePlan
from jiang_theatre.grading.signals import Axes
from jiang_theatre.illumination.profiles import NAMES
from jiang_theatre.illumination.report import MODES, lighting_group_payload, lighting_trace
from jiang_theatre.timing.report import _clock, _plain, seconds

_AXES = {"tension": "张力", "pressure": "压迫", "intimacy": "亲密"}
_ACCENTS = {"contrast": "拉开反差", "compression": "加深暗部", "warmth": "回暖"}
_PROTECT = {"kelvin": "色温", "ratio_tenths": "光比", "softness": "柔度", "dark_percent": "暗部"}


def _numbers(values: tuple[int, ...]) -> str:
    return "、".join(f"F{i}" for i in values) or "无"


def _axes(value: Axes) -> str:
    return f"{value.tension} / {value.pressure} / {value.intimacy}"


def _point(p: GradePoint) -> str:
    if p.ratio_tenths is None:
        return MODES[p.mode]
    return f"{p.ratio_tenths / 10:.1f}:1 · {p.look_kelvin} K · {p.dark_percent}% · {p.softness}%"


def _direction(f: GradeFrame) -> str:
    if f.accent:
        return _ACCENTS[f.accent]
    if f.steps:
        return "跟随灯态"
    if f.closing.mode != "lit":
        return MODES[f.closing.mode]
    if f.peak or f.manual:
        return GATES[f.gate]
    return "常规"


def grade_markdown(plan: GradePlan) -> str:
    parent = plan.lighting
    book = parent.book
    opt = plan.options
    edit = {e.frame_id: e for e in opt.edits}
    issues = {i.frame_id: i for i in plan.track.issues}
    light_notes: dict[int, list[str]] = {}
    for issue in parent.track.issues:
        light_notes.setdefault(issue.scene, []).append(
            f"- 4A {'阻断' if issue.level == 'error' else '提示'}：{_plain(issue.detail)}"
        )
    lines = [
        "# 情绪曲线与动态影调单",
        "",
        f"**导演版 V{book.revision} · {len(plan.track.scenes)} 场 · {len(book.current.groups)} 组 · {len(book.current.shots)} 镜 · {len(plan.frames)} 片 · {seconds(plan.total_ms)} 秒**",
        "",
        f"动态强度 {opt.strength}% · 起势 {opt.attack_ms} ms / 回落 {opt.release_ms} ms · 峰值门槛 {opt.peak_threshold} · 每场至多 {opt.max_accents} 次 · 净间隔至少 {opt.gap_ms} ms。",
        "",
        f"未采用的人工强调 {len(issues)} 项；照明冲突 {len(parent.errors)} 项；上游阻断 {len(book.current.blocked_groups)} 组；待补媒体 {len(book.current.missing)} 项。",
        "",
        "三轴依次为 **张力 / 压迫 / 亲密**，表示剧作提示，不是人物心理测量。下表色温是画面冷暖的创作参考，不指令调节灯具或白平衡。主补光比、暗部与阴影柔度只用于预演。",
        "",
        "| 场次 | 场头 | 峰值片 | 选用强调 | 实际 / 上限 |",
        "|---|---|---|---|---:|",
    ]
    for s in plan.track.scenes:
        title = parent.track.scenes[s.scene - 1].header
        lines.append(
            f"| 第{s.episode}集 · 场{s.scene} | {_plain(title)} | {_numbers(s.peaks)} | {_numbers(s.accents)} | {len(s.accents)} / {s.quota} |"
        )
    for s in plan.track.scenes:
        setup = parent.track.scenes[s.scene - 1]
        lines.extend(["", f"## 场 {s.scene} · {_plain(setup.header)}", ""])
        if not s.frame_ids:
            lines.extend(light_notes.get(s.scene, []))
            lines.append("无原文片，跳过曲线。")
            continue
        for sid in setup.state_ids:
            state = parent.state(sid)
            key = state.key
            base = f"{NAMES[key.source]} {key.kelvin} K" if key else MODES[state.mode]
            lines.append(f"- L{sid} · 4A 基准：{base}。")
        lines.extend(light_notes.get(s.scene, []))
        lines.extend(
            [
                "",
                "| 结束时码 | 组 / 镜 / 片 · 原文行.片 | 原词及提示 | 片尾三轴 | 灯态 | 影调：光比 · 冷暖 · 暗部 · 柔度 | 选择 |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        details = []
        for i in s.frame_ids:
            f = plan.frame(i)
            cues = f.signal.cues
            evidence = (
                "；".join(f"{c.label}「{_plain(c.excerpt[:28])}」" for c in cues[:5])
                or "无新增提示"
            )
            if len(cues) > 5:
                evidence += f" 等 {len(cues)} 处"
            path = " → ".join(f"L{v.state_id}" for v in (f.opening, *f.steps))
            tags = ("峰 · " if f.peak else "") + ("人工 · " if f.manual else "") + _direction(f)
            lines.append(
                f"| {_clock(f.end_ms)} | G{f.group_id} / C{f.shot_id} / F{i} · {f.source_line}.{f.part} | {evidence} | {_axes(f.end)} | {path} | {_point(f.closing)} | {tags} |"
            )
            if f.manual or f.peak or f.steps or f.accent:
                note = f"- **F{i}**　原始 {_axes(f.signal.raw)} → 目标 {_axes(f.target)} → 片尾 {_axes(f.end)}。"
                if f.peak:
                    note += f" {_AXES[f.dominant]}峰。"
                if f.manual:
                    note += " 人工理由：" + _plain(edit[i].reason) + "。"
                if i in issues:
                    note += " **未采用强调**：" + issues[i].detail + "。"
                if f.accent:
                    note += " 本片建议" + _ACCENTS[f.accent] + "，不新增光源。"
                if f.steps:
                    note += (
                        " 事件顺序：" + " → ".join(_point(v) for v in (f.opening, *f.steps)) + "。"
                    )
                elif f.protected and f.closing.mode == "lit":
                    note += " 保留人工设置：" + "、".join(_PROTECT[x] for x in f.protected) + "。"
                details.append(note)
        if details:
            lines.extend(["", "### 峰值、人工干预与灯态切换", "", *details])
    lines.extend(
        [
            "",
            f"照明版本：`{parent.context_digest}`",
            "",
            f"影调版本：`{plan.context_digest}`",
            "",
            "只读建议，不生成或提交媒体。",
        ]
    )
    return "\n".join(lines) + "\n"


def _subset(plan: GradePlan, frames: tuple[GradeFrame, ...]) -> dict[str, Any]:
    ids = {f.frame_id for f in frames}
    beats = plan.lighting.book.base.blocking.camera.timing.beats
    return {
        "context_digest": plan.context_digest,
        "rules_version": plan.rules_version,
        "options": plan.options.model_dump(mode="json", exclude={"edits"}, exclude_none=True),
        "edits": [
            e.model_dump(mode="json", exclude_none=True)
            for e in plan.options.edits
            if e.frame_id in ids
        ],
        "issues": [q.model_dump(mode="json") for q in plan.track.issues if q.frame_id in ids],
        "frames": [f.model_dump(mode="json", exclude_none=True) for f in frames],
        "origins": [
            {
                "frame_id": f.frame_id,
                "origin": beats.locate(f.source_line).model_dump(mode="json", exclude_none=True),
            }
            for f in frames
        ],
    }


def grade_trace(plan: GradePlan, shot_id: int) -> dict[str, Any]:
    data = lighting_trace(plan.lighting, shot_id)
    frames = tuple(f for f in plan.frames if f.shot_id == shot_id)
    data["kind"] = "jiang-theatre-grade-trace"
    data["grading"] = _subset(plan, frames)
    return data


def grade_group_payload(plan: GradePlan, group_id: int) -> dict[str, Any]:
    data = lighting_group_payload(plan.lighting, group_id)
    frames = tuple(
        plan.frame(p.frame_id) for p in plan.lighting.book.current.group(group_id).pieces
    )
    data["kind"] = "jiang-theatre-grade-group"
    data["grading"] = _subset(plan, frames)
    return data


def _looks(f: GradeFrame) -> tuple[tuple[object, ...], ...]:
    return tuple(
        (p.mode, p.look_kelvin, p.ratio_tenths, p.softness, p.dark_percent)
        for p in (f.opening, *f.steps, f.closing)
    )


def _lighting(p: GradePlan, f: GradeFrame) -> tuple[dict[str, Any], ...]:
    # A renumbered L in a later scene does not mean its lamps have moved.
    return tuple(
        p.lighting.state(step.state_id).model_dump(exclude={"state_id", "evidence", "triggered_by"})
        for step in (f.opening, *f.steps)
    )


def grade_diff_markdown(a: GradePlan, b: GradePlan) -> str:
    if a.lighting.book.base_digest != b.lighting.book.base_digest:
        raise ValueError("影调比较需要同一份 3E 生产基线")
    counts = {"目标": 0, "情绪曲线": 0, "峰值或强调": 0, "影调": 0, "现场照明": 0, "时码": 0}
    rows = []
    for x, y in zip(a.frames, b.frames, strict=True):
        tags = []
        if (x.target, x.manual) != (y.target, y.manual):
            tags.append("目标")
        if (x.start, x.end) != (y.start, y.end):
            tags.append("情绪曲线")
        if (x.peak, x.accent) != (y.peak, y.accent) or (
            (x.peak or x.manual or y.manual) and x.gate != y.gate
        ):
            tags.append("峰值或强调")
        if _looks(x) != _looks(y):
            tags.append("影调")
        if _lighting(a, x) != _lighting(b, y):
            tags.append("现场照明")
        if (x.start_ms, x.end_ms) != (y.start_ms, y.end_ms):
            tags.append("时码")
        if tags:
            for tag in tags:
                counts[tag] += 1
            rows.append(
                f"| G{x.group_id} / C{x.shot_id} / F{x.frame_id} | {'、'.join(tags)} | {_axes(x.end)} → {_axes(y.end)} | {_point(x.closing)} → {_point(y.closing)} | {_direction(x)} → {_direction(y)} | {_clock(x.end_ms)} → {_clock(y.end_ms)} |"
            )
    out = [
        "# 动态影调对照",
        "",
        f"方案 `{a.context_digest[:12]}` → `{b.context_digest[:12]}` · 导演 V{a.lighting.book.revision} → V{b.lighting.book.revision}",
        "",
        "、".join(f"{k} {v} 片" for k, v in counts.items()) + "。分类可重叠。",
        "",
        "三轴：张力 / 压迫 / 亲密。影调：主补光比 · 画面冷暖参考 · 暗部 · 柔度。现场照明只比较灯态，机位变化请另用 lighting diff。",
        "",
    ]
    if rows:
        out.extend(
            [
                "| 范围 | 变化 | 片尾三轴 | 片尾影调 | 选择 | 结束时码 |",
                "|---|---|---|---|---|---|",
                *rows,
            ]
        )
    else:
        out.append("无片级变化。")
    return "\n".join(out) + "\n"
