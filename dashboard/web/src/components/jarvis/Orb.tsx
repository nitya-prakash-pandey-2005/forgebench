import { forwardRef } from "react";
import { cn } from "../../lib/format";

/** Glowing arc-reactor orb that opens the copilot. `state` speeds the rings up while listening / thinking. */
export const Orb = forwardRef<HTMLButtonElement, { onClick: () => void; state?: "idle" | "busy"; className?: string; hidden?: boolean }>(
  function Orb({ onClick, state = "idle", className, hidden }, ref) {
    const busy = state === "busy";
    return (
      <button
        ref={ref}
        type="button"
        onClick={onClick}
        data-tour="jarvis-orb"
        aria-label="Ask FORGE, the data copilot (shortcut J)"
        title="Ask FORGE (J)"
        className={cn(
          "group fixed bottom-[88px] right-4 z-40 grid size-[64px] place-items-center rounded-full transition-[transform,opacity] duration-300 lg:bottom-6 lg:right-6",
          "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-arc",
          hidden ? "pointer-events-none scale-75 opacity-0" : "opacity-100 hover:scale-105",
          className,
        )}
        tabIndex={hidden ? -1 : 0}
        aria-hidden={hidden || undefined}
      >
        <span aria-hidden className="absolute inset-0 rounded-full bg-[radial-gradient(circle,rgb(59_232_255/0.35),rgb(59_232_255/0.06)_55%,transparent_70%)] blur-[2px] transition-opacity group-hover:opacity-100" />
        <svg viewBox="0 0 64 64" className="absolute inset-0 size-full" aria-hidden>
          <circle cx="32" cy="32" r="30" fill="rgb(4 7 12 / 0.88)" stroke="rgb(59 232 255 / 0.45)" strokeWidth="1" />
          <g className="hud-spin" style={{ ["--spin" as string]: busy ? "2.4s" : "14s" }}>
            <circle cx="32" cy="32" r="26" fill="none" stroke="var(--arc)" strokeWidth="1.4" strokeDasharray="10 6" opacity="0.8" />
          </g>
          <g className="hud-spin-rev" style={{ ["--spin" as string]: busy ? "3.2s" : "20s" }}>
            <circle cx="32" cy="32" r="20.5" fill="none" stroke="var(--gold)" strokeWidth="1.2" strokeDasharray="3 5 18 5" opacity="0.85" />
          </g>
          <circle cx="32" cy="32" r="13" fill="none" stroke="var(--arc-soft)" strokeWidth="0.8" opacity="0.6" />
          <circle cx="32" cy="32" r="8" fill="var(--arc)" opacity="0.95" className={busy ? "hud-blink" : ""} style={{ filter: "drop-shadow(0 0 6px var(--arc))" }} />
          <circle cx="32" cy="32" r="3.5" fill="#eaffff" />
        </svg>
        <span aria-hidden className="pointer-events-none absolute -top-2 right-[72px] hidden whitespace-nowrap font-hud text-[11px] font-semibold uppercase tracking-[0.16em] text-arc opacity-0 transition-opacity group-hover:opacity-100 lg:block">
          Ask FORGE · J
        </span>
      </button>
    );
  },
);
