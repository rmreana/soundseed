/** Honest provenance labels derived only from what the API reports. */
import type { AssetSource, AudienceHypothesis, GenerationMode, UsedAsset, VideoOut } from "@/types/api";

export function conceptModeLabel(mode: GenerationMode): string {
  switch (mode) {
    case "DEMO_TEMPLATE":
      return "Local template";
    case "LLM":
      return "AI-written (LLM)";
    case "USER_EDITED":
      return "Edited by you";
  }
}

export function audienceLabel(a: Pick<AudienceHypothesis, "generation_mode">): string {
  return a.generation_mode === "DEMO_TEMPLATE" ? "Template hypothesis" : "AI hypothesis — not audience analytics";
}

const SOURCE_LABEL: Record<AssetSource, string> = {
  LOCAL_PROCEDURAL: "Local visuals",
  USER_UPLOAD: "Your uploads",
  STOCK: "Stock footage",
  AI_IMAGE: "AI images",
  AI_VIDEO: "AI video",
};

export function sourceLabel(s: AssetSource): string {
  return SOURCE_LABEL[s];
}

/**
 * Short badge describing how a video's visuals were made, e.g. "Local visuals · no generative AI".
 * Based on used_assets sources only; the backend's generation_summary is shown separately, in full.
 */
export function generationMethodBadge(v: Pick<VideoOut, "used_assets" | "generation_summary">): {
  label: string;
  generative: boolean;
} {
  const sources = Array.from(new Set(v.used_assets.map((u: UsedAsset) => u.source)));
  if (sources.length === 0) {
    // Short fixed label: the badge never wraps, and the full generation_summary is shown under the title.
    return { label: "Visual sources not reported", generative: false };
  }
  const generative = sources.some((s) => s === "AI_IMAGE" || s === "AI_VIDEO");
  const parts = sources.map(sourceLabel);
  return { label: `${parts.join(" + ")}${generative ? "" : " · no generative AI"}`, generative };
}

/** Help text for an excerpt's distinctiveness (Q-102). */
export const DISTINCTIVENESS_HELP = "How different this excerpt is from the other selected excerpts (heuristic).";

/**
 * Splits an excerpt's `score_components` into its own suitability components (drawn as the score breakdown)
 * and `distinctiveness`, which relates the excerpt to the OTHER selected excerpts and is not part of its score
 * (Q-102). Non-finite values are dropped; distinctiveness is clamped to 0..1.
 */
export function splitScoreComponents(components: Record<string, number>): {
  suitability: [string, number][];
  distinctiveness: number | null;
} {
  const suitability: [string, number][] = [];
  let distinctiveness: number | null = null;
  for (const [k, v] of Object.entries(components)) {
    if (typeof v !== "number" || !Number.isFinite(v)) continue;
    if (k === "distinctiveness") distinctiveness = Math.min(1, Math.max(0, v));
    else suitability.push([k, v]);
  }
  return { suitability, distinctiveness };
}

/**
 * Plain-language names for excerpt score components. Unknown keys fall back to `humanize` in the caller.
 * `vocal_presence` (round 6): share of the excerpt with estimated singing — research synthesis §3 found vocal
 * presence the strongest audio predictor of how fast a section is recognised.
 */
export const SCORE_COMPONENT_LABEL: Record<string, string> = {
  vocal_presence: "Singing in the excerpt",
};

export const SCORE_COMPONENT_HELP: Record<string, string> = {
  vocal_presence: "How much of the excerpt seems to contain singing (heuristic estimate from the audio).",
};
