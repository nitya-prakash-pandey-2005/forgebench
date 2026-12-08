import { useEffect, useState, type ReactNode } from "react";
import { Command } from "cmdk";
import { Select } from "radix-ui";
import { useQuery } from "@tanstack/react-query";
import {
  Boxes, Bot, ChevronDown, ClipboardCheck, Compass, Flame, FlaskConical, GitBranch, LayoutDashboard, Orbit, PackageOpen, Search, ShieldCheck, Table2, Check, Wand2,
} from "lucide-react";
import { api, runPath, type TasksResp } from "../lib/api";
import { cn, dur, num, pct } from "../lib/format";
import { navigate, useLocation } from "../lib/router";
import { useRun } from "../lib/run";
import { Badge, Kbd } from "./ui";
import { BootSequence, HudChip } from "./hud";

/** Main navigation. `group` drives the rail section labels. Routes for /forge, /studio and /builder are added by
 *  the LIVE and JARVIS agents in App.tsx. */
export const NAV = [
  { to: "/", short: "Home", label: "Overview", icon: LayoutDashboard, hint: "Headline proof numbers + pipeline", group: "Mission" },
  { to: "/evidence", short: "Evidence", label: "Evidence", icon: ShieldCheck, hint: "Different / Reliable / Repeatable", group: "Mission" },
  { to: "/forge", short: "Forge", label: "Live forge", icon: Flame, hint: "Run the factory live and watch every proof", group: "Live" },
  { to: "/studio", short: "Studio", label: "Task studio", icon: Wand2, hint: "Mint one custom task on demand", group: "Live" },
  { to: "/tasks", short: "Tasks", label: "Task explorer", icon: Table2, hint: "Every minted task, filterable", group: "Dataset" },
  { to: "/families", short: "Families", label: "Families", icon: GitBranch, hint: "Variation trees by tier", group: "Dataset" },
  { to: "/galaxy", short: "Galaxy", label: "Task galaxy", icon: Orbit, hint: "3D similarity map", group: "Dataset" },
  { to: "/builder", short: "Builder", label: "Dataset builder", icon: PackageOpen, hint: "Filter, inspect and export a subset", group: "Dataset" },
  { to: "/calibration", short: "Calibrate", label: "Calibration", icon: FlaskConical, hint: "Solver ladder, IRT, memorisation", group: "Evaluate AI" },
  { to: "/review", short: "Review", label: "Review queue", icon: ClipboardCheck, hint: "Expert-in-the-loop decisions", group: "Evaluate AI" },
] as const;

function isActive(to: string, path: string) {
  if (to === "/") return path === "/";
  return path === to || path.startsWith(to + "/") || (to === "/tasks" && path.startsWith("/task/"));
}

/** Mini arc-reactor logo mark. */
function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="-20 -20 40 40" className={cn("size-9", className)} aria-hidden>
      <circle r="18" fill="none" stroke="var(--arc)" strokeOpacity=".45" strokeDasharray="2 3" className="hud-spin" style={{ ["--spin" as string]: "20s" }} />
      <circle r="14" fill="none" stroke="var(--gold)" strokeWidth="2.2" strokeDasharray="16 6" className="hud-spin-rev" style={{ ["--spin" as string]: "12s" }} />
      <circle r="9" fill="rgb(59 232 255 / .18)" stroke="var(--arc)" strokeWidth="1.2" />
      <path d="M-4 5V-5h8v2.4h-5v1.4h4v2.4h-4V5z" fill="var(--arc-soft)" />
    </svg>
  );
}

function Logo() {
  return (
    <a href="/" onClick={(e) => { e.preventDefault(); navigate("/"); }} className="flex items-center gap-2.5" aria-label="FORGE OS home">
      <LogoMark />
      <div className="leading-none">
        <div className="font-display text-[17px] font-extrabold tracking-[0.04em] text-fg">FORGE<span className="text-gold">OS</span></div>
        <div className="hud-label mt-1 hidden text-[10px] text-dim sm:block">ForgeBench · proof-carrying tasks</div>
      </div>
    </a>
  );
}

function RunPicker() {
  const { run, runs, setRun } = useRun();
  const list = runs?.runs ?? [];
  if (!list.length) return <Badge tone="warn">no runs found</Badge>;
  const cur = list.find((r) => r.id === run);
  return (
    <Select.Root value={run ?? undefined} onValueChange={setRun}>
      <Select.Trigger aria-label="Select run" className="hud-btn-clip inline-flex h-9 min-w-0 max-w-[300px] items-center gap-2.5 border border-line-strong bg-[rgb(59_232_255/0.05)] px-3 text-left text-[13px] text-fg transition-colors hover:border-arc hover:bg-[rgb(59_232_255/0.1)]">
        <span className="hud-label hidden text-[10.5px] text-arc sm:inline">RUN</span>
        <span className={cn("size-2 shrink-0 rounded-full", cur?.status === "completed" ? "bg-ok shadow-[0_0_10px_var(--ok)]" : cur?.status === "crashed" ? "bg-bad" : "bg-warn animate-pulse-soft")} />
        <span className="truncate font-mono text-[12.5px]"><Select.Value /></span>
        <ChevronDown size={14} className="shrink-0 text-dim" />
      </Select.Trigger>
      <Select.Portal>
        <Select.Content position="popper" sideOffset={6} className="z-50 max-h-[60vh] min-w-[340px] overflow-hidden border border-line-strong bg-surface-2/95 p-1 shadow-2xl backdrop-blur">
          <Select.Viewport>
            {list.map((r) => (
              <Select.Item key={r.id} value={r.id} className="relative flex cursor-pointer select-none items-center justify-between gap-4 px-3 py-2 text-[13px] text-fg outline-none data-[highlighted]:bg-[rgb(59_232_255/0.08)]">
                <div className="min-w-0">
                  <Select.ItemText><span className="font-mono">{r.id}</span></Select.ItemText>
                  <div className="mt-0.5 text-[11.5px] text-dim">
                    {r.status ?? "unknown"} · {num(r.tasks)} tasks · {pct(r.valid_pct)} valid · {dur(r.duration_s)}
                    {r.profile ? ` · ${r.profile}` : ""}
                  </div>
                </div>
                <Select.ItemIndicator><Check size={14} className="text-gold" /></Select.ItemIndicator>
              </Select.Item>
            ))}
          </Select.Viewport>
        </Select.Content>
      </Select.Portal>
    </Select.Root>
  );
}

function Palette({ open, setOpen }: { open: boolean; setOpen: (v: boolean) => void }) {
  const { run, runs, setRun } = useRun();
  const tasks = useQuery({ queryKey: ["palette-tasks", run], queryFn: () => api<TasksResp>(runPath(run as string, "/tasks?limit=0")), enabled: open && !!run, staleTime: 60_000 });
  const go = (to: string) => {
    setOpen(false);
    navigate(to);
  };
  const fire = (name: string) => {
    setOpen(false);
    window.dispatchEvent(new CustomEvent(name));
  };
  const item = "flex cursor-pointer items-center gap-3 px-3 py-2 text-[13px] text-muted";
  return (
    <Command.Dialog
      open={open}
      onOpenChange={setOpen}
      label="Command palette"
      overlayClassName="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm"
      contentClassName="hud-btn-clip fixed border border-line-strong bg-surface-2/95 backdrop-blur-xl left-1/2 top-[14vh] z-50 w-[min(680px,92vw)] -translate-x-1/2 overflow-hidden shadow-[0_40px_120px_-20px_rgb(0_0_0/0.8)]"
    >
      <div className="flex items-center gap-3 border-b border-line px-4">
        <Search size={16} className="text-arc" />
        <Command.Input autoFocus placeholder="Jump to a task, page or run…" className="h-12 flex-1 bg-transparent text-[14px] text-fg outline-none placeholder:text-dim" />
        <Kbd>esc</Kbd>
      </div>
      <Command.List className="max-h-[56vh] overflow-y-auto p-1.5">
        <Command.Empty className="px-4 py-8 text-center text-[13px] text-dim">No match.</Command.Empty>
        <Command.Group heading="Assistant">
          <Command.Item value="ask forge assistant jarvis question" onSelect={() => fire("jarvis:open")} className={item}>
            <Bot size={15} className="text-gold" /><span className="text-fg">Ask FORGE</span><span className="ml-auto text-[11.5px] text-dim">Ask the assistant about this run</span>
          </Command.Item>
          <Command.Item value="guided tour demo walkthrough" onSelect={() => fire("jarvis:tour")} className={item}>
            <Compass size={15} className="text-gold" /><span className="text-fg">Guided tour</span><span className="ml-auto text-[11.5px] text-dim">A 2-minute walkthrough</span>
          </Command.Item>
          <Command.Item value="welcome intro video screens help" onSelect={() => fire("forgebench:welcome")} className={item}>
            <Compass size={15} className="text-arc" /><span className="text-fg">Welcome &amp; demo video</span><span className="ml-auto text-[11.5px] text-dim">What each screen shows</span>
          </Command.Item>
        </Command.Group>
        <Command.Group heading="Pages">
          {NAV.map((n) => (
            <Command.Item key={n.to} value={`page ${n.label} ${n.hint}`} onSelect={() => go(n.to)} className={item}>
              <n.icon size={15} className="text-arc" />
              <span className="text-fg">{n.label}</span>
              <span className="ml-auto text-[11.5px] text-dim">{n.hint}</span>
            </Command.Item>
          ))}
        </Command.Group>
        {(runs?.runs?.length ?? 0) > 1 && (
          <Command.Group heading="Runs">
            {runs!.runs.map((r) => (
              <Command.Item key={r.id} value={`run ${r.id}`} onSelect={() => { setRun(r.id); setOpen(false); }} className={item}>
                <Boxes size={15} className="text-gold" />
                <span className="font-mono text-fg">{r.id}</span>
                <span className="ml-auto text-[11.5px] text-dim">{num(r.tasks)} tasks</span>
              </Command.Item>
            ))}
          </Command.Group>
        )}
        <Command.Group heading={`Tasks${tasks.data ? ` · ${tasks.data.total}` : ""}`}>
          {tasks.isLoading && <div className="px-3 py-2 text-[12px] text-dim">loading tasks…</div>}
          {(tasks.data?.items ?? []).slice(0, 2000).map((t) => (
            <Command.Item key={t.id} value={`${t.id} ${t.title ?? ""} ${t.kind ?? ""} ${t.bug_type ?? ""} ${t.tier ?? ""}`} onSelect={() => go(`/task/${encodeURIComponent(t.id)}`)} className={item}>
              <span className={cn("size-1.5 shrink-0 rounded-full", t.valid ? "bg-ok" : "bg-bad")} />
              <span className="truncate text-fg">{t.title ?? t.id}</span>
              <span className="ml-auto shrink-0 font-mono text-[11px] text-dim">{t.id}</span>
            </Command.Item>
          ))}
        </Command.Group>
      </Command.List>
    </Command.Dialog>
  );
}

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(t);
  }, []);
  return <span className="font-mono text-[12px] tnum text-muted" aria-label="Local time">{now.toLocaleTimeString("en-GB", { hour12: false })}</span>;
}

/** Live system chips in the top bar, from the selected run's summary. */
function StatusChips() {
  const { run, runs } = useRun();
  const cur = runs?.runs?.find((r) => r.id === run);
  if (!cur) return null;
  const ok = cur.status === "completed";
  return (
    <div className="hidden items-center gap-2 xl:flex" aria-label="System status">
      <HudChip tone={ok ? "ok" : cur.status === "crashed" ? "red" : "warn"} pulse={!ok}>Core {ok ? "online" : cur.status ?? "unknown"}</HudChip>
      <HudChip tone="arc" title="Tasks exported by this run">{num(cur.tasks)} tasks</HudChip>
      <HudChip tone="gold" title="Share of checked candidates that passed the proof gate">{pct(cur.valid_pct)} proven</HudChip>
      {cur.fallbacks_used === 0 && <HudChip tone="ok" title="Every pipeline component was real (no built-in fallbacks)">0 fallbacks</HudChip>}
    </div>
  );
}

function RailLink({ n, path, compact }: { n: (typeof NAV)[number]; path: string; compact?: boolean }) {
  const active = isActive(n.to, path);
  return (
    <a
      href={n.to}
      onClick={(e) => { e.preventDefault(); navigate(n.to); }}
      aria-current={active ? "page" : undefined}
      aria-label={compact ? n.label : undefined}
      title={compact ? n.label : n.hint}
      className={cn(
        "group relative flex items-center gap-3 transition-colors",
        compact ? "h-14 min-w-[68px] shrink-0 flex-col justify-center gap-1 px-1.5" : "h-9 px-3 text-[13px]",
        active ? "bg-[linear-gradient(90deg,rgb(59_232_255/0.16),transparent)] text-fg" : "text-muted hover:bg-[rgb(59_232_255/0.05)] hover:text-fg",
      )}
    >
      {active && <span aria-hidden className={cn("absolute bg-arc shadow-[0_0_12px_var(--arc),0_0_2px_var(--arc)]", compact ? "inset-x-2 top-0 h-[2px]" : "inset-y-1 left-0 w-[2px]")} />}
      <n.icon size={compact ? 17 : 16} className={cn(active ? "text-arc drop-shadow-[0_0_6px_var(--arc)]" : "text-dim group-hover:text-arc/80")} />
      {compact ? <span className="hud-label text-[10px] tracking-[0.08em]">{n.short}</span> : <span className={cn(active && "font-medium")}>{n.label}</span>}
    </a>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const { path } = useLocation();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((v) => !v);
      } else if (e.key === "/" && !(e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement || (e.target as HTMLElement)?.isContentEditable)) {
        e.preventDefault();
        setOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const groups = [...new Set(NAV.map((n) => n.group))];
  return (
    <div className="relative min-h-full">
      <div className="backdrop" aria-hidden />
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:bg-gold focus:px-3 focus:py-2 focus:text-black">Skip to content</a>

      {/* TOP BAR */}
      <header className="fixed inset-x-0 top-0 z-30 flex h-16 items-center gap-3 border-b border-line bg-[rgb(4_7_12/0.82)] px-4 backdrop-blur-xl md:px-6">
        <Logo />
        <span aria-hidden className="mx-2 hidden h-8 w-px bg-line lg:block" />
        <StatusChips />
        <div className="ml-auto flex items-center gap-2.5">
          <button type="button" onClick={() => setOpen(true)} className="hud-btn-clip hidden h-9 w-[250px] items-center gap-2 border border-line bg-[rgb(59_232_255/0.03)] px-3 text-[12.5px] text-dim transition-colors hover:border-line-strong hover:text-muted md:flex">
            <Search size={14} className="text-arc" /> Search tasks, pages… <span className="ml-auto flex gap-1"><Kbd>Ctrl</Kbd><Kbd>K</Kbd></span>
          </button>
          <button type="button" onClick={() => setOpen(true)} aria-label="Open command palette" className="grid size-9 place-items-center border border-line text-arc md:hidden"><Search size={16} /></button>
          <RunPicker />
          <span className="hidden 2xl:inline"><Clock /></span>
        </div>
      </header>

      {/* LEFT RAIL (desktop) */}
      <aside className="fixed bottom-0 left-0 top-16 z-20 hidden w-[224px] flex-col border-r border-line bg-[rgb(5_10_16/0.78)] py-4 backdrop-blur-xl lg:flex">
        <nav aria-label="Main" className="flex flex-col gap-4 overflow-y-auto px-2">
          {groups.map((g) => (
            <div key={g}>
              <div className="hud-label mb-1 px-3 text-[10.5px] text-dim">{g}</div>
              <div className="flex flex-col gap-0.5">
                {NAV.filter((n) => n.group === g).map((n) => <RailLink key={n.to} n={n} path={path} />)}
              </div>
            </div>
          ))}
        </nav>
        <div className="mt-auto space-y-3 px-4 pt-4">
          <button type="button" onClick={() => window.dispatchEvent(new CustomEvent("jarvis:open"))} className="hud-btn-clip flex w-full items-center gap-2 border border-gold/40 bg-gold/[0.07] px-3 py-2 text-left text-[12.5px] text-gold transition-colors hover:bg-gold/[0.14]">
            <Bot size={14} /> Ask FORGE
          </button>
          <p className="text-[11px] leading-relaxed text-dim">Every task ships with a validity certificate. Data is read live from the run folder.</p>
        </div>
      </aside>

      {/* BOTTOM TAB BAR (mobile / tablet) */}
      <nav aria-label="Pages" className="fixed inset-x-0 bottom-0 z-30 flex overflow-x-auto border-t border-line bg-[rgb(4_7_12/0.92)] backdrop-blur-xl lg:hidden" style={{ paddingBottom: "env(safe-area-inset-bottom)" }}>
        {NAV.map((n) => <RailLink key={n.to} n={n} path={path} compact />)}
      </nav>

      <div className="relative z-10 pt-16 lg:pl-[224px]">
        <main id="main" className="mx-auto w-full max-w-[1480px] px-4 pb-24 pt-6 md:px-8 lg:pb-16">{children}</main>
      </div>
      <Palette open={open} setOpen={setOpen} />
      <BootSequence />
    </div>
  );
}
