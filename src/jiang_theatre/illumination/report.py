"""Offline crew notes and constrained handoffs. A proposed fixture is not a set fact."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from jiang_theatre.director.report import director_payload
from jiang_theatre.illumination.contracts import Emitter, FrameLighting, LightState, LightView
from jiang_theatre.illumination.plan import LightingPlan
from jiang_theatre.illumination.profiles import NAMES
from jiang_theatre.timing.report import _clock, _plain, seconds

BASIS = {"script": "原文明示", "proposal": "规则建议", "manual": "人工指定"}
MODES = {"lit": "有光", "blackout": "明确黑场", "unlit": "主光待核"}
POWER = {"unknown": "未说明", "on": "已复电", "off": "停电"}
_FIELDS = {"header": "场头", "text": "动作", "emotion": "现场括注"}
_TAGS = {
    "time": "时段",
    "place": "内外",
    "weather": "天气",
    "source": "光源",
    "side": "方位",
    "switch": "开关",
    "color": "色调",
    "power": "市电",
    "blackout": "黑场",
}
_MANUAL = {
    "key": "主光",
    "placement": "灯位",
    "kelvin": "色温",
    "ratio_tenths": "光比",
    "softness": "柔度",
    "dark_percent": "暗部",
}


def _label(emitter: Emitter) -> str:
    m = emitter.placement
    a = (
        f"点位 ({m.point.x},{m.point.y})"
        if m.point
        else "正顶"
        if m.elevation == 90
        else f"方位 {m.azimuth}°"
    )
    return f"{NAMES[emitter.source]}（{BASIS[emitter.basis]}） · {a} / 仰角 {m.elevation}° · {emitter.kelvin} K"


def _ambient(state: LightState) -> str:
    return " / ".join(
        (state.space or "内外未明", state.time or "时段未明", state.weather or "天气未明")
    )


def _meter(state: LightState) -> str:
    if state.ratio_tenths is None:
        return MODES[state.mode]
    return f"主补 {state.ratio_tenths / 10:.1f}:1 · 柔度 {state.softness}% · 暗部 {state.dark_percent}%"


def _projection(view: LightView) -> str:
    if not view.rays:
        return "—"
    ray = view.rays[0]
    shadow = f" · 影 {ray.shadow_azimuth}°" if ray.shadow_azimuth is not None else ""
    return f"{ray.side} / {ray.relation}{shadow}"


def _evidence(plan: LightingPlan, index: int) -> str:
    e = plan.track.evidence[index - 1]
    value = (
        NAMES[e.source]
        if e.kind == "source" and e.source
        else {"on": "开启", "off": "关闭", "flicker": "闪动"}.get(e.value, e.value)
    )
    if e.kind == "blackout":
        value = "全暗"
    return f"E{index} · 行 {e.source_line} {_FIELDS[e.field]}[{e.span[0]}:{e.span[1]}] 「{_plain(e.excerpt)}」→ {_TAGS[e.kind]}：{value}"


def _path(frame: FrameLighting) -> str:
    return " → ".join("L" + str(i) for i in (frame.opening.state_id, *frame.steps))


def lighting_markdown(plan: LightingPlan) -> str:
    book = plan.book
    cut = book.current
    track = plan.track
    out = [
        "# 场景布光与接戏单",
        "",
        f"**导演版 V{book.revision} · {len(track.scenes)} 场 · {len(cut.groups)} 组 · {len(cut.shots)} 镜 · {len(plan.frames)} 片 · {seconds(plan.total_ms)} 秒**",
        "",
        f"照明冲突 {len(plan.errors)} 项，提示 {len(track.issues) - len(plan.errors)} 项。上游阻断组："
        + ("、".join(f"G{i}" for i in cut.blocked_groups) or "无")
        + f"；上游待补媒体 {len(cut.missing)} 项。",
        "",
        "本单区分剧本依据与布光建议。色温、主补光比、柔度、暗部比例为创作起点，不是现场测量。世界方位从场地 +X 轴逆时针计；画左/画右随摄影机改变。片内事件只给出顺序，不捏造精确触发时刻。",
        "",
        "| 场次 | 场头 | 开始环境 | 起始主光 | 灯态 / 生成组 |",
        "|---|---|---|---|---|",
    ]
    for s in track.scenes:
        state = plan.state(s.state_ids[0])
        key = state.key
        out.append(
            f"| {s.episode} 集 / 场 {s.scene} | {_plain(s.header)} | {_ambient(state)} | {_label(key) if key else MODES[state.mode]} | {len(s.state_ids)} / {len(s.group_ids)} |"
        )
    edits = {e.scene: e for e in plan.options.scenes}
    issues: dict[int, list[str]] = defaultdict(list)
    evidence: dict[int, list[int]] = defaultdict(list)
    for issue in track.issues:
        target = f" · F{issue.frame_id}" if issue.frame_id else ""
        if issue.evidence_id:
            target += f" · E{issue.evidence_id}"
        issues[issue.scene].append(
            f"- {'阻断' if issue.level == 'error' else '提示'}{target}：{_plain(issue.detail)}"
        )
    for i, cue in enumerate(track.evidence, 1):
        evidence[cue.scene].append(i)
    for s in track.scenes:
        card = f"`{s.card_id}` r{s.revision}" if s.card_id else "无已关联场景卡"
        out.extend(
            [
                "",
                f"## 场 {s.scene} · {_plain(s.header)}",
                "",
                f"第 {s.episode} 集 · 行 {s.source_line} · 空间方案：{s.profile} · {card}。",
                "",
            ]
        )
        if s.scene in edits:
            out.extend(["人工布光理由：" + _plain(edits[s.scene].reason), ""])
        if issues[s.scene]:
            out.extend([*issues[s.scene], ""])
        out.extend(
            [
                "### 现场依据",
                "",
                *(
                    ["- " + _evidence(plan, k) for k in evidence[s.scene]]
                    or ["无明确照明词位；以下起点仅供现场复核。"]
                ),
                "",
                "### 灯态与布光建议",
                "",
            ]
        )
        for k in s.state_ids:
            state = plan.state(k)
            key = state.key
            cause = "、".join(f"E{i}" for i in state.triggered_by) or "场头起点"
            out.extend([f"**L{k} · {_ambient(state)}**　{cause} · 供电：{POWER[state.power]}", ""])
            if key:
                out.append(f"- 主光：{_label(key)}；{_meter(state)}。")
                for extra in state.sources[1:]:
                    out.append("- 其他光源：" + _label(extra) + "。")
                if state.manual_fields:
                    out.append(
                        "- 人工指定：" + "、".join(_MANUAL[m] for m in state.manual_fields) + "。"
                    )
            else:
                out.append(f"- {MODES[state.mode]}，不指定主灯、光比、色温或影向。")
            out.extend([f"- {state.fill}{state.guidance}", ""])
        if not s.frame_ids:
            continue
        out.extend(
            [
                "### 按摄影镜核对",
                "",
                "| 全剧时码 | 组 / 镜 / 原片 | 原文行.片 · 主体 | 灯态 | 开始 → 结束 · 主光 | 片尾人物受光 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for fid in s.frame_ids:
            f = plan.frame(fid)
            shot = cut.shots[f.shot_id - 1]
            a, b = _projection(f.opening), _projection(f.closing)
            people = (
                "；".join(
                    f"图{x.image_number} {_plain(x.name)}：{x.light.face_relation}"
                    for x in f.closing.people
                )
                or "—"
            )
            out.append(
                f"| {_clock(f.start_ms)}–{_clock(f.end_ms)} | G{f.group_id} / C{f.shot_id} / F{fid} | {f.source_line}.{f.part} · {_plain(shot.focus.label)} | {_path(f)} | {a if a == b else a + ' → ' + b} | {people} |"
            )
    out.extend(
        [
            "",
            "受光“未知”表示人物朝向或几何依据不足；不假设人物直视摄影机。未做视频生成或原始媒体核验。",
            "",
            f"导演版本摘要：`{book.head}`",
            "",
            f"布光上下文：`{plan.context_digest}`",
        ]
    )
    return "\n".join(out) + "\n"


def _subset(plan: LightingPlan, frames: tuple[FrameLighting, ...]) -> dict[str, Any]:
    ids = sorted({i for f in frames for i in (f.opening.state_id, *f.steps)})
    states = [plan.state(k) for k in ids]
    scene = plan.track.scenes[frames[0].scene - 1]
    evidence = sorted(
        {k for state in states for k in (*state.evidence, *state.triggered_by)}
        | {k for f in frames for k in f.evidence}
        | set(scene.header_evidence)
    )
    beats = plan.book.base.blocking.camera.timing.beats
    targets = {f.frame_id for f in frames}
    return {
        "context_digest": plan.context_digest,
        "scene": scene.model_dump(
            mode="json", exclude={"group_ids", "frame_ids", "state_ids"}, exclude_none=True
        ),
        "settings": [
            e.model_dump(mode="json", exclude_none=True)
            for e in plan.options.scenes
            if e.scene == scene.scene
        ],
        "states": [s.model_dump(mode="json", exclude_none=True) for s in states],
        "frames": [f.model_dump(mode="json", exclude_none=True) for f in frames],
        "evidence": [
            {
                "id": i,
                "cue": plan.track.evidence[i - 1].model_dump(mode="json", exclude_none=True),
                "origin": beats.locate(plan.track.evidence[i - 1].source_line).model_dump(
                    mode="json", exclude_none=True
                ),
            }
            for i in evidence
        ],
        "issues": [
            i.model_dump(mode="json", exclude_none=True)
            for i in plan.track.issues
            if i.scene == scene.scene
            and (i.frame_id is None or i.frame_id in targets or i.evidence_id in evidence)
        ],
    }


def lighting_group_payload(plan: LightingPlan, group_id: int) -> dict[str, Any]:
    group = plan.book.current.group(group_id)
    frames = tuple(plan.frame(p.frame_id) for p in group.pieces)
    payload = director_payload(plan.book, group_id)
    payload["kind"] = "jiang-theatre-lighting-group"
    payload["lighting"] = _subset(plan, frames)
    return payload


def lighting_trace(plan: LightingPlan, shot_id: int) -> dict[str, Any]:
    frames = plan.trace_shot(shot_id)
    return {
        "kind": "jiang-theatre-lighting-trace",
        "schema_version": "1.0",
        "head": plan.book.head,
        "revision": plan.book.revision,
        "shot": plan.book.current.shots[shot_id - 1].model_dump(mode="json", exclude_none=True),
        **_subset(plan, frames),
    }


def light_diff_markdown(a: LightingPlan, b: LightingPlan) -> str:
    """Compare physical and camera decisions by the same original C/F IDs, never by L index."""
    if a.book.base_digest != b.book.base_digest:
        raise ValueError("比较需要相同的 3E 基线和原文片号")

    def key(plan: LightingPlan, f: FrameLighting) -> list[dict[str, Any]]:
        phases: list[dict[str, Any]] = []
        for i in (f.opening.state_id, *f.steps):
            state = plan.state(i).model_dump(
                mode="json", exclude={"state_id", "triggered_by", "evidence"}
            )
            if not phases or state != phases[-1]:
                phases.append(state)
        return phases

    def positions(f: FrameLighting) -> tuple[object, ...]:
        # A new local image number alone is not a different physical light.
        return tuple(
            (
                v.aim,
                v.camera,
                v.rays,
                tuple((p.name, p.character_id, p.mark, p.facing, p.light) for p in v.people),
            )
            for v in (f.opening, f.closing)
        )

    def refs(f: FrameLighting) -> tuple[tuple[tuple[str, int], ...], ...]:
        return tuple(
            tuple((p.name, p.image_number) for p in v.people) for v in (f.opening, f.closing)
        )

    rows = []
    lighting = set()
    geometry = set()
    references = set()
    times = set()
    for left, right in zip(a.frames, b.frames, strict=True):
        changes = []
        k = left.shot_id
        if key(a, left) != key(b, right):
            changes.append("场景布光")
            lighting.add(k)
        if positions(left) != positions(right):
            changes.append("机位或受光")
            geometry.add(k)
        if refs(left) != refs(right):
            changes.append("受光人物或图号")
            references.add(k)
        if (left.start_ms, left.end_ms) != (right.start_ms, right.end_ms):
            changes.append("时码")
            times.add(k)
        if changes:
            before = _brief(a, left)
            after = _brief(b, right)
            if changes == ["时码"]:
                before = after = "同一布光与投影"
            rows.append(
                f"| G{left.group_id} / C{k} / F{left.frame_id} | {'、'.join(changes)} | {before} | {after} | {_clock(left.end_ms)} → {_clock(right.end_ms)} |"
            )
    out = [
        f"# 布光对照 · V{a.book.revision} → V{b.book.revision}",
        "",
        "按同一份生产计划的原片逐一对照。机位或受光变化不等于搬动现场灯。",
        "",
        f"场景布光改变 {len(lighting)} 镜；机位或受光改变 {len(geometry)} 镜；受光人物或图号改变 {len(references)} 镜；时码改变 {len(times)} 镜。各项可重叠。",
        "",
        f"方案摘要：`{a.context_digest[:12]}` → `{b.context_digest[:12]}`。",
        "",
        f"照明阻断 {len(a.errors)} → {len(b.errors)} 项；上游阻断 {len(a.book.current.blocked_groups)} → {len(b.book.current.blocked_groups)} 组。",
        "",
    ]
    if rows:
        out.extend(
            [
                "| 组 / 镜 / 原片 | 变化 | 原方案 | 新方案 | 结束时码 |",
                "|---|---|---|---|---|",
                *rows,
            ]
        )
    else:
        out.append("没有片级照明、投影或时码变化。")
    return "\n".join(out) + "\n"


def _brief(plan: LightingPlan, frame: FrameLighting) -> str:
    stages = []
    for k in (frame.opening.state_id, *frame.steps):
        state = plan.state(k)
        key = state.key
        stages.append((_label(key) + " · " + _meter(state)) if key else MODES[state.mode])
    view = frame.closing
    start = frame.opening
    camera = f"机位 ({start.camera.x},{start.camera.y})"
    if view.camera != start.camera:
        camera += f"→({view.camera.x},{view.camera.y})"
    subjects = "、".join(
        f"图{x.image_number} {_plain(x.name)} {x.light.face_relation}" for x in view.people
    )
    return (
        " → ".join(stages)
        + "；"
        + camera
        + " · "
        + _projection(view)
        + ("；" + subjects if subjects else "")
    )
