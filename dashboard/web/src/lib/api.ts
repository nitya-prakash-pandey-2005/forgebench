// Typed (but defensive) client for the FastAPI backend in dashboard/app.py.
// Every field is optional on purpose: runs can be partial (crashed, fallback components, older schema).

export type Dict<T = unknown> = Record<string, T>;
export type Counts = Dict<number>;

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { headers: { Accept: "application/json", ...(init?.body ? { "Content-Type": "application/json" } : {}) }, ...init });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const j = await res.json();
      msg = typeof j?.detail === "string" ? j.detail : JSON.stringify(j?.detail ?? j).slice(0, 300);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, msg);
  }
  return (await res.json()) as T;
}

export const runPath = (run: string, p = "") => `/api/runs/${encodeURIComponent(run)}${p}`;

export interface RunBrief {
  id: string;
  name?: string;
  status?: string;
  started_at?: string | null;
  finished_at?: string | null;
  duration_s?: number | null;
  seed?: number | string | null;
  profile?: string | null;
  tasks?: number | null;
  exported?: number | null;
  candidates?: number | null;
  valid?: number | null;
  valid_pct?: number | null;
  variants?: number | null;
  fallbacks_used?: number | null;
}
export interface RunsResp { runs: RunBrief[]; latest: string | null }

export interface ReviewCounts { approved?: number; rejected?: number; flagged?: number; decided?: number; pending?: number; total?: number; log_entries?: number }

export interface FunnelStep { stage: string; label?: string; count?: number | null; detail?: string }
export interface StageStrip { key: string; label?: string; description?: string; count?: number | null; duration_s?: number | null; crashed?: boolean | null }
export interface SolverStat { solver: string; attempts?: number; passed?: number; pass_rate?: number | null; mean_duration_s?: number | null; control?: boolean; oracle?: boolean }

export interface Overview {
  run?: {
    id?: string; name?: string; status?: string; path?: string; started_at?: string | null; finished_at?: string | null;
    duration_s?: number | null; seed?: number | string | null; profile?: string | null; runner?: string | null; python?: string | null;
    forgebench_version?: string | null; code_sha256?: string | null; fallback_roles?: string[]; components?: number; warnings?: number; errors?: unknown[];
  };
  kpis?: {
    tasks_minted?: number; candidates?: number;
    validity?: { yield?: number | null; valid?: number; checked?: number; base_yield?: number | null; variant_yield?: number | null };
    mutation?: { mean?: number | null; mean_valid?: number | null; before?: number | null; after?: number | null; amplified?: boolean; tasks_amplified?: number; added_tests?: number };
    families?: { count?: number; total?: number; mean_size?: number | null; variants?: number };
    determinism?: { tasks_sha256?: string | null; recorded?: string | null; match?: boolean | null; repro_verified?: boolean | null; files_ok?: number; files_checked?: number; seed?: number | string | null };
    contamination?: { flagged?: number; checked?: number; threshold?: number | null };
    traceability?: { fail_to_pass_tests?: number; pass_to_pass_tests?: number; tasks_with_f2p?: number; ac_total?: number; ac_mapped?: number; ac_coverage?: number | null; tasks_with_requirements?: number; tasks_fully_mapped?: number; certificates?: number };
  } & Dict;
  stage_strip?: StageStrip[];
  difficulty?: Counts; kinds?: Counts; languages?: Counts; origins?: Counts; bug_types?: Counts; variators?: Counts; generators?: Counts; tiers?: Counts;
  mutation_histogram?: { lo: number; hi: number; count: number }[];
  solvers?: SolverStat[];
  top_reasons?: Counts;
  funnel?: FunnelStep[];
  flagship?: { id: string; title?: string; why?: string } | null;
  review?: ReviewCounts;
}

export interface TaskRow {
  id: string; title?: string; kind?: string; language?: string; origin?: string; parent_id?: string | null; family_id?: string | null;
  status?: string; valid?: boolean; rejected_stage?: string | null; reasons?: string[]; difficulty?: string | null; tier?: string | null;
  variator?: string | null; distance?: number | null; mutation_score?: number | null; mutation_before?: number | null; mutation_after?: number | null;
  amplified?: boolean; pass_rate?: number | null; contamination?: number | null; contaminated?: boolean; irt_b?: number | null;
  bug_type?: string | null; generator?: string | null; domain?: string | null; repo?: string | null; license?: string | null; tags?: string[];
  n_files?: number; n_tests?: number; n_requirements?: number; children?: number; superseded_by?: string | null; review?: string | null;
}
export interface TasksResp { total: number; all: number; items: TaskRow[]; facets?: Dict<Counts> }

export interface Check { key: string; label?: string; state?: "pass" | "fail" | "warn" | "na" | string; detail?: string | null; source?: string }
export interface TestRef { id: string; file?: string | null; name?: string; role?: "fail_to_pass" | "pass_to_pass" | null; passed?: boolean | null; original_passed?: boolean | null; acs?: string[]; amplified?: boolean }
export interface FileView { path: string; content?: string; language?: string; lines?: number }
export interface DiffView { path: string; status?: string; diff?: string; added?: number; removed?: number; old?: string | null; new?: string | null; language?: string }
export interface Attempt { solver: string; passed?: boolean; duration_s?: number | null; error?: string | null }
export interface ReviewRecord { task_id?: string; decision?: string; note?: string; reviewer?: string; at?: string; ts?: string; decided_at?: string }

export interface TaskDetail {
  task?: Dict & { task_id?: string; title?: string; prompt?: string; kind?: string; language?: string; origin?: string; parent_id?: string | null; tags?: string[]; source?: Dict; difficulty?: string | null; metadata?: Dict };
  row?: TaskRow;
  status?: string;
  validation?: (Dict & { valid?: boolean; reference_passes?: boolean; original_fails?: boolean; flaky?: boolean; mutation_score?: number | null; mutants_total?: number; mutants_killed?: number; reasons?: string[] }) | null;
  calibration?: (Dict & { pass_rate?: number | null; difficulty?: string | null }) | null;
  rejection?: Dict | null;
  requirements?: { id: string; text?: string; tests?: string[] }[];
  tests?: TestRef[];
  test_framework?: string | null;
  test_command?: string[] | null;
  checks?: Check[];
  certificate?: Dict | null;
  diffs?: DiffView[];
  files?: { workspace?: FileView[]; reference?: FileView[]; tests?: FileView[] };
  attempts?: Attempt[];
  pass_at_k?: Dict<Dict<number>> | null;
  samples?: unknown;
  irt_b?: number | null;
  irt_source?: string | null;
  contamination?: { score?: number | null; contaminated?: boolean | null; nearest?: Dict | null; robustness?: unknown } | null;
  variation?: Dict | null;
  bug?: Dict | null;
  amplification?: { before?: number | null; after?: number | null; added_tests?: number; added_test_ids?: string[]; file?: string | null } | null;
  knobs?: Dict | null;
  family?: { family_id?: string | null; size?: number; ancestors?: TaskRow[]; children?: TaskRow[]; siblings?: TaskRow[] } | null;
  neighbors?: { id: string; title?: string | null; similarity?: number; family?: boolean }[];
  review?: { latest?: ReviewRecord | null; history?: ReviewRecord[] };
}

export interface PipelineResp {
  nodes?: { id: string; label?: string; kind?: string }[];
  links?: { source: string; target: string; value: number }[];
  counts?: Counts;
  reasons?: { reason: string; count: number }[];
  rejections?: { task_id: string; stage?: string; reason?: string; full_reason?: string; origin?: string }[];
  stages?: { key: string; stats?: Dict; details?: Dict; duration_s?: number | null; crashed?: boolean | null; components?: { role: string; label?: string; fallback?: boolean }[] }[];
  amplification?: Dict & { available?: boolean; tasks_amplified?: number; added_tests?: number; before?: number | null; after?: number | null; per_task?: Dict[] };
  duration_s?: number | null; status?: string; warnings?: string[]; fallbacks_used?: string[];
}

export interface FamilySummary { family_id: string; title?: string; kind?: string; language?: string; root_known?: boolean; size?: number; variants?: number; exported?: number; rejected?: number; tiers?: Counts; mean_distance?: number | null; difficulties?: Counts }
export interface FamiliesResp { families?: FamilySummary[]; total?: number; with_variants?: number; mean_size?: number | null; variants?: number }
export interface FamilyNode extends TaskRow { depth?: number; is_root?: boolean }
export interface FamilyTree { family_id: string; nodes?: FamilyNode[]; edges?: { id: string; source: string; target: string; distance?: number | null; distance_source?: string; tier?: string | null; variator?: string | null; status?: string }[]; size?: number; depth?: number }

export interface ModelsResp {
  solvers?: string[];
  report_card?: (SolverStat & { by?: Dict<Dict<{ passed: number; attempts: number; rate: number | null }>> })[];
  report_card_f6?: unknown;
  controls?: unknown;
  pass_at_k?: Dict<Dict<number | null>>;
  irt?: Dict & { available?: boolean; source?: string; reason?: string; converged?: boolean | null };
  wright?: { items?: { id: string; b: number; title?: string; difficulty?: string; kind?: string }[]; persons?: { solver: string; theta: number; pass_rate?: number | null }[]; source?: string };
  robustness?: { probe?: unknown; probe_source?: string | null; computed?: { solver: string; control?: boolean; pairs?: number; parent_pass_rate?: number | null; variant_pass_rate?: number | null; gap?: number | null; flips?: number; by_tier?: Dict<{ pairs: number; parent: number | null; variant: number | null }> }[]; computed_source?: string; flags?: unknown[] };
}

export interface ContaminationResp {
  threshold?: number | null; checked?: number; flagged?: number; dropped?: unknown[]; near_threshold?: number; mean?: number | null; max?: number | null;
  histogram?: { lo: number; hi: number; count: number }[];
  items?: { id: string; title?: string; score?: number | null; contaminated?: boolean; nearest?: Dict | null; kind?: string; origin?: string; status?: string }[];
  checker?: string | null; checker_fallback?: boolean; section?: Dict | null;
}

export interface IntegrityResp {
  files?: { name: string; recorded?: string | null; actual?: string | null; status?: string; bytes?: number }[];
  checked?: number; ok?: number; all_ok?: boolean; tasks_sha256?: string | null; tasks_sha256_recorded?: string | null; tasks_match?: boolean | null;
  repro_verified?: boolean | null; determinism?: unknown; seed?: number | string | null; code_sha256?: string | null; python?: string | null; platform?: string | null; forgebench_version?: string | null;
}

export interface EvidenceResp {
  different?: { diversity?: Dict | null; computed?: Dict & { mean_pairwise_jaccard?: number; lexical_diversity?: number; near_duplicate_rate?: number; near_duplicates?: number; category_coverage?: number | null; categories?: number; mean_variant_distance?: number | null; variant_pairs?: number; method?: string; tasks?: number; pairs?: number }; counts?: Dict<Counts> };
  reliable?: {
    validation?: Dict<number | null>; yield?: Dict<number | null>; reasons?: Counts;
    mutation?: Dict<number | null>; mutation_histogram?: { lo: number; hi: number; count: number }[]; strong_share?: number | null;
    amplification?: Dict & { available?: boolean; tasks_amplified?: number; added_tests?: number; before?: number | null; after?: number | null; source?: string };
    ac_traceability?: { tasks_with_requirements?: number; fully_mapped?: number }; certificates?: number; fail_to_pass_recorded?: number;
  };
  repeatable?: IntegrityResp;
  evidence_md?: string | null;
  datacard_md?: string | null;
}

export interface GalaxyResp {
  nodes?: (TaskRow & { n_tests?: number })[];
  links?: { source: string; target: string; type?: string; weight?: number; distance?: number; tier?: string | null }[];
  stats?: Dict;
}

export interface ReviewItem {
  id: string; title?: string; kind?: string; language?: string; origin?: string; difficulty?: string | null; tier?: string | null;
  mutation_score?: number | null; pass_rate?: number | null; contamination?: number | null; status?: string; family_id?: string | null;
  n_tests?: number; n_requirements?: number; priority?: number; hints?: string[]; decision?: string | null; note?: string | null; decided_at?: string | null;
}
export interface ReviewResp { counts?: ReviewCounts; queue?: ReviewItem[]; history?: ReviewRecord[]; decisions?: string[]; file?: string }

export interface VerifyResp {
  run_id?: string; available?: boolean; reason?: string | null; verified?: number; passed?: number;
  results?: { task_id: string; title?: string; ok: boolean; problems?: string[]; has_certificate?: boolean; duration_s?: number }[];
  integrity?: { checked?: number; ok?: number; all_ok?: boolean; tasks_match?: boolean | null; tasks_sha256?: string | null };
}
