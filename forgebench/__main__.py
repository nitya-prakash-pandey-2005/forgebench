"""``python -m forgebench`` entry point (same as the ``forgebench`` console script)."""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
