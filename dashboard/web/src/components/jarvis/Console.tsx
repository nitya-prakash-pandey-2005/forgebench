import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { Compass, CornerDownLeft, Mic, MicOff, Volume2, VolumeX, X } from "lucide-react";
import { askCopilot, copilotStatus, phraseCopilot, type CopilotAnswer, type PhraseResp } from "../../lib/copilot";
import { cn } from "../../lib/format";
import { useRun } from "../../lib/run";
import { DecodeText, HudChip, animate, useAnime } from "../hud";
import { AnswerView } from "./AnswerView";
import { canListen, canSpeak, listen, loadPref, savePref, speak, stopSpeaking } from "./speech";

interface Msg { id: number; q: string; answer?: CopilotAnswer; error?: string; phrase?: PhraseResp | null; animate: boolean }

const DEFAULT_SUGGESTIONS = [
  "How does ForgeBench meet the track requirements?",
  "Show the hardest JavaScript bug fixes",
  "Why was the leakage task rejected?",
  "Which tasks did qwen fail?",
  "Compare surface vs semantic variants",
  "Explain the proof gate",
];
const VOICE_KEY = "fb.jarvis.voice";
const PHRASE_KEY = "fb.jarvis.phrase";

function Chip({ children, onClick }: { children: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="hud-btn-clip border border-arc/25 bg-arc/[0.05] px-2.5 py-1.5 text-left text-[12px] text-arc-soft transition-colors hover:border-arc/60 hover:bg-arc/[0.12] focus-visible:outline focus-visible:outline-2 focus-visible:outline-arc"
    >
      {children}
    </button>
  );
}

export function Console({ onClose, onTour, initialQuestion, onBusy }: {
  onClose: () => void; onTour: () => void; initialQuestion?: string | null; onBusy?: (busy: boolean) => void;
}) {
  const { run } = useRun();
  const status = useQuery({ queryKey: ["copilot-status"], queryFn: copilotStatus, staleTime: 60_000 });
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [listening, setListening] = useState(false);
  const [voice, setVoice] = useState(() => loadPref(VOICE_KEY, false));
  const [usePhrase, setUsePhrase] = useState(() => loadPref(PHRASE_KEY, true));
  const inputRef = useRef<HTMLInputElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const stopRef = useRef<(() => void) | null>(null);
  const idRef = useRef(0);
  const llm = status.data?.llm;

  useAnime(panelRef, (el) => animate(el, { opacity: [0, 1], translateX: [28, 0], duration: 420, ease: "outExpo" }), []);
  useEffect(() => inputRef.current?.focus(), []);
  useEffect(() => onBusy?.(busy || listening), [busy, listening, onBusy]);
  useEffect(() => () => { stopRef.current?.(); stopSpeaking(); }, []);
  const lastId = msgs.at(-1)?.id;
  useEffect(() => {
    // bring the newest question to the top of the log so its answer reads from the start
    const log = logRef.current;
    const last = log?.querySelector<HTMLElement>(`[data-msg="${lastId}"]`);
    if (log && last) log.scrollTo({ top: Math.max(0, last.offsetTop - 12), behavior: "smooth" });
  }, [lastId]);

  const ask = useCallback(async (raw: string) => {
    const q = raw.trim();
    if (!q || !run || busy) return;
    const id = ++idRef.current;
    setMsgs((m) => [...m.map((x) => ({ ...x, animate: false })), { id, q, animate: true }]);
    setInput("");
    setBusy(true);
    try {
      const answer = await askCopilot(run, q);
      setMsgs((m) => m.map((x) => (x.id === id ? { ...x, answer } : x)));
      if (voice) void speak(answer.speech);
      if (usePhrase && llm?.available) {
        phraseCopilot(answer.run_id, q)
          .then((p) => setMsgs((m) => m.map((x) => (x.id === id ? { ...x, phrase: p } : x))))
          .catch(() => undefined); // optional: silent fallback
      }
    } catch (e) {
      setMsgs((m) => m.map((x) => (x.id === id ? { ...x, error: e instanceof Error ? e.message : String(e) } : x)));
    } finally {
      setBusy(false);
    }
  }, [run, busy, voice, usePhrase, llm?.available]);

  const askedInitial = useRef<string | null>(null);
  useEffect(() => {
    if (initialQuestion && run && askedInitial.current !== initialQuestion) {
      askedInitial.current = initialQuestion;
      void ask(initialQuestion);
    }
  }, [initialQuestion, run, ask]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void ask(input);
  };

  const toggleMic = () => {
    if (listening) {
      stopRef.current?.();
      return;
    }
    stopSpeaking();
    setListening(true);
    let finalText = "";
    stopRef.current = listen(
      (text, final) => {
        setInput(text);
        if (final) finalText = text;
      },
      () => {
        setListening(false);
        stopRef.current = null;
        if (finalText) void ask(finalText);
        else inputRef.current?.focus();
      },
    );
  };

  const toggleVoice = () => {
    const v = !voice;
    setVoice(v);
    savePref(VOICE_KEY, v);
    if (!v) stopSpeaking();
  };

  const suggestions = status.data?.suggestions?.length ? status.data.suggestions.slice(0, 6) : DEFAULT_SUGGESTIONS;

  return (
    <div
      ref={panelRef}
      role="dialog"
      aria-modal="false"
      aria-labelledby="jarvis-title"
      className="fixed bottom-[84px] right-3 top-[72px] z-40 w-[min(470px,calc(100vw-24px))] lg:bottom-4 lg:right-4"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <div className="card flex h-full flex-col">
      <header className="flex items-start gap-3 border-b border-line px-4 pb-3 pt-4">
        <div className="min-w-0 flex-1">
          <div className="hud-label text-arc">Data copilot</div>
          <h2 id="jarvis-title" className="mt-0.5 font-display text-[18px] font-extrabold uppercase tracking-[-0.01em] text-fg">
            <DecodeText text="Ask FORGE" duration={700} />
          </h2>
          <div className="mt-2 flex flex-wrap gap-1.5">
            <HudChip tone="ok" title="Answers come from a deterministic parser and query engine over the run files">Grounded · offline</HudChip>
            {llm?.available ? (
              <button type="button" aria-pressed={usePhrase} onClick={() => { setUsePhrase(!usePhrase); savePref(PHRASE_KEY, !usePhrase); }} title="Let the local model re-word answers (numbers are checked against the run data)">
                <HudChip tone={usePhrase ? "gold" : "muted"}>Local model {usePhrase ? "on" : "off"} · {llm.model}</HudChip>
              </button>
            ) : (
              <HudChip tone="muted" title={llm?.reason ?? "No local model server found"}>No model needed</HudChip>
            )}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <button type="button" onClick={onTour} title="Guided tour" aria-label="Start the guided tour" className="grid size-8 place-items-center text-gold hover:bg-gold/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold">
            <Compass size={16} />
          </button>
          {canSpeak() && (
            <button type="button" onClick={toggleVoice} aria-pressed={voice} aria-label={voice ? "Mute voice replies" : "Turn on voice replies"} title={voice ? "Voice replies on" : "Voice replies off"} className={cn("grid size-8 place-items-center hover:bg-arc/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-arc", voice ? "text-arc" : "text-dim")}>
              {voice ? <Volume2 size={16} /> : <VolumeX size={16} />}
            </button>
          )}
          <button type="button" onClick={onClose} aria-label="Close the copilot (Esc)" className="grid size-8 place-items-center text-muted hover:bg-white/5 hover:text-fg focus-visible:outline focus-visible:outline-2 focus-visible:outline-arc">
            <X size={16} />
          </button>
        </div>
      </header>

      <div ref={logRef} role="log" aria-live="polite" aria-label="Conversation" className="relative flex-1 space-y-5 overflow-y-auto px-4 py-4">
        {msgs.length === 0 && (
          <div className="space-y-3">
            <p className="text-[13.5px] leading-relaxed text-muted">
              I answer questions about this run from its own files and cite every task I use. Click a task id to open it.
              Press <kbd className="font-mono text-arc">J</kbd> to toggle me{canListen() ? ", or use the microphone" : ""}.
            </p>
            <div className="flex flex-wrap gap-1.5">
              {suggestions.map((s) => <Chip key={s} onClick={() => void ask(s)}>{s}</Chip>)}
            </div>
          </div>
        )}
        {msgs.map((m) => (
          <div key={m.id} data-msg={m.id} className="space-y-2">
            <div className="flex justify-end">
              <div className="max-w-[85%] border border-gold/30 bg-gold/[0.06] px-3 py-1.5 text-[13px] text-fg">{m.q}</div>
            </div>
            {!m.answer && !m.error && (
              <div className="hud-label flex items-center gap-2 text-arc"><span className="hud-blink size-1.5 rounded-full bg-arc" aria-hidden /> Querying run data…</div>
            )}
            {m.error && <div className="border border-bad/40 bg-bad/10 px-3 py-2 text-[13px] text-bad" role="alert">{m.error}</div>}
            {m.answer && (
              <div className="space-y-2">
                <div className="flex items-baseline justify-between gap-2">
                  <div className="hud-label text-arc">{m.answer.title}</div>
                  {m.answer.run_id !== run && <span className="hud-label text-gold">run {m.answer.run_id}</span>}
                </div>
                <AnswerView answer={m.answer} animate={m.animate} />
                {m.phrase?.text && (
                  <div className="border-l-2 border-gold/60 bg-gold/[0.05] px-3 py-2 text-[13px] text-fg/90">
                    <div className="hud-label mb-1 text-gold">Phrased by {m.phrase.model} · numbers checked</div>
                    {m.phrase.text.replace(/\[\[task:([^\]]+)\]\]/g, "$1")}
                  </div>
                )}
                <details className="group text-[12px] text-dim">
                  <summary className="cursor-pointer select-none hover:text-muted">
                    Grounding: {m.answer.facts.length} {m.answer.facts.length === 1 ? "fact" : "facts"} and {m.answer.citations.length} {m.answer.citations.length === 1 ? "task" : "tasks"} from run {m.answer.run_id}
                  </summary>
                  <ul className="mt-1.5 max-h-40 space-y-0.5 overflow-y-auto pl-1 font-mono text-[11px]">
                    {m.answer.facts.map((f, i) => (
                      <li key={i} className="flex gap-2"><span className="text-dim">{f.label}</span><span className="truncate text-arc-soft">{f.display}</span></li>
                    ))}
                  </ul>
                </details>
                {m.answer.suggestions.length > 0 && m.id === msgs.at(-1)?.id && (
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {m.answer.suggestions.map((s) => <Chip key={s} onClick={() => void ask(s)}>{s}</Chip>)}
                  </div>
                )}
              </div>
            )}
          </div>
        ))}
      </div>

      <form onSubmit={submit} className="flex items-center gap-2 border-t border-line p-3">
        <label htmlFor="jarvis-input" className="sr-only">Ask a question about this run</label>
        <input
          ref={inputRef}
          id="jarvis-input"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          maxLength={500}
          autoComplete="off"
          placeholder={listening ? "Listening…" : "Ask about tasks, rejections, solvers…"}
          className="h-10 min-w-0 flex-1 border border-line-strong bg-white/[0.03] px-3 text-[13.5px] text-fg outline-none placeholder:text-dim focus:border-arc/70"
        />
        {canListen() && (
          <button type="button" onClick={toggleMic} aria-pressed={listening} aria-label={listening ? "Stop listening" : "Ask by voice"} className={cn("hud-btn-clip grid size-10 place-items-center border", listening ? "border-bad/60 bg-bad/15 text-bad" : "border-line-strong text-arc hover:bg-arc/10")}>
            {listening ? <MicOff size={16} /> : <Mic size={16} />}
          </button>
        )}
        <button type="submit" disabled={!input.trim() || busy} aria-label="Ask" className="hud-btn-clip grid size-10 place-items-center border border-gold/50 bg-gold/[0.12] text-gold transition-colors hover:bg-gold/20 disabled:opacity-40">
          <CornerDownLeft size={16} />
        </button>
      </form>
      </div>
    </div>
  );
}
