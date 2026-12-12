/**
 * Next.js Proxy (formerly middleware): sets the per-request nonce-based Content-Security-Policy (F-025).
 *
 * It does NOT proxy or rewrite anything (Gate A F-002): it only passes the request through with the CSP header
 * added. The browser still calls the API directly.
 */
import { NextResponse, type NextRequest } from "next/server";
import { API_BASE_URL } from "@/lib/config";
import { buildCsp, newNonce } from "@/lib/csp";

export function proxy(request: NextRequest) {
  const isDev = process.env.NODE_ENV === "development";
  const nonce = isDev ? undefined : newNonce();
  const csp = buildCsp({ nonce, isDev, apiOrigin: API_BASE_URL, port: process.env.WEB_PORT || process.env.PORT });

  // Next.js reads the nonce from the request's CSP header and applies it to its own scripts.
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("Content-Security-Policy", csp);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

export const config = {
  matcher: [
    // Every page and route; static build assets do not need a CSP header.
    { source: "/((?!_next/static|_next/image).*)" },
  ],
};
