"""The generated edge sweep of the engine's maths rows: `math.sqrt` / `fabs` / `floor` / `ceil` / `trunc` /
`isfinite` / `isinf` / `copysign`, `round(x)`, `min` / `max`, the functions whose CPython value comes from
the C library (`math.exp` / `log` / `log2` / `log10` / `sin` / `cos` / `tan` / `asin` / `acos` / `atan` / `atan2` /
`pow`) and `**` (the operator and the two-argument builtin `pow`).

The case space is generated, never hand-picked:

    (every such row of the engine operation table, read from `pythscribe.data.engine_ops.ENGINE_OPS`)
  x (the edge catalogue of each operand class: signed zeros, subnormals, the largest and smallest magnitudes, NaN of
     both signs, infinities, values at and beside 2**31 / 2**52 / 2**53 / 2**63, halfway cases, bool and int)
  x (the access paths inside one kernel: a parameter, a local, an expression operand, a loop body, a condition)
  x (the two engine entries: `Series.map` -- an element kernel -- and `DataFrame.apply(axis=1)` -- a row kernel)

plus the compositions (`composite_cases`): every admitted call as the operand of another, over the float grid.

Every cell runs through the SHIPPED path (`engine=wasm(fallback="raise")`: the release compiler, wasmtime, pandas)
and is judged against CPython itself: the same Python function called on the same operand objects. Observables: the
value bit for bit (`struct.pack('<d')`, so the sign of a zero and the sign and payload of a NaN count), the result's
Python type (through the column dtype), and for an exception its type and message. The declared differences are
loud refusals, never values: an int result outside int64, or an int `**` whose CPython result is a float (a negative
exponent), is `output-int64-overflow`; a float `**` whose CPython result is a complex number is `complex-result`.

The functions CPython computes with the platform C library (`LIBM_OPS`) have one more class of difference. The
engine returns the CORRECTLY ROUNDED value; a C library that is not correctly rounded can return its neighbour.
Every cell that differs from CPython is therefore classified against an independent reference, MPFR in an emulated
binary64 format (`reference`), never against either side:

  * `host-last-digit`: the engine equals the reference and CPython does not (a documented platform divergence,
    counted and reported with the reference value and the distance in doubles);
  * `host-range`: the correctly rounded result is past the largest double, so the engine raises CPython's own
    `OverflowError` where this C library returned a finite value (or the reverse);
  * a NaN result is CPython's bit for bit (the engine returns CPython's NaN operand: `float_pow`'s own rule for
    `**` / `math.pow`, the C library's for the others); any other NaN is a defect;
  * `host-composed` (compositions only): the engine equals the composition of correctly rounded values
    (`composed_reference`) and CPython does not, because one call inside it differs in its last digit;
  * anything else is a defect and fails the case.

`run_all()` returns the summary of a whole run (cases, cells, mismatches per row); `test_engine_math_sweep.py` drives
one test per case.
"""
from __future__ import annotations

import itertools
import math
import operator
import struct
import sys
import tempfile
from pathlib import Path
from m3_common import engine_apply_rows, engine_map, python_map  # noqa: E402 -- protocol-neutral entries

REPO = Path(__file__).resolve().parents[3]

F_NAN_NEG = struct.unpack("<d", struct.pack("<Q", 0xFFF8000000000000))[0]
F_NAN_POS = struct.unpack("<d", struct.pack("<Q", 0x7FF8000000000000))[0]
F_NAN_PAYLOAD = struct.unpack("<d", struct.pack("<Q", 0x7FF8000000000123))[0]
F_NAN_SIGNAL = struct.unpack("<d", struct.pack("<Q", 0x7FF4000000000001))[0]  # a signalling NaN (quiet bit clear)

# ---- the edge catalogue (one list per operand class)
FLOATS = [
    0.0, -0.0, 1.0, -1.0, 2.0, 3.0, 0.1, -0.1,
    # halfway cases and their neighbours (round half to even; floor / ceil / trunc directions)
    0.5, -0.5, 1.5, -1.5, 2.5, -2.5, 3.5, -3.5,
    0.49999999999999994, -0.49999999999999994, 0.5000000000000001, 1.4999999999999998, 2.5000000000000004,
    # subnormals, the smallest normal, the largest magnitudes
    5e-324, -5e-324, 1e-320, 2.2250738585072014e-308, 1e300, -1e300, 1.7976931348623157e308, -1.7976931348623157e308,
    # non-finite, NaN of both signs, with a payload, and signalling (a C library quietens it, `log` does not)
    math.inf, -math.inf, F_NAN_POS, F_NAN_NEG, F_NAN_PAYLOAD, F_NAN_SIGNAL,
    # the int lane boundaries: 2**31, 2**52 (the last halfway floats), 2**53, 2**63 and their neighbours
    2147483647.5, 2147483648.0, -2147483648.5, 4503599627370495.5, 4503599627370496.0, -4503599627370495.5,
    9007199254740992.0, 9007199254740994.0, -9007199254740992.0,
    9223372036854774784.0, 9223372036854775808.0, 9223372036854777856.0,
    -9223372036854775808.0, -9223372036854777856.0, 1e19,
]
# more operands for the C-library-valued rows: the overflow and underflow thresholds of `exp`, arguments beside 1
# (`log`, `asin`, `acos`, `pow`), exact powers (`log2` / `log10` / `pow` must be exact there), multiples of pi as
# doubles and a large argument (the trigonometric range reduction), thirds and negative bases (`pow`)
LIBM_EXTRA = [
    709.782712893384, 709.7827128933841, -745.1332191019411, -745.1332191019412, -708.3964185322641,
    0.9999999999999999, 1.0000000000000002, -0.9999999999999999, 0.75, 0.3333333333333333, -8.0, 8.0, 10.0, 1000.0,
    1e22, 1e-10, 1024.0, 3.141592653589793, 1.5707963267948966, -3.141592653589793, 6.283185307179586, 100.0,
    2.718281828459045, 33.18059645556622, 0.9314526273100316, 1e-300,
]
LIBM_FLOATS = FLOATS + LIBM_EXTRA
# the exponents of the int `**` int row (a huge exponent is a huge int in CPython, so the list is closed)
POW_EXPONENTS = [0, 1, 2, 3, 5, 62, 63, 64, -1, -2, -63]
INTS = [0, 1, -1, 2, -2, 3, 7, -7, 2 ** 31, -(2 ** 31), 2 ** 53, 2 ** 53 + 1, -(2 ** 53 + 1), 2 ** 63 - 1,
        -(2 ** 63)]
BOOLS = [False, True]
GRID = {"float": FLOATS, "int": INTS, "bool": BOOLS}
DTYPE = {"float": "float64", "int": "int64", "bool": "bool"}
# The operand SOURCES (what pandas holds the column as, hence what it hands the kernel): every NumPy dtype a column
# of the class can have under each common row dtype the engine admits, the nullable dtypes, and an object column.
# `Series.map` hands Python scalars from each of them; `DataFrame.apply(axis=1)` hands NumPy scalars under a numeric
# row dtype (int64 / Int64 / float64 / Float64: an int32 column is read as `np.int64`, a float32 one as
# `np.float64`) and the Python objects under `object` (a bool column always makes the row `object`).
SOURCES = {
    "k1": {"float": ("float64", "Float64", "float32", "object"), "int": ("int64", "Int64", "int32", "object"),
           "bool": ("bool", "boolean", "object")},
    "k2": {"float": ("float64", "Float64", "float32", "object"), "int": ("int64", "Int64", "int32", "object"),
           "bool": ("object",)},
}


def default_source(kind: str, classes: list) -> str:
    """The source of a case without one: K1 the class's NumPy dtype; K2 a frame of one common numeric dtype keeps it,
    a bool or mixed-class frame is an object frame."""
    if kind == "k1":
        return DTYPE[classes[0]]
    return "object" if len(set(classes)) > 1 or "bool" in classes else DTYPE[classes[0]]


def holds(source: str, v) -> bool:
    """Does a column of dtype `source` hold `v` exactly (the same bits back)? A nullable float column turns a NaN
    into its missing value (the missing-value axis is `none_cases` / the masked-column tests)."""
    import numpy as np

    if source == "int32":
        return -(2 ** 31) <= v < 2 ** 31
    if source == "float32":
        return struct.pack("<d", float(np.float32(v))) == struct.pack("<d", v)
    if source == "Float64":
        return v == v
    return True
# the third operand of the 3-argument `min` / `max` cells (a reduced list: the fold is the pair row twice)
THIRD = {"float": [0.0, -0.0, 1.5, -math.inf, F_NAN_POS, F_NAN_NEG], "int": [0, -1, 2 ** 63 - 1, -(2 ** 63)],
         "bool": [False, True]}

SWEPT_BUILTINS = ("min", "max", "round")
LIBM_1 = ("exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan")
LIBM_2 = ("atan2", "pow")
# the operations whose CPython value is the C library's (the `**` rows with a float operand are among them)
LIBM_OPS = tuple(f"math.{f}" for f in LIBM_1 + LIBM_2) + ("**",)


def is_swept(op: str) -> bool:
    return op.startswith("math.") or op in SWEPT_BUILTINS or op == "**"


def is_libm(op: str, result: str) -> bool:
    return op in LIBM_OPS and result == "float"


def swept_rows(engine_ops) -> list[tuple]:
    """The table rows this sweep owns, in table order."""
    return [r for r in engine_ops.ENGINE_OPS if is_swept(r[0])]


# ---- the kernels (generated source: one function per (row, path, arity))
# The access paths of a call inside ONE kernel function (an engine kernel is compiled alone: a call of another
# module-level function, or a `from math import f` name, is refused today, on the base too):
#   param      the operands are the parameters / row fields themselves
#   local      the result is bound to a local, then returned
#   ifexp_arg  each operand is a conditional expression (an expression operand, typed through its arms)
#   loop       the call sits in a `for` body and assigns over an earlier result
#   cond       the call's result decides a conditional expression and is one of its arms
#   aug        (operators only) the augmented assignment `v **= y`
PATHS = ("param", "local", "ifexp_arg", "loop", "cond")
ARGS = ("x", "y", "z")


def call_expr(op: str, args: list[str]) -> str:
    """The call of `op` over `args`: `f(a, b)`, or the infix form of the operator `**`."""
    if op == "**":
        return f"({args[0]}) ** ({args[1]})"
    return f"{op}({', '.join(args)})"


def kernel_source(name: str, op: str, classes: list[str], result: str, path: str, kind: str) -> str:
    """The source of kernel `name`. `kind` is "k1" (an element kernel `name(x[, y[, z]])`) or "k2" (a row kernel
    `name(row)` reading the operands from the fields a / b / c)."""
    n = len(classes)
    args = list(ARGS[:n])
    if kind == "k2":
        sig = "row"
        loads = "".join(f"    {a} = row[\"{f}\"]\n" for a, f in zip(args, "abc"))
    else:
        sig = ", ".join(f"{a}: {c}" for a, c in zip(args, classes))
        loads = ""
    call = call_expr(op, args)
    if path == "expr":  # a composition: `op` is the whole expression over x / y
        body = f"    return {op}\n"
    elif path == "param":
        body = f"    return {call}\n"
    elif path == "local":
        body = f"    v = {call}\n    return v\n"
    elif path == "ifexp_arg":
        body = f"    return {call_expr(op, [f'({a} if {a} == {a} else {a})' for a in args])}\n"
    elif path == "loop":
        body = f"    v = {call}\n    for i in range(2):\n        v = {call}\n    return v\n"
    elif path == "cond":
        body = f"    return {call} if {call} == {call} else {call}\n"
    elif path == "aug":  # the augmented assignment of a binary operator (`v **= y`)
        body = f"    v = {args[0]}\n    v {op}= {args[1]}\n    return v\n"
    else:
        raise ValueError(path)
    return f"import math\n\n\ndef {name}({sig}) -> {result}:\n{loads}{body}"


def cases(engine_ops) -> list[dict]:
    """Every (row, path, entry, arity) case of the sweep, with its operand grids."""
    out = []
    for i, (op, operands, _low, _guard, _raises, result) in enumerate(swept_rows(engine_ops)):
        classes = operands.split(",")
        arities = [classes]
        if op in ("min", "max"):
            arities.append(classes + [classes[0]])  # the 3-argument fold
        # `**` has two spellings in CPython, the operator and the two-argument builtin `pow` (both `nb_power`)
        spellings = (("**", ""), ("pow", "_pow")) if op == "**" else ((op, ""),)
        for cls in arities:
            for spelt, tag in spellings:
                # an operator also has its augmented assignment, where the target keeps its type
                paths = PATHS + (("aug",) if spelt == "**" and result == cls[0] else ())
                for path in paths:
                    for kind in ("k1", "k2"):
                        base = {"id": f"r{i}{tag}_{path}_{kind}_{len(cls)}", "op": spelt, "row": (op, operands),
                                "classes": cls, "result": result, "path": path, "kind": kind,
                                "grids": grids_of(op, cls, result), "source": default_source(kind, cls)}
                        out.append(base)
                        if path != "param":
                            continue
                        # every other source of the column(s): K1 the first operand's column (the others are
                        # keyword constants), K2 every field (one frame of one dtype; mixed classes: object only)
                        srcs = SOURCES[kind][cls[0]] if kind == "k1" or len(set(cls)) == 1 else ("object",)
                        for src in srcs:
                            if src == base["source"]:
                                continue
                            sourced = 1 if kind == "k1" else len(cls)
                            grids = [[v for v in g if holds(src, v)] if j < sourced else g
                                     for j, g in enumerate(base["grids"])]
                            out.append(dict(base, id=f"{base['id']}_{src}", source=src, grids=grids,
                                            base_grids=base["grids"]))
    return out


# a LITERAL exponent (the kernel text decides, not a column): what the table walk reads of `x ** <literal>`
INT_LITERAL_EXPONENTS = ("0", "1", "2", "3", "-0", "62")
FLOAT_LITERAL_EXPONENTS = ("0", "2", "-1", "-2", "0.5", "-0.5", "2.0", "-0.0")


def literal_power_cases(engine_ops) -> list[dict]:
    """(a `**` row's base class) x (literal exponents of each admitted class) x (the operator, the builtin `pow`) x
    (the two engine entries). An int base with a negative literal is not here: it is a compile refusal
    (`refused_cases`)."""
    out = []
    rows = {(r[0], r[1]): r for r in engine_ops.ENGINE_OPS}
    for base in ("int", "float"):
        lits = (INT_LITERAL_EXPONENTS if base == "int" else ()) + FLOAT_LITERAL_EXPONENTS
        for j, lit in enumerate(lits):
            value = eval(lit)  # noqa: S307 -- a literal of this module's own lists
            cls = "float" if isinstance(value, float) else "int"
            if base == "int" and cls == "int" and lit not in INT_LITERAL_EXPONENTS:
                continue  # the negative int literals
            row = rows[("**", f"{base},{cls}")]
            for tag, expr in (("op", f"x ** {lit}"), ("pow", f"pow(x, {lit})")):
                for kind in ("k1", "k2"):
                    out.append({"id": f"l_{base}_{j}_{tag}_{kind}", "op": expr, "row": (row[0], row[1]),
                                "classes": [base], "result": row[5], "path": "expr", "kind": kind,
                                "grids": [INTS if base == "int" else LIBM_FLOATS], "literals": (value,),
                                "source": default_source(kind, [base])})
    return out


def grids_of(op: str, cls: list[str], result: str) -> list[list]:
    """The operand grid of each argument of a row."""
    if op == "**" and result == "int":
        return [INTS, POW_EXPONENTS]
    grid = dict(GRID, float=LIBM_FLOATS) if is_libm(op, result) else GRID
    return [grid[c] for c in cls[:2]] + ([THIRD[cls[2]]] if len(cls) == 3 else [])


# ---- compositions: an admitted call as the operand of another (each lowering leaves its operands on the stack
# before it writes its scratch locals, so a nested call must not disturb the outer one)
INNER = ("math.fabs(x)", "math.sqrt(math.fabs(x))", "math.copysign(x, y)", "min(x, y)", "max(x, y)",
         "min(y, x, 1.5)")
# compositions of the C-library-valued functions: a routine's result as another's operand, two routines in one
# expression (they share one in-module stack), a routine inside an exact call and the reverse
LIBM_COMPOSITES = (
    ("math.exp(math.log(math.fabs(x)))", "float"), ("math.sin(x) * math.sin(x) + math.cos(y) * math.cos(y)", "float"),
    ("math.atan2(math.sin(x), math.cos(y))", "float"), ("math.pow(math.fabs(x), 0.5) - math.sqrt(math.fabs(x))", "float"),
    ("math.fabs(x) ** min(y, 2.0)", "float"), ("math.floor(math.log10(math.fabs(x)))", "int"),
    ("math.copysign(math.exp(min(x, 700.0)), y)", "float"), ("max(math.tan(x), math.atan(y))", "float"),
    ("math.asin(math.sin(x)) + math.acos(math.cos(y))", "float"), ("math.log2(2.0 ** min(math.fabs(y), 1000.0))", "float"),
)
OUTER1 = (("math.sqrt({0})", "float"), ("math.fabs({0})", "float"), ("math.floor({0})", "int"),
          ("math.ceil({0})", "int"), ("math.trunc({0})", "int"), ("round({0})", "int"),
          ("math.isfinite({0})", "bool"), ("math.isinf({0})", "bool"))
OUTER2 = (("min({0}, {1})", "float"), ("max({0}, {1})", "float"), ("math.copysign({0}, {1})", "float"),
          ("min(max(x, {0}), {1})", "float"),
          ("max({0}, {1}, min({1}, {0}))", "float"))


def composite_cases() -> list[dict]:
    """(outer call) x (inner call as its operand) x (the two engine entries), over the full float x float grid."""
    exprs = [(o.format(i), ret) for o, ret in OUTER1 for i in INNER]
    exprs += [(o.format(a, b), ret) for o, ret in OUTER2 for a, b in zip(INNER, INNER[1:] + INNER[:1])]
    exprs += list(LIBM_COMPOSITES)
    out = []
    for j, (expr, ret) in enumerate(exprs):
        for kind in ("k1", "k2"):
            out.append({"id": f"c{j}_{kind}", "op": expr, "classes": ["float", "float"], "result": ret,
                        "path": "expr", "kind": kind, "grids": [FLOATS, FLOATS],
                        "source": default_source(kind, ["float", "float"])})
    return out


# ---- the closed world: what has NO row must be refused, never computed
CLASSES = ("float", "int", "bool")
NEGATIVE_LITERAL_POWERS = ("x ** -1", "x ** (-2)", "pow(x, -1)")


def domain() -> list[dict]:
    """The required domain (`engine_math_domain.json`, generated from CPython by `engine_math_domain.py`, never from
    the table): per (function, operand classes) CPython's result classes and the decision `admit` / `refuse`."""
    import json

    return json.loads((Path(__file__).resolve().parent / "engine_math_domain.json").read_text("utf-8"))["entries"]


def coverage_gaps(engine_ops, entries: list[dict] | None = None) -> list[str]:
    """The coverage gate (the obligation is the independent domain, never the table): every
    `admit` entry must be a row of the table with the domain's result class and must have its generated cases on
    both entries and every access path; every `refuse` entry must have no row. Returns the gaps (empty = GREEN)."""
    entries = domain() if entries is None else entries
    rows = {(r[0], r[1]): r[5] for r in engine_ops.ENGINE_OPS}
    owned = {(c["row"][0], tuple(c["classes"][:len(c["row"][1].split(","))]), c["kind"], c["path"])
             for c in cases(engine_ops)}
    gaps = []
    for e in entries:
        key = (e["op"], ",".join(e["classes"]))
        if e["decision"] == "refuse":
            if key in rows:
                gaps.append(f"{key}: the domain refuses it ({e['reason']}) but the table has a row")
            continue
        if rows.get(key) != e["result"]:
            gaps.append(f"{key}: CPython returns a {e['result']} (required) but the table's row is {rows.get(key)}")
            continue
        for kind in ("k1", "k2"):
            for path in PATHS:
                if (e["op"], tuple(e["classes"]), kind, path) not in owned:
                    gaps.append(f"{key}: no generated case for {kind} / {path}")
    return gaps


def refused_cases(engine_ops) -> list[dict]:
    """Every call form of the swept functions the REQUIRED DOMAIN refuses (`domain()`: its `refuse` entries, plus
    the argument counts and the classes outside it), and the `**` / `pow` forms it refuses. Each must be refused at
    compile time with `engine-op-not-admitted`. The forms come from the domain, never from the table's complement:
    a row dropped from the table stays REQUIRED (`coverage_gaps` is RED), it does not become a "must be refused"
    form."""
    rows = {(e["op"], ",".join(e["classes"])) for e in domain() if e["decision"] == "admit"}
    forms: list[tuple] = []  # (expression over x / y / z, operand classes, return annotation, typed)
    sample = {"float": 0.5, "int": 1, "bool": True}  # inside every function's domain

    def add(expr: str, classes) -> None:
        # the kernel's return annotation is CPython's own result type for the form (None: CPython raises TypeError
        # for the form itself, e.g. `round(x, 1.5)`; the kernel must still be refused, whatever names the reason)
        try:
            ret = type(eval(expr, {"math": math}, dict(zip(ARGS, (sample[c] for c in classes))))).__name__
        except TypeError:
            ret = None
        # a result type that follows the VALUES has no annotation the kernel could carry: `min` / `max` of mixed
        # classes, and an int to a negative int literal (a float: the annotation the kernel would need is refused
        # before the table is asked)
        if (expr.startswith(("min(", "max(")) and len(set(classes)) > 1) or expr in NEGATIVE_LITERAL_POWERS:
            forms.append((expr, list(classes), ret or "float", False))
            return
        forms.append((expr, list(classes), ret or "float", ret is not None))

    # every function of the domain: one with admitted rows, and one the domain refuses WHOLE (`math.fmod`: the host C
    # library's NaN), whose forms are every operand-class tuple of its arity (`math.hypot` keeps its own loop below)
    whole = {e["op"] for e in domain() if e["decision"] == "refuse"} - {o for o, _ in rows} - {"math.hypot"}
    for op in sorted(({o for o, _ in rows} | whole) - {"**"}):  # the `**` forms are generated below
        arities = {len(c.split(",")) for o, c in rows if o == op} or {len(e["classes"]) for e in domain()
                                                                       if e["op"] == op}
        for n in sorted(arities | {1, 2, 3} if op in SWEPT_BUILTINS else arities):
            for cls in itertools.product(CLASSES, repeat=n):
                if op in ("min", "max") and n >= 2 and len(set(cls)) == 1:
                    continue  # the fold over the pair row
                if (op, ",".join(cls)) in rows:
                    continue
                add(f"{op}({', '.join(ARGS[:n])})", cls)
    for cls in itertools.product(("float", "int"), repeat=2):
        add("math.hypot(x, y)", cls)
    # `**` and the builtin `pow`: every operand pair without a row (a bool operand), a negative int literal
    # exponent of an int (CPython's result is a float there), and the three-argument `pow`
    for cls in itertools.product(CLASSES, repeat=2):
        if ("**", ",".join(cls)) not in rows:
            add("x ** y", cls)
            add("pow(x, y)", cls)
    for expr in NEGATIVE_LITERAL_POWERS:
        add(expr, ["int"])  # annotated with CPython's result type, a float
        # annotated `-> int`, the type the lowering would give it: the operation table must refuse the kernel at
        # compile time (never compile it and refuse every row)
        forms.append((expr, ["int"], "int", True))
    forms.append(("pow(x, y, z)", ["int", "int", "int"], "int", False))  # refused before the table (admission)
    add("round(x, 2)", ["float"])
    # a wrong argument count of each `math` function of the domain (one fewer, one more than its forms have)
    for op in sorted({o for o, _ in rows if o.startswith("math.")}):
        n = len(next(c for o, c in rows if o == op).split(","))
        for m in (n - 1, n + 1):
            if m >= 1:
                forms.append((f"{op}({', '.join(ARGS[:m])})", ["float"] * m, "float", False))
    return [{"id": f"x{j}", "op": expr, "classes": cls, "result": ret, "typed": typed, "path": "expr", "kind": "k1",
             "grids": [GRID[c][:3] for c in cls]} for j, (expr, cls, ret, typed) in enumerate(forms)]


# ---- missing values and name binding (generated over the swept operations)
def none_cases(engine_ops) -> list[dict]:
    """Every swept row as an element kernel over an OBJECT column holding a `None`: CPython raises TypeError for
    every one of these functions, with its own message; the rows before the `None` are values."""
    out = []
    for i, (op, operands, _low, _guard, _raises, result) in enumerate(swept_rows(engine_ops)):
        cls = operands.split(",")
        for spelt, tag in ((("**", ""), ("pow", "_pow")) if op == "**" else ((op, ""),)):  # both spellings of `**`
            out.append({"id": f"n{i}{tag}", "op": spelt, "classes": cls, "result": result, "path": "param",
                        "kind": "k1", "grids": [GRID[c] for c in cls]})
    return out


LOCAL_MATH_FORMS = (  # how a function binds `math` itself: (tag, extra parameter, statements before the return)
    ("param", ", math: float", ""),
    ("local", "", "    math = x\n"),
    ("loop", "", "    for math in range(2):\n        pass\n"),
)


def local_math_cases(engine_ops) -> list[dict]:
    """(every swept `math` function, `math.isnan`, a `math` constant) x (the ways a function binds `math` locally).
    In CPython `math.<attr>` is then an attribute of that VALUE (AttributeError for a number), although the module
    imports `math`; the kernel must be refused, never lowered as the math function."""
    uses = [(op, len(next(r[1] for r in swept_rows(engine_ops) if r[0] == op).split(",")))
            for op in sorted({r[0] for r in swept_rows(engine_ops) if r[0].startswith("math.")})]
    exprs = [f"{op}({', '.join(['x'] * n)})" for op, n in uses] + ["math.isnan(x)", "x + math.pi"]
    out = []
    for j, expr in enumerate(exprs):
        for tag, param, pre in LOCAL_MATH_FORMS:
            src = f"import math\n\n\ndef k(x: float{param}):\n{pre}    return {expr}\n"
            out.append({"id": f"m{j}_{tag}", "expr": expr, "src": src, "kw": {"math": 2.0} if param else {}})
    return out


# ---- observation
def bits(v) -> tuple:
    """An observation of a value: its class and its exact value (a float's bits). A NumPy scalar (what a row kernel
    returns when it computes on pandas' row) is observed as the class the result column gives it."""
    if isinstance(v, bool) or type(v).__name__ == "bool" and type(v).__module__ == "numpy":
        return ("bool", bool(v))
    if isinstance(v, int):
        return ("int", int(v))
    if isinstance(v, float):
        return ("float", struct.pack("<d", float(v)).hex())
    if type(v).__module__ == "numpy":
        import numpy as np

        if isinstance(v, np.integer):
            return ("int", int(v))
        if isinstance(v, np.floating):
            return ("float", struct.pack("<d", float(v)).hex())
    return (type(v).__name__, repr(v))


def same_outcome(a: tuple, b: tuple) -> bool:
    """THE bit-exact judge of two observed outcomes `("ok", [type name,] value)` / `("raise", class, [message])`: the
    same status; a value by `bits` (its class and exact value: a float by its IEEE bits, so a NaN's sign and payload
    and a zero's sign count) and, when recorded, the same type name; an exception by its class (and message, when
    both record one). Every E2 judge reads this one (the inclusion derivation's (A) and (B), the composition and
    format sweeps, the helper-variant sweep)."""
    if a[0] != b[0] or len(a) != len(b):
        return False
    if a[0] == "raise":
        return tuple(a[1:]) == tuple(b[1:])
    if len(a) > 2 and a[1] != b[1]:
        return False
    return bits(a[-1]) == bits(b[-1])


# ---- the documented host divergences (`engine_host_divergences.json`): the ONE judge of a two-NaN cell
HOST_DIVERGENCES = Path(__file__).resolve().parent / "engine_host_divergences.json"
_QUIET = 0x0008000000000000
_EITHER = ("first", "second")


# The documented set, exactly the owner's rule: which NaN comes back when BOTH operands are NaN is a documented host
# divergence for float `+ - * /` (2026-11-20) and for `math.fmod` (2026-11-13). Nothing else: a single NaN operand
# and every other operation's NaN are exact bit for bit.
OWNER_DOCUMENTED_OPS = frozenset({"+", "-", "*", "/", "math.fmod"})


def check_divergence_entry(entry: dict) -> dict:
    """The list's one admission rule: the entry documents exactly `OWNER_DOCUMENTED_OPS`. Its `ops`, its engine row
    and every host row name no other operation (the bookkeeping keys `how` / `label` / `kept` aside). Raises
    ValueError otherwise, so a list that documents more, or less, cannot reach any judge."""
    meta = {"how", "label", "kept"}
    if set(entry["ops"]) != OWNER_DOCUMENTED_OPS or len(entry["ops"]) != len(OWNER_DOCUMENTED_OPS):
        raise ValueError(f"the host-divergence list documents {sorted(entry['ops'])}; the owner's rule documents "
                         f"exactly {sorted(OWNER_DOCUMENTED_OPS)}")
    rows = [("engine", entry["engine"])] + [(f"{h}/{side}", row) for h, sides in entry["hosts"].items()
                                           for side, row in sides.items() if side != "label"]
    for name, row in rows:
        ops = set(row) - meta
        if ops != OWNER_DOCUMENTED_OPS:
            raise ValueError(f"the host-divergence row {name} names {sorted(ops)}; the owner's rule documents "
                             f"exactly {sorted(OWNER_DOCUMENTED_OPS)}")
        if not set(row.get("kept", ())) <= OWNER_DOCUMENTED_OPS:
            raise ValueError(f"the host-divergence row {name} keeps a signalling NaN for {row['kept']}")
    return entry


def _divergence_list() -> dict:
    import json

    if not hasattr(_divergence_list, "cache"):
        d = json.loads(HOST_DIVERGENCES.read_text(encoding="utf-8"))
        _divergence_list.cache = check_divergence_entry(
            next(e for e in d["entries"] if e["id"] == "two-nan-propagation"))
    return _divergence_list.cache


from host_outcomes import this_host  # noqa: E402 -- THE host key (the records and the divergence list)


def _float_bits(v) -> int | None:
    """The IEEE bits of a float (a Python float or a NumPy floating scalar), else None."""
    if isinstance(v, bool) or not (isinstance(v, float) or (type(v).__module__ == "numpy" and
                                                             type(v).__name__.startswith("float"))):
        return None
    return struct.unpack("<Q", struct.pack("<d", float(v)))[0]


def two_nan_cell(op: str, operands) -> bool:
    """A cell the documented rule covers: a listed operation whose two operands are both float NaNs."""
    if op not in _divergence_list()["ops"] or len(operands) != 2:
        return False
    return all(b is not None and (b & 0x7FF0000000000000) == 0x7FF0000000000000 and (b & 0xFFFFFFFFFFFFF)
               for b in map(_float_bits, operands))


def allowed_choices(op: str, side: str, host: str | None = None) -> tuple:
    """The operand NaNs the list allows `side` to return: `engine` (every host), or `cpython` / `numpy` on `host`
    (this one by default). A host the list does not name allows either operand's NaN (and nothing else)."""
    e = _divergence_list()
    if side == "engine":
        return tuple(e["engine"][op])
    row = e["hosts"].get(host or this_host(), {}).get(side)
    return tuple(row[op]) if row else _EITHER


def kept_choices(side: str, host: str | None = None) -> tuple:
    """The documented operations whose two-NaN result `side` may return unquietened on `host` (a C library that
    does not quieten a signalling NaN)."""
    if side == "engine":
        return ()
    row = _divergence_list()["hosts"].get(host or this_host(), {}).get(side) or {}
    return tuple(row.get("kept", ()))


def nan_of(choice: str, operands) -> float:
    """The value of `choice`'s operand NaN, quietened (its sign and payload kept)."""
    b = _float_bits(operands[0 if choice == "first" else 1]) | _QUIET
    return struct.unpack("<d", struct.pack("<Q", b))[0]


def two_nan_verdict(op: str, operands, sides: list, host: str | None = None) -> str:
    """THE judge of a two-NaN cell (`two_nan_cell`): each side `(role, status, value)` -- `role` "engine",
    "cpython" or "numpy", `status` "ok" with the raw result, anything else for an exception or a refusal -- must
    return a NaN whose bits (sign and payload) are the operand NaN its row of the list allows. "documented" or
    "RED: <why>". A non-NaN result, a NaN that is neither operand's (a canonical NaN for payload operands, a flipped
    sign), or a side outside its row is RED."""
    for role, status, value in sides:
        if status != "ok":
            return f"RED: {role} did not return a value ({status})"
        b = _float_bits(value)
        if b is None or (b & 0x7FF0000000000000) != 0x7FF0000000000000 or not (b & 0xFFFFFFFFFFFFF):
            return f"RED: {role} returned a non-NaN ({value!r}) for two NaN operands"
        allowed = allowed_choices(op, role, host)
        ok = {_float_bits(nan_of(c, operands)) for c in allowed}
        if op in kept_choices(role, host):  # the C library returns the operand NaN unquietened (UCRT `fmod`)
            ok |= {_float_bits(operands[0 if c == "first" else 1]) for c in allowed}
        if b not in ok:
            return f"RED: {role} returned {b:#018x}, not the operand NaN its row allows ({'/'.join(allowed)})"
    return "documented"


def oracle_side(operands, op: str | None = None) -> str:
    """Which implementation computes an operation on these operands in CPython: NumPy when either is a NumPy
    scalar (its `__add__` / `__radd__` wins), CPython's float otherwise. A `math.*` call is CPython's whatever the
    operands (`Modules/mathmodule.c` converts each to a C double first)."""
    if op is not None and op.startswith("math."):
        return "cpython"
    return "numpy" if any(type(v).__module__ == "numpy" for v in operands) else "cpython"


# ---- another host's oracle: NOT exemptions -- that host's RECORDED outcome (`host_outcomes.py`)
def is_signalling(b: int) -> bool:
    """A signalling NaN: exponent all ones, quiet bit clear, payload non-zero."""
    return (b & 0x7FF0000000000000) == 0x7FF0000000000000 and not (b & _QUIET) and bool(b & 0x7FFFFFFFFFFFF)


def _is_nan_bits(b) -> bool:
    return b is not None and (b & 0x7FF0000000000000) == 0x7FF0000000000000 and bool(b & 0xFFFFFFFFFFFFF)


def _same_recorded(local: tuple, rec: tuple) -> bool:
    """This host's outcome is the recorded one: the same status, a value of the same class and exact value (`bits`:
    a float by its IEEE bits), or the same exception class."""
    if local[0] != rec[0]:
        return False
    if rec[0] == "raise":
        return local[1] == rec[1]
    return type(local[1]) is type(rec[1]) and bits(local[1]) == bits(rec[1])


def host_oracle_outcomes(op: str, side: str, operands, local: tuple, host: str) -> list[tuple]:
    """The outcome `side` ("cpython" | "numpy") returns on `host` for this cell, given its outcome `local` on THIS
    host (`("ok", value)` / `("raise", class, message)`). This host: `[local]` (measured). Another host: for an
    operation whose result CPython takes from the C library (`host_outcomes.RECORDED`), THAT host's recorded outcome
    (`engine_host_outcomes_<host>.json`), whatever this host returned: `[local]` when the record equals it (this
    host's exception message kept), else the recorded one (an exception whose message that host's record does not
    hold is `("raise", class, None)`, which equals no engine outcome). A cell missing from the record raises
    `host_outcomes.MissingHostRecord`: never this host's value. Every other operation is CPython's own code or one
    SSE2 instruction, the same on every x86-64 host: `[local]`. `side` "numpy" needs the NumPy operands (the cell's
    record key is their class)."""
    import host_outcomes as H

    if host == this_host() or op not in H.RECORDED:
        return [local]
    if local[0] not in ("ok", "raise"):
        return [local]
    if side == "numpy" and not any(type(v).__module__ == "numpy" for v in operands):
        raise ValueError(f"{op}: a NumPy side judged on Python operands ({operands!r}): pass the NumPy scalars")
    rec = H.recorded_outcome(op, operands, host)
    if _same_recorded(local, rec):
        return [local]
    return [rec if rec[0] == "ok" else ("raise", rec[1], None)]


def cpython(fn, operands: tuple, kind: str = "k1", handed=None) -> tuple:
    """CPython's own outcome: the kernel's Python function called on what pandas HANDS it. `handed` is that object,
    captured from pandas itself (`Runner.handed`): the element `Series.map` passes (K1; the other operands are the
    keyword constants), or the row `DataFrame.apply(axis=1)` passes (K2: a pandas Series, whose fields are NumPy
    scalars under a numeric row dtype). Without it (a hand call), K1 calls on the operand objects and K2 reads
    them from a mapping of Python values -- the Python-scalar outcome, which a row kernel need not have."""
    try:
        if kind == "k2":
            return ("ok",) + bits(fn(handed if handed is not None else dict(zip("abc", operands))))
        first = handed if handed is not None else operands[0]
        return ("ok",) + bits(fn(first, *operands[1:]))
    except Exception as e:  # noqa: BLE001 -- the oracle's exception is the answer
        return ("raise", type(e).__name__, str(e))


def expected(cp: tuple, case: dict | None = None) -> tuple:
    """What the engine must show for CPython's outcome `cp`: the same, except the declared loud refusals -- an int
    result outside int64, a float where the row's result is an int (an int `**` with a negative exponent), and a
    complex result of a float `**`."""
    if cp[0] == "ok" and cp[1] == "int" and not -(2 ** 63) <= cp[2] < 2 ** 63:
        return ("refuse", "output-int64-overflow")
    if case is not None and cp[0] == "ok" and case["result"] == "int" and cp[1] == "float":
        return ("refuse", "output-int64-overflow")
    if cp[0] == "ok" and cp[1] == "complex":
        return ("refuse", "complex-result")
    return cp


# ---- the reference of the C-library-valued rows, and the classification of a cell that differs from CPython
CANONICAL_NAN = "000000000000f87f"  # the bytes of 0x7ff8000000000000, little endian
_MPFR = {"math.exp": "exp", "math.log": "log", "math.log2": "log2", "math.log10": "log10", "math.sin": "sin",
         "math.cos": "cos", "math.tan": "tan", "math.asin": "asin", "math.acos": "acos", "math.atan": "atan",
         "math.atan2": "atan2", "math.pow": "pow", "**": "pow", "pow": "pow"}


def reference(op: str, operands: tuple):
    """The correctly rounded binary64 value of `op` over `operands` (each converted to a double first, as CPython
    converts an int argument), computed by MPFR in an emulated binary64 format: precision 53, the exponent range
    of a double, gradual underflow. Returns a float (possibly infinite), or None when MPFR gives no number.
    Independent of both sides under test: neither the engine's routines nor this platform's C library."""
    import gmpy2

    ctx = gmpy2.context(precision=53, emin=-1073, emax=1024, subnormalize=True)
    with gmpy2.context(ctx):
        xs = [gmpy2.mpfr(float(v)) for v in operands]
        r = xs[0] ** xs[1] if _MPFR[op] == "pow" else getattr(gmpy2, _MPFR[op])(*xs)
        if gmpy2.is_nan(r):
            return None
        return float(r)


class _TwoNan(float):
    """A float whose `+ - * /` of two NaN operands (a documented two-NaN cell) returns the engine's documented NaN,
    and whose results stay such floats (for `composed_reference`; `**` stays CPython's, as on a plain float)."""

    def __add__(self, other):
        return _cr_arith("+", operator.add, self, other)

    def __radd__(self, other):
        return _cr_arith("+", operator.add, other, self)

    def __sub__(self, other):
        return _cr_arith("-", operator.sub, self, other)

    def __rsub__(self, other):
        return _cr_arith("-", operator.sub, other, self)

    def __mul__(self, other):
        return _cr_arith("*", operator.mul, self, other)

    def __rmul__(self, other):
        return _cr_arith("*", operator.mul, other, self)

    def __truediv__(self, other):
        return _cr_arith("/", operator.truediv, self, other)

    def __rtruediv__(self, other):
        return _cr_arith("/", operator.truediv, other, self)


class _CR(_TwoNan):
    """A float whose `**` is the correctly rounded `pow` (for `composed_reference`), with `_TwoNan`'s arithmetic."""

    def __pow__(self, other, mod=None):
        return _cr_call("**", float.__pow__, float(self), float(other))

    def __rpow__(self, other, mod=None):
        return _cr_call("**", float.__pow__, float(other), float(self))


# the documented two-NaN cells the last `composed_reference` met, in evaluation order: (op, left, right)
_COMPOSED_TWO_NAN: list = []


def _cr_arith(op: str, fn, a, b):
    """CPython's `a <op> b` (its value, as a `_TwoNan` float so the next operation is judged too), except a
    documented two-NaN cell (`two_nan_cell`): there the engine's documented NaN (its row of the list), the cell
    recorded, so a composition is judged by the documented rule at that cell (`classify`) and never by which NaN this
    host's CPU picked."""
    x, y = (float(v) if isinstance(v, _TwoNan) else v for v in (a, b))
    if two_nan_cell(op, (x, y)):
        _COMPOSED_TWO_NAN.append((op, x, y))
        return _TwoNan(nan_of(allowed_choices(op, "engine")[0], (x, y)))
    r = fn(x, y)
    return _TwoNan(r) if type(r) is float else r


def _cr_call(op: str, cpython_fn, *xs):
    """CPython's own outcome of the call (its exceptions, infinities, exact zeros and special cases), with a finite
    value replaced by the correctly rounded one (a NaN result stays CPython's). A zero CPython returns for finite
    arguments is kept only where the correctly rounded value is a zero too (an exact zero, its sign CPython's): a C
    library that flushes a subnormal result to zero (the Windows UCRT's `exp(log(5e-324))`) is not the reference."""
    r = cpython_fn(*xs)  # raises what CPython raises
    if not isinstance(r, float):
        return r
    if math.isnan(r):
        return _CR(r)  # the NaN CPython returns (the engine returns the same operand)
    if math.isfinite(r) and all(math.isfinite(float(x)) for x in xs):
        ref = reference(op, xs)
        if ref is not None and (r != 0.0 or ref != 0.0):
            if math.isinf(ref):
                raise OverflowError("math range error")
            return _CR(ref)
    return _CR(r)


class _CRMath:
    """The `math` module with the C-library-valued functions replaced by their correctly rounded values."""

    def __getattr__(self, name):
        real = getattr(math, name)
        if f"math.{name}" in LIBM_OPS:
            return lambda *xs: _cr_call(f"math.{name}", real, *xs)
        if callable(real):
            def exact(*xs):
                r = real(*xs)
                return _CR(r) if type(r) is float else r
            return exact
        return real


def composed_reference(case: dict, operands: tuple) -> tuple:
    """The outcome of a COMPOSITION when every C-library-valued call in it returns the correctly rounded value:
    the kernel's own source run by CPython with `math` (and `**` on a call's result) replaced. A last-digit
    difference of one call can become any difference after the next operation (`math.floor(math.log10(x))`), so
    a composition is judged against this, never by a distance."""
    src = kernel_source("k", case["op"], case["classes"], case["result"], case["path"], case["kind"])
    ns: dict = {"math": _CRMath()}
    exec(src.replace("import math\n", "", 1), ns)  # noqa: S102 -- the generated kernel text of this module
    wrap = lambda v: _CR(v) if type(v) is float else v  # noqa: E731
    _COMPOSED_TWO_NAN.clear()
    return expected(cpython(ns["k"], tuple(wrap(v) for v in operands), case["kind"]), case)


def _ordinal(bits_hex: str) -> int:
    """A double's position on the number line of doubles (adjacent doubles differ by one)."""
    i = struct.unpack("<q", bytes.fromhex(bits_hex))[0]
    return i if i >= 0 else -(i & 0x7FFFFFFFFFFFFFFF)


def classify(case: dict, operands: tuple, want: tuple, got: tuple) -> tuple:
    """The class of one cell: ("equal",), ("host-last-digit" | "host-range" | "nan-canonical", detail) or
    ("defect", why). `want` is CPython's outcome (after `expected`), `got` the engine's."""
    if want == got:
        return ("equal",)
    if got[0] == "refuse" and got[1] in READ_REFUSALS and case.get("source") == "object":
        return ("refused-boundary", {"reason": got[1], "cpython": want})
    if want[0] == "message-only":
        # the exception CPython raises on pandas' own row is the answer (`engine="python"` on the same frame); the
        # Python-value run's message is not (`math.log(np.int64(0))` names the float: `math_1`, not `loghelper`)
        if got == want[1]:
            return ("equal",)
        return ("defect", f"differs from CPython on pandas' row {want[1]!r} (the Python value gives {want[2]!r})")
    if want[0] == "np-differs":
        return ("defect", f"a row kernel computes where pandas' row (NumPy scalars) gives {want[1]!r} and the Python "
                          f"values {want[2]!r}: the kernel must be refused")
    op = case.get("row", (case["op"],))[0]
    operands = tuple(operands) + tuple(case.get("literals", ()))
    if "row" not in case and case["path"] == "expr" and (any(f"{f}(" in op for f in LIBM_OPS[:-1]) or "**" in op):
        try:
            ref = composed_reference(case, operands)
        except ImportError:
            return ("defect", "differs from CPython and gmpy2 (the MPFR reference) is not installed to classify it")
        cells = list(_COMPOSED_TWO_NAN)
        if got == ref:
            fl = lambda o: o[:2] == ("ok", "float")  # noqa: E731
            val = lambda o: struct.unpack("<d", bytes.fromhex(o[2]))[0]  # noqa: E731
            if fl(want) and fl(got) and math.isnan(val(want)) and math.isnan(val(got)):
                if cells:
                    # the NaN came out of a documented two-NaN cell (the last one evaluated: the result's operation):
                    # the engine and this host's CPython are each judged by their row of the list there
                    op2, a, b = cells[-1]
                    v = two_nan_verdict(op2, (a, b), [("engine", "ok", val(got)), ("cpython", "ok", val(want))])
                    return ("host-two-nan", {"entry": "two-nan-propagation"}) if v == "documented" else ("defect", v)
                return ("defect", "a NaN result that is not CPython's (sign / payload)")  # bit for bit, or a defect
            return ("host-composed", {"reference": ref, "cpython": want})
        return ("defect", f"differs from CPython and from the composition of correctly rounded values {ref!r}")
    if not is_libm(op, case["result"]):
        return ("defect", "differs from CPython")
    fl = lambda o: o[:2] == ("ok", "float")  # noqa: E731
    val = lambda o: struct.unpack("<d", bytes.fromhex(o[2]))[0]  # noqa: E731
    if two_nan_cell(op, operands):
        # two NaN operands of a host-defined operation (`math.atan2`: the C library's choice): the documented rule
        v = two_nan_verdict(op, operands, [("engine", got[0], val(got) if fl(got) else None),
                                           ("cpython", want[0], val(want) if fl(want) else None)])
        return ("host-two-nan", {"entry": "two-nan-propagation"}) if v == "documented" else ("defect", v)
    if fl(want) and fl(got) and math.isnan(val(want)) and math.isnan(val(got)):
        # the engine returns CPython's NaN operand (sign and payload); any other NaN is a defect
        return ("defect", "a NaN result that is not CPython's (sign / payload)")
    try:
        ref = reference(op, operands)
    except ImportError:
        return ("defect", "differs from CPython and gmpy2 (the MPFR reference) is not installed to classify it")
    if ref is None:
        return ("defect", "differs from CPython where the reference is not a number")
    ref_bits = struct.pack("<d", ref).hex()
    if fl(want) and fl(got):
        if got[2] != ref_bits:
            return ("defect", f"the engine is not the correctly rounded value {ref!r}")
        # CPython is the side that is not correctly rounded; how many doubles away it is is recorded (1 for most
        # C library functions, 2 for some)
        return ("host-last-digit", {"reference": ref, "engine": val(got), "cpython": val(want),
                                    "ulps": abs(_ordinal(want[2]) - _ordinal(got[2]))})
    overflow = lambda o: o[:2] == ("raise", "OverflowError")  # noqa: E731
    if fl(want) and overflow(got) and math.isinf(ref) and math.isfinite(val(want)):
        return ("host-range", {"reference": ref, "cpython": val(want)})
    if overflow(want) and fl(got) and got[2] == ref_bits and math.isfinite(ref):
        return ("host-range", {"reference": ref, "engine": val(got)})
    return ("defect", "differs from CPython in kind")


def _column(values: list, cls: str, source: str):
    """A column of dtype `source` holding `values` (an `object` column holds the Python objects themselves)."""
    import pandas as pd

    if source == "object":
        return pd.Series(values, dtype=object)
    return pd.Series(values, dtype=source)


def numpy_of(v):
    """The NumPy scalar a numeric-row-dtype row hands for the Python value `v` (a bool stays a bool: a bool column
    makes the row `object`)."""
    import numpy as np

    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return np.int64(v)
    return np.float64(v)


def _result_cells(res) -> list[tuple]:
    """The engine's result column as observation tuples (the dtype gives the Python type)."""
    import numpy as np

    kind = res.dtype.kind
    arr = res.to_numpy()
    if kind == "f":
        raw = np.ascontiguousarray(arr, dtype="float64").view("uint64")
        return [("ok", "float", struct.pack("<Q", int(b)).hex()) for b in raw]
    if kind == "i":
        return [("ok", "int", int(v)) for v in arr]
    if kind == "b":
        return [("ok", "bool", bool(v)) for v in arr]
    return [("ok",) + bits(v) for v in arr]


# the refusals a COMPILED kernel raises for one row (anything else is a compile refusal of the whole kernel)
IN_KERNEL_REFUSALS = ("output-int64-overflow", "complex-result")
# the refusals of the column READER for a value of one row: an object column holding a float NaN (its missing kind
# is ambiguous, R-A2-3a). A declared loud refusal, counted as its own class, never a value.
READ_REFUSALS = ("object-dtype",)


class Runner:
    """Runs cases through the shipped engine. One instance per process (it owns the kernel module directory)."""

    def __init__(self, engine_ops=None):
        import pandas as pd  # noqa: F401 -- a hard requirement of the sweep

        from pythscribe import wasm
        from pythscribe.decorators import WasmEngineRefusal, WasmOutputOverflow

        if engine_ops is None:
            from pythscribe.data import engine_ops
        self.engine_ops = engine_ops
        self.strict = wasm(fallback="raise")
        self.refusals = (WasmEngineRefusal, WasmOutputOverflow)
        self.dir = Path(tempfile.mkdtemp(prefix="engine_math_"))
        sys.path.insert(0, str(self.dir))
        self._mods = 0

    def load(self, case: dict):
        """The kernel function of `case` (its own module: the engine binds a kernel's source file)."""
        self._mods += 1
        mod = f"engine_math_k{self._mods}"
        (self.dir / f"{mod}.py").write_text(
            kernel_source("k", case["op"], case["classes"], case["result"], case["path"], case["kind"]),
            encoding="utf-8")
        return getattr(__import__(mod), "k")

    def _input(self, case: dict, rows: list[tuple]):
        """The pandas object of one engine call over `rows` (each a full operand tuple): K1 the column of the first
        operands (the others must be constant over `rows`: keyword constants); K2 a frame, one column per operand."""
        import pandas as pd

        cls, src = case["classes"], case.get("source") or default_source(case["kind"], case["classes"])
        if case["kind"] == "k1":
            return _column([r[0] for r in rows], cls[0], src)
        cols = {f: _column([r[j] for r in rows], c, src) for j, (f, c) in enumerate(zip("abc", cls))}
        if src in ("int32", "float32"):
            # a narrow column reaches the kernel through the common row dtype of a frame that also holds a wide one
            # (an all-int32 frame's row dtype is int32, which D-1 does not admit): a column the kernel never reads
            cols["pad"] = pd.Series([0] * len(rows), dtype="int64" if src == "int32" else "float64")
        return pd.DataFrame(cols)

    def _call(self, fn, case: dict, rows: list[tuple]):
        data = self._input(case, rows)
        if case["kind"] == "k1":
            return engine_map(data, fn, engine=self.strict, **dict(zip(ARGS[1:], rows[0][1:])))
        return engine_apply_rows(data, fn, engine=self.strict)

    def handed(self, case: dict, rows: list[tuple]) -> list:
        """What pandas itself hands the kernel for each of `rows` (captured through `engine="python"` on the same
        pandas object the engine call reads): the element (K1) or the row Series (K2)."""
        data = self._input(case, rows)
        got: list = []
        if case["kind"] == "k1":
            data.map(lambda v: got.append(v) or 0)
        else:  # pandas may hand every row in ONE Series object, refilled: keep a copy of each
            data.apply(lambda r: got.append(r.copy()) or 0, axis=1)
        assert len(got) == len(rows), (len(got), len(rows))
        return got

    def observe(self, fn, case: dict, rows: list[tuple]) -> list[tuple]:
        try:
            out = _result_cells(self._call(fn, case, rows))
            assert len(out) == len(rows)
            return out
        except self.refusals as e:
            if len(rows) == 1:
                return [("refuse", e.reason)]
        except Exception as e:  # noqa: BLE001 -- judged against CPython's own exception
            if len(rows) == 1:
                return [("raise", type(e).__name__, str(e))]
        return [self.observe(fn, case, [r])[0] for r in rows]  # a batch stops at its first failing row

    def numpy_differs(self, fn, case: dict, combos: list, py: list) -> bool:
        """Does any cell of the row kernel give another outcome when the fields are the NumPy scalars a numeric row
        dtype hands (a mapping row of `numpy_of` values) than with the Python values `py`?"""
        for c, p in zip(combos, py):
            r = expected(cpython(fn, c, "k2", handed=dict(zip("abc", (numpy_of(v) for v in c)))), case)
            if r != p and not (p == ("refuse", "output-int64-overflow") and r[:2] == ("ok", "int")):
                return True
        return False

    def refusal_of(self, case: dict, fn=None, row: tuple | None = None) -> tuple:
        """The engine's outcome for one cell of a case that must be refused (by default the second value of each
        grid): ("refuse", reason, message), or whatever it did instead."""
        fn = fn if fn is not None else self.load(case)
        row = row if row is not None else tuple(g[1] for g in case["grids"])
        try:
            got = self._call(fn, case, [row])
        except self.refusals as e:
            return ("refuse", e.reason, str(e))
        except Exception as e:  # noqa: BLE001
            return ("raise", type(e).__name__, str(e))
        return ("ok", repr(got.tolist()))

    def none_outcomes(self, case: dict) -> tuple:
        """(engine, pandas' python engine) outcomes of a swept row over an object column with a `None` in the
        middle, and the engine's values for the same column without it."""
        import pandas as pd

        fn = self.load(case)
        sample = {"float": 1.0, "int": 1, "bool": True}  # inside every function's domain
        vals = [sample[case["classes"][0]]] * 2
        kw = dict(zip(ARGS[1:], (sample[c] for c in case["classes"][1:])))

        def outcome(call):
            try:
                return ("ok", [bits(v) for v in call().tolist()])
            except self.refusals as e:
                return ("refuse", e.reason)
            except Exception as e:  # noqa: BLE001
                return ("raise", type(e).__name__, str(e).split("\n")[0])

        s = pd.Series([vals[0], None, vals[1]], dtype=object)
        clean = pd.Series(list(vals), dtype=object)
        return (outcome(lambda: engine_map(s, fn, engine=self.strict, **kw)), outcome(lambda: python_map(s, fn, **kw)),
                outcome(lambda: engine_map(clean, fn, engine=self.strict, **kw)),
                outcome(lambda: python_map(clean, fn, **kw)))

    def local_math_outcome(self, case: dict) -> tuple:
        """(CPython's outcome of the kernel on one value, the engine's outcome on a column)."""
        import pandas as pd

        self._mods += 1
        mod = f"engine_math_k{self._mods}"
        (self.dir / f"{mod}.py").write_text(case["src"], encoding="utf-8")
        fn = getattr(__import__(mod), "k")
        try:
            cp = ("ok", repr(fn(1.5, **case["kw"])))
        except Exception as e:  # noqa: BLE001
            cp = ("raise", type(e).__name__)
        try:
            got = ("ok", repr(engine_map(pd.Series([1.5, 2.5]), fn, engine=self.strict, **case["kw"]).tolist()))
        except self.refusals as e:
            got = ("refuse", e.reason, str(e))
        except Exception as e:  # noqa: BLE001
            got = ("raise", type(e).__name__, str(e))
        return cp, got

    def run_case(self, case: dict, oracle=cpython) -> dict:
        """Run one case; returns {cells, bad: [(operands, expected, got)], compiled}."""
        try:
            fn = self.load(case)
        except Exception as e:  # noqa: BLE001
            return {"cells": 0, "bad": [("<import>", None, repr(e))], "compiled": False, "classes": {}}
        combos = list(itertools.product(*case["grids"]))
        kind = case["kind"]
        # the Python-value outcome, then the outcome on what pandas really hands the kernel (a row kernel's fields
        # are NumPy scalars under a numeric row dtype); where they differ the kernel must not compute: a NumPy int
        # that wraps where the Python int leaves int64 is the declared loud refusal, anything else a refusal of the
        # whole kernel at compile time
        py = [expected(oracle(fn, c, kind), case) for c in combos]
        real_src = kind == "k2" or (case.get("source") or default_source(kind, case["classes"])) != \
            default_source(kind, case["classes"])
        if real_src and combos:
            want = []
            for c, p, h in zip(combos, py, self.handed(case, combos)):
                r = expected(oracle(fn, c, kind, handed=h), case)
                if r == p or (p == ("refuse", "output-int64-overflow") and r[:2] == ("ok", "int")):
                    want.append(p)
                elif r[0] == p[0] == "raise" and r[1] == p[1]:
                    # the same exception class, another message (`math.log(np.int64(0))` goes through `math_1`, so
                    # its message names the float): R-A2-5c's message-only difference, the message being CPython's
                    # own run on the Python value of the row (D-M4-4); counted, never a value or a class
                    want.append(("message-only", r, p))
                else:
                    want.append(("np-differs", r, p))
        else:
            want = py
        got: list = [None] * len(combos)
        # the plain-value cells share batches (K1: one per constant tail; K2: one frame); the raising and refusing
        # cells run alone, because a batch reports only its first failing row
        groups: dict = {}
        for j, (c, w) in enumerate(zip(combos, want)):
            if w[0] == "ok":
                key = tuple(bits(v) for v in c[1:]) if case["kind"] == "k1" else ()
                groups.setdefault(key, []).append(j)
            else:
                groups[("solo", j)] = [j]
        # a kernel the compiler refuses is refused for every row: one probe, never a compile per cell
        probe = self.refusal_of(case, fn, combos[0])
        if probe[0] == "refuse" and probe[1] not in IN_KERNEL_REFUSALS + READ_REFUSALS:
            # a row kernel refused because its operation follows the operand's type protocol is a REFUSAL WITH
            # REASON (the compile does not see the row dtype, so an object frame is refused too). For a table row
            # it is required exactly where the independent domain says the NumPy scalar changes CPython's outcome
            # (`numpy_dependent`); for a composition or a literal exponent it is "justified" when a cell of the case
            # changes, else a conservative refusal (counted: loud, never a value)
            if kind == "k2" and "NumPy scalar" in probe[2]:
                if case["path"] != "expr":
                    dep = next((e["numpy_dependent"] for e in domain() if e["op"] == case["row"][0]
                                and ",".join(e["classes"]) == case["row"][1]), False)
                    if dep:
                        return {"cells": len(combos), "bad": [], "compiled": False, "classes": {},
                                "refused_np": len(combos)}
                else:
                    tag = "refused_np" if self.numpy_differs(fn, case, combos, py) else "refused_np_conservative"
                    return {"cells": len(combos), "bad": [], "compiled": False, "classes": {}, tag: len(combos),
                            "refused_np": len(combos)}
            return {"cells": len(combos), "bad": [("<compile>", None, probe[:2])], "compiled": False,
                    "classes": {}}
        compiled = True
        for idx in groups.values():
            obs = self.observe(fn, case, [combos[j] for j in idx])
            for j, o in zip(idx, obs):
                got[j] = o
        bad, classes = [], {}
        for c, w, g in zip(combos, want, got):
            cl = classify(case, c, w, g)
            if cl[0] == "equal":
                continue
            if cl[0] == "defect":
                bad.append((tuple(bits(v) for v in c), w, g, cl[1]))
            else:  # a documented divergence: counted, with its evidence
                classes.setdefault(cl[0], []).append((c, cl[1]))
        if any(g[0] == "refuse" and g[1] not in IN_KERNEL_REFUSALS + READ_REFUSALS for g in got):
            compiled = False
        return {"cells": len(combos), "bad": bad, "compiled": compiled, "classes": classes}


def run_all(only=None, oracle=cpython) -> dict:
    r = Runner()
    total, bad, per_op, classes = 0, [], {}, {}
    cs = [c for c in cases(r.engine_ops) + literal_power_cases(r.engine_ops) + composite_cases()
          if only is None or only(c)]
    for c in cs:
        res = r.run_case(c, oracle)
        total += res["cells"]
        key = f"{c['op']}({','.join(c['classes'])})"
        agg = per_op.setdefault(key, {"cases": 0, "cells": 0, "bad": 0, "compiled": 0})
        agg["cases"] += 1
        agg["cells"] += res["cells"]
        agg["bad"] += len(res["bad"])
        agg["compiled"] += bool(res["compiled"])
        for name, cells in res["classes"].items():
            agg[name] = agg.get(name, 0) + len(cells)
            classes.setdefault(name, []).extend((c["id"], key) + cell for cell in cells)
        bad += [(c["id"],) + b for b in res["bad"]]
    return {"cases": len(cs), "cells": total, "bad": len(bad), "first_bad": bad[:20], "per_op": per_op,
            "classes": classes}

