"""Scope-aware, text-preserving identifier renaming (owner F5).

Python: module-level functions / classes / variables, function parameters and locals are renamed
consistently across workspace, reference and hidden tests:

* uses are resolved through ``import m``, ``import pkg.m as x``, ``from m import f [as g]``, relative imports,
  ``from m import *`` and ``m.f`` attribute chains; keyword arguments of calls that resolve to a renamed
  function / class constructor are renamed with its parameters;
* never renamed: builtins, keywords, dunders, ``test*`` names, imported third-party names, attributes / methods,
  pytest fixtures and test functions, names that may be looked up dynamically (string constants equal to the
  name, ``getattr``/``setattr``/``eval``/``globals``/``locals``, ``__name__``-style introspection), dataclass /
  enum / namedtuple classes, functions with unknown decorators, scopes with ``match``, nested classes,
  ``global``/``nonlocal``, local imports or f-string ``=`` debug specifiers;
* local renames are *uniform within the function subtree*: every occurrence of a name bound in the function's
  own scope is renamed (closures and shadowing stay consistent) and the new name is fresh program-wide;
* edits are applied to the original text (comments, formatting and docstrings preserved; docstrings, comments,
  ``__all__`` entries are updated), then the result is re-parsed and compared with the expected AST
  (``ast.dump`` equality) - any mismatch aborts the rename instead of emitting a broken variant.

JavaScript: declared functions / variables / parameters of source files are renamed uniformly across all JS
files with a small scanner that skips strings, template text, comments and regex literals; any name used as a
property (``.name``) or object key (``name:``) is never renamed.
"""
from __future__ import annotations

import ast
import io
import random
import re
import tokenize
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from ._common import (BUILTIN_NAMES, KEYWORDS, Edit, EditConflict, Locator, TaskFiles, apply_edits, docstring_node,
                      is_js, is_py, is_test_path, module_name, parse_py, replace_identifiers)
from ._names import fresh, propose_opaque, propose_synonym

DYNAMIC_CALLS = {"getattr", "setattr", "hasattr", "delattr", "globals", "vars", "eval", "exec", "__import__",
                 "import_module", "locals"}
SCOPE_BREAKERS = {"locals", "vars", "eval", "exec", "globals"}
INTROSPECTION_ATTRS = {"__name__", "__qualname__", "__code__", "__wrapped__", "__defaults__", "__kwdefaults__",
                       "__signature__", "__dict__"}
SAFE_DECORATORS = {"staticmethod", "classmethod", "property", "lru_cache", "cache", "cached_property",
                   "abstractmethod", "setter", "getter", "deleter", "wraps", "total_ordering", "contextmanager"}
SPECIAL_CLASS_MARKERS = {"dataclass", "dataclasses", "Enum", "IntEnum", "StrEnum", "Flag", "IntFlag", "NamedTuple",
                         "namedtuple", "TypedDict", "BaseModel", "attr", "attrs", "define", "frozen", "Exception"}


class RenameError(RuntimeError):
    pass


# =========================================================================== Python: facts


@dataclass
class _Version:
    path: str
    role: str
    text: str
    tree: ast.Module


@dataclass
class _Module:
    path: str
    modname: str
    is_test: bool
    is_init: bool
    versions: List[_Version] = field(default_factory=list)


def _decorator_names(node: ast.AST) -> List[str]:
    out = []
    for d in getattr(node, "decorator_list", []):
        target = d.func if isinstance(d, ast.Call) else d
        if isinstance(target, ast.Name):
            out.append(target.id)
        elif isinstance(target, ast.Attribute):
            out.append(target.attr)
            if isinstance(target.value, ast.Name):
                out.append(target.value.id)
    return out


def _base_names(node: ast.ClassDef) -> List[str]:
    out = []
    for b in list(node.bases) + [k.value for k in node.keywords]:
        for n in ast.walk(b):
            if isinstance(n, ast.Name):
                out.append(n.id)
            elif isinstance(n, ast.Attribute):
                out.append(n.attr)
    return out


def _own_scope_nodes(func: ast.AST) -> Iterable[ast.AST]:
    """Nodes in ``func``'s own scope (not inside nested functions / lambdas / comprehensions / classes)."""
    stack = list(ast.iter_child_nodes(func))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # the def name binds in our scope; decorators/defaults evaluate in our scope too
            stack.extend(node.decorator_list)
            if not isinstance(node, ast.ClassDef):
                stack.extend(d for d in node.args.defaults + node.args.kw_defaults if d is not None)
            continue
        if isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            if isinstance(node, ast.Lambda):
                stack.extend(d for d in node.args.defaults + node.args.kw_defaults if d is not None)
            else:
                stack.append(node.generators[0].iter)
            continue
        stack.extend(ast.iter_child_nodes(node))


def _target_names(target: ast.AST) -> List[str]:
    out = []
    for n in ast.walk(target):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            out.append(n.id)
    return out


def _bound_in_own_scope(func: ast.AST) -> Set[str]:
    bound: Set[str] = set()
    for node in _own_scope_nodes(func):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                bound.add((a.asname or a.name).split(".")[0])
    return bound


def _params(func: ast.AST) -> List[Tuple[str, str]]:
    """``[(name, kind)]`` with kind in posonly|normal|kwonly|var."""
    a = func.args
    out = [(x.arg, "posonly") for x in a.posonlyargs] + [(x.arg, "normal") for x in a.args]
    if a.vararg:
        out.append((a.vararg.arg, "var"))
    out += [(x.arg, "kwonly") for x in a.kwonlyargs]
    if a.kwarg:
        out.append((a.kwarg.arg, "var"))
    return out


def _fstring_debug_names(tree: ast.AST) -> Set[str]:
    out: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            vals = node.values
            for i in range(1, len(vals)):
                prev, cur = vals[i - 1], vals[i]
                if isinstance(prev, ast.Constant) and isinstance(prev.value, str) and prev.value.rstrip().endswith("=") \
                        and isinstance(cur, ast.FormattedValue):
                    for n in ast.walk(cur.value):
                        if isinstance(n, ast.Name):
                            out.add(n.id)
    return out


def _docstring_ids(tree: ast.Module) -> Set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            d = docstring_node(node)
            if d is not None:
                ids.add(id(d))
    return ids


def _all_list_ids(tree: ast.Module) -> Set[int]:
    ids = set()
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets) and node.value is not None:
                for n in ast.walk(node.value):
                    if isinstance(n, ast.Constant) and isinstance(n.value, str):
                        ids.add(id(n))
    return ids


# =========================================================================== Python: module bindings


def _resolve_from(importer: _Module, node: ast.ImportFrom) -> Optional[str]:
    if node.level == 0:
        return node.module
    parts = importer.modname.split(".") if importer.modname else []
    if not importer.is_init:
        parts = parts[:-1]
    up = node.level - 1
    if up > len(parts):
        return None
    base = parts[:len(parts) - up]
    if node.module:
        base = base + node.module.split(".")
    return ".".join(base)


@dataclass
class _Bindings:
    names: Dict[str, Tuple[str, str]] = field(default_factory=dict)   # local -> (module, original name)
    modules: Dict[str, str] = field(default_factory=dict)              # local -> module name
    star: List[str] = field(default_factory=list)


def _bindings(mod: _Module, tree: ast.Module, local_modules: Set[str]) -> _Bindings:
    b = _Bindings()
    packages = {m.rsplit(".", 1)[0] for m in local_modules if "." in m}
    packages |= {".".join(m.split(".")[:i]) for m in local_modules for i in range(1, len(m.split(".")))}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    if a.name in local_modules or a.name in packages:
                        b.modules[a.asname] = a.name
                else:
                    top = a.name.split(".")[0]
                    if top in local_modules or top in packages:
                        b.modules[top] = top
        elif isinstance(node, ast.ImportFrom):
            src = _resolve_from(mod, node)
            if src is None:
                continue
            for a in node.names:
                if a.name == "*":
                    if src in local_modules:
                        b.star.append(src)
                    continue
                sub = f"{src}.{a.name}" if src else a.name
                local = a.asname or a.name
                if sub in local_modules or sub in packages:
                    b.modules[local] = sub
                elif src in local_modules:
                    b.names[local] = (src, a.name)
    return b


def _attr_chain(node: ast.Attribute) -> Optional[List[str]]:
    parts = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not isinstance(cur, ast.Name):
        return None
    parts.append(cur.id)
    return list(reversed(parts))


def _resolve_attr(node: ast.Attribute, b: _Bindings, local_modules: Set[str]) -> Optional[Tuple[str, str]]:
    """``m.f`` / ``pkg.m.f`` -> (module, f) when the chain resolves to a local module."""
    chain = _attr_chain(node)
    if not chain or chain[0] not in b.modules:
        return None
    cur = b.modules[chain[0]]
    for part in chain[1:-1]:
        cand = f"{cur}.{part}"
        if cand in local_modules or any(m.startswith(cand + ".") for m in local_modules):
            cur = cand
        else:
            return None
    return (cur, chain[-1]) if cur in local_modules else None


# =========================================================================== Python: planning


@dataclass
class PyRenamePlan:
    global_names: Dict[str, Set[str]] = field(default_factory=dict)       # module -> renamed module-level names
    name_map: Dict[str, str] = field(default_factory=dict)                # old -> new (module-level names)
    scopes: Dict[Tuple[str, str], Set[str]] = field(default_factory=dict)  # (module, qual) -> renamed params/locals
    scope_params: Dict[Tuple[str, str], Set[str]] = field(default_factory=dict)  # renamed params per scope
    kw_params: Dict[Tuple[str, str], Set[str]] = field(default_factory=dict)     # callee key -> renamed keyword params
    local_map: Dict[str, str] = field(default_factory=dict)               # old -> new (params + locals)
    mode: str = "synonym"

    def public_map(self) -> Dict[str, str]:
        out = dict(self.name_map)
        params = set().union(*self.scope_params.values()) if self.scope_params else set()
        for p in sorted(params):
            out.setdefault(p, self.local_map[p])
        return out

    def size(self) -> int:
        return len(self.name_map) + len(self.local_map)


class _Program:
    def __init__(self, files: TaskFiles) -> None:
        self.modules: Dict[str, _Module] = {}
        for path in files.all_paths():
            if not is_py(path):
                continue
            mod = _Module(path, module_name(path), is_test_path(path), path.endswith("__init__.py"))
            for role, text in files.versions(path):
                tree = parse_py(text)
                if tree is None:
                    raise RenameError(f"cannot parse {path} ({role})")
                mod.versions.append(_Version(path, role, text, tree))
            self.modules[path] = mod
        self.local_modules = {m.modname for m in self.modules.values() if m.modname}
        self.by_modname = {m.modname: m for m in self.modules.values()}
        self.idents: Set[str] = set()
        self.str_consts: Set[str] = set()
        self.all_list_strings: Set[str] = set()
        self.locally_bound: Set[str] = set()
        self.global_decl: Set[str] = set()
        self.introspection = False
        self.dynamic = False
        self.attr_kw: Set[Tuple[str, str]] = set()     # (attr callee, keyword)
        self.unresolved_kw: Set[str] = set()           # keywords of calls not resolved to a local function
        self.resolved_calls: Dict[Tuple[str, str], List[ast.Call]] = {}
        self.value_refs: Set[Tuple[str, str]] = set()  # local defs referenced as values (not called)
        self._collect()

    def _collect(self) -> None:
        for path in sorted(self.modules):
            mod = self.modules[path]
            for part in path.replace(".py", "").split("/"):
                self.idents.add(part)
            for ver in mod.versions:
                self._collect_version(mod, ver)

    def _collect_version(self, mod: _Module, ver: _Version) -> None:
        tree = ver.tree
        doc_ids = _docstring_ids(tree)
        all_ids = _all_list_ids(tree)
        b = _bindings(mod, tree, self.local_modules)
        call_funcs: Set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                call_funcs.add(id(node.func))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                self.idents.add(node.id)
                if node.id in DYNAMIC_CALLS:
                    self.dynamic = True
            elif isinstance(node, ast.arg):
                self.idents.add(node.arg)
            elif isinstance(node, ast.Attribute):
                self.idents.add(node.attr)
                if node.attr in INTROSPECTION_ATTRS:
                    self.introspection = True
                if node.attr in DYNAMIC_CALLS:
                    self.dynamic = True
            elif isinstance(node, ast.keyword) and node.arg:
                self.idents.add(node.arg)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.idents.add(node.name)
            elif isinstance(node, ast.alias):
                self.idents.update(node.name.split("."))
                if node.asname:
                    self.idents.add(node.asname)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                self.idents.update(node.names)
                self.global_decl.update(node.names)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                self.idents.add(node.name)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) in all_ids:
                    self.all_list_strings.add(node.value)
                elif id(node) not in doc_ids:
                    self.str_consts.add(node.value)
        # locally bound names (any function scope, any depth)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                self.locally_bound.update(p for p, _ in _params(node))
                if not isinstance(node, ast.Lambda):
                    self.locally_bound |= _bound_in_own_scope(node)
            elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                for g in node.generators:
                    self.locally_bound.update(_target_names(g.target))
        # calls / keywords / value references
        top_defs = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                key = self.resolve_callee(mod, b, node.func, top_defs)
                kws = [k.arg for k in node.keywords if k.arg]
                if key is not None:
                    self.resolved_calls.setdefault(key, []).append(node)
                else:
                    self.unresolved_kw.update(kws)
                    if isinstance(node.func, ast.Attribute):
                        for k in kws:
                            self.attr_kw.add((node.func.attr, k))
            elif isinstance(node, (ast.Name, ast.Attribute)) and id(node) not in call_funcs \
                    and isinstance(getattr(node, "ctx", None), ast.Load):
                key = self.resolve_callee(mod, b, node, top_defs)
                if key is not None:
                    self.value_refs.add(key)

    def resolve_callee(self, mod: _Module, b: _Bindings, func: ast.AST, top_defs: Set[str]) -> Optional[Tuple[str, str]]:
        if isinstance(func, ast.Name):
            if func.id in b.names:
                return b.names[func.id]
            if func.id in top_defs and not mod.is_test:
                return (mod.modname, func.id)
            if func.id in top_defs and mod.is_test:
                return None
            for star in b.star:
                return (star, func.id) if func.id in self.top_names(star) else None
            return None
        if isinstance(func, ast.Attribute):
            return _resolve_attr(func, b, self.local_modules)
        return None

    def top_names(self, modname: str) -> Set[str]:
        mod = self.by_modname.get(modname)
        out: Set[str] = set()
        if mod is None:
            return out
        for ver in mod.versions:
            for n in ver.tree.body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    out.add(n.name)
                elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                    targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                    for t in targets:
                        if isinstance(t, ast.Name):
                            out.add(t.id)
        return out


def _dynamic_string_hit(name: str, strings: Set[str]) -> bool:
    for s in strings:
        if s == name or s.endswith("." + name) or s.startswith(name + "."):
            return True
    return False


def _word_in_strings(name: str, strings: Set[str]) -> bool:
    pat = re.compile(r"(?<![\w])" + re.escape(name) + r"(?![\w])")
    return any(pat.search(s) for s in strings)


def plan_python(files: TaskFiles, rng: random.Random, mode: str = "synonym",
                rename_locals: bool = True) -> Optional[PyRenamePlan]:
    try:
        prog = _Program(files)
    except RenameError:
        return None
    plan = PyRenamePlan(mode=mode)
    taken: Set[str] = set(prog.idents) | BUILTIN_NAMES | KEYWORDS
    counters = {"function": 0, "class": 0, "param": 0, "local": 0, "global": 0}

    def propose(old: str, kind: str) -> Optional[str]:
        if mode == "opaque":
            cand = propose_opaque(kind, counters[kind])
            counters[kind] += 1
        else:
            cand = propose_synonym(old, kind, rng)
        new = fresh(cand, taken) if cand else None
        if new:
            taken.add(new)
        return new

    source_mods = [m for p, m in sorted(prog.modules.items()) if not m.is_test]
    # ---------------------------------------------------------------- module-level names
    for mod in source_mods:
        defs: Dict[str, str] = {}
        unsafe: Set[str] = set()
        for ver in mod.versions:
            for node in ver.tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    defs.setdefault(node.name, "function")
                    if any(d not in SAFE_DECORATORS for d in _decorator_names(node)) or prog.introspection:
                        unsafe.add(node.name)
                elif isinstance(node, ast.ClassDef):
                    defs.setdefault(node.name, "class")
                    marks = set(_decorator_names(node)) | set(_base_names(node))
                    if prog.introspection or marks & SPECIAL_CLASS_MARKERS or _word_in_strings(node.name, prog.str_consts):
                        unsafe.add(node.name)
                elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for t in targets:
                        if isinstance(t, ast.Name):
                            defs.setdefault(t.id, "global")
                        else:
                            for n in _target_names(t):
                                unsafe.add(n)
        for name in sorted(defs):
            if name in unsafe or name.startswith("__") or name.lower().startswith("test") or name == "_":
                continue
            if name in prog.locally_bound or name in prog.global_decl:
                continue
            if _dynamic_string_hit(name, prog.str_consts):
                continue
            if name in plan.name_map:
                new = plan.name_map[name]
            else:
                new = propose(name, defs[name])
                if not new:
                    continue
                plan.name_map[name] = new
            plan.global_names.setdefault(mod.modname, set()).add(name)

    # ---------------------------------------------------------------- params + locals per scope
    if rename_locals:
        for mod in source_mods:
            scopes: Dict[str, Tuple[List[ast.AST], bool]] = {}
            for ver in mod.versions:
                for node in ver.tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        scopes.setdefault(node.name, ([], False))[0].append(node)
                    elif isinstance(node, ast.ClassDef):
                        for sub in node.body:
                            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                scopes.setdefault(f"{node.name}.{sub.name}", ([], True))[0].append(sub)
            for qual in sorted(scopes):
                funcs, is_method = scopes[qual]
                chosen, chosen_params = _plan_scope(prog, mod, qual, funcs, is_method)
                if not chosen:
                    continue
                final: Set[str] = set()
                for name in sorted(chosen):
                    if name not in plan.local_map:
                        kind = "param" if name in chosen_params else "local"
                        new = propose(name, kind)
                        if not new:
                            continue
                        plan.local_map[name] = new
                    final.add(name)
                if final:
                    plan.scopes[(mod.modname, qual)] = final
                    params = final & chosen_params
                    plan.scope_params[(mod.modname, qual)] = params
                    kw = {p for p in params if any(p in _keywordable(f) for f in funcs)}  # all versions
                    if kw:
                        if is_method and qual.endswith(".__init__"):
                            plan.kw_params[(mod.modname, qual.rsplit(".", 1)[0])] = kw
                        elif not is_method:
                            plan.kw_params[(mod.modname, qual)] = kw
    return plan if plan.size() else None


def _keywordable(func: ast.AST) -> Set[str]:
    return {p for p, k in _params(func) if k in ("normal", "kwonly")}


def _plan_scope(prog: _Program, mod: _Module, qual: str, funcs: List[ast.AST], is_method: bool
                ) -> Tuple[Set[str], Set[str]]:
    bound: Set[str] = set()
    params: Set[str] = set()
    for f in funcs:
        for node in ast.walk(f):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in SCOPE_BREAKERS:
                return set(), set()
            if isinstance(node, (ast.ClassDef, ast.Global, ast.Nonlocal)) or type(node).__name__ == "Match":
                return set(), set()
            if isinstance(node, (ast.Import, ast.ImportFrom)) and node is not f:
                return set(), set()
        ps = _params(f)
        if is_method and ps and "staticmethod" not in _decorator_names(f):
            ps = ps[1:]  # self / cls
        params.update(p for p, _ in ps)
        bound |= _bound_in_own_scope(f)
        bound.update(p for p, _ in ps)
    debug = set().union(*[_fstring_debug_names(f) for f in funcs]) if funcs else set()
    keywordable: Set[str] = set().union(*[_keywordable(f) for f in funcs])  # params added by the reference count
    if is_method:
        meth = qual.rsplit(".", 1)[1]
        cls = qual.rsplit(".", 1)[0]
        callee_key = (mod.modname, cls) if meth == "__init__" else None
        ext_attr = "__init__" if meth == "__init__" else meth
    else:
        callee_key = (mod.modname, qual)
        ext_attr = None
    starkw = False
    if callee_key is not None:
        for call in prog.resolved_calls.get(callee_key, []):
            if any(k.arg is None for k in call.keywords):
                starkw = True
    chosen: Set[str] = set()
    for name in sorted(bound):
        if name.startswith("__") or name == "_" or name.lower().startswith("test") or name in debug:
            continue
        if name in ("self", "cls") and is_method:
            continue
        if name in params and name in keywordable:
            if starkw or name in prog.str_consts:
                continue
            if ext_attr is not None and (ext_attr, name) in prog.attr_kw:
                continue
            if callee_key is None and is_method:
                pass
            if callee_key is not None and callee_key in prog.value_refs and name in prog.unresolved_kw:
                continue
        chosen.add(name)
    return chosen, chosen & params


# =========================================================================== Python: applying


class _Applier:
    def __init__(self, prog: _Program, mod: _Module, text: str, plan: PyRenamePlan) -> None:
        self.prog, self.mod, self.plan = prog, mod, plan
        self.text = text
        self.tree = ast.parse(text)
        self.loc = Locator(text)
        self.edits: List[Edit] = []
        self.events: List[Tuple[ast.AST, str, Any]] = []
        self.b = _bindings(mod, self.tree, prog.local_modules)
        self.top_defs = {n.name for n in self.tree.body
                         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        own = plan.global_names.get(mod.modname, set()) if not mod.is_test else set()
        self.gmap: Dict[str, str] = {n: plan.name_map[n] for n in own}
        for local, (src, orig) in self.b.names.items():
            if orig in plan.global_names.get(src, set()) and local == orig:
                self.gmap[local] = plan.name_map[orig]
        for star in self.b.star:
            for n in plan.global_names.get(star, set()):
                self.gmap[n] = plan.name_map[n]
        self.doc_ids = _docstring_ids(self.tree)
        self.func_spans: List[Tuple[int, int, Dict[str, str]]] = []

    # -- edit helpers
    def _edit_at(self, node: ast.AST, fld: str, old: str, new: str, lineno: int, col: int) -> None:
        start = self.loc.abs(lineno, col)
        if self.text[start:start + len(old)] != old:
            raise RenameError(f"position mismatch for {old!r} in {self.mod.path}:{lineno}")
        self.edits.append(Edit(start, start + len(old), new, old))
        self.events.append((node, fld, new))

    def _edit_search(self, node: ast.AST, fld: str, old: str, new: str, lineno: int, col: int, pattern: str) -> None:
        start = self.loc.abs(lineno, col)
        m = re.compile(pattern).search(self.text, start)
        if not m or self.text[m.start(1):m.end(1)] != old:
            raise RenameError(f"cannot locate {old!r} in {self.mod.path}:{lineno}")
        self.edits.append(Edit(m.start(1), m.end(1), new, old))
        self.events.append((node, fld, new))

    def _edit_docstring(self, const: ast.Constant, mapping: Dict[str, str]) -> None:
        if not mapping:
            return
        a, b = self.loc.node_span(const)
        raw = self.text[a:b]
        q = re.search(r"['\"]", raw)
        if not q:
            return
        prefix, body = raw[:q.start()], raw[q.start():]
        new_body = replace_identifiers(body, mapping)
        if new_body != body:
            self.edits.append(Edit(a, b, prefix + new_body, raw))
            self.events.append((const, "value", replace_identifiers(const.value, mapping)))

    # -- traversal
    def run(self) -> str:
        if self.gmap or self.plan.scopes:
            mod_doc = docstring_node(self.tree)
            if mod_doc is not None:
                self._edit_docstring(mod_doc, self.gmap)
            for node in self.tree.body:
                self._top(node)
            self._all_list()
        self._comments()
        new_text = apply_edits(self.text, self.edits)
        for node, fld, val in self.events:
            setattr(node, fld, val)
        expected = ast.dump(self.tree)
        actual = ast.dump(ast.parse(new_text))
        if expected != actual:
            raise RenameError(f"AST self-check failed for {self.mod.path}")
        return new_text

    def _scope_map(self, qual: str) -> Optional[Dict[str, str]]:
        names = self.plan.scopes.get((self.mod.modname, qual))
        if not names or self.mod.is_test:
            return None
        return {n: self.plan.local_map[n] for n in names}

    def _param_doc_map(self, qual: str) -> Dict[str, str]:
        out = dict(self.gmap)
        for p in self.plan.scope_params.get((self.mod.modname, qual), set()):
            out[p] = self.plan.local_map[p]
        return out

    def _function(self, node: ast.AST, qual: str, top_level: bool) -> None:
        active = self._scope_map(qual)
        if top_level and node.name in self.gmap:
            self._edit_search(node, "name", node.name, self.gmap[node.name], node.lineno, node.col_offset,
                              r"(?:async\s+def|def)\s+(" + re.escape(node.name) + r")\b")
        start = min([node.lineno] + [d.lineno for d in node.decorator_list])
        self.func_spans.append((start, node.end_lineno or node.lineno, self._param_doc_map(qual)))
        d = docstring_node(node)
        if d is not None:
            self._edit_docstring(d, self._param_doc_map(qual))
        for child in ast.iter_child_nodes(node):
            if child is d or (isinstance(child, ast.Expr) and child.value is d):
                continue
            self._visit(child, active)

    def _top(self, node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                self._visit(dec, None)
            self._function_body_only(node, node.name, True)
        elif isinstance(node, ast.ClassDef):
            if node.name in self.gmap:
                self._edit_search(node, "name", node.name, self.gmap[node.name], node.lineno, node.col_offset,
                                  r"class\s+(" + re.escape(node.name) + r")\b")
            d = docstring_node(node)
            if d is not None:
                self._edit_docstring(d, self.gmap)
            for part in node.decorator_list + node.bases + [k for k in node.keywords]:
                self._visit(part, None)
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for dec in sub.decorator_list:
                        self._visit(dec, None)
                    self._function_body_only(sub, f"{node.name}.{sub.name}", False)
                elif isinstance(sub, ast.Expr) and d is not None and sub.value is d:
                    continue
                else:
                    self._visit(sub, None)
        else:
            self._visit(node, None)

    def _function_body_only(self, node: ast.AST, qual: str, top_level: bool) -> None:
        # decorators already visited; visit the rest via _function but skip decorator_list
        saved = node.decorator_list
        node.decorator_list = []
        try:
            self._function(node, qual, top_level)
        finally:
            node.decorator_list = saved

    def _visit(self, node: ast.AST, active: Optional[Dict[str, str]]) -> None:
        if isinstance(node, ast.Name):
            if active and node.id in active:
                self._edit_at(node, "id", node.id, active[node.id], node.lineno, node.col_offset)
            elif node.id in self.gmap:
                self._edit_at(node, "id", node.id, self.gmap[node.id], node.lineno, node.col_offset)
            return
        if isinstance(node, ast.arg):
            if active and node.arg in active:
                self._edit_at(node, "arg", node.arg, active[node.arg], node.lineno, node.col_offset)
            if node.annotation is not None:
                self._visit(node.annotation, active)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if active and node.name in active:
                self._edit_search(node, "name", node.name, active[node.name], node.lineno, node.col_offset,
                                  r"(?:async\s+def|def)\s+(" + re.escape(node.name) + r")\b")
        if isinstance(node, ast.ExceptHandler) and node.name and active and node.name in active:
            self._edit_search(node, "name", node.name, active[node.name], node.lineno, node.col_offset,
                              r"\bas\s+(" + re.escape(node.name) + r")\b")
        if isinstance(node, ast.Call):
            key = self.prog.resolve_callee(self.mod, self.b, node.func, self.top_defs)
            kw = self.plan.kw_params.get(key) if key else None
            if kw:
                for k in node.keywords:
                    if k.arg in kw:
                        self._edit_at(k, "arg", k.arg, self.plan.local_map[k.arg], k.lineno, k.col_offset)
        if isinstance(node, ast.Attribute):
            res = _resolve_attr(node, self.b, self.prog.local_modules)
            if res and res[1] in self.plan.global_names.get(res[0], set()):
                end = self.loc.abs(node.end_lineno, node.end_col_offset)
                start = end - len(node.attr)
                if self.text[start:end] != node.attr:
                    raise RenameError(f"attribute position mismatch in {self.mod.path}:{node.lineno}")
                self.edits.append(Edit(start, end, self.plan.name_map[res[1]], node.attr))
                self.events.append((node, "attr", self.plan.name_map[res[1]]))
        if isinstance(node, ast.ImportFrom):
            src = _resolve_from(self.mod, node)
            renamed = self.plan.global_names.get(src or "", set())
            for a in node.names:
                if a.name in renamed:
                    self._edit_at(a, "name", a.name, self.plan.name_map[a.name], a.lineno, a.col_offset)
            return
        for child in ast.iter_child_nodes(node):
            self._visit(child, active)

    def _all_list(self) -> None:
        if self.mod.is_test:
            return
        for node in self.tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if not any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
                    continue
                for n in ast.walk(node.value):
                    if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value in self.gmap:
                        a, b = self.loc.node_span(n)
                        raw = self.text[a:b]
                        new_raw = raw.replace(n.value, self.gmap[n.value], 1)
                        self.edits.append(Edit(a, b, new_raw, raw))
                        self.events.append((n, "value", self.gmap[n.value]))

    def _comments(self) -> None:
        if not self.gmap and not self.func_spans:
            return
        try:
            toks = list(tokenize.generate_tokens(io.StringIO(self.text).readline))
        except (tokenize.TokenError, SyntaxError, IndentationError):
            return
        for tok in toks:
            if tok.type != tokenize.COMMENT:
                continue
            line = tok.start[0]
            mapping = self.gmap
            best = None
            for s, e, m in self.func_spans:
                if s <= line <= e and (best is None or (e - s) < (best[1] - best[0])):
                    best = (s, e, m)
            if best is not None:
                mapping = best[2]
            if not mapping:
                continue
            new = replace_identifiers(tok.string, mapping)
            if new != tok.string:
                start = self.loc.offs[line - 1] + tok.start[1]
                self.edits.append(Edit(start, start + len(tok.string), new, tok.string))


def apply_python(files: TaskFiles, plan: PyRenamePlan) -> TaskFiles:
    prog = _Program(files)
    out = files.copy()
    for path, mod in sorted(prog.modules.items()):
        for ver in mod.versions:
            new_text = _Applier(prog, mod, ver.text, plan).run()
            out.set_version(ver.role, path, new_text)
    return out


# =========================================================================== JavaScript

JS_GLOBALS = {
    "Math", "Array", "Object", "Number", "String", "Boolean", "JSON", "console", "require", "module", "exports",
    "process", "undefined", "NaN", "Infinity", "Map", "Set", "WeakMap", "Promise", "Symbol", "Date", "RegExp",
    "Error", "TypeError", "RangeError", "parseInt", "parseFloat", "isNaN", "isFinite", "globalThis", "test",
    "describe", "it", "assert", "before", "after", "beforeEach", "afterEach", "arguments", "this", "BigInt",
    "Intl", "Reflect", "Proxy", "structuredClone", "setTimeout", "clearTimeout", "Buffer", "__dirname", "__filename",
}
JS_KEYWORDS = {
    "break", "case", "catch", "class", "const", "continue", "debugger", "default", "delete", "do", "else", "export",
    "extends", "finally", "for", "function", "if", "import", "in", "instanceof", "let", "new", "return", "super",
    "switch", "this", "throw", "try", "typeof", "var", "void", "while", "with", "yield", "await", "async", "of",
    "static", "get", "set", "null", "true", "false", "from", "as",
}
_REGEX_PREV = {"(", ",", "=", ":", "[", "!", "&", "|", "?", "{", "}", ";", "+", "-", "*", "%", "<", ">", "~", "^",
               "return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "instanceof",
               "yield", "await", "&&", "||", "=>", "==", "===", "!=", "!==", "<=", ">=", "+=", "-=", "*=", "/="}


@dataclass
class JsToken:
    kind: str      # ident | punct | string | template | comment | regex | number
    start: int
    end: int
    text: str


def js_tokens(src: str) -> List[JsToken]:
    """Tokenise JavaScript enough to find identifiers outside strings / comments / regex literals.

    Template literals are split: their literal text is a ``template`` token, ``${...}`` contents are tokenised
    as code.
    """
    toks: List[JsToken] = []
    i, n = 0, len(src)
    brace_stack: List[str] = []   # "tpl" marks a ${ opened inside a template literal

    def prev_sig() -> Optional[JsToken]:
        for t in reversed(toks):
            if t.kind != "comment":
                return t
        return None

    def read_template(pos: int) -> int:
        """Read template text starting at pos (after ` or }) until ` or ${; return new pos."""
        start = pos
        while pos < n:
            c = src[pos]
            if c == "\\":
                pos += 2
                continue
            if c == "`":
                toks.append(JsToken("template", start, pos + 1, src[start:pos + 1]))
                return pos + 1
            if c == "$" and pos + 1 < n and src[pos + 1] == "{":
                toks.append(JsToken("template", start, pos + 2, src[start:pos + 2]))
                brace_stack.append("tpl")
                return pos + 2
            pos += 1
        toks.append(JsToken("template", start, n, src[start:n]))
        return n

    while i < n:
        c = src[i]
        if c.isspace():
            i += 1
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            toks.append(JsToken("comment", i, j, src[i:j]))
            i = j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            toks.append(JsToken("comment", i, j, src[i:j]))
            i = j
            continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            toks.append(JsToken("string", i, min(j + 1, n), src[i:j + 1]))
            i = j + 1
            continue
        if c == "`":
            i = read_template(i + 1) if True else i
            # mark the opening backtick inside the template token
            toks[-1] = JsToken("template", toks[-1].start - 1 if toks[-1].start > 0 else 0, toks[-1].end,
                               src[max(toks[-1].start - 1, 0):toks[-1].end])
            continue
        if c == "}" and brace_stack and brace_stack[-1] == "tpl":
            brace_stack.pop()
            i = read_template(i + 1)
            continue
        if c == "{":
            brace_stack.append("{")
            toks.append(JsToken("punct", i, i + 1, c))
            i += 1
            continue
        if c == "}":
            if brace_stack:
                brace_stack.pop()
            toks.append(JsToken("punct", i, i + 1, c))
            i += 1
            continue
        if c.isalpha() or c in "_$":
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            toks.append(JsToken("ident", i, j, src[i:j]))
            i = j
            continue
        if c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            m = re.compile(r"0[xXbBoO][0-9a-fA-F_]+n?|\d[\d_]*(\.\d*)?([eE][+-]?\d+)?n?|\.\d+([eE][+-]?\d+)?").match(src, i)
            j = m.end() if m else i + 1
            toks.append(JsToken("number", i, j, src[i:j]))
            i = j
            continue
        if c == "/":
            p = prev_sig()
            if p is None or (p.kind == "punct" and p.text in _REGEX_PREV) or (p.kind == "ident" and p.text in _REGEX_PREV):
                j = i + 1
                in_class = False
                while j < n and src[j] != "\n":
                    if src[j] == "\\":
                        j += 2
                        continue
                    if src[j] == "[":
                        in_class = True
                    elif src[j] == "]":
                        in_class = False
                    elif src[j] == "/" and not in_class:
                        break
                    j += 1
                j += 1
                while j < n and src[j].isalpha():
                    j += 1
                toks.append(JsToken("regex", i, j, src[i:j]))
                i = j
                continue
        m = re.compile(r"===|!==|\*\*=|=>|==|!=|<=|>=|&&|\|\||\?\?|\?\.|\+\+|--|\+=|-=|\*=|/=|%=|\*\*|\.\.\.|[^\s]").match(src, i)
        tok = m.group(0)
        toks.append(JsToken("punct", i, i + len(tok), tok))
        i += len(tok)
    return toks


def _sig(toks: List[JsToken]) -> List[JsToken]:
    return [t for t in toks if t.kind != "comment"]


def _js_declared(toks: List[JsToken]) -> Set[str]:
    """Names declared by function / const / let / var / params / catch in this file."""
    sig = _sig(toks)
    out: Set[str] = set()
    for k, t in enumerate(sig):
        nxt = sig[k + 1] if k + 1 < len(sig) else None
        if t.kind == "ident" and t.text in ("function", "const", "let", "var", "class") and nxt is not None:
            if nxt.kind == "ident":
                out.add(nxt.text)
            elif nxt.text in ("{", "["):
                depth, j = 0, k + 1
                while j < len(sig):
                    if sig[j].text in ("{", "["):
                        depth += 1
                    elif sig[j].text in ("}", "]"):
                        depth -= 1
                        if depth == 0:
                            break
                    elif sig[j].kind == "ident" and depth >= 1:
                        prv = sig[j - 1].text
                        if prv in ("{", "[", ",", "..."):
                            out.add(sig[j].text)
                    j += 1
        if t.text == "(":
            # parameter list of a function declaration / expression or arrow function
            prev = sig[k - 1] if k else None
            prev2 = sig[k - 2] if k > 1 else None
            is_fn = prev is not None and (prev.text == "function" or (prev.kind == "ident" and prev2 is not None
                                                                      and prev2.text == "function"))
            depth, j = 0, k
            names: List[str] = []
            while j < len(sig):
                if sig[j].text == "(":
                    depth += 1
                elif sig[j].text == ")":
                    depth -= 1
                    if depth == 0:
                        break
                elif sig[j].kind == "ident" and depth == 1 and sig[j - 1].text in ("(", ",", "..."):
                    names.append(sig[j].text)
                j += 1
            closing_next = sig[j + 1] if j + 1 < len(sig) else None
            if is_fn or (closing_next is not None and closing_next.text == "=>"):
                out.update(names)
            if prev is not None and prev.text == "catch":
                out.update(names)
        if t.kind == "ident" and nxt is not None and nxt.text == "=>" and (k == 0 or sig[k - 1].text != "."):
            out.add(t.text)
    return out


def plan_js(files: TaskFiles, rng: random.Random, mode: str = "synonym") -> Optional[Dict[str, str]]:
    js_paths = [p for p in files.all_paths() if is_js(p)]
    if not js_paths:
        return None
    declared: Set[str] = set()
    idents: Set[str] = set()
    blocked: Set[str] = set()
    strings: Set[str] = set()
    for path in js_paths:
        for _, text in files.versions(path):
            toks = js_tokens(text)
            sig = _sig(toks)
            if not is_test_path(path):
                declared |= _js_declared(toks)
            for k, t in enumerate(sig):
                if t.kind == "ident":
                    idents.add(t.text)
                    prev = sig[k - 1] if k else None
                    nxt = sig[k + 1] if k + 1 < len(sig) else None
                    if prev is not None and prev.text in (".", "?."):
                        blocked.add(t.text)
                    if nxt is not None and nxt.text == ":":
                        blocked.add(t.text)
                    if prev is not None and prev.text in ("get", "set", "static", "class", "#"):
                        blocked.add(t.text)
                elif t.kind in ("string", "template"):
                    strings.add(t.text.strip("'\"`"))
    candidates = sorted(n for n in declared if n not in blocked and n not in JS_GLOBALS and n not in JS_KEYWORDS
                        and n not in strings and not n.startswith("__") and not n.lower().startswith("test"))
    if not candidates:
        return None
    taken = set(idents) | JS_GLOBALS | JS_KEYWORDS
    mapping: Dict[str, str] = {}
    counter = 0
    for name in candidates:
        kind = "function" if name[:1].islower() and len(name) > 3 else "local"
        cand = propose_opaque(kind, counter) if mode == "opaque" else propose_synonym(name, kind, rng)
        counter += 1
        if cand:
            cand = re.sub(r"_([a-z])", lambda m: m.group(1).upper(), cand) if "_" in cand and "_" not in name else cand
        new = fresh(cand, taken) if cand else None
        if new and new != name:
            mapping[name] = new
            taken.add(new)
    return mapping or None


def apply_js(text: str, mapping: Dict[str, str]) -> str:
    toks = js_tokens(text)
    edits: List[Edit] = []
    for t in toks:
        if t.kind == "ident" and t.text in mapping:
            edits.append(Edit(t.start, t.end, mapping[t.text], t.text))
        elif t.kind == "comment":
            new = replace_identifiers(t.text, mapping)
            if new != t.text:
                edits.append(Edit(t.start, t.end, new, t.text))
    return apply_edits(text, edits)


def rename_files(files: TaskFiles, rng: random.Random, language: str, mode: str = "synonym"
                 ) -> Optional[Tuple[TaskFiles, Dict[str, str], Dict[str, Any]]]:
    """Rename identifiers across all files. Returns (new files, prose mapping, params) or None."""
    if language == "python":
        plan = plan_python(files, rng, mode)
        if plan is None:
            return None
        try:
            out = apply_python(files, plan)
        except (RenameError, EditConflict, SyntaxError):
            return None
        params = {"mode": mode, "module_level": dict(sorted(plan.name_map.items())),
                  "params_and_locals": dict(sorted(plan.local_map.items())), "n_renamed": plan.size()}
        return out, plan.public_map(), params
    if language == "javascript":
        mapping = plan_js(files, rng, mode)
        if not mapping:
            return None
        out = files.copy()
        try:
            for path in files.all_paths():
                if not is_js(path):
                    continue
                for role, text in files.versions(path):
                    out.set_version(role, path, apply_js(text, mapping))
        except EditConflict:
            return None
        return out, mapping, {"mode": mode, "renamed": dict(sorted(mapping.items())), "n_renamed": len(mapping)}
    return None
