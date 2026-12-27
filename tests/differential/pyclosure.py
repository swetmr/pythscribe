"""THE in-repo import closure of a Python entry script (relfix r2), shared by every scratch copy that RUNS a copied
Python entry: the gate-registry drills (``scripts/gate_registry.py`` ``_py_closure`` delegates here, H5 text in
``plans/relfix_H5_PROPOSED.md`` "Round 2") and the test copies (``tests/pythscribe/strings/test_a4f_format.py``).

``closure(repo, entry)`` returns the sorted repo-relative POSIX paths of every file of ``repo`` the entry imports,
transitively (the entry included).

It is a WHITELIST with a refusal (Codex r1 SHOULD-FIX plans/relfix_H5_PROPOSED.md:73): round 1's per-module search
path ``[module dir, root, the dirs THIS module inserts]`` lost the entry's ``sys.path.insert`` one level down, and an
unresolved name was silently taken for an external module, so a helper importing ``oracle_python`` came back without
it. Here:

- the search path is ONE process-wide list, as in the interpreter: the entry's directory (unless ``isolated``, i.e.
  ``python -I``) plus every ``sys.path.insert(i, X)`` / ``sys.path.append(X)`` evaluated in ANY module of the closure,
  recomputed to a fixpoint (a later module's insertion can resolve an earlier module's import);
- every absolute import must resolve to a file of the repo on that path, or be a standard-library / installed module
  whose spec lies OUTSIDE the repo, or sit in a ``try`` whose handler catches ImportError (an optional import);
  anything else raises ClosureError naming the module, the file and the line;
- ``importlib.import_module`` / ``__import__`` / ``import_module`` with a literal name are read; with any other
  argument they are refused, as is every ``sys.path`` mutation other than ``insert``/``append`` (``extend``, slice or
  item assignment, rebinding, ``+=``), a ``sys.path`` entry the evaluator cannot evaluate, and a syntax error.

relfix r4 (owner 2026-11-11, "close the tooling fix by proxy"): the claim is that the forms in the tree TODAY are read
and the forms listed above are refused. Completeness over forms that do not occur in the tree is NOT claimed (Codex r3
findings 1, 6 and 7 are such forms in the sibling readers; plans/BACKLOG_relfix.md records them with their witnesses).

Stdlib only; no ``__main__`` guard (a library module, not a gate script).
"""
from __future__ import annotations

import ast
import importlib.util
import os
import sys
from pathlib import Path

__all__ = ["ClosureError", "closure"]

_IMPORT_FUNCS = frozenset({"import_module", "__import__"})
# relfix r3 (N1 of plans/RCA_relfix.md "Round 3"): round 2 recognised an import call by its callee's SPELLING, so an alias
# (`im = importlib.import_module; im("x")`, `from importlib import import_module as load`) was "not an import" and
# silently skipped. Every reference to an import-capable object is now resolved through the module's own import
# bindings to a qualified name; the read form is `<loader>(<literal>)` for the two import functions, and EVERY other
# reference -- an alias, the object passed as a value, a file loader -- is refused by name.
_IMPORT_QUALS = frozenset({"importlib.import_module", "importlib.__import__", "builtins.__import__", "__import__"})
_FILE_LOADER_QUALS = frozenset({"runpy.run_path", "runpy.run_module", "importlib.util.spec_from_file_location",
                                "importlib.machinery.SourceFileLoader", "importlib.machinery.SourcelessFileLoader",
                                "importlib.util.spec_from_loader", "imp.load_source", "imp.load_module"})
_IMPORT_ERRORS = frozenset({"ImportError", "ModuleNotFoundError", "Exception", "BaseException"})
_PATH_FUNCS = frozenset({"str", "Path", "PurePath", "abspath", "realpath", "resolve", "absolute", "dirname", "join",
                         "fspath", "normpath"})


_THIS_REPO = Path(__file__).resolve().parents[2]


class ClosureError(RuntimeError):
    """A Python import form the closure cannot read (fail-closed: never a silently smaller copy)."""


def _ev(node, env, here):
    """The value of a path expression over the module's own ``NAME = <expr>`` bindings, ``__file__`` = ``here``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, int)):
        return node.value
    if isinstance(node, ast.Name):
        if node.id == "__file__":
            return here
        if node.id in env:
            return env[node.id]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return Path(_ev(node.left, env, here)) / _ev(node.right, env, here)
    if isinstance(node, ast.Attribute) and node.attr == "parent":
        return Path(_ev(node.value, env, here)).parent
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "parents":
        return Path(_ev(node.value.value, env, here)).parents[_ev(node.slice, env, here)]
    if isinstance(node, ast.Call):
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
        if name in _PATH_FUNCS and not node.keywords:
            if isinstance(f, ast.Attribute) and name in ("resolve", "absolute") and not node.args:
                return Path(_ev(f.value, env, here)).resolve()
            args = [_ev(a, env, here) for a in node.args]
            if name == "dirname":
                return Path(args[0]).parent
            if name == "join":
                return Path(*args)
            if name in ("abspath", "realpath", "normpath"):
                return Path(os.path.normpath(Path(args[0]).resolve()))
            if name in ("str", "fspath"):
                return str(args[0])
            return Path(args[0])
    raise ValueError(ast.unparse(node))


def _is_sys_path(node):
    return ast.unparse(node) == "sys.path"


class _Module:
    """One parsed module: its absolute imports (name, line, optional), its relative imports (resolved names), its
    sys.path insertions (evaluated directories)."""

    def __init__(self, root: Path, rel: str):
        p = root / rel
        self.rel, self.dir = rel, p.parent
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=rel)
        except SyntaxError as e:
            raise ClosureError(f"python closure: {rel}:{e.lineno}: does not parse ({e.msg})") from None
        here = p.resolve()
        parents = {}
        for n in ast.walk(tree):
            for c in ast.iter_child_nodes(n):
                parents[c] = n
        env: dict[str, object] = {}
        self.imports: list[tuple[str, int, bool, bool]] = []     # (name, line, optional, required)
        self.inserts: list[Path] = []
        refuse = lambda n, what: ClosureError(f"python closure: {rel}:{getattr(n, 'lineno', '?')}: {what}")

        def optional(n):
            while n in parents:
                n, child = parents[n], n
                if isinstance(n, ast.Try) and child in n.body:
                    for h in n.handlers:
                        t = h.type
                        names = [] if t is None else [ast.unparse(x).split(".")[-1] for x in
                                                      (t.elts if isinstance(t, ast.Tuple) else [t])]
                        if t is None or _IMPORT_ERRORS & set(names):
                            return True
            return False

        aliases: dict[str, str] = {}        # a local name -> the qualified name it is bound to by an import
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.asname:
                        aliases[a.asname] = a.name
                    else:
                        aliases[a.name.split(".")[0]] = a.name.split(".")[0]
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                for a in n.names:
                    aliases[a.asname or a.name] = f"{n.module}.{a.name}"

        def qual(node):
            if isinstance(node, ast.Name):
                return aliases.get(node.id, node.id)
            if isinstance(node, ast.Attribute):
                base = qual(node.value)
                return f"{base}.{node.attr}" if base else None
            return None

        for n in ast.walk(tree):
            if not isinstance(n, (ast.Name, ast.Attribute)) or not isinstance(n.ctx, ast.Load):
                continue
            q = qual(n)
            if q not in _IMPORT_QUALS and q not in _FILE_LOADER_QUALS:
                continue
            par = parents.get(n)
            if q in _FILE_LOADER_QUALS:
                raise refuse(n, f"{q} loads a file the closure does not read (import the module instead)")
            if not (isinstance(par, ast.Call) and par.func is n):
                raise refuse(n, f"a reference to {q} outside a call `{q}(<literal>)` (an alias or a value) is not derivable")
            a = par.args[0] if par.args else None
            if not (isinstance(a, ast.Constant) and isinstance(a.value, str)) or par.keywords or len(par.args) != 1:
                raise refuse(n, f"{q}(...) with a non-literal module name is not derivable")
            fname = n.attr if isinstance(n, ast.Attribute) else n.id
            if fname not in _IMPORT_FUNCS:              # an aliased loader called with a literal: READ (the loop
                if a.value.startswith("."):             # below reads the two import functions by name)
                    raise refuse(n, f"{q}({a.value!r}) names a relative module (a package argument is not derivable)")
                self.imports.append((a.value, n.lineno, optional(par), True))
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                try:
                    env[n.targets[0].id] = _ev(n.value, env, here)
                except (ValueError, TypeError, IndexError, KeyError):
                    pass
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                self.imports += [(a.name, n.lineno, optional(n), True) for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.level == 0:
                self.imports.append((n.module, n.lineno, optional(n), True))
                self.imports += [(f"{n.module}.{a.name}", n.lineno, True, False) for a in n.names if a.name != "*"]
            elif isinstance(n, ast.ImportFrom):
                base = p.parent
                for _ in range(n.level - 1):
                    base = base.parent
                if not base.resolve().is_relative_to(root):
                    raise refuse(n, "a relative import that leaves the repository")
                pkg = Path(base, *(n.module.split(".") if n.module else []))
                self.imports.append((("rel", pkg), n.lineno, optional(n), True))
                self.imports += [(("rel", pkg / a.name), n.lineno, True, False) for a in n.names if a.name != "*"]
            elif isinstance(n, ast.Call):
                f = n.func
                fname = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
                if isinstance(f, ast.Attribute) and _is_sys_path(f.value):
                    if f.attr in ("insert", "append") and n.args:
                        try:
                            self.inserts.append(Path(_ev(n.args[-1], env, here)))
                        except (ValueError, TypeError, IndexError, KeyError) as e:
                            raise refuse(n, f"cannot evaluate the sys.path entry {e}") from None
                    elif f.attr in ("extend", "__setitem__", "__iadd__"):
                        raise refuse(n, f"sys.path.{f.attr}(...) is not a form the closure reads (insert/append)")
                elif fname in _IMPORT_FUNCS:
                    a = n.args[0] if n.args else None
                    if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("."):
                        raise refuse(n, f"{fname}({a.value!r}) names a relative module (a package argument is not derivable)")
                    if isinstance(a, ast.Constant) and isinstance(a.value, str) and not n.keywords and len(n.args) == 1:
                        self.imports.append((a.value, n.lineno, optional(n), True))
                    else:
                        raise refuse(n, f"{fname}(...) with a non-literal module name is not derivable")
            elif isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                tgts = n.targets if isinstance(n, ast.Assign) else [n.target]
                for t in tgts:
                    if _is_sys_path(t) or (isinstance(t, ast.Subscript) and _is_sys_path(t.value)):
                        raise refuse(n, "an assignment to sys.path is not a form the closure reads (insert/append)")


def _candidates(d: Path, parts):
    for i in range(len(parts), 0, -1):
        yield Path(d, *parts[:i]).with_suffix(".py"), i
        yield Path(d, *parts[:i], "__init__.py"), i


def _host_module_outside(top: str, root: Path) -> bool:
    if top in sys.stdlib_module_names or top in sys.builtin_module_names or top == "__main__":
        return True
    try:
        spec = importlib.util.find_spec(top)
    except (ImportError, ValueError):
        return False
    if spec is None:
        return False
    locs = [spec.origin] if spec.origin and spec.origin not in ("built-in", "frozen") else []
    locs += list(spec.submodule_search_locations or [])
    # a module the HOST finds inside the repository (the checkout this file lives in, or the closure's root) is an
    # in-repo module reached only through the host's sys.path: the scratch copy would not find it
    return not any(Path(x).resolve().is_relative_to(r) for x in locs for r in (root, _THIS_REPO))


def closure(repo, entry: str, *, isolated: bool = False) -> list[str]:
    root = Path(repo).resolve()
    entry = Path(entry).as_posix()
    if not (root / entry).is_file():
        raise ClosureError(f"python closure: entry {entry} is not a file of {root}")
    cache: dict[str, _Module] = {}
    search = [] if isolated else [(root / entry).parent.resolve()]
    while True:
        out, todo, grown, unresolved = set(), [entry], False, []
        while todo:
            rel = todo.pop()
            if rel in out:
                continue
            out.add(rel)
            m = cache.get(rel) or cache.setdefault(rel, _Module(root, rel))
            for d in m.inserts:
                d = d.resolve()
                if d not in search:
                    search.append(d)
                    grown = True
            for name, line, opt, required in m.imports:
                found = None
                if isinstance(name, tuple):           # a relative import: the package path itself
                    pkg = name[1]
                    for c in (pkg.with_suffix(".py"), pkg / "__init__.py"):
                        if c.resolve().is_file():
                            found = c.resolve()
                            break
                    label = pkg.relative_to(root).as_posix() if pkg.resolve().is_relative_to(root) else str(pkg)
                else:
                    parts, label = [x for x in name.split(".") if x], name
                    for d in search:
                        hits = [c for c, i in _candidates(d, parts) if c.is_file()]
                        if hits:
                            found = hits[0].resolve()
                            # the packages on the way are imported too
                            for i in range(1, len(parts)):
                                init = Path(d, *parts[:i], "__init__.py")
                                if init.is_file() and init.resolve().is_relative_to(root):
                                    todo.append(init.resolve().relative_to(root).as_posix())
                            break
                if found is not None and found.is_relative_to(root):
                    todo.append(found.relative_to(root).as_posix())
                    continue
                if found is not None or not required or opt:
                    continue
                if isinstance(name, tuple) or not _host_module_outside(name.split(".")[0], root):
                    unresolved.append((rel, line, label))
        if grown:               # a later module's sys.path insertion may resolve an earlier module's import: re-run
            continue
        if unresolved:
            rel, line, label = unresolved[0]
            shown = [Path(x).relative_to(root).as_posix() if Path(x).is_relative_to(root) else str(x) for x in search]
            raise ClosureError(
                f"python closure: {rel}:{line}: `import {label}` resolves to no file of the repository on the entry's "
                f"sys.path ({shown}) and is not a standard-library or installed module")
        return sorted(out)
