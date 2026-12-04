# Demo video script (3 minutes)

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
