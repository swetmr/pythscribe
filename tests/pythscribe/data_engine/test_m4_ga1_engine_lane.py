"""#493a A-M3b G-A1 on the ENGINE lane (`WasmUdf._shadow_gate`): a module-level rebinding of a name the WASM lowering
fixes (`def abs`) is honoured by CPython at call time but invisible to the engine module, which is compiled from the
function's own source. Before the gate, `s.map(wasm(f))` / `df.apply(g, axis=1, engine=wasm)` returned `[1.5, 2.0]`
where CPython returns `[99.0, 99.0]` -- a SILENT wrong value. The gate makes the shadow a COMPILE refusal
(`kernel-not-compilable`) at the engine's two module producers (`kernel` / `kernel_k2`), so the existing policy
decides: by default (E3, plan §9) the CPython oracle runs with a `WasmEngineFallbackWarning`; under
`fallback="raise"` the call raises `WasmEngineRefusal`.

SPOTs through the SHIPPED path (the release `pyths`, wasmtime, pandas / polars) on every engine entry: K1
`Series.map` (the pandas engine protocol and the wrapper), K2 `DataFrame.apply(axis=1)` (both), `udf.scalar`, polars
`map_batches`, the K2 AOT artifact; a shadow bound AFTER the first compiled call; the no-false-shadow control
(ordinary kernels still run compiled: crossings counted); and the paired RED mutant (the authority answers None ->
the silent wrong value is back). The PICKLE arm (review r3 S1): `pickle.dumps` / `copy.deepcopy` of a shadowed UDF is
refused in both fallback modes (the pickle carries the source only), a clean UDF still round-trips compiled, and the
`pickle_shadow_ungated` mutant brings the silent round-trip value back. (Every pickle blob here is this test's own
object: pickle is a trusted-source format.)
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import warnings

import pytest

from conftest import gate_import, import_module_from
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (+ the child env)

pd = gate_import("pandas")

from m3_common import engine_apply_rows, engine_map, REPO, engine_child_env, engine_env  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.decorators import WasmEngineFallbackWarning, WasmEngineRefusal  # noqa: E402

REASON = "kernel-not-compilable"
WANT_SHADOW = [99.0, 99.0]  # CPython: the module's `abs`
WANT_CLEAN = [1.5, 2.0]  # CPython: the builtin `abs`
DATA = [-1.5, 2.0]

KERNELS = '''

def f(x: float) -> float:
    return abs(x)


def g(row) -> float:
    return abs(row["a"])


@wasm
def fd(x: float) -> float:
    return abs(x)
'''
HEAD = "from pythscribe import wasm\n"
SHADOW = HEAD + "\n\ndef abs(x):\n    return 99.0\n" + KERNELS
CLEAN = HEAD + KERNELS


def _module(tmp_path, src, stem):
    p = tmp_path / f"{stem}.py"
    p.write_text(src, encoding="utf-8")
    return import_module_from(p, f"ga1eng_{stem}")


def _s():
    return pd.Series(DATA)


def _df():
    return pd.DataFrame({"a": DATA})


def _refused(call, *, attrs=True):
    with pytest.raises(WasmEngineRefusal) as ei:
        call()
    e = ei.value
    if attrs:  # (polars re-raises a UDF's exception as a new instance of its class: the text survives, not the attrs)
        assert e.reason == REASON, (e.reason, str(e))
    assert "binding-check" in str(e) and "rebinds `abs`" in str(e), str(e)
    return e


def _fell_back(call):
    with pytest.warns(WasmEngineFallbackWarning, match="rebinds `abs`"):
        return call()


def _entries(m):
    """(entry id, strict call (`fallback="raise"`), default call (E3: the CPython fallback), the udf whose counters
    the strict call moves)."""
    from pythscribe.data import engine as E

    st = wasm(fallback="raise")
    return [
        ("K1 Series.map engine=wasm", lambda: engine_map(_s(), m.f, engine=st),
         lambda: engine_map(_s(), m.f, engine=wasm), lambda: E.udf_for(m.f, fallback="raise")),
        ("K1 wasm(f)(s)", lambda: wasm(m.f, fallback="raise")(_s()),
         lambda: wasm(m.f)(_s()), lambda: E.udf_for(m.f, fallback="raise")),
        ("K1 @wasm wasm(fd)(s)", lambda: wasm(m.fd, fallback="raise")(_s()),
         lambda: wasm(m.fd)(_s()), lambda: E.udf_for(m.fd, fallback="raise")),
        ("K2 DataFrame.apply engine=wasm", lambda: engine_apply_rows(_df(), m.g, engine=st),
         lambda: engine_apply_rows(_df(), m.g, engine=wasm), lambda: E.udf_for(m.g, fallback="raise")),
        ("K2 wasm(g)(df)", lambda: wasm(m.g, fallback="raise")(_df()),
         lambda: wasm(m.g)(_df()), lambda: E.udf_for(m.g, fallback="raise")),
    ]


ENTRY_IDS = ["k1_map", "k1_wrapper", "k1_decorated", "k2_apply", "k2_wrapper"]


# ------------------------------------------------------------------------------------- the SPOTs, every entry
@pytest.mark.parametrize("i", range(len(ENTRY_IDS)), ids=ENTRY_IDS)
def test_a_module_shadow_is_a_compile_refusal_on_every_engine_entry(engine_env, allow_fallback, tmp_path, i):
    m = _module(tmp_path, SHADOW, f"shadow_{ENTRY_IDS[i]}")
    name, default, fallback, udf = _entries(m)[i]
    oracle = (_df().apply(m.g, axis=1) if name.startswith("K2") else _s().map(m.f)).tolist()
    assert oracle == WANT_SHADOW
    _refused(default)  # strict (`fallback="raise"`): loud, never the shadow-blind value
    u = udf()
    # nothing ran compiled. (#634: the binding inventory is the compiler's, answered by the unit's first compile --
    # one compiler spawn per kernel, no separate query -- so a cold cache builds the module once; it never runs.)
    assert u.batch_crossings == 0 and u.compiles <= 1, name
    got = _fell_back(fallback)
    assert got.tolist() == WANT_SHADOW, (name, got.tolist())


def test_udf_scalar_shadow(engine_env, allow_fallback, tmp_path):
    m = _module(tmp_path, SHADOW, "shadow_scalar")
    assert m.f(-1.5) == 99.0
    _refused(lambda: wasm(m.f, fallback="raise")(-1.5))
    assert _fell_back(lambda: wasm(m.f)(-1.5)) == 99.0


def test_polars_map_batches_shadow(engine_env, allow_fallback, tmp_path):
    pl = gate_import("polars")
    m = _module(tmp_path, SHADOW, "shadow_polars")
    s = pl.Series("x", DATA)
    assert s.map_elements(m.f, return_dtype=pl.Float64).to_list() == WANT_SHADOW
    _refused(lambda: wasm(m.f, fallback="raise")(pl.Series("x", DATA)))
    _refused(lambda: pl.DataFrame({"x": DATA}).select(pl.col("x").map_batches(wasm(m.f, fallback="raise"),
                                                                              return_dtype=pl.Float64)),
             attrs=False)
    got = _fell_back(lambda: wasm(m.f)(s))
    assert got.to_list() == WANT_SHADOW
    clean = _module(tmp_path, CLEAN, "clean_polars")
    u = wasm(clean.f)
    assert u(pl.Series("x", DATA)).to_list() == WANT_CLEAN and u.batch_crossings >= 1  # the control runs compiled


# ------------------------------------------------------------------- a shadow bound AFTER the first compiled call
def test_a_late_bound_shadow_is_seen_by_the_next_call(engine_env, allow_fallback, tmp_path):
    m = _module(tmp_path, CLEAN, "late")
    u, ufb = wasm(m.f, fallback="raise"), wasm(m.f)
    r = wasm(m.g, fallback="raise")
    assert u(_s()).tolist() == WANT_CLEAN and u.batch_crossings == 1  # compiled
    assert r(_df()).tolist() == WANT_CLEAN and r.batch_crossings == 1
    m.abs = lambda x: 99.0  # the module rebinds `abs` after decoration and after a compiled call
    assert _s().map(m.f).tolist() == WANT_SHADOW  # CPython honours it at call time
    _refused(lambda: u(_s()))
    _refused(lambda: r(_df()))
    _refused(lambda: engine_map(_s(), m.f, engine=wasm(fallback="raise")))
    assert _fell_back(lambda: ufb(_s())).tolist() == WANT_SHADOW
    assert u.batch_crossings == 1 and r.batch_crossings == 1  # the cached module never ran under the shadow
    del m.abs  # back to the builtin: the next call runs compiled again
    assert u(_s()).tolist() == WANT_CLEAN and u.batch_crossings == 2
    assert r(_df()).tolist() == WANT_CLEAN and r.batch_crossings == 2


# --------------------------------------------------------------------------- the no-false-shadow control (liveness)
CONTROL = '''
import math

from pythscribe import wasm


def h(x: float) -> float:
    return abs(x) + (1.0 if math.isnan(x) else 0.0) + x * 2.0


def hr(row) -> float:
    return abs(row["a"]) + (1.0 if math.isnan(row["a"]) else 0.0)
'''


def test_ordinary_kernels_still_run_compiled(engine_env, tmp_path):
    m = _module(tmp_path, CONTROL, "control")
    u = wasm(m.h)
    with warnings.catch_warnings():
        warnings.simplefilter("error", WasmEngineFallbackWarning)
        got = engine_map(_s(), m.h, engine=wasm)
        got_w = u(_s())
        rows = engine_apply_rows(_df(), m.hr, engine=wasm)
    assert got.tolist() == _s().map(m.h).tolist() == got_w.tolist()
    assert rows.tolist() == _df().apply(m.hr, axis=1).tolist()
    from pythscribe.data import engine as E

    for k in (u, E.udf_for(m.hr)):
        assert k.batch_crossings >= 1 and k.fallbacks == 0 and k._shadow_state is not None
        assert k._shadow_state[1] is None  # the gate ran and found nothing


# ------------------------------------------------------------------------------------ the paired RED mutant
def test_red_mutant_the_authority_answering_none_brings_back_the_silent_value(engine_env, tmp_path, monkeypatch):
    """The control proves the gate is load-bearing: with `module_shadow_problem` answering None (the engine lane
    unguarded, as before the fix) the engine returns the shadow-blind `[1.5, 2.0]` where CPython returns
    `[99.0, 99.0]`."""
    import pythscribe.decorators as dec

    monkeypatch.setattr(dec, "module_shadow_problem", lambda *a, **k: None)
    m = _module(tmp_path, SHADOW, "mutant")
    assert _s().map(wasm(m.f)).tolist() == WANT_CLEAN != _s().map(m.f).tolist()
    assert engine_apply_rows(_df(), m.g, engine=wasm).tolist() == WANT_CLEAN != _df().apply(m.g, axis=1).tolist()


# ---------------------------------------------------------------------------------- the K2 AOT engine artifact
AOT = textwrap.dedent('''
    from pythscribe import wasm


    def abs(x):
        return 99.0


    @wasm(signature={"row": {"a": "float64"}})
    def ga(row) -> float:
        return abs(row["a"])
''')

AOT_PROBE = textwrap.dedent('''
    import json, sys, warnings
    sys.path.insert(0, ".")
    import pandas as pd
    from pythscribe import wasm
    from pythscribe.data import engine as E
    from pythscribe.decorators import WasmEngineFallbackWarning, WasmEngineRefusal
    import aotshadow as m
    out = {"artifact": m.ga.__pythscribe__.engine_artifact is not None}
    df = pd.DataFrame({"a": [-1.5, 2.0]})
    out["oracle"] = df.apply(m.ga, axis=1).tolist()
    try:
        out["default"] = df.apply(m.ga, axis=1, engine=wasm(fallback="raise")).tolist()
    except WasmEngineRefusal as e:
        out["default"] = ["refused", e.reason, "binding-check" in str(e)]
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        out["fallback"] = df.apply(m.ga, axis=1, engine=wasm).tolist()
    out["warned"] = any(issubclass(x.category, WasmEngineFallbackWarning) for x in w)
    u = E.udf_for(m.ga, fallback="raise")
    out["compiles"], out["crossings"] = u.compiles, u.batch_crossings
    print("RESULT " + json.dumps(out))
''')


def _env(cache):
    return engine_child_env(cache)  # r3 B4/S1: THE engine child env


def test_the_k2_aot_artifact_is_gated_too(engine_env, tmp_path, allow_fallback):
    # (E3 r3 B4: the child's default-mode fallback on the gated artifact IS a subject here -- `out["fallback"]`; the
    # cross-process guard now sees it)
    (tmp_path / "aotshadow.py").write_text(AOT, encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "pythscribe.build", "aotshadow.py"], capture_output=True, text=True,
                          cwd=str(tmp_path), env=_env(new_jit_cache("build")), timeout=900)
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "__pythscribe__" / "ga.engine" / "ga.engine.wasm").is_file()  # the bytes exist (liveness)
    run = subprocess.run([sys.executable, "-c", AOT_PROBE], capture_output=True, text=True, cwd=str(tmp_path),
                         env=_env(new_jit_cache("run")), timeout=900)
    line = next((ln for ln in run.stdout.splitlines() if ln.startswith("RESULT ")), None)
    assert line, (run.stdout, run.stderr)
    out = json.loads(line[7:])
    assert out["artifact"] is True, out  # the AOT artifact is resolved: the gate, not a missing artifact, refuses
    assert out["oracle"] == WANT_SHADOW, out
    assert out["default"] == ["refused", REASON, True], out
    assert out["fallback"] == WANT_SHADOW and out["warned"], out
    assert out["compiles"] == 0 and out["crossings"] == 0, out  # the shadow-blind artifact never ran


# ------------------------------------------------------------------------- the PICKLE arm (review r3 S1)
# A `WasmUdf` pickles its SOURCE only (the pickle contract, user decision 2026-10-19): module bindings do not travel,
# and `_rebuild_udf` execs the def in a fresh `{math}` namespace. A shadow of a lowered name would therefore be
# dropped silently -- the rebuilt kernel AND its rebuilt oracle compute the builtin -- so `__reduce__` runs the G-A1
# gate first and refuses to pickle a shadowed kernel, in BOTH fallback modes (`fallback="python"` cannot help: the
# rebuilt oracle would not see the binding either).
@pytest.mark.parametrize("fallback", ["default", "python"])
def test_pickling_a_shadowed_udf_is_refused(engine_env, tmp_path, fallback):
    import copy
    import pickle

    m = _module(tmp_path, SHADOW, f"pickle_shadow_{fallback}")
    kw = {} if fallback == "default" else {"fallback": "python"}
    for fn in (m.f, m.fd, m.g):
        u = wasm(fn, **kw)
        for dump in (pickle.dumps, copy.deepcopy):
            with pytest.raises(WasmEngineRefusal) as ei:
                dump(u)
            e = ei.value
            assert e.reason == REASON, (e.reason, str(e))
            assert "binding-check" in str(e) and "rebinds `abs`" in str(e) and "pickle" in str(e), str(e)
        assert u.compiles == 0 and u.batch_crossings == 0  # the refusal compiled and ran nothing


def test_a_clean_udf_still_pickles_and_round_trips_compiled(engine_env, tmp_path):
    import pickle

    m = _module(tmp_path, CLEAN, "pickle_clean")
    u = wasm(m.f)
    assert u(_s()).tolist() == WANT_CLEAN and u.batch_crossings == 1  # compiled here; the bytes travel
    u2 = pickle.loads(pickle.dumps(u))
    assert type(u2).__name__ == "WasmUdf" and u2 is not u
    with warnings.catch_warnings():
        warnings.simplefilter("error", WasmEngineFallbackWarning)
        got = u2(_s()).tolist()
    assert got == _s().map(m.f).tolist() == WANT_CLEAN
    assert u2.batch_crossings == 1 and u2.fallbacks == 0  # the round-tripped UDF ran COMPILED, not the oracle
    r2 = pickle.loads(pickle.dumps(wasm(m.g)))
    assert r2(_df()).tolist() == _df().apply(m.g, axis=1).tolist() == WANT_CLEAN and r2.batch_crossings == 1


def test_red_mutant_an_ungated_pickle_drops_the_shadow_silently(engine_env, tmp_path, monkeypatch):
    """The paired control: with the gate removed from `__reduce__` (`pickle_shadow_ungated`, the pre-fix pickle) a
    shadowed UDF pickles, and the round-tripped kernel returns the shadow-blind `[1.5, 2.0]` where CPython on the
    origin module returns `[99.0, 99.0]` -- the silent wrong value the gate closes."""
    import pickle

    m = _module(tmp_path, SHADOW, "pickle_mutant")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "pickle_shadow_ungated")
    blob = pickle.dumps(wasm(m.f))
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT")
    u2 = pickle.loads(blob)
    got = u2(_s()).tolist()
    assert got == WANT_CLEAN != _s().map(m.f).tolist() == WANT_SHADOW, got
    assert u2.batch_crossings == 1  # it ran compiled: nothing downstream of the pickle can see the shadow
    assert _s().map(u2.python_fn).tolist() == WANT_CLEAN  # nor can the rebuilt oracle
