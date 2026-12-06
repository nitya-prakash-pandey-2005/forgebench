import { describe, expect, it } from "vitest";
import { GLYPHS, nextStaggerSlot, pad2, scrambleFrame, shouldPlayBoot } from "./motion";

describe("scrambleFrame (decode text)", () => {
  it("returns the final text at progress 1 and keeps the length at every step", () => {
    expect(scrambleFrame("FORGE CORE ONLINE", 1)).toBe("FORGE CORE ONLINE");
    for (const p of [0, 0.2, 0.5, 0.9]) expect(scrambleFrame("FORGE CORE ONLINE", p)).toHaveLength(17);
  });
  it("keeps spaces and punctuation, fixes the revealed prefix and only uses known glyphs for the rest", () => {
    const f = scrambleFrame("AB CD-EF", 0.5, () => 0);
    expect(f.slice(0, 4)).toBe("AB C");
    expect(f[2]).toBe(" ");
    expect(f[5]).toBe("-");
    for (const ch of f.replace(/[ -]/g, "").slice(3)) expect(GLYPHS).toContain(ch);
  });
  it("is crash-proof on odd progress values", () => {
    expect(scrambleFrame("OK", Number.NaN)).toBe("OK");
    expect(scrambleFrame("OK", 7)).toBe("OK");
    expect(scrambleFrame("", 0.5)).toBe("");
  });
});

describe("shouldPlayBoot", () => {
  it("plays once per session and never under reduced motion or automation", () => {
    expect(shouldPlayBoot({ reduced: false, seen: false })).toBe(true);
    expect(shouldPlayBoot({ reduced: false, seen: true })).toBe(false);
    expect(shouldPlayBoot({ reduced: true, seen: false })).toBe(false);
    expect(shouldPlayBoot({ reduced: false, seen: false, automated: true })).toBe(false);
  });
  it("honours ?boot=0 / ?boot=1 (but still never forces motion on reduced-motion users)", () => {
    expect(shouldPlayBoot({ reduced: false, seen: false, search: "?boot=0" })).toBe(false);
    expect(shouldPlayBoot({ reduced: false, seen: true, search: "?run=full&boot=1" })).toBe(true);
    expect(shouldPlayBoot({ reduced: true, seen: true, search: "?boot=1" })).toBe(false);
  });
});

describe("small helpers", () => {
  it("pads step numbers", () => {
    expect(pad2(1)).toBe("01");
    expect(pad2(12)).toBe("12");
  });
  it("groups panels mounted close together into one stagger sequence", () => {
    expect(nextStaggerSlot(10_000)).toBe(0);
    expect(nextStaggerSlot(10_050)).toBe(1);
    expect(nextStaggerSlot(10_100)).toBe(2);
    expect(nextStaggerSlot(20_000)).toBe(0);
  });
});
