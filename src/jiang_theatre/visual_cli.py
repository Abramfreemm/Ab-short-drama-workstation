"""Visual preferences are data, not executable prompts. All saves are new local files."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import get_args

from jiang_theatre.grading_cli import json_text
from jiang_theatre.importers import ENCODINGS, read_document
from jiang_theatre.security import read_json_object, write_contract_atomic, write_text_atomic
from jiang_theatre.soundscape import SoundPlan, build_sound_plan
from jiang_theatre.soundscape_cli import sound_input
from jiang_theatre.timing.report import seconds
from jiang_theatre.timing_cli import ScriptReader
from jiang_theatre.visual import (
    PRESETS,
    StyleEdit,
    StyleOptions,
    StylePlan,
    StyleProfile,
    build_style_plan,
    preset,
    style_diff_markdown,
    style_group_payload,
    style_markdown,
    style_palette_svg,
    style_trace,
)
from jiang_theatre.visual.profiles import Contrast, Depth, Medium, Texture, Treatment


def _profile(args: argparse.Namespace) -> StyleProfile | None:
    if args.profile:
        return StyleProfile.model_validate(read_json_object(args.profile))
    return preset(args.preset) if args.preset else None


def _options(path: Path) -> StyleOptions:
    return StyleOptions.model_validate(read_json_object(path))


def _plan(path: Path) -> StylePlan:
    return StylePlan.model_validate(read_json_object(path))


def _summary(p: StylePlan) -> str:
    s = p.sound
    g = s.acting.grade
    book = g.lighting.book
    return (
        f"风格 V{p.revision} · 导演本 V{book.revision} · {len(p.frames)} 片 / {seconds(p.total_ms)} 秒 · "
        f"采用 {len(p.track.profiles)} 套 · 风格待核 {len(p.track.issues)} 项 · "
        f"声音 / 表演 / 影调 / 照明待核 {len(s.track.issues)} / {len(s.acting.track.issues)} / {len(g.track.issues)} / {len(g.lighting.errors)} 项 · 上游阻断 {len(book.current.blocked_groups)} 组"
    )


def _save(p: StylePlan, path: Path) -> int:
    print("已另存视觉方案：", write_contract_atomic(path, p), _summary(p))
    return 0


def _catalog(args: argparse.Namespace) -> int:
    if args.action == "catalog":
        print(json_text({k: v.model_dump(mode="json") for k, v in PRESETS.items()}), end="")
    elif args.action == "palette":
        rows = _plan(args.input).track.profiles if args.input else None
        print("已导出色板：", write_text_atomic(args.output, style_palette_svg(rows)))
    else:
        data = preset(args.preset).model_dump()
        data.update(
            {
                k: v
                for k, v in vars(args).items()
                if k in StyleProfile.model_fields and v is not None
            }
        )
        profile = StyleProfile.model_validate(data)
        print("已保存独立配置：", write_contract_atomic(args.output, profile), profile.fingerprint)
    return 0


def _make(args: argparse.Namespace, reader: ScriptReader) -> int:
    data = read_json_object(args.parent) if args.parent else None
    if data and data.get("kind") == "jiang-theatre-sound-plan":
        if args.pack or args.id is not None:
            raise ValueError("不能更换已有声音计划的项目或资产包")
        sound = SoundPlan.model_validate(data)
        if args.source:
            doc = read_document(args.source, encoding=args.encoding)
            sound.verify_source(doc.text, source_map=doc.mapping)
    else:
        acting, text = sound_input(args, reader, data=data)
        sound = build_sound_plan(acting, original=text)
    opt = (
        _options(args.options)
        if args.options
        else StyleOptions(profile=_profile(args), enabled=not args.disable)
    )
    return _save(build_style_plan(sound, options=opt, strict=args.strict), args.output)


def _updated(p: StylePlan, args: argparse.Namespace) -> StyleOptions:
    opt = p.options
    profile = _profile(args)
    if args.whole:
        if args.disable and opt.edits:
            raise ValueError("全局关闭会隐藏已有局部设置，请另建关闭版或先清除局部项")
        if args.clear and not opt.profile and opt.enabled:
            raise ValueError("没有全剧风格设置可清除")
        return StyleOptions(
            enabled=not args.disable,
            profile=profile,
            edits=opt.edits,
            expected_context=opt.expected_context,
        )
    edits = {(e.scene, e.shot_id): e for e in opt.edits}
    key = (args.scene, args.shot)
    if args.clear:
        if edits.pop(key, None) is None:
            raise ValueError("目标没有局部设置可清除")
    else:
        edits[key] = StyleEdit(
            scene=args.scene,
            shot_id=args.shot,
            profile=profile,
            disable=args.disable,
            reason=args.reason,
        )
    return StyleOptions(
        expected_context=p.sound.context_digest if edits else None,
        profile=opt.profile,
        enabled=opt.enabled,
        edits=tuple(sorted(edits.values(), key=lambda e: (e.scene or 0, e.shot_id or 0))),
    )


def _read(args: argparse.Namespace) -> int:
    p = _plan(args.input)
    action = args.action
    if action == "check":
        if args.parent:
            p.verify_sound(SoundPlan.model_validate(read_json_object(args.parent)))
        if args.options and p.options != _options(args.options):
            raise ValueError("风格配置表不一致")
        if args.source:
            doc = read_document(args.source, encoding=args.encoding)
            p.sound.verify_source(doc.text, source_map=doc.mapping)
        if args.strict:
            p.require_clear()
        print("重放一致：", _summary(p), p.context_digest)
    elif action == "trace":
        print(json_text(style_trace(p, args.shot)), end="")
    elif action == "settings":
        print("已导出当前设置：", write_contract_atomic(args.output, p.options))
    elif action == "restore":
        return _save(p.restore(args.version, reason=args.reason, strict=args.strict), args.output)
    elif action in ("tune", "apply"):
        options = _updated(p, args) if action == "tune" else _options(args.options)
        return _save(p.revise(options, reason=args.reason, strict=args.strict), args.output)
    else:
        if action == "report":
            output = style_markdown(p)
        elif action == "diff":
            output = style_diff_markdown(p, _plan(args.other))
        else:
            if args.strict:
                p.require_clear()
            output = json_text(style_group_payload(p, args.group))
        print("已导出：", write_text_atomic(args.output, output))
    return 0


def add_style_commands(parser: argparse.ArgumentParser, reader: ScriptReader) -> None:
    cmds = parser.add_subparsers(dest="action", required=True)
    catalog = cmds.add_parser("catalog", help="列出全部预设快照")
    palette = cmds.add_parser("palette", help="导出内置或本版实际采用的 SVG 色板")
    palette.add_argument("input", type=Path, nargs="?")
    profile = cmds.add_parser("profile", help="从预设另存可复用配置")
    profile.add_argument("--preset", choices=tuple(PRESETS), required=True)
    profile.add_argument("--name")
    profile.add_argument(
        "--palette",
        nargs=3,
        metavar=("MAIN", "SECONDARY", "ACCENT"),
        help="三个 #RRGGBB 大写色值，请加引号",
    )
    for key, t in [
        ("medium", Medium),
        ("treatment", Treatment),
        ("contrast", Contrast),
        ("texture", Texture),
        ("depth", Depth),
    ]:
        profile.add_argument("--" + key, choices=get_args(t))
    for sub in (catalog, profile, palette):
        sub.set_defaults(handler=_catalog)
    make = cmds.add_parser("plan", help="首选声音计划，兼容 4C、4B、4A、3F、3E 或原剧本")
    src = make.add_mutually_exclusive_group(required=True)
    src.add_argument("input", nargs="?")
    src.add_argument("--parent", type=Path)
    src.add_argument("--library", type=Path)
    make.add_argument("--id")
    make.add_argument("--pack", type=Path)
    make.set_defaults(handler=lambda args: _make(args, reader))
    tune = cmds.add_parser("tune", help="按全剧、场或摄影镜更新，另存带历史的新版本")
    target = tune.add_mutually_exclusive_group(required=True)
    target.add_argument("--global", dest="whole", action="store_true")
    target.add_argument("--scene", type=int)
    target.add_argument("--shot", type=int)
    for sub in (make, tune):
        style = sub.add_mutually_exclusive_group(required=sub is tune)
        style.add_argument("--preset", choices=tuple(PRESETS))
        style.add_argument("--profile", type=Path)
        style.add_argument("--disable", action="store_true")
        if sub is make:
            style.add_argument("--options", type=Path)
        else:
            style.add_argument("--clear", action="store_true")
    settings = cmds.add_parser("settings", help="导出当前完整风格表，不带旧版本")
    apply = cmds.add_parser("apply", help="采用完整风格表替换当前设置")
    apply.add_argument("--options", type=Path, required=True)
    restore = cmds.add_parser("restore", help="追加早期方案的设置，不回写旧版本")
    restore.add_argument("--version", type=int, required=True)
    check = cmds.add_parser("check", help="重放版本链与有效建议")
    check.add_argument("--parent", type=Path, help="核对完整 4D 声音计划")
    check.add_argument("--options", type=Path)
    report = cmds.add_parser("report", help="导出视觉导演单")
    diff = cmds.add_parser("diff", help="比较同一声音版本上的两个方案")
    trace = cmds.add_parser("trace", help="追溯一镜的风格、原词和父版本")
    trace.add_argument("--shot", type=int, required=True)
    export = cmds.add_parser("export", help="本组实际采用的配置和原文依据")
    export.add_argument("--group", type=int, required=True)
    for sub in (check, tune, apply, settings, restore, report, diff, trace, export):
        sub.add_argument("input", type=Path, help="视觉风格计划 JSON")
        sub.set_defaults(handler=_read)
    diff.add_argument("other", type=Path)
    for sub in (make, check):
        sub.add_argument("--source", type=Path)
        sub.add_argument("--encoding", choices=ENCODINGS, default="auto")
    for sub in (tune, apply, restore):
        sub.add_argument("--reason", required=True)
    for sub in (make, tune, apply, restore, check, export):
        sub.add_argument("--strict", action="store_true", help="核验全部逻辑阻断，不代表媒体就绪")
    for sub in (make, tune, apply, settings, restore, profile, palette, diff, report, export):
        sub.add_argument("-o", "--output", type=Path, required=True)
