"""F-029: cap checks and job de-duplication are atomic with their insert (threads and separate connections).

Each test widens the race window deterministically: a barrier placed right AFTER the check makes every
racer read before any of them inserts — unless the check+insert is serialized, in which case the barrier
times out (short timeout) and the racers proceed one at a time.
"""
from __future__ import annotations

import contextlib
import threading

import pytest
from app import repositories
from app import workers as workers_mod
from app.main import create_app
from app.models import Campaign, ProcessingJob, make_engine, make_session_factory
from app.services.campaigns import operations
from app.utils.errors import AppError
from app.workers import JobManager
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from .conftest import (
    PNG,
    H,
    create_campaign,
    make_engines,
    make_settings,
    upload_track,
    wait_idle,
)
from .test_config_spend_storage import _guard_env


def _barrier_after(monkeypatch, target, name: str, parties: int, timeout: float = 1.0) -> None:
    original = getattr(target, name)
    barrier = threading.Barrier(parties, timeout=timeout)

    def wrapped(*a, **k):
        out = original(*a, **k)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait()
        return out

    monkeypatch.setattr(target, name, wrapped)


def _run_parallel(fn, n: int) -> list:
    out: list = []
    threads = [threading.Thread(target=lambda i=i: out.append(fn(i))) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert all(not t.is_alive() for t in threads)
    return out


def _count_jobs(sf, **where) -> int:
    with sf() as db:
        q = select(func.count()).select_from(ProcessingJob)
        for k, v in where.items():
            q = q.where(getattr(ProcessingJob, k) == v)
        return int(db.scalar(q))


# ---- asset cap --------------------------------------------------------------------------------------------
def test_concurrent_asset_uploads_respect_cap(tmp_path, monkeypatch):
    n, cap = 5, 2
    _barrier_after(monkeypatch, operations.repo, "count_assets", n)
    app = create_app(make_settings(tmp_path, max_assets_per_campaign=cap), make_engines())
    with TestClient(app) as c:
        cid = create_campaign(c)["id"]

        def one(i):
            return c.post(f"/api/v1/campaigns/{cid}/assets", files={"file": (f"{i}.png", PNG, "image/png")},
                          headers=H).status_code

        codes = _run_parallel(one, n)
        items = c.get(f"/api/v1/campaigns/{cid}/assets").json()["items"]
    assert len(items) == cap, (codes, len(items))
    assert sorted(codes) == [201] * cap + [409] * (n - cap)
    # the losers' stored files were removed: only the kept assets remain on disk
    stored = [p for p in (tmp_path / "storage").rglob("*") if p.is_file() and "assets" in p.parts]
    assert len(stored) == cap


# ---- job de-duplication -----------------------------------------------------------------------------------
def test_concurrent_duplicate_requests_create_one_job(tmp_path, monkeypatch):
    n = 4
    _barrier_after(monkeypatch, workers_mod, "find_active_job", n)
    app = create_app(make_settings(tmp_path), make_engines())
    with TestClient(app) as c:
        cid = create_campaign(c)["id"]
        assert upload_track(c, cid).status_code == 201
        app.state.rt.jobs.stop()  # keep the job QUEUED so every request must de-duplicate against it

        def one(_):
            r = c.post(f"/api/v1/campaigns/{cid}/analyze", headers=H)
            return r.status_code, r.json().get("id")

        out = _run_parallel(one, n)
    ids = {jid for _, jid in out}
    assert len(ids) == 1, out
    assert sorted(code for code, _ in out) == [200] * (n - 1) + [202]
    assert _count_jobs(app.state.rt.sf, type="ANALYZE") == 1


def test_dedup_holds_across_separate_connections_without_thread_lock(tmp_path, monkeypatch):
    """Simulates several API processes: own engine/connection pool per racer and the in-process lock
    disabled, so only `BEGIN IMMEDIATE` serializes the find + insert."""
    monkeypatch.setattr(repositories, "_WRITE_LOCK", contextlib.nullcontext())
    n = 6
    _barrier_after(monkeypatch, workers_mod, "find_active_job", n, timeout=0.5)
    s, sf, cid = _guard_env(tmp_path)
    start = threading.Barrier(n)
    engines = []

    def one(_):
        eng = make_engine(s.sqlite_path)
        engines.append(eng)
        msf = make_session_factory(eng)
        mgr = JobManager(msf, s, handlers={})  # never started: no dispatcher claims the job
        with msf() as db:
            camp = db.get(Campaign, cid)
            start.wait()
            job, created = mgr.enqueue(db, camp, "RENDER_VIDEO", target_id="concept-1")
            return job.id, created

    try:
        out = _run_parallel(one, n)
    finally:
        for e in engines:
            e.dispose()
    assert len({jid for jid, _ in out}) == 1, out
    assert sum(created for _, created in out) == 1
    assert _count_jobs(sf, type="RENDER_VIDEO") == 1


# ---- global queue cap -------------------------------------------------------------------------------------
@pytest.mark.parametrize("thread_lock", [True, False])
def test_global_queue_cap_is_atomic(tmp_path, monkeypatch, thread_lock):
    if not thread_lock:
        monkeypatch.setattr(repositories, "_WRITE_LOCK", contextlib.nullcontext())
    n, cap = 8, 3
    s, sf, cid = _guard_env(tmp_path, max_queued_jobs=cap)
    def one(i):
        eng = make_engine(s.sqlite_path)
        msf = make_session_factory(eng)
        mgr = JobManager(msf, s, handlers={})
        try:
            with msf() as db:
                camp = db.get(Campaign, cid)
                try:
                    mgr.enqueue(db, camp, "RENDER_VIDEO", target_id=f"concept-{i}")  # distinct targets: no dedup
                    return "created"
                except AppError as e:
                    return e.status
        finally:
            eng.dispose()

    _barrier_after(monkeypatch, workers_mod, "find_active_job", n, timeout=0.5)  # widen the window
    out = _run_parallel(one, n)
    assert out.count("created") == cap, out
    assert out.count(429) == n - cap
    assert _count_jobs(sf, status="QUEUED") == cap


def test_enqueue_returns_existing_job_and_leaves_no_open_transaction(client):
    """Regression for the serialized path: the dedup hit is returned usable and later writes still work."""
    cid = create_campaign(client)["id"]
    assert upload_track(client, cid).status_code == 201
    r1 = client.post(f"/api/v1/campaigns/{cid}/analyze", headers=H)
    r2 = client.post(f"/api/v1/campaigns/{cid}/analyze", headers=H)
    assert r1.status_code == 202 and r2.status_code in (200, 202)
    wait_idle(client, cid)
    assert client.patch(f"/api/v1/campaigns/{cid}", json={"song_title": "Renamed"}, headers=H).status_code == 200
