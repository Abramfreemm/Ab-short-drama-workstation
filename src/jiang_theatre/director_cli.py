"""Offline director journal commands. All file publication is no-clobber."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, get_args

from jiang_theatre.blocking import ActorMark, CameraMark, Point
from jiang_theatre.camera.contracts import Angle, Move, Size
from jiang_theatre.director import (
    DirectorBook,
    DirectorSheet,
    MediaEdit,
    Revision,
    ShotEdit,
    Subject,
    apply_revision,
    diff_markdown,
    director_markdown,
    director_payload,
    director_svg,
    preview_markdown,
    preview_revision,
    start_direction,
)
from jiang_theatre.director.timeline import Timeline
from jiang_theatre.production import ProductionPlan
from jiang_theatre.production_files import inspect_take, verify_files
from jiang_theatre.security import (
    inspect_json_payload,
    read_json_object,
    write_contract_atomic,
    write_text_atomic,
)
from jiang_theatre.timing.report import seconds


def _json(data: dict[str, Any]) -> str:
    inspect_json_payload(data)
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def _produce(path: Path) -> ProductionPlan:
    return ProductionPlan.model_validate(read_json_object(path))


def _load(path: Path) -> DirectorBook:
    data = read_json_object(path)
    if data.get("kind") == "jiang-theatre-production-plan":
        return start_direction(ProductionPlan.model_validate(data))
    return DirectorBook.model_validate(data)


def _sheet(book: DirectorBook, args: argparse.Namespace) -> DirectorSheet:
    shots: tuple[ShotEdit, ...] = ()
    media: tuple[MediaEdit, ...] = ()
    actors = []
    for scene, name, x, y in args.actor_start:
        try:
            actor = ActorMark(scene=int(scene), name=name, point=Point(x=int(x), y=int(y)))
        except ValueError:
            raise ValueError("人物起点须指定正数场次、姓名和有效的整数坐标") from None
        actors.append(actor)
    cameras = []
    if args.camera:
        key, x, y = args.camera
        end = Point(x=args.camera_end[0], y=args.camera_end[1]) if args.camera_end else None
        cameras.append(CameraMark(shot_id=key, start=Point(x=x, y=y), end=end))
    elif args.camera_end:
        raise ValueError("--camera-end 需要 --camera 起点")
    if args.shot is not None:
        subject = Subject(kind=args.subject, name=args.name) if args.subject else None
        if args.name is not None and subject is None:
            raise ValueError("--name 须随 --subject 使用")
        shots = (
            ShotEdit(
                shot_id=args.shot,
                size=args.size,
                angle=args.angle,
                movement=args.movement,
                subject=subject,
                duration_ms=args.duration_ms,
            ),
        )
    elif any(
        v is not None
        for v in (args.size, args.angle, args.movement, args.duration_ms, args.subject, args.name)
    ):
        raise ValueError("指定镜头设计须给出 --shot")
    if args.card:
        if args.group is None or not args.kind:
            raise ValueError("替换或清除媒体层需要 --group、--kind、--card")
        if bool(args.file) == args.clear:
            raise ValueError("请给出 --file 相对文件名或 --clear，二选一")
        if bool(args.file) != bool(args.media_root):
            raise ValueError("--file 须配合显式的 --media-root")
        pack = book.base.blocking.pack
        if not pack:
            raise ValueError("没有关联的资产包")
        # Verify group/shot and the target card before touching the requested file.
        g = book.current.group(args.group)
        if args.for_shot is not None and args.for_shot not in g.shot_ids:
            raise ValueError("单镜素材选择不属于指定组")
        entry = (
            inspect_take(pack, args.card, args.kind, args.file, args.media_root)
            if args.file
            else None
        )
        media = (
            MediaEdit(
                group_id=args.group,
                shot_id=args.for_shot,
                card_id=args.card,
                kind=args.kind,
                entry=entry,
            ),
        )
    elif args.clear or any(
        v is not None for v in (args.group, args.for_shot, args.file, args.kind, args.media_root)
    ):
        raise ValueError("指定替换媒体须给出 --card")
    return DirectorSheet(
        expected_revision=book.revision,
        expected_head=book.head,
        reason=args.reason,
        shots=shots,
        actors=tuple(actors),
        cameras=tuple(cameras),
        media=media,
        lock=tuple(args.lock),
        unlock=tuple(args.unlock),
        restore=args.restore,
    )


def _check(cut: Timeline, args: argparse.Namespace, *, updated: bool = False) -> str:
    if args.strict or args.require_media:
        cut.require_clear(media=args.require_media)
    if (args.require_media or updated) and not args.media_root:
        raise ValueError("新增或恢复媒体及 --require-media 均须显式指定 --media-root")
    if not args.media_root:
        return "未读取本地媒体"
    entries = tuple(
        dict.fromkeys((*cut.required_files, *(v.entry for v in cut.overrides if v.entry)))
    )
    verify_files(entries, args.media_root)
    return f"已核对 {len(entries)} 份本地文件"


def _summary(book: DirectorBook) -> str:
    cut = book.current
    return f"V{book.revision} · {seconds(cut.total_ms)} 秒 · {len(cut.shots)} 镜 / {len(cut.groups)} 组 · 锁定 {len(cut.locks)} 镜 · 阻断 {len(cut.blocked_groups)} 组 · 待补 {len(cut.missing)} 项"


def _handle(args: argparse.Namespace) -> int:
    book = _load(args.input)
    cmd = args.action
    cut = book.current
    if cmd == "sheet":
        s = _sheet(book, args)
        print("已另存修订表，尚未采用：", write_contract_atomic(args.output, s))
    elif cmd == "preview":
        sheet = DirectorSheet.model_validate(read_json_object(args.sheet))
        candidate = preview_revision(book, sheet)
        if args.markdown:
            print("预览报告：", write_text_atomic(args.output, preview_markdown(candidate)))
        else:
            print("预览回执：", write_contract_atomic(args.output, candidate.record))
        print("仅预览，不改原版。", candidate.record.head)
        if candidate.impact.conflicts:
            print("不可采用：", candidate.impact.conflicts[0])
            return 2
    elif cmd == "apply":
        record = Revision.model_validate(read_json_object(args.preview))
        if (
            args.sheet
            and DirectorSheet.model_validate(read_json_object(args.sheet)) != record.sheet
        ):
            raise ValueError("修订表与已预览版本不同")
        revised = apply_revision(
            book, record.sheet, expected_result=record.head, strict=args.strict
        )
        if revised.history[-1] != record:
            raise ValueError("预览回执与重放不一致，未写入")
        changed = bool(
            set(revised.current.required_files) - set(cut.required_files)
            or set(revised.current.overrides) - set(cut.overrides)
        )
        note = _check(revised.current, args, updated=changed)
        print("已另存：", write_contract_atomic(args.output, revised), _summary(revised), note)
    elif cmd == "check":
        if args.base:
            book.verify_base(_produce(args.base))
        if args.head and args.head != book.head:
            raise ValueError("当前版本不是指定的历史摘要")
        print("版本重放一致", _summary(book), _check(cut, args), book.head)
    elif cmd == "diff":
        result = diff_markdown(book, args.start, book.revision if args.end is None else args.end)
        print("版本对照：", write_text_atomic(args.output, result))
    elif cmd == "report":
        print("导演本报告：", write_text_atomic(args.output, director_markdown(book)))
    elif cmd == "map":
        if args.output.suffix.lower() != ".svg":
            raise ValueError("开场图须使用 .svg 后缀")
        print("开场调度图：", write_text_atomic(args.output, director_svg(cut.group(args.group))))
    elif cmd == "export":
        summary = _check(cut, args)
        doc = _json(director_payload(book, args.group))
        print("单组导演交接：", write_text_atomic(args.output, doc), summary)
    else:
        print(
            _json(
                {
                    "revision": book.revision,
                    "head": book.head,
                    "base_digest": book.base_digest,
                    "locked": cut.locks,
                    "history": [
                        {
                            "version": i,
                            "head": r.head,
                            "reason": r.sheet.reason,
                            "impact": r.impact.model_dump(mode="json"),
                        }
                        for i, r in enumerate(book.history, 2)
                    ],
                }
            ),
            end="",
        )
    return 0


def add_director_commands(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="action", required=True)
    sheet = commands.add_parser("sheet", help="从当前版本起草一份修订表，复杂批次可继续编辑 JSON")
    sheet.add_argument("--reason", required=True, help="本次修订理由")
    sheet.add_argument("--shot", type=int, help="修改摄影镜 C 号")
    sheet.add_argument("--size", choices=get_args(Size))
    sheet.add_argument("--angle", choices=get_args(Angle))
    sheet.add_argument("--movement", choices=get_args(Move))
    sheet.add_argument("--duration-ms", type=int)
    sheet.add_argument(
        "--subject",
        choices=["person", "reaction", "speaker", "listener", "pair", "prop", "environment"],
    )
    sheet.add_argument("--name", help="调度中的人物规范名或本镜明确道具原词")
    sheet.add_argument(
        "--camera", nargs=3, type=int, metavar=("C", "X", "Y"), help="指定镜头机位起点"
    )
    sheet.add_argument(
        "--camera-end", nargs=2, type=int, metavar=("X", "Y"), help="指定同一机位的运动终点"
    )
    sheet.add_argument(
        "--actor-start",
        action="append",
        default=[],
        nargs=4,
        metavar=("SCENE", "NAME", "X", "Y"),
        help="人物本场初始位置，可重复",
    )
    sheet.add_argument("--lock", action="append", type=int, default=[], help="锁定 C 镜，可重复")
    sheet.add_argument(
        "--unlock", action="append", type=int, default=[], help="单独解除 C 镜锁，可重复"
    )
    sheet.add_argument("--restore", type=int, help="恢复指定历史内容，保留当前锁")
    sheet.add_argument("--group", type=int, help="替换媒体所在组")
    sheet.add_argument("--for-shot", type=int, help="仅替换组内指定 C 镜，默认全组")
    sheet.add_argument("--card", help="原参考卡 ID")
    sheet.add_argument("--kind", choices=["image", "audio"])
    sheet.add_argument("--file", help="相对于显式根目录的图片或 PCM WAV")
    sheet.add_argument("--clear", action="store_true", help="清除该范围显式替换，恢复继承")
    preview = commands.add_parser("preview", help="计算影响并输出可重放回执，冲突返回 2")
    preview.add_argument("--sheet", type=Path, required=True)
    preview.add_argument("--markdown", action="store_true", help="改为输出可读报告，不能用于 apply")
    apply = commands.add_parser("apply", help="核对预览，拒绝冲突，追加一版并另存")
    apply.add_argument("--preview", type=Path, required=True, help="已查看的 JSON 预览回执")
    apply.add_argument("--sheet", type=Path, help="可选，另核对原修订表没有变化")
    check = commands.add_parser("check", help="重放全部修订，可选验证外部原生产计划或当前头摘要")
    check.add_argument("--base", type=Path)
    check.add_argument("--head")
    report = commands.add_parser("report", help="列出版本历史、当前镜头及逐组参考")
    history = commands.add_parser("history", help="只读输出历史摘要 JSON")
    diff = commands.add_parser("diff", help="比较同一修订链任意两版，输出 Markdown")
    diff.add_argument("--from", dest="start", type=int, required=True)
    diff.add_argument("--to", dest="end", type=int)
    diagram = commands.add_parser("map", help="另存指定组的导演版开场站位 SVG")
    export = commands.add_parser("export", help="另存单组当前有效的导演交接 JSON")
    for sub in (diagram, export):
        sub.add_argument("--group", type=int, required=True)
    for sub in (apply, check, export):
        sub.add_argument("--strict", action="store_true", help="要求整份有效计划无阻断")
        sub.add_argument(
            "--require-media", action="store_true", help="要求整份计划、媒体记录和本地文件全部通过"
        )
    for sub in (sheet, apply, check, export):
        sub.add_argument("--media-root", type=Path, help="显式本地媒体目录")
    for sub in (sheet, preview, apply, check, report, history, diff, diagram, export):
        sub.add_argument("input", type=Path, help="原 3E 计划（V1）或已保存的导演本")
        if sub not in (check, history):
            sub.add_argument("-o", "--output", type=Path, required=True)
        sub.set_defaults(handler=_handle)
