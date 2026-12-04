# Prior art: coding-task benchmarks, task factories and benchmark-quality research

Researched 26 Nov 2026. Every factual claim carries a key like `[S13]` that points to a row in `research/SOURCES.md` (URL, date opened, exact figures). Where a source did not state something, this file says "not stated" rather than guessing. Numbers are the sources' own; we did not re-measure them.

**Bottom line.** Real-world task *mining* has scaled from 2,294 tasks (SWE-bench, 2023) to hundreds of thousands of executable environments (SWE-Universe, 2026) `[S10][S20]`. Task *quality* has not kept pace: in 2026 OpenAI found material test or description defects in 59.4% of audited SWE-bench Verified problems, then estimated that ~30% of SWE-bench Pro tasks are broken `[S44][S45]`. Nobody we reviewed ships each task with a machine-checkable proof of test strength (mutation score), automatic hardening of weak tests, requirement-to-test traceability, re-validated variant families and a determinism proof in one pipeline. That combination is ForgeBench's gap. ForgeBench is **not** unique in scale, realism, language coverage or infrastructure; we say so in section 9.

---

## 1. Repository-level issue benchmarks (the SWE-bench family)

### SWE-bench (Princeton, 2023; ICLR 2024)
- **What:** fix a real GitHub issue in a real repository; graded by the repository's own tests. https://arxiv.org/abs/2310.06770
- **Scale:** 2,294 problems from 12 popular Python repositories. Best model at release (Claude 2) solved 1.96% `[S10]`.
- **How built / validated:** mined merged pull requests that resolve an issue and touch tests. Each instance stores the gold `patch`, a `test_patch`, `FAIL_TO_PASS` ("tests resolved by the PR") and `PASS_TO_PASS` ("tests that should pass before and after") `[S36]`. ForgeBench adopts exactly this vocabulary.
- **Known weaknesses:** solution leakage in issue text (32.67% of successful patches) and weak tests (31.08% of passing patches suspicious) `[S40]`; insufficient tests let 345 wrong patches pass `[S41]`; 29.6% of "plausible" patches behave differently from the gold patch `[S42]`; models recall file paths from memory (76% vs 53% on unseen repos) `[S43]`. Test strength is not measured per task.

### SWE-bench Verified (OpenAI, Aug 2024)
- **What:** a 500-task human-screened subset. https://openai.com/index/introducing-swe-bench-verified/
- **How built:** 93 Python developers annotated 1,699 random samples; 68.3% were filtered out (38.3% underspecified statements, 61.1% tests that may unfairly reject valid solutions) `[S11]`.
- **Known weaknesses:** in Feb 2026 OpenAI stopped reporting it: 59.4% of 138 audited hard problems had material test-design or description issues (too-narrow tests 35.5%, too-wide tests 18.8%), and every frontier model tested could reproduce some gold patches or verbatim problem details `[S44]`. https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified/

### SWE-bench Multimodal (2024)
- 617 tasks from 17 JavaScript libraries with visual, user-facing bugs; best system 12% at release `[S12]`. https://arxiv.org/abs/2410.03859
- Shows the family moving beyond Python; same mining recipe and the same test-quality blind spot.

### SWE-Bench Pro (Scale AI, Sep 2025)
- **What:** long-horizon tasks with human-written problem statements and **requirements**. https://scale.com/blog/swe-bench-pro , https://arxiv.org/abs/2509.16941
- **Scale:** 1,865 instances (731 public, 858 held-out, 276 commercial) over 41 repositories; patches average 107.4 lines across 4.1 files; GPT-5 23.3% and Claude Opus 4.1 23.1% on the public set at launch `[S13]`.
- **Contamination strategy:** public set only from strong-copyleft (GPL) repositories, plus held-out and private commercial sets `[S13]`.
- **Known weaknesses:** OpenAI's July 2026 audit flagged 27.4% (automated) to 34.1% (human) of the 731 public tasks as broken: overly strict tests, underspecified prompts, **low-coverage tests that let incomplete fixes pass** (most common issue for 9.4% of the benchmark per humans) and misleading prompts; OpenAI retracted its recommendation of Pro `[S45]`. A vendor audit reported by press found Pro's verifiers accepted wrong implementations 8.5% and rejected correct ones 24% of the time, and that containers shipped full `.git` history, which some agents used to read the gold fix `[S46]` (vendor figures, not peer reviewed).

### SWE-bench-Live (2025)
- 1,319 initial tasks from 93 repositories, issues created since 2024, automated curation, "live-updatable"; reports a substantial performance gap versus static SWE-bench `[S14]`. https://arxiv.org/abs/2505.23419
- Answers contamination with **freshness**; does not address test strength.

### SWE-rebench (2025) and SWE-rebench V2 (2026)
- V1: automated pipeline, 21,000+ interactive Python tasks; decontaminated leaderboard from fresh tasks; finds some SWE-bench Verified scores "might be inflated due to contamination" `[S18]`. https://arxiv.org/abs/2505.20411
- V2: 32,079 tasks in 20 languages from 3,617 repositories; an interactive setup agent writes install and test procedures; an ensemble of LLM judges filters unsound instances, checked against human SWE-bench labels; 120,000+ extra tasks `[S19]`. https://arxiv.org/abs/2602.23866
- Strongest public example of an automated, multi-language task factory. Quality filter is LLM judgement, not mutation-based test strength.

## 2. Training-environment factories (2024-2026)

| System | What it does | Scale | Validation | Gap vs ForgeBench | URL |
|---|---|---|---|---|---|
| SWE-Gym (Dec 2024) | real Python tasks with executable environments for training agents and verifiers | 2,438 instances `[S15]` | repository unit tests | no test-strength measure; fixed task set | https://arxiv.org/abs/2412.21139 |
| SWE-smith (Apr 2025) | given **any** Python codebase, synthesises 100s-1,000s of tasks that break existing tests | 50k instances, 128 repos `[S16]` | the repo's own tests break, then pass with the fix | closest to "from an existing codebase" bug tasks; no requirements/ACs, no mutation gate, no variant families | https://arxiv.org/abs/2504.21798 |
| R2E-Gym / AgentGym (Apr 2025) | procedural environments from commits; SYNGEN back-translates commits and **generates tests** | "more than 8.7K tasks" `[S17]` | hybrid execution-based + execution-free verifiers | generated tests are not mutation-scored | https://arxiv.org/abs/2504.07164 |
| SWE-Factory (Jun 2025) | multi-agent environment builder + exit-code grading for automated fail2pass validation | 671 issues -> 337 valid (~46%), $0.047 per instance `[S48]` | fail2pass, F1 0.99 vs manual | validates F2P only; no P2P/AC/mutation evidence reported | https://arxiv.org/abs/2506.10954 |
| Scale-SWE (Feb 2026) | three agents: environment builder, unit-test creator, problem-statement writer | 100k verified instances from 6M PRs, 5,200 repos `[S21]` | "verified" (method not in abstract) | test strength not reported | https://arxiv.org/abs/2602.09892 |
| SWE-Universe (Feb 2026) | building agent with "iterative self-verification and in-loop hacking detection" | 807,693 environments `[S20]` | self-verification + hacking detection | scale leader; no per-task strength certificate reported | https://arxiv.org/abs/2602.02361 |
| SWE-Hub (Feb 2026) | production system: Env Agent, SWE-Scale bug synthesis, Bug Agent issue writing, SWE-Architect requirements-to-repo tasks | not stated in abstract `[S22]` | "cluster-scale validation" | closest industrial analogue; validation criteria not public in abstract | https://arxiv.org/abs/2603.00575 |

Takeaway: industry treats task generation as a **factory** problem (environments, graders, scale). Their verifiers mostly answer "does the gold patch flip the tests?" The 2026 audits `[S44][S45][S46]` show that question is not enough.

## 3. Feature-implementation and requirements-driven benchmarks
- **FEA-Bench** (ACL 2025): new-feature implementation from PRs in 83 repositories, unit tests per instance; models do "significantly worse" than on issue fixing `[S23]`. https://arxiv.org/abs/2503.06680
- **FeatBench** (2025-26): 157 feature tasks from 27 repositories with natural-language requirements and an automated pipeline for new versions; best 29.94%; agents' "aggressive implementation" causes "scope creep" and "widespread regressions" `[S24]`. That regression finding is direct evidence that PASS_TO_PASS checks matter for feature tasks like "add discount codes". https://arxiv.org/abs/2509.22237
- **PRDBench** (2025-26): 50 projects with Product Requirement Documents, built by agents under human supervision; argues unit tests are rigid and trains PRDJudge ("over 90% human alignment" in fixed-interface settings) `[S49]`. https://arxiv.org/abs/2510.24358

ForgeBench's flagship is a feature task (discount codes in a shopping app). Its distinguishing move is **acceptance criteria with an explicit AC -> test map**, verified by execution, rather than an LLM judge.

## 4. Function-level code benchmarks
| Benchmark | Scale and construction | Known weakness / lesson | URL |
|---|---|---|---|
| HumanEval (2021) | 164 hand-written problems, docstring -> function, MIT `[S25]` | small, saturated, contaminated: 8-18% overlap with RedPajama / StarCoder data `[S60]` | https://arxiv.org/abs/2107.03374 |
| MBPP (2021) | 974 crowd-sourced problems, each with 3 tests, CC-BY-4.0 `[S26]` | three tests per problem is thin | https://arxiv.org/abs/2108.07732 |
| EvalPlus: HumanEval+ / MBPP+ (2023) | HumanEval+ adds 80x more tests `[S27]` | pass@k fell by up to 19.3-28.9%; rankings flipped: **weak tests mis-rank models** | https://arxiv.org/abs/2305.01210 |
| LiveCodeBench (2024) | 400 contest problems (May 2023-May 2024), time-windowed `[S28]` | DeepSeek models drop sharply on problems after Sep 2023: **contamination is measurable** | https://arxiv.org/abs/2403.07974 |
| BigCodeBench (2024) | 1,140 tasks, 139 libraries, 5.6 tests/task, 99% branch coverage `[S29]` | coverage reported, mutation strength not | https://arxiv.org/abs/2406.15877 |
| EvoEval (2024) | 828 problems evolved from HumanEval into 7 benchmarks `[S30]` | average 39.4% drop, "drastic ranking changes": **variation exposes overfitting** | https://arxiv.org/abs/2403.19114 |
| CRUXEval (2024) | 800 short functions; predict input or output `[S31]` | reasoning about execution, not authoring tasks | https://arxiv.org/abs/2401.03065 |
| Aider polyglot (2024) | 225 Exercism exercises in 6 languages `[S32]` | old benchmark saturated past 80%; new set keeps problems solved by <= 3 of 7 models: **model-calibrated difficulty** has precedent | https://aider.chat/2024/12/21/polyglot.html |

## 5. Studies of weak tests, leakage and inflated scores
| Study | Finding | Implication for a task factory |
|---|---|---|
| SWE-Bench+ (2024) `[S40]` | 32.67% of successful patches had the solution in the issue; 31.08% passed due to weak tests; SWE-Agent+GPT-4 12.47% -> 3.97% after filtering | screen prompts for solution leakage; measure test strength |
| UTBoost (ACL 2025) `[S41]` | LLM-generated extra tests found 36 under-tested tasks and 345 wrong patches marked as passing; 40.9% (Lite) and 24.4% (Verified) of leaderboard entries affected | tests must be **augmented automatically**, before release |
| PatchDiff study (2025) `[S42]` | 29.6% of plausible patches behave differently from gold; resolution rates inflated by 6.2 points | differential testing against the reference is the right tool |
| SWE-Bench Illusion (2025) `[S43]` | file-path recall 76% (Verified) vs 53% (unseen repos) | probe memorisation with fresh or perturbed variants |
| OpenAI on Verified (Feb 2026) `[S44]` | 59.4% of audited problems flawed (too narrow 35.5%, too wide 18.8%) | every test should trace to a stated requirement (too wide) and tests must not pin implementation details (too narrow) |
| OpenAI on Pro (Jul 2026) `[S45]` | ~30% of tasks broken; low-coverage tests let incomplete fixes pass | test strength must be a release gate, not an audit after the fact |
| Datacurve audit, via press (May 2026) `[S46]` | verifier false-positive 8.5%, false-negative 24%; gold fix readable from `.git` history | ship workspaces without history; probe for reference leakage |

## 6. Test strength: mutation testing and test amplification
- **Mutation analysis is a valid proxy for real faults:** on 357 real faults in 5 applications (321k LOC), mutant detection correlates significantly with real-fault detection, independent of coverage `[S50]`. https://homes.cs.washington.edu/~mernst/pubs/mutation-effectiveness-fse2014-abstract.html
- **Tools:** mutmut (BSD-3, needs POSIX, so Windows users need WSL) `[S52]`; Cosmic Ray (MIT) `[S53]`. ForgeBench uses its own AST mutator so it runs natively on Windows and inside the task sandbox.
- **Mutation-guided test generation in industry:** Meta's ACH generates issue-specific mutants the current tests miss, then writes tests that kill them; 9,095 mutants and 571 hardening tests across 7 platforms, 73% of tests accepted by engineers `[S51]`. https://arxiv.org/abs/2501.12862 . **Honest note:** "mutation-guided test hardening" is therefore not a new idea. ForgeBench's contribution is using it as an automatic **gate and repair step inside a benchmark factory**, with before/after scores recorded per task.
- **Benchmark test augmentation:** EvalPlus (80x tests) `[S27]` and UTBoost (LLM test generation) `[S41]` show that augmenting tests changes leaderboards. Both are applied after a benchmark exists; ForgeBench hardens tests before a task is released.

## 7. Contamination detection
| Method | Idea | Strength / limit | Source |
|---|---|---|---|
| n-gram / MinHash overlap | near-duplicate text against a corpus | cheap, offline; misses paraphrases: rephrased test data "can easily bypass" n-gram decontamination, and a 13B model trained on rephrased data matched GPT-4 `[S60]` | https://arxiv.org/abs/2311.04850 |
| LLM decontaminator | an LLM judges semantic equivalence | catches paraphrase; costs model calls `[S60]` | same |
| Min-K% Prob | low-probability outlier tokens signal unseen text | needs model log-probabilities; no corpus needed `[S61]` | https://arxiv.org/abs/2310.16789 |
| Time windows | only score problems published after a model's cutoff | strong, needs dated sources `[S28][S14][S18]` | https://livecodebench.github.io/ |
| Licence / privacy | copyleft public set + private held-out sets | legal deterrent, not proof `[S13]` | https://scale.com/blog/swe-bench-pro |
| Perturbation gap | compare a model on an original vs a semantics-preserving variant | detects memorisation without the training corpus `[S43][S30]` | https://arxiv.org/abs/2506.12286 |

ForgeBench uses two of these: MinHash similarity against hashed signatures of HumanEval/MBPP (cheap, near-verbatim only) and a **perturbation-gap memorisation probe** across each variant family. Its main defence is structural: tasks are generated fresh and privately, so they are new by construction.

## 8. Difficulty: item response theory and robustness
- **IRT for AI evals:** tinyBenchmarks shows 100 curated examples suffice to estimate MMLU (14K items) performance, using IRT-based anchor points and estimators (IRT, p-IRT, gp-IRT) `[S62]`. https://arxiv.org/abs/2402.14992 . ForgeBench fits a Rasch (1PL) model on its solver x task matrix to give each task a difficulty on a common scale. With 3-5 solvers this is coarse; we report it as such.
- **Robustness benchmarks:** ReCode applies 30+ code-specific perturbations to docstrings, names, syntax and format of HumanEval/MBPP and reports worst-case robustness `[S63]`; EvoEval's semantic-preserving and semantic-altering families show average 39.4% drops `[S30]`. ForgeBench's surface / structural / semantic tiers follow the same idea, but every variant is re-run through the proof gate and keeps its measured distance from the parent.
- **Human calibration is expensive:** METR's HCAST used 563 human baseline attempts and over 1,500 hours for 189 tasks `[S34]`. Model-based calibration (Aider `[S32]`, OpenAI's 64-run o3 filter `[S44]`) is the cheap substitute; ForgeBench automates it.

---

## 9. Feature matrix

Legend: **Y** = yes, stated in the cited source; **P** = partial; **N** = no or not reported in the sources we opened; **?** = not stated. ForgeBench column: measured in the committed sample runs (`submission/sample_run/NUMBERS.md`).

| System | From any codebase | Requirements / ACs | Reference solution | F2P / P2P | Mutation strength | Auto test hardening | Variation families | Difficulty from real models | Contamination check | Reproducibility proof | Human review queue |
|---|---|---|---|---|---|---|---|---|---|---|---|
| SWE-bench `[S10][S36]` | P (pipeline, 12 repos) | N (issue text) | Y (gold patch) | Y | N | N | N | N | N | P (Docker harness) | N |
| SWE-bench Verified `[S11]` | N | N | Y | Y | N | N | N | N | N | P | Y (one-off campaign) |
| SWE-Bench Pro `[S13]` | N | Y (human-written) | Y | ? | N | N | N | N | Y (copyleft + private sets) | ? | Y (human augmentation) |
| SWE-bench-Live `[S14]` | Y | N | Y | ? | N | N | N | N | Y (recency) | ? | N |
| SWE-rebench V2 `[S19]` | Y (20 languages) | N | Y | Y (F2P) | N | N | N | N | Y (fresh tasks) | Y (pre-built images) | P (LLM judges) |
| SWE-Gym `[S15]` | N | N | Y | ? | N | N | N | N | N | Y (executable envs) | N |
| SWE-smith `[S16]` | Y (any Python repo) | N | Y | Y (breaks existing tests) | N | N | P (several synthesis strategies) | N | N | P | N |
| R2E-Gym `[S17]` | Y (commits) | N | Y | ? | N | P (generated tests) | N | N | N | ? | N |
| SWE-Factory `[S48]` | Y | N | Y | Y (F2P) | N | N | N | N | N | Y (built envs) | N |
| SWE-Universe `[S20]` | Y | N | Y | ? | N | N | N | N | N | ? | P (hacking detection) |
| FeatBench `[S24]` | Y (pipeline) | P (NL requirements) | Y | ? | N | N | N | N | Y (new versions) | ? | N |
| PRDBench `[S49]` | N | Y (PRDs) | ? | N (LLM judge) | N | N | N | N | N | ? | Y |
| HumanEval / MBPP `[S25][S26]` | N | N | Y | N | N | N | N | N | N | N | N |
| EvalPlus `[S27]` | N | N | Y | N | N | Y (80x tests) | N | N | N | N | N |
| LiveCodeBench `[S28]` | N | N | N (contest problems) | N | N | N | N | N | Y (time windows) | N | N |
| BigCodeBench `[S29]` | N | N | Y | N | N (coverage 99%) | N | N | N | N | N | Y (human-curated) |
| EvoEval `[S30]` | N | N | Y | N | N | N | Y (7 evolved sets) | N | P (overfitting signal) | N | ? |
| ReCode `[S63]` | N | N | N | N | N | N | Y (30+ perturbations) | N | N | N | N |
| Aider polyglot `[S32]` | N | N | Y (Exercism) | N | N | N | N | Y (kept problems solved by <= 3 of 7 models) | N | N | N |
| Meta ACH (tool) `[S51]` | Y (production code) | N | n/a | n/a | Y | Y (mutation-guided) | N | N | N | N | Y (engineer review) |
| **ForgeBench (measured 4 Dec 2026)** | **Y** (bundled apps + any local Python repo + git history; 5 generators in the full run) | **Y** (676 / 676 ACs mapped to tests) | **Y** (multi-file) | **Y** (1,086 F2P + 9,020 P2P) | **Y** (measured per task, mean 0.925; reported, not a reject floor) | **P** (works on the golden fixture; 0 tests added in the full run) | **Y** (3 tiers, 181 / 186 re-validated, distance) | **P** (local 7B LLM on 16 function-level tasks, Rasch IRT) | **Y** (MinHash screen + memorisation probe) | **Y** (byte-identical rerun + certificate + `verify`) | **Y** (dashboard queue) |

### Where ForgeBench is unique
1. **Proof-carrying tasks.** Each task ships a certificate that bundles reference-passes x3, starting-state-fails, F2P/P2P lists, AC coverage, mutation score, leakage and stub probes, and hashes; `forgebench verify` re-checks it. None of the systems above publishes per-task test strength.
2. **Weak tests are repaired, not just rejected.** Surviving mutants drive differential test generation against the reference, and the before/after mutation score is stored per task. EvalPlus and UTBoost augment tests after release `[S27][S41]`; ACH hardens production code `[S51]`; we did not find a benchmark factory that hardens each task's tests before release. Measured status (4 Dec 2026): the amplifier works on the golden weak-test fixture (7/18 -> 18/18 mutants killed with 2 added tests) but added 0 tests in the full sample run, because the 4 weak suites there test class methods; see `submission/sample_run/NUMBERS.md`.
3. **Traceability from requirement to test.** SWE-Bench Pro and PRDBench write requirements `[S13][S49]`, but neither (per the sources opened) maps each acceptance criterion to the tests that check it. The map also lets us flag "too wide" tests (tests that check nothing in the requirements), the second-largest flaw class in OpenAI's Verified audit `[S44]`.
4. **Variation with proof.** Variant families exist in EvoEval and ReCode `[S30][S63]`; ForgeBench re-validates every variant through the same gate and records its measured distance and tier.
5. **Determinism as evidence.** Same seed, byte-identical dataset, with the hash in the run summary. The problem statement explicitly asks for "repeatable" challenges `[S1]`.
6. **Runs on a laptop, offline.** No Docker, no API key, no GPU needed for the demo profile.

### Where ForgeBench is NOT unique or is weaker (say this before a judge does)
- **Scale and realism:** SWE-rebench V2 has 32,079 real tasks in 20 languages, SWE-Universe 807,693 environments `[S19][S20]`. Our full sample run has 243 tasks (62 base + 181 variants), mostly from bundled apps, injected bugs and seed functions.
- **Real human-written issues:** mined benchmarks use real issues; our requirements are template- or LLM-written. GitMiner gives a real-history path, but on small bundled histories.
- **Languages:** Python first, JavaScript for selected tasks; others are roadmap.
- **Contamination:** MinHash catches near-verbatim reuse only; paraphrased contamination needs an LLM decontaminator `[S60]` or time windows `[S28]`.
- **Calibration depth:** one local 7B model plus deterministic baselines gives a coarse ladder; IRT with few solvers has wide error bars.
- **Mutation testing limits:** equivalent mutants cap the reachable score; mutation score correlates with, but does not equal, real-fault detection `[S50]`.
- **Ideas with precedent:** F2P/P2P (SWE-bench), mutation-guided test generation (ACH), test augmentation (EvalPlus, UTBoost), perturbation families (EvoEval, ReCode), IRT (tinyBenchmarks), model-calibrated difficulty (Aider). Our claim is the **integration as release gates with per-task evidence**, not any single technique.

## 10. Design implications
1. Use SWE-bench field names (`FAIL_TO_PASS`, `PASS_TO_PASS`, `patch`, `test_patch`, `problem_statement`) in the export so judges and buyers recognise them `[S36]`.
2. Add a **test -> AC reverse map** and flag orphan tests ("too wide", `[S44]`).
3. Add an **implementation-independence probe** against "too narrow" tests `[S44][S45]`: apply semantics-preserving rewrites to the reference (rename private helpers, reorder independent statements) and require that the hidden tests still pass.
4. Ship workspaces with **no VCS history** and scan for reference fragments in the prompt and workspace `[S40][S46]`.
5. Report a **solver false-pass audit**: tasks a weak solver passes are reviewed, since low-coverage tests let incomplete fixes pass `[S45]`.
6. Keep calling MinHash what it is (near-duplicate detection) and pair it with the memorisation probe `[S60][S43]`.
