import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";
import { ArrowUpRight } from "lucide-react";
import { blocksLength, parseAnswer, plainSpeech, truncateBlocks, type Block, type Citation, type CopilotAnswer } from "../../lib/copilot";
import { cn } from "../../lib/format";
import { navigate } from "../../lib/router";
import { GLYPHS, useReducedMotion } from "../hud";

function go(href: string, e?: React.MouseEvent) {
  if (e && (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0)) return; // let the browser open a new tab
  e?.preventDefault();
  navigate(href);
}

function CiteChip({ c, id }: { c?: Citation; id: string }) {
  const href = c?.href ?? `/task/${encodeURIComponent(id)}`;
  return (
    <a
      href={href}
      onClick={(e) => go(href, e)}
      title={c ? `${c.title}${c.detail ? ` (${c.detail})` : ""}` : id}
      className="mx-0.5 inline-flex max-w-full items-center gap-1 border border-arc/35 bg-arc/[0.07] px-1.5 py-px align-baseline font-mono text-[11.5px] text-arc-soft transition-colors hover:border-arc hover:bg-arc/15 focus-visible:outline focus-visible:outline-2 focus-visible:outline-arc"
    >
      <span className="truncate">{id}</span>
      {c?.title && c.title !== id && <span className="hidden max-w-[16ch] truncate font-sans text-[11px] text-muted sm:inline">{c.title}</span>}
    </a>
  );
}

function renderBlocks(blocks: Block[], cites: Map<string, Citation>, tail: string): ReactNode {
  return blocks.map((b, bi) => {
    const last = bi === blocks.length - 1;
    const inner = b.inlines.map((x, i) => {
      const key = `${bi}-${i}`;
      switch (x.t) {
        case "cite": return <CiteChip key={key} id={x.id} c={cites.get(x.id)} />;
        case "bold": return <strong key={key} className="font-semibold text-gold">{x.v}</strong>;
        case "em": return <em key={key} className="not-italic text-arc-soft">{x.v}</em>;
        case "code": return <code key={key} className="bg-white/[0.05] px-1 font-mono text-[12px] text-arc-soft">{x.v}</code>;
        default: return <Fragment key={key}>{x.v}</Fragment>;
      }
    });
    const t = last && tail ? <span aria-hidden className="text-arc/70">{tail}</span> : null;
    return b.kind === "li" ? (
      <li key={bi} className="relative pl-4 before:absolute before:left-0 before:top-[0.6em] before:size-1.5 before:rotate-45 before:border before:border-arc/70">{inner}{t}</li>
    ) : (
      <p key={bi}>{inner}{t}</p>
    );
  });
}

/** Group consecutive list items into <ul> for valid markup. */
function Body({ blocks, cites, tail }: { blocks: Block[]; cites: Map<string, Citation>; tail: string }) {
  const groups: { kind: "p" | "ul"; items: Block[] }[] = [];
  for (const b of blocks) {
    const g = groups.at(-1);
    if (b.kind === "li" && g?.kind === "ul") g.items.push(b);
    else groups.push({ kind: b.kind === "li" ? "ul" : "p", items: [b] });
  }
  return (
    <>
      {groups.map((g, gi) => {
        const isLast = gi === groups.length - 1;
        const content = renderBlocks(g.items, cites, isLast ? tail : "");
        return g.kind === "ul" ? <ul key={gi} className="space-y-1.5">{content}</ul> : <Fragment key={gi}>{content}</Fragment>;
      })}
    </>
  );
}

/** Renders a copilot answer; new answers type themselves out with a decode tail (instant under reduced motion). */
export function AnswerView({ answer, animate = true, onDone }: { answer: CopilotAnswer; animate?: boolean; onDone?: () => void }) {
  const reduced = useReducedMotion();
  const blocks = useMemo(() => parseAnswer(answer.text), [answer.text]);
  const cites = useMemo(() => new Map(answer.citations.map((c) => [c.id, c])), [answer.citations]);
  const total = useMemo(() => blocksLength(blocks), [blocks]);
  const instant = !animate || reduced;
  const [n, setN] = useState(instant ? total : 0);
  const [tail, setTail] = useState("");

  useEffect(() => {
    if (instant) {
      setN(total);
      setTail("");
      onDone?.();
      return;
    }
    const duration = Math.min(1600, 300 + total * 6);
    const t0 = performance.now();
    let raf = 0;
    const tick = (now: number) => {
      const p = Math.min(1, (now - t0) / duration);
      const k = Math.round(total * (1 - Math.pow(1 - p, 2)));
      setN(k);
      setTail(p < 1 ? Array.from({ length: 3 }, () => GLYPHS[Math.floor(Math.random() * GLYPHS.length)]).join("") : "");
      if (p < 1) raf = requestAnimationFrame(tick);
      else onDone?.();
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [answer, instant, total]); // eslint-disable-line react-hooks/exhaustive-deps

  const typing = n < total;
  const shown = typing ? truncateBlocks(blocks, n) : blocks;
  return (
    <div className="space-y-2.5 text-[13.5px] leading-relaxed text-fg/90">
      {typing && <span className="sr-only">{plainSpeech(answer.text)}</span>}
      <div aria-hidden={typing || undefined} className="space-y-2.5">
        <Body blocks={shown} cites={cites} tail={tail} />
      </div>
      {!typing && answer.actions.length > 0 && (
        <div className="flex flex-wrap gap-1.5 pt-1">
          {answer.actions.map((a) => (
            <a
              key={a.href + a.label}
              href={a.href}
              onClick={(e) => go(a.href, e)}
              className={cn("hud-btn-clip inline-flex items-center gap-1.5 border border-gold/45 bg-gold/[0.08] px-2.5 py-1.5 text-[12px] text-gold",
                "transition-colors hover:bg-gold/[0.16] focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold")}
            >
              {a.label} <ArrowUpRight size={12} aria-hidden />
            </a>
          ))}
        </div>
      )}
    </div>
  );
}
