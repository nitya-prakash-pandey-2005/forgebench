// Headless Edge screenshots over the Chrome DevTools Protocol (Node 24 built-in WebSocket).
// usage (from dashboard/web, server running): node scripts/screenshots.mjs <baseUrl> <outDir> <name=path[@height][#waitMs][!js]> ...
import { spawn } from "node:child_process";
import { mkdtempSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [, , base, outDir, ...specs] = process.argv;
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const prof = mkdtempSync(join(tmpdir(), "fb-cdp-"));
const port = 9333 + Math.floor(Math.random() * 300);
const proc = spawn(EDGE, ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${prof}`, "--no-first-run", "--hide-scrollbars", "--window-size=1600,1000", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let wsUrl;
for (let i = 0; i < 50 && !wsUrl; i++) {
  await sleep(200);
  try {
    const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    wsUrl = list.find((t) => t.type === "page")?.webSocketDebuggerUrl;
  } catch {}
}
if (!wsUrl) { console.error("no CDP"); proc.kill(); process.exit(1); }
const ws = new WebSocket(wsUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const pending = new Map();
const logs = [];
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") logs.push("EXC " + (m.params.exceptionDetails?.exception?.description ?? m.params.exceptionDetails?.text).slice(0, 300));
  if (m.method === "Runtime.consoleAPICalled" && ["error", "warning"].includes(m.params.type)) logs.push(m.params.type + " " + m.params.args.map((a) => a.value ?? a.description ?? "").join(" ").slice(0, 300));
});
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
await send("Page.enable");
await send("Runtime.enable");
// skip the FORGE OS boot sequence (once-per-session overlay) so captures show the dashboard itself
await send("Page.addScriptToEvaluateOnNewDocument", { source: "try { sessionStorage.setItem('fb.boot.v1', '1') } catch {}" });
for (const spec of specs) {
  const m = spec.match(/^([^=]+)=([^@#!]+)(?:@(\d+))?(?:#(\d+))?(?:!(.*))?$/);
  if (!m) { console.error("bad spec", spec); continue; }
  const [, name, path, h = "1000", wait = "2500", js] = m;
  logs.length = 0;
  await send("Emulation.setDeviceMetricsOverride", { width: 1600, height: Number(h), deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: base + path });
  await sleep(Number(wait));
  if (js) { await send("Runtime.evaluate", { expression: js, awaitPromise: true }); await sleep(Number(process.env.POSTWAIT || 1200)); }
  const shot = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  if (shot.result?.data) writeFileSync(join(outDir, name + ".png"), Buffer.from(shot.result.data, "base64"));
  console.log(name, shot.result?.data ? "ok" : JSON.stringify(shot.error), logs.length ? "\n  " + logs.join("\n  ") : "");
}
ws.close();
proc.kill();
await sleep(500);
try { rmSync(prof, { recursive: true, force: true }); } catch {}
process.exit(0);
