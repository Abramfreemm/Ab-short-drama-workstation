"""Standalone crew diagrams. Calibrated direction arrows, not rendered imagery."""

from __future__ import annotations

from math import cos, radians, sin
from typing import Literal

from jiang_theatre.blocking.geometry import Point
from jiang_theatre.illumination.plan import LightingPlan
from jiang_theatre.illumination.profiles import NAMES
from jiang_theatre.illumination.report import BASIS, MODES, _ambient, _meter, _projection
from jiang_theatre.production.boundary import _safe
from jiang_theatre.timing.report import _clock


def _mark(p: Point) -> tuple[int, int]:
    return p.x + 72, 868 - p.y


def _offset(pair: tuple[int, int], angle: int, distance: int) -> tuple[int, int]:
    x, y = pair
    return x + round(cos(radians(angle)) * distance), y - round(sin(radians(angle)) * distance)


def _arrow(
    start: tuple[int, int], end: tuple[int, int], color: str, width: int = 4, dash: str = ""
) -> str:
    x, y = start
    tx, ty = end
    dx, dy = tx - x, ty - y
    length = (dx * dx + dy * dy) ** 0.5
    if not length:
        return ""
    ux, uy = dx / length, dy / length
    stride = min(16, length * 0.4)
    mx, my = tx - stride * ux, ty - stride * uy
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<path d="M{x} {y}L{tx} {ty}" fill="none" stroke="{color}" stroke-width="{width}"{d}/>'
        f'<path d="M{tx} {ty}L{mx - uy * stride / 2:.1f} {my + ux * stride / 2:.1f}L{mx + uy * stride / 2:.1f} {my - ux * stride / 2:.1f}Z" fill="{color}"/>'
    )


def lighting_svg(
    plan: LightingPlan, frame_id: int, *, at: Literal["opening", "closing"] = "closing"
) -> str:
    if at not in ("opening", "closing"):
        raise ValueError("仅可选择原片开始或结束")
    f = plan.frame(frame_id)
    view = f.opening if at == "opening" else f.closing
    state = plan.state(view.state_id)
    key = state.key
    shot = plan.book.current.shots[f.shot_id - 1]
    h = max(1060, 620 + len(view.people) * 50 + max(0, len(state.sources) - 1) * 40)
    title = f"场 {f.scene}   /   G{f.group_id:02d}    C{f.shot_id:02d}    F{f.frame_id:02d}   ·   {'片首' if at == 'opening' else '片尾'}"
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1620" height="{h}" viewBox="0 0 1620 {h}" role="img">',
        f"<title>{title} · 灯位与摄影机</title>",
        '<rect width="100%" height="100%" fill="#f6f4ee"/>',
        '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#192e39">',
        f'<text x="72" y="62" font-size="32" font-weight="700">{title}</text>',
        f'<text x="73" y="105" font-size="20">导演版 V{plan.book.revision}　{_clock(f.start_ms)} – {_clock(f.end_ms)}　·　原文 {f.source_line}.{f.part}　·　{_safe(shot.focus.label[:18])} / {shot.size} / {shot.angle} / {shot.movement}</text>',
        '<rect x="72" y="168" width="1000" height="700" rx="4" fill="#10232d"/>',
    ]
    for i in range(100, 1000, 100):
        out.append(f'<path d="M{72 + i} 168v700" stroke="#243b45"/>')
    for i in range(100, 700, 100):
        out.append(f'<path d="M72 {168 + i}h1000" stroke="#243b45"/>')
    aim = _mark(view.aim)
    cam = _mark(view.camera)
    for source, ray in zip(state.sources, view.rays, strict=True):
        main = source == key
        color = "#ffb84e" if main else "#c2ad80"
        if ray.relation == "顶光":
            out.append(
                f'<circle cx="{aim[0]}" cy="{aim[1]}" r="48" fill="none" stroke="{color}" stroke-width="4"/>'
            )
            continue
        if ray.world_azimuth is None:
            continue
        if source.placement.point:
            lamp = _mark(source.placement.point)
        else:
            # Draw the distant ray through the target, ending at the nearest floor edge.
            angle = radians(ray.world_azimuth)
            dx, dy = cos(angle), -sin(angle)
            distance = min(
                [
                    280.0,
                    *[
                        (edge - coord) / vector
                        for coord, vector, low, high in (
                            (aim[0], dx, 72, 1072),
                            (aim[1], dy, 168, 868),
                        )
                        if abs(vector) > 1e-9
                        for edge in (high if vector > 0 else low,)
                    ],
                ]
            )
            lamp = _offset(aim, ray.world_azimuth, round(distance))
        out.append(_arrow(lamp, aim, color, 5 if main else 3, "" if main else "6 6"))
        out.append(
            f'<circle cx="{lamp[0]}" cy="{lamp[1]}" r="11" fill="{color}" stroke="#573c0e" stroke-width="2"/>'
        )
    out.append(_arrow(cam, aim, "#68c4ff", 4, "12 6"))
    out.append(
        f'<rect x="{cam[0] - 13}" y="{cam[1] - 11}" width="26" height="22" rx="3" fill="#68c4ff" stroke="#0e4271"/>'
    )
    out.append(
        f'<circle cx="{aim[0]}" cy="{aim[1]}" r="30" stroke="white" stroke-width="2" stroke-dasharray="4 5" fill="none"/>'
    )
    for person in view.people:
        pt = _mark(person.mark)
        degree = person.light.shadow_azimuth
        if degree is not None:
            end = _offset(pt, degree, 75)
            out.append(
                _arrow(
                    pt,
                    (min(1072, max(72, end[0])), min(868, max(168, end[1]))),
                    "#bba2dc",
                    4,
                    "6 4",
                )
            )
        out.extend(
            [
                f'<circle cx="{pt[0]}" cy="{pt[1]}" r="21" stroke="white" stroke-width="2" fill="#137564"/>',
                f'<text x="{pt[0]}" y="{pt[1] + 6}" text-anchor="middle" fill="white" font-weight="700" font-size="18">{person.image_number}</text>',
            ]
        )
    out.extend(
        [
            f'<text x="1124" y="190" font-size="21" font-weight="700">L{state.state_id:02d}　{_ambient(state)}</text>',
            '<path d="M1124 219h425" stroke="#bac7c5"/>',
            f'<text x="1124" y="266" font-size="24" font-weight="700">{(NAMES[key.source] + " · " + BASIS[key.basis]) if key else MODES[state.mode]}</text>',
        ]
    )
    if key:
        pos = key.placement
        origin = (
            f"点光 ({pos.point.x},{pos.point.y})"
            if pos.point
            else f"方向光 {pos.azimuth}°"
            if pos.elevation != 90
            else "正顶"
        )
        out.extend(
            [
                f'<text x="1124" y="308" font-size="19">{origin}　仰角 {pos.elevation}°　{key.kelvin} K</text>',
                f'<text x="1124" y="348" font-size="18">{_meter(state)}</text>',
                f'<text x="1124" y="390" font-size="19" font-weight="700">{_projection(view)}</text>',
            ]
        )
    else:
        out.append('<text x="1124" y="310" font-size="19">不绘制不存在的灯位和投影</text>')
    y = 454
    for s, r in zip(state.sources[1:], view.rays[1:], strict=True):
        out.append(
            f'<text x="1124" y="{y}" font-size="18">辅源 · {NAMES[s.source]} / {r.side} / {r.relation}</text>'
        )
        y += 40
    out.append(
        f'<text x="1124" y="{y}" font-size="21" font-weight="700">人物参考　/　面部受光</text>'
    )
    y += 48
    if not view.people:
        out.append(f'<text x="1124" y="{y}" font-size="18">本端点无人物受光记录</text>')
    for person in view.people:
        out.append(
            f'<text x="1124" y="{y}" font-size="18">图{person.image_number}　{_safe(person.name[:10])}　/　{person.light.face_relation}</text>'
        )
        y += 50
    out.extend(
        [
            '<text x="72" y="930" font-size="19">金色：主光入射　　蓝色：摄影方向　　紫色：地面影向　　绿色：本组人物图号</text>',
            '<text x="72" y="978" font-size="18">平面示意，非实拍测量。+X 向右，+Y 向上；箭头表示方向，不表示照度、灯距或实际影长。</text>',
            f'<text x="1124" y="{h - 55}" font-size="16" fill="#586d75">匠之剧场　/　环境照明　·　{plan.context_digest[:12]}</text>',
            "</g></svg>",
        ]
    )
    return "\n".join(out) + "\n"
