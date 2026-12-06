// QUEUE -> PROVEN / REJECTED: task chips fly into their bin the moment the proof gate decides.
import { useRef } from "react";
import { Bug, CheckCircle2, GitBranch, Sparkles, XCircle } from "lucide-react";
import { cn } from "../../lib/format";
import { animate, useAnime } from "../hud";
import type { Chip } from "./forgeModel";

function ChipView({ c }: { c: Chip }) {
  const ref = useRef<HTMLLIElement>(null);
  // remounted (key includes the bin) whenever the chip changes bin -> fly-in from the queue side
  useAnime(ref, (el) => animate(el, {
    translateX: c.bin === "queue" ? [-24, 0] : [-90, 0], translateY: c.bin === "queue" ? [8, 0] : [-14, 0],
    scale: [0.6, 1], opacity: [0, 1], duration: c.bin === "queue" ? 380 : 620, ease: "outBack(1.6)",
    onComplete: () => { el.style.removeProperty("transform"); el.style.removeProperty("opacity"); },
  }), []);
  const Icon = c.origin === "variant" ? GitBranch : c.kind === "bug_fix" ? Bug : Sparkles;
  const tone = c.bin === "proven" ? "border-ok/45 bg-[rgb(70_242_160/0.06)]" : c.bin === "rejected" ? "border-bad/50 bg-[rgb(255_77_87/0.07)]" : "border-line-strong bg-[rgb(59_232_255/0.04)]";
  const reason = c.reasons[0];
  return (
    <li ref={ref} className={cn("min-w-0 border px-2.5 py-1.5 [clip-path:polygon(6px_0,100%_0,100%_calc(100%-6px),calc(100%-6px)_100%,0_100%,0_6px)]", tone)} title={[c.title, c.id, ...c.reasons].join("\n")}>
      <div className="flex min-w-0 items-center gap-1.5">
        <Icon aria-hidden className={cn("size-3.5 shrink-0", c.origin === "variant" ? "text-violet" : "text-arc")} />
        <span className="truncate text-[12.5px] font-medium text-fg">{c.title}</span>
      </div>
      <div className="mt-0.5 flex flex-wrap items-center gap-x-2 font-mono text-[10.5px] text-dim">
        <span>{c.id}</span>
        {c.variator && <span className="text-violet">{c.variator}</span>}
        {c.mutation != null && <span className={c.mutation >= 0.8 ? "text-ok" : "text-warn"}>mut {c.mutation.toFixed(2)}</span>}
        {c.hardened && <span className="text-gold">hardened {c.hardened.before?.toFixed(2)}→{c.hardened.after?.toFixed(2)}</span>}
        {c.difficulty && <span className="text-arc-soft">{c.difficulty}</span>}
      </div>
      {c.bin === "rejected" && reason && <div className="mt-0.5 line-clamp-2 text-[11px] leading-snug text-bad">{reason}</div>}
    </li>
  );
}

function Bin({ title, chips, tone, icon, empty }: { title: string; chips: Chip[]; tone: "arc" | "ok" | "bad"; icon: React.ReactNode; empty: string }) {
  const head = tone === "ok" ? "text-ok" : tone === "bad" ? "text-bad" : "text-arc";
  return (
    <div className={cn("flex min-h-0 flex-col border bg-black/20 p-3", tone === "ok" ? "border-ok/30" : tone === "bad" ? "border-bad/30" : "border-line")}>
      <div className="mb-2 flex items-center justify-between">
        <span className={cn("flex items-center gap-1.5 font-hud text-[14px] font-bold uppercase tracking-[0.14em]", head)}>{icon}{title}</span>
        <span className={cn("font-mono text-[18px] font-bold tnum", head)} aria-label={`${chips.length} tasks`}>{chips.length}</span>
      </div>
      {chips.length === 0 ? (
        <div className="grid flex-1 place-items-center py-6 text-center text-[12px] text-dim">{empty}</div>
      ) : (
        <ul className="grid max-h-[340px] gap-1.5 overflow-auto pr-1" aria-label={`${title} tasks`}>
          {chips.map((c) => <ChipView key={`${c.id}:${c.bin}`} c={c} />)}
        </ul>
      )}
    </div>
  );
}

export function TaskBins({ chips }: { chips: Chip[] }) {
  const by = (b: Chip["bin"]) => chips.filter((c) => c.bin === b).sort((a, b2) => a.order - b2.order);
  return (
    <div className="grid gap-3 md:grid-cols-3">
      <Bin title="Awaiting proof" chips={by("queue")} tone="arc" icon={<Sparkles aria-hidden className="size-4" />} empty="Generated tasks land here first." />
      <Bin title="Proven" chips={by("proven")} tone="ok" icon={<CheckCircle2 aria-hidden className="size-4" />} empty="Tasks that pass every proof check." />
      <Bin title="Rejected" chips={by("rejected")} tone="bad" icon={<XCircle aria-hidden className="size-4" />} empty="Tasks the gate threw out, with the reason." />
    </div>
  );
}
