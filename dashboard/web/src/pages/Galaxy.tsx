import { lazy, Suspense, useMemo, useState } from "react";
import { Orbit } from "lucide-react";
import type { GalaxyResp } from "../lib/api";
import { useRunQuery } from "../lib/queries";
import { num, TIER_COLOR } from "../lib/format";
import { colorAt } from "../components/charts";
import { Badge, Card, Empty, ErrorBox, PageHeader, Skeleton } from "../components/ui";

const GalaxyCanvas = lazy(() => import("../components/GalaxyCanvas"));

function webglOk() {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

export type ColorBy = "kind" | "tier" | "difficulty";

export default function Galaxy() {
  const q = useRunQuery<GalaxyResp>("galaxy", "/galaxy", { staleTime: 120_000 });
  const [colorBy, setColorBy] = useState<ColorBy>("kind");
  const gl = useMemo(webglOk, []);
  const stats = q.data?.stats ?? {};
  const cats = useMemo(() => {
    const vals = [...new Set((q.data?.nodes ?? []).map((n) => String((colorBy === "tier" ? n.tier ?? (n.origin === "variant" ? "variant" : "root") : n[colorBy]) ?? "none")))].sort();
    return vals.map((v, i) => [v, colorBy === "tier" ? TIER_COLOR[v] ?? colorAt(i) : colorAt(i)] as [string, string]);
  }, [q.data, colorBy]);
  if (q.error) return <ErrorBox error={q.error} />;
  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Task galaxy"
        subtitle="Every task is a star: close stars are similar tasks, so clusters show where the dataset is dense."
        title={<>The dataset as a <span className="text-gradient">similarity galaxy</span></>}
        right={
          <div role="radiogroup" aria-label="Colour by" className="flex gap-1 rounded-[3px] border border-line bg-arc/[0.02] p-1">
            {(["kind", "tier", "difficulty"] as ColorBy[]).map((c) => (
              <button key={c} role="radio" aria-checked={colorBy === c} type="button" onClick={() => setColorBy(c)} className={colorBy === c ? "rounded-[3px] bg-arc/[0.08] px-3 py-1 text-[12px] text-fg" : "rounded-[3px] px-3 py-1 text-[12px] text-muted hover:text-fg"}>
                {c}
              </button>
            ))}
          </div>
        }
      >
        Every star is a task; links join a variant to its parent and each task to its nearest lexical neighbours (Jaccard over 5-gram shingles). Tight clusters are families; isolated stars are genuinely different tasks. Drag to orbit, scroll to zoom, click a star to open it.
      </PageHeader>
      <Card className="relative h-[calc(100vh-230px)] min-h-[520px] overflow-hidden">
        <div className="absolute left-4 top-4 z-10 flex flex-wrap gap-2">
          <Badge tone="info">{num(stats.tasks as number)} tasks</Badge>
          <Badge tone="violet">mean Jaccard {num(stats.mean_pairwise_jaccard as number, 3)}</Badge>
          <Badge tone="warn">{num(stats.near_duplicates as number)} tasks with a close twin (mostly their own variants)</Badge>
        </div>
        <div className="absolute bottom-4 left-4 z-10 flex max-w-[70%] flex-wrap gap-2">
          {cats.slice(0, 10).map(([k, c]) => <Badge key={k} dot={c}>{k}</Badge>)}
        </div>
        {!q.data ? (
          <div className="p-6"><Skeleton className="h-[480px]" /></div>
        ) : !(q.data.nodes ?? []).length ? (
          <Empty title="No tasks to plot" />
        ) : !gl ? (
          <Empty icon={<Orbit size={18} />} title="WebGL is not available in this browser" hint="The other pages carry the same information; the galaxy is a visual extra." />
        ) : (
          <Suspense fallback={<div className="grid h-full place-items-center text-[13px] text-dim">loading 3D view…</div>}>
            <GalaxyCanvas data={q.data} colorBy={colorBy} palette={Object.fromEntries(cats)} />
          </Suspense>
        )}
      </Card>
    </div>
  );
}
