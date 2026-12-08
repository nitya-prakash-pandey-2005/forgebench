# Measured numbers (4 Dec 2026, this machine: Windows 11, 12 threads, 16 GB RAM, CPU only)

Every number below was measured on the three runs in this folder. Re-create them with the commands shown.
No number in the README, deck or docs may differ from this sheet.

## Runs in this folder

| Folder | Command | What it is |
|---|---|---|
| `full/` | `python -m forgebench run --profile full --strict --out out/runs/full-sample` | the sample dataset (all 5 generators, 3 variants per task, offline) |
| `llm/` | `python -m forgebench run --profile llm --strict --out out/runs/llm-sample` | AI-in-the-loop calibration with a local `qwen2.5:7b` (Ollama, CPU) |
| `demo/` | `python -m forgebench run --profile demo --strict` | the < 60 s live-demo run |

`--strict` = the run fails instead of using any built-in fallback component; all 18 components were real in every run.
(`full/stages/` holds the per-stage intermediate JSONL files (generated, amplified, variants).)

## full/ - the sample dataset

- Generated 64 base tasks from 5 generators (repo_feature, synthetic, spec, repo_bug, git_miner); 62 passed the proof gate.
- 186 variants minted (3 per valid task), 181 passed re-validation. **243 tasks exported** (62 base + 181 variants), 62 families, every family spans >= 2 tiers (multi-tier rate 100 %).
- Rejected by the proof gate: 7, all for **leakage** (2 feature prompts quoted a reference line; 5 variants of mined tasks exposed a hidden test file in the workspace). None reached the export.
- Mix: 148 bug-fix + 95 feature tasks; 207 Python + 36 JavaScript; 14 domains; generators in the export: synthetic 60, spec 56, repo_bug 56, repo_feature 52, git_miner 19.
- **Acceptance criteria:** 676 ACs on 168 tasks; 676 / 676 mapped to >= 1 hidden test (coverage 100 %).
- **Hidden tests:** 1,086 FAIL_TO_PASS + 9,020 PASS_TO_PASS test ids, exact per-test lists on 243 / 243 tasks (mean 4.47 F2P per task).
- **Mutation testing:** 4,856 mutants, 4,491 killed; mean mutation score 0.925 (median 0.95, min 0.50); 93.8 % of tasks >= 0.8.
- **Test amplification:** 4 base suites were below the 0.8 target; the amplifier added no tests to them (they test class methods; it currently probes plain functions with literal arguments). On the golden weak-test fixture it lifts the mutation score from 7/18 to 18/18 by adding 2 tests (`tests/test_amplify.py`).
- **Controls:** null solver passes 0 / 243, reference passes 243 / 243 (control gate holds). Heuristic baseline pass@1 = 0.029.
- **Variation distance** (0 = identical, `task_distance` in docs/METRICS.md): surface 0.192, structural 0.038, semantic 0.331 (mean). Variators used: rename 43, bug_swap 34, paraphrase 32, distractors 26, module_move 25, split_function 15, constant_change 3, requirement_change 3.
- **Diversity:** lexical diversity 0.968 (cross-family 0.976), coverage entropy 0.78 over 20 categories, exact duplicates 0, cross-family near-duplicate rate 2.1 % (target < 5 %).
- **Near-duplicate screen** vs HumanEval (164) + MBPP (974) MinHash signatures: 243 tasks screened, max similarity 0.188, 0 flagged at 0.8.
- **Certificates:** `python -m forgebench verify submission/sample_run/full` re-checks content hashes and re-runs reference + starting state: **243 / 243 re-verified in 62 s** (idle machine, 8 workers). On a heavily loaded machine some test runs can time out; `verify` re-checks each failure once on its own before reporting it.
- **Determinism:** seed 7, `tasks.jsonl` SHA-256 `159474b0578ab08c41c8c7b3bbed4e62bdb589ebb190dd32279c9cedb2a5d230`.
- Stage times (s): generate 125, validate 160, amplify 11, vary 62, validate variants 567, calibrate 224, analyse 9 (~19 min total).

## llm/ - calibration against a real local model

- 8 function-level tasks (bug fixes + implement-from-spec, Python + JS) + 1 surface (rename) variant each = 16 tasks, all valid.
- `qwen2.5:7b` via Ollama, temperature 0, CPU only: **12 / 16 solved (pass@1 0.75)**; heuristic 0 / 16; null 0 / 16; reference 16 / 16.
- By kind: the model solves 8 / 8 bug-fix tasks but only 4 / 8 implement-from-spec (feature) tasks.
- Difficulty: 12 medium, 4 unsolved. IRT (Rasch, MAP): ability qwen2.5:7b +1.10, heuristic -2.59.
- **Memorisation probe:** 8 original / renamed-variant pairs: the model's result is identical on every pair (gap +0.00, 95 % CI +0.00..+0.00, n = 8) - no sign that it relies on surface form for these tasks.
- Mean LLM attempt time ~5 min (2 workers sharing the CPU); responses are cached in `out/llm_cache/`, so a rerun replays offline.

## demo/ - the live demo

- 8 base tasks (flagship "add discount codes" first) + 1 re-validated variant each = 16 tasks, 0 rejected, all components real.
- Wall time 50.9 s; `verify-repro` runs took 44.6-59.8 s (same seed -> byte-identical tasks.jsonl `94b19fd0...`; seed 8 -> different).

## codebase/ - real open-source codebases (6 Dec 2026)

Tasks minted from two real projects the factory had never seen, cloned at fixed commits:

| Project | Commit | Licence |
|---|---|---|
| [more-itertools](https://github.com/more-itertools/more-itertools) | `2fcba76555fe5dec0ccccc6b30e6dda584b288d2` | MIT (`LICENSE`) |
| [toolz](https://github.com/pytoolz/toolz) | `451af60dec590a6010e2babdbf391ea8f815122f` | BSD-3-Clause (`LICENSE.txt`) |

```bash
python -m forgebench run --profile demo --repo out/ext/more-itertools --repo out/ext/toolz   --git-repo out/ext/more-itertools --git-repo out/ext/toolz --generators repo_bug,git_miner   --n 10 --seed 7 --timeout 300 --workers 4 --strict --out out/runs/codebase-a
```

- 10 base tasks, **10/10 passed the proof gate**, 0 flaky, 0 rejected; controls null 0/10, reference 10/10; all 16 components real.
- 5 tasks mined from real bug-fix commits in the projects' git history (`git_miner`): toolz #603 (`partition_all`), toolz #635 (`interpose`), more-itertools #1308 (`bucket`), `all_unique` falsey key, `chunked_even` chunk-size validation. 5 tasks are injected, verified bugs (`repo_bug`).
- Hidden tests: 20 FAIL_TO_PASS, 5,388 PASS_TO_PASS (each project's own suite); mean mutation score 0.93 (90 % of tasks >= 0.8); contamination screen 0 flagged.
- Every task records `source.url`, `source.commit`, `source.license_file` and any quarantined tests (flaky, slow over 5 s, or failing on the clean repository) with the reason.
- Variants: 0 of 10 passed re-validation on these suites, so the run exports base tasks only.
- Wall time 1,856 s on a 12-thread laptop (more-itertools' own suite takes ~28 s per run).
- tasks.jsonl sha256 `f5f11b52fb8ca693ca10356b92fe4e77fa1d7cb631f5b805df2cca135bf7edf6`. A second run with the same command (`out/runs/codebase-b`) produced a **byte-identical** tasks.jsonl (same SHA).

## harbor_tasks/click - Harbor 0.25 feature tasks (8 Dec 2026)

Five feature tasks on pallets/click 8.5.1 (base `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`), built by `harbor_tasks/build_click_tasks.py`. Harbor 0.25 in Docker 29.6, one trial per task and agent:

- nop agent: reward **0.0** on all 5 (only the new feature tests fail: 13, 4, 4, 13, 4).
- oracle agent: reward **1.0** on all 5.
- click's own suite in the container: 2,434 passed, 0 failed, in every run.

## Flagship task: "add discount codes to a shopping app" (ShopCart)

- 9 Given/When/Then acceptance criteria, each mapped to >= 1 hidden test; multi-file reference (new `discounts.py` + errors, cart, orders, `__init__`); all 78 existing ShopCart tests kept as PASS_TO_PASS.
- Parameters produce distinct, verified tasks: percent vs fixed amount, min-spend threshold, expiry (injectable clock), single-use / usage limit, stackable vs exclusive, case-insensitive codes.

## Engineering

- Test suite: 278 passed, 1 skipped (by design while Docker is running), with `FORGEBENCH_DOCKER_IMAGE=forgebench-sandbox:py312` built from `docker/sandbox.Dockerfile` - `python -m pytest -q`.
- Seed library: 56 Python + 12 JavaScript seed functions (15 domains), 2 seed apps (ShopCart 78 tests, LendLib 44 tests), 9 feature templates, 12-commit replayable git histories.
- 11 variators across 3 tiers; 6 solver back-ends (null, reference, heuristic, Ollama, OpenAI-compatible, LiteLLM).
