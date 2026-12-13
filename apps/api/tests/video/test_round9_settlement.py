"""Round 9 / F-039: a paid attempt settles at $0 ONLY when it was never sent or was refused (4xx, or a 5xx
outside {500, 502, 503, 504} such as Anthropic 529, kept by the F-032 manager decision). An unexpected
1xx/2xx/3xx answer may mean the provider accepted (and bills) the job -> the reservation.

Mocked transport/DNS only: no network, synthetic keys only."""
from __future__ import annotations

import httpcore
import pytest
from app.providers.image import gemini as gemini_image
from app.providers.llm import anthropic as anthropic_llm
from app.providers.llm import gemini as gemini_llm
from app.providers.net import (
    OUTCOME_HTTP_STATUS,
    OUTCOME_INCOMPLETE,
    OUTCOME_NOT_SENT,
    OUTCOME_OK,
    AttemptOutcome,
    EgressClient,
    settles_at_zero,
)
from app.providers.video import gemini_omni as omni
from soundseed_contracts.engines import EngineError
from test_video_gemini import (
    FakeSpend,
    FakeTransport,
    engine_settings,
    image_client,
    resolver,
)

RESERVED = 0.25
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/x:generateContent"
JSON = {"Content-Type": "application/json"}

# status -> settles at the reservation?
STATUS_TABLE = [(101, True), (201, True), (202, True), (204, True), (302, True), (400, False), (429, False),
                (500, True), (529, False)]

RECORDERS = {
    "gemini_llm": lambda: gemini_llm.usage_recorder("gemini-x"),
    "anthropic": lambda: anthropic_llm.usage_recorder("claude-sonnet-5-5"),
    "gemini_image": lambda: gemini_image.usage_recorder(gemini_image.DEFAULT_IMAGE_MODEL),
    "gemini_omni": lambda: omni.usage_recorder(omni.DEFAULT_VIDEO_MODEL, 8),
}


@pytest.mark.parametrize(("status", "reserved"), STATUS_TABLE)
def test_settles_at_zero_rule(status, reserved):
    assert settles_at_zero(AttemptOutcome(OUTCOME_HTTP_STATUS, RESERVED, status)) is (not reserved)


def test_settles_at_zero_other_outcomes():
    assert settles_at_zero(AttemptOutcome(OUTCOME_NOT_SENT, RESERVED)) is True
    assert settles_at_zero(AttemptOutcome(OUTCOME_HTTP_STATUS, RESERVED, None)) is False  # unknown -> reserve
    assert settles_at_zero(AttemptOutcome(OUTCOME_INCOMPLETE, RESERVED, 200)) is False
    assert settles_at_zero(AttemptOutcome(OUTCOME_OK, RESERVED, 200)) is False
    for status in (501, 505, 520):  # non-listed 5xx: refusal before generation (F-032 kept)
        assert settles_at_zero(AttemptOutcome(OUTCOME_HTTP_STATUS, RESERVED, status)) is True
    for status in (502, 503, 504):
        assert settles_at_zero(AttemptOutcome(OUTCOME_HTTP_STATUS, RESERVED, status)) is False
    for status in (199, 299, 399, 600, 999):
        assert settles_at_zero(AttemptOutcome(OUTCOME_HTTP_STATUS, RESERVED, status)) is False


@pytest.mark.parametrize("adapter", sorted(RECORDERS))
@pytest.mark.parametrize(("status", "reserved"), STATUS_TABLE)
def test_every_paid_recorder_settles_consistently(adapter, status, reserved):
    rec = RECORDERS[adapter]()(None, AttemptOutcome(OUTCOME_HTTP_STATUS, RESERVED, status))
    assert rec.estimated_cost_usd == (RESERVED if reserved else 0.0)
    assert rec.paid is True and rec.units == {"failed_requests": 1.0}


@pytest.mark.parametrize("adapter", sorted(RECORDERS))
def test_every_paid_recorder_not_sent_is_zero(adapter):
    rec = RECORDERS[adapter]()(None, AttemptOutcome(OUTCOME_NOT_SENT, RESERVED))
    assert rec.estimated_cost_usd == 0.0 and rec.paid is True


# ---- end to end through the egress client: a paid POST answered with each status ------------------------
def _paid_post(responder, recorder):
    spend = FakeSpend()
    t = FakeTransport(responder)
    client = EgressClient(engine_settings(http_max_retries=3), {"generativelanguage.googleapis.com"}, t,
                          resolver=resolver)
    with pytest.raises(EngineError):
        client.request_json("POST", GEMINI_URL, json={"x": 1}, spend=spend, capability="image",
                            provider="gemini", estimated_cost_usd=RESERVED, paid=True, usage=recorder)
    return spend, t


@pytest.mark.parametrize("adapter", sorted(RECORDERS))
@pytest.mark.parametrize(("status", "reserved"), STATUS_TABLE)
def test_paid_call_end_to_end(adapter, status, reserved):
    headers = {"Location": "https://generativelanguage.googleapis.com/other", **JSON} if status == 302 else JSON
    spend, t = _paid_post(lambda req, n: (status, headers, b"{}"), RECORDERS[adapter]())
    assert len(t.requests) == 1  # paid: no retry, a POST redirect is never followed
    assert len(spend.authorized) == 1 == len(spend.recorded)
    assert spend.authorized[0]["cost"] == RESERVED and spend.authorized[0]["paid"] is True
    assert spend.recorded[0].estimated_cost_usd == (RESERVED if reserved else 0.0)


@pytest.mark.parametrize("adapter", sorted(RECORDERS))
def test_paid_call_not_sent_end_to_end(adapter):
    def refuse(req, n):
        raise httpcore.ConnectError("refused")

    spend, t = _paid_post(refuse, RECORDERS[adapter]())
    assert len(t.requests) == 1 and len(spend.recorded) == 1
    assert spend.recorded[0].estimated_cost_usd == 0.0


@pytest.mark.parametrize(("status", "reserved"), STATUS_TABLE)
def test_image_adapter_generate(status, reserved):
    """The real adapter entry point (``generate``) with its own recorder and reservation."""
    spend = FakeSpend()
    c, t = image_client(lambda req, n: (status, JSON, b"{}"), spend, http_max_retries=3)
    with pytest.raises(EngineError):
        c.generate("p")
    held = spend.authorized[0]["cost"]
    assert held > 0 and len(t.requests) == 1
    assert spend.recorded[0].estimated_cost_usd == (held if reserved else 0.0)
