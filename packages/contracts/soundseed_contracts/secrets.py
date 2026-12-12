"""Credential hygiene helpers shared by every component."""
from __future__ import annotations

import re

from pydantic import SecretStr

_PLACEHOLDER_RE = re.compile(
    r"^(|your[_-].*|replace[_-].*|changeme.*|change[_-]me.*|placeholder.*|example.*|todo.*|<.*>|none|null|"
    r"dummy.*|test.*|fake.*|\$.*)$",
    re.IGNORECASE,
)
_PLACEHOLDER_PARTS = ("your_", "your-", "replace", "placeholder", "insert", "xxxx", "...", "***")
MIN_SECRET_LENGTH = 20


def is_placeholder_secret(value: str | SecretStr | None) -> bool:
    """True when a credential is unset or still a template placeholder.

    Placeholder credentials MUST be treated as "not configured" and MUST NOT be
    sent to any external service. Values shorter than MIN_SECRET_LENGTH are
    never real provider keys and are treated as placeholders too.
    """
    if value is None:
        return True
    raw = value.get_secret_value() if isinstance(value, SecretStr) else value
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        raw = raw[1:-1].strip()
    if len(raw) < MIN_SECRET_LENGTH or _PLACEHOLDER_RE.match(raw):
        return True
    low = raw.lower()
    return any(part in low for part in _PLACEHOLDER_PARTS)


def usable_secret(value: str | SecretStr | None) -> SecretStr | None:
    """Normalize env input: placeholder/empty -> None, else SecretStr."""
    if is_placeholder_secret(value):
        return None
    raw = value.get_secret_value() if isinstance(value, SecretStr) else value
    return SecretStr(raw.strip())


_REDACT_RE = re.compile(
    r"(?i)(authorization|x-api-key|api[_-]?key|token|secret|password)"
    r"((?:b?['\"])?\s*[:=,]\s*(?:b?['\"])?)"
    r"((?:bearer\s+|basic\s+)?[^\s'\",;&)\]}]+)"
)
# Known provider key shapes: Anthropic/OpenAI-style "sk-…", Google "AIza…" and Google "AQ.…" (F-034).
_KEY_SHAPE_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}|\bAIza[0-9A-Za-z_-]{30,}|\bAQ\.[A-Za-z0-9_-]{20,}")


def redact(text: str, known_secrets: tuple[str, ...] = ()) -> str:
    """Best-effort redaction for log/exception text. Pass the exact configured
    secret values as `known_secrets` wherever they are available."""
    for secret in known_secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = _REDACT_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
    return _KEY_SHAPE_RE.sub("[REDACTED]", text)
