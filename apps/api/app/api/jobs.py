"""Job routes and the shared job-creation helper (dedup + Idempotency-Key)."""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import APIRouter, Query, Response
from soundseed_contracts.api import JobList, JobOut, ReportOut, RunPipelineIn
from sqlalchemy.orm import Session

from app import repositories as repo
from app.api.deps import RT, IdemKey, set_status
from app.models import Campaign
from app.services.campaigns import operations as ops
from app.services.campaigns.convert import job_out
from app.services.campaigns.runtime import Runtime
from app.utils.errors import conflict

router = APIRouter()


def create_job(rt: Runtime, campaign_id: str, job_type: str, *, target_id: str | None = None,
               params: dict | None = None, idem: str | None = None,
               precheck: Callable[[Session, Campaign], None] | None = None) -> tuple[JobOut, bool]:
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        if idem:
            existing = repo.find_idempotent_job(db, rt.owner_id, idem)
            if existing is not None:
                if (existing.campaign_id, existing.type, existing.target_id) != (c.id, job_type, target_id):
                    raise conflict("This Idempotency-Key was already used for a different request.")
                return job_out(existing), False
        if precheck is not None:
            precheck(db, c)
        job, created = rt.jobs.enqueue(db, c, job_type, target_id=target_id, params=params, idempotency_key=idem)
        return job_out(job), created


@router.post("/campaigns/{campaign_id}/run", response_model=JobOut, status_code=202)
def run_pipeline(campaign_id: str, response: Response, rt: RT, idem: IdemKey, body: RunPipelineIn | None = None):
    body = body or RunPipelineIn()

    def check(db, c):
        if repo.get_track(db, c) is None:
            raise conflict("Upload a track before running the pipeline.")

    job, created = create_job(rt, campaign_id, "RUN_PIPELINE", params=body.model_dump(mode="json"), idem=idem,
                              precheck=check)
    set_status(response, created)
    return job


@router.get("/campaigns/{campaign_id}/jobs", response_model=JobList)
def list_jobs(campaign_id: str, rt: RT, active: bool | None = Query(default=None)):
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        return JobList(items=[job_out(j) for j in repo.list_jobs(db, c, active)])


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, rt: RT):
    with rt.sf() as db:
        return job_out(repo.get_job(db, rt.owner_id, job_id))


@router.post("/jobs/{job_id}/retry", response_model=JobOut, status_code=202)
def retry_job(job_id: str, response: Response, rt: RT, idem: IdemKey):
    with rt.sf() as db:
        job = repo.get_job(db, rt.owner_id, job_id)
        if job.status not in ("FAILED", "CANCELED"):
            raise conflict("Only failed or canceled jobs can be retried.")
        job_type, campaign_id, target_id, params = job.type, job.campaign_id, job.target_id, dict(job.params or {})

    def check(db, c):
        if target_id is not None:
            repo.get_concept(db, rt.owner_id, target_id)  # 404 if the concept is gone

    new, created = create_job(rt, campaign_id, job_type, target_id=target_id, params=params, idem=idem,
                              precheck=check)
    set_status(response, created)
    return new


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: str, rt: RT):
    with rt.sf() as db:
        job = repo.get_job(db, rt.owner_id, job_id)
        if job.status not in ("QUEUED", "RUNNING"):
            raise conflict("Only queued or running jobs can be canceled.")
        job = rt.jobs.cancel(db, job)
        return job_out(job)


@router.get("/campaigns/{campaign_id}/report", response_model=ReportOut)
def get_report(campaign_id: str, rt: RT):
    report = ops.build_report(rt, campaign_id)
    return ReportOut(campaign_id=campaign_id, report=report, generated_at=datetime.now(UTC))
