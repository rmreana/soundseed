"""HTTP guards: client/host/origin/header checks, content types, body caps, error envelope."""
from __future__ import annotations

from app.main import create_app
from fastapi import APIRouter
from fastapi.testclient import TestClient

from .conftest import (
    AUDIO,
    PNG,
    H,
    create_campaign,
    make_engines,
    make_settings,
    upload_track,
)

SEC_HEADERS = ("x-content-type-options", "x-frame-options", "referrer-policy", "cross-origin-resource-policy",
               "content-security-policy", "permissions-policy")


def _assert_envelope(r, status, code):
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == code
    assert body["error"]["request_id"]
    assert "Traceback" not in r.text and "/Users/" not in r.text


def test_mutation_requires_client_header(client):
    r = client.post("/api/v1/campaigns", json={"song_title": "a", "artist_name": "b"})
    _assert_envelope(r, 403, "forbidden_client")
    assert client.get("/api/v1/campaigns").json()["items"] == []  # no side effect


def test_bad_and_null_origin_rejected(client):
    for origin in ("https://evil.example", "null", "http://127.0.0.1:3001"):
        r = client.post("/api/v1/campaigns", json={"song_title": "a", "artist_name": "b"},
                        headers={**H, "Origin": origin})
        _assert_envelope(r, 403, "forbidden_origin")
    r = client.post("/api/v1/campaigns", json={"song_title": "a", "artist_name": "b"},
                    headers={**H, "Origin": "http://127.0.0.1:3000"})
    assert r.status_code == 201
    assert r.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"
    assert "access-control-allow-credentials" not in r.headers


def test_cors_preflight(client):
    ok = client.options("/api/v1/campaigns", headers={
        "Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,x-soundseed-client"})
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    bad = client.options("/api/v1/campaigns", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in bad.headers


def test_bad_host_rejected(client):
    r = client.get("/api/v1/health", headers={"Host": "evil.example"})
    _assert_envelope(r, 400, "bad_request")
    assert client.get("/api/v1/health", headers={"Host": "127.0.0.1:8000"}).status_code == 200
    assert client.get("/api/v1/health", headers={"Host": "localhost"}).status_code == 200


def test_non_loopback_client_rejected(settings, engines):
    app = create_app(settings, engines)
    with TestClient(app, client=("192.168.1.5", 1234)) as c:
        _assert_envelope(c.get("/api/v1/health"), 403, "forbidden")
    with TestClient(app, client=("127.0.0.1", 1234)) as c:
        assert c.get("/api/v1/health").status_code == 200


def test_wrong_content_type_415(client):
    r = client.post("/api/v1/campaigns", content=b"song_title=a", headers={**H, "Content-Type": "text/plain"})
    _assert_envelope(r, 415, "unsupported_media_type")
    c = create_campaign(client)
    r = client.post(f"/api/v1/campaigns/{c['id']}/track", content=AUDIO,
                    headers={**H, "Content-Type": "application/octet-stream"})
    _assert_envelope(r, 415, "unsupported_media_type")


def test_unknown_fields_422_with_clean_details(client):
    r = client.post("/api/v1/campaigns", json={"song_title": "a", "artist_name": "b", "evil": "<script>"}, headers=H)
    _assert_envelope(r, 422, "validation_error")
    for d in r.json()["error"]["details"]:
        assert set(d) == {"loc", "msg", "type"}
    assert "<script>" not in r.text


def test_control_chars_rejected(client):
    r = client.post("/api/v1/campaigns", json={"song_title": "a\u202eb", "artist_name": "b"}, headers=H)
    assert r.status_code == 422


def test_json_body_cap_413(client):
    big = {"song_title": "a", "artist_name": "b", "lyrics": "x" * 70_000}
    _assert_envelope(client.post("/api/v1/campaigns", json=big, headers=H), 413, "payload_too_large")


def test_malformed_and_unknown_ids_404(client):
    for path in ("/api/v1/campaigns/../../etc", "/api/v1/campaigns/NOTHEX", "/api/v1/videos/" + "z" * 32,
                 "/api/v1/campaigns/" + "a" * 32, "/api/v1/jobs/123", "/api/v1/assets/%2e%2e/content"):
        r = client.get(path)
        assert r.status_code == 404, path
        assert r.json()["error"]["code"] == "not_found"


def test_unknown_route_and_method(client):
    _assert_envelope(client.get("/api/v1/nope"), 404, "not_found")
    _assert_envelope(client.put("/api/v1/health", headers=H), 405, "method_not_allowed")


def test_oversize_upload_413_and_no_file_left(client):
    c = create_campaign(client)
    root = client.rt.storage.root
    before = sorted(p for p in root.rglob("*") if p.is_file())
    big = AUDIO + b"\x00" * (1024 * 1024 + 10)  # > MAX_UPLOAD_SIZE_MB=1
    r = upload_track(client, c["id"], data=big)
    _assert_envelope(r, 413, "payload_too_large")
    assert sorted(p for p in root.rglob("*") if p.is_file()) == before
    assert list((root / "_tmp").iterdir()) == []


def test_upload_content_length_precheck(client):
    c = create_campaign(client)
    r = client.post(f"/api/v1/campaigns/{c['id']}/track", content=b"x",
                    headers={**H, "Content-Type": "multipart/form-data; boundary=abc",
                             "Content-Length": str(50 * 1024 * 1024)})
    _assert_envelope(r, 413, "payload_too_large")


def test_upload_requires_single_file_part(client):
    c = create_campaign(client)
    r = client.post(f"/api/v1/campaigns/{c['id']}/track",
                    files=[("file", ("a.mp3", AUDIO, "audio/mpeg")), ("file", ("b.mp3", AUDIO, "audio/mpeg"))],
                    headers=H)
    _assert_envelope(r, 400, "bad_request")
    r = client.post(f"/api/v1/campaigns/{c['id']}/track", files={"other": ("a.mp3", AUDIO, "audio/mpeg")},
                    headers=H)
    _assert_envelope(r, 400, "bad_request")
    assert list((client.rt.storage.root / "_tmp").iterdir()) == []


def test_invalid_audio_rejected_by_content(client):
    c = create_campaign(client)
    r = upload_track(client, c["id"], data=b"#EXTM3U\nfile:///etc/passwd\n", name="evil.mp3")
    _assert_envelope(r, 422, "unsupported_media")
    assert client.get(f"/api/v1/campaigns/{c['id']}").json()["has_track"] is False


def test_traversal_filenames_are_inert(client):
    c = create_campaign(client)
    for name in ("../../../../etc/passwd", "..\\..\\win.ini", "a\x00b.mp3", "\u202eevil.mp3", "x" * 500):
        r = upload_track(client, c["id"], name=name)
        assert r.status_code == 201, r.text
        shown = r.json()["original_filename"]
        assert "/" not in shown and "\\" not in shown and "\x00" not in shown and "\u202e" not in shown
        assert len(shown) <= 120
    root = client.rt.storage.root
    for p in root.rglob("*"):
        assert p.resolve().is_relative_to(root)
        assert "passwd" not in p.name and "evil" not in p.name


def test_unhandled_exception_returns_500_envelope(settings, engines):
    app = create_app(settings, engines)
    boom = APIRouter()

    @boom.get("/api/v1/_boom")
    def _boom():
        raise RuntimeError("secret path /Users/x api_key=sk-ant-abcdefghijklmnop")

    app.include_router(boom)
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/api/v1/_boom")
        _assert_envelope(r, 500, "internal_error")
        assert "sk-ant" not in r.text and "secret path" not in r.text
        for h in SEC_HEADERS:
            assert h in r.headers


def test_security_headers_everywhere(client):
    for r in (client.get("/api/v1/health"), client.get("/api/v1/nope"),
              client.post("/api/v1/campaigns", json={})):
        for h in SEC_HEADERS:
            assert h in r.headers, (h, r.request.url)
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["x-request-id"]


def test_rate_limit_429(tmp_path):
    s = make_settings(tmp_path, rate_limit_burst=3, rate_limit_per_minute=1)
    with TestClient(create_app(s, make_engines())) as c:
        codes = [c.post("/api/v1/campaigns", json={"song_title": "a", "artist_name": "b"}, headers=H).status_code
                 for _ in range(5)]
        assert codes[:3] == [201, 201, 201]
        assert codes[3] == 429
        r = c.post("/api/v1/campaigns", json={"song_title": "a", "artist_name": "b"}, headers=H)
        assert r.json()["error"]["code"] == "rate_limited" and int(r.headers["retry-after"]) >= 1
        assert c.get("/api/v1/campaigns").status_code == 200  # reads are not limited


def test_media_responses_fixed_type_and_nosniff(client):
    c = create_campaign(client)
    upload_track(client, c["id"], name="evil.html")
    r = client.get(f"/api/v1/campaigns/{c['id']}/track/audio")
    assert r.headers["content-type"] == "audio/wav"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_cors_on_media_get_routes(client):
    """Frontend loads media with crossOrigin=anonymous (CORS mode): media GETs need ACAO + exposed headers."""
    from .conftest import ready_campaign, wait_idle

    c = ready_campaign(client)
    cid = c["id"]
    asset = client.post(f"/api/v1/campaigns/{cid}/assets", files={"file": ("p.png", PNG, "image/png")},
                        headers=H).json()
    client.post(f"/api/v1/campaigns/{cid}/videos", json={}, headers=H)
    wait_idle(client, cid)
    v = client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"][0]
    origin = "http://127.0.0.1:3000"
    for url in (f"/api/v1/campaigns/{cid}/track/audio", asset["content_url"], v["stream_url"], v["thumbnail_url"],
                v["download_url"]):
        r = client.get(url, headers={"Origin": origin, "Range": "bytes=0-3"})
        assert r.status_code == 206, url
        assert r.headers["access-control-allow-origin"] == origin
        exposed = {h.strip().lower() for h in r.headers["access-control-expose-headers"].split(",")}
        assert {"content-range", "accept-ranges", "content-length", "content-disposition"} <= exposed
        assert "access-control-allow-credentials" not in r.headers
        bad = client.get(url, headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in bad.headers
    pre = client.options(v["stream_url"], headers={"Origin": origin, "Access-Control-Request-Method": "GET",
                                                   "Access-Control-Request-Headers": "range"})
    assert pre.status_code == 200 and "range" in pre.headers["access-control-allow-headers"].lower()
