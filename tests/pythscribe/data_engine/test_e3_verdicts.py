"""Cached engine verdicts are used only for what they were made for (the E3 fallback contract), generated.

Every cached decision of `engine=wasm` -- a compiled module (an ADMISSION) and a remembered compile refusal -- may be
reused only while the function's code, defaults, closure cells, the globals and builtins its lowered names resolve
to, the compiler and the input lanes are the ones it was made for. The sweep crosses

  the change: none; the code replaced; a closure cell changed; a lowered global rebound; a builtin shadowed (in the
  `builtins` module, and in the function's own builtins); the compiler replaced (a new path, the same path
  rewritten, a symlink retargeted); the input dtype changed; the function redefined from the same source (a new code
  object, the module executed again)
  x the entry: `Series.map(f, engine=wasm)`, the `wasm(f)(s)` wrapper, polars `map_batches(wasm(f))`, the scalar
  call `wasm(f)(v)`, the row apply `DataFrame.apply(f, axis=1, engine=wasm)`
  x the verdict made BEFORE the change: admitted / refused,

and requires, after the change: the call equals CPython's own (`engine="python"`), and makes the decision a FRESH
engine makes for the changed function (empty process tables, a new UDF): the same value, fallback or not, and reason.
The no-change row also proves the cache is used (no compiler spawn). Paired controls (`PYTHSCRIBE_TEST_FAULT`):
`validity_token_ignored`, `validity_identity_ignored` / `refusal_key_without_identity`, `validity_proof_reused`.

Beside it: the wrapper oracle's pandas dispatch for a function carrying mapping attributes (`wrapper_oracle_direct`);
which returned missing values route to the default fallback (`missing_provenance_ignored`, `provenance_input_only`,
`missing_returned_not_routed`); `fallback_report()` and the engine locks across `fork` and `spawn`
(`fork_state_inherited`); a compiler installed earlier on an unchanged PATH (`compiler_memo_stale`).
"""
from __future__ import annotations

import builtins
import json
import multiprocessing as mp
import os
import shutil
import subprocess
import sys
import threading
import types
import warnings
import weakref

import pytest

from conftest import gate_import

pd = gate_import("pandas")
pl = gate_import("polars")

from m3_common import assert_same_series, engine_apply_rows, engine_env, engine_map  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
import pythscribe.data as PD  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.decorators import WasmEngineFallbackWarning  # noqa: E402

POSIX = os.name != "nt"
ENTRIES = ["Series.map", "udf.series", "udf.polars", "udf.scalar", "engine.apply.rows"]
VERDICTS = ["admitted", "refused"]
CHANGES = ["none", "code", "closure_cell", "global_rebound", "builtin_module", "builtin_dict", "compiler_path",
           "compiler_inplace", "compiler_link", "compiler_touched", "compiler_removed", "nojit", "dtype", "same_code",
           "same_module"]
NO_COMPILER = ("compiler_removed", "nojit")  # no compiler is usable after the change
# a closure is refused before any compile (its cells are not part of the compile unit): no admission can go stale
NOT_APPLICABLE = {("closure_cell", "admitted")}
REPLACED = ("compiler_path", "compiler_inplace", "compiler_link")  # a refusing compiler swapped with an admitting one
FLOATS, INTS = [1.5, -2.5, 4.0], [1, -2, 4]


def _body(verdict: str, k: str, scale: str, row: bool) -> str:
    """The kernel text: `abs` (a lowered builtin) of the input, scaled; the refused form goes through a list."""
    x = 'row["a"]' if row else "x"
    if verdict == "admitted":
        return f"    return abs({x}) * {scale}\n"
    return f"    a = []\n    a.append(abs({x}))\n    return a[0] * {scale}\n"


def _module(entry: str, verdict: str, change: str) -> str:
    row = entry == "engine.apply.rows"
    sig = "row" if row else "x: float"
    # (a compiler row's refusal is the fake compiler's; with the compiler removed, a refusal is a refused kernel's)
    v = "admitted" if change in REPLACED else verdict
    if change == "closure_cell":  # (refused only: see NOT_APPLICABLE)
        x = 'row["a"]' if row else "x"
        return (f"def make(c):\n    def k({sig}) -> float:\n        a = []\n        a.append(abs({x}))\n"
                "        return a[0] * c + 1.0\n    return k\n\n\nk = make(2.0)\n")
    return (f"def k({sig}) -> float:\n" + _body(v, "k", "2.0 + 1.0", row) + "\n\n"
            f"def alt({sig}) -> float:\n" + _body(v, "alt", "3.0 - 1.0", row))


def _fake_compiler(path, version):
    path.write_text("#!/bin/sh\n"
                    f'if [ "$1" = "--version" ]; then echo "pyths {version}"; exit 0; fi\n'
                    'echo "engine refusal [kernel-not-compilable]: this compiler refuses every kernel" >&2\n'
                    "exit 1\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _inputs(entry: str, dtype: str):
    vals = FLOATS if dtype == "float" else INTS
    if entry in ("Series.map", "udf.series"):
        return pd.Series(vals)
    if entry == "udf.polars":
        return pl.DataFrame({"x": vals})
    if entry == "udf.scalar":
        return vals[1]
    return pd.DataFrame({"a": vals})


def _engine_call(entry: str, f, data):
    """The engine call; the wrapper entries call the UDF the user HOLDS (`u = wasm(f)` made before the change: the
    same object `wasm(f)` returns, `udf_for`), not a new `wasm(f)` (whose decoration re-reads the def line)."""
    if entry == "Series.map":
        return engine_map(data, f, engine=wasm)
    u = E.udf_for(f)
    if entry == "udf.series":
        return u(data)
    if entry == "udf.polars":
        return data.select(pl.col("x").map_batches(u, return_dtype=pl.Float64))["x"]
    if entry == "udf.scalar":
        return u(data)
    return engine_apply_rows(data, f, engine=wasm)


def _python_call(entry: str, f, data):
    if entry in ("Series.map", "udf.series"):
        return data.map(f)
    if entry == "udf.polars":
        return data["x"].map_elements(f, return_dtype=pl.Float64)
    if entry == "udf.scalar":
        return f(data)
    return data.apply(f, axis=1)


def _observe(entry: str, f, data) -> tuple:
    """(value or the exception, fell back?, the fallback reason) of one engine call."""
    u = E.udf_for(f)
    f0 = u.fallbacks
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", WasmEngineFallbackWarning)
            warnings.simplefilter("ignore", RuntimeWarning)
            v = _engine_call(entry, f, data)
    except BaseException as e:  # noqa: BLE001 -- an exception is an observation
        return ("raises", type(e).__name__, getattr(e, "reason", None)), None, None
    fell = u.fallbacks - f0
    return v, fell, (u.last_fallback_reason if fell else None)


def _same_value(a, b) -> bool:
    if isinstance(a, tuple) or isinstance(b, tuple):
        return type(a) is type(b) and a == b
    try:
        if isinstance(b, pd.Series):
            assert_same_series(a, b)
            return True
        if isinstance(b, pl.Series):
            return a.dtype == b.dtype and a.to_list() == b.to_list()
        return type(a) is type(b) and (a == b or (a != a and b != b))
    except AssertionError:
        return False


def _fresh_process_tables(monkeypatch):
    """What a NEW process holds: no remembered refusal, projection, discovery, identity, UDF or report."""
    for name, empty in (("_REFUSED", dict), ("_PROJ", dict), ("_PYTHS_ID", dict), ("_FOUND", dict),
                        ("_DISCOVERY", lambda: [None])):
        if hasattr(E, name):  # (whichever memos this engine has)
            monkeypatch.setattr(E, name, empty())
    monkeypatch.setattr(E, "_UDFS", weakref.WeakKeyDictionary())


def _held_modules(u) -> dict:
    """The engine modules the UDF's current record holds: lane key -> (the compiler identity that made it, module)."""
    rec = u._current()
    entries = getattr(rec, "entries", None)
    if entries is None:  # (an engine without the validity record: bare modules, no identity recorded)
        return {k: (None, x) for k, x in getattr(u, "_kernels", {}).items()}
    return {k[1:]: (ident, v) for k, (ident, kind, v) in entries.items() if k and k[0] == "K"}


class _Spawns:
    """Counts compiler runs (`n`: any `pyths ... compile`; `modules`: the engine module compiles, `--engine`)."""

    def __init__(self, monkeypatch):
        self.n = self.modules = 0
        real = subprocess.run

        def run(argv, *a, **k):
            if isinstance(argv, (list, tuple)) and "compile" in [str(x) for x in argv]:
                self.n += 1
                self.modules += "--engine" in [str(x) for x in argv]
            return real(argv, *a, **k)

        monkeypatch.setattr(subprocess, "run", run)


def _row_problems(entry, verdict, change, import_source, monkeypatch, tmp_path) -> list[str]:
    """One sweep row: warm the verdict, apply the change, compare the next call with CPython and a fresh engine."""
    from pythscribe._pin import COMPILER_VERSION

    rid = f"{change} x {entry} x {verdict}"
    _fresh_process_tables(monkeypatch)  # each row starts as a new process (rows share kernel texts)
    mod = import_source(_module(entry, verdict, change), "vk")
    f = mod.k
    if change == "builtin_dict":  # a function whose OWN builtins are a dict of its own
        g = dict(mod.__dict__, __builtins__=dict(builtins.__dict__))
        f = types.FunctionType(mod.k.__code__, g, "k")
        f.__annotations__ = dict(mod.k.__annotations__)
    real = os.environ["PYTHSCRIBE_PYTHS"]
    if change == "compiler_touched":  # the same compiler under a new identity (a rebuilt binary)
        good = tmp_path / "pyths_real"
        shutil.copy2(real, good)
        monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(good))
    if change in REPLACED:
        if not POSIX:  # pragma: no cover - the fake compiler is a POSIX shell script
            pytest.skip("POSIX only")
        fake = _fake_compiler(tmp_path / "pyths_fake", COMPILER_VERSION)
        good = tmp_path / "pyths_real"
        shutil.copy2(real, good)
        first, then = (good, fake) if verdict == "admitted" else (fake, good)
        if change == "compiler_path":
            monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(first))
        elif change == "compiler_inplace":
            p = tmp_path / "pyths_here"
            shutil.copy2(first, p)
            monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(p))
        else:
            link = tmp_path / "pyths_link"
            link.symlink_to(first)
            monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(link))
    data = _inputs(entry, "float")
    warm, fell, _ = _observe(entry, f, data)
    want_fell = 0 if verdict == "admitted" else 1
    if fell != want_fell:
        return [f"{rid}: the warm call made no {verdict} verdict (vacuous row): fell {fell}, {warm!r}"]
    restore = []
    sp = _Spawns(monkeypatch)
    if change == "code":
        f.__code__ = mod.alt.__code__
    elif change == "closure_cell":
        f.__closure__[0].cell_contents = -7.0
    elif change == "global_rebound":
        mod.abs = lambda v: 42.0
    elif change == "builtin_module":
        old = builtins.abs
        builtins.abs = lambda v: 42.0
        restore.append(lambda: setattr(builtins, "abs", old))
    elif change == "builtin_dict":
        f.__builtins__["abs"] = lambda v: 42.0
    elif change == "compiler_path":
        monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(then))
    elif change == "compiler_inplace":
        shutil.copy2(then, tmp_path / "pyths_here")
    elif change == "compiler_link":
        (tmp_path / "pyths_link").unlink()
        (tmp_path / "pyths_link").symlink_to(then)
    elif change == "compiler_removed":
        monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tmp_path / "no-such-pyths"))
    elif change == "nojit":
        monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    elif change == "compiler_touched":
        st = (tmp_path / "pyths_real").stat()
        os.utime(tmp_path / "pyths_real", ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 9))
    elif change == "dtype":
        data = _inputs(entry, "int")
    elif change == "same_code":
        old_code = f.__code__
        f.__code__ = old_code.replace()  # an EQUAL code object that is not the same object
        assert f.__code__ is not old_code and f.__code__ == old_code
    elif change == "same_module":
        again = types.ModuleType(mod.__name__)
        again.__file__ = mod.__file__
        exec(compile(open(mod.__file__, encoding="utf-8").read(), mod.__file__, "exec"), again.__dict__)
        f = again.k
    try:
        got = _observe(entry, f, data)
        n_spawned = sp.n
        u = E.udf_for(f)
        # (an engine without the verdict record holds bare modules: no identity is recorded with them)
        held = _held_modules(u)
        now_ident = E._usable_compiler_identity()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            want = _python_call(entry, f, data)
        _fresh_process_tables(monkeypatch)
        fresh = _observe(entry, f, data)
    finally:
        for r in restore:
            r()
    out = []
    # a value must be CPython's; a loud refusal (an exception) is a contract, judged by the fresh engine below
    if not isinstance(got[0], tuple) and not _same_value(got[0], want):
        out.append(f"{rid}: WRONG RESULT {got[0]!r}, CPython {want!r}")
    if change == "compiler_touched" and verdict == "refused" and n_spawned < 1:
        out.append(f"{rid}: a compiler with a new identity was not asked")
    if change == "compiler_touched" and verdict == "admitted" and not any(
            i == now_ident for i, _ in held.values()):
        # (the module may come from the disk cache under the new identity: what matters is whose it is)
        out.append(f"{rid}: the module made under the old compiler identity was reused: {list(held.values())}, "
                   f"the compiler is {now_ident}")
    if change in NO_COMPILER and verdict == "admitted" and entry != "engine.apply.rows":
        # the one documented exception: a module a compiler built from this very source is the artifact when no
        # compiler is usable now (the shipped-bytes rule); a fresh engine, having none, falls back -- same value.
        # (The row apply asks the compiler for its projection on every call, before any module: no exception there.)
        if got[1] != 0 or fresh[1:] != (1, "compiler-unavailable") or not _same_value(got[0], want):
            out.append(f"{rid}: with no compiler now, the built module is not reused: {got[1:]}, fresh {fresh[1:]}")
    elif not _same_value(got[0], fresh[0]) or got[1:] != fresh[1:]:
        out.append(f"{rid}: cached decision {got[1:]} / {got[0]!r} differs from a fresh engine's {fresh[1:]} / "
                   f"{fresh[0]!r}")
    if change == "none" and n_spawned:
        out.append(f"{rid}: the unchanged function asked the compiler again ({n_spawned} spawns): the cache is unused")
    return out


ROWS = [(c, en, v) for c in CHANGES for en in ENTRIES for v in VERDICTS if (c, v) not in NOT_APPLICABLE]


@pytest.mark.parametrize("change,entry,verdict", ROWS, ids=[f"{c}-{en}-{v}" for c, en, v in ROWS])
def test_e3v_cached_verdict_matches_a_fresh_engine(change, entry, verdict, engine_env, import_source, monkeypatch,
                                                   tmp_path, allow_fallback):
    assert _row_problems(entry, verdict, change, import_source, monkeypatch, tmp_path) == []


# the paired controls: each fault makes its change's rows RED (on every entry where the fault's path is reached)
CONTROLS = [
    ("validity_token_ignored", "code", "admitted", ENTRIES, "WRONG RESULT"),
    # (the row apply asks its projection, keyed by the compiler identity, before its module: a new compiler is
    # asked there whatever the module cache holds)
    ("validity_identity_ignored", "compiler_path", "admitted", ["Series.map", "udf.series", "udf.polars", "udf.scalar"],
     "differs from a fresh"),
    ("validity_identity_ignored", "compiler_link", "refused", ["udf.scalar"], "differs from a fresh"),
    ("refusal_key_without_identity", "compiler_inplace", "refused",
     ["Series.map", "udf.series", "udf.polars", "engine.apply.rows"], "differs from a fresh"),
    ("validity_proof_reused", "builtin_dict", "admitted", ENTRIES, "WRONG RESULT"),
    ("validity_proof_reused", "builtin_module", "admitted", ENTRIES, "WRONG RESULT"),
]
CONTROL_ROWS = [(fault, ch, v, en, word) for fault, ch, v, ens, word in CONTROLS for en in ens]


@pytest.mark.parametrize("fault,change,verdict,entry,word", CONTROL_ROWS,
                         ids=[f"{a}-{b}-{c}-{d}" for a, b, c, d, _ in CONTROL_ROWS])
def test_control_e3v_fault_turns_the_sweep_red(fault, change, verdict, entry, word, engine_env, import_source,
                                               monkeypatch, tmp_path, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    probs = _row_problems(entry, verdict, change, import_source, monkeypatch, tmp_path)
    assert any(word in p for p in probs) and not any("vacuous" in p for p in probs), probs


# ------------------------------------------------------------- the wrapper oracle's pandas dispatch
MAPPING_ATTRS = ("keys", "__getitem__", "__contains__", "__len__", "__iter__", "__missing__")


def _dispatch_subjects(mod):
    """Callables the wrapper's oracle hands to pandas: the refused function carrying every subset of the attributes
    pandas' `is_dict_like` reads (plus `__len__` / `__iter__` / `__missing__`, read on its mapping branch), a callable
    `dict` subclass, a callable object with mapping attributes, and a `functools.partial` with them."""
    import functools
    import itertools

    out = []
    for n in range(len(MAPPING_ATTRS) + 1):
        for attrs in itertools.combinations(MAPPING_ATTRS, n):
            f = types.FunctionType(mod.k.__code__, mod.k.__globals__, "k")
            f.__annotations__ = dict(mod.k.__annotations__)
            for a in attrs:
                setattr(f, a, {"keys": lambda: [], "__getitem__": lambda key: 0.0, "__contains__": lambda key: False,
                               "__len__": lambda: 0, "__iter__": lambda: iter(()),
                               "__missing__": lambda key: -1.0}[a])
            out.append(("function+" + "+".join(attrs) if attrs else "function", f))

    class CallableDict(dict):
        def __call__(self, x):
            return mod.k(x)

    class CallableMapping:
        def keys(self):
            return []

        def __getitem__(self, key):
            return 0.0

        def __contains__(self, key):
            return False

        def __call__(self, x):
            return mod.k(x)

    p = functools.partial(mod.k)
    p.keys, p.__getitem__, p.__contains__ = (lambda: []), (lambda key: 0.0), (lambda key: False)
    out += [("callable dict", CallableDict({1.5: 99.0})), ("callable mapping object", CallableMapping()),
            ("partial+mapping attrs", p)]
    return out


def _dispatch_problems(import_source, monkeypatch) -> list[str]:
    mod = import_source("def k(x: float) -> float:\n    a = [x]\n    return a[0] + 1.0\n", "disp")
    handed = []
    real_map = pd.Series.map

    def spy(self, func=None, *a, **k):
        handed.append(func)
        return real_map(self, func, *a, **k)

    out, ran = [], 0
    for data in (pd.Series(FLOATS), pd.Series([1.5, float("nan"), -0.0])):
        for name, f in _dispatch_subjects(mod):
            try:
                wasm(f)
            except BaseException:  # noqa: BLE001 -- `wasm()` refuses the object itself: no wrapper, no oracle
                continue
            ran += 1
            # main's oracle: pandas' base `Series.map` handed a forwarding lambda
            try:
                want = real_map(data, lambda x: f(x))
            except BaseException as e:  # noqa: BLE001
                want = ("raises", type(e).__name__)
            handed.clear()
            monkeypatch.setattr(pd.Series, "map", spy)
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", WasmEngineFallbackWarning)
                    got = wasm(f)(data)
            except BaseException as e:  # noqa: BLE001
                got = ("raises", type(e).__name__)
            finally:
                monkeypatch.setattr(pd.Series, "map", real_map)
            if not _same_value(got, want):
                out.append(f"{name} on {data.tolist()}: {got!r}, main's dispatch gives {want!r}")
            from pandas.api.types import is_dict_like

            if any(is_dict_like(h) for h in handed):  # pandas' mapping branch, on every pandas version
                out.append(f"{name}: pandas was handed an object it reads as a mapping")
            if E.udf_for(f).fallbacks < 1 and not isinstance(got, tuple):
                out.append(f"{name}: no fallback (vacuous)")
    if ran < 2 * 2 ** len(MAPPING_ATTRS):
        out.append(f"only {ran} dispatch rows ran (vacuous)")
    return out


def test_e3v_wrapper_oracle_dispatch_equals_main(engine_env, import_source, monkeypatch, allow_fallback):
    assert _dispatch_problems(import_source, monkeypatch) == []


def test_control_e3v_wrapper_oracle_direct_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "wrapper_oracle_direct")
    probs = _dispatch_problems(import_source, monkeypatch)
    assert any("reads as a mapping" in p for p in probs), probs


# ----------------------------------------------------- OQ2 (b): only the missing value the kernel was GIVEN
OQ2_KERNELS = '''
def ret_in(s: str) -> str:
    return s


def ret_none(s: str) -> str:
    return None


def none_if_b(s: str) -> str:
    if s == "b":
        return None
    return s


def bare(x: float) -> float:
    return


def fall(x: float) -> float:
    if x > 100.0:
        return x


def ret_x(x: float) -> float:
    return x


def row_in(row) -> str:
    return row["s"]


def row_none(row) -> str:
    s = row["s"]
    return None
'''
NA = None
# (kernel, input, did the first refused row return the very object it was given?) -- the expected outcome is
# "fallback" iff it did. A pandas `str` column hands its missing value as `nan` (a kernel returning None there
# PRODUCED it); polars hands None (`return None` then returns the None it was given): {"pandas": ..., "polars": ...}
OQ2_CASES = [
    ("ret_in", ["a", NA, "b"], True), ("ret_none", ["a", "b"], False),
    ("ret_none", [NA, "a"], {"pandas": False, "polars": True}),
    ("none_if_b", ["b", "a"], False), ("none_if_b", ["a", NA], True), ("none_if_b", ["a", "b", NA], False),
    ("bare", [1.0, 2.0], False), ("fall", [1.0], False), ("bare", [float("nan"), 1.0], False),
    ("fall", [float("nan")], False),
]
OQ2_ENTRIES = ["Series.map", "udf.series", "udf.polars", "engine.apply.rows"]


def _oq2_call(entry, mod, kname, vals):
    is_str = isinstance(next((v for v in vals if v is not None), ""), str)
    if entry == "engine.apply.rows":
        if not is_str:
            return None
        f = {"ret_in": mod.row_in, "ret_none": mod.row_none}.get(kname)
        if f is None:
            return None
        df = pd.DataFrame({"s": pd.Series(vals, dtype="str")})
        return (lambda: engine_apply_rows(df, f, engine=wasm)), (lambda: df.apply(f, axis=1)), f
    f = getattr(mod, kname)
    if entry == "udf.polars":
        s = pl.Series("x", vals, dtype=pl.String if is_str else pl.Float64)
        u = wasm(f, skip_nulls=False)
        rd = pl.String if is_str else pl.Float64
        return (lambda: u(s)), (lambda: s.map_elements(f, skip_nulls=False, return_dtype=rd)), u
    s = pd.Series(vals, dtype="str" if is_str else "float64")
    if entry == "Series.map":
        return (lambda: engine_map(s, f, engine=wasm)), (lambda: s.map(f)), f
    return (lambda: wasm(f)(s)), (lambda: s.map(f)), f


def _oq2_problems(import_source) -> list[str]:
    mod = import_source(OQ2_KERNELS, "oq2")
    out, ran = [], 0
    for entry in OQ2_ENTRIES:
        for kname, vals, missing in OQ2_CASES:
            made = _oq2_call(entry, mod, kname, vals)
            if made is None:
                continue
            call, py, f = made
            ran += 1
            rid = f"{entry} {kname}{vals}"
            u = f if isinstance(f, E.WasmUdf) else E.udf_for(f)
            f0 = u.fallbacks
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", WasmEngineFallbackWarning)
                    got = call()
                outcome = "fallback" if u.fallbacks > f0 else "compiled"
            except BaseException as e:  # noqa: BLE001
                outcome = f"raises {getattr(e, 'reason', type(e).__name__)}"
            if isinstance(missing, dict):
                missing = missing["polars" if entry == "udf.polars" else "pandas"]
            want = "fallback" if missing else "raises output-unrepresentable"
            if outcome != want:
                out.append(f"{rid}: {outcome}, want {want}")
            elif outcome == "fallback" and not _same_value(got, py()):
                out.append(f"{rid}: the fallback is not CPython's result: {got!r}")
    if ran < 30:
        out.append(f"only {ran} OQ2 rows ran (vacuous)")
    return out


def test_e3v_oq2_only_the_given_missing_value_falls_back(engine_env, import_source, allow_fallback):
    assert _oq2_problems(import_source) == []


@pytest.mark.parametrize("fault,word", [("missing_provenance_ignored", "fallback, want raises"),
                                        ("provenance_input_only", "fallback, want raises"),
                                        ("missing_returned_not_routed", "want fallback")])
def test_control_e3v_oq2_provenance_is_red(fault, word, engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    probs = _oq2_problems(import_source)
    assert any(word in p for p in probs), probs


# ---------------------------------------------------------------- the process lifecycle: fork and spawn
FORK_KERNEL = "def fk(x: float) -> float:\n    a = [x]\n    return a[0] + 1.0\n"


# sweep18b A44: the spawn child imports its target's module on the parent's sys.path, where (in the pip gate's FULL
# run) tests/assurance's conftest comes first; this module's top-level `from conftest import gate_import` then fails
# in the child. The target lives in a module that imports no conftest.
from _e3v_child import child_calls as _child_calls  # noqa: E402


def _imports_beside_a_foreign_conftest(module: str, tmp_path) -> str:
    """Import `module` in a fresh interpreter whose sys.path is this one's with a FOREIGN `conftest` (one without
    `gate_import`, like tests/assurance's) first: "" when it imports, else the error's last line."""
    foreign = tmp_path / "foreign_conftest"
    foreign.mkdir(exist_ok=True)
    (foreign / "conftest.py").write_text("# a conftest without gate_import\n", encoding="utf-8")
    code = "import sys, importlib, json; sys.path[:] = json.loads(sys.argv[1]); importlib.import_module(sys.argv[2])"
    r = subprocess.run([sys.executable, "-c", code, json.dumps([str(foreign), *sys.path]), module],
                       capture_output=True, text=True, timeout=300)
    return "" if r.returncode == 0 else (r.stderr.strip().splitlines() or ["rc %d" % r.returncode])[-1]


def test_e3v_spawn_target_imports_beside_a_foreign_conftest(tmp_path):
    """The spawn target's module imports whichever `conftest` the inherited sys.path finds first."""
    assert _imports_beside_a_foreign_conftest(_child_calls.__module__, tmp_path) == ""


def test_control_e3v_a_spawn_target_beside_a_conftest_import_is_red(tmp_path):
    """Control: the pre-A44 location (this test module, `from conftest import gate_import` at the top) fails exactly
    as the gate's spawn child did."""
    err = _imports_beside_a_foreign_conftest(__name__, tmp_path)
    assert "cannot import name 'gate_import' from 'conftest'" in err, err


def _lifecycle_problems(import_source, tmp_path, ctx_name) -> list[str]:
    if not hasattr(os, "register_at_fork") and ctx_name == "fork":  # pragma: no cover
        pytest.skip("no fork here")
    path = tmp_path / "e3v_fork_kernel.py"
    path.write_text(FORK_KERNEL, encoding="utf-8")
    mod = import_source(FORK_KERNEL, "e3v_fork_kernel_parent")
    PD.fallback_report(reset=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        engine_map(pd.Series([1.0]), mod.fk, engine=wasm)
    out = []
    if sum(r["calls"] for r in PD.fallback_report()) != 1:
        return ["the parent's fallback was not reported (vacuous)"]
    ctx = mp.get_context(ctx_name)
    q = ctx.Queue()
    p = ctx.Process(target=_child_calls, args=(q, str(path), True, mod.fk if ctx_name == "fork" else None))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        p.start()
    p.join(120)
    got = q.get(timeout=10) if p.exitcode == 0 else ("child failed", p.exitcode)
    if got != (0, 2):
        out.append(f"{ctx_name}: child report before / after its own two calls: {got}, want (0, 2)")
    if ctx_name != "fork":
        return out
    # liveness: other threads hold the report lock and a UDF's lock across the fork
    u = E.udf_for(mod.fk)
    held, release = threading.Event(), threading.Event()

    def holder():
        with E._REPORT_LOCK, u._lock, E._REFUSED_LOCK:
            held.set()
            release.wait(30)

    t = threading.Thread(target=holder)
    t.start()
    held.wait(10)
    q = ctx.Queue()
    p = ctx.Process(target=_child_calls, args=(q, str(path), True, mod.fk))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        p.start()
    p.join(30)
    hung = p.is_alive()
    if hung:
        p.kill()
        p.join()
    release.set()
    t.join()
    if hung:
        out.append("fork: the child HUNG on a lock another parent thread held at the fork")
    return out


@pytest.mark.parametrize("ctx_name", ["fork", "spawn"])
def test_e3v_fallback_report_is_per_process(ctx_name, engine_env, import_source, tmp_path, allow_fallback):
    assert _lifecycle_problems(import_source, tmp_path, ctx_name) == []


def test_control_e3v_fork_state_inherited_is_red(engine_env, import_source, tmp_path, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "fork_state_inherited")
    probs = _lifecycle_problems(import_source, tmp_path, "fork")
    assert any("want (0, 2)" in p for p in probs) and any("HUNG" in p for p in probs), probs


# ------------------------------------------------------ the compiler's discovery: an earlier PATH entry
def _path_problems(monkeypatch, tmp_path) -> list[str]:
    import pythscribe.build as BLD

    if not POSIX:  # pragma: no cover
        pytest.skip("POSIX PATH layout")
    real = os.environ["PYTHSCRIBE_PYTHS"]
    a, b, empty = tmp_path / "a", tmp_path / "b", tmp_path / "nothing"
    for d in (a, b, empty):
        d.mkdir()
    shutil.copy2(real, b / "pyths")
    monkeypatch.delenv("PYTHSCRIBE_PYTHS")
    monkeypatch.setenv("PATH", f"{a}{os.pathsep}{b}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(BLD, "_BUNDLED_DIR", empty)  # no bundled binary, no dev build: PATH decides
    monkeypatch.setattr(BLD, "_REPO_ROOT", empty)
    monkeypatch.setattr(E, "_DISCOVERY", [None])
    out = []
    first = E._compiler_identity()[0]
    if first != b / "pyths":
        return [f"the PATH compiler was not found first (vacuous): {first}"]
    shutil.copy2(real, a / "pyths")
    now = E._compiler_identity()[0]
    if now != BLD.find_pyths():
        out.append(f"a compiler installed earlier on the unchanged PATH is not used: {now}, find_pyths {BLD.find_pyths()}")
    (a / "pyths").unlink()
    if E._compiler_identity()[0] != b / "pyths":
        out.append("the removed earlier compiler is still used")
    return out


def test_e3v_an_earlier_path_compiler_is_found(engine_env, monkeypatch, tmp_path):
    assert _path_problems(monkeypatch, tmp_path) == []


def test_control_e3v_compiler_memo_stale_is_red(engine_env, monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "compiler_memo_stale")
    assert any("not used" in p for p in _path_problems(monkeypatch, tmp_path))


# ------------------------------------------------- what the engine compiles: the object that is called
BIND_KERNELS = '''
from pythscribe import wasm


@wasm
def dk(x: float) -> float:
    return x * 2.0 + 1.0


def plus1(x: float) -> float:
    return x + 1.0


def alt(x: float) -> float:
    return x * 3.0 - 1.0


def plain(x: float) -> float:
    return x - 5.0


@wasm
def dr(row) -> float:
    return row["a"] * 2.0


def plain_row(row) -> float:
    a = []
    a.append(row["a"])
    return a[0] - 5.0
'''


def _binding_problems(import_source) -> list[str]:
    mod = import_source(BIND_KERNELS, "bindk")
    s = pd.Series(FLOATS)
    df = pd.DataFrame({"a": FLOATS})
    out = []

    def run(f):
        u = E.udf_for(f)
        f0, c0 = u.fallbacks, u.batch_crossings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", WasmEngineFallbackWarning)
            v = engine_map(s, f, engine=wasm)
        return v, u.fallbacks - f0, u.batch_crossings - c0, u.last_fallback_reason

    # a `@wasm` kernel: compiled from its kernel text while the raw function runs the code it was located from
    v, fell, crossed, _ = run(mod.dk)
    if crossed < 1 or fell:
        return [f"the @wasm kernel was not admitted (vacuous): fell {fell}"]
    mod.dk.__wrapped__.__code__ = mod.alt.__code__
    v, fell, crossed, why = run(mod.dk)
    if crossed or why != "source-stale":
        out.append(f"@wasm kernel whose raw function was re-coded: {v.tolist()} (fell {fell}, crossed {crossed}, "
                   f"reason {why}), want the source-stale refusal")

    # an object that is not a function but exposes one's code: the call runs the object, never the borrowed code
    class Impostor:
        __code__ = mod.plus1.__code__
        __globals__ = mod.plus1.__globals__
        __name__ = "plus1"
        __annotations__ = dict(mod.plus1.__annotations__)

        def __call__(self, x):
            return -1.0

    imp = Impostor()
    v, fell, crossed, why = run(imp)
    if not _same_value(v, s.map(imp)):
        out.append(f"an object borrowing `plus1`'s code: {v.tolist()}, CPython {s.map(imp).tolist()} (crossed "
                   f"{crossed})")

    # a `__pythscribe__` attribute set on a plain function is not a binding: the function's OWN text is compiled
    mod = import_source(BIND_KERNELS, "bindk")  # (a binding whose raw function still runs its own code)
    g = mod.plain
    g.__pythscribe__ = mod.dk.__pythscribe__
    v, fell, crossed, why = run(g)
    if not _same_value(v, s.map(g)):
        out.append(f"a plain function carrying another kernel's binding: {v.tolist()}, CPython {s.map(g).tolist()}")
    # ... and the row wrapper's CPython oracle runs that function, not the binding's
    h = mod.plain_row
    h.__pythscribe__ = mod.dr.__pythscribe__
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", WasmEngineFallbackWarning)
        got = E.udf_for(h)(df)
    if not _same_value(got, df.apply(h, axis=1)):
        out.append(f"the row oracle of a function carrying another kernel's binding: {got.tolist()}, CPython "
                   f"{df.apply(h, axis=1).tolist()}")
    return out


def test_e3v_the_fallback_record_is_the_batch_record():
    """A fallen-back call's record (`_record_fallback`) is field for field what `_record` writes for
    `BatchStats(fallbacks=n, fallback_reason=reason)`, over a UDF that last ran a compiled batch."""
    from pythscribe.data._batch import BatchStats

    out = []
    for n, reason in ((1, "kernel-not-compilable"), (2, "output-unrepresentable"), (1, None)):
        a, b = E.WasmUdf(None), E.WasmUdf(None)
        for u in (a, b):
            u.fallbacks, u.batch_crossings, u.batch_rows = 3, 4, 50
            u.last_batch_meta, u.last_row_stats = [(9, 1)], [{"r": 1}]
            u.last_timing = {"write_ns": 5, "invoke_ns": 6, "read_ns": 7, "crossings": 2, "fallbacks": 0, "x": 1}
        E._record_fallback(a, n, reason)
        E._record(b, BatchStats(fallbacks=n, fallback_reason=reason))
        keys = ("fallbacks", "last_fallback_reason", "batch_crossings", "batch_rows", "last_batch_meta",
                "last_row_stats", "last_timing")
        if [getattr(a, k) for k in keys] != [getattr(b, k) for k in keys]:
            out.append((n, reason, [(k, getattr(a, k), getattr(b, k)) for k in keys if getattr(a, k) != getattr(b, k)]))
    assert out == []


def test_e3v_the_engine_compiles_the_called_function(engine_env, import_source, allow_fallback):
    assert _binding_problems(import_source) == []


def test_control_e3v_validity_token_ignored_binding_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "validity_token_ignored")
    probs = _binding_problems(import_source)
    assert any("re-coded" in p for p in probs), probs
