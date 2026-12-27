"""The probe kernels of `verification/engine_b2_shipped_binding.py` (spine ML L.2, V-L2). One module so the engine compiles each
kernel from its own source; each is run through `engine=wasm` AND through pandas' own `engine="python"`.

Together the probes separate every `C2TypeRepr.Obs` constructor at a row:
  * `kind`  -- 0 a value, 1 a float nan, 2 `None`; `pd.NA` raises TypeError from `math.isnan` (D-3 b-min);
  * `ident` -- the observed value returned as is: an `oint` is an int (an `-> int` lane), an `ofloat` a float
               whose exact 64-bit pattern the result column carries (an `-> float` lane; the other annotation is
               refused, so a wrong int/float observation cannot pass);
  * `half`  -- `x // 2`: int floor division for an `oint`, float for an `ofloat`;
  * `fabs`  -- `math.fabs(x)`: a maths CALL over the observed value (#617): a value converts as CPython's
               `PyFloat_AsDouble` does (a NaN's sign cleared, its payload kept), `None` raises TypeError through the
               engine's missing-value rewrite of a call argument (`Rw::expr`).
The `r*` twins are `DataFrame.apply(axis=1)` row kernels that probe ONLY row `r` (the frame's `i` column), so a
missing value on another row never decides the call's outcome.
"""
import math


def kind(x: float) -> int:
    return 2 if x is None else (1 if math.isnan(x) else 0)


def ident_f(x: float) -> float:
    return x


def ident_i(x: int) -> int:
    return x


def ident_fo(x: float) -> float | None:
    return x


def half_f(x: float) -> float:
    return x // 2


def half_i(x: int) -> int:
    return x // 2


def rkind(row, r: int) -> int:
    if row["i"] == r:
        return 2 if row["x"] is None else (1 if math.isnan(row["x"]) else 0)
    return 9


def rident_f(row, r: int) -> float:
    if row["i"] == r:
        return row["x"]
    return 0.0


def rident_i(row, r: int) -> int:
    if row["i"] == r:
        return row["x"]
    return 0


def rhalf_f(row, r: int) -> float:
    if row["i"] == r:
        return row["x"] // 2
    return 0.0


def rhalf_i(row, r: int) -> int:
    if row["i"] == r:
        return row["x"] // 2
    return 0


def fabs_f(x: float) -> float:
    return math.fabs(x)


def fabs_i(x: int) -> float:
    return math.fabs(x)


def fabs_o(x: float) -> float:
    return math.fabs(x)


def rfabs_f(row, r: int) -> float:
    if row["i"] == r:
        return math.fabs(row["x"])
    return 0.0


def rfabs_i(row, r: int) -> float:
    if row["i"] == r:
        return math.fabs(row["x"])
    return 0.0


def rfabs_o(row, r: int) -> float:
    if row["i"] == r:
        return math.fabs(row["x"])
    return 0.0
