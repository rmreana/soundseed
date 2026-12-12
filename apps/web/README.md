# Soundseed web (`apps/web`)

Next.js 16 (App Router) · React 19 · TypeScript (strict) · Tailwind CSS 4 · lucide-react.
UI only: no secrets, no server-side API proxy. The browser talks directly to the local Soundseed API.

## Run

```bash
cd apps/web
npm ci                 # uses the committed package-lock.json
npm run dev            # http://127.0.0.1:3000 (bound to loopback only)
```

Start the backend from the repository root (see `docs/ARCHITECTURE.md`). For UI work without the
backend, use the dev-only mock instead:

```bash
npm run mock-api       # DEV-ONLY in-memory mock on http://127.0.0.1:8000/api/v1
MOCK_VIDEO_FILE=/path/to/any.mp4 npm run mock-api   # optional: serve a real MP4 for video players
MOCK_PORT=8016 MOCK_WEB_ORIGIN=http://127.0.0.1:3016 npm run mock-api   # optional: spare ports (loopback origin only)
```

The mock (`dev/mock-api.mjs`) is plain Node with no dependencies. It is never imported by the app or
bundled, and it seeds one campaign whose texts are XSS strings, so you can check that rendering stays inert.

Open the UI as **http://127.0.0.1:3000**. `localhost:3000` is redirected there (one canonical
host; see Gate A F-012).

## Environment

| Variable | Default | Notes |
|---|---|---|
| `NEXT_PUBLIC_API_BASE_URL` | `http://127.0.0.1:8000` | Only public value the browser sees. Its origin is added to the CSP (`connect-src`, `img-src`, `media-src`). Never put secrets in `NEXT_PUBLIC_*`. |
| `WEB_PORT` | `3000` | Build/config time only. Port used by the `localhost` → `127.0.0.1` redirect and the dev HMR socket in the CSP. Set it (and pass `-p`) when running the UI on another port, e.g. `WEB_PORT=3012 npx next start -H 127.0.0.1 -p 3012`. |

Next.js telemetry is disabled in the npm scripts (`NEXT_TELEMETRY_DISABLED=1`).

## Scripts

| Script | What it does |
|---|---|
| `npm run dev` | dev server on 127.0.0.1:3000 |
| `npm run build` / `npm start` | production build / server on 127.0.0.1:3000 (no browser source maps) |
| `npm run lint` | ESLint (next core-web-vitals + TypeScript; `react/no-danger`, `no-eval` are errors) |
| `npm run typecheck` | `tsc --noEmit` |
| `npm test` | vitest unit tests (`tests/`): API client, URL guards, validation, formatting, labels, excerpt playback controller |
| `npm run mock-api` | dev-only mock API |

## Layout

```
app/                     routes: / · /campaigns · /campaigns/new · /campaigns/[id] · 404
components/ui/           local accessible primitives (Button, Dialog on <dialog>, Tabs, Popover, Toast, …)
components/workspace/    campaign workspace tabs (Processing, Music, Strategy, Studio, Report)
hooks/                   useCampaignWorkspace (1 s polling of real job state), useJobPolling, usePageVisible,
                         useSegmentPlayback (binds the excerpt playback controller to the Music tab's single <audio>)
lib/segmentPlayback.ts   pure per-excerpt playback state machine (start at start_s, stop at end_s, one at a time)
e2e/qa/                  headless-Chrome CDP checks against real servers (qa-browser-check, segment-playback-check)
lib/api.ts               typed fetch client + XHR uploads with progress, ApiError from the error envelope
lib/urls.ts              resolveMediaUrl (only /api/v1/… on the API origin), safeExternalUrl (https only)
types/api.ts             hand-written mirror of packages/contracts (v1.1.0)
dev/mock-api.mjs         dev-only mock server
```

## Security notes

- All API, user and AI text is rendered as React text nodes. There is no `dangerouslySetInnerHTML`, no `eval`, and no HTML string building.
- `href`/`src` only ever come from `resolveMediaUrl` (contract `*_url` fields under `/api/v1/`) or
  `safeExternalUrl` (https only, `rel="noopener noreferrer"`).
- Media elements use `crossOrigin="anonymous"`. The API sends `Cross-Origin-Resource-Policy: same-site`,
  but Chrome treats `127.0.0.1:3000` and `127.0.0.1:8000` as different sites for CORP. That check does not apply to
  CORS-mode loads, so the API's CORS allowlist governs media instead.
- Security headers and CSP are set in `next.config.ts`. Nothing is stored in localStorage.
