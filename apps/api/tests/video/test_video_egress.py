"""Egress client (app.providers.net) and Pexels adapter — mocked transport/DNS, no network."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from app.providers.net import EGRESS_HOSTS, EgressClient, ip_is_public
from app.providers.net.safe_http import OutboundRequest, RawResponse, _PinnedBackend
from app.providers.stock import PexelsStock, sanitize_query
from app.services.video import get_engine
from PIL import Image
from soundseed_contracts.engines import EngineError, EngineSettings
from soundseed_contracts.enums import AssetSource
from videotest_helpers import make_request, requires_ffmpeg

PUB = "93.184.216.34"  # a public (global) address; never contacted - transport is mocked
FAKE_KEY = "k" * 40  # dummy, never sent anywhere (transport is mocked)


class FakeSpend:
    def __init__(self, deny: str | None = None):
        self.authorized: list[dict] = []
        self.recorded: list = []
        self.deny = deny

    def authorize(self, *, capability, provider, estimated_cost_usd, paid=True):
        self.authorized.append({"capability": capability, "provider": provider, "cost": estimated_cost_usd, "paid": paid})
        if self.deny:
            raise EngineError(self.deny, "denied")

    def record(self, usage):
        self.recorded.append(usage)


class FakeTransport:
    """Scripted responses keyed by URL prefix; records every request."""

    def __init__(self, routes):
        self.routes = routes
        self.requests: list[OutboundRequest] = []

    def __call__(self, req: OutboundRequest) -> RawResponse:
        self.requests.append(req)
        for prefix, resp in self.routes:
            if req.url.startswith(prefix):
                status, headers, body = resp() if callable(resp) else resp
                chunks = [body[i:i + 1000] for i in range(0, len(body), 1000)] or [b""]
                return RawResponse(status, {k.lower(): v for k, v in headers.items()}, iter(chunks))
        raise AssertionError(f"unexpected request {req.url}")


def resolver_for(mapping):
    def resolve(host, port):
        return mapping.get(host, [PUB])
    return resolve


def settings(**kw) -> EngineSettings:
    base = {"assets_dir": Path("/tmp"), "http_max_retries": 0, "max_download_bytes": 10_000}
    base.update(kw)
    return EngineSettings(**base)


def client(routes, mapping=None, **kw):
    t = FakeTransport(routes)
    c = EgressClient(settings(**kw), ["api.pexels.com", "images.pexels.com"], t, resolver=resolver_for(mapping or {}),
                     sleep=lambda s: None)
    return c, t


def get(c, url, spend=None, **kw):
    return c.request_json("GET", url, spend=spend or FakeSpend(), capability="stock", provider="pexels", **kw)


JSON_OK = (200, {"Content-Type": "application/json"}, b'{"ok": true}')


def test_ok_request_authorizes_and_records():
    c, t = client([("https://api.pexels.com/", JSON_OK)])
    spend = FakeSpend()
    assert get(c, "https://api.pexels.com/v1/search?query=x", spend) == {"ok": True}
    assert spend.authorized == [{"capability": "stock", "provider": "pexels", "cost": 0.0, "paid": False}]
    assert len(spend.recorded) == 1 and spend.recorded[0].paid is False
    assert t.requests[0].ip == PUB


def test_spend_none_makes_no_call():
    c, t = client([("https://api.pexels.com/", JSON_OK)])
    with pytest.raises(EngineError) as ei:
        c.request_json("GET", "https://api.pexels.com/v1/search", spend=None, capability="stock", provider="pexels")
    assert ei.value.code == "consent_required" and t.requests == []


def test_authorize_denial_blocks_call():
    c, t = client([("https://api.pexels.com/", JSON_OK)])
    with pytest.raises(EngineError) as ei:
        get(c, "https://api.pexels.com/v1/search", FakeSpend(deny="spend_limit"))
    assert ei.value.code == "spend_limit" and t.requests == []


@pytest.mark.parametrize("url", [
    "http://api.pexels.com/v1/search",
    "ftp://api.pexels.com/x",
    "https://evil.example.com/x",
    "https://api.pexels.com:8443/x",
    "https://user:pw@api.pexels.com/x",
    "https://api.pexels.com.evil.com/x",
    "https://127.0.0.1/x",
    "https://[::1]/x",
    "file:///etc/passwd",
    "https://api.pexels.com/x\r\nHost: evil",
])
def test_bad_urls_rejected(url):
    c, t = client([("https://", JSON_OK)])
    with pytest.raises(EngineError):
        get(c, url)
    assert t.requests == []


@pytest.mark.parametrize("ips", [
    ["127.0.0.1"], ["10.0.0.5"], ["192.168.1.1"], ["172.16.0.1"], ["169.254.169.254"], ["100.64.0.1"],
    ["0.0.0.0"], ["224.0.0.1"], ["240.0.0.1"], ["::1"], ["fe80::1"], ["fc00::1"], ["::ffff:127.0.0.1"],
    ["64:ff9b::a00:1"], ["2002:7f00:1::1"], [PUB, "10.0.0.1"],
])
def test_private_addresses_rejected(ips):
    c, t = client([("https://", JSON_OK)], {"api.pexels.com": ips})
    with pytest.raises(EngineError):
        get(c, "https://api.pexels.com/v1/search")
    assert t.requests == []


def test_public_ip_classifier():
    assert ip_is_public(PUB) and ip_is_public("2606:4700:4700::1111")
    assert not ip_is_public("not-an-ip")


def test_redirect_to_disallowed_host_rejected():
    c, t = client([("https://images.pexels.com/", (302, {"Location": "https://evil.example.com/x"}, b""))])
    with pytest.raises(EngineError):
        c.download("https://images.pexels.com/a.jpg", Path("/nonexistent/never"), spend=FakeSpend(), capability="stock",
                   provider="pexels", content_types=["image/jpeg"])
    assert len(t.requests) == 1


def test_redirect_to_private_ip_rejected():
    c, t = client([("https://images.pexels.com/", (302, {"Location": "https://api.pexels.com/x"}, b""))],
                  {"api.pexels.com": ["127.0.0.1"]})
    with pytest.raises(EngineError):
        get(c, "https://images.pexels.com/a")
    assert len(t.requests) == 1


def test_redirect_to_http_rejected():
    c, _t = client([("https://images.pexels.com/", (301, {"Location": "http://images.pexels.com/b"}, b""))])
    with pytest.raises(EngineError):
        get(c, "https://images.pexels.com/a")


def test_too_many_redirects_and_per_hop_authorization():
    c, t = client([("https://images.pexels.com/", (302, {"Location": "/again"}, b""))])
    spend = FakeSpend()
    with pytest.raises(EngineError):
        get(c, "https://images.pexels.com/a", spend)
    assert len(t.requests) == 4  # original + 3 redirects
    assert len(spend.authorized) == 4


def test_auth_header_dropped_on_cross_host_redirect():
    c, t = client([
        ("https://api.pexels.com/", (302, {"Location": "https://images.pexels.com/p.json"}, b"")),
        ("https://images.pexels.com/", JSON_OK),
    ])
    get(c, "https://api.pexels.com/v1/x", headers={"Authorization": FAKE_KEY})
    assert t.requests[0].headers.get("Authorization") == FAKE_KEY
    assert "Authorization" not in t.requests[1].headers


def test_oversize_body_rejected_by_content_length(tmp_path):
    c, _ = client([("https://images.pexels.com/", (200, {"Content-Type": "image/jpeg", "Content-Length": "999999"}, b"x"))])
    dst = tmp_path / "f"
    with pytest.raises(EngineError):
        c.download("https://images.pexels.com/a.jpg", dst, spend=FakeSpend(), capability="stock", provider="pexels",
                   content_types=["image/jpeg"])
    assert not dst.exists()


def test_oversize_body_rejected_while_streaming(tmp_path):
    c, _ = client([("https://images.pexels.com/", (200, {"Content-Type": "image/jpeg"}, b"x" * 20_000))])
    dst = tmp_path / "f"
    with pytest.raises(EngineError):
        c.download("https://images.pexels.com/a.jpg", dst, spend=FakeSpend(), capability="stock", provider="pexels",
                   content_types=["image/jpeg"])
    assert not dst.exists()


def test_wrong_content_type_rejected():
    c, _ = client([("https://api.pexels.com/", (200, {"Content-Type": "text/html"}, b"<html>"))])
    with pytest.raises(EngineError):
        get(c, "https://api.pexels.com/v1/search")


def test_retries_are_bounded_and_each_attempt_authorized():
    c, t = client([("https://api.pexels.com/", (503, {}, b""))], http_max_retries=2)
    spend = FakeSpend()
    with pytest.raises(EngineError):
        get(c, "https://api.pexels.com/v1/search", spend)
    assert len(t.requests) == 3 and len(spend.authorized) == 3 and len(spend.recorded) == 3


def test_paid_calls_not_retried_by_default():
    t = FakeTransport([("https://api.anthropic.com/", (500, {}, b""))])
    c = EgressClient(settings(http_max_retries=3), ["api.anthropic.com"], t, resolver=resolver_for({}), sleep=lambda s: None)
    spend = FakeSpend()
    with pytest.raises(EngineError):
        c.request_json("POST", "https://api.anthropic.com/v1/messages", json={"a": 1}, spend=spend, capability="llm",
                       provider="anthropic", estimated_cost_usd=0.02, paid=True)
    assert len(t.requests) == 1
    assert spend.authorized == [{"capability": "llm", "provider": "anthropic", "cost": 0.02, "paid": True}]


def test_client_refuses_hosts_outside_egress_allowlist():
    with pytest.raises(ValueError):
        EgressClient(settings(), ["evil.example.com"])
    assert EGRESS_HOSTS == {"api.anthropic.com", "api.pexels.com", "images.pexels.com",
                            "generativelanguage.googleapis.com"}


def test_pinned_backend_refuses_other_hosts():
    import httpcore

    with pytest.raises(httpcore.ConnectError):
        _PinnedBackend("api.pexels.com", PUB).connect_tcp("evil.example.com", 443)
    with pytest.raises(httpcore.ConnectError):
        _PinnedBackend("api.pexels.com", PUB).connect_tcp("api.pexels.com", 80)


# ---- Pexels adapter -----------------------------------------------------------
def test_sanitize_query():
    assert sanitize_query("Neon city; $(rm -rf /) at NIGHT!!! <script>") == "neon city rm rf night script"
    assert len(sanitize_query("word " * 100)) <= 80
    assert sanitize_query("") == "" and sanitize_query("!!!") == ""


def _jpeg_bytes() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (60, 100), (200, 30, 90)).save(b, "JPEG")
    return b.getvalue()


def _photo_page(n=6, **override) -> bytes:
    photos = []
    for i in range(n):
        p = {"id": 1000 + i, "width": 800, "height": 1200, "url": f"https://www.pexels.com/photo/x-{1000 + i}/",
             "photographer": "Jane\u202e Doe", "src": {"portrait": f"https://images.pexels.com/photos/{1000 + i}/p.jpeg?h=1200"}}
        p.update(override)
        photos.append(p)
    return json.dumps({"photos": photos, "page": 1}).encode()


def pexels_routes(page=None):
    return [
        ("https://api.pexels.com/v1/search", (200, {"Content-Type": "application/json"}, page or _photo_page())),
        ("https://images.pexels.com/", (200, {"Content-Type": "image/jpeg"}, _jpeg_bytes())),
    ]


def test_pexels_rejects_offlist_media_and_unsafe_page_urls():
    page = _photo_page(1, url="javascript:alert(1)", src={"portrait": "https://evil.example.com/a.jpg"})
    c, _ = client(pexels_routes(page))
    hits = PexelsStock(FAKE_KEY, c, FakeSpend()).search_photos("city")
    assert hits == []
    page = _photo_page(1, url="javascript:alert(1)")
    c, _ = client(pexels_routes(page))
    hits = PexelsStock(FAKE_KEY, c, FakeSpend()).search_photos("city")
    assert hits[0].source_url is None and "\u202e" not in hits[0].attribution


def test_pexels_invalid_schema_raises():
    c, _ = client(pexels_routes(b'{"photos": [{"id": "x"}]}'))
    with pytest.raises(EngineError):
        PexelsStock(FAKE_KEY, c, FakeSpend()).search_photos("city")


def test_pexels_requires_real_key():
    c, _ = client(pexels_routes())
    with pytest.raises(EngineError):
        PexelsStock("YOUR_PEXELS_API_KEY", c, FakeSpend())


@requires_ffmpeg
def test_render_uses_stock_with_consent(tmp_path, song):
    s = EngineSettings(assets_dir=tmp_path, stock_provider="pexels", pexels_api_key=FAKE_KEY, http_max_retries=0)
    eng = get_engine(s)
    t = FakeTransport(pexels_routes())
    eng.renderer.egress_transport = t
    eng.renderer.egress_resolver = resolver_for({})
    spend = FakeSpend()
    res = eng.render(make_request(song, tmp_path / "out", external_providers_consent=True), spend=spend)
    stock = [u for u in res.used_assets if u.source == AssetSource.STOCK]
    assert len(stock) == 4
    assert all(u.license == "Pexels License" and u.attribution.startswith("Photo by") for u in stock)
    assert all(u.source_url.startswith("https://www.pexels.com/") for u in stock)
    assert all(a["paid"] is False and a["cost"] == 0 for a in spend.authorized)
    assert len(spend.authorized) == len(t.requests) == len(spend.recorded)
    assert all(r.headers.get("Authorization") == FAKE_KEY for r in t.requests if r.host == "api.pexels.com")
    assert all("Authorization" not in r.headers for r in t.requests if r.host == "images.pexels.com")
    assert sorted(x.name for x in (tmp_path / "out").iterdir()) == sorted([res.video_path.name, res.thumbnail_path.name])


@requires_ffmpeg
@pytest.mark.parametrize("consent,with_spend", [(False, True), (True, False)])
def test_no_stock_call_without_consent_or_guard(tmp_path, song, consent, with_spend):
    s = EngineSettings(assets_dir=tmp_path, stock_provider="pexels", pexels_api_key=FAKE_KEY)
    eng = get_engine(s)
    t = FakeTransport(pexels_routes())
    eng.renderer.egress_transport = t
    res = eng.render(make_request(song, tmp_path / "out", external_providers_consent=consent),
                     spend=FakeSpend() if with_spend else None)
    assert t.requests == []
    assert all(u.source == AssetSource.LOCAL_PROCEDURAL for u in res.used_assets)


@requires_ffmpeg
def test_stock_failure_falls_back_to_local(tmp_path, song):
    s = EngineSettings(assets_dir=tmp_path, stock_provider="pexels", pexels_api_key=FAKE_KEY, http_max_retries=0)
    eng = get_engine(s)
    t = FakeTransport([("https://api.pexels.com/", (401, {}, b""))])
    eng.renderer.egress_transport = t
    eng.renderer.egress_resolver = resolver_for({})
    res = eng.render(make_request(song, tmp_path / "out", external_providers_consent=True), spend=FakeSpend())
    assert all(u.source == AssetSource.LOCAL_PROCEDURAL for u in res.used_assets)
    assert len(t.requests) == 2  # gives up after two failures
    assert res.warnings


def test_capabilities_truthful(tmp_path):
    caps = {c.capability: c for c in get_engine(EngineSettings(assets_dir=tmp_path)).capabilities()}
    assert caps["stock"].available is False and caps["stock"].mode == "disabled"
    caps = {c.capability: c for c in get_engine(EngineSettings(assets_dir=tmp_path, stock_provider="pexels",
                                                                pexels_api_key="YOUR_KEY_HERE_PLEASE_123")).capabilities()}
    assert caps["stock"].available is False and "not configured" in caps["stock"].reason
    caps = {c.capability: c for c in get_engine(EngineSettings(assets_dir=tmp_path, stock_provider="pexels",
                                                                pexels_api_key=FAKE_KEY)).capabilities()}
    assert caps["stock"].available is True and caps["stock"].mode == "live" and caps["stock"].paid is False
    assert FAKE_KEY not in json.dumps([c.model_dump(mode="json") for c in caps.values()])


# ---- structured status + settlement outcomes (backend-2, item 4) -----------------------------
def _paid_client(transport, **kw):
    return EgressClient(settings(**kw), ["api.anthropic.com"], transport, resolver=resolver_for({}),
                        sleep=lambda s: None)


def _post(c, spend, usage=None):
    return c.request_json("POST", "https://api.anthropic.com/v1/messages", json={"a": 1}, spend=spend,
                          capability="llm", provider="anthropic", estimated_cost_usd=0.05, paid=True, usage=usage)


@pytest.mark.parametrize("status, retryable", [(429, True), (503, True), (400, False), (404, False)])
def test_http_status_errors_carry_structured_status_code(status, retryable):
    from app.providers.net import http_status_of

    c = _paid_client(FakeTransport([("https://api.anthropic.com/", (status, {}, b""))]))
    with pytest.raises(EngineError) as ei:
        _post(c, FakeSpend())
    assert ei.value.status_code == status and http_status_of(ei.value) == status
    assert ei.value.detail == f"http {status}" and ei.value.retryable is retryable


def test_non_status_errors_have_no_status_code():
    from app.providers.net import http_status_of

    c = _paid_client(FakeTransport([("https://api.anthropic.com/", (200, {"Content-Type": "text/html"}, b"x"))]))
    with pytest.raises(EngineError) as ei:
        _post(c, FakeSpend())
    assert http_status_of(ei.value) is None


def _raising(exc):
    def transport(req):
        raise exc
    return transport


def _broken_body(req):
    import httpcore

    def chunks():
        yield b'{"a":'
        raise httpcore.ReadTimeout("stalled")
    return RawResponse(200, {"content-type": "application/json"}, chunks())


@pytest.mark.parametrize("transport, kind, cost", [
    ("connect_error", "not_sent", 0.0),
    ("connect_timeout", "not_sent", 0.0),
    ("read_timeout", "incomplete", 0.05),
    ("read_error", "incomplete", 0.05),
    ("mid_body", "incomplete", 0.05),
    ("http_500", "http_status", 0.05),
])
def test_paid_attempt_outcomes_and_default_pessimistic_settlement(transport, kind, cost):
    import httpcore

    transports = {
        "connect_error": _raising(httpcore.ConnectError("refused")),
        "connect_timeout": _raising(httpcore.ConnectTimeout("slow")),
        "read_timeout": _raising(httpcore.ReadTimeout("slow")),
        "read_error": _raising(httpcore.ReadError("reset")),
        "mid_body": _broken_body,
        "http_500": FakeTransport([("https://api.anthropic.com/", (500, {}, b""))]),
    }
    seen = []

    def usage(result, outcome):
        seen.append(outcome)
        from soundseed_contracts.models import ProviderUsageRecord
        return ProviderUsageRecord(capability="llm", provider="anthropic", estimated_cost_usd=0.0, paid=True)

    spend = FakeSpend()
    with pytest.raises(EngineError):
        _post(_paid_client(transports[transport]), spend, usage=usage)
    assert len(seen) == 1 and seen[0].kind == kind and seen[0].reserved_cost_usd == 0.05
    # without an adapter callback the client settles pessimistically (0 only when nothing was sent)
    spend = FakeSpend()
    with pytest.raises(EngineError):
        _post(_paid_client(transports[transport]), spend)
    assert len(spend.recorded) == 1 and spend.recorded[0].estimated_cost_usd == cost


def test_free_call_failures_settle_at_zero():
    import httpcore

    c = EgressClient(settings(), ["api.pexels.com"], _raising(httpcore.ReadTimeout("slow")),
                     resolver=resolver_for({}), sleep=lambda s: None)
    spend = FakeSpend()
    with pytest.raises(EngineError):
        get(c, "https://api.pexels.com/v1/search", spend)
    assert spend.recorded[0].estimated_cost_usd == 0.0 and spend.recorded[0].paid is False
