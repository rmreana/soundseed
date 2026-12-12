#!/usr/bin/env node
/**
 * DEV-ONLY MOCK of the Soundseed API (/api/v1) for exercising the UI without the real backend.
 *
 *  - Started with `npm run mock-api`. Listens on 127.0.0.1:8000 only. Never imported by the app,
 *    never bundled (lives outside app/, excluded from tsconfig), never used as data inside the UI.
 *  - In-memory state; everything is lost on restart. Media is synthetic: a generated sine-tone WAV,
 *    SVG thumbnails, and (optionally) an MP4 you point MOCK_VIDEO_FILE at — otherwise video streams 404.
 *  - Jobs advance on a server-side timer so the UI's polling shows real (mock-server) state changes.
 *  - Seeds one campaign whose texts are hostile strings (XSS fixtures) to check inert rendering.
 *  - Shapes follow packages/contracts/soundseed_contracts/api.py (v1.9.0: vocal_activity, arousal/valence,
 *    palette options).
 *  - Seeds a Romanian campaign (lyrics with diacritics) and one without lyrics.
 */
import http from "node:http";
import fs from "node:fs";
import { randomUUID } from "node:crypto";

const HOST = "127.0.0.1";
const PORT = Number(process.env.MOCK_PORT || 8000);
// MOCK_WEB_ORIGIN lets the mock serve a UI on a spare loopback port (e.g. http://127.0.0.1:3016).
const ALLOWED_ORIGINS = new Set(["http://127.0.0.1:3000", "http://localhost:3000"]);
if (process.env.MOCK_WEB_ORIGIN && /^http:\/\/127\.0\.0\.1:\d{1,5}$/.test(process.env.MOCK_WEB_ORIGIN)) {
  ALLOWED_ORIGINS.add(process.env.MOCK_WEB_ORIGIN);
}
const VIDEO_FILE = process.env.MOCK_VIDEO_FILE || null;
const P = "/api/v1";

const id = () => randomUUID().replace(/-/g, "");
const now = () => new Date().toISOString();
const DISCLAIMER =
  "Heuristic creative-quality estimate. Not a measurement or prediction of views, engagement or virality.";

// ---- state --------------------------------------------------------------------
const db = {
  campaigns: new Map(),
  tracks: new Map(), // campaignId -> TrackOut
  analyses: new Map(), // campaignId -> AnalysisOut
  segments: new Map(), // segId -> SegmentOut
  audiences: new Map(), // campaignId -> AudienceHypothesis[]
  concepts: new Map(), // conceptId -> ConceptOut
  videos: new Map(), // videoId -> VideoOut
  assets: new Map(), // assetId -> MediaAssetOut
  jobs: new Map(), // jobId -> JobOut (+ internal fields)
  renderAttempts: new Map(), // conceptId -> count
};

const FORMATS = [
  fmt("lyric-reveal", "Lyric reveal", "Big on-screen lyric lines timed to the hook."),
  fmt("mood-loop", "Mood loop", "A seamless, atmospheric loop that carries the excerpt."),
  fmt("pov-story", "POV story", "First-person caption sets up a relatable moment the drop pays off."),
  fmt("beat-cut", "Beat-cut montage", "Fast cuts on the beat grid; energy-forward."),
  fmt("before-after", "Before / after", "Contrast between two states, flipped on the transition."),
];
function fmt(fid, name, description) {
  return {
    id: fid,
    name,
    description,
    compatible_moods: ["energetic", "melancholic"],
    suggested_duration_s: [10, 20],
    hook_structure: "Text hook in the first second, payoff on the excerpt peak.",
    scene_structure: ["Hook", "Build", "Payoff"],
    visual_requirements: ["Vertical 9:16"],
    editing_style: "Cuts on beats",
    audience_traits: ["music discovery"],
    provenance: "Curated by the Soundseed team; not a verified live trend. (MOCK)",
  };
}

const PROVIDERS = [
  { capability: "llm", provider: "demo-templates", mode: "local", available: true, reason: null, paid: false },
  { capability: "stock", provider: "local-procedural", mode: "local", available: true, reason: null, paid: false },
  { capability: "evaluation", provider: "heuristic", mode: "local", available: true, reason: null, paid: false },
  { capability: "transcription", provider: "none", mode: "disabled", available: false, reason: "Lyrics transcription is not implemented; paste lyrics manually to use lyric heuristics.", paid: false },
  { capability: "image", provider: "none", mode: "disabled", available: false, reason: "Not implemented in this version.", paid: false },
  { capability: "video", provider: "none", mode: "disabled", available: false, reason: "Not implemented in this version.", paid: false },
];

// ---- helpers --------------------------------------------------------------------
function campaignStatusFromJobs(c) {
  return c.status;
}
function jobOut(j) {
  const { _children, _kind, ...pub } = j;
  void _children;
  void _kind;
  return pub;
}
function campaignOut(c) {
  const vids = [...db.videos.values()].filter((v) => v.campaign_id === c.id);
  const latest = latestVideos(c.id);
  const ready = latest.filter((v) => v.status === "READY");
  return {
    ...c,
    status: campaignStatusFromJobs(c),
    has_track: db.tracks.has(c.id),
    video_count: ready.length,
    concept_count: [...db.concepts.values()].filter((x) => x.campaign_id === c.id).length,
    thumbnail_url: ready[0] ? ready[0].thumbnail_url : null,
    _v: vids.length,
  };
}
function stripInternal(o) {
  const { _v, ...rest } = o;
  void _v;
  return rest;
}
function latestVideos(cid) {
  const by = new Map();
  for (const v of db.videos.values()) {
    if (v.campaign_id !== cid) continue;
    const prev = by.get(v.concept_id);
    if (!prev || prev.created_at <= v.created_at) by.set(v.concept_id, v);
  }
  return [...by.values()];
}
function err(res, status, code, message, extra = {}) {
  send(res, status, { error: { code, message, details: null, request_id: id().slice(0, 12), ...extra } });
}
function send(res, status, body, headers = {}) {
  const data = body === undefined ? "" : JSON.stringify(body);
  res.writeHead(status, { "Content-Type": "application/json", ...headers });
  res.end(data);
}
async function readBody(req, limit = 200 * 1024 * 1024) {
  const chunks = [];
  let n = 0;
  for await (const c of req) {
    n += c.length;
    if (n > limit) throw Object.assign(new Error("too large"), { status: 413 });
    chunks.push(c);
  }
  return Buffer.concat(chunks);
}
async function readJson(req) {
  const buf = await readBody(req, 1024 * 1024);
  if (!buf.length) return {};
  try {
    return JSON.parse(buf.toString("utf8"));
  } catch {
    throw Object.assign(new Error("bad json"), { status: 400 });
  }
}

// ---- synthetic media -----------------------------------------------------------
function sineWav(seconds = 60, rate = 8000) {
  const n = seconds * rate;
  const buf = Buffer.alloc(44 + n * 2);
  buf.write("RIFF", 0);
  buf.writeUInt32LE(36 + n * 2, 4);
  buf.write("WAVEfmt ", 8);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(1, 22);
  buf.writeUInt32LE(rate, 24);
  buf.writeUInt32LE(rate * 2, 28);
  buf.writeUInt16LE(2, 32);
  buf.writeUInt16LE(16, 34);
  buf.write("data", 36);
  buf.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) {
    const t = i / rate;
    const env = 0.3 + 0.25 * Math.sin(t * 0.4);
    const v = Math.sin(2 * Math.PI * 220 * t) * env * (t % 0.5 < 0.08 ? 1 : 0.5);
    buf.writeInt16LE(Math.round(v * 12000), 44 + i * 2);
  }
  return buf;
}
const WAV = sineWav(120);
const TRACK_DURATION = 120;
function thumbSvg(colors, label) {
  const [a = "#d4ff3a", b = "#9d8cff"] = colors;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="540" height="960" viewBox="0 0 540 960"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${a}"/><stop offset="1" stop-color="${b}"/></linearGradient></defs><rect width="540" height="960" fill="url(#g)"/><text x="40" y="900" font-family="sans-serif" font-size="36" fill="#000">${label}</text></svg>`;
}

function sendMedia(req, res, buf, type) {
  const range = req.headers.range;
  const base = { "Content-Type": type, "Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff" };
  if (range) {
    const m = /bytes=(\d*)-(\d*)/.exec(range);
    let start = m && m[1] ? Number(m[1]) : 0;
    let end = m && m[2] ? Number(m[2]) : buf.length - 1;
    end = Math.min(end, buf.length - 1);
    if (start > end) start = 0;
    res.writeHead(206, { ...base, "Content-Range": `bytes ${start}-${end}/${buf.length}`, "Content-Length": end - start + 1 });
    res.end(buf.subarray(start, end + 1));
    return;
  }
  res.writeHead(200, { ...base, "Content-Length": buf.length });
  res.end(buf);
}

// ---- engine simulation ---------------------------------------------------------
function makeAnalysis(cid) {
  const peaks = Array.from({ length: 600 }, (_, i) => Math.min(1, Math.abs(Math.sin(i * 0.05) * 0.6 + Math.sin(i * 0.31) * 0.3) + 0.05));
  const energy = Array.from({ length: 240 }, (_, i) => Math.min(1, 0.3 + 0.5 * Math.abs(Math.sin(i / 30)) + (i > 120 && i < 170 ? 0.2 : 0)));
  // Estimated singing on the same hop grid: silent intro, verses and choruses, a short instrumental break.
  const hop = TRACK_DURATION / 240;
  const vocal_activity = Array.from({ length: 240 }, (_, i) => {
    const t = i * hop;
    if (t < 10 || (t > 86 && t < 92) || t > 114) return 0.02;
    return Math.round(Math.min(1, 0.55 + 0.4 * Math.abs(Math.sin(t / 3.1))) * 100) / 100;
  });
  const vocalShare = (a, b) => {
    const xs = vocal_activity.slice(Math.floor(a / hop), Math.ceil(b / hop));
    return xs.length ? xs.filter((v) => v >= 0.5).length / xs.length : 0;
  };
  const mk = (start, end, type, score, expl) => ({
    id: id(),
    start_s: start,
    end_s: end,
    segment_type: type,
    score,
    explanation: expl,
    score_components: {
      energy: score / 100,
      repetition: 0.6,
      onset_density: 0.5,
      vocal_presence: Math.round(vocalShare(start, end) * 100) / 100,
      distinctiveness: Math.round((1 - score / 200) * 100) / 100,
    },
  });
  const segs = [
    mk(60, 78, "CHORUS", 82, "Highest sustained energy and the most repeated section."),
    mk(42, 57, "BUILD_UP", 71, "Rising energy into the chorus; good for a tension-and-release edit."),
    mk(8, 22, "INTRO", 54, "Sparse opening with a clear rhythmic motif."),
  ];
  const c = db.campaigns.get(cid);
  const result = {
    analysis_version: "mock-1",
    track: { duration_s: TRACK_DURATION, sample_rate: 44100, channels: 2, codec: "pcm_s16le", container: "wav" },
    bpm: 122,
    bpm_confidence: 0.81,
    beats: [],
    onsets: [],
    energy_hop_s: TRACK_DURATION / 240,
    energy,
    waveform_peaks: peaks,
    sections: [
      { start_s: 0, end_s: 40, label: "A", repetition_group: 0, mean_energy: 0.4 },
      { start_s: 40, end_s: 60, label: "B", repetition_group: null, mean_energy: 0.6 },
      { start_s: 60, end_s: 90, label: "C", repetition_group: 1, mean_energy: 0.85 },
      { start_s: 90, end_s: 120, label: "A", repetition_group: 0, mean_energy: 0.45 },
    ],
    chorus_candidates: [],
    transitions: [],
    moods: ["energetic", "nocturnal"],
    energy_level: "high",
    vocal_activity,
    arousal: 0.72,
    valence: -0.25,
    lyrics: c?.lyrics
      ? {
          language: c.language || "und",
          themes: c.language === "ro" ? ["noapte", "dor"] : ["night", "escape"],
          emotional_tone: c.language === "ro" ? ["nostalgic"] : ["longing"],
          memorable_phrases: [c.lyrics.split("\n")[0].slice(0, 400)],
          narrative_opportunities: [],
          source: "manual",
          method: "heuristic",
        }
      : null,
    segments: segs,
    warnings: ["MOCK analysis: values are fixed fixtures from the dev mock server."],
  };
  db.analyses.set(cid, { campaign_id: cid, result, created_at: now() });
  for (const s of segs) {
    db.segments.set(s.id, { ...s, campaign_id: cid, user_adjusted: false, preview_url: `${P}/campaigns/${cid}/track/audio#t=${s.start_s},${s.end_s}` });
  }
}

const MOCK_PALETTES = [["#d4ff3a", "#101014", "#9d8cff"], ["#ff6b6b", "#1a1a2e"], ["#4ade80", "#0f172a", "#f4f3ef"]];

function makeConcept(cid, i, audiences, segs) {
  const f = FORMATS[i % FORMATS.length];
  const seg = segs[i % segs.length];
  const len = Math.min(15, seg.end_s - seg.start_s);
  const c = db.campaigns.get(cid);
  const hostile = c?.song_title.includes("<");
  return {
    id: id(),
    campaign_id: cid,
    title: hostile ? `<b>bold?</b> concept ${i + 1}` : `${f.name}: ${["Night drive", "Last train", "Rooftop"][i % 3]}`,
    format_id: f.id,
    audience_id: audiences[i % audiences.length].id,
    segment_id: seg.id,
    objective: c?.objective || "Grow awareness",
    opening_hook: hostile ? "<script>alert(1)</script>" : ["you know that feeling at 2am?", "pov: the chorus hits", "save this for the drive home"][i % 3],
    justification: "The excerpt's energy peak lines up with the format's payoff moment. (MOCK template text)",
    visual_direction: "Neon-lit city blur, slow push-ins, grain.",
    ...mockPalettes(c, i),
    scenes: [
      { index: 0, start_s: 0, end_s: len / 3, description: "Hook text over dark frame", visual_prompt: "dark city", on_screen_text: "wait for it", motion: "zoom_in", transition_in: "cut", asset_id: null },
      { index: 1, start_s: len / 3, end_s: (2 * len) / 3, description: "Build", visual_prompt: "lights", on_screen_text: null, motion: "pan_left", transition_in: "crossfade", asset_id: null },
      { index: 2, start_s: (2 * len) / 3, end_s: len, description: "Payoff on the chorus", visual_prompt: "burst", on_screen_text: hostile ? "<img src=x onerror=alert(1)>" : "this part", motion: "zoom_out", transition_in: "fade", asset_id: null },
    ],
    caption: hostile ? '<img src=x onerror=alert("caption")>' : "the chorus you didn't know you needed 🌃",
    hashtags: ["#newmusic", "#nightdrive", "#indie"],
    recommended_platform: "TIKTOK",
    asset_requirements: [],
    generation_mode: "DEMO_TEMPLATE",
    provider: "demo-templates",
    version: 1,
    stale_video: false,
    updated_at: now(),
  };
}

/**
 * Two options when the brief states a colour/mood cue, else only the music recommendation (like creative-3's
 * design). The default choice is the user's option when it exists.
 */
function mockPalettes(c, i) {
  const music = {
    source: "music_recommendation",
    colors: [["#1d2a6b", "#c2185b", "#f2c1d1"], ["#3b1f5c", "#e0457b", "#0e1020", "#f6d6e2"], ["#173a5e", "#d1495b", "#edae49"]][i % 3],
    rationale: "High arousal (0.72) → saturated; slightly negative valence (−0.25) → darker, bluer. (MOCK)",
  };
  const pref = c?.creative_preferences?.trim();
  if (!pref) return { palette: music.colors, palette_options: [music], palette_choice: "music_recommendation" };
  const user = { source: "user_override", colors: MOCK_PALETTES[i % 3], rationale: `From your brief: “${pref.slice(0, 60)}” (MOCK)` };
  return { palette: user.colors, palette_options: [music, user], palette_choice: "user_override" };
}

function makeConcepts(cid, count, replaceOnly = null) {
  const segs = [...db.segments.values()].filter((s) => s.campaign_id === cid);
  let audiences = db.audiences.get(cid);
  if (!audiences) {
    audiences = ["Late-night commuters", "Indie playlist diggers", "Gym-hour hype seekers"].map((label) => ({
      id: id(),
      label,
      interests: ["music discovery", "city life"],
      emotional_motivations: ["escape", "belonging"],
      suitable_format_ids: FORMATS.map((f) => f.id).slice(0, 3),
      recommended_platforms: ["TIKTOK", "INSTAGRAM_REELS"],
      rationale: "Matches the track's high, nocturnal energy. (MOCK template)",
      is_hypothesis: true,
      generation_mode: "DEMO_TEMPLATE",
    }));
    db.audiences.set(cid, audiences);
  }
  if (replaceOnly) {
    const old = db.concepts.get(replaceOnly);
    const fresh = makeConcept(cid, Math.floor(Math.random() * 5), audiences, segs);
    db.concepts.delete(replaceOnly);
    fresh.id = replaceOnly;
    fresh.version = (old?.version ?? 1) + 1;
    fresh.stale_video = latestVideos(cid).some((v) => v.concept_id === replaceOnly);
    db.concepts.set(replaceOnly, fresh);
    return;
  }
  for (let i = 0; i < count; i++) {
    const c = makeConcept(cid, i, audiences, segs);
    db.concepts.set(c.id, c);
  }
}

let renderCount = 0;
function renderVideo(conceptId, fail) {
  const c = db.concepts.get(conceptId);
  const vid = id();
  const ts = now();
  const v = {
    id: vid,
    campaign_id: c.campaign_id,
    concept_id: c.id,
    concept_version: c.version,
    status: fail ? "FAILED" : "READY",
    quality: "final",
    error_message: fail ? "Rendering stopped: the visual generator timed out (MOCK failure on first attempt). Retry the render." : null,
    probe: fail ? null : { width: 1080, height: 1920, fps: 30, duration_s: c.scenes[c.scenes.length - 1].end_s, video_codec: "h264", audio_codec: "aac", has_audio: true, size_bytes: 4_200_000 },
    used_assets: fail
      ? []
      : c.scenes.map((s) => ({
          scene_index: s.index,
          source: "LOCAL_PROCEDURAL",
          provider: "local-procedural",
          license: "Generated locally (no third-party rights)",
          attribution: null,
          // Hostile fixture: the real contract rejects this; the UI must never render it as a link.
          source_url: s.index === 0 && c.title.includes("<") ? "javascript:alert('source_url')" : null,
          asset_id: null,
        })),
    // Alternate videos carry a provider warning like the real backend can (round 4: shown in full, never truncated).
    generation_summary: fail
      ? null
      : renderCount++ % 2
        ? "Local procedural visuals + FFmpeg (no generative AI) — MOCK. AI images unavailable: provider quota or billing; local visuals were used instead."
        : "Local procedural visuals + FFmpeg (no generative AI) — MOCK",
    evaluation: fail
      ? null
      : {
          overall_score: 60 + (c.title.length % 25),
          dimensions: [
            { dimension: "hook_clarity", label: "Hook clarity", score: 72, explanation: "Hook text appears in the first second.", method: "heuristic" },
            { dimension: "audio_visual_sync", label: "Beat sync", score: 64, explanation: "Cuts land near detected beats.", method: "deterministic" },
            { dimension: "technical_quality", label: "Technical quality", score: 90, explanation: "1080×1920, 30 fps, audio present.", method: "deterministic" },
          ],
          strengths: ["Clear hook"],
          weaknesses: ["Visuals are abstract"],
          recommendations: ["Add a performance clip if you have one"],
          mode: "heuristic",
          disclaimer: DISCLAIMER,
        },
    stream_url: fail ? null : `${P}/videos/${vid}/stream`,
    download_url: fail ? null : `${P}/videos/${vid}/download`,
    thumbnail_url: fail ? null : `${P}/videos/${vid}/thumbnail`,
    render_seconds: fail ? null : 3.8,
    created_at: ts,
    updated_at: ts,
  };
  db.videos.set(vid, v);
  c.stale_video = false;
  return v;
}

function newJob(cid, type, target = null, parent = null) {
  const j = {
    id: id(),
    campaign_id: cid,
    type,
    status: "QUEUED",
    progress: 0,
    stage: "Queued",
    target_id: target,
    parent_job_id: parent,
    attempt: 1,
    max_attempts: 2,
    error_code: null,
    error_message: null,
    retryable: false,
    created_at: now(),
    started_at: null,
    finished_at: null,
  };
  db.jobs.set(j.id, j);
  return j;
}

const DURATION_MS = { ANALYZE: 3500, GENERATE_CONCEPTS: 3000, REGENERATE_CONCEPT: 2000, RENDER_VIDEO: 4000, RUN_PIPELINE: 0 };
const STAGES = {
  ANALYZE: ["Decoding audio", "Tracking beats", "Measuring energy", "Scoring excerpts"],
  GENERATE_CONCEPTS: ["Building audience hypotheses", "Matching formats", "Writing storyboards"],
  REGENERATE_CONCEPT: ["Writing a distinct concept"],
  RENDER_VIDEO: ["Preparing visuals", "Rendering", "Evaluating"],
};

function setStatus(cid, status, message = null) {
  const c = db.campaigns.get(cid);
  if (c) Object.assign(c, { status, status_message: message, updated_at: now() });
}

function finishCampaign(cid) {
  const vids = latestVideos(cid);
  const ok = vids.filter((v) => v.status === "READY").length;
  if (ok === vids.length && ok > 0) setStatus(cid, "COMPLETED");
  else if (ok > 0) setStatus(cid, "PARTIALLY_COMPLETED", `${vids.length - ok} video(s) failed. Retry them from the studio.`);
  else setStatus(cid, "FAILED", "No video could be rendered. Retry the failed renders.");
}

function tick() {
  const t = Date.now();
  for (const j of db.jobs.values()) {
    if (j.status === "QUEUED") {
      if (j.parent_job_id && j._waitFor && db.jobs.get(j._waitFor)?.status !== "SUCCEEDED") continue;
      j.status = "RUNNING";
      j.started_at = now();
      j._t0 = t;
      if (j.type === "ANALYZE") setStatus(j.campaign_id, "ANALYZING");
      if (j.type === "GENERATE_CONCEPTS") setStatus(j.campaign_id, "GENERATING_CONCEPTS");
      if (j.type === "RENDER_VIDEO") setStatus(j.campaign_id, "RENDERING");
    }
    if (j.status !== "RUNNING" || j.type === "RUN_PIPELINE") continue;
    const dur = DURATION_MS[j.type];
    const p = Math.min(1, (t - j._t0) / dur);
    j.progress = Math.round(p * 100) / 100;
    const stages = STAGES[j.type];
    j.stage = stages[Math.min(stages.length - 1, Math.floor(p * stages.length))];
    if (p < 1) continue;
    // complete
    j.finished_at = now();
    j.progress = 1;
    j.stage = "Done";
    const cid = j.campaign_id;
    if (j.type === "ANALYZE") {
      makeAnalysis(cid);
      j.status = "SUCCEEDED";
      setStatus(cid, "ANALYSIS_COMPLETE");
    } else if (j.type === "GENERATE_CONCEPTS") {
      const c = db.campaigns.get(cid);
      makeConcepts(cid, j._count || c.desired_video_count);
      j.status = "SUCCEEDED";
      setStatus(cid, "CONCEPTS_READY");
    } else if (j.type === "REGENERATE_CONCEPT") {
      makeConcepts(cid, 0, j.target_id);
      j.status = "SUCCEEDED";
    } else if (j.type === "RENDER_VIDEO") {
      const n = (db.renderAttempts.get(j.target_id) || 0) + 1;
      db.renderAttempts.set(j.target_id, n);
      const concepts = [...db.concepts.values()].filter((x) => x.campaign_id === cid);
      const fail = n === 1 && concepts.length >= 3 && concepts[2].id === j.target_id; // deterministic demo failure
      renderVideo(j.target_id, fail);
      if (fail) {
        j.status = "FAILED";
        j.error_code = "render_failed";
        j.error_message = "The visual generator timed out (MOCK). Retry to render again.";
        j.retryable = true;
      } else j.status = "SUCCEEDED";
      const active = [...db.jobs.values()].some((x) => x.campaign_id === cid && x.type === "RENDER_VIDEO" && (x.status === "QUEUED" || x.status === "RUNNING"));
      if (!active) finishCampaign(cid);
    }
  }
  // Pipeline parents: advance through stages.
  for (const j of db.jobs.values()) {
    if (j.type !== "RUN_PIPELINE" || (j.status !== "RUNNING" && j.status !== "QUEUED")) continue;
    const kids = [...db.jobs.values()].filter((k) => k.parent_job_id === j.id);
    const cid = j.campaign_id;
    const anyActive = kids.some((k) => k.status === "QUEUED" || k.status === "RUNNING");
    if (anyActive) {
      j.progress = Math.round((kids.filter((k) => k.status === "SUCCEEDED").length / Math.max(kids.length + 1, 1)) * 100) / 100;
      j.stage = kids.find((k) => k.status === "RUNNING")?.stage ?? j.stage;
      continue;
    }
    if (kids.some((k) => k.status === "FAILED" && k.type !== "RENDER_VIDEO")) {
      Object.assign(j, { status: "FAILED", finished_at: now(), error_code: "stage_failed", error_message: "A pipeline stage failed.", retryable: true });
      setStatus(cid, "FAILED", "A pipeline stage failed. Retry it from the Processing tab.");
      continue;
    }
    if (!db.analyses.has(cid)) newJob(cid, "ANALYZE", null, j.id);
    else if (![...db.concepts.values()].some((x) => x.campaign_id === cid)) newJob(cid, "GENERATE_CONCEPTS", null, j.id);
    else {
      const have = new Set(latestVideos(cid).filter((v) => v.status === "READY" || kids.some((k) => k.target_id === v.concept_id)).map((v) => v.concept_id));
      const missing = [...db.concepts.values()].filter((x) => x.campaign_id === cid && !have.has(x.id));
      if (missing.length) missing.forEach((x) => newJob(cid, "RENDER_VIDEO", x.id, j.id));
      else Object.assign(j, { status: "SUCCEEDED", progress: 1, stage: "Done", finished_at: now() });
    }
    if (j.status === "QUEUED") Object.assign(j, { status: "RUNNING", started_at: now() });
  }
}
setInterval(tick, 250);

// ---- seed ------------------------------------------------------------------------
function createCampaign(body) {
  const c = {
    id: id(),
    song_title: body.song_title,
    artist_name: body.artist_name,
    genre: body.genre ?? null,
    language: body.language ?? null,
    objective: body.objective ?? null,
    target_platforms: body.target_platforms ?? ["TIKTOK"],
    audience_notes: body.audience_notes ?? null,
    creative_preferences: body.creative_preferences ?? null,
    lyrics: body.lyrics ?? null,
    desired_video_count: body.desired_video_count ?? 3,
    external_providers_consent: !!body.external_providers_consent,
    status: "DRAFT",
    status_message: null,
    created_at: now(),
    updated_at: now(),
  };
  db.campaigns.set(c.id, c);
  return c;
}
function attachTrack(cid, name = "track.wav") {
  db.tracks.set(cid, {
    id: id(),
    campaign_id: cid,
    original_filename: name,
    info: { duration_s: TRACK_DURATION, sample_rate: 44100, channels: 2, codec: "pcm_s16le", container: "wav" },
    audio_url: `${P}/campaigns/${cid}/track/audio`,
    created_at: now(),
  });
  setStatus(cid, "TRACK_UPLOADED");
}
{
  const xss = createCampaign({
    song_title: "<img src=x onerror=alert(1)>",
    artist_name: "<script>alert('artist')</script>",
    lyrics: "<b>not bold</b>\nsecond line",
    desired_video_count: 3,
  });
  attachTrack(xss.id, "<svg onload=alert(1)>.wav");
  const job = newJob(xss.id, "RUN_PIPELINE");
  job.status = "RUNNING";
  job.started_at = now();
}
{
  // Romanian campaign: lyrics with comma-below and cedilla diacritics, a stated colour preference (→ two palettes).
  const ro = createCampaign({
    song_title: "Lumini de oraș",
    artist_name: "Ștefania Țăranu",
    genre: "pop",
    language: "ro",
    creative_preferences: "culori neon, întuneric, vibe de noapte",
    lyrics:
      "Luminile orașului mă cheamă\nȘi nu mă mai întorc acasă\nÎn noaptea asta sunt doar eu\nȚine-mă de mână până-n zori\nLuminile orașului mă cheamă\nŞi inima îmi bate tare (cu sedilă)\nÎn noaptea asta sunt doar eu",
    desired_video_count: 2,
  });
  attachTrack(ro.id, "lumini.wav");
  const job = newJob(ro.id, "RUN_PIPELINE");
  job.status = "RUNNING";
  job.started_at = now();
}
{
  // No lyrics.
  const nl = createCampaign({ song_title: "City Lights (no lyrics given)", artist_name: "Mock Artist", desired_video_count: 1 });
  attachTrack(nl.id, "city.wav");
  const job = newJob(nl.id, "RUN_PIPELINE");
  job.status = "RUNNING";
  job.started_at = now();
}

// ---- router ------------------------------------------------------------------------
const H = "[a-f0-9]{32}";
const routes = [];
const route = (method, pattern, fn) => routes.push({ method, re: new RegExp(`^${P}${pattern}$`), fn });

route("GET", "/health", (_q, res) => send(res, 200, { status: "ok", version: "mock", demo_mode: true }));
route("GET", "/capabilities", (_q, res) =>
  send(res, 200, {
    demo_mode: true,
    auth: "none-local-only",
    paid_generation_enabled: false,
    providers: PROVIDERS,
    limits: { max_upload_size_mb: 50, max_audio_duration_seconds: 600, max_campaign_videos: 5, max_concurrent_jobs: 2 },
    notices: ["MOCK API — dev only. Demo mode: concepts come from deterministic templates."],
  }),
);
route("GET", "/formats", (_q, res) => send(res, 200, FORMATS));
route("GET", "/campaigns", (_q, res) =>
  send(res, 200, { items: [...db.campaigns.values()].sort((a, b) => (a.created_at < b.created_at ? 1 : -1)).map((c) => stripInternal(campaignOut(c))) }),
);
route("POST", "/campaigns", async (req, res) => {
  const b = await readJson(req);
  if (!b.song_title || !b.artist_name) return err(res, 422, "validation_error", "song_title and artist_name are required.");
  send(res, 201, stripInternal(campaignOut(createCampaign(b))));
});
route("GET", `/campaigns/(${H})`, (_q, res, [cid]) => {
  const c = db.campaigns.get(cid);
  return c ? send(res, 200, stripInternal(campaignOut(c))) : err(res, 404, "not_found", "Not found.");
});
route("PATCH", `/campaigns/(${H})`, async (req, res, [cid]) => {
  const c = db.campaigns.get(cid);
  if (!c) return err(res, 404, "not_found", "Not found.");
  Object.assign(c, await readJson(req), { updated_at: now() });
  send(res, 200, stripInternal(campaignOut(c)));
});
route("DELETE", `/campaigns/(${H})`, (_q, res, [cid]) => {
  if (!db.campaigns.has(cid)) return err(res, 404, "not_found", "Not found.");
  if ([...db.jobs.values()].some((j) => j.campaign_id === cid && j.status === "RUNNING" && j.type !== "RUN_PIPELINE"))
    return err(res, 409, "conflict", "This campaign has running jobs. Wait for them to finish or cancel them first.");
  db.campaigns.delete(cid);
  for (const m of [db.jobs, db.videos, db.concepts, db.segments, db.assets]) for (const [k, v] of m) if (v.campaign_id === cid) m.delete(k);
  db.tracks.delete(cid);
  db.analyses.delete(cid);
  res.writeHead(204).end();
});
route("POST", `/campaigns/(${H})/track`, async (req, res, [cid]) => {
  if (!db.campaigns.has(cid)) return err(res, 404, "not_found", "Not found.");
  if (!(req.headers["content-type"] || "").startsWith("multipart/form-data")) return err(res, 415, "unsupported_media_type", "Upload must be multipart/form-data.");
  await readBody(req);
  attachTrack(cid);
  send(res, 201, db.tracks.get(cid));
});
route("GET", `/campaigns/(${H})/track`, (_q, res, [cid]) => (db.tracks.has(cid) ? send(res, 200, db.tracks.get(cid)) : err(res, 404, "not_found", "No track.")));
route("GET", `/campaigns/(${H})/track/audio`, (req, res, [cid]) => (db.tracks.has(cid) ? sendMedia(req, res, WAV, "audio/wav") : err(res, 404, "not_found", "No track.")));
route("POST", `/campaigns/(${H})/assets`, async (req, res, [cid]) => {
  if (!db.campaigns.has(cid)) return err(res, 404, "not_found", "Not found.");
  await readBody(req);
  const a = { id: id(), campaign_id: cid, kind: "IMAGE", original_filename: "upload.jpg", width: 1080, height: 1920, duration_s: null, content_url: "", created_at: now() };
  a.content_url = `${P}/assets/${a.id}/content`;
  db.assets.set(a.id, a);
  send(res, 201, a);
});
route("GET", `/campaigns/(${H})/assets`, (_q, res, [cid]) => send(res, 200, { items: [...db.assets.values()].filter((a) => a.campaign_id === cid) }));
route("DELETE", `/assets/(${H})`, (_q, res, [aid]) => (db.assets.delete(aid) ? res.writeHead(204).end() : err(res, 404, "not_found", "Not found.")));
route("POST", `/campaigns/(${H})/analyze`, (_q, res, [cid]) => {
  if (!db.tracks.has(cid)) return err(res, 409, "conflict", "Upload a track first.");
  send(res, 202, jobOut(newJob(cid, "ANALYZE")));
});
route("GET", `/campaigns/(${H})/analysis`, (_q, res, [cid]) => (db.analyses.has(cid) ? send(res, 200, db.analyses.get(cid)) : err(res, 404, "not_found", "Analysis not available yet.")));
route("GET", `/campaigns/(${H})/segments`, (_q, res, [cid]) =>
  send(res, 200, { items: [...db.segments.values()].filter((s) => s.campaign_id === cid).sort((a, b) => b.score - a.score) }),
);
function segWrite(b) {
  const s = Number(b.start_s), e = Number(b.end_s);
  if (!Number.isFinite(s) || !Number.isFinite(e) || s < 0 || e > TRACK_DURATION || e - s < 5 || e - s > 30) return null;
  return [s, e];
}
route("POST", `/campaigns/(${H})/segments`, async (req, res, [cid]) => {
  const w = segWrite(await readJson(req));
  if (!w) return err(res, 422, "validation_error", "Excerpts must be 5–30 seconds long and inside the track.");
  const s = { id: id(), campaign_id: cid, start_s: w[0], end_s: w[1], segment_type: "CUSTOM", score: 58, explanation: "Custom excerpt chosen by you; scored by the same heuristics. (MOCK)", score_components: { energy: 0.55 }, user_adjusted: true, preview_url: `${P}/campaigns/${cid}/track/audio#t=${w[0]},${w[1]}` };
  db.segments.set(s.id, s);
  send(res, 201, s);
});
route("PATCH", `/segments/(${H})`, async (req, res, [sid]) => {
  const s = db.segments.get(sid);
  if (!s) return err(res, 404, "not_found", "Not found.");
  const w = segWrite(await readJson(req));
  if (!w) return err(res, 422, "validation_error", "Excerpts must be 5–30 seconds long and inside the track.");
  Object.assign(s, { start_s: w[0], end_s: w[1], user_adjusted: true, score: Math.max(30, s.score - 3), preview_url: `${P}/campaigns/${s.campaign_id}/track/audio#t=${w[0]},${w[1]}` });
  for (const c of db.concepts.values()) if (c.segment_id === sid && latestVideos(c.campaign_id).some((v) => v.concept_id === c.id)) c.stale_video = true;
  send(res, 200, s);
});
route("DELETE", `/segments/(${H})`, (_q, res, [sid]) => {
  if ([...db.concepts.values()].some((c) => c.segment_id === sid)) return err(res, 409, "conflict", "This excerpt is used by a concept and can't be deleted.");
  return db.segments.delete(sid) ? res.writeHead(204).end() : err(res, 404, "not_found", "Not found.");
});
route("POST", `/campaigns/(${H})/concepts`, async (req, res, [cid]) => {
  if (!db.analyses.has(cid)) return err(res, 409, "conflict", "Analyze the track first.");
  const b = await readJson(req);
  if (b.replace_existing) for (const [k, v] of db.concepts) if (v.campaign_id === cid) db.concepts.delete(k);
  const j = newJob(cid, "GENERATE_CONCEPTS");
  j._count = b.count;
  send(res, 202, jobOut(j));
});
route("GET", `/campaigns/(${H})/concepts`, (_q, res, [cid]) => {
  const concepts = [...db.concepts.values()].filter((c) => c.campaign_id === cid);
  const used = new Set(concepts.map((c) => c.format_id));
  send(res, 200, { audiences: db.audiences.get(cid) ?? [], concepts, formats: FORMATS.filter((f) => used.has(f.id)) });
});
route("GET", `/concepts/(${H})`, (_q, res, [xid]) => (db.concepts.has(xid) ? send(res, 200, db.concepts.get(xid)) : err(res, 404, "not_found", "Not found.")));
route("PATCH", `/concepts/(${H})`, async (req, res, [xid]) => {
  const c = db.concepts.get(xid);
  if (!c) return err(res, 404, "not_found", "Not found.");
  const b = await readJson(req);
  const allowed = ["title", "opening_hook", "caption", "hashtags", "visual_direction", "palette", "palette_choice", "segment_id", "scenes"];
  for (const k of Object.keys(b)) if (!allowed.includes(k)) return err(res, 422, "validation_error", `Unknown field: ${k}`);
  if (b.hashtags && !b.hashtags.every((h) => /^#[^\s#]{1,48}$/.test(h))) return err(res, 422, "validation_error", "Invalid hashtag.");
  const { palette, palette_choice, ...rest } = b;
  if (palette !== undefined) {
    if (!Array.isArray(palette) || palette.length < 2 || palette.length > 4 || !palette.every((x) => /^#[0-9a-fA-F]{6}$/.test(x)))
      return err(res, 422, "validation_error", "palette must be 2–4 #RRGGBB colours.");
    const user = { source: "user_override", colors: palette, rationale: "Picked by you. (MOCK)" };
    c.palette_options = [...(c.palette_options ?? []).filter((o) => o.source !== "user_override"), user];
    c.palette_choice = "user_override";
    c.palette = palette;
  } else if (palette_choice !== undefined) {
    const opt = (c.palette_options ?? []).find((o) => o.source === palette_choice);
    if (!opt) return err(res, 422, "validation_error", "That palette option does not exist on this concept.");
    c.palette_choice = palette_choice;
    c.palette = opt.colors;
  }
  // Only a palette change keeps the generation mode (it is not a copy edit); text edits mark it USER_EDITED.
  const textEdit = Object.keys(rest).length > 0;
  Object.assign(c, rest, { version: c.version + 1, updated_at: now() }, textEdit ? { generation_mode: "USER_EDITED" } : {});
  c.stale_video = latestVideos(c.campaign_id).some((v) => v.concept_id === c.id);
  send(res, 200, c);
});
route("POST", `/concepts/(${H})/regenerate`, (_q, res, [xid]) => {
  const c = db.concepts.get(xid);
  if (!c) return err(res, 404, "not_found", "Not found.");
  send(res, 202, jobOut(newJob(c.campaign_id, "REGENERATE_CONCEPT", xid)));
});
function activeFor(type, target) {
  return [...db.jobs.values()].find((j) => j.type === type && j.target_id === target && (j.status === "QUEUED" || j.status === "RUNNING"));
}
route("POST", `/concepts/(${H})/render`, (_q, res, [xid]) => {
  const c = db.concepts.get(xid);
  if (!c) return err(res, 404, "not_found", "Not found.");
  const existing = activeFor("RENDER_VIDEO", xid);
  if (existing) return send(res, 200, jobOut(existing));
  send(res, 202, jobOut(newJob(c.campaign_id, "RENDER_VIDEO", xid)));
});
route("POST", `/campaigns/(${H})/videos`, (_q, res, [cid]) => {
  const ready = new Set(latestVideos(cid).filter((v) => v.status === "READY").map((v) => v.concept_id));
  const jobs = [...db.concepts.values()].filter((c) => c.campaign_id === cid && (!ready.has(c.id) || c.stale_video)).map((c) => activeFor("RENDER_VIDEO", c.id) ?? newJob(cid, "RENDER_VIDEO", c.id));
  send(res, 202, { items: jobs.map(jobOut) });
});
route("GET", `/campaigns/(${H})/videos`, (_q, res, [cid]) => send(res, 200, { items: latestVideos(cid) }));
route("GET", `/videos/(${H})`, (_q, res, [vid]) => (db.videos.has(vid) ? send(res, 200, db.videos.get(vid)) : err(res, 404, "not_found", "Not found.")));
route("GET", `/videos/(${H})/thumbnail`, (req, res, [vid]) => {
  const v = db.videos.get(vid);
  if (!v) return err(res, 404, "not_found", "Not found.");
  const c = db.concepts.get(v.concept_id);
  sendMedia(req, res, Buffer.from(thumbSvg(c?.palette ?? [], "MOCK")), "image/svg+xml");
});
for (const kind of ["stream", "download"]) {
  route("GET", `/videos/(${H})/${kind}`, (req, res, [vid]) => {
    if (!db.videos.has(vid) || !VIDEO_FILE) return err(res, 404, "not_found", "Mock server has no video file (set MOCK_VIDEO_FILE).");
    const buf = fs.readFileSync(VIDEO_FILE);
    if (kind === "download") res.setHeader("Content-Disposition", 'attachment; filename="soundseed-mock.mp4"');
    sendMedia(req, res, buf, "video/mp4");
  });
}
route("POST", `/campaigns/(${H})/run`, (_q, res, [cid]) => {
  if (!db.campaigns.has(cid)) return err(res, 404, "not_found", "Not found.");
  if (!db.tracks.has(cid)) return err(res, 409, "conflict", "Upload a track first.");
  const existing = [...db.jobs.values()].find((j) => j.campaign_id === cid && j.type === "RUN_PIPELINE" && (j.status === "QUEUED" || j.status === "RUNNING"));
  if (existing) return send(res, 200, jobOut(existing));
  send(res, 202, jobOut(newJob(cid, "RUN_PIPELINE")));
});
route("GET", `/campaigns/(${H})/jobs`, (req, res, [cid]) => {
  const active = new URL(req.url, "http://x").searchParams.get("active");
  let items = [...db.jobs.values()].filter((j) => j.campaign_id === cid);
  if (active === "true") items = items.filter((j) => j.status === "QUEUED" || j.status === "RUNNING");
  items.sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0));
  send(res, 200, { items: items.map(jobOut) });
});
route("GET", `/jobs/(${H})`, (_q, res, [jid]) => (db.jobs.has(jid) ? send(res, 200, jobOut(db.jobs.get(jid))) : err(res, 404, "not_found", "Not found.")));
route("POST", `/jobs/(${H})/retry`, (_q, res, [jid]) => {
  const j = db.jobs.get(jid);
  if (!j) return err(res, 404, "not_found", "Not found.");
  if (j.status !== "FAILED" && j.status !== "CANCELED") return err(res, 409, "conflict", "Only failed or canceled jobs can be retried.");
  const n = newJob(j.campaign_id, j.type, j.target_id, null);
  n.attempt = j.attempt + 1;
  send(res, 202, jobOut(n));
});
route("POST", `/jobs/(${H})/cancel`, (_q, res, [jid]) => {
  const j = db.jobs.get(jid);
  if (!j) return err(res, 404, "not_found", "Not found.");
  if (j.status === "QUEUED" || j.status === "RUNNING") Object.assign(j, { status: "CANCELED", finished_at: now(), stage: "Canceled" });
  send(res, 200, jobOut(j));
});
route("GET", `/campaigns/(${H})/report`, (_q, res, [cid]) => {
  const vids = latestVideos(cid);
  if (!vids.length) return err(res, 409, "conflict", "The report is available after the first video has been attempted.");
  const concepts = [...db.concepts.values()].filter((c) => c.campaign_id === cid);
  const order = concepts
    .map((c) => ({ c, v: vids.find((v) => v.concept_id === c.id) }))
    .sort((a, b) => (b.v?.evaluation?.overall_score ?? -1) - (a.v?.evaluation?.overall_score ?? -1))
    .map(({ c, v }, i) => ({ concept_id: c.id, title: c.title, overall_score: v?.evaluation?.overall_score ?? null, rendered: v?.status === "READY", test_priority: i + 1, reasoning: v?.status === "READY" ? "Highest heuristic review score first. (MOCK)" : "Not rendered yet." }));
  send(res, 200, {
    campaign_id: cid,
    report: {
      concepts_total: concepts.length,
      videos_ready: vids.filter((v) => v.status === "READY").length,
      videos_failed: vids.filter((v) => v.status === "FAILED").length,
      diversity_score: 68,
      diversity_explanation: "Concepts use different formats and excerpts. (MOCK)",
      processing_seconds: 17.3,
      provider_usage: [],
      recommended_testing_order: order,
      assumptions: ["Scores are heuristics computed from the rendered file and the brief. (MOCK)"],
      disclaimer: DISCLAIMER,
    },
    generated_at: now(),
  });
});

const server = http.createServer(async (req, res) => {
  const origin = req.headers.origin;
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Cross-Origin-Resource-Policy", "same-site");
  if (origin && ALLOWED_ORIGINS.has(origin)) {
    res.setHeader("Access-Control-Allow-Origin", origin);
    res.setHeader("Vary", "Origin");
    res.setHeader("Access-Control-Allow-Methods", "GET,POST,PATCH,PUT,DELETE,OPTIONS");
    res.setHeader("Access-Control-Allow-Headers", "Content-Type,X-Soundseed-Client,Idempotency-Key,Range");
    res.setHeader("Access-Control-Expose-Headers", "Content-Range,Accept-Ranges,Content-Disposition");
  }
  try {
    if (req.method === "OPTIONS") return res.writeHead(204).end();
    if (["POST", "PUT", "PATCH", "DELETE"].includes(req.method)) {
      if (req.headers["x-soundseed-client"] !== "web") return err(res, 403, "forbidden_client", "Missing client header.");
      if (origin !== undefined && !ALLOWED_ORIGINS.has(origin)) return err(res, 403, "forbidden_origin", "Origin not allowed.");
    }
    const path = new URL(req.url, "http://x").pathname;
    for (const r of routes) {
      if (r.method !== req.method) continue;
      const m = r.re.exec(path);
      if (m) return await r.fn(req, res, m.slice(1));
    }
    err(res, 404, "not_found", "Not found.");
  } catch (e) {
    if (e && e.status === 413) return err(res, 413, "payload_too_large", "The file is too large.");
    if (e && e.status === 400) return err(res, 400, "bad_request", "Malformed JSON.");
    console.error("[mock-api] error:", e && e.message);
    err(res, 500, "internal_error", "Mock server error.");
  }
});
server.listen(PORT, HOST, () => {
  console.log(`[mock-api] DEV-ONLY mock of the Soundseed API on http://${HOST}:${PORT}${P} (in-memory, synthetic data)`);
});
