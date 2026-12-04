import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export const cn = (...v: ClassValue[]) => twMerge(clsx(v));

export const isNum = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);

export function pct(x: unknown, digits = 0): string {
  return isNum(x) ? `${(x * 100).toFixed(digits)}%` : "–";
}
export function num(x: unknown, digits = 0): string {
  if (!isNum(x)) return "–";
  return x.toLocaleString("en-US", { maximumFractionDigits: digits, minimumFractionDigits: digits });
}
export function dur(s: unknown): string {
  if (!isNum(s)) return "–";
  if (s < 1) return `${Math.round(s * 1000)} ms`;
  if (s < 90) return `${s.toFixed(1)} s`;
  const m = Math.floor(s / 60);
  return `${m}m ${Math.round(s - m * 60)}s`;
}
export function shortHash(h: unknown, n = 12): string {
  return typeof h === "string" && h ? `${h.slice(0, n)}…` : "–";
}
export function when(iso: unknown): string {
  if (typeof iso !== "string" || !iso) return "–";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
export function titleCase(s: unknown): string {
  if (typeof s !== "string" || !s) return "–";
  return s.replace(/[_-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}
export const entries = (o: unknown): [string, number][] =>
  o && typeof o === "object" ? Object.entries(o as Record<string, unknown>).filter((e): e is [string, number] => isNum(e[1])) : [];
export const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
export const arr = <T,>(x: T[] | null | undefined): T[] => (Array.isArray(x) ? x : []);

/** Semantic colours used across charts: tiers, kinds, difficulty, states. */
export const TIER_COLOR: Record<string, string> = {
  root: "#5eead4",
  surface: "#7dd3fc",
  structural: "#a78bfa",
  semantic: "#ff9a5a",
  variant: "#c4b5fd",
};
export const tierColor = (t: unknown) => TIER_COLOR[String(t ?? "variant")] ?? "#94a3b8";
export const DIFF_ORDER = ["trivial", "easy", "medium", "hard", "expert", "uncalibrated"];
export const DIFF_COLOR: Record<string, string> = {
  trivial: "#5eead4", easy: "#4ade80", medium: "#fbbf24", hard: "#ff7a45", expert: "#fb7185", uncalibrated: "#5d6279",
};
export const PALETTE = ["#ff7a45", "#5eead4", "#a78bfa", "#7dd3fc", "#fbbf24", "#fb7185", "#4ade80", "#f0abfc", "#93c5fd", "#fcd34d"];
export const colorAt = (i: number) => PALETTE[((i % PALETTE.length) + PALETTE.length) % PALETTE.length];
