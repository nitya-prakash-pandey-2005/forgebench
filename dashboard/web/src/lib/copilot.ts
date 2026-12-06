// FORGE copilot ("JARVIS") + dataset builder client: types, API calls and pure helpers (tested in copilot.test.ts).
import { api, runPath } from "./api";

// ------------------------------------------------------------------ copilot types
export interface Fact { label: string; value: unknown; display: string }
export interface Citation { id: string; title: string; detail?: string; href: string; status?: string | null; kind?: string | null; language?: string | null }
export interface CopilotAction { label: string; href: string }
export interface CopilotAnswer {
  run_id: string;
  question: string;
  intent: string;
  title: string;
  text: string;
  speech: string;
  facts: Fact[];
  citations: Citation[];
  actions: CopilotAction[];
  table?: { columns: string[]; rows: unknown[][] } | null;
  suggestions: string[];
  notes?: string[];
  source: string;
}
export interface CopilotStatus {
  engine: string;
  llm: { available: boolean; model?: string | null; models?: string[]; reason?: string };
  suggestions: string[];
}
export interface PhraseResp { available: boolean; model?: string | null; text?: string | null; reason?: string | null }
export interface TourStep { id: string; path: string; title: string; requirement?: string | null; caption: string; beyond?: string | null; targets: string[] }
export interface TourResp { run_id: string; track?: string; steps: TourStep[] }

export const copilotStatus = () => api<CopilotStatus>("/api/copilot/status");
export const askCopilot = (run: string, question: string) =>
  api<CopilotAnswer>(runPath(run, "/copilot/ask"), { method: "POST", body: JSON.stringify({ question }) });
export const phraseCopilot = (run: string, question: string) =>
  api<PhraseResp>(runPath(run, "/copilot/phrase"), { method: "POST", body: JSON.stringify({ question }) });
export const fetchTour = (run: string) => api<TourResp>(runPath(run, "/copilot/tour"));

// ------------------------------------------------------------------ answer text -> blocks
// The engine writes paragraphs separated by blank lines, "- " bullet lines, **bold**, *em*, `code` and [[task:<id>]] citations.
export type Inline =
  | { t: "text"; v: string }
  | { t: "bold"; v: string }
  | { t: "em"; v: string }
  | { t: "code"; v: string }
  | { t: "cite"; id: string };
export interface Block { kind: "p" | "li"; inlines: Inline[] }

const INLINE_RE = /\[\[task:([^\]]+)\]\]|\*\*([^*]+)\*\*|`([^`]+)`|\*([^*]+)\*/g;

export function parseInlines(s: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  for (const m of s.matchAll(INLINE_RE)) {
    const i = m.index ?? 0;
    if (i > last) out.push({ t: "text", v: s.slice(last, i) });
    if (m[1] !== undefined) out.push({ t: "cite", id: m[1] });
    else if (m[2] !== undefined) out.push({ t: "bold", v: m[2] });
    else if (m[3] !== undefined) out.push({ t: "code", v: m[3] });
    else if (m[4] !== undefined) out.push({ t: "em", v: m[4] });
    last = i + m[0].length;
  }
  if (last < s.length) out.push({ t: "text", v: s.slice(last) });
  return out;
}

export function parseAnswer(text: string): Block[] {
  const blocks: Block[] = [];
  for (const para of (text || "").split(/\n{2,}/)) {
    const lines = para.split("\n").filter((l) => l.trim());
    let buf: string[] = [];
    const flush = () => {
      if (buf.length) blocks.push({ kind: "p", inlines: parseInlines(buf.join(" ")) });
      buf = [];
    };
    for (const ln of lines) {
      const m = /^\s*-\s+(.*)$/.exec(ln);
      if (m) {
        flush();
        blocks.push({ kind: "li", inlines: parseInlines(m[1]) });
      } else buf.push(ln.trim());
    }
    flush();
  }
  return blocks;
}

/** Visible "length" of a block list for the typing effect: text counts its characters, a citation counts 1. */
export function blocksLength(blocks: Block[]): number {
  let n = 0;
  for (const b of blocks) for (const x of b.inlines) n += x.t === "cite" ? 1 : x.v.length;
  return n;
}

/** First `n` visible units of `blocks` (typing effect); `tail` reports whether the cut falls inside a text run. */
export function truncateBlocks(blocks: Block[], n: number): Block[] {
  const out: Block[] = [];
  let left = n;
  for (const b of blocks) {
    if (left <= 0) break;
    const inl: Inline[] = [];
    for (const x of b.inlines) {
      if (left <= 0) break;
      if (x.t === "cite") {
        inl.push(x);
        left -= 1;
      } else if (x.v.length <= left) {
        inl.push(x);
        left -= x.v.length;
      } else {
        inl.push({ ...x, v: x.v.slice(0, left) });
        left = 0;
      }
    }
    out.push({ kind: b.kind, inlines: inl });
  }
  return out;
}

/** Strip markup for speech synthesis. */
export function plainSpeech(text: string): string {
  return text
    .replace(/\[\[task:[^\]]+\]\]/g, "this task")
    .replace(/\*\*|`|\*/g, "")
    .replace(/^\s*-\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 600);
}

/** True when the key event should toggle the copilot (plain J outside text fields). */
export function isJarvisHotkey(e: Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "altKey" | "target">): boolean {
  if (e.metaKey || e.ctrlKey || e.altKey) return false;
  if (e.key !== "j" && e.key !== "J") return false;
  // the review queue uses j / k to move between tasks
  if (typeof window !== "undefined" && window.location.pathname.startsWith("/review")) return false;
  const t = e.target as HTMLElement | null;
  if (!t || typeof t !== "object") return true;
  const tag = (t.tagName || "").toLowerCase();
  return !(tag === "input" || tag === "textarea" || tag === "select" || t.isContentEditable);
}

// ------------------------------------------------------------------ dataset builder
export const BUILDER_FACETS = ["kind", "language", "difficulty", "generator", "tier", "origin", "domain", "bug_type"] as const;
export type BuilderFacet = (typeof BUILDER_FACETS)[number];
export const BUILDER_SCALARS = ["min_mutation", "max_mutation", "outcome", "solver", "q"] as const;

export interface SolverQuality { solver: string; passed: number; attempts: number; control: boolean; pass_rate: number | null }
export interface BuilderPreview {
  run_id: string;
  filters: Record<string, unknown>;
  total: number;
  all: number;
  facets: Record<string, Record<string, number>>;
  solvers: string[];
  composition: {
    kind_language: Record<string, Record<string, number>>;
    generator: Record<string, number>;
    tier: Record<string, number>;
    difficulty: Record<string, number>;
    mutation_histogram: { lo: number; hi: number; count: number }[];
  };
  quality: {
    tasks: number; families: number; base: number; variants: number; multi_tier_families: number;
    mutation: { mean: number | null; min: number | null; max: number | null; strong_share: number | null; strong_threshold: number };
    tests: { fail_to_pass: number; pass_to_pass: number };
    acceptance: { total: number; mapped: number; coverage: number | null };
    certificates: number;
    contamination: { max: number | null; flagged: number };
    mean_distance: number | null;
    solvers: SolverQuality[];
  };
  selection_sha256: string;
  source: { tasks_sha256?: string | null; seed?: unknown; tasks_match?: boolean | null };
  items: { id: string; title: string; kind?: string; language?: string; difficulty?: string; tier?: string | null; generator?: string; mutation_score?: number | null; pass_rate?: number | null; family_id?: string; origin?: string }[];
}

/** Builder query string from URL params: only known keys, stable order (so identical filters share a cache entry). */
export function builderQuery(params: URLSearchParams): string {
  const out = new URLSearchParams();
  for (const k of [...BUILDER_FACETS, ...BUILDER_SCALARS]) {
    const v = params.get(k);
    if (v !== null && v !== "") out.set(k, v);
  }
  return out.toString();
}

export const builderPreviewPath = (run: string, qs: string) => runPath(run, `/builder/preview${qs ? `?${qs}` : ""}`);
export const builderExportPath = (run: string, fmt: "tasks" | "swebench" | "hf", qs: string) =>
  runPath(run, `/builder/export/${fmt}${qs ? `?${qs}` : ""}`);

/** Toggle `value` in a comma-separated multi-value param; returns the new param value ("" = cleared). */
export function toggleCsv(current: string | null, value: string): string {
  const set = new Set((current ?? "").split(",").filter(Boolean));
  if (set.has(value)) set.delete(value);
  else set.add(value);
  return [...set].sort().join(",");
}
