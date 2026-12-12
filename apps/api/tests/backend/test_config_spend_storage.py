"""Config fail-closed checks, SpendGuard, storage containment, engine loader, log redaction."""
from __future__ import annotations

import io
import logging
import os
import stat
import sys
import threading
import types
from pathlib import Path

import pytest
from app.config import StartupError, build_engine_settings, validate_startup
from app.main import create_app
from app.models import Campaign, init_db, make_engine, make_session_factory
from app.repositories import ensure_local_owner
from app.security.spend import DbSpendGuard
from app.services.engines import load_engines
from app.services.storage import LocalStorage, StorageError, StorageLimitExceeded
from app.utils.logging import setup_logging
from fastapi.testclient import TestClient
from soundseed_contracts.engines import EngineError
from soundseed_contracts.models import ProviderUsageRecord

from .conftest import H, create_campaign, make_engines, make_settings, upload_track

FAKE_KEY = "sk-ant-" + "Q" * 30  # obviously fake, long enough to count as "configured"


# ---- config ------------------------------------------------------------------------------------
@pytest.mark.parametrize("overrides", [
    {"app_host": "0.0.0.0"}, {"app_host": "192.168.1.10"}, {"app_host": "example.com"},
    {"app_env": "production"}, {"allowed_origins": "*"}, {"allowed_origins": "http://localhost:3000,*"},
    {"allowed_origins": "https://evil.example"}, {"allowed_origins": "http://192.168.0.2:3000"},
    {"allowed_origins": "http://localhost:3000/path"}, {"allowed_origins": ""},
    {"database_url": "postgresql://x/y"},
])
def test_unsafe_config_aborts_startup(tmp_path, overrides):
    s = make_settings(tmp_path, **overrides)
    with pytest.raises(StartupError):
        validate_startup(s)
    with pytest.raises(StartupError):
        create_app(s, make_engines())


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "127.0.0.2"])
def test_loopback_hosts_accepted(tmp_path, host):
    validate_startup(make_settings(tmp_path, app_host=host))


@pytest.mark.parametrize("value", ["YOUR_ANTHROPIC_API_KEY", "REPLACE_ME", "", "changeme", "short-key"])
def test_placeholder_keys_become_none(tmp_path, value):
    s = make_settings(tmp_path, anthropic_api_key=value, pexels_api_key=value)
    assert s.anthropic_api_key is None and s.pexels_api_key is None
    es = build_engine_settings(s)
    assert es.anthropic_api_key is None and es.pexels_api_key is None


def test_env_placeholders_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "YOUR_ANTHROPIC_API_KEY")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://127.0.0.1:3000")
    from app.config import Settings

    s = Settings(_env_file=None)
    assert s.anthropic_api_key is None
    assert s.allowed_origins == ["http://127.0.0.1:3000"]


def test_health_and_capabilities_contain_no_secrets(tmp_path):
    s = make_settings(tmp_path, anthropic_api_key=FAKE_KEY, pexels_api_key=FAKE_KEY, llm_provider="anthropic")
    with TestClient(create_app(s, make_engines())) as c:
        for path in ("/api/v1/health", "/api/v1/capabilities", "/api/v1/openapi.json"):
            text = c.get(path).text
            assert FAKE_KEY not in text and "QQQQQQQQ" not in text
            assert str(tmp_path) not in text


# ---- storage -----------------------------------------------------------------------------------
def test_storage_keys_and_containment(tmp_path):
    st = LocalStorage(tmp_path / "store")
    assert stat.S_IMODE(os.stat(st.root).st_mode) == 0o700
    cid = "a" * 32
    key = st.write_stream(io.BytesIO(b"hello"), cid, "track", "wav", max_bytes=10)
    assert key.startswith(f"{cid}/track/") and key.endswith(".wav")
    assert st.local_path(key).read_bytes() == b"hello"
    assert stat.S_IMODE(os.stat(st.local_path(key)).st_mode) == 0o600
    for bad in ("../etc/passwd", f"{cid}/track/../../x.wav", f"{cid}/evil/{'b' * 32}.wav",
                f"{cid}/track/{'b' * 32}.exe", "/etc/passwd", f"{cid}/track/{'b' * 32}.wav/../../x"):
        with pytest.raises(StorageError):
            st.local_path(bad)
    with pytest.raises(StorageError):
        st.write_stream(io.BytesIO(b"x"), "../x", "track", "wav", 10)
    with pytest.raises(StorageError):
        st.write_stream(io.BytesIO(b"x"), cid, "track", "html", 10)
    with pytest.raises(StorageLimitExceeded):
        st.write_stream(io.BytesIO(b"x" * 20), cid, "track", "wav", max_bytes=10)
    assert len(list((st.root / cid / "track").iterdir())) == 1  # partial file removed
    st.delete_prefix(cid)
    assert not (st.root / cid).exists()


def test_storage_rejects_symlink_escape(tmp_path):
    st = LocalStorage(tmp_path / "store")
    outside = tmp_path / "outside"
    outside.mkdir()
    cid = "c" * 32
    (st.root / cid).symlink_to(outside, target_is_directory=True)
    with pytest.raises(StorageError):
        st.local_path(f"{cid}/track/{'d' * 32}.wav")
    with st.temp_dir() as d:
        f = outside / "x.wav"
        f.write_bytes(b"x")
        with pytest.raises(StorageError):
            st.put_file(f, "e" * 32, "track", "wav")  # source outside the root
        assert d.is_dir()
    assert not d.exists()


def test_render_output_outside_dir_rejected(client):
    from .conftest import ready_campaign
    from .conftest import wait_job as wj

    c = ready_campaign(client)
    client.engines.video.escape_path = True
    concept = client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"][0]
    j = wj(client, client.post(f"/api/v1/concepts/{concept['id']}/render", json={}, headers=H).json()["id"])
    assert j["status"] == "FAILED" and j["error_code"] == "render_failed"


# ---- engine loader -----------------------------------------------------------------------------
@pytest.mark.parametrize("missing", ["music", "creative", "video"])
def test_load_engines_missing_required_is_startup_error(tmp_path, monkeypatch, missing):
    es = build_engine_settings(make_settings(tmp_path))
    monkeypatch.setitem(sys.modules, f"app.services.{missing}", None)  # -> ModuleNotFoundError
    with pytest.raises(StartupError):
        load_engines(es)


def test_load_engines_optional_evaluation(tmp_path, monkeypatch):
    es = build_engine_settings(make_settings(tmp_path))
    fakes = make_engines()
    for name, eng in (("music", fakes.music), ("creative", fakes.creative), ("video", fakes.video)):
        mod = types.ModuleType(f"app.services.{name}")
        mod.get_engine = lambda settings, e=eng: e
        monkeypatch.setitem(sys.modules, f"app.services.{name}", mod)
    monkeypatch.setitem(sys.modules, "app.services.evaluation", None)  # -> ModuleNotFoundError
    engines = load_engines(es)
    assert engines.evaluation is None and engines.music is fakes.music


def test_no_evaluation_engine_flow(tmp_path):
    from .conftest import ready_campaign, wait_idle

    with TestClient(create_app(make_settings(tmp_path), make_engines(evaluation=False))) as client:
        c = ready_campaign(client)
        for j in client.post(f"/api/v1/campaigns/{c['id']}/videos", json={}, headers=H).json()["items"]:
            pass
        wait_idle(client, c["id"])
        vids = client.get(f"/api/v1/campaigns/{c['id']}/videos").json()["items"]
        assert vids and all(v["evaluation"] is None and v["status"] == "READY" for v in vids)
        rep = client.get(f"/api/v1/campaigns/{c['id']}/report").json()["report"]
        assert rep["videos_ready"] == len(vids) and "not installed" in rep["diversity_explanation"]
        caps = client.get("/api/v1/capabilities").json()["providers"]
        assert any(p["capability"] == "evaluation" and not p["available"] for p in caps)


# ---- spend guard -------------------------------------------------------------------------------
def _guard_env(tmp_path, consent=True, **overrides):
    defaults = {"demo_mode": False, "llm_provider": "anthropic", "anthropic_api_key": FAKE_KEY,
                    "allow_paid_generation": True, "max_paid_generations_per_campaign": 3, "max_campaign_cost_usd": 1.0,
                    "max_total_cost_usd": 10.0}
    defaults.update(overrides)
    s = make_settings(tmp_path, **defaults)
    engine = make_engine(s.sqlite_path)
    init_db(engine)
    sf = make_session_factory(engine)
    with sf() as db:
        owner = ensure_local_owner(db)
        c = Campaign(owner_id=owner, song_title="s", artist_name="a", target_platforms=["TIKTOK"],
                     external_providers_consent=consent)
        db.add(c)
        db.commit()
        cid = c.id
    return s, sf, cid


def test_spend_guard_denies_by_default(tmp_path):
    s = make_settings(tmp_path)  # defaults: demo mode, no paid generation
    engine = make_engine(s.sqlite_path)
    init_db(engine)
    sf = make_session_factory(engine)
    with sf() as db:
        owner = ensure_local_owner(db)
        c = Campaign(owner_id=owner, song_title="s", artist_name="a", target_platforms=[],
                     external_providers_consent=True)
        db.add(c)
        db.commit()
    g = DbSpendGuard(sf, s, c.id)
    for paid in (True, False):
        with pytest.raises(EngineError) as ei:
            g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.01, paid=paid)
        assert ei.value.code == "spend_limit"


def test_spend_guard_requires_live_consent(tmp_path):
    s, sf, cid = _guard_env(tmp_path, consent=False)
    g = DbSpendGuard(sf, s, cid)
    with pytest.raises(EngineError) as ei:
        g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.1)
    assert ei.value.code == "consent_required"
    with sf() as db:
        db.get(Campaign, cid).external_providers_consent = True
        db.commit()
    g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.1)
    with sf() as db:  # revocation is honored immediately
        db.get(Campaign, cid).external_providers_consent = False
        db.commit()
    with pytest.raises(EngineError):
        g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.1)


def test_spend_guard_caps(tmp_path):
    s, sf, cid = _guard_env(tmp_path)
    g = DbSpendGuard(sf, s, cid)
    for bad in (float("nan"), float("inf"), -1, 0):
        with pytest.raises(EngineError):
            g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=bad)
    with pytest.raises(EngineError):
        g.authorize(capability="llm", provider="unknown-host", estimated_cost_usd=0.1)
    with pytest.raises(EngineError):
        g.authorize(capability="stock", provider="pexels", estimated_cost_usd=0, paid=False)  # not enabled
    g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.4)
    g.record(ProviderUsageRecord(capability="llm", provider="anthropic", units={"output_tokens": 10},
                                 estimated_cost_usd=0.3, paid=True))
    g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.6)
    with pytest.raises(EngineError):  # cost cap: 0.3 + 0.6 + 0.2 > 1.0
        g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.2)
    g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.05)
    with pytest.raises(EngineError):  # count cap 3
        g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.01)


def test_spend_guard_global_cap(tmp_path):
    s, sf, cid = _guard_env(tmp_path, max_total_cost_usd=0.5)
    g = DbSpendGuard(sf, s, cid)
    g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.4)
    with pytest.raises(EngineError):
        g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.2)


def test_spend_guard_concurrency_never_exceeds_caps(tmp_path):
    s, sf, cid = _guard_env(tmp_path, max_paid_generations_per_campaign=5, max_campaign_cost_usd=100.0)
    allowed = []
    barrier = threading.Barrier(20)

    def worker():
        g = DbSpendGuard(sf, s, cid)
        barrier.wait()
        try:
            g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=1.0)
            allowed.append(1)
        except EngineError:
            pass

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(allowed) == 5


def test_spend_guard_free_call_needs_provider_and_consent(tmp_path):
    s, sf, cid = _guard_env(tmp_path, stock_provider="pexels", pexels_api_key=FAKE_KEY)
    g = DbSpendGuard(sf, s, cid)
    g.authorize(capability="stock", provider="pexels", estimated_cost_usd=0, paid=False)
    g.record(ProviderUsageRecord(capability="stock", provider="pexels", paid=False))


def test_external_calls_off_in_engines_flow_records_nothing(client):
    """Fakes make no external calls; report usage stays empty and paid generation is disabled."""
    from .conftest import ready_campaign, wait_idle

    c = ready_campaign(client)
    client.post(f"/api/v1/campaigns/{c['id']}/videos", json={}, headers=H)
    wait_idle(client, c["id"])
    rep = client.get(f"/api/v1/campaigns/{c['id']}/report").json()["report"]
    assert rep["provider_usage"] == []


# ---- logging -----------------------------------------------------------------------------------
def test_logging_redacts_configured_secret(capsys):
    setup_logging("INFO", (FAKE_KEY,))
    log = logging.getLogger("soundseed.test")
    log.warning("headers {'x-api-key': '%s'} and raw %s", FAKE_KEY, FAKE_KEY, extra={"detail": f"k={FAKE_KEY}"})
    err = capsys.readouterr().err
    assert FAKE_KEY not in err and "[REDACTED]" in err
    setup_logging("INFO", ())


def test_upload_track_storage_permissions(client):
    c = create_campaign(client)
    upload_track(client, c["id"])
    for p in Path(client.rt.storage.root).rglob("*"):
        mode = stat.S_IMODE(os.stat(p).st_mode)
        assert mode & 0o077 == 0, (p, oct(mode))


@pytest.mark.parametrize(("code", "status"), [
    ("invalid_concept", 422), ("invalid_segment", 422), ("invalid_request", 422), ("unsupported_media", 422),
    ("audio_too_long", 422), ("no_distinct_concept", 409), ("media_tools_unavailable", 503),
    ("spend_limit", 402), ("consent_required", 403), ("Bad Code!", 422),
])
def test_engine_error_http_mapping(code, status):
    from app.services.campaigns.operations import engine_http_error

    err = engine_http_error(EngineError(code, "engine text /secret/path", detail="x"))
    assert err.status == status
    assert "/secret/path" not in err.message
    assert err.code == (code if code != "Bad Code!" else "engine_error")
