import { useMemo, useState } from "react";
import { Background, BackgroundVariant, Controls, Handle, MarkerType, MiniMap, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import { GitBranch, Search } from "lucide-react";
import type { FamiliesResp, FamilyNode, FamilyTree } from "../lib/api";
import { useRunQuery } from "../lib/queries";
import { navigate, setParam, useLocation } from "../lib/router";
import { cn, isNum, num, pct, TIER_COLOR, tierColor } from "../lib/format";
import { Badge, Card, Empty, ErrorBox, PageHeader, Skeleton } from "../components/ui";

type TaskNodeData = { n: FamilyNode; color: string };

function TaskNode({ data }: NodeProps<Node<TaskNodeData>>) {
  const { n, color } = data;
  const bad = !n.valid && n.status !== "exported";
  return (
    <div className={cn("w-[230px] rounded-[3px] border bg-surface-2/95 px-3 py-2.5 shadow-[0_12px_32px_-12px_rgb(0_0_0/0.8)] backdrop-blur transition-transform hover:-translate-y-0.5", n.is_root ? "ring-1 ring-proof/40" : "")} style={{ borderColor: `${color}66`, boxShadow: `0 0 0 1px ${color}22, 0 14px 40px -16px ${color}55` }}>
      <Handle type="target" position={Position.Top} className="!size-2 !border-0" style={{ background: color }} />
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-[10.5px] font-medium uppercase tracking-wider" style={{ color }}>
          <span className="size-1.5 rounded-full" style={{ background: color }} />
          {n.is_root ? "root" : n.tier ?? "variant"}
        </span>
        <span className={cn("size-2 rounded-full", bad ? "bg-bad" : "bg-ok")} title={bad ? "rejected" : "valid"} />
      </div>
      <div className="mt-1 line-clamp-2 text-[12.5px] font-medium leading-snug text-fg">{n.title ?? n.id}</div>
      {n.variator && <div className="mt-0.5 truncate text-[10.5px] text-muted">{n.variator}</div>}
      <div className="mt-2 flex items-center gap-3 font-mono text-[10.5px] text-dim">
        <span title="mutation score">mut {pct(n.mutation_score)}</span>
        <span title="solver pass rate">solved {pct(n.pass_rate)}</span>
        <span className="ml-auto">{n.id.slice(-8)}</span>
      </div>
      <Handle type="source" position={Position.Bottom} className="!size-2 !border-0" style={{ background: color }} />
    </div>
  );
}
const nodeTypes = { task: TaskNode };

function layout(tree: FamilyTree): { nodes: Node<TaskNodeData>[]; edges: Edge[] } {
  const ns = tree.nodes ?? [];
  const byParent = new Map<string, FamilyNode[]>();
  const ids = new Set(ns.map((n) => n.id));
  const roots: FamilyNode[] = [];
  for (const n of ns) {
    if (n.parent_id && ids.has(n.parent_id) && n.parent_id !== n.id) {
      const arr = byParent.get(n.parent_id) ?? [];
      arr.push(n);
      byParent.set(n.parent_id, arr);
    } else roots.push(n);
  }
  const W = 260, H = 170;
  const pos = new Map<string, { x: number; y: number }>();
  let cursor = 0;
  const seen = new Set<string>();
  const place = (n: FamilyNode, depth: number): number => {
    if (seen.has(n.id)) return pos.get(n.id)?.x ?? 0;
    seen.add(n.id);
    const kids = byParent.get(n.id) ?? [];
    let x: number;
    if (!kids.length) {
      x = cursor;
      cursor += W;
    } else {
      const xs = kids.map((k) => place(k, depth + 1));
      x = (Math.min(...xs) + Math.max(...xs)) / 2;
    }
    pos.set(n.id, { x, y: depth * H });
    return x;
  };
  roots.forEach((r) => place(r, 0));
  const nodes = ns.map<Node<TaskNodeData>>((n) => ({
    id: n.id, type: "task", position: pos.get(n.id) ?? { x: 0, y: 0 },
    data: { n, color: n.is_root ? TIER_COLOR.root : tierColor(n.tier ?? "variant") },
  }));
  const edges = (tree.edges ?? []).filter((e) => ids.has(e.source) && ids.has(e.target)).map<Edge>((e) => {
    const c = tierColor(e.tier ?? "variant");
    return {
      id: e.id, source: e.source, target: e.target, animated: true,
      label: isNum(e.distance) ? `d = ${e.distance.toFixed(2)}` : undefined,
      labelStyle: { fill: "#e8f6ff", fontSize: 11, fontFamily: "JetBrains Mono Variable, monospace" },
      labelBgPadding: [6, 3], labelBgBorderRadius: 6,
      style: { stroke: c, strokeWidth: 1.6, strokeOpacity: 0.8 },
      markerEnd: { type: MarkerType.ArrowClosed, color: c, width: 16, height: 16 },
    };
  });
  return { nodes, edges };
}

export default function Families() {
  const fams = useRunQuery<FamiliesResp>("families", "/families");
  const { params, path } = useLocation();
  const [q, setQ] = useState("");
  const list = useMemo(() => [...(fams.data?.families ?? [])].sort((a, b) => (b.size ?? 0) - (a.size ?? 0) || a.family_id.localeCompare(b.family_id)), [fams.data]);
  const fromPath = path.startsWith("/families/") ? decodeURIComponent(path.slice("/families/".length)) : null;
  const sel = params.get("f") ?? fromPath ?? list.find((f) => (f.variants ?? 0) > 0)?.family_id ?? list[0]?.family_id ?? null;
  const tree = useRunQuery<FamilyTree>("family", `/families/${encodeURIComponent(sel ?? "")}`, { enabled: !!sel });
  const flow = useMemo(() => (tree.data ? layout(tree.data) : null), [tree.data]);
  const shown = list.filter((f) => !q || `${f.family_id} ${f.title ?? ""}`.toLowerCase().includes(q.toLowerCase()));
  const cur = list.find((f) => f.family_id === sel);

  if (fams.error) return <ErrorBox error={fams.error} />;
  return (
    <div>
      <PageHeader eyebrow="Variation families" subtitle="Each seed task grows a family of rewritten variants, and every variant must pass the same proof gate again." title={<>One task, <span className="text-muted">many proven variants</span></>}
        right={<div className="flex flex-wrap gap-2">{Object.entries(TIER_COLOR).filter(([k]) => k !== "variant").map(([k, c]) => <Badge key={k} dot={c}>{k}</Badge>)}</div>}>
        Each edge is a variator (surface rewrite, structural refactor, semantic requirement change) labelled with its measured distance from the parent. Every node passed the same proof gate. Click a node to open it.
      </PageHeader>
      <div className="grid gap-5 lg:grid-cols-[300px_1fr]">
        <Card className="flex max-h-[calc(100vh-220px)] min-h-[480px] flex-col overflow-hidden">
          <div className="border-b border-line p-3">
            <div className="relative">
              <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-dim" />
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={`Search ${num(list.length)} families…`} aria-label="Search families" className="h-8 w-full rounded-[3px] border border-line bg-arc/[0.03] pl-8 pr-3 text-[12.5px] text-fg outline-none placeholder:text-dim focus:border-ember/50" />
            </div>
            <div className="mt-2 flex gap-3 text-[11.5px] text-dim">
              <span>{num(fams.data?.with_variants)} with variants</span><span>{num(fams.data?.variants)} variants</span><span>mean size {num(fams.data?.mean_size, 1)}</span>
            </div>
          </div>
          <ul className="flex-1 overflow-y-auto p-2" aria-label="Families">
            {fams.isLoading && <Skeleton className="h-60" />}
            {shown.map((f) => (
              <li key={f.family_id}>
                <button type="button" aria-current={f.family_id === sel} onClick={() => setParam("f", f.family_id)} className={cn("w-full rounded-[3px] px-3 py-2 text-left transition-colors", f.family_id === sel ? "bg-arc/[0.07]" : "hover:bg-arc/[0.03]")}>
                  <div className="truncate text-[12.5px] text-fg">{f.title ?? f.family_id}</div>
                  <div className="mt-1 flex items-center gap-2">
                    <span className="font-mono text-[10.5px] text-dim">{num(f.size)} tasks</span>
                    <span className="flex h-1.5 flex-1 overflow-hidden rounded-full bg-arc/[0.05]">
                      {Object.entries(f.tiers ?? {}).map(([t, n]) => <span key={t} style={{ width: `${(n / Math.max(1, f.size ?? 1)) * 100}%`, background: t === "root" ? TIER_COLOR.root : tierColor(t) }} />)}
                    </span>
                    {isNum(f.mean_distance) && <span className="font-mono text-[10.5px] text-dim">avg d {f.mean_distance.toFixed(2)}</span>}
                  </div>
                </button>
              </li>
            ))}
            {!fams.isLoading && shown.length === 0 && <Empty title="No families" />}
          </ul>
        </Card>
        <Card data-tour="family-tree" className="relative h-[calc(100vh-220px)] min-h-[480px] overflow-hidden">
          {cur && (
            <div className="absolute left-4 top-4 z-10 max-w-[60%] rounded-[3px] border border-line bg-surface/85 px-3.5 py-2.5 backdrop-blur">
              <div className="flex items-center gap-2 text-[11px] uppercase tracking-wider text-dim"><GitBranch size={12} /> family</div>
              <div className="mt-0.5 truncate text-[13.5px] font-medium text-fg">{cur.title ?? cur.family_id}</div>
              <div className="mt-0.5 font-mono text-[11px] text-dim">{cur.family_id} · {num(cur.size)} tasks · depth {num(tree.data?.depth)}</div>
            </div>
          )}
          {tree.isLoading && <div className="p-6"><Skeleton className="h-[420px]" /></div>}
          {tree.error && <div className="p-6"><ErrorBox error={tree.error} /></div>}
          {!sel && !fams.isLoading && <Empty title="This run has no families" />}
          {flow && (
            <ReactFlow
              key={sel ?? ""}
              nodes={flow.nodes}
              edges={flow.edges}
              nodeTypes={nodeTypes}
              fitView
              fitViewOptions={{ padding: 0.25, maxZoom: 1.1 }}
              minZoom={0.2}
              nodesConnectable={false}
              nodesDraggable
              onNodeClick={(_, n) => navigate(`/task/${encodeURIComponent(n.id)}`)}
              proOptions={{ hideAttribution: true }}
              colorMode="dark"
            >
              <Background variant={BackgroundVariant.Dots} gap={22} size={1.2} color="rgb(59 232 255 / 0.08)" />
              <Controls showInteractive={false} position="bottom-right" />
              {flow.nodes.length > 6 && <MiniMap pannable zoomable nodeColor={(n) => (n.data as TaskNodeData).color} maskColor="rgb(6 7 11 / 0.7)" position="bottom-left" />}
            </ReactFlow>
          )}
        </Card>
      </div>
    </div>
  );
}
