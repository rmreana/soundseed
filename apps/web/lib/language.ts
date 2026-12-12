/** Campaign language helpers (round 6: Romanian support, owner decision 2026-12-12). */

/** Romanian letters with diacritics, comma-below forms (ș ț) and the legacy cedilla forms (ş ţ) still in use. */
export const ROMANIAN_DIACRITICS = "ăâîșțĂÂÎȘȚşţŞŢ";

/** Hint shown under the campaign language selector, or undefined for no hint. */
export function languageHint(code: string): string | undefined {
  if (code === "ro")
    return "Romanian campaigns get Romanian copy (titles, hooks, captions, hashtags) and Romanian lyric handling.";
  return undefined;
}
