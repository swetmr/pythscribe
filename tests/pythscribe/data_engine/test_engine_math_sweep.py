"""The engine's maths rows (`math.sqrt` / `fabs` / `floor` / `ceil` / `trunc` / `isfinite` / `isinf` / `copysign`,
`round(x)`, `min` / `max`, the C-library-valued `math.exp` ... `math.pow`, and `**`) against CPython,
through the shipped path.

  * the generated sweep (`engine_math_sweep.py`): every such row of the engine operation table x the edge catalogue x
    the access paths x the two engine entries (`Series.map`, a `DataFrame.apply(axis=1)` row kernel); value bits,
    result type, exception type and message, or the declared loud refusal (an int result outside int64, a complex
    result). A cell of a C-library-valued row that differs from CPython is classified against MPFR: only a
    documented platform divergence (the engine is the correctly rounded value) passes. The cell count gate: every
    cell of every case ran.
  * the judge's own control: a wrong oracle is RED.
  * one compiler mutant per lowering, and the rows-dropped mutant: each is RED at its witness.
  * what stays refused is refused with its stated reason; a user binding of a builtin's name wins.
"""
from __future__ import annotations

import math
import struct
import warnings

import pytest

from conftest import gate_import, import_module_from

pd = gate_import("pandas")

import engine_math_sweep as S  # noqa: E402
from m3_common import compiler_fault, engine_apply_rows, engine_env, engine_map  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine_ops as EO  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)
STRICT = wasm(fallback="raise")
CASES = S.cases(EO)
_RUNNER = None


def runner() -> S.Runner:
    global _RUNNER
    if _RUNNER is None:
        _RUNNER = S.Runner(EO)
    return _RUNNER


# ------------------------------------------------------------------------------------------ the sweep
def _record(case: dict, res: dict) -> None:
    """With ENGINE_MATH_SWEEP_REPORT=<file>, append the case's cell count and every classified divergence (one
    JSON line per case): the evidence tables are built from this run's own output."""
    import json
    import os

    path = os.environ.get("ENGINE_MATH_SWEEP_REPORT")
    if not path:
        return
    row = {"id": case["id"], "op": case["op"], "classes": case["classes"], "kind": case["kind"],
           "path": case["path"], "cells": res["cells"],
           "classes_found": {k: [[repr(c), repr(d)] for c, d in v] for k, v in res["classes"].items()}}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def test_the_sweep_owns_every_maths_row_of_the_table():
    rows = S.swept_rows(EO)
    ops = {r[0] for r in rows}
    assert ops == {"math.sqrt", "math.fabs", "math.floor", "math.ceil", "math.trunc", "math.isfinite", "math.isinf",
                   "math.copysign", "round", "min", "max", "**"} | set(S.LIBM_OPS)
    assert {r[0] for r in EO.ENGINE_OPS if r[0].startswith("math.")} <= ops  # no `math` row outside the sweep
    for r in rows:  # both engine entries and every access path, per row (and per spelling of `**`)
        mine = [c for c in CASES if c["row"] == (r[0], r[1]) and len(c["classes"]) == len(r[1].split(","))]
        aug = {"aug"} if r[0] == "**" and r[5] == r[1].split(",")[0] else set()
        assert {c["kind"] for c in mine} == {"k1", "k2"} and {c["path"] for c in mine} == set(S.PATHS) | aug, r
        assert {c["op"] for c in mine} == ({"**", "pow"} if r[0] == "**" else {r[0]}), r


@pytest.mark.parametrize("case", CASES, ids=[c["id"] + ":" + c["op"] + "(" + ",".join(c["classes"]) + ")" for c in CASES])
def test_every_cell_equals_cpython(engine_env, case):
    res = runner().run_case(case)
    want = 1
    for g in case["grids"]:
        want *= len(g)
    assert res["cells"] == want, "the cell count gate: every cell of the case ran"
    assert res["compiled"] or res.get("refused_np"), "the kernel was refused at compile time"
    assert not res["bad"], res["bad"][:5]
    if not S.is_libm(case["row"][0], case["result"]):
        assert set(res["classes"]) <= NOT_A_VALUE_CLASSES, \
            "only a C-library-valued row may differ in value"
    _record(case, res)


# the class of a differing cell that is not a value difference: the reader's loud refusal of an object column's NaN
# (a row kernel's exception message is pandas' own row's, so a message difference is a defect, never a class)
NOT_A_VALUE_CLASSES = {"refused-boundary"}


def test_the_domain_manifest_is_cpythons():
    """The required domain is regenerated from CPython and equals the committed one (its decisions included)."""
    import engine_math_domain as D

    assert D.load() == D.generate()
    assert sum(e["decision"] == "admit" for e in D.load()) >= 70


def test_the_coverage_gate_is_green():
    """Every class CPython computes is a table row with CPython's result class and has its generated cases; every
    declared refusal has no row."""
    assert S.coverage_gaps(EO) == []


def test_control_a_dropped_operand_class_is_red():
    """The coverage gate's control: removing one admitted operand class from the table (both copies agree, so the mirror
    gate stays green) turns the coverage gate RED, and the class does NOT become a "must be refused" form."""
    import types

    for drop in (("math.ceil", "bool"), ("min", "int,int"), ("**", "float,int")):
        sabotaged = types.SimpleNamespace(ENGINE_OPS=[r for r in EO.ENGINE_OPS if (r[0], r[1]) != drop])
        gaps = S.coverage_gaps(sabotaged)
        assert any(g.startswith(str(drop)) for g in gaps), (drop, gaps[:3])
        op, cls = drop
        refused = {(c["op"], tuple(c["classes"])) for c in S.refused_cases(sabotaged)}
        spelt = f"{op}({', '.join(S.ARGS[:len(cls.split(','))])})" if op != "**" else "x ** y"
        assert (spelt, tuple(cls.split(","))) not in refused, drop


LITERAL_POWERS = S.literal_power_cases(EO)


@pytest.mark.parametrize("case", LITERAL_POWERS, ids=[c["id"] + ":" + c["op"] for c in LITERAL_POWERS])
def test_every_literal_exponent_equals_cpython(engine_env, case):
    """`x ** <literal>` and `pow(x, <literal>)`: the exponent is read from the kernel's text."""
    res = runner().run_case(case)
    assert res["cells"] == len(case["grids"][0]), "the cell count gate: every cell of the case ran"
    assert res["compiled"] or res.get("refused_np"), "the kernel was refused at compile time"
    if case["row"] == ("**", "int,int"):  # NumPy's int power agrees until it wraps (refused loudly): compiled
        assert res["compiled"], "an int to a non-negative int literal must compile in every kernel"
    assert not res["bad"], res["bad"][:5]
    if case["result"] != "float":
        assert not res["classes"]
    _record(case, res)


def test_the_literal_exponents_cover_both_bases_and_spellings():
    assert {c["classes"][0] for c in LITERAL_POWERS} == {"int", "float"}
    assert {c["row"] for c in LITERAL_POWERS} == {("**", "int,int"), ("**", "int,float"), ("**", "float,int"),
                                                 ("**", "float,float")}
    assert {c["op"].split("(")[0] for c in LITERAL_POWERS} >= {"pow"} and len(LITERAL_POWERS) >= 80


COMPOSITES = S.composite_cases()


def test_control_a_flushed_subnormal_is_not_the_composed_reference(monkeypatch):
    """The composed reference takes the correctly rounded value of each C library call, a zero too: a C library that
    flushes the subnormal `exp(log(5e-324))` to zero (the Windows UCRT; simulated here on `math.exp`) gives CPython's
    `0.0`, and the engine's `5e-324` (the correctly rounded composition) is a host difference, not a defect. Paired
    controls: an engine value that is neither is RED; an exact zero keeps CPython's sign; and with the C library's
    zero taken as the reference (the earlier rule) the engine's value is RED."""
    gate_import("gmpy2")
    case = next(c for c in COMPOSITES if c["op"] == "math.exp(math.log(math.fabs(x)))" and c["kind"] == "k1")
    tiny = 5e-324
    x = math.log(tiny)
    real_exp = math.exp
    monkeypatch.setattr(S.math, "exp", lambda v: 0.0 if v == x else real_exp(v))
    hexof = lambda v: struct.pack("<d", v).hex()  # noqa: E731
    want = S.expected(("ok", "float", hexof(0.0)), case)
    assert S.composed_reference(case, (tiny, 1.0)) == ("ok", "float", hexof(tiny))
    assert S.classify(case, (tiny, 1.0), want, ("ok", "float", hexof(tiny)))[0] == "host-composed"
    assert S.classify(case, (tiny, 1.0), want, ("ok", "float", hexof(2 * tiny)))[0] == "defect"
    for fn, arg in ((math.sin, -0.0), (math.sin, 0.0), (math.atan, -0.0), (math.log, 1.0)):  # exact zeros
        assert hexof(S._cr_call(f"math.{fn.__name__}", fn, arg)) == hexof(fn(arg)), (fn, arg)
    real_ref = S.reference
    monkeypatch.setattr(S, "reference", lambda op, xs: 0.0 if op == "math.exp" and xs == (x,) else real_ref(op, xs))
    assert S.classify(case, (tiny, 1.0), want, ("ok", "float", hexof(tiny)))[0] == "defect"


@pytest.mark.parametrize("case", COMPOSITES, ids=[c["id"] + ":" + c["op"] for c in COMPOSITES])
def test_every_composition_equals_cpython(engine_env, case):
    res = runner().run_case(case)
    assert res["cells"] == len(S.FLOATS) ** 2, "the cell count gate: every cell of the case ran"
    assert res["compiled"] or res.get("refused_np"), "the kernel was refused at compile time"
    assert not res["bad"], res["bad"][:5]
    _record(case, res)


def test_the_polars_entry_runs_the_same_kernels(engine_env):
    """`map_batches(wasm(f))` on a polars column: every one-operand row (a Float64 / Int64 / Boolean column) over the
    same catalogue (the cells where CPython returns a value), judged the same way."""
    pl = gate_import("polars")
    rt = {"float": pl.Float64, "int": pl.Int64, "bool": pl.Boolean}
    ran = 0
    for case in CASES:
        if case["kind"] != "k1" or case["path"] != "param" or len(case["classes"]) != 1 \
                or case["source"] != S.default_source("k1", case["classes"]):
            continue
        fn = runner().load(case)
        grid = case["grids"][0]
        want = [(x, S.expected(S.cpython(fn, (x,)), case)) for x in grid]
        xs = [x for x, w in want if w[0] == "ok"]
        got = pl.DataFrame({"x": xs}, schema={"x": rt[case["classes"][0]]}).select(
            pl.col("x").map_batches(wasm(fn, fallback="raise"), return_dtype=rt[case["result"]])).to_series()
        cells = S._result_cells(pd.Series(got.to_numpy()))
        assert len(cells) == len(xs)
        verdicts = [S.classify(case, (x,), w, g) for x, w, g in zip(xs, [w for _, w in want if w[0] == "ok"], cells)]
        assert not [v for v in verdicts if v[0] == "defect"], (case["id"], verdicts)
        if not S.is_libm(case["row"][0], case["result"]):
            assert all(v[0] == "equal" for v in verdicts), case["id"]
        ran += len(xs)
    assert ran >= 18 * 30 + 8 * 10  # every one-operand row ran (the float rows and the int / bool ones)


REFUSED_FORMS = S.refused_cases(EO)


def test_the_refused_forms_are_the_tables_complement():
    ops = {c["op"].split("(")[0] for c in REFUSED_FORMS}
    assert {"min", "max", "round", "math.copysign", "math.fmod", "math.hypot", "math.exp", "math.pow", "x ** y",
            "x ** -1", "pow"} <= ops
    assert len(REFUSED_FORMS) >= 100 and all(c["kind"] == "k1" for c in REFUSED_FORMS)


@pytest.mark.parametrize("case", REFUSED_FORMS,
                         ids=[c["id"] + ":" + c["op"] + "[" + ",".join(c["classes"]) + "]" for c in REFUSED_FORMS])
def test_every_form_without_a_row_is_refused(engine_env, case):
    got = runner().refusal_of(case)
    assert got[0] == "refuse", got  # never a value
    assert got[1] not in S.IN_KERNEL_REFUSALS, got  # refused at COMPILE time, not row by row
    if case["typed"]:  # the form has one CPython result type: the operation table is what refuses it
        assert got[1] == "engine-op-not-admitted", got


BYPASSED = [
    ("def k(x: float) -> float:\n    return min(x)\n", 1.5),
    ("def k(x: float) -> float:\n    return min(x, 1)\n", 1.5),
    ("def k(x: float) -> float:\n    return round(x, 2)\n", 1.5),
    ("import math\ndef k(x: float) -> float:\n    return math.hypot(x, 1.0)\n", 1.5),
    ("import math\ndef k(x: bool) -> float:\n    return math.copysign(x, 1.0)\n", True),
    ("import math\ndef k(x: bool) -> float:\n    return math.fmod(x, 1.0)\n", True),
    ("import math\ndef k(x: float) -> float:\n    return math.fmod(x, 1.0)\n", 1.5),
]


@pytest.mark.parametrize("src,x", BYPASSED, ids=[b[0].split("return ")[1].strip() for b in BYPASSED])
def test_with_the_table_bypassed_the_lowering_itself_refuses(compiler_fault, tmp_path, src, x):
    """The second line behind the table: a call form the lowering cannot compute is refused by the lowering too
    (the table-bypass mutant reaches it), never lowered to some value."""
    path = tmp_path / "k.py"
    path.write_text(src, encoding="utf-8")
    fn = import_module_from(path).k
    compiler_fault("engine_table_bypass")
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(pd.Series([x]), fn, engine=STRICT)
    assert "has no lowering" in str(ei.value), str(ei.value)


def test_control_a_wrong_oracle_is_red(engine_env):
    """The judge is not vacuous: an oracle whose zeros lose their sign, or whose ints are off by one, is RED."""
    def wrong(fn, operands, kind="k1", handed=None):
        o = S.cpython(fn, operands, kind, handed)
        if o[:2] == ("ok", "float") and o[2] == S.bits(-0.0)[1]:
            return ("ok", "float", S.bits(0.0)[1])
        if o[:2] == ("ok", "int"):
            return ("ok", "int", o[2] + 1)
        return o

    for op, classes in (("math.copysign", ["float", "float"]), ("round", ["float"])):
        case = next(c for c in CASES if c["op"] == op and c["classes"] == classes and c["path"] == "param"
                    and c["kind"] == "k1")
        assert runner().run_case(case)["bad"] == []
        assert runner().run_case(case, wrong)["bad"], op


# ------------------------------------------------------------------------- the compiler mutants (controls)
def _one(src: str, x, dtype: str, **kw):
    """The engine's outcome for one value, and CPython's, as sweep observations."""
    import tempfile
    from pathlib import Path

    path = Path(tempfile.mkdtemp(prefix="engine_math_w_")) / "w.py"
    path.write_text(src, encoding="utf-8")
    fn = import_module_from(path).k
    case = {"kind": "k1", "result": "", "classes": [{"float64": "float", "int64": "int", "bool": "bool"}[dtype]]
            + ["float"] * len(kw)}
    row = (x,) + tuple(kw.values())
    r = runner()
    return r.observe(fn, case, [row])[0], S.expected(S.cpython(fn, row), case)


MUTANTS = [
    ("engine_round_nearest_dropped", "def k(x: float) -> int:\n    return round(x)\n", 1.5, {}),
    ("engine_copysign_sign_dropped", "import math\ndef k(x: float, y: float) -> float:\n    return math.copysign(x, y)\n",
     1.0, {"y": -0.0}),
    ("engine_min_max_swapped", "def k(x: float, y: float) -> float:\n    return min(x, y)\n", 1.0, {"y": 2.0}),
    ("engine_min_max_swapped", "def k(x: float, y: float) -> float:\n    return max(x, y)\n", 1.0, {"y": 2.0}),
    # the shared int cell of `math.trunc` / `round` / `math.floor` (its NaN / infinity / range guards removed)
    ("float_to_int_trunc_sat", "import math\ndef k(x: float) -> int:\n    return math.trunc(x)\n", math.nan, {}),
    ("float_to_int_trunc_sat", "def k(x: float) -> int:\n    return round(x)\n", math.inf, {}),
    ("float_to_int_trunc_sat", "import math\ndef k(x: float) -> int:\n    return math.floor(x)\n", 1e19, {}),
    # the correctly rounded routines: the link step skipped, or a host import in place of the routine (the module
    # then imports something, which the import rule refuses); the typed `pow` decision off (no routine for a float
    # `**`)
    ("engine_link_skipped", "import math\ndef k(x: float) -> float:\n    return math.exp(x)\n", 1.0, {}),
    ("engine_link_skipped", "def k(x: float, y: float) -> float:\n    return x ** y\n", 2.0, {"y": 0.5}),
    ("crm_host_import", "import math\ndef k(x: float) -> float:\n    return math.sin(x)\n", 1.0, {}),
    ("engine_pow_probe_off", "def k(x: float, y: float) -> float:\n    return x ** y\n", 2.0, {"y": 0.5}),
    ("engine_pow_probe_off", "import math\ndef k(x: float, y: float) -> float:\n    return math.pow(x, y)\n", 2.0, {"y": 3.0}),
    # the shared cells around the routines: the domain / range guards of the one-argument functions, the special
    # cases of `**`, the zero base of the int `**`
    ("math_guards_off", "import math\ndef k(x: float) -> float:\n    return math.log(x)\n", -1.0, {}),
    ("math_guards_off", "import math\ndef k(x: float) -> float:\n    return math.exp(x)\n", 1000.0, {}),
    ("math_guards_off", "import math\ndef k(x: float) -> float:\n    return math.sin(x)\n", math.inf, {}),
    ("math_guards_off", "import math\ndef k(x: float) -> float:\n    return math.acos(x)\n", 2.0, {}),
    ("nc36b_pow_zero_base_early", "def k(x: float, y: float) -> float:\n    return x ** y\n", 0.0, {"y": -math.inf}),
    ("nc36c_pow_neg_overflow_dropped", "def k(x: float, y: float) -> float:\n    return x ** y\n", -1e300, {"y": 1.5}),
    ("int_pow_zero_base_ovf", "def k(x: int, y: int) -> int:\n    return x ** y\n", 0, {"y": -1}),
    # a NaN operand: a correctly rounded routine / `**` return CPython's operand (sign and payload)
    ("engine_libm_nan_dropped", "import math\ndef k(x: float) -> float:\n    return math.exp(x)\n", S.F_NAN_NEG, {}),
    ("engine_libm_nan_dropped", "import math\ndef k(x: float, y: float) -> float:\n    return math.atan2(x, y)\n",
     S.F_NAN_PAYLOAD, {"y": 1.0}),
    ("engine_libm_nan_dropped", "def k(x: float, y: float) -> float:\n    return x ** y\n", S.F_NAN_NEG, {"y": 2.0}),
]


@pytest.mark.parametrize("fault,src,x,kw", MUTANTS, ids=[f"{m[0]}-{i}" for i, m in enumerate(MUTANTS)])
def test_control_each_lowering_mutant_is_red_at_its_witness(compiler_fault, fault, src, x, kw):
    dtype = {float: "float64", int: "int64", bool: "bool"}[type(x)]
    clean, want = _one(src, x, dtype, **kw)
    assert clean == want  # the shipped compiler: CPython's outcome
    compiler_fault(fault)
    mutant, _ = _one(src, x, dtype, **kw)
    assert mutant != want, (fault, mutant)


def test_control_the_rows_are_consulted(compiler_fault):
    """With the maths rows removed from the table walk every such call is refused: the rows are not dead."""
    src = "import math\ndef k(x: float) -> float:\n    return math.sqrt(x)\n"
    assert _one(src, 4.0, "float64")[0] == ("ok", "float", S.bits(2.0)[1])
    compiler_fault("engine_math_rows_dropped")
    assert _one(src, 4.0, "float64")[0] == ("refuse", "engine-op-not-admitted")
    for body in ("math.exp(x)", "math.atan2(x, 2.0)", "math.pow(x, 2.0)", "x ** 0.5", "pow(x, 2.0)"):
        src = f"import math\ndef k(x: float) -> float:\n    return {body}\n"
        assert _one(src, 4.0, "float64")[0] == ("refuse", "engine-op-not-admitted"), body


# ---------------------------------------------------------------------------------- the stated refusals
REFUSED = [  # (kernel, a phrase of the stated reason, the column: the engine types a parameter from its column)
    ("def k(x: int) -> int:\n    return x ** -2\n", "write the base as `float(x)`", [2, 3]),
    ("def k(x: bool) -> float:\n    return x ** 0.5\n", "`bool ** float`", [True, False]),
    ("import math\ndef k(x: bool) -> float:\n    return math.pow(x, 2.0)\n", "`math.pow(bool,float)`", [True, False]),
    ("import math\ndef k(x: float) -> float:\n    return math.hypot(x, 1.0)\n", "fused multiply-add", [1.5, 2.5]),
    ("def k(x: float) -> float:\n    return round(x, 2)\n", "number-to-text codec", [1.5, 2.5]),
    ("def k(x: float) -> float:\n    return min(x, 1)\n", "one of the arguments", [1.5, 2.5]),
    ("def k(x: float) -> float:\n    return max(1, x)\n", "one of the arguments", [1.5, 2.5]),
    ("def k(x: float) -> float:\n    return min(x, 1.0, 2)\n", "one of the arguments", [1.5, 2.5]),
    ("def k(x: float) -> float:\n    return min(x)\n", "one argument", [1.5, 2.5]),
]


@pytest.mark.parametrize("src,phrase,values", REFUSED,
                         ids=[r[0].split("return ")[1].strip() + ":" + type(r[2][0]).__name__ + "->" + r[0].split("-> ")[1].split(":")[0]
                              for r in REFUSED])
def test_what_stays_refused_states_its_reason(engine_env, tmp_path, src, phrase, values):
    path = tmp_path / "k.py"
    path.write_text(src, encoding="utf-8")
    fn = import_module_from(path).k
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(pd.Series(values), fn, engine=STRICT)
    assert ei.value.reason == "engine-op-not-admitted" and phrase in str(ei.value), str(ei.value)


def test_the_refused_float_power_rewrite_is_cpythons_value(engine_env, tmp_path):
    """The refusal of `int ** <negative literal>` names the rewrite `float(x) ** -n`: that kernel compiles and is
    what CPython's `long_pow` computes for the original expression."""
    path = tmp_path / "k.py"
    path.write_text("def k(x: int) -> float:\n    return float(x) ** -2\n", encoding="utf-8")
    fn = import_module_from(path).k
    xs = [1, 2, 3, -7, 2 ** 31, 2 ** 53 + 1]
    case = {"op": "**", "row": ("**", "float,int"), "result": "float", "path": "param"}
    got = S._result_cells(engine_map(pd.Series(xs), fn, engine=STRICT))
    for x, g in zip(xs, got):
        assert S.classify(case, (float(x), -2), ("ok",) + S.bits(x ** -2), g)[0] != "defect", x


# --------------------------------------------------------------- the documentation's own examples
DOCUMENTED = [  # (kernel body, parameter class, operand, what docs/known-limitations.md says happens, constants)
    ("math.log(x)", "float", 0.0, ValueError, {}), ("math.sin(x)", "float", math.inf, ValueError, {}),
    ("math.acos(x)", "float", 2.0, ValueError, {}), ("math.exp(x)", "float", 1000.0, OverflowError, {}),
    ("x ** 400", "float", 10.0, OverflowError, {}), ("x ** -1.0", "float", 0.0, ZeroDivisionError, {}),
    ("math.pow(x, -1.0)", "float", 0.0, ValueError, {}), ("x ** y", "float", 1.0, 1.0, {"y": math.nan}),
    ("x ** 0.0", "float", math.nan, 1.0, {}), ("x ** 0.5", "float", -8.0, "complex-result", {}),
    ("x ** -1", "float", 4.0, 0.25, {}), ("2 ** x", "float", 0.5, 2 ** 0.5, {}),
    ("x ** y", "int", 0, ZeroDivisionError, {"y": -1}), ("x ** y", "int", 2, "output-int64-overflow", {"y": -1}),
    ("float(x) ** -2", "int", 4, 0.0625, {}),
]


@pytest.mark.parametrize("body,cls,x,want,kw", DOCUMENTED, ids=[f"{d[0]} at {d[2]!r}" for d in DOCUMENTED])
def test_the_documented_examples_hold(engine_env, tmp_path, body, cls, x, want, kw):
    """Each example of the user documentation's maths section, through the shipped path: the error CPython raises,
    the special case's value, or the named refusal of that row. CPython itself is asked too, so the documentation,
    the engine and CPython are compared in one place."""
    ret = "int" if cls == "int" and "float(" not in body else "float"
    sig = ", ".join([f"x: {cls}"] + [f"{k}: {type(v).__name__}" for k, v in kw.items()])
    path = tmp_path / "k.py"
    path.write_text(f"import math\ndef k({sig}) -> {ret}:\n    return {body}\n", encoding="utf-8")
    fn = import_module_from(path).k
    call = lambda: engine_map(pd.Series([x], dtype=S.DTYPE[cls]), fn, engine=STRICT, **kw)  # noqa: E731
    if isinstance(want, str):  # a refusal of that row: CPython's value is not of the column's type
        assert type(fn(x, **kw)).__name__ != ret
        with pytest.raises(Exception) as ei:
            call()
        assert getattr(ei.value, "reason", None) == want, ei.value
    elif isinstance(want, type):
        with pytest.raises(want) as eo:
            fn(x, **kw)
        with pytest.raises(want) as ei:
            call()
        assert str(ei.value) == str(eo.value)
    else:
        assert S.bits(fn(x, **kw)) == S.bits(want)  # the documentation's value is CPython's
        assert [S.bits(v) for v in call().tolist()] == [S.bits(want)]


def test_the_documented_rewrites_of_a_square_and_a_square_root_are_the_same_value(engine_env, tmp_path):
    """The cost note says `x * x` is the engine's `x ** 2` wherever the result is finite, and `math.sqrt(x)` its
    `x ** 0.5` for a positive `x` (both sides correctly rounded): checked on the engine itself, bit for bit."""
    import random

    def kernel(body):
        path = tmp_path / f"k{abs(hash(body))}.py"
        path.write_text(f"import math\ndef k(x: float) -> float:\n    return {body}\n", encoding="utf-8")
        return import_module_from(path).k

    r = random.Random(617)
    xs = [r.uniform(-1e3, 1e3) for _ in range(20000)] + [math.exp(r.uniform(-300, 300)) * r.choice((-1, 1))
                                                         for _ in range(20000)]
    xs += [v for v in S.LIBM_FLOATS if math.isfinite(v) and abs(v) < 1e150]
    col = pd.Series(xs)
    sq, mul = engine_map(col, kernel("x ** 2"), engine=STRICT), engine_map(col, kernel("x * x"), engine=STRICT)
    assert len(sq) == len(xs) > 40000 and S._result_cells(sq) == S._result_cells(mul)
    pos = pd.Series([abs(v) for v in xs if v != 0.0])
    half = engine_map(pos, kernel("x ** 0.5"), engine=STRICT)
    root = engine_map(pos, kernel("math.sqrt(x)"), engine=STRICT)
    assert len(half) > 40000 and S._result_cells(half) == S._result_cells(root)


# ------------------------------------------------------------------------------------ name binding
SHADOWS = [
    # a module-level binding of the name is the user's object in CPython, never the builtin / the `math` module
    ("min", "def min(a: float, b: float) -> float:\n    return a + b\n\ndef k(x: float) -> float:\n    return min(x, 1.0)\n"),
    ("round", "def round(a: float) -> int:\n    return 7\n\ndef k(x: float) -> int:\n    return round(x)\n"),
    ("max", "max = min\n\ndef k(x: float) -> float:\n    return max(x, 1.0)\n"),
    ("math", "class M:\n    def trunc(self, v):\n        return 7\n\nmath = M()\n\ndef k(x: float) -> int:\n"
             "    return math.trunc(x)\n"),
]


@pytest.mark.parametrize("name,src", SHADOWS, ids=[s[0] for s in SHADOWS])
def test_a_module_binding_of_the_name_is_never_lowered_as_the_builtin(engine_env, tmp_path, name, src):
    """The kernel is compiled from its own source and would not see the module's binding: it is refused naming the
    binding (the engine's binding authority), so the builtin's value is never returned for the user's function."""
    path = tmp_path / "k.py"
    path.write_text(src, encoding="utf-8")
    fn = import_module_from(path).k
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(pd.Series([1.5, 2.5, -0.0]), fn, engine=STRICT)
    assert f"`{name}`" in str(ei.value), str(ei.value)


def test_a_local_binding_of_the_name_is_never_lowered_as_the_builtin(engine_env, tmp_path):
    """`round = 3; round(x)` is CPython's TypeError: the kernel is refused (or raises), never the builtin's value."""
    path = tmp_path / "k.py"
    path.write_text("def k(x: float) -> int:\n    round = 3\n    return round(x)\n", encoding="utf-8")
    fn = import_module_from(path).k
    with pytest.raises((WasmEngineRefusal, TypeError)):
        engine_map(pd.Series([1.5]), fn, engine=STRICT)


LOCAL_MATH = S.local_math_cases(EO)


@pytest.mark.parametrize("case", LOCAL_MATH, ids=[c["id"] + ":" + c["expr"] for c in LOCAL_MATH])
def test_a_local_binding_of_math_is_never_read_as_the_module(engine_env, case):
    """With a parameter or a local named `math`, `math.f(x)` is CPython's attribute of that VALUE (AttributeError
    for a number), although the module imports `math`: the kernel is refused, never lowered as the math function."""
    cp, got = runner().local_math_outcome(case)
    assert cp == ("raise", "AttributeError"), cp
    assert got[:2] == ("refuse", "binding-not-modelled") and "binds `math` locally" in got[2], got


def test_a_local_named_math_that_is_only_a_number_still_compiles(engine_env, tmp_path):
    path = tmp_path / "k.py"
    path.write_text("import math\n\n\ndef k(x: float) -> float:\n    math = x * 2.0\n    return math + 1.0\n",
                    encoding="utf-8")
    fn = import_module_from(path).k
    assert engine_map(pd.Series([1.5, 2.5]), fn, engine=STRICT).tolist() == [4.0, 6.0]


# ------------------------------------------------------------------------------- missing values
NONE_CASES = S.none_cases(EO)


@pytest.mark.parametrize("case", NONE_CASES, ids=[c["id"] + ":" + c["op"] + "(" + ",".join(c["classes"]) + ")" for c in NONE_CASES])
def test_a_none_operand_raises_cpythons_typeerror(engine_env, case):
    """An object column with a `None`: every swept function raises TypeError in CPython; the engine raises the same
    type with the same message, and computes the same values when the `None` is absent."""
    eng, ora, eng_clean, ora_clean = runner().none_outcomes(case)
    assert ora[:2] == ("raise", "TypeError"), ora
    assert eng == ora
    assert eng_clean == ora_clean and eng_clean[0] == "ok"


NA_BODIES = [("math.exp(x)", "float"), ("math.log(x)", "float"), ("math.atan2(x, 1.0)", "float"),
             ("math.pow(x, 2.0)", "float"), ("math.sqrt(x)", "float"), ("math.floor(x)", "int"), ("math.ceil(x)", "int"), ("math.trunc(x)", "int"),
             ("round(x)", "int"), ("math.fabs(x)", "float"), ("max(x, 1.0)", "float"), ("min(1.0, x)", "float"),
             ("math.copysign(1.0, x)", "float"), ("math.isinf(x)", "bool"),
             ("math.isfinite(x)", "bool"), ("x ** 2.0", "float"), ("pow(x, 2.0)", "float")]


def _outcome(call):
    try:
        r = call()
        return ("ok", str(r.dtype), [S.bits(v) for v in r.tolist()])
    except WasmEngineRefusal as e:
        return ("refuse", e.reason)
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e).__name__, str(e).split("\n")[0])


@pytest.mark.parametrize("dtype,vals", [("Float64", [1.5, pd.NA, -2.5]), ("Int64", [2, pd.NA, -3])])
@pytest.mark.parametrize("body,ret", NA_BODIES, ids=[b[0] for b in NA_BODIES])
def test_a_masked_column_with_pd_na_equals_pandas(engine_env, tmp_path, body, ret, dtype, vals):
    """`Series.map` on a masked column hands the function a NaN for a `pd.NA` cell: the engine's result, or its
    exception and message, is the one `engine="python"` gives on the same Series."""
    path = tmp_path / "k.py"
    path.write_text(f"import math\ndef k(x) -> {ret}:\n    return {body}\n", encoding="utf-8")
    fn = import_module_from(path).k
    s = pd.Series(vals, dtype=dtype)
    want = _outcome(lambda: s.map(fn))
    assert want[0] in ("ok", "raise")
    assert _outcome(lambda: engine_map(s, fn, engine=STRICT)) == want


@pytest.mark.parametrize("body,ret", NA_BODIES[:10], ids=[b[0] for b in NA_BODIES[:10]])
def test_a_pd_na_row_field_is_refused_by_name_never_a_value(engine_env, tmp_path, body, ret):
    """In a row kernel a masked field IS `pd.NA` (pandas' row), where CPython raises TypeError: the engine's
    declared answer is the `na-operation` refusal naming the row (D-3), never a value."""
    path = tmp_path / "k.py"
    path.write_text(f"import math\ndef k(row) -> {ret}:\n    x = row[\"a\"]\n    return {body}\n", encoding="utf-8")
    fn = import_module_from(path).k
    df = pd.DataFrame({"a": pd.Series([1.5, pd.NA], dtype="Float64"), "b": pd.Series([1.0, 2.0], dtype="Float64")})
    with pytest.raises(TypeError):
        df.apply(fn, axis=1)
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_apply_rows(df, fn, engine=STRICT)
    assert ei.value.reason == "na-operation", str(ei.value)


# --------------------------------------------- a composition's two-NaN cell is judged by the documented rule (#676)
# Windows' CPython returns the second NaN of a two-NaN `+`, the engine the first (`engine_host_divergences.json`,
# `two-nan-propagation`; docs/known-limitations.md). Inside a composition the cell is judged by that rule too: the
# composed reference takes the engine's documented NaN there, and `classify` judges both sides by their rows.
def _nan_bits(b: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", b))[0]


_PAY, _NEG_PAY = _nan_bits(0x7FF8000000000001), _nan_bits(0xFFF80000DEADBEEF)


def _f(v: float) -> tuple:
    return ("ok", "float", struct.pack("<d", v).hex())


def _composite(cid: str) -> dict:
    return next(c for c in COMPOSITES if c["id"] == cid)


@pytest.mark.parametrize("cid", ["c79_k1", "c79_k2", "c86_k1", "c86_k2"])
@pytest.mark.parametrize("host", ["linux-x86_64", "windows-x86_64"])
def test_a_compositions_two_nan_cell_is_judged_by_each_hosts_row(monkeypatch, cid, host):
    """The cell `x, y` = two different NaNs: the engine returns the first (its row). CPython's first NaN (Linux) is
    equal on every host; its second NaN (Windows) is documented where the host's row names it and RED elsewhere."""
    monkeypatch.setattr(S, "this_host", lambda: host)
    case, ops = _composite(cid), (_PAY, _NEG_PAY)
    got = _f(S.nan_of("first", ops))
    assert S.classify(case, ops, got, got) == ("equal",)
    verdict = S.classify(case, ops, _f(S.nan_of("second", ops)), got)
    if host == "windows-x86_64":
        assert verdict == ("host-two-nan", {"entry": "two-nan-propagation"}), verdict
    else:
        assert verdict[0] == "defect", verdict


@pytest.mark.parametrize("plant", ["engine-sign-flipped", "engine-canonical", "cpython-canonical",
                                   "cpython-sign-flipped"])
def test_control_a_compositions_two_nan_cell_outside_its_rows_is_red(monkeypatch, plant):
    monkeypatch.setattr(S, "this_host", lambda: "windows-x86_64")
    case, ops = _composite("c79_k1"), (_PAY, _NEG_PAY)
    got, want = _f(S.nan_of("first", ops)), _f(S.nan_of("second", ops))
    canonical = _nan_bits(0x7FF8000000000000)
    if plant == "engine-sign-flipped":
        got = _f(_nan_bits(struct.unpack("<Q", struct.pack("<d", S.nan_of("first", ops)))[0] ^ (1 << 63)))
    elif plant == "engine-canonical":
        got = _f(canonical)
    elif plant == "cpython-canonical":
        want = _f(canonical)
    else:
        want = _f(_nan_bits(struct.unpack("<Q", struct.pack("<d", S.nan_of("second", ops)))[0] ^ (1 << 63)))
    assert S.classify(case, ops, want, got)[0] == "defect"


def test_control_the_composed_reference_without_the_documented_cell_is_red(monkeypatch):
    """The composed reference planted back to this CPU's own two-NaN choice (the second, as on Windows): the
    engine's documented first NaN is a defect again (the finding of the Windows run)."""
    monkeypatch.setattr(S, "this_host", lambda: "windows-x86_64")
    def cpu_second(op, fn, a, b):  # (the composition as a CPU that returns the second NaN computes it)
        x, y = (float(v) if isinstance(v, S._TwoNan) else v for v in (a, b))
        r = S.nan_of("second", (x, y)) if S.two_nan_cell(op, (x, y)) else fn(x, y)
        return S._TwoNan(r) if type(r) is float else r

    monkeypatch.setattr(S, "_cr_arith", cpu_second)
    case, ops = _composite("c79_k1"), (_PAY, _NEG_PAY)
    got, want = _f(S.nan_of("first", ops)), _f(S.nan_of("second", ops))
    assert S.classify(case, ops, want, got)[0] == "defect"


@pytest.mark.parametrize("cpu", ["first", "second"])
def test_the_composed_reference_takes_the_documented_nan_whatever_the_cpu(monkeypatch, cpu):
    """The composed reference does not depend on which NaN this CPU's `+ - * /` returns of two (a simulated CPU that
    returns the `cpu` operand's): at every documented two-NaN cell of the composition, the outer `+` included, it takes
    the engine's documented NaN and records the cell."""
    import operator
    import types

    def two(fn):
        def op(a, b):
            if isinstance(a, float) and isinstance(b, float) and a != a and b != b:
                return S.nan_of(cpu, (a, b))
            return fn(a, b)
        return op

    fake = types.SimpleNamespace(add=two(operator.add), sub=two(operator.sub), mul=two(operator.mul),
                                 truediv=two(operator.truediv))
    monkeypatch.setattr(S, "operator", fake)
    ops = (_PAY, _NEG_PAY)
    for cid in ("c79_k1", "c86_k1"):
        assert S.composed_reference(_composite(cid), ops) == _f(S.nan_of("first", ops)), cid
        assert [c[0] for c in S._COMPOSED_TWO_NAN][-1] == "+", (cid, S._COMPOSED_TWO_NAN)
    assert [c[0] for c in S._COMPOSED_TWO_NAN] == ["+"]  # c86: asin(sin(x)) + acos(cos(y)): only the outer `+`
    # an operation's result keeps the rule for the next one (here a one-NaN `+` feeding the two-NaN `+`)
    x, y = S._CR(_PAY), S._CR(_NEG_PAY)
    got = (x + 1.0) + (y + 1.0)
    assert struct.pack("<d", got) == struct.pack("<d", S.nan_of("first", ops)) and isinstance(got, S._TwoNan)


def test_control_a_compositions_one_nan_result_that_is_not_cpythons_is_red():
    """No two-NaN cell in the composition (one NaN operand): a NaN result is CPython's bit for bit, or a defect."""
    case, ops = _composite("c86_k1"), (_PAY, 1.0)
    ref = S.composed_reference(case, ops)
    assert S._COMPOSED_TWO_NAN == [] and ref[0] == "ok"
    flipped = _f(_nan_bits(int.from_bytes(bytes.fromhex(ref[2]), "little") ^ (1 << 63)))
    assert S.classify(case, ops, flipped, ref) == ("defect", "a NaN result that is not CPython's (sign / payload)")
