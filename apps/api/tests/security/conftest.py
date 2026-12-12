"""Gate B security regression tests: shared helpers.

These tests run the REAL engines (music/creative/video; FFmpeg required) behind the real app factory,
so they exercise the same code paths as a running instance. No network: the root conftest blocks
non-loopback sockets. All key-like strings are synthetic.
"""
from __future__ import annotations

import io
import shutil
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient

H = {"X-Soundseed-Client": "web"}
API = "/api/v1"
# Synthetic, never a real credential (long enough to pass `usable_secret`).
FAKE_KEY = "sk-ant-FAKEgateb0000000000000000000000000000"

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                  reason="ffmpeg/ffprobe not available")


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "_env_file": None, "app_env": "test", "app_host": "127.0.0.1", "demo_mode": True,
        "database_url": f"sqlite:///{tmp_path / 'db' / 'soundseed.db'}", "storage_path": str(tmp_path / "storage"),
        "allowed_origins": "http://127.0.0.1:3000,http://localhost:3000", "job_poll_interval_s": 0.02,
        "max_upload_size_mb": 2, "anthropic_api_key": None, "pexels_api_key": None,
    }
    base.update(overrides)
    return Settings(**base)


def wav_bytes(seconds: float = 12.0, sr: int = 22050) -> bytes:
    t = np.arange(int(seconds * sr)) / sr
    loud = ((t // 4) % 2 == 1).astype(np.float32)
    y = (np.sin(2 * np.pi * 220 * t) * (0.2 + 0.4 * loud) + (np.mod(t, 0.5) < 0.02) * 0.4).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, np.stack([y, y], axis=1), sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture
def client(settings):
    app = create_app(settings)  # real engines
    with TestClient(app) as c:
        c.rt = app.state.rt
        yield c


def create_campaign(client, **kw) -> dict:
    r = client.post(f"{API}/campaigns", json={"song_title": "Gate B", "artist_name": "Sec", **kw}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def upload(client, cid: str, data: bytes, name: str = "song.wav", kind: str = "track", ctype: str = "audio/wav"):
    return client.post(f"{API}/campaigns/{cid}/{kind}", files={"file": (name, data, ctype)}, headers=H)


def wait_job(client, job_id: str, timeout: float = 120.0) -> dict:
    deadline = time.monotonic() + timeout
    j: dict = {}
    while time.monotonic() < deadline:
        j = client.get(f"{API}/jobs/{job_id}").json()
        if j["status"] not in ("QUEUED", "RUNNING"):
            return j
        time.sleep(0.05)
    raise AssertionError(f"job did not finish: {j}")


def assert_envelope(r, status: int, code: str) -> None:
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == code
    for leak in ("Traceback", "/Users/", "/private/", "/tmp/", "File \"", FAKE_KEY):
        assert leak not in r.text
