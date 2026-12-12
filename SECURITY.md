# Security

Soundseed is a **local, single-user hackathon MVP**. It is not hardened for public deployment and makes no
claim of compliance with any standard. Architecture details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Deployment restriction
There is no authentication. The API binds to loopback, rejects non-loopback clients, and refuses to start
with a non-loopback host, `APP_ENV=production`, or a wildcard/non-loopback CORS origin. **Do not put it
behind a tunnel, reverse proxy or shared network.** Any process running as your OS user can reach the API.

## Controls in the MVP
- Browser-origin defenses for a localhost API: strict CORS allowlist, Host allowlist (DNS rebinding),
  mandatory `X-Soundseed-Client` header + Origin check on mutations, security headers, nonce-based CSP.
- Uploads treated as hostile: size and duration limits, content-based validation, FFmpeg protocol and
  format whitelists, re-encoding, random storage names outside served directories, temp cleanup.
- Subprocesses via argument arrays with timeouts and process-group kill; on-screen text is rasterized
  with Pillow and never reaches an FFmpeg filter string.
- AI safety: lyrics/metadata/provider output are data, never instructions; structured output validated
  against strict schemas; the model has no tools; AI output cannot choose files, URLs or commands.
- Outbound HTTP only through one module with a fixed host allowlist, HTTPS, redirect re-validation,
  private-address blocking and size caps. No arbitrary URL fetching exists.
- Spending: paid generation is off by default; per-campaign and global caps; per-campaign consent before
  any campaign content leaves the machine. No publishing capability exists.
- Secrets: server-side environment only; `.env` is git-ignored; placeholders are never sent to providers;
  nothing secret is returned by any endpoint or exposed to the browser bundle.

## Data handling
Stored locally under `data/` (SQLite DB + `data/storage/<campaign>/`): campaign brief text and lyrics you
enter, the normalized audio, uploaded visuals (re-encoded), analysis results, concepts, rendered videos,
job history and provider-usage records. Deleting a campaign removes its rows and files. Nothing is sent
to external providers unless you configure one and enable consent on the campaign; then the LLM provider
(Google Gemini or Anthropic) receives the brief, lyrics and analysis summary, the image provider (Gemini)
receives scene descriptions, and the stock provider receives search keywords only. The audio file never
leaves the machine.

## Before any public deployment (not done)
Authentication and per-user authorization, HTTPS, CSRF/session design, PostgreSQL, object storage with
signed URLs, sandboxed media workers with resource limits, distributed rate limiting and spend ledger,
hashed dependency locks, monitoring, and a fresh security assessment.

## Reporting
This is a competition prototype; report issues to the repository owner.
