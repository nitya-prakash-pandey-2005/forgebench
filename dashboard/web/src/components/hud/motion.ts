// anime.js v4 helpers for FORGE OS. Every helper honours prefers-reduced-motion: no loops, instant end values.
import { useEffect, useLayoutEffect, useRef, useSyncExternalStore, type DependencyList, type RefObject } from "react";
import { animate, stagger, type JSAnimation } from "animejs";

export { animate, stagger };
export type { JSAnimation };

/** Signature easing used across the HUD (fast start, soft landing). */
export const EASE_OUT = "outExpo";
export const EASE_INOUT = "inOutQuart";

const QUERY = "(prefers-reduced-motion: reduce)";

/** True when the user asked the OS for less motion (false on the server / in tests without matchMedia). */
export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(QUERY).matches;
}

function subscribeReduced(cb: () => void) {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return () => {};
  const mq = window.matchMedia(QUERY);
  mq.addEventListener?.("change", cb);
  return () => mq.removeEventListener?.("change", cb);
}

/** Live `prefers-reduced-motion` flag as a React hook. */
export function useReducedMotion(): boolean {
  return useSyncExternalStore(subscribeReduced, prefersReducedMotion, () => false);
}

const useIsoLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;

type Cleanup = { revert?: () => unknown; pause?: () => unknown; cancel?: () => unknown } | (() => void);

/**
 * Run an anime.js animation against a ref'd element once it is mounted. The factory may return an animation,
 * a list of animations or a cleanup function; everything returned is reverted on unmount / dep change.
 * Skipped entirely under prefers-reduced-motion (elements keep their final, static styles).
 */
export function useAnime<T extends Element>(
  ref: RefObject<T | null>,
  factory: (el: T) => Cleanup | Cleanup[] | void,
  deps: DependencyList = [],
): void {
  const reduced = useReducedMotion();
  useIsoLayoutEffect(() => {
    const el = ref.current;
    if (!el || reduced) return;
    let out: Cleanup | Cleanup[] | void;
    try {
      out = factory(el);
    } catch {
      return; // animation must never break the page
    }
    return () => {
      for (const c of Array.isArray(out) ? out : out ? [out] : []) {
        try {
          if (typeof c === "function") c();
          else c.revert?.();
        } catch {
          /* ignore */
        }
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reduced, ...deps]);
}

// ------------------------------------------------------------------ power-on stagger
// Panels that mount within ~250 ms of each other share one stagger sequence (no central coordinator needed).
let lastSlotAt = 0;
let slot = 0;
export function nextStaggerSlot(now: number = typeof performance !== "undefined" ? performance.now() : Date.now()): number {
  if (now - lastSlotAt > 250) slot = 0;
  lastSlotAt = now;
  return Math.min(slot++, 14);
}

/** "Power on" a panel: flicker in + rise. Values revert on cleanup so content is never left hidden. */
export function powerOn(el: Element, index = 0): JSAnimation {
  return animate(el, {
    opacity: [0, 0.55, 0.2, 1],
    translateY: [14, 0],
    duration: 620,
    delay: 40 + index * 55,
    ease: EASE_OUT,
    // drop the inline transform afterwards: a transformed ancestor would trap position:fixed descendants
    onComplete: () => {
      (el as HTMLElement).style.removeProperty("transform");
      (el as HTMLElement).style.removeProperty("opacity");
    },
  });
}

export function usePowerOn<T extends Element>(enabled = true): RefObject<T | null> {
  const ref = useRef<T>(null);
  useAnime(ref, (el) => (enabled ? powerOn(el, nextStaggerSlot()) : undefined), [enabled]);
  return ref;
}

// ------------------------------------------------------------------ decode / scramble
export const GLYPHS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789#%&*+/<>=";

/**
 * One frame of a decode-scramble reveal. Characters left of `progress * length` are final, the rest are random
 * glyphs (spaces and punctuation stay put so the word shape is readable from the first frame).
 */
export function scrambleFrame(target: string, progress: number, rand: () => number = Math.random): string {
  const p = Math.max(0, Math.min(1, Number.isFinite(progress) ? progress : 1));
  const fixed = Math.floor(p * target.length);
  let out = "";
  for (let i = 0; i < target.length; i++) {
    const ch = target[i];
    if (i < fixed || !/[A-Za-z0-9]/.test(ch)) out += ch;
    else out += GLYPHS[Math.floor(rand() * GLYPHS.length) % GLYPHS.length];
  }
  return out;
}

// ------------------------------------------------------------------ boot sequence gating
export const BOOT_KEY = "fb.boot.v1";

/** Should the boot sequence play? Once per browser session, never under reduced motion, `?boot=0` skips, `?boot=1` forces. */
export function shouldPlayBoot(opts: { reduced: boolean; seen: boolean; search?: string; automated?: boolean }): boolean {
  const q = new URLSearchParams(opts.search ?? "");
  if (q.get("boot") === "1") return !opts.reduced;
  if (q.get("boot") === "0") return false;
  if (opts.reduced || opts.automated) return false;
  return !opts.seen;
}

export function bootSeen(): boolean {
  try {
    return sessionStorage.getItem(BOOT_KEY) === "1";
  } catch {
    return true;
  }
}
export function markBootSeen(): void {
  try {
    sessionStorage.setItem(BOOT_KEY, "1");
  } catch {
    /* private mode */
  }
}

/** Zero-pad a step index: 1 -> "01". */
export const pad2 = (n: number) => String(Math.max(0, Math.floor(n))).padStart(2, "0");
