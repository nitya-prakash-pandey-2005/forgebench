# Judge scorecard: how each criterion will be checked and how we win it

Criteria and weights from the event page `[S1]`: Working Implementation 25%, Accuracy & Validation 25%, Meaningful Variation 20%, Originality & Engineering 15%, Practical Impact & Clarity 15%. No rubric text exists beyond the names `[S1]`; the generic Hack2skill T&C adds Impact, Creativity, Design ("crash-proof"), Execution `[S2]`. Keys in brackets point to `research/SOURCES.md`.

**Two different judging moments.**
1. **Online shortlisting (7-14 Dec).** Judges will most likely read the repository, the deck and the video; many will not install anything. Everything must be provable *statically*: committed sample outputs, `EVIDENCE.md`, screenshots, a video that shows real runs. Write for a reader with ten minutes.
2. **Grand Finale (20 Dec, New Delhi).** 5 minutes including at least 30 seconds of live demo, then Q&A `[S2]`. The demo must be offline, deterministic and under 60 seconds, with a recorded fallback.

Status (4 Dec 2026): every row below is done and measured in `submission/sample_run/`; `docs/JUDGING_MAP.md` points to the exact file, command or screenshot. Numbers: `submission/sample_run/NUMBERS.md`.

---

## 1. Working Implementation (25%)

| What judges will check | Our evidence | Status |
|---|---|---|
| It installs from the README on a clean machine | `pip install -e ".[dashboard]"`; Python-only, no Node needed (prebuilt `dashboard/web/dist`) | done: see `docs/JUDGING_MAP.md` |
| One command runs end to end | `forgebench run --profile demo` < 60 s offline, no keys | done: see `docs/JUDGING_MAP.md` |
| The output is real | committed `submission/sample_run/` with tasks, validation, calibration, `EVIDENCE.md` | done: see `docs/JUDGING_MAP.md` |
| Nothing is stubbed | `run_manifest.json` -> `fallbacks_used: []` | done: see `docs/JUDGING_MAP.md` |
| It does not crash ("crash-proof" UI `[S2]`) | dashboard handles missing fields; `forgebench doctor` checks the environment | done: see `docs/JUDGING_MAP.md` |
| The code is tested | 224 pytest tests pass, 1 skipped (Docker daemon not running) | done: see `docs/JUDGING_MAP.md` |

**Demo moment:** type `python -m forgebench run --profile demo --strict` (50.9 s measured), watch the stages tick (generate -> gate -> amplify -> vary -> calibrate -> export), then the dashboard opens on the discount-code task.

**Risks and mitigations**
- *Ollama on CPU is slow (30-90 s per task).* Demo profile uses cached LLM answers (`out/llm_cache`) and offline solvers; live LLM only in the recorded video.
- *Windows path / encoding surprises on the judge's machine.* Test on Windows (our dev box) and document macOS/Linux; `forgebench doctor` prints fixes.
- *Wi-Fi at the venue.* Nothing needs the network; keep the venv pre-installed on the demo laptop.
- *A sibling module regresses late.* Freeze code 24 h before submission; tag the sample-run commit hash in `EVIDENCE.md`.

## 2. Accuracy & Validation (25%)

| What judges will check | Our evidence | Status |
|---|---|---|
| Does each task have a working reference? | reference passes 3 clean runs, per-test results identical | done: see `docs/JUDGING_MAP.md` |
| Are tests meaningful, not trivially passed? | starting state fails (FAIL_TO_PASS), stub probe fails, PASS_TO_PASS stays green | done: see `docs/JUDGING_MAP.md` |
| Would the tests catch a near-miss answer? | mutation score per task; weak tests auto-hardened, before/after recorded | done: see `docs/JUDGING_MAP.md` |
| Do requirements match tests? | `ac_to_tests` map; AC coverage check; orphan-test flag (recommended P1) | done: see `docs/JUDGING_MAP.md` |
| Can the claims be re-checked? | per-task certificate (SHA-256 + verdicts); `forgebench verify` | done: see `docs/JUDGING_MAP.md` |
| Is the harness itself correct? | control solvers: `null` must score 0, `reference` must score 1 on every task | done: see `docs/JUDGING_MAP.md` |
| "Reliable" in the PS's words `[S1]` | `EVIDENCE.md` "Reliable" section: validity yield, rejection reasons, flaky rate, mutation distribution | done: see `docs/JUDGING_MAP.md` |

**Why this criterion is our strongest:** the 2026 audits found ~30-59% of tasks in the leading benchmarks had test or description defects `[S44][S45]`, and weak tests alone reorder leaderboards `[S27][S41]`. Lead with "every task carries proof".

**Demo moments**
- *Self-hardening (fixture only):* the amplifier lifts the golden weak-test fixture from 7/18 to 18/18 mutants killed with 2 added tests (`tests/test_amplify.py`). It added 0 tests in the full run (the 4 weak suites test class methods), so do not demo it as a full-run result.
- *Tamper test:* edit one character in a hidden test, run `forgebench verify <task>`: certificate mismatch, task rejected.

**Risks and mitigations**
- *"Your reference validates your own tests: circular."* Answer: three independent checks break the circle: the stub must fail, mutants of the reference must fail, and each AC must have a test. Plus the controls (null 0 / 243, reference 243 / 243) and the expert review queue (7 of 243 flagged). No separate hand audit was run; do not claim one.
- *Equivalent mutants make scores noisy.* They only lower scores; we report killed/total and gate conservatively `[S50]`.
- *Prompt ambiguity.* Unsolved-by-all and orphan-test tasks go to the review queue.

## 3. Meaningful Variation (20%)

| What judges will check | Our evidence | Status |
|---|---|---|
| Variants differ in substance, not just names | three tiers; semantic tier changes required behaviour (fixed-amount, min-spend, expiry, stackable codes; different bug class; Python -> JS) | done: see `docs/JUDGING_MAP.md` |
| Variants are still correct | every variant re-runs the full proof gate; variant validity yield | done: see `docs/JUDGING_MAP.md` |
| "Different" is measured, not asserted `[S1]` | MinHash/Jaccard, AST distance, coverage entropy, near-duplicate rate, per-tier distance | done: see `docs/JUDGING_MAP.md` |
| Variation tells us something about models | memorisation gap: parent vs surface-variant pass rates `[S43][S30]` | done: see `docs/JUDGING_MAP.md` |

**Demo moment:** the discount-code family tree in the dashboard: parent -> five variants with tier badges and distances; open the diff between parent and the "expiry" variant.

**Risks and mitigations**
- *"Renaming is cosmetic."* Agree: it is our memorisation probe, not our variety. Point to the semantic tier and the distance numbers.
- *Low variant yield looks bad.* It is the gate working: show rejection reasons for variants.

## 4. Originality & Engineering (15%)

| What judges will check | Our evidence | Status |
|---|---|---|
| Is this new compared with SWE-bench, SWE-smith, EvalPlus...? | `research/PRIOR_ART.md` feature matrix: no reviewed system combines AC traceability, mutation gate, auto-hardening, re-validated families and determinism proofs | ready (F1) |
| Engineering quality | frozen contracts (`models.py`), four plug-in protocols, stdlib-first, per-module tests | done: see `docs/JUDGING_MAP.md` |
| Hard parts done properly | in-house AST mutation that runs natively on Windows (mutmut needs POSIX `[S52]`), Rasch IRT fit, determinism hash, sandbox network guard | done: see `docs/JUDGING_MAP.md` |
| Reproducibility | `forgebench verify-repro --seed 7` -> identical SHA-256 twice | done: see `docs/JUDGING_MAP.md` |

**Demo moment:** run `verify-repro`; two identical hashes appear.

**Risks and mitigations**
- *"Isn't this SWE-smith?"* SWE-smith breaks existing tests at scale for training `[S16]`; it does not write requirements, measure test strength, harden tests, re-validate variant families or prove determinism. We say where they are better (scale, realism).
- *"Where is the AI?"* A local 7B LLM is in the calibration loop, LLM answers are cached for repeatability, and an OpenAI-compatible endpoint plugs in with three environment variables.

## 5. Practical Impact & Clarity (15%)

| What judges will check | Our evidence | Status |
|---|---|---|
| Who uses it and why | `research/SPONSOR_CONTEXT.md`: maps onto Innodata's AI Benchmarks, Agentic Code Evaluation and RL Environments lines `[S70][S71]` | ready (F1) |
| Works on *their* code | `RepoBugGenerator` on any local Python repo using its own tests | done: see `docs/JUDGING_MAP.md` |
| Fits existing tooling | SWE-bench-style JSONL with `FAIL_TO_PASS` / `PASS_TO_PASS` `[S36]`; Hugging Face-style export | done: see `docs/JUDGING_MAP.md` |
| Human experts used well | review queue shows only flagged tasks with reasons; decisions saved to `review.jsonl` | done: see `docs/JUDGING_MAP.md` |
| Clear story | README hook, 3 cited stats, discount-code walkthrough; deck; 3-minute video | done: see `docs/JUDGING_MAP.md` |

**Demo moment:** the review queue: "of 243 tasks, the report card flags 7 for an expert (2 weak test suites, 5 weak-solver passes), and here is why each one is there."

**Risks and mitigations**
- *Overclaiming.* Every number comes from `SOURCES.md` or the sample run; limitations are in the README.
- *Jargon.* Say "tests that catch near-miss answers" before "mutation score".

---

## The first 60 seconds of the pitch

| Time | Say | Show |
|---|---|---|
| 0-12 s | "In February OpenAI stopped using SWE-bench Verified: 59.4% of the problems it audited had flawed tests or descriptions. In July it estimated that 30% of the replacement is broken too." `[S44][S45]` | slide 2: the two numbers, large |
| 12-25 s | "The world does not lack coding tasks. It lacks coding tasks you can trust, and writing them by hand costs hours of expert review per task." `[S33]` | slide: "3 reviewer-hours per task" |
| 25-40 s | "ForgeBench is a factory: point it at a codebase and it mints coding tasks that prove themselves. Here is your own example: add discount codes to a shopping app." | terminal: `forgebench run --profile demo` starts |
| 40-60 s | "Requirements, a reference implementation, hidden tests mapped to each requirement, and a certificate. Nine acceptance criteria, each mapped to tests, and all 78 existing tests kept green. Then it grew a family of variants, re-proved each one, and tested them against a real local model." | dashboard: task card -> proof gate -> family tree |

## Question -> evidence quick map

| If a judge asks | Point to |
|---|---|
| "Show me one task end to end" | dashboard task view, or `python -m forgebench inspect submission/sample_run/full --task synthetic-205744451e` |
| "How do you know the tests are right?" | certificate checks + stub probe + mutation score + AC map |
| "How is this different from SWE-bench?" | `research/PRIOR_ART.md` section 9 |
| "Is it repeatable?" | `forgebench verify-repro`, hash in `EVIDENCE.md` |
| "What does an LLM score?" | `calibration.jsonl`, `qwen2.5:7b` pass@1 0.75 (12 / 16, `llm/` run) |
| "Why should Innodata care?" | `research/SPONSOR_CONTEXT.md` section 5 |
| "What doesn't work yet?" | README "Honest limitations" |
