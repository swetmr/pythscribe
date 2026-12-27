"""An input with no rows is decided as the same input with one row (`strict_empty.rows`), before it is known to be empty."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

import strict_empty
import strict_harness as H
from strict_harness import observe, rows_of

from m3_common import engine_env  # noqa: F401 -- fixture


def judge(mod) -> tuple[dict, list[str]]:
    """The counts of the evidence line, and what is wrong."""
    n = {"strict": 0, "strict body 0": 0, "strict as one row": 0, "default": 0, "default as CPython": 0, "pandas' own": 0}
    wrong = []
    for r in strict_empty.rows():
        fn = getattr(mod, r.rule)
        name = f"{r.shape}, {r.rule}"
        empty, one = (observe(fn, lambda: r.call(fn, "raise", rows)) for rows in (0, 1))
        if r.entry is None:  # pandas never calls the package: nothing is recorded, whatever the mode
            n["pandas' own"] += 1
            if empty.records or empty.out[0] != "ok":
                wrong.append(f"strict, {name}: {empty}")
        else:
            n["strict"] += 1
            n["strict body 0"] += empty.body == 0
            ends = [[x[:3] for x in rows_of(s.records)] for s in (empty, one)]
            same = ends[0] == ends[1] and ends[0][0][0] == r.entry and empty.out[0] == one.out[0]
            if empty.out[0] == "ok":  # the type is the compiled rule's
                a, b = empty.out[1], one.out[1]
                same = same and (type(a), a.dtype, a.name) == (type(b), b.dtype, b.name) and one.crossings > 0 and \
                    (len(a) == 0 or "all-null" in r.shape)
            same = same and (r.compiles or empty.out[0] == "raise")
            n["strict as one row"] += same
            if empty.body or not same:
                wrong.append(f"strict, {name}: {empty.body} body runs, {ends}, {empty.out}, {one.out}")
        s = observe(fn, lambda: r.call(fn, "python", 0))
        n["default"] += 1
        plain = observe(fn, lambda: r.plain(fn, 0)) if r.plain else None
        ok = s.outside == 0 or r.entry is None
        if plain is not None and s.records and s.records[0]["ended"] == "refused":  # (a column no compiled rule can be given)
            ok = ok and s.body == 0 and s.records[0]["key"] == "dtype-not-admitted"
        elif plain is not None:
            ok = ok and strict_empty.text(s.out) == strict_empty.text(plain.out) and s.body == plain.body
        else:
            ok = ok and s.out[2] == "entry-unregistered" and s.body == 0
        if s.records:  # what ran: a fallback, or runs that only learned something
            (rec,) = s.records
            ok = ok and s.body == rec["diagnostic_runs"] + (s.body if rec["ended"] == "fallback" else 0)
            ok = ok and rec["calls"] == 1 and (s.body == 0 or rec["ended"] == "fallback" or rec["diagnostic_runs"] == s.body)
        elif r.entry is not None:  # polars' own error: it cannot name the type of the result
            ok = ok and s.out[:2] == ("raise", "ComputeError")
        n["default as CPython"] += ok
        if not ok:
            wrong.append(f"default, {name}: {s}, CPython {plain}")
    return n, wrong


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    return tmp_path_factory.mktemp("empty")


def test_an_input_with_no_rows_is_decided_as_one_with_a_row(engine_env, folder, allow_fallback):  # noqa: F811
    n, wrong = judge(H.load_rules(folder))
    assert n["strict"] > 100 and not wrong, f"{len(wrong)} of {n}:\n" + "\n".join(w[:600] for w in wrong[:10])


def test_control_the_empty_branch_first(engine_env, folder, allow_fallback, monkeypatch):  # noqa: F811
    """As it was: whether there are rows is asked before whether the rule may run."""
    import pandas as pd

    from pythscribe.data import engine as E

    monkeypatch.setattr(E, "_empty_series", lambda udf, s, *a, **kw: s.copy())
    monkeypatch.setattr(E, "_empty_rows", lambda udf, df, *a, **kw: pd.Series(dtype=float, index=df.index))
    _, wrong = judge(H.load_rules(folder))
    assert any("empty column, float64" in w and "dec_rule" in w for w in wrong)
    assert any("empty table" in w and "dec_row" in w for w in wrong) and any("int64" in w and "text" not in w for w in wrong)


ARRAYS = """from __future__ import annotations
from decimal import Decimal
from pythscribe import wasm


@wasm(MODE)
def total(a: Array[float64, 1]) -> float:
    t = 0.0
    for i in range(len(a)):
        t += a[i]
    return t


@wasm(MODE)
def dec_total(a: Array[float64, 1]) -> float:
    return float(sum(Decimal(x) for x in a))
"""


def test_a_decorated_kernel_and_an_array_of_length_zero(engine_env, folder, allow_fallback):  # noqa: F811
    import numpy as np

    end = lambda s: [r[:3] for r in rows_of(s.records)]  # noqa: E731
    default = H.load_rules(folder, ARRAYS.replace("MODE", ""))
    # under strict a kernel that does not compile is refused at decoration, or at its first call: no row is asked for
    from pythscribe.decorators import ModeError

    server = ARRAYS.replace("MODE", 'mode="server"')
    try:
        mod = H.load_rules(folder, server)
    except ModeError:
        pass
    else:
        zero, one = (observe(mod.dec_total, lambda: mod.dec_total(np.ones(k))) for k in (0, 1))
        assert zero.out == one.out and zero.out[:2] == ("raise", "ModeError") and zero.body == one.body == 0
        assert end(zero) == end(one) == [("decorator", "refused", "kernel-not-compilable")]
    strict = H.load_rules(folder, server.partition("\n\n\n@wasm(mode=\"server\")\ndef dec")[0], build=True)
    for mod in (default, strict):
        zero, one = (observe(mod.total, lambda: mod.total(np.ones(k))) for k in (0, 1))
        assert (zero.out, one.out) == (("ok", 0.0), ("ok", 1.0)) and zero.body == one.body == 0
        assert end(zero) == end(one) == [("decorator", "value", None)] and zero.crossings == 1
    zero, one = (observe(default.dec_total, lambda: default.dec_total(np.ones(k))) for k in (0, 1))
    assert (zero.out, one.out) == (("ok", 0.0), ("ok", 1.0)) and zero.body == one.body == 1
    assert end(zero) == end(one) and end(one)[0][:2] == ("decorator", "fallback")


def test_an_object_table_is_compiled_when_it_compiles_for_a_type(engine_env, folder):  # noqa: F811
    """No row shows a type, so the types an `object` column can hold are tried: here only (str, int) compiles."""
    import pandas as pd

    from pythscribe import wasm

    mod = H.load_rules(folder, "def label(r) -> str:\n    return r['s'] * r['n']\n\n\ndef unread(r) -> int:\n    return 1\n")
    df = pd.DataFrame({"s": ["a"], "n": [2], "z": [None]}, dtype=object)
    for fn in (mod.label, mod.unread):
        udf = wasm(fn, fallback="raise")
        s = [observe(fn, lambda: udf(part)) for part in (df, df[:0])]
        assert [r[:3] for r in rows_of(s[0].records)] == [r[:3] for r in rows_of(s[1].records)], s
        assert s[1].body == 0 and s[1].out[0] == s[0].out[0], s
        if s[0].out[0] == "ok":
            assert s[0].out[1].dtype == s[1].out[1].dtype
    df = pd.DataFrame({"s": []}, dtype=object)
    df.attrs["from"] = "here"
    assert wasm(mod.label, fallback="raise")(df.assign(n=pd.Series([], dtype="int64"))).attrs == {"from": "here"}


def test_what_an_empty_object_column_tries(engine_env, folder):  # noqa: F811
    """Every type is tried; a column nobody reads is not; when none compiles, the refusal is the declared type's."""
    import pandas as pd

    from pythscribe import wasm

    mod = H.load_rules(folder, "from decimal import Decimal\n\n\ndef half(x) -> float:\n    return x / 2\n\n\n"
                       "def money(x: str) -> float:\n    return float(Decimal(float(x)))\n\n\n"
                       "def label(r) -> str:\n    return r['s'] * r['n']\n")
    index = pd.Index(["k"], name="key")
    column = pd.Series([3], index=index, name="c", dtype=object)
    s = observe(mod.half, lambda: wasm(mod.half, fallback="raise")(column[:0]))
    assert s.out[0] == "ok" and (s.out[1].dtype, s.out[1].name) == ("float64", "c"), s
    assert s.out[1].index.equals(index[:0]) and s.out[1].index.name == "key"
    a, b = (observe(mod.money, lambda: wasm(mod.money, fallback="raise")(pd.Series(["1"], dtype=object)[:n])) for n in (0, 1))
    assert a.out == b.out and a.out[2] == "kernel-not-compilable", (a, b)
    df = pd.DataFrame({"s": ["a"], "n": [2], "p": [1], "q": [1], "u": [1], "v": [1]}, dtype=object)
    a, b = (observe(mod.label, lambda: wasm(mod.label, fallback="raise")(df[:n])) for n in (0, 1))
    assert a.out[0] == b.out[0] == "ok" and a.out[1].dtype == b.out[1].dtype, (a, b)


def test_an_empty_input_with_a_wrong_argument(engine_env, folder):  # noqa: F811
    """What is refused before any row is read is refused without rows too, with the same key."""
    import pandas as pd

    from pythscribe import wasm

    mod = H.load_rules(folder)
    for column in (pd.Series([1]), pd.Series([1], dtype=object)):
        for extra in ((None,), (1.5, 2)):
            udf = wasm(mod.add2, fallback="raise")
            a, b = (observe(mod.add2, lambda: udf(column[:n], *extra)) for n in (0, 1))
            assert a.out[:3] == b.out[:3] and rows_of(a.records) == rows_of(b.records) and a.body == 0, (a, b)


def test_an_empty_table_for_a_function_without_a_source(engine_env):  # noqa: F811
    import pandas as pd

    from pythscribe import wasm

    space = {"__name__": "nowhere"}
    exec("def row(r) -> float:\n    return r['x'] * 2.0\n", space)
    df = pd.DataFrame({"x": [1.5]})
    a, b = (observe(space["row"], lambda: wasm(space["row"], fallback="raise")(df[:n])) for n in (0, 1))
    assert a.out[:3] == b.out[:3] and a.out[0] == "raise" and rows_of(a.records) == rows_of(b.records) and a.body == 0, (a, b)


def other_columns() -> list:
    """One row of every kind of column pandas has beside those of `strict_empty.COLUMNS`."""
    import datetime as dt
    import decimal

    import numpy as np
    import pandas as pd
    import pyarrow as pa

    day = dt.datetime(2026, 1, 2)
    arrow = [(pa.int8(), 1), (pa.int64(), 1), (pa.uint64(), 1), (pa.float32(), 1.5), (pa.float64(), 1.5), (pa.bool_(), True),
             (pa.string(), "a"), (pa.large_string(), "a"), (pa.binary(), b"a"), (pa.date32(), day.date()), (pa.timestamp("us"), day),
             (pa.time64("us"), day.time()), (pa.duration("us"), dt.timedelta(1)), (pa.decimal128(5, 2), decimal.Decimal("1.5")),
             (pa.list_(pa.int64()), [1]), (pa.struct([("a", pa.int64())]), {"a": 1}), (pa.null(), None),
             (pa.dictionary(pa.int32(), pa.string()), "a")]
    index = [pd.period_range("2026-01-01", periods=1), pd.interval_range(0, 1), pd.interval_range(pd.Timestamp(day), periods=1),
             pd.date_range("2026-01-01", periods=1, tz="UTC"), pd.date_range("2026-01-01", periods=1), pd.to_timedelta(["1s"])]
    plain = [np.array([1j]), np.array([1], dtype="int8"), np.array([1], dtype="uint64"), np.array([1.5], dtype="float16")]
    cats = [pd.Categorical([v]) for v in (1, "a", 1.5, True, None)]
    return [pd.Series(x) for x in (*index, *plain, *cats)] + [pd.Series([v], dtype=pd.ArrowDtype(t)) for t, v in arrow] + \
        [pd.Series([v], dtype=d) for d, v in (("string", "a"), ("string[pyarrow]", "a"), ("Int8", 1), ("Float32", 1.5),
                                              (pd.SparseDtype("int64"), 1), (pd.SparseDtype("float64"), 1.5), (pd.SparseDtype("bool"), True))]


@pytest.mark.parametrize("rule", ["int_rule", "float_rule", "ident_s", "dec_rule", "row"])
def test_an_empty_column_of_every_other_dtype(engine_env, folder, rule):  # noqa: F811
    import pandas as pd

    from pythscribe import wasm

    mod = H.load_rules(folder, H.RULES + "\n\ndef row(r) -> int:\n    return 1 if r['x'] else 2\n")
    fn, wrong, columns = getattr(mod, rule), [], other_columns()
    udf = wasm(fn, fallback="raise")
    for column in columns:
        data = pd.DataFrame({"x": column}) if rule == "row" else column
        a, b = (observe(fn, lambda: udf(data[:n])) for n in (0, 1))
        same = [r[:3] for r in rows_of(a.records)] == [r[:3] for r in rows_of(b.records)] and a.body == 0
        same = same and (a.out[:3] == b.out[:3] if a.out[0] == "raise" else b.out[0] == "ok" and a.out[1].dtype == b.out[1].dtype)
        if not same:
            wrong.append(f"{column.dtype}: {rows_of(a.records)} {a.out[:3]}, one row {rows_of(b.records)} {b.out[:3]}")
    assert len(columns) > 35 and not wrong, "\n".join(wrong)


def test_which_refusal_ends_the_tries_of_an_empty_object_column():
    """One that no type can change ends them at once; of those for compiling, the first is the call's."""
    from pythscribe.data import engine as E
    from pythscribe.decorators import WasmEngineRefusal

    ran = []

    def refuses(n, reason):
        def attempt():
            ran.append(n)
            refusal = WasmEngineRefusal(str(n))
            refusal.reason = reason
            raise refusal
        return attempt

    for reasons, tried, said in ((("kernel-not-compilable", "output-int64-overflow", "kernel-not-compilable"), 2, "1"),
                                 (("kernel-not-compilable", "engine-op-not-admitted"), 2, "0")):
        ran.clear()
        with pytest.raises(WasmEngineRefusal) as e:
            E._first_that_compiles(refuses(n, r) for n, r in enumerate(reasons))
        assert (len(ran), str(e.value)) == (tried, said)


def test_an_empty_column_of_no_categories(engine_env, folder):  # noqa: F811
    """pandas calls the function once per category: with none, nothing runs and nothing fell back."""
    import pandas as pd

    from pythscribe import wasm

    mod = H.load_rules(folder)
    for column, ended in ((pd.Series(pd.Categorical([])), "value"), (pd.Series(pd.Categorical([1.5]))[:0], "fallback")):
        s = observe(mod.float_rule, lambda: column.map(mod.float_rule, engine=wasm))
        assert (s.records[0]["ended"], s.body > 0) == (ended, ended == "fallback"), s


def test_an_empty_polars_column_of_every_dtype(engine_env, folder):  # noqa: F811
    """A column, and a struct with a field of that dtype."""
    import datetime as dt
    import decimal

    import polars as pl

    from pythscribe import wasm

    day = dt.datetime(2026, 1, 2)
    values = [(t, 1) for t in (pl.Int8, pl.Int16, pl.Int32, pl.Int64, pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64)]
    values += [(pl.Float32, 1.5), (pl.Float64, 1.5), (pl.Boolean, True), (pl.String, "a"), (pl.Binary, b"a"), (pl.Null, None),
               (pl.Date, day.date()), (pl.Datetime, day), (pl.Datetime("us", "UTC"), day), (pl.Time, day.time()),
               (pl.Duration, dt.timedelta(1)), (pl.Decimal(5, 2), decimal.Decimal("1.5")), (pl.Categorical, "a"), (pl.Enum(["a"]), "a"),
               (pl.List(pl.Int64), [1]), (pl.Array(pl.Int64, 1), [1]), (pl.List(pl.String), ["a"]), (pl.Object, object()),
               (pl.Struct({"y": pl.Int64}), {"y": 1})]
    mod = H.load_rules(folder, H.RULES + "\n\ndef row(r) -> int:\n    return 1 if r['x'] else 2\n\n\ndef dec_r(r) -> float:\n"
                       "    return float(Decimal(r['x']))\n")
    wrong, n = [], 0
    for dtype, v in values:
        column = pl.Series("x", [v], dtype=dtype)
        for rule in ("int_rule", "float_rule", "ident_s", "dec_rule", "row", "dec_r"):
            if dtype == pl.Object and rule in ("row", "dec_r"):  # (polars has no struct of them)
                continue
            for skip in (True, False):
                fn = getattr(mod, rule)
                data = pl.DataFrame({"x": column}).to_struct("s") if rule in ("row", "dec_r") else column
                a, b = (observe(fn, lambda: wasm(fn, fallback="raise", skip_nulls=skip)(data[:k])) for k in (0, 1))
                n += 1
                same = [r[:3] for r in rows_of(a.records)] == [r[:3] for r in rows_of(b.records)] and a.body == 0
                same = same and (a.out[:3] == b.out[:3] if a.out[0] == "raise" else
                                 b.out[0] == "ok" and b.out[1].dtype in (a.out[1].dtype, pl.Null))
                if not same:
                    wrong.append(f"{rule}, {dtype}, {skip}: {rows_of(a.records)} {a.out}, one row {rows_of(b.records)} {b.out}")
    assert n > 300 and not wrong, f"{len(wrong)} of {n}\n" + "\n".join(w[:400] for w in wrong)


def test_an_empty_table_of_every_shape(engine_env, folder):  # noqa: F811
    """Labels that repeat, are not text, or are missing; an index with a name or of two levels; columns nobody reads.
    (A table with `object` columns shows no type without a row: `test_an_object_table_is_compiled_when_it_compiles_for_a_type`.)"""
    import pandas as pd

    from pythscribe import wasm

    mod = H.load_rules(folder, "def row(r) -> float:\n    return r['x'] * 2.0\n\n\ndef two(r) -> str:\n    return r['x'] + r['y']\n\n\n"
                       "def number(r) -> int:\n    return r[0] + 1\n\n\ndef whole(r) -> int:\n    return len(r)\n\n\n"
                       "def named(r) -> float:\n    k = 'x'\n    return r[k]\n")
    base = pd.DataFrame({"x": [1.5], "y": ["a"]})
    twice = pd.DataFrame([[1.5, 2.5]], columns=["x", "x"])
    tables = [base, twice, base.set_index("y"), base.set_index(["y", "x"], drop=False), base.assign(z=[[1]]),
              pd.DataFrame({"x": ["b"], "y": ["a"]}), pd.DataFrame({0: [1], "x": [2]}),
              pd.DataFrame([[1]], columns=pd.MultiIndex.from_tuples([("x", "y")])), pd.DataFrame({"q": [1]}), base.astype({"y": "category"}),
              pd.DataFrame([[1.5, 1]], columns=["x", None]), pd.DataFrame({"x": pd.Categorical(["b"]), "y": ["a"], "z": [1.5]}),
              pd.DataFrame({"x": pd.Categorical([1]), "y": ["a"]}), pd.DataFrame({"x": pd.Categorical([1.5]), "y": ["a"]})]
    wrong = []
    for k, df in enumerate(tables):
        for fn in (mod.row, mod.two, mod.number, mod.whole, mod.named):
            udf = wasm(fn, fallback="raise")
            a, b = (observe(fn, lambda: udf(df[:n])) for n in (0, 1))
            same = [r[:3] for r in rows_of(a.records)] == [r[:3] for r in rows_of(b.records)] and a.body == 0
            if a.out[0] == "ok" == b.out[0]:
                same = same and a.out[1].dtype == b.out[1].dtype and a.out[1].index.equals(b.out[1].index[:0]) and \
                    a.out[1].index.names == b.out[1].index.names
            if not same or a.out[:1] != b.out[:1]:
                wrong.append(f"{k} {fn.__name__}: {rows_of(a.records)} {a.out}, one row {rows_of(b.records)} {b.out}")
    assert not wrong, "\n".join(w[:500] for w in wrong)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        n_, wrong_ = judge(H.load_rules(Path(tmp)))
    print(", ".join(f"{k} {v}" for k, v in n_.items()))
    print("\n".join(wrong_[:20]))
    sys.exit(bool(wrong_))
