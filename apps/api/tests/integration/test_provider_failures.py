"""Provider-failure behaviour with mocked transports (no network, synthetic non-secret credentials).

The fake transports plug into the single egress module (`app.providers.net.EgressClient`) through the
engines' documented test hooks, so the real spend guard, usage accounting and fallbacks run unchanged.
"""
from __future__ import annotations

import json
from collections.abc import Callable

import httpcore
import pytest
from app.main import create_app
from app.models import ProviderUsage
from app.providers.net.safe_http import RawResponse
from app.services.creative.engine import SoundseedCreativeEngine
from fastapi.testclient import TestClient
from sqlalchemy import select

from .conftest import Env, make_settings, real_engines

# Synthetic value: long enough not to be treated as a placeholder, never sent anywhere (fake transport).
SYNTHETIC_KEY = "qa-synthetic-credential-not-real-000000000000"
PAID = {"allow_paid_generation": True, "max_paid_generations_per_campaign": 10, "max_campaign_cost_usd": 5.0,
        "max_total_cost_usd": 10.0}
PUBLIC_IP = "93.184.216.34"


def resolver(host: str, port: int) -> list[str]:
    return [PUBLIC_IP]


class FakeTransport:
    """Records every outbound request; `respond` builds the reply (or raises)."""

    def __init__(self, respond: Callable[[object], RawResponse]):
        self.respond = respond
        self.calls: list = []

    def __call__(self, req):
        self.calls.append(req)
        return self.respond(req)


def http(status: int, body: bytes, ctype: str = "application/json") -> Callable[[object], RawResponse]:
    return lambda req: RawResponse(status, {"content-type": ctype, "content-length": str(len(body))}, iter([body]))


def timeout(req):
    raise httpcore.ReadTimeout("simulated timeout")


SCHEMA_INVALID = json.dumps({
    "id": "msg_qa", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5", "stop_reason": "end_turn",
    "content": [{"type": "text", "text": json.dumps({"concepts": [{"title": 42, "format_id": "../../etc"}]})}],
    "usage": {"input_tokens": 1200, "output_tokens": 300},
}).encode()

LLM_CASES = {
    "http_500": http(500, b'{"type":"error","error":{"type":"api_error","message":"boom"}}'),
    "timeout": timeout,
    "malformed_json": http(200, b'{"content": [ this is not json'),
    "schema_invalid": http(200, SCHEMA_INVALID),
}


def _live_env(tmp_path, *, creative_transport=None, video_transport=None, **overrides):
    settings = make_settings(tmp_path, **overrides)
    engines = real_engines(settings)
    if creative_transport is not None:
        from app.config import build_engine_settings

        engines.creative = SoundseedCreativeEngine(build_engine_settings(settings), transport=creative_transport,
                                                 resolver=resolver, sleep=lambda s: None)
    if video_transport is not None:
        engines.video.renderer.egress_transport = video_transport
        engines.video.renderer.egress_resolver = resolver
    app = create_app(settings, engines)
    return settings, engines, app


def _usage(app, cid):
    with app.state.rt.sf() as db:
        return db.scalars(select(ProviderUsage).where(ProviderUsage.campaign_id == cid)).all()


@pytest.mark.parametrize("case", list(LLM_CASES))
def test_anthropic_failure_falls_back_to_labeled_templates(tmp_path, case):
    t = FakeTransport(LLM_CASES[case])
    settings, engines, app = _live_env(tmp_path, creative_transport=t, demo_mode=False, llm_provider="anthropic",
                                       anthropic_api_key=SYNTHETIC_KEY, **PAID)
    with TestClient(app) as client:
        env = Env(client=client, root=tmp_path, settings=settings, engines=engines, app=app)
        caps = env.get("capabilities").json()
        llm = next(p for p in caps["providers"] if p["capability"] == "llm")
        assert llm["provider"] == "anthropic" and llm["mode"] == "live" and llm["available"] and llm["paid"]
        assert SYNTHETIC_KEY not in json.dumps(caps)
        c = env.create_campaign(external_providers_consent=True)
        assert env.upload(c["id"]).status_code == 201
        job = env.run(c["id"], quality="preview")
        assert job["status"] == "SUCCEEDED", job
        camp = env.get(f"campaigns/{c['id']}").json()
        assert camp["status"] == "COMPLETED" and camp["video_count"] >= 3
        concepts = env.get(f"campaigns/{c['id']}/concepts").json()["concepts"]
        assert concepts and all(x["generation_mode"] == "DEMO_TEMPLATE" for x in concepts)
        assert all(x["provider"] != "anthropic" for x in concepts)

        # the provider really was attempted, only at the allowlisted host, with bounded retries
        assert 1 <= len(t.calls) <= 1 + engines.creative._settings.http_max_retries
        assert all(r.host == "api.anthropic.com" and r.url.startswith("https://api.anthropic.com/") for r in t.calls)
        # usage accounting: one settled, paid row per HTTP attempt
        rows = _usage(app, c["id"])
        assert len(rows) == len(t.calls), (len(rows), len(t.calls))
        assert all(r.provider == "anthropic" and r.paid and r.state == "settled" for r in rows)
        if case == "schema_invalid":  # the provider answered and reported tokens: billable, estimated
            assert all(r.units.get("output_tokens") == 300 and r.estimated_cost_usd > 0 for r in rows)
        elif case == "http_500":
            # F-032 (round 4, manager decision): a 5xx may follow generation, so it is settled
            # pessimistically at the reserved estimate; only 4xx refusals settle at 0.
            assert all(r.estimated_cost_usd > 0 for r in rows)
        else:
            # timeout / unusable 200 body: the provider may have generated (and billed) output, so the
            # attempt is settled pessimistically at the reserved estimate (backend-2 item 4, manager-approved)
            assert all(r.estimated_cost_usd > 0 for r in rows)
        report = env.get(f"campaigns/{c['id']}/report").json()["report"]
        assert len(report["provider_usage"]) == len(rows)
        # nothing secret anywhere in what the API returned
        assert all(SYNTHETIC_KEY not in body for body in env.seen)


@pytest.mark.parametrize("respond", [http(500, b"{}"), http(200, b"not json"), timeout],
                         ids=["http_500", "malformed_json", "timeout"])
def test_pexels_failure_falls_back_to_local_procedural(tmp_path, respond):
    t = FakeTransport(respond)
    settings, engines, app = _live_env(tmp_path, video_transport=t, demo_mode=False, stock_provider="pexels",
                                       pexels_api_key=SYNTHETIC_KEY)
    with TestClient(app) as client:
        env = Env(client=client, root=tmp_path, settings=settings, engines=engines, app=app)
        stock = next(p for p in env.get("capabilities").json()["providers"] if p["capability"] == "stock")
        assert stock["mode"] == "live" and stock["available"] and stock["paid"] is False
        c = env.create_campaign(external_providers_consent=True, desired_video_count=1)
        assert env.upload(c["id"]).status_code == 201
        assert env.run(c["id"], quality="preview")["status"] == "SUCCEEDED"
        videos = env.get(f"campaigns/{c['id']}/videos").json()["items"]
        assert videos and all(v["status"] == "READY" for v in videos)
        for v in videos:
            assert v["used_assets"] and all(u["source"] == "LOCAL_PROCEDURAL" for u in v["used_assets"])
            assert "no generative AI" in v["generation_summary"]
        assert t.calls, "the Pexels adapter was never attempted (test would prove nothing)"
        assert all(r.host == "api.pexels.com" for r in t.calls)
        rows = _usage(app, c["id"])
        assert len(rows) == len(t.calls)
        assert all(r.provider == "pexels" and not r.paid and r.state == "settled" for r in rows)


def test_paid_caps_zero_means_zero_http_requests(tmp_path):
    """Anthropic selected + real-looking key + consent, but paid generation not enabled (default caps 0)."""
    t = FakeTransport(http(500, b"{}"))
    settings, engines, app = _live_env(tmp_path, creative_transport=t, demo_mode=False, llm_provider="anthropic",
                                       anthropic_api_key=SYNTHETIC_KEY)
    assert settings.paid_generation_enabled is False
    with TestClient(app) as client:
        env = Env(client=client, root=tmp_path, settings=settings, engines=engines, app=app)
        assert env.get("capabilities").json()["paid_generation_enabled"] is False
        c = env.create_campaign(external_providers_consent=True, desired_video_count=1)
        assert env.upload(c["id"]).status_code == 201
        assert env.run(c["id"], quality="preview")["status"] == "SUCCEEDED"
        assert t.calls == []
        assert _usage(app, c["id"]) == []
        assert all(x["generation_mode"] == "DEMO_TEMPLATE"
                   for x in env.get(f"campaigns/{c['id']}/concepts").json()["concepts"])


def test_no_consent_means_zero_http_requests(tmp_path):
    tc, tv = FakeTransport(http(500, b"{}")), FakeTransport(http(500, b"{}"))
    settings, engines, app = _live_env(tmp_path, creative_transport=tc, video_transport=tv, demo_mode=False,
                                       llm_provider="anthropic", anthropic_api_key=SYNTHETIC_KEY,
                                       stock_provider="pexels", pexels_api_key=SYNTHETIC_KEY + "p", **PAID)
    with TestClient(app) as client:
        env = Env(client=client, root=tmp_path, settings=settings, engines=engines, app=app)
        c = env.create_campaign(external_providers_consent=False, desired_video_count=1)
        assert env.upload(c["id"]).status_code == 201
        assert env.run(c["id"], quality="preview")["status"] == "SUCCEEDED"
        assert tc.calls == [] and tv.calls == [] and _usage(app, c["id"]) == []


def test_demo_mode_wins_zero_http_requests(tmp_path):
    tc, tv = FakeTransport(http(500, b"{}")), FakeTransport(http(500, b"{}"))
    settings, engines, app = _live_env(tmp_path, creative_transport=tc, video_transport=tv, demo_mode=True,
                                       llm_provider="anthropic", anthropic_api_key=SYNTHETIC_KEY,
                                       stock_provider="pexels", pexels_api_key=SYNTHETIC_KEY + "p", **PAID)
    with TestClient(app) as client:
        env = Env(client=client, root=tmp_path, settings=settings, engines=engines, app=app)
        c = env.create_campaign(external_providers_consent=True, desired_video_count=1)
        assert env.upload(c["id"]).status_code == 201
        assert env.run(c["id"], quality="preview")["status"] == "SUCCEEDED"
        assert tc.calls == [] and tv.calls == [] and _usage(app, c["id"]) == []
