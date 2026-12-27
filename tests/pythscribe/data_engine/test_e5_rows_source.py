"""Rows and source: generated rows against pandas' own `engine="python"` on the SHIPPED path (the release pyths,
wasmtime, pandas), each property with a paired control that turns its rows RED.

1. An int column under a float64 row dtype: the kernel reads the `np.float64` pandas builds (NumPy's int -> float64
   cast, rounded past 2**53), for every NumPy int width, through both row entries (`df.apply(axis=1, engine=wasm)`
   and `wasm(g)(df)`).
2. Module-level helpers in the compile unit: a kernel calling a plain def of its own module compiles with it; every
   rebinding route (rebound name, replaced code, new defaults, deleted, a lambda, a builtin, restored) is answered
   as CPython answers it -- never by a kernel compiled for the old helper.
3. A kernel in an interactive cell that also imports: IPython compiles each top-level statement alone, so the text is
   bound in that unit too; a text edited after the cell ran stays refused.
4. `for ... in range(<float>)` in an engine kernel raises CPython's TypeError (type and message).
5. `float ** float` over NumPy row fields: CPython's value wherever pandas' result is a value of `float_pow`'s
   domain; never a different value.
"""
from __future__ import annotations

import ast
import itertools
import linecache
import math
import struct
import warnings

import pytest

from conftest import gate_import, import_module_from

pd = gate_import("pandas")
np = gate_import("numpy")

from m3_common import compiler_fault, engine_env  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal, WasmInternalError  # noqa: E402

STRICT = wasm(fallback="raise")


def bits(v):
    """A cell's exact observable: (type name, value bits for a float -- the sign of zero and of NaN included)."""
    if isinstance(v, float):
        return (type(v).__name__, struct.pack("<d", v).hex())
    return (type(v).__name__, repr(v))


def observe(call):
    """('ok', dtype, [cell bits]) | ('raise', exception type, first line of its message) | ('refuse', reason)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = call()
    except WasmEngineRefusal as e:
        return ("refuse", e.reason)
    except WasmInternalError as e:
        return ("internal", str(e).split("\n")[0][:120])
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e).__name__, str(e).split("\n")[0])
    return ("ok", str(r.dtype), [bits(v) for v in r.tolist()])


def kernel(tmp_path, src: str, name: str = "k"):
    path = tmp_path / f"e5_{abs(hash(src)) % 10 ** 12}.py"
    path.write_text(src, encoding="utf-8")
    mod = import_module_from(path)
    return getattr(mod, name), mod


# ------------------------------------------------------------------------------- 1. int under a float64 row
INT_DTYPES = ["int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64"]
INT_VALUES = [0, 1, -1, 7, 127, -128, 255, 2 ** 31 - 1, -(2 ** 31), 2 ** 53, 2 ** 53 + 1, 2 ** 62 + 1, -(2 ** 62) - 1,
              2 ** 63 - 1, -(2 ** 63), 2 ** 64 - 1, 2 ** 63 + 1]
FLOAT_VALUES = [0.5, -0.0, 1.0, float("nan"), -2.5, 1e300]

ROW_KERNELS = {
    "field": "def k(row) -> float:\n    return row['x']\n",
    "times": "def k(row) -> float:\n    return row['x'] * row['f']\n",
    "plus": "def k(row) -> float:\n    return row['x'] + 1\n",
    "sign": "import math\n\n\ndef k(row) -> float:\n    return math.copysign(1.0, row['x'] - row['x'])\n",
    "cmp": "def k(row) -> bool:\n    return row['x'] > 9007199254740992.0\n",
    "floordiv": "def k(row) -> float:\n    return row['x'] // 2.0\n",
}


def int_cells(dtype):
    info = np.iinfo(dtype)
    return [v for v in INT_VALUES if info.min <= v <= info.max]


def frame(dtype, ints, fl):
    n = len(ints)
    return pd.DataFrame({"x": pd.Series(ints, dtype=dtype), "f": pd.Series((fl * (n // len(fl) + 1))[:n],
                                                                             dtype="float64")})


def entries(fn, df):
    yield "apply", (lambda: df.apply(fn, axis=1, engine=STRICT)), (lambda: df.apply(fn, axis=1))
    yield "wrapper", (lambda: wasm(fn, fallback="raise")(df)), (lambda: df.apply(fn, axis=1))


@pytest.mark.parametrize("kname", sorted(ROW_KERNELS))
def test_int_under_float64_rows_equal_engine_python(engine_env, tmp_path, kname):
    fn, _ = kernel(tmp_path, ROW_KERNELS[kname])
    rows = 0
    for dtype in INT_DTYPES:
        df = frame(dtype, int_cells(dtype), FLOAT_VALUES)
        assert str(df.iloc[0].dtype) == "float64"
        for entry, eng, ora in entries(fn, df):
            want, got = observe(ora), observe(eng)
            assert want[0] == "ok", (kname, dtype, want)
            assert got == want, (kname, dtype, entry, got, want)
            rows += len(df)
    assert rows == 2 * sum(len(int_cells(d)) for d in INT_DTYPES)


def test_int_under_float64_one_row_at_a_time(engine_env, tmp_path):
    """Each value alone (a one-row frame), so a value never hides behind another row's result."""
    fn, _ = kernel(tmp_path, ROW_KERNELS["field"])
    for dtype in INT_DTYPES:
        for v in int_cells(dtype):
            df = frame(dtype, [v], [0.5])
            assert observe(lambda: df.apply(fn, axis=1, engine=STRICT)) == observe(lambda: df.apply(fn, axis=1)), \
                (dtype, v)


def test_int_under_float64_pins_pandas_rounding(engine_env, tmp_path):
    """SPOT: 2**53+1 and 2**64-1 reach the kernel as pandas' rounded doubles."""
    fn, _ = kernel(tmp_path, ROW_KERNELS["field"])
    df = pd.DataFrame({"x": pd.Series([2 ** 53 + 1], dtype="int64"), "f": [0.5]})
    assert df.apply(fn, axis=1, engine=STRICT).tolist() == [9007199254740992.0]
    du = pd.DataFrame({"x": pd.Series([2 ** 64 - 1], dtype="uint64"), "f": [0.5]})
    assert du.apply(fn, axis=1, engine=STRICT).tolist() == [1.8446744073709552e+19]


@pytest.mark.parametrize("fault,expect", [("d1_int_under_float_refused", "refuse"),
                                          ("d1_int_under_float_int_lane", "different")])
def test_int_under_float64_controls_are_red(engine_env, tmp_path, monkeypatch, fault, expect):
    """Paired controls: the pre-OQ1 refusal re-armed, and the column handed as ints instead of pandas' float row."""
    # `x > 2.0**53` is False for pandas' rounded 2**53+1 and True for the int itself
    fn, _ = kernel(tmp_path, ROW_KERNELS["cmp" if fault.endswith("int_lane") else "plus"])
    df = frame("int64", [2 ** 53 + 1, 3], [0.5])
    want = observe(lambda: df.apply(fn, axis=1))
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    got = observe(lambda: df.apply(fn, axis=1, engine=STRICT))
    assert got != want, (fault, got)
    assert (got[0] == "refuse") == (expect == "refuse"), got


def test_masked_int_under_masked_float_stays_refused(engine_env, tmp_path):
    """Unchanged D-1 cell: a masked int under C = Float64 (pandas re-canonicalises its missing values)."""
    fn, _ = kernel(tmp_path, ROW_KERNELS["field"])
    df = pd.DataFrame({"x": pd.array([1, 2], dtype="Int64"), "f": pd.array([0.5, 1.0], dtype="Float64")})
    assert observe(lambda: df.apply(fn, axis=1, engine=STRICT)) == ("refuse", "row-conversion-not-exact")


# -------------------------------------------------------------------------- 2. module-level helpers
HELPER_MODULE = """import math


def sq(x: float) -> float:
    return x * x


def poly(x: float) -> float:
    return sq(x) - 2.0 * x + 1.0


def other(x: float) -> float:
    return x * 3.0


def k(x: float) -> float:
    return poly(x) + math.fabs(x)


def kr(row) -> float:
    return poly(row['a']) * row['b']


def k_twice(x: float) -> float:
    return sq(x) + sq(x + 1.0)
"""

SER = [0.5, -1.25, 3.0, 0.0, -0.0, 1e10]


def k1(fn, mode=STRICT):
    s = pd.Series(SER)
    return observe(lambda: s.map(fn, engine=mode)), observe(lambda: s.map(fn))


def k2(fn, mode=STRICT):
    df = pd.DataFrame({"a": [0.5, -1.0, 2.0], "b": [1.0, 2.0, -0.5]})
    return observe(lambda: df.apply(fn, axis=1, engine=mode)), observe(lambda: df.apply(fn, axis=1))


@pytest.mark.parametrize("name,entry", [("k", k1), ("k_twice", k1), ("kr", k2)])
def test_a_kernel_with_helpers_compiles_and_equals(engine_env, tmp_path, name, entry):
    _, mod = kernel(tmp_path, HELPER_MODULE)
    got, want = entry(getattr(mod, name))
    assert want[0] == "ok" and got == want, (got, want)


def test_a_helper_kernel_through_polars(engine_env, tmp_path):
    pl = gate_import("polars")
    _, mod = kernel(tmp_path, HELPER_MODULE)
    s = pl.Series("x", SER, dtype=pl.Float64)
    got = pl.DataFrame({"x": s}).select(pl.col("x").map_batches(wasm(mod.k, fallback="raise"),
                                                                return_dtype=pl.Float64))["x"].to_list()
    assert [bits(v) for v in got] == [bits(mod.k(v)) for v in SER]


def _route(mod, route):
    """Apply one rebinding route to the module's helper `sq`; returns a description."""
    if route == "rebind":
        mod.sq = mod.other
    elif route == "code":
        mod.sq.__code__ = mod.other.__code__
    elif route == "defaults":
        mod.sq.__defaults__ = (2.0,)
    elif route == "delete":
        del mod.sq
    elif route == "lambda":
        mod.sq = lambda x: x * 5.0
    elif route == "builtin":
        mod.sq = abs
    elif route == "same_code_new_function":  # a new function object of the SAME code: CPython's answer is unchanged
        import types

        mod.sq = types.FunctionType(mod.sq.__code__, mod.__dict__, "sq")
    else:
        raise ValueError(route)


ROUTES = ["rebind", "code", "defaults", "delete", "lambda", "builtin", "same_code_new_function"]


@pytest.mark.parametrize("entry", ["k1", "k2"])
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("mode", ["raise", "python"])
def test_every_rebinding_route_is_cpythons_answer(engine_env, allow_fallback, tmp_path, route, entry, mode):
    """Warm the kernel (compiled with `sq`), apply the route, call again: the value is CPython's for the NEW binding
    (the default fallback), or a loud refusal (`fallback="raise"`) -- never the old kernel's value. Then restore and
    the compiled kernel answers again."""
    _, mod = kernel(tmp_path, HELPER_MODULE)
    fn, call = (mod.k, k1) if entry == "k1" else (mod.kr, k2)
    eng = wasm(fallback=mode)
    got, want = call(fn, eng)
    assert want[0] == "ok" and got == want
    saved = mod.__dict__["sq"]
    saved_code = saved.__code__
    _route(mod, route)
    got, want = call(fn, eng)
    if mode == "raise" and route != "same_code_new_function":
        assert got[0] in ("refuse", "raise"), (route, got, want)
        if got[0] == "raise":
            assert got == want, (route, got, want)  # CPython's own exception (the deleted helper's NameError)
    else:
        assert got == want, (route, got, want)
    mod.sq = saved
    saved.__code__ = saved_code
    saved.__defaults__ = None
    got, want = call(fn, eng)
    assert want[0] == "ok" and got == want


def test_the_helper_observation_control_is_red(engine_env, allow_fallback, tmp_path, monkeypatch):
    """Control: helpers left out of the observation -- a re-coded helper keeps the kernel compiled for the old one."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "helper_obs_dropped")
    _, mod = kernel(tmp_path, HELPER_MODULE)
    got, want = k1(mod.k, wasm(fallback="python"))
    assert got == want
    mod.sq.__code__ = mod.other.__code__
    got, want = k1(mod.k, wasm(fallback="python"))
    assert got != want and got[0] == "ok"  # the stale kernel's value: RED


def test_a_stale_helper_file_is_refused_and_its_control_is_red(engine_env, tmp_path, monkeypatch):
    """The helper's text is bound to its code: the file edited after import is `source-stale` (never compiled);
    the control (the text read without the bind) compiles the edited text -- a value CPython does not compute."""
    fn, mod = kernel(tmp_path, HELPER_MODULE)
    path = mod.__file__
    text = open(path, encoding="utf-8").read().replace("return x * x", "return x * x * x")
    open(path, "w", encoding="utf-8").write(text)
    linecache.checkcache(path)
    got, want = k1(mod.k)
    assert got == ("refuse", "source-stale"), got
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "helper_unbound")
    got, want = k1(mod.k)
    assert got[0] == "ok" and got != want  # RED: the edited text compiled


HELPER_REFUSALS = {
    "closure": ("def make():\n    c = 2.0\n    def h(x: float) -> float:\n        return x * c\n    return h\n\n"
                "h = make()\n\n\ndef k(x: float) -> float:\n    return h(x)\n"),
    "defaults": "def h(x: float, y: float = 2.0) -> float:\n    return x * y\n\n\ndef k(x: float) -> float:\n    return h(x)\n",
    "lambda": "h = lambda x: x * 2.0\n\n\ndef k(x: float) -> float:\n    return h(x)\n",
    "alias": "def g(x: float) -> float:\n    return x * 2.0\n\n\nh = g\n\n\ndef k(x: float) -> float:\n    return h(x)\n",
    "decorated": ("import functools\n\n\n@functools.wraps(abs)\ndef h(x: float) -> float:\n    return x * 2.0\n\n\n"
                  "def k(x: float) -> float:\n    return h(x)\n"),
    "other_module": "from json.decoder import py_scanstring as h\n\n\ndef k(x: float) -> float:\n    return h(x)\n",
}


@pytest.mark.parametrize("shape", sorted(HELPER_REFUSALS))
def test_a_helper_that_cannot_be_source_checked_is_refused_loudly(engine_env, allow_fallback, tmp_path, shape):
    fn, _ = kernel(tmp_path, HELPER_REFUSALS[shape])
    s = pd.Series([1.0, 2.0])
    with pytest.raises(WasmEngineRefusal) as ei:
        s.map(fn, engine=STRICT)
    assert ei.value.reason in ("kernel-not-compilable", "source-stale"), (shape, ei.value.reason, str(ei.value))
    if shape == "alias":
        assert "bound under another name" in str(ei.value), str(ei.value)
    if shape != "other_module":
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assert observe(lambda: s.map(fn, engine=wasm)) == observe(lambda: s.map(fn))


def test_another_modules_helper_never_compiles_with_this_modules_names(engine_env, allow_fallback, tmp_path):
    """The other module's `h` calls ITS `g`; the kernel's module has a different `g`. CPython runs the other
    module's `g` through `h.__globals__`; a unit built from the kernel's names would compile the wrong `g`."""
    (tmp_path / "e5_other_helpers.py").write_text(
        "def g(x: float) -> float:\n    return x + 100.0\n\n\ndef h(x: float) -> float:\n    return g(x) * 2.0\n",
        encoding="utf-8")
    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        fn, _ = kernel(tmp_path, "from e5_other_helpers import h\n\n\ndef g(x: float) -> float:\n    return x - 1.0\n"
                                 "\n\ndef k(x: float) -> float:\n    return h(x) + g(x)\n")
        s = pd.Series([1.0, -2.5])
        with pytest.raises(WasmEngineRefusal) as ei:
            s.map(fn, engine=STRICT)
        assert "another module" in str(ei.value), str(ei.value)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assert observe(lambda: s.map(fn, engine=wasm)) == observe(lambda: s.map(fn))
    finally:
        sys.path.remove(str(tmp_path))


def test_a_builtin_shadowing_def_stays_the_g_a1_refusal(engine_env, tmp_path):
    fn, _ = kernel(tmp_path, "def abs(x: float) -> float:\n    return x * 2.0\n\n\ndef k(x: float) -> float:\n"
                             "    return abs(x)\n")
    with pytest.raises(WasmEngineRefusal) as ei:
        pd.Series([-1.0]).map(fn, engine=STRICT)
    assert ei.value.reason == "kernel-not-compilable" and "abs" in str(ei.value)


def test_a_kernel_with_helpers_pickles_with_them(engine_env, tmp_path):
    import pickle

    from pythscribe.data.engine import udf_for

    _, mod = kernel(tmp_path, HELPER_MODULE)
    u = udf_for(mod.k, fallback="raise")
    s = pd.Series(SER)
    want = observe(lambda: s.map(mod.k))
    assert observe(lambda: u(s)) == want
    u2 = pickle.loads(pickle.dumps(u))
    assert observe(lambda: u2(s)) == want
    assert [bits(u2.python_fn(v)) for v in SER] == [bits(mod.k(v)) for v in SER]  # the rebuilt CPython oracle


def test_a_pickled_kernel_keeps_its_literal_default_and_refuses_a_helpers(engine_env, tmp_path):
    import pickle

    from pythscribe.data.engine import _rebuild_udf, udf_for

    fn, _ = kernel(tmp_path, "def sq(x: float) -> float:\n    return x * x\n\n\n"
                             "def k(x: float, y: float = 2.0) -> float:\n    return sq(x) * y\n")
    u2 = pickle.loads(pickle.dumps(udf_for(fn, fallback="raise")))
    assert u2.python_fn(3.0) == 18.0
    bad = "def sq(x: float, y: float = 1.0) -> float:\n    return x * y\n\n\ndef k(x: float) -> float:\n    return sq(x)\n"
    with pytest.raises(WasmInternalError, match="the helper `sq` carries a decorator or a default"):
        _rebuild_udf({"name": "k", "source": bad, "fallback": "raise", "skip_nulls": True, "fuel": None,
                      "artifacts": {}})


# ------------------------------------------------------------------- 3. a kernel in an interactive cell
CELL = ("import math\n\n\ndef score_or_flag(x: float) -> float:\n    if math.isnan(x):\n        return -1.0\n"
        "    return x\n\nreadings = None\n")


def run_cell(text: str, fname: str) -> dict:
    """What IPython's `InteractiveShell.run_ast_nodes` does with a cell: register its text in `linecache` under
    the cell's filename, then compile and run EACH top-level statement as its own module."""
    linecache.cache[fname] = (len(text), None, text.splitlines(True), fname)
    ns: dict = {"__name__": "__main__"}
    for node in ast.parse(text, fname).body:
        exec(compile(ast.Module([node], []), fname, "exec", dont_inherit=True), ns)
    return ns


def test_a_cell_kernel_with_an_import_compiles(engine_env, tmp_path):
    ns = run_cell(CELL, str(tmp_path / "ipykernel_cell_1.py"))
    fn = ns["score_or_flag"]
    s = pd.Series([1.0, float("nan"), -0.0])
    got, want = observe(lambda: s.map(fn, engine=STRICT)), observe(lambda: s.map(fn))
    assert got == want and want[2][1] == ("float", struct.pack("<d", -1.0).hex())


def test_a_cell_lambda_with_an_import_is_located(engine_env, tmp_path):
    from pythscribe.data.engine import kind_source

    ns = run_cell("import math\n\nf = lambda row: math.fabs(row['a'])\n", str(tmp_path / "ipykernel_cell_2.py"))
    name, src = kind_source(ns["f"])
    assert "math.fabs" in src


def test_the_cell_bind_control_is_red(engine_env, tmp_path, monkeypatch):
    """Control: the whole-cell unit only (the pre-fix bind) refuses the live kernel as stale."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "bind_whole_unit_only")
    ns = run_cell(CELL, str(tmp_path / "ipykernel_cell_3.py"))
    assert observe(lambda: pd.Series([1.0]).map(ns["score_or_flag"], engine=STRICT)) == ("refuse", "source-stale")


def test_a_cell_edited_after_it_ran_stays_refused(engine_env, allow_fallback, tmp_path):
    """The stale-text case the bind exists for: the cell's registered text no longer gives the live function."""
    fname = str(tmp_path / "ipykernel_cell_4.py")
    ns = run_cell(CELL, fname)
    edited = CELL.replace("return -1.0", "return -2.0")
    linecache.cache[fname] = (len(edited), None, edited.splitlines(True), fname)
    s = pd.Series([float("nan")])
    assert observe(lambda: s.map(ns["score_or_flag"], engine=STRICT)) == ("refuse", "source-stale")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert s.map(ns["score_or_flag"], engine=wasm).tolist() == [-1.0]  # CPython's (the live function)


def test_the_issue_cell_through_a_jupyter_kernel(engine_env):
    """The issue's witness end to end: a real IPython kernel (nbclient) runs the cell."""
    nbformat = gate_import("nbformat")
    nbclient = gate_import("nbclient")
    import os

    from m3_common import REPO

    cells = [f"import sys; sys.path.insert(0, {str(REPO)!r})\nimport pandas as pd\nfrom pythscribe import wasm",
             CELL + "s = pd.Series([1.0, float('nan')])\n"
             "print(s.map(score_or_flag, engine=wasm(fallback='raise')).tolist() == s.map(score_or_flag).tolist())"]
    nb = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell(c) for c in cells])
    try:
        nbclient.NotebookClient(nb, kernel_name="python3", allow_errors=True, timeout=300).execute(
            env=os.environ.copy())
    except Exception as e:  # noqa: BLE001 -- no Jupyter kernel installed here
        pytest.skip(f"no runnable Jupyter kernel: {type(e).__name__}")
    out = "".join(o.get("text", "") + o.get("evalue", "") for o in nb.cells[1].outputs)
    assert out.strip() == "True", out


# ------------------------------------------------------------------------- 4. range(<float>) raises
RANGE_KERNELS = {
    "stop": "def k(row) -> float:\n    s = 0.0\n    for i in range(row['n']):\n        s += 1.0\n    return s\n",
    "start": "def k(row) -> float:\n    s = 0.0\n    for i in range(row['n'], 10):\n        s += 1.0\n    return s\n",
    "step": "def k(row) -> float:\n    s = 0.0\n    for i in range(0, 10, row['n']):\n        s += 1.0\n    return s\n",
    # the argument's own exception comes first (a Python float divisor: CPython's float_div raises)
    "arg_raises_first": ("def k(row) -> float:\n    s = 0.0\n    z = 0.0\n    for i in range(row['n'] + 1.0 / z):\n"
                         "        s += 1.0\n    return s\n"),
    "after_a_branch": ("def k(row) -> float:\n    if row['n'] > 1.0:\n        return 0.5\n    s = 0.0\n"
                       "    for i in range(row['n']):\n        s += 1.0\n    return s\n"),
    "py_float": "def k(row) -> float:\n    s = 0.0\n    x = 2.5\n    for i in range(x):\n        s += row['n']\n    return s\n",
}


@pytest.mark.parametrize("kname", sorted(RANGE_KERNELS))
@pytest.mark.parametrize("n", [0.0, 1.0, 2.5, -0.0, float("nan"), float("inf")])
def test_a_float_range_bound_raises_cpythons_typeerror(engine_env, tmp_path, kname, n):
    fn, _ = kernel(tmp_path, RANGE_KERNELS[kname])
    df = pd.DataFrame({"n": [n], "z": [0.0]})
    got, want = observe(lambda: df.apply(fn, axis=1, engine=STRICT)), observe(lambda: df.apply(fn, axis=1))
    assert got == want, (kname, n, got, want)


def test_an_int_range_bound_is_unchanged(engine_env, tmp_path):
    fn, _ = kernel(tmp_path, RANGE_KERNELS["stop"])
    df = pd.DataFrame({"n": pd.Series([0, 3, 5], dtype="int64")})
    assert observe(lambda: df.apply(fn, axis=1, engine=STRICT)) == observe(lambda: df.apply(fn, axis=1))


@pytest.mark.parametrize("fault,expect", [("engine_range_float_no_raise", "ok"),
                                          ("engine_range_float_refused", "refuse")])
def test_the_float_range_controls_are_red(compiler_fault, tmp_path, fault, expect):
    fn, _ = kernel(tmp_path, RANGE_KERNELS["stop"])
    df = pd.DataFrame({"n": [2.5]})
    want = observe(lambda: df.apply(fn, axis=1))
    compiler_fault(fault)
    got = observe(lambda: df.apply(fn, axis=1, engine=STRICT))
    assert got[0] == expect and got != want, got


# ------------------------------------------------------------------- 5. ** over NumPy row fields
POW_CASES = [(1.0 + 0.05 / 12, -12.0), (2.0, 0.5), (0.0, -1.0), (-8.0, 1.0 / 3.0), (1e308, 2.0)]
POW_KERNELS = {
    "fields": "def k(row) -> float:\n    return row['a'] ** row['b']\n",
    "literal_base": "def k(row) -> float:\n    return (1.0 + row['a']) ** (-row['b'])\n",
}


@pytest.mark.parametrize("kname", sorted(POW_KERNELS))
def test_numpy_float_power_is_refused_and_the_fallback_is_cpythons(engine_env, allow_fallback, tmp_path, kname):
    """NumPy's power differs from CPython's `float_pow` where CPython raises (0 ** -1, overflow, a complex result):
    the kernel is refused at compile time, and the default fallback is pandas' own answer on every row."""
    fn, _ = kernel(tmp_path, POW_KERNELS[kname])
    for a, b in POW_CASES:
        df = pd.DataFrame({"a": [a], "b": [b]})
        assert observe(lambda: df.apply(fn, axis=1, engine=STRICT)) == ("refuse", "engine-op-not-admitted")
        assert observe(lambda: df.apply(fn, axis=1, engine=wasm)) == observe(lambda: df.apply(fn, axis=1)), (a, b)


INT_POW_CASES = [(2, 3), (2, -1), (0, -1), (3, 40), (-2, 63), (7, 0)]


def test_numpy_int_power_stays_refused_or_equal(engine_env, tmp_path):
    """`np.int64 ** np.int64` is NumPy's integer power (it wraps; a negative exponent raises ValueError) where
    CPython's int power gives a float or a big int: never a different value."""
    fn, _ = kernel(tmp_path, "def k(row) -> int:\n    return row['a'] ** row['b']\n")
    refused = 0
    for a, b in INT_POW_CASES:
        df = pd.DataFrame({"a": pd.Series([a], dtype="int64"), "b": pd.Series([b], dtype="int64")})
        want, got = observe(lambda: df.apply(fn, axis=1)), observe(lambda: df.apply(fn, axis=1, engine=STRICT))
        assert got == want or got[0] in ("refuse", "internal"), (a, b, got, want)
        refused += got[0] == "refuse"
    assert refused == len(INT_POW_CASES)  # the guard's int arm refuses the kernel at compile time


def test_a_kernel_whose_globals_are_not_a_dict_compiles_no_helper(engine_env, allow_fallback, tmp_path):
    """A function made over a dict SUBCLASS namespace: its helpers are not read (no hook runs); the kernel is
    refused loudly, and the default fallback is CPython's answer."""
    import types

    class NS(dict):
        pass

    _, mod = kernel(tmp_path, HELPER_MODULE)
    ns = NS(mod.__dict__)
    fn = types.FunctionType(mod.k.__code__, ns, "k")
    s = pd.Series([0.5, 2.0])
    assert observe(lambda: s.map(fn, engine=STRICT))[0] == "refuse"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert observe(lambda: s.map(fn, engine=wasm)) == observe(lambda: s.map(fn))


def test_a_helper_read_only_in_nested_code_is_observed(engine_env, allow_fallback, tmp_path):
    """A helper called from a nested scope of the kernel (a lambda inside it) is part of the observation: re-coding
    it changes the record, so the call is CPython's answer for the new code."""
    from pythscribe._kernel_validity import helpers_of, observe_unit, resolution_of

    _, mod = kernel(tmp_path, HELPER_MODULE + "\n\ndef kn(x: float) -> float:\n    g = lambda y: sq(y)\n    return g(x)\n")
    before = observe_unit(mod.kn)
    assert resolution_of(before)["sq"] is mod.sq and [st[0] for st in helpers_of(before)] == [mod.sq]
    mod.sq.__code__ = mod.other.__code__
    after = observe_unit(mod.kn)
    assert helpers_of(after)[0][1] is mod.other.__code__ and helpers_of(before)[0][1] is not mod.other.__code__
    s = pd.Series([0.5, 2.0])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert observe(lambda: s.map(mod.kn, engine=wasm)) == observe(lambda: s.map(mod.kn))


def test_a_one_statement_cell_edited_after_it_ran_stays_refused(engine_env, tmp_path):
    fname = str(tmp_path / "ipykernel_cell_5.py")
    text = "def k(x: float) -> float:\n    return x + 1.0\n"
    ns = run_cell(text, fname)
    edited = text.replace("1.0", "2.0")
    linecache.cache[fname] = (len(edited), None, edited.splitlines(True), fname)
    assert observe(lambda: pd.Series([1.0]).map(ns["k"], engine=STRICT)) == ("refuse", "source-stale")


def test_a_pickled_unit_with_two_defs_of_one_name_is_refused(engine_env):
    from pythscribe.data.engine import _rebuild_udf

    src = "def k(x: float) -> float:\n    return x\n\n\ndef k(x: float) -> float:\n    return x + 1.0\n"
    with pytest.raises(WasmInternalError, match="two defs share a name"):
        _rebuild_udf({"name": "k", "source": src, "fallback": "raise", "skip_nulls": True, "fuel": None,
                      "artifacts": {}})


ERRSTATES = [{"under": "raise"}, {"over": "raise"}, {"divide": "raise"}, {"invalid": "raise"}, {"all": "ignore"},
             {"under": "warn"}]
FPE_ROWS = {"mul": ("def k(row) -> float:\n    return row['a'] * row['b']\n", [(1e-300, 1e-300), (1e300, 1e300), (2.0, 3.0)]),
            "add": ("def k(row) -> float:\n    return row['a'] + row['b']\n", [(1e308, 1e308), (2.0, 0.5)]),
            "div": ("def k(row) -> float:\n    return row['a'] / row['b']\n", [(1.0, 3.0), (1e-300, 1e10)])}


@pytest.mark.parametrize("state", ERRSTATES, ids=lambda d: ",".join(f"{k}={v}" for k, v in d.items()))
@pytest.mark.parametrize("op", sorted(FPE_ROWS))
def test_a_numpy_error_state_is_cpythons_answer(engine_env, allow_fallback, tmp_path, op, state):
    """Under a non-default NumPy error state a numeric row's NumPy-scalar arithmetic may raise FloatingPointError
    (or stay silent where NumPy's default warns): the call is CPython's (the default fallback) or a loud refusal."""
    src, cases = FPE_ROWS[op]
    fn, _ = kernel(tmp_path, src)
    for a, b in cases:
        df = pd.DataFrame({"a": [a], "b": [b]})
        with np.errstate(**state):
            want = observe(lambda: df.apply(fn, axis=1))
            assert observe(lambda: df.apply(fn, axis=1, engine=STRICT)) == ("refuse", "binding-not-modelled")
            assert observe(lambda: df.apply(fn, axis=1, engine=wasm)) == want, (op, state, a, b)
    df = pd.DataFrame({"a": [2.0], "b": [3.0]})
    assert observe(lambda: df.apply(fn, axis=1, engine=STRICT))[0] == "ok"  # the default state compiles


def test_the_numpy_error_state_control_is_red(engine_env, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "np_errstate_unchecked")
    fn, _ = kernel(tmp_path, FPE_ROWS["mul"][0])
    df = pd.DataFrame({"a": [1e-300], "b": [1e-300]})
    with np.errstate(under="raise"):
        want = observe(lambda: df.apply(fn, axis=1))
        got = observe(lambda: df.apply(fn, axis=1, engine=STRICT))
    assert want[0] == "raise" and got[0] == "ok"  # a value where CPython raises FloatingPointError: RED
