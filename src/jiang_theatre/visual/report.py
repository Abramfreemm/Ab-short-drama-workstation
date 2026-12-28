"""Effective visual direction, not alternate camera, dialogue or media instructions."""

from __future__ import annotations

from typing import Any

from jiang_theatre.soundscape import sound_group_payload, sound_trace
from jiang_theatre.timing.report import _clock, _plain, seconds
from jiang_theatre.visual.contracts import StyleEdit, StyleFrame, StyleIssue
from jiang_theatre.visual.plan import StylePlan
from jiang_theatre.visual.profiles import StyleProfile

MEDIUM = {"live": "真人写实", "cel": "二维绘制", "cg": "三维渲染"}
TEXTURE = {"clean": "自然纹理", "grain": "细颗粒", "ink": "水墨", "flat": "平涂", "pbr": "物理材质"}
DEPTH = {"layered": "前后分层", "selective": "选择性细节", "deep": "空间通透"}
CONTRAST = {"soft": "柔和", "balanced": "均衡", "bold": "鲜明"}
_BASIS = {
    "global": "全剧",
    "scene": "场次",
    "shot": "单镜",
    "asset": "继承资产",
    "script": "原稿约束",
    "unknown": "待核",
    "disabled": "已关闭",
    "protected": "原样保留",
}
_GUARD = {
    "locked": "导演锁镜",
    "blackout": "明确黑场",
    "unlit": "无可用主光",
    "transition": "含暗态切换",
    "disabled": "关闭附加建议",
    "mixed": "片内有多种画面指示",
    "light_error": "灯态冲突",
    "unmapped": "原有自定义风格待核",
    "unresolved": "图位身份待核",
    "conflict": "锁定资产与画面要求不一致",
}


def _label(p: StyleProfile) -> str:
    return f"{_plain(p.name)} · {MEDIUM[p.medium]} · {TEXTURE[p.texture]} · {DEPTH[p.depth]} · {CONTRAST[p.contrast]} · {'灰阶' if p.treatment == 'monochrome' else '彩色'}"


def _target(edit: StyleEdit) -> str:
    return f"C{edit.shot_id}" if edit.shot_id else f"场{edit.scene}"


def _issue(i: StyleIssue) -> str:
    return f"{_BASIS[i.scope]}{i.target or ''} · F{i.frame_id} · {i.detail}"


def _style(f: StyleFrame, names: dict[str, str]) -> str:
    if f.note:
        return f"{names[f.note.profile_id]}（{_BASIS[f.basis]}）"
    return "；".join(_GUARD[x] for x in f.guards)


def _labels(plan: StylePlan) -> dict[str, str]:
    return {p.fingerprint: f"{_plain(p.name)} · {p.fingerprint[:8]}" for p in plan.track.profiles}


def _facts(p: StylePlan, f: StyleFrame) -> str:
    return "、".join(f"「{_plain(p.track.cues[i - 1].excerpt)}」" for i in f.evidence) or "—"


def _lighting(p: StylePlan, f: StyleFrame) -> str:
    grade = p.sound.acting.grade
    g = grade.frame(f.frame_id)
    point = g.closing
    steps = " → ".join(f"L{i}" for i in f.state_ids)
    key = grade.lighting.state(point.state_id).key
    if not key or point.ratio_tenths is None:
        return steps
    ratio = point.ratio_tenths
    return (
        f"{steps} · 主光 {key.kelvin} K / 画面 {point.look_kelvin} K · {ratio // 10}.{ratio % 10}:1"
    )


def _cards(plan: StylePlan, frames: tuple[StyleFrame, ...]) -> list[dict[str, Any]]:
    pack = plan.sound.acting.grade.lighting.book.base.blocking.pack
    if not pack:
        return []
    ids = {k for f in frames for b in f.bindings for k in (b.card_id, b.character_id) if k}
    latest = max(f.source_line for f in frames)
    return [
        {
            "id": c.id,
            "revision": c.revision,
            "name": c.name,
            "locked": c.manual.locked,
            "traits": [
                t.model_dump(mode="json")
                for t in c.traits
                if t.basis == "literal"
                and t.source_line <= latest
                and t.field not in ("location", "time", "weather")
            ],
        }
        for c in pack.cards
        if c.id in ids
    ]


def style_markdown(p: StylePlan) -> str:
    sound = p.sound
    grade = sound.acting.grade
    book = grade.lighting.book
    cut = book.current
    names = _labels(p)
    out = [
        "# 视觉风格与导演表达",
        "",
        f"风格 V{p.revision} · 导演本 V{book.revision} · {len(cut.groups)} 组 / {len(cut.shots)} 镜 / {len(p.frames)} 片 · {seconds(p.total_ms)} 秒。",
        "",
        f"有表达建议 {sum(f.note is not None for f in p.frames)} 片；风格待核 {len(p.track.issues)} 项；声音 / 表演 / 影调 / 灯光待核 {len(sound.track.issues)} / {len(sound.acting.track.issues)} / {len(grade.track.issues)} / {len(grade.lighting.errors)} 项；上游阻断 {len(cut.blocked_groups)} 组。",
        "",
        "色板仅供未指定区域参考。不要改动年代、地域、服装、道具固有色、人物身份或光源。画面冷暖和光比均来自有效影调计划，不是重新布光。",
        "",
        "## 本版实际使用的配置",
        "",
    ]
    for profile in p.track.profiles:
        out.append(
            f"- `{profile.fingerprint[:8]}` · {_label(profile)} · 主 / 辅 / 强调："
            + " / ".join(f"`{c}`" for c in profile.palette)
        )
    if not names:
        out.append("无附加风格。")
    cards = _cards(p, p.frames)
    if cards:
        out.extend(["", "## 本片使用的资产卡", ""])
        for card in cards:
            facts = "、".join(
                f"{_plain(t['value'])}（行{t['source_line']}）" for t in card["traits"]
            )
            out.append(
                f"- `{card['id']}` v{card['revision']} · {_plain(card['name'])}"
                + (" · 已锁定" if card["locked"] else "")
                + (" · " + facts if facts else "")
            )
    for group in cut.groups:
        out.extend(
            [
                "",
                f"## G{group.group_id} · 第{group.episode}集 / 场{group.scene} · {_clock(group.start_ms)}–{_clock(group.end_ms)}",
                "",
                "| 镜 / 片 · 原行 | 机位与取景人物 | 原稿视觉依据 | 继承灯态及片尾影调 | 风格来源 | 补充表达 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for piece in group.pieces:
            f = p.frame(piece.frame_id)
            people = "、".join(_plain(n) for n in f.people)
            design = f"{f.size} / {f.angle} / {f.movement}" + (f" · {people}" if people else "")
            note = f.note
            words = (
                note.surface + note.palette_use + note.separation + note.continuity
                if note
                else "不追加"
            )
            out.append(
                f"| C{f.shot_id} / F{f.frame_id} · {f.source_line}.{f.part} | {design} | {_facts(p, f)} | {_lighting(p, f)} | {_style(f, names)} | {words} |"
            )
    if p.options.edits or p.track.issues:
        out.extend(["", "## 局部请求与待核项", ""])
        for e in p.options.edits:
            out.append(
                f"- {_target(e)} · {_plain(e.profile.name) if e.profile else '关闭'}：{_plain(e.reason)}"
            )
        out.extend(f"- **未采用** · {_issue(i)}" for i in p.track.issues)
    out.extend(["", "## 版本记录", ""])
    for r in p.history:
        source = f"（恢复 V{r.restored_from}）" if r.restored_from else ""
        out.append(f"- V{r.version} · `{r.head[:12]}` · {_plain(r.reason)}{source}")
    out.extend(
        [
            "",
            f"声音父版本：`{sound.context_digest}`",
            "",
            f"本版：`{p.context_digest}`",
            "",
            "这是文字导演方案，未生成或修改图片、视频和声音。",
        ]
    )
    return "\n".join(out) + "\n"


def _subset(p: StylePlan, frames: tuple[StyleFrame, ...]) -> dict[str, Any]:
    ids = {f.frame_id for f in frames}
    scene = frames[0].scene
    shots = {f.shot_id for f in frames}
    overrides = {f.shot_id for f in frames if f.basis == "shot"}
    overrides.update(e.shot_id for e in p.options.edits if e.shot_id and e.disable)
    include_scene = bool(shots - overrides)
    used = {f.note.profile_id for f in frames if f.note}
    evidence = sorted({i for f in frames for i in f.evidence})
    return {
        "rules_version": p.rules_version,
        "revision": p.revision,
        "context_digest": p.context_digest,
        "sound_context": p.sound.context_digest,
        "frames": [f.model_dump(mode="json", exclude_none=True) for f in frames],
        "profiles": [
            {"id": s.fingerprint, "profile": s.model_dump(mode="json")}
            for s in p.track.profiles
            if s.fingerprint in used
        ],
        "cues": [
            {"number": i, "cue": p.track.cues[i - 1].model_dump(mode="json", exclude_none=True)}
            for i in evidence
        ],
        "cards": _cards(p, frames),
        "edits": [
            e.model_dump(mode="json", exclude_none=True)
            for e in p.options.edits
            if e.shot_id in shots or (e.scene == scene and include_scene)
        ],
        "issues": [
            i.model_dump(mode="json", exclude_none=True)
            for i in p.track.issues
            if i.frame_id in ids
        ],
    }


def style_trace(p: StylePlan, shot_id: int) -> dict[str, Any]:
    data = sound_trace(p.sound, shot_id)
    data["kind"] = "jiang-theatre-style-trace"
    data["style"] = _subset(p, tuple(f for f in p.frames if f.shot_id == shot_id))
    return data


def style_group_payload(p: StylePlan, group_id: int) -> dict[str, Any]:
    data = sound_group_payload(p.sound, group_id)
    data["kind"] = "jiang-theatre-style-group"
    group = p.sound.acting.grade.lighting.book.current.group(group_id)
    data["style"] = _subset(p, tuple(p.frame(piece.frame_id) for piece in group.pieces))
    return data


def style_diff_markdown(a: StylePlan, b: StylePlan) -> str:
    if a.sound != b.sound:
        raise ValueError("只可比较同一声音父版本的视觉方案")

    def describe(f: StyleFrame, names: dict[str, str]) -> str:
        return _style(f, names) + (
            f" · {f.note.surface}{f.note.palette_use}{f.note.separation}{f.note.continuity}"
            if f.note
            else ""
        )

    before, after = _labels(a), _labels(b)
    rows = [
        f"| 场{x.scene} / C{x.shot_id} / F{x.frame_id} | {describe(x, before)} | {describe(y, after)} |"
        for x, y in zip(a.frames, b.frames, strict=True)
        if x != y
    ]
    out = [
        "# 风格版本对照",
        "",
        f"V{a.revision} `{a.context_digest[:12]}` → V{b.revision} `{b.context_digest[:12]}` · {len(rows)} 片变化 · 待核 {len(a.track.issues)} → {len(b.track.issues)} 项。",
        "",
        "同一声音父版本，台词、表演、灯态、机位与时码不变。",
        "",
    ]
    if rows:
        out.extend(["| 范围 | 原方案 | 新方案 |", "|---|---|---|", *rows])
    else:
        out.append("无片级风格变化。")
    for p, q, label in ((a, b, "原版"), (b, a, "新版")):
        for s in p.track.profiles:
            if s not in q.track.profiles:
                out.extend(["", f"- {label} · {_label(s)} · {' / '.join(s.palette)}"])
        for e in p.options.edits:
            if e not in q.options.edits:
                out.append(f"- {label} · {_target(e)} · {_plain(e.reason)}")
        for issue in p.track.issues:
            if issue not in q.track.issues:
                out.append(f"- {label}未采用 · {_issue(issue)}")
    return "\n".join(out) + "\n"
