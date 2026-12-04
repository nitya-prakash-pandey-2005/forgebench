"""Benchmark-contamination screening with MinHash signatures of public benchmarks.

Question answered: could a model have memorised this task because it (nearly)
duplicates a public benchmark problem it was likely trained on?

Pipeline per task:
1. **Units.** Python code of the reference-overlaid workspace (non-test files), split
   into top-level functions / classes (+ methods of large classes) and whole small
   files; plus one "prompt unit" = task text + the main function. Larger code bases are
   compared unit by unit so a 2 kB benchmark function inside a 200 kB repo still shows up.
2. **Normalise.** Python ``tokenize``: comments and layout dropped; identifiers that are
   not keywords, builtins or attribute names are canonicalised by first occurrence
   (``v0, v1, ...``) so consistent renaming does not hide a copy; string literals and
   docstrings become lowercase word tokens.
3. **Shingle + sign.** Token 5-gram shingles -> 128-permutation MinHash (blake2b-64
   shingle hash, universal hashing mod 2^61-1, seed fixed) -> keep the low 16 bits of
   each minimum (b-bit minwise hashing, Li & Koenig 2010) for a compact corpus.
4. **Compare** against the bundled signatures of HumanEval (164, MIT) and MBPP
   (974, CC BY 4.0) on two channels:
   - ``full``  code + docstring / problem text (the reported **score**),
   - ``code``  code only (reported as ``code_similarity``: same solution, different text).
   Estimated Jaccard ``J = (m/128 - 2^-16) / (1 - 2^-16)`` (m = matching 16-bit lanes,
   computed for all lanes at once with a SWAR zero-lane count on Python ints).
   Containment of the benchmark item in the unit is reported too:
   ``C = J (|A| + |B|) / ((1 + J) |B|)``.

``score(task)`` = max over units and corpus items of the full-channel J (0..1);
``contaminated`` (a near-duplicate flag, never a proof either way) when ``score >= threshold``
or ``code_similarity >= threshold`` (default 0.8, docs/METRICS.md section 10).
Only signatures, ids, shingle counts and licence attribution are bundled
(``data/benchmark_signatures.json.gz``, rebuilt by ``build_signatures.py``); no
benchmark text or code ships with ForgeBench. JavaScript tasks are not screened (no JS
corpus is bundled) and say so in ``nearest()``.
"""
from __future__ import annotations

import ast
import base64
import builtins
import gzip
import hashlib
import io
import json
import keyword
import random
import re
import threading
import tokenize
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from forgebench.models import FileBlob, Task

from . import _compat

SCHEMA = "forgebench.contamination.signatures/v1"
NUM_PERM = 128
SEED = 20211107
BITS = 16
SHINGLE_K = 5
NORMALIZER = "py-canon-ids/1"
PRIME = (1 << 61) - 1
DATA_PATH = Path(__file__).resolve().parent / "data" / "benchmark_signatures.json.gz"
MIN_SHINGLES = 10
MAX_UNITS = 200

_LANE = (1 << BITS) - 1
_M_LOW = int.from_bytes(bytes.fromhex("7fff") * NUM_PERM, "big")
_M_HIGH = int.from_bytes(bytes.fromhex("8000") * NUM_PERM, "big")
_KEEP_NAMES = frozenset(keyword.kwlist) | frozenset(getattr(keyword, "softkwlist", [])) | frozenset(dir(builtins))
_WORD = re.compile(r"[a-z0-9]+")


# ------------------------------------------------------------------ MinHash

class MinHasher:
    """128-permutation MinHash with b-bit (16) lanes packed into one Python int."""

    def __init__(self, num_perm: int = NUM_PERM, seed: int = SEED, bits: int = BITS) -> None:
        rng = random.Random(seed)
        self.num_perm, self.bits = num_perm, bits
        self.a = [rng.randrange(1, PRIME) for _ in range(num_perm)]
        self.b = [rng.randrange(0, PRIME) for _ in range(num_perm)]

    @staticmethod
    def shingle_hash(shingle: str) -> int:
        return int.from_bytes(hashlib.blake2b(shingle.encode("utf-8"), digest_size=8).digest(), "big") % PRIME

    def signature(self, shingles: Iterable[str]) -> Optional[int]:
        xs = [self.shingle_hash(s) for s in set(shingles)]
        if not xs:
            return None
        mask = (1 << self.bits) - 1
        lanes = [min((a * x + b) % PRIME for x in xs) & mask for a, b in zip(self.a, self.b)]
        return int.from_bytes(b"".join(v.to_bytes(self.bits // 8, "big") for v in lanes), "big")


def estimate_jaccard(sig_a: int, sig_b: int, num_perm: int = NUM_PERM, bits: int = BITS) -> float:
    """Jaccard estimate from two packed b-bit signatures (bias-corrected for random lane collisions)."""
    x = sig_a ^ sig_b
    nonzero = (((x & _M_LOW) + _M_LOW) | x) & _M_HIGH        # high bit set in every lane that differs
    matches = num_perm - nonzero.bit_count()
    r = matches / num_perm
    c = 2.0 ** -bits
    return max(0.0, min(1.0, (r - c) / (1.0 - c)))


def containment(j: float, n_unit: int, n_item: int) -> float:
    """Estimated share of the benchmark item's shingles that also occur in the unit."""
    if n_item <= 0:
        return 0.0
    return max(0.0, min(1.0, j * (n_unit + n_item) / ((1.0 + j) * n_item)))


def pack_b64(sig: int) -> str:
    return base64.b64encode(sig.to_bytes(NUM_PERM * BITS // 8, "big")).decode("ascii")


def unpack_b64(text: str) -> int:
    return int.from_bytes(base64.b64decode(text), "big")


# ------------------------------------------------------------------ normalisation

def text_tokens(text: str) -> List[str]:
    return _WORD.findall((text or "").lower())


def _string_words(literal: str) -> List[str]:
    body = re.sub(r"^[rbuRBUfF]{0,3}('''|\"\"\"|'|\")", "", literal)
    body = re.sub(r"('''|\"\"\"|'|\")$", "", body)
    return text_tokens(body)


def _parse_quiet(code: str) -> ast.AST:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ast.parse(code)


def _docstring_starts(code: str) -> set:
    try:
        tree = _parse_quiet(code)
    except (SyntaxError, ValueError):
        return set()
    starts = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                starts.add((body[0].lineno, body[0].col_offset))
    return starts


def python_tokens(code: str, keep_docstrings: bool = True) -> List[str]:
    """Canonical token stream (see module docstring). Never raises."""
    docs = _docstring_starts(code)
    canon: Dict[str, str] = {}
    out: List[str] = []
    prev = ""
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(code).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        toks = []
        for m in re.finditer(r"[A-Za-z_]\w*|\d+(?:\.\d+)?|'[^'\n]*'|\"[^\"\n]*\"|[^\sA-Za-z_\d]", code):
            s = m.group(0)
            kind = tokenize.STRING if s[0] in "'\"" else (tokenize.NAME if (s[0].isalpha() or s[0] == "_")
                                                           else (tokenize.NUMBER if s[0].isdigit() else tokenize.OP))
            toks.append(tokenize.TokenInfo(kind, s, (0, 0), (0, 0), ""))
    skip = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING,
            tokenize.ENDMARKER}
    fstring_start = getattr(tokenize, "FSTRING_START", -1)
    fstring_mid = getattr(tokenize, "FSTRING_MIDDLE", -2)
    fstring_end = getattr(tokenize, "FSTRING_END", -3)
    for tok in toks:
        if tok.type in skip or tok.type in (fstring_start, fstring_end):
            continue
        if tok.type == tokenize.STRING:
            if tok.start in docs and not keep_docstrings:
                prev = ""
                continue
            out.extend(_string_words(tok.string) or ["<str>"])
        elif tok.type == fstring_mid:
            out.extend(text_tokens(tok.string))
        elif tok.type == tokenize.NAME:
            if tok.string in _KEEP_NAMES or prev == ".":
                out.append(tok.string)
            else:
                out.append(canon.setdefault(tok.string, f"v{len(canon)}"))
        elif tok.type == tokenize.NUMBER:
            out.append(tok.string.lower())
        else:
            out.append(tok.string)
        prev = tok.string
    return out


def shingles(tokens: Sequence[str], k: int = SHINGLE_K) -> List[str]:
    if not tokens:
        return []
    if len(tokens) < k:
        return ["\x1f".join(tokens)]
    return ["\x1f".join(tokens[i:i + k]) for i in range(len(tokens) - k + 1)]


def strip_imports(code: str) -> str:
    """Drop top-level import lines (they are boilerplate, not the problem)."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return "\n".join(l for l in code.split("\n") if not re.match(r"^(import |from \S+ import )", l))
    lines = code.split("\n")
    drop = set()
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            drop.update(range(node.lineno - 1, (node.end_lineno or node.lineno)))
    return "\n".join(l for i, l in enumerate(lines) if i not in drop)


def inject_after_def(tokens: List[str], extra: List[str]) -> List[str]:
    """Insert ``extra`` right after the first ``def ...(...):`` header (where a docstring sits)."""
    try:
        i = tokens.index("def")
    except ValueError:
        return extra + tokens
    depth = 0
    for j in range(i, len(tokens)):
        t = tokens[j]
        if t in "([{":
            depth += 1
        elif t in ")]}":
            depth -= 1
        elif t == ":" and depth == 0:
            return tokens[:j + 1] + extra + tokens[j + 1:]
    return extra + tokens


# ------------------------------------------------------------------ task units

@dataclass
class Unit:
    name: str
    path: str
    full: List[str]
    code: List[str]


def _segments(code: str) -> List[Tuple[str, str]]:
    """(name, source) for top-level defs/classes and methods of classes with > 3 methods."""
    try:
        tree = _parse_quiet(code)
    except (SyntaxError, ValueError):
        return []
    lines = code.split("\n")
    out = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        start = min([node.lineno] + [d.lineno for d in node.decorator_list])
        seg = "\n".join(lines[start - 1:node.end_lineno])
        out.append((node.name, seg))
        if isinstance(node, ast.ClassDef):
            methods = [m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
            if len(methods) > 3:
                for m in methods:
                    ms = min([m.lineno] + [d.lineno for d in m.decorator_list])
                    body = "\n".join(lines[ms - 1:m.end_lineno])
                    indent = len(body) - len(body.lstrip())
                    out.append((f"{node.name}.{m.name}",
                                "\n".join(l[indent:] if l[:indent].isspace() else l for l in body.split("\n"))))
    return out


def task_units(task: Task) -> List[Unit]:
    lang = getattr(task.language, "value", task.language)
    if lang != "python":
        return []
    files = _compat.overlay(task.workspace, task.reference_solution)
    changed = {b.path.replace("\\", "/") for b in task.reference_solution}
    srcs = [b for b in files if b.path.endswith(".py") and not _compat.is_test_path(b.path)]
    srcs.sort(key=lambda b: (b.path.replace("\\", "/") not in changed, b.path))
    units: List[Unit] = []
    main_seg: Optional[str] = None
    for blob in srcs:
        path = blob.path.replace("\\", "/")
        segs = _segments(blob.content)
        if main_seg is None and segs:
            main_seg = segs[0][1]
        for name, seg in segs:
            units.append(Unit(name, path, python_tokens(seg, True), python_tokens(seg, False)))
        body = strip_imports(blob.content)
        if len(segs) <= 3 and len(body) <= 6000:
            units.append(Unit("<file>", path, python_tokens(body, True), python_tokens(body, False)))
        if len(units) >= MAX_UNITS:
            break
    prompt_words = text_tokens(f"{task.title}\n{task.prompt}")
    if prompt_words:
        code = python_tokens(main_seg, False) if main_seg else []
        units.append(Unit("<prompt>", "", inject_after_def(code, prompt_words) if code else prompt_words, []))
    return units[:MAX_UNITS + 1]


# ------------------------------------------------------------------ corpus

class SignatureCorpus:
    def __init__(self, path: Path) -> None:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("schema") != SCHEMA:
            raise ValueError(f"{path}: unexpected schema {data.get('schema')!r}")
        p = data.get("params") or {}
        want = {"num_perm": NUM_PERM, "seed": SEED, "bits": BITS, "shingle_k": SHINGLE_K, "normalizer": NORMALIZER}
        bad = {k: p.get(k) for k, v in want.items() if p.get(k) != v}
        if bad:
            raise ValueError(f"{path}: built with different parameters {bad}; rebuild with build_signatures.py")
        self.path = path
        self.sources: List[Dict[str, Any]] = list(data.get("sources") or [])
        self.notice = data.get("notice", "")
        self.ids: List[str] = []
        self.src_idx: List[int] = []
        self.n_full: List[int] = []
        self.n_code: List[int] = []
        self.full: List[Optional[int]] = []
        self.code: List[Optional[int]] = []
        for e in data.get("entries") or []:
            self.ids.append(str(e["id"]))
            self.src_idx.append(int(e.get("src", 0)))
            self.n_full.append(int(e.get("n_full", 0)))
            self.n_code.append(int(e.get("n_code", 0)))
            self.full.append(unpack_b64(e["full"]) if e.get("full") else None)
            self.code.append(unpack_b64(e["code"]) if e.get("code") else None)

    def __len__(self) -> int:
        return len(self.ids)

    def source_of(self, i: int) -> Dict[str, Any]:
        k = self.src_idx[i]
        return self.sources[k] if 0 <= k < len(self.sources) else {}


_CORPUS_CACHE: Dict[str, SignatureCorpus] = {}
_CORPUS_LOCK = threading.Lock()


def load_corpus(path: Optional[Path] = None) -> SignatureCorpus:
    p = Path(path or DATA_PATH).resolve()
    with _CORPUS_LOCK:
        corpus = _CORPUS_CACHE.get(str(p))
        if corpus is None:
            corpus = SignatureCorpus(p)
            _CORPUS_CACHE[str(p)] = corpus
        return corpus


# ------------------------------------------------------------------ checker

class ContaminationChecker:
    """Scores tasks against bundled public-benchmark signatures (see module docstring)."""

    name = "minhash-benchmark-signatures"

    def __init__(self, threshold: float = 0.8, corpus_path: Optional[str] = None, min_shingles: int = MIN_SHINGLES,
                 **_ignored: Any) -> None:
        self.threshold = float(threshold)
        self.min_shingles = int(min_shingles)
        self.hasher = MinHasher()
        self.error: Optional[str] = None
        try:
            self.corpus: Optional[SignatureCorpus] = load_corpus(Path(corpus_path) if corpus_path else None)
        except (OSError, ValueError, KeyError) as exc:
            self.corpus = None
            self.error = f"signature corpus unavailable: {exc}"
        self._memo: Dict[str, Dict[str, Any]] = {}
        self._sig_memo: Dict[str, Tuple[Optional[int], int]] = {}
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.corpus is not None and len(self.corpus) > 0

    def _sig(self, tokens: List[str]) -> Tuple[Optional[int], int]:
        sh = shingles(tokens)
        key = hashlib.sha1("\x1e".join(sh).encode("utf-8")).hexdigest()
        with self._lock:
            hit = self._sig_memo.get(key)
        if hit is not None:
            return hit
        n = len(set(sh))
        sig = self.hasher.signature(sh) if n >= self.min_shingles else None
        with self._lock:
            if len(self._sig_memo) > 20000:
                self._sig_memo.clear()
            self._sig_memo[key] = (sig, n)
        return sig, n

    def check_units(self, units: Sequence[Unit], top: int = 3) -> Dict[str, Any]:
        corpus = self.corpus
        best_full: List[Tuple[float, int, int]] = []        # (J, corpus idx, unit idx)
        best_code = (0.0, -1, -1)
        sigs = [(self._sig(u.full), self._sig(u.code) if u.code else (None, 0)) for u in units]
        compared = 0
        for ui, ((fs, fn), (cs, cn)) in enumerate(sigs):
            if fs is None and cs is None:
                continue
            compared += 1
            for ci in range(len(corpus)):
                if fs is not None and corpus.full[ci] is not None:
                    j = estimate_jaccard(fs, corpus.full[ci])
                    if j > 0:
                        best_full.append((j, ci, ui))
                if cs is not None and corpus.code[ci] is not None:
                    j = estimate_jaccard(cs, corpus.code[ci])
                    if j > best_code[0]:
                        best_code = (j, ci, ui)
        best_full.sort(key=lambda r: (-r[0], r[1], r[2]))
        seen, ranked = set(), []
        for j, ci, ui in best_full:
            if ci in seen:
                continue
            seen.add(ci)
            ranked.append((j, ci, ui))
            if len(ranked) >= top:
                break
        out: Dict[str, Any] = {"units_compared": compared, "units_total": len(units)}
        if ranked:
            j, ci, ui = ranked[0]
            src = corpus.source_of(ci)
            n_unit = sigs[ui][0][1]
            out.update(score=round(j, 4), id=corpus.ids[ci], source=src.get("name"), license=src.get("license"),
                       unit=units[ui].name, path=units[ui].path, channel="full",
                       containment=round(containment(j, n_unit, corpus.n_full[ci]), 4))
        else:
            out.update(score=0.0, id=None, source=None, license=None, unit=None, path=None, channel="full",
                       containment=0.0)
        out["top"] = [{"id": corpus.ids[ci], "source": corpus.source_of(ci).get("name"), "score": round(j, 4),
                       "unit": units[ui].name} for j, ci, ui in ranked]
        jc, ci, ui = best_code
        out["code_similarity"] = round(jc, 4)
        out["code_match"] = ({"id": corpus.ids[ci], "source": corpus.source_of(ci).get("name"),
                              "unit": units[ui].name} if ci >= 0 else None)
        return out

    def nearest(self, task: Task) -> Dict[str, Any]:
        key = getattr(task, "task_id", "") or ""
        content_key = hashlib.sha1((key + "\x00" + task.prompt + "".join(
            b.path + b.content for b in list(task.workspace) + list(task.reference_solution))).encode("utf-8")).hexdigest()
        with self._lock:
            hit = self._memo.get(content_key)
        if hit is not None:
            return dict(hit)
        base: Dict[str, Any] = {"threshold": self.threshold, "method": f"minhash{NUM_PERM}-b{BITS} "
                                f"token-{SHINGLE_K}-gram {NORMALIZER}"}
        lang = getattr(task.language, "value", task.language)
        if not self.available:
            base.update(score=0.0, contaminated=False, id=None, error=self.error or "empty signature corpus")
        elif lang != "python":
            base.update(score=0.0, contaminated=False, id=None,
                        note=f"not screened: no {lang} benchmark signatures are bundled")
        else:
            res = self.check_units(task_units(task))
            base.update(res)
            # Flag on either channel: a renamed copy of a benchmark solution keeps code_similarity
            # near 1.0 even when renamed docstring words pull the full-channel score below tau.
            flags = [ch for ch, v in (("full", res["score"]), ("code", res.get("code_similarity") or 0.0))
                     if v >= self.threshold]
            base["contaminated"] = bool(flags)
            base["flag_channels"] = flags
            base["corpus"] = {"entries": len(self.corpus), "sources": [s.get("name") for s in self.corpus.sources]}
        with self._lock:
            if len(self._memo) > 5000:
                self._memo.clear()
            self._memo[content_key] = base
        return dict(base)

    def score(self, task: Task) -> float:
        return float(self.nearest(task).get("score") or 0.0)

    def check(self, task: Task) -> Dict[str, Any]:
        return self.nearest(task)

    def corpus_info(self) -> Dict[str, Any]:
        if not self.available:
            return {"available": False, "error": self.error}
        return {"available": True, "entries": len(self.corpus), "sources": self.corpus.sources,
                "notice": self.corpus.notice, "path": self.corpus.path.as_posix()}


def annotate(calibration: Any, nearest: Dict[str, Any]) -> None:
    """Store the nearest match in ``CalibrationResult.details['contamination_match']``."""
    details = getattr(calibration, "details", None)
    if details is None and isinstance(calibration, dict):
        details = calibration.setdefault("details", {})
    if details is None:
        return
    details["contamination_match"] = {k: nearest.get(k) for k in
                                      ("id", "source", "license", "score", "containment", "unit", "path",
                                       "code_similarity", "code_match", "contaminated", "flag_channels",
                                       "threshold", "note", "error")
                                      if k in nearest}


def signature_entry(full_tokens: List[str], code_tokens: List[str], hasher: Optional[MinHasher] = None
                    ) -> Dict[str, Any]:
    """Signature record for one corpus item (used by build_signatures.py)."""
    hasher = hasher or MinHasher()
    fs, cs = shingles(full_tokens), shingles(code_tokens)
    full_sig, code_sig = hasher.signature(fs), hasher.signature(cs)
    return {"n_full": len(set(fs)), "n_code": len(set(cs)),
            "full": pack_b64(full_sig) if full_sig is not None else None,
            "code": pack_b64(code_sig) if code_sig is not None else None}
