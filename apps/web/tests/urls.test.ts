import { describe, expect, it } from "vitest";
import { apiUrl, isEntityId, resolveMediaUrl, safeExternalUrl } from "@/lib/urls";

const BASE = "http://127.0.0.1:8000";

describe("resolveMediaUrl", () => {
  it("resolves contract *_url paths against the API base", () => {
    expect(resolveMediaUrl("/api/v1/videos/abc/stream", BASE)).toBe("http://127.0.0.1:8000/api/v1/videos/abc/stream");
    expect(resolveMediaUrl("/api/v1/campaigns/x/track/audio#t=1,2", BASE)).toBe(
      "http://127.0.0.1:8000/api/v1/campaigns/x/track/audio#t=1,2",
    );
  });
  it.each([
    "javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "//evil.example/api/v1/x",
    "https://evil.example/api/v1/x",
    "/api/v2/x",
    "/api/v1/../../etc/passwd",
    "/api/v1/%2e%2e/x",
    "/api/v1/a%2fb",
    "/api/v1/x\\y",
    "/api/v1/ x",
    "/api/v1/x\n",
    "api/v1/x",
    "",
    null,
    undefined,
    42,
  ])("rejects %s", (bad) => {
    expect(resolveMediaUrl(bad, BASE)).toBeNull();
  });
});

describe("safeExternalUrl", () => {
  it("accepts https URLs", () => {
    expect(safeExternalUrl("https://www.pexels.com/photo/123")).toBe("https://www.pexels.com/photo/123");
  });
  it.each([
    "javascript:alert(1)",
    "JAVASCRIPT:alert(1)",
    " https://x.example",
    "http://x.example",
    "data:image/png;base64,AAAA",
    "https://user:pw@x.example/",
    'https://x.example/"onmouseover=alert(1)',
    "https://x.example/<script>",
    "//x.example",
    "x".repeat(501),
    null,
  ])("rejects %s", (bad) => {
    expect(safeExternalUrl(bad)).toBeNull();
  });
});

describe("apiUrl / isEntityId", () => {
  it("builds endpoint URLs under /api/v1", () => {
    expect(apiUrl("/campaigns", BASE)).toBe("http://127.0.0.1:8000/api/v1/campaigns");
    expect(() => apiUrl("campaigns", BASE)).toThrow();
  });
  it("validates 32-hex ids", () => {
    expect(isEntityId("0123456789abcdef0123456789abcdef")).toBe(true);
    expect(isEntityId("0123456789ABCDEF0123456789abcdef")).toBe(false);
    expect(isEntityId("../campaigns")).toBe(false);
    expect(isEntityId("0123456789abcdef0123456789abcde")).toBe(false);
  });
});
