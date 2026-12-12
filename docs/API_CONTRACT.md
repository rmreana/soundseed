# API contract — `/api/v1`

Bodies are the models in `soundseed_contracts/api.py` (names in the table). JSON unless noted.
OpenAPI is served at `/api/v1/openapi.json` (docs UI at `/api/v1/docs`, development only).

## Cross-cutting rules
- **Auth:** none (local-only MVP). Server binds loopback and refuses otherwise. All data belongs to the
  single local owner; handlers still resolve resources through owner-scoped repository calls.
- **Mutations** (POST/PATCH/PUT/DELETE) must send header `X-Soundseed-Client: web`; missing → 403
  `forbidden_client`. If `Origin` is present it must be in `ALLOWED_ORIGINS` → else 403 `forbidden_origin`.
- **Content types:** JSON bodies require `application/json`; uploads require `multipart/form-data` with
  one part named `file`. Otherwise 415 `unsupported_media_type`.
- **Errors:** always `ErrorResponse` = `{"error":{"code","message","details?","request_id"}}`.
  400 `bad_request` · 403 · 404 `not_found` (also for malformed IDs) · 409 `conflict` (wrong state, e.g.
  analyze without track) · 413 `payload_too_large` · 415 · 422 `validation_error` (with `details`) ·
  422 `unsupported_media` / `audio_too_long` · 429 `rate_limited` · 402 `spend_limit` · 500 `internal_error`.
  Never stack traces, paths or configuration.
- **IDs:** 32 lowercase hex chars. Unknown or malformed → 404.
- **Jobs:** job-creating endpoints return `202` + `JobOut`. If an equivalent job is already QUEUED/RUNNING
  the existing job is returned with `200`. Optional `Idempotency-Key` header (≤64 chars).
- **Progress:** poll `GET /jobs/{id}` or `GET /campaigns/{id}/jobs?active=true` (recommended 1 s).
- **Media responses** support HTTP Range, send `X-Content-Type-Options: nosniff` and a fixed content type
  derived from server-side validation (never from the upload).
- **Rate limits:** per-client-IP token bucket on mutating and job-creating routes (429 + `Retry-After`).
- **Security headers** on every response: `X-Content-Type-Options`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, `Cross-Origin-Resource-Policy` (same-site), restrictive
  `Content-Security-Policy` for API responses, `Permissions-Policy`.

## Routes
| Method & path | Request | Success | Notes |
|---|---|---|---|
| GET `/health` | – | 200 `HealthOut` | no config details |
| GET `/capabilities` | – | 200 `CapabilitiesOut` | provider availability, never secrets |
| GET `/formats` | – | 200 `list[ContentFormat]` | curated library |
| POST `/campaigns` | `CampaignCreate` | 201 `CampaignOut` | status DRAFT |
| GET `/campaigns` | – | 200 `CampaignList` | newest first |
| GET `/campaigns/{id}` | – | 200 `CampaignOut` | |
| PATCH `/campaigns/{id}` | `CampaignUpdate` | 200 `CampaignOut` | |
| DELETE `/campaigns/{id}` | – | 204 | deletes rows + stored files; 409 while jobs RUNNING |
| POST `/campaigns/{id}/track` | multipart `file` (mp3/wav/m4a) | 201 `TrackOut` | validates by content, normalizes; replaces previous track and invalidates analysis/concepts/videos; → TRACK_UPLOADED |
| GET `/campaigns/{id}/track` | – | 200 `TrackOut` | 404 if none |
| GET `/campaigns/{id}/track/audio` | – | 200/206 `audio/wav` | canonical audio, Range |
| POST `/campaigns/{id}/assets` | multipart `file` (jpg/png/webp/mp4/mov) | 201 `MediaAssetOut` | optional user visuals, max 20 |
| GET `/campaigns/{id}/assets` | – | 200 `MediaAssetList` | |
| GET `/assets/{id}/content` | – | 200/206 | re-encoded copy |
| DELETE `/assets/{id}` | – | 204 | |
| POST `/campaigns/{id}/analyze` | – | 202 `JobOut` | 409 without track |
| GET `/campaigns/{id}/analysis` | – | 200 `AnalysisOut` | 404 until complete |
| GET `/campaigns/{id}/segments` | – | 200 `SegmentList` | best score first |
| POST `/campaigns/{id}/segments` | `SegmentWrite` | 201 `SegmentOut` | custom excerpt, server-scored |
| PATCH `/segments/{id}` | `SegmentWrite` | 200 `SegmentOut` | adjust; marks dependent concepts `stale_video` |
| DELETE `/segments/{id}` | – | 204 | 409 if referenced by a concept |
| POST `/campaigns/{id}/concepts` | `GenerateConceptsIn` | 202 `JobOut` | 409 without analysis |
| GET `/campaigns/{id}/concepts` | – | 200 `ConceptsOut` | |
| GET `/concepts/{id}` | – | 200 `ConceptOut` | |
| PATCH `/concepts/{id}` | `ConceptUpdate` | 200 `ConceptOut` | re-validated; version+1 |
| POST `/concepts/{id}/regenerate` | – | 202 `JobOut` | replaces this concept only, distinct from the others |
| POST `/concepts/{id}/render` | `RenderIn` | 202 `JobOut` | render/re-render one video |
| POST `/campaigns/{id}/videos` | `RenderIn` | 202 `JobList` | render every concept lacking a current READY video |
| GET `/campaigns/{id}/videos` | – | 200 `VideoList` | latest per concept |
| GET `/videos/{id}` | – | 200 `VideoOut` | |
| GET `/videos/{id}/stream` | – | 200/206 `video/mp4` | inline |
| GET `/videos/{id}/download` | – | 200 `video/mp4` | `Content-Disposition: attachment` with safe generated filename |
| GET `/videos/{id}/thumbnail` | – | 200 `image/jpeg` | |
| POST `/campaigns/{id}/run` | `RunPipelineIn` | 202 `JobOut` | full pipeline, reuses stages |
| GET `/campaigns/{id}/jobs` | `?active=bool` | 200 `JobList` | newest first |
| GET `/jobs/{id}` | – | 200 `JobOut` | |
| POST `/jobs/{id}/retry` | – | 202 `JobOut` | only FAILED/CANCELED; new attempt |
| POST `/jobs/{id}/cancel` | – | 200 `JobOut` | QUEUED → CANCELED; RUNNING → cooperative cancel |
| GET `/campaigns/{id}/report` | – | 200 `ReportOut` | 409 before any video attempt |

There is deliberately no endpoint that publishes content, fetches an arbitrary URL, or changes
configuration.

## Clarifications (v1.2, from implementation)
- `POST /campaigns/{id}/concepts` → 409 when concepts already exist and `replace_existing` is false.
- `POST /campaigns/{id}/videos` → 200 with an empty list when nothing needs rendering.
- Engine error mapping: `invalid_concept`/`invalid_segment`/`invalid_request`/`unsupported_media`/
  `audio_too_long` 422 · `no_distinct_concept` 409 · `media_tools_unavailable` 503 · `spend_limit` 402 ·
  `consent_required` 403. Global job-queue cap → 429.
- `/api/v1/docs` is disabled (no CDN-loaded UI); `/api/v1/openapi.json` remains.
- Media GET routes answer allowlisted origins with CORS headers (the UI loads media with
  `crossOrigin="anonymous"`), exposing `Content-Range`, `Accept-Ranges`, `Content-Length`,
  `Content-Disposition`.
