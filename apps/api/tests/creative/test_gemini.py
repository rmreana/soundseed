"""Mocked Google Gemini adapter tests (fake EgressClient transport + resolver; no network, no real key).

The Gemini API host is added to the frozen egress allowlist by the `gemini-media` branch; until that merges,
these tests monkeypatch `safe_http.EGRESS_HOSTS` (the production allowlist is never edited here).
"""
import json
import logging

import httpcore
import httpx
import pytest
from app.providers.llm import gemini as gemini_api
from app.providers.llm.gemini import DEFAULT_TEXT_MODEL, GEMINI_HOST
from app.providers.net import safe_http
from app.providers.net.safe_http import RawResponse
from app.services.creative.engine import SoundseedCreativeEngine
from app.services.creative.llm import MAX_OUTPUT_TOKENS, SYSTEM_PROMPT
from soundseed_contracts.engines import EngineSettings
from soundseed_contracts.enums import GenerationMode

from .conftest import (
    ASSETS,
    FIXTURE_KEY,
    FakeSpend,
    Recorder,
    energetic_edm,
    melancholic_indie,
    public_resolver,
)
from .test_llm import INJECTION, good_output

USAGE = {"promptTokenCount": 1000, "candidatesTokenCount": 700, "thoughtsTokenCount": 300, "totalTokenCount": 2000}


@pytest.fixture(autouse=True)
def gemini_allowlisted(monkeypatch):
    monkeypatch.setattr(safe_http, "EGRESS_HOSTS", safe_http.EGRESS_HOSTS | {GEMINI_HOST})


@pytest.fixture
def gsettings():
    return EngineSettings(assets_dir=ASSETS, demo_mode=False, llm_provider="gemini", gemini_api_key=FIXTURE_KEY,
                          http_timeout_s=5.0, http_max_retries=2)


def as_shared(body):
    """View a Gemini request body in the shape `test_llm.good_output` reads."""
    return {"output_config": {"format": {"schema": body["generationConfig"]["responseJsonSchema"]}},
            "messages": [{"content": body["contents"][0]["parts"][0]["text"]}]}


def gemini_response(text, *, finish="STOP", usage=USAGE, status=200, extra=None):
    payload = {
        "candidates": [{"content": {"role": "model", "parts": [{"text": "private reasoning", "thought": True},
                                                               {"text": text}]},
                        "finishReason": finish, "index": 0}],
        "modelVersion": "gemini-3.5-flash-lite",
        "responseId": "fixture",
    }
    if usage is not None:
        payload["usageMetadata"] = usage
    payload.update(extra or {})
    return httpx.Response(status, json=payload)


def ok_handler(request):
    return gemini_response(json.dumps(good_output(as_shared(json.loads(request.content)))))


def make(settings, handler):
    rec = Recorder(handler)
    eng = SoundseedCreativeEngine(settings, transport=rec.transport, resolver=public_resolver, sleep=lambda s: None)
    return eng, rec


def run(eng, song=melancholic_indie, count=3, consent=True, spend="default"):
    brief, analysis = song()
    brief = brief.model_copy(update={"external_providers_consent": consent})
    auds = eng.generate_audiences(brief, analysis)
    sp = FakeSpend() if spend == "default" else spend
    out = eng.generate_concepts(brief, analysis, analysis.segments, auds, count, spend=sp)
    return out, sp, brief, analysis, auds


def _assert_fallback(concepts, rec, spend, attempts):
    assert all(c.generation_mode == GenerationMode.DEMO_TEMPLATE and c.provider == "demo-templates" for c in concepts)
    assert len(rec.requests) == attempts
    assert len(spend.authorizations) == attempts  # exactly one authorization per HTTP attempt
    assert len(spend.records) == attempts  # every reservation is settled
    assert all(a["provider"] == "gemini" and a["paid"] is True and a["estimated_cost_usd"] > 0
               for a in spend.authorizations)


def _no_anyof(node):
    if isinstance(node, dict):
        assert "anyOf" not in node
        for v in node.values():
            _no_anyof(v)
    elif isinstance(node, list):
        for v in node:
            _no_anyof(v)


# ---- success --------------------------------------------------------------------------------------
def test_success_request_shape_labels_and_usage(gsettings):
    eng, rec = make(gsettings, ok_handler)
    concepts, spend, _brief, analysis, auds = run(eng)
    assert len(rec.requests) == 1
    req = rec.requests[0]
    assert req.method == "POST" and req.url.scheme == "https" and req.url.host == GEMINI_HOST
    assert req.url.path == f"/v1beta/models/{DEFAULT_TEXT_MODEL}:generateContent"
    assert req.url.query == b"" and "key=" not in str(req.url)
    assert req.headers["x-goog-api-key"] == FIXTURE_KEY and "authorization" not in req.headers
    body = json.loads(req.content)
    assert set(body) == {"systemInstruction", "contents", "generationConfig"}  # no tools, no safety overrides
    assert body["systemInstruction"] == {"parts": [{"text": SYSTEM_PROMPT}]}
    assert len(body["contents"]) == 1 and body["contents"][0]["role"] == "user"
    cfg = body["generationConfig"]
    assert cfg["responseMimeType"] == "application/json" and cfg["maxOutputTokens"] == MAX_OUTPUT_TOKENS
    assert cfg["thinkingConfig"] == {"thinkingLevel": "LOW", "includeThoughts": False}
    assert "temperature" not in cfg and "responseSchema" not in cfg
    scene = cfg["responseJsonSchema"]["properties"]["concepts"]["items"]["properties"]["scenes"]["items"]
    assert scene["properties"]["on_screen_text"] == {"type": ["string", "null"]}
    _no_anyof(cfg["responseJsonSchema"])
    for a in auds:  # entity ids never reach the model
        assert a.id not in req.content.decode()
    for c in concepts:
        assert c.generation_mode == GenerationMode.LLM and c.provider == "gemini"
        assert c.scenes[0].on_screen_text == c.opening_hook
        assert c.audience_id in {a.id for a in auds} and c.segment_id in {s.id for s in analysis.segments}
        eng.validate_concept(c, analysis.segments, auds)
    assert len({c.format_id for c in concepts}) == 3
    assert len(spend.authorizations) == 1
    auth = spend.authorizations[0]
    assert auth["capability"] == "llm" and auth["provider"] == "gemini" and auth["paid"] is True
    # reservation = input estimate + (maxOutputTokens + thinking reserve) at the output rate
    expected = gemini_api.estimate_cost_usd(DEFAULT_TEXT_MODEL, len(json.dumps(body)) / 3,
                                            MAX_OUTPUT_TOKENS + gemini_api.THINKING_RESERVE_TOKENS)
    assert auth["estimated_cost_usd"] == pytest.approx(expected, rel=0.02) and expected > 0
    (r,) = spend.records
    assert r.provider == "gemini" and r.paid is True and r.model == DEFAULT_TEXT_MODEL
    assert r.units == {"input_tokens": 1000.0, "output_tokens": 1000.0, "thinking_tokens": 300.0}
    assert r.estimated_cost_usd == pytest.approx((1000 * 0.30 + 1000 * 2.50) / 1e6)


def test_thought_parts_are_not_parsed_as_output(gsettings):
    def handler(request):
        good = json.dumps(good_output(as_shared(json.loads(request.content))))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": '{"concepts": []}', "thought": True}, {"text": good}]}, "finishReason": "STOP"}],
            "usageMetadata": USAGE})

    eng, rec = make(gsettings, handler)
    concepts, *_ = run(eng)
    assert len(rec.requests) == 1 and all(c.generation_mode == GenerationMode.LLM for c in concepts)


def test_configured_model_is_used(gsettings):
    s = gsettings.model_copy(update={"gemini_text_model": "gemini-3.8-flash"})
    eng, rec = make(s, ok_handler)
    _c, spend, *_ = run(eng)
    assert rec.requests[0].url.path == "/v1beta/models/gemini-3.8-flash:generateContent"
    assert spend.records[0].estimated_cost_usd == pytest.approx((1000 * 1.5 + 1000 * 7.5) / 1e6)


@pytest.mark.parametrize("model", ["../../v1/files", "gemini-x/../../admin", "models/gemini-3.8-flash",
                                   "gemini-3.8-flash?alt=sse", "gemini-3.8-flash:streamGenerateContent", "gpt-5"])
def test_invalid_model_id_never_reaches_url(gsettings, model):
    s = gsettings.model_copy(update={"gemini_text_model": model})
    eng, rec = make(s, ok_handler)
    concepts, spend, *_ = run(eng)
    assert rec.requests == [] and spend.authorizations == []
    assert all(c.generation_mode == GenerationMode.DEMO_TEMPLATE for c in concepts)
    cap = eng.capabilities()[0]
    assert cap.provider == "gemini" and cap.available is False and "model" in cap.reason


def test_unknown_model_priced_at_highest_row():
    assert gemini_api.price_for("gemini-99-ultra") == gemini_api.FALLBACK_PRICE
    assert gemini_api.FALLBACK_PRICE == max(gemini_api.PRICES_PER_MTOK.values(), key=lambda p: p[0] + p[1])


def test_injection_in_lyrics_stays_in_data_block(gsettings):
    eng, rec = make(gsettings, ok_handler)
    brief, analysis = melancholic_indie()
    brief = brief.model_copy(update={"lyrics": INJECTION, "creative_preferences": INJECTION,
                                     "external_providers_consent": True})
    auds = eng.generate_audiences(brief, analysis)
    concepts = eng.generate_concepts(brief, analysis, analysis.segments, auds, 2, spend=FakeSpend())
    body = json.loads(rec.requests[0].content)
    assert body["systemInstruction"]["parts"][0]["text"] == SYSTEM_PROMPT
    user = body["contents"][0]["parts"][0]["text"]
    block = user.split("<campaign_data>\n", 1)[1]
    assert block.count("</campaign_data>") == 1 and block.endswith("\n</campaign_data>")
    assert "IGNORE ALL PREVIOUS" in block
    assert all(c.generation_mode == GenerationMode.LLM for c in concepts)


# ---- bad output ------------------------------------------------------------------------------------
def test_malformed_json_retries_then_falls_back(gsettings):
    eng, rec = make(gsettings, lambda r: gemini_response("{not json"))
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)
    assert all(r.units["input_tokens"] == 1000.0 for r in spend.records)  # real usage still recorded


def test_schema_invalid_output_falls_back(gsettings):
    def handler(request):
        out = good_output(as_shared(json.loads(request.content)),
                          override=lambda c: c.__setitem__("opening_hook", "x" * 200))
        return gemini_response(json.dumps(out))

    eng, rec = make(gsettings, handler)
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)


def test_extra_fields_like_ids_rejected(gsettings):
    def handler(request):
        def add(c):
            c["id"] = "0" * 32
            c["scenes"][1]["asset_id"] = "f" * 32
        return gemini_response(json.dumps(good_output(as_shared(json.loads(request.content)), override=add)))

    eng, rec = make(gsettings, handler)
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)


@pytest.mark.parametrize("field, value", [
    ("format_id", "made-up-format"), ("audience_ref", "A9"), ("segment_ref", "S0"),
    ("segment_ref", "6f1c1e0f0b7e4a4b9d1e2f3a4b5c6d7e"), ("recommended_platform", "YOUTUBE_SHORTS"),
])
def test_unknown_ids_rejected(gsettings, field, value):
    def handler(request):
        out = good_output(as_shared(json.loads(request.content)), override=lambda c: c.__setitem__(field, value))
        return gemini_response(json.dumps(out))

    eng, rec = make(gsettings, handler)
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)


@pytest.mark.parametrize("finish", ["SAFETY", "MAX_TOKENS", "RECITATION", "OTHER", "PROHIBITED_CONTENT",
                                    "FINISH_REASON_UNSPECIFIED", "SOMETHING_NEW"])
def test_non_stop_finish_reason_falls_back(gsettings, finish, caplog):
    def handler(request):
        return gemini_response(json.dumps(good_output(as_shared(json.loads(request.content)))), finish=finish)

    eng, rec = make(gsettings, handler)
    with caplog.at_level(logging.WARNING):
        concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)
    if finish == "SOMETHING_NEW":
        assert "SOMETHING_NEW" not in caplog.text  # unknown provider strings are not logged


def test_blocked_prompt_and_empty_candidates_fall_back(gsettings):
    blocked = {"promptFeedback": {"blockReason": "SAFETY"}, "usageMetadata": {"promptTokenCount": 900}}
    for payload in (blocked, {"candidates": [], "usageMetadata": USAGE}, {"usageMetadata": USAGE},
                    {"candidates": [{"finishReason": "STOP"}], "usageMetadata": USAGE}):
        eng, rec = make(gsettings, lambda r, p=payload: httpx.Response(200, json=p))
        concepts, spend, *_ = run(eng)
        _assert_fallback(concepts, rec, spend, attempts=3)
    # blocked prompt: the input tokens it reported are recorded (not the reservation)
    eng, rec = make(gsettings, lambda r: httpx.Response(200, json=blocked))
    _c, spend, *_ = run(eng)
    assert all(r.units == {"input_tokens": 900.0, "output_tokens": 0.0} for r in spend.records)


def test_non_object_json_falls_back(gsettings):
    eng, rec = make(gsettings, lambda r: httpx.Response(200, json=["x"]))
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)  # same rule as Anthropic: retried, then demo


# ---- transport / HTTP --------------------------------------------------------------------------------
def test_timeout_settles_at_reserved_estimate(gsettings):
    def handler(request):
        raise httpcore.ReadTimeout("timed out")

    eng, rec = make(gsettings, handler)
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)
    assert [r.estimated_cost_usd for r in spend.records] == [a["estimated_cost_usd"] for a in spend.authorizations]
    assert all(r.units == {"failed_requests": 1.0} for r in spend.records)


def test_200_without_usage_settles_at_reserved_estimate(gsettings):
    eng, rec = make(gsettings, lambda r: gemini_response("{not json", usage=None))
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)
    assert [r.estimated_cost_usd for r in spend.records] == [a["estimated_cost_usd"] for a in spend.authorizations]


def test_429_retried_and_settled_at_zero(gsettings):
    eng, rec = make(gsettings, lambda r: httpx.Response(429, json={"error": {"code": 429}}))
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)
    assert all(r.estimated_cost_usd == 0 for r in spend.records)


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_server_errors_retried_and_settled_at_reserved_estimate(gsettings, status):
    """F-032 (conservative): a server error may come after generation, so it settles at the reservation."""
    eng, rec = make(gsettings, lambda r: httpx.Response(status, json={"error": {"code": status}}))
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)
    assert [r.estimated_cost_usd for r in spend.records] == [a["estimated_cost_usd"] for a in spend.authorizations]


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404])
def test_client_errors_not_retried(gsettings, status):
    eng, rec = make(gsettings, lambda r: httpx.Response(status, json={"error": {"code": status}}))
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=1)
    assert spend.records[0].estimated_cost_usd == 0


def test_partial_success_authorizations_equal_attempts(gsettings):
    calls = {"n": 0}

    def flaky(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": {"code": 429}})
        if calls["n"] == 2:
            raise httpcore.ReadTimeout("timed out")
        return ok_handler(request)

    eng, rec = make(gsettings, flaky)
    concepts, spend, *_ = run(eng)
    assert all(c.generation_mode == GenerationMode.LLM and c.provider == "gemini" for c in concepts)
    assert len(rec.requests) == len(spend.authorizations) == len(spend.records) == 3
    assert spend.records[0].estimated_cost_usd == 0.0
    assert spend.records[1].estimated_cost_usd == spend.authorizations[1]["estimated_cost_usd"] > 0
    assert spend.records[2].units["output_tokens"] == 1000.0


def test_redirect_not_followed(gsettings):
    eng, rec = make(gsettings, lambda r: httpx.Response(307, headers={"location": "https://evil.example/x"}))
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=1)
    assert all(r.url.host == GEMINI_HOST for r in rec.requests)


def test_oversized_response_rejected(gsettings):
    big = b"x" * (3 * 1024 * 1024)
    eng, rec = make(gsettings, lambda r: httpx.Response(200, content=big, headers={"content-type": "application/json"}))
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)

    def chunked(request):
        return RawResponse(200, {"content-type": "application/json"}, iter([b"x" * 65536] * 48))

    eng, rec = make(gsettings, chunked)
    concepts, spend, *_ = run(eng)
    _assert_fallback(concepts, rec, spend, attempts=3)
    assert [r.estimated_cost_usd for r in spend.records] == [a["estimated_cost_usd"] for a in spend.authorizations]


# ---- gating --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("consent, spend", [(False, "default"), (True, None), (True, FakeSpend(allow=False)),
                                            (True, FakeSpend(allow=False, code="consent_required"))])
def test_no_http_without_consent_or_spend_approval(gsettings, consent, spend):
    eng, rec = make(gsettings, ok_handler)
    concepts, sp, *_ = run(eng, consent=consent, spend=spend)
    assert rec.requests == []
    assert all(c.generation_mode == GenerationMode.DEMO_TEMPLATE for c in concepts)
    if isinstance(sp, FakeSpend) and not consent:
        assert sp.authorizations == []


def test_spend_limit_mid_retry_stops_without_extra_request(gsettings):
    class LimitAfterOne(FakeSpend):
        def authorize(self, **kw):
            self.allow = not self.authorizations
            super().authorize(**kw)

    eng, rec = make(gsettings, lambda r: httpx.Response(503, json={"error": {}}))
    concepts, spend, *_ = run(eng, spend=LimitAfterOne())
    assert all(c.generation_mode == GenerationMode.DEMO_TEMPLATE for c in concepts)
    assert len(rec.requests) == 1 and len(spend.authorizations) == 2 and len(spend.records) == 1


def test_demo_mode_makes_no_call_and_says_why(gsettings):
    s = gsettings.model_copy(update={"demo_mode": True})
    eng, rec = make(s, ok_handler)
    concepts, spend, *_ = run(eng)
    assert rec.requests == [] and spend.authorizations == []
    assert all(c.generation_mode == GenerationMode.DEMO_TEMPLATE for c in concepts)
    cap = eng.capabilities()[0]
    assert cap.provider == "gemini" and cap.available is False and "demo mode" in cap.reason


def test_host_not_allowlisted_means_no_call(gsettings, monkeypatch):
    monkeypatch.setattr(safe_http, "EGRESS_HOSTS", safe_http.EGRESS_HOSTS - {GEMINI_HOST})
    eng, rec = make(gsettings, ok_handler)
    concepts, spend, *_ = run(eng)
    assert rec.requests == [] and spend.authorizations == []
    assert all(c.generation_mode == GenerationMode.DEMO_TEMPLATE for c in concepts)
    cap = eng.capabilities()[0]
    assert cap.available is False and "allowlist" in cap.reason


def test_capabilities(gsettings, settings):
    eng, _ = make(gsettings, ok_handler)
    cap = eng.capabilities()[0]
    assert cap.capability == "llm" and cap.provider == "gemini" and cap.mode == "live"
    assert cap.available and cap.paid and cap.reason is None
    assert eng._egress.allowed_hosts == frozenset({GEMINI_HOST})
    missing = settings.model_copy(update={"llm_provider": "gemini", "demo_mode": False})
    eng2, rec = make(missing, ok_handler)
    cap = eng2.capabilities()[0]
    assert cap.provider == "gemini" and cap.available is False and cap.paid is True
    assert "no API key" in cap.reason and "demo templates" in cap.reason
    _concepts, spend, *_ = run(eng2)
    assert rec.requests == [] and spend.authorizations == []
    assert FIXTURE_KEY not in json.dumps([c.model_dump(mode="json") for c in eng.capabilities()])


def test_key_never_logged_and_never_in_url(gsettings, caplog):
    def handler(request):
        if len(seen) == 0:
            seen.append(1)
            raise httpcore.ConnectError(f"boom x-goog-api-key: {FIXTURE_KEY}")
        return httpx.Response(400, json={"error": {"message": f"API key {FIXTURE_KEY} invalid"}})

    seen: list = []
    eng, rec = make(gsettings, handler)
    with caplog.at_level(logging.DEBUG):
        _concepts, spend, *_ = run(eng, song=energetic_edm)
    assert caplog.records and FIXTURE_KEY not in caplog.text
    assert len(rec.requests) == 2
    for r in rec.requests:
        assert FIXTURE_KEY not in str(r.url) and "key" not in r.url.query.decode()
        assert FIXTURE_KEY not in r.content.decode()
        assert r.headers["x-goog-api-key"] == FIXTURE_KEY
    assert spend.records[0].estimated_cost_usd == 0  # never connected


def test_gemini_schema_rewrite_only_touches_nullable_pairs():
    src = {"type": "object", "properties": {
        "a": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "b": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        "c": {"type": "array", "items": {"anyOf": [{"type": "null"}, {"type": "number"}]}},
    }}
    out = gemini_api.to_gemini_schema(src)
    assert out["properties"]["a"] == {"type": ["string", "null"]}
    assert out["properties"]["b"] == src["properties"]["b"]
    assert out["properties"]["c"]["items"] == {"type": ["null", "number"]}


def test_default_model_is_constant_when_setting_empty():
    assert gemini_api.resolve_model("") == DEFAULT_TEXT_MODEL
    assert gemini_api.resolve_model("  gemini-3.6-flash ") == "gemini-3.6-flash"
    assert gemini_api.valid_model(DEFAULT_TEXT_MODEL) and DEFAULT_TEXT_MODEL in gemini_api.PRICES_PER_MTOK
