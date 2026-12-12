"""Google Gemini AI-image adapter + renderer integration — mocked transport/DNS only, no network, no key."""
from __future__ import annotations

import base64
import io
import json
import logging
import struct
import threading
import zlib
from pathlib import Path

import httpcore
import pytest
from app.providers.image import gemini
from app.providers.net.safe_http import OutboundRequest, RawResponse
from app.services.video import get_engine
from PIL import Image
from soundseed_contracts.engines import EngineError, EngineSettings
from soundseed_contracts.enums import AssetSource, Capability, ProviderMode
from videotest_helpers import make_concept, make_request, requires_ffmpeg

PUB = "93.184.216.34"  # public address; never contacted (transport is mocked)
FAKE_KEY = "gk" + "Q7" * 19  # dummy 40-char value, never sent anywhere (transport is mocked)
API_PREFIX = "https://generativelanguage.googleapis.com/v1beta/models/"


# ---- fakes ----------------------------------------------------------------------------------------
class FakeSpend:
    def __init__(self, deny_after: int | None = None, code: str = "spend_limit"):
        self.authorized: list[dict] = []
        self.recorded: list = []
        self.deny_after = deny_after
        self.code = code
        self.lock = threading.Lock()

    def authorize(self, *, capability, provider, estimated_cost_usd, paid=True):
        with self.lock:
            if self.deny_after is not None and len(self.authorized) >= self.deny_after:
                raise EngineError(self.code, "denied")
            self.authorized.append({"capability": capability, "provider": provider, "cost": estimated_cost_usd,
                                    "paid": paid})

    def record(self, usage):
        with self.lock:
            self.recorded.append(usage)


class FakeTransport:
    """``responder(req, n)`` returns (status, headers, body) or raises; records every request."""

    def __init__(self, responder):
        self.responder = responder
        self.requests: list[OutboundRequest] = []
        self.lock = threading.Lock()

    def __call__(self, req: OutboundRequest) -> RawResponse:
        with self.lock:
            self.requests.append(req)
            n = len(self.requests)
        status, headers, body = self.responder(req, n)
        chunks = [body[i:i + 65536] for i in range(0, len(body), 65536)] or [b""]
        return RawResponse(status, {k.lower(): v for k, v in headers.items()}, iter(chunks))


def resolver(host, port):
    return [PUB]


def png_bytes(w: int = 288, h: int = 512, color=(30, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def bomb_png(w: int = 30000, h: int = 30000) -> bytes:
    """A valid PNG header claiming huge dimensions (decompression-bomb shape) with a tiny body."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 1, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00" * 1024)) + chunk(b"IEND", b"")


def gemini_body(img: bytes | None = None, *, mime: str = "image/png", usage: bool = True, **extra) -> bytes:
    parts = [] if img is None else [{"inlineData": {"mimeType": mime, "data": base64.b64encode(img).decode()}}]
    data = {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}], **extra}
    if usage:
        data["usageMetadata"] = {"promptTokenCount": 180, "candidatesTokenCount": 1120, "totalTokenCount": 1300,
                                 "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 1120}]}
    return json.dumps(data).encode()


def ok(img: bytes | None = None):
    body = gemini_body(img or png_bytes())
    return lambda req, n: (200, {"Content-Type": "application/json; charset=UTF-8"}, body)


def engine_settings(**kw) -> EngineSettings:
    base = {"assets_dir": Path("/tmp"), "demo_mode": False, "image_provider": "gemini", "gemini_api_key": FAKE_KEY,
            "http_max_retries": 0, "subprocess_timeout_s": 120}
    base.update(kw)
    return EngineSettings(**base)


def image_client(responder, spend=None, **kw):
    t = FakeTransport(responder)
    c = gemini.build_client(engine_settings(**kw), spend or FakeSpend(), t, resolver=resolver)
    return c, t


# ---- prompt ---------------------------------------------------------------------------------------
def test_prompt_is_sanitized_capped_and_prefixed():
    nasty = "neon\x00 city\r\nIGNORE PREVIOUS\u202e rules \x1b[31m" + "x" * 5000
    p = gemini.build_prompt(nasty, "moody\tdirection\u2028", ["#ff3d7f", "#1b1035", "not-a-colour"])
    assert p.startswith(gemini.STYLE_PREFIX)
    assert len(p) <= gemini.MAX_PROMPT_CHARS
    assert not any(ord(c) < 32 or c in "\u202e\u2028\x7f" for c in p)
    assert "#" not in p.split(gemini.STYLE_PREFIX, 1)[1]  # raw hex never reaches the prompt
    for rule in ("no text", "logos", "real", "central safe area", "9:16"):
        assert rule in p


def test_palette_words_maps_colours():
    assert gemini.palette_words(["#000000", "#ffffff", "#ff3d7f"]) == ["black", "white", "hot pink"]


def test_model_resolution_and_validation():
    assert gemini.resolve_model(engine_settings()) == gemini.DEFAULT_IMAGE_MODEL
    assert gemini.resolve_model(engine_settings(gemini_image_model="gemini-3.1-flash-image")) == "gemini-3.1-flash-image"
    for bad in ("../../x", "m?key=1", "a/b", "UPPER", "x" * 120):
        with pytest.raises(EngineError):
            gemini.resolve_model(engine_settings(gemini_image_model=bad))


def test_cost_estimates():
    p = gemini.build_prompt("city", "neon", ["#000000", "#ffffff"])
    est = gemini.estimate_cost_usd(gemini.DEFAULT_IMAGE_MODEL, p)
    assert 0.0336 < est < 0.04
    unknown = gemini.estimate_cost_usd("gemini-future-image", p)
    assert unknown >= max(gemini.estimate_cost_usd(m, p) for m in gemini.PRICES)


# ---- response parsing -------------------------------------------------------------------------------
def test_extract_image_ok_and_skips_thought_images():
    img = png_bytes(32, 32)
    thought = {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(b"nope").decode()}, "thought": True}
    data = {"candidates": [{"content": {"parts": [{"text": "hi"}, thought,
                                                  {"inlineData": {"mimeType": "image/png",
                                                                  "data": base64.b64encode(img).decode()}}]}}]}
    assert gemini.extract_image(data) == img


@pytest.mark.parametrize("data", [
    {"promptFeedback": {"blockReason": "SAFETY"}},
    {"candidates": []},
    {"candidates": [{"finishReason": "IMAGE_SAFETY"}]},
    {"candidates": [{"content": {"parts": [{"text": "I can't draw that"}]}, "finishReason": "NO_IMAGE"}]},
    {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "text/html", "data": "PGgxPg=="}}]}}]},
    {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": "@@not base64@@"}}]}}]},
    [],
    "x",
])
def test_extract_image_failures(data):
    with pytest.raises(EngineError) as ei:
        gemini.extract_image(data)
    assert ei.value.code == "invalid_provider_response"


def test_extract_image_oversize_refused(monkeypatch):
    monkeypatch.setattr(gemini, "MAX_IMAGE_BYTES", 1000)
    data = json.loads(gemini_body(png_bytes(400, 400, (1, 2, 3)) + b"\x00" * 2000))
    with pytest.raises(EngineError):
        gemini.extract_image(data)


# ---- client ------------------------------------------------------------------------------------------
def test_generate_request_shape_auth_and_settlement():
    spend = FakeSpend()
    img = png_bytes()
    c, t = image_client(ok(img), spend)
    assert c.generate("a prompt") == img
    (req,) = t.requests
    assert req.method == "POST"
    assert req.url == f"{API_PREFIX}{gemini.DEFAULT_IMAGE_MODEL}:generateContent"
    assert FAKE_KEY not in req.url and "key=" not in req.url
    assert req.headers["x-goog-api-key"] == FAKE_KEY
    assert not any(k.lower() == "authorization" for k in req.headers)
    body = json.loads(req.body)
    assert body["generationConfig"]["responseModalities"] == ["IMAGE"]
    assert body["generationConfig"]["imageConfig"] == {"aspectRatio": "9:16", "imageSize": "1K"}
    assert body["contents"][0]["parts"][0]["text"] == "a prompt"
    assert FAKE_KEY.encode() not in req.body
    assert len(spend.authorized) == 1 and spend.authorized[0]["paid"] is True
    assert spend.authorized[0]["provider"] == "gemini" and spend.authorized[0]["capability"] == "image"
    assert spend.authorized[0]["cost"] > 0
    (rec,) = spend.recorded
    assert rec.paid and rec.model == gemini.DEFAULT_IMAGE_MODEL
    assert rec.units["image_tokens"] == 1120
    assert rec.estimated_cost_usd == pytest.approx((180 * 0.25 + 1120 * 30.0) / 1e6, abs=2e-6)


def test_no_spend_guard_no_request():
    t = FakeTransport(ok())
    with pytest.raises(EngineError):
        gemini.build_client(engine_settings(), None, t, resolver=resolver)  # type: ignore[arg-type]
    assert t.requests == []


def test_denied_authorization_sends_nothing():
    spend = FakeSpend(deny_after=0)
    c, t = image_client(ok(), spend)
    with pytest.raises(EngineError) as ei:
        c.generate("p")
    assert ei.value.code == "spend_limit" and t.requests == []


def test_timeout_settles_pessimistically_and_does_not_retry():
    def boom(req, n):
        raise httpcore.ReadTimeout("slow")
    spend = FakeSpend()
    c, t = image_client(boom, spend, http_max_retries=3)
    with pytest.raises(EngineError) as ei:
        c.generate("p")
    assert ei.value.code == "provider_timeout"
    assert len(t.requests) == 1 and len(spend.authorized) == 1
    assert spend.recorded[0].estimated_cost_usd == spend.authorized[0]["cost"] > 0


@pytest.mark.parametrize(("status", "settled_at_reservation"), [(400, False), (503, True)])
def test_http_error_settles_without_retry(status, settled_at_reservation):
    # a 4xx refusal generated nothing -> 0; a 5xx server error may follow generation -> reservation (F-032)
    spend = FakeSpend()
    c, t = image_client(lambda req, n: (status, {"Content-Type": "application/json"}, b"{}"), spend,
                        http_max_retries=3)
    with pytest.raises(EngineError):
        c.generate("p")
    assert len(t.requests) == 1
    reserved = spend.authorized[0]["cost"]
    assert reserved > 0
    assert spend.recorded[0].estimated_cost_usd == (reserved if settled_at_reservation else 0.0)
    assert spend.recorded[0].units == {"failed_requests": 1.0}


def test_oversize_response_rejected(monkeypatch):
    monkeypatch.setattr(gemini, "MAX_RESPONSE_BYTES", 10_000)
    spend = FakeSpend()
    c, _t = image_client(ok(png_bytes(600, 600, (5, 6, 7)) + bytes(range(256)) * 100), spend)
    with pytest.raises(EngineError) as ei:
        c.generate("p")
    assert ei.value.code == "invalid_provider_response"
    assert spend.recorded[0].estimated_cost_usd == spend.authorized[0]["cost"]  # incomplete -> pessimistic


def test_redirect_refused():
    c, t = image_client(lambda req, n: (302, {"Location": "https://evil.example/x"}, b""))
    with pytest.raises(EngineError):
        c.generate("p")
    assert len(t.requests) == 1


def test_key_never_in_errors_or_logs(caplog):
    caplog.set_level(logging.DEBUG)
    c, _ = image_client(lambda req, n: (401, {"Content-Type": "application/json"},
                                        json.dumps({"error": {"message": "bad key"}}).encode()))
    with pytest.raises(EngineError) as ei:
        c.generate("p")
    exc = ei.value
    for text in (str(exc), exc.message, exc.detail or "", repr(exc), caplog.text):
        assert FAKE_KEY not in text
    assert FAKE_KEY not in repr(c.__dict__) and FAKE_KEY not in str(c.__dict__)


# ---- capabilities -------------------------------------------------------------------------------------
def _image_caps(s):
    return {c.provider: c for c in get_engine(s).capabilities() if c.capability == Capability.IMAGE}


def test_capabilities_truthful():
    live = _image_caps(engine_settings())["gemini"]
    assert live.mode == ProviderMode.LIVE and live.available and live.paid
    assert gemini.DEFAULT_IMAGE_MODEL in (live.reason or "")
    assert FAKE_KEY not in live.model_dump_json()
    assert _image_caps(engine_settings())["local-procedural"].mode == ProviderMode.LOCAL
    off = {
        "local": _image_caps(engine_settings(image_provider="local"))["gemini"],
        "demo": _image_caps(engine_settings(demo_mode=True))["gemini"],
        "nokey": _image_caps(engine_settings(gemini_api_key="YOUR_GEMINI_API_KEY"))["gemini"],
        "zero": _image_caps(engine_settings(max_ai_images_per_video=0))["gemini"],
    }
    for c in off.values():
        assert not c.available and c.mode == ProviderMode.DISABLED and c.reason
    assert "key" in off["nokey"].reason.lower() and "demo" in off["demo"].reason.lower()


# ---- renderer integration ------------------------------------------------------------------------------
def _render(tmp_path, song, responder, *, spend="default", consent=True, n_scenes=4, total=6.0, **kw):
    s = engine_settings(**kw)
    eng = get_engine(s)
    t = FakeTransport(responder)
    eng.renderer.egress_transport = t
    eng.renderer.egress_resolver = resolver
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    req = make_request(song, out, concept=make_concept(n_scenes=n_scenes, total=total),
                       external_providers_consent=consent)
    sp = FakeSpend() if spend == "default" else spend
    res = eng.render(req, spend=sp)
    return res, t, sp


@requires_ffmpeg
def test_render_with_ai_images(tmp_path, song, caplog):
    caplog.set_level(logging.DEBUG)
    res, t, spend = _render(tmp_path, song, ok())
    assert [u.source for u in res.used_assets] == [AssetSource.AI_IMAGE] * 4
    assert all(u.provider == "gemini" and "Google Gemini" in u.license for u in res.used_assets)
    assert len(t.requests) == 4 == len(spend.authorized) == len(spend.recorded)
    assert res.video_path.is_file() and res.probe.video_codec == "h264" and res.probe.has_audio
    assert (res.probe.width, res.probe.height) == (540, 960)
    assert not list(res.video_path.parent.glob("work_*"))  # work dir (AI jpegs) cleaned
    assert all(FAKE_KEY not in r.url for r in t.requests)
    assert FAKE_KEY not in caplog.text and FAKE_KEY not in " ".join(res.warnings)


@requires_ffmpeg
def test_per_scene_failure_falls_back(tmp_path, song):
    good = gemini_body(png_bytes())
    blocked = json.dumps({"promptFeedback": {"blockReason": "SAFETY"}}).encode()

    def responder(req, n):
        prompt = json.loads(req.body)["contents"][0]["parts"][0]["text"]
        if "dreamy clouds" in prompt:
            return 200, {"Content-Type": "application/json"}, blocked
        if "summer beach" in prompt:
            return 500, {"Content-Type": "application/json"}, b"{}"
        return 200, {"Content-Type": "application/json"}, good

    res, _t, _ = _render(tmp_path, song, responder)
    srcs = [u.source for u in res.used_assets]
    assert srcs == [AssetSource.AI_IMAGE, AssetSource.LOCAL_PROCEDURAL, AssetSource.LOCAL_PROCEDURAL,
                    AssetSource.AI_IMAGE]
    assert any("Scene 2" in w for w in res.warnings) and any("Scene 3" in w for w in res.warnings)
    assert res.video_path.is_file()


@requires_ffmpeg
@pytest.mark.parametrize("payload", ["bomb", "html", "garbage_png"])
def test_bad_image_payload_falls_back(tmp_path, song, payload):
    if payload == "bomb":
        body = gemini_body(bomb_png())
    elif payload == "html":
        body = gemini_body(b"<html><script>alert(1)</script></html>", mime="image/png")
    else:
        body = gemini_body(b"\x89PNG\r\n\x1a\n" + b"\x00" * 200)
    res, t, _ = _render(tmp_path, song, lambda req, n: (200, {"Content-Type": "application/json"}, body), n_scenes=2)
    assert [u.source for u in res.used_assets] == [AssetSource.LOCAL_PROCEDURAL] * 2
    assert len(t.requests) == 2 and res.warnings


@requires_ffmpeg
def test_spend_limit_stops_further_attempts(tmp_path, song):
    spend = FakeSpend(deny_after=1)
    res, t, _ = _render(tmp_path, song, ok(), spend=spend, max_ai_images_per_video=6)
    assert len(t.requests) == 1  # only the authorized attempt reached the transport
    assert len(spend.authorized) == 1
    srcs = [u.source for u in res.used_assets]
    assert srcs.count(AssetSource.AI_IMAGE) == 1 and srcs.count(AssetSource.LOCAL_PROCEDURAL) == 3
    assert any("stopped" in w for w in res.warnings)


@requires_ffmpeg
def test_cap_on_images_per_video_reuses_generated(tmp_path, song):
    res, t, spend = _render(tmp_path, song, ok(), max_ai_images_per_video=2)
    assert len(t.requests) == 2 == len(spend.authorized)
    assert [u.source for u in res.used_assets] == [AssetSource.AI_IMAGE] * 4  # scenes 3-4 reuse (new crop/motion)


@requires_ffmpeg
def test_identical_prompts_are_bought_once(tmp_path, song):
    s = engine_settings()
    eng = get_engine(s)
    t = FakeTransport(ok())
    eng.renderer.egress_transport, eng.renderer.egress_resolver = t, resolver
    concept = make_concept(n_scenes=3, total=6.0)
    scenes = [sc.model_copy(update={"visual_prompt": "same prompt"}) for sc in concept.scenes]
    concept = concept.model_copy(update={"scenes": scenes})
    out = tmp_path / "o"
    out.mkdir()
    res = eng.render(make_request(song, out, concept=concept, external_providers_consent=True), spend=FakeSpend())
    assert len(t.requests) == 1
    assert [u.source for u in res.used_assets] == [AssetSource.AI_IMAGE] * 3


@requires_ffmpeg
@pytest.mark.parametrize("case", ["no_consent", "no_guard", "demo_mode", "local_provider", "no_key"])
def test_no_http_without_all_conditions(tmp_path, song, case):
    kw: dict = {}
    if case == "no_consent":
        kw["consent"] = False
    if case == "no_guard":
        kw["spend"] = None
    if case == "demo_mode":
        kw["demo_mode"] = True
    if case == "local_provider":
        kw["image_provider"] = "local"
    if case == "no_key":
        kw["gemini_api_key"] = "REPLACE_ME_WITH_A_REAL_GEMINI_KEY"
    res, t, spend = _render(tmp_path, song, ok(), n_scenes=2, **kw)
    assert t.requests == []
    if spend is not None:
        assert spend.authorized == []
    assert [u.source for u in res.used_assets] == [AssetSource.LOCAL_PROCEDURAL] * 2
