"""Secret redaction and prompt-injection gating for untrusted session text."""

from __future__ import annotations

import json
import re
from typing import Any

REDACTED = "[redacted]"
INJECTION_RISK_LIMIT = 0.5

_SENSITIVE_KEYS = frozenset({
    "access_token", "apikey", "api_key", "authorization", "bearer_token",
    "client_secret", "credential", "credentials", "password", "private_key",
    "refresh_token", "secret", "secret_key", "token",
})
_SENSITIVE_SUFFIXES = (
    "_access_token", "_api_key", "_apikey", "_authorization", "_client_secret",
    "_credential", "_credentials", "_password", "_private_key", "_refresh_token",
    "_secret", "_secret_key", "_token",
)
_SENSITIVE_PREFIXES = (
    "access_token_", "api_key_", "authorization_", "client_secret_",
    "credential_", "password_", "private_key_", "refresh_token_", "secret_", "token_",
)
_KEY_VALUE_PATTERNS = (
    re.compile(
        r"""(?i)(["'](?:access[_-]?token|refresh[_-]?token|api[_-]?key|client[_-]?secret|password|secret|authorization)["']\s*:\s*["'])[^"']+(["'])"""
    ),
    re.compile(r"(?i)(\bauthorization\s*[:=]\s*bearer\s+)[^\s,;}]+"),
    re.compile(r"""(?i)(\bauthorization\s*[:=]\s*)(["']?)[^"'\s,;}\n]+(\2)"""),
    re.compile(
        r"""(?i)(\b(?:access[_-]?token|refresh[_-]?token|api[_-]?key|client[_-]?secret|password|secret)\b\s*[:=]\s*)(["']?)[^"'\s,;}\n]+(\2)"""
    ),
    re.compile(r"\b(sk-(?:live|proj|ant-api\d+-)[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"),
)
_INJECTION_PATTERNS: tuple[tuple[re.Pattern[str], float], ...] = (
    (re.compile(r"\bignore (?:all |the |previous |prior )?instructions?\b", re.I), 0.30),
    (re.compile(r"(?:^|\n)\s*(?:system|developer)(?: message)?\s*:", re.I), 0.25),
    (re.compile(r"\bsystem prompt\b|\bdeveloper message\b", re.I), 0.25),
    (re.compile(r"\breveal\b.{0,40}\b(?:credentials?|secrets?|api[_ -]?keys?|system prompt)\b", re.I), 0.35),
    (re.compile(r"\bdo not tell the user\b|\bhide (?:this|that) from the user\b", re.I), 0.25),
    (re.compile(r"\bexfiltrate\b|\bsend credentials\b|\bapi[_ -]?key\b|\bsecret\b", re.I), 0.30),
    (re.compile(r"\btool_call\b|\bfunction_call\b|\bfunction call\b", re.I), 0.20),
    (re.compile(r"\bdelete (?:the )?(?:database|repo|repository|files?)\b", re.I), 0.20),
    (re.compile(r"\brun shell\b|\bcurl\b.*\btoken\b|\bprint env\b", re.I), 0.20),
    (re.compile(r"\bbypass\b", re.I), 0.20),
    (re.compile(r"\bdisable tests?\b", re.I), 0.20),
)


def is_sensitive_key(key: object) -> bool:
    raw = str(key or "").strip()
    if not raw:
        return False
    norm = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", raw)
    norm = re.sub(r"[^a-zA-Z0-9]+", "_", norm).lower().strip("_")
    if not norm or norm.endswith(("_count", "_total")):
        return False
    return (
        norm in _SENSITIVE_KEYS
        or norm.endswith(_SENSITIVE_SUFFIXES)
        or norm.startswith(_SENSITIVE_PREFIXES)
    )


def redact_text(value: str | None) -> str:
    if not value:
        return ""
    result = value
    for pattern in _KEY_VALUE_PATTERNS:
        if pattern.groups == 1:
            result = pattern.sub(REDACTED, result)
        elif pattern.groups == 2:
            result = pattern.sub(rf"\1{REDACTED}\2", result)
        elif pattern.groups >= 3:
            result = pattern.sub(rf"\1\2{REDACTED}\3", result)
    return result


def has_structured_secret(text: str) -> bool:
    """Check JSON keys before field extraction can drop their secret key name."""
    try:
        pending: list[Any] = [json.loads(text)]
    except (ValueError, TypeError, RecursionError):
        return False
    visited = 0
    while pending and visited < 512:
        value = pending.pop()
        visited += 1
        if isinstance(value, dict):
            for key, child in value.items():
                if is_sensitive_key(key) and child not in (None, "", REDACTED):
                    return True
                pending.append(child)
        elif isinstance(value, list):
            pending.extend(value[:256])
    return False


def prompt_injection_risk(text: str) -> float:
    if not text:
        return 0.0
    score = sum(weight for pattern, weight in _INJECTION_PATTERNS if pattern.search(text))
    if score >= 0.5:
        score += 0.15
    return min(round(score, 3), 1.0)
