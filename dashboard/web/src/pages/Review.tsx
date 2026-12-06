import { useEffect, useMemo, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { AnimatePresence, motion } from "motion/react";
import { ArrowUpRight, Download, History, Lightbulb } from "lucide-react";
import { runPath, type ReviewItem, type ReviewResp, type TaskDetail } from "../lib/api";
import { useRunQuery } from "../lib/queries";
import { useRun } from "../lib/run";
import { navigate } from "../lib/router";
import { cn, num, pct, tierColor, when } from "../lib/format";
import { Badge, Button, Card, CardHeader, Empty, ErrorBox, Kbd, PageHeader, Skeleton, StateIcon } from "../components/ui";
import { DECISION_UI, ReviewActions, useReview } from "../components/ReviewActions";

const VIEWS = [
  { v: "pending", label: "Pending" },
  { v: "flag", label: "Needs fix" },
  { v: "approve", label: "Accepted" },
  { v: "reject", label: "Rejected" },
  { v: "all", label: "All" },
] as const;
type View = (typeof VIEWS)[number]["v"];

function Preview({ item }: { item: ReviewItem }) {
  const q = useRunQuery<TaskDetail>("task", `/tasks/${encodeURIComponent(item.id)}`);
  const d = q.data;
  return (
    <div className="space-y-4">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          {item.kind && <Badge>{item.kind}</Badge>}
          {item.difficulty && <Badge>{item.difficulty}</Badge>}
          {(item.tier || item.origin === "variant") && <Badge dot={tierColor(item.tier ?? "variant")}>{item.tier ?? "variant"}</Badge>}
          <span className="font-mono text-[11px] text-dim">{item.id}</span>
        </div>
        <h2 className="mt-2 text-[19px] font-semibold leading-snug tracking-tight">{item.title ?? item.id}</h2>
        <button type="button" onClick={() => navigate(`/task/${encodeURIComponent(item.id)}`)} className="mt-1 inline-flex items-center gap-1 text-[12px] text-ember-2 hover:underline">open full task <ArrowUpRight size={12} /></button>
      </div>
      {(item.hints ?? []).length > 0 && (
        <div className="rounded-[3px] border border-warn/25 bg-warn/[0.05] p-3">
          <div className="mb-1 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-warn"><Lightbulb size={12} /> why it is in the queue</div>
          <ul className="space-y-0.5">{item.hints!.map((h) => <li key={h} className="text-[12.5px] text-fg/90">• {h}</li>)}</ul>
        </div>
      )}
      <div className="grid grid-cols-3 gap-3 text-center">
        {[["mutation", pct(item.mutation_score)], ["solved", pct(item.pass_rate)], ["tests", num(item.n_tests)]].map(([k, v]) => (
          <div key={k} className="rounded-[3px] border border-line bg-arc/[0.02] py-2.5"><div className="text-[18px] font-semibold tnum">{v}</div><div className="text-[10.5px] uppercase tracking-wider text-dim">{k}</div></div>
        ))}
      </div>
      {!d ? <Skeleton className="h-40" /> : (
        <>
          <ul className="space-y-1">
            {(d.checks ?? []).slice(0, 9).map((c) => (
              <li key={c.key} className="flex items-center gap-2 text-[12px]"><StateIcon state={c.state} /><span className="truncate text-muted">{c.label ?? c.key}</span></li>
            ))}
          </ul>
          <div className="prose-fb max-h-56 overflow-auto rounded-[3px] border border-line bg-black/20 px-4 py-2 text-[13px]">
            <Markdown remarkPlugins={[remarkGfm]}>{String(d.task?.prompt ?? "").slice(0, 3000)}</Markdown>
          </div>
        </>
      )}
    </div>
  );
}

export default function Review() {
  const q = useRunQuery<ReviewResp>("review", "/review");
  const { run } = useRun();
  const [view, setView] = useState<View>("pending");
  const [selId, setSelId] = useState<string | null>(null);
  const m = useReview();
  const queue = q.data?.queue ?? [];
  const items = useMemo(() => queue.filter((i) => (view === "all" ? true : view === "pending" ? !i.decision : i.decision === view)), [queue, view]);
  const sel = items.find((i) => i.id === selId) ?? items[0] ?? null;
  const c = q.data?.counts ?? {};
  const decided = c.decided ?? 0;
  const total = c.total ?? queue.length;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement || e.metaKey || e.ctrlKey || e.altKey) return;
      if (!sel) return;
      const idx = items.findIndex((i) => i.id === sel.id);
      if (e.key === "j" || e.key === "ArrowDown") { e.preventDefault(); setSelId(items[Math.min(items.length - 1, idx + 1)]?.id ?? null); }
      if (e.key === "k" || e.key === "ArrowUp") { e.preventDefault(); setSelId(items[Math.max(0, idx - 1)]?.id ?? null); }
      for (const [d, ui] of Object.entries(DECISION_UI)) {
        if (e.key === ui.key) {
          e.preventDefault();
          m.mutate({ task_id: sel.id, decision: d as keyof typeof DECISION_UI });
          setSelId(items[idx + 1]?.id ?? null);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [items, sel, m]);

  if (q.error) return <ErrorBox error={q.error} />;
  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Expert in the loop"
        subtitle="A human expert sees the riskiest tasks first and accepts, flags or rejects each one."
        title={<>Review queue <span className="text-muted">· the riskiest tasks first</span></>}
        right={<a href={runPath(run ?? "", "/review/approved.jsonl")} download><Button variant="outline"><Download size={14} /> approved.jsonl</Button></a>}
      >
        Tasks are ranked by risk signals (weak tests, unmapped criteria, near-duplicates, all solvers failing). Accept, reject or mark "needs fix" with a note; every decision is appended to <code className="text-ember-2">review.jsonl</code> in the run folder. Keys: <Kbd>j</Kbd>/<Kbd>k</Kbd> move, <Kbd>a</Kbd> accept, <Kbd>f</Kbd> needs fix, <Kbd>r</Kbd> reject.
      </PageHeader>

      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        {[["Accepted", c.approved, "#46f2a0"], ["Needs fix", c.flagged, "#ffb547"], ["Rejected", c.rejected, "#ff4d57"], ["Pending", c.pending, "#8aa3b5"]].map(([l, v, col]) => (
          <div key={String(l)} className="card px-4 py-3">
            <div className="flex items-center gap-2 text-[11px] font-medium uppercase tracking-[0.1em] text-muted"><span className="size-1.5 rounded-full" style={{ background: String(col) }} />{l}</div>
            <div className="mt-1 text-[24px] font-semibold tnum">{num(v as number)}</div>
          </div>
        ))}
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-arc/[0.05]" role="progressbar" aria-valuenow={decided} aria-valuemax={total} aria-label="Review progress">
        <div className="flex h-full">
          <motion.div className="bg-ok" animate={{ width: `${((c.approved ?? 0) / Math.max(1, total)) * 100}%` }} />
          <motion.div className="bg-warn" animate={{ width: `${((c.flagged ?? 0) / Math.max(1, total)) * 100}%` }} />
          <motion.div className="bg-bad" animate={{ width: `${((c.rejected ?? 0) / Math.max(1, total)) * 100}%` }} />
        </div>
      </div>

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_460px]">
        <Card className="overflow-hidden">
          <div role="tablist" aria-label="Queue filter" className="flex gap-1 border-b border-line px-3 pt-2">
            {VIEWS.map((v) => {
              const n = v.v === "all" ? queue.length : v.v === "pending" ? queue.filter((i) => !i.decision).length : queue.filter((i) => i.decision === v.v).length;
              return (
                <button key={v.v} role="tab" aria-selected={view === v.v} type="button" onClick={() => setView(v.v)} className={cn("relative h-9 px-3 text-[12.5px]", view === v.v ? "text-fg after:absolute after:inset-x-2 after:-bottom-px after:h-[2px] after:bg-ember" : "text-muted hover:text-fg")}>
                  {v.label} <span className="font-mono text-[10.5px] text-dim">{n}</span>
                </button>
              );
            })}
          </div>
          <ul className="max-h-[calc(100vh-380px)] min-h-[420px] overflow-y-auto p-2" aria-label="Queue">
            {q.isLoading && <Skeleton className="h-64" />}
            {!q.isLoading && items.length === 0 && <Empty title={view === "pending" ? "Queue is clear" : "Nothing here"} hint={view === "pending" ? "Every task has a decision. Download approved.jsonl above." : undefined} />}
            <AnimatePresence initial={false}>
              {items.map((i) => {
                const on = sel?.id === i.id;
                const ui = i.decision && i.decision in DECISION_UI ? DECISION_UI[i.decision as keyof typeof DECISION_UI] : null;
                return (
                  <motion.li key={i.id} layout initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0, x: 30 }}>
                    <button type="button" onClick={() => setSelId(i.id)} aria-current={on} className={cn("flex w-full items-center gap-3 rounded-[3px] px-3 py-2.5 text-left transition-colors", on ? "bg-arc/[0.07]" : "hover:bg-arc/[0.03]")}>
                      <span className="w-9 shrink-0 text-center font-mono text-[11px] tnum text-dim" title="risk priority">{num(i.priority, 1)}</span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13px] text-fg">{i.title ?? i.id}</span>
                        <span className="block truncate text-[11px] text-dim">{(i.hints ?? []).join(" · ") || "no risk signals"}</span>
                      </span>
                      {ui ? <span className={cn("inline-flex items-center gap-1 rounded-[3px] border px-2 py-0.5 text-[11px]", ui.cls, ui.on)}><ui.icon size={11} />{ui.label}</span> : <span className="text-[11px] text-dim">pending</span>}
                    </button>
                  </motion.li>
                );
              })}
            </AnimatePresence>
          </ul>
        </Card>
        <div className="space-y-5">
          <Card>
            <div className="p-5">
              {sel ? (
                <div className="space-y-5">
                  <Preview item={sel} />
                  <div className="border-t border-line pt-4">
                    <div className="mb-2 text-[11px] font-medium uppercase tracking-[0.1em] text-dim">your decision</div>
                    <ReviewActions key={sel.id} taskId={sel.id} current={sel.decision} />
                  </div>
                </div>
              ) : <Empty title="Select a task" />}
            </div>
          </Card>
          <Card>
            <CardHeader icon={<History size={16} />} title="Decision log" subtitle={`appended to ${q.data?.file ?? "review.jsonl"}`} />
            <ul className="max-h-64 space-y-1 overflow-y-auto px-5 pb-4">
              {(q.data?.history ?? []).length === 0 && <li className="text-[12px] text-dim">No decisions yet.</li>}
              {[...(q.data?.history ?? [])].reverse().slice(0, 50).map((h, idx) => (
                <li key={idx} className="flex items-center gap-2 text-[12px]">
                  <span className="w-28 shrink-0 font-mono text-[10.5px] text-dim">{when(h.ts ?? h.at)}</span>
                  <Badge tone={h.decision === "approve" ? "ok" : h.decision === "reject" ? "bad" : h.decision === "flag" ? "warn" : "neutral"}>{h.decision === "flag" ? "needs fix" : h.decision === "approve" ? "accepted" : h.decision}</Badge>
                  <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-muted">{h.task_id}</span>
                  {h.note && <span className="max-w-[40%] truncate text-[11px] text-dim" title={h.note}>“{h.note}”</span>}
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </div>
  );
}
