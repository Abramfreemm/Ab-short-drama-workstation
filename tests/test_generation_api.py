"""5H loopback generation endpoints: disabled by default, session-only creation, no blind retries."""

from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from jiang_theatre import build_production_plan, start_direction
from jiang_theatre.generation import GenerationRegistry, MockGenerationAdapter
from jiang_theatre.importers import read_document
from jiang_theatre.local_api import LocalApiServer
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore

TOKEN = "generation-api-test-token-0123456789"
WEB_TOKEN = "generation-api-web-token-0123456789012345678901234"
FIXTURE = Path(__file__).parent / "fixtures" / "acting.md"


def _start(
    store: WorkspaceStore, *, registry: GenerationRegistry | None = None
) -> tuple[LocalApiServer, threading.Thread]:
    server = LocalApiServer(
        store, TOKEN, port=0, web=True, web_token=WEB_TOKEN, generation_registry=registry
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop(server: LocalApiServer, thread: threading.Thread) -> None:
    server.shutdown()
    thread.join(timeout=5)
    assert not thread.is_alive()
    server.server_close()


def _request(
    server: LocalApiServer,
    method: str,
    path: str,
    *,
    body: Any = None,
    api_token: bool = False,
    session: bool = True,
) -> tuple[int, Any]:
    connection = http.client.HTTPConnection(server.host, server.port, timeout=5)
    headers: dict[str, str] = {}
    if session:
        headers["Cookie"] = "jiang_session=" + WEB_TOKEN
    if api_token:
        headers["Authorization"] = "Bearer " + server.token
    data = (
        json.dumps(body if body is not None else {}, ensure_ascii=False).encode("utf-8")
        if method == "POST"
        else None
    )
    if method == "POST":
        headers["Content-Type"] = "application/json"
    try:
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        return response.status, json.loads(raw.decode("utf-8")) if raw else None
    finally:
        connection.close()


@pytest.fixture
def base(tmp_path: Path) -> tuple[WorkspaceStore, str, str]:
    text = read_document(FIXTURE).text
    project = Project.new("生成 API 测试", script=text)
    store = WorkspaceStore.create(tmp_path / "studio.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    book = start_direction(build_production_plan(text, strict=True))
    summary = store.add_book(book, project_id=project.id)
    return store, project.id, summary.book_id


def _body(project_id: str, book_id: str, **changes: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "kind": "image",
        "project_id": project_id,
        "book_id": book_id,
        "prompt": "生成测试图",
        "max_cost": 0,
        "approved_cost": 0,
        "confirm_paid": False,
    }
    item.update(changes)
    return item


def test_generation_api_is_disabled_by_default_and_needs_session(base: Any) -> None:
    store, project_id, book_id = base
    server, thread = _start(store)
    try:
        status, capabilities = _request(server, "GET", "/v1/generation")
        assert status == 200
        assert all(item["enabled"] is False for item in capabilities["capabilities"])
        status, error = _request(server, "GET", "/v1/generation/requests", session=False)
        assert status == 401
        status, error = _request(
            server, "POST", "/v1/generation/requests", body=_body(project_id, book_id)
        )
        assert status == 503 and error["error"]["code"] == "unavailable"
        assert store.generation_requests() == ()
    finally:
        _stop(server, thread)


def test_generation_api_persists_and_never_auto_retries(base: Any) -> None:
    store, project_id, book_id = base
    registry = GenerationRegistry()
    adapter = MockGenerationAdapter(kind="image")
    registry.register("image", adapter, enabled=True)
    server, thread = _start(store, registry=registry)
    try:
        status, created = _request(
            server,
            "POST",
            "/v1/generation/requests",
            body=_body(project_id, book_id, max_cost=2.5, approved_cost=2.5, confirm_paid=True),
        )
        assert status == 201 and created["state"] == "pending"
        request_id = created["request_id"]
        assert adapter.submit_calls == []
        status, result = _request(server, "POST", f"/v1/generation/requests/{request_id}/submit")
        assert status == 202 and result["state"] == "succeeded"
        assert len(adapter.submit_calls) == 1
        status, repeated = _request(server, "POST", f"/v1/generation/requests/{request_id}/submit")
        assert status == 202 and repeated["state"] == "succeeded"
        assert len(adapter.submit_calls) == 1
        status, rejected = _request(server, "POST", f"/v1/generation/requests/{request_id}/reject")
        assert status == 409
        status, listed = _request(server, "GET", f"/v1/generation/requests?project_id={project_id}")
        assert status == 200 and listed["requests"][0]["request_id"] == request_id
        assert store.book(book_id).revision == 1
    finally:
        _stop(server, thread)
