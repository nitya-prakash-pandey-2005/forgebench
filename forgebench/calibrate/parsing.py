"""Turn a free-form LLM answer into a validated list of :class:`FileBlob` edits.

Models rarely follow an output format perfectly, so the parser accepts many styles
(each one is covered by tests/test_calibrate_parser.py):

1. ``### FILE: path`` (the requested format), ``File: path``, ``**path**``, `` `path` `` or
   ``path:`` on the line(s) just above a fenced block
2. a path in the fence info string: ```` ```python title="a.py" ````, ```` ```python:a.py ````,
   ```` ```a.py ````, ```` ```py filename=a.py ````
3. a path comment on the first line inside the block (``# a.py``, ``// a.js``)
4. a single unlabelled block when the workspace has one source file for the language,
   or a block whose top-level definitions match exactly one workspace file
5. unified diffs (```` ```diff ```` or ``---/+++/@@``), applied with context matching that
   ignores line numbers and trailing whitespace
6. partial snippets (only the changed function, or ``# ... rest unchanged``): merged
   into the original file at function / class / method level (Python AST splice;
   brace-matched function replacement for JavaScript)
7. no fences at all but the answer is code
8. ``<think>...</think>`` reasoning blocks are stripped first; CRLF / BOM normalised;
   an unterminated last fence (output cut at the token limit) is still read

Safety (anti reward hacking): paths are normalised and confined to the workspace;
test files, ``conftest.py``, pytest / tox / setup configs, ``sitecustomize.py``,
``*.pth`` and ``package.json`` are rejected; new files need an allowed extension;
per-file and file-count caps apply. Rejections are reported, never silent.
"""
from __future__ import annotations

import ast
import posixpath
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from forgebench.models import FileBlob

from ._compat import is_test_path

MAX_FILES = 30
MAX_FILE_CHARS = 300_000

LANG_EXTS = {"python": (".py",), "javascript": (".js", ".mjs", ".cjs")}
DATA_EXTS = (".json", ".txt", ".csv", ".md")
FORBIDDEN_BASENAMES = {
    "conftest.py", "sitecustomize.py", "usercustomize.py", "pytest.ini", "tox.ini", "setup.cfg",
    "pyproject.toml", "setup.py", "package.json", "package-lock.json", ".mocharc.json", ".mocharc.js",
    "jest.config.js", "babel.config.js", "noxfile.py", "manage.py",
}
FENCE_LANGS = {"python", "py", "python3", "js", "javascript", "node", "mjs", "cjs", "jsx", "ts", "typescript"}
NON_CODE_INFOS = {"bash", "sh", "shell", "console", "text", "txt", "output", "plaintext", "log", "cmd",
                  "powershell", "ps1", "json5", "markdown", "md"}

_PATH_TOKEN = r"[A-Za-z0-9_\-./\\]+\.(?:py|js|mjs|cjs|ts|json|txt|csv|md)"
_PATH_RE = re.compile(_PATH_TOKEN)
_HEADER_PATTERNS = [
    re.compile(r"^\s*#{1,6}\s*(?:\*\*)?\s*(?:file(?:name)?|path)?\s*[:\-]?\s*(?:\*\*)?\s*[`'\"*]*(?P<p>" + _PATH_TOKEN
               + r")[`'\"*]*\s*:?\s*(?:\(.*\))?\s*$", re.I),
    re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*|__)?(?:updated\s+|new\s+|modified\s+|fixed\s+)?(?:file(?:name)?|path)"
               r"\s*(?:\*\*|__)?\s*[:=]\s*(?:\*\*|__)?\s*[`'\"*]*(?P<p>" + _PATH_TOKEN + r")[`'\"*]*", re.I),
    re.compile(r"^\s*(?:[-*]\s*)?[`*_'\"]*(?P<p>" + _PATH_TOKEN + r")[`*_'\"]*\s*:?\s*$"),
]
_INFO_PATTERNS = [
    re.compile(r"(?:title|file(?:name)?|path)\s*=\s*[\"']?(?P<p>" + _PATH_TOKEN + r")[\"']?", re.I),
    re.compile(r"^[A-Za-z0-9_+\-]*:(?P<p>" + _PATH_TOKEN + r")$"),
    re.compile(r"^(?P<p>" + _PATH_TOKEN + r")$"),
    re.compile(r"^[A-Za-z0-9_+\-]+\s+(?P<p>" + _PATH_TOKEN + r")$"),
]
_FIRST_LINE_PATH = re.compile(r"^\s*(?:#|//|/\*|<!--)\s*(?:file(?:name)?|path)?\s*[:=]?\s*[`'\"]?(?P<p>"
                              + _PATH_TOKEN + r")[`'\"]?\s*(?:\*/|-->)?\s*$", re.I)
_ELLIPSIS_MARKER = re.compile(
    r"^\s*(?:#|//)\s*(?:\.\.\.|…|\[\.\.\.\]|(?:\.\.\.\s*)?(?:rest|remainder|existing|other|unchanged|same|previous)"
    r"\b.*(?:unchanged|same|here|code|above|below|before|omitted|as before)?)", re.I)
_THINK_BLOCK = re.compile(r"<(think|thinking|reasoning)>.*?</\1>", re.S | re.I)


@dataclass
class Block:
    info: str
    content: str
    header_path: Optional[str]
    info_path: Optional[str]
    line: int
    unterminated: bool = False


@dataclass
class ParseResult:
    files: List[FileBlob] = field(default_factory=list)
    style: str = "none"
    warnings: List[str] = field(default_factory=list)
    rejected: List[Dict[str, str]] = field(default_factory=list)
    merged: List[str] = field(default_factory=list)
    n_blocks: int = 0

    @property
    def ok(self) -> bool:
        return bool(self.files)

    def summary(self) -> Dict[str, object]:
        return {"style": self.style, "files": [f.path for f in self.files], "warnings": self.warnings[:10],
                "rejected": self.rejected[:10], "merged": self.merged, "n_blocks": self.n_blocks}


# ------------------------------------------------------------------ text helpers

def normalise_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    return text[1:] if text.startswith("\ufeff") else text


def strip_reasoning(text: str) -> str:
    """Drop ``<think>`` blocks; if only a closing tag is present keep what follows it."""
    lowered = text.lower()
    for tag in ("</think>", "</thinking>", "</reasoning>"):
        idx = lowered.rfind(tag)
        if idx >= 0:
            text = text[idx + len(tag):]
            lowered = text.lower()
    return _THINK_BLOCK.sub("", text)


def _ensure_newline(s: str) -> str:
    return s if s.endswith("\n") else s + "\n"


def extract_blocks(text: str) -> List[Block]:
    """Fenced code blocks with their info string and the path hinted just above them."""
    lines = text.split("\n")
    blocks: List[Block] = []
    i = 0
    fence_open = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*(.*?)\s*$")
    while i < len(lines):
        m = fence_open.match(lines[i])
        if not m:
            i += 1
            continue
        fence, info = m.group(1), m.group(2)
        if fence[0] == "`" and "`" in info:  # inline code like ```x``` on one line: not a block
            i += 1
            continue
        close = re.compile(r"^\s{0,3}" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}\s*$")
        body: List[str] = []
        j = i + 1
        while j < len(lines) and not close.match(lines[j]):
            body.append(lines[j])
            j += 1
        unterminated = j >= len(lines)
        header = _header_path(lines, i)
        blocks.append(Block(info=info, content="\n".join(body), header_path=header,
                            info_path=_info_path(info), line=i, unterminated=unterminated))
        i = j + 1
    return blocks


def _header_path(lines: Sequence[str], fence_idx: int) -> Optional[str]:
    seen = 0
    k = fence_idx - 1
    while k >= 0 and seen < 2:
        line = lines[k].strip()
        k -= 1
        if not line:
            continue
        seen += 1
        if re.match(r"^\s*(`{3,}|~{3,})", line):
            return None
        for pat in _HEADER_PATTERNS:
            m = pat.match(line)
            if m:
                return m.group("p")
        # prose ending with ':' that mentions exactly one path ("Here is the fixed `a.py`:")
        if line.endswith(":"):
            paths = _PATH_RE.findall(line)
            if len(set(paths)) == 1:
                return paths[0]
            if not paths:
                continue  # "Here is the fix:" -> look one line further up
        return None
    return None


def _info_path(info: str) -> Optional[str]:
    info = (info or "").strip().strip("{}").strip()
    if not info:
        return None
    for pat in _INFO_PATTERNS:
        m = pat.search(info)
        if m:
            return m.group("p")
    return None


def _info_lang(info: str) -> str:
    token = re.split(r"[\s:{}]", (info or "").strip().lower().lstrip("."), maxsplit=1)[0]
    return token


# ------------------------------------------------------------------ path policy

def clean_path(raw: str) -> str:
    p = (raw or "").strip().strip("`'\"*_").replace("\\", "/")
    for prefix in ("a/", "b/"):
        if p.startswith(prefix) and len(p) > 2:
            p = p[2:]
            break
    while p.startswith("./"):
        p = p[2:]
    p = p.lstrip("/")
    return posixpath.normpath(p) if p else p


class PathPolicy:
    """Decides which paths a solver may write, mapping near-misses to workspace paths."""

    def __init__(self, workspace: Sequence[FileBlob], language: str = "python", allow_tests: bool = False) -> None:
        self.workspace: Dict[str, str] = {clean_path(b.path): b.content for b in workspace}
        self.original_paths: Dict[str, str] = {clean_path(b.path): b.path for b in workspace}
        self.language = language if language in LANG_EXTS else "python"
        self.allow_tests = allow_tests

    def source_paths(self) -> List[str]:
        exts = LANG_EXTS[self.language]
        return sorted(p for p in self.workspace if p.endswith(exts) and not is_test_path(p))

    def resolve(self, raw: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """Returns ``(path, warning, rejection_reason)``; path is None when rejected."""
        p = clean_path(raw)
        if not p or p in (".", ".."):
            return None, None, "empty path"
        if re.match(r"^[A-Za-z]:", p) or p.startswith("//"):
            return None, None, "absolute path"
        if any(seg == ".." for seg in p.split("/")):
            return None, None, "path escapes the workspace"
        warn = None
        if p not in self.workspace:
            suffix_hits = [w for w in self.workspace if w.endswith("/" + p) or p.endswith("/" + w)]
            base_hits = [w for w in self.workspace if posixpath.basename(w) == posixpath.basename(p)]
            if len(suffix_hits) == 1:
                warn = f"mapped {p!r} -> {suffix_hits[0]!r}"
                p = suffix_hits[0]
            elif len(base_hits) == 1 and "/" not in p:
                warn = f"mapped {p!r} -> {base_hits[0]!r}"
                p = base_hits[0]
        reason = self._forbidden(p)
        if reason:
            return None, warn, reason
        return p, warn, None

    def _forbidden(self, p: str) -> Optional[str]:
        base = posixpath.basename(p)
        if base in FORBIDDEN_BASENAMES or base.endswith(".pth"):
            return f"{base} may change how tests run"
        if is_test_path(p) and not self.allow_tests:
            return "test files are read-only (hidden tests grade the solution)"
        if any(seg.startswith(".") for seg in p.split("/")):
            return "hidden / dot path"
        if p in self.workspace:
            return None
        allowed = LANG_EXTS[self.language] + DATA_EXTS
        if not p.endswith(allowed):
            return f"new file with disallowed extension (allowed: {', '.join(allowed)})"
        return None

    def original(self, p: str) -> Optional[str]:
        return self.workspace.get(p)

    def output_path(self, p: str) -> str:
        """Keep the workspace's own spelling of an existing path."""
        return self.original_paths.get(p, p)


# ------------------------------------------------------------------ definitions

def py_top_defs(src: str) -> Optional[Dict[str, ast.AST]]:
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError):
        return None
    return {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}


_JS_DEF = re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\("
                     r"|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function|\()"
                     r"|^\s*(?:export\s+)?class\s+([A-Za-z_$][\w$]*)", re.M)


def js_top_defs(src: str) -> List[str]:
    return [next(g for g in m.groups() if g) for m in _JS_DEF.finditer(src)]


def defined_names(src: str, language: str) -> List[str]:
    if language == "javascript":
        return js_top_defs(src)
    defs = py_top_defs(src)
    if defs is not None:
        return list(defs)
    return re.findall(r"^(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)", src, re.M)


# ------------------------------------------------------------------ unified diff

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def looks_like_diff(content: str, info: str = "") -> bool:
    if _info_lang(info) in ("diff", "patch", "udiff"):
        return True
    lines = content.split("\n")
    has_hunk = any(_HUNK.match(l) or l.startswith("@@") for l in lines)
    has_headers = any(l.startswith("--- ") for l in lines) and any(l.startswith("+++ ") for l in lines)
    return has_hunk and (has_headers or sum(1 for l in lines if l[:1] in "+-") >= 2)


def split_diff_by_file(content: str) -> List[Tuple[Optional[str], List[str]]]:
    """[(path or None, hunk lines)] from a (possibly multi-file) unified diff."""
    out: List[Tuple[Optional[str], List[str]]] = []
    cur_path: Optional[str] = None
    cur: List[str] = []
    lines = content.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            if cur:
                out.append((cur_path, cur))
            new = lines[i + 1][4:].split("\t")[0].strip()
            old = line[4:].split("\t")[0].strip()
            cur_path = new if new not in ("/dev/null", "") else old
            cur = []
            i += 2
            continue
        if line.startswith(("diff --git", "index ", "new file mode", "deleted file mode")):
            i += 1
            continue
        cur.append(line)
        i += 1
    if cur:
        out.append((cur_path, cur))
    return [(p, ls) for p, ls in out if any(l.startswith("@@") or l[:1] in "+-" for l in ls)]


def apply_unified_diff(original: str, hunk_lines: List[str]) -> Optional[str]:
    """Apply hunks by context search (line numbers ignored). None if any hunk does not apply."""
    hunks: List[List[str]] = []
    cur: Optional[List[str]] = None
    for line in hunk_lines:
        if line.startswith("@@"):
            cur = []
            hunks.append(cur)
            continue
        if cur is None:
            if line[:1] in "+- ":
                cur = []
                hunks.append(cur)
            else:
                continue
        if line.startswith("\\"):
            continue
        cur.append(line)
    src = original.split("\n")
    pos = 0
    for h in hunks:
        while h and h[-1] == "":
            h.pop()
        before: List[str] = []
        after: List[str] = []
        for l in h:
            if l.startswith("+"):
                after.append(l[1:])
            elif l.startswith("-"):
                before.append(l[1:])
            else:  # context; tolerate a dropped leading space
                ctx = l[1:] if l.startswith(" ") else l
                before.append(ctx)
                after.append(ctx)
        if not before:
            src = src[:pos] + after + src[pos:]
            pos += len(after)
            continue
        idx = _find_seq(src, before, pos)
        if idx is None:
            idx = _find_seq(src, before, 0)
        if idx is None:
            return None
        src = src[:idx] + after + src[idx + len(before):]
        pos = idx + len(after)
    return "\n".join(src)


def _find_seq(hay: List[str], needle: List[str], start: int) -> Optional[int]:
    n = len(needle)
    for norm in (lambda s: s, lambda s: s.rstrip(), lambda s: s.strip()):
        nd = [norm(x) for x in needle]
        for i in range(start, len(hay) - n + 1):
            if all(norm(hay[i + k]) == nd[k] for k in range(n)):
                return i
    return None


# ------------------------------------------------------------------ partial merge

def has_ellipsis_marker(content: str, original: Optional[str]) -> bool:
    orig_lines = set((original or "").split("\n"))
    for line in content.split("\n"):
        s = line.strip()
        if line in orig_lines:
            continue
        if _ELLIPSIS_MARKER.match(line) or s in ("...", "…", "# ...", "// ..."):
            return True
    return False


def _drop_markers(content: str, original: Optional[str]) -> str:
    orig_lines = set((original or "").split("\n"))
    keep = []
    for line in content.split("\n"):
        s = line.strip()
        if line not in orig_lines and (_ELLIPSIS_MARKER.match(line) or s in ("...", "…")):
            continue
        keep.append(line)
    return "\n".join(keep)


def _node_span(node: ast.AST) -> Tuple[int, int]:
    start = node.lineno
    for d in getattr(node, "decorator_list", []) or []:
        start = min(start, d.lineno)
    return start, node.end_lineno or node.lineno


def merge_python(original: str, snippet: str) -> Optional[str]:
    """Splice top-level defs (and methods of same-named classes) from ``snippet`` into ``original``."""
    try:
        o_tree = ast.parse(original)
        s_tree = ast.parse(snippet)
    except (SyntaxError, ValueError):
        return None
    o_lines = original.split("\n")
    s_lines = snippet.split("\n")
    edits: List[Tuple[int, int, List[str]]] = []      # (start0, end0_exclusive, new_lines)
    appended: List[str] = []
    o_defs = {n.name: n for n in o_tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}

    def seg(node: ast.AST, lines: List[str]) -> List[str]:
        a, b = _node_span(node)
        return lines[a - 1:b]

    for node in s_tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        target = o_defs.get(node.name)
        if target is None:
            appended.extend([""] + seg(node, s_lines))
            continue
        if isinstance(node, ast.ClassDef) and isinstance(target, ast.ClassDef):
            o_methods = {m.name: m for m in target.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
            s_methods = [m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
            missing = set(o_methods) - {m.name for m in s_methods}
            if missing and s_methods:  # partial class: merge method by method
                indent_new = []
                for m in s_methods:
                    tm = o_methods.get(m.name)
                    block = seg(m, s_lines)
                    if tm is not None:
                        a, b = _node_span(tm)
                        edits.append((a - 1, b, _reindent(block, _indent_of(o_lines[a - 1]))))
                    else:
                        indent_new.extend([""] + _reindent(block, _indent_of(o_lines[target.body[0].lineno - 1]))
                                          if target.body else block)
                if indent_new:
                    _, b = _node_span(target)
                    edits.append((b, b, indent_new))
                continue
        a, b = _node_span(target)
        edits.append((a - 1, b, seg(node, s_lines)))
    # imports that the snippet adds
    o_imports = {ast.unparse(n) for n in o_tree.body if isinstance(n, (ast.Import, ast.ImportFrom))}
    new_imports = [ast.unparse(n) for n in s_tree.body
                   if isinstance(n, (ast.Import, ast.ImportFrom)) and ast.unparse(n) not in o_imports]
    if not edits and not appended and not new_imports:
        return None
    for a, b, new in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        o_lines[a:b] = new
    if appended:
        main_idx = next((i for i, l in enumerate(o_lines) if l.startswith("if __name__")), None)
        if main_idx is None:
            while o_lines and o_lines[-1] == "":
                o_lines.pop()
            o_lines.extend(appended + [""])
        else:
            o_lines[main_idx:main_idx] = appended[1:] + ["", ""]
    if new_imports:
        last_imp = 0
        body = o_tree.body
        if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                and isinstance(body[0].value.value, str):
            last_imp = body[0].end_lineno or body[0].lineno   # keep the module docstring first
        for n in o_tree.body:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                last_imp = n.end_lineno or n.lineno
        # line numbers of imports precede every def, so edits above did not shift them
        o_lines[last_imp:last_imp] = new_imports
    merged = "\n".join(o_lines)
    try:
        ast.parse(merged)
    except (SyntaxError, ValueError):
        return None
    return merged


def _indent_of(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _reindent(block: List[str], indent: str) -> List[str]:
    if not block:
        return block
    cur = _indent_of(block[0])
    out = []
    for line in block:
        if line.startswith(cur):
            out.append(indent + line[len(cur):] if line.strip() else "")
        else:
            out.append(line)
    return out


def _js_function_span(src: str, name: str) -> Optional[Tuple[int, int]]:
    pat = re.compile(r"^[ \t]*(?:export\s+)?(?:async\s+)?function\s*\*?\s*" + re.escape(name) + r"\s*\("
                     r"|^[ \t]*(?:export\s+)?(?:const|let|var)\s+" + re.escape(name) + r"\s*=", re.M)
    m = pat.search(src)
    if not m:
        return None
    brace = src.find("{", m.end())
    if brace < 0:
        return None
    depth, i, n = 0, brace, len(src)
    quote: Optional[str] = None
    while i < n:
        ch = src[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
        elif src.startswith("//", i):
            nl = src.find("\n", i)
            i = n if nl < 0 else nl
            continue
        elif src.startswith("/*", i):
            end = src.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                if end < n and src[end] == ";":
                    end += 1
                return m.start(), end
        i += 1
    return None


def merge_javascript(original: str, snippet: str) -> Optional[str]:
    names = js_top_defs(snippet)
    if not names:
        return None
    out = original
    changed = False
    for name in names:
        s_span = _js_function_span(snippet, name)
        o_span = _js_function_span(out, name)
        if s_span is None:
            continue
        body = snippet[s_span[0]:s_span[1]]
        if o_span is None:
            idx = out.find("module.exports")
            out = out + "\n" + body + "\n" if idx < 0 else out[:idx] + body + "\n\n" + out[idx:]
        else:
            out = out[:o_span[0]] + body + out[o_span[1]:]
        changed = True
    return out if changed else None


def is_partial(content: str, original: Optional[str], language: str) -> bool:
    if original is None:
        return False
    if has_ellipsis_marker(content, original):
        return True
    if language == "javascript":
        if "module.exports" in original and "module.exports" not in content:
            return True
        missing = set(js_top_defs(original)) - set(js_top_defs(content))
        return bool(missing) and bool(js_top_defs(content))
    try:
        o_tree = ast.parse(original)
        n_tree = ast.parse(_drop_markers(content, original))
    except (SyntaxError, ValueError):
        return False
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    o_defs = {n.name: n for n in o_tree.body if isinstance(n, kinds)}
    n_defs = {n.name: n for n in n_tree.body if isinstance(n, kinds)}
    if set(o_defs) - set(n_defs) and n_defs:
        return True
    # only defs came back, but the original also had imports / module constants
    module_kinds = (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign)
    if (n_defs and any(isinstance(n, module_kinds) for n in o_tree.body)
            and not any(isinstance(n, module_kinds) for n in n_tree.body)):
        return True
    # same-named class missing methods of the original class
    for name, node in n_defs.items():
        target = o_defs.get(name)
        if isinstance(node, ast.ClassDef) and isinstance(target, ast.ClassDef):
            o_m = {m.name for m in target.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
            n_m = {m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
            if o_m - n_m and n_m:
                return True
    # the original's module-level statements (imports/constants) vanished entirely
    return False


# ------------------------------------------------------------------ main entry

def _looks_like_code(text: str, language: str) -> bool:
    if language == "javascript":
        return bool(re.search(r"^\s*(function |const |let |var |module\.exports|class |export )", text, re.M))
    return bool(re.search(r"^\s*(def |class |import |from \w+ import )", text, re.M))


def _strip_prose(text: str, language: str) -> str:
    lines = text.split("\n")
    start_re = (re.compile(r"^\s*(function |const |let |var |module\.exports|class |export |'use strict'|\"use strict\"|//|/\*)")
                if language == "javascript" else re.compile(r"^\s*(def |class |import |from \w+ import |@|#|\"\"\"|''')"))
    for i, line in enumerate(lines):
        if start_re.match(line):
            return "\n".join(lines[i:])
    return text


def _is_example_block(content: str, info: str) -> bool:
    lang = _info_lang(info)
    if lang in NON_CODE_INFOS:
        return True
    stripped = [l.strip() for l in content.split("\n") if l.strip()]
    if not stripped:
        return True
    if stripped[0].startswith((">>>", "$ ", "> ", "C:\\")):
        return True
    if all(l.startswith(("assert ", "print(", "console.log(", "#", "//")) for l in stripped):
        return True
    return False


def parse_response(text: str, workspace: Sequence[FileBlob], language: str = "python",
                   max_files: int = MAX_FILES, max_file_chars: int = MAX_FILE_CHARS,
                   allow_tests: bool = False) -> ParseResult:
    """Parse an LLM answer into validated file edits relative to ``workspace``.

    ``allow_tests`` is only for ``test_writing`` tasks, whose solution *is* a test file.
    """
    language = getattr(language, "value", language) or "python"
    res = ParseResult()
    policy = PathPolicy(workspace, language, allow_tests=allow_tests)
    text = strip_reasoning(normalise_text(text))
    blocks = extract_blocks(text)
    res.n_blocks = len(blocks)
    styles: List[str] = []
    planned: List[Tuple[str, str, str, bool]] = []   # (path, content, style, is_diff_applied)

    def plan(raw_path: str, content: str, style: str) -> None:
        path, warn, reason = policy.resolve(raw_path)
        if warn:
            res.warnings.append(warn)
        if reason:
            res.rejected.append({"path": clean_path(raw_path), "reason": reason})
            return
        planned.append((path, content, style, False))
        styles.append(style)

    if not blocks:
        body = text.strip()
        if body and looks_like_diff(body):
            blocks = [Block(info="diff", content=body, header_path=None, info_path=None, line=0)]
        elif body and _looks_like_code(body, language):
            blocks = [Block(info="", content=_strip_prose(body, language), header_path=None, info_path=None,
                            line=0)]
            styles.append("raw-code")

    sources = policy.source_paths()
    for blk in blocks:
        content = blk.content
        if blk.unterminated:
            res.warnings.append(f"fence opened at line {blk.line + 1} is never closed (output truncated?)")
        if looks_like_diff(content, blk.info):
            for raw_path, hunk_lines in split_diff_by_file(content):
                target = raw_path or blk.header_path or blk.info_path
                if target is None and len(sources) == 1:
                    target = sources[0]
                if target is None:
                    res.warnings.append("diff without a file path ignored")
                    continue
                path, warn, reason = policy.resolve(target)
                if warn:
                    res.warnings.append(warn)
                if reason:
                    res.rejected.append({"path": clean_path(target), "reason": reason})
                    continue
                base = policy.original(path)
                new = apply_unified_diff(base if base is not None else "", hunk_lines)
                if new is None:
                    res.warnings.append(f"diff hunk for {path} does not apply to the workspace file")
                    continue
                planned.append((path, new, "diff", True))
                styles.append("diff")
            continue
        path_hint = blk.header_path or blk.info_path
        style = "file-header" if blk.header_path else ("fence-info" if blk.info_path else "")
        first = content.split("\n", 1)[0] if content else ""
        m = _FIRST_LINE_PATH.match(first)
        if m:
            if not path_hint:
                path_hint, style = m.group("p"), "first-line-comment"
            if clean_path(m.group("p")) == clean_path(path_hint or ""):
                orig = policy.original(policy.resolve(path_hint)[0] or "")
                if orig is None or not orig.startswith(first):
                    content = content.split("\n", 1)[1] if "\n" in content else ""
        if path_hint:
            plan(path_hint, content, style)
            continue
        if _is_example_block(content, blk.info):
            continue
        lang = _info_lang(blk.info)
        if lang and lang not in FENCE_LANGS and lang not in ("",):
            res.warnings.append(f"unlabelled block with info {blk.info!r} ignored")
            continue
        if len(sources) == 1:
            plan(sources[0], content, styles.pop() if styles and styles[-1] == "raw-code" else "single-file")
            continue
        names = set(defined_names(content, language))
        scored = sorted(((len(names & set(defined_names(policy.original(p) or "", language))), p) for p in sources),
                        reverse=True)
        if names and scored and scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            plan(scored[0][1], content, "def-match")
        else:
            res.warnings.append(f"could not tell which file the block at line {blk.line + 1} belongs to")

    # apply in order: full files replace, partial snippets merge into the current state
    state: Dict[str, str] = {}
    for path, content, style, from_diff in planned:
        content = normalise_text(content)
        current = state.get(path, policy.original(path))
        if not from_diff and is_partial(content, current, language):
            merged = (merge_javascript(current or "", _drop_markers(content, current)) if language == "javascript"
                      else merge_python(current or "", _drop_markers(content, current)))
            if merged is not None:
                content = merged
                if path not in res.merged:
                    res.merged.append(path)
            else:
                res.warnings.append(f"{path}: looks partial but could not be merged; used as a whole file")
        if len(content) > max_file_chars:
            res.rejected.append({"path": path, "reason": f"file larger than {max_file_chars} chars"})
            continue
        state[path] = _ensure_newline(content.rstrip("\n")) if content.strip() else ""
    for path in list(state):
        if not state[path].strip() and policy.original(path) is None:
            res.warnings.append(f"{path}: empty new file dropped")
            del state[path]
        elif state[path] == policy.original(path) or (
                policy.original(path) is not None and state[path].rstrip() == (policy.original(path) or "").rstrip()):
            res.warnings.append(f"{path}: identical to the workspace file (no change)")
            del state[path]
    paths = list(state)
    if len(paths) > max_files:
        res.warnings.append(f"{len(paths)} files proposed; only the first {max_files} kept")
        paths = paths[:max_files]
    res.files = [FileBlob(policy.output_path(p), state[p]) for p in paths]
    if styles:
        res.style = max(set(styles), key=lambda s: (styles.count(s), -styles.index(s)))
    if res.merged:
        res.style += "+merge"
    return res
