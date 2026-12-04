import { useSyncExternalStore } from "react";

// Tiny history router (no dependency): the FastAPI SPA fallback serves index.html for every path.
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());
if (typeof window !== "undefined") window.addEventListener("popstate", emit);

function subscribe(cb: () => void) {
  listeners.add(cb);
  return () => listeners.delete(cb);
}
const snap = () => window.location.pathname + window.location.search;

export function navigate(to: string, opts: { replace?: boolean } = {}) {
  const url = new URL(to, window.location.origin);
  const cur = new URLSearchParams(window.location.search).get("run");
  if (cur && !url.searchParams.has("run")) url.searchParams.set("run", cur);
  const next = url.pathname + url.search;
  if (next === snap()) return;
  if (opts.replace) window.history.replaceState(null, "", next);
  else window.history.pushState(null, "", next);
  emit();
  if (!opts.replace) window.scrollTo({ top: 0 });
}

export function useLocation() {
  const s = useSyncExternalStore(subscribe, snap, () => "/");
  const u = new URL(s, "http://x");
  return { path: u.pathname.replace(/\/+$/, "") || "/", params: u.searchParams };
}

export function setParam(key: string, value: string | null) {
  const url = new URL(window.location.href);
  if (value === null || value === "") url.searchParams.delete(key);
  else url.searchParams.set(key, value);
  window.history.replaceState(null, "", url.pathname + url.search);
  emit();
}

export function match(pattern: string, path: string): Record<string, string> | null {
  const p = pattern.split("/").filter(Boolean);
  const s = path.split("/").filter(Boolean);
  if (p.length !== s.length) return null;
  const out: Record<string, string> = {};
  for (let i = 0; i < p.length; i++) {
    if (p[i].startsWith(":")) out[p[i].slice(1)] = decodeURIComponent(s[i]);
    else if (p[i] !== s[i]) return null;
  }
  return out;
}
