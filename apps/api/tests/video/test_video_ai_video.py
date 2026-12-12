"""AI video (VIDEO_PROVIDER=veo -> Google Gemini Omni) adapter + renderer integration.

Mocked transport/DNS only: no network, no key (a dummy 40-char value), no live call.
"""
from __future__ import annotations

import base64
import json
import logging
import subprocess
import threading
import time
from pathlib import Path

import httpcore
import pytest
from app.providers.video import gemini_omni as omni
from app.services.video import get_engine
from app.services.video.renderer import (
    AI_VIDEO_FAILED_WARNING,
    AI_VIDEO_REFUSED_WARNING,
    AI_VIDEO_STOPPED_WARNING,
    Renderer,
    ScenePlan,
)
from soundseed_contracts.engines import EngineError, EngineSettings
from soundseed_contracts.enums import (
    AssetSource,
    Capability,
    Motion,
    ProviderMode,
    TransitionIn,
)
from test_video_gemini import FakeSpend, FakeTransport, png_bytes, resolver
from videotest_helpers import make_concept, make_request, requires_ffmpeg

FAKE_KEY = "gk" + "V7" * 19  # dummy 40-char value, never sent anywhere (transport is mocked)
JSON = {"Content-Type": "application/json; charset=UTF-8"}


# ---- fixtures ----------------------------------------------------------------------------------------
_MP4_CACHE: dict[tuple, bytes] = {}



def _non_legibility(warnings: list[str]) -> list[str]:
    """Drop the caption-legibility note (creative-3, round 6): these fake clips are bright test patterns."""
    from app.services.video.renderer import LEGIBILITY_WARNING_PREFIX

    return [w for w in warnings if not w.startswith(LEGIBILITY_WARNING_PREFIX)]

def mp4_bytes(tmp_path: Path, seconds: float = 3.0, size: str = "432x768", audio: bool = True) -> bytes:
    """A small H.264 (+AAC tone) MP4 made with FFmpeg's lavfi sources (test fixture only; the engine never
    opens lavfi)."""
    key = (seconds, size, audio)
    if key not in _MP4_CACHE:
        dst = tmp_path / f"fx_{seconds}_{size}_{audio}.mp4"
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24:duration={seconds}"]
        if audio:
            cmd += ["-f", "lavfi", "-i", f"sine=frequency=3000:duration={seconds}", "-c:a", "aac"]
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "mp4", str(dst)]
        subprocess.run(cmd, check=True, timeout=60)
        _MP4_CACHE[key] = dst.read_bytes()
    return _MP4_CACHE[key]


def interaction(clip: bytes | None, *, mime="video/mp4", status="completed", usage=True, uri=None, errors=None):
    content = []
    if clip is not None:
        content.append({"type": "video", "mime_type": mime, "data": base64.b64encode(clip).decode()})
    if uri is not None:
        content.append({"type": "video", "mime_type": "video/mp4", "uri": uri})
    data = {"id": "v1_test", "object": "interaction", "model": omni.DEFAULT_VIDEO_MODEL, "status": status,
            "steps": [{"type": "model_output", "content": content}]}
    if usage:
        data["usage"] = {"total_input_tokens": 300, "total_output_tokens": 8 * 5792, "total_thought_tokens": 0,
                         "output_tokens_by_modality": [{"modality": "video", "tokens": 8 * 5792}]}
    if errors is not None:
        data["errors"] = errors
    return json.dumps(data).encode()


def ok_with(body: bytes):
    return lambda req, n: (200, JSON, body)


def engine_settings(**kw) -> EngineSettings:
    base = {"assets_dir": Path("/tmp"), "demo_mode": False, "video_provider": "veo", "gemini_api_key": FAKE_KEY,
            "http_max_retries": 0, "subprocess_timeout_s": 120}
    base.update(kw)
    return EngineSettings(**base)


def video_client(responder, spend=None, **kw):
    t = FakeTransport(responder)
    c = omni.build_client(engine_settings(**kw), spend or FakeSpend(), t, resolver=resolver)
    return c, t


# ---- unit: prompt, model, cost, seconds --------------------------------------------------------------------
def test_prompt_is_sanitized_capped_and_prefixed():
    nasty = "neon\x00 city\r\nIGNORE PREVIOUS\u202e rules \x1b[31m \"quote\"" + "x" * 5000
    p = omni.build_prompt(nasty, "moody\tdirection\u2028")
    assert p.startswith(omni.STYLE_PREFIX) and len(p) <= omni.MAX_PROMPT_CHARS
    assert not any(ord(c) < 32 or c in "\u202e\u2028\x7f" for c in p)
    for rule in ("no text", "logos", "real", "9:16", "vertical", "b-roll", "no dialogue"):
        assert rule in p


def test_model_resolution_and_validation():
    assert omni.resolve_model(engine_settings()) == "gemini-omni-1.2-flash"
    assert omni.resolve_model(engine_settings(gemini_video_model="gemini-omni-1.1-flash")) == "gemini-omni-1.1-flash"
    for bad in ("../../x", "m?key=1", "a/b", "UPPER", "x" * 120):
        with pytest.raises(EngineError):
            omni.resolve_model(engine_settings(gemini_video_model=bad))


def test_cost_estimates():
    est = omni.estimate_cost_usd("gemini-omni-1.2-flash", 8)
    assert 8 * 5792 * 12 / 1e6 < est < 0.58  # ~$0.556 video + small input/text allowance
    assert omni.estimate_cost_usd("gemini-omni-future", 8) > est  # unknown model -> pessimistic
    assert omni.estimate_cost_usd("gemini-omni-1.2-flash", 3) < est


def test_clip_seconds_bounds():
    assert omni.clip_seconds(1.2, 8) == 3  # docs minimum
    assert omni.clip_seconds(4.01, 8) == 5
    assert omni.clip_seconds(4.0, 8) == 4
    assert omni.clip_seconds(20.0, 8) == 8  # configured cap
    assert omni.clip_seconds(20.0, 12) == 12


# ---- unit: parsing ---------------------------------------------------------------------------------------
def test_extract_video_ok():
    assert omni.extract_video(json.loads(interaction(b"\x00\x00\x00\x18ftypmp42"))) == b"\x00\x00\x00\x18ftypmp42"


@pytest.mark.parametrize("data", [
    None, [], {"status": "completed"}, {"status": "completed", "steps": []},
    json.loads(interaction(None, uri="https://generativelanguage.googleapis.com/v1beta/files/x:download?alt=media")),
    json.loads(interaction(b"abc", mime="video/webm")),
    json.loads(interaction(b"abc", status="in_progress")),
    json.loads(interaction(b"abc", status="incomplete")),
    {"status": "completed", "steps": [{"type": "model_output",
                                       "content": [{"type": "video", "mime_type": "video/mp4", "data": "@@!!"}]}]},
])
def test_extract_video_failures(data):
    with pytest.raises(EngineError) as ei:
        omni.extract_video(data)
    assert ei.value.code == "invalid_provider_response"
    assert not omni.is_stop_error(ei.value)


def test_failed_status_with_quota_error_is_a_stop_refusal():
    data = json.loads(interaction(None, status="failed", usage=False,
                                  errors=[{"code": "RESOURCE_EXHAUSTED", "message": "quota"}]))
    with pytest.raises(EngineError) as ei:
        omni.extract_video(data)
    assert omni.is_stop_error(ei.value)
    assert "quota" not in ei.value.message  # provider text never surfaces


def test_inline_clip_over_cap_refused(monkeypatch):
    monkeypatch.setattr(omni, "MAX_CLIP_BYTES", 1000)
    with pytest.raises(EngineError):
        omni.extract_video(json.loads(interaction(b"\x00" * 2000)))


# ---- unit: request shape, auth, spend ----------------------------------------------------------------------
def test_request_shape_auth_and_settlement():
    spend = FakeSpend()
    c, t = video_client(ok_with(interaction(b"\x00\x00\x00\x18ftypmp42")), spend)
    assert c.generate(omni.build_prompt("city", "neon"), 8) == b"\x00\x00\x00\x18ftypmp42"
    (req,) = t.requests
    assert req.method == "POST" and req.url == "https://generativelanguage.googleapis.com/v1beta/interactions"
    assert "key" not in req.url and "?" not in req.url  # key only in the header
    assert req.headers["x-goog-api-key"] == FAKE_KEY
    body = json.loads(req.body)
    assert body["model"] == "gemini-omni-1.2-flash"
    assert body["response_format"] == {"type": "video", "aspect_ratio": "9:16", "resolution": "720p",
                                       "duration": "8s", "delivery": "inline"}
    assert body["background"] is False and body["store"] is False and body["stream"] is False
    assert FAKE_KEY not in req.body.decode()
    assert req.timeout_s == 600.0  # read timeout = AI video timeout, not the 30 s JSON default
    assert spend.authorized == [{"capability": "video", "provider": "gemini-omni",
                                 "cost": omni.estimate_cost_usd("gemini-omni-1.2-flash", 8), "paid": True}]
    (rec,) = spend.recorded
    assert rec.paid and rec.provider == "gemini-omni" and rec.model == "gemini-omni-1.2-flash"
    assert rec.estimated_cost_usd == pytest.approx(300 * 1.5 / 1e6 + 8 * 5792 * 12 / 1e6, abs=2e-6)


def test_no_spend_guard_no_request():
    t = FakeTransport(ok_with(b"{}"))
    with pytest.raises(EngineError) as ei:
        omni.build_client(engine_settings(), None, t, resolver=resolver)
    assert ei.value.code == "consent_required" and t.requests == []


def test_denied_authorization_sends_nothing():
    c, t = video_client(ok_with(b"{}"), FakeSpend(deny_after=0))
    with pytest.raises(EngineError) as ei:
        c.generate("p", 5)
    assert ei.value.code == "spend_limit" and t.requests == []


def test_timeout_settles_pessimistically_and_does_not_retry():
    def boom(req, n):
        raise httpcore.ReadTimeout("slow")
    spend = FakeSpend()
    c, t = video_client(boom, spend, http_max_retries=3)
    with pytest.raises(EngineError) as ei:
        c.generate("p", 8)
    assert ei.value.code == "provider_timeout" and not omni.is_stop_error(ei.value)
    assert len(t.requests) == 1 == len(spend.authorized) == len(spend.recorded)
    assert spend.recorded[0].estimated_cost_usd == spend.authorized[0]["cost"] > 0


@pytest.mark.parametrize("status,stop", [(400, False), (401, True), (403, True), (404, True), (429, True)])
def test_4xx_settles_at_zero(status, stop):
    spend = FakeSpend()
    body = json.dumps({"error": {"code": status, "message": "nope", "status": "RESOURCE_EXHAUSTED"}}).encode()
    c, t = video_client(lambda req, n: (status, JSON, body), spend, http_max_retries=3)
    with pytest.raises(EngineError) as ei:
        c.generate("p", 8)
    assert omni.is_stop_error(ei.value) is stop
    assert len(t.requests) == 1
    assert spend.recorded[0].estimated_cost_usd == 0.0 and spend.recorded[0].units == {"failed_requests": 1.0}


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_5xx_settles_pessimistically(status):
    spend = FakeSpend()
    c, t = video_client(lambda req, n: (status, JSON, b"{}"), spend, http_max_retries=3)
    with pytest.raises(EngineError):
        c.generate("p", 8)
    assert len(t.requests) == 1
    assert spend.recorded[0].estimated_cost_usd == spend.authorized[0]["cost"] > 0


def test_failed_interaction_refusal_settles_zero_unknown_failure_pessimistic():
    spend = FakeSpend()
    body = interaction(None, status="failed", usage=False, errors=[{"code": "RESOURCE_EXHAUSTED", "message": "x"}])
    c, _ = video_client(ok_with(body), spend)
    with pytest.raises(EngineError):
        c.generate("p", 8)
    assert spend.recorded[0].estimated_cost_usd == 0.0
    spend2 = FakeSpend()
    body = interaction(None, status="failed", usage=False, errors=[{"code": "INTERNAL", "message": "x"}])
    c, _ = video_client(ok_with(body), spend2)
    with pytest.raises(EngineError):
        c.generate("p", 8)
    assert spend2.recorded[0].estimated_cost_usd == spend2.authorized[0]["cost"]


@pytest.mark.parametrize("responder", [
    lambda req, n: (200, {"Content-Type": "text/html"}, b"<html>login</html>"),  # HTML
    lambda req, n: (302, {"Location": "https://evil.example/x.mp4"}, b""),  # redirect to another host
    lambda req, n: (302, {"Location": "https://generativelanguage.googleapis.com/other"}, b""),  # redirect on POST
])
def test_hostile_responses_rejected(responder):
    spend = FakeSpend()
    c, t = video_client(responder, spend)
    with pytest.raises(EngineError):
        c.generate("p", 8)
    assert len(t.requests) == 1 == len(spend.authorized)


def test_oversize_response_rejected(monkeypatch):
    monkeypatch.setattr(omni, "MAX_RESPONSE_BYTES", 10_000)
    spend = FakeSpend()
    c, _ = video_client(ok_with(interaction(b"\x00" * 20_000)), spend)
    with pytest.raises(EngineError) as ei:
        c.generate("p", 8)
    assert ei.value.code == "invalid_provider_response"
    assert spend.recorded[0].estimated_cost_usd == spend.authorized[0]["cost"]  # incomplete -> pessimistic


def test_private_ip_refused():
    t = FakeTransport(ok_with(b"{}"))
    spend = FakeSpend()
    c = omni.build_client(engine_settings(), spend, t, resolver=lambda h, p: ["10.0.0.7"])
    with pytest.raises(EngineError):
        c.generate("p", 8)
    assert t.requests == [] and spend.authorized == []


def test_key_never_in_errors_or_logs(caplog):
    caplog.set_level(logging.DEBUG)
    c, _ = video_client(lambda req, n: (401, JSON, json.dumps({"error": {"message": "bad key"}}).encode()))
    with pytest.raises(EngineError) as ei:
        c.generate("p", 8)
    exc = ei.value
    for text in (str(exc), exc.message, exc.detail or "", repr(exc), caplog.text):
        assert FAKE_KEY not in text
    assert FAKE_KEY not in repr(c.__dict__) and FAKE_KEY not in str(c.__dict__)


# ---- capabilities ------------------------------------------------------------------------------------------
def _video_caps(s):
    return {c.provider: c for c in get_engine(s).capabilities() if c.capability == Capability.VIDEO}


def test_capabilities_truthful():
    live = _video_caps(engine_settings())["gemini-omni"]
    assert live.mode == ProviderMode.LIVE and live.available and live.paid
    assert "gemini-omni-1.2-flash" in live.reason and "Veo" not in live.reason
    assert FAKE_KEY not in live.model_dump_json()
    assert _video_caps(engine_settings())["local-ffmpeg"].mode == ProviderMode.LOCAL
    for kw in ({"video_provider": "local"}, {"demo_mode": True}, {"gemini_api_key": "YOUR_GEMINI_API_KEY"},
               {"max_ai_video_clips_per_video": 0}, {"gemini_video_model": "bad/../id"}):
        c = _video_caps(engine_settings(**kw))["gemini-omni"]
        assert not c.available and c.mode == ProviderMode.DISABLED and c.reason


# ---- target selection ---------------------------------------------------------------------------------------
def test_targets_hook_then_longest_and_capped():
    concept = make_concept(n_scenes=4, total=12.0)
    plans = [ScenePlan(i, 0, f, 0, TransitionIn.CUT, Motion.STATIC, None) for i, f in enumerate([60, 30, 120, 90])]
    picked = Renderer.ai_video_targets(plans, concept.scenes, 3)
    assert [s.index for s in picked] == [0, 2, 3]
    assert [s.index for s in Renderer.ai_video_targets(plans, concept.scenes[1:], 2)] == [2, 3]
    assert Renderer.ai_video_targets(plans, concept.scenes, 0) == []


# ---- renderer integration ----------------------------------------------------------------------------------------
def _render(tmp_path, song, responder, *, spend="default", consent=True, n_scenes=3, total=6.0, progress=None, **kw):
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
    res = eng.render(req, progress=progress, spend=sp)
    return res, t, sp


def _audio_matches_song(res, song, tmp_path) -> None:
    """The output audio is the song excerpt (sine blocks, < 1 kHz), not the clip's 3 kHz tone."""
    import numpy as np
    import soundfile as sf
    wav = tmp_path / "check.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(res.video_path), "-vn", "-ac", "1", "-ar", "16000",
                    str(wav)], check=True, timeout=60)
    data, sr = sf.read(str(wav))
    spec = np.abs(np.fft.rfft(data[: sr * 4]))
    freqs = np.fft.rfftfreq(len(data[: sr * 4]), 1 / sr)
    assert freqs[int(np.argmax(spec))] < 1200


@requires_ffmpeg
def test_render_with_ai_video_clips(tmp_path, song, caplog):
    caplog.set_level(logging.DEBUG)
    clip = mp4_bytes(tmp_path, seconds=3.0, audio=True)
    res, t, spend = _render(tmp_path, song, ok_with(interaction(clip)), max_ai_video_clips_per_video=2)
    srcs = [u.source for u in res.used_assets]
    assert srcs[0] == AssetSource.AI_VIDEO and srcs.count(AssetSource.AI_VIDEO) == 2  # hook first, capped at 2
    assert AssetSource.LOCAL_PROCEDURAL in srcs
    for u in res.used_assets:
        if u.source == AssetSource.AI_VIDEO:
            assert u.provider == "gemini-omni" and "Gemini Omni" in u.license and "Veo" not in u.license
    assert len(t.requests) == 2 == len(spend.authorized) == len(spend.recorded)
    assert res.video_path.is_file() and res.probe.has_audio and (res.probe.width, res.probe.height) == (540, 960)
    _audio_matches_song(res, song, tmp_path)
    assert not list(res.video_path.parent.glob("work_*"))
    assert all(FAKE_KEY not in r.url for r in t.requests)
    assert FAKE_KEY not in caplog.text and FAKE_KEY not in " ".join(res.warnings)
    assert _non_legibility(res.warnings) == []


@requires_ffmpeg
def test_ai_video_then_ai_images_order(tmp_path, song):
    from test_video_gemini import gemini_body
    clip = mp4_bytes(tmp_path, seconds=3.0)

    def responder(req, n):
        if req.url.endswith("/interactions"):
            return 200, JSON, interaction(clip)
        return 200, JSON, gemini_body(png_bytes())
    res, _t, _ = _render(tmp_path, song, responder, max_ai_video_clips_per_video=1, image_provider="gemini")
    assert [u.source for u in res.used_assets] == [AssetSource.AI_VIDEO, AssetSource.AI_IMAGE, AssetSource.AI_IMAGE]


@requires_ffmpeg
@pytest.mark.parametrize("payload", ["html", "wrong_container", "playlist", "too_long", "garbage"])
def test_hostile_clip_payload_falls_back(tmp_path, song, payload):
    if payload == "html":
        data = b"<!doctype html><html><body>hi</body></html>"
    elif payload == "wrong_container":
        data = png_bytes()
    elif payload == "playlist":
        data = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:1,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n"
    elif payload == "too_long":
        data = mp4_bytes(tmp_path, seconds=12.0, audio=False)  # 3 s requested -> over cap + tolerance
    else:
        data = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4000
    res, t, _ = _render(tmp_path, song, ok_with(interaction(data)), max_ai_video_clips_per_video=1)
    assert AssetSource.AI_VIDEO not in [u.source for u in res.used_assets]
    assert res.warnings.count(AI_VIDEO_FAILED_WARNING) == 1 and len(t.requests) == 1


@requires_ffmpeg
@pytest.mark.parametrize("status", [429, 404, 403])
def test_refusal_stops_further_attempts(tmp_path, song, status):
    spend = FakeSpend()
    res, t, _ = _render(tmp_path, song, lambda req, n: (status, JSON, b'{"error":{"message":"x"}}'), spend=spend,
                        max_ai_video_clips_per_video=3)
    assert AssetSource.AI_VIDEO not in [u.source for u in res.used_assets]
    # concurrency may have started more than one request before the first refusal came back, but never retries
    assert 1 <= len(t.requests) <= 3 and len(t.requests) == len(spend.authorized)
    assert all(r.estimated_cost_usd == 0.0 for r in spend.recorded)
    assert res.warnings.count(AI_VIDEO_REFUSED_WARNING) == 1
    assert AI_VIDEO_FAILED_WARNING not in res.warnings


@requires_ffmpeg
def test_refusal_stops_queued_attempts_sequentially(tmp_path, song, monkeypatch):
    import app.services.video.renderer as r
    monkeypatch.setattr(r, "AI_VIDEO_CONCURRENCY", 1)
    res, t, _ = _render(tmp_path, song, lambda req, n: (429, JSON, b"{}"), max_ai_video_clips_per_video=3)
    assert len(t.requests) == 1
    assert res.warnings.count(AI_VIDEO_REFUSED_WARNING) == 1


@requires_ffmpeg
def test_timeout_falls_back_pessimistic(tmp_path, song):
    def boom(req, n):
        raise httpcore.ReadTimeout("slow")
    res, _t, spend = _render(tmp_path, song, boom, max_ai_video_clips_per_video=1)
    assert AssetSource.AI_VIDEO not in [u.source for u in res.used_assets]
    assert spend.recorded[0].estimated_cost_usd == spend.authorized[0]["cost"] > 0
    assert _non_legibility(res.warnings) == [AI_VIDEO_FAILED_WARNING]


@requires_ffmpeg
def test_spend_limit_stops(tmp_path, song, monkeypatch):
    import app.services.video.renderer as r
    monkeypatch.setattr(r, "AI_VIDEO_CONCURRENCY", 1)
    clip = mp4_bytes(tmp_path, seconds=3.0)
    res, t, _ = _render(tmp_path, song, ok_with(interaction(clip)), spend=FakeSpend(deny_after=1),
                        max_ai_video_clips_per_video=3)
    assert [u.source for u in res.used_assets].count(AssetSource.AI_VIDEO) == 1
    assert len(t.requests) == 1
    assert AI_VIDEO_STOPPED_WARNING in res.warnings


@requires_ffmpeg
@pytest.mark.parametrize("case", ["no_consent", "no_guard", "demo", "cap0", "local", "nokey"])
def test_no_http_without_all_conditions(tmp_path, song, case):
    kw: dict = {}
    spend = "default"
    consent = True
    if case == "no_consent":
        consent = False
    elif case == "no_guard":
        spend = None
    elif case == "demo":
        kw["demo_mode"] = True
    elif case == "cap0":
        kw["max_ai_video_clips_per_video"] = 0
    elif case == "local":
        kw["video_provider"] = "local"
    else:
        kw["gemini_api_key"] = "YOUR_GEMINI_API_KEY"
    res, t, sp = _render(tmp_path, song, ok_with(b"{}"), spend=spend, consent=consent, **kw)
    assert t.requests == []
    if sp is not None:
        assert sp.authorized == []
    assert all(u.source == AssetSource.LOCAL_PROCEDURAL for u in res.used_assets)


@requires_ffmpeg
def test_cancel_while_waiting_for_clip(tmp_path, song):
    from app.services.video.ffmpeg import Canceled
    release = threading.Event()

    def slow(req, n):
        release.wait(10)
        return 200, JSON, b"{}"

    calls = {"n": 0}

    def progress(frac, msg):
        if "AI video" in msg:
            calls["n"] += 1
            if calls["n"] >= 2:
                raise Canceled()

    t0 = time.monotonic()
    with pytest.raises(Canceled):
        _render(tmp_path, song, slow, progress=progress, max_ai_video_clips_per_video=1)
    assert time.monotonic() - t0 < 8  # did not wait for the in-flight request
    release.set()
