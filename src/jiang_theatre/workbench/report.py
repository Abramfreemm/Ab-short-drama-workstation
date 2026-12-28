"""Human review of the exact same scoped proposal returned to the calling program."""

from __future__ import annotations

import json

from jiang_theatre.director.report import LABELS, _ids
from jiang_theatre.timing.report import _plain, seconds
from jiang_theatre.workbench.contracts import ChangePreview, ShotDesign, Slot


def _text(value: str) -> str:
    # A reason or label is one piece of data, never a terminal sequence or another row.
    return _plain("".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in value))


def _slots(rows: tuple[Slot, ...], prefix: str) -> str:
    return (
        "、".join(
            f"{prefix}{r.number} {_text(r.label)}（{_ids('F', r.frames)}）"
            + (f" `{r.card_id}` v{r.revision}" if r.card_id else "")
            + (f" ({r.checksum[:10]})" if r.checksum else "")
            for r in rows
        )
        or "无"
    )


def _design(s: ShotDesign) -> str:
    focus = _text(s.focus.label) + (
        f"（对手：{_text(s.focus.partner)}）" if s.focus.partner else ""
    )
    return (
        f"{focus} · {s.purpose} · {s.size}/{s.angle}/{s.movement} · {s.end_ms - s.start_ms} ms"
        + (" · 已锁" if s.locked else "")
    )


def review_markdown(review: ChangePreview) -> str:
    """Display data only. The record is checked again by Workbench before approval."""
    record = review.record
    sheet = record.sheet
    impact = record.impact
    if sheet.shots:
        action = f"调整 C{sheet.shots[0].shot_id}"
    elif sheet.lock:
        action = f"锁定 C{sheet.lock[0]}"
    elif sheet.unlock:
        action = f"解锁 C{sheet.unlock[0]}"
    else:
        action = f"恢复 V{sheet.restore} 的内容，保留当前锁"
    out = [
        f"# 项目 `{review.project}` · V{sheet.expected_revision} → V{sheet.expected_revision + 1} · {action}",
        "",
        f"理由：{_text(sheet.reason)}",
        "",
        f"总时长 {seconds(impact.before_ms)} → {seconds(impact.after_ms)} 秒（{impact.after_ms - impact.before_ms:+d} ms）",
        "",
        f"- 更新交接：{_ids('G', impact.rebuild_groups)}；复核接戏：{_ids('G', impact.review_groups)}",
        f"- 仅平移时码：{_ids('C', impact.shifted_shots)}；仅改时间表：{_ids('G', impact.shifted_groups)}",
    ]
    if impact.blocked_groups:
        out.append(f"- 生产阻断：{_ids('G', impact.blocked_groups)}")
    out.extend(f"- 冲突：{_text(c)}" for c in impact.conflicts)
    facets = {c.shot_id: "、".join(LABELS[v] for v in c.facets) for c in impact.changes}
    for change in review.changes:
        a, b = change.before, change.after
        out.extend(
            ["", f"## C{a.shot_id} · G{a.group_id} · " + facets.get(a.shot_id, "镜头锁"), ""]
        )
        old, new = _design(a), _design(b)
        out.append(f"- {old} → {new}" if old != new else f"- {old}（构图不变）")
        for x, y in zip(a.moments, b.moments, strict=True):
            if x.channel != y.channel:
                out.append(
                    f"- F{x.frame_id} · {_text(x.speaker or '未署名')}：{x.channel} → {y.channel}"
                )
            if (x.start_ms, x.end_ms) != (y.start_ms, y.end_ms):
                out.append(
                    f"- F{x.frame_id} 时码 {x.start_ms}–{x.end_ms} → {y.start_ms}–{y.end_ms} ms"
                )
            for label, old_point, new_point in (
                ("机位起点", x.start, y.start),
                ("机位终点", x.end, y.end),
                ("瞄点起点", x.aim_start, y.aim_start),
                ("瞄点终点", x.aim_end, y.aim_end),
            ):
                if old_point != new_point:
                    out.append(
                        f"- F{x.frame_id} {label} ({old_point.x},{old_point.y}) → ({new_point.x},{new_point.y})"
                    )
        for prefix, left, right in (("图", a.images, b.images), ("音", a.audios, b.audios)):
            if left != right:
                out.append(f"- {_slots(left, prefix)} → {_slots(right, prefix)}")
    out.extend(
        [
            "",
            "待本机确认，尚未写入。" if review.applicable else "**不可采用**，请先解决以上问题。",
            "",
            f"父版本：`{sheet.expected_head}`",
            "",
            f"预览：`{review.review_id}`",
        ]
    )
    return "\n".join(out) + "\n"
