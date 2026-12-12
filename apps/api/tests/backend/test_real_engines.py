"""Backend + the REAL music and creative engines (video/evaluation still fakes). Skipped when the
engine packages or ffmpeg are unavailable."""
from __future__ import annotations

import importlib.util
import io
import json
import shutil
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from app.config import build_engine_settings
from app.main import create_app
from app.services.engines import load_engines
from fastapi.testclient import TestClient

from .conftest import H, create_campaign, make_settings, wait_idle, wait_job
from .fakes import FakeEvaluation, FakeVideo

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("app.services.music") is None
    or importlib.util.find_spec("app.services.creative") is None
    or shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="real music/creative engines or ffmpeg not available",
)


def _synth_wav(seconds: float = 40.0, sr: int = 22050) -> bytes:
    """Deterministic test song: quiet verse / loud chorus alternation with a 120 bpm click."""
    t = np.arange(int(seconds * sr)) / sr
    loud = ((t // 8) % 2 == 1).astype(np.float32)
    tone = np.sin(2 * np.pi * 220 * t) * (0.2 + 0.5 * loud) + np.sin(2 * np.pi * 330 * t) * 0.2 * loud
    click = (np.mod(t, 0.5) < 0.02).astype(np.float32) * 0.5
    y = np.clip(tone + click, -1, 1).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, np.stack([y, y], axis=1), sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


@pytest.fixture
def real_engines(tmp_path, monkeypatch):
    settings = make_settings(tmp_path, max_upload_size_mb=20)
    video = FakeVideo()
    mod = types.ModuleType("app.services.video")
    mod.get_engine = lambda s: video
    monkeypatch.setitem(sys.modules, "app.services.video", mod)
    monkeypatch.setitem(sys.modules, "app.services.evaluation", None)
    engines = load_engines(build_engine_settings(settings))
    assert engines.evaluation is None
    assert type(engines.music).__module__.startswith("app.services.music")
    assert type(engines.creative).__module__.startswith("app.services.creative")
    engines.evaluation = FakeEvaluation()
    return settings, engines


def test_loader_and_pipeline_with_real_music_and_creative(real_engines):
    settings, engines = real_engines
    with TestClient(create_app(settings, engines)) as client:
        c = create_campaign(client, desired_video_count=3, lyrics="Neon lights over the city\nwe dance all night")
        cid = c["id"]
        r = client.post(f"/api/v1/campaigns/{cid}/track", files={"file": ("demo.wav", _synth_wav(), "audio/wav")},
                        headers=H)
        assert r.status_code == 201, r.text
        assert r.json()["info"]["sample_rate"] == 44100
        job = wait_job(client, client.post(f"/api/v1/campaigns/{cid}/run", json={}, headers=H).json()["id"],
                       timeout=180)
        wait_idle(client, cid, timeout=60)
        assert job["status"] == "SUCCEEDED", job
        camp = client.get(f"/api/v1/campaigns/{cid}").json()
        assert camp["status"] == "COMPLETED" and camp["video_count"] == camp["concept_count"] >= 1
        concepts = client.get(f"/api/v1/campaigns/{cid}/concepts").json()
        assert all(x["generation_mode"] == "DEMO_TEMPLATE" for x in concepts["concepts"])
        assert engines.creative is not None

        # PATCH goes through the real validate_concept (with asset_ids)
        concept = concepts["concepts"][0]
        r = client.patch(f"/api/v1/concepts/{concept['id']}", json={"title": "Edited title"}, headers=H)
        assert r.status_code == 200, r.text
        assert r.json()["generation_mode"] == "USER_EDITED"
        scenes = r.json()["scenes"]
        scenes[0]["asset_id"] = "b" * 32
        assert client.patch(f"/api/v1/concepts/{concept['id']}", json={"scenes": scenes}, headers=H).status_code == 422

        # regenerate through the real engine
        r = client.post(f"/api/v1/concepts/{concept['id']}/regenerate", headers=H)
        j = wait_job(client, r.json()["id"], timeout=60)
        assert j["status"] in ("SUCCEEDED", "FAILED"), j
        if j["status"] == "FAILED":  # the template library can run out of distinct options
            assert j["error_code"] == "no_distinct_concept"

        # custom segment scored by the real music engine
        r = client.post(f"/api/v1/campaigns/{cid}/segments", json={"start_s": 5, "end_s": 15}, headers=H)
        assert r.status_code == 201, r.text


def test_real_music_rejects_non_audio(real_engines):
    settings, engines = real_engines
    app = create_app(settings, engines)
    with TestClient(app) as client:
        c = create_campaign(client)
        r = client.post(f"/api/v1/campaigns/{c['id']}/track",
                        files={"file": ("x.mp3", b"ffconcat version 1.0\nfile '/etc/passwd'\n", "audio/mpeg")},
                        headers=H)
        assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_media"
        assert "passwd" not in r.text
        assert list((app.state.rt.storage.root / "_tmp").iterdir()) == []


DEMO_TRACK = Path(__file__).resolve().parents[4] / "assets" / "demo" / "soundseed-demo-track.wav"


def _ffprobe(path: Path) -> dict:
    out = subprocess.run(
        [shutil.which("ffprobe"), "-hide_banner", "-v", "error", "-protocol_whitelist", "file",
         "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, timeout=60, check=True, shell=False)
    return json.loads(out.stdout)


@pytest.mark.skipif(importlib.util.find_spec("app.services.video") is None or not DEMO_TRACK.is_file(),
                    reason="real video engine or demo track not available")
def test_full_pipeline_all_real_engines_demo_mode(tmp_path):
    settings = make_settings(tmp_path, max_upload_size_mb=20, demo_mode=True)
    engines = load_engines(build_engine_settings(settings))  # REAL music, creative, video (+ evaluation if merged)
    for eng, pkg in ((engines.music, "music"), (engines.creative, "creative"), (engines.video, "video")):
        assert type(eng).__module__.startswith(f"app.services.{pkg}")
    app = create_app(settings, engines)
    with TestClient(app) as client:
        c = create_campaign(client, desired_video_count=3)
        cid = c["id"]
        r = client.post(f"/api/v1/campaigns/{cid}/track",
                        files={"file": ("soundseed-demo-track.wav", DEMO_TRACK.read_bytes(), "audio/wav")}, headers=H)
        assert r.status_code == 201, r.text
        job = wait_job(client, client.post(f"/api/v1/campaigns/{cid}/run", json={"quality": "preview"},
                                           headers=H).json()["id"], timeout=600)
        wait_idle(client, cid, timeout=120)
        assert job["status"] == "SUCCEEDED", job
        camp = client.get(f"/api/v1/campaigns/{cid}").json()
        assert camp["status"] == "COMPLETED", camp
        videos = client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]
        concepts = {x["id"]: x for x in client.get(f"/api/v1/campaigns/{cid}/concepts").json()["concepts"]}
        assert len(videos) == len(concepts) >= 3
        rt = app.state.rt
        with rt.sf() as db:
            from app.models import RenderedVideo

            keys = {v.id: v.video_key for v in db.query(RenderedVideo).all()}
        for v in videos:
            assert v["status"] == "READY" and v["quality"] == "preview"
            assert all(u["source"] in ("LOCAL_PROCEDURAL", "USER_UPLOAD") for u in v["used_assets"])
            assert "no generative AI" in v["generation_summary"]
            data = _ffprobe(rt.storage.local_path(keys[v["id"]]))
            vs = next(s for s in data["streams"] if s["codec_type"] == "video")
            aus = [s for s in data["streams"] if s["codec_type"] == "audio"]
            assert (vs["width"], vs["height"]) == (540, 960)
            assert vs["codec_name"] == "h264" and aus and aus[0]["codec_name"] == "aac"
            expected = concepts[v["concept_id"]]["scenes"][-1]["end_s"]
            assert abs(float(data["format"]["duration"]) - expected) < 0.5
            dl = client.get(v["download_url"])
            assert dl.status_code == 200 and dl.content[4:8] == b"ftyp"


@pytest.mark.skipif(importlib.util.find_spec("app.services.video") is None or not DEMO_TRACK.is_file(),
                    reason="real video engine or demo track not available")
def test_real_engines_render_failure_partial_then_retry_recovers(tmp_path):
    """REAL engines; the video engine's render is forced to fail once for one concept. The run ends
    PARTIALLY_COMPLETED with an actionable message and POST /jobs/{id}/retry recovers it to COMPLETED."""
    import threading

    from soundseed_contracts.engines import EngineError

    settings = make_settings(tmp_path, max_upload_size_mb=20, demo_mode=True)
    engines = load_engines(build_engine_settings(settings))
    assert type(engines.video).__module__.startswith("app.services.video")
    real_render = engines.video.render
    lock = threading.Lock()
    failed_for: list[str] = []

    def render_failing_once(request, progress=None, spend=None):
        with lock:
            fail = not failed_for
            if fail:
                failed_for.append(request.concept.id)
        if fail:  # not retryable -> the job fails instead of being re-queued automatically
            raise EngineError("render_failed", "Rendering failed.", detail="forced test failure")
        return real_render(request, progress=progress, spend=spend)

    engines.video.render = render_failing_once
    with TestClient(create_app(settings, engines)) as client:
        c = create_campaign(client, desired_video_count=3)
        cid = c["id"]
        r = client.post(f"/api/v1/campaigns/{cid}/track",
                        files={"file": ("soundseed-demo-track.wav", DEMO_TRACK.read_bytes(), "audio/wav")}, headers=H)
        assert r.status_code == 201, r.text
        run = wait_job(client, client.post(f"/api/v1/campaigns/{cid}/run", json={"quality": "preview"},
                                           headers=H).json()["id"], timeout=600)
        wait_idle(client, cid, timeout=120)
        assert run["status"] == "SUCCEEDED" and run["stage"].startswith("Partially completed"), run
        camp = client.get(f"/api/v1/campaigns/{cid}").json()
        assert camp["status"] == "PARTIALLY_COMPLETED", camp
        assert "retry the failed render" in camp["status_message"]
        videos = {v["concept_id"]: v for v in client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]}
        assert videos[failed_for[0]]["status"] == "FAILED"
        assert sum(v["status"] == "READY" for v in videos.values()) == camp["concept_count"] - 1

        jobs = client.get(f"/api/v1/campaigns/{cid}/jobs").json()["items"]
        failed_job = next(j for j in jobs if j["type"] == "RENDER_VIDEO" and j["status"] == "FAILED")
        assert failed_job["target_id"] == failed_for[0]
        r = client.post(f"/api/v1/jobs/{failed_job['id']}/retry", headers=H)
        assert r.status_code in (201, 202), r.text
        assert wait_job(client, r.json()["id"], timeout=300)["status"] == "SUCCEEDED"
        wait_idle(client, cid, timeout=120)
        camp = client.get(f"/api/v1/campaigns/{cid}").json()
        assert camp["status"] == "COMPLETED" and camp["status_message"] is None, camp
        videos = client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]
        assert len(videos) == camp["concept_count"] and all(v["status"] == "READY" for v in videos)
        assert client.get(f"/api/v1/campaigns/{cid}/report").status_code == 200
