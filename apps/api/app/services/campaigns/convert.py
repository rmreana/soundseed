"""Row <-> contract-model conversion. Everything leaving the backend is re-validated by the contract
models; filesystem paths never appear in API output."""
from __future__ import annotations

from soundseed_contracts.api import (
    CampaignOut,
    ConceptOut,
    JobOut,
    MediaAssetOut,
    SegmentOut,
    TrackOut,
    VideoOut,
)
from soundseed_contracts.models import (
    AudienceHypothesis,
    CampaignBrief,
    ContentEvaluation,
    CreativeConcept,
    MediaProbe,
    MusicAnalysisResult,
    SegmentCandidate,
    TrackInfo,
    UsedAsset,
)
from sqlalchemy.orm import Session

from app import repositories as repo
from app.models import (
    AudienceHypothesisRow,
    AudioSegment,
    Campaign,
    ConceptRow,
    MediaAsset,
    MusicAnalysis,
    ProcessingJob,
    RenderedVideo,
    Track,
)
from app.utils.clock import as_aware

API = "/api/v1"
BRIEF_FIELDS = tuple(CampaignBrief.model_fields)


def brief_of(c: Campaign) -> CampaignBrief:
    return CampaignBrief.model_validate({f: getattr(c, f) for f in BRIEF_FIELDS})


def analysis_of(a: MusicAnalysis) -> MusicAnalysisResult:
    return MusicAnalysisResult.model_validate(a.result)


def segment_of(s: AudioSegment) -> SegmentCandidate:
    return SegmentCandidate.model_validate(s.data)


def audience_of(a: AudienceHypothesisRow) -> AudienceHypothesis:
    return AudienceHypothesis.model_validate(a.data)


def concept_of(c: ConceptRow) -> CreativeConcept:
    return CreativeConcept.model_validate(c.data)


def track_audio_url(campaign_id: str) -> str:
    return f"{API}/campaigns/{campaign_id}/track/audio"


def campaign_out(db: Session, c: Campaign) -> CampaignOut:
    latest = repo.latest_videos(db, c)
    ready = [v for v in latest.values() if v.status == "READY"]
    thumb = next((v for v in sorted(ready, key=lambda v: v.created_at) if v.thumbnail_key), None)
    return CampaignOut(
        id=c.id, **brief_of(c).model_dump(), status=c.status, status_message=c.status_message,
        has_track=repo.get_track(db, c) is not None, video_count=len(ready),
        concept_count=len(repo.list_concepts(db, c)),
        thumbnail_url=f"{API}/videos/{thumb.id}/thumbnail" if thumb else None,
        created_at=as_aware(c.created_at), updated_at=as_aware(c.updated_at),
    )


def track_out(t: Track) -> TrackOut:
    return TrackOut(id=t.id, campaign_id=t.campaign_id, original_filename=t.original_filename,
                    info=TrackInfo.model_validate(t.info), audio_url=track_audio_url(t.campaign_id),
                    created_at=as_aware(t.created_at))


def segment_out(s: AudioSegment) -> SegmentOut:
    cand = segment_of(s)
    url = f"{track_audio_url(s.campaign_id)}#t={cand.start_s:.2f},{cand.end_s:.2f}"
    return SegmentOut(**cand.model_dump(), campaign_id=s.campaign_id, user_adjusted=s.user_adjusted,
                      preview_url=url)


def concept_out(c: ConceptRow) -> ConceptOut:
    return ConceptOut(**concept_of(c).model_dump(), campaign_id=c.campaign_id, version=c.version,
                      stale_video=c.stale_video, updated_at=as_aware(c.updated_at))


def asset_out(a: MediaAsset) -> MediaAssetOut:
    return MediaAssetOut(id=a.id, campaign_id=a.campaign_id, kind=a.kind, original_filename=a.original_filename,
                         width=a.width, height=a.height, duration_s=a.duration_s,
                         content_url=f"{API}/assets/{a.id}/content", created_at=as_aware(a.created_at))


def video_out(db: Session, v: RenderedVideo) -> VideoOut:
    ev = repo.get_evaluation(db, v.id)
    ready = v.status == "READY"
    return VideoOut(
        id=v.id, campaign_id=v.campaign_id, concept_id=v.concept_id, concept_version=v.concept_version,
        status=v.status, quality=v.quality, error_message=v.error_message,
        probe=MediaProbe.model_validate(v.probe) if v.probe else None,
        used_assets=[UsedAsset.model_validate(u) for u in (v.used_assets or [])],
        generation_summary=v.generation_summary,
        evaluation=ContentEvaluation.model_validate(ev.data) if ev else None,
        stream_url=f"{API}/videos/{v.id}/stream" if ready and v.video_key else None,
        download_url=f"{API}/videos/{v.id}/download" if ready and v.video_key else None,
        thumbnail_url=f"{API}/videos/{v.id}/thumbnail" if ready and v.thumbnail_key else None,
        render_seconds=v.render_seconds, created_at=as_aware(v.created_at), updated_at=as_aware(v.updated_at),
    )


def job_out(j: ProcessingJob) -> JobOut:
    return JobOut(
        id=j.id, campaign_id=j.campaign_id, type=j.type, status=j.status,
        progress=min(1.0, max(0.0, j.progress or 0.0)), stage=j.stage, target_id=j.target_id,
        parent_job_id=j.parent_job_id, attempt=j.attempt, max_attempts=j.max_attempts,
        error_code=j.error_code, error_message=j.error_message, retryable=j.retryable,
        created_at=as_aware(j.created_at), started_at=as_aware(j.started_at), finished_at=as_aware(j.finished_at),
    )
