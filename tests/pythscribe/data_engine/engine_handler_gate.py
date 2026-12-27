"""The static half of the engine's handler gate: every value an engine handler touches is the engine's own.

The contract (`pythscribe/data/engine.py`, `pythscribe/data/remote.py`): the user's code never runs while an engine
frame is inside an `except` clause, an `except` body or a `finally` body. CPython reaches Python code from a C
operation through its OPERANDS (an attribute read: `PyObject_GetAttr` -> `slot_tp_getattr_hook` or a descriptor's
`__get__`; `hash`, `==`, `repr` / `str` / format, `__index__`, `len`, iteration, truthiness, `in`, `isinstance` on a
non-instance: `Objects/object.c`, `Objects/abstract.c`, `Objects/typeobject.c` `slot_*`), so a callee list alone can
never decide it. This module decides it by provenance: inside handler code an operation may only act on

1. constants, and module constants (a module-level name bound once, to a literal, a tuple / frozenset of literals,
   or `object()`, and never declared `global` in a function);
2. the caught exception and locals bound only to it (or to `None`), used only by binding, identity (`is`: the
   `IS_OP` pointer test), as a `raise` operand, or as the operand of `type(x)` (`type_vectorcall`: `Py_TYPE`) whose
   result goes only to `_TYPE_NAME` (`type`'s own `__name__` getset);
3. engine-owned locals: every binding of the name in its function is a constant, an identity test, a `not` / `==` /
   `!=` / `in` on owned values, the result of a call in `OWNED_RESULTS`, or the exact statement `OWNED_BINDINGS`
   records for it (each with its reason);
4. names bound at module level by an `import` (the engine's modules), the engine's own classes (as `except` clauses
   and, in `ALLOWED_IN_HANDLER`, constructors), and `self` in a method of the engine class `SELF_METHODS` names.

Every call needs an `ALLOWED_IN_HANDLER` entry (with its reason) and admitted operands; every statement must be one
of `ALLOWED_STATEMENTS`. Everything else is RED. The executed half is `engine_handler_probe.py`.
"""
from __future__ import annotations

import ast

# callee -> why it runs no user code with admitted operands
ALLOWED_IN_HANDLER = {
    "_TYPE_NAME": "type's own `__name__` getset (`Objects/typeobject.c:type_name`) copied to an exact str by str's own "
                  "`__str__` slot (`unicode_str`), both bound once at import: no metaclass or str-subclass code runs; "
                  "its operand is `type(x)`",
    "type": "one-argument type(x) returns Py_TYPE(x) (`Objects/typeobject.c:type_vectorcall`); its result is only "
            "handed to `_TYPE_NAME`",
    "_errors": "returns the engine's error-classes module (a cached import)",
    "_status._fault": "reads the test-fault knob (an os.environ str lookup checked against a frozen set)",
    "os.close": "`Modules/posixmodule.c:os_close_impl` on the exact int `os.open` returned in the same function (no "
                "`__index__` call, no audit event)",
    "self.close": "_ContentSeal's own method (a __slots__ class): closes the engine's own watch handles",
}
ARITY_IN_HANDLER = {"type": 1, "os.close": 1, "_TYPE_NAME": 1, "_errors": 0}
# `self.<method>` is admitted only in a method of the class that defines it (and no `__getattr__` / `__getattribute__`)
SELF_METHODS = {"self.close": "_ContentSeal"}
# callee -> why its result is an exact builtin (or the engine's module), so the local it is bound to is engine-owned
OWNED_RESULTS = {
    "_status._fault": "an exact str (the environment value, or '')",
    "_status_fault": "an exact str (the environment value, or '')",
    "_TYPE_NAME": "an exact str (`type_name`'s answer through `str.__str__`: `unicode_result_unchanged`, a subclass "
                  "copied by `_PyUnicode_Copy`)",
    "_errors": "the engine's error-classes module",
    "_st": "the runtime status module",
    "_st()._fault": "an exact str (the environment value, or '')",
    "_build_mod": "the engine's build-tools module (a cached import)",
    "os.open": "an exact int (`os_open_impl`: `PyLong_FromLong(fd)`)",
}
# (function, local) -> (the one statement that binds it, why its value is engine-owned)
OWNED_BINDINGS = {
    ("_type_flags_offset", "word"): ("word = ctypes.c_ulong.from_address(id(probe) + at)",
                                     "a ctypes c_ulong over the engine's own throwaway class (its `value` is a C "
                                     "getset)"),
    ("_type_flags_offset", "at"): ("for at in range(0, 48 * width, width):",
                                   "an exact int from `range` over ints"),
    ("_type_flags_offset", "flags"): ("flags, width = (probe.__flags__, ctypes.sizeof(ctypes.c_void_p))",
                                      "an exact int: `type`'s `__flags__` getset on the engine's own class"),
}
# the statement shapes a handler may contain (checked by `_Gate._stmt`)
ALLOWED_STATEMENTS = ("pass", "break", "continue", "bare raise", "raise <admitted> [from None | from <caught>]",
                      "return [<admitted>]", "<local names> = <admitted>", "<owned ctypes word>.value = <owned>",
                      "<admitted call>", "if <admitted>: ... [else: ...]", "a nested try whose handlers obey this rule")
MODULE_CALLS = ("_errors", "_st", "_build_mod")  # (each returns one of the engine's own modules: OWNED_RESULTS)
# `_TYPE_NAME`'s module-level definition, pinned (each name bound exactly once, by exactly this statement)
TYPE_NAME_DEFINITION = {
    "_TYPE_NAME_GET": "_TYPE_NAME_GET = type.__dict__['__name__'].__get__",
    "_EXACT_STR": "_EXACT_STR = str.__dict__['__str__']",
    "_TYPE_NAME": "def _TYPE_NAME(t: type) -> str:\n    return _EXACT_STR(_TYPE_NAME_GET(t))",
}
VERSION_GATE = "_route_version"
SIGNAL = "_FallBack"
BUILTINS = {"type", "None", "True", "False"}

_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _own_nodes(scope: ast.AST):
    """Every node of `scope`'s own body: not inside a nested function, lambda, class or comprehension (those bind in
    their own scope, `Python/symtable.c`), except a walrus, which binds in the enclosing function."""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        n = todo.pop()
        yield n
        if isinstance(n, _SCOPES):  # (its decorators, defaults and bases are evaluated in the enclosing scope)
            todo.extend(getattr(n, "decorator_list", []) + getattr(n, "bases", [])
                        + [k.value for k in getattr(n, "keywords", [])])
            if hasattr(n, "args"):
                todo.extend(d for d in n.args.defaults + n.args.kw_defaults if d is not None)
            continue
        if isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            todo.extend(x for x in ast.walk(n) if isinstance(x, ast.NamedExpr))
            continue
        todo.extend(ast.iter_child_nodes(n))


def _targets(t: ast.AST):
    if isinstance(t, ast.Name):
        yield t.id
    elif isinstance(t, (ast.Tuple, ast.List)):
        for e in t.elts:
            yield from _targets(e)
    elif isinstance(t, ast.Starred):
        yield from _targets(t.value)


def bindings(scope: ast.AST) -> dict[str, list[ast.AST]]:
    """name -> the nodes that bind it in `scope` (`Python/symtable.c:analyze_name`: bound anywhere in a function
    means local in all of it; `global` / `nonlocal` count as a binding here too)."""
    out: dict[str, list[ast.AST]] = {}

    def add(name, node):
        out.setdefault(name, []).append(node)
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        a = scope.args
        for p in a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]:
            add(p.arg, scope)
    for n in _own_nodes(scope):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                for name in _targets(t):
                    add(name, n)
        elif isinstance(n, (ast.AugAssign, ast.AnnAssign)) and isinstance(n.target, ast.Name):
            add(n.target.id, n)
        elif isinstance(n, (ast.For, ast.AsyncFor)):
            for name in _targets(n.target):
                add(name, n)
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            for name in _targets(n.optional_vars):
                add(name, n)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            add(n.name, n)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for al in n.names:
                add("*" if al.name == "*" else (al.asname or al.name.split(".")[0]), n)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            for name in n.names:
                add(name, n)
        elif isinstance(n, ast.Delete):
            for t in n.targets:
                for name in _targets(t):
                    add(name, n)
        elif isinstance(n, ast.NamedExpr):
            add(n.target.id, n)
        elif isinstance(n, _SCOPES) and not isinstance(n, ast.Lambda):
            add(n.name, n)
        elif isinstance(n, (ast.MatchAs, ast.MatchStar)) and n.name:
            add(n.name, n)
    return out


def _literal(v: ast.expr, consts: set) -> bool:
    """A literal value: a constant, a name of `consts`, a tuple / set / frozenset(...) / -x of literals, object()."""
    if isinstance(v, ast.Constant):
        return True
    if isinstance(v, ast.Name):
        return v.id in consts
    if isinstance(v, (ast.Tuple, ast.Set)):
        return all(_literal(e, consts) for e in v.elts)
    if isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.USub):
        return _literal(v.operand, consts)
    if isinstance(v, ast.BinOp) and isinstance(v.op, ast.BitOr):
        return _literal(v.left, consts) and _literal(v.right, consts)
    if isinstance(v, ast.Call) and not v.keywords and isinstance(v.func, ast.Name):
        if v.func.id == "object" and not v.args:
            return True
        if v.func.id == "frozenset" and len(v.args) <= 1:
            return all(_literal(a, consts) for a in v.args)
    return False


def _binding_text(b) -> str:
    """The statement that binds a name, as `OWNED_BINDINGS` records it (a `for` loop: its header line)."""
    if isinstance(b, (ast.For, ast.AsyncFor)):
        return f"for {ast.unparse(b.target)} in {ast.unparse(b.iter)}:"
    return ast.unparse(b) if isinstance(b, ast.stmt) else ""


class _Module:
    """What a module's top level binds: module constants, imported modules, classes, and `global` declarations."""

    def __init__(self, tree: ast.Module):
        self.tree = tree
        self.bound = bindings(tree)
        declared_global = {name for n in ast.walk(tree) if isinstance(n, ast.Global) for name in n.names}
        self.classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
        self.imports = {name for name, bs in self.bound.items()
                        if all(isinstance(b, (ast.Import, ast.ImportFrom)) for b in bs) and name not in declared_global}
        self.consts: set[str] = set()
        changed = True
        while changed:  # (a constant may be built from earlier constants: `A | B`)
            changed = False
            for name, bs in self.bound.items():
                if name in self.consts or name in declared_global or len(bs) != 1:
                    continue
                b = bs[0]
                value = b.value if isinstance(b, (ast.Assign, ast.AnnAssign)) else None
                if (value is not None and isinstance(b, ast.Assign) and len(b.targets) == 1
                        and isinstance(b.targets[0], ast.Name) and _literal(value, self.consts)) or (
                        isinstance(b, ast.AnnAssign) and value is not None and _literal(value, self.consts)):
                    self.consts.add(name)
                    changed = True


class _Gate(ast.NodeVisitor):
    def __init__(self, tree: ast.Module, label: str):
        self.m = _Module(tree)
        self.label = label
        self.ctx: list[str] = []  # "try" / "except" / "finally", innermost last, within the current function body
        self.fn: list[str] = []
        self.scopes: list[ast.AST] = [tree]
        self.caught: list[str | None] = []  # the names the enclosing handlers bind (`except ... as x`)
        self.problems: list[tuple[str, str, int, str]] = []
        self._binds_cache: dict[int, dict] = {}

    # ------------------------------------------------------------------ scope bookkeeping
    def _where(self):
        return ".".join(self.fn) or "<module>"

    def _bad(self, rule, node, what):
        self.problems.append((rule, self._where(), getattr(node, "lineno", 0), what))

    def _binds(self, scope):
        k = id(scope)
        if k not in self._binds_cache:
            self._binds_cache[k] = bindings(scope)
        return self._binds_cache[k]

    def _fn_scope(self):
        return self.scopes[-1]

    def _scoped(self, node, name):
        saved, saved_caught = self.ctx, self.caught
        if any(c in ("except", "finally") for c in self.ctx):
            # a def / lambda / class written INSIDE a handler is handler code that builds a function: refused
            self._bad("statement-in-handler", node, type(node).__name__)
        self.ctx, self.caught = [], []
        self.fn.append(name)
        self.scopes.append(node)
        self.generic_visit(node)
        self.scopes.pop()
        self.fn.pop()
        self.ctx, self.caught = saved, saved_caught

    def visit_FunctionDef(self, node):
        self._scoped(node, node.name)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self._scoped(node, "<lambda>")

    def visit_ClassDef(self, node):
        self._scoped(node, node.name)

    def _handling(self):
        return any(c in ("except", "finally") for c in self.ctx)

    def visit_Try(self, node):
        if self._handling():  # (a nested try inside a handler: every part of it runs while the outer is handled)
            for x in node.body + node.orelse + node.finalbody:
                self._stmt(x)
            for h in node.handlers:
                self._handler(h)
            return
        self.ctx.append("try")
        for x in node.body + node.orelse:
            self.visit(x)
        self.ctx.pop()
        self.ctx.append("finally")
        for x in node.finalbody:
            self._stmt(x)
        self.ctx.pop()
        for h in node.handlers:
            self.ctx.append("except")
            self._handler(h)
            self.ctx.pop()

    visit_TryStar = visit_Try

    def _handler(self, h: ast.ExceptHandler):
        self.caught.append(h.name)
        if h.type is not None:
            self._except_class(h.type)
        for x in h.body:
            self._stmt(x)
        self.caught.pop()

    # ------------------------------------------------------------------ the provenance of a name
    def _caught_names(self) -> set:
        """The function's caught exceptions (`except ... as x`, any handler) and the locals bound only to them, to
        `None`, or to `x if <test> else None` (memoized per function)."""
        fn = self._fn_scope()
        k = ("caught", id(fn))
        if k in self._binds_cache:
            return self._binds_cache[k]
        # Round 7 (Codex r6 B3'): by BINDING, not by spelling. A name is the caught exception only if EVERY binding of
        # it in the function (`Python/symtable.c:analyze_name`: one local) is an `except ... as` of it, an assignment
        # of a caught name or None to it (element-wise for a tuple target), or `del`; and no nested function declares
        # it nonlocal. The greatest fixed point: a name rebound to anything else (a class, a call's result, a loop
        # variable) is not caught, and neither is a name bound from it.
        binds = self._binds(fn) if not isinstance(fn, ast.Module) else {}
        out = {name for name, bs in binds.items() if bs and any(isinstance(b, ast.ExceptHandler) for b in bs)}
        out |= {c for c in self.caught if c and c not in binds}
        out |= {name for name, bs in binds.items() if bs and all(isinstance(b, ast.Assign) for b in bs)}
        changed = True
        while changed:
            changed = False
            for name in sorted(out):
                bs = binds.get(name)
                if bs is None:
                    continue
                if _nonlocal_in_nested(fn, name) or not all(self._binds_caught(b, name, out) for b in bs):
                    out.discard(name)
                    changed = True
        self._binds_cache[k] = out
        return out

    def _binds_caught(self, b, name, names) -> bool:
        """`b` binds `name` to the caught exception (a name of `names`) or None."""
        if isinstance(b, ast.ExceptHandler):
            return b.name == name
        if isinstance(b, ast.Delete):
            return True
        if not isinstance(b, ast.Assign):
            return False
        for t in b.targets:
            if not self._target_caught(t, b.value, name, names):
                return False
        return True

    def _target_caught(self, t, v, name, names) -> bool:
        if isinstance(t, ast.Name):
            return t.id != name or self._exc_value(v, names)
        if isinstance(t, (ast.Tuple, ast.List)):
            if not any(name in _targets(e) for e in t.elts):
                return True
            if not (isinstance(v, (ast.Tuple, ast.List)) and len(v.elts) == len(t.elts)
                    and not any(isinstance(e, ast.Starred) for e in t.elts)):
                return False
            return all(self._target_caught(te, ve, name, names) for te, ve in zip(t.elts, v.elts))
        return name not in _targets(t)

    _all_caught_names = _caught_names

    @staticmethod
    def _mentions(v, names):
        return any(isinstance(x, ast.Name) and x.id in names for x in ast.walk(v))

    def _exc_value(self, v, names) -> bool:
        if isinstance(v, ast.Name) and v.id in names:
            return True
        if isinstance(v, ast.Constant) and v.value is None:
            return True
        if isinstance(v, ast.IfExp):  # (its test is checked where the statement runs: `_stmt`)
            return self._exc_value(v.body, names) and self._exc_value(v.orelse, names)
        return False

    def _owned_name(self, name: str, node) -> bool:
        """An engine-owned name where it is read (rules 1, 3, 4)."""
        fn = self._fn_scope()
        if not isinstance(fn, ast.Module):
            bs = self._binds(fn).get(name)
            if bs:
                key = (getattr(fn, "name", "<lambda>"), name)
                if key in OWNED_BINDINGS:
                    want = OWNED_BINDINGS[key][0]
                    return all(_binding_text(b) == want for b in bs)
                caught = self._all_caught_names()
                return (name not in caught and not _nonlocal_in_nested(fn, name)
                        and all(self._owned_binding(b, name) for b in bs))
            for outer in reversed(self.scopes[1:-1]):  # (a closure variable: owned only if owned where it is bound)
                if isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef)) and name in self._binds(outer):
                    return False
        return name in self.m.consts or name in self.m.imports or name in self.m.classes or name in BUILTINS

    def _owned_binding(self, b, name) -> bool:
        if isinstance(b, ast.Assign) and len(b.targets) == 1 and isinstance(b.targets[0], ast.Name):
            return self._owned_expr(b.value, binding=True)
        if isinstance(b, ast.AnnAssign) and b.value is not None:
            return self._owned_expr(b.value, binding=True)
        if isinstance(b, ast.ImportFrom) and b.level > 0:  # (the engine's own package modules)
            return True
        if isinstance(b, ast.Import):
            return True
        return False

    def _call_name(self, node: ast.Call) -> str:
        return ast.unparse(node.func)

    def _owned_expr(self, v, binding=False) -> bool:
        """An expression whose value is engine-owned and whose evaluation runs no user code."""
        if isinstance(v, ast.Constant):
            return True
        if isinstance(v, ast.Name):
            return self._owned_name(v.id, v)
        if isinstance(v, (ast.Tuple, ast.List)) and not binding or isinstance(v, ast.Tuple):
            return all(self._owned_expr(e) for e in v.elts)
        if isinstance(v, ast.Compare):
            if all(isinstance(o, (ast.Is, ast.IsNot)) for o in v.ops):  # (IS_OP: a pointer test)
                return all(self._identity_operand(x) for x in [v.left, *v.comparators])
            return all(self._owned_expr(x) for x in [v.left, *v.comparators])
        if isinstance(v, ast.BoolOp):
            return all(self._owned_expr(x) for x in v.values)
        if isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.Not):
            return self._owned_expr(v.operand)
        if isinstance(v, ast.IfExp):
            return all(self._owned_expr(x) for x in (v.test, v.body, v.orelse))
        if isinstance(v, ast.JoinedStr):
            return all(isinstance(x, ast.Constant) or self._owned_expr(x) for x in v.values)
        if isinstance(v, ast.FormattedValue):
            return v.format_spec is None and v.conversion in (-1,) and self._owned_expr(v.value)
        if isinstance(v, ast.Call):
            callee = self._call_name(v)
            # (a binding: the callee decides the result's type, so the callee must be the binding the reason is
            # about -- resolved, not spelled (Codex r6 B3': a shadowed `_status_fault`); in a handler it must also be
            # admitted there)
            if callee in OWNED_RESULTS and not self._rebound(callee, self._root(v.func)):
                return binding or self._call_ok(v, quiet=True)
            return False
        if isinstance(v, ast.Attribute):  # (a module's attribute: the engine's own modules, imported or `_errors()`)
            return isinstance(v.ctx, ast.Load) and self._module_value(v.value)
        return False

    def _module_value(self, v) -> bool:
        if isinstance(v, ast.Name):
            fn = self._fn_scope()
            bs = self._binds(fn).get(v.id) if not isinstance(fn, ast.Module) else None
            if bs:
                return all(isinstance(b, ast.Assign) and isinstance(b.value, ast.Call)
                           and self._call_name(b.value) in MODULE_CALLS for b in bs) or all(
                    isinstance(b, (ast.Import, ast.ImportFrom)) for b in bs)
            return v.id in self.m.imports
        if isinstance(v, ast.Call):
            return self._call_name(v) in MODULE_CALLS and self._call_ok(v, quiet=True)
        if isinstance(v, ast.Attribute):
            return self._module_value(v.value)
        return False

    def _identity_operand(self, x) -> bool:
        if isinstance(x, ast.Name):
            return x.id in self._caught_names() or self._owned_name(x.id, x)
        return self._owned_expr(x)

    # ------------------------------------------------------------------ calls
    def _rebound(self, callee: str, root: str | None) -> bool:
        """Does `root` (a callee's first name) resolve to something other than the binding its reason is about?
        Resolved as CPython resolves it (`Python/symtable.c:analyze_name`): the innermost function scope that binds
        it (a local or a closure variable; only the engine-module patterns `X = _errors()` / `from . import X` are
        admitted there), else the module (bound exactly once, by a `def`, a class or an `import`, never declared
        `global`), else the builtins (a builtin name the module never binds)."""
        if root is None:
            return True
        if callee in SELF_METHODS:
            return not self._self_ok(callee)
        for scope in reversed([s for s in self.scopes[1:] if not isinstance(s, ast.ClassDef)]):
            bs = self._binds(scope).get(root)
            if bs or _nonlocal_in_nested(scope, root):
                return bool(_nonlocal_in_nested(scope, root)) or not (all(
                    isinstance(b, ast.Assign) and isinstance(b.value, ast.Call)
                    and self._call_name(b.value) in MODULE_CALLS for b in bs) or all(
                    isinstance(b, ast.ImportFrom) and b.level > 0 for b in bs))
        if "*" in self.m.bound:
            return True
        bs = self.m.bound.get(root)
        if bs:
            declared_global = {n for x in ast.walk(self.m.tree) if isinstance(x, ast.Global) for n in x.names}
            return not (len(bs) == 1 and isinstance(bs[0], (ast.FunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom))
                        and root not in declared_global)
        import builtins
        return not hasattr(builtins, root)

    def _self_ok(self, callee: str) -> bool:
        fn = self.scopes[-1]
        owner = self.scopes[-2] if len(self.scopes) >= 2 else None
        want = SELF_METHODS[callee]
        if not (isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(owner, ast.ClassDef)
                and owner.name == want and fn.args.args and fn.args.args[0].arg == "self"
                and [b for b in self._binds(fn).get("self", []) if b is not fn] == []):
            return False
        defined = {n.name for n in owner.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if callee.split(".", 1)[1] not in defined or defined & {"__getattr__", "__getattribute__"}:
            return False
        return not any(isinstance(c, ast.ClassDef) and any(ast.unparse(b) == want for b in c.bases)
                       for c in ast.walk(self.m.tree))

    @staticmethod
    def _root(expr):
        while True:
            if isinstance(expr, ast.Name):
                return expr.id
            if isinstance(expr, ast.Attribute):
                expr = expr.value
            elif isinstance(expr, ast.Call):
                expr = expr.func
            else:
                return None

    def _call_ok(self, node: ast.Call, quiet=False) -> bool:
        callee = self._call_name(node)
        problems = []
        if callee not in ALLOWED_IN_HANDLER:
            problems.append(("call-in-handler", callee))
        else:
            n = ARITY_IN_HANDLER.get(callee)
            if n is not None and not (len(node.args) == n and not node.keywords
                                      and not any(isinstance(a, ast.Starred) for a in node.args)):
                problems.append(("call-in-handler", callee))
            elif self._rebound(callee, self._root(node.func)):
                problems.append(("rebound-in-handler", callee))
            else:
                for a in [*node.args, *(k.value for k in node.keywords)]:
                    if not self._operand_ok(callee, a):
                        problems.append(("operand-in-handler", f"{callee}({ast.unparse(a)})"))
                if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
                    problems.append(("operand-in-handler", f"{callee}(*/**)"))
        if not quiet:
            for rule, what in problems:
                self._bad(rule, node, what)
        return not problems

    def _operand_ok(self, callee: str, a) -> bool:
        if callee == "type":  # (the caught exception, only: `Py_TYPE`)
            return isinstance(a, ast.Name) and a.id in self._caught_names()
        if callee == "_TYPE_NAME":
            return (isinstance(a, ast.Call) and self._call_name(a) == "type" and self._call_ok(a))
        if callee == "os.close":  # (every binding of the fd in the function is `os.open(...)`)
            if not isinstance(a, ast.Name):
                return False
            bs = self._binds(self._fn_scope()).get(a.id, [])
            return bool(bs) and all(isinstance(b, ast.Assign) and isinstance(b.value, ast.Call)
                                    and self._call_name(b.value) == "os.open" for b in bs)
        if isinstance(a, ast.Call):
            return self._call_ok(a)
        return self._owned_expr(a)

    # ------------------------------------------------------------------ statements
    def _except_class(self, t):
        """An except clause's class expression (it runs with the exception being matched): the engine's modules'
        attributes, builtin exception classes, the engine's own classes, `_errors()`'s attributes; tuples of them.
        The match itself is `PyErr_GivenExceptionMatches` -> `PyType_IsSubtype` (no `__subclasscheck__`)."""
        if isinstance(t, ast.Tuple):
            for e in t.elts:
                self._except_class(e)
            return
        if isinstance(t, ast.Name):
            import builtins

            if (isinstance(getattr(builtins, t.id, None), type) and t.id not in self.m.bound
                    and not any(t.id in self._binds(s) for s in self.scopes[1:])) or t.id in self.m.classes:
                return
        elif isinstance(t, ast.Attribute) and self._module_value(t.value):
            if isinstance(t.value, ast.Call):
                self._call_ok(t.value)
            return
        self._bad("except-class", t, ast.unparse(t))

    def _expr(self, v, node):
        if isinstance(v, ast.Call):
            self._call_ok(v)
            self.generic_visit_calls(v)
        elif not self._owned_expr(v):
            self._bad("operand-in-handler", node, ast.unparse(v))

    def generic_visit_calls(self, v):
        """`_VERSION_GATE` / signal rules still apply inside handler expressions."""
        for n in ast.walk(v):
            if isinstance(n, ast.Call) and self._call_name(n) == VERSION_GATE:
                self._bad("gate-in-try", n, VERSION_GATE)

    def _stmt(self, s):
        caught = self._caught_names()
        if isinstance(s, (ast.Pass, ast.Break, ast.Continue)):
            return
        if isinstance(s, ast.Raise):
            if s.exc is None:
                return
            if not (isinstance(s.exc, ast.Name) and s.exc.id in caught):
                self._expr(s.exc, s)
            if s.cause is not None and not (isinstance(s.cause, ast.Constant) and s.cause.value is None) and not (
                    isinstance(s.cause, ast.Name) and s.cause.id in caught):
                self._bad("operand-in-handler", s, ast.unparse(s.cause))
            return
        if isinstance(s, ast.Return):
            if s.value is not None and not (isinstance(s.value, ast.Name) and s.value.id in caught):
                self._expr(s.value, s)
            return
        if isinstance(s, ast.Assign):
            for t in s.targets:
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.attr == "value" and (
                        self._fn_scope_name(), t.value.id) in OWNED_BINDINGS:
                    continue
                if not all(isinstance(x, ast.Name) for x in ([t] if isinstance(t, ast.Name) else
                                                              getattr(t, "elts", [t]))):
                    self._bad("statement-in-handler", s, ast.unparse(t))
            # (a bare name is a load and a store, `LOAD_FAST` / `STORE_FAST`: no user code; its provenance is judged
            # where the bound local is used)
            if not self._exc_value(s.value, caught) and not isinstance(s.value, ast.Name):
                self._expr(s.value, s)
            for n in ast.walk(s.value):
                if isinstance(n, ast.IfExp):
                    self._expr(n.test, s)
            return
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call):
            self._call_ok(s.value)
            return
        if isinstance(s, ast.If):
            self._expr(s.test, s)
            for x in s.body + s.orelse:
                self._stmt(x)
            return
        if isinstance(s, (ast.Try, ast.TryStar)):
            for x in s.body + s.orelse + s.finalbody:
                self._stmt(x)
            for h in s.handlers:
                self._handler(h)
            return
        self._bad("statement-in-handler", s, type(s).__name__)

    def _fn_scope_name(self):
        return getattr(self._fn_scope(), "name", "<module>")

    # ------------------------------------------------------------------ the relprep3 rules (outside handlers too)
    def visit_Call(self, node):
        if self._call_name(node) == VERSION_GATE and self.ctx:
            self._bad("gate-in-try", node, VERSION_GATE)
        self.generic_visit(node)

    def visit_Raise(self, node):
        exc = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
        # the signal answers a caught exception: raised in its handler, or after it `from` the caught exception (the
        # decision moved after the handler, `raise _FallBack() from e` with `e` bound only to a caught exception)
        if exc is not None and ast.unparse(exc) == SIGNAL and "except" not in self.ctx and not (
                isinstance(node.cause, ast.Name) and node.cause.id in self._caught_names()):
            self._bad("signal-outside-handler", node, SIGNAL)
        self.generic_visit(node)


def _type_name_problems(tree: ast.Module) -> list[tuple[str, str, int, str]]:
    """`_TYPE_NAME`, where a module calls it, is `TYPE_NAME_DEFINITION` exactly: each of its three names bound once
    at module level by its pinned statement, never declared `global`, and `type` / `str` never rebound at module level
    (the getset and the slot are `type`'s and `str`'s own). (A function's own local of one of these names is that
    function's: where a handler calls `_TYPE_NAME` through it, `_rebound` refuses the call.)"""
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "_TYPE_NAME"]
    top = bindings(tree)
    if not calls and "_TYPE_NAME" not in top:
        return []
    out = []
    declared_global = {name for n in ast.walk(tree) if isinstance(n, ast.Global) for name in n.names}
    for name, want in TYPE_NAME_DEFINITION.items():
        bound = top.get(name, [])
        if not (len(bound) == 1 and isinstance(bound[0], ast.stmt) and ast.unparse(bound[0]) == want
                and not getattr(bound[0], "decorator_list", []) and name not in declared_global):
            out += [("type-name-binding", "<module>", getattr(b, "lineno", 0), name) for b in bound or [tree]]
    for builtin in ("type", "str"):
        if builtin in top:
            out.append(("type-name-binding", "<module>", top[builtin][0].lineno if hasattr(top[builtin][0], "lineno")
                        else 0, builtin))
    return out


def _nonlocal_in_nested(scope: ast.AST, name: str) -> bool:
    """A function nested in `scope` that declares `name` nonlocal (it rebinds `scope`'s local: `analyze_name`)."""
    return any(isinstance(n, ast.Nonlocal) and name in n.names for n in ast.walk(scope) if n is not scope)


def handler_problems(source: str, label: str = "engine.py") -> list[tuple[str, str, int, str]]:
    """(rule, function, line, what) for every violation of the static gate in `source`."""
    tree = ast.parse(source)
    g = _Gate(tree, label)
    g.visit(tree)
    return g.problems + _type_name_problems(tree)


def handler_callees(source: str) -> set[str]:
    """Every callee written in handler code of `source` (for the allow-list's slack check)."""
    tree = ast.parse(source)
    used: set[str] = set()

    class Used(_Gate):
        def _call_ok(self, node, quiet=False):
            used.add(self._call_name(node))
            return super()._call_ok(node, quiet=True)

    Used(tree, "").visit(tree)
    return used


def handler_regions(source: str) -> list[tuple[int, int, int, str]]:
    """(first line, last line, the enclosing function's first line, kind) of every `except` clause + body and every
    `finally` body: the lines on which an engine frame is inside a handler (the executed half reads these)."""
    tree = ast.parse(source)
    out = []

    def walk(node, fn_first):
        for ch in ast.iter_child_nodes(node):
            first = fn_first
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                first = min([ch.lineno] + [d.lineno for d in getattr(ch, "decorator_list", [])])
            if isinstance(ch, (ast.Try, ast.TryStar)):
                for h in ch.handlers:
                    out.append((h.lineno, h.end_lineno, fn_first, "except"))
                if ch.finalbody:
                    out.append((ch.finalbody[0].lineno, ch.finalbody[-1].end_lineno, fn_first, "finally"))
            walk(ch, first)
    walk(tree, 0)
    return out


# ------------------------------------------------------------------ the hand-off (round 7: the exception's lifetime)
# (function, local) -> why main's OWN handler keeps the caught exception in that local past the handler: main's code,
# unchanged, so its lifetime is main's by construction (the moved sites are the ones the hand-off rule judges)
MAIN_KEEPS = {
    ("_map_polars", "unexportable"): "main's handler keeps the polars export refusal to offer it after the read",
    ("_map_polars", "export_failed"): "main's handler keeps the Arrow export failure to word the struct refusal after",
    ("_polars_row_plan", "refused"): "main's handler keeps the plan refusal, raised after the handler",
    ("_polars_row_values", "refused"): "main's handler keeps the value refusal, raised after the handler",
    ("_read_polars_rows", "shape"): "main's handler keeps the struct shape refusal, offered after the read",
    ("_replay_scalar", "got"): "main's D-M3-3 scalar replay returns the oracle's own exception (backlog: no clearing)",
    ("_rerun_row.rerun", "got"): "main's D-M3-3 row replay returns the oracle's own exception (backlog: no clearing)",
    ("Shipment.kernel", "err"): "main's remote kernel keeps the worker's refusal to raise it after the handler",
}


def _clears(stmts, name: str) -> bool:
    """`stmts` (a `finally` body) assigns None to `name` (`x = None`, `x = y = None`)."""
    return any(isinstance(s, ast.Assign) and isinstance(s.value, ast.Constant) and s.value.value is None
               and any(isinstance(t, ast.Name) and t.id == name for t in s.targets) for s in stmts)


def _is_swap(s, e: str | None, x: str) -> str | None:
    """`e, x = x, None`: the hand-off's first statement; answers `e`."""
    if (isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Tuple)
            and isinstance(s.value, ast.Tuple) and len(s.targets[0].elts) == 2 == len(s.value.elts)):
        (t0, t1), (v0, v1) = s.targets[0].elts, s.value.elts
        if (isinstance(t0, ast.Name) and isinstance(t1, ast.Name) and t1.id == x and isinstance(v0, ast.Name)
                and v0.id == x and isinstance(v1, ast.Constant) and v1.value is None and (e is None or t0.id == e)):
            return t0.id
    return None


def _hands_off(rest: list, x: str) -> bool:
    """The statements after the `try` whose handler bound `x` start with the hand-off of `x`:
    `if x is not None: e, x = x, None; try: ... finally: e = None` (nothing else in the `if`), or the same two
    statements unconditionally, or `try: ... finally: x = None`."""
    if not rest:
        return False
    s = rest[0]
    if isinstance(s, ast.Try) and _clears(s.finalbody, x):
        return True
    if (isinstance(s, ast.If) and not s.orelse and isinstance(s.test, ast.Compare) and len(s.test.ops) == 1
            and isinstance(s.test.ops[0], ast.IsNot) and isinstance(s.test.left, ast.Name) and s.test.left.id == x
            and isinstance(s.test.comparators[0], ast.Constant) and s.test.comparators[0].value is None):
        body = s.body
        e = _is_swap(body[0], None, x) if body else None
        return (e is not None and len(body) == 2 and isinstance(body[1], ast.Try) and _clears(body[1].finalbody, e))
    e = _is_swap(s, None, x)
    return e is not None and len(rest) > 1 and isinstance(rest[1], ast.Try) and _clears(rest[1].finalbody, e)


def handoff_problems(source: str, label: str = "engine.py") -> list[tuple[str, str, int, str]]:
    """(rule, function, line, local) for every handler that keeps its caught exception in a local (`x = e`, a tuple
    element included) without the hand-off: the very next statement after its `try` must drop the reference on every
    exit (`_hands_off`), or the `try` itself must sit in the body of a `try` whose `finally` clears `x`. Every
    statement main's handler ran is then inside that `try`, before the clearing: the exception is held while it
    runs and released right after it, as CPython releases it at the handler's end
    (`Python/codegen.c:codegen_try_except`)."""
    tree = ast.parse(source)
    out = []

    def held(h: ast.ExceptHandler) -> set:
        names = set()
        for s in h.body:
            if isinstance(s, ast.Assign):
                for t in s.targets:
                    pairs = (zip(t.elts, s.value.elts) if isinstance(t, ast.Tuple) and isinstance(s.value, ast.Tuple)
                             and len(t.elts) == len(s.value.elts) else [(t, s.value)])
                    for tt, vv in pairs:
                        if isinstance(tt, ast.Name) and isinstance(vv, ast.Name) and vv.id == h.name:
                            names.add(tt.id)
        return names

    def walk(stmts: list, fn: str, clearing: tuple):
        for i, s in enumerate(stmts):
            if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                walk(s.body, f"{fn}.{s.name}" if fn else s.name, ())
                continue
            if isinstance(s, (ast.Try, ast.TryStar)):
                inner = clearing + tuple(n for n in {t.id for f in s.finalbody if isinstance(f, ast.Assign)
                                                       for t in f.targets if isinstance(t, ast.Name)}
                                         if _clears(s.finalbody, n))
                for h in s.handlers:
                    for x in sorted(held(h)) if h.name else []:
                        if (fn, x) in MAIN_KEEPS or x in clearing or _hands_off(stmts[i + 1:], x):
                            continue
                        out.append(("hand-off", fn, h.lineno, x))
                walk(s.body, fn, inner)
                walk(s.orelse, fn, clearing)
                walk(s.finalbody, fn, clearing)
                for h in s.handlers:
                    walk(h.body, fn, clearing)
                continue
            for field in ("body", "orelse"):
                sub = getattr(s, field, None)
                if isinstance(sub, list) and sub and isinstance(sub[0], ast.stmt):
                    walk(sub, fn, clearing)
            if isinstance(s, ast.Match):
                for c in s.cases:
                    walk(c.body, fn, clearing)
    walk(tree.body, "", ())
    return out
