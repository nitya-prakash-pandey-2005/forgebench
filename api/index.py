"""Vercel entry point: the read-only ForgeBench dashboard API over the committed sample runs.

Live features (forge, proof replay, studio) are localhost-only by design and answer 403 here;
every view, the copilot and the dataset builder work from the run files in submission/sample_run.
If the app cannot start, every request answers 500 with the startup error, so it shows in the UI.
"""
import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from dashboard.app import create_app

    app = create_app(str(ROOT / "submission" / "sample_run"))
    # the run a recorded live forge produced (dashboard/web/public/recordings/forge.json), listed after the sample runs
    app.state.store.add_root(str(ROOT / "submission" / "live_runs"), prefix="live-")
except Exception:  # pragma: no cover - deployment diagnostics only
    _err = traceback.format_exc()
    print(_err, file=sys.stderr)

    async def app(scope, receive, send):  # minimal ASGI app that reports the startup error
        if scope["type"] != "http":
            return
        body = json.dumps({"detail": "API failed to start: " + _err[-1500:]}).encode()
        await send({"type": "http.response.start", "status": 500,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": body})
