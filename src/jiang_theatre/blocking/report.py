"""Text-only director's breakdown. No filesystem or model calls."""

from __future__ import annotations

from itertools import groupby

from jiang_theatre.blocking.contracts import IssueCode, Performer, PropMark, StageIssue
from jiang_theatre.blocking.geometry import Point
from jiang_theatre.blocking.plan import BlockingPlan
from jiang_theatre.timing.report import _clock, _plain, seconds

ISSUES: dict[IssueCode, str] = {
    "unknown_actor": "动作主语不明，未强配人物",
    "missing_entry": "离场后再现，缺少入场依据",
    "duplicate_entry": "在场人物再次入场",
    "missing_partner": "缺少已确认在场的对手",
    "missing_target": "视线目标未定位",
    "unresolved_move": "移动终点不明，保留原位置",
    "position_conflict": "指定起点与原文静态位置不符，保留指定点",
    "prop_alias": "出现持有物的简称，按同场唯一匹配暂接，需核对实物",
    "handoff_reach": "交接双方距离较远，需核对交接落点",
    "ambiguous_prop": "道具指代或版本有歧义",
    "holder_mismatch": "交接或操作与持有人不符",
    "overlap": "人物站位距离不足",
    "path_collision": "人物动线中途过近",
    "axis_cross": "越过对话轴",
    "axis_touch": "机位触轴，需复核",
    "axis_degenerate": "轴端重合，轴线失效",
    "screen_flip": "对话双方屏幕左右翻转",
    "camera_on_actor": "机位与人物动线过近",
    "camera_no_aim": "机位与取景点重合",
    "motion_mismatch": "机位路径与运镜要求不符",
    "pose_transition": "人物已有非站立姿态，移动前缺少起身依据",
    "shoulder_conflict": "过肩机位未处于前景人物身后",
    "pov_unresolved": "主观机位缺少可确认观察者",
    "arc_approximation": "弧线仅作弦线预检",
    "missing_prop": "道具坐标未确认，暂按在场人物中心或环境中心取景",
    "gaze_conflict": "视线目标与人物或构图冲突",
    "unresolved_prop": "道具放置或交接不明",
    "remote_focus": "摄影主体没有在场位置",
}
EVENTS = {
    "enter": "入场",
    "exit": "离场",
    "pose": "姿态",
    "gaze": "视线",
    "turn": "转身",
    "move": "移动",
    "take": "拿取",
    "give": "交接",
    "place": "放置",
    "damage": "损坏",
    "show": "物件",
}
_ROLES = {"primary": "主体", "partner": "对手", "off": "在场"}
_STATUS = {
    "clear": "同侧",
    "touch": "触轴",
    "cross": "穿越",
    "degenerate": "轴退化",
    "none": "无双人轴",
}


def location(point: Point | None) -> str:
    return f"({point.x}, {point.y})" if point else "未定位"


def describe_issue(issue: StageIssue) -> str:
    return ISSUES[issue.code] + ("：" + "、".join(issue.subjects) if issue.subjects else "")


def _actor(a: Performer) -> str:
    motion = " → ".join([location(a.start), *(location(node.point) for node in a.via)])
    pose = a.pose if a.pose == a.pose_in else f"{a.pose_in} → {a.pose}"
    facing = "未定" if a.facing is None else f"{a.facing}°"
    gaze = f"；看向 {_plain(a.gaze)}" if a.gaze else ""
    if a.gaze_basis == "dialogue":
        gaze += "（对话建议）"
    if a.gaze_angle is not None:
        gaze += f" {a.gaze_angle}°"
    suffix = "；片末离场" if a.leaving else ""
    origin = {"layout": "指定点", "proposal": "建议点", "inherited": "承接"}[a.placement]
    return f"{_plain(a.name)}（{_ROLES[a.framing]}）{origin} {motion}，{pose}，朝向 {facing}{gaze}{suffix}"


def _prop(p: PropMark) -> str:
    condition = " · 损坏" if p.condition == "damaged" else ""
    where = "由" + _plain(p.holder) + "持有" if p.holder else _plain(p.anchor or "位置待核")
    card = f" `{p.card_id}`" if p.card_id else ""
    return f"{_plain(p.name)}：{where} {location(p.point)}{condition}{card}"


def blocking_markdown(plan: BlockingPlan) -> str:
    camera = plan.camera
    out = [
        "# 空间调度与接戏核对",
        "",
        f"**{plan.error_count} 项冲突 · {plan.warning_count} 项提示**　|　{len(camera.timing.episodes)} 集 · {len(camera.timing.segments)} 段 · {len(camera.shots)} 个摄影镜 · {len(plan.frames)} 个原文片 · {seconds(plan.total_ms)} 秒",
        "",
        "舞台坐标为 1000 × 700 的平面建议，不代表实测距离。向右为 +x，向布景深处为 +y。朝向从 +x 逆时针计算。列入在场不等于必须入镜。",
        "",
        "C 为摄影镜，T 为原排时镜。每行对应一片，合镜保留片内动作。屏幕顺序是全体在场人物的投影，不是可见性或遮挡结论。",
    ]
    if camera.warnings:
        out.extend(["", "## 上游提示", "", *(f"- {_plain(w)}" for w in camera.warnings)])
    if plan.error_count or plan.warning_count:
        out.extend(["", "## 待核对", "", "| 镜号 | 规范行 | 等级 | 诊断 |", "|---|---:|---|---|"])
        for f in plan.frames:
            for issue in f.issues:
                severity = "冲突" if issue.severity == "error" else "提示"
                out.append(
                    f"| C{f.shot_id} / T{f.timing_id} | {f.source_line} | {severity} | {_plain(describe_issue(issue))} |"
                )
    for scene, group in groupby(plan.frames, key=lambda f: f.scene):
        info = camera.timing.beats.scenes[scene - 1]
        out.extend(["", f"## 第 {info.episode} 集 · 场 {scene} · {_plain(info.header)}", ""])
        for segment, rows in groupby(group, key=lambda f: f.segment_id):
            out.extend(
                [
                    f"### 生成段 {segment}",
                    "",
                    "| 摄影镜 / 排时镜 · 时码 | 人物调度与视线 | 机位 → 取景点 | 对话轴 · 屏幕从左到右 | 道具末态 |",
                    "|---|---|---|---|---|",
                ]
            )
            frames = list(rows)
            for f in frames:
                sh = camera.shots[f.shot_id - 1]
                rig = f.rig
                people = "<br>".join(_actor(a) for a in f.actors) or "无已定位人物"
                equipment = location(rig.start) + (
                    f" 至 {location(rig.end)}" if rig.end != rig.start else ""
                )
                axis = " / ".join(_plain(x) for x in rig.axis) if rig.axis else "—"
                status = (
                    f"{axis}　片内{_STATUS[rig.path]} {rig.side_start:+d} → {rig.side_end:+d}"
                    if rig.axis
                    else "无双人轴"
                )
                if any(issue.code == "axis_cross" for issue in f.issues) and rig.path != "cross":
                    status += "；接前镜越轴"
                order = " → ".join(_plain(x) for x in rig.order_end) or "—"
                props = "<br>".join(_prop(p) for p in f.props) or "—"
                out.append(
                    f"| **C{sh.shot_id} / T{f.timing_id}** · 行 {f.source_line}.{f.part}<br>{_clock(f.start_ms)}–{_clock(f.end_ms)} | {people} | {sh.angle} · {sh.movement} · {'指定' if rig.source == 'layout' else '建议'}<br>{equipment} → {location(rig.aim_end)} | {status}<br>{order} | {props} |"
                )
            out.append("")
            for f in frames:
                for event in f.events:
                    field = "括注" if event.field == "emotion" else "动作"
                    label = EVENTS[event.kind]
                    if event.kind == "move" and event.actor and not any(a.via for a in f.actors):
                        label = "位置依据"
                    out.append(
                        f"- C{f.shot_id} · 第 {event.source_line} 行{field} `[{event.span[0]},{event.span[1]})`：{label}「{_plain(event.excerpt)}」。"
                    )
            out.append("")
    return "\n".join(out).rstrip() + "\n"
