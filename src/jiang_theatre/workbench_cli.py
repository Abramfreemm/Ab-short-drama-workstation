"""Trusted local terminal adapter. Neither a proposal nor a flag can approve a write."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from jiang_theatre.director import DirectorSheet
from jiang_theatre.director_cli import load_book
from jiang_theatre.grading_cli import json_text
from jiang_theatre.security import InputSecurityError, read_json_object, write_contract_atomic
from jiang_theatre.workbench import ChangePreview, ProjectHead, Workbench, review_markdown


def confirm_review(review: ChangePreview) -> str | None:
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("需要本机交互终端核对并确认，不接受管道或重定向输入")
    print(review_markdown(review), file=sys.stderr)
    phrase = f"APPLY {review.project} {review.review_id[:12]}"
    print(f"核对无误后输入 {phrase}，其他输入取消：", file=sys.stderr, end="", flush=True)
    try:
        answer = sys.stdin.readline(100)
    except (EOFError, KeyboardInterrupt):
        return None
    return review.review_id if answer in (phrase + "\n", phrase + "\r\n") else None


def _handle(args: argparse.Namespace) -> int:
    try:
        return _run(args)
    except FileExistsError:
        raise ValueError("项目或审阅稿已存在，请换用新名称") from None
    except (OSError, InputSecurityError):
        raise ValueError(
            "请核对工作区、输入文件格式和写入权限；若提交中断，先查询当前版本"
        ) from None


def _run(args: argparse.Namespace) -> int:
    w = Workbench(
        args.root, args.project, confirm=confirm_review if args.action == "apply" else None
    )
    result: ProjectHead
    if args.action == "init":
        result = w.initialize(load_book(args.input))
    elif args.action == "shot":
        result = w.shot(args.shot)
    elif args.action == "preview":
        review = w.preview(DirectorSheet.model_validate(read_json_object(args.sheet)))
        if args.output:
            if args.output.name.lower().endswith((".director.json", ".lock")):
                raise ValueError("审阅稿不能使用正式导演本或写锁的保留文件名")
            write_contract_atomic(args.output, review)
        print(
            review_markdown(review)
            if args.markdown
            else json_text(review.model_dump(mode="json", exclude_none=True)),
            end="",
        )
        return 0 if review.applicable else 2
    else:
        result = w.apply(ChangePreview.model_validate(read_json_object(args.preview)))
    print(json_text(result.model_dump(mode="json", exclude_none=True)), end="")
    return 0


def add_workbench_commands(parser: argparse.ArgumentParser) -> None:
    cmds = parser.add_subparsers(dest="action", required=True)
    init = cmds.add_parser("init", help="从生产计划或导演本建立独立副本，拒绝覆盖")
    init.add_argument("input", type=Path)
    shot = cmds.add_parser("shot", help="只读查询当前版本的一个摄影镜")
    shot.add_argument("--shot", required=True, type=int)
    preview = cmds.add_parser("preview", help="预览单镜修订或恢复，不改正式导演本")
    preview.add_argument("--sheet", type=Path, required=True)
    preview.add_argument(
        "--markdown", action="store_true", help="终端显示中文差异，-o 仍另存可核验 JSON"
    )
    preview.add_argument("-o", "--output", type=Path, help="可选：另存审阅稿")
    apply = cmds.add_parser("apply", help="终端确认并重新检查版本、锁与影响，追加导演本")
    apply.add_argument("--preview", type=Path, required=True)
    for sub in (init, shot, preview, apply):
        sub.add_argument("--root", type=Path, required=True, help="已存在且由本机用户控制的目录")
        sub.add_argument("--project", required=True, help="小写字母或数字开始的项目代号，最多48位")
        sub.set_defaults(handler=_handle)
