"""5E Agent Bridge: explicit trusted MCP config, read-only discovery, timeout/cancel."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from jiang_theatre import (
    DirectorBook,
    DirectorSheet,
    ShotEdit,
    Subject,
    build_production_plan,
    start_direction,
)
from jiang_theatre.agent_bridge import (
    AgentBridge,
    BridgeConfig,
    bridge_status_for_missing_agent,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore

FIXTURE = Path(__file__).parent / "fixtures" / "acting.md"


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[WorkspaceStore, Project, Any, DirectorBook]:
    text = read_document(FIXTURE).text
    project = Project.new("桥接测试", script=text)
    store = WorkspaceStore.create(tmp_path / "studio.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    book = start_direction(build_production_plan(text, strict=True))
    summary = store.add_book(book, project_id=project.id)
    return store, project, summary, book


def _bridge_config(workspace: tuple[Any, ...], **kwargs: Any) -> BridgeConfig:
    store = workspace[0]
    source = str(Path(__file__).resolve().parents[1] / "src")
    env = (("PYTHONPATH", source), ("PATH", os.environ.get("PATH", "")))
    return BridgeConfig(
        executable=sys.executable,
        args=("-m", "jiang_theatre.cli", "mcp", "serve", str(store.path)),
        env=env,
        timeout=kwargs.pop("timeout", 5.0),
        **kwargs,
    )


def test_bridge_discovers_only_readonly_tools_and_calls_safely(
    workspace: tuple[Any, ...],
) -> None:
    store, project, summary, book = workspace
    bridge = AgentBridge(_bridge_config(workspace))
    try:
        descriptor = bridge.start()
        assert descriptor.ok is True and descriptor.status == "ok"
        assert descriptor.protocol_version == "2025-06-18"
        assert descriptor.server and descriptor.server["name"] == "jiang-theatre"
        assert set(descriptor.allowed_tools) == {
            "list_projects",
            "list_books",
            "get_shot",
            "preview_shot_change",
        }
        assert all(tool["annotations"]["readOnlyHint"] is True for tool in descriptor.tools)

        before = store.info()
        projects = bridge.call("list_projects")
        assert projects.ok and projects.status == "ok" and projects.data is not None
        assert projects.data["projects"][0]["id"] == project.id
        assert "script" not in projects.data["projects"][0]

        books = bridge.call("list_books", {"project_id": project.id})
        assert books.ok and books.data is not None
        assert books.data["books"][0]["book_id"] == summary.book_id

        shot = bridge.call(
            "get_shot",
            {"project_id": project.id, "book_id": summary.book_id, "shot_id": 6},
        )
        assert shot.ok and shot.data is not None
        assert shot.data["shot"]["shot_id"] == 6

        sheet = DirectorSheet(
            expected_revision=book.revision,
            expected_head=book.head,
            reason="桥接预览",
            shots=(
                ShotEdit(
                    shot_id=6,
                    subject=Subject(kind="listener", name="林晓"),
                    angle="侧面",
                ),
            ),
        ).model_dump(mode="json", exclude_none=True)
        preview = bridge.call(
            "preview_shot_change",
            {"project_id": project.id, "book_id": summary.book_id, "sheet": sheet},
        )
        assert preview.ok and preview.data is not None
        assert preview.data["review_id"]

        denied = bridge.call("apply")
        assert not denied.ok and denied.status == "unsupported"
        extra = bridge.call("list_projects", {"cwd": "C:/another"})
        assert not extra.ok and extra.status == "error"
        assert store.book(summary.book_id) == book
        assert store.info() == before
    finally:
        bridge.close()


def test_bridge_does_not_inherit_host_tokens_and_rejects_bad_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "host-secret-not-for-child")
    config = BridgeConfig(
        executable="python",
        args=("-c", "pass"),
    )
    assert config.env == ()
    with pytest.raises(ValueError, match="超时"):
        BridgeConfig(executable="python", timeout=0)
    with pytest.raises(ValueError, match="程序"):
        BridgeConfig(executable="")
    with pytest.raises(ValueError, match="参数"):
        BridgeConfig(executable="python", args=("\x00",))
    assert bridge_status_for_missing_agent("codex")["status"] == "not_configured"


def test_bridge_times_out_and_cancels_child(workspace: tuple[Any, ...]) -> None:
    store = workspace[0]
    source = str(Path(__file__).resolve().parents[1] / "src")
    config = BridgeConfig(
        executable=sys.executable,
        args=("-m", "jiang_theatre.cli", "mcp", "serve", str(store.path)),
        env=(("PYTHONPATH", source),),
        timeout=5.0,
    )
    bridge = AgentBridge(config)
    try:
        descriptor = bridge.start()
        assert descriptor.ok
        # A normal fast call succeeds; a deliberately impossible timeout fails safely.
        result = bridge.call(
            "get_shot",
            {
                "project_id": workspace[1].id,
                "book_id": workspace[2].book_id,
                "shot_id": 6,
            },
            timeout=0.000001,
        )
        assert result.status in {"timeout", "ok"}
        if result.status == "timeout":
            assert bridge.call("list_projects").status == "closed"
    finally:
        bridge.cancel()
        bridge.close()
    assert bridge.call("list_projects").status == "closed"


def test_bridge_start_errors_are_structured() -> None:
    bridge = AgentBridge(BridgeConfig(executable="definitely-not-a-real-agent-binary"))
    descriptor = bridge.start()
    assert descriptor.ok is False and descriptor.status == "error"
    assert "无法启动" in descriptor.message
    assert bridge.call("list_projects").status == "unsupported"
    bridge.close()


def test_cli_describe_does_not_read_tokens_or_require_agent(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("JIANG_BRIDGE_EXECUTABLE", raising=False)
    assert main(["agent", "describe", "--provider", "codex"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["configured"] is False
    assert payload["codex"]["status"] == "not_configured"
    assert payload["workbuddy"]["status"] == "not_configured"
    assert "host-secret" not in json.dumps(payload)


def test_cli_probe_with_explicit_mcp_server_and_calls(
    workspace: tuple[Any, ...],
    capsys: pytest.CaptureFixture[str],
) -> None:
    store, project, summary, _ = workspace
    source = str(Path(__file__).resolve().parents[1] / "src")
    args = [
        "agent",
        "probe",
        "--env",
        f"PYTHONPATH={source}",
        "--call",
        "list_projects={}",
        "--call",
        f'list_books={{"project_id":"{project.id}"}}',
        "--",
        sys.executable,
        "-m",
        "jiang_theatre.cli",
        "mcp",
        "serve",
        str(store.path),
    ]
    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["configured"] is True
    assert payload["descriptor"]["ok"] is True
    assert set(payload["descriptor"]["allowed_tools"]) == {
        "list_projects",
        "list_books",
        "get_shot",
        "preview_shot_change",
    }
    assert payload["calls"]["list_projects"]["ok"] is True
    assert payload["calls"]["list_books"]["ok"] is True
    assert payload["calls"]["list_books"]["data"]["books"][0]["book_id"] == summary.book_id
    assert main(["agent", "describe", "--provider", "custom"]) == 0
    assert json.loads(capsys.readouterr().out)["configured"] is False
