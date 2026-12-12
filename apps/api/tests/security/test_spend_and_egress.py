"""F-003 (external-call guard), F-008 (egress module), F-004/F-010/F-011 (secrets handling), F-022
(demo mode wins). No network: transports are fakes that record calls."""
from __future__ import annotations

import logging
import threading

import pytest
from app.config import build_engine_settings
from app.main import create_app
from app.providers.net import EGRESS_HOSTS, EgressClient, ip_is_public, validate_url
from app.providers.net.safe_http import RawResponse
from app.security.spend import DbSpendGuard
from app.utils.logging import JsonFormatter, SecretRedactingFilter
from fastapi.testclient import TestClient
from soundseed_contracts.engines import EngineError
from soundseed_contracts.models import ProviderUsageRecord
from soundseed_contracts.secrets import redact, usable_secret

from .conftest import FAKE_KEY, create_campaign, make_settings

PAID = {"allow_paid_generation": True, "max_paid_generations_per_campaign": 3, "max_campaign_cost_usd": 1.0,
        "max_total_cost_usd": 1.5}


def _app(tmp_path, **kw):
    return create_app(make_settings(tmp_path, **kw))


def _guard(c, cid):
    rt = c.app.state.rt
    return DbSpendGuard(rt.sf, rt.settings, cid)


@pytest.fixture
def live_client(tmp_path):
    """demo_mode off, Anthropic selected with a SYNTHETIC key, paid caps configured. Nothing reaches a network."""
    app = _app(tmp_path, demo_mode=False, llm_provider="anthropic", anthropic_api_key=FAKE_KEY, **PAID)
    with TestClient(app) as c:
        c.rt = app.state.rt
        yield c


# ---- default deny --------------------------------------------------------------------------------
def test_default_settings_deny_every_external_call(client):
    cid = create_campaign(client, external_providers_consent=True)["id"]
    g = _guard(client, cid)
    for provider, paid in (("anthropic", True), ("pexels", False), ("anything", False)):
        with pytest.raises(EngineError) as ei:
            g.authorize(capability="llm", provider=provider, estimated_cost_usd=0.01 if paid else 0, paid=paid)
        assert ei.value.code == "spend_limit"
    assert client.rt.settings.paid_generation_enabled is False


def test_demo_mode_wins_over_provider_selection(tmp_path):
    with TestClient(_app(tmp_path, demo_mode=True, llm_provider="anthropic", anthropic_api_key=FAKE_KEY, **PAID)) as c:
        cid = create_campaign(c, external_providers_consent=True)["id"]
        with pytest.raises(EngineError):
            _guard(c, cid).authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.01, paid=True)


def test_pipeline_passes_no_guard_without_consent_or_in_demo(client, live_client):
    from app.services.campaigns.pipeline import PipelineHandlers

    class Ctx:
        campaign_id, job_id = "0" * 32, "1" * 32

    assert PipelineHandlers(client.rt)._guard(Ctx(), consent=True) is None  # demo mode
    assert PipelineHandlers(live_client.rt)._guard(Ctx(), consent=False) is None
    assert PipelineHandlers(live_client.rt)._guard(Ctx(), consent=True) is not None


def test_consent_is_read_live_and_revocation_honored(live_client):
    c = live_client
    cid = create_campaign(c, external_providers_consent=False)["id"]
    g = _guard(c, cid)
    with pytest.raises(EngineError) as ei:
        g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.01, paid=True)
    assert ei.value.code == "consent_required"
    assert c.patch(f"/api/v1/campaigns/{cid}", json={"external_providers_consent": True},
                   headers={"X-Soundseed-Client": "web"}).status_code == 200
    g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.01, paid=True)
    c.patch(f"/api/v1/campaigns/{cid}", json={"external_providers_consent": False}, headers={"X-Soundseed-Client": "web"})
    with pytest.raises(EngineError) as ei:
        g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.01, paid=True)
    assert ei.value.code == "consent_required"


@pytest.mark.parametrize("cost", [0.0, -1.0, float("nan"), float("inf"), "abc"])
def test_paid_call_needs_positive_finite_estimate(live_client, cost):
    cid = create_campaign(live_client, external_providers_consent=True)["id"]
    with pytest.raises(EngineError) as ei:
        _guard(live_client, cid).authorize(capability="llm", provider="anthropic", estimated_cost_usd=cost, paid=True)
    assert ei.value.code == "spend_limit"


def test_caps_hold_under_concurrency_and_across_campaigns(live_client):
    c = live_client
    cids = [create_campaign(c, external_providers_consent=True)["id"] for _ in range(4)]
    ok, denied = [], []
    lock = threading.Lock()

    def worker(cid):
        g = _guard(c, cid)
        for _ in range(5):
            try:
                g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.2, paid=True)
                with lock:
                    ok.append(cid)
            except EngineError:
                with lock:
                    denied.append(cid)

    threads = [threading.Thread(target=worker, args=(cid,)) for cid in cids for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    total = 0.2 * len(ok)
    assert total <= PAID["max_total_cost_usd"] + 1e-9  # global cap
    for cid in cids:
        assert ok.count(cid) <= PAID["max_paid_generations_per_campaign"]
        assert 0.2 * ok.count(cid) <= PAID["max_campaign_cost_usd"] + 1e-9
    assert denied


def test_unsettled_reservations_stay_counted(live_client):
    cid = create_campaign(live_client, external_providers_consent=True)["id"]
    g = _guard(live_client, cid)
    for _ in range(3):
        g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.3, paid=True)
    g.record(ProviderUsageRecord(capability="llm", provider="anthropic", units={"x": 1}, estimated_cost_usd=None,
                                 paid=True))  # unknown actual cost -> keeps the pessimistic estimate
    with pytest.raises(EngineError):
        g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.2, paid=True)


# ---- egress module -------------------------------------------------------------------------------
class RecordingTransport:
    def __init__(self, responses):
        self.calls = []
        self.responses = list(responses)

    def __call__(self, req):
        self.calls.append(req)
        status, headers, body = self.responses.pop(0)
        return RawResponse(status, headers, iter([body]))


class CountingGuard:
    def __init__(self, deny_after: int | None = None):
        self.authorized = 0
        self.recorded = 0
        self.deny_after = deny_after

    def authorize(self, **kw):
        if self.deny_after is not None and self.authorized >= self.deny_after:
            raise EngineError("spend_limit", "denied")
        self.authorized += 1

    def record(self, usage):
        self.recorded += 1


def _client(settings, transport):
    return EgressClient(build_engine_settings(settings), {"api.pexels.com", "images.pexels.com"}, transport,
                        resolver=lambda h, p: ["104.18.0.1"], sleep=lambda s: None)


def test_egress_without_guard_makes_no_call(settings):
    t = RecordingTransport([])
    with pytest.raises(EngineError) as ei:
        _client(settings, t).request_json("GET", "https://api.pexels.com/v1/search", spend=None,
                                          capability="stock", provider="pexels")
    assert ei.value.code == "consent_required"
    assert t.calls == []


def test_egress_authorizes_every_attempt_and_redirect_hop(settings):
    ok = (200, {"content-type": "application/json"}, b"{}")
    t = RecordingTransport([(503, {}, b""), (503, {}, b""), ok])
    g = CountingGuard()
    _client(settings, t).request_json("GET", "https://api.pexels.com/v1/x", spend=g, capability="stock",
                                      provider="pexels", max_retries=2)
    assert len(t.calls) == 3 and g.authorized == 3 and g.recorded == 3
    t = RecordingTransport([(302, {"location": "https://images.pexels.com/a.jpg"}, b""), ok])
    g = CountingGuard()
    _client(settings, t).request_json("GET", "https://api.pexels.com/v1/x", headers={"Authorization": FAKE_KEY},
                                      spend=g, capability="stock", provider="pexels")
    assert g.authorized == 2
    assert "Authorization" not in t.calls[1].headers  # credentials dropped on cross-host hop


def test_egress_denied_guard_stops_retries(settings):
    t = RecordingTransport([(503, {}, b""), (503, {}, b"")])
    g = CountingGuard(deny_after=1)
    with pytest.raises(EngineError) as ei:
        _client(settings, t).request_json("GET", "https://api.pexels.com/v1/x", spend=g, capability="stock",
                                          provider="pexels", max_retries=3)
    assert ei.value.code == "spend_limit" and len(t.calls) == 1


@pytest.mark.parametrize("loc", ["http://images.pexels.com/a", "https://169.254.169.254/latest", "https://127.0.0.1/",
                                 "https://evil.example/", "https://images.pexels.com:8443/a",
                                 "https://user:pw@images.pexels.com/a", "file:///etc/passwd"])
def test_egress_refuses_bad_redirect_targets(settings, loc):
    t = RecordingTransport([(302, {"location": loc}, b"")])
    with pytest.raises(EngineError) as ei:
        _client(settings, t).request_json("GET", "https://api.pexels.com/v1/x", spend=CountingGuard(),
                                          capability="stock", provider="pexels")
    assert ei.value.code == "invalid_provider_response"
    assert len(t.calls) == 1


@pytest.mark.parametrize("ips", [["127.0.0.1"], ["10.0.0.5"], ["169.254.169.254"], ["104.18.0.1", "192.168.0.1"],
                                 ["::1"], ["::ffff:127.0.0.1"], ["64:ff9b::a00:1"], ["100.64.0.1"]])
def test_egress_refuses_private_resolution(settings, ips):
    t = RecordingTransport([])
    client = EgressClient(build_engine_settings(settings), {"api.pexels.com"}, t, resolver=lambda h, p: ips)
    with pytest.raises(EngineError):
        client.request_json("GET", "https://api.pexels.com/v1/x", spend=CountingGuard(), capability="stock",
                            provider="pexels")
    assert t.calls == []


def test_egress_allowlist_is_frozen():
    assert EGRESS_HOSTS == frozenset({"api.anthropic.com", "api.pexels.com", "images.pexels.com",
                                    "generativelanguage.googleapis.com"})
    with pytest.raises(ValueError):
        EgressClient(build_engine_settings(make_settings(__import__("pathlib").Path("/nonexistent"))),
                     {"evil.example"})
    with pytest.raises(EngineError):
        validate_url("https://api.pexels.com.evil.example/x", EGRESS_HOSTS)
    assert not ip_is_public("0.0.0.0")


def test_egress_response_size_cap(settings):
    big = b"{" + b" " * (3 * 1024 * 1024) + b"}"
    t = RecordingTransport([(200, {"content-type": "application/json"}, big)])
    with pytest.raises(EngineError) as ei:
        _client(settings, t).request_json("GET", "https://api.pexels.com/v1/x", spend=CountingGuard(),
                                          capability="stock", provider="pexels", max_bytes=1024 * 1024)
    assert ei.value.code == "invalid_provider_response"


# ---- secrets ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("value", ["YOUR_ANTHROPIC_API_KEY", '"YOUR_PEXELS_API_KEY"', "${ANTHROPIC_API_KEY}",
                                   "sk-ant-xxxxxxxx", "REPLACE_ME", "changeme", "dummy", "", "   "])
def test_placeholder_keys_are_not_configured(tmp_path, value):
    s = make_settings(tmp_path, anthropic_api_key=value, demo_mode=False, llm_provider="anthropic")
    assert s.anthropic_api_key is None
    assert build_engine_settings(s).anthropic_api_key is None
    assert usable_secret(value) is None


def test_settings_repr_and_engine_settings_hide_keys(tmp_path):
    s = make_settings(tmp_path, anthropic_api_key=FAKE_KEY)
    assert FAKE_KEY not in repr(s) and FAKE_KEY not in s.model_dump_json()
    assert FAKE_KEY not in build_engine_settings(s).model_dump_json()


@pytest.mark.parametrize("shape", ["Headers({'x-api-key': '%s'})", "{'Authorization': 'Bearer %s'}",
                                   "[('x-api-key', '%s')]", "b'x-api-key', b'%s'", "request failed for key %s",
                                   "ANTHROPIC_API_KEY=%s", "?api_key=%s"])
def test_redact_known_shapes(shape):
    assert FAKE_KEY not in redact(shape % FAKE_KEY)


def test_log_pipeline_scrubs_exact_configured_secret():
    secret = "customsecretvalueGATEB-1234567890"  # synthetic, not key-shaped
    rec = logging.LogRecord("soundseed.x", logging.ERROR, __file__, 1, "failed with %s", (secret,), None)
    rec.detail = f"header={secret}"
    SecretRedactingFilter((secret,)).filter(rec)
    out = JsonFormatter((secret,)).format(rec)
    assert secret not in out
