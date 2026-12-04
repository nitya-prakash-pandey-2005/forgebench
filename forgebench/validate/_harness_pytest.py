"""ForgeBench in-process pytest harness - runs INSIDE the sandbox (stdlib + pytest only).

    python .forgebench/harness.py .forgebench/job.json

Runs the task's hidden tests once per *variant* (the unmodified reference, a
mutant, a stubbed reference, a re-ordered stress rerun ...) inside ONE Python
process: write the variant's files, purge every workspace module from
``sys.modules``, call ``pytest.main`` with a collector plugin, restore the files.
Paying interpreter + pytest start-up once instead of once per variant makes
mutation testing ~10x cheaper (the idea behind mutant schemata / in-process
runners such as mutmut). An infinite loop is caught by a per-variant watchdog
that reports ``timeout`` and exits; the driver restarts the harness for the
remaining variants.

Output (stdout, one JSON object per line, compact so it survives output caps)::

    @@FBH-READY {"python": "...", "pytest": "..."}
    @@FBH {"id": "m001", "rc": 1, "n": 6, "nbad": 1, "bad": {"tests/t.py::test_a": "failed"},
           "sig": "<sha1 of all outcomes>", "dur": 0.03}
    @@FBH {"id": "m002", "timeout": true}
    @@FBH-END
"""
import contextlib
import hashlib
import importlib
import io
import json
import os
import random
import sys
import threading
import time

MARK = "@@FBH "


def _real(path):
    return os.path.normcase(os.path.realpath(path))


class Collector:
    """pytest plugin recording one outcome per node id (worst phase wins)."""

    RANK = {"passed": 0, "skipped": 1, "error": 2, "failed": 3}

    def __init__(self, order):
        self.order = order or "normal"
        self.outcomes = {}

    def _set(self, nid, outcome):
        prev = self.outcomes.get(nid)
        if prev is None or self.RANK[outcome] > self.RANK[prev]:
            self.outcomes[nid] = outcome

    def pytest_collection_modifyitems(self, session, config, items):
        if self.order == "reverse":
            items.reverse()
        elif self.order.startswith("shuffle"):
            seed = self.order.partition(":")[2] or "0"
            random.Random(seed).shuffle(items)

    def pytest_collectreport(self, report):
        if report.failed:
            self._set(report.nodeid or "<collection>", "error")

    def pytest_runtest_logreport(self, report):
        nid = report.nodeid
        if report.failed:
            self._set(nid, "failed" if report.when == "call" else "error")
        elif report.skipped:
            self._set(nid, "skipped")
        elif report.when == "call":
            self._set(nid, "passed")


def main():
    job_path = sys.argv[1]
    with open(job_path, "r", encoding="utf-8") as fh:
        job = json.load(fh)
    sys.dont_write_bytecode = True
    root = os.getcwd()
    script_dir = _real(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:] = [p for p in sys.path if not p or _real(p) != script_dir]
    sys.path.insert(0, root)
    out_fd = os.dup(1)
    lock = threading.Lock()

    def emit(obj, prefix=MARK):
        data = (prefix + json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        with lock:
            os.write(out_fd, data)

    import pytest  # noqa: E402 - after sys.path set-up

    emit({"python": sys.version.split()[0], "pytest": getattr(pytest, "__version__", "?")}, "@@FBH-READY ")
    root_real = _real(root)
    harness_real = _real(os.path.abspath(__file__))

    def purge():
        for name, mod in list(sys.modules.items()):
            if name == "__main__" or mod is None:
                continue
            locs = []
            f = getattr(mod, "__file__", None)
            if f:
                locs.append(f)
            try:
                locs.extend(list(getattr(mod, "__path__", []) or []))
            except Exception:
                pass
            for loc in locs:
                try:
                    p = _real(loc)
                except Exception:
                    continue
                if p != harness_real and (p == root_real or p.startswith(root_real + os.sep)):
                    del sys.modules[name]
                    break
        importlib.invalidate_caches()

    originals = {}

    def put(path, content):
        full = os.path.join(root, *path.split("/"))
        if path not in originals:
            try:
                with open(full, "rb") as fh:
                    originals[path] = fh.read()
            except OSError:
                originals[path] = None
        if content is None:
            try:
                os.remove(full)
            except OSError:
                pass
            return
        os.makedirs(os.path.dirname(full) or root, exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(content.encode("utf-8") if isinstance(content, str) else content)

    def restore():
        for path, data in list(originals.items()):
            full = os.path.join(root, *path.split("/"))
            if data is None:
                try:
                    os.remove(full)
                except OSError:
                    pass
            else:
                with open(full, "wb") as fh:
                    fh.write(data)

    base_args = list(job.get("pytest_args") or [])
    extra = ["-p", "no:cacheprovider", "-p", "no:faulthandler", "-q", "--rootdir=" + root]
    if job.get("exitfirst"):
        extra.append("-x")
    timeout_s = float(job.get("timeout_s") or 30.0)
    max_list = int(job.get("max_list") or 25)

    for variant in job.get("variants") or []:
        vid = variant.get("id")
        restore()
        for path, content in sorted((variant.get("files") or {}).items()):
            put(path, content)
        purge()
        collector = Collector(variant.get("order"))

        def on_timeout(vid=vid):
            emit({"id": vid, "timeout": True})
            os._exit(124)

        timer = threading.Timer(timeout_s, on_timeout)
        timer.daemon = True
        buf = io.StringIO()
        t0 = time.perf_counter()
        timer.start()
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                vx = ["-x"] if variant.get("exitfirst") and "-x" not in extra else []
                rc = int(pytest.main(base_args + extra + vx, plugins=[collector]))
        except BaseException as exc:  # noqa: BLE001 - a variant may raise SystemExit etc.
            rc = -1
            buf.write("\nharness: %s: %s" % (type(exc).__name__, exc))
        finally:
            timer.cancel()
        dur = time.perf_counter() - t0
        outcomes = collector.outcomes
        bad = {k: v for k, v in sorted(outcomes.items()) if v != "passed"}
        rec = {
            "id": vid, "rc": rc, "n": len(outcomes), "nbad": len(bad),
            "bad": dict(list(bad.items())[:max_list]),
            "sig": hashlib.sha1(json.dumps(sorted(outcomes.items())).encode("utf-8")).hexdigest()[:16],
            "dur": round(dur, 4),
        }
        if variant.get("want_outcomes"):
            # compact on purpose (sandbox stdout is capped): every non-passing test + pass count;
            # the driver rebuilds the full map from the known test ids and checks npass
            rec["bad"] = bad
            rec["npass"] = len(outcomes) - len(bad)
            rec["full"] = True
        if variant.get("want_tail") or rc not in (0, 1):
            rec["tail"] = buf.getvalue()[-600:]
        emit(rec)
    restore()
    emit({}, "@@FBH-END ")


if __name__ == "__main__":
    main()
