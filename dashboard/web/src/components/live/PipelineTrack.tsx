// Eight pipeline stages on one rail; the running stage glows gold, finished ones light up cyan/green.
import { useRef } from "react";
import { cn, dur } from "../../lib/format";
import { animate, useAnime } from "../hud";
import { STAGES, type ForgeView, type StageKey } from "./forgeModel";

function Node({ k, label, hint, view, index }: { k: StageKey; label: string; hint: string; view: ForgeView; index: number }) {
  const s = view.stages[k];
  const ref = useRef<HTMLLIElement>(null);
  useAnime(ref, (el) => (s.state === "ok" ? animate(el.querySelector("[data-core]")!, { scale: [1.5, 1], duration: 600, ease: "outBack(3)" }) : undefined), [s.state]);
  const pct = s.total ? Math.min(1, s.done / s.total) : s.state === "ok" ? 1 : 0;
  const tone = s.state === "running" ? "border-gold text-gold shadow-[0_0_22px_rgb(245_184_61/0.55)]"
    : s.state === "ok" ? "border-ok text-ok shadow-[0_0_14px_rgb(70_242_160/0.35)]"
    : s.state === "crashed" ? "border-bad text-bad"
    : s.state === "skipped" ? "border-line-strong text-dim"
    : "border-line text-dim";
  return (
    <li ref={ref} className="relative flex min-w-0 flex-1 flex-col items-center text-center" title={hint} aria-label={`${label}: ${s.state === "idle" ? "waiting" : s.state}`}>
      <div data-core className={cn("relative z-10 grid size-11 place-items-center border-2 bg-bg font-mono text-[13px] font-bold tnum transition-colors duration-300 [clip-path:polygon(8px_0,100%_0,100%_calc(100%-8px),calc(100%-8px)_100%,0_100%,0_8px)]", tone, s.state === "running" && "hud-blink")}>
        {String(index + 1).padStart(2, "0")}
      </div>
      <div className={cn("mt-2 font-hud text-[13px] font-bold uppercase tracking-[0.08em]", s.state === "idle" ? "text-muted" : "text-fg")}>{label}</div>
      <div className="h-4 font-mono text-[11px] text-dim tnum">
        {s.state === "running" && s.total ? `${s.done}/${s.total}` : s.state === "skipped" ? "skipped" : s.seconds != null ? dur(s.seconds) : ""}
      </div>
      <div className="mt-1 h-1 w-3/4 overflow-hidden bg-line" aria-hidden>
        <div className={cn("h-full transition-[width] duration-300", s.state === "crashed" ? "bg-bad" : s.state === "running" ? "bg-gold" : "bg-ok")} style={{ width: `${Math.round(pct * 100)}%` }} />
      </div>
    </li>
  );
}

export function PipelineTrack({ view }: { view: ForgeView }) {
  const doneCount = STAGES.filter((s) => ["ok", "skipped", "crashed"].includes(view.stages[s.key].state)).length;
  return (
    <div className="relative">
      <div aria-hidden className="absolute left-[6%] right-[6%] top-[22px] h-px bg-line" />
      <div aria-hidden className="absolute left-[6%] top-[22px] h-px bg-gradient-to-r from-ok via-arc to-gold transition-[width] duration-500" style={{ width: `${(88 * Math.min(STAGES.length - 1, Math.max(0, doneCount - 1 + (view.current && doneCount ? 0.5 : 0)))) / (STAGES.length - 1)}%` }} />
      <ol className="relative flex gap-1" aria-label="Pipeline stages">
        {STAGES.map((s, i) => <Node key={s.key} k={s.key} label={s.label} hint={s.hint} view={view} index={i} />)}
      </ol>
    </div>
  );
}
