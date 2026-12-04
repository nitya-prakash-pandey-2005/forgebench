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
- javascript
- python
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

Run `llm-sample` (profile `llm`, seed `7`).

## Purpose
ForgeBench is a proof-carrying coding task factory. It points at a codebase (bundled multi-module apps,
seed functions, a local repository or its git history) and mints realistic software-development tasks -
requirements, a reference solution and hidden tests - and *proves* every one of them before export.

## Dataset at a glance
| Metric | Value |
|---|---:|
| Tasks | 16 (8 base + 8 variants in 8 families) |
| Candidates validated | 16 (valid 100.0%) |
| SWE-bench records | 16 |
| Mutation score (mean / median) | 97.7% / 100.0% |
| Tests auto-hardened (amplification) | 0 tasks, +0 tests |
| FAIL_TO_PASS / PASS_TO_PASS tests | 72 / 156 |
| Acceptance-criteria coverage | 100.0% of 52 criteria |
| Controls (null / reference pass) | 0/16 / 16/16 |
| Contamination-flagged | 0 (threshold 0.8) |
| Mean solver pass rate | 37.5% |
| tasks.jsonl SHA-256 | `6be1d9b216f86b0f5253cbd104f793aae9745a3882c73b22e00bdda4be619093` |

### Pipeline funnel
| Stage | Tasks | Meaning |
|---|---:|---|
| Generated | 8 | base tasks from generators |
| Proof gate | 8 | reference passes 3x, original fails, F2P/P2P measured, mutation-scored |
| Amplified | 0 | weak hidden tests hardened by mutation-guided amplification, then re-validated |
| Variants | 8 | valid variants of 8 parents (every one re-validated) |
| Calibrated | 16 | solver ladder + controls + contamination |
| Exported | 16 | valid, controls hold, not contamination-flagged |

### Task kinds
| Kind | Tasks |
|---|---:|
| bug_fix | 8 |
| feature | 8 |

### Difficulty (from solver pass rates)
| Tier | Tasks |
|---|---:|
| medium | 12 |
| unsolved | 4 |

### Bug types (bug-fix tasks)
| Bug type | Tasks |
|---|---:|
| arithmetic | 2 |
| comparison | 2 |
| logic | 2 |
| type | 2 |

### Variation tiers
| Tier | Variants |
|---|---:|
| surface | 8 |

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
during calibration (controls); the mutation score is recorded (dataset mean 97.7%,
125 of 128 mutants killed). Validation yield over all candidates:
reference passes 100.0%, original fails 100.0%,
not flaky 100.0%, valid 100.0%.

### Solver results
| Solver | Attempts | Passed | Pass rate |
|---|---:|---:|---:|
| heuristic | 16 | 0 | 0.0% |
| null (control) | 16 | 0 | 0.0% |
| ollama:qwen2.5:7b | 16 | 12 | 75.0% |
| reference (control) | 16 | 16 | 100.0% |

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
| MIT | 16 |

## Reproduce
```bash
forgebench run --profile llm --seed 7
forgebench verify-repro --profile llm --seed 7
```
ForgeBench 0.2.0 · Python 3.14.6 ·
code fingerprint `6ece663ed2f73ace`.
