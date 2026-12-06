import { useCallback, useEffect, useRef, useState } from "react";
import { isJarvisHotkey } from "../../lib/copilot";
import { setParam } from "../../lib/router";
import { Console } from "./Console";
import { Orb } from "./Orb";
import { Tour } from "./Tour";

/**
 * Global FORGE copilot overlay: glowing orb + HUD console + guided tour.
 * Opens with the orb, the J key, or `window.dispatchEvent(new CustomEvent("jarvis:open", { detail: { question } }))`;
 * the tour starts with `new CustomEvent("jarvis:tour")` or the `?tour=1` URL parameter.
 */
export function JarvisOverlay() {
  const [open, setOpen] = useState(false);
  const [touring, setTouring] = useState(false);
  const [busy, setBusy] = useState(false);
  const [question, setQuestion] = useState<string | null>(null);
  const orbRef = useRef<HTMLButtonElement>(null);

  const close = useCallback(() => {
    setOpen(false);
    requestAnimationFrame(() => orbRef.current?.focus());
  }, []);
  const startTour = useCallback(() => {
    setOpen(false);
    setTouring(true);
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (touring || e.defaultPrevented) return;
      if (isJarvisHotkey(e)) {
        e.preventDefault();
        setOpen((v) => !v);
      }
    };
    const onOpen = (e: Event) => {
      const q = (e as CustomEvent<{ question?: string } | undefined>).detail?.question;
      setTouring(false);
      setOpen(true);
      if (q) setQuestion(q);
    };
    const onTour = () => startTour();
    window.addEventListener("keydown", onKey);
    window.addEventListener("jarvis:open", onOpen);
    window.addEventListener("jarvis:tour", onTour);
    if (new URLSearchParams(window.location.search).get("tour") === "1") {
      setParam("tour", null);
      startTour();
    }
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("jarvis:open", onOpen);
      window.removeEventListener("jarvis:tour", onTour);
    };
  }, [touring, startTour]);

  return (
    <>
      <Orb ref={orbRef} onClick={() => setOpen((v) => !v)} state={busy ? "busy" : "idle"} hidden={open} />
      {open && <Console onClose={close} onTour={startTour} initialQuestion={question} onBusy={setBusy} />}
      {touring && <Tour onExit={() => setTouring(false)} />}
    </>
  );
}

export default JarvisOverlay;
