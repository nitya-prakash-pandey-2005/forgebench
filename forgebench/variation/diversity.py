"""Diversity and distance metrics for ForgeBench task sets (owner F5). Standard library only.

Used by the variation engine (``metadata.variation.distance`` of every variant), by F7's ``summary.json`` /
EVIDENCE.md and by F8's dashboard. Every formula is documented in ``docs/status/F5.md`` (for METRICS.md).

Public API (SPEC section 6)::

    shingles(text, k=5) -> Set[int]                 hashed token k-grams
    minhash(shingle_set, num_perm=128, seed=0)      -> MinHashSignature (tuple of 128 ints)
    jaccard(a, b) -> float                          exact for sets, estimated for two MinHash signatures
    task_distance(a, b) -> float                    0 (identical) .. 1 (unrelated), weighted components
    diversity_report(tasks) -> dict                 lexical diversity, coverage entropy, near-dup rate, ...

Extra helpers: ``tokenize``, ``ast_features``, ``structure_profile``, ``ast_distance``, ``distance_breakdown``,
``normalized_entropy``, ``near_duplicates``, ``lsh_candidates``, ``weighted_jaccard``.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import math
import random
import re
import statistics
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

__all__ = [
    "tokenize", "shingles", "MinHashSignature", "minhash", "jaccard", "weighted_jaccard", "ast_features",
    "structure_profile", "ast_distance", "task_texts", "distance_breakdown", "task_distance", "normalized_entropy",
    "lsh_candidates", "near_duplicates", "diversity_report", "DISTANCE_WEIGHTS",
]

_TOKEN_RE = re.compile(
    r"[A-Za-z_$][A-Za-z0-9_$]*|\d+(?:\.\d+)?|===|!==|==|!=|<=|>=|=>|\*\*|//|&&|\|\||->|[^\sA-Za-z0-9_$]")
_MERSENNE_61 = (1 << 61) - 1
_MAX_HASH = (1 << 61) - 1

# Weights of the components of task_distance (sum to 1).
DISTANCE_WEIGHTS: Dict[str, float] = {"prompt": 0.20, "code": 0.25, "patch": 0.20, "tests": 0.15, "ast": 0.20}

# --------------------------------------------------------------------------- shingles / minhash


def tokenize(text: str) -> List[str]:
    """Code-aware tokens: identifiers, numbers, multi-char operators, single punctuation."""
    return _TOKEN_RE.findall(text or "")


def _h64(s: str) -> int:
    return int.from_bytes(hashlib.blake2b(s.encode("utf-8"), digest_size=8).digest(), "big")


def shingles(text: str, k: int = 5) -> Set[int]:
    """Set of 64-bit hashes of token ``k``-grams (a text shorter than ``k`` tokens is one shingle)."""
    toks = tokenize(text)
    if not toks:
        return set()
    if len(toks) <= k:
        return {_h64("\x00".join(toks))}
    return {_h64("\x00".join(toks[i:i + k])) for i in range(len(toks) - k + 1)}


class MinHashSignature(tuple):
    """A MinHash signature (tuple of ints) - ``jaccard`` estimates similarity for two of these."""

    __slots__ = ()


_PERM_CACHE: Dict[Tuple[int, int], Tuple[Tuple[int, ...], Tuple[int, ...]]] = {}


def _perms(num_perm: int, seed: int) -> Tuple[Tuple[int, ...], Tuple[int, ...]]:
    key = (num_perm, seed)
    if key not in _PERM_CACHE:
        rng = random.Random(f"forgebench-minhash:{seed}")
        a = tuple(rng.randrange(1, _MERSENNE_61) for _ in range(num_perm))
        b = tuple(rng.randrange(0, _MERSENNE_61) for _ in range(num_perm))
        _PERM_CACHE[key] = (a, b)
    return _PERM_CACHE[key]


def minhash(shingle_set: Iterable[int], num_perm: int = 128, seed: int = 0) -> MinHashSignature:
    """Classic MinHash: ``h_i(x) = (a_i * x + b_i) mod (2^61 - 1)``, keep the minimum per permutation.

    ``a_i, b_i`` are drawn from ``random.Random("forgebench-minhash:<seed>")`` so signatures are reproducible.
    An empty set gets the all-``2^61-1`` signature.
    """
    xs = [x % _MERSENNE_61 for x in shingle_set]
    if not xs:
        return MinHashSignature((_MAX_HASH,) * num_perm)
    a, b = _perms(num_perm, seed)
    p = _MERSENNE_61
    return MinHashSignature(min([(ai * x + bi) % p for x in xs]) for ai, bi in zip(a, b))


def jaccard(a: Any, b: Any) -> float:
    """Exact Jaccard ``|A & B| / |A | B|`` for sets; for two MinHash signatures the fraction of equal slots.

    Two empty sets are identical (1.0).
    """
    if isinstance(a, MinHashSignature) and isinstance(b, MinHashSignature):
        if len(a) != len(b) or not a:
            raise ValueError("MinHash signatures must have the same non-zero length")
        if all(x == _MAX_HASH for x in a) and all(x == _MAX_HASH for x in b):
            return 1.0
        return sum(1 for x, y in zip(a, b) if x == y) / len(a)
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return 1.0
    return len(sa & sb) / len(sa | sb)


def weighted_jaccard(a: Mapping[str, float], b: Mapping[str, float]) -> float:
    """``sum_k min(a_k, b_k) / sum_k max(a_k, b_k)`` (1.0 for two empty histograms)."""
    keys = set(a) | set(b)
    if not keys:
        return 1.0
    num = sum(min(a.get(k, 0), b.get(k, 0)) for k in keys)
    den = sum(max(a.get(k, 0), b.get(k, 0)) for k in keys)
    return num / den if den else 1.0


# --------------------------------------------------------------------------- structure


def ast_features(source: str) -> Counter:
    """Identifier-free structural histogram of Python code: node types + parent>child type bigrams."""
    try:
        tree = ast.parse(source or "")
    except (SyntaxError, ValueError):
        return Counter()
    feats: Counter = Counter()
    skip = (ast.Load, ast.Store, ast.Del, ast.expr_context)
    for parent in ast.walk(tree):
        pname = _node_label(parent)
        if isinstance(parent, skip):
            continue
        feats["T:" + pname] += 1
        for child in ast.iter_child_nodes(parent):
            if isinstance(child, skip):
                continue
            feats["P:" + pname + ">" + _node_label(child)] += 1
    return feats


def _node_label(node: ast.AST) -> str:
    name = type(node).__name__
    if isinstance(node, ast.Constant):
        v = node.value
        kind = "str" if isinstance(v, str) else "num" if isinstance(v, (int, float, complex)) and not isinstance(v, bool) \
            else type(v).__name__
        return f"Constant:{kind}"
    if isinstance(node, ast.BinOp):
        return f"BinOp:{type(node.op).__name__}"
    if isinstance(node, ast.BoolOp):
        return f"BoolOp:{type(node.op).__name__}"
    if isinstance(node, ast.Compare):
        return "Compare:" + ",".join(type(o).__name__ for o in node.ops)
    if isinstance(node, ast.UnaryOp):
        return f"UnaryOp:{type(node.op).__name__}"
    if isinstance(node, ast.AugAssign):
        return f"AugAssign:{type(node.op).__name__}"
    return name


_PY_PROFILE = {
    "FunctionDef": "FunctionDef", "AsyncFunctionDef": "FunctionDef", "Lambda": "Lambda", "Return": "Return",
    "If": "If", "IfExp": "If", "For": "For", "While": "While", "Break": "Break", "Continue": "Continue",
    "Raise": "Raise", "Try": "Try", "Call": "Call", "Assign": "Assign", "AnnAssign": "Assign",
    "Subscript": "Subscript", "Attribute": "Attribute", "List": "List", "Tuple": "List", "Dict": "Dict",
    "ListComp": "Loop", "GeneratorExp": "Loop", "SetComp": "Loop", "DictComp": "Loop", "ClassDef": "ClassDef",
}
_CMP = {"Lt": "<", "LtE": "<=", "Gt": ">", "GtE": ">=", "Eq": "==", "NotEq": "!=", "In": "in", "NotIn": "in",
        "Is": "==", "IsNot": "!="}
_BIN = {"Add": "+", "Sub": "-", "Mult": "*", "Div": "/", "FloorDiv": "/", "Mod": "%", "Pow": "**"}


def _py_profile(source: str) -> Counter:
    try:
        tree = ast.parse(source or "")
    except (SyntaxError, ValueError):
        return Counter()
    prof: Counter = Counter()
    for node in ast.walk(tree):
        name = type(node).__name__
        if name in _PY_PROFILE:
            prof[_PY_PROFILE[name]] += 1
        if isinstance(node, ast.Compare):
            for op in node.ops:
                prof["cmp" + _CMP.get(type(op).__name__, "?")] += 1
        elif isinstance(node, (ast.BinOp, ast.AugAssign)):
            prof["op" + _BIN.get(type(node.op).__name__, "?")] += 1
            if isinstance(node, ast.AugAssign):
                prof["Assign"] += 1
        elif isinstance(node, ast.BoolOp):
            prof["and" if isinstance(node.op, ast.And) else "or"] += len(node.values) - 1
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            prof["not"] += 1
        elif isinstance(node, ast.Constant):
            prof["num" if isinstance(node.value, (int, float)) and not isinstance(node.value, bool) else "lit"] += 1
    return prof


_JS_KW = {"function": "FunctionDef", "return": "Return", "if": "If", "for": "For", "while": "While",
          "break": "Break", "continue": "Continue", "throw": "Raise", "try": "Try", "class": "ClassDef"}
_JS_OPS = {"<": "cmp<", "<=": "cmp<=", ">": "cmp>", ">=": "cmp>=", "===": "cmp==", "==": "cmp==", "!==": "cmp!=",
           "!=": "cmp!=", "+": "op+", "-": "op-", "*": "op*", "/": "op/", "%": "op%", "**": "op**", "&&": "and",
           "||": "or", "!": "not", "=>": "Lambda", "?": "If"}


def _js_profile(source: str) -> Counter:
    src = re.sub(r"//[^\n]*|/\*.*?\*/", " ", source or "", flags=re.S)
    src = re.sub(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`", " \"s\" ", src, flags=re.S)
    toks = tokenize(src)
    prof: Counter = Counter()
    for i, tok in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        prev = toks[i - 1] if i else ""
        if tok in _JS_KW:
            prof[_JS_KW[tok]] += 1
        elif tok in _JS_OPS:
            prof[_JS_OPS[tok]] += 1
        elif tok in ("=", "+=", "-=", "*=", "/="):
            prof["Assign"] += 1
        elif tok == "." and nxt and re.match(r"[A-Za-z_$]", nxt):
            prof["Attribute"] += 1
        elif tok == "[":
            prof["Subscript" if prev and (re.match(r"[\w$)\]]", prev[-1])) else "List"] += 1
        elif tok == "{" and prev in ("=", "(", ",", ":", "return"):
            prof["Dict"] += 1
        elif re.match(r"\d", tok):
            prof["num"] += 1
        elif tok == '"':
            prof["lit"] += 1
        elif re.match(r"[A-Za-z_$]", tok) and nxt == "(" and tok not in _JS_KW and prev != "function":
            prof["Call"] += 1
        elif tok in ("true", "false", "null", "undefined"):
            prof["lit"] += 1
    return prof


def structure_profile(source: str, language: str = "python") -> Counter:
    """Language-neutral control-flow / operator profile (comparable across Python and JavaScript)."""
    return _js_profile(source) if language == "javascript" else _py_profile(source)


def ast_distance(src_a: str, src_b: str, lang_a: str = "python", lang_b: str = "python") -> float:
    """1 - weighted Jaccard of structural histograms.

    Python vs Python: identifier-free AST node-type + parent>child bigram histograms (``ast_features``).
    Any pair involving JavaScript: the language-neutral ``structure_profile``.
    """
    if lang_a == lang_b == "python":
        fa, fb = ast_features(src_a), ast_features(src_b)
        if fa or fb:
            return 1.0 - weighted_jaccard(fa, fb)
    pa, pb = structure_profile(src_a, lang_a), structure_profile(src_b, lang_b)
    return 1.0 - weighted_jaccard(pa, pb)


# --------------------------------------------------------------------------- task texts / distance


def _lang(task: Any) -> str:
    return getattr(getattr(task, "language", None), "value", str(getattr(task, "language", "python")))


def _is_test(path: str) -> bool:
    from ._common import is_test_path
    return is_test_path(path)


def _files(blobs: Iterable[Any]) -> Dict[str, str]:
    from ._common import norm_path
    return {norm_path(b.path): b.content for b in blobs}


def task_texts(task: Any) -> Dict[str, str]:
    """The text views compared by :func:`distance_breakdown`.

    ``prompt``: title + prompt. ``code``: visible non-test workspace files. ``solved``: workspace overlaid with the
    reference (non-test files). ``patch``: unified diff workspace -> reference. ``tests``: hidden test files.
    """
    ws = _files(task.workspace)
    ref = _files(task.reference_solution)
    solved = dict(ws)
    solved.update(ref)
    code = "\n".join(c for p, c in sorted(ws.items()) if not _is_test(p))
    solved_code = "\n".join(c for p, c in sorted(solved.items()) if not _is_test(p))
    patch_lines: List[str] = []
    for p in sorted(ref):
        if ws.get(p) == ref[p]:
            continue
        for line in difflib.unified_diff((ws.get(p) or "").splitlines(), ref[p].splitlines(), lineterm="", n=0):
            if line.startswith(("+++", "---", "@@")):
                continue
            patch_lines.append(line)
    tests = "\n".join(c for _, c in sorted(_files(task.tests.files).items()))
    return {"prompt": f"{task.title}\n{task.prompt}", "code": code, "solved": solved_code,
            "patch": "\n".join(patch_lines), "tests": tests}


def _lexical_distance(a: str, b: str, k: int) -> float:
    return 1.0 - jaccard(shingles(a, k), shingles(b, k))


def distance_breakdown(a: Any, b: Any) -> Dict[str, float]:
    """Per-component distances in [0, 1] (see ``DISTANCE_WEIGHTS``) plus the weighted ``total``.

    prompt = 1 - J(word 3-gram shingles); code, tests = 1 - J(token 5-grams); patch = 1 - J(token 3-grams of the
    +/- diff lines); ast = :func:`ast_distance` of the solved source.
    """
    ta, tb = task_texts(a), task_texts(b)
    comp = {
        "prompt": _lexical_distance(ta["prompt"], tb["prompt"], 3),
        "code": _lexical_distance(ta["code"], tb["code"], 5),
        "patch": _lexical_distance(ta["patch"], tb["patch"], 3),
        "tests": _lexical_distance(ta["tests"], tb["tests"], 5),
        "ast": ast_distance(ta["solved"], tb["solved"], _lang(a), _lang(b)),
    }
    comp = {k: round(max(0.0, min(1.0, v)), 4) for k, v in comp.items()}
    comp["total"] = round(sum(DISTANCE_WEIGHTS[k] * comp[k] for k in DISTANCE_WEIGHTS), 4)
    return comp


def task_distance(a: Any, b: Any) -> float:
    """Weighted distance between two tasks, 0 = identical content, 1 = nothing in common."""
    return distance_breakdown(a, b)["total"]


# --------------------------------------------------------------------------- entropy / near dups


def normalized_entropy(labels: Iterable[Any]) -> float:
    """Shannon entropy of the label distribution divided by ``log(K)`` (K = distinct labels); 0 if K <= 1."""
    counts = Counter(labels)
    n = sum(counts.values())
    k = len(counts)
    if n == 0 or k <= 1:
        return 0.0
    h = -sum((c / n) * math.log(c / n) for c in counts.values())
    return round(h / math.log(k), 6)


def lsh_candidates(signatures: Sequence[MinHashSignature], bands: int = 32) -> Set[Tuple[int, int]]:
    """Index pairs that share at least one LSH band (rows = len(signature) / bands)."""
    if not signatures:
        return set()
    n_perm = len(signatures[0])
    if n_perm % bands:
        raise ValueError("bands must divide the signature length")
    rows = n_perm // bands
    out: Set[Tuple[int, int]] = set()
    for band in range(bands):
        buckets: Dict[Tuple[int, ...], List[int]] = defaultdict(list)
        for i, sig in enumerate(signatures):
            buckets[tuple(sig[band * rows:(band + 1) * rows])].append(i)
        for members in buckets.values():
            if len(members) > 1:
                for x in range(len(members)):
                    for y in range(x + 1, len(members)):
                        out.add((members[x], members[y]))
    return out


def _task_shingle_text(task: Any) -> str:
    """What makes a task *this* task: title + prompt, the reference diff and the hidden tests.

    The untouched rest of the workspace is excluded on purpose: tasks minted from the same repository share
    thousands of lines of unchanged code, which would make every repo-level task a "near-duplicate" of every
    other one even when their requirements, patches and tests have nothing in common.
    """
    t = task_texts(task)
    return "\n".join((t["prompt"], t["patch"], _f2p_test_text(task) or t["tests"]))


def _f2p_test_text(task: Any) -> str:
    """Source of the FAIL_TO_PASS test functions only (Python); '' when unknown.

    Several tasks minted from one module share its whole hidden test file; the tests that decide *this* task
    are its FAIL_TO_PASS tests.
    """
    f2p = (getattr(task, "metadata", {}) or {}).get("fail_to_pass")
    if not isinstance(f2p, list) or not f2p:
        return ""
    wanted: Dict[str, Set[str]] = defaultdict(set)
    for tid in f2p:
        path, _, name = str(tid).partition("::")
        if name:
            wanted[path].add(name.split("::")[-1].split("[")[0])
    out: List[str] = []
    for path, content in sorted(_files(task.tests.files).items()):
        if path not in wanted or not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(content)
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted[path]:
                seg = ast.get_source_segment(content, node)
                if seg:
                    out.append(seg)
    return "\n".join(out)


def near_duplicates(tasks: Sequence[Any], threshold: float = 0.8, *, k: int = 5, num_perm: int = 128,
                    bands: int = 32, seed: int = 0, shingle_sets: Optional[List[Set[int]]] = None
                    ) -> List[Dict[str, Any]]:
    """Pairs of tasks whose prompt+patch+tests shingle Jaccard >= ``threshold``.

    MinHash(``num_perm``) + LSH banding (``bands`` x ``num_perm/bands`` rows) proposes candidates; every
    candidate is verified with the exact Jaccard of the shingle sets, so reported pairs have no false positives.
    """
    sets = shingle_sets if shingle_sets is not None else [shingles(_task_shingle_text(t), k) for t in tasks]
    sigs = [minhash(s, num_perm, seed) for s in sets]
    out = []
    for i, j in sorted(lsh_candidates(sigs, bands)):
        sim = jaccard(sets[i], sets[j])
        if sim >= threshold:
            fa, fb = _family(tasks[i]), _family(tasks[j])
            out.append({"a": tasks[i].task_id, "b": tasks[j].task_id, "jaccard": round(sim, 4),
                        "same_family": fa == fb})
    return out


# --------------------------------------------------------------------------- report

_BUG_TAGS = {"boundary", "comparison", "arithmetic", "logic", "return", "null-check", "state", "string", "indexing",
             "exception", "loop", "default-arg", "type", "off-by-one", "wrong-operator", "wrong-comparison"}


def _family(task: Any) -> str:
    meta = getattr(task, "metadata", {}) or {}
    return str(meta.get("family_id") or getattr(task, "parent_id", None) or task.task_id)


def _variation(task: Any) -> Dict[str, Any]:
    v = (getattr(task, "metadata", {}) or {}).get("variation")
    return v if isinstance(v, dict) else {}


def _bug_tag(task: Any) -> str:
    meta = getattr(task, "metadata", {}) or {}
    bug = meta.get("bug")
    if isinstance(bug, dict) and bug.get("tag"):
        return str(bug["tag"])
    for t in task.tags:
        if t in _BUG_TAGS:
            return t
    kind = getattr(task.kind, "value", str(task.kind))
    return "feature" if kind == "feature" else "none"


def _quantile(sorted_vals: Sequence[float], q: float) -> float:
    """Linear-interpolation quantile of an already sorted list."""
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def _stats(values: Sequence[float]) -> Dict[str, Any]:
    """Distribution summary: n, mean, median, min, max, stdev, p25, p75 and a 10-bin histogram on [0, 1]."""
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return {"n": 0}
    hist = [0] * 10
    for v in vals:
        hist[min(9, max(0, int(v * 10)))] += 1
    return {"n": len(vals), "mean": round(statistics.fmean(vals), 4), "median": round(statistics.median(vals), 4),
            "min": round(vals[0], 4), "max": round(vals[-1], 4),
            "stdev": round(statistics.pstdev(vals), 4) if len(vals) > 1 else 0.0,
            "p25": round(_quantile(vals, 0.25), 4), "p75": round(_quantile(vals, 0.75), 4),
            "histogram": {f"{i / 10:.1f}-{(i + 1) / 10:.1f}": c for i, c in enumerate(hist)}}


def _pairs(n: int, max_pairs: int, seed: int) -> List[Tuple[int, int]]:
    total = n * (n - 1) // 2
    if total <= max_pairs:
        return [(i, j) for i in range(n) for j in range(i + 1, n)]
    rng = random.Random(f"forgebench-pairs:{seed}:{n}")
    seen: Set[Tuple[int, int]] = set()
    while len(seen) < max_pairs:
        i, j = rng.randrange(n), rng.randrange(n)
        if i != j:
            seen.add((min(i, j), max(i, j)))
    return sorted(seen)


def diversity_report(tasks: Sequence[Any], *, k: int = 5, num_perm: int = 128, near_dup_threshold: float = 0.8,
                     bands: int = 32, max_pairs: int = 20000, seed: int = 0) -> Dict[str, Any]:
    """Dataset-level diversity evidence (deterministic for a given task list and ``seed``).

    Returns a JSON-ready dict; formulas are documented inline and in docs/status/F5.md.
    """
    tasks = sorted(tasks, key=lambda t: t.task_id)
    n = len(tasks)
    report: Dict[str, Any] = {"n_tasks": n, "params": {"k": k, "num_perm": num_perm, "bands": bands,
                                                       "near_dup_threshold": near_dup_threshold,
                                                       "max_pairs": max_pairs, "seed": seed}}
    if n == 0:
        report.update(lexical_diversity=0.0, coverage_entropy=0.0, diversity_score=0.0, near_duplicates={"pairs": []})
        return report
    sets = [shingles(_task_shingle_text(t), k) for t in tasks]
    fams = [_family(t) for t in tasks]

    # lexical diversity = 1 - mean pairwise Jaccard (all pairs, or a seeded sample of max_pairs pairs)
    pairs = _pairs(n, max_pairs, seed)
    sims = [jaccard(sets[i], sets[j]) for i, j in pairs]
    cross = [s for (i, j), s in zip(pairs, sims) if fams[i] != fams[j]]
    intra = [s for (i, j), s in zip(pairs, sims) if fams[i] == fams[j]]
    lexical = 1.0 - (statistics.fmean(sims) if sims else 0.0)
    lexical_cross = 1.0 - (statistics.fmean(cross) if cross else 0.0)

    # category coverage = normalised entropy over (kind, bug tag, language)
    cats = [(getattr(t.kind, "value", t.kind), _bug_tag(t), _lang(t)) for t in tasks]
    coverage = normalized_entropy(cats)
    dims = {
        "kind": [getattr(t.kind, "value", t.kind) for t in tasks],
        "language": [_lang(t) for t in tasks],
        "bug_tag": [_bug_tag(t) for t in tasks],
        "origin": [getattr(t.origin, "value", t.origin) for t in tasks],
        "generator": [str((t.source or {}).get("generator", "unknown")) for t in tasks],
        "domain": [str((t.metadata or {}).get("domain", "unknown")) for t in tasks],
        "tier": [str(_variation(t).get("tier", "base")) for t in tasks],
    }

    # near duplicates (MinHash + LSH proposals, exact verification)
    nd = near_duplicates(tasks, near_dup_threshold, k=k, num_perm=num_perm, bands=bands, seed=seed,
                         shingle_sets=sets)
    cross_nd = [p for p in nd if not p["same_family"]]
    involved = {p["a"] for p in cross_nd} | {p["b"] for p in cross_nd}
    strict = 0.9  # RECOMMENDATIONS P1-7: any pair (same family or not) with Jaccard >= 0.9
    nd_strict = [p for p in nd if p["jaccard"] >= strict] if near_dup_threshold <= strict else []
    involved_strict = {p["a"] for p in nd_strict} | {p["b"] for p in nd_strict}

    # exact duplicates by content
    from ._common import content_hash
    hashes = Counter(content_hash(t) for t in tasks)

    # families
    fam_sizes = Counter(fams)
    by_fam: Dict[str, List[Any]] = defaultdict(list)
    for t, f in zip(tasks, fams):
        by_fam[f].append(t)
    multi_tier = 0
    for f, members in by_fam.items():
        tiers = {_variation(m).get("tier") for m in members if _variation(m).get("tier")}
        if len(tiers) >= 2:
            multi_tier += 1

    # variants: per-tier / per-variator distance + behaviour deltas
    by_id = {t.task_id: t for t in tasks}
    tier_dist: Dict[str, List[float]] = defaultdict(list)
    var_dist: Dict[str, List[float]] = defaultdict(list)
    tier_sem: Dict[str, List[float]] = defaultdict(list)
    comp_by_tier: Dict[str, Dict[str, List[float]]] = defaultdict(lambda: defaultdict(list))
    var_counts: Counter = Counter()
    tier_counts: Counter = Counter()
    for t in tasks:
        v = _variation(t)
        if not v:
            continue
        tier = str(v.get("tier", "unknown"))
        name = str(v.get("variator", "unknown"))
        var_counts[name] += 1
        tier_counts[tier] += 1
        dist = v.get("distance")
        parent = by_id.get(t.parent_id) if t.parent_id else None
        if dist is None and parent is not None:
            dist = task_distance(parent, t)
        if dist is not None:
            tier_dist[tier].append(float(dist))
            var_dist[name].append(float(dist))
        for comp, val in (v.get("distance_components") or {}).items():
            if comp != "total" and isinstance(val, (int, float)):
                comp_by_tier[tier][comp].append(float(val))
        beh = v.get("behavior") or {}
        if isinstance(beh.get("semantic_delta"), (int, float)):
            tier_sem[tier].append(float(beh["semantic_delta"]))

    report.update({
        "lexical_diversity": round(lexical, 4),
        "lexical_diversity_cross_family": round(lexical_cross, 4),
        "mean_pairwise_jaccard": round(statistics.fmean(sims), 4) if sims else None,
        "mean_intra_family_jaccard": round(statistics.fmean(intra), 4) if intra else None,
        "pairs_compared": len(pairs),
        "coverage_entropy": coverage,
        "n_categories": len(set(cats)),
        "categories": {"|".join(map(str, c)): m for c, m in sorted(Counter(cats).items())},
        "dimension_entropy": {d: normalized_entropy(v) for d, v in dims.items()},
        "dimension_counts": {d: dict(sorted(Counter(v).items())) for d, v in dims.items()},
        "diversity_score": round(lexical * coverage, 4),
        "near_duplicates": {
            "threshold": near_dup_threshold, "pairs_total": len(nd), "pairs_cross_family": len(cross_nd),
            "pairs_intra_family": len(nd) - len(cross_nd), "near_dup_rate": round(len(involved) / n, 4),
            "strict_threshold": strict, "pairs_any_at_strict": len(nd_strict),
            "near_dup_rate_any_pair_at_strict": round(len(involved_strict) / n, 4),
            "target_rate": 0.05, "meets_target": len(involved) / n < 0.05,
            "definition": "near_dup_rate = share of tasks in >= 1 cross-family pair with Jaccard >= threshold "
                          "(intra-family pairs are expected for surface variants and reported separately)",
            "examples": cross_nd[:20],
            "intra_family_examples": [p for p in nd if p["same_family"]][:10],
        },
        "exact_duplicates": sum(c - 1 for c in hashes.values() if c > 1),
        "families": {
            "n_families": len(fam_sizes), "mean_size": round(n / len(fam_sizes), 4), "max_size": max(fam_sizes.values()),
            "size_histogram": {str(s): c for s, c in sorted(Counter(fam_sizes.values()).items())},
            "multi_tier_families": multi_tier,
            "multi_tier_rate": round(multi_tier / len(fam_sizes), 4),
        },
        "variants": {
            "n_variants": sum(var_counts.values()),
            "by_variator": dict(sorted(var_counts.items())),
            "by_tier": dict(sorted(tier_counts.items())),
            "distance_by_tier": {k: _stats(v) for k, v in sorted(tier_dist.items())},
            "distance_by_variator": {k: _stats(v) for k, v in sorted(var_dist.items())},
            "components_by_tier": {t: {c: _stats(v) for c, v in sorted(cs.items())} for t, cs in sorted(comp_by_tier.items())},
            "semantic_delta_by_tier": {k: _stats(v) for k, v in sorted(tier_sem.items())},
        },
        "method": {
            "lexical": f"1 - mean exact Jaccard of token {k}-gram shingles of title+prompt, reference diff and hidden tests",
            "coverage": "normalised Shannon entropy H/log(K) over (kind, bug tag, language)",
            "near_dup": f"MinHash({num_perm}, seed={seed}) + LSH({bands} bands x {num_perm // bands} rows), "
                        f"verified with exact Jaccard >= {near_dup_threshold}",
            "distance": "task_distance = " + " + ".join(f"{w}*{c}" for c, w in DISTANCE_WEIGHTS.items()),
        },
    })
    return report
