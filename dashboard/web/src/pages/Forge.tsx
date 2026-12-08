// LIVE FORGE: press FORGE, the real pipeline runs on this machine, every task's proof result streams in.
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Flame, Loader2, Square } from "lucide-react";
import { ApiError } from "../lib/api";
import { cn, dur, shortHash } from "../lib/format";
import { navigate } from "../lib/router";
import { cancelJob, liveOptions, liveStatus, startJob, useJobStream } from "../lib/sse";
import { RecordedNote } from "../components/live/RecordedNote";
import { useRun } from "../lib/run";
import { Button, CopyButton, PageHeader } from "../components/ui";
import { ArcReactor, HudChip, HudPanel, HudRule, ScanLine, Sticker, animate, useAnime } from "../components/hud";
import { Counter, LogConsole } from "../components/live/bits";
import { PipelineTrack } from "../components/live/PipelineTrack";
import { TaskBins } from "../components/live/TaskBins";
import { foldForge, STAGES, type ForgeView } from "../components/live/forgeModel";

interface Options { forge: { generators: string[]; max_tasks: number; max_variants: number; default_seed: number; default_tasks: number; enabled: boolean } }

const GEN_LABEL: Record<string, string> = { repo_feature: "Codebase features", synthetic: "Bug fixes", spec: "Spec features" };
const GEN_HINT: Record<string, string> = {
  repo_feature: "Feature tasks minted from the bundled shop and library apps (e.g. add discount codes)",
  synthetic: "Realistic bugs injected into a seed library, each caught by its tests",
  spec: "Implement a function from its written specification",
};

function ForgeButton({ running, disabled, onClick }: { running: boolean; disabled: boolean; onClick: () => void }) {
  const ref = useRef<HTMLButtonElement>(null);
  useAnime(ref, (el) => (running ? undefined : animate(el, { boxShadow: ["0 0 0 0 rgb(245 184 61 / 0.0)", "0 0 46px 6px rgb(245 184 61 / 0.45)", "0 0 0 0 rgb(245 184 61 / 0.0)"], duration: 2400, loop: true, ease: "inOutSine" })), [running]);
  return (
    <button
      ref={ref}
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-busy={running}
      className={cn(
        "hud-btn-clip group relative flex h-24 w-full items-center justify-center gap-3 overflow-hidden font-display text-[34px] font-extrabold uppercase tracking-[0.04em] transition-[filter,transform] focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-arc disabled:cursor-not-allowed",
        running ? "bg-[rgb(245_184_61/0.12)] text-gold" : "bg-gradient-to-b from-ember-2 to-ember text-[#1a1203] hover:brightness-110 active:scale-[0.99] disabled:opacity-50",
      )}
    >
      {running ? <Loader2 aria-hidden className="size-8 animate-spin motion-reduce:animate-none" /> : <Flame aria-hidden className="size-8" />}
      {running ? "Forging…" : "Forge"}
    </button>
  );
}

function Field({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) {
  return (
    <label className="block">
      <span className="hud-label text-muted">{label}</span>
      <div className="mt-1.5">{children}</div>
      {hint && <span className="mt-1 block text-[11.5px] text-dim">{hint}</span>}
    </label>
  );
}

const inputCls = "h-10 w-full border border-line-strong bg-black/30 px-3 font-mono text-[14px] text-fg outline-none transition-colors focus:border-arc focus-visible:ring-1 focus-visible:ring-arc disabled:opacity-60";

export default function Forge() {
  const qc = useQueryClient();
  const { setRun } = useRun();
  const opts = useQuery({ queryKey: ["live-options"], queryFn: () => liveOptions<Options>(), staleTime: Infinity });
  const status = useQuery({ queryKey: ["live-status"], queryFn: liveStatus, staleTime: 0 });
  const [jobId, setJobId] = useState<string | null>(null);
  const [seed, setSeed] = useState<string>("7");
  const [nTasks, setNTasks] = useState(8);
  const [variants, setVariants] = useState(1);
  const [gens, setGens] = useState<string[]>(["repo_feature", "synthetic", "spec"]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // re-attach to a forge that is running (or the last one) after a reload
  useEffect(() => {
    if (!jobId && status.data?.forge.job) setJobId(status.data.forge.job.id);
  }, [status.data, jobId]);

  const { events, end, error: streamErr } = useJobStream(jobId);
  const view = useMemo(() => foldForge(events), [events]);
  const running = !!jobId && !end && !streamErr;
  const f = opts.data?.forge;

  useEffect(() => {
    if (end?.state === "completed") qc.invalidateQueries({ queryKey: ["runs"] });
  }, [end, qc]);

  const forge = async () => {
    setErr(null);
    setBusy(true);
    try {
      const s = seed.trim() === "" ? undefined : Number(seed);
      if (s !== undefined && (!Number.isInteger(s) || s < 0 || s > 2147483647)) throw new Error("Seed must be a whole number between 0 and 2147483647.");
      const job = await startJob("forge", { seed: s, n_tasks: nTasks, generators: gens, variants });
      setJobId(job.id);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const cancel = async () => {
    if (!jobId) return;
    try {
      await cancelJob(jobId);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };
  const open = () => {
    const id = view.end?.runId;
    if (!id) return;
    setRun(id);
    navigate(`/?run=${encodeURIComponent(id)}`);
  };
  const toggleGen = (g: string) => setGens((cur) => (cur.includes(g) ? (cur.length > 1 ? cur.filter((x) => x !== g) : cur) : [...cur, g]));

  const endTone = view.end?.state === "completed" ? "gold" : view.end?.state === "cancelled" ? "arc" : "red";
  return (
    <div>
      <PageHeader
        eyebrow="Live forge"
        title={<>Forge a dataset. <span className="text-gold">Live.</span></>}
        subtitle="Press FORGE and the real pipeline runs on this machine: tasks are generated, every one must pass the proof gate, survivors get variants and a difficulty grade."
        right={<div className="flex flex-wrap gap-2"><HudChip tone="ok">Offline</HudChip><HudChip tone="gold">Real components only</HudChip></div>}
      >
        Same code as <code className="text-arc-soft">forgebench run --profile demo --strict</code>; the finished run joins the run switcher.
      </PageHeader>
      <RecordedNote what="FORGE" />

      <div className="grid gap-4 lg:grid-cols-12">
        <HudPanel className="lg:col-span-4" kicker="01 · Settings" title="What to forge" tone="gold">
          <div className="space-y-4">
            <fieldset disabled={running}>
              <legend className="hud-label text-muted">Generators</legend>
              <div className="mt-1.5 grid gap-1.5" role="group">
                {(f?.generators ?? ["repo_feature", "synthetic", "spec"]).map((g) => {
                  const on = gens.includes(g);
                  return (
                    <button key={g} type="button" aria-pressed={on} onClick={() => toggleGen(g)} title={GEN_HINT[g]}
                      className={cn("flex items-center justify-between border px-3 py-2 text-left text-[13px] transition-colors focus-visible:outline-1 focus-visible:outline-arc", on ? "border-arc/70 bg-[rgb(59_232_255/0.08)] text-fg" : "border-line text-muted hover:border-line-strong")}>
                      <span><span className="font-medium">{GEN_LABEL[g] ?? g}</span><span className="ml-2 font-mono text-[11px] text-dim">{g}</span></span>
                      <span aria-hidden className={cn("size-2.5 border", on ? "border-arc bg-arc" : "border-line-strong")} />
                    </button>
                  );
                })}
              </div>
            </fieldset>
            <Field label={`Base tasks: ${nTasks}`} hint={`1 to ${f?.max_tasks ?? 12}; a run of 8 takes about a minute.`}>
              <input type="range" min={1} max={f?.max_tasks ?? 12} value={nTasks} disabled={running} onChange={(e) => setNTasks(Number(e.target.value))} className="w-full accent-[var(--gold)]" aria-label="Base tasks" />
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Seed" hint="Same seed, same tasks.">
                <input className={inputCls} inputMode="numeric" value={seed} disabled={running} onChange={(e) => setSeed(e.target.value.replace(/[^0-9]/g, "").slice(0, 10))} aria-label="Seed" />
              </Field>
              <Field label="Variants per task">
                <select className={inputCls} value={variants} disabled={running} onChange={(e) => setVariants(Number(e.target.value))} aria-label="Variants per task">
                  {Array.from({ length: (f?.max_variants ?? 2) + 1 }, (_, i) => <option key={i} value={i}>{i}</option>)}
                </select>
              </Field>
            </div>
            {f && !f.enabled ? (
              <div role="alert" className="text-[13px] text-warn">Live forge is switched off on this server (no live runs folder).</div>
            ) : (
              <ForgeButton running={running} disabled={busy || running || (!!f && !f.enabled)} onClick={forge} />
            )}
            {running && (
              <Button variant="outline" className="w-full" onClick={cancel}><Square aria-hidden className="size-3.5" /> Cancel this forge</Button>
            )}
            {(err || streamErr) && <div role="alert" className="text-[13px] text-bad">{err || streamErr}</div>}
          </div>
        </HudPanel>

        <HudPanel className="relative overflow-hidden lg:col-span-8" kicker="02 · Pipeline" title={view.runId ? view.runId : "Ready"} right={running ? <HudChip tone="gold" pulse>Live</HudChip> : view.end ? <HudChip tone={view.end.state === "completed" ? "ok" : "red"}>{view.end.state}</HudChip> : <HudChip tone="muted">Idle</HudChip>}>
          {running && <ScanLine duration={3200} repeatEvery={900} />}
          <PipelineTrack view={view} />
          <div className="mt-6 grid grid-cols-3 gap-4 sm:grid-cols-6" aria-live="off">
            <Counter label="Generated" value={view.counts.generated} hint="Candidate tasks written by the generators" />
            <Counter label="Proven" value={view.counts.proven} tone="ok" hint="Passed every proof check" />
            <Counter label="Rejected" value={view.counts.rejected} tone="bad" hint="Thrown out by the gate or the solver controls" />
            <Counter label="Variants" value={view.counts.variants} tone="gold" hint="Variants made from proven tasks" />
            <Counter label="Hardened" value={view.counts.hardened} hint="Weak hidden tests strengthened by amplification" />
            <Counter label="Calibrated" value={view.counts.calibrated} hint="Graded by the solver ladder" />
          </div>
          <div className="mt-3 font-mono text-[12px] text-dim tnum">{jobId ? `elapsed ${dur(view.end?.duration ?? view.elapsed)}` : "Press FORGE to start."}</div>
          <NowReadout view={view} running={running} />
        </HudPanel>

        {view.end && (
          <FinishPanel tone={endTone} end={view.end} onOpen={open} />
        )}

        <div className="lg:col-span-12">
          <HudRule label="03 · Every task, as the gate decides" className="mb-3" />
          <TaskBins chips={view.chips} />
        </div>

        <HudPanel className="lg:col-span-12" kicker="04 · Live log" title="pipeline.log" animateIn={false}>
          <LogConsole lines={view.logs} emptyHint={jobId ? "Waiting for the first log line…" : "The run's log streams here."} />
        </HudPanel>
      </div>
    </div>
  );
}

function FinishPanel({ tone, end, onOpen }: { tone: "gold" | "arc" | "red"; end: NonNullable<ReturnType<typeof foldForge>["end"]>; onOpen: () => void }) {
  const ok = end.state === "completed";
  return (
    <HudPanel className="relative lg:col-span-12" tone={tone} glow={ok} kicker="Run finished" title={ok ? "Dataset forged and sealed" : end.state === "cancelled" ? "Forge cancelled" : "Forge failed"}
      right={ok ? <Sticker tone="gold" rotate={4}>Sealed · SHA-256</Sticker> : undefined}>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0 space-y-1.5">
          {ok ? (
            <>
              <div className="text-[14px] text-fg/90">
                {end.counts.exported ?? 0} tasks exported in {dur(end.duration)}. Its fingerprint below is what <code className="text-arc-soft">forgebench verify-repro</code> compares between two runs of the same seed.
              </div>
              <div className="flex flex-wrap items-center gap-2 font-mono text-[13px] text-gold">
                <span className="hud-label text-muted">tasks.jsonl sha256</span>
                <span className="break-all" title={end.sha ?? ""}>{end.sha ?? "n/a"}</span>
                {end.sha && <CopyButton value={end.sha} label="Copy SHA" />}
              </div>
              <div className="font-mono text-[11.5px] text-dim">run {end.runId} · {shortHash(end.sha, 12)}</div>
              {end.identicalTo.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 text-[13px] text-ok">
                  <span className="hud-chip !text-ok">Repeatable</span>
                  Byte-identical to {end.identicalTo.map((r, i) => <span key={r}>{i ? ", " : ""}<code className="text-fg">{r}</code></span>)}: same seed, same dataset.
                </div>
              )}
            </>
          ) : (
            <div className="text-[13px] text-muted">
              {end.state === "cancelled" ? "The partial run folder was removed." : (end.errors[0] ?? "See the log below for the reason.")}
            </div>
          )}
        </div>
        {ok && end.runId && (
          <Button variant="primary" onClick={onOpen}>Open this run <ArrowRight aria-hidden className="size-4" /></Button>
        )}
      </div>
    </HudPanel>
  );
}

/** Arc reactor with the share of decided tasks that passed, plus what the factory is doing right now. */
function NowReadout({ view, running }: { view: ForgeView; running: boolean }) {
  const decided = view.counts.proven + view.counts.rejected;
  const share = decided ? view.counts.proven / decided : null;
  const stage = STAGES.find((s) => s.key === view.current);
  return (
    <div className="mt-5 flex flex-wrap items-center gap-6 border-t border-line pt-5">
      <ArcReactor size={168} value={share ?? 0} tone="arc" label={share == null ? "No decisions yet" : `${Math.round(share * 100)} % of decided tasks proven`}>
        <div className="font-mono text-[30px] font-bold leading-none text-fg tnum">{share == null ? "–" : `${Math.round(share * 100)}%`}</div>
        <div className="hud-label mt-1 text-[10px] text-muted">proven</div>
      </ArcReactor>
      <div className="min-w-0 flex-1 space-y-2" aria-live="polite">
        <div className="hud-label text-arc">{running ? "Now" : view.end ? "Finished" : "Standing by"}</div>
        <div className="font-display text-[22px] font-bold uppercase leading-tight text-fg">
          {running ? (stage ? stage.label : "Starting the pipeline…") : view.end ? (view.end.state === "completed" ? "Run sealed" : `Run ${view.end.state}`) : "Press FORGE"}
        </div>
        <div className="text-[13px] leading-snug text-muted">
          {running && stage ? stage.hint : `${decided} task${decided === 1 ? "" : "s"} decided by the proof gate so far: ${view.counts.proven} proven, ${view.counts.rejected} rejected.`}
        </div>
        {view.last && (
          <div className={cn("truncate border-l-2 pl-2 text-[12.5px]", view.last.ok ? "border-ok text-ok" : "border-bad text-bad")} title={view.last.reason}>
            Last decision: {view.last.ok ? "PROVEN" : "REJECTED"} · <span className="text-fg/85">{view.last.title}</span>
            {!view.last.ok && view.last.reason ? <span className="text-bad/80"> · {view.last.reason}</span> : null}
          </div>
        )}
      </div>
    </div>
  );
}
