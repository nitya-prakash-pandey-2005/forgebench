# ForgeBench architecture (v2)

ForgeBench is a pipeline of small, swappable stages that turns a codebase into **proof-carrying coding tasks**. Stages talk only through the data contracts in `forgebench/models.py` (`Task`, `ValidationReport`, `CalibrationResult`, ...) and four protocols (`Generator`, `Runner`, `Solver`, `Variator`). A new generator, sandbox, solver or variator is one class; nothing else changes.

This document describes the ForgeBench v2 design: components, data flow, the proof gate, variation, calibration and the run folder. The "Status" column in section 12 says what is verified.

## Design goals

1. **Proof, not promises.** No task leaves the factory without executed evidence: the reference passes three clean runs, the starting state fails, FAIL_TO_PASS and PASS_TO_PASS are known per test, every acceptance criterion has a test, the tests kill mutants of the reference, nothing leaks, and a certificate hashes it all.
2. **Self-repair before rejection.** Weak tests are hardened automatically (mutation-guided amplification) and re-validated; only tasks that still fail go to the reject pile or the expert review queue.
3. **Offline and laptop-sized.** The demo profile needs no network, no API key, no Docker and no GPU. Docker and LLM solvers are optional upgrades.
4. **Byte-level repeatability.** Seeded generation, sorted iteration, content-hash ids and no wall-clock values inside tasks: the same seed gives a byte-identical `tasks.jsonl`.
5. **Auditable.** Every rejection has a reason; every task keeps provenance (`source.generator`, `repo`, `commit`, `path`, `license`); LLM answers are cached by key.

---

## 1. Component view

```mermaid
flowchart LR
    subgraph SRC[Sources]
        S1[Bundled apps<br/>ShopCart, LendLib]
        S2[Any local Python repo<br/>with its own tests]
        S3[Git history<br/>bug-fix commits]
        S4[Seed functions<br/>Python + JS]
    end

    subgraph GEN["forgebench.generators"]
        G1[RepoFeatureGenerator<br/>feature templates + ACs]
        G2[RepoBugGenerator<br/>bug_ops on covered lines]
        G3[GitMinerGenerator<br/>fix commits]
        G4[SyntheticBugGenerator<br/>SpecFeatureGenerator]
        BO[bug_ops<br/>shared operator library]
    end

    subgraph SBX["forgebench.sandbox"]
        R1[SubprocessRunner<br/>temp dir, timeout, junit,<br/>network guard]
        R2[DockerRunner<br/>no network, mem/cpu caps]
        RS[results.per_test_outcomes]
    end

    subgraph VAL["forgebench.validate"]
        V1[Validator<br/>proof gate]
        V2[MutationTester]
        V3[TestAmplifier<br/>mutation-guided]
        V4[certificate.verify]
    end

    subgraph VARY["forgebench.variation"]
        X1[VariationEngine<br/>surface / structural / semantic]
        X2[variators]
        X3[diversity<br/>MinHash, AST distance]
    end

    subgraph CAL["forgebench.calibrate"]
        C1[Calibrator<br/>pass@k, tiers]
        C2[Solvers: null, reference,<br/>heuristic, Ollama,<br/>OpenAI-compatible, LiteLLM]
        C3[irt.fit_from_calibrations<br/>Rasch]
        C4[ContaminationChecker<br/>MinHash vs signatures]
        C5[memorization.probe]
        C6[report_card]
    end

    subgraph OUT["forgebench.report + dashboard"]
        E1[export_dataset<br/>JSONL + summary]
        E2[evidence.write_evidence<br/>EVIDENCE.md]
        E3[hf_export + SWE-bench format]
        D1[Dashboard<br/>FastAPI + React,<br/>review queue]
    end

    CLI[forgebench CLI<br/>cli.py, pipeline.py,<br/>config.py, registry.py] --> GEN
    S1 --> G1
    S1 --> G2
    S2 --> G2
    S3 --> G3
    S4 --> G4
    BO -.-> G2
    BO -.-> G4
    GEN --> V1
    V1 --> V2
    V2 -- surviving mutants --> V3
    V3 -- hardened task --> V1
    V1 -. runs on .-> SBX
    V1 -- valid --> X1
    X1 --> X2
    X2 -- variants --> V1
    X1 --> X3
    V1 -- valid tasks + variants --> C1
    C1 --> C2
    C1 -. runs on .-> SBX
    C1 --> C3
    C1 --> C4
    C1 --> C5
    C1 --> C6
    C6 --> E1
    E1 --> E2
    E1 --> E3
    E1 --> D1
```

| Package | Main types | Responsibility | Owner |
|---|---|---|---|
| `forgebench/models.py` | `Task`, `FileBlob`, `TestSpec`, `RunResult`, `ValidationReport`, `SolverAttempt`, `CalibrationResult`, protocols | contracts; JSON round-trip | F7 (additive only) |
| `forgebench/generators/` | `RepoFeatureGenerator`, `RepoBugGenerator`, `GitMinerGenerator`, `SyntheticBugGenerator`, `SpecFeatureGenerator`, `bug_ops` | candidate tasks with requirements, reference, hidden tests | F2, F3 |
| `forgebench/sandbox/` | `SubprocessRunner`, `DockerRunner`, `overlay()`, `results.per_test_outcomes` | run tests in isolation, per-test outcomes | F4 |
| `forgebench/validate/` | `Validator`, `MutationTester`, `TestAmplifier`, `certificate.verify` | proof gate, test strength, self-hardening, certificates | F4 |
| `forgebench/variation/` | `VariationEngine`, variators, `diversity` | variant families, distances, diversity report | F5 |
| `forgebench/calibrate/` | `Calibrator`, solvers, `irt`, `contamination`, `memorization`, `report_card` | difficulty from real solvers, contamination and memorisation probes | F6 |
| `forgebench/report/` | `export_dataset`, `evidence.write_evidence`, `hf_export.export_hf` | run folder, EVIDENCE.md, SWE-bench and HF formats | F7 |
| `forgebench/cli.py`, `pipeline.py`, `config.py`, `registry.py` | CLI, profiles, orchestration, plug-in registry | wire the stages | F7 |
| `dashboard/` | `create_app`, `serve` | browse runs, families, evidence, expert review queue | F8 |

---

## 2. One `forgebench run`

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant CLI as CLI / Pipeline
    participant G as Generators
    participant V as Validator (proof gate)
    participant M as MutationTester
    participant A as TestAmplifier
    participant S as Runner (sandbox)
    participant X as VariationEngine
    participant C as Calibrator + solvers
    participant P as IRT / contamination / memorisation
    participant E as Report

    U->>CLI: forgebench run --profile demo
    CLI->>G: generate(n, seed)
    G-->>CLI: candidate Tasks (requirements, reference, hidden tests)
    loop each candidate
        CLI->>V: validate(task)
        V->>S: reference x3, workspace, stub, per-test results
        V->>M: score(task)
        M->>S: run tests on each mutant of the reference
        M-->>V: killed / total
        V-->>CLI: ValidationReport (+ details.checks, certificate)
        alt mutants survived
            CLI->>A: amplify(task)
            A->>S: run reference vs surviving mutants on new inputs
            A-->>CLI: task + extra hidden test file, {before, after}
            CLI->>V: re-validate hardened task
        end
    end
    CLI->>X: expand(valid task, k, seed)
    X-->>CLI: variants (tier, variator, distance)
    CLI->>V: validate every variant (same gate)
    loop each valid task and variant
        CLI->>C: calibrate(task)
        C->>S: run each solver's patch against hidden tests
        C-->>CLI: CalibrationResult (pass@k, attempts)
    end
    CLI->>P: Rasch fit, contamination screen, memorisation probe
    CLI->>E: export + EVIDENCE.md + SWE-bench / HF formats + manifest
    U->>U: forgebench dashboard (review queue)
```

Ordering decisions:

- **Validate before amplify, amplify before vary.** Variants inherit hardened tests, so one repair fixes the whole family.
- **Re-validate everything that changed.** Amplified tasks and every variant pass through the same gate; variators and the amplifier are allowed to fail, the gate is not.
- **Calibrate last.** Solvers are the expensive step (a CPU-only 7B model takes roughly 30-90 s per task on this machine), so they see only gate-approved tasks, and the `llm` profile caps how many.

---

## 3. A task's life cycle

```mermaid
stateDiagram-v2
    [*] --> Candidate: generator
    Candidate --> Rejected: reference fails / flaky / start state passes / leakage / stub passes
    Candidate --> Weak: gate passes but mutants survive
    Weak --> Hardened: TestAmplifier adds differential tests
    Hardened --> Valid: re-validation passes
    Hardened --> Review: still below mutation threshold
    Candidate --> Valid: all checks pass
    Valid --> Family: VariationEngine (each variant re-enters as Candidate)
    Valid --> Calibrated: solver ladder + IRT
    Calibrated --> Review: unsolved by all / contamination hit / orphan tests / false pass
    Calibrated --> Exported
    Review --> Exported: expert accepts (review.jsonl)
    Review --> Rejected: expert rejects
    Exported --> [*]
    Rejected --> [*]
```

Rejected tasks are kept in `stages/rejected.jsonl` with their reasons, so yields and rejection histograms are auditable.

---

## 4. The proof gate

| Check | How it is decided | Recorded in |
|---|---|---|
| Reference passes | workspace overlaid with the reference; all hidden tests pass in 3 clean sandbox runs | `reference_passes`, `details.checks` |
| Not flaky | per-test outcomes identical across the 3 runs | `flaky` |
| Starting state fails | the untouched workspace fails the FAIL_TO_PASS tests | `original_fails` |
| FAIL_TO_PASS / PASS_TO_PASS | per-test outcomes before vs after the reference; P2F (a test the reference breaks) invalidates the task | `details.fail_to_pass`, `details.pass_to_pass` |
| AC coverage | every acceptance criterion in `metadata.requirements` maps to >= 1 test that is in F2P or P2P | `details.ac_coverage` |
| Leakage probe | reference-only code does not appear in the prompt or workspace | `details.leakage` |
| Stub probe | a do-nothing / constant-returning stub fails the hidden tests | `details.stub_probe` |
| Mutation score | killed / total mutants of the reference (AST operators, capped per task) | `mutation_score`, `mutants_killed`, `mutants_total` |
| Amplification | surviving mutants trigger differential test generation; before / after scores | `details.amplification`, `metadata.amplification` |
| Certificate | SHA-256 of workspace, reference and tests + verdicts + runner + Python version | `details.certificate` |

`forgebench verify` recomputes the hashes and re-runs the checks, so a third party can confirm a certificate without trusting our run.

---

## 5. Self-hardening tests (TestAmplifier)

1. Take the mutants of the reference that survived the hidden tests (`MutationTester.surviving`).
2. Generate candidate inputs for the changed function: boundary values around constants in the code, values from the existing tests, and seeded random values; deterministic for a seed.
3. Run the reference and each surviving mutant on each input in the sandbox. Keep an input only where outputs differ; the reference's output becomes the expected value.
4. Write the kept cases as a new hidden test file, re-run the full gate, and record `{before, after, added_tests, file}`.
5. Stop at `max_new_tests` or the time budget. Mutants that no input distinguishes are likely equivalent and are reported, not counted as failures of the task.

This is differential testing against the reference, the same principle EvalPlus used to strengthen HumanEval and that Meta's ACH uses in production (see `research/PRIOR_ART.md` section 6); ForgeBench applies it per task, before release.

---

## 6. Variation

| Tier | Intent | Example variators (F5) |
|---|---|---|
| surface | same task, new surface | identifier rename (scope-aware), docstring/style rewrite, requirement paraphrase |
| structural | same behaviour, new code shape | statement reorder, module split, distractor code |
| semantic | new required behaviour | bug-operator swap, input-domain shift, feature-parameter change (fixed amount, min spend, expiry, stackable), Python -> JavaScript |

Every variant records `metadata.variation = {variator, tier, distance, params}`, `parent_id` and `metadata.family_id`. `distance` is `diversity.task_distance(parent, variant)`, a weighted mix of prompt, code, patch, test and AST distances (section 4 of `docs/METRICS.md`).

---

## 7. Calibration, IRT and probes

- **Solver ladder:** `null` (must fail) and `reference` (must pass) are controls that test the harness on every task; `heuristic` is a pattern-repair baseline (uses `bug_ops.inverse_candidates`); `ollama:qwen2.5:7b` is the local LLM; `openai:<model>` and `litellm:<model>` plug in hosted models.
- **LLM determinism:** temperature 0, prompts built from the task only, responses cached on disk under a key of (model, prompt hash, sample index), so a rerun replays the same answers (`details.llm_cache_keys`).
- **pass@k and tiers:** unbiased pass@k per solver; tiers from the non-control pass rate.
- **Rasch IRT:** `irt.fit_from_calibrations` fits task difficulty `b_i` and solver ability `theta_j` on the binary solve matrix.
- **Contamination screen:** MinHash similarity of each task against hashed signatures of HumanEval and MBPP; nearest match recorded.
- **Memorisation probe:** compares each solver on parents vs their surface variants.

---

## 8. Data model and conventions

```mermaid
classDiagram
    class Task {
        +str task_id  "origin-sha1[:10]"
        +TaskKind kind
        +Language language
        +Origin origin
        +str title
        +str prompt
        +List~FileBlob~ workspace
        +List~FileBlob~ reference_solution
        +TestSpec tests
        +str parent_id
        +List~str~ tags
        +Dict source
        +Difficulty difficulty
        +Dict metadata
    }
    class ValidationReport {
        +bool reference_passes
        +bool original_fails
        +bool flaky
        +float mutation_score
        +int mutants_total
        +int mutants_killed
        +List~str~ reasons
        +bool valid
        +Dict details
    }
    class CalibrationResult {
        +List~SolverAttempt~ attempts
        +float pass_rate
        +Difficulty difficulty
        +float contamination_score
        +bool contaminated
        +Dict details
    }
    Task "1" -- "1" ValidationReport : task_id
    Task "1" -- "0..1" CalibrationResult : task_id
    Task "1" <-- "*" Task : parent_id
```

Additive conventions (SPEC section 4), all optional:

| Field | Keys |
|---|---|
| `Task.metadata` | `requirements` (`"AC1: ..."`), `ac_to_tests`, `fail_to_pass`, `pass_to_pass`, `bug`, `family_id`, `variation`, `amplification`, `difficulty_knobs`, `entrypoint`, `domain`, `files_touched` |
| `Task.source` | `generator`, `seed`, `repo`, `commit`, `path`, `license` (always set) |
| `ValidationReport.details` | `checks`, `fail_to_pass`, `pass_to_pass`, `per_test`, `leakage`, `stub_probe`, `ac_coverage`, `amplification`, `certificate` |
| `CalibrationResult.details` | `pass_at_k`, `samples`, `irt_difficulty`, `robustness`, `contamination_match`, `llm_cache_keys` |

---

## 9. Determinism

- Every generator, variator and amplifier takes a `seed` and uses its own `random.Random(seed)`; no global random state, no wall-clock time, no UUIDs inside tasks.
- Files, tasks and repositories are iterated in sorted order; JSON is written with sorted keys.
- `task_id = <origin>-<sha1[:10]>` of the canonical task content (`forgebench.io.stable_task_id`), so identical content gets an identical id across machines.
- The run summary stores `seed`, the SHA-256 of `tasks.jsonl` and a SHA-256 fingerprint of the ForgeBench source; `forgebench verify-repro` runs twice and compares.
- LLM calls go through the on-disk cache, so calibration replays identically.

---

## 10. Sandbox and safety

| Concern | `SubprocessRunner` (default) | `DockerRunner` (optional) |
|---|---|---|
| File isolation | fresh temporary directory per run, removed afterwards | container filesystem, removed afterwards |
| Time limit | `TestSpec.timeout_s`; process killed on expiry (`timed_out=True`) | same, plus container stop |
| Environment | minimal environment variables; no inherited secrets | `python:3.12-slim` image |
| Network | Python-level guard injected via `sitecustomize` (loopback only) | `--network none` |
| Resources | OS defaults | memory and CPU caps |
| Results | JUnit XML parsed into per-test outcomes, stdout fallback | same |

Use `DockerRunner` for code from untrusted models. Bug injection and mutation produce test fixtures only; nothing leaves the sandbox. This build does not pull Docker images; `DockerRunner.available()` reports whether a local image can be used.

---

## 11. Run folder

```
out/runs/<run-id>/
  tasks.jsonl            exported tasks (valid base tasks + valid variants)
  validation.jsonl       one ValidationReport per candidate, rejected ones included
  calibration.jsonl      one CalibrationResult per exported task
  summary.json           yields, gate stats, diversity, calibration, determinism block
  swebench_format.jsonl  SWE-bench field names (instance_id, problem_statement, patch, test_patch, FAIL_TO_PASS, PASS_TO_PASS, ...)
  datacard.md            dataset card
  EVIDENCE.md            Different / Reliable / Repeatable, every number computed from the run files
  run_manifest.json      config, timings, counts, components used, fallbacks used, provenance hashes
  pipeline.log           full log
  stages/*.jsonl         generated, variants, rejected
  review.jsonl           expert decisions from the dashboard
```

The dashboard reads only this folder, so a run can be inspected later or on another machine.

---

## 12. Implementation status (4 Dec 2026)

Source: `run_manifest.json` -> `component_status` and `fallbacks_used` of the three runs in `submission/sample_run/`, all made with `--strict` (the run fails instead of using any built-in fallback). `fallbacks_used` is empty in every run.

| Component (as named in `summary.json` -> `components`) | Status in `--strict` runs | Evidence |
|---|---|---|
| `generator:repo_feature`, `generator:repo_bug`, `generator:git_miner`, `generator:synthetic`, `generator:spec` | real | `full/`: 64 base tasks from all 5 generators |
| `runner` (`SubprocessRunner`) | real | every validation and solver attempt |
| `validator` (proof gate + certificate) | real | `full/validation.jsonl`: 250 reports, 243 certificates |
| `amplifier` | real, but added 0 tests in the full run | 4 candidates, all unchanged (they test class methods; the amplifier currently probes plain functions with literal arguments). Golden fixture: 7/18 -> 18/18 mutants killed with 2 added tests (`tests/test_amplify.py`) |
| `variation_engine` | real | 186 variants minted, 181 re-validated |
| `diversity` | real | `full/diversity.json` |
| `solver:null`, `solver:reference`, `solver:heuristic` | real | controls hold on 243 / 243 tasks |
| `calibrator`, `irt`, `memorization` | real | `llm/irt.json`, `llm/memorization.json` (with `ollama:qwen2.5:7b`) |
| `contamination_checker` | real | 243 tasks screened, 0 flagged |
| `report_card` | real | `full/report_card.json` |

That is 18 components, all real (the manifest also lists the `exporter`, also real). Not verified: `DockerRunner` was never run against a live Docker daemon (its test is skipped when no daemon is running); the OpenAI-compatible and LiteLLM solver back-ends were not used in the sample runs.

## 13. Extension points

All four protocols are `typing.Protocol` with `@runtime_checkable`; a plug-in needs no base class.

```python
class Generator(Protocol):
    name: str
    def generate(self, n: int, seed: int = 0) -> List[Task]: ...

class Runner(Protocol):
    name: str
    def run(self, files: List[FileBlob], command: List[str], timeout_s: int) -> RunResult: ...

class Solver(Protocol):
    name: str
    def solve(self, task: Task) -> List[FileBlob]: ...

class Variator(Protocol):
    name: str
    def vary(self, task: Task, seed: int = 0) -> Optional[Task]: ...
```

| Protocol | What a customer team would plug in |
|---|---|
| `Generator` | a private monorepo's fix commits; a feature-template pack for its own domain; SQL or Java tasks |
| `Runner` | Kubernetes jobs, Firecracker micro-VMs, an existing CI farm |
| `Solver` | its own model behind an internal endpoint (or any OpenAI-compatible URL) |
| `Variator` | domain vocabulary rewrites (finance, healthcare), API-version migrations |
