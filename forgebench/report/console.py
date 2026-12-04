"""Terminal rendering for the ForgeBench CLI (stdlib only).

* :class:`Style` - ANSI colour with Windows VT-mode enabling (``ctypes``),
  ``NO_COLOR`` / ``FORCE_COLOR`` support, and a Unicode / ASCII symbol set chosen
  from the stream encoding.
* :class:`LiveRenderer` - consumes :class:`forgebench.pipeline.Pipeline` events and
  draws one animated line per stage (spinner, progress bar, counts, timing),
  leaving a one-line verdict per stage when it finishes.
* :func:`certificate_box` - the boxed "dataset certificate" printed after a run.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, TextIO, Tuple

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CODES = {
    "bold": "1", "dim": "2", "italic": "3", "underline": "4",
    "red": "31", "green": "32", "yellow": "33", "blue": "34", "magenta": "35", "cyan": "36", "white": "37",
    "gray": "90", "bred": "91", "bgreen": "92", "byellow": "93", "bblue": "94", "bmagenta": "95", "bcyan": "96",
}

UNICODE_SYMBOLS = {
    "ok": "✔", "fail": "✘", "warn": "!", "skip": "○", "arrow": "▸", "dot": "·", "bullet": "●",
    "spinner": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏", "full": "█", "empty": "░", "logo": "◆",
    "tl": "╭", "tr": "╮", "bl": "╰", "br": "╯", "h": "─", "v": "│", "ellipsis": "…", "to": "→",
}
ASCII_SYMBOLS = {
    "ok": "+", "fail": "x", "warn": "!", "skip": "o", "arrow": ">", "dot": "-", "bullet": "*",
    "spinner": "|/-\\", "full": "#", "empty": ".", "logo": "*",
    "tl": "+", "tr": "+", "bl": "+", "br": "+", "h": "-", "v": "|", "ellipsis": "...", "to": "->",
}


def visible_len(text: str) -> int:
    return len(ANSI_RE.sub("", text))


def _enable_windows_vt(stream: TextIO) -> bool:
    """Turn on ENABLE_VIRTUAL_TERMINAL_PROCESSING for the console behind ``stream``."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetStdHandle.restype = wintypes.HANDLE
        handle = kernel32.GetStdHandle(-12 if stream is sys.stderr else -11)
        mode = wintypes.DWORD()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        if mode.value & 0x0004:
            return True
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:  # noqa: BLE001 - never fail the CLI over colours
        return False


class Style:
    """Colour + symbol policy for one output stream."""

    def __init__(self, stream: Optional[TextIO] = None, color: Optional[bool] = None,
                 unicode: Optional[bool] = None) -> None:
        self.stream = stream or sys.stdout
        try:  # never crash on a character the console cannot encode
            self.stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError, OSError):
            pass
        self.isatty = bool(getattr(self.stream, "isatty", lambda: False)())
        if color is None:
            if os.environ.get("NO_COLOR"):
                color = False
            elif os.environ.get("FORCE_COLOR") or os.environ.get("CLICOLOR_FORCE"):
                color = True
            else:
                color = self.isatty and os.environ.get("TERM") != "dumb"
        if color and self.isatty:
            color = _enable_windows_vt(self.stream) or os.environ.get("WT_SESSION") is not None
        self.color = bool(color)
        self.live = self.isatty and self.color  # \r redraws need a real terminal with VT support
        if unicode is None:
            enc = (getattr(self.stream, "encoding", "") or "").lower().replace("-", "")
            unicode = "utf" in enc and not os.environ.get("FORGEBENCH_ASCII")
        self.unicode = bool(unicode)
        self.sym = UNICODE_SYMBOLS if self.unicode else ASCII_SYMBOLS

    def __call__(self, text: Any, *styles: str) -> str:
        text = str(text)
        if not self.color or not styles:
            return text
        codes = ";".join(_CODES[s] for s in styles if s in _CODES)
        return f"\x1b[{codes}m{text}\x1b[0m" if codes else text

    def width(self, default: int = 100) -> int:
        try:
            return max(40, shutil.get_terminal_size((default, 24)).columns)
        except Exception:  # noqa: BLE001
            return default

    def ok(self, good: bool) -> str:
        return self(self.sym["ok"], "bgreen", "bold") if good else self(self.sym["fail"], "bred", "bold")

    def bar(self, done: int, total: int, width: int = 22) -> str:
        if total <= 0:
            return self(self.sym["empty"] * width, "gray")
        n = max(0, min(width, int(round(width * done / total))))
        return self(self.sym["full"] * n, "bcyan") + self(self.sym["empty"] * (width - n), "gray")

    def write(self, text: str = "", end: str = "\n") -> None:
        try:
            self.stream.write(text + end)
            self.stream.flush()
        except (OSError, ValueError):
            pass


def pct(x: Any, nd: int = 0) -> str:
    return "n/a" if not isinstance(x, (int, float)) else f"{x * 100:.{nd}f}%"


def num(x: Any, nd: int = 2) -> str:
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, int):
        return str(x)
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return "n/a" if x is None else str(x)


def secs(x: Any) -> str:
    return f"{x:.1f}s" if isinstance(x, (int, float)) else "-"


# ---------------------------------------------------------------- live stages

STAGE_LABELS = {
    "generate": "generate", "validate": "proof gate", "amplify": "amplify", "vary": "vary",
    "validate_variants": "re-validate", "calibrate": "calibrate", "analyse": "analyse", "export": "export",
}


def _join(st: Style, parts: Iterable[str]) -> str:
    return f" {st(st.sym['dot'], 'gray')} ".join(p for p in parts if p)


def stage_summary(st: Style, stage: str, stats: Mapping[str, Any]) -> str:
    """One-line verdict for a finished stage, built from its stats dict."""
    b = lambda x: st(x, "bold")  # noqa: E731
    if stats.get("crashed"):
        return st(f"crashed: {stats['crashed']}", "bred")
    if stage == "generate":
        per = stats.get("per_generator") or {}
        return _join(st, [f"{b(stats.get('kept', 0))} base tasks"] + [f"{k} {v}" for k, v in per.items() if v])
    if stage in ("validate", "validate_variants"):
        n, v = stats.get("input", 0), stats.get("valid", 0)
        parts = [f"{b(v)}/{n} valid"]
        if stats.get("fail_to_pass_tests"):
            parts.append(f"F2P {stats['fail_to_pass_tests']}")
        if stats.get("pass_to_pass_tests"):
            parts.append(f"P2P {stats['pass_to_pass_tests']}")
        if stats.get("mean_mutation_score") is not None:
            parts.append(f"mutation {num(stats['mean_mutation_score'])}")
        reasons = stats.get("rejection_reasons") or {}
        if reasons:
            top = next(iter(reasons))
            parts.append(st(f"rejected: {top}" + (f" +{len(reasons) - 1}" if len(reasons) > 1 else ""), "gray"))
        return _join(st, parts)
    if stage == "amplify":
        if stats.get("skipped") and not stats.get("candidates"):
            return st(f"skipped ({stats['skipped']})", "gray")
        recs = [r for r in stats.get("records") or [] if r.get("status") == "hardened"]
        gains = ", ".join(f"{num(r.get('before'))}{st.sym['to']}{num(r.get('after'))}" for r in recs[:3])
        parts = [f"{b(stats.get('hardened', 0))}/{stats.get('candidates', 0)} weak suites hardened"]
        if gains:
            parts.append(gains)
        if stats.get("skipped"):
            parts.append(st(str(stats["skipped"]), "gray"))
        return _join(st, parts)
    if stage == "vary":
        if stats.get("skipped"):
            return st(f"skipped ({stats['skipped']})", "gray")
        tiers = stats.get("by_tier") or {}
        return _join(st, [f"{b(stats.get('variants', 0))} variants of {stats.get('input', 0)} parents"]
                     + [f"{k} {v}" for k, v in tiers.items()])
    if stage == "calibrate":
        solvers = stats.get("solvers") or {}
        parts = [f"{b(stats.get('calibrated', 0))} calibrated"]
        for name, s in solvers.items():
            parts.append(f"{name} {s.get('passed', 0)}/{s.get('attempts', 0)}")
        if stats.get("contaminated"):
            parts.append(st(f"{stats['contaminated']} contaminated", "byellow"))
        if stats.get("control_violations"):
            parts.append(st(f"{stats['control_violations']} control violations rejected", "byellow"))
        return _join(st, parts)
    if stage == "analyse":
        status = stats.get("status") or {}
        labels = {"irt": "IRT", "memorization": "memorisation", "report_card": "report card", "diversity": "diversity"}
        parts = []
        for k, v in status.items():
            mark = st.ok(True) if v == "ok" else (st(st.sym["skip"], "gray") if v in ("skipped", "unavailable")
                                                   else st.ok(False))
            parts.append(f"{labels.get(k, k)} {mark}")
        return _join(st, parts) or st("nothing to analyse", "gray")
    if stage == "export":
        return _join(st, [f"{b(stats.get('tasks', 0))} tasks", "tasks.jsonl", "swebench_format.jsonl",
                          "datacard.md", "EVIDENCE.md"])
    return ""


class LiveRenderer:
    """Pipeline event listener that draws the stage list."""

    def __init__(self, style: Style, verbose: bool = False) -> None:
        self.st = style
        self.verbose = verbose
        self.current: Optional[str] = None
        self.t0 = time.perf_counter()
        self.stage_t0 = self.t0
        self.frame = 0
        self.progress: Dict[str, Any] = {}
        self.last_draw = 0.0
        self.label_w = 12

    def __call__(self, event: Mapping[str, Any]) -> None:
        kind = event.get("type")
        if kind == "stage_start":
            self.current = str(event.get("stage"))
            self.stage_t0 = time.perf_counter()
            self.progress = {}
            self._draw(force=True)
        elif kind == "progress":
            self.progress = dict(event)
            self._draw()
        elif kind == "stage_end":
            self._finish(str(event.get("stage")), str(event.get("status")), event.get("stats") or {},
                         event.get("duration_s"))
            self.current = None

    def _label(self, stage: str) -> str:
        return STAGE_LABELS.get(stage, stage).ljust(self.label_w)

    def _draw(self, force: bool = False) -> None:
        if not self.st.live or self.verbose or self.current is None:
            return
        now = time.perf_counter()
        if not force and now - self.last_draw < 0.08:
            return
        self.last_draw = now
        self.frame += 1
        spin = self.st.sym["spinner"][self.frame % len(self.st.sym["spinner"])]
        p = self.progress
        done, total = int(p.get("done") or 0), int(p.get("total") or 0)
        parts = [f"  {self.st(spin, 'bcyan')} {self.st(self._label(self.current), 'bold')}"]
        if total:
            parts.append(self.st.bar(done, total))
            parts.append(f"{done}/{total}")
            if p.get("ok") is not None and self.current not in ("generate", "analyse"):
                parts.append(self.st(f"ok {p.get('ok')}", "gray"))
        if p.get("detail"):
            parts.append(self.st(str(p["detail"]), "gray"))
        parts.append(self.st(secs(now - self.stage_t0), "gray"))
        line = " ".join(parts)
        width = self.st.width()
        if visible_len(line) > width - 1:
            line = ANSI_RE.sub("", line)[: width - 2]
        self.st.write("\r\x1b[2K" + line, end="")

    def _finish(self, stage: str, status: str, stats: Mapping[str, Any], duration: Any) -> None:
        st = self.st
        if st.live and not self.verbose:
            st.write("\r\x1b[2K", end="")
        if status == "ok":
            mark = st.ok(True)
        elif status == "skipped":
            mark = st(st.sym["skip"], "gray")
        else:
            mark = st.ok(False)
        text = stage_summary(st, stage, stats)
        dur = st(secs(duration).rjust(6), "gray")
        line = f"  {mark} {st(self._label(stage), 'bold')} {text}"
        width = st.width()
        pad = width - visible_len(line) - visible_len(dur) - 2
        if pad < 1:
            plain = ANSI_RE.sub("", line)
            line = plain[: max(10, width - visible_len(dur) - 4)] + st.sym["ellipsis"]
            pad = 1
        st.write(line + " " * pad + dur)


# ---------------------------------------------------------------- certificate

def _box(st: Style, title: str, rows: Sequence[Tuple[str, str]], width: int) -> str:
    sym = st.sym
    inner = width - 2
    key_w = max([visible_len(k) for k, _ in rows] + [10]) + 2
    out = []
    t = f" {title} "
    left = (inner - visible_len(t)) // 2
    out.append(st(sym["tl"] + sym["h"] * left, "cyan") + st(t, "bold", "bcyan")
               + st(sym["h"] * (inner - left - visible_len(t)) + sym["tr"], "cyan"))
    for key, value in rows:
        if key == "" and value == "":
            out.append(st(sym["v"], "cyan") + " " * inner + st(sym["v"], "cyan"))
            continue
        body = f"  {st(key.ljust(key_w), 'gray')}{value}"
        if visible_len(body) > inner - 1:
            plain = ANSI_RE.sub("", body)
            body = plain[: inner - 2] + sym["ellipsis"]
        out.append(st(sym["v"], "cyan") + body + " " * (inner - visible_len(body)) + st(sym["v"], "cyan"))
    out.append(st(sym["bl"] + sym["h"] * inner + sym["br"], "cyan"))
    return "\n".join(out)


def certificate_rows(st: Style, summary: Mapping[str, Any], manifest: Mapping[str, Any],
                     run_dir: str) -> List[Tuple[str, str]]:
    b = lambda x: st(x, "bold")  # noqa: E731
    dot = f" {st(st.sym['dot'], 'gray')} "
    tot = summary.get("totals") or {}
    fam = summary.get("families") or {}
    val = summary.get("validation") or {}
    ctl = summary.get("controls") or {}
    tests = summary.get("tests") or {}
    reqs = summary.get("requirements") or {}
    mut = summary.get("mutation") or {}
    amp = summary.get("amplification") or {}
    counts = summary.get("counts") or {}
    cont = summary.get("contamination") or {}
    det = summary.get("determinism") or manifest.get("determinism") or {}
    div = summary.get("diversity") or {}
    cc = manifest.get("component_counts") or {}
    run = summary.get("run") or {}
    rows: List[Tuple[str, str]] = []
    tiers = fam.get("variants_by_tier") or {}
    rows.append(("Tasks exported", f"{b(tot.get('exported', tot.get('tasks', 0)))}  ({tot.get('base_tasks', 0)} base + "
                 f"{tot.get('variants', 0)} variants{dot}{fam.get('families', 0)} families{dot}{len(tiers)} tiers)"))
    rej = (summary.get("rejected") or {}).get("total", 0)
    rows.append(("Proof gate", f"{b(val.get('valid', 0))}/{val.get('checked', 0)} candidates valid{dot}"
                 f"{val.get('flaky', 0)} flaky{dot}{rej} rejected"))
    null, ref = ctl.get("null") or {}, ctl.get("reference") or {}
    if null.get("attempts") or ref.get("attempts"):
        rows.append(("Controls", f"null {null.get('passed', 0)}/{null.get('attempts', 0)} pass "
                     f"{st.ok(null.get('passed', 1) == 0)}   reference {ref.get('passed', 0)}/{ref.get('attempts', 0)} pass "
                     f"{st.ok(bool(ref.get('attempts')) and ref.get('passed') == ref.get('attempts'))}"))
    hidden = [f"F2P {b(tests.get('fail_to_pass', 0))}", f"P2P {tests.get('pass_to_pass', 0)}"]
    if reqs.get("acceptance_criteria"):
        hidden.append(f"ACs mapped {reqs.get('criteria_with_tests', 0)}/{reqs.get('acceptance_criteria')} "
                      f"({pct(reqs.get('coverage'))})")
    rows.append(("Hidden tests", dot.join(hidden)))
    strength = f"mutation {b(num(mut.get('mean')))} mean{dot}{pct(mut.get('share_ge_0_8'))} >= 0.8"
    if amp.get("hardened"):
        strength += f"{dot}{amp['hardened']} suites hardened (+{amp.get('tests_added', 0)} tests)"
    rows.append(("Test strength", strength))
    diff = counts.get("difficulty") or {}
    if diff:
        rows.append(("Difficulty", dot.join(f"{k} {v}" for k, v in diff.items())))
    solvers = summary.get("solvers") or {}
    graded = [(n, s) for n, s in solvers.items() if not s.get("control")]
    if graded:
        rows.append(("Solvers", dot.join(f"{n} {s.get('passed', 0)}/{s.get('attempts', 0)}" for n, s in graded)))
    irt = summary.get("irt") or {}
    if isinstance(irt, Mapping) and irt.get("tasks_scored"):
        d = irt.get("difficulty") or {}
        rows.append(("IRT difficulty", f"{num(d.get('min'))} .. {num(d.get('max'))} (Rasch, "
                     f"{'converged' if irt.get('converged') else 'not converged'})"))
    if div:
        near = div.get("near_dup_rate", div.get("near_duplicate_rate"))
        dist = (summary.get("families") or {}).get("mean_variant_distance")
        parts = []
        if isinstance(near, (int, float)):
            parts.append(f"near-dup {pct(near, 1)}")
        if isinstance(dist, (int, float)):
            parts.append(f"variant distance {num(dist)}")
        for key in ("mean_pairwise_distance", "mean_distance", "diversity_score"):
            if isinstance(div.get(key), (int, float)):
                parts.append(f"{key.replace('_', ' ')} {num(div[key])}")
                break
        if parts:
            rows.append(("Diversity", dot.join(parts)))
    rows.append(("Contamination", f"{cont.get('flagged', 0)} flagged (max similarity {num(cont.get('max_score'))})"))
    sha = str(det.get("tasks_sha256") or "")
    rows.append(("Determinism", f"seed {det.get('seed', run.get('seed'))}{dot}tasks.jsonl sha256 "
                 f"{b(sha[:12] + st.sym['ellipsis'] + sha[-6:]) if sha else 'n/a'}"))
    comp = f"{b(cc.get('real', 0))} real{dot}{cc.get('fallback', 0)} fallback{dot}{cc.get('unavailable', 0)} unavailable"
    rows.append(("Components", comp))
    rows.append(("Output", f"{run_dir}  ({secs(manifest.get('duration_s'))})"))
    return rows


def certificate_box(st: Style, summary: Mapping[str, Any], manifest: Mapping[str, Any], run_dir: str) -> str:
    width = min(st.width() - 2, 96)
    run = summary.get("run") or {}
    title = f"DATASET CERTIFICATE {st.sym['dot']} profile {run.get('profile') or 'custom'} {st.sym['dot']} seed {run.get('seed')}"
    return _box(st, title, certificate_rows(st, summary, manifest, run_dir), width)


def simple_table(st: Style, head: Sequence[str], rows: Sequence[Sequence[Any]], indent: int = 2) -> str:
    cols = len(head)
    data = [[str(c) for c in r] for r in rows]
    widths = [max([visible_len(head[i])] + [visible_len(r[i]) for r in data if i < len(r)]) for i in range(cols)]
    pad = " " * indent
    lines = [pad + "  ".join(st(h.ljust(widths[i]), "bold") for i, h in enumerate(head))]
    lines.append(pad + "  ".join(st(st.sym["h"] * widths[i], "gray") for i in range(cols)))
    for r in data:
        cells = []
        for i in range(cols):
            c = r[i] if i < len(r) else ""
            cells.append(c + " " * (widths[i] - visible_len(c)))
        lines.append(pad + "  ".join(cells))
    return "\n".join(lines)


__all__ = ["Style", "LiveRenderer", "certificate_box", "certificate_rows", "stage_summary", "simple_table",
           "visible_len", "pct", "num", "secs", "STAGE_LABELS"]
