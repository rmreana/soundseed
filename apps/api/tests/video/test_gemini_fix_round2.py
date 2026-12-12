"""Round-2 fixes found by the first live Gemini run — mocked transport/DNS only, no network, no key.

1. refused image calls (4xx incl. 429) settle at 0 / failed_requests; 500/502/503/504 at the
   reservation (round 4, F-032);
2. 429/401/403 stop further AI-image attempts in the render with ONE actionable warning;
4. the egress TLS context loads the certifi CA bundle (no silently empty trust store).
(Item 3, per-call reservation settlement, is tested in tests/backend/test_spend_own_reservation.py.)
"""
from __future__ import annotations

import ssl

import certifi
import httpcore
import pytest
from app.providers.image import gemini
from app.providers.net import AttemptOutcome, safe_http
from app.providers.net.safe_http import (
    OUTCOME_HTTP_STATUS,
    OUTCOME_INCOMPLETE,
    OUTCOME_NOT_SENT,
    OutboundRequest,
)
from app.services.video.renderer import AI_REFUSED_WARNING
from soundseed_contracts.engines import EngineError
from soundseed_contracts.enums import AssetSource
from test_video_gemini import FAKE_KEY, PUB, FakeSpend, _render, image_client, ok
from videotest_helpers import requires_ffmpeg

JSON = {"Content-Type": "application/json"}
QUOTA_BODY = b'{"error":{"code":429,"status":"RESOURCE_EXHAUSTED","message":"limit: 0"}}'


# ---- item 1: settlement ---------------------------------------------------------------------------
@pytest.mark.parametrize("status", [400, 401, 403, 404, 408, 429])
def test_refused_status_settles_at_zero(status):
    spend = FakeSpend()
    c, t = image_client(lambda req, n: (status, JSON, QUOTA_BODY), spend, http_max_retries=3)
    with pytest.raises(EngineError):
        c.generate("p")
    assert len(t.requests) == 1 == len(spend.authorized) == len(spend.recorded)  # no retry for paid calls
    (rec,) = spend.recorded
    assert spend.authorized[0]["cost"] > 0
    assert rec.estimated_cost_usd == 0.0
    assert rec.units == {"failed_requests": 1.0}
    assert rec.paid and rec.provider == "gemini" and rec.capability == "image"


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_server_error_settles_at_reservation(status):
    """F-032 (manager decision, conservative): a server error may follow generation."""
    spend = FakeSpend()
    c, _t = image_client(lambda req, n: (status, JSON, b"{}"), spend)
    with pytest.raises(EngineError):
        c.generate("p")
    assert spend.recorded[0].estimated_cost_usd == spend.authorized[0]["cost"] > 0


def test_unusable_200_settles_at_reservation():
    spend = FakeSpend()
    c, _t = image_client(lambda req, n: (200, JSON, b"not json"), spend)
    with pytest.raises(EngineError):
        c.generate("p")
    assert spend.recorded[0].estimated_cost_usd == spend.authorized[0]["cost"] > 0


def test_usage_recorder_outcome_table():
    rec = gemini.usage_recorder(gemini.DEFAULT_IMAGE_MODEL)
    reserved = 0.036
    assert rec(None, AttemptOutcome(OUTCOME_NOT_SENT, reserved)).estimated_cost_usd == 0.0
    assert rec(None, AttemptOutcome(OUTCOME_HTTP_STATUS, reserved, 429)).estimated_cost_usd == 0.0
    for server_error in (500, 502, 503):
        assert rec(None, AttemptOutcome(OUTCOME_HTTP_STATUS, reserved, server_error)).estimated_cost_usd == reserved
    assert rec(None, AttemptOutcome(OUTCOME_HTTP_STATUS, reserved, 504)).estimated_cost_usd == reserved
    assert rec(None, AttemptOutcome(OUTCOME_INCOMPLETE, reserved, 200)).estimated_cost_usd == reserved
    assert rec(None, AttemptOutcome(OUTCOME_INCOMPLETE, reserved)).estimated_cost_usd == reserved


# ---- item 2: stop on quota / key refusal ----------------------------------------------------------
@requires_ffmpeg
@pytest.mark.parametrize("status", [429, 401, 403])
def test_refusal_stops_ai_images_with_one_warning(tmp_path, song, status):
    res, t, spend = _render(tmp_path, song, lambda req, n: (status, JSON, QUOTA_BODY), max_ai_images_per_video=6)
    # up to AI_CONCURRENCY calls may already be in flight; nothing is started after the refusal is seen
    assert 1 <= len(t.requests) <= 3
    assert len(spend.authorized) == len(spend.recorded) == len(t.requests)
    assert all(r.estimated_cost_usd == 0.0 for r in spend.recorded)
    assert [u.source for u in res.used_assets] == [AssetSource.LOCAL_PROCEDURAL] * 4
    assert res.warnings.count(AI_REFUSED_WARNING) == 1
    assert not any("could not be generated" in w for w in res.warnings)  # one warning, not one per scene
    assert not any("spend limits" in w for w in res.warnings)
    assert FAKE_KEY not in " ".join(res.warnings) and "limit: 0" not in " ".join(res.warnings)
    assert res.video_path.is_file()


@requires_ffmpeg
def test_refusal_stops_further_attempts_sequentially(tmp_path, song, monkeypatch):
    """With one worker the stop is exact: the refused call is the only request."""
    from app.services.video import renderer
    monkeypatch.setattr(renderer, "AI_CONCURRENCY", 1)
    res, t, _spend = _render(tmp_path, song, lambda req, n: (429, JSON, QUOTA_BODY), max_ai_images_per_video=6)
    assert len(t.requests) == 1
    assert res.warnings.count(AI_REFUSED_WARNING) == 1


@requires_ffmpeg
def test_server_error_does_not_stop_other_scenes(tmp_path, song):
    """A 500 is a per-scene failure (settled at the reservation, F-032), not a refusal: the other scenes
    still get AI images."""
    good = ok()

    def responder(req, n):
        return (500, JSON, b"{}") if n == 1 else good(req, n)

    res, t, spend = _render(tmp_path, song, responder, max_ai_images_per_video=6)
    assert len(t.requests) == 4
    assert [u.source for u in res.used_assets].count(AssetSource.AI_IMAGE) == 3
    assert AI_REFUSED_WARNING not in res.warnings
    assert all(r.estimated_cost_usd > 0.0 for r in spend.recorded)
    assert sorted(r.units == {"failed_requests": 1.0} for r in spend.recorded) == [False, False, False, True]


# ---- item 4: TLS trust store ------------------------------------------------------------------------
def test_tls_context_loads_certifi_bundle(monkeypatch):
    seen: dict = {}
    real = ssl.create_default_context

    def spy(*a, **kw):
        seen.update(kw)
        return real(*a, **kw)

    monkeypatch.setattr(safe_http.ssl, "create_default_context", spy)
    ctx = safe_http.tls_context()
    assert seen.get("cafile") == certifi.where()
    assert ctx.cert_store_stats()["x509_ca"] > 0  # a non-empty trust store
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True


def test_transport_uses_verifying_context_with_cas(monkeypatch):
    captured: dict = {}

    class StopPool(Exception):
        pass

    def fake_pool(**kw):
        captured.update(kw)
        raise StopPool

    monkeypatch.setattr(safe_http.httpcore, "ConnectionPool", fake_pool)
    req = OutboundRequest("GET", "https://api.pexels.com/v1/search", "api.pexels.com", PUB)
    with pytest.raises(StopPool):
        safe_http.httpcore_transport(req)
    ctx = captured["ssl_context"]
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.cert_store_stats()["x509_ca"] > 0
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    assert isinstance(captured["network_backend"], httpcore.SyncBackend)
