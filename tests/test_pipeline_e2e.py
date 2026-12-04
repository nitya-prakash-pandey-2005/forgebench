"""End-to-end tests for the pipeline + CLI (owner F7).

A tiny run (few tasks, few mutants, null/reference solvers) exercises every stage that the demo
profile uses: generate -> proof gate -> vary -> re-validate -> calibrate -> analyse -> export.
The determinism test runs the same config twice and compares the tasks.jsonl SHA-256.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from forgebench.cli import main as cli_main
from forgebench.config import PipelineConfig
from forgebench.pipeline import run_pipeline

RUN_FILES = [
    "tasks.jsonl",
    "validation.jsonl",
    "calibration.jsonl",
    "summary.json",
    "swebench_format.jsonl",
    "datacard.md",
    "EVIDENCE.md",
    "run_manifest.json",
]


def _tiny_config(out_dir: Path, seed: int = 11) -> PipelineConfig:
    return PipelineConfig(
        n_tasks=4,
        seed=seed,
        generators=["synthetic", "spec"],
        max_mutants=4,
        reruns=2,
        amplify=False,
        variants_per_task=1,
        solvers=["null", "reference"],
        samples=1,
        contamination=True,
        irt=True,
        memorization=True,
        report_card=True,
        diversity=True,
        out_dir=str(out_dir),
        workers=4,
    )


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.fixture(scope="module")
def tiny_run(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("runs") / "tiny"
    return Path(run_pipeline(_tiny_config(out)))


def test_run_folder_has_every_artifact(tiny_run: Path):
    missing = [name for name in RUN_FILES if not (tiny_run / name).is_file()]
    assert not missing, f"missing run files: {missing}"


def test_summary_schema_and_counts(tiny_run: Path):
    summary = json.loads((tiny_run / "summary.json").read_text(encoding="utf-8"))
    assert summary.get("schema", "").startswith("forgebench.summary/")
    tasks = _jsonl(tiny_run / "tasks.jsonl")
    assert tasks, "export is empty"
    assert "determinism" in summary
    # every exported task carries a licence and a stable id
    for t in tasks:
        assert t["task_id"]
        assert t.get("source", {}).get("license"), f"task {t['task_id']} has no source.license"


def test_exported_tasks_are_valid(tiny_run: Path):
    tasks = {t["task_id"] for t in _jsonl(tiny_run / "tasks.jsonl")}
    reports = {r["task_id"]: r for r in _jsonl(tiny_run / "validation.jsonl")}
    for tid in tasks:
        assert tid in reports, f"exported task {tid} has no validation report"
        assert reports[tid]["valid"], f"exported task {tid} is not valid"


def test_swebench_rows_have_required_fields(tiny_run: Path):
    rows = _jsonl(tiny_run / "swebench_format.jsonl")
    assert rows
    for row in rows:
        for key in ("instance_id", "problem_statement", "patch", "test_patch", "FAIL_TO_PASS", "PASS_TO_PASS"):
            assert key in row, f"swebench row missing {key}"


def test_same_seed_same_dataset(tmp_path: Path, tiny_run: Path):
    again = Path(run_pipeline(_tiny_config(tmp_path / "again")))
    assert _sha(again / "tasks.jsonl") == _sha(tiny_run / "tasks.jsonl")


def test_cli_inspect_verify_evidence(tiny_run: Path, capsys):
    assert cli_main(["inspect", str(tiny_run), "--no-color"]) == 0
    assert cli_main(["evidence", str(tiny_run), "--no-color"]) == 0
    assert (tiny_run / "EVIDENCE.md").read_text(encoding="utf-8").strip()
    # re-rendering EVIDENCE.md keeps run_manifest.json consistent (the dashboard re-hashes artifacts)
    manifest = json.loads((tiny_run / "run_manifest.json").read_text(encoding="utf-8"))
    entry = (manifest.get("files") or {}).get("EVIDENCE.md")
    if entry:
        assert entry["sha256"] == _sha(tiny_run / "EVIDENCE.md")
    assert cli_main(["verify", str(tiny_run), "--limit", "2", "--no-color"]) == 0
    capsys.readouterr()


def test_cli_profiles_lists_demo(capsys):
    assert cli_main(["profiles", "--no-color"]) == 0
    assert "demo" in capsys.readouterr().out
