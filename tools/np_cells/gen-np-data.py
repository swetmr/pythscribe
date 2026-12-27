#!/usr/bin/env python
"""#493b Mb1a (requirements §3 D6 "ROOT: the `Np` semantics are GENERATED from NumPy", OB-2): the
generator of `verification/np_cells.json`, THE root authority of the NumPy element cells.

    py -3.14 tools/np_cells/gen-np-data.py --probe     # regenerate from NumPy >= 2 (by hand, like NC23)
    python tools/np_cells/gen-np-data.py --check       # re-verify the header pin (no NumPy needed)

For every key of the CLOSED alphabet (requirements §3 D6 "total, explicit, pinned"), the file records
NumPy's RESULT REPR (keyed on the result's `.dtype`, never `type()` identity: on Windows
`type(np.True_ ** np.int32(3))` is `np.intc`, r9 C7) or an explicit `refuse` row with a reason
(`outside-lattice`, `outside-agreement`, `op-shaped`, `cpython-typeerror`); never an absent key. A
`math.*` row is derived from the VALUES at the probe points (r1 B3, 2026-10-30): an agreement operand's
two views must give the same value, and a row whose views agree only within ±2^53 carries
`"guard": "agreeRefuse-2p53"` (the compiler's `np_math_agree_guard`, checked two-sided). The
alphabet is hard-coded here AND in the compiler (`numrepr_np.rs` `NP_*`), and `test_np_cells_authority.py`
requires the three to agree; the Rust table is checked row by row against the file by the two-sided
differential in `numrepr_np_controls.rs` (a value row the compiler answers differently, or a refuse
row the compiler lowers, is RED; a `crm-pending` / deferred refusal of a value row is the ONLY admitted
asymmetry, and it is enumerated there).

Header (the NC23 pattern): `{"generator", "numpy", "cpython", "rows", "sha256"}` with the sha256 of the
canonical rows object; `--check` recomputes both.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "verification" / "np_cells.json"

# the closed alphabet (requirements §3 D6): identical to `numrepr_np.rs` NP_REPRS / NP_BINARY_OPS / ...
ELEM_REPRS = ["Np(uint8)", "Np(int32)", "Np(int64)", "Np(float32)", "Np(float64)", "Np(bool)",
              "NpAgree(int64)", "NpAgree(float64)", "NpAgree(bool)"]
WEAK_REPRS = ["Int", "Float", "Bool"]
REPRS = ELEM_REPRS + WEAK_REPRS
BINARY_OPS = ["add", "sub", "mul", "truediv", "floordiv", "mod", "pow", "and", "or", "xor", "lshift", "rshift",
              "eq", "ne", "lt", "le", "gt", "ge"]
UNARY_OPS = ["neg", "pos", "invert", "not", "abs", "int", "float", "truth", "index"]
MATH_OPS = ["sqrt", "fabs", "floor", "ceil", "exp", "log", "log2", "log10", "sin", "cos", "tan", "asin",
            "acos", "atan", "atan2", "pow", "hypot"]
STORE_DTYPES = ["uint8", "int32", "int64", "float32", "float64"]

NP_DTYPE = {"Np(uint8)": "uint8", "Np(int32)": "int32", "Np(int64)": "int64", "Np(float32)": "float32",
            "Np(float64)": "float64", "Np(bool)": "bool"}
AGREE_VIEWS = {"NpAgree(int64)": ("Int", "Np(int64)"), "NpAgree(float64)": ("Float", "Np(float64)"),
               "NpAgree(bool)": ("Bool", "Np(bool)")}
AGREE_OF = {frozenset({"Int", "Np(int64)"}): "NpAgree(int64)", frozenset({"Float", "Np(float64)"}): "NpAgree(float64)",
            frozenset({"Bool", "Np(bool)"}): "NpAgree(bool)"}


def key_of(op: str, operands: list[str]) -> str:
    return f"np:{op}({','.join(operands)})"


def alphabet_keys() -> list[str]:
    keys = []
    for op in BINARY_OPS:
        for l in REPRS:
            for r in REPRS:
                if l in ELEM_REPRS or r in ELEM_REPRS:
                    keys.append(key_of(op, [l, r]))
    for op in UNARY_OPS:
        for x in ELEM_REPRS:
            keys.append(key_of(op, [x]))
    for f in MATH_OPS:
        arity = 2 if f in ("atan2", "pow", "hypot") else 1
        if arity == 1:
            for x in ELEM_REPRS:
                keys.append(key_of(f"math.{f}", [x]))
        else:
            for l in REPRS:
                for r in REPRS:
                    if l in ELEM_REPRS or r in ELEM_REPRS:
                        keys.append(key_of(f"math.{f}", [l, r]))
    for d in STORE_DTYPES:
        for x in REPRS:
            keys.append(key_of(f"store[{d}]", [x]))
    return keys


def canonical_rows_bytes(rows: dict) -> bytes:
    return json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha(rows: dict) -> str:
    return hashlib.sha256(canonical_rows_bytes(rows)).hexdigest()


# ------------------------------------------------------------------------------------------------ probe
def _probe():
    import numpy as np
    assert int(np.__version__.split(".")[0]) >= 2, f"NumPy >= 2 (NEP 50) required, got {np.__version__}"

    def sample(repr_: str):
        """Representative VALUES of a repr (a small positive, so no op raises on the value itself)."""
        if repr_ == "Int":
            return [3, 2]
        if repr_ == "Float":
            return [3.5, 2.0]
        if repr_ == "Bool":
            return [True]
        d = NP_DTYPE[repr_]
        if d == "bool":
            return [np.True_]
        return [np.dtype(d).type(3), np.dtype(d).type(2)]

    def repr_of_value(v) -> str | None:
        """The lattice point of a NumPy / Python result, or None (outside the lattice). The NumPy
        scalar test comes FIRST: `np.float64` is a `float` subclass and `np.bool` is not a `bool`."""
        if isinstance(v, np.generic):
            name = v.dtype.name
            if name in ("uint8", "int32", "int64", "float32", "float64", "bool"):
                return f"Np({name})"
            return None
        if isinstance(v, bool):
            return "Bool"
        if isinstance(v, int):
            return "Int"
        if isinstance(v, float):
            return "Float"
        return None

    OPS = {
        "add": lambda a, b: a + b, "sub": lambda a, b: a - b, "mul": lambda a, b: a * b, "truediv": lambda a, b: a / b,
        "floordiv": lambda a, b: a // b, "mod": lambda a, b: a % b, "pow": lambda a, b: a ** b,
        "and": lambda a, b: a & b, "or": lambda a, b: a | b, "xor": lambda a, b: a ^ b,
        "lshift": lambda a, b: a << b, "rshift": lambda a, b: a >> b,
        "eq": lambda a, b: a == b, "ne": lambda a, b: a != b, "lt": lambda a, b: a < b, "le": lambda a, b: a <= b,
        "gt": lambda a, b: a > b, "ge": lambda a, b: a >= b,
    }

    def binary_value(op: str, l: str, r: str):
        """NumPy's result repr of `l op r` over the sample grid (pure points only), or a refuse row."""
        outs = set()
        import warnings
        for a in sample(l):
            for b in sample(r):
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        v = OPS[op](a, b)
                except TypeError:
                    return {"outcome": "refuse", "reason": "cpython-typeerror"}
                except (ValueError, OverflowError, ZeroDivisionError):
                    continue  # a value-dependent raise: not a dtype fact (the loud-kind table owns it)
                rr = repr_of_value(v)
                if rr is None:
                    return {"outcome": "refuse", "reason": "outside-lattice", "numpy_dtype": getattr(getattr(v, "dtype", None), "name", type(v).__name__)}
                outs.add(rr)
        if len(outs) != 1:
            return {"outcome": "refuse", "reason": "outside-lattice", "note": f"result reprs {sorted(outs)}"}
        return {"outcome": "value", "result": outs.pop()}

    # r1 B2: the VALUE points of the agreement check on a binary row. An agreement VIEW is probed at the
    # same numbers as its twin (the Python scalar and the NumPy scalar of one value, position by position);
    # the partner takes points that DISCRIMINATE the conversion lanes below 2^53 (16777217 against a
    # float32 partner at 16777216.0: the weak Python int is cast to float32, `np.int64` promotes to
    # float64; `0.1` against `np.float32(0.1)` likewise). Past 2^53 the views differ by the `agreeRefuse`
    # (c)/(d) guards of the EMITTER (NC-B39 / NC-B50), a value-dependent loud row, not a dtype fact, so no
    # large point is probed here. No zero point either (a zero divisor is the loud-kinds table's).
    # 16777217 rounds DOWN to float32 16777216.0 and 16777219 UP to 16777220.0; 0.1 lies BELOW its float32
    # rounding and 0.7 ABOVE it -- so every ordering (`<`, `<=`, `>`, `>=`) has a point where the two
    # lanes disagree, not only `==` / `!=`
    AGREE_POINTS = {"Int": [3, 2, 16777217, 16777219], "Float": [3.5, 2.0, 0.1, 0.7, 16777216.0], "Bool": [True]}
    PARTNER_POINTS = {
        "Int": [16777217, 16777219, 3], "Float": [0.1, 0.7, 3.5, 16777216.0], "Bool": [True],
        "Np(uint8)": [np.uint8(3), np.uint8(200)], "Np(int32)": [np.int32(16777217), np.int32(3)],
        "Np(int64)": [np.int64(16777217), np.int64(3)],
        "Np(float32)": [np.float32(16777216.0), np.float32(16777220.0), np.float32(0.1), np.float32(0.7), np.float32(3)],
        "Np(float64)": [np.float64(16777216.0), np.float64(16777220.0), np.float64(0.1), np.float64(0.7), np.float64(3)],
        "Np(bool)": [np.True_],
    }

    def agree_view_points(view: str):
        """The probe points of one VIEW of an agreement operand (aligned with its twin's)."""
        if view in ("Int", "Float", "Bool"):
            return AGREE_POINTS[view]
        return [np.dtype(NP_DTYPE[view]).type(p) for p in AGREE_POINTS[{"Np(int64)": "Int", "Np(float64)": "Float", "Np(bool)": "Bool"}[view]]]

    def same_number(a, b) -> bool:
        """The two views' results are the same NUMBER (the Python / NumPy kind of an admitted agreement pair
        may differ: `6` and `np.int64(6)` agree); floats bitwise, NaN = NaN."""
        ra, rb = repr_of_value(a), repr_of_value(b)
        if ra is None or rb is None:
            return ra == rb
        fa = isinstance(a, (float, np.floating)) or ra in ("Float", "Np(float32)", "Np(float64)")
        fb = isinstance(b, (float, np.floating)) or rb in ("Float", "Np(float32)", "Np(float64)")
        if fa != fb:
            return False
        if fa:
            x, y = float(a), float(b)
            if pymath.isnan(x) and pymath.isnan(y):
                return True
            return x == y and pymath.copysign(1.0, x) == pymath.copysign(1.0, y)
        return int(a) == int(b)

    def agree_values_agree(op: str, l: str, r: str) -> bool:
        """r1 B2: every pair of views gives the same VALUE at every probe point (not only the same result
        repr). The point lists of the two views of ONE agreement operand are aligned, so the outcomes pair up
        position by position across view combinations."""
        import itertools
        import warnings

        def points(operand: str, view: str):
            return agree_view_points(view) if operand in AGREE_VIEWS else PARTNER_POINTS[view]

        combos = list(itertools.product(AGREE_VIEWS.get(l, (l,)), AGREE_VIEWS.get(r, (r,))))
        outcomes = []
        for a, b in combos:
            outs = []
            for x, y in itertools.product(points(l, a), points(r, b)):
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        outs.append(("ok", OPS[op](x, y)))
                except Exception as e:  # noqa: BLE001 -- the class is the outcome
                    outs.append(("exc", type(e).__name__))
            outcomes.append(outs)
        first = outcomes[0]
        for outs in outcomes[1:]:
            for (sa, va), (sb, vb) in zip(first, outs):
                if sa != sb or (sa == "ok" and not same_number(va, vb)):
                    return False
        return True

    def binary(op: str, l: str, r: str):
        """The product rule for an agreement operand (requirements §2); pure points probe NumPy. r1 B2: the
        views must agree in VALUE too (`agree_values_agree`), not only in result repr -- a comparison of
        `NpAgree(k)` against `Np(float32)` gives `Np(bool)` on both views but converts on different lanes."""
        if op in ("pow", "lshift", "rshift") and (l in AGREE_VIEWS or r in AGREE_VIEWS):
            return {"outcome": "refuse", "reason": "op-shaped"}
        if l == "NpAgree(bool)" or r == "NpAgree(bool)":
            return {"outcome": "refuse", "reason": "outside-agreement"}
        if l in AGREE_VIEWS or r in AGREE_VIEWS:
            results = []
            for a in AGREE_VIEWS.get(l, (l,)):
                for b in AGREE_VIEWS.get(r, (r,)):
                    if a in ELEM_REPRS or b in ELEM_REPRS:
                        row = binary(op, a, b)
                    else:
                        row = scalar_pair(op, a, b)
                    if row["outcome"] == "refuse":
                        return {"outcome": "refuse", "reason": "outside-agreement", "via": row}
                    if row["result"] not in results:
                        results.append(row["result"])
            if len(results) == 1 or (len(results) == 2 and frozenset(results) in AGREE_OF):
                # the result reprs agree: the views must also agree in VALUE (r1 B2)
                if not agree_values_agree(op, l, r):
                    return {"outcome": "refuse", "reason": "outside-agreement",
                            "note": "the views give different VALUES below 2^53 (conversion lanes differ)"}
                return {"outcome": "value", "result": results[0] if len(results) == 1 else AGREE_OF[frozenset(results)]}
            return {"outcome": "refuse", "reason": "outside-agreement", "views": results}
        return binary_value(op, l, r)

    def scalar_pair(op: str, a: str, b: str):
        """Both views Python scalars: CPython's own result repr (the #493a table's row)."""
        return binary_value(op, a, b)

    UN = {
        "neg": lambda x: -x, "pos": lambda x: +x, "invert": lambda x: ~x, "not": lambda x: not x, "abs": abs,
        "int": int, "float": float, "truth": bool,
        "index": lambda x: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9][x],
    }

    def unary(op: str, x: str):
        if x in AGREE_VIEWS:
            if op in ("not", "truth"):
                return {"outcome": "value", "result": "Bool"}
            if x == "NpAgree(bool)":
                return {"outcome": "refuse", "reason": "outside-agreement"}
            results = []
            for a in AGREE_VIEWS[x]:
                row = unary(op, a) if a in ELEM_REPRS else scalar_unary(op, a)
                if row["outcome"] == "refuse":
                    return {"outcome": "refuse", "reason": "outside-agreement", "via": row}
                if row["result"] not in results:
                    results.append(row["result"])
            if len(results) == 1:
                return {"outcome": "value", "result": results[0]}
            if frozenset(results) in AGREE_OF:
                return {"outcome": "value", "result": AGREE_OF[frozenset(results)]}
            return {"outcome": "refuse", "reason": "outside-agreement", "views": results}
        outs = set()
        for v in sample(x):
            try:
                if op == "index":
                    r = UN[op](v)
                    if isinstance(v, np.bool_):  # a mask, not an index (XU-4 (e)); NumPy 2.5 raises on a list
                        return {"outcome": "refuse", "reason": "cpython-typeerror", "note": "np.bool as an index is a mask"}
                    outs.add("Int")
                    continue
                r = UN[op](v)
            except TypeError:
                return {"outcome": "refuse", "reason": "cpython-typeerror"}
            rr = repr_of_value(r)
            if rr is None:
                return {"outcome": "refuse", "reason": "outside-lattice"}
            outs.add(rr)
        if len(outs) != 1:
            return {"outcome": "refuse", "reason": "outside-lattice", "note": f"result reprs {sorted(outs)}"}
        return {"outcome": "value", "result": outs.pop()}

    def scalar_unary(op: str, x: str):
        outs = set()
        for v in sample(x):
            try:
                r = UN[op](v) if op != "index" else "Int"
            except TypeError:
                return {"outcome": "refuse", "reason": "cpython-typeerror"}
            outs.add(r if isinstance(r, str) else repr_of_value(r))
        return {"outcome": "value", "result": outs.pop()}

    import math as pymath

    MATH1 = {"sqrt": pymath.sqrt, "fabs": pymath.fabs, "floor": pymath.floor, "ceil": pymath.ceil, "exp": pymath.exp,
             "log": pymath.log, "log2": pymath.log2, "log10": pymath.log10, "sin": pymath.sin, "cos": pymath.cos,
             "tan": pymath.tan, "asin": pymath.asin, "acos": pymath.acos, "atan": pymath.atan}
    MATH2 = {"atan2": pymath.atan2, "pow": pymath.pow, "hypot": pymath.hypot}

    def math_sample(repr_: str, f: str):
        """The probe VALUES of a repr for `math.f`: the generic sample, in the function's domain
        (`asin` / `acos` take {0, 1}); every point is exactly representable in every dtype."""
        if f in ("asin", "acos"):
            if repr_ == "Int":
                return [1, 0]
            if repr_ == "Float":
                return [1.0, 0.5]
            if repr_ == "Bool":
                return [True]
            d = NP_DTYPE[repr_]
            return [np.True_] if d == "bool" else [np.dtype(d).type(1), np.dtype(d).type(0)]
        return sample(repr_)

    def math_large(repr_: str):
        """The LARGE points of an agreement VIEW (r1 B3): the integers past 2^53, where CPython's exact
        `int.__floor__` and NumPy's float route of `np.int64` part ways, and floats of the same size."""
        if repr_ == "Int":
            return [2**53 + 1, -(2**53) - 1, 2**62 + 2**38 + 1]
        if repr_ == "Np(int64)":
            return [np.int64(2**53 + 1), np.int64(-(2**53) - 1), np.int64(2**62 + 2**38 + 1)]
        if repr_ == "Float":
            return [2.0**53 + 2.0, -(2.0**53) - 2.0, 1e300]
        if repr_ == "Np(float64)":
            return [np.float64(2.0**53 + 2.0), np.float64(-(2.0**53) - 2.0), np.float64(1e300)]
        return []

    def math_value(f: str, vals: list):
        """`math.f(*vals)`: ("ok", value) or ("exc", class name); a value-dependent domain / range raise is
        NOT a dtype fact (the loud-kind table owns it)."""
        fn = MATH1[f] if f in MATH1 else MATH2[f]
        try:
            return ("ok", fn(*vals))
        except TypeError:
            return ("exc", "TypeError")
        except (ValueError, OverflowError, ZeroDivisionError):
            return ("skip", None)

    def same_value(a, b) -> bool:
        """Two results of the two VIEWS are the same VALUE: same lattice repr and equal (floats bitwise,
        NaN = NaN; ints exactly)."""
        if repr_of_value(a) != repr_of_value(b):
            return False
        if isinstance(a, (float, np.floating)):
            fa, fb = float(a), float(b)
            if pymath.isnan(fa) and pymath.isnan(fb):
                return True
            return fa == fb and pymath.copysign(1.0, fa) == pymath.copysign(1.0, fb)
        return int(a) == int(b)

    def math_row(f: str, args: list[str]):
        """A `math.*` row DERIVED from the values (r1 B3): NumPy / CPython are asked for the result at the
        sample points of every operand; an agreement operand is substituted by its two views (the product
        rule, requirements §2) and the views must agree in VALUE, not only in result repr -- at the small
        points unconditionally (else `outside-agreement`), and at the large points past 2^53 (else the row
        is a value cell ONLY under the `agreeRefuse` 2^53 guard, `"guard": "agreeRefuse-2p53"`). No answer
        here is written by fiat."""
        if any(a == "NpAgree(bool)" for a in args):
            return {"outcome": "refuse", "reason": "outside-agreement"}
        view_sets = [AGREE_VIEWS.get(a, (a,)) for a in args]
        has_agree = any(a in AGREE_VIEWS for a in args)
        # the result repr over every view combination at the small points
        results = set()
        import itertools
        for combo in itertools.product(*view_sets):
            for vals in itertools.product(*(math_sample(v, f) for v in combo)):
                st, out = math_value(f, list(vals))
                if st == "exc":
                    return {"outcome": "refuse", "reason": "cpython-typeerror"}
                if st == "skip":
                    continue
                rr = repr_of_value(out)
                if rr is None:
                    return {"outcome": "refuse", "reason": "outside-lattice"}
                results.add(rr)
        if len(results) != 1:
            return {"outcome": "refuse", "reason": "outside-lattice", "note": f"result reprs {sorted(results)}"}
        row = {"outcome": "value", "result": results.pop()}
        if not has_agree:
            return row
        # the agreement VALUE check: the views must give the same value at every shared point. The two
        # views of an agreement operand are probed at the SAME numbers (`view_points`: the Python view's
        # value and its NumPy-scalar twin, position by position), so the outcome lists pair up.
        def view_points(v: str, large: bool):
            if v in ("Int", "Np(int64)"):
                pts = math_large("Int") if large else ([1, 0] if f in ("asin", "acos") else [3, 2])
                return pts if v == "Int" else [np.int64(p) for p in pts]
            if v in ("Float", "Np(float64)"):
                pts = math_large("Float") if large else ([1.0, 0.5] if f in ("asin", "acos") else [3.5, 2.0])
                return pts if v == "Float" else [np.float64(p) for p in pts]
            if v in ("Bool", "Np(bool)"):
                return [True] if v == "Bool" else [np.True_]
            return math_sample(v, f)

        def view_values(large: bool):
            per_view = []
            for combo in itertools.product(*view_sets):
                pts = [view_points(v, large) for v in combo]
                outs = []
                for vals in itertools.product(*pts):
                    outs.append(math_value(f, list(vals)))
                per_view.append(outs)
            return per_view
        small = view_values(False)
        for outs in small[1:]:
            for (sa, va), (sb, vb) in zip(small[0], outs):
                if sa != sb or (sa == "ok" and not same_value(va, vb)):
                    return {"outcome": "refuse", "reason": "outside-agreement",
                            "note": "the views give different values at the small points"}
        large = view_values(True)
        for outs in large[1:]:
            for (sa, va), (sb, vb) in zip(large[0], outs):
                if sa != sb or (sa == "ok" and not same_value(va, vb)):
                    row["guard"] = "agreeRefuse-2p53"
                    row["note"] = "the views differ past 2^53 (CPython floors the int exactly; np.int64 rounds through float)"
                    return row
        return row

    STORE_SAMPLE = {"Int": [3, 300, -1, 2**40, 2**62 + 2**38 + 1], "Float": [3.5, 300.5, -1.5, 1e19, float("nan")],
                    "Bool": [True, False]}

    def store_view_value(d: str, v):
        arr = np.zeros(1, dtype=d)
        try:
            with __import__("warnings").catch_warnings():
                __import__("warnings").simplefilter("ignore")
                arr[0] = v
        except Exception as e:  # noqa: BLE001 -- the exception class is the outcome
            return ("exc", type(e).__name__)
        return ("ok", arr.tobytes())

    def store_row(d: str, x: str):
        """A store row (requirements §2 "Agreement stores", §3 D6): the result is the destination's
        `Np(d)`; an agreement value is admitted ONLY where the spec says (int64 -> int64 / float64,
        float64 -> float64). r1: every ADMITTED agreement row is additionally checked value-sound here --
        the two views store the same bytes (or raise the same class) at every sample point, the
        double-rounding integer included -- so an unsound admission cannot be written by fiat. A
        conservative refusal needs no such check (it is always safe)."""
        if x in AGREE_VIEWS:
            admitted = (x == "NpAgree(int64)" and d in ("int64", "float64")) or (x == "NpAgree(float64)" and d == "float64")
            if not admitted:
                return {"outcome": "refuse", "reason": "outside-agreement"}
            pv, nv = AGREE_VIEWS[x]
            for v in STORE_SAMPLE[pv]:
                if pv == "Int" and d == "int64" and not -(2**63) <= v < 2**63:
                    continue
                nvv = np.dtype(NP_DTYPE[nv]).type(v)
                a, b = store_view_value(d, v), store_view_value(d, nvv)
                assert a == b, f"store[{d}] <- {x}: the views disagree at {v!r}: {a} vs {b} (an unsound admission)"
            return {"outcome": "value", "result": f"Np({d})"}
        return {"outcome": "value", "result": f"Np({d})"}

    rows = {}
    for k in alphabet_keys():
        head, inner = k[3:].split("(", 1)
        operands = inner[:-1].split(",")
        if head.startswith("math."):
            rows[k] = math_row(head[5:], operands)
        elif head.startswith("store["):
            rows[k] = store_row(head[6:-1], operands[0])
        elif len(operands) == 2:
            rows[k] = binary(head, operands[0], operands[1])
        else:
            rows[k] = unary(head, operands[0])
    header = {
        "generator": "py -3.14 tools/np_cells/gen-np-data.py --probe",
        "numpy": np.__version__,
        "cpython": platform.python_version(),
        "rows": len(rows),
        "sha256": sha(rows),
    }
    OUT.write_text(json.dumps({"header": header, "rows": rows}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {OUT}: {len(rows)} rows, sha256 {header['sha256']}")


def check() -> int:
    data = json.loads(OUT.read_text(encoding="utf-8"))
    rows, header = data["rows"], data["header"]
    keys = alphabet_keys()
    problems = []
    if set(rows) != set(keys):
        missing = sorted(set(keys) - set(rows))[:5]
        extra = sorted(set(rows) - set(keys))[:5]
        problems.append(f"the file's key set differs from the closed alphabet (missing {missing}..., extra {extra}...)")
    if header["rows"] != len(rows) or header["rows"] != len(keys):
        problems.append(f"header rows {header['rows']} != {len(rows)} rows != alphabet {len(keys)}")
    if header["sha256"] != sha(rows):
        problems.append("header sha256 does not match the canonical rows")
    for k, r in rows.items():
        if r.get("outcome") not in ("value", "refuse") or (r["outcome"] == "value" and r.get("result") not in REPRS):
            problems.append(f"malformed row {k}: {r}")
            break
        if "guard" in r and (r["outcome"] != "value" or r["guard"] != "agreeRefuse-2p53" or not k.startswith("np:math.")):
            problems.append(f"malformed guard on {k}: {r}")
            break
    for p in problems:
        print("np_cells.json:", p)
    return 1 if problems else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if a.probe:
        _probe()
    if a.check or not a.probe:
        return check()
    return 0


if __name__ == "__main__":
    sys.exit(main())
