"""Bounded stdio MCP client and read-only Agent Bridge for explicit local servers.

The bridge never discovers credentials, opens a network transport, approves a
revision, or accepts executable paths from model/tool input. Callers configure
the executable, cwd and environment in trusted host code.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import signal
import subprocess  # nosec B404
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from jiang_theatre import __version__
from jiang_theatre.mcp_server import PREFERRED_PROTOCOL, SUPPORTED_PROTOCOLS

ALLOWED_TOOLS = frozenset({"list_projects", "list_books", "get_shot", "preview_shot_change"})
_READ_ONLY_ANNOTATIONS = frozenset(
    {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
)
_MAX_STDOUT_LINE = 4 * 1024 * 1024
_MAX_STDERR = 16 * 1024
_MAX_ARGUMENTS = 128
_MAX_ARG_LENGTH = 8192
_DEFAULT_TIMEOUT = 5.0

BridgeStatus = Literal["ok", "unsupported", "error", "timeout", "cancelled", "closed"]


class BridgeError(Exception):
    def __init__(self, status: BridgeStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True, slots=True)
class BridgeConfig:
    """Host-provided executable configuration; never populated from MCP input."""

    executable: str
    args: tuple[str, ...] = ()
    cwd: Path | None = None
    env: tuple[tuple[str, str], ...] = ()
    timeout: float = _DEFAULT_TIMEOUT

    def __post_init__(self) -> None:
        if (
            not isinstance(self.executable, str)
            or not self.executable.strip()
            or "\x00" in self.executable
            or len(self.executable) > 4096
        ):
            raise ValueError("桥接程序路径无效")
        if not isinstance(self.args, tuple) or len(self.args) > _MAX_ARGUMENTS:
            raise ValueError("桥接参数过多或无效")
        if any(
            not isinstance(arg, str) or "\x00" in arg or len(arg) > _MAX_ARG_LENGTH
            for arg in self.args
        ):
            raise ValueError("桥接参数无效")
        if self.cwd is not None and (not isinstance(self.cwd, Path) or not self.cwd.is_dir()):
            raise ValueError("桥接工作目录无效")
        if not isinstance(self.env, tuple) or len(self.env) > 128:
            raise ValueError("桥接环境变量过多或无效")
        for key, value in self.env:
            if (
                not isinstance(key, str)
                or not key
                or "=" in key
                or "\x00" in key
                or not isinstance(value, str)
                or "\x00" in value
            ):
                raise ValueError("桥接环境变量无效")
        if not isinstance(self.timeout, (int, float)) or not 0 < self.timeout <= 120:
            raise ValueError("桥接超时须在 0 到 120 秒之间")
        # The caller must provide every child environment variable explicitly.
        # We intentionally do not inherit credentials from the host environment.


@dataclass(frozen=True, slots=True)
class BridgeDescriptor:
    ok: bool
    status: BridgeStatus
    message: str
    server: dict[str, Any] | None = None
    protocol_version: str | None = None
    capabilities: dict[str, Any] | None = None
    tools: tuple[dict[str, Any], ...] = ()
    allowed_tools: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "message": self.message,
            "server": self.server,
            "protocol_version": self.protocol_version,
            "capabilities": self.capabilities,
            "tools": list(self.tools),
            "allowed_tools": list(self.allowed_tools),
        }


@dataclass(frozen=True, slots=True)
class BridgeResult:
    ok: bool
    status: BridgeStatus
    message: str
    tool: str | None = None
    data: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "message": self.message,
            "tool": self.tool,
            "data": self.data,
        }


def _terminate_process_tree(process: subprocess.Popen[bytes]) -> None:
    """Terminate a timed-out/cancelled MCP child and its child processes."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        taskkill = shutil.which("taskkill") or "taskkill.exe"
        subprocess.run(  # nosec B603  # noqa: S603
            [taskkill, "/PID", str(process.pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
    else:
        with suppress(ProcessLookupError, AttributeError):
            # POSIX only; guarded so Windows static type checkers stay happy.
            killer = getattr(os, "killpg", None)
            getter = getattr(os, "getpgid", None)
            if killer is not None and getter is not None:
                killer(getter(process.pid), signal.SIGTERM)
            time.sleep(0.05)
    with suppress(OSError):
        process.kill()
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=1)


class _StdioClient:
    def __init__(self, config: BridgeConfig) -> None:
        self.config = config
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            self.process = subprocess.Popen(  # nosec B603  # noqa: S603
                [config.executable, *config.args],
                cwd=config.cwd,
                env=dict(config.env),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                creationflags=creationflags,
                start_new_session=os.name != "nt",
            )
        except (OSError, ValueError) as exc:
            raise BridgeError("error", f"无法启动 MCP 服务：{exc}") from None
        self._next_id = 1
        self._lines: queue.Queue[bytes] = queue.Queue()
        self._stderr_data: list[bytes] = []
        self._closed = False
        self._start_readers()

    def _start_readers(self) -> None:
        if self.process.stdout is None or self.process.stderr is None:
            raise BridgeError("error", "MCP 子进程管道不可用")

        def read_stdout() -> None:
            stream = self.process.stdout
            if stream is None:
                return
            try:
                for line in iter(stream.readline, b""):
                    self._lines.put(line)
            finally:
                self._lines.put(b"")

        def read_stderr() -> None:
            stream = self.process.stderr
            if stream is None:
                return
            total = 0
            while True:
                chunk = stream.read(2048)
                if not chunk:
                    return
                if total < _MAX_STDERR:
                    self._stderr_data.append(chunk[: _MAX_STDERR - total])
                    total += len(chunk)

        threading.Thread(target=read_stdout, daemon=True).start()
        threading.Thread(target=read_stderr, daemon=True).start()

    def request(
        self, method: str, params: dict[str, Any], *, timeout: float | None = None
    ) -> dict[str, Any]:
        if self._closed:
            raise BridgeError("closed", "MCP 服务已关闭")
        request_id = self._next_id
        self._next_id += 1
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        try:
            if self.process.stdin is None:
                raise BridgeError("closed", "MCP 服务输入管道不可用")
            self.process.stdin.write(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                + b"\n"
            )
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise BridgeError("closed", f"MCP 服务不可写：{exc}") from None
        return self._wait_response(
            request_id, timeout if timeout is not None else self.config.timeout
        )

    def _wait_response(self, request_id: int, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BridgeError("timeout", "MCP 服务响应超时")
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                raise BridgeError("timeout", "MCP 服务响应超时") from None
            if not line:
                raise BridgeError("closed", "MCP 服务已退出")
            if len(line) > _MAX_STDOUT_LINE:
                raise BridgeError("error", "MCP 响应行超过长度上限")
            try:
                message = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(message, dict) or message.get("id") != request_id:
                continue
            error = message.get("error")
            if isinstance(error, dict):
                code = error.get("code")
                message_text = error.get("message")
                if not isinstance(code, int) or not isinstance(message_text, str):
                    raise BridgeError("error", "MCP 错误响应格式无效")
                if code == -32601:
                    raise BridgeError("unsupported", f"MCP 方法不支持：{message_text}")
                if code == -32602:
                    raise BridgeError("unsupported", f"MCP 参数不受支持：{message_text}")
                raise BridgeError("error", f"MCP 错误 {code}：{message_text}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise BridgeError("error", "MCP 成功响应缺少对象结果")
            return result

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.process.stdin is not None:
                self.process.stdin.close()
        except OSError:
            pass
        _terminate_process_tree(self.process)
        for stream in (self.process.stdout, self.process.stderr):
            if stream is not None:
                with suppress(OSError):
                    stream.close()


class AgentBridge:
    """A single read-only MCP server connection, safe to cancel on timeout."""

    def __init__(self, config: BridgeConfig) -> None:
        if not isinstance(config, BridgeConfig):
            raise ValueError("需要显式的 BridgeConfig")
        self.config = config
        self._client: _StdioClient | None = None
        self._descriptor: BridgeDescriptor | None = None
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._active_request: dict[str, Any] | None = None

    @property
    def descriptor(self) -> BridgeDescriptor | None:
        return self._descriptor

    def _ensure_client(self) -> _StdioClient:
        if self._client is None:
            self._client = _StdioClient(self.config)
        return self._client

    def start(self) -> BridgeDescriptor:
        """Initialize MCP, require tools capability, and discover safe tools only."""
        with self._lock:
            try:
                client = self._ensure_client()
                initialized = client.request(
                    "initialize",
                    {
                        "protocolVersion": PREFERRED_PROTOCOL,
                        "capabilities": {},
                        "clientInfo": {"name": "jiang-theatre-bridge", "version": __version__},
                    },
                )
                protocol = initialized.get("protocolVersion")
                if not isinstance(protocol, str) or protocol not in SUPPORTED_PROTOCOLS:
                    raise BridgeError("error", "MCP 服务协议版本不受支持")
                capabilities = initialized.get("capabilities")
                if not isinstance(capabilities, dict) or not isinstance(
                    capabilities.get("tools"), dict
                ):
                    raise BridgeError("unsupported", "MCP 服务未声明 tools 能力")
                server = initialized.get("serverInfo")
                if not isinstance(server, dict):
                    server = {}
                if self._client is None or self._client.process.stdin is None:
                    raise BridgeError("closed", "MCP 服务输入管道不可用")
                self._client.process.stdin.write(
                    json.dumps(
                        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
                    ).encode("utf-8")
                    + b"\n"
                )
                self._client.process.stdin.flush()
                listed = client.request("tools/list", {})
                raw_tools = listed.get("tools")
                if not isinstance(raw_tools, list):
                    raise BridgeError("error", "MCP tools/list 响应格式无效")
                discovered: list[dict[str, Any]] = []
                allowed: list[str] = []
                for tool in raw_tools:
                    if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                        raise BridgeError("error", "MCP 工具定义无效")
                    name = tool["name"]
                    if name not in ALLOWED_TOOLS:
                        continue
                    annotations = tool.get("annotations")
                    if name == "list_projects":
                        if annotations is not None and (
                            not isinstance(annotations, dict)
                            or not _READ_ONLY_ANNOTATIONS.issubset(annotations)
                            or annotations.get("readOnlyHint") is not True
                        ):
                            raise BridgeError("unsupported", "工具未声明为只读")
                    else:
                        if (
                            not isinstance(annotations, dict)
                            or annotations.get("readOnlyHint") is not True
                        ):
                            raise BridgeError("unsupported", "工具未声明为只读")
                    schema = tool.get("inputSchema")
                    if not isinstance(schema, dict) or schema.get("type") != "object":
                        raise BridgeError("error", "MCP 工具输入 Schema 无效")
                    discovered.append(
                        {
                            "name": name,
                            "description": tool.get("description", "")
                            if isinstance(tool.get("description", ""), str)
                            else "",
                            "inputSchema": schema,
                            "annotations": annotations if isinstance(annotations, dict) else {},
                        }
                    )
                    allowed.append(name)
                descriptor = BridgeDescriptor(
                    ok=bool(allowed),
                    status="ok" if allowed else "unsupported",
                    message="已发现只读工具" if allowed else "MCP 服务没有允许的只读工具",
                    server=server,
                    protocol_version=protocol,
                    capabilities=capabilities,
                    tools=tuple(discovered),
                    allowed_tools=tuple(allowed),
                )
                self._descriptor = descriptor
                return descriptor
            except BridgeError as exc:
                self.close()
                self._descriptor = BridgeDescriptor(
                    ok=False, status=exc.status, message=exc.message
                )
                return self._descriptor

    def call(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> BridgeResult:
        """Call one discovered read-only tool; never accepts a path or command."""
        with self._lock:
            if self._descriptor is None or not self._descriptor.ok:
                return BridgeResult(ok=False, status="unsupported", message="桥接尚未成功连接")
            if name not in ALLOWED_TOOLS or name not in self._descriptor.allowed_tools:
                return BridgeResult(
                    ok=False,
                    status="unsupported",
                    message="工具未在允许的只读工具范围内",
                    tool=name,
                )
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                return BridgeResult(
                    ok=False, status="error", message="工具参数必须是对象", tool=name
                )
            try:
                if self._client is None:
                    raise BridgeError("closed", "MCP 服务已关闭")
                result = self._client.request(
                    "tools/call",
                    {"name": name, "arguments": arguments},
                    timeout=timeout,
                )
                if result.get("isError") is True:
                    return BridgeResult(
                        ok=False, status="error", message="MCP 工具报告执行错误", tool=name
                    )
                structured = result.get("structuredContent")
                if isinstance(structured, dict):
                    data = structured
                else:
                    content = result.get("content", [])
                    text = ""
                    if isinstance(content, list):
                        for item in content:
                            if isinstance(item, dict) and item.get("type") == "text":
                                text += str(item.get("text", ""))
                    try:
                        parsed = json.loads(text)
                    except (TypeError, json.JSONDecodeError):
                        raise BridgeError("error", "MCP 工具结果不是 JSON 对象") from None
                    if not isinstance(parsed, dict):
                        raise BridgeError("error", "MCP 工具结果不是 JSON 对象")
                    data = parsed
                return BridgeResult(
                    ok=True, status="ok", message="工具调用成功", tool=name, data=data
                )
            except BridgeError as exc:
                if exc.status in ("timeout", "cancelled"):
                    self.close()
                return BridgeResult(ok=False, status=exc.status, message=exc.message, tool=name)

    def cancel(self) -> None:
        """Close the transport; any in-flight call fails with a closed/timeout state."""
        self._cancel.set()
        self.close()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> AgentBridge:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


def bridge_status_for_missing_agent(provider: str) -> dict[str, Any]:
    """Return an honest availability marker when no trusted executable is configured."""
    return {
        "provider": provider,
        "configured": False,
        "status": "not_configured",
        "message": "未配置受信的可执行文件；不会读取宿主令牌或假定登录",
    }


def _cli_command(args: argparse.Namespace) -> int:
    if args.action == "describe":
        described_provider: str = args.provider
        print(
            json.dumps(
                {
                    "configured": False,
                    "provider": described_provider,
                    "status": "not_configured",
                    "codex": bridge_status_for_missing_agent("codex"),
                    "workbuddy": bridge_status_for_missing_agent("workbuddy"),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0
    provider: str = args.provider
    raw_command: list[str] = list(args.command)
    command = raw_command
    if command and command[0] == "--":
        command = command[1:]
    executable = command[0] if command else ""
    if not executable:
        print(
            json.dumps(
                {
                    "configured": False,
                    "provider": provider,
                    "status": "not_configured",
                    "codex": bridge_status_for_missing_agent("codex"),
                    "workbuddy": bridge_status_for_missing_agent("workbuddy"),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0
    env: list[tuple[str, str]] = []
    env_values: list[str] = list(args.env)
    for item in env_values:
        if "=" not in item:
            raise ValueError("桥接环境变量必须是 KEY=VALUE")
        key, value = item.split("=", 1)
        env.append((key, value))
    config = BridgeConfig(
        executable=executable,
        args=tuple(command[1:]),
        cwd=Path(args.cwd) if args.cwd else None,
        env=tuple(env),
        timeout=args.timeout,
    )
    with AgentBridge(config) as bridge:
        descriptor = bridge.start()
        result: dict[str, Any] = {
            "configured": True,
            "provider": provider,
            "descriptor": descriptor.to_dict(),
            "calls": {},
        }
        if descriptor.ok:
            call_values: list[str] = list(args.call)
            for raw in call_values:
                tool_name, _, text = raw.partition("=")
                try:
                    arguments = json.loads(text) if text else {}
                except json.JSONDecodeError:
                    raise ValueError("桥接工具参数必须是 JSON 对象") from None
                result["calls"][tool_name] = bridge.call(tool_name, arguments).to_dict()
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0


def add_agent_bridge_commands(parser: Any) -> None:
    commands = parser.add_subparsers(dest="action", required=True)
    describe = commands.add_parser("describe", help="显示桥接是否配置；不读取任何宿主登录信息")
    describe.add_argument(
        "--provider",
        choices=["codex", "workbuddy", "custom"],
        default="custom",
    )
    describe.set_defaults(handler=_cli_command)

    probe = commands.add_parser("probe", help="显式启动一个受信 MCP stdio 服务并发现只读工具")
    probe.add_argument("--provider", choices=["codex", "workbuddy", "custom"], default="custom")
    probe.add_argument("command", nargs=argparse.REMAINDER, help="执行文件及其参数；放在选项之后")
    probe.add_argument("--cwd", type=Path)
    probe.add_argument("--env", action="append", default=[], metavar="KEY=VALUE")
    probe.add_argument("--timeout", type=float, default=_DEFAULT_TIMEOUT)
    probe.add_argument(
        "--call",
        action="append",
        default=[],
        metavar="TOOL=JSON",
        help="可选：调用一个已发现的只读工具（仅 list_projects/list_books/get_shot/preview_shot_change）",
    )
    probe.set_defaults(handler=_cli_command)
