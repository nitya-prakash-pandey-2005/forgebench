import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Pause, Play, Volume2, VolumeX, X } from "lucide-react";
import { fetchTour, parseInlines, type TourStep } from "../../lib/copilot";
import { cn } from "../../lib/format";
import { navigate } from "../../lib/router";
import { useRun } from "../../lib/run";
import { DecodeText, pad2, useReducedMotion } from "../hud";
import { canSpeak, loadPref, savePref, speak, stopSpeaking } from "./speech";

const VOICE_KEY = "fb.jarvis.tourVoice";
interface Rect { top: number; left: number; width: number; height: number }

function Rich({ text }: { text: string }) {
  return (
    <>
      {parseInlines(text).map((x, i) =>
        x.t === "code" ? <code key={i} className="bg-white/[0.06] px-1 font-mono text-[0.92em] text-arc-soft">{x.v}</code>
          : x.t === "bold" ? <strong key={i} className="text-gold">{x.v}</strong>
            : x.t === "cite" ? <span key={i} className="font-mono text-arc-soft">{x.id}</span>
              : <span key={i}>{x.v}</span>,
      )}
    </>
  );
}

/** Hold time for a step without voice: about 3.4 words per second, 6.5 s minimum. */
export function holdMs(step: Pick<TourStep, "caption" | "beyond">): number {
  const words = `${step.caption} ${step.beyond ?? ""}`.split(/\s+/).filter(Boolean).length;
  return Math.max(6500, Math.round((words / 3.4) * 1000));
}

/** `text:<heading>` finds the panel whose heading starts with that text (case-insensitive); anything else is CSS. */
function byHeading(needle: string): HTMLElement | null {
  const want = needle.trim().toLowerCase();
  const heads = document.querySelectorAll<HTMLElement>("main h1, main h2, main h3, main h4, main .hud-label");
  for (const h of heads) {
    const t = (h.textContent ?? "").trim().toLowerCase();
    if (t.startsWith(want)) return h.closest<HTMLElement>(".card, section, article") ?? h;
  }
  return null;
}

function findTarget(selectors: string[]): HTMLElement | null {
  for (const sel of selectors) {
    let el: HTMLElement | null = null;
    try {
      el = sel.startsWith("text:") ? byHeading(sel.slice(5)) : document.querySelector<HTMLElement>(sel);
    } catch {
      continue;
    }
    if (el && el.getBoundingClientRect().height > 4) return el;
  }
  return null;
}

/** Narrated, skippable demo tour across pages. Keyboard: Right/Left = next/back, Space = pause, Esc = exit. */
export function Tour({ onExit }: { onExit: () => void }) {
  const { run: currentRun } = useRun();
  // freeze the run at tour start: a step may open another run (e.g. the one calibrated against a local model)
  const [run] = useState(currentRun);
  const q = useQuery({ queryKey: ["copilot-tour", run], queryFn: () => fetchTour(run as string), enabled: !!run, staleTime: 60_000 });
  const steps = q.data?.steps ?? [];
  const [i, setI] = useState(0);
  const [paused, setPaused] = useState(false);
  const [voice, setVoice] = useState(() => loadPref(VOICE_KEY, false));
  const [rect, setRect] = useState<Rect | null>(null);
  const reduced = useReducedMotion();
  const targetRef = useRef<HTMLElement | null>(null);
  const timer = useRef<number | null>(null);
  const remaining = useRef(0);
  const startedAt = useRef(0);
  const panelRef = useRef<HTMLDivElement>(null);
  const step = steps[i];
  const total = steps.length;
  const hold = step ? holdMs(step) : 0;

  const exit = useCallback(() => {
    stopSpeaking();
    onExit();
  }, [onExit]);
  const next = useCallback(() => setI((x) => (x + 1 >= total ? x : x + 1)), [total]);
  const prev = useCallback(() => setI((x) => Math.max(0, x - 1)), []);
  const isLast = i === total - 1;

  // navigate + find the spotlight target for this step
  useEffect(() => {
    if (!step) return;
    navigate(step.path);
    setRect(null);
    targetRef.current = null;
    const t0 = performance.now();
    let poll = 0;
    const seek = () => {
      const el = findTarget(step.targets);
      const isMain = el?.tagName === "MAIN";
      const settled = performance.now() - t0 > 4000;
      // prefer a specific target; accept the generic fallbacks only after the page had time to render it
      const specific = el && !isMain && !step.targets.slice(-2).some((s) => { try { return el.matches(s); } catch { return false; } });
      if (specific || (el && !isMain && performance.now() - t0 > 1500) || settled) {
        if (el && !isMain) {
          targetRef.current = el;
          const r = el.getBoundingClientRect();
          const top = r.height > window.innerHeight * 0.55 ? r.top - 92 : r.top - (window.innerHeight - r.height) / 2 + 20;
          window.scrollTo({ top: Math.max(0, window.scrollY + top), behavior: reduced ? "auto" : "smooth" });
        }
        return;
      }
      poll = window.setTimeout(seek, 120);
    };
    poll = window.setTimeout(seek, 150);
    return () => clearTimeout(poll);
  }, [step, reduced]);

  // keep the spotlight glued to its target while scrolling / resizing
  useEffect(() => {
    let raf = 0;
    const loop = () => {
      const el = targetRef.current;
      if (el && el.isConnected) {
        const r = el.getBoundingClientRect();
        const pad = 8;
        const h = Math.min(r.height + pad * 2, Math.max(160, window.innerHeight - r.top - 300));
        setRect((old) => {
          const n = { top: r.top - pad, left: r.left - pad, width: r.width + pad * 2, height: h };
          return old && Math.abs(old.top - n.top) < 0.5 && Math.abs(old.left - n.left) < 0.5 && Math.abs(old.width - n.width) < 0.5 && Math.abs(old.height - n.height) < 0.5 ? old : n;
        });
      } else setRect(null);
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, []);

  // advance: by timer (silent) or when the narration ends (voice)
  useEffect(() => {
    remaining.current = hold;
  }, [i, hold]);
  useEffect(() => {
    if (!step || paused) return;
    let cancelled = false;
    if (voice && canSpeak()) {
      void speak(`${step.title}. ${step.caption.replace(/`/g, "")} ${step.beyond && step.requirement ? `Beyond the brief: ${step.beyond.replace(/`/g, "")}` : ""}`).then(() => {
        if (!cancelled && !isLast) timer.current = window.setTimeout(next, 700);
      });
    } else {
      startedAt.current = performance.now();
      if (!isLast) timer.current = window.setTimeout(next, remaining.current);
    }
    return () => {
      cancelled = true;
      if (timer.current) clearTimeout(timer.current);
      remaining.current = Math.max(0, remaining.current - (performance.now() - startedAt.current));
      stopSpeaking();
    };
  }, [step, paused, voice, next, isLast]);

  // keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); exit(); }
      else if (e.key === "ArrowRight") { e.preventDefault(); if (isLast) exit(); else next(); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); prev(); }
      else if (e.key === " " && !(e.target instanceof HTMLButtonElement)) { e.preventDefault(); setPaused((p) => !p); }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [exit, next, prev, isLast]);

  useEffect(() => panelRef.current?.focus(), []);

  // keep the caption out of the spotlight: move it to the top when the target sits low on the screen
  const atTop = !!rect && typeof window !== "undefined" && rect.height < window.innerHeight * 0.4 && rect.top + rect.height > window.innerHeight - 260;

  if (q.isError) {
    return (
      <div role="alertdialog" className="fixed bottom-24 left-1/2 z-[60] -translate-x-1/2 border border-bad/50 bg-bg/95 px-4 py-3 text-[13px] text-bad">
        Tour unavailable: {(q.error as Error)?.message}. <button type="button" className="ml-2 underline" onClick={exit}>Close</button>
      </div>
    );
  }

  return (
    <>
      {rect && (
        <div
          aria-hidden
          className={cn("pointer-events-none fixed z-[55]", !reduced && "transition-[top,left,width,height] duration-500 ease-out")}
          style={{ top: rect.top, left: rect.left, width: rect.width, height: rect.height,
            boxShadow: "0 0 0 200vmax rgb(2 6 12 / 0.62), 0 0 0 2px var(--arc), 0 0 36px 4px rgb(59 232 255 / 0.45)" }}
        >
          <span className="absolute -left-px -top-px size-4 border-l-2 border-t-2 border-gold" />
          <span className="absolute -bottom-px -right-px size-4 border-b-2 border-r-2 border-gold" />
        </div>
      )}
      <div
        ref={panelRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="false"
        aria-label="Guided tour"
        className={cn("fixed left-1/2 z-[60] w-[min(760px,94vw)] -translate-x-1/2 outline-none",
          atTop ? "top-[76px]" : "bottom-[84px] lg:bottom-6")}
      >
        <div className="card card-glow">
          <div className="flex items-start gap-4 px-5 pb-3 pt-4">
            <div className="shrink-0 font-mono text-[34px] font-bold leading-none text-gold tabular-nums" aria-hidden>
              {pad2(i + 1)}<span className="text-[15px] text-dim">/{pad2(total || 1)}</span>
            </div>
            <div className="min-w-0 flex-1" aria-live="polite">
              {!step ? (
                <div className="hud-label text-arc">Loading the tour…</div>
              ) : (
                <>
                  <div className="flex flex-wrap items-center gap-2">
                    {step.requirement ? (
                      <span className="hud-label border border-gold/50 px-1.5 py-0.5 text-gold">Track requirement · {step.requirement}</span>
                    ) : (
                      <span className="hud-label text-arc">FORGE OS tour</span>
                    )}
                  </div>
                  <h2 className="mt-1.5 font-display text-[19px] font-extrabold uppercase leading-tight tracking-[-0.01em] text-fg">
                    <DecodeText key={step.id} text={step.title} duration={600} />
                  </h2>
                  <p className="mt-1.5 text-[14px] leading-relaxed text-fg/90"><Rich text={step.caption} /></p>
                  {step.beyond && step.requirement && (
                    <p className="mt-2 border-l-2 border-arc/60 pl-2.5 text-[13px] leading-relaxed text-arc-soft">
                      <span className="hud-label mr-1.5 text-arc">Beyond</span><Rich text={step.beyond} />
                    </p>
                  )}
                </>
              )}
            </div>
          </div>
          <div className="h-[3px] w-full bg-white/[0.06]" aria-hidden>
            {step && (
              <div
                key={`${step.id}-${voice}`}
                className="h-full bg-gradient-to-r from-arc to-gold"
                style={voice || reduced ? { width: `${((i + 1) / Math.max(1, total)) * 100}%` }
                  : { width: "100%", transformOrigin: "left", animation: `jarvis-tour-progress ${hold}ms linear forwards`, animationPlayState: paused ? "paused" : "running" }}
              />
            )}
          </div>
          <div className="flex items-center gap-1.5 px-4 py-2.5">
            <button type="button" onClick={prev} disabled={i === 0} aria-label="Previous step" className="grid size-8 place-items-center text-muted hover:bg-white/5 hover:text-fg disabled:opacity-30"><ChevronLeft size={17} /></button>
            <button type="button" onClick={() => setPaused((p) => !p)} aria-label={paused ? "Resume tour" : "Pause tour"} className="grid size-8 place-items-center text-arc hover:bg-arc/10">{paused ? <Play size={16} /> : <Pause size={16} />}</button>
            <button type="button" onClick={() => (isLast ? exit() : next())} aria-label={isLast ? "Finish tour" : "Next step"} className="hud-btn-clip inline-flex h-8 items-center gap-1 border border-gold/50 bg-gold/[0.1] px-3 text-[12.5px] text-gold hover:bg-gold/20">
              {isLast ? "Finish" : "Next"} <ChevronRight size={15} />
            </button>
            {canSpeak() && (
              <button type="button" onClick={() => { setVoice(!voice); savePref(VOICE_KEY, !voice); }} aria-pressed={voice} aria-label={voice ? "Mute narration" : "Narrate with voice"} title={voice ? "Narration on" : "Narration off"} className={cn("grid size-8 place-items-center hover:bg-arc/10", voice ? "text-arc" : "text-dim")}>
                {voice ? <Volume2 size={16} /> : <VolumeX size={16} />}
              </button>
            )}
            <span className="ml-2 hidden text-[11.5px] text-dim sm:inline">← → to move · space to pause · esc to exit</span>
            <button type="button" onClick={exit} className="ml-auto inline-flex h-8 items-center gap-1 px-2 text-[12.5px] text-muted hover:text-fg" aria-label="Skip the tour">
              Skip <X size={14} />
            </button>
          </div>
        </div>
      </div>
      <style>{"@keyframes jarvis-tour-progress { from { transform: scaleX(0) } to { transform: scaleX(1) } }"}</style>
    </>
  );
}
