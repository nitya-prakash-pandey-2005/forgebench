import { useEffect, useRef, useState } from "react";
import { animate, createTimeline, stagger } from "animejs";
import { bootSeen, EASE_OUT, markBootSeen, prefersReducedMotion, shouldPlayBoot } from "./motion";
import { DecodeText } from "./primitives";

const LINES = ["PROOF GATE", "MUTATION ENGINE", "VARIATION FORGE", "SOLVER LADDER", "CERTIFICATE VAULT"];
const TOTAL_MS = 2400;

/**
 * JARVIS-style boot overlay (<= 2.5 s): arc rings draw, "FORGE CORE ONLINE" decodes, subsystems come online,
 * then the overlay lifts off the (already loading) dashboard. Once per browser session; click / Esc / any key skips;
 * never shown under prefers-reduced-motion or to automated browsers. `?boot=1` forces it, `?boot=0` skips it.
 */
export function BootSequence() {
  const [on, setOn] = useState(() =>
    typeof window !== "undefined" &&
    shouldPlayBoot({ reduced: prefersReducedMotion(), seen: bootSeen(), search: window.location.search, automated: navigator.webdriver === true }),
  );
  const root = useRef<HTMLDivElement>(null);
  const done = useRef(false);

  useEffect(() => {
    if (!on) return;
    markBootSeen();
    const el = root.current;
    const finish = () => {
      if (done.current) return;
      done.current = true;
      setOn(false);
    };
    const skip = () => {
      if (!el) return finish();
      animate(el, { opacity: 0, duration: 220, ease: "outQuad", onComplete: finish });
      setTimeout(finish, 320);
    };
    const onKey = () => skip();
    window.addEventListener("keydown", onKey);
    const hard = setTimeout(finish, TOTAL_MS + 400); // never trap the user, even with throttled frames
    let tl: ReturnType<typeof createTimeline> | undefined;
    if (el) {
      tl = createTimeline({ defaults: { ease: EASE_OUT } })
        .add(el.querySelectorAll("[data-ring]"), { strokeDashoffset: [900, 0], opacity: [0, 1], duration: 1000, delay: stagger(90) }, 0)
        .add(el.querySelectorAll("[data-spin]"), { rotate: [-140, 0], duration: 1400 }, 0)
        .add(el.querySelector("[data-core]") as Element, { scale: [0, 1], opacity: [0, 1], duration: 600, ease: "outBack(2)" }, 350)
        .add(el.querySelectorAll("[data-sys]"), { opacity: [0, 1], translateX: [-12, 0], duration: 260, delay: stagger(110) }, 900)
        .add(el.querySelectorAll("[data-ok]"), { opacity: [0, 1], duration: 120, delay: stagger(110) }, 1050)
        .add(el, { opacity: [1, 0], scale: [1, 1.04], duration: 380, ease: "inQuad", onComplete: finish }, TOTAL_MS - 400);
    }
    return () => {
      window.removeEventListener("keydown", onKey);
      clearTimeout(hard);
      tl?.pause();
    };
  }, [on]);

  if (!on) return null;
  return (
    <div
      ref={root}
      role="dialog"
      aria-label="FORGE OS boot sequence. Press any key to skip."
      onClick={() => {
        const el = root.current;
        if (el) animate(el, { opacity: 0, duration: 200, onComplete: () => { done.current = true; setOn(false); } });
        setTimeout(() => { done.current = true; setOn(false); }, 300);
      }}
      className="fixed inset-0 z-[100] grid cursor-pointer place-items-center overflow-hidden bg-[#020407]"
    >
      <div aria-hidden className="backdrop" />
      <div className="relative flex flex-col items-center gap-8 px-6">
        <svg viewBox="-160 -160 320 320" className="size-[min(62vw,320px)]" aria-hidden>
          <defs>
            <radialGradient id="boot-core">
              <stop offset="0" stopColor="#fff" stopOpacity="0.95" />
              <stop offset="0.25" stopColor="#bff6ff" stopOpacity="0.9" />
              <stop offset="0.6" stopColor="#3be8ff" stopOpacity="0.35" />
              <stop offset="1" stopColor="#3be8ff" stopOpacity="0" />
            </radialGradient>
          </defs>
          <g data-spin style={{ transformOrigin: "0 0" }}>
            <circle data-ring r={150} fill="none" stroke="#3be8ff" strokeOpacity="0.4" strokeWidth="1" strokeDasharray="900" strokeDashoffset="900" />
            {Array.from({ length: 36 }, (_, i) => (
              <line key={i} y1={-150} y2={i % 3 ? -143 : -136} stroke="#3be8ff" strokeOpacity={i % 3 ? 0.35 : 0.8} transform={`rotate(${i * 10})`} />
            ))}
          </g>
          <g data-spin style={{ transformOrigin: "0 0" }}>
            <circle data-ring r={122} fill="none" stroke="#f5b83d" strokeWidth="3" strokeDasharray="90 24 8 24" strokeDashoffset="900" />
          </g>
          <g data-spin style={{ transformOrigin: "0 0" }}>
            <circle data-ring r={96} fill="none" stroke="#3be8ff" strokeOpacity="0.85" strokeWidth="2" strokeDasharray="40 10" strokeDashoffset="900" />
          </g>
          <circle data-ring r={74} fill="none" stroke="#3be8ff" strokeOpacity="0.5" strokeWidth="1" strokeDasharray="2 5" strokeDashoffset="900" />
          <g data-core style={{ transformOrigin: "0 0" }}>
            <circle r={60} fill="url(#boot-core)" />
            {Array.from({ length: 10 }, (_, i) => (
              <rect key={i} x={-5} y={-52} width={10} height={16} fill="#bff6ff" fillOpacity="0.7" transform={`rotate(${i * 36})`} />
            ))}
            <circle r={24} fill="#e8fbff" />
          </g>
        </svg>
        <div className="text-center">
          <DecodeText as="div" text="FORGE CORE ONLINE" duration={1100} delay={250} className="font-display text-[clamp(24px,4vw,42px)] font-extrabold tracking-[0.06em] text-fg glow-arc" />
          <ul className="mx-auto mt-5 grid w-[min(86vw,360px)] gap-1 text-left font-mono text-[12px] text-muted">
            {LINES.map((l) => (
              <li key={l} data-sys className="flex items-center justify-between gap-4 opacity-0">
                <span>&gt; {l}</span>
                <span data-ok className="font-semibold text-ok opacity-0">ONLINE</span>
              </li>
            ))}
          </ul>
          <div className="hud-label mt-6 text-dim">click or press any key to skip</div>
        </div>
      </div>
    </div>
  );
}
