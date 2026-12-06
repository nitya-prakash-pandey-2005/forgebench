# Demo video

**Final video: [`submission/ForgeBench_Demo.mp4`](ForgeBench_Demo.mp4)** (1920x1080, 4 min 12 s, narrated in Indian English by the `en-IN-PrabhatNeural` voice). It is recorded automatically from the running dashboard, so every frame shows real data:

```bash
python -m forgebench dashboard --runs submission/sample_run          # terminal 1
pip install edge-tts imageio-ffmpeg                                  # terminal 2
python submission/video/make_voice.py                                # narration, one mp3 per scene
node submission/video/record.mjs http://127.0.0.1:8765               # drives headless Edge through the scenes
python submission/video/mux.py                                       # -> submission/ForgeBench_Demo.mp4
```

Scenes and narration ([`submission/video/scenes.json`](video/scenes.json)):

| Scene | Screen | Narration |
|---|---|---|
| 01-boot | `/?run=full` | Coding benchmarks are failing their own tests. OpenAI stopped reporting SWE-bench Verified after finding flawed tests or descriptions in 59.4 percent of the problems it audited. This is ForgeBench: a factory that mints real-world coding tasks from existing codebases, and only exports the ones it can prove. |
| 02-overview | `/?run=full` | This is our full sample run. 64 tasks generated, 62 passed the proof gate, 181 re-validated variants, and 243 exported tasks. The gate rejected seven candidates, all for leakage. |
| 03-forge | `/forge?run=full` | Now watch it forge live. One click runs the whole pipeline offline, with no API key. Each task is generated, proven in a sandbox, varied, and proven again, and every stage streams in as it happens. |
| 04-flagship | `/flagship?run=full` | The flagship task follows the organisers' own example: add discount codes to a shopping app. Nine Given, When, Then acceptance criteria, each linked to the hidden tests that prove it. The reference is a multi-file patch, and all 78 existing ShopCart tests must stay green. Eleven of eleven gate checks passed, and sixteen of twenty mutants were killed. |
| 05-replay | `/flagship?run=full` | Don't trust the badge. Proof replay recomputes the hashes and re-runs the hidden tests from scratch, on this machine, while you watch. |
| 06-families | `/families?run=full` | Every task grows a family of surface, structural and semantic variants, and each one is re-proven from scratch. Semantic variants sit furthest from their parent, at 0.331 on average. So the challenges are genuinely different, not copies. |
| 07-calibration | `/calibration?run=llm` | We calibrate difficulty against a real model. A local Qwen 2.5, seven billion parameters, solves 12 of 16 tasks: all eight bug fixes, but only four of eight features. Renamed variants act as a memorisation probe. |
| 08-evidence | `/evidence?run=full` | Different, reliable and repeatable, with evidence for each. 676 of 676 acceptance criteria are tested, the mean mutation score is 0.925, every one of the 243 certificates re-checks, and the same seed produces a byte-identical dataset. |
| 08b-codebase | `/tasks?run=codebase` | And it works on code it has never seen. Pointed at two real open-source projects, toolz and more-itertools, it mined five real bug-fix commits from their git history, injected five more verified bugs, and proved all ten, with the licence and commit recorded on every task. |
| 09-studio | `/studio?run=full` | Task Studio brings your own codebase. Point it at any Python project, and ForgeBench mints and proves tasks from it, right in the browser. |
| 10-builder | `/builder?run=full` | The Dataset Builder slices the run by family, difficulty and tier, then exports a SWE-bench or Hugging Face bundle with a checksummed manifest. |
| 11-copilot | `/?run=full` | And JARVIS, the offline copilot, answers questions about the run from its own files, and cites every task it uses. |
| 12-review | `/review?run=full` | Experts only look where the evidence points: the report card flags seven of 243 tasks, ranked by risk, and every decision is saved. |
| 13-galaxy | `/galaxy?run=full` | Anyone can re-verify every certificate in about a minute, and the export is SWE-bench compatible. ForgeBench: proof, not promises. |

---

# Manual recording script (alternative, 3 minutes)

Format: screen recording at 1920x1080, voice-over, no face cam needed. Record the terminal in a large font (>= 18 pt) and the browser at 100-125 % zoom. All numbers are from `submission/sample_run/NUMBERS.md`; say them exactly as written here.

## Before recording

```bash
.venv\Scripts\activate                      # macOS / Linux: source .venv/bin/activate
python -m forgebench doctor                 # all green; warm the caches
python -m forgebench run --profile demo --strict --out out/runs/video-demo   # pre-run once so the second run is warm
python -m forgebench dashboard --runs submission/sample_run                  # keep this running in a second terminal
```

Open http://127.0.0.1:8765 in a browser, run selector set to `full`. Close notifications. The live run takes 45-60 s on a laptop: record it once in full, then cut the middle (shot 3).

## Shot list

| # | Time | Screen | Action / command | Voice-over |
|---|---|---|---|---|
| 1 | 0:00-0:15 | Title slide (`ForgeBench_Pitch.pptx` slide 1) | none | "Coding benchmarks are failing their own tests. OpenAI stopped reporting SWE-bench Verified after finding flawed tests or descriptions in 59.4 percent of the problems it audited. ForgeBench is a factory that mints coding tasks and only exports the ones it can prove." |
| 2 | 0:15-0:25 | Terminal | type `python -m forgebench run --profile demo --strict` | "One command, offline, no API key. Strict mode: no component may fall back to a stub." |
| 3 | 0:25-0:45 | Terminal, live view | let it run; cut from ~10 s to the final certificate box | "It generates eight tasks, starting with the organisers' example, add discount codes to a shopping app, proves each one, grows a variant for each, re-proves the variants and calibrates them. Sixteen proven tasks in about fifty seconds." |
| 4 | 0:45-1:05 | Dashboard, Overview (`full` run) | point at funnel and headline tiles | "This is our full sample run: 64 generated tasks, 62 passed the proof gate, 181 re-validated variants, 243 exported tasks. The gate rejected 7 candidates, all for leakage." |
| 5 | 1:05-1:35 | Dashboard, Task explorer -> flagship `[shopcart] Add discount codes (SPRING20: 20% off)` | scroll prompt, click AC1 to highlight its tests, show the Proof gate panel | "The flagship task: nine Given-When-Then acceptance criteria, each linked to the hidden tests that prove it. The reference is a multi-file patch. All 78 existing ShopCart tests must stay green. Eleven of eleven gate checks passed, sixteen of twenty mutants killed." |
| 6 | 1:35-1:55 | Dashboard, Families | open the discount-codes family, hover a semantic node | "Every task grows a family: surface, structural and semantic variants, each re-proven from scratch. Distance from the parent is measured; semantic variants sit furthest away, at 0.331 on average." |
| 7 | 1:55-2:20 | Dashboard, switch run to `llm`, Calibration page | show solver ladder, then IRT chart | "We calibrate against a real model. A local qwen 2.5 7B on CPU solves 12 of 16: all eight bug fixes, but only four of eight feature tasks. Renamed variants are a memorisation probe: identical results on all eight pairs." |
| 8 | 2:20-2:35 | Dashboard, switch back to `full`, Evidence page | scroll the Different / Reliable / Repeatable sections | "Every run writes this evidence report: 676 of 676 acceptance criteria tested, mean mutation score 0.925, and the same seed gives a byte-identical dataset." |
| 9 | 2:35-2:48 | Dashboard, Review queue | press `j` twice, show "why it is in the queue" | "Experts only look where the evidence says: the report card flags 7 of 243 tasks, ranked by risk, and every decision is saved." |
| 10 | 2:48-3:00 | Terminal, then slide 11 | `python -m forgebench verify submission/sample_run/full` (show the result line only; full run takes ~62 s, cut) | "Anyone can re-verify all 243 certificates in about a minute. Export is SWE-bench compatible. ForgeBench: proof, not promises." |

## Honesty checks for the voice-over

- Do not say the amplifier hardened tasks in the full run (it added 0 tests); if mentioned, say "it works on our golden fixture, 7 of 18 to 18 of 18 mutants killed".
- Do not call the data "contamination-free"; say "0 flagged by the near-duplicate screen".
- LLM calibration is on 16 function-level tasks; do not imply repository-level LLM results.

## Upload

Upload to your own YouTube (unlisted) or Google Drive account and paste the link into the form field `<your video URL>`.
