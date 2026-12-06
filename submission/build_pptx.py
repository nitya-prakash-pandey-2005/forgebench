"""Build both pitch decks (kept for the old one-command entry point).

    C:\\Python314\\python.exe submission/build_pptx.py

Runs submission/deck/build_idea.py (official template deck -> ForgeBench_Idea_Submission.pptx/.pdf)
and submission/deck/build.py (FORGE OS deck -> ForgeBench_Pitch.pdf/.pptx). See submission/PITCH_DECK.md.
"""
import subprocess
import sys
from pathlib import Path

DECK = Path(__file__).resolve().parent / "deck"
for script in ("build_idea.py", "build.py"):
    subprocess.run([sys.executable, str(DECK / script), *sys.argv[1:]], check=True)
