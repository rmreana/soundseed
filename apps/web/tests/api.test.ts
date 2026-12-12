import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, CLIENT_HEADER, parseErrorBody, request } from "@/lib/api";

const ID = "0123456789abcdef0123456789abcdef";

function mockFetch(status: number, body: unknown, contentType = "application/json") {
  const fn = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async () =>
    new Response(body === undefined ? null : JSON.stringify(body), {
      status,
      headers: { "content-type": contentType },
    }),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

afterEach(() => vi.unstubAllGlobals());

const fail = (p: Promise<unknown>): Promise<ApiError> =>
  p.then(
    () => {
      throw new Error("expected the request to fail");
    },
    (e: ApiError) => e,
  );

describe("request", () => {
  it("sends X-Soundseed-Client on mutations only", async () => {
    const f = mockFetch(200, { ok: true });
    await request("/campaigns", { method: "POST", body: { a: 1 } });
    const postHeaders = f.mock.calls[0]![1]!.headers as Record<string, string>;
    expect(postHeaders[CLIENT_HEADER]).toBe("web");
    expect(postHeaders["Content-Type"]).toBe("application/json");
    await request("/campaigns");
    const getHeaders = f.mock.calls[1]![1]!.headers as Record<string, string>;
    expect(getHeaders[CLIENT_HEADER]).toBeUndefined();
    for (const m of ["PATCH", "DELETE", "PUT"] as const) {
      await request("/x", { method: m });
      expect((f.mock.calls.at(-1)![1]!.headers as Record<string, string>)[CLIENT_HEADER]).toBe("web");
    }
  });

  it("omits credentials and refuses redirects", async () => {
    const f = mockFetch(200, {});
    await request("/health");
    expect(f.mock.calls[0]![1]!.credentials).toBe("omit");
    expect(f.mock.calls[0]![1]!.redirect).toBe("error");
  });

  it("parses the error envelope into ApiError", async () => {
    mockFetch(409, { error: { code: "conflict", message: "Upload a track first.", request_id: "req-1" } });
    const err = await fail(request("/x", { method: "POST" }));
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(409);
    expect(err.code).toBe("conflict");
    expect(err.message).toBe("Upload a track first.");
    expect(err.requestId).toBe("req-1");
  });

  it("uses a generic message for non-envelope errors (never raw bodies)", async () => {
    mockFetch(500, "<html>Traceback /secret/path</html>", "text/html");
    const err = await fail(request("/x"));
    expect(err.message).toBe("The server hit an unexpected error.");
    expect(err.message).not.toContain("secret");
  });

  it("maps network failures to network_error", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    const err = await fail(request("/x"));
    expect(err.code).toBe("network_error");
    expect(err.isNetwork).toBe(true);
  });

  it("returns undefined for 204", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 204 })));
    await expect(request("/x", { method: "DELETE" })).resolves.toBeUndefined();
  });
});

describe("endpoint id guard", () => {
  it("never puts a malformed id into a path", async () => {
    const f = mockFetch(200, {});
    expect(() => api.getCampaign("../../health")).toThrow(ApiError);
    expect(() => api.deleteCampaign("x/y")).toThrow(ApiError);
    expect(f).not.toHaveBeenCalled();
    await api.getCampaign(ID);
    expect(f.mock.calls[0]![0]).toBe(`http://127.0.0.1:8000/api/v1/campaigns/${ID}`);
  });
});

describe("parseErrorBody", () => {
  it("truncates oversized messages and ignores unknown shapes", () => {
    const e = parseErrorBody(422, { error: { code: "validation_error", message: "m".repeat(5000), request_id: "r" } });
    expect(e.message.length).toBe(2000);
    expect(parseErrorBody(404, { detail: "x" }).message).toBe("Not found.");
    expect(parseErrorBody(418, null).message).toBe("Request failed (418).");
  });
});
