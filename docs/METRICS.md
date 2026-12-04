# ForgeBench metrics (v2)

Every number ForgeBench prints, writes to `summary.json` / `EVIDENCE.md` or shows on the dashboard is defined here: its inputs (fields of `forgebench/models.py` and the SPEC section 4 conventions), its formula, and what a good value looks like. Run values below come from the three committed sample runs in `submission/sample_run/` (`full/`, `llm/`, `demo/`); the master sheet is `submission/sample_run/NUMBERS.md`.

The exact formulas live next to the code (`forgebench/validate/` gate, `forgebench/variation/diversity.py` diversity, `forgebench/calibrate/` calibration, `forgebench/report/export.py` summary). Where this page and the code disagree, the code wins and this page gets fixed.

Notation: `G` = candidate tasks from generators; `V ⊆ G` = tasks whose `ValidationReport.valid` is true; `R` = variants; `C` = calibration results; `S` = non-control solvers.

The metrics answer the problem statement's three words `[S1]`:

| PS word | Metrics |
|---|---|
| **Different** | diversity score, coverage entropy, near-duplicate rate, variant distance per tier, family sizes |
| **Reliable** | validity yield, per-check pass rates, F2P/P2P, AC coverage, mutation score before/after amplification, stub and leakage probes, controls, false-pass rate, difficulty, IRT, contamination, memorisation gap |
| **Repeatable** | determinism hash, certificate verification rate, LLM cache replay |

---

## 1. Validity yield

```
validity_yield          = |V| / |G|
variant_validity_yield  = |{ r in R : valid(r) }| / |R|
```

A task is valid only if every proof-gate check in section 2 passes. Rejected tasks keep their `reasons`; the dashboard and `EVIDENCE.md` show a rejection-reason histogram, so the yield is auditable. Reported overall, per generator (`source.generator`), per `TaskKind` and per variant tier. A yield below 100% is expected: it shows the gate rejects things.

Run values (`full/`): base tasks 62 / 64 valid (96.9 %); variants 181 / 186 valid (97.3 %); all candidates 243 / 250 (97.2 %). All 7 rejections were for leakage (2 feature prompts quoted a reference line; 5 variants of mined tasks exposed a hidden test file in the workspace).

## 2. Proof-gate checks

Each check is stored as `ValidationReport.details.checks[name] = {ok, detail}`.

| Check | Rule | Field |
|---|---|---|
| `reference_passes` | workspace + reference -> every hidden test passes, in each of 3 clean runs | `reference_passes` |
| `not_flaky` | the per-test outcome vector is identical across the 3 runs | `flaky == False` |
| `original_fails` | untouched workspace -> at least one hidden test fails | `original_fails` |
| `f2p_p2p` | see 2.1; no test may go from pass to fail (P2F) | `details.fail_to_pass`, `details.pass_to_pass` |
| `ac_coverage` | see 2.2 | `details.ac_coverage` |
| `leakage` | no reference-only line appears in the prompt or workspace; no VCS metadata in the workspace | `details.leakage` |
| `stub_probe` | stub solutions (workspace unchanged; functions returning a constant / `None`) fail | `details.stub_probe` |
| `mutation` | mutation score measured and recorded; rejects below `τ_mut` (section 3) only when `min_mutation_score` > 0 | `mutation_score` |
| `certificate` | hashes and verdicts recorded; `forgebench verify` recomputes them | `details.certificate` |

### 2.1 FAIL_TO_PASS and PASS_TO_PASS

For each hidden test `t`, let `before(t)` be its outcome on the untouched workspace and `after(t)` its outcome with the reference applied (same sandbox, per-test results):

```
FAIL_TO_PASS = { t : before(t) = fail and after(t) = pass }
PASS_TO_PASS = { t : before(t) = pass and after(t) = pass }
P2F          = { t : before(t) = pass and after(t) = fail }      must be empty
F2F          = { t : after(t)  = fail }                          must be empty (reference passes)
```

A valid task needs `|FAIL_TO_PASS| >= 1`. For repository tasks, the repository's existing suite contributes PASS_TO_PASS tests, which catch regressions (agents implementing features tend to break existing behaviour `[S24]`). Test ids are pytest node ids (`tests/test_x.py::test_name`) or `node:test` names, as in SWE-bench `[S36]`.

### 2.2 Acceptance-criterion coverage

`metadata.requirements` holds `AC1 ... ACn`; `metadata.ac_to_tests` maps each AC id to test ids.

```
covered(AC)  = ac_to_tests[AC] is non-empty and every mapped test is in FAIL_TO_PASS ∪ PASS_TO_PASS
ac_coverage  = |{ AC : covered(AC) }| / n
orphan_tests = hidden tests that appear in no ac_to_tests entry and not in the repository's PASS_TO_PASS suite   (recommended, P1-1)
```

Target: `ac_coverage = 1.0` for every exported feature task; orphan tests send a task to review, because tests checking behaviour the requirements never asked for were 18.8% of the flaws OpenAI found in SWE-bench Verified `[S44]`.

Run value (`full/`): 676 / 676 ACs on 168 tasks covered (100 %). 13 of those 168 tasks also carry hidden tests that map to no AC (`details.ac_coverage.orphan_tests`); this is recorded for review, not used to reject.

## 3. Mutation score (test strength)

The `MutationTester` applies small AST mutations to the files the reference changes (comparison and boundary flips, arithmetic swaps, constant perturbation, boolean negation, `and`/`or` swaps, statement or `return` removal) and runs the hidden tests on each mutant:

```
mutation_score = mutants_killed / mutants_total      (0..1; None when no mutant could be generated)
```

A mutant is killed when at least one hidden test fails on it. `max_mutants` caps the work per task (default 20). Equivalent mutants (no behaviour change) can never be killed, so 1.0 is not always reachable; mutation scores correlate with real-fault detection but are not a proof `[S50]`.

Run values (`full/`): 4,856 mutants, 4,491 killed; mean 0.925, median 0.95, min 0.50; 93.8 % of tasks at >= 0.8. In the sample runs `min_mutation_score` is 0 (gate off: the score is measured, not used to reject); the report card sends tasks below 0.6 to the review queue (2 tasks).

## 4. Amplification (self-hardening)

For tasks with surviving mutants, the `TestAmplifier` adds differential tests (reference output as the oracle) and the task is re-validated:

```
amplification_gain     = mutation_score_after - mutation_score_before
amplified_share        = |{ t : added_tests(t) > 0 }| / |tasks with surviving mutants|
residual_survivors     = surviving mutants no generated input distinguishes (likely equivalent; reported, not hidden)
```

Stored per task in `metadata.amplification = {before, after, added_tests, file}` and `details.amplification`.

Run values (`full/`): 4 base suites were below the 0.8 target; the amplifier added 0 tests to them (they test class methods; it currently probes plain functions with literal arguments), so 0 tasks were amplified. On the golden weak-test fixture (`tests/test_amplify.py`) it lifts the mutation score from 7/18 to 18/18 by adding 2 tests.

## 5. Diversity ("different")

Implemented in `forgebench/variation/diversity.py`. Texts are tokenised with a code-aware tokenizer; shingles are hashed token k-grams; MinHash uses 128 permutations.

**Lexical diversity:** `1 - mean pairwise Jaccard(shingles_5(task_i), shingles_5(task_j))` over all pairs (or a seeded sample). A cross-family variant excludes pairs from the same family.

**Category coverage:** normalised Shannon entropy over the label `(kind, bug tag, language)`:

```
coverage = H(labels) / log(K)          K = number of distinct labels; 0 if K <= 1
```

**Near-duplicate rate:** pairs with estimated Jaccard >= 0.8 (MinHash + LSH proposals, exact verification), reported separately for same-family and cross-family pairs. Cross-family near-duplicates are the ones that matter. Each task is fingerprinted on what makes it *this* task: the prompt, the reference diff and the FAIL_TO_PASS tests, not the whole workspace (two unrelated tasks on the same 40-file repo share >95 % of their files, so whole-workspace shingles would call every pair a near-duplicate). Inside the variation engine, siblings are screened the same way on what each variant changed relative to its parent.

**Task distance** (used for every variant's `metadata.variation.distance`):

```
distance = 0.20·d_prompt + 0.25·d_code + 0.20·d_patch + 0.15·d_tests + 0.20·d_ast
d_prompt = 1 - J(word 3-grams of title + prompt)
d_code   = 1 - J(token 5-grams of visible non-test files)
d_patch  = 1 - J(token 3-grams of the +/- lines of workspace -> reference diff)
d_tests  = 1 - J(token 5-grams of hidden tests)
d_ast    = 1 - weighted Jaccard of identifier-free AST node-type and parent>child histograms
           (a language-neutral structure profile when JavaScript is involved)
```

0 means identical content, 1 means nothing in common. Distances are reported per tier and per variator; semantic variants should sit further from the parent than surface variants. The diversity report also carries a behavioural `semantic_delta` for semantic variants (definition in `forgebench/variation/diversity.py`).

Run values (`full/`): lexical diversity 0.968 (cross-family 0.976), coverage entropy 0.78 over 20 categories, exact duplicates 0, cross-family near-duplicate rate 2.1 % (target < 5 %), mean distance surface / structural / semantic 0.192 / 0.038 / 0.331.

## 6. pass@k

For a task with `n` sampled attempts by one solver, `c` of which pass, ForgeBench uses the unbiased estimator of Chen et al. 2021 `[S25]`:

```
pass@k = 1 - C(n - c, k) / C(n, k)     (1 if n - c < k; undefined if k > n)
```

Computed in the numerically stable product form `1 - prod_{i=n-c+1..n} (1 - k/i)`. The dataset value is the mean over tasks; Wilson score intervals are reported for solve rates. Deterministic solvers have `n = 1`.

**Controls** test the harness on every task:

| Solver | Required pass@1 | If violated |
|---|---|---|
| `null` (workspace unchanged) | 0 | the task is trivial: gate bug |
| `reference` (applies `reference_solution`) | 1 | overlay or harness bug |

Run values: `qwen2.5:7b` pass@1 0.75 (12 / 16, `llm/`); heuristic pass@1 0 / 16 (`llm/`) and 0.029 (`full/`); null 0, reference 1.0 in every run.

## 7. Difficulty tiers

`CalibrationResult.pass_rate` = fraction of non-control solvers that pass.

| Tier | Rule (defaults) |
|---|---|
| `easy` | pass_rate >= 0.67 |
| `medium` | 0.34 <= pass_rate < 0.67 |
| `hard` | 0 < pass_rate < 0.34 |
| `unsolved` | pass_rate = 0 (still valid: the reference passes) |

Unsolved tasks are either genuinely hard or under-specified; with only offline baselines most tasks are "unsolved", so tiers mean something only once a real model is in the ladder. Thresholds are configurable and stored with the run.

Run distribution: `llm/` (with `qwen2.5:7b`): 12 medium, 4 unsolved of 16. `full/` (offline baselines only): 7 easy, 236 unsolved of 243.

## 8. IRT difficulty (Rasch model)

On the binary matrix `y_ij` (solver `j` solved task `i`), the 1-parameter logistic (Rasch) model is

```
P(y_ij = 1) = σ(θ_j - b_i)          σ(x) = 1 / (1 + e^-x)
```

`b_i` is task difficulty and `θ_j` solver ability on one logit scale. `irt.fit_from_calibrations` returns `task_difficulty`, `solver_ability` and `converged` (fitting details and regularisation in `forgebench/calibrate/irt.py`). Tasks solved by every solver or by none have no finite maximum-likelihood estimate without regularisation; with only a handful of solvers the estimates are coarse and are reported with that caveat. IRT is the standard way to put items on a common scale; tinyBenchmarks uses IRT-based estimators to evaluate LLMs from 100 curated examples `[S62]`.

Run values (`llm/`): 2 non-control solvers, 16 tasks, MAP fit converged in 12 iterations; task difficulty `b` from -0.26 to 1.15; ability `qwen2.5:7b` +1.10, heuristic -2.59.

## 9. Memorisation gap (robustness)

Surface variants change names and wording but not behaviour. For solver `s` and the set of (parent, surface variant) pairs:

```
gap_s = pass_rate_s(parents) - pass_rate_s(surface variants)
discordant pairs: b = parent solved & variant failed, c = parent failed & variant solved
significance: exact McNemar test on (b, c)
```

A positive, significant gap means the solver relies on surface form: memorisation, not reasoning `[S43]`. Reported only where enough pairs exist; otherwise "insufficient data".

Run value (`llm/`): `qwen2.5:7b` gap +0.00 over 8 original / renamed-variant pairs (95 % bootstrap CI +0.00..+0.00); McNemar not applicable (no discordant pairs). This is no evidence of memorisation on these tasks, not proof of its absence.

## 10. Contamination screen

`ContaminationChecker` compares each task with **hashed MinHash signatures** of public benchmark items (HumanEval, MBPP; no raw benchmark text is bundled):

```
contamination_score = max over corpus items d of estimated Jaccard(shingles(task), shingles(d))
contaminated        = contamination_score >= τ_contam            (default 0.8)
```

The nearest match is stored in `details.contamination_match = {id, source, score}`. This is a **near-duplicate screen**: paraphrased or translated contamination can bypass n-gram methods `[S60]`, so we never call a task "contamination-free". ForgeBench's main defence is structural: tasks are generated fresh and kept private.

Run values (`full/`): 243 tasks screened against 164 HumanEval + 974 MBPP signatures; max similarity 0.188; 0 flagged at 0.8.

## 11. False-pass rate (recommended, P1-3)

```
false_pass_rate = |{ t : heuristic or stub solver passes t }| / |exported tasks|
```

A weak solver passing a task suggests low-coverage tests, the defect class OpenAI found most often in SWE-Bench Pro reviews `[S45]`. Flagged tasks go to the review queue. Run value (`full/report_card.json`): 5 of 243 tasks flagged (heuristic patch passes but differs from the reference).

## 12. Determinism ("repeatable")

```
tasks_sha256 = SHA-256(bytes of tasks.jsonl)
code_sha256  = SHA-256 over the ForgeBench package sources (sorted paths)
repeatable   = tasks_sha256(run 1, seed S) == tasks_sha256(run 2, seed S)
```

`forgebench verify-repro` runs the pipeline twice and compares; different seeds should produce different hashes. Certificates make single tasks checkable: `certificate_verify_rate = verified certificates / exported tasks`. LLM calls replay from the on-disk cache, so calibration is repeatable too.

Run values: `full/` seed 7, `tasks_sha256 = 159474b0578ab08c41c8c7b3bbed4e62bdb589ebb190dd32279c9cedb2a5d230`. `verify-repro --profile demo`: same seed -> byte-identical `tasks.jsonl` (`94b19fd0...`), seed 8 -> different. Certificates: `forgebench verify submission/sample_run/full` re-verified 243 / 243 in 62 s.

## 13. Review-queue criteria

In this build the report card queues a task for expert review when its mutation score is below 0.6, when its contamination score is >= `τ_contam`, or when a weak solver (null or heuristic) passes it with a patch that differs from the reference. Expert decisions from the dashboard are appended to `review.jsonl`.

Run value (`full/`): 7 of 243 tasks need a human (2 below 0.6 mutation score, 5 weak-solver passes). The dashboard's review page additionally ranks every task by a risk score built from the same signals plus unsolved-by-all-solvers and near-duplicate-of-parent, so an expert can work from the riskiest task down.

## 14. Operational metrics

| Metric | Definition | Run value |
|---|---|---|
| Throughput | valid tasks exported per wall-clock minute | `full/`: 243 tasks in 1,159 s (~19 min), about 12.6 per minute |
| Machine time per task | total runtime / exported tasks | about 4.8 s (`full/`, 8 workers, 12-thread laptop) |
| Demo profile runtime | wall clock of `forgebench run --profile demo` | 50.9 s (`verify-repro` runs: 44.6-59.8 s) |
| Solver attempt time | mean attempt duration per solver | `full/`: 2.15-2.35 s (null, reference, heuristic); `llm/`: ~5 min per `qwen2.5:7b` attempt on CPU |

## Where each metric lives

| Metric | File | Field |
|---|---|---|
| Gate checks | `validation.jsonl` | `reference_passes`, `original_fails`, `flaky`, `valid`, `reasons`, `details.checks` |
| F2P / P2P, AC coverage, certificate | `validation.jsonl` | `details.fail_to_pass`, `details.pass_to_pass`, `details.ac_coverage`, `details.certificate` |
| Mutation, amplification | `validation.jsonl`, `tasks.jsonl` | `mutation_score`, `details.amplification`, `metadata.amplification` |
| pass@k, tiers, IRT, memorisation, contamination | `calibration.jsonl` | `pass_rate`, `difficulty`, `details.pass_at_k`, `details.irt_difficulty`, `details.robustness`, `details.contamination_match` |
| Diversity, determinism, aggregates | `summary.json`, `EVIDENCE.md` | diversity block, determinism block |

Citation keys (`[S..]`) refer to `research/SOURCES.md`.
