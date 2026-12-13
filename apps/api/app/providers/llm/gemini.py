"""Minimal typed adapter for the Google Gemini API `generateContent` method over the egress module (F-008).

`send_generate_request()` performs exactly ONE HTTP attempt through `app.providers.net.EgressClient`
(`max_retries=0`). The EgressClient is the ONLY place that calls `spend.authorize(...)` (once per HTTP
attempt, `paid=True`, cost reserved from the output + thinking token caps) and `spend.record(...)` (after
every attempt, via the `usage=` callback below). Retries/backoff belong to the caller, so
authorizations == HTTP attempts.

Hard rules: fixed host `generativelanguage.googleapis.com` over HTTPS, model id validated before it is
placed in the URL path, the API key is sent ONLY in the `x-goog-api-key` header (never as a `?key=` query
parameter: URLs end up in logs and error text), redirects never followed (refused on POST), explicit
timeout, response size cap, no headers / bodies / keys in exceptions or logs. No tools are sent.

Docs relied on (Gemini API, read 2026-12-12): generateContent API reference (endpoint, request/response
shape, finishReason / blockReason enums, usageMetadata), structured output guide (`responseMimeType` +
`responseJsonSchema`), thinking guide (`thinkingConfig.thinkingLevel`, thought tokens), models and
pricing pages (model ids, USD per 1M tokens; output price includes thinking tokens), API-key guide
(`x-goog-api-key`), troubleshooting / API errors (retry only 408/429/5xx).
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from pydantic import SecretStr
from soundseed_contracts.engines import EngineError, SpendGuard
from soundseed_contracts.models import ProviderUsageRecord

from ..net import (
    OUTCOME_OK,
    AttemptOutcome,
    EgressClient,
    HttpResult,
    settles_at_zero,
)
from .base import (
    PROVIDER_ERROR_CODES,
    LLMCallError,
    LLMResponse,
    nonneg_int,
    to_call_error,
)

GEMINI_HOST = "generativelanguage.googleapis.com"
GEMINI_API_BASE = f"https://{GEMINI_HOST}/v1beta/models"
CAPABILITY = "llm"
PROVIDER = "gemini"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
# Docs: retry only transient errors (408, 429, 5xx); never 400/401/402/403/404.
RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})

# Used when `settings.gemini_text_model == ""`. Stable model the models page recommends for new projects,
# supports structured output and thinking levels, low price (see PRICES_PER_MTOK).
DEFAULT_TEXT_MODEL = "gemini-3.5-flash-lite"
# Thinking tokens are billed at the output rate. Gemini 3+/4 models take `thinkingLevel` (LOW is accepted by
# every current Gemini 3/4 text model); the docs give no numeric cap, so the reservation adds this many
# tokens on top of `maxOutputTokens` to stay pessimistic.
THINKING_LEVEL = "LOW"
THINKING_RESERVE_TOKENS = 8000

_MODEL_RE = re.compile(r"^gemini-[a-z0-9][a-z0-9.\-]{0,58}$")

# USD per 1M tokens (input, output incl. thinking), Standard paid tier. Where a price rises on a known
# date or with prompt size, the HIGHER value is used. Unknown models use the most expensive row.
PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    "gemini-4-carbon": (4.0, 20.0),
    "gemini-4-neon": (3.0, 15.0),
    "gemini-4-hydrogen": (1.5, 7.5),
    "gemini-3.8-flash": (1.5, 7.5),  # $0.75/$3.75 until 2026-12-31, then $1.50/$7.50
    "gemini-3.6-flash": (1.5, 7.5),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.1-pro-preview": (4.0, 18.0),  # >200k-token prompt tier
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-2.5-flash-lite": (0.10, 0.40),
}
FALLBACK_PRICE = (4.0, 20.0)

# Normal completion. Every other finishReason (MAX_TOKENS, SAFETY, RECITATION, ...) is a failed output.
OK_FINISH = "STOP"
KNOWN_FINISH = frozenset({
    "FINISH_REASON_UNSPECIFIED", "STOP", "MAX_TOKENS", "SAFETY", "RECITATION", "LANGUAGE", "OTHER", "BLOCKLIST",
    "PROHIBITED_CONTENT", "SPII", "MALFORMED_FUNCTION_CALL", "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT",
    "IMAGE_OTHER", "NO_IMAGE", "IMAGE_RECITATION", "UNEXPECTED_TOOL_CALL", "TOO_MANY_TOOL_CALLS",
    "MISSING_THOUGHT_SIGNATURE", "MALFORMED_RESPONSE", "ESCALATION", "PUP_LIMITED_DISABLED", "CONTINUATION",
})


def resolve_model(configured: str | None) -> str:
    """The model id to use: the configured one, or `DEFAULT_TEXT_MODEL` when empty."""
    return (configured or "").strip() or DEFAULT_TEXT_MODEL


def valid_model(model: str) -> bool:
    """Model ids are placed in the URL path, so only plain `gemini-...` ids are accepted."""
    return bool(_MODEL_RE.fullmatch(model)) and ".." not in model


def generate_url(model: str) -> str:
    if not valid_model(model):
        raise ValueError("invalid Gemini model id")
    return f"{GEMINI_API_BASE}/{model}:generateContent"


def price_for(model: str) -> tuple[float, float]:
    return PRICES_PER_MTOK.get(model, FALLBACK_PRICE)


def estimate_cost_usd(model: str, input_tokens: float, output_tokens: float) -> float:
    pin, pout = price_for(model)
    return round((input_tokens * pin + output_tokens * pout) / 1_000_000, 6)


def supports_thinking_level(model: str) -> bool:
    return not model.startswith("gemini-2")


def to_gemini_schema(schema: Any) -> Any:
    """Rewrite the shared JSON schema for `responseJsonSchema`: nullable `anyOf` pairs become a type array
    (`["string", "null"]`), which the structured-output guide lists explicitly."""
    if isinstance(schema, list):
        return [to_gemini_schema(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    alts = schema.get("anyOf")
    if (isinstance(alts, list) and len(schema) == 1 and len(alts) == 2
            and all(isinstance(a, dict) and set(a) == {"type"} and isinstance(a["type"], str) for a in alts)
            and "null" in {a["type"] for a in alts}):
        return {"type": [a["type"] for a in alts]}
    return {k: to_gemini_schema(v) for k, v in schema.items()}


def build_body(*, model: str, system: str, user: str, schema: dict, max_output_tokens: int) -> dict[str, Any]:
    """generateContent request: constant system instruction, one user turn, strict JSON output, no tools."""
    config: dict[str, Any] = {
        "responseMimeType": "application/json",
        "responseJsonSchema": to_gemini_schema(schema),
        "maxOutputTokens": int(max_output_tokens),
        "candidateCount": 1,
    }
    if supports_thinking_level(model):
        config["thinkingConfig"] = {"thinkingLevel": THINKING_LEVEL, "includeThoughts": False}
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": config,
    }


def reserved_output_tokens(body: dict[str, Any]) -> int:
    cfg = body.get("generationConfig", {})
    extra = THINKING_RESERVE_TOKENS if "thinkingConfig" in cfg else 0
    return int(cfg.get("maxOutputTokens", 0)) + extra


def build_client(settings, transport=None, *, resolver=None, sleep=None) -> EgressClient:
    """EgressClient restricted to the Gemini host. Raises ValueError if the host is not (yet) in the frozen
    egress allowlist. `transport`/`resolver`/`sleep` are test hooks."""
    kw: dict[str, Any] = {"resolver": resolver}
    if sleep is not None:
        kw["sleep"] = sleep
    return EgressClient(settings, {GEMINI_HOST}, transport, **kw)


def _tokens(data: object) -> tuple[int, int, int]:
    """(input, output incl. thinking, thinking) from `usageMetadata`."""
    meta = data.get("usageMetadata") if isinstance(data, dict) and isinstance(data.get("usageMetadata"), dict) else {}
    inp = nonneg_int(meta.get("promptTokenCount")) + nonneg_int(meta.get("toolUsePromptTokenCount"))
    thoughts = nonneg_int(meta.get("thoughtsTokenCount"))
    return inp, nonneg_int(meta.get("candidatesTokenCount")) + thoughts, thoughts


def _output_text(data: object) -> str:
    """Concatenated non-thought text of the first candidate ("" when absent)."""
    candidates = data.get("candidates") if isinstance(data, dict) and isinstance(data.get("candidates"), list) else []
    candidate = candidates[0] if candidates else None
    if not isinstance(candidate, dict) or not isinstance(candidate.get("content"), dict):
        return ""
    parts = candidate["content"].get("parts")
    if not isinstance(parts, list):
        return ""
    return "".join(p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)
                   and p.get("thought") is not True)


def usage_recorder(model: str) -> Callable[[HttpResult | None, AttemptOutcome], ProviderUsageRecord]:
    """`usage=` callback for EgressClient. Never raises.

    - never sent, HTTP 4xx, or a 5xx other than 500/502/503/504 -> 0 (``settles_at_zero``; 1xx/2xx/3xx -> reserved);
    - HTTP 500/502/503/504 -> the RESERVED estimate (F-032: may have failed after generating);
    - complete 200 with usage metadata -> real tokens (thinking billed at the output rate) and cost; but a
      non-empty output with zero reported output tokens settles at the reservation (F-031);
    - anything else (timeout after sending, broken/oversized/unreadable body, 200 without usage) -> the
      RESERVED estimate (pessimistic: the model may have generated tokens).
    """

    def _usage(result: HttpResult | None, outcome: AttemptOutcome) -> ProviderUsageRecord:
        reserved = float(outcome.reserved_cost_usd)
        data: object = None
        if outcome.kind == OUTCOME_OK and result is not None and result.body:
            try:
                data = json.loads(result.body)
            except (ValueError, UnicodeDecodeError):
                data = None
        inp, out, thoughts = _tokens(data)
        if inp == 0 and out == 0:
            cost = 0.0 if settles_at_zero(outcome) else reserved
            return ProviderUsageRecord(capability=CAPABILITY, provider=PROVIDER, model=model,
                                       units={"failed_requests": 1.0}, estimated_cost_usd=cost, paid=True)
        units = {"input_tokens": float(inp), "output_tokens": float(out)}
        if thoughts:
            units["thinking_tokens"] = float(thoughts)
        cost = estimate_cost_usd(model, inp, out)
        if out == 0 and _output_text(data):  # F-031: output was produced but its token count is missing
            cost = max(cost, reserved)
        return ProviderUsageRecord(capability=CAPABILITY, provider=PROVIDER, model=model, units=units,
                                   estimated_cost_usd=cost, paid=True)

    return _usage


def _problem(data: dict[str, Any], candidate: object) -> str | None:
    feedback = data.get("promptFeedback")
    if isinstance(feedback, dict) and feedback.get("blockReason"):
        return "prompt blocked by the provider"
    if not isinstance(candidate, dict):
        return "provider returned no candidates"
    reason = candidate.get("finishReason")
    if reason == OK_FINISH:
        return None
    if reason == "MAX_TOKENS":
        return "model output was truncated"
    safe = reason if isinstance(reason, str) and reason in KNOWN_FINISH else "UNKNOWN"
    return f"generation stopped ({safe})"


def send_generate_request(*, client: EgressClient, api_key: SecretStr, model: str, body: dict[str, Any],
                          spend: SpendGuard, estimated_cost_usd: float) -> LLMResponse:
    """Exactly one HTTP attempt. Raises `LLMCallError` for provider failures and re-raises the `EngineError`
    from `spend.authorize` (e.g. `spend_limit`) when the attempt was not authorized."""
    url = generate_url(model)
    headers = {"x-goog-api-key": api_key.get_secret_value(), "content-type": "application/json"}
    try:
        data = client.request_json(
            "POST", url, headers=headers, json=body, spend=spend, capability=CAPABILITY, provider=PROVIDER,
            estimated_cost_usd=estimated_cost_usd, paid=True, usage=usage_recorder(model),
            max_bytes=MAX_RESPONSE_BYTES, max_retries=0,
        )
    except EngineError as exc:
        if exc.code in PROVIDER_ERROR_CODES:
            raise to_call_error(exc, RETRYABLE_STATUS) from None
        raise
    if not isinstance(data, dict):
        raise LLMCallError("bad_response", "provider response has unexpected shape")
    candidates = data.get("candidates") if isinstance(data.get("candidates"), list) else []
    candidate = candidates[0] if candidates else None
    text = _output_text(data)
    inp, out, _ = _tokens(data)
    reason = candidate.get("finishReason") if isinstance(candidate, dict) else None
    return LLMResponse(
        text=text,
        stop_reason=reason if isinstance(reason, str) and reason in KNOWN_FINISH else None,
        input_tokens=inp,
        output_tokens=out,
        model=data.get("modelVersion") if isinstance(data.get("modelVersion"), str) else None,
        problem=_problem(data, candidate),
    )
