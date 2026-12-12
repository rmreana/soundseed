"""Round 4, F-031/F-032: Gemini image settlement never goes below what a returned image costs."""
from __future__ import annotations

import base64
import json

import pytest
from app.providers.image import gemini
from app.providers.net import AttemptOutcome, HttpResult
from app.providers.net.safe_http import (
    OUTCOME_HTTP_STATUS,
    OUTCOME_NOT_SENT,
    OUTCOME_OK,
)
from test_video_gemini import FakeSpend, image_client, png_bytes

MODEL = gemini.DEFAULT_IMAGE_MODEL
PER_IMAGE = gemini.price_for(MODEL)[3]
RESERVED = gemini.estimate_cost_usd(MODEL, "p")


def _body(usage: dict | None, with_image: bool = True) -> bytes:
    parts = ([{"inlineData": {"mimeType": "image/png", "data": base64.b64encode(png_bytes(64, 64, (1, 2, 3))).decode()}}]
             if with_image else [{"text": "no image today"}])
    data: dict = {"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}]}
    if usage is not None:
        data["usageMetadata"] = usage
    return json.dumps(data).encode()


def _settle(body: bytes) -> float:
    rec = gemini.usage_recorder(MODEL)(HttpResult(200, "u", "application/json", {}, body=body),
                                       AttemptOutcome(OUTCOME_OK, RESERVED, 200))
    return rec.estimated_cost_usd


@pytest.mark.parametrize("usage", [{}, {"promptTokenCount": 200}, {"totalTokenCount": 1300},
                                   {"promptTokenCount": 200, "candidatesTokenCount": 0}])
def test_image_without_output_token_info_settles_at_reservation(usage):
    assert RESERVED >= PER_IMAGE
    assert _settle(_body(usage)) == RESERVED


def test_image_with_low_reported_tokens_is_floored_at_per_image_price():
    usage = {"promptTokenCount": 10, "candidatesTokenCount": 5,
             "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 5}]}
    assert gemini.usage_cost(MODEL, gemini._usage_tokens({"usageMetadata": usage})) < PER_IMAGE
    assert _settle(_body(usage)) == PER_IMAGE


def test_image_with_full_usage_settles_at_token_cost_when_higher():
    usage = {"promptTokenCount": 300, "candidatesTokenCount": 1120, "thoughtsTokenCount": 400,
             "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 1120}]}
    expected = gemini.usage_cost(MODEL, gemini._usage_tokens({"usageMetadata": usage}))
    assert expected > PER_IMAGE
    assert _settle(_body(usage)) == expected


def test_no_image_returned_keeps_token_cost():
    usage = {"promptTokenCount": 200, "candidatesTokenCount": 3}
    assert _settle(_body(usage, with_image=False)) < PER_IMAGE


@pytest.mark.parametrize(("status", "expected"), [(400, 0.0), (408, 0.0), (429, 0.0), (500, RESERVED),
                                                  (502, RESERVED), (503, RESERVED), (504, RESERVED)])
def test_http_status_settlement_rule(status, expected):
    rec = gemini.usage_recorder(MODEL)(None, AttemptOutcome(OUTCOME_HTTP_STATUS, RESERVED, status))
    assert rec.estimated_cost_usd == expected and rec.units == {"failed_requests": 1.0}


def test_not_sent_settles_at_zero():
    assert gemini.usage_recorder(MODEL)(None, AttemptOutcome(OUTCOME_NOT_SENT, RESERVED)).estimated_cost_usd == 0.0


def test_end_to_end_image_with_empty_usage_is_settled_at_reservation():
    spend = FakeSpend()
    body = _body({})
    c, _t = image_client(lambda req, n: (200, {"Content-Type": "application/json"}, body), spend)
    c.generate("p")
    assert spend.recorded[0].estimated_cost_usd == spend.authorized[0]["cost"] >= PER_IMAGE
