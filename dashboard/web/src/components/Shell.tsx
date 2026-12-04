import { useEffect, useState, type ReactNode } from "react";
import { Command } from "cmdk";
import { Select } from "radix-ui";
import { useQuery } from "@tanstack/react-query";
import {
  Boxes, ChevronDown, ClipboardCheck, FlaskConical, GitBranch, LayoutDashboard, Orbit, Search, ShieldCheck, Table2, Check,
} from "lucide-react";
import { api, runPath, type TasksResp } from "../lib/api";
import { cn, dur, num, pct } from "../lib/format";
import { navigate, useLocation } from "../lib/router";
import { useRun } from "../lib/run";
import { Badge, Kbd } from "./ui";

export const NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard, hint: "Headline numbers + pipeline flow" },
  { to: "/tasks", label: "Task explorer", icon: Table2, hint: "Every minted task, filterable" },
  { to: "/families", label: "Families", icon: GitBranch, hint: "Variation trees by tier" },
  { to: "/calibration", label: "Calibration", icon: FlaskConical, hint: "Solver ladder, IRT, memorisation" },
  { to: "/evidence", label: "Evidence", icon: ShieldCheck, hint: "Different / Reliable / Repeatable" },
  { to: "/review", label: "Review queue", icon: ClipboardCheck, hint: "Expert-in-the-loop decisions" },
  { to: "/galaxy", label: "Task galaxy", icon: Orbit, hint: "3D similarity map" },
] as const;

function isActive(to: string, path: string) {
  if (to === "/") return path === "/";
  return path === to || path.startsWith(to + "/") || (to === "/tasks" && path.startsWith("/task/"));
}

function Logo() {
  return (
    <div className="flex items-center gap-2.5 px-2">
      <div className="relative grid size-8 place-items-center rounded-[10px] bg-gradient-to-br from-ember-2 to-ember shadow-[0_6px_24px_-6px_rgb(255_122_69/0.8)]">
        <svg viewBox="0 0 32 32" className="size-5" aria-hidden><path d="M9 23V9h14v4h-9v2h7v4h-7v4z" fill="#1a0c05" /></svg>
      </div>
      <div className="leading-tight">
        <div className="text-[14px] font-semibold tracking-tight text-fg">ForgeBench</div>
        <div className="text-[10.5px] uppercase tracking-[0.16em] text-dim">proof-carrying tasks</div>
      </div>
    </div>
  );
}

function RunPicker() {
  const { run, runs, setRun } = useRun();
  const list = runs?.runs ?? [];
  if (!list.length) return <Badge tone="warn">no runs found</Badge>;
  const cur = list.find((r) => r.id === run);
  return (
    <Select.Root value={run ?? undefined} onValueChange={setRun}>
      <Select.Trigger aria-label="Select run" className="inline-flex h-9 min-w-0 max-w-[340px] items-center gap-2.5 rounded-lg border border-line-strong bg-white/[0.03] px-3 text-left text-[13px] text-fg hover:bg-white/[0.06]">
        <span className={cn("size-2 shrink-0 rounded-full", cur?.status === "completed" ? "bg-ok shadow-[0_0_10px_#4ade80]" : cur?.status === "crashed" ? "bg-bad" : "bg-warn animate-pulse-soft")} />
        <span className="truncate font-mono text-[12.5px]"><Select.Value /></span>
        <span className="hidden shrink-0 text-[11.5px] text-dim md:inline">{num(cur?.tasks)} tasks</span>
        <ChevronDown size={14} className="shrink-0 text-dim" />
      </Select.Trigger>
      <Select.Portal>
        <Select.Content position="popper" sideOffset={6} className="z-50 max-h-[60vh] min-w-[360px] overflow-hidden rounded-xl border border-line-strong bg-surface-2/95 p-1 shadow-2xl backdrop-blur">
          <Select.Viewport>
            {list.map((r) => (
              <Select.Item key={r.id} value={r.id} className="relative flex cursor-pointer select-none items-center justify-between gap-4 rounded-lg px-3 py-2 text-[13px] text-fg outline-none data-[highlighted]:bg-white/[0.06]">
                <div className="min-w-0">
                  <Select.ItemText><span className="font-mono">{r.id}</span></Select.ItemText>
                  <div className="mt-0.5 text-[11.5px] text-dim">
                    {r.status ?? "unknown"} · {num(r.tasks)} tasks · {pct(r.valid_pct)} valid · {dur(r.duration_s)}
                    {r.profile ? ` · ${r.profile}` : ""}
                  </div>
                </div>
                <Select.ItemIndicator><Check size={14} className="text-ember-2" /></Select.ItemIndicator>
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
  return (
    <Command.Dialog
      open={open}
      onOpenChange={setOpen}
      label="Command palette"
      overlayClassName="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm"
      contentClassName="fixed left-1/2 top-[14vh] z-50 w-[min(680px,92vw)] -translate-x-1/2 overflow-hidden rounded-2xl border border-line-strong bg-surface-2/95 shadow-[0_40px_120px_-20px_rgb(0_0_0/0.8)] backdrop-blur-xl"
    >
      <div className="flex items-center gap-3 border-b border-line px-4">
        <Search size={16} className="text-dim" />
        <Command.Input autoFocus placeholder="Jump to a task, page or run…" className="h-12 flex-1 bg-transparent text-[14px] text-fg outline-none placeholder:text-dim" />
        <Kbd>esc</Kbd>
      </div>
      <Command.List className="max-h-[56vh] overflow-y-auto p-1.5">
        <Command.Empty className="px-4 py-8 text-center text-[13px] text-dim">No match.</Command.Empty>
        <Command.Group heading="Pages">
          {NAV.map((n) => (
            <Command.Item key={n.to} value={`page ${n.label} ${n.hint}`} onSelect={() => go(n.to)} className="flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-[13px] text-muted">
              <n.icon size={15} className="text-ember-2" />
              <span className="text-fg">{n.label}</span>
              <span className="ml-auto text-[11.5px] text-dim">{n.hint}</span>
            </Command.Item>
          ))}
        </Command.Group>
        {(runs?.runs?.length ?? 0) > 1 && (
          <Command.Group heading="Runs">
            {runs!.runs.map((r) => (
              <Command.Item key={r.id} value={`run ${r.id}`} onSelect={() => { setRun(r.id); setOpen(false); }} className="flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-[13px] text-muted">
                <Boxes size={15} className="text-proof" />
                <span className="font-mono text-fg">{r.id}</span>
                <span className="ml-auto text-[11.5px] text-dim">{num(r.tasks)} tasks</span>
              </Command.Item>
            ))}
          </Command.Group>
        )}
        <Command.Group heading={`Tasks${tasks.data ? ` · ${tasks.data.total}` : ""}`}>
          {tasks.isLoading && <div className="px-3 py-2 text-[12px] text-dim">loading tasks…</div>}
          {(tasks.data?.items ?? []).slice(0, 2000).map((t) => (
            <Command.Item key={t.id} value={`${t.id} ${t.title ?? ""} ${t.kind ?? ""} ${t.bug_type ?? ""} ${t.tier ?? ""}`} onSelect={() => go(`/task/${encodeURIComponent(t.id)}`)} className="flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-[13px] text-muted">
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

export function Shell({ children }: { children: ReactNode }) {
  const { path } = useLocation();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((v) => !v);
      } else if (e.key === "/" && !(e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement)) {
        e.preventDefault();
        setOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return (
    <div className="relative min-h-full">
      <div className="backdrop" aria-hidden />
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-ember focus:px-3 focus:py-2 focus:text-black">Skip to content</a>
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-[232px] flex-col border-r border-line bg-surface/70 px-3 py-5 backdrop-blur-xl lg:flex">
        <Logo />
        <nav aria-label="Main" className="mt-8 flex flex-col gap-0.5">
          {NAV.map((n) => {
            const active = isActive(n.to, path);
            return (
              <a
                key={n.to}
                href={n.to}
                onClick={(e) => { e.preventDefault(); navigate(n.to); }}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "group relative flex h-9 items-center gap-3 rounded-lg px-3 text-[13px] transition-colors",
                  active ? "bg-white/[0.06] text-fg" : "text-muted hover:bg-white/[0.03] hover:text-fg",
                )}
              >
                {active && <span className="absolute left-0 top-2 bottom-2 w-[2px] rounded-full bg-gradient-to-b from-ember-2 to-ember shadow-[0_0_12px_#ff7a45]" />}
                <n.icon size={16} className={active ? "text-ember-2" : "text-dim group-hover:text-muted"} />
                {n.label}
              </a>
            );
          })}
        </nav>
        <div className="mt-auto space-y-3 px-2">
          <button type="button" onClick={() => setOpen(true)} className="flex w-full items-center gap-2 rounded-lg border border-line bg-white/[0.02] px-3 py-2 text-left text-[12px] text-dim hover:text-muted">
            <Search size={13} /> Quick jump <span className="ml-auto flex gap-1"><Kbd>Ctrl</Kbd><Kbd>K</Kbd></span>
          </button>
          <p className="text-[10.5px] leading-relaxed text-dim">Every task ships with a validity certificate. Data is read live from the run folder.</p>
        </div>
      </aside>
      <div className="relative z-10 lg:pl-[232px]">
        <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-line bg-bg/70 px-4 backdrop-blur-xl md:px-8">
          <div className="lg:hidden"><Logo /></div>
          <nav aria-label="Pages" className="flex gap-1 overflow-x-auto lg:hidden">
            {NAV.map((n) => (
              <a key={n.to} href={n.to} onClick={(e) => { e.preventDefault(); navigate(n.to); }} aria-label={n.label} className={cn("grid size-8 place-items-center rounded-lg", isActive(n.to, path) ? "bg-white/[0.08] text-ember-2" : "text-dim")}>
                <n.icon size={15} />
              </a>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-2.5">
            <button type="button" onClick={() => setOpen(true)} className="hidden h-9 w-[260px] items-center gap-2 rounded-lg border border-line bg-white/[0.02] px-3 text-[12.5px] text-dim hover:border-line-strong hover:text-muted md:flex">
              <Search size={14} /> Search tasks, pages… <span className="ml-auto flex gap-1"><Kbd>Ctrl</Kbd><Kbd>K</Kbd></span>
            </button>
            <RunPicker />
          </div>
        </header>
        <main id="main" className="mx-auto w-full max-w-[1480px] px-4 pb-16 pt-7 md:px-8">{children}</main>
      </div>
      <Palette open={open} setOpen={setOpen} />
    </div>
  );
}
