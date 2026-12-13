/**
 * Typed client for the Soundseed API (/api/v1, see docs/API_CONTRACT.md).
 *
 * - Every mutating request carries `X-Soundseed-Client: web` (required by the API; forces a CORS preflight).
 * - Errors are parsed from the contract envelope into `ApiError` (message is safe to display;
 *   request_id is kept for support). Non-envelope failures become generic messages; raw bodies are
 *   never shown.
 * - IDs are validated before being placed into a path.
 * - No credentials/cookies are sent (`credentials: "omit"`): the local API has no auth.
 */
import { apiUrl, isEntityId } from "./urls";
import type {
  AnalysisOut,
  CampaignCreate,
  CampaignList,
  CampaignOut,
  CampaignUpdate,
  CapabilitiesOut,
  ConceptOut,
  ConceptsOut,
  ConceptUpdate,
  ContentFormat,
  GenerateConceptsIn,
  HealthOut,
  JobList,
  JobOut,
  MediaAssetList,
  MediaAssetOut,
  RenderIn,
  ReportOut,
  RunPipelineIn,
  SegmentList,
  SegmentOut,
  SegmentWrite,
  TrackOut,
  VideoList,
  VideoOut,
} from "@/types/api";

export const CLIENT_HEADER = "X-Soundseed-Client";
export const CLIENT_HEADER_VALUE = "web";
const MUTATING = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const DEFAULT_TIMEOUT_MS = 30_000;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: Record<string, unknown>[] | null;

  constructor(opts: {
    status: number;
    code: string;
    message: string;
    requestId?: string | null;
    details?: Record<string, unknown>[] | null;
  }) {
    super(opts.message);
    this.name = "ApiError";
    this.status = opts.status;
    this.code = opts.code;
    this.requestId = opts.requestId ?? null;
    this.details = opts.details ?? null;
  }

  get isNetwork(): boolean {
    return this.code === "network_error";
  }
  get isNotFound(): boolean {
    return this.status === 404;
  }
}

const GENERIC_MESSAGES: Record<number, string> = {
  400: "The request was not accepted.",
  403: "The API refused this request.",
  404: "Not found.",
  409: "That action is not possible in the current state.",
  413: "The file is too large.",
  415: "Unsupported file or content type.",
  422: "Some values are invalid.",
  429: "Too many requests. Please wait a moment and try again.",
  500: "The server hit an unexpected error.",
};

function str(v: unknown, max = 2000): string | null {
  return typeof v === "string" && v.length > 0 ? v.slice(0, max) : null;
}

/** Parse any response body into an ApiError. Only known envelope fields are used. */
export function parseErrorBody(status: number, body: unknown): ApiError {
  const err =
    body && typeof body === "object" && "error" in body ? (body as { error: unknown }).error : undefined;
  if (err && typeof err === "object") {
    const e = err as Record<string, unknown>;
    const details = Array.isArray(e.details)
      ? (e.details.filter((d) => d && typeof d === "object") as Record<string, unknown>[])
      : null;
    return new ApiError({
      status,
      code: str(e.code, 64) ?? "error",
      message: str(e.message) ?? GENERIC_MESSAGES[status] ?? `Request failed (${status}).`,
      requestId: str(e.request_id, 128),
      details,
    });
  }
  return new ApiError({
    status,
    code: status >= 500 ? "internal_error" : "error",
    message: GENERIC_MESSAGES[status] ?? `Request failed (${status}).`,
  });
}

export function networkError(): ApiError {
  return new ApiError({
    status: 0,
    code: "network_error",
    message: "Can't reach the Soundseed API. Is the backend running on the configured address?",
  });
}

function requirePathId(id: string): string {
  if (!isEntityId(id)) {
    throw new ApiError({ status: 404, code: "not_found", message: "Not found." });
  }
  return id;
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  timeoutMs?: number;
}

export async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const method = opts.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (MUTATING.has(method)) headers[CLIENT_HEADER] = CLIENT_HEADER_VALUE;
  let body: string | undefined;
  if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }

  const timeout = new AbortController();
  const timer = setTimeout(() => timeout.abort(), opts.timeoutMs ?? DEFAULT_TIMEOUT_MS);
  const onAbort = () => timeout.abort();
  opts.signal?.addEventListener("abort", onAbort);

  let res: Response;
  try {
    res = await fetch(apiUrl(path), {
      method,
      headers,
      body,
      signal: timeout.signal,
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      referrerPolicy: "no-referrer",
    });
  } catch (e) {
    if (opts.signal?.aborted) throw e;
    throw networkError();
  } finally {
    clearTimeout(timer);
    opts.signal?.removeEventListener("abort", onAbort);
  }

  if (res.status === 204) return undefined as T;
  let data: unknown = null;
  const ctype = res.headers.get("content-type") ?? "";
  if (ctype.includes("application/json")) {
    try {
      data = await res.json();
    } catch {
      data = null;
    }
  }
  if (!res.ok) throw parseErrorBody(res.status, data);
  return data as T;
}

// ---- multipart upload with progress (XHR) ------------------------------------
export interface UploadOptions {
  onProgress?: (fraction: number) => void;
  signal?: AbortSignal;
}

export function uploadFile<T>(path: string, file: File, opts: UploadOptions = {}): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", apiUrl(path));
    xhr.setRequestHeader(CLIENT_HEADER, CLIENT_HEADER_VALUE);
    xhr.setRequestHeader("Accept", "application/json");
    xhr.withCredentials = false;
    xhr.responseType = "text";
    xhr.timeout = 10 * 60_000;

    const onAbort = () => xhr.abort();
    opts.signal?.addEventListener("abort", onAbort);
    const done = () => opts.signal?.removeEventListener("abort", onAbort);

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && ev.total > 0) opts.onProgress?.(Math.min(1, ev.loaded / ev.total));
    };
    xhr.onload = () => {
      done();
      let data: unknown = null;
      try {
        data = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        data = null;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        opts.onProgress?.(1);
        resolve(data as T);
      } else {
        reject(parseErrorBody(xhr.status, data));
      }
    };
    xhr.onerror = () => {
      done();
      reject(networkError());
    };
    xhr.ontimeout = () => {
      done();
      reject(new ApiError({ status: 0, code: "timeout", message: "The upload timed out." }));
    };
    xhr.onabort = () => {
      done();
      reject(new ApiError({ status: 0, code: "aborted", message: "Upload canceled." }));
    };

    const form = new FormData();
    form.append("file", file, file.name.slice(0, 200) || "upload");
    xhr.send(form);
  });
}

// ---- endpoints ---------------------------------------------------------------
const p = requirePathId;

export const api = {
  health: (signal?: AbortSignal) => request<HealthOut>("/health", { signal, timeoutMs: 5000 }),
  capabilities: (signal?: AbortSignal) => request<CapabilitiesOut>("/capabilities", { signal, timeoutMs: 5000 }),
  formats: () => request<ContentFormat[]>("/formats"),

  listCampaigns: (signal?: AbortSignal) => request<CampaignList>("/campaigns", { signal }),
  getCampaign: (id: string, signal?: AbortSignal) => request<CampaignOut>(`/campaigns/${p(id)}`, { signal }),
  createCampaign: (body: CampaignCreate) => request<CampaignOut>("/campaigns", { method: "POST", body }),
  updateCampaign: (id: string, body: CampaignUpdate) =>
    request<CampaignOut>(`/campaigns/${p(id)}`, { method: "PATCH", body }),
  deleteCampaign: (id: string) => request<void>(`/campaigns/${p(id)}`, { method: "DELETE" }),

  uploadTrack: (id: string, file: File, opts?: UploadOptions) =>
    uploadFile<TrackOut>(`/campaigns/${p(id)}/track`, file, opts),
  getTrack: (id: string, signal?: AbortSignal) => request<TrackOut>(`/campaigns/${p(id)}/track`, { signal }),

  uploadAsset: (id: string, file: File, opts?: UploadOptions) =>
    uploadFile<MediaAssetOut>(`/campaigns/${p(id)}/assets`, file, opts),
  listAssets: (id: string, signal?: AbortSignal) =>
    request<MediaAssetList>(`/campaigns/${p(id)}/assets`, { signal }),
  deleteAsset: (assetId: string) => request<void>(`/assets/${p(assetId)}`, { method: "DELETE" }),

  analyze: (id: string) => request<JobOut>(`/campaigns/${p(id)}/analyze`, { method: "POST" }),
  getAnalysis: (id: string, signal?: AbortSignal) =>
    request<AnalysisOut>(`/campaigns/${p(id)}/analysis`, { signal }),
  listSegments: (id: string, signal?: AbortSignal) =>
    request<SegmentList>(`/campaigns/${p(id)}/segments`, { signal }),
  createSegment: (id: string, body: SegmentWrite) =>
    request<SegmentOut>(`/campaigns/${p(id)}/segments`, { method: "POST", body }),
  updateSegment: (segmentId: string, body: SegmentWrite) =>
    request<SegmentOut>(`/segments/${p(segmentId)}`, { method: "PATCH", body }),
  deleteSegment: (segmentId: string) => request<void>(`/segments/${p(segmentId)}`, { method: "DELETE" }),

  generateConcepts: (id: string, body: GenerateConceptsIn = {}) =>
    request<JobOut>(`/campaigns/${p(id)}/concepts`, { method: "POST", body }),
  listConcepts: (id: string, signal?: AbortSignal) =>
    request<ConceptsOut>(`/campaigns/${p(id)}/concepts`, { signal }),
  getConcept: (conceptId: string) => request<ConceptOut>(`/concepts/${p(conceptId)}`),
  updateConcept: (conceptId: string, body: ConceptUpdate) =>
    request<ConceptOut>(`/concepts/${p(conceptId)}`, { method: "PATCH", body }),
  regenerateConcept: (conceptId: string) =>
    request<JobOut>(`/concepts/${p(conceptId)}/regenerate`, { method: "POST" }),
  renderConcept: (conceptId: string, body: RenderIn = {}) =>
    request<JobOut>(`/concepts/${p(conceptId)}/render`, { method: "POST", body }),

  renderAll: (id: string, body: RenderIn = {}) =>
    request<JobList>(`/campaigns/${p(id)}/videos`, { method: "POST", body }),
  listVideos: (id: string, signal?: AbortSignal) => request<VideoList>(`/campaigns/${p(id)}/videos`, { signal }),
  getVideo: (videoId: string) => request<VideoOut>(`/videos/${p(videoId)}`),

  /** One suite action = one small Gemini text call on the server. */
  suiteRun: (body: { module: string; action: string; fields: Record<string, string> }) =>
    request<{ text: string; provider: string; model: string }>("/suite/run", {
      method: "POST",
      body,
      timeoutMs: 60_000,
    }),

  runPipeline: (id: string, body: RunPipelineIn = {}) =>
    request<JobOut>(`/campaigns/${p(id)}/run`, { method: "POST", body }),
  listJobs: (id: string, opts: { active?: boolean; signal?: AbortSignal } = {}) =>
    request<JobList>(`/campaigns/${p(id)}/jobs${opts.active === undefined ? "" : `?active=${opts.active}`}`, {
      signal: opts.signal,
    }),
  getJob: (jobId: string, signal?: AbortSignal) => request<JobOut>(`/jobs/${p(jobId)}`, { signal }),
  retryJob: (jobId: string) => request<JobOut>(`/jobs/${p(jobId)}/retry`, { method: "POST" }),
  cancelJob: (jobId: string) => request<JobOut>(`/jobs/${p(jobId)}/cancel`, { method: "POST" }),

  getReport: (id: string, signal?: AbortSignal) => request<ReportOut>(`/campaigns/${p(id)}/report`, { signal }),
};

export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  return "Something went wrong.";
}
