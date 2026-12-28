"""Local SQLite workspace: current project inputs and append-only director journals.

The database is an explicit file controlled by one local user. It is not a service,
a cache of the JSON project library, or a hidden second source of truth.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Self

from jiang_theatre.director import DirectorBook
from jiang_theatre.provenance import digest
from jiang_theatre.security import local_directory, local_stat, parse_json
from jiang_theatre.storage.models import Project, ProjectLibrary

APPLICATION_ID = int.from_bytes(b"JTDB", "big")
SCHEMA_VERSION = 1
JournalMode = Literal["auto", "wal", "delete"]
_MIN_SQLITE = (3, 37, 0)
_WAL_SQLITE = (3, 51, 3)
_BUSY_MS = 3000

_MIGRATION_1 = (
    """CREATE TABLE schema_migrations (
        version INTEGER PRIMARY KEY CHECK(version >= 1),
        checksum TEXT NOT NULL CHECK(length(checksum) = 64)
    ) STRICT""",
    """CREATE TABLE project_inputs (
        input_id TEXT PRIMARY KEY CHECK(length(input_id) = 64
            AND input_id NOT GLOB '*[^0-9a-f]*'),
        payload TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE projects (
        project_id TEXT PRIMARY KEY CHECK(length(project_id) = 32
            AND project_id NOT GLOB '*[^0-9a-f]*'),
        ordinal INTEGER NOT NULL UNIQUE CHECK(ordinal >= 0),
        input_id TEXT NOT NULL REFERENCES project_inputs(input_id),
        title TEXT NOT NULL,
        notes TEXT NOT NULL,
        pinned INTEGER NOT NULL CHECK(pinned IN (0, 1)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE workspace (
        singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
        instance_id TEXT NOT NULL CHECK(length(instance_id) = 32
            AND instance_id NOT GLOB '*[^0-9a-f]*'),
        active_project TEXT REFERENCES projects(project_id)
    ) STRICT""",
    """CREATE TABLE director_books (
        book_id TEXT PRIMARY KEY CHECK(length(book_id) = 64
            AND book_id NOT GLOB '*[^0-9a-f]*'),
        project_id TEXT REFERENCES projects(project_id),
        input_id TEXT REFERENCES project_inputs(input_id),
        base TEXT NOT NULL,
        base_digest TEXT NOT NULL CHECK(length(base_digest) = 64
            AND base_digest NOT GLOB '*[^0-9a-f]*'),
        rules_version TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision >= 1),
        head TEXT NOT NULL CHECK(length(head) = 64 AND head NOT GLOB '*[^0-9a-f]*'),
        CHECK((project_id IS NULL AND input_id IS NULL)
            OR (project_id IS NOT NULL AND input_id IS NOT NULL)),
        FOREIGN KEY(book_id, revision, head)
            REFERENCES director_versions(book_id, revision, head)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT""",
    """CREATE TABLE director_versions (
        book_id TEXT NOT NULL REFERENCES director_books(book_id),
        revision INTEGER NOT NULL CHECK(revision >= 1),
        head TEXT NOT NULL CHECK(length(head) = 64 AND head NOT GLOB '*[^0-9a-f]*'),
        parent_head TEXT CHECK(parent_head IS NULL OR (length(parent_head) = 64
            AND parent_head NOT GLOB '*[^0-9a-f]*')),
        record TEXT,
        PRIMARY KEY(book_id, revision),
        UNIQUE(book_id, head),
        UNIQUE(book_id, revision, head),
        FOREIGN KEY(book_id, parent_head)
            REFERENCES director_versions(book_id, head),
        CHECK((revision = 1 AND parent_head IS NULL AND record IS NULL)
            OR (revision > 1 AND parent_head IS NOT NULL AND record IS NOT NULL))
    ) STRICT""",
    """CREATE TRIGGER project_inputs_immutable_update
        BEFORE UPDATE ON project_inputs
        BEGIN SELECT RAISE(ABORT, '工作区输入版本不可改写'); END""",
    """CREATE TRIGGER project_inputs_immutable_delete
        BEFORE DELETE ON project_inputs
        BEGIN SELECT RAISE(ABORT, '工作区输入版本不可删除'); END""",
    """CREATE TRIGGER director_versions_immutable_update
        BEFORE UPDATE ON director_versions
        BEGIN SELECT RAISE(ABORT, '导演版本记录不可改写'); END""",
    """CREATE TRIGGER director_versions_immutable_delete
        BEFORE DELETE ON director_versions
        BEGIN SELECT RAISE(ABORT, '导演版本记录不可删除'); END""",
)


@dataclass(frozen=True, slots=True)
class _Migration:
    version: int
    statements: tuple[str, ...]

    @property
    def checksum(self) -> str:
        return digest("\n".join(self.statements))


_MIGRATIONS = (_Migration(SCHEMA_VERSION, _MIGRATION_1),)


@dataclass(frozen=True, slots=True)
class WorkspaceInfo:
    instance_id: str
    project_count: int
    book_count: int
    journal_mode: str
    schema_version: int


@dataclass(frozen=True, slots=True)
class BookSummary:
    book_id: str
    project_id: str | None
    revision: int
    head: str


def _is_hex(value: object, length: int) -> bool:
    return (
        isinstance(value, str)
        and len(value) == length
        and all(char in "0123456789abcdef" for char in value)
    )


def _canonical(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _dump_model(model: Any) -> str:
    return _canonical(model.model_dump(mode="json", exclude_none=True))


def _input_parts(project: Project) -> dict[str, object]:
    return {
        "script": project.script,
        "source_map": (
            project.source_map.model_dump(mode="json", exclude_none=True)
            if project.source_map is not None
            else None
        ),
        "options": project.options.model_dump(mode="json"),
    }


def _input_payload(project: Project) -> str:
    return _canonical(_input_parts(project))


def _input_id(payload: str) -> str:
    return digest("workspace-input/1.0\n" + payload)


def _book_id(base_digest: str, project_id: str | None, rules_version: str) -> str:
    return digest(
        "workspace-book/1.0\n"
        + (project_id if project_id is not None else "-")
        + "\n"
        + base_digest
        + "\n"
        + rules_version
    )


def _sidecars(path: Path) -> tuple[Path, ...]:
    return tuple(path.with_name(path.name + suffix) for suffix in ("-wal", "-shm", "-journal"))


def _validate_path_shape(raw: Path) -> Path:
    if (
        not raw.name
        or raw.name in {".", ".."}
        or ".." in raw.parts
        or str(raw).startswith(("\\\\", "//"))
        or "\0" in str(raw)
    ):
        raise ValueError("数据库路径须为不含上级目录的本地文件")
    if raw.name.lower().endswith(("-wal", "-shm", "-journal")):
        raise ValueError("不能把数据库伴随文件当作工作区")
    return raw.absolute()


def _ensure_parent(parent: Path) -> Path:
    if str(parent).startswith(("\\\\", "//")) or "\0" in str(parent):
        raise ValueError("工作区须位于本地目录")
    existing = parent
    missing: list[Path] = []
    while True:
        try:
            existing.lstat()
            break
        except FileNotFoundError:
            if existing.parent == existing:
                raise ValueError("无法创建工作区父目录") from None
            missing.append(existing)
            existing = existing.parent
    local_directory(existing)
    for folder in reversed(missing):
        with suppress(FileExistsError):
            folder.mkdir()
        local_directory(folder)
    return local_directory(parent)


def _existing_path(path: str | Path) -> Path:
    absolute = _validate_path_shape(Path(path))
    local_directory(absolute.parent)
    try:
        local_stat(absolute, directory=False)
    except FileNotFoundError:
        raise ValueError("工作区数据库不存在") from None
    for sidecar in _sidecars(absolute):
        try:
            local_stat(sidecar, directory=False)
        except FileNotFoundError:
            continue
    return absolute


def _new_path(path: str | Path) -> Path:
    absolute = _validate_path_shape(Path(path))
    _ensure_parent(absolute.parent)
    for candidate in (absolute, *_sidecars(absolute)):
        try:
            candidate.lstat()
        except FileNotFoundError:
            continue
        if candidate == absolute:
            raise FileExistsError(f"工作区数据库已存在：{absolute}")
        raise ValueError("目标位置存在同名数据库伴随文件，请换用新路径")
    return absolute


def _runtime_check() -> None:
    if sqlite3.sqlite_version_info < _MIN_SQLITE:
        raise ValueError("当前 SQLite 运行库版本过低，需要 3.37 或以上；请升级 Python 运行环境")


def _open_raw(path: Path, mode: Literal["rw"]) -> sqlite3.Connection:
    db = sqlite3.connect(
        path.as_uri() + f"?mode={mode}",
        uri=True,
        isolation_level=None,
        timeout=_BUSY_MS / 1000,
    )
    db.row_factory = sqlite3.Row
    return db


def _configure_connection(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute(f"PRAGMA busy_timeout={_BUSY_MS}")
    if tuple(db.execute("PRAGMA foreign_keys").fetchone() or ()) != (1,):
        raise ValueError("工作区数据库无法启用外键约束")
    if tuple(db.execute("PRAGMA trusted_schema").fetchone() or ()) != (0,):
        raise ValueError("工作区数据库无法关闭不可信模式")


def _set_synchronous(db: sqlite3.Connection, mode: str) -> None:
    if mode == "wal":
        db.execute("PRAGMA synchronous=FULL")
        expected = 2
    elif mode == "delete":
        db.execute("PRAGMA synchronous=EXTRA")
        expected = 3
    else:
        raise ValueError("工作区数据库使用了不支持的日志模式")
    if (db.execute("PRAGMA synchronous").fetchone() or (None,))[0] != expected:
        raise ValueError("工作区数据库无法确认同步级别")


def _new_journal_mode(choice: JournalMode) -> str:
    if choice not in ("auto", "wal", "delete"):
        raise ValueError("日志模式只支持 auto、wal 或 delete")
    if choice == "auto":
        return "wal" if sqlite3.sqlite_version_info >= _WAL_SQLITE else "delete"
    if choice == "wal" and sqlite3.sqlite_version_info < _WAL_SQLITE:
        raise ValueError(
            "当前 SQLite 运行库不满足已验证的 WAL 并发要求，请使用 delete 兼容模式或升级运行时"
        )
    return choice


def _configure_new_journal(db: sqlite3.Connection, choice: JournalMode) -> None:
    mode = _new_journal_mode(choice)
    actual = (db.execute(f"PRAGMA journal_mode={mode}").fetchone() or (None,))[0]
    if actual != mode:
        raise ValueError("工作区数据库无法启用所选的日志模式")
    _set_synchronous(db, mode)


def _validate_existing_journal(db: sqlite3.Connection) -> None:
    mode = (db.execute("PRAGMA journal_mode").fetchone() or (None,))[0]
    if mode == "wal":
        if sqlite3.sqlite_version_info < _WAL_SQLITE:
            raise ValueError(
                "此工作区使用 WAL，请换用已验证的 SQLite 3.51.3 或以上运行时；不要自行切换日志模式"
            )
        _set_synchronous(db, "wal")
    elif mode == "delete":
        _set_synchronous(db, "delete")
    else:
        raise ValueError("工作区数据库使用了不支持的日志模式")


def _validate_schema(db: sqlite3.Connection) -> None:
    try:
        application = (db.execute("PRAGMA application_id").fetchone() or (None,))[0]
        version = (db.execute("PRAGMA user_version").fetchone() or (None,))[0]
        rows = db.execute(
            "SELECT version, checksum FROM schema_migrations ORDER BY version"
        ).fetchall()
        workspace = db.execute("SELECT instance_id FROM workspace WHERE singleton=1").fetchone()
    except sqlite3.Error:
        raise ValueError("不是匠之剧场工作区数据库，或数据库结构不完整") from None
    if application != APPLICATION_ID:
        raise ValueError("不是匠之剧场工作区数据库")
    if not isinstance(version, int) or version < 1:
        raise ValueError("工作区数据库结构版本无效")
    if version > SCHEMA_VERSION:
        raise ValueError("工作区数据库由更新版本创建，请升级程序后再打开")
    if version != SCHEMA_VERSION:
        raise ValueError("工作区数据库结构版本与程序不一致，尚未提供自动升级")
    expected = [(migration.version, migration.checksum) for migration in _MIGRATIONS]
    actual = [(row[0], row[1]) for row in rows]
    if actual != expected:
        raise ValueError("工作区数据库迁移记录缺失或被改写")
    if workspace is None or not _is_hex(workspace[0], 32):
        raise ValueError("工作区实例标识缺失或损坏")


def _create_schema(db: sqlite3.Connection, instance_id: str) -> None:
    with _write(db):
        for migration in _MIGRATIONS:
            for statement in migration.statements:
                db.execute(statement)
            db.execute(
                "INSERT INTO schema_migrations(version, checksum) VALUES(?, ?)",
                (migration.version, migration.checksum),
            )
        db.execute(
            "INSERT INTO workspace(singleton, instance_id, active_project) VALUES(1, ?, NULL)",
            (instance_id,),
        )
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


@contextmanager
def _write(db: sqlite3.Connection) -> Iterator[None]:
    try:
        db.execute("BEGIN IMMEDIATE")
        yield
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


@contextmanager
def _read(db: sqlite3.Connection) -> Iterator[None]:
    db.execute("BEGIN")
    try:
        yield
    finally:
        if db.in_transaction:
            db.execute("ROLLBACK")


def _database_error(error: sqlite3.Error) -> str:
    message = str(error).lower()
    if isinstance(error, sqlite3.IntegrityError):
        return "工作区数据库约束不匹配，操作已取消"
    if isinstance(error, sqlite3.OperationalError) and ("locked" in message or "busy" in message):
        return "工作区正在写入或暂时忙碌，请稍后重试"
    if isinstance(error, sqlite3.DatabaseError) and any(
        token in message for token in ("not a database", "malformed", "corrupt")
    ):
        return "工作区数据库文件损坏或不是有效数据库"
    return "工作区数据库操作失败"


def _project_from_row(row: sqlite3.Row) -> Project:
    payload = row["payload"]
    if not isinstance(payload, str):
        raise ValueError("项目输入记录损坏")
    data = parse_json(payload)
    if not isinstance(data, dict) or set(data) != {"script", "source_map", "options"}:
        raise ValueError("项目输入记录字段不完整")
    source_map = data["source_map"]
    options = data["options"]
    if source_map is not None and not isinstance(source_map, dict):
        raise ValueError("项目来源映射记录无效")
    if not isinstance(options, dict):
        raise ValueError("项目参数记录无效")
    script = data["script"]
    if not isinstance(script, str):
        raise ValueError("项目原稿记录无效")
    project = Project.model_validate(
        {
            "id": row["project_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "title": row["title"],
            "script": script,
            "source_map": source_map,
            "notes": row["notes"],
            "pinned": bool(row["pinned"]),
            "options": options,
        }
    )
    if row["input_id"] != _input_id(payload) or _input_payload(project) != payload:
        raise ValueError("项目输入摘要与内容不一致")
    if project.id != row["project_id"]:
        raise ValueError("项目身份记录不一致")
    return project


_PROJECT_SELECT = """SELECT p.project_id, p.ordinal, p.title, p.notes, p.pinned,
    p.created_at, p.updated_at, i.input_id, i.payload
    FROM projects p JOIN project_inputs i ON i.input_id = p.input_id"""


def _load_projects(db: sqlite3.Connection) -> tuple[Project, ...]:
    rows = db.execute(_PROJECT_SELECT + " ORDER BY p.ordinal").fetchall()
    if [row["ordinal"] for row in rows] != list(range(len(rows))):
        raise ValueError("项目顺序记录损坏")
    return tuple(_project_from_row(row) for row in rows)


def _active_project(db: sqlite3.Connection) -> str | None:
    row = db.execute("SELECT active_project FROM workspace WHERE singleton=1").fetchone()
    if row is None:
        raise ValueError("工作区身份记录缺失")
    value = row[0]
    if value is not None and not _is_hex(value, 32):
        raise ValueError("当前项目标识损坏")
    return value  # type: ignore[no-any-return]


def _load_project(db: sqlite3.Connection, project_id: str) -> Project:
    row = db.execute(_PROJECT_SELECT + " WHERE p.project_id = ?", (project_id,)).fetchone()
    if row is None:
        raise ValueError("找不到指定的项目 ID")
    return _project_from_row(row)


def _load_book(db: sqlite3.Connection, book_id: str) -> DirectorBook:
    row = db.execute("SELECT * FROM director_books WHERE book_id = ?", (book_id,)).fetchone()
    if row is None:
        raise ValueError("找不到指定的导演本")
    versions = db.execute(
        "SELECT revision, head, parent_head, record FROM director_versions"
        " WHERE book_id = ? ORDER BY revision",
        (book_id,),
    ).fetchall()
    revision = row["revision"]
    if (
        not isinstance(revision, int)
        or revision < 1
        or len(versions) != revision
        or versions[0]["revision"] != 1
        or versions[0]["head"] != row["base_digest"]
        or versions[0]["parent_head"] is not None
        or versions[0]["record"] is not None
    ):
        raise ValueError("导演本版本链与当前指针不一致")
    history: list[Any] = []
    previous = versions[0]["head"]
    for expected_revision, version in enumerate(versions[1:], 2):
        if (
            version["revision"] != expected_revision
            or version["parent_head"] != previous
            or not isinstance(version["record"], str)
        ):
            raise ValueError("导演本历史链断开或记录缺失")
        history.append(parse_json(version["record"]))
        previous = version["head"]
    if previous != row["head"]:
        raise ValueError("导演本当前摘要与版本链末端不一致")
    return DirectorBook.model_validate(
        {
            "kind": "jiang-theatre-director-book",
            "schema_version": "1.0",
            "rules_version": row["rules_version"],
            "base": parse_json(row["base"]),
            "base_digest": row["base_digest"],
            "history": history,
            "head": row["head"],
        }
    )


def _verify_book_for_project(book: DirectorBook, project: Project) -> None:
    beats = book.base.blocking.camera.timing.beats
    if beats.source_sha256 != digest(project.script) or beats.source_lines != (
        project.script.count("\n") + 1
    ):
        raise ValueError("导演本的原稿内容与关联项目不一致")
    if beats.options != project.options:
        raise ValueError("导演本的引擎参数与关联项目不一致")
    if beats.source_map != project.source_map:
        raise ValueError("导演本的来源映射与关联项目不一致")
    book.base.verify_source(project.script, source_map=project.source_map)


class WorkspaceStore:
    """Open a validated local SQLite workspace by explicit path. No ambient state."""

    def __init__(self, path: str | Path) -> None:
        _runtime_check()
        self.path = _existing_path(path)
        with self._connection():
            pass

    @classmethod
    def create(cls, path: str | Path, *, journal_mode: JournalMode = "auto") -> Self:
        _runtime_check()
        target = _new_path(path)
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        instance_id = secrets.token_hex(16)
        db: sqlite3.Connection | None = None
        try:
            db = _open_raw(target, "rw")
            _configure_connection(db)
            _create_schema(db, instance_id)
            _configure_new_journal(db, journal_mode)
            _validate_schema(db)
            db.close()
            db = None
            return cls(target)
        except sqlite3.Error as exc:
            if db is not None:
                db.close()
            for candidate in (target, *_sidecars(target)):
                candidate.unlink(missing_ok=True)
            raise ValueError(_database_error(exc)) from None
        except BaseException:
            if db is not None:
                db.close()
            for candidate in (target, *_sidecars(target)):
                candidate.unlink(missing_ok=True)
            raise

    def _connection(self) -> _Connection:
        return _Connection(self.path)

    def info(self) -> WorkspaceInfo:
        with self._connection() as db:
            with _read(db):
                instance = db.execute(
                    "SELECT instance_id FROM workspace WHERE singleton=1"
                ).fetchone()
                project_count = db.execute("SELECT COUNT(*) FROM projects").fetchone()
                book_count = db.execute("SELECT COUNT(*) FROM director_books").fetchone()
            mode = (db.execute("PRAGMA journal_mode").fetchone() or (None,))[0]
        if instance is None or project_count is None or book_count is None:
            raise ValueError("工作区记录损坏")
        return WorkspaceInfo(
            instance_id=instance[0],
            project_count=project_count[0],
            book_count=book_count[0],
            journal_mode=str(mode),
            schema_version=SCHEMA_VERSION,
        )

    def projects(self) -> tuple[Project, ...]:
        with self._connection() as db, _read(db):
            return _load_projects(db)

    def export_library(self, *, project_id: str | None = None) -> ProjectLibrary:
        with self._connection() as db, _read(db):
            projects = _load_projects(db)
            if not projects:
                raise ValueError("工作区尚无项目")
            active = _active_project(db)
            if project_id is None:
                if active is None:
                    raise ValueError("工作区当前项目缺失")
                return ProjectLibrary.of(projects, active)
            selected = next((p for p in projects if p.id == project_id), None)
            if selected is None:
                raise ValueError("找不到指定的项目 ID")
            return ProjectLibrary.of((selected,), project_id)

    def import_library(self, library: ProjectLibrary) -> ProjectLibrary:
        if not isinstance(library, ProjectLibrary):
            raise ValueError("需要项目库数据")
        incoming = ProjectLibrary.model_validate(library.model_dump(mode="python"))
        prepared: list[tuple[str, str, Project]] = []
        for project in incoming.projects:
            payload = _input_payload(project)
            prepared.append((_input_id(payload), payload, project))
        with self._connection() as db, _write(db):
            if db.execute("SELECT COUNT(*) FROM projects").fetchone()[0]:
                raise ValueError("工作区已有项目，不能重复导入；请使用新的工作区")
            for ordinal, (input_id, payload, project) in enumerate(prepared):
                existing = db.execute(
                    "SELECT payload FROM project_inputs WHERE input_id = ?", (input_id,)
                ).fetchone()
                if existing is not None:
                    if existing[0] != payload:
                        raise ValueError("项目输入摘要冲突")
                else:
                    db.execute(
                        "INSERT INTO project_inputs(input_id, payload) VALUES(?, ?)",
                        (input_id, payload),
                    )
                db.execute(
                    """INSERT INTO projects(project_id, ordinal, input_id, title, notes,
                            pinned, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        project.id,
                        ordinal,
                        input_id,
                        project.title,
                        project.notes,
                        int(project.pinned),
                        project.created_at.isoformat(),
                        project.updated_at.isoformat(),
                    ),
                )
            updated = db.execute(
                "UPDATE workspace SET active_project = ? WHERE singleton = 1",
                (incoming.active_id,),
            )
            if updated.rowcount != 1:
                raise ValueError("工作区身份记录缺失")
        return incoming

    def add_book(self, book: DirectorBook, *, project_id: str | None = None) -> BookSummary:
        if not isinstance(book, DirectorBook):
            raise ValueError("需要导演本数据")
        incoming = DirectorBook.model_validate(book.model_dump(mode="python"))
        bound_input: str | None = None
        if project_id is not None:
            if not isinstance(project_id, str) or not _is_hex(project_id, 32):
                raise ValueError("项目 ID 无效")
            with self._connection() as db, _read(db):
                project = _load_project(db, project_id)
                supplied = db.execute(
                    "SELECT input_id FROM projects WHERE project_id = ?", (project_id,)
                ).fetchone()
            if supplied is None:
                raise ValueError("找不到指定的项目 ID")
            bound_input = supplied[0]
            _verify_book_for_project(incoming, project)
        book_id = _book_id(incoming.base_digest, project_id, incoming.rules_version)
        base_payload = _dump_model(incoming.base)
        version_rows: list[tuple[int, str, str | None, str | None]] = [
            (1, incoming.base_digest, None, None)
        ]
        previous = incoming.base_digest
        for number, record in enumerate(incoming.history, 2):
            version_rows.append((number, record.head, previous, _dump_model(record)))
            previous = record.head
        with self._connection() as db, _write(db):
            if project_id is not None:
                current_input = db.execute(
                    "SELECT input_id FROM projects WHERE project_id = ?", (project_id,)
                ).fetchone()
                if current_input is None or current_input[0] != bound_input:
                    raise ValueError("关联项目的输入已改变，请重新核对导演本")
            exists = db.execute(
                "SELECT 1 FROM director_books WHERE book_id = ?", (book_id,)
            ).fetchone()
            if exists is not None:
                raise ValueError("该导演本已存在，不能覆盖或重复导入")
            db.execute(
                """INSERT INTO director_books(book_id, project_id, input_id, base,
                        base_digest, rules_version, revision, head)
                        VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    book_id,
                    project_id,
                    bound_input,
                    base_payload,
                    incoming.base_digest,
                    incoming.rules_version,
                    len(incoming.history) + 1,
                    incoming.head,
                ),
            )
            for number, head, parent, record_text in version_rows:
                db.execute(
                    """INSERT INTO director_versions(book_id, revision, head,
                            parent_head, record) VALUES(?, ?, ?, ?, ?)""",
                    (book_id, number, head, parent, record_text),
                )
        return BookSummary(
            book_id=book_id,
            project_id=project_id,
            revision=len(incoming.history) + 1,
            head=incoming.head,
        )

    def books(self, *, project_id: str | None = None) -> tuple[BookSummary, ...]:
        with self._connection() as db, _read(db):
            if project_id is not None:
                rows = db.execute(
                    """SELECT book_id, project_id, revision, head FROM director_books
                            WHERE project_id = ? ORDER BY book_id""",
                    (project_id,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT book_id, project_id, revision, head FROM director_books"
                    " ORDER BY book_id"
                ).fetchall()
        return tuple(
            BookSummary(
                book_id=row["book_id"],
                project_id=row["project_id"],
                revision=row["revision"],
                head=row["head"],
            )
            for row in rows
        )

    def book(self, book_id: str) -> DirectorBook:
        if not _is_hex(book_id, 64):
            raise ValueError("导演本 ID 无效")
        with self._connection() as db, _read(db):
            return _load_book(db, book_id)

    def verify(self) -> None:
        with self._connection() as db, _read(db):
            integrity = [tuple(row) for row in db.execute("PRAGMA integrity_check")]
            if integrity != [("ok",)]:
                raise ValueError("工作区数据库完整性检查未通过")
            if db.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError("工作区数据库外键检查未通过")
            projects = _load_projects(db)
            active = _active_project(db)
            if projects:
                if active is None or active not in {p.id for p in projects}:
                    raise ValueError("当前项目指向不存在")
                ProjectLibrary.of(projects, active)
            elif active is not None:
                raise ValueError("空工作区仍有当前项目")
            book_rows = db.execute(
                "SELECT book_id, project_id, input_id FROM director_books ORDER BY book_id"
            ).fetchall()
            for book_row in book_rows:
                book = _load_book(db, book_row["book_id"])
                if book_row["project_id"] is None:
                    if book_row["input_id"] is not None:
                        raise ValueError("未关联导演本不应绑定项目输入")
                    continue
                row = db.execute(
                    _PROJECT_SELECT + " WHERE i.input_id = ? AND p.project_id = ?",
                    (book_row["input_id"], book_row["project_id"]),
                ).fetchone()
                if row is None:
                    raise ValueError("导演本关联的项目或输入版本缺失")
                _verify_book_for_project(book, _project_from_row(row))

    def backup(self, destination: str | Path) -> Path:
        self.verify()
        requested = _validate_path_shape(Path(destination))
        if requested == self.path:
            raise ValueError("备份不能覆盖当前工作区数据库")
        target = _new_path(requested)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".jiang-workspace-", suffix=".tmp", dir=target.parent
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        target_db: sqlite3.Connection | None = None
        try:
            with self._connection() as source:
                target_db = _open_raw(temporary, "rw")
                source.backup(target_db, pages=64)
                mode = (target_db.execute("PRAGMA journal_mode=DELETE").fetchone() or (None,))[0]
                if mode != "delete":
                    raise ValueError("无法生成单文件一致的备份")
                target_db.close()
                target_db = None
            WorkspaceStore(temporary).verify()
            _publish(temporary, target)
            return target
        except BaseException:
            if target_db is not None:
                target_db.close()
            _cleanup(temporary)
            raise

    @classmethod
    def restore(cls, backup: str | Path, destination: str | Path) -> Self:
        source_store = cls(backup)
        source_store.verify()
        requested = _validate_path_shape(Path(destination))
        if requested == source_store.path:
            raise ValueError("恢复目标不能是备份本身")
        target = _new_path(requested)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".jiang-workspace-", suffix=".tmp", dir=target.parent
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        target_db: sqlite3.Connection | None = None
        try:
            with source_store._connection() as source:
                target_db = _open_raw(temporary, "rw")
                source.backup(target_db, pages=64)
                _configure_connection(target_db)
                with _write(target_db):
                    updated = target_db.execute(
                        "UPDATE workspace SET instance_id = ? WHERE singleton = 1",
                        (secrets.token_hex(16),),
                    )
                    if updated.rowcount != 1:
                        raise ValueError("备份中缺少工作区身份")
                mode = (target_db.execute("PRAGMA journal_mode=DELETE").fetchone() or (None,))[0]
                if mode != "delete":
                    raise ValueError("无法生成单文件一致的工作区快照")
                target_db.close()
                target_db = None
            restored = cls(temporary)
            restored.verify()
            _publish(temporary, target)
            return cls(target)
        except BaseException:
            if target_db is not None:
                target_db.close()
            _cleanup(temporary)
            raise


class _Connection:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.db: sqlite3.Connection | None = None

    def __enter__(self) -> sqlite3.Connection:
        try:
            _runtime_check()
            _existing_path(self.path)
            db = _open_raw(self.path, "rw")
            try:
                _configure_connection(db)
                _validate_schema(db)
                _validate_existing_journal(db)
            except BaseException:
                db.close()
                raise
            self.db = db
            return db
        except sqlite3.Error as exc:
            raise ValueError(_database_error(exc)) from None

    def __exit__(self, exc_type: object, exc: BaseException | None, traceback: object) -> None:
        if self.db is not None:
            self.db.close()
            self.db = None
        if isinstance(exc, sqlite3.Error):
            raise ValueError(_database_error(exc)) from None


def _publish(temporary: Path, destination: Path) -> None:
    os.chmod(temporary, 0o600)
    if os.name == "nt":
        os.rename(temporary, destination)
    else:
        os.link(temporary, destination)
        temporary.unlink()


def _cleanup(temporary: Path) -> None:
    for candidate in (temporary, *_sidecars(temporary)):
        candidate.unlink(missing_ok=True)
