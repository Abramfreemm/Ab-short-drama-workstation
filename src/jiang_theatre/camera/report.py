"""Readable camera proposals and comparisons, always aligned on the 3B clock."""

from __future__ import annotations

from collections import Counter
from itertools import groupby

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.beats.signals import LABELS
from jiang_theatre.camera.contracts import CameraShot
from jiang_theatre.camera.plan import CameraPlan, compare_camera_plans
from jiang_theatre.camera.references import reference_index
from jiang_theatre.timing.report import _clock, _plain, seconds

_DENSITY = {"auto": "自动", "sparse": "舒展", "dense": "紧凑"}
_FIELDS = {"header": "场头", "text": "正文", "emotion": "括注"}
_CUES = {
    **LABELS,
    "prop": "实物",
    "actor": "人物",
    "interaction": "操作",
    "motion": "位移",
    "entry": "入场",
    "exit": "离场",
    "gaze": "视线",
    "scale": "空间",
    "group": "群体",
    "silence": "停顿",
    "detail": "局部",
}


def _subject(shot: CameraShot) -> str:
    focus = shot.focus
    label = _plain(focus.label)
    if focus.role == "listener" and focus.context_id:
        return f"{label}（参照 T{focus.context_id}）"
    if focus.partner:
        label += f" / 对手 {_plain(focus.partner)}"
    if focus.context_id:
        label += f"（参照 T{focus.context_id}）"
    return label


def _design(shot: CameraShot) -> str:
    return f"{shot.size} · {shot.angle} · {shot.movement}"


def _ids(shot: CameraShot) -> str:
    a, b = shot.timing_ids[0], shot.timing_ids[-1]
    return f"T{a}" if a == b else f"T{a}–T{b}"


def _evidence(shot: CameraShot) -> str:
    # All coordinates remain available in JSON. Collapse the two descriptions of
    # the same prop here when a more specific interaction is present.
    interactions = {(c.line_id, c.field, c.span) for c in shot.cues if c.kind == "interaction"}
    items = []
    for cue in shot.cues:
        if cue.kind == "prop" and (cue.line_id, cue.field, cue.span) in interactions:
            continue
        items.append(
            f"{cue.source_line}行{_FIELDS[cue.field]}「{_plain(cue.excerpt)}」{_CUES[cue.kind]}"
        )
    return "；".join(items)


def camera_markdown(plan: CameraPlan, *, pack: AssetPack | None = None) -> str:
    timing = plan.timing
    slots = timing.shots
    refs = reference_index(timing, pack) if pack else None
    moves = Counter(s.movement for s in plan.shots)
    out = [
        "# 摄影决策单",
        "",
        f"方案 {plan.options.variant} · {_DENSITY[plan.options.density]}密度 · {len(timing.episodes)} 集 · {len(timing.segments)} 段 · {len(slots)} 个排时镜 → **{len(plan.shots)} 个摄影镜** · {seconds(plan.total_ms)} 秒",
        "",
        "运镜分布：" + "、".join(f"{name} {n}" for name, n in moves.items()) + "。",
        "",
        "C 是本版摄影镜，T 是原排时镜。合镜不改台词、声源和时码；画外续声表示画面切走后原说话人继续说。构图是建议，不证明身份、站位或道具归属。",
        "",
        "时间为全剧累计的分:秒.毫秒。正文列为预览；完整台词、括注和原始字符区间可按 C 号追溯。",
    ]
    if refs is not None:
        out.extend(["", "资产候选按原文行和切片复核，只供查阅；不是新镜头的素材绑定。"])
    if plan.warnings:
        out.extend(["", "## 需复核", "", *(f"- {_plain(w)}" for w in plan.warnings)])
    titles = {ep.number: ep.title for ep in timing.beats.episodes}
    for scene, group in groupby(plan.shots, key=lambda s: s.scene):
        header = timing.beats.scenes[scene - 1]
        ep = header.episode
        shots = list(group)
        out.extend(
            [
                "",
                f"## 第 {ep} 集 {_plain(titles[ep])} · 场 {scene} · {_plain(header.header)}",
                "",
                "| 摄影镜 / 排时镜 | 段 · 时码 | 目的与主体 | 景别 · 机位 · 运镜 | 声音与正文预览 |",
                "|---|---|---|---|---|",
            ]
        )
        for shot in shots:
            pieces = [p for key in shot.timing_ids for p in slots[key - 1].pieces]
            unit = timing.beats.units[int(pieces[0].unit_id[1:]) - 1]
            text = ""
            for i, piece in enumerate(pieces):
                row = unit.lines[piece.line_id - unit.lines[0].line_id]
                if i and piece.part == 1:
                    text += " "
                if piece.part == 1 and row.emotion and row.voice != "vo":
                    text += f"（{row.emotion}）"
                text += piece.text
            preview = text if len(text) <= 90 else text[:89] + "…"
            sound = (f"{_plain(shot.speaker)} · " if shot.speaker else "") + shot.audio
            out.append(
                f"| **C{shot.shot_id}** / {_ids(shot)} | {shot.segment_id} · {_clock(shot.start_ms)} → {_clock(shot.end_ms)} | {shot.purpose} · {_subject(shot)} | {_design(shot)} | {sound}：{_plain(preview)} |"
            )
        out.extend(["", "### 取景依据", ""])
        for shot in shots:
            evidence = _evidence(shot)
            lines = "、".join(map(str, shot.source_lines))
            out.append(
                f"- **C{shot.shot_id}** · 规范行 {lines}。"
                + "".join(_plain(r) for r in shot.reasons)
            )
            if evidence:
                out.append(f"  - 线索：{evidence}。")
            if refs is not None:
                for key in shot.timing_ids:
                    out.append(
                        f"  - T{key} 候选：{', '.join(_plain(c) for c in refs[key]) or '无充分依据'}。"
                    )
    return "\n".join(out) + "\n"


def _describe(shot: CameraShot) -> str:
    return f"C{shot.shot_id}（{_ids(shot)}）{shot.purpose} · {_subject(shot)} · {shot.audio} · {_design(shot)}"


def camera_diff_markdown(before: CameraPlan, after: CameraPlan) -> str:
    changes = compare_camera_plans(before, after)
    out = [
        "# 摄影方案对照",
        "",
        f"前：方案 {before.options.variant} / {_DENSITY[before.options.density]} / {len(before.shots)} 镜。后：方案 {after.options.variant} / {_DENSITY[after.options.density]} / {len(after.shots)} 镜。",
        "",
        f"两版共用同一份 {seconds(before.total_ms)} 秒排时；{len(changes)} 个 T 镜的摄影安排有变化。切点合并后 C 号可能顺延，以下按 T 号对齐。",
        "",
        "“声音”指同期与画外续声等呈现方式，不代表更换发言人、配音或台词。",
    ]
    if changes:
        out.extend(["", "| 排时镜 | 变化项 | 前版 | 后版 |", "|---|---|---|---|"])
    for change in changes:
        a = before.shots[change.before_id - 1]
        b = after.shots[change.after_id - 1]

        out.append(
            f"| T{change.timing_id} | {'、'.join(change.fields)} | {_describe(a)} | {_describe(b)} |"
        )
    return "\n".join(out) + "\n"
