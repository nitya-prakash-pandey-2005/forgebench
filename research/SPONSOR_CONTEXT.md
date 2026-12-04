# Sponsor context: Innodata Inc. (NASDAQ: INOD)

Researched 26 Nov 2026 from Innodata's own website and its press releases (via press-release reprints). Keys point to `research/SOURCES.md`. Financial figures are company-reported, not audited by us.

## 1. Who Innodata is

- "A global data engineering company" with a "36+ year track record"; its stated mission is to advance AI responsibly by providing "data, evaluation frameworks, and human expertise". `[S73][S70]`
- Scale claims on its homepage: 11,500+ in-house subject-matter experts, 20+ delivery locations, 120+ languages and dialects, and "Seven of the world's largest tech companies" as customers. `[S70]`
- Financial momentum: FY2025 revenue $251.7M (+48% organic) `[S72]`; Q2 2026 $92.1M (+58%) `[S74]`; Q3 2026 $95.6M (+53%), with FY2026 growth guidance raised to "~42% or more" `[S75]`.
- Leadership: Rahul Singhal became President and CEO on 30 Sep 2026; founder Jack Abuhoff became Executive Chairman ("a planned transition, made from a position of strength"). `[S74]`

## 2. What Innodata sells (as named on innodata.com)

| Line | Offerings named on the site `[S70][S71]` |
|---|---|
| Generative AI data | Supervised Fine-Tuning; Human Preference Optimization (RLHF + DPO); Data Collection + Creation; Off-the-Shelf Datasets |
| Evaluation and trust & safety | Model Safety, Evaluation + Red Teaming; **AI Benchmarks** ("uncover failure modes"); AI Assurance & Governance |
| Agentic AI | Agentic AI Evaluation & Observability (platform); **RL Environments for Agent Training**; **Agentic Code Evaluation** = "Expert review and automated testing of agent-generated code to ensure correctness, reliability, and production readiness" |
| Enterprise AI | consulting, data & AI engineering, copilots, agentic workflow automation |
| Physical AI, Federal | computer-vision data collection; a federal business unit |

Evaluation outputs are positioned to "support ship/no-ship decisions, governance reviews, audits, and model change validation", with "exportable reports" and "Audit-grade logging". `[S71]`

## 3. 2025-2026 signals that matter for Track 01

| Date | Signal | Why it matters for ForgeBench |
|---|---|---|
| 26 Feb 2026 | CEO: margin expansion through "automation, synthetic data generation, and evaluation platforms"; demand in "frontier model training, agentic AI, and physical AI is accelerating" `[S72]` | ForgeBench is all three at once: automation of task authoring, synthetic task data, an evaluation platform |
| 4 Aug 2026 | **AI Cyber Training Suite** (stage 1): "twelve datasets and evaluation systems" for AI coding agents to write secure code and repair vulnerabilities. A patch counts only if the original attack fails **and** "the software still works as intended". Best open-weight models repaired "at most 23%"; one fine-tuning round lifted unguided patching 18.4% -> 41.2%. Flaws "untangled by hand by Innodata's cybersecurity engineers". `[S73]` | Innodata already grades coding agents with an execution-based, two-sided check: the FAIL_TO_PASS / PASS_TO_PASS idea in security clothing. Every task was hand-built by engineers: exactly the cost ForgeBench automates |
| 6 Aug 2026 | Q2: growth "from pre-training and post-training to model evaluation and benchmarking"; released two public benchmarks to expose failure modes leaderboards miss; "early position in agentic reinforcement learning"; won a program for "reinforcement-learning environments for computer-use agentic tasks" `[S74]` | ForgeBench tasks are executable RL environments with a verifiable reward (hidden tests) and a benchmark at the same time |
| 5 Nov 2026 | Q3: "the move to agents, reinforcement learning and embodied intelligence"; "trust and safety work"; "traction beyond the frontier labs"; revenue concentration risk `[S75]` | Enterprise customers (beyond frontier labs) need **private** coding evals of their own codebases; a repeatable factory lowers cost per customer |

## 4. Likely judges' priorities (inference, labelled as such)

The judges are "industry experts" `[S1]` at a company whose business is data quality, evaluation and expert review. From the criteria and Innodata's positioning we infer they will reward:

1. **Verifiable quality over volume.** Innodata sells trust ("can be trusted at scale"); a task with evidence beats ten without. Show certificates, F2P/P2P and mutation scores, not just counts.
2. **Expert-in-the-loop economics.** Their margin story is automation of expert work `[S72]`. Show how many tasks needed human attention (review queue size) and why.
3. **RL-environment readiness.** Agentic RL is a stated growth line `[S74]`. Show that each task has a binary, execution-based reward and a sandbox.
4. **Benchmark vocabulary.** SWE-bench fields, pass@k, contamination, IRT difficulty: terms their evaluation teams use.
5. **Enterprise applicability.** "Point it at a client repo" beats "we bundled a demo app". Show `RepoBugGenerator` on a repository the judges did not see before, if possible.
6. **Honesty about limits.** An evaluation company will probe weaknesses (equivalent mutants, MinHash limits, small solver ladder). Pre-empt them (see `submission/FINALE_QA.md`).

## 5. How ForgeBench maps onto Innodata's catalogue

| Innodata line `[S70][S71]` | ForgeBench capability | Delivered artefact |
|---|---|---|
| AI Benchmarks | fresh, private coding benchmark per client and per model release | `tasks.jsonl`, `swebench_format.jsonl`, HF export, `EVIDENCE.md` |
| Agentic Code Evaluation | hidden tests + reference + certificate grade agent-written code; calibration runs real solvers | `calibration.jsonl` (pass@k, IRT difficulty), report card |
| RL Environments for Agent Training | each task = workspace + verifiable reward (tests) + sandbox command; variant families multiply environments | task JSON + runner command |
| Model Safety, Evaluation + Red Teaming | memorisation probe and contamination screen; leakage and stub probes catch reward hacking | `robustness`, `contamination_match`, `stub_probe` fields |
| SFT / RLHF data | verified (prompt, reference patch, tests) triples; failed solver attempts become preference pairs | export of tasks + attempts |
| Expert-in-the-loop / AI Assurance | review queue lists only tasks the gate flags (weak tests, unsolved by all, contamination hit, flaky, orphan tests) | dashboard queue, `review.jsonl` audit trail |
| AI Cyber Training Suite | same two-sided execution check; a security bug operator family is a natural extension | roadmap |

**Value statement for the pitch (keep it modest):** ForgeBench automates the checks Innodata's engineers do by hand on every coding task (does the reference work, do the tests catch near-misses, does each requirement have a test, is it new) and hands the experts only the tasks that fail a check. We do not have Innodata's cost data, so we quote public figures for expert time (about three reviewer-hours per task in Terminal-Bench 2.0 `[S33]`) and our own measured machine time per task (about 4.8 s of machine time per exported task in the full sample run: 243 tasks in 1,159 s with 8 workers on a laptop) and let the judges do the arithmetic.

## 6. What not to say
- Do not claim Innodata uses or endorses ForgeBench.
- Do not quote Innodata pricing, margins per task or customer names: we have none.
- Do not present the vendor (Datacurve) audit numbers as peer-reviewed `[S46]`.
