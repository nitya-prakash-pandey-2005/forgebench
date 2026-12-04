"""Execution oracle for variators (owner F5).

Variators that change behaviour (bug swaps, domain shifts, Python->JS ports) must *know* the right answer, so
they execute code. Everything runs in a throw-away temp directory, in a child process with a hard timeout
(process tree killed on expiry), a scrubbed environment (``PYTHONHASHSEED=0``, no user site) and, inside the
Python driver, a per-probe *step budget* (``sys.settrace`` line counter) so an injected infinite loop costs one
probe, not the whole run. Nothing here is a security sandbox; it only runs code the factory generated itself
from bundled seeds. The proof gate (F4 ``Validator``) re-validates every variant afterwards.

API
---
- :func:`eval_exprs`   evaluate expressions against a set of files -> ``[{ok, repr, literal, type, truthy}|{ok: False, exc}]``
- :func:`mini_tests`   pytest-compatible mini test runner (plain functions, Test classes, parametrize, simple
                       fixtures incl. conftest + ``tmp_path``) -> ``{test_id: True/False/None}``; ~10x faster than pytest
- :func:`pytest_tests` real pytest (``-rA``) per-test outcomes
- :func:`node_tests`   ``node --test --test-reporter=tap`` per-test outcomes
- :func:`verify`       reference passes all tests and the original fails at least one (+ FAIL_TO_PASS / PASS_TO_PASS)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ._common import is_js, is_py, is_test_path, norm_path

IS_WINDOWS = os.name == "nt"
SENTINEL = "@@FORGEBENCH-ORACLE@@"
DEFAULT_STEP_BUDGET = 3_000_000
_NODE_LOCK = threading.Lock()
_NODE_PATH: Dict[str, Optional[str]] = {}


@dataclass
class ProcResult:
    rc: int
    stdout: str
    stderr: str
    timed_out: bool
    duration_s: float


# --------------------------------------------------------------------------- sandbox process


def _safe_rel(path: str) -> Optional[str]:
    p = norm_path(path)
    if not p or p.startswith("/") or re.match(r"^[A-Za-z]:", p) or ".." in p.split("/"):
        return None
    return p


def _write_files(root: str, files: Mapping[str, str]) -> bool:
    for path, content in files.items():
        rel = _safe_rel(path)
        if rel is None:
            return False
        dest = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(dest) or root, exist_ok=True)
        with open(dest, "w", encoding="utf-8", newline="") as fh:
            fh.write(content if content is not None else "")
    return True


def _env(home: str) -> Dict[str, str]:
    env: Dict[str, str] = {}
    keep = ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE", "OS", "LANG", "LC_ALL", "LC_CTYPE")
    for k in keep:
        v = os.environ.get(k)
        if v:
            env[k] = v
    env["PATH"] = os.environ.get("PATH", os.defpath)
    tmp = os.path.join(home, "tmp")
    os.makedirs(tmp, exist_ok=True)
    env.update({
        "HOME": home, "USERPROFILE": home, "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp,
        "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTEST_ADDOPTS": "-p no:cacheprovider",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "NO_COLOR": "1", "NODE_NO_WARNINGS": "1", "TZ": "UTC",
        "FORGEBENCH_ORACLE": "variation",
    })
    return env


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            import signal
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run_in_sandbox(cmd: Sequence[str], files: Mapping[str, str], timeout_s: float,
                   aux_files: Optional[Mapping[str, str]] = None) -> Optional[ProcResult]:
    """Write ``files`` to ``<tmp>/ws`` (+ ``aux_files`` to ``<tmp>/_fb``), run ``cmd`` in ``ws``.

    ``{AUX}`` in ``cmd`` is replaced with the aux directory. Returns None if the files cannot be written.
    """
    base = tempfile.mkdtemp(prefix="fb_var_")
    ws, home, aux = (os.path.join(base, d) for d in ("ws", "home", "_fb"))
    for d in (ws, home, aux):
        os.makedirs(d, exist_ok=True)
    start = time.perf_counter()
    proc: Optional[subprocess.Popen] = None
    try:
        if not _write_files(ws, files) or not _write_files(aux, aux_files or {}):
            return None
        argv = [str(c).replace("{AUX}", aux).replace("{WS}", ws) for c in cmd]
        kw: Dict[str, Any] = {}
        if IS_WINDOWS:
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kw["start_new_session"] = True
        try:
            proc = subprocess.Popen(argv, cwd=ws, env=_env(home), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, **kw)
        except OSError as exc:
            return ProcResult(127, "", f"cannot start {argv[0]!r}: {exc}", False, time.perf_counter() - start)
        timed_out = False
        try:
            out_b, err_b = proc.communicate(timeout=max(0.5, float(timeout_s)))
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(proc)
            try:
                out_b, err_b = proc.communicate(timeout=10)
            except (subprocess.TimeoutExpired, ValueError):
                out_b, err_b = b"", b""
        out = (out_b or b"").decode("utf-8", errors="replace")
        err = (err_b or b"").decode("utf-8", errors="replace")
        return ProcResult(proc.returncode if proc.returncode is not None else -9, out, err, timed_out,
                          time.perf_counter() - start)
    finally:
        if proc is not None and proc.poll() is None:
            _kill_tree(proc)
        for i in range(5):
            shutil.rmtree(base, ignore_errors=True)
            if not os.path.exists(base):
                break
            time.sleep(0.05 * (i + 1))


def _payload(stdout: str) -> Optional[Any]:
    idx = stdout.rfind(SENTINEL)
    if idx < 0:
        return None
    line = stdout[idx + len(SENTINEL):].strip().splitlines()
    if not line:
        return None
    try:
        return json.loads(line[0])
    except json.JSONDecodeError:
        return None


# --------------------------------------------------------------------------- python driver

_DRIVER = r'''
import ast, contextlib, importlib, importlib.util, inspect, io, itertools, json, os, sys, tempfile, time, traceback
JOB = json.load(open(sys.argv[1], encoding="utf-8"))
ROOT = os.getcwd()
sys.path.insert(0, ROOT)
SENT = JOB["sentinel"]
STEPS = int(JOB.get("steps", 3000000))
SECS = float(JOB.get("secs", 10.0))

class _Budget(BaseException):
    pass

def limited(fn):
    count = [0]
    deadline = time.perf_counter() + SECS
    def local(frame, event, arg):
        if event == "line":
            count[0] += 1
            if count[0] > STEPS or ((count[0] & 1023) == 0 and time.perf_counter() > deadline):
                raise _Budget()
        return local
    def glob(frame, event, arg):
        return local
    sys.settrace(glob)
    try:
        return fn()
    finally:
        sys.settrace(None)

def literal(v):
    try:
        r = repr(v)
        back = ast.literal_eval(r)
        return back == v and type(back) is type(v)
    except Exception:
        return False

def describe(v):
    try:
        r = repr(v)
    except Exception as e:
        r = "<unrepresentable %s>" % type(e).__name__
    try:
        t = bool(v)
    except Exception:
        t = None
    return {"ok": True, "repr": r[:4000], "literal": literal(v) if len(r) <= 4000 else False,
            "type": type(v).__name__, "truthy": t}

def emit(obj):
    sys.stdout.write("\n" + SENT + json.dumps(obj) + "\n")
    sys.stdout.flush()

def run_eval():
    ns = {"__name__": "__fb_probe__"}
    err = None
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink):
        try:
            for code in JOB.get("setup", []):
                limited(lambda: exec(compile(code, "<setup>", "exec"), ns))
        except _Budget:
            err = "Timeout: setup exceeded step budget"
        except BaseException as e:
            err = "%s: %s" % (type(e).__name__, e)
        out = []
        for expr in JOB.get("exprs", []):
            if err:
                out.append({"ok": False, "exc": "SetupError", "msg": err[:300]})
                continue
            try:
                code = compile(expr, "<probe>", "eval")
                v = limited(lambda: eval(code, ns))
                out.append(describe(v))
            except _Budget:
                out.append({"ok": False, "exc": "Timeout", "msg": "step budget exceeded"})
            except BaseException as e:
                out.append({"ok": False, "exc": type(e).__name__, "msg": str(e)[:300]})
    emit({"results": out})

# ------------------------------------------------------------------ mini test runner
BUILTIN_FIXTURES = {"tmp_path"}

def fixture_info(obj):
    marker = getattr(obj, "_fixture_function_marker", None) or getattr(obj, "_pytestfixturefunction", None)
    if marker is None:
        return None
    fn = getattr(obj, "_fixture_function", None)
    if fn is None:
        getter = getattr(obj, "_get_wrapped_function", None)
        fn = getter() if callable(getter) else obj
    name = getattr(marker, "name", None) or getattr(fn, "__name__", None)
    return {"name": name, "fn": fn, "autouse": bool(getattr(marker, "autouse", False)),
            "params": getattr(marker, "params", None)}

def collect_fixtures(mod, table):
    for key, obj in list(vars(mod).items()):
        info = fixture_info(obj)
        if info and info["name"]:
            table[info["name"]] = info

class Unresolvable(Exception):
    pass

def resolve(name, table, cache, finalizers, depth=0):
    if name in cache:
        return cache[name]
    if depth > 8:
        raise Unresolvable(name)
    if name == "tmp_path":
        import pathlib
        cache[name] = pathlib.Path(tempfile.mkdtemp(prefix="fbmini_"))
        return cache[name]
    info = table.get(name)
    if info is None or info["params"]:
        raise Unresolvable(name)
    fn = info["fn"]
    kwargs = {}
    for p in inspect.signature(fn).parameters:
        if p == "request":
            raise Unresolvable("request")
        kwargs[p] = resolve(p, table, cache, finalizers, depth + 1)
    if inspect.isgeneratorfunction(fn):
        gen = fn(**kwargs)
        value = next(gen)
        finalizers.append(gen)
    else:
        value = fn(**kwargs)
    cache[name] = value
    return value

def param_sets(func):
    marks = list(getattr(func, "pytestmark", []) or [])
    for m in marks:
        if m.name in ("skip", "xfail", "usefixtures"):
            return None, m.name
        if m.name == "skipif":
            cond = m.args[0] if m.args else m.kwargs.get("condition")
            if not isinstance(cond, bool) or cond:
                return None, "skipif"
    combos = [({}, "")]
    for m in reversed([m for m in marks if m.name == "parametrize"]):
        names = m.args[0] if m.args else m.kwargs.get("argnames")
        values = m.args[1] if len(m.args) > 1 else m.kwargs.get("argvalues")
        if isinstance(names, str):
            names = [n.strip() for n in names.split(",") if n.strip()]
        names = list(names)
        new = []
        for i, val in enumerate(values):
            if hasattr(val, "values") and hasattr(val, "marks"):
                if any(getattr(mk, "name", "") in ("skip", "xfail") for mk in (val.marks or ())):
                    return None, "param-mark"
                val = val.values
            if len(names) == 1:
                val = (val,)
            for base, ident in combos:
                d = dict(base)
                d.update(zip(names, val))
                new.append((d, (ident + "-" if ident else "") + str(i)))
        combos = new
    return combos, None

def run_one(func, kwargs, table, autouse, bound_self=None):
    cache, finals = {}, []
    try:
        for name in autouse:
            resolve(name, table, cache, finals)
        call_kwargs = dict(kwargs)
        for p in inspect.signature(func).parameters:
            if p in call_kwargs or (bound_self is not None and p == "self"):
                continue
            call_kwargs[p] = resolve(p, table, cache, finals)
    except Unresolvable as e:
        return None, "unresolvable fixture %s" % e
    except _Budget:
        return False, "fixture timeout"
    except BaseException as e:
        return False, "fixture error %s: %s" % (type(e).__name__, e)
    try:
        if bound_self is not None:
            limited(lambda: func(bound_self, **call_kwargs))
        else:
            limited(lambda: func(**call_kwargs))
        outcome, msg = True, ""
    except _Budget:
        outcome, msg = False, "timeout (step budget)"
    except BaseException as e:
        tname = type(e).__name__
        if tname in ("Skipped", "XFailed"):
            outcome, msg = None, tname
        else:
            outcome, msg = False, "%s: %s" % (tname, str(e)[:200])
    for gen in finals:
        try:
            next(gen)
        except StopIteration:
            pass
        except BaseException:
            pass
    return outcome, msg

def import_test_file(rel):
    path = os.path.join(ROOT, *rel.split("/"))
    d = os.path.dirname(path)
    base = d
    while os.path.isfile(os.path.join(base, "__init__.py")) and os.path.dirname(base) != base:
        base = os.path.dirname(base)
    if base not in sys.path:
        sys.path.insert(0, base)
    relmod = os.path.relpath(path, base)[:-3].replace(os.sep, ".")
    if relmod in sys.modules:
        spec = importlib.util.spec_from_file_location("_fbmini_%d" % len(sys.modules), path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    return importlib.import_module(relmod)

def conftests_for(rel):
    parts = rel.split("/")[:-1]
    out = []
    for i in range(len(parts) + 1):
        c = "/".join(parts[:i] + ["conftest.py"])
        if os.path.isfile(os.path.join(ROOT, *c.split("/"))):
            out.append(c)
    return out

def run_tests():
    results = {}
    sink = io.StringIO()
    conf_cache = {}
    with contextlib.redirect_stdout(sink):
        for rel in JOB.get("test_files", []):
            table = {}
            try:
                for c in conftests_for(rel):
                    if c not in conf_cache:
                        conf_cache[c] = import_test_file(c)
                    collect_fixtures(conf_cache[c], table)
                mod = limited(lambda: import_test_file(rel))
            except BaseException as e:
                results[rel + "::<collect>"] = [False, "collection error %s: %s" % (type(e).__name__, str(e)[:200])]
                continue
            collect_fixtures(mod, table)
            autouse = sorted(n for n, i in table.items() if i["autouse"])
            for name, obj in list(vars(mod).items()):
                if name.startswith("test") and inspect.isfunction(obj) and getattr(obj, "__module__", None) == mod.__name__:
                    targets = [(name, obj, None)]
                elif name.startswith("Test") and inspect.isclass(obj) and getattr(obj, "__module__", None) == mod.__name__:
                    if "__init__" in vars(obj):
                        results[rel + "::" + name] = [None, "class with __init__"]
                        continue
                    targets = []
                    for mname, meth in list(vars(obj).items()):
                        if mname.startswith("test") and inspect.isfunction(meth):
                            targets.append((name + "::" + mname, meth, obj))
                else:
                    continue
                for tid, func, cls in targets:
                    combos, skip = param_sets(func)
                    if combos is None:
                        results[rel + "::" + tid] = [None, "skipped (%s)" % skip]
                        continue
                    for kwargs, ident in combos:
                        full = rel + "::" + tid + ("[" + ident + "]" if ident else "")
                        inst = None
                        if cls is not None:
                            try:
                                inst = cls()
                                if hasattr(inst, "setup_method"):
                                    inst.setup_method(func)
                            except BaseException as e:
                                results[full] = [False, "setup error %s" % type(e).__name__]
                                continue
                        outcome, msg = run_one(func, kwargs, table, autouse, inst)
                        if inst is not None and hasattr(inst, "teardown_method"):
                            try:
                                inst.teardown_method(func)
                            except BaseException:
                                pass
                        results[full] = [outcome, msg]
    emit({"results": results})

try:
    if JOB["mode"] == "eval":
        run_eval()
    else:
        run_tests()
except BaseException as e:
    emit({"fatal": "%s: %s" % (type(e).__name__, str(e)[:300])})
'''


def _run_driver(files: Mapping[str, str], job: Dict[str, Any], timeout_s: float) -> Optional[Dict[str, Any]]:
    job = dict(job, sentinel=SENTINEL)
    aux = {"driver.py": _DRIVER, "job.json": json.dumps(job)}
    res = run_in_sandbox([sys.executable, "-s", "{AUX}/driver.py", "{AUX}/job.json"], files, timeout_s, aux)
    if res is None or res.timed_out:
        return None
    data = _payload(res.stdout)
    if not isinstance(data, dict) or "fatal" in data:
        return None
    return data


def eval_exprs(files: Mapping[str, str], setup: Sequence[str], exprs: Sequence[str], *, timeout_s: float = 30.0,
               step_budget: int = DEFAULT_STEP_BUDGET, probe_secs: float = 5.0) -> Optional[List[Dict[str, Any]]]:
    """Evaluate ``exprs`` (after running ``setup`` code) with ``files`` importable. None on total failure."""
    if not exprs:
        return []
    data = _run_driver(files, {"mode": "eval", "setup": list(setup), "exprs": list(exprs), "steps": step_budget,
                               "secs": probe_secs}, timeout_s)
    if data is None:
        return None
    out = data.get("results")
    return out if isinstance(out, list) and len(out) == len(exprs) else None


def mini_tests(files: Mapping[str, str], test_files: Sequence[str], *, timeout_s: float = 30.0,
               step_budget: int = DEFAULT_STEP_BUDGET, test_secs: float = 8.0) -> Optional[Dict[str, Optional[bool]]]:
    """Per-test outcomes from the mini runner (True pass, False fail, None unknown). None on total failure."""
    data = _run_driver(files, {"mode": "tests", "test_files": [norm_path(p) for p in test_files],
                               "steps": step_budget, "secs": test_secs}, timeout_s)
    if data is None or not isinstance(data.get("results"), dict):
        return None
    return {k: (v[0] if isinstance(v, list) and v else None) for k, v in data["results"].items()}


_PYTEST_LINE = re.compile(r"^(PASSED|FAILED|ERROR|XFAIL|XPASS|SKIPPED)\s+(\S+)", re.M)


def pytest_tests(files: Mapping[str, str], *, timeout_s: float = 90.0) -> Optional[Dict[str, Optional[bool]]]:
    """Real pytest per-test outcomes (``-rA`` summary). None when pytest could not run at all."""
    cmd = [sys.executable, "-s", "-m", "pytest", "-q", "-rA", "--no-header", "-p", "no:cacheprovider",
           "-o", "console_output_style=classic", "-W", "ignore::DeprecationWarning"]
    res = run_in_sandbox(cmd, files, timeout_s)
    if res is None or res.timed_out:
        return None
    out: Dict[str, Optional[bool]] = {}
    for word, tid in _PYTEST_LINE.findall(res.stdout):
        if word == "PASSED":
            out[tid] = True
        elif word in ("FAILED", "ERROR", "XPASS"):
            out[tid] = False
        else:
            out[tid] = None
    if not out:
        if res.rc in (0, 5):  # 5 = no tests collected
            return {}
        return {"<pytest>": False}
    return out


def node_path() -> Optional[str]:
    with _NODE_LOCK:
        if "node" not in _NODE_PATH:
            _NODE_PATH["node"] = shutil.which("node")
        return _NODE_PATH["node"]


_TAP_LINE = re.compile(r"^(\s*)(not ok|ok)\s+\d+\s*-\s*(.*?)(\s+#\s*(SKIP|TODO)\b.*)?$")


def node_tests(files: Mapping[str, str], *, timeout_s: float = 90.0) -> Optional[Dict[str, Optional[bool]]]:
    """``node --test`` per-test outcomes parsed from TAP. None if node is unavailable or crashed."""
    node = node_path()
    if not node:
        return None
    res = run_in_sandbox([node, "--test", "--test-reporter=tap"], files, timeout_s)
    if res is None or res.timed_out:
        return None
    out: Dict[str, Optional[bool]] = {}
    for line in res.stdout.splitlines():
        m = _TAP_LINE.match(line)
        if not m:
            continue
        name = m.group(3).strip()
        if re.search(r"\.[cm]?js$", name) or name.startswith("/") or re.match(r"^[A-Za-z]:\\", name):
            continue  # file-level wrapper entry
        if m.group(5):
            out[name] = None
        else:
            out[name] = m.group(2) == "ok"
    if not out:
        return {"<node>": False} if res.rc != 0 else {}
    return out


# --------------------------------------------------------------------------- verdicts


@dataclass
class Verdict:
    """Outcome of running the hidden tests against the reference and the untouched workspace."""

    method: str
    reference: Dict[str, Optional[bool]] = field(default_factory=dict)
    original: Dict[str, Optional[bool]] = field(default_factory=dict)
    error: str = ""

    @property
    def ref_passes(self) -> bool:
        vals = list(self.reference.values())
        return bool(vals) and all(v is True for v in vals)

    @property
    def orig_fails(self) -> bool:
        return any(v is False for v in self.original.values())

    @property
    def ok(self) -> bool:
        return self.ref_passes and self.orig_fails

    @property
    def fail_to_pass(self) -> List[str]:
        return sorted(t for t, v in self.reference.items() if v is True and self.original.get(t) is False)

    @property
    def pass_to_pass(self) -> List[str]:
        return sorted(t for t, v in self.reference.items() if v is True and self.original.get(t) is True)

    @property
    def unknown(self) -> int:
        return sum(1 for v in list(self.reference.values()) + list(self.original.values()) if v is None)

    def summary(self) -> Dict[str, Any]:
        return {"method": self.method, "reference_passes": self.ref_passes, "original_fails": self.orig_fails,
                "tests": len(self.reference), "fail_to_pass": len(self.fail_to_pass), "error": self.error}


def _parallel2(fa, fb):
    box: Dict[str, Any] = {}

    def run(key, fn):
        try:
            box[key] = fn()
        except Exception as exc:  # noqa: BLE001
            box[key] = None
            box[key + "_err"] = exc

    t = threading.Thread(target=run, args=("b", fb), daemon=True)
    t.start()
    run("a", fa)
    t.join()
    return box.get("a"), box.get("b")


def verify(solved: Mapping[str, str], original: Mapping[str, str], tests: Mapping[str, str], language: str = "python",
           *, prefer: str = "mini", timeout_s: float = 90.0) -> Verdict:
    """Run hidden ``tests`` against ``solved`` (workspace+reference) and ``original`` (workspace) files."""
    ref_files = dict(solved)
    ref_files.update(tests)
    orig_files = dict(original)
    orig_files.update(tests)
    if language == "javascript":
        a, b = _parallel2(lambda: node_tests(ref_files, timeout_s=timeout_s),
                          lambda: node_tests(orig_files, timeout_s=timeout_s))
        if a is None or b is None:
            return Verdict("node", error="node unavailable or crashed")
        return Verdict("node", a, b)
    test_files = sorted(p for p in tests if is_py(p) and _collectable(p))
    test_files += sorted(p for p in original if is_py(p) and _collectable(p) and p not in tests)
    if prefer == "mini" and test_files:
        a, b = _parallel2(lambda: mini_tests(ref_files, test_files, timeout_s=timeout_s),
                          lambda: mini_tests(orig_files, test_files, timeout_s=timeout_s))
        if a is not None and b is not None and a and not any(v is None for v in a.values()) \
                and not any(v is None for v in b.values()):
            return Verdict("mini", a, b)
    a, b = _parallel2(lambda: pytest_tests(ref_files, timeout_s=timeout_s),
                      lambda: pytest_tests(orig_files, timeout_s=timeout_s))
    if a is None or b is None:
        return Verdict("pytest", a or {}, b or {}, error="pytest timed out or could not run")
    return Verdict("pytest", a, b)


def _collectable(path: str) -> bool:
    base = norm_path(path).rsplit("/", 1)[-1]
    return is_test_path(path) and (base.startswith("test_") or base.endswith("_test.py"))


def verify_task_files(files, language: str = "python", **kw) -> Verdict:
    """Convenience: ``verify`` on a :class:`~forgebench.variation._common.TaskFiles`."""
    return verify(files.solved(), files.workspace, files.tests, language, **kw)


__all__ = ["ProcResult", "run_in_sandbox", "eval_exprs", "mini_tests", "pytest_tests", "node_tests", "node_path",
           "Verdict", "verify", "verify_task_files", "is_js"]
