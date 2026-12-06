// Result card for a task minted in the Task Studio: prompt, acceptance criteria, proof gate, certificate, variants.
import { useRef } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { CheckCircle2, GitBranch, XCircle } from "lucide-react";
import { cn, shortHash } from "../../lib/format";
import { Diff } from "../Code";
import { CopyButton } from "../ui";
import { animate, stagger, useAnime } from "../hud";

export interface TaskCard {
  task_id: string; title: string; prompt: string; kind: string; language: string; origin: string; generator?: string | null; repo?: string | null;
  tags: string[]; requirements: string[]; ac_to_tests: Record<string, string[]>; workspace: { path: string; lines: number }[];
  hidden_tests: string[]; command?: string[]; diffs: { path: string; diff: string; added?: number; removed?: number }[];
  difficulty_knobs: Record<string, unknown>; variation?: { variator?: string; tier?: string; distance?: number } | null;
}
export interface Proof {
  task_id: string; valid: boolean; reasons: string[]; reference_passes: boolean; original_fails: boolean; flaky: boolean;
  checks: Record<string, boolean | null>; fail_to_pass: string[]; pass_to_pass: string[];
  mutation_score: number | null; mutants_killed: number; mutants_total: number;
  certificate: { certificate_sha256?: string; workspace_sha256?: string; reference_sha256?: string; tests_sha256?: string; scheme?: string } | null;
  seconds: number;
}

const CHECK_LABEL: Record<string, string> = {
  reference_passes: "Reference passes", original_fails: "Starting code fails", not_flaky: "Not flaky (3 reruns)", fail_to_pass: "Has FAIL_TO_PASS tests",
  declared_lists: "Declared test lists match", ac_coverage: "Every requirement tested", mutation: "Mutation score", stub_probe: "Stub probe (no empty fix)",
  shortcut_probe: "Shortcut probe", leakage: "No answer leakage",
};
const short = (id: string) => id.split("::").pop() ?? id;

export function ProofChecks({ proof }: { proof: Proof }) {
  const ref = useRef<HTMLUListElement>(null);
  useAnime(ref, (el) => animate(el.querySelectorAll("li"), { opacity: [0, 1], translateX: [-10, 0], duration: 380, delay: stagger(60), ease: "outQuad" }), [proof.task_id]);
  const items = Object.entries(proof.checks);
  return (
    <ul ref={ref} className="grid gap-1 sm:grid-cols-2" aria-label="Proof checks">
      {items.map(([k, v]) => (
        <li key={k} className={cn("flex items-center gap-2 border px-2.5 py-1.5 text-[12.5px]", v === true ? "border-ok/40 text-fg" : v === false ? "border-bad/60 text-bad" : "border-line text-dim")}>
          {v === true ? <CheckCircle2 aria-hidden className="size-3.5 text-ok" /> : v === false ? <XCircle aria-hidden className="size-3.5" /> : <span aria-hidden className="size-3.5 text-center">–</span>}
          <span>{CHECK_LABEL[k] ?? k.replace(/_/g, " ")}</span>
          <span className="sr-only">{v === true ? "passed" : v === false ? "failed" : "not applicable"}</span>
        </li>
      ))}
    </ul>
  );
}

export function MintedTask({ task, proof }: { task: TaskCard; proof: Proof | null }) {
  const knobs = Object.entries(task.difficulty_knobs ?? {}).filter(([, v]) => typeof v !== "object");
  return (
    <div className="space-y-5">
      <div>
        <div className="flex flex-wrap items-center gap-2 font-mono text-[11.5px] text-dim">
          <span className="text-arc">{task.task_id}</span>
          <span>{task.kind}</span><span>{task.language}</span><span>{task.generator}</span>
          {task.repo && <span>repo {task.repo}</span>}
          {task.variation?.variator && <span className="text-violet">{task.variation.variator} · {task.variation.tier}</span>}
        </div>
        <h3 className="mt-1 font-display text-[20px] font-bold leading-tight text-fg">{task.title}</h3>
        {knobs.length > 0 && <div className="mt-1 text-[12px] text-muted">Difficulty knobs: {knobs.map(([k, v]) => `${k.replace(/_/g, " ")} ${String(v)}`).join(" · ")}</div>}
      </div>
      <section aria-label="Prompt">
        <div className="hud-label mb-1.5 text-arc">Prompt the model sees</div>
        <div className="prose-sm max-h-72 overflow-auto border border-line bg-black/25 px-4 py-3 text-[13.5px] leading-relaxed text-fg/90 [&_code]:text-arc-soft [&_li]:ml-4 [&_li]:list-disc [&_p]:mb-2 [&_pre]:overflow-auto">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{task.prompt}</ReactMarkdown>
        </div>
      </section>
      {task.requirements.length > 0 && (
        <section aria-label="Acceptance criteria">
          <div className="hud-label mb-1.5 text-arc">Acceptance criteria → hidden tests</div>
          <ol className="space-y-1.5">
            {task.requirements.map((req, i) => {
              const m = /^\s*(AC\d+)\s*[:.)-]\s*(.*)$/is.exec(req);
              const key = m ? m[1].toUpperCase() : `AC${i + 1}`;
              const r = m ? m[2] : req;
              const tests = task.ac_to_tests[key] ?? task.ac_to_tests[key.toLowerCase()] ?? [];
              return (
                <li key={i} className="border-l-2 border-gold/60 pl-3 text-[13px] leading-snug text-fg/90">
                  <span className="mr-2 font-mono text-[11px] text-gold">{key}</span>{r}
                  {tests.length > 0 && <div className="mt-0.5 font-mono text-[11px] text-dim">→ {tests.map(short).join(", ")}</div>}
                </li>
              );
            })}
          </ol>
        </section>
      )}
      {proof && (
        <section aria-label="Proof gate result">
          <div className="hud-label mb-1.5 text-arc">Proof gate</div>
          <ProofChecks proof={proof} />
          <div className="mt-3 grid gap-3 sm:grid-cols-3">
            <div className="border border-line p-3">
              <div className="hud-label text-muted">Mutation score</div>
              <div className={cn("font-mono text-[26px] font-bold", (proof.mutation_score ?? 0) >= 0.8 ? "text-ok" : "text-warn")}>{proof.mutation_score == null ? "n/a" : proof.mutation_score.toFixed(2)}</div>
              <div className="text-[11.5px] text-dim">{proof.mutants_killed}/{proof.mutants_total} planted bugs caught by the tests</div>
            </div>
            <div className="border border-line p-3">
              <div className="hud-label text-muted">FAIL_TO_PASS</div>
              <div className="font-mono text-[26px] font-bold text-red">{proof.fail_to_pass.length}</div>
              <div className="text-[11.5px] text-dim">fail on the starting code, pass with the fix</div>
            </div>
            <div className="border border-line p-3">
              <div className="hud-label text-muted">PASS_TO_PASS</div>
              <div className="font-mono text-[26px] font-bold text-ok">{proof.pass_to_pass.length}</div>
              <div className="text-[11.5px] text-dim">pass before and after (no regressions)</div>
            </div>
          </div>
          {proof.fail_to_pass.length > 0 && (
            <details className="mt-2 text-[12px] text-muted">
              <summary className="cursor-pointer select-none hover:text-fg">Show the {proof.fail_to_pass.length + proof.pass_to_pass.length} test ids</summary>
              <ul className="mt-1.5 grid gap-0.5 font-mono text-[11px]">
                {proof.fail_to_pass.map((t) => <li key={t}><span className="text-red">F2P</span> {t}</li>)}
                {proof.pass_to_pass.map((t) => <li key={t}><span className="text-ok">P2P</span> {t}</li>)}
              </ul>
            </details>
          )}
          {!proof.valid && proof.reasons.length > 0 && (
            <ul className="mt-2 list-disc pl-5 text-[12.5px] text-bad">{proof.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          )}
          {proof.certificate?.certificate_sha256 && (
            <div className="mt-3 flex flex-wrap items-center gap-2 border border-gold/40 bg-[rgb(245_184_61/0.05)] px-3 py-2 font-mono text-[11.5px]">
              <span className="hud-label text-gold">Validity certificate</span>
              <span className="text-fg/85" title={proof.certificate.certificate_sha256}>{shortHash(proof.certificate.certificate_sha256, 20)}</span>
              <span className="text-dim">workspace {shortHash(proof.certificate.workspace_sha256, 8)} · reference {shortHash(proof.certificate.reference_sha256, 8)} · tests {shortHash(proof.certificate.tests_sha256, 8)}</span>
              <CopyButton value={proof.certificate.certificate_sha256} label="Copy" />
            </div>
          )}
        </section>
      )}
      {task.diffs.length > 0 && (
        <section aria-label="Reference solution">
          <div className="hud-label mb-1.5 text-arc">Reference solution (hidden from the model)</div>
          {task.diffs.slice(0, 3).map((d) => <Diff key={d.path} diff={d.diff} lang={task.language === "javascript" ? "javascript" : "python"} maxHeight={300} className="mb-2" />)}
        </section>
      )}
      <div className="text-[11.5px] text-dim">
        Starting files: {task.workspace.map((w) => w.path).slice(0, 8).join(", ")}{task.workspace.length > 8 ? ` +${task.workspace.length - 8} more` : ""} · hidden tests: {task.hidden_tests.join(", ")}
      </div>
    </div>
  );
}

export function VariantRow({ task, proof }: { task: TaskCard; proof: Proof | null }) {
  return (
    <li className="flex flex-wrap items-center gap-2 border border-line px-3 py-2 text-[12.5px]">
      <GitBranch aria-hidden className="size-3.5 text-violet" />
      <span className="font-mono text-[11px] text-violet">{task.variation?.variator ?? "variant"} · {task.variation?.tier}</span>
      <span className="min-w-0 flex-1 truncate text-fg/90" title={task.title}>{task.title}</span>
      {proof == null ? <span className="hud-label text-gold hud-blink">proving…</span>
        : proof.valid ? <span className="hud-label text-ok">proven · mut {proof.mutation_score?.toFixed(2) ?? "n/a"}</span>
        : <span className="hud-label text-bad" title={proof.reasons.join("\n")}>rejected</span>}
    </li>
  );
}
