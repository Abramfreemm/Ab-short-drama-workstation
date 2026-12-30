"""5D MCP stdio discovery and read-only tool calls from an external process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from typing import Any, cast

import pytest

import jiang_theatre
from jiang_theatre import (
    DirectorBook,
    DirectorSheet,
    ShotEdit,
    Subject,
    build_production_plan,
    start_direction,
)
from jiang_theatre.importers import read_document
from jiang_theatre.mcp_server import McpStdioServer
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore

FIXTURE = Path(__file__).parent / "fixtures" / "acting.md"


def _listener(book: DirectorBook) -> DirectorSheet:
    return DirectorSheet(
        expected_revision=book.revision,
        expected_head=book.head,
        reason="MCP 听者预览",
        shots=(ShotEdit(shot_id=6, subject=Subject(kind="listener", name="林晓"), angle="侧面"),),
    )


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[WorkspaceStore, Project, Any, DirectorBook]:
    text = read_document(FIXTURE).text
    project = Project.new("MCP 测试", script=text)
    store = WorkspaceStore.create(tmp_path / "studio.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    book = start_direction(build_production_plan(text, strict=True))
    summary = store.add_book(book, project_id=project.id)
    return store, project, summary, book


def _rpc(
    process: subprocess.Popen[str],
    payload: dict[str, Any],
) -> dict[str, Any] | None:
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
    process.stdin.flush()
    if "id" not in payload:
        return None
    line = process.stdout.readline()
    assert line, "MCP server closed stdout before responding"
    return cast(dict[str, Any], json.loads(line))


def test_stdio_client_discovers_and_calls_readonly_tools(workspace: tuple[Any, ...]) -> None:
    store, project, summary, book = workspace
    env = os.environ.copy()
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.Popen(  # nosec B603  # noqa: S603
        [sys.executable, "-m", "jiang_theatre.cli", "mcp", "serve", str(store.path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        initialized = _rpc(
            process,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test-client", "version": "1.0"},
                },
            },
        )
        assert initialized is not None
        result = initialized["result"]
        assert result["protocolVersion"] == "2025-06-18"
        assert result["serverInfo"]["name"] == "jiang-theatre"
        assert result["serverInfo"]["version"] == jiang_theatre.__version__
        assert result["capabilities"]["tools"]["listChanged"] is False
        assert _rpc(process, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

        listed = _rpc(process, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert listed is not None
        tools = listed["result"]["tools"]
        assert {tool["name"] for tool in tools} == {
            "list_projects",
            "list_books",
            "get_shot",
            "preview_shot_change",
        }
        assert all(tool["annotations"]["readOnlyHint"] is True for tool in tools)
        assert all(tool["inputSchema"]["additionalProperties"] is False for tool in tools)
        assert "apply" not in {tool["name"] for tool in tools}
        preview_schema = next(t for t in tools if t["name"] == "preview_shot_change")
        assert preview_schema["inputSchema"]["$defs"]

        called = _rpc(
            process,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "list_projects", "arguments": {}},
            },
        )
        assert called is not None and called["result"]["isError"] is False
        payload = called["result"]["structuredContent"]
        assert payload["projects"][0]["id"] == project.id
        assert "script" not in payload["projects"][0]

        called = _rpc(
            process,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "list_books",
                    "arguments": {"project_id": project.id},
                },
            },
        )
        assert (
            called is not None
            and called["result"]["structuredContent"]["books"][0]["book_id"] == summary.book_id
        )

        before = store.info()
        called = _rpc(
            process,
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "get_shot",
                    "arguments": {
                        "project_id": project.id,
                        "book_id": summary.book_id,
                        "shot_id": 6,
                    },
                },
            },
        )
        assert called is not None and called["result"]["isError"] is False
        shot = called["result"]["structuredContent"]
        assert shot["shot"]["shot_id"] == 6 and shot["revision"] == 1
        assert store.info() == before

        sheet = _listener(book).model_dump(mode="json", exclude_none=True)
        called = _rpc(
            process,
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "preview_shot_change",
                    "arguments": {
                        "project_id": project.id,
                        "book_id": summary.book_id,
                        "sheet": sheet,
                    },
                },
            },
        )
        assert called is not None and called["result"]["isError"] is False
        preview = called["result"]["structuredContent"]
        assert preview["review_id"] and preview["record"]["head"]
        assert store.book(summary.book_id) == book
        assert store.info() == before

        denied = _rpc(
            process,
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "apply", "arguments": {}},
            },
        )
        assert denied is not None and denied["error"]["code"] == -32602
        extra = _rpc(
            process,
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {
                    "name": "get_shot",
                    "arguments": {
                        "project_id": project.id,
                        "book_id": summary.book_id,
                        "shot_id": 6,
                        "path": "C:/outside",
                    },
                },
            },
        )
        assert extra is not None and extra["result"]["isError"] is True
        invalid = _rpc(
            process,
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {"name": "list_books", "arguments": {"project_id": "bad"}},
            },
        )
        assert invalid is not None and invalid["result"]["isError"] is True
    finally:
        if process.stdin is not None:
            process.stdin.close()
        process.wait(timeout=5)
        assert process.returncode == 0
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()


def test_mcp_initialization_parse_errors_and_protocol_errors(
    workspace: tuple[Any, ...],
) -> None:
    store, _, _, _ = workspace
    server = McpStdioServer(store)
    uninitialized = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert uninitialized is not None and uninitialized["error"]["code"] == -32002
    initialized = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "initialize",
            "params": {"protocolVersion": "unknown", "capabilities": {}},
        }
    )
    assert initialized is not None and initialized["result"]["protocolVersion"] == "2025-06-18"
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    bad_params = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "list_projects", "arguments": []},
        }
    )
    assert bad_params is not None and bad_params["error"]["code"] == -32602
    unknown = server.handle({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
    assert unknown is not None and unknown["error"]["code"] == -32601
    resources = server.handle({"jsonrpc": "2.0", "id": 5, "method": "resources/list"})
    assert resources is not None and resources["error"]["code"] == -32601

    output = BytesIO()
    server.serve(stdin=BytesIO(b"{not-json\n"), stdout=output)
    parsed = json.loads(output.getvalue().decode("utf-8"))
    assert parsed["error"]["code"] == -32700


def test_mcp_server_rejects_non_workspace_and_has_no_shell_tool() -> None:
    with pytest.raises(ValueError, match="工作区"):
        McpStdioServer("not a workspace")  # type: ignore[arg-type]
    from jiang_theatre.mcp_server import _tool_definitions

    assert "shell" not in {tool["name"] for tool in _tool_definitions()}
    assert "apply" not in {tool["name"] for tool in _tool_definitions()}
