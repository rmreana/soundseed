"""Round 4, F-031/F-032: LLM settlement (Gemini and Anthropic share one rule)."""
from __future__ import annotations

import json

import pytest
from app.providers.llm import anthropic, gemini
from app.providers.net import (
    PESSIMISTIC_ERROR_STATUSES,
    AttemptOutcome,
    HttpResult,
    settles_at_zero,
)
from app.providers.net.safe_http import (
    OUTCOME_HTTP_STATUS,
    OUTCOME_INCOMPLETE,
    OUTCOME_NOT_SENT,
    OUTCOME_OK,
)

RESERVED = 0.06
G_MODEL = "gemini-3.5-flash-lite"
A_MODEL = "claude-sonnet-5-5"
TEXT = '{"concepts": []}' * 50


def _ok(body: dict) -> tuple[HttpResult, AttemptOutcome]:
    return (HttpResult(200, "u", "application/json", {}, body=json.dumps(body).encode()),
            AttemptOutcome(OUTCOME_OK, RESERVED, 200))


def _gemini(usage: dict, text: str = TEXT) -> dict:
    parts = [{"text": text}] if text else []
    return {"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}], "usageMetadata": usage}


def _anthropic(usage: dict, text: str = TEXT) -> dict:
    return {"content": [{"type": "text", "text": text}] if text else [], "stop_reason": "end_turn", "usage": usage}


@pytest.mark.parametrize("usage", [{"promptTokenCount": 3000}, {"promptTokenCount": 3000, "candidatesTokenCount": 0}])
def test_gemini_output_without_output_tokens_settles_at_reservation(usage):
    rec = gemini.usage_recorder(G_MODEL)(*_ok(_gemini(usage)))
    assert rec.estimated_cost_usd == RESERVED


def test_gemini_thought_only_text_does_not_count_as_output():
    body = _gemini({"promptTokenCount": 3000}, text="")
    body["candidates"][0]["content"]["parts"] = [{"text": "thinking", "thought": True}]
    rec = gemini.usage_recorder(G_MODEL)(*_ok(body))
    assert rec.estimated_cost_usd == gemini.estimate_cost_usd(G_MODEL, 3000, 0) < RESERVED


def test_gemini_full_usage_settles_at_token_cost():
    rec = gemini.usage_recorder(G_MODEL)(*_ok(_gemini({"promptTokenCount": 3000, "candidatesTokenCount": 800})))
    assert rec.estimated_cost_usd == gemini.estimate_cost_usd(G_MODEL, 3000, 800)


def test_anthropic_output_without_output_tokens_settles_at_reservation():
    rec = anthropic.usage_recorder(A_MODEL)(*_ok(_anthropic({"input_tokens": 3000, "output_tokens": 0})))
    assert rec.estimated_cost_usd == RESERVED


def test_anthropic_full_usage_settles_at_token_cost():
    rec = anthropic.usage_recorder(A_MODEL)(*_ok(_anthropic({"input_tokens": 3000, "output_tokens": 800})))
    assert rec.estimated_cost_usd == anthropic.estimate_cost_usd(A_MODEL, 3000, 800)


@pytest.mark.parametrize("recorder", [gemini.usage_recorder(G_MODEL), anthropic.usage_recorder(A_MODEL)])
@pytest.mark.parametrize(("status", "expected"), [(400, 0.0), (401, 0.0), (408, 0.0), (429, 0.0), (529, 0.0),
                                                  (500, RESERVED), (502, RESERVED), (503, RESERVED),
                                                  (504, RESERVED)])
def test_http_status_rule_is_shared(recorder, status, expected):
    error = HttpResult(status, "u", "application/json", {}, body=b'{"error": {}}')
    for result in (None, error):
        rec = recorder(result, AttemptOutcome(OUTCOME_HTTP_STATUS, RESERVED, status))
        assert rec.estimated_cost_usd == expected and rec.units == {"failed_requests": 1.0}


@pytest.mark.parametrize("recorder", [gemini.usage_recorder(G_MODEL), anthropic.usage_recorder(A_MODEL)])
def test_not_sent_zero_incomplete_reserved(recorder):
    assert recorder(None, AttemptOutcome(OUTCOME_NOT_SENT, RESERVED)).estimated_cost_usd == 0.0
    assert recorder(None, AttemptOutcome(OUTCOME_INCOMPLETE, RESERVED, 200)).estimated_cost_usd == RESERVED


def test_settles_at_zero_table():
    assert PESSIMISTIC_ERROR_STATUSES == {500, 502, 503, 504}
    assert settles_at_zero(AttemptOutcome(OUTCOME_NOT_SENT, 1.0))
    assert settles_at_zero(AttemptOutcome(OUTCOME_HTTP_STATUS, 1.0, 429))
    assert not settles_at_zero(AttemptOutcome(OUTCOME_HTTP_STATUS, 1.0, 503))
    assert not settles_at_zero(AttemptOutcome(OUTCOME_OK, 1.0, 200))
    assert not settles_at_zero(AttemptOutcome(OUTCOME_INCOMPLETE, 1.0))
