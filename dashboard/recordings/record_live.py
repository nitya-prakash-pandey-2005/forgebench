"""Record real live-job event streams (forge, proof replay, studio) for the hosted read-only demo.

The hosted dashboard cannot run code, so it plays these recordings back through the same UI, labelled
"recorded run". Every event here came from a real run on this machine.

usage (dashboard running locally on 8765):  python dashboard/recordings/record_live.py [forge|replay|studio|all]
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8765"
OUT = Path(__file__).resolve().parents[1] / "web" / "public" / "recordings"


def post(path: str, body: dict) -> dict:
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def stream(job_id: str) -> list:
    events = []
    with urllib.request.urlopen(f"{BASE}/api/live/jobs/{job_id}/events", timeout=1800) as r:
        for raw in r:
            line = raw.decode("utf-8").rstrip("\n")
            if line.startswith("data: "):
                ev = json.loads(line[6:])
                events.append(ev)
                if ev.get("type") == "end":
                    break
    return events


def record(name: str, kind: str, body: dict) -> None:
    while json.loads(urllib.request.urlopen(BASE + "/api/live/status").read())["forge"]["busy"]:
        time.sleep(2)
    t0 = time.time()
    job = post(f"/api/live/{kind}", body)["job"]
    events = stream(job["id"])
    snap = json.loads(urllib.request.urlopen(f"{BASE}/api/live/jobs/{job['id']}").read())
    OUT.mkdir(parents=True, exist_ok=True)
    rec = {"name": name, "kind": kind, "request": body, "recorded_at": time.strftime("%Y-%m-%d %H:%M"),
           "job": snap.get("job", snap), "events": events}
    (OUT / f"{name}.json").write_text(json.dumps(rec, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    end = events[-1] if events else {}
    print(f"{name}: {len(events)} events, {time.time() - t0:.0f}s, end={end.get('state') or end.get('result', '')!s:.80}")


REPLAY_TASKS = [
    ("full", "synthetic-205744451e"),
]

if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("forge", "all"):
        record("forge", "forge", {"seed": 7, "n_tasks": 8, "generators": ["repo_feature", "synthetic", "spec"], "variants": 1})
    if what in ("replay", "all"):
        tasks = REPLAY_TASKS + [tuple(a.split("/", 1)) for a in sys.argv[2:]]
        for run_id, task_id in tasks:
            record(f"replay-{run_id}-{task_id}", "replay", {"run_id": run_id, "task_id": task_id})
    if what in ("studio", "all"):
        for gen in ["synthetic", "spec", "repo_feature", "repo_bug"]:
            record(f"studio-{gen}", "studio", {"generator": gen, "seed": 7, "n_bugs": 1, "variants": 1, "variators": []})
        byo = str(Path(__file__).resolve().parents[2] / "out" / "ext" / "toolz")
        record("studio-byo", "studio", {"generator": "repo_bug", "repo_path": byo, "seed": 7, "variants": 0, "variators": []})
