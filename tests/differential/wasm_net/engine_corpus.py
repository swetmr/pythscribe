"""The ENGINE family of the prod_exec reach run (spine M3; review r1 gate item 7).

wasm_net's corpus compiles SCALAR modules, so the engine path of the emitter (`engine.rs`: the batch entry, the
Optional tagged slot, the stubs; `engine_check.rs`: the op-table walk; the `emit.rs` / `lib.rs` engine arms) had no
executed evidence. Each program here is compiled with `--engine <spec>` by both builds and every call runs the batch
entry once on the instrumented module (`run_engine_direct.py`). A call names the OutRecord status it must reach
(`expect`), so a program that silently stops exercising its arm (e.g. a refusal that became `ok`) is RED in the reach
run, not a quiet loss of evidence.

Values that JSON cannot carry exactly are strings: `"nan"`, `"inf"`, `"-inf"`, `"int:<digits>"`.
"""
from __future__ import annotations

from dataclasses import dataclass, field

I64, F64, BOOL = "INT64", "FLOAT64", "BOOL"
AS_NONE, AS_NAN, AS_PD_NA = 1, 2, 3


@dataclass
class EngineFn:
    name: str


@dataclass
class EngineModule:
    name: str
    spec: str  # `<fn>:<lane>[;<lane>...]`
    source: str
    calls: list = field(default_factory=list)
    family: str = "engine"

    @property
    def fn(self) -> str:
        return self.spec.split(":", 1)[0].removesuffix("@row")

    @property
    def fns(self) -> list[EngineFn]:
        return [EngineFn(self.fn)]


def call(tag, values, expect="ok", *, valid=None, missing_kind=0, consts=()):
    return {"tag": tag, "values": list(values), "valid": valid, "missing_kind": missing_kind,
            "consts": [list(c) for c in consts], "expect": expect}


MODULES = [
    EngineModule("engine_int_arith", "f:int;int", '''
def f(x: int, k: int) -> int:
    return x * k + x // k - x % k
''', [call(I64, [1, -7, 3, 0], consts=[(I64, 2)]),
      call(I64, [5, 6], "raised", consts=[(I64, 0)]),               # int // by zero: ZeroDivisionError
      call(I64, ["int:4611686018427387904"], "refused-output", consts=[(I64, 4)])]),  # 2**62 * 4 overflows
    EngineModule("engine_float_ops", "f:float", '''
def f(x: float) -> float:
    if x != x:
        return -1.0
    y = abs(x) * 1.5 - x / 3.0
    if y < 0.0:
        return -y
    return y + x * x
''', [call(F64, [0.0, -2.5, "nan", "inf", 1e308, -0.0])]),
    EngineModule("engine_float_floordiv", "f:float;float", '''
def f(x: float, k: float) -> float:
    return x // k + x % k
''', [call(F64, [7.5, -7.5, "inf", "nan"], consts=[(F64, 2.0)]),
      call(F64, [1.0], "raised", consts=[(F64, 0.0)])]),
    EngineModule("engine_bool_lane", "f:bool;bool", '''
def f(x: bool, k: bool) -> int:
    if x and k:
        return 3
    if x or k:
        return 1 if x else 2
    return 0
''', [call(BOOL, [True, False, True], consts=[(BOOL, True)]),
      call(BOOL, [True, False], consts=[(BOOL, False)])]),
    EngineModule("engine_opt_int", "f:int | None", '''
def f(x: int | None) -> int:
    if x is None:
        return -1
    return x + 1
''', [call(I64, [1, 0, 5], valid=[True, False, True], missing_kind=AS_NONE),
      call(I64, [2, 3])]),
    EngineModule("engine_opt_float_ret", "f:float | None", '''
def f(x: float | None) -> float | None:
    if x is None:
        return None
    if x is not None and x > 10.0:
        return None
    return x * 2.0
''', [call(F64, [1.5, 0.0, 20.0, -3.0], valid=[True, False, True, True], missing_kind=AS_NONE)]),
    EngineModule("engine_opt_bool_ret", "f:int", '''
def f(x: int) -> bool | None:
    if x > 0:
        return True
    if x < 0:
        return False
    return None
''', [call(I64, [1, -1, 0, 7])]),
    EngineModule("engine_na_bool", "f:bool | NA", '''
def f(x: bool | None) -> int:
    if x is None:
        return -1
    return 1 if x else 0
''', [call(BOOL, [True, False, True], valid=[True, True, False], missing_kind=AS_PD_NA, expect="raised"),  # bool(pd.NA)
      call(BOOL, [True, False])]),
    EngineModule("engine_mixed_cmp", "f:int;float", '''
def f(x: int, y: float) -> bool:
    return (x < y and x != y) or x == 9007199254740993 or 0.5 < x <= y
''', [call(I64, [1, 3, "int:9007199254740993", -2], consts=[(F64, 2.5)])]),
    EngineModule("engine_shift", "f:int;int", '''
def f(x: int, s: int) -> int:
    return (x >> s) + (1 << s)
''', [call(I64, [1, -8, 1024], consts=[(I64, 3)]),
      call(I64, [1], consts=[(I64, 70)], expect="refused-output"),
      call(I64, [1], "raised", consts=[(I64, -1)])]),                 # negative shift count: ValueError
    EngineModule("engine_float_to_int", "f:float", '''
def f(x: float) -> int:
    return int(x)
''', [call(F64, [2.5, -2.5, 0.0]),
      call(F64, ["nan"], "raised"),                                   # ValueError
      call(F64, ["inf"], "raised"),                                   # OverflowError
      call(F64, [1e19], "refused-output")]),                          # past int64
    EngineModule("engine_int_truediv", "f:int;int", '''
def f(x: int, k: int) -> float:
    return x / k + float(x)
''', [call(I64, [1, -7, "int:9007199254740992"], consts=[(I64, 2)]),
      call(I64, ["int:9007199254740993"], "refused-op", consts=[(I64, 3)]),  # |x| > 2**53: inexact
      call(I64, [1], "raised", consts=[(I64, 0)])]),
    EngineModule("engine_narrow_tags", "f:int", '''
def f(x: int) -> int:
    return x - 1
''', [call("INT8", [-128, 0, 127]), call("UINT8", [0, 255]), call("INT16", [-3]), call("UINT16", [65535]),
      call("INT32", [-(2 ** 31)]), call("UINT32", [2 ** 32 - 1]), call("UINT64", [0, "int:9223372036854775807"]),
      call("UINT64", ["int:9223372036854775808"], "refused-op")]),    # uint64 >= 2**63: no int64 lane
    EngineModule("engine_narrow_float", "f:float", '''
def f(x: float) -> float:
    return x * 0.5
''', [call("FLOAT32", [0.1, -2.0, "nan"]), call(F64, [3.0])]),
    EngineModule("engine_fall_through", "f:int", '''
def f(x: int) -> int:
    if x > 0:
        return 1
    return 0 if x == 0 else -1
''', [call(I64, [3, 0, -3])]),
    EngineModule("engine_raise", "f:int", '''
def f(x: int) -> int:
    if x > 5:
        raise ValueError("too big")
    assert x != -1
    return x * 2
''', [call(I64, [1, 2]), call(I64, [1, 9], "raised"), call(I64, [-1], "raised")]),
    EngineModule("engine_loop", "f:int;int", '''
def f(x: int, n: int) -> int:
    acc = 0
    i = 0
    while i < n:
        acc += x * i
        i += 1
        if acc > 1000:
            break
    for j in range(3):
        acc -= j
    return acc
''', [call(I64, [1, 2, 50], consts=[(I64, 10)]),
      call(I64, ["int:-9223372036854775808"], "refused-output", consts=[(I64, 10)])]),
    EngineModule("engine_math", "f:float", '''
import math


def f(x: float) -> float:
    if math.isnan(x):
        return math.pi
    if x == math.inf:
        return -math.e
    return abs(x) + float(int(x)) + math.tau
''', [call(F64, [4.0, -9.0, "nan", "inf", 0.25])]),
    EngineModule("engine_skip_rows", "f:float", '''
def f(x: float) -> float:
    return x + 1.0
''', [call(F64, [1.0, 2.0, 3.0], valid=[True, False, True], missing_kind=0),  # skipped rows (D-M3-4)
      call(F64, [1.0, "nan"], valid=[True, True], missing_kind=AS_NAN)]),
    EngineModule("engine_unary_bits", "f:int;int", '''
def f(x: int, m: int) -> int:
    return (-x) + (~x & m) + (x | m) + (x ^ m) + abs(x)
''', [call(I64, [0, 5, -6], consts=[(I64, 12)]),
      call(I64, ["int:-9223372036854775808"], "refused-output", consts=[(I64, 1)])]),
]


# ---- the Optional-slot rewrite (engine.rs `Rw`): every slot form the review's differential exercised, on a value
# row (`ok`) and on a None row (CPython's own TypeError -> `raised`, or the None test's branch -> `ok`)
SLOT_FORMS = [
    ("arith", "float | None", "float", "return x + 1.0 + x * x - abs(x) + float(x)"),
    ("isnan", "float | None", "bool", "return math.isnan(x)"),
    ("eq", "float | None", "bool", "return x == 1.5 or x != 2.5 or not (x == 3.5)"),
    ("truth", "float | None", "int", "if x:\n        return 1\n    return 0"),
    ("is_none_or", "float | None", "bool", "return x is None or x < 0.0"),
    ("is_not_none_and", "float | None", "bool", "return x is not None and x > 0.0"),
    ("chain", "float | None", "bool", "return 0.0 < x < 1.0"),
    ("ifexpr_none", "float | None", "float | None", "return None if x is None else x * 1.5"),
    ("return_slot", "float | None", "float | None", "return x"),
    ("const_minus_slot", "float | None", "float", "return 4.0 - x"),
    ("int_slot_ops", "int | None", "int", "if x is None:\n        return 0\n    y = x * 2 - 1\n    if x == 3:\n        return -y\n    return y // 2"),
    ("int_slot_raw", "int | None", "bool", "return x != 4 and x > 1"),
    ("bool_slot", "bool | None", "int", "if x is None:\n        return -1\n    if x and not False:\n        return 2\n    return 0"),
]
for _name, _lane, _ret, _body in SLOT_FORMS:
    _tag = {"float": F64, "int": I64, "bool": BOOL}[_lane.split("|")[0].strip()]
    _vals = {F64: [0.5, 1.5, -2.0], I64: [3, 5, -1], BOOL: [True, False, True]}[_tag]
    # CPython at the None row: these forms return a value (None == 1.5 is False, bool(None) is False, the `is` tests);
    # the rest raise CPython's own TypeError
    _none_ok = _name in ("eq", "truth", "is_none_or", "is_not_none_and", "ifexpr_none", "return_slot", "int_slot_ops",
                         "bool_slot")
    MODULES.append(EngineModule(
        f"engine_slot_{_name}", f"f:{_lane}",
        f"import math\n\n\ndef f(x: {_lane.replace('NA', 'None')}) -> {_ret}:\n    {_body}\n",
        [call(_tag, _vals),
         call(_tag, _vals[:1] + [_vals[0]], "ok" if _none_ok else "raised", valid=[True, False], missing_kind=AS_NONE)]))


# ---- the slot rewrite of every STATEMENT kind (assign / aug / ann / elif / while / for / try / raise / assert / a
# bare return) and the pd.NA equality guard
MODULES += [
    EngineModule("engine_slot_statements", "f:float | None", '''
def f(x: float | None) -> float:
    if x is None:
        return -1.0
    y = x + 0.5
    y = y + x
    z: float = y * 2.0
    if z > 100.0:
        raise ValueError("big")
    elif z < -100.0:
        z = -100.0
    else:
        z -= 1.0
    assert z == z
    n = 0
    while n < 2:
        z = z + x
        n += 1
    for i in range(2):
        z -= x * 0.5
    return z + float(n)
''', [call(F64, [1.5, -2.0, 0.0]), call(F64, [1.0, 2.0], valid=[True, False], missing_kind=AS_NONE),
      call(F64, [99.0], "raised")]),
    EngineModule("engine_try", "f:int", '''
def f(x: int) -> int:
    q = 1
    try:
        if x > 50:
            raise ValueError("q")
        q = x
    except ValueError:
        q = 0
    return q
''', [call(I64, [1, 60, -3])]),
    EngineModule("engine_slot_bare_return", "f:int | None", '''
def f(x: int | None) -> int | None:
    if x is None:
        return
    if x > 5:
        return None
    return -x
''', [call(I64, [1, 9, 3], valid=[True, True, False], missing_kind=AS_NONE)]),
    EngineModule("engine_na_eq", "f:bool | NA", '''
def f(x: bool | None) -> bool:
    return x == True or x != False
''', [call(BOOL, [True, False]),
      call(BOOL, [True, False], "trap", valid=[True, False], missing_kind=AS_PD_NA)]),  # pd.NA == True: na-operation (channel R)
]


# ---- reach-run round 2 (the arms the first full run left unrun): the return-annotation spellings, `None is x`,
# the NaN self-probe and a constant on the left of `==`, `math.isnan` of a plain value, a bare slot statement,
# `pass`, a docstring, a plain return of the slot, and an error module with no message strings (`assert` only)
MODULES += [
    EngineModule("engine_ret_optional_subscript", "f:int", '''
from typing import Optional


def f(x: int) -> Optional[float]:
    if x > 0:
        return x * 0.5
    return None
''', [call(I64, [4, -1])]),
    EngineModule("engine_ret_none_or", "f:int", '''
def f(x: int) -> None | int:
    if x > 0:
        return x
    return None
''', [call(I64, [4, -1])]),
    EngineModule("engine_slot_none_is", "f:float | None", '''
def f(x: float | None) -> bool:
    return None is x or (None is not x and x > 1.0)
''', [call(F64, [0.5, 2.0]), call(F64, [1.0, 2.0], valid=[True, False], missing_kind=AS_NONE)]),
    EngineModule("engine_slot_self_eq", "f:float | None", '''
def f(x: float | None) -> bool:
    return x == x and not (x != x)
''', [call(F64, [0.5, "nan"]), call(F64, [1.0, 2.0], valid=[True, False], missing_kind=AS_NONE)]),
    EngineModule("engine_slot_const_left", "f:float | None", '''
def f(x: float | None) -> bool:
    return 1.5 == x or 2.5 != x
''', [call(F64, [1.5, 2.5]), call(F64, [1.0, 2.0], valid=[True, False], missing_kind=AS_NONE)]),
    EngineModule("engine_slot_isnan_plain", "f:float | None", '''
import math


def f(x: float | None) -> bool:
    if x is None:
        return math.isnan(2.0)
    return math.isnan(x)
''', [call(F64, [0.5, "nan"], valid=[True, False], missing_kind=AS_NONE)]),
    EngineModule("engine_slot_misc_stmts", "f:float | None", '''
def f(x: float | None) -> float:
    """A docstring is inert."""
    pass
    return x
''', [call(F64, [0.5, 2.0]), call(F64, [1.0, 2.0], "trap", valid=[True, False], missing_kind=AS_NONE)]),  # None into a plain return: channel R
    EngineModule("engine_assert_only", "f:int", '''
def f(x: int) -> int:
    assert x > 0
    return x
''', [call(I64, [1, 2]), call(I64, [1, -1], "raised")]),
]


# =========================================================================================== spine M4: K2 rows
# Each K2 program is compiled with `--engine "<fn>@row:<fields>;<constants>"` (the projection's fields, in its
# first-occurrence order) and every call writes one wire column per field (`kcall`), so the K2 arms of `engine.rs`
# -- `project_row` (+ the alias rule), the slot SET of `Rw` (two-slot ==/!=), the N-column batch entry with the
# in-kernel DICT reader (TO-SF4) -- have executed evidence. `expect` pins the OutRecord status every call reaches.
def col(tag, values, *, valid=None, missing_kind=0, dict=None):  # noqa: A002 -- the wire name
    return {"tag": tag, "values": list(values), "valid": valid, "missing_kind": missing_kind, "dict": dict}


def dict_of(tag, values, valid=None):
    return {"tag": tag, "values": list(values), "valid": valid}


def kcall(columns, expect="ok", *, consts=(), n_rows=None):
    return {"columns": list(columns), "n_rows": n_rows, "consts": [list(c) for c in consts], "expect": expect}


DICT = "DICT"
MODULES += [
    # the flagship: a float field (NaN a value) + an object-int `None` slot, an alias of each, isnan, a None return
    EngineModule("engine_k2_clean_row", 'clean_row@row:row["price"]: float;row["qty"]: int | None', '''
import math


def clean_row(row) -> float | None:
    price = row["price"]
    qty = row["qty"]
    if qty is None or math.isnan(price) or price < 0.0:
        return None
    if qty <= 0:
        return 0.0
    return price * qty
''', [kcall([col(F64, [2.5, "nan", 4.0, -1.0, 3.0]),
             col(I64, [3, 2, 0, 5, -1], valid=[True, True, False, True, True], missing_kind=AS_NONE)])]),
    # every key form (str subscript, attribute, int, negative int) + a constant, a keyword call, a nested subscript
    EngineModule("engine_k2_keys", 'f@row:row["a"]: int;row[0]: int;row[-1]: bool;row["b"]: float;int', '''
def h(x: int, y: int = 1) -> int:
    return x * y


def f(row, k: int) -> float:
    t = row.a + h(row[0], k) - (1 if row[-1] else 0)
    return t * row["b"] + float(row.a)
''', [kcall([col(I64, [1, 2]), col(I64, [3, 4]), col(BOOL, [True, False]), col(F64, [0.5, 2.0])],
            consts=[(I64, 2)])]),
    # every statement kind the projection walks (assign / aug / ann / if-elif-else / while / for / try-except with a
    # type / raise / assert / pass / break / continue), a plain-field rebinding (not an alias), a conditional binding
    EngineModule("engine_k2_statements", 'f@row:row["a"]: int;row["b"]: int', '''
def f(row) -> int:
    n = row["a"]
    n = n + 1
    acc = 0
    acc += row["b"]
    z: int = row["a"] * 2
    if row["a"] > 10:
        raise ValueError("big")
    elif row["b"] < 0:
        z = -z
    else:
        pass
    assert row["a"] != -999
    i = 0
    while i < 3:
        i += 1
        if i == row["b"]:
            continue
        if i > 5:
            break
        acc += i
    for j in range(2):
        acc -= j * row["a"]
    try:
        if row["b"] == 7:
            raise ValueError("seven")
        q = row["a"]
    except ValueError:
        q = 0
    if row["b"] > 100:
        m = row["b"]
    else:
        m = 1
    return acc + z + n + q + m
''', [kcall([col(I64, [1, 2, 3]), col(I64, [2, -1, 7])]),
      kcall([col(I64, [20]), col(I64, [0])], "raised")]),
    # the slot SET: two slot fields, `==` / `!=` across them (both kinds guarded first), `is None` on each, truth,
    # an arithmetic operand, return of a slot under an Optional and a plain return, float()/int()/abs()
    EngineModule("engine_k2_two_slots", 'f@row:row["a"]: int | None;row["b"]: int | None', '''
def f(row) -> int | None:
    a = row["a"]
    b = row["b"]
    if a == b:
        return 100
    if a != b and a is None:
        return -1
    if b is None:
        return a
    if not a:
        return int(b) + abs(b)
    return a + b
''', [kcall([col(I64, [1, 0, 0, 2, 0, 5], valid=[True, False, False, True, True, True], missing_kind=AS_NONE),
             col(I64, [1, 0, 3, 0, 4, 6], valid=[True, False, True, False, True, True], missing_kind=AS_NONE)])]),
    EngineModule("engine_k2_two_slots_ne", 'f@row:row["a"]: float | None;row["b"]: float | None', '''
def f(row) -> bool:
    return row["a"] != row["b"]
''', [kcall([col(F64, [1.5, 0.0, 0.0, "nan"], valid=[True, False, False, True], missing_kind=AS_NONE),
             col(F64, [1.5, 0.0, 2.0, "nan"], valid=[True, False, True, True], missing_kind=AS_NONE)])]),
    # pd.NA fields (D-3 b-min): a truth test raises TypeError (raised), an NA operand refuses (channel R: trap),
    # `is None` on NA is False, math.isnan(NA) raises TypeError
    EngineModule("engine_k2_na", 'f@row:row["x"]: float | NA;row["y"]: int', '''
import math


def f(row) -> int:
    if row["x"] is None:
        return -9
    if row["y"] > 5:
        return 1 if row["x"] else 0
    return 1 if math.isnan(row["x"]) else 2
''', [kcall([col(F64, [1.5, "nan"], valid=[True, True], missing_kind=AS_PD_NA), col(I64, [1, 1])]),
      kcall([col(F64, [1.5, 0.0], valid=[True, False], missing_kind=AS_PD_NA), col(I64, [9, 9])], "raised"),
      kcall([col(F64, [0.0], valid=[False], missing_kind=AS_PD_NA), col(I64, [1])], "raised")]),
    EngineModule("engine_k2_na_op", 'f@row:row["x"]: int | NA', '''
def f(row) -> int:
    return row["x"] + 1
''', [kcall([col(I64, [1, 2])]),
      kcall([col(I64, [1, 0], valid=[True, False], missing_kind=AS_PD_NA)], "trap")]),
    # the in-kernel DICT reader: float / int / bool dictionaries, a code-level missing row (AS_NAN_FLOAT), a NULL
    # dictionary value through a VALID code (TO-SF4), an out-of-range code (INTERNAL)
    EngineModule("engine_k2_dict_float", 'f@row:row["c"]: float;row["n"]: int', '''
def f(row) -> float:
    return row["c"] * 2.0 + row["n"]
''', [kcall([col(DICT, [1, 0, 1, 0], valid=[True, True, True, False], missing_kind=AS_NAN,
                 dict=dict_of(F64, [1.5, 4.0])), col(I64, [1, 2, 3, 4])]),
      kcall([col(DICT, [0, 1], missing_kind=AS_NAN, dict=dict_of(F64, [1.5, 4.0], valid=[True, False])),
             col(I64, [0, 0])]),
      kcall([col(DICT, [2], missing_kind=AS_NAN, dict=dict_of(F64, [1.5, 4.0])), col(I64, [0])], "internal")]),
    EngineModule("engine_k2_dict_int_bool", 'f@row:row["c"]: int;row["b"]: bool', '''
def f(row) -> int:
    return row["c"] + (10 if row["b"] else 0)
''', [kcall([col(DICT, [0, 1, 1], dict=dict_of(I64, [7, -3])),
             col(DICT, [1, 0, 1], dict=dict_of(BOOL, [False, True]))])]),
    # narrow / unsigned / float32 field tags in one row, a bool constant, a bool result
    EngineModule("engine_k2_narrow", 'f@row:row["a"]: int;row["b"]: int;row["c"]: float;bool', '''
def f(row, flip: bool) -> bool:
    big = row["a"] + row["b"] > row["c"]
    return big if not flip else not big
''', [kcall([col("INT8", [-1, 100]), col("UINT32", [5, 4294967295]), col("FLOAT32", [0.5, -2.0])],
            consts=[(BOOL, True)]),
      kcall([col("INT16", [3]), col("UINT8", [255]), col(F64, [1e300])], consts=[(BOOL, False)])]),
    # a row kernel that reads no field: the batch has no column, the header carries n_rows
    EngineModule("engine_k2_no_field", 'one@row:int', '''
def one(row, k: int) -> int:
    return k * 2
''', [kcall([], consts=[(I64, 21)], n_rows=3)]),
    # the K2 header / missing-kind INTERNAL arms: a column count that is not the row's, a K2 field with a skipped
    # (NONE_POSSIBLE, validity 0) row, a missing kind the lane cannot hold
    EngineModule("engine_k2_internal", 'f@row:row["a"]: int;row["b"]: float', '''
def f(row) -> float:
    return row["a"] + row["b"]
''', [kcall([col(I64, [1])], "internal"),
      kcall([col(I64, [1, 2], valid=[True, False], missing_kind=0), col(F64, [1.0, 2.0])], "internal"),
      kcall([col(I64, [1, 2], valid=[True, False], missing_kind=AS_NONE), col(F64, [1.0, 2.0])], "internal"),
      kcall([col(I64, [1, 2]), col(F64, [1.0, 2.0], valid=[True, False], missing_kind=AS_NAN)])]),
    # overflow / int `/` past 2**53 / a raise, each naming its row, through two fields
    EngineModule("engine_k2_status", 'f@row:row["b"]: int;row["a"]: int', '''
def f(row) -> float:
    if row["b"] == 0:
        raise ZeroDivisionError("b")
    return (row["a"] * row["a"]) / row["b"]
''', [kcall([col(I64, [2, 1]), col(I64, [3, 4])]),
      kcall([col(I64, [1]), col(I64, ["int:4611686018427387904"])], "refused-output"),
      kcall([col(I64, [3]), col(I64, [94906267])], "refused-op"),
      kcall([col(I64, [1, 0]), col(I64, [1, 2])], "raised")]),
]


# ---- reach round 2 (the M4 dev reach run, `prod_exec.py --only engine`): the sub-arms the first K2 family left
# unrun -- unary `+`, an int `**` literal, an expression statement, a bare `raise` of a class, `None is None`, `is
# None` folded on a plain field, `==` against a negated literal, a comparison chain / negation / `and`-`or` value /
# if-expression over a slot, the `None | T` return spelling, and row keys holding every JSON escape class
MODULES += [
    EngineModule("engine_k2_ops_misc", 'f@row:row["a"]: int;row["s"]: int | None;row["b"]: float', '''
def h(x: int) -> int:
    return x + 1


def f(row) -> None | int:
    a = row["a"]
    s = row["s"]
    h(a)
    if a < -100:
        raise ValueError
    t = +a + a ** 2
    if None is None and row["b"] is not None:
        t += 1
    if s is None:
        return None
    if s == -1:
        return -1
    u = 1 if 0 < s < 10 else 2
    v = -s
    w = (s > 0) and (t > 0)
    z = (s * 2 if s > 5 else 0) + (1 if w else 0)
    return t + u + v + z
''', [kcall([col(I64, [1, 2, 3, 4, 5]), col(I64, [0, 3, -1, 7, 20], valid=[False, True, True, True, True],
                                              missing_kind=AS_NONE), col(F64, [0.5, 1.0, 1.5, 2.0, 2.5])]),
      kcall([col(I64, [-200]), col(I64, [1], missing_kind=AS_NONE), col(F64, [0.0])], "raised")]),
    EngineModule("engine_k2_escaped_keys",
                 'f@row:row["q\\"t"]: int;row["back\\\\slash"]: int;row["nl\\ncr\\rtab\\t"]: int;'
                 'row["bs\\bff\\f"]: int;row["ctl\\u0001"]: int;row["semi;colon]: x"]: int', r"""
def f(row) -> int:
    return row["q\"t"] + row["back\\slash"] + row["nl\ncr\rtab\t"] + row["bs\bff\f"] + row["ctl\x01"] + row["semi;colon]: x"]
""", [kcall([col(I64, [1]), col(I64, [2]), col(I64, [3]), col(I64, [4]), col(I64, [5]), col(I64, [6])])]),
]
MODULES += [
    # engine_check's raise-argument walk: a NON-literal argument of a raised class (`raise ValueError(x)`). The
    # emitter admits that argument only where the exception is caught in the same function and never read (the
    # error channel does not carry it); a raise that leaves the function with it is the keyed refusal `[raise-args]`
    # (`tests/pythscribe/test_prod_exec_engine_family.py::test_a_raise_argument_that_leaves_the_function_is_refused`).
    EngineModule("engine_raise_arg", "f:int", '''
def f(x: int) -> int:
    try:
        if x < 0:
            raise ValueError(x)
    except ValueError:
        return -1
    return x
''', [call(I64, [1, 2]), call(I64, [1, -1]), call(I64, [-7])]),
]
