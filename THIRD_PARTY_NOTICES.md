# Third-party notices

ForgeBench itself is released under the MIT licence (see `LICENSE`, "ForgeBench contributors").
Everything listed below is used under its own permissive licence. No third-party source code is
copied into the ForgeBench Python package.

## Bundled data (signatures only)

The near-duplicate screen (`forgebench/calibrate/data/benchmark_signatures.json.gz`) stores MinHash
signatures and item ids derived from two public benchmarks. It does **not** contain their problem
text, prompts, solutions or tests. The file is rebuilt deterministically by
`forgebench/calibrate/build_signatures.py`.

| Dataset | Items | Licence | Attribution |
|---|---|---|---|
| HumanEval | 164 | MIT | Chen et al., "Evaluating Large Language Models Trained on Code" (2021), OpenAI, github.com/openai/human-eval |
| MBPP (Mostly Basic Python Problems) | 974 | CC BY 4.0 | Austin et al., "Program Synthesis with Large Language Models" (2021), Google Research, github.com/google-research/google-research/tree/master/mbpp |

## Seed code

All seed functions (`forgebench/generators/seeds/functions/**`, `seeds/js/**`), the seed
applications ShopCart and LendLib (`forgebench/generators/seeds/repos/**`), their feature packs and
their replayed git histories are original work by ForgeBench contributors, MIT. The replayed git
histories use the neutral identity `ForgeBench <forgebench@example.invalid>` and fixed dates.

## Python runtime dependencies

| Package | Licence | Use |
|---|---|---|
| pytest | MIT | runs hidden tests inside the sandbox |
| fastapi | MIT | dashboard API |
| uvicorn | BSD-3-Clause | dashboard server |
| httpx | BSD-3-Clause | dashboard tests |
| litellm (optional) | MIT | optional LLM solver backend |

The local LLM used for calibration (Ollama with `qwen2.5:7b`) is not bundled; it is called over
`http://127.0.0.1:11434` only when the `llm` profile is selected. Cached responses in
`out/llm_cache/` are outputs of that model run locally.

## Dashboard front-end (`dashboard/web`, bundled into `dashboard/web/dist`)

| Library | Version | Licence |
|---|---|---|
| react, react-dom | 19.3.1 | MIT |
| vite, @vitejs/plugin-react (build only) | 8.3.8 / 6.3.0 | MIT |
| typescript (build only) | 7.0.2 | Apache-2.0 |
| tailwindcss, @tailwindcss/vite | 4.3.5 | MIT |
| radix-ui | 1.8.1 | MIT |
| motion | 14.14.0 | MIT |
| @tanstack/react-query, react-table, react-virtual | 5.108.4 / 8.21.3 / 3.14.28 | MIT |
| @xyflow/react | 12.12.1 | MIT |
| d3-sankey | 0.12.3 | BSD-3-Clause |
| d3-scale, d3-shape | 4.0.3 / 3.2.1 | ISC |
| d3-force-3d | 3.0.6 | MIT |
| three, @react-three/fiber, @react-three/drei, @react-three/postprocessing | 0.187.0 / 9.8.2 / 10.7.9 / 3.2.2 | MIT |
| postprocessing | 6.39.6 | Zlib |
| cmdk | 1.1.1 | MIT |
| sonner | 2.0.8 | MIT |
| shiki | 4.6.0 | MIT |
| react-markdown, remark-gfm | 10.1.0 / 4.0.1 | MIT |
| lucide-react | 1.81.0 | ISC |
| class-variance-authority | 0.7.1 | Apache-2.0 |
| clsx, tailwind-merge | 2.1.1 / 3.7.1 | MIT |
| @fontsource-variable/geist, @fontsource-variable/jetbrains-mono | 5.3.0 | SIL OFL 1.1 |
| vitest, jsdom, @testing-library/* (tests only) | — | MIT |

Design inspiration: the count-up number component follows the idea of Magic UI's "number ticker"
(MIT) but is written from scratch; no Magic UI code is included. The component styling follows the
shadcn/ui conventions (MIT) and is written in `dashboard/web/src`.

Full licence texts of the front-end packages ship inside `dashboard/web/node_modules/<package>/LICENSE`
when the dashboard is built from source.

## Sample run `submission/sample_run/codebase/` (tasks minted from real open-source projects)

The tasks in `submission/sample_run/codebase/` are built from two unmodified open-source Python projects.
Each task's workspace, reference solution and hidden tests contain those projects' source and test code, so
this folder (not the ForgeBench package) redistributes third-party code. Licences are preserved per task:
every workspace keeps the project's own licence file with its copyright notice, and every task records the
licence in `source.license`, the licence file in `source.license_file`, the repository URL in `source.url`
and the exact commit in `source.commit`.

| Project | Commit used | Licence | Copyright |
|---|---|---|---|
| more-itertools, github.com/more-itertools/more-itertools | `2fcba76555fe5dec0ccccc6b30e6dda584b288d2` (HEAD) plus earlier bug-fix commits mined from its history (`source.commit` per task) | MIT (`LICENSE`) | Copyright (c) 2012 Erik Rose |
| toolz, github.com/pytoolz/toolz | `451af60dec590a6010e2babdbf391ea8f815122f` (HEAD) plus earlier bug-fix commits mined from its history (`source.commit` per task) | BSD-3-Clause (`LICENSE.txt`) | Copyright (c) 2013 Matthew Rocklin |

Injected-bug tasks (`repo_bug`) change one line of the project's code on purpose; the reference solution is the
project's original file. Mined tasks (`git_miner`) use the project's own commit: the parent tree is the
workspace and the commit's files are the reference and hidden tests. Neither project endorses ForgeBench.
