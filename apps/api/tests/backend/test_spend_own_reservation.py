"""Round-2 item 3: each call's `record()` settles the reservation its own `authorize()` made.

Before the fix `record()` settled the OLDEST open reservation of the guard, so with several image calls in
flight on one guard a usage record could land on a sibling call's reservation. Reservations here use
DIFFERENT estimates so a mismatch is visible.
"""
from __future__ import annotations

import threading

import pytest
from app.models import ProviderUsage
from app.security.spend import DbSpendGuard
from soundseed_contracts.engines import EngineError
from soundseed_contracts.models import ProviderUsageRecord
from sqlalchemy import select

from .test_config_spend_storage import FAKE_KEY, _guard_env


def _env(tmp_path, **kw):
    base = {"llm_provider": "local", "anthropic_api_key": None, "image_provider": "gemini",
            "gemini_api_key": FAKE_KEY, "max_paid_generations_per_campaign": 20, "max_campaign_cost_usd": 100.0,
            "max_total_cost_usd": 100.0}
    base.update(kw)
    return _guard_env(tmp_path, **base)


def _rows(sf, cid):
    with sf() as db:
        return list(db.scalars(select(ProviderUsage).where(ProviderUsage.campaign_id == cid)))


def _usage(tag: float, cost: float | None = 0.0) -> ProviderUsageRecord:
    return ProviderUsageRecord(capability="image", provider="gemini", model="m", units={"tag": tag},
                               estimated_cost_usd=cost, paid=True)


def test_concurrent_calls_settle_their_own_reservation(tmp_path):
    s, sf, cid = _env(tmp_path)
    g = DbSpendGuard(sf, s, cid)
    n = 6
    reserved = [threading.Event() for _ in range(n)]
    settle_turn = [threading.Event() for _ in range(n)]
    errors: list[BaseException] = []

    def call(i: int):
        try:
            g.authorize(capability="image", provider="gemini", estimated_cost_usd=1.0 + i)
            reserved[i].set()
            settle_turn[i].wait(10)
            g.record(_usage(float(i), cost=None))  # unknown cost -> settles at the matched reservation
        except (EngineError, AssertionError, RuntimeError) as exc:  # pragma: no cover - surfaced below
            errors.append(exc)
        finally:
            reserved[i].set()

    threads = [threading.Thread(target=call, args=(i,)) for i in range(n)]
    for i, th in enumerate(threads):  # authorize one after another: reservation i is the i-th oldest
        th.start()
        assert reserved[i].wait(10)
    for i in reversed(range(n)):  # settle newest first, so "oldest open" would pick a sibling's row
        settle_turn[i].set()
        threads[i].join(10)
    assert not errors
    rows = _rows(sf, cid)
    assert len(rows) == n and all(r.state == "settled" for r in rows)
    for r in rows:
        assert r.estimated_cost_usd == pytest.approx(1.0 + r.units["tag"])  # own reservation, not a sibling's


def test_refused_call_settles_its_own_row_at_zero_while_sibling_open(tmp_path):
    s, sf, cid = _env(tmp_path)
    g = DbSpendGuard(sf, s, cid)
    sibling_reserved = threading.Event()
    sibling_go = threading.Event()

    def sibling():
        g.authorize(capability="image", provider="gemini", estimated_cost_usd=0.5)  # oldest reservation
        sibling_reserved.set()
        sibling_go.wait(10)
        g.record(_usage(1.0, cost=None))

    th = threading.Thread(target=sibling)
    th.start()
    sibling_reserved.wait(10)
    g.authorize(capability="image", provider="gemini", estimated_cost_usd=0.036)
    g.record(_usage(2.0, cost=0.0))  # this thread's refusal (429) -> 0
    open_rows = [r for r in _rows(sf, cid) if r.state == "reserved"]
    assert len(open_rows) == 1 and open_rows[0].estimated_cost_usd == 0.5  # sibling's stays reserved
    sibling_go.set()
    th.join(10)
    by_tag = {r.units["tag"]: r.estimated_cost_usd for r in _rows(sf, cid)}
    assert by_tag == {1.0: 0.5, 2.0: 0.0}


def test_record_from_other_thread_falls_back_to_oldest(tmp_path):
    s, sf, cid = _env(tmp_path)
    g = DbSpendGuard(sf, s, cid)
    g.authorize(capability="image", provider="gemini", estimated_cost_usd=0.7)
    th = threading.Thread(target=lambda: g.record(_usage(1.0, cost=None)))
    th.start()
    th.join(10)
    (row,) = _rows(sf, cid)
    assert row.state == "settled" and row.estimated_cost_usd == 0.7


def test_sequential_calls_still_settle_in_order_and_caps_hold(tmp_path):
    s, sf, cid = _env(tmp_path, max_paid_generations_per_campaign=2)
    g = DbSpendGuard(sf, s, cid)
    for i in range(2):
        g.authorize(capability="image", provider="gemini", estimated_cost_usd=0.1)
        g.record(_usage(float(i), cost=0.0))
    with pytest.raises(EngineError):  # refused calls still count against the paid-generation COUNT cap
        g.authorize(capability="image", provider="gemini", estimated_cost_usd=0.1)
    rows = _rows(sf, cid)
    assert len(rows) == 2 and all(r.state == "settled" and r.estimated_cost_usd == 0.0 for r in rows)
