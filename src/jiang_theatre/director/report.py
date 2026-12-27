"""Revision views for people and offline handoff. Never copy a stale 3E camera."""

from __future__ import annotations

from typing import Any

from jiang_theatre.blocking.geometry import Point
from jiang_theatre.camera.contracts import CameraShot
from jiang_theatre.director.contracts import Impact
from jiang_theatre.director.history import DirectorBook, Proposal
from jiang_theatre.director.impact import compare
from jiang_theatre.director.timeline import Timeline, director_svg
from jiang_theatre.production.contracts import Requirement
from jiang_theatre.production.report import _LEVEL, _PROBLEMS, _STATE, _handoff, _state
from jiang_theatre.timing.report import _clock, _plain, seconds

LABELS = {
    "camera": "摄影",
    "stage": "调度",
    "references": "参考",
    "boundary": "接戏边界",
    "issues": "诊断",
    "timing": "片长",
}


def _ids(prefix: str, keys: tuple[int, ...]) -> str:
    return "、".join(f"{prefix}{k}" for k in keys) or "无"


def _design(c: CameraShot) -> str:
    return f"{_plain(c.focus.label)} · {c.purpose} · {c.size} / {c.angle} / {c.movement} · {c.duration_ms} ms"


def _detail(before: Timeline, after: Timeline, impact: Impact) -> list[str]:
    lines = [
        f"**总时长** {seconds(impact.before_ms)} → {seconds(impact.after_ms)} 秒 · {impact.after_ms - impact.before_ms:+d} ms",
        "",
        f"- 内容变化：{_ids('C', impact.changed_shots)}",
        f"- 只平移绝对时码：{_ids('C', impact.shifted_shots)}",
        f"- 需更新交接：{_ids('G', impact.rebuild_groups)}",
        f"- 只改时间表：{_ids('G', impact.shifted_groups)}",
        f"- 同场下一组，建议检查接戏：{_ids('G', impact.review_groups)}",
        f"- 新增锁：{_ids('C', impact.locked)}；解除锁：{_ids('C', impact.unlocked)}；当前锁：{_ids('C', after.locks)}",
        f"- 仍有计划阻断：{_ids('G', after.blocked_groups)}；未列入清单的媒体：{len(after.missing)} 项。",
        "",
    ]
    if impact.conflicts:
        lines.extend(["## 不可采用", "", *(f"- {_plain(s)}" for s in impact.conflicts), ""])
    if impact.changes:
        lines.extend(["| 镜号 | 变化 | 修改前 | 修改后 |", "|---|---|---|---|"])
        for change in impact.changes:
            idx = change.shot_id - 1
            lines.append(
                f"| C{idx + 1} | {'、'.join(LABELS[x] for x in change.facets)} | {_design(before.shots[idx])} | {_design(after.shots[idx])} |"
            )
    for gid in impact.rebuild_groups:
        a, b = before.group(gid), after.group(gid)
        lines.extend(
            [
                "",
                f"### G{gid:02d} · 交接变化",
                "",
                f"{_clock(a.start_ms)}–{_clock(a.end_ms)} → {_clock(b.start_ms)}–{_clock(b.end_ms)}",
                "",
            ]
        )
        for label, old, new in [("开场", a.opening, b.opening), ("收尾", a.closing, b.closing)]:
            if old != new:
                lines.extend([f"- {label}原：{_state(old)}", f"- {label}新：{_state(new)}"])
        for title, oldrefs, newrefs in [("图", a.images, b.images), ("音", a.audios, b.audios)]:
            oldlist = _refs(before, oldrefs, title)
            newlist = _refs(after, newrefs, title)
            if oldlist != newlist:
                lines.extend([f"- 原{title}位：{oldlist}", f"- 新{title}位：{newlist}"])
        for f, g in zip(a.pieces, b.pieces, strict=True):
            i = f.frame_id - 1
            first = before.frames[i]
            second = after.frames[i]
            if f.end_ms - f.start_ms != g.end_ms - g.start_ms:
                lines.append(
                    f"- C{f.shot_id} / F{i + 1} 时长：{f.end_ms - f.start_ms} → {g.end_ms - g.start_ms} ms。"
                )
            if first.rig != second.rig:
                lines.append(
                    f"- C{f.shot_id} / F{i + 1} 机位：{_point(first.rig.start)}→{_point(first.rig.end)} 改为 {_point(second.rig.start)}→{_point(second.rig.end)}；目标落点 {_point(first.rig.aim_end)} → {_point(second.rig.aim_end)}。"
                )
            if (f.images, f.audio_number, f.channel) != (g.images, g.audio_number, g.channel):
                lines.append(
                    f"- F{i + 1}：{_ids('图', f.images)} / {f.channel} {f.audio_number or '—'} → {_ids('图', g.images)} / {g.channel} {g.audio_number or '—'}。"
                )
        for problem in b.problems:
            if problem.level != "media":
                lines.append(
                    f"- {_LEVEL[problem.level]}：{_plain(problem.subject or _PROBLEMS[problem.code])}"
                )
    return lines


def _point(p: Point) -> str:
    return f"({p.x},{p.y})"


def _refs(cut: Timeline, refs: tuple[Requirement, ...], prefix: str) -> str:
    result = []
    for r in refs:
        status = _STATE[r.status]
        if r.media_index:
            e = cut.entries[r.media_index - 1]
            status = f"{_plain(e.path)} · {e.sha256[:10]}"
        if r.layout_digest:
            status += " · " + r.layout_digest[:10]
        card = f" · `{r.card_id}` r{r.revision}" if r.card_id else ""
        result.append(f"{prefix}{r.number} {_plain(r.label)}{card}（{status}）")
    return "；".join(result) or "无"


def preview_markdown(proposal: Proposal) -> str:
    record = proposal.record
    sheet = record.sheet
    lines = [
        f"# 导演修订预览 · V{sheet.expected_revision} → V{sheet.expected_revision + 1}",
        "",
        _plain(sheet.reason),
        "",
        "这是本地预览，未保存修订，也未发起生成。",
        "",
        *_detail(proposal.before, proposal.after, proposal.impact),
        "",
        f"预览摘要：`{record.head}`",
    ]
    return "\n".join(lines).rstrip() + "\n"


def diff_markdown(book: DirectorBook, old: int, new: int) -> str:
    a, b = book.at(old), book.at(new)
    return (
        "\n".join(
            [
                f"# 导演版差异 · V{old} → V{new}",
                "",
                "仅比较两个版本的有效内容，不将中间已撤回的变更计入末版。",
                "",
                *_detail(a, b, compare(book.base, a, b)),
            ]
        ).rstrip()
        + "\n"
    )


def director_markdown(book: DirectorBook) -> str:
    t = book.current
    out = [
        f"# 导演本 · V{book.revision}",
        "",
        f"**{len(t.groups)} 组 · {len(t.shots)} 镜 · {len(t.frames)} 片 · {seconds(t.total_ms)} 秒**",
        "",
        f"锁定：{_ids('C', t.locks)}　|　阻断：{_ids('G', t.blocked_groups)}　|　待补媒体：{len(t.missing)} 项",
        "",
        "版本 1 为原生产计划。以下内容从修订记录重放，不读取媒体文件，不提交生成。",
        "",
        "## 修订记录",
        "",
        "| 版本 | 理由 | 变化镜头 | 更新组 | 仅平移组 |",
        "|---|---|---|---|---|",
        "| V1 | 原计划 | — | — | — |",
    ]
    for i, record in enumerate(book.history, 2):
        effect = record.impact
        s = record.sheet
        desc = (f"恢复 V{s.restore} · " if s.restore else "") + _plain(s.reason)
        if s.lock:
            desc += " · 锁定 " + _ids("C", s.lock)
        if s.unlock:
            desc += " · 解锁 " + _ids("C", s.unlock)
        out.append(
            f"| V{i} | {desc} | {_ids('C', effect.changed_shots)} | {_ids('G', effect.rebuild_groups)} | {_ids('G', effect.shifted_groups)} |"
        )
    for g in t.groups:
        out.extend(
            [
                "",
                f"## G{g.group_id:02d} · 第 {g.episode} 集 / 场 {g.scene} · {seconds(g.duration_ms)} 秒",
                "",
                f"{_clock(g.start_ms)} → {_clock(g.end_ms)}",
                "",
                f"- 开场：{_state(g.opening)}",
                f"- 收尾：{_state(g.closing)}",
                "- 图片：" + _refs(t, g.images, "图"),
                "- 声音：" + _refs(t, g.audios, "音"),
                "",
                "| 组内秒 | 摄影镜 / 原文 | 主体与摄影 | 图位 | 声源 | 台词与动作 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for p in g.pieces:
            design = _design(t.shots[p.shot_id - 1])
            note = " · 锁定" if p.shot_id in t.locks else ""
            sound = (
                (_plain(p.speaker) + " · " if p.speaker else "")
                + p.channel
                + (f" · 音{p.audio_number}" if p.audio_number else "")
            )
            original = (
                "（" + _plain(p.emotion) + "）" if p.emotion and p.voice != "vo" else ""
            ) + _plain(p.text)
            out.append(
                f"| {seconds(p.local_start_ms)}–{seconds(p.local_end_ms)} | C{p.shot_id} · 行 {p.source_line}.{p.part}{note} | {design} | {_ids('图', p.images)} | {sound} | {original} |"
            )
        out.extend(
            [
                "",
                *(
                    f"- {_LEVEL[q.level]}：{_PROBLEMS[q.code]}"
                    + (" · " + _plain(q.subject) if q.subject else "")
                    for q in g.problems
                    if q.level != "media"
                ),
            ]
        )
    return "\n".join(out).rstrip() + "\n"


def director_payload(book: DirectorBook, group_id: int) -> dict[str, Any]:
    t = book.current
    g = t.group(group_id)
    body = _handoff(
        book.base,
        g,
        t.shots,
        t.frames,
        t.entries,
        director_svg(g) if g.images[-1].kind == "layout" else None,
    )
    # Scope provenance to this handoff. Do not advertise a 3F edit as an unchanged 3E.
    body.update(
        kind="jiang-theatre-director-group",
        revision=book.revision,
        head=book.head,
        base_digest=book.base_digest,
        base_blocking_digest=body.pop("blocking_digest"),
        base_context_digest=body.pop("context_digest"),
        locked=[k for k in g.shot_ids if k in t.locks],
    )
    return body
