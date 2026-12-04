---
license: other
language:
- en
pretty_name: ForgeBench coding tasks
task_categories:
- text-generation
tags:
- code
- software-engineering
- swe-bench
- program-repair
- benchmark
- python
- javascript
size_categories:
- n<1K
configs:
- config_name: default
  default: true
  data_files:
  - split: test
    path: swebench_format.jsonl
---

# ForgeBench coding tasks

Run `full-sample` (profile `full`, seed `7`).

## Purpose
ForgeBench is a proof-carrying coding task factory. It points at a codebase (bundled multi-module apps,
seed functions, a local repository or its git history) and mints realistic software-development tasks -
requirements, a reference solution and hidden tests - and *proves* every one of them before export.

## Dataset at a glance
| Metric | Value |
|---|---:|
| Tasks | 243 (62 base + 181 variants in 62 families) |
| Candidates validated | 250 (valid 97.2%) |
| SWE-bench records | 243 |
| Mutation score (mean / median) | 92.5% / 95.0% |
| Tests auto-hardened (amplification) | 0 tasks, +0 tests |
| FAIL_TO_PASS / PASS_TO_PASS tests | 1086 / 9020 |
| Acceptance-criteria coverage | 100.0% of 676 criteria |
| Controls (null / reference pass) | 0/243 / 243/243 |
| Contamination-flagged | 0 (threshold 0.8) |
| Mean solver pass rate | 2.9% |
| tasks.jsonl SHA-256 | `159474b0578ab08c41c8c7b3bbed4e62bdb589ebb190dd32279c9cedb2a5d230` |

### Pipeline funnel
| Stage | Tasks | Meaning |
|---|---:|---|
| Generated | 64 | base tasks from generators |
| Proof gate | 62 | reference passes 3x, original fails, F2P/P2P measured, mutation-scored |
| Amplified | 0 | weak hidden tests hardened by mutation-guided amplification, then re-validated |
| Variants | 181 | valid variants of 62 parents (every one re-validated) |
| Calibrated | 243 | solver ladder + controls + contamination |
| Exported | 243 | valid, controls hold, not contamination-flagged |

### Task kinds
| Kind | Tasks |
|---|---:|
| bug_fix | 148 |
| feature | 95 |

### Difficulty (from solver pass rates)
| Tier | Tasks |
|---|---:|
| easy | 7 |
| unsolved | 236 |

### Bug types (bug-fix tasks)
| Bug type | Tasks |
|---|---:|
| boundary | 31 |
| logic | 26 |
| arithmetic | 21 |
| mined | 18 |
| comparison | 14 |
| exception | 10 |
| return | 9 |
| type | 7 |
| null-check | 6 |
| string | 5 |
| loop | 1 |

### Variation tiers
| Tier | Variants |
|---|---:|
| surface | 75 |
| structural | 66 |
| semantic | 40 |

## Construction
1. **Generate.** Feature templates on bundled multi-module apps (e.g. "add discount codes to a shopping
   app"), bug injection into seed functions and into any local Python repo using its own tests, spec
   tasks, and bug-fix commits mined from git history. Provenance and licence are in `source`.
2. **Proof gate.** Each task runs in an isolated sandbox: the reference passes (3 reruns,
   not flaky), the starting state fails, FAIL_TO_PASS / PASS_TO_PASS are measured per test, every
   acceptance criterion maps to a test, mutation score is measured, leakage and stub probes run, and a
   certificate (content hashes + verdicts) is recorded.
3. **Amplify.** Tasks whose mutation score is below 0.8 get extra hidden
   tests generated from surviving mutants (differential testing against the reference) and are re-validated.
4. **Vary.** Each valid task grows a family of variants across surface / structural / semantic tiers; every
   variant is validated again from scratch and linked by `parent_id` / `metadata.family_id`.
5. **Calibrate.** A solver ladder (null and reference controls, heuristic repair, optional local / API LLMs)
   attempts every task; pass rates give difficulty tiers, pass@k and an IRT (Rasch) difficulty.
6. **Screen.** MinHash similarity against bundled public-benchmark signatures (contamination) and a
   parent-vs-variant consistency probe (memorisation).

## Validation guarantees
For every exported task: the untouched workspace **fails** the hidden tests; the workspace with the
reference overlaid **passes** them on every rerun; the null solver fails and the reference solver passes
during calibration (controls); the mutation score is recorded (dataset mean 92.5%,
4491 of 4856 mutants killed). Validation yield over all candidates:
reference passes 100.0%, original fails 100.0%,
not flaky 100.0%, valid 97.2%.

### Solver results
| Solver | Attempts | Passed | Pass rate |
|---|---:|---:|---:|
| heuristic | 243 | 7 | 2.9% |
| null (control) | 243 | 0 | 0.0% |
| reference (control) | 243 | 243 | 100.0% |

## Files
| File | Content |
|---|---|
| `tasks.jsonl` | Full ForgeBench task records (`forgebench.models.Task`) |
| `validation.jsonl` | One `ValidationReport` per candidate (verdict, reasons, mutation score, F2P/P2P, certificate) |
| `calibration.jsonl` | One `CalibrationResult` per calibrated task (attempts, pass rate, pass@k, IRT, contamination) |
| `summary.json` | Aggregate statistics (dashboard + EVIDENCE.md) |
| `swebench_format.jsonl` | SWE-bench-compatible instances: `instance_id`, `problem_statement`, `patch`, `test_patch`, `FAIL_TO_PASS`, `PASS_TO_PASS` |
| `EVIDENCE.md` | Different / Reliable / Repeatable evidence with real numbers |

`test_list_source` says where `FAIL_TO_PASS` / `PASS_TO_PASS` come from: `metadata` / `validation` are measured
per test by the proof gate; `static_upper_bound` lists every hidden test found by static parsing.

## Limitations
- Bundled apps and seed functions are small; tasks are shorter than large real-world issues. Mined tasks
  depend on which repositories are supplied.
- Synthetic bugs come from a fixed operator library, so their distribution is not the natural distribution
  of human bugs.
- Difficulty is relative to the solver ladder of this run; adding stronger solvers moves tasks between tiers.
- A mutation score below 100% means some plausible wrong solutions could still pass the hidden tests.
- Contamination checking compares against bundled signatures only; it cannot prove absence from training data.

## Licence
Dataset annotations are released under CC-BY-4.0. Code in workspaces, reference solutions and tests keeps
the licence of its source, recorded per task in `source.license`:

| Source licence | Tasks |
|---|---:|
| MIT | 243 |

## Reproduce
```bash
forgebench run --profile full --seed 7
forgebench verify-repro --profile full --seed 7
```
ForgeBench 0.2.0 · Python 3.14.6 ·
code fingerprint `6ece663ed2f73ace`.
