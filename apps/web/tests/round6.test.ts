import { describe, expect, it } from "vitest";
import type { PaletteOption } from "@/types/api";
import {
  activeChoice,
  customPaletteUpdate,
  isHexColor,
  MUSIC_PALETTE_HELP,
  normalizeHex,
  paletteChoiceUpdate,
  paletteOptions,
  palettePatch,
  validatePalette,
} from "@/lib/palette";
import {
  arousalFraction,
  singingShare,
  valenceFraction,
} from "@/lib/lyrics";
import { badTextChars, parseHashtags, validateCampaignForm, type CampaignFormValues } from "@/lib/validation";
import { languageHint, ROMANIAN_DIACRITICS } from "@/lib/language";
import { SCORE_COMPONENT_LABEL } from "@/lib/labels";

const MUSIC: PaletteOption = { source: "music_recommendation", colors: ["#1d2a6b", "#c2185b", "#f2c1d1"], rationale: "high arousal" };
const USER: PaletteOption = { source: "user_override", colors: ["#d4ff3a", "#101014"], rationale: "From your brief: neon" };

describe("hex validation", () => {
  it("accepts exactly #RRGGBB", () => {
    expect(isHexColor("#a1B2c3")).toBe(true);
    for (const bad of ["a1b2c3", "#abc", "#a1b2c3d", "#ggg000", "", " #a1b2c3", "#a1b2c3\n", "red", null, 3])
      expect(isHexColor(bad)).toBe(false);
  });
  it("normalizes typed input", () => {
    expect(normalizeHex("  A1B2C3 ")).toBe("#a1b2c3");
    expect(normalizeHex("#fA0")).toBe("#ffaa00");
    expect(normalizeHex("#12345")).toBeNull();
    expect(normalizeHex("#12345g")).toBeNull();
    expect(normalizeHex("url(x)")).toBeNull();
  });
  it("validates a hand-edited palette (2–4 colours)", () => {
    expect(validatePalette(["#000000"])).toMatch(/at least 2/);
    expect(validatePalette(["#000000", "#111111", "#222222", "#333333", "#444444"])).toMatch(/at most 4/);
    expect(validatePalette(["#000000", "nope"])).toMatch(/Colour 2/);
    expect(validatePalette(["#000000", "fff"])).toBeNull();
    expect(validatePalette(["#000000", "#ffffff", "#123456", "#abcdef"])).toBeNull();
  });
});

describe("palette options and choice", () => {
  it("orders music first, marks the selected one, labels honestly", () => {
    const opts = paletteOptions({ palette_options: [USER, MUSIC], palette_choice: "user_override" });
    expect(opts.map((o) => o.source)).toEqual(["music_recommendation", "user_override"]);
    expect(opts.map((o) => o.selected)).toEqual([false, true]);
    expect(opts[0]!.label).toBe("Recommended from the music");
    expect(opts[1]!.label).toBe("Your colours");
    for (const o of opts) expect(`${o.label} ${o.subtitle}`).not.toMatch(/\bAI\b|generat/i);
    expect(MUSIC_PALETTE_HELP).toBe(
      "Colours chosen to match the song's mood, based on published music–colour research (heuristic).",
    );
  });
  it("renders older responses without palette_options (empty list → plain palette)", () => {
    expect(paletteOptions({})).toEqual([]);
    expect(activeChoice({})).toBe("music_recommendation");
  });
  it("drops invalid options and colours", () => {
    const opts = paletteOptions({
      palette_options: [
        { ...MUSIC, colors: ["#000000", "javascript:alert(1)", "#ffffff"] },
        { ...USER, colors: ["#000000", "red"] }, // < 2 valid colours → dropped
        { source: "bogus" as never, colors: ["#000000", "#ffffff"], rationale: "" },
      ],
    });
    expect(opts).toHaveLength(1);
    expect(opts[0]!.colors).toEqual(["#000000", "#ffffff"]);
  });
  it("choosing sends palette_choice only when it changes something", () => {
    const c = { palette_options: [MUSIC, USER], palette_choice: "music_recommendation" as const };
    expect(paletteChoiceUpdate(c, "user_override")).toEqual({ palette_choice: "user_override" });
    expect(paletteChoiceUpdate(c, "music_recommendation")).toBeNull();
    expect(paletteChoiceUpdate({ palette_options: [MUSIC] }, "user_override")).toBeNull(); // option missing
  });
  it("hand-edited colours send a normalized palette (or nothing when unchanged)", () => {
    const c = { palette: ["#1d2a6b", "#c2185b"] };
    expect(customPaletteUpdate(c, ["#1D2A6B", "c2185b"])).toEqual({ update: null });
    expect(customPaletteUpdate(c, ["#FFF", "#000000"])).toEqual({ update: { palette: ["#ffffff", "#000000"] } });
    expect(customPaletteUpdate(c, ["#fff"])).toEqual({ error: expect.stringMatching(/at least 2/) });
  });
  it("edit-dialog patch: custom colours win over a choice; unchanged → empty", () => {
    const c = { palette: MUSIC.colors, palette_options: [MUSIC, USER], palette_choice: "music_recommendation" as const };
    expect(palettePatch(c, { paletteChoice: "music_recommendation", customColors: null })).toEqual({ update: {} });
    expect(palettePatch(c, { paletteChoice: "user_override", customColors: null })).toEqual({
      update: { palette_choice: "user_override" },
    });
    expect(palettePatch(c, { paletteChoice: "music_recommendation", customColors: ["#ff0000", "#00ff00"] })).toEqual({
      update: { palette: ["#ff0000", "#00ff00"] },
    });
    // Opening the editor without changing the active colours sends nothing.
    expect(palettePatch(c, { paletteChoice: "music_recommendation", customColors: [...MUSIC.colors] })).toEqual({ update: {} });
    expect(palettePatch(c, { paletteChoice: "music_recommendation", customColors: ["#ff0000", "x"] })).toEqual({
      error: expect.stringMatching(/Colour 2/),
    });
  });
});

describe("vocal activity and affect", () => {
  it("computes the singing share and meter fractions", () => {
    expect(singingShare([0, 0.6, 0.9, 0.2])).toBe(0.5);
    expect(singingShare([])).toBeNull();
    expect(singingShare([Number.NaN, 1])).toBe(0.5);
    expect(arousalFraction(0.7)).toBe(0.7);
    expect(arousalFraction(1.2)).toBeNull();
    expect(arousalFraction(null)).toBeNull();
    expect(valenceFraction(-1)).toBe(0);
    expect(valenceFraction(0)).toBe(0.5);
    expect(valenceFraction(1)).toBe(1);
    expect(valenceFraction(-1.5)).toBeNull();
  });
  it("gives vocal_presence a plain-language label", () => {
    expect(SCORE_COMPONENT_LABEL.vocal_presence).toBe("Singing in the excerpt");
  });
});

describe("Romanian", () => {
  const form = (o: Partial<CampaignFormValues>): CampaignFormValues => ({
    song_title: "x",
    artist_name: "y",
    genre: "",
    language: "",
    objective: "",
    target_platforms: ["TIKTOK"],
    audience_notes: "",
    creative_preferences: "",
    lyrics: "",
    desired_video_count: 3,
    external_providers_consent: false,
    ...o,
  });
  it("diacritics pass client validation (comma-below, cedilla, precomposed and combining forms)", () => {
    expect(ROMANIAN_DIACRITICS).toBe("ăâîșțĂÂÎȘȚşţŞŢ");
    const combining = "ș ț ă"; // ș ț ă as base letter + combining mark
    for (const s of [ROMANIAN_DIACRITICS, combining, "Lumini de oraș — Ștefania Țăranu"]) {
      expect(badTextChars(s, false)).toBeNull();
      expect(badTextChars(s, true)).toBeNull();
    }
    const e = validateCampaignForm(
      form({
        song_title: "Lumini de oraș",
        artist_name: "Ștefania Țăranu",
        genre: "pop românesc",
        language: "ro",
        objective: "Să ajungă la ascultători noi",
        creative_preferences: "culori neon, întuneric",
        lyrics: "Și nu mă mai întorc acasă\nŢine-mă de mână până-n zori",
      }),
    );
    expect(e).toEqual({});
  });
  it("Romanian hashtags are accepted", () => {
    expect(parseHashtags("vară, #dragoste țară")).toEqual({ tags: ["#vară", "#dragoste", "#țară"], invalid: [] });
  });
  it("has a language hint for Romanian only", () => {
    expect(languageHint("ro")).toMatch(/Romanian copy/);
    expect(languageHint("en")).toBeUndefined();
  });
});
