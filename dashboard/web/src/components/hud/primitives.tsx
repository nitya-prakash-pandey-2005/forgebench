import { useEffect, useId, useRef, useState, type CSSProperties, type ElementType, type ReactNode } from "react";
import { animate, createTimer, stagger } from "animejs";
import { cn, isNum } from "../../lib/format";
import { EASE_OUT, nextStaggerSlot, pad2, powerOn, scrambleFrame, useAnime, useReducedMotion } from "./motion";

type Tone = "arc" | "gold" | "red";

// ------------------------------------------------------------------ HudPanel
/** Chamfered HUD panel with corner brackets, optional kicker + title header. Powers on (flicker + rise) when mounted. */
export function HudPanel({
  title, kicker, right, children, className, bodyClassName, tone = "arc", as: As = "section", glow, animateIn = true, style, id, ...aria
}: {
  title?: ReactNode; kicker?: ReactNode; right?: ReactNode; children?: ReactNode; className?: string; bodyClassName?: string;
  tone?: Tone; as?: ElementType; glow?: boolean; animateIn?: boolean; style?: CSSProperties; id?: string;
  "aria-label"?: string; "aria-labelledby"?: string;
}) {
  const ref = useRef<HTMLElement>(null);
  useAnime(ref, (el) => (animateIn ? powerOn(el, nextStaggerSlot()) : undefined), []);
  const head = title || kicker || right;
  return (
    <As ref={ref} id={id} style={style} {...aria} className={cn("card", tone === "gold" && "hud-gold", tone === "red" && "hud-red", glow && "card-glow", className)}>
      {head && (
        <header className="flex items-start justify-between gap-3 px-5 pt-4 pb-2">
          <div className="min-w-0">
            {kicker && <div className={cn("hud-label", tone === "gold" ? "text-gold" : tone === "red" ? "text-bad" : "text-arc")}>{kicker}</div>}
            {title && <h2 className="mt-1 font-display text-[16px] font-bold uppercase leading-tight tracking-[-0.01em] text-fg">{title}</h2>}
          </div>
          {right}
        </header>
      )}
      <div className={cn(head ? "px-5 pb-5" : "p-5", bodyClassName)}>{children}</div>
    </As>
  );
}

// ------------------------------------------------------------------ BigHeadline
/** Giant two-line display headline (Sora 800, uppercase, leading .9). Lines slide up out of a mask on mount. */
export function BigHeadline({ lines, kicker, className, size = "xl", as: As = "h1" }: {
  lines: ReactNode[]; kicker?: ReactNode; className?: string; size?: "xl" | "lg" | "md"; as?: ElementType;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useAnime(ref, (el) => animate(el.querySelectorAll("[data-line]"), { translateY: ["105%", "0%"], opacity: [0, 1], duration: 900, delay: stagger(110, { start: 80 }), ease: EASE_OUT }), []);
  const fs = size === "xl" ? "text-[clamp(40px,4.7vw,96px)]" : size === "lg" ? "text-[clamp(34px,4.6vw,68px)]" : "text-[clamp(28px,3.4vw,46px)]";
  return (
    <div ref={ref} className={className}>
      {kicker && <div className="hud-label mb-3 flex items-center gap-2 text-arc"><span aria-hidden className="inline-block h-px w-8 bg-arc/70" />{kicker}</div>}
      <As className={cn("font-display font-extrabold uppercase leading-[0.9] tracking-[-0.02em] text-fg", fs)}>
        {lines.map((l, i) => (
          <span key={i} className="block overflow-hidden pb-[0.06em]">
            <span data-line className="block will-change-transform">{l}</span>
          </span>
        ))}
      </As>
    </div>
  );
}

// ------------------------------------------------------------------ Sticker
/** Rotated HUD stamp (max 2 per screen). Pops in with a slight overshoot. */
export function Sticker({ children, tone = "gold", rotate = -4, className, style }: { children: ReactNode; tone?: Tone; rotate?: number; className?: string; style?: CSSProperties }) {
  const ref = useRef<HTMLSpanElement>(null);
  useAnime(ref, (el) => animate(el, { scale: [1.6, 1], opacity: [0, 1], rotate: [rotate - 10, rotate], duration: 700, delay: 650, ease: "outBack(2)" }), [rotate]);
  const color = tone === "gold" ? "var(--gold)" : tone === "red" ? "var(--red)" : "var(--arc)";
  return (
    <span ref={ref} className={cn("hud-sticker", className)} style={{ color, transform: `rotate(${rotate}deg)`, ...style }}>
      {children}
    </span>
  );
}

// ------------------------------------------------------------------ ArcReactor
/** Concentric rotating SVG rings around content (e.g. a key number). `value` 0..1 draws a progress arc. */
export function ArcReactor({ size = 260, value, children, tone = "arc", label, className }: {
  size?: number; value?: number | null; children?: ReactNode; tone?: Tone; label?: string; className?: string;
}) {
  const ref = useRef<SVGSVGElement>(null);
  const reduced = useReducedMotion();
  const uid = useId().replace(/:/g, "");
  const c = tone === "gold" ? "var(--gold)" : tone === "red" ? "var(--red)" : "var(--arc)";
  const R = 100;
  const prog = 2 * Math.PI * 78;
  const v = isNum(value) ? Math.max(0, Math.min(1, value)) : 0;
  useAnime(ref, (el) => {
    const draws = animate(el.querySelectorAll("[data-draw]"), { strokeDashoffset: [700, 0], duration: 1400, delay: stagger(120), ease: EASE_OUT });
    const p = el.querySelector("[data-progress]");
    const pa = p ? animate(p, { strokeDashoffset: [prog, prog * (1 - v)], duration: 1600, delay: 300, ease: "inOutCubic" }) : undefined;
    return [draws, ...(pa ? [pa] : [])];
  }, [v]);
  const ticks = Array.from({ length: 60 }, (_, i) => i);
  return (
    <div className={cn("relative grid place-items-center", className)} style={{ width: size, height: size }}>
      <svg ref={ref} viewBox="-110 -110 220 220" width={size} height={size} className="absolute inset-0" role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
        <defs>
          <radialGradient id={`core-${uid}`}>
            <stop offset="0" stopColor={c} stopOpacity="0.28" />
            <stop offset="0.6" stopColor={c} stopOpacity="0.06" />
            <stop offset="1" stopColor={c} stopOpacity="0" />
          </radialGradient>
        </defs>
        <circle r={R} fill={`url(#core-${uid})`} />
        <g className={reduced ? undefined : "hud-spin"} style={{ ["--spin" as string]: "48s" }}>
          <circle data-draw r={R - 2} fill="none" stroke={c} strokeOpacity="0.5" strokeWidth="1" strokeDasharray="2 6" />
          {ticks.map((i) => (
            <line key={i} x1={0} x2={0} y1={-(R - 8)} y2={-(R - (i % 5 === 0 ? 16 : 11))} stroke={c} strokeOpacity={i % 5 === 0 ? 0.8 : 0.3} strokeWidth={i % 5 === 0 ? 1.4 : 0.8} transform={`rotate(${i * 6})`} />
          ))}
        </g>
        <g className={reduced ? undefined : "hud-spin-rev"} style={{ ["--spin" as string]: "26s" }}>
          <circle data-draw r={88} fill="none" stroke={c} strokeOpacity="0.85" strokeWidth="2.2" strokeDasharray="70 18 6 18" strokeLinecap="butt" />
        </g>
        <circle r={78} fill="none" stroke={c} strokeOpacity="0.12" strokeWidth="6" />
        <circle data-progress r={78} fill="none" stroke={tone === "arc" ? "var(--gold)" : c} strokeWidth="6" strokeDasharray={prog} strokeDashoffset={reduced ? prog * (1 - v) : prog * (1 - v)} transform="rotate(-90)" strokeLinecap="butt" style={{ filter: "drop-shadow(0 0 6px rgb(245 184 61 / .6))" }} />
        <g className={reduced ? undefined : "hud-spin"} style={{ ["--spin" as string]: "14s" }}>
          <circle data-draw r={66} fill="none" stroke={c} strokeOpacity="0.55" strokeWidth="1" strokeDasharray="1 3" />
          <path d="M 0 -66 L 4 -60 L -4 -60 Z" fill={c} />
        </g>
        <circle r={58} fill="rgb(4 7 12 / .55)" stroke={c} strokeOpacity="0.35" strokeWidth="1" />
      </svg>
      <div className="relative z-10 text-center">{children}</div>
    </div>
  );
}

// ------------------------------------------------------------------ CountUp
/** Number that counts up from 0 with anime.js. Instant under reduced motion; always lands on the true value. */
export function CountUp({ value, format = (n) => Math.round(n).toLocaleString("en-US"), duration = 1400, className, delay = 0 }: {
  value: number | null | undefined; format?: (n: number) => string; duration?: number; className?: string; delay?: number;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  const reduced = useReducedMotion();
  const fmt = useRef(format);
  fmt.current = format;
  useEffect(() => {
    const el = ref.current;
    if (!el || !isNum(value)) return;
    if (reduced) {
      el.textContent = fmt.current(value);
      return;
    }
    const o = { v: 0 };
    const a = animate(o, { v: value, duration, delay, ease: EASE_OUT, onUpdate: () => { el.textContent = fmt.current(o.v); } });
    // safety net: throttled frames (background tab, headless capture) must still show the real number
    const t = setTimeout(() => { el.textContent = fmt.current(value); }, duration + delay + 300);
    return () => {
      a.pause();
      clearTimeout(t);
      el.textContent = fmt.current(value);
    };
  }, [value, reduced, duration, delay]);
  return <span ref={ref} className={cn("tnum", className)}>{isNum(value) ? format(reduced ? value : 0) : "–"}</span>;
}

// ------------------------------------------------------------------ Ticker (marquee)
/** Slow marquee strip of facts. Pauses on hover/focus; static wrapped list under reduced motion. */
export function Ticker({ items, className, speed = 70, label = "Key facts" }: { items: ReactNode[]; className?: string; speed?: number; label?: string }) {
  const list = items.filter(Boolean);
  if (!list.length) return null;
  const row = (hidden: boolean) => (
    <ul aria-hidden={hidden || undefined} className="flex shrink-0 items-center">
      {list.map((it, i) => (
        <li key={i} className="flex items-center whitespace-nowrap px-5 font-hud text-[15px] font-semibold uppercase tracking-[0.12em] text-fg/90">
          <span aria-hidden className="mr-5 inline-block size-1.5 rotate-45 bg-gold shadow-[0_0_8px_var(--gold)]" />
          {it}
        </li>
      ))}
    </ul>
  );
  return (
    <div role="region" aria-label={label} tabIndex={0} className={cn("hud-marquee relative overflow-hidden border-y border-line bg-[rgb(59_232_255/0.035)] py-2.5", className)} style={{ maskImage: "linear-gradient(90deg, transparent, black 6%, black 94%, transparent)" }}>
      <div className="hud-marquee-track" style={{ ["--marquee" as string]: `${Math.max(20, list.length * (900 / speed))}s` }}>
        {row(false)}
        {row(true)}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ StepNumber
/** Big mono step numeral (01 / 02 / 03) with an optional label. */
export function StepNumber({ n, label, className, tone = "arc" }: { n: number; label?: ReactNode; className?: string; tone?: Tone }) {
  return (
    <div className={cn("flex items-end gap-3", className)}>
      <span className={cn("font-mono text-[44px] font-bold leading-none tnum", tone === "gold" ? "text-gold glow-gold" : "text-arc glow-arc")}>{pad2(n)}</span>
      {label && <span className="hud-label pb-1.5 text-muted">{label}</span>}
    </div>
  );
}

// ------------------------------------------------------------------ ScanLine
/** One slow scanline sweep across the parent (parent must be position:relative + overflow-hidden). */
export function ScanLine({ duration = 2600, delay = 400, repeatEvery }: { duration?: number; delay?: number; repeatEvery?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  useAnime(ref, (el) => {
    const h = el.parentElement?.clientHeight ?? 600;
    return animate(el, {
      translateY: [-140, h + 20], opacity: [{ to: 1, duration: 200 }, { to: 1, duration: duration - 400 }, { to: 0, duration: 200 }],
      duration, delay, ease: "inOutSine", loop: repeatEvery ? true : 0, loopDelay: repeatEvery ?? 0,
    });
  }, []);
  return <div ref={ref} aria-hidden className="hud-scan top-0" />;
}

// ------------------------------------------------------------------ DecodeText
/** Text that decodes from random glyphs into the real string (screen readers get the final text at once). */
export function DecodeText({ text, duration = 900, delay = 0, className, as: As = "span" }: { text: string; duration?: number; delay?: number; className?: string; as?: ElementType }) {
  const reduced = useReducedMotion();
  const [shown, setShown] = useState(reduced ? text : scrambleFrame(text, 0));
  useEffect(() => {
    if (reduced) {
      setShown(text);
      return;
    }
    const t = createTimer({ duration, delay, onUpdate: (self) => setShown(scrambleFrame(text, self.progress)), onComplete: () => setShown(text) });
    const safety = setTimeout(() => setShown(text), duration + delay + 400);
    return () => {
      t.cancel();
      clearTimeout(safety);
    };
  }, [text, duration, delay, reduced]);
  return (
    <As className={className} aria-label={text}>
      <span aria-hidden>{shown}</span>
    </As>
  );
}

// ------------------------------------------------------------------ small HUD bits
/** Status chip for the top bar / headers: a dot + uppercase label. */
export function HudChip({ children, tone = "arc", pulse, className, title }: { children: ReactNode; tone?: Tone | "ok" | "warn" | "muted"; pulse?: boolean; className?: string; title?: string }) {
  const dot = tone === "gold" ? "var(--gold)" : tone === "red" ? "var(--red)" : tone === "ok" ? "var(--ok)" : tone === "warn" ? "var(--warn)" : tone === "muted" ? "var(--muted)" : "var(--arc)";
  return (
    <span className={cn("hud-chip", className)} title={title}>
      <span aria-hidden className={cn("size-1.5 rounded-full", pulse && "hud-blink")} style={{ background: dot, boxShadow: `0 0 8px ${dot}` }} />
      {children}
    </span>
  );
}

/** Thin labelled divider: ── LABEL ───────── */
export function HudRule({ label, className, right }: { label: ReactNode; className?: string; right?: ReactNode }) {
  return (
    <div className={cn("flex items-center gap-3", className)}>
      <span className="hud-label shrink-0 text-arc">{label}</span>
      <span aria-hidden className="h-px flex-1 bg-gradient-to-r from-arc/50 via-line to-transparent" />
      {right}
    </div>
  );
}
