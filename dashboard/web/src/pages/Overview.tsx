import { useMemo, type ReactNode } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowRight, Cpu, Flame, GitFork, Layers, Loader2, RefreshCw, ShieldCheck, Sparkles, TriangleAlert } from "lucide-react";
import { api, runPath, type EvidenceResp, type Overview as OV, type PipelineResp, type VerifyResp } from "../lib/api";
import { useRunQuery } from "../lib/queries";
import { navigate } from "../lib/router";
import { useRun } from "../lib/run";
import { cn, DIFF_COLOR, DIFF_ORDER, dur, entries, isNum, num, pct, shortHash, sum, tierColor, when } from "../lib/format";
import { Badge, Button, Card, CardHeader, CopyButton, ErrorBox, Meter, Skeleton, Tip } from "../components/ui";
import { BarList, Donut, Histogram, Sankey, type SLink, type SNode } from "../components/charts";
import { ArcReactor, BigHeadline, CountUp, HudChip, HudPanel, HudRule, ScanLine, StepNumber, Sticker, Ticker } from "../components/hud";

const p1 = (v: number) => `${(v * 100).toFixed(1)}%`;
const n0 = (v: number) => Math.round(v).toLocaleString("en-US");
const f3 = (v: number) => v.toFixed(3);

/** Generators that mint tasks straight from an existing codebase (seed apps + replayable git history). */
const CODEBASE_GENERATORS = ["repo_feature", "repo_bug", "git_miner"];

/** Backend flow + amplification split ("hardened" node) so the funnel reads generate → gate → amplify → calibrate → export. */
function flowWithAmplification(p: PipelineResp | undefined): { nodes: SNode[]; links: SLink[] } {
  const nodes: SNode[] = [...(p?.nodes ?? [])];
  let links: SLink[] = [...(p?.links ?? [])].map((l) => ({ ...l }));
  const amp = p?.amplification;
  const hardened = isNum(amp?.tasks_amplified) ? amp!.tasks_amplified! : 0;
  const gl = links.find((l) => l.source === "gate" && l.target === "calibrated") ?? links.find((l) => l.source === "gate" && l.target === "exported");
  if (hardened > 0 && gl && gl.value >= hardened) {
    nodes.push({ id: "amplified", label: "Hardened by amplification", kind: "amplified" }, { id: "strong", label: "Strong as minted", kind: "gate" });
    links = links.filter((l) => l !== gl);
    links.push({ source: "gate", target: "amplified", value: hardened }, { source: "amplified", target: gl.target, value: hardened });
    if (gl.value - hardened > 0) links.push({ source: "gate", target: "strong", value: gl.value - hardened }, { source: "strong", target: gl.target, value: gl.value - hardened });
  }
  return { nodes, links };
}

/** One labelled proof number inside a mission-brief card. */
function Proof({ value, label, sub, tone = "arc", onClick }: { value: ReactNode; label: ReactNode; sub?: ReactNode; tone?: "arc" | "gold" | "ok" | "red"; onClick?: () => void }) {
  const color = tone === "gold" ? "text-gold" : tone === "ok" ? "text-ok" : tone === "red" ? "text-bad" : "text-arc";
  const body = (
    <>
      <div className={cn("font-display text-[30px] font-extrabold leading-none tracking-tight tnum", color)}>{value}</div>
      <div className="mt-1.5 text-[13px] font-medium leading-snug text-fg">{label}</div>
      {sub && <div className="mt-0.5 text-[12px] leading-snug text-muted">{sub}</div>}
    </>
  );
  return onClick ? (
    <button type="button" onClick={onClick} className="group block w-full border-l-2 border-line-strong py-1 pl-3 text-left transition-colors hover:border-arc hover:bg-[rgb(59_232_255/0.04)]">{body}</button>
  ) : (
    <div className="border-l-2 border-line-strong py-1 pl-3">{body}</div>
  );
}

/** Re-runs the proof for a few tasks in a fresh sandbox (same endpoint as the Evidence page). */
function CertificateRecheck({ minted, certs }: { minted: number; certs: number }) {
  const { run } = useRun();
  const status = useQuery({ queryKey: ["verify-status"], queryFn: () => api<{ available: boolean; reason?: string | null; max_tasks?: number }>("/api/verify/status"), staleTime: 30_000 });
  const m = useMutation({ mutationFn: () => api<VerifyResp>(runPath(run as string, "/verify"), { method: "POST", body: JSON.stringify({ limit: 3 }) }) });
  const r = m.data;
  return (
    <HudPanel kicker="Certificate re-check" title={<>{num(certs)} / {num(minted)} tasks carry a certificate</>} className="col-span-12 lg:col-span-6" tone="gold">
      <p className="text-[13px] leading-relaxed text-muted">A certificate stores content hashes and verdicts. Press the button to re-run the proof for 3 tasks right now, in a fresh sandbox, and compare.</p>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button variant="primary" disabled={!status.data?.available || m.isPending || !run} onClick={() => m.mutate()}>
          {m.isPending ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />} {m.isPending ? "Re-checking…" : "Re-check 3 tasks now"}
        </Button>
        {status.data && !status.data.available && <span className="text-[12px] text-warn">{status.data.reason ?? "verifier unavailable"}</span>}
        {r && <HudChip tone={r.passed === r.verified ? "ok" : "red"}>{num(r.passed)} / {num(r.verified)} re-verified</HudChip>}
      </div>
      {m.error && <div className="mt-3"><ErrorBox error={m.error} /></div>}
      {r?.results && (
        <ul className="mt-3 space-y-1 font-mono text-[11.5px]">
          {r.results.map((x) => (
            <li key={x.task_id} className="flex items-center justify-between gap-3">
              <span className={cn("truncate", x.ok ? "text-ok" : "text-bad")}>{x.ok ? "✓" : "✕"} {x.title ?? x.task_id}</span>
              <span className="shrink-0 text-dim">{dur(x.duration_s)}</span>
            </li>
          ))}
        </ul>
      )}
    </HudPanel>
  );
}

export default function Overview() {
  const ov = useRunQuery<OV>("overview", "/overview");
  const pl = useRunQuery<PipelineResp>("pipeline", "/pipeline");
  const ev = useRunQuery<EvidenceResp>("evidence", "/evidence");
  const flow = useMemo(() => flowWithAmplification(pl.data), [pl.data]);
  if (ov.error) return <ErrorBox error={ov.error} />;
  if (!ov.data)
    return (
      <div className="space-y-5">
        <Skeleton className="h-[420px]" />
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-72" />)}</div>
        <Skeleton className="h-80" />
      </div>
    );
  const d = ov.data;
  const k = d.kpis ?? {};
  const run = d.run ?? {};
  const minted = k.tasks_minted ?? 0;
  const mut = k.mutation ?? {};
  const tr = k.traceability ?? {};
  const det = k.determinism ?? {};
  const val = k.validity ?? {};
  const fam = k.families ?? {};
  const cont = k.contamination ?? {};
  const fallbacks = run.fallback_roles ?? [];
  const certs = tr.certificates ?? 0;
  // honest headline: only claim "proven" / certified when every minted task carries a certificate
  const allCertified = minted > 0 && certs >= minted;
  const diffRows = entries(d.difficulty).sort((a, b) => DIFF_ORDER.indexOf(a[0]) - DIFF_ORDER.indexOf(b[0]));
  const rv = d.review ?? {};
  const stageMax = Math.max(1, ...(d.stage_strip ?? []).map((s) => (isNum(s.duration_s) ? s.duration_s : 0)));
  const gens = entries(d.generators);
  const genTotal = sum(gens.map((g) => g[1]));
  const fromCode = sum(gens.filter(([g]) => CODEBASE_GENERATORS.includes(g)).map((g) => g[1]));
  const solvers = d.solvers ?? [];
  const nullS = solvers.find((s) => s.solver === "null");
  const refS = solvers.find((s) => s.solver === "reference");
  const realSolvers = solvers.filter((s) => !s.control);
  const div = (ev.data?.different?.diversity ?? null) as { lexical_diversity?: number; near_duplicates?: { near_dup_rate?: number } } | null;
  const nearDup = div?.near_duplicates?.near_dup_rate;
  const lexical = div?.lexical_diversity ?? ev.data?.different?.computed?.lexical_diversity;
  const rejected = pl.data?.counts?.rejected;
  const topReason = entries(d.top_reasons).sort((a, b) => b[1] - a[1])[0];
  const mutScore = mut.mean_valid ?? mut.mean;
  const tierCount = entries(d.tiers).length;
  // variants that passed re-validation (tier counts are over exported tasks); fall back to minted variants
  const variantsValid = tierCount ? sum(entries(d.tiers).map((t) => t[1])) : fam.variants;

  const facts: ReactNode[] = [
    `${num(minted)} tasks exported`,
    isNum(val.valid) && `${num(val.valid)} / ${num(val.checked)} passed the proof gate`,
    tr.ac_total ? `${num(tr.ac_mapped)} / ${num(tr.ac_total)} acceptance criteria mapped to hidden tests` : null,
    `${num(tr.fail_to_pass_tests)} FAIL_TO_PASS + ${num(tr.pass_to_pass_tests)} PASS_TO_PASS tests`,
    isNum(mutScore) && `mean mutation score ${f3(mutScore)}`,
    `${num(fam.count)} families · ${num(fam.variants)} variants`,
    nullS && `null solver ${num(nullS.passed)} / ${num(nullS.attempts)} · reference ${num(refS?.passed)} / ${num(refS?.attempts)}`,
    isNum(nearDup) && `cross-family near-duplicate rate ${p1(nearDup)}`,
    isNum(cont.checked) && `contamination screen: ${num(cont.flagged)} of ${num(cont.checked)} flagged`,
    det.tasks_sha256 && `seed ${String(det.seed ?? run.seed ?? "–")} · SHA-256 ${shortHash(det.tasks_sha256, 10)}`,
    fallbacks.length === 0 && "0 fallback components: every stage ran for real",
  ].filter(Boolean) as ReactNode[];

  return (
    <div className="space-y-8">
      {/* ================================================================ HERO */}
      <section aria-label="Headline" data-tour="overview-hero" className="relative overflow-hidden pt-2">
        <ScanLine duration={3200} delay={600} />
        <div className="grid items-center gap-8 xl:grid-cols-[1fr_auto]">
          <div className="relative min-w-0">
            <div className="mb-5 flex flex-wrap items-center gap-2">
              <HudChip tone={run.status === "completed" ? "ok" : run.status === "crashed" ? "red" : "warn"}>{run.status ?? "unknown"}</HudChip>
              <HudChip>run {run.id}</HudChip>
              <HudChip>seed {String(run.seed ?? "–")}</HudChip>
              <HudChip>{dur(run.duration_s)}</HudChip>
              {run.profile && <HudChip>profile {run.profile}</HudChip>}
              <span className="hidden text-[12px] text-dim md:inline">{when(run.finished_at ?? run.started_at)}</span>
            </div>
            <BigHeadline
              kicker="FORGE OS · coding-task factory"
              lines={[
                <><CountUp value={minted} format={n0} /> tasks.</>,
                <span className="text-gold-gradient">{allCertified ? "Every one proven." : "Every one gated."}</span>,
              ]}
            />
            <p className="mt-6 max-w-2xl text-[16px] leading-relaxed text-fg/85">
              ForgeBench turns existing codebases into coding challenges for AI. Every task ships with requirements, a working reference solution, hidden tests and a
              {allCertified ? " certificate anyone can re-check." : " proof-gate verdict."}
            </p>
            <div className="mt-6 flex flex-wrap items-center gap-3">
              {d.flagship && (
                <Button variant="primary" onClick={() => navigate(`/task/${encodeURIComponent(d.flagship!.id)}`)}>
                  <Sparkles size={15} /> Open flagship task <ArrowRight size={15} />
                </Button>
              )}
              <Button variant="outline" onClick={() => navigate("/evidence")}><ShieldCheck size={15} /> See the evidence</Button>
              <Button variant="ghost" onClick={() => navigate("/review")}>Review queue · {num(rv.pending)} pending</Button>
            </div>
            {fallbacks.length > 0 && (
              <div className="mt-6 flex items-start gap-2.5 border border-warn/30 bg-warn/[0.06] px-3.5 py-2.5 text-[12.5px] text-warn">
                <TriangleAlert size={15} className="mt-0.5 shrink-0" />
                <span>
                  This run used {fallbacks.length} built-in fallback component{fallbacks.length > 1 ? "s" : ""} ({fallbacks.slice(0, 4).join(", ")}{fallbacks.length > 4 ? ", …" : ""}).
                  Numbers are real for this run, but fallback stages record fewer details.
                </span>
              </div>
            )}
          </div>
          <div className="relative mx-auto">
            <ArcReactor size={320} value={val.yield} label={`${pct(val.yield)} of candidates passed the proof gate`}>
              <div className="hud-label text-[11px] text-arc">Proof gate</div>
              <div className="font-display text-[54px] font-extrabold leading-none text-fg glow-arc">
                {isNum(val.yield) ? <CountUp value={val.yield * 100} format={(n) => `${Math.round(n)}%`} /> : "–"}
              </div>
              <div className="mt-1 text-[12px] text-muted">{num(val.valid)} / {num(val.checked)} passed</div>
            </ArcReactor>
            {allCertified && <Sticker tone="gold" rotate={-6} className="absolute -left-4 top-6">{num(certs)}/{num(minted)} certified</Sticker>}
            {det.match === true && <Sticker tone="arc" rotate={5} className="absolute -right-2 bottom-8">Deterministic</Sticker>}
          </div>
        </div>
      </section>

      <Ticker items={facts} label="Facts from this run" />

      {/* ================================================================ MISSION BRIEF */}
      <section aria-labelledby="mission" data-tour="kpis" className="space-y-4">
        <HudRule label={<span id="mission">Mission brief · the track, requirement by requirement</span>} right={<span className="hidden text-[12px] text-dim md:inline">every number is read live from this run</span>} />
        <div className="bento">
          <HudPanel className="col-span-12 lg:col-span-4" tone="arc">
            <StepNumber n={1} label="Requirement" />
            <h3 className="mt-3 font-display text-[20px] font-bold uppercase leading-tight">Tasks from an existing codebase</h3>
            <p className="mt-1.5 text-[13px] text-muted">Generators read real code (seed apps and replayable git history), break or extend it, and write the task.</p>
            <div className="mt-4 space-y-3">
              <Proof
                value={<><CountUp value={fromCode} /> <span className="text-[18px] text-muted">/ {num(genTotal)}</span></>}
                label="tasks mined straight from codebases"
                sub="repo_feature, repo_bug and git_miner generators"
                onClick={() => navigate("/tasks?generator=repo_feature")}
              />
              <div className="pt-1"><BarList data={gens} onClick={(g) => navigate(`/tasks?generator=${encodeURIComponent(g)}`)} colorFor={(g) => (CODEBASE_GENERATORS.includes(g) ? "#3be8ff" : "#6f8aa0")} /></div>
            </div>
          </HudPanel>

          <HudPanel className="col-span-12 lg:col-span-4" tone="gold">
            <StepNumber n={2} label="Requirement" tone="gold" />
            <h3 className="mt-3 font-display text-[20px] font-bold uppercase leading-tight">Reference solution + tests validate each task</h3>
            <p className="mt-1.5 text-[13px] text-muted">The reference must pass 3 times, the untouched code must fail, and every requirement must map to a hidden test.</p>
            <div className="mt-4 grid gap-3">
              <Proof tone="gold" value={refS ? <>{num(refS.passed)} / {num(refS.attempts)}</> : pct(val.yield)} label={refS ? "reference solutions pass their hidden tests" : "passed the proof gate"} sub={nullS ? <>an empty “null” solver passes {num(nullS.passed)} / {num(nullS.attempts)}, so the tests really bite</> : undefined} />
              <Proof tone="gold" value={<><CountUp value={tr.fail_to_pass_tests} /> <span className="text-[16px] text-muted">+ {num(tr.pass_to_pass_tests)}</span></>} label="hidden tests: must flip to pass + must keep passing" sub={<>FAIL_TO_PASS lists on {num(tr.tasks_with_f2p)} tasks</>} />
              <Proof tone="gold" value={isNum(tr.ac_coverage) ? <CountUp value={tr.ac_coverage * 100} format={(n) => `${Math.round(n)}%`} /> : "–"} label="acceptance criteria covered by a test" sub={tr.ac_total ? <>{num(tr.ac_mapped)} / {num(tr.ac_total)} Given/When/Then criteria</> : "no structured criteria in this run"} />
            </div>
          </HudPanel>

          <HudPanel className="col-span-12 lg:col-span-4" tone="arc">
            <StepNumber n={3} label="Requirement" />
            <h3 className="mt-3 font-display text-[20px] font-bold uppercase leading-tight">Different, reliable, repeatable</h3>
            <p className="mt-1.5 text-[13px] text-muted">Measured, not claimed: diversity metrics, control solvers and a byte-identical re-run.</p>
            <div className="mt-4 grid gap-3">
              <Proof value={isNum(nearDup) ? p1(nearDup) : <CountUp value={fam.variants} />} label={isNum(nearDup) ? "different: cross-family near-duplicate rate (target < 5 %)" : "different: re-validated variants"} sub={<>{num(variantsValid)} re-validated variants in {num(fam.count)} families, {tierCount} variation tiers{isNum(lexical) ? `, lexical diversity ${lexical.toFixed(3)}` : ""}</>} onClick={() => navigate("/families")} />
              <Proof tone="ok" value={<>{num(val.valid)} / {num(val.checked)}</>} label="reliable: candidates that passed the proof gate" sub={isNum(rejected) && rejected > 0 ? <>{num(rejected)} rejected{topReason ? `, mostly for ${topReason[0]}` : ""}; none reached the export</> : "nothing was rejected"} onClick={() => navigate("/tasks?status=rejected")} />
              <Proof value={det.match === true ? "Byte-identical" : det.match === false ? "Mismatch" : "Not recorded"} tone={det.match === false ? "red" : "arc"} label="repeatable: same seed, same tasks.jsonl" sub={<span className="font-mono">seed {String(det.seed ?? run.seed ?? "–")} · {shortHash(det.tasks_sha256, 14)}</span>} onClick={() => navigate("/evidence")} />
            </div>
          </HudPanel>

          {/* the organisers' example, as the floor */}
          {d.flagship && (
            <HudPanel className="col-span-12 lg:col-span-7" kicker="The track's example, done (and the floor, not the ceiling)" title={d.flagship.title ?? d.flagship.id}>
              <p className="text-[13.5px] leading-relaxed text-muted">
                “Ask a shopping app to add discount codes; generate the requirements, implement the feature, test it.” Our flagship does exactly that on the ShopCart seed app:
                Given/When/Then requirements, a multi-file reference patch and hidden tests that map to every requirement. Then the factory does the same for every other task in this run.
              </p>
              <div className="mt-4 flex flex-wrap gap-3">
                <Button variant="primary" onClick={() => navigate(`/task/${encodeURIComponent(d.flagship!.id)}`)}>Inspect the flagship <ArrowRight size={14} /></Button>
                <Button variant="outline" onClick={() => navigate("/tasks")}>All {num(minted)} tasks</Button>
              </div>
            </HudPanel>
          )}
          <HudPanel className={cn("col-span-12", d.flagship ? "lg:col-span-5" : "")} kicker="Determinism" title="SHA-256 of tasks.jsonl">
            <div className="flex items-start gap-1.5">
              <code className="break-all font-mono text-[12.5px] leading-relaxed text-arc-soft">{det.tasks_sha256 ?? "–"}</code>
              <CopyButton value={det.tasks_sha256} label="Copy SHA-256" />
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              {det.match === true ? <Badge tone="ok">matches the run manifest</Badge> : det.match === false ? <Badge tone="bad">hash mismatch</Badge> : <Badge>no recorded hash</Badge>}
              {det.repro_verified === true && <Badge tone="proof">re-run verified</Badge>}
              <Badge tone="info">{num(det.files_ok)}/{num(det.files_checked)} artifact hashes ok</Badge>
            </div>
            <div className="mt-3 text-[12px] text-dim">Check it yourself: <code className="text-muted">python -m forgebench verify-repro {run.path ?? "out/runs/<run>"}</code></div>
          </HudPanel>
        </div>
      </section>

      {/* ================================================================ BEYOND */}
      <section aria-labelledby="beyond" className="space-y-4">
        <HudRule label={<span id="beyond">Beyond the brief · what a real benchmark also needs</span>} />
        <div className="bento">
          <HudPanel className="col-span-12 lg:col-span-6" kicker="Mutation testing" title="Do the tests catch real bugs?">
            <div className="flex items-end gap-3">
              <div className="font-display text-[40px] font-extrabold leading-none text-gold">{isNum(mutScore) ? <CountUp value={mutScore} format={f3} /> : "–"}</div>
              <div className="pb-1 text-[12.5px] text-muted">mean share of injected bugs the hidden tests kill</div>
            </div>
            <div className="mt-3"><Histogram bins={d.mutation_histogram ?? []} highlightFrom={0.8} height={110} /></div>
            {mut.amplified && <div className="mt-1 text-[12px] text-muted">{num(mut.tasks_amplified)} weak suites hardened · +{num(mut.added_tests)} tests</div>}
          </HudPanel>
          <CertificateRecheck minted={minted} certs={certs} />
          <div className="col-span-12 grid gap-4 sm:grid-cols-3">
            <HudPanel kicker="Contamination screen" bodyClassName="pt-0">
              <div className="font-display text-[28px] font-extrabold leading-none text-ok">{isNum(cont.checked) ? <>{num(cont.flagged)} / {num(cont.checked)}</> : "–"}</div>
              <div className="mt-1 text-[12px] text-muted">flagged as near-copies of public benchmarks{isNum(cont.threshold) ? ` (MinHash ≥ ${cont.threshold})` : ""}</div>
            </HudPanel>
            <HudPanel kicker="IRT calibration" bodyClassName="pt-0">
              <button type="button" onClick={() => navigate("/calibration")} className="block text-left">
                <div className="font-display text-[28px] font-extrabold leading-none text-arc">{num(solvers.length)} solvers</div>
                <div className="mt-1 text-[12px] text-muted">{num(realSolvers.length)} under test + {num(solvers.length - realSolvers.length)} controls rate every task’s difficulty →</div>
              </button>
            </HudPanel>
            <HudPanel kicker="Live replay" bodyClassName="pt-0">
              <button type="button" onClick={() => navigate("/forge")} className="block text-left">
                <div className="font-display text-[28px] font-extrabold leading-none text-gold">Watch it</div>
                <div className="mt-1 text-[12px] text-muted">run the factory live and see every proof land →</div>
              </button>
            </HudPanel>
          </div>
        </div>
      </section>

      {/* ================================================================ PIPELINE */}
      <section aria-labelledby="pipeline" className="space-y-4">
        <HudRule label={<span id="pipeline">Pipeline flow · where every candidate went</span>} right={isNum(rejected) && rejected > 0 ? <Badge tone="bad">{rejected} rejected by the gate</Badge> : null} />
        <Card>
          <div className="px-5 pt-4 pb-3">
            {pl.isLoading ? <Skeleton className="h-[300px]" /> : <Sankey nodes={flow.nodes} links={flow.links} height={320} onNode={(id) => (id.startsWith("rejected") ? navigate("/tasks?status=rejected") : undefined)} />}
          </div>
          <div className="grid grid-cols-2 gap-px border-t border-line bg-line md:grid-cols-3 xl:[grid-template-columns:repeat(var(--n),minmax(0,1fr))]" style={{ ["--n" as string]: Math.max(1, (d.stage_strip ?? []).length) }}>
            {(d.stage_strip ?? []).map((s, i) => (
              <div key={s.key} className="bg-[#060d15] px-4 py-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="hud-label text-[11.5px] text-muted"><span className="font-mono text-arc">{String(i + 1).padStart(2, "0")}</span> {s.label ?? s.key}</span>
                  {s.crashed && <Badge tone="bad">crashed</Badge>}
                </div>
                <div className="mt-1 font-display text-[20px] font-bold tnum text-fg">{num(s.count)}</div>
                <Tip content={s.description}><div><Meter value={isNum(s.duration_s) ? s.duration_s / stageMax : 0} color="linear-gradient(90deg,#3be8ff,#f5b83d)" className="mt-2" label={`${s.label} duration`} /></div></Tip>
                <div className="mt-1 font-mono text-[10.5px] text-dim">{dur(s.duration_s)}</div>
              </div>
            ))}
          </div>
        </Card>
      </section>

      {/* ================================================================ HOW IT WORKS */}
      <section aria-labelledby="how" className="space-y-4">
        <HudRule label={<span id="how">How it works · five steps, no hand-written tasks</span>} />
        <ol className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
          {[
            ["Generate", "Five generators mine candidate tasks from seed apps, specs and git history.", d.stage_strip?.find((s) => s.key === "generate")?.count, "candidates"],
            ["Prove", "The proof gate runs the reference 3 times, checks the start state fails and screens for leaked answers.", val.valid, "passed"],
            ["Harden", "Mutation testing injects bugs into the reference; weak test suites are flagged or amplified.", isNum(mutScore) ? Math.round(mutScore * 1000) / 1000 : null, "mean score"],
            ["Vary", "Variators rewrite each task across surface, structural and semantic tiers, then re-prove every variant.", variantsValid, "variants passed"],
            ["Calibrate + certify", "A solver ladder sets difficulty; every task is exported with a re-checkable certificate.", certs, "certificates"],
          ].map(([t, body, n, unit], i) => (
            <li key={t as string}>
              <HudPanel className="h-full" tone={i === 4 ? "gold" : "arc"}>
                <StepNumber n={i + 1} tone={i === 4 ? "gold" : "arc"} />
                <h3 className="mt-3 font-display text-[17px] font-bold uppercase">{t}</h3>
                <p className="mt-1.5 text-[12.5px] leading-relaxed text-muted">{body}</p>
                {isNum(n) && <div className="mt-3 font-mono text-[13px] text-fg"><span className={i === 4 ? "text-gold" : "text-arc"}>{num(n, Number.isInteger(n) ? 0 : 3)}</span> {unit}</div>}
              </HudPanel>
            </li>
          ))}
        </ol>
      </section>

      {/* ================================================================ MIX */}
      <section aria-labelledby="mix" className="space-y-4">
        <HudRule label={<span id="mix">Dataset mix</span>} />
        <div className="grid gap-5 lg:grid-cols-2 xl:grid-cols-4">
          <Card>
            <CardHeader icon={<Cpu size={16} />} title="Generators" subtitle="valid tasks by source generator" />
            <div className="px-5 pb-5"><BarList data={gens} onClick={(g) => navigate(`/tasks?generator=${encodeURIComponent(g)}`)} /></div>
          </Card>
          <Card>
            <CardHeader icon={<Layers size={16} />} title="Task kinds" subtitle="bug fixes vs features vs refactors" />
            <div className="px-5 pb-5"><Donut data={entries(d.kinds)} sub="tasks" size={112} /></div>
          </Card>
          <Card>
            <CardHeader icon={<Flame size={16} />} title="Difficulty" subtitle="from the solver ladder (calibrated)" />
            <div className="px-5 pb-5"><BarList data={diffRows} colorFor={(kk) => DIFF_COLOR[kk] ?? "#6f8aa0"} onClick={(v) => navigate(`/tasks?difficulty=${encodeURIComponent(v)}`)} /></div>
          </Card>
          <Card>
            <CardHeader icon={<GitFork size={16} />} title="Variation tiers" subtitle="variants by tier (re-validated)" />
            <div className="px-5 pb-5">
              {entries(d.tiers).length ? <Donut data={entries(d.tiers)} sub="variants" size={112} colorFor={(t) => tierColor(t)} /> : <BarList data={entries(d.variators)} empty="No variants in this run" />}
            </div>
          </Card>
        </div>
        <Card>
          <CardHeader title="Solver ladder (quick look)" subtitle="pass rate per solver; null + reference are controls" right={<Button size="sm" variant="ghost" onClick={() => navigate("/calibration")}>Calibration <ArrowRight size={13} /></Button>} />
          <div className="px-5 pb-5">
            <BarList data={solvers.filter((s) => isNum(s.pass_rate)).map((s) => [s.solver + (s.control ? " (control)" : ""), s.pass_rate as number])} max={1} format={p1} empty="No calibration in this run" />
          </div>
        </Card>
      </section>
    </div>
  );
}
