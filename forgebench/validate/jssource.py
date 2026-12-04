"""JavaScript source helpers for the proof gate (no node dependency at analysis time).

A small, dependency-free tokenizer (comments, strings, template literals with
nested ``${}``, regex literals by the usual previous-token heuristic, numbers,
identifiers, longest-match punctuators) is enough for three jobs:

* ``function_spans``: named functions / methods / arrow functions with block
  bodies and their body ranges (for changed-function detection + stub probe);
* ``stub_functions``: replace changed bodies with ``throw new Error(...)`` /
  ``return undefined``;
* ``mutation_sites``: token-level mutation operators (ROR, AOR, COR, ASG, INC,
  unary negation removal, constant +-1 / 0<->1, true<->false, return value,
  condition negation, break<->continue inside loops, method-name swaps).

Every edit is a (start_char, end_char, replacement) triple on the original text,
so mutants differ from the reference by exactly one local change.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

Edit = Tuple[int, int, str]

STUB_MESSAGE = "ForgeBench stub probe"

_PUNCTS = sorted([
    ">>>=", "...", "===", "!==", "**=", "<<=", ">>=", ">>>", "&&=", "||=", "??=",
    "=>", "==", "!=", "<=", ">=", "&&", "||", "??", "?.", "++", "--", "+=", "-=", "*=", "/=", "%=",
    "&=", "|=", "^=", "**", "<<", ">>",
    "{", "}", "(", ")", "[", "]", ";", ",", "<", ">", "+", "-", "*", "/", "%", "&", "|", "^", "!", "~",
    "?", ":", "=", ".", "@", "#",
], key=len, reverse=True)
_REGEX_KEYWORDS = {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case",
                   "do", "else", "yield", "await"}
_CONTROL = {"if", "for", "while", "switch", "catch", "function", "with", "return", "typeof", "new", "else", "do",
            "try", "finally", "class", "await", "yield", "delete", "void", "in", "of", "instanceof", "super",
            "import", "export"}
_IDENT_START = re.compile(r"[A-Za-z_$\u0080-￿]")
_IDENT = re.compile(r"[A-Za-z_$\u0080-￿][\w$\u0080-￿]*")
_NUMBER = re.compile(r"(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d+)?)n?")


@dataclass
class Token:
    kind: str     # ws | nl | comment | string | template | regex | number | ident | punct
    value: str
    start: int
    end: int
    line: int


def _skip_string(src: str, i: int) -> int:
    quote = src[i]
    i += 1
    n = len(src)
    while i < n:
        c = src[i]
        if c == "\\":
            i += 2
            continue
        if c == quote or c == "\n":
            return i + 1
        i += 1
    return n


def _skip_template(src: str, i: int) -> int:
    i += 1  # opening backtick
    n = len(src)
    while i < n:
        c = src[i]
        if c == "\\":
            i += 2
            continue
        if c == "`":
            return i + 1
        if c == "$" and i + 1 < n and src[i + 1] == "{":
            i = _skip_code_block(src, i + 2)
            continue
        i += 1
    return n


def _skip_code_block(src: str, i: int) -> int:
    """Skip code after ``${`` up to and including the matching ``}``."""
    depth, n = 1, len(src)
    while i < n:
        c = src[i]
        if c in "'\"":
            i = _skip_string(src, i)
            continue
        if c == "`":
            i = _skip_template(src, i)
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _regex_end(src: str, i: int) -> Optional[int]:
    n, j, in_class = len(src), i + 1, False
    while j < n:
        c = src[j]
        if c == "\n":
            return None
        if c == "\\":
            j += 2
            continue
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            j += 1
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            return j
        j += 1
    return None


def tokenize(src: str) -> List[Token]:
    toks: List[Token] = []
    i, n, line = 0, len(src), 1
    prev_sig: Optional[Token] = None
    while i < n:
        c = src[i]
        start = i
        if c == "\n":
            toks.append(Token("nl", c, i, i + 1, line))
            line += 1
            i += 1
            continue
        if c.isspace():
            while i < n and src[i].isspace() and src[i] != "\n":
                i += 1
            toks.append(Token("ws", src[start:i], start, i, line))
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            toks.append(Token("comment", src[start:i], start, i, line))
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            text = src[start:i]
            toks.append(Token("comment", text, start, i, line))
            line += text.count("\n")
            continue
        if c in "'\"":
            i = _skip_string(src, i)
            kind = "string"
        elif c == "`":
            i = _skip_template(src, i)
            kind = "template"
        elif c == "/" and (prev_sig is None
                           or (prev_sig.kind == "punct" and prev_sig.value not in (")", "]", "}"))
                           or (prev_sig.kind == "ident" and prev_sig.value in _REGEX_KEYWORDS)):
            end = _regex_end(src, i)
            if end is None:
                i += 1
                kind = "punct"
            else:
                i = end
                kind = "regex"
        elif c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            m = _NUMBER.match(src, i)
            i = m.end() if m and m.end() > i else i + 1
            kind = "number"
        elif _IDENT_START.match(c):
            m = _IDENT.match(src, i)
            i = m.end()
            kind = "ident"
        else:
            for p in _PUNCTS:
                if src.startswith(p, i):
                    i += len(p)
                    break
            else:
                i += 1
            kind = "punct"
        tok = Token(kind, src[start:i], start, i, line)
        line += tok.value.count("\n")
        toks.append(tok)
        prev_sig = tok
    return toks


def significant(tokens: Sequence[Token]) -> List[Token]:
    return [t for t in tokens if t.kind not in ("ws", "nl", "comment")]


def _match(sig: Sequence[Token], i: int) -> Optional[int]:
    """Index of the bracket closing ``sig[i]``."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    open_v = sig[i].value
    close_v = pairs.get(open_v)
    if close_v is None:
        return None
    depth = 0
    for j in range(i, len(sig)):
        v = sig[j].value if sig[j].kind == "punct" else None
        if v == open_v:
            depth += 1
        elif v == close_v:
            depth -= 1
            if depth == 0:
                return j
    return None


# ------------------------------------------------------------------ functions

@dataclass
class JSFunction:
    qualname: str
    start: int        # char offset of the declaration start
    body_start: int   # char offset just after "{"
    body_end: int     # char offset of the closing "}"
    line: int
    end_line: int


def function_spans(src: str) -> List[JSFunction]:
    sig = significant(tokenize(src))
    found: List[Tuple[str, int, int, int]] = []  # (name, decl token idx, open idx, close idx)
    classes: List[Tuple[str, int, int]] = []    # (name, open idx, close idx)
    n = len(sig)
    for i, t in enumerate(sig):
        if t.kind == "ident" and t.value == "class" and i + 2 < n:
            j = i + 1
            name = sig[j].value if sig[j].kind == "ident" and sig[j].value != "extends" else "<anon>"
            while j < n and not (sig[j].kind == "punct" and sig[j].value == "{"):
                j += 1
            if j < n:
                close = _match(sig, j)
                if close is not None:
                    classes.append((name, j, close))
        if t.kind == "punct" and t.value == "(":
            close_paren = _match(sig, i)
            if close_paren is None or close_paren + 1 >= n:
                continue
            nxt = sig[close_paren + 1]
            body_open: Optional[int] = None
            if nxt.kind == "punct" and nxt.value == "{":
                body_open = close_paren + 1
            elif (nxt.kind == "punct" and nxt.value == "=>" and close_paren + 2 < n
                  and sig[close_paren + 2].kind == "punct" and sig[close_paren + 2].value == "{"):
                body_open = close_paren + 2
            if body_open is None:
                continue
            name = _function_name(sig, i, arrow=sig[close_paren + 1].value == "=>")
            if name is None:
                continue
            body_close = _match(sig, body_open)
            if body_close is None:
                continue
            found.append((name, _decl_start(sig, i), body_open, body_close))
        if t.kind == "ident" and i + 2 < n and sig[i + 1].kind == "punct" and sig[i + 1].value == "=>" \
                and sig[i + 2].kind == "punct" and sig[i + 2].value == "{":
            name = _assigned_name(sig, i)
            body_close = _match(sig, i + 2)
            if name and body_close is not None:
                found.append((name, _decl_start(sig, i), i + 2, body_close))
    out: List[JSFunction] = []
    seen: Set[Tuple[str, int]] = set()
    for name, decl, open_i, close_i in found:
        owner = [c for c in classes if c[1] < open_i < c[2]]
        qual = f"{owner[-1][0]}.{name}" if owner else name
        key = (qual, open_i)
        if key in seen:
            continue
        seen.add(key)
        out.append(JSFunction(qual, sig[decl].start, sig[open_i].end, sig[close_i].start,
                              sig[decl].line, sig[close_i].line))
    out.sort(key=lambda f: f.start)
    return out


_DECL_KEYWORDS = {"function", "async", "static", "get", "set", "export", "default", "const", "let", "var"}


def _decl_start(sig: Sequence[Token], i: int) -> int:
    """Token index where the declaration around ``sig[i]`` starts (name / keywords before it)."""
    j = max(0, i - 1)
    while j > 0 and sig[j - 1].kind == "ident" and sig[j - 1].value in _DECL_KEYWORDS:
        j -= 1
    return j


def _assigned_name(sig: Sequence[Token], i: int) -> Optional[str]:
    """Name in ``const NAME = (...) =>`` / ``NAME: function`` / ``NAME = async x =>``."""
    j = i - 1
    while j >= 0 and sig[j].kind == "ident" and sig[j].value in ("async",):
        j -= 1
    if j >= 1 and sig[j].kind == "punct" and sig[j].value in ("=", ":") and sig[j - 1].kind == "ident":
        return sig[j - 1].value
    return None


def _function_name(sig: Sequence[Token], paren: int, arrow: bool) -> Optional[str]:
    prev = sig[paren - 1] if paren > 0 else None
    if prev is None:
        return None
    if arrow:
        return _assigned_name(sig, paren)
    if prev.kind == "ident" and prev.value == "function":       # const f = function (...) {
        return _assigned_name(sig, paren - 1) or "<anonymous>"
    if prev.kind == "punct" and prev.value == "*" and paren > 1 and sig[paren - 2].value == "function":
        return _assigned_name(sig, paren - 2) or "<anonymous>"
    if prev.kind == "ident" and prev.value not in _CONTROL:
        before = sig[paren - 2] if paren > 1 else None
        if before is not None and before.kind == "punct" and before.value in (".", "?."):
            return None  # a call like obj.method(...) followed by a block is not a definition
        return prev.value                                         # function NAME(...) { / NAME(...) {
    return None


def _norm_body(src: str, f: JSFunction) -> str:
    return " ".join(t.value for t in significant(tokenize(src[f.body_start:f.body_end])))


def changed_functions(old: Optional[str], new: str) -> List[str]:
    new_funcs = function_spans(new)
    old_map: Dict[str, str] = {}
    if old is not None:
        for f in function_spans(old):
            old_map.setdefault(f.qualname, _norm_body(old, f))
    out = []
    for f in new_funcs:
        if old_map.get(f.qualname) != _norm_body(new, f):
            out.append(f.qualname)
    return sorted(set(out))


def stub_functions(src: str, qualnames: Sequence[str], mode: str = "raise") -> Optional[str]:
    wanted = set(qualnames)
    funcs = [f for f in function_spans(src) if f.qualname in wanted]
    # outermost only
    keep = [f for f in funcs if not any(g is not f and g.body_start <= f.start and f.body_end <= g.body_end
                                        for g in funcs)]
    if not keep:
        return None
    stmt = {"raise": f' throw new Error("{STUB_MESSAGE}"); ', "none": " return undefined; "}.get(mode)
    if stmt is None:
        return None
    out = src
    for f in sorted(keep, key=lambda f: f.body_start, reverse=True):
        out = out[:f.body_start] + stmt + out[f.body_end:]
    return out


def changed_lines(old: Optional[str], new: str) -> Set[int]:
    new_lines = new.splitlines()
    if old is None:
        return set(range(1, len(new_lines) + 1))
    out: Set[int] = set()
    sm = difflib.SequenceMatcher(None, old.splitlines(), new_lines, autojunk=False)
    for tag, _i1, _i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "insert"):
            out.update(range(j1 + 1, j2 + 1))
        elif tag == "delete":
            for ln in (j1, j1 + 1):
                if 1 <= ln <= len(new_lines):
                    out.add(ln)
    return out


# ------------------------------------------------------------------ mutation sites

@dataclass
class JSSite:
    operator: str
    line: int
    edit: Edit
    description: str
    original: str
    replacement: str


_ROR = {"<": ["<=", ">="], "<=": ["<", ">"], ">": [">=", "<="], ">=": [">", "<"],
        "===": ["!=="], "!==": ["==="], "==": ["!="], "!=": ["=="]}
_AOR = {"+": ["-"], "-": ["+"], "*": ["/"], "/": ["*"], "%": ["*"], "**": ["*"]}
_ASG = {"+=": ["-="], "-=": ["+="], "*=": ["/="], "/=": ["*="]}
_COR = {"&&": ["||"], "||": ["&&"]}
_INC = {"++": ["--"], "--": ["++"]}
_FNR = {"min": "max", "max": "min", "startsWith": "endsWith", "endsWith": "startsWith",
        "toLowerCase": "toUpperCase", "toUpperCase": "toLowerCase", "some": "every", "every": "some",
        "floor": "ceil", "ceil": "floor"}
_OPERAND_END = {"ident", "number", "string", "template", "regex"}


def _is_operand_end(t: Optional[Token]) -> bool:
    if t is None:
        return False
    if t.kind in _OPERAND_END:
        return not (t.kind == "ident" and t.value in _REGEX_KEYWORDS | {"case"})
    return t.kind == "punct" and t.value in (")", "]", "}")


def _skip_lines(src: str) -> Set[int]:
    out = set()
    for no, text in enumerate(src.splitlines(), start=1):
        s = text.strip()
        if s.startswith(("module.exports", "exports.", "import ", "export {", "export *", "'use strict'",
                         '"use strict"', "require(")) or re.match(r"^(const|let|var)\s+[\w{},\s]+=\s*require\(", s):
            out.add(no)
    return out


def mutation_sites(src: str) -> List[JSSite]:
    toks = tokenize(src)
    sig = significant(toks)
    skip = _skip_lines(src)
    sites: List[JSSite] = []

    def add(op: str, t: Token, repl: str, desc: str, start: Optional[int] = None, end: Optional[int] = None) -> None:
        s = t.start if start is None else start
        e = t.end if end is None else end
        sites.append(JSSite(op, t.line, (s, e, repl), desc, src[s:e], repl))

    # brace context: which "{" opens a loop / switch body
    brace_kind: Dict[int, str] = {}
    for i, t in enumerate(sig):
        if t.kind == "ident" and t.value in ("for", "while", "switch", "do"):
            j = i + 1
            if t.value != "do" and j < len(sig) and sig[j].value == "(":
                j = (_match(sig, j) or j) + 1
            if j < len(sig) and sig[j].kind == "punct" and sig[j].value == "{":
                brace_kind[j] = "switch" if t.value == "switch" else "loop"
    stack: List[str] = []
    for i, t in enumerate(sig):
        prev = sig[i - 1] if i > 0 else None
        nxt = sig[i + 1] if i + 1 < len(sig) else None
        if t.kind == "punct" and t.value == "{":
            stack.append(brace_kind.get(i, "block"))
            continue
        if t.kind == "punct" and t.value == "}":
            if stack:
                stack.pop()
            continue
        if t.line in skip:
            continue
        v = t.value
        if t.kind == "punct":
            if v in _ROR:
                for r in _ROR[v]:
                    add("ROR", t, r, f"`{v}` -> `{r}`")
            elif v in _AOR and _is_operand_end(prev):
                for r in _AOR[v]:
                    add("AOR", t, r, f"`{v}` -> `{r}`")
            elif v == "-" and not _is_operand_end(prev) and nxt is not None and nxt.kind in ("ident", "number"):
                add("UOD", t, "", "removed unary `-`")
            elif v in _ASG:
                for r in _ASG[v]:
                    add("ASG", t, r, f"`{v}` -> `{r}`")
            elif v in _COR:
                for r in _COR[v]:
                    add("COR", t, r, f"`{v}` -> `{r}`")
            elif v in _INC:
                for r in _INC[v]:
                    add("INC", t, r, f"`{v}` -> `{r}`")
            elif v == "!" and nxt is not None and not (nxt.kind == "punct" and nxt.value == "!"):
                add("NEG", t, "", "removed `!`")
        elif t.kind == "number" and re.fullmatch(r"\d+", v):
            n = int(v)
            for r in ([1] if n == 0 else [0, 2] if n == 1 else [n + 1, n - 1]):
                add("CRP", t, str(r), f"constant {n} -> {r}")
        elif t.kind == "number" and re.fullmatch(r"\d+\.\d+", v):
            r = repr(float(v) + 1.0)
            add("CRP", t, r, f"constant {v} -> {r}")
        elif t.kind == "ident":
            if v in ("true", "false"):
                r = "false" if v == "true" else "true"
                add("CRP", t, r, f"`{v}` -> `{r}`")
            elif v in ("break", "continue"):
                inner = next((k for k in reversed(stack) if k in ("loop", "switch")), None)
                if inner == "loop":
                    r = "continue" if v == "break" else "break"
                    add("BCR", t, r, f"`{v}` -> `{r}`")
            elif v in _FNR and prev is not None and prev.kind == "punct" and prev.value in (".", "?."):
                add("FNR", t, _FNR[v], f"`.{v}` -> `.{_FNR[v]}`")
            elif v == "return" and nxt is not None and not (nxt.kind == "punct" and nxt.value in (";", "}")) \
                    and nxt.line == t.line:
                end_i = _expr_end(sig, i + 1)
                if end_i is not None and end_i > i + 1:
                    first, last = sig[i + 1], sig[end_i - 1]
                    if not (end_i - i - 1 == 1 and last.value in ("undefined", "null")):
                        add("RV", first, "undefined", "return value -> undefined", first.start, last.end)
            elif v in ("if", "while") and nxt is not None and nxt.value == "(":
                close = _match(sig, i + 1)
                if close is not None and close > i + 2:
                    a, b = sig[i + 2], sig[close - 1]
                    sites.append(JSSite("NEGC", t.line, (a.start, b.end, f"!({src[a.start:b.end]})"),
                                        f"negated `{v}` condition", src[a.start:b.end],
                                        f"!({src[a.start:b.end]})"))
    return sites


def _expr_end(sig: Sequence[Token], i: int) -> Optional[int]:
    """Index after the expression that starts at ``sig[i]`` (stops at ; , } or a new line at depth 0)."""
    depth = 0
    start_line = sig[i].line if i < len(sig) else 0
    j = i
    while j < len(sig):
        t = sig[j]
        if t.kind == "punct" and t.value in ("(", "[", "{"):
            depth += 1
        elif t.kind == "punct" and t.value in (")", "]", "}"):
            if depth == 0:
                return j
            depth -= 1
        elif depth == 0 and t.kind == "punct" and t.value in (";", ","):
            return j
        elif depth == 0 and t.line != start_line and j > i:
            prev = sig[j - 1]
            if not (prev.kind == "punct" and prev.value not in (")", "]", "}")):
                return j
        j += 1
    return j
