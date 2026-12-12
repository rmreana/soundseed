"""F-002 / F-012 / F-022 / F-023(API) / spec §24: startup refusal, loopback-only edge, Host, Origin,
mutation header, content types, body caps, CORS and security headers."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from app.config import StartupError, validate_startup
from app.main import create_app
from fastapi.testclient import TestClient

from .conftest import API, FAKE_KEY, H, assert_envelope, create_campaign, make_settings

REPO = Path(__file__).resolve().parents[4]
SEC_HEADERS = {
    "x-content-type-options": "nosniff", "x-frame-options": "DENY", "referrer-policy": "no-referrer",
    "cross-origin-resource-policy": "same-site",
}


# ---- startup refusal (F-002) -------------------------------------------------------------------
@pytest.mark.parametrize("override", [
    {"app_host": "0.0.0.0"}, {"app_host": "::"}, {"app_host": "192.168.1.5"}, {"app_host": "localhost.evil.com"},
    {"app_env": "production"},
    {"allowed_origins": "*"}, {"allowed_origins": "null"}, {"allowed_origins": "http://evil.example:3000"},
    {"allowed_origins": "http://127.0.0.1:3000/path"}, {"allowed_origins": ""},
    {"database_url": "postgresql://x/y"}, {"database_url": "sqlite:///:memory:"},
])
def test_unsafe_configuration_refuses_to_start(tmp_path, override):
    s = make_settings(tmp_path, **override)
    with pytest.raises(StartupError):
        validate_startup(s)
    with pytest.raises(StartupError):
        create_app(s)


def test_storage_inside_web_dir_refused(tmp_path):
    s = make_settings(tmp_path, storage_path=str(REPO / "apps" / "web" / "public" / "x"))
    with pytest.raises(StartupError):
        validate_startup(s)


def test_launcher_refuses_non_loopback_host_before_binding(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    env.update(APP_HOST="0.0.0.0", APP_PORT="8019", DATABASE_URL=f"sqlite:///{tmp_path}/j.db",
               STORAGE_PATH=str(tmp_path / "s"), PYTHONPATH=f"{REPO}/apps/api:{REPO}/packages/contracts")
    p = subprocess.run([sys.executable, "-m", "app"], cwd=REPO, env=env, capture_output=True, text=True, timeout=60, check=False)
    assert p.returncode == 2
    assert "refusing to start" in p.stderr


# ---- edge guard: real client / server address (F-002) ------------------------------------------
@pytest.fixture
def dev_app(tmp_path):
    """APP_ENV=development so the TestClient pseudo-client is NOT whitelisted."""
    app = create_app(make_settings(tmp_path, app_env="development"))
    return app


@pytest.mark.parametrize("peer", ["192.168.1.5", "10.0.0.2", "8.8.8.8", "::ffff:192.168.1.5", "fe80::1"])
def test_non_loopback_client_rejected(dev_app, peer):
    with TestClient(dev_app, base_url="http://127.0.0.1:8000", client=(peer, 40000)) as c:
        r = c.get(f"{API}/health")
        assert_envelope(r, 403, "forbidden")
        r = c.get(f"{API}/campaigns", headers={"X-Forwarded-For": "127.0.0.1"})
        assert_envelope(r, 403, "forbidden")


def test_loopback_client_ok_and_xff_ignored(dev_app):
    with TestClient(dev_app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 40000)) as c:
        assert c.get(f"{API}/health").status_code == 200
        assert c.get(f"{API}/health", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 200


def test_non_loopback_server_socket_rejected(dev_app):
    with TestClient(dev_app, base_url="http://192.168.1.5:8000", client=("127.0.0.1", 40000)) as c:
        r = c.get(f"{API}/health", headers={"Host": "127.0.0.1:8000"})
        assert_envelope(r, 403, "forbidden")


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.nip.io:8000", "localhost.evil.com", "0.0.0.0:8000",
                                  "127.0.0.2:8000", "[::2]:8000"])
def test_dns_rebinding_host_rejected(dev_app, host):
    with TestClient(dev_app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 40000)) as c:
        assert_envelope(c.get(f"{API}/health", headers={"Host": host}), 400, "bad_request")


def test_websocket_scope_closed(dev_app):
    with (
        TestClient(dev_app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 40000)) as c,
        pytest.raises(Exception),  # noqa: B017 - any close/disconnect is acceptable
        c.websocket_connect(f"{API}/health"),
    ):
        pass


# ---- mutation guard (F-012) ----------------------------------------------------------------------
def test_mutations_need_client_header_and_allowed_origin(client):
    body = {"song_title": "a", "artist_name": "b"}
    assert_envelope(client.post(f"{API}/campaigns", json=body), 403, "forbidden_client")
    assert_envelope(client.post(f"{API}/campaigns", json=body, headers={"X-Soundseed-Client": "WEB"}), 403,
                    "forbidden_client")
    for origin in ("https://evil.example", "null", "http://127.0.0.1:3001", "http://localhost:3000.evil.com"):
        assert_envelope(client.post(f"{API}/campaigns", json=body, headers={**H, "Origin": origin}), 403,
                        "forbidden_origin")
    assert client.get(f"{API}/campaigns").json()["items"] == []  # nothing was created
    r = client.post(f"{API}/campaigns", json=body, headers={**H, "Origin": "http://127.0.0.1:3000"})
    assert r.status_code == 201


@pytest.mark.parametrize("method", ["patch", "delete"])
def test_other_mutating_methods_guarded(client, method):
    cid = create_campaign(client)["id"]
    kw = {"json": {"genre": "x"}} if method == "patch" else {}
    r = getattr(client, method)(f"{API}/campaigns/{cid}", **kw)
    assert_envelope(r, 403, "forbidden_client")
    assert client.get(f"{API}/campaigns/{cid}").status_code == 200


@pytest.mark.parametrize("ctype", ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x"])
def test_json_routes_reject_simple_request_content_types(client, ctype):
    r = client.post(f"{API}/campaigns", content=b'{"song_title":"a","artist_name":"b"}',
                    headers={**H, "Content-Type": ctype})
    assert_envelope(r, 415, "unsupported_media_type")


def test_json_body_cap(client):
    big = b'{"song_title":"' + b"a" * 200_000 + b'","artist_name":"b"}'
    assert_envelope(client.post(f"{API}/campaigns", content=big, headers={**H, "Content-Type": "application/json"}),
                    413, "payload_too_large")


def test_cors_preflight(client):
    pre = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-soundseed-client,content-type"}
    bad = client.options(f"{API}/campaigns", headers={"Origin": "https://evil.example", **pre})
    assert "access-control-allow-origin" not in bad.headers
    good = client.options(f"{API}/campaigns", headers={"Origin": "http://127.0.0.1:3000", **pre})
    assert good.status_code == 200
    assert good.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"
    assert "access-control-allow-credentials" not in good.headers
    r = client.get(f"{API}/campaigns", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


# ---- headers, errors, docs (F-015 / F-022) -------------------------------------------------------
@pytest.mark.parametrize("path", ["/health", "/capabilities", "/campaigns", "/campaigns/" + "0" * 32, "/nope",
                                  "/campaigns/../../etc/passwd"])
def test_security_headers_everywhere(client, path):
    r = client.get(API + path, follow_redirects=False)
    for k, v in SEC_HEADERS.items():
        assert r.headers.get(k) == v, (path, k)
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert "server" not in r.headers


def test_docs_ui_disabled_openapi_kept(client):
    assert client.get(f"{API}/docs").status_code == 404
    assert client.get(f"{API}/redoc").status_code == 404
    assert client.get(f"{API}/openapi.json").status_code == 200


@pytest.mark.parametrize("bad_id", ["ABCDEF", "0" * 31, "0" * 33, "x" * 500, "..%2f..%2fetc", "%00"])
def test_malformed_ids_are_404(client, bad_id):
    r = client.get(f"{API}/campaigns/{bad_id}", follow_redirects=False)
    assert r.status_code in (404, 307)
    if r.status_code == 404:
        assert_envelope(r, 404, "not_found")


@pytest.mark.parametrize("raw", [
    b'{"song_title":"a","artist_name":"b","is_admin":true}',
    b'{"song_title":"a","artist_name":"b","desired_video_count":NaN}',
    b'{"song_title":"a","artist_name":"b","desired_video_count":Infinity}',
    b'{"song_title":"' + b"a" * 5000 + b'","artist_name":"b"}',
    b'{"song_title":"a\\u0000","artist_name":"b"}',
    b'{"song_title":"a\\u202eb","artist_name":"b"}',
    b'{"song_title":',
])
def test_validation_errors_do_not_echo_input(client, raw):
    r = client.post(f"{API}/campaigns", content=raw, headers={**H, "Content-Type": "application/json"})
    assert_envelope(r, 422, "validation_error")
    for d in r.json()["error"]["details"]:
        assert set(d) == {"loc", "msg", "type"}
    assert "aaaaaaaaaa" not in r.text


def test_health_and_capabilities_never_expose_secrets(tmp_path):
    s = make_settings(tmp_path, demo_mode=False, llm_provider="anthropic", anthropic_api_key=FAKE_KEY,
                      stock_provider="pexels", pexels_api_key=FAKE_KEY.replace("ant", "pex"))
    with TestClient(create_app(s)) as c:
        for path in ("/health", "/capabilities", "/openapi.json", "/formats"):
            text = c.get(API + path).text
            assert FAKE_KEY not in text and "FAKEgateb" not in text
            for leak in (str(tmp_path), "sqlite", "storage_path", "api_key"):
                assert leak not in text, (path, leak)
        caps = c.get(f"{API}/capabilities").json()
        assert caps["paid_generation_enabled"] is False
