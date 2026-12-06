/**
 * FORGE OS HUD kit: import everything from "../components/hud" (path relative to your file).
 *
 *   <HudPanel kicker="PROOF GATE" title="62 / 64 passed" tone="arc|gold|red" right={<HudChip tone="ok">LIVE</HudChip>}>…</HudPanel>
 *   <BigHeadline kicker="FORGE OS" lines={["243 tasks.", <span className="text-gold">Every one proven.</span>]} size="xl|lg|md" />
 *   <Sticker tone="gold" rotate={-5}>243/243 VERIFIED</Sticker>         (max 2 per screen)
 *   <ArcReactor size={260} value={0.97} label="97 % valid"><CountUp value={97} />%</ArcReactor>
 *   <CountUp value={4491} format={(n) => Math.round(n).toLocaleString()} />
 *   <Ticker items={["243 tasks exported", "seed 7"]} />                  (marquee strip; real facts only)
 *   <StepNumber n={1} label="Generate" />   <ScanLine />   <DecodeText text="FORGE CORE ONLINE" />
 *   <HudChip tone="ok" pulse>ONLINE</HudChip>   <HudRule label="PIPELINE" />
 *
 * Motion (anime.js v4): `useAnime(ref, (el) => animate(el, {...}), deps)` runs after mount, reverts on unmount and
 * is skipped under prefers-reduced-motion. `usePowerOn()` returns a ref that flickers a panel in. `useReducedMotion()`
 * is a live hook. Classes: `.card` (chamfered panel), `.hud-label` (Barlow caps), `.font-display` (Sora), `.hud-chip`,
 * `.bento` (12-col grid), `.text-gradient`, `.text-gold-gradient`, `.glow-arc`, `.glow-gold`.
 * Colour tokens (Tailwind): text-arc / text-gold / text-bad / text-ok / border-line …; raw CSS vars: var(--arc) etc.
 */
export { HudPanel, BigHeadline, Sticker, ArcReactor, CountUp, Ticker, StepNumber, ScanLine, DecodeText, HudChip, HudRule } from "./primitives";
export { BootSequence } from "./BootSequence";
export {
  animate, stagger, EASE_OUT, EASE_INOUT, useAnime, usePowerOn, powerOn, nextStaggerSlot, useReducedMotion, prefersReducedMotion,
  scrambleFrame, shouldPlayBoot, bootSeen, markBootSeen, pad2, GLYPHS, BOOT_KEY,
} from "./motion";
export type { JSAnimation } from "./motion";
