"""End to end through the API with ALL real engines (demo mode, preview quality), including this
evaluation engine loaded by the real engine loader. Skipped when ffmpeg or the demo track is missing."""
from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest
from app.config import build_engine_settings
from app.main import create_app
from app.services.engines import load_engines
from app.services.evaluation import HeuristicEvaluationEngine
from fastapi.testclient import TestClient
from tests.backend.conftest import (
    H,
    create_campaign,
    make_settings,
    wait_idle,
    wait_job,
)

from .test_evaluate import assert_no_forbidden

DEMO_TRACK = Path(__file__).resolve().parents[4] / "assets" / "demo" / "soundseed-demo-track.wav"

pytestmark = pytest.mark.skipif(
    any(importlib.util.find_spec(f"app.services.{n}") is None for n in ("music", "creative", "video"))
    or shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None or not DEMO_TRACK.is_file(),
    reason="real engines, ffmpeg or the demo track are not available",
)


def test_pipeline_evaluates_every_video_and_report_uses_engine(tmp_path):
    settings = make_settings(tmp_path, max_upload_size_mb=20, demo_mode=True)
    engines = load_engines(build_engine_settings(settings))
    assert isinstance(engines.evaluation, HeuristicEvaluationEngine)
    app = create_app(settings, engines)
    with TestClient(app) as client:
        caps = client.get("/api/v1/capabilities").json()
        ev_caps = [c for c in caps["providers"] if c["capability"] == "evaluation"]
        assert ev_caps == [{"capability": "evaluation", "provider": "heuristic", "mode": "local", "available": True,
                            "reason": None, "paid": False}]

        c = create_campaign(client, desired_video_count=3, lyrics="Neon lights over the city\nwe dance all night")
        cid = c["id"]
        r = client.post(f"/api/v1/campaigns/{cid}/track",
                        files={"file": ("soundseed-demo-track.wav", DEMO_TRACK.read_bytes(), "audio/wav")}, headers=H)
        assert r.status_code == 201, r.text
        job = wait_job(client, client.post(f"/api/v1/campaigns/{cid}/run", json={"quality": "preview"},
                                           headers=H).json()["id"], timeout=600)
        wait_idle(client, cid, timeout=120)
        assert job["status"] == "SUCCEEDED", job

        videos = client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]
        ready = [v for v in videos if v["status"] == "READY"]
        assert len(ready) >= 3
        texts: list[str] = []
        for v in ready:
            ev = v["evaluation"]
            assert ev is not None, v["id"]
            assert ev["mode"] == "heuristic" and len(ev["dimensions"]) == 10
            tech = next(d for d in ev["dimensions"] if d["dimension"] == "technical_quality")
            assert tech["method"] == "deterministic" and "preview 540x960" in tech["explanation"]
            assert tech["score"] >= 80
            texts += [*ev["strengths"], *ev["weaknesses"], *ev["recommendations"],
                      *(d["explanation"] for d in ev["dimensions"])]

        r = client.get(f"/api/v1/campaigns/{cid}/report")
        assert r.status_code == 200, r.text
        rep = r.json()["report"]
        assert rep["videos_ready"] == len(ready) and rep["concepts_total"] >= 3
        order = rep["recommended_testing_order"]
        assert [e["test_priority"] for e in order] == list(range(1, len(order) + 1))
        scores = {v["concept_id"]: v["evaluation"]["overall_score"] for v in ready}
        assert all(e["overall_score"] == scores[e["concept_id"]] for e in order if e["concept_id"] in scores)
        assert "not installed" not in rep["diversity_explanation"]  # i.e. not the backend fallback
        assert "distinct formats" in rep["diversity_explanation"]
        assert any("weighted mean" in a for a in rep["assumptions"])
        texts += [rep["diversity_explanation"], *rep["assumptions"], *(e["reasoning"] for e in order)]
        assert_no_forbidden(texts)
