"""Each fallback twin of the demos computes its kernel's value, bit for bit (`props.twin_equivalence`).

The demos pair each compiled kernel with a twin the engine does not compile, and claim the two give the same value:
`tip_pct_fsum` for `tip_pct` (the row entries), `clean_phone_re` for `clean_phone_s` (the text entries). Each check
runs the twin against THE KERNEL ITSELF, on generated rows, comparing each pair of results by type and IEEE-754 bits
(`struct`): a zero's sign, a NaN's sign and payload, infinities and subnormals count.

  * T1 `tip_pct_fsum` vs `tip_pct` on `props.twin_rows()`: every combination of the edge catalogue
    (`props.edge_floats()`: +-0, subnormals, the smallest normal, tiny, huge, the largest finite, +-inf, NaN with and
    without a payload, ordinary values) over `fare_amount` x `tip_amount`, plus seeded random 64-bit patterns; the
    kernel's results must reach every class of `props.TWIN_CLASSES` (-0 included);
  * T2 the same rows through the engine: `df.apply(tip_pct, axis=1, engine=wasm(fallback="raise"))` against
    `df.apply(tip_pct_fsum, axis=1, engine=wasm)` (which falls back to CPython), and each against `engine="python"`;
  * T3 `clean_phone_re` vs `clean_phone_s` on the phone generator of test_demo_phone_compat.py, plus missing and
    non-str rows.
Paired controls, each RED: the earlier twin `kernels.tip_pct_fsum_mut` (`math.fsum` alone, which turns -0.0 into
+0.0), on CPython and through the engine; mutants of the twin and of the comparison (MUTANTS below); the edge
catalogue without its negative zero and subnormals (the class-coverage check must report the missing classes).
"""
from __future__ import annotations

import importlib.util
import math
import os
import struct
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "dataframe-engine"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


K = _load("demo_kernels_twin", EXAMPLE / "kernels.py")
P = _load("demo_props_twin", EXAMPLE / "props.py")
ROWS = P.twin_rows()


def _bits(x: float) -> str:
    return struct.pack(">d", x).hex()


# ------------------------------------------------------------------------------------------- T1 on CPython
# The review's witnesses: each gives tip_pct -0.0 (8000000000000000), and the earlier twin +0.0.
WITNESSES = [(10.0, -0.0), (10.0, -5e-324), (math.inf, -1.0)]


@pytest.mark.parametrize("fare, tip", WITNESSES)
def test_twin_keeps_the_sign_of_zero_on_the_review_witnesses(fare, tip):
    row = {"fare_amount": fare, "tip_amount": tip}
    assert _bits(K.tip_pct(row)) == "8000000000000000"
    assert _bits(K.tip_pct_fsum(row)) == "8000000000000000"
    assert _bits(K.tip_pct_fsum_mut(row)) == "0000000000000000"  # the earlier twin: the control


def test_twin_equals_tip_pct_bit_for_bit_on_generated_rows():
    r = P.twin_equivalence(K.tip_pct, K.tip_pct_fsum, ROWS)
    print(f"\n[twin] {r['twin']} vs {r['original']}: {r['rows']} generated rows, bit-differing {r['bit_differing']}; "
          f"result classes {r['result_classes']}; missing {r['classes_missing']}")
    assert r["holds"], r


def test_control_the_earlier_fsum_twin_goes_red():
    r = P.twin_equivalence(K.tip_pct, K.tip_pct_fsum_mut, ROWS)
    print(f"\n[twin-control] {r['twin']} vs {r['original']}: {r['rows']} rows, bit-differing {r['bit_differing']} "
          f"-> {'RED as required' if not r['holds'] else 'GREEN: THE CONTROL DID NOT FAIL'}")
    assert not r["holds"] and r["bit_differing"] > 0
    # it differs exactly on the rows whose tip percentage is a negative zero, and there only by the sign
    neg_zero = sum(1 for row in ROWS if _bits(K.tip_pct(row)) == "8000000000000000")
    assert r["bit_differing"] == neg_zero == r["result_classes"]["-0"]
    assert all(d["original"] == ("float", "8000000000000000") and d["twin"] == ("float", "0000000000000000")
               for d in r["first_differing"])


# Mutants of the twin's changed line and of the comparison: each must turn the generated check RED.
def _twin(expr):
    def f(row):
        fare = row["fare_amount"]
        if fare > 0.0:
            return expr(row["tip_amount"] / fare * 100.0)
        return 0.0
    f.__name__ = "mutant"
    return f


TWIN_MUTANTS = {
    "copysign dropped (the earlier twin)": _twin(lambda p: math.fsum([p])),
    "sign taken from +1.0": _twin(lambda p: math.copysign(math.fsum([p]), 1.0)),
    "+ 0.0 after the sum (canonicalises -0.0)": _twin(lambda p: math.copysign(math.fsum([p]), p) + 0.0),
    "NaN canonicalised": _twin(lambda p: math.nan if p != p else math.copysign(math.fsum([p]), p)),
    "NaN sign lost": _twin(lambda p: abs(p) if p != p else math.copysign(math.fsum([p]), p)),
    "an infinity clipped to the largest float": _twin(
        lambda p: math.copysign(1.7976931348623157e308, p) if math.isinf(p) else math.copysign(math.fsum([p]), p)),
    "a subnormal flushed to zero": _twin(
        lambda p: math.copysign(0.0, p) if 0.0 < abs(p) < 2.2250738585072014e-308 else math.copysign(math.fsum([p]), p)),
}


@pytest.mark.parametrize("name", list(TWIN_MUTANTS))
def test_mutant_twin_goes_red(name):
    r = P.twin_equivalence(K.tip_pct, TWIN_MUTANTS[name], ROWS)
    print(f"\n[mutant] {name}: bit-differing {r['bit_differing']} -> {'RED' if not r['holds'] else 'SURVIVED'}")
    assert not r["holds"] and r["bit_differing"] > 0


def test_mutant_comparison_by_equality_cannot_see_the_sign():
    # the comparison the twin claim needs is by bits: `==` (what a value-equality check does) passes the earlier twin
    eq = sum(1 for row in ROWS if not (K.tip_pct(row) == K.tip_pct_fsum_mut(row)
                                       or (K.tip_pct(row) != K.tip_pct(row) and K.tip_pct_fsum_mut(row) != K.tip_pct_fsum_mut(row))))
    assert eq == 0  # `==` sees nothing...
    assert not P.twin_equivalence(K.tip_pct, K.tip_pct_fsum_mut, ROWS)["holds"]  # ...the bit comparison does


def test_control_rows_without_the_edge_classes_are_refused():
    # the class-coverage check: rows that never give a negative zero or a subnormal cannot show the twin keeps them
    plain = [{"fare_amount": f, "tip_amount": t} for f in (1.0, 2.5, 10.0, 100.0) for t in (0.5, 1.0, 3.0, 7.25)]
    r = P.twin_equivalence(K.tip_pct, K.tip_pct_fsum_mut, plain)
    assert r["bit_differing"] == 0 and not r["holds"]  # the earlier twin is not caught: the check must still fail
    assert {"-0", "+subnormal", "-subnormal", "+inf", "-nan"} <= set(r["classes_missing"])


def test_the_edge_catalogue_has_both_signs_of_every_value():
    e = P.edge_floats()
    bits = {_bits(x) for x in e}
    for x in e:
        flipped = struct.unpack(">d", bytes([struct.pack(">d", x)[0] ^ 0x80]) + struct.pack(">d", x)[1:])[0]
        assert _bits(flipped) in bits, x
    assert {"0000000000000000", "8000000000000000", "0000000000000001", "8000000000000001", "7ff0000000000000",
            "fff0000000000000", "7ff8000000000000", "fff8000000000000", "7ff8000000000abc"} <= bits


# ------------------------------------------------------------------------------------------- T2 through the engine
def _engine(monkeypatch):
    pd = pytest.importorskip("pandas")
    pythscribe = pytest.importorskip("pythscribe")
    pyths = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if sys.platform == "win32" else "pyths"))
    if not pyths.is_file():
        pytest.skip("a release `pyths` (PYTHSCRIBE_PYTHS, or target/release) is required")
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(pyths))
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "")  # the engine compiles here (the suite's default is the fallback)
    return pd, pythscribe.wasm


def _apply(frame, fn, wasm, fallback):
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        eng = wasm(fallback=fallback) if fallback is not None else wasm
        return frame.apply(fn, axis=1, engine=eng)


def test_engine_twin_equals_the_compiled_kernel_bit_for_bit(monkeypatch, allow_fallback):
    pd, wasm = _engine(monkeypatch)
    frame = pd.DataFrame(ROWS, columns=["fare_amount", "tip_amount"]).astype("float64")
    compiled = _apply(frame, K.tip_pct, wasm, "raise")
    twin = _apply(frame, K.tip_pct_fsum, wasm, None)
    ref = frame.apply(K.tip_pct, axis=1)
    r = P.twin_equivalence_columns(compiled, twin)
    rc = P.twin_equivalence_columns(compiled, ref)
    print(f"\n[twin-engine] df.apply(tip_pct, engine=wasm(fallback='raise')) vs df.apply(tip_pct_fsum, engine=wasm): "
          f"{r['rows']} rows, bit-differing {r['bit_differing']}; compiled vs engine='python': bit-differing "
          f"{rc['bit_differing']}")
    assert r["holds"], r
    assert rc["holds"], rc
    mut = P.twin_equivalence_columns(compiled, _apply(frame, K.tip_pct_fsum_mut, wasm, None))
    print(f"[twin-engine-control] the earlier twin through the engine: bit-differing {mut['bit_differing']} -> "
          f"{'RED as required' if not mut['holds'] else 'GREEN: THE CONTROL DID NOT FAIL'}")
    assert not mut["holds"] and mut["bit_differing"] > 0


# ------------------------------------------------------------------------------------------- T3 the text twin
def test_text_twin_equals_clean_phone_s_on_generated_inputs():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    compat = _load("demo_phone_compat_twin", Path(__file__).resolve().parent / "test_demo_phone_compat.py")
    inputs = [raw for raw, _ in compat.CASES] + [None, math.nan, "", " ", "x", "X", "1", "5552468100x", 5552468100]
    r = P.twin_equivalence(K.clean_phone_s, K.clean_phone_re, inputs, required=("str", "NoneType"))
    print(f"\n[twin-text] {r['twin']} vs {r['original']}: {r['rows']} generated inputs, differing (type or code "
          f"points) {r['bit_differing']}; result classes {r['result_classes']}")
    assert r["holds"], r
    ctl = P.twin_equivalence(K.clean_phone_s, K.clean_phone_mut, inputs, required=("str", "NoneType"))
    print(f"[twin-text-control] clean_phone_mut: differing {ctl['bit_differing']} -> "
          f"{'RED as required' if not ctl['holds'] else 'GREEN: THE CONTROL DID NOT FAIL'}")
    assert not ctl["holds"]
