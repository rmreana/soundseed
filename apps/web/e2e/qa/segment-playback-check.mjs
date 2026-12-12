#!/usr/bin/env node
/**
 * Segment playback check (frontend-3, round 3) — drives the REAL Music tab against the REAL API with headless
 * Chrome over the DevTools protocol (no dependencies; CDP plumbing copied from qa-browser-check.mjs) and
 * measures per-excerpt playback: start position, stop position at end_s, pause/resume, exclusivity, waveform
 * region click, boundary edit while playing, playhead and highlight. Screenshots are written to OUT.
 *
 * Usage (servers must already run on spare ports):
 *   WEB=http://127.0.0.1:3016 API=http://127.0.0.1:8016 TRACK=/abs/path/soundseed-demo-track.wav \
 *   OUT=/abs/scratch/dir node apps/web/e2e/qa/segment-playback-check.mjs
 * Exit code 0 = all checks passed; 1 = at least one failed (details in the JSON summary).
 */
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const WEB = process.env.WEB ?? "http://127.0.0.1:3016";
const API = process.env.API ?? "http://127.0.0.1:8016";
const TRACK = process.env.TRACK;
const OUT = process.env.OUT ?? tmpdir();
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const TIMEOUT_MS = Number(process.env.TIMEOUT_MS ?? 600_000);
if (!TRACK) throw new Error("TRACK=<absolute path to an audio file> is required");
for (const u of [WEB, API]) {
  const h = new URL(u).hostname;
  if (!["127.0.0.1", "localhost", "[::1]"].includes(h)) throw new Error(`refusing non-loopback target ${u}`);
}

const results = [];
const check = (name, pass, detail = undefined) => {
  results.push({ name, pass: !!pass, ...(detail === undefined ? {} : { detail }) });
  console.error(`${pass ? "PASS" : "FAIL"} ${name}${detail === undefined ? "" : ` ${JSON.stringify(detail)}`}`);
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---- Chrome + CDP plumbing ------------------------------------------------------------------------
const profile = mkdtempSync(join(tmpdir(), "qa-chrome-"));
const chrome = spawn(
  CHROME,
  ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
    "--no-default-browser-check", "--disable-extensions", "--mute-audio", "--window-size=1280,1600",
    "--autoplay-policy=no-user-gesture-required", "about:blank"],
  { stdio: ["ignore", "ignore", "pipe"] },
);
const wsUrl = await new Promise((resolve, reject) => {
  let buf = "";
  const t = setTimeout(() => reject(new Error("Chrome did not start")), 30_000);
  chrome.stderr.on("data", (d) => {
    buf += d.toString();
    const m = buf.match(/DevTools listening on (ws:\/\/\S+)/);
    if (m) {
      clearTimeout(t);
      resolve(m[1]);
    }
  });
  chrome.on("exit", (code) => reject(new Error(`Chrome exited early (${code})`)));
});

const ws = new WebSocket(wsUrl);
await new Promise((r, j) => {
  ws.onopen = r;
  ws.onerror = j;
});
let nextId = 1;
const pending = new Map();
const listeners = [];
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) reject(new Error(`${msg.error.message}`));
    else resolve(msg.result);
  } else if (msg.method) {
    for (const l of listeners) l(msg);
  }
};
const send = (method, params = {}, sessionId = undefined) =>
  new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
  });

const { targetId } = await send("Target.createTarget", { url: "about:blank" });
const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
const S = (method, params) => send(method, params, sessionId);

const dialogs = [];
const consoleErrors = [];
listeners.push((m) => {
  if (m.sessionId !== sessionId) return;
  if (m.method === "Page.javascriptDialogOpening") {
    dialogs.push(m.params.message);
    S("Page.handleJavaScriptDialog", { accept: false }).catch(() => {});
  }
  if (m.method === "Runtime.exceptionThrown") consoleErrors.push(m.params.exceptionDetails?.text ?? "exception");
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error")
    consoleErrors.push(m.params.args.map((a) => a.value ?? a.description ?? "").join(" ").slice(0, 300));
  if (m.method === "Log.entryAdded" && m.params.entry.level === "error")
    consoleErrors.push(`${m.params.entry.source}: ${m.params.entry.text} ${m.params.entry.url ?? ""}`.slice(0, 300));
});
await S("Page.enable");
await S("Runtime.enable");
await S("DOM.enable");
await S("Log.enable");

const evaluate = async (expression) => {
  const r = await S("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(`page eval failed: ${r.exceptionDetails.text}`);
  return r.result.value;
};
const waitFor = async (expression, ms = 30_000, label = expression) => {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try {
      const v = await evaluate(expression);
      if (v) return v;
    } catch {
      /* page navigating */
    }
    await sleep(250);
  }
  throw new Error(`timed out waiting for ${label}`);
};
const navigate = async (url) => {
  await S("Page.navigate", { url });
  await waitFor("document.readyState === 'complete'", 30_000, `load ${url}`);
};
const screenshot = async (name) => {
  const { data } = await S("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
  const p = join(OUT, `${name}.png`);
  writeFileSync(p, Buffer.from(data, "base64"));
  return p;
};

// Sets a React-controlled input/textarea found by its <label> text.
const SET_BY_LABEL = `(label, value) => {
  const l = [...document.querySelectorAll('label')].find((x) => x.textContent.trim().startsWith(label));
  if (!l) throw new Error('no label ' + label);
  const el = document.getElementById(l.htmlFor);
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
  return el.value === value;
}`;

const clickTab = (re) =>
  evaluate(`(() => { const t = [...document.querySelectorAll('[role=tab]')].find(x => ${re}.test(x.textContent)); t && t.click(); return !!t; })()`);

// Installs a pause() spy on the shared <audio> (records currentTime at the moment the controller stops it) and
// returns a sampler that follows one excerpt for `ms` milliseconds.
const INSTRUMENT = `(() => {
  const a = document.querySelector('audio');
  if (!a) return false;
  if (!a.__spy) {
    const orig = a.pause.bind(a);
    a.__pauseLog = [];
    a.pause = () => { a.__pauseLog.push(a.currentTime); orig(); };
    a.__spy = true;
  }
  return true;
})()`;

const SAMPLE = (id, ms) => `new Promise((resolve) => {
  const a = document.querySelector('audio');
  a.__pauseLog = [];
  const t0 = performance.now();
  let first = null, maxT = 0, playheadMoves = 0, lastLeft = null, regionHighlighted = false, cardHighlighted = false;
  let othersDimmed = false;
  const step = () => {
    if (first === null && !a.paused && a.readyState >= 2) first = a.currentTime;
    if (!a.paused) maxT = Math.max(maxT, a.currentTime);
    const ph = document.querySelector('[data-playhead]');
    if (ph) { if (lastLeft !== null && ph.style.left !== lastLeft) playheadMoves++; lastLeft = ph.style.left; }
    const reg = document.querySelector('[data-region-id="${id}"]');
    if (reg && reg.dataset.playing) regionHighlighted = true;
    const others = [...document.querySelectorAll('[data-region-id]')].filter((r) => r.dataset.regionId !== '${id}');
    if (others.length && others.every((r) => r.className.includes('opacity-45'))) othersDimmed = true;
    const card = document.querySelector('[data-excerpt-id="${id}"]');
    if (card && card.dataset.playing) cardHighlighted = true;
    if ((a.paused && first !== null) || performance.now() - t0 > ${ms}) {
      const btn = document.querySelector('[data-excerpt-play="${id}"]');
      resolve({ first, maxT, final: a.currentTime, paused: a.paused, pauseLog: a.__pauseLog.slice(), playheadMoves,
        regionHighlighted, cardHighlighted, othersDimmed, ariaPressedAfter: btn && btn.getAttribute('aria-pressed'),
        elapsedText: card && card.querySelector('[data-excerpt-elapsed]')?.textContent });
      return;
    }
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
})`;

const state = () =>
  evaluate(`(() => { const a = document.querySelector('audio'); return { t: a.currentTime, paused: a.paused,
    pressed: [...document.querySelectorAll('[data-excerpt-play]')].map(b => [b.dataset.excerptPlay, b.getAttribute('aria-pressed')]),
    playingCards: [...document.querySelectorAll('[data-excerpt-id][data-playing]')].map(c => c.dataset.excerptId),
    playingRegions: [...document.querySelectorAll('[data-region-id][data-playing]')].map(c => c.dataset.regionId) }; })()`);
const clickPlay = (id) => evaluate(`(() => { document.querySelector('[data-excerpt-play="${id}"]').click(); return true; })()`);

let exitCode = 1;
const shots = [];
const measured = {};
try {
  // ---- 1. create a campaign from the demo track through the form ---------------------------------------
  await navigate(`${WEB}/campaigns/new`);
  await waitFor("!!document.querySelector('input[type=file]')", 30_000, "file input");
  const { root } = await S("DOM.getDocument", { depth: -1 });
  const { nodeId } = await S("DOM.querySelector", { nodeId: root.nodeId, selector: "input[type=file]" });
  await S("DOM.setFileInputFiles", { nodeId, files: [TRACK] });
  await sleep(500);
  check("form: song title set", await evaluate(`(${SET_BY_LABEL})('Song title', 'Playback check')`));
  check("form: artist set", await evaluate(`(${SET_BY_LABEL})('Artist', 'Soundseed QA')`));
  await evaluate("document.querySelector('form').requestSubmit(), true");
  const path = await waitFor(
    "/^\\/campaigns\\/[0-9a-f]{32}$/.test(location.pathname) && location.pathname",
    120_000,
    "redirect to the campaign workspace",
  );
  const cid = path.split("/").pop();
  measured.campaign_id = cid;

  // ---- 2. wait for the real analysis (segments) -----------------------------------------------------------
  const t0 = Date.now();
  let segs = [];
  while (Date.now() - t0 < TIMEOUT_MS) {
    const r = await fetch(`${API}/api/v1/campaigns/${cid}/segments`);
    if (r.ok) segs = (await r.json()).items;
    if (segs.length >= 2) break;
    await sleep(1000);
  }
  check("backend: >= 2 excerpts", segs.length >= 2, { n: segs.length });
  segs.sort((a, b) => a.start_s - b.start_s);
  measured.segments = segs.map((s) => ({ id: s.id, start_s: s.start_s, end_s: s.end_s, type: s.segment_type,
    distinctiveness: s.score_components?.distinctiveness ?? null }));

  await clickTab("/music/i");
  await waitFor("document.querySelectorAll('[data-excerpt-play]').length >= 2 && !!document.querySelector('audio')", 60_000, "music tab cards");
  await waitFor("document.querySelector('audio').readyState >= 1", 30_000, "audio metadata");
  await evaluate(INSTRUMENT);
  shots.push(await screenshot("01-music-idle"));

  // Pick the excerpt from the UI order so ids match the cards.
  const uiIds = await evaluate("[...document.querySelectorAll('[data-excerpt-play]')].map(b => b.dataset.excerptPlay)");
  const byId = Object.fromEntries(segs.map((s) => [s.id, s]));
  const [s1, s2] = [byId[uiIds[0]], byId[uiIds[1]]];
  const buttonName = await evaluate(`document.querySelector('[data-excerpt-play="${s1.id}"]').getAttribute('aria-label')`);
  check("a11y: play button name includes the excerpt", /excerpt 1/.test(buttonName), buttonName);

  // ---- 3. full excerpt: start + stop precision ------------------------------------------------------------
  const len1 = s1.end_s - s1.start_s;
  await clickPlay(s1.id);
  const sampling = evaluate(SAMPLE(s1.id, (len1 + 5) * 1000));
  await sleep(Math.min(4000, (len1 * 1000) / 2));
  shots.push(await screenshot("02-excerpt-playing"));
  const mid = await state();
  const r1 = await sampling;
  measured.excerpt1 = { start_s: s1.start_s, end_s: s1.end_s, ...r1 };
  check("start: currentTime within 0.1 s of start_s", r1.first !== null && Math.abs(r1.first - s1.start_s) <= 0.1,
    { first: r1.first, start_s: s1.start_s });
  check("stop: paused at the end", r1.paused === true);
  check("stop: final currentTime within 0.15 s of end_s", Math.abs(r1.final - s1.end_s) <= 0.15,
    { final: r1.final, end_s: s1.end_s });
  const overshoot = r1.pauseLog.length ? r1.pauseLog[r1.pauseLog.length - 1] - s1.end_s : null;
  measured.excerpt1.overshoot_s = overshoot;
  check("stop: position when stopped within 0.15 s past end_s", overshoot !== null && overshoot >= -0.01 && overshoot <= 0.15,
    { overshoot_s: overshoot, max_seen_while_playing: r1.maxT });
  check("ui: playhead moved during playback", r1.playheadMoves > 10, r1.playheadMoves);
  check("ui: playing region highlighted", r1.regionHighlighted);
  check("ui: other regions de-emphasised", r1.othersDimmed);
  check("ui: playing card highlighted", r1.cardHighlighted);
  check("ui: mid-playback aria-pressed=true on the playing card only",
    mid.pressed.filter(([, p]) => p === "true").map(([id]) => id).join() === s1.id, mid.pressed);
  await sleep(300);
  const after = await state();
  check("ui: after the end no card is pressed and progress reset",
    after.pressed.every(([, p]) => p === "false") && after.playingCards.length === 0, after);
  measured.excerpt1.elapsedTextAfter = await evaluate(`document.querySelector('[data-excerpt-id="${s1.id}"] [data-excerpt-elapsed]').textContent`);
  check("ui: elapsed reset to 0:00 after the end", measured.excerpt1.elapsedTextAfter.startsWith("0:00 /"), measured.excerpt1.elapsedTextAfter);
  shots.push(await screenshot("03-after-end"));

  // ---- 4. restart after end -------------------------------------------------------------------------------
  await clickPlay(s1.id);
  await sleep(400);
  let st = await state();
  check("restart: playing again from start_s", !st.paused && st.t >= s1.start_s - 0.05 && st.t < s1.start_s + 1.0, st.t);

  // ---- 5. pause / resume inside the excerpt ----------------------------------------------------------------
  await sleep(1200);
  await clickPlay(s1.id); // pause
  await sleep(200);
  const paused = await state();
  check("pause: paused inside the excerpt", paused.paused && paused.t > s1.start_s && paused.t < s1.end_s, paused.t);
  const elapsedPaused = await evaluate(`document.querySelector('[data-excerpt-id="${s1.id}"] [data-excerpt-elapsed]').textContent`);
  measured.pausedElapsedText = elapsedPaused;
  shots.push(await screenshot("04-paused"));
  await clickPlay(s1.id); // resume
  await sleep(300);
  st = await state();
  check("resume: continues from the paused position", !st.paused && st.t >= paused.t - 0.05 && st.t < paused.t + 0.6,
    { paused_at: paused.t, now: st.t });

  // ---- 6. exclusivity -------------------------------------------------------------------------------------
  await clickPlay(s2.id);
  await sleep(400);
  st = await state();
  check("exclusive: second excerpt plays from its start", !st.paused && Math.abs(st.t - s2.start_s) < 0.6, { t: st.t, start_s: s2.start_s });
  check("exclusive: first excerpt no longer pressed / highlighted",
    st.pressed.find(([id]) => id === s1.id)?.[1] === "false" && st.playingCards.join() === s2.id && st.playingRegions.join() === s2.id, st);
  shots.push(await screenshot("05-second-excerpt"));

  // ---- 7. waveform region click plays that excerpt through the same controller -------------------------
  await evaluate(`(() => { document.querySelector('[data-region-id="${s1.id}"]').click(); return true; })()`);
  await sleep(400);
  st = await state();
  check("waveform: region click plays that excerpt", !st.paused && st.playingCards.join() === s1.id && Math.abs(st.t - s1.start_s) < 0.6, st);

  // ---- 8. editing the playing excerpt's boundaries stops it ---------------------------------------------
  await evaluate(`(() => { const r = document.querySelector('[data-region-id="${s1.id}"] [role=slider][aria-label="Excerpt end"]'); r.focus(); return !!r; })()`);
  await S("Input.dispatchKeyEvent", { type: "keyDown", key: "ArrowLeft", code: "ArrowLeft", windowsVirtualKeyCode: 37 });
  await S("Input.dispatchKeyEvent", { type: "keyUp", key: "ArrowLeft", code: "ArrowLeft", windowsVirtualKeyCode: 37 });
  await sleep(300);
  st = await state();
  check("edit: changing the end handle while playing stops playback", st.paused && st.playingCards.length === 0, st);
  shots.push(await screenshot("06-edited-stopped"));

  // ---- 9. keyboard: Space/Enter on the play button ------------------------------------------------------
  await evaluate(`(() => { document.querySelector('[data-excerpt-play="${s2.id}"]').focus(); return true; })()`);
  await S("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" });
  await S("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
  await sleep(400);
  st = await state();
  check("keyboard: Enter on a card's play button plays it", !st.paused && st.playingCards.join() === s2.id, st);
  shots.push(await screenshot("07-keyboard-focus"));

  // ---- 10. leaving the tab stops playback ----------------------------------------------------------------
  await clickTab("/report/i");
  await sleep(400);
  const anyPlaying = await evaluate("[...document.querySelectorAll('audio,video')].some(m => !m.paused)");
  check("leaving the Music tab stops playback", anyPlaying === false);

  // The workspace polls GET /analysis before the analysis exists; that 404 is expected and unrelated to playback.
  const unexpected = consoleErrors.filter((e) => !/status of 404 .*\/analysis$/.test(e.trim()));
  check("no unexpected console errors", unexpected.length === 0, { unexpected, expected_analysis_404: consoleErrors.length - unexpected.length });
  exitCode = results.every((r) => r.pass) ? 0 : 1;
} catch (e) {
  check("script completed", false, String(e?.message ?? e));
  try {
    shots.push(await screenshot("99-failure"));
  } catch {
    /* ignore */
  }
} finally {
  const summary = {
    web: WEB, api: API, passed: results.filter((r) => r.pass).length,
    failed: results.filter((r) => !r.pass).length, measured, results, console_errors: consoleErrors, screenshots: shots,
  };
  console.log(JSON.stringify(summary, null, 2));
  try {
    await send("Browser.close");
  } catch {
    chrome.kill("SIGKILL");
  }
  await sleep(500);
  rmSync(profile, { recursive: true, force: true });
  process.exit(exitCode);
}
