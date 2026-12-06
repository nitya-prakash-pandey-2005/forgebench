// Browser voice I/O for the copilot: Web Speech API recognition (when available) and speechSynthesis replies.
// Both are optional; every caller must work when they are missing.

interface RecognitionResultEvent { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }
export interface Recognition {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((e: RecognitionResultEvent) => void) | null;
  onerror: ((e: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}
type RecognitionCtor = new () => Recognition;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export const canListen = () => recognitionCtor() !== null;
export const canSpeak = () => typeof window !== "undefined" && "speechSynthesis" in window && typeof SpeechSynthesisUtterance !== "undefined";

/** Start one recognition session. Returns a stop function. `onText(text, final)` receives interim + final text. */
export function listen(onText: (text: string, final: boolean) => void, onEnd: (error?: string) => void): () => void {
  const Ctor = recognitionCtor();
  if (!Ctor) {
    onEnd("not-supported");
    return () => {};
  }
  const rec = new Ctor();
  rec.lang = "en-US";
  rec.interimResults = true;
  rec.continuous = false;
  let err: string | undefined;
  rec.onresult = (e) => {
    let text = "";
    let final = false;
    for (let i = 0; i < e.results.length; i++) {
      text += e.results[i][0]?.transcript ?? "";
      final = final || e.results[i].isFinal;
    }
    onText(text.trim(), final);
  };
  rec.onerror = (e) => {
    err = e?.error || "error";
  };
  rec.onend = () => onEnd(err);
  try {
    rec.start();
  } catch {
    onEnd("start-failed");
  }
  return () => {
    try {
      rec.stop();
    } catch {
      /* already stopped */
    }
  };
}

let voiceCache: SpeechSynthesisVoice | null | undefined;
function pickVoice(): SpeechSynthesisVoice | null {
  if (voiceCache !== undefined && voiceCache !== null) return voiceCache;
  const voices = window.speechSynthesis.getVoices();
  const en = voices.filter((v) => v.lang?.toLowerCase().startsWith("en"));
  voiceCache =
    en.find((v) => /en-GB/i.test(v.lang) && /male|daniel|george|ryan|guy/i.test(v.name)) ??
    en.find((v) => /en-GB/i.test(v.lang)) ??
    en.find((v) => /natural|neural/i.test(v.name)) ??
    en[0] ??
    null;
  return voiceCache;
}

/** Speak `text`; resolves when finished, cancelled or unsupported. Cancels anything already speaking. */
export function speak(text: string, opts: { rate?: number } = {}): Promise<void> {
  if (!canSpeak() || !text.trim()) return Promise.resolve();
  const synth = window.speechSynthesis;
  synth.cancel();
  return new Promise((resolve) => {
    const u = new SpeechSynthesisUtterance(text);
    const v = pickVoice();
    if (v) u.voice = v;
    u.rate = opts.rate ?? 1.02;
    u.pitch = 0.92;
    let done = false;
    const finish = () => {
      if (!done) {
        done = true;
        resolve();
      }
    };
    u.onend = finish;
    u.onerror = finish;
    synth.speak(u);
    // safety net: some engines never fire onend
    setTimeout(finish, Math.max(4000, text.length * 95));
  });
}

export function stopSpeaking(): void {
  if (canSpeak()) window.speechSynthesis.cancel();
}

/** Persisted boolean preference (localStorage), e.g. voice replies (off by default). */
export function loadPref(key: string, fallback: boolean): boolean {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : v === "1";
  } catch {
    return fallback;
  }
}
export function savePref(key: string, v: boolean): void {
  try {
    localStorage.setItem(key, v ? "1" : "0");
  } catch {
    /* private mode */
  }
}
