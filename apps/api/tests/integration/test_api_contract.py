"""Every route of docs/API_CONTRACT.md: documented status + body validated against `soundseed_contracts.api`,
error envelope on 4xx, security headers on every response. Real engines, demo mode."""
from __future__ import annotations

import io
import threading

import pytest
from PIL import Image
from pydantic import TypeAdapter
from soundseed_contracts.api import (
    AnalysisOut,
    CampaignList,
    CampaignOut,
    CapabilitiesOut,
    ConceptOut,
    ConceptsOut,
    ErrorResponse,
    HealthOut,
    JobList,
    JobOut,
    MediaAssetList,
    MediaAssetOut,
    ReportOut,
    SegmentList,
    SegmentOut,
    TrackOut,
    VideoList,
    VideoOut,
)
from soundseed_contracts.models import ContentFormat

from .conftest import API

SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
}


def ok(r, status: int, model=None):
    assert r.status_code == status, (r.request.method, r.request.url.path, r.status_code, r.text[:500])
    for k, v in SECURITY_HEADERS.items():
        assert r.headers.get(k) == v, (r.request.url.path, k)
    for k in ("cross-origin-resource-policy", "permissions-policy"):
        assert k in r.headers, (r.request.url.path, k)
    if model is not None:
        if isinstance(model, TypeAdapter):
            return model.validate_python(r.json())
        return model.model_validate(r.json())
    return None


def err(r, status: int, code: str | None = None) -> ErrorResponse:
    assert r.status_code == status, (r.request.method, r.request.url.path, r.status_code, r.text[:500])
    body = ErrorResponse.model_validate(r.json())
    if code is not None:
        assert body.error.code == code, body
    for leak in ("Traceback", "/Users/", "/private/", "/tmp/", 'File "', "sqlite"):
        assert leak not in r.text
    return body


def _png() -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (720, 1280), (30, 120, 200))
    for x in range(0, 720, 40):
        for y in range(0, 1280, 40):
            img.putpixel((x, y), (255, 255, 0))
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_system_routes(env):
    c = env.client
    ok(c.get(f"{API}/health"), 200, HealthOut)
    caps = ok(c.get(f"{API}/capabilities"), 200, CapabilitiesOut)
    assert caps.demo_mode is True and caps.paid_generation_enabled is False
    fmts = ok(c.get(f"{API}/formats"), 200, TypeAdapter(list[ContentFormat]))
    assert len(fmts) >= 3
    assert c.get(f"{API}/openapi.json").status_code == 200
    assert c.get(f"{API}/docs").status_code == 404  # disabled by design (F-022)


def test_every_route_documented_status_and_schema(env):
    c = env.client

    # ---- campaigns ----
    camp = ok(env.post("campaigns", {"song_title": "Contract", "artist_name": "QA"}), 201, CampaignOut)
    assert camp.status == "DRAFT" and camp.has_track is False
    cid = camp.id
    lst = ok(c.get(f"{API}/campaigns"), 200, CampaignList)
    assert lst.items[0].id == cid  # newest first
    ok(c.get(f"{API}/campaigns/{cid}"), 200, CampaignOut)
    upd = ok(env.patch(f"campaigns/{cid}", {"genre": "house", "objective": None}), 200, CampaignOut)
    assert upd.genre == "house"

    # ---- pre-conditions (409) ----
    err(c.get(f"{API}/campaigns/{cid}/track"), 404, "not_found")
    err(env.post(f"campaigns/{cid}/analyze"), 409, "conflict")
    err(env.post(f"campaigns/{cid}/run", {}), 409, "conflict")
    err(env.post(f"campaigns/{cid}/concepts", {}), 409, "conflict")
    err(c.get(f"{API}/campaigns/{cid}/report"), 409, "conflict")

    # ---- track ----
    tr = ok(env.upload(cid), 201, TrackOut)
    assert tr.audio_url == f"/api/v1/campaigns/{cid}/track/audio"
    ok(c.get(f"{API}/campaigns/{cid}/track"), 200, TrackOut)
    r = c.get(tr.audio_url)
    ok(r, 200)
    assert r.headers["content-type"] == "audio/wav" and r.headers.get("accept-ranges") == "bytes"
    r = c.get(tr.audio_url, headers={"Range": "bytes=100-199"})
    ok(r, 206)
    assert r.headers["content-range"].startswith("bytes 100-199/") and len(r.content) == 100

    # ---- assets ----
    asset = ok(env.post(f"campaigns/{cid}/assets", files={"file": ("cover.png", _png(), "image/png")}), 201,
               MediaAssetOut)
    assets = ok(c.get(f"{API}/campaigns/{cid}/assets"), 200, MediaAssetList)
    assert [a.id for a in assets.items] == [asset.id]
    r = c.get(asset.content_url)
    ok(r, 200)
    assert r.headers["content-type"].startswith("image/")
    ok(c.get(asset.content_url, headers={"Range": "bytes=0-9"}), 206)
    ok(env.delete(f"assets/{asset.id}"), 204)
    err(c.get(asset.content_url), 404, "not_found")

    # ---- analysis ----
    err(c.get(f"{API}/campaigns/{cid}/analysis"), 404, "not_found")
    job = ok(env.post(f"campaigns/{cid}/analyze"), 202, JobOut)
    assert job.type == "ANALYZE"
    ok(c.get(f"{API}/jobs/{job.id}"), 200, JobOut)
    assert env.wait_job(job.id)["status"] == "SUCCEEDED"
    ok(c.get(f"{API}/campaigns/{cid}/analysis"), 200, AnalysisOut)

    # ---- segments ----
    segs = ok(c.get(f"{API}/campaigns/{cid}/segments"), 200, SegmentList)
    assert segs.items
    custom = ok(env.post(f"campaigns/{cid}/segments", {"start_s": 10, "end_s": 22}), 201, SegmentOut)
    assert custom.segment_type == "CUSTOM" and custom.user_adjusted
    adj = ok(env.patch(f"segments/{custom.id}", {"start_s": 12, "end_s": 24}), 200, SegmentOut)
    assert (adj.start_s, adj.end_s) == (12, 24)
    ok(env.delete(f"segments/{custom.id}"), 204)
    err(env.patch(f"segments/{custom.id}", {"start_s": 12, "end_s": 24}), 404, "not_found")

    # ---- concepts ----
    job = ok(env.post(f"campaigns/{cid}/concepts", {"count": 3}), 202, JobOut)
    assert env.wait_job(job.id)["status"] == "SUCCEEDED"
    err(env.post(f"campaigns/{cid}/concepts", {}), 409, "conflict")  # exist and replace_existing=false
    cs = ok(c.get(f"{API}/campaigns/{cid}/concepts"), 200, ConceptsOut)
    assert len(cs.concepts) == 3 and cs.audiences and cs.formats
    k = cs.concepts[0]
    ok(c.get(f"{API}/concepts/{k.id}"), 200, ConceptOut)
    edited = ok(env.patch(f"concepts/{k.id}", {"caption": "Edited caption for the contract test"}), 200, ConceptOut)
    assert edited.version == k.version + 1 and edited.generation_mode == "USER_EDITED"
    err(env.delete(f"segments/{k.segment_id}"), 409, "conflict")  # referenced by a concept
    job = ok(env.post(f"concepts/{cs.concepts[1].id}/regenerate"), 202, JobOut)
    assert job.target_id == cs.concepts[1].id
    regen = env.wait_job(job.id)
    assert regen["status"] in ("SUCCEEDED", "FAILED")
    if regen["status"] == "FAILED":  # documented: 409-class `no_distinct_concept` when the library runs out
        assert regen["error_code"] == "no_distinct_concept"

    # ---- render / videos ----
    job = ok(env.post(f"concepts/{k.id}/render", {"quality": "preview"}), 202, JobOut)
    assert job.type == "RENDER_VIDEO" and job.target_id == k.id
    assert env.wait_job(job.id)["status"] == "SUCCEEDED"
    jl = ok(env.post(f"campaigns/{cid}/videos", {"quality": "preview"}), 202, JobList)
    assert {j.target_id for j in jl.items} == {x.id for x in cs.concepts} - {k.id}
    env.wait_idle(cid)
    ok(env.post(f"campaigns/{cid}/videos", {"quality": "preview"}), 200, JobList)  # nothing left: 200 + []
    vids = ok(c.get(f"{API}/campaigns/{cid}/videos"), 200, VideoList)
    assert len(vids.items) == 3 and all(v.status == "READY" for v in vids.items)
    v = vids.items[0]
    ok(c.get(f"{API}/videos/{v.id}"), 200, VideoOut)
    r = c.get(v.stream_url)
    ok(r, 200)
    assert r.headers["content-type"] == "video/mp4" and "attachment" not in r.headers.get("content-disposition", "")
    r = c.get(v.stream_url, headers={"Range": "bytes=0-1023"})
    ok(r, 206)
    assert r.headers["content-range"].startswith("bytes 0-1023/")
    r = c.get(v.download_url)
    ok(r, 200)
    assert r.headers["content-disposition"].startswith("attachment")
    r = c.get(v.thumbnail_url)
    ok(r, 200)
    assert r.headers["content-type"] == "image/jpeg"

    # ---- run / jobs / report ----
    run = ok(env.post(f"campaigns/{cid}/run", {"quality": "preview"}), 202, JobOut)
    assert run.type == "RUN_PIPELINE"
    assert env.wait_job(run.id)["status"] == "SUCCEEDED"
    jobs = ok(c.get(f"{API}/campaigns/{cid}/jobs"), 200, JobList)
    created = [j.created_at for j in jobs.items]
    assert created == sorted(created, reverse=True)  # newest first
    ok(c.get(f"{API}/campaigns/{cid}/jobs?active=true"), 200, JobList)
    err(env.post(f"jobs/{run.id}/retry"), 409, "conflict")  # only FAILED/CANCELED
    err(env.post(f"jobs/{run.id}/cancel"), 409, "conflict")  # already finished
    ok(c.get(f"{API}/campaigns/{cid}/report"), 200, ReportOut)

    # ---- cancel a queued/running job -> 200 JobOut ----
    run = ok(env.post(f"campaigns/{cid}/run", {"quality": "preview", "force": True}), 202, JobOut)
    canceled = ok(env.post(f"jobs/{run.id}/cancel"), 200, JobOut)
    assert canceled.status in ("CANCELED", "RUNNING")
    assert env.wait_job(run.id)["status"] == "CANCELED"
    env.wait_idle(cid)
    retried = ok(env.post(f"jobs/{run.id}/retry"), 202, JobOut)  # CANCELED -> new attempt
    assert retried.id != run.id
    assert env.wait_job(retried.id)["status"] == "SUCCEEDED"
    env.wait_idle(cid)

    # ---- delete ----
    ok(env.delete(f"campaigns/{cid}"), 204)
    err(c.get(f"{API}/campaigns/{cid}"), 404, "not_found")


def test_delete_campaign_while_running_is_409(env, monkeypatch):
    """DELETE /campaigns/{id} -> 409 while a job is RUNNING (analysis held open by an event)."""
    release, started = threading.Event(), threading.Event()
    real = env.engines.music.analyze

    def held(*a, **kw):
        started.set()
        assert release.wait(60)
        return real(*a, **kw)

    monkeypatch.setattr(env.engines.music, "analyze", held)
    c = env.create_campaign()
    assert env.upload(c["id"]).status_code == 201
    job = env.post(f"campaigns/{c['id']}/analyze").json()
    try:
        assert started.wait(30)
        assert env.client.get(f"{API}/jobs/{job['id']}").json()["status"] == "RUNNING"
        err(env.delete(f"campaigns/{c['id']}"), 409, "conflict")
    finally:
        release.set()
    assert env.wait_job(job["id"])["status"] == "SUCCEEDED"
    env.wait_idle(c["id"])
    assert env.delete(f"campaigns/{c['id']}").status_code == 204


@pytest.mark.parametrize("path", [
    "campaigns/not-an-id", "campaigns/" + "0" * 32, "campaigns/" + "A" * 32, "jobs/" + "f" * 32,
    "videos/" + "e" * 32, "concepts/zz", "videos/" + "e" * 32 + "/download", "assets/" + "1" * 32 + "/content",
])
def test_unknown_or_malformed_ids_are_404_envelopes(env, path):
    err(env.client.get(f"{API}/{path}"), 404, "not_found")


def test_mutation_guards_and_error_envelopes(env):
    c = env.client
    # missing X-Soundseed-Client
    err(c.post(f"{API}/campaigns", json={"song_title": "x", "artist_name": "y"}), 403, "forbidden_client")
    # disallowed Origin
    err(c.post(f"{API}/campaigns", json={"song_title": "x", "artist_name": "y"},
               headers={"X-Soundseed-Client": "web", "Origin": "http://evil.example"}), 403, "forbidden_origin")
    # wrong content type
    err(c.post(f"{API}/campaigns", content=b"song_title=x", headers={"X-Soundseed-Client": "web",
                                                                       "Content-Type": "text/plain"}),
        415, "unsupported_media_type")
    # validation error with details
    body = err(env.post("campaigns", {"song_title": "", "artist_name": "y", "desired_video_count": 9}), 422,
               "validation_error")
    assert body.error.details
    # unknown field is rejected (StrictModel)
    err(env.post("campaigns", {"song_title": "x", "artist_name": "y", "is_admin": True}), 422, "validation_error")
    # upload that is not audio (content validated, not extension)
    cid = env.create_campaign()["id"]
    err(env.upload(cid, data=b"\x89PNG\r\n\x1a\n" + b"0" * 2000, name="song.mp3", mime="audio/mpeg"), 422,
        "unsupported_media")
    # upload without multipart
    err(c.post(f"{API}/campaigns/{cid}/track", content=b"RIFF", headers={"X-Soundseed-Client": "web",
                                                                          "Content-Type": "audio/wav"}),
        415, "unsupported_media_type")
    # segment outside contract limits
    err(env.post(f"campaigns/{cid}/segments", {"start_s": 0, "end_s": 2}), 422, "validation_error")
    assert env.delete(f"campaigns/{cid}").status_code == 204
