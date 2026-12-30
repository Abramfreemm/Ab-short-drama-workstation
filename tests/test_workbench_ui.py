"""5F independent workbench: same-origin browser shell, read-only data and native confirmation."""

from __future__ import annotations

import http.client
import json
import secrets
import threading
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
from jiang_theatre.importers import read_document
from jiang_theatre.local_api import LocalApiServer
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore

FIXTURE = Path(__file__).parent / "fixtures" / "acting.md"
TOKEN = "workbench-api-test-token-012345678901"
WEB_TOKEN = secrets.token_urlsafe(32)


def _listener(book: DirectorBook) -> DirectorSheet:
    return DirectorSheet(
        expected_revision=book.revision,
        expected_head=book.head,
        reason="工作台测试修订",
        shots=(ShotEdit(shot_id=6, subject=Subject(kind="listener", name="林晓"), angle="侧面"),),
    )


def _start(store: WorkspaceStore) -> tuple[LocalApiServer, threading.Thread]:
    server = LocalApiServer(store, TOKEN, port=0, web=True, web_token=WEB_TOKEN)
    server.confirm = lambda _review: None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop(server: LocalApiServer, thread: threading.Thread) -> None:
    server.shutdown()
    thread.join(timeout=5)
    assert not thread.is_alive()
    server.cancel_pending()
    server.server_close()


def _request(
    server: LocalApiServer,
    method: str,
    path: str,
    *,
    body: Any = None,
    headers: dict[str, str] | None = None,
    api_token: bool = False,
    session: bool = False,
) -> tuple[int, Any, dict[str, str]]:
    connection = http.client.HTTPConnection(server.host, server.port, timeout=5)
    sent: dict[str, str] = dict(headers or {})
    if api_token:
        sent["Authorization"] = "Bearer " + server.token
    if session:
        sent["Cookie"] = "jiang_session=" + str(server.web_token)
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        sent.setdefault("Content-Type", "application/json")
    try:
        connection.request(method, path, body=data, headers=sent)
        response = connection.getresponse()
        raw = response.read()
        if response.getheader("Content-Type", "").startswith("application/json") and raw:
            parsed: Any = json.loads(raw.decode("utf-8"))
        else:
            parsed = raw
        return response.status, parsed, dict(response.getheaders())
    finally:
        connection.close()


@pytest.fixture
def workbench(
    tmp_path: Path,
) -> tuple[WorkspaceStore, Project, Any, DirectorBook, LocalApiServer, threading.Thread]:
    text = read_document(FIXTURE).text
    project = Project.new("独立工作台测试", script=text)
    store = WorkspaceStore.create(tmp_path / "studio.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    book = start_direction(build_production_plan(text, strict=True))
    summary = store.add_book(book, project_id=project.id)
    server, thread = _start(store)
    try:
        yield store, project, summary, book, server, thread
    finally:
        _stop(server, thread)


def test_workbench_requires_session_and_host(workbench: Any) -> None:
    store, project, summary, book, server, _ = workbench
    assert server.web and server.web_token == WEB_TOKEN
    status, body, _ = _request(server, "GET", "/assets/app.js", api_token=True)
    assert status == 401 and "需要本机会话令牌" in body["error"]["message"]
    assert _request(server, "GET", "/assets/app.js", session=True)[0] == 200
    status, page, _ = _request(server, "GET", "/")
    assert status == 200 and b"login.js" in page and WEB_TOKEN.encode() not in page
    status, page, _ = _request(server, "GET", "/assets/login.js")
    assert status == 200 and b"/v1/session" in page
    assert (
        _request(server, "GET", "/assets/app.js", session=True, headers={"Host": "evil.example"})[0]
        == 403
    )
    assert _request(server, "POST", "/v1/projects", session=True)[0] == 405


def test_workbench_project_script_history_and_export(workbench: Any) -> None:
    store, project, summary, book, server, _ = workbench
    before = store.info()
    status, payload, _ = _request(server, "GET", "/v1/projects", api_token=True)
    assert status == 200 and payload["projects"][0]["id"] == project.id
    status, payload, _ = _request(server, "GET", f"/v1/projects/{project.id}", api_token=True)
    assert status == 200 and payload["project"]["script"] == read_document(FIXTURE).text
    status, payload, _ = _request(server, "GET", f"/v1/projects/{project.id}/books", api_token=True)
    assert status == 200 and payload["books"][0]["book_id"] == summary.book_id
    status, payload, _ = _request(
        server,
        "GET",
        f"/v1/projects/{project.id}/books/{summary.book_id}/history",
        api_token=True,
    )
    assert status == 200 and payload["revision"] == 1 and payload["entries"][0]["action"] == "基线"
    status, payload, _ = _request(
        server, "GET", f"/v1/projects/{project.id}/books/{summary.book_id}/export", api_token=True
    )
    assert status == 200 and payload["kind"] == "jiang-theatre-director-book"
    assert payload["head"] == book.head
    assert store.info() == before


def test_workbench_preview_and_native_confirmed_apply(workbench: Any) -> None:
    store, project, summary, book, server, _ = workbench
    path = f"/v1/projects/{project.id}/books/{summary.book_id}"
    sheet = _listener(book).model_dump(mode="json", exclude_none=True)
    status, preview, _ = _request(server, "POST", path + "/previews", body=sheet, api_token=True)
    assert status == 200 and preview["review_id"]
    assert store.book(summary.book_id) == book
    status, response, _ = _request(
        server,
        "POST",
        path + "/apply",
        body={"preview": preview, "operation_id": "unconfirmed-op"},
        session=True,
    )
    assert status == 409 and "确认" in response["error"]["message"]
    assert store.book(summary.book_id) == book

    body = {"preview": preview, "operation_id": "native-op", "confirm_review": preview["review_id"]}
    status, receipt, _ = _request(server, "POST", path + "/apply", body=body, session=True)
    assert status == 200 and receipt["revision"] == 2
    assert store.book(summary.book_id).revision == 2
    # The same browser operation is idempotent and receives the persisted receipt.
    status, replay, _ = _request(server, "POST", path + "/apply", body=body, session=True)
    assert status == 200 and replay == receipt
    assert (
        _request(
            server,
            "POST",
            path + "/apply",
            body={
                "preview": preview,
                "operation_id": "native-op-2",
                "confirm_review": preview["review_id"],
            },
            session=True,
        )[0]
        == 409
    )


def test_workbench_returns_client_side_errors_without_token(workbench: Any) -> None:
    store, project, summary, _, server, _ = workbench
    path = f"/v1/projects/{project.id}/books/{summary.book_id}"
    status, response, _ = _request(server, "GET", path + "/history", session=False)
    assert status == 401 and "令牌" in response["error"]["message"]
    assert WEB_TOKEN not in json.dumps(response, ensure_ascii=False)
    status, response, _ = _request(
        server, "GET", f"/v1/projects/{'0' * 32}/books/{summary.book_id}/history", api_token=True
    )
    assert status == 400
    status, response, _text = _request(
        server, "GET", f"/v1/projects/{project.id}/books/{summary.book_id}/history", api_token=True
    )
    assert status == 200 and len(response["entries"]) == 1
    assert store.book(summary.book_id).revision == 1


def test_workbench_login_cookie_and_history_after_apply(workbench: Any) -> None:
    store, project, summary, book, server, _ = workbench
    token = str(server.web_token)
    connection = http.client.HTTPConnection(server.host, server.port, timeout=5)
    try:
        connection.request(
            "POST",
            "/v1/session",
            body=token.encode("utf-8"),
            headers={"Content-Type": "text/plain;charset=UTF-8"},
        )
        response = connection.getresponse()
        assert response.status == 200
        cookie = response.getheader("Set-Cookie", "")
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
        response.read()
    finally:
        connection.close()
    status, response, _ = _request(server, "GET", f"/v1/projects/{project.id}", session=True)
    assert status == 200 and response["project"]["script"]
    status, response, _ = _request(
        server,
        "GET",
        f"/v1/projects/{project.id}/books/{summary.book_id}/history",
        session=True,
    )
    assert status == 200 and response["entries"][0]["revision"] == 1
