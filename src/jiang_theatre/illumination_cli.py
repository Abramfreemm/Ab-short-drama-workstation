"""File adapters for 4A. No implicit asset reads and no production calls."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, get_args

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.blocking import Point
from jiang_theatre.director import DirectorBook, start_direction
from jiang_theatre.illumination import (
    LightingPlan,
    LightOptions,
    LightPlacement,
    SceneLightEdit,
    SourceKind,
    build_lighting_plan,
    light_diff_markdown,
    lighting_group_payload,
    lighting_markdown,
    lighting_svg,
    lighting_trace,
)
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


def _parent(path: Path) -> DirectorBook:
    data = read_json_object(path)
    if data.get("kind") == "jiang-theatre-director-book":
        return DirectorBook.model_validate(data)
    return start_direction(ProductionPlan.model_validate(data))


def _options(path: Path) -> LightOptions:
    return LightOptions.model_validate(read_json_object(path))


def _plan(path: Path) -> LightingPlan:
    return LightingPlan.model_validate(read_json_object(path))


def _json(doc: dict[str, Any]) -> str:
    inspect_json_payload(doc)
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def _summary(p: LightingPlan) -> str:
    return (
        f"导演版 V{p.book.revision} · {len(p.track.scenes)} 场 / {len(p.track.states)} 灯态 / {len(p.frames)} 片 · {seconds(p.total_ms)} 秒 | "
        f"照明冲突 {len(p.errors)} 项 · 提示 {len(p.track.issues) - len(p.errors)} 项 · 上游阻断 {len(p.book.current.blocked_groups)} 组 · 待补媒体 {len(p.book.current.missing)} 项"
    )


def _make(args: argparse.Namespace, reader: ScriptReader) -> int:
    options = _options(args.options) if args.options else None
    if args.parent:
        if args.pack or args.id is not None:
            raise ValueError("已有计划不允许换包或切换项目")
        p = build_lighting_plan(_parent(args.parent), options=options, strict=args.strict)
    else:
        text, mapping, engine = reader(args)
        pack = AssetPack.model_validate(read_json_object(args.pack)) if args.pack else None
        p = build_lighting_plan(
            text,
            source_map=mapping,
            engine_options=engine,
            pack=pack,
            options=options,
            strict=args.strict,
        )
    print("已另存照明计划：", write_contract_atomic(args.output, p), _summary(p))
    return 0


def _tune(args: argparse.Namespace) -> int:
    plan = _plan(args.input)
    if args.scene not in {s.scene for s in plan.track.scenes if s.frame_ids}:
        raise ValueError("不能调整空场或不存在的场次")
    placement = None
    if args.point is not None or args.azimuth is not None:
        placement = LightPlacement(
            azimuth=args.azimuth,
            point=Point(x=args.point[0], y=args.point[1]) if args.point else None,
            elevation=args.elevation if args.elevation is not None else 40,
        )
    elif args.elevation is not None:
        raise ValueError("仰角需要配合 --point 或 --azimuth 使用")
    edit = SceneLightEdit(
        scene=args.scene,
        reason=args.reason,
        key=args.key,
        placement=placement,
        kelvin=args.kelvin,
        ratio_tenths=args.ratio_tenths,
        softness=args.softness,
        dark_percent=args.dark_percent,
    )
    updates = {row.scene: row for row in plan.options.scenes}
    updates[edit.scene] = edit
    options = LightOptions(
        expected_head=plan.book.head, scenes=tuple(updates[k] for k in sorted(updates))
    )
    print("已另存布光表，尚未采用：", write_contract_atomic(args.output, options))
    return 0


def _read(args: argparse.Namespace) -> int:
    p = _plan(args.input)
    cmd = args.action
    if cmd == "check":
        if args.parent:
            p.verify_parent(_parent(args.parent))
        if args.source:
            doc = read_document(args.source, encoding=args.encoding)
            p.book.base.verify_source(doc.text, source_map=doc.mapping)
        if args.options and p.options != _options(args.options):
            raise ValueError("布光表与当前照明方案不一致")
        if args.strict:
            p.require_clear()
        print("照明轨道复算一致：", _summary(p), p.context_digest)
    elif cmd == "trace":
        print(_json(lighting_trace(p, args.shot)), end="")
    else:
        if cmd == "report":
            result = lighting_markdown(p)
        elif cmd == "diff":
            result = light_diff_markdown(p, _plan(args.other))
        elif cmd == "map":
            if args.output.suffix.lower() != ".svg":
                raise ValueError("灯位图需要 .svg 文件名")
            result = lighting_svg(p, args.frame, at=args.at)
        else:
            if args.strict:
                p.require_clear()
            result = _json(lighting_group_payload(p, args.group))
        print("已导出：", write_text_atomic(args.output, result))
    return 0


def add_lighting_commands(parser: argparse.ArgumentParser, reader: ScriptReader) -> None:
    subs = parser.add_subparsers(dest="action", required=True)
    make = subs.add_parser("plan", help="从有效导演本、生产计划、项目库或剧本推算环境照明")
    src = make.add_mutually_exclusive_group(required=True)
    src.add_argument("input", nargs="?", help="原始剧本或规范文档")
    src.add_argument("--parent", type=Path, help="3F 导演本或 3E 原生产计划")
    src.add_argument("--library", type=Path, help="只读项目库")
    make.add_argument("--id", help="项目 ID")
    make.add_argument("--pack", type=Path, help="剧本或项目库对应的审定资产包")
    make.set_defaults(handler=lambda args: _make(args, reader))
    tune = subs.add_parser(
        "tune", help="从已有照明方案另存一份版本绑定的布光表，整项替换指定场设置"
    )
    tune.add_argument("--scene", type=int, required=True)
    tune.add_argument("--reason", required=True)
    tune.add_argument("--key", choices=get_args(SourceKind), help="建议主光类型")
    pos = tune.add_mutually_exclusive_group()
    pos.add_argument("--azimuth", type=int, help="方向光：目标至灯的世界方位角 0–359°")
    pos.add_argument("--point", type=int, nargs=2, metavar=("X", "Y"), help="点光：场地图固定位置")
    tune.add_argument("--elevation", type=int, help="仰角 0–90°，90° 为正顶")
    tune.add_argument("--kelvin", type=int, help="建议光源色温，1500–12000 K")
    tune.add_argument("--ratio-tenths", type=int, help="主补光比的十倍，例如 35 表示 3.5:1")
    tune.add_argument("--softness", type=int, help="阴影柔度 0–100")
    tune.add_argument("--dark-percent", type=int, help="建议暗部比例 0–99")
    tune.set_defaults(handler=_tune)
    check = subs.add_parser("check", help="重放所有灯态、机位投影和证据，允许额外核对原件")
    check.add_argument("--source", type=Path)
    check.add_argument("--parent", type=Path)
    report = subs.add_parser("report", help="按场导出光源、原词与逐片接戏单")
    trace = subs.add_parser("trace", help="按 C 镜读取原文依据和光线投影 JSON")
    trace.add_argument("--shot", required=True, type=int)
    diff = subs.add_parser("diff", help="同一 3E 基线的光源与机位变化对照")
    diagram = subs.add_parser("map", help="选取原文片，绘制片首或片尾的平面灯位图")
    diagram.add_argument("--frame", type=int, required=True, help="全局原文片编号 F，非镜号")
    diagram.add_argument("--at", choices=["opening", "closing"], default="closing")
    export = subs.add_parser("export", help="导出一组导演交接及本组有效布光，不附其他组的对白")
    export.add_argument("--group", required=True, type=int)
    for sub in (check, report, trace, diff, diagram, export):
        sub.set_defaults(handler=_read)
    for sub in (tune, check, report, trace, diff, diagram, export):
        sub.add_argument("input", type=Path, help="已有照明计划 JSON")
    diff.add_argument("other", type=Path, help="待对照的另一份照明计划")
    for sub in (make, check):
        sub.add_argument("--encoding", choices=ENCODINGS, default="auto")
        sub.add_argument("--options", type=Path, help="另存的场次布光表")
    for sub in (make, check, export):
        sub.add_argument(
            "--strict", action="store_true", help="无照明冲突且上游计划无阻断；不读取实际图片或声音"
        )
    for sub in (make, tune, report, diff, diagram, export):
        sub.add_argument("-o", "--output", type=Path, required=True)
