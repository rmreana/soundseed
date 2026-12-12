"""Job queue: dedup, idempotency, cancel, retry policy, startup recovery, queue cap."""
from __future__ import annotations

import threading
import time

from app.main import create_app
from app.models import ProcessingJob, make_engine, make_session_factory
from app.utils.clock import utcnow
from fastapi.testclient import TestClient

from .conftest import (
    H,
    create_campaign,
    make_engines,
    make_settings,
    ready_campaign,
    upload_track,
    wait_job,
)


def _gated_client(tmp_path, **overrides):
    engines = make_engines()
    engines.music.gate = threading.Event()
    app = create_app(make_settings(tmp_path, **overrides), engines)
    return app, engines


def test_duplicate_analyze_returns_same_active_job(tmp_path):
    app, engines = _gated_client(tmp_path)
    with TestClient(app) as client:
        c = create_campaign(client)
        upload_track(client, c["id"])
        r1 = client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H)
        r2 = client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H)
        assert r1.status_code == 202 and r2.status_code == 200
        assert r1.json()["id"] == r2.json()["id"]
        # campaign shows ANALYZING while it runs, with real progress
        deadline = time.monotonic() + 5
        while client.get(f"/api/v1/jobs/{r1.json()['id']}").json()["status"] != "RUNNING":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert client.get(f"/api/v1/campaigns/{c['id']}").json()["status"] == "ANALYZING"
        engines.music.gate.set()
        assert wait_job(client, r1.json()["id"])["status"] == "SUCCEEDED"
        r3 = client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H)
        assert r3.status_code == 202 and r3.json()["id"] != r1.json()["id"]
        wait_job(client, r3.json()["id"])


def test_duplicate_render_returns_same_active_job(tmp_path):
    app, engines = _gated_client(tmp_path, max_concurrent_jobs=1)  # render stays queued behind the blocker
    engines.music.gate.set()
    with TestClient(app) as client:
        c = ready_campaign(client)
        concept = client.get(f"/api/v1/campaigns/{c['id']}/concepts").json()["concepts"][0]
        # hold the worker busy with an analyze so the render stays queued
        engines.music.gate.clear()
        other = create_campaign(client)
        upload_track(client, other["id"])
        blockers = [client.post(f"/api/v1/campaigns/{other['id']}/analyze", headers=H).json()]
        r1 = client.post(f"/api/v1/concepts/{concept['id']}/render", json={}, headers=H)
        r2 = client.post(f"/api/v1/concepts/{concept['id']}/render", json={}, headers=H)
        assert r1.status_code == 202 and r2.status_code == 200 and r1.json()["id"] == r2.json()["id"]
        engines.music.gate.set()
        for j in blockers + [r1.json()]:
            wait_job(client, j["id"])


def test_idempotency_key(client):
    c = create_campaign(client)
    upload_track(client, c["id"])
    hdr = {**H, "Idempotency-Key": "abc-123"}
    r1 = client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=hdr)
    assert r1.status_code == 202
    wait_job(client, r1.json()["id"])
    r2 = client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=hdr)
    assert r2.status_code == 200 and r2.json()["id"] == r1.json()["id"]
    # same key, different request -> conflict
    r3 = client.post(f"/api/v1/campaigns/{c['id']}/run", json={}, headers=hdr)
    assert r3.status_code == 409
    assert client.post(f"/api/v1/campaigns/{c['id']}/analyze",
                       headers={**H, "Idempotency-Key": "x" * 65}).status_code == 400


def test_preconditions_409(client):
    c = create_campaign(client)
    assert client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H).status_code == 409
    assert client.post(f"/api/v1/campaigns/{c['id']}/concepts", json={}, headers=H).status_code == 409
    assert client.post(f"/api/v1/campaigns/{c['id']}/run", json={}, headers=H).status_code == 409
    rc = ready_campaign(client)
    r = client.post(f"/api/v1/campaigns/{rc['id']}/concepts", json={}, headers=H)
    assert r.status_code == 409  # exists, replace_existing false
    r = client.post(f"/api/v1/campaigns/{rc['id']}/concepts", json={"replace_existing": True, "count": 2}, headers=H)
    assert r.status_code == 202
    wait_job(client, r.json()["id"])
    assert len(client.get(f"/api/v1/campaigns/{rc['id']}/concepts").json()["concepts"]) == 2


def test_cancel_queued_and_running(tmp_path):
    app, engines = _gated_client(tmp_path, max_concurrent_jobs=1)
    with TestClient(app) as client:
        a = create_campaign(client)
        b = create_campaign(client)
        upload_track(client, a["id"])
        upload_track(client, b["id"])
        running = client.post(f"/api/v1/campaigns/{a['id']}/analyze", headers=H).json()
        queued = client.post(f"/api/v1/campaigns/{b['id']}/analyze", headers=H).json()
        r = client.post(f"/api/v1/jobs/{queued['id']}/cancel", headers=H)
        assert r.status_code == 200 and r.json()["status"] == "CANCELED"
        deadline = time.monotonic() + 5
        while client.get(f"/api/v1/jobs/{running['id']}").json()["status"] != "RUNNING":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        client.post(f"/api/v1/jobs/{running['id']}/cancel", headers=H)
        assert wait_job(client, running["id"])["status"] == "CANCELED"
        assert client.get(f"/api/v1/campaigns/{a['id']}/analysis").status_code == 404
        assert client.post(f"/api/v1/jobs/{running['id']}/cancel", headers=H).status_code == 409
        engines.music.gate.set()
        r = client.post(f"/api/v1/jobs/{running['id']}/retry", headers=H)
        assert r.status_code == 202
        assert wait_job(client, r.json()["id"])["status"] == "SUCCEEDED"


def test_retryable_engine_error_is_retried(client):
    client.engines.music.fail_retryable_times = 1
    c = create_campaign(client)
    upload_track(client, c["id"])
    j = wait_job(client, client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H).json()["id"])
    assert j["status"] == "SUCCEEDED" and j["attempt"] == 2 and j["max_attempts"] == 2


def test_retryable_engine_error_exhausts_attempts(client):
    client.engines.music.fail_retryable_times = 5
    c = create_campaign(client)
    upload_track(client, c["id"])
    j = wait_job(client, client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H).json()["id"])
    assert j["status"] == "FAILED" and j["attempt"] == 2 and j["retryable"] is True
    assert j["error_code"] == "analysis_failed"
    camp = client.get(f"/api/v1/campaigns/{c['id']}").json()
    assert camp["status"] == "FAILED" and "Retry" in camp["status_message"]


def test_retry_only_failed_or_canceled(client):
    c = create_campaign(client)
    upload_track(client, c["id"])
    j = wait_job(client, client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H).json()["id"])
    assert client.post(f"/api/v1/jobs/{j['id']}/retry", headers=H).status_code == 409


def test_job_timeout(tmp_path):
    engines = make_engines()
    engines.music.gate = threading.Event()
    with TestClient(create_app(make_settings(tmp_path, job_timeout_analyze_s=1), engines)) as client:
        c = create_campaign(client)
        upload_track(client, c["id"])
        j = wait_job(client, client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H).json()["id"])
        assert j["status"] == "FAILED" and j["error_code"] == "timeout" and j["retryable"] is True


def test_startup_recovery_marks_running_failed(tmp_path):
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings, make_engines())) as client:
        c = create_campaign(client)
        upload_track(client, c["id"])
    # simulate a crash: a RUNNING job left in the DB
    engine = make_engine(settings.sqlite_path)
    sf = make_session_factory(engine)
    with sf() as db:
        db.add(ProcessingJob(id="f" * 32, campaign_id=c["id"], type="ANALYZE", status="RUNNING", started_at=utcnow(),
                             params={}))
        db.commit()
        from app.services.campaigns.status import recompute

        recompute(db, c["id"])
    engine.dispose()
    with TestClient(create_app(settings, make_engines())) as client:
        j = client.get(f"/api/v1/jobs/{'f' * 32}").json()
        assert j["status"] == "FAILED" and j["error_code"] == "interrupted" and j["retryable"] is True
        camp = client.get(f"/api/v1/campaigns/{c['id']}").json()
        assert camp["status"] == "FAILED"
        r = client.post(f"/api/v1/jobs/{'f' * 32}/retry", headers=H)
        assert r.status_code == 202
        assert wait_job(client, r.json()["id"])["status"] == "SUCCEEDED"
        assert client.get(f"/api/v1/campaigns/{c['id']}").json()["status"] == "ANALYSIS_COMPLETE"


def test_delete_campaign_409_while_running(tmp_path):
    app, engines = _gated_client(tmp_path)
    with TestClient(app) as client:
        c = create_campaign(client)
        upload_track(client, c["id"])
        j = client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H).json()
        deadline = time.monotonic() + 5
        while client.get(f"/api/v1/jobs/{j['id']}").json()["status"] != "RUNNING":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert client.delete(f"/api/v1/campaigns/{c['id']}", headers=H).status_code == 409
        engines.music.gate.set()
        wait_job(client, j["id"])
        assert client.delete(f"/api/v1/campaigns/{c['id']}", headers=H).status_code == 204


def test_global_queue_cap(tmp_path):
    app, engines = _gated_client(tmp_path, max_concurrent_jobs=1, max_queued_jobs=2)
    with TestClient(app) as client:
        ids = []
        codes = []
        for _ in range(5):
            c = create_campaign(client)
            upload_track(client, c["id"])
            r = client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H)
            codes.append(r.status_code)
            if r.status_code == 202:
                ids.append(r.json()["id"])
        assert 429 in codes
        engines.music.gate.set()
        for i in ids:
            wait_job(client, i)


def test_list_jobs_active_filter(client):
    c = create_campaign(client)
    upload_track(client, c["id"])
    j = wait_job(client, client.post(f"/api/v1/campaigns/{c['id']}/analyze", headers=H).json()["id"])
    assert client.get(f"/api/v1/campaigns/{c['id']}/jobs?active=true").json()["items"] == []
    assert client.get(f"/api/v1/campaigns/{c['id']}/jobs").json()["items"][0]["id"] == j["id"]
