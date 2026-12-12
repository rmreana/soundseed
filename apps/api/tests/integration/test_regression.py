"""Regression scenarios with real engines (PREVIEW renders to keep the suite fast).

Spec §30: 11 edit/regenerate a concept, 12 recover from a failed processing job.
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest
from app.main import create_app
from app.models import (
    AudienceHypothesisRow,
    AudioSegment,
    Campaign,
    ConceptRow,
    ContentEvaluationRow,
    MediaAsset,
    MusicAnalysis,
    ProcessingJob,
    ProviderUsage,
    RenderedVideo,
    Track,
)
from fastapi.testclient import TestClient
from soundseed_contracts.engines import EngineError
from sqlalchemy import func, select

from .conftest import API, Env, H, ffprobe

CAMPAIGN_TABLES = (Track, MusicAnalysis, AudioSegment, AudienceHypothesisRow, ConceptRow, MediaAsset, RenderedVideo,
                   ContentEvaluationRow, ProcessingJob, ProviderUsage)


@pytest.fixture(scope="module")
def reg(env: Env) -> dict:
    c = env.create_campaign(song_title="Regression Song")
    assert env.upload(c["id"]).status_code == 201
    job = env.run(c["id"], quality="preview")
    assert job["status"] == "SUCCEEDED", job
    return c


def _concepts(env, cid):
    return {x["id"]: x for x in env.get(f"campaigns/{cid}/concepts").json()["concepts"]}


def _videos(env, cid):
    return {v["concept_id"]: v for v in env.get(f"campaigns/{cid}/videos").json()["items"]}


def test_edit_concept_marks_stale_and_rerender_clears_it(env, reg, tmp_path):
    cid = reg["id"]
    k = next(iter(_concepts(env, cid).values()))
    before = _videos(env, cid)[k["id"]]
    r = env.patch(f"concepts/{k['id']}", {"opening_hook": "QA edited hook", "title": "QA edited title"})
    assert r.status_code == 200, r.text
    edited = r.json()
    assert edited["stale_video"] is True and edited["version"] == k["version"] + 1
    assert edited["generation_mode"] == "USER_EDITED"
    # the campaign-wide render now picks up exactly the stale concept
    jobs = env.post(f"campaigns/{cid}/videos", {"quality": "preview"}).json()["items"]
    assert [j["target_id"] for j in jobs] == [k["id"]]
    assert env.wait_job(jobs[0]["id"])["status"] == "SUCCEEDED"
    after = _videos(env, cid)[k["id"]]
    assert after["id"] != before["id"] and after["status"] == "READY"
    assert after["concept_version"] == edited["version"]
    assert env.get(f"concepts/{k['id']}").json()["stale_video"] is False
    p = env.download(after, tmp_path)
    vs = next(s for s in ffprobe(p)["streams"] if s["codec_type"] == "video")
    assert (vs["width"], vs["height"]) == (540, 960) and vs["codec_name"] == "h264"
    assert abs(float(ffprobe(p)["format"]["duration"]) - edited["scenes"][-1]["end_s"]) <= 0.25


def test_regenerate_one_concept_leaves_others_untouched(env, reg):
    cid = reg["id"]
    before = _concepts(env, cid)
    target = list(before)[1]
    j = env.post(f"concepts/{target}/regenerate").json()
    done = env.wait_job(j["id"])
    if done["status"] == "FAILED":
        pytest.fail(f"regenerate failed: {done['error_code']} {done['error_message']}")
    after = _concepts(env, cid)
    assert set(after) == set(before)  # same ids, nothing added or removed
    assert after[target]["version"] == before[target]["version"] + 1
    assert after[target]["format_id"] not in {x["format_id"] for k, x in after.items() if k != target}
    assert after[target]["title"] != before[target]["title"] or after[target]["format_id"] != before[target]["format_id"]
    assert after[target]["stale_video"] is True  # it had a video
    for k in before:
        if k != target:
            assert after[k] == before[k], "an untouched concept changed"


def test_segment_adjust_add_delete(env, reg):
    cid = reg["id"]
    concepts = _concepts(env, cid)
    used = {x["segment_id"] for x in concepts.values()}
    seg_id = next(iter(used))
    seg = next(s for s in env.get(f"campaigns/{cid}/segments").json()["items"] if s["id"] == seg_id)
    new_start = max(0.0, seg["start_s"] - 1.0)
    # keep the excerpt long enough for every storyboard that uses it
    longest = max(x["scenes"][-1]["end_s"] for x in concepts.values() if x["segment_id"] == seg_id)
    new_end = min(76.0, max(seg["end_s"] - 1.0, new_start + longest + 0.1))
    r = env.patch(f"segments/{seg_id}", {"start_s": new_start, "end_s": new_end})
    assert r.status_code == 200, r.text
    assert r.json()["user_adjusted"] is True and abs(r.json()["start_s"] - new_start) < 1e-6
    for x in _concepts(env, cid).values():
        if x["segment_id"] == seg_id:
            assert x["stale_video"] is True, "concept using an adjusted segment must be marked stale"
    added = env.post(f"campaigns/{cid}/segments", {"start_s": 30.0, "end_s": 40.0})
    assert added.status_code == 201 and added.json()["segment_type"] == "CUSTOM"
    assert 0 <= added.json()["score"] <= 100
    assert env.delete(f"segments/{added.json()['id']}").status_code == 204
    assert added.json()["id"] not in {s["id"] for s in env.get(f"campaigns/{cid}/segments").json()["items"]}
    r = env.post(f"campaigns/{cid}/segments", {"start_s": 70.0, "end_s": 80.0})  # past the 76 s track
    assert r.status_code == 422


def _count_rows(env, cid) -> dict[str, int]:
    with env.rt.sf() as db:
        out = {t.__tablename__: db.scalar(select(func.count()).select_from(t).where(t.campaign_id == cid)) or 0
               for t in CAMPAIGN_TABLES}
        out["campaigns"] = db.scalar(select(func.count()).select_from(Campaign).where(Campaign.id == cid)) or 0
    return out


def _files(env, cid) -> list[Path]:
    d = env.rt.storage.root / cid
    return [p for p in d.rglob("*") if p.is_file()] if d.exists() else []


def test_replace_track_invalidates_downstream(env):
    c = env.create_campaign(song_title="Replace Track")
    cid = c["id"]
    assert env.upload(cid).status_code == 201
    assert env.run(cid, quality="preview")["status"] == "SUCCEEDED"
    old_files = _files(env, cid)
    assert len(old_files) >= 1 + 2 * 3  # track + (mp4 + jpg) per video
    r = env.upload(cid)
    assert r.status_code == 201
    assert env.get(f"campaigns/{cid}/analysis").status_code == 404
    assert env.get(f"campaigns/{cid}/segments").json()["items"] == []
    assert env.get(f"campaigns/{cid}/concepts").json()["concepts"] == []
    assert env.get(f"campaigns/{cid}/videos").json()["items"] == []
    camp = env.get(f"campaigns/{cid}").json()
    assert camp["status"] == "TRACK_UPLOADED" and camp["video_count"] == 0 and camp["concept_count"] == 0
    assert all(not p.exists() for p in old_files), "old track/video files were not removed"
    assert len(_files(env, cid)) == 1  # only the new canonical track
    rows = _count_rows(env, cid)
    for t in ("music_analyses", "audio_segments", "creative_concepts", "rendered_videos", "content_evaluations"):
        assert rows[t] == 0, t
    env.delete(f"campaigns/{cid}")


def test_delete_campaign_removes_rows_and_files(env):
    c = env.create_campaign(song_title="Delete Me")
    cid = c["id"]
    assert env.upload(cid).status_code == 201
    assert env.run(cid, quality="preview")["status"] == "SUCCEEDED"
    assert _files(env, cid) and _count_rows(env, cid)["rendered_videos"] >= 3
    assert env.delete(f"campaigns/{cid}").status_code == 204
    assert all(n == 0 for n in _count_rows(env, cid).values()), _count_rows(env, cid)
    assert not (env.rt.storage.root / cid).exists()
    assert env.get(f"campaigns/{cid}").status_code == 404


def test_duplicate_requests_return_the_same_job(env, monkeypatch):
    release, started = threading.Event(), threading.Event()
    real = env.engines.music.analyze

    def held(*a, **kw):
        started.set()
        assert release.wait(60)
        return real(*a, **kw)

    monkeypatch.setattr(env.engines.music, "analyze", held)
    c = env.create_campaign(song_title="Dedup")
    cid = c["id"]
    assert env.upload(cid).status_code == 201
    try:
        a1 = env.post(f"campaigns/{cid}/analyze")
        a2 = env.post(f"campaigns/{cid}/analyze")
        assert a1.status_code == 202 and a2.status_code == 200 and a1.json()["id"] == a2.json()["id"]
        r1 = env.post(f"campaigns/{cid}/run", {"quality": "preview"})
        r2 = env.post(f"campaigns/{cid}/run", {"quality": "preview"})
        assert r1.status_code == 202 and r2.status_code == 200 and r1.json()["id"] == r2.json()["id"]
        # Idempotency-Key: same key -> same job; same key for another request -> 409
        k1 = env.post(f"campaigns/{cid}/run", {"quality": "preview"}, headers={"Idempotency-Key": "qa-key-1"})
        assert k1.json()["id"] == r1.json()["id"]
        k2 = env.post(f"campaigns/{cid}/run", {"quality": "preview"}, headers={"Idempotency-Key": "qa-key-1"})
        assert k2.json()["id"] == r1.json()["id"]
    finally:
        release.set()
    assert env.wait_job(r1.json()["id"])["status"] == "SUCCEEDED"
    env.wait_idle(cid)
    jobs = env.get(f"campaigns/{cid}/jobs").json()["items"]
    assert sum(1 for j in jobs if j["type"] == "ANALYZE") == 1
    assert sum(1 for j in jobs if j["type"] == "RUN_PIPELINE") == 1
    env.delete(f"campaigns/{cid}")


def test_job_retry_after_forced_failure(env, monkeypatch):
    c = env.create_campaign(song_title="Retry")
    cid = c["id"]
    assert env.upload(cid).status_code == 201
    real = env.engines.video.render
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        raise EngineError("render_failed", "Forced failure (QA)", retryable=False)

    monkeypatch.setattr(env.engines.video, "render", flaky)
    job = env.run(cid, quality="preview")
    assert job["status"] == "FAILED" and job["retryable"] is True, job
    camp = env.get(f"campaigns/{cid}").json()
    assert camp["status"] == "FAILED" and camp["status_message"], camp
    vids = env.get(f"campaigns/{cid}/videos").json()["items"]
    assert vids and all(v["status"] == "FAILED" and v["error_message"] for v in vids)
    assert "Traceback" not in str(vids) and "/Users/" not in str(vids)
    monkeypatch.setattr(env.engines.video, "render", real)
    r = env.post(f"jobs/{job['id']}/retry")
    assert r.status_code == 202, r.text
    new = r.json()
    assert new["id"] != job["id"] and new["type"] == "RUN_PIPELINE"
    assert env.wait_job(new["id"])["status"] == "SUCCEEDED"
    env.wait_idle(cid)
    camp = env.get(f"campaigns/{cid}").json()
    assert camp["status"] == "COMPLETED" and camp["video_count"] == camp["concept_count"] >= 3
    env.delete(f"campaigns/{cid}")


def test_restart_recovers_running_job(env):
    """Simulates a crash: a RUNNING job row survives in the DB; a NEW app instance on the same DB/storage must
    mark it FAILED/interrupted (retryable) and a retry must succeed."""
    from .conftest import make_settings

    root = env.root / "restart"
    settings = make_settings(root)
    app1 = create_app(settings, env.engines)
    with TestClient(app1) as c1:
        cid = c1.post(f"{API}/campaigns", json={"song_title": "Crash", "artist_name": "QA"}, headers=H).json()["id"]
        from .conftest import DEMO_TRACK

        assert c1.post(f"{API}/campaigns/{cid}/track", headers=H,
                       files={"file": ("t.wav", DEMO_TRACK.read_bytes(), "audio/wav")}).status_code == 201
    # app1 is stopped. Forge the state a killed process leaves behind: a job still marked RUNNING.
    with app1.state.rt.sf() as db:
        from app.utils.clock import utcnow

        job = ProcessingJob(campaign_id=cid, type="ANALYZE", status="RUNNING", progress=0.4, stage="Analyzing music",
                            params={}, attempt=1, max_attempts=2, started_at=utcnow())
        db.add(job)
        db.commit()
        job_id = job.id
    app2 = create_app(settings, env.engines)
    with TestClient(app2) as c2:
        j = c2.get(f"{API}/jobs/{job_id}").json()
        assert j["status"] == "FAILED" and j["error_code"] == "interrupted" and j["retryable"] is True, j
        assert j["error_message"] and "Traceback" not in j["error_message"]
        r = c2.post(f"{API}/jobs/{job_id}/retry", headers=H)
        assert r.status_code == 202, r.text
        e2 = Env(client=c2, root=root, settings=settings, engines=env.engines, app=app2)
        assert e2.wait_job(r.json()["id"])["status"] == "SUCCEEDED"
        assert c2.get(f"{API}/campaigns/{cid}/analysis").status_code == 200
        assert c2.get(f"{API}/campaigns/{cid}").json()["status"] == "ANALYSIS_COMPLETE"


def test_concept_patch_serializes_without_warnings(env, reg):
    import warnings

    cid = reg["id"]
    k = next(iter(_concepts(env, cid).values()))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        r = env.patch(f"concepts/{k['id']}", {"caption": "Warning probe caption"})
    assert r.status_code == 200
    assert not [w for w in caught if "PydanticSerializationUnexpectedValue" in str(w.message)]
