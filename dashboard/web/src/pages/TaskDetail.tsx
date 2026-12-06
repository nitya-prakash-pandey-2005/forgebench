import { useMemo, useState, type ReactNode } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Tabs } from "radix-ui";
import { motion } from "motion/react";
import {
  ArrowLeft, ArrowRight, BadgeCheck, Beaker, FileCode2, FileDiff, FlaskConical, Fingerprint, GitBranch, ListChecks, ScrollText, ShieldCheck, Sparkles, Target,
} from "lucide-react";
import type { Dict, TaskDetail as TD, TestRef } from "../lib/api";
import { useRunQuery } from "../lib/queries";
import { navigate } from "../lib/router";
import { cn, DIFF_COLOR, dur, isNum, num, pct, tierColor, when } from "../lib/format";
import { Badge, Card, CardHeader, CopyButton, Empty, ErrorBox, KV, Meter, Skeleton, StateIcon, Tip } from "../components/ui";
import { Sticker } from "../components/hud";
import { Code, Diff } from "../components/Code";
import { ReviewActions } from "../components/ReviewActions";
import { ProofReplay } from "../components/live";
import { useRun } from "../lib/run";

const link = (id: string) => `/task/${encodeURIComponent(id)}`;

function Ring({ value, size = 104, color = "#f5b83d", label }: { value: number | null | undefined; size?: number; color?: string; label?: ReactNode }) {
  const r = size / 2 - 7;
  const c = 2 * Math.PI * r;
  const v = isNum(value) ? Math.max(0, Math.min(1, value)) : 0;
  return (
    <div className="relative" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90" aria-hidden>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgb(59 232 255 / 0.07)" strokeWidth={7} />
        <motion.circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={color} strokeWidth={7} strokeLinecap="round" strokeDasharray={c} initial={{ strokeDashoffset: c }} animate={{ strokeDashoffset: c * (1 - v) }} transition={{ duration: 1.1, ease: [0.16, 1, 0.3, 1] }} />
      </svg>
      <div className="absolute inset-0 grid place-items-center text-center">
        <div>
          <div className="text-[19px] font-semibold tnum">{pct(value)}</div>
          {label && <div className="text-[10px] uppercase tracking-wider text-dim">{label}</div>}
        </div>
      </div>
    </div>
  );
}

function flatten(o: unknown, prefix = "", out: [string, unknown][] = [], depth = 0): [string, unknown][] {
  if (o && typeof o === "object" && !Array.isArray(o) && depth < 2) {
    for (const [k, v] of Object.entries(o as Dict)) flatten(v, prefix ? `${prefix}.${k}` : k, out, depth + 1);
  } else out.push([prefix, o]);
  return out;
}

function RoleBadge({ role }: { role?: string | null }) {
  if (role === "fail_to_pass") return <Badge tone="ember">F2P</Badge>;
  if (role === "pass_to_pass") return <Badge tone="info">P2P</Badge>;
  return null;
}

function Traceability({ d }: { d: TD }) {
  const reqs = d.requirements ?? [];
  const tests = d.tests ?? [];
  const [sel, setSel] = useState<{ kind: "ac" | "test"; id: string } | null>(null);
  const hotTests = new Set(sel?.kind === "ac" ? reqs.find((r) => r.id === sel.id)?.tests ?? [] : sel?.kind === "test" ? [sel.id] : []);
  const hotAcs = new Set(sel?.kind === "test" ? tests.find((t) => t.id === sel.id)?.acs ?? [] : sel?.kind === "ac" ? [sel.id] : []);
  const mapped = reqs.filter((r) => (r.tests ?? []).length).length;
  return (
    <Card data-tour="requirements">
      <CardHeader
        icon={<Target size={16} />}
        title="Requirements ↔ hidden tests"
        subtitle={reqs.length ? "Click an acceptance criterion to light up the tests that prove it (and vice versa)." : "This task has no structured acceptance criteria; hidden tests are listed below."}
        right={reqs.length ? <Badge tone={mapped === reqs.length ? "ok" : "warn"}>{mapped}/{reqs.length} ACs mapped</Badge> : null}
      />
      <div className={cn("grid gap-4 px-5 pb-5", reqs.length && "md:grid-cols-2")}>
        {reqs.length > 0 && (
          <ul className="space-y-1.5" aria-label="Acceptance criteria">
            {reqs.map((r) => {
              const on = hotAcs.has(r.id);
              const none = !(r.tests ?? []).length;
              return (
                <li key={r.id}>
                  <button type="button" aria-pressed={sel?.kind === "ac" && sel.id === r.id} onClick={() => setSel(sel?.kind === "ac" && sel.id === r.id ? null : { kind: "ac", id: r.id })} className={cn("flex w-full items-start gap-2.5 rounded-[3px] border px-3 py-2 text-left transition-all", on ? "border-proof/50 bg-proof/[0.08] shadow-[0_0_24px_-10px_#3be8ff]" : "border-line hover:border-line-strong hover:bg-arc/[0.02]")}>
                    <span className={cn("mt-0.5 shrink-0 rounded-[3px] px-1.5 py-0.5 font-mono text-[10.5px] font-semibold", on ? "bg-proof/20 text-proof" : "bg-arc/[0.06] text-muted")}>{r.id}</span>
                    <span className="min-w-0 flex-1 text-[12.5px] leading-snug text-fg/90">{r.text || <span className="text-dim">(criterion text not recorded)</span>}</span>
                    <span className={cn("shrink-0 font-mono text-[10.5px]", none ? "text-bad" : "text-dim")}>{none ? "unmapped" : `${r.tests!.length}×`}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        <ul className="space-y-1.5" aria-label="Hidden tests">
          {tests.length === 0 && <Empty title="No test ids recorded" />}
          {tests.map((t: TestRef) => {
            const on = hotTests.has(t.id);
            return (
              <li key={t.id}>
                <button type="button" aria-pressed={sel?.kind === "test" && sel.id === t.id} onClick={() => setSel(sel?.kind === "test" && sel.id === t.id ? null : { kind: "test", id: t.id })} className={cn("flex w-full items-center gap-2.5 rounded-[3px] border px-3 py-2 text-left transition-all", on ? "border-ember/50 bg-ember/[0.08] shadow-[0_0_24px_-10px_#f5b83d]" : "border-line hover:border-line-strong hover:bg-arc/[0.02]")}>
                  <StateIcon state={t.passed === true ? "pass" : t.passed === false ? "fail" : "na"} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-mono text-[12px] text-fg">{t.name ?? t.id}</span>
                    {t.file && <span className="block truncate font-mono text-[10.5px] text-dim">{t.file}</span>}
                  </span>
                  {t.amplified && <Tip content="Added by mutation-guided test amplification"><span><Badge tone="warn">amplified</Badge></span></Tip>}
                  <RoleBadge role={t.role} />
                  {(t.acs ?? []).map((a) => <span key={a} className="font-mono text-[10px] text-proof/80">{a}</span>)}
                </button>
              </li>
            );
          })}
        </ul>
      </div>
    </Card>
  );
}

function CodeTabs({ d }: { d: TD }) {
  const lang = String(d.task?.language ?? "text");
  const diffs = d.diffs ?? [];
  const f = d.files ?? {};
  const tabs = [
    { v: "diff", label: "Reference patch", icon: FileDiff, n: diffs.length },
    { v: "tests", label: "Hidden tests", icon: Beaker, n: f.tests?.length ?? 0 },
    { v: "workspace", label: "Starting workspace", icon: FileCode2, n: f.workspace?.length ?? 0 },
    { v: "reference", label: "Reference files", icon: BadgeCheck, n: f.reference?.length ?? 0 },
  ];
  return (
    <Card data-tour="workspace">
      <Tabs.Root defaultValue="diff">
        <Tabs.List aria-label="Code views" className="flex gap-1 overflow-x-auto border-b border-line px-3 pt-2">
          {tabs.map((t) => (
            <Tabs.Trigger key={t.v} value={t.v} className="relative inline-flex h-9 items-center gap-2 whitespace-nowrap rounded-t-lg px-3 text-[12.5px] text-muted transition-colors hover:text-fg data-[state=active]:text-fg data-[state=active]:after:absolute data-[state=active]:after:inset-x-2 data-[state=active]:after:-bottom-px data-[state=active]:after:h-[2px] data-[state=active]:after:rounded-full data-[state=active]:after:bg-ember">
              <t.icon size={14} /> {t.label} <span className="font-mono text-[10.5px] text-dim">{t.n}</span>
            </Tabs.Trigger>
          ))}
        </Tabs.List>
        <Tabs.Content value="diff" className="space-y-4 p-4 outline-none">
          {diffs.length === 0 && <Empty title="No diff between workspace and reference" />}
          {diffs.map((df) => (
            <div key={df.path}>
              <div className="mb-2 flex items-center gap-2 text-[12px]">
                <span className="font-mono text-fg">{df.path}</span>
                <Badge tone={df.status === "added" ? "ok" : df.status === "deleted" ? "bad" : "neutral"}>{df.status ?? "modified"}</Badge>
                <span className="font-mono text-ok">+{num(df.added)}</span>
                <span className="font-mono text-bad">−{num(df.removed)}</span>
              </div>
              <Diff diff={df.diff ?? ""} lang={df.language ?? lang} />
            </div>
          ))}
        </Tabs.Content>
        {(["tests", "workspace", "reference"] as const).map((k) => (
          <Tabs.Content key={k} value={k} className="space-y-4 p-4 outline-none">
            {(f[k] ?? []).length === 0 && <Empty title="No files" />}
            {(f[k] ?? []).map((file) => (
              <div key={file.path}>
                <div className="mb-2 flex items-center gap-2 text-[12px]">
                  <span className="font-mono text-fg">{file.path}</span>
                  <span className="text-dim">{num(file.lines)} lines</span>
                  <CopyButton value={file.content} label="Copy file" />
                </div>
                <Code code={file.content ?? ""} lang={file.language ?? lang} />
              </div>
            ))}
          </Tabs.Content>
        ))}
      </Tabs.Root>
    </Card>
  );
}

export default function TaskDetail({ id }: { id: string }) {
  const q = useRunQuery<TD>("task", `/tasks/${encodeURIComponent(id)}`);
  const { run } = useRun();
  const d = q.data;
  const certRows = useMemo(() => (d?.certificate ? flatten(d.certificate) : []), [d?.certificate]);
  if (q.error) return <ErrorBox error={q.error} />;
  if (!d) return <div className="space-y-4"><Skeleton className="h-24" /><div className="grid gap-5 xl:grid-cols-[1fr_400px]"><Skeleton className="h-[600px]" /><Skeleton className="h-[600px]" /></div></div>;
  const t = d.task ?? {};
  const row = d.row ?? ({} as NonNullable<TD["row"]>);
  const val = d.validation;
  const amp = d.amplification;
  const checks = d.checks ?? [];
  const passed = checks.filter((c) => c.state === "pass").length;
  const graded = checks.filter((c) => c.state !== "na").length;
  const f2p = (d.tests ?? []).filter((x) => x.role === "fail_to_pass");
  const p2p = (d.tests ?? []).filter((x) => x.role === "pass_to_pass");
  const tier = row.tier ?? (row.origin === "variant" ? "variant" : null);
  const fam = d.family;
  const variation = d.variation as Dict | null | undefined;
  const bug = d.bug as Dict | null | undefined;

  return (
    <div className="space-y-5">
      <div data-tour="task-header">
        <button type="button" onClick={() => (history.length > 1 ? history.back() : navigate("/tasks"))} className="mb-3 inline-flex items-center gap-1.5 text-[12.5px] text-muted hover:text-fg"><ArrowLeft size={14} /> Back</button>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={row.valid ? "ok" : "bad"} dot={row.valid ? "#46f2a0" : "#ff4d57"}>{row.valid ? "certified valid" : d.status ?? "rejected"}</Badge>
              {row.kind && <Badge>{row.kind}</Badge>}
              {row.difficulty && <Badge dot={DIFF_COLOR[row.difficulty] ?? "#2b5266"}>{row.difficulty}</Badge>}
              {tier && <Badge dot={tierColor(tier)}>{tier} tier</Badge>}
              {row.generator && <Badge tone="violet">{row.generator}</Badge>}
              {row.language && <Badge>{row.language}</Badge>}
              {row.contaminated && <Badge tone="bad">near-duplicate of a public benchmark</Badge>}
            </div>
            <div className="hud-label mt-4 flex items-center gap-2 text-arc"><span aria-hidden className="inline-block h-px w-7 bg-arc/70" />Task dossier</div>
            <h1 className="mt-2 max-w-4xl font-display text-[clamp(24px,2.8vw,38px)] font-extrabold uppercase leading-[1] tracking-[-0.02em]">{t.title ?? id}</h1>
            <p className="mt-2.5 max-w-3xl text-[15px] font-medium leading-snug text-fg/90">One coding challenge with everything needed to trust it: the prompt, the reference fix, the hidden tests and the proof that they agree.</p>
            <div className="mt-1.5 flex items-center gap-1.5 font-mono text-[12px] text-dim">{id}<CopyButton value={id} label="Copy task id" />
              {graded > 0 && passed === graded && <Sticker tone="gold" rotate={-4} className="ml-4">{passed}/{graded} checks passed</Sticker>}
            </div>
          </div>
          <div className="w-full max-w-[420px]">
            <div className="hud-label mb-1.5 text-dim">Expert review</div>
            <ReviewActions taskId={id} current={d.review?.latest?.decision ?? null} withNote={false} />
          </div>
        </div>
      </div>

      {d.rejection && (
        <div className="rounded-[3px] border border-bad/30 bg-bad/[0.06] px-4 py-3 text-[13px] text-bad">
          Rejected at <b>{String((d.rejection as Dict).stage ?? "proof gate")}</b>: {String((d.rejection as Dict).reason ?? (val?.reasons ?? []).join("; ") ?? "")}
        </div>
      )}

      {run && row.valid && <ProofReplay runId={run} taskId={id} />}

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_400px]">
        <div className="min-w-0 space-y-5">
          <Card>
            <CardHeader icon={<ScrollText size={16} />} title="Task prompt" subtitle="exactly what the solver sees" right={<CopyButton value={t.prompt} label="Copy prompt" />} />
            <div className="prose-fb max-h-[440px] overflow-auto px-5 pb-5">
              {t.prompt ? <Markdown remarkPlugins={[remarkGfm]}>{String(t.prompt)}</Markdown> : <Empty title="No prompt recorded" />}
            </div>
          </Card>
          <Traceability d={d} />
          <CodeTabs d={d} />
        </div>

        <div className="space-y-5">
          <Card glow={row.valid} data-tour="proof">
            <CardHeader icon={<ShieldCheck size={16} />} title="Proof gate" subtitle="every check this task passed to be exported" right={graded ? <Badge tone={passed === graded ? "ok" : "warn"}>{passed}/{graded}</Badge> : null} />
            <ul className="space-y-0.5 px-3 pb-4">
              {checks.length === 0 && <Empty title="No checks recorded" />}
              {checks.map((c, i) => (
                <motion.li key={c.key} initial={{ opacity: 0, x: -6 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: i * 0.04 }} className="flex items-start gap-2.5 rounded-[3px] px-2 py-1.5 hover:bg-arc/[0.02]">
                  <StateIcon state={c.state} />
                  <div className="min-w-0">
                    <div className="text-[12.5px] text-fg">{c.label ?? c.key}</div>
                    {c.detail && <div className="text-[11.5px] leading-snug text-dim">{c.detail}</div>}
                  </div>
                </motion.li>
              ))}
            </ul>
          </Card>

          <Card>
            <CardHeader icon={<Sparkles size={16} />} title="Test strength" subtitle="mutants of the reference killed by the hidden tests" />
            <div className="flex items-center gap-5 px-5 pb-5">
              <Ring value={amp?.after ?? val?.mutation_score} label="mutation" />
              <div className="min-w-0 flex-1 space-y-2 text-[12.5px]">
                <div className="text-muted">{num(val?.mutants_killed)} / {num(val?.mutants_total)} mutants killed</div>
                {amp ? (
                  <div className="rounded-[3px] border border-warn/25 bg-warn/[0.05] p-2.5">
                    <div className="flex items-center gap-2 font-medium text-warn">Amplified <span className="font-mono">{pct(amp.before)}</span><ArrowRight size={13} /><span className="font-mono">{pct(amp.after)}</span></div>
                    <div className="mt-0.5 text-[11.5px] text-dim">+{num(amp.added_tests)} generated tests{amp.file ? ` in ${amp.file}` : ""}</div>
                  </div>
                ) : (
                  <div className="text-[11.5px] text-dim">No amplification needed or recorded.</div>
                )}
                <div className="flex gap-2"><Badge tone="ember">{f2p.length} F2P</Badge><Badge tone="info">{p2p.length} P2P</Badge></div>
              </div>
            </div>
          </Card>

          <Card>
            <CardHeader icon={<FlaskConical size={16} />} title="Calibration ladder" subtitle="who solved it (controls: null, reference)" right={isNum(d.irt_b) ? <Tip content={`IRT difficulty (logits). Source: ${d.irt_source ?? "?"}`}><span><Badge tone="violet">b = {d.irt_b.toFixed(2)}</Badge></span></Tip> : null} />
            <ul className="space-y-1.5 px-5 pb-4">
              {(d.attempts ?? []).length === 0 && <Empty title="Not calibrated" />}
              {(d.attempts ?? []).map((a, i) => (
                <li key={`${a.solver}-${i}`} className="flex items-center gap-3 text-[12.5px]">
                  <StateIcon state={a.passed ? "pass" : "fail"} />
                  <span className="min-w-0 flex-1 truncate font-mono text-fg">{a.solver}</span>
                  {a.error && <Tip content={a.error}><span className="text-[11px] text-bad">error</span></Tip>}
                  <span className="font-mono text-[11px] text-dim">{dur(a.duration_s)}</span>
                </li>
              ))}
            </ul>
            {d.pass_at_k && Object.keys(d.pass_at_k).length > 0 && (
              <div className="border-t border-line px-5 py-3">
                <div className="mb-1.5 text-[11px] uppercase tracking-wider text-dim">pass@k</div>
                {Object.entries(d.pass_at_k).map(([s, ks]) => (
                  <div key={s} className="flex items-center justify-between gap-2 py-0.5 text-[12px]">
                    <span className="font-mono text-muted">{s}</span>
                    <span className="font-mono text-fg">{Object.entries(ks ?? {}).map(([k, v]) => `@${k} ${pct(v)}`).join("  ")}</span>
                  </div>
                ))}
              </div>
            )}
            <div className="border-t border-line px-5 py-3">
              <dl>
                <KV k="pass rate" v={pct(d.calibration?.pass_rate)} />
                <KV k="near-duplicate score" v={isNum(d.contamination?.score) ? d.contamination!.score!.toFixed(3) : "–"} />
              </dl>
            </div>
          </Card>

          <Card>
            <CardHeader icon={<Fingerprint size={16} />} title="Validity certificate" subtitle="hashes + verdicts recorded by the proof gate" />
            <div className="px-5 pb-4">
              {certRows.length === 0 ? (
                <Empty title="No certificate in this run" hint="Runs made with the fallback validator do not record certificate hashes." />
              ) : (
                <dl>
                  {certRows.map(([k, v]) => {
                    const s = typeof v === "string" ? v : JSON.stringify(v);
                    const isHash = typeof v === "string" && /^[0-9a-f]{32,}$/i.test(v);
                    return (
                      <div key={k} className="flex items-center justify-between gap-3 border-b border-line py-1.5 last:border-0">
                        <dt className="shrink-0 text-[11.5px] text-muted">{k}</dt>
                        <dd className="flex min-w-0 items-center gap-1">
                          <span className={cn("truncate font-mono text-[11px]", v === true ? "text-ok" : v === false ? "text-bad" : "text-fg/90")}>{isHash ? `${s.slice(0, 16)}…` : s}</span>
                          {isHash && <CopyButton value={s} label={`Copy ${k}`} />}
                        </dd>
                      </div>
                    );
                  })}
                </dl>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader icon={<GitBranch size={16} />} title="Family" subtitle={fam?.family_id ? <>family <span className="font-mono">{fam.family_id}</span> · {num(fam.size)} tasks</> : "no family"} right={fam?.family_id ? <button type="button" onClick={() => navigate(`/families?f=${encodeURIComponent(fam.family_id!)}`)} className="text-[12px] text-ember-2 hover:underline">tree →</button> : null} />
            <div className="space-y-3 px-5 pb-4 text-[12.5px]">
              {variation && (
                <dl>
                  <KV k="variator" v={String(variation.variator ?? row.variator ?? "–")} />
                  <KV k="tier" v={String(variation.tier ?? tier ?? "–")} />
                  <KV k="distance from parent" v={isNum(variation.distance) ? (variation.distance as number).toFixed(3) : isNum(row.distance) ? row.distance.toFixed(3) : "–"} />
                </dl>
              )}
              {bug && (
                <dl>
                  <KV k="injected bug" v={String(bug.tag ?? bug.operator ?? "–")} />
                  {bug.description ? <KV k="what changed" v={String(bug.description)} /> : null}
                  {bug.file ? <KV k="where" v={`${bug.file}${bug.lineno ? `:${bug.lineno}` : ""}`} mono /> : null}
                </dl>
              )}
              {[...(fam?.ancestors ?? []).map((a) => ["parent", a] as const), ...(fam?.children ?? []).map((c) => ["child", c] as const), ...(fam?.siblings ?? []).map((s) => ["sibling", s] as const)].slice(0, 12).map(([rel, r]) => (
                <button key={`${rel}-${r.id}`} type="button" onClick={() => navigate(link(r.id))} className="flex w-full items-center gap-2 rounded-[3px] border border-line px-2.5 py-1.5 text-left hover:border-line-strong hover:bg-arc/[0.02]">
                  <span className="w-14 shrink-0 text-[10.5px] uppercase tracking-wider text-dim">{rel}</span>
                  <span className="size-1.5 shrink-0 rounded-full" style={{ background: tierColor(r.tier ?? (r.origin === "variant" ? "variant" : "root")) }} />
                  <span className="min-w-0 flex-1 truncate text-fg/90">{r.title ?? r.id}</span>
                  <span className="font-mono text-[10.5px] text-dim">{r.id.slice(-10)}</span>
                </button>
              ))}
              {(d.neighbors ?? []).filter((n) => !n.family).length > 0 && (
                <div>
                  <div className="mb-1 mt-2 text-[11px] uppercase tracking-wider text-dim">nearest other tasks (Jaccard)</div>
                  {(d.neighbors ?? []).filter((n) => !n.family).slice(0, 4).map((n) => (
                    <button key={n.id} type="button" onClick={() => navigate(link(n.id))} className="flex w-full items-center gap-2 py-1 text-left hover:text-fg">
                      <Meter value={n.similarity} className="w-12" color="#7fdcff" label="similarity" />
                      <span className="min-w-0 flex-1 truncate text-muted">{n.title ?? n.id}</span>
                      <span className="font-mono text-[10.5px] text-dim">{num(n.similarity, 2)}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader icon={<ListChecks size={16} />} title="Provenance" />
            <dl className="px-5 pb-4">
              <KV k="generator" v={String((t.source as Dict | undefined)?.generator ?? row.generator ?? "–")} />
              <KV k="seed" v={String((t.source as Dict | undefined)?.seed ?? "–")} mono />
              {row.repo && <KV k="repo" v={row.repo} mono />}
              <KV k="licence" v={row.license ?? "–"} />
              <KV k="test command" v={(d.test_command ?? []).join(" ") || "–"} mono />
              {d.review?.latest && <KV k="last review" v={`${d.review.latest.decision} · ${when(d.review.latest.ts ?? d.review.latest.at)}`} />}
            </dl>
          </Card>
        </div>
      </div>
    </div>
  );
}
