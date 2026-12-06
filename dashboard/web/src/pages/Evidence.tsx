import { useState, type ReactNode } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Tabs } from "radix-ui";
import { motion } from "motion/react";
import { CheckCircle2, FileText, Fingerprint, Loader2, Repeat, ShieldCheck, Shuffle, XCircle } from "lucide-react";
import { toast } from "sonner";
import { api, runPath, type EvidenceResp, type VerifyResp } from "../lib/api";
import { useRunQuery } from "../lib/queries";
import { useRun } from "../lib/run";
import { navigate } from "../lib/router";
import { cn, entries, isNum, num, pct, shortHash } from "../lib/format";
import { Badge, Button, Card, CardHeader, CopyButton, Empty, ErrorBox, PageHeader, Skeleton, Ticker } from "../components/ui";
import { BarList, Histogram } from "../components/charts";

const p0 = (v: number) => `${Math.round(v * 100)}%`;
const f2 = (v: number) => v.toFixed(2);

function Pillar({ icon, title, claim, accent, children, delay, tour }: { icon: ReactNode; title: string; claim: string; accent: string; children: ReactNode; delay: number; tour?: string }) {
  return (
    <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ delay, duration: 0.6, ease: [0.16, 1, 0.3, 1] }} data-tour={tour} className="card overflow-hidden">
      <div aria-hidden className="absolute inset-x-0 top-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${accent}, transparent)` }} />
      <div aria-hidden className="pointer-events-none absolute -top-20 left-1/2 size-48 -translate-x-1/2 rounded-full opacity-25 blur-3xl" style={{ background: accent }} />
      <div className="relative px-5 pt-5">
        <div className="flex items-center gap-2.5">
          <div className="grid size-9 place-items-center rounded-[3px] border" style={{ borderColor: `${accent}55`, color: accent, background: `${accent}14` }}>{icon}</div>
          <div className="font-display text-[22px] font-extrabold uppercase tracking-[-0.01em]">{title}</div>
        </div>
        <p className="mt-2 text-[12.5px] leading-relaxed text-muted">{claim}</p>
      </div>
      <div className="relative space-y-4 px-5 pb-5 pt-4">{children}</div>
    </motion.div>
  );
}

function Big({ label, value, sub }: { label: ReactNode; value: ReactNode; sub?: ReactNode }) {
  return (
    <div>
      <div className="hud-label text-[11.5px] text-muted">{label}</div>
      <div className="mt-1.5 font-display text-[28px] font-bold leading-none tracking-tight tnum">{value}</div>
      {sub && <div className="mt-1 text-[11.5px] text-muted">{sub}</div>}
    </div>
  );
}

function Verify() {
  const { run } = useRun();
  const status = useQuery({ queryKey: ["verify-status"], queryFn: () => api<{ available: boolean; reason?: string | null; max_tasks?: number }>("/api/verify/status"), staleTime: 30_000 });
  const m = useMutation({
    mutationFn: () => api<VerifyResp>(runPath(run as string, "/verify"), { method: "POST", body: JSON.stringify({ limit: 3 }) }),
    onSuccess: (r) => {
      if (!r.available) toast.warning("Certificate verifier unavailable", { description: r.reason ?? undefined });
      else if (r.passed === r.verified) toast.success(`All ${r.verified} certificates re-verified`);
      else toast.error(`${(r.verified ?? 0) - (r.passed ?? 0)} of ${r.verified} certificates failed`);
    },
    onError: (e) => toast.error("Verify failed", { description: e instanceof Error ? e.message : String(e) }),
  });
  const r = m.data;
  return (
    <Card glow>
      <CardHeader
        icon={<ShieldCheck size={16} />}
        title="Verify certificates now"
        subtitle="Re-runs the proof for a sample of tasks in a fresh sandbox and compares hashes + verdicts with the recorded certificate (forgebench.validate.certificate.verify)."
        right={
          <Button variant="primary" onClick={() => m.mutate()} disabled={m.isPending || !run}>
            {m.isPending ? <Loader2 size={15} className="animate-spin" /> : <ShieldCheck size={15} />} {m.isPending ? "Verifying…" : "Verify 3 tasks"}
          </Button>
        }
      />
      <div className="px-5 pb-5">
        {status.data && !status.data.available && !r && (
          <div className="rounded-[3px] border border-warn/25 bg-warn/[0.05] px-3 py-2 text-[12px] text-warn">Verifier unavailable in this install: {status.data.reason}. Artifact hashes below are still checked live.</div>
        )}
        {r && (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
              {r.available ? <Badge tone={r.passed === r.verified ? "ok" : "bad"}>{num(r.passed)}/{num(r.verified)} certificates hold</Badge> : <Badge tone="warn">verifier unavailable</Badge>}
              <Badge tone={r.integrity?.all_ok ? "ok" : "bad"}>{num(r.integrity?.ok)}/{num(r.integrity?.checked)} artifact hashes match</Badge>
              {r.integrity?.tasks_match === true && <Badge tone="proof">tasks.jsonl SHA-256 matches manifest</Badge>}
            </div>
            {!r.available && <div className="text-[12px] text-dim">{r.reason}</div>}
            <ul className="space-y-1.5">
              {(r.results ?? []).map((x) => (
                <li key={x.task_id} className="flex items-start gap-2.5 rounded-[3px] border border-line px-3 py-2">
                  {x.ok ? <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-ok" /> : <XCircle size={16} className="mt-0.5 shrink-0 text-bad" />}
                  <div className="min-w-0 flex-1">
                    <button type="button" onClick={() => navigate(`/task/${encodeURIComponent(x.task_id)}`)} className="truncate text-left text-[12.5px] text-fg hover:underline">{x.title ?? x.task_id}</button>
                    <div className="font-mono text-[10.5px] text-dim">{x.task_id} · {isNum(x.duration_s) ? `${x.duration_s.toFixed(1)} s` : ""}{x.has_certificate ? "" : " · no recorded certificate"}</div>
                    {(x.problems ?? []).map((p, i) => <div key={i} className="mt-0.5 text-[11.5px] text-bad">{p}</div>)}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </Card>
  );
}

export default function Evidence() {
  const q = useRunQuery<EvidenceResp>("evidence", "/evidence");
  const [doc, setDoc] = useState("evidence");
  const { run } = useRun();
  if (q.error) return <ErrorBox error={q.error} />;
  const e = q.data;
  const diff = e?.different?.computed ?? {};
  // the pipeline's own diversity report (cross-family near-duplicates, MinHash) is the official number when present
  const dv = (e?.different?.diversity ?? null) as { lexical_diversity?: number; near_duplicates?: { near_dup_rate?: number; pairs_cross_family?: number; threshold?: number; target_rate?: number } } | null;
  const nd = dv?.near_duplicates;
  const rel = e?.reliable ?? {};
  const rep = e?.repeatable ?? {};
  const val = rel.validation ?? {};
  const amp = rel.amplification ?? {};
  return (
    <div className="space-y-5">
      <PageHeader eyebrow="Evidence" subtitle="The three things the track asks us to prove, each computed from this run's files." title={<>Different. Reliable. <span className="text-gradient">Repeatable.</span></>}>
        Nothing on this page is typed in by hand: every number is recomputed from the run folder when the page loads.
      </PageHeader>
      {!e ? <div className="grid gap-5 lg:grid-cols-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-[460px]" />)}</div> : (
        <div className="grid gap-5 lg:grid-cols-3">
          <Pillar icon={<Shuffle size={18} />} title="Different" accent="#a78bfa" delay={0} claim="Tasks are not near-copies of each other: low pairwise overlap, many categories, variants measurably far from their parent.">
            <div className="grid grid-cols-2 gap-4">
              {isNum(dv?.lexical_diversity) ? (
                <Big label="lexical diversity" value={<Ticker value={dv.lexical_diversity} format={(v) => v.toFixed(3)} />} sub="1 − mean pairwise MinHash Jaccard" />
              ) : (
                <Big label="lexical diversity" value={isNum(diff.lexical_diversity) ? <Ticker value={diff.lexical_diversity} format={f2} /> : "–"} sub="1 − mean pairwise Jaccard" />
              )}
              {isNum(nd?.near_dup_rate) ? (
                <Big label="near-duplicate rate" value={<Ticker value={nd.near_dup_rate} format={(v) => `${(v * 100).toFixed(1)}%`} />} sub={`tasks with a cross-family twin ≥ ${nd.threshold ?? 0.8} Jaccard (target < ${Math.round((nd.target_rate ?? 0.05) * 100)} %)`} />
              ) : (
                <Big label="near-duplicate rate" value={isNum(diff.near_duplicate_rate) ? <Ticker value={diff.near_duplicate_rate} format={p0} /> : "–"} sub={`${num(diff.near_duplicates)} of ${num(diff.tasks)} tasks`} />
              )}
              <Big label="categories" value={num(diff.categories)} sub={`coverage entropy ${num(diff.category_coverage, 2)}`} />
              <Big label="variant distance" value={isNum(diff.mean_variant_distance) ? diff.mean_variant_distance.toFixed(2) : "–"} sub={`mean over ${num(diff.variant_pairs)} parent→variant pairs`} />
            </div>
            <div>
              <div className="mb-1.5 text-[11px] uppercase tracking-wider text-dim">by bug family / kind</div>
              <BarList data={entries(e.different?.counts?.bug_type).length ? entries(e.different?.counts?.bug_type) : entries(e.different?.counts?.kind)} limit={6} />
            </div>
            {diff.method && <p className="text-[11px] leading-relaxed text-dim">{String(diff.method)}</p>}
          </Pillar>

          <Pillar icon={<ShieldCheck size={18} />} tour="reliable" title="Reliable" accent="#46f2a0" delay={0.08} claim="Every exported task passed the proof gate: reference passes 3x, start state fails, tests kill mutants of the reference.">
            <div className="grid grid-cols-2 gap-4">
              <Big label="valid" value={isNum(rel.yield?.valid) ? <Ticker value={rel.yield!.valid!} format={p0} /> : "–"} sub={`${num(val.valid)} / ${num(val.checked)} checked`} />
              <Big label="strong tests" value={isNum(rel.strong_share) ? <Ticker value={rel.strong_share} format={p0} /> : "–"} sub="mutation score ≥ 80%" />
              <Big label="mutation score" value={isNum(amp.before) && isNum(amp.after) && amp.before !== amp.after ? <span>{pct(amp.before)} <span className="text-ember-2">→</span> {pct(amp.after)}</span> : pct(rel.mutation?.mean_valid ?? rel.mutation?.mean)} sub={amp.available ? `${num(amp.tasks_amplified)} tasks hardened, +${num(amp.added_tests)} tests` : `${num(rel.mutation?.mutants_killed)} / ${num(rel.mutation?.mutants_total)} mutants killed`} />
              <Big label="certificates" value={num(rel.certificates)} sub={`F2P recorded on ${num(rel.fail_to_pass_recorded)} · ACs fully mapped ${num(rel.ac_traceability?.fully_mapped)}/${num(rel.ac_traceability?.tasks_with_requirements)}`} />
            </div>
            <div>
              <div className="mb-1.5 text-[11px] uppercase tracking-wider text-dim">mutation score distribution</div>
              <Histogram bins={rel.mutation_histogram ?? []} height={110} color="#46f2a0" highlightFrom={0.8} />
            </div>
            {entries(rel.reasons).length > 0 && (
              <div>
                <div className="mb-1.5 text-[11px] uppercase tracking-wider text-dim">why candidates were rejected</div>
                <BarList data={entries(rel.reasons)} color="#ff4d57" limit={5} />
              </div>
            )}
          </Pillar>

          <Pillar icon={<Repeat size={18} />} tour="repeatable" title="Repeatable" accent="#3be8ff" delay={0.16} claim="Same seed, same bytes. Every artifact is hashed in the manifest and re-hashed live right now.">
            <div className="grid grid-cols-2 gap-4">
              <Big label="artifact hashes" value={<span className={rep.all_ok ? "text-ok" : rep.checked ? "text-bad" : ""}>{num(rep.ok)}/{num(rep.checked)}</span>} sub="recorded vs re-computed" />
              <Big label="seed" value={<span className="font-mono">{String(rep.seed ?? "–")}</span>} sub={rep.repro_verified === true ? "re-run reproduced byte-for-byte" : "re-run with verify-repro"} />
            </div>
            <div className="rounded-[3px] border border-line bg-black/20 p-3">
              <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-dim"><span className="flex items-center gap-1.5"><Fingerprint size={12} /> tasks.jsonl sha-256</span>{rep.tasks_match === true ? <Badge tone="ok">match</Badge> : rep.tasks_match === false ? <Badge tone="bad">mismatch</Badge> : null}</div>
              <div className="mt-1.5 flex items-start gap-1"><code className="break-all font-mono text-[11.5px] leading-relaxed text-fg/90">{rep.tasks_sha256 ?? "–"}</code><CopyButton value={rep.tasks_sha256} /></div>
            </div>
            <ul className="max-h-52 space-y-1 overflow-y-auto pr-1">
              {(rep.files ?? []).map((f) => (
                <li key={f.name} className="flex items-center gap-2 text-[11.5px]">
                  <span className={cn("size-1.5 shrink-0 rounded-full", f.status === "ok" ? "bg-ok" : f.status === "missing" ? "bg-warn" : "bg-bad")} />
                  <span className="min-w-0 flex-1 truncate font-mono text-muted">{f.name}</span>
                  <span className="font-mono text-dim">{shortHash(f.actual, 10)}</span>
                </li>
              ))}
              {(rep.files ?? []).length === 0 && <li className="text-[12px] text-dim">no hashes recorded in the manifest</li>}
            </ul>
            <div className="text-[11px] text-dim">python {rep.python ?? "–"} · {rep.platform ?? "–"} · forgebench {rep.forgebench_version ?? "–"} · code {shortHash(rep.code_sha256, 10)}</div>
          </Pillar>
        </div>
      )}

      <Verify />

      <Card>
        <Tabs.Root value={doc} onValueChange={setDoc}>
          <div className="flex items-center justify-between gap-3 border-b border-line px-4">
            <Tabs.List aria-label="Reports" className="flex gap-1 pt-2">
              {[["evidence", "EVIDENCE.md"], ["datacard", "Data card"]].map(([v, l]) => (
                <Tabs.Trigger key={v} value={v} className="relative inline-flex h-9 items-center gap-2 px-3 text-[12.5px] text-muted hover:text-fg data-[state=active]:text-fg data-[state=active]:after:absolute data-[state=active]:after:inset-x-2 data-[state=active]:after:-bottom-px data-[state=active]:after:h-[2px] data-[state=active]:after:bg-ember">
                  <FileText size={14} /> {l}
                </Tabs.Trigger>
              ))}
            </Tabs.List>
            <a href={runPath(run ?? "", `/files/${doc === "evidence" ? "EVIDENCE.md" : "datacard.md"}`)} className="text-[12px] text-ember-2 hover:underline">download</a>
          </div>
          {(["evidence", "datacard"] as const).map((k) => {
            const md = k === "evidence" ? e?.evidence_md : e?.datacard_md;
            return (
              <Tabs.Content key={k} value={k} className="prose-fb max-h-[640px] overflow-auto px-6 py-4 outline-none">
                {md ? <Markdown remarkPlugins={[remarkGfm]}>{md.replace(/^---[\s\S]*?\n---\n/, "")}</Markdown> : <Empty title={`${k === "evidence" ? "EVIDENCE.md" : "datacard.md"} not found in this run`} hint="Written by the export stage (forgebench.report.evidence)." />}
              </Tabs.Content>
            );
          })}
        </Tabs.Root>
      </Card>
    </div>
  );
}
