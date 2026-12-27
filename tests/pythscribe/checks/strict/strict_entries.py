"""One driver per entry, and the list of entries taken from the package.

A driver says which kinds of row the entry can be given, how to make the call, and how to make the same call on CPython
alone. `entries_of_the_package` reads the entries from the engine's own table; a driver without an entry, or an entry
without a driver, fails `test_every_entry_of_the_package_is_driven`."""
from __future__ import annotations

import ast
import inspect
from collections import namedtuple


class Text(str):
    """A subclass of `str`: not exactly `str`."""


class Whole(int):
    """A subclass of `int`: not exactly `int`."""


INT = {"ok": 2, "raise": 3, "overflow": 2**40, "inexact": Whole(2)}
TEXT = {"ok": "a", "raise": "r", "unrep": None, "inexact": Text("a")}
FLOAT = {"ok": 1.5}
# rules: name in the rules module, kind -> value, does it compile
Rule = namedtuple("Rule", "name values compiles")
K1 = (Rule("int_rule", INT, True), Rule("text_rule", TEXT, True), Rule("dec_rule", FLOAT, False))
ROW = (Rule("row_rule", INT, True), Rule("dec_row", FLOAT, False))
# entry: the rules it takes, the kinds it cannot be given, its null rules, how to call it strictly or not, and on CPython
Driver = namedtuple("Driver", "rules without nulls call plain one_value", defaults=(False,))


def _wasm(policy):
    from pythscribe import wasm

    return wasm(fallback=policy)


def _udf(fn, policy, **kw):
    from pythscribe import wasm

    return wasm(fn, fallback=policy, **kw)


def _pd(vals):
    import pandas as pd

    return pd.Series(vals, dtype=object if any(type(v) is not float for v in vals) else None)


def _pl(vals):
    import polars as pl

    return pl.Series("s", vals, strict=False)


def _frame(vals):
    import pandas as pd

    return pd.DataFrame({"x": _pd(vals)})


def _struct(vals):
    import polars as pl

    return pl.DataFrame({"x": _pl(vals)}).to_struct("s")


def _pl_plain(fn, s, skip):
    return s.map_elements(fn, skip_nulls=skip)


def drivers() -> dict:
    """A polars column holds plain values only, so it cannot be given a subclass. A null field of
    a table's row is part of the row, not a skipped row. `skip` is the entry's null rule."""
    na = lambda skip: "ignore" if skip else None  # noqa: E731
    return {
        "Series.map": Driver(K1, (), (False, True),
                             lambda f, v, p, skip: _pd(v).map(f, engine=_wasm(p), na_action=na(skip)),
                             lambda f, v, skip: _pd(v).map(f, na_action=na(skip))),
        "udf.series": Driver(K1, (), (False,), lambda f, v, p, skip: _udf(f, p)(_pd(v)), lambda f, v, skip: _pd(v).map(f)),
        "udf.polars": Driver(K1, ("inexact", "unrep"), (False, True), lambda f, v, p, skip: _udf(f, p, skip_nulls=skip)(_pl(v)),
                             lambda f, v, skip: _pl_plain(f, _pl(v), skip)),
        "udf.polars.rows": Driver(ROW, ("inexact",), (False,), lambda f, v, p, skip: _udf(f, p)(_struct(v)),
                                  lambda f, v, skip: _pl_plain(f, _struct(v), skip)),
        "engine.apply.rows": Driver(ROW, (), (False,), lambda f, v, p, skip: _frame(v).apply(f, axis=1, engine=_wasm(p)),
                                    lambda f, v, skip: _frame(v).apply(f, axis=1)),
        # a rule over whole columns: one call of the rule per column, and no compiled form
        "engine.apply": Driver((Rule("column_rule", FLOAT, False),), (), (False,),
                               lambda f, v, p, skip: _columns(v).apply(f, axis=0, engine=_wasm(p)),
                               lambda f, v, skip: _columns(v).apply(f, axis=0)),
        "udf.scalar": Driver(K1, (), (False,), lambda f, v, p, skip: _udf(f, p)(v[0]), lambda f, v, skip: f(v[0]), True),
    }


DECORATOR = "decorator"
# a decorated kernel: the strict form is another function, so the driver is given it by name (`d_dec_rule` cannot be
# compiled, and its strict form does not exist: `mode="server"` refuses it at decoration)
DECORATED = Driver((Rule("d_int_rule", INT, True), Rule("d_dec_rule", FLOAT, False)), (), (False,),
                   lambda f, v, p, skip: f(v[0]), lambda f, v, skip: f.__wrapped__(v[0]), True)


def _columns(vals):
    import pandas as pd

    return pd.DataFrame({f"c{i}": [v] for i, v in enumerate(vals)})


def entries_of_the_package() -> set[str]:
    from pythscribe.data import engine as E

    return set(E.FALLBACK_ORACLE)


# ---------------------------------------------------------------- where the engine names the user's function
# A list for a reader. It is no check: a source scan is one spelling behind the next way to write the call. The check is at
# the place the body runs (`test_strict_one_place.py`).
def body_runners(source: str) -> set[str]:
    """The functions of `source` that call the user's function, or bind it to a name they call or hand on."""
    found = set()

    def reads(node):
        return (isinstance(node, ast.Attribute) and node.attr == "python_fn") or (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_oracle_fn")

    def visit(fn, name):
        names = {t.id for n in ast.walk(fn) if isinstance(n, ast.Assign) and reads(n.value)
                 for t in n.targets if isinstance(t, ast.Name)}

        def is_fn(node):
            return reads(node) or (isinstance(node, ast.Name) and node.id in names)

        for n in ast.walk(fn):
            if isinstance(n, ast.Call) and (is_fn(n.func) or (
                    isinstance(n.func, ast.Attribute) and n.func.attr in ("partial", "map", "map_elements", "apply")
                    and any(is_fn(a) for a in n.args))):
                found.add(name)

    for top in ast.parse(source).body:
        for fn in (top.body if isinstance(top, ast.ClassDef) else [top]):
            if isinstance(fn, ast.FunctionDef):
                visit(fn, fn.name)
    return found


def engine_source() -> str:
    from pythscribe.data import engine as E

    return inspect.getsource(E)
