// Live job streams (Server-Sent Events) from dashboard/live.py.
//
//   POST /api/live/{forge|studio|replay}  -> { job: JobSnapshot }
//   GET  /api/live/jobs/{id}/events       -> SSE, one JSON event per message, last one has type "end"
//
// EventSource reconnects on its own and sends Last-Event-ID, so the server resumes where the stream broke.
import { useEffect, useRef, useState } from "react";
import { api } from "./api";

export interface LiveEvent {
  id: number;
  type: string;
  /** seconds since the job started */
  t: number;
  [key: string]: unknown;
}

export interface JobSnapshot {
  id: string;
  kind: "forge" | "studio" | "replay" | string;
  state: "running" | "completed" | "failed" | "cancelled" | string;
  meta: Record<string, unknown>;
  created: number;
  finished: number | null;
  events: number;
  result: Record<string, unknown> | null;
  elapsed_s: number;
}

export interface LiveStatus {
  forge: { enabled: boolean; busy: boolean; job: JobSnapshot | null };
  studio: { busy: boolean; job: JobSnapshot | null };
  jobs: JobSnapshot[];
}

export const jobEventsUrl = (jobId: string) => `/api/live/jobs/${encodeURIComponent(jobId)}/events`;

/** POST a JSON body to a live endpoint and return the job it started (throws ApiError with the server's message). */
export async function startJob(kind: "forge" | "studio" | "replay", body: unknown): Promise<JobSnapshot> {
  if (isRecorded()) return startRecorded(kind, (body ?? {}) as Record<string, unknown>);
  const res = await api<{ job: JobSnapshot }>(`/api/live/${kind}`, { method: "POST", body: JSON.stringify(body ?? {}) });
  return res.job;
}

export const cancelJob = async (jobId: string) => {
  if (jobId.startsWith(REC)) {
    playing.get(jobId)?.();
    return { ok: true, state: "cancelled" };
  }
  return api<{ ok: boolean; state: string }>(`/api/live/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
};

export const liveStatus = (): Promise<LiveStatus> =>
  isRecorded()
    ? Promise.resolve({ forge: { enabled: true, busy: false, job: null }, studio: { busy: false, job: null }, jobs: [] })
    : api<LiveStatus>("/api/live/status");

/** Forge / Studio settings (generators, limits); a saved copy on the hosted demo. */
export const liveOptions = <T,>(): Promise<T> => (isRecorded() ? fetchJson<T>(`${REC_BASE}options.json`) : api<T>("/api/live/options"));

// ---------------------------------------------------------------- recorded mode
// The hosted demo (e.g. Vercel) cannot run code, so live endpoints answer 403 there. Instead the UI plays back
// real runs captured from a local server (dashboard/recordings/record_live.py), at the speed they ran.
// Recorded mode is on for any host other than localhost, or with ?recorded=1.

const REC = "rec:";
const REC_BASE = "/recordings/";
const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "::1", "[::1]"]);

export function isRecorded(): boolean {
  if (typeof window === "undefined") return false;
  const q = new URLSearchParams(window.location.search).get("recorded");
  if (q === "1") sessionStorage.setItem("fb.recorded", "1");
  if (q === "0") sessionStorage.removeItem("fb.recorded");
  return !LOCAL_HOSTS.has(window.location.hostname) || sessionStorage.getItem("fb.recorded") === "1";
}

export interface Recording {
  name: string;
  kind: string;
  request: Record<string, unknown>;
  recorded_at: string;
  job: JobSnapshot;
  events: LiveEvent[];
}

/** Proof replays that were recorded, as [run id, task id]. */
export const RECORDED_REPLAYS: [string, string][] = [
  ["full", "synthetic-205744451e"],
  ["full", "mined-14904c1996"],
  ["full", "synthetic-0aaec02221"],
  ["full", "synthetic-0c8d9f006c"],
  ["full", "synthetic-102363618b"],
  ["full", "synthetic-13e84d3099"],
  ["codebase", "mined-8959640fa2"],
  ["codebase", "synthetic-15cfb63883"],
];

export const hasRecordedReplay = (runId: string, taskId: string) =>
  RECORDED_REPLAYS.some(([r, t]) => r === runId && t === taskId);

async function fetchJson<T>(url: string): Promise<T> {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`could not load ${url} (${res.status})`);
  return (await res.json()) as T;
}

const recCache = new Map<string, Promise<Recording>>();
export const loadRecording = (name: string) => {
  let p = recCache.get(name);
  if (!p) {
    p = fetchJson<Recording>(`${REC_BASE}${encodeURIComponent(name)}.json`);
    p.catch(() => recCache.delete(name));
    recCache.set(name, p);
  }
  return p;
};

function recordingFor(kind: string, body: Record<string, unknown>): string {
  if (kind === "forge") return "forge";
  if (kind === "studio") return body.repo_path ? "studio-byo" : `studio-${String(body.generator ?? "synthetic")}`;
  const run = String(body.run_id ?? "");
  const task = String(body.task_id ?? "");
  if (!hasRecordedReplay(run, task)) {
    const list = RECORDED_REPLAYS.map(([r, t]) => `${t} (run ${r})`).join(", ");
    throw new Error(`This hosted demo cannot run code, so it plays recorded proof replays. Recorded tasks: ${list}. Install ForgeBench locally to replay any task.`);
  }
  return `replay-${run}-${task}`;
}

let recSeq = 0;
async function startRecorded(kind: string, body: Record<string, unknown>): Promise<JobSnapshot> {
  const name = recordingFor(kind, body);
  const rec = await loadRecording(name);
  recSeq += 1;
  return { ...rec.job, id: `${REC}${name}:${recSeq}`, state: "running", finished: null, result: null, events: 0, elapsed_s: 0 };
}

/** cancel functions of recordings being played, by job id */
const playing = new Map<string, () => void>();

function playRecording(
  jobId: string,
  handlers: { onEvent: (ev: LiveEvent) => void; onEnd?: (ev: LiveEvent) => void; onError?: (msg: string) => void },
): () => void {
  const name = jobId.slice(REC.length).replace(/:\d+$/, "");
  const timers: ReturnType<typeof setTimeout>[] = [];
  let closed = false;
  let lastId = 0;
  let lastT = 0;
  const stop = () => {
    closed = true;
    timers.forEach(clearTimeout);
    playing.delete(jobId);
  };
  playing.set(jobId, () => {
    if (closed) return;
    stop();
    const ev: LiveEvent = { id: lastId + 1, type: "end", t: lastT, state: "cancelled" };
    handlers.onEvent(ev);
    handlers.onEnd?.(ev);
  });
  const t0 = Date.now();
  loadRecording(name).then(
    (rec) => {
      if (closed) return;
      for (const ev of rec.events) {
        const due = Math.max(0, ev.t * 1000 - (Date.now() - t0));
        timers.push(setTimeout(() => {
          if (closed) return;
          lastId = ev.id;
          lastT = ev.t;
          handlers.onEvent(ev);
          if (ev.type === "end") {
            stop();
            handlers.onEnd?.(ev);
          }
        }, due));
      }
    },
    (e) => {
      if (!closed) handlers.onError?.(e instanceof Error ? e.message : String(e));
    },
  );
  return stop;
}

/** Parse one SSE `data:` payload; null when it is not a live event. */
export function parseEvent(data: string): LiveEvent | null {
  try {
    const ev = JSON.parse(data) as LiveEvent;
    return ev && typeof ev === "object" && typeof ev.type === "string" && typeof ev.id === "number" ? ev : null;
  } catch {
    return null;
  }
}

/**
 * Subscribe to a job's event stream. Calls `onEvent` once per event (in order, never twice for the same id)
 * and `onEnd` after the final "end" event. Returns an unsubscribe function.
 */
export function openJobStream(
  jobId: string,
  handlers: { onEvent: (ev: LiveEvent) => void; onEnd?: (ev: LiveEvent) => void; onError?: (msg: string) => void },
): () => void {
  if (jobId.startsWith(REC)) return playRecording(jobId, handlers);
  let closed = false;
  let last = -1;
  const es = new EventSource(jobEventsUrl(jobId));
  es.onmessage = (msg) => {
    const ev = parseEvent(msg.data);
    if (!ev || ev.id <= last) return;
    last = ev.id;
    handlers.onEvent(ev);
    if (ev.type === "end") {
      closed = true;
      es.close();
      handlers.onEnd?.(ev);
    }
  };
  es.onerror = () => {
    if (closed) return;
    // CLOSED = the server refused (e.g. 404 unknown job after a restart); CONNECTING = automatic retry
    if (es.readyState === EventSource.CLOSED) {
      closed = true;
      handlers.onError?.("the live stream closed (was the server restarted?)");
    }
  };
  return () => {
    closed = true;
    es.close();
  };
}

export interface JobStream {
  events: LiveEvent[];
  end: LiveEvent | null;
  error: string | null;
}

/**
 * React hook: every event of a job so far (batched to one render per animation frame) plus the "end" event.
 * Pass `null` to stay idle; a new job id resets the list.
 */
export function useJobStream(jobId: string | null): JobStream {
  const [state, setState] = useState<JobStream>({ events: [], end: null, error: null });
  const buf = useRef<LiveEvent[]>([]);
  useEffect(() => {
    setState({ events: [], end: null, error: null });
    buf.current = [];
    if (!jobId) return;
    let frame = 0;
    const flush = () => {
      frame = 0;
      const add = buf.current;
      if (!add.length) return;
      buf.current = [];
      setState((s) => ({ ...s, events: s.events.concat(add), end: add.find((e) => e.type === "end") ?? s.end }));
    };
    const schedule = () => {
      if (frame) return;
      frame = typeof requestAnimationFrame === "function" && document.visibilityState !== "hidden"
        ? requestAnimationFrame(flush)
        : (setTimeout(flush, 50) as unknown as number);
    };
    const stop = openJobStream(jobId, {
      onEvent: (ev) => {
        buf.current.push(ev);
        schedule();
      },
      onEnd: () => flush(),
      onError: (msg) => setState((s) => ({ ...s, error: msg })),
    });
    return () => {
      stop();
      if (frame) {
        cancelAnimationFrame?.(frame);
        clearTimeout(frame);
      }
    };
  }, [jobId]);
  return state;
}
