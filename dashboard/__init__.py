"""ForgeBench dashboard: FastAPI backend + prebuilt React front-end (``dashboard/web/dist``).

Entry points (SPEC section 6)::

    from dashboard.app import create_app, serve
    serve(runs_root="out/runs", host="127.0.0.1", port=8765)
"""

__all__ = ["__version__"]

__version__ = "0.2.0"
