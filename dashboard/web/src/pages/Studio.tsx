// TASK STUDIO: mint ONE task on demand (seed library or your own codebase) and watch the proof gate decide.
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { FolderGit2, Library, Loader2, Wand2 } from "lucide-react";
import { cn } from "../lib/format";
import { isRecorded, liveOptions, startJob, useJobStream, type LiveEvent } from "../lib/sse";
import { RecordedNote } from "../components/live/RecordedNote";
import { PageHeader } from "../components/ui";
import { HudChip, HudPanel, HudRule, Sticker } from "../components/hud";
import { PhaseRow, type PhaseState } from "../components/live/bits";
import { MintedTask, VariantRow, type Proof, type TaskCard } from "../components/live/MintedTask";

interface Domain { id: string; label: string; language: string; functions?: number; max_bugs?: number; repo?: string }
interface Variator { id: string; tier: string | null; label: string; hint: string }
interface StudioOptions {
  studio: {
    generators: { id: string; kind: string }[]; kinds: string[]; domains: Record<string, Domain[]>; variators: Variator[];
    max_variants: number; max_bugs: number; byo_generators: string[]; notes: Record<string, string>;
  };
}

const GEN_INFO: Record<string, { label: string; hint: string }> = {
  synthetic: { label: "Bug in a seed module", hint: "Injects a realistic bug the module's own tests catch" },
  repo_bug: { label: "Bug in a codebase", hint: "Injects a bug into a whole repository, verified by its test suite" },
  spec: { label: "Function from a spec", hint: "Remove a function, keep its spec: implement it" },
  repo_feature: { label: "Feature in a codebase", hint: "A product feature (e.g. discount codes) with acceptance criteria" },
};
const KIND_LABEL: Record<string, string> = { bug_fix: "Bug fix", feature: "Feature" };
const TIER_COLOR: Record<string, string> = { surface: "text-arc", structural: "text-gold", semantic: "text-violet" };
const inputCls = "h-10 w-full border border-line-strong bg-black/30 px-3 text-[13.5px] text-fg outline-none transition-colors focus:border-arc focus-visible:ring-1 focus-visible:ring-arc disabled:opacity-60";

interface StudioView {
  phases: Record<string, { state: PhaseState; label?: string; seconds?: number; count?: number }>;
  task: TaskCard | null; proof: Proof | null;
  variants: { task: TaskCard; proof: Proof | null }[];
  end: LiveEvent | null;
}

export function foldStudio(events: LiveEvent[]): StudioView {
  const v: StudioView = { phases: {}, task: null, proof: null, variants: [], end: null };
  for (const ev of events) {
    if (ev.type === "phase") {
      const k = String(ev.name);
      v.phases[k] = ev.status === "running"
        ? { state: "running", label: ev.label as string }
        : { ...v.phases[k], state: ev.ok === false ? "fail" : "ok", seconds: ev.seconds as number, count: ev.count as number | undefined };
    } else if (ev.type === "task") v.task = ev.task as TaskCard;
    else if (ev.type === "proof") v.proof = ev as unknown as Proof;
    else if (ev.type === "variant") v.variants.push({ task: ev.task as TaskCard, proof: null });
    else if (ev.type === "variant_proof") {
      const row = v.variants.find((x) => x.task.task_id === ev.task_id);
      if (row) row.proof = ev as unknown as Proof;
    } else if (ev.type === "end") v.end = ev;
  }
  return v;
}

function Seg<T extends string>({ value, options, onChange, label, disabled }: { value: T; options: { id: T; label: string; icon?: React.ReactNode }[]; onChange: (v: T) => void; label: string; disabled?: boolean }) {
  return (
    <div role="radiogroup" aria-label={label} className="grid auto-cols-fr grid-flow-col gap-1">
      {options.map((o) => (
        <button key={o.id} type="button" role="radio" aria-checked={value === o.id} disabled={disabled} onClick={() => onChange(o.id)}
          className={cn("flex h-9 items-center justify-center gap-1.5 border px-2 font-hud text-[13px] font-bold uppercase tracking-[0.08em] transition-colors focus-visible:outline-1 focus-visible:outline-arc disabled:opacity-60",
            value === o.id ? "border-gold/80 bg-[rgb(245_184_61/0.1)] text-gold" : "border-line text-muted hover:border-line-strong hover:text-fg")}>
          {o.icon}{o.label}
        </button>
      ))}
    </div>
  );
}

function Field({ label, children, hint, htmlFor }: { label: string; children: React.ReactNode; hint?: React.ReactNode; htmlFor?: string }) {
  return (
    <div>
      <label htmlFor={htmlFor} className="hud-label text-muted">{label}</label>
      <div className="mt-1.5">{children}</div>
      {hint && <div className="mt-1 text-[11.5px] leading-snug text-dim">{hint}</div>}
    </div>
  );
}

export default function Studio() {
  const opts = useQuery({ queryKey: ["live-options"], queryFn: () => liveOptions<StudioOptions>(), staleTime: Infinity });
  const o = opts.data?.studio;
  const [mode, setMode] = useState<"library" | "byo">("library");
  const [kind, setKind] = useState("bug_fix");
  const [generator, setGenerator] = useState("synthetic");
  const [domain, setDomain] = useState<string>("");
  const [nBugs, setNBugs] = useState(1);
  const [seed, setSeed] = useState("7");
  const [variants, setVariants] = useState(1);
  const [variators, setVariators] = useState<string[]>([]);
  const [repoPath, setRepoPath] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const gens = useMemo(() => {
    const all = o?.generators ?? [];
    if (mode === "byo") return (o?.byo_generators ?? []).map((id) => all.find((g) => g.id === id)).filter((g): g is { id: string; kind: string } => !!g);
    return all.filter((g) => g.kind === kind);
  }, [o, kind, mode]);
  useEffect(() => {
    if (gens.length && !gens.some((g) => g.id === generator)) setGenerator(gens[0].id);
  }, [gens, generator]);
  const domains = o?.domains[generator] ?? [];
  useEffect(() => {
    if (domains.length && !domains.some((d) => d.id === domain)) setDomain(domains.find((d) => d.id === "python:pagination" || d.id === "discount_codes")?.id ?? domains[0].id);
  }, [domains, domain]);
  const dom = domains.find((d) => d.id === domain);
  const maxBugs = generator === "synthetic" ? dom?.max_bugs ?? 1 : 1;
  useEffect(() => {
    if (nBugs > maxBugs) setNBugs(maxBugs);
  }, [maxBugs, nBugs]);

  const { events, end, error: streamErr } = useJobStream(jobId);
  const v = useMemo(() => foldStudio(events), [events]);
  const running = !!jobId && !end && !streamErr;

  const mint = async () => {
    setErr(null);
    const s = Number(seed || "0");
    if (!Number.isInteger(s) || s < 0 || s > 2147483647) {
      setErr("Seed must be a whole number between 0 and 2147483647.");
      return;
    }
    if (mode === "byo" && !repoPath.trim() && !isRecorded()) {
      setErr("Enter the absolute path of a local Python project that has pytest tests.");
      return;
    }
    setBusy(true);
    try {
      const body = mode === "byo"
        ? { generator, repo_path: repoPath.trim(), seed: s, variants, variators }
        : { generator, domain: domain || undefined, n_bugs: nBugs, seed: s, variants, variators };
      const job = await startJob("studio", body);
      setJobId(job.id);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const toggleVariator = (id: string) => setVariators((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]));
  const ph = (k: string): PhaseState => v.phases[k]?.state ?? "idle";
  const failed = v.end && v.end.state !== "completed";

  return (
    <div>
      <PageHeader
        eyebrow="Task studio"
        title={<>Mint one task. <span className="text-gold">Watch it get proven.</span></>}
        subtitle="Pick a generator and a domain (or point it at your own Python project); the factory writes the task, runs the full proof gate and shows the evidence."
        right={<HudChip tone="arc">Deterministic per seed</HudChip>}
      />
      <RecordedNote what="Play recorded mint" />
      <div className="grid gap-4 lg:grid-cols-12">
        <HudPanel className="lg:col-span-4" kicker="01 · Recipe" title="What to mint" tone="gold">
          <fieldset disabled={running} className="space-y-4">
            <legend className="sr-only">Task recipe</legend>
            <Seg label="Source" value={mode} onChange={setMode} options={[{ id: "library", label: "Seed library", icon: <Library aria-hidden className="size-3.5" /> }, { id: "byo", label: "Your codebase", icon: <FolderGit2 aria-hidden className="size-3.5" /> }]} />
            {mode === "library" ? (
              <>
                <Field label="Kind of task">
                  <Seg label="Kind of task" value={kind} onChange={setKind} options={(o?.kinds ?? ["bug_fix", "feature"]).map((k) => ({ id: k, label: KIND_LABEL[k] ?? k }))} />
                </Field>
                <Field label="Generator" htmlFor="studio-gen" hint={GEN_INFO[generator]?.hint}>
                  <select id="studio-gen" className={inputCls} value={generator} onChange={(e) => setGenerator(e.target.value)}>
                    {gens.map((g) => <option key={g.id} value={g.id}>{GEN_INFO[g.id]?.label ?? g.id} ({g.id})</option>)}
                  </select>
                </Field>
                <Field label="Domain" htmlFor="studio-domain" hint={o?.notes?.[generator]}>
                  <select id="studio-domain" className={inputCls} value={domain} onChange={(e) => setDomain(e.target.value)}>
                    {domains.map((d) => (
                      <option key={d.id} value={d.id}>{d.label}{d.repo && generator === "repo_feature" ? ` (${d.repo})` : ""}{d.language !== "python" ? ` · ${d.language}` : ""}</option>
                    ))}
                  </select>
                </Field>
                {generator === "synthetic" && (
                  <Field label={`Difficulty: ${nBugs} bug${nBugs > 1 ? "s" : ""} at once`} hint={maxBugs > 1 ? "More simultaneous bugs, in different functions, make the task harder." : "This module has one function to break, so one bug."}>
                    <input type="range" min={1} max={maxBugs} value={nBugs} onChange={(e) => setNBugs(Number(e.target.value))} disabled={maxBugs <= 1} className="w-full accent-[var(--gold)]" aria-label="Number of bugs" />
                  </Field>
                )}
              </>
            ) : (
              <>
                <Field label="Project folder (absolute path)" htmlFor="studio-repo" hint="A local Python project with a pytest suite. No git URLs, nothing leaves this machine.">
                  <input id="studio-repo" className={cn(inputCls, "font-mono text-[12.5px]")} placeholder="D:\code\my-python-project" value={repoPath} onChange={(e) => setRepoPath(e.target.value)} spellCheck={false} autoComplete="off" />
                </Field>
                <Field label="Generator" htmlFor="studio-byo-gen" hint={generator === "repo_feature" ? "Needs a features/ folder with feature packs in your project." : "Works on any project: plants a bug its own tests catch."}>
                  <select id="studio-byo-gen" className={inputCls} value={generator} onChange={(e) => setGenerator(e.target.value)}>
                    {gens.map((g) => <option key={g.id} value={g.id}>{GEN_INFO[g.id]?.label ?? g.id} ({g.id})</option>)}
                  </select>
                </Field>
              </>
            )}
            <div className="grid grid-cols-2 gap-3">
              <Field label="Seed" htmlFor="studio-seed" hint="Same seed, same task.">
                <input id="studio-seed" className={cn(inputCls, "font-mono")} inputMode="numeric" value={seed} onChange={(e) => setSeed(e.target.value.replace(/[^0-9]/g, "").slice(0, 10))} />
              </Field>
              <Field label="Variants" htmlFor="studio-variants">
                <select id="studio-variants" className={inputCls} value={variants} onChange={(e) => setVariants(Number(e.target.value))}>
                  {Array.from({ length: (o?.max_variants ?? 3) + 1 }, (_, i) => <option key={i} value={i}>{i}</option>)}
                </select>
              </Field>
            </div>
            {variants > 0 && (
              <div>
                <div className="hud-label text-muted">Variators <span className="normal-case tracking-normal text-dim">(none picked = engine's choice)</span></div>
                <div className="mt-1.5 flex flex-wrap gap-1.5" role="group" aria-label="Variators">
                  {(o?.variators ?? []).map((vr) => {
                    const on = variators.includes(vr.id);
                    return (
                      <button key={vr.id} type="button" aria-pressed={on} title={`${vr.tier}: ${vr.hint}`} onClick={() => toggleVariator(vr.id)}
                        className={cn("border px-2 py-1 font-mono text-[11px] transition-colors focus-visible:outline-1 focus-visible:outline-arc", on ? "border-arc bg-[rgb(59_232_255/0.1)] text-fg" : "border-line text-muted hover:border-line-strong")}>
                        <span className={TIER_COLOR[vr.tier ?? ""] ?? "text-dim"}>{(vr.tier ?? "?").slice(0, 3)}</span> {vr.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
            <button type="button" onClick={mint} disabled={busy || running || !o}
              className="hud-btn-clip flex h-14 w-full items-center justify-center gap-2 bg-gradient-to-b from-ember-2 to-ember font-display text-[20px] font-extrabold uppercase tracking-[0.04em] text-[#1a1203] transition-[filter] hover:brightness-110 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-arc disabled:cursor-not-allowed disabled:opacity-60">
              {running || busy ? <Loader2 aria-hidden className="size-5 animate-spin motion-reduce:animate-none" /> : <Wand2 aria-hidden className="size-5" />}
              {running ? "Minting…" : isRecorded() ? "Play recorded mint" : "Mint task"}
            </button>
            {(err || streamErr) && <div role="alert" className="text-[13px] text-bad">{err || streamErr}</div>}
          </fieldset>
        </HudPanel>

        <div className="space-y-4 lg:col-span-8">
          <HudPanel kicker="02 · Live" title={jobId ? (running ? "Minting and proving…" : failed ? "No task this time" : "Minted") : "Waiting for a recipe"}
            right={v.proof ? (v.proof.valid ? <Sticker tone="gold" rotate={4}>Proven</Sticker> : <Sticker tone="red" rotate={4}>Rejected</Sticker>) : running ? <HudChip tone="gold" pulse>Live</HudChip> : undefined}>
            <div className="space-y-3" aria-live="polite">
              <PhaseRow n={1} label="Generate" state={ph("generate")} detail={v.phases.generate?.label ?? "The generator writes the task: prompt, starting code, reference solution, hidden tests."} right={v.phases.generate?.seconds != null ? <span className="font-mono text-[11px] text-dim">{v.phases.generate.seconds.toFixed(1)} s</span> : null} />
              <PhaseRow n={2} label="Proof gate" state={ph("validate")} detail={v.phases.validate?.label ?? "Reference passes, starting code fails, not flaky, mutation score, certificate."} right={v.phases.validate?.seconds != null ? <span className="font-mono text-[11px] text-dim">{v.phases.validate.seconds.toFixed(1)} s</span> : null} />
              <PhaseRow n={3} label="Variants" state={variants === 0 ? "skipped" : v.proof && !v.proof.valid ? "skipped" : ph("vary") === "ok" && v.variants.some((x) => !x.proof) ? "running" : ph("vary")} detail={v.phases.vary?.label ?? (variants ? `${variants} variant(s), each re-proven by the same gate.` : "No variants requested.")} />
              {failed && <div role="alert" className="text-[13px] text-bad">{String(v.end?.error ?? "The job did not complete.")}</div>}
            </div>
          </HudPanel>
          {v.task && (
            <HudPanel kicker="03 · The task" title="Result card" tone={v.proof && !v.proof.valid ? "red" : "arc"}>
              <MintedTask task={v.task} proof={v.proof} />
            </HudPanel>
          )}
          {v.variants.length > 0 && (
            <HudPanel kicker="04 · Variants" title={`${v.variants.filter((x) => x.proof?.valid).length}/${v.variants.length} variants proven`}>
              <ul className="space-y-1.5">{v.variants.map((x) => <VariantRow key={x.task.task_id} task={x.task} proof={x.proof} />)}</ul>
            </HudPanel>
          )}
          {!jobId && (
            <div className="border border-dashed border-line p-6 text-[13px] leading-relaxed text-muted">
              <HudRule label="How it works" className="mb-3" />
              The studio uses the same generators, sandbox and proof gate as a full run. A task is only called <span className="text-ok">proven</span> when its reference solution passes every hidden test,
              the untouched starting code fails the FAIL_TO_PASS tests, three reruns agree, and planted bugs (mutants) are caught by the tests.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
