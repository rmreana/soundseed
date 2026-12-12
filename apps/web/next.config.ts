import type { NextConfig } from "next";

/**
 * Static security headers. The only client-visible configuration is NEXT_PUBLIC_API_BASE_URL.
 * CSP is per-request (nonce) and lives in proxy.ts + lib/csp.ts.
 */

function apiOrigin(): string {
  const raw = process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000";
  try {
    const u = new URL(raw);
    if (u.protocol !== "http:" && u.protocol !== "https:") throw new Error("bad protocol");
    return u.origin;
  } catch {
    throw new Error("NEXT_PUBLIC_API_BASE_URL must be an absolute http(s) URL");
  }
}

// Fail the build early on a malformed NEXT_PUBLIC_API_BASE_URL.
apiOrigin();

/** Port the UI is served on (for the canonical-host redirect and the dev HMR socket). Defaults to 3000. */
function webPort(): string {
  const raw = process.env.WEB_PORT || process.env.PORT || "3000";
  return /^\d{1,5}$/.test(raw) ? raw : "3000";
}
const port = webPort();

// The Content-Security-Policy is NOT set here: `proxy.ts` sets it per request with a fresh script nonce
// (F-025; the policy is built in lib/csp.ts).

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "no-referrer" },
  {
    key: "Permissions-Policy",
    value: "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()",
  },
  { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
];

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  productionBrowserSourceMaps: false,
  images: { unoptimized: true },
  // Gate A F-012: one canonical UI host. The API's CORS/CORP rules treat localhost and 127.0.0.1 as
  // different sites, so `localhost` is redirected to 127.0.0.1. No rewrites: the browser calls the API
  // directly; this server never proxies /api (F-002).
  async redirects() {
    return [
      {
        source: "/:path*",
        has: [{ type: "host", value: "localhost" }],
        destination: `http://127.0.0.1:${port}/:path*`,
        permanent: false,
      },
    ];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
