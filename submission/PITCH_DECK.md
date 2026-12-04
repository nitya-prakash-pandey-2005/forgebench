# ForgeBench pitch deck (source of truth)

This file is the single source for the slides. `submission/build_pptx.py` parses it and writes `submission/ForgeBench_Pitch.pptx`:

```bash
python submission/build_pptx.py
```

Parser grammar: each slide starts with `## Slide N: Title`. Optional lines: `**Subtitle:** ...`, `**Pipeline:** a -> b -> c` (drawn as boxes), `**Stats:** value = label | value = label` (big-number tiles), `**Image:** path/to/screenshot.png` (placed on the right, bullets on the left), bullets `- ...` (sub-bullets indented two spaces), a Markdown table, and `**Speaker notes:** ...` (everything after it until the next slide becomes the notes).

Every number is taken from `submission/sample_run/NUMBERS.md`. Target length: 5 minutes, about 25 seconds per slide.

---

## Slide 1: ForgeBench

**Subtitle:** A proof-carrying coding task factory: every task ships with evidence that its tests are right

**Image:** dashboard/screenshots/01-overview.png

- Innodata AI Hackathon 2026 · Track 01: Coding Task Factory
- Runs offline on a laptop · no API key · SWE-bench-compatible export · MIT

**Speaker notes:** Track 01 asks for a system that creates, tests and validates real-world coding challenges for evaluating AI. We built that as a factory. Point ForgeBench at a codebase and it produces tasks with requirements, a reference solution and hidden tests, and it only exports a task when it can prove the task is correct, hard to game and reproducible. In five minutes: why that proof matters, the flagship discount-code task, how variation and real-model calibration work, the measured numbers, and why this fits Innodata's business.

## Slide 2: Coding benchmarks are failing their own tests

**Stats:** 59.4% = audited SWE-bench Verified problems with flawed tests or descriptions | ~30% = of SWE-Bench Pro estimated broken | 19.3-28.9% = pass@k drop on HumanEval with 80x more tests | ~3 h = reviewer time per hand-built Terminal-Bench task

- OpenAI stopped reporting SWE-bench Verified in Feb 2026; weak tests let incomplete fixes pass (OpenAI, Feb + Jul 2026)
- Stronger tests reorder leaderboards (EvalPlus); hand-writing replacements costs hours per task (Terminal-Bench 2.0)

**Speaker notes:** In February OpenAI stopped reporting SWE-bench Verified after finding flawed tests or descriptions in 59.4 percent of the problems it audited. In July it estimated about 30 percent of the successor, SWE-Bench Pro, is broken. EvalPlus showed that adding stronger tests cuts pass rates by up to 19 to 29 percent and flips rankings. And writing tasks by hand costs about three reviewer-hours each. So the market does not just need more tasks; it needs tasks that carry proof. Sources are in research/PROBLEM_EVIDENCE.md.

## Slide 3: ForgeBench: a factory with a proof gate

**Pipeline:** Generate -> Proof gate -> Amplify -> Vary -> Re-validate -> Calibrate -> Analyse -> Export

- **5 generators:** feature templates on bundled apps, bugs injected into any local Python repo, mined git fix commits, seed-function bugs, implement-from-spec
- **Proof gate** on every task and every variant; rejected candidates keep their reason
- **Export:** `tasks.jsonl`, SWE-bench JSONL, Hugging Face folder, `EVIDENCE.md`, dashboard with expert review

**Speaker notes:** ForgeBench is a pipeline, not a static dataset. Five generators create candidate tasks. Each one goes through the proof gate. Weak tests are sent to a mutation-guided amplifier. Valid tasks grow variant families, and every variant goes through the full gate again. Then a solver ladder calibrates difficulty, analysis computes IRT, memorisation and diversity, and the run is exported in SWE-bench and Hugging Face formats with an evidence report.

## Slide 4: Flagship: "add discount codes to a shopping app"

**Image:** dashboard/screenshots/03-task-detail.png

- ShopCart: bundled multi-module order backend with 78 tests of its own
- **9 Given/When/Then acceptance criteria**, each mapped to hidden tests
- **Multi-file reference:** new `discounts.py` + errors, cart, orders, `__init__`
- **All 78 existing tests kept as PASS_TO_PASS**, so regressions fail the task
- 11/11 gate checks; 16/20 mutants killed

**Speaker notes:** This is the organisers' own example. ForgeBench writes a realistic feature request with nine Given-When-Then acceptance criteria. The reference is a multi-file patch, a new discounts module plus changes to errors, cart, orders and the package init. Each criterion maps to fail-to-pass tests, and all 78 existing ShopCart tests must stay green as pass-to-pass tests, because feature work that breaks checkout is not a solution. On the right is the dashboard: criteria linked to tests, and all 11 gate checks passed.

## Slide 5: The proof gate: every task proves itself

| Check | Full run result (243 exported tasks) |
|---|---|
| Reference passes 3x, start state fails, not flaky | 243 / 243 |
| Exact FAIL_TO_PASS / PASS_TO_PASS lists | 1,086 F2P + 9,020 P2P test ids |
| Every acceptance criterion tested | 676 / 676 ACs on 168 tasks |
| Tests kill mutants of the reference | 4,491 / 4,856 killed, mean 0.925 |
| Leakage and stub probes | 7 leaking candidates rejected, none exported |
| Controls: null fails, reference passes | 0 / 243 and 243 / 243 |
| Certificate re-verified by `forgebench verify` | 243 / 243 in 62 s |

**Speaker notes:** A task is exported only if every check passes. The reference must pass three clean runs and the starting code must fail. We record exact per-test fail-to-pass and pass-to-pass lists in SWE-bench vocabulary. Every acceptance criterion maps to a test: 676 out of 676. Mutation testing asks whether the tests would catch a subtly wrong solution: the mean per-task mutation score is 0.925. The gate is not a rubber stamp: it rejected seven candidates for leakage. And anyone can re-verify all 243 certificates in about a minute.

## Slide 6: Meaningful variation, every variant re-proven

**Image:** dashboard/screenshots/04-families.png

- 11 variators in 3 tiers: surface, structural, semantic
- 186 variants minted, **181 passed the full gate again**
- Mean distance from parent: surface 0.192, structural 0.038, semantic 0.331
- Discount codes: percent vs fixed, min spend, expiry, usage limit, stackable
- Cross-family near-duplicate rate **2.1 %** (target < 5 %)

**Speaker notes:** Variation is where cheap generators cheat, so we measure it. Surface variants rename and paraphrase, structural variants move code or add distractors, semantic variants change the required behaviour, for example fixed-amount codes, a minimum spend or an expiry date. Each variant is a new task that must pass the full gate again: 181 of 186 did. Distance from the parent is measured, and semantic variants sit furthest away. Across families only 2.1 percent are near-duplicates.

## Slide 7: Calibrated against a real AI model

**Image:** dashboard/screenshots/05-calibration.png

- Local `qwen2.5:7b` via Ollama, CPU only, temperature 0
- **Solves 12 / 16 (pass@1 0.75):** 8 / 8 bug fixes, only 4 / 8 features
- Controls hold: null 0 / 16, reference 16 / 16
- Rasch IRT: model +1.10 vs heuristic -2.59
- Memorisation probe: same result on 8 / 8 renamed twins (gap +0.00)

**Speaker notes:** Difficulty should be measured, not guessed. In the LLM run a local 7-billion-parameter model attempts every task. It solves all eight bug fixes but only four of eight implement-from-spec features, so the tasks separate skills. A Rasch model puts tasks and solvers on one scale. Renamed variants double as a memorisation probe: the model scored the same on every original and renamed pair, so this probe found no sign it relies on surface form. Answers are cached, so the run replays offline.

## Slide 8: Measured, not promised

**Stats:** 243 = tasks exported, all certified | 0.925 = mean mutation score | 100% = acceptance criteria tested | 50.9 s = live demo run

| Run | What it shows |
|---|---|
| `full/` | 64 generated -> 62 valid + 181 variants = 243 tasks, 62 families, 14 domains, Python + JS |
| `llm/` | `qwen2.5:7b` 12 / 16 solved, IRT fitted, memorisation gap +0.00 (n = 8) |
| `demo/` | 16 tasks in 50.9 s; same seed -> byte-identical `tasks.jsonl`, seed 8 -> different |
| All runs | `--strict`: all 18 components real, no fallbacks; 224 tests pass |

**Speaker notes:** Every number in this deck comes from three committed runs in submission/sample_run, and NUMBERS.md says how to recreate each one. The full run produced 243 certified tasks across 62 families. The LLM run calibrates against a real model. The demo run finishes in about 51 seconds, and running it twice with the same seed gives byte-identical output. All runs used strict mode, so no component silently fell back to a stub.

## Slide 9: Business value for Innodata

**Image:** dashboard/screenshots/07-review.png

- **Expert-in-the-loop:** gate automates the checks; experts review only flagged tasks (7 of 243)
- Review queue ranks tasks by risk; decisions saved to `review.jsonl`
- **SWE-bench-compatible export** plugs into existing eval harnesses
- Private, fresh tasks from a client's own codebase (`--repo`, `--git-repo`)
- Fits agentic code evaluation and RL-environment services

**Speaker notes:** Innodata sells expert review and automated testing of agent-generated code, and custom RL environments. ForgeBench turns that into a factory: the gate does the mechanical checks, and expert time goes only where the evidence says it is needed. In the full run, 7 of 243 tasks were flagged for a human. The review page ranks tasks by risk and records accept, needs-fix or reject decisions. Output is SWE-bench compatible, and tasks can be minted privately from a client's own repository, which is exactly what buyers now ask for.

## Slide 10: Honest limits and roadmap

- **Amplifier added 0 tests in the full run:** 4 weak suites test class methods; it lifts the golden fixture 7/18 -> 18/18
- **LLM calibration is function-level only**; repo-level tasks so far vs offline baselines
- **Docker runner untested on a live daemon**; subprocess sandbox is for trusted code
- Next: class-aware amplifier, repo-level LLM calibration, more solvers for finer IRT, Docker by default for model code

**Speaker notes:** We would rather tell you the gaps than have you find them. The amplifier works on our golden fixture but added no tests in the full run, because the four weak suites test class methods. The real-model calibration covers function-level tasks only. The Docker runner exists but was not run against a live daemon. Each of these is the next step on the roadmap, together with more solvers for finer difficulty estimates.

## Slide 11: Try it in three commands

- `pip install -e ".[dashboard]"`
- `python -m forgebench run --profile demo --strict`   (16 proven tasks, ~51 s)
- `python -m forgebench dashboard --runs submission/sample_run`   then open 127.0.0.1:8765
- **Ask:** run it on one of your codebases; we want to know which task families your evaluators need next
- Repository: `https://github.com/nitya-prakash-pandey-2005/forgebench`

**Speaker notes:** Install, run the demo, open the dashboard: three commands, offline, no API key. Everything we showed is in the repository with the measured runs and the evidence report. Our ask: point ForgeBench at one of your codebases and tell us which task families your evaluators need next. Thank you.
