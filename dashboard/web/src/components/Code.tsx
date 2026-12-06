import { useEffect, useState } from "react";
import { cn } from "../lib/format";
import { parseUnifiedDiff } from "../lib/diff";

type Mode = { kind: "code"; code: string; lang?: string | null } | { kind: "diff"; diff: string; lang?: string | null };

function useHighlighted(mode: Mode) {
  const [html, setHtml] = useState<string | null>(null);
  const key = mode.kind === "code" ? `${mode.lang}|${mode.code}` : `d|${mode.lang}|${mode.diff}`;
  useEffect(() => {
    let alive = true;
    setHtml(null);
    import("../lib/shiki")
      .then((m) => (mode.kind === "code" ? m.highlight(mode.code, mode.lang ?? "text") : m.highlightDiff(mode.diff, mode.lang ?? "text")))
      .then((h) => alive && setHtml(h))
      .catch(() => alive && setHtml(null));
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return html;
}

export function Code({ code, lang, numbered = true, className, maxHeight = 520 }: { code: string; lang?: string | null; numbered?: boolean; className?: string; maxHeight?: number }) {
  const html = useHighlighted({ kind: "code", code: code ?? "", lang });
  return (
    <div className={cn("shiki-wrap overflow-auto rounded-[3px] border border-line bg-black/30", numbered && "numbered", className)} style={{ maxHeight }}>
      {html ? (
        <div dangerouslySetInnerHTML={{ __html: html }} />
      ) : (
        <pre className="shiki m-0 p-4 font-mono text-[12.5px] leading-[1.65] text-[#c9d1d9]">{code}</pre>
      )}
    </div>
  );
}

export function Diff({ diff, lang, className, maxHeight = 560 }: { diff: string; lang?: string | null; className?: string; maxHeight?: number }) {
  const html = useHighlighted({ kind: "diff", diff: diff ?? "", lang });
  return (
    <div className={cn("shiki-wrap overflow-auto rounded-[3px] border border-line bg-black/30", className)} style={{ maxHeight }}>
      {html ? (
        <div dangerouslySetInnerHTML={{ __html: html }} />
      ) : (
        <pre className="m-0 p-4 font-mono text-[12.5px] leading-[1.65] text-[#c9d1d9]">
          {parseUnifiedDiff(diff ?? "").map((l, i) => (
            <div key={i} className={l.kind === "add" ? "text-ok" : l.kind === "del" ? "text-bad" : l.kind === "hunk" ? "text-info" : ""}>
              {l.kind === "add" ? "+ " : l.kind === "del" ? "- " : "  "}
              {l.text}
            </div>
          ))}
        </pre>
      )}
    </div>
  );
}
