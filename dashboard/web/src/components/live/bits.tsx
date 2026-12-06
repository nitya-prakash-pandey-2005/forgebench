// Small live-view building blocks: ticking counter, log console, phase row.
import { useEffect, useRef, type ReactNode } from "react";
import { animate } from "animejs";
import { cn } from "../../lib/format";
import { useReducedMotion } from "../hud";
import type { LogLine } from "./forgeModel";

/** Number that ticks from its previous value to the new one (instant under reduced motion). */
export function Tick({ value, className, format = (n: number) => Math.round(n).toLocaleString("en-US") }: { value: number; className?: string; format?: (n: number) => string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const prev = useRef(value);
  const reduced = useReducedMotion();
  const fmt = useRef(format);
  fmt.current = format;
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const from = prev.current;
    prev.current = value;
    if (reduced || from === value) {
      el.textContent = fmt.current(value);
      return;
    }
    const o = { v: from };
    const a = animate(o, { v: value, duration: 450, ease: "outQuad", onUpdate: () => { el.textContent = fmt.current(o.v); } });
    const t = setTimeout(() => { el.textContent = fmt.current(value); }, 700);
    return () => {
      a.pause();
      clearTimeout(t);
      el.textContent = fmt.current(value);
    };
  }, [value, reduced]);
  return <span ref={ref} className={cn("tnum", className)}>{format(value)}</span>;
}

/** Big labelled counter used in the forge / studio headers. */
export function Counter({ label, value, tone = "arc", hint }: { label: string; value: number; tone?: "arc" | "ok" | "bad" | "gold"; hint?: string }) {
  const color = tone === "ok" ? "text-ok" : tone === "bad" ? "text-bad" : tone === "gold" ? "text-gold" : "text-arc";
  return (
    <div className="min-w-0" title={hint}>
      <div className="hud-label text-muted">{label}</div>
      <Tick value={value} className={cn("font-mono text-[28px] font-bold leading-tight", color)} />
    </div>
  );
}

const LEVEL_COLOR: Record<string, string> = { ERROR: "text-bad", CRITICAL: "text-bad", WARNING: "text-warn", STDOUT: "text-arc-soft", DEBUG: "text-dim" };

/** Monospace live log with auto-scroll that pauses while the user scrolls up. */
export function LogConsole({ lines, className, emptyHint = "Waiting for the first log line…" }: { lines: LogLine[]; className?: string; emptyHint?: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  useEffect(() => {
    const el = box.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [lines.length]);
  return (
    <div
      ref={box}
      role="log"
      aria-label="Pipeline log"
      tabIndex={0}
      onScroll={(e) => {
        const el = e.currentTarget;
        stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
      }}
      className={cn("h-64 overflow-auto rounded-[3px] border border-line bg-black/40 px-3 py-2 font-mono text-[11.5px] leading-[1.55]", className)}
    >
      {lines.length === 0 ? (
        <div className="text-dim">{emptyHint}</div>
      ) : (
        lines.map((l) => (
          <div key={l.id} className="whitespace-pre-wrap break-words">
            {l.ts && <span className="mr-2 text-dim">{l.ts}</span>}
            <span className={cn("mr-2", LEVEL_COLOR[l.level] ?? "text-arc/70")}>{l.level === "STDOUT" ? "OUT" : l.level.slice(0, 4)}</span>
            <span className="text-fg/85">{l.msg}</span>
          </div>
        ))
      )}
    </div>
  );
}

export type PhaseState = "idle" | "running" | "ok" | "fail" | "skipped";

/** One numbered step row (01 Generate · running …). */
export function PhaseRow({ n, label, detail, state, right }: { n: number; label: ReactNode; detail?: ReactNode; state: PhaseState; right?: ReactNode }) {
  const color = state === "ok" ? "text-ok border-ok/60" : state === "fail" ? "text-bad border-bad/60" : state === "running" ? "text-gold border-gold/70" : "text-dim border-line";
  return (
    <div className="flex items-start gap-3" aria-current={state === "running" ? "step" : undefined}>
      <span className={cn("grid size-9 shrink-0 place-items-center border font-mono text-[13px] font-bold tnum", color, state === "running" && "hud-blink")}>{String(n).padStart(2, "0")}</span>
      <div className="min-w-0 flex-1 pt-0.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-hud text-[15px] font-bold uppercase tracking-[0.1em] text-fg">{label}</span>
          <span className={cn("hud-label", color.split(" ")[0])}>{state === "ok" ? "done" : state === "fail" ? "failed" : state === "running" ? "running" : state === "skipped" ? "skipped" : "waiting"}</span>
          {right}
        </div>
        {detail && <div className="mt-0.5 text-[12.5px] leading-snug text-muted">{detail}</div>}
      </div>
    </div>
  );
}
