"""5H independent external-generation adapters and explicit per-request authorization.

No provider SDK, implicit network call, or automatic paid retry belongs here.
The default registry contains only disabled capabilities. A host may add a
trusted adapter at a fixed loopback/local boundary with its own credentials.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from jiang_theatre.security import local_directory, read_bounded
from jiang_theatre.storage.workspace import GenerationRecord

KINDS: tuple[str, ...] = ("image", "video", "audio")
STATES: tuple[str, ...] = (
    "pending",
    "submitted",
    "running",
    "succeeded",
    "failed",
    "rejected",
    "cancelled",
    "unknown",
)
TERMINAL: frozenset[str] = frozenset({"succeeded", "failed", "rejected", "cancelled", "unknown"})
MAX_DECLARATION_BYTES = 64 * 1024
MAX_PROVIDER_RECEIPT_BYTES = 64 * 1024


def _safe_reference(name: str) -> bool:
    return (
        bool(name)
        and len(name) <= 128
        and name == Path(name).name
        and ".." not in name
        and "\\" not in name
        and ":" not in name
    )


class GenerationError(ValueError):
    """Safe, structured error for a local generation request."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class GenerationUnavailable(GenerationError):
    """Capability is disabled or not configured; no submission occurred."""


class GenerationReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    state: Literal["pending", "submitted", "running", "succeeded", "failed", "cancelled", "unknown"]
    remote_id: str | None = Field(default=None, max_length=256)
    output_digest: str | None = Field(default=None, max_length=64)
    message: str = Field(default="", max_length=2000)


class GenerationAdapter(Protocol):
    """One independently switchable provider; all methods must be safe to query."""

    kind: str
    name: str

    def enabled(self) -> bool: ...

    def upload_scope(self, request: GenerationRequest) -> tuple[str, ...]: ...

    def submit(
        self, request: GenerationRequest, *, idempotency_key: str, uploads: tuple[str, ...]
    ) -> GenerationReceipt: ...

    def reconcile(self, request: GenerationRequest) -> GenerationReceipt: ...

    def output(self, request: GenerationRequest) -> bytes | None: ...


class GenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["image", "video", "audio"]
    project_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    book_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    prompt: str = Field(min_length=1, max_length=4000)
    uploads: tuple[str, ...] = ()
    max_cost: float = Field(ge=0, le=1000)
    confirm_paid: bool = False
    approved_scope: str = ""
    approved_cost: float = 0
    remote_id: str | None = None
    idempotency_key: str = ""


class LocalUploadCatalog:
    """Resolve portable relative names only under an explicit host-selected root."""

    def __init__(self, root: Path) -> None:
        self.root = local_directory(root)
        self._files: dict[str, Path] = {}
        # Only host-provisioned small references; never accept a path from the browser.
        for path in sorted(self.root.glob("*.png")):
            self._files[path.name] = path
        for path in sorted(self.root.glob("*.jpg")):
            self._files[path.name] = path
        for path in sorted(self.root.glob("*.jpeg")):
            self._files[path.name] = path

    def resolve(self, name: str) -> Path:
        if not _safe_reference(name) or name not in self._files:
            raise GenerationError("upload_not_selected", "上传引用不在宿主允许目录中")
        return self._files[name]

    def read(self, name: str) -> bytes:
        path = self.resolve(name)
        if not path.is_file():
            raise GenerationError("upload_missing", "上传引用不存在")
        return read_bounded(path, 8 * 1024 * 1024)


@dataclass(frozen=True, slots=True)
class RegisteredAdapter:
    adapter: GenerationAdapter
    explicitly_enabled: bool


class GenerationRegistry:
    """Host-owned registry: every capability is disabled unless explicitly switched on."""

    def __init__(self) -> None:
        self._adapters: dict[str, RegisteredAdapter] = {}

    def register(self, kind: str, adapter: GenerationAdapter, *, enabled: bool = False) -> None:
        if kind not in KINDS or type(kind) is not str or adapter.kind != kind:
            raise ValueError("生成适配器类别无效")
        if not isinstance(adapter.name, str) or not 1 <= len(adapter.name) <= 64:
            raise ValueError("生成适配器名称无效")
        self._adapters[kind] = RegisteredAdapter(adapter, enabled)

    def adapter(self, kind: str) -> GenerationAdapter | None:
        item = self._adapters.get(kind)
        return (
            None
            if item is None or not item.explicitly_enabled or not item.adapter.enabled()
            else item.adapter
        )

    def describe(self) -> list[dict[str, object]]:
        result: list[dict[str, object]] = []
        for kind in KINDS:
            item = self._adapters.get(kind)
            if item is None:
                result.append(
                    {"kind": kind, "configured": False, "enabled": False, "provider": None}
                )
            else:
                enabled = item.explicitly_enabled and item.adapter.enabled()
                result.append(
                    {
                        "kind": kind,
                        "configured": True,
                        "enabled": enabled,
                        "provider": item.adapter.name if enabled else None,
                    }
                )
        return result


class MockGenerationAdapter:
    """Offline test adapter: deterministic receipts, no network, and no paid effect."""

    kind: str = "image"
    name: str = "offline-test"

    def __init__(self, *, kind: str = "image", available: bool = True) -> None:
        if kind not in KINDS:
            raise ValueError("生成类别无效")
        self.kind = kind
        self.available = available
        self.submit_calls: list[tuple[str, tuple[str, ...]]] = []
        self.reconcile_calls = 0
        self._states: dict[str, GenerationReceipt] = {}

    def enabled(self) -> bool:
        return self.available

    def upload_scope(self, request: GenerationRequest) -> tuple[str, ...]:
        return request.uploads

    def submit(
        self, request: GenerationRequest, *, idempotency_key: str, uploads: tuple[str, ...]
    ) -> GenerationReceipt:
        if not self.available:
            raise GenerationUnavailable("disabled", "生成适配器已禁用")
        self.submit_calls.append((idempotency_key, uploads))
        if idempotency_key in self._states:
            return self._states[idempotency_key]
        remote = "offline-" + idempotency_key[:16]
        receipt = GenerationReceipt(
            state="succeeded",
            remote_id=remote,
            output_digest=("0" * 63) + request.kind[0],
            message="离线模拟结果（未调用外部服务）",
        )
        self._states[idempotency_key] = receipt
        return receipt

    def reconcile(self, request: GenerationRequest) -> GenerationReceipt:
        self.reconcile_calls += 1
        if request.remote_id is None:
            return GenerationReceipt(state="unknown", message="没有可核对的远端请求标识")
        for receipt in self._states.values():
            if receipt.remote_id == request.remote_id:
                return receipt
        return GenerationReceipt(
            state="unknown", remote_id=request.remote_id, message="结果不确定，请先核对"
        )

    def output(self, request: GenerationRequest) -> bytes | None:
        return None


class CommandGenerationAdapter:
    """Independent local command provider, opt-in with its own explicit kind/name.

    Input is JSON on stdin; output is one GenerationReceipt JSON object. The
    subprocess receives only runtime essentials, never API credentials.
    """

    def __init__(
        self,
        *,
        kind: str,
        name: str,
        command: tuple[str, ...],
        timeout: float = 15.0,
        cwd: str | None = None,
    ) -> None:
        if kind not in KINDS:
            raise GenerationError("invalid_kind", "生成类别无效")
        if not name or len(name) > 64:
            raise GenerationError("invalid_provider", "生成适配器名称无效")
        if not command or any(not item or "\x00" in item or len(item) > 4096 for item in command):
            raise GenerationError("invalid_command", "生成适配器命令无效")
        if timeout <= 0 or timeout > 120:
            raise GenerationError("invalid_timeout", "超时须在 0 到 120 秒之间")
        self.kind = kind
        self.name = name
        self._command = command
        self._timeout = timeout
        self._cwd = cwd
        self._enabled = True
        self._process: Any = None
        self._lock = threading.Lock()

    def enabled(self) -> bool:
        return self._enabled

    def upload_scope(self, request: GenerationRequest) -> tuple[str, ...]:
        return request.uploads

    def _call(self, payload: dict[str, Any]) -> GenerationReceipt:
        import subprocess  # nosec B404

        binary = self._command[0]
        if not os.path.isabs(binary) and os.path.sep not in binary:
            import shutil

            if shutil.which(binary) is None:
                raise GenerationError("provider_unavailable", "生成适配器不可用")
        if self._cwd is not None and not os.path.isdir(self._cwd):
            raise GenerationError("provider_unavailable", "生成适配器工作目录不可用")
        env = {
            key: value
            for key, value in os.environ.items()
            if key in ("PATH", "SystemRoot", "WINDIR", "PYTHONPATH", "PYTHONUTF8")
        }
        try:
            process = subprocess.Popen(  # nosec B603  # noqa: S603
                list(self._command),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self._cwd,
                env=env,
            )
        except OSError:
            raise GenerationError("provider_unavailable", "无法启动生成适配器") from None
        with self._lock:
            self._process = process
        try:
            try:
                stdout, stderr = process.communicate(
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                    timeout=self._timeout,
                )
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                return GenerationReceipt(state="unknown", message="远端提交结果不确定")
            if process.returncode:
                return GenerationReceipt(state="unknown", message="命令失败，提交结果不确定")
            if len(stdout) + len(stderr) > MAX_PROVIDER_RECEIPT_BYTES:
                return GenerationReceipt(state="unknown", message="适配器结果超限")
            try:
                raw = json.loads(stdout.decode("utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError
                receipt = GenerationReceipt.model_validate(raw)
            except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, ValueError):
                return GenerationReceipt(state="unknown", message="适配器回执无效")
            return receipt
        finally:
            with self._lock:
                self._process = None

    def submit(
        self, request: GenerationRequest, *, idempotency_key: str, uploads: tuple[str, ...]
    ) -> GenerationReceipt:
        return self._call(
            {
                "operation": "submit",
                "request_id": request.remote_id or idempotency_key,
                "idempotency_key": idempotency_key,
                "kind": self.kind,
                "prompt": request.prompt,
                "uploads": list(uploads),
            }
        )

    def reconcile(self, request: GenerationRequest) -> GenerationReceipt:
        return self._call(
            {
                "operation": "reconcile",
                "request_id": request.remote_id,
                "kind": self.kind,
            }
        )

    def output(self, request: GenerationRequest) -> bytes | None:
        return None


class GenerationService:
    """Authorize, persist, submit and reconcile one generation request at a time."""

    def __init__(
        self,
        store: Any,
        registry: GenerationRegistry,
        uploads: LocalUploadCatalog | None = None,
    ) -> None:
        self.store: Any = store
        self.registry = registry
        self.uploads = uploads
        self._busy: set[str] = set()
        self._lock = threading.Lock()

    @staticmethod
    def _scope(request: GenerationRequest) -> tuple[str, ...]:
        return tuple(dict.fromkeys(request.uploads))

    def plan(self, request: GenerationRequest) -> dict[str, Any]:
        linked = self.store.linked_book(request.project_id, request.book_id)
        adapter = self.registry.adapter(request.kind)
        available = adapter is not None
        names = (
            self._scope(request)
            if self.uploads is None
            else tuple(name for name in self._scope(request) if self._allowed(name))
        )
        return {
            "available": available,
            "provider": adapter.name if adapter is not None else None,
            "kind": request.kind,
            "scope": list(names) if available else [],
            "upload_scope": list(names),
            "max_cost": request.max_cost,
            "current_revision": linked.book.revision,
            "requires_paid_confirmation": request.max_cost > 0,
            "requires_scope_confirmation": bool(names),
        }

    def _allowed(self, name: str) -> bool:
        try:
            if self.uploads is not None:
                self.uploads.resolve(name)
        except GenerationError:
            return False
        return True

    def create(self, request: GenerationRequest) -> GenerationRecord:
        linked = self.store.linked_book(request.project_id, request.book_id)
        if linked.book.revision < 1:
            raise GenerationError("stale", "导演本版本无效")
        adapter = self.registry.adapter(request.kind)
        if adapter is None:
            raise GenerationUnavailable("unavailable", "该生成适配器未配置或已禁用")
        scope = self._scope(request)
        if request.uploads and self.uploads is None:
            raise GenerationError("upload_not_configured", "未配置允许上传的本地目录")
        if request.uploads and self.uploads is not None:
            for name in scope:
                self.uploads.resolve(name)
        if scope and (request.approved_scope or "") != ",".join(scope):
            raise GenerationError("scope_not_approved", "必须明确授权将要上传的文件范围")
        if (
            request.confirm_paid
            and request.max_cost > 0
            and request.approved_cost < request.max_cost
        ):
            raise GenerationError("cost_not_approved", "费用上限未得到本次明确授权")
        if not request.confirm_paid and request.max_cost > 0:
            raise GenerationError("payment_not_approved", "该请求将产生费用，必须明确授权本次预算")
        if not isinstance(request.confirm_paid, bool) or (
            request.confirm_paid and request.max_cost > 0 and request.approved_cost <= 0
        ):
            raise GenerationError("payment_not_approved", "付费授权不完整")
        # The adapter's declared upload scope may narrow, but must not expand a user grant.
        adapter_scope = tuple(adapter.upload_scope(request))
        if any(name not in scope for name in adapter_scope):
            raise GenerationError("upload_scope_mismatch", "适配器请求了未获授权的上传文件")
        for name in adapter_scope:
            if self.uploads is None:
                raise GenerationError("upload_not_configured", "未配置允许上传的本地目录")
            self.uploads.read(name)
        scope_payload = {
            "kind": request.kind,
            "max_cost": request.max_cost,
            "approved_cost": request.approved_cost,
            "paid": request.confirm_paid,
            "prompt": request.prompt,
            "revision": linked.book.revision,
            "head": linked.book.head,
        }
        record = self.store.create_generation_request(
            request.project_id,
            request.book_id,
            kind=request.kind,
            provider=adapter.name,
            scope=json.dumps(sorted(scope), ensure_ascii=False, separators=(",", ":")),
            budget=json.dumps(
                scope_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ),
            upload=json.dumps(sorted(scope), ensure_ascii=False, separators=(",", ":")),
        )
        return cast(GenerationRecord, record)

    def reconcile(self, request_id: str) -> GenerationRecord:
        record = self.store.generation_request(request_id)
        if record.state in ("succeeded", "failed", "rejected", "cancelled"):
            return cast(GenerationRecord, record)
        adapter = self.registry.adapter(record.kind)
        if adapter is None:
            raise GenerationUnavailable("unavailable", "该生成适配器当前不可用")
        try:
            receipt = adapter.reconcile(
                GenerationRequest(
                    kind=record.kind,
                    project_id=record.project_id,
                    book_id=record.book_id,
                    prompt="reconcile",
                    max_cost=0,
                    remote_id=record.remote_id,
                )
            )
        except (GenerationError, ValueError):
            return cast(GenerationRecord, record)
        return self._store_receipt(request_id, receipt)

    def _store_receipt(self, request_id: str, receipt: GenerationReceipt) -> GenerationRecord:
        record = self.store.generation_request(request_id)
        if record.state in TERMINAL and record.state != "unknown":
            return cast(GenerationRecord, record)
        return cast(
            GenerationRecord,
            self.store.update_generation_request(
                request_id,
                state=receipt.state,
                submitted=True if record.submitted else None,
                remote_id=receipt.remote_id,
                receipt=receipt.model_dump_json(exclude_none=True),
                error=None
                if receipt.state in ("submitted", "running", "succeeded", "pending")
                else receipt.message or None,
            ),
        )

    def reject(self, request_id: str) -> GenerationRecord:
        record = self.store.generation_request(request_id)
        if record.state in TERMINAL:
            if record.state == "rejected":
                return cast(GenerationRecord, record)
            raise GenerationError("finished", "生成请求已结束，不能再拒绝")
        return cast(
            GenerationRecord,
            self.store.update_generation_request(
                request_id, state="rejected", error="用户拒绝该生成请求"
            ),
        )

    def cancel(self, request_id: str) -> GenerationRecord:
        record = self.store.generation_request(request_id)
        if record.state in TERMINAL:
            if record.state == "cancelled":
                return cast(GenerationRecord, record)
            raise GenerationError("finished", "生成请求已结束，不能再取消")
        return cast(
            GenerationRecord,
            self.store.update_generation_request(
                request_id, state="cancelled", error="用户取消生成请求"
            ),
        )

    def submit(self, request_id: str) -> GenerationRecord:
        record = self.store.generation_request(request_id)
        if record.state in ("succeeded", "failed"):
            return cast(GenerationRecord, record)
        if record.state in ("rejected", "cancelled", "unknown"):
            raise GenerationError("finished", "生成请求已结束，不能重新提交")
        if record.state != "pending":
            return cast(GenerationRecord, record)
        budget = json.loads(record.budget)
        linked = self.store.linked_book(record.project_id, record.book_id)
        if budget.get("revision") != linked.book.revision or budget.get("head") != linked.book.head:
            raise GenerationError("stale", "导演本已改变，请重新创建生成请求")
        adapter = self.registry.adapter(record.kind)
        if adapter is None:
            raise GenerationUnavailable("unavailable", "该生成适配器未配置或已禁用")
        scope = tuple(json.loads(record.upload)) if record.upload else ()
        request = GenerationRequest(
            kind=record.kind,
            project_id=record.project_id,
            book_id=record.book_id,
            prompt=_prompt_from_record(record),
            uploads=scope,
            max_cost=json.loads(record.budget)["max_cost"],
            confirm_paid=json.loads(record.budget)["paid"],
            approved_scope=",".join(scope),
            approved_cost=json.loads(record.budget)["approved_cost"],
        )
        with self._lock:
            if request_id in self._busy:
                raise GenerationError("in_progress", "生成请求正在执行")
            self._busy.add(request_id)
        try:
            if request_id != record.request_id:
                raise GenerationError("invalid_request", "生成请求标识不一致")
            current = self.store.update_generation_request(
                request_id, state="running", submitted=True, error=None
            )
        except BaseException:
            self._busy.discard(request_id)
            raise
        try:
            receipt = adapter.submit(request, idempotency_key=request_id, uploads=scope)
            return self._store_receipt(request_id, receipt)
        except GenerationError as exc:
            return cast(
                GenerationRecord,
                self.store.update_generation_request(
                    request_id, state="unknown" if current.submitted else "failed", error=str(exc)
                ),
            )
        except ValueError as exc:
            return cast(
                GenerationRecord,
                self.store.update_generation_request(request_id, state="unknown", error=str(exc)),
            )
        finally:
            self._busy.discard(request_id)


def _prompt_from_record(record: Any) -> str:
    # The provider prompt is stored in the scoped request metadata; credentials never are.
    metadata = json.loads(record.budget)
    return str(metadata.get("prompt", ""))
