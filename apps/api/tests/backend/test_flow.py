"""End-to-end API flow with fake engines, by polling real job state."""
from __future__ import annotations

from .conftest import (
    AUDIO,
    PNG,
    H,
    create_campaign,
    ready_campaign,
    upload_track,
    wait_idle,
    wait_job,
)


def test_full_flow_create_upload_analyze_concepts_render_download_report(client):
    c = create_campaign(client, desired_video_count=3)
    cid = c["id"]
    assert c["status"] == "DRAFT" and c["has_track"] is False

    r = upload_track(client, cid)
    assert r.status_code == 201, r.text
    track = r.json()
    assert track["original_filename"] == "song.mp3"
    assert track["audio_url"] == f"/api/v1/campaigns/{cid}/track/audio"
    assert client.get(f"/api/v1/campaigns/{cid}").json()["status"] == "TRACK_UPLOADED"
    assert client.get(f"/api/v1/campaigns/{cid}/track").status_code == 200
    audio = client.get(track["audio_url"])
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/wav"
    part = client.get(track["audio_url"], headers={"Range": "bytes=0-3"})
    assert part.status_code == 206 and part.content == b"RIFF"

    assert client.get(f"/api/v1/campaigns/{cid}/analysis").status_code == 404
    r = client.post(f"/api/v1/campaigns/{cid}/analyze", headers=H)
    assert r.status_code == 202
    job = wait_job(client, r.json()["id"])
    assert job["status"] == "SUCCEEDED" and job["progress"] == 1.0
    assert client.get(f"/api/v1/campaigns/{cid}").json()["status"] == "ANALYSIS_COMPLETE"
    analysis = client.get(f"/api/v1/campaigns/{cid}/analysis").json()
    assert analysis["result"]["bpm"] == 120
    segs = client.get(f"/api/v1/campaigns/{cid}/segments").json()["items"]
    assert [s["score"] for s in segs] == sorted([s["score"] for s in segs], reverse=True)
    assert segs[0]["preview_url"].startswith(f"/api/v1/campaigns/{cid}/track/audio#t=")

    r = client.post(f"/api/v1/campaigns/{cid}/concepts", json={}, headers=H)
    assert r.status_code == 202
    assert wait_job(client, r.json()["id"])["status"] == "SUCCEEDED"
    concepts = client.get(f"/api/v1/campaigns/{cid}/concepts").json()
    assert len(concepts["concepts"]) == 3 and len(concepts["audiences"]) == 3
    assert {f["id"] for f in concepts["formats"]} >= {x["format_id"] for x in concepts["concepts"]}
    assert client.get(f"/api/v1/campaigns/{cid}").json()["status"] == "CONCEPTS_READY"

    r = client.post(f"/api/v1/campaigns/{cid}/videos", json={"quality": "preview"}, headers=H)
    assert r.status_code == 202 and len(r.json()["items"]) == 3
    for j in r.json()["items"]:
        assert wait_job(client, j["id"])["status"] == "SUCCEEDED"
    wait_idle(client, cid)
    videos = client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]
    assert len(videos) == 3 and all(v["status"] == "READY" for v in videos)
    v = videos[0]
    assert v["evaluation"]["overall_score"] == 70
    assert "no generative AI" in v["generation_summary"]
    assert v["quality"] == "preview"

    dl = client.get(v["download_url"])
    assert dl.status_code == 200 and dl.headers["content-type"] == "video/mp4"
    assert dl.headers["content-disposition"] == 'attachment; filename="neon-nights-video-1.mp4"'
    assert dl.content.startswith(b"\x00\x00\x00\x18ftyp")
    st = client.get(v["stream_url"], headers={"Range": "bytes=0-7"})
    assert st.status_code == 206 and st.headers["content-disposition"] == "inline"
    assert client.get(v["thumbnail_url"]).headers["content-type"] == "image/jpeg"

    camp = client.get(f"/api/v1/campaigns/{cid}").json()
    assert camp["status"] == "COMPLETED" and camp["video_count"] == 3 and camp["concept_count"] == 3
    assert camp["thumbnail_url"]

    rep = client.get(f"/api/v1/campaigns/{cid}/report")
    assert rep.status_code == 200, rep.text
    report = rep.json()["report"]
    assert report["videos_ready"] == 3 and report["concepts_total"] == 3
    assert report["processing_seconds"] >= 0


def test_report_409_before_any_video(client):
    c = ready_campaign(client)
    r = client.get(f"/api/v1/campaigns/{c['id']}/report")
    assert r.status_code == 409 and r.json()["error"]["code"] == "conflict"


def test_run_pipeline_completes(client):
    c = create_campaign(client, desired_video_count=2)
    upload_track(client, c["id"])
    r = client.post(f"/api/v1/campaigns/{c['id']}/run", json={}, headers=H)
    assert r.status_code == 202
    job = wait_job(client, r.json()["id"], timeout=20)
    assert job["status"] == "SUCCEEDED", job
    wait_idle(client, c["id"])
    camp = client.get(f"/api/v1/campaigns/{c['id']}").json()
    assert camp["status"] == "COMPLETED" and camp["video_count"] == 2
    jobs = client.get(f"/api/v1/campaigns/{c['id']}/jobs").json()["items"]
    children = [j for j in jobs if j["parent_job_id"] == job["id"]]
    assert {j["type"] for j in children} == {"ANALYZE", "GENERATE_CONCEPTS", "RENDER_VIDEO"}

    # second run reuses every completed stage
    calls = client.engines.music.analyze_calls
    r = client.post(f"/api/v1/campaigns/{c['id']}/run", json={}, headers=H)
    assert wait_job(client, r.json()["id"])["status"] == "SUCCEEDED"
    assert client.engines.music.analyze_calls == calls
    assert client.engines.video.render_calls == 2


def test_run_pipeline_partial_then_retry_recovers(client):
    c = create_campaign(client, desired_video_count=3)
    cid = c["id"]
    upload_track(client, cid)
    client.engines.video.fail_titles = {"Concept 1-1"}
    job = wait_job(client, client.post(f"/api/v1/campaigns/{cid}/run", json={}, headers=H).json()["id"], timeout=20)
    wait_idle(client, cid)
    assert job["status"] == "SUCCEEDED" and job["stage"].startswith("Partially completed")
    camp = client.get(f"/api/v1/campaigns/{cid}").json()
    assert camp["status"] == "PARTIALLY_COMPLETED"
    assert "2 of 3" in camp["status_message"]
    failed_jobs = [j for j in client.get(f"/api/v1/campaigns/{cid}/jobs").json()["items"]
                   if j["type"] == "RENDER_VIDEO" and j["status"] == "FAILED"]
    assert len(failed_jobs) == 1
    assert failed_jobs[0]["error_code"] == "render_failed"
    assert "fake render failure" not in failed_jobs[0]["error_message"]  # fixed message map (F-015)
    vids = client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]
    assert sorted(v["status"] for v in vids) == ["FAILED", "READY", "READY"]

    client.engines.video.fail_titles = set()
    r = client.post(f"/api/v1/jobs/{failed_jobs[0]['id']}/retry", headers=H)
    assert r.status_code == 202
    assert wait_job(client, r.json()["id"])["status"] == "SUCCEEDED"
    wait_idle(client, cid)
    assert client.get(f"/api/v1/campaigns/{cid}").json()["status"] == "COMPLETED"


def test_rerender_concept_recovers(client):
    c = ready_campaign(client)
    cid = c["id"]
    client.engines.video.fail_all = True
    for j in client.post(f"/api/v1/campaigns/{cid}/videos", json={}, headers=H).json()["items"]:
        wait_job(client, j["id"])
    wait_idle(client, cid)
    camp = client.get(f"/api/v1/campaigns/{cid}").json()
    assert camp["status"] == "FAILED" and camp["status_message"]
    client.engines.video.fail_all = False
    for concept in client.get(f"/api/v1/campaigns/{cid}/concepts").json()["concepts"]:
        r = client.post(f"/api/v1/concepts/{concept['id']}/render", json={}, headers=H)
        assert r.status_code == 202
        wait_job(client, r.json()["id"])
    wait_idle(client, cid)
    assert client.get(f"/api/v1/campaigns/{cid}").json()["status"] == "COMPLETED"


def test_regenerate_concept_in_place(client):
    c = ready_campaign(client)
    concepts = client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"]
    target = concepts[1]
    r = client.post(f"/api/v1/concepts/{target['id']}/regenerate", headers=H)
    assert r.status_code == 202 and r.json()["target_id"] == target["id"]
    assert wait_job(client, r.json()["id"])["status"] == "SUCCEEDED"
    after = client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"]
    assert [x["id"] for x in after] == [x["id"] for x in concepts]
    new = after[1]
    assert new["version"] == 2 and new["title"] != target["title"]
    assert after[0] == concepts[0]


def test_concept_patch_validates_and_marks_user_edited(client):
    c = ready_campaign(client)
    concept = client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"][0]
    wait_job(client, client.post(f"/api/v1/concepts/{concept['id']}/render", json={}, headers=H).json()["id"])
    r = client.patch(f"/api/v1/concepts/{concept['id']}", json={"title": "My edit", "hashtags": ["#mine"]}, headers=H)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["generation_mode"] == "USER_EDITED" and out["version"] == 2 and out["stale_video"] is True
    # invalid: unknown segment -> 422
    r = client.patch(f"/api/v1/concepts/{concept['id']}", json={"segment_id": "a" * 32}, headers=H)
    assert r.status_code == 422
    # unknown asset pin -> 422
    scenes = out["scenes"]
    scenes[0]["asset_id"] = "b" * 32
    r = client.patch(f"/api/v1/concepts/{concept['id']}", json={"scenes": scenes}, headers=H)
    assert r.status_code == 422
    # null for a non-nullable field -> 422
    assert client.patch(f"/api/v1/concepts/{concept['id']}", json={"title": None}, headers=H).status_code == 422


def test_segments_custom_patch_delete(client):
    c = ready_campaign(client)
    cid = c["id"]
    r = client.post(f"/api/v1/campaigns/{cid}/segments", json={"start_s": 20, "end_s": 32}, headers=H)
    assert r.status_code == 201, r.text
    seg = r.json()
    assert seg["segment_type"] == "CUSTOM" and seg["user_adjusted"] is True
    # beyond the track end -> 422
    r = client.post(f"/api/v1/campaigns/{cid}/segments", json={"start_s": 50, "end_s": 70}, headers=H)
    assert r.status_code == 422
    # too short (contract) -> 422
    assert client.post(f"/api/v1/campaigns/{cid}/segments", json={"start_s": 1, "end_s": 2},
                       headers=H).status_code == 422
    r = client.patch(f"/api/v1/segments/{seg['id']}", json={"start_s": 21, "end_s": 33}, headers=H)
    assert r.status_code == 200 and r.json()["id"] == seg["id"] and r.json()["start_s"] == 21
    assert client.delete(f"/api/v1/segments/{seg['id']}", headers=H).status_code == 204
    # a segment used by a concept cannot be deleted
    used = client.get(f"/api/v1/campaigns/{cid}/concepts").json()["concepts"][0]["segment_id"]
    assert client.delete(f"/api/v1/segments/{used}", headers=H).status_code == 409


def test_segment_patch_marks_concepts_stale(client):
    c = ready_campaign(client)
    concept = client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"][0]
    wait_job(client, client.post(f"/api/v1/concepts/{concept['id']}/render", json={}, headers=H).json()["id"])
    assert client.get(f"/api/v1/concepts/{concept['id']}").json()["stale_video"] is False
    seg = client.get(f"/api/v1/campaigns/{c['id']}/segments").json()["items"]
    seg = next(s for s in seg if s["id"] == concept["segment_id"])
    r = client.patch(f"/api/v1/segments/{seg['id']}", json={"start_s": seg["start_s"] + 1,
                                                             "end_s": seg["end_s"] + 1}, headers=H)
    assert r.status_code == 200
    assert client.get(f"/api/v1/concepts/{concept['id']}").json()["stale_video"] is True


def test_track_replace_invalidates_downstream(client):
    c = ready_campaign(client)
    cid = c["id"]
    assert upload_track(client, cid, name="v2.wav").status_code == 201
    camp = client.get(f"/api/v1/campaigns/{cid}").json()
    assert camp["status"] == "TRACK_UPLOADED" and camp["concept_count"] == 0
    assert client.get(f"/api/v1/campaigns/{cid}/analysis").status_code == 404
    assert client.get(f"/api/v1/campaigns/{cid}/segments").json()["items"] == []


def test_assets_upload_list_content_delete(client):
    c = create_campaign(client)
    cid = c["id"]
    r = client.post(f"/api/v1/campaigns/{cid}/assets", files={"file": ("pic.png", PNG, "image/png")}, headers=H)
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["kind"] == "IMAGE" and a["original_filename"] == "pic.png"
    assert client.get(f"/api/v1/campaigns/{cid}/assets").json()["items"][0]["id"] == a["id"]
    content = client.get(a["content_url"])
    assert content.status_code == 200 and content.headers["content-type"] == "image/png"
    assert content.headers["x-content-type-options"] == "nosniff"
    # invalid content is rejected by content, not extension
    r = client.post(f"/api/v1/campaigns/{cid}/assets", files={"file": ("x.png", AUDIO, "image/png")}, headers=H)
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_media"
    assert client.delete(f"/api/v1/assets/{a['id']}", headers=H).status_code == 204
    assert client.get(a["content_url"]).status_code == 404


def test_campaign_crud(client):
    c = create_campaign(client, lyrics="la la\nla")
    cid = c["id"]
    r = client.patch(f"/api/v1/campaigns/{cid}", json={"genre": "pop", "lyrics": None}, headers=H)
    assert r.status_code == 200 and r.json()["genre"] == "pop" and r.json()["lyrics"] is None
    assert client.patch(f"/api/v1/campaigns/{cid}", json={"song_title": None}, headers=H).status_code == 422
    create_campaign(client, song_title="Second")
    items = client.get("/api/v1/campaigns").json()["items"]
    assert items[0]["song_title"] == "Second"
    upload_track(client, cid)
    storage = client.rt.storage.root / cid
    assert storage.exists()
    assert client.delete(f"/api/v1/campaigns/{cid}", headers=H).status_code == 204
    assert client.get(f"/api/v1/campaigns/{cid}").status_code == 404
    assert not storage.exists()


def test_formats_health_capabilities(client):
    assert client.get("/api/v1/health").json() == {"status": "ok", "version": "0.1.0", "demo_mode": True}
    assert len(client.get("/api/v1/formats").json()) == 3
    caps = client.get("/api/v1/capabilities").json()
    assert caps["auth"] == "none-local-only" and caps["paid_generation_enabled"] is False
    assert any("DEMO_TEMPLATE" in n for n in caps["notices"])
    assert any("not predictions" in n for n in caps["notices"])
    assert client.get("/api/v1/openapi.json").status_code == 200
    assert client.get("/api/v1/docs").status_code == 404  # no CDN docs UI (F-022)
