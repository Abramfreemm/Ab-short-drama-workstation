"""Pure screenplay input limits shared by parsing and filesystem adapters."""

import re

MAX_SCRIPT_BYTES = 2 * 1024 * 1024
MAX_SCRIPT_LINES = 50_000
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class InputSecurityError(ValueError):
    """Raised when an input violates a local trust-boundary rule."""


def validate_script_text(text: str) -> str:
    if not isinstance(text, str):
        raise TypeError("剧本输入必须是字符串")
    normalized = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if len(normalized.encode("utf-8")) > MAX_SCRIPT_BYTES:
        raise InputSecurityError("剧本超过 2 MiB 安全上限")
    if normalized.count("\n") + 1 > MAX_SCRIPT_LINES:
        raise InputSecurityError("剧本行数超过安全上限")
    if _CONTROL_RE.search(normalized):
        raise InputSecurityError("剧本包含不允许的控制字符")
    return normalized
