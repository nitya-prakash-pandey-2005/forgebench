import { useEffect, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { animate, motion, useInView, useReducedMotion } from "motion/react";
import { Tooltip } from "radix-ui";
import { AlertTriangle, Check, Copy, Inbox } from "lucide-react";
import { toast } from "sonner";
import { cn, isNum } from "../lib/format";

export function Card({ className, children, glow, as: As = "section", ...rest }: { className?: string; children: ReactNode; glow?: boolean; as?: "section" | "div" | "article" } & Record<string, unknown>) {
  return (
    <As className={cn("card", glow && "card-glow", className)} {...rest}>
      {children}
    </As>
  );
}

export function CardHeader({ title, subtitle, icon, right, className }: { title: ReactNode; subtitle?: ReactNode; icon?: ReactNode; right?: ReactNode; className?: string }) {
  return (
    <header className={cn("flex items-start justify-between gap-4 px-5 pt-4 pb-3", className)}>
      <div className="flex min-w-0 items-start gap-3">
        {icon && <div className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-lg border border-line bg-white/[0.03] text-ember-2">{icon}</div>}
        <div className="min-w-0">
          <h2 className="text-[13.5px] font-semibold tracking-tight text-fg">{title}</h2>
          {subtitle && <p className="mt-0.5 text-[12px] leading-snug text-muted">{subtitle}</p>}
        </div>
      </div>
      {right}
    </header>
  );
}

const BADGE_TONES = {
  neutral: "border-line-strong bg-white/[0.04] text-muted",
  ember: "border-ember/30 bg-ember/10 text-ember-2",
  proof: "border-proof/30 bg-proof/10 text-proof",
  ok: "border-ok/30 bg-ok/10 text-ok",
  warn: "border-warn/30 bg-warn/10 text-warn",
  bad: "border-bad/30 bg-bad/10 text-bad",
  info: "border-info/30 bg-info/10 text-info",
  violet: "border-violet/30 bg-violet/10 text-violet",
} as const;
export type Tone = keyof typeof BADGE_TONES;

export function Badge({ tone = "neutral", children, className, dot, style }: { tone?: Tone; children: ReactNode; className?: string; dot?: string; style?: React.CSSProperties }) {
  return (
    <span style={style} className={cn("inline-flex h-[22px] items-center gap-1.5 whitespace-nowrap rounded-md border px-2 text-[11.5px] font-medium", BADGE_TONES[tone], className)}>
      {dot && <span className="size-1.5 rounded-full" style={{ background: dot }} />}
      {children}
    </span>
  );
}

export function Button({ className, variant = "ghost", size = "md", ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "ghost" | "primary" | "outline" | "subtle"; size?: "sm" | "md" }) {
  return (
    <button
      {...rest}
      className={cn(
        "inline-flex items-center justify-center gap-2 rounded-lg font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50",
        size === "sm" ? "h-7 px-2.5 text-[12px]" : "h-9 px-3.5 text-[13px]",
        variant === "primary" && "bg-gradient-to-b from-ember-2 to-ember text-[#1a0c05] shadow-[0_8px_24px_-8px_rgb(255_122_69/0.7)] hover:brightness-110",
        variant === "outline" && "border border-line-strong bg-white/[0.02] text-fg hover:bg-white/[0.06]",
        variant === "subtle" && "bg-white/[0.05] text-fg hover:bg-white/[0.09]",
        variant === "ghost" && "text-muted hover:bg-white/[0.05] hover:text-fg",
        className,
      )}
    />
  );
}

export const Kbd = ({ children }: { children: ReactNode }) => (
  <kbd className="inline-flex h-5 min-w-5 items-center justify-center rounded border border-line-strong bg-white/[0.04] px-1 font-mono text-[10.5px] text-muted">{children}</kbd>
);

export const Skeleton = ({ className }: { className?: string }) => <div className={cn("skeleton", className)} />;

export function Empty({ title, hint, icon }: { title: ReactNode; hint?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-10 text-center">
      <div className="grid size-10 place-items-center rounded-xl border border-line bg-white/[0.03] text-dim">{icon ?? <Inbox size={18} />}</div>
      <div className="text-[13px] font-medium text-muted">{title}</div>
      {hint && <div className="max-w-md text-[12px] leading-relaxed text-dim">{hint}</div>}
    </div>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  const msg = error instanceof Error ? error.message : String(error ?? "unknown error");
  return (
    <div role="alert" className="flex items-start gap-3 rounded-xl border border-bad/30 bg-bad/[0.07] p-4 text-[13px] text-bad">
      <AlertTriangle size={16} className="mt-0.5 shrink-0" />
      <div>
        <div className="font-medium">Could not load this view</div>
        <div className="mt-1 font-mono text-[12px] text-bad/80">{msg}</div>
      </div>
    </div>
  );
}

export function CopyButton({ value, label = "Copy", className }: { value: string | null | undefined; label?: string; className?: string }) {
  const [done, setDone] = useState(false);
  if (!value) return null;
  return (
    <button
      type="button"
      aria-label={`${label}: ${value}`}
      className={cn("inline-flex size-6 items-center justify-center rounded-md text-dim transition-colors hover:bg-white/[0.07] hover:text-fg", className)}
      onClick={async (e) => {
        e.stopPropagation();
        try {
          await navigator.clipboard.writeText(value);
          setDone(true);
          toast.success("Copied to clipboard", { description: value.length > 64 ? `${value.slice(0, 64)}…` : value });
          setTimeout(() => setDone(false), 1400);
        } catch {
          toast.error("Clipboard not available");
        }
      }}
    >
      {done ? <Check size={13} className="text-ok" /> : <Copy size={13} />}
    </button>
  );
}

export function Tip({ content, children, side = "top" }: { content: ReactNode; children: ReactNode; side?: "top" | "bottom" | "left" | "right" }) {
  if (!content) return <>{children}</>;
  return (
    <Tooltip.Root delayDuration={150}>
      <Tooltip.Trigger asChild>{children}</Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content side={side} sideOffset={6} className="z-50 max-w-xs rounded-lg border border-line-strong bg-surface-3/95 px-2.5 py-1.5 text-[12px] leading-snug text-fg shadow-xl backdrop-blur">
          {content}
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}

/** Count-up number (Magic UI "number ticker" idea, rewritten): respects prefers-reduced-motion. */
export function Ticker({ value, format, className }: { value: number | null | undefined; format: (n: number) => string; className?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const inView = useInView(ref, { once: true });
  const reduce = useReducedMotion();
  useEffect(() => {
    const el = ref.current;
    if (!el || !isNum(value)) return;
    if (reduce || !inView) {
      el.textContent = format(value);
      return;
    }
    const ctl = animate(0, value, { duration: 1.1, ease: [0.16, 1, 0.3, 1], onUpdate: (v) => (el.textContent = format(v)) });
    // safety net: frames may be throttled (background tab, headless capture) - always land on the true value
    const t = setTimeout(() => (el.textContent = format(value)), 1400);
    return () => {
      ctl.stop();
      clearTimeout(t);
    };
  }, [value, inView, reduce, format]);
  return (
    <span ref={ref} className={cn("tnum", className)}>
      {isNum(value) ? format(reduce ? value : 0) : "–"}
    </span>
  );
}

export function Meter({ value, color = "var(--color-ember)", className, label }: { value: number | null | undefined; color?: string; className?: string; label?: string }) {
  const v = isNum(value) ? Math.max(0, Math.min(1, value)) : 0;
  return (
    <div className={cn("h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]", className)} role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(v * 100)} aria-label={label}>
      <motion.div className="h-full rounded-full" style={{ background: color }} initial={{ width: 0 }} animate={{ width: `${v * 100}%` }} transition={{ duration: 0.9, ease: [0.16, 1, 0.3, 1] }} />
    </div>
  );
}

export function PageHeader({ eyebrow, title, children, right }: { eyebrow?: ReactNode; title: ReactNode; children?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        {eyebrow && <div className="mb-2 text-[11.5px] font-medium uppercase tracking-[0.14em] text-ember-2/90">{eyebrow}</div>}
        <h1 className="text-[26px] font-semibold leading-tight tracking-[-0.02em] text-fg">{title}</h1>
        {children && <div className="mt-1.5 max-w-3xl text-[13.5px] leading-relaxed text-muted">{children}</div>}
      </div>
      {right}
    </div>
  );
}

export function StateIcon({ state }: { state?: string | null }) {
  const s = String(state ?? "na");
  const map: Record<string, [string, string]> = {
    pass: ["bg-ok/15 text-ok border-ok/30", "✓"],
    fail: ["bg-bad/15 text-bad border-bad/30", "✕"],
    warn: ["bg-warn/15 text-warn border-warn/30", "!"],
    na: ["bg-white/[0.04] text-dim border-line", "–"],
  };
  const [c, g] = map[s] ?? map.na;
  return <span aria-label={s} className={cn("grid size-5 shrink-0 place-items-center rounded-md border text-[11px] font-bold", c)}>{g}</span>;
}

export function KV({ k, v, mono }: { k: ReactNode; v: ReactNode; mono?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-line py-2 last:border-0">
      <dt className="shrink-0 text-[12px] text-muted">{k}</dt>
      <dd className={cn("min-w-0 truncate text-right text-[12.5px] text-fg", mono && "font-mono text-[11.5px]")}>{v ?? "–"}</dd>
    </div>
  );
}
