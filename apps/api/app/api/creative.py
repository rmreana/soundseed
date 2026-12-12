"""Analysis, segment, concept and video routes."""
from __future__ import annotations

from fastapi import APIRouter, Response
from fastapi.responses import FileResponse
from soundseed_contracts.api import (
    AnalysisOut,
    ConceptOut,
    ConceptsOut,
    ConceptUpdate,
    GenerateConceptsIn,
    JobList,
    JobOut,
    RenderIn,
    SegmentList,
    SegmentOut,
    SegmentWrite,
    VideoList,
    VideoOut,
)

from app import repositories as repo
from app.api.campaigns import media_response
from app.api.deps import RT, IdemKey, set_status
from app.api.jobs import create_job
from app.models import ConceptRow
from app.services.campaigns import operations as ops
from app.services.campaigns.convert import (
    analysis_of,
    audience_of,
    concept_out,
    job_out,
    segment_out,
    video_out,
)
from app.services.campaigns.runtime import Runtime
from app.utils.clock import as_aware
from app.utils.errors import conflict, not_found
from app.utils.text import slugify_ascii

router = APIRouter()


# ---- analysis / segments ---------------------------------------------------------------------------
@router.post("/campaigns/{campaign_id}/analyze", response_model=JobOut, status_code=202)
def analyze(campaign_id: str, response: Response, rt: RT, idem: IdemKey):
    def check(db, c):
        if repo.get_track(db, c) is None:
            raise conflict("Upload a track before analyzing.")

    job, created = create_job(rt, campaign_id, "ANALYZE", idem=idem, precheck=check)
    set_status(response, created)
    return job


@router.get("/campaigns/{campaign_id}/analysis", response_model=AnalysisOut)
def get_analysis(campaign_id: str, rt: RT):
    with rt.sf() as db:
        a = repo.get_analysis(db, repo.get_campaign(db, rt.owner_id, campaign_id))
        if a is None:
            raise not_found("Analysis")
        return AnalysisOut(campaign_id=campaign_id, result=analysis_of(a), created_at=as_aware(a.created_at))


@router.get("/campaigns/{campaign_id}/segments", response_model=SegmentList)
def list_segments(campaign_id: str, rt: RT):
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        return SegmentList(items=[segment_out(s) for s in repo.list_segments(db, c)])


@router.post("/campaigns/{campaign_id}/segments", response_model=SegmentOut, status_code=201)
def create_segment(campaign_id: str, body: SegmentWrite, rt: RT):
    return segment_out(ops.create_segment(rt, campaign_id, body))


@router.patch("/segments/{segment_id}", response_model=SegmentOut)
def update_segment(segment_id: str, body: SegmentWrite, rt: RT):
    return segment_out(ops.update_segment(rt, segment_id, body))


@router.delete("/segments/{segment_id}", status_code=204)
def delete_segment(segment_id: str, rt: RT):
    ops.delete_segment(rt, segment_id)
    return Response(status_code=204)


# ---- concepts --------------------------------------------------------------------------------------
@router.post("/campaigns/{campaign_id}/concepts", response_model=JobOut, status_code=202)
def generate_concepts(campaign_id: str, response: Response, rt: RT, idem: IdemKey, body: GenerateConceptsIn | None = None):
    body = body or GenerateConceptsIn()

    def check(db, c):
        if repo.get_analysis(db, c) is None:
            raise conflict("Analyze the track before generating concepts.")
        if repo.list_concepts(db, c) and not body.replace_existing:
            raise conflict("Concepts already exist. Set replace_existing to generate a new set.")
        if repo.has_active_jobs(db, c.id, ("RENDER_VIDEO", "REGENERATE_CONCEPT")):
            raise conflict("Wait for running renders to finish.")

    job, created = create_job(rt, campaign_id, "GENERATE_CONCEPTS", params=body.model_dump(mode="json"), idem=idem,
                              precheck=check)
    set_status(response, created)
    return job


@router.get("/campaigns/{campaign_id}/concepts", response_model=ConceptsOut)
def list_concepts(campaign_id: str, rt: RT):
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        audiences = [audience_of(a) for a in repo.list_audiences(db, c)]
        concepts = [concept_out(x) for x in repo.list_concepts(db, c)]
    used = {x.format_id for x in concepts} | {f for a in audiences for f in a.suitable_format_ids}
    formats = [f for f in rt.engines.creative.list_formats() if f.id in used]
    return ConceptsOut(audiences=audiences, concepts=concepts, formats=formats)


@router.get("/concepts/{concept_id}", response_model=ConceptOut)
def get_concept(concept_id: str, rt: RT):
    with rt.sf() as db:
        return concept_out(repo.get_concept(db, rt.owner_id, concept_id))


@router.patch("/concepts/{concept_id}", response_model=ConceptOut)
def update_concept(concept_id: str, body: ConceptUpdate, rt: RT):
    return concept_out(ops.update_concept(rt, concept_id, body))


@router.post("/concepts/{concept_id}/regenerate", response_model=JobOut, status_code=202)
def regenerate_concept(concept_id: str, response: Response, rt: RT, idem: IdemKey):
    with rt.sf() as db:
        campaign_id = repo.get_concept(db, rt.owner_id, concept_id).campaign_id

    def check(db, c):
        if repo.find_active_job(db, c.id, "RENDER_VIDEO", concept_id):
            raise conflict("This concept is being rendered.")

    job, created = create_job(rt, campaign_id, "REGENERATE_CONCEPT", target_id=concept_id, idem=idem, precheck=check)
    set_status(response, created)
    return job


def _render_precheck(db, c):
    if repo.get_track(db, c) is None or repo.get_analysis(db, c) is None:
        raise conflict("Upload and analyze a track first.")


@router.post("/concepts/{concept_id}/render", response_model=JobOut, status_code=202)
def render_concept(concept_id: str, response: Response, rt: RT, idem: IdemKey, body: RenderIn | None = None):
    body = body or RenderIn()
    with rt.sf() as db:
        campaign_id = repo.get_concept(db, rt.owner_id, concept_id).campaign_id

    def check(db, c):
        _render_precheck(db, c)
        if repo.find_active_job(db, c.id, "REGENERATE_CONCEPT", concept_id):
            raise conflict("This concept is being regenerated.")

    job, created = create_job(rt, campaign_id, "RENDER_VIDEO", target_id=concept_id,
                              params=body.model_dump(mode="json"), idem=idem, precheck=check)
    set_status(response, created)
    return job


@router.post("/campaigns/{campaign_id}/videos", response_model=JobList, status_code=202)
def render_all(campaign_id: str, response: Response, rt: RT, body: RenderIn | None = None):
    body = body or RenderIn()
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        _render_precheck(db, c)
        concepts = repo.list_concepts(db, c)
        if not concepts:
            raise conflict("Generate concepts before rendering.")
        latest = repo.latest_videos(db, c)
        items = []
        for row in concepts:
            v = latest.get(row.id)
            if v is not None and v.status == "READY" and v.concept_version == row.version and not row.stale_video:
                continue
            job, _ = rt.jobs.enqueue(db, c, "RENDER_VIDEO", target_id=row.id, params=body.model_dump(mode="json"))
            items.append(job_out(job))
    response.status_code = 202 if items else 200
    return JobList(items=items)


# ---- videos ----------------------------------------------------------------------------------------
@router.get("/campaigns/{campaign_id}/videos", response_model=VideoList)
def list_videos(campaign_id: str, rt: RT):
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        order = {x.id: x.position for x in repo.list_concepts(db, c)}
        latest = sorted(repo.latest_videos(db, c).values(), key=lambda v: order.get(v.concept_id, 0))
        return VideoList(items=[video_out(db, v) for v in latest])


@router.get("/videos/{video_id}", response_model=VideoOut)
def get_video(video_id: str, rt: RT):
    with rt.sf() as db:
        return video_out(db, repo.get_video(db, rt.owner_id, video_id))


def _ready_video(rt: Runtime, video_id: str):
    with rt.sf() as db:
        v = repo.get_video(db, rt.owner_id, video_id)
        if v.status != "READY" or not v.video_key:
            raise not_found("Video")
        c = repo.get_campaign(db, rt.owner_id, v.campaign_id)
        concept = db.get(ConceptRow, v.concept_id)
        position = (concept.position + 1) if concept else 1
        return v, c.song_title, position


@router.get("/videos/{video_id}/stream", response_class=FileResponse,
            responses={200: {"content": {"video/mp4": {}}}, 206: {"description": "Partial content"}})
def stream_video(video_id: str, rt: RT):
    v, _, _ = _ready_video(rt, video_id)
    return media_response(rt, v.video_key)


@router.get("/videos/{video_id}/download", response_class=FileResponse,
            responses={200: {"content": {"video/mp4": {}}}})
def download_video(video_id: str, rt: RT):
    v, title, position = _ready_video(rt, video_id)
    name = f"{slugify_ascii(title)}-video-{position}.mp4"
    return media_response(rt, v.video_key, download_name=name)


@router.get("/videos/{video_id}/thumbnail", response_class=FileResponse,
            responses={200: {"content": {"image/jpeg": {}}}})
def video_thumbnail(video_id: str, rt: RT):
    with rt.sf() as db:
        v = repo.get_video(db, rt.owner_id, video_id)
        if v.status != "READY" or not v.thumbnail_key:
            raise not_found("Thumbnail")
        key = v.thumbnail_key
    return media_response(rt, key)
