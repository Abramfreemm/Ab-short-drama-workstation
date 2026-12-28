"""Local adapters for actor notes; never edit staging, sound or parent plans."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import get_args

from jiang_theatre.acting import (
    ActingEdit,
    ActingOptions,
    ActingPlan,
    acting_diff_markdown,
    acting_group_payload,
    acting_markdown,
    acting_trace,
    build_acting_plan,
)
from jiang_theatre.acting.directions import Channel, Tone
from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.grading import GradePlan, build_grade_plan
from jiang_theatre.grading_cli import json_text, lighting_input
from jiang_theatre.illumination import build_lighting_plan
from jiang_theatre.importers import ENCODINGS, read_document
from jiang_theatre.security import read_json_object, write_contract_atomic, write_text_atomic
from jiang_theatre.timing.report import seconds
from jiang_theatre.timing_cli import ScriptReader


def grade_input(data: dict[str, object]) -> GradePlan:
    if data.get("kind") == "jiang-theatre-grade-plan":
        return GradePlan.model_validate(data)
    return build_grade_plan(lighting_input(data))


def _plan(path: Path) -> ActingPlan:
    return ActingPlan.model_validate(read_json_object(path))


def _summary(plan: ActingPlan) -> str:
    grade = plan.grade
    light = grade.lighting
    book = light.book
    return f"导演版 V{book.revision} · {seconds(plan.total_ms)} 秒 / {len(plan.frames)} 片 · 原词 {sum(len(f.cues) for f in plan.frames)} 处 · 补充 {sum(len(a.suggestions) for f in plan.frames for a in f.actors)} 条 · 未采用调节 {len(plan.track.issues)} 项 · 影调待核 {len(grade.track.issues)} 项 · 照明冲突 {len(light.errors)} 项 · 上游阻断 {len(book.current.blocked_groups)} 组"


def _make(args: argparse.Namespace, reader: ScriptReader) -> int:
    if args.parent:
        if args.pack or args.id is not None:
            raise ValueError("不能给既有父版本另换资产包或项目")
        grade = grade_input(read_json_object(args.parent))
    else:
        text, mapping, engine = reader(args)
        pack = AssetPack.model_validate(read_json_object(args.pack)) if args.pack else None
        grade = build_grade_plan(
            build_lighting_plan(text, source_map=mapping, engine_options=engine, pack=pack)
        )
    opts = (
        ActingOptions.model_validate(read_json_object(args.options))
        if args.options
        else ActingOptions(enabled=not args.disable)
    )
    plan = build_acting_plan(grade, options=opts, strict=args.strict)
    print("已另存表演计划：", write_contract_atomic(args.output, plan), _summary(plan))
    return 0


def _tune(args: argparse.Namespace) -> int:
    plan = _plan(args.input)
    frame = plan.frame(args.frame)
    key = (frame.frame_id, args.actor)
    if not any(a.name == args.actor for a in frame.actors):
        raise ValueError("必须指定本片实际取景的规范人物名")
    edits = {(e.frame_id, e.actor): e for e in plan.options.edits}
    if args.clear:
        if any(v is not None for v in (args.intensity, args.tone, args.reason, args.suppress)):
            raise ValueError("清除不能与表演设置同时使用")
        if edits.pop(key, None) is None:
            raise ValueError("此片此人没有人工表演记录")
    else:
        if not args.reason:
            raise ValueError("请填写表演调节理由 --reason")
        edit = ActingEdit(
            frame_id=frame.frame_id,
            actor=args.actor,
            reason=args.reason,
            disable=args.disable,
            tone=args.tone,
            intensity=args.intensity,
            suppress=tuple(args.suppress or ()),
        )
        if edits.get(key) == edit:
            raise ValueError("表演调节与原记录相同")
        edits[key] = edit
    opts = ActingOptions(
        expected_context=plan.grade.context_digest,
        enabled=plan.options.enabled,
        edits=tuple(edits[k] for k in sorted(edits)),
    )
    print("已保存表演调节表，尚未采用：", write_contract_atomic(args.output, opts))
    return 0


def _read(args: argparse.Namespace) -> int:
    p = _plan(args.input)
    action = args.action
    if action == "check":
        if args.parent:
            p.verify_grade(grade_input(read_json_object(args.parent)))
        if args.source:
            doc = read_document(args.source, encoding=args.encoding)
            p.grade.lighting.book.base.verify_source(doc.text, source_map=doc.mapping)
        if args.options and p.options != ActingOptions.model_validate(
            read_json_object(args.options)
        ):
            raise ValueError("表演调节表不一致")
        if args.strict:
            p.require_clear()
        print("重放一致：", _summary(p), p.context_digest)
    elif action == "trace":
        print(json_text(acting_trace(p, args.shot)), end="")
    else:
        if action == "report":
            output = acting_markdown(p)
        elif action == "diff":
            output = acting_diff_markdown(p, _plan(args.other))
        else:
            if args.strict:
                p.require_clear()
            output = json_text(acting_group_payload(p, args.group))
        print("已导出：", write_text_atomic(args.output, output))
    return 0


def add_acting_commands(parser: argparse.ArgumentParser, reader: ScriptReader) -> None:
    commands = parser.add_subparsers(dest="action", required=True)
    make = commands.add_parser("plan", help="逐片推演出镜、原文动作和可选补充表演")
    src = make.add_mutually_exclusive_group(required=True)
    src.add_argument("input", nargs="?", help="剧本原件或规范文档")
    src.add_argument("--library", type=Path, help="只读项目库")
    src.add_argument("--parent", type=Path, help="优先使用 4B 影调计划；兼容 4A、3F、3E")
    make.add_argument("--id")
    make.add_argument("--pack", type=Path)
    mode = make.add_mutually_exclusive_group()
    mode.add_argument("--options", type=Path)
    mode.add_argument("--disable", action="store_true", help="全局关闭补充表演，保留原文")
    make.set_defaults(handler=lambda args: _make(args, reader))
    tune = commands.add_parser("tune", help="另存调节表，替换单片单人的整项设置")
    tune.add_argument("--frame", type=int, required=True, help="原文片 F，不是摄影镜 C")
    tune.add_argument("--actor", required=True, help="当前人物规范名")
    tune.add_argument("--reason")
    tune.add_argument("--tone", choices=get_args(Tone))
    tune.add_argument("--intensity", type=int, help="0–100")
    tune.add_argument(
        "--suppress", action="append", choices=get_args(Channel), help="禁止指定补充通道，可重复"
    )
    op = tune.add_mutually_exclusive_group()
    op.add_argument("--disable", action="store_true")
    op.add_argument("--clear", action="store_true")
    tune.set_defaults(handler=_tune)
    check = commands.add_parser("check", help="重放并核对原件、父版本或调节表")
    check.add_argument("--source", type=Path)
    check.add_argument("--parent", type=Path)
    check.add_argument("--options", type=Path)
    trace = commands.add_parser("trace", help="单镜声画角色与原词证据")
    trace.add_argument("--shot", type=int, required=True)
    report = commands.add_parser("report", help="导出表演接戏单")
    diff = commands.add_parser("diff", help="比较同一生产基线的两个方案")
    export = commands.add_parser("export", help="导出指定组导演、影调与表演数据")
    export.add_argument("--group", type=int, required=True)
    for sub in (check, trace, report, diff, export):
        sub.set_defaults(handler=_read)
    for sub in (tune, check, trace, report, diff, export):
        sub.add_argument("input", type=Path, help="表演计划 JSON")
    diff.add_argument("other", type=Path)
    for sub in (make, check):
        sub.add_argument("--encoding", choices=ENCODINGS, default="auto")
    for sub in (make, check, export):
        sub.add_argument(
            "--strict", action="store_true", help="核对整份表演和上游计划，不检查媒体原件"
        )
    for sub in (make, tune, report, diff, export):
        sub.add_argument("-o", "--output", type=Path, required=True)
