"""Crew sheet, per-shot trace, per-group handoff and changes on a common cut."""

from __future__ import annotations

from typing import Any

from jiang_theatre.acting import acting_group_payload, acting_trace
from jiang_theatre.soundscape.contracts import SoundEdit, SoundFrame
from jiang_theatre.soundscape.plan import SoundPlan
from jiang_theatre.timing.report import _clock, _plain, seconds

_ROUTES = {
    "onsite": "现场",
    "os": "OS",
    "vo": "VO / 旁白",
    "offscreen": "画外音·细类待核",
    "phone": "电话",
    "radio": "对讲 / 无线电",
    "broadcast": "广播",
    "remote": "远端",
    "anonymous": "未署名",
    "none": "无对白",
}
_TONES = {
    "neutral": "自然",
    "angry": "愤怒",
    "quiet": "轻声",
    "choked": "哽咽",
    "tense": "紧张",
    "firm": "坚定",
    "restrained": "克制",
    "question": "疑问",
    "warm": "温和",
}
_BASIS = {
    "explicit": "原括注",
    "acting": "表演参考",
    "dialogue": "句式",
    "plain": "默认",
    "manual": "人工",
}
_STRESS = {"beat": "节拍", "negation": "否定", "manual": "人工"}


def _voice(f: SoundFrame) -> str:
    parts = [_plain(f.speaker)] if f.speaker else []
    if _ROUTES[f.route] != f.speaker and f.route != "onsite":
        parts.append(_ROUTES[f.route])
    if f.channel not in ("远端", "画外音", "无对白", "未署名"):
        parts.append(f.channel)
    if f.audio_number:
        parts.append(f"音{f.audio_number}")
    if f.continued_from:
        parts.append(f"接 F{f.continued_from}")
    if f.continues:
        parts.append("未完")
    if f.manual:
        parts.append("已应用人工设置")
    return " · ".join(parts)


def _delivery(f: SoundFrame) -> str:
    d = f.delivery
    if not d:
        if f.content == "action":
            return "动作不朗读"
        if f.content == "hold":
            return "保留静默，不朗读"
        if f.locked:
            return "导演锁镜，仅保留原声安排"
        if not f.speaker_id:
            return "声源待核，不分配声线"
        return "不补充表达"
    detail = f"{_TONES[d.tone]}（{_BASIS[d.basis]}）· {d.instruction}"
    if d.breath == "as_written":
        detail += "；沿用原呼吸提示，不另加换气"
    elif d.breath == "at_pause":
        detail += "；可在标点停顿内换气"
    elif d.breath == "continuous":
        detail += "；不在切点换气"
    if d.stress:
        s = d.stress
        detail += f"；重音「{_plain(s.excerpt)}」[{s.span[0]}:{s.span[1]}]（{_STRESS[s.basis]}）"
    return detail


def _times(f: SoundFrame) -> str:
    w = f.window
    text = []
    if w.reaction_ms:
        text.append(f"起手 {w.reaction_ms}")
    if w.speech_ms:
        text.append(f"净读 {w.speech_ms}（{w.rate_percent}%）")
    for mark in w.pauses:
        text.append(f"「{_plain(mark.excerpt)}」停 {mark.ms}（位置 {mark.span[0]}）")
    if w.extra_ms:
        text.append(f"其中人工延长 {w.extra_ms}")
    if w.gap_ms:
        text.append(f"行尾 {w.gap_ms}")
    if w.other_ms:
        text.append(f"非发声 {w.other_ms}")
    return "；".join(text)


def _reason(e: SoundEdit) -> str:
    target = f"F{e.frame_id}" if e.frame_id else f"行{e.source_line}"
    changes = []
    if e.disable:
        changes.append("关闭补充表达")
    if e.tone:
        changes.append(_TONES[e.tone])
    if e.stress:
        changes.append(f"重音 [{e.stress[0]}:{e.stress[1]}]")
    if e.no_stress:
        changes.append("不另加重音")
    if e.extra_ms:
        changes.append(f"停顿 +{e.extra_ms} ms")
    return f"{target} · {'，'.join(changes)} · {_plain(e.reason)}"


def sound_markdown(plan: SoundPlan) -> str:
    a = plan.acting
    g = a.grade
    book = g.lighting.book
    cut = book.current
    out = [
        "# 对白与声音导演单",
        "",
        f"导演版 V{book.revision} · {len(cut.groups)} 组 / {len(cut.shots)} 镜 / {len(plan.frames)} 片 · {seconds(plan.total_ms)} 秒。",
        "",
        f"发声 {sum(bool(f.window.speech_ms) for f in plan.frames)} 片 · 现场原词 {sum(len(f.cues) for f in plan.frames)} 处 · 未采用声音调节 {len(plan.track.issues)} 项 · 上游阻断 {len(cut.blocked_groups)} 组 · 表演 / 影调 / 照明待核 {len(a.track.issues)} / {len(g.track.issues)} / {len(g.lighting.errors)} 项。",
        "",
        "净读不含起手、停顿和行尾间隔。100% 表示按该片原定自然语速读，停顿位置为规范正文字符偏移。现场原词不是新增时长，动作与括注均不朗读。",
        "",
        f"补充建议：{'开启' if plan.options.enabled else '关闭'}。声源按原行，不按画面人物分配。音号只在组内有效；时长为计划值，不是录音测量。",
    ]
    for group in cut.groups:
        out.extend(
            [
                "",
                f"## G{group.group_id} · 第{group.episode}集 / 场{group.scene} · {_clock(group.start_ms)}–{_clock(group.end_ms)}",
                "",
                "| 镜 / 片 · 规范行.片 | 时码 | 发声人与声道 | 对白原片 / 现场原词 | 表达建议 | 时间分配（ms） |",
                "|---|---|---|---|---|---|",
            ]
        )
        notes = []
        for piece in group.pieces:
            f = plan.frame(piece.frame_id)
            line = _plain(f.text) if piece.kind == "dialogue" else "—"
            if f.direction:
                notes.append(f"- F{f.frame_id} · 原声标记或括注：{_plain(f.marker or f.direction)}")
            for c in f.cues:
                field = "动作" if c.field == "text" else "括注"
                notes.append(
                    f"- F{f.frame_id} · {c.label}「{_plain(c.excerpt)}」· 行 {c.source_line} {field}[{c.span[0]}:{c.span[1]}]"
                )
                line += f" · {c.label}"
            out.append(
                f"| C{f.shot_id} / F{f.frame_id} · {f.source_line}.{f.part} | {_clock(f.start_ms)}–{_clock(f.end_ms)} | {_voice(f)} | {line} | {_delivery(f)} | {_times(f)} |"
            )
        if notes:
            out.extend(["", *notes])
    if plan.options.edits:
        out.extend(["", "## 人工请求", "", *(f"- {_reason(e)}" for e in plan.options.edits)])
        out.extend(f"- F{i.frame_id} · **未采用**：{i.detail}" for i in plan.track.issues)
    out.extend(
        [
            "",
            f"声音输入：`{plan.input_digest}`",
            "",
            f"声音版本：`{plan.context_digest}`",
            "",
            "本单不修改原话、声源、镜号、灯态或时码，不合成或上传声音。",
        ]
    )
    return "\n".join(out) + "\n"


def _subset(plan: SoundPlan, frames: tuple[SoundFrame, ...]) -> dict[str, Any]:
    ids = {f.frame_id for f in frames}
    lines = {f.source_line for f in frames}
    return {
        "context_digest": plan.context_digest,
        "input_digest": plan.input_digest,
        "rules_version": plan.rules_version,
        "enabled": plan.options.enabled,
        "frames": [f.model_dump(mode="json", exclude_none=True) for f in frames],
        "edits": [
            e.model_dump(mode="json", exclude_none=True)
            for e in plan.options.edits
            if e.frame_id in ids or e.source_line in lines
        ],
        "issues": [i.model_dump(mode="json") for i in plan.track.issues if i.frame_id in ids],
    }


def sound_trace(plan: SoundPlan, shot_id: int) -> dict[str, Any]:
    data = acting_trace(plan.acting, shot_id)
    data["kind"] = "jiang-theatre-sound-trace"
    data["sound"] = _subset(plan, tuple(f for f in plan.frames if f.shot_id == shot_id))
    return data


def sound_group_payload(plan: SoundPlan, group_id: int) -> dict[str, Any]:
    data = acting_group_payload(plan.acting, group_id)
    data["kind"] = "jiang-theatre-sound-group"
    group = plan.acting.grade.lighting.book.current.group(group_id)
    data["sound"] = _subset(plan, tuple(plan.frame(p.frame_id) for p in group.pieces))
    return data


def sound_diff_markdown(a: SoundPlan, b: SoundPlan) -> str:
    if a.acting.grade.lighting.book.base_digest != b.acting.grade.lighting.book.base_digest:
        raise ValueError("声音对照需要同一份生产基线")

    def describe(f: SoundFrame) -> str:
        return (
            f"{_clock(f.start_ms)}–{_clock(f.end_ms)} · {_voice(f)} · {_delivery(f)} · {_times(f)}"
        )

    rows = [
        f"| F{x.frame_id} / 行{x.source_line} | {describe(x)} | {describe(y)} |"
        for x, y in zip(a.frames, b.frames, strict=True)
        if x != y
    ]
    out = [
        "# 声音方案对照",
        "",
        f"`{a.context_digest[:12]}` → `{b.context_digest[:12]}` · {len(rows)} 片变化 · 未采用请求 {len(a.track.issues)} → {len(b.track.issues)} 项。",
        "",
    ]
    if rows:
        out.extend(["| 片 / 行 | 原方案 | 新方案 |", "|---|---|---|", *rows])
    else:
        out.append("无片级声音变化。")
    for p, q, label in ((a, b, "原请求"), (b, a, "新请求")):
        out.extend(f"- {label}：{_reason(e)}" for e in p.options.edits if e not in q.options.edits)
        out.extend(
            f"- {label} F{i.frame_id} 未采用：{i.detail}"
            for i in p.track.issues
            if i not in q.track.issues
        )
    return "\n".join(out) + "\n"
