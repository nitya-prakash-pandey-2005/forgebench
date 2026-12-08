// Banner for the hosted demo: live features play back real runs recorded on a local machine (see lib/sse.ts).
import { Film } from "lucide-react";
import { cn } from "../../lib/format";
import { RECORDED_REPLAYS, hasRecordedReplay, isRecorded } from "../../lib/sse";

const RECORDED_ON = "8 Dec 2026";

export function RecordedNote({ what, className }: { what: string; className?: string }) {
  if (!isRecorded()) return null;
  return (
    <div role="note" className={cn("mb-4 flex items-start gap-3 border border-gold/40 bg-gold/[0.06] px-4 py-3 text-[13px] leading-snug text-muted", className)}>
      <Film aria-hidden className="mt-0.5 size-4 shrink-0 text-gold" />
      <div>
        <span className="hud-label mr-2 text-gold">Recorded run</span>
        This hosted demo cannot execute code. Press <b className="text-fg">{what}</b> to watch a <b className="text-fg">real run recorded on {RECORDED_ON}</b>,
        played back event by event at the speed it ran. Install ForgeBench locally (README, "Run it") to run it live with your own settings.
      </div>
    </div>
  );
}

/** On the hosted demo: which tasks have a recorded proof replay (links), or nothing when this one has. */
export function RecordedReplayList({ runId, taskId }: { runId: string; taskId: string }) {
  if (!isRecorded() || hasRecordedReplay(runId, taskId)) return null;
  return (
    <div className="mt-3 text-[13px] text-muted">
      No recording for this task. Recorded proof replays:{" "}
      {RECORDED_REPLAYS.map(([r, t], i) => (
        <span key={`${r}-${t}`}>
          {i > 0 && ", "}
          <a className="font-mono text-arc-soft underline-offset-2 hover:underline" href={`/proof/${encodeURIComponent(t)}?run=${encodeURIComponent(r)}`}>{t}</a>
          <span className="text-dim"> ({r})</span>
        </span>
      ))}
      .
    </div>
  );
}
