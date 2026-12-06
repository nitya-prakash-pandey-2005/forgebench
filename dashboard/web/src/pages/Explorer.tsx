import { useMemo, useRef, useState } from "react";
import { createColumnHelper, flexRender, getCoreRowModel, getSortedRowModel, useReactTable, type SortingState } from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp, FilterX, Search } from "lucide-react";
import type { TaskRow, TasksResp } from "../lib/api";
import { useRunQuery } from "../lib/queries";
import { navigate, setParam, useLocation } from "../lib/router";
import { cn, DIFF_COLOR, isNum, num, pct, tierColor } from "../lib/format";
import { Badge, Button, Card, Empty, ErrorBox, PageHeader, Skeleton } from "../components/ui";

type FacetKey = "status" | "kind" | "generator" | "difficulty" | "tier" | "language" | "domain" | "origin" | "review";
const FACETS: { key: FacetKey; label: string }[] = [
  { key: "status", label: "Validity" },
  { key: "kind", label: "Kind" },
  { key: "generator", label: "Generator" },
  { key: "difficulty", label: "Difficulty" },
  { key: "tier", label: "Variation tier" },
  { key: "origin", label: "Origin" },
  { key: "language", label: "Language" },
  { key: "domain", label: "Domain" },
  { key: "review", label: "Review" },
];
const facetValue = (r: TaskRow, k: FacetKey): string => {
  if (k === "status") return r.valid ? "valid" : r.status === "superseded" ? "superseded" : "rejected";
  if (k === "review") return r.review ?? "pending";
  if (k === "tier") return r.tier ?? (r.origin === "variant" ? "variant" : "root");
  const v = r[k];
  return v === null || v === undefined || v === "" ? "none" : String(v);
};
const haystack = (r: TaskRow) => [r.id, r.title, r.kind, r.bug_type, r.generator, r.family_id, r.variator, r.domain, r.repo, ...(r.tags ?? [])].filter(Boolean).join(" ").toLowerCase();

const REVIEW_TONE: Record<string, "ok" | "bad" | "warn"> = { approve: "ok", reject: "bad", flag: "warn" };
const REVIEW_LABEL: Record<string, string> = { approve: "accepted", reject: "rejected", flag: "needs fix" };

const col = createColumnHelper<TaskRow>();
const columns = [
  col.accessor((r) => (r.valid ? 1 : 0), { id: "valid", header: "", size: 34, cell: (c) => <span className={cn("mx-auto block size-2 rounded-full", c.getValue() ? "bg-ok shadow-[0_0_8px_#46f2a0]" : "bg-bad")} aria-label={c.getValue() ? "valid" : "rejected"} /> }),
  col.accessor((r) => r.title ?? r.id, {
    id: "title", header: "Task", size: 420,
    cell: (c) => (
      <div className="min-w-0">
        <div className="truncate text-[13px] text-fg">{c.getValue()}</div>
        <div className="truncate font-mono text-[11px] text-dim">{c.row.original.id}{c.row.original.bug_type ? ` · ${c.row.original.bug_type}` : ""}</div>
      </div>
    ),
  }),
  col.accessor("kind", { header: "Kind", size: 84, cell: (c) => <span className="text-[12px] text-muted">{c.getValue() ?? "–"}</span> }),
  col.accessor("generator", { header: "Generator", size: 118, cell: (c) => <span className="truncate text-[12px] text-muted">{c.getValue() ?? "–"}</span> }),
  col.accessor("difficulty", {
    header: "Difficulty", size: 104,
    cell: (c) => <span className="inline-flex items-center gap-1.5 text-[12px] text-muted"><span className="size-1.5 rounded-full" style={{ background: DIFF_COLOR[String(c.getValue())] ?? "#2b5266" }} />{c.getValue() ?? "–"}</span>,
  }),
  col.accessor((r) => r.tier ?? (r.origin === "variant" ? "variant" : "root"), {
    id: "tier", header: "Tier", size: 84,
    cell: (c) => <span className="inline-flex items-center gap-1.5 text-[12px] text-muted"><span className="size-1.5 rounded-full" style={{ background: tierColor(c.getValue()) }} />{c.getValue()}</span>,
  }),
  col.accessor("mutation_score", {
    header: "Mutation", size: 108, sortUndefined: "last",
    cell: (c) => {
      const v = c.getValue();
      const r = c.row.original;
      return (
        <div className="flex items-center gap-2">
          <div className="h-1 w-10 overflow-hidden rounded-full bg-arc/[0.07]"><div className="h-full rounded-full" style={{ width: `${(isNum(v) ? v : 0) * 100}%`, background: isNum(v) && v >= 0.8 ? "#f5b83d" : "#2b5266" }} /></div>
          <span className="font-mono text-[11.5px] tnum text-muted">{pct(v)}</span>
          {r.amplified && <span title="hardened by amplification" className="text-[10px] text-warn">▲</span>}
        </div>
      );
    },
  }),
  col.accessor("pass_rate", { header: "Solved", size: 60, sortUndefined: "last", cell: (c) => <span className="font-mono text-[11.5px] tnum text-muted">{pct(c.getValue())}</span> }),
  col.accessor("n_tests", { header: "Tests", size: 48, cell: (c) => <span className="font-mono text-[11.5px] tnum text-muted">{num(c.getValue())}</span> }),
  col.accessor("review", {
    header: "Review", size: 88,
    cell: (c) => {
      const v = c.getValue();
      return v && REVIEW_TONE[v] ? <Badge tone={REVIEW_TONE[v]}>{REVIEW_LABEL[v]}</Badge> : <span className="text-[11.5px] text-dim">pending</span>;
    },
  }),
];

export default function Explorer() {
  const q = useRunQuery<TasksResp>("tasks-all", "/tasks?limit=0");
  const { params } = useLocation();
  const [search, setSearch] = useState(params.get("q") ?? "");
  const [sorting, setSorting] = useState<SortingState>([]);
  const filters = useMemo(() => {
    const f: Partial<Record<FacetKey, Set<string>>> = {};
    for (const { key } of FACETS) {
      const v = params.get(key);
      if (v) f[key] = new Set(v.split(",").filter(Boolean));
    }
    return f;
  }, [params]);
  const rows = q.data?.items ?? [];
  const needle = search.trim().toLowerCase();

  const matches = (r: TaskRow, skip?: FacetKey) => {
    for (const [k, set] of Object.entries(filters) as [FacetKey, Set<string>][]) {
      if (k === skip || !set.size) continue;
      if (!set.has(facetValue(r, k))) return false;
    }
    return !needle || haystack(r).includes(needle);
  };
  const filtered = useMemo(() => rows.filter((r) => matches(r)), [rows, filters, needle]); // eslint-disable-line react-hooks/exhaustive-deps
  const facetCounts = useMemo(() => {
    const out: Partial<Record<FacetKey, [string, number][]>> = {};
    for (const { key } of FACETS) {
      const m = new Map<string, number>();
      for (const r of rows) if (matches(r, key)) m.set(facetValue(r, key), (m.get(facetValue(r, key)) ?? 0) + 1);
      // keep selected values visible even at 0
      for (const v of filters[key] ?? []) if (!m.has(v)) m.set(v, 0);
      out[key] = [...m.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    }
    return out;
  }, [rows, filters, needle]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = (k: FacetKey, v: string) => {
    const cur = new Set(filters[k] ?? []);
    if (cur.has(v)) cur.delete(v);
    else cur.add(v);
    setParam(k, [...cur].join(","));
  };
  const clearAll = () => {
    for (const { key } of FACETS) setParam(key, null);
    setSearch("");
  };
  const anyFilter = Object.values(filters).some((s) => s && s.size) || !!needle;

  const table = useReactTable({ data: filtered, columns, state: { sorting }, onSortingChange: setSorting, getCoreRowModel: getCoreRowModel(), getSortedRowModel: getSortedRowModel(), getRowId: (r) => r.id });
  const tableRows = table.getRowModel().rows;
  const scrollRef = useRef<HTMLDivElement>(null);
  const v = useVirtualizer({ count: tableRows.length, getScrollElement: () => scrollRef.current, estimateSize: () => 52, overscan: 12 });
  const gridTemplate = table.getVisibleLeafColumns().map((c) => (c.id === "title" ? `minmax(200px,1fr)` : `${c.getSize()}px`)).join(" ");

  if (q.error) return <ErrorBox error={q.error} />;
  return (
    <div>
      <PageHeader eyebrow="Task explorer" subtitle="Every task the factory minted, each with its requirements, reference fix, hidden tests and certificate." title={<>Every task, <span className="text-muted">proof attached</span></>} right={<div className="text-[12.5px] text-muted"><span className="font-mono text-fg">{num(filtered.length)}</span> of {num(rows.length)} tasks</div>}>
        Filter by generator, kind, difficulty, tier or validity. Click a row to open its requirements, reference diff, hidden tests and certificate. Press <kbd className="font-mono text-fg">Ctrl K</kbd> to jump anywhere.
      </PageHeader>
      <div className="grid gap-5 lg:grid-cols-[220px_1fr]">
        <aside aria-label="Filters" className="space-y-4">
          <div className="relative">
            <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-dim" />
            <input value={search} onChange={(e) => { setSearch(e.target.value); setParam("q", e.target.value || null); }} placeholder="Search id, title, tag…" aria-label="Search tasks" className="h-9 w-full rounded-[3px] border border-line-strong bg-arc/[0.03] pl-8 pr-3 text-[13px] text-fg outline-none placeholder:text-dim focus:border-ember/50" />
          </div>
          {anyFilter && <Button size="sm" variant="subtle" onClick={clearAll} className="w-full"><FilterX size={13} /> Clear filters</Button>}
          {q.isLoading && <Skeleton className="h-64" />}
          {FACETS.map(({ key, label }) => {
            const vals = facetCounts[key] ?? [];
            if (vals.length <= 1 && !(filters[key]?.size) && (vals[0]?.[0] === "none" || vals.length === 0)) return null;
            return (
              <fieldset key={key} className="card px-3 py-2.5">
                <legend className="sr-only">{label}</legend>
                <div className="mb-1.5 text-[11px] font-medium uppercase tracking-[0.1em] text-dim">{label}</div>
                <div className="space-y-0.5">
                  {vals.slice(0, 12).map(([val, n]) => {
                    const on = filters[key]?.has(val) ?? false;
                    return (
                      <label key={val} className={cn("flex cursor-pointer items-center gap-2 rounded-[3px] px-1.5 py-1 text-[12.5px] hover:bg-arc/[0.04]", on ? "text-fg" : "text-muted", n === 0 && !on && "opacity-50")}>
                        <input type="checkbox" checked={on} onChange={() => toggle(key, val)} className="size-3.5 accent-[#f5b83d]" />
                        {key === "difficulty" && <span className="size-1.5 rounded-full" style={{ background: DIFF_COLOR[val] ?? "#2b5266" }} />}
                        {key === "tier" && <span className="size-1.5 rounded-full" style={{ background: tierColor(val) }} />}
                        <span className="truncate">{val}</span>
                        <span className="ml-auto font-mono text-[11px] tnum text-dim">{n}</span>
                      </label>
                    );
                  })}
                </div>
              </fieldset>
            );
          })}
        </aside>

        <Card className="overflow-hidden">
          <div role="table" aria-label="Tasks" aria-rowcount={tableRows.length} className="min-w-0">
            <div role="rowgroup" className="border-b border-line bg-arc/[0.02]">
              {table.getHeaderGroups().map((hg) => (
                <div role="row" key={hg.id} className="grid items-center gap-2.5 px-4" style={{ gridTemplateColumns: gridTemplate }}>
                  {hg.headers.map((h) => {
                    const s = h.column.getIsSorted();
                    return (
                      <div role="columnheader" key={h.id} aria-sort={s === "asc" ? "ascending" : s === "desc" ? "descending" : "none"}>
                        {h.isPlaceholder || !h.column.columnDef.header ? null : (
                          <button type="button" onClick={h.column.getToggleSortingHandler()} className="flex h-10 items-center gap-1 text-[11px] font-medium uppercase tracking-[0.08em] text-dim hover:text-muted">
                            {flexRender(h.column.columnDef.header, h.getContext())}
                            {s === "asc" ? <ArrowUp size={11} /> : s === "desc" ? <ArrowDown size={11} /> : null}
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
            <div ref={scrollRef} role="rowgroup" className="relative overflow-auto" style={{ height: "calc(100vh - 290px)", minHeight: 420 }}>
              {q.isLoading ? (
                <div className="space-y-2 p-4">{Array.from({ length: 10 }, (_, i) => <Skeleton key={i} className="h-10" />)}</div>
              ) : tableRows.length === 0 ? (
                <Empty title="No task matches these filters" hint={anyFilter ? "Clear a filter or the search box." : "This run has no tasks yet."} />
              ) : (
                <div style={{ height: v.getTotalSize(), position: "relative" }}>
                  {v.getVirtualItems().map((vi) => {
                    const row = tableRows[vi.index];
                    const open = () => navigate(`/task/${encodeURIComponent(row.original.id)}`);
                    return (
                      <div
                        role="row"
                        key={row.id}
                        tabIndex={0}
                        aria-rowindex={vi.index + 1}
                        onClick={open}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") open();
                          if (e.key === "ArrowDown") (e.currentTarget.nextElementSibling as HTMLElement | null)?.focus();
                          if (e.key === "ArrowUp") (e.currentTarget.previousElementSibling as HTMLElement | null)?.focus();
                        }}
                        className="absolute left-0 right-0 grid cursor-pointer items-center gap-2.5 border-b border-line/60 px-4 transition-colors hover:bg-arc/[0.035] focus:bg-arc/[0.05] focus:outline-none"
                        style={{ top: vi.start, height: vi.size, gridTemplateColumns: gridTemplate }}
                      >
                        {row.getVisibleCells().map((c) => (
                          <div role="cell" key={c.id} className="min-w-0">{flexRender(c.column.columnDef.cell, c.getContext())}</div>
                        ))}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        </Card>
      </div>
    </div>
  );
}
