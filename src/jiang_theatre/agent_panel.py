"""5G bounded proposal runner for the local workbench.

A proposal is data scoped to one explicitly selected shot and one current
director revision. The runner may call an explicitly configured local
command, but it never receives the host environment, an approval token, or
a writing tool. Accepting a proposal always goes through the normal local
preview and one-shot confirmation path.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess  # nosec B404
import threading
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from jiang_theatre.director import DirectorSheet
from jiang_theatre.workbench.sqlite import SqliteWorkbench

MAX_PAYLOAD_BYTES = 512 * 1024
MAX_AGENT_OUTPUT_BYTES = 256 * 1024
MAX_PROPOSAL_SEGMENTS = 16
MAX_PROPOSAL_BODY = 12000


class ProposalError(ValueError):
    """A controlled proposal error; its message is safe to display locally."""


class ProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    project_id: str
    book_id: str
    shot_id: int = Field(ge=1)
    expected_revision: int = Field(ge=1)
    expected_head: str
    include_storyboard: bool = False
    include_timing: bool = True
    include_materials: bool = False
    instruction: str = Field(min_length=1, max_length=500)


class ProposalDraft(BaseModel):
    """Agent-authored structured deltas; the runner validates and applies only these."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    size: str | None = None
    angle: str | None = None
    movement: str | None = None
    duration_ms: int | None = Field(default=None, ge=1)
    subject_kind: str | None = None
    subject_name: str | None = Field(default=None, max_length=40)
    reason: str = Field(min_length=1, max_length=300)
    summary: str = Field(default="", max_length=MAX_PROPOSAL_BODY)
    # The submitted schema intentionally has no operation_id, approval, lock, or restore.

    def nonempty(self) -> bool:
        return any(
            (
                self.size,
                self.angle,
                self.movement,
                self.duration_ms,
                self.subject_kind,
            )
        )


@dataclass(frozen=True, slots=True)
class ProposalOutcome:
    task_id: str
    status: str
    proposal: ProposalDraft | None = None
    preview: dict[str, Any] | None = None
    message: str = ""
    error: str | None = None
    provider: str = "not_configured"
    cancelled: bool = False
    visible_context: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status,
            "proposal": self.proposal.model_dump(mode="json") if self.proposal else None,
            "preview": self.preview,
            "message": self.message,
            "error": self.error,
            "provider": self.provider,
            "cancelled": self.cancelled,
            "visible_context": self.visible_context,
        }


class ProposalRunner(Protocol):
    """Internal seam for a deterministic test runner; no model credentials are implied."""

    def propose(self, context: dict[str, Any], instruction: str) -> ProposalDraft: ...

    def cancel(self) -> None: ...


def _bounded_json(value: Any) -> str:
    data = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    if len(data.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ProposalError("分享上下文过大，请缩小范围")
    return data


def build_visible_context(
    store: Any,
    request: ProposalRequest,
) -> dict[str, Any]:
    """Build only the data the user explicitly selected, never the full script."""
    linked = store.linked_book(request.project_id, request.book_id)
    book = linked.book
    if book.revision != request.expected_revision or book.head != request.expected_head:
        raise ProposalError("导演本已改变，请重新读取单镜后再发起提案")
    workbench = SqliteWorkbench(store, request.project_id, request.book_id)
    view = workbench.shot(request.shot_id)
    design = view.shot
    shot: dict[str, Any] = {
        "shot_id": design.shot_id,
        "scene": design.scene,
        "episode": design.episode,
        "size": design.size,
        "angle": design.angle,
        "movement": design.movement,
        "duration_ms": design.end_ms - design.start_ms,
        "subject": design.focus.label,
        "locked": design.locked,
        "pieces": [
            {
                "frame_id": piece.frame_id,
                "speaker": piece.speaker,
                "channel": piece.channel,
                "text": piece.text,
            }
            for piece in view.pieces
        ],
    }
    if request.include_storyboard:
        shot["storyboard"] = [
            piece.model_dump(mode="json") if hasattr(piece, "model_dump") else piece
            for piece in view.pieces
        ]
    if request.include_timing:
        shot["timing_ms"] = [
            {"frame_id": moment.frame_id, "start_ms": moment.start_ms, "end_ms": moment.end_ms}
            for moment in design.moments
        ]
    if request.include_materials:
        shot["materials"] = {
            "images": [slot.model_dump(mode="json") for slot in design.images],
            "audios": [slot.model_dump(mode="json") for slot in design.audios],
        }
    context: dict[str, Any] = {
        "project_id": request.project_id,
        "book_id": request.book_id,
        "scope": "single-shot",
        "shot": shot,
    }
    _bounded_json(context)
    return context


def parse_agent_draft(payload: Any) -> ProposalDraft:
    """Only return a validated, bounded edit sheet; never trust agent-supplied auth."""
    if not isinstance(payload, dict):
        raise ProposalError("Agent 提案必须是 JSON 对象")
    candidate = {key: value for key, value in payload.items() if key not in {"task_id", "provider"}}
    try:
        draft = ProposalDraft.model_validate(candidate)
    except ValidationError:
        raise ProposalError("Agent 提案不符合单镜摄影契约") from None
    if not draft.nonempty():
        raise ProposalError("Agent 提案没有可预览的摄影改动")
    if draft.subject_kind and draft.subject_kind not in {
        "person",
        "reaction",
        "prop",
        "speaker",
        "listener",
        "pair",
        "environment",
    }:
        raise ProposalError("Agent 提案的主体类型无效")
    if draft.subject_kind in {"speaker", "environment"} and draft.subject_name:
        raise ProposalError("该主体类型不能指定名称")
    if (
        draft.subject_kind
        and draft.subject_kind not in {"speaker", "environment"}
        and not draft.subject_name
    ):
        raise ProposalError("该主体类型需要名称")
    return draft


def draft_to_sheet(request: ProposalRequest, draft: ProposalDraft) -> DirectorSheet:
    shot: dict[str, Any] = {"shot_id": request.shot_id}
    for key in ("size", "angle", "movement", "duration_ms"):
        value = getattr(draft, key)
        if value is not None:
            shot[key] = value
    if draft.subject_kind:
        subject: dict[str, Any] = {"kind": draft.subject_kind}
        if draft.subject_name:
            subject["name"] = draft.subject_name
        shot["subject"] = subject
    try:
        return DirectorSheet.model_validate(
            {
                "expected_revision": request.expected_revision,
                "expected_head": request.expected_head,
                "reason": draft.reason,
                "shots": [shot],
            }
        )
    except ValidationError:
        raise ProposalError("Agent 提案不在单镜可预览范围内") from None


class CommandProposalRunner:
    """Explicit trusted local command; input on stdin and one JSON object on stdout."""

    def __init__(
        self, command: tuple[str, ...], *, cwd: str | None = None, timeout: float = 10.0
    ) -> None:
        if not command or any(not item or "\x00" in item or len(item) > 4096 for item in command):
            raise ProposalError("Agent 命令无效")
        if timeout <= 0 or timeout > 120:
            raise ProposalError("Agent 超时须在 0 到 120 秒之间")
        self.command = command
        self.cwd = cwd
        self.timeout = timeout
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()
        with self._lock:
            process = self._process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()

    def propose(self, context: dict[str, Any], instruction: str) -> ProposalDraft:
        self._cancel.clear()
        if self.cwd is not None and not os.path.isdir(self.cwd):
            raise ProposalError("Agent 工作目录无效")
        binary = self.command[0]
        if not os.path.isabs(binary) and os.path.sep not in binary and shutil.which(binary) is None:
            raise ProposalError("Agent 命令不可用")
        payload = json.dumps(
            {"instruction": instruction, "selected_context": context},
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        if len(payload) > MAX_PAYLOAD_BYTES:
            raise ProposalError("分享上下文过大，请缩小范围")
        env = {
            key: value
            for key, value in os.environ.items()
            if key in ("PATH", "SystemRoot", "WINDIR", "PYTHONPATH", "PYTHONUTF8")
        }
        try:
            process = subprocess.Popen(  # nosec B603  # noqa: S603
                list(self.command),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.cwd,
                env=env,
            )
        except OSError:
            raise ProposalError("无法启动 Agent 命令") from None
        with self._lock:
            self._process = process
        try:
            try:
                stdout, stderr = process.communicate(payload, timeout=self.timeout)
            except subprocess.TimeoutExpired:
                self.cancel()
                try:
                    process.communicate(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                raise ProposalError("Agent 提案超时") from None
            if self._cancel.is_set():
                raise ProposalError("Agent 提案已取消")
            if process.returncode:
                raise ProposalError("Agent 命令失败")
            if len(stdout) + len(stderr) > MAX_AGENT_OUTPUT_BYTES:
                raise ProposalError("Agent 输出超过上限")
            try:
                raw = json.loads(stdout.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ProposalError("Agent 输出不是有效 JSON") from None
            return parse_agent_draft(raw)
        finally:
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
            with self._lock:
                self._process = None


class LocalProposalStore:
    """Small ephemeral proposal registry for one local API process, separate from the business DB."""

    def __init__(self, store: Any, runner: ProposalRunner | None = None) -> None:
        self.store = store
        self.runner = runner
        self._items: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def create(self, item_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            if len(self._items) >= 64:
                raise ProposalError("待审提案过多，请先处理或清除")
            self._items[item_id] = payload

    def get(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            found = self._items.get(item_id)
            return None if found is None else dict(found)

    def decide(self, item_id: str, decision: str) -> dict[str, Any]:
        with self._lock:
            found = self._items.get(item_id)
            if found is None:
                raise ProposalError("提案不存在或已结束")
            if found["status"] in {"accepted", "rejected", "cancelled", "error"}:
                if found["status"] == decision:
                    return dict(found)
                raise ProposalError("提案已结束，不能再处理")
            found["status"] = decision
            return dict(found)

    def update(self, item_id: str, **changes: Any) -> dict[str, Any]:
        with self._lock:
            found = self._items.get(item_id)
            if found is None:
                raise ProposalError("提案不存在或已结束")
            if found["status"] in {"accepted", "rejected", "cancelled", "error"}:
                raise ProposalError("提案已结束，不能修改")
            found.update(changes)
            return dict(found)

    def listing(self, *, limit: int = 32) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in list(self._items.values())[-limit:]]

    def new_task(self, request: ProposalRequest, context: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if len(self._items) >= 64:
                raise ProposalError("待审提案过多，请先处理或清除")
            proposal_id: str = "p-" + secrets.token_hex(12)
            task = {
                "proposal_id": proposal_id,
                "task_id": proposal_id,
                "project_id": request.project_id,
                "book_id": request.book_id,
                "shot_id": request.shot_id,
                "expected_revision": request.expected_revision,
                "expected_head": request.expected_head,
                "status": "running",
                "instruction": request.instruction,
                "visible_context": context,
                "proposal": None,
                "preview": None,
                "message": "Agent 正在生成提案",
                "error": None,
                "provider": "command" if self.runner else "not_configured",
            }
            self._items[proposal_id] = task
            return dict(task)

    def start_task(
        self,
        proposal_id: str,
        request: ProposalRequest,
        context: dict[str, Any],
        runner: ProposalRunner | None,
        *,
        on_result: Any = None,
    ) -> None:
        def run() -> None:
            if runner is None:
                try:
                    self.update(
                        proposal_id,
                        status="not_configured",
                        message="未配置显式 Agent 命令；没有读取宿主账号或令牌",
                    )
                except ProposalError:
                    return
                return
            try:
                draft = runner.propose(context, request.instruction)
                sheet = draft_to_sheet(request, draft)
                preview = self._preview(request, sheet)
                self.update(
                    proposal_id,
                    status="ready",
                    proposal=draft.model_dump(mode="json"),
                    preview=preview,
                    message="提案已生成，等待审阅",
                )
            except ProposalError as exc:
                message = str(exc) or "Agent 提案失败"
                if message in {"提案已结束，不能修改", "提案不存在或已结束"}:
                    # A human cancellation wins the race with late command output.
                    pass
                elif message == "Agent 提案已取消":
                    self.update(
                        proposal_id, status="cancelled", message="提案已取消", error=message
                    )
                else:
                    self.update(proposal_id, status="error", message="提案未生成", error=message)
            except ValueError as exc:
                with suppress(ProposalError):
                    self.update(
                        proposal_id,
                        status="error",
                        message="提案未生成",
                        error=str(exc) or "提案无法预览",
                    )
            if on_result is not None:
                finished = self.get(proposal_id)
                if finished is not None:
                    on_result(finished)

        threading.Thread(target=run, daemon=True).start()

    def _preview(self, request: ProposalRequest, sheet: Any) -> dict[str, Any]:
        workbench = SqliteWorkbench(self.store, request.project_id, request.book_id)
        review = workbench.preview(sheet)
        return review.model_dump(mode="json", exclude_none=True)

    def cancel(self, proposal_id: str) -> dict[str, Any]:
        found = self.get(proposal_id)
        if found is None:
            raise ProposalError("提案不存在")
        if found["status"] not in {"running", "ready"}:
            return found
        if self.runner is not None:
            self.runner.cancel()
        return self.update(proposal_id, status="cancelled", message="提案已取消")

    def reject(self, proposal_id: str) -> dict[str, Any]:
        return self.decide(proposal_id, "rejected")

    def accept(self, proposal_id: str) -> dict[str, Any]:
        found = self.get(proposal_id)
        if found is None or found["status"] != "ready":
            raise ProposalError("提案尚未就绪或已结束")
        return self.decide(proposal_id, "accepted")
