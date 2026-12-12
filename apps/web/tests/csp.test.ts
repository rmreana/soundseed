import { describe, expect, it } from "vitest";
import { buildCsp, newNonce } from "@/lib/csp";

const api = "http://127.0.0.1:8000";
const directive = (csp: string, name: string) => csp.split("; ").find((d) => d.startsWith(`${name} `)) ?? "";

describe("CSP (F-025)", () => {
  it("production: script-src is nonce + strict-dynamic, never unsafe-inline/unsafe-eval", () => {
    const nonce = newNonce();
    const csp = buildCsp({ nonce, isDev: false, apiOrigin: api });
    const script = directive(csp, "script-src");
    expect(script).toBe(`script-src 'self' 'nonce-${nonce}' 'strict-dynamic'`);
    expect(script).not.toContain("unsafe-inline");
    expect(script).not.toContain("unsafe-eval");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("base-uri 'none'");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(directive(csp, "connect-src")).toBe(`connect-src 'self' ${api}`);
    expect(csp).not.toContain("ws://");
  });

  it("production requires a well-formed nonce", () => {
    expect(() => buildCsp({ isDev: false, apiOrigin: api })).toThrow();
    expect(() => buildCsp({ nonce: "abc' 'unsafe-inline", isDev: false, apiOrigin: api })).toThrow();
  });

  it("nonces are random 128-bit base64 values", () => {
    const a = newNonce();
    const b = newNonce();
    expect(a).not.toBe(b);
    expect(a).toMatch(/^[A-Za-z0-9+/]{22}==$/);
  });

  it("development keeps eval/inline for next dev and allows the HMR socket on the UI port", () => {
    const csp = buildCsp({ isDev: true, apiOrigin: api, port: "3012" });
    expect(directive(csp, "script-src")).toContain("'unsafe-eval'");
    expect(directive(csp, "connect-src")).toContain("ws://127.0.0.1:3012");
    expect(buildCsp({ isDev: true, apiOrigin: api, port: "30;12" })).toContain("ws://127.0.0.1:3000");
  });
});
