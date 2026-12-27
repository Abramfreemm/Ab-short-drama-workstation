"""File and command-line adapter for millisecond-accurate timing plans."""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Callable
from pathlib import Path

from jiang_theatre.beats import BeatPlan, analyze_beats
from jiang_theatre.importers import ENCODINGS, read_document
from jiang_theatre.models import EngineOptions
from jiang_theatre.provenance import SourceMap
from jiang_theatre.security import read_json_object, write_contract_atomic, write_text_atomic
from jiang_theatre.timing import (
    EpisodeTarget,
    TimingOptions,
    TimingPlan,
    build_timing_plan,
    timing_markdown,
)
from jiang_theatre.timing.report import seconds

ScriptReader = Callable[[argparse.Namespace], tuple[str, SourceMap | None, EngineOptions | None]]


def _millis(raw: str) -> int:
    if not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,3})?", raw):
        raise ValueError("秒数请填写非负十进制数，最多三位小数")
    whole, _, frac = raw.partition(".")
    return int(whole) * 1000 + int(frac.ljust(3, "0"))


def _options(args: argparse.Namespace, beats: BeatPlan) -> TimingOptions:
    values = TimingOptions.from_engine(beats.options).model_dump()
    if args.segment_seconds is not None:
        cap = _millis(args.segment_seconds)
        if not 4000 <= cap <= 45000:
            raise ValueError("单段上限须在 4 至 45 秒之间")
        values["segment_ms"] = cap
    if args.episode_target_seconds is not None:
        values["target_ms"] = _millis(args.episode_target_seconds)
    if args.pace_mode:
        values["pace_mode"] = args.pace_mode
    if args.max_dialogue_chars is not None:
        values["max_dialogue_chars"] = args.max_dialogue_chars
    targets = []
    for value in args.episode_target:
        number, sep, raw = value.partition("=")
        if not sep or not re.fullmatch(r"[1-9][0-9]{0,8}", number):
            raise ValueError("逐集目标格式为 集号=秒数，例如 2=35.5")
        targets.append(EpisodeTarget(episode=int(number), target_ms=_millis(raw)))
    values["targets"] = tuple(sorted(targets, key=lambda t: t.episode))
    return TimingOptions.model_validate(values)


def _plan(args: argparse.Namespace, reader: ScriptReader) -> int:
    if args.beats:
        if args.id is not None:
            raise ValueError("--id 只能与 --library 一起使用")
        beats = BeatPlan.model_validate(read_json_object(args.beats))
    else:
        text, source_map, options = reader(args)
        beats = analyze_beats(text, source_map=source_map, options=options)
    plan = build_timing_plan(beats, options=_options(args, beats), strict=args.strict)
    output = write_contract_atomic(args.output, plan)
    print(
        f"已生成 {output} | {len(plan.episodes)} 集 | {len(plan.segments)} 段 | {len(plan.shots)} 个排时镜 | 共 {seconds(plan.total_ms)} 秒"
    )
    for ep in plan.episodes:
        state = "在预算内" if ep.feasible else f"尚缺 {seconds(ep.shortfall_ms)} 秒，已保留可播下限"
        print(
            f"第{ep.episode}集：自然 {seconds(ep.natural_ms)} / 最低 {seconds(ep.minimum_ms)} / 目标 {seconds(ep.target_ms)} / 排定 {seconds(ep.duration_ms)} 秒，{state}"
        )
    return 0


def _consume(args: argparse.Namespace) -> int:
    plan = TimingPlan.model_validate(read_json_object(args.input))
    if args.action == "report":
        print(f"已导出排时报告：{write_text_atomic(args.output, timing_markdown(plan))}")
    elif args.action == "trace":
        for item in plan.trace_shot(args.shot):
            print(json.dumps(item.model_dump(exclude_none=True), ensure_ascii=False))
    else:
        checked = ["内嵌节拍排时复算一致"]
        if args.source:
            doc = read_document(args.source, encoding=args.encoding)
            plan.verify_source(doc.text, source_map=doc.mapping)
            checked.append("外部原稿及来源一致")
        if args.beats:
            plan.verify_beats(BeatPlan.model_validate(read_json_object(args.beats)))
            checked.append("外部节拍版本一致")
        if args.strict and not plan.feasible:
            raise ValueError("排时有效，但存在预算不足的集")
        checked.append("均在预算内" if plan.feasible else "存在预算不足的集")
        print(" | ".join(checked))
    return 0


def add_timing_commands(parser: argparse.ArgumentParser, reader: ScriptReader) -> None:
    actions = parser.add_subparsers(dest="action", required=True)
    plan = actions.add_parser("plan", help="规划逐集时长和逐镜字符切片，不改动原分镜")
    source = plan.add_mutually_exclusive_group(required=True)
    source.add_argument("input", nargs="?", help="剧本文件或规范文档")
    source.add_argument("--beats", type=Path, help="已有 3A 节拍计划")
    source.add_argument("--library", type=Path, help="本地项目库")
    plan.add_argument("--id", help="项目 ID，省略使用当前项目")
    plan.add_argument("-o", "--output", type=Path, required=True)
    plan.add_argument("--segment-seconds", help="单段时长硬上限，4 至 45 秒")
    plan.add_argument("--episode-target-seconds", help="每集目标上限，0.001 至 3600 秒")
    plan.add_argument(
        "--episode-target",
        action="append",
        default=[],
        metavar="集号=秒",
        help="单独覆盖一集，可重复指定不同集",
    )
    plan.add_argument("--pace-mode", choices=("vertical", "standard", "horizontal"))
    plan.add_argument("--max-dialogue-chars", type=int, help="每片对白字符上限，24 至 120")
    plan.add_argument("--strict", action="store_true", help="有任何集超预算则不输出")
    plan.set_defaults(handler=lambda args: _plan(args, reader))
    check = actions.add_parser("check", help="复算并可选比对原剧本或 3A 版本")
    check.add_argument("--source", type=Path)
    check.add_argument("--beats", type=Path)
    check.add_argument("--strict", action="store_true", help="同时要求每集可行")
    trace = actions.add_parser("trace", help="按排时镜号输出完整原文范围、时码和文件坐标")
    trace.add_argument("--shot", type=int, required=True, help="排时镜号，例如 T6 输入 6")
    report = actions.add_parser("report", help="导出分集预算及逐镜明细 Markdown")
    report.add_argument("-o", "--output", type=Path, required=True)
    for sub in (check, trace, report):
        sub.add_argument("input", type=Path, help="TimingPlan JSON")
        sub.set_defaults(handler=_consume)
    for sub in (plan, check):
        sub.add_argument("--encoding", choices=ENCODINGS, default="auto")
