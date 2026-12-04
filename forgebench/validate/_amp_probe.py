"""ForgeBench differential probe - runs INSIDE the sandbox (stdlib only).

    python .forgebench/amp_probe.py .forgebench/amp_job.json

For every *variant* (the reference twice, then surviving mutants) the probe
writes the variant's files, purges workspace modules from ``sys.modules``, runs
the job's import ``setup`` and evaluates every candidate call. It prints one
compact JSON line per variant::

    @@AMP-REF {"id": "ref#2", "dur": 0.01, "usable": 41}      usable call count
    @@AMP {"id": "m001", "kills": [0, 5, 9], "dur": 0.01}     calls whose result differs
    @@AMP {"id": "m002", "timeout": true, "index": 4}          watchdog fired (process exits)
    @@AMP-VAL {"i": 5, "kind": "value", "repr": "True"}         mode "values": reference results
    @@AMP-END {}

A call is *usable* when the callee is a function defined in a workspace file,
the reference result is deterministic (identical in both reference runs) and
assertable: a value whose ``repr`` round-trips through ``ast.literal_eval``, or
an allow-listed builtin exception.
"""
import ast
import contextlib
import importlib
import inspect
import io
import json
import math
import os
import sys
import threading
import time

MARK = "@@AMP"
RAISES_OK = ("ValueError", "KeyError", "IndexError", "ZeroDivisionError", "OverflowError", "LookupError",
             "ArithmeticError", "UnicodeError", "UnicodeDecodeError", "UnicodeEncodeError")
MAX_REPR = 300


def emit(tag, obj):
    sys.__stdout__.write(tag + " " + json.dumps(obj, separators=(",", ":"), sort_keys=True) + "\n")
    sys.__stdout__.flush()


def _real(path):
    return os.path.normcase(os.path.realpath(path))


ROOT = _real(os.getcwd())
if os.getcwd() not in sys.path:
    sys.path.insert(0, os.getcwd())


def purge():
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None)
        if f and _real(f).startswith(ROOT + os.sep) and ".forgebench" not in f:
            del sys.modules[name]
    importlib.invalidate_caches()


def in_workspace(fn):
    code = getattr(fn, "__code__", None)
    if code is None:
        code = getattr(getattr(fn, "__func__", None), "__code__", None)
    return code is not None and _real(code.co_filename).startswith(ROOT + os.sep)


def assertable(value):
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    try:
        text = repr(value)
    except Exception:
        return None
    if len(text) > MAX_REPR:
        return None
    try:
        back = ast.literal_eval(text)
    except Exception:
        return None
    try:
        same = back == value and type(back) is type(value)
    except Exception:
        return None
    return text if same else None


class Outcome:
    __slots__ = ("kind", "value", "exc", "text")

    def __init__(self, kind, value=None, exc=None, text=None):
        self.kind, self.value, self.exc, self.text = kind, value, exc, text


def call_one(ns, callee, args):
    try:
        fn = eval(compile(callee, "<callee>", "eval"), ns)
    except BaseException:
        return Outcome("bad")
    if not callable(fn) or not in_workspace(fn):
        return Outcome("bad")
    try:
        argv = eval(compile("(lambda *a, **k: (a, k))(" + args + ")", "<args>", "eval"), {})
    except BaseException:
        return Outcome("bad")
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            value = fn(*argv[0], **argv[1])
    except (KeyboardInterrupt, SystemExit, GeneratorExit):
        return Outcome("bad")
    except BaseException as exc:  # noqa: BLE001 - mutants may raise anything
        return Outcome("raise", exc=type(exc))
    if inspect.isgenerator(value) or inspect.iscoroutine(value):
        return Outcome("bad")
    return Outcome("value", value=value, text=assertable(value))


def differs(ref, mut):
    """True when an assertion pinning ``ref`` fails on ``mut``."""
    if ref.kind == "value":
        if mut.kind != "value":
            return True
        try:
            if ref.value is None or isinstance(ref.value, bool):
                return mut.value is not ref.value
            return not bool(mut.value == ref.value)
        except Exception:
            return True
    if ref.kind == "raise":
        return not (mut.kind == "raise" and issubclass(mut.exc, ref.exc))
    return False


def usable(ref):
    if ref.kind == "value":
        return ref.text is not None
    if ref.kind == "raise":
        return ref.exc.__module__ == "builtins" and ref.exc.__name__ in RAISES_OK
    return False


def same(a, b):
    if a.kind != b.kind:
        return False
    if a.kind == "value":
        return a.text is not None and a.text == b.text
    if a.kind == "raise":
        return a.exc is b.exc
    return True


def main():
    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        job = json.load(fh)
    calls = job["calls"]
    setup = job.get("setup", "")
    budget = float(job.get("variant_budget_s", 3.0))
    max_list = int(job.get("max_list", 40))
    originals = {}
    for v in job["variants"]:
        for p in v.get("files", {}):
            if p not in originals:
                originals[p] = open(p, "r", encoding="utf-8").read() if os.path.exists(p) else None
    state = {"index": -1}
    ref_runs = []
    usable_idx = None
    for v in job["variants"]:
        vid = v["id"]
        for p, content in originals.items():
            if p not in v.get("files", {}) and content is not None:
                with open(p, "w", encoding="utf-8", newline="") as fh:
                    fh.write(content)
        for p, content in v.get("files", {}).items():
            with open(p, "w", encoding="utf-8", newline="") as fh:
                fh.write(content)
        purge()
        state["index"] = -1
        done = threading.Event()

        def watchdog(vid=vid, done=done):
            if not done.wait(budget):
                emit(MARK, {"id": vid, "timeout": True, "index": state["index"]})
                emit(MARK + "-END", {"aborted": True})
                os._exit(3)

        threading.Thread(target=watchdog, daemon=True).start()
        t0 = time.perf_counter()
        ns = {"__name__": "forgebench_amp_probe"}
        sink = io.StringIO()
        try:
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                exec(compile(setup, "<setup>", "exec"), ns)
            ok_setup = True
        except BaseException:
            ok_setup = False
        outs = []
        for i, (callee, args) in enumerate(calls):
            state["index"] = i
            outs.append(call_one(ns, callee, args) if ok_setup else Outcome("bad"))
        done.set()
        dur = round(time.perf_counter() - t0, 4)
        if v.get("reference"):
            ref_runs.append(outs)
            if len(ref_runs) == 2:
                a, b = ref_runs
                usable_idx = [i for i in range(len(calls)) if usable(a[i]) and same(a[i], b[i])]
                emit(MARK + "-REF", {"id": vid, "dur": dur, "usable": len(usable_idx)})
                if job.get("mode") == "values":
                    for i in job.get("want", []):
                        if i in usable_idx:
                            o = a[i]
                            emit(MARK + "-VAL", {"i": i, "kind": o.kind,
                                                 "repr": o.text if o.kind == "value" else o.exc.__name__})
            continue
        if usable_idx is None:
            continue
        ref = ref_runs[0]
        kills = [i for i in usable_idx if differs(ref[i], outs[i])]
        emit(MARK, {"id": vid, "kills": kills[:max_list], "nkills": len(kills), "dur": dur})
    for p, content in originals.items():
        if content is not None:
            with open(p, "w", encoding="utf-8", newline="") as fh:
                fh.write(content)
    emit(MARK + "-END", {})


if __name__ == "__main__":
    main()
