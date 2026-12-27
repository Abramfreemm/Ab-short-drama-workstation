"""Cut boundaries are pre-action and post-exit, not screenshots of the last frame."""

from __future__ import annotations

from html import escape
from typing import cast

from jiang_theatre.blocking import StageFrame
from jiang_theatre.blocking.contracts import Pose
from jiang_theatre.production.contracts import Boundary, Position, Requirement


def close_frame(frame: StageFrame) -> Boundary:
    actors = tuple(
        Position(
            name=a.name,
            character_id=a.card_id,
            point=a.end,
            pose=a.pose,
            facing=a.facing,
            gaze=a.gaze if a.gaze not in {x.name for x in frame.actors if x.leaving} else None,
        )
        for a in frame.actors
        if not a.leaving
    )
    active = {a.name for a in actors}
    return Boundary(
        actors=actors,
        props=tuple(p for p in frame.props if not p.holder or p.holder in active),
        camera=frame.rig.end,
        aim=frame.rig.aim_end,
    )


def open_frame(frame: StageFrame, prior: StageFrame | None) -> Boundary:
    previous = close_frame(prior) if prior and prior.scene == frame.scene else None
    known = {a.name: a for a in previous.actors} if previous else {}
    actors = []
    for a in frame.actors:
        if a.basis == "entrance":
            continue
        if a.name in known:
            actors.append(known[a.name])
        else:
            # A first static position is not a walk. Only a literal static pose
            # is available at frame start; "坐下" and "起身" remain transitions.
            first_pose = next(
                (event for event in frame.events if event.kind == "pose" and event.actor == a.name),
                None,
            )
            pose = a.pose_in
            if (
                first_pose
                and first_pose.target
                and any(
                    word in first_pose.excerpt
                    for word in (
                        "站在",
                        "坐在",
                        "跪在",
                        "躺在",
                        "蹲在",
                        "站着",
                        "坐着",
                        "跪着",
                        "躺着",
                        "蹲着",
                    )
                )
            ):
                pose = cast(Pose, first_pose.target)
            actors.append(
                Position(
                    name=a.name,
                    character_id=a.card_id,
                    point=a.start,
                    pose=pose,
                )
            )
    return Boundary(
        actors=tuple(actors),
        props=previous.props if previous else (),
        camera=frame.rig.start,
        aim=frame.rig.aim_start,
    )


def _safe(text: str) -> str:
    return escape(
        "".join(
            c
            for c in text
            if 32 <= ord(c) <= 0xD7FF or 0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF
        )
    )


def render_layout(opening: Boundary, group_id: int, references: tuple[Requirement, ...]) -> str:
    """A standalone, local starting diagram; do not borrow a 3D ending or a future event."""
    labels = {
        ref.character_id or ref.label: f"图{ref.number}"
        for ref in references
        if ref.kind == "person"
    }
    height = max(880, 225 + len(opening.actors) * 58 + len(opening.props) * 35)
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1500" height="{height}" viewBox="0 0 1500 {height}" role="img">',
        f"<title>G{group_id:02d} 组首站位建议</title>",
        '<rect width="100%" height="100%" fill="#f8f7f1"/>',
        '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#233941">',
        f'<text x="50" y="59" font-weight="700" font-size="30">G{group_id:02d}　开场位置　/　动作发生前</text>',
        '<rect x="50" y="103" width="1000" height="700" fill="white" stroke="#8da3a4"/>',
        '<text x="1100" y="132" font-size="22" font-weight="700">人物与持物</text>',
    ]
    for i in range(100, 1000, 100):
        lines.append(f'<path d="M{50 + i} 103v700" stroke="#e0ebe8"/>')
    for i in range(100, 700, 100):
        lines.append(f'<path d="M50 {103 + i}h1000" stroke="#e0ebe8"/>')
    eye = opening.camera
    aim = opening.aim
    lines.extend(
        [
            f'<path d="M{eye.x + 50} {803 - eye.y}L{aim.x + 50} {803 - aim.y}" stroke="#2962ae" stroke-width="3" stroke-dasharray="8 6"/>',
            f'<rect x="{eye.x + 36}" y="{793 - eye.y}" width="28" height="20" fill="#2962ae"/>',
        ]
    )
    y = 171
    for i, a in enumerate(opening.actors, 1):
        x, sy = 50 + a.point.x, 803 - a.point.y
        color = ("#087566", "#9f4e26", "#5d48a0", "#375b80")[(i - 1) % 4]
        marker = chr(ord("A") + i - 1)
        key = labels.get(a.character_id or a.name, "仅接戏")
        lines.extend(
            [
                f'<circle cx="{x}" cy="{sy}" r="23" fill="{color}" stroke="white" stroke-width="2"/>',
                f'<text x="{x}" y="{sy + 6}" text-anchor="middle" fill="white" font-size="18">{marker}</text>',
                f'<text x="1100" y="{y}" font-size="19" fill="{color}">{marker}　{_safe(a.name[:10])}　/　{key}</text>',
                f'<text x="1100" y="{y + 24}" font-size="16">{a.pose}　({a.point.x}, {a.point.y})</text>',
            ]
        )
        if a.facing is not None:
            lines.append(
                f'<path d="M{x + 25} {sy - 7}l12 7 -12 7z" fill="{color}" transform="rotate({-a.facing} {x} {sy})"/>'
            )
        y += 58
    for p in opening.props:
        owner = p.holder or p.anchor or "位置待核"
        lines.append(
            f'<text x="1100" y="{y}" font-size="17" fill="#905808">◆ {_safe(p.name[:9])} / {_safe(owner[:9])}</text>'
        )
        if p.point:
            x, sy = 50 + p.point.x, 803 - p.point.y
            if p.holder:
                x += 19
                sy += 19
            lines.append(
                f'<path d="M{x} {sy - 10}l10 10 -10 10 -10 -10z" stroke="#835521" fill="#df9b21"/>'
            )
        y += 35
    lines.extend(
        [
            '<text x="50" y="852" font-size="17">坐标为建议值　·　蓝色为摄影方向　·　菱形为物件　·　在场不等于出镜</text>',
            "</g></svg>",
        ]
    )
    return "\n".join(lines) + "\n"
