"""5H external-generation adapters: authorization, persistence and no blind retry."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from jiang_theatre import build_production_plan, start_direction
from jiang_theatre.generation import (
    CommandGenerationAdapter,
    GenerationError,
    GenerationReceipt,
    GenerationRegistry,
    GenerationRequest,
    GenerationService,
    LocalUploadCatalog,
    MockGenerationAdapter,
)
from jiang_theatre.importers import read_document
from jiang_theatre.storage import Project, ProjectLibrary, WorkspaceStore

FIXTURE = Path(__file__).parent / "fixtures" / "acting.md"


def _store(tmp_path: Path) -> tuple[WorkspaceStore, str, str, Any]:
    text = read_document(FIXTURE).text
    project = Project.new("生成适配测试", script=text)
    store = WorkspaceStore.create(tmp_path / "generation.sqlite", journal_mode="delete")
    store.import_library(ProjectLibrary.of((project,), project.id))
    book = start_direction(build_production_plan(text, strict=True))
    summary = store.add_book(book, project_id=project.id)
    return store, project.id, summary.book_id, book


def _request(project_id: str, book_id: str, **changes: Any) -> GenerationRequest:
    values: dict[str, Any] = {
        "kind": "image",
        "project_id": project_id,
        "book_id": book_id,
        "prompt": "生成测试图",
        "max_cost": 0,
        "approved_cost": 0,
        "confirm_paid": False,
    }
    values.update(changes)
    return GenerationRequest.model_validate(values)


def _registry(kind: str = "image") -> tuple[GenerationRegistry, MockGenerationAdapter]:
    adapter = MockGenerationAdapter(kind=kind)
    registry = GenerationRegistry()
    registry.register(kind, adapter, enabled=True)
    return registry, adapter


def test_registry_is_disabled_by_default_and_kinds_are_independent(tmp_path: Path) -> None:
    store, project_id, book_id, _ = _store(tmp_path)
    registry = GenerationRegistry()
    service = GenerationService(store, registry)
    assert [item["enabled"] for item in registry.describe()] == [False, False, False]
    with pytest.raises(GenerationError, match="未配置或已禁用"):
        service.create(_request(project_id, book_id))
    adapter = MockGenerationAdapter(kind="image")
    registry.register("image", adapter, enabled=False)
    assert registry.adapter("image") is None
    registry.register("image", adapter, enabled=True)
    assert registry.adapter("video") is None
    assert registry.adapter("audio") is None
    assert registry.adapter("image") is adapter


def test_paid_request_needs_explicit_budget_and_preserves_prompt_scope(tmp_path: Path) -> None:
    store, project_id, book_id, _ = _store(tmp_path)
    registry, adapter = _registry()
    service = GenerationService(store, registry)
    with pytest.raises(GenerationError, match="费用"):
        service.create(_request(project_id, book_id, max_cost=2.0))
    with pytest.raises(GenerationError, match="费用上限"):
        service.create(
            _request(project_id, book_id, max_cost=2.0, approved_cost=1.0, confirm_paid=True)
        )
    with pytest.raises(GenerationError, match="费用"):
        service.create(_request(project_id, book_id, max_cost=2.0, approved_cost=2.0))
    record = service.create(
        _request(project_id, book_id, max_cost=2.0, approved_cost=2.0, confirm_paid=True)
    )
    assert record.state == "pending" and record.submitted is False
    assert record.error is None
    assert adapter.submit_calls == []
    done = service.submit(record.request_id)
    assert done.state == "succeeded" and done.remote_id
    assert len(adapter.submit_calls) == 1
    again = service.submit(record.request_id)
    assert again == done and len(adapter.submit_calls) == 1
    assert store.generation_request(record.request_id) == done


def test_uploads_need_exact_user_scope_and_catalog_name(tmp_path: Path) -> None:
    store, project_id, book_id, _ = _store(tmp_path)
    uploads = tmp_path / "allowed"
    uploads.mkdir()
    (uploads / "reference.png").write_bytes(b"test image reference")
    catalog = LocalUploadCatalog(uploads)
    registry, adapter = _registry()
    service = GenerationService(store, registry, catalog)
    with pytest.raises(GenerationError, match="权限|范围"):
        service.create(_request(project_id, book_id, uploads=("reference.png",)))
    with pytest.raises(GenerationError, match="上传"):
        service.create(
            _request(
                project_id, book_id, uploads=("../outside.png",), approved_scope="../outside.png"
            )
        )
    record = service.create(
        _request(project_id, book_id, uploads=("reference.png",), approved_scope="reference.png")
    )
    assert json.loads(record.scope) == ["reference.png"]
    done = service.submit(record.request_id)
    assert done.state == "succeeded" and adapter.submit_calls[0][1] == ("reference.png",)


def test_reject_and_cancel_stop_submission_and_never_retry(tmp_path: Path) -> None:
    store, project_id, book_id, _ = _store(tmp_path)
    registry, adapter = _registry("video")
    service = GenerationService(store, registry)
    pending = service.create(_request(project_id, book_id, kind="video"))
    rejected = service.reject(pending.request_id)
    assert rejected.state == "rejected"
    assert service.reject(pending.request_id) == rejected
    with pytest.raises(GenerationError, match="已结束"):
        service.submit(pending.request_id)
    pending2 = service.create(_request(project_id, book_id, kind="video"))
    cancelled = service.cancel(pending2.request_id)
    assert cancelled.state == "cancelled"
    assert service.cancel(pending2.request_id) == cancelled
    with pytest.raises(GenerationError, match="已结束"):
        service.submit(pending2.request_id)
    assert adapter.submit_calls == []
    with pytest.raises(GenerationError, match="已结束"):
        service.reject(pending2.request_id)


def test_unknown_receipt_is_queried_manually_not_resubmitted(tmp_path: Path) -> None:
    class UnknownThenKnown(MockGenerationAdapter):
        def submit(
            self, request: GenerationRequest, *, idempotency_key: str, uploads: tuple[str, ...]
        ) -> GenerationReceipt:
            self.submit_calls.append((idempotency_key, uploads))
            return GenerationReceipt(state="unknown", message="提交后连接中断")

        def reconcile(self, request: GenerationRequest) -> GenerationReceipt:
            self.reconcile_calls += 1
            return GenerationReceipt(
                state="succeeded", remote_id="remote-known", output_digest="a" * 64
            )

    store, project_id, book_id, _ = _store(tmp_path)
    adapter = UnknownThenKnown(kind="audio")
    registry = GenerationRegistry()
    registry.register("audio", adapter, enabled=True)
    service = GenerationService(store, registry)
    pending = service.create(_request(project_id, book_id, kind="audio"))
    done = service.submit(pending.request_id)
    assert done.state == "unknown"
    assert len(adapter.submit_calls) == 1
    with pytest.raises(GenerationError, match="结果不确定|已结束"):
        service.submit(pending.request_id)
    reconciled = service.reconcile(pending.request_id)
    assert reconciled.state == "succeeded" and adapter.reconcile_calls == 1


def test_generation_request_version_is_bound_and_old_request_is_stale(tmp_path: Path) -> None:
    store, project_id, book_id, book = _store(tmp_path)
    registry, adapter = _registry()
    service = GenerationService(store, registry)
    pending = service.create(_request(project_id, book_id))
    from jiang_theatre import DirectorSheet, ShotEdit, Subject
    from jiang_theatre.workbench.sqlite import SqliteWorkbench

    workbench = SqliteWorkbench(store, project_id, book_id, confirm=lambda review: review.review_id)
    sheet = DirectorSheet(
        expected_revision=book.revision,
        expected_head=book.head,
        reason="生成前修改",
        shots=(ShotEdit(shot_id=6, subject=Subject(kind="listener", name="林晓"), angle="侧面"),),
    )
    workbench.apply(workbench.preview(sheet), operation_id="generation-version-change")
    with pytest.raises(GenerationError, match="导演本已改变"):
        service.submit(pending.request_id)
    assert adapter.submit_calls == []
    store.verify()


def test_command_adapter_never_inherits_provider_or_harness_secret(tmp_path: Path) -> None:
    script = tmp_path / "provider.py"
    script.write_text(
        "import json, os, sys\n"
        "body = json.load(sys.stdin)\n"
        "assert 'OPENAI_API_KEY' not in os.environ\n"
        "assert body['operation'] == 'submit'\n"
        "print(json.dumps({'state': 'submitted', 'remote_id': 'remote-1', 'message': 'accepted'}))\n",
        encoding="utf-8",
    )
    command = CommandGenerationAdapter(
        kind="image", name="local-command", command=(sys.executable, str(script)), timeout=5
    )
    registry = GenerationRegistry()
    registry.register("image", command, enabled=True)
    store, project_id, book_id, _ = _store(tmp_path)
    service = GenerationService(store, registry)
    request = _request(project_id, book_id)
    record = service.create(request)
    done = service.submit(record.request_id)
    assert done.state == "submitted"
    assert done.remote_id == "remote-1"
    store.verify()
