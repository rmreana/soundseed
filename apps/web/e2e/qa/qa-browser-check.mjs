#!/usr/bin/env node
/**
 * QA browser check (Phase 5) — drives the REAL web UI against the REAL API with headless Google Chrome
 * over the DevTools protocol. No dependencies: Node's built-in WebSocket/fetch + child_process.
 *
 * Flow: /campaigns/new -> pick the demo track -> fill fields with XSS fixture strings -> submit ->
 * wait for the real backend jobs to finish -> studio shows >= 3 <video> elements that reach
 * readyState >= 2 with a 9:16 intrinsic size -> every download link returns an MP4 attachment ->
 * XSS strings render as text, nothing injected, no JS dialog fired.
 *
 * Usage (servers must already run on spare ports, see docs/TEST_PLAN.md "Results"):
 *   WEB=http://127.0.0.1:3013 API=http://127.0.0.1:8013 TRACK=/abs/path/soundseed-demo-track.wav \
 *   OUT=/abs/scratch/dir node apps/web/e2e/qa/qa-browser-check.mjs
 * Exit code 0 = all checks passed; 1 = at least one failed (details in the JSON summary).
 */
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const WEB = process.env.WEB ?? "http://127.0.0.1:3013";
const API = process.env.API ?? "http://127.0.0.1:8013";
const TRACK = process.env.TRACK;
const OUT = process.env.OUT ?? tmpdir();
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const TIMEOUT_MS = Number(process.env.TIMEOUT_MS ?? 600_000);
if (!TRACK) throw new Error("TRACK=<absolute path to an audio file> is required");
for (const u of [WEB, API]) {
  const h = new URL(u).hostname;
  if (!["127.0.0.1", "localhost", "[::1]"].includes(h)) throw new Error(`refusing non-loopback target ${u}`);
}

const XSS = {
  title: `<img src=x onerror="window.__qa_xss=1;alert(1)">QA`,
  artist: `<script>window.__qa_xss=2;alert(2)</script>`,
  lyrics: `"><svg onload="window.__qa_xss=3;alert(3)"></svg>\njavascript:alert(4)`,
};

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

let exitCode = 1;
const shots = [];
try {
  // ---- 1. create campaign through the form ----------------------------------------------------------
  await navigate(`${WEB}/campaigns/new`);
  await waitFor("!!document.querySelector('input[type=file]')", 30_000, "file input");
  const { root } = await S("DOM.getDocument", { depth: -1 });
  const { nodeId } = await S("DOM.querySelector", { nodeId: root.nodeId, selector: "input[type=file]" });
  await S("DOM.setFileInputFiles", { nodeId, files: [TRACK] });
  await sleep(500);
  check("form: song title set", await evaluate(`(${SET_BY_LABEL})('Song title', ${JSON.stringify(XSS.title)})`));
  check("form: artist set", await evaluate(`(${SET_BY_LABEL})('Artist', ${JSON.stringify(XSS.artist)})`));
  check("form: lyrics set", await evaluate(`(${SET_BY_LABEL})('Lyrics', ${JSON.stringify(XSS.lyrics)})`));
  shots.push(await screenshot("01-new-campaign-form"));
  const t0 = Date.now();
  await evaluate("document.querySelector('form').requestSubmit(), true");
  const path = await waitFor(
    "/^\\/campaigns\\/[0-9a-f]{32}$/.test(location.pathname) && location.pathname",
    120_000,
    "redirect to the campaign workspace",
  );
  const cid = path.split("/").pop();
  check("create + upload + run started from the UI", true, { campaign_id: cid });

  // ---- 2. wait for REAL backend job state ------------------------------------------------------------
  let camp;
  for (;;) {
    if (Date.now() - t0 > TIMEOUT_MS) throw new Error("pipeline did not finish in time");
    const active = await (await fetch(`${API}/api/v1/campaigns/${cid}/jobs?active=true`)).json();
    const all = await (await fetch(`${API}/api/v1/campaigns/${cid}/jobs`)).json();
    if (all.items.length && !active.items.length) break;
    await sleep(1000);
  }
  camp = await (await fetch(`${API}/api/v1/campaigns/${cid}`)).json();
  check("backend: campaign COMPLETED with >= 3 videos", camp.status === "COMPLETED" && camp.video_count >= 3,
    { status: camp.status, video_count: camp.video_count, seconds: Math.round((Date.now() - t0) / 1000) });
  check("backend: XSS strings stored verbatim (as data)", camp.song_title === XSS.title && camp.artist_name === XSS.artist);

  // ---- 3. studio: playable vertical videos ----------------------------------------------------------
  await waitFor("document.querySelectorAll('video').length >= 3 || !!document.querySelector('[role=tab]')", 60_000);
  const n = await evaluate("document.querySelectorAll('video').length");
  if (n < 3) {
    await evaluate(`(() => { const t = [...document.querySelectorAll('[role=tab]')].find(x => /studio/i.test(x.textContent)); t && t.click(); return true; })()`);
  }
  await waitFor("document.querySelectorAll('video').length >= 3", 60_000, ">= 3 <video> elements in the studio");
  const vids = await evaluate(`(async () => {
    const out = [];
    for (const v of document.querySelectorAll('video')) {
      v.muted = true;
      try { await v.play(); } catch (e) { /* reported via readyState */ }
      const end = Date.now() + 20000;
      while (v.readyState < 2 && !v.error && Date.now() < end) await new Promise(r => setTimeout(r, 100));
      v.pause();
      out.push({ readyState: v.readyState, w: v.videoWidth, h: v.videoHeight, error: v.error ? v.error.code : null,
                 duration: v.duration, src: v.currentSrc });
    }
    return out;
  })()`);
  check("studio: >= 3 <video> elements", vids.length >= 3, { count: vids.length });
  vids.forEach((v, i) => {
    check(`studio: video ${i + 1} readyState >= 2`, v.readyState >= 2 && v.error === null, v);
    check(`studio: video ${i + 1} is 9:16`, v.w > 0 && Math.abs(v.w / v.h - 9 / 16) < 0.01, { w: v.w, h: v.h });
    check(`studio: video ${i + 1} src is the API stream`, v.src.startsWith(`${API}/api/v1/videos/`), v.src);
  });
  shots.push(await screenshot("02-studio"));

  // ---- 4. download links ---------------------------------------------------------------------------
  const hrefs = await evaluate("[...document.querySelectorAll('a[download]')].map(a => a.href)");
  check("studio: download links present", hrefs.length >= 1, { count: hrefs.length });
  for (const href of [...new Set(hrefs)]) {
    const r = await fetch(href, { headers: { Origin: WEB } });
    const buf = Buffer.from(await r.arrayBuffer());
    check(`download ${href.split("/").slice(-2, -1)[0]}`, r.status === 200
      && r.headers.get("content-type") === "video/mp4"
      && (r.headers.get("content-disposition") ?? "").startsWith("attachment")
      && buf.subarray(4, 8).toString("latin1") === "ftyp",
      { status: r.status, bytes: buf.length, cd: r.headers.get("content-disposition") });
  }

  // ---- 5. XSS fixtures render as text -------------------------------------------------------------
  const xssState = async (where) => {
    const s = await evaluate(`({
      flag: window.__qa_xss ?? null,
      injectedImg: !!document.querySelector('img[src="x"]'),
      injectedSvg: !!document.querySelector('svg[onload]'),
      inlineScripts: [...document.querySelectorAll('script')].filter(s => (s.textContent||'').includes('__qa_xss')).length,
      titleShown: document.body.innerText.includes(${JSON.stringify(XSS.title)}),
    })`);
    check(`xss (${where}): no script ran, nothing injected`, s.flag === null && !s.injectedImg && !s.injectedSvg
      && s.inlineScripts === 0, s);
    return s;
  };
  const ws1 = await xssState("workspace");
  check("xss (workspace): title rendered literally as text", ws1.titleShown);
  // Strategy tab renders lyrics-derived/brief text too.
  await evaluate(`(() => { const t = [...document.querySelectorAll('[role=tab]')].find(x => /strategy/i.test(x.textContent)); t && t.click(); return true; })()`);
  await sleep(1000);
  await xssState("strategy tab");
  await evaluate(`(() => { const t = [...document.querySelectorAll('[role=tab]')].find(x => /music/i.test(x.textContent)); t && t.click(); return true; })()`);
  await sleep(1000);
  await xssState("music tab");
  await navigate(`${WEB}/campaigns`);
  await waitFor(`document.body.innerText.includes(${JSON.stringify(XSS.title)})`, 30_000, "campaign list shows the title");
  const ls = await xssState("campaign list");
  check("xss (campaign list): title rendered literally as text", ls.titleShown);
  shots.push(await screenshot("03-campaign-list"));
  check("no JavaScript dialog fired", dialogs.length === 0, dialogs);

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
    failed: results.filter((r) => !r.pass).length, results, dialogs, console_errors: consoleErrors, screenshots: shots,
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
