"""F-027: spend-cap reservation is atomic across connections/processes, not only across threads."""
from __future__ import annotations

import contextlib
import sqlite3
import threading
import time

import pytest
from app.models import ProviderUsage, make_engine, make_session_factory
from app.security import spend as spend_mod
from app.security.spend import DbSpendGuard
from soundseed_contracts.engines import EngineError
from sqlalchemy import func, select

from .test_config_spend_storage import _guard_env


def _paid_rows(sf) -> int:
    with sf() as db:
        return int(db.scalar(select(func.count()).select_from(ProviderUsage).where(ProviderUsage.paid.is_(True))))


def test_authorize_waits_for_other_connection_write_lock(tmp_path):
    """A second connection (another process) holding the write lock with an uncommitted reservation that
    fills the cap: authorize must wait for it and then see it (deny), never pass on stale totals."""
    s, sf, cid = _guard_env(tmp_path, max_paid_generations_per_campaign=1)
    other = sqlite3.connect(s.sqlite_path, isolation_level=None, timeout=30)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute(
            "INSERT INTO provider_usage (id, campaign_id, capability, provider, units, estimated_cost_usd, paid, "
            "state, guard_id, created_at) VALUES ('x'||hex(randomblob(15)), ?, 'llm', 'anthropic', '{}', 0.1, 1, "
            "'reserved', 'other', '2026-01-01 00:00:00')", (cid,))
        outcome: list[str] = []

        def run():
            try:
                DbSpendGuard(sf, s, cid).authorize(capability="llm", provider="anthropic", estimated_cost_usd=0.1)
                outcome.append("allowed")
            except EngineError as e:
                outcome.append(e.code)

        t = threading.Thread(target=run)
        t.start()
        time.sleep(0.4)
        assert outcome == []  # blocked on the other connection's write lock, before reading totals
        other.execute("COMMIT")
        t.join(10)
    finally:
        other.close()
    assert outcome == ["spend_limit"]
    assert _paid_rows(sf) == 1


@pytest.mark.parametrize("workers", [12])
def test_caps_hold_across_independent_connections_without_thread_lock(tmp_path, monkeypatch, workers):
    """Simulates several API processes: each worker has its OWN SQLAlchemy engine (own connection pool) and
    the in-process thread lock is disabled, so only SQLite's BEGIN IMMEDIATE can serialize them."""
    monkeypatch.setattr(spend_mod, "_LOCK", contextlib.nullcontext())
    s, sf, cid = _guard_env(tmp_path, max_paid_generations_per_campaign=4, max_campaign_cost_usd=100.0)
    barrier = threading.Barrier(workers)
    allowed: list[int] = []
    engines = []

    def worker():
        eng = make_engine(s.sqlite_path)
        engines.append(eng)
        g = DbSpendGuard(make_session_factory(eng), s, cid)
        barrier.wait()
        for _ in range(2):
            try:
                g.authorize(capability="llm", provider="anthropic", estimated_cost_usd=1.0)
                allowed.append(1)
            except EngineError:
                pass

    threads = [threading.Thread(target=worker) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    for eng in engines:
        eng.dispose()
    assert len(allowed) == 4
    assert _paid_rows(sf) == 4
