"""Campaign state machine: the status is always derived from persisted data + active jobs, so it can
be recomputed at any time (after every job transition, mutation and at startup recovery)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import repositories as repo
from app.models import Campaign, ProcessingJob
from app.utils.clock import utcnow


def _newest(db: Session, campaign_id: str, types: tuple[str, ...]) -> ProcessingJob | None:
    return db.scalars(select(ProcessingJob).where(ProcessingJob.campaign_id == campaign_id,
                                                  ProcessingJob.type.in_(types))
                      .order_by(ProcessingJob.created_at.desc(), ProcessingJob.id).limit(1)).first()


def _stale_note(concepts, latest) -> str | None:
    """Concepts whose READY video was rendered from an older version (edited/regenerated/segment moved)."""
    stale = 0
    for row in concepts:
        v = latest.get(row.id)
        if v is not None and v.status == "READY" and (row.stale_video or v.concept_version != row.version):
            stale += 1
    if not stale:
        return None
    noun = "concept" if stale == 1 else "concepts"
    pronoun = "its video was" if stale == 1 else "their videos were"
    return f"{stale} {noun} changed since {pronoun} rendered — re-render to update."


def derive(db: Session, c: Campaign) -> tuple[str, str | None]:
    active = [j for j in repo.list_jobs(db, c, active=True) if j.type != "RUN_PIPELINE"]
    types = {j.type for j in active}
    if "ANALYZE" in types:
        return "ANALYZING", None
    if types & {"GENERATE_CONCEPTS", "REGENERATE_CONCEPT"}:
        return "GENERATING_CONCEPTS", None
    if "RENDER_VIDEO" in types:
        phases = {j.phase for j in active if j.type == "RENDER_VIDEO" and j.status == "RUNNING"}
        if "rendering" in phases:
            return "RENDERING", None
        if "assets" in phases:
            return "GENERATING_ASSETS", None
        if "evaluating" in phases:
            return "EVALUATING", None
        return "RENDERING", None

    track = repo.get_track(db, c)
    if track is None:
        return "DRAFT", None
    if repo.get_analysis(db, c) is None:
        job = _newest(db, c.id, ("ANALYZE",))
        if job is not None and job.status == "FAILED" and job.created_at >= track.created_at:
            return "FAILED", f"Music analysis failed: {job.error_message or 'unknown error'} Retry the analysis."
        return "TRACK_UPLOADED", None
    concepts = repo.list_concepts(db, c)
    if not concepts:
        job = _newest(db, c.id, ("GENERATE_CONCEPTS",))
        analysis = repo.get_analysis(db, c)
        if job is not None and job.status == "FAILED" and analysis and job.created_at >= analysis.created_at:
            return "FAILED", f"Concept generation failed: {job.error_message or 'unknown error'} Retry it."
        return "ANALYSIS_COMPLETE", None
    latest = repo.latest_videos(db, c)
    if not latest:
        return "CONCEPTS_READY", None
    total = len(concepts)
    ready = sum(1 for v in latest.values() if v.status == "READY")
    failed = [v for v in latest.values() if v.status == "FAILED"]
    missing = total - len(latest)
    stale_note = _stale_note(concepts, latest)
    if ready == total:
        return "COMPLETED", stale_note  # status stays COMPLETED; the note says what to re-render
    if ready > 0:
        parts = [f"{ready} of {total} videos are ready."]
        if failed:
            parts.append(f"{len(failed)} failed: retry the failed render or regenerate that concept.")
        if missing:
            parts.append(f"{missing} concept(s) have not been rendered yet.")
        if stale_note:
            parts.append(stale_note)
        return "PARTIALLY_COMPLETED", " ".join(parts)
    if failed:
        first = failed[0].error_message or "render failed"
        return "FAILED", f"No video could be rendered ({first}). Retry the renders or regenerate the concepts."
    return "CONCEPTS_READY", None


def recompute(db: Session, campaign_id: str) -> None:
    c = db.get(Campaign, campaign_id)
    if c is None:
        return
    status, message = derive(db, c)
    if c.status != status or c.status_message != message:
        c.status = status
        c.status_message = message[:500] if message else None
        c.updated_at = utcnow()
        db.commit()
