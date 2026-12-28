"""File boundary for sound notes. No microphone, media, synthesis or network calls."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import get_args

from jiang_theatre.acting import ActingPlan, build_acting_plan
from jiang_theatre.acting_cli import grade_input
from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.grading_cli import json_text
from jiang_theatre.illumination import build_lighting_plan
from jiang_theatre.importers import ENCODINGS, read_document
from jiang_theatre.security import read_json_object, write_contract_atomic, write_text_atomic
from jiang_theatre.soundscape import (
    SoundEdit,
    SoundOptions,
    SoundPlan,
    build_sound_plan,
    sound_diff_markdown,
    sound_group_payload,
    sound_markdown,
    sound_trace,
)
from jiang_theatre.soundscape.contracts import Tone
from jiang_theatre.timing.report import seconds
from jiang_theatre.timing_cli import ScriptReader


def acting_input(data: dict[str, object]) -> ActingPlan:
    if data.get("kind") == "jiang-theatre-acting-plan":
        return ActingPlan.model_validate(data)
    return build_acting_plan(grade_input(data))


def _plan(path: Path) -> SoundPlan:
    return SoundPlan.model_validate(read_json_object(path))


def _summary(p: SoundPlan) -> str:
    a = p.acting
    grade = a.grade
    book = grade.lighting.book
    return (
        f"导演版 V{book.revision} · {seconds(p.total_ms)} 秒 / {len(p.frames)} 片 · "
        f"净发声 {seconds(sum(f.window.speech_ms for f in p.frames))} 秒 · 现场原词 {sum(len(f.cues) for f in p.frames)} 处 · "
        f"画外音细类待核 {len({f.line_id for f in p.frames if f.route == 'offscreen'})} 行 · "
        f"声音未采用 {len(p.track.issues)} 项 · 表演 / 影调 / 照明待核 {len(a.track.issues)} / {len(grade.track.issues)} / {len(grade.lighting.errors)} 项 · 上游阻断 {len(book.current.blocked_groups)} 组"
    )


def sound_input(
    args: argparse.Namespace, reader: ScriptReader, *, data: dict[str, object] | None = None
) -> tuple[ActingPlan, str | None]:
    if args.parent:
        if args.pack or args.id is not None:
            raise ValueError("已有父版本不能另换项目或资产包")
        acting = acting_input(read_json_object(args.parent) if data is None else data)
        doc = read_document(args.source, encoding=args.encoding) if args.source else None
        if (
            doc
            and doc.mapping
            != acting.grade.lighting.book.base.blocking.camera.timing.beats.source_map
        ):
            raise ValueError("原件来源与父版本不符")
        text = doc.text if doc else None
    else:
        if args.source:
            raise ValueError("--source 只在使用 --parent 时用于补核原稿署名")
        text, mapping, engine = reader(args)
        pack = AssetPack.model_validate(read_json_object(args.pack)) if args.pack else None
        acting = build_acting_plan(
            build_lighting_plan(text, source_map=mapping, engine_options=engine, pack=pack)
        )
    return acting, text


def _make(args: argparse.Namespace, reader: ScriptReader) -> int:
    acting, text = sound_input(args, reader)
    opt = (
        SoundOptions.model_validate(read_json_object(args.options))
        if args.options
        else SoundOptions(enabled=not args.disable)
    )
    p = build_sound_plan(acting, original=text, options=opt, strict=args.strict)
    print("已另存声音计划：", write_contract_atomic(args.output, p), _summary(p))
    return 0


def _tune(args: argparse.Namespace) -> int:
    p = _plan(args.input)
    key = (args.line, args.frame)
    edits = {(e.source_line, e.frame_id): e for e in p.options.edits}
    if args.clear:
        if (
            args.reason is not None
            or args.tone
            or args.no_stress
            or args.stress
            or args.extra_ms is not None
        ):
            raise ValueError("清除不能附带其他设置")
        if edits.pop(key, None) is None:
            raise ValueError("所选范围没有人工声音记录")
    else:
        if not args.reason:
            raise ValueError("请填写声音调节理由 --reason")
        edit = SoundEdit(
            source_line=args.line,
            frame_id=args.frame,
            reason=args.reason,
            tone=args.tone,
            stress=tuple(args.stress) if args.stress else None,
            no_stress=args.no_stress,
            extra_ms=args.extra_ms,
            disable=args.disable,
        )
        if edits.get(key) == edit:
            raise ValueError("新声音设置与旧项相同")
        edits[key] = edit
    options = SoundOptions(
        expected_context=p.input_digest,
        enabled=p.options.enabled,
        edits=tuple(sorted(edits.values(), key=lambda e: (e.source_line or 0, e.frame_id or 0))),
    )
    candidate = p.retune(options)
    print(
        "已另存调节表，尚未采用：", write_contract_atomic(args.output, options), _summary(candidate)
    )
    return 0


def _read(args: argparse.Namespace) -> int:
    p = _plan(args.input)
    action = args.action
    if action == "check":
        if args.parent:
            p.verify_acting(acting_input(read_json_object(args.parent)))
        if args.source:
            doc = read_document(args.source, encoding=args.encoding)
            p.verify_source(doc.text, source_map=doc.mapping)
        if args.options and p.options != SoundOptions.model_validate(
            read_json_object(args.options)
        ):
            raise ValueError("声音调节表不一致")
        if args.strict:
            p.require_clear()
        print("重放一致：", _summary(p), p.context_digest)
    elif action == "trace":
        print(json_text(sound_trace(p, args.shot)), end="")
    else:
        if action == "report":
            out = sound_markdown(p)
        elif action == "diff":
            out = sound_diff_markdown(p, _plan(args.other))
        elif action == "apply":
            opts = SoundOptions.model_validate(read_json_object(args.options))
            revised = p.retune(opts, strict=args.strict)
            print("已另存修订版：", write_contract_atomic(args.output, revised), _summary(revised))
            return 0
        else:
            if args.strict:
                p.require_clear()
            out = json_text(sound_group_payload(p, args.group))
        print("已导出：", write_text_atomic(args.output, out))
    return 0


def add_sound_commands(parser: argparse.ArgumentParser, reader: ScriptReader) -> None:
    cmds = parser.add_subparsers(dest="action", required=True)
    make = cmds.add_parser("plan", help="从剧本或生效导演方案提取声音与停顿")
    src = make.add_mutually_exclusive_group(required=True)
    src.add_argument("input", nargs="?", help="剧本原件")
    src.add_argument("--library", type=Path)
    src.add_argument("--parent", type=Path, help="首选 4C；兼容 4B、4A、3F、3E")
    make.add_argument("--id")
    make.add_argument("--pack", type=Path)
    choice = make.add_mutually_exclusive_group()
    choice.add_argument("--options", type=Path)
    choice.add_argument("--disable", action="store_true", help="关闭补充表达，保留署名和停顿预算")
    make.set_defaults(handler=lambda args: _make(args, reader))
    tune = cmds.add_parser("tune", help="替换单行或单片的整项设置，另存调节表")
    target = tune.add_mutually_exclusive_group(required=True)
    target.add_argument("--line", type=int, help="规范原文行号")
    target.add_argument("--frame", type=int, help="全局 F 号，不是视频帧")
    tune.add_argument("--tone", choices=get_args(Tone))
    tune.add_argument("--reason")
    tune.add_argument("--extra-ms", type=int, help="延长本片第一处标点停顿，1–1200 ms")
    mark = tune.add_mutually_exclusive_group()
    mark.add_argument(
        "--stress",
        type=int,
        nargs=2,
        metavar=("START", "END"),
        help="重音相对于整行对白正文的半开区间",
    )
    mark.add_argument("--no-stress", action="store_true")
    mode = tune.add_mutually_exclusive_group()
    mode.add_argument("--disable", action="store_true")
    mode.add_argument("--clear", action="store_true")
    tune.set_defaults(handler=_tune)
    apply = cmds.add_parser("apply", help="沿用本版的原稿声源证据，应用完整调节表")
    apply.add_argument("--options", type=Path, required=True)
    check = cmds.add_parser("check", help="重放校验")
    check.add_argument("--parent", type=Path)
    check.add_argument("--options", type=Path)
    trace = cmds.add_parser("trace", help="查询单镜声音依据")
    trace.add_argument("--shot", type=int, required=True)
    report = cmds.add_parser("report", help="另存对白与声音导演单")
    diff = cmds.add_parser("diff", help="对照同一生产基线")
    export = cmds.add_parser("export", help="单组交接")
    export.add_argument("--group", type=int, required=True)
    for sub in (check, trace, report, diff, export, apply):
        sub.set_defaults(handler=_read)
    for sub in (check, trace, report, diff, export, apply, tune):
        sub.add_argument("input", type=Path, help="声音计划 JSON")
    diff.add_argument("other", type=Path)
    for sub in (make, check):
        sub.add_argument("--encoding", choices=ENCODINGS, default="auto")
        sub.add_argument("--source", type=Path, help="核对同版原稿，辨别已归一化的 OS 与 VO")
    for sub in (make, apply, check, export):
        sub.add_argument(
            "--strict", action="store_true", help="拒绝未采用请求和上游逻辑阻断，不检查真实媒体"
        )
    for sub in (make, tune, apply, report, diff, export):
        sub.add_argument("-o", "--output", type=Path, required=True)
