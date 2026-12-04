# Finale Q&A: hard judge questions, honest answers

Every number is from `submission/sample_run/NUMBERS.md` (runs `full/`, `llm/`, `demo/`). Rule: answer in two sentences, give the number, name the file, and state the limit before the judge does.

## Fast facts card (memorise)

| Fact | Value |
|---|---|
| Full run | 64 generated -> 62 valid; 186 variants -> 181 valid; **243 exported**, 62 families, 14 domains |
| Gate rejections | 7, all leakage |
| ACs mapped to tests | 676 / 676 on 168 tasks |
| Hidden tests | 1,086 F2P + 9,020 P2P |
| Mutation | 4,491 / 4,856 killed; mean 0.925, median 0.95, min 0.50; 93.8 % of tasks >= 0.8 |
| Amplifier | 0 tests added in full run; golden fixture 7/18 -> 18/18 with 2 tests |
| Controls | null 0 / 243, reference 243 / 243; heuristic pass@1 0.029 |
| LLM | `qwen2.5:7b` 12 / 16 (8 / 8 bug fix, 4 / 8 feature); IRT +1.10 vs heuristic -2.59; memorisation gap +0.00 (n = 8) |
| Variation distance | surface 0.192, structural 0.038, semantic 0.331 |
| Diversity | lexical 0.968, entropy 0.78 / 20 categories, near-dup 2.1 %, 0 exact duplicates |
| Near-dup screen | 243 screened vs 164 HumanEval + 974 MBPP; max 0.188; 0 flagged |
| Verify | 243 / 243 certificates in 62 s |
| Determinism | seed 7, SHA-256 `159474b0...a5d230`; demo rerun byte-identical, seed 8 differs |
| Time | demo 50.9 s (44.6-59.8 s); full ~19 min; llm ~43 min (CPU) |
| Engineering | 224 tests pass, 1 skipped; 18 components real (`--strict`); 11 variators; 6 solver back-ends |

## A. Novelty and positioning

### 1. SWE-bench, SWE-smith, R2E-Gym and EvalPlus already exist. What is new?

None of the pieces is new on its own; the integration is. Every task here ships a re-checkable certificate (reference x3, failing start, F2P/P2P, AC coverage, mutation score, leakage and stub probes, hashes), and variants go through the same gate. `research/PRIOR_ART.md` section 9 lists where we are not unique.

### 2. Why not just use SWE-bench Verified?

OpenAI stopped reporting it after finding flawed tests or descriptions in 59.4% of audited problems, and it is public, so models have seen it. ForgeBench produces private, fresh tasks from your own code, with evidence per task.

### 3. You have 243 tasks. SWE-rebench has tens of thousands. Is this a toy?

The 243 are a sample; the product is the factory, and the full run took ~19 minutes on a laptop. We do not claim scale or realism parity with mined benchmarks; we claim per-task proof, which they do not publish.

### 4. What is the single most important thing ForgeBench does?

It refuses to export a task it cannot prove. In the full run the gate rejected 7 candidates for leakage; none reached the export.

### 5. Are the tasks "real-world"?

Partly. Repository tasks are features and bugs in two realistic bundled apps (ShopCart 78 tests, LendLib 44 tests), injected bugs in any local Python repo, and mined fix commits from replayable histories. They are not real user issues at SWE-bench scale; that is a stated limit.

## B. Validation and test quality

### 6. How do you know the hidden tests are correct?

The reference must pass them in 3 clean runs with identical per-test results, and the untouched workspace must fail the FAIL_TO_PASS tests. The null control passes 0 / 243 and the reference 243 / 243, so the harness itself is checked on every task.

### 7. How do you know the tests are strong enough?

Mutation testing: we mutate the reference and check the hidden tests notice. 4,491 of 4,856 mutants were killed; mean per-task score 0.925, 93.8 % of tasks at >= 0.8.

### 8. Your minimum mutation score is 0.50. Why export that task?

In the sample runs the mutation score is measured, not used to reject (`min_mutation_score` is 0). Tasks below 0.6 go to the expert review queue: 2 such tasks in the full run.

### 9. Equivalent mutants make mutation scores noisy. Does that break the metric?

It caps the reachable score below 1.0 and makes it a proxy, not a proof. We report the distribution and per-task counts rather than a pass/fail claim.

### 10. You claim self-hardening tests. Did it harden anything?

Not in the full run: 4 base suites were below 0.8, and the amplifier added 0 tests, because those suites test class methods and it currently probes plain functions with literal arguments. On the golden weak-test fixture it lifts the score from 7/18 to 18/18 with 2 tests (`tests/test_amplify.py`); class-aware amplification is next on the roadmap.

### 11. How do requirements connect to tests?

Each acceptance criterion maps to test ids in `metadata.ac_to_tests`, and the gate checks coverage: 676 / 676 ACs on 168 tasks. The reverse direction is recorded too: 13 of those tasks have hidden tests mapped to no AC, which is visible for review.

### 12. What does the leakage probe actually catch?

Reference lines in the prompt and hidden-test or VCS data in the workspace. In the full run it rejected 2 feature prompts that quoted a reference line and 5 mined-task variants that exposed a hidden test file.

### 13. Can a stub or hard-coded answer pass?

The stub probe runs do-nothing and constant-returning stubs; they must fail. A heuristic pattern-repair solver passes only 0.029 of full-run tasks, and the 5 tasks where its patch passes but differs from the reference are flagged for expert review.

### 14. What is in a certificate and who can check it?

SHA-256 of workspace, reference and tests, plus verdicts and runner details. `python -m forgebench verify submission/sample_run/full` re-checked 243 / 243 in 62 s; on a heavily loaded machine a test can time out, and `verify` re-checks each failure once before reporting it.

### 15. How do you handle flaky tests?

Three reruns must give identical per-test outcomes, or the task is invalid. The full run had 0 flaky tasks.

### 16. Why keep 78 existing tests in the discount-code task?

Feature work that breaks checkout is not a solution. All 78 ShopCart tests run as PASS_TO_PASS, so a regression fails the task, the same convention SWE-bench uses.

## C. Variation

### 17. Renaming identifiers is cosmetic. Why count it as variation?

Surface variants are not the diversity claim; they are a memorisation probe. Meaningful variation is the semantic tier: changed requirements and bug classes, with mean distance 0.331 from the parent.

### 18. Structural variants have distance 0.038. Isn't that almost identical?

The distance mixes prompt, code, patch, test and AST distances, and structural variants keep the requirements and behaviour by design (module moves, function splits, distractors), so a small distance is expected. They test whether a solver can navigate changed code, not new requirements.

### 19. Are variants still valid tasks?

Each variant goes through the full gate again: 181 of 186 passed. The 5 that failed were leakage rejections.

### 20. How do you know families aren't near-duplicates of each other?

Cross-family near-duplicate rate is 2.1 % (target < 5 %), 0 exact duplicates, lexical diversity 0.968. Every one of the 62 families spans at least 2 tiers.

### 21. Give a semantic variant of the flagship.

Percent vs fixed-amount codes, a minimum-spend threshold, expiry with an injectable clock, a usage limit, stackable vs exclusive, case-insensitive codes. Each parameter set yields a distinct task with its own verified tests.

## D. Calibration and AI

### 22. Did a real model attempt the tasks?

Yes: `qwen2.5:7b` via Ollama on CPU, temperature 0, solved 12 / 16 (pass@1 0.75) in the `llm/` run. Responses are cached in `out/llm_cache/`, so the run replays offline.

### 23. Why only 16 tasks in the LLM run?

CPU inference averages about 5 minutes per attempt; the run took ~43 minutes. The pipeline takes any OpenAI-compatible or LiteLLM endpoint for larger runs.

### 24. Are the LLM tasks repository-level?

No. The LLM run is function-level only (bug fixes and implement-from-spec, Python and JS). Repository-level tasks were calibrated against offline baselines; that is a stated limit.

### 25. What does the model's result tell you?

It solves 8 / 8 bug fixes but only 4 / 8 feature tasks, so the tasks separate skills. The Rasch fit puts it at +1.10 vs heuristic -2.59.

### 26. In the full run, 236 of 243 tasks are "unsolved". Is difficulty meaningful there?

Only as a floor: the full run used offline baselines (null, reference, heuristic), so "unsolved" means "not solvable by pattern repair". Difficulty tiers become meaningful with a real model in the ladder, as in `llm/`.

### 27. IRT with two solvers? Really?

It is coarse and we say so: 2 non-control solvers, 16 tasks, task difficulty from -0.26 to 1.15. The point is the machinery; adding solvers tightens the estimates.

### 28. How does your memorisation probe work, and what did it find?

We compare each solver on originals vs renamed variants. `qwen2.5:7b` scored identically on all 8 pairs (gap +0.00, 95 % CI +0.00..+0.00): no evidence of surface-form reliance on these tasks, which does not prove it never memorises.

### 29. Is your data contamination-free?

We never claim that. The MinHash screen against HumanEval and MBPP signatures flagged 0 of 243 (max similarity 0.188); it catches near-verbatim reuse, not paraphrases. The main defence is that tasks are generated fresh and kept private.

## E. Engineering and reproducibility

### 30. What does "repeatable" mean concretely?

Same seed, same bytes: the full run's `tasks.jsonl` has SHA-256 `159474b0...a5d230`, and `verify-repro` on the demo profile gives byte-identical output for the same seed and different output for seed 8.

### 31. Were any components stubbed for the demo?

No. All runs used `--strict`, which fails instead of using a fallback; `run_manifest.json` lists all 18 components as real and `fallbacks_used` as empty.

### 32. How is it tested?

224 tests pass and 1 is skipped (Docker daemon not running), `python -m pytest -q`.

### 33. You execute model-written code. Is that safe?

The default subprocess sandbox uses a temp directory, timeouts, a minimal environment and a network guard; it is meant for trusted code. A Docker runner exists for untrusted code but was not tested on a live daemon; we say so.

### 34. How long does the live demo take?

50.9 s measured; `verify-repro` runs took 44.6-59.8 s. It is CPU-bound by sandboxed test runs, so speed depends on the machine.

### 35. How does it scale?

The full run produced 243 tasks in ~19 minutes with 8 workers on a 12-thread laptop; validating variants took the longest stage (567 s). Workers scale with cores, and the `Runner` protocol allows a cluster back-end.

### 36. How hard is it to plug in my codebase or model?

Four `typing.Protocol`s (Generator, Runner, Solver, Variator); `--repo PATH` injects bugs into any local Python repo graded by its own tests, `--git-repo PATH` mines fix commits. Solvers include Ollama, OpenAI-compatible and LiteLLM.

### 37. Python only?

Python first; 36 of 243 full-run tasks are JavaScript. Other languages are roadmap.

### 38. Licensing?

All 243 exported tasks are MIT-licensed project code. The near-duplicate screen bundles only MinHash signatures and ids of HumanEval (MIT) and MBPP (CC-BY-4.0), no benchmark text; see `THIRD_PARTY_NOTICES.md`.

## F. Business and impact

### 39. Why would Innodata pay for this?

It sells agentic code evaluation and RL environments, where expert time is the cost. ForgeBench automates the mechanical checks and flags only the tasks that need an expert: 7 of 243 in the full run.

### 40. How does the expert fit in?

The dashboard review page ranks tasks by risk signals (weak tests, unmapped criteria, near-duplicates, all solvers failing); the expert accepts, marks needs-fix or rejects, and each decision is appended to `review.jsonl`.

### 41. Can clients use the output in their existing harnesses?

Yes: `swebench_format.jsonl` uses SWE-bench field names (`instance_id`, `problem_statement`, `patch`, `test_patch`, `FAIL_TO_PASS`, `PASS_TO_PASS`), and `forgebench export --format hf` writes a Hugging Face dataset folder.

### 42. Is it useful for RL training, not just evaluation?

Each task gives a binary, execution-based reward in a sandbox, and the variant families give many related environments per seed task. We have not trained a model on it; that is future work.

### 43. Once ForgeBench tasks are public, won't models overfit to them?

The released sample can be learned, like any benchmark; the value is regenerating fresh private sets on demand with a new seed or a new codebase.

### 44. What did you build during the hackathon versus reuse?

The pipeline, generators, gate, variators, calibration, dashboard and the bundled apps and seed functions are original project code. Third-party libraries and data signatures are listed in `THIRD_PARTY_NOTICES.md`.

### 45. What would you do with another month?

Class-aware amplification, repository-level LLM calibration with more models, Docker by default for model code, and a pilot on a client codebase with experts reviewing the queue.
