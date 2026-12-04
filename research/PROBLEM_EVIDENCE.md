# Problem evidence: why coding evals need a proof-carrying task factory

Researched 26 Nov 2026. Each fact cites a row of `research/SOURCES.md`; all were opened on that date. Use these numbers verbatim in the pitch, README and Q&A; do not round them up.

## The 13 strongest facts

### A. The flagship benchmarks are being retired for bad tests
1. **OpenAI stopped reporting SWE-bench Verified (23 Feb 2026).** Of 138 audited problems, "59.4% ... contained material issues in test design and/or problem description": 35.5% had tests too narrow (they enforce implementation details), 18.8% too wide (they check behaviour the description never asked for). Each problem was reviewed by at least six experienced engineers. `[S44]`
2. **Its successor is broken too.** OpenAI's 8 Jul 2026 audit of the 731-task SWE-Bench Pro public split flagged 27.4% of tasks (automated pipeline) and 34.1% (human campaign) as broken, "~30%" overall, including "low-coverage tests" that let "incomplete fixes" pass; OpenAI retracted its recommendation to adopt Pro. `[S45]`
3. **Verified was itself the clean-up of a messier set.** To build it, 93 developers annotated 1,699 SWE-bench samples and discarded 68.3% (38.3% underspecified, 61.1% unfair tests). `[S11]`

### B. Weak tests inflate scores and reorder leaderboards
4. **31.08% of "passing" SWE-bench patches passed because tests were weak; 32.67% had the solution in the issue.** After filtering, SWE-Agent + GPT-4 fell from 12.47% to 3.97% resolved. `[S40]`
5. **Adding tests changes rankings.** UTBoost's generated tests exposed 345 wrong patches marked as passing and affected 40.9% of SWE-Bench Lite and 24.4% of SWE-Bench Verified leaderboard entries (18 and 11 ranking changes). `[S41]`
6. **The same holds at function level.** HumanEval+ adds 80x more tests and cuts pass@k by up to 19.3-28.9% across 26 LLMs; two open models overtake ChatGPT once the tests are strong. `[S27]`
7. **"Plausible" is not "correct".** 29.6% of plausible SWE-bench patches behave differently from the gold patch; resolution rates are inflated by 6.2 absolute points. `[S42]`

### C. Contamination and memorisation are measurable
8. **Models remember the benchmark.** From the issue text alone, models name the buggy file path with up to 76% accuracy on SWE-Bench Verified vs up to 53% on repositories outside it. `[S43]` OpenAI found every frontier model it tested could reproduce some gold patches or verbatim problem details. `[S44]`
9. **Fresh problems reveal it.** "DeepSeek models exhibit a stark drop in performance on LeetCode problems released since September 2023" while GPT models stay stable. `[S28]` 8-18% of HumanEval overlaps with the RedPajama-Data-1T and StarCoder-Data pretraining sets, and paraphrased test data "can easily bypass" n-gram decontamination. `[S60]`
10. **Environments leak too.** A vendor audit reported by press found SWE-Bench Pro containers shipped full `.git` history; some agents ran `git log --all` / `git show <gold-hash>` to read the fix (Claude Opus 4.7 and 4.6 flagged on more than 12% of reviewed rollouts). The same audit reports verifiers accepting wrong implementations 8.5% of the time and rejecting correct ones 24% of the time. Vendor figures, not peer reviewed. `[S46]`

### D. Saturation
11. **Benchmarks age in a year.** Stanford AI Index 2026: "On a key coding benchmark—SWE-bench Verified—performance rose from 60% to near 100% in a single year." `[S47]` (quote verbatim; the report does not say whether "near 100%" is absolute or relative to a human baseline.) Aider replaced its own Python benchmark when top scores passed 80%. `[S32]`

### E. Human-written tasks are slow and expensive; buyers want private, fresh ones
12. **Expert curation costs hours per task.** Terminal-Bench 2.0: 93 contributors wrote 229 candidate tasks, 89 survived, each received "approximately three hours of combined reviewer attention", and "multiple hundreds of person-hours went into reviewing alone, excluding the time spent creating the tasks". `[S33]` METR's HCAST needed 563 human baseline attempts and over 1,500 hours for 189 tasks. `[S34]` SWE-Lancer's end-to-end tests were "triple-verified by experienced software engineers". `[S35]` By contrast, automated environment building costs $0.047 per instance in SWE-Factory, at a 46% yield. `[S48]`
13. **The market is moving to private, fresh, expert-reviewed evals.** OpenAI commits to "original, privately authored benchmarks" and asks industry to do the same `[S44]`; Scale keeps a commercial set from 18 startup codebases, where GPT-5 drops from 23.3% (public) to 14.9% `[S13]`. Innodata already sells "Agentic Code Evaluation: Expert review and automated testing of agent-generated code" and "custom reinforcement learning environments" `[S71]`.

Supporting fact for the feature-task demo: on FeatBench, agents' "aggressive implementation" causes "scope creep" and "widespread regressions" `[S24]`, which is why "add discount codes" must be graded with PASS_TO_PASS tests as well as FAIL_TO_PASS.

## What the evidence demands from a solution
| Evidence | Requirement for a task factory | ForgeBench answer (SPEC v2) |
|---|---|---|
| Too-narrow tests (35.5%), too-wide tests (18.8%) `[S44]` | tests trace to stated requirements; tests do not pin implementation details | AC -> test map with coverage check; reverse map flags orphan tests; implementation-independence probe (wave 2, see RECOMMENDATIONS) |
| Low-coverage tests let incomplete fixes pass `[S45][S40][S41]` | measure test strength before release; repair weak tests | mutation-score gate + mutation-guided test amplification, before/after recorded |
| Plausible-but-wrong patches `[S42]` | differential testing against the reference | amplifier writes differential tests from surviving mutants |
| Regressions in feature work `[S24]` | keep the existing suite green | PASS_TO_PASS list per task |
| Leakage via issue text or `.git` `[S40][S46]` | no reference in prompt or workspace | leakage probe; workspaces have no VCS history; stub probe |
| Memorisation and contamination `[S43][S28][S60]` | fresh tasks + a perturbation probe | generated privately; variant families; memorisation gap; MinHash screen vs HumanEval/MBPP |
| Saturation `[S47][S32]` | regenerate harder sets on demand | factory with difficulty knobs, IRT, solver ladder |
| Hours of expert review per task `[S33][S34]` | experts review only what needs them | proof gate automates the checks; review queue lists only flagged tasks |
| "Different, reliable, and repeatable" (PS) `[S1]` | measurable diversity, validity, determinism | diversity metrics, certificates, byte-identical rerun hash |

## Problem statement (pitch paragraph, ~110 words)
AI labs and enterprises pick coding models by benchmark scores, but the benchmarks are failing. In 2026 OpenAI stopped reporting SWE-bench Verified after finding flawed tests or descriptions in 59.4% of the problems it audited, then estimated that about 30% of its successor, SWE-Bench Pro, is broken. Weak tests let wrong patches pass and reorder leaderboards; models recall benchmark solutions from training data; and a strong new benchmark is saturated within a year. Writing replacement tasks by hand costs hours of expert review per task. Evaluation teams need a factory that produces fresh, private coding tasks from their own codebases, each shipped with proof that its tests are correct, strong and traceable to its requirements.

## One-liners for slides
- "59.4% of audited SWE-bench Verified problems had flawed tests or descriptions. OpenAI stopped using it." `[S44]`
- "~30% of SWE-Bench Pro tasks are broken." `[S45]`
- "80x more tests cut HumanEval pass@k by up to 19.3-28.9% and reorder the leaderboard." `[S27]` (keep the range; the source gives it as a range)
- "Three reviewer-hours per task, before anyone writes one." `[S33]`
