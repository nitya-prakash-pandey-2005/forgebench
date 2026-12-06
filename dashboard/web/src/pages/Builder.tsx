import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, FileJson, FolderArchive, RotateCcw, Search, Sparkles } from "lucide-react";
import { api } from "../lib/api";
import {
  BUILDER_FACETS, builderExportPath, builderPreviewPath, builderQuery, toggleCsv, type BuilderFacet, type BuilderPreview,
} from "../lib/copilot";
import { cn, isNum, num, pct, shortHash, titleCase } from "../lib/format";
import { navigate, setParam, useLocation } from "../lib/router";
import { useRun } from "../lib/run";
import { CopyButton, ErrorBox, Skeleton } from "../components/ui";
import { BigHeadline, CountUp, HudChip, HudPanel } from "../components/hud";

const FACET_LABEL: Record<BuilderFacet, string> = {
  kind: "Kind", language: "Language", difficulty: "Difficulty", generator: "Generator", tier: "Variation tier",
  origin: "Origin", domain: "Domain", bug_type: "Bug type",
};
const VALUE_LABEL: Record<string, string> = { bug_fix: "Bug fix", feature: "Feature", javascript: "JavaScript", python: "Python", none: "n/a", base: "Base task" };
const label = (v: string) => VALUE_LABEL[v] ?? titleCase(v);
const LANG_COLOR: Record<string, string> = { python: "var(--arc)", javascript: "var(--gold)" };
const SERIES = ["var(--arc)", "var(--gold)", "#a78bfa", "var(--ok)", "#ff7a7a", "#7fdcff", "#f0abfc"];

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

function FacetGroup({ facet, counts, selected }: { facet: BuilderFacet; counts: Record<string, number>; selected: Set<string> }) {
  const items = Object.entries(counts);
  if (!items.length) return null;
  return (
    <fieldset className="space-y-1.5">
      <legend className="hud-label mb-1.5 text-arc">{FACET_LABEL[facet]}</legend>
      <div className="flex flex-wrap gap-1.5">
        {items.map(([v, n]) => {
          const on = selected.has(v);
          return (
            <button
              key={v}
              type="button"
              aria-pressed={on}
              onClick={() => setParam(facet, toggleCsv(selected.size ? [...selected].join(",") : null, v) || null)}
              className={cn(
                "hud-btn-clip inline-flex items-center gap-1.5 border px-2 py-1 text-[12px] transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-arc",
                on ? "border-gold/70 bg-gold/[0.14] text-gold" : n ? "border-line-strong text-muted hover:border-arc/60 hover:text-fg" : "border-line text-dim",
              )}
            >
              {label(v)} <span className="font-mono text-[11px] tabular-nums opacity-80">{num(n)}</span>
            </button>
          );
        })}
      </div>
    </fieldset>
  );
}

function Bars({ title, data, color }: { title: string; data: Record<string, number>; color?: (k: string, i: number) => string }) {
  const rows = Object.entries(data);
  const max = Math.max(1, ...rows.map(([, v]) => v));
  return (
    <figure className="space-y-1.5">
      <figcaption className="hud-label text-dim">{title}</figcaption>
      {rows.map(([k, v], i) => (
        <div key={k} className="grid grid-cols-[92px_1fr_40px] items-center gap-2 text-[12px]">
          <span className="truncate text-muted" title={label(k)}>{label(k)}</span>
          <div className="h-2.5 bg-white/[0.05]">
            <div className="h-full transition-[width] duration-500" style={{ width: `${(v / max) * 100}%`, background: color ? color(k, i) : SERIES[i % SERIES.length] }} />
          </div>
          <span className="text-right font-mono tabular-nums text-fg/90">{num(v)}</span>
        </div>
      ))}
    </figure>
  );
}

function KindLanguage({ data }: { data: Record<string, Record<string, number>> }) {
  const langs = [...new Set(Object.values(data).flatMap((d) => Object.keys(d)))].sort();
  const total = Math.max(1, ...Object.values(data).map((d) => Object.values(d).reduce((a, b) => a + b, 0)));
  return (
    <figure className="space-y-2">
      <figcaption className="flex items-center justify-between">
        <span className="hud-label text-dim">Kind × language</span>
        <span className="flex gap-3 text-[11.5px] text-muted">
          {langs.map((l) => <span key={l} className="inline-flex items-center gap-1"><span className="size-2" style={{ background: LANG_COLOR[l] ?? "#a78bfa" }} />{label(l)}</span>)}
        </span>
      </figcaption>
      {Object.entries(data).map(([kind, d]) => {
        const sum = Object.values(d).reduce((a, b) => a + b, 0);
        return (
          <div key={kind} className="grid grid-cols-[92px_1fr_40px] items-center gap-2 text-[12px]">
            <span className="text-muted">{label(kind)}</span>
            <div className="flex h-4 bg-white/[0.04]" style={{ width: `${(sum / total) * 100}%` }} role="img" aria-label={`${label(kind)}: ${langs.map((l) => `${d[l] ?? 0} ${label(l)}`).join(", ")}`}>
              {langs.map((l) => (d[l] ? <div key={l} className="h-full transition-[flex-grow] duration-500" style={{ flexGrow: d[l], background: LANG_COLOR[l] ?? "#a78bfa" }} title={`${label(l)} ${d[l]}`} /> : null))}
            </div>
            <span className="text-right font-mono tabular-nums text-fg/90">{num(sum)}</span>
          </div>
        );
      })}
    </figure>
  );
}

function Stat({ value, label: l, sub, tone = "arc" }: { value: ReactNode; label: string; sub?: ReactNode; tone?: "arc" | "gold" | "ok" }) {
  return (
    <div className="border-l-2 border-line-strong py-0.5 pl-3">
      <div className={cn("font-display text-[24px] font-extrabold leading-none tabular-nums", tone === "gold" ? "text-gold" : tone === "ok" ? "text-ok" : "text-arc")}>{value}</div>
      <div className="mt-1 text-[12.5px] font-medium text-fg">{l}</div>
      {sub && <div className="text-[11.5px] text-muted">{sub}</div>}
    </div>
  );
}

function ExportButton({ href, icon, title, sub, disabled }: { href: string; icon: ReactNode; title: string; sub: string; disabled: boolean }) {
  return (
    <a
      href={disabled ? undefined : href}
      download
      aria-disabled={disabled || undefined}
      className={cn(
        "hud-btn-clip flex items-start gap-3 border px-4 py-3 transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold",
        disabled ? "pointer-events-none border-line text-dim opacity-50" : "border-gold/50 bg-gold/[0.07] text-gold hover:bg-gold/[0.15]",
      )}
    >
      <span className="mt-0.5 shrink-0">{icon}</span>
      <span className="min-w-0">
        <span className="flex items-center gap-1.5 text-[13.5px] font-semibold">{title} <Download size={13} aria-hidden /></span>
        <span className="block text-[12px] leading-snug text-muted">{sub}</span>
      </span>
    </a>
  );
}

export default function Builder() {
  const { run } = useRun();
  const { params } = useLocation();
  const qs = builderQuery(params);
  const preview = useQuery({
    queryKey: ["builder-preview", run, qs],
    queryFn: () => api<BuilderPreview>(builderPreviewPath(run as string, qs)),
    enabled: !!run,
    placeholderData: (prev) => prev,
    staleTime: 30_000,
  });
  const d = preview.data;

  const [search, setSearch] = useState(params.get("q") ?? "");
  const [minM, setMinM] = useState(Number(params.get("min_mutation") ?? 0));
  const [maxM, setMaxM] = useState(Number(params.get("max_mutation") ?? 1));
  const dSearch = useDebounced(search, 300);
  const dMin = useDebounced(minM, 250);
  const dMax = useDebounced(maxM, 250);
  useEffect(() => setParam("q", dSearch.trim() || null), [dSearch]);
  useEffect(() => setParam("min_mutation", dMin > 0 ? String(dMin) : null), [dMin]);
  useEffect(() => setParam("max_mutation", dMax < 1 ? String(dMax) : null), [dMax]);

  const selected = useMemo(() => {
    const out = {} as Record<BuilderFacet, Set<string>>;
    for (const f of BUILDER_FACETS) out[f] = new Set((params.get(f) ?? "").split(",").filter(Boolean));
    return out;
  }, [params]);
  const outcome = params.get("outcome") ?? "";
  const solver = params.get("solver") ?? "";
  const anyFilter = qs.length > 0;
  const clear = () => {
    for (const k of [...BUILDER_FACETS, "outcome", "solver", "q", "min_mutation", "max_mutation"]) setParam(k, null);
    setSearch("");
    setMinM(0);
    setMaxM(1);
  };
  const q = d?.quality;
  const empty = !!d && d.total === 0;

  return (
    <div data-tour="builder" className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-3xl">
          <BigHeadline kicker="Dataset builder" size="lg" lines={["Build your", <span key="g" className="text-gold-gradient">dataset.</span>]} />
          <p className="mt-3 text-[14.5px] leading-relaxed text-muted">
            Pick exactly the slice you need from the proven tasks in this run, check its quality, and export it. Every export
            carries a manifest of SHA-256 hashes that ties each file back to the source run.
          </p>
        </div>
        <button type="button" onClick={() => window.dispatchEvent(new CustomEvent("jarvis:open", { detail: { question: "How does ForgeBench meet the track requirements?" } }))} className="hud-btn-clip inline-flex items-center gap-2 border border-arc/40 bg-arc/[0.06] px-3 py-2 text-[12.5px] text-arc hover:bg-arc/[0.12]">
          <Sparkles size={14} aria-hidden /> Ask FORGE about this data
        </button>
      </header>

      {preview.isError && <ErrorBox error={preview.error} />}

      <div className="grid gap-4 lg:grid-cols-[minmax(280px,340px)_1fr]">
        <HudPanel kicker="Filters" title="Shape the subset" as="aside" aria-label="Filters" right={anyFilter ? (
          <button type="button" onClick={clear} className="inline-flex items-center gap-1 text-[12px] text-muted hover:text-fg"><RotateCcw size={12} aria-hidden /> Clear</button>
        ) : undefined} bodyClassName="space-y-5">
          <div className="relative">
            <Search size={14} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-dim" aria-hidden />
            <label htmlFor="builder-q" className="sr-only">Search tasks</label>
            <input id="builder-q" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search title, domain, tag…" className="h-9 w-full border border-line-strong bg-white/[0.03] pl-8 pr-3 text-[13px] text-fg outline-none placeholder:text-dim focus:border-arc/60" />
          </div>
          {!d && <div className="space-y-3">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-14" />)}</div>}
          {d && BUILDER_FACETS.map((f) => <FacetGroup key={f} facet={f} counts={d.facets[f] ?? {}} selected={selected[f]} />)}
          <fieldset className="space-y-2">
            <legend className="hud-label mb-1.5 text-arc">Mutation score</legend>
            <div className="flex items-center justify-between font-mono text-[12px] text-fg/90"><span>{minM.toFixed(2)}</span><span className="text-dim">to</span><span>{maxM.toFixed(2)}</span></div>
            <label className="block text-[11.5px] text-muted">Minimum
              <input type="range" min={0} max={1} step={0.05} value={minM} onChange={(e) => setMinM(Math.min(Number(e.target.value), maxM))} className="mt-1 block w-full accent-[var(--arc)]" />
            </label>
            <label className="block text-[11.5px] text-muted">Maximum
              <input type="range" min={0} max={1} step={0.05} value={maxM} onChange={(e) => setMaxM(Math.max(Number(e.target.value), minM))} className="mt-1 block w-full accent-[var(--gold)]" />
            </label>
          </fieldset>
          <fieldset className="space-y-2">
            <legend className="hud-label mb-1.5 text-arc">Solver outcome</legend>
            <div role="radiogroup" aria-label="Solver outcome" className="grid grid-cols-3 gap-1">
              {[["", "Any"], ["solved", "Solved"], ["unsolved", "Unsolved"]].map(([v, l]) => (
                <button key={v} type="button" role="radio" aria-checked={outcome === v} onClick={() => setParam("outcome", v || null)}
                  className={cn("hud-btn-clip border px-2 py-1.5 text-[12px]", outcome === v ? "border-gold/70 bg-gold/[0.14] text-gold" : "border-line-strong text-muted hover:text-fg")}>
                  {l}{d?.facets.outcome && v ? <span className="ml-1 font-mono text-[11px] opacity-80">{num(d.facets.outcome[v] ?? 0)}</span> : null}
                </button>
              ))}
            </div>
            <label className="block text-[11.5px] text-muted">By solver
              <select value={solver} onChange={(e) => setParam("solver", e.target.value || null)} className="mt-1 block h-8 w-full border border-line-strong bg-surface-2 px-2 text-[12.5px] text-fg">
                <option value="">any graded solver</option>
                {(d?.solvers ?? []).map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </label>
            <p className="text-[11.5px] leading-snug text-dim">Graded solvers exclude the controls (null must fail, reference must pass).</p>
          </fieldset>
        </HudPanel>

        <div className="bento content-start">
          <HudPanel kicker="Selection" title="Tasks in your subset" className="col-span-12 xl:col-span-5" glow>
            {!d ? <Skeleton className="h-28" /> : (
              <div aria-live="polite">
                <div className="flex items-baseline gap-2">
                  <span className="font-display text-[64px] font-extrabold leading-none text-gradient tabular-nums"><CountUp value={d.total} duration={600} /></span>
                  <span className="font-mono text-[15px] text-muted">/ {num(d.all)}</span>
                </div>
                <p className="mt-2 text-[13px] text-muted">
                  {empty ? "No task matches every filter. Loosen one to continue." : <>proven tasks selected, in <b className="text-fg">{num(q?.families)}</b> families ({num(q?.base)} base, {num(q?.variants)} variants).</>}
                </p>
                <div className="mt-3 flex flex-wrap gap-1.5">
                  <HudChip tone="ok">{num(q?.certificates)} certificates</HudChip>
                  {d.source.tasks_match && <HudChip tone="gold">source SHA verified</HudChip>}
                  {preview.isFetching && <HudChip tone="muted" pulse>updating</HudChip>}
                </div>
              </div>
            )}
          </HudPanel>

          <HudPanel kicker="Composition" title="What is inside" className="col-span-12 xl:col-span-7" bodyClassName="grid gap-5 md:grid-cols-2">
            {!d ? <Skeleton className="col-span-2 h-40" /> : (
              <>
                <div className="space-y-5">
                  <KindLanguage data={d.composition.kind_language} />
                  <Bars title="Variation tier" data={d.composition.tier} color={(k) => ({ base: "#8aa3b5", surface: "#7dd3fc", structural: "#a78bfa", semantic: "#f5b83d" } as Record<string, string>)[k] ?? "#7fdcff"} />
                </div>
                <div className="space-y-5">
                  <Bars title="Generator" data={d.composition.generator} />
                  <Bars title="Difficulty" data={d.composition.difficulty} color={(k) => ({ easy: "var(--ok)", medium: "var(--warn)", hard: "#ff7a45", unsolved: "var(--red)" } as Record<string, string>)[k] ?? "#6f8aa0"} />
                </div>
              </>
            )}
          </HudPanel>

          <HudPanel kicker="Quality summary" title="How strong is this selection" className="col-span-12" bodyClassName="grid grid-cols-2 gap-x-4 gap-y-5 md:grid-cols-3 xl:grid-cols-6">
            {!q ? <Skeleton className="col-span-6 h-20" /> : (
              <>
                <Stat value={isNum(q.mutation.mean) ? q.mutation.mean.toFixed(3) : "–"} label="Mean mutation score" sub={`lowest ${isNum(q.mutation.min) ? q.mutation.min.toFixed(2) : "–"} · ${pct(q.mutation.strong_share)} ≥ ${q.mutation.strong_threshold}`} />
                <Stat value={num(q.tests.fail_to_pass)} label="FAIL_TO_PASS tests" sub={`${num(q.tests.pass_to_pass)} PASS_TO_PASS kept green`} tone="gold" />
                <Stat value={q.acceptance.total ? `${num(q.acceptance.mapped)}/${num(q.acceptance.total)}` : "–"} label="Acceptance criteria → tests" sub={q.acceptance.total ? `${pct(q.acceptance.coverage)} mapped to hidden tests` : "no feature tasks selected"} tone="ok" />
                <Stat value={num(q.multi_tier_families)} label="Families with 2+ tiers" sub={isNum(q.mean_distance) ? `mean variant distance ${q.mean_distance.toFixed(3)}` : "no variants selected"} />
                <Stat value={isNum(q.contamination.max) ? q.contamination.max.toFixed(3) : "–"} label="Max benchmark similarity" sub={`${num(q.contamination.flagged)} flagged (HumanEval / MBPP)`} tone="ok" />
                <div className="col-span-2 md:col-span-1">
                  <div className="hud-label mb-1.5 text-dim">Solver results</div>
                  <ul className="space-y-1 text-[12px]">
                    {q.solvers.map((s) => (
                      <li key={s.solver} className="flex justify-between gap-2"><span className={cn("truncate", s.control ? "text-dim" : "text-fg")} title={s.solver}>{s.solver}{s.control ? " (control)" : ""}</span><span className="font-mono tabular-nums text-arc-soft">{num(s.passed)}/{num(s.attempts)}</span></li>
                    ))}
                    {!q.solvers.length && <li className="text-dim">no calibration</li>}
                  </ul>
                </div>
              </>
            )}
          </HudPanel>

          <HudPanel kicker="Export" title="Download the subset" tone="gold" className="col-span-12" bodyClassName="space-y-4">
            <div className="grid gap-3 md:grid-cols-3">
              <ExportButton disabled={!d || empty} href={builderExportPath(run ?? "", "tasks", qs)} icon={<FileJson size={18} />} title="tasks.jsonl" sub="ForgeBench records, lines byte-identical to the run (re-verifiable)" />
              <ExportButton disabled={!d || empty} href={builderExportPath(run ?? "", "swebench", qs)} icon={<FileJson size={18} />} title="SWE-bench JSONL" sub="instance_id, patch, test_patch, FAIL_TO_PASS, PASS_TO_PASS" />
              <ExportButton disabled={!d || empty} href={builderExportPath(run ?? "", "hf", qs)} icon={<FolderArchive size={18} />} title="Hugging Face folder (.zip)" sub="data/tasks, data/swebench, dataset card, MANIFEST.json" />
            </div>
            {d && (
              <dl className="grid gap-2 text-[12px] md:grid-cols-2">
                <div className="flex items-center gap-2"><dt className="hud-label text-dim">Selection SHA-256</dt><dd className="font-mono text-arc-soft">{shortHash(d.selection_sha256, 16)}</dd><CopyButton value={d.selection_sha256} /></div>
                <div className="flex items-center gap-2"><dt className="hud-label text-dim">Source tasks.jsonl</dt><dd className="font-mono text-arc-soft">{shortHash(d.source.tasks_sha256, 16)}</dd><CopyButton value={d.source.tasks_sha256 ?? ""} /></div>
              </dl>
            )}
            <p className="text-[12px] leading-relaxed text-muted">The manifest lists the filters, every task id, the SHA-256 of each file and the source run's seed and tasks.jsonl hash. Same filters, same bytes.</p>
          </HudPanel>

          <HudPanel kicker="Preview" title={d ? `First ${Math.min(d.items.length, d.total)} of ${num(d.total)}` : "Tasks"} className="col-span-12" bodyClassName="px-0 pb-2">
            {!d ? <Skeleton className="mx-5 h-40" /> : (
              <div className="max-h-[460px] overflow-auto">
                <table className="w-full min-w-[720px] text-left text-[12.5px]">
                  <thead className="sticky top-0 z-10 bg-surface-2/95 backdrop-blur">
                    <tr className="hud-label text-dim">
                      <th scope="col" className="px-5 py-2 font-semibold">Task</th>
                      <th scope="col" className="px-2 py-2 font-semibold">Kind</th>
                      <th scope="col" className="px-2 py-2 font-semibold">Language</th>
                      <th scope="col" className="px-2 py-2 font-semibold">Tier</th>
                      <th scope="col" className="px-2 py-2 font-semibold">Generator</th>
                      <th scope="col" className="px-2 py-2 text-right font-semibold">Mutation</th>
                      <th scope="col" className="px-5 py-2 text-right font-semibold">Solved</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.items.map((t) => (
                      <tr key={t.id} className="border-t border-line/60 hover:bg-arc/[0.04]">
                        <td className="max-w-[380px] px-5 py-1.5">
                          <a href={`/task/${encodeURIComponent(t.id)}`} onClick={(e) => { if (!e.metaKey && !e.ctrlKey) { e.preventDefault(); navigate(`/task/${encodeURIComponent(t.id)}`); } }} className="block truncate text-fg hover:text-arc" title={t.title}>{t.title}</a>
                          <span className="font-mono text-[11px] text-dim">{t.id}</span>
                        </td>
                        <td className="px-2 text-muted">{label(t.kind ?? "none")}</td>
                        <td className="px-2 text-muted">{label(t.language ?? "none")}</td>
                        <td className="px-2 text-muted">{label(t.tier ?? "base")}</td>
                        <td className="px-2 text-muted">{t.generator}</td>
                        <td className="px-2 text-right font-mono tabular-nums text-fg/90">{isNum(t.mutation_score) ? t.mutation_score.toFixed(2) : "–"}</td>
                        <td className="px-5 text-right font-mono tabular-nums text-fg/90">{pct(t.pass_rate)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </HudPanel>
        </div>
      </div>
    </div>
  );
}
