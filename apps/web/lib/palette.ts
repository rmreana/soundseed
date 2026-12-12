/**
 * Palette options (contracts v1.9.0): the "Recommended from the music" option and the user's own colours.
 *
 * Design basis: docs/research/SYNTHESIS.md, "What the research agrees on" §6 — colour should follow the song's
 * emotion (arousal → saturation, valence → lightness); a stated user mood may override the audio-derived one
 * (owner decision 2026-12-12). The recommendation is a research-based heuristic and is never labelled as AI.
 * Pure logic only; the server re-validates every value.
 */
import type { ConceptOut, ConceptUpdate, PaletteOption, PaletteSource } from "@/types/api";
import { PALETTE_SOURCES } from "@/types/api";

export const MIN_PALETTE = 2;
export const MAX_PALETTE = 4;

/** Contract HexColor: exactly `#RRGGBB`. */
export const HEX_COLOR = /^#[0-9a-fA-F]{6}$/;

export const MUSIC_PALETTE_HELP =
  "Colours chosen to match the song's mood, based on published music–colour research (heuristic).";

export const PALETTE_SOURCE_LABEL: Record<PaletteSource, string> = {
  music_recommendation: "Recommended from the music",
  user_override: "Your colours",
};

export const PALETTE_SOURCE_SUBTITLE: Record<PaletteSource, string> = {
  music_recommendation: "Heuristic, from the song's measured energy and mood",
  user_override: "From your brief or picked by you",
};

export function isHexColor(s: unknown): s is string {
  return typeof s === "string" && HEX_COLOR.test(s);
}

/**
 * Normalises typed input to `#rrggbb`: trims, adds a missing `#`, expands `#abc`. Returns null when the
 * input is not a hex colour.
 */
export function normalizeHex(input: string): string | null {
  let s = input.trim();
  if (!s.startsWith("#")) s = `#${s}`;
  if (/^#[0-9a-fA-F]{3}$/.test(s)) s = `#${s[1]}${s[1]}${s[2]}${s[2]}${s[3]}${s[3]}`;
  return HEX_COLOR.test(s) ? s.toLowerCase() : null;
}

/** Validates a hand-edited palette (2–4 colours, each `#RRGGBB`). Returns an error message or null. */
export function validatePalette(colors: string[]): string | null {
  if (colors.length < MIN_PALETTE) return `Use at least ${MIN_PALETTE} colours.`;
  if (colors.length > MAX_PALETTE) return `Use at most ${MAX_PALETTE} colours.`;
  const bad = colors.findIndex((c) => normalizeHex(c) === null);
  if (bad >= 0) return `Colour ${bad + 1} is not a valid hex colour (use #RRGGBB).`;
  return null;
}

export interface PaletteOptionView extends PaletteOption {
  label: string;
  subtitle: string;
  selected: boolean;
}

/**
 * The options to show for a concept, music recommendation first. Only contract-valid options are kept
 * (unknown source, invalid colours or duplicates are dropped). Older API responses without
 * `palette_options` yield an empty list: the caller then shows the plain active `palette`.
 */
export function paletteOptions(c: Pick<ConceptOut, "palette_options" | "palette_choice">): PaletteOptionView[] {
  const choice = activeChoice(c);
  const out: PaletteOptionView[] = [];
  for (const source of PALETTE_SOURCES) {
    const opt = (c.palette_options ?? []).find((o) => o?.source === source);
    if (!opt || !Array.isArray(opt.colors)) continue;
    const colors = opt.colors.filter(isHexColor);
    if (colors.length < MIN_PALETTE) continue;
    out.push({
      source,
      colors: colors.slice(0, MAX_PALETTE),
      rationale: typeof opt.rationale === "string" ? opt.rationale : "",
      label: PALETTE_SOURCE_LABEL[source],
      subtitle: PALETTE_SOURCE_SUBTITLE[source],
      selected: source === choice,
    });
  }
  return out;
}

/** The active source; defaults to the contract default when an older API omits it. */
export function activeChoice(c: Pick<ConceptOut, "palette_choice">): PaletteSource {
  return c.palette_choice === "user_override" ? "user_override" : "music_recommendation";
}

/**
 * PATCH body for choosing an option, or null when nothing would change (already selected, or that option
 * does not exist on the concept).
 */
export function paletteChoiceUpdate(
  c: Pick<ConceptOut, "palette_options" | "palette_choice">,
  source: PaletteSource,
): ConceptUpdate | null {
  if (activeChoice(c) === source) return null;
  if (!paletteOptions(c).some((o) => o.source === source)) return null;
  return { palette_choice: source };
}

function sameColors(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((x, i) => x.toLowerCase() === b[i]?.toLowerCase());
}

/**
 * PATCH body for hand-edited colours (they become the "user_override" option on the server and are selected).
 * Returns `{ error }` when invalid, `{ update: null }` when the colours equal the active palette, otherwise
 * `{ update: { palette } }` with normalised `#rrggbb` colours.
 */
export function customPaletteUpdate(
  c: Pick<ConceptOut, "palette">,
  colors: string[],
): { error: string } | { update: ConceptUpdate | null } {
  const err = validatePalette(colors);
  if (err) return { error: err };
  const palette = colors.map((x) => normalizeHex(x)!);
  if (sameColors(palette, c.palette)) return { update: null };
  return { update: { palette } };
}

/**
 * Palette part of the edit dialog's PATCH body: hand-picked colours win (the server stores them as
 * "Your colours" and selects them); otherwise a changed option choice is sent as `palette_choice`.
 * Unchanged → `{ update: {} }`.
 */
export function palettePatch(
  c: Pick<ConceptOut, "palette" | "palette_options" | "palette_choice">,
  f: { paletteChoice: PaletteSource; customColors: string[] | null },
): { error: string } | { update: ConceptUpdate } {
  if (f.customColors) {
    const r = customPaletteUpdate(c, f.customColors);
    if ("error" in r) return r;
    if (r.update) return { update: r.update };
  }
  return { update: paletteChoiceUpdate(c, f.paletteChoice) ?? {} };
}
