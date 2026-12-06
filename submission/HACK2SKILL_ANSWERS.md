# Hack2skill submission form: draft answers

Track 01: Coding Task Factory. Paste each answer into the matching form field; adjust headings to the live form. Every number comes from `submission/sample_run/NUMBERS.md`. Fields marked `<your ...>` must be filled in by you before submitting.

---

## Project title

ForgeBench: a proof-carrying coding task factory

## Tagline (one line)

Point it at a codebase and get realistic coding tasks with requirements, a reference solution and hidden tests, each exported only with proof that its tests are right.

## Links

- Team: Anvilproof
- GitHub repository: `https://github.com/nitya-prakash-pandey-2005/forgebench`
- Live demo (read-only dashboard): https://forgebench-six.vercel.app
- Demo video: https://drive.google.com/file/d/1s691YdVoAiwbNvm9XJ1IwKrOXW_WlJWT/view?usp=sharing (file: `submission/ForgeBench_Demo.mp4`)
- Idea submission deck (official template, 11 slides): https://github.com/nitya-prakash-pandey-2005/forgebench/blob/main/submission/ForgeBench_Idea_Submission.pdf
- Pitch deck: https://github.com/nitya-prakash-pandey-2005/forgebench/blob/main/submission/ForgeBench_Pitch.pdf

---

## Problem (~150 words)

Coding benchmarks decide which AI models get bought and shipped, and their tests are failing. In February 2026 OpenAI stopped reporting SWE-bench Verified after finding material test or description flaws in 59.4% of the problems it audited; in July it estimated that about 30% of the successor, SWE-Bench Pro, is broken, including low-coverage tests that let incomplete fixes pass. EvalPlus showed that adding 80x more tests to HumanEval cuts pass@k by up to 19.3-28.9% and reorders the leaderboard. Writing replacement tasks by hand is slow: Terminal-Bench 2.0 needed about three hours of reviewer attention per task. Evaluation teams need fresh, private tasks from their own code, and they need evidence for every task that its tests are correct, strong and traceable to its requirements. A task factory without that evidence just produces more of the same problem.

## Solution (~170 words)

ForgeBench is a reusable pipeline that mints coding tasks and proves each one before export. Five generators create candidates: feature templates on bundled realistic apps, bugs injected into any local Python repository, real fix commits mined from git history, seed-function bugs, and implement-from-spec tasks. Every candidate passes a **proof gate**: the reference passes 3 clean runs, the starting code fails, exact FAIL_TO_PASS / PASS_TO_PASS test lists are recorded, every acceptance criterion maps to a test, leakage and stub probes run, mutation testing measures test strength, and a hashed certificate is written. Valid tasks grow **variant families** (surface, structural, semantic), and every variant goes through the full gate again. A **solver ladder** (null and reference controls, a heuristic baseline, a local LLM) calibrates difficulty with pass@k and a Rasch IRT model, and renamed variants act as a memorisation probe. Output: `tasks.jsonl`, SWE-bench-compatible JSONL, a Hugging Face dataset folder, an `EVIDENCE.md` report, and a dashboard with an expert review queue.

## How it works (demo flow)

1. `python -m forgebench run --profile demo --strict` mints 8 tasks (flagship "add discount codes" first) plus 1 re-validated variant each: 16 proven tasks in 50.9 s on a laptop, offline.
2. `python -m forgebench verify latest` re-checks every certificate; `python -m forgebench verify-repro --profile demo` runs twice and shows byte-identical output for the same seed and different output for seed 8.
3. `python -m forgebench dashboard --runs submission/sample_run` shows the prebuilt runs: task explorer, flagship task with ACs linked to tests, variant families, calibration with `qwen2.5:7b`, evidence report, review queue.

The flagship task on the bundled ShopCart app has 9 Given/When/Then acceptance criteria, a multi-file reference (new `discounts.py` plus errors, cart, orders, `__init__`) and keeps all 78 existing ShopCart tests as PASS_TO_PASS.

## Results (measured)

- Full sample run: 64 base tasks from 5 generators, 62 passed the gate; 186 variants minted, 181 re-validated; **243 tasks exported** in 62 families across 14 domains, Python and JavaScript.
- 676 / 676 acceptance criteria mapped to tests; 1,086 FAIL_TO_PASS + 9,020 PASS_TO_PASS test ids; mean mutation score 0.925 (4,491 / 4,856 mutants killed).
- The gate rejected 7 candidates, all for leakage. Controls hold: null 0 / 243, reference 243 / 243. All 243 certificates re-verified in 62 s.
- Local `qwen2.5:7b` (CPU): 12 / 16 solved (8 / 8 bug fixes, 4 / 8 features); identical result on 8 original / renamed pairs.
- Same seed gives a byte-identical dataset. 224 project tests pass.

## Tech stack

Python 3.10+ (standard library core, `pytest` for sandboxed test runs), Node.js for JavaScript tasks, AST-based bug injection and mutation, MinHash near-duplicate screen against hashed HumanEval and MBPP signatures, Rasch IRT (MAP fit), Ollama for local LLM calibration (optional; OpenAI-compatible and LiteLLM back-ends included), FastAPI + a prebuilt React dashboard, python-pptx for the deck. Runs offline; optional Docker runner.

## What makes it unique

The combination, used as release gates with per-task evidence: (1) every task ships a re-checkable certificate (reference x3, failing start state, F2P/P2P, AC coverage, mutation score, leakage and stub probes, hashes); (2) requirement-to-test traceability, so "tests that check nothing in the requirements" can be found; (3) variant families where every variant is re-proven and its distance from the parent measured; (4) real-model calibration with a memorisation probe; (5) determinism as evidence: same seed, same bytes. Individual techniques have precedent (SWE-bench, EvalPlus, EvoEval, tinyBenchmarks); the integration is what is new.

## Challenges we faced

- **Leakage is subtle.** Variants of mined tasks exposed a hidden test file in the workspace; the leakage probe caught 5 such variants and 2 feature prompts that quoted a reference line, and none reached the export.
- **Feature tasks need regression checks.** "Add discount codes" is only solved if checkout still works, so the whole ShopCart suite (78 tests) runs as PASS_TO_PASS.
- **Determinism across a parallel pipeline.** Sorted iteration, content-hash task ids and an on-disk LLM cache make two runs byte-identical.
- **Honest limits.** The test amplifier works on our golden fixture (7/18 -> 18/18 mutants killed) but added 0 tests in the full run, because the weak suites there test class methods. We report that rather than hide it.

## What's next

Class-aware test amplification; real-model calibration on repository-level tasks (today it is function-level only); more solvers for finer IRT estimates; the Docker runner by default for model-written code (it is not yet tested on a live daemon); more languages; pilots on client codebases with expert review in the loop.

## Business value / impact

Innodata sells agentic code evaluation ("expert review and automated testing of agent-generated code") and RL environments. ForgeBench automates the mechanical checks and sends experts only the tasks the evidence flags: 7 of 243 in the full run. Tasks can be minted privately from a client's own codebase, exported in SWE-bench format for existing harnesses, and each task gives a binary, execution-based reward suitable for RL training.
