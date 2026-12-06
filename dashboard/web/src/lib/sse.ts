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
  const res = await api<{ job: JobSnapshot }>(`/api/live/${kind}`, { method: "POST", body: JSON.stringify(body ?? {}) });
  return res.job;
}

export const cancelJob = (jobId: string) =>
  api<{ ok: boolean; state: string }>(`/api/live/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });

export const liveStatus = () => api<LiveStatus>("/api/live/status");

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
