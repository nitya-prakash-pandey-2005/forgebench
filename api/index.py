"""Vercel entry point: the read-only ForgeBench dashboard API over the committed sample runs.

Live features (forge, proof replay, studio) are localhost-only by design and answer 403 here;
every view, the copilot and the dataset builder work from the run files in submission/sample_run.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dashboard.app import create_app  # noqa: E402

app = create_app(str(ROOT / "submission" / "sample_run"))
