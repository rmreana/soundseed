"""Campaign, track and media-asset routes."""
from __future__ import annotations

import shutil
import uuid

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from soundseed_contracts.api import (
    CampaignCreate,
    CampaignList,
    CampaignOut,
    CampaignUpdate,
    MediaAssetList,
    MediaAssetOut,
    TrackOut,
)

from app import repositories as repo
from app.api.deps import RT
from app.api.uploads import receive_single_file
from app.services.campaigns import operations as ops
from app.services.campaigns.convert import asset_out, campaign_out, track_out
from app.services.campaigns.runtime import Runtime
from app.utils.errors import not_found

router = APIRouter()

MEDIA_TYPES = {"wav": "audio/wav", "mp4": "video/mp4", "jpg": "image/jpeg", "png": "image/png",
               "webp": "image/webp"}


def media_response(rt: Runtime, key: str, *, download_name: str | None = None) -> FileResponse:
    path = rt.storage.local_path(key)
    if not path.is_file():
        raise not_found("File")
    ext = key.rsplit(".", 1)[-1]
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=0"}
    resp = FileResponse(path, media_type=MEDIA_TYPES[ext], headers=headers,
                        content_disposition_type="attachment" if download_name else "inline",
                        filename=download_name)
    if not download_name:
        resp.headers["Content-Disposition"] = "inline"
    return resp


# ---- campaigns -------------------------------------------------------------------------------------
@router.post("/campaigns", response_model=CampaignOut, status_code=201)
def create_campaign(body: CampaignCreate, rt: RT):
    c = ops.create_campaign(rt, body)
    with rt.sf() as db:
        return campaign_out(db, repo.get_campaign(db, rt.owner_id, c.id))


@router.get("/campaigns", response_model=CampaignList)
def list_campaigns(rt: RT):
    with rt.sf() as db:
        return CampaignList(items=[campaign_out(db, c) for c in repo.list_campaigns(db, rt.owner_id)])


@router.get("/campaigns/{campaign_id}", response_model=CampaignOut)
def get_campaign(campaign_id: str, rt: RT):
    with rt.sf() as db:
        return campaign_out(db, repo.get_campaign(db, rt.owner_id, campaign_id))


@router.patch("/campaigns/{campaign_id}", response_model=CampaignOut)
def update_campaign(campaign_id: str, body: CampaignUpdate, rt: RT):
    ops.update_campaign(rt, campaign_id, body)
    with rt.sf() as db:
        return campaign_out(db, repo.get_campaign(db, rt.owner_id, campaign_id))


@router.delete("/campaigns/{campaign_id}", status_code=204)
def delete_campaign(campaign_id: str, rt: RT):
    ops.delete_campaign(rt, campaign_id)
    return Response(status_code=204)


# ---- uploads ---------------------------------------------------------------------------------------
async def _with_upload(request: Request, rt: Runtime, campaign_id: str, store):
    def check():
        with rt.sf() as db:
            repo.get_campaign(db, rt.owner_id, campaign_id)

    await run_in_threadpool(check)
    work_dir = rt.storage.root / "_tmp" / uuid.uuid4().hex  # fresh per-upload dir inside the storage root
    work_dir.mkdir(mode=0o700)
    try:
        path, filename = await receive_single_file(request, work_dir, rt.settings.max_upload_bytes)
        return await run_in_threadpool(store, rt, campaign_id, path, work_dir, filename)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


@router.post("/campaigns/{campaign_id}/track", response_model=TrackOut, status_code=201,
             openapi_extra={"requestBody": {"content": {"multipart/form-data": {"schema": {
                 "type": "object", "required": ["file"],
                 "properties": {"file": {"type": "string", "format": "binary"}}}}}, "required": True}})
async def upload_track(campaign_id: str, request: Request, rt: RT):
    t = await _with_upload(request, rt, campaign_id, ops.store_track)
    return track_out(t)


@router.get("/campaigns/{campaign_id}/track", response_model=TrackOut)
def get_track(campaign_id: str, rt: RT):
    with rt.sf() as db:
        t = repo.get_track(db, repo.get_campaign(db, rt.owner_id, campaign_id))
        if t is None:
            raise not_found("Track")
        return track_out(t)


@router.get("/campaigns/{campaign_id}/track/audio", response_class=FileResponse,
            responses={200: {"content": {"audio/wav": {}}}, 206: {"description": "Partial content"}})
def get_track_audio(campaign_id: str, rt: RT):
    with rt.sf() as db:
        t = repo.get_track(db, repo.get_campaign(db, rt.owner_id, campaign_id))
        if t is None:
            raise not_found("Track")
        key = t.storage_key
    return media_response(rt, key)


@router.post("/campaigns/{campaign_id}/assets", response_model=MediaAssetOut, status_code=201,
             openapi_extra={"requestBody": {"content": {"multipart/form-data": {"schema": {
                 "type": "object", "required": ["file"],
                 "properties": {"file": {"type": "string", "format": "binary"}}}}}, "required": True}})
async def upload_asset(campaign_id: str, request: Request, rt: RT):
    a = await _with_upload(request, rt, campaign_id, ops.store_asset)
    return asset_out(a)


@router.get("/campaigns/{campaign_id}/assets", response_model=MediaAssetList)
def list_assets(campaign_id: str, rt: RT):
    with rt.sf() as db:
        c = repo.get_campaign(db, rt.owner_id, campaign_id)
        return MediaAssetList(items=[asset_out(a) for a in repo.list_assets(db, c)])


@router.get("/assets/{asset_id}/content", response_class=FileResponse,
            responses={200: {"content": {"image/jpeg": {}, "image/png": {}, "image/webp": {}, "video/mp4": {}}}})
def get_asset_content(asset_id: str, rt: RT):
    with rt.sf() as db:
        key = repo.get_asset(db, rt.owner_id, asset_id).storage_key
    return media_response(rt, key)


@router.delete("/assets/{asset_id}", status_code=204)
def delete_asset(asset_id: str, rt: RT):
    ops.delete_asset(rt, asset_id)
    return Response(status_code=204)
