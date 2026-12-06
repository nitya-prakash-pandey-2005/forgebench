import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { motion } from "motion/react";
import { sankey as d3sankey, sankeyLinkHorizontal, sankeyJustify } from "d3-sankey";
import { scaleBand, scaleLinear } from "d3-scale";
import { arc as d3arc, pie as d3pie } from "d3-shape";
import { cn, isNum, num, pct, sum } from "../lib/format";
import { Empty, Tip } from "./ui";

export function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setW(el.clientWidth);
    const ro = new ResizeObserver((es) => setW(Math.floor(es[0].contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

/** FORGE OS chart palette: arc cyan, gold, pass green, violet, thruster orange, ... (dark-only, >= 3:1 on --bg). */
export const HUD_PALETTE = ["#3be8ff", "#f5b83d", "#46f2a0", "#a78bfa", "#ff8a3d", "#7fdcff", "#ff4d57", "#bff6ff", "#ffd27a", "#5eead4"];
export const colorAt = (i: number) => HUD_PALETTE[((i % HUD_PALETTE.length) + HUD_PALETTE.length) % HUD_PALETTE.length];

// ------------------------------------------------------------------ Sankey
export interface SNode { id: string; label?: string; kind?: string }
export interface SLink { source: string; target: string; value: number }
const KIND_COLOR: Record<string, string> = { source: "#f5b83d", gate: "#3be8ff", stage: "#7fdcff", sink: "#46f2a0", rejected: "#ff4d57", amplified: "#ffd27a" };

export function Sankey({ nodes, links, height = 300, onNode }: { nodes: SNode[]; links: SLink[]; height?: number; onNode?: (id: string) => void }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const layout = useMemo(() => {
    if (width < 50 || !nodes.length || !links.length) return null;
    try {
      const ids = new Set(nodes.map((n) => n.id));
      const gen = d3sankey<SNode, SLink>()
        .nodeId((d) => d.id)
        .nodeAlign(sankeyJustify)
        .nodeWidth(12)
        .nodePadding(22)
        .extent([[4, 12], [width - 4, height - 12]]);
      return gen({
        nodes: nodes.map((n) => ({ ...n })),
        links: links.filter((l) => ids.has(l.source) && ids.has(l.target) && l.value > 0).map((l) => ({ ...l })),
      });
    } catch {
      return null;
    }
  }, [nodes, links, width, height]);
  return (
    <div ref={ref} className="relative w-full" style={{ height }}>
      {!layout && width > 0 && <Empty title="No flow recorded for this run" />}
      {layout && (
        <svg width={width} height={height} role="img" aria-label="Pipeline flow from generation to export">
          <defs>
            {layout.links.map((l, i) => {
              const s = l.source as unknown as SNode & { x1: number };
              const t = l.target as unknown as SNode & { x0: number };
              return (
                <linearGradient key={i} id={`sk-${i}`} gradientUnits="userSpaceOnUse" x1={s.x1} x2={t.x0}>
                  <stop offset="0" stopColor={KIND_COLOR[s.kind ?? "stage"] ?? "#7fdcff"} stopOpacity={0.5} />
                  <stop offset="1" stopColor={KIND_COLOR[t.kind ?? "stage"] ?? "#7fdcff"} stopOpacity={0.5} />
                </linearGradient>
              );
            })}
          </defs>
          <g fill="none">
            {layout.links.map((l, i) => (
              <motion.path
                key={i}
                d={sankeyLinkHorizontal()(l) ?? undefined}
                stroke={`url(#sk-${i})`}
                strokeWidth={Math.max(1.5, l.width ?? 1)}
                strokeOpacity={0.75}
                initial={{ pathLength: 0, opacity: 0 }}
                animate={{ pathLength: 1, opacity: 1 }}
                transition={{ duration: 1.1, delay: 0.1 + i * 0.06, ease: [0.16, 1, 0.3, 1] }}
                className="mix-blend-screen"
              >
                <title>{`${(l.source as unknown as SNode).label} → ${(l.target as unknown as SNode).label}: ${l.value}`}</title>
              </motion.path>
            ))}
          </g>
          {layout.nodes.map((n) => {
            const x0 = n.x0 ?? 0, x1 = n.x1 ?? 0, y0 = n.y0 ?? 0, y1 = n.y1 ?? 0;
            const left = x0 < width / 2;
            const c = KIND_COLOR[n.kind ?? "stage"] ?? "#7fdcff";
            return (
              <g key={n.id} className={onNode ? "cursor-pointer" : undefined} onClick={() => onNode?.(n.id)}>
                <rect x={x0} y={y0} width={x1 - x0} height={Math.max(2, y1 - y0)} fill={c} style={{ filter: `drop-shadow(0 0 6px ${c})` }} />
                <rect x={x0 - 4} y={y0 - 4} width={x1 - x0 + 8} height={Math.max(2, y1 - y0) + 8} fill="none" stroke={c} strokeOpacity={0.35} strokeDasharray="3 3" />
                <text x={left ? x1 + 10 : x0 - 10} y={(y0 + y1) / 2} dy="0.35em" textAnchor={left ? "start" : "end"} className="fill-fg font-hud text-[13px] font-semibold uppercase tracking-[0.06em]">
                  {truncate(n.label ?? n.id, 34)}
                  <tspan className="font-mono text-[12px] font-bold" fill={c} dx={7}>{n.value ?? ""}</tspan>
                </text>
              </g>
            );
          })}
        </svg>
      )}
    </div>
  );
}
const truncate = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

// ------------------------------------------------------------------ BarList
export function BarList({ data, color, max, onClick, format = (v) => num(v), empty = "Nothing recorded", colorFor, limit = 10 }: {
  data: [string, number][]; color?: string; max?: number; onClick?: (k: string) => void; format?: (v: number) => string; empty?: ReactNode; colorFor?: (k: string, i: number) => string; limit?: number;
}) {
  const rows = data.filter(([, v]) => isNum(v)).sort((a, b) => b[1] - a[1]).slice(0, limit);
  if (!rows.length) return <Empty title={empty} />;
  const m = max ?? Math.max(...rows.map((r) => r[1]), 1);
  return (
    <ul className="space-y-1.5">
      {rows.map(([k, v], i) => {
        const c = colorFor ? colorFor(k, i) : color ?? colorAt(i);
        const Inner = (
          <>
            <motion.span
              aria-hidden
              className="absolute inset-y-0 left-0"
              style={{ background: `linear-gradient(90deg, ${c}40, ${c}10)`, boxShadow: `inset 2px 0 0 ${c}, inset -1px 0 0 ${c}55` }}
              initial={{ width: 0 }}
              animate={{ width: `${Math.max(2, (v / m) * 100)}%` }}
              transition={{ duration: 0.8, delay: i * 0.04, ease: [0.16, 1, 0.3, 1] }}
            />
            <span className="relative z-10 truncate pl-2.5 text-[12.5px] text-fg">{k}</span>
            <span className="relative z-10 pr-2 font-mono text-[12px] tnum text-muted">{format(v)}</span>
          </>
        );
        return (
          <li key={k}>
            {onClick ? (
              <button type="button" onClick={() => onClick(k)} className="relative flex h-7 w-full items-center justify-between gap-3 overflow-hidden text-left hover:bg-[rgb(59_232_255/0.06)]">
                {Inner}
              </button>
            ) : (
              <div className="relative flex h-7 items-center justify-between gap-3 overflow-hidden">{Inner}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

// ------------------------------------------------------------------ Histogram
export function Histogram({ bins, height = 140, color = "#f5b83d", xFormat = (v: number) => pct(v), highlightFrom }: {
  bins: { lo: number; hi: number; count: number }[]; height?: number; color?: string; xFormat?: (v: number) => string; highlightFrom?: number;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const ok = Array.isArray(bins) && bins.length > 0 && bins.every((b) => isNum(b?.count));
  const total = ok ? sum(bins.map((b) => b.count)) : 0;
  const pad = { l: 4, r: 4, t: 16, b: 22 };
  const x = scaleBand<number>().domain(ok ? bins.map((_, i) => i) : []).range([pad.l, Math.max(pad.l + 1, width - pad.r)]).padding(0.18);
  const y = scaleLinear().domain([0, Math.max(1, ...(ok ? bins.map((b) => b.count) : [1]))]).range([height - pad.b, pad.t]);
  return (
    <div ref={ref} className="w-full" style={{ height }}>
      {!ok || !total ? (
        <Empty title="No scores recorded" />
      ) : (
        width > 0 && (
          <svg width={width} height={height} role="img" aria-label="Histogram">
            {bins.map((b, i) => {
              const hot = highlightFrom !== undefined && b.lo >= highlightFrom;
              const h = height - pad.b - y(b.count);
              return (
                <g key={i}>
                  <title>{`${xFormat(b.lo)}–${xFormat(b.hi)}: ${b.count}`}</title>
                  <rect x={x(i)} y={pad.t} width={x.bandwidth()} height={height - pad.b - pad.t} fill="#3be8ff" opacity={0.035} />
                  <motion.rect
                    x={x(i)}
                    width={x.bandwidth()}
                    fill={hot || highlightFrom === undefined ? color : "#2b5266"}
                    initial={{ y: height - pad.b, height: 0 }}
                    animate={{ y: y(b.count), height: Math.max(b.count ? 2 : 0, h) }}
                    transition={{ duration: 0.7, delay: i * 0.03, ease: [0.16, 1, 0.3, 1] }}
                  />
                  {b.count > 0 && (
                    <text x={(x(i) ?? 0) + x.bandwidth() / 2} y={y(b.count) - 4} textAnchor="middle" className="fill-muted font-mono text-[10px]">
                      {b.count}
                    </text>
                  )}
                </g>
              );
            })}
            <text x={pad.l} y={height - 6} className="fill-dim text-[10.5px]">{xFormat(bins[0].lo)}</text>
            <text x={width - pad.r} y={height - 6} textAnchor="end" className="fill-dim text-[10.5px]">{xFormat(bins[bins.length - 1].hi)}</text>
          </svg>
        )
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Donut
export function Donut({ data, size = 132, label, sub, colorFor }: { data: [string, number][]; size?: number; label?: ReactNode; sub?: ReactNode; colorFor?: (k: string, i: number) => string }) {
  const rows = data.filter(([, v]) => isNum(v) && v > 0);
  const total = sum(rows.map((r) => r[1]));
  const arcs = useMemo(() => d3pie<[string, number]>().value((d) => d[1]).sort(null).padAngle(0.03)(rows), [JSON.stringify(rows)]); // eslint-disable-line react-hooks/exhaustive-deps
  const r = size / 2;
  const a = d3arc<unknown>().innerRadius(r * 0.72).outerRadius(r - 2).cornerRadius(0);
  return (
    <div className="flex items-center gap-5">
      <div className="relative shrink-0" style={{ width: size, height: size }}>
        <svg width={size} height={size} role="img" aria-label="Distribution">
          <g transform={`translate(${r},${r})`}>
            {total === 0 && <circle r={r * 0.85} fill="none" stroke="rgb(59 232 255 / 0.08)" strokeWidth={r * 0.3} />}
            <circle r={r * 0.62} fill="none" stroke="#3be8ff" strokeOpacity={0.3} strokeDasharray="1 3" />
            {arcs.map((d, i) => (
              <motion.path key={d.data[0]} d={a(d as never) ?? undefined} fill={colorFor ? colorFor(d.data[0], i) : colorAt(i)} initial={{ opacity: 0, scale: 0.9 }} animate={{ opacity: 1, scale: 1 }} transition={{ delay: i * 0.06 }}>
                <title>{`${d.data[0]}: ${d.data[1]}`}</title>
              </motion.path>
            ))}
          </g>
        </svg>
        <div className="absolute inset-0 grid place-items-center text-center">
          <div>
            <div className="font-display text-[20px] font-bold tnum text-fg">{label ?? num(total)}</div>
            {sub && <div className="text-[10.5px] uppercase tracking-wider text-dim">{sub}</div>}
          </div>
        </div>
      </div>
      <ul className="min-w-0 flex-1 space-y-1">
        {rows.length === 0 && <li className="text-[12px] text-dim">nothing recorded</li>}
        {rows.slice(0, 7).map(([k, v], i) => (
          <li key={k} className="flex items-center justify-between gap-3 text-[12px]">
            <span className="flex min-w-0 items-center gap-2 text-muted">
              <span className="size-2 shrink-0 rotate-45" style={{ background: colorFor ? colorFor(k, i) : colorAt(i) }} />
              <span className="truncate">{k}</span>
            </span>
            <span className="font-mono tnum text-fg">{v}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ------------------------------------------------------------------ Wright map (IRT: item difficulty vs solver ability)
export function WrightMap({ items, persons, height = 260, onItem }: {
  items: { id: string; b: number; title?: string; difficulty?: string }[]; persons: { solver: string; theta: number; pass_rate?: number | null }[]; height?: number; onItem?: (id: string) => void;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const vals = [...items.map((i) => i.b), ...persons.map((p) => p.theta)].filter(isNum);
  if (!vals.length) return <div ref={ref}><Empty title="No IRT fit for this run" hint="IRT needs at least one non-control solver (e.g. the local LLM) to have attempted the tasks." /></div>;
  const lo = Math.min(-3, ...vals) - 0.3, hi = Math.max(3, ...vals) + 0.3;
  const x = scaleLinear().domain([lo, hi]).range([24, Math.max(60, width - 24)]);
  const mid = height * 0.42;
  // stack items into columns (dot plot)
  const step = (hi - lo) / 40;
  const cols = new Map<number, number>();
  const placed = items.filter((i) => isNum(i.b)).map((it) => {
    const c = Math.round((it.b - lo) / step);
    const k = cols.get(c) ?? 0;
    cols.set(c, k + 1);
    return { ...it, cx: x(lo + c * step), cy: mid + 18 + k * 9 };
  });
  const ticks = x.ticks(8);
  return (
    <div ref={ref} className="w-full" style={{ height }}>
      {width > 0 && (
        <svg width={width} height={height} role="img" aria-label="Wright map: solver ability vs task difficulty on a shared logit scale">
          <line x1={x(lo)} x2={x(hi)} y1={mid} y2={mid} stroke="rgb(59 232 255 / 0.35)" />
          {ticks.map((t) => (
            <g key={t}>
              <line x1={x(t)} x2={x(t)} y1={mid - 4} y2={mid + 4} stroke="rgb(59 232 255 / 0.45)" />
              <text x={x(t)} y={height - 6} textAnchor="middle" className="fill-dim font-mono text-[10px]">{t}</text>
            </g>
          ))}
          <text x={x(hi)} y={mid - 10} textAnchor="end" className="fill-dim text-[10.5px]">harder / stronger →</text>
          {persons.filter((p) => isNum(p.theta)).map((p, i) => (
            <g key={p.solver} transform={`translate(${x(p.theta)},${mid - 26 - (i % 3) * 22})`}>
              <line y1={8} y2={26 + (i % 3) * 22} stroke={colorAt(i + 1)} strokeDasharray="2 3" />
              <circle r={5} fill={colorAt(i + 1)} />
              <text y={-9} textAnchor="middle" className="fill-fg text-[11px] font-medium">{p.solver}</text>
            </g>
          ))}
          {placed.map((p) => (
            <circle key={p.id} cx={p.cx} cy={p.cy} r={3.6} fill="#f5b83d" fillOpacity={0.9} className={onItem ? "cursor-pointer hover:fill-white" : undefined} onClick={() => onItem?.(p.id)}>
              <title>{`${p.title ?? p.id}\nb = ${p.b.toFixed(2)}`}</title>
            </circle>
          ))}
        </svg>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Stat tile
export function Stat({ label, value, sub, accent, hint, className }: { label: ReactNode; value: ReactNode; sub?: ReactNode; accent?: string; hint?: ReactNode; className?: string }) {
  const body = (
    <div className={cn("card group overflow-hidden px-4 py-3.5", className)}>
      <div aria-hidden className="pointer-events-none absolute -top-12 -right-10 size-32 rounded-full opacity-25 blur-2xl transition-opacity group-hover:opacity-45" style={{ background: accent ?? "#3be8ff" }} />
      <div className="hud-label flex items-center gap-2 text-muted"><span aria-hidden className="size-1.5 rotate-45" style={{ background: accent ?? "#3be8ff", boxShadow: `0 0 8px ${accent ?? "#3be8ff"}` }} />{label}</div>
      <div className="mt-2 font-display text-[28px] font-bold leading-none tracking-tight text-fg">{value}</div>
      {sub && <div className="mt-2 text-[12px] text-muted">{sub}</div>}
    </div>
  );
  return hint ? <Tip content={hint}>{body}</Tip> : body;
}
