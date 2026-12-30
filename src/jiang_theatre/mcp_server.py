"""MCP stdio server exposing only read-only Jiang Theatre workbench tools.

The process receives one explicit workspace from its trusted host. Tool calls
cannot choose another path, execute SQL/shell, or approve/apply a revision.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, BinaryIO

from pydantic import BaseModel, ValidationError

from jiang_theatre import __version__
from jiang_theatre.director import DirectorSheet
from jiang_theatre.storage import WorkspaceStore
from jiang_theatre.workbench.sqlite import SqliteWorkbench

PREFERRED_PROTOCOL = "2025-06-18"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18"}


class McpError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _schema_for(model: type[BaseModel]) -> tuple[dict[str, Any], dict[str, Any]]:
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})
    return schema, definitions


def _tool_definitions() -> list[dict[str, Any]]:
    sheet_schema, sheet_defs = _schema_for(DirectorSheet)
    empty = {"type": "object", "properties": {}, "additionalProperties": False}
    annotations = {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }
    return [
        {
            "name": "list_projects",
            "description": "列出当前本地工作区中的项目摘要；不返回剧本、备注或参数。",
            "inputSchema": empty,
            "annotations": annotations,
        },
        {
            "name": "list_books",
            "description": "列出指定项目已关联的导演本版本摘要。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "pattern": "^[0-9a-f]{32}$",
                        "description": "完整项目 ID",
                    }
                },
                "required": ["project_id"],
                "additionalProperties": False,
            },
            "annotations": annotations,
        },
        {
            "name": "get_shot",
            "description": "读取当前导演版本的一个摄影镜视图，字段与 5A ShotView 相同；可命中 5B.3 投影，缺失时完整重放。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                    "book_id": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                    "shot_id": {"type": "integer", "minimum": 1},
                },
                "required": ["project_id", "book_id", "shot_id"],
                "additionalProperties": False,
            },
            "annotations": annotations,
        },
        {
            "name": "preview_shot_change",
            "description": "预览单个摄影修订、加锁、解锁或恢复的影响；只计算并返回 5A ChangePreview，不写数据库，也不代表批准。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                    "book_id": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                    "sheet": sheet_schema,
                },
                "required": ["project_id", "book_id", "sheet"],
                "additionalProperties": False,
                "$defs": sheet_defs,
            },
            "annotations": annotations,
        },
    ]


def _hex(value: object, length: int) -> str:
    if (
        not isinstance(value, str)
        or len(value) != length
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise ValueError("项目 ID 或导演本 ID 无效")
    return value


def _object(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("工具参数必须是对象")
    return value


def _only(arguments: dict[str, Any], allowed: set[str]) -> None:
    extra = set(arguments) - allowed
    if extra:
        raise ValueError("工具参数包含未声明字段")


def _text_payload(payload: object) -> dict[str, Any]:
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                )
                + "\n",
            }
        ],
        "isError": False,
        "structuredContent": payload,
    }


def _error_payload(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": "错误：" + message}], "isError": True}


class McpStdioServer:
    """JSON-RPC 2.0 MCP server over newline-delimited stdio; read tools only."""

    def __init__(self, store: WorkspaceStore) -> None:
        if not isinstance(store, WorkspaceStore):
            raise ValueError("需要显式的本地 SQLite 工作区")
        self.store = store
        self.initialized = False
        self.protocol_version = PREFERRED_PROTOCOL

    def handle(self, message: object) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return self._error(None, -32600, "Invalid Request")
        jsonrpc = message.get("jsonrpc")
        method = message.get("method")
        has_id = "id" in message
        request_id = message.get("id")
        if jsonrpc != "2.0" or not isinstance(method, str):
            return self._error(request_id if has_id else None, -32600, "Invalid Request")
        params = message.get("params", {})
        if not isinstance(params, dict):
            if not has_id:
                return None
            return self._error(request_id, -32602, "Invalid params")
        if not has_id:
            if method == "notifications/initialized":
                self.initialized = True
            return None
        try:
            result = self._call(method, params)
        except McpError as error:
            return self._error(request_id, error.code, error.message)
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    @staticmethod
    def _error(request_id: object, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    def _call(self, method: str, params: dict[str, Any]) -> object:
        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if requested in SUPPORTED_PROTOCOLS else PREFERRED_PROTOCOL
            self.protocol_version = str(version)
            self.initialized = True
            return {
                "protocolVersion": self.protocol_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "jiang-theatre", "version": __version__},
                "instructions": "只读工具：单镜查询和变更影响预览不会写入导演本；确认提交在工作台由用户完成。",
            }
        if method == "ping":
            return {}
        if not self.initialized:
            raise McpError(-32002, "Server not initialized")
        if method == "tools/list":
            return {"tools": _tool_definitions()}
        if method == "tools/call":
            return self._call_tool(params)
        raise McpError(-32601, "Method not found")

    def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str):
            raise McpError(-32602, "Invalid params: tool name required")
        try:
            arguments = _object(params.get("arguments", {}))
        except ValueError as error:
            raise McpError(-32602, str(error)) from None
        try:
            if name == "list_projects":
                _only(arguments, set())
                projects = self.store.projects()
                return _text_payload(
                    {
                        "projects": [
                            {
                                "id": project.id,
                                "title": project.title,
                                "pinned": project.pinned,
                                "created_at": project.created_at.isoformat(),
                                "updated_at": project.updated_at.isoformat(),
                            }
                            for project in projects
                        ]
                    }
                )
            if name == "list_books":
                _only(arguments, {"project_id"})
                project_id = _hex(arguments.get("project_id"), 32)
                books = self.store.books(project_id=project_id)
                return _text_payload({"books": [asdict(book) for book in books]})
            if name == "get_shot":
                _only(arguments, {"project_id", "book_id", "shot_id"})
                project_id = _hex(arguments.get("project_id"), 32)
                book_id = _hex(arguments.get("book_id"), 64)
                shot_id = arguments.get("shot_id")
                if type(shot_id) is not int or shot_id < 1:
                    raise ValueError("镜头编号无效")
                view = SqliteWorkbench(self.store, project_id, book_id).shot(shot_id)
                return _text_payload(view.model_dump(mode="json", exclude_none=True))
            if name == "preview_shot_change":
                _only(arguments, {"project_id", "book_id", "sheet"})
                project_id = _hex(arguments.get("project_id"), 32)
                book_id = _hex(arguments.get("book_id"), 64)
                sheet = DirectorSheet.model_validate(arguments.get("sheet"))
                preview = SqliteWorkbench(self.store, project_id, book_id).preview(sheet)
                return _text_payload(preview.model_dump(mode="json", exclude_none=True))
        except (ValidationError, ValueError, OSError) as error:
            return _error_payload(str(error) or "工具执行失败")
        raise McpError(-32602, "Unknown tool")

    def serve(self, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
        source = sys.stdin.buffer if stdin is None else stdin
        target = sys.stdout.buffer if stdout is None else stdout
        for raw in source:
            if not raw.strip():
                continue
            try:
                message = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                response: object = self._error(None, -32700, "Parse error")
            else:
                response = self.handle(message)
            if response is None:
                continue
            target.write(
                (
                    json.dumps(
                        response,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                        allow_nan=False,
                    )
                    + "\n"
                ).encode("utf-8")
            )
            target.flush()
        return 0


def _serve(args: Any) -> int:
    store = WorkspaceStore(args.workspace)
    return McpStdioServer(store).serve()


def add_mcp_commands(parser: Any) -> None:
    commands = parser.add_subparsers(dest="action", required=True)
    serve = commands.add_parser("serve", help="在 stdio 上运行只读 MCP 工具服务器")
    serve.add_argument("workspace", type=Path, help="显式 SQLite 工作区文件")
    serve.set_defaults(handler=_serve)
