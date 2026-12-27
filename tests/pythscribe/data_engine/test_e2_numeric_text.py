"""E2.2 (plan `PLAN_e2splice.md` rev. 4): number to text on the engine path, the string machinery of a numeric
signature (E2.2a), the `udf.scalar` route (E2.2b), and their paired negative controls (section 4, E2.2 (a)-(k)) and
the round-3 build obligations V-R3-1 ... V-R3-3. CPython 3.14.7 is the oracle; every engine run is
`wasm(fallback="raise")` (a CPython fallback can never pass as EQUAL), and every `udf.scalar` cell also asserts the
ROUTE (the `python_fn` tripwire and the `_Instance.call` / `call_batch` spy)."""
from __future__ import annotations

import functools
import subprocess
import sys
import warnings

import pytest

from _abi_helpers import versionless_digest
from conftest import gate_import
from m3_common import compiler_fault, engine_env  # noqa: F401 -- fixtures

pd = gate_import("pandas")
np = gate_import("numpy")

import e2_kernels as K  # noqa: E402

FLOATS = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 2.0 ** 53, 1e300, 5e-324, float("inf"), float("-inf"), float("nan"),
          -abs(float("nan")), 123.456, -1.2345678901234567e-300]
INTS = [0, 1, -1, 5, 2 ** 53, 2 ** 53 + 1, 2 ** 63 - 1, -2 ** 63]


def strict():
    from pythscribe import wasm

    return wasm(fallback="raise")


def cp_map(fn, values):
    """CPython's own result per element (value, or the exception class + message)."""
    out = []
    for v in values:
        try:
            out.append(("ok", fn(v)))
        except Exception as e:  # noqa: BLE001
            out.append(("raise", type(e).__name__, str(e)))
    return out


def same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return (a != a and b != b) or (a == b and str(a) == str(b))
    return type(a) is type(b) and a == b


def series_map(fn, values, dtype):
    s = pd.Series(values, dtype=dtype)
    return s.map(fn, engine=strict()).tolist(), s.map(fn).tolist()


def assert_series_equal(fn, values, dtype):
    got, want = series_map(fn, values, dtype)
    assert len(got) == len(want) and all(same(g, w) for g, w in zip(got, want)), (fn.__name__, got, want)


# ---------------------------------------------------------------------------------------------- the E2.2 exit
@pytest.mark.parametrize("fn,values,dtype", [
    (K.percent_fmt, FLOATS, "float64"),
    (K.str_of_int, INTS, "int64"),
    (K.dfmap_len_str, FLOATS, "float64"),
    (K.fstr_spec, FLOATS, "float64"),
    (K.fstr_int_spec, INTS, "int64"),
    (K.len_fstr, FLOATS, "float64"),
    (K.str_eq, INTS, "int64"),
    (K.fstr_lt, FLOATS, "float64"),
    (K.fold_opt, FLOATS, "float64"),
], ids=lambda x: getattr(x, "__name__", None) or (x if isinstance(x, str) else "v"))
def test_e2_series_map_equal(engine_env, fn, values, dtype):
    assert_series_equal(fn, values, dtype)


def test_e2_row_kernels_equal_on_the_numpy_scalar(engine_env):
    """`DataFrame.apply(axis=1)` hands the kernel NumPy scalars: `str` and spec formatting of them equal the Python
    scalar's text (W2, rs.row_fstring); the K2 witness W1 `row["a"] + 1` stays numeric."""
    df = pd.DataFrame({"a": [0.5, -0.0, 1e300, float("nan"), 3.0]})
    for fn in (K.row_len_str, K.row_str):
        got = df.apply(fn, axis=1, engine=strict()).tolist()
        want = df.apply(fn, axis=1).tolist()
        assert all(same(g, w) for g, w in zip(got, want)), (fn.__name__, got, want)
    di = pd.DataFrame({"a": [1, -2, 2 ** 53 + 1]})
    assert di.apply(K.row_plus_one, axis=1, engine=strict()).tolist() == di.apply(K.row_plus_one, axis=1).tolist()
    dr = pd.DataFrame({"name": ["ab", "c"], "qty": [3, 4], "price": [1.005, 2.5]}).astype(object)
    assert (dr.apply(K.row_fstring, axis=1, engine=strict()).tolist()
            == dr.apply(K.row_fstring, axis=1).tolist())


def test_e2_row_repr_is_the_keyed_refusal(engine_env):
    from pythscribe.decorators import WasmEngineRefusal

    df = pd.DataFrame({"a": [0.5, 1.5]})
    with pytest.raises(WasmEngineRefusal, match="NumPy scalar") as e:
        df.apply(K.row_repr, axis=1, engine=strict())
    assert e.value.reason == "kernel-not-compilable"


def test_e2_control_b_numpy_repr_admitted_is_red(compiler_fault):
    """(b): with the NumPy rule dropped, the row `repr` compiles and its text is not CPython's (`np.float64(0.5)`)."""
    compiler_fault("engine_np_repr_admitted")
    df = pd.DataFrame({"a": [0.5, 1.5]})
    got = df.apply(K.row_repr, axis=1, engine=strict()).tolist()
    assert got != df.apply(K.row_repr, axis=1).tolist(), got


def test_e2_slot_format_field_is_the_keyed_refusal(engine_env):
    """A missing-value slot (`float | None`, object column) used directly as a format field: the slot rule's keyed
    refusal, never a lowered text (CPython's is `'None'`; a `pd.NA` slot's is `'<NA>'`)."""
    from pythscribe.decorators import WasmEngineRefusal

    for s in (pd.Series([1.5, None], dtype=object), pd.Series([1.5, pd.NA], dtype=object)):
        with pytest.raises(WasmEngineRefusal) as e:
            s.map(K.slot_fstr, engine=strict())
        # a None slot: the slot rule; a pd.NA in an object column: the reader's own keyed refusal
        assert e.value.reason in ("binding-not-modelled", "object-missing-mixed"), e.value.reason
    # a `Float64` column hands the UDF the float nan for a missing row (no slot): EQUAL
    f = pd.Series([1.5, None], dtype="Float64")
    assert f.map(K.slot_fstr, engine=strict()).tolist() == f.map(K.slot_fstr).tolist()


def test_e2_control_c_slot_rule_dropped_is_red(compiler_fault):
    """(c) `engine_slot_format_admitted`: the slot is formatted without its missing test: the missing row's text is
    not CPython's `'None'` (or the compile fails) -- RED on the refusal assertion either way."""
    from pythscribe.decorators import WasmEngineRefusal

    compiler_fault("engine_slot_format_admitted")
    s = pd.Series([1.5, None], dtype=object)
    try:
        got = s.map(K.slot_fstr, engine=strict()).tolist()
    except WasmEngineRefusal as e:
        got = e.reason
    assert got != "binding-not-modelled" and got != s.map(K.slot_fstr).tolist(), got


def test_e2_ordered_fields_and_the_raising_field(engine_env):
    """B-2: assembly order (`f"{a}-{b}"`, a != b) and evaluation order (the FIRST field raises: CPython's
    ZeroDivisionError, `Python/codegen.c:codegen_joined_str` left to right)."""
    s = pd.Series([1, 2, 30], dtype="int64")
    assert s.map(K.ordered_fields, engine=strict(), b=0.25).tolist() == s.map(K.ordered_fields, b=0.25).tolist()
    z = pd.Series([2, 0], dtype="int64")
    with pytest.raises(ZeroDivisionError, match="division by zero"):
        z.map(K.raising_fields, engine=strict(), x=-1.0)


def test_e2_text_int_floordiv_is_routed(engine_env, allow_fallback):
    """e2build3: an int `//` in a kernel that builds text is not on the inclusion list (`-2**63 // -1` leaves the int64
    lane where CPython grows): refused at compile time, keyed, so the default policy returns CPython's result
    (here CPython's own ZeroDivisionError) and `fallback="raise"` raises the refusal."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    s = pd.Series([2, -(2 ** 63)], dtype="int64")
    with pytest.raises(WasmEngineRefusal, match="inclusion list") as e:
        s.map(K.raising_fields_routed, engine=strict(), x=-1.0)
    assert e.value.reason == "engine-op-not-admitted"
    assert s.map(K.raising_fields_routed, engine=wasm, x=-1.0).tolist() == s.map(K.raising_fields_routed,
                                                                                  x=-1.0).tolist()
    with pytest.raises(ZeroDivisionError, match="division by zero"):
        pd.Series([0], dtype="int64").map(K.raising_fields_routed, engine=wasm, x=-1.0)


# ---------------------------------------------------------------------------------- E2.2b: the scalar route
@pytest.fixture(autouse=True)
def _no_profile_left():
    """A `Spy`'s profile hook never outlives its test."""
    import threading

    yield
    threading.setprofile_all_threads(None)
    sys.setprofile(None)


class Spy:
    """The route observable: `python_fn` tripwire + one record per `_Instance.call` / `call_batch`."""

    def __init__(self, monkeypatch, udf):
        from pythscribe.runtime import ServerKernel, _Instance

        self.calls, self.batches, self.py = [], [], []
        oc, ob = _Instance.call, ServerKernel.call_batch
        spy = self

        def call(inst, fn, *a, **kw):
            spy.calls.append(fn)
            return oc(inst, fn, *a, **kw)

        def call_batch(sk, fn, *a, **kw):
            spy.batches.append(fn)
            return ob(sk, fn, *a, **kw)

        monkeypatch.setattr(_Instance, "call", call)
        monkeypatch.setattr(ServerKernel, "call_batch", call_batch)
        # the Python executions of the UDF's own code (`e2_helpers.CodeRuns`: swapping `python_fn` for a wrapper is
        # observed by the E3 records as another live function); stopped after the test (`_no_profile_left`)
        from e2_helpers import CodeRuns

        self._runs = CodeRuns(udf.python_fn).__enter__()
        self.py = self._runs.calls

    def stop(self) -> None:
        """Stop counting (the test's own reference calls of the function are not routes)."""
        self._runs.__exit__(None, None, None)


def scalar_cells(monkeypatch, fn, argss, mode):
    from pythscribe import wasm

    u = wasm(fn, fallback=mode) if mode else wasm(fn)
    u(*argss[0])  # compile first
    spy = Spy(monkeypatch, u)
    out = []
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a fallback warning would be an exception here
        for a in argss:
            try:
                out.append(("ok", u(*a)))
            except Exception as e:  # noqa: BLE001
                out.append(("raise", type(e).__name__, str(e), getattr(e, "wasm_err_code", None) is not None))
    spy.stop()
    return out, spy


@pytest.mark.parametrize("mode", ["raise", None])
def test_e2_control_h_numeric_signature_text_runs_its_scalar_export(engine_env, monkeypatch, mode):
    """(h) GREEN: `len(str(x))` keeps its `kind: scalar` export and runs on the engine: value 24 x 3, tripwire 0,
    one `_Instance.call` of the export per call."""
    x = -1.2345678901234567e-300
    out, spy = scalar_cells(monkeypatch, K.dfmap_len_str, [(x,)] * 3, mode)
    assert out == [("ok", 24)] * 3, out
    assert spy.py == [] and spy.calls.count("dfmap_len_str") == 3, (spy.py, spy.calls)


def test_e2_control_h_scalar_export_dropped_is_red(compiler_fault, monkeypatch):
    """(h) RED: `engine_str_body_drops_scalar_export` (rev. 2's S4) -> the module has no scalar export for plain
    lanes: N1, `WasmInternalError` (RED on the value)."""
    compiler_fault("engine_str_body_drops_scalar_export")
    from pythscribe import wasm
    from pythscribe.decorators import WasmInternalError

    u = wasm(K.dfmap_len_str, fallback="raise")
    with pytest.raises(WasmInternalError, match="no scalar export"):
        u(1.5)


N2_CASES = [(K.opt_ret, [(1,), (-1,), (0,), (2 ** 63 - 1,)]),
            (K.percent_fmt, [(0.5,), (-0.0,), (float("nan"),), (1e300,)]),
            (K.str_of_int, [(5,), (-2 ** 63,)])]


@pytest.mark.parametrize("mode", ["raise", None])
@pytest.mark.parametrize("fn,argss", N2_CASES, ids=lambda x: getattr(x, "__name__", "args"))
def test_e2_control_k_n2_batch_only_abi_runs_on_the_engine(engine_env, monkeypatch, mode, fn, argss):
    """(k) N2 GREEN: a legitimately batch-only ABI (a non-plain return slot, a str return lane) returns CPython's value
    from the engine (one `call_batch` per call), tripwire 0, no warning, under both policies."""
    out, spy = scalar_cells(monkeypatch, fn, argss, mode)
    want = [("ok", fn(*a)) for a in argss]
    assert len(out) == len(want) and all(o[0] == "ok" and same(o[1], w[1]) for o, w in zip(out, want)), (out, want)
    assert spy.py == [] and len(spy.batches) == len(argss), (spy.py, spy.batches)


@pytest.mark.parametrize("mode", ["raise", None])
def test_e2_control_k_n1_required_export_absent_is_internal_error(engine_env, monkeypatch, mode):
    """(k) N1 GREEN: plain lanes whose export is absent (forced, H2's setup) -> `WasmInternalError` in both modes,
    tripwire 0."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmInternalError

    u = wasm(K.num_ret, fallback=mode) if mode else wasm(K.num_ret)
    assert u(1.5) == 4.0
    k = u.kernel(["float"])
    assert k.scalar_required
    k.scalar_export = None
    spy = Spy(monkeypatch, u)
    with pytest.raises(WasmInternalError, match="compiler and the host disagree"):
        u(1.5)
    assert spy.py == []


def test_e2_control_k_fault_no_export_runs_python_is_red(engine_env, monkeypatch):
    """(k) RED: the pre-E2 arm (`scalar_no_export_runs_python`): N1 returns a value from Python (no exception,
    tripwire > 0) and N2 runs Python (tripwire > 0, no `call_batch`)."""
    from pythscribe import wasm

    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "scalar_no_export_runs_python")
    u = wasm(K.num_ret, fallback="raise")
    u(1.5)
    u.kernel(["float"]).scalar_export = None
    spy = Spy(monkeypatch, u)
    assert u(1.5) == 4.0 and len(spy.py) == 1  # RED on N1's assertion (no exception; Python ran)
    u2 = wasm(K.opt_ret, fallback="raise")
    u2(1)
    spy2 = Spy(monkeypatch, u2)
    assert u2(-1) is None and len(spy2.py) == 1 and spy2.batches == []  # RED on N2's route


def test_e2_control_k_fault_blanket_rule_is_red(engine_env, monkeypatch):
    """(k) RED: round 3's rejected blanket rule (`scalar_no_export_blanket`): the N2 subjects raise."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmInternalError

    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "scalar_no_export_blanket")
    for fn, a in ((K.opt_ret, 1), (K.percent_fmt, 0.5)):
        with pytest.raises(WasmInternalError):
            wasm(fn, fallback="raise")(a)


@pytest.mark.parametrize("mode", ["raise", None])
def test_e2_scalar_raise_is_replayed_once(engine_env, monkeypatch, mode):
    """V-R3-2: an admitted formatting body that RAISES on `udf.scalar` is CPython's exception (EQUAL_RAISE) with one
    oracle replay and the kernel's `wasm_err_code`; the value call runs no Python."""
    out, spy = scalar_cells(monkeypatch, K.raising_fields, [(2, 1.5), (0, 1.5)], mode)
    assert out[0] == ("ok", K.raising_fields(2, 1.5)), out
    assert out[1] == ("raise", "ZeroDivisionError", "division by zero", True), out
    assert len(spy.py) == 1, spy.py  # exactly the replay of the raising call


# ------------------------------------------------------------------------- E2.2a controls (d) (e) (g) (j)
def compile_hash(pyths, src: str, spec: str, tmp_path, fault: str | None = None,
                 newline: str = "\n") -> tuple[int, str]:
    """The module digest of `src` compiled from a file of its exact bytes: UTF-8, line ends `newline` (LF, as the pip
    host writes a kernel's source; the module embeds the source it read in its `pyths.bindings` section). The compiler
    version in the module is blanked first (`versionless_digest`): a release that stamps its version moves no pin."""
    (tmp_path / "k.ps").write_bytes(src.replace("\n", newline).encode("utf-8"))
    w = tmp_path / "k.wasm"
    if w.exists():
        w.unlink()
    pre = ["--test-fault", fault] if fault else []
    r = subprocess.run([str(pyths), *pre, "compile", str(tmp_path / "k.ps"), "--target", "wasm", "--engine", spec,
                        "-o", str(tmp_path / "k.js"), "--quiet"], capture_output=True, text=True)
    if r.returncode != 0:
        return r.returncode, r.stderr
    return 0, versionless_digest(w.read_bytes())


W1 = ('def k(row) -> int:\n    return row["a"] + 1\n', 'k@row:row["a"]: int', "b73720bcf08e0506")
NUMERIC_PINS = [
    W1,
    ('def k(row) -> float:\n    """doc"""\n    return row["a"] * 2.0 if row["b"] > 0 else 0.0\n',
     'k@row:row["a"]: float,row["b"]: float', None),
    ('def k(x: float) -> float:\n    """doc"""\n    if x < 0:\n        raise ValueError("neg")\n    return x * 2.0\n',
     "k:float", None),
]


def test_e2_numeric_engine_modules_keep_their_bytes(engine_env, tmp_path):
    """(d) / (j) exit: a numeric kernel (K1 / K2, docstring, raise message) builds no text: its module is the pinned
    digest (W1: `b73720bcf08e0506...` with the version blanked; the module itself is `11c7d2effe0ef4c5...`, 4568 B since #565: the engine helpers' missing-value `TypeError`
    writes its generated code 66 (`engine_missing_type`) instead of the class code 2 at its 12 sites, a two-byte LEB
    each; otherwise byte-identical to `bf53bc8b31213c1c...`, 4556 B at 0.2.10, which is the same module as
    `727c415cdec76df7...` (4555 B on main 2dd07a965) but for the compiler version in its `pyths.abi` section, whose
    engine modules carry the #634 binding inventory section; `b07720503b09cc09...` on main d74156dc before it)."""
    rc, h = compile_hash(engine_env, W1[0], W1[1], tmp_path)
    assert rc == 0 and h.startswith(W1[2]), (rc, h)


def test_e2_control_the_pin_sees_the_embedded_source_line_ends(engine_env, tmp_path):
    """The pin's paired control: the SAME source with CRLF line ends compiles to another digest (the module embeds
    the source bytes it read), so the pin above is read from LF bytes on every host, and a module that stopped
    carrying its source would be seen here."""
    rc, lf = compile_hash(engine_env, W1[0], W1[1], tmp_path)
    rc2, crlf = compile_hash(engine_env, W1[0], W1[1], tmp_path, newline="\r\n")
    assert rc == 0 and rc2 == 0 and lf.startswith(W1[2]), (rc, lf, rc2, crlf)
    assert crlf != lf, crlf


@pytest.mark.parametrize("fault", ["engine_str_body_always", "engine_str_body_pre_projection"])
def test_e2_control_d_j_string_machinery_forced_changes_numeric_bytes(compiler_fault, tmp_path, fault):
    """(d) `engine_str_body_always`, (j) `engine_str_body_pre_projection`: the W1 module gains string machinery
    (byte identity RED)."""
    from m3_common import faults_pyths

    rc, h = compile_hash(faults_pyths(), W1[0], W1[1], tmp_path, fault)
    assert rc != 0 or not h.startswith(W1[2]), (fault, rc, h)


def test_e2_control_e_lane_only_rule_refuses(compiler_fault):
    """(e) `engine_str_body_ignored` (E1's lane-only rule): `len(str(x))` is refused again (RED on EQUAL)."""
    from pythscribe.decorators import WasmEngineRefusal

    compiler_fault("engine_str_body_ignored")
    with pytest.raises(WasmEngineRefusal):
        pd.Series([0.5]).map(K.dfmap_len_str, engine=strict())


def test_e2_control_a_codec_unlinked_refuses(compiler_fault):
    """(a) `engine_codec_unlinked`: the codec is not collected -> the formatting probe is not compiled."""
    from pythscribe.decorators import WasmEngineRefusal, WasmInternalError

    compiler_fault("engine_codec_unlinked")
    with pytest.raises((WasmEngineRefusal, WasmInternalError)):
        pd.Series([0.5]).map(K.percent_fmt, engine=strict())


def test_e2_control_g_fold_lane_only_is_red(compiler_fault):
    """(g) `engine_fold_lane_only`: the folded `s is None` (False) sends x = -1.0 to `len(None)`: never CPython's -1."""
    compiler_fault("engine_fold_lane_only")
    try:
        got = pd.Series([-1.0, 2.0]).map(K.fold_opt, engine=strict()).tolist()
    except Exception as e:  # noqa: BLE001 -- a refusal, a trap or an exception is RED too
        got = repr(e)
    assert got != [-1, 3], got


# ---------------------------------------------------------------------- A-3: the UCD refusal, control (i)
UCD_SUBJECTS = [
    ("def k(x: float) -> int:\n    return len(str(x).upper())\n", "k:float"),
    ("def k(s: str) -> str:\n    return s.upper()\n", "k:str"),
    ("from pythscribe import wasm\n\n@wasm\ndef h(s: str) -> str:\n    return s.upper()\n\n"
     "def k(x: float) -> int:\n    return len(h(str(x)))\n", "k:float"),
]


@pytest.mark.parametrize("src,spec", UCD_SUBJECTS)
def test_e2_control_i_ucd_refusal(engine_env, tmp_path, src, spec):
    """(i): under `ucd_arms_live` every UCD form is refused with the engine's own diagnostic; the compound
    `ucd_arms_live+engine_ucd_refusal_dropped` removes it (the diagnostic is gone: RED)."""
    from m3_common import faults_pyths

    tf = faults_pyths()
    if tf is None:
        pytest.skip("a test-faults pyths is required")
    rc, err = compile_hash(tf, src, spec, tmp_path, "ucd_arms_live")
    assert rc != 0 and "the Unicode database is not linked into an engine module" in err, (rc, err)
    rc2, err2 = compile_hash(tf, src, spec, tmp_path, "ucd_arms_live+engine_ucd_refusal_dropped")
    assert "the Unicode database is not linked into an engine module" not in str(err2), (rc2, err2)


# ---------------------------------------------------------------------- V-R3-1: bounded memory, control (f)
ROWS = 1_000_000
SANDBOX = 268_435_456


def test_e2_bounded_memory_numeric_signature(compiler_fault, monkeypatch):
    """V-R3-1: input and output held equal (a float64 column in, an int64 column out), the TEMPORARY overhead is
    the observable: the per-row working-memory high water stays one row's (V-A4-13 stats), the rows' working memory
    together exceeds 1.5 x the sandbox (the witness is large enough to need the reset), one chunk, EQUAL."""
    from pythscribe.data import engine as E

    compiler_fault("engine_str_row_stats")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "engine_str_row_stats")
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", str(ROWS))
    s = pd.Series(np.full(ROWS, -1.2345678901234567e-300))
    u = E.udf_for(K.wide, fallback="raise")  # the strict view `engine=wasm(fallback="raise")` counts on
    c0 = u.batch_crossings
    got = s.map(K.wide, engine=strict())
    assert u.batch_crossings - c0 == 1, "one chunk, no half-size retry"
    assert (got == 500).all()
    [(hwm, lwm)] = u.last_row_stats
    resident = 8 * ROWS + 8 * ROWS  # the input column + the result column
    assert resident + hwm <= SANDBOX // 2, ("witness too large", resident, hwm)
    assert ROWS * lwm >= 1.5 * SANDBOX, ("witness too small", lwm)


def test_e2_control_f_no_row_reset_is_red(compiler_fault, monkeypatch):
    """(f) `engine_str_no_row_reset`: the rows' temporaries accumulate past the sandbox: the one-chunk batch is
    refused or split (RED on the one-chunk / EQUAL assertion)."""
    from pythscribe.data import engine as E

    compiler_fault("engine_str_no_row_reset")
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", str(ROWS))
    s = pd.Series(np.full(ROWS, -1.2345678901234567e-300))
    u = E.udf_for(K.wide, fallback="raise")  # the strict view `engine=wasm(fallback="raise")` counts on
    c0 = u.batch_crossings
    try:
        got = s.map(K.wide, engine=strict())
        ok = u.batch_crossings - c0 == 1 and bool((got == 500).all())
    except Exception:  # noqa: BLE001 -- a refusal is RED too
        ok = False
    assert not ok


# ------------------------------------------------- explicit helpers (A-4, V-R3-3): the compiler-level axis
def cli_batch(pyths, tmp_path, src: str, spec: str, name: str, values: list) -> list:
    """Compile `src` (several defs: the pip engine compiles only the UDF's own def, so a helper is reachable only
    here) with the shipped compiler, load the module under wasmtime and run one float64 batch: the result rows."""
    import struct

    from pythscribe.data import layout as L
    from pythscribe.data._assemble import _np_values, _str_objects
    from pythscribe.data._batch import run_batch
    from pythscribe.data._normalize import NormalizedColumn
    from pythscribe.data.engine import _Kernel

    (tmp_path / "k.ps").write_text(src)
    r = subprocess.run([str(pyths), "compile", str(tmp_path / "k.ps"), "--target", "wasm", "--engine", spec,
                        "-o", str(tmp_path / "k.js"), "--quiet"], capture_output=True, text=True)
    if r.returncode != 0:
        return ["refused", r.stderr]
    k = _Kernel((tmp_path / "k.wasm").read_bytes(), name, None)
    col = NormalizedColumn("x", L.FLOAT64, L.NONE_POSSIBLE, len(values), 0, struct.pack(f"<{len(values)}d", *values))
    res = run_batch(k.server, k.batch, [col])
    return list(_str_objects(res)) if res.type_tag == L.UTF8 else _np_values(res).tolist()


HELPER_SRC = {
    "text_helper": ("from pythscribe import wasm\n\n@wasm\ndef h(x: float) -> str:\n    return f\"{x}\"\n\n"
                    "def k(x: float) -> int:\n    return len(h(x))\n",
                    lambda x: len(f"{x}")),
    "numeric_helper": ("from pythscribe import wasm\n\n@wasm\ndef h(x: float) -> int:\n    return len(str(x))\n\n"
                       "def k(x: float) -> int:\n    return h(x) + 1\n",
                       lambda x: len(str(x)) + 1),
}


@pytest.mark.parametrize("label", sorted(HELPER_SRC))
def test_e2_explicit_helper_compiler_level(engine_env, tmp_path, label):
    """A-4 / V-R3-3 at the compiler level: an explicit `@wasm` helper reached from a numeric-signature target --
    building and returning text, or building text internally and returning a number. Measured disposition: EQUAL, or
    a keyed refusal (`error: engine refusal [<reason>]`), never a pass by default."""
    src, oracle = HELPER_SRC[label]
    vals = [0.5, -0.0, 1e300, float("nan"), -1.2345678901234567e-300]
    got = cli_batch(engine_env, tmp_path, src, "k:float", "k", vals)
    if got and got[0] == "refused":
        assert "error: engine refusal [" in got[1], got
        print("HELPER", label, "refused", got[1].splitlines()[0][:200])
    else:
        assert got == [oracle(v) for v in vals], (label, got)
        print("HELPER", label, "EQUAL")


def test_e2_pip_helper_call_is_the_keyed_refusal(engine_env):
    """On the pip engine path the UDF's own def is the compile unit: a call of a helper is the keyed refusal."""
    from pythscribe.decorators import WasmEngineRefusal

    for fn in (K.calls_text_helper, K.calls_numeric_helper):
        with pytest.raises(WasmEngineRefusal) as e:
            pd.Series([0.5]).map(fn, engine=strict())
        assert e.value.reason == "kernel-not-compilable", (fn.__name__, e.value.reason)


# ---------------------------------------------------------------------- V-R3-3: the numeric helper builds text
def test_e2_numeric_helper_builds_text(engine_env):
    """V-R3-3: `@wasm h(x: float) -> int: return len(str(x))` called by a numeric target. The target's body builds
    no text itself (its signature and body are numeric), so its disposition is the existing admission contract:
    measured EQUAL (K1 and K2) or the keyed refusal, never a pass by default."""
    from pythscribe.decorators import WasmEngineRefusal

    out = {}
    s = pd.Series([0.5, -1.2345678901234567e-300, 1e300])
    df = pd.DataFrame({"a": [0.5, 2.0]})
    for label, run, want in (
            ("K1", lambda: s.map(K.calls_numeric_helper, engine=strict()).tolist(),
             s.map(K.calls_numeric_helper).tolist()),
            ("K2", lambda: df.apply(K.row_calls_numeric_helper, axis=1, engine=strict()).tolist(),
             df.apply(K.row_calls_numeric_helper, axis=1).tolist())):
        try:
            got = run()
            assert got == want, (label, got, want)
            out[label] = "EQUAL"
        except WasmEngineRefusal as e:
            assert e.reason in ("kernel-not-compilable", "engine-op-not-admitted"), e.reason
            out[label] = f"refused [{e.reason}]"
    print("V-R3-3", out)


# ------------------------------------------------- `_scalar` / `_scalar_as_batch`: every arm (coverage axes)
@pytest.mark.parametrize("mode", ["raise", None])
def test_e2_scalar_every_arm(engine_env, monkeypatch, mode, allow_fallback):
    """The axes `_scalar` and `_scalar_as_batch` read (the argument type, the return lane, the outcome), each driven:
    a bool / float argument and Optional bool / float returns on the one-row batch (N2); an int64-overflow argument
    (e2build2 M-G: routed by default, the keyed refusal under `raise`); a non-exact argument (#493a OD1(a), the Python body; refused under `raise`); a compile refusal
    (fallback by default, raise under `raise`); an int64 result overflow on the export route (a DATA refusal: raises
    in both modes); a kernel exception on the export route (CPython's own, replayed once)."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    def mk(fn):
        return wasm(fn, fallback=mode) if mode else wasm(fn)

    out, spy = scalar_cells(monkeypatch, K.opt_float, [(2.0,), (-1.0,), (-0.0,)], mode)
    assert out == [("ok", 1.0), ("ok", None), ("ok", -0.0)] and spy.py == [] and len(spy.batches) == 3, out
    out, spy = scalar_cells(monkeypatch, K.opt_bool, [(True,), (False,)], mode)
    assert out == [("ok", None), ("ok", False)] and spy.py == [], out
    # an int64-overflow argument cannot be bound to the batch ABI (e2build2 M-G): a COMPILE-phase routing --
    # CPython's result with a warning by default, the keyed refusal under `raise`
    if mode == "raise":
        with pytest.raises(WasmEngineRefusal) as e:
            mk(K.opt_ret)(2 ** 63)
        assert e.value.reason == "binding-not-modelled" and e.value.parameter == "x"
    else:
        with pytest.warns(Warning):
            assert mk(K.opt_ret)(2 ** 63) == K.opt_ret(2 ** 63)
    if mode == "raise":  # non-exact (a NumPy scalar): refused under strict, the Python body by default (OD1(a))
        with pytest.raises(WasmEngineRefusal) as e:
            mk(K.str_of_int)(np.int64(5))
        assert e.value.reason == "argument-not-exact"
    else:
        assert mk(K.str_of_int)(np.int64(5)) == "5"
    with pytest.raises(OverflowError, match="i64 overflow"):  # loud on the export route, never wrapped
        mk(K.square)(2 ** 40)
    with pytest.raises(ZeroDivisionError) as z:
        mk(K.inv)(0)
    assert getattr(z.value, "wasm_err_code", None) is not None
    if mode == "raise":
        with pytest.raises(WasmEngineRefusal):
            mk(K.not_compilable)(1.0)
    else:
        with pytest.warns(Warning):
            assert mk(K.not_compilable)(1.0) == 1.0
