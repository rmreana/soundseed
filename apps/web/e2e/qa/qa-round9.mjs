#!/usr/bin/env node
/**
 * QA browser check, round 9 (qa-5) — the restyled dark UI against the REAL API (demo/local providers only),
 * headless Google Chrome over the DevTools protocol. No dependencies (Node's WebSocket/fetch + child_process).
 *
 * Checks:
 *  1. every route loads without console errors / CSP violations (/, /campaigns, /campaigns/new, a workspace,
 *     an unknown route) at 1440 px and 390 px wide, with no horizontal overflow;
 *  2. full flow from the form: create -> upload demo track -> processing (progress from real job state) ->
 *     track analysis -> strategy -> visuals -> short-form videos -> report -> download (MP4 attachment);
 *  3. palette: two options on a concept card, switching PATCHes `palette_choice` (verified through the API,
 *     video marked stale); custom colours through the edit dialog (verified through the API);
 *  4. per-excerpt playback: each "Play excerpt" button plays inside its excerpt with a single <audio>;
 *  5. Romanian: a `ro` campaign from the form; the strategy tab shows the Romanian concept titles;
 *  6. text contrast (WCAG 2.x AA) of every visible text element against its effective background, computed
 *     from computed styles (4.5:1, 3:1 for large text), on every tab;
 *  7. keyboard: Tab through the workspace; every focused element shows a visible focus indicator.
 *
 * Usage (servers already running on loopback, see docs/agent-reports/qa-5-round9.md):
 *   WEB=http://127.0.0.1:3025 API=http://127.0.0.1:8025 TRACK=/abs/soundseed-demo-track.wav OUT=/abs/dir \
 *   node apps/web/e2e/qa/qa-round9.mjs
 * Exit code 0 = all checks passed; 1 = at least one failed (details in the JSON summary on stdout).
 */
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const WEB = process.env.WEB ?? "http://127.0.0.1:3025";
const API = process.env.API ?? "http://127.0.0.1:8025";
const TRACK = process.env.TRACK;
const OUT = process.env.OUT ?? mkdtempSync(join(tmpdir(), "qa5-"));
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const TIMEOUT_MS = Number(process.env.TIMEOUT_MS ?? 600_000);
if (!TRACK) throw new Error("TRACK=<absolute path to an audio file> is required");
for (const u of [WEB, API]) {
  const h = new URL(u).hostname;
  if (!["127.0.0.1", "localhost", "[::1]"].includes(h)) throw new Error(`refusing non-loopback target ${u}`);
}
mkdirSync(OUT, { recursive: true });

const results = [];
const check = (name, pass, detail = undefined) => {
  results.push({ name, pass: !!pass, ...(detail === undefined ? {} : { detail }) });
  console.error(`${pass ? "PASS" : "FAIL"} ${name}${detail === undefined ? "" : ` ${JSON.stringify(detail).slice(0, 600)}`}`);
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const api = async (path, init = {}) => {
  const r = await fetch(`${API}/api/v1/${path}`, {
    ...init,
    headers: { "X-Soundseed-Client": "web", Origin: WEB, "Content-Type": "application/json", ...(init.headers ?? {}) },
  });
  return { status: r.status, body: r.headers.get("content-type")?.includes("json") ? await r.json() : null };
};

// ---- Chrome + CDP plumbing ------------------------------------------------------------------------------
const profile = mkdtempSync(join(tmpdir(), "qa5-chrome-"));
const chrome = spawn(
  CHROME,
  ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
    "--no-default-browser-check", "--disable-extensions", "--mute-audio", "--window-size=1440,1000",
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

let where = "start";
const consoleErrors = [];
const dialogs = [];
listeners.push((m) => {
  if (m.sessionId !== sessionId) return;
  if (m.method === "Page.javascriptDialogOpening") {
    dialogs.push(m.params.message);
    S("Page.handleJavaScriptDialog", { accept: false }).catch(() => {});
  }
  const push = (text) => consoleErrors.push({ where, text: String(text).slice(0, 300) });
  if (m.method === "Runtime.exceptionThrown") push(m.params.exceptionDetails?.exception?.description ?? m.params.exceptionDetails?.text);
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error")
    push(m.params.args.map((a) => a.value ?? a.description ?? "").join(" "));
  if (m.method === "Log.entryAdded" && m.params.entry.level === "error")
    push(`${m.params.entry.source}: ${m.params.entry.text} ${m.params.entry.url ?? ""}`);
});
await S("Page.enable");
await S("Runtime.enable");
await S("DOM.enable");
await S("Log.enable");

const evaluate = async (expression) => {
  const r = await S("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, userGesture: true });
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
    await sleep(250);
  }
  throw new Error(`timed out waiting for ${label}`);
};
const setWidth = async (width) => {
  await S("Emulation.setDeviceMetricsOverride", { width, height: width < 600 ? 844 : 1000, deviceScaleFactor: 1,
    mobile: width < 600 });
};
const navigate = async (url) => {
  where = url.replace(WEB, "");
  await S("Page.navigate", { url });
  await waitFor("document.readyState === 'complete'", 30_000, `load ${url}`);
  await sleep(1200); // client components fetch after hydration
};
const shots = [];
const screenshot = async (name) => {
  const { data } = await S("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
  const p = join(OUT, `${name}.png`);
  writeFileSync(p, Buffer.from(data, "base64"));
  shots.push(p);
  return p;
};
const errorsSince = (n) => consoleErrors.slice(n);
const clickTab = async (re) => {
  const ok = await evaluate(`(() => { const t = [...document.querySelectorAll('[role=tab]')].find(x => ${re}.test(x.textContent)); if (!t) return false; t.click(); return true; })()`);
  await sleep(900);
  return ok;
};
const SET_BY_LABEL = `(label, value) => {
  const l = [...document.querySelectorAll('label')].find((x) => x.textContent.trim().startsWith(label));
  if (!l) throw new Error('no label ' + label);
  const el = document.getElementById(l.htmlFor);
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype
    : el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
  el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true }));
  return el.value === value;
}`;
const SET_INPUT = `(el, value) => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
}`;

// WCAG 2.x contrast of every visible text node's element against its composited background.
const CONTRAST_SCAN = `(() => {
  const parse = (s) => { const m = s.match(/rgba?\\(([^)]+)\\)/); if (!m) return null;
    const p = m[1].split(/[ ,\\/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const over = (top, bot) => { const a = top[3]; return [top[0]*a + bot[0]*(1-a), top[1]*a + bot[1]*(1-a), top[2]*a + bot[2]*(1-a), 1]; };
  const bgOf = (el) => { const layers = []; let uncertain = false; let e = el;
    while (e && e.nodeType === 1) { const cs = getComputedStyle(e);
      if (cs.backgroundImage && cs.backgroundImage !== 'none') uncertain = true;
      const c = parse(cs.backgroundColor); if (c && c[3] > 0) { layers.push(c); if (c[3] >= 1) break; }
      e = e.parentElement; }
    let base = [255, 255, 255, 1]; // canvas default if nothing is opaque
    if (layers.length && layers[layers.length - 1][3] >= 1) base = layers.pop();
    for (let i = layers.length - 1; i >= 0; i--) base = over(layers[i], base);
    return { bg: base, uncertain }; };
  const out = []; const seen = new Set();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) { const n = walker.currentNode; if (!n.textContent.trim()) continue;
    const el = n.parentElement; if (!el || seen.has(el)) continue; seen.add(el);
    const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || cs.visibility === 'hidden' || cs.display === 'none') continue;
    if (el.closest('[aria-hidden=true],.sr-only,svg')) continue;
    const clip = cs.clip && cs.clip !== 'auto'; if (clip) continue;
    let op = 1; for (let e = el; e && e.nodeType === 1; e = e.parentElement) op *= Number(getComputedStyle(e).opacity);
    const disabled = !!el.closest('button:disabled,[aria-disabled=true],fieldset:disabled,input:disabled');
    const fg0 = parse(cs.color); if (!fg0) continue;
    const { bg, uncertain } = bgOf(el);
    const fg = over([fg0[0], fg0[1], fg0[2], fg0[3] * op], bg);
    const L1 = lum(fg), L2 = lum(bg); const ratio = (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05);
    const size = parseFloat(cs.fontSize); const bold = Number(cs.fontWeight) >= 700;
    const large = size >= 24 || (bold && size >= 18.66);
    const need = large ? 3 : 4.5;
    out.push({ text: n.textContent.trim().slice(0, 40), ratio: Math.round(ratio * 100) / 100, need, size,
      color: cs.color, bg: 'rgb(' + bg.slice(0, 3).map(Math.round).join(',') + ')', uncertain, disabled,
      cls: (el.className && el.className.baseVal === undefined ? el.className : '').toString().slice(0, 80) });
  }
  return out;
})()`;

const contrastResults = [];
const scanContrast = async (label) => {
  // finish entrance animations (fade-up starts at opacity 0) so the scan sees the settled colours
  await evaluate("document.getAnimations().forEach((a) => { try { a.finish(); } catch {} }), true");
  await sleep(100);
  const rows = await evaluate(CONTRAST_SCAN);
  const fails = rows.filter((r) => r.ratio < r.need && !r.disabled && !r.uncertain);
  const uncertain = rows.filter((r) => r.uncertain).length;
  contrastResults.push({ label, elements: rows.length, fails, uncertain, disabled_low: rows.filter((r) => r.disabled && r.ratio < r.need).length });
  const pairs = [...new Map(fails.map((f) => [`${f.color}|${f.bg}|${f.size}`, f])).values()];
  check(`contrast AA (${label}): ${rows.length} text elements`, fails.length === 0,
    fails.length ? { fails: fails.length, distinct: pairs.map((p) => ({ ratio: p.ratio, need: p.need, color: p.color, bg: p.bg, size: p.size, text: p.text, cls: p.cls })) } : { uncertain });
};
const noOverflow = async (label) => {
  const o = await evaluate(`({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth,
    wide: [...document.querySelectorAll('body *')].filter(e => { const r = e.getBoundingClientRect(); return r.right > document.documentElement.clientWidth + 1 && getComputedStyle(e).position !== 'fixed' && !e.closest('[role=tablist]') && r.width > 0; }).slice(0, 5).map(e => e.tagName + '.' + String(e.className).slice(0, 60)) })`);
  check(`layout (${label}): no horizontal page scroll`, o.sw <= o.cw + 1, o);
};

let exitCode = 1;
const summaryExtra = {};
try {
  // ---- 1. static routes at two widths -----------------------------------------------------------------
  for (const width of [1440, 390]) {
    await setWidth(width);
    for (const route of ["/", "/campaigns", "/campaigns/new", "/no-such-page-qa5"]) {
      const n0 = consoleErrors.length;
      await navigate(`${WEB}${route}`);
      const info = await evaluate("({ title: document.title, h1: document.querySelector('h1')?.textContent ?? null, bg: getComputedStyle(document.body).backgroundColor })");
      const errs = errorsSince(n0).filter((e) => !(route.startsWith("/no-such") && /404/.test(e.text)));
      check(`route ${route} @${width}: loads without console/CSP errors`, errs.length === 0 && !!info.h1, { ...info, errs });
      await noOverflow(`${route} @${width}`);
      if (width === 1440) await scanContrast(`${route}`);
      await screenshot(`r-${width}-${route.replace(/\W+/g, "_") || "root"}`);
    }
  }
  await setWidth(1440);

  // ---- 2. full flow from the form ------------------------------------------------------------------------
  await navigate(`${WEB}/campaigns/new`);
  await waitFor("!!document.querySelector('input[type=file]')", 30_000, "file input");
  const { root } = await S("DOM.getDocument", { depth: -1 });
  const { nodeId } = await S("DOM.querySelector", { nodeId: root.nodeId, selector: "input[type=file]" });
  await S("DOM.setFileInputFiles", { nodeId, files: [TRACK] });
  await sleep(500);
  check("form: song title", await evaluate(`(${SET_BY_LABEL})('Song title', 'QA5 Neon Rooms')`));
  check("form: artist", await evaluate(`(${SET_BY_LABEL})('Artist', 'QA Five')`));
  check("form: creative preferences", await evaluate(`(${SET_BY_LABEL})('Creative preferences', 'pastel pink and soft lilac')`));
  await scanContrast("new campaign form (filled)");
  await screenshot("f-01-form");
  const t0 = Date.now();
  const nForm = consoleErrors.length;
  await evaluate("document.querySelector('form').requestSubmit(), true");
  const path = await waitFor("/^\\/campaigns\\/[0-9a-f]{32}$/.test(location.pathname) && location.pathname", 120_000, "workspace");
  const cid = path.split("/").pop();
  where = `/campaigns/${cid}`;
  check("flow: create + upload from the form", true, { campaign_id: cid });

  // processing tab while jobs run: progress UI reflects a real job
  let sawProgress = null;
  for (let i = 0; i < 40 && !sawProgress; i++) {
    const p = await evaluate(`(() => { const bars = [...document.querySelectorAll('[role=progressbar]')]; return bars.length ? bars.map(b => b.getAttribute('aria-valuenow')) : null; })()`);
    const jobs = (await api(`campaigns/${cid}/jobs?active=true`)).body?.items ?? [];
    if (p && jobs.length) sawProgress = { bars: p, jobs: jobs.map((j) => ({ type: j.type, status: j.status, progress: j.progress })) };
    else await sleep(250);
  }
  check("processing: progress bars shown while real jobs are active", !!sawProgress, sawProgress);
  await screenshot("f-02-processing");
  await scanContrast("workspace: processing (running)");
  for (;;) {
    if (Date.now() - t0 > TIMEOUT_MS) throw new Error("pipeline did not finish in time");
    const active = (await api(`campaigns/${cid}/jobs?active=true`)).body;
    const all = (await api(`campaigns/${cid}/jobs`)).body;
    if (all.items.length && !active.items.length) break;
    await sleep(1000);
  }
  const camp = (await api(`campaigns/${cid}`)).body;
  check("backend: campaign COMPLETED with >= 3 videos", camp.status === "COMPLETED" && camp.video_count >= 3,
    { status: camp.status, video_count: camp.video_count, seconds: Math.round((Date.now() - t0) / 1000) });
  await sleep(3000); // the workspace polls

  // every tab
  for (const [re, label] of [["/Processing/", "processing"], ["/Track analysis/", "music"], ["/Strategy/", "strategy"],
    ["/Visuals/", "visuals"], ["/Short-form videos/", "studio"], ["/Report/", "report"]]) {
    const n0 = consoleErrors.length;
    where = `/campaigns/${cid}#${label}`;
    const ok = await clickTab(re);
    const panel = await evaluate(`(() => { const p = document.querySelector('[role=tabpanel]:not([hidden])'); return p ? { len: p.innerText.length, text: p.innerText.slice(0, 120) } : null; })()`);
    check(`tab ${label}: opens with content, no console errors`, ok && panel && panel.len > 20 && errorsSince(n0).length === 0,
      { panel, errs: errorsSince(n0) });
    await scanContrast(`workspace: ${label}`);
    await screenshot(`f-tab-${label}`);
    if (label === "report") {
      const rep = await evaluate("document.querySelector('[role=tabpanel]:not([hidden])').innerText");
      check("report: heuristic wording, no prediction claims", /heuristic|estimate/i.test(rep) && !/guarantee|will go viral|predicted views/i.test(rep));
    }
  }
  check("flow: no console errors since submit", errorsSince(nForm).length === 0, errorsSince(nForm));

  // studio: videos + downloads
  await clickTab("/Short-form videos/");
  await waitFor("document.querySelectorAll('video').length >= 3", 60_000, ">= 3 videos");
  const vids = await evaluate(`(async () => { const out = [];
    for (const v of document.querySelectorAll('video')) { v.muted = true; try { await v.play(); } catch (e) {}
      const end = Date.now() + 20000; while (v.readyState < 2 && !v.error && Date.now() < end) await new Promise(r => setTimeout(r, 100));
      v.pause(); out.push({ rs: v.readyState, w: v.videoWidth, h: v.videoHeight, err: v.error ? v.error.code : null }); }
    return out; })()`);
  check("studio: every video plays (readyState >= 2, 9:16)", vids.length >= 3 && vids.every((v) => v.rs >= 2 && v.err === null && Math.abs(v.w / v.h - 9 / 16) < 0.01), vids);
  const hrefs = await evaluate("[...new Set([...document.querySelectorAll('a[download]')].map(a => a.href))]");
  let dlOk = hrefs.length >= 3;
  for (const href of hrefs) {
    const r = await fetch(href, { headers: { Origin: WEB } });
    const buf = Buffer.from(await r.arrayBuffer());
    dlOk = dlOk && r.status === 200 && r.headers.get("content-type") === "video/mp4"
      && (r.headers.get("content-disposition") ?? "").startsWith("attachment") && buf.subarray(4, 8).toString("latin1") === "ftyp";
  }
  check("download: every Download link returns an MP4 attachment", dlOk, { links: hrefs.length });

  // ---- 3. palette switch + custom colours --------------------------------------------------------------
  await clickTab("/Strategy/");
  const concepts = (await api(`campaigns/${cid}/concepts`)).body.concepts;
  const k0 = concepts[0];
  check("palette: concept has two options (music + yours)", k0.palette_options.length === 2,
    k0.palette_options.map((o) => o.source));
  const groups = await evaluate("document.querySelectorAll('[role=radiogroup][aria-label=\"Colour palette\"]').length");
  check("palette: a palette radiogroup per concept card", groups === concepts.length, { groups, concepts: concepts.length });
  const before = k0.palette_choice;
  const target = before === "user_override" ? "music_recommendation" : "user_override";
  const clicked = await evaluate(`(() => { const g = document.querySelectorAll('[role=radiogroup][aria-label="Colour palette"]')[0];
    const b = g.querySelector('[data-palette-source="${target}"]'); if (!b) return false; b.click(); return true; })()`);
  await waitFor(`document.querySelectorAll('[role=radiogroup][aria-label="Colour palette"]')[0].querySelector('[data-palette-source="${target}"]').getAttribute('aria-checked') === 'true'`, 15_000, "palette switch");
  const k0b = (await api(`concepts/${k0.id}`)).body;
  check("palette: switching from the card PATCHes palette_choice (API) and marks the video stale",
    clicked && k0b.palette_choice === target && k0b.stale_video === true
    && JSON.stringify(k0b.palette) === JSON.stringify(k0b.palette_options.find((o) => o.source === target).colors),
    { before, after: k0b.palette_choice, stale: k0b.stale_video });
  await screenshot("p-01-switched");
  // custom colours via the edit dialog
  const opened = await evaluate(`(() => { const b = [...document.querySelectorAll('[role=tabpanel]:not([hidden]) button')].find(x => x.textContent.trim() === 'Edit'); if (!b) return false; b.click(); return true; })()`);
  await waitFor("!!document.querySelector('dialog[open]')", 10_000, "edit dialog");
  await evaluate(`(() => { const b = [...document.querySelectorAll('dialog[open] button')].find(x => /Pick your own colours/.test(x.textContent)); b.click(); return true; })()`);
  await waitFor("!!document.querySelector('dialog[open] [data-custom-palette]')", 5_000, "custom palette field");
  const custom = ["#123456", "#abcdef", "#f0e68c"];
  await evaluate(`(() => { const set = ${SET_INPUT}; const ins = [...document.querySelectorAll('dialog[open] input[aria-label$="hex value"]')];
    while (ins.length > 3) ins.pop(); ins.forEach((el, i) => set(el, ${JSON.stringify(custom)}[i])); return ins.length; })()`);
  const nHex = await evaluate("document.querySelectorAll('dialog[open] input[aria-label$=\"hex value\"]').length");
  if (nHex < 3) {
    await evaluate(`(() => { [...document.querySelectorAll('dialog[open] button')].find(x => x.getAttribute('aria-label') === 'Add a colour').click(); return true; })()`);
    await sleep(200);
    await evaluate(`(() => { const set = ${SET_INPUT}; [...document.querySelectorAll('dialog[open] input[aria-label$="hex value"]')].forEach((el, i) => set(el, ${JSON.stringify(custom)}[i])); return true; })()`);
  } else if (nHex > 3) {
    for (let i = nHex; i > 3; i--) {
      await evaluate(`(() => { [...document.querySelectorAll('dialog[open] button')].find(x => x.getAttribute('aria-label') === 'Remove the last colour').click(); return true; })()`);
      await sleep(150);
    }
  }
  await scanContrast("edit dialog");
  await screenshot("p-02-edit-dialog");
  await evaluate(`(() => { document.querySelector('dialog[open] form').requestSubmit(); return true; })()`);
  await waitFor("!document.querySelector('dialog[open]')", 15_000, "dialog closes after save");
  const k0c = (await api(`concepts/${k0.id}`)).body;
  check("palette: custom colours saved through the dialog (API shows them in use)", opened
    && JSON.stringify(k0c.palette) === JSON.stringify(custom.map((c) => c.toUpperCase())) && k0c.palette_choice === "user_override",
    { palette: k0c.palette, choice: k0c.palette_choice });
  const swatches = await evaluate(`(() => { const g = document.querySelectorAll('[role=radiogroup][aria-label="Colour palette"]')[0]; return g ? g.innerHTML.toUpperCase() : ''; })()`);
  check("palette: the card shows the custom colours", custom.every((c) => swatches.includes(c.toUpperCase()) || swatches.includes(c.slice(1).toUpperCase()))
    || custom.every((c) => { const n = parseInt(c.slice(1), 16); return swatches.includes(`RGB(${n >> 16}, ${(n >> 8) & 255}, ${n & 255})`); }));

  // ---- 4. per-excerpt playback ------------------------------------------------------------------------
  await clickTab("/Track analysis/");
  const segs = (await api(`campaigns/${cid}/segments`)).body.items;
  const playBtns = await evaluate("[...document.querySelectorAll('button[aria-label^=\"Play excerpt\"]')].map(b => b.getAttribute('aria-label'))");
  check("playback: one Play button per excerpt", playBtns.length === segs.length, { buttons: playBtns.length, segments: segs.length });
  const playback = [];
  for (let i = 0; i < Math.min(3, playBtns.length); i++) {
    await evaluate(`document.querySelectorAll('button[aria-label^="Play excerpt"]')[${i}].click(), true`);
    await sleep(1800);
    const st = await evaluate("(() => { const a = document.querySelectorAll('audio'); return { n: a.length, t: a[0]?.currentTime, paused: a[0]?.paused }; })()");
    const s = [...segs].sort((a, b) => a.start_s - b.start_s);
    playback.push({ i, ...st, label: playBtns[i] });
  }
  const segByLabel = (label) => {
    const m = label.match(/(\d+):(\d+)(?:\.(\d+))? to/);
    return m ? Number(m[1]) * 60 + Number(m[2]) + (m[3] ? Number(`0.${m[3]}`) : 0) : null;
  };
  check("playback: each excerpt plays from its own start (single <audio>)", playback.length > 0 && playback.every((p) => {
    const start = segByLabel(p.label);
    return p.n === 1 && p.paused === false && start !== null && p.t >= start - 0.05 && p.t <= start + 3.5;
  }), playback);
  await evaluate("document.querySelectorAll('audio').forEach(a => a.pause()), true");

  // ---- 7. keyboard focus ----------------------------------------------------------------------------------
  await evaluate("document.activeElement && document.activeElement.blur(), window.scrollTo(0, 0), true");
  const focusRows = [];
  for (let i = 0; i < 45; i++) {
    await S("Input.dispatchKeyEvent", { type: "keyDown", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
    await S("Input.dispatchKeyEvent", { type: "keyUp", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
    await sleep(60);
    focusRows.push(await evaluate(`(() => { const e = document.activeElement; if (!e || e === document.body) return null;
      const cs = getComputedStyle(e); const ow = parseFloat(cs.outlineWidth) || 0;
      const visible = (cs.outlineStyle !== 'none' && ow > 0) || (cs.boxShadow && cs.boxShadow !== 'none');
      return { tag: e.tagName, label: (e.getAttribute('aria-label') || e.textContent || '').trim().slice(0, 40), visible,
        outline: cs.outlineStyle + ' ' + cs.outlineWidth + ' ' + cs.outlineColor, fv: e.matches(':focus-visible') }; })()`));
  }
  const focused = focusRows.filter(Boolean);
  const invisible = focused.filter((r) => !r.visible);
  check(`keyboard: visible focus on every Tab stop (${focused.length} stops)`, focused.length >= 10 && invisible.length === 0,
    { invisible: [...new Map(invisible.map((r) => [r.tag + r.label, r])).values()].slice(0, 10) });

  // workspace at 390 px
  await setWidth(390);
  for (const [re, label] of [["/Strategy/", "strategy"], ["/Short-form videos/", "studio"], ["/Track analysis/", "music"], ["/Report/", "report"]]) {
    await clickTab(re);
    await noOverflow(`workspace ${label} @390`);
    await screenshot(`m-${label}`);
  }
  await setWidth(1440);
  await navigate(`${WEB}/campaigns/${cid}`);
  await noOverflow("workspace @1440");

  // ---- 5. Romanian ------------------------------------------------------------------------------------------
  await navigate(`${WEB}/campaigns/new`);
  await waitFor("!!document.querySelector('input[type=file]')", 30_000, "file input");
  const d2 = await S("DOM.getDocument", { depth: -1 });
  const f2 = await S("DOM.querySelector", { nodeId: d2.root.nodeId, selector: "input[type=file]" });
  await S("DOM.setFileInputFiles", { nodeId: f2.nodeId, files: [TRACK] });
  await sleep(500);
  const roOpt = await evaluate("[...document.querySelectorAll('select option')].some(o => o.value === 'ro' && /Romanian|Română/.test(o.textContent))");
  check("romanian: offered in the language selector", roOpt);
  await evaluate(`(${SET_BY_LABEL})('Song title', 'Lumini de neon')`);
  await evaluate(`(${SET_BY_LABEL})('Artist', 'Ana Pop')`);
  await evaluate(`(${SET_BY_LABEL})('Language', 'ro')`);
  await evaluate(`(${SET_BY_LABEL})('Lyrics', 'Ne-am întâlnit pe străzi pustii\\nȘi orașul doarme lângă noi\\nȚine-mă de mână până mâine')`);
  const t1 = Date.now();
  await evaluate("document.querySelector('form').requestSubmit(), true");
  const p2 = await waitFor("/^\\/campaigns\\/[0-9a-f]{32}$/.test(location.pathname) && location.pathname", 120_000, "ro workspace");
  const cid2 = p2.split("/").pop();
  for (;;) {
    if (Date.now() - t1 > TIMEOUT_MS) throw new Error("ro pipeline did not finish in time");
    const active = (await api(`campaigns/${cid2}/jobs?active=true`)).body;
    const all = (await api(`campaigns/${cid2}/jobs`)).body;
    if (all.items.length && !active.items.length) break;
    await sleep(1000);
  }
  await sleep(3000);
  const roC = (await api(`campaigns/${cid2}/concepts`)).body;
  const campRo = (await api(`campaigns/${cid2}`)).body;
  check("romanian: campaign stored with language ro and completed", campRo.language === "ro" && campRo.status === "COMPLETED", { language: campRo.language, status: campRo.status });
  await clickTab("/Strategy/");
  const roText = await evaluate("document.querySelector('[role=tabpanel]:not([hidden])').innerText");
  const titlesShown = roC.concepts.every((c) => roText.includes(c.title));
  check("romanian: strategy tab shows the Romanian concepts (diacritics, comma-below)", titlesShown && /[șțăâî]/.test(roText) && !/[şţ]/.test(roText),
    { titles: roC.concepts.map((c) => c.title) });
  const ENGLISH = /\b(the|and|with|your|this|that|when|feel|every|night|song|watch|story|behind|mood)\b/i;
  const copy = roC.concepts.flatMap((c) => [c.title, c.opening_hook, c.caption, ...c.scenes.map((s) => s.on_screen_text ?? "")]);
  check("romanian: no common English words in titles/hooks/captions/on-screen text", !copy.some((t) => ENGLISH.test(t)),
    copy.filter((t) => ENGLISH.test(t)));
  await scanContrast("workspace (ro): strategy");
  await screenshot("ro-strategy");

  summaryExtra.campaigns = { en: cid, ro: cid2 };
  exitCode = results.every((r) => r.pass) ? 0 : 1;
} catch (e) {
  check("script completed", false, String(e?.stack ?? e));
  try {
    await screenshot("99-failure");
  } catch {
    /* ignore */
  }
} finally {
  const summary = {
    web: WEB, api: API, passed: results.filter((r) => r.pass).length, failed: results.filter((r) => !r.pass).length,
    results, dialogs, console_errors: consoleErrors, contrast: contrastResults.map((c) => ({ ...c, fails: c.fails.slice(0, 15) })),
    screenshots: shots, ...summaryExtra,
  };
  writeFileSync(join(OUT, "summary.json"), JSON.stringify(summary, null, 2));
  console.log(JSON.stringify({ passed: summary.passed, failed: summary.failed, out: OUT }));
  try {
    await send("Browser.close");
  } catch {
    chrome.kill("SIGKILL");
  }
  await sleep(500);
  rmSync(profile, { recursive: true, force: true });
  process.exit(exitCode);
}
