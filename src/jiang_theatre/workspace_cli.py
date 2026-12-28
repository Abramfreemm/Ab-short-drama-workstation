"""Local command-line access to the explicit SQLite workspace."""

from __future__ import annotations

import argparse
from pathlib import Path

from jiang_theatre.director import DirectorBook
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.storage import ProjectLibrary, WorkspaceStore
from jiang_theatre.storage.legacy import migrate_browser_backup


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
    ):
        sub.set_defaults(handler=_handle)
    restore.set_defaults(handler=_handle)
