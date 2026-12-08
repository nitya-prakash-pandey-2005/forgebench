<p align="center"><img src="docs/img/banner.svg" alt="ForgeBench: proof-carrying coding task factory" width="100%"></p>

<h1 align="center"><img src="docs/img/logo.svg" alt="" width="40" align="top"> ForgeBench</h1>

**A proof-carrying coding task factory: point it at a codebase and get realistic coding tasks (requirements, reference solution, hidden tests), each exported only with proof that its tests are right, strong and reproducible.**

Innodata AI Hackathon 2026 · Track 01 "Coding Task Factory" · MIT licence · runs offline on a laptop, no API key needed

| | |
|---|---|
| **Live demo** | [https://forgebench-six.vercel.app](https://forgebench-six.vercel.app) (read-only dashboard over the sample runs; live forging needs a local install) |
| **Demo video** | [Watch on Google Drive](https://drive.google.com/file/d/1s691YdVoAiwbNvm9XJ1IwKrOXW_WlJWT/view?usp=sharing) (4 min, narrated) · local copy: [`submission/ForgeBench_Demo.mp4`](submission/ForgeBench_Demo.mp4) |
| **Pitch deck** | [Idea submission deck (PDF)](https://github.com/nitya-prakash-pandey-2005/forgebench/blob/main/submission/ForgeBench_Idea_Submission.pdf) · [FORGE OS pitch deck (PDF)](https://github.com/nitya-prakash-pandey-2005/forgebench/blob/main/submission/ForgeBench_Pitch.pdf) · [`submission/ForgeBench_Idea_Submission.pdf`](submission/ForgeBench_Idea_Submission.pdf) (official template, 11 slides) · [`submission/ForgeBench_Pitch.pdf`](submission/ForgeBench_Pitch.pdf) (FORGE OS deck) |


**Contents:** [Why](#-why-ai-coding-task-data-needs-proof) · [Quickstart](#-30-second-quickstart) · [Flagship](#-flagship-walkthrough-add-discount-codes-to-a-shopping-app) · [Real codebases](#-real-open-source-codebases) · [Numbers](#-headline-numbers-measured-4-dec-2026) · [Pipeline](#️-pipeline) · [Dashboard](#️-forge-os-the-dashboard) · [Wireframes](#-wireframes) · [Architecture](#️-architecture) · [Outputs](#-output-formats) · [Roadmap](#-scope-and-roadmap)

![FORGE OS overview: 243 tasks, every one proven](dashboard/screenshots/01-overview.png)

---

# 🚨 Why AI-coding task data needs proof

Coding benchmarks and training sets decide which models get bought and shipped, and their tests are failing:

- **OpenAI stopped reporting SWE-bench Verified (Feb 2026)** after finding material test or description flaws in **59.4%** of the 138 problems it audited; in July 2026 it estimated that **~30%** of the successor, SWE-Bench Pro, is broken, including low-coverage tests that let incomplete fixes pass. ([OpenAI, Feb 2026](https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified/); [OpenAI, Jul 2026](https://openai.com/index/separating-signal-from-noise-coding-evaluations/))
- **Weak tests reorder leaderboards:** adding 80x more tests to HumanEval cut pass@k by up to 19.3-28.9% and flipped model rankings. ([EvalPlus](https://arxiv.org/abs/2305.01210))
- **Hand-built tasks are slow:** Terminal-Bench 2.0 kept 89 of 229 contributed tasks, and each needed about three hours of reviewer attention. ([Terminal-Bench](https://arxiv.org/html/2601.11868v1))

So a task factory is only useful if every task carries evidence that its tests are correct, strong and traceable to its requirements. More: [`research/PROBLEM_EVIDENCE.md`](research/PROBLEM_EVIDENCE.md) (13 cited facts). Comparison with SWE-bench, SWE-smith, R2E-Gym, SWE-rebench, EvalPlus and others: [`research/PRIOR_ART.md`](research/PRIOR_ART.md).

# 🚀 30-second quickstart

Python 3.10+ (the sample runs used Python 3.14.6 on Windows 11). No network or API key needed.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS / Linux: source .venv/bin/activate
pip install -e ".[dashboard]"
python -m forgebench doctor                         # checks python, pytest, node, docker, ollama, components
python -m forgebench run --profile demo --strict    # 16 proven tasks; 50.9 s measured on a 12-thread laptop
python -m forgebench verify latest                  # re-checks every task's validity certificate
python -m forgebench verify-repro --profile demo    # runs twice: same seed -> byte-identical tasks.jsonl
python -m forgebench dashboard --runs submission/sample_run
```

Then open <http://127.0.0.1:8765> to browse the prebuilt runs (`full`, `llm`, `demo`, `codebase`). Add `/?tour=1` for the narrated guided tour, or press `j` to ask the copilot (`Ctrl K` opens the command palette).

**Rebuild or develop the dashboard UI** (Node 20+; the built bundle in `dashboard/web/dist` is what the command above serves):

```bash
cd dashboard/web
npm ci
npm run build        # production bundle -> dashboard/web/dist
npm run dev          # hot-reload UI on http://127.0.0.1:5174, proxied to the API on 8765
npm run typecheck && npm test
```

**Deploy the read-only dashboard to Vercel:** import this repository in Vercel (or run `npx vercel` from the repo root). Framework preset **Other**, no settings: `[tool.vercel] entrypoint` in [`pyproject.toml`](pyproject.toml) points Vercel at [`api/index.py`](api/index.py), one FastAPI function that serves the API over `submission/sample_run` and the prebuilt UI in `dashboard/web/dist`. Live Forge, Proof Replay and Task Studio run code, so they are enabled on localhost only.

`--strict` makes the run fail instead of using any built-in fallback component; all 18 components were real in every sample run (`run_manifest.json` -> `fallbacks_used: []`).

**Optional: run every hidden test inside Docker** (no network, 1 CPU, 1 GB, all capabilities dropped):

```bash
docker build -t forgebench-sandbox:py312 -f docker/sandbox.Dockerfile docker
# PowerShell: $env:FORGEBENCH_DOCKER_IMAGE="forgebench-sandbox:py312"   bash: export FORGEBENCH_DOCKER_IMAGE=forgebench-sandbox:py312
python -m forgebench run --profile demo --strict --runner docker
```

**Optional: calibrate against a real local model.** Install [Ollama](https://ollama.com), then:

```bash
ollama pull qwen2.5:7b
python -m forgebench run --profile llm --strict     # ~43 min on CPU; responses cached in out/llm_cache/
```

# 🛒 Flagship walkthrough: "add discount codes to a shopping app"

The organisers' own example, done on **ShopCart**, a bundled multi-module order backend (catalog, customers and tiers, cart, Decimal money, pricing pipeline, tax, shipping, inventory, orders) with 78 tests of its own. Task `synthetic-205744451e`:

| Step | What ForgeBench produced |
|---|---|
| Requirements | an issue-style feature request and **9 Given/When/Then acceptance criteria** (`metadata.requirements`) |
| Reference solution | a **multi-file patch**: new `discounts.py` plus changes to errors, cart, orders and `__init__` |
| Hidden tests | 15 FAIL_TO_PASS tests, each mapped to an AC (`metadata.ac_to_tests`), plus **all 78 existing ShopCart tests as PASS_TO_PASS** regression checks |
| Proof gate | 11/11 checks: reference passes 3x, start state fails, 9/9 ACs mapped, 16/20 mutants killed, no leakage, stubs rejected, certificate recorded |
| Variant family | parameters give distinct, re-verified tasks: percent vs fixed amount, min-spend threshold, expiry (injectable clock), single-use / usage limit, stackable vs exclusive, case-insensitive codes |

See it yourself: `python -m forgebench inspect submission/sample_run/full --task synthetic-205744451e`, or the dashboard task page (screenshot above).

# 🧰 Harbor task packages (Track 1 submission format)

[`harbor_tasks/click/`](harbor_tasks/click/) holds five **feature** tasks generated from **pallets/click 8.5.1** (base commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`) in the **Harbor 0.25.x** layout: `instruction.md`, `solution/`, `tests/` with `fail_to_pass.json` / `pass_to_pass.json`, `environment/Dockerfile`, `task.toml`. Each adds a new parameter type with its own rules (`Duration`, `KeyValue`, `CommaList`, `ByteSize`, `Regex`). Every package was proven before export: feature tests fail on the base commit, pass with the reference patch, and all 2,356 existing click tests stay green. In Docker with Harbor 0.25, all five score **nop 0.0 / oracle 1.0**. Builder and validation steps: [`harbor_tasks/README.md`](harbor_tasks/README.md).

# 🌍 Real open-source codebases

Point ForgeBench at any local Python project with `--repo PATH` (injected, verified bugs) and `--git-repo PATH` (real bug-fix commits mined from history). The `codebase` sample run did this on two projects it had never seen, **toolz** (BSD-3) and **more-itertools** (MIT), at pinned commits:

- **10/10 tasks proven**, 0 rejected: 5 mined from real fix commits (e.g. toolz #603 `partition_all`, #635 `interpose`, more-itertools #1308 `bucket`) and 5 injected bugs.
- Each project's own test suite becomes the regression check: 5,388 PASS_TO_PASS tests, mean mutation score 0.93.
- Every task records the source URL, commit, licence file, and any quarantined tests (flaky, slow, or failing on the clean repo) with the reason.
- Repeatable on real code too: two runs with the same seed gave a byte-identical `tasks.jsonl` (`f5f11b52...`).

Command, commits and numbers: [`submission/sample_run/NUMBERS.md`](submission/sample_run/NUMBERS.md#codebase---real-open-source-codebases-6-dec-2026). Attribution: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

# 📊 Headline numbers (measured 4 Dec 2026)

Every number comes from [`submission/sample_run/NUMBERS.md`](submission/sample_run/NUMBERS.md) and the run folders next to it.

| | `full/` sample dataset | `llm/` real-model calibration | `demo/` live run |
|---|---|---|---|
| Base tasks generated -> passed proof gate | 64 -> 62 (5 generators) | 8 -> 8 | 8 -> 8 |
| Variants minted -> re-validated | 186 -> 181 | 8 -> 8 | 8 -> 8 |
| Tasks exported | **243** (62 families, 100 % multi-tier) | 16 | 16 |
| Rejected by the gate | 7, all for leakage | 0 | 0 |
| Acceptance criteria mapped to tests | **676 / 676** (100 %) on 168 tasks | - | - |
| Hidden tests | 1,086 F2P + 9,020 P2P ids, exact lists on 243 / 243 | - | - |
| Mutation testing | 4,491 / 4,856 killed; mean **0.925**; 93.8 % of tasks >= 0.8 | - | - |
| Controls (null / reference) | 0 / 243 and 243 / 243 | 0 / 16 and 16 / 16 | hold |
| Solver results | heuristic pass@1 0.029 | **`qwen2.5:7b` 12 / 16 (pass@1 0.75)**; heuristic 0 / 16 | - |
| Near-duplicate screen (HumanEval + MBPP) | 243 screened, max 0.188, 0 flagged | - | - |
| Certificates re-verified | **243 / 243 in 62 s** | - | - |
| Determinism | seed 7, SHA-256 `159474b0...a5d230` | LLM answers replay from cache | same seed -> identical bytes; seed 8 -> different |
| Wall time | ~19 min | ~43 min (LLM on CPU) | **50.9 s** |

Engineering: 278 tests passed, 1 skipped (by design while Docker is running), `python -m pytest -q`.

# ⚙️ Pipeline

```mermaid
flowchart LR
    SRC[Sources<br/>ShopCart, LendLib,<br/>any local Python repo,<br/>git history, seed functions] --> GEN[Generate<br/>5 generators]
    GEN --> GATE{Proof gate<br/>ref passes x3, start fails,<br/>F2P / P2P, AC coverage,<br/>leakage + stub probes,<br/>mutation score, certificate}
    GATE -- below 0.8 mutation score --> AMP[Amplify<br/>mutation-guided tests]
    AMP --> VAR
    GATE -- valid --> VAR[Vary<br/>surface / structural / semantic]
    VAR --> REVAL{Re-validate<br/>every variant}
    REVAL --> CAL[Calibrate<br/>null, reference, heuristic,<br/>local LLM; pass@k]
    CAL --> ANA[Analyse<br/>Rasch IRT, memorisation gap,<br/>diversity, near-dup screen,<br/>review queue]
    ANA --> EXP[Export<br/>tasks.jsonl, SWE-bench JSONL,<br/>HF folder, EVIDENCE.md]
    GATE -. rejected with reason .-> REJ[(stages/rejected.jsonl)]
    REVAL -. rejected .-> REJ
```

Details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Every metric is defined in [`docs/METRICS.md`](docs/METRICS.md).

## The proof gate

A task is exported only if every check passes; each result is written to `validation.jsonl` with a reason when it fails.

| Check | Rule | Catches |
|---|---|---|
| Reference passes, not flaky | all hidden tests pass in 3 clean runs, identical per-test results | broken or nondeterministic tasks |
| Starting state fails | the untouched workspace fails the FAIL_TO_PASS tests | trivial tasks |
| FAIL_TO_PASS / PASS_TO_PASS | exact per-test lists, SWE-bench vocabulary | regressions hidden behind a single pass/fail bit |
| AC coverage | every acceptance criterion maps to at least one test | requirements nobody checks |
| Leakage probe | no reference line in the prompt, no hidden test or VCS data in the workspace | answer leaks |
| Stub / shortcut probe | do-nothing and constant-returning stubs must fail | tests that reward shortcuts |
| Mutation score | hidden tests must kill mutants of the reference (measured and recorded; weak tasks go to review) | weak tests that pass near-miss answers |
| Certificate | SHA-256 of workspace, reference and tests + verdicts + runner | silent edits after validation (`forgebench verify`) |

# ✅ Different / Reliable / Repeatable

The problem statement asks for evidence that challenges are "different, reliable, and repeatable". Each run writes `EVIDENCE.md` with exactly these three sections, computed from the run files.

| Claim | Evidence (full run unless noted) | File |
|---|---|---|
| **Different** | 14 domains, 2 languages, bug-fix + feature; 11 variators in 3 tiers; mean distance from parent surface 0.192, structural 0.038, semantic 0.331; lexical diversity 0.968; coverage entropy 0.78 over 20 categories; 0 exact duplicates; cross-family near-duplicate rate 2.1 % | `full/EVIDENCE.md` §1, `full/diversity.json` |
| **Reliable** | 243 / 243 certified; 676 / 676 ACs tested; mean mutation score 0.925; controls hold on every task; 7 leaking candidates rejected; 5 weak-solver passes and 2 low-mutation tasks queued for expert review | `full/EVIDENCE.md` §2, `full/validation.jsonl`, `full/report_card.json` |
| **Repeatable** | seed 7 -> `tasks.jsonl` SHA-256 `159474b0578ab08c41c8c7b3bbed4e62bdb589ebb190dd32279c9cedb2a5d230`; `verify-repro` byte-identical on the same seed, different on seed 8; 243 / 243 certificates re-verified | `full/EVIDENCE.md` §3, `full/summary.json` -> `determinism` |

Real-model calibration (`llm/`): `qwen2.5:7b` solves 8 / 8 bug-fix tasks but only 4 / 8 implement-from-spec tasks; Rasch ability +1.10 vs heuristic -2.59; on 8 original / renamed-variant pairs its result is identical every time (gap +0.00, 95 % CI +0.00..+0.00), so this probe found no sign of surface-form memorisation on these tasks.

# 🖥️ FORGE OS: the dashboard

A sci-fi mission-control UI (React 19, Vite, Tailwind 4, anime.js) over the FastAPI backend in [`dashboard/`](dashboard/). Every number on screen links to the run files it came from.

| Screen | What you can do |
|---|---|
| **Overview** `/` | the track's three requirements, each answered with live numbers; determinism SHA; one-click certificate re-check |
| **Live Forge** `/forge` | press FORGE: a real pipeline run streams in stage by stage (server-sent events); tasks appear as they pass or fail the proof gate |
| **Task detail + Proof Replay** `/task/:id` | prompt, Given/When/Then criteria mapped to hidden tests, the reference diff, gate checks, and **Replay proof live**: hashes and hidden tests re-run from scratch while you watch |
| **Task Studio** `/studio` | mint one task on demand from a recipe, or **bring your own codebase** (any local Python repo) and watch it pass the gate |
| **Families** `/families` | every task's surface / structural / semantic variants and their distance from the parent |
| **Calibration** `/calibration` | solver ladder, pass@k, IRT difficulty, memorisation probe (`llm` run: local `qwen2.5:7b`) |
| **Evidence** `/evidence` | Different / Reliable / Repeatable, with controls and contamination screen |
| **Dataset Builder** `/builder` | filter by kind, language, tier, difficulty, mutation score; export `tasks.jsonl`, SWE-bench or Hugging Face zip with a SHA-256 manifest |
| **Review queue** `/review` | risk-ranked expert queue (`j` / `k`, `a` accept, `f` needs fix, `r` reject); decisions saved to the run |
| **Galaxy** `/galaxy` | every task as a star, clustered by family |
| **Ask FORGE (JARVIS copilot)** `j` or the Ask FORGE button | plain-English questions answered from the run's own files, every task cited; offline, no model needed; 10-step narrated tour at `/?tour=1` |

| | |
|---|---|
| ![Overview](dashboard/screenshots/01-overview.png) **Overview**: requirement-by-requirement answers | ![Live Forge](dashboard/screenshots/09-forge.png) **Live Forge**: a real run streaming in |
| ![Task detail](dashboard/screenshots/03-task-detail.png) **Flagship task**: ACs mapped to tests, proof gate | ![Proof replay](dashboard/screenshots/10-proof-replay.png) **Proof Replay**: the certificate re-checked live |
| ![Copilot](dashboard/screenshots/13-copilot.png) **Ask FORGE**: grounded answers with cited tasks | ![Studio](dashboard/screenshots/11-studio.png) **Task Studio**: bring your own codebase |
| ![Builder](dashboard/screenshots/12-builder.png) **Dataset Builder**: slice and export | ![Families](dashboard/screenshots/04-families.png) **Variant families** by tier |
| ![Calibration](dashboard/screenshots/05-calibration.png) **Calibration** with `qwen2.5:7b` | ![Evidence](dashboard/screenshots/06-evidence.png) **Evidence**: Different / Reliable / Repeatable |
| ![Review](dashboard/screenshots/07-review.png) **Expert review queue** | ![Galaxy](dashboard/screenshots/08-galaxy.png) **Task galaxy** |

# 📐 Wireframes

Ten key screens, schematic. Numbered markers match the captions; values are illustrative.

| | |
|---|---|
| <img src="docs/img/wireframes/01-overview.png" alt="Overview wireframe" width="100%"><br>**Overview** | <img src="docs/img/wireframes/02-live-forge.png" alt="Live Forge wireframe" width="100%"><br>**Live Forge** |
| <img src="docs/img/wireframes/03-task-detail.png" alt="Task detail + Proof Replay wireframe" width="100%"><br>**Task detail + Proof Replay** | <img src="docs/img/wireframes/04-task-studio.png" alt="Task Studio wireframe" width="100%"><br>**Task Studio** |
| <img src="docs/img/wireframes/05-families.png" alt="Variant families wireframe" width="100%"><br>**Variant families** | <img src="docs/img/wireframes/06-calibration.png" alt="Calibration wireframe" width="100%"><br>**Calibration** |
| <img src="docs/img/wireframes/07-evidence.png" alt="Evidence wireframe" width="100%"><br>**Evidence** | <img src="docs/img/wireframes/08-dataset-builder.png" alt="Dataset Builder wireframe" width="100%"><br>**Dataset Builder** |
| <img src="docs/img/wireframes/09-copilot.png" alt="Ask FORGE copilot wireframe" width="100%"><br>**Ask FORGE copilot** | <img src="docs/img/wireframes/10-review.png" alt="Review queue wireframe" width="100%"><br>**Review queue** |

# 🏗️ Architecture

## Process flow and use case

![Process flow and use case](docs/img/process-flow.png)

## Proof gate sequence

![Proof gate sequence](docs/img/sequence-gate.png)

## System architecture

![Architecture](docs/img/architecture.png)

# 📦 Output formats

| File | What it is |
|---|---|
| `tasks.jsonl` | one task per line: prompt, workspace, reference solution, hidden tests, requirements, `ac_to_tests`, F2P / P2P lists, family and variation metadata |
| `validation.jsonl`, `calibration.jsonl` | per-task proof-gate report with certificate; per-task solver attempts, pass@k, difficulty |
| `swebench_format.jsonl` | SWE-bench field names (`instance_id`, `problem_statement`, `patch`, `test_patch`, `FAIL_TO_PASS`, `PASS_TO_PASS`, ...) |
| Hugging Face dataset folder | `python -m forgebench export <run> --format hf --out <folder>`, with a dataset card (`datacard.md`) |
| `EVIDENCE.md`, `summary.json`, `report_card.json` | human-readable evidence report and machine-readable aggregates |
| `run_manifest.json` | config, timings, component status, `fallbacks_used`, provenance hashes |

# 🔌 Plug in your own

Four `typing.Protocol`s in [`forgebench/models.py`](forgebench/models.py); a plug-in is one class.

| Protocol | Method | Example |
|---|---|---|
| `Generator` | `generate(n, seed) -> List[Task]` | your monorepo's fix commits (`--git-repo PATH`), bugs in any local Python repo (`--repo PATH`) |
| `Runner` | `run(files, command, timeout_s) -> RunResult` | subprocess (default), Docker (included), your cluster |
| `Solver` | `solve(task) -> List[FileBlob]` | 6 back-ends included: null, reference, heuristic, Ollama, OpenAI-compatible, LiteLLM |
| `Variator` | `vary(task, seed) -> Optional[Task]` | 11 included across surface / structural / semantic tiers |

# 🗂️ Repository layout

| Path | Contents |
|---|---|
| `forgebench/` | the factory: `generators/`, `sandbox/`, `validate/`, `variation/`, `calibrate/`, `report/`, `pipeline.py`, `cli.py` |
| `configs/` | run profiles `demo.json`, `full.json`, `llm.json` |
| `dashboard/` | FastAPI backend + prebuilt web front-end; `screenshots/` |
| `tests/` | 278 passing tests |
| `submission/` | pitch deck (`ForgeBench_Pitch.pptx`), scripts, form answers, finale Q&A, `sample_run/` with the three measured runs |
| `docs/` | architecture, metrics, judging map |
| `research/` | problem evidence, prior art, sponsor context, sources |

# 🧭 Scope and roadmap

ForgeBench reports what it measured, including where it stops. Each point below is a known edge with a planned next step.

- **Test amplification works on plain functions today.** It took the golden weak-test fixture from 7/18 to 18/18 mutants killed with 2 added tests. Next: class-method probing, for the 4 base suites in `full/` that stayed below the 0.8 mutation target. Until then, mutation score is measured and reported, and low scorers go to the review queue.
- **Real-model calibration covers function-level tasks.** The `llm/` run calibrated 8 tasks plus 8 renamed variants against a local 7B model; repository-level tasks use offline baselines. Next: more solvers for a finer IRT difficulty ladder.
- **Sources: bundled apps, injected bugs, mined fix commits and real projects.** The `codebase` run proved 10/10 tasks on toolz and more-itertools, and `harbor_tasks/click` adds 5 feature tasks on click. Next: more languages beyond Python (JavaScript is supported for selected tasks).
- **Contamination screening is conservative by design.** MinHash against HumanEval + MBPP signatures catches near-verbatim reuse, not paraphrases, so we never label a task "contamination-free".
- **Mutation score is a proxy for test strength.** Equivalent mutants cap it, so it informs review rather than proving test quality alone.
- **The demo forge takes about 50 s on a laptop** (`verify-repro` runs 44.6-59.8 s), because every task really runs its tests in a sandbox.

# 📄 Licence

MIT, copyright "ForgeBench contributors" ([`LICENSE`](LICENSE)). Third-party components and data signatures: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
