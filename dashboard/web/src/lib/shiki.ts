// Fine-grained shiki bundle: only the grammars + theme we need, JS regex engine (no WASM), fully offline.
import { createHighlighterCore, type HighlighterCore, type ShikiTransformer } from "shiki/core";
import { createJavaScriptRegexEngine } from "shiki/engine/javascript";
import { parseUnifiedDiff, type DiffLine } from "./diff";

let hl: Promise<HighlighterCore> | null = null;
export const LANGS = ["python", "javascript", "typescript", "json", "markdown", "diff", "shellscript"] as const;

export function getHighlighter() {
  hl ??= createHighlighterCore({
    themes: [import("shiki/themes/github-dark-default.mjs")],
    langs: [
      import("shiki/langs/python.mjs"),
      import("shiki/langs/javascript.mjs"),
      import("shiki/langs/typescript.mjs"),
      import("shiki/langs/json.mjs"),
      import("shiki/langs/markdown.mjs"),
      import("shiki/langs/diff.mjs"),
      import("shiki/langs/shellscript.mjs"),
    ],
    engine: createJavaScriptRegexEngine(),
  });
  return hl;
}

const ALIAS: Record<string, string> = { py: "python", js: "javascript", mjs: "javascript", cjs: "javascript", ts: "typescript", sh: "shellscript", bash: "shellscript", md: "markdown" };
export function normLang(l?: string | null): string {
  const k = String(l ?? "").toLowerCase();
  const v = ALIAS[k] ?? k;
  return (LANGS as readonly string[]).includes(v) ? v : "text";
}

export async function highlight(code: string, lang: string, transformers: ShikiTransformer[] = []): Promise<string> {
  const h = await getHighlighter();
  const l = normLang(lang);
  return h.codeToHtml(code, { lang: l === "text" ? "text" : l, theme: "github-dark-default", transformers });
}

export async function highlightDiff(diff: string, lang: string): Promise<string> {
  const lines = parseUnifiedDiff(diff);
  const code = lines.map((l) => l.text).join("\n");
  const sign: Record<DiffLine["kind"], string> = { add: "+", del: "−", ctx: " ", hunk: "@", meta: "\\" };
  return highlight(code, lang, [
    {
      line(node, i) {
        const l = lines[i - 1];
        if (!l) return;
        node.properties["data-sign"] = sign[l.kind];
        if (l.kind === "add") this.addClassToHast(node, "diff-add");
        if (l.kind === "del") this.addClassToHast(node, "diff-del");
        if (l.kind === "hunk" || l.kind === "meta") this.addClassToHast(node, "diff-hunk");
      },
    },
  ]);
}
