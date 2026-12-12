# Architecture

Status: v1 (manager-owned). Source of truth for interfaces: `packages/contracts/soundseed_contracts/`.

## Shape
Local-first, two processes, no other infrastructure.

```
Browser ──HTTP──> Next.js dev/prod server (apps/web, 127.0.0.1:3000)   UI only, no secrets
   └────HTTP────> FastAPI (apps/api, 127.0.0.1:8000, /api/v1)
                    ├─ API layer        app/api/        validation, error envelope, origin/header guard
                    ├─ Repositories     app/models, app/repositories   SQLAlchemy 2 + SQLite (WAL)
                    ├─ Storage          app/services/storage           LocalStorage (S3-ready interface)
                    ├─ Job worker       app/workers                    persistent jobs, bounded thread pool
                    ├─ Pipeline         app/services/campaigns         state machine, stage reuse
                    └─ Engines (pure, synchronous, contract-typed)
                         music       app/services/music        librosa + ffmpeg/ffprobe
                         creative    app/services/creative     format library, demo templates, LLM adapter
                         video       app/services/video        asset providers + FFmpeg renderer
                         evaluation  app/services/evaluation   deterministic + heuristic scoring
```

Engines implement the Protocols in `soundseed_contracts.engines` and are constructed by
`app.services.<name>.get_engine(EngineSettings)`. They know nothing about the DB or HTTP. The backend
owns persistence, IDs' storage, jobs, spending control (`SpendGuard`) and all file placement.

## Pipeline
```
upload ─> MusicEngine.normalize ─> canonical WAV in storage            (TRACK_UPLOADED)
ANALYZE job ─> MusicEngine.analyze ─> analysis + 3–5 segments          (ANALYZING → ANALYSIS_COMPLETE)
GENERATE_CONCEPTS job ─> CreativeEngine.generate_audiences/concepts    (GENERATING_CONCEPTS → CONCEPTS_READY)
RENDER_VIDEO job (one per concept) ─> VideoEngine.render ─> ffprobe    (GENERATING_ASSETS/RENDERING)
                                   ─> EvaluationEngine.evaluate        (EVALUATING)
all ok → COMPLETED · some ok → PARTIALLY_COMPLETED · none ok → FAILED
```
`RUN_PIPELINE` is a parent job that enqueues the missing stages in order and reuses completed ones.
One failed render never fails the others; each can be retried or the concept regenerated.

## Jobs
- Rows in `processing_jobs`; a single in-process dispatcher polls QUEUED jobs and runs them on a
  `ThreadPoolExecutor(max_workers=MAX_CONCURRENT_JOBS)`. Progress/stage are written to the row; the UI polls.
- Dedup: an active (QUEUED/RUNNING) job with the same (type, campaign, target) is returned instead of a
  new one. Optional `Idempotency-Key` header is stored and honored for 24h.
- Timeouts per job type; bounded attempts (`max_attempts`, default 2 for retryable EngineErrors).
- Startup recovery: RUNNING jobs found at boot are marked FAILED (`interrupted`, retryable) and campaign
  status is recomputed. Nothing is silently resumed mid-external-call (prevents duplicate charges).

## Providers and demo mode
| Capability | Default (no keys) | Optional live adapter |
|---|---|---|
| Concepts / audiences | `demo-templates` (deterministic, labeled DEMO_TEMPLATE) | `anthropic` (Messages API over httpx) |
| Visuals | `local-procedural` (Pillow/FFmpeg generated, labeled) + user uploads | `pexels` stock (license tracked) |
| Rendering | local FFmpeg | — |
| Evaluation | heuristic | — |
| Transcription, AI image, AI video | disabled (interface only, reported as disabled) | future |

Live adapters run only when: key is real (not placeholder) AND provider selected in env AND campaign
`external_providers_consent` AND (if paid) `SpendGuard.authorize` passes
(`ALLOW_PAID_GENERATION=true`, per-campaign count and USD caps > 0). Failure of a live adapter falls back
to the local one and the result is labeled with what was actually used.

## Security posture (summary; see SECURITY.md)
- No authentication in the MVP ⇒ **loopback only**. The API refuses to start when `APP_HOST` is not a
  loopback address or `APP_ENV=production`. A single implicit local owner row exists so every resource
  has an owner and the code path for ownership checks is present for a future auth layer.
- Browser-origin defenses for a localhost API: strict CORS allowlist, `TrustedHostMiddleware`
  (Host must be localhost/127.0.0.1 — DNS-rebinding defense), every mutating request must carry
  `X-Soundseed-Client: web` (forces a CORS preflight, blocking cross-site form/multipart posts) and, when an
  `Origin` header is present, it must be allowlisted.
- Media: content validation, canonical re-encode, random storage names, FFmpeg arg arrays with protocol
  whitelist, timeouts, Pillow-rasterized text.
- AI: untrusted-data delimiting, schema validation, no tools, no file/URL selection by model output.
- Spending and publication: paid calls off by default; no publishing capability exists at all.

## Layout
```
apps/api/app/{main.py,config.py,api/,schemas/,models/,repositories/,workers/,security/,utils/}   backend
apps/api/app/services/{campaigns,storage}/                                                        backend
apps/api/app/services/music/                                                                      music-engine
apps/api/app/services/{creative,audience}/  assets/content-templates/                             creative-ai
apps/api/app/services/video/                                                                      video-engine
apps/api/app/services/evaluation/                                                                 evaluation
apps/api/app/providers/{llm,stock,...}       owned by the engine that uses the provider
apps/api/tests/{backend,music,creative,video,evaluation,integration,security}/
apps/web/                                                                                         frontend
packages/contracts/  docs/  scripts/  assets/demo/
```
Runtime: `scripts/dev-api.sh` (runs `python -m app`: loopback check, `proxy_headers=False`). Do not start
the app with bare `uvicorn` (F-026).
