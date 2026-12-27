"""E3, the fallback contract: never silently slower (plan E3, OQ6 (a)+(c), OQ2 (b); #620).

Through the SHIPPED path (the release `pyths`, wasmtime, pandas / polars), with the paired negative controls
(`PYTHSCRIBE_TEST_FAULT`), each of which turns its gate RED:

* the compile refusal is remembered per (compiler identity, test fault, lane signature or row request, source): on
  every entry the first call asks the compiler and a repeat call spawns NO compiler, computes engine="python"'s
  result, and counts ONE fallback per call -- `refusal_never_cached` (a spawn per call) and `fallback_counted_twice`;
* a refusal never outlives the compiler that gave it: a kernel refused by compiler A is compiled once compiler B is
  named (another path, a symlink retargeted; the scalar entry on its NEXT call) -- `refusal_key_without_identity`;
  the compiler's discovery is asked again when the found file changes -- `compiler_memo_stale`;
* #620: `s.map(wasm(f))` on a refused `f` asks the compiler once, not once per element; the wrapper's oracle puts no
  Python frame between pandas and the user's function -- `wasm_oracle` frame check, `wrapper_oracle_lambda`;
* OQ2 (b): a kernel RETURNING a missing value its lane cannot hold falls back by default on every entry, raises
  `output-unrepresentable` under `fallback="raise"`, and the size limits sharing that reason still raise --
  `missing_returned_not_routed`;
* a polars Struct column is a COMPILE refusal with a reason code (`binding-not-modelled`) that the authority decides --
  `struct_refusal_data`;
* `pythscribe.data.fallback_report()` counts every fallen-back call per (function, entry, reason) --
  `fallback_report_unfed`.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")
pl = gate_import("polars")

from m3_common import assert_same_series, engine_apply_rows, engine_env, engine_map  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
import pythscribe.data as PD  # noqa: E402
from pythscribe.data import _batch as B  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.decorators import WasmEngineFallbackWarning, WasmEngineRefusal  # noqa: E402

KERNELS = '''
import sys


def k_map(x: float) -> float:
    a = []
    a.append(x)
    return a[0] + 1.0


def k_wrap(x: float) -> float:
    a = []
    a.append(x)
    return a[0] + 2.0


def k_pl(x: float) -> float:
    a = []
    a.append(x)
    return a[0] + 3.0


def k_sc(x: float) -> float:
    a = []
    a.append(x)
    return a[0] + 4.0


def k_elem(x: float) -> float:
    a = []
    a.append(x)
    return a[0] * 0.5


def row_proj(row) -> float:
    d = {"k": row["a"]}
    return d.get("k", 0.0) * 2.0


def row_list(row) -> float:
    a = []
    a.append(row["a"])
    return a[0] + 5.0


def k_ok(x: float) -> float:
    return x * 2.0 + 1.0


def k_ok_sc(x: float) -> float:
    return x * 3.0 + 1.0


def who(x: float) -> float:
    return float(sys._getframe(1).f_code.co_filename.endswith("engine.py"))


def ident_s(s: str) -> str:
    return s


def row_s(row) -> str:
    return row["s"]


def dbl(s: str) -> str:
    return s + s


def rowk(row) -> float:
    return row["A"] + row["B"]


def elem_on_struct(x: float) -> float:
    return x * 2.0


def rowk_attr(row) -> float:
    return row.A + row.B


def half(x: int) -> int:
    return x // 2


def k_c(x: float, c: float) -> float:
    a = []
    a.append(x)
    return a[0] + c


def k_abs(x: float) -> float:
    return abs(x) + 1.0


def ek(x: float) -> float:
    a = []
    a.append(x)
    return a[0]


def ek_i(x: int) -> int:
    a = []
    a.append(x)
    return a[0]


def ek_s(s: str) -> str:
    d = {"k": s}
    return d.get("k", "")


def keep(s: str) -> float:
    if s != s:
        return -1.0
    return float(len(s))
'''

SAME_REFUSED = '''
def same(x: float) -> float:
    a = []
    a.append(x)
    return a[0] + 1.0
'''

SAME_COMPILED = '''
def same(x: float) -> float:
    return x + 1.0
'''

FLOATS = [1.5, 2.5, -0.0, 7.25]


@pytest.fixture
def m(engine_env, import_source, monkeypatch, allow_fallback):
    """The kernels, fresh per test, with the process-level E3 state (the refusal memo, the discovery memo, the
    report) emptied, so every test's first call asks the compiler."""
    monkeypatch.setattr(E, "_REFUSED", {})
    monkeypatch.setattr(E, "_DISCOVERY", [None])
    monkeypatch.setattr(E, "_REPORT", {})
    warnings.simplefilter("ignore", RuntimeWarning)
    return import_source(KERNELS, "e3fb_kernels")


class Spawns:
    """Counts `pyths ... compile ...` subprocesses (the engine compile and the row projection)."""

    def __init__(self, monkeypatch):
        self.n = 0
        real = subprocess.run

        def run(argv, *a, **k):
            if isinstance(argv, (list, tuple)) and "compile" in [str(x) for x in argv]:
                self.n += 1
            return real(argv, *a, **k)

        monkeypatch.setattr(subprocess, "run", run)


def _fault(monkeypatch, name):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", name)


def _quiet(call):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", WasmEngineFallbackWarning)
        return call()


def _same(got, want):
    if isinstance(want, pd.Series):
        assert_same_series(got, want)
    elif isinstance(want, pl.Series):
        assert got.dtype == want.dtype and got.to_list() == want.to_list(), (got, want)
    else:
        assert type(got) is type(want) and got == want, (got, want)


# ------------------------------------------------------------------------- the refusal memo, every entry
def _s():
    return pd.Series(FLOATS)


def _df():
    return pd.DataFrame({"a": FLOATS})


def _pl_frame():
    return pl.DataFrame({"x": FLOATS})


def _entries(m):
    """(id, the udf, the engine call, engine="python"'s call): every entry, each with a kernel the compiler refuses."""
    return [
        ("Series.map", lambda: E.udf_for(m.k_map), lambda: engine_map(_s(), m.k_map, engine=wasm),
         lambda: _s().map(m.k_map)),
        ("udf.series", lambda: wasm(m.k_wrap), lambda: wasm(m.k_wrap)(_s()), lambda: _s().map(m.k_wrap)),
        ("udf.polars", lambda: wasm(m.k_pl),
         lambda: _pl_frame().select(pl.col("x").map_batches(wasm(m.k_pl), return_dtype=pl.Float64))["x"],
         lambda: _pl_frame()["x"].map_elements(m.k_pl, return_dtype=pl.Float64)),
        ("udf.scalar", lambda: wasm(m.k_sc), lambda: wasm(m.k_sc)(1.5), lambda: m.k_sc(1.5)),
        ("engine.apply.rows projection", lambda: E.udf_for(m.row_proj),
         lambda: engine_apply_rows(_df(), m.row_proj, engine=wasm), lambda: _df().apply(m.row_proj, axis=1)),
        ("engine.apply.rows compile", lambda: E.udf_for(m.row_list),
         lambda: engine_apply_rows(_df(), m.row_list, engine=wasm), lambda: _df().apply(m.row_list, axis=1)),
    ]


ENTRY_IDS = ["Series.map", "udf.series", "udf.polars", "udf.scalar", "engine.apply.rows projection",
             "engine.apply.rows compile"]


def _repeat_problems(monkeypatch, row, calls: int = 3) -> list[str]:
    """Run one entry `calls` times: the first call must ask the compiler (else the row is vacuous), every later call
    must spawn none; each call counts exactly one fallback and equals engine="python"."""
    rid, udf_of, call, oracle = row
    sp = Spawns(monkeypatch)
    want = oracle()
    out = []
    for i in range(calls):
        u = udf_of()
        f0, n0 = u.fallbacks, sp.n
        got = _quiet(call)
        _same(got, want)
        if i == 0 and sp.n - n0 < 1:
            out.append(f"{rid}: the first call asked no compiler (vacuous)")
        if i > 0 and sp.n != n0:
            out.append(f"{rid}: call {i + 1} spawned {sp.n - n0} compiler(s)")
        if u.fallbacks - f0 != 1:
            out.append(f"{rid}: call {i + 1} counted {u.fallbacks - f0} fallbacks")
        if u.batch_crossings:
            out.append(f"{rid}: crossed ({u.batch_crossings}): the kernel was not refused")
    return out


@pytest.mark.parametrize("rid", ENTRY_IDS)
def test_e3fb_refusal_remembered_on_every_entry(m, monkeypatch, rid):
    row = dict((r[0], r) for r in _entries(m))[rid]
    assert _repeat_problems(monkeypatch, row) == []


@pytest.mark.parametrize("rid", ENTRY_IDS)
def test_control_refusal_never_cached_is_red(m, monkeypatch, rid):
    _fault(monkeypatch, "refusal_never_cached")
    row = dict((r[0], r) for r in _entries(m))[rid]
    probs = _repeat_problems(monkeypatch, row)
    assert any("spawned" in p for p in probs), probs


@pytest.mark.parametrize("rid", ENTRY_IDS)
def test_control_fallback_counted_twice_is_red(m, monkeypatch, rid):
    _fault(monkeypatch, "fallback_counted_twice")
    row = dict((r[0], r) for r in _entries(m))[rid]
    probs = _repeat_problems(monkeypatch, row)
    assert any("counted 2 fallbacks" in p for p in probs), probs


def test_e3fb_strict_mode_raises_the_remembered_refusal(m, monkeypatch):
    """`fallback="raise"` still raises on a repeat call -- the remembered verdict, as a FRESH exception each time."""
    st = wasm(fallback="raise")
    sp = Spawns(monkeypatch)
    seen = []
    for _ in range(3):
        with pytest.raises(WasmEngineRefusal) as ei:
            engine_map(_s(), m.k_map, engine=st)
        seen.append(ei.value)
        assert ei.value.reason == "kernel-not-compilable"
    assert sp.n == 1 and len({id(e) for e in seen}) == 3
    assert str(seen[1]) == str(seen[2])


# ---------------------------------------------------------------- the compiler identity is part of the key
def _fake_compiler(path, version):
    path.write_text("#!/bin/sh\n"
                    f'if [ "$1" = "--version" ]; then echo "pyths {version}"; exit 0; fi\n'
                    'echo "engine refusal [kernel-not-compilable]: this compiler refuses every kernel" >&2\n'
                    "exit 1\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _new_compiler_problems(m, monkeypatch, tmp_path, how: str) -> list[str]:
    """A compilable kernel, refused by compiler A, then compiled once compiler B is named."""
    from pythscribe._pin import COMPILER_VERSION

    if os.name == "nt":  # pragma: no cover - the fake compiler is a POSIX shell script
        pytest.skip("POSIX only")
    real = os.environ["PYTHSCRIBE_PYTHS"]
    a = _fake_compiler(tmp_path / "pyths_a", COMPILER_VERSION)
    link = tmp_path / "pyths"
    if how == "link":
        link.symlink_to(a)
        monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(link))
    else:
        monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(a))
    out = []
    if how == "scalar":
        u = wasm(m.k_ok_sc)
        _quiet(lambda: u(1.5))
        if u.fallbacks != 1:
            return [f"{how}: compiler A did not refuse (vacuous): fallbacks {u.fallbacks}"]
        monkeypatch.setenv("PYTHSCRIBE_PYTHS", real)
        f0 = u.fallbacks
        got = _quiet(lambda: u(1.5))  # the NEXT call asks compiler B
        if got != m.k_ok_sc(1.5):
            out.append(f"{how}: {got!r}")
        if u.fallbacks != f0:
            out.append(f"{how}: still refused on the next call after compiler B was named")
        return out
    u = E.udf_for(m.k_ok)
    got = _quiet(lambda: engine_map(_s(), m.k_ok, engine=wasm))
    _same(got, _s().map(m.k_ok))
    if u.fallbacks != 1 or u.batch_crossings:
        return [f"{how}: compiler A did not refuse (vacuous): {u.fallbacks} fallbacks, {u.batch_crossings} crossings"]
    if how == "link":
        link.unlink()
        link.symlink_to(real)
    else:
        monkeypatch.setenv("PYTHSCRIBE_PYTHS", real)
    got = _quiet(lambda: engine_map(_s(), m.k_ok, engine=wasm))
    _same(got, _s().map(m.k_ok))
    if u.batch_crossings == 0 or u.fallbacks != 1:
        out.append(f"{how}: compiler B was not asked: {u.fallbacks} fallbacks, {u.batch_crossings} crossings")
    return out


@pytest.mark.parametrize("how", ["path", "link", "scalar"])
def test_e3fb_a_new_compiler_is_asked_again(m, monkeypatch, tmp_path, how):
    assert _new_compiler_problems(m, monkeypatch, tmp_path, how) == []


@pytest.mark.parametrize("how", ["path", "link", "scalar"])
def test_control_refusal_key_without_identity_is_red(m, monkeypatch, tmp_path, how):
    _fault(monkeypatch, "refusal_key_without_identity")
    probs = _new_compiler_problems(m, monkeypatch, tmp_path, how)
    assert probs and not any("vacuous" in p for p in probs), probs


def _discovery_problems(monkeypatch, tmp_path) -> list[str]:
    """`find_pyths` is asked once while nothing changes, and again when the found file changes."""
    import pythscribe.build as BLD

    real = os.environ["PYTHSCRIBE_PYTHS"]
    p = tmp_path / "pyths_copy"
    shutil.copy2(real, p)
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(p))
    n = {"find": 0}
    find = BLD.find_pyths

    def counted():
        n["find"] += 1
        return find()

    monkeypatch.setattr(BLD, "find_pyths", counted)
    ids = [E._compiler_identity()[1] for _ in range(5)]
    out = []
    if n["find"] != 1 or len(set(ids)) != 1:
        out.append(f"asked {n['find']} times while nothing changed")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    E._compiler_identity()
    if n["find"] != 2:
        out.append(f"not asked again after the file changed ({n['find']})")
    return out


def test_e3fb_compiler_discovery_is_remembered_and_rechecked(m, monkeypatch, tmp_path):
    assert _discovery_problems(monkeypatch, tmp_path) == []


def test_control_compiler_memo_stale_is_red(m, monkeypatch, tmp_path):
    _fault(monkeypatch, "compiler_memo_stale")
    assert any("not asked again" in p for p in _discovery_problems(monkeypatch, tmp_path))


# ------------------------------------------------------------------------------------------------- #620
def _620_problems(m, monkeypatch) -> list[str]:
    """#620's witness: `s.map(wasm(f))` (the scalar entry once per ELEMENT) on a refused `f`."""
    s = pd.Series(np.random.default_rng(1).uniform(1, 100, 600))
    sp = Spawns(monkeypatch)
    asked = {"n": 0}
    real = E.compile_engine

    def counted(*a, **k):
        asked["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(E, "compile_engine", counted)
    u = wasm(m.k_elem)
    got = _quiet(lambda: s.map(u))
    _same(got, s.map(m.k_elem))
    out = []
    if sp.n != 1:
        out.append(f"{sp.n} compiler spawns for {len(s)} elements")
    if asked["n"] > 1:  # the remembered (and validated) refusal answers the element, not the compile path
        out.append(f"the compile path was entered {asked['n']} times for {len(s)} elements")
    if u.fallbacks != len(s):
        out.append(f"{u.fallbacks} fallbacks counted for {len(s)} calls")
    return out


def test_e3fb_620_per_element_calls_ask_the_compiler_once(m, monkeypatch):
    assert _620_problems(m, monkeypatch) == []


def test_control_620_refusal_never_cached_is_red(m, monkeypatch):
    _fault(monkeypatch, "refusal_never_cached")
    assert any("compiler spawns" in p for p in _620_problems(m, monkeypatch))


def _oracle_frame_problems(m) -> list[str]:
    s = _s()
    got = _quiet(lambda: wasm(m.who)(s))
    if wasm(m.who).fallbacks != 1:
        return [f"`who` did not fall back (vacuous): {wasm(m.who).fallbacks}"]
    return [] if got.tolist() == [0.0] * len(s) else [f"an engine frame sits between pandas and f: {got.tolist()}"]


def test_e3fb_wrapper_oracle_calls_the_function_itself(m):
    assert _oracle_frame_problems(m) == []


def test_control_wrapper_oracle_lambda_is_red(m, monkeypatch):
    _fault(monkeypatch, "wrapper_oracle_lambda")
    probs = _oracle_frame_problems(m)
    assert probs and "engine frame" in probs[0], probs


def test_e3fb_wrapper_oracle_keeps_constants(m):
    """With constants the forwarding call stays: the oracle passes them (positional and keyword)."""
    s = _s()
    u = wasm(m.k_c)
    _same(_quiet(lambda: u(s, 2.0)), s.map(lambda v: m.k_c(v, 2.0)))
    _same(_quiet(lambda: s.pipe(u, c=-3.5)), s.map(lambda v: m.k_c(v, c=-3.5)))
    assert u.fallbacks == 2 and u.batch_crossings == 0


# ------------------------------------------------------------------ what the key holds besides the compiler
def test_e3fb_the_lane_is_in_the_key(m):
    """`half` is refused on a float column (`-> int` cannot hold a float result) and compiled on an int column."""
    u = E.udf_for(m.half)
    _same(_quiet(lambda: engine_map(_s(), m.half, engine=wasm)), _s().map(m.half))
    assert u.fallbacks == 1 and u.batch_crossings == 0
    si = pd.Series([4, -7, 9], dtype="int64")
    _same(_quiet(lambda: engine_map(si, m.half, engine=wasm)), si.map(m.half))
    assert u.fallbacks == 1 and u.batch_crossings > 0


def test_e3fb_the_source_is_in_the_key(m, import_source):
    """Two functions of one name and one lane signature: the refused source's verdict never answers the other."""
    r = import_source(SAME_REFUSED, "e3fb_same_r").same
    c = import_source(SAME_COMPILED, "e3fb_same_c").same
    _same(_quiet(lambda: engine_map(_s(), r, engine=wasm)), _s().map(r))
    assert E.udf_for(r).fallbacks == 1
    _same(_quiet(lambda: engine_map(_s(), c, engine=wasm)), _s().map(c))
    assert E.udf_for(c).fallbacks == 0 and E.udf_for(c).batch_crossings > 0


def test_e3fb_the_compiler_fault_is_in_the_key(m, monkeypatch):
    """A compiler test fault changes the compiler's verdict: `keep` refused under `engine_str_slot_refused` (the
    test-faults compiler) is compiled by the same binary without it."""
    from conftest import gate
    from m3_common import faults_pyths

    fp = faults_pyths()
    gate(fp is not None, "the test-faults `pyths` (target/test-faults/release) is required")
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(fp))
    d = pd.Series(["ab", None, "c"], dtype="str")
    u = E.udf_for(m.keep)
    monkeypatch.setenv("PYTHSCRIBE_TEST_COMPILER_FAULT", "engine_str_slot_refused")
    _same(_quiet(lambda: engine_map(d, m.keep, engine=wasm)), d.map(m.keep))
    assert u.fallbacks == 1 and u.batch_crossings == 0 and u.last_fallback_reason == "binding-not-modelled"
    monkeypatch.delenv("PYTHSCRIBE_TEST_COMPILER_FAULT")
    _same(_quiet(lambda: engine_map(d, m.keep, engine=wasm)), d.map(m.keep))
    assert u.fallbacks == 1 and u.batch_crossings > 0


def test_e3fb_a_remembered_refusal_is_a_fresh_exception(m):
    """Where the fallback cannot be exact (a pandas SUBCLASS's call) the authority writes "fallback not provably
    exact" into the refusal it was offered; a remembered refusal is a new exception per call, so the text never
    accumulates."""
    class Frame(pd.DataFrame):
        @property
        def _constructor(self):
            return Frame

    msgs = []
    for _ in range(3):
        with pytest.raises(WasmEngineRefusal) as ei:
            engine_apply_rows(Frame(_df()), m.row_proj, engine=wasm)
        msgs.append(str(ei.value))
    assert msgs[0].count(E.NOT_EXACT) == 1 and msgs[0] == msgs[1] == msgs[2], msgs


def test_e3fb_discovery_without_the_env_variable(m, monkeypatch):
    """No `PYTHSCRIBE_PYTHS` (the bundled / dev-build / PATH discovery): the remembered answer is `find_pyths()`'s."""
    from pythscribe.build import find_pyths

    monkeypatch.delenv("PYTHSCRIBE_PYTHS")
    try:
        want = find_pyths()
    except Exception:  # noqa: BLE001
        pytest.skip("no compiler without PYTHSCRIBE_PYTHS in this checkout")
    assert E._find_compiler(find_pyths)[0] == want == E._find_compiler(find_pyths)[0]
    assert E._compiler_identity()[0] == want


def test_e3fb_a_deleted_compiler_is_not_used(m, monkeypatch, tmp_path):
    """The remembered discovery is re-checked: once the found file is gone, the compiler is unavailable (never the
    stale identity)."""
    p = tmp_path / "pyths_gone"
    shutil.copy2(os.environ["PYTHSCRIBE_PYTHS"], p)
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(p))
    E._compiler_identity()
    p.unlink()
    with pytest.raises(WasmEngineRefusal) as ei:
        E._compiler_identity()
    assert ei.value.reason == "compiler-unavailable"


def test_e3fb_a_scalar_udf_made_strict_raises(m):
    """A remembered scalar refusal is offered to the authority on every call: a UDF switched to `fallback="raise"`
    raises on its next call."""
    u = wasm(m.k_sc)
    assert _quiet(lambda: u(1.5)) == m.k_sc(1.5) and u.fallbacks == 1
    u.fallback = "raise"
    with pytest.raises(WasmEngineRefusal) as ei:
        u(1.5)
    assert ei.value.reason == "kernel-not-compilable" and u.fallbacks == 1


def test_e3fb_a_killed_compiler_gives_no_verdict(m, monkeypatch, tmp_path):
    """A compiler killed by a signal decided nothing: the next call asks again."""
    from pythscribe._pin import COMPILER_VERSION

    if os.name == "nt":  # pragma: no cover
        pytest.skip("POSIX only")
    k = tmp_path / "pyths_killed"
    k.write_text("#!/bin/sh\n"
                 f'if [ "$1" = "--version" ]; then echo "pyths {COMPILER_VERSION}"; exit 0; fi\n'
                 "kill -9 $$\n", encoding="utf-8")
    k.chmod(0o755)
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(k))
    sp = Spawns(monkeypatch)
    for _ in range(2):
        _same(_quiet(lambda: engine_map(_s(), m.k_ok, engine=wasm)), _s().map(m.k_ok))
    assert sp.n == 2 and E.udf_for(m.k_ok).fallbacks == 2


def test_e3fb_a_module_shadow_refusal_is_not_remembered(m):
    """G-A1's per-call shadow refusal is not the compiler's verdict: once the shadow is removed, the scalar entry
    compiles (the remembered verdicts are the compiler's only)."""
    u = wasm(m.k_abs)
    m.abs = lambda v: 0.0
    try:
        assert _quiet(lambda: u(-1.5)) == 1.0 and u.fallbacks == 1
    finally:
        del m.abs
    assert _quiet(lambda: u(-1.5)) == 2.5 and u.fallbacks == 1


# ----------------------------------------------------------------------------------------------- OQ2 (b)
def _str_nan():
    return pd.Series(["a", None, "b"], dtype="str")


def _oq2_rows(m):
    """(id, the udf, the default call, engine="python"'s call, the strict call): a kernel RETURNING the missing
    value it was given, on every entry that can hand it one."""
    st = wasm(fallback="raise")
    obj = lambda: pd.Series(["a", None, "b"], dtype=object)  # noqa: E731
    ps = lambda: pl.Series("s", ["a", None, "b"])  # noqa: E731
    return [
        ("Series.map str nan", lambda: E.udf_for(m.ident_s), lambda: engine_map(_str_nan(), m.ident_s, engine=wasm),
         lambda: _str_nan().map(m.ident_s), lambda: engine_map(_str_nan(), m.ident_s, engine=st)),
        ("Series.map object None", lambda: E.udf_for(m.ident_s), lambda: engine_map(obj(), m.ident_s, engine=wasm),
         lambda: obj().map(m.ident_s), lambda: engine_map(obj(), m.ident_s, engine=st)),
        ("udf.series", lambda: wasm(m.ident_s), lambda: wasm(m.ident_s)(_str_nan()), lambda: _str_nan().map(m.ident_s),
         lambda: wasm(m.ident_s, fallback="raise")(_str_nan())),
        ("engine.apply.rows", lambda: E.udf_for(m.row_s),
         lambda: engine_apply_rows(pd.DataFrame({"s": _str_nan()}), m.row_s, engine=wasm),
         lambda: pd.DataFrame({"s": _str_nan()}).apply(m.row_s, axis=1),
         lambda: engine_apply_rows(pd.DataFrame({"s": _str_nan()}), m.row_s, engine=st)),
        ("udf.polars skip_nulls=False", lambda: wasm(m.ident_s, skip_nulls=False),
         lambda: wasm(m.ident_s, skip_nulls=False)(ps()),
         lambda: ps().map_elements(m.ident_s, skip_nulls=False, return_dtype=pl.String),
         lambda: wasm(m.ident_s, skip_nulls=False, fallback="raise")(ps())),
    ]


OQ2_IDS = ["Series.map str nan", "Series.map object None", "udf.series", "engine.apply.rows",
           "udf.polars skip_nulls=False"]


def _oq2_problems(m, rid) -> list[str]:
    _, udf_of, call, oracle, strict = dict((r[0], r) for r in _oq2_rows(m))[rid]
    with pytest.raises(WasmEngineRefusal) as ei:  # the strict mode: the refusal, its reason and its mark
        with warnings.catch_warnings():
            warnings.simplefilter("error", WasmEngineFallbackWarning)
            strict()
    if ei.value.reason != "output-unrepresentable" or getattr(ei.value, "missing_returned", None) is not True:
        return [f"{rid}: strict gave {ei.value.reason!r} (vacuous)"]
    u = udf_of()
    f0 = u.fallbacks
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            got = call()
        except WasmEngineRefusal as e:
            return [f"{rid}: raised under the default fallback: {e.reason}"]
    _same(got, oracle())
    fb = [x for x in w if issubclass(x.category, WasmEngineFallbackWarning)]
    out = []
    if len(fb) != 1 or "reason `output-unrepresentable`" not in str(fb[0].message):
        out.append(f"{rid}: warnings {[str(x.message)[:120] for x in w]}")
    if u.fallbacks - f0 != 1 or u.last_fallback_reason != "output-unrepresentable":
        out.append(f"{rid}: counted {u.fallbacks - f0}, reason {u.last_fallback_reason}")
    return out


@pytest.mark.parametrize("rid", OQ2_IDS)
def test_e3fb_oq2_returned_missing_falls_back(m, rid):
    assert _oq2_problems(m, rid) == []


@pytest.mark.parametrize("rid", OQ2_IDS)
def test_control_missing_returned_not_routed_is_red(m, monkeypatch, rid):
    _fault(monkeypatch, "missing_returned_not_routed")
    probs = _oq2_problems(m, rid)
    assert probs and "raised under the default fallback" in probs[0], probs


def test_e3fb_oq2_size_limit_still_raises(m, monkeypatch):
    """The 1 GiB str-result cap shares the reason name and is NOT covered: it raises under the default fallback."""
    s = pd.Series(["abc", "def"], dtype="str")
    _same(engine_map(s, m.dbl, engine=wasm(fallback="raise")), s.map(m.dbl))  # compiles (the row is not vacuous)
    monkeypatch.setattr(B, "MAX_UTF8_RESULT_BYTES", 4)
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(s, m.dbl, engine=wasm)
    assert ei.value.reason == "output-unrepresentable" and getattr(ei.value, "missing_returned", None) is None
    assert E.udf_for(m.dbl).fallbacks == 0


# ------------------------------------------------------------------------------------- the polars Struct
def _struct_frame():
    return pl.DataFrame({"A": [1.0, 2.0, None], "B": [3.0, 4.0, 5.0]})


def _struct_problems(m) -> list[str]:
    """E3's struct refusal, narrowed by the polars row entry: a row kernel the row entry models (`rowk`) now
    COMPILES -- no fallback, crossings, the plain call's outcome; every other Struct shape (an element kernel on a
    Struct, a row kernel reading `row.A`, which a dict does not have) keeps the E3 refusal (reason, fallback)."""
    out = []
    u = wasm(m.rowk)
    plain = _struct_frame().head(2).select(pl.struct(["A", "B"]).map_elements(m.rowk, return_dtype=pl.Float64)
                                           .alias("r"))["r"].to_list()
    for _ in range(2):
        try:
            got = _struct_frame().head(2).select(pl.struct(["A", "B"]).map_batches(u, return_dtype=pl.Float64)
                                                 .alias("r"))["r"].to_list()
        except WasmEngineRefusal as e:
            out.append(f"rowk: refused under the default fallback ({e})")
            break
        if got != plain:
            out.append(f"rowk: {got} vs {plain}")
    if u.fallbacks != 0 or u.batch_crossings != 2:
        out.append(f"rowk: {u.fallbacks} fallbacks, {u.batch_crossings} crossings (want 0, 2: compiled)")
    for fn, n in ((m.rowk, 2), (m.rowk_attr, 2), (m.elem_on_struct, 1)):
        if fn is m.rowk:
            # the raising row (`None + 5.0`): CPython's own TypeError from the compiled call (the row re-run)
            u = wasm(fn)
            try:
                _struct_frame().select(pl.struct(["A", "B"]).map_batches(u, return_dtype=pl.Float64))
                out.append("rowk: the None row did not raise")
            except TypeError as e:
                if "NoneType" not in str(e) or u.fallbacks != 0:
                    out.append(f"rowk: {e!r}, {u.fallbacks} fallbacks")
            continue
        u = wasm(fn)
        sel = lambda: _struct_frame().select(pl.struct(["A", "B"]).map_batches(u, return_dtype=pl.Float64)  # noqa: E731
                                             .alias("r"))["r"]
        plain = lambda: _struct_frame().select(pl.struct(["A", "B"]).map_elements(fn, return_dtype=pl.Float64)  # noqa: E731
                                               .alias("r"))["r"]
        try:
            want = ("ok", plain().to_list())
        except Exception as e:  # noqa: BLE001 -- CPython's own outcome is the oracle
            want = ("raise", type(e).__name__)
        for _ in range(n):
            try:
                got = ("ok", _quiet(sel).to_list())
            except WasmEngineRefusal as e:
                out.append(f"{fn.__name__}: refused under the default fallback ({e})")
                break
            except Exception as e:  # noqa: BLE001
                got = ("raise", type(e).__name__)
            if got != want:
                out.append(f"{fn.__name__}: {got} vs {want}")
        if not out and (u.fallbacks != n or u.last_fallback_reason != "binding-not-modelled"):
            out.append(f"{fn.__name__}: {u.fallbacks} fallbacks, reason {u.last_fallback_reason}")
    strict = wasm(m.rowk_attr, fallback="raise")
    try:
        strict(_struct_frame().select(pl.struct(["A", "B"]).alias("r"))["r"])
        out.append("strict: no refusal")
    except WasmEngineRefusal as e:
        if e.reason != "binding-not-modelled":
            out.append(f"strict: reason {e.reason!r}")
    return out


def test_e3fb_polars_struct_is_a_compile_refusal_with_a_reason(m):
    assert _struct_problems(m) == []


def test_control_struct_refusal_data_is_red(m, monkeypatch):
    _fault(monkeypatch, "struct_refusal_data")
    assert any("refused under the default fallback" in p for p in _struct_problems(m))


# ------------------------------------------------------------------------------------ fallback_report()
def _report_problems(m, monkeypatch) -> list[str]:
    PD.fallback_report(reset=True)
    _quiet(lambda: engine_map(_str_nan(), m.ident_s, engine=wasm))  # (recorded first, listed last: most calls first)
    for _ in range(2):
        _quiet(lambda: wasm(m.k_wrap)(_s()))
    for _ in range(3):
        _quiet(lambda: engine_map(_s(), m.k_map, engine=wasm))
    rep = PD.fallback_report()
    mod = m.__name__
    want = [{"function": f"{mod}.k_map", "entry": "Series.map", "reason": "kernel-not-compilable", "calls": 3},
            {"function": f"{mod}.k_wrap", "entry": "udf.series", "reason": "kernel-not-compilable", "calls": 2},
            {"function": f"{mod}.ident_s", "entry": "Series.map", "reason": "output-unrepresentable", "calls": 1}]
    out = [] if rep == want else [f"report {rep}"]
    if PD.fallback_report(reset=True) != want or PD.fallback_report() != []:
        out.append("reset")
    return out


def test_e3fb_fallback_report(m, monkeypatch):
    assert _report_problems(m, monkeypatch) == []


def test_control_fallback_report_unfed_is_red(m, monkeypatch):
    _fault(monkeypatch, "fallback_report_unfed")
    assert any(p.startswith("report") for p in _report_problems(m, monkeypatch))


def test_e3fb_fallback_report_imports_nothing():
    """`pythscribe.data.fallback_report` is reachable from `import pythscribe.data`, which imports no engine, pandas
    or polars (R-A2-13); calling it imports the engine and still no library. The positive leg proves the probe sees
    an import."""
    code = ("import sys, pythscribe.data as D\n"
            "a = ['pythscribe.data.engine' in sys.modules, 'pandas' in sys.modules, 'polars' in sys.modules]\n"
            "r = D.fallback_report()\n"
            "print(a, r, 'pythscribe.data.engine' in sys.modules, 'pandas' in sys.modules)\n")
    env = {k: v for k, v in os.environ.items() if k != "PYTHSCRIBE_TEST_FAULT"}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[False, False, False] [] True False", out.stdout


# ------------------------------------------------------------------------- the generated edge sweep
NAN = float("nan")
EDGE_FLOATS = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 1e300, -1e300, 5e-324, float("inf"), float("-inf"), NAN,
               -abs(NAN), float(2 ** 53), float(2 ** 53 + 2)]
EDGE_INTS = [0, 1, -1, 2 ** 53, 2 ** 53 + 1, 2 ** 63 - 1, -(2 ** 63), True, False]
EDGE_STRS = ["", "a", "ß", "𝔘", "\x00", "é"]


def _bits(v):
    import struct as _st

    if isinstance(v, float):
        return ("float", _st.pack("<d", v))
    return (type(v).__name__, v if v is not None and not (v is pd.NA) else repr(v))


def _cells(x):
    vals = x.to_list() if hasattr(x, "to_list") else list(x)
    return [_bits(v) for v in vals]


def _sweep_cases():
    """(case id, column builder, kernel name, entry): each column of the edge catalogue on every entry that can
    take it -- floats (with NaN of both signs, -0.0, subnormal, inf), an Int64 column with NA (pandas hands floats
    under `Series.map`), an object float column with None, int64 edges (bool excluded: an int64 column), str edges with
    the `str` dtype's nan, and polars floats / strings with a null."""
    pdf = [("float64", lambda: pd.Series(EDGE_FLOATS), "ek"),
           ("Int64-NA", lambda: pd.Series([1, None, -2, 2 ** 53 + 1], dtype="Int64"), "ek"),
           ("object-float-None", lambda: pd.Series([1.5, None, -0.0], dtype=object), "ek"),
           ("int64", lambda: pd.Series([v for v in EDGE_INTS if type(v) is int], dtype="int64"), "ek_i"),
           ("str-nan", lambda: pd.Series(EDGE_STRS + [None], dtype="str"), "ek_s")]
    out = []
    for cid, col, k in pdf:
        out.append((f"Series.map/{cid}", col, k, "Series.map"))
        out.append((f"udf.series/{cid}", col, k, "udf.series"))
    out.append(("udf.polars/float-null", lambda: pl.Series("x", EDGE_FLOATS + [None]), "ek", "udf.polars"))
    out.append(("udf.polars/str-null", lambda: pl.Series("x", EDGE_STRS + [None]), "ek_s", "udf.polars"))
    out.append(("udf.scalar/floats", lambda: EDGE_FLOATS, "ek", "udf.scalar"))
    out.append(("udf.scalar/ints", lambda: EDGE_INTS, "ek_i", "udf.scalar"))
    return out


SWEEP = _sweep_cases()


def _sweep_problems(m, monkeypatch, case) -> list[str]:
    cid, col, kname, entry = case
    f = getattr(m, kname)
    sp = Spawns(monkeypatch)
    out = []
    for call in range(3):
        u = E.udf_for(f)
        f0, n0 = u.fallbacks, sp.n
        if entry == "Series.map":
            got, want = _quiet(lambda: engine_map(col(), f, engine=wasm)), col().map(f)
            calls = 1
        elif entry == "udf.series":
            got, want = _quiet(lambda: wasm(f)(col())), col().map(f)
            calls = 1
        elif entry == "udf.polars":
            got = _quiet(lambda: wasm(f)(col()))
            want = col().map_elements(f, skip_nulls=True, return_dtype=pl.String if kname == "ek_s" else pl.Float64)
            calls = 1
        else:
            vals = col()
            got, want = [_quiet(lambda v=v: wasm(f)(v)) for v in vals], [f(v) for v in vals]
            calls = len(vals)
        if _cells(got) != _cells(want) or str(getattr(got, "dtype", "")) != str(getattr(want, "dtype", "")):
            out.append(f"{cid} call {call + 1}: {_cells(got)} vs {_cells(want)}")
        if u.fallbacks - f0 != calls:
            out.append(f"{cid} call {call + 1}: counted {u.fallbacks - f0} for {calls}")
        if call > 0 and sp.n != n0:
            out.append(f"{cid} call {call + 1}: {sp.n - n0} compiler spawns")
        if u.batch_crossings:
            out.append(f"{cid}: crossed (the kernel was not refused)")
    return out


@pytest.mark.parametrize("case", SWEEP, ids=[c[0] for c in SWEEP])
def test_e3fb_edge_sweep(m, monkeypatch, case):
    assert _sweep_problems(m, monkeypatch, case) == []


@pytest.mark.parametrize("case", SWEEP, ids=[c[0] for c in SWEEP])
def test_control_edge_sweep_refusal_never_cached_is_red(m, monkeypatch, case):
    _fault(monkeypatch, "refusal_never_cached")
    assert any("spawns" in p for p in _sweep_problems(m, monkeypatch, case))
