"""Round 4, F-033: unsendable outbound headers are refused before spend.authorize, with a fixed error."""
from __future__ import annotations

import pytest
from app.providers.net import safe_http
from app.providers.net.safe_http import OutboundRequest, validate_headers
from soundseed_contracts.engines import EngineError
from test_video_egress import JSON_OK, FakeSpend, client

SECRETISH = "kkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkkk"
BAD_VALUES = [
    SECRETISH + "\u2019",  # typographic apostrophe pasted into .env (non-latin-1)
    SECRETISH + "\u00e9",  # latin-1 but not ASCII
    SECRETISH + "\r\nX-Injected: 1",
    SECRETISH + "\x00",
    SECRETISH + "\x7f",
    " " + SECRETISH,
    SECRETISH + "\t",
    "x" * (safe_http.MAX_HEADER_VALUE_CHARS + 1),
]


def _exc_text(exc: BaseException) -> str:
    parts = [str(exc), repr(exc), repr(exc.args), str(getattr(exc, "detail", "")),
             str(getattr(exc, "message", ""))]
    ctx = exc.__context__ or exc.__cause__
    if ctx is not None:
        parts += [str(ctx), repr(ctx)]
    return " ".join(parts)


@pytest.mark.parametrize("value", BAD_VALUES)
def test_bad_header_value_refused_before_authorize(value):
    c, t = client([("https://api.pexels.com/", JSON_OK)])
    spend = FakeSpend()
    with pytest.raises(EngineError) as ei:
        c.request_json("POST", "https://api.pexels.com/v1/x", headers={"x-api-key": value}, json={},
                       spend=spend, capability="stock", provider="pexels", estimated_cost_usd=0.5, paid=True)
    exc = ei.value
    assert exc.code == "provider_unavailable" and exc.retryable is False
    assert exc.detail == "invalid outbound header"
    assert SECRETISH not in _exc_text(exc) and "x-api-key" not in _exc_text(exc)
    assert exc.__context__ is None and exc.__cause__ is None
    assert spend.authorized == [] and spend.recorded == []  # nothing reserved, nothing left open
    assert t.requests == []


@pytest.mark.parametrize("name", ["x api key", "x-api-key\r\n", "", "x-\u00e9", "x:y"])
def test_bad_header_name_refused(name):
    with pytest.raises(EngineError) as ei:
        validate_headers({name: "v"})
    assert ei.value.detail == "invalid outbound header"


@pytest.mark.parametrize("value", [123, None, b"bytes"])
def test_non_string_header_value_refused(value):
    with pytest.raises(EngineError):
        validate_headers({"x-api-key": value})  # type: ignore[dict-item]


def test_normal_headers_pass():
    validate_headers({"User-Agent": "soundseed-local/1.1", "Accept": "application/json, image/png",
                      "anthropic-version": "2023-06-01", "Authorization": "Bearer abc.DEF-123_~"})
    c, t = client([("https://api.pexels.com/", JSON_OK)])
    spend = FakeSpend()
    assert c.request_json("GET", "https://api.pexels.com/v1/x", headers={"Authorization": SECRETISH}, spend=spend,
                          capability="stock", provider="pexels") == {"ok": True}
    assert len(spend.authorized) == 1 == len(spend.recorded) == len(t.requests)


def test_transport_encoding_error_is_settled_and_not_chained():
    """Backstop: an encoding error raised by the transport itself settles the reservation as not-sent and
    the original exception (which carries the value in .object) is not attached to the raised error."""
    spend = FakeSpend()

    def transport(req: OutboundRequest):
        raise UnicodeEncodeError("latin-1", SECRETISH, 0, 1, "ordinal not in range")

    c, _t = client([])
    c.transport = transport
    with pytest.raises(EngineError) as ei:
        c.request_json("POST", "https://api.pexels.com/v1/x", headers={"x-api-key": "ok"}, json={}, spend=spend,
                       capability="stock", provider="pexels", estimated_cost_usd=0.5, paid=True)
    exc = ei.value
    assert exc.code == "provider_unavailable" and exc.detail == "request encoding failed"
    assert exc.__context__ is None and exc.__cause__ is None
    assert SECRETISH not in _exc_text(exc)
    assert len(spend.authorized) == 1 == len(spend.recorded)
    assert spend.recorded[0].estimated_cost_usd == 0.0 and spend.recorded[0].units == {"failed_requests": 1.0}


def test_gemini_image_key_with_curly_apostrophe_never_reserves():
    from test_video_gemini import FakeSpend as GeminiSpend
    from test_video_gemini import image_client

    spend = GeminiSpend()
    try:
        c, t = image_client(lambda req, n: (200, {"Content-Type": "application/json"}, b"{}"), spend,
                            gemini_api_key="AIzaFAKEFAKEFAKEFAKE\u2019")
    except EngineError:
        return  # refused as unusable at construction: also acceptable, nothing reserved
    with pytest.raises(EngineError) as ei:
        c.generate("p")
    assert "AIzaFAKE" not in _exc_text(ei.value)
    assert spend.authorized == [] and spend.recorded == [] and t.requests == []
