# Live demo scripts

Two versions: a 30-second live demo (booth / judge walk-by) and a 5-minute finale talk track. All numbers are from `submission/sample_run/NUMBERS.md`.

## Setup (10 minutes before)

```bash
.venv\Scripts\activate                                   # macOS / Linux: source .venv/bin/activate
python -m forgebench doctor                              # expect all checks green
python -m forgebench run --profile demo --strict         # warm-up run; also proves the machine is ready
python -m forgebench dashboard --runs submission/sample_run   # terminal 2, keep running
```

- Browser tab 1: http://127.0.0.1:8765 (Overview, run `full`). Tab 2: same dashboard, Task explorer filtered to "discount". Tab 3: Calibration with run `llm`.
- Terminal 1: font size >= 20, cleared, `python -m forgebench run --profile demo --strict` typed but not run.
- Laptop on mains power, other apps closed: the demo run is CPU-bound (50.9 s measured; 44.6-59.8 s across runs).

**Fallback (if anything fails or the network/power is bad):** skip the live run and use the prebuilt runs in `submission/sample_run/` through the already-running dashboard. Say: "Here is the same command's output from our recorded runs; the file hashes are in the evidence report." Nothing in the talk depends on the live run succeeding.

---

## A. 30-second live demo

| Time | Do | Say |
|---|---|---|
| 0-5 s | press Enter on `python -m forgebench run --profile demo --strict` | "ForgeBench mints coding tasks and only exports the ones it can prove." |
| 5-20 s | switch to tab 2, flagship task page, while the run continues | "Here is the organisers' example, add discount codes: nine acceptance criteria, each linked to its tests, 78 existing tests that must stay green, 11 of 11 checks passed." |
| 20-30 s | back to terminal (the run may still be going; if finished, point at the certificate box) | "That run builds 16 proven tasks in under a minute on this laptop. Our full run: 243 certified tasks, every acceptance criterion tested." |

If the run is not finished at 30 s, that is fine: say "it finishes in about 50 seconds" and point to the Overview tab.

---

## B. 5-minute finale talk track

Slides from `submission/ForgeBench_Pitch.pptx`; dashboard and terminal ready as above.

| Time | Slide / screen | Talk track |
|---|---|---|
| 0:00-0:30 | Slide 1-2 | "Coding benchmarks are failing their own tests. OpenAI stopped reporting SWE-bench Verified after finding flawed tests or descriptions in 59.4 percent of audited problems, and estimates about 30 percent of SWE-Bench Pro is broken. Hand-writing replacements costs about three reviewer-hours per task. The market needs tasks that carry proof." |
| 0:30-0:50 | Terminal: start `python -m forgebench run --profile demo --strict` | "Let me start a live run now. It is offline, no API key, and strict: no component may fall back to a stub. It takes about 50 seconds, so while it runs, here is what it does." |
| 0:50-1:15 | Slide 3 (pipeline) | "Five generators, then the proof gate, amplification for weak tests, variation, re-validation of every variant, calibration against solvers, analysis and export." |
| 1:15-1:45 | Terminal: certificate box (run should be done) | "Done: 16 proven tasks, all components real. Running it again with the same seed gives a byte-identical dataset; a different seed gives a different one." If not finished: switch to the dashboard and come back at 2:45. |
| 1:45-2:30 | Dashboard: flagship task page | "The organisers' own example. Nine Given-When-Then criteria, a multi-file reference, and each criterion lights up the tests that prove it. All 78 existing ShopCart tests run as pass-to-pass, because a discount feature that breaks checkout is not a solution." |
| 2:30-3:00 | Slide 5 (proof gate table) | "Across the full run: 243 tasks, 676 of 676 criteria tested, 1,086 fail-to-pass and 9,020 pass-to-pass tests, mean mutation score 0.925, controls hold on every task, and 7 leaking candidates rejected. All 243 certificates re-verify in 62 seconds." |
| 3:00-3:25 | Dashboard: Families | "Each task grows a family; every variant passes the full gate again, 181 of 186. Cross-family near-duplicates: 2.1 percent." |
| 3:25-3:55 | Dashboard: Calibration (`llm` run) | "Against a real local model, qwen 2.5 7B: 12 of 16 solved, all bug fixes, only half the feature tasks. Same results on renamed twins, so no sign of surface-form memorisation here." |
| 3:55-4:25 | Dashboard: Review queue, then slide 9 | "For Innodata: experts review only flagged tasks, 7 of 243 here, ranked by risk, decisions saved. Output is SWE-bench compatible, and tasks can be minted privately from a client's own codebase." |
| 4:25-4:50 | Slide 10 | "Honest limits: the amplifier added no tests in the full run, the LLM calibration is function-level, and the Docker runner is untested on a live daemon. Those are the next steps." |
| 4:50-5:00 | Slide 11 | "Three commands to try it. Our ask: run it on one of your codebases. Thank you." |

## If a judge asks to see something live

| Request | Command or page |
|---|---|
| "Show me one task's tests" | `python -m forgebench inspect submission/sample_run/full --task synthetic-205744451e` |
| "Re-check the certificates" | `python -m forgebench verify submission/sample_run/full --limit 20` (seconds; the full 243 take ~62 s) |
| "Prove repeatability" | `python -m forgebench verify-repro --profile demo` runs the demo 3 times (2 same seed + 1 different), so allow ~3 minutes; otherwise show `EVIDENCE.md` section "3. Repeatable" |
| "Show the SWE-bench export" | open `submission/sample_run/full/swebench_format.jsonl` |
| "Run the tests" | `python -m pytest -q` (224 passed, 1 skipped) |
