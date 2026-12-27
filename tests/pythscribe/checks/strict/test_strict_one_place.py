"""The Python body of a rule runs through ONE function of the package, `decorators.run_body`.

Two checks hold that. `run_body` refuses a run that no open call accounts for, and any answer under strict. The observer
of these checks looks at the interpreter's stack at every run of the body, and counts the runs that did not come through
`run_body`: a new door that calls the function directly is found however it is spelled."""
from __future__ import annotations

import pytest

import strict_harness as H
from strict_harness import observe, rows_of
from test_strict_witnesses import agrees, unchecked

from m3_common import engine_env  # noqa: F401 -- fixture


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    return tmp_path_factory.mktemp("place")


@pytest.fixture
def m(engine_env, folder):  # noqa: F811
    return H.load_rules(folder)


@pytest.fixture
def strict(engine_env, folder):  # noqa: F811
    return H.load_rules(folder, H.STRICT_RULES, build=True)


def routes(m) -> dict:
    """route -> (rule, call, the body runs it makes, its records' end): every way the package runs a body in this process."""
    import numpy as np
    import pandas as pd
    import polars as pl

    from pythscribe import wasm
    from pythscribe.data import flink

    f64, table = pd.Series([1.5, 2.5]), pd.DataFrame({"x": [1.5, 2.5]})
    objs = pd.Series(["a", None], dtype=object)
    struct = lambda **kw: pl.DataFrame(kw).to_struct("s")  # noqa: E731
    general = lambda f, **kw: flink.scalar_adapter(f, **kw)  # noqa: E731
    column = lambda f, **kw: flink.vectorized_adapter(f, **kw)  # noqa: E731
    return {
        # a decorated kernel
        "decorated, not compilable": (m.d_dec_rule, lambda f: f(1.5), 1, "fallback"),
        "decorated, an inexact argument": (m.twice, lambda f: f(2), 1, "fallback"),
        "decorated, run_python": (m.twice, lambda f: f.__pythscribe__.run_python(2.0), 1, "fallback"),
        # the oracle of each entry
        "Series.map": (m.dec_rule, lambda f: f64.map(f, engine=wasm), 2, "fallback"),
        "udf.series": (m.dec_rule, lambda f: wasm(f)(f64), 2, "fallback"),
        "udf.polars": (m.dec_rule, lambda f: wasm(f)(pl.Series([1.5, 2.5])), 2, "fallback"),
        "udf.polars.rows": (m.dec_row, lambda f: wasm(f)(struct(x=[1.5, 2.5])), 2, "fallback"),
        "engine.apply": (m.column_rule, lambda f: table.apply(f, axis=0, engine=wasm), 1, "fallback"),
        "engine.apply, raw": (m.first_two, lambda f: pd.DataFrame({"a": [1], "b": [2], "c": [3]}).apply(f, axis=1, raw=True, engine=wasm), 1, "fallback"),
        "engine.apply.rows, pandas' call": (m.dec_row, lambda f: table.apply(f, axis=1, engine=wasm), 2, "fallback"),
        "engine.apply.rows, the wrapper": (m.dec_row, lambda f: wasm(f)(table), 2, "fallback"),
        "udf.scalar": (m.dec_rule, lambda f: wasm(f)(1.5), 1, "fallback"),
        "udf.scalar, an inexact argument": (m.float_rule, lambda f: wasm(f)(np.float64(1.5)), 1, "fallback"),
        "udf.scalar, by keyword": (m.float_rule, lambda f: wasm(f)(x=1.5), 1, "fallback"),
        # runs that only learn something
        "the exception of a column's row": (m.int_rule, lambda f: pd.Series([3]).map(f, engine=wasm), 1, "raised"),
        "the exception of one value": (m.int_rule, lambda f: wasm(f)(3), 1, "raised"),
        "the exception of a table's row": (m.row_rule, lambda f: pd.DataFrame({"x": [3]}).apply(f, axis=1, engine=wasm), 1, "raised"),
        "the exception of a table's row, twice": (m.row_inverse, lambda f: pd.DataFrame({"x": [0.0]}).apply(f, axis=1, engine=wasm), 2, "raised"),
        "the exception of a struct's row": (m.row_rule, lambda f: wasm(f)(struct(x=[3])), 1, "raised"),
        "a missing value handed back, a column": (m.ident_s, lambda f: objs.map(f, engine=wasm), 3, "fallback"),
        "a missing value handed back, a table": (m.row_text, lambda f: pd.DataFrame({"s": objs}).apply(f, axis=1, engine=wasm), 3, "fallback"),
        "a missing value handed back, a struct": (m.row_text, lambda f: wasm(f, skip_nulls=False)(struct(s=["a", None])), None, None),
        # no rows
        "an empty column of categories": (m.dec_rule, lambda f: f64.astype("category")[:0].map(f, engine=wasm), 2, "fallback"),
        "the shape of an empty table": (m.dec_row, lambda f: wasm(f)(table[:0]), 1, "value"),
        # a worker's adapter (its counts stay in the worker: no record)
        "Flink, a row that is not compiled": (m.dec_rule, lambda f: general(f)(1.5), 1, None),
        "Flink, a row with NULL": (m.maybe_square, lambda f: outcome(lambda: general(f)(None)), 1, None),
        "Flink, the exception of a row": (m.int_rule, lambda f: outcome(lambda: general(f)(3)), 1, None),
        "Flink, a batch that is not compiled": (m.dec_rule, lambda f: column(f)(f64), 2, None),
        "Flink, the exception of a batch's row": (m.int_rule, lambda f: outcome(lambda: column(f)(pd.Series([3]))), 1, None),
        "Flink, a row with text": (m.ident_s, lambda f: general(f)("a"), 1, None),
        "Flink, a batch of text": (m.ident_s, lambda f: column(f)(objs[:1]), 1, None),
        "Flink, two columns": (m.add2, lambda f: column(f)(pd.Series([1]), pd.Series([2])), 1, None),
        "Flink, an empty batch": (m.dec_rule, lambda f: column(f)(f64[:0]), 0, None),
    }


def outcome(call):
    try:
        return call()
    except Exception as e:  # noqa: BLE001
        return type(e)


def walk(m) -> list[str]:
    wrong = []
    for name, (fn, call, body, end) in routes(m).items():
        s = observe(fn, lambda: call(fn))
        if s.outside or (body is not None and s.body != body) or (end and s.records[0]["ended"] != end):
            wrong.append(f"{name}: {s.outside} runs outside, {s.body} body runs, {rows_of(s.records)}, {s.out}")
    return wrong


def test_every_route_comes_through_the_one_place(m, allow_fallback):
    assert walk(m) == []


def test_the_spark_adapter_comes_through_it(m, allow_fallback):
    """The two bodies of the Spark entry, without a Spark: what they hand the batch to."""
    import pandas as pd

    from pythscribe.data import engine as E, spark

    ship = spark._ship(m.dec_rule, None, True, None)
    s = observe(m.dec_rule, lambda: spark._answer(E, ship, pd.Series([1.5]).map, ship.python_fn))
    assert s.out[1].tolist() == [3.0] and (s.body, s.outside) == (1, 0)
    s = observe(m.dec_rule, lambda: spark._answer(E, spark._ship(m.dec_rule, "raise", True, None), pd.Series([1.5]).map, ship.python_fn))
    assert s.out[1] == "WasmInternalError" and s.body == 0


# ---------------------------------------------------------------- planted doors
DOORS = {
    "the attribute": lambda udf, v: udf.python_fn(v),
    "getattr": lambda udf, v: getattr(udf, "python" + "_fn")(v),
    "the wrapped function": lambda udf, v: udf.__wrapped__(v),
    "a comprehension": lambda udf, v: [f(v) for f in (udf.python_fn,)][0],
    "pandas' own map": lambda udf, v: __import__("pandas").Series([v]).map(udf.python_fn)[0],
}


@pytest.mark.parametrize("door", DOORS)
def test_control_a_planted_door_is_found(m, door, monkeypatch, allow_fallback):
    """A new entry that calls the function itself: the calls answer, and the observer says where they came from."""
    from pythscribe.data import engine as E

    monkeypatch.setitem(E.FALLBACK_ORACLE, "udf.scalar", lambda udf, data, args, kwargs, skip=False: DOORS[door](udf, data))
    from pythscribe import wasm

    s = observe(m.dec_rule, lambda: wasm(m.dec_rule)(1.5))
    assert s.out == ("ok", 3.0) and s.outside == 1 and not agrees(s, 1)
    assert [w.partition(":")[0] for w in walk(m)] == ["udf.scalar"]


def test_a_door_that_uses_the_engines_own_helpers_is_refused(m, allow_fallback):
    """The helpers that run the body, called by a door that opened no call, or for another rule's call: nothing runs."""
    from pythscribe import wasm
    from pythscribe.data import engine as E

    udf, other = wasm(m.dec_rule), wasm(m.float_rule)
    import pandas as pd

    helpers = [lambda: E.FALLBACK_ORACLE["udf.scalar"](udf, 1.5, (), {}), lambda: E._replay_scalar(udf, ValueError("x"), 1.5, ()),
               lambda: E.FALLBACK_ORACLE["udf.series"](udf, pd.Series([1.5]), (), {}),
               lambda: E.FALLBACK_ORACLE["engine.apply.rows"](udf, pd.DataFrame({"x": [1.5]}), (), {})]

    def answered(call):
        out = observe(m.dec_rule, call)
        return out.body, out.out[0] == "ok" and not isinstance(out.out[1], BaseException)

    for h in helpers:
        assert answered(h) == (0, False)

        def inside(h=h):
            with E._Run(other, "udf.scalar"):
                return h()
        assert answered(inside) == (0, False)


# ---------------------------------------------------------------- what the one place asks
def refusals(m, strict) -> list[str]:
    """The runs of a body that must not happen, and did."""
    from pythscribe import decorators as D, wasm
    from pythscribe.data import engine as E

    fn, udf, firm = m.float_rule, wasm(m.float_rule), wasm(m.float_rule, fallback="raise")

    def in_run(u, mark, **kw):
        def call():
            with E._Run(u, "udf.scalar") as run:
                mark(run)
                D.run_body(run, fn, (1.5,), {}, **kw)
        return call

    def kept():
        with E._Run(udf, "udf.scalar") as run:
            run.key = "kernel-not-compilable"
        D.run_body(run, fn, (1.5,), {})

    nothing = lambda run: None  # noqa: E731
    fallback = lambda run: setattr(run, "key", "kernel-not-compilable")  # noqa: E731
    cases = {
        "no call is open": lambda: D.run_body(None, fn, (1.5,), {}),
        "a call that is over": kept,
        "an answer nobody recorded": in_run(udf, nothing),
        "an answer under strict": in_run(firm, fallback),
        "a diagnostic run under strict, before the compiled code ran": in_run(firm, nothing, learn=True),
        "a strict decorated kernel": lambda: D.run_body(strict.twice.__pythscribe__, strict.twice.__wrapped__, (1.5,), {}),
    }
    ran = []
    for name, call in cases.items():
        s = observe(strict.twice if "decorated" in name else fn, call)
        if s.body or s.out[:2] != ("raise", "WasmInternalError"):
            ran.append(name)
    return ran


def test_the_one_place_refuses(m, strict):
    assert refusals(m, strict) == []


def test_control_the_check_removed(m, strict, monkeypatch):
    from pythscribe import decorators as D

    monkeypatch.setattr(D, "run_body", unchecked)
    assert len(refusals(m, strict)) == 6


def test_what_it_allows_under_strict(m, strict):
    """The one kind of run left: after the compiled code ran, to learn CPython's exception; and the body asked for by name."""
    from pythscribe import wasm

    s = observe(m.int_rule, lambda: wasm(m.int_rule, fallback="raise")(3))
    assert s.out == ("raise", "ValueError", None, "3") and rows_of(s.records) == [("udf.scalar", "raised", None, 1, 0, 1)]
    s = observe(strict.twice, lambda: strict.twice.__pythscribe__.run_python(2))
    assert s.out == ("ok", 4.0) and rows_of(s.records) == [("decorator", "fallback", "opt-out-mode-fallback", 1, 0, 0)]


if __name__ == "__main__":
    import sys
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        mods = H.load_rules(Path(tmp)), H.load_rules(Path(tmp), H.STRICT_RULES, build=True)
        wrong_, ran_ = walk(mods[0]), refusals(*mods)
        print(f"routes {len(routes(mods[0])) + 2} (2 of Spark in the test file only), outside the one place {len(wrong_)}")
    print(f"runs that must not happen: 6, refused {6 - len(ran_)}")
    print("\n".join(wrong_ + ran_))
    sys.exit(bool(wrong_ or ran_))
