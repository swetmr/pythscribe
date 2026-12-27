"""Spine M4 test kernels: plain module-level ROW kernels (the engine reads and BINDS their source, R-A1-9; the K2
projection is the compiler's, D-M4-2), shared by the in-process tests and the fresh-venv / no-pyarrow subprocess
legs. Nothing here imports the engine."""
import math


def clean_row(row) -> float | None:
    """THE M4 flagship (plans/PLAN_spine_M4.md §7): a numeric row cleaner (the string half closes with A.4)."""
    price = row["price"]
    qty = row["qty"]
    if qty is None or math.isnan(price) or price < 0.0:
        return None
    if qty <= 0:
        return 0.0
    return price * qty


def total(row) -> float:
    return row["a"] * 2.0 + row.b


def isum(row) -> int:
    return row["a"] + row["b"]


def kind_x(row) -> int:
    """V-A2-5's observation probe through a row field: 2 = None, 1 = NaN, 0 = a value."""
    return 2 if row["x"] is None else (1 if math.isnan(row["x"]) else 0)


def kind_ne(row) -> int:
    x = row["x"]
    return 2 if x is None else (1 if x != x else 0)


def na_plus(row) -> int:
    """V-A2-5d: `NA + 1` -> NA -> `NA > 0` -> bool(NA) -> TypeError, caught by the oracle; the engine refuses."""
    try:
        return 1 if row["x"] + 1 > 0 else 0
    except Exception:
        return -1


def both_eq(row) -> bool:
    """Two slot fields compared (`None == None` is True, `None == v` False)."""
    return row["a"] == row["b"]


def both_ne(row) -> bool:
    return row["a"] != row["b"]


def gt_k(row, k) -> int:
    """A batch constant after the row (`df.apply(gt_k, axis=1, args=(3,))`)."""
    return 1 if row["a"] > k else 0


def scaled(row, k: int = 2) -> int:
    return row["a"] * k


def pick(row) -> float:
    """A category field (DICT) under C = object."""
    return row["c"] * 1.5


def pick_int(row) -> int:
    return row["c"] + 1


def one(row) -> int:
    """A row kernel that reads no field."""
    return 1


def sq_row(row) -> int:
    """3a through apply: i64 overflow refused naming the row."""
    return row["a"] * row["a"]


def div_row(row) -> float:
    return row["a"] / row["b"]


def bool_row(row) -> bool:
    return row["f"] and row["n"] > 0


def opt_ret(row) -> int | None:
    return None if row["a"] < 0 else row["a"]


def raiser(row) -> int:
    if row["a"] > 5:
        raise ValueError("too big")
    return row["a"]


def attr_name(row) -> int:
    """N-4: `row.name` is the index label (a pandas.Series attribute), never a column: refused."""
    return row.name


def attr_size(row) -> int:
    return row.size


def dyn_key(row, k: str) -> int:
    return row[k]


def escapes(row) -> int:
    return len(row)


def iterates(row) -> int:
    t = 0
    for v in row:
        t += v
    return t


def stores(row) -> int:
    row["a"] = 1
    return 0


def int_key(row) -> int:
    return row[0] + 1


def elementwise(x: float) -> float:
    """A K1 kernel (its first parameter is a value, never a row)."""
    return x * 2.0


def alias_cond(row) -> int:
    """A CONDITIONAL binding of a slot field is not an alias (D-M4-10): refused, never guessed."""
    if row["a"] is not None:
        q = row["a"]
    else:
        q = 0
    return q


def bool_invert(row) -> int:
    """`~` on a bool field: logical-vs-bitwise (D-1): refused by the engine operation table."""
    return ~row["f"]


def na_add(row) -> int:
    """`NA + 1.0` on a pd.NA field: NA in pandas, a refusal on the engine (D-3 b-min)."""
    return 1 if row["x"] + 1.0 > 0.0 else 0


def colsum(col) -> int:
    """A column-wise UDF (axis=0): refused by the engine, pandas' own result under the opt-in."""
    return int(col.sum())


def rawsum(arr) -> int:
    return int(arr.sum())


def half(row) -> float:
    """V-A1-5: the same K2 UDF on an int64 frame (`a` an int) and a float64 frame (`a` a float)."""
    return row["a"] / 2


# ---- the V-A2-5 property test's row kernels (test_m4_exit_pbt.py): each compiles for every lane combination of
# its dtype set; a missing value behaves exactly as CPython's object (None, nan) or is a loud refusal (pd.NA, D-3)
def p_lin(row) -> float | None:
    a = row["a"]
    b = row["b"]
    if a is None or b is None:
        return None
    return a * 1.5 + b


def p_cmp(row) -> int:
    return 1 if row["a"] > row["b"] else (0 if row["a"] == row["b"] else -1)


def p_kind(row) -> int:
    a = row["a"]
    return 2 if a is None else (1 if a != a else 0)


def p_bool(row) -> int:
    if row["a"] and not row["b"]:
        return 1
    return 0


def per_elem(x: float) -> float:
    """R-A1-6: an element kernel a user calls per element from inside `s.map` / `df.apply` (no engine)."""
    return x * 2.0
