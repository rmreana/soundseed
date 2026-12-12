"""backend-2 (phase 6): PATCH serializer warning, stale-video status note, evaluation refresh, canceled
re-render keeps the previous video, visual add/delete marks rendered concepts stale."""
from __future__ import annotations

import threading
import time
import warnings

from .conftest import PNG, H, ready_campaign, wait_idle, wait_job


def rendered_campaign(client) -> tuple[dict, list[dict]]:
    c = ready_campaign(client)
    r = client.post(f"/api/v1/campaigns/{c['id']}/videos", json={}, headers=H)
    assert r.status_code == 202
    wait_idle(client, c["id"])
    camp = client.get(f"/api/v1/campaigns/{c['id']}").json()
    assert camp["status"] == "COMPLETED" and camp["status_message"] is None
    return c, client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"]


def campaign(client, cid):
    return client.get(f"/api/v1/campaigns/{cid}").json()


# ---- item 3 ---------------------------------------------------------------------------------------
def test_concept_patch_emits_no_serializer_warning(client):
    c = ready_campaign(client)
    concept = client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"][0]
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a PydanticSerializationUnexpectedValue warning would fail the request
        r = client.patch(f"/api/v1/concepts/{concept['id']}", json={"title": "Edited"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["generation_mode"] == "USER_EDITED"


# ---- item 5 ---------------------------------------------------------------------------------------
def test_stale_video_note_set_and_cleared_by_rerender(client):
    c, concepts = rendered_campaign(client)
    cid = c["id"]
    r = client.patch(f"/api/v1/concepts/{concepts[0]['id']}", json={"title": "Edited"}, headers=H)
    assert r.status_code == 200 and r.json()["stale_video"] is True
    camp = campaign(client, cid)
    assert camp["status"] == "COMPLETED"
    assert camp["status_message"] == "1 concept changed since its video was rendered — re-render to update."

    # regenerate a second concept -> note counts both
    j = client.post(f"/api/v1/concepts/{concepts[1]['id']}/regenerate", headers=H).json()
    assert wait_job(client, j["id"])["status"] == "SUCCEEDED"
    camp = campaign(client, cid)
    assert camp["status"] == "COMPLETED" and camp["status_message"].startswith("2 concepts changed")

    # render-all renders exactly the stale concepts, then the note is cleared
    r = client.post(f"/api/v1/campaigns/{cid}/videos", json={}, headers=H)
    assert r.status_code == 202
    assert sorted(j["target_id"] for j in r.json()["items"]) == sorted([concepts[0]["id"], concepts[1]["id"]])
    wait_idle(client, cid)
    camp = campaign(client, cid)
    assert camp["status"] == "COMPLETED" and camp["status_message"] is None
    assert not any(x["stale_video"] for x in client.get(f"/api/v1/campaigns/{cid}/concepts").json()["concepts"])
    # nothing left to render
    assert client.post(f"/api/v1/campaigns/{cid}/videos", json={}, headers=H).status_code == 200


def test_segment_edit_marks_dependent_video_stale_in_status(client):
    c, concepts = rendered_campaign(client)
    seg_id = concepts[0]["segment_id"]
    seg = next(s for s in client.get(f"/api/v1/campaigns/{c['id']}/segments").json()["items"] if s["id"] == seg_id)
    r = client.patch(f"/api/v1/segments/{seg_id}", json={"start_s": seg["start_s"], "end_s": seg["end_s"]}, headers=H)
    assert r.status_code == 200, r.text
    assert "re-render to update" in (campaign(client, c["id"])["status_message"] or "")


# ---- item 6 ---------------------------------------------------------------------------------------
def test_report_refreshes_outdated_evaluations(client):
    c, concepts = rendered_campaign(client)
    ev = client.engines.evaluation
    calls: list[tuple[str, tuple[str, ...]]] = []
    original = ev.evaluate

    def counting(request, spend=None):
        assert spend is None  # refresh never authorizes external calls
        calls.append((request.concept.id, tuple(x.title for x in request.all_concepts)))
        return original(request, spend)

    ev.evaluate = counting
    assert client.get(f"/api/v1/campaigns/{c['id']}/report").status_code == 200
    assert calls == []  # evaluations are current: nothing re-run

    time.sleep(0.01)
    r = client.patch(f"/api/v1/concepts/{concepts[0]['id']}", json={"title": "Fresh title"}, headers=H)
    assert r.status_code == 200
    assert client.get(f"/api/v1/campaigns/{c['id']}/report").status_code == 200
    refreshed = {cid for cid, _ in calls}
    # the edited concept's video is stale (old content) -> not re-evaluated; the others see the new set
    assert refreshed == {x["id"] for x in concepts[1:]}
    assert all("Fresh title" in titles for _, titles in calls)

    calls.clear()
    assert client.get(f"/api/v1/campaigns/{c['id']}/report").status_code == 200
    assert calls == []  # refreshed evaluations are now current


# ---- manager item A: canceled re-render ------------------------------------------------------------
def test_canceled_rerender_keeps_previous_ready_video(client):
    c, concepts = rendered_campaign(client)
    cid, target = c["id"], concepts[0]["id"]
    before = {v["concept_id"]: v["id"] for v in client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]}
    started = threading.Event()
    video = client.engines.video
    original = video.render

    def blocking(request, progress=None, spend=None):
        started.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            progress(0.1, "rendering")  # raises once cancel is requested
            time.sleep(0.02)
        return original(request, progress, spend)

    video.render = blocking
    job = client.post(f"/api/v1/concepts/{target}/render", json={}, headers=H).json()
    assert started.wait(5)
    assert client.post(f"/api/v1/jobs/{job['id']}/cancel", headers=H).status_code in (200, 202)
    assert wait_job(client, job["id"])["status"] == "CANCELED"
    video.render = original
    wait_idle(client, cid)

    items = client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]
    current = {v["concept_id"]: v for v in items}
    assert current[target]["id"] == before[target] and current[target]["status"] == "READY"
    camp = campaign(client, cid)
    assert camp["status"] == "COMPLETED" and camp["status_message"] is None


def test_failed_rerender_does_not_hide_previous_ready_video(client):
    c, concepts = rendered_campaign(client)
    cid, target = c["id"], concepts[0]
    before = {v["concept_id"]: v["id"] for v in client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]}
    client.engines.video.fail_titles.add(target["title"])
    job = client.post(f"/api/v1/concepts/{target['id']}/render", json={}, headers=H).json()
    assert wait_job(client, job["id"])["status"] == "FAILED"
    wait_idle(client, cid)
    current = {v["concept_id"]: v for v in client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"]}
    assert current[target["id"]]["id"] == before[target["id"]] and current[target["id"]]["status"] == "READY"
    assert campaign(client, cid)["status"] == "COMPLETED"


def test_canceled_first_render_leaves_concept_unrendered_not_failed(client):
    c = ready_campaign(client)
    cid = c["id"]
    concept = client.get(f"/api/v1/campaigns/{cid}/concepts").json()["concepts"][0]
    started = threading.Event()

    def blocking(request, progress=None, spend=None):
        started.set()
        while True:
            progress(0.1, "rendering")
            time.sleep(0.02)

    client.engines.video.render = blocking
    job = client.post(f"/api/v1/concepts/{concept['id']}/render", json={}, headers=H).json()
    assert started.wait(5)
    client.post(f"/api/v1/jobs/{job['id']}/cancel", headers=H)
    assert wait_job(client, job["id"])["status"] == "CANCELED"
    wait_idle(client, cid)
    assert client.get(f"/api/v1/campaigns/{cid}/videos").json()["items"] == []
    assert campaign(client, cid)["status"] == "CONCEPTS_READY"


# ---- manager item B: visuals added/removed ---------------------------------------------------------
def test_asset_add_and_delete_mark_rendered_concepts_stale(client):
    c, concepts = rendered_campaign(client)
    cid = c["id"]
    r = client.post(f"/api/v1/campaigns/{cid}/assets", files={"file": ("a.png", PNG, "image/png")}, headers=H)
    assert r.status_code == 201, r.text
    asset_id = r.json()["id"]
    after = client.get(f"/api/v1/campaigns/{cid}/concepts").json()["concepts"]
    assert all(x["stale_video"] for x in after)
    assert campaign(client, cid)["status_message"].startswith(f"{len(concepts)} concepts changed")

    r = client.post(f"/api/v1/campaigns/{cid}/videos", json={}, headers=H)
    assert r.status_code == 202 and len(r.json()["items"]) == len(concepts)
    wait_idle(client, cid)
    assert not any(x["stale_video"] for x in client.get(f"/api/v1/campaigns/{cid}/concepts").json()["concepts"])
    assert campaign(client, cid)["status_message"] is None

    assert client.delete(f"/api/v1/assets/{asset_id}", headers=H).status_code == 204
    assert all(x["stale_video"] for x in client.get(f"/api/v1/campaigns/{cid}/concepts").json()["concepts"])


def test_asset_add_before_any_render_marks_nothing_stale(client):
    c = ready_campaign(client)
    r = client.post(f"/api/v1/campaigns/{c['id']}/assets", files={"file": ("a.png", PNG, "image/png")}, headers=H)
    assert r.status_code == 201
    assert not any(x["stale_video"] for x in client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"])
