# Submission folder

Everything a judge needs besides the code. All numbers in every file here come from [`sample_run/NUMBERS.md`](sample_run/NUMBERS.md).

| File | What it is |
|---|---|
| `ForgeBench_Pitch.pptx` | 11-slide pitch deck (16:9, dark theme, real dashboard screenshots); built from `PITCH_DECK.md` |
| `PITCH_DECK.md` | deck source with speaker notes (single source of truth for the slides) |
| `build_pptx.py` | renders `PITCH_DECK.md` into the `.pptx` (`python submission/build_pptx.py`, needs `python-pptx`) |
| `VIDEO_SCRIPT.md` | 3-minute demo video: shot list with exact commands and dashboard pages |
| `DEMO_SCRIPT.md` | 30-second live demo, 5-minute finale talk track, fallback plan |
| `HACK2SKILL_ANSWERS.md` | draft answers for the submission form (repo link filled in; add `<your video URL>` after recording) |
| `FINALE_QA.md` | 45 hard judge questions with short, honest answers |
| `sample_run/NUMBERS.md` | the measured numbers and the commands that produced them |
| `sample_run/full/` | sample dataset: 243 tasks from all 5 generators, 3 variants per task (`stages/` holds intermediate JSONL) |
| `sample_run/llm/` | 16 tasks calibrated against a local `qwen2.5:7b` (Ollama, CPU) |
| `sample_run/demo/` | the < 60 s live-demo run (16 tasks) |

Each run folder holds `tasks.jsonl`, `validation.jsonl`, `calibration.jsonl`, `summary.json`, `report_card.json`, `diversity.json`, `irt.json`, `memorization.json`, `swebench_format.jsonl`, `datacard.md`, `EVIDENCE.md`, `run_manifest.json` and `pipeline.log`.

## Reproduce the numbers in 3 commands

From the project root, after `pip install -e ".[dashboard]"`:

```bash
# 1. Re-check the committed dataset: hashes + reference passes + starting state fails, for all 243 tasks (~62 s)
python -m forgebench verify submission/sample_run/full

# 2. Rebuild a run from scratch and prove it is repeatable: same seed -> byte-identical tasks.jsonl, seed 8 -> different
python -m forgebench verify-repro --profile demo

# 3. Regenerate the full sample dataset (~19 min, 8 workers); compare its summary.json with sample_run/full/summary.json
python -m forgebench run --profile full --strict --out out/runs/full-sample
```

Where each headline number lives:

| Number | File and field |
|---|---|
| 64 generated, 62 valid, 186 variants, 181 valid, 243 exported | `full/summary.json` -> `totals`, `funnel`, `variants` |
| 7 rejections, all leakage | `full/summary.json` -> `rejected`; `full/stages/rejected.jsonl` |
| 676 / 676 ACs mapped | `full/summary.json` -> `requirements` |
| 1,086 F2P + 9,020 P2P | `full/summary.json` -> `tests` |
| mutation 4,491 / 4,856, mean 0.925 | `full/summary.json` -> `mutation` |
| amplifier: 4 candidates, 0 tests added | `full/summary.json` -> `amplification` |
| controls 0 / 243 and 243 / 243; heuristic 0.029 | `full/summary.json` -> `controls`, `solvers` |
| distances 0.192 / 0.038 / 0.331 | `full/summary.json` -> `families.mean_distance_by_tier` |
| diversity 0.968, entropy 0.78, near-dup 2.1 % | `full/diversity.json` |
| near-dup screen: max 0.188, 0 flagged | `full/summary.json` -> `contamination` |
| review queue 7 of 243 | `full/report_card.json` -> `review_queue` |
| seed 7, SHA-256 `159474b0...` | `full/summary.json` -> `determinism` |
| `qwen2.5:7b` 12 / 16, IRT +1.10 / -2.59 | `llm/calibration.jsonl`, `llm/irt.json` |
| memorisation gap +0.00 (n = 8) | `llm/memorization.json` |
| demo 16 tasks, 50.9 s | `demo/summary.json`, `demo/run_manifest.json` |
| all components real, no fallbacks | `*/run_manifest.json` -> `component_status`, `fallbacks_used` |
| 277 tests passed, 2 skipped | `python -m pytest -q` |

The LLM run needs Ollama with `qwen2.5:7b` (`python -m forgebench run --profile llm --strict --out out/runs/llm-sample`, ~43 min on CPU); cached responses in `out/llm_cache/` let it replay without re-querying the model. Timing figures depend on the machine (measured on Windows 11, 12 threads, 16 GB RAM, CPU only).

To browse everything: `python -m forgebench dashboard --runs submission/sample_run`, then open http://127.0.0.1:8765.
