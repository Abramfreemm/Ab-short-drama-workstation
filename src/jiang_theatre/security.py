"""Local-first input, interchange, and filesystem security boundaries."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from jiang_theatre.models import ExportEnvelope, PipelineResult
from jiang_theatre.provenance import SourceMap
from jiang_theatre.text import MAX_SCRIPT_BYTES as MAX_SCRIPT_BYTES
from jiang_theatre.text import MAX_SCRIPT_LINES as MAX_SCRIPT_LINES
from jiang_theatre.text import InputSecurityError as InputSecurityError
from jiang_theatre.text import validate_script_text as validate_script_text

MAX_JSON_BYTES = 32 * 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_JSON_NODES = 300_000
_SECRET_KEYS = {
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "token",
    "secret",
    "password",
    "passwd",
    "authorization",
    "cookie",
    "credential",
    "credentials",
    "private_key",
}


def _file_size(path: Path, limit: int) -> int:
    if path.is_symlink():
        raise InputSecurityError("为避免路径替换，输入文件不能是符号链接")
    if not path.is_file():
        raise InputSecurityError("输入路径不是普通文件")
    size = path.stat().st_size
    if size > limit:
        raise InputSecurityError("输入文件超过大小上限")
    return size


def read_bounded(path: Path, limit: int) -> bytes:
    _file_size(path, limit)
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise InputSecurityError("输入文件超过大小上限")
    return data


def read_script(path: str | Path) -> str:
    """Legacy text-only return type; use read_document for provenance."""
    from jiang_theatre.importers import read_document

    return read_document(path).text


def _reject_constant(value: str) -> None:
    raise InputSecurityError(f"JSON 包含非法数值：{value}")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise InputSecurityError(f"JSON 包含重复字段：{key}")
        result[key] = value
    return result


def inspect_json_payload(payload: Any) -> None:
    """Bound nesting/nodes and reject secret-bearing or non-string-keyed objects."""

    stack: list[tuple[Any, int]] = [(payload, 0)]
    visited = 0
    while stack:
        value, depth = stack.pop()
        visited += 1
        if visited > MAX_JSON_NODES or depth > MAX_JSON_DEPTH:
            raise InputSecurityError("JSON 结构超过深度或节点上限")
        if isinstance(value, dict):
            for key, child in value.items():
                if not isinstance(key, str):
                    raise InputSecurityError("JSON 对象字段名必须是字符串")
                normalized = key.strip().lower().replace("-", "_")
                if normalized in _SECRET_KEYS or normalized.endswith(
                    ("_api_key", "_secret", "_password")
                ):
                    raise InputSecurityError(f"导入导出不允许包含敏感字段：{key}")
                stack.append((child, depth + 1))
        elif isinstance(value, list):
            stack.extend((child, depth + 1) for child in value)


def parse_json(text: str) -> Any:
    try:
        payload = json.loads(
            text, parse_constant=_reject_constant, object_pairs_hook=_unique_object
        )
    except (json.JSONDecodeError, RecursionError) as exc:
        raise InputSecurityError("文件不是有效 JSON") from exc
    inspect_json_payload(payload)
    return payload


def read_json_object(path: str | Path) -> dict[str, Any]:
    """Apply the same file and structural limits before choosing a document contract."""
    try:
        payload = parse_json(read_bounded(Path(path), MAX_JSON_BYTES).decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise InputSecurityError("文件不是有效的 UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise InputSecurityError("JSON 顶层必须是对象")
    return payload


def read_result(path: str | Path) -> ExportEnvelope:
    return ExportEnvelope.model_validate(read_json_object(path))


def safe_output_path(root: str | Path, relative: str | Path) -> Path:
    """Resolve a batch output path while preventing absolute/traversal escape."""

    candidate_relative = Path(relative)
    if candidate_relative.is_absolute() or candidate_relative.drive:
        raise InputSecurityError("批量输出文件名必须是相对路径")
    base = Path(root).resolve()
    candidate = (base / candidate_relative).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise InputSecurityError("输出路径逃逸指定目录") from exc
    if candidate == base:
        raise InputSecurityError("输出路径不能是目录本身")
    return candidate


def result_envelope(result: PipelineResult, source_map: SourceMap | None = None) -> ExportEnvelope:
    envelope = ExportEnvelope(
        result=result, source_map=source_map, schema_version="1.1" if source_map else "1.0"
    )
    inspect_json_payload(envelope.model_dump(mode="json"))
    return envelope


def write_json_atomic(
    path: str | Path, payload: ExportEnvelope, *, overwrite: bool = False
) -> Path:
    return write_contract_atomic(path, payload, overwrite=overwrite)


def write_contract_atomic(path: str | Path, payload: BaseModel, *, overwrite: bool = False) -> Path:
    """Publish a validated contract only if it fits the reader's limits."""
    document = payload.model_dump(mode="json", exclude_none=True)
    inspect_json_payload(document)
    serialized = (
        json.dumps(
            document,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    )
    if len(serialized.encode("utf-8")) > MAX_JSON_BYTES:
        raise InputSecurityError("JSON 输出超过可读大小上限")
    return write_text_atomic(path, serialized, overwrite=overwrite)


def write_text_atomic(path: str | Path, content: str, *, overwrite: bool = False) -> Path:
    """Publish a UTF-8 document using the same no-clobber policy as JSON."""
    destination = Path(path)
    if destination.is_symlink():
        raise InputSecurityError("输出文件不能是符号链接")
    if destination.exists() and not overwrite:
        raise FileExistsError(f"输出已存在：{destination}")
    if len(content.encode("utf-8")) > MAX_JSON_BYTES:
        raise InputSecurityError("文本输出超过可读大小上限")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=destination.parent,
            prefix=".jiang-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_name = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary_name, 0o600)
        if overwrite:
            os.replace(temporary_name, destination)
        elif os.name == "nt":
            # Windows rename fails if another writer published after the existence check.
            os.rename(temporary_name, destination)
        else:
            # POSIX rename would overwrite; a same-directory link publishes only if absent.
            os.link(temporary_name, destination)
    finally:
        if temporary_name and os.path.exists(temporary_name):
            os.unlink(temporary_name)
    return destination
