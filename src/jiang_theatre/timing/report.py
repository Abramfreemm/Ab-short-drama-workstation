"""Readable timing reports; all calculations use the validated integer clocks."""

from __future__ import annotations

from html import escape

from jiang_theatre.beats.signals import LABELS
from jiang_theatre.timing.plan import TimingPlan

_DELIVERY = {
    "neutral": "普通",
    "quiet": "低声",
    "choked": "哽咽",
    "tense": "紧张",
    "angry": "愤怒或抢白",
    "silence": "静默",
    "action": "动作",
}
_CUT = {
    "line_end": "行末",
    "sentence": "句末",
    "clause": "分句",
    "space": "词间",
    "word": "字符边界",
    "forced": "强切，请复核",
}
_MODE = {"vertical": "快节奏", "horizontal": "慢节奏", "standard": "标准节奏"}


def seconds(ms: int) -> str:
    return f"{ms // 1000}.{ms % 1000:03d}"


def _clock(ms: int) -> str:
    minutes, remainder = divmod(ms, 60_000)
    return f"{minutes:02d}:{seconds(remainder):0>6}"


def _plain(value: str) -> str:
    text = escape(" ".join(value.split()))
    for char in ("\\", "|", "`", "[", "]", "*", "_", "~"):
        text = text.replace(char, "\\" + char)
    return text


def timing_markdown(plan: TimingPlan) -> str:
    options = plan.options
    failed = sum(not e.feasible for e in plan.episodes)
    summary = f"有 {failed} 集预算不足，已保留可播下限" if failed else "全部在目标内"
    out = [
        "# 分集排时与逐镜台词",
        "",
        f"**{summary}** · {len(plan.episodes)} 集 · {len(plan.segments)} 段 · {len(plan.shots)} 个排时镜 · 共 {seconds(plan.total_ms)} 秒",
        "",
        f"{_MODE[options.pace_mode]} · 单段上限 {seconds(options.segment_ms)} 秒 · 每片对白最多 {options.max_dialogue_chars} 个字符",
        "",
        "| 集 | 目标秒 | 自然秒 | 最低秒 | 排定秒 | 尚缺秒 | 分段 | 结果 |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for e in plan.episodes:
        status = (
            "不足"
            if not e.feasible
            else "已压缩"
            if e.duration_ms < e.natural_ms
            else "自然"
            if e.segments
            else "无正文"
        )
        out.append(
            f"| {e.episode} | {seconds(e.target_ms)} | {seconds(e.natural_ms)} | {seconds(e.minimum_ms)} | {seconds(e.duration_ms)} | {seconds(e.shortfall_ms)} | {len(e.segments)} | {status} |"
        )
    out.extend(
        [
            "",
            "目标是上限，不为凑满时长拉长对白。停顿及反应已计入片长。T 编号只表示本计划的排时镜，不是旧分镜编号。",
            "",
            "时码按全剧累计，格式为分:秒.毫秒。字符区间按解析正文从 0 计，含起点、不含终点。表中只预览文本；完整空格、原词和来源坐标以 JSON 为准。",
        ]
    )
    if failed:
        out.extend(["", "## 超出目标的集", ""])
        for e in plan.episodes:
            if e.feasible:
                continue
            fixed = sum(
                p.estimate.pause_ms + p.estimate.reaction_ms
                for segment in e.segments
                for shot in segment.shots
                for p in shot.pieces
            )
            out.append(
                f"- 第 {e.episode} 集：台词和动作至少 {seconds(e.minimum_ms - fixed)} 秒，固定停顿与反应 {seconds(fixed)} 秒。若保留全部内容，目标至少调至 **{seconds(e.minimum_ms)} 秒**。"
            )
    if plan.warnings:
        out.extend(["", "## 需复核", ""])
        out.extend(f"- {_plain(w)}" for w in plan.warnings)
    titles = {e.number: e.title for e in plan.beats.episodes}
    for e in plan.episodes:
        out.extend(["", f"## 第 {e.episode} 集 {_plain(titles[e.episode])}".rstrip()])
        for segment in e.segments:
            scene = plan.beats.scenes[segment.scene - 1]
            out.extend(
                [
                    "",
                    f"### 段 {segment.segment_id} · 场 {segment.scene} · {_plain(scene.header)}",
                    "",
                    f"{_clock(segment.start_ms)} → {_clock(segment.end_ms)} · {seconds(segment.duration_ms)} 秒",
                    "",
                    "| 排时镜 / 单元 | 片段起止 | 规范行 / 字符区间 | 人物与正文预览 | 节拍 / 表达 | 停顿 + 反应 ms | 自然 → 排定秒 | 切点 |",
                    "|---|---|---|---|---|---:|---:|---|",
                ]
            )
            for shot in segment.shots:
                cursor = shot.start_ms
                for piece in shot.pieces:
                    unit = plan.beats.units[int(piece.unit_id[1:]) - 1]
                    line = unit.lines[piece.line_id - unit.lines[0].line_id]
                    who = (
                        "动作"
                        if line.kind == "action"
                        else (line.speaker or "未署名")
                        + ("（画外音）" if line.voice == "vo" else "")
                    )
                    preview = piece.text if len(piece.text) <= 80 else piece.text[:79] + "…"
                    est = piece.estimate
                    a, b = piece.span
                    end = cursor + piece.duration_ms
                    out.append(
                        f"| T{shot.shot_id} / {piece.unit_id} | {_clock(cursor)} → {_clock(end)} | {piece.source_line} / `[{a},{b})` | {_plain(who)}：{_plain(preview)} | {LABELS[unit.primary]} / {_DELIVERY[est.delivery]} | {est.pause_ms} + {est.reaction_ms} | {seconds(est.natural_ms)} → {seconds(piece.duration_ms)} | {_CUT[piece.cut]} |"
                    )
                    cursor = end
    return "\n".join(out) + "\n"
