import { describe, expect, it } from "vitest";
import { blocksLength, builderQuery, isJarvisHotkey, parseAnswer, parseInlines, plainSpeech, toggleCsv, truncateBlocks } from "./copilot";

describe("copilot answer parsing", () => {
  const text = "Run `full` ships **243** tasks.\n\n- [[task:synthetic-1]] — bug-fix, *hard*\n- second";
  it("splits paragraphs, bullets and inline marks", () => {
    const b = parseAnswer(text);
    expect(b.map((x) => x.kind)).toEqual(["p", "li", "li"]);
    expect(b[0].inlines).toEqual([
      { t: "text", v: "Run " }, { t: "code", v: "full" }, { t: "text", v: " ships " }, { t: "bold", v: "243" }, { t: "text", v: " tasks." },
    ]);
    expect(b[1].inlines[0]).toEqual({ t: "cite", id: "synthetic-1" });
    expect(b[1].inlines.at(-1)).toEqual({ t: "em", v: "hard" });
  });
  it("truncates for the typing effect without splitting citations", () => {
    const b = parseAnswer(text);
    const total = blocksLength(b);
    expect(blocksLength(truncateBlocks(b, total))).toBe(total);
    expect(blocksLength(truncateBlocks(b, 5))).toBe(5);
    const cut = truncateBlocks(b, blocksLength([b[0]]) + 1);
    expect(cut[1].inlines).toEqual([{ t: "cite", id: "synthetic-1" }]);
  });
  it("plain speech drops markup", () => {
    expect(plainSpeech(text)).toBe("Run full ships 243 tasks. this task — bug-fix, hard second");
    expect(parseInlines("no marks")).toEqual([{ t: "text", v: "no marks" }]);
  });
});

describe("hotkey + builder helpers", () => {
  it("J toggles outside inputs only", () => {
    expect(isJarvisHotkey({ key: "j", metaKey: false, ctrlKey: false, altKey: false, target: document.body })).toBe(true);
    const input = document.createElement("input");
    expect(isJarvisHotkey({ key: "j", metaKey: false, ctrlKey: false, altKey: false, target: input })).toBe(false);
    expect(isJarvisHotkey({ key: "j", metaKey: false, ctrlKey: true, altKey: false, target: document.body })).toBe(false);
  });
  it("builderQuery keeps known keys in a stable order", () => {
    const p = new URLSearchParams("run=full&language=javascript&kind=bug_fix&foo=1&outcome=");
    expect(builderQuery(p)).toBe("kind=bug_fix&language=javascript");
  });
  it("toggleCsv adds and removes values", () => {
    expect(toggleCsv(null, "python")).toBe("python");
    expect(toggleCsv("python", "javascript")).toBe("javascript,python");
    expect(toggleCsv("javascript,python", "python")).toBe("javascript");
  });
});
