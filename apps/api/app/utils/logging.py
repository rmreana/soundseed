"""Structured (JSON-lines) logging with secret redaction (F-010).

Never log request bodies, headers or provider responses. `SecretRedactingFilter` scrubs the exact
configured secret values plus key-shaped strings from every record; `redact()` is applied again in
the formatter. httpx/httpcore are pinned at WARNING so they never log request lines with headers.
"""
from __future__ import annotations

import json
import logging
import sys

from soundseed_contracts.secrets import redact

_RESERVED = set(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


class SecretRedactingFilter(logging.Filter):
    def __init__(self, secrets: tuple[str, ...] = ()):
        super().__init__()
        self.secrets = tuple(s for s in secrets if s)

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            msg = str(record.msg)
        record.msg = redact(msg, self.secrets)
        record.args = None
        for key, value in list(record.__dict__.items()):
            if key not in _RESERVED and isinstance(value, str):
                setattr(record, key, redact(value, self.secrets))
        return True


class JsonFormatter(logging.Formatter):
    def __init__(self, secrets: tuple[str, ...] = ()):
        super().__init__()
        self.secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage(), self.secrets),
        }
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = redact(value, self.secrets) if isinstance(value, str) else value
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info), self.secrets)
        return redact(json.dumps(payload, default=str), self.secrets)


def setup_logging(level: str = "INFO", secrets: tuple[str, ...] = ()) -> None:
    root = logging.getLogger("soundseed")
    for h in list(root.handlers):
        if getattr(h, "_soundseed", False):
            root.removeHandler(h)
    handler = logging.StreamHandler(sys.stderr)
    handler._soundseed = True  # type: ignore[attr-defined]
    handler.setFormatter(JsonFormatter(secrets))
    handler.addFilter(SecretRedactingFilter(secrets))
    root.addHandler(handler)
    root.setLevel(level.upper())
    root.propagate = False
    for name in ("httpx", "httpcore", "python_multipart", "multipart"):
        logging.getLogger(name).setLevel(logging.WARNING)
    # uvicorn's own loggers get the same scrubbing
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, SecretRedactingFilter) for f in lg.filters):
            lg.addFilter(SecretRedactingFilter(secrets))
