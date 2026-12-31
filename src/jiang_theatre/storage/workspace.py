"""Local SQLite workspace: project inputs, director journals and derived shot views.

The database is an explicit file controlled by one local user. It is not a service,
a cache of the JSON project library, or a hidden second source of truth. Shot
projections are derived, rebuildable data and never replace full director replay.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from time import time_ns
from typing import Any, Literal, Self

from jiang_theatre.director import DirectorBook, Revision, adopt_preview
from jiang_theatre.provenance import digest
from jiang_theatre.security import (
    MAX_JSON_BYTES,
    inspect_json_payload,
    local_directory,
    local_stat,
    parse_json,
)
from jiang_theatre.storage.models import Project, ProjectLibrary

APPLICATION_ID = int.from_bytes(b"JTDB", "big")
SCHEMA_VERSION = 5
JournalMode = Literal["auto", "wal", "delete"]
_MIN_SQLITE = (3, 37, 0)
_WAL_SQLITE = (3, 51, 3)
_BUSY_MS = 3000


def _now_ms() -> int:
    return time_ns() // 1_000_000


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

_MIGRATION_2 = (
    """CREATE TABLE operation_receipts (
        instance_id TEXT NOT NULL CHECK(length(instance_id) = 32
            AND instance_id NOT GLOB '*[^0-9a-f]*'),
        project_id TEXT NOT NULL REFERENCES projects(project_id),
        operation_id TEXT NOT NULL CHECK(length(operation_id) BETWEEN 1 AND 128
            AND operation_id NOT GLOB '*[^A-Za-z0-9._:-]*'
            AND substr(operation_id, 1, 1) NOT GLOB '*[^A-Za-z0-9]*'),
        book_id TEXT NOT NULL REFERENCES director_books(book_id),
        request_digest TEXT NOT NULL CHECK(length(request_digest) = 64
            AND request_digest NOT GLOB '*[^0-9a-f]*'),
        review_id TEXT NOT NULL CHECK(length(review_id) = 64
            AND review_id NOT GLOB '*[^0-9a-f]*'),
        previous_revision INTEGER NOT NULL CHECK(previous_revision >= 1),
        previous_head TEXT NOT NULL CHECK(length(previous_head) = 64
            AND previous_head NOT GLOB '*[^0-9a-f]*'),
        revision INTEGER NOT NULL CHECK(revision = previous_revision + 1),
        head TEXT NOT NULL CHECK(length(head) = 64 AND head NOT GLOB '*[^0-9a-f]*'),
        receipt TEXT NOT NULL,
        PRIMARY KEY(instance_id, project_id, operation_id),
        UNIQUE(instance_id, book_id, revision),
        FOREIGN KEY(book_id, previous_revision, previous_head)
            REFERENCES director_versions(book_id, revision, head),
        FOREIGN KEY(book_id, revision, head)
            REFERENCES director_versions(book_id, revision, head)
    ) STRICT""",
    """CREATE TRIGGER operation_receipts_match_book
        BEFORE INSERT ON operation_receipts
        WHEN (SELECT project_id FROM director_books WHERE book_id = NEW.book_id)
            IS NOT NEW.project_id
        BEGIN SELECT RAISE(ABORT, '操作回执的导演本与项目不符'); END""",
    """CREATE TRIGGER operation_receipts_immutable_update
        BEFORE UPDATE ON operation_receipts
        BEGIN SELECT RAISE(ABORT, '操作回执不可改写'); END""",
    """CREATE TRIGGER operation_receipts_immutable_delete
        BEFORE DELETE ON operation_receipts
        BEGIN SELECT RAISE(ABORT, '操作回执不可删除'); END""",
)

_MIGRATION_3 = (
    """CREATE TABLE shot_projections (
        book_id TEXT NOT NULL REFERENCES director_books(book_id),
        head TEXT NOT NULL CHECK(length(head) = 64 AND head NOT GLOB '*[^0-9a-f]*'),
        rules_version TEXT NOT NULL CHECK(length(rules_version) BETWEEN 1 AND 64),
        projection_version TEXT NOT NULL CHECK(length(projection_version) BETWEEN 1 AND 64),
        shot_id INTEGER NOT NULL CHECK(shot_id >= 1),
        payload TEXT NOT NULL,
        PRIMARY KEY(book_id, head, rules_version, projection_version, shot_id),
        FOREIGN KEY(book_id, head) REFERENCES director_versions(book_id, head)
    ) STRICT""",
)

_MIGRATION_4 = (
    """CREATE TABLE workspace_tasks (
        task_id TEXT PRIMARY KEY CHECK(length(task_id) = 32
            AND task_id NOT GLOB '*[^0-9a-f]*'),
        project_id TEXT NOT NULL REFERENCES projects(project_id),
        book_id TEXT NOT NULL REFERENCES director_books(book_id),
        revision INTEGER NOT NULL CHECK(revision >= 1),
        head TEXT NOT NULL CHECK(length(head) = 64 AND head NOT GLOB '*[^0-9a-f]*'),
        task_type TEXT NOT NULL CHECK(task_type IN ('media-check')),
        input_digest TEXT NOT NULL CHECK(length(input_digest) = 64
            AND input_digest NOT GLOB '*[^0-9a-f]*'),
        status TEXT NOT NULL CHECK(status IN
            ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
        attempt INTEGER NOT NULL CHECK(attempt >= 0),
        lease_owner TEXT CHECK(lease_owner IS NULL OR (length(lease_owner) = 32
            AND lease_owner NOT GLOB '*[^0-9a-f]*')),
        lease_until_ms INTEGER,
        created_ms INTEGER NOT NULL CHECK(created_ms >= 0),
        updated_ms INTEGER NOT NULL CHECK(updated_ms >= 0),
        CHECK((status = 'running' AND lease_owner IS NOT NULL AND lease_until_ms IS NOT NULL)
            OR (status != 'running' AND lease_owner IS NULL AND lease_until_ms IS NULL)),
        FOREIGN KEY(book_id, revision, head)
            REFERENCES director_versions(book_id, revision, head)
    ) STRICT""",
    """CREATE TABLE task_attempts (
        task_id TEXT NOT NULL REFERENCES workspace_tasks(task_id),
        attempt INTEGER NOT NULL CHECK(attempt >= 1),
        worker_token TEXT NOT NULL CHECK(length(worker_token) = 32
            AND worker_token NOT GLOB '*[^0-9a-f]*'),
        status TEXT NOT NULL CHECK(status IN
            ('running', 'succeeded', 'failed', 'cancelled')),
        started_ms INTEGER NOT NULL CHECK(started_ms >= 0),
        finished_ms INTEGER CHECK(finished_ms IS NULL OR finished_ms >= started_ms),
        result_json TEXT,
        result_digest TEXT CHECK(result_digest IS NULL OR (length(result_digest) = 64
            AND result_digest NOT GLOB '*[^0-9a-f]*')),
        error TEXT,
        PRIMARY KEY(task_id, attempt),
        CHECK((status = 'running' AND finished_ms IS NULL AND result_json IS NULL
                AND result_digest IS NULL)
            OR (status != 'running' AND finished_ms IS NOT NULL))
    ) STRICT""",
    """CREATE TRIGGER workspace_tasks_immutable_input
        BEFORE UPDATE ON workspace_tasks
        WHEN OLD.task_id IS NOT NEW.task_id
            OR OLD.project_id IS NOT NEW.project_id
            OR OLD.book_id IS NOT NEW.book_id
            OR OLD.revision IS NOT NEW.revision
            OR OLD.head IS NOT NEW.head
            OR OLD.task_type IS NOT NEW.task_type
            OR OLD.input_digest IS NOT NEW.input_digest
            OR OLD.created_ms IS NOT NEW.created_ms
        BEGIN SELECT RAISE(ABORT, '任务输入不可改写'); END""",
    """CREATE TRIGGER workspace_tasks_immutable_delete
        BEFORE DELETE ON workspace_tasks
        BEGIN SELECT RAISE(ABORT, '任务记录不可删除'); END""",
    """CREATE TRIGGER task_attempts_immutable_terminal
        BEFORE UPDATE ON task_attempts
        WHEN OLD.status IN ('succeeded', 'failed', 'cancelled')
            AND (NEW.task_id IS NOT OLD.task_id
                OR NEW.attempt IS NOT OLD.attempt
                OR NEW.worker_token IS NOT OLD.worker_token
                OR NEW.status IS NOT OLD.status
                OR NEW.started_ms IS NOT OLD.started_ms
                OR NEW.finished_ms IS NOT OLD.finished_ms
                OR NEW.result_json IS NOT OLD.result_json
                OR NEW.result_digest IS NOT OLD.result_digest
                OR NEW.error IS NOT OLD.error)
        BEGIN SELECT RAISE(ABORT, '任务尝试结果不可改写'); END""",
    """CREATE TRIGGER task_attempts_immutable_delete
        BEFORE DELETE ON task_attempts
        BEGIN SELECT RAISE(ABORT, '任务尝试记录不可删除'); END""",
)

_OPERATION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


@dataclass(frozen=True, slots=True)
class _Migration:
    version: int
    statements: tuple[str, ...]

    @property
    def checksum(self) -> str:
        return digest("\n".join(self.statements))


_MIGRATION_5 = (
    """CREATE TABLE generation_requests (
        request_id TEXT PRIMARY KEY CHECK(length(request_id) = 32
            AND request_id NOT GLOB '*[^0-9a-f]*'),
        project_id TEXT NOT NULL REFERENCES projects(project_id),
        book_id TEXT NOT NULL REFERENCES director_books(book_id),
        kind TEXT NOT NULL CHECK(kind IN ('image', 'video', 'audio')),
        provider TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending', 'submitted', 'running', 'succeeded', 'failed', 'rejected', 'cancelled', 'unknown')),
        submitted INTEGER NOT NULL CHECK(submitted IN (0, 1)),
        remote_id TEXT,
        receipt TEXT,
        error TEXT,
        scope TEXT NOT NULL,
        budget TEXT NOT NULL,
        upload TEXT NOT NULL,
        created_ms INTEGER NOT NULL CHECK(created_ms >= 0),
        updated_ms INTEGER NOT NULL CHECK(updated_ms >= 0)
    ) STRICT""",
    """CREATE TRIGGER generation_requests_immutable_input
        BEFORE UPDATE ON generation_requests
        WHEN OLD.project_id IS NOT NEW.project_id
            OR OLD.book_id IS NOT NEW.book_id
            OR OLD.kind IS NOT NEW.kind
            OR OLD.provider IS NOT NEW.provider
            OR OLD.scope IS NOT NEW.scope
            OR OLD.budget IS NOT NEW.budget
            OR OLD.upload IS NOT NEW.upload
        BEGIN SELECT RAISE(ABORT, '生成请求输入不可改写'); END""",
    """CREATE TRIGGER generation_requests_immutable_terminal
        BEFORE UPDATE ON generation_requests
        WHEN OLD.state IN ('succeeded', 'failed', 'rejected', 'cancelled')
        BEGIN SELECT RAISE(ABORT, '生成请求已结束'); END""",
    """CREATE TRIGGER generation_requests_no_delete
        BEFORE DELETE ON generation_requests
        BEGIN SELECT RAISE(ABORT, '生成请求不可删除'); END""",
)

_MIGRATIONS = (
    _Migration(1, _MIGRATION_1),
    _Migration(2, _MIGRATION_2),
    _Migration(3, _MIGRATION_3),
    _Migration(4, _MIGRATION_4),
    _Migration(5, _MIGRATION_5),
)


@dataclass(frozen=True, slots=True)
class WorkspaceInfo:
    instance_id: str
    project_count: int
    book_count: int
    journal_mode: str
    schema_version: int
    projection_count: int = 0
    file_bytes: int = 0
    task_count: int = 0


@dataclass(frozen=True, slots=True)
class BookSummary:
    book_id: str
    project_id: str | None
    revision: int
    head: str


@dataclass(frozen=True, slots=True)
class OperationRecord:
    operation_id: str
    project_id: str
    book_id: str
    request_digest: str
    review_id: str
    previous_revision: int
    previous_head: str
    revision: int
    head: str
    receipt_json: str


@dataclass(frozen=True, slots=True)
class ProjectionHit:
    book_id: str
    head: str
    revision: int
    rules_version: str
    projection_version: str
    shot_id: int
    payload: str


@dataclass(frozen=True, slots=True)
class ProjectionStatus:
    book_id: str
    head: str
    revision: int
    rules_version: str
    projection_version: str
    current_shots: int
    current_bytes: int
    stale_shots: int
    min_shot_id: int | None = None
    max_shot_id: int | None = None


GenerationState = Literal[
    "pending", "submitted", "running", "succeeded", "failed", "rejected", "cancelled", "unknown"
]


@dataclass(frozen=True, slots=True)
class GenerationRecord:
    request_id: str
    project_id: str
    book_id: str
    kind: str
    provider: str
    state: str
    submitted: bool
    remote_id: str | None
    receipt: str | None
    error: str | None
    scope: str
    budget: str
    upload: str
    created_ms: int
    updated_ms: int


TaskStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]


@dataclass(frozen=True, slots=True)
class TaskRecord:
    task_id: str
    project_id: str
    book_id: str
    revision: int
    head: str
    task_type: str
    input_digest: str
    status: TaskStatus
    attempt: int
    created_ms: int
    updated_ms: int
    lease_until_ms: int | None
    result_digest: str | None
    error: str | None


@dataclass(frozen=True, slots=True)
class TaskClaim:
    task: TaskRecord
    worker_token: str


@dataclass(frozen=True, slots=True)
class TaskAttempt:
    task_id: str
    attempt: int
    worker_token: str
    status: Literal["running", "succeeded", "failed", "cancelled"]
    started_ms: int
    finished_ms: int | None
    result_json: str | None
    result_digest: str | None
    error: str | None


@dataclass(frozen=True, slots=True)
class OperationCommit:
    receipt_json: str
    replayed: bool


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"JSON 包含非法数值：{value}")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 包含重复字段：{key}")
        result[key] = value
    return result


def _strict_parse_object(text: str) -> dict[str, Any]:
    if len(text.encode("utf-8")) > MAX_JSON_BYTES:
        raise ValueError("操作回执超过可读大小上限")
    try:
        payload = json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_unique_object,
        )
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("操作回执不是唯一的有效 JSON 对象") from None
    if not isinstance(payload, dict):
        raise ValueError("操作回执不是 JSON 对象")
    inspect_json_payload(payload)
    return payload


@dataclass(frozen=True, slots=True)
class LinkedBook:
    instance_id: str
    project_id: str
    input_id: str
    book: DirectorBook


@dataclass(frozen=True, slots=True)
class MigrationResult:
    previous_version: int
    current_version: int
    backup: Path | None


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


def _validate_schema_version(db: sqlite3.Connection) -> int:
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
    if type(version) is not int or version < 1:
        raise ValueError("工作区数据库结构版本无效")
    if version > SCHEMA_VERSION:
        raise ValueError("工作区数据库由更新版本创建，请升级程序后再打开")
    expected = [
        (migration.version, migration.checksum)
        for migration in _MIGRATIONS
        if migration.version <= version
    ]
    actual = [(row[0], row[1]) for row in rows]
    if actual != expected:
        raise ValueError("工作区数据库迁移记录缺失或被改写")
    if workspace is None or not _is_hex(workspace[0], 32):
        raise ValueError("工作区实例标识缺失或损坏")
    return version


def _validate_schema(db: sqlite3.Connection) -> None:
    version = _validate_schema_version(db)
    if version != SCHEMA_VERSION:
        raise ValueError(
            f"工作区数据库结构版本为 {version}，需要升级到 {SCHEMA_VERSION}；"
            "请先运行 workspace migrate"
        )


def _workspace_instance(db: sqlite3.Connection) -> str:
    row = db.execute("SELECT instance_id FROM workspace WHERE singleton=1").fetchone()
    if row is None or not _is_hex(row[0], 32):
        raise ValueError("工作区实例标识缺失或损坏")
    return row[0]  # type: ignore[no-any-return]


def _operation_id_valid(operation_id: object) -> bool:
    return isinstance(operation_id, str) and _OPERATION_RE.fullmatch(operation_id) is not None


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


def _load_operation(
    db: sqlite3.Connection, instance_id: str, project_id: str, operation_id: str
) -> OperationRecord | None:
    row = db.execute(
        """SELECT operation_id, project_id, book_id, request_digest, review_id,
            previous_revision, previous_head, revision, head, receipt
            FROM operation_receipts
            WHERE instance_id = ? AND project_id = ? AND operation_id = ?""",
        (instance_id, project_id, operation_id),
    ).fetchone()
    if row is None:
        return None
    return OperationRecord(
        operation_id=row["operation_id"],
        project_id=row["project_id"],
        book_id=row["book_id"],
        request_digest=row["request_digest"],
        review_id=row["review_id"],
        previous_revision=row["previous_revision"],
        previous_head=row["previous_head"],
        revision=row["revision"],
        head=row["head"],
        receipt_json=row["receipt"],
    )


def _verify_core_data(db: sqlite3.Connection) -> None:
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


def _expected_receipt(
    *,
    project_id: str,
    revision: int,
    head: str,
    previous_head: str,
    review_id: str,
    record: dict[str, Any],
) -> dict[str, Any] | None:
    impact = record.get("impact")
    sheet = record.get("sheet")
    if not isinstance(impact, dict) or not isinstance(sheet, dict):
        return None
    changes = impact.get("changes")
    if not isinstance(changes, list) or not all(isinstance(c, dict) for c in changes):
        return None
    return {
        "kind": "jiang-theatre-workbench-receipt",
        "schema_version": "1.0",
        "project": project_id,
        "revision": revision,
        "head": head,
        "previous_head": previous_head,
        "review_id": review_id,
        "changed_shots": [c.get("shot_id") for c in changes],
        "rebuild_groups": impact.get("rebuild_groups"),
        "shifted_groups": impact.get("shifted_groups"),
        "review_groups": impact.get("review_groups"),
        "locked": impact.get("locked"),
        "unlocked": impact.get("unlocked"),
        "restored_from": sheet.get("restore"),
    }


def _verify_operations(db: sqlite3.Connection) -> None:
    rows = db.execute(
        """SELECT r.instance_id, r.project_id, r.operation_id, r.book_id,
            r.request_digest, r.review_id, r.previous_revision, r.previous_head,
            r.revision, r.head, r.receipt, b.project_id AS book_project,
            v.parent_head AS parent_head, v.record AS record
            FROM operation_receipts r
            JOIN director_books b ON b.book_id = r.book_id
            JOIN director_versions v ON v.book_id = r.book_id AND v.revision = r.revision"""
    ).fetchall()
    for row in rows:
        if row["book_project"] != row["project_id"]:
            raise ValueError("操作回执与导演本所属项目不一致")
        if (
            not _is_hex(row["instance_id"], 32)
            or not _is_hex(row["request_digest"], 64)
            or not _operation_id_valid(row["operation_id"])
            or not _is_hex(row["previous_head"], 64)
            or row["parent_head"] != row["previous_head"]
            or not isinstance(row["record"], str)
        ):
            raise ValueError("操作回执的父版本或标识与版本链不一致")
        record = parse_json(row["record"])
        if not isinstance(record, dict):
            raise ValueError("操作回执对应的修订记录损坏")
        try:
            validated = Revision.model_validate(record)
        except Exception:
            raise ValueError("操作回执对应的修订记录损坏") from None
        record = validated.model_dump(mode="json", exclude_none=True)
        payload = _strict_parse_object(row["receipt"])
        expected = _expected_receipt(
            project_id=row["project_id"],
            revision=row["revision"],
            head=row["head"],
            previous_head=row["previous_head"],
            review_id=row["review_id"],
            record=record,
        )
        if expected is None or any(payload.get(key) != value for key, value in expected.items()):
            raise ValueError("操作回执内容与版本链不一致")


def _verify_projections(db: sqlite3.Connection) -> None:
    rows = db.execute(
        """SELECT sp.book_id, sp.head, sp.rules_version, sp.projection_version,
            sp.shot_id, sp.payload, b.rules_version AS book_rules,
            b.project_id AS project_id, v.revision AS version_revision
            FROM shot_projections sp
            JOIN director_books b ON b.book_id = sp.book_id
            JOIN director_versions v ON v.book_id = sp.book_id AND v.head = sp.head"""
    ).fetchall()
    for row in rows:
        if row["book_rules"] != row["rules_version"]:
            raise ValueError("单镜投影与导演本的规则版本不一致")
        if not isinstance(row["payload"], str):
            raise ValueError("单镜投影内容损坏")
        try:
            payload = parse_json(row["payload"])
        except ValueError:
            raise ValueError("单镜投影内容损坏") from None
        shot = payload.get("shot") if isinstance(payload, dict) else None
        if (
            not isinstance(payload, dict)
            or payload.get("kind") != "jiang-theatre-workbench-shot"
            or payload.get("schema_version") != "1.0"
            or payload.get("project") != row["project_id"]
            or payload.get("head") != row["head"]
            or payload.get("revision") != row["version_revision"]
            or not isinstance(shot, dict)
            or shot.get("shot_id") != row["shot_id"]
        ):
            raise ValueError("单镜投影内容与索引键不一致")


def _linked_pointer(db: sqlite3.Connection, project_id: str, book_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        """SELECT b.revision, b.head, b.rules_version, b.input_id AS book_input,
            p.input_id AS project_input
            FROM director_books b JOIN projects p ON p.project_id = b.project_id
            WHERE b.book_id = ? AND b.project_id = ?""",
        (book_id, project_id),
    ).fetchone()
    return row


def _task_input_digest(
    task_type: str, project_id: str, book_id: str, revision: int, head: str
) -> str:
    return digest(
        "workspace-task/1.0\n" + "\n".join((task_type, project_id, book_id, str(revision), head))
    )


def _load_task_row(db: sqlite3.Connection, task_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM workspace_tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    return row


def _task_record(db: sqlite3.Connection, task_id: str) -> TaskRecord:
    row = db.execute(
        """SELECT t.*, a.result_digest AS latest_digest, a.error AS latest_error
            FROM workspace_tasks t
            LEFT JOIN task_attempts a ON a.task_id = t.task_id AND a.attempt = t.attempt
            WHERE t.task_id = ?""",
        (task_id,),
    ).fetchone()
    if row is None:
        raise ValueError("任务不存在")
    return TaskRecord(
        task_id=row["task_id"],
        project_id=row["project_id"],
        book_id=row["book_id"],
        revision=row["revision"],
        head=row["head"],
        task_type=row["task_type"],
        input_digest=row["input_digest"],
        status=row["status"],
        attempt=row["attempt"],
        created_ms=row["created_ms"],
        updated_ms=row["updated_ms"],
        lease_until_ms=row["lease_until_ms"],
        result_digest=row["latest_digest"],
        error=row["latest_error"],
    )


def _attempts(db: sqlite3.Connection, task_id: str) -> tuple[TaskAttempt, ...]:
    rows = db.execute(
        """SELECT task_id, attempt, worker_token, status, started_ms, finished_ms,
            result_json, result_digest, error
            FROM task_attempts WHERE task_id = ? ORDER BY attempt""",
        (task_id,),
    ).fetchall()
    return tuple(
        TaskAttempt(
            task_id=row["task_id"],
            attempt=row["attempt"],
            worker_token=row["worker_token"],
            status=row["status"],
            started_ms=row["started_ms"],
            finished_ms=row["finished_ms"],
            result_json=row["result_json"],
            result_digest=row["result_digest"],
            error=row["error"],
        )
        for row in rows
    )


def _verify_tasks(db: sqlite3.Connection) -> None:
    rows = db.execute(
        """SELECT t.*, b.project_id AS book_project, v.head AS version_head,
            a.result_json AS latest_result_json, a.result_digest AS latest_digest,
            a.error AS latest_error, a.status AS latest_status,
            a.finished_ms AS latest_finished
            FROM workspace_tasks t
            LEFT JOIN director_books b ON b.book_id = t.book_id
            LEFT JOIN director_versions v ON v.book_id = t.book_id AND v.revision = t.revision
            LEFT JOIN task_attempts a ON a.task_id = t.task_id AND a.attempt = t.attempt
            ORDER BY t.task_id"""
    ).fetchall()
    for row in rows:
        if row["book_project"] != row["project_id"] or row["version_head"] != row["head"]:
            raise ValueError("任务与导演版本或项目关联不一致")
        expected = _task_input_digest(
            row["task_type"], row["project_id"], row["book_id"], row["revision"], row["head"]
        )
        if row["input_digest"] != expected:
            raise ValueError("任务输入摘要与来源版本不一致")
        if row["status"] == "running":
            if row["lease_owner"] is None or row["lease_until_ms"] is None:
                raise ValueError("运行中的任务缺少租约")
        elif row["lease_owner"] is not None or row["lease_until_ms"] is not None:
            raise ValueError("非运行任务不应持有租约")
        if row["attempt"] < 0:
            raise ValueError("任务尝试次数无效")
        attempts = _attempts(db, row["task_id"])
        if [attempt.attempt for attempt in attempts] != list(range(1, row["attempt"] + 1)):
            raise ValueError("任务尝试记录不连续")
        if row["status"] in ("running", "succeeded", "failed") and row["attempt"] == 0:
            raise ValueError("任务状态缺少尝试记录")
        for attempt in attempts:
            if attempt.status == "running":
                if row["status"] != "running" or attempt.attempt != row["attempt"]:
                    raise ValueError("任务存在过期或多余的执行尝试")
            elif attempt.finished_ms is None:
                raise ValueError("已结束的任务尝试缺少完成时间")
            if attempt.result_json is not None:
                if not isinstance(attempt.result_json, str) or attempt.result_digest is None:
                    raise ValueError("任务结果缺少摘要")
                try:
                    parsed = parse_json(attempt.result_json)
                except ValueError:
                    raise ValueError("任务结果不是有效 JSON") from None
                if (
                    not isinstance(parsed, dict)
                    or digest(attempt.result_json) != attempt.result_digest
                ):
                    raise ValueError("任务结果与摘要不一致")
            elif attempt.result_digest is not None:
                raise ValueError("任务结果摘要缺少内容")
        if row["status"] == "running":
            if row["latest_status"] != "running":
                raise ValueError("运行中的任务缺少当前尝试")
        elif row["status"] == "succeeded":
            if row["latest_status"] != "succeeded" or row["latest_result_json"] is None:
                raise ValueError("成功任务缺少结果")
        elif row["status"] == "failed":
            if row["latest_status"] != "failed" or row["latest_error"] is None:
                raise ValueError("失败任务缺少诊断")
        elif row["status"] == "queued" and attempts and attempts[-1].status == "running":
            raise ValueError("排队任务不应有运行中的尝试")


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
                projection_count = db.execute("SELECT COUNT(*) FROM shot_projections").fetchone()
                task_count = db.execute("SELECT COUNT(*) FROM workspace_tasks").fetchone()
            mode = (db.execute("PRAGMA journal_mode").fetchone() or (None,))[0]
        if (
            instance is None
            or project_count is None
            or book_count is None
            or projection_count is None
            or task_count is None
        ):
            raise ValueError("工作区记录损坏")
        file_bytes = self.path.stat().st_size
        wal = self.path.with_name(self.path.name + "-wal")
        with suppress(FileNotFoundError):
            file_bytes += wal.stat().st_size
        return WorkspaceInfo(
            instance_id=instance[0],
            project_count=project_count[0],
            book_count=book_count[0],
            journal_mode=str(mode),
            schema_version=SCHEMA_VERSION,
            projection_count=projection_count[0],
            file_bytes=file_bytes,
            task_count=task_count[0],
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

    def linked_book(self, project_id: str, book_id: str) -> LinkedBook:
        if not _is_hex(project_id, 32) or not _is_hex(book_id, 64):
            raise ValueError("项目 ID 或导演本 ID 无效")
        with self._connection() as db, _read(db):
            instance_id = _workspace_instance(db)
            row = db.execute(
                """SELECT b.input_id AS book_input, p.input_id AS project_input
                    FROM director_books b JOIN projects p ON p.project_id = b.project_id
                    WHERE b.book_id = ? AND b.project_id = ?""",
                (book_id, project_id),
            ).fetchone()
            if row is None:
                raise ValueError("该导演本未关联指定项目")
            if row["book_input"] != row["project_input"]:
                raise ValueError("导演本关联的输入版本与项目当前输入不同")
            project = _load_project(db, project_id)
            book = _load_book(db, book_id)
            return LinkedBook(
                instance_id=instance_id,
                project_id=project.id,
                input_id=row["book_input"],
                book=book,
            )

    def load_projection(
        self, project_id: str, book_id: str, shot_id: int, projection_version: str
    ) -> ProjectionHit | None:
        if not _is_hex(project_id, 32) or not _is_hex(book_id, 64):
            raise ValueError("项目 ID 或导演本 ID 无效")
        if type(shot_id) is not int or shot_id < 1 or not isinstance(projection_version, str):
            raise ValueError("单镜投影请求无效")
        if not 1 <= len(projection_version) <= 64:
            raise ValueError("单镜投影版本无效")
        with self._connection() as db, _read(db):
            row = db.execute(
                """SELECT b.head, b.revision, b.rules_version, sp.payload
                    FROM director_books b
                    JOIN projects p ON p.project_id = b.project_id
                    JOIN shot_projections sp ON sp.book_id = b.book_id
                        AND sp.head = b.head AND sp.rules_version = b.rules_version
                        AND sp.projection_version = ? AND sp.shot_id = ?
                    WHERE b.book_id = ? AND b.project_id = ? AND b.input_id = p.input_id""",
                (projection_version, shot_id, book_id, project_id),
            ).fetchone()
            if row is None:
                return None
            return ProjectionHit(
                book_id=book_id,
                head=row["head"],
                revision=row["revision"],
                rules_version=row["rules_version"],
                projection_version=projection_version,
                shot_id=shot_id,
                payload=row["payload"],
            )

    def projection_status(
        self, project_id: str, book_id: str, projection_version: str
    ) -> ProjectionStatus:
        if not _is_hex(project_id, 32) or not _is_hex(book_id, 64):
            raise ValueError("项目 ID 或导演本 ID 无效")
        if not isinstance(projection_version, str) or not 1 <= len(projection_version) <= 64:
            raise ValueError("单镜投影版本无效")
        with self._connection() as db, _read(db):
            pointer = _linked_pointer(db, project_id, book_id)
            if pointer is None:
                raise ValueError("该导演本未关联指定项目")
            if pointer["book_input"] != pointer["project_input"]:
                raise ValueError("导演本关联的输入版本与项目当前输入不同")
            current = db.execute(
                """SELECT COUNT(*), COALESCE(SUM(length(CAST(payload AS BLOB))), 0),
                        MIN(shot_id), MAX(shot_id)
                    FROM shot_projections WHERE book_id = ? AND head = ?
                        AND rules_version = ? AND projection_version = ?""",
                (book_id, pointer["head"], pointer["rules_version"], projection_version),
            ).fetchone()
            total = db.execute(
                "SELECT COUNT(*) FROM shot_projections WHERE book_id = ?", (book_id,)
            ).fetchone()
            if current is None or total is None:
                raise ValueError("单镜投影记录损坏")
            current_shots = current[0]
            total_shots = total[0]
            return ProjectionStatus(
                book_id=book_id,
                head=pointer["head"],
                revision=pointer["revision"],
                rules_version=pointer["rules_version"],
                projection_version=projection_version,
                current_shots=current_shots,
                current_bytes=current[1],
                stale_shots=max(0, total_shots - current_shots),
                min_shot_id=current[2],
                max_shot_id=current[3],
            )

    def replace_projections(
        self,
        project_id: str,
        book_id: str,
        *,
        head: str,
        rules_version: str,
        projection_version: str,
        rows: tuple[tuple[int, str], ...],
    ) -> ProjectionStatus:
        if not _is_hex(project_id, 32) or not _is_hex(book_id, 64) or not _is_hex(head, 64):
            raise ValueError("项目、导演本或版本头无效")
        if not isinstance(rules_version, str) or not 1 <= len(rules_version) <= 64:
            raise ValueError("规则版本无效")
        if not isinstance(projection_version, str) or not 1 <= len(projection_version) <= 64:
            raise ValueError("单镜投影版本无效")
        if not rows or [shot for shot, _ in rows] != list(range(1, len(rows) + 1)):
            raise ValueError("单镜投影镜头编号必须从 1 连续且非空")
        if any(not isinstance(payload, str) or not payload for _, payload in rows):
            raise ValueError("单镜投影内容不能为空")
        with self._connection() as db, _write(db):
            pointer = _linked_pointer(db, project_id, book_id)
            if pointer is None:
                raise ValueError("该导演本未关联指定项目")
            if pointer["book_input"] != pointer["project_input"]:
                raise ValueError("项目输入已改变，请重新构建投影")
            if pointer["head"] != head or pointer["rules_version"] != rules_version:
                raise ValueError("导演本已改变，请重新构建投影")
            for shot_id, payload in rows:
                try:
                    parsed = parse_json(payload)
                except ValueError:
                    raise ValueError("单镜投影内容无效") from None
                shot = parsed.get("shot") if isinstance(parsed, dict) else None
                if (
                    not isinstance(parsed, dict)
                    or parsed.get("kind") != "jiang-theatre-workbench-shot"
                    or parsed.get("project") != project_id
                    or parsed.get("head") != head
                    or parsed.get("revision") != pointer["revision"]
                    or not isinstance(shot, dict)
                    or shot.get("shot_id") != shot_id
                ):
                    raise ValueError("单镜投影内容与项目、版本头或镜号不一致")
            db.execute("DELETE FROM shot_projections WHERE book_id = ?", (book_id,))
            for shot_id, payload in rows:
                db.execute(
                    """INSERT INTO shot_projections(book_id, head, rules_version,
                        projection_version, shot_id, payload) VALUES(?, ?, ?, ?, ?, ?)""",
                    (book_id, head, rules_version, projection_version, shot_id, payload),
                )
            total_bytes = sum(len(payload.encode("utf-8")) for _, payload in rows)
            return ProjectionStatus(
                book_id=book_id,
                head=head,
                revision=pointer["revision"],
                rules_version=rules_version,
                projection_version=projection_version,
                current_shots=len(rows),
                current_bytes=total_bytes,
                stale_shots=0,
                min_shot_id=1,
                max_shot_id=len(rows),
            )

    def clear_projections(self, project_id: str, book_id: str) -> int:
        if not _is_hex(project_id, 32) or not _is_hex(book_id, 64):
            raise ValueError("项目 ID 或导演本 ID 无效")
        with self._connection() as db, _write(db):
            pointer = _linked_pointer(db, project_id, book_id)
            if pointer is None:
                raise ValueError("该导演本未关联指定项目")
            deleted = db.execute(
                "DELETE FROM shot_projections WHERE book_id = ?", (book_id,)
            ).rowcount
            return int(deleted)

    def create_task(
        self, project_id: str, book_id: str, *, task_type: str = "media-check"
    ) -> TaskRecord:
        if task_type != "media-check":
            raise ValueError("不支持的任务类型")
        linked = self.linked_book(project_id, book_id)
        task_id = secrets.token_hex(16)
        now = _now_ms()
        input_digest = _task_input_digest(
            task_type, project_id, book_id, linked.book.revision, linked.book.head
        )
        with self._connection() as db, _write(db):
            pointer = _linked_pointer(db, project_id, book_id)
            if pointer is None:
                raise ValueError("该导演本未关联指定项目")
            if pointer["book_input"] != pointer["project_input"]:
                raise ValueError("导演本关联的输入版本与项目当前输入不同")
            if pointer["revision"] != linked.book.revision or pointer["head"] != linked.book.head:
                raise ValueError("导演本已改变，请重新创建任务")
            db.execute(
                """INSERT INTO workspace_tasks(task_id, project_id, book_id, revision,
                    head, task_type, input_digest, status, attempt, created_ms, updated_ms)
                    VALUES(?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, ?)""",
                (
                    task_id,
                    project_id,
                    book_id,
                    linked.book.revision,
                    linked.book.head,
                    task_type,
                    input_digest,
                    now,
                    now,
                ),
            )
            return _task_record(db, task_id)

    def task(self, task_id: str) -> TaskRecord:
        if not _is_hex(task_id, 32):
            raise ValueError("任务 ID 无效")
        with self._connection() as db, _read(db):
            return _task_record(db, task_id)

    def tasks(
        self, *, project_id: str | None = None, status: TaskStatus | None = None
    ) -> tuple[TaskRecord, ...]:
        if project_id is not None and not _is_hex(project_id, 32):
            raise ValueError("项目 ID 无效")
        allowed = ("queued", "running", "succeeded", "failed", "cancelled")
        if status is not None and status not in allowed:
            raise ValueError("任务状态无效")
        if project_id is not None and status is not None:
            query = (
                "SELECT task_id FROM workspace_tasks WHERE project_id = ? AND status = ?"
                " ORDER BY created_ms DESC, task_id"
            )
            values: tuple[object, ...] = (project_id, status)
        elif project_id is not None:
            query = (
                "SELECT task_id FROM workspace_tasks WHERE project_id = ?"
                " ORDER BY created_ms DESC, task_id"
            )
            values = (project_id,)
        elif status is not None:
            query = (
                "SELECT task_id FROM workspace_tasks WHERE status = ?"
                " ORDER BY created_ms DESC, task_id"
            )
            values = (status,)
        else:
            query = "SELECT task_id FROM workspace_tasks ORDER BY created_ms DESC, task_id"
            values = ()
        with self._connection() as db, _read(db):
            rows = db.execute(query, values).fetchall()
            return tuple(_task_record(db, row["task_id"]) for row in rows)

    def task_attempts(self, task_id: str) -> tuple[TaskAttempt, ...]:
        if not _is_hex(task_id, 32):
            raise ValueError("任务 ID 无效")
        with self._connection() as db, _read(db):
            if _load_task_row(db, task_id) is None:
                raise ValueError("任务不存在")
            return _attempts(db, task_id)

    def task_result(self, task_id: str, attempt: int | None = None) -> str | None:
        attempts = self.task_attempts(task_id)
        if attempt is None:
            for item in reversed(attempts):
                if item.result_json is not None:
                    return item.result_json
            return None
        if type(attempt) is not int or attempt < 1:
            raise ValueError("任务尝试编号无效")
        selected = next((item for item in attempts if item.attempt == attempt), None)
        if selected is None:
            raise ValueError("任务尝试不存在")
        return selected.result_json

    def claim_task(self, task_id: str, *, lease_ms: int = 60_000) -> TaskClaim:
        if not _is_hex(task_id, 32):
            raise ValueError("任务 ID 无效")
        if type(lease_ms) is not int or not 1 <= lease_ms <= 86_400_000:
            raise ValueError("任务租约时间无效")
        with self._connection() as db, _write(db):
            now = _now_ms()
            row = _load_task_row(db, task_id)
            if row is None:
                raise ValueError("任务不存在")
            status = row["status"]
            if status == "running":
                if row["lease_until_ms"] is not None and row["lease_until_ms"] > now:
                    raise ValueError("任务正在执行，请稍后重试")
                db.execute(
                    """UPDATE task_attempts SET status = 'failed', finished_ms = ?,
                        error = ? WHERE task_id = ? AND attempt = ? AND status = 'running'""",
                    (now, "执行租约已过期", task_id, row["attempt"]),
                )
            elif status != "queued":
                raise ValueError("任务已结束，不能领取")
            attempt = row["attempt"] + 1
            token = secrets.token_hex(16)
            lease_until = now + lease_ms
            updated = db.execute(
                """UPDATE workspace_tasks SET status = 'running', attempt = ?,
                    lease_owner = ?, lease_until_ms = ?, updated_ms = ?
                    WHERE task_id = ? AND status = ? AND attempt = ?""",
                (
                    attempt,
                    token,
                    lease_until,
                    now,
                    task_id,
                    status,
                    row["attempt"],
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("任务状态已改变")
            db.execute(
                """INSERT INTO task_attempts(task_id, attempt, worker_token, status,
                    started_ms) VALUES(?, ?, ?, 'running', ?)""",
                (task_id, attempt, token, now),
            )
            return TaskClaim(_task_record(db, task_id), token)

    def finish_task(
        self,
        task_id: str,
        worker_token: str,
        *,
        status: Literal["succeeded", "failed"],
        result_json: str | None = None,
        error: str | None = None,
    ) -> TaskRecord:
        if not _is_hex(task_id, 32) or not _is_hex(worker_token, 32):
            raise ValueError("任务 ID 或执行令牌无效")
        if status not in ("succeeded", "failed"):
            raise ValueError("任务结束状态无效")
        if result_json is not None:
            if not isinstance(result_json, str):
                raise ValueError("任务结果必须是 JSON 对象")
            try:
                parsed = parse_json(result_json)
            except ValueError:
                raise ValueError("任务结果必须是有效 JSON") from None
            if not isinstance(parsed, dict):
                raise ValueError("任务结果必须是 JSON 对象")
        if status == "succeeded":
            if result_json is None:
                raise ValueError("成功任务必须包含结果")
            if error is not None:
                raise ValueError("成功任务不能包含错误")
        else:
            if not isinstance(error, str) or not 1 <= len(error) <= 2000:
                raise ValueError("失败任务必须包含错误")
        result_digest = digest(result_json) if result_json is not None else None
        with self._connection() as db, _write(db):
            now = _now_ms()
            row = _load_task_row(db, task_id)
            if row is None:
                raise ValueError("任务不存在")
            if row["status"] != "running" or row["lease_owner"] != worker_token:
                raise ValueError("任务已被取消或由其他执行者接管")
            if row["lease_until_ms"] is None or row["lease_until_ms"] <= now:
                raise ValueError("任务租约已过期")
            updated = db.execute(
                """UPDATE workspace_tasks SET status = ?, lease_owner = NULL,
                    lease_until_ms = NULL, updated_ms = ?
                    WHERE task_id = ? AND status = 'running' AND lease_owner = ?
                        AND attempt = ?""",
                (status, now, task_id, worker_token, row["attempt"]),
            )
            if updated.rowcount != 1:
                raise ValueError("任务状态已改变")
            changed = db.execute(
                """UPDATE task_attempts SET status = ?, finished_ms = ?, result_json = ?,
                    result_digest = ?, error = ?
                    WHERE task_id = ? AND attempt = ? AND worker_token = ? AND status = 'running'""",
                (
                    status,
                    now,
                    result_json,
                    result_digest,
                    error,
                    task_id,
                    row["attempt"],
                    worker_token,
                ),
            )
            if changed.rowcount != 1:
                raise ValueError("当前任务尝试不存在")
            return _task_record(db, task_id)

    def cancel_task(self, task_id: str) -> TaskRecord:
        if not _is_hex(task_id, 32):
            raise ValueError("任务 ID 无效")
        with self._connection() as db, _write(db):
            now = _now_ms()
            row = _load_task_row(db, task_id)
            if row is None:
                raise ValueError("任务不存在")
            if row["status"] == "cancelled":
                return _task_record(db, task_id)
            if row["status"] not in ("queued", "running"):
                raise ValueError("任务已结束，不能取消")
            if row["status"] == "running":
                db.execute(
                    """UPDATE task_attempts SET status = 'cancelled', finished_ms = ?,
                        error = ? WHERE task_id = ? AND attempt = ? AND status = 'running'""",
                    (now, "任务已取消", task_id, row["attempt"]),
                )
            updated = db.execute(
                """UPDATE workspace_tasks SET status = 'cancelled', lease_owner = NULL,
                    lease_until_ms = NULL, updated_ms = ?
                    WHERE task_id = ? AND status = ? AND attempt = ?""",
                (now, task_id, row["status"], row["attempt"]),
            )
            if updated.rowcount != 1:
                raise ValueError("任务状态已改变")
            return _task_record(db, task_id)

    def retry_task(self, task_id: str) -> TaskRecord:
        if not _is_hex(task_id, 32):
            raise ValueError("任务 ID 无效")
        with self._connection() as db, _write(db):
            now = _now_ms()
            row = _load_task_row(db, task_id)
            if row is None:
                raise ValueError("任务不存在")
            if row["status"] == "queued":
                return _task_record(db, task_id)
            if row["status"] not in ("failed", "cancelled"):
                raise ValueError("只有失败或已取消的任务可以重新排队")
            updated = db.execute(
                """UPDATE workspace_tasks SET status = 'queued', lease_owner = NULL,
                    lease_until_ms = NULL, updated_ms = ?
                    WHERE task_id = ? AND status = ? AND attempt = ?""",
                (now, task_id, row["status"], row["attempt"]),
            )
            if updated.rowcount != 1:
                raise ValueError("任务状态已改变")
            return _task_record(db, task_id)

    def create_generation_request(
        self,
        project_id: str,
        book_id: str,
        *,
        kind: str,
        provider: str,
        scope: str,
        budget: str,
        upload: str,
    ) -> GenerationRecord:
        if not _is_hex(project_id, 32) or not _is_hex(book_id, 64):
            raise ValueError("项目或导演本 ID 无效")
        if kind not in ("image", "video", "audio") or not isinstance(provider, str):
            raise ValueError("生成请求类别或提供方无效")
        if not 1 <= len(provider) <= 64:
            raise ValueError("生成提供方名称无效")
        for value in (scope, budget, upload):
            parse_json(value)
        linked = self.linked_book(project_id, book_id)
        if linked.book.revision < 1:
            raise ValueError("导演本版本无效")
        request_id = secrets.token_hex(16)
        now = _now_ms()
        with self._connection() as db, _write(db):
            db.execute(
                """INSERT INTO generation_requests(request_id, project_id, book_id, kind,
                    provider, state, submitted, remote_id, receipt, error, scope, budget,
                    upload, created_ms, updated_ms)
                    VALUES(?, ?, ?, ?, ?, 'pending', 0, NULL, NULL, NULL, ?, ?, ?, ?, ?)""",
                (request_id, project_id, book_id, kind, provider, scope, budget, upload, now, now),
            )
        return self.generation_request(request_id)

    def generation_request(self, request_id: str) -> GenerationRecord:
        if not _is_hex(request_id, 32):
            raise ValueError("生成请求 ID 无效")
        with self._connection() as db, _read(db):
            row = db.execute(
                "SELECT * FROM generation_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
            if row is None:
                raise ValueError("生成请求不存在")
            return GenerationRecord(**{**dict(row), "submitted": bool(row["submitted"])})

    def generation_requests(
        self, *, project_id: str | None = None, kind: str | None = None
    ) -> tuple[GenerationRecord, ...]:
        if project_id is not None and not _is_hex(project_id, 32):
            raise ValueError("项目 ID 无效")
        if kind is not None and kind not in ("image", "video", "audio"):
            raise ValueError("生成类别无效")
        with self._connection() as db, _read(db):
            if project_id is not None and kind is not None:
                rows = db.execute(
                    "SELECT * FROM generation_requests WHERE project_id = ? AND kind = ?"
                    " ORDER BY created_ms DESC, request_id",
                    (project_id, kind),
                ).fetchall()
            elif project_id is not None:
                rows = db.execute(
                    "SELECT * FROM generation_requests WHERE project_id = ?"
                    " ORDER BY created_ms DESC, request_id",
                    (project_id,),
                ).fetchall()
            elif kind is not None:
                rows = db.execute(
                    "SELECT * FROM generation_requests WHERE kind = ?"
                    " ORDER BY created_ms DESC, request_id",
                    (kind,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM generation_requests ORDER BY created_ms DESC, request_id"
                ).fetchall()
            return tuple(GenerationRecord(**dict(row)) for row in rows)

    def update_generation_request(
        self,
        request_id: str,
        *,
        state: str,
        submitted: bool | None = None,
        remote_id: str | None = None,
        receipt: str | None = None,
        error: str | None = None,
    ) -> GenerationRecord:
        if not _is_hex(request_id, 32):
            raise ValueError("生成请求 ID 无效")
        if state not in (
            "pending",
            "submitted",
            "running",
            "succeeded",
            "failed",
            "rejected",
            "cancelled",
            "unknown",
        ):
            raise ValueError("生成状态无效")
        if receipt is not None:
            parse_json(receipt)
        with self._connection() as db, _write(db):
            row = db.execute(
                "SELECT * FROM generation_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
            if row is None:
                raise ValueError("生成请求不存在")
            old = GenerationRecord(**dict(row))
            if old.state in ("succeeded", "failed", "rejected", "cancelled"):
                if old.state == state:
                    return old
                raise ValueError("生成请求已结束，状态不能改变")
            if old.state == "unknown" and state not in (
                "unknown",
                "submitted",
                "running",
                "succeeded",
                "failed",
                "cancelled",
            ):
                raise ValueError("结果不确定的生成请求只能通过核对更新")
            next_submitted = old.submitted if submitted is None else int(submitted)
            if state == "running" and not next_submitted:
                raise ValueError("提交状态必须先持久化")
            submitted_value = bool(next_submitted)
            if old.state == "running" and state in ("pending", "rejected", "cancelled"):
                raise ValueError("生成请求已进入提交状态，不能中断为未提交")
            updated = db.execute(
                """UPDATE generation_requests SET state = ?, submitted = ?, remote_id = COALESCE(?, remote_id),
                    receipt = ?, error = ?, updated_ms = ?
                    WHERE request_id = ? AND state = ?""",
                (
                    state,
                    submitted_value,
                    remote_id,
                    receipt,
                    error,
                    _now_ms(),
                    request_id,
                    old.state,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("生成请求状态已改变")
            updated_row = db.execute(
                "SELECT * FROM generation_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
            if updated_row is None:
                raise ValueError("生成请求不存在")
            return GenerationRecord(
                **{**dict(updated_row), "submitted": bool(updated_row["submitted"])}
            )

    def find_operation(self, project_id: str, operation_id: str) -> OperationRecord | None:
        if not _is_hex(project_id, 32):
            raise ValueError("项目 ID 无效")
        if not _operation_id_valid(operation_id):
            raise ValueError("操作编号无效")
        with self._connection() as db, _read(db):
            instance_id = _workspace_instance(db)
            return _load_operation(db, instance_id, project_id, operation_id)

    def commit_revision(
        self,
        *,
        instance_id: str,
        project_id: str,
        book_id: str,
        input_id: str,
        operation_id: str,
        request_digest: str,
        review_id: str,
        expected_revision: int,
        expected_head: str,
        record: Revision,
        receipt_json: str,
    ) -> OperationCommit:
        if not _is_hex(instance_id, 32) or not _is_hex(project_id, 32) or not _is_hex(book_id, 64):
            raise ValueError("工作区、项目或导演本 ID 无效")
        if (
            not _is_hex(input_id, 64)
            or not _is_hex(request_digest, 64)
            or not _is_hex(review_id, 64)
        ):
            raise ValueError("输入、请求或预览摘要无效")
        if (
            not _is_hex(expected_head, 64)
            or type(expected_revision) is not int
            or expected_revision < 1
        ):
            raise ValueError("导演本父版本无效")
        if not _operation_id_valid(operation_id):
            raise ValueError("操作编号无效")
        if not isinstance(record, Revision):
            raise ValueError("需要导演修订记录")
        valid_record = Revision.model_validate(record.model_dump(mode="python"))
        if not isinstance(receipt_json, str):
            raise ValueError("提交回执不是有效 JSON 对象")
        receipt_payload = _strict_parse_object(receipt_json)
        expected_receipt = _expected_receipt(
            project_id=project_id,
            revision=expected_revision + 1,
            head=valid_record.head,
            previous_head=expected_head,
            review_id=review_id,
            record=valid_record.model_dump(mode="json", exclude_none=True),
        )
        if expected_receipt is None or any(
            receipt_payload.get(key) != value for key, value in expected_receipt.items()
        ):
            raise ValueError("提交回执与父版本、预览或修订链不一致")
        with self._connection() as db, _write(db):
            current_instance = _workspace_instance(db)
            if current_instance != instance_id:
                raise ValueError("工作区实例已改变，请重新预览")
            existing = _load_operation(db, instance_id, project_id, operation_id)
            if existing is not None:
                if (
                    existing.book_id == book_id
                    and existing.request_digest == request_digest
                    and existing.review_id == review_id
                    and existing.previous_revision == expected_revision
                    and existing.previous_head == expected_head
                    and existing.revision == expected_revision + 1
                    and existing.head == valid_record.head
                ):
                    try:
                        replayed = _strict_parse_object(existing.receipt_json)
                    except ValueError:
                        raise ValueError("持久化回执内容损坏，请核验工作区") from None
                    if any(replayed.get(key) != value for key, value in expected_receipt.items()):
                        raise ValueError("持久化回执与修订链不一致，请核验工作区")
                    return OperationCommit(existing.receipt_json, True)
                raise ValueError("操作编号已用于另一请求")
            row = db.execute(
                """SELECT b.project_id, b.input_id, p.input_id AS current_input
                    FROM director_books b JOIN projects p ON p.project_id = b.project_id
                    WHERE b.book_id = ?""",
                (book_id,),
            ).fetchone()
            if row is None or row["project_id"] != project_id:
                raise ValueError("导演本未关联指定项目")
            if row["input_id"] != input_id or row["current_input"] != input_id:
                raise ValueError("项目输入已改变，请重新预览")
            book = _load_book(db, book_id)
            if book.revision != expected_revision or book.head != expected_head:
                raise ValueError("导演本已改变，请重新预览")
            revised = adopt_preview(book, valid_record, strict=True)
            new_revision = revised.revision
            new_head = revised.head
            db.execute(
                """INSERT INTO director_versions(book_id, revision, head, parent_head, record)
                    VALUES(?, ?, ?, ?, ?)""",
                (
                    book_id,
                    new_revision,
                    new_head,
                    expected_head,
                    _dump_model(valid_record),
                ),
            )
            updated = db.execute(
                """UPDATE director_books SET revision = ?, head = ?
                    WHERE book_id = ? AND revision = ? AND head = ?""",
                (new_revision, new_head, book_id, expected_revision, expected_head),
            )
            if updated.rowcount != 1:
                raise ValueError("导演本已被其他提交修改，请重新预览")
            db.execute("DELETE FROM shot_projections WHERE book_id = ?", (book_id,))
            db.execute(
                """INSERT INTO operation_receipts(instance_id, project_id, operation_id,
                    book_id, request_digest, review_id, previous_revision, previous_head,
                    revision, head, receipt)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    instance_id,
                    project_id,
                    operation_id,
                    book_id,
                    request_digest,
                    review_id,
                    expected_revision,
                    expected_head,
                    new_revision,
                    new_head,
                    receipt_json,
                ),
            )
            return OperationCommit(receipt_json, False)

    def verify(self) -> None:
        with self._connection() as db, _read(db):
            integrity = [tuple(row) for row in db.execute("PRAGMA integrity_check")]
            if integrity != [("ok",)]:
                raise ValueError("工作区数据库完整性检查未通过")
            if db.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError("工作区数据库外键检查未通过")
            _verify_core_data(db)
            _verify_operations(db)
            _verify_projections(db)
            _verify_tasks(db)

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
        _runtime_check()
        source_path = _existing_path(backup)
        requested = _validate_path_shape(Path(destination))
        if requested == source_path:
            raise ValueError("恢复目标不能是备份本身")
        target = _new_path(requested)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".jiang-workspace-", suffix=".tmp", dir=target.parent
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        source_db: sqlite3.Connection | None = None
        target_db: sqlite3.Connection | None = None
        try:
            source_db = _open_raw(source_path, "rw")
            _configure_connection(source_db)
            _validate_existing_journal(source_db)
            source_version = _validate_schema_version(source_db)
            with _read(source_db):
                integrity = [tuple(row) for row in source_db.execute("PRAGMA integrity_check")]
                if integrity != [("ok",)]:
                    raise ValueError("备份数据库完整性检查未通过")
                if source_db.execute("PRAGMA foreign_key_check").fetchall():
                    raise ValueError("备份数据库外键检查未通过")
                _verify_core_data(source_db)
                if source_version >= 2:
                    _verify_operations(source_db)
                if source_version >= 3:
                    _verify_projections(source_db)
                if source_version >= 4:
                    _verify_tasks(source_db)
            target_db = _open_raw(temporary, "rw")
            source_db.backup(target_db, pages=64)
            source_db.close()
            source_db = None
            _configure_connection(target_db)
            with _write(target_db):
                current = _validate_schema_version(target_db)
                if current != source_version:
                    raise ValueError("备份数据库结构在恢复时改变")
                for migration in _MIGRATIONS:
                    if migration.version <= current:
                        continue
                    for statement in migration.statements:
                        target_db.execute(statement)
                    target_db.execute(
                        "INSERT INTO schema_migrations(version, checksum) VALUES(?, ?)",
                        (migration.version, migration.checksum),
                    )
                target_db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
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
            if source_db is not None:
                source_db.close()
            if target_db is not None:
                target_db.close()
            _cleanup(temporary)
            raise

    @classmethod
    def migrate(cls, path: str | Path, *, backup: str | Path | None = None) -> MigrationResult:
        """Upgrade an older schema in place; make a verified snapshot first."""
        _runtime_check()
        source_path = _existing_path(path)
        backup_target: Path | None = None
        db: sqlite3.Connection | None = None
        try:
            db = _open_raw(source_path, "rw")
            _configure_connection(db)
            _validate_existing_journal(db)
            version = _validate_schema_version(db)
            if version == SCHEMA_VERSION:
                return MigrationResult(version, version, None)
            if backup is None:
                backup_target = _new_path(
                    source_path.with_name(f"{source_path.name}.v{version}.backup.sqlite")
                )
            else:
                requested = _validate_path_shape(Path(backup))
                if requested == source_path:
                    raise ValueError("迁移备份不能覆盖当前工作区数据库")
                backup_target = _new_path(requested)
            # Hold the single writer slot across snapshot and DDL. The snapshot itself is
            # taken through a second reader so it never waits on the write transaction.
            with _write(db):
                current = _validate_schema_version(db)
                if current != version:
                    raise ValueError("工作区数据库已改变，请重新迁移")
                integrity = [tuple(row) for row in db.execute("PRAGMA integrity_check")]
                if integrity != [("ok",)]:
                    raise ValueError("工作区数据库完整性检查未通过")
                if db.execute("PRAGMA foreign_key_check").fetchall():
                    raise ValueError("工作区数据库外键检查未通过")
                _verify_core_data(db)
                if version >= 2:
                    _verify_operations(db)
                if version >= 3:
                    _verify_projections(db)
                if version >= 4:
                    _verify_tasks(db)
                _snapshot_from_path(source_path, backup_target)
                _verify_snapshot(backup_target, version)
                for migration in _MIGRATIONS:
                    if migration.version <= version:
                        continue
                    for statement in migration.statements:
                        db.execute(statement)
                    db.execute(
                        "INSERT INTO schema_migrations(version, checksum) VALUES(?, ?)",
                        (migration.version, migration.checksum),
                    )
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            db.close()
            db = None
            migrated = cls(source_path)
            migrated.verify()
            return MigrationResult(version, SCHEMA_VERSION, backup_target)
        except sqlite3.Error as exc:
            raise ValueError(_database_error(exc)) from None
        finally:
            if db is not None:
                db.close()


def _snapshot_database(source: sqlite3.Connection, target: Path) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".jiang-workspace-", suffix=".tmp", dir=target.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    target_db: sqlite3.Connection | None = None
    try:
        target_db = _open_raw(temporary, "rw")
        source.backup(target_db, pages=64)
        mode = (target_db.execute("PRAGMA journal_mode=DELETE").fetchone() or (None,))[0]
        if mode != "delete":
            raise ValueError("无法生成单文件一致的数据库快照")
        target_db.close()
        target_db = None
        _publish(temporary, target)
    except BaseException:
        if target_db is not None:
            target_db.close()
        _cleanup(temporary)
        raise


def _snapshot_from_path(source_path: Path, target: Path) -> None:
    source = _open_raw(source_path, "rw")
    try:
        _configure_connection(source)
        _snapshot_database(source, target)
    finally:
        source.close()


def _verify_snapshot(target: Path, expected_version: int) -> None:
    """A migration backup must be valid and still at the source schema before changing it."""
    db = _open_raw(target, "rw")
    try:
        _configure_connection(db)
        actual = _validate_schema_version(db)
        if actual != expected_version:
            raise ValueError("迁移前备份的结构版本与源工作区不一致")
        with _read(db):
            integrity = [tuple(row) for row in db.execute("PRAGMA integrity_check")]
            if integrity != [("ok",)]:
                raise ValueError("迁移前备份完整性检查未通过")
            if db.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError("迁移前备份外键检查未通过")
            _verify_core_data(db)
            if actual >= 2:
                _verify_operations(db)
            if actual >= 3:
                _verify_projections(db)
            if actual >= 4:
                _verify_tasks(db)
    finally:
        db.close()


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
