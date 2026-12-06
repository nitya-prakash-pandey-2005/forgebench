import { motion } from "motion/react";
import { Brain, FlaskConical, Radar, ScanSearch, Sigma, Trophy } from "lucide-react";
import type { ContaminationResp, Dict, ModelsResp } from "../lib/api";
import { useRunQuery } from "../lib/queries";
import { navigate } from "../lib/router";
import { cn, isNum, num, pct, titleCase } from "../lib/format";
import { Badge, Card, CardHeader, Empty, ErrorBox, PageHeader, Skeleton, Tip } from "../components/ui";
import { colorAt, Histogram, WrightMap } from "../components/charts";

function heat(v: number | null | undefined) {
  if (!isNum(v)) return "transparent";
  return `rgb(59 232 255 / ${(0.05 + v * 0.38).toFixed(3)})`;
}

/** Render whatever F6's report card provides: highlights (strings) first, then scalar fields. */
function ReportCardF6({ data }: { data: unknown }) {
  if (!data || typeof data !== "object") return <Empty title="No report card from the calibrator" hint="The dashboard's own per-solver breakdown is shown above." />;
  const d = data as Dict;
  const highlights = [d.highlights, d.findings, d.notes, d.summary].find((x) => Array.isArray(x)) as unknown[] | undefined;
  const scalars = Object.entries(d).filter(([, v]) => ["string", "number", "boolean"].includes(typeof v)).slice(0, 14);
  return (
    <div className="space-y-3">
      {highlights && (
        <ul className="space-y-1.5">
          {highlights.slice(0, 8).map((h, i) => (
            <li key={i} className="flex gap-2 text-[12.5px] leading-snug text-fg/90"><span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-ember" />{typeof h === "string" ? h : JSON.stringify(h)}</li>
          ))}
        </ul>
      )}
      {scalars.length > 0 && (
        <dl className="grid grid-cols-2 gap-x-6">
          {scalars.map(([k, v]) => (
            <div key={k} className="flex justify-between gap-3 border-b border-line py-1.5 text-[12px]"><dt className="text-muted">{titleCase(k)}</dt><dd className="font-mono text-fg">{typeof v === "number" ? num(v, 3) : String(v)}</dd></div>
          ))}
        </dl>
      )}
      {!highlights && !scalars.length && <pre className="max-h-60 overflow-auto rounded-[3px] bg-black/30 p-3 font-mono text-[11px] text-muted">{JSON.stringify(d, null, 2).slice(0, 4000)}</pre>}
    </div>
  );
}

export default function Calibration() {
  const m = useRunQuery<ModelsResp>("models", "/models");
  const c = useRunQuery<ContaminationResp>("contamination", "/contamination");
  if (m.error) return <ErrorBox error={m.error} />;
  const d = m.data;
  const card = d?.report_card ?? [];
  const dims = ["difficulty", "kind", "origin", "tier", "bug_type"].filter((dim) => card.some((s) => s.by?.[dim] && Object.keys(s.by[dim]).length));
  const pak = d?.pass_at_k ?? {};
  const pakKs = [...new Set(Object.values(pak).flatMap((x) => Object.keys(x ?? {})))].sort((a, b) => Number(a) - Number(b));
  const rob = d?.robustness;
  const ct = c.data;
  const topItems = [...(ct?.items ?? [])].filter((i) => isNum(i.score)).sort((a, b) => (b.score ?? 0) - (a.score ?? 0)).slice(0, 8);

  return (
    <div className="space-y-5">
      <PageHeader eyebrow="Calibration" subtitle="Real solvers attempt every task, so we can measure how hard it is and spot a model that only memorised it." title={<>How hard is each task, <span className="text-muted">really?</span></>}>
        Every valid task is attempted by a solver ladder (null and reference are controls; real solvers include a local LLM). Pass rates set difficulty, a Rasch (IRT) fit puts tasks and solvers on one scale, and variants test for memorisation.
      </PageHeader>

      {!d ? <Skeleton className="h-72" /> : (
        <Card data-tour="solver-ladder">
          <CardHeader icon={<Trophy size={16} />} title="Solver ladder" subtitle="pass rate per solver across all calibrated tasks" right={<Badge>{num(card.length)} solvers</Badge>} />
          <div className="grid gap-3 px-5 pb-5 md:grid-cols-2 xl:grid-cols-4">
            {card.length === 0 && <Empty title="No calibration attempts recorded" />}
            {[...card].sort((a, b) => (b.pass_rate ?? -1) - (a.pass_rate ?? -1)).map((s, i) => (
              <motion.div key={s.solver} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * 0.06 }} className="rounded-[3px] border border-line bg-arc/[0.02] p-4">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-mono text-[13px] text-fg">{s.solver}</span>
                  {s.oracle ? <Badge tone="proof">oracle</Badge> : s.control ? <Badge>control</Badge> : <Badge tone="ember">solver</Badge>}
                </div>
                <div className="mt-3 font-display text-[32px] font-extrabold leading-none tnum" style={{ color: s.control ? "#8aa3b5" : colorAt(i) }}>{pct(s.pass_rate)}</div>
                <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-arc/[0.06]">
                  <motion.div className="h-full rounded-full" style={{ background: s.control ? "#2b5266" : `linear-gradient(90deg, ${colorAt(i)}, #ffd27a)` }} initial={{ width: 0 }} animate={{ width: `${(s.pass_rate ?? 0) * 100}%` }} transition={{ duration: 0.9 }} />
                </div>
                <div className="mt-2 text-[11.5px] text-dim">{num(s.passed)} / {num(s.attempts)} solved · {isNum(s.mean_duration_s) ? `${s.mean_duration_s.toFixed(1)} s avg` : "–"}</div>
              </motion.div>
            ))}
          </div>
          {dims.length > 0 && (
            <div className="overflow-x-auto border-t border-line px-5 py-4">
              {dims.map((dim) => {
                const cats = [...new Set(card.flatMap((s) => Object.keys(s.by?.[dim] ?? {})))].sort();
                return (
                  <table key={dim} className="mb-4 w-full min-w-[560px] border-separate border-spacing-1 text-[12px] last:mb-0">
                    <caption className="mb-1 text-left text-[11px] font-medium uppercase tracking-wider text-dim">pass rate by {dim.replace("_", " ")}</caption>
                    <thead><tr><th className="w-40" />{cats.map((k) => <th key={k} scope="col" className="px-2 text-left font-normal text-muted">{k}</th>)}</tr></thead>
                    <tbody>
                      {card.map((s) => (
                        <tr key={s.solver}>
                          <th scope="row" className="truncate pr-2 text-left font-mono font-normal text-fg/90">{s.solver}</th>
                          {cats.map((k) => {
                            const cell = s.by?.[dim]?.[k];
                            return (
                              <td key={k} className="rounded-[3px] px-2 py-1.5 font-mono tnum text-fg" style={{ background: heat(cell?.rate) }}>
                                <Tip content={cell ? `${cell.passed}/${cell.attempts} solved` : "no attempts"}><span>{cell ? pct(cell.rate) : "–"}</span></Tip>
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                );
              })}
            </div>
          )}
        </Card>
      )}

      <div className="grid gap-5 xl:grid-cols-[1.4fr_1fr]">
        <Card>
          <CardHeader icon={<Sigma size={16} />} title="IRT: task difficulty vs solver ability" subtitle="Rasch model on a shared logit scale (Wright map). Dots are tasks, pins are solvers." right={d?.irt?.available ? <Badge tone="violet">{d.irt.converged === false ? "not converged" : "fitted"}</Badge> : <Badge>not available</Badge>} />
          <div className="px-5 pb-3">
            {d ? <WrightMap items={d.wright?.items ?? []} persons={d.wright?.persons ?? []} onItem={(id) => navigate(`/task/${encodeURIComponent(id)}`)} /> : <Skeleton className="h-60" />}
          </div>
          <div className="border-t border-line px-5 py-2.5 text-[11.5px] text-dim">source: {d?.wright?.source ?? d?.irt?.source ?? "–"}{d?.irt?.reason ? ` · ${String(d.irt.reason)}` : ""}</div>
        </Card>
        <Card>
          <CardHeader icon={<FlaskConical size={16} />} title="pass@k" subtitle="unbiased estimator over samples per task (mean across tasks)" />
          <div className="px-5 pb-5">
            {Object.keys(pak).length === 0 ? <Empty title="No pass@k recorded" hint="Recorded when solvers draw more than one sample per task." /> : (
              <table className="w-full text-[12.5px]">
                <thead><tr className="text-left text-[11px] uppercase tracking-wider text-dim"><th className="py-1.5 font-normal">solver</th>{pakKs.map((k) => <th key={k} className="py-1.5 font-normal">@{k}</th>)}</tr></thead>
                <tbody>
                  {Object.entries(pak).map(([s, ks]) => (
                    <tr key={s} className="border-t border-line"><td className="py-2 font-mono text-fg">{s}</td>{pakKs.map((k) => <td key={k} className="py-2 font-mono tnum text-muted">{pct(ks?.[k], 1)}</td>)}</tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </Card>
      </div>

      <div className="grid gap-5 xl:grid-cols-2">
        <Card>
          <CardHeader icon={<Brain size={16} />} title="Memorisation probe" subtitle="pass rate on the original task vs its variants; a big drop hints the solver memorised the original" right={rob?.flags && rob.flags.length ? <Badge tone="warn">{rob.flags.length} flags</Badge> : null} />
          <div className="space-y-3 px-5 pb-5">
            {(rob?.computed ?? []).length === 0 && <Empty title="No parent/variant pairs calibrated" />}
            {(rob?.computed ?? []).map((r) => {
              const gap = r.gap ?? null;
              return (
                <div key={r.solver} className="rounded-[3px] border border-line p-3">
                  <div className="flex items-center justify-between gap-2 text-[12.5px]">
                    <span className="font-mono text-fg">{r.solver}{r.control ? <span className="ml-2 text-[11px] text-dim">(control)</span> : null}</span>
                    <span className={cn("font-mono text-[12px]", isNum(gap) && gap > 0.15 ? "text-warn" : "text-muted")}>gap {isNum(gap) ? `${gap > 0 ? "+" : ""}${(gap * 100).toFixed(1)} pts` : "–"}</span>
                  </div>
                  <div className="relative mt-3 h-6">
                    <div className="absolute inset-x-0 top-1/2 h-px bg-white/10" />
                    {isNum(r.parent_pass_rate) && isNum(r.variant_pass_rate) && (
                      <div className="absolute top-1/2 h-[3px] -translate-y-1/2 rounded-full bg-gradient-to-r from-proof to-ember" style={{ left: `${Math.min(r.parent_pass_rate, r.variant_pass_rate) * 100}%`, width: `${Math.abs(r.parent_pass_rate - r.variant_pass_rate) * 100}%` }} />
                    )}
                    {isNum(r.parent_pass_rate) && <Tip content={`original: ${pct(r.parent_pass_rate, 1)}`}><span className="absolute top-1/2 size-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-bg bg-proof" style={{ left: `${r.parent_pass_rate * 100}%` }} /></Tip>}
                    {isNum(r.variant_pass_rate) && <Tip content={`variants: ${pct(r.variant_pass_rate, 1)}`}><span className="absolute top-1/2 size-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-bg bg-ember" style={{ left: `${r.variant_pass_rate * 100}%` }} /></Tip>}
                  </div>
                  <div className="mt-1 flex justify-between text-[11px] text-dim"><span><span className="text-proof">●</span> original {pct(r.parent_pass_rate)} <span className="ml-2 text-ember">●</span> variants {pct(r.variant_pass_rate)}</span><span>{num(r.pairs)} pairs · {num(r.flips)} flips</span></div>
                </div>
              );
            })}
            <div className="text-[11px] text-dim">{rob?.probe_source ? `probe: ${rob.probe_source}` : rob?.computed_source ?? ""}</div>
          </div>
        </Card>

        <Card>
          <CardHeader icon={<ScanSearch size={16} />} title="Near-duplicate screen" subtitle="MinHash similarity against bundled public-benchmark signatures (hashes only). A screen, not a proof of absence." right={ct ? <Badge tone={ct.flagged ? "bad" : "ok"}>{num(ct.flagged)} flagged / {num(ct.checked)}</Badge> : null} />
          <div className="px-5 pb-5">
            {c.error ? <ErrorBox error={c.error} /> : !ct ? <Skeleton className="h-48" /> : (
              <>
                <div className="mb-2 flex flex-wrap gap-4 text-[12px] text-muted">
                  <span>threshold <b className="font-mono text-fg">{num(ct.threshold, 2)}</b></span>
                  <span>max <b className="font-mono text-fg">{num(ct.max, 3)}</b></span>
                  <span>mean <b className="font-mono text-fg">{num(ct.mean, 3)}</b></span>
                  <span>near threshold <b className="font-mono text-fg">{num(ct.near_threshold)}</b></span>
                </div>
                <Histogram bins={ct.histogram ?? []} height={120} color="#7fdcff" xFormat={(v) => v.toFixed(2)} />
                <ul className="mt-3 space-y-1">
                  {topItems.map((it) => (
                    <li key={it.id}>
                      <button type="button" onClick={() => navigate(`/task/${encodeURIComponent(it.id)}`)} className="flex w-full items-center gap-3 rounded-[3px] px-1.5 py-1 text-left text-[12px] hover:bg-arc/[0.03]">
                        <span className={cn("font-mono tnum", it.contaminated ? "text-bad" : "text-muted")}>{num(it.score, 3)}</span>
                        <span className="min-w-0 flex-1 truncate text-fg/90">{it.title ?? it.id}</span>
                        {it.nearest && <span className="truncate font-mono text-[10.5px] text-dim">{String((it.nearest as Dict).source ?? (it.nearest as Dict).id ?? "")}</span>}
                      </button>
                    </li>
                  ))}
                </ul>
                <div className="mt-3 flex items-center gap-2 text-[11px] text-dim"><Radar size={12} /> checker: <span className="truncate font-mono">{ct.checker ?? "–"}</span>{ct.checker_fallback && <Badge tone="warn">fallback</Badge>}</div>
              </>
            )}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader icon={<Trophy size={16} />} title="Report card highlights" subtitle="from forgebench.calibrate.report_card when present" />
        <div className="px-5 pb-5">{d ? <ReportCardF6 data={d.report_card_f6} /> : <Skeleton className="h-24" />}</div>
      </Card>
    </div>
  );
}
