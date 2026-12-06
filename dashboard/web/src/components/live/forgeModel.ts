// Pure fold of a live forge's events into what the Forge page draws (unit-tested in forgeModel.test.ts).
import type { LiveEvent } from "../../lib/sse";

export const STAGES = [
  { key: "generate", label: "Generate", hint: "Generators write candidate tasks" },
  { key: "validate", label: "Proof gate", hint: "Reference passes, starting code fails, mutants die" },
  { key: "amplify", label: "Amplify", hint: "Harden weak hidden tests" },
  { key: "vary", label: "Vary", hint: "Surface, structural and semantic variants" },
  { key: "validate_variants", label: "Prove variants", hint: "Every variant passes the same gate" },
  { key: "calibrate", label: "Calibrate", hint: "Null, reference and heuristic solvers" },
  { key: "analyse", label: "Analyse", hint: "IRT, memorisation, diversity" },
  { key: "export", label: "Export", hint: "tasks.jsonl, SWE-bench, EVIDENCE.md" },
] as const;

export type StageKey = (typeof STAGES)[number]["key"];
export type StageState = "idle" | "running" | "ok" | "skipped" | "crashed";

export interface StageView { state: StageState; done: number; total: number; ok: number; seconds: number | null; detail?: string }

export interface Chip {
  id: string;
  title: string;
  kind: string;
  language: string;
  origin: string;
  generator?: string | null;
  bin: "queue" | "proven" | "rejected";
  reasons: string[];
  mutation?: number | null;
  difficulty?: string | null;
  hardened?: { before?: number | null; after?: number | null } | null;
  variator?: string | null;
  tier?: string | null;
  order: number;
}

export interface LogLine { id: number; level: string; msg: string; ts?: string }

export interface ForgeView {
  runId: string | null;
  stages: Record<StageKey, StageView>;
  current: StageKey | null;
  chips: Chip[];
  counts: { generated: number; proven: number; rejected: number; variants: number; calibrated: number; hardened: number };
  logs: LogLine[];
  elapsed: number;
  /** most recent proof-gate decision (for the "now" readout) */
  last: { id: string; title: string; ok: boolean; reason?: string; stage: string } | null;
  end: { state: string; runId: string | null; sha: string | null; duration: number | null; errors: string[]; counts: Record<string, number>; identicalTo: string[] } | null;
}

const str = (x: unknown) => (typeof x === "string" ? x : x == null ? "" : String(x));
const numOrNull = (x: unknown) => (typeof x === "number" && Number.isFinite(x) ? x : null);
const MAX_LOGS = 500;

export function emptyForge(): ForgeView {
  const stages = Object.fromEntries(STAGES.map((s) => [s.key, { state: "idle", done: 0, total: 0, ok: 0, seconds: null }])) as unknown as Record<StageKey, StageView>;
  return { runId: null, stages, current: null, chips: [], counts: { generated: 0, proven: 0, rejected: 0, variants: 0, calibrated: 0, hardened: 0 }, logs: [], elapsed: 0, last: null, end: null };
}

const isStage = (s: unknown): s is StageKey => STAGES.some((x) => x.key === s);

/** Fold events into the view. Deterministic and side-effect free. */
export function foldForge(events: LiveEvent[]): ForgeView {
  const v = emptyForge();
  const byId = new Map<string, Chip>();
  let order = 0;
  const chipFor = (ev: LiveEvent): Chip => {
    const id = str(ev.task_id);
    let c = byId.get(id);
    if (!c) {
      c = { id, title: str(ev.title) || id, kind: str(ev.kind), language: str(ev.language), origin: str(ev.origin), generator: (ev.generator as string) ?? null, bin: "queue", reasons: [], order: order++ };
      byId.set(id, c);
      v.chips.push(c);
    }
    return c;
  };
  for (const ev of events) {
    v.elapsed = Math.max(v.elapsed, numOrNull(ev.t) ?? 0);
    switch (ev.type) {
      case "job":
        v.runId = str(ev.run_id) || null;
        break;
      case "stage_start":
        if (isStage(ev.stage)) {
          v.stages[ev.stage].state = "running";
          v.current = ev.stage;
        }
        break;
      case "progress":
        if (isStage(ev.stage)) {
          const s = v.stages[ev.stage];
          s.done = numOrNull(ev.done) ?? s.done;
          s.total = numOrNull(ev.total) ?? s.total;
          s.ok = numOrNull(ev.ok) ?? s.ok;
          if (ev.detail) s.detail = str(ev.detail);
        }
        break;
      case "stage_end":
        if (isStage(ev.stage)) {
          const s = v.stages[ev.stage];
          const st = str(ev.status);
          s.state = st === "ok" ? "ok" : st === "skipped" ? "skipped" : st === "interrupted" ? "crashed" : st === "crashed" ? "crashed" : "ok";
          s.seconds = numOrNull(ev.duration_s);
          if (s.total && s.done < s.total && s.state === "ok") s.done = s.total;
          if (v.current === ev.stage) v.current = null;
        }
        break;
      case "task": {
        const stage = str(ev.stage);
        if (stage === "generate") {
          chipFor(ev);
          v.counts.generated++;
        } else if (stage === "validate" || stage === "validate_variants") {
          const c = chipFor(ev);
          c.bin = ev.valid ? "proven" : "rejected";
          c.reasons = Array.isArray(ev.reasons) ? ev.reasons.map(str) : [];
          c.mutation = numOrNull(ev.mutation_score);
          v.last = { id: c.id, title: c.title, ok: c.bin === "proven", reason: c.reasons[0], stage };
        } else if (stage === "amplify") {
          const c = byId.get(str(ev.task_id));
          if (c && ev.status === "hardened") {
            c.hardened = { before: numOrNull(ev.before), after: numOrNull(ev.after) };
            c.mutation = numOrNull(ev.after) ?? c.mutation;
            const nid = str(ev.new_task_id);
            if (nid) {
              byId.delete(c.id);
              c.id = nid;
              byId.set(nid, c);
            }
            v.counts.hardened++;
          }
        } else if (stage === "vary") {
          const c = chipFor(ev);
          c.variator = (ev.variator as string) ?? null;
          c.tier = (ev.tier as string) ?? null;
          v.counts.variants++;
        } else if (stage === "calibrate") {
          const c = chipFor(ev);
          v.counts.calibrated++;
          if (ev.ok === false && Array.isArray(ev.problems) && ev.problems.length) {
            c.bin = "rejected";
            c.reasons = ev.problems.map(str);
            v.last = { id: c.id, title: c.title, ok: false, reason: c.reasons[0], stage };
          } else if (ev.difficulty) c.difficulty = str(ev.difficulty);
        }
        break;
      }
      case "log":
        v.logs.push({ id: ev.id, level: str(ev.level) || "INFO", msg: str(ev.msg), ts: ev.ts ? str(ev.ts) : undefined });
        break;
      case "end": {
        const counts = (ev.counts && typeof ev.counts === "object" ? ev.counts : {}) as Record<string, number>;
        v.end = { state: str(ev.state), runId: (ev.run_id as string) ?? null, sha: (ev.tasks_sha256 as string) ?? null, duration: numOrNull(ev.duration_s), errors: Array.isArray(ev.errors) ? ev.errors.map(str) : ev.error ? [str(ev.error)] : [], counts, identicalTo: Array.isArray(ev.identical_to) ? ev.identical_to.map(str) : [] };
        v.current = null;
        for (const s of STAGES) if (v.stages[s.key].state === "running") v.stages[s.key].state = ev.state === "completed" ? "ok" : "crashed";
        break;
      }
    }
  }
  if (v.logs.length > MAX_LOGS) v.logs = v.logs.slice(-MAX_LOGS);
  v.counts.proven = v.chips.filter((c) => c.bin === "proven").length;
  v.counts.rejected = v.chips.filter((c) => c.bin === "rejected").length;
  return v;
}
