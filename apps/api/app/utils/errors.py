"""Application errors rendered as the contract error envelope."""
from __future__ import annotations

from typing import Any


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, details: list[dict[str, Any]] | None = None,
                 headers: dict[str, str] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


def not_found(what: str = "Resource") -> AppError:
    return AppError(404, "not_found", f"{what} not found")


def conflict(message: str) -> AppError:
    return AppError(409, "conflict", message)


def bad_request(message: str) -> AppError:
    return AppError(400, "bad_request", message)


def validation_error(message: str, details: list[dict[str, Any]] | None = None) -> AppError:
    return AppError(422, "validation_error", message, details)


# Fixed user-facing messages for engine error codes (F-015): engine-provided text goes to logs only.
ENGINE_MESSAGES: dict[str, str] = {
    "unsupported_media": "This file is not a supported, valid media file.",
    "audio_too_long": "The audio is longer than the allowed maximum duration.",
    "provider_unavailable": "An external provider is unavailable right now. Try again later.",
    "provider_timeout": "An external provider timed out. Try again.",
    "invalid_provider_response": "A provider returned invalid data. Try again.",
    "spend_limit": "This paid or external call is not allowed by the current spending settings.",
    "consent_required": "This campaign has not consented to external providers.",
    "render_failed": "The video could not be rendered. Retry or regenerate the concept.",
    "render_timeout": "Rendering took too long and was stopped. Try again.",
    "invalid_concept": "The concept is not valid for its segment or references. Edit or regenerate it.",
    "invalid_segment": "The selected excerpt is not valid for this track.",
    "invalid_request": "The request is not valid.",
    "no_distinct_concept": "No new concept distinct from the existing ones could be produced. Edit a concept instead.",
    "media_tools_unavailable": "Media processing tools are unavailable on the server.",
    "analysis_failed": "The music analysis failed. Retry the analysis.",
}
_CODE_RE = __import__("re").compile(r"^[a-z][a-z0-9_]{0,63}$")


def safe_code(code: object) -> str:
    return code if isinstance(code, str) and _CODE_RE.match(code) else "engine_error"


def engine_message(code: str) -> str:
    return ENGINE_MESSAGES.get(code, "Processing failed. You can retry this step.")
