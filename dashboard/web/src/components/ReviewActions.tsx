import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Eraser, Wrench, X } from "lucide-react";
import { toast } from "sonner";
import { api, runPath } from "../lib/api";
import { useRun } from "../lib/run";
import { cn } from "../lib/format";

export const DECISION_UI = {
  approve: { label: "Accept", icon: Check, cls: "border-ok/35 text-ok hover:bg-ok/10", on: "bg-ok/15 border-ok/60", key: "a" },
  flag: { label: "Needs fix", icon: Wrench, cls: "border-warn/35 text-warn hover:bg-warn/10", on: "bg-warn/15 border-warn/60", key: "f" },
  reject: { label: "Reject", icon: X, cls: "border-bad/35 text-bad hover:bg-bad/10", on: "bg-bad/15 border-bad/60", key: "r" },
} as const;
export type Decision = keyof typeof DECISION_UI | "clear";

export function useReview() {
  const { run } = useRun();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { task_id: string; decision: Decision; note?: string }) =>
      api<{ ok: boolean }>(runPath(run as string, "/review"), { method: "POST", body: JSON.stringify({ ...b, note: b.note ?? "", reviewer: "reviewer" }) }),
    onSuccess: (_d, b) => {
      qc.invalidateQueries({ queryKey: ["review", run] });
      qc.invalidateQueries({ queryKey: ["task", run] });
      qc.invalidateQueries({ queryKey: ["tasks-all", run] });
      qc.invalidateQueries({ queryKey: ["overview", run] });
      const ui = b.decision === "clear" ? null : DECISION_UI[b.decision];
      toast.success(ui ? `${ui.label}: ${b.task_id}` : `Cleared decision for ${b.task_id}`, { description: "Saved to review.jsonl" });
    },
    onError: (e) => toast.error("Could not save the decision", { description: e instanceof Error ? e.message : String(e) }),
  });
}

export function ReviewActions({ taskId, current, compact, withNote = true }: { taskId: string; current?: string | null; compact?: boolean; withNote?: boolean }) {
  const m = useReview();
  const [note, setNote] = useState("");
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {(Object.keys(DECISION_UI) as (keyof typeof DECISION_UI)[]).map((d) => {
          const ui = DECISION_UI[d];
          const on = current === d;
          return (
            <button
              key={d}
              type="button"
              disabled={m.isPending}
              aria-pressed={on}
              onClick={() => m.mutate({ task_id: taskId, decision: d, note })}
              className={cn("inline-flex h-8 items-center gap-1.5 rounded-[3px] border px-3 text-[12.5px] font-medium transition-colors disabled:opacity-50", ui.cls, on && ui.on)}
            >
              <ui.icon size={14} /> {compact ? null : ui.label}
            </button>
          );
        })}
        {current && (
          <button type="button" disabled={m.isPending} onClick={() => m.mutate({ task_id: taskId, decision: "clear", note })} className="inline-flex h-8 items-center gap-1.5 rounded-[3px] px-2.5 text-[12px] text-dim hover:text-muted" aria-label="Clear decision">
            <Eraser size={13} /> {compact ? null : "Clear"}
          </button>
        )}
      </div>
      {withNote && (
        <textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          maxLength={4000}
          rows={2}
          placeholder="Reviewer note (optional, saved with the decision)…"
          aria-label="Reviewer note"
          className="w-full resize-y rounded-[3px] border border-line bg-arc/[0.02] px-3 py-2 text-[12.5px] text-fg outline-none placeholder:text-dim focus:border-ember/50"
        />
      )}
    </div>
  );
}
