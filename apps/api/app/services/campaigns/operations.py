"""Synchronous campaign operations used by the HTTP layer (run in a threadpool)."""
from __future__ import annotations

import logging
from pathlib import Path

from pydantic import ValidationError
from soundseed_contracts.api import (
    CampaignCreate,
    CampaignUpdate,
    ConceptUpdate,
    SegmentWrite,
)
from soundseed_contracts.engines import EngineError
from soundseed_contracts.enums import GenerationMode
from soundseed_contracts.models import (
    EVALUATION_DISCLAIMER,
    CampaignReport,
    ContentEvaluation,
    CreativeConcept,
    NormalizedTrack,
    ProviderUsageRecord,
    ReportVideoEntry,
    SegmentCandidate,
    UserAsset,
    new_id,
)
from sqlalchemy import func, select

from app import repositories as repo
from app.models import (
    AudioSegment,
    Campaign,
    ConceptRow,
    MediaAsset,
    ProcessingJob,
    Track,
)
from app.services.campaigns.convert import (
    analysis_of,
    audience_of,
    concept_of,
    segment_of,
)
from app.services.campaigns.pipeline import refresh_stale_evaluations
from app.services.campaigns.runtime import Runtime
from app.services.campaigns.status import recompute
from app.services.creative.palette import PaletteUpdateError, apply_palette_update
from app.services.storage import StorageError, canonical_ext
from app.utils.clock import utcnow
from app.utils.errors import (
    AppError,
    conflict,
    engine_message,
    safe_code,
    validation_error,
)
from app.utils.text import sanitize_display_filename

log = logging.getLogger("soundseed.ops")

ENGINE_HTTP_STATUS = {
    "invalid_concept": 422, "invalid_segment": 422, "invalid_request": 422,
    "unsupported_media": 422, "audio_too_long": 422,
    "no_distinct_concept": 409, "media_tools_unavailable": 503,
    "spend_limit": 402, "consent_required": 403,
}
_NULLABLE = {"genre", "language", "objective", "audience_notes", "creative_preferences", "lyrics"}
_PATH_FIELDS = ("path",)


def engine_http_error(exc: EngineError) -> AppError:
    code = safe_code(exc.code)
    log.info("engine rejected input", extra={"code": code, "detail": (exc.detail or "")[:300]})
    return AppError(ENGINE_HTTP_STATUS.get(code, 422), code, engine_message(code))


def _details(exc: ValidationError) -> list[dict]:
    return [{"loc": [str(p) for p in e.get("loc", ())], "msg": str(e.get("msg", ""))[:200],
             "type": str(e.get("type", ""))[:64]} for e in exc.errors()[:20]]


def _validate_inside(rt: Runtime, p: Path, base: Path) -> Path:
    """Gate A item 9: every engine-returned path must be a regular file inside the directory we gave it."""
    p = Path(p)
    if not rt.storage.is_inside(p, base) or p.is_symlink() or not p.resolve().is_file():
        raise AppError(500, "internal_error", "Processing produced an invalid output.")
    return p.resolve()


# ---- campaigns -------------------------------------------------------------------------------------
def create_campaign(rt: Runtime, body: CampaignCreate) -> Campaign:
    with rt.sf() as db:
        n = db.scalar(select(func.count()).select_from(Campaign).where(Campaign.owner_id == rt.owner_id)) or 0
        if n >= rt.settings.max_campaigns:
            raise conflict("Campaign limit reached. Delete old campaigns first.")
        data = body.model_dump(mode="json")
        data["desired_video_count"] = min(data["desired_video_count"], rt.settings.max_campaign_videos)
        c = Campaign(owner_id=rt.owner_id, status="DRAFT", **data)
        db.add(c)
        db.commit()
        return c


def update_campaign(rt: Runtime, campaign_id: str, body: CampaignUpdate) -> None:
    changes = body.model_dump(mode="json", exclude_unset=True)
    for key, value in changes.items():
        if value is None and key not in _NULLABLE:
            raise validation_error("Invalid request", [{"loc": ["body", key], "msg": "may not be null",
                                                        "type": "null_not_allowed"}])
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        for key, value in changes.items():
            if key == "desired_video_count":
                value = min(value, rt.settings.max_campaign_videos)
            setattr(c, key, value)
        c.updated_at = utcnow()
        db.commit()


def delete_campaign(rt: Runtime, campaign_id: str) -> None:
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        if repo.has_running_jobs(db, c.id):
            raise conflict("Jobs are running for this campaign. Cancel them first.")
        db.delete(c)
        db.commit()
    rt.storage.delete_prefix(campaign_id)


def _require_idle(db, campaign_id: str, message: str) -> None:
    if repo.has_active_jobs(db, campaign_id):
        raise conflict(message)


# ---- uploads ---------------------------------------------------------------------------------------
def store_track(rt: Runtime, campaign_id: str, upload: Path, work_dir: Path, filename: str | None) -> Track:
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        _require_idle(db, c.id, "Wait for running jobs to finish before replacing the track.")
    out_dir = work_dir / "out"
    out_dir.mkdir(mode=0o700)
    try:
        result = rt.engines.music.normalize(upload, out_dir)
        result = NormalizedTrack.model_validate(result.model_dump())
    except EngineError as exc:
        raise engine_http_error(exc) from None
    except (ValidationError, AttributeError):
        raise AppError(500, "internal_error", "Audio processing returned invalid data.") from None
    wav = _validate_inside(rt, result.path, out_dir)
    key = rt.storage.put_file(wav, campaign_id, "track", "wav")
    try:
        with rt.sf() as db:
            c = repo.get_campaign(db, rt.owner_id, campaign_id)
            _require_idle(db, c.id, "Wait for running jobs to finish before replacing the track.")
            old_keys = repo.delete_analysis_and_downstream(db, c.id)
            old = repo.get_track(db, c)
            if old is not None:
                old_keys.append(old.storage_key)
                db.delete(old)
                db.flush()
            t = Track(campaign_id=c.id, original_filename=sanitize_display_filename(filename),
                      storage_key=key, info=result.info.model_dump(mode="json"),
                      source_info=result.source_info.model_dump(mode="json"))
            db.add(t)
            db.commit()
            recompute(db, c.id)
    except BaseException:
        rt.storage.delete(key)
        raise
    for k in old_keys:
        rt.storage.delete(k)
    return t


def store_asset(rt: Runtime, campaign_id: str, upload: Path, work_dir: Path, filename: str | None) -> MediaAsset:
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        if repo.count_assets(db, c) >= rt.settings.max_assets_per_campaign:
            raise conflict(f"A campaign can have at most {rt.settings.max_assets_per_campaign} media assets.")
    out_dir = work_dir / "out"
    out_dir.mkdir(mode=0o700)
    try:
        asset = rt.engines.video.validate_user_media(upload, out_dir)
        asset = UserAsset.model_validate(asset.model_dump())
    except EngineError as exc:
        raise engine_http_error(exc) from None
    except (ValidationError, AttributeError):
        raise AppError(500, "internal_error", "Media processing returned invalid data.") from None
    path = _validate_inside(rt, asset.path, out_dir)
    try:
        ext = canonical_ext(path.suffix)
    except StorageError:
        raise AppError(500, "internal_error", "Media processing returned an unsupported format.") from None
    if (asset.kind == "IMAGE") != (ext in ("jpg", "png", "webp")):
        raise AppError(500, "internal_error", "Media processing returned an inconsistent format.")
    key = rt.storage.put_file(path, campaign_id, "assets", ext)
    try:
        with rt.sf() as db:
            with repo.check_then_insert(db):  # F-029: the authoritative cap check and the insert are atomic
                c = repo.get_campaign(db, rt.owner_id, campaign_id)
                if repo.count_assets(db, c) >= rt.settings.max_assets_per_campaign:
                    raise conflict(
                        f"A campaign can have at most {rt.settings.max_assets_per_campaign} media assets.")
                row = MediaAsset(id=asset.id if db.get(MediaAsset, asset.id) is None else new_id(),
                                 campaign_id=c.id, kind=str(asset.kind),
                                 original_filename=sanitize_display_filename(filename), storage_key=key,
                                 width=asset.width, height=asset.height, duration_s=asset.duration_s)
                db.add(row)
                db.commit()
            _mark_rendered_concepts_stale(db, c)
            return row
    except BaseException:
        rt.storage.delete(key)
        raise


def _mark_rendered_concepts_stale(db, c: Campaign) -> None:
    """Renders use the campaign's current visuals: after adding/removing one, every concept with a READY
    video is stale until it is re-rendered."""
    latest = repo.latest_videos(db, c)
    changed = False
    for crow in repo.list_concepts(db, c):
        v = latest.get(crow.id)
        if v is not None and v.status == "READY" and not crow.stale_video:
            crow.stale_video = True
            changed = True
    if changed:
        db.commit()
    recompute(db, c.id)


def delete_asset(rt: Runtime, asset_id: str) -> None:
    with rt.sf() as db:
        a = repo.get_asset(db, rt.owner_id, asset_id)
        c = repo.get_campaign(db, rt.owner_id, a.campaign_id)
        for row in repo.list_concepts(db, c):
            if any(s.get("asset_id") == a.id for s in row.data.get("scenes", [])):
                raise conflict("This asset is pinned in a concept. Remove it from the concept first.")
        if repo.has_active_jobs(db, c.id, ("RENDER_VIDEO",)):
            raise conflict("Wait for renders to finish before deleting media.")
        key = a.storage_key
        db.delete(a)
        db.commit()
        _mark_rendered_concepts_stale(db, c)
    rt.storage.delete(key)


# ---- segments --------------------------------------------------------------------------------------
def _score(rt: Runtime, db, c: Campaign, body: SegmentWrite) -> SegmentCandidate:
    a = repo.get_analysis(db, c)
    if a is None:
        raise conflict("Analyze the track first.")
    analysis = analysis_of(a)
    if body.end_s > analysis.track.duration_s + 0.05:
        raise validation_error("Invalid request", [{"loc": ["body", "end_s"], "msg": "excerpt ends after the track",
                                                    "type": "value_error"}])
    try:
        cand = rt.engines.music.score_segment(analysis, body.start_s, body.end_s)
        return SegmentCandidate.model_validate(cand.model_dump())
    except EngineError as exc:
        raise engine_http_error(exc) from None
    except ValidationError as exc:
        raise validation_error("Invalid segment", _details(exc)) from None


def create_segment(rt: Runtime, campaign_id: str, body: SegmentWrite) -> AudioSegment:
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        if repo.has_active_jobs(db, c.id, ("ANALYZE",)):
            raise conflict("Analysis is running.")
        cand = _score(rt, db, c, body)
        if len(repo.list_segments(db, c)) >= 20:
            raise conflict("Too many segments for this campaign.")
        cand = cand.model_copy(update={"id": new_id()})  # insert-only: server assigns the id
        row = AudioSegment(id=cand.id, campaign_id=c.id, data=cand.model_dump(mode="json"), score=cand.score,
                           user_adjusted=True)
        db.add(row)
        db.commit()
        return row


def update_segment(rt: Runtime, segment_id: str, body: SegmentWrite) -> AudioSegment:
    with rt.sf() as db:
        row = repo.get_segment(db, rt.owner_id, segment_id)
        c = repo.get_campaign(db, rt.owner_id, row.campaign_id)
        if repo.has_active_jobs(db, c.id, ("ANALYZE",)):
            raise conflict("Analysis is running.")
        cand = _score(rt, db, c, body).model_copy(update={"id": row.id})
        row.data = cand.model_dump(mode="json")
        row.score = cand.score
        row.user_adjusted = True
        for crow in repo.list_concepts(db, c):
            if crow.data.get("segment_id") == row.id and repo.latest_video_for_concept(db, crow.id) is not None:
                crow.stale_video = True
                crow.updated_at = utcnow()
        db.commit()
        recompute(db, c.id)  # stale videos -> actionable status_message
        return row


def delete_segment(rt: Runtime, segment_id: str) -> None:
    with rt.sf() as db:
        row = repo.get_segment(db, rt.owner_id, segment_id)
        c = repo.get_campaign(db, rt.owner_id, row.campaign_id)
        if any(x.data.get("segment_id") == row.id for x in repo.list_concepts(db, c)):
            raise conflict("This segment is used by a concept.")
        db.delete(row)
        db.commit()


# ---- concepts --------------------------------------------------------------------------------------
def update_concept(rt: Runtime, concept_id: str, body: ConceptUpdate) -> ConceptRow:
    changes = body.model_dump(mode="json", exclude_unset=True)
    for key, value in changes.items():
        if value is None:
            raise validation_error("Invalid request", [{"loc": ["body", key], "msg": "may not be null",
                                                        "type": "null_not_allowed"}])
    with rt.sf() as db:
        row = repo.get_concept(db, rt.owner_id, concept_id)
        c = repo.get_campaign(db, rt.owner_id, row.campaign_id)
        if repo.has_active_jobs(db, c.id, ("GENERATE_CONCEPTS", "REGENERATE_CONCEPT")) or \
                repo.find_active_job(db, c.id, "RENDER_VIDEO", row.id):
            raise conflict("This concept is being generated or rendered. Try again when the job finishes.")
        try:  # palette / palette_choice -> active option + options list (v1.9.0)
            changes = apply_palette_update(row.data, changes, "ro" if c.language == "ro" else "en")
        except PaletteUpdateError as exc:
            raise validation_error("Invalid concept", [{"loc": ["body", exc.field], "msg": exc.message,
                                                        "type": "value_error"}]) from None
        data = {**row.data, **changes, "generation_mode": "USER_EDITED"}
        try:
            concept = CreativeConcept.model_validate(data)
        except ValidationError as exc:
            raise validation_error("Invalid concept", _details(exc)) from None
        segments = [segment_of(s) for s in repo.list_segments(db, c)]
        audiences = [audience_of(a) for a in repo.list_audiences(db, c)]
        assets = {a.id for a in repo.list_assets(db, c)}
        if any(s.asset_id and s.asset_id not in assets for s in concept.scenes):
            raise validation_error("Invalid concept", [{"loc": ["body", "scenes"], "msg": "unknown asset_id",
                                                        "type": "value_error"}])
        segment = next((s for s in segments if s.id == concept.segment_id), None)
        if segment is None:
            raise validation_error("Invalid concept", [{"loc": ["body", "segment_id"], "msg": "unknown segment",
                                                        "type": "value_error"}])
        if concept.total_duration_s > segment.end_s - segment.start_s + 0.05:
            raise validation_error("Invalid concept", [{"loc": ["body", "scenes"],
                                                        "msg": "storyboard is longer than the segment",
                                                        "type": "value_error"}])
        try:
            concept = rt.engines.creative.validate_concept(concept, segments, audiences, asset_ids=assets)
            concept = CreativeConcept.model_validate(concept.model_dump())
        except EngineError as exc:
            raise engine_http_error(exc) from None
        except ValidationError as exc:
            raise validation_error("Invalid concept", _details(exc)) from None
        concept = concept.model_copy(update={"id": row.id, "generation_mode": GenerationMode.USER_EDITED})
        row.data = concept.model_dump(mode="json")
        row.version += 1
        row.stale_video = repo.latest_video_for_concept(db, row.id) is not None
        row.updated_at = utcnow()
        db.commit()
        recompute(db, c.id)  # stale videos -> actionable status_message
        return row


# ---- report ----------------------------------------------------------------------------------------
def build_report(rt: Runtime, campaign_id: str) -> CampaignReport:
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        has_videos = bool(repo.list_videos(db, c))
    if has_videos:
        refresh_stale_evaluations(rt, campaign_id)
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        if not repo.list_videos(db, c):
            raise conflict("Render at least one video before requesting the report.")
        concepts = [concept_of(x) for x in repo.list_concepts(db, c)]
        latest = repo.latest_videos(db, c)
        evaluations: dict[str, ContentEvaluation] = {}
        for cid, v in latest.items():
            ev = repo.get_evaluation(db, v.id)
            if ev is not None and v.status == "READY":
                evaluations[cid] = ContentEvaluation.model_validate(ev.data)
        rendered = [cid for cid, v in latest.items() if v.status == "READY"]
        failed = [cid for cid, v in latest.items() if v.status == "FAILED"]
        jobs = db.scalars(select(ProcessingJob).where(ProcessingJob.campaign_id == c.id,
                                                      ProcessingJob.type != "RUN_PIPELINE")).all()
        seconds = sum((j.finished_at - j.started_at).total_seconds() for j in jobs
                      if j.started_at and j.finished_at and j.finished_at >= j.started_at)
        usage = [ProviderUsageRecord(capability=u.capability, provider=u.provider, model=u.model, units=u.units or {},
                                     estimated_cost_usd=u.estimated_cost_usd, paid=u.paid)
                 for u in repo.list_usage(db, c.id)][:500]
    engine = rt.engines.evaluation
    if engine is not None:
        try:
            report = engine.build_report(concepts, evaluations, rendered, failed, round(seconds, 2), usage)
            return CampaignReport.model_validate(report.model_dump())
        except EngineError as exc:
            raise engine_http_error(exc) from None
        except ValidationError:
            raise AppError(500, "internal_error", "The evaluation engine returned an invalid report.") from None
    # No evaluation engine installed: an honest, unscored report.
    order = [ReportVideoEntry(concept_id=x.id, title=x.title, overall_score=None, rendered=x.id in rendered,
                              test_priority=i + 1, reasoning="Not evaluated: the evaluation engine is not installed.")
             for i, x in enumerate(concepts)]
    return CampaignReport(
        concepts_total=len(concepts), videos_ready=len(rendered), videos_failed=len(failed), diversity_score=0,
        diversity_explanation="Not scored: the evaluation engine is not installed.",
        processing_seconds=round(seconds, 2), provider_usage=usage, recommended_testing_order=order,
        assumptions=["No evaluation engine was available; testing order follows concept order."],
        disclaimer=EVALUATION_DISCLAIMER,
    )
