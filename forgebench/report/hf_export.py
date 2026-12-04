"""Hugging Face datasets export of a ForgeBench run.

``export_hf(run_dir, out_dir) -> Path`` writes a folder that can be pushed to the
Hub as-is (or loaded locally with ``datasets.load_dataset``)::

    <out_dir>/
      README.md                  dataset card: YAML front matter (configs, licence, tags,
                                 size) + description, guarantees, schema, limitations
      data/tasks/test.jsonl      one flat ForgeBench record per task (stable column types)
      data/swebench/test.jsonl   SWE-bench-compatible records (instance_id, patch,
                                 test_patch, FAIL_TO_PASS, PASS_TO_PASS, ...)
      forgebench_summary.json    copy of the run's summary.json
      EVIDENCE.md                copy of the run's evidence report (if present)

Free-form dictionaries (``source``, ``metadata``) are stored as JSON strings
(``source_json``, ``metadata_json``) so that every row has the same Arrow schema.
Stdlib only; nothing is uploaded anywhere.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Union

from .diffs import unified_patch
from .evidence import load_run_files
from .export import (
    SWEBENCH_FILE,
    compute_summary,
    difficulty_of,
    is_contaminated,
    mutation_score_of,
    per_test_lists,
    render_datacard,
    swebench_records,
    tier_of,
)

PathLike = Union[str, "os.PathLike[str]"]
TASKS_PATH = "data/tasks/test.jsonl"
SWEBENCH_PATH = "data/swebench/test.jsonl"
HF_CONFIGS = (("tasks", TASKS_PATH), ("swebench", SWEBENCH_PATH))

TASK_FEATURES = {
    "instance_id": "string", "title": "string", "kind": "string", "language": "string", "origin": "string",
    "parent_id": "string (nullable)", "family_id": "string", "tier": "string (nullable)",
    "difficulty": "string", "irt_difficulty": "float (nullable)", "problem_statement": "string",
    "requirements": "list<string>", "ac_to_tests_json": "string (JSON object)",
    "workspace": "list<{path, content}>", "reference_solution": "list<{path, content}>",
    "test_files": "list<{path, content}>", "test_command": "list<string>", "test_framework": "string",
    "timeout_s": "int", "patch": "string", "test_patch": "string", "FAIL_TO_PASS": "list<string>",
    "PASS_TO_PASS": "list<string>", "test_list_source": "string", "mutation_score": "float (nullable)",
    "mutants_killed": "int", "mutants_total": "int", "amplified": "bool", "pass_rate": "float (nullable)",
    "solvers_passed": "list<string>", "contamination_score": "float", "tags": "list<string>",
    "license": "string", "generator": "string", "repo": "string", "commit": "string",
    "source_json": "string (JSON object)", "metadata_json": "string (JSON object)",
}


def _blobs(files: Any) -> List[Dict[str, str]]:
    out = []
    for f in files or []:
        if isinstance(f, Mapping) and f.get("path") is not None:
            out.append({"path": str(f.get("path")), "content": str(f.get("content") or "")})
    return out


def hf_record(task: Mapping[str, Any], rep: Optional[Mapping[str, Any]], cal: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """One flat, schema-stable row for the ``tasks`` config."""
    md = dict(task.get("metadata") or {})
    src = dict(task.get("source") or {})
    tests = dict(task.get("tests") or {})
    f2p, p2p, how = per_test_lists(task, rep)
    reqs = md.get("requirements") if isinstance(md.get("requirements"), list) else []
    attempts = (cal or {}).get("attempts") or []
    return {
        "instance_id": str(task.get("task_id")),
        "title": str(task.get("title") or ""),
        "kind": str(task.get("kind")),
        "language": str(task.get("language")),
        "origin": str(task.get("origin")),
        "parent_id": task.get("parent_id"),
        "family_id": str(md.get("family_id") or task.get("parent_id") or task.get("task_id")),
        "tier": tier_of(task),
        "difficulty": difficulty_of(task, cal),
        "irt_difficulty": ((cal or {}).get("details") or {}).get("irt_difficulty"),
        "problem_statement": str(task.get("prompt") or ""),
        "requirements": [str(r) for r in reqs],
        "ac_to_tests_json": json.dumps(md.get("ac_to_tests") or {}, ensure_ascii=False, sort_keys=True),
        "workspace": _blobs(task.get("workspace")),
        "reference_solution": _blobs(task.get("reference_solution")),
        "test_files": _blobs(tests.get("files")),
        "test_command": [str(c) for c in tests.get("command") or []],
        "test_framework": str(tests.get("framework") or "pytest"),
        "timeout_s": int(tests.get("timeout_s") or 60),
        "patch": unified_patch(task.get("workspace"), task.get("reference_solution")),
        "test_patch": unified_patch(task.get("workspace"), tests.get("files")),
        "FAIL_TO_PASS": list(f2p or []),
        "PASS_TO_PASS": list(p2p or []),
        "test_list_source": how,
        "mutation_score": mutation_score_of(rep),
        "mutants_killed": int((rep or {}).get("mutants_killed") or 0),
        "mutants_total": int((rep or {}).get("mutants_total") or 0),
        "amplified": isinstance(md.get("amplification"), Mapping),
        "pass_rate": (cal or {}).get("pass_rate"),
        "solvers_passed": sorted({str(a.get("solver")) for a in attempts if a.get("passed")}),
        "contamination_score": float((cal or {}).get("contamination_score") or 0.0),
        "tags": [str(t) for t in task.get("tags") or []],
        "license": str(src.get("license") or "unspecified"),
        "generator": str(src.get("generator") or ""),
        "repo": str(src.get("repo") or ""),
        "commit": str(src.get("commit") or src.get("base_commit") or ""),
        "source_json": json.dumps(src, ensure_ascii=False, sort_keys=True),
        "metadata_json": json.dumps(md, ensure_ascii=False, sort_keys=True),
    }


def _write_jsonl(path: Path, rows: List[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def render_hf_card(summary: Mapping[str, Any], n_tasks: int, n_swebench: int) -> str:
    card = render_datacard(summary, n_swebench, configs=HF_CONFIGS)
    schema = "\n".join(f"| `{k}` | {v} |" for k, v in TASK_FEATURES.items())
    extra = f"""
## Loading
```python
from datasets import load_dataset

tasks = load_dataset("json", data_files="{TASKS_PATH}", split="train")      # {n_tasks} rows
swe = load_dataset("json", data_files="{SWEBENCH_PATH}", split="train")     # {n_swebench} rows
# from the Hub (after you push this folder): load_dataset("<namespace>/<name>", "swebench", split="test")
```

## Configs
| Config | File | Rows | Use |
|---|---|---:|---|
| `tasks` (default) | `{TASKS_PATH}` | {n_tasks} | full ForgeBench records: workspace, reference, hidden tests, requirements, proof data |
| `swebench` | `{SWEBENCH_PATH}` | {n_swebench} | SWE-bench-compatible instances for existing harnesses |

## `tasks` schema
| Column | Type |
|---|---|
{schema}

Grading a model on a `tasks` row: write `workspace` to an empty folder, overlay the model's edited
files, add `test_files`, run `test_command`; the task is solved when the command exits 0.
`FAIL_TO_PASS` must flip from failing to passing and `PASS_TO_PASS` must keep passing.
"""
    return card.rstrip() + "\n" + extra


def export_hf(run_dir: PathLike, out_dir: Optional[PathLike] = None) -> Path:
    """Write the HF-datasets layout for ``run_dir`` into ``out_dir`` (default ``<run_dir>/hf``)."""
    run = Path(run_dir)
    out = Path(out_dir) if out_dir else run / "hf"
    f = load_run_files(run)
    T, R, C = f["tasks"], f["reports"], f["calibrations"]
    if not T and not (run / "tasks.jsonl").is_file():
        raise FileNotFoundError(f"{run} has no tasks.jsonl - is it a ForgeBench run folder?")
    summary = f["summary"] or compute_summary(T, R, C)
    thr = float(((summary.get("contamination") or {}).get("threshold")) or 0.8)
    rows = [hf_record(t, R.get(t["task_id"]), C.get(t["task_id"])) for t in T
            if (not R or (R.get(t["task_id"]) or {}).get("valid")) and not is_contaminated(C.get(t["task_id"]), thr)]
    swe = swebench_records(T, R, C, thr, include="valid_clean",
                           created_at=str(summary.get("generated_at") or "") or None)
    out.mkdir(parents=True, exist_ok=True)
    _write_jsonl(out / TASKS_PATH, rows)
    _write_jsonl(out / SWEBENCH_PATH, swe)
    with open(out / "README.md", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_hf_card(summary, len(rows), len(swe)))
    with open(out / "forgebench_summary.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    if (run / "EVIDENCE.md").is_file():
        shutil.copyfile(run / "EVIDENCE.md", out / "EVIDENCE.md")
    return out


__all__ = ["export_hf", "hf_record", "render_hf_card", "TASKS_PATH", "SWEBENCH_PATH", "HF_CONFIGS", "SWEBENCH_FILE"]
