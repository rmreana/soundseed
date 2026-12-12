"""Provider-neutral pieces shared by the LLM adapters (Anthropic, Google Gemini).

Every adapter performs exactly ONE HTTP attempt per call through `app.providers.net.EgressClient`
(`max_retries=0`); the caller owns retries. Failures are normalized to `LLMCallError` and successful
responses to `LLMResponse`, so the creative engine's retry / fallback loop is provider-agnostic.
"""
from __future__ import annotations

from dataclasses import dataclass

from soundseed_contracts.engines import EngineError

from ..net import http_status_of

# EgressClient error codes that describe a failed provider attempt (anything else, e.g. `spend_limit`
# or `consent_required` raised by `spend.authorize`, means the attempt was never made).
PROVIDER_ERROR_CODES = frozenset({"provider_timeout", "provider_unavailable", "invalid_provider_response"})
# `invalid_provider_response` details worth retrying (a fresh generation may be fine); redirects,
# bad links and refused hosts are not.
RETRYABLE_INVALID_DETAILS = frozenset({"body over cap", "content-length over cap", "invalid json",
                                       "content-type refused", "bad content-length"})


class LLMCallError(Exception):
    """One failed attempt. `message` never contains secrets, headers or bodies."""

    def __init__(self, kind: str, message: str, *, status: int | None = None, retryable: bool = True):
        super().__init__(message)
        self.kind = kind  # timeout | network | http | bad_response
        self.status = status
        self.retryable = retryable


@dataclass(frozen=True)
class LLMResponse:
    """A provider answer, normalized.

    `text` is the model's answer text (thought/thinking parts excluded). `problem` is None when the
    generation finished normally; otherwise a short, secret-free reason (refusal, truncation, safety
    block...) and the caller must treat the attempt as failed output.
    """

    text: str
    stop_reason: str | None
    input_tokens: int
    output_tokens: int
    model: str | None
    problem: str | None = None


def nonneg_int(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def to_call_error(exc: EngineError, retryable_status: frozenset[int]) -> LLMCallError:
    """Map an EgressClient provider error to `LLMCallError` (uses the structured status, never `detail` text
    for HTTP statuses)."""
    detail = exc.detail or ""
    if exc.code == "provider_timeout":
        return LLMCallError("timeout", "provider request timed out", retryable=True)
    if exc.code == "provider_unavailable":
        status = http_status_of(exc)
        if status is not None:
            return LLMCallError("http", f"provider returned HTTP {status}", status=status,
                                retryable=status in retryable_status)
        return LLMCallError("network", "provider unreachable", retryable=exc.retryable)
    return LLMCallError("bad_response", "provider response rejected",
                        retryable=detail in RETRYABLE_INVALID_DETAILS)
