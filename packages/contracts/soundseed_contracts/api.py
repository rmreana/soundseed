"""HTTP API schemas (request/response bodies) for /api/v1.

Manager-owned. The backend serializes exactly these models; the frontend's
TypeScript types mirror them. See docs/API_CONTRACT.md for routes.
Datetimes are ISO-8601 UTC strings. Filesystem paths never appear in responses.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, model_validator

from .enums import (
    AssetKind,
    CampaignStatus,
    GenerationMode,
    JobStatus,
    JobType,
    Platform,
    RenderQuality,
    VideoStatus,
)
from .models import (
    MAX_SEGMENT_S,
    MAX_TRACK_S,
    MIN_SEGMENT_S,
    AudienceHypothesis,
    CampaignReport,
    ContentEvaluation,
    ContentFormat,
    CreativeConcept,
    EntityId,
    Hashtag,
    HexColor,
    HookText,
    LyricsText,
    MediaProbe,
    MediumText,
    MusicAnalysisResult,
    ProviderCapability,
    SegmentCandidate,
    ShortText,
    StoryboardScene,
    StrictModel,
    TrackInfo,
    UsedAsset,
)


# ---- errors ------------------------------------------------------------------
class ErrorBody(StrictModel):
    code: str  # stable machine code: validation_error, not_found, conflict, payload_too_large,
    #            unsupported_media, rate_limited, forbidden_origin, spend_limit, internal_error, ...
    message: str = Field(max_length=500)  # safe for display
    details: list[dict[str, Any]] | None = None  # field-level validation issues only
    request_id: str


class ErrorResponse(StrictModel):
    error: ErrorBody


# ---- system ------------------------------------------------------------------
class HealthOut(StrictModel):
    status: str  # "ok"
    version: str
    demo_mode: bool


class LimitsOut(StrictModel):
    max_upload_size_mb: int
    max_audio_duration_seconds: int
    max_campaign_videos: int
    max_concurrent_jobs: int


class CapabilitiesOut(StrictModel):
    demo_mode: bool
    auth: str  # "none-local-only"
    paid_generation_enabled: bool
    providers: list[ProviderCapability]
    limits: LimitsOut
    notices: list[str]  # human-readable labels, e.g. "Demo mode: concepts come from deterministic templates"


# ---- campaigns ---------------------------------------------------------------
class CampaignCreate(StrictModel):
    song_title: ShortText
    artist_name: ShortText
    genre: ShortText | None = None
    language: Annotated[str, StringConstraints(pattern=r"^[a-z]{2}$")] | None = None
    objective: MediumText | None = None
    target_platforms: list[Platform] = Field(default_factory=lambda: [Platform.TIKTOK], min_length=1, max_length=3)
    audience_notes: MediumText | None = None
    creative_preferences: MediumText | None = None
    lyrics: LyricsText | None = None
    desired_video_count: int = Field(default=3, ge=1, le=5)
    external_providers_consent: bool = False


class CampaignUpdate(StrictModel):
    """PATCH: every field optional; null clears nullable fields."""

    song_title: ShortText | None = None
    artist_name: ShortText | None = None
    genre: ShortText | None = None
    language: Annotated[str, StringConstraints(pattern=r"^[a-z]{2}$")] | None = None
    objective: MediumText | None = None
    target_platforms: list[Platform] | None = Field(default=None, min_length=1, max_length=3)
    audience_notes: MediumText | None = None
    creative_preferences: MediumText | None = None
    lyrics: LyricsText | None = None
    desired_video_count: int | None = Field(default=None, ge=1, le=5)
    external_providers_consent: bool | None = None


class TrackOut(StrictModel):
    id: EntityId
    campaign_id: EntityId
    original_filename: str  # sanitized display name only
    info: TrackInfo
    audio_url: str  # /api/v1/campaigns/{id}/track/audio
    created_at: datetime


class CampaignOut(CampaignCreate):
    id: EntityId
    status: CampaignStatus
    status_message: str | None = None  # actionable message when FAILED / PARTIALLY_COMPLETED
    has_track: bool
    video_count: int  # READY videos
    concept_count: int
    thumbnail_url: str | None = None
    created_at: datetime
    updated_at: datetime


class CampaignList(StrictModel):
    items: list[CampaignOut]


# ---- analysis / segments -----------------------------------------------------
class AnalysisOut(StrictModel):
    campaign_id: EntityId
    result: MusicAnalysisResult  # result.segments = engine's original candidates
    created_at: datetime


class SegmentOut(SegmentCandidate):
    campaign_id: EntityId
    user_adjusted: bool = False
    preview_url: str  # track audio url with #t=start,end media fragment


class SegmentList(StrictModel):
    items: list[SegmentOut]


class SegmentWrite(StrictModel):
    """POST (create custom) / PATCH (adjust). Server re-scores via MusicEngine."""

    start_s: float = Field(ge=0, le=MAX_TRACK_S)
    end_s: float = Field(gt=0, le=MAX_TRACK_S)

    @model_validator(mode="after")
    def _length(self) -> SegmentWrite:
        if not (MIN_SEGMENT_S <= self.end_s - self.start_s <= MAX_SEGMENT_S):
            raise ValueError(f"excerpt must be {MIN_SEGMENT_S:g}-{MAX_SEGMENT_S:g} seconds long")
        return self


# ---- concepts ----------------------------------------------------------------
class ConceptOut(CreativeConcept):
    campaign_id: EntityId
    version: int  # increments on edit / regenerate
    stale_video: bool  # concept changed since its latest video was rendered
    updated_at: datetime


class ConceptsOut(StrictModel):
    audiences: list[AudienceHypothesis]
    concepts: list[ConceptOut]
    formats: list[ContentFormat]  # only formats referenced by these concepts/audiences


class ConceptUpdate(StrictModel):
    """PATCH: user edits. Result is re-validated; generation_mode becomes USER_EDITED."""

    title: ShortText | None = None
    opening_hook: HookText | None = None
    caption: MediumText | None = None
    hashtags: list[Hashtag] | None = Field(default=None, min_length=1, max_length=12)
    visual_direction: MediumText | None = None
    palette: list[HexColor] | None = Field(default=None, min_length=2, max_length=4)
    # v1.9.0: switch between the stored options; sending `palette` (custom colours) creates/replaces the
    # "user_override" option and selects it.
    palette_choice: Literal["music_recommendation", "user_override"] | None = None
    segment_id: EntityId | None = None
    scenes: list[StoryboardScene] | None = Field(default=None, min_length=2, max_length=12)


class GenerateConceptsIn(StrictModel):
    count: int | None = Field(default=None, ge=1, le=5)  # default: campaign.desired_video_count
    replace_existing: bool = False


class RenderIn(StrictModel):
    quality: RenderQuality = RenderQuality.FINAL


class RunPipelineIn(StrictModel):
    """Runs analyze -> concepts -> render -> evaluate, reusing completed stages."""

    force: bool = False  # true = redo stages even if complete
    quality: RenderQuality = RenderQuality.FINAL


# ---- media assets ------------------------------------------------------------
class MediaAssetOut(StrictModel):
    id: EntityId
    campaign_id: EntityId
    kind: AssetKind
    original_filename: str
    width: int
    height: int
    duration_s: float | None
    content_url: str  # /api/v1/assets/{id}/content
    created_at: datetime


class MediaAssetList(StrictModel):
    items: list[MediaAssetOut]


# ---- videos ------------------------------------------------------------------
class VideoOut(StrictModel):
    id: EntityId
    campaign_id: EntityId
    concept_id: EntityId
    concept_version: int
    status: VideoStatus
    quality: RenderQuality
    error_message: str | None = None  # actionable, safe
    probe: MediaProbe | None = None
    used_assets: list[UsedAsset] = Field(default_factory=list)
    generation_summary: str | None = None  # e.g. "Local procedural visuals + FFmpeg (no generative AI)"
    evaluation: ContentEvaluation | None = None
    stream_url: str | None = None  # /api/v1/videos/{id}/stream (inline, Range)
    download_url: str | None = None  # /api/v1/videos/{id}/download (attachment)
    thumbnail_url: str | None = None
    render_seconds: float | None = None
    created_at: datetime
    updated_at: datetime


class VideoList(StrictModel):
    items: list[VideoOut]  # latest video per concept


# ---- jobs --------------------------------------------------------------------
class JobOut(StrictModel):
    id: EntityId
    campaign_id: EntityId
    type: JobType
    status: JobStatus
    progress: float = Field(ge=0, le=1)  # backend-derived; never simulated
    stage: str | None = None  # short human label of the current step
    target_id: EntityId | None = None  # concept id for (RE)GENERATE/RENDER jobs
    parent_job_id: EntityId | None = None
    attempt: int
    max_attempts: int
    error_code: str | None = None
    error_message: str | None = None
    retryable: bool = False
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class JobList(StrictModel):
    items: list[JobOut]


class ReportOut(StrictModel):
    campaign_id: EntityId
    report: CampaignReport
    generated_at: datetime


__all__ = [n for n in dir() if n[0].isupper()]
_ = GenerationMode  # re-exported for convenience
