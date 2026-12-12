/**
 * Public client configuration. NEXT_PUBLIC_API_BASE_URL is the ONLY env value the browser sees;
 * it is not a secret. Never add secrets behind NEXT_PUBLIC_*.
 */
export const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000";

export function normalizeBaseUrl(raw: string | undefined): string {
  const value = (raw ?? "").trim() || DEFAULT_API_BASE_URL;
  try {
    const u = new URL(value);
    if (u.protocol !== "http:" && u.protocol !== "https:") return DEFAULT_API_BASE_URL;
    return u.origin;
  } catch {
    return DEFAULT_API_BASE_URL;
  }
}

export const API_BASE_URL = normalizeBaseUrl(process.env.NEXT_PUBLIC_API_BASE_URL);
export const API_PREFIX = "/api/v1";
