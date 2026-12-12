/**
 * Content-Security-Policy for the UI (Gate B F-025).
 *
 * Production: scripts are allowed only with the per-request nonce that `proxy.ts` generates
 * (`'nonce-…' 'strict-dynamic'`); there is no `'unsafe-inline'` or `'unsafe-eval'` for scripts. Next.js reads
 * the nonce from the request's CSP header and puts it on its own framework/inline scripts, which is why every
 * page is rendered dynamically (see `app/layout.tsx`).
 *
 * Development: `next dev` needs eval (React debug stacks) and its HMR websocket, so the dev policy keeps
 * `'unsafe-inline' 'unsafe-eval'` for scripts and no nonce (a nonce would make browsers ignore 'unsafe-inline').
 *
 * Styles keep `'unsafe-inline'`: React `style={…}` attributes (progress bars, palette swatches) cannot carry a
 * nonce. Style injection cannot execute script.
 */
export interface CspOptions {
  /** Per-request nonce (base64). Required in production. */
  nonce?: string;
  isDev: boolean;
  /** Origin of NEXT_PUBLIC_API_BASE_URL, e.g. http://127.0.0.1:8000. */
  apiOrigin: string;
  /** UI port, for the dev HMR websocket. */
  port?: string;
}

const NONCE_RE = /^[A-Za-z0-9+/]{16,}={0,2}$/;

export function buildCsp({ nonce, isDev, apiOrigin, port = "3000" }: CspOptions): string {
  if (!isDev && (!nonce || !NONCE_RE.test(nonce))) throw new Error("A valid nonce is required in production.");
  const scriptSrc = isDev ? "script-src 'self' 'unsafe-inline' 'unsafe-eval'" : `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'`;
  const safePort = /^\d{1,5}$/.test(port) ? port : "3000";
  return [
    "default-src 'self'",
    scriptSrc,
    "style-src 'self' 'unsafe-inline'",
    `img-src 'self' blob: data: ${apiOrigin}`,
    `media-src 'self' blob: ${apiOrigin}`,
    `connect-src 'self' ${apiOrigin}${isDev ? ` ws://127.0.0.1:${safePort} ws://localhost:${safePort}` : ""}`,
    "font-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "frame-src 'none'",
    "worker-src 'self' blob:",
  ].join("; ");
}

/** 128-bit random nonce, base64. Uses Web Crypto (available in the Node and edge runtimes). */
export function newNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin);
}
