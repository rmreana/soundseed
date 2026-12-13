# **⚠️ THIS REQUIRES A GEMINI API KEY AND A CLAUDE API KEY. YOU MUST ENTER BOTH TO RUN THE DEMO ON YOUR OWN MACHINE.**

**Copy `.env.example` to `.env` and set `GEMINI_API_KEY` and `ANTHROPIC_API_KEY` before starting the app.**

---

# Soundseed — AI Music Promotion Engine

**One song. Endless content. Smarter promotion.**

Upload one track and Soundseed turns it into a short-form video campaign: it analyzes the music, picks the
most promotable excerpts, proposes audience hypotheses and 3–5 distinct creative concepts with
storyboards, renders 9:16 videos cut to the beat, scores them with transparent heuristics and shows
everything in a campaign studio where each video can be edited, regenerated, previewed and downloaded.

Built for the Hackstage.ai competition as a **local-first MVP**. It runs on your own machine and needs
your own Google Gemini API key and Anthropic (Claude) API key, entered in `.env` before you start it.

> **Local only.** The app has no authentication. It binds to `127.0.0.1` and refuses to start otherwise.
> Do not expose it to a network. See [SECURITY.md](SECURITY.md).

## How it works
```
upload ─> normalize audio ─> analysis (BPM, beats, energy, sections, vocals, mood)
       ─> 3–5 excerpts (suitability + diversity) ─> audience hypotheses + creative concepts
       ─> 9:16 render per concept (FFmpeg, beat-synced cuts, captions) ─> heuristic evaluation ─> studio
```
- **Backend:** FastAPI + SQLite + an in-process job worker (`apps/api`).
- **Frontend:** Next.js campaign studio (`apps/web`).
- **Engines:** music (librosa), creative (format library, templates, LLM adapters), video (Pillow +
  FFmpeg), evaluation (heuristics) — pure libraries behind shared contracts (`packages/contracts`).

## Requirements
macOS or Linux · Python 3.13 · Node 20+ · FFmpeg + FFprobe on `PATH` (libx264 and aac).

**API keys (required):** a Google Gemini API key and an Anthropic (Claude) API key.

## Setup
```bash
python3 -m venv .venv
.venv/bin/pip install --require-hashes --no-deps -r apps/api/requirements.lock.hashed   # pinned, hash-verified
( cd apps/web && npm ci )
cp .env.example .env            # required: then enter your API keys (below)
```

Open `.env` and replace the placeholders with your own keys before running the app:

```bash
GEMINI_API_KEY=YOUR_GEMINI_API_KEY
ANTHROPIC_API_KEY=YOUR_ANTHROPIC_API_KEY
```

## Run
```bash
scripts/dev-api.sh                                   # API → http://127.0.0.1:8000/api/v1
( cd apps/web && npm run build && npm run start )    # Web → http://127.0.0.1:3000   (or: npm run dev)
```
Open http://127.0.0.1:3000 → **Create campaign** → upload a song (or the included original demo track
`assets/demo/soundseed-demo-track.wav`) → the pipeline runs and the studio fills with playable,
downloadable MP4s. A step-by-step walkthrough is in [docs/DEMO.md](docs/DEMO.md).

Always start the API with `scripts/dev-api.sh` (or `python -m app`), never with bare `uvicorn`.

## What is real and what is demo
| Part | Runs locally | Uses your API keys |
|---|---|---|
| Audio analysis and excerpt selection | Real, local (librosa) | — |
| Audiences and concepts | Deterministic templates, labeled `DEMO_TEMPLATE` | Google Gemini or Anthropic Claude |
| Visuals | Procedural on-device graphics + your own uploads, labeled | Gemini AI images · Gemini Omni AI video clips · Pexels stock photos |
| Rendering | Real, local FFmpeg (1080×1920 H.264/AAC, 30 fps) | — |
| Evaluation | Heuristic creative-quality estimates with explanations | — |

Scores are heuristic estimates, never predictions of views or virality. Audience segments are hypotheses,
not analytics. Content formats are a curated library, not live trend data.

## Entering your API keys
Put both keys in `.env` (git-ignored, read server-side only; placeholder values such as `YOUR_*` are
treated as "not configured"), then restart the API.

| Goal | Settings |
|---|---|
| Concepts by Gemini | `GEMINI_API_KEY`, `LLM_PROVIDER=gemini`, `DEMO_MODE=false` |
| AI scene images by Gemini | `GEMINI_API_KEY`, `IMAGE_PROVIDER=gemini`, `DEMO_MODE=false` (billed Google project) |
| AI video clips (Gemini Omni) | `GEMINI_API_KEY`, `VIDEO_PROVIDER=veo`, `DEMO_MODE=false` (billed Google project) |
| Concepts by Claude | `ANTHROPIC_API_KEY`, `LLM_PROVIDER=anthropic`, `DEMO_MODE=false` |
| Stock photos | `PEXELS_API_KEY`, `STOCK_PROVIDER=pexels`, `DEMO_MODE=false` |

A provider is only called for a campaign whose **external providers** consent box is ticked. Paid calls
also need `ALLOW_PAID_GENERATION=true` and `MAX_PAID_GENERATIONS_PER_CAMPAIGN`, `MAX_CAMPAIGN_COST_USD`,
`MAX_TOTAL_COST_USD` above zero; these cap the app's estimated spend. If a provider fails, the app falls
back to local generation and labels the result with what was actually used.

Check what a Gemini key can do (the default run is free and only lists models):
```bash
PYTHONPATH=apps/api:packages/contracts .venv/bin/python scripts/check_google_ai.py
```

Provider status: Gemini concept generation has been run live; Gemini images and Omni video are built and
mock-tested and need a billed Google project; Anthropic and Pexels are mock-tested only.

## Tests
```bash
PYTHONPATH=apps/api:packages/contracts .venv/bin/python -m pytest apps/api/tests -q
( cd apps/web && npm run lint && npx tsc --noEmit && npm test && npm run build )
```
Tests never hit the network or need keys. Details: [docs/TEST_PLAN.md](docs/TEST_PLAN.md).

## Tuning excerpt selection
Excerpts are chosen for promotional suitability and for being different from each other (Maximal Marginal
Relevance). In `.env`: `SEGMENT_DIVERSITY_WEIGHT` (0 = most suitable only, 1 = most varied; default 0.35)
and `SEGMENT_MIN_RELEVANCE_RATIO` (default 0.6).

## Repository map
```
apps/api/app/             FastAPI backend: api/, models/, repositories/, workers/, security/, services/
  services/music          audio validation, analysis, excerpt selection
  services/creative       format library, demo templates, LLM adapters, validation
  services/video          asset resolution + FFmpeg renderer (AI image / video clients optional)
  services/evaluation     heuristic scoring + campaign report
  providers/net           the single outbound-HTTP module (host allowlist, SSRF guards, spend guard)
apps/web/                 Next.js app (landing, dashboard, create, campaign studio)
packages/contracts/       shared Pydantic contracts (engine interfaces, API schemas)
assets/content-templates  curated content formats
assets/demo/              original synthesized demo song
scripts/                  dev server, demo-track generator, evaluation and key-check tools
docs/                     architecture, API + data contracts, product, demo script, test plan
```

## Documentation
[Architecture](docs/ARCHITECTURE.md) · [API contract](docs/API_CONTRACT.md) ·
[Data contracts](docs/DATA_CONTRACTS.md) · [Product](docs/PRODUCT.md) · [Demo](docs/DEMO.md) ·
[Test plan](docs/TEST_PLAN.md) · [Security](SECURITY.md)

## Known limitations
- No accounts or authentication; single local user; not deployable publicly as is.
- Demo-mode concepts are templates and demo visuals are abstract procedural graphics.
- Structure, chorus, vocal and mood detection are heuristics tuned on limited material.
- Jobs run in-process; a restart marks interrupted jobs as failed (retryable).
- No publishing, scheduling, analytics or A/B testing.

## Roadmap
Authenticated multi-user deployment (PostgreSQL, object storage, isolated media workers) · transcription ·
authorized trend data · publishing with human approval · performance tracking and A/B-driven optimization.
