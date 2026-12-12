"""SQLAlchemy 2 ORM tables (SQLite, WAL, foreign keys ON). See docs/DATA_CONTRACTS.md."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

from soundseed_contracts.models import new_id
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    create_engine,
    event,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from app.utils.clock import utcnow

ID = String(32)


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict] = {dict[str, Any]: JSON, list[Any]: JSON}


def _fk(target: str) -> ForeignKey:
    return ForeignKey(target, ondelete="CASCADE")


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(ID, primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(64), default="local")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Campaign(Base):
    __tablename__ = "campaigns"
    id: Mapped[str] = mapped_column(ID, primary_key=True, default=new_id)
    owner_id: Mapped[str] = mapped_column(ID, _fk("users.id"), index=True)
    song_title: Mapped[str] = mapped_column(String(120))
    artist_name: Mapped[str] = mapped_column(String(120))
    genre: Mapped[str | None] = mapped_column(String(120))
    language: Mapped[str | None] = mapped_column(String(2))
    objective: Mapped[str | None] = mapped_column(String(500))
    target_platforms: Mapped[list[Any]] = mapped_column(JSON, default=list)
    audience_notes: Mapped[str | None] = mapped_column(String(500))
    creative_preferences: Mapped[str | None] = mapped_column(String(500))
    lyrics: Mapped[str | None] = mapped_column(Text)
    desired_video_count: Mapped[int] = mapped_column(Integer, default=3)
    external_providers_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT")
    status_message: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Track(Base):
    __tablename__ = "tracks"
    id: Mapped[str] = mapped_column(ID, primary_key=True, default=new_id)
    campaign_id: Mapped[str] = mapped_column(ID, _fk("campaigns.id"), unique=True)
    original_filename: Mapped[str] = mapped_column(String(120))
    storage_key: Mapped[str] = mapped_column(String(128))
    info: Mapped[dict[str, Any]] = mapped_column(JSON)
    source_info: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MusicAnalysis(Base):
    __tablename__ = "music_analyses"
    id: Mapped[str] = mapped_column(ID, primary_key=True, default=new_id)
    campaign_id: Mapped[str] = mapped_column(ID, _fk("campaigns.id"), unique=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AudioSegment(Base):
    __tablename__ = "audio_segments"
    id: Mapped[str] = mapped_column(ID, primary_key=True)
    campaign_id: Mapped[str] = mapped_column(ID, _fk("campaigns.id"), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)  # SegmentCandidate
    score: Mapped[float] = mapped_column(Float)
    user_adjusted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AudienceHypothesisRow(Base):
    __tablename__ = "audience_hypotheses"
    id: Mapped[str] = mapped_column(ID, primary_key=True)
    campaign_id: Mapped[str] = mapped_column(ID, _fk("campaigns.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ConceptRow(Base):
    __tablename__ = "creative_concepts"
    id: Mapped[str] = mapped_column(ID, primary_key=True)
    campaign_id: Mapped[str] = mapped_column(ID, _fk("campaigns.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)  # CreativeConcept
    version: Mapped[int] = mapped_column(Integer, default=1)
    stale_video: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MediaAsset(Base):
    __tablename__ = "media_assets"
    id: Mapped[str] = mapped_column(ID, primary_key=True, default=new_id)
    campaign_id: Mapped[str] = mapped_column(ID, _fk("campaigns.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    original_filename: Mapped[str] = mapped_column(String(120))
    storage_key: Mapped[str] = mapped_column(String(128))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    duration_s: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RenderedVideo(Base):
    __tablename__ = "rendered_videos"
    id: Mapped[str] = mapped_column(ID, primary_key=True, default=new_id)
    campaign_id: Mapped[str] = mapped_column(ID, _fk("campaigns.id"), index=True)
    concept_id: Mapped[str] = mapped_column(ID, _fk("creative_concepts.id"), index=True)
    job_id: Mapped[str | None] = mapped_column(ID)
    concept_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    quality: Mapped[str] = mapped_column(String(16))
    error_message: Mapped[str | None] = mapped_column(String(500))
    video_key: Mapped[str | None] = mapped_column(String(128))
    thumbnail_key: Mapped[str | None] = mapped_column(String(128))
    probe: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    used_assets: Mapped[list[Any]] = mapped_column(JSON, default=list)
    generation_summary: Mapped[str | None] = mapped_column(String(500))
    render_seconds: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ContentEvaluationRow(Base):
    __tablename__ = "content_evaluations"
    id: Mapped[str] = mapped_column(ID, primary_key=True, default=new_id)
    video_id: Mapped[str] = mapped_column(ID, _fk("rendered_videos.id"), unique=True)
    campaign_id: Mapped[str] = mapped_column(ID, _fk("campaigns.id"), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (
        Index("ix_jobs_status_created", "status", "created_at"),
        Index("ix_jobs_dedup", "campaign_id", "type", "target_id", "status"),
    )
    id: Mapped[str] = mapped_column(ID, primary_key=True, default=new_id)
    campaign_id: Mapped[str] = mapped_column(ID, _fk("campaigns.id"), index=True)
    type: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="QUEUED")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    stage: Mapped[str | None] = mapped_column(String(120))
    phase: Mapped[str | None] = mapped_column(String(32))  # internal: drives campaign status
    target_id: Mapped[str | None] = mapped_column(ID)
    parent_job_id: Mapped[str | None] = mapped_column(ID, index=True)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    max_attempts: Mapped[int] = mapped_column(Integer, default=2)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(500))
    retryable: Mapped[bool] = mapped_column(Boolean, default=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class ProviderUsage(Base):
    __tablename__ = "provider_usage"
    id: Mapped[str] = mapped_column(ID, primary_key=True, default=new_id)
    campaign_id: Mapped[str] = mapped_column(ID, _fk("campaigns.id"), index=True)
    job_id: Mapped[str | None] = mapped_column(ID)
    capability: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(120))
    units: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float)
    paid: Mapped[bool] = mapped_column(Boolean, default=False)
    # "reserved" = authorized, not yet settled (counted pessimistically); "settled" = recorded usage
    state: Mapped[str] = mapped_column(String(16), default="settled")
    guard_id: Mapped[str | None] = mapped_column(ID)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# ---- engine / session ----------------------------------------------------------------------
def make_engine(db_path: Path) -> Engine:
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_pre_ping=True,
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()

    return engine


def make_session_factory(engine: Engine) -> sessionmaker:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def init_db(engine: Engine) -> None:
    Base.metadata.create_all(engine)
    try:
        os_chmod_db(engine)
    except OSError:  # pragma: no cover
        pass


def os_chmod_db(engine: Engine) -> None:
    import os

    path = engine.url.database
    if path and os.path.exists(path):
        os.chmod(path, 0o600)
