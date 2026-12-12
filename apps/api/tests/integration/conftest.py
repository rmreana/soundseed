"""QA integration fixtures (Phase 5): REAL engines, demo mode, isolated temp DB/storage, no network.

Everything here is black-box where possible: media is fetched through the HTTP API (download / track
audio routes) and inspected with ffprobe/ffmpeg using the hardened flags from CLAUDE.md (F-001).
The shared outbound-network guard comes from `apps/api/tests/conftest.py`.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pytest
from app.config import Settings, build_engine_settings
from app.main import create_app
from app.services.engines import Engines, load_engines
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parents[4]
DEMO_TRACK = REPO / "assets" / "demo" / "soundseed-demo-track.wav"
H = {"X-Soundseed-Client": "web"}
API = "/api/v1"
MP4_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2"
AUDIO_FORMATS = "mp3,wav,mov,mp4,m4a,3gp,3g2,mj2"
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")

pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None or not DEMO_TRACK.is_file(),
                                reason="ffmpeg/ffprobe or the demo track is missing")


def make_settings(root: Path, **overrides) -> Settings:
    base = {
        "_env_file": None, "app_env": "test", "app_host": "127.0.0.1", "demo_mode": True,
        "database_url": f"sqlite:///{root / 'db' / 'soundseed.db'}", "storage_path": str(root / "storage"),
        "allowed_origins": "http://127.0.0.1:3013", "job_poll_interval_s": 0.05,
        "max_upload_size_mb": 50, "anthropic_api_key": None, "pexels_api_key": None,
        # The suite issues far more mutations per minute than a person would; the limiter itself is
        # covered by the backend/security suites.
        "rate_limit_burst": 10_000, "rate_limit_per_minute": 100_000,
        "ffmpeg_path": FFMPEG, "ffprobe_path": FFPROBE,
    }
    base.update(overrides)
    return Settings(**base)


def real_engines(settings: Settings) -> Engines:
    engines = load_engines(build_engine_settings(settings))
    for eng, pkg in ((engines.music, "music"), (engines.creative, "creative"), (engines.video, "video")):
        assert type(eng).__module__.startswith(f"app.services.{pkg}"), "integration tests need the REAL engines"
    return engines


@dataclass
class Env:
    client: TestClient
    root: Path
    settings: Settings
    engines: Engines
    app: object
    seen: list = field(default_factory=list)  # every JSON body observed (for honesty scans)

    @property
    def rt(self):
        return self.app.state.rt

    # ---- HTTP helpers -------------------------------------------------------------------------------
    def get(self, path: str, **kw):
        r = self.client.get(path if path.startswith("/") else f"{API}/{path}", **kw)
        self._remember(r)
        return r

    def post(self, path: str, json_body=None, headers=None, **kw):
        hdrs = {**H, **(headers or {})}
        if json_body is not None:
            kw["json"] = json_body
        r = self.client.post(path if path.startswith("/") else f"{API}/{path}", headers=hdrs, **kw)
        self._remember(r)
        return r

    def patch(self, path: str, json_body, headers=None):
        r = self.client.patch(path if path.startswith("/") else f"{API}/{path}", json=json_body,
                              headers={**H, **(headers or {})})
        self._remember(r)
        return r

    def delete(self, path: str, headers=None):
        r = self.client.delete(path if path.startswith("/") else f"{API}/{path}", headers={**H, **(headers or {})})
        self._remember(r)
        return r

    def _remember(self, r) -> None:
        if r.headers.get("content-type", "").startswith("application/json") and r.content:
            self.seen.append(r.text)

    # ---- workflow helpers -----------------------------------------------------------------------------
    def create_campaign(self, **kw) -> dict:
        body = {"song_title": "Neon Afterglow", "artist_name": "QA Ensemble", "genre": "synth-pop",
                "desired_video_count": 3, **kw}
        r = self.post("campaigns", body)
        assert r.status_code == 201, r.text
        return r.json()

    def upload(self, cid: str, data: bytes | None = None, name: str = "soundseed-demo-track.wav",
               mime: str = "audio/wav"):
        data = DEMO_TRACK.read_bytes() if data is None else data
        return self.post(f"campaigns/{cid}/track", files={"file": (name, data, mime)})

    def wait_job(self, job_id: str, timeout: float = 600) -> dict:
        deadline = time.monotonic() + timeout
        j = None
        while time.monotonic() < deadline:
            j = self.client.get(f"{API}/jobs/{job_id}").json()
            if j["status"] not in ("QUEUED", "RUNNING"):
                return j
            time.sleep(0.1)
        raise AssertionError(f"job {job_id} did not finish: {j}")

    def wait_idle(self, cid: str, timeout: float = 600) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.client.get(f"{API}/campaigns/{cid}/jobs?active=true").json()["items"]:
                return
            time.sleep(0.1)
        raise AssertionError("campaign jobs did not finish")

    def analyzed_campaign(self, **kw) -> dict:
        c = self.create_campaign(**kw)
        assert self.upload(c["id"]).status_code == 201
        j = self.post(f"campaigns/{c['id']}/analyze").json()
        assert self.wait_job(j["id"])["status"] == "SUCCEEDED"
        return c

    def run(self, cid: str, quality: str = "preview", force: bool = False, timeout: float = 900) -> dict:
        r = self.post(f"campaigns/{cid}/run", {"quality": quality, "force": force})
        assert r.status_code in (200, 202), r.text
        job = self.wait_job(r.json()["id"], timeout=timeout)
        self.wait_idle(cid, timeout=120)
        return job

    def download(self, video: dict, dst_dir: Path) -> Path:
        r = self.client.get(video["download_url"])
        assert r.status_code == 200, r.text
        p = dst_dir / f"{video['id']}.mp4"
        p.write_bytes(r.content)
        return p


@pytest.fixture(scope="session")
def env(tmp_path_factory) -> Iterator[Env]:
    """One API instance (real engines, demo mode) shared by the read-mostly tests."""
    root = tmp_path_factory.mktemp("qa-int")
    settings = make_settings(root)
    engines = real_engines(settings)
    app = create_app(settings, engines)
    with TestClient(app) as client:
        yield Env(client=client, root=root, settings=settings, engines=engines, app=app)


@dataclass
class Acceptance:
    campaign: dict
    run_job: dict
    videos: list[dict]
    concepts: dict[str, dict]
    segments: dict[str, dict]
    files: dict[str, Path]  # video id -> downloaded MP4
    track_wav: Path  # canonical audio fetched through the API


@pytest.fixture(scope="session")
def acceptance(env: Env, tmp_path_factory) -> Acceptance:
    """Spec §30 flow at FINAL quality: create -> upload demo track -> run -> >=3 READY videos -> download."""
    out = tmp_path_factory.mktemp("qa-downloads")
    c = env.create_campaign(lyrics=(REPO / "assets" / "demo" / "demo-lyrics.txt").read_text("utf-8")[:2000])
    r = env.upload(c["id"])
    assert r.status_code == 201, r.text
    job = env.run(c["id"], quality="final")
    videos = env.get(f"campaigns/{c['id']}/videos").json()["items"]
    concepts = {x["id"]: x for x in env.get(f"campaigns/{c['id']}/concepts").json()["concepts"]}
    segments = {s["id"]: s for s in env.get(f"campaigns/{c['id']}/segments").json()["items"]}
    files = {v["id"]: env.download(v, out) for v in videos if v["status"] == "READY"}
    audio = env.client.get(f"{API}/campaigns/{c['id']}/track/audio")
    assert audio.status_code == 200
    wav = out / "track.wav"
    wav.write_bytes(audio.content)
    return Acceptance(campaign=env.get(f"campaigns/{c['id']}").json(), run_job=job, videos=videos,
                      concepts=concepts, segments=segments, files=files, track_wav=wav)


# ---- media inspection (hardened flags, argument arrays, timeouts) ---------------------------------------
def ffprobe(path: Path, formats: str = MP4_FORMATS) -> dict:
    out = subprocess.run(
        [FFPROBE, "-hide_banner", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", formats,
         "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, timeout=60, check=True, shell=False)
    return json.loads(out.stdout)


def decode_audio(path: Path, formats: str, sr: int = 22050, start: float | None = None,
                 duration: float | None = None) -> np.ndarray:
    """Mono float32 PCM at `sr`, optionally a [start, start+duration] window."""
    pre = ["-ss", f"{start:.4f}"] if start is not None else []
    post = ["-t", f"{duration:.4f}"] if duration is not None else []
    out = subprocess.run(
        [FFMPEG, "-nostdin", "-hide_banner", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist",
         formats, *pre, "-i", str(path), *post, "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le",
         "-acodec", "pcm_f32le", "pipe:1"],
        capture_output=True, timeout=120, check=True, shell=False)
    return np.frombuffer(out.stdout, dtype=np.float32).copy()


def decode_frame(path: Path, t: float, w: int = 108, h: int = 192) -> np.ndarray:
    """One grayscale frame at time `t`, scaled down to w x h."""
    out = subprocess.run(
        [FFMPEG, "-nostdin", "-hide_banner", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist",
         MP4_FORMATS, "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1", "-vf", f"scale={w}:{h}",
         "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"],
        capture_output=True, timeout=60, check=True, shell=False)
    data = np.frombuffer(out.stdout, dtype=np.uint8)
    assert data.size == w * h, f"could not decode a frame at {t}s"
    return data.reshape(h, w).astype(np.float32)


def encode_audio(src: Path, dst: Path, codec: list[str], seconds: float = 45.0) -> Path:
    """Test fixture: re-encode the (self-generated) demo track to another container with ffmpeg."""
    subprocess.run(
        [FFMPEG, "-nostdin", "-hide_banner", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist",
         "wav", "-i", str(src), "-t", f"{seconds:.1f}", *codec, "-y", str(dst)],
        capture_output=True, timeout=120, check=True, shell=False)
    return dst
