import { describe, expect, it } from "vitest";
import { dur, entries, num, pct, shortHash } from "./format";
import { parseUnifiedDiff } from "./diff";

describe("format helpers are crash-proof on partial data", () => {
  it("formats missing values as a dash", () => {
    expect(pct(undefined)).toBe("–");
    expect(pct(null)).toBe("–");
    expect(num(Number.NaN)).toBe("–");
    expect(dur("x")).toBe("–");
    expect(shortHash(null)).toBe("–");
  });
  it("formats real values", () => {
    expect(pct(0.886)).toBe("89%");
    expect(num(1234.5, 1)).toBe("1,234.5");
    expect(dur(0.25)).toBe("250 ms");
    expect(dur(224.2)).toBe("3m 44s");
    expect(entries({ a: 1, b: "x", c: null, d: 2 })).toEqual([["a", 1], ["d", 2]]);
    expect(entries(undefined)).toEqual([]);
  });
});

describe("unified diff parser", () => {
  it("classifies hunk, add, del and context lines and drops file headers", () => {
    const d = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return 2\n";
    expect(parseUnifiedDiff(d).map((l) => l.kind)).toEqual(["hunk", "ctx", "del", "add"]);
    expect(parseUnifiedDiff("")).toEqual([]);
  });
});
