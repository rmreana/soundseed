# Test plan

## Layers
1. **Engine unit tests** (`apps/api/tests/{music,creative,video,evaluation}`) — synthesized fixtures, no network.
2. **Backend tests** (`apps/api/tests/backend`) — API with fake engines: validation, state machine, jobs,
   dedup/idempotency, recovery, error envelope, origin/header guard, upload limits.
3. **Integration** (`apps/api/tests/integration`) — real engines, demo mode: upload synthesized song →
   ≥3 MP4s; ffprobe asserts 9:16, H.264/AAC, 30 fps, duration ≈ segment; audio excerpt correctness.
4. **Security tests** (`apps/api/tests/security`) — the adversarial categories in spec §24.
5. **Browser** (`apps/web/e2e`) — create → upload → run → preview → download; XSS rendering checks.
6. **Manager acceptance** — the 14 functional criteria, run by hand against the running app.

## Results
_To be filled by qa and the manager with commands, counts and dates. Anything not run is listed as UNVERIFIED._

### QA run — Phase 5 (qa agent, 2026-12-12)
Tested commit **`52baab8`** (`main` as merged into `test/integration`; the QA suite itself was added on top in
this branch). macOS arm64, Python 3.13 shared venv, FFmpeg 9.0.2, Node 26.15 / npm 11, Google Chrome (headless).
Python commands run from the worktree root with `PYTHONPATH=apps/api:packages/contracts`; `PY` = the shared venv
python. Durations are wall-clock as measured by the shell.

#### Automated suites
| Suite | Command | Passed | Failed | Other | Time | Commit |
|---|---|---|---|---|---|---|
| backend | `PY -m pytest apps/api/tests/backend -q` | 99 | 0 | – | 14 s | 52baab8 |
| creative | `PY -m pytest apps/api/tests/creative -q` | 103 | 0 | – | 1 s | 52baab8 |
| evaluation | `PY -m pytest apps/api/tests/evaluation -q` | 19 | 0 | – | 7 s | 52baab8 |
| music | `PY -m pytest apps/api/tests/music -q` | 54 | 0 | – | 7 s | 52baab8 |
| security | `PY -m pytest apps/api/tests/security -q` | 167 | 0 | – | 14 s | 52baab8 |
| video | `PY -m pytest apps/api/tests/video -q` | 126 | 0 | – | 32 s | 52baab8 |
| all pre-existing | `PY -m pytest apps/api/tests -q` | 568 | 0 | – | 76 s | 52baab8 |
| **integration (new, QA)** | `PY -m pytest apps/api/tests/integration -q` | 43 | 0 | 1 xfail (strict, Q-001) | 122 s | 52baab8 + QA suite |
| all incl. integration | `PY -m pytest apps/api/tests -q` | 611 | 0 | 1 xfail (Q-001) | 187 s | 52baab8 + QA suite |
| ruff | `.venv/bin/ruff check apps/api packages` | all checks passed | 0 | – | <1 s | both |
| web install | `cd apps/web && npm ci` | ok, 0 vulnerabilities reported | – | – | 5 s | 52baab8 |
| web lint | `npm run lint` | 0 problems | 0 | – | 3 s | 52baab8 |
| web types | `npx tsc --noEmit` | ok | 0 | – | 2 s | 52baab8 |
| web unit | `npm test` (vitest) | 50 (3 files) | 0 | – | 1 s | 52baab8 |
| web build | `npm run build` | ok (5 routes) | – | – | 4 s | 52baab8 |
| **browser (new, QA)** | `node apps/web/e2e/qa/qa-browser-check.mjs` (see below) | 27 checks | 0 | – | 35 s | 52baab8 |

Integration suite (`apps/api/tests/integration/`, real music/creative/video/evaluation engines, demo mode,
isolated temp DB + storage per session, outbound network blocked by the shared conftest):
- `test_acceptance_media.py` — create → upload `assets/demo/soundseed-demo-track.wav` → run (FINAL) → 3 READY →
  download each; ffprobe (hardened flags): h264 + aac, 1080x1920, 30 fps, duration within 0.25 s of the
  storyboard; audio excerpt cross-correlation vs the canonical track at `segment.start_s` (observed NCC
  0.961 / 0.961 / 0.971, offset 0.000 s; negative control 2.3 s later: −0.08…−0.10); 3 frames per video not
  black/flat and different; JPEG thumbnails; distinct formats/titles; non-empty caption/hook/justification/hashtags;
  analysis matches the demo track's known structure (76 s, ~120 BPM); report + evaluations.
- `test_api_contract.py` — every route in `docs/API_CONTRACT.md` with its documented status, body validated
  with the `soundseed_contracts.api` model, security headers on every response, `ErrorResponse` envelope (no
  paths/tracebacks) on 403/404/409/415/422, Range → 206 on audio/asset/video media, 409 delete while RUNNING.
- `test_regression.py` — edit → `stale_video` → campaign render picks only that concept → PREVIEW 540x960 h264;
  regenerate one concept (others byte-identical); segment adjust (dependents stale) / add / delete / past-end 422;
  replace track (analysis, segments, concepts, videos rows and files removed); delete campaign (all 11 tables
  0 rows, storage dir gone); duplicate analyze/run and `Idempotency-Key` return the same job; forced render
  failure → campaign FAILED with message → retry → COMPLETED; restart with a forged RUNNING job row →
  FAILED/`interrupted`/retryable → retry succeeds.
- `test_provider_failures.py` — Anthropic selected + consent + paid caps with a mocked transport returning
  HTTP 500 / timeout / malformed JSON / schema-invalid output: pipeline COMPLETED, every concept
  `DEMO_TEMPLATE`, 1–3 attempts only to `api.anthropic.com`, exactly one settled paid usage row per attempt
  (0 cost for failed attempts, token-based estimate when usage was reported), report lists them; Pexels
  selected + consent with 500 / malformed / timeout → all visuals `LOCAL_PROCEDURAL`, one settled free usage
  row per attempt; paid caps 0 → zero HTTP requests; no consent → zero; demo mode with everything configured → zero.
- `test_honesty_and_formats.py` — `/capabilities` notices (demo, DEMO_TEMPLATE, paid disabled, heuristic
  scores), no live/paid provider available in demo mode, `generation_summary` "no generative AI", evaluation
  disclaimer; scan of every JSON body seen in the session (>20) finds no "viral"/"guarantee" (outside the two
  disclaimers that deny virality) and no fabricated metrics; MP3 and M4A uploads (encoded in the test) → 44.1 kHz
  stereo canonical WAV → analysis SUCCEEDED.

Browser check (`apps/web/e2e/qa/qa-browser-check.mjs`, Chrome headless over CDP, no new dependencies):
API on 127.0.0.1:8013 via `scripts/dev-api.sh` with `DATABASE_URL`/`STORAGE_PATH` under `data/qa/`,
`ALLOWED_ORIGINS=http://127.0.0.1:3013,http://localhost:3013`; web built with
`NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8013 npm run build` and served with `next start -H 127.0.0.1 -p 3013`.
Run: `WEB=http://127.0.0.1:3013 API=http://127.0.0.1:8013 TRACK=$PWD/assets/demo/soundseed-demo-track.wav OUT=<dir> node apps/web/e2e/qa/qa-browser-check.mjs`.
Observed 27/27 checks pass (run twice): form create+upload+run, backend COMPLETED with 3 videos in ~30 s, 3
`<video>` elements reach `readyState` 4 at 1080x1920 from the API stream URL, 3 download links return
`video/mp4` attachments starting with `ftyp`, XSS fixtures in title/artist/lyrics shown literally on the
workspace, strategy, music and campaign-list views, nothing injected, `window.__qa_xss` never set, 0 dialogs.
Console errors seen: 404 `/favicon.ico` (Q-003) and 404 `/analysis` while the pipeline was still running
(documented behaviour). Servers were stopped and `data/qa/` removed afterwards. (After the runs, one line of the
script was rewritten from a ternary to `if/else` to satisfy eslint; behaviour unchanged, not re-run.)

Test-environment deviations (stated so results are not over-read): the integration settings raise the rate
limiter burst (the limiter is covered by the backend/security suites); restart recovery forges the RUNNING row a
killed process would leave (no real process kill); provider failures are simulated through the egress
module's transport/resolver hooks with a synthetic non-secret key; no live provider was ever contacted.

#### Spec §30 functional acceptance criteria
| # | Criterion | Verdict | Evidence |
|---|---|---|---|
| 1 | Start the application using documented instructions | UNVERIFIED | Both servers started from component docs (`scripts/dev-api.sh` per ARCHITECTURE.md, `apps/web/README.md`) with port/data overrides, and worked. There is no consolidated user start guide yet (`docs/DEMO.md` is a Phase 7 placeholder, no root README) → Q-002. |
| 2 | Create a campaign | PASS | `test_every_route_documented_status_and_schema` (201 `CampaignOut`); browser form submit. |
| 3 | Upload an authorized audio track | PASS | WAV via API + browser; MP3/M4A `test_mp3_and_m4a_uploads_work_through_analysis`; non-audio rejected 422. |
| 4 | View actual audio analysis results | PASS (API) | `test_analysis_and_excerpt_previews`: 76 s, ~120 BPM, beats/sections/waveform match the synthesized track. Browser opened the Music tab (XSS check only; panel contents not asserted). |
| 5 | Preview selected promotional excerpts | PASS (API) | Segments best-first with `preview_url` = track audio + `#t=` fragment; audio Range → 206 `audio/wav`. In-browser excerpt playback not exercised. |
| 6 | Generate multiple distinct creative concepts | PASS | `test_concepts_are_distinct_and_have_copy`: 3 concepts, 3 distinct formats and titles. |
| 7 | Generate ≥ 3 playable vertical videos | PASS | ffprobe h264/aac 1080x1920 30 fps; browser `readyState` 4, 1080x1920 for all 3. |
| 8 | Hear the correct song excerpts | PASS | `test_audio_is_the_selected_excerpt`: NCC ≥ 0.96 at 0.000 s offset vs canonical track; negative control ≈ −0.1. |
| 9 | View captions, hooks and creative explanations | PASS | API fields non-empty for every concept; browser studio screenshot shows caption, hook, hashtags, evaluation explanations. |
| 10 | Download the generated MP4 files | PASS | API download (attachment, safe filename, `ftyp`) + browser download links (3/3). |
| 11 | Edit or regenerate an individual concept | PASS (API) | `test_edit_concept_marks_stale_and_rerender_clears_it`, `test_regenerate_one_concept_leaves_others_untouched`. UI edit dialog / regenerate button not exercised. |
| 12 | Recover from a failed processing job | PASS (API) | `test_job_retry_after_forced_failure`, `test_restart_recovers_running_job`, cancel → retry in the contract test. UI retry button not exercised. |
| 13 | Understand which provider capabilities are active | PASS | `test_capabilities_are_honest_in_demo_mode`; live-mode capabilities checked in provider tests; UI header badge "Demo mode — local templates & visuals" seen in the screenshot. |
| 14 | Clearly labeled local demo mode without paid keys | PASS | No keys configured; DEMO_TEMPLATE concepts/audiences, LOCAL_PROCEDURAL visuals, "no generative AI" summaries, disclaimers, paid generation disabled, zero HTTP requests in demo mode. |

Release-readiness items of §30 (secret/dependency scanning, security review, limitations docs) were not in the
QA brief and are **not assessed** here; `npm ci` reported 0 vulnerabilities only as a side effect.

#### Defects
| ID | Severity | Steps | Observed | Expected | Suspected owner |
|---|---|---|---|---|---|
| Q-001 | Low | PATCH `/concepts/{id}` with any change (e.g. `{"caption": "x"}`) | Response is correct, but Pydantic emits `PydanticSerializationUnexpectedValue (Expected enum … generation_mode='USER_EDITED')`: `update_concept` sets `generation_mode` as a plain `str` via `model_copy` (`apps/api/app/services/campaigns/operations.py:327`). Strict-xfail test `test_concept_patch_serializes_without_warnings`. | Enum value (`GenerationMode.USER_EDITED`) so serialization is warning-free. | backend / backend-2 |
| Q-002 | Medium (docs) | Look for user-facing start instructions | No root README; `docs/DEMO.md` says "_Written in Phase 7._" Start steps exist only per component (ARCHITECTURE.md line on `scripts/dev-api.sh`, `apps/web/README.md`); none explains running API + web together or `ALLOWED_ORIGINS`/`NEXT_PUBLIC_API_BASE_URL` pairing. Blocks §30 #1. | One documented start procedure for the whole app. | manager (Phase 7 docs) |
| Q-003 | Low (cosmetic) | Load any web page | Browser console: `404 /favicon.ico`. | No console error (ship an icon or `icon` metadata). | frontend-2 |

No functional defect was found in the acceptance flow, media output, contract, regression, provider-failure or
honesty scenarios listed above.


### Manager verification — release candidate (2026-12-12, commit `b5331d9` + docs)
Run by the manager on `main` after all merges (not by an implementation agent).

| Check | Command / method | Result |
|---|---|---|
| Full Python suite | `PYTHONPATH=apps/api:packages/contracts .venv/bin/python -m pytest apps/api/tests -q` | 661 passed, 0 failed (258 s) |
| Lint | `.venv/bin/ruff check apps/api packages` | clean |
| Web | `npx tsc --noEmit`, `npm run lint`, `npm test`, `npm run build`, `npm audit` | no errors; 56 unit tests passed; build ok; 0 vulnerabilities |
| Browser acceptance | `node apps/web/e2e/qa/qa-browser-check.mjs` against the manager's instance (API :8000, web :3000) | all checks passed; 0 dialogs; only console message: documented 404 on `/analysis` while the pipeline runs |
| Live pipeline | create → upload demo track → `POST /run` (4 videos, FINAL) | COMPLETED in ~27 s; 4 READY 1080x1920 h264/aac videos, each with a heuristic evaluation; report with testing order |
| Edit / regenerate / segment adjust | API calls on the live instance | edit → `USER_EDITED`, version+1, stale; regenerate → different format; adjusted excerpt re-scored as CUSTOM |
| Duplicate request | two `POST /concepts/{id}/render` | second returns the same job (200) |
| Cancel + recovery | cancel a running re-render, then `POST /jobs/{id}/retry` | job CANCELED; previous READY video kept; campaign stays COMPLETED; retry SUCCEEDED |
| Guards | no client header / foreign Origin / foreign Host | 403 / 403 / 400 |
| Visual check | headless-Chrome screenshots of landing and studio | studio shows 3-up 9:16 players, labels, evaluation panels |

QA defects: Q-001 fixed by `backend-2` (strict-xfail removed, test passes) · Q-002 fixed (root `README.md`,
`docs/DEMO.md`) → criterion 1 now PASS (manager started both servers using the README commands) · Q-003 fixed
by `frontend-2` (icon route).
Two QA provider-failure assertions were updated by the manager after `backend-2` changed settlement of
timed-out / unusable paid responses from cost 0 to the reserved estimate (intended, more conservative).

**UNVERIFIED:** live Anthropic and Pexels calls (no credentials on this machine; mocked transports only);
Firefox/Safari; assistive-technology audit; in-browser exercise of the edit dialog, regenerate and retry
buttons by an automated test (`frontend-2` exercised them by hand in headless Chrome; APIs behind them are
tested); behaviour on Linux/Windows; real process-kill recovery (simulated with a forged RUNNING row).

### Round 3 — excerpt playback + diversity-aware selection (qa-3, 2026-12-12)
Independent verification on `test/round-3` with `main` merged (playback `1c3722f`, diversity `bb44b11`).

| Check | Command / method | Result |
|---|---|---|
| Full Python suite | `PYTHONPATH=apps/api:packages/contracts .venv/bin/python -m pytest apps/api/tests -q` | 949 passed, 7 xfailed (6 pre-existing + Q-101), 0 failed, 251 s |
| Diversity (QA-owned) | `pytest apps/api/tests/integration/test_segment_diversity.py -q`. Uses its own synthesized tracks, its own MFCC/chroma similarity, and ground-truth sections. | 44 passed, 1 strict xfail (Q-101) |
| Before/after table | `python apps/api/tests/integration/test_segment_diversity.py` | mean pairwise similarity: demo 0.899 → 0.631, vcb 0.993 → 0.679, through 0.776 → 0.739; distinct sections: demo 2 → 3, vcb 1 → 3 |
| Lint | `.venv/bin/ruff check apps/api scripts packages` | clean |
| Web | `npm run lint`, `npx tsc --noEmit`, `npm test`, `npm run build` | 0 problems; tsc clean; 79 tests passed; build ok |
| Browser playback | `node apps/web/e2e/qa/qa-segment-playback.mjs` (API :8017 DEMO, data under `data/qa3/`; web :3017; headless Chrome over CDP) | 61/61 checks. On 3 excerpts: start Δ 0.000 s, stop Δ 0.000 s, max overshoot 7 ms. Pause/resume, restart, exclusivity (1 `<audio>`), progress, highlight, boundary edit and keyboard all pass. 0 CSP violations, 0 console errors. |

Defects: Q-101 (Low, music-engine-2: demo similarity rises from w = 0 to w = 0.2) · Q-102 (Low, frontend-3:
"Distinctiveness" shown in the score-component bars).

**UNVERIFIED:** hidden-tab playback, `prefers-reduced-motion`, waveform-click playback, the blocked-autoplay toast,
Firefox/Safari, and real (non-synthesized) recordings.

### Manager verification — round 3 (2026-12-12)
- Full Python suite on `main` with both features merged: 905 passed, 6 expected-fail (run before the QA
  branch was merged); after merging QA: `apps/api/tests/integration/test_segment_diversity.py` +
  `apps/api/tests/music` → 131 passed, 1 expected-fail (Q-101). Web gates run by the manager on the
  playback branch before merge: typecheck, lint, build clean, 79 unit tests.
- `scripts/compare_segment_selection.py` run by the manager: demo track legacy = chorus, chorus, verse;
  new = chorus, verse, outro-type section; engine acoustic similarity 0.30 → 0.11; mean score 78.1 → 69.8.
- Live app (API :8000, web :3000): new campaign from the demo track returns excerpts 22–38 s (84.2),
  38–58 s (72.3), 64–76 s (52.8) with `distinctiveness` and a contrast sentence in each explanation.
  Headless Chrome on the Music tab: "Play excerpt 1" put the single `<audio>` at 24.38 s after 2.5 s
  (start 22.04 s); "Play excerpt 2" moved it to 39.48 s after 1.5 s (start 38.03 s), still one element;
  screenshot shows the highlighted region, playhead, pause state and progress `0:02 / 0:16`.
  The automatic stop at the excerpt end was measured by `frontend-3` and `qa-3` (overshoot ≤ 12 ms), not
  re-measured by the manager.
- Open defects: Q-101 (Low) raising the diversity weight from 0 to 0.2 on the demo track still selects
  two chorus-overlapping excerpts and slightly raises measured similarity; Q-102 (Low, presentation)
  "Distinctiveness" is drawn inside the score-components bar grid.
