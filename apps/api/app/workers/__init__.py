"""Persistent job queue: rows in `processing_jobs`, one dispatcher thread, bounded thread pools.

- Work jobs (ANALYZE, GENERATE_CONCEPTS, REGENERATE_CONCEPT, RENDER_VIDEO) run on a
  ThreadPoolExecutor(MAX_CONCURRENT_JOBS).
- RUN_PIPELINE parent jobs only enqueue children and wait for them, so they run on a separate small
  pool and never starve the work pool (no deadlock with MAX_CONCURRENT_JOBS=1).
- Claiming is atomic (`UPDATE ... WHERE status='QUEUED'`), progress is written from engine callbacks
  (throttled), cancel is cooperative (checked in progress callbacks and between steps), per-type
  timeouts are enforced cooperatively plus by a watchdog, retryable EngineErrors are re-queued up to
  `max_attempts`, and RUNNING jobs found at startup are marked FAILED (`interrupted`, retryable).
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import timedelta
from typing import Any

from soundseed_contracts.engines import EngineError
from soundseed_contracts.secrets import redact
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import Campaign, ProcessingJob
from app.repositories import ACTIVE, check_then_insert, find_active_job
from app.utils.clock import utcnow
from app.utils.errors import AppError, engine_message, safe_code

log = logging.getLogger("soundseed.jobs")

PARENT_TYPES = ("RUN_PIPELINE",)
WORK_TYPES = ("ANALYZE", "GENERATE_CONCEPTS", "REGENERATE_CONCEPT", "RENDER_VIDEO")
DEFAULT_MAX_ATTEMPTS = 2
_PROGRESS_MIN_INTERVAL_S = 0.3
_CANCEL_CHECK_INTERVAL_S = 0.3
_WATCHDOG_GRACE_S = 60


class JobAbort(Exception):
    code = "aborted"
    message = "Job aborted"
    retryable = False


class JobCanceled(JobAbort):
    code = "canceled"
    message = "Canceled by user"


class JobTimedOut(JobAbort):
    code = "timeout"
    message = "The job took too long and was stopped. Try again."
    retryable = True


class JobInterrupted(JobAbort):
    code = "interrupted"
    message = "The server stopped while this job was running. Retry it."
    retryable = True


class JobFailed(Exception):
    """Controlled, user-presentable failure raised by handlers."""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


_KNOWN_SECRETS: tuple[str, ...] = ()


def set_known_secrets(values: tuple[str, ...]) -> None:
    global _KNOWN_SECRETS
    _KNOWN_SECRETS = tuple(v for v in values if v)


def safe_message(text: str | None, limit: int = 500) -> str:
    return redact(text or "", _KNOWN_SECRETS)[:limit]


class JobContext:
    """Handed to job handlers. All DB writes use short-lived sessions."""

    def __init__(self, manager: JobManager, job: ProcessingJob, owner_id: str):
        self.manager = manager
        self.sf = manager.sf
        self.settings = manager.settings
        self.job_id = job.id
        self.campaign_id = job.campaign_id
        self.owner_id = owner_id
        self.job_type = job.type
        self.target_id = job.target_id
        self.params: dict[str, Any] = dict(job.params or {})
        self.deadline = time.monotonic() + manager.settings.job_timeout_s(job.type)
        self._last_write = 0.0
        self._last_cancel_check = 0.0
        self._progress = 0.0
        self.result_stage: str | None = None  # final stage label on success (default "Done")

    # ---- cooperative control -----------------------------------------------------------------
    def check(self, force: bool = False) -> None:
        if self.manager.shutting_down.is_set():
            raise JobInterrupted()
        if time.monotonic() > self.deadline:
            raise JobTimedOut()
        now = time.monotonic()
        if force or now - self._last_cancel_check >= _CANCEL_CHECK_INTERVAL_S:
            self._last_cancel_check = now
            with self.sf() as db:
                row = db.get(ProcessingJob, self.job_id)
                if row is None or row.cancel_requested or row.status != "RUNNING":
                    raise JobCanceled()

    # ---- progress ----------------------------------------------------------------------------
    def update(self, *, progress: float | None = None, stage: str | None = None, phase: str | None = None,
               force: bool = True) -> None:
        now = time.monotonic()
        if progress is not None:
            self._progress = max(self._progress, min(1.0, max(0.0, float(progress))))
        if not force and now - self._last_write < _PROGRESS_MIN_INTERVAL_S:
            return
        self._last_write = now
        values: dict[str, Any] = {"progress": self._progress}
        if stage is not None:
            values["stage"] = safe_message(stage, 120)
        if phase is not None:
            values["phase"] = phase
        with self.sf() as db:
            db.execute(update(ProcessingJob).where(ProcessingJob.id == self.job_id,
                                                   ProcessingJob.status == "RUNNING").values(**values))
            db.commit()
        if phase is not None:
            self.manager.notify_campaign(self.campaign_id)

    def progress_callback(self, lo: float, hi: float) -> Callable[[float, str], None]:
        """Engine ProgressCallback mapped into [lo, hi] of this job's progress (throttled)."""

        def cb(fraction: float, message: str) -> None:
            try:
                f = min(1.0, max(0.0, float(fraction)))
            except (TypeError, ValueError):
                f = 0.0
            self.update(progress=lo + (hi - lo) * f, stage=str(message or "")[:120] or None, force=False)
            self.check()

        return cb

    # ---- children (pipeline) -------------------------------------------------------------------
    def wait_for(self, job_ids: list[str]) -> dict[str, ProcessingJob]:
        pending = set(job_ids)
        done: dict[str, ProcessingJob] = {}
        while pending:
            try:
                self.check(force=True)
            except JobAbort:
                with self.sf() as db:
                    for jid in pending:
                        row = db.get(ProcessingJob, jid)
                        if row is not None and row.parent_job_id == self.job_id:
                            self.manager.cancel(db, row)
                raise
            with self.sf() as db:
                rows = db.scalars(select(ProcessingJob).where(ProcessingJob.id.in_(pending))).all()
                found = {r.id for r in rows}
                for jid in pending - found:  # deleted (campaign deleted)
                    raise JobCanceled()
                for r in rows:
                    if r.status not in ACTIVE:
                        done[r.id] = r
            pending -= set(done)
            if pending:
                time.sleep(self.settings.job_poll_interval_s)
        return done


Handler = Callable[[JobContext], None]


class JobManager:
    def __init__(self, session_factory: sessionmaker, settings: Settings, handlers: dict[str, Handler],
                 on_campaign_change: Callable[[str], None] | None = None,
                 on_job_failed: Callable[[ProcessingJob], None] | None = None):
        self.sf = session_factory
        self.settings = settings
        self.handlers = handlers
        self.on_campaign_change = on_campaign_change
        self.on_job_failed = on_job_failed
        self.shutting_down = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._work_pool = ThreadPoolExecutor(settings.max_concurrent_jobs, thread_name_prefix="soundseed-job")
        self._parent_pool = ThreadPoolExecutor(settings.max_concurrent_jobs, thread_name_prefix="soundseed-pipe")
        self._lock = threading.Lock()
        self._running: dict[str, Future] = {}
        self._work_running = 0
        self._parent_running = 0

    # ---- lifecycle -------------------------------------------------------------------------------
    def start(self) -> None:
        self.recover()
        self._thread = threading.Thread(target=self._loop, name="soundseed-dispatcher", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        """Graceful shutdown: stop claiming, ask running jobs to stop, wait a bounded time."""
        self.shutting_down.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        deadline = time.monotonic() + timeout
        for fut in list(self._running.values()):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                fut.result(timeout=remaining)
            except Exception:  # noqa: BLE001 - result already handled in _run
                log.debug("job future ended with an error during shutdown")
        self._work_pool.shutdown(wait=False, cancel_futures=True)
        self._parent_pool.shutdown(wait=False, cancel_futures=True)

    def recover(self) -> None:
        """Mark RUNNING jobs left over from a previous process as FAILED/interrupted (retryable)."""
        with self.sf() as db:
            stale = db.scalars(select(ProcessingJob).where(ProcessingJob.status == "RUNNING")).all()
            campaigns = set()
            for job in stale:
                job.status = "FAILED"
                job.error_code = JobInterrupted.code
                job.error_message = JobInterrupted.message
                job.retryable = True
                job.finished_at = utcnow()
                campaigns.add(job.campaign_id)
            db.commit()
            for job in stale:
                self._job_failed_hook(job)
        if stale:
            log.warning("recovered interrupted jobs", extra={"count": len(stale)})
        for cid in campaigns:
            self.notify_campaign(cid)

    def wake(self) -> None:
        self._wake.set()

    # ---- enqueue / control -------------------------------------------------------------------------
    def enqueue(self, db: Session, campaign: Campaign, job_type: str, *, target_id: str | None = None,
                params: dict[str, Any] | None = None, parent_job_id: str | None = None,
                idempotency_key: str | None = None) -> tuple[ProcessingJob, bool]:
        """Returns (job, created). An equivalent active job is returned instead of a new one.

        The de-duplication lookup, the global queue cap and the insert run as one serialized write
        (`check_then_insert`, F-029), so parallel requests cannot all pass the checks before any commits.
        Commits `db`.
        """
        with check_then_insert(db):
            existing = find_active_job(db, campaign.id, job_type, target_id)
            if existing is not None:
                return existing, False
            if parent_job_id is None:  # F-018: global queue cap (pipeline children are bounded by their parent)
                queued = db.scalar(select(func.count()).select_from(ProcessingJob)
                                   .where(ProcessingJob.status == "QUEUED")) or 0
                if queued >= self.settings.max_queued_jobs:
                    raise AppError(429, "rate_limited", "Too many queued jobs. Wait for some to finish.",
                                   headers={"Retry-After": "10"})
            job = ProcessingJob(
                campaign_id=campaign.id, type=job_type, status="QUEUED", progress=0.0, stage="Queued",
                target_id=target_id, parent_job_id=parent_job_id, params=params or {}, attempt=1,
                max_attempts=DEFAULT_MAX_ATTEMPTS, idempotency_key=idempotency_key,
            )
            db.add(job)
            db.commit()
        self.wake()
        self.notify_campaign(campaign.id)
        return job, True

    def cancel(self, db: Session, job: ProcessingJob) -> ProcessingJob:
        if job.status == "QUEUED":
            res = db.execute(update(ProcessingJob).where(ProcessingJob.id == job.id, ProcessingJob.status == "QUEUED")
                             .values(status="CANCELED", error_code="canceled", error_message="Canceled by user",
                                     finished_at=utcnow(), stage="Canceled"))
            db.commit()
            if res.rowcount == 0:  # raced with the dispatcher
                db.refresh(job)
                return self.cancel(db, job)
        elif job.status == "RUNNING":
            db.execute(update(ProcessingJob).where(ProcessingJob.id == job.id).values(cancel_requested=True))
            db.commit()
        db.refresh(job)
        if job.type in PARENT_TYPES:  # cascade to children
            children = db.scalars(select(ProcessingJob).where(ProcessingJob.parent_job_id == job.id,
                                                              ProcessingJob.status.in_(ACTIVE))).all()
            for child in children:
                self.cancel(db, child)
        self.notify_campaign(job.campaign_id)
        return job

    def notify_campaign(self, campaign_id: str) -> None:
        if self.on_campaign_change is not None:
            try:
                self.on_campaign_change(campaign_id)
            except Exception:
                log.exception("campaign status recompute failed")

    # ---- dispatcher ---------------------------------------------------------------------------------
    def _loop(self) -> None:
        while not self.shutting_down.is_set():
            try:
                self._watchdog()
                while self._claim_and_submit():
                    pass
            except Exception:
                log.exception("dispatcher iteration failed")
            self._wake.wait(self.settings.job_poll_interval_s)
            self._wake.clear()

    def _claim_and_submit(self) -> bool:
        with self._lock:
            types: list[str] = []
            if self._work_running < self.settings.max_concurrent_jobs:
                types += WORK_TYPES
            if self._parent_running < self.settings.max_concurrent_jobs:
                types += PARENT_TYPES
        if not types or self.shutting_down.is_set():
            return False
        with self.sf() as db:
            candidate = db.scalars(select(ProcessingJob.id).where(ProcessingJob.status == "QUEUED",
                                                                  ProcessingJob.type.in_(types))
                                   .order_by(ProcessingJob.created_at, ProcessingJob.id).limit(1)).first()
            if candidate is None:
                return False
            res = db.execute(update(ProcessingJob).where(ProcessingJob.id == candidate, ProcessingJob.status == "QUEUED")
                             .values(status="RUNNING", started_at=utcnow(), finished_at=None, stage="Starting",
                                     error_code=None, error_message=None, retryable=False))
            db.commit()
            if res.rowcount != 1:
                return True  # lost a race; try again
            job = db.get(ProcessingJob, candidate)
            db.refresh(job)
            owner_id = db.scalar(select(Campaign.owner_id).where(Campaign.id == job.campaign_id))
        is_parent = job.type in PARENT_TYPES
        with self._lock:
            if is_parent:
                self._parent_running += 1
            else:
                self._work_running += 1
        pool = self._parent_pool if is_parent else self._work_pool
        try:
            fut = pool.submit(self._run, job, owner_id)
        except RuntimeError:  # pool shut down
            with self._lock:
                if is_parent:
                    self._parent_running -= 1
                else:
                    self._work_running -= 1
            self._finish(job.id, "FAILED", code=JobInterrupted.code, message=JobInterrupted.message, retryable=True)
            return False
        self._running[job.id] = fut
        return True

    def _watchdog(self) -> None:
        now = utcnow()
        with self.sf() as db:
            rows = db.scalars(select(ProcessingJob).where(ProcessingJob.status == "RUNNING")).all()
            for job in rows:
                limit = self.settings.job_timeout_s(job.type) + _WATCHDOG_GRACE_S
                if job.started_at and now - job.started_at > timedelta(seconds=limit):
                    self._finish(job.id, "FAILED", code=JobTimedOut.code, message=JobTimedOut.message, retryable=True)

    # ---- execution ----------------------------------------------------------------------------------
    def _run(self, job: ProcessingJob, owner_id: str) -> None:
        ctx = JobContext(self, job, owner_id)
        handler = self.handlers.get(job.type)
        self.notify_campaign(job.campaign_id)
        try:
            if handler is None:
                raise JobFailed("internal_error", "No handler for this job type")
            handler(ctx)
            ctx.check(force=True)
            self._finish(job.id, "SUCCEEDED", progress=1.0, stage=ctx.result_stage or "Done")
        except JobCanceled:
            self._finish(job.id, "CANCELED", code="canceled", message="Canceled by user", stage="Canceled")
        except JobAbort as exc:
            self._finish(job.id, "FAILED", code=exc.code, message=exc.message, retryable=exc.retryable)
        except EngineError as exc:
            log.warning("engine error", extra={"job_id": job.id, "code": safe_code(exc.code),
                                               "detail": safe_message(f"{exc.message} | {exc.detail or ''}", 1000)})
            if exc.retryable and job.attempt < job.max_attempts and not self.shutting_down.is_set():
                self._requeue(job.id, exc)
            else:
                code = safe_code(exc.code)
                self._finish(job.id, "FAILED", code=code, message=engine_message(code), retryable=exc.retryable)
        except JobFailed as exc:
            self._finish(job.id, "FAILED", code=exc.code, message=safe_message(exc.message), retryable=exc.retryable)
        except Exception as exc:  # noqa: BLE001
            log.error("job crashed", extra={"job_id": job.id, "type": job.type,
                                            "error": safe_message(f"{type(exc).__name__}: {exc}", 1000)})
            self._finish(job.id, "FAILED", code="internal_error",
                         message="Unexpected error while processing. You can retry this job.", retryable=True)
        finally:
            with self._lock:
                if job.type in PARENT_TYPES:
                    self._parent_running -= 1
                else:
                    self._work_running -= 1
            self._running.pop(job.id, None)
            self.notify_campaign(job.campaign_id)
            self.wake()

    def _requeue(self, job_id: str, exc: EngineError) -> None:
        with self.sf() as db:
            db.execute(update(ProcessingJob).where(ProcessingJob.id == job_id, ProcessingJob.status == "RUNNING")
                       .values(status="QUEUED", attempt=ProcessingJob.attempt + 1, progress=0.0,
                               stage="Retrying", started_at=None))
            db.commit()

    def _finish(self, job_id: str, status: str, *, code: str | None = None, message: str | None = None,
                retryable: bool = False, progress: float | None = None, stage: str | None = None) -> None:
        values: dict[str, Any] = {"status": status, "finished_at": utcnow(), "error_code": code,
                                  "error_message": message, "retryable": retryable}
        if progress is not None:
            values["progress"] = progress
        if stage is not None:
            values["stage"] = stage
        elif status == "FAILED":
            values["stage"] = "Failed"
        with self.sf() as db:
            res = db.execute(update(ProcessingJob).where(ProcessingJob.id == job_id, ProcessingJob.status == "RUNNING")
                             .values(**values))
            db.commit()
            if res.rowcount and status in ("FAILED", "CANCELED"):
                job = db.get(ProcessingJob, job_id)
                if job is not None:
                    self._job_failed_hook(job)

    def _job_failed_hook(self, job: ProcessingJob) -> None:
        if self.on_job_failed is not None:
            try:
                self.on_job_failed(job)
            except Exception:
                log.exception("job failure hook failed")
