import { useMemo } from "react";
import { motion } from "motion/react";
import { ArrowRight, Cpu, Fingerprint, Flame, GitFork, Layers, ShieldCheck, Sparkles, TriangleAlert, Workflow } from "lucide-react";
import type { Overview as OV, PipelineResp } from "../lib/api";
import { useRunQuery } from "../lib/queries";
import { navigate } from "../lib/router";
import { DIFF_COLOR, DIFF_ORDER, dur, entries, isNum, num, pct, shortHash, tierColor, when } from "../lib/format";
import { Badge, Button, Card, CardHeader, CopyButton, ErrorBox, Meter, Skeleton, Ticker, Tip } from "../components/ui";
import { BarList, Donut, Histogram, Sankey, Stat, type SLink, type SNode } from "../components/charts";

const p0 = (v: number) => `${Math.round(v * 100)}%`;
const p1 = (v: number) => `${(v * 100).toFixed(1)}%`;
const n0 = (v: number) => Math.round(v).toLocaleString("en-US");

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

export default function Overview() {
  const ov = useRunQuery<OV>("overview", "/overview");
  const pl = useRunQuery<PipelineResp>("pipeline", "/pipeline");
  const flow = useMemo(() => flowWithAmplification(pl.data), [pl.data]);
  if (ov.error) return <ErrorBox error={ov.error} />;
  if (!ov.data)
    return (
      <div className="space-y-5">
        <Skeleton className="h-52" />
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">{[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-28" />)}</div>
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
  const fallbacks = run.fallback_roles ?? [];
  const certs = tr.certificates ?? 0;
  // honest headline: only claim certificates when every minted task carries one
  const allCertified = minted > 0 && certs >= minted;
  const diffRows = entries(d.difficulty).sort((a, b) => DIFF_ORDER.indexOf(a[0]) - DIFF_ORDER.indexOf(b[0]));
  const rv = d.review ?? {};
  const stageMax = Math.max(1, ...(d.stage_strip ?? []).map((s) => (isNum(s.duration_s) ? s.duration_s : 0)));

  return (
    <div className="space-y-5">
      {/* HERO */}
      <div className="grid gap-5 xl:grid-cols-[1fr_380px]">
        <Card glow className="overflow-hidden px-7 py-7">
          <div aria-hidden className="pointer-events-none absolute -right-24 -top-24 size-[380px] rounded-full bg-ember/20 blur-[90px]" />
          <div aria-hidden className="pointer-events-none absolute -bottom-32 left-1/3 size-[300px] rounded-full bg-proof/10 blur-[90px]" />
          <div className="relative">
            <div className="flex flex-wrap items-center gap-2 text-[12px] text-muted">
              <Badge tone={run.status === "completed" ? "ok" : run.status === "crashed" ? "bad" : "warn"} dot={run.status === "completed" ? "#4ade80" : "#fbbf24"}>{run.status ?? "unknown"}</Badge>
              <span className="font-mono text-fg/90">{run.id}</span>
              <span className="text-dim">·</span> seed <span className="font-mono text-fg/90">{String(run.seed ?? "–")}</span>
              <span className="text-dim">·</span> {dur(run.duration_s)}
              {run.profile && (<><span className="text-dim">·</span> profile <span className="text-fg/90">{run.profile}</span></>)}
              <span className="text-dim">·</span> {when(run.finished_at ?? run.started_at)}
            </div>
            <motion.h1 initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.7, ease: [0.16, 1, 0.3, 1] }} className="mt-5 max-w-3xl text-[40px] font-semibold leading-[1.06] tracking-[-0.035em] md:text-[48px]">
              <Ticker value={minted} format={n0} className="text-gradient" /> <span className="text-fg">tasks minted,</span>
              <br />
              <span className="text-fg/70">{allCertified ? "each with a validity certificate." : "each one through the proof gate."}</span>
            </motion.h1>
            <p className="mt-4 max-w-2xl text-[14px] leading-relaxed text-muted">
              Requirements, a working reference solution and hidden tests for every task. The reference passes {pct(k.validity?.yield)} of {num(k.validity?.checked)} proof-gate checks,
              the starting state fails, tests are mutation-scored, and the same seed reproduces the dataset byte-for-byte.{" "}
              {allCertified ? "Every task carries a re-checkable certificate of content hashes and verdicts." : <>{num(certs)} of {num(minted)} tasks carry a recorded certificate in this run.</>}
            </p>
            <div className="mt-6 flex flex-wrap items-center gap-3">
              {d.flagship && (
                <Button variant="primary" onClick={() => navigate(`/task/${encodeURIComponent(d.flagship!.id)}`)}>
                  <Sparkles size={15} /> Open flagship: {d.flagship.title ?? d.flagship.id} <ArrowRight size={15} />
                </Button>
              )}
              <Button variant="outline" onClick={() => navigate("/evidence")}><ShieldCheck size={15} /> See the evidence</Button>
              <Button variant="ghost" onClick={() => navigate("/review")}>Review queue · {num(rv.pending)} pending</Button>
            </div>
            {fallbacks.length > 0 && (
              <div className="mt-6 flex items-start gap-2.5 rounded-xl border border-warn/25 bg-warn/[0.06] px-3.5 py-2.5 text-[12.5px] text-warn">
                <TriangleAlert size={15} className="mt-0.5 shrink-0" />
                <span>
                  This run used {fallbacks.length} built-in fallback component{fallbacks.length > 1 ? "s" : ""} ({fallbacks.slice(0, 4).join(", ")}{fallbacks.length > 4 ? ", …" : ""}).
                  Numbers are real for this run, but fallback stages record fewer details.
                </span>
              </div>
            )}
          </div>
        </Card>

        <Card className="flex flex-col px-5 py-5">
          <div className="flex items-center gap-2 text-[11.5px] font-medium uppercase tracking-[0.1em] text-muted"><Fingerprint size={14} className="text-proof" /> Determinism</div>
          <div className="mt-3 flex items-center gap-2">
            {det.match === true ? <Badge tone="ok">tasks.jsonl hash matches manifest</Badge> : det.match === false ? <Badge tone="bad">hash mismatch</Badge> : <Badge>no recorded hash</Badge>}
            {det.repro_verified === true && <Badge tone="proof">re-run verified</Badge>}
          </div>
          <div className="mt-4 text-[11px] uppercase tracking-wider text-dim">SHA-256 of tasks.jsonl</div>
          <div className="mt-1 flex items-start gap-1.5">
            <code className="break-all font-mono text-[12.5px] leading-relaxed text-fg/90">{det.tasks_sha256 ?? "–"}</code>
            <CopyButton value={det.tasks_sha256} label="Copy SHA-256" />
          </div>
          <dl className="mt-4 grid grid-cols-2 gap-3 text-[12px]">
            <div><dt className="text-dim">artifact hashes</dt><dd className="mt-0.5 font-mono text-fg">{num(det.files_ok)}/{num(det.files_checked)} ok</dd></div>
            <div><dt className="text-dim">seed</dt><dd className="mt-0.5 font-mono text-fg">{String(det.seed ?? run.seed ?? "–")}</dd></div>
            <div><dt className="text-dim">code</dt><dd className="mt-0.5 font-mono text-fg">{shortHash(run.code_sha256, 10)}</dd></div>
            <div><dt className="text-dim">python</dt><dd className="mt-0.5 font-mono text-fg">{run.python ?? "–"}</dd></div>
          </dl>
          <div className="mt-auto pt-4 text-[11.5px] leading-relaxed text-dim">
            Check it yourself: <code className="text-muted">python -m forgebench verify-repro {run.path ?? "out/runs/<run>"}</code>
          </div>
        </Card>
      </div>

      {/* KPI TICKERS */}
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
        <Stat label="Valid" accent="#4ade80" value={<Ticker value={k.validity?.yield} format={p0} />} sub={<>{num(k.validity?.valid)} / {num(k.validity?.checked)} passed the proof gate</>} hint="Reference passes 3x, untouched workspace fails, not flaky." />
        <Stat
          label="Mutation score"
          accent="#ff7a45"
          value={
            <span className="flex items-baseline gap-2">
              {isNum(mut.before) && isNum(mut.after) && mut.after !== mut.before ? (
                <>
                  <span className="text-[18px] text-muted"><Ticker value={mut.before} format={p0} /></span>
                  <ArrowRight size={16} className="self-center text-ember-2" />
                  <Ticker value={mut.after} format={p0} />
                </>
              ) : (
                <Ticker value={mut.mean_valid ?? mut.mean} format={p0} />
              )}
            </span>
          }
          sub={mut.amplified ? <>{num(mut.tasks_amplified)} tasks hardened · +{num(mut.added_tests)} tests</> : "mean over valid tasks · no amplification recorded"}
          hint="Share of injected mutants of the reference solution that the hidden tests kill (before → after mutation-guided test amplification)."
        />
        <Stat label="AC → test coverage" accent="#5eead4" value={isNum(tr.ac_coverage) ? <Ticker value={tr.ac_coverage} format={p0} /> : "–"} sub={tr.ac_total ? <>{num(tr.ac_mapped)}/{num(tr.ac_total)} acceptance criteria mapped</> : "no structured acceptance criteria in this run"} hint="Every acceptance criterion should map to at least one hidden test." />
        <Stat label="F2P / P2P tests" accent="#a78bfa" value={<span className="tnum">{num(tr.fail_to_pass_tests)}<span className="text-muted"> / </span>{num(tr.pass_to_pass_tests)}</span>} sub={<>FAIL_TO_PASS known on {num(tr.tasks_with_f2p)} tasks</>} hint="SWE-bench style: tests that must flip from failing to passing, and tests that must keep passing." />
        <Stat label="Variants" accent="#7dd3fc" value={<Ticker value={k.families?.variants} format={n0} />} sub={<>{num(k.families?.count)} families · mean size {num(k.families?.mean_size, 1)}</>} hint="Each variant is re-validated through the same proof gate." />
      </div>

      {/* PIPELINE */}
      <Card>
        <CardHeader icon={<Workflow size={16} />} title="Pipeline flow" subtitle="Where every candidate went: proof gate, amplification, variation, calibration, export. Rejections are shown with their reason." right={pl.data?.counts?.rejected ? <Badge tone="bad">{pl.data.counts.rejected} rejected by the gate</Badge> : null} />
        <div className="px-5 pb-3">
          {pl.isLoading ? <Skeleton className="h-[300px]" /> : <Sankey nodes={flow.nodes} links={flow.links} height={310} onNode={(id) => id.startsWith("rejected") ? navigate("/tasks?status=rejected") : undefined} />}
        </div>
        <div className="grid grid-cols-2 gap-px overflow-hidden rounded-b-[18px] border-t border-line bg-line md:grid-cols-4 xl:[grid-template-columns:repeat(var(--n),minmax(0,1fr))]" style={{ ["--n" as string]: Math.max(1, (d.stage_strip ?? []).length) }}>
          {(d.stage_strip ?? []).map((s, i) => (
            <div key={s.key} className="bg-surface/90 px-4 py-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-medium uppercase tracking-wider text-muted">{i + 1}. {s.label ?? s.key}</span>
                {s.crashed && <Badge tone="bad">crashed</Badge>}
              </div>
              <div className="mt-1 text-[18px] font-semibold tnum text-fg">{num(s.count)}</div>
              <Tip content={s.description}><div><Meter value={isNum(s.duration_s) ? s.duration_s / stageMax : 0} color="linear-gradient(90deg,#ff7a45,#ffb36b)" className="mt-2" label={`${s.label} duration`} /></div></Tip>
              <div className="mt-1 font-mono text-[10.5px] text-dim">{dur(s.duration_s)}</div>
            </div>
          ))}
        </div>
      </Card>

      {/* MIX */}
      <div className="grid gap-5 lg:grid-cols-2 xl:grid-cols-4">
        <Card>
          <CardHeader icon={<Cpu size={16} />} title="Generators" subtitle="valid tasks by source generator" />
          <div className="px-5 pb-5"><BarList data={entries(d.generators)} onClick={(g) => navigate(`/tasks?generator=${encodeURIComponent(g)}`)} /></div>
        </Card>
        <Card>
          <CardHeader icon={<Layers size={16} />} title="Task kinds" subtitle="bug fixes vs features vs refactors" />
          <div className="px-5 pb-5"><Donut data={entries(d.kinds)} sub="tasks" /></div>
        </Card>
        <Card>
          <CardHeader icon={<Flame size={16} />} title="Difficulty" subtitle="from the solver ladder (calibrated)" />
          <div className="px-5 pb-5"><BarList data={diffRows} colorFor={(kk) => DIFF_COLOR[kk] ?? "#94a3b8"} onClick={(v) => navigate(`/tasks?difficulty=${encodeURIComponent(v)}`)} /></div>
        </Card>
        <Card>
          <CardHeader icon={<GitFork size={16} />} title="Variation tiers" subtitle="variants by tier (re-validated)" />
          <div className="px-5 pb-5">
            {entries(d.tiers).length ? (
              <Donut data={entries(d.tiers)} sub="variants" colorFor={(t) => tierColor(t)} />
            ) : (
              <BarList data={entries(d.variators)} empty="No variants in this run" />
            )}
          </div>
        </Card>
      </div>

      <div className="grid gap-5 lg:grid-cols-[1.3fr_1fr]">
        <Card>
          <CardHeader title="Mutation score distribution" subtitle="per valid task; amber bars are ≥ 80% (strong tests)" />
          <div className="px-5 pb-5"><Histogram bins={d.mutation_histogram ?? []} highlightFrom={0.8} /></div>
        </Card>
        <Card>
          <CardHeader title="Solver ladder (quick look)" subtitle="pass rate per solver; null + reference are controls" right={<Button size="sm" variant="ghost" onClick={() => navigate("/calibration")}>Calibration <ArrowRight size={13} /></Button>} />
          <div className="px-5 pb-5">
            <BarList data={(d.solvers ?? []).filter((s) => isNum(s.pass_rate)).map((s) => [s.solver + (s.control ? " (control)" : ""), s.pass_rate as number])} max={1} format={p1} empty="No calibration in this run" />
          </div>
        </Card>
      </div>
    </div>
  );
}
