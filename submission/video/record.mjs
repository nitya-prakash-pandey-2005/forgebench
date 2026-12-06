// Records the narrated demo: drives headless Edge over CDP through submission/video/scenes.json, saving screencast
// frames with wall-clock times. Each scene lasts as long as its narration (out/video/durations.json) plus a pad.
// usage (repo root, dashboard on 8765): node submission/video/record.mjs http://127.0.0.1:8765
import { spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const base = process.argv[2] ?? "http://127.0.0.1:8765";
const W = 1920, H = 1080, PAD = 0.9, LEAD = 0.35;
const only = process.argv[3]?.split(",");
const scenes = JSON.parse(readFileSync("submission/video/scenes.json", "utf8")).filter((s) => !only || only.includes(s.id));
const durs = JSON.parse(readFileSync("out/video/durations.json", "utf8"));
const FR = "out/video/frames";
rmSync(FR, { recursive: true, force: true });
mkdirSync(FR, { recursive: true });

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const prof = mkdtempSync(join(tmpdir(), "fb-rec-"));
const port = 9400 + Math.floor(Math.random() * 300);
const proc = spawn(EDGE, ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${prof}`, "--no-first-run", "--hide-scrollbars",
  `--window-size=${W},${H}`, "--force-device-scale-factor=1", "--autoplay-policy=no-user-gesture-required", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let wsUrl;
for (let i = 0; i < 60 && !wsUrl; i++) {
  await sleep(250);
  try { wsUrl = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === "page")?.webSocketDebuggerUrl; } catch {}
}
if (!wsUrl) { console.error("no CDP"); proc.kill(); process.exit(1); }
const ws = new WebSocket(wsUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const pending = new Map();
const frames = []; // [t, file]
const errors = [];
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
  if (m.method === "Page.screencastFrame") {
    const f = `${FR}/f${String(frames.length).padStart(6, "0")}.jpg`;
    writeFileSync(f, Buffer.from(m.params.data, "base64"));
    frames.push([Date.now() / 1000, f]);
    send("Page.screencastFrameAck", { sessionId: m.params.sessionId });
  }
  if (m.method === "Runtime.exceptionThrown") errors.push(String(m.params.exceptionDetails?.exception?.description ?? m.params.exceptionDetails?.text).slice(0, 200));
});
const js = async (expr) => (await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true })).result?.result?.value;
await send("Page.enable");
await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: 1, mobile: false });

const SCROLLER = `(() => { const c = [document.scrollingElement, ...document.querySelectorAll('main, [data-scroll], div')]
  .filter((e) => e && e.scrollHeight - e.clientHeight > 40 && getComputedStyle(e).overflowY !== 'visible' || e === document.scrollingElement);
  return c.sort((a, b) => (b.scrollHeight - b.clientHeight) - (a.scrollHeight - a.clientHeight))[0]; })()`;
const key = async (k) => {
  await send("Input.dispatchKeyEvent", { type: "keyDown", key: k, text: k.length === 1 ? k : undefined, windowsVirtualKeyCode: k === "Enter" ? 13 : k.toUpperCase().charCodeAt(0) });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: k, windowsVirtualKeyCode: k === "Enter" ? 13 : k.toUpperCase().charCodeAt(0) });
};
const act = {
  wait: (ms) => sleep(ms),
  scroll: (px, ms) => js(`new Promise((res) => { const el = ${SCROLLER}; const y0 = el.scrollTop, t0 = performance.now();
    const max = el.scrollHeight - el.clientHeight, y1 = Math.min(max, y0 + ${px});
    const step = (t) => { const p = Math.min(1, (t - t0) / ${ms}); const e = p < .5 ? 2*p*p : 1 - Math.pow(-2*p + 2, 2) / 2;
      el.scrollTop = y0 + (y1 - y0) * e; p < 1 ? requestAnimationFrame(step) : res(1); }; requestAnimationFrame(step); })`),
  clickText: async (sel, text) => {
    for (let i = 0; i < 40; i++) {
      const ok = await js(`(() => { const b = [...document.querySelectorAll(${JSON.stringify(sel)})].find((e) => e.textContent.toLowerCase().includes(${JSON.stringify(text.toLowerCase())}) && !e.disabled);
        if (b) { b.click(); return true; } return false; })()`);
      if (ok) return;
      await sleep(250);
    }
    errors.push(`click miss: ${text}`);
  },
  scrollToText: (text) => js(`(() => { const b = [...document.querySelectorAll('button, h2, h3')].find((e) => e.textContent.includes(${JSON.stringify(text)}));
    if (b) b.scrollIntoView({ behavior: 'smooth', block: 'center' }); return !!b; })()`).then((ok) => ok || errors.push(`scroll miss: ${text}`)),
  jarvis: async (q) => {
    await js(`window.dispatchEvent(new CustomEvent('jarvis:open', { detail: { question: ${JSON.stringify(q)} } }))`);
    await sleep(1400);
    const has = await js(`(() => { const i = document.getElementById('jarvis-input'); if (!i) return false; i.focus(); return i.value; })()`);
    if (!has) {
      await js(`document.getElementById('jarvis-input')?.focus()`);
      for (const ch of q) { await send("Input.insertText", { text: ch }); await sleep(35); }
    }
    await sleep(500);
    await key("Enter");
  },
  key: (k) => key(k),
};

const SC = { format: "jpeg", quality: 88, maxWidth: W, maxHeight: H, everyNthFrame: 1 };
await send("Page.startScreencast", SC);
await send("Page.navigate", { url: "about:blank" });
await sleep(500);
const t0 = Date.now() / 1000;
const marks = [];
let bootSkip = null;
for (const sc of scenes) {
  const len = durs[sc.id] + PAD + LEAD;
  const start = Date.now() / 1000;
  marks.push({ id: sc.id, start: start - t0, audio: start - t0 + LEAD });
  if (!sc.boot && !bootSkip) {
    bootSkip = (await send("Page.addScriptToEvaluateOnNewDocument", { source: "try { sessionStorage.setItem('fb.boot.v1', '1') } catch {}" })).result?.identifier;
  }
  await send("Page.navigate", { url: base + sc.path });
  await sleep(150);
  await send("Page.stopScreencast");
  await send("Page.startScreencast", SC);
  const run = (async () => { await sleep(sc.wait ?? 1200); for (const [a, ...args] of sc.actions ?? []) await act[a](...args); })();
  await Promise.race([run, sleep(len * 1000)]);
  const left = start + len - Date.now() / 1000;
  if (left > 0) await sleep(left * 1000);
  console.log(sc.id, (Date.now() / 1000 - t0).toFixed(1));
}
const tEnd = Date.now() / 1000;
await send("Page.stopScreencast");
await sleep(300);
// ffmpeg concat list: each frame shown until the next one
const kept = frames.filter(([t]) => t >= t0 - 0.05);
const pre = frames.filter(([t]) => t < t0).pop();
if (pre) kept.unshift([t0, pre[1]]);
let list = "ffconcat version 1.0\n";
kept.forEach(([t, f], i) => {
  const next = i + 1 < kept.length ? kept[i + 1][0] : tEnd;
  list += `file '${f.split("/").pop()}'\nduration ${Math.max(0.001, next - Math.max(t, t0)).toFixed(3)}\n`;
});
list += `file '${kept.at(-1)[1].split("/").pop()}'\n`;
writeFileSync(`${FR}/list.ffconcat`, list);
writeFileSync("out/video/marks.json", JSON.stringify({ total: tEnd - t0, marks }, null, 1));
console.log("frames", kept.length, "total", (tEnd - t0).toFixed(1), "errors", JSON.stringify(errors));
ws.close();
proc.kill();
try { rmSync(prof, { recursive: true, force: true }); } catch {}
