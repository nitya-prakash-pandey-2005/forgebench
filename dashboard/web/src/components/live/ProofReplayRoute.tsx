// /proof/:id deep link: the live proof replay for one task of the current run (handy for demos).
import { ArrowLeft } from "lucide-react";
import { navigate } from "../../lib/router";
import { useRun } from "../../lib/run";
import { useRunQuery } from "../../lib/queries";
import { Button, PageHeader } from "../ui";
import { ProofReplay } from "./ProofReplay";

export default function ProofReplayRoute({ id }: { id: string }) {
  const { run } = useRun();
  const task = useRunQuery<{ task?: { title?: string }; title?: string }>(`task-${id}`, `/tasks/${encodeURIComponent(id)}`);
  const title = task.data?.task?.title ?? task.data?.title;
  return (
    <div>
      <PageHeader
        eyebrow="Proof replay"
        title={<>Don't trust the badge. <span className="text-gold">Re-run the proof.</span></>}
        subtitle={title ? `${title} (${id})` : id}
        right={<Button variant="outline" onClick={() => navigate(`/task/${encodeURIComponent(id)}`)}><ArrowLeft aria-hidden className="size-4" /> Task details</Button>}
      >
        The certificate stored with this task is checked again from scratch, on this machine, while you watch.
      </PageHeader>
      {run && <ProofReplay runId={run} taskId={id} />}
    </div>
  );
}
