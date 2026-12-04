"""``python -m dashboard --runs out/runs --port 8765``"""
import sys

from .app import main

sys.exit(main())
