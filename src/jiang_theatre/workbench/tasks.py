"""Offline local task execution. No network, no model, no media copy or upload."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jiang_theatre.production_files import verify_files
from jiang_theatre.security import local_directory
from jiang_theatre.storage import WorkspaceStore
from jiang_theatre.storage.workspace import TaskRecord


def media_check_report(store: WorkspaceStore, task: TaskRecord, media_root: Path) -> dict[str, Any]:
    linked = store.linked_book(task.project_id, task.book_id)
    book = linked.book
    if task.revision < 1 or task.revision > book.revision:
        raise ValueError("任务绑定的导演版本不存在")
    expected_head = book.base_digest if task.revision == 1 else book.history[task.revision - 2].head
    if expected_head != task.head:
        raise ValueError("任务绑定的导演版本摘要不一致")
    timeline = book.at(task.revision)
    required = tuple(sorted(timeline.required_files, key=lambda entry: entry.path))
    missing_requirements = [
        {"kind": kind, "card_id": card_id} for kind, card_id in sorted(timeline.missing)
    ]
    root_error: str | None = None
    try:
        local_directory(media_root)
    except (OSError, ValueError) as exc:
        root_error = str(exc) or "媒体根目录无效"
    files: list[dict[str, Any]] = []
    for entry in required:
        if root_error is not None:
            status, problem = "error", root_error
        else:
            try:
                verify_files((entry,), media_root)
            except (OSError, ValueError) as exc:
                problem = str(exc) or "媒体核验失败"
                status = "missing" if ("不存在" in problem or "不可读" in problem) else "invalid"
            else:
                status, problem = "ok", None
        files.append(
            {
                "path": entry.path,
                "card_id": entry.card_id,
                "revision": entry.revision,
                "kind": entry.kind,
                "sha256": entry.sha256,
                "size": entry.size,
                "status": status,
                "problem": problem,
            }
        )
    manifest = book.base.manifest
    return {
        "kind": "jiang-theatre-media-check",
        "schema_version": "1.0",
        "task_id": task.task_id,
        "project_id": task.project_id,
        "book_id": task.book_id,
        "revision": task.revision,
        "head": task.head,
        "manifest_present": manifest is not None,
        "manifest_pack_digest": manifest.pack_digest if manifest is not None else None,
        "required_count": len(required),
        "missing_requirements": missing_requirements,
        "files": files,
        "root_error": root_error,
        "ok": root_error is None
        and not missing_requirements
        and all(item["status"] == "ok" for item in files),
    }


def run_media_check_task(
    store: WorkspaceStore, task_id: str, media_root: Path, *, lease_ms: int = 60_000
) -> TaskRecord:
    claim = store.claim_task(task_id, lease_ms=lease_ms)
    task = claim.task
    report: dict[str, Any] | None = None
    result_json: str | None = None
    status: str
    error: str | None
    try:
        if task.task_type != "media-check":
            raise ValueError("不支持的任务类型")
        report = media_check_report(store, task, media_root)
    except (OSError, ValueError) as exc:
        status = "failed"
        error = str(exc) or "任务执行失败"
    else:
        result_json = json.dumps(
            report, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        if report["ok"]:
            status, error = "succeeded", None
        else:
            status, error = "failed", "媒体清单校验未通过"
    try:
        return store.finish_task(
            task_id,
            claim.worker_token,
            status="succeeded" if status == "succeeded" else "failed",
            result_json=result_json,
            error=error,
        )
    except ValueError:
        current = store.task(task_id)
        if current.status == "cancelled":
            return current
        raise
