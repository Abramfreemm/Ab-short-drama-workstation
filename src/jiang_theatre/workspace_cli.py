"""Local command-line access to the explicit SQLite workspace."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from jiang_theatre.director import DirectorBook, DirectorSheet
from jiang_theatre.grading_cli import json_text
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.storage import ProjectLibrary, TaskAttempt, WorkspaceStore
from jiang_theatre.storage.legacy import migrate_browser_backup
from jiang_theatre.workbench import ChangePreview
from jiang_theatre.workbench.report import review_markdown
from jiang_theatre.workbench.sqlite import SqliteWorkbench
from jiang_theatre.workbench.tasks import run_media_check_task
from jiang_theatre.workbench_cli import confirm_review


def _import_projects(store: WorkspaceStore, source: Path) -> None:
    payload = read_json_object(source)
    browser = payload.get("kind") != "jiang-theatre-projects"
    incoming = (
        migrate_browser_backup(payload) if browser else ProjectLibrary.model_validate(payload)
    )
    store.import_library(incoming)
    print(f"已导入 {len(incoming.projects)} 个项目，当前项目：{incoming.active_id}")
    if browser:
        print(
            "旧版仅迁移剧本、标题、备注、置顶和支持的参数；"
            "未导入网关配置、缓存、资产和任务。请保留原备份。"
        )


def _run(args: argparse.Namespace) -> int:
    if args.action == "create":
        store = WorkspaceStore.create(args.database, journal_mode=args.journal_mode)
        print(f"已创建空工作区：{store.path}")
    elif args.action == "migrate":
        result = WorkspaceStore.migrate(args.database, backup=args.backup)
        if result.previous_version == result.current_version:
            print(f"工作区结构已是最新版本：{result.current_version}")
        else:
            print(f"已升级工作区结构：V{result.previous_version} → V{result.current_version}")
            print(f"迁移前备份：{result.backup}")
        return 0
    elif args.action == "restore":
        restored = WorkspaceStore.restore(args.backup, args.output)
        print(f"已恢复为新工作区：{restored.path}")
        print(f"实例：{restored.info().instance_id}")
        return 0
    else:
        store = WorkspaceStore(args.database)
    if args.action == "info":
        info = store.info()
        print(f"工作区：{store.path}")
        print(f"实例：{info.instance_id}")
        print(f"项目：{info.project_count}")
        print(f"导演本：{info.book_count}")
        print(f"日志模式：{info.journal_mode}")
        print(f"结构版本：{info.schema_version}")
        print(f"单镜投影：{info.projection_count}")
        print(f"任务：{info.task_count}")
        print(f"数据文件：{info.file_bytes} 字节")
    elif args.action == "import":
        _import_projects(store, args.source)
    elif args.action == "list":
        projects = store.projects()
        if not projects:
            print("工作区尚无项目")
        else:
            active = store.export_library().active_id
            for project in projects:
                mark = "*" if project.id == active else " "
                pin = "[置顶] " if project.pinned else ""
                print(f"{mark} {project.id}  {pin}{project.title}")
    elif args.action == "import-book":
        book = DirectorBook.model_validate(read_json_object(args.book))
        summary = store.add_book(book, project_id=args.project)
        print(f"已导入导演本：{summary.book_id}")
        print(f"版本：V{summary.revision}，摘要：{summary.head}")
    elif args.action == "books":
        rows = store.books(project_id=args.project)
        if not rows:
            print("没有导演本")
        for summary in rows:
            owner = summary.project_id if summary.project_id else "未关联"
            print(f"{summary.book_id}  V{summary.revision}  {summary.head[:12]}  项目 {owner}")
    elif args.action == "export":
        library = store.export_library(project_id=args.id)
        print(f"已导出：{write_contract_atomic(args.output, library)}")
    elif args.action == "export-book":
        book = store.book(args.book)
        print(f"已导出：{write_contract_atomic(args.output, book)}")
    elif args.action == "verify":
        store.verify()
        info = store.info()
        print(f"核验通过：{info.project_count} 个项目，{info.book_count} 本导演本")
    elif args.action == "backup":
        destination = store.backup(args.output)
        print(f"已备份工作区：{destination}")
        print("备份只含项目输入、导演版本与工作区记录；不包含外部媒体文件。")
    return 0


def _handle(args: argparse.Namespace) -> int:
    return _run(args)


def _workbench(args: argparse.Namespace) -> int:
    store = WorkspaceStore(args.database)
    action = args.wb_action
    if action == "index":
        if args.clear and args.force:
            raise ValueError("--clear 与 --force 不能同时使用")
        w = SqliteWorkbench(store, args.project_id, args.book_id)
        if args.clear:
            print(json_text({"cleared": w.clear_index()}), end="")
        else:
            print(json_text(asdict(w.build_index(force=args.force))), end="")
        return 0
    if action == "shot":
        w = SqliteWorkbench(store, args.project_id, args.book_id)
        shot = w.shot(args.shot)
        print(json_text(shot.model_dump(mode="json", exclude_none=True)), end="")
        return 0
    if action == "preview":
        w = SqliteWorkbench(store, args.project_id, args.book_id)
        sheet = DirectorSheet.model_validate(read_json_object(args.sheet))
        review = w.preview(sheet)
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
    w = SqliteWorkbench(store, args.project_id, args.book_id, confirm=confirm_review)
    if action == "apply":
        review = ChangePreview.model_validate(read_json_object(args.preview))
        receipt = w.apply(review, operation_id=args.operation_id)
        print(json_text(receipt.model_dump(mode="json", exclude_none=True)), end="")
        return 0
    old = w.operation(args.operation_id)
    if old is None:
        print("未找到该操作编号的已提交回执", file=sys.stderr)
        return 2
    print(json_text(old.model_dump(mode="json", exclude_none=True)), end="")
    return 0


def _attempt_view(attempt: TaskAttempt) -> dict[str, object]:
    data = asdict(attempt)
    data.pop("worker_token", None)
    return data


def _task(args: argparse.Namespace) -> int:
    store = WorkspaceStore(args.database)
    action = args.task_action
    if action == "create":
        task = store.create_task(args.project_id, args.book_id, task_type=args.task_type)
        print(json_text(asdict(task)), end="")
        return 0
    if action == "list":
        tasks = store.tasks(project_id=args.project_id, status=args.status)
        print(json_text({"tasks": [asdict(task) for task in tasks]}), end="")
        return 0
    if action == "show":
        task = store.task(args.task_id)
        attempts = store.task_attempts(args.task_id)
        print(
            json_text({"task": asdict(task), "attempts": [_attempt_view(a) for a in attempts]}),
            end="",
        )
        return 0
    if action == "result":
        raw = store.task_result(args.task_id, args.attempt)
        if raw is None:
            print("未找到任务结果", file=sys.stderr)
            return 2
        print(json_text(json.loads(raw)), end="")
        return 0
    if action == "run":
        task = run_media_check_task(store, args.task_id, args.media_root, lease_ms=args.lease_ms)
        raw = store.task_result(args.task_id, task.attempt)
        payload: dict[str, object] = {
            "task": asdict(task),
            "result": json.loads(raw) if raw is not None else None,
        }
        print(json_text(payload), end="")
        return 0 if task.status == "succeeded" else 2
    if action == "cancel":
        print(json_text(asdict(store.cancel_task(args.task_id))), end="")
        return 0
    if action == "retry":
        print(json_text(asdict(store.retry_task(args.task_id))), end="")
        return 0
    raise ValueError("未知任务操作")


def add_workspace_commands(parser: argparse.ArgumentParser) -> None:
    cmds = parser.add_subparsers(dest="action", required=True)
    create = cmds.add_parser("create", help="新建一个空的 SQLite 工作区，拒绝覆盖已有文件")
    create.add_argument("database", type=Path)
    create.add_argument(
        "--journal-mode",
        choices=["auto", "wal", "delete"],
        default="auto",
        help="默认在已验证的 SQLite 3.51.3+ 使用 WAL，否则使用兼容的 DELETE",
    )

    info = cmds.add_parser("info", help="查看工作区身份、数量和运行模式")
    info.add_argument("database", type=Path)

    import_projects = cmds.add_parser("import", help="向空工作区导入项目库或受支持的旧备份")
    import_projects.add_argument("database", type=Path)
    import_projects.add_argument("source", type=Path)

    listing = cmds.add_parser("list", help="列出项目，星号表示当前项目")
    listing.add_argument("database", type=Path)

    import_book = cmds.add_parser("import-book", help="导入 3F 导演本；可关联同源项目")
    import_book.add_argument("database", type=Path)
    import_book.add_argument("book", type=Path)
    import_book.add_argument("--project", help="完整项目 ID；提供时核对原稿、参数和来源映射")

    books = cmds.add_parser("books", help="列出已导入的导演本")
    books.add_argument("database", type=Path)
    books.add_argument("--project", help="只看该项目的导演本")

    export = cmds.add_parser("export", help="导出工作区项目库 JSON，可只导出一个项目")
    export.add_argument("database", type=Path)
    export.add_argument("--id", help="完整项目 ID；省略导出全部项目")
    export.add_argument("-o", "--output", required=True, type=Path)

    export_book = cmds.add_parser("export-book", help="重建并导出 3F 导演本 JSON")
    export_book.add_argument("database", type=Path)
    export_book.add_argument("--book", required=True, help="完整导演本 ID")
    export_book.add_argument("-o", "--output", required=True, type=Path)

    verify = cmds.add_parser("verify", help="核对完整性、外键、项目和导演历史重放")
    verify.add_argument("database", type=Path)

    backup = cmds.add_parser("backup", help="生成单文件一致的 SQLite 备份")
    backup.add_argument("database", type=Path)
    backup.add_argument("-o", "--output", required=True, type=Path)

    restore = cmds.add_parser("restore", help="把备份恢复成新的工作区，不覆盖原库")
    restore.add_argument("backup", type=Path)
    restore.add_argument("-o", "--output", required=True, type=Path)

    migrate = cmds.add_parser("migrate", help="把旧结构工作区升级到当前结构，先保存备份")
    migrate.add_argument("database", type=Path)
    migrate.add_argument("--backup", type=Path, help="可选：迁移前备份路径，默认同目录新文件")

    workbench = cmds.add_parser("workbench", help="SQLite 工作区的单镜查询、预览和确认提交")
    wcmd = workbench.add_subparsers(dest="wb_action", required=True)
    shot = wcmd.add_parser("shot", help="只读查询当前版本的一个摄影镜")
    shot.add_argument("--shot", required=True, type=int)
    preview = wcmd.add_parser("preview", help="预览单镜修订或恢复，不改正式导演本")
    preview.add_argument("--sheet", type=Path, required=True)
    preview.add_argument("--markdown", action="store_true", help="终端显示中文差异")
    preview.add_argument("-o", "--output", type=Path, help="可选：另存审阅稿")
    apply = wcmd.add_parser("apply", help="终端确认并重新检查版本、锁与影响，追加导演本")
    apply.add_argument("--preview", type=Path, required=True)
    apply.add_argument("--operation-id", required=True, help="本次操作唯一编号，重试须沿用")
    receipt = wcmd.add_parser("receipt", help="按操作编号查询已提交的幂等回执")
    receipt.add_argument("--operation-id", required=True)
    index = wcmd.add_parser("index", help="构建、检查或清除可重建的单镜投影")
    index.add_argument("--clear", action="store_true", help="清除该导演本的全部投影")
    index.add_argument("--force", action="store_true", help="即使当前投影完整也重建")
    for sub in (shot, preview, apply, receipt, index):
        sub.add_argument("--project-id", required=True, help="完整项目 ID")
        sub.add_argument("--book-id", required=True, help="完整导演本 ID")
        sub.add_argument("database", type=Path)
        sub.set_defaults(handler=_workbench)

    task = cmds.add_parser("task", help="离线任务：媒体清单校验、租约、取消、重试与结果")
    tcmd = task.add_subparsers(dest="task_action", required=True)
    tcreate = tcmd.add_parser("create", help="为已关联导演本创建一个排队任务")
    tcreate.add_argument("--project-id", required=True, help="完整项目 ID")
    tcreate.add_argument("--book-id", required=True, help="完整导演本 ID")
    tcreate.add_argument("--type", dest="task_type", choices=["media-check"], default="media-check")
    tlist = tcmd.add_parser("list", help="列出任务")
    tlist.add_argument("--project-id", help="只看该项目的任务")
    tlist.add_argument(
        "--status",
        choices=["queued", "running", "succeeded", "failed", "cancelled"],
    )
    tshow = tcmd.add_parser("show", help="查看一个任务和它的尝试记录")
    tshow.add_argument("--task-id", required=True)
    trun = tcmd.add_parser("run", help="领取并执行一个媒体清单校验任务")
    trun.add_argument("--task-id", required=True)
    trun.add_argument("--media-root", type=Path, required=True, help="显式本地媒体根目录")
    trun.add_argument("--lease-ms", type=int, default=60000, help="执行租约毫秒数")
    tresult = tcmd.add_parser("result", help="输出任务最近一次或指定尝试的结果")
    tresult.add_argument("--task-id", required=True)
    tresult.add_argument("--attempt", type=int)
    tcancel = tcmd.add_parser("cancel", help="取消排队或运行中的任务")
    tcancel.add_argument("--task-id", required=True)
    tretry = tcmd.add_parser("retry", help="把失败或已取消的任务重新排队，保留旧尝试结果")
    tretry.add_argument("--task-id", required=True)
    for sub in (tcreate, tlist, tshow, trun, tresult, tcancel, tretry):
        sub.add_argument("database", type=Path)
        sub.set_defaults(handler=_task)

    for sub in (
        create,
        info,
        import_projects,
        listing,
        import_book,
        books,
        export,
        export_book,
        verify,
        backup,
        migrate,
    ):
        sub.set_defaults(handler=_handle)
    restore.set_defaults(handler=_handle)
