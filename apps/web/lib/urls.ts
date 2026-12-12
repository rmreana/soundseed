import { API_BASE_URL, API_PREFIX } from "./config";

/**
 * Resolve a contract `*_url` field (e.g. `/api/v1/videos/{id}/stream`) against the API base.
 * Anything that is not a same-origin path under `/api/v1/` is rejected (returns null), so text
 * coming from the API can never become an arbitrary href/src (javascript:, data:, //evil, ...).
 */
export function resolveMediaUrl(rel: unknown, base: string = API_BASE_URL): string | null {
  if (typeof rel !== "string") return null;
  if (rel.length === 0 || rel.length > 2048) return null;
  if (!rel.startsWith(`${API_PREFIX}/`)) return null;
  // No backslashes, control chars, whitespace or dot-segments.
  if (/[\\\s\u0000-\u001f\u007f]/.test(rel)) return null;
  const pathOnly = rel.split(/[?#]/, 1)[0] ?? "";
  if (pathOnly.split("/").some((seg) => seg === ".." || seg === "." || /%2e/i.test(seg) || /%2f/i.test(seg))) {
    return null;
  }
  let resolved: URL;
  let baseUrl: URL;
  try {
    baseUrl = new URL(base);
    resolved = new URL(rel, baseUrl.origin);
  } catch {
    return null;
  }
  if (resolved.origin !== baseUrl.origin) return null;
  if (!resolved.pathname.startsWith(`${API_PREFIX}/`)) return null;
  return resolved.toString();
}

/** Build an absolute API endpoint URL from a fixed, code-defined path. */
export function apiUrl(path: string, base: string = API_BASE_URL): string {
  if (!path.startsWith("/")) throw new Error("API path must start with /");
  return `${new URL(base).origin}${API_PREFIX}${path}`;
}

const ID_RE = /^[a-f0-9]{32}$/;
/** Contract IDs are 32 lowercase hex chars; used before interpolating an id into a path. */
export function isEntityId(v: unknown): v is string {
  return typeof v === "string" && ID_RE.test(v);
}

/**
 * External links (e.g. UsedAsset.source_url for license attribution): only `https:` URLs with a
 * hostname and no credentials are allowed (Gate A F-007). Returns the normalized href or null.
 * Render with target="_blank" rel="noopener noreferrer".
 */
export function safeExternalUrl(raw: unknown): string | null {
  if (typeof raw !== "string" || raw.length === 0 || raw.length > 500) return null;
  if (!/^https:\/\//i.test(raw)) return null;
  if (/[\s\\<>"'\u0000-\u001f\u007f]/.test(raw)) return null;
  let u: URL;
  try {
    u = new URL(raw);
  } catch {
    return null;
  }
  if (u.protocol !== "https:" || !u.hostname || u.username || u.password) return null;
  return u.toString();
}
