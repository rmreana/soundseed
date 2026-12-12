/** Client-side validation mirroring the contract limits (server re-validates everything). */
import { LIMITS, PLATFORMS, type CampaignCreate, type Platform } from "@/types/api";

export const AUDIO_EXTENSIONS = [".mp3", ".wav", ".m4a"] as const;
export const ASSET_EXTENSIONS = [".jpg", ".jpeg", ".png", ".webp", ".mp4", ".mov"] as const;
export const MAX_ASSETS = 20;
export const DEFAULT_MAX_UPLOAD_MB = 50;

export interface CampaignFormValues {
  song_title: string;
  artist_name: string;
  genre: string;
  language: string;
  objective: string;
  target_platforms: Platform[];
  audience_notes: string;
  creative_preferences: string;
  lyrics: string;
  desired_video_count: number;
  external_providers_consent: boolean;
}

export type FormErrors = Partial<Record<keyof CampaignFormValues | "track" | "assets", string>>;

const len = (s: string) => s.trim().length;

// Contract v1.1.0 (F-014), v1.3.0 (F-024: lyrics + hashtags): text rejects C0/C1 control chars and bidi overrides; multi-line fields
// additionally allow \n and \t. Mirrors soundseed_contracts.models._clean.
const BIDI = /[\u202A-\u202E\u2066-\u2069]/;
const CTRL_SINGLE = /[\u0000-\u001f\u007f-\u009f]/;
const CTRL_MULTI = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/;
// Contract v1.4.0 (F-028): invisible format characters (Unicode Cf: zero-width space/non-joiner, word joiner,
// soft hyphen, BOM, tag characters, ...) and the line/paragraph separators U+2028/U+2029 (Zl/Zp) are rejected.
// U+200D (zero-width joiner) stays allowed because emoji sequences need it.
const INVISIBLE = /(?!\u200D)[\p{Cf}\u2028\u2029]/u;

/** Returns an error message if `s` contains characters the API contract rejects. */
export function badTextChars(s: string, multiline: boolean): string | null {
  if (BIDI.test(s)) return "Remove invisible text-direction characters.";
  if (INVISIBLE.test(s))
    return "Remove invisible formatting characters (for example zero-width spaces or special line breaks); they are often added by copy-paste.";
  if ((multiline ? CTRL_MULTI : CTRL_SINGLE).test(s))
    return multiline ? "Remove control characters." : "Use a single line without control characters.";
  return null;
}

export function validateCampaignForm(
  v: CampaignFormValues,
  opts: { maxVideos?: number; consentAllowed?: boolean } = {},
): FormErrors {
  const e: FormErrors = {};
  if (len(v.song_title) === 0) e.song_title = "Song title is required.";
  else if (len(v.song_title) > LIMITS.SHORT_TEXT) e.song_title = `Max ${LIMITS.SHORT_TEXT} characters.`;
  if (len(v.artist_name) === 0) e.artist_name = "Artist name is required.";
  else if (len(v.artist_name) > LIMITS.SHORT_TEXT) e.artist_name = `Max ${LIMITS.SHORT_TEXT} characters.`;
  if (len(v.genre) > LIMITS.SHORT_TEXT) e.genre = `Max ${LIMITS.SHORT_TEXT} characters.`;
  if (v.language && !/^[a-z]{2}$/.test(v.language)) e.language = "Use a two-letter language code.";
  if (len(v.objective) > LIMITS.MEDIUM_TEXT) e.objective = `Max ${LIMITS.MEDIUM_TEXT} characters.`;
  if (len(v.audience_notes) > LIMITS.MEDIUM_TEXT) e.audience_notes = `Max ${LIMITS.MEDIUM_TEXT} characters.`;
  if (len(v.creative_preferences) > LIMITS.MEDIUM_TEXT)
    e.creative_preferences = `Max ${LIMITS.MEDIUM_TEXT} characters.`;
  if (v.lyrics.length > LIMITS.MAX_LYRICS_CHARS)
    e.lyrics = `Lyrics are limited to ${LIMITS.MAX_LYRICS_CHARS.toLocaleString("en-US")} characters.`;
  const single = ["song_title", "artist_name", "genre"] as const;
  const multi = ["objective", "audience_notes", "creative_preferences", "lyrics"] as const;
  for (const k of single) {
    const m = badTextChars(v[k], false);
    if (m && !e[k]) e[k] = m;
  }
  for (const k of multi) {
    const m = badTextChars(v[k], true);
    if (m && !e[k]) e[k] = m;
  }
  if (v.target_platforms.length < 1) e.target_platforms = "Pick at least one platform.";
  else if (v.target_platforms.length > 3 || v.target_platforms.some((p) => !PLATFORMS.includes(p)))
    e.target_platforms = "Invalid platform selection.";
  const maxVideos = Math.min(5, opts.maxVideos ?? 5);
  if (!Number.isInteger(v.desired_video_count) || v.desired_video_count < 1 || v.desired_video_count > maxVideos)
    e.desired_video_count = `Choose between 1 and ${maxVideos} videos.`;
  if (v.external_providers_consent && opts.consentAllowed === false)
    e.external_providers_consent = "No external provider is available.";
  return e;
}

const opt = (s: string): string | null => (s.trim() ? s.trim() : null);

/** Convert form values to the exact CampaignCreate body (empty optional fields → null). */
export function toCampaignCreate(v: CampaignFormValues): CampaignCreate {
  return {
    song_title: v.song_title.trim(),
    artist_name: v.artist_name.trim(),
    genre: opt(v.genre),
    language: v.language || null,
    objective: opt(v.objective),
    target_platforms: v.target_platforms,
    audience_notes: opt(v.audience_notes),
    creative_preferences: opt(v.creative_preferences),
    lyrics: v.lyrics.trim() ? v.lyrics : null,
    desired_video_count: v.desired_video_count,
    external_providers_consent: v.external_providers_consent,
  };
}

function ext(name: string): string {
  const i = name.lastIndexOf(".");
  return i >= 0 ? name.slice(i).toLowerCase() : "";
}

/** Pre-check only (extension + size). The server validates actual content. */
export function checkAudioFile(file: { name: string; size: number }, maxMb: number): string | null {
  if (!(AUDIO_EXTENSIONS as readonly string[]).includes(ext(file.name)))
    return "Use an MP3, WAV or M4A file.";
  if (file.size <= 0) return "This file is empty.";
  if (file.size > maxMb * 1024 * 1024) return `The file is larger than ${maxMb} MB.`;
  return null;
}

export function checkAssetFile(file: { name: string; size: number }, maxMb: number): string | null {
  if (!(ASSET_EXTENSIONS as readonly string[]).includes(ext(file.name)))
    return "Use JPG, PNG, WebP, MP4 or MOV.";
  if (file.size <= 0) return "This file is empty.";
  if (file.size > maxMb * 1024 * 1024) return `Larger than ${maxMb} MB.`;
  return null;
}

/** Normalize a free-typed hashtag list ("summer, #night drive") into contract-valid hashtags. */
export function parseHashtags(input: string): { tags: string[]; invalid: string[] } {
  const parts = input
    .split(/[\s,]+/)
    .map((p) => p.trim())
    .filter(Boolean);
  const tags: string[] = [];
  const invalid: string[] = [];
  for (const raw of parts) {
    const t = raw.startsWith("#") ? raw : `#${raw}`;
    // Contract v1.3.0 (F-024): hashtags are single-line text, so control/bidi characters are rejected too.
    if (/^#[^\s#]{1,48}$/.test(t) && !badTextChars(t, false)) {
      if (!tags.includes(t)) tags.push(t);
    } else invalid.push(raw);
  }
  return { tags, invalid };
}
