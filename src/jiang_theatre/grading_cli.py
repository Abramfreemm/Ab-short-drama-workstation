"""File boundary for the offline 4B curve and grading tools."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.director import DirectorBook
from jiang_theatre.grading import (
    GradeEdit,
    GradeOptions,
    GradePlan,
    build_grade_plan,
    grade_diff_markdown,
    grade_group_payload,
    grade_markdown,
    grade_svg,
    grade_trace,
)
from jiang_theatre.illumination import LightingPlan, build_lighting_plan
from jiang_theatre.importers import ENCODINGS, read_document
from jiang_theatre.production import ProductionPlan
from jiang_theatre.security import (
    inspect_json_payload,
    read_json_object,
    write_contract_atomic,
    write_text_atomic,
)
from jiang_theatre.timing.report import seconds
from jiang_theatre.timing_cli import ScriptReader


def lighting_input(data: dict[str, Any]) -> LightingPlan:
    if data.get("kind") == "jiang-theatre-lighting-plan":
        return LightingPlan.model_validate(data)
    if data.get("kind") == "jiang-theatre-director-book":
        return build_lighting_plan(DirectorBook.model_validate(data))
    return build_lighting_plan(ProductionPlan.model_validate(data))


def _plan(path: Path) -> GradePlan:
    return GradePlan.model_validate(read_json_object(path))


def json_text(doc: dict[str, Any]) -> str:
    inspect_json_payload(doc)
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n"


def _summary(p: GradePlan) -> str:
    return f"导演版 V{p.lighting.book.revision} · {len(p.frames)} 片 / {seconds(p.total_ms)} 秒 · 峰值 {sum(f.peak for f in p.frames)} 处 · 强调 {sum(bool(f.accent) for f in p.frames)} 处 · 未采用请求 {len(p.track.issues)} 项 · 照明冲突 {len(p.lighting.errors)} 项 · 上游阻断 {len(p.lighting.book.current.blocked_groups)} 组"


def _make(args: argparse.Namespace, reader: ScriptReader) -> int:
    if args.parent:
        if args.pack or args.id is not None:
            raise ValueError("已有方案不能同时更换资产包或项目")
        lighting = lighting_input(read_json_object(args.parent))
    else:
        text, mapping, engine = reader(args)
        pack = AssetPack.model_validate(read_json_object(args.pack)) if args.pack else None
        lighting = build_lighting_plan(text, source_map=mapping, engine_options=engine, pack=pack)
    values = {k: v for k, v in vars(args).items() if k in _PARAMS and v is not None}
    if args.options and values:
        raise ValueError("已有调节表不能与临时参数混用，请重新保存调节表")
    opts = GradeOptions.model_validate(read_json_object(args.options) if args.options else values)
    result = build_grade_plan(lighting, options=opts, strict=args.strict)
    print("已另存动态影调：", write_contract_atomic(args.output, result), _summary(result))
    return 0


def _tune(args: argparse.Namespace) -> int:
    plan = _plan(args.input)
    frame = plan.frame(args.frame)
    edits = {e.frame_id: e for e in plan.options.edits}
    if args.clear:
        if any(
            v is not None
            for v in (args.tension, args.pressure, args.intimacy, args.accent, args.reason)
        ):
            raise ValueError("清除与设置不能同时使用")
        if edits.pop(frame.frame_id, None) is None:
            raise ValueError("该原片没有人工调节记录")
    else:
        if not args.reason:
            raise ValueError("人工调节需要填写 --reason")
        edit = GradeEdit(
            frame_id=frame.frame_id,
            reason=args.reason,
            tension=args.tension,
            pressure=args.pressure,
            intimacy=args.intimacy,
            accent=args.accent or "auto",
        )
        if edits.get(frame.frame_id) == edit:
            raise ValueError("调节记录没有变化")
        edits[frame.frame_id] = edit
    options = GradeOptions.model_validate(
        {
            **plan.options.model_dump(),
            "expected_context": plan.lighting.context_digest,
            "edits": tuple(edits[k] for k in sorted(edits)),
        }
    )
    print("已另存调节表，尚未采用：", write_contract_atomic(args.output, options))
    return 0


def _read(args: argparse.Namespace) -> int:
    p = _plan(args.input)
    action = args.action
    if action == "check":
        if args.parent:
            p.verify_lighting(lighting_input(read_json_object(args.parent)))
        if args.source:
            doc = read_document(args.source, encoding=args.encoding)
            p.lighting.book.base.verify_source(doc.text, source_map=doc.mapping)
        if args.options and p.options != GradeOptions.model_validate(
            read_json_object(args.options)
        ):
            raise ValueError("外部调节表与影调方案不同")
        if args.strict:
            p.require_clear()
        print("重放一致：", _summary(p), p.context_digest)
    elif action == "trace":
        print(json_text(grade_trace(p, args.shot)), end="")
    else:
        if action == "report":
            output = grade_markdown(p)
        elif action == "diff":
            output = grade_diff_markdown(p, _plan(args.other))
        elif action == "chart":
            if args.output.suffix.lower() != ".svg":
                raise ValueError("曲线图需要 .svg 后缀")
            output = grade_svg(p, args.scene)
        else:
            if args.strict:
                p.require_clear()
            output = json_text(grade_group_payload(p, args.group))
        print("已导出：", write_text_atomic(args.output, output))
    return 0


_PARAMS = {
    "strength": "动态强度 0–100，0 保留全部 4A 基准",
    "attack_ms": "起势时间常数 100–6000 毫秒",
    "release_ms": "回落时间常数 100–12000 毫秒，不小于起势时间",
    "peak_threshold": "三轴局部峰值门槛 40–100",
    "max_accents": "每场强调上限 0–8",
    "gap_ms": "强调之间最短净间隔 0–60000 毫秒",
}


def add_grade_commands(parser: argparse.ArgumentParser, reader: ScriptReader) -> None:
    commands = parser.add_subparsers(dest="action", required=True)
    make = commands.add_parser("plan", help="生成逐片情绪曲线与动态影调预演")
    src = make.add_mutually_exclusive_group(required=True)
    src.add_argument("input", nargs="?", help="原始剧本或规范文档")
    src.add_argument("--parent", type=Path, help="优先用 4A 计划，也可读 3F 导演本、3E 生产计划")
    src.add_argument("--library", type=Path, help="只读项目库")
    make.add_argument("--id", help="项目 ID")
    make.add_argument("--pack", type=Path, help="新剧本对应的已审定资产包")
    for key, description in _PARAMS.items():
        make.add_argument("--" + key.replace("_", "-"), type=int, help=description)
    make.set_defaults(handler=lambda args: _make(args, reader))
    tune = commands.add_parser("tune", help="从已有影调计划另存一份调节表，替换所选 F 的整项设置")
    tune.add_argument("--frame", type=int, required=True, help="全局原文片 F 号，不是视频帧数")
    tune.add_argument("--reason", help="人工调整理由")
    for key, description in [("tension", "张力"), ("pressure", "压迫"), ("intimacy", "亲密")]:
        tune.add_argument("--" + key, type=int, help=description + "目标 0–100")
    tune.add_argument(
        "--accent", choices=["auto", "request", "off"], help="自动、请求强调或禁用本片强调"
    )
    tune.add_argument("--clear", action="store_true", help="清除此片人工建议，其他片不变")
    tune.set_defaults(handler=_tune)
    check = commands.add_parser("check", help="核对原件，重放影调及照明轨道")
    check.add_argument("--source", type=Path)
    check.add_argument("--parent", type=Path)
    report = commands.add_parser("report", help="导出逐场峰值、依据和逐片参数表")
    chart = commands.add_parser("chart", help="按真实毫秒比例绘制单场三轴曲线 SVG")
    chart.add_argument("--scene", type=int, required=True)
    trace = commands.add_parser("trace", help="输出指定 C 镜的现场依据、原词和影调")
    trace.add_argument("--shot", type=int, required=True)
    diff = commands.add_parser("diff", help="同 3E 基线的导演版、布光或人工调节结果对照")
    export = commands.add_parser("export", help="只导出指定组的有效导演、照明和影调数据")
    export.add_argument("--group", type=int, required=True)
    for sub in (report, chart, trace, diff, check, export):
        sub.set_defaults(handler=_read)
    for sub in (tune, report, chart, trace, diff, check, export):
        sub.add_argument("input", type=Path, help="已有 4B 影调计划")
    diff.add_argument("other", type=Path)
    for sub in (make, check):
        sub.add_argument("--encoding", choices=ENCODINGS, default="auto")
        sub.add_argument("--options", type=Path, help="调节表 JSON")
    for sub in (make, check, export):
        sub.add_argument(
            "--strict",
            action="store_true",
            help="同时检查所有人工强调请求、照明与上游阻断，不检查磁盘媒体",
        )
    for sub in (make, tune, report, chart, diff, export):
        sub.add_argument("-o", "--output", required=True, type=Path)
