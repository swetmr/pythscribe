#!/usr/bin/env python3
"""wasm_net: the CPython arm. Runs the module under the pinned oracle interpreter and
records, per spec call, the normalized outcome the other arms are diffed against.

    python cpython_arm.py <module.ps> <spec.json>          -> JSON {name: [outcome...]}
    python cpython_arm.py --check-fixture                   -> exit 0 iff `norm` matches
                                                               encoding_fixture.json

Normalization is TYPE-EXACT (#493a M0, F1): `norm(v, declared)` tags the ACTUAL Python type
under every declared type (`bool:True` under `int`; `int:5` / `bool:True` under `float`;
`int:1` / `float:...` under `bool`; list elements follow the same rule). The rule is the
ONE committed fixture `encoding_fixture.json`, asserted here and by the node arms, so the
sides cannot drift. An arm that collapses a value to the annotated type (the #493 class)
is therefore VISIBLE as a RED row instead of being normalized away.

Two harness levers exist for the paired controls (validation NC17), both env-driven so
`wasm_net.py --mutant / --legacy-norm` reaches every arm process:
  * WASM_NET_MUTANT=collapse-return  — the ORACLE-side mutant: CPython's value is collapsed
    to the annotated type BEFORE normalisation (what a collapsing compiler does). At M0 the
    tagged rows turn GREEN while still in the baseline (STALE); after M1 they turn RED
    (REGRESSION). Either way the ratchet exits non-zero, which the driver asserts.
  * WASM_NET_LEGACY_NORM=1           — the pre-M0 declared-type `norm` (the harness flag of
    NC17): under it the mutant changes NOTHING, which proves F1's fix is load-bearing.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import math
import os
import struct
import sys
from pathlib import Path

FIXTURE = Path(__file__).resolve().with_name("encoding_fixture.json")
MUTANT = os.environ.get("WASM_NET_MUTANT", "")
LEGACY = os.environ.get("WASM_NET_LEGACY_NORM", "") not in ("", "0")


def bits(v: float) -> str:
    if math.isnan(v):
        return "nan"
    return struct.pack("<d", v).hex()


def _kind(v) -> str:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, list):
        return "list"
    if v is None:
        return "None"
    return "other"


def norm(v, ty: str) -> str:
    """The type-exact normalisation (the ONE rule of encoding_fixture.json)."""
    if LEGACY:
        return norm_legacy(v, ty)
    k = _kind(v)
    if ty == "None":
        # Under `-> None` a returned value is a divergence; its KIND is tagged with the
        # same vocabulary the JS arm uses (list / int / float / bool / other).
        return "None" if k == "None" else "nonnull:" + k
    if k not in ("bool", "int", "float"):
        return "other:" + type(v).__name__
    if ty == "int":
        if k == "int":
            return str(v)
        if k == "bool":
            return "bool:True" if v else "bool:False"
        return "float:" + bits(v)
    if ty == "float":
        if k == "float":
            return bits(v)
        if k == "bool":
            return "bool:True" if v else "bool:False"
        return "int:" + str(v)
    if ty == "bool":
        if k == "bool":
            return "True" if v else "False"
        if k == "int":
            return "int:" + str(v)
        return "float:" + bits(v)
    raise ValueError(f"unknown declared type {ty}")


def norm_legacy(v, ty: str) -> str:
    """The pre-#493a declared-type normalisation (kept ONLY as the NC17 harness lever: it
    collapses `True` under `int` to "1" and an int under `float` to its float bits, which
    is exactly the collapse the compiler performs — so it could never see the class)."""
    if ty == "int":
        if isinstance(v, bool):
            return "1" if v else "0"
        if isinstance(v, int):
            return str(v)
        if isinstance(v, float):
            return "float:" + bits(v)
        return "other:" + type(v).__name__
    if ty == "float":
        if isinstance(v, (bool, int, float)):
            return bits(float(v))
        return "other:" + type(v).__name__
    if ty == "bool":
        if isinstance(v, bool):
            return "True" if v else "False"
        if isinstance(v, int):
            return "int:" + str(v)
        if isinstance(v, float):
            return "float:" + bits(v)
        return "other:" + type(v).__name__
    if ty == "None":
        if v is None:
            return "None"
        return "nonnull:" + (_kind(v) if _kind(v) != "None" else "other")
    raise ValueError(f"unknown declared type {ty}")


def collapse(v, ty: str):
    """The `collapse-return` ORACLE mutant: coerce CPython's value to the annotated type
    (int()/float()/bool(); list elements to the element type). A value the coercion
    refuses (int(nan), int(inf)) is left as is — the mutant models a collapsing boundary,
    not a raising one."""
    try:
        if ty == "int" and isinstance(v, (bool, int, float)):
            return int(v)
        if ty == "float" and isinstance(v, (bool, int, float)):
            return float(v)
        if ty == "bool" and isinstance(v, (bool, int, float)):
            return bool(v)
        if ty.startswith("list[") and isinstance(v, list):
            return [collapse(e, elem_type(ty)) for e in v]
    except (ValueError, OverflowError):
        return v
    return v


def elem_type(list_ty: str) -> str:
    return list_ty[len("list["):-1]


_TOKENS = {"inf": math.inf, "-inf": -math.inf, "-0.0": -0.0}


def decode_value(v):
    """Decode a wire value by its SHAPE (wasm_net.enc): a JSON bool is a bool, a decimal
    string is an int, a JSON number or a token is a float, a list decodes element-wise.
    The declared type never enters: an argument's actual type is what the call passes
    (the repr_boundary family passes a bool to an `int` param on purpose)."""
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        if v == "nan":
            # `float("nan")` is a FRESH object each time (never the `math.nan` singleton):
            # CPython's container comparison short-cuts on identity (`x is y or x == y`),
            # and identity is not a value property the compiled arms can express — the
            # oracle must speak value semantics (two distinct NaNs are unequal).
            return float("nan")
        if v in _TOKENS:
            return _TOKENS[v]
        return int(v)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, list):
        return [decode_value(e) for e in v]
    if v is None:
        return None
    raise ValueError(f"unknown wire value {v!r}")


def decode_arg(v, ty: str):
    """Kept for the callers that still pass the declared type: the decode is shape-based."""
    del ty
    return decode_value(v)


def check_fixture() -> int:
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
    bad = []
    for c in cases:
        v = decode_value(c["value"])
        if c["declared"].startswith("list["):
            got = [norm(e, elem_type(c["declared"])) for e in v]
        else:
            got = norm(v, c["declared"])
        if got != c["expect"]:
            bad.append(f"{c['declared']} {c['value']!r}: got {got!r} expected {c['expect']!r}")
    if bad:
        print("[cpython_arm] encoding fixture MISMATCH:\n  " + "\n  ".join(bad), file=sys.stderr)
        return 1
    print(f"[cpython_arm] encoding fixture OK ({len(cases)} cases)")
    return 0


# ----------------------------------------------------------------------------- G3 M0 (6): CR oracle
# Q1 (locked 2026-10-09; spine D-6, #534 R6): the reference for `**` and the `math.pow` /
# `math.exp` / `math.log` cells is the CORRECTLY-ROUNDED value. The module is executed with every
# such site rewritten to a wrapper that runs CPython's own operation FIRST (so every raise, every
# int / complex result and every special value is CPython's) and then, for a finite non-zero
# float result, substitutes the correctly-rounded value (an 80-digit `decimal` evaluation of the
# exact operands, rounded once to binary64). A host value that differs is recorded per call as
# the R6 column (`r6`: the host CPython bits), never silently dropped. WASM_NET_ORACLE=host is
# the lever that restores the host value (the paired control of the R6 rows).
import ast as _ast
import decimal as _dec

_R6: list = []
HOST_ORACLE = os.environ.get("WASM_NET_ORACLE", "") == "host"


def _cr(fn_name: str, args: tuple, host):
    if HOST_ORACLE or type(host) is not float or not math.isfinite(host) or host == 0.0:
        return host
    if not all(type(a) in (int, float) for a in args):
        return host
    ctx = _dec.Context(prec=80, Emax=10**6, Emin=-10**6)
    try:
        # CPython computes a float-valued `**` / math.* on the float-CONVERTED operands
        # (`int ** -int` is `float(a) ** float(b)`), so the CR reference is CR of that operation
        d = [_dec.Decimal(float(a)) for a in args]
        if fn_name == "pow":
            x, y = d
            if x < 0:
                if y != y.to_integral_value():
                    return host
                v = ctx.power(-x, y)
                v = -v if int(y) % 2 else v
            else:
                v = ctx.power(x, y)
        elif fn_name == "exp":
            v = ctx.exp(d[0])
        elif fn_name == "log":
            if len(d) != 1 or d[0] <= 0:
                return host
            v = ctx.ln(d[0])
        else:
            return host
        cr = float(v)
    except (_dec.DecimalException, OverflowError, ValueError):
        return host
    if not math.isfinite(cr) or cr == host or (cr == 0.0):
        return host
    _R6.append(bits(host))
    return cr


def __g3_pow(a, b):
    return _cr("pow", (a, b), a ** b)


def __g3_mpow(a, b):
    return _cr("pow", (a, b), math.pow(a, b))


def __g3_exp(a):
    return _cr("exp", (a,), math.exp(a))


def __g3_log(*a):
    return _cr("log", a, math.log(*a))


class _CRRewrite(_ast.NodeTransformer):
    MATH = {"pow": "__g3_mpow", "exp": "__g3_exp", "log": "__g3_log"}

    def __init__(self, bound: set):
        self.bound = bound  # module-level names a user binds (a shadowed `pow` / `math` is left alone)

    def visit_BinOp(self, node):
        self.generic_visit(node)
        if isinstance(node.op, _ast.Pow):
            return _ast.copy_location(_ast.Call(_ast.Name("__g3_pow", _ast.Load()), [node.left, node.right], []), node)
        return node

    def visit_AugAssign(self, node):
        self.generic_visit(node)
        t = node.target
        pure = isinstance(t, _ast.Name) or (isinstance(t, _ast.Subscript) and isinstance(t.value, _ast.Name)
                                             and isinstance(t.slice, (_ast.Constant, _ast.Name)))
        if isinstance(node.op, _ast.Pow) and pure:
            load = _ast.parse(_ast.unparse(t), mode="eval").body
            call = _ast.Call(_ast.Name("__g3_pow", _ast.Load()), [load, node.value], [])
            return _ast.copy_location(_ast.Assign([t], call), node)
        return node

    def visit_Call(self, node):
        self.generic_visit(node)
        f = node.func
        if isinstance(f, _ast.Attribute) and isinstance(f.value, _ast.Name) and f.value.id == "math"                 and f.attr in self.MATH and "math" not in self.bound:
            node.func = _ast.copy_location(_ast.Name(self.MATH[f.attr], _ast.Load()), f)
        elif isinstance(f, _ast.Name) and f.id == "pow" and "pow" not in self.bound and len(node.args) == 2 and not node.keywords:
            node.func = _ast.copy_location(_ast.Name("__g3_pow", _ast.Load()), f)
        return node


def load_cr_module(src: str):
    """Execute the module with the CR rewrite (module globals carry the wrappers)."""
    import types
    text = Path(src).read_text(encoding="utf-8")
    tree = _ast.parse(text, filename=src)
    bound = {n.name for n in _ast.walk(tree) if isinstance(n, (_ast.FunctionDef, _ast.ClassDef))}
    bound |= {t.id for n in _ast.walk(tree) if isinstance(n, (_ast.Assign, _ast.AugAssign, _ast.AnnAssign))
              for t in (n.targets if isinstance(n, _ast.Assign) else [n.target]) if isinstance(t, _ast.Name)}
    bound |= {(a.asname or a.name) for n in _ast.walk(tree) if isinstance(n, _ast.ImportFrom) for a in n.names}
    tree = _ast.fix_missing_locations(_CRRewrite(bound).visit(tree))
    mod = types.ModuleType("wasm_net_module")
    mod.__file__ = src
    mod.__dict__.update({"__g3_pow": __g3_pow, "__g3_mpow": __g3_mpow, "__g3_exp": __g3_exp, "__g3_log": __g3_log})
    sys.modules["wasm_net_module"] = mod
    exec(compile(tree, src, "exec"), mod.__dict__)
    return mod


def main() -> None:
    if sys.argv[1:] == ["--check-fixture"]:
        sys.exit(check_fixture())
    src, spec_path = sys.argv[1], sys.argv[2]
    with open(spec_path, encoding="utf-8") as fh:
        spec = json.load(fh)
    mod = load_cr_module(src)  # G3 M0 (6): the CR reference for `**` / math.pow / exp / log

    out = {}
    for name, f in spec["functions"].items():
        fn = getattr(mod, name)
        results = []
        for args in f["calls"]:
            py_args = [decode_value(a) for a in args]
            for src_i, dst in f.get("alias", []):
                py_args[dst] = py_args[src_i]  # the same list object (identity semantics)
            _R6.clear()
            try:
                r = fn(*py_args)
            except Exception as e:  # noqa: BLE001 — the exception KIND is the datum
                results.append({"kind": "err", "exc": type(e).__name__})
                continue
            if MUTANT == "collapse-return":
                r = collapse(r, f["ret"])
                for i, ty in enumerate(f["params"]):
                    if ty.startswith("list["):
                        py_args[i][:] = collapse(py_args[i], ty)
            lists = {}
            for i, ty in enumerate(f["params"]):
                if ty.startswith("list["):
                    et = elem_type(ty)
                    lists[str(i)] = [norm(e, et) for e in py_args[i]]
            row = {"kind": "ok", "value": norm(r, f["ret"]), "lists": lists}
            if _R6:
                row["r6"] = list(_R6)  # the host-CPython (UCRT/libm) bits where they differ from CR (Q1)
            results.append(row)
        out[name] = results
    sys.stdout.write(json.dumps(out))


if __name__ == "__main__":
    main()
