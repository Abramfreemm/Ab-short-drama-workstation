"""Read-only camera handoff and explicit, non-overwriting spatial exports."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.blocking import (
    BlockingOptions,
    BlockingPlan,
    blocking_markdown,
    blocking_svg,
    build_blocking_plan,
)
from jiang_theatre.camera import CameraPlan
from jiang_theatre.importers import ENCODINGS, read_document
from jiang_theatre.security import read_json_object, write_contract_atomic, write_text_atomic
from jiang_theatre.timing import TimingPlan
from jiang_theatre.timing_cli import ScriptReader


def _summary(plan: BlockingPlan) -> str:
    return f"{len(plan.camera.shots)} 镜 / {len(plan.frames)} 片 | {plan.error_count} 项冲突、{plan.warning_count} 项提示"


def _make(args: argparse.Namespace, reader: ScriptReader) -> int:
    if args.id is not None and args.library is None:
        raise ValueError("--id 仅用于项目库")
    opts = (
        BlockingOptions.model_validate(read_json_object(args.layout))
        if args.layout
        else BlockingOptions()
    )
    pack = AssetPack.model_validate(read_json_object(args.pack)) if args.pack else None
    if args.camera or args.timing:
        parent = (
            CameraPlan.model_validate(read_json_object(args.camera))
            if args.camera
            else TimingPlan.model_validate(read_json_object(args.timing))
        )
        doc = read_document(args.source, encoding=args.encoding) if args.source else None
        plan = build_blocking_plan(
            parent,
            options=opts,
            original=doc.text if doc else None,
            source_map=doc.mapping if doc else None,
            pack=pack,
            strict=args.strict,
        )
    else:
        if args.source:
            raise ValueError("--source 只用于与已有摄影或排时计划核对")
        text, mapping, engine = reader(args)
        plan = build_blocking_plan(
            text,
            options=opts,
            source_map=mapping,
            engine_options=engine,
            pack=pack,
            strict=args.strict,
        )
    path = write_contract_atomic(args.output, plan)
    print(f"已生成空间计划：{path} | {_summary(plan)}")
    return 0


def _consume(args: argparse.Namespace) -> int:
    plan = BlockingPlan.model_validate(read_json_object(args.input))
    if args.action == "check":
        checked = ["内嵌空间计划复算一致"]
        if args.source:
            doc = read_document(args.source, encoding=args.encoding)
            plan.verify_source(doc.text, source_map=doc.mapping)
            checked.append("原稿与来源一致")
        if args.camera:
            plan.verify_camera(CameraPlan.model_validate(read_json_object(args.camera)))
            checked.append("摄影计划一致")
        if args.pack:
            pack = AssetPack.model_validate(read_json_object(args.pack))
            if plan.pack != pack:
                raise ValueError("并非本计划采用的资产包")
            checked.append("资产包版本一致")
        if args.layout and plan.options != BlockingOptions.model_validate(
            read_json_object(args.layout)
        ):
            raise ValueError("布局参数与计划不一致")
        if args.strict:
            plan.require_clear()
        print(" | ".join([*checked, _summary(plan)]))
    elif args.action == "trace":
        frames = plan.trace_shot(args.shot)
        trace = plan.camera.trace_shot(args.shot)
        print(
            json.dumps(
                {
                    "shot_id": args.shot,
                    "steps": [
                        {
                            "frame": frame.model_dump(exclude_none=True),
                            "source": src.model_dump(exclude_none=True),
                        }
                        for frame, src in zip(frames, trace, strict=True)
                    ],
                },
                ensure_ascii=False,
            )
        )
    elif args.action == "map":
        if args.output.suffix.lower() != ".svg":
            raise ValueError("平面图请指定 .svg 输出")
        path = write_text_atomic(args.output, blocking_svg(plan, args.shot, step=args.step))
        print(f"已导出平面图：{path}")
    else:
        print(f"已导出接戏报告：{write_text_atomic(args.output, blocking_markdown(plan))}")
    return 0


def add_blocking_commands(parser: argparse.ArgumentParser, reader: ScriptReader) -> None:
    actions = parser.add_subparsers(dest="action", required=True)
    make = actions.add_parser("plan", help="从原稿、项目、摄影方案或排时规划平面调度")
    source = make.add_mutually_exclusive_group(required=True)
    source.add_argument("input", nargs="?", help="剧本或规范文档")
    source.add_argument("--camera", type=Path, help="已有 CameraPlan")
    source.add_argument("--timing", type=Path, help="已有 TimingPlan，先用默认摄影规则")
    source.add_argument("--library", type=Path, help="只读本地工程库")
    make.add_argument("--id", help="库内项目 ID，省略为当前项目")
    make.set_defaults(handler=lambda args: _make(args, reader))
    check = actions.add_parser("check", help="复算调度并核对外部原件")
    check.add_argument("--camera", type=Path)
    for sub in (make, check):
        sub.add_argument("--layout", type=Path, help="BlockingOptions JSON，坐标、轴侧及间距")
        sub.add_argument("--source", type=Path, help="上游剧本原件，核对并补充原出场表")
        sub.add_argument("--pack", type=Path, help="仅可使用 3A 已核对的原版资产包")
        sub.add_argument("--encoding", choices=ENCODINGS, default="auto")
        sub.add_argument(
            "--strict", action="store_true", help="要求时长可行且没有空间错误；提示不阻塞"
        )
    report = actions.add_parser("report", help="导出分场、分段的调度表与问题清单")
    trace = actions.add_parser("trace", help="反查一个 C 镜所有片段的原文、动线与轴线")
    diagram = actions.add_parser("map", help="导出指定摄影镜的静态 SVG 平面图")
    for sub in (report, check, trace, diagram):
        sub.add_argument("input", type=Path, help="BlockingPlan JSON")
        sub.set_defaults(handler=_consume)
    for sub in (trace, diagram):
        sub.add_argument("--shot", required=True, type=int, help="摄影镜 C 号")
    diagram.add_argument("--step", type=int, help="镜内片序，从 1 开始，默认末片")
    for sub in (make, report, diagram):
        sub.add_argument("-o", "--output", type=Path, required=True)
