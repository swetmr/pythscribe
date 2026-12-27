"""#493b validation V4 -- the NEP 50 ELEMENT property-based test (plan scope 1.2; opus r1 S2), through the SHIPPED
paths, against live NumPy >= 2 (CPython + NumPy running the SAME generated kernel is the oracle).

Hypothesis draws BATCHES of element kernels over the five dtypes x the weak Python scalars x the admitted ops:
  * binary arithmetic (`+ - * / // % & | ^ << >>`) and EVERY comparison (`== != < <= > >=`) between two elements
    of any two dtypes, and between an element and a weak Python int / float / bool (out-of-range weak ints included);
  * comparisons in `if` / `while` / if-expression positions;
  * unary `-`, `abs`, `int()`, `float()`, `math.floor` / `math.ceil` / `math.sqrt` / `math.fabs` on elements;
  * stores of element / weak-scalar results into an out-buffer of every dtype;
  * AGREEMENT accumulators (`s = n; for i in range(m): s = s + a[i]`, m in {0, 1, 2}: the Python-scalar and the
    NumPy-scalar path) followed by a comparison / arithmetic op against an element or a weak scalar, by
    `math.floor` / `math.ceil` / `int` / `abs`, and by `/`, around 2^24 and 2^53; the accumulator is a fresh `s = n`
    OR the parameter `n` itself (r2 S2: `s = n` masked the parameter-entry join);
  * (r2, codex 2026-10-30) chained comparisons with an element as the captured middle operand (`0 < a[0] == 0.1`),
    a parameter rebound to an element on one path (`if flag > 0: n = a[0]`, `n += a[0]`) and a `for` target rebinding
    an element local, helper-call chains 1..8 deep plus a recursion and a mutual recursion returning an element, 2-D
    tuple / nested indexing with int / negative / out-of-range / float / bool axes (load and store), composed element
    arithmetic, integer `**`, inversion / negation / `not`, and explicit NaN / +-inf inputs in the float pools;
  * (r3, codex 2026-10-30) a MUTATING helper (`out[0] = 7; return a[0]`) as the right operand of an outer operator
    whose left operand carries a conversion check (`n + h(a, out)` with an out-of-range weak `n`: CPython stores,
    THEN raises), the right operand raising first (`n + a[5]`: IndexError, never the left's OverflowError), and the
    int64 edge rows of `%` / `//` / `<<` / `>>` (`i64Min % -1`, `0 << 64`, negative counts, the wraps).
Each batch is ONE module: compiled ONCE by the shipped `pythscribe.build.build_kernel` (the `@wasm` pipeline:
`pyths compile --target js+wasm` + splice + the ABI check), then every admitted kernel is called on
  (a) the pip lane: `ServerKernel` under wasmtime (the `@wasm` server path's marshaller + settle), and
  (b) the js+wasm glue lane: the emitted `<name>.js` under Node (`_v4_node_runner.mjs`, one process per batch),
and the VALUE (not only the result type) is compared with the oracle: Python/NumPy scalars by exact value (floats
bitwise, NaN = NaN), exceptions by class, write-backs byte for byte ON BOTH THE VALUE AND THE EXCEPTION PATH (r3
codex S5: the settlement writes the buffers back and then raises, on pip and on the glue, so a mutation CPython
performed before raising must be in the caller's buffer). A compile-time refusal is recorded (the pip fallback is
exact by construction; the glue excludes it per OS-4) and counted, never compared. A channel-R refusal at run time
(`WasmRefused` / the glue's refused disposition) is LOUD (OD5(a)) -- and, in every single-operator family (r3 S5),
it is VALIDATED against the loud predicate of requirements §2 (`npIntZeroDiv`, `np64Wrap`, `npF64ZeroDiv` /
`f32ZeroDiv`, `np64PowOverflow`, `np64ShiftWrap`, and `agreeRefuse` (a)-(c) for the agreement accumulators) computed
from the INPUT values and NumPy's outcome: a refusal where no loud row holds is an OVER-REFUSAL and a failure
(`i64Min % -1`, `0 << 64` on the pre-r3 binary); a refusal inside a composed expression is counted unchecked.
Anything else that differs is a FAILURE naming the kernel, the family, the inputs and both values.

Bounded: `PYTHS_V4_BATCHES` batches (default 4) x `PYTHS_V4_BATCH` kernels (default 60; hard cap 2000 cases per
batch), every child capped at 60 s. `PYTHS_V4_SEED` reproduces a run; `PYTHSCRIBE_PYTHS` points the SAME test at
another compiler binary (the pre-fix 009acdde binary is the "mutant" run recorded in
`specs/23-09-26-lib-493b-array-numeric-repr/evidence/mb1a-r1-witnesses.md`: the B1 / B2 / B3 families go RED).

Paired NEGATIVE control (`test_v4_false_oracle_is_red`): the SAME harness with the oracle replaced by a
Python-scalar oracle (`a[i]` read as `int(a[i])` / `float(a[i])`, the semantics the frozen arm computed) must
report mismatches on a seeded batch -- a harness whose oracle agreed with the bug would be caught here.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from conftest import gate, gate_import, gate_node

gate_import("numpy")
import numpy as np  # noqa: E402

gate(int(np.__version__.split(".")[0]) >= 2, "NumPy >= 2 (NEP 50) is a hard precondition of the element oracle")
hypothesis = pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, Phase, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from pythscribe.build import BuildError, build_kernel, find_pyths  # noqa: E402
from pythscribe.runtime import ServerKernel, WasmRefused, wasmtime_available  # noqa: E402

_RUNNER = Path(__file__).with_name("_v4_node_runner.mjs")
BATCHES = int(os.environ.get("PYTHS_V4_BATCHES", "4"))
BATCH = min(int(os.environ.get("PYTHS_V4_BATCH", "60")), 2000)
CHILD_TIMEOUT = 60
SEED = int(os.environ["PYTHS_V4_SEED"]) if os.environ.get("PYTHS_V4_SEED") else None

DTYPES = ["uint8", "int32", "int64", "float32", "float64"]
NPT = {"uint8": np.uint8, "int32": np.int32, "int64": np.int64, "float32": np.float32, "float64": np.float64}
CTOR = {"uint8": "Uint8Array", "int32": "Int32Array", "int64": "BigInt64Array", "float32": "Float32Array", "float64": "Float64Array"}
ELEM_POOL = {
    "uint8": [0, 1, 2, 3, 5, 100, 128, 200, 254, 255],
    "int32": [0, 1, -1, 3, 7, 70000, -70000, 16777217, 16777219, 2**31 - 1, -(2**31), -4],
    "int64": [0, 1, -1, 3, 16777217, 16777219, 2**53 - 1, 2**53, 2**53 + 1, -(2**53) - 1, 2**62, 2**62 + 2**38 + 1, -(2**63), 2**63 - 1, -8],
    "float32": [0.0, 1.0, 0.1, 0.2, 0.7, 1.1, 1.3, 3.5, 16777216.0, 16777220.0, 1e30, -2.5, 0.5,
                float("nan"), float("inf"), -float("inf")],
    "float64": [0.0, 1.0, 0.1, 2.7, 3.5, 16777217.0, 9007199254740992.0, 1e19, 1e300, -0.0, 0.5, -7.0,
                float("nan"), float("inf"), -float("inf")],
}
WEAK_INT = [0, 1, -1, 2, 3, 7, 10, 255, 256, 300, -300, 16777217, 16777219, 2**24, 2**31 - 1, 2**31, -(2**31),
            2**53 - 1, 2**53, 2**53 + 1, -(2**53) - 1, 2**62 + 2**38 + 1, 9007199791611905]
WEAK_FLOAT = [0.0, 0.1, 0.5, 0.7, 1.0, 1.5, -2.5, 3.5, 16777216.0, 16777217.0, 9007199254740992.0, 1e300, -0.0,
              float("nan"), float("inf"), -float("inf")]
ARITH = ["+", "-", "*", "/", "//", "%", "&", "|", "^", "<<", ">>"]
CMP = ["==", "!=", "<", "<=", ">", ">="]


def _ret_for(d1: str, d2: str | None, op: str) -> str:
    if op in CMP:
        return "bool"
    if op == "/":
        return "float"
    f = d1.startswith("float") or (d2 is not None and d2.startswith("float"))
    return "float" if f else "int"


# ------------------------------------------------------------------------------------------------ the generator
# a case: (family, source lines of one kernel body given the name, the argument factory spec)
def _case_strategy():
    dt = st.sampled_from(DTYPES)
    weak_int = st.sampled_from(WEAK_INT) | st.integers(-1000, 1000)
    weak_float = st.sampled_from(WEAK_FLOAT) | st.floats(-1e6, 1e6, allow_nan=False, allow_infinity=False)

    @st.composite
    def elem_elem(draw):
        d1, d2 = draw(dt), draw(dt)
        op = draw(st.sampled_from(ARITH + CMP))
        v1, v2 = draw(st.sampled_from(ELEM_POOL[d1])), draw(st.sampled_from(ELEM_POOL[d2]))
        b1 = op in CMP and {d1, d2} >= {"float32"} and (d1.startswith("int") or d2.startswith("int"))
        if b1 and draw(st.booleans()):
            # the LANE-DISCRIMINATING pairs (r1 B1): an int that is not an f32 value against the f32 it rounds
            # to -- on the f32 lane they compare equal, in float64 (NumPy's lane) they do not
            iv, fv = draw(st.sampled_from([(16777217, 16777216.0), (16777219, 16777220.0), (16777217, 16777218.0)]))
            v1, v2 = (fv, iv) if d1 == "float32" else (iv, fv)
        fam = "B1-cmp-f32-int" if b1 else ("cmp-elem" if op in CMP else "arith-elem")
        form = draw(st.sampled_from(["return", "if", "ifexpr", "while"])) if op in CMP else "return"
        ret = _ret_for(d1, d2, op)
        if form == "return":
            body = f"    return a[0] {op} b[0]\n"
        elif form == "if":
            ret, body = "int", f"    if a[0] {op} b[0]:\n        return 1\n    return 0\n"
        elif form == "ifexpr":
            ret, body = "int", f"    return 1 if a[0] {op} b[0] else 0\n"
        else:
            ret, body = "int", f"    c = 0\n    while a[0] {op} b[0] and c < 3:\n        c = c + 1\n    return c\n"
        return (fam, f"def NAME(a: Array[{d1}, 1], b: Array[{d2}, 1]) -> {ret}:\n{body}",
                [("arr", d1, [v1]), ("arr", d2, [v2])], [])

    @st.composite
    def elem_weak(draw):
        d1 = draw(dt)
        op = draw(st.sampled_from(ARITH + CMP))
        kind = draw(st.sampled_from(["int", "float", "bool"]))
        if kind == "int":
            w = draw(weak_int)
        elif kind == "float":
            w = draw(weak_float)
        else:
            w = draw(st.booleans())
        v1 = draw(st.sampled_from(ELEM_POOL[d1]))
        ret = _ret_for(d1, "float64" if kind == "float" else None, op)
        if op in CMP:
            ret = "bool"
        if kind == "bool" and op not in CMP and ret == "int":
            ret = "int"
        flip = draw(st.booleans())
        expr = f"n {op} a[0]" if flip else f"a[0] {op} n"
        ann = {"int": "int", "float": "float", "bool": "bool"}[kind]
        return (("cmp-weak" if op in CMP else "arith-weak"), f"def NAME(a: Array[{d1}, 1], n: {ann}) -> {ret}:\n    return {expr}\n",
                [("arr", d1, [v1]), ("scalar", kind, w)], [])

    @st.composite
    def unary_math(draw):
        d1 = draw(dt)
        f = draw(st.sampled_from(["-a[0]", "abs(a[0])", "int(a[0])", "float(a[0])", "math.floor(a[0])", "math.ceil(a[0])", "math.sqrt(a[0])", "math.fabs(a[0])"]))
        v1 = draw(st.sampled_from(ELEM_POOL[d1]))
        ret = "float" if (f.startswith("float") or f.startswith("math.sqrt") or f.startswith("math.fabs") or (d1.startswith("float") and f in ("-a[0]", "abs(a[0])"))) else "int"
        return ("unary-math", f"def NAME(a: Array[{d1}, 1]) -> {ret}:\n    return {f}\n", [("arr", d1, [v1])], [])

    @st.composite
    def store(draw):
        d1, d2 = draw(dt), draw(dt)
        op = draw(st.sampled_from(["+", "-", "*", "/", "//", "%"]))
        kind = draw(st.sampled_from(["elem", "int", "float"]))
        v1 = draw(st.sampled_from(ELEM_POOL[d1]))
        if kind == "elem":
            expr, args = f"a[0] {op} a[1]", [("arr", d1, [v1, draw(st.sampled_from(ELEM_POOL[d1]))]), ("arr", d2, [0])]
            sig = f"def NAME(a: Array[{d1}, 1], out: Array[{d2}, 1]) -> int:\n"
        else:
            w = draw(weak_int) if kind == "int" else draw(weak_float)
            expr, args = f"a[0] {op} n", [("arr", d1, [v1]), ("arr", d2, [0]), ("scalar", kind, w)]
            sig = f"def NAME(a: Array[{d1}, 1], out: Array[{d2}, 1], n: {kind}) -> int:\n"
        return ("store", sig + f"    out[0] = {expr}\n    return 0\n", args, [1])

    @st.composite
    def accumulator(draw):
        k = draw(st.sampled_from(["int64", "float64"]))
        m = draw(st.sampled_from([0, 1, 2]))
        start = draw(st.sampled_from([3, 7, 16777217, 16777219, 2**53 - 1, 2**53, 2**53 + 1, -(2**53) - 1])) if k == "int64" else draw(st.sampled_from([0.1, 0.7, 3.5, 2.0**53 + 2.0, 1e300]))
        elems = [draw(st.sampled_from([0, 1, -1, 3])) if k == "int64" else draw(st.sampled_from([0.0, 1.0, 0.5])) for _ in range(2)]
        tail = draw(st.sampled_from(["cmp-elem", "cmp-elem", "cmp-weak", "arith-elem", "arith-weak", "math", "math", "div"]))
        ann = "int" if k == "int64" else "float"
        # r2 S2: the accumulator is a fresh local `s = n` OR the parameter `n` itself (its ENTRY value joins)
        direct = draw(st.booleans())
        s = "n" if direct else "s"
        head = (f"    for i in range(m):\n        n = n + a[i]\n" if direct
                else f"    s = n\n    for i in range(m):\n        s = s + a[i]\n")
        if tail == "cmp-elem":
            d2 = draw(dt)
            op = draw(st.sampled_from(CMP))
            v2 = draw(st.sampled_from(ELEM_POOL[d2]))
            if d2 == "float32" and draw(st.booleans()):
                # the r1 B2 witnesses: the agreement start against the f32 it is cast to (the Python view, m = 0)
                # vs the float64 promotion (the NumPy view, m >= 1); zero elements keep `s` at the start
                if k == "int64":
                    start, v2 = draw(st.sampled_from([(16777217, 16777216.0), (16777219, 16777220.0)]))
                else:
                    start, v2 = draw(st.sampled_from([(0.1, 0.1), (0.7, 0.7)]))
                elems = [0, 0] if k == "int64" else [0.0, 0.0]
            fam = "B2-acc-cmp-f32" if d2 == "float32" else "acc-cmp-elem"
            return (fam, f"def NAME(a: Array[{k}, 1], f: Array[{d2}, 1], n: {ann}, m: int) -> bool:\n{head}    return {s} {op} f[0]\n",
                    [("arr", k, elems), ("arr", d2, [v2]), ("scalar", ann, start), ("scalar", "int", m)], [])
        if tail == "cmp-weak":
            op = draw(st.sampled_from(CMP))
            kind = draw(st.sampled_from(["int", "float"]))
            w = draw(weak_int) if kind == "int" else draw(weak_float)
            return ("acc-cmp-weak", f"def NAME(a: Array[{k}, 1], n: {ann}, m: int, w: {kind}) -> bool:\n{head}    return {s} {op} w\n",
                    [("arr", k, elems), ("scalar", ann, start), ("scalar", "int", m), ("scalar", kind, w)], [])
        if tail == "arith-elem":
            d2 = draw(dt)
            op = draw(st.sampled_from(["+", "-", "*"]))
            v2 = draw(st.sampled_from(ELEM_POOL[d2]))
            ret = "float" if (k == "float64" or d2.startswith("float")) else "int"
            return ("acc-arith-elem", f"def NAME(a: Array[{k}, 1], f: Array[{d2}, 1], n: {ann}, m: int) -> {ret}:\n{head}    return {s} {op} f[0]\n",
                    [("arr", k, elems), ("arr", d2, [v2]), ("scalar", ann, start), ("scalar", "int", m)], [])
        if tail == "arith-weak":
            op = draw(st.sampled_from(["+", "-", "*", "//", "%"]))
            w = draw(st.sampled_from([1, 2, 3, 7, -3, 300]))
            return ("acc-arith-weak", f"def NAME(a: Array[{k}, 1], n: {ann}, m: int, w: int) -> {ann}:\n{head}    return {s} {op} w\n",
                    [("arr", k, elems), ("scalar", ann, start), ("scalar", "int", m), ("scalar", "int", w)], [])
        if tail == "math":
            f = draw(st.sampled_from([f"math.floor({s})", f"math.ceil({s})", f"int({s})", f"abs({s})"]))
            fam = "B3-acc-floor" if f.startswith("math") and k == "int64" else "acc-math"
            if fam == "B3-acc-floor" and draw(st.booleans()):
                # the r1 B3 witnesses: past 2^53 the Python view floors exactly (m = 0), the NumPy view rounds
                start = draw(st.sampled_from([2**53 + 1, -(2**53) - 1, 2**53 + 3]))
                elems = [0, 2]
            return (fam, f"def NAME(a: Array[{k}, 1], n: {ann}, m: int) -> int:\n{head}    return {f}\n",
                    [("arr", k, elems), ("scalar", ann, start), ("scalar", "int", m)], [])
        return ("acc-div", f"def NAME(a: Array[{k}, 1], n: {ann}, m: int) -> float:\n{head}    return {s} / 3\n",
                [("arr", k, elems), ("scalar", ann, start), ("scalar", "int", m)], [])

    # ---------------------------------------------------------------- the r2 (codex 2026-10-30) families
    @st.composite
    def chain_cmp(draw):
        # r2 B2: a chained comparison whose middle operand is an element (captured into a chain slot)
        d1 = draw(dt)
        form = draw(st.sampled_from(["lit", "weak", "elem3", "arith"]))
        v1 = draw(st.sampled_from(ELEM_POOL[d1]))
        if d1 == "float32" and draw(st.booleans()):
            # the r2 B2 witness: the weak float converts to float32 for the second link
            v1, w = draw(st.sampled_from([(0.1, 0.1), (0.2, 0.2), (0.7, 0.7), (16777216.0, 16777217)]))
        else:
            w = draw(weak_float) if d1.startswith("float") else draw(weak_int)
        wann = "float" if isinstance(w, float) else "int"
        if form == "lit":
            sig, body, args = f"def NAME(a: Array[{d1}, 1]) -> bool:\n", f"    return 0 < a[0] == {w!r}\n", [("arr", d1, [v1])]
            if isinstance(w, float) and not math.isfinite(w):
                body = f"    return 0 < a[0] == float({str(w)!r})\n"
        elif form == "weak":
            sig, body = f"def NAME(a: Array[{d1}, 1], w: {wann}) -> bool:\n", "    return 0 < a[0] == w\n"
            args = [("arr", d1, [v1]), ("scalar", wann, w)]
        elif form == "elem3":
            d2 = draw(dt)
            v2 = draw(st.sampled_from(ELEM_POOL[d2]))
            op1, op2 = draw(st.sampled_from(CMP)), draw(st.sampled_from(CMP))
            sig, body = f"def NAME(a: Array[{d1}, 1], b: Array[{d2}, 1], w: {wann}) -> bool:\n", f"    return w {op1} a[0] {op2} b[0]\n"
            args = [("arr", d1, [v1]), ("arr", d2, [v2]), ("scalar", wann, w)]
        else:
            op = draw(st.sampled_from(["+", "-", "*"]))
            v2 = draw(st.sampled_from(ELEM_POOL[d1]))
            sig, body = f"def NAME(a: Array[{d1}, 1], w: {wann}) -> bool:\n", f"    return 0 < a[0] {op} a[1] < w\n"
            args = [("arr", d1, [v1, v2]), ("scalar", wann, w)]
        return ("B2-chain-cmp", sig + body, args, [])

    @st.composite
    def rebind(draw):
        # r2 B1: a parameter rebound to an element on one path, an augmented rebinding, a `for` target rebinding an
        # element local. uint8 / int32 / float32: refused (the join is Mixed); int64 / float64: the agreement join
        d1 = draw(dt)
        v1 = draw(st.sampled_from(ELEM_POOL[d1]))
        kind = draw(st.sampled_from(["param", "param", "param-aug", "loop-range"]))
        ann = "float" if d1.startswith("float") else "int"
        w = draw(st.sampled_from([0.1, 0.5, 2.0])) if ann == "float" else draw(st.sampled_from([1, 7, 100, 300]))
        n0 = draw(st.sampled_from([0.0, 0.2, 1e300])) if ann == "float" else draw(st.sampled_from([0, 1, 200, 2**40]))
        if kind == "param":
            flag = draw(st.sampled_from([0, 1]))
            src = f"def NAME(a: Array[{d1}, 1], n: {ann}, flag: int) -> {ann}:\n    if flag > 0:\n        n = a[0]\n    return n + {w!r}\n"
            return ("B1-param-rebind", src, [("arr", d1, [v1]), ("scalar", ann, n0), ("scalar", "int", flag)], [])
        if kind == "param-aug":
            src = f"def NAME(a: Array[{d1}, 1], n: {ann}) -> {ann}:\n    n += a[0]\n    return n + {w!r}\n"
            return ("B1-param-rebind", src, [("arr", d1, [v1]), ("scalar", ann, n0)], [])
        lo = draw(st.sampled_from([0, 200, 2**40]))
        src = f"def NAME(a: Array[{d1}, 1]) -> {ann}:\n    i = a[0]\n    for i in range({lo}, {lo + 1}):\n        pass\n    return i + {w!r}\n"
        return ("B1-loop-rebind", src, [("arr", d1, [v1])], [])

    @st.composite
    def helper_chain(draw):
        # r2 B3: an element returned through a chain of 1..8 compiled helpers, a recursion or a mutual recursion
        d1 = draw(dt)
        v1, v2 = draw(st.sampled_from(ELEM_POOL[d1])), draw(st.sampled_from(ELEM_POOL[d1]))
        ann = "float" if d1.startswith("float") else "int"
        w = draw(st.sampled_from([0.1, 0.5, 250.0])) if ann == "float" else draw(st.sampled_from([1, 100, 250, 300]))
        kind = draw(st.sampled_from(["chain", "chain", "rec", "mutual"]))
        if kind == "chain":
            k = draw(st.integers(1, 8))
            defs = []
            for j in range(1, k + 1):
                body = "return a[0]" if j == k else f"return NAME_h{j + 1}(a)"
                defs.append(f"def NAME_h{j}(a: Array[{d1}, 1]) -> {ann}:\n    {body}\n")
            src = "\n".join(defs) + f"\ndef NAME(a: Array[{d1}, 1]) -> {ann}:\n    return NAME_h1(a) + {w!r}\n"
        elif kind == "rec":
            src = (f"def NAME_r(a: Array[{d1}, 1], n: int) -> {ann}:\n    if n == 0:\n        return a[0]\n    return NAME_r(a, n - 1)\n\n"
                   f"def NAME(a: Array[{d1}, 1]) -> {ann}:\n    return NAME_r(a, 3) + {w!r}\n")
        else:
            src = (f"def NAME_g(a: Array[{d1}, 1], n: int) -> {ann}:\n    if n == 0:\n        return a[0]\n    return NAME_m(a, n - 1)\n\n"
                   f"def NAME_m(a: Array[{d1}, 1], n: int) -> {ann}:\n    if n == 0:\n        return a[1]\n    return NAME_g(a, n - 1)\n\n"
                   f"def NAME(a: Array[{d1}, 1]) -> {ann}:\n    return NAME_g(a, 3) + {w!r}\n")
        return ("B3-helper-chain", src, [("arr", d1, [v1, v2])], [])

    @st.composite
    def index2d(draw):
        # r2 S1: 2-D tuple / nested indexing with int / negative / out-of-range / float / bool axes, load and store
        d1 = draw(dt)
        vals = [draw(st.sampled_from(ELEM_POOL[d1])) for _ in range(4)]
        axes = ["0", "1", "-1", "2", "0.5", "True"]
        i, j = draw(st.sampled_from(axes)), draw(st.sampled_from(axes))
        form = draw(st.sampled_from(["tuple", "tuple", "nested", "store"]))
        ret = "float" if d1.startswith("float") else "int"
        if form == "tuple":
            return ("S1-index-2d", f"def NAME(a: Array[{d1}, 2]) -> {ret}:\n    return a[{i}, {j}]\n", [("arr2", d1, vals)], [])
        if form == "nested":
            return ("S1-index-2d", f"def NAME(a: Array[{d1}, 2]) -> {ret}:\n    return a[{i}][{j}]\n", [("arr2", d1, vals)], [])
        w = draw(st.sampled_from([7.5, 0.1])) if ret == "float" else draw(st.sampled_from([7, 99, 300]))
        return ("S1-index-2d", f"def NAME(a: Array[{d1}, 2]) -> int:\n    a[{i}, {j}] = {w!r}\n    return 0\n", [("arr2", d1, vals)], [0])

    @st.composite
    def composed(draw):
        # r2 S2: composed element arithmetic, integer `**`, inversion / negation / `not`
        d1, d2 = draw(dt), draw(dt)
        v1, v2 = draw(st.sampled_from(ELEM_POOL[d1])), draw(st.sampled_from(ELEM_POOL[d1]))
        v3 = draw(st.sampled_from(ELEM_POOL[d2]))
        kind = draw(st.sampled_from(["composed", "composed", "intpow", "invert"]))
        anyf = d1.startswith("float") or d2.startswith("float")
        if kind == "composed":
            op1 = draw(st.sampled_from(["+", "-", "*"]))
            op2 = draw(st.sampled_from(["+", "-", "*", "//", "%", "&", "|", "^"]))
            expr = draw(st.sampled_from([f"(a[0] {op1} b[0]) {op2} a[1]", f"a[0] {op1} a[1] {op2} b[0]",
                                         f"(a[0] {op1} w) {op2} b[0]", f"-(a[0] {op1} b[0]) {op2} w"]))
            w = draw(st.sampled_from([0, 1, 2, 7, 255, 300, -3]))
            ret = "float" if anyf else "int"
            src = f"def NAME(a: Array[{d1}, 1], b: Array[{d2}, 1], w: int) -> {ret}:\n    return {expr}\n"
            return ("arith-composed", src, [("arr", d1, [v1, v2]), ("arr", d2, [v3]), ("scalar", "int", w)], [])
        if kind == "intpow":
            e = draw(st.sampled_from(["a[0] ** 2", "a[0] ** 3", "a[0] ** n", "2 ** a[0]", "a[0] ** b[0]", "a[0] ** 0", "(a[0] ** 2) + b[0]"]))
            n = draw(st.sampled_from([0, 1, 2, 3, 7]))
            ret = "float" if anyf else "int"
            src = f"def NAME(a: Array[{d1}, 1], b: Array[{d2}, 1], n: int) -> {ret}:\n    return {e}\n"
            return ("int-pow", src, [("arr", d1, [v1]), ("arr", d2, [v3]), ("scalar", "int", n)], [])
        e = draw(st.sampled_from(["~a[0]", "-a[0]", "+a[0]", "not a[0]", "~(a[0] + b[0])", "-(a[0] * 2)", "-(a[0] - b[0])"]))
        ret = "bool" if e.startswith("not") else ("float" if (d1.startswith("float") or ("b[0]" in e and d2.startswith("float"))) else "int")
        src = f"def NAME(a: Array[{d1}, 1], b: Array[{d2}, 1]) -> {ret}:\n    return {e}\n"
        return ("unary-invert", src, [("arr", d1, [v1]), ("arr", d2, [v3])], [])

    # ---------------------------------------------------------------- the r3 (codex 2026-10-30) families
    @st.composite
    def side_effect(draw):
        # r3 B1: a MUTATING helper as the RIGHT operand of an operator whose LEFT operand carries a conversion check
        # (the NEP 50 range check of an out-of-range weak int against uint8 / int32): CPython evaluates the helper
        # (out[0] = 7), THEN raises; the write-back is compared on the exception path. Also the right operand raising
        # first (`n + a[5]`, IndexError), and the helper on the LEFT (a keep: the right's own check runs after both).
        d1 = draw(st.sampled_from(["uint8", "uint8", "int32", "int64", "float32", "float64"]))
        op = draw(st.sampled_from(ARITH))
        v1 = draw(st.sampled_from(ELEM_POOL[d1]))
        kind = draw(st.sampled_from(["int", "int", "int", "float"]))
        w = draw(st.sampled_from([300, 256, -1, 2**31, -(2**31) - 1, 2**53 + 1, 5, 2, 7, 0])) if kind == "int" else draw(weak_float)
        ret = _ret_for(d1, "float64" if kind == "float" else None, op)
        hret = "float" if d1.startswith("float") else "int"
        helper = f"def NAME_h(a: Array[{d1}, 1], out: Array[int64, 1]) -> {hret}:\n    out[0] = 7\n    return a[0]\n\n"
        form = draw(st.sampled_from(["weak-left", "weak-left", "weak-left", "elem-left", "idx-right"]))
        if form == "idx-right":
            src = f"def NAME(a: Array[{d1}, 1], n: {kind}) -> {ret}:\n    return n {op} a[5]\n"
            return ("B1-side-effect", src, [("arr", d1, [v1]), ("scalar", kind, w)], [])
        expr = f"NAME_h(a, out) {op} n" if form == "elem-left" else f"n {op} NAME_h(a, out)"
        src = helper + f"def NAME(a: Array[{d1}, 1], out: Array[int64, 1], n: {kind}) -> {ret}:\n    return {expr}\n"
        return ("B1-side-effect", src, [("arr", d1, [v1]), ("arr", "int64", [0]), ("scalar", kind, w)], [1])

    @st.composite
    def edge_ops(draw):
        # r3 S3 / S4: `%` / `//` / `<<` / `>>` at the int64 edges (i64Min, i64Max, 0, +-1, +-8), counts and divisors
        # in {-8, -1, 0, 1, 2, 7, 31, 32, 63, 64, 70}; every refusal is validated against the loud predicate
        d1 = draw(st.sampled_from(["int64", "int64", "int64", "int32", "uint8"]))
        op = draw(st.sampled_from(["%", "//", "<<", ">>", "%", "<<"]))
        a_pool = {"int64": [-(2**63), 2**63 - 1, 0, 1, -1, -8, 8, 2**62], "int32": [-(2**31), 2**31 - 1, 0, 1, -1, -8],
                  "uint8": [0, 1, 200, 255]}[d1]
        v1 = draw(st.sampled_from(a_pool))
        w = draw(st.sampled_from([-8, -1, 0, 1, 2, 7, 31, 32, 63, 64, 70]))
        if draw(st.booleans()):
            # the DISCRIMINATING int64 rows (r3 S3 / S4 and their loud neighbours): the value rows `i64Min % -1` (0),
            # `0 << 64` / `0 << 70` (0), `-8 >> 64` (-1) against the loud rows `i64Min // -1`, `1 << 64`, `0 << -1`,
            # `8 >> -1`, `2^62 << 2` (np64Wrap / np64ShiftWrap)
            d1, (v1, w, op) = "int64", draw(st.sampled_from([
                (-(2**63), -1, "%"), (0, 64, "<<"), (0, 70, "<<"), (-8, 64, ">>"), (-1, 63, "<<"),
                (-(2**63), -1, "//"), (1, 64, "<<"), (0, -1, "<<"), (8, -1, ">>"), (2**62, 2, "<<"), (-(2**63), 7, "%"),
            ]))
        form = draw(st.sampled_from(["weak", "weak", "elem", "agree"]))
        if form == "elem" and d1 != "uint8":
            src = f"def NAME(a: Array[{d1}, 1], b: Array[{d1}, 1]) -> int:\n    return a[0] {op} b[0]\n"
            return ("S3S4-edge", src, [("arr", d1, [v1]), ("arr", d1, [w])], [])
        if form == "agree" and d1 == "int64":
            # the agreement cells: `<<` / `>>` are compile-time Refuse (op-shaped), `%` / `//` run under agreeRefuse
            src = f"def NAME(a: Array[int64, 1], n: int, m: int) -> int:\n    for i in range(m):\n        n = n + a[i]\n    return n {op} {w!r}\n"
            return ("S3S4-edge", src, [("arr", "int64", [0]), ("scalar", "int", v1), ("scalar", "int", 0)], [])
        src = f"def NAME(a: Array[{d1}, 1], n: int) -> int:\n    return a[0] {op} n\n"
        return ("S3S4-edge", src, [("arr", d1, [v1]), ("scalar", "int", w)], [])

    return st.one_of(elem_elem(), elem_elem(), elem_weak(), elem_weak(), unary_math(), store(), accumulator(), accumulator(),
                     chain_cmp(), rebind(), helper_chain(), index2d(), composed(), composed(), side_effect(), side_effect(),
                     edge_ops(), edge_ops())


# ------------------------------------------------------------------------------------------------ the oracle
def _mk_args(spec, python_scalar_oracle: bool = False):
    out = []
    for kind, a, b in spec:
        if kind == "arr":
            out.append(np.array(b, dtype=NPT[a]))
        elif kind == "arr2":
            out.append(np.array(b, dtype=NPT[a]).reshape(2, 2))
        else:
            out.append(bool(b) if a == "bool" else (float(b) if a == "float" else int(b)))
    return out


def _nonfinite(spec) -> bool:
    """Any NaN / +-inf among the inputs (the r2 S2 explicit non-finite inputs)."""
    for kind, a, b in spec:
        vals = b if kind in ("arr", "arr2") else [b]
        if any(isinstance(v, float) and not math.isfinite(v) for v in vals):
            return True
    return False


def _oracle(src: str, name: str, args, python_scalar_oracle: bool = False):
    """CPython + NumPy on COPIES: ("ok", value, write-backs) or ("exc", class name)."""
    ns = {"math": math, "np": np}
    code = src
    if python_scalar_oracle:
        # the FALSE oracle (the paired control): elements read as Python scalars, the frozen arm's semantics
        import re

        code = re.sub(r"\b([abf])\[(i|0|1)\]", lambda m: f"__py({m.group(1)}[{m.group(2)}])", src)
        ns["__py"] = lambda v: v.item() if isinstance(v, np.generic) else v
    exec(compile("from __future__ import annotations\n" + code, "<v4>", "exec"), ns)
    fn = ns[name]
    copies = [a.copy() if isinstance(a, np.ndarray) else a for a in args]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            v = fn(*copies)
    except Exception as e:  # noqa: BLE001 -- the class is the oracle
        return ("exc", type(e).__name__, copies)
    return ("ok", v, copies)


def _norm(v):
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, bool):
        return ("bool", v)
    if isinstance(v, int):
        return ("int", v)
    if isinstance(v, float):
        if math.isnan(v):
            return ("float", "nan")
        return ("float", (v, math.copysign(1.0, v)))
    return ("other", repr(v))


def _norm_js(v, ret: str):
    if isinstance(v, str):
        if v in ("NaN",):
            return ("float", "nan")
        if v in ("Infinity", "-Infinity", "-0.0"):
            f = float(v.replace("Infinity", "inf"))
            return ("float", (f, math.copysign(1.0, f)))
        return ("int", int(v)) if ret == "int" else ("float", (float(v), math.copysign(1.0, float(v))))
    if isinstance(v, bool):
        return ("bool", v)
    if ret == "bool":
        return ("bool", bool(v))
    if ret == "int":
        return ("int", int(v))
    f = float(v)
    return ("float", (f, math.copysign(1.0, f)))


def _jsf(v):
    """A float for the runner: JSON has no NaN / Infinity, so a non-finite value crosses as its JS spelling."""
    if isinstance(v, float) and not math.isfinite(v):
        return "NaN" if math.isnan(v) else ("Infinity" if v > 0 else "-Infinity")
    return v


def _js_arg(x):
    if isinstance(x, np.ndarray):
        d = {np.int32: "int32", np.int64: "int64", np.float32: "float32", np.float64: "float64", np.uint8: "uint8"}[x.dtype.type]
        if d == "int64":
            return {"t": "BigInt64Array", "d": [str(int(v)) for v in x.tolist()]}
        return {"t": CTOR[d], "d": [_jsf(v) for v in x.tolist()]}
    if isinstance(x, bool):
        return {"s": x}
    if isinstance(x, int):
        return {"s": str(x)}
    if isinstance(x, float) and not math.isfinite(x):
        return {"f": _jsf(x)}
    return {"s": x}


def _js_num(v):
    """A readback element: the runner carries NaN / +-Infinity / -0.0 as strings (JSON has none of them)."""
    if isinstance(v, str):
        return float(v.replace("Infinity", "inf"))
    return v


def _readback_eq(want: np.ndarray, got_js: list, dtype: str) -> bool:
    if dtype == "int64":
        arr = np.array([int(v) for v in got_js], dtype=np.int64)
    else:
        arr = np.array([_js_num(v) for v in got_js], dtype=NPT[dtype])
    return arr.tobytes() == want.tobytes()


# ------------------------------------------------------------------------------- the loud predicate (r3 codex S5)
# the comparison tokens (CMP) are alternatives too (codex r4 SHOULD-FIX): without them `_loud_ok`'s comparison branch
# was unreachable and a refused comparison was never validated. Two-character tokens first (`<<` / `<=` before `<`).
_RET_BINOP = re.compile(r"^\s*return\s+(.+?)\s+(\*\*|//|<<|>>|==|!=|<=|>=|<|>|[-+*/%&|^])\s+(.+?)\s*$")
_ELEM_TOK = re.compile(r"^(\w+)\[(\d+)\]$")
_CALL_TOK = re.compile(r"^(\w+)\((\w+)(?:,\s*\w+)*\)$")
_PARAM = re.compile(r"(\w+)\s*:\s*(\w+(?:\[[^\]]*\])?)")
_INT_DTYPES = ("uint8", "int32", "int64")


def _kernel_params(src: str, name: str):
    """The kernel's parameters as (name, annotation) in order, and its body lines."""
    head = f"def {name}("
    i = src.index(head)
    sig_end = src.index(")", i)
    # `name: ann` pairs; an `Array[dtype, ndim]` annotation carries a comma, so the split is bracket-aware
    params = [(m.group(1), m.group(2)) for m in _PARAM.finditer(src[i + len(head):sig_end])]
    body = src[src.index("\n", sig_end) + 1:]
    lines = []
    for line in body.split("\n"):
        if line.startswith("def ") or not line.strip():
            break
        lines.append(line)
    return params, lines


def _operand(tok: str, params, spec):
    """An operand token -> ("elem", dtype, value) | ("weak", kind, value) | None (not a single-operand form)."""
    tok = tok.strip()
    if tok.startswith("(") and tok.endswith(")"):
        tok = tok[1:-1].strip()
    names = [p for p, _ in params]
    m = _ELEM_TOK.match(tok)
    if m and m.group(1) in names:
        j = names.index(m.group(1))
        kind, dt, vals = spec[j]
        if kind != "arr" or int(m.group(2)) >= len(vals):
            return None
        return ("elem", dt, vals[int(m.group(2))])
    m = _CALL_TOK.match(tok)
    if m and m.group(2) in names:
        # the r3 side-effect helper: `NAME_h(a, out)` stores into `out` and returns `a[0]`
        j = names.index(m.group(2))
        kind, dt, vals = spec[j]
        if kind != "arr" or not m.group(1).endswith("_h"):
            return None
        return ("elem", dt, vals[0])
    if tok in names:
        j = names.index(tok)
        kind, k, v = spec[j]
        if kind != "scalar":
            return None
        return ("weak", k, v)
    try:
        v = int(tok)
        return ("weak", "int", v)
    except ValueError:
        pass
    try:
        v = float(tok)
        return ("weak", "float", v)
    except ValueError:
        return None


def _single_binop(src: str, name: str, spec):
    """The kernel is `return X op Y` (an optional agreement accumulator loop before it): the two operands, the
    operator and whether the left is the int64 agreement accumulator; else None."""
    params, lines = _kernel_params(src, name)
    stmts = [ln for ln in lines if ln.strip()]
    agree = False
    if len(stmts) == 3 and stmts[0].strip().startswith("for i in range(m)") and stmts[1].strip() == "n = n + a[i]":
        stmts = stmts[2:]
        agree = True
    if len(stmts) != 1:
        return None
    m = _RET_BINOP.match(stmts[0])
    if not m:
        return None
    lhs, op, rhs = _operand(m.group(1), params, spec), m.group(2), _operand(m.group(3), params, spec)
    if lhs is None or rhs is None:
        return None
    acc_overflow = False
    if agree and lhs[0] == "weak" and lhs[1] == "int":
        # the accumulator holds the AGREEMENT value: the start plus the first `m` elements (exact Python ints;
        # a partial sum outside i64 is the loop's own `agreeRefuse` (a), licensed before the final operator)
        names = [p for p, _ in params]
        a_vals = spec[names.index("a")][2]
        m_val = int(spec[names.index("m")][2])
        v = int(lhs[2])
        for i in range(m_val):
            v += int(a_vals[i])
            if not _in_i64(v):
                acc_overflow = True
        lhs = ("agree", "int64", v)
    return lhs, op, rhs, acc_overflow


def _in_i64(x: int) -> bool:
    return -(2**63) <= x < 2**63


def _loud_ok(src: str, name: str, spec, want):
    """For a single-operator kernel: True when a loud row of requirements §2 holds for these INPUTS and NumPy's
    outcome (the refusal is licensed), False when none does (an over-refusal), None when the form is not a single
    operator (unchecked)."""
    parsed = _single_binop(src, name, spec)
    if parsed is None:
        return None
    (lk, ld, lv), op, (rk, rd, rv), acc_overflow = parsed
    if acc_overflow:
        return True  # the accumulation itself left i64: agreeRefuse (a) in the loop
    agree_side = lk == "agree" or rk == "agree"
    if want[0] != "ok":
        return False  # CPython raised (channel E's row): no refusal row holds there
    v = want[1]
    if isinstance(v, np.generic):
        rdt = type(v).__name__
    elif isinstance(v, bool):
        rdt = "bool_"
    elif isinstance(v, int):
        rdt = "int64" if lk == "agree" else "int"
    else:
        rdt = "float64"
    intish = lambda k, d: (k in ("elem", "agree") and d in _INT_DTYPES) or (k == "weak" and d in ("int", "bool"))  # noqa: E731
    both_int = intish(lk, ld) and intish(rk, rd)
    if op in CMP:
        # agreeRefuse (d): an agreement int side against a WEAK float side past 2^53 (against an element
        # partner both views are NumPy's: a value row)
        if lk == "agree" and rk == "weak" and rd == "float":
            return abs(int(lv)) > 2**53
        if rk == "agree" and lk == "weak" and ld == "float":
            return abs(int(rv)) > 2**53
        return False
    if both_int:
        li, ri = int(lv), int(rv)
        if op == "/" and agree_side:
            # agreeRefuse (b) / (c): a zero divisor, or an int-like operand past 2^53 (the Python view is
            # exact there, the NumPy view rounds)
            return ri == 0 or abs(li) > 2**53 or abs(ri) > 2**53
        if op in ("//", "%"):
            if ri == 0:
                return rdt in _INT_DTYPES  # npIntZeroDiv (an int result dtype)
            if rdt == "int64":
                exact = li // ri if op == "//" else li % ri
                return not _in_i64(exact)  # np64Wrap / agreeRefuse (a): `i64Min // -1`
            return False
        if op in ("+", "-", "*"):
            if rdt == "int64":
                exact = {"+": li + ri, "-": li - ri, "*": li * ri}[op]
                return not _in_i64(exact)
            return False
        if op in ("<<", ">>"):
            if rdt != "int64":
                return False
            if ri < 0:
                return True
            if op == "<<":
                exact = li * (2**ri) if ri < 4096 else (0 if li == 0 else None)
            else:
                exact = li >> ri
            return exact is None or int(v) != exact  # np64ShiftWrap: NumPy's result is not the exact shift
        if op == "**":
            if rdt == "int64" and ri >= 0:
                if ri > 64 and abs(li) > 1:
                    return True
                return not _in_i64(li**ri)
            return False
        if op == "/":
            return ri == 0  # npF64ZeroDiv: the int / int cell is float64
        return False  # & | ^: never loud
    # a float operand
    if op in ("/", "//", "%"):
        return float(rv) == 0.0  # npF64ZeroDiv / f32ZeroDiv
    if op == "**":
        return rdt == "float64" and math.isinf(float(v)) and math.isfinite(float(lv)) and math.isfinite(float(rv))
    return False


# ------------------------------------------------------------------------------------------------ the batch runner
class Batch:
    """One generated module: compiled once, run on both lanes, every outcome tallied."""

    def __init__(self, cases, tmp: Path, tag: str, python_scalar_oracle: bool = False):
        self.cases = cases
        self.tmp = tmp
        self.tag = tag
        self.false_oracle = python_scalar_oracle
        self.failures: list[str] = []
        self.counts = {"compared": 0, "refused-compile": 0, "loud-R": 0, "lane-mismatch": 0}
        self.by_family: dict[str, dict[str, int]] = {}

    def _tally(self, fam, key):
        c = self.by_family.setdefault(fam, {"compared": 0, "fail": 0, "refused-compile": 0, "loud-R": 0})
        c[key] = c.get(key, 0) + 1

    def run(self):
        srcs = []
        for i, (fam, tmpl, spec, wb) in enumerate(self.cases):
            srcs.append(tmpl.replace("NAME", f"k{i}"))
        module = "import math\n\n" + "\n".join(srcs)
        d = self.tmp / self.tag
        d.mkdir(parents=True, exist_ok=True)
        ps = d / "v4.ps"
        ps.write_text(module, encoding="utf-8")
        info = build_kernel(ps, "v4", module, pyths=find_pyths(), force=True, quiet=True)
        wasm = info.dir / "v4.wasm"
        entry = info.dir / "v4.js"
        kernel = ServerKernel.from_wasm(wasm, name="v4")
        exported = set(kernel.exports)
        # (b) the glue lane, one node process for the batch
        calls = []
        glue_idx = []
        for i, (fam, tmpl, spec, wb) in enumerate(self.cases):
            name = f"k{i}"
            if name not in exported:
                continue
            if any(k == "arr2" for k, _, _ in spec):
                # the 2-D rows run on the pip lane only (the runner builds 1-D TypedArrays; a 2-D row's glue
                # shape is the browser frontends' contract, covered by `test_array_jswasm_e2e.py`)
                continue
            args = _mk_args(spec)
            calls.append({"fn": name, "args": [_js_arg(a) for a in args], "readback": wb})
            glue_idx.append(i)
        glue_results = {}
        if calls:
            node = shutil.which("node")
            r = subprocess.run([node, str(_RUNNER), str(entry)], input=json.dumps({"calls": calls}), capture_output=True,
                               text=True, timeout=CHILD_TIMEOUT, cwd=str(info.dir))
            assert r.returncode == 0, f"node runner failed: {r.stderr[:2000]}"
            for i, res in zip(glue_idx, json.loads(r.stdout)["results"]):
                glue_results[i] = res
        # (a) the pip lane + the comparison
        for i, (fam, tmpl, spec, wb) in enumerate(self.cases):
            name = f"k{i}"
            src = tmpl.replace("NAME", name)
            # the ENTRY kernel's result annotation: it is the last def of the case (helpers precede it)
            ret = src.rsplit("->", 1)[1].split(":")[0].strip()
            if name not in exported:
                self.counts["refused-compile"] += 1
                self._tally(fam, "refused-compile")
                continue
            args_o = _mk_args(spec)
            want = _oracle(src, name, args_o, self.false_oracle)
            # pip
            args_p = _mk_args(spec)
            try:
                res = kernel.call(name, None, args_p)
                got = ("ok", res.value if hasattr(res, "value") else res)
            except WasmRefused as e:
                got = ("R", str(e))
            except Exception as e:  # noqa: BLE001
                got = ("exc", type(e).__name__)
            self._compare(fam, name, src, spec, want, got, args_p, wb, lane="pip")
            # glue
            g = glue_results.get(i)
            if g is None:
                continue
            if g.get("ok"):
                gotg = ("ok", _norm_js(g["ret"], ret))
                wbs = g.get("readback", [])
            elif g.get("refused"):
                gotg, wbs = ("R", g["error"]), []
            else:
                exc = g.get("name") or g["error"].split(":")[0]
                # r3 S5: the glue wrote the buffers back before throwing (channel E): compared below
                gotg, wbs = ("exc", exc), g.get("readback", [])
            self._compare(fam, name, src, spec, want, gotg, None, wb, lane="glue", js_wb=wbs)

    def _compare(self, fam, name, src, spec, want, got, args_p, wb, lane, js_wb=None):
        inputs = [(k, a, b) for k, a, b in spec]

        def fail(msg):
            self.failures.append(f"[{fam}] {name} ({lane}): {msg}\n  src: {src.strip()}\n  inputs: {inputs}")
            self._tally(fam, "fail")

        if got[0] == "R":
            self.counts["loud-R"] += 1
            self._tally(fam, "loud-R")
            # r3 S5: a refusal in a single-operator kernel must be LICENSED by a loud row of requirements §2 for
            # these inputs; a refusal where no row holds is an over-refusal (the pre-r3 `i64Min % -1`, `0 << 64`)
            if self.false_oracle:
                return
            ok = _loud_ok(src, name, spec, want)
            if ok is None:
                self._tally(fam, "loud-R-unchecked")
            elif ok:
                self._tally(fam, "loud-R-checked")
            else:
                self._tally(fam, "loud-R-checked")
                fail(f"over-refusal: CPython {want[1]!r}, shipped refused ({str(got[1])[:90]}) but no loud row holds")
            return
        self.counts["compared"] += 1
        self._tally(fam, "compared")
        if _nonfinite(spec):
            self._tally("_nonfinite_inputs", "compared")

        def writebacks_equal() -> bool:
            for j in wb:
                spec_j = spec[j]
                if lane == "pip":
                    if args_p[j].tobytes() != want[2][j].tobytes():
                        fail(f"write-back {j}: CPython {want[2][j].tolist()}, shipped {args_p[j].tolist()}")
                        return False
                else:
                    got_wb = js_wb[wb.index(j)] if js_wb and wb.index(j) < len(js_wb) else None
                    if got_wb is None or not _readback_eq(want[2][j], got_wb, spec_j[1]):
                        fail(f"write-back {j}: CPython {want[2][j].tolist()}, glue {got_wb}")
                        return False
            return True

        if want[0] == "exc":
            if got[0] != "exc" or got[1] != want[1]:
                return fail(f"CPython raises {want[1]}, shipped {got}")
            # r3 S5: the write-backs are compared on the EXCEPTION path too (pip `settle` and the glue `settleCall`
            # write the buffers back, then raise): a mutation CPython performed before raising must have landed
            if wb:
                self._tally(fam, "exc-wb")
            writebacks_equal()
            return
        if got[0] != "ok":
            # the D5 `int(float)` cell past i64 (`int(Np(float*))`, `math.floor/ceil` of a FLOAT element or a
            # float agreement value): CPython returns a big int, the kernel sets channel O (loud: the direct
            # ServerKernel raises OverflowError, the glue throws the twinless disposition, the `@wasm` wrapper
            # reroutes to the exact body). Accepted as LOUD only when CPython's value is an int OUTSIDE i64.
            wv = want[1].item() if isinstance(want[1], np.generic) else want[1]
            if isinstance(wv, int) and not isinstance(wv, bool) and not -(2**63) <= wv < 2**63 and got[0] == "exc" \
                    and (lane == "glue" or got[1] == "OverflowError"):
                self.counts["loud-O"] = self.counts.get("loud-O", 0) + 1
                self._tally(fam, "loud-R")
                return
            return fail(f"CPython {want[1]!r}, shipped raised {got}")
        w = _norm(want[1])
        gv = got[1] if lane == "glue" else _norm(got[1])
        if w != gv:
            return fail(f"CPython {want[1]!r} {w}, shipped {got[1]!r} {gv}")
        writebacks_equal()


def _req():
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required for the pip lane")
    gate_node()


_SETTINGS = settings(max_examples=BATCHES, deadline=None, phases=[Phase.generate],
                     suppress_health_check=list(HealthCheck), derandomize=SEED is None and os.environ.get("PYTHS_V4_RANDOM") is None,
                     database=None)

# the sweep's coverage ledger (every batch adds to it; `test_v4_sweep_covers_the_r1_families` reads it)
SWEEP: dict[str, dict[str, int]] = {}


def _fold(by_family):
    for fam, c in by_family.items():
        s = SWEEP.setdefault(fam, {"compared": 0, "fail": 0, "refused-compile": 0, "loud-R": 0})
        for k, v in c.items():
            s[k] = s.get(k, 0) + v


@_SETTINGS
@given(cases=st.lists(_case_strategy(), min_size=BATCH, max_size=BATCH))
def test_v4_nep50_elements_equal_cpython_numpy_on_both_lanes(cases, tmp_path_factory):
    _req()
    tmp = tmp_path_factory.mktemp("v4")
    b = Batch(cases, tmp, f"b{abs(hash(str(cases))) % 10**8}")
    b.run()
    fams = {k: v for k, v in sorted(b.by_family.items())}
    _fold(b.by_family)
    summary = f"V4 batch of {len(cases)}: {b.counts}; per family: {fams}"
    print(summary)
    assert b.counts["compared"] > 0, "nothing compared: " + summary
    if os.environ.get("PYTHS_V4_COLLECT"):
        # the mutant-evidence mode: collect every mismatch into the sweep ledger instead of stopping at the
        # first RED batch (Hypothesis would end the test there), so the per-family RED counts of a whole
        # sweep against another binary can be reported
        for f in b.failures:
            print("V4 mismatch:", f.replace("\n", " | ")[:400])
        return
    assert not b.failures, f"{len(b.failures)} V4 mismatch(es) ({summary}):\n" + "\n".join(b.failures[:25])


# RELPREP2 A10 (release rehearsal A10): the derandomized sweep's draw depends on the Hypothesis version (`>=6`,
# unpinned): on 6.170.15 the rehearsal's sweep never drew `B2-acc-cmp-f32`, and here it never COMPARED a
# `B1-loop-rebind` kernel. So the FAMILY FLOOR below meets every family requirement of the coverage test on its own:
# for each family still short of its requirement it draws the next DISTINCT case of that family deterministically
# (`hypothesis.find` over the SAME `_case_strategy()`), runs the round through the same Batch, and folds it into
# the same ledger, until every requirement holds. A family the generator can no longer produce, or one whose
# requirement is still unmet after FLOOR_ROUNDS, FAILS (never skips). The coverage test reads this ONE table.
_N = lambda t, k: t.get(k, 0)  # noqa: E731
FAMILY_REQUIREMENTS = {
    "B1-cmp-f32-int": lambda t: _N(t, "compared") >= 2,
    "B3-acc-floor": lambda t: _N(t, "compared") + _N(t, "loud-R") >= 1,
    "B2-acc-cmp-f32": lambda t: _N(t, "refused-compile") + _N(t, "compared") >= 1,
    **{f: (lambda t: _N(t, "compared") >= 1)
       for f in ("B2-chain-cmp", "B3-helper-chain", "arith-composed", "int-pow", "unary-invert")},
    **{f: (lambda t: _N(t, "compared") >= 1 and _N(t, "refused-compile") >= 1)
       for f in ("B1-param-rebind", "B1-loop-rebind", "S1-index-2d")},
    "B1-side-effect": lambda t: _N(t, "compared") >= 1 and _N(t, "exc-wb") >= 1,
    "S3S4-edge": lambda t: _N(t, "compared") >= 1 and _N(t, "loud-R-checked") >= 1,
}
FLOOR_ROUNDS = 16
# the anchor also carries a non-finite input, so the floor meets the `_nonfinite_inputs` requirement by itself too
_FLOOR_ANCHOR = ("_floor-anchor", "def NAME(a: Array[float64, 1]) -> float:\n    return a[0] + 1.0\n",
                 [("arr", "float64", [float("nan")])], [])
_FLOOR_SETTINGS = settings(database=None, derandomize=True, max_examples=3000, phases=[Phase.generate],
                           suppress_health_check=list(HealthCheck), deadline=None)


# sweep18b A48: the shape the compiler ADMITS for a family whose requirement needs both a compared and a refused
# case (the generator's comments: a uint8 / int32 / float32 rebinding is the Mixed join, refused; int64 / float64
# the agreement join; a float or bool axis, or nested 2-D indexing, is refused at compile). `find` runs the generate
# phase only, so without a steer the floor takes the generator's FIRST draws in hypothesis's derandomized order --
# an order the unpinned hypothesis version decides (6.174.1: 16 of 16 refused for two families, the floor RED).
# The steer only narrows which half of the requirement a draw serves; the judge of every drawn case is unchanged.
_FLOOR_ADMITTED_SHAPE = {
    "B1-param-rebind": lambda src: "Array[int64" in src or "Array[float64" in src,
    "B1-loop-rebind": lambda src: "Array[int64" in src or "Array[float64" in src,
    "S1-index-2d": lambda src: "0.5" not in src and "True" not in src and "][" not in src,
}


def _floor_steer(fam: str, t: dict):
    """The extra predicate on a floor draw of `fam` given its tally: an admitted shape while it has no compared
    case, a refused shape while it has no refused one, None otherwise."""
    shape = _FLOOR_ADMITTED_SHAPE.get(fam)
    if shape is None:
        return None
    if _N(t, "compared") < 1:
        return shape
    if _N(t, "refused-compile") < 1:
        return lambda src: not shape(src)
    return None


def _floor_case(fam: str, strategy=None, seen: frozenset = frozenset(), steer=None):
    """One generated case of family `fam` not in `seen` (and, with `steer`, whose source satisfies it), drawn
    deterministically; a family the strategy cannot produce is RED."""
    from hypothesis.errors import NoSuchExample
    try:
        return hypothesis.find(strategy if strategy is not None else _case_strategy(),
                               lambda c: c[0] == fam and repr(c) not in seen and (steer is None or steer(c[1])),
                               settings=_FLOOR_SETTINGS)
    except NoSuchExample:
        pytest.fail(f"V4 family floor: the generator never drew family {fam!r} "
                    f"({_FLOOR_SETTINGS.max_examples} deterministic examples, {len(seen)} already taken)")


def test_v4_family_floor_meets_every_family_requirement(tmp_path_factory):
    _req()
    short, tally = _run_floor(tmp_path_factory.mktemp("v4floor"), _floor_steer)
    assert not short, f"V4 family floor: requirements unmet after {FLOOR_ROUNDS} rounds: {short} ({tally})"


def _run_floor(tmp, steer_of) -> tuple[list, dict]:
    """The floor rounds; `steer_of(fam, tally)` gives each draw's extra predicate. Returns (unmet families, tally)."""
    tally: dict[str, dict[str, int]] = {}
    seen: dict[str, set] = {f: set() for f in FAMILY_REQUIREMENTS}
    for rnd in range(FLOOR_ROUNDS):
        short = [f for f, ok in FAMILY_REQUIREMENTS.items() if not ok(tally.get(f, {}))]
        if not short:
            break
        cases = []
        for f in short:
            c = _floor_case(f, seen=frozenset(seen[f]), steer=steer_of(f, tally.get(f, {})))
            seen[f].add(repr(c))
            cases.append(c)
        # an always-admitted anchor kernel: a round whose drawn cases are all refused still builds a WASM module
        cases.append(_FLOOR_ANCHOR)
        b = Batch(cases, tmp, f"floor{rnd}")
        b.run()
        assert not b.failures, f"{len(b.failures)} V4 mismatch(es) in floor round {rnd}:\n" + "\n".join(b.failures[:25])
        _fold(b.by_family)
        for fam, c in b.by_family.items():
            t = tally.setdefault(fam, {})
            for k, v in c.items():
                t[k] = t.get(k, 0) + v
    print(f"V4 family floor after {rnd + 1} round(s): {dict(sorted(tally.items()))}")
    short = [f for f, ok in FAMILY_REQUIREMENTS.items() if not ok(tally.get(f, {}))]
    if _N(tally.get("_nonfinite_inputs", {}), "compared") < 1:
        short.append("_nonfinite_inputs")
    return short, tally


def test_v4_family_floor_control_refused_only_draws_are_red(tmp_path_factory):
    """Paired control (sweep18b A48): a floor whose steered families draw ONLY refused shapes never compares one,
    and the floor reports exactly those families unmet -- the requirement is judged, not satisfied by the steer."""
    _req()
    refused_only = {f: (lambda src, ok=ok: not ok(src)) for f, ok in _FLOOR_ADMITTED_SHAPE.items()}
    short, _ = _run_floor(tmp_path_factory.mktemp("v4floorctl"), lambda f, t: refused_only.get(f))
    assert sorted(short) == sorted(_FLOOR_ADMITTED_SHAPE), short


def test_v4_family_floor_control_missing_family_is_red():
    """Paired control: a family the generator does not produce fails the floor (here: a name no branch emits, and a
    real family over a strategy without the branch that emits it)."""
    with pytest.raises(pytest.fail.Exception, match="never drew family 'no-such-family'"):
        _floor_case("no-such-family")
    with pytest.raises(pytest.fail.Exception, match="never drew family 'B2-acc-cmp-f32'"):
        _floor_case("B2-acc-cmp-f32", st.lists(st.just(0)).map(lambda _: ("arith-elem", "", [], [])))


def test_v4_sweep_covers_the_r1_families():
    """The sweep is not vacuous on the review's classes: the B1 (f32 vs int compare) and B3 (floor/ceil of an
    agreement int) families were COMPARED on the shipped lanes, and the B2 family (agreement vs float32 compare)
    was generated (refused at compile time after r1; compared -- and RED -- on the pre-fix binary)."""
    assert SWEEP, "the sweep ran first"
    print("V4 sweep:", {k: v for k, v in sorted(SWEEP.items())})
    if os.environ.get("PYTHS_V4_COLLECT"):
        total_fail = sum(v["fail"] for v in SWEEP.values())
        print(f"V4 sweep total mismatches: {total_fail}")
        return
    # the r1 families (B1 f32-vs-int compare COMPARED twice, B3 floor/ceil COMPARED or loud, B2 generated); the r2
    # (codex) families: chained comparisons, helper chains / recursion, composed arithmetic, integer `**`, inversion
    # COMPARED; the rebinding and 2-D index families both COMPARED (the int64 / float64 agreement twins, the exact
    # axes) and REFUSED at compile time (the Mixed joins, the float / bool axes); the r3 families below. ONE table:
    # FAMILY_REQUIREMENTS (the family floor meets it deterministically before this test runs).
    for fam, ok in FAMILY_REQUIREMENTS.items():
        assert ok(SWEEP.get(fam, {})), (fam, SWEEP)
    # and non-finite inputs reached a compared kernel
    assert SWEEP.get("_nonfinite_inputs", {}).get("compared", 0) >= 1, SWEEP
    # the r3 (codex) families: the mutating-helper rows COMPARED with at least one write-back compared on the
    # EXCEPTION path (`exc-wb`), and the int64 edge rows compared with at least one refusal VALIDATED against its
    # loud predicate (`loud-R-checked`); the sweep must reach the classes the r3 findings lived in
    se = SWEEP.get("B1-side-effect", {})
    assert se.get("compared", 0) >= 1 and se.get("exc-wb", 0) >= 1, ("B1-side-effect", SWEEP)
    ed = SWEEP.get("S3S4-edge", {})
    assert ed.get("compared", 0) >= 1 and ed.get("loud-R-checked", 0) >= 1, ("S3S4-edge", SWEEP)


def test_v4_forced_refusal_of_a_comparison_is_red(tmp_path):
    """Codex r4 SHOULD-FIX (S5 refusal validation): the loud predicate's comparison branch is REACHABLE. The mutant
    is the one the review ran: channel R forced for `return a[0] < n` (a = int64[1], n = 2; CPython: True). No loud
    row of requirements §2 holds for a comparison of an element with a weak int, so the refusal must be CHECKED and
    reported as an over-refusal; before the fix `_RET_BINOP` had no comparison tokens, the form parsed as
    "not a single operator" and the forced refusal was tallied `loud-R-unchecked` with zero failures. Paired positive:
    a refusal that agreeRefuse (d) licenses (the int64 agreement accumulator past 2^53 against a weak float) is
    checked and NOT a failure, so the branch is not simply "every comparison refusal fails"."""
    fam = "cmp-weak"
    src = "def k0(a: Array[int64, 1], n: int) -> bool:\n    return a[0] < n\n"
    spec = [("arr", "int64", [0]), ("scalar", "int", 2)]
    want = _oracle(src, "k0", [np.array([0], dtype=np.int64), 2])
    assert want[0] == "ok" and bool(want[1]) is True, want
    b = Batch([], tmp_path, "forced-r")
    for lane in ("pip", "glue"):
        b._compare(fam, "k0", src, spec, want, ("R", "k0: forced channel R (the mutant)"), None, [], lane=lane)
    assert b.by_family[fam].get("loud-R-unchecked", 0) == 0, b.by_family
    assert b.by_family[fam].get("loud-R-checked", 0) == 2, b.by_family
    assert len(b.failures) == 2 and all("over-refusal" in f for f in b.failures), b.failures

    lic_src = "def k1(a: Array[int64, 1], n: int, m: int, w: float) -> bool:\n    for i in range(m):\n        n = n + a[i]\n    return n < w\n"
    lic_spec = [("arr", "int64", [1, 0]), ("scalar", "int", 2**53), ("scalar", "int", 1), ("scalar", "float", 1.0)]
    lic_want = _oracle(lic_src, "k1", [np.array([1, 0], dtype=np.int64), 2**53, 1, 1.0])
    assert lic_want[0] == "ok", lic_want
    ok = Batch([], tmp_path, "licensed-r")
    ok._compare("acc-cmp-weak", "k1", lic_src, lic_spec, lic_want, ("R", "k1: agreeRefuse (d)"), None, [], lane="pip")
    assert ok.by_family["acc-cmp-weak"].get("loud-R-checked", 0) == 1 and not ok.failures, (ok.by_family, ok.failures)


def test_v4_false_oracle_is_red(tmp_path_factory):
    """The paired control: the same harness with a Python-scalar oracle (the frozen arm's semantics) MUST report
    mismatches on a seeded batch of the wrap / f32 / NEP 50 families -- the harness is load-bearing."""
    _req()
    # a fixed batch with the discriminating witnesses (uint8 wrap, int32 wrap, f32 rounding, the f32 weak compare)
    cases = [
        ("arith-elem", "def NAME(a: Array[uint8, 1], b: Array[uint8, 1]) -> int:\n    return a[0] + b[0]\n", [("arr", "uint8", [200]), ("arr", "uint8", [100])], []),
        ("arith-elem", "def NAME(a: Array[int32, 1], b: Array[int32, 1]) -> int:\n    return a[0] * b[0]\n", [("arr", "int32", [70000]), ("arr", "int32", [70000])], []),
        ("arith-weak", "def NAME(a: Array[float32, 1], n: float) -> float:\n    return a[0] + n\n", [("arr", "float32", [0.2]), ("scalar", "float", 0.1)], []),
        ("cmp-weak", "def NAME(a: Array[float32, 1], n: float) -> bool:\n    return a[0] == n\n", [("arr", "float32", [0.1]), ("scalar", "float", 0.1)], []),
    ]
    tmp = tmp_path_factory.mktemp("v4neg")
    clean = Batch(cases, tmp, "clean")
    clean.run()
    assert not clean.failures, "the witnesses are GREEN against the real oracle:\n" + "\n".join(clean.failures)
    assert clean.counts["compared"] >= 8, clean.counts
    red = Batch(cases, tmp, "false", python_scalar_oracle=True)
    red.run()
    assert len(red.failures) >= 4, "the false (Python-scalar) oracle must disagree with the shipped NumPy semantics:\n" + "\n".join(red.failures)
