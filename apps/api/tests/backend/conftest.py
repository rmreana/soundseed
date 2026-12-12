from __future__ import annotations

import time
from pathlib import Path

import pytest
from app.config import Settings
from app.main import create_app
from app.services.engines import Engines
from fastapi.testclient import TestClient

from .fakes import (
    FAKE_AUDIO_MAGIC,
    PNG_MAGIC,
    FakeCreative,
    FakeEvaluation,
    FakeMusic,
    FakeVideo,
)

H = {"X-Soundseed-Client": "web"}


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "_env_file": None, "app_env": "test", "app_host": "127.0.0.1", "demo_mode": True,
        "database_url": f"sqlite:///{tmp_path / 'db' / 'soundseed.db'}", "storage_path": str(tmp_path / "storage"),
        "allowed_origins": "http://127.0.0.1:3000,http://localhost:3000", "job_poll_interval_s": 0.02,
        "max_upload_size_mb": 1, "anthropic_api_key": None, "pexels_api_key": None,
    }
    base.update(overrides)
    return Settings(**base)


def make_engines(evaluation: bool = True) -> Engines:
    return Engines(music=FakeMusic(), creative=FakeCreative(), video=FakeVideo(),
                   evaluation=FakeEvaluation() if evaluation else None)


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture
def engines():
    return make_engines()


@pytest.fixture
def client(settings, engines):
    app = create_app(settings, engines)
    with TestClient(app) as c:
        c.engines = engines
        c.rt = app.state.rt
        yield c


AUDIO = FAKE_AUDIO_MAGIC + b"\x00" * 1000
PNG = PNG_MAGIC + b"\x00" * 100


def create_campaign(client, **kw) -> dict:
    body = {"song_title": "Neon Nights", "artist_name": "The Testers", **kw}
    r = client.post("/api/v1/campaigns", json=body, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def upload_track(client, cid: str, data: bytes = AUDIO, name: str = "song.mp3"):
    return client.post(f"/api/v1/campaigns/{cid}/track", files={"file": (name, data, "audio/mpeg")}, headers=H)


def wait_job(client, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        j = client.get(f"/api/v1/jobs/{job_id}").json()
        if j["status"] not in ("QUEUED", "RUNNING"):
            return j
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish: {j}")


def wait_idle(client, cid: str, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not client.get(f"/api/v1/campaigns/{cid}/jobs?active=true").json()["items"]:
            return
        time.sleep(0.02)
    raise AssertionError("campaign jobs did not finish")


def ready_campaign(client) -> dict:
    """Campaign with track + analysis + concepts."""
    c = create_campaign(client)
    assert upload_track(client, c["id"]).status_code == 201
    j = client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H).json()
    assert wait_job(client, j["id"])["status"] == "SUCCEEDED"
    j = client.post(f"/api/v1/campaigns/{c['id']}/concepts", json={}, headers=H).json()
    assert wait_job(client, j["id"])["status"] == "SUCCEEDED"
    return c
