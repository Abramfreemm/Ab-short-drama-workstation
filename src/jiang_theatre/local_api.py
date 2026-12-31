"""Loopback-only local HTTP API for one explicitly opened SQLite workspace.

The transport maps a small set of existing application use cases. It never
accepts a workspace path, SQL, a media root, or a model approval from a request.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import threading
from dataclasses import asdict
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import ValidationError

from jiang_theatre import __version__
from jiang_theatre.agent_panel import (
    LocalProposalStore,
    ProposalError,
    ProposalRequest,
    ProposalRunner,
    build_visible_context,
)
from jiang_theatre.director import DirectorSheet
from jiang_theatre.generation import (
    GenerationError,
    GenerationRegistry,
    GenerationRequest,
    GenerationService,
    GenerationUnavailable,
    LocalUploadCatalog,
)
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


def _history_entry(book: Any, number: int) -> dict[str, Any]:
    if number == 1:
        return {
            "revision": 1,
            "head": book.base_digest,
            "action": "基线",
            "reason": "",
            "shot_count": len(book.at(1).shots),
        }
    record = book.history[number - 2]
    sheet = record.sheet
    if sheet.shots:
        action = f"调整 C{sheet.shots[0].shot_id}"
    elif sheet.lock:
        action = f"锁定 C{sheet.lock[0]}"
    elif sheet.unlock:
        action = f"解锁 C{sheet.unlock[0]}"
    elif sheet.restore is not None:
        action = f"恢复 V{sheet.restore}"
    else:
        action = "修订"
    return {
        "revision": number,
        "head": record.head,
        "action": action,
        "reason": sheet.reason,
        "shot_count": len(book.at(number).shots),
    }


def _budget(record: Any) -> dict[str, Any]:
    import json

    raw: object = json.loads(record.budget)
    return raw if isinstance(raw, dict) else {}


def _prompt_from_record(record: Any) -> str:
    return str(_budget(record).get("prompt", "生成请求"))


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

    def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _guard_static(self) -> None:
        app = self.server.app
        if self.headers.get("Host") not in app.host_headers:
            raise ApiError(403, "host_forbidden", "Host 不在允许的本机地址")

    def _static_route(self, method: str) -> tuple[int, dict[str, str] | None] | None:
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if method != "GET":
            return None
        if path in ("/", "/app"):
            return 200, {"asset": "index.html"}
        if path in ("/assets/app.js", "/assets/app.css", "/assets/login.js"):
            return 200, {"asset": path.rsplit("/", 1)[1]}
        if path.startswith("/assets/"):
            raise ApiError(404, "not_found", "未知静态资源")
        return None

    def _static_asset(self) -> None:
        route = self._static_route("GET")
        if route is None:
            raise ApiError(404, "not_found", "未知静态资源")
        details = route[1]
        if details is None:
            raise ApiError(404, "not_found", "未知静态资源")
        asset = details["asset"]
        status, body, content_type = self.server.app.static_asset(asset)
        self._send_bytes(status, body, content_type)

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
        self._session_authenticated = False
        try:
            if self.headers.get("Host") not in self.server.app.host_headers:
                raise ApiError(403, "host_forbidden", "Host 不在允许的本机地址")
            parsed = urlsplit(self.path).path
            if self.server.app.web and not (method == "GET" or method == "POST"):
                raise ApiError(405, "method_not_allowed", "不支持该 HTTP 方法")
            if self.server.app.web and parsed == "/assets/login.js" and method == "GET":
                if self.headers.get("Host") not in self.server.app.host_headers:
                    raise ApiError(403, "host_forbidden", "Host 不在允许的本机地址")
                status, body, content_type = self.server.app.static_asset("login.js")
                self._send_bytes(status, body, content_type)
                return
            if self.server.app.web and parsed in (
                "/",
                "/app",
                "/assets/app.js",
                "/assets/app.css",
            ):
                if self.headers.get("Host") not in self.server.app.host_headers:
                    raise ApiError(403, "host_forbidden", "Host 不在允许的本机地址")
                if self.server.app.authenticate_session(self):
                    self._static_asset()
                    return
                if parsed in ("/", "/app"):
                    self._send_bytes(200, self.server.app.login_page(), "text/html; charset=utf-8")
                    return
                raise ApiError(401, "authentication_required", "需要本机会话令牌")
            if self.server.app.web and parsed == "/favicon.ico":
                self._send_bytes(204, b"", "image/x-icon")
                return
            if self.server.app.web and parsed.startswith("/assets/"):
                raise ApiError(404, "not_found", "未知静态资源")
            if self.server.app.web and parsed == "/v1/session" and method == "POST":
                self._session_login()
                return
            session_authenticated = self.server.app.authenticate_session(self)
            self._session_authenticated = session_authenticated
            if not session_authenticated:
                self._guard()
            if self.headers.get("Host") not in self.server.app.host_headers:
                raise ApiError(403, "host_forbidden", "Host 不在允许的本机地址")
            if self.server.app.web and parsed.startswith("/v1/session"):
                raise ApiError(404, "not_found", "未知接口")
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

    def _session_login(self) -> None:
        app = self.server.app
        if self.headers.get("Host") not in app.host_headers:
            raise ApiError(403, "host_forbidden", "Host 不在允许的本机地址")
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "text/plain":
            raise ApiError(415, "unsupported_media_type", "会话登录请求格式无效")
        length_text = self.headers.get("Content-Length")
        try:
            length = int(length_text) if length_text is not None else -1
        except ValueError:
            length = -1
        if not 0 < length <= 256:
            raise ApiError(400, "invalid_request", "会话令牌长度无效")
        raw = self.rfile.read(length)
        if not raw:
            raise ApiError(400, "invalid_request", "会话令牌为空")
        try:
            token = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ApiError(400, "invalid_request", "会话令牌无效") from None
        if (
            not isinstance(token, str)
            or not app.web_token
            or not secrets.compare_digest(token, app.web_token)
        ):
            raise ApiError(401, "authentication_failed", "本机会话令牌无效")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Set-Cookie", app._session_cookie(token))
        payload = json.dumps({"ok": True}, separators=(",", ":")).encode("utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)
        self.close_connection = True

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
        if method == "POST" and segments == ["v1", "projects"]:
            raise ApiError(405, "method_not_allowed", "不支持该 HTTP 方法")
        if method == "GET" and segments == ["v1", "health"]:
            return 200, {"ok": True, "version": __version__}
        if method == "GET" and segments == ["v1", "workspace"]:
            return 200, asdict(app.store.info())
        if method == "GET" and segments == ["v1", "projects"]:
            return 200, {"projects": [_project_view(p) for p in app.store.projects()]}
        if method == "GET" and len(segments) == 3 and segments[:2] == ["v1", "projects"]:
            project_id = segments[2]
            if not _is_lower_hex(project_id, 32):
                raise ApiError(400, "invalid_project", "项目 ID 无效")
            library = app.store.export_library(project_id=project_id)
            project = library.get(project_id)
            return 200, {"project": project.model_dump(mode="json")}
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
        if (
            len(segments) == 7
            and segments[:2] == ["v1", "projects"]
            and segments[3] == "books"
            and segments[5] == "shots"
            and method == "GET"
        ):
            project_id, book_id = segments[2], segments[4]
            try:
                shot_id = int(segments[6])
            except ValueError:
                raise ApiError(400, "invalid_shot", "镜头编号无效") from None
            view = SqliteWorkbench(app.store, project_id, book_id).shot(shot_id)
            return 200, view.model_dump(mode="json", exclude_none=True)
        if len(segments) == 6 and segments[:2] == ["v1", "projects"] and segments[3] == "books":
            project_id, book_id = segments[2], segments[4]
            if segments[5] in ("history", "export") and method != "GET":
                raise ApiError(405, "method_not_allowed", "不支持该 HTTP 方法")
            if segments[5] == "history" and method == "GET":
                if not _is_lower_hex(project_id, 32) or not _is_lower_hex(book_id, 64):
                    raise ApiError(400, "invalid_request", "项目或导演本 ID 无效")
                linked = app.store.linked_book(project_id, book_id)
                book = linked.book
                return 200, {
                    "project_id": project_id,
                    "book_id": book_id,
                    "revision": book.revision,
                    "head": book.head,
                    "shot_count": len(book.current.shots),
                    "entries": [
                        _history_entry(book, number) for number in range(1, book.revision + 1)
                    ],
                }
            if segments[5] == "export" and method == "GET":
                if not _is_lower_hex(project_id, 32) or not _is_lower_hex(book_id, 64):
                    raise ApiError(400, "invalid_request", "项目或导演本 ID 无效")
                return 200, app.store.linked_book(project_id, book_id).book.model_dump(
                    mode="json", exclude_none=True
                )
            if segments[5] == "previews" and method == "POST":
                body = self._json_body()
                sheet = DirectorSheet.model_validate(body)
                if not _is_lower_hex(project_id, 32) or not _is_lower_hex(book_id, 64):
                    raise ApiError(400, "invalid_request", "项目或导演本 ID 无效")
                review = SqliteWorkbench(app.store, project_id, book_id).preview(sheet)
                return 200, review.model_dump(mode="json", exclude_none=True)
            if segments[5] == "apply" and method == "POST":
                if app.confirm is None and not (
                    app.web and getattr(self, "_session_authenticated", False)
                ):
                    raise ApiError(403, "confirmation_required", "该 API 未配置受信的本机确认入口")
                body = self._json_body()
                preview_payload = body.get("preview")
                operation_id = body.get("operation_id")
                if not isinstance(preview_payload, dict) or not isinstance(operation_id, str):
                    raise ApiError(400, "invalid_request", "需要 preview 对象与 operation_id")
                preview = ChangePreview.model_validate(preview_payload)
                confirm: Confirm | None
                if app.web and getattr(self, "_session_authenticated", False):
                    if body.get("confirm_review") != preview.review_id:
                        raise ApiError(409, "confirmation_required", "请重新预览并确认该版本")
                    app.new_approval(preview, operation_id)
                    confirm = app._web_confirm_for_operation(operation_id)
                else:
                    confirm = app.confirm
                service = SqliteWorkbench(app.store, project_id, book_id, confirm=confirm)
                receipt = service.apply(preview, operation_id=operation_id)
                return 200, receipt.model_dump(mode="json", exclude_none=True)
            if segments[5] == "agent-proposals" and method == "POST":
                return 201, self._proposal_start(project_id, book_id, body=self._json_body())
            if segments[5] == "agent-proposals" and method == "GET":
                return 200, {"proposals": app.proposals.listing()}
            raise ApiError(404, "not_found", "未知接口")
        if (
            len(segments) == 7
            and segments[:2] == ["v1", "projects"]
            and segments[3] == "books"
            and segments[5] == "agent-proposals"
        ):
            return 200, self._proposal_get(segments[6])
        if (
            len(segments) == 8
            and segments[:2] == ["v1", "projects"]
            and segments[3] == "books"
            and segments[5] == "agent-proposals"
            and method == "POST"
        ):
            return 200, self._proposal_action(segments[6], segments[7])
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
        if segments == ["v1", "generation"]:
            if method == "GET":
                return 200, {"capabilities": app.generations.registry.describe()}
            if method == "POST":
                return 201, self._generation_create(body=self._json_body())
            raise ApiError(405, "method_not_allowed", "不支持该 HTTP 方法")
        if len(segments) >= 3 and segments[:2] == ["v1", "generation"]:
            if not (app.web and getattr(self, "_session_authenticated", False)):
                raise ApiError(403, "session_required", "外部生成需要本机会话")
            gen_action = segments[2]
            if gen_action == "requests" and method == "GET":
                requested_project = self._single(query, "project_id")
                query_kind = self._single(query, "kind")
                items = app.store.generation_requests(project_id=requested_project, kind=query_kind)
                return 200, {"requests": [asdict(item) for item in items]}
            if len(segments) == 3 and gen_action == "requests" and method == "POST":
                return 201, self._generation_create(body=self._json_body())
            if gen_action == "requests" and len(segments) == 4 and method == "GET":
                record = app.store.generation_request(segments[3])
                return 200, asdict(record)
            if len(segments) == 5 and gen_action == "requests" and method == "POST":
                request_id, verb = segments[3], segments[4]
                try:
                    if verb == "plan":
                        record = app.store.generation_request(request_id)
                        return 200, {
                            "request": asdict(record),
                            "plan": app.generations.plan(
                                GenerationRequest.model_validate(
                                    {
                                        "kind": record.kind,
                                        "project_id": record.project_id,
                                        "book_id": record.book_id,
                                        "prompt": _prompt_from_record(record),
                                        "max_cost": _budget(record)["max_cost"],
                                        "confirm_paid": _budget(record)["paid"],
                                        "approved_cost": _budget(record)["approved_cost"],
                                    }
                                )
                            ),
                        }
                    if verb == "submit":
                        if self.headers.get("Content-Length") is not None:
                            self._json_body()
                        return 202, asdict(app.generations.submit(request_id))
                    if verb == "reconcile":
                        return 200, asdict(app.generations.reconcile(request_id))
                    if verb == "reject":
                        return 200, asdict(app.generations.reject(request_id))
                    if verb == "cancel":
                        return 200, asdict(app.generations.cancel(request_id))
                except GenerationUnavailable as exc:
                    raise ApiError(503, exc.code, str(exc)) from None
                except GenerationError as exc:
                    raise ApiError(409, exc.code, str(exc)) from None
                raise ApiError(404, "not_found", "未知生成操作")
        raise ApiError(404, "not_found", "未知接口")

    def _generation_create(self, *, body: dict[str, Any]) -> dict[str, Any]:
        app = self.server.app
        if not app.web or not getattr(self, "_session_authenticated", False):
            raise ApiError(403, "session_required", "外部生成需要本机会话")
        body = dict(body)
        body.pop("adapter_command", None)
        try:
            request = GenerationRequest.model_validate(body)
        except ValidationError:
            raise ApiError(422, "validation_failed", "生成请求字段无效") from None
        try:
            record = app.generations.create(request)
        except GenerationUnavailable as exc:
            raise ApiError(503, exc.code, str(exc)) from None
        except GenerationError as exc:
            raise ApiError(409, exc.code, str(exc)) from None
        return asdict(record)

    def _proposal_start(
        self,
        project_id: str,
        book_id: str,
        *,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        app = self.server.app
        if not app.web or not getattr(self, "_session_authenticated", False):
            raise ApiError(403, "session_required", "Agent 面板需要本机会话")
        if not _is_lower_hex(project_id, 32) or not _is_lower_hex(book_id, 64):
            raise ApiError(400, "invalid_request", "项目或导演本 ID 无效")
        try:
            request = ProposalRequest.model_validate(
                {**body, "project_id": project_id, "book_id": book_id}
            )
        except ValidationError:
            raise ApiError(422, "validation_failed", "提案请求字段无效") from None
        if request.shot_id != body.get("shot_id") or request.expected_head != body.get(
            "expected_head"
        ):
            raise ApiError(400, "invalid_request", "提案上下文不完整")
        try:
            context = build_visible_context(app.store, request)
        except (ProposalError, ValueError) as exc:
            raise ApiError(409, "conflict", str(exc)) from None
        task = app.proposals.new_task(request, context)
        app.proposals.start_task(task["task_id"], request, context, app.proposal_runner)
        return app.proposals.get(task["task_id"]) or task

    def _proposal_get(self, proposal_id: str) -> dict[str, Any]:
        app = self.server.app
        if not app.web or not getattr(self, "_session_authenticated", False):
            raise ApiError(403, "session_required", "Agent 面板需要本机会话")
        found = app.proposals.get(proposal_id)
        if found is None:
            raise ApiError(404, "not_found", "提案不存在")
        return found

    def _proposal_action(self, proposal_id: str, action: str) -> dict[str, Any]:
        app = self.server.app
        if not app.web or not getattr(self, "_session_authenticated", False):
            raise ApiError(403, "session_required", "Agent 面板需要本机会话")
        if action not in {"cancel", "reject"}:
            raise ApiError(400, "invalid_request", "未知提案操作")
        try:
            if action == "cancel":
                return app.proposals.cancel(proposal_id)
            return app.proposals.reject(proposal_id)
        except ProposalError as exc:
            raise ApiError(409, "conflict", str(exc)) from None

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

    def refuse_pending(self) -> None:
        self.app.cancel_pending()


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
        web: bool = False,
        web_token: str | None = None,
        proposal_runner: ProposalRunner | None = None,
        generation_registry: GenerationRegistry | None = None,
        generation_uploads: LocalUploadCatalog | None = None,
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
        if web and (not isinstance(web_token, str) or len(web_token) < 32):
            raise ValueError("独立工作台需要至少 32 字符的本机会话令牌")
        self.store = store
        self.token = token
        self.web = web
        self.web_token = web_token
        self.host = host
        self.confirm = confirm
        self.proposal_runner = proposal_runner
        self.proposals = LocalProposalStore(store, proposal_runner)
        self.generations = GenerationService(
            store, generation_registry or GenerationRegistry(), generation_uploads
        )
        self._pending: dict[str, tuple[str, str]] = {}
        self._pending_lock = threading.Lock()
        self._httpd = _ApiHTTPServer((host, port), self)
        actual_port = int(self._httpd.server_address[1])
        self.port = actual_port
        self.host_headers = _host_headers(host, actual_port)
        self.origins = _origins(self.host_headers)

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"

    def _session_cookie(self, token: str) -> str:
        return f"jiang_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800"

    def authenticate_session(self, handler: Any) -> bool:
        if not self.web or not self.web_token:
            return False
        cookie = handler.headers.get("Cookie", "")
        found = ""
        for part in cookie.split(";"):
            name, _, value = part.strip().partition("=")
            if name == "jiang_session":
                found = value
        return bool(found) and secrets.compare_digest(found, self.web_token)

    def login_page(self) -> bytes:
        root = Path(__file__).parent / "workbench_ui"
        return (root / "login.html").read_bytes()

    def serve_forever(self) -> None:
        self._httpd.serve_forever(poll_interval=0.05)

    @staticmethod
    def _approval_key(preview: ChangePreview, operation_id: str) -> str:
        material = preview.review_id + "\n" + operation_id
        return sha256(material.encode("utf-8")).hexdigest()

    def _web_confirm_for_operation(self, operation_id: str) -> Confirm:
        def confirm(review: ChangePreview) -> str | None:
            with self._pending_lock:
                for item_key, (review_id, stored_operation) in self._pending.items():
                    if stored_operation == operation_id:
                        if review_id != review.review_id:
                            return None
                        del self._pending[item_key]
                        return review_id
            return None

        return confirm

    def new_approval(self, preview: ChangePreview, operation_id: str) -> str:
        if not self.web:
            raise ValueError("该 API 未启用独立工作台确认")
        key = self._approval_key(preview, operation_id)
        with self._pending_lock:
            if len(self._pending) >= 64:
                raise ValueError("待确认请求过多，请稍后重试")
            self._pending[key] = (preview.review_id, operation_id)
        return key

    def cancel_pending(self) -> None:
        with self._pending_lock:
            self._pending.clear()

    def static_asset(self, asset: str) -> tuple[int, bytes, str]:
        root = Path(__file__).parent / "workbench_ui"
        files = {
            "index.html": ("workbench.html", "text/html; charset=utf-8"),
            "app.js": ("workbench.js", "text/javascript; charset=utf-8"),
            "app.css": ("workbench.css", "text/css; charset=utf-8"),
            "login.js": ("login.js", "text/javascript; charset=utf-8"),
            "login.html": ("login.html", "text/html; charset=utf-8"),
        }
        item = files.get(asset)
        if item is None:
            raise ApiError(404, "not_found", "未知静态资源")
        source, content_type = item
        return 200, (root / source).read_bytes(), content_type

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


def _serve_workbench(args: Any) -> int:
    store = WorkspaceStore(args.workspace)
    token = read_api_token(args.token_file)
    web_token = secrets.token_urlsafe(32)
    runner = None
    if args.agent_command:
        from jiang_theatre.agent_panel import CommandProposalRunner

        runner = CommandProposalRunner(
            tuple(args.agent_command), cwd=args.agent_cwd, timeout=args.agent_timeout
        )
    generation_registry = None
    generation_uploads = None
    if any(getattr(args, f"generate_{kind}") for kind in ("image", "video", "audio")):
        from jiang_theatre.generation import CommandGenerationAdapter, GenerationRegistry

        generation_registry = GenerationRegistry()
        for kind in ("image", "video", "audio"):
            command = getattr(args, f"generate_{kind}")
            if command:
                generation_registry.register(
                    kind,
                    CommandGenerationAdapter(
                        kind=kind,
                        name=f"local-{kind}",
                        command=tuple(command),
                        timeout=args.agent_timeout,
                    ),
                    enabled=True,
                )
    if args.generation_upload_dir:
        generation_uploads = LocalUploadCatalog(Path(args.generation_upload_dir))
    server = LocalApiServer(
        store,
        token,
        host=args.host,
        port=args.port,
        web=True,
        web_token=web_token,
        proposal_runner=runner,
        generation_registry=generation_registry,
        generation_uploads=generation_uploads,
    )
    # The web route injects an operation-bound one-time confirmation; this
    # explicit callback only enables that route for this host.
    server.confirm = lambda review: None
    print(f"独立工作台：{server.url}/?session={web_token}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.cancel_pending()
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
    workbench = commands.add_parser("workbench", help="启动带本机网页工作台的只读/确认 API")
    workbench.add_argument("workspace", type=Path, help="显式 SQLite 工作区文件")
    workbench.add_argument("--host", choices=["127.0.0.1", "::1"], default="127.0.0.1")
    workbench.add_argument("--port", type=int, default=8765)
    workbench.add_argument(
        "--token-file", type=Path, help="包含 API 令牌的本地文件；省略时读 JIANG_API_TOKEN"
    )
    workbench.add_argument("--agent-command", nargs=argparse.REMAINDER, default=[])
    for kind in ("image", "video", "audio"):
        workbench.add_argument(f"--generate-{kind}", nargs=argparse.REMAINDER, default=[])
    workbench.add_argument("--generation-upload-dir", default=None)
    workbench.add_argument("--agent-cwd", default=None)
    workbench.add_argument("--agent-timeout", type=float, default=10.0)
    workbench.set_defaults(handler=_serve_workbench)
