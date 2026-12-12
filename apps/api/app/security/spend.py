"""External-call guard (contract `SpendGuard`, Gate A F-003).

`authorize()` must be called by engines before EVERY outbound HTTP attempt, paid or free. It checks:
- demo mode off and the provider actually selected + configured (real key);
- the campaign's CURRENT `external_providers_consent`, read live from the DB (revocation is honored);
- for paid calls: ALLOW_PAID_GENERATION, per-campaign count + cost caps and the global cost cap.
It then atomically persists a pessimistic reservation (`provider_usage` row, state="reserved") under a
process-wide lock inside one `BEGIN IMMEDIATE` SQLite transaction (F-027): the thread lock serializes
worker threads of one process and the SQLite RESERVED write lock, taken BEFORE the cap totals are read,
serializes separate processes sharing the same database file, so no two authorizations can both pass a
cap check on stale totals. `record()` settles the reservation that the SAME thread's latest unsettled `authorize()`
made for that provider (EgressClient authorizes and records each attempt on one thread), so concurrent calls
sharing one guard each settle their own row; it falls back to the oldest open reservation of this guard only
when the calling thread holds none. Reservations that are never settled stay counted (the provider may have
billed the attempt).
"""
from __future__ import annotations

import logging
import math
import threading

from soundseed_contracts.engines import EngineError
from soundseed_contracts.models import ProviderUsageRecord, new_id
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import Campaign, ProviderUsage

log = logging.getLogger("soundseed.spend")

_LOCK = threading.Lock()  # threads of one process; BEGIN IMMEDIATE covers other processes (F-027)


def _begin_immediate(db: Session) -> None:
    """Start the session's transaction with SQLite's write lock held before anything is read.

    pysqlite (legacy transaction control) only emits an implicit deferred BEGIN before DML, so an explicit
    `BEGIN IMMEDIATE` as the first statement opens the transaction; SQLAlchemy's commit/rollback then end it.
    Another connection holding the write lock makes this wait up to `busy_timeout` (then it raises, which
    the caller turns into a denial: fail closed).
    """
    db.connection().exec_driver_sql("BEGIN IMMEDIATE")


def _deny(code: str, reason: str) -> EngineError:
    msg = ("External providers need the campaign's consent." if code == "consent_required"
           else "This external or paid call is not allowed by the current settings.")
    return EngineError(code, msg, detail=reason)


class DbSpendGuard:
    def __init__(self, session_factory: sessionmaker, settings: Settings, campaign_id: str,
                 job_id: str | None = None):
        self._sf = session_factory
        self._settings = settings
        self.campaign_id = campaign_id
        self._job_id = job_id
        self.guard_id = new_id()
        # per-thread stack of this guard's open reservation ids: {provider: [id, ...]}
        self._mine = threading.local()

    def _own_open(self) -> dict[str, list[str]]:
        d = getattr(self._mine, "ids", None)
        if d is None:
            d = self._mine.ids = {}
        return d

    # ---- checks ------------------------------------------------------------------------------
    def _provider_enabled(self, provider: str, capability: str = "") -> bool:
        s = self._settings
        if s.demo_mode:  # F-022: demo mode => every provider is local, whatever is selected
            return False
        if provider == "gemini":  # one key, two independently selected uses
            if s.gemini_api_key is None:
                return False
            if capability == "llm":
                return s.llm_provider == "gemini"
            if capability == "image":
                return s.image_provider == "gemini"
            return False
        if provider == "gemini-omni":  # AI video clips (VIDEO_PROVIDER=veo; same Google key as "gemini")
            return capability == "video" and s.video_provider == "veo" and s.gemini_api_key is not None
        if provider == "anthropic":
            return s.llm_provider == "anthropic" and s.anthropic_api_key is not None
        if provider == "pexels":
            return s.stock_provider == "pexels" and s.pexels_api_key is not None
        return False

    @staticmethod
    def _paid_totals(db: Session, campaign_id: str | None) -> tuple[int, float]:
        q_count = select(func.count()).select_from(ProviderUsage).where(ProviderUsage.paid.is_(True))
        q_cost = select(func.coalesce(func.sum(ProviderUsage.estimated_cost_usd), 0.0)).where(
            ProviderUsage.paid.is_(True))
        if campaign_id is not None:
            q_count = q_count.where(ProviderUsage.campaign_id == campaign_id)
            q_cost = q_cost.where(ProviderUsage.campaign_id == campaign_id)
        return int(db.scalar(q_count) or 0), float(db.scalar(q_cost) or 0.0)

    def authorize(self, *, capability: str, provider: str, estimated_cost_usd: float, paid: bool = True) -> None:
        s = self._settings
        try:
            est = float(estimated_cost_usd)
        except (TypeError, ValueError):
            raise _deny("spend_limit", "invalid cost estimate") from None
        if not math.isfinite(est) or est < 0:
            raise _deny("spend_limit", "invalid cost estimate")
        if not isinstance(provider, str) or not self._provider_enabled(provider, str(capability)):
            raise _deny("spend_limit", "provider not enabled or not configured")
        if paid:
            if not s.paid_generation_enabled:
                raise _deny("spend_limit", "paid generation disabled or caps not configured")
            if est <= 0:
                raise _deny("spend_limit", "paid call without a positive cost estimate")
        with _LOCK, self._sf() as db:
            try:
                _begin_immediate(db)
            except OperationalError:
                raise _deny("spend_limit", "spend ledger busy") from None
            consent = db.scalar(select(Campaign.external_providers_consent).where(Campaign.id == self.campaign_id))
            if not consent:
                raise _deny("consent_required", "campaign has no (or revoked) external_providers_consent")
            if paid:
                count, cost = self._paid_totals(db, self.campaign_id)
                _, total = self._paid_totals(db, None)
                if count + 1 > s.max_paid_generations_per_campaign:
                    raise _deny("spend_limit", "per-campaign paid generation count cap reached")
                if cost + est > s.max_campaign_cost_usd + 1e-9:
                    raise _deny("spend_limit", "per-campaign cost cap reached")
                if total + est > s.max_total_cost_usd + 1e-9:
                    raise _deny("spend_limit", "global cost cap reached")
            reservation = ProviderUsage(id=new_id(), campaign_id=self.campaign_id, job_id=self._job_id,
                                        capability=str(capability)[:32], provider=provider[:64], units={},
                                        estimated_cost_usd=est if paid else 0.0, paid=bool(paid),
                                        state="reserved", guard_id=self.guard_id)
            db.add(reservation)
            db.commit()
            self._own_open().setdefault(provider[:64], []).append(reservation.id)
        log.info("external call authorized", extra={"campaign_id": self.campaign_id, "capability": str(capability)[:32],
                                                     "provider": provider[:64], "paid": bool(paid)})

    def record(self, usage: ProviderUsageRecord) -> None:
        usage = ProviderUsageRecord.model_validate(usage.model_dump())
        own = self._own_open().get(usage.provider[:64]) or []
        with _LOCK, self._sf() as db:
            _begin_immediate(db)
            row = None
            while own and row is None:  # this thread's latest reservation for the provider (LIFO)
                cand = db.get(ProviderUsage, own.pop())
                if cand is not None and cand.state == "reserved" and cand.guard_id == self.guard_id:
                    row = cand
            if row is None:  # thread holds none (e.g. record from another thread): oldest open one
                row = db.scalars(select(ProviderUsage).where(
                    ProviderUsage.guard_id == self.guard_id, ProviderUsage.state == "reserved",
                    ProviderUsage.provider == usage.provider[:64]).order_by(ProviderUsage.created_at).limit(1)).first()
            if row is None:  # unauthorized call reported: persist it anyway so it is visible
                log.warning("usage recorded without reservation", extra={"campaign_id": self.campaign_id,
                                                                         "provider": usage.provider[:64]})
                row = ProviderUsage(campaign_id=self.campaign_id, job_id=self._job_id, guard_id=self.guard_id)
                db.add(row)
                reserved_cost = None
            else:
                reserved_cost = row.estimated_cost_usd
            row.capability = usage.capability[:32]
            row.provider = usage.provider[:64]
            row.model = usage.model
            row.units = dict(usage.units)
            row.paid = bool(usage.paid or row.paid)
            cost = usage.estimated_cost_usd
            # pessimistic: never settle below the reserved estimate when the actual cost is unknown
            row.estimated_cost_usd = cost if cost is not None else reserved_cost
            row.state = "settled"
            db.commit()

    def close(self) -> None:
        """Nothing to release: unsettled reservations stay counted (pessimistic, F-003)."""
