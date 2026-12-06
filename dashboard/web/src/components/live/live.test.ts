import { describe, expect, it } from "vitest";
import type { LiveEvent } from "../../lib/sse";
import { parseEvent } from "../../lib/sse";
import { foldForge } from "./forgeModel";
import { foldReplay } from "./ProofReplay";

let id = 0;
const ev = (type: string, data: Record<string, unknown> = {}): LiveEvent => ({ id: id++, type, t: id * 0.5, ...data });
const task = (stage: string, tid: string, extra: Record<string, unknown> = {}) =>
  ev("task", { stage, task_id: tid, title: `T ${tid}`, kind: "bug_fix", language: "python", origin: "synthetic", ...extra });

describe("foldForge", () => {
  it("moves chips from the queue into proven / rejected bins and tracks stages", () => {
    id = 0;
    const v = foldForge([
      ev("job", { run_id: "live-1" }),
      ev("stage_start", { stage: "generate" }),
      task("generate", "a"), task("generate", "b"), task("generate", "c"),
      ev("stage_end", { stage: "generate", status: "ok", duration_s: 1.2 }),
      ev("stage_start", { stage: "validate" }),
      ev("progress", { stage: "validate", done: 1, total: 3, ok: 1 }),
      task("validate", "a", { valid: true, mutation_score: 1 }),
      task("validate", "b", { valid: false, reasons: ["original passes"] }),
      task("validate", "c", { valid: true, mutation_score: 0.5 }),
      ev("stage_end", { stage: "validate", status: "ok", duration_s: 3 }),
      task("amplify", "c", { status: "hardened", before: 0.5, after: 1, new_task_id: "c2" }),
      task("vary", "a-v", { origin: "variant", variator: "rename", tier: "surface" }),
      task("validate_variants", "a-v", { valid: true }),
      task("calibrate", "a", { ok: true, difficulty: "easy" }),
      task("calibrate", "c2", { ok: false, problems: ["control violated: null solver passed"] }),
      ev("log", { level: "INFO", msg: "hello" }),
      ev("end", { state: "completed", run_id: "live-1", tasks_sha256: "ab".repeat(32), duration_s: 9, counts: { exported: 2 }, identical_to: ["demo"] }),
    ]);
    expect(v.runId).toBe("live-1");
    expect(v.stages.generate).toMatchObject({ state: "ok", seconds: 1.2 });
    expect(v.stages.validate.state).toBe("ok");
    expect(v.counts).toMatchObject({ generated: 3, proven: 2, rejected: 2, variants: 1, hardened: 1, calibrated: 2 });
    const byId = Object.fromEntries(v.chips.map((c) => [c.id, c]));
    expect(byId.a).toMatchObject({ bin: "proven", difficulty: "easy" });
    expect(byId.b).toMatchObject({ bin: "rejected", reasons: ["original passes"] });
    expect(byId.c2).toMatchObject({ bin: "rejected", hardened: { before: 0.5, after: 1 } });
    expect(byId["a-v"]).toMatchObject({ bin: "proven", variator: "rename" });
    expect(v.logs).toHaveLength(1);
    expect(v.end).toMatchObject({ state: "completed", runId: "live-1", counts: { exported: 2 }, identicalTo: ["demo"] });
    expect(v.current).toBeNull();
  });

  it("marks a still-running stage as crashed when the forge fails", () => {
    id = 0;
    const v = foldForge([ev("stage_start", { stage: "calibrate" }), ev("end", { state: "failed", error: "boom" })]);
    expect(v.stages.calibrate.state).toBe("crashed");
    expect(v.end?.errors).toEqual(["boom"]);
  });
});

describe("foldReplay", () => {
  it("collects hashes, per-phase test cells and the verdict", () => {
    id = 0;
    const v = foldReplay([
      ev("start", { task_id: "t", fail_to_pass: ["x::a"], pass_to_pass: ["x::b"] }),
      ev("hash", { key: "tests_sha256", label: "Hidden tests", ok: true }),
      ev("phase", { name: "original", status: "running" }),
      ev("test", { phase: "original", test_id: "x::a", group: "F2P", expected: "fail", outcome: "failed", ok: true }),
      ev("phase", { name: "original", status: "done", seconds: 0.4 }),
      ev("phase", { name: "reference", status: "running" }),
      ev("test", { phase: "reference", test_id: "x::a", group: "F2P", expected: "pass", outcome: "failed", ok: false }),
      ev("phase", { name: "reference", status: "done", seconds: 0.5 }),
      ev("verdict", { ok: false, problems: ["reference fails"], notes: [], f2p: 1, p2p: 1, f2p_failed_before: 1, f2p_passed_after: 0, p2p_passed_after: 1, seconds: 1 }),
      ev("end", { state: "completed" }),
    ]);
    expect(v.hashes).toHaveLength(1);
    expect(v.phases.original.state).toBe("ok");
    expect(v.phases.reference.state).toBe("fail");
    expect(v.tests.reference[0].ok).toBe(false);
    expect(v.verdict?.ok).toBe(false);
    expect(v.error).toBeNull();
  });
});

describe("parseEvent", () => {
  it("accepts live events and rejects junk", () => {
    expect(parseEvent('{"id":3,"type":"log","t":1}')?.type).toBe("log");
    expect(parseEvent("not json")).toBeNull();
    expect(parseEvent('{"type":"x"}')).toBeNull();
  });
});
