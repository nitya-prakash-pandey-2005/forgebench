# Judging map: where to find the evidence for each criterion

For judges with ten minutes. Each row points to a file you can open, a command you can run, or a screenshot. All numbers come from the three committed runs in `submission/sample_run/` (`full/` = 243-task sample dataset, `llm/` = calibration with a local `qwen2.5:7b`, `demo/` = the < 60 s live run); the master sheet is [`submission/sample_run/NUMBERS.md`](../submission/sample_run/NUMBERS.md). Flagship task id: `synthetic-205744451e` ("add discount codes", ShopCart).

## Working implementation (25%)

| Question | Look at | Run |
| --- | --- | --- |
| Does it install and run? | `README.md` quickstart | `pip install -e ".[dashboard]"`, `python -m forgebench doctor`, `python -m forgebench run --profile demo --strict` (50.9 s measured) |
| Is the output real? | `submission/sample_run/full/tasks.jsonl` (243 tasks), `validation.jsonl` (250 reports), `calibration.jsonl` | `python -m forgebench inspect submission/sample_run/full --task synthetic-205744451e` |
| Were any components stubbed? | `run_manifest.json` -> `fallbacks_used` is `[]` and `component_status` is all `real` in all three runs (`--strict`) | |
| Is it tested? | `tests/` (224 passed, 1 skipped: Docker daemon not running) | `python -m pytest -q` |
| Is there a UI? | `dashboard/screenshots/01-overview.png` ... `08-galaxy.png` | `python -m forgebench dashboard --runs submission/sample_run`, open <http://127.0.0.1:8765> |

## Accuracy and validation (25%)

| Question | Look at | Run |
| --- | --- | --- |
| Does every task have a working reference and a failing start state? | `validation.jsonl` -> `reference_passes`, `original_fails`, `flaky`, `details.checks`; screenshot `03-task-detail.png` (11/11 checks) | `python -m forgebench verify submission/sample_run/full` (243 / 243 re-verified in 62 s) |
| Which tests must flip, which must stay green? | `details.fail_to_pass`, `details.pass_to_pass`: 1,086 F2P + 9,020 P2P ids, exact lists on 243 / 243 tasks | |
| Is every requirement tested? | `metadata.requirements`, `metadata.ac_to_tests`, `details.ac_coverage`: 676 / 676 ACs mapped (100 %) | |
| Would the tests catch a near-miss answer? | `mutation_score`, `mutants_killed / mutants_total`: 4,491 / 4,856 killed, mean 0.925, 93.8 % of tasks >= 0.8 | |
| Were weak tests repaired? | `summary.json` -> `amplification`: honest answer, no. 4 base suites below 0.8; the amplifier added 0 tests to them (class-method tests). It works on the golden fixture (7/18 -> 18/18) in `tests/test_amplify.py` | `python -m pytest tests/test_amplify.py -q` |
| Can a task be gamed by a stub or leaked answer? | `details.stub_probe`, `details.leakage`; the gate rejected 7 candidates, all for leakage (`stages/rejected.jsonl`) | |
| Do the controls hold? | null passes 0 / 243, reference passes 243 / 243 (`summary.json` -> `controls`) | |
| Overall reliability numbers | `submission/sample_run/full/EVIDENCE.md`, section "2. Reliable"; screenshot `06-evidence.png` | |
| Metric definitions | `docs/METRICS.md` | |

## Meaningful variation (20%)

| Question | Look at | Run |
| --- | --- | --- |
| How do variants differ? | `metadata.variation` (`tier`, `variator`, `distance`), `parent_id`, `metadata.family_id`; screenshot `04-families.png` | dashboard "Families" page |
| Are variants still valid? | 186 minted, 181 passed the full gate again; `EVIDENCE.md` section "1. Different" | |
| Is "different" measured? | `diversity.json`: lexical diversity 0.968, coverage entropy 0.78 over 20 categories, cross-family near-duplicate rate 2.1 %; mean distance surface 0.192 / structural 0.038 / semantic 0.331 | |
| Do parameters change the task, not just its wording? | flagship family: percent vs fixed, min spend, expiry, usage limit, stackable vs exclusive, case-insensitive codes, each a verified task | |
| Does variation reveal anything about models? | `llm/memorization.json`: `qwen2.5:7b` identical on 8 / 8 original vs renamed pairs (gap +0.00) | |

## Originality and engineering (15%)

| Question | Look at | Run |
| --- | --- | --- |
| What is new versus SWE-bench, SWE-smith, EvalPlus, ...? | `research/PRIOR_ART.md` (feature matrix and honest gaps) | |
| How is it built? | `docs/ARCHITECTURE.md`; contracts in `forgebench/models.py`; 11 variators in 3 tiers, 6 solver back-ends | |
| Is it reproducible? | `EVIDENCE.md` section "3. Repeatable"; `full/` seed 7, `tasks.jsonl` SHA-256 `159474b0...a5d230` | `python -m forgebench verify-repro --profile demo` (same seed -> identical bytes, seed 8 -> different) |
| Third-party code and data | `THIRD_PARTY_NOTICES.md` | |

## Practical impact and clarity (15%)

| Question | Look at | Run |
| --- | --- | --- |
| Why does this matter now? | `research/PROBLEM_EVIDENCE.md` (13 cited facts) | |
| Who would use it? | `research/SPONSOR_CONTEXT.md` (evaluation, benchmark and RL-environment services) | |
| Does it fit existing tools? | `submission/sample_run/full/swebench_format.jsonl` (243 records, SWE-bench field names); HF dataset folder | `python -m forgebench export submission/sample_run/full --format hf --out out/hf` |
| Where do human experts come in? | the report card flags 7 of 243 tasks for a human (`full/report_card.json` -> `review_queue`); the dashboard review page ranks all tasks by risk signals (weak tests, unmapped criteria, near-duplicates, all solvers failing) with accept / needs-fix / reject keys, screenshot `07-review.png`; decisions go to `review.jsonl` | dashboard "Review queue" page |
| Does it work with a real model? | `llm/`: `qwen2.5:7b` solves 12 / 16 (8 / 8 bug fixes, 4 / 8 features); screenshot `05-calibration.png` | `python -m forgebench run --profile llm --strict` (needs Ollama) |
| What are the limits? | `README.md` "Honest limitations" | |

## The problem statement, line by line

| The problem statement says `[S1]` | Evidence |
| --- | --- |
| "a reusable system that creates realistic software development tasks" | CLI + run profiles + plug-in protocols; bundled realistic apps (ShopCart 78 tests, LendLib 44 tests) |
| "complete with requirements, working reference solutions, and automated tests" | `metadata.requirements`, `reference_solution`, `tests` in every task |
| "A pipeline that generates coding tasks from an existing codebase" | `RepoFeatureGenerator`, `RepoBugGenerator` (`--repo PATH`, any local Python repo), `GitMinerGenerator` (`--git-repo PATH`) |
| "Reference implementations and tests to validate each task" | proof gate + certificate per task; `forgebench verify` |
| "Evidence that your system produces different, reliable, and repeatable challenges" | `EVIDENCE.md` sections Different / Reliable / Repeatable |
| "a shopping app to add discount codes ... generate the requirements, implement the feature, and test whether it works correctly" | flagship task `synthetic-205744451e`: 9 Given/When/Then ACs, multi-file reference, 15 F2P + 78 P2P tests, and its variant family |

Citation keys (`[S..]`) refer to `research/SOURCES.md`.
