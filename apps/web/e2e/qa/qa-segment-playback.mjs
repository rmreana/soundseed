#!/usr/bin/env node
/**
 * QA round 3 (qa-3) — per-excerpt playback in the Music intelligence tab, measured in the REAL web UI
 * against the REAL API with headless Google Chrome over the DevTools protocol (no dependencies).
 *
 * Flow: create a campaign through the API -> upload the demo track -> analyze (real job state) ->
 * open /campaigns/<id> -> Music tab -> for >= 3 excerpts measure, with an in-page sampler that records
 * the shared <audio> element's currentTime/paused on every animation frame and every 10 ms:
 *   start precision (|currentTime - start_s| at "playing" <= 0.1 s), automatic stop (paused, |t - end_s|
 *   <= 0.15 s, never more than 0.15 s past end_s at any sample), pause/resume inside the excerpt,
 *   restart from start_s after the end, single playback (one <audio>, at most one playing, previous
 *   button released), progress text/bar advance and reset, start/end/duration text, waveform playhead
 *   and highlighted region, editing a boundary while playing stops playback, keyboard operation
 *   (Enter and Space), CSP violations and console errors. Screenshots are saved to OUT for inspection.
 *
 * Usage (servers already running on spare ports; see docs/TEST_PLAN.md "Round 3"):
 *   WEB=http://127.0.0.1:3017 API=http://127.0.0.1:8017 TRACK=$PWD/assets/demo/soundseed-demo-track.wav \
 *   OUT=$PWD/data/qa3/shots node apps/web/e2e/qa/qa-segment-playback.mjs
 * Exit code 0 = all checks passed, 1 = at least one failed (details in the JSON summary on stdout and
 * OUT/summary.json).
 */
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";

const WEB = process.env.WEB ?? "http://127.0.0.1:3017";
const API = process.env.API ?? "http://127.0.0.1:8017";
const TRACK = process.env.TRACK;
const OUT = process.env.OUT ?? tmpdir();
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const N_EXCERPTS = Number(process.env.N_EXCERPTS ?? 3);
const START_TOL = 0.1;
const END_TOL = 0.15;
if (!TRACK) throw new Error("TRACK=<absolute path to an audio file> is required");
for (const u of [WEB, API]) {
  const h = new URL(u).hostname;
  if (!["127.0.0.1", "localhost", "[::1]"].includes(h)) throw new Error(`refusing non-loopback target ${u}`);
  if (["3000", "8000"].includes(new URL(u).port)) throw new Error(`refusing the manager's port ${u}`);
}

const results = [];
const measurements = [];
const check = (name, pass, detail = undefined) => {
  results.push({ name, pass: !!pass, ...(detail === undefined ? {} : { detail }) });
  console.error(`${pass ? "PASS" : "FAIL"} ${name}${detail === undefined ? "" : ` ${JSON.stringify(detail)}`}`);
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const r3 = (x) => (x == null || !Number.isFinite(x) ? x : Math.round(x * 1000) / 1000);

// ---- API helpers (campaign setup only) ---------------------------------------------------------------
const H = { "X-Soundseed-Client": "web", Origin: WEB };
const apiJson = async (method, path, body) => {
  const r = await fetch(`${API}/api/v1/${path}`, {
    method, headers: { ...H, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const t = await r.text();
  if (!r.ok) throw new Error(`${method} ${path} -> ${r.status} ${t.slice(0, 200)}`);
  return t ? JSON.parse(t) : null;
};
const setupCampaign = async () => {
  const c = await apiJson("POST", "campaigns", {
    song_title: "QA3 playback", artist_name: "QA Ensemble", genre: "synth-pop", desired_video_count: 3,
  });
  const fd = new FormData();
  fd.append("file", new Blob([readFileSync(TRACK)], { type: "audio/wav" }), basename(TRACK));
  const up = await fetch(`${API}/api/v1/campaigns/${c.id}/track`, { method: "POST", headers: H, body: fd });
  if (up.status !== 201) throw new Error(`upload -> ${up.status} ${(await up.text()).slice(0, 200)}`);
  const job = await apiJson("POST", `campaigns/${c.id}/analyze`);
  for (const end = Date.now() + 120_000; Date.now() < end; await sleep(300)) {
    const j = await apiJson("GET", `jobs/${job.id}`);
    if (j.status === "SUCCEEDED") return c.id;
    if (!["QUEUED", "RUNNING"].includes(j.status)) throw new Error(`analyze job ${j.status}`);
  }
  throw new Error("analysis did not finish");
};

// ---- Chrome + CDP plumbing (same approach as qa-browser-check.mjs) ------------------------------------
const profile = mkdtempSync(join(tmpdir(), "qa3-chrome-"));
const chrome = spawn(
  CHROME,
  ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
    "--no-default-browser-check", "--disable-extensions", "--mute-audio", "--window-size=1280,1800",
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

const consoleErrors = [];
const cspViolations = [];
listeners.push((m) => {
  if (m.sessionId !== sessionId) return;
  if (m.method === "Runtime.exceptionThrown") consoleErrors.push(m.params.exceptionDetails?.text ?? "exception");
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error")
    consoleErrors.push(m.params.args.map((a) => a.value ?? a.description ?? "").join(" ").slice(0, 300));
  if (m.method === "Log.entryAdded") {
    const e = m.params.entry;
    const text = `${e.source}: ${e.text} ${e.url ?? ""}`.slice(0, 300);
    if (/content security policy/i.test(e.text)) cspViolations.push(text);
    else if (e.level === "error") consoleErrors.push(text);
  }
});
await S("Page.enable");
await S("Runtime.enable");
await S("DOM.enable");
await S("Log.enable");
// Records CSP violations reported to the page itself (in addition to the Log domain).
await S("Page.addScriptToEvaluateOnNewDocument", {
  source: `window.__qaCsp = []; document.addEventListener('securitypolicyviolation',
    (e) => window.__qaCsp.push(e.violatedDirective + ' ' + (e.blockedURI || '')));`,
});

const evaluate = async (expression) => {
  const r = await S("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(`page eval failed: ${r.exceptionDetails.exception?.description ?? r.exceptionDetails.text}`);
  return r.result.value;
};
const waitFor = async (expression, ms = 30_000, label = expression) => {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try {
      const v = await evaluate(expression);
      if (v) return v;
    } catch {
      /* navigating */
    }
    await sleep(50);
  }
  throw new Error(`timed out waiting for ${label}`);
};
const navigate = async (url) => {
  await S("Page.navigate", { url });
  await waitFor("document.readyState === 'complete'", 30_000, `load ${url}`);
};
const shots = [];
const screenshot = async (name) => {
  const { data } = await S("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
  const p = join(OUT, `${name}.png`);
  writeFileSync(p, Buffer.from(data, "base64"));
  shots.push(p);
  return p;
};
const key = async (k) => {
  const def = {
    Enter: { key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" },
    Space: { key: " ", code: "Space", windowsVirtualKeyCode: 32, text: " " },
    ArrowRight: { key: "ArrowRight", code: "ArrowRight", windowsVirtualKeyCode: 39 },
  }[k];
  await S("Input.dispatchKeyEvent", { type: "keyDown", ...def });
  await S("Input.dispatchKeyEvent", { type: "keyUp", ...def });
};

// ---- in-page helpers ------------------------------------------------------------------------------------
// Installed once per page; everything the checks read comes from DOM state or the sampler log.
const PAGE_HELPERS = `(() => {
  if (window.__qa) return true;
  const q = window.__qa = { log: [], audio: null };
  const rec = (ev) => { const a = q.audio; if (a) q.log.push({ ev, t: performance.now(), ct: a.currentTime, paused: a.paused }); };
  const attach = () => {
    const a = document.querySelector('audio');
    if (a && a !== q.audio) {
      q.audio = a;
      for (const ev of ['play', 'playing', 'pause', 'seeking', 'seeked', 'ended', 'error']) a.addEventListener(ev, () => rec(ev));
    }
  };
  const tick = () => { attach(); if (q.audio && (!q.audio.paused || q.log.length === 0 || !q.log[q.log.length - 1].paused)) rec('sample'); };
  const raf = () => { tick(); requestAnimationFrame(raf); };
  requestAnimationFrame(raf);
  setInterval(tick, 10);
  q.reset = () => { q.log = []; return true; };
  q.cards = () => [...document.querySelectorAll('section[aria-labelledby="excerpts-h"] li')];
  q.cardFor = (start, end, fmt) => q.cards().find((li) => li.innerText.includes(fmt(start)) && li.innerText.includes(fmt(end)));
  q.label = (b) => (b.getAttribute('aria-label') || b.textContent || '').trim();
  // Per-excerpt play/pause button; falls back to the pre-round-3 "Preview excerpt" button.
  q.playButton = (li) => {
    const bs = [...li.querySelectorAll('button')];
    return bs.find((b) => /\\b(play|pause)\\b/i.test(q.label(b)) && !/track/i.test(q.label(b)))
      || bs.find((b) => /preview excerpt/i.test(q.label(b))) || null;
  };
  q.waveform = () => {
    const box = document.querySelector('[role=group][aria-label^="Track waveform"]');
    if (!box) return null;
    const kids = [...box.children].filter((el) => el.tagName === 'DIV');
    const pctOf = (el, prop) => { const m = (el.style[prop] || '').match(/(-?[\\d.]+)%/); return m ? Number(m[1]) : null; };
    const regions = kids.filter((el) => (el.style.width || '').includes('calc')).map((el) => ({
      left: pctOf(el, 'left'), cls: el.className, attrs: Object.fromEntries([...el.attributes]
        .filter((a) => /^(aria-|data-)/.test(a.name)).map((a) => [a.name, a.value])),
      opacity: getComputedStyle(el).opacity, bg: getComputedStyle(el).backgroundColor,
    }));
    const ph = kids.find((el) => !(el.style.width || '').includes('calc') && el.style.left);
    return { regions, playhead: ph ? pctOf(ph, 'left') : null };
  };
  q.state = () => {
    const a = q.audio || document.querySelector('audio');
    const audios = [...document.querySelectorAll('audio')];
    return { n_audio: audios.length, n_playing: audios.filter((x) => !x.paused).length,
             ct: a ? a.currentTime : null, paused: a ? a.paused : null, duration: a ? a.duration : null };
  };
  return true;
})()`;
const FMT = `(s) => { const t = Math.round(s * 10); return Math.floor(t / 600) + ':' + String(Math.floor((t % 600) / 10)).padStart(2, '0') + '.' + (t % 10); }`;
const card = (seg) => `window.__qa.cardFor(${seg.start_s}, ${seg.end_s}, ${FMT})`;
const cardInfo = (seg) => evaluate(`(() => {
  const li = ${card(seg)}; if (!li) return null;
  const b = window.__qa.playButton(li);
  const bar = li.querySelector('[role=progressbar]');
  return { text: li.innerText, cls: li.firstElementChild ? li.firstElementChild.className : '',
           attrs: Object.fromEntries([...(li.firstElementChild || li).attributes].filter((a) => /^(aria-|data-)/.test(a.name)).map((a) => [a.name, a.value])),
           button: b ? { label: window.__qa.label(b), pressed: b.getAttribute('aria-pressed') } : null,
           bar: bar ? { now: Number(bar.getAttribute('aria-valuenow')), max: Number(bar.getAttribute('aria-valuemax')),
                        text: bar.getAttribute('aria-valuetext') } : null,
           progressText: (li.innerText.match(/\\d+:\\d\\d(?:\\.\\d)? \\/ \\d+:\\d\\d(?:\\.\\d)?/) || [null])[0] };
})()`);
const clickPlay = async (seg) => {
  const ok = await evaluate(`(() => {
    const li = ${card(seg)}; if (!li) return 'no card';
    let b = window.__qa.playButton(li);
    if (b && /preview excerpt/i.test(window.__qa.label(b)) === false) { b.click(); return 'per-excerpt'; }
    if (!b) { li.querySelector('button').click(); return 'selected'; }
    b.click(); return 'preview';
  })()`);
  if (ok === "selected") {
    await sleep(200);
    return evaluate(`(() => { const b = window.__qa.playButton(${card(seg)}); if (!b) return 'no button'; b.click(); return 'preview'; })()`);
  }
  return ok;
};
const state = () => evaluate("window.__qa.state()");
const log = () => evaluate("window.__qa.log");
const resetLog = () => evaluate("window.__qa.reset()");
const waitEvent = async (ev, ms = 5000) => {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const l = await log();
    const hit = l.find((e) => e.ev === ev);
    if (hit) return hit;
    await sleep(20);
  }
  return null;
};
const waitPaused = async (ms) => {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const s = await state();
    if (s.paused) return s;
    await sleep(20);
  }
  return null;
};

let exitCode = 1;
try {
  const cid = await setupCampaign();
  const segs = (await apiJson("GET", `campaigns/${cid}/segments`)).items;
  check("setup: demo campaign analyzed through the real API", segs.length >= N_EXCERPTS,
    { campaign_id: cid, segments: segs.map((s) => [s.start_s, s.end_s, s.segment_type, s.score]) });

  await navigate(`${WEB}/campaigns/${cid}`);
  await waitFor("!!document.querySelector('[role=tab]')", 30_000, "workspace tabs");
  await evaluate(`(() => { const t = [...document.querySelectorAll('[role=tab]')].find(x => /music/i.test(x.textContent)); t && t.click(); return true; })()`);
  await waitFor("!!document.querySelector('section[aria-labelledby=\"excerpts-h\"] li')", 30_000, "excerpt cards");
  await evaluate(PAGE_HELPERS);
  await waitFor("!!document.querySelector('audio') && document.querySelector('audio').readyState >= 1", 30_000, "audio metadata");
  await screenshot("00-music-tab");

  const st0 = await state();
  check("exactly one <audio> element for the track", st0.n_audio === 1, st0);

  const targets = segs.slice(0, N_EXCERPTS);
  for (const [i, seg] of targets.entries()) {
    const tag = `excerpt ${i + 1} [${seg.start_s}-${seg.end_s}]`;
    const m = { excerpt: i + 1, start_s: seg.start_s, end_s: seg.end_s };
    const before = await cardInfo(seg);
    const d = seg.end_s - seg.start_s;
    const fmt1 = (s) => { const t = Math.round(s * 10); return `${Math.floor(t / 600)}:${String(Math.floor((t % 600) / 10)).padStart(2, "0")}.${t % 10}`; };
    check(`${tag}: card shows start, end and duration`, !!before && before.text.includes(fmt1(seg.start_s))
      && before.text.includes(fmt1(seg.end_s)) && before.text.includes(`${d.toFixed(1)} s`), before && before.text.slice(0, 120));
    const dist = seg.score_components?.distinctiveness;
    if (dist != null) {
      const shown = (before?.text.match(/distinctiveness\s*(\d+)\s*%/i) || [])[1];
      check(`${tag}: distinctiveness shown as labelled heuristic value matching the API`,
        shown != null && Math.abs(Number(shown) - dist * 100) <= 0.5 && /heuristic/i.test(before.text),
        { api: dist, shown });
    }
    check(`${tag}: per-excerpt play button with accessible name and aria-pressed`,
      !!before?.button && /excerpt|\d:\d\d/i.test(before.button.label) && before.button.pressed !== null, before?.button);

    // -- start precision
    await resetLog();
    const how = await clickPlay(seg);
    const playing = await waitEvent("playing");
    m.control = how;
    m.start_ct = playing ? r3(playing.ct) : null;
    m.start_err = playing ? r3(Math.abs(playing.ct - seg.start_s)) : null;
    check(`${tag}: starts within ${START_TOL}s of start_s`, playing && m.start_err <= START_TOL, { how, start_ct: m.start_ct, err: m.start_err });
    await sleep(1500);
    const mid = await cardInfo(seg);
    const wf = await evaluate("window.__qa.waveform()");
    const stMid = await state();
    m.mid_progress = mid?.progressText;
    check(`${tag}: button reflects playing (aria-pressed=true)`, mid?.button?.pressed === "true", mid?.button);
    check(`${tag}: progress text shows elapsed / duration`, !!mid?.progressText, mid?.progressText);
    if (wf) {
      const want = (stMid.ct / stMid.duration) * 100;
      m.playhead_pct = wf.playhead;
      m.playhead_expected_pct = r3(want);
      check(`${tag}: waveform playhead at currentTime (±1 %)`, wf.playhead != null && Math.abs(wf.playhead - want) <= 1,
        { playhead: wf.playhead, expected: r3(want) });
    }
    await screenshot(`${String(i + 1).padStart(2, "0")}a-playing`);

    // -- pause / resume inside the excerpt
    await clickPlay(seg);
    const p = await waitPaused(2000);
    await sleep(400);
    const afterPause = await state();
    check(`${tag}: pause inside excerpt`, !!p && afterPause.ct >= seg.start_s - 0.01 && afterPause.ct < seg.end_s,
      { paused: afterPause.paused, ct: r3(afterPause.ct) });
    await resetLog();
    await clickPlay(seg);
    const resumed = await waitEvent("playing");
    m.resume_ct = resumed ? r3(resumed.ct) : null;
    check(`${tag}: resume continues from the paused position`, !!resumed && Math.abs(resumed.ct - afterPause.ct) <= 0.1,
      { paused_at: r3(afterPause.ct), resumed_at: m.resume_ct });
    // mid-playback progress bar sample
    await sleep(800);
    const prog1 = await cardInfo(seg);
    await sleep(800);
    const prog2 = await cardInfo(seg);
    check(`${tag}: progress advances`, prog1?.progressText && prog2?.progressText && prog1.progressText !== prog2.progressText
      && (!prog1.bar || prog2.bar.now > prog1.bar.now), { p1: prog1?.progressText, p2: prog2?.progressText, bar1: prog1?.bar, bar2: prog2?.bar });

    // -- automatic stop at end_s
    const remain = (seg.end_s - (await state()).ct) * 1000;
    const stopped = await waitPaused(remain + 3000);
    await sleep(300);
    const l = await log();
    const maxCt = Math.max(...l.map((e) => e.ct));
    const end = await state();
    m.stop_ct = r3(end.ct);
    m.stop_err = r3(end.ct - seg.end_s);
    m.max_overshoot = r3(maxCt - seg.end_s);
    m.samples = l.length;
    check(`${tag}: stops automatically (paused)`, !!stopped && end.paused, { paused: end.paused });
    check(`${tag}: stop currentTime within ${END_TOL}s of end_s`, Math.abs(end.ct - seg.end_s) <= END_TOL, { ct: m.stop_ct, err: m.stop_err });
    check(`${tag}: never more than ${END_TOL}s past end_s at any sample`, maxCt <= seg.end_s + END_TOL,
      { max_ct: r3(maxCt), overshoot: m.max_overshoot, samples: l.length });
    const atEnd = await cardInfo(seg);
    check(`${tag}: button released and progress reset after the end`, !!atEnd?.button && atEnd.button.pressed !== "true"
      && (!!atEnd.progressText || !!atEnd.bar)
      && (!atEnd.progressText || /^0:00(\.0)? \//.test(atEnd.progressText)) && (!atEnd.bar || atEnd.bar.now === 0),
      { button: atEnd?.button, progress: atEnd?.progressText, bar: atEnd?.bar });
    // Highlight must follow PLAYBACK, not selection: compare the playing state with the stopped state
    // of the same (still selected) excerpt.
    const wfEnd = await evaluate("window.__qa.waveform()");
    if (wf && wfEnd) {
      const startPct = (seg.start_s / stMid.duration) * 100;
      const pick = (w) => w.regions.find((r) => r.left != null && Math.abs(r.left - startPct) < 0.3);
      const sig = (r) => JSON.stringify(r && [r.cls, r.attrs, r.opacity, r.bg]);
      const mineP = pick(wf), mineS = pick(wfEnd);
      const othersP = wf.regions.filter((r) => r !== mineP), othersS = wfEnd.regions.filter((r) => r !== mineS);
      check(`${tag}: playing region highlighted (differs from others AND from its stopped state)`,
        !!mineP && othersP.every((o) => sig(o) !== sig(mineP))
        && (sig(mineP) !== sig(mineS) || othersP.some((o, k) => sig(o) !== sig(othersS[k]))),
        { playing: mineP && { cls: mineP.cls, attrs: mineP.attrs, opacity: mineP.opacity },
          stopped: mineS && { cls: mineS.cls, attrs: mineS.attrs, opacity: mineS.opacity },
          other_playing: othersP[0] && { cls: othersP[0].cls, attrs: othersP[0].attrs, opacity: othersP[0].opacity } });
    }
    check(`${tag}: playing card highlighted (differs from its stopped state)`,
      !!mid && !!atEnd && (mid.cls !== atEnd.cls || JSON.stringify(mid.attrs) !== JSON.stringify(atEnd.attrs)),
      { playing: mid && { cls: mid.cls, attrs: mid.attrs }, stopped: atEnd && { cls: atEnd.cls, attrs: atEnd.attrs } });
    await screenshot(`${String(i + 1).padStart(2, "0")}b-stopped`);

    // -- play after the end restarts from start_s
    await resetLog();
    await clickPlay(seg);
    const again = await waitEvent("playing");
    m.restart_ct = again ? r3(again.ct) : null;
    check(`${tag}: play after end restarts at start_s`, !!again && Math.abs(again.ct - seg.start_s) <= START_TOL, { ct: m.restart_ct });
    await clickPlay(seg);
    await waitPaused(2000);
    measurements.push(m);
  }

  // -- single playback: starting excerpt B pauses excerpt A
  const [A, B] = targets;
  await resetLog();
  await clickPlay(A);
  await waitEvent("playing");
  await sleep(700);
  await resetLog();
  await clickPlay(B);
  const bPlaying = await waitEvent("playing");
  await sleep(500);
  const ex = await state();
  const aInfo = await cardInfo(A);
  const bInfo = await cardInfo(B);
  check("exclusivity: one <audio>, exactly one playing, at excerpt B", ex.n_audio === 1 && ex.n_playing === 1
    && !!bPlaying && Math.abs(bPlaying.ct - B.start_s) <= START_TOL, { ...ex, b_start_ct: bPlaying && r3(bPlaying.ct) });
  check("exclusivity: excerpt A button released, B pressed", aInfo?.button?.pressed !== "true" && bInfo?.button?.pressed === "true",
    { a: aInfo?.button, b: bInfo?.button });
  await screenshot("10-exclusivity");

  // -- editing a boundary while playing stops playback (keyboard on the waveform handle)
  // (a) editing ANOTHER (selected, not playing) excerpt's boundary must not stop the playing one
  const HANDLE = (sel) => `(() => { const h = document.querySelector('${sel} [role=slider][aria-label="Excerpt end"]'); if (!h) return false; h.focus(); return document.activeElement === h; })()`;
  if (await evaluate(HANDLE('[data-region-id]:not([data-playing="true"])'))) {
    await key("ArrowRight");
    await sleep(600);
    const st = await state();
    check("editing a different excerpt's boundary keeps the playing excerpt playing", !st.paused, { paused: st.paused, ct: r3(st.ct) });
    await evaluate(`(() => { const b = [...document.querySelectorAll('button')].find(x => /^reset$/i.test(x.textContent.trim())); b && b.click(); return true; })()`);
    await sleep(300);
  }
  // (b) select the PLAYING excerpt's card (its handles appear) and nudge its end boundary
  await evaluate(`(() => { const li = ${card(B)}; const b = [...li.querySelectorAll('button')].find((x) => !/\\b(play|pause)\\b/i.test(window.__qa.label(x))); b && b.click(); return true; })()`);
  await sleep(300);
  const handleFocused = await evaluate(HANDLE('[data-playing="true"]'));
  if (handleFocused) {
    const playingBefore = !(await state()).paused;
    await key("ArrowRight");
    const st = await waitPaused(1500);
    check("editing the playing excerpt's boundary stops playback", playingBefore && !!st, { playingBefore, pausedAfter: !!st });
    await screenshot("11-boundary-edit");
    // revert the unsaved draft so later checks run on stored boundaries
    await evaluate(`(() => { const b = [...document.querySelectorAll('button')].find(x => /^reset$/i.test(x.textContent.trim())); b && b.click(); return true; })()`);
  } else {
    check("editing the playing excerpt's boundary stops playback", false, "no focusable boundary handle on the playing region");
  }
  await evaluate("(() => { const a = document.querySelector('audio'); a && a.pause(); return true; })()");
  await sleep(300);

  // -- keyboard operation of the play button (Enter starts, Space stops)
  const focused = await evaluate(`(() => { const b = window.__qa.playButton(${card(A)}); if (!b) return false; b.focus(); return document.activeElement === b; })()`);
  await resetLog();
  await key("Enter");
  const kPlay = await waitEvent("playing", 3000);
  await sleep(400);
  await key("Space");
  const kPause = await waitPaused(2000);
  const focusRing = await evaluate(`(() => { const b = document.activeElement; const cs = getComputedStyle(b); return { outline: cs.outlineStyle + ' ' + cs.outlineWidth, shadow: cs.boxShadow, focusVisible: b.matches(':focus-visible') }; })()`);
  check("keyboard: Enter starts, Space pauses the focused excerpt button", focused && !!kPlay && !!kPause,
    { focused, started_at: kPlay && r3(kPlay.ct), paused: !!kPause });
  check("keyboard: visible focus on the play button", focusRing.focusVisible && (focusRing.outline !== "none 0px" || focusRing.shadow !== "none"), focusRing);
  await screenshot("12-keyboard-focus");

  // -- CSP / console
  const pageCsp = await evaluate("window.__qaCsp || []");
  check("no CSP violations", cspViolations.length === 0 && pageCsp.length === 0, { log: cspViolations, page: pageCsp });
  check("no console errors", consoleErrors.length === 0, consoleErrors);

  exitCode = results.every((r) => r.pass) ? 0 : 1;
} catch (e) {
  check("script completed", false, String(e?.message ?? e));
  try {
    await screenshot("99-failure");
  } catch {
    /* ignore */
  }
} finally {
  const summary = {
    web: WEB, api: API, passed: results.filter((r) => r.pass).length, failed: results.filter((r) => !r.pass).length,
    measurements, results, console_errors: consoleErrors, csp_violations: cspViolations, screenshots: shots,
  };
  const json = JSON.stringify(summary, null, 2);
  console.log(json);
  try {
    writeFileSync(join(OUT, "summary.json"), json);
  } catch {
    /* OUT may be read-only */
  }
  try {
    await send("Browser.close");
  } catch {
    chrome.kill("SIGKILL");
  }
  await sleep(500);
  rmSync(profile, { recursive: true, force: true });
  process.exit(exitCode);
}
