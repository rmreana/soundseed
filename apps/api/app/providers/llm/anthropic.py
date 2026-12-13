"""Minimal typed adapter for the Anthropic Messages API on top of the single egress module (F-008).

`send_messages_request()` performs exactly ONE HTTP attempt through `app.providers.net.EgressClient`
(`max_retries=0`). The EgressClient is the ONLY place that calls `spend.authorize(...)` (once per HTTP
attempt, `paid=True`, cost reserved from `max_tokens`) and `spend.record(...)` (after every attempt; the
`usage=` callback below records the real token usage). Retries and backoff are done by the caller, so
authorizations == HTTP attempts.

Hard rules (enforced by EgressClient + this module): fixed host `api.anthropic.com` over HTTPS, redirects
never followed (refused on POST), environment proxies never used, explicit timeout, response size cap,
no headers / bodies / keys in exceptions or logs.
"""
from __future__ import annotations

import json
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
    to_call_error,
)
from .base import nonneg_int as _int

ANTHROPIC_HOST = "api.anthropic.com"
ANTHROPIC_MESSAGES_URL = f"https://{ANTHROPIC_HOST}/v1/messages"
ANTHROPIC_VERSION = "2026-10-21"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504, 529})
CAPABILITY = "llm"
PROVIDER = "anthropic"

# USD per million tokens (input, output) for cost estimates. Unknown models use the most expensive
# row so estimates err on the high side.
PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-fable-5-2": (8.0, 40.0),
    "claude-fable-5-1": (10.0, 50.0),
}
FALLBACK_PRICE = (10.0, 50.0)


def price_for(model: str) -> tuple[float, float]:
    return PRICES_PER_MTOK.get(model, FALLBACK_PRICE)


def estimate_cost_usd(model: str, input_tokens: float, output_tokens: float) -> float:
    pin, pout = price_for(model)
    return round((input_tokens * pin + output_tokens * pout) / 1_000_000, 6)


def build_client(settings, transport=None, *, resolver=None, sleep=None) -> EgressClient:
    """EgressClient restricted to the Anthropic host. `transport`/`resolver`/`sleep` are test hooks."""
    kw: dict[str, Any] = {"resolver": resolver}
    if sleep is not None:
        kw["sleep"] = sleep
    return EgressClient(settings, {ANTHROPIC_HOST}, transport, **kw)


def _tokens(data: object) -> tuple[int, int]:
    usage = data.get("usage") if isinstance(data, dict) and isinstance(data.get("usage"), dict) else {}
    inp = (_int(usage.get("input_tokens")) + _int(usage.get("cache_read_input_tokens"))
           + _int(usage.get("cache_creation_input_tokens")))
    return inp, _int(usage.get("output_tokens"))


def _output_text(data: object) -> str:
    content = data.get("content") if isinstance(data, dict) and isinstance(data.get("content"), list) else []
    return "".join(
        b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
    )


def usage_recorder(model: str) -> Callable[[HttpResult | None, AttemptOutcome], ProviderUsageRecord]:
    """`usage=` callback for EgressClient. Never raises. Same settlement rule as the Gemini adapters:

    - connection never made, an HTTP 4xx (incl. 429) or a 5xx other than 500/502/503/504 (e.g. 529) -> 0;
    - HTTP 500/502/503/504 -> the RESERVED estimate (F-032: may have failed after generating);
    - complete 200 with token usage -> real tokens and cost; a non-empty output with zero reported output
      tokens settles at the reservation (F-031);
    - anything else (timeout after sending, broken/oversized/unreadable body, 200 without usage) -> the
      RESERVED estimate: the model may have generated and billed the tokens (pessimistic settlement).
    """

    def _usage(result: HttpResult | None, outcome: AttemptOutcome) -> ProviderUsageRecord:
        reserved = float(outcome.reserved_cost_usd)
        data: object = None
        if outcome.kind == OUTCOME_OK and result is not None and result.body:
            try:
                data = json.loads(result.body)
            except (ValueError, UnicodeDecodeError):
                data = None
        inp, out = _tokens(data)
        if inp == 0 and out == 0:
            cost = 0.0 if settles_at_zero(outcome) else reserved
            return ProviderUsageRecord(capability=CAPABILITY, provider=PROVIDER, model=model,
                                       units={"failed_requests": 1.0}, estimated_cost_usd=cost, paid=True)
        cost = estimate_cost_usd(model, inp, out)
        if out == 0 and _output_text(data):
            cost = max(cost, reserved)
        return ProviderUsageRecord(capability=CAPABILITY, provider=PROVIDER, model=model,
                                   units={"input_tokens": float(inp), "output_tokens": float(out)},
                                   estimated_cost_usd=cost, paid=True)

    return _usage


def _to_call_error(exc: EngineError) -> LLMCallError:
    return to_call_error(exc, RETRYABLE_STATUS)


def send_messages_request(*, client: EgressClient, api_key: SecretStr, body: dict[str, Any], model: str,
                          spend: SpendGuard, estimated_cost_usd: float) -> LLMResponse:
    """Exactly one HTTP attempt. Raises `LLMCallError` for provider failures and re-raises the
    `EngineError` from `spend.authorize` (e.g. `spend_limit`) when the attempt was not authorized."""
    headers = {
        "x-api-key": api_key.get_secret_value(),
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }
    try:
        data = client.request_json(
            "POST", ANTHROPIC_MESSAGES_URL, headers=headers, json=body, spend=spend, capability=CAPABILITY,
            provider=PROVIDER, estimated_cost_usd=estimated_cost_usd, paid=True, usage=usage_recorder(model),
            max_bytes=MAX_RESPONSE_BYTES, max_retries=0,
        )
    except EngineError as exc:
        if exc.code in PROVIDER_ERROR_CODES:
            raise _to_call_error(exc) from None
        raise
    if not isinstance(data, dict):
        raise LLMCallError("bad_response", "provider response has unexpected shape")
    text = _output_text(data)
    inp, out = _tokens(data)
    stop = data.get("stop_reason") if isinstance(data.get("stop_reason"), str) else None
    problem = {"refusal": "model declined the request", "max_tokens": "model output was truncated"}.get(stop or "")
    return LLMResponse(
        text=text,
        stop_reason=stop,
        input_tokens=inp,
        output_tokens=out,
        model=data.get("model") if isinstance(data.get("model"), str) else None,
        problem=problem,
    )
