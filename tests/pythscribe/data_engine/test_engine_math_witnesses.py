"""The engine's maths admission at its sharpest witnesses, each run through the shipped path, with the paired
control of every check that closes one (the compiler mutant, or the binding authority's resolution narrowed back).

  * a row kernel's field is a NumPy scalar under a numeric row dtype: `math.floor` / `ceil` / `trunc` of an int,
    `round` of a comparison's `np.bool_`, `**` over a field are refused with the reason, and the default fallback
    gives pandas' own result;
  * a `None` slot followed by an argument that can raise: refused (CPython's later exception wins), and the default
    fallback raises CPython's exception; a slot whose later siblings cannot raise still compiles;
  * `math.fmod`: refused at compile time on the engine path (CPython returns the host C library's `fmod` for a NaN
    operand, which differs between C libraries); through every row source and both operand orders, a signalling or
    quiet NaN operand, one or two of them: `fallback="raise"` refuses with the table's reason, and the default
    fallback returns CPython's exact bits;
  * a log of a pandas integer row field: CPython's message for the NumPy scalar pandas hands the UDF;
  * a module-supplied builtins namespace: the namespace's callable, never the builtin, on both lanes.
"""
from __future__ import annotations

import math
import struct
import warnings

import pytest

from conftest import gate_import, import_module_from

pd = gate_import("pandas")
np = gate_import("numpy")

import engine_math_sweep as S  # noqa: E402
from m3_common import compiler_fault, engine_apply_rows, engine_env, engine_map, python_map  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)
STRICT = wasm(fallback="raise")


def _kernel(tmp_path, src: str, name: str = "k"):
    path = tmp_path / f"m{abs(hash(src))}.py"
    path.write_text(src, encoding="utf-8")
    return getattr(import_module_from(path), name)


def _outcome(call):
    try:
        r = call()
        return ("ok", [S.bits(v) for v in r.tolist()])
    except WasmEngineRefusal as e:
        return ("refuse", e.reason, str(e))
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e).__name__, str(e).split("\n")[0])


# ------------------------------------------------------------- the exception message of a row field's log
# The message is decided by the operand's type (`mathmodule.c`: `loghelper` for an `int`, `math_1` -- which names the
# converted float -- for anything else, a `numpy.int64` included), and the operand is what pandas hands the UDF.
LOG_FRAMES = [
    ("int64", lambda v: pd.DataFrame({"a": pd.Series([v], dtype="int64")})),
    ("Int64", lambda v: pd.DataFrame({"a": pd.Series([v], dtype="Int64")})),
    ("int64+float64", lambda v: pd.DataFrame({"a": pd.Series([v], dtype="int64"), "b": [1.5]})),
    ("int64+str", lambda v: pd.DataFrame({"a": pd.Series([v], dtype="int64"), "s": ["x"]})),
    ("int64+bool", lambda v: pd.DataFrame({"a": pd.Series([v], dtype="int64"), "t": [True]})),
    ("Int64+Float64", lambda v: pd.DataFrame({"a": pd.Series([v], dtype="Int64"),
                                              "b": pd.Series([1.0], dtype="Float64")})),
]


@pytest.mark.parametrize("frame,make", LOG_FRAMES, ids=[f[0] for f in LOG_FRAMES])
@pytest.mark.parametrize("f", ["log", "log2", "log10"])
@pytest.mark.parametrize("v", [0, -1])
def test_a_log_of_a_row_field_raises_pandas_own_message(engine_env, tmp_path, frame, make, f, v):
    """`math.log` of an int64 row field and its row-shape siblings: the engine's exception is the one pandas' own
    `engine="python"` run raises for that row (type AND message), whatever the row dtype hands the UDF."""
    fn = _kernel(tmp_path, f"import math\n\n\ndef k(row) -> float:\n    return math.{f}(row[\"a\"])\n")
    df = make(v)
    want = _outcome(lambda: df.apply(fn, axis=1))
    got = _outcome(lambda: engine_apply_rows(df, fn, engine=STRICT))
    assert want[0] == "raise", want
    if frame == "Int64+Float64":
        # a masked int column under a masked float row dtype: the reader's declared loud refusal (D-1); a NumPy int
        # under float64 is admitted (OQ1 (a)): its row field is pandas' `np.float64`, and the message is CPython's
        assert got[:2] == ("refuse", "row-conversion-not-exact"), got
        return
    assert got == want, (got, want)
    with pytest.raises(ValueError) as ei:  # the KERNEL raised it (never CPython against CPython)
        engine_apply_rows(df, fn, engine=STRICT)
    assert any("raised inside the engine kernel" in n for n in getattr(ei.value, "__notes__", [])), ei.value


def test_the_row_replay_control(engine_env, tmp_path, monkeypatch):
    """The paired control of the replay: with the previous stand-in row (Python values) the message of an `int64`
    row loses its `got 0.0` and the witness goes RED."""
    from pythscribe.data import engine as E

    fn = _kernel(tmp_path, "import math\n\n\ndef k(row) -> float:\n    return math.log(row[\"a\"])\n")
    df = pd.DataFrame({"a": pd.Series([0], dtype="int64")})
    want = _outcome(lambda: df.apply(fn, axis=1))
    assert want == ("raise", "ValueError", "expected a positive input, got 0.0")

    def stand_in(udf, frame, args, kwargs, reports):
        def rerun(row, etype):
            try:
                fn({k: int(frame[k].iloc[row]) for k in frame.columns})
            except BaseException as e:  # noqa: BLE001
                return e if isinstance(e, etype) else None
        return rerun

    monkeypatch.setattr(E, "_rerun_row", stand_in)
    got = _outcome(lambda: engine_apply_rows(df, fn, engine=STRICT))
    assert got == ("raise", "ValueError", "expected a positive input") and got != want, got


# ------------------------------------------- a row operation whose NumPy form does not raise where Python's does
# `row["a"] / row["b"]` with a zero divisor: pandas' own run hands the UDF NumPy scalars (NumPy's divide: `inf` /
# `nan`), CPython on Python floats raises `ZeroDivisionError` (`floatobject.c:float_div`). The kernel computes Python's
# operation, so its exception is CPython's own run on the row's Python values (the documented D-1 contract), never a
# divergence refusal.
ZERO_DIVISORS = [("/", -0.5, 0.0), ("/", -0.0, -0.0), ("//", 1.5, 0.0), ("%", 1.5, -0.0), ("/", 3, 0)]


@pytest.mark.parametrize("op,a,b", ZERO_DIVISORS, ids=[f"{a}{op}{b}" for op, a, b in ZERO_DIVISORS])
def test_a_row_division_by_zero_raises_pythons_exception(engine_env, tmp_path, op, a, b):
    ret = "int" if isinstance(a, int) and op != "/" else "float"
    fn = _kernel(tmp_path, f"def k(row) -> {ret}:\n    return row[\"a\"] {op} row[\"b\"]\n")
    df = pd.DataFrame({"a": [a], "b": [b]})
    want = ("raise", "ZeroDivisionError", _outcome(lambda: fn({"a": a, "b": b}))[2])
    assert _outcome(lambda: fn({"a": a, "b": b}))[:2] == want[:2]
    assert _outcome(lambda: df.apply(fn, axis=1))[0] == "ok"  # pandas' NumPy form does not raise
    got = _outcome(lambda: engine_apply_rows(df, fn, engine=STRICT))
    assert got == want, got


def test_the_row_python_value_replay_control(engine_env, tmp_path, monkeypatch):
    """The paired control: the replay with only pandas' own run (the Python-value stand-in dropped) turns the
    division-by-zero row into the divergence refusal and the witness goes RED."""
    import inspect
    import textwrap

    from pythscribe.data import engine as E

    src = textwrap.dedent(inspect.getsource(E._rerun_row))
    a = "        if not isinstance(got, etype):\n            # pandas' run"
    assert src.count(a) == 1
    src = src.replace(a, "        if not isinstance(got, etype):\n            return None\n            # pandas' run")
    ns = dict(E.__dict__)
    exec(src, ns)  # noqa: S102 -- the mutant under test
    monkeypatch.setattr(E, "_rerun_row", ns["_rerun_row"])
    fn = _kernel(tmp_path, "def k(row) -> float:\n    return row[\"a\"] / row[\"b\"]\n")
    got = _outcome(lambda: engine_apply_rows(pd.DataFrame({"a": [-0.5], "b": [0.0]}), fn, engine=STRICT))
    assert got[:2] == ("raise", "WasmInternalError"), got


# ------------------------------------------------------------------------ the NumPy scalars of a row kernel
ROW_FRAMES = [
    ("int64", lambda v: pd.DataFrame({"a": pd.Series(v, dtype="int64")})),
    ("Int64", lambda v: pd.DataFrame({"a": pd.Series(v, dtype="Int64")})),
]
ROW_BODIES = [
    ("math.floor(row[\"a\"])", "int"), ("math.ceil(row[\"a\"])", "int"), ("math.trunc(row[\"a\"])", "int"),
    ("round(row[\"a\"] > 0)", "int"), ("math.trunc(row[\"a\"] > 0)", "int"),
    ("row[\"a\"] ** 2.0", "float"), ("pow(row[\"a\"], 0.5)", "float"),
    ("float(row[\"a\"] * 2) ** -1", "float"),
]


@pytest.mark.parametrize("frame,make", ROW_FRAMES, ids=[f[0] for f in ROW_FRAMES])
@pytest.mark.parametrize("body,ret", ROW_BODIES, ids=[b[0] for b in ROW_BODIES])
def test_a_type_protocol_operation_on_a_row_field_is_refused_and_falls_back_to_pandas(
        engine_env, allow_fallback, tmp_path, frame, make, body, ret):
    fn = _kernel(tmp_path, f"import math\n\n\ndef k(row) -> {ret}:\n    return {body}\n")
    df = make([2 ** 53 + 1, 2 ** 63 - 1, 3, 0] if "**" not in body and "pow" not in body else [3, 0, -2])
    got = _outcome(lambda: engine_apply_rows(df, fn, engine=STRICT))
    if "float(" in body:  # the operand is a Python float: the operation is admitted
        assert got[0] in ("ok", "raise"), got
        assert got == _outcome(lambda: df.apply(fn, axis=1)), got
        return
    assert got[:2] == ("refuse", "engine-op-not-admitted") and "NumPy scalar" in got[2], got
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert _outcome(lambda: engine_apply_rows(df, fn, engine=wasm())) == _outcome(lambda: df.apply(fn, axis=1))


def test_floor_ceil_trunc_of_an_int64_row_field(engine_env, tmp_path):
    """pandas gives 9007199254740992 (floor / ceil) and TypeError (trunc)."""
    df = pd.DataFrame({"a": pd.Series([2 ** 53 + 1], dtype="int64")})
    want = {"floor": ("ok", [("int", 2 ** 53)]), "ceil": ("ok", [("int", 2 ** 53)]),
            "trunc": ("raise", "TypeError", "type numpy.int64 doesn't define __trunc__ method")}
    for f, w in want.items():
        fn = _kernel(tmp_path, f"import math\n\n\ndef k(row) -> int:\n    return math.{f}(row[\"a\"])\n")
        assert _outcome(lambda: df.apply(fn, axis=1)) == w
        assert _outcome(lambda: engine_apply_rows(df, fn, engine=STRICT))[:2] == ("refuse", "engine-op-not-admitted")


def test_control_without_the_numpy_check_the_row_kernel_computes_the_python_value(compiler_fault, tmp_path):
    fn = _kernel(tmp_path, "import math\n\n\ndef k(row) -> int:\n    return math.floor(row[\"a\"])\n")
    df = pd.DataFrame({"a": pd.Series([2 ** 53 + 1], dtype="int64")})
    compiler_fault("engine_np_protocol_unchecked")
    got = _outcome(lambda: engine_apply_rows(df, fn, engine=STRICT))
    assert got == ("ok", [("int", 2 ** 53 + 1)]) != _outcome(lambda: df.apply(fn, axis=1)), got


def test_an_element_kernel_keeps_the_exact_int_cells(engine_env, tmp_path):
    """`Series.map` hands Python ints (from int64 and Int64 alike): `floor` / `ceil` / `trunc` of an int compile and
    are exact (no over-refusal outside row kernels)."""
    for f in ("floor", "ceil", "trunc"):
        fn = _kernel(tmp_path, f"import math\n\n\ndef k(x: int) -> int:\n    return math.{f}(x)\n")
        for dtype in ("int64", "Int64"):
            s = pd.Series([2 ** 53 + 1, 2 ** 63 - 1, -3], dtype=dtype)
            assert _outcome(lambda: engine_map(s, fn, engine=STRICT)) == _outcome(lambda: s.map(fn))


@pytest.mark.parametrize("body", ["t = row[\"a\"] + 1\n    return math.floor(t)",
                                  "t = 0\n    t += row[\"a\"]\n    return math.trunc(t)",
                                  "t = abs(row[\"a\"])\n    u = max(t, 2)\n    return math.ceil(u)"])
def test_a_local_computed_from_a_field_is_a_possible_numpy_scalar(engine_env, tmp_path, body):
    fn = _kernel(tmp_path, f"import math\n\n\ndef k(row) -> int:\n    {body}\n")
    df = pd.DataFrame({"a": pd.Series([2 ** 53 + 1, 3], dtype="int64")})
    got = _outcome(lambda: engine_apply_rows(df, fn, engine=STRICT))
    assert got[:2] == ("refuse", "engine-op-not-admitted") and "NumPy scalar" in got[2], got


def test_a_row_kernel_float_field_and_a_converted_int_still_compile(engine_env, tmp_path):
    fn = _kernel(tmp_path, "import math\n\n\ndef k(row) -> int:\n    return math.floor(row[\"a\"]) + "
                           "math.trunc(int(row[\"b\"])) + round(row[\"a\"])\n")
    df = pd.DataFrame({"a": [2.5, -0.5, 1e15], "b": [7.0, -2.0, 3.0]})
    assert _outcome(lambda: engine_apply_rows(df, fn, engine=STRICT)) == _outcome(lambda: df.apply(fn, axis=1))


# ------------------------------------------------------------ argument evaluation before the missing-value check
ORDER = [
    ("min(x, math.sqrt(-1.0))", "float"), ("max(x, math.sqrt(-1.0))", "float"),
    ("math.copysign(x, math.sqrt(-1.0))", "float"),
    ("min(x, 1.0 / y)", "float"), ("math.atan2(x, 1.0 / y)", "float"), ("x ** math.sqrt(-1.0)", "float"),
    ("pow(x, 1.0 / y)", "float"),
]


@pytest.mark.parametrize("body,ret", ORDER, ids=[o[0] for o in ORDER])
def test_a_missing_slot_before_a_raising_argument_is_refused(engine_env, allow_fallback, tmp_path, body, ret):
    fn = _kernel(tmp_path, f"import math\n\n\ndef k(x, y: float) -> {ret}:\n    return {body}\n")
    s = pd.Series([None, 1.0], dtype=object)
    cp = _outcome(lambda: python_map(s, fn, y=0.0))
    assert cp[0] == "raise" and cp[1] in ("ValueError", "ZeroDivisionError"), cp
    got = _outcome(lambda: engine_map(s, fn, engine=STRICT, y=0.0))
    assert got[:2] == ("refuse", "binding-not-modelled") and "can raise" in got[2], got
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert _outcome(lambda: engine_map(s, fn, engine=wasm(), y=0.0)) == cp


def test_control_without_the_order_check_the_none_raises_first(compiler_fault, tmp_path):
    fn = _kernel(tmp_path, "import math\n\n\ndef k(x, y: float) -> float:\n    return min(x, math.sqrt(-1.0))\n")
    s = pd.Series([None, 1.0], dtype=object)
    compiler_fault("engine_slot_order_check_dropped")
    got = _outcome(lambda: engine_map(s, fn, engine=STRICT, y=0.0))
    assert got[0] == "raise" and got[1] != "ValueError", got  # the kernel's TypeError (the rerun reports it)


@pytest.mark.parametrize("body", ["min(x, y)", "max(1.5, x, y)", "min(math.sqrt(4.0), x)", "x ** 2.0",
                                  "math.copysign(x, -0.0)"])
def test_a_missing_slot_whose_later_arguments_cannot_raise_still_compiles(engine_env, tmp_path, body):
    fn = _kernel(tmp_path, f"import math\n\n\ndef k(x, y: float) -> float:\n    return {body}\n")
    for vals in ([None, 1.0], [2.0, -3.0]):
        s = pd.Series(vals, dtype=object)
        got = _outcome(lambda: engine_map(s, fn, engine=STRICT, y=0.5))
        assert got == _outcome(lambda: python_map(s, fn, y=0.5)), (body, vals)


# ----------------------------------------------------------------------------------- fmod: refused on the engine
def _f(b: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", b))[0]


# a signalling NaN with one finite operand, both orders; two NaNs, both orders; and quiet /
# signed / payload-carrying NaNs beside finite and infinite operands
FMOD_PAIRS = [(0x7FF0000000000123, 0x3FF8000000000000), (0x3FF8000000000000, 0xFFF0000000000456),
              (0x7FF8000000000123, 0xFFF8000000000456), (0xFFF8000000000456, 0x7FF8000000000123),
              (0x7FF8000000000123, 0x3FF8000000000000), (0x3FF8000000000000, 0xFFF8000000000456),
              (0x7FF4000000000001, 0x7FF8000000000123), (0x7FF0000000000000, 0x3FF8000000000000),
              (0x3FF8000000000000, 0x0000000000000000)]

FMOD_SRC = ("import math\n\n\ndef k(x: float, y: float) -> float:\n    return math.fmod(x, y)\n\n\n"
            "def r(row) -> float:\n    return math.fmod(row[\"a\"], row[\"b\"])\n")


@pytest.mark.parametrize("x,y", FMOD_PAIRS, ids=[f"{x:016x},{y:016x}" for x, y in FMOD_PAIRS])
def test_fmod_is_refused_and_the_fallback_is_cpythons(engine_env, allow_fallback, tmp_path, x, y):
    """Every row source (a pandas element, a pandas row, a polars element) and both operand orders: under
    `fallback="raise"` the kernel is refused with the operation table's reason (never a value), and the default
    fallback's result is CPython's own, bit for bit."""
    pl = gate_import("polars")
    from pythscribe.data import engine as E

    mod = import_module_from(_write(tmp_path, f"fm{x:x}{y:x}.py", FMOD_SRC))
    s = pd.Series([_f(x)])
    df = pd.DataFrame({"a": [_f(x)], "b": [_f(y)]})
    ps = pl.Series([_f(x)])
    loose = wasm()
    want_k = _outcome(lambda: python_map(s, mod.k, y=_f(y)))
    want_r = _outcome(lambda: df.apply(mod.r, axis=1))
    want_p = _outcome(lambda: pd.Series(ps.map_elements(lambda v: mod.k(v, _f(y)), return_dtype=pl.Float64).to_list()))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for strict_call, loose_call, want in (
                (lambda: engine_map(s, mod.k, engine=STRICT, y=_f(y)),
                 lambda: engine_map(s, mod.k, engine=loose, y=_f(y)), want_k),
                (lambda: engine_apply_rows(df, mod.r, engine=STRICT),
                 lambda: engine_apply_rows(df, mod.r, engine=loose), want_r),
                (lambda: pd.Series(E.udf_for(mod.k, fallback="raise")(ps, y=_f(y)).to_list()),
                 lambda: pd.Series(E.udf_for(mod.k)(ps, y=_f(y)).to_list()), want_p)):
            got = _outcome(strict_call)
            assert got[:2] == ("refuse", "engine-op-not-admitted") and "math.fmod" in got[2], got
            assert _outcome(loose_call) == want, (_outcome(loose_call), want)


def test_control_fmod_with_its_rows_restored_computes(engine_env, tmp_path):
    """The paired control (no compiler mutant: the lowering is deleted): the operation table's refusal is what
    stops the kernel -- the Rust table and its Python mirror carry no `math.fmod` row, the domain manifest refuses
    every operand-class form with the host-library reason, and the compiler's refusal text names it."""
    from pythscribe.data import engine_ops as EO

    import engine_math_domain as D

    assert not [r for r in EO.ENGINE_OPS if r[0] == "math.fmod"]
    entries = [e for e in D.load() if e["op"] == "math.fmod"]
    assert len(entries) == 9 and all(e["decision"] == "refuse" for e in entries)
    assert all(e["reason"] in (D.HOST_FMOD, D.BOOL2) for e in entries)
    mod = import_module_from(_write(tmp_path, "fm_ctl.py", FMOD_SRC))
    got = _outcome(lambda: engine_map(pd.Series([1.5]), mod.k, engine=STRICT, y=2.0))
    assert got[:2] == ("refuse", "engine-op-not-admitted") and "host C library" in got[2], got


# ------------------------------------------------------------------------ the function's builtins namespace
NS_MODULE = '''import builtins
__builtins__ = dict(vars(builtins), round=lambda x: 7, min=lambda *a: 99.0, max=lambda *a: -1.0)


def k(x: float) -> int:
    return round(x)


def m(x: float) -> float:
    return min(x, 1.0) + max(x, 2.0)
'''


def test_a_module_builtins_namespace_is_never_lowered_as_the_builtin(engine_env, allow_fallback, tmp_path):
    mod = import_module_from(_write(tmp_path, "ns_mod.py", NS_MODULE))
    s = pd.Series([1.5])
    for fn, want in ((mod.k, [("int", 7)]), (mod.m, [("float", S.bits(98.0)[1])])):
        got = _outcome(lambda: engine_map(s, fn, engine=STRICT))
        assert got[:2] == ("refuse", "kernel-not-compilable") and "builtins namespace" in got[2], got
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assert _outcome(lambda: engine_map(s, fn, engine=wasm())) == ("ok", want)


def test_a_builtins_namespace_without_the_name_is_refused(engine_env, allow_fallback, tmp_path):
    """CPython raises NameError where the function's builtins namespace has no `round`: never the builtin's value."""
    src = ("import builtins\n__builtins__ = {k: v for k, v in vars(builtins).items() if k != 'round'}\n\n\n"
           "def k(x: float) -> int:\n    return round(x)\n")
    mod = import_module_from(_write(tmp_path, "ns_missing.py", src))
    s = pd.Series([1.5])
    got = _outcome(lambda: engine_map(s, mod.k, engine=STRICT))
    assert got[:2] == ("refuse", "kernel-not-compilable") and "`round` is bound neither" in got[2], got
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert _outcome(lambda: engine_map(s, mod.k, engine=wasm()))[:2] == ("raise", "NameError")


def test_a_builtins_namespace_changed_after_the_first_call_is_seen_on_the_next(engine_env, tmp_path):
    src = "import builtins\n__builtins__ = dict(vars(builtins))\n\n\ndef k(x: float) -> int:\n    return round(x)\n"
    mod = import_module_from(_write(tmp_path, "ns_late.py", src))
    s = pd.Series([1.5, 2.5])
    assert _outcome(lambda: engine_map(s, mod.k, engine=STRICT)) == ("ok", [("int", 2), ("int", 2)])
    mod.k.__builtins__["round"] = lambda x: 7
    got = _outcome(lambda: engine_map(s, mod.k, engine=STRICT))
    assert got[:2] == ("refuse", "kernel-not-compilable"), got


def test_the_scalar_lane_reads_the_same_namespace(engine_env, allow_fallback, tmp_path):
    src = ("import builtins\nfrom pythscribe import wasm\n__builtins__ = dict(vars(builtins), abs=lambda x: 7.0)\n\n\n"
           "@wasm\ndef f(x: float) -> float:\n    return abs(x)\n")
    mod = import_module_from(_write(tmp_path, "ns_scalar.py", src))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert mod.f(-1.5) == 7.0


def test_the_scalar_lane_sees_a_namespace_change_on_the_next_call(engine_env, allow_fallback, tmp_path):
    """The per-call check of the scalar lane re-reads the namespace: a change after the first call is seen."""
    src = ("import builtins\nfrom pythscribe import wasm\n__builtins__ = dict(vars(builtins))\n\n\n"
           "@wasm\ndef f(x: float) -> float:\n    return abs(x)\n")
    mod = import_module_from(_write(tmp_path, "ns_scalar_late.py", src))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert mod.f(-1.5) == 1.5 and mod.f(-2.5) == 2.5
        mod.__builtins__["abs"] = lambda x: 7.0
        assert mod.f(-1.5) == 7.0


def test_run_server_reads_the_namespace_on_every_call(engine_env, tmp_path):
    """The explicit lowered lane (`run_server`, through `_shadow_current`): the namespace's own `abs` -> ModeError."""
    from pythscribe.decorators import ModeError

    src = ("import builtins\nfrom pythscribe import wasm\n__builtins__ = dict(vars(builtins))\n\n\n"
           "@wasm\ndef f(x: float) -> float:\n    return abs(x)\n")
    mod = import_module_from(_write(tmp_path, "ns_server.py", src))
    b = mod.f.__pythscribe__
    assert mod.f(-0.5) == 0.5  # the first call compiles the server path (JIT)
    assert b.mode == "server", (b.mode, b.mode_reason)
    assert b.run_server(-1.5) == 1.5 and b.run_server(-2.5) == 2.5
    mod.__builtins__["abs"] = lambda x: 7.0
    with pytest.raises(ModeError, match="builtins namespace"):
        b.run_server(-1.5)


def test_the_authority_resolves_the_namespace_without_a_snapshot(tmp_path):
    """`module_shadow_problem(fn)` with no snapshot reads the inventory and the bindings itself, through the same
    rule."""
    import pythscribe.decorators as D

    mod = import_module_from(_write(tmp_path, "ns_direct.py", NS_MODULE))
    assert "builtins namespace" in D.module_shadow_problem(mod.k)
    plain = _kernel(tmp_path, "def k(x: float) -> int:\n    return round(x)\n")
    assert D.module_shadow_problem(plain) is None


def test_control_a_resolution_that_ignores_the_namespace_lowers_the_builtin(engine_env, tmp_path, monkeypatch):
    """The paired control: with G-A1's resolution narrowed back to the module globals, the kernel compiles and returns
    the builtin's value where CPython calls the namespace's function."""
    import pythscribe.decorators as D

    import builtins

    # the resolution narrowed back: the module globals, then the `builtins` MODULE (not the function's namespace)
    monkeypatch.setattr(D, "prove_bindings", lambda fn, inv: (fn.__globals__, builtins.__dict__) +
                        D._bp.prove(fn.__globals__, builtins.__dict__, *inv))
    mod = import_module_from(_write(tmp_path, "ns_ctl.py", NS_MODULE))
    got = _outcome(lambda: engine_map(pd.Series([1.5]), mod.k, engine=STRICT))
    assert got == ("ok", [("int", 2)]) and mod.k(1.5) == 7, got


def _write(tmp_path, name: str, src: str):
    p = tmp_path / name
    p.write_text(src, encoding="utf-8")
    return p


def test_nan_constants_are_bits():
    assert math.isnan(_f(0x7FF8000000000123)) and np.isnan(_f(0xFFF8000000000456))
