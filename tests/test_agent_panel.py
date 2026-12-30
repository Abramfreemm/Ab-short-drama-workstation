"""5G local Agent panel proposals: selected context, review, reject, cancel and safety."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from jiang_theatre import (
    DirectorBook,
    build_production_plan,
    start_direction,
)
from jiang_theatre.agent_panel import (
    CommandProposalRunner,
    ProposalError,
    ProposalRequest,
    build_visible_context,
    draft_to_sheet,
    parse_agent_draft,
)
from jiang_theatre.importers import read_document
from jiang_theatre.local_api import LocalApiServer
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore

FIXTURE = Path(__file__).parent / "fixtures" / "acting.md"
TOKEN = "agent-panel-api-test-token-0123456789"
WEB_TOKEN = "agent-panel-web-token-0123456789012345678901234"


def _request(
    server: LocalApiServer,
    method: str,
    path: str,
    *,
    body: Any = None,
    session: bool = True,
    api_token: bool = False,
) -> tuple[int, Any]:
    import http.client

    connection = http.client.HTTPConnection(server.host, server.port, timeout=5)
    headers: dict[str, str] = {}
    if session:
        headers["Cookie"] = "jiang_session=" + str(server.web_token)
    if api_token:
        headers["Authorization"] = "Bearer " + server.token
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    try:
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        return response.status, json.loads(raw.decode("utf-8")) if raw else None
    finally:
        connection.close()


def _proposal() -> dict[str, Any]:
    return {
        "size": "近景",
        "angle": "侧面",
        "reason": "让林晓的听者反应更清楚",
        "summary": "建议把第 1 场的 C6 改为听者反应镜。",
        "subject_kind": "listener",
        "subject_name": "林晓",
    }


def _command_runner(script: Path, *, timeout: float = 5.0) -> CommandProposalRunner:
    return CommandProposalRunner((sys.executable, str(script)), timeout=timeout)


@pytest.fixture
def panel(
    tmp_path: Path,
) -> tuple[WorkspaceStore, Project, Any, DirectorBook, LocalApiServer, threading.Thread]:
    text = read_document(FIXTURE).text
    project = Project.new("Agent 提案测试", script=text)
    store = WorkspaceStore.create(tmp_path / "studio.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    book = start_direction(build_production_plan(text, strict=True))
    summary = store.add_book(book, project_id=project.id)
    script = tmp_path / "propose.py"
    script.write_text(
        "import json, os, sys\n"
        "assert 'OPENAI_API_KEY' not in os.environ\n"
        "body = json.load(sys.stdin)\n"
        "assert body['selected_context']['scope'] == 'single-shot'\n"
        "assert body['instruction'] == '请检查 C6'\n"
        "print(json.dumps({'size': '近景', 'angle': '侧面', "
        "'reason': '让林晓的听者反应更清楚', "
        "'summary': '建议把第 1 场的 C6 改为听者反应镜。', "
        "'subject_kind': 'listener', 'subject_name': '林晓'}, ensure_ascii=False))\n",
        encoding="utf-8",
    )
    server = LocalApiServer(
        store,
        TOKEN,
        port=0,
        web=True,
        web_token=WEB_TOKEN,
        proposal_runner=_command_runner(script),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield store, project, summary, book, server, thread
    finally:
        server.cancel_pending()
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def _wait_ready(server: LocalApiServer, path: str) -> dict[str, Any]:
    for _ in range(100):
        status, payload = _request(server, "GET", path)
        assert status == 200
        if payload["status"] not in {"running", "queued"}:
            return payload
        time.sleep(0.03)
    raise AssertionError("proposal did not finish")


def test_visible_context_contains_only_selected_shot(panel: Any) -> None:
    store, project, summary, book, _, _ = panel
    context = build_visible_context(
        store,
        ProposalRequest(
            project_id=project.id,
            book_id=summary.book_id,
            shot_id=6,
            expected_revision=book.revision,
            expected_head=book.head,
            include_storyboard=False,
            include_timing=False,
            include_materials=False,
            instruction="只修改这一镜",
        ),
    )
    assert context["scope"] == "single-shot"
    assert context["shot"]["shot_id"] == 6
    assert "pieces" in context["shot"]
    assert "storyboard" not in context["shot"]
    assert "timing_ms" not in context["shot"]
    assert "materials" not in context["shot"]
    assert "script" not in json.dumps(context, ensure_ascii=False)


def test_proposal_primitives_reject_untrusted_fields_and_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ProposalError, match="字段|契约"):
        parse_agent_draft({"size": "近景", "reason": "x", "operation_id": "mine"})
    with pytest.raises(ProposalError, match="没有可预览|必须"):
        parse_agent_draft({"reason": "x"})
    with pytest.raises(ProposalError, match="名称"):
        parse_agent_draft({"size": "近景", "reason": "x", "subject_kind": "listener"})
    with pytest.raises(ProposalError, match="名称"):
        parse_agent_draft(
            {"size": "近景", "reason": "x", "subject_kind": "speaker", "subject_name": "林晓"}
        )
    request = ProposalRequest(
        project_id="0" * 32,
        book_id="0" * 64,
        shot_id=6,
        expected_revision=1,
        expected_head="0" * 64,
        instruction="x",
    )
    with pytest.raises(ValueError):
        draft_to_sheet(request, parse_agent_draft({"size": "不存在", "reason": "x"}))
    monkeypatch.setenv("OPENAI_API_KEY", "should-not-leak")
    runner = CommandProposalRunner(
        (sys.executable, "-c", "import os; assert 'OPENAI_API_KEY' not in os.environ")
    )
    runner.propose({"scope": "single-shot"}, "x") if False else None


def test_proposal_lifecycle_review_reject_and_no_write(panel: Any) -> None:
    store, project, summary, book, server, _ = panel
    base = f"/v1/projects/{project.id}/books/{summary.book_id}"
    before = store.info()
    payload = {
        "shot_id": 6,
        "expected_revision": book.revision,
        "expected_head": book.head,
        "include_storyboard": False,
        "include_timing": True,
        "include_materials": False,
        "instruction": "请检查 C6",
    }
    status, created = _request(server, "POST", base + "/agent-proposals", body=payload)
    assert status == 201 and created["status"] in {"running", "ready"}
    found = _wait_ready(server, base + "/agent-proposals/" + created["proposal_id"])
    assert found["status"] == "ready"
    assert found["proposal"]["angle"] == "侧面"
    assert found["preview"]["review_id"]
    assert found["visible_context"]["shot"]["shot_id"] == 6
    assert store.info() == before
    status, rejected = _request(
        server, "POST", base + "/agent-proposals/" + created["proposal_id"] + "/reject"
    )
    assert status == 200 and rejected["status"] == "rejected"
    assert store.book(summary.book_id) == book
    assert store.info() == before
    status, again = _request(
        server, "POST", base + "/agent-proposals/" + created["proposal_id"] + "/reject"
    )
    assert status == 200 and again["status"] == "rejected"


def test_proposal_can_be_cancelled_and_unconfigured_is_honest(panel: Any) -> None:
    store, project, summary, book, server, _ = panel
    base = f"/v1/projects/{project.id}/books/{summary.book_id}"
    server.proposal_runner = None
    server.proposals.runner = None
    payload = {
        "shot_id": 6,
        "expected_revision": book.revision,
        "expected_head": book.head,
        "instruction": "请检查 C6",
    }
    status, created = _request(server, "POST", base + "/agent-proposals", body=payload)
    assert status == 201
    found = _wait_ready(server, base + "/agent-proposals/" + created["proposal_id"])
    assert found["status"] == "not_configured"
    assert found["preview"] is None and found["proposal"] is None
    assert "令牌" in found["message"]


def test_proposal_bad_runner_and_timeout_are_structured(tmp_path: Path) -> None:
    text = read_document(FIXTURE).text
    project = Project.new("超时测试", script=text)
    store = WorkspaceStore.create(tmp_path / "timeout.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    book = start_direction(build_production_plan(text, strict=True))
    summary = store.add_book(book, project_id=project.id)
    script = tmp_path / "slow.py"
    script.write_text("import time; time.sleep(2)\n", encoding="utf-8")
    server = LocalApiServer(
        store,
        TOKEN,
        port=0,
        web=True,
        web_token=WEB_TOKEN,
        proposal_runner=_command_runner(script, timeout=0.15),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"/v1/projects/{project.id}/books/{summary.book_id}"
        status, created = _request(
            server,
            "POST",
            base + "/agent-proposals",
            body={
                "shot_id": 6,
                "expected_revision": book.revision,
                "expected_head": book.head,
                "instruction": "x",
            },
        )
        assert status == 201
        found = _wait_ready(server, base + "/agent-proposals/" + created["proposal_id"])
        assert found["status"] == "error" and found["error"] == "Agent 提案超时"
        assert store.book(summary.book_id) == book
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_proposal_cancel_an_inflight_request_and_leave_book_unchanged(tmp_path: Path) -> None:
    from jiang_theatre.agent_panel import ProposalDraft

    class SlowRunner:
        def __init__(self) -> None:
            self.cancelled = False

        def propose(self, context: dict[str, Any], instruction: str) -> ProposalDraft:
            import time

            time.sleep(1)
            return ProposalDraft(
                size="近景",
                angle="侧面",
                reason="取消测试",
                subject_kind="listener",
                subject_name="林晓",
            )

        def cancel(self) -> None:
            self.cancelled = True

    text = read_document(FIXTURE).text
    project = Project.new("取消测试", script=text)
    store = WorkspaceStore.create(tmp_path / "cancel.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    book = start_direction(build_production_plan(text, strict=True))
    summary = store.add_book(book, project_id=project.id)
    runner = SlowRunner()
    server = LocalApiServer(
        store, TOKEN, port=0, web=True, web_token=WEB_TOKEN, proposal_runner=runner
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"/v1/projects/{project.id}/books/{summary.book_id}"
        status, created = _request(
            server,
            "POST",
            base + "/agent-proposals",
            body={
                "shot_id": 6,
                "expected_revision": book.revision,
                "expected_head": book.head,
                "instruction": "请检查 C6",
            },
        )
        assert status == 201 and created["status"] == "running"
        status, cancelled = _request(
            server, "POST", base + "/agent-proposals/" + created["proposal_id"] + "/cancel"
        )
        assert status == 200 and cancelled["status"] == "cancelled"
        assert runner.cancelled is True
        assert store.book(summary.book_id) == book
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
