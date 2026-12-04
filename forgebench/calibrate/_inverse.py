"""FALLBACK inverse-candidate generator for :class:`HeuristicSolver`.

The real API is ``forgebench.generators.bug_ops.inverse_candidates(source)`` (owner
F2). This module is used ONLY when that import fails, and always for JavaScript
(bug_ops is Python-only). Each candidate undoes one plausible single-token bug:

- comparison / boundary: ``<`` ``<=`` ``>`` ``>=`` ``==`` ``!=`` (``===`` ``!==`` in JS)
- arithmetic: ``+`` ``-`` ``*`` ``/`` ``//`` ``%`` and augmented assignment
- logic: ``and``/``or`` (``&&``/``||``), drop ``not`` / ``!``, ``is``/``is not``, ``in``/``not in``
- literals: ``True``/``False``, integer literal +-1, dropping a ``+ 1`` / ``- 1``,
  ``range(..)`` end +-1
- library swaps: ``min``/``max``, ``any``/``all``, ``lower``/``upper``,
  ``startswith``/``endswith``, ``lstrip``/``rstrip``/``strip``, ``break``/``continue``

Edits are token-precise (formatting and comments are preserved); every Python
candidate must still parse. Output order is deterministic.
"""
from __future__ import annotations

import ast
import io
import re
import tokenize
from typing import Dict, List, Optional, Sequence, Tuple

Candidate = Tuple[str, str]          # (description, repaired_source)

PY_OP_SWAPS: Dict[str, Sequence[str]] = {
    "<": ("<=", ">"), "<=": ("<", ">="), ">": (">=", "<"), ">=": (">", "<="),
    "==": ("!=",), "!=": ("==",),
    "+": ("-",), "-": ("+",), "*": ("/", "+"), "/": ("//", "*"), "//": ("/", "%"), "%": ("//",),
    "+=": ("-=",), "-=": ("+=",), "*=": ("/=",), "/=": ("*=",), "//=": ("/=",),
}
PY_NAME_SWAPS: Dict[str, Sequence[str]] = {
    "and": ("or",), "or": ("and",), "True": ("False",), "False": ("True",),
    "min": ("max",), "max": ("min",), "any": ("all",), "all": ("any",),
    "lower": ("upper",), "upper": ("lower",), "startswith": ("endswith",), "endswith": ("startswith",),
    "lstrip": ("rstrip", "strip"), "rstrip": ("lstrip", "strip"), "strip": ("lstrip", "rstrip"),
    "break": ("continue",), "continue": ("break",), "append": ("extend",), "extend": ("append",),
    "sorted": ("reversed",), "floor": ("ceil",), "ceil": ("floor",),
}
_VALUE_END = {tokenize.NAME, tokenize.NUMBER, tokenize.STRING}
_KEYWORD_VALUES = {"True", "False", "None"}


def _offsets(source: str) -> List[int]:
    starts = [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    return starts


def _is_binary(prev: Optional[tokenize.TokenInfo]) -> bool:
    if prev is None:
        return False
    if prev.type == tokenize.NAME:
        import keyword
        return not keyword.iskeyword(prev.string) or prev.string in _KEYWORD_VALUES
    if prev.type in (tokenize.NUMBER, tokenize.STRING):
        return True
    return prev.type == tokenize.OP and prev.string in (")", "]", "}")


def _parses(src: str) -> bool:
    try:
        ast.parse(src)
        return True
    except (SyntaxError, ValueError):
        return False


def python_inverse_candidates(source: str, max_candidates: int = 600) -> List[Candidate]:
    try:
        toks = [t for t in tokenize.generate_tokens(io.StringIO(source).readline)
                if t.type not in (tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT,
                                  tokenize.NEWLINE, tokenize.ENDMARKER)]
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return []
    offs = _offsets(source)

    def pos(rc: Tuple[int, int]) -> int:
        return offs[rc[0] - 1] + rc[1]

    edits: List[Tuple[int, int, str, str]] = []      # (start, end, replacement, description)
    for i, tok in enumerate(toks):
        prev = toks[i - 1] if i else None
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        s, e = pos(tok.start), pos(tok.end)
        line = tok.start[0]
        if tok.type == tokenize.OP and tok.string in PY_OP_SWAPS:
            if tok.string in ("+", "-", "*", "/", "//", "%") and not _is_binary(prev):
                if tok.string == "-" and nxt is not None and nxt.type in (tokenize.NUMBER, tokenize.NAME):
                    edits.append((s, e, "", f"line {line}: drop unary `-` before `{nxt.string}`"))
                continue
            for rep in PY_OP_SWAPS[tok.string]:
                edits.append((s, e, rep, f"line {line}: `{tok.string}` -> `{rep}`"))
            if tok.string in ("+", "-") and nxt is not None and nxt.type == tokenize.NUMBER and nxt.string == "1":
                start = pos(prev.end) if prev is not None and prev.end[0] == tok.start[0] else s
                edits.append((start, pos(nxt.end), "", f"line {line}: drop `{tok.string} 1`"))
        elif tok.type == tokenize.NAME:
            if tok.string in PY_NAME_SWAPS:
                for rep in PY_NAME_SWAPS[tok.string]:
                    edits.append((s, e, rep, f"line {line}: `{tok.string}` -> `{rep}`"))
            if tok.string == "not":
                if prev is not None and prev.string == "is":
                    edits.append((pos(prev.end), e, "", f"line {line}: `is not` -> `is`"))
                elif nxt is not None and nxt.string == "in":
                    edits.append((s, pos(nxt.start), "", f"line {line}: `not in` -> `in`"))
                elif nxt is not None:
                    edits.append((s, pos(nxt.start), "", f"line {line}: drop `not`"))
            elif tok.string == "is" and (nxt is None or nxt.string != "not"):
                edits.append((e, e, " not", f"line {line}: `is` -> `is not`"))
            elif tok.string == "in" and (prev is None or prev.string != "not"):
                edits.append((s, s, "not ", f"line {line}: `in` -> `not in`"))
            elif tok.string == "range" and nxt is not None and nxt.string == "(":
                depth, j = 0, i + 1
                while j < len(toks):
                    if toks[j].string in ("(", "[", "{"):
                        depth += 1
                    elif toks[j].string in (")", "]", "}"):
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                if j < len(toks):
                    close = pos(toks[j].start)
                    edits.append((close, close, " + 1", f"line {line}: `range(..)` end + 1"))
                    edits.append((close, close, " - 1", f"line {line}: `range(..)` end - 1"))
        elif tok.type == tokenize.NUMBER and re.fullmatch(r"\d+", tok.string):
            val = int(tok.string)
            if val > 1000:
                continue
            neg = prev is not None and prev.string == "-" and not _is_binary(toks[i - 2] if i >= 2 else None)
            start = pos(prev.start) if neg else s
            cur = -val if neg else val
            for new in (cur + 1, cur - 1):
                edits.append((start, e, str(new), f"line {line}: `{cur}` -> `{new}`"))
    out: List[Candidate] = []
    seen = {source}
    for start, end, rep, desc in edits:
        cand = source[:start] + rep + source[end:]
        if cand in seen or not _parses(cand):
            continue
        seen.add(cand)
        out.append((desc, cand))
        if len(out) >= max_candidates:
            break
    return out


# ------------------------------------------------------------------ JavaScript

_JS_TOKEN = re.compile(
    r"(?P<comment>//[^\n]*|/\*.*?\*/)"
    r"|(?P<str>\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)"
    r"|(?P<num>\b\d+(?:\.\d+)?\b)"
    r"|(?P<name>[A-Za-z_$][\w$]*)"
    r"|(?P<op>===|!==|==|!=|<=|>=|&&|\|\||\+\+|--|\+=|-=|\*=|/=|=>|[-+*/%<>!=])",
    re.S)
JS_OP_SWAPS: Dict[str, Sequence[str]] = {
    "<": ("<=", ">"), "<=": ("<", ">="), ">": (">=", "<"), ">=": (">", "<="),
    "===": ("!==",), "!==": ("===",), "==": ("!=",), "!=": ("==",),
    "+": ("-",), "-": ("+",), "*": ("/",), "/": ("*",), "%": ("/",),
    "&&": ("||",), "||": ("&&",), "++": ("--",), "--": ("++",), "+=": ("-=",), "-=": ("+=",),
}
JS_NAME_SWAPS: Dict[str, Sequence[str]] = {
    "true": ("false",), "false": ("true",), "min": ("max",), "max": ("min",), "floor": ("ceil",),
    "ceil": ("floor",), "toLowerCase": ("toUpperCase",), "toUpperCase": ("toLowerCase",),
    "startsWith": ("endsWith",), "endsWith": ("startsWith",), "break": ("continue",), "continue": ("break",),
    "some": ("every",), "every": ("some",), "push": ("unshift",), "shift": ("pop",), "pop": ("shift",),
}


def js_inverse_candidates(source: str, max_candidates: int = 600) -> List[Candidate]:
    toks = [m for m in _JS_TOKEN.finditer(source) if m.lastgroup not in ("comment", "str")]
    edits: List[Tuple[int, int, str, str]] = []

    def line_of(idx: int) -> int:
        return source.count("\n", 0, idx) + 1

    for i, m in enumerate(toks):
        kind, text, s, e = m.lastgroup, m.group(0), m.start(), m.end()
        prev = toks[i - 1] if i else None
        binary = prev is not None and (prev.lastgroup in ("name", "num") or prev.group(0) in (")", "]"))
        if kind == "op" and text in JS_OP_SWAPS:
            if text in ("+", "-", "*", "/", "%") and not binary:
                continue
            for rep in JS_OP_SWAPS[text]:
                edits.append((s, e, rep, f"line {line_of(s)}: `{text}` -> `{rep}`"))
        elif kind == "op" and text == "!" and i + 1 < len(toks):
            edits.append((s, e, "", f"line {line_of(s)}: drop `!`"))
        elif kind == "name" and text in JS_NAME_SWAPS:
            for rep in JS_NAME_SWAPS[text]:
                edits.append((s, e, rep, f"line {line_of(s)}: `{text}` -> `{rep}`"))
        elif kind == "num" and text.isdigit() and int(text) <= 1000:
            neg = prev is not None and prev.group(0) == "-" and not (
                i >= 2 and (toks[i - 2].lastgroup in ("name", "num") or toks[i - 2].group(0) in (")", "]")))
            start = prev.start() if neg else s
            cur = -int(text) if neg else int(text)
            for new in (cur + 1, cur - 1):
                edits.append((start, e, str(new), f"line {line_of(s)}: `{cur}` -> `{new}`"))
    out: List[Candidate] = []
    seen = {source}
    for start, end, rep, desc in edits:
        cand = source[:start] + rep + source[end:]
        if cand in seen:
            continue
        seen.add(cand)
        out.append((desc, cand))
        if len(out) >= max_candidates:
            break
    return out


def inverse_candidates(source: str, language: str = "python") -> List[Candidate]:
    """FALLBACK for ``bug_ops.inverse_candidates`` (Python) plus a JavaScript variant."""
    if language == "javascript":
        return js_inverse_candidates(source)
    return python_inverse_candidates(source)
