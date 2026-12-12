# Data contracts

The Pydantic models in `packages/contracts/soundseed_contracts/` ARE the contract (version in
`__init__.py: CONTRACT_VERSION`). This file explains them; if they disagree, the code wins.

| Module | Contents |
|---|---|
| `enums.py` | Campaign/job/video states, segment types, platforms, asset sources, generation modes |
| `models.py` | Engine DTOs: `CampaignBrief`, `MusicAnalysisResult`, `SegmentCandidate`, `ContentFormat`, `AudienceHypothesis`, `CreativeConcept`/`StoryboardScene`, `RenderRequest`/`RenderResult`, `ContentEvaluation`, `CampaignReport` |
| `engines.py` | `MusicEngine`, `CreativeEngine`, `VideoEngine`, `EvaluationEngine` Protocols, `EngineSettings`, `EngineError`, `SpendGuard`, `ProviderUsageRecord` |
| `api.py` | HTTP request/response bodies |
| `secrets.py` | `usable_secret`, `is_placeholder_secret`, `redact` |

## Rules
- Seconds as floats. Beats/onsets/sections are absolute track times. Scene times are relative to the
  segment start; scenes are contiguous from 0 and `scenes[-1].end_s` must be ≤ segment duration (+0.05s)
  and ≥ 5s.
- IDs: `uuid4().hex`, created by the producing component, persisted unchanged.
- Segments are 5–30 s (engine proposals should be 10–25 s).
- `generation_mode` / `UsedAsset.source` must reflect what actually produced the content.
- Scores are 0–100 heuristics; `EVALUATION_DISCLAIMER` accompanies every evaluation and report.
- Models use `extra="forbid"`; all free text is length-bounded. LLM/provider output is parsed into these
  models and rejected on any violation.

## Persistent entities (backend-owned tables)
`users` (single local owner) · `campaigns` (brief + status, owner_id) · `tracks` (1:1 campaign; storage
keys, TrackInfo) · `music_analyses` (1:1 campaign; result JSON) · `audio_segments` (N; SegmentCandidate +
user_adjusted) · `audience_hypotheses` (N) · `creative_concepts` (N; concept JSON, version) ·
`media_assets` (N; user uploads) · `rendered_videos` (N per concept, latest wins; storage keys, probe,
used_assets) · `content_evaluations` (1:1 video) · `processing_jobs` · `provider_usage`.
All children cascade-delete with the campaign; deleting a campaign also deletes its storage prefix.
Large media lives in `STORAGE_PATH/<campaign_id>/…` under random names, never in the DB.

## Change control
Only the manager edits contracts. Request changes in your agent report; additive optional fields are
preferred. Every change bumps `CONTRACT_VERSION`.
