// PROOF REPLAY: re-run one task's validity certificate live (hashes -> starting state fails -> reference passes -> verdict).
// Mount on the task page:  <ProofReplay runId={run} taskId={id} />
import { useMemo, useRef, useState } from "react";
import { Play, RotateCcw, ShieldAlert, ShieldCheck } from "lucide-react";
import { cn, shortHash } from "../../lib/format";
import { isRecorded, startJob, useJobStream, type LiveEvent } from "../../lib/sse";
import { animate, stagger, useAnime } from "../hud";
import { Button } from "../ui";
import { PhaseRow, type PhaseState } from "./bits";
import { RecordedNote, RecordedReplayList } from "./RecordedNote";

interface TestCell { test_id: string; group: string; expected: string; outcome: string; ok: boolean }
interface HashRow { key: string; label: string; certified?: string | null; actual?: string | null; ok: boolean }

export interface ReplayView {
  start: LiveEvent | null;
  hashes: HashRow[];
  phases: Record<string, { state: PhaseState; seconds?: number; label?: string }>;
  tests: Record<string, TestCell[]>;
  verdict: { ok: boolean; problems: string[]; notes: string[]; f2p: number; p2p: number; f2p_failed_before: number; f2p_passed_after: number; p2p_passed_after: number; seconds: number } | null;
  error: string | null;
}

/** Pure fold of replay events (exported for tests). */
export function foldReplay(events: LiveEvent[]): ReplayView {
  const v: ReplayView = { start: null, hashes: [], phases: {}, tests: { original: [], reference: [] }, verdict: null, error: null };
  for (const ev of events) {
    if (ev.type === "start") v.start = ev;
    else if (ev.type === "hash") v.hashes.push(ev as unknown as HashRow);
    else if (ev.type === "phase") {
      const name = String(ev.name);
      const prev = v.phases[name] ?? { state: "idle" as PhaseState };
      v.phases[name] = ev.status === "running"
        ? { ...prev, state: "running", label: ev.label as string }
        : { ...prev, state: ev.ok === false ? "fail" : "ok", seconds: ev.seconds as number | undefined };
    } else if (ev.type === "test") (v.tests[String(ev.phase)] ??= []).push(ev as unknown as TestCell);
    else if (ev.type === "verdict") v.verdict = ev as unknown as ReplayView["verdict"];
    else if (ev.type === "end" && ev.state !== "completed") v.error = String(ev.error ?? `replay ${ev.state}`);
  }
  // a phase whose tests contradict the certificate is shown as failed
  for (const p of ["original", "reference"]) if (v.phases[p]?.state === "ok" && v.tests[p]?.some((t) => !t.ok)) v.phases[p].state = "fail";
  return v;
}

const shortTest = (id: string) => id.split("::").pop() ?? id;

function TestGrid({ cells, phase }: { cells: TestCell[]; phase: string }) {
  const ref = useRef<HTMLUListElement>(null);
  useAnime(ref, (el) => animate(el.querySelectorAll("li"), { scale: [0.3, 1], opacity: [0, 1], duration: 420, delay: stagger(45), ease: "outBack(2)" }), [cells.length]);
  if (!cells.length) return null;
  return (
    <ul ref={ref} className="mt-2 grid grid-cols-[repeat(auto-fill,minmax(210px,1fr))] gap-1.5" aria-label={`${phase} test results`}>
      {cells.map((c) => {
        const passed = c.outcome === "passed";
        return (
          <li
            key={c.test_id}
            title={`${c.test_id}\n${c.group}: expected ${c.expected}, got ${c.outcome}`}
            className={cn("flex min-w-0 items-center gap-1.5 border px-2 py-1 font-mono text-[10.5px]",
              !c.ok ? "border-bad bg-[rgb(255_77_87/0.18)] text-bad" : passed ? "border-ok/50 bg-[rgb(70_242_160/0.08)] text-ok" : "border-red/50 bg-[rgb(232_55_63/0.10)] text-[#ff8a90]")}
          >
            <span aria-hidden className={cn("size-2 shrink-0", passed ? "bg-ok" : "bg-red")} />
            <span className="shrink-0 font-bold">{c.group}</span>
            <span className="truncate text-fg/80">{shortTest(c.test_id)}</span>
            <span className="ml-auto shrink-0 font-bold">{passed ? "PASS" : c.outcome === "missing" ? "MISSING" : "FAIL"}{c.ok ? " ✓" : " ✗"}</span>
          </li>
        );
      })}
    </ul>
  );
}

function Verdict({ v }: { v: NonNullable<ReplayView["verdict"]> }) {
  const ref = useRef<HTMLDivElement>(null);
  useAnime(ref, (el) => animate(el, { scale: [1.5, 1], opacity: [0, 1], rotate: [-12, -3], duration: 700, ease: "outBack(2)" }), []);
  return (
    <div className="mt-4 flex flex-wrap items-center gap-4" role="status" aria-live="polite">
      <div ref={ref} className="hud-sticker inline-flex items-center gap-2 text-[16px]" style={{ color: v.ok ? "var(--gold)" : "var(--red)", transform: "rotate(-3deg)" }}>
        {v.ok ? <ShieldCheck aria-hidden className="size-5" /> : <ShieldAlert aria-hidden className="size-5" />}
        {v.ok ? "Certificate holds" : "Certificate broken"}
      </div>
      <div className="text-[13px] leading-snug text-muted">
        {v.f2p_failed_before}/{v.f2p} FAIL_TO_PASS tests failed before the fix and {v.f2p_passed_after}/{v.f2p} pass after it;
        {" "}{v.p2p_passed_after}/{v.p2p} PASS_TO_PASS tests still pass. Re-checked in {v.seconds.toFixed(1)} s.
      </div>
      {v.problems.length > 0 && (
        <ul className="w-full list-disc space-y-0.5 pl-5 text-[12.5px] text-bad">{v.problems.map((p) => <li key={p}>{p}</li>)}</ul>
      )}
      {v.notes.length > 0 && <div className="w-full text-[12px] text-warn">{v.notes.join(" · ")}</div>}
    </div>
  );
}

/** Live re-check of one task's validity certificate. Safe to mount anywhere; nothing runs until the user clicks. */
export function ProofReplay({ runId, taskId, className }: { runId: string; taskId: string; className?: string }) {
  const [jobId, setJobId] = useState<string | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const { events, end, error } = useJobStream(jobId);
  const v = useMemo(() => foldReplay(events), [events]);
  const running = !!jobId && !end && !error;

  const run = async () => {
    setStartError(null);
    setStarting(true);
    try {
      const job = await startJob("replay", { run_id: runId, task_id: taskId });
      setJobId(job.id);
    } catch (e) {
      setStartError(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(false);
    }
  };

  const ph = (k: string): PhaseState => v.phases[k]?.state ?? "idle";
  const hashState: PhaseState = v.hashes.length ? (v.hashes.every((h) => h.ok) ? (ph("hashes") === "running" ? "running" : "ok") : "fail") : ph("hashes");
  return (
    <section className={cn("card", v.verdict && !v.verdict.ok && "hud-red", className)} aria-label="Proof replay">
      <div className="p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="hud-label text-arc">Proof replay · {isRecorded() ? "recorded" : "live"}</div>
            <h2 className="mt-1 font-display text-[16px] font-bold uppercase leading-tight text-fg">Re-check this task's certificate now</h2>
            <p className="mt-1 max-w-2xl text-[13px] leading-snug text-muted">
              Recomputes the content hashes, runs the hidden tests on the starting code (the FAIL_TO_PASS tests must fail) and on the reference solution (every test must pass), in a fresh sandbox on this machine.
            </p>
          </div>
          <Button variant={jobId ? "outline" : "primary"} onClick={run} disabled={running || starting} aria-busy={running || starting}>
            {jobId ? <RotateCcw aria-hidden className="size-4" /> : <Play aria-hidden className="size-4" />}
            {running || starting ? "Replaying…" : jobId ? "Replay again" : isRecorded() ? "Play recorded replay" : "Replay proof live"}
          </Button>
        </div>
        <RecordedNote what="Play recorded replay" className="mb-0 mt-3" />
        <RecordedReplayList runId={runId} taskId={taskId} />
        {(startError || error || v.error) && <div role="alert" className="mt-3 text-[13px] text-bad">{startError || error || v.error}</div>}
        {jobId && (
          <div className="mt-4 space-y-4">
            <PhaseRow n={1} label="Content hashes" state={hashState} detail="The task files must be byte-identical to what was certified." />
            {v.hashes.length > 0 && (
              <ul className="ml-12 grid gap-1 font-mono text-[11.5px]">
                {v.hashes.map((h) => (
                  <li key={h.key} className="flex flex-wrap items-center gap-2">
                    <span className={h.ok ? "text-ok" : "text-bad"}>{h.ok ? "✓" : "✗"}</span>
                    <span className="w-36 text-fg/85">{h.label}</span>
                    <span className="text-dim">certified {shortHash(h.certified, 12)}</span>
                    <span className={h.ok ? "text-dim" : "text-bad"}>now {shortHash(h.actual, 12)}</span>
                  </li>
                ))}
              </ul>
            )}
            <PhaseRow n={2} label="Starting state" state={ph("original")} detail="Hidden tests on the untouched starting code: every FAIL_TO_PASS test must fail." right={v.phases.original?.seconds != null ? <span className="font-mono text-[11px] text-dim">{v.phases.original.seconds.toFixed(1)} s</span> : null} />
            <div className="ml-12"><TestGrid cells={v.tests.original ?? []} phase="Starting state" /></div>
            <PhaseRow n={3} label="Reference solution" state={ph("reference")} detail="Same tests with the reference fix applied: FAIL_TO_PASS and PASS_TO_PASS must all pass." right={v.phases.reference?.seconds != null ? <span className="font-mono text-[11px] text-dim">{v.phases.reference.seconds.toFixed(1)} s</span> : null} />
            <div className="ml-12"><TestGrid cells={v.tests.reference ?? []} phase="Reference solution" /></div>
            {v.verdict && <Verdict v={v.verdict} />}
          </div>
        )}
      </div>
    </section>
  );
}
