"""Local production adapters: explicit file roots; never submit, upload or fetch media."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.blocking import BlockingPlan
from jiang_theatre.importers import ENCODINGS, read_document
from jiang_theatre.production import (
    MediaManifest,
    ProductionOptions,
    ProductionPlan,
    build_production_plan,
    group_payload,
    link_pack,
    production_layout_svg,
    production_markdown,
)
from jiang_theatre.production_files import scan_media, verify_media
from jiang_theatre.security import (
    inspect_json_payload,
    read_json_object,
    write_contract_atomic,
    write_text_atomic,
)
from jiang_theatre.timing.report import seconds
from jiang_theatre.timing_cli import ScriptReader


def _pack(path: Path) -> AssetPack:
    return AssetPack.model_validate(read_json_object(path))


def _stage(path: Path) -> BlockingPlan:
    return BlockingPlan.model_validate(read_json_object(path))


def _summary(plan: ProductionPlan) -> str:
    return f"{len(plan.groups)} 组 / {len(plan.blocking.camera.shots)} 镜 / {len(plan.blocking.frames)} 片 · {seconds(plan.total_ms)} 秒 | 计划阻断 {len(plan.blocked_groups)} 组，待补媒体 {len(plan.missing)} 项"


def _check_files(plan: ProductionPlan, root: Path | None, required: bool) -> str:
    if required:
        if not root:
            raise ValueError("--require-media 须显式指定 --media-root")
        plan.require_clear(media=True)
    if not root:
        return "未读取本地媒体"
    if not plan.manifest or not plan.blocking.pack:
        raise ValueError("核验文件须提供关联资产包和媒体清单")
    verify_media(plan.blocking.pack, plan.manifest, root)
    return f"已核对清单内 {len(plan.manifest.entries)} 个本地文件的结构和摘要"


def _make(args: argparse.Namespace, reader: ScriptReader) -> int:
    if args.id is not None and not args.library:
        raise ValueError("--id 仅可随 --library 使用")
    options = ProductionOptions(
        max_ms=args.max_ms,
        min_ms=args.min_ms,
        max_shots=args.max_shots,
        max_images=args.max_images,
        max_audios=args.max_audios,
        preserve_segments=not args.regroup,
        require_audio=args.require_audio,
        include_layout=not args.no_layout,
    )
    pack = _pack(args.pack) if args.pack else None
    manifest = (
        MediaManifest.model_validate(read_json_object(args.manifest)) if args.manifest else None
    )
    if args.blocking:
        stage = _stage(args.blocking)
        plan = build_production_plan(
            stage, options=options, pack=pack, manifest=manifest, strict=args.strict
        )
    else:
        text, mapping, engine = reader(args)
        plan = build_production_plan(
            text,
            source_map=mapping,
            engine_options=engine,
            options=options,
            pack=pack,
            manifest=manifest,
            strict=args.strict,
        )
    note = _check_files(plan, args.media_root, args.require_media)
    result = write_contract_atomic(args.output, plan)
    print(f"已写入本地生产计划：{result} | {_summary(plan)} | {note}")
    return 0


def _prepare(args: argparse.Namespace) -> int:
    pack = _pack(args.pack)
    if args.action == "scan":
        manifest = scan_media(pack, args.media_root)
        result = write_contract_atomic(args.output, manifest)
        print(f"已登记 {len(manifest.entries)} 个本地文件的相对路径和摘要：{result}")
    else:
        doc = read_document(args.source, encoding=args.encoding)
        stage = link_pack(_stage(args.input), pack, doc.text, source_map=doc.mapping)
        result = write_contract_atomic(args.output, stage)
        print(f"已另存核对后的调度：{result} | 摄影镜和上游切片未变，原件未修改")
    return 0


def _consume(args: argparse.Namespace) -> int:
    p = ProductionPlan.model_validate(read_json_object(args.input))
    if args.action == "check":
        if args.blocking:
            p.verify_blocking(_stage(args.blocking))
        if args.source:
            doc = read_document(args.source, encoding=args.encoding)
            p.verify_source(doc.text, source_map=doc.mapping)
        if args.pack and p.blocking.pack != _pack(args.pack):
            raise ValueError("资产包与调度版本不同")
        if args.manifest and p.manifest != MediaManifest.model_validate(
            read_json_object(args.manifest)
        ):
            raise ValueError("外部媒体清单与计划不一致")
        if args.strict:
            p.require_clear()
        print(
            "内嵌计划复算一致 | "
            + _summary(p)
            + " | "
            + _check_files(p, args.media_root, args.require_media)
        )
    elif args.action == "report":
        print(f"已导出生产与备料单：{write_text_atomic(args.output, production_markdown(p))}")
    elif args.action == "map":
        if args.output.suffix.lower() != ".svg":
            raise ValueError("组首站位请使用 .svg 输出")
        print(
            f"已导出开场调度图：{write_text_atomic(args.output, production_layout_svg(p, args.group))}"
        )
    else:
        payload = group_payload(p, args.group)
        if args.action == "trace":
            print(json.dumps(payload, ensure_ascii=False))
        else:
            if args.strict:
                p.require_clear()
            note = _check_files(p, args.media_root, args.require_media)
            inspect_json_payload(payload)
            result = write_text_atomic(
                args.output,
                json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
                + "\n",
            )
            print(f"已导出 G{args.group} 本地交接单：{result} | {note}")
    return 0


def add_production_commands(parser: argparse.ArgumentParser, reader: ScriptReader) -> None:
    subs = parser.add_subparsers(dest="action", required=True)
    make = subs.add_parser("plan", help="组合完整 C 镜，生成只读生产计划及图位")
    source = make.add_mutually_exclusive_group(required=True)
    source.add_argument("input", nargs="?", help="剧本或规范文档")
    source.add_argument("--blocking", type=Path, help="已有 3D 计划，保留全部原时钟和布局")
    source.add_argument("--library", type=Path, help="只读项目库")
    make.add_argument("--id", help="项目 ID，省略读取当前项目")
    defaults = ProductionOptions()
    for key, help_text in (
        ("max_ms", "每组最长毫秒数"),
        ("min_ms", "每组最短毫秒数"),
        ("max_shots", "每组摄影镜上限"),
        ("max_images", "每组图片上限，含站位"),
        ("max_audios", "每组参考音频上限"),
    ):
        make.add_argument(
            "--" + key.replace("_", "-"), type=int, default=getattr(defaults, key), help=help_text
        )
    make.add_argument("--regroup", action="store_true", help="允许跨原分段同场重组，不改变原时间轴")
    make.add_argument("--no-layout", action="store_true", help="不单列开场站位图；保留起止空间状态")
    make.add_argument(
        "--require-audio", action="store_true", help="为每个署名发言身份预留参考音频，未署名时报错"
    )
    make.set_defaults(handler=lambda args: _make(args, reader))
    link = subs.add_parser("link", help="以匹配原稿和资产包显式重建并另存 3D 关联")
    link.add_argument("input", type=Path, help="原 3D 计划")
    link.add_argument("--source", type=Path, required=True)
    scan = subs.add_parser("scan", help="只读盘点指定目录的卡号图片和音频")
    scan.add_argument("--media-root", type=Path, required=True)
    for sub in (scan, link):
        sub.add_argument("--pack", type=Path, required=True)
        sub.set_defaults(handler=_prepare)
    check = subs.add_parser("check", help="重放分组与引用，可另核对磁盘媒体")
    check.add_argument("--source", type=Path)
    check.add_argument("--blocking", type=Path)
    report = subs.add_parser("report", help="导出各组声画、接戏与备料清单")
    trace = subs.add_parser("trace", help="按 G 号查看实际引用及来源坐标")
    layout = subs.add_parser("map", help="按 G 号绘制开场状态 SVG")
    export = subs.add_parser("export", help="只输出单组离线交接 JSON，不含外部文件字节")
    for sub in (make, check):
        sub.add_argument("--pack", type=Path, help="与原件、调度匹配的历史资产包")
        sub.add_argument("--manifest", type=Path, help="参考媒体清单")
    for sub in (make, check, export):
        sub.add_argument("--media-root", type=Path, help="显式本地媒体目录；访问前核对卡号和版本")
        sub.add_argument("--strict", action="store_true", help="要求计划无阻断，不代表媒体已到位")
        sub.add_argument(
            "--require-media", action="store_true", help="同时要求计划、清单和本地媒体核验通过"
        )
    for sub in (make, link, check):
        sub.add_argument("--encoding", choices=ENCODINGS, default="auto")
    for sub in (check, report, trace, layout, export):
        sub.add_argument("input", type=Path, help="生产计划 JSON")
        sub.set_defaults(handler=_consume)
    for sub in (trace, layout, export):
        sub.add_argument("--group", type=int, required=True, help="组号，例如 G3 输入 3")
    for sub in (make, link, scan, report, layout, export):
        sub.add_argument("-o", "--output", type=Path, required=True)
