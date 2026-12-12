import { describe, expect, it } from "vitest";
import { formatBytes, formatDuration, formatTime, smoothEnvelope } from "@/lib/format";
import {
  badTextChars,
  checkAudioFile,
  parseHashtags,
  toCampaignCreate,
  validateCampaignForm,
  type CampaignFormValues,
} from "@/lib/validation";
import { deriveSteps } from "@/lib/status";
import { audienceLabel, DISTINCTIVENESS_HELP, generationMethodBadge, splitScoreComponents } from "@/lib/labels";

describe("formatTime", () => {
  it("formats seconds", () => {
    expect(formatTime(0)).toBe("0:00");
    expect(formatTime(83.4)).toBe("1:23");
    expect(formatTime(83.46, true)).toBe("1:23.5");
    expect(formatTime(59.96, true)).toBe("1:00.0");
    expect(formatTime(3725)).toBe("1:02:05");
    expect(formatTime(-1)).toBe("0:00");
    expect(formatTime(Number.NaN)).toBe("0:00");
  });
  it("formats durations and bytes", () => {
    expect(formatDuration(4.24)).toBe("4.2 s");
    expect(formatDuration(125)).toBe("2 min 5 s");
    expect(formatDuration(null)).toBe("—");
    expect(formatBytes(4_200_000)).toBe("4.0 MB");
  });
});

const base: CampaignFormValues = {
  song_title: "Night Bus",
  artist_name: "Artist",
  genre: "",
  language: "",
  objective: "",
  target_platforms: ["TIKTOK"],
  audience_notes: "",
  creative_preferences: "",
  lyrics: "",
  desired_video_count: 3,
  external_providers_consent: false,
};

describe("validateCampaignForm (mirrors contract limits)", () => {
  it("accepts a minimal valid form", () => {
    expect(validateCampaignForm(base)).toEqual({});
  });
  it("enforces required fields, lengths and counts", () => {
    const e = validateCampaignForm({
      ...base,
      song_title: " ",
      artist_name: "a".repeat(121),
      lyrics: "x".repeat(10_001),
      target_platforms: [],
      desired_video_count: 6,
      language: "EN",
    });
    expect(Object.keys(e).sort()).toEqual(
      ["artist_name", "desired_video_count", "language", "lyrics", "song_title", "target_platforms"].sort(),
    );
  });
  it("rejects control and bidi characters (contract v1.1.0)", () => {
    expect(validateCampaignForm({ ...base, song_title: "a\nb" }).song_title).toBeTruthy();
    expect(validateCampaignForm({ ...base, artist_name: "evil‮txt" }).artist_name).toBeTruthy();
    expect(validateCampaignForm({ ...base, objective: "line1\nline2\tok" }).objective).toBeUndefined();
    expect(badTextChars("a\u0000b", true)).toBeTruthy();
    expect(badTextChars("a\rb", true)).toBeTruthy();
  });
  it("blocks consent when no live provider is available", () => {
    expect(validateCampaignForm({ ...base, external_providers_consent: true }, { consentAllowed: false })
      .external_providers_consent).toBeTruthy();
  });
  it("builds the exact CampaignCreate body", () => {
    expect(toCampaignCreate({ ...base, genre: "  pop ", song_title: " T " })).toMatchObject({
      song_title: "T",
      genre: "pop",
      language: null,
      objective: null,
      lyrics: null,
      external_providers_consent: false,
    });
  });
  it("pre-checks audio files", () => {
    expect(checkAudioFile({ name: "a.mp3", size: 10 }, 50)).toBeNull();
    expect(checkAudioFile({ name: "a.exe", size: 10 }, 50)).toBeTruthy();
    expect(checkAudioFile({ name: "a.wav", size: 51 * 1024 * 1024 }, 50)).toBeTruthy();
  });
  it("rejects control and bidi characters in hashtags and lyrics (contract v1.3.0, F-024)", () => {
    expect(parseHashtags("#ok #bad\u202Etag #c\u0007d").tags).toEqual(["#ok"]);
    expect(parseHashtags("#bad\u202Etag").invalid).toEqual(["#bad\u202Etag"]);
    const base = {
      song_title: "S", artist_name: "A", genre: "", language: "", objective: "", target_platforms: ["TIKTOK"],
      audience_notes: "", creative_preferences: "", desired_video_count: 3, external_providers_consent: false,
    } as const;
    expect(validateCampaignForm({ ...base, target_platforms: ["TIKTOK"], lyrics: "line one\nline\u2066two" }).lyrics).toBeTruthy();
    expect(validateCampaignForm({ ...base, target_platforms: ["TIKTOK"], lyrics: "line one\n\tline two" }).lyrics).toBeUndefined();
  });

  it("parses hashtags to contract-valid values", () => {
    expect(parseHashtags("summer, #night drive ##bad")).toEqual({ tags: ["#summer", "#night", "#drive"], invalid: ["##bad"] });
  });
});

describe("derived UI state", () => {
  it("derives the stepper only from campaign status", () => {
    expect(deriveSteps("ANALYZING")).toEqual(["done", "active", "pending", "pending", "pending"]);
    expect(deriveSteps("COMPLETED")).toEqual(["done", "done", "done", "done", "done"]);
    expect(deriveSteps("FAILED", "RENDER_VIDEO")).toEqual(["done", "done", "done", "failed", "pending"]);
    // evaluation engine missing: the last step is shown as skipped, never as done
    expect(deriveSteps("COMPLETED", null, { evaluationAvailable: false })).toEqual(["done", "done", "done", "done", "skipped"]);
    expect(deriveSteps("PARTIALLY_COMPLETED", null, { evaluationAvailable: false })[4]).toBe("skipped");
    expect(deriveSteps("COMPLETED", null, { evaluationAvailable: true })[4]).toBe("done");
  });
  it("labels provenance honestly", () => {
    expect(generationMethodBadge({ used_assets: [{ scene_index: 0, source: "LOCAL_PROCEDURAL", provider: "p", license: "l" }], generation_summary: null }))
      .toEqual({ label: "Local visuals · no generative AI", generative: false });
    expect(generationMethodBadge({ used_assets: [{ scene_index: 0, source: "AI_IMAGE", provider: "p", license: "l" }], generation_summary: null }).generative).toBe(true);
    expect(audienceLabel({ generation_mode: "DEMO_TEMPLATE" })).toBe("Template hypothesis");
    expect(audienceLabel({ generation_mode: "LLM" })).toBe("AI hypothesis — not audience analytics");
  });
});

describe("smoothEnvelope", () => {
  it("keeps short series and averages long ones into buckets", () => {
    expect(smoothEnvelope([0.1, 0.2], 160)).toEqual([0.1, 0.2]);
    const out = smoothEnvelope([0, 1, 0, 1, 0, 1, 0, 1], 4);
    expect(out).toEqual([0.5, 0.5, 0.5, 0.5]);
    expect(smoothEnvelope([NaN, 1, Infinity, 1], 2)).toEqual([0.5, 0.5]);
  });
});

describe("invisible format characters (contract v1.4.0, F-028)", () => {
  const bad = [
    ["zero-width space", "​"],
    ["zero-width non-joiner", "‌"],
    ["left-to-right mark", "‎"],
    ["word joiner", "⁠"],
    ["soft hyphen", "­"],
    ["BOM", "﻿"],
    ["Arabic letter mark", "؜"],
    ["tag character", "\u{E0041}"],
    ["line separator", " "],
    ["paragraph separator", " "],
  ] as const;
  it.each(bad)("rejects %s in single- and multi-line text", (_name, ch) => {
    expect(badTextChars(`a${ch}b`, false)).toMatch(/invisible formatting/);
    expect(badTextChars(`a${ch}b`, true)).toMatch(/invisible formatting/);
  });
  it("keeps the zero-width joiner (emoji sequences) and ordinary text", () => {
    expect(badTextChars("👩‍💻 crew", false)).toBeNull();
    expect(badTextChars("Café — naïve 日本語 🎵", false)).toBeNull();
    expect(badTextChars("line one\n\tline two", true)).toBeNull();
  });
  it("still reports bidi overrides with their own message", () => {
    expect(badTextChars("a‮b", false)).toMatch(/text-direction/);
  });
  it("blocks the campaign form, concept text and hashtags before the API would return 422", () => {
    const base: CampaignFormValues = {
      song_title: "S", artist_name: "A", genre: "", language: "", objective: "", target_platforms: ["TIKTOK"],
      audience_notes: "", creative_preferences: "", lyrics: "", desired_video_count: 3, external_providers_consent: false,
    };
    expect(validateCampaignForm({ ...base, song_title: "Night​Drive" }).song_title).toMatch(/invisible/);
    expect(validateCampaignForm({ ...base, lyrics: "verse chorus" }).lyrics).toMatch(/invisible/);
    expect(validateCampaignForm({ ...base, artist_name: "﻿Artist" }).artist_name).toMatch(/invisible/);
    expect(parseHashtags("#ok #zero​width")).toEqual({ tags: ["#ok"], invalid: ["#zero​width"] });
  });
});

describe("score components vs distinctiveness (Q-102)", () => {
  it("keeps distinctiveness out of the suitability components", () => {
    const r = splitScoreComponents({ energy: 0.8, repetition: 0.6, distinctiveness: 0.59, onset_density: Number.NaN });
    expect(r.suitability).toEqual([["energy", 0.8], ["repetition", 0.6]]);
    expect(r.distinctiveness).toBe(0.59);
    expect(splitScoreComponents({ energy: 0.5 }).distinctiveness).toBeNull();
    expect(splitScoreComponents({ distinctiveness: 1.7 }).distinctiveness).toBe(1);
    expect(DISTINCTIVENESS_HELP).toBe("How different this excerpt is from the other selected excerpts (heuristic).");
  });
  it("uses a short provenance label when sources are not itemized (summary is shown in full elsewhere)", () => {
    const summary = "Local procedural visuals + FFmpeg. AI images unavailable: provider quota or billing";
    expect(generationMethodBadge({ used_assets: [], generation_summary: summary }).label).toBe("Visual sources not reported");
  });
});
