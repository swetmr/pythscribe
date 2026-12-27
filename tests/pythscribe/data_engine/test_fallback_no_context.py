"""nanprop r10 (RCA_nanprop.md R10 M10-2; the root of Codex r9 B2): when `engine=wasm` falls back to CPython (E3), an
exception the user's function raises is exactly CPython's: no `__context__`. Until r10 every fallback site ran the
CPython oracle INSIDE the exception handler that caught the compile refusal (`except BaseException` in
`WasmUdf._scalar`, `except _FallBack` in `map_series` / `map_polars` / `apply_rows`), so the refusal (and the
`_FallBack` marker) was chained onto the user's exception; the shared judge observed only `repr(e.args)` until r10 and
could not see it. The same class as the `@wasm` decorator's repr fallback (`tests/pythscribe/
test_fallback_exception_context.py`).

SPOTs through the shipped path (the release `pyths`): every fallback entry x a kernel refused for a UCD `str` method
(`str(x).upper()`, E3's own refusal) that RAISES for one input, judged by THE shared exact judge against CPython's
own call of the same entry (`observe_call`: type, message, args by bits, cause / context recursively). The paired
negative control: each site's r9 shape (the oracle inside the handler, the shipped source with the fix undone) is RED
on `context`."""
from __future__ import annotations

import inspect
import re
import sys
import textwrap
import warnings

import pytest

from conftest import REPO, gate_import

pd = gate_import("pandas")

from m3_common import engine_apply_rows, engine_map, engine_env  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402

sys.path.insert(0, str(REPO / "tests"))
import sweep_judge as J  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)

KERNELS = '''
def bad(x: int) -> int:
    if x == 3:
        raise ValueError('s', 1.5)
    return len(str(x).upper())


def bad_row(row) -> int:
    if row["a"] == 3:
        raise ValueError('s', 1.5)
    return len(str(row["a"]).upper())
'''


def _entries(m):
    """(entry id, the engine call, CPython's call of the same entry)."""
    s = lambda: pd.Series([3])  # noqa: E731
    df = lambda: pd.DataFrame({"a": [3]})  # noqa: E731
    rows = [
        ("udf.scalar", lambda: wasm(m.bad)(3), lambda: m.bad(3)),
        ("Series.map engine=wasm", lambda: engine_map(s(), m.bad, engine=wasm), lambda: s().map(m.bad)),
        ("wasm(f)(s)", lambda: wasm(m.bad)(s()), lambda: s().map(m.bad)),
        ("DataFrame.apply axis=1 engine=wasm", lambda: engine_apply_rows(df(), m.bad_row, engine=wasm),
         lambda: df().apply(m.bad_row, axis=1)),
        ("wasm(g)(df)", lambda: wasm(m.bad_row)(df()), lambda: df().apply(m.bad_row, axis=1)),
    ]
    try:
        import polars as pl
    except ImportError:  # pragma: no cover - polars is a REQUIRED oracle under PYTHSCRIBE_REQUIRE_ORACLE
        return rows
    ps = lambda: pl.Series("a", [3])  # noqa: E731
    rows.append(("wasm(f)(pl.Series)", lambda: wasm(m.bad)(ps()),
                 lambda: ps().map_elements(m.bad, return_dtype=pl.Int64)))
    return rows


IDS = ["udf_scalar", "series_map", "wrapper_series", "apply_rows", "wrapper_frame", "wrapper_polars"]


def _obs(call) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return J.observe_call(call)


@pytest.mark.parametrize("i", range(len(IDS)), ids=IDS)
def test_a_fallback_raises_the_users_exception_with_no_context(engine_env, import_source, allow_fallback, i):
    m = import_source(KERNELS, "np_fb_ctx")
    rows = _entries(m)
    if i >= len(rows):
        pytest.skip("polars is not installed")
    name, call, oracle = rows[i]
    want, got = _obs(oracle), _obs(call)
    assert want["kind"] == "raise" and want["type"] == "builtins.ValueError", (name, want)
    assert J.compare(want, got) == [], (name, got)
    u = E.udf_for(m.bad_row if "apply" in name or "(df)" in name else m.bad)
    assert u.fallbacks >= 1 and u.last_fallback_reason == "kernel-not-compilable", name  # it DID fall back


# ------------------------------------------------------------------ the paired negative control: r9's shapes
def _r9(fn_name: str, owner=None):
    """The shipped function with the fix undone (the oracle back inside the handler), compiled in the engine
    module's own namespace."""
    obj = getattr(owner, fn_name) if owner is not None else getattr(E, fn_name)
    src = textwrap.dedent(inspect.getsource(obj))
    if fn_name == "_scalar":  # (the compile step's handler: the fallback decided and run inside it)
        a = "            k = self.kernel(list(key), rec=rec)\n    except BaseException as e:\n"
        assert src.count(a) == 1
        src = src.replace(a, a + '        if offer_fallback(self, e, "udf.scalar", COMPILE):\n'
                                 '            return FALLBACK_ORACLE["udf.scalar"](self, data, args, kwargs)\n')
    else:
        # the handler at ANY depth (relprep3: `apply_rows` / `map_polars` ask the version gate before the `try`, so
        # their handler is nested one level): the code after it moves into the handler body
        hs = list(re.finditer(r"^( *)except _FallBack:\n\1    pass[^\n]*\n", src, re.M))
        assert len(hs) == 1, fn_name
        ind = hs[0].group(1)
        head, tail = src[:hs[0].start()], src[hs[0].end():]
        tail = "\n".join((ind + ln) if ln.strip() else ln for ln in tail.split("\n"))
        src = head + ind + "except _FallBack:\n" + tail
    ns = dict(E.__dict__)
    exec(src, ns)  # noqa: S102 -- the mutant under test
    return ns[fn_name]


R9_SITES = {"udf_scalar": ("_scalar", "WasmUdf"), "series_map": ("map_series", None),
            "wrapper_series": ("map_series", None), "apply_rows": ("apply_rows", None),
            "wrapper_frame": ("apply_rows", None), "wrapper_polars": ("map_polars", None)}


@pytest.mark.parametrize("i", range(len(IDS)), ids=IDS)
def test_control_the_oracle_inside_the_handler_chains_the_refusal(engine_env, import_source, allow_fallback,
                                                                   monkeypatch, i):
    fn_name, owner = R9_SITES[IDS[i]]
    assert hasattr(E.WasmUdf if owner else E, fn_name), fn_name
    m = import_source(KERNELS, "np_fb_ctx_r9")
    rows = _entries(m)
    if i >= len(rows):
        pytest.skip("polars is not installed")
    if owner:
        monkeypatch.setattr(E.WasmUdf, fn_name, _r9(fn_name, E.WasmUdf))
    else:
        monkeypatch.setattr(E, fn_name, _r9(fn_name))
    name, call, oracle = rows[i]
    want, got = _obs(oracle), _obs(call)
    assert "context" in J.compare(want, got), (name, got)


# ------------------------------------------------- a COMPILED kernel that raises: `udf.scalar`'s exception replay
RAISING = '''
import math


def lg(x: float) -> float:
    return math.log(x)
'''


def test_a_compiled_kernel_that_raises_replays_cpythons_exception_with_no_context(engine_env, import_source):
    """`udf.scalar` of a kernel that RAISES: the exception is CPython's own run of the function, replayed AFTER the
    engine's handler, so it carries no `__context__` (the user's function never runs while the engine's exception is
    being handled)."""
    m = import_source(RAISING, "np_replay_ctx")
    u = wasm(m.lg, fallback="raise")
    want, got = _obs(lambda: m.lg(0.0)), _obs(lambda: u(0.0))
    assert want["kind"] == "raise" and want["type"] == "builtins.ValueError", want
    assert J.compare(want, got) == [], got
    assert u(4.0) == m.lg(4.0) and E.udf_for(m.lg).fallbacks == 0  # it compiled: the replay, not a fallback


def test_control_the_replay_inside_the_handler_chains_the_kernels_exception(engine_env, import_source, monkeypatch):
    src = textwrap.dedent(inspect.getsource(E.WasmUdf._scalar))
    a = "        return k.server.call(k.scalar_export, None, list(allv)).value\n    except BaseException as e:\n"
    assert src.count(a) == 1
    src = src.replace(a, a + '        if getattr(e, "wasm_err_code", None) is not None:\n'
                             "            raise _replay_scalar(self, e, data, args) from None\n")
    ns = dict(E.__dict__)
    exec(src, ns)  # noqa: S102 -- the mutant under test: the replay back inside the handler
    monkeypatch.setattr(E.WasmUdf, "_scalar", ns["_scalar"])
    m = import_source(RAISING, "np_replay_ctx_mut")
    u = wasm(m.lg, fallback="raise")
    want, got = _obs(lambda: m.lg(0.0)), _obs(lambda: u(0.0))
    assert "context" in J.compare(want, got), got
