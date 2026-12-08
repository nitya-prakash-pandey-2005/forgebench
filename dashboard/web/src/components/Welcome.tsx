// First-visit welcome on the hosted demo: what ForgeBench is, what each screen shows, the demo video and the guided tour.
import { useEffect, useState } from "react";
import { Compass, Film, X } from "lucide-react";
import { navigate } from "../lib/router";
import { isRecorded } from "../lib/sse";

const VIDEO = "https://drive.google.com/file/d/1s691YdVoAiwbNvm9XJ1IwKrOXW_WlJWT/preview";
const REPO = "https://github.com/nitya-prakash-pandey-2005/forgebench";

const SCREENS: { to: string; name: string; what: string; tag?: string }[] = [
  { to: "/", name: "Overview", what: "Headline numbers of a real run and the pipeline that made it." },
  { to: "/evidence", name: "Evidence", what: "Proof the tasks are different, reliable and repeatable (same seed, same bytes)." },
  { to: "/forge", name: "Live forge", what: "The whole factory running: generate, prove, vary, grade.", tag: "recorded" },
  { to: "/studio", name: "Task studio", what: "Mint one task on demand and watch it pass the proof gate.", tag: "recorded" },
  { to: "/proof/synthetic-205744451e?run=full", name: "Proof replay", what: "Re-check one task's certificate: hashes, failing then passing tests.", tag: "recorded" },
  { to: "/tasks", name: "Task explorer", what: "Every minted task: statement, diff, hidden tests, certificate." },
  { to: "/families", name: "Families", what: "Each task's variants, tiered by how far they drift." },
  { to: "/galaxy", name: "Task galaxy", what: "3D similarity map of the whole dataset." },
  { to: "/builder", name: "Dataset builder", what: "Filter a subset and export it (JSONL or SWE-bench format)." },
  { to: "/calibration", name: "Calibration", what: "Solver ladder, IRT difficulty and memorisation checks." },
  { to: "/review", name: "Review queue", what: "Expert-in-the-loop accept / reject decisions." },
];

export function Welcome() {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
  useEffect(() => {
    const reopen = () => setOpen(true);
    window.addEventListener("forgebench:welcome", reopen);
    return () => window.removeEventListener("forgebench:welcome", reopen);
  }, []);
  if (!open)
    return isRecorded() ? (
      <button type="button" onClick={() => setOpen(true)} title="Demo video, what each screen shows, and recorded runs of the live features"
        className="hud-btn-clip fixed bottom-8 right-28 z-[80] inline-flex h-10 items-center gap-2 border border-gold/60 bg-[#10131d]/95 px-4 text-[13.5px] font-medium text-gold shadow-lg backdrop-blur hover:bg-gold/20">
        <Film size={16} /> Watch the recorded demo
      </button>
    ) : null;

  const tour = () => {
    close();
    navigate("/");
    setTimeout(() => window.dispatchEvent(new CustomEvent("jarvis:tour")), 150);
  };
  const go = (to: string) => {
    close();
    if (to.includes("?")) window.location.href = to;
    else navigate(to);
  };

  return (
    <div className="fixed inset-0 z-[90] grid place-items-center overflow-y-auto bg-black/75 p-3 backdrop-blur-sm sm:p-6" role="dialog" aria-modal="true" aria-labelledby="welcome-title">
      <div className="card relative w-full max-w-5xl p-5 sm:p-7">
        <button type="button" onClick={close} aria-label="Close" className="absolute right-3 top-3 grid size-8 place-items-center text-muted hover:text-fg">
          <X size={18} />
        </button>
        <div className="hud-label text-arc">Welcome, judges</div>
        <h2 id="welcome-title" className="mt-1 font-display text-[22px] font-bold uppercase leading-tight text-fg sm:text-[26px]">
          ForgeBench: a factory for <span className="text-gold">proven</span> coding tasks
        </h2>
        <p className="mt-2 max-w-3xl text-[14px] leading-relaxed text-muted">
          ForgeBench generates SWE-style coding tasks and keeps only the ones it can prove: the hidden tests must fail on the
          starting code and pass on the reference fix, in a sandbox, with content hashes in a certificate. Every number on this
          site comes from real run files committed in the repo.
        </p>
        <p className="mt-2 max-w-3xl text-[13px] leading-relaxed text-muted">
          <span className="hud-label mr-2 text-arc">Harbor</span>
          The factory also exports 5 feature tasks on <b className="text-fg">pallets/click</b> in Harbor 0.25 format. In Docker, every one
          scores <b className="text-fg">nop 0.0 / oracle 1.0</b> with all 2,434 click tests green:{" "}
          <a href={`${REPO}/tree/main/harbor_tasks`} target="_blank" rel="noreferrer" className="text-arc-soft underline">harbor_tasks/</a>.
        </p>

        <div className="mt-5 grid gap-5 lg:grid-cols-5">
          <div className="lg:col-span-3">
            <div className="relative w-full overflow-hidden border border-line" style={{ aspectRatio: "16 / 9" }}>
              <iframe src={VIDEO} title="ForgeBench demo video" allow="autoplay; fullscreen" allowFullScreen className="absolute inset-0 size-full" />
            </div>
            <div className="mt-2 text-[12px] text-dim">Narrated demo video of the full app.</div>
            <div className="mt-4 border border-gold/40 bg-gold/[0.06] px-4 py-3 text-[13px] leading-snug text-muted">
              <span className="hud-label mr-2 text-gold">Hosted demo</span>
              This site cannot run code. Screens marked <b className="text-gold">recorded</b> play back real runs captured from the
              same code at real speed. Everything else is live over the committed runs. To run it all yourself, see{" "}
              <a href={`${REPO}#readme`} target="_blank" rel="noreferrer" className="text-arc-soft underline">the README</a>.
            </div>
            <div className="mt-4 flex flex-wrap gap-2">
              <button type="button" onClick={tour} className="hud-btn-clip inline-flex h-10 items-center gap-2 border border-gold/60 bg-gold/[0.12] px-4 text-[14px] font-medium text-gold hover:bg-gold/20">
                <Compass size={16} /> Start the guided tour
              </button>
              <button type="button" onClick={close} className="inline-flex h-10 items-center px-4 text-[14px] text-muted hover:text-fg">
                Explore on my own
              </button>
            </div>
          </div>
          <div className="lg:col-span-2">
            <div className="hud-label text-muted">What each screen shows</div>
            <ul className="mt-2 divide-y divide-line border-y border-line">
              {SCREENS.map((s) => (
                <li key={s.to}>
                  <button type="button" onClick={() => go(s.to)} className="block w-full px-1 py-2 text-left hover:bg-white/[0.03]">
                    <span className="text-[13.5px] font-medium text-fg">{s.name}</span>
                    {s.tag && <span className="ml-2 font-mono text-[10.5px] uppercase text-gold">{s.tag}</span>}
                    <span className="block text-[12.5px] leading-snug text-muted">{s.what}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
    </div>
  );
}
