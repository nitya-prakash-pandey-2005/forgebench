"""Deterministic identifier synonym bank for the rename variator (owner F5). Original content, MIT."""
from __future__ import annotations

import random
import re
from typing import Dict, List, Optional, Set

# word -> alternatives (all lower case). Chosen to stay natural in code review.
SYNONYMS: Dict[str, List[str]] = {
    # verbs
    "count": ["tally", "num", "total"], "compute": ["calc", "derive", "evaluate"],
    "calculate": ["compute", "derive", "work_out"], "calc": ["compute", "derive"], "get": ["fetch", "read", "lookup"],
    "find": ["locate", "search", "lookup"], "search": ["find", "locate", "seek"], "check": ["verify", "test", "validate"],
    "validate": ["check", "verify", "ensure"], "is": ["is", "check_is"], "has": ["contains", "includes"],
    "make": ["build", "create", "produce"], "build": ["make", "assemble", "construct"], "create": ["make", "build", "new"],
    "parse": ["read", "decode", "interpret"], "format": ["render", "fmt", "pretty"], "normalize": ["canonicalize", "clean", "tidy"],
    "clean": ["tidy", "sanitize", "scrub"], "convert": ["transform", "to", "map"], "apply": ["use", "run", "do"],
    "add": ["append", "insert", "put"], "remove": ["drop", "delete", "discard"], "update": ["refresh", "modify", "patch"],
    "merge": ["combine", "join", "fuse"], "split": ["divide", "partition", "chunk"], "join": ["concat", "combine", "merge"],
    "sort": ["order", "rank", "arrange"], "filter": ["select", "keep", "pick"], "reduce": ["fold", "collapse", "shrink"],
    "clamp": ["bound", "limit", "restrict"], "strip": ["trim", "chop"], "trim": ["strip", "chop"],
    "reverse": ["flip", "invert", "backwards"], "flatten": ["unnest", "squash"], "group": ["bucket", "cluster", "bin"],
    "sum": ["total", "add_up", "accumulate"], "total": ["sum", "overall", "grand"], "summarize": ["digest", "describe"],
    "encode": ["serialize", "pack", "encrypt"], "decode": ["deserialize", "unpack", "decrypt"],
    "render": ["format", "draw", "display"], "load": ["read", "fetch", "open"], "save": ["write", "store", "persist"],
    "apply_discount": ["discount", "reduce_price"], "dedupe": ["unique", "distinct"], "chunk": ["batch", "slice", "piece"],
    "rotate": ["shift", "cycle", "spin"], "pad": ["fill", "extend"], "wrap": ["fold", "wrap_text"],
    "match": ["fit", "pair"], "score": ["rate", "grade", "rank"], "rank": ["order", "score", "grade"],
    "slugify": ["to_slug", "make_slug", "slugize"], "tokenize": ["lex", "split_tokens", "words_of"],
    "binary": ["bisect", "halving"], "running": ["cumulative", "rolling", "accumulated"],
    "fizzbuzz": ["fizz_buzz", "buzzfizz"], "gcd": ["greatest_common_divisor", "hcf", "common_divisor"],
    "lcm": ["least_common_multiple", "common_multiple"], "mean": ["average", "avg"], "average": ["mean", "avg"],
    "median": ["middle", "midpoint"], "mode": ["most_common", "modal"],
    # nouns
    "range": ["bounds", "interval", "span"], "in": ["within", "inside", "between"], "value": ["val", "item", "datum"],
    "values": ["items", "elements", "nums"], "item": ["element", "entry", "elem"], "items": ["elements", "entries", "values"],
    "element": ["item", "entry"], "elements": ["items", "entries"], "list": ["seq", "array", "collection"],
    "text": ["phrase", "content", "raw"], "string": ["text", "s", "chars"], "word": ["token", "term"],
    "words": ["tokens", "terms"], "char": ["ch", "symbol", "letter"], "ch": ["char", "symbol", "c"],
    "result": ["res", "output", "answer"], "out": ["result", "parts", "pieces"], "acc": ["running", "subtotal", "accum"],
    "index": ["pos", "position", "idx"], "idx": ["pos", "index", "position"], "pos": ["index", "offset", "idx"],
    "lo": ["low", "lower", "floor"], "hi": ["high", "upper", "ceiling"], "low": ["lo", "lower", "floor"],
    "high": ["hi", "upper", "ceiling"], "lower": ["low", "floor", "minimum"], "upper": ["high", "ceiling", "maximum"],
    "start": ["begin", "first", "origin"], "end": ["finish", "stop", "last"], "stop": ["end", "limit"],
    "step": ["stride", "delta", "increment"], "size": ["length", "count", "width"], "length": ["size", "len_", "count"],
    "mid": ["middle", "pivot", "center"], "middle": ["mid", "center"], "target": ["needle", "goal", "wanted"],
    "key": ["field", "name", "k"], "keys": ["fields", "names"], "val": ["value", "v"], "data": ["payload", "records", "rows"],
    "num": ["number", "n_", "count"], "number": ["num", "value"], "numbers": ["nums", "values", "figures"],
    "nums": ["numbers", "values"], "price": ["cost", "amount", "unit_price"], "prices": ["costs", "amounts"],
    "amount": ["sum_", "value", "quantity"], "discount": ["rebate", "reduction", "markdown"], "code": ["token", "voucher", "key"],
    "codes": ["vouchers", "tokens"], "cart": ["basket", "bag", "trolley"], "order": ["purchase", "sale"],
    "qty": ["quantity", "count", "units"], "quantity": ["qty", "count", "units"], "tax": ["levy", "duty", "vat"],
    "rate": ["ratio", "factor", "pct"], "fee": ["charge", "cost"], "cost": ["price", "charge", "expense"],
    "subtotal": ["base_total", "net", "partial"], "product": ["article", "goods", "sku"], "stock": ["inventory", "supply"],
    "user": ["account", "member", "customer"], "name": ["label", "title", "ident"], "names": ["labels", "titles"],
    "email": ["mail", "address"], "path": ["route", "location", "filepath"], "file": ["document", "doc"],
    "line": ["row", "entry", "record"], "lines": ["rows", "entries", "records"], "slug": ["handle", "permalink"],
    "seq": ["sequence", "items", "series"], "xs": ["items", "seq", "values"], "ys": ["others", "second"],
    "arr": ["items", "array", "seq"], "lst": ["items", "array", "seq"], "s": ["text", "string", "raw"],
    "x": ["value", "item", "elem"], "y": ["other", "second", "rhs"], "z": ["third", "extra"],
    "a": ["first", "lhs", "left"], "b": ["second", "rhs", "right"], "c": ["third", "extra"],
    "n": ["num", "count", "size"], "m": ["width", "other_n"], "k": ["kk", "group", "window"],
    "i": ["idx", "pos", "ii"], "j": ["jdx", "inner", "jj"], "t": ["tok", "term", "tt"], "v": ["val", "item", "elem"],
    "d": ["mapping", "table", "dct"], "p": ["point", "part", "prob"], "q": ["queue", "query"], "r": ["rem", "res", "row"],
    "e": ["exc", "err"], "f": ["fn", "func"], "w": ["word", "weight", "width"], "h": ["height", "head"],
    "year": ["yr", "year_num"], "month": ["mon", "month_num"], "day": ["dd", "day_num"], "date": ["day", "when"],
    "time": ["moment", "when", "clock"], "count_in_range": ["tally_within_bounds"], "running_total": ["cumulative_sum"],
    "sep": ["separator", "delimiter", "joiner"], "separator": ["sep", "delimiter"], "delimiter": ["sep", "separator"],
    "prefix": ["head", "lead", "stem"], "suffix": ["tail", "ending"], "pattern": ["template", "shape", "regex"],
    "default": ["fallback", "dflt"], "limit": ["cap", "maximum", "bound"], "threshold": ["cutoff", "limit", "bar"],
    "min": ["minimum", "least", "floor"], "max": ["maximum", "most", "cap"], "minimum": ["min_", "least", "floor"],
    "maximum": ["max_", "most", "cap"], "first": ["head", "initial", "leading"], "last": ["final", "tail", "trailing"],
    "prev": ["previous", "before", "last"], "next": ["following", "after", "succ"], "left": ["lhs", "start"],
    "right": ["rhs", "end"], "head": ["front", "first"], "tail": ["rest", "remainder"], "node": ["vertex", "elem"],
    "graph": ["network", "adjacency"], "edge": ["link", "arc"], "edges": ["links", "arcs"], "grid": ["matrix", "board"],
    "matrix": ["grid", "table"], "row": ["line", "record"], "col": ["column", "field"], "cell": ["slot", "square"],
    "point": ["coord", "location"], "points": ["coords", "locations"], "dist": ["distance", "gap"],
    "distance": ["dist", "gap", "length"], "width": ["w", "span"], "height": ["h", "tall"], "area": ["surface", "extent"],
    "score": ["points", "grade", "rating"], "scores": ["grades", "ratings"], "level": ["tier", "grade", "stage"],
    "state": ["status", "phase"], "status": ["state", "phase"], "message": ["msg", "note", "text"], "msg": ["message", "note"],
    "error": ["err", "fault", "problem"], "errors": ["faults", "problems"], "config": ["settings", "options", "conf"],
    "options": ["opts", "settings"], "settings": ["config", "options"], "flag": ["switch", "toggle"],
    "enabled": ["active", "on"], "visited": ["seen", "explored"], "seen": ["visited", "known"], "queue": ["pending", "frontier"],
    "stack": ["pile", "lifo"], "cache": ["memo", "store"], "memo": ["cache", "table"], "buffer": ["buf", "pending"],
    "chars": ["letters", "symbols"], "digits": ["numerals", "figures"], "vowels": ["vowel_set"], "counts": ["tallies", "freq"],
    "freq": ["counts", "frequency", "tally"], "pairs": ["couples", "tuples"], "pair": ["couple", "duo"],
    "window": ["frame", "span"], "interval": ["span", "range_"], "intervals": ["spans", "ranges"],
    "balance": ["funds", "holding"], "account": ["acct", "wallet"], "invoice": ["bill", "statement"],
    "customer": ["client", "buyer", "shopper"], "shipping": ["delivery", "postage"], "weight": ["mass", "heft"],
}

ABBREVIATIONS: Dict[str, str] = {"lo": "low", "hi": "high", "idx": "index", "num": "number", "val": "value",
                                 "res": "result", "acc": "accumulator", "tmp": "temp", "arr": "array", "lst": "items",
                                 "cnt": "count", "qty": "quantity", "pos": "position", "len": "length"}

_VERB_PREFIXES = ["compute", "get", "find", "calc", "do"]
_SUFFIXES = ["value", "arg", "input", "param"]


def split_words(name: str) -> List[str]:
    """``count_in_range`` -> [count, in, range]; ``lastIndexOf`` -> [last, index, of]."""
    parts = []
    for chunk in name.split("_"):
        if not chunk:
            continue
        parts.extend(re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z0-9]+|[A-Z]+", chunk) or [chunk])
    return parts


def _style(name: str) -> str:
    if name.isupper() and any(c.isalpha() for c in name):
        return "upper"
    if "_" in name.strip("_") or name.islower():
        return "snake"
    if name[:1].isupper():
        return "pascal"
    return "camel"


def join_words(words: List[str], style: str, lead_us: str = "") -> str:
    words = [w for w in words if w]
    if not words:
        return lead_us + "x"
    if style == "upper":
        out = "_".join(w.upper() for w in words)
    elif style == "snake":
        out = "_".join(w.lower() for w in words)
    elif style == "pascal":
        out = "".join(w[:1].upper() + w[1:] for w in words)
    else:
        out = words[0].lower() + "".join(w[:1].upper() + w[1:] for w in words[1:])
    return lead_us + out


def _expand(word: str) -> List[str]:
    return [p for p in re.split(r"_", word) if p]


def propose_synonym(name: str, kind: str, rng: random.Random) -> Optional[str]:
    """A natural alternative name for ``name`` (None if nothing sensible)."""
    lead = re.match(r"^_*", name).group(0)
    core = name[len(lead):]
    if not core:
        return None
    style = _style(core)
    whole = SYNONYMS.get(core.lower())
    if whole and kind != "class":
        out = join_words(_expand(rng.choice(whole)), style, lead)
        return out if out != name else None
    words = split_words(core)
    changed = False
    new_words: List[str] = []
    # change up to two words, chosen deterministically
    order = list(range(len(words)))
    rng.shuffle(order)
    budget = 2 if len(words) > 2 else 1
    to_change = set()
    for i in order:
        if words[i].lower() in SYNONYMS and len(to_change) < budget:
            to_change.add(i)
    for i, w in enumerate(words):
        if i in to_change:
            choice = rng.choice(SYNONYMS[w.lower()])
            new_words.extend(_expand(choice))
            changed = True
        else:
            new_words.append(w)
    if not changed:
        if len(words) == 1 and words[0].lower() in ABBREVIATIONS:
            new_words = [ABBREVIATIONS[words[0].lower()]]
        elif kind == "function":
            new_words = [rng.choice(_VERB_PREFIXES)] + words
        elif kind == "class":
            new_words = words + [rng.choice(["Model", "Record", "Service", "Manager"])]
        elif kind in ("param", "local", "global"):
            new_words = words + [rng.choice(_SUFFIXES)]
        else:
            return None
    if kind == "class":
        style = "pascal"
    out = join_words(new_words, style, lead)
    return out if out != name else None


def propose_opaque(kind: str, counter: int) -> str:
    letters = "abcdefghijklmnopqrstuvwxyz"
    tag = letters[counter % 26] + (str(counter // 26) if counter >= 26 else "")
    return {"function": f"func_{tag}", "class": f"Thing{tag.upper()}", "param": f"arg_{tag}",
            "local": f"var_{tag}", "global": f"VALUE_{tag.upper()}"}.get(kind, f"name_{tag}")


def fresh(candidate: str, taken: Set[str]) -> Optional[str]:
    """``candidate`` (or ``candidate_``, ``candidate2``...) that is not taken, not a keyword/builtin and never
    starts with ``test`` (pytest would collect it)."""
    import builtins
    import keyword
    if not candidate or not candidate.isidentifier():
        return None
    base = candidate
    if base.lower().startswith("test"):
        base = "x_" + base

    def bad(c: str) -> bool:
        return c in taken or keyword.iskeyword(c) or hasattr(builtins, c)

    if not bad(base):
        return base
    if not bad(base + "_"):
        return base + "_"
    for k in range(2, 60):
        cand = f"{base}{k}"
        if not bad(cand):
            return cand
    return None
