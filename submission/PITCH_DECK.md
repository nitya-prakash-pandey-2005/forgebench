# ForgeBench pitch decks

Two decks are built from this folder. Every number comes from `submission/sample_run/NUMBERS.md`; prior-art figures come from `research/PROBLEM_EVIDENCE.md` (source ids like `[S44]` refer to `research/SOURCES.md`).

| Deck | File | Build (from the project root) |
|---|---|---|
| Official idea submission (Innodata template, 11 slides) | `submission/ForgeBench_Idea_Submission.pptx` + `.pdf` | `C:\Python314\python.exe submission/deck/build_idea.py` |
| FORGE OS pitch deck (finale, 15 slides, 16:9) | `submission/ForgeBench_Pitch.pdf` + `.pptx` | `C:\Python314\python.exe submission/deck/build.py` |

- The template deck keeps the official backgrounds, header and footer; its body panels live in `submission/deck/idea/panels.html` and are rendered at 3x by headless Edge, then placed with python-pptx; PDF and previews are exported through PowerPoint COM.
- The FORGE OS deck is `submission/deck/deck.html` (open it in a browser to present: arrow keys, space, Home/End). `build.py` prints it to PDF with headless Edge, screenshots one PNG per slide and writes a PPTX with full-bleed slide images. **The speaker notes below are copied into that PPTX** (`## Slide N:` headings and `**Speaker notes:**` blocks are parsed; keep the numbering in step with `deck.html`).
- Screenshots are referenced by filename from `dashboard/screenshots/`, so a rebuild picks up new captures.

Target length for the FORGE OS deck: 5 minutes, about 20 seconds per slide.

---

## Slide 1: Every task carries its own proof.

Wordmark FORGEBENCH // FORGE OS. Lede: a factory that writes real-world coding tasks for evaluating AI, and exports a task only when it can prove the task is correct, hard to game and reproducible. Chips: runs offline on a laptop, SWE-bench compatible, MIT licence. Arc reactor around **243** (tasks exported, every one certified); stickers "243 / 243 re-verified" and "No API key". Ticker of measured facts.

**Speaker notes:** Track 01 asks for a system that creates, tests and validates real-world coding challenges for evaluating AI. ForgeBench is that system, built as a factory with one rule: a task ships only with proof. In the full sample run it exported 243 tasks, and every one of them re-verifies from its certificate. It runs offline on a laptop with no API key.

## Slide 2: Coding benchmarks are failing their own tests.

Four cards: wrong tests 59.4% of audited SWE-bench Verified problems [S44]; weak tests 31.08% of "passing" patches [S40]; leakage 32.67% of successful patches had the solution in the issue [S40]; contamination 76% vs 53% file-path recall [S43]. Band: ~30% of SWE-Bench Pro estimated broken [S45]; ~3 hours of expert review per hand-built Terminal-Bench 2.0 task [S33].

**Speaker notes:** Companies choose coding models by benchmark score, and the benchmarks are breaking. OpenAI stopped reporting SWE-bench Verified after finding flawed tests or descriptions in 59.4 percent of the problems it audited, and estimates about 30 percent of SWE-Bench Pro is broken. Weak tests let wrong patches pass, answers leak through issue text, and models remember the benchmark. Fixing it by hand costs about three expert hours per task.

## Slide 3: Don't ship tasks. Ship proofs.

A typical task (problem statement, repo snapshot, some tests: nobody checked) vs a ForgeBench task (Given/When/Then acceptance criteria, workspace with no git history, hidden reference, hidden tests with exact FAIL_TO_PASS / PASS_TO_PASS lists) plus a certificate: reference passes 3 clean runs; starting code fails, not flaky; every criterion maps to a test; tests kill mutants; no leakage, stubs cannot pass; null solver fails, reference passes. `forgebench verify` re-checked 243 / 243 in 62 s.

**Speaker notes:** Our answer is a proof-carrying task. Next to the prompt, workspace, reference and hidden tests, every task carries a certificate: the reference passes three clean runs, the starting code fails, every acceptance criterion maps to a test, the tests kill mutants of the reference, and nothing leaks. Anyone can re-check all 243 certificates in about a minute.

## Slide 4: The brief. And beyond.

Official statement quoted. Table: (1) pipeline from an existing codebase: features on bundled apps, bugs in any local Python repo (`--repo`), fixes mined from git history (`--git-repo`): 64 base tasks from 5 generators; beyond: Given/When/Then requirements, 676 / 676 traced. (2) Reference implementations and tests: multi-file reference patch, exact F2P + P2P lists (1,086 + 9,020), reference passes 3 runs; beyond: mutation score 0.925, leakage + stub probes, certificate per task. (3) Different, reliable, repeatable: 3 variation tiers, 2.1% near-duplicates; null 0 / 243, reference 243 / 243; same seed gives byte-identical `tasks.jsonl`; beyond: real local model with IRT and memorisation probe, MinHash screen vs HumanEval + MBPP. Floor box: "Add discount codes to a shopping app" is one flagship task of 243; the product is the factory.

**Speaker notes:** Here is the brief mapped to evidence. Tasks come from existing codebases: bundled apps, any local Python repo, or mined git history. Every task has a working reference and hidden tests with exact fail-to-pass and pass-to-pass lists. And we measure different, reliable and repeatable directly. The organisers' discount-code example is our floor: it is one flagship task among 243.

## Slide 5: Seven stages. One factory.

01 Generate (64 base tasks, 125 s) · 02 Prove (62 pass, 160 s) · 03 Amplify (4 weak suites, 11 s) · 04 Vary (186 variants, 62 s) · 05 Re-prove (181 pass again, 567 s) · 06 Calibrate (224 s) · 07 Analyse (9 s). Export: 243 certified tasks as `tasks.jsonl`, SWE-bench JSONL, Hugging Face folder, `EVIDENCE.md`, dashboard. Full run ~19 min on a laptop CPU.

**Speaker notes:** Seven stages. Five generators create candidates; the proof gate checks each one; weak suites go to a mutation-guided amplifier; valid tasks grow variant families with eleven variators; every variant goes through the full gate again; a solver ladder calibrates difficulty; analysis fits IRT and checks diversity and contamination. The bars are measured stage times: most of the 19 minutes is spent on proof.

## Slide 6: Nothing ships without proof.

Checks on 243 exported tasks: reference passes 3 runs, start fails, not flaky 243 / 243; exact F2P / P2P lists 1,086 + 9,020; acceptance criteria tested 676 / 676; mean mutation score 0.925; 7 candidates rejected by leakage and stub probes; controls null 0 / 243, reference 243 / 243; certificates re-checked 243 / 243 in 62 s. Flow: generated 64, passed 62, variants minted 186, re-proven 181, exported 243, rejected 7 (2 feature prompts quoted a reference line; 5 variants of mined tasks exposed a hidden test file).

**Speaker notes:** A task is exported only if every check passes. Exact per-test lists in SWE-bench vocabulary, every acceptance criterion tested, a mean mutation score of 0.925. The gate is not a rubber stamp: it rejected seven candidates for leakage, and none reached the export.

## Slide 7: "Add discount codes." Then prove it.

The organisers' example is our floor: one flagship family of 62, generated on ShopCart (78 tests of its own). Feature request SPRING20: 20% off, minimum spend $50.00, valid until 31 Mar 2026 23:59 UTC, single use, stacks with member tier discounts, case-insensitive. 9 acceptance criteria, each mapped to hidden tests. Multi-file reference: new `discounts.py` + `errors.py`, `cart.py`, `orders.py`, `__init__.py`. All 78 existing tests kept as PASS_TO_PASS.

**Speaker notes:** The flagship task is the organisers' own example. ForgeBench writes a realistic feature request with nine Given-When-Then criteria and a multi-file reference: a new discounts module plus changes to four existing files. Each criterion maps to hidden tests, and all 78 existing ShopCart tests must stay green, because a feature that breaks checkout is not a solution. Parameters such as percent or fixed amount, minimum spend, expiry and stacking produce distinct, verified tasks.

## Slide 8: One task. A family of proven twins.

Mean distance from parent: surface 0.192, structural 0.038, semantic 0.331. Variators used: rename 43, bug_swap 34, paraphrase 32, distractors 26, module_move 25, split_function 15, constant_change 3, requirement_change 3. 181 / 186 variants re-proven; 100% of 62 families span 2+ tiers; 2.1% cross-family near-duplicates (target under 5%); 0 exact duplicates.

**Speaker notes:** Variation is where cheap generators cheat, so we measure it. Surface variants rename and paraphrase, structural variants move code, semantic variants change the required behaviour and sit furthest from their parent. Every variant is a new task that must pass the full gate again: 181 of 186 did.

## Slide 9: Difficulty is measured, not guessed.

Local qwen2.5:7b (Ollama, CPU only, temperature 0): 12 / 16 solved, pass@1 0.75; bug fixes 8 / 8, implement-from-spec 4 / 8. Controls: reference 16 / 16, heuristic 0 / 16, null 0 / 16. Rasch IRT ability: qwen2.5:7b +1.10, heuristic -2.59. Memorisation probe: gap +0.00 between 8 originals and renamed twins (95% CI +0.00..+0.00).

**Speaker notes:** In the LLM run a local seven-billion-parameter model attempted every task. It solved all eight bug fixes but only four of eight features, so the tasks separate skills. A Rasch model puts tasks and solvers on one scale. Renamed twins double as a memorisation probe: same result on every pair, so no sign it relies on surface form. Answers are cached, so the run replays offline.

## Slide 10: Measured, not promised.

Bento: 243 tasks exported (62 base + 181 variants, 62 families, 14 domains; 148 bug fix, 95 feature, 207 Python, 36 JavaScript); mutation score 0.925 (4,491 / 4,856 killed; 93.8% of tasks at 0.8+); 676 / 676 criteria traced; 1,086 + 9,020 test ids; null 0 / 243 (reference 243 / 243, heuristic pass@1 0.029); 0 flagged vs HumanEval + MBPP (max similarity 0.188); lexical diversity 0.968 (coverage entropy 0.78 over 20 categories); 224 tests pass, 18 / 18 components real under `--strict`.

**Speaker notes:** Every number in this deck comes from three committed runs, and NUMBERS.md gives the command to recreate each one. Strict mode means no component silently fell back to a stub.

## Slide 11: Watch the factory think.

FORGE OS, the local dashboard. Features (PROVISIONAL, confirm before final build): Live Forge, Proof Replay, Task Studio, JARVIS copilot, Dataset Builder; also explorer, families, calibration, evidence, review queue, task galaxy. Screenshots: `dashboard/screenshots/01-overview.png`, `03-task-detail.png`, `07-review.png`.

**Speaker notes:** FORGE OS is the mission control. Start a run and watch tasks stream through each stage, replay any task's proof step by step, mint a custom task in the studio, ask the copilot questions in plain English with every number grounded in the run, and build a dataset slice to export.

## Slide 12: Same seed. Same bytes.

Full run, seed 7: `tasks.jsonl` SHA-256 159474b0578ab08c41c8c7b3bbed4e62bdb589ebb190dd32279c9cedb2a5d230. Demo run twice, same seed: byte-identical `94b19fd0...`; seed 8 gives a different dataset. 50.9 s live demo (16 tasks); 62 s to re-verify 243 certificates; 18 / 18 components real; CPU only, LLM answers cached.

**Speaker notes:** Reproducibility is a feature, not a promise. The same seed gives a byte-identical dataset; a different seed gives a different one. The live demo takes about 51 seconds, verification about a minute, all on a CPU with no network.

## Slide 13: What it does not do yet.

Amplifier added 0 tests in the full run (the 4 weak suites test class methods; it lifts the golden fixture 7 / 18 to 18 / 18). Real-model calibration covers 16 function-level tasks. Docker runner not tested on a live daemon; subprocess sandbox is for trusted code. MinHash catches near-verbatim reuse only. Next: class-aware amplifier, repo-level runs and more solvers, Docker by default, optional LLM decontaminator.

**Speaker notes:** We would rather show you the gaps than have you find them. Each one is the next step on the roadmap.

## Slide 14: A task factory for a data company.

Innodata already sells expert review and automated testing of agent-generated code, and custom RL environments [S71]. Cost: ~3 h expert review per hand-built Terminal-Bench 2.0 task [S33] vs ~19 min for all 243 certified tasks of the full run on one laptop CPU, no API spend. Exports: `tasks.jsonl` with certificates, SWE-bench JSONL, Hugging Face folder, `EVIDENCE.md` + datacard. Experts where it matters: risk-ranked review queue, approve / reject / flag saved to `review.jsonl`. Private and fresh: `--repo`, `--git-repo`; answers the call for "original, privately authored benchmarks" [S44].

**Speaker notes:** For a data company this is a production line. The gate does the mechanical checks, so expert time goes only where the evidence says it is needed. Output plugs into existing harnesses, and tasks can be minted privately from a client's own repository.

## Slide 15: Point it at your codebase.

`pip install -e ".[dashboard]"` · `python -m forgebench run --profile demo --strict` (16 proven tasks in ~51 s) · `python -m forgebench dashboard --runs submission/sample_run`. Repository: github.com/nitya-prakash-pandey-2005/forgebench. Ask: run it on one of your codebases and tell us which task families your evaluators need next. Thank you.

**Speaker notes:** Three commands, offline, no API key. Everything we showed is in the repository with the measured runs and the evidence report. Point ForgeBench at one of your codebases and tell us which task families your evaluators need next. Thank you.
