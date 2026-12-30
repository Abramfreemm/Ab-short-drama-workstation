"""5C loopback API: token identity, source checks, workspace confinement and stale rejection."""

from __future__ import annotations

import http.client
import json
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
    local_api,
    start_direction,
)
from jiang_theatre.importers import read_document
from jiang_theatre.local_api import LocalApiServer, read_api_token
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore
from jiang_theatre.workbench import ChangePreview

FIXTURE = Path(__file__).parent / "fixtures" / "acting.md"
TOKEN = "local-api-test-token-0123456789"


def approve(review: ChangePreview) -> str:
    return review.review_id


def _listener(book: DirectorBook) -> DirectorSheet:
    return DirectorSheet(
        expected_revision=book.revision,
        expected_head=book.head,
        reason="API 听者反应",
        shots=(ShotEdit(shot_id=6, subject=Subject(kind="listener", name="林晓"), angle="侧面"),),
    )


def _start(
    store: WorkspaceStore, *, confirm: Any | None = None
) -> tuple[LocalApiServer, threading.Thread]:
    server = LocalApiServer(store, TOKEN, port=0, confirm=confirm)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop(server: LocalApiServer, thread: threading.Thread) -> None:
    server.shutdown()
    thread.join(timeout=5)
    assert not thread.is_alive()
    server.server_close()


@pytest.fixture
def api(tmp_path: Path) -> Any:
    text = read_document(FIXTURE).text
    project = Project.new("API 测试", script=text)
    store = WorkspaceStore.create(tmp_path / "studio.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    book = start_direction(build_production_plan(text, strict=True))
    summary = store.add_book(book, project_id=project.id)
    server, thread = _start(store, confirm=approve)
    try:
        yield store, project, summary, book, server, thread
    finally:
        _stop(server, thread)


def request(
    server: LocalApiServer,
    method: str,
    path: str,
    *,
    body: Any = None,
    token: str | None = TOKEN,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    connection = http.client.HTTPConnection(server.host, server.port, timeout=5)
    sent: dict[str, str] = dict(headers or {})
    if token is not None:
        sent["Authorization"] = "Bearer " + token
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        sent.setdefault("Content-Type", "application/json")
    try:
        connection.request(method, path, body=data, headers=sent)
        response = connection.getresponse()
        raw = response.read()
        parsed = json.loads(raw.decode("utf-8")) if raw else None
        return response.status, parsed
    finally:
        connection.close()


def test_auth_host_origin_and_no_script_leak(api: Any) -> None:
    store, project, summary, book, server, _ = api
    status, payload = request(server, "GET", "/v1/health")
    assert status == 200 and payload["ok"] is True
    status, payload = request(server, "GET", "/v1/workspace")
    assert status == 200 and payload["instance_id"] == store.info().instance_id
    status, payload = request(server, "GET", "/v1/projects")
    assert status == 200
    projects = payload["projects"]
    assert projects == [
        {
            "id": project.id,
            "title": project.title,
            "pinned": project.pinned,
            "created_at": project.created_at.isoformat(),
            "updated_at": project.updated_at.isoformat(),
        }
    ]
    assert "script" not in projects[0] and "notes" not in projects[0]

    assert request(server, "GET", "/v1/workspace", token=None)[0] == 401
    wrong_token = "wrong-" + "0123456789abcdef"
    assert request(server, "GET", "/v1/workspace", token=wrong_token)[0] == 401
    assert request(server, "GET", "/v1/workspace", headers={"Host": "evil.example"})[0] == 403
    assert (
        request(
            server,
            "GET",
            "/v1/workspace",
            headers={"Origin": "http://evil.example"},
        )[0]
        == 403
    )
    assert (
        request(server, "GET", "/v1/workspace", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    )
    assert (
        request(
            server,
            "GET",
            "/v1/workspace",
            headers={"Origin": f"http://127.0.0.1:{server.port}"},
        )[0]
        == 200
    )
    assert request(server, "GET", "/v1/../workspace")[0] == 400
    assert request(server, "GET", "/v1/projects/..%2F..%2Fetc/books")[0] == 400


def test_readonly_queries_and_preview_do_not_write(api: Any) -> None:
    store, project, summary, book, server, _ = api
    before = store.info()
    status, payload = request(server, "GET", f"/v1/projects/{project.id}/books")
    assert status == 200 and payload["books"][0]["book_id"] == summary.book_id
    status, shot = request(
        server, "GET", f"/v1/projects/{project.id}/books/{summary.book_id}/shots/6"
    )
    assert status == 200 and shot["revision"] == 1 and shot["head"] == book.head
    assert store.info() == before

    body = _listener(book).model_dump(mode="json", exclude_none=True)
    status, preview = request(
        server,
        "POST",
        f"/v1/projects/{project.id}/books/{summary.book_id}/previews",
        body=body,
    )
    assert status == 200 and preview["review_id"]
    assert store.book(summary.book_id) == book
    assert store.info() == before
    stale = dict(body)
    stale["expected_head"] = "0" * 64
    assert (
        request(
            server,
            "POST",
            f"/v1/projects/{project.id}/books/{summary.book_id}/previews",
            body=stale,
        )[0]
        == 409
    )


def test_apply_requires_confirmation_and_rejects_stale_version(api: Any) -> None:
    store, project, summary, book, server, _ = api
    body = _listener(book).model_dump(mode="json", exclude_none=True)
    status, preview = request(
        server,
        "POST",
        f"/v1/projects/{project.id}/books/{summary.book_id}/previews",
        body=body,
    )
    assert status == 200
    assert preview is not None
    apply_body = {"preview": preview, "operation_id": "api-op-1"}
    path = f"/v1/projects/{project.id}/books/{summary.book_id}/apply"

    no_confirm, no_thread = _start(store)
    try:
        assert request(no_confirm, "POST", path, body=apply_body)[0] == 403
    finally:
        _stop(no_confirm, no_thread)

    status, receipt = request(server, "POST", path, body=apply_body)
    assert status == 200 and receipt["revision"] == 2
    assert store.book(summary.book_id).revision == 2
    status, replay = request(server, "POST", path, body=apply_body)
    assert status == 200 and replay == receipt
    stale_body = {"preview": preview, "operation_id": "api-op-2"}
    assert request(server, "POST", path, body=stale_body)[0] == 409
    assert store.book(summary.book_id).revision == 2
    assert (
        request(
            server,
            "POST",
            f"/v1/projects/{project.id}/books/{summary.book_id}/apply",
            body={"preview": preview},
        )[0]
        == 400
    )


def test_task_endpoints_and_result_history(api: Any) -> None:
    store, project, summary, _, server, _ = api
    status, task = request(
        server,
        "POST",
        "/v1/tasks",
        body={"project_id": project.id, "book_id": summary.book_id, "type": "media-check"},
    )
    assert status == 201 and task["status"] == "queued"
    task_id = task["task_id"]
    status, listing = request(server, "GET", f"/v1/tasks?project_id={project.id}")
    assert status == 200 and listing["tasks"][0]["task_id"] == task_id
    status, shown = request(server, "GET", f"/v1/tasks/{task_id}")
    assert status == 200 and shown["attempts"] == []
    assert request(server, "GET", f"/v1/tasks/{task_id}/result")[0] == 404
    assert request(server, "POST", f"/v1/tasks/{task_id}/cancel")[0] == 200
    assert request(server, "POST", f"/v1/tasks/{task_id}/retry")[0] == 200

    claim = store.claim_task(task_id)
    store.finish_task(
        task_id,
        claim.worker_token,
        status="succeeded",
        result_json='{"ok":false,"files":[{"status":"missing"}]}',
    )
    assert request(server, "GET", f"/v1/tasks/{task_id}/result") == (
        200,
        {"ok": False, "files": [{"status": "missing"}]},
    )
    status, shown = request(server, "GET", f"/v1/tasks/{task_id}")
    assert status == 200 and "worker_token" not in shown["attempts"][0]
    assert "worker_token" not in shown["task"]
    assert request(server, "GET", "/v1/tasks?status=bad")[0] == 400
    assert request(server, "POST", "/v1/tasks", body={"project_id": project.id})[0] == 400
    assert request(server, "GET", f"/v1/tasks/{'0' * 32}")[0] == 404
    assert request(server, "POST", f"/v1/tasks/{'0' * 32}/cancel")[0] == 404
    assert request(server, "POST", "/v1/tasks", body={}, token=None)[0] == 401


def test_bad_requests_methods_and_configuration(api: Any, tmp_path: Path) -> None:
    store, project, summary, _, server, _ = api
    assert request(server, "GET", "/v1/unknown")[0] == 404
    assert request(server, "PUT", "/v1/workspace", body={})[0] == 405
    assert request(server, "POST", "/v1/tasks", body=[])[0] == 400
    assert (
        request(
            server,
            "POST",
            "/v1/tasks",
            body={"project_id": "x"},
            headers={"Content-Type": "text/plain"},
        )[0]
        == 415
    )
    task = store.create_task(project.id, summary.book_id)
    assert request(server, "GET", f"/v1/tasks/{task.task_id}/result?attempt=bad")[0] == 400
    with pytest.raises(ValueError, match="令牌"):
        LocalApiServer(store, "short")
    with pytest.raises(ValueError, match="回环"):
        outside = "0." + "0.0.0"
        LocalApiServer(store, TOKEN, host=outside)
    with pytest.raises(ValueError, match="端口"):
        LocalApiServer(store, TOKEN, port=70000)
    with pytest.raises(ValueError, match="确认"):
        LocalApiServer(store, TOKEN, confirm="not callable")  # type: ignore[arg-type]
    token_file = tmp_path / "token.txt"
    token_file.write_text(TOKEN + "\n", encoding="utf-8")
    assert read_api_token(token_file) == TOKEN
    bad_file = tmp_path / "bad-token.txt"
    bad_file.write_text("short", encoding="utf-8")
    with pytest.raises(ValueError, match="令牌"):
        read_api_token(bad_file)


def test_cli_api_serve_prints_url_without_token(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jiang_theatre.cli import main

    store = WorkspaceStore.create(tmp_path / "serve.sqlite", journal_mode="delete")
    token_file = tmp_path / "token.txt"
    token_file.write_text(TOKEN + "\n", encoding="utf-8")
    monkeypatch.setattr(local_api.LocalApiServer, "serve_forever", lambda self: None)
    assert (
        main(
            [
                "api",
                "serve",
                str(store.path),
                "--port",
                "0",
                "--token-file",
                str(token_file),
            ]
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "http://127.0.0.1:" in output
    assert TOKEN not in output
