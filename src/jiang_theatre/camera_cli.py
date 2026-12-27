"""Offline CLI adapter; camera selection never reads project files itself."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.beats import BeatPlan
from jiang_theatre.camera import (
    CameraOptions,
    CameraPlan,
    build_camera_plan,
    camera_diff_markdown,
    camera_markdown,
    reference_index,
    verify_pack,
)
from jiang_theatre.importers import ENCODINGS, read_document
from jiang_theatre.security import read_json_object, write_contract_atomic, write_text_atomic
from jiang_theatre.timing import TimingPlan, build_timing_plan
from jiang_theatre.timing.report import seconds
from jiang_theatre.timing_cli import ScriptReader


def _plan(args: argparse.Namespace, reader: ScriptReader) -> int:
    if args.id is not None and args.library is None:
        raise ValueError("--id 只能与 --library 一起使用")
    if args.timing:
        timing = TimingPlan.model_validate(read_json_object(args.timing))
    elif args.beats:
        timing = build_timing_plan(BeatPlan.model_validate(read_json_object(args.beats)))
    else:
        text, mapping, engine = reader(args)
        timing = build_timing_plan(text, source_map=mapping, engine_options=engine)
    settings = CameraOptions(variant=args.variant, density=args.density, seed=args.seed)
    plan = build_camera_plan(timing, options=settings, strict=args.strict)
    path = write_contract_atomic(args.output, plan)
    print(
        f"已生成 {path} | {len(timing.shots)} 个排时镜 → {len(plan.shots)} 个摄影镜 | {seconds(plan.total_ms)} 秒 | 方案 {settings.variant}"
    )
    if not timing.feasible:
        print("提示：有集数超出排时预算，当前为诊断方案。")
    return 0


def _consume(args: argparse.Namespace) -> int:
    plan = CameraPlan.model_validate(read_json_object(args.input))
    if args.action == "diff":
        other = CameraPlan.model_validate(read_json_object(args.other))
        path = write_text_atomic(args.output, camera_diff_markdown(plan, other))
        print(f"已导出摄影方案对照：{path}")
        return 0
    pack = AssetPack.model_validate(read_json_object(args.pack)) if args.pack else None
    if args.action == "report":
        path = write_text_atomic(args.output, camera_markdown(plan, pack=pack))
        print(f"已导出摄影决策单：{path}")
    elif args.action == "trace":
        pieces = plan.trace_shot(args.shot)
        shot = plan.shots[args.shot - 1]
        result = {
            "camera": shot.model_dump(exclude_none=True),
            "pieces": [piece.model_dump(exclude_none=True) for piece in pieces],
        }
        if pack:
            refs = reference_index(plan.timing, pack)
            result["candidates"] = [
                {"timing_id": key, "card_ids": refs[key]} for key in shot.timing_ids
            ]
        print(json.dumps(result, ensure_ascii=False))
    else:
        checks = ["内嵌排时和摄影规则复算一致"]
        if args.timing:
            plan.verify_timing(TimingPlan.model_validate(read_json_object(args.timing)))
            checks.append("外部排时版本一致")
        if args.source:
            doc = read_document(args.source, encoding=args.encoding)
            plan.timing.verify_source(doc.text, source_map=doc.mapping)
            checks.append("原稿和来源坐标一致")
        if pack:
            verify_pack(plan.timing, pack)
            checks.append("历史资产包版本及引用一致")
        if args.strict and not plan.timing.feasible:
            raise ValueError("存在超出时长预算的集")
        checks.append("全部在预算内" if plan.timing.feasible else "存在超出时长预算的集")
        print(" | ".join(checks))
    return 0


def add_camera_commands(parser: argparse.ArgumentParser, reader: ScriptReader) -> None:
    actions = parser.add_subparsers(dest="action", required=True)
    plan = actions.add_parser(
        "plan", help="在原排时上设计镜头；剧本、项目或 3A 输入会先按默认或已存参数排时"
    )
    source = plan.add_mutually_exclusive_group(required=True)
    source.add_argument("input", nargs="?", help="剧本或规范文档")
    source.add_argument("--timing", type=Path, help="现有 TimingPlan，保留所有时码和台词")
    source.add_argument("--beats", type=Path, help="已有 BeatPlan")
    source.add_argument("--library", type=Path, help="本地项目库")
    plan.add_argument("--id", help="库内项目 ID；省略读取当前项目")
    plan.add_argument(
        "--density", choices=("auto", "sparse", "dense"), default="auto", help="自动、舒展或紧凑"
    )
    plan.add_argument("--variant", type=int, default=1, help="可复算变体编号 1–1000")
    plan.add_argument("--seed", help="仅摄影层的种子；省略沿用原引擎种子")
    plan.set_defaults(handler=lambda args: _plan(args, reader))
    check = actions.add_parser("check", help="重算内嵌摄影方案，并可核对外部原稿、排时或历史资产")
    check.add_argument("--timing", type=Path)
    check.add_argument("--source", type=Path)
    report = actions.add_parser("report", help="导出摄影决策单与逐镜理由")
    trace = actions.add_parser("trace", help="输出摄影镜、原时码、字符区间、来源和可选候选卡")
    trace.add_argument("--shot", required=True, type=int, help="摄影镜号，例如 C7 输入 7")
    diff = actions.add_parser("diff", help="按同一份排时对比两套摄影方案")
    diff.add_argument("input", type=Path, help="前版 CameraPlan")
    diff.add_argument("other", type=Path, help="后版 CameraPlan")
    diff.set_defaults(handler=_consume)
    for sub in (check, report, trace):
        sub.add_argument("input", type=Path, help="摄影计划 JSON")
        sub.add_argument("--pack", type=Path, help="3A 原版资产包；仅核对和查阅，不新建绑定")
        sub.set_defaults(handler=_consume)
    for sub in (plan, check):
        sub.add_argument("--encoding", choices=ENCODINGS, default="auto")
        sub.add_argument("--strict", action="store_true", help="同时要求每集排时在预算内")
    for sub in (plan, report, diff):
        sub.add_argument("-o", "--output", type=Path, required=True)
