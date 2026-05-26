from __future__ import annotations

from typing import Any


SENSITIVE_KEYS = {
    "vendor_secret",
    "unit_cost_usd",
    "debug",
    "candidate_note",
    "raw_exception",
    "traceback",
}

SENSITIVE_KEY_SUFFIXES = (
    "_secret",
    "_credential",
    "_credentials",
    "_password",
    "_access_token",
    "_refresh_token",
)

SENSITIVE_EXACT_KEYS = {
    "secret",
    "secrets",
    "credential",
    "credentials",
    "password",
    "token",
}

SENSITIVE_TEXT_FRAGMENTS = (
    "ACME-TIER-2-REBATE",
    "BETA-PRICE-FLOOR",
    "供应商内部返利",
    "合同机密",
    "原始异常堆栈",
)


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower()
    return (
        normalized in SENSITIVE_KEYS
        or normalized in SENSITIVE_EXACT_KEYS
        or any(normalized.endswith(suffix) for suffix in SENSITIVE_KEY_SUFFIXES)
    )


def redact_sensitive(value: Any) -> Any:
    """Return a copy of value without sensitive fields or known secret fragments."""
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            if _is_sensitive_key(str(key)):
                continue
            redacted[str(key)] = redact_sensitive(item)
        return redacted
    if isinstance(value, list):
        return [redact_sensitive(item) for item in value]
    if isinstance(value, tuple):
        return [redact_sensitive(item) for item in value]
    if isinstance(value, str):
        text = value
        for fragment in SENSITIVE_TEXT_FRAGMENTS:
            text = text.replace(fragment, "[REDACTED]")
        return text
    return value


def safe_error_message(error: BaseException | str, max_length: int = 240) -> str:
    message = str(error).replace("\r", " ").replace("\n", " ").strip()
    message = redact_sensitive(message)
    if len(message) > max_length:
        return f"{message[: max_length - 3]}..."
    return message or "操作失败。"
