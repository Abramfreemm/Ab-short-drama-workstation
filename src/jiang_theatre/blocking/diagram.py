"""Dependency-free, script-free floor diagram. User content is text, never markup."""

from __future__ import annotations

from html import escape

from jiang_theatre.blocking.geometry import Point
from jiang_theatre.blocking.plan import BlockingPlan
from jiang_theatre.blocking.report import describe_issue, location
from jiang_theatre.blocking.space import anchor
from jiang_theatre.timing.report import _clock

_INK = "#1c3540"
_MUTED = "#526b72"
_BLUE = "#235bb4"
_AXIS = "#bc4b31"
_COLORS = ("#00786d", "#96502b", "#6c52ac", "#245f8e", "#94516d", "#526e28")


def _safe(text: str, limit: int) -> str:
    raw = " ".join(text.split())
    raw = "".join(
        c
        for c in raw
        if 32 <= ord(c) <= 0xD7FF or 0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF
    )
    return escape(raw if len(raw) <= limit else raw[: limit - 1] + "…")


def _text(
    x: int,
    y: int,
    text: str,
    size: int = 18,
    color: str = _INK,
    *,
    bold: bool = False,
    limit: int = 26,
    align: str = "start",
) -> str:
    weight = 700 if bold else 400
    return f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}" text-anchor="{align}">{_safe(text, limit)}</text>'


def _xy(point: Point) -> tuple[int, int]:
    return 76 + point.x, 862 - point.y


def _line(
    a: Point, b: Point, color: str, *, width: int = 3, dash: str = "", arrow: bool = False
) -> str:
    x, y = _xy(a)
    u, v = _xy(b)
    opts = f' stroke-dasharray="{dash}"' if dash else ""
    if arrow:
        opts += ' marker-end="url(#arrow)"'
    return (
        f'<path d="M{x} {y} L{u} {v}" fill="none" stroke="{color}" stroke-width="{width}"{opts}/>'
    )


def blocking_svg(plan: BlockingPlan, shot_id: int, *, step: int | None = None) -> str:
    """Select a one-based fragment within a C shot, defaulting to its final fragment."""
    frames = plan.trace_shot(shot_id)
    n = len(frames) if step is None else step
    if type(n) is not int or not 1 <= n <= len(frames):
        raise ValueError("指定的镜内片序不存在")
    frame = frames[n - 1]
    shot = plan.camera.shots[shot_id - 1]
    rig = frame.rig
    scene = plan.camera.timing.beats.scenes[frame.scene - 1]
    staff = frame.actors
    palette: dict[str, str] = {}
    for f in plan.frames:
        if f.scene == frame.scene:
            for a in f.actors:
                key = a.card_id or a.name
                if key not in palette:
                    palette[key] = _COLORS[len(palette) % len(_COLORS)]
        if f is frame:
            break
    labels = {key: i for i, key in enumerate(palette, 1)}
    height = max(1000, 525 + len(staff) * 84 + len(frame.props) * 50 + len(frame.issues) * 34)
    order = "  ›  ".join(rig.order_end) or "无已定位人物"
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1520" height="{height}" viewBox="0 0 1520 {height}" role="img" aria-labelledby="title desc">',
        f'<title id="title">C{shot_id} · {_safe(scene.header, 60)} · 调度平面图</title>',
        f'<desc id="desc">归一化舞台的俯视图。画面从左至右：{_safe(order, 250)}。坐标是调度建议，不是实测数据。</desc>',
        '<defs><pattern id="grid" width="50" height="50" patternUnits="userSpaceOnUse" x="76" y="162"><path d="M50 0H0V50" fill="none" stroke="#d8e2df" stroke-width="1"/></pattern>',
        '<marker id="arrow" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0L6 3L0 6Z" fill="#647e83"/></marker></defs>',
        '<rect width="100%" height="100%" fill="#f7f7f2"/>',
        '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif">',
        _text(
            55,
            48,
            f"匠之剧场    /    调度平面图       第 {frame.episode} 集   ·   场 {frame.scene}   ·   段 {frame.segment_id}",
            18,
            _MUTED,
            limit=60,
        ),
        _text(52, 102, f"C{shot_id:02d}   {_safe_title(scene.header)}", 32, bold=True, limit=23),
        _text(
            1075,
            100,
            f"T{frame.timing_id}   /   片 {n} / {len(frames)}     {_clock(frame.start_ms)} – {_clock(frame.end_ms)}",
            19,
            _MUTED,
            align="end",
            limit=64,
        ),
        '<rect x="76" y="162" width="1000" height="700" fill="#ffffff" stroke="#829996" stroke-width="2"/>',
        '<rect x="76" y="162" width="1000" height="700" fill="url(#grid)"/>',
        _text(76, 147, "+Y  ↑  布景深处", 15, _MUTED),
        _text(1076, 147, "舞台右侧  →  +X", 15, _MUTED, align="end"),
    ]
    for i in range(0, 1001, 100):
        out.append(_text(76 + i, 891, str(i), 14, _MUTED, align="middle"))
    for i in range(0, 701, 100):
        out.append(_text(62, 867 - i, str(i), 14, _MUTED, align="end"))
    positions = {a.name: a.end for a in staff}
    if rig.axis:
        out.append(
            _line(positions[rig.axis[0]], positions[rig.axis[1]], _AXIS, width=4, dash="13 8")
        )
    if rig.start != rig.end:
        out.append(_line(rig.start, rig.end, _BLUE, width=4, dash="8 5"))
    out.append(_line(rig.end, rig.aim_end, _BLUE, width=3))
    for a in staff:
        color = palette[a.card_id or a.name]
        prev = a.start
        for node in a.via:
            x, y = _xy(prev)
            if prev != node.point:
                out.extend(
                    [
                        f'<circle cx="{x}" cy="{y}" r="9" stroke="{color}" fill="white" stroke-width="3"/>',
                        _line(prev, node.point, color, width=4, arrow=True),
                    ]
                )
            prev = node.point
        if a.gaze_point:
            out.append(_line(a.end, a.gaze_point, color, width=2, dash="4 6"))
    # Fixed marks are not set decoration. Only draw anchors named in the script.
    shown: set[tuple[int, int]] = set()
    for event in frame.events:
        if event.kind not in ("move", "place", "show") or not event.target:
            continue
        target = anchor(event.target, prop=event.kind != "move")
        if target is None:
            continue
        x, y = _xy(target)
        if (x, y) in shown:
            continue
        shown.add((x, y))
        out.append(_text(x, y + 47, event.target, 15, _MUTED, limit=9, align="middle"))
    for a in staff:
        i = labels[a.card_id or a.name]
        x, y = _xy(a.end)
        color = palette[a.card_id or a.name]
        if a.facing is not None:
            out.append(
                f'<path d="M{x + 23} {y - 7}l13 7 -13 7z" fill="{color}" transform="rotate({-a.facing} {x} {y})"/>'
            )
        out.extend(
            [
                f'<circle cx="{x}" cy="{y}" r="21" fill="{color}" stroke="white" stroke-width="3"/>',
                _text(x, y + 6, str(i), 17, "white", bold=True, align="middle"),
            ]
        )
    for obj in frame.props:
        if obj.point:
            x, y = _xy(obj.point)
            if obj.holder:
                x += 18
                y += 18
            out.append(
                f'<path d="M{x} {y - 10}l10 10 -10 10 -10 -10z" fill="#d99821" stroke="#684814" stroke-width="2"/>'
            )
    x, y = _xy(rig.end)
    angle = rig.heading_end or 0
    if shot.angle == "主观":
        out.append(
            f'<circle cx="{x}" cy="{y}" r="28" fill="none" stroke="{_BLUE}" stroke-width="4"/>'
        )
    else:
        out.append(
            f'<path d="M{x - 17} {y - 13}h30v26h-30z M{x + 14} {y - 7}l12 -7v28l-12 -7z" transform="rotate({-angle} {x} {y})" fill="{_BLUE}" stroke="white" stroke-width="2"/>'
        )
    x, y = _xy(rig.aim_end)
    out.append(
        f'<circle cx="{x}" cy="{y}" r="26" fill="none" stroke="{_BLUE}" stroke-width="2" stroke-dasharray="4 5"/>'
    )
    out.extend(
        [
            _text(76, 937, "红虚线  对话轴", 17, _AXIS),
            _text(280, 937, "蓝实线  摄影方向", 17, _BLUE),
            _text(493, 937, "空心起点  人物动线", 17),
            _text(711, 937, "细点线  视线", 17),
            _text(900, 937, "◆  道具", 17, "#895d10"),
            _text(
                76,
                970,
                "坐标为规划值，非实测比例。图示为本片落点；在场不等于入镜。",
                16,
                _MUTED,
                limit=60,
            ),
            f'<path d="M1112 38V{height - 48}" stroke="#c8d6d2" stroke-width="2"/>',
            _text(1150, 64, "摄影与轴线", 22, bold=True),
            _text(1150, 112, f"{shot.size}  ·  {shot.angle}  ·  {shot.movement}", 23, bold=True),
            _text(1150, 153, "主体   " + shot.focus.label, 17, limit=18),
            _text(1150, 185, "机位   " + location(rig.end), 17, _BLUE),
            _text(1150, 217, "取景   " + location(rig.aim_end), 17, _BLUE),
            _text(
                1150,
                249,
                "轴线   " + (" — ".join(rig.axis) if rig.axis else "未建立"),
                17,
                _AXIS,
                limit=18,
            ),
            _text(1150, 281, "投影   " + order, 17, limit=18),
            _text(1150, 332, "人物与道具", 22, bold=True),
        ]
    )
    y = 376
    for a in staff:
        i = labels[a.card_id or a.name]
        color = palette[a.card_id or a.name]
        out.extend(
            [
                _text(
                    1150,
                    y,
                    f"{i:02d}   {a.name}" + ("  ·  离场" if a.leaving else ""),
                    20,
                    color,
                    bold=True,
                    limit=17,
                ),
                _text(
                    1150,
                    y + 29,
                    f"{a.pose}   {location(a.end)}"
                    + (f"   朝 {a.facing}°" if a.facing is not None else ""),
                    16,
                    _MUTED,
                ),
            ]
        )
        y += 84
    for prop in frame.props:
        out.append(
            _text(
                1150,
                y,
                "◆ " + prop.name + "  /  " + (prop.holder or prop.anchor or "位置待核"),
                17,
                "#895d10",
                limit=18,
            )
        )
        y += 50
    out.append(_text(1150, y + 10, f"接戏检查   /   {len(frame.issues)} 项", 20, bold=True))
    for issue in frame.issues:
        y += 34
        out.append(
            _text(
                1150,
                y + 12,
                describe_issue(issue),
                16,
                _AXIS if issue.severity == "error" else _MUTED,
                limit=20,
            )
        )
    out.append("</g></svg>")
    return "\n".join(out) + "\n"


def _safe_title(header: str) -> str:
    return header if len(header) <= 15 else header[:14] + "…"
