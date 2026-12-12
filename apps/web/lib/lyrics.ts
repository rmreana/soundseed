/**
 * Vocal-activity and affect helpers (contracts v1.9.0). Pure logic.
 *
 * Design basis: docs/research/SYNTHESIS.md §3 — vocal presence is the strongest missing signal, so it is drawn under the waveform (heuristic).
 */
// ---- vocal activity --------------------------------------------------------------------------------------

/** Clamps to 0..1, mapping non-finite values to 0. */
export function unit(v: unknown): number {
  return typeof v === "number" && Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : 0;
}

/** Share (0..1) of hop frames where estimated singing ≥ threshold. Empty input → null. */
export function singingShare(activity: number[] | null | undefined, threshold = 0.5): number | null {
  if (!Array.isArray(activity) || activity.length === 0) return null;
  return activity.filter((v) => unit(v) >= threshold).length / activity.length;
}

/** Arousal 0..1 → meter fraction (null when unknown or out of contract range). */
export function arousalFraction(a: number | null | undefined): number | null {
  return typeof a === "number" && Number.isFinite(a) && a >= 0 && a <= 1 ? a : null;
}

/** Valence -1..1 → meter fraction 0..1 (0 = darker, 1 = brighter); null when unknown or out of range. */
export function valenceFraction(v: number | null | undefined): number | null {
  return typeof v === "number" && Number.isFinite(v) && v >= -1 && v <= 1 ? (v + 1) / 2 : null;
}

export function arousalWord(f: number): string {
  return f < 0.34 ? "calm" : f < 0.67 ? "moderate" : "intense";
}

export function valenceWord(f: number): string {
  return f < 0.4 ? "darker" : f <= 0.6 ? "neutral" : "brighter";
}
