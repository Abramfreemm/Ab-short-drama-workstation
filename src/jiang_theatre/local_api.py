"""Loopback-only local HTTP API for one explicitly opened SQLite workspace.

The transport maps a small set of existing application use cases. It never
accepts a workspace path, SQL, a media root, or a model approval from a request.
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import ValidationError

from jiang_theatre import __version__
from jiang_theatre.director import DirectorSheet
from jiang_theatre.grading_cli import json_text
from jiang_theatre.security import parse_json
from jiang_theatre.storage import TaskAttempt, TaskStatus, WorkspaceStore
from jiang_theatre.workbench import ChangePreview
from jiang_theatre.workbench.service import Confirm
from jiang_theatre.workbench.sqlite import SqliteWorkbench

MAX_BODY = 4 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _is_loopback(host: str) -> bool:
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def _host_headers(host: str, port: int) -> set[str]:
    if ":" in host:
        values = {f"[{host}]:{port}", f"localhost:{port}"}
    else:
        values = {f"{host}:{port}", f"localhost:{port}"}
    if port == 80:
        values |= {host, "localhost"}
    return values


def _origins(hosts: set[str]) -> set[str]:
    return {f"http://{value}" for value in hosts}


def _is_lower_hex(value: str, length: int) -> bool:
    return len(value) == length and all(char in "0123456789abcdef" for char in value)


def _attempt_view(attempt: TaskAttempt) -> dict[str, Any]:
    data = asdict(attempt)
    data.pop("worker_token", None)
    return data


def _project_view(project: Any) -> dict[str, Any]:
    return {
        "id": project.id,
        "title": project.title,
        "pinned": project.pinned,
        "created_at": project.created_at.isoformat(),
        "updated_at": project.updated_at.isoformat(),
    }


class _Handler(BaseHTTPRequestHandler):
    server: _ApiHTTPServer
    server_version = "JiangTheatre"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_json(self, status: int, payload: object) -> None:
        data = (
            json_text(payload)
            if isinstance(payload, dict)
            else json.dumps(
                payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
            )
            + "\n"
        )
        body = data.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _fail(self, error: ApiError) -> None:
        self._send_json(
            error.status,
            {"error": {"code": error.code, "message": error.message}},
        )

    def _guard(self) -> None:
        app = self.server.app
        if self.headers.get("Host") not in app.host_headers:
            raise ApiError(403, "host_forbidden", "Host 不在允许的本机地址")
        origin = self.headers.get("Origin")
        if origin is not None and origin not in app.origins:
            raise ApiError(403, "origin_forbidden", "Origin 不在允许的本机来源")
        site = self.headers.get("Sec-Fetch-Site")
        if site is not None and site not in ("same-origin", "none"):
            raise ApiError(403, "origin_forbidden", "跨站请求不被接受")
        authorization = self.headers.get("Authorization")
        if authorization is None or not authorization.startswith("Bearer "):
            raise ApiError(401, "authentication_required", "需要本机 API 令牌")
        if not secrets.compare_digest(authorization[7:], app.token):
            raise ApiError(401, "authentication_failed", "API 令牌无效")

    def _json_body(self) -> dict[str, Any]:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise ApiError(415, "unsupported_media_type", "请求必须使用 application/json")
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            raise ApiError(411, "length_required", "请求缺少 Content-Length")
        try:
            length = int(length_header)
        except ValueError:
            raise ApiError(400, "invalid_length", "Content-Length 无效") from None
        if length < 0:
            raise ApiError(400, "invalid_length", "Content-Length 无效")
        if length > MAX_BODY:
            raise ApiError(413, "payload_too_large", "请求体超过本地 API 上限")
        raw = self.rfile.read(length)
        self._body_consumed = True
        if len(raw) != length:
            raise ApiError(400, "incomplete_body", "请求体不完整")
        try:
            payload = parse_json(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ApiError(400, "invalid_json", "请求体不是有效 JSON") from None
        if not isinstance(payload, dict):
            raise ApiError(400, "invalid_json", "请求体必须是 JSON 对象")
        return payload

    def _discard_body(self, method: str) -> None:
        if method != "POST" or getattr(self, "_body_consumed", False):
            return
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            return
        try:
            length = int(length_header)
        except ValueError:
            return
        if 0 <= length <= MAX_BODY:
            self.rfile.read(length)
        self._body_consumed = True

    def _dispatch(self, method: str) -> None:
        self._body_consumed = False
        try:
            self._guard()
            status, payload = self._route(method)
        except ApiError as error:
            self._discard_body(method)
            self._fail(error)
        except ValidationError:
            self._discard_body(method)
            self._fail(ApiError(422, "validation_failed", "数据契约校验失败"))
        except ValueError as error:
            self._discard_body(method)
            message = str(error) or "请求无效"
            if "不存在" in message:
                self._fail(ApiError(404, "not_found", message))
            elif any(
                key in message
                for key in (
                    "过期",
                    "已改变",
                    "重新预览",
                    "已被其他",
                    "其他执行者",
                    "租约",
                    "已结束",
                    "状态已改变",
                )
            ):
                self._fail(ApiError(409, "conflict", message))
            else:
                self._fail(ApiError(400, "invalid_request", message))
        except Exception:
            self._discard_body(method)
            self._fail(ApiError(500, "internal_error", "本地 API 处理失败"))
        else:
            self._send_json(status, payload)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def _method_not_allowed(self) -> None:
        self._fail(ApiError(405, "method_not_allowed", "不支持该 HTTP 方法"))

    do_PUT = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_OPTIONS = _method_not_allowed
    do_HEAD = _method_not_allowed

    def _route(self, method: str) -> tuple[int, object]:
        app = self.server.app
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if "\x00" in path or "\\" in path or ".." in path.split("/"):
            raise ApiError(400, "invalid_path", "请求路径无效")
        segments = [part for part in path.split("/") if part]
        query = parse_qs(parsed.query, keep_blank_values=True)
        if method == "GET" and segments == ["v1", "health"]:
            return 200, {"ok": True, "version": __version__}
        if method == "GET" and segments == ["v1", "workspace"]:
            return 200, asdict(app.store.info())
        if method == "GET" and segments == ["v1", "projects"]:
            return 200, {"projects": [_project_view(p) for p in app.store.projects()]}
        if (
            method == "GET"
            and len(segments) == 4
            and segments[:2] == ["v1", "projects"]
            and segments[3] == "books"
        ):
            project_id = segments[2]
            if not _is_lower_hex(project_id, 32):
                raise ApiError(400, "invalid_project", "项目 ID 无效")
            books = app.store.books(project_id=project_id)
            return 200, {"books": [asdict(book) for book in books]}
        if len(segments) == 6 and segments[:2] == ["v1", "projects"] and segments[3] == "books":
            project_id, book_id = segments[2], segments[4]
            if segments[5] == "previews" and method == "POST":
                body = self._json_body()
                sheet = DirectorSheet.model_validate(body)
                review = SqliteWorkbench(app.store, project_id, book_id).preview(sheet)
                return 200, review.model_dump(mode="json", exclude_none=True)
            if segments[5] == "apply" and method == "POST":
                if app.confirm is None:
                    raise ApiError(403, "confirmation_required", "该 API 未配置受信的本机确认入口")
                body = self._json_body()
                preview_payload = body.get("preview")
                operation_id = body.get("operation_id")
                if not isinstance(preview_payload, dict) or not isinstance(operation_id, str):
                    raise ApiError(400, "invalid_request", "需要 preview 对象与 operation_id")
                preview = ChangePreview.model_validate(preview_payload)
                service = SqliteWorkbench(app.store, project_id, book_id, confirm=app.confirm)
                receipt = service.apply(preview, operation_id=operation_id)
                return 200, receipt.model_dump(mode="json", exclude_none=True)
            raise ApiError(404, "not_found", "未知接口")
        if len(segments) == 7 and segments[:2] == ["v1", "projects"]:
            project_id, book_id = segments[2], segments[4]
            if segments[3] != "books":
                raise ApiError(404, "not_found", "未知接口")
            if segments[5] == "shots" and method == "GET":
                try:
                    shot_id = int(segments[6])
                except ValueError:
                    raise ApiError(400, "invalid_shot", "镜头编号无效") from None
                view = SqliteWorkbench(app.store, project_id, book_id).shot(shot_id)
                return 200, view.model_dump(mode="json", exclude_none=True)
            raise ApiError(404, "not_found", "未知接口")
        if segments == ["v1", "tasks"]:
            if method == "GET":
                query_project = self._single(query, "project_id")
                query_status = self._single(query, "status")
                if query_status is not None and query_status not in (
                    "queued",
                    "running",
                    "succeeded",
                    "failed",
                    "cancelled",
                ):
                    raise ApiError(400, "invalid_status", "任务状态无效")
                tasks = app.store.tasks(
                    project_id=query_project, status=cast(TaskStatus | None, query_status)
                )
                return 200, {"tasks": [asdict(task) for task in tasks]}
            if method == "POST":
                body = self._json_body()
                task_project = body.get("project_id")
                task_book = body.get("book_id")
                task_type = body.get("type", "media-check")
                if not isinstance(task_project, str) or not isinstance(task_book, str):
                    raise ApiError(400, "invalid_request", "需要 project_id 与 book_id")
                if not isinstance(task_type, str):
                    raise ApiError(400, "invalid_request", "任务类型无效")
                task = app.store.create_task(task_project, task_book, task_type=task_type)
                return 201, asdict(task)
        if len(segments) == 3 and segments[:2] == ["v1", "tasks"] and method == "GET":
            task_id = segments[2]
            task = app.store.task(task_id)
            return 200, {
                "task": asdict(task),
                "attempts": [_attempt_view(a) for a in app.store.task_attempts(task_id)],
            }
        if len(segments) == 4 and segments[:2] == ["v1", "tasks"]:
            task_id, action = segments[2], segments[3]
            if action == "result" and method == "GET":
                attempt = self._attempt_number(query)
                raw = app.store.task_result(task_id, attempt)
                if raw is None:
                    raise ApiError(404, "not_found", "未找到任务结果")
                return 200, json.loads(raw)
            if action == "cancel" and method == "POST":
                return 200, asdict(app.store.cancel_task(task_id))
            if action == "retry" and method == "POST":
                return 200, asdict(app.store.retry_task(task_id))
        raise ApiError(404, "not_found", "未知接口")

    @staticmethod
    def _single(query: dict[str, list[str]], name: str) -> str | None:
        values = query.get(name)
        if values is None:
            return None
        if len(values) != 1:
            raise ApiError(400, "invalid_query", f"查询参数 {name} 只能出现一次")
        return values[0]

    def _attempt_number(self, query: dict[str, list[str]]) -> int | None:
        value = self._single(query, "attempt")
        if value is None:
            return None
        try:
            attempt = int(value)
        except ValueError:
            raise ApiError(400, "invalid_attempt", "任务尝试编号无效") from None
        if attempt < 1:
            raise ApiError(400, "invalid_attempt", "任务尝试编号无效")
        return attempt


class _ApiHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], app: LocalApiServer) -> None:
        self.app = app
        super().__init__(address, _Handler)


class LocalApiServer:
    """A single-workspace loopback server; the token is supplied by the host."""

    def __init__(
        self,
        store: WorkspaceStore,
        token: str,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        confirm: Confirm | None = None,
    ) -> None:
        if not isinstance(store, WorkspaceStore):
            raise ValueError("需要显式的本地 SQLite 工作区")
        if not isinstance(token, str) or len(token) < 16 or any(char.isspace() for char in token):
            raise ValueError("API 令牌至少 16 个非空白字符")
        if not _is_loopback(host):
            raise ValueError("本地 API 只允许回环监听地址")
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("端口无效")
        if confirm is not None and not callable(confirm):
            raise ValueError("确认入口必须是受信的本机回调")
        self.store = store
        self.token = token
        self.host = host
        self.confirm = confirm
        self._httpd = _ApiHTTPServer((host, port), self)
        actual_port = int(self._httpd.server_address[1])
        self.port = actual_port
        self.host_headers = _host_headers(host, actual_port)
        self.origins = _origins(self.host_headers)

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"

    def serve_forever(self) -> None:
        self._httpd.serve_forever(poll_interval=0.05)

    def shutdown(self) -> None:
        self._httpd.shutdown()

    def server_close(self) -> None:
        self._httpd.server_close()


def read_api_token(token_file: Path | None) -> str:
    if token_file is not None:
        token = token_file.read_text(encoding="utf-8").strip()
    else:
        token = os.environ.get("JIANG_API_TOKEN", "").strip()
    if len(token) < 16 or any(char.isspace() for char in token):
        raise ValueError("API 令牌缺失或无效；请使用 --token-file 或 JIANG_API_TOKEN")
    return token


def _serve(args: Any) -> int:
    store = WorkspaceStore(args.workspace)
    token = read_api_token(args.token_file)
    server = LocalApiServer(store, token, host=args.host, port=args.port)
    print(f"本地 API 已监听：{server.url}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def add_api_commands(parser: Any) -> None:
    commands = parser.add_subparsers(dest="action", required=True)
    serve = commands.add_parser("serve", help="启动单工作区、仅回环的本地 HTTP API")
    serve.add_argument("workspace", type=Path, help="显式 SQLite 工作区文件")
    serve.add_argument("--host", choices=["127.0.0.1", "::1"], default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument(
        "--token-file", type=Path, help="包含 API 令牌的本地文件；省略时读 JIANG_API_TOKEN"
    )
    serve.set_defaults(handler=_serve)
