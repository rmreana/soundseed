"""Job handlers: ANALYZE, GENERATE_CONCEPTS, REGENERATE_CONCEPT, RENDER_VIDEO, RUN_PIPELINE.

Engines are called outside DB sessions; every engine result is re-validated against the contract
models before it is persisted; results are only persisted after a final cancel/timeout check.
"""
from __future__ import annotations

import logging
from pathlib import Path

from pydantic import ValidationError
from soundseed_contracts.engines import EngineError
from soundseed_contracts.enums import AssetSource
from soundseed_contracts.models import (
    AudienceHypothesis,
    ContentEvaluation,
    CreativeConcept,
    EvaluationRequest,
    MediaProbe,
    MusicAnalysisResult,
    RenderRequest,
    RenderResult,
    UsedAsset,
    UserAsset,
    new_id,
)
from sqlalchemy import delete, select, update

from app import repositories as repo
from app.models import (
    AudienceHypothesisRow,
    AudioSegment,
    ConceptRow,
    ContentEvaluationRow,
    MusicAnalysis,
    ProcessingJob,
    RenderedVideo,
)
from app.security.spend import DbSpendGuard
from app.services.campaigns.convert import (
    analysis_of,
    audience_of,
    brief_of,
    concept_of,
    segment_of,
)
from app.services.campaigns.runtime import Runtime
from app.services.campaigns.status import recompute
from app.utils.clock import utcnow
from app.workers import JobContext, JobFailed, safe_message

log = logging.getLogger("soundseed.pipeline")

_SOURCE_LABELS = {
    AssetSource.LOCAL_PROCEDURAL: "local procedural visuals",
    AssetSource.USER_UPLOAD: "your uploaded media",
    AssetSource.STOCK: "stock media",
    AssetSource.AI_IMAGE: "AI-generated images",
    AssetSource.AI_VIDEO: "AI-generated video",
}


# Render warnings -> fixed, backend-authored notes appended to `generation_summary` (round 4). The engine's
# warning text is only MATCHED, never copied: users see these strings and nothing else.
_WARNING_NOTES: tuple[tuple[str, str], ...] = (
    ("image provider refused", "AI images unavailable: provider quota, billing or key permissions"),
    ("AI image generation stopped", "AI images stopped by consent or spend limits"),
    ("AI image generation is misconfigured", "AI images unavailable: provider misconfigured"),
    ("the AI image could not be generated", "some AI images could not be generated"),
    ("Stock visuals were not authorized", "stock visuals not authorized"),
    ("Stock visuals were unavailable", "stock visuals unavailable for some scenes"),
    ("could not be used and was replaced", "some of your media could not be used"),
    ("pinned media was not provided", "some of your media could not be used"),
)
_OTHER_NOTE = "other render warnings"
_SUMMARY_SEPARATOR = " · "
MAX_SUMMARY_CHARS = 300  # column is 500; keep the UI line short


def render_warning_notes(warnings: list[str] | tuple[str, ...]) -> list[str]:
    """Distinct fixed notes for the renderer's warnings, in first-seen order."""
    notes: list[str] = []
    other = False
    for w in list(warnings)[:50]:
        note = next((n for key, n in _WARNING_NOTES if isinstance(w, str) and key in w), None)
        if note is None:
            other = True
        elif note not in notes:
            notes.append(note)
    if other:
        notes.append(_OTHER_NOTE)
    return notes


def generation_summary(used: list[UsedAsset], warnings: list[str] | tuple[str, ...] = ()) -> str:
    text = _sources_summary(used)
    notes = render_warning_notes(warnings)
    if notes:
        kept: list[str] = []
        for note in notes:
            if len(text) + len(_SUMMARY_SEPARATOR) + len("; ".join([*kept, note])) > MAX_SUMMARY_CHARS:
                break
            kept.append(note)
        if kept:
            text += _SUMMARY_SEPARATOR + "; ".join(kept)
    return text[:MAX_SUMMARY_CHARS]


def _sources_summary(used: list[UsedAsset]) -> str:
    sources = []
    for u in used:
        if u.source not in sources:
            sources.append(u.source)
    if not sources:
        return "Composited with local FFmpeg"
    ai_providers = {u.provider for u in used if u.source == AssetSource.AI_IMAGE}
    labels = dict(_SOURCE_LABELS)
    if ai_providers == {"gemini"}:
        labels[AssetSource.AI_IMAGE] = "AI-generated images (Google Gemini)"
    text = ", ".join(labels[s] for s in sources)
    text = text[0].upper() + text[1:] + " + local FFmpeg"
    if not ({AssetSource.AI_IMAGE, AssetSource.AI_VIDEO} & set(sources)):
        text += " (no generative AI visuals)"
    return text


def _invalid(what: str) -> JobFailed:
    return JobFailed("invalid_provider_response", f"The {what} engine returned invalid data.", retryable=True)


def _unique_id(db, model, candidate: str) -> str:
    return candidate if db.get(model, candidate) is None else new_id()


class PipelineHandlers:
    def __init__(self, rt: Runtime):
        self.rt = rt

    def as_dict(self):
        return {
            "ANALYZE": self.analyze,
            "GENERATE_CONCEPTS": self.generate_concepts,
            "REGENERATE_CONCEPT": self.regenerate_concept,
            "RENDER_VIDEO": self.render_video,
            "RUN_PIPELINE": self.run_pipeline,
        }

    def _guard(self, ctx: JobContext, consent: bool = False) -> DbSpendGuard | None:
        """`None` (=> engines make no external call at all) in demo mode or without consent. Otherwise a
        guard that still re-reads consent live from the DB on every authorize()."""
        if self.rt.settings.demo_mode or not consent:
            return None
        return DbSpendGuard(self.rt.sf, self.rt.settings, ctx.campaign_id, ctx.job_id)

    def _asset_ids(self, ctx: JobContext) -> set[str]:
        with self.rt.sf() as db:
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            return {a.id for a in repo.list_assets(db, c)}

    def _check_assets(self, ctx: JobContext, concept: CreativeConcept) -> None:
        """F-006: a scene may only pin an asset that belongs to this campaign."""
        pinned = {s.asset_id for s in concept.scenes if s.asset_id}
        if not pinned:
            return
        with self.rt.sf() as db:
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            known = {a.id for a in repo.list_assets(db, c)}
        if not pinned <= known:
            raise JobFailed("invalid_concept", "A concept references media that does not belong to this campaign.")

    # ---- ANALYZE ---------------------------------------------------------------------------------
    def analyze(self, ctx: JobContext) -> None:
        with self.rt.sf() as db:
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            track = repo.get_track(db, c)
            if track is None:
                raise JobFailed("conflict", "Upload a track before analyzing.")
            track_id = track.id
            audio_path = self.rt.storage.local_path(track.storage_key)
            brief = brief_of(c)
        ctx.update(progress=0.02, stage="Analyzing music", phase="analyzing")
        result = self.rt.engines.music.analyze(audio_path, brief, progress=ctx.progress_callback(0.02, 0.95))
        try:
            result = MusicAnalysisResult.model_validate(result.model_dump())
        except (ValidationError, AttributeError):
            raise _invalid("music") from None
        ctx.check(force=True)
        with self.rt.sf() as db:
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            track = repo.get_track(db, c)
            if track is None or track.id != track_id:
                raise JobFailed("conflict", "The track changed during analysis. Analyze again.", retryable=True)
            keys = repo.delete_analysis_and_downstream(db, c.id)
            db.flush()
            segments = []
            for seg in result.segments:
                seg = seg.model_copy(update={"id": _unique_id(db, AudioSegment, seg.id)})
                segments.append(seg)
                db.add(AudioSegment(id=seg.id, campaign_id=c.id, data=seg.model_dump(mode="json"),
                                    score=seg.score, user_adjusted=False))
            result = result.model_copy(update={"segments": segments})
            db.add(MusicAnalysis(campaign_id=c.id, result=result.model_dump(mode="json")))
            db.commit()
        for k in keys:
            self.rt.storage.delete(k)

    # ---- GENERATE_CONCEPTS -----------------------------------------------------------------------
    def _creative_inputs(self, ctx: JobContext):
        with self.rt.sf() as db:
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            a = repo.get_analysis(db, c)
            if a is None:
                raise JobFailed("conflict", "Analyze the track before generating concepts.")
            segments = [segment_of(s) for s in repo.list_segments(db, c)]
            return c, brief_of(c), analysis_of(a), segments, [audience_of(x) for x in repo.list_audiences(db, c)], \
                [concept_of(x) for x in repo.list_concepts(db, c)]

    def generate_concepts(self, ctx: JobContext) -> None:
        c, brief, analysis, segments, _, _ = self._creative_inputs(ctx)
        count = int(ctx.params.get("count") or c.desired_video_count)
        count = max(1, min(count, self.rt.settings.max_campaign_videos))
        creative = self.rt.engines.creative
        guard = self._guard(ctx, brief.external_providers_consent)
        try:
            ctx.update(progress=0.05, stage="Proposing audience hypotheses", phase="concepts")
            audiences = creative.generate_audiences(brief, analysis, count=3, spend=guard)
            ctx.check(force=True)
            try:
                audiences = [AudienceHypothesis.model_validate(a.model_dump()) for a in audiences]
            except (ValidationError, AttributeError):
                raise _invalid("creative") from None
            if not audiences:
                raise _invalid("creative")
            ctx.update(progress=0.35, stage="Writing creative concepts")
            concepts = creative.generate_concepts(brief, analysis, segments, audiences, count, avoid=None, spend=guard)
            ctx.check(force=True)
        finally:
            if guard is not None:
                guard.close()
        if not concepts:
            raise _invalid("creative")
        validated = []
        for concept in concepts[:count]:
            try:
                concept = CreativeConcept.model_validate(concept.model_dump())
            except (ValidationError, AttributeError):
                raise _invalid("creative") from None
            concept = creative.validate_concept(concept, segments, audiences, asset_ids=self._asset_ids(ctx))
            self._check_assets(ctx, concept)
            validated.append(concept)
        ctx.update(progress=0.9, stage="Saving concepts")
        with self.rt.sf() as db:
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            keys = repo.delete_concepts_and_videos(db, c.id)
            db.flush()
            id_map: dict[str, str] = {}
            for i, a in enumerate(audiences):
                new = _unique_id(db, AudienceHypothesisRow, a.id)
                id_map[a.id] = new
                db.add(AudienceHypothesisRow(id=new, campaign_id=c.id, position=i,
                                             data=a.model_copy(update={"id": new}).model_dump(mode="json")))
            db.flush()
            for i, concept in enumerate(validated):
                cid = _unique_id(db, ConceptRow, concept.id)
                concept = concept.model_copy(update={"id": cid, "audience_id": id_map.get(concept.audience_id,
                                                                                         concept.audience_id)})
                db.add(ConceptRow(id=cid, campaign_id=c.id, position=i, data=concept.model_dump(mode="json"),
                                  version=1, stale_video=False))
            db.commit()
        for k in keys:
            self.rt.storage.delete(k)

    # ---- REGENERATE_CONCEPT ----------------------------------------------------------------------
    def regenerate_concept(self, ctx: JobContext) -> None:
        _c, brief, analysis, segments, audiences, current = self._creative_inputs(ctx)
        if not any(x.id == ctx.target_id for x in current):
            raise JobFailed("not_found", "The concept no longer exists.")
        creative = self.rt.engines.creative
        guard = self._guard(ctx, brief.external_providers_consent)
        try:
            ctx.update(progress=0.1, stage="Writing a new concept", phase="concepts")
            out = creative.generate_concepts(brief, analysis, segments, audiences, 1, avoid=current, spend=guard)
            ctx.check(force=True)
        finally:
            if guard is not None:
                guard.close()
        if not out:
            raise _invalid("creative")
        try:
            concept = CreativeConcept.model_validate(out[0].model_dump())
        except (ValidationError, AttributeError):
            raise _invalid("creative") from None
        concept = creative.validate_concept(concept, segments, audiences, asset_ids=self._asset_ids(ctx))
        self._check_assets(ctx, concept)
        with self.rt.sf() as db:
            row = repo.get_concept(db, ctx.owner_id, ctx.target_id)
            concept = concept.model_copy(update={"id": row.id})
            row.data = concept.model_dump(mode="json")
            row.version += 1
            row.stale_video = repo.latest_video_for_concept(db, row.id) is not None
            row.updated_at = utcnow()
            db.commit()

    # ---- RENDER_VIDEO ----------------------------------------------------------------------------
    def render_video(self, ctx: JobContext) -> None:
        rt = self.rt
        quality = ctx.params.get("quality", "final")
        with rt.sf() as db:
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            row = repo.get_concept(db, ctx.owner_id, ctx.target_id)
            concept = concept_of(row)
            concept_version = row.version
            track = repo.get_track(db, c)
            a = repo.get_analysis(db, c)
            if track is None or a is None:
                raise JobFailed("conflict", "The track or its analysis is missing. Analyze the track again.")
            analysis = analysis_of(a)
            segments = [segment_of(s) for s in repo.list_segments(db, c)]
            audiences = [audience_of(x) for x in repo.list_audiences(db, c)]
            all_concepts = [concept_of(x) for x in repo.list_concepts(db, c)]
            brief = brief_of(c)
            audio_path = rt.storage.local_path(track.storage_key)
            user_assets = []
            for asset in repo.list_assets(db, c)[:20]:
                p = rt.storage.local_path(asset.storage_key)
                if p.is_file():
                    user_assets.append(UserAsset(id=asset.id, kind=asset.kind, path=p, width=asset.width,
                                                 height=asset.height, duration_s=asset.duration_s))
            video = db.scalars(select(RenderedVideo).where(RenderedVideo.job_id == ctx.job_id)).first()
            if video is None:
                video = RenderedVideo(campaign_id=c.id, concept_id=row.id, job_id=ctx.job_id,
                                      concept_version=concept_version, status="RENDERING", quality=quality)
                db.add(video)
            else:
                video.status, video.error_message, video.concept_version = "RENDERING", None, concept_version
            db.commit()
            video_id = video.id

        ctx.update(progress=0.02, stage="Preparing assets", phase="assets")
        segment = next((s for s in segments if s.id == concept.segment_id), None)
        if segment is None:
            raise JobFailed("invalid_concept", "The concept's music segment no longer exists. Edit the concept.")
        concept = rt.engines.creative.validate_concept(concept, segments, audiences,
                                                       asset_ids={a.id for a in user_assets})
        self._check_assets(ctx, concept)
        guard = self._guard(ctx, brief.external_providers_consent)
        stored: list[str] = []
        try:
            with rt.storage.temp_dir() as out_dir:
                request = RenderRequest(
                    concept=concept, segment_start_s=segment.start_s, segment_end_s=segment.end_s,
                    audio_path=audio_path, beats=analysis.beats, song_title=brief.song_title,
                    artist_name=brief.artist_name, user_assets=user_assets, output_dir=out_dir,
                    quality=quality, external_providers_consent=brief.external_providers_consent,
                )
                ctx.update(progress=0.05, stage="Rendering video", phase="rendering")
                result = rt.engines.video.render(request, progress=ctx.progress_callback(0.05, 0.85), spend=guard)
                try:
                    result = RenderResult.model_validate(result.model_dump())
                except (ValidationError, AttributeError):
                    raise _invalid("video") from None
                for p in (result.video_path, result.thumbnail_path):
                    if not rt.storage.is_inside(Path(p), out_dir) or not Path(p).is_file() or Path(p).is_symlink():
                        raise JobFailed("render_failed", "The renderer did not produce a video file.", retryable=True)
                ctx.check(force=True)
                stored.append(rt.storage.put_file(result.video_path, c.id, "videos", "mp4"))
                stored.append(rt.storage.put_file(result.thumbnail_path, c.id, "thumbnails", "jpg"))
            with rt.sf() as db:
                v = db.get(RenderedVideo, video_id)
                if v is None:
                    raise JobFailed("conflict", "The concept was removed while rendering.")
                v.status = "READY"
                v.video_key, v.thumbnail_key = stored
                v.probe = result.probe.model_dump(mode="json")
                v.used_assets = [u.model_dump(mode="json") for u in result.used_assets]
                v.generation_summary = generation_summary(result.used_assets, result.warnings)
                v.render_seconds = result.render_seconds
                v.error_message = None
                crow = db.get(ConceptRow, ctx.target_id)
                if crow is not None and crow.version == concept_version:
                    crow.stale_video = False
                db.commit()
        except BaseException:
            for k in stored:
                rt.storage.delete(k)
            raise
        finally:
            if guard is not None:
                guard.close()
        self._evaluate(ctx, video_id, concept, all_concepts, audiences, segment, analysis, result, brief)

    def _evaluate(self, ctx, video_id, concept, all_concepts, audiences, segment, analysis, result, brief) -> None:
        engine = self.rt.engines.evaluation
        if engine is None:
            return
        ctx.update(progress=0.9, stage="Evaluating", phase="evaluating")
        guard = self._guard(ctx, brief.external_providers_consent)
        try:
            audience = next(a for a in audiences if a.id == concept.audience_id)
            fmt = next(f for f in self.rt.engines.creative.list_formats() if f.id == concept.format_id)
            req = EvaluationRequest(concept=concept, all_concepts=all_concepts, audience=audience, content_format=fmt,
                                    segment=segment, analysis=analysis, probe=result.probe,
                                    used_assets=result.used_assets, brief=brief)
            ev = ContentEvaluation.model_validate(engine.evaluate(req, spend=guard).model_dump())
        except (EngineError, ValidationError, StopIteration, AttributeError) as exc:
            log.warning("evaluation skipped", extra={"job_id": ctx.job_id, "error": safe_message(str(exc), 300)})
            return
        except Exception as exc:  # noqa: BLE001 - evaluation never fails a rendered video
            log.error("evaluation crashed", extra={"job_id": ctx.job_id, "error": safe_message(repr(exc), 300)})
            return
        finally:
            if guard is not None:
                guard.close()
        with self.rt.sf() as db:
            if db.get(RenderedVideo, video_id) is None:
                return
            existing = repo.get_evaluation(db, video_id)
            if existing:
                existing.data = ev.model_dump(mode="json")
                existing.created_at = utcnow()  # = "evaluated at" (see refresh_stale_evaluations)
            else:
                db.add(ContentEvaluationRow(video_id=video_id, campaign_id=ctx.campaign_id,
                                            data=ev.model_dump(mode="json")))
            db.commit()

    # ---- RUN_PIPELINE ----------------------------------------------------------------------------
    def run_pipeline(self, ctx: JobContext) -> None:
        rt = self.rt
        jobs = rt.jobs
        force = bool(ctx.params.get("force"))
        quality = ctx.params.get("quality", "final")

        def run_child(job_type: str, *, target_id=None, params=None) -> list[ProcessingJob]:
            with rt.sf() as db:
                c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
                job, _ = jobs.enqueue(db, c, job_type, target_id=target_id, params=params, parent_job_id=ctx.job_id)
                return job.id

        def fail_if_child_failed(done: dict[str, ProcessingJob], label: str) -> None:
            for j in done.values():
                if j.status == "CANCELED":
                    from app.workers import JobCanceled

                    raise JobCanceled()
                if j.status == "FAILED":
                    raise JobFailed(j.error_code or "failed", f"{label} failed: {j.error_message or 'unknown error'}",
                                    retryable=True)

        with rt.sf() as db:
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            if repo.get_track(db, c) is None:
                raise JobFailed("conflict", "Upload a track before running the pipeline.")
            has_analysis = repo.get_analysis(db, c) is not None
        if force or not has_analysis:
            ctx.update(progress=0.05, stage="Analyzing music")
            fail_if_child_failed(ctx.wait_for([run_child("ANALYZE")]), "Music analysis")
            force_concepts = True
        else:
            force_concepts = force
        with rt.sf() as db:
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            has_concepts = bool(repo.list_concepts(db, c))
        if force_concepts or not has_concepts:
            ctx.update(progress=0.3, stage="Generating concepts")
            done = ctx.wait_for([run_child("GENERATE_CONCEPTS", params={"replace_existing": True})])
            fail_if_child_failed(done, "Concept generation")

        with rt.sf() as db:
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            latest = repo.latest_videos(db, c)
            todo = []
            for row in repo.list_concepts(db, c):
                v = latest.get(row.id)
                current = v is not None and v.status == "READY" and v.concept_version == row.version \
                    and not row.stale_video
                if force or not current:
                    todo.append(row.id)
        if todo:
            ctx.update(progress=0.5, stage=f"Rendering {len(todo)} video(s)")
            child_ids = [run_child("RENDER_VIDEO", target_id=t, params={"quality": quality}) for t in todo]
            done = ctx.wait_for(child_ids)
            if any(j.status == "CANCELED" for j in done.values()):
                from app.workers import JobCanceled

                raise JobCanceled()

        with rt.sf() as db:
            recompute(db, ctx.campaign_id)
            c = repo.get_campaign(db, ctx.owner_id, ctx.campaign_id)
            latest = repo.latest_videos(db, c)
            total = len(repo.list_concepts(db, c))
            ready = sum(1 for v in latest.values() if v.status == "READY")
            first_error = next((v.error_message for v in latest.values() if v.status == "FAILED"), None)
        if total and ready == total:
            ctx.result_stage = "Completed"
        elif ready:
            ctx.result_stage = f"Partially completed: {ready} of {total} videos ready"
        else:
            raise JobFailed("render_failed", f"No video could be rendered: {first_error or 'unknown error'}",
                            retryable=True)


def refresh_stale_evaluations(rt: Runtime, campaign_id: str) -> int:
    """Re-run `evaluate` for READY videos whose stored evaluation predates the last change to the concept set
    (an edit, regeneration or new generation of ANY concept), so originality/diversity inputs are current.

    Only videos whose own concept is unchanged since rendering are re-evaluated (the video still shows that
    concept). A video of an edited concept keeps its old evaluation until it is re-rendered (the campaign
    `status_message` asks for that). Local and deterministic: `spend=None`, so the engine makes no external
    call. A failing evaluation keeps the stored one. Returns the number of refreshed evaluations.
    """
    engine = rt.engines.evaluation
    if engine is None:
        return 0
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        rows = repo.list_concepts(db, c)
        if not rows:
            return 0
        changed_at = max(max(r.updated_at, r.created_at) for r in rows)
        latest = repo.latest_videos(db, c)
        busy = {j.target_id for j in repo.list_jobs(db, c, active=True) if j.type == "RENDER_VIDEO"}
        todo = []
        for row in rows:
            v = latest.get(row.id)
            if v is None or v.status != "READY" or row.id in busy or not v.probe:
                continue
            if row.stale_video or v.concept_version != row.version:
                continue
            ev = repo.get_evaluation(db, v.id)
            if ev is not None and ev.created_at >= changed_at:
                continue
            todo.append((row.id, v.id, v.probe, v.used_assets or []))
        if not todo:
            return 0
        all_concepts = [concept_of(r) for r in rows]
        by_id = {x.id: x for x in all_concepts}
        audiences = [audience_of(x) for x in repo.list_audiences(db, c)]
        segments = [segment_of(s) for s in repo.list_segments(db, c)]
        a = repo.get_analysis(db, c)
        if a is None:
            return 0
        analysis = analysis_of(a)
        brief = brief_of(c)
    formats = {f.id: f for f in rt.engines.creative.list_formats()}
    refreshed = 0
    for concept_id, video_id, probe, used in todo:
        concept = by_id[concept_id]
        try:
            req = EvaluationRequest(
                concept=concept, all_concepts=all_concepts,
                audience=next(x for x in audiences if x.id == concept.audience_id),
                content_format=formats[concept.format_id],
                segment=next(s for s in segments if s.id == concept.segment_id),
                analysis=analysis, probe=MediaProbe.model_validate(probe),
                used_assets=[UsedAsset.model_validate(u) for u in used], brief=brief)
            ev = ContentEvaluation.model_validate(engine.evaluate(req, spend=None).model_dump())
        except (EngineError, ValidationError, StopIteration, KeyError, AttributeError) as exc:
            log.warning("evaluation refresh skipped", extra={"campaign_id": campaign_id,
                                                             "error": safe_message(str(exc), 300)})
            continue
        except Exception as exc:  # noqa: BLE001 - a refresh never breaks the report
            log.error("evaluation refresh crashed", extra={"campaign_id": campaign_id,
                                                           "error": safe_message(repr(exc), 300)})
            continue
        with rt.sf() as db:
            if db.get(RenderedVideo, video_id) is None:
                continue
            existing = repo.get_evaluation(db, video_id)
            if existing:
                existing.data = ev.model_dump(mode="json")
                existing.created_at = utcnow()
            else:
                db.add(ContentEvaluationRow(video_id=video_id, campaign_id=campaign_id,
                                            data=ev.model_dump(mode="json")))
            db.commit()
            refreshed += 1
    return refreshed


def on_job_failed(rt: Runtime, job: ProcessingJob) -> None:
    """A failed render marks its in-flight video row FAILED with the job's message. A user-canceled render is
    not a failure: its in-flight row (no files were stored) is removed, so the previous video stays current."""
    if job.type != "RENDER_VIDEO":
        return
    with rt.sf() as db:
        if job.status == "CANCELED":
            db.execute(delete(RenderedVideo).where(RenderedVideo.job_id == job.id,
                                                   RenderedVideo.status.in_(("PENDING", "RENDERING"))))
            db.commit()
            return
        db.execute(update(RenderedVideo).where(RenderedVideo.job_id == job.id,
                                               RenderedVideo.status.in_(("PENDING", "RENDERING")))
                   .values(status="FAILED", error_message=(job.error_message or "Render failed")[:500],
                           updated_at=utcnow()))
        db.commit()
