"""Owner-scoped data access. Every lookup takes the owner id and joins through the campaign, so a
future auth layer only has to supply a different owner. SQL only via the ORM (bound parameters)."""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import TypeVar

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import (
    AudienceHypothesisRow,
    AudioSegment,
    Campaign,
    ConceptRow,
    ContentEvaluationRow,
    MediaAsset,
    MusicAnalysis,
    ProcessingJob,
    ProviderUsage,
    RenderedVideo,
    Track,
    User,
)
from app.utils.clock import utcnow
from app.utils.errors import not_found
from app.utils.text import is_valid_id

T = TypeVar("T")
ACTIVE = ("QUEUED", "RUNNING")

_WRITE_LOCK = threading.Lock()  # threads of one process; BEGIN IMMEDIATE covers other processes (F-029)


@contextmanager
def check_then_insert(db: Session) -> Iterator[None]:
    """Run a cap/de-duplication check and the insert it guards as one serialized write (F-029).

    A process-wide lock serializes request/worker threads and an explicit `BEGIN IMMEDIATE` (the same
    pattern as `security/spend.py`, F-027) takes SQLite's write lock BEFORE the check reads anything, so
    a second process sharing the database cannot pass the same check on a stale count either.
    Any transaction already open on `db` is committed first (callers only read before this point), and
    whatever the block leaves uncommitted (early return, exception) is rolled back.
    """
    with _WRITE_LOCK:
        if db.in_transaction():
            db.commit()
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        try:
            yield
        finally:
            if db.in_transaction():
                db.rollback()


# ---- owner -------------------------------------------------------------------------------------
def ensure_local_owner(db: Session) -> str:
    user = db.scalars(select(User).order_by(User.created_at).limit(1)).first()
    if user is None:
        user = User(name="local")
        db.add(user)
        db.commit()
    return user.id


# ---- campaigns ----------------------------------------------------------------------------------
def get_campaign(db: Session, owner_id: str, campaign_id: str) -> Campaign:
    if not is_valid_id(campaign_id):
        raise not_found("Campaign")
    c = db.scalars(select(Campaign).where(Campaign.id == campaign_id, Campaign.owner_id == owner_id)).first()
    if c is None:
        raise not_found("Campaign")
    return c


def list_campaigns(db: Session, owner_id: str) -> list[Campaign]:
    return list(db.scalars(select(Campaign).where(Campaign.owner_id == owner_id)
                           .order_by(Campaign.created_at.desc(), Campaign.id)))


def _child(db: Session, model: type[T], owner_id: str, obj_id: str, label: str) -> T:
    if not is_valid_id(obj_id):
        raise not_found(label)
    row = db.scalars(
        select(model).join(Campaign, Campaign.id == model.campaign_id)  # type: ignore[attr-defined]
        .where(model.id == obj_id, Campaign.owner_id == owner_id)  # type: ignore[attr-defined]
    ).first()
    if row is None:
        raise not_found(label)
    return row


def get_segment(db: Session, owner_id: str, segment_id: str) -> AudioSegment:
    return _child(db, AudioSegment, owner_id, segment_id, "Segment")


def get_concept(db: Session, owner_id: str, concept_id: str) -> ConceptRow:
    return _child(db, ConceptRow, owner_id, concept_id, "Concept")


def get_asset(db: Session, owner_id: str, asset_id: str) -> MediaAsset:
    return _child(db, MediaAsset, owner_id, asset_id, "Asset")


def get_video(db: Session, owner_id: str, video_id: str) -> RenderedVideo:
    return _child(db, RenderedVideo, owner_id, video_id, "Video")


def get_job(db: Session, owner_id: str, job_id: str) -> ProcessingJob:
    return _child(db, ProcessingJob, owner_id, job_id, "Job")


# ---- per-campaign collections (campaign already owner-verified by caller) -----------------------
def get_track(db: Session, campaign: Campaign) -> Track | None:
    return db.scalars(select(Track).where(Track.campaign_id == campaign.id)).first()


def get_analysis(db: Session, campaign: Campaign) -> MusicAnalysis | None:
    return db.scalars(select(MusicAnalysis).where(MusicAnalysis.campaign_id == campaign.id)).first()


def list_segments(db: Session, campaign: Campaign) -> list[AudioSegment]:
    return list(db.scalars(select(AudioSegment).where(AudioSegment.campaign_id == campaign.id)
                           .order_by(AudioSegment.score.desc(), AudioSegment.created_at, AudioSegment.id)))


def list_audiences(db: Session, campaign: Campaign) -> list[AudienceHypothesisRow]:
    return list(db.scalars(select(AudienceHypothesisRow).where(AudienceHypothesisRow.campaign_id == campaign.id)
                           .order_by(AudienceHypothesisRow.position)))


def list_concepts(db: Session, campaign: Campaign) -> list[ConceptRow]:
    return list(db.scalars(select(ConceptRow).where(ConceptRow.campaign_id == campaign.id)
                           .order_by(ConceptRow.position)))


def list_assets(db: Session, campaign: Campaign) -> list[MediaAsset]:
    return list(db.scalars(select(MediaAsset).where(MediaAsset.campaign_id == campaign.id)
                           .order_by(MediaAsset.created_at, MediaAsset.id)))


def count_assets(db: Session, campaign: Campaign) -> int:
    return db.scalar(select(func.count()).select_from(MediaAsset).where(MediaAsset.campaign_id == campaign.id)) or 0


def list_videos(db: Session, campaign: Campaign) -> list[RenderedVideo]:
    return list(db.scalars(select(RenderedVideo).where(RenderedVideo.campaign_id == campaign.id)
                           .order_by(RenderedVideo.created_at.desc(), RenderedVideo.id)))


def latest_videos(db: Session, campaign: Campaign) -> dict[str, RenderedVideo]:
    """Current video per concept (only concepts that still exist): the newest READY video if the concept has
    one, otherwise its newest video. A failed (or in-flight) re-render therefore never hides the last good
    video; canceled renders leave no row at all (see pipeline.on_job_failed)."""
    concept_ids = {c.id for c in list_concepts(db, campaign)}
    newest: dict[str, RenderedVideo] = {}
    ready: dict[str, RenderedVideo] = {}
    for v in list_videos(db, campaign):  # newest first
        if v.concept_id not in concept_ids:
            continue
        newest.setdefault(v.concept_id, v)
        if v.status == "READY":
            ready.setdefault(v.concept_id, v)
    return {cid: ready.get(cid, v) for cid, v in newest.items()}


def latest_video_for_concept(db: Session, concept_id: str) -> RenderedVideo | None:
    return db.scalars(select(RenderedVideo).where(RenderedVideo.concept_id == concept_id)
                      .order_by(RenderedVideo.created_at.desc(), RenderedVideo.id).limit(1)).first()


def get_evaluation(db: Session, video_id: str) -> ContentEvaluationRow | None:
    return db.scalars(select(ContentEvaluationRow).where(ContentEvaluationRow.video_id == video_id)).first()


def list_jobs(db: Session, campaign: Campaign, active: bool | None = None) -> list[ProcessingJob]:
    q = select(ProcessingJob).where(ProcessingJob.campaign_id == campaign.id)
    if active is True:
        q = q.where(ProcessingJob.status.in_(ACTIVE))
    elif active is False:
        q = q.where(ProcessingJob.status.not_in(ACTIVE))
    return list(db.scalars(q.order_by(ProcessingJob.created_at.desc(), ProcessingJob.id)))


def has_running_jobs(db: Session, campaign_id: str) -> bool:
    return bool(db.scalar(select(func.count()).select_from(ProcessingJob)
                          .where(ProcessingJob.campaign_id == campaign_id, ProcessingJob.status == "RUNNING")))


def has_active_jobs(db: Session, campaign_id: str, types: tuple[str, ...] | None = None) -> bool:
    q = select(func.count()).select_from(ProcessingJob).where(
        ProcessingJob.campaign_id == campaign_id, ProcessingJob.status.in_(ACTIVE))
    if types:
        q = q.where(ProcessingJob.type.in_(types))
    return bool(db.scalar(q))


def find_active_job(db: Session, campaign_id: str, job_type: str, target_id: str | None) -> ProcessingJob | None:
    q = select(ProcessingJob).where(ProcessingJob.campaign_id == campaign_id, ProcessingJob.type == job_type,
                                    ProcessingJob.status.in_(ACTIVE))
    q = q.where(ProcessingJob.target_id.is_(None) if target_id is None else ProcessingJob.target_id == target_id)
    return db.scalars(q.order_by(ProcessingJob.created_at).limit(1)).first()


def find_idempotent_job(db: Session, owner_id: str, key: str) -> ProcessingJob | None:
    cutoff = utcnow() - timedelta(hours=24)
    return db.scalars(
        select(ProcessingJob).join(Campaign, Campaign.id == ProcessingJob.campaign_id)
        .where(ProcessingJob.idempotency_key == key, Campaign.owner_id == owner_id,
               ProcessingJob.created_at >= cutoff)
        .order_by(ProcessingJob.created_at.desc()).limit(1)
    ).first()


def list_usage(db: Session, campaign_id: str) -> list[ProviderUsage]:
    return list(db.scalars(select(ProviderUsage).where(ProviderUsage.campaign_id == campaign_id)
                           .order_by(ProviderUsage.created_at)))


# ---- invalidation -------------------------------------------------------------------------------
def delete_concepts_and_videos(db: Session, campaign_id: str) -> list[str]:
    """Delete audiences, concepts, videos and evaluations. Returns storage keys to remove."""
    keys: list[str] = []
    for v in db.scalars(select(RenderedVideo).where(RenderedVideo.campaign_id == campaign_id)):
        keys += [k for k in (v.video_key, v.thumbnail_key) if k]
    db.execute(delete(ContentEvaluationRow).where(ContentEvaluationRow.campaign_id == campaign_id))
    db.execute(delete(RenderedVideo).where(RenderedVideo.campaign_id == campaign_id))
    db.execute(delete(ConceptRow).where(ConceptRow.campaign_id == campaign_id))
    db.execute(delete(AudienceHypothesisRow).where(AudienceHypothesisRow.campaign_id == campaign_id))
    return keys


def delete_analysis_and_downstream(db: Session, campaign_id: str) -> list[str]:
    keys = delete_concepts_and_videos(db, campaign_id)
    db.execute(delete(AudioSegment).where(AudioSegment.campaign_id == campaign_id))
    db.execute(delete(MusicAnalysis).where(MusicAnalysis.campaign_id == campaign_id))
    return keys


def delete_video_rows(db: Session, videos: list[RenderedVideo]) -> list[str]:
    keys: list[str] = []
    for v in videos:
        keys += [k for k in (v.video_key, v.thumbnail_key) if k]
        db.execute(delete(ContentEvaluationRow).where(ContentEvaluationRow.video_id == v.id))
        db.delete(v)
    return keys
