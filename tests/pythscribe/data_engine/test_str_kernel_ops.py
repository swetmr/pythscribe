"""String operations inside `engine=wasm` kernels: equal to CPython, at kernel speed.

The forms whose lowering is specialised for speed -- `x in s` / `x not in s` (`PyUnicode_Contains`: an ASCII literal's
exact byte set for a one-byte needle, else the contains helper), character iteration (`for c in s`, comprehensions,
generators: an ASCII character's view shared within the call, as CPython shares its ASCII singletons), and the byte
copies of every string helper -- are checked three ways:

* VALUES: every kernel of `str_kernel_ops_kernels.py` x a generated catalogue of strings (empty, every single ASCII
  character, 2/3/4-byte code points, combining marks, NUL, every length 0-70 with and without a wide code point, long
  and very long) x three hosts (pandas `str`, pandas `string[pyarrow]`, polars `String`), each cell against the same
  host's CPython path (`s.map(f)` / `map_elements(f)`), value and type. No cell may be refused.
* SPEED, deterministically: the WASM instructions a row executes (wasmtime fuel, `wasm(f, fuel=N)`: a row over N
  exhausts the budget, loudly) stay under a ceiling pinned per kernel row; the pre-specialisation lowering exceeds it.
* SPEED, measured: the in-kernel time per row against CPython's, recorded (`soft_perf`: timing never gates).

Paired controls (a test-faults compiler): the pre-specialisation shapes (`str_contains_via_find`, `str_iter_fresh_copy`)
exhaust the fuel ceilings; the wrong-value mutants of the specialised shapes (`str_contains_set_wrong_half`,
`str_iter_cache_lo_only`, `str_copy_no_tail`) turn value cells RED.
"""
from __future__ import annotations

import math
import random
import statistics
import time
import warnings

import pytest

import str_kernel_ops_kernels as SK
from conftest import soft_perf
from m3_common import compiler_fault, engine_env  # noqa: F401 -- fixtures

pd = pytest.importorskip("pandas")
pl = pytest.importorskip("polars")
pytest.importorskip("pyarrow")


def catalogue() -> list:
    vals = ["", "a", "5", "ab", "abc", "0123456789", "(555) 123-4567", " 555.246.8100 ", "+1 (555) 321-0000 ext 9",
            "é", "aé5", "５555-246-8100", "٥٥٥١٢٣٤٥٦٧", "😀", "a😀b5", "😀😀5😀", "\x00", "a\x00b", "\x7f", "\x80",
            "߿", "ࠀ", "￿", "\U00010000", "\U0010ffff", "é", "Ω≈ç√", "中文5号", "\t a \t",
            "aaaaaaaaaa", "5" * 31, "5" * 32, "5" * 33, "é" * 16, "é" * 17, "x" * 64, "abcabc-abc-5",
            "".join(chr(i) for i in range(128)), "".join(chr(i) for i in range(127, -1, -1)),
            ("0123456789 -()abc" * 15)[:240], "aé😀5-" * 200, "ab" * 600]
    vals += [chr(i) for i in range(1, 128)]
    for n in range(0, 71):
        a = "".join("abc5-0123456789 "[i % 16] for i in range(n))
        vals += [a, a[: n // 2] + "é" + a[n // 2:], a[: n // 3] + "😀" + a[n // 3:]]
    seen: set = set()
    return [v for v in vals if not (v in seen or seen.add(v))]


VALS = catalogue()


def _same(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, float) and math.isnan(a):
        return math.isnan(b)
    return a == b


def _pl_dtype(want):
    w = next((x for x in want if x is not None), "")
    return {str: pl.String, bool: pl.Boolean, int: pl.Int64, float: pl.Float64}[type(w)]


HOSTS = ("pandas str", "pandas string[pyarrow]", "polars")


def mismatches(fn, host: str, vals=VALS) -> list:
    """The cells of `fn` on `host` whose engine result differs from the host's CPython path (a refusal: every cell)."""
    from pythscribe import wasm

    u = wasm(fn, fallback="raise")
    if host == "polars":
        rd = _pl_dtype([fn(v) for v in vals])
        oracle = pl.Series("x", vals).map_elements(fn, return_dtype=rd).to_list()
        try:
            got = pl.Series("x", vals).to_frame().select(pl.col("x").map_batches(u, return_dtype=rd)).to_series() \
                .to_list()
        except Exception as e:  # noqa: BLE001 -- a refusal fails every cell, named
            return [(v, f"{type(e).__name__}: {e}") for v in vals]
    else:
        dt = "str" if host == "pandas str" else "string[pyarrow]"
        oracle = pd.Series(vals, dtype=dt).map(fn).tolist()
        try:
            got = pd.Series(vals, dtype=dt).map(u, engine=wasm).tolist()
        except Exception as e:  # noqa: BLE001
            return [(v, f"{type(e).__name__}: {e}") for v in vals]
    assert len(got) == len(oracle) == len(vals)
    return [(v, f"{g!r} != {o!r}") for v, g, o in zip(vals, got, oracle) if not _same(g, o)]


@pytest.mark.parametrize("host", HOSTS)
def test_str_kernel_ops_equal_cpython_on_the_generated_catalogue(engine_env, host):
    bad = {}
    for fn in SK.KERNELS:
        m = mismatches(fn, host)
        if m:
            bad[fn.__name__] = m[:3]
    assert not bad, bad
    # non-vacuity: the catalogue spans the arms (empty, ASCII, every UTF-8 width, both sides of 32 and 64 bytes)
    widths = {len(c.encode("utf-8")) for v in VALS for c in v}
    assert widths == {1, 2, 3, 4}
    lens = {len(v.encode("utf-8")) for v in VALS}
    assert {0, 1, 3, 4, 7, 8, 31, 32, 33, 64, 65} <= lens and max(lens) > 1000


# ------------------------------------------------------------------------------------------------- fuel ceilings
def _rows(kind: str, n: int) -> list:
    rng = random.Random(7)
    if kind == "phone":
        forms = ("({a}) {b}-{c}", " {a}.{b}.{c} ", "{a}-{b}-{c}", "+1 {a} {b} {c}", "{a}{b}{c}", "call {a}-{b}")
        return [rng.choice(forms).format(a=rng.randint(100, 999), b=rng.randint(100, 999), c=rng.randint(1000, 9999))
                for _ in range(n)]
    return ["".join(rng.choice("0123456789 -()abc") for _ in range(240)) for _ in range(n)]


# (kernel, rows, the fuel ceiling per row): the specialised lowering's count + about 15 %; the pre-specialisation
# lowering of the same kernel executes 1.3-3.8x the specialised count (measured: digit count 132.5k vs 35.4k per
# 240-character row, iteration 43.1k vs 28.2k, filtered join 153.9k vs 68.3k, clean_phone 11.7k vs 8.8k)
FUEL_ROWS = [
    ("in_digits", "long240", 41_000),
    ("iter_count", "long240", 33_000),
    ("iter_join_digits", "long240", 79_000),
    ("clean_phone", "phone", 10_100),
    ("in_digits", "phone", 3_900),
]


def _fuel_run(name: str, kind: str, ceiling: int):
    from pythscribe import wasm

    fn = getattr(SK, name)
    s = pd.Series(_rows(kind, 400), dtype="str")
    got = s.map(wasm(fn, fallback="raise", fuel=ceiling), engine=wasm)
    assert got.tolist() == s.map(fn).tolist()


@pytest.mark.parametrize("name,kind,ceiling", FUEL_ROWS)
def test_str_kernel_ops_fuel_per_row_under_its_ceiling(engine_env, name, kind, ceiling):
    _fuel_run(name, kind, ceiling)


@pytest.mark.parametrize("fault,rows", [
    ("str_contains_via_find", [("in_digits", "long240", 41_000), ("clean_phone", "phone", 10_100),
                               ("in_digits", "phone", 3_900)]),
    ("str_iter_fresh_copy", [("iter_count", "long240", 33_000)]),
])
def test_control_the_pre_specialisation_lowering_exceeds_the_fuel_ceiling(compiler_fault, fault, rows):
    compiler_fault(fault)
    from pythscribe.runtime import FuelExhausted

    for name, kind, ceiling in rows:
        with pytest.raises(FuelExhausted):
            _fuel_run(name, kind, ceiling)
        # the same kernel under a generous budget still runs (the fault is a slower shape, not a wrong one)
        _fuel_run(name, kind, ceiling * 10)


@pytest.mark.parametrize("fault,kernel,vals", [
    ("str_contains_set_wrong_half", "in_digits", ["0123456789", "a5b", "(555) 123-4567"]),
    ("str_contains_set_wrong_half", "iter_join_digits", ["(555) 123-4567"]),
    ("str_iter_cache_lo_only", "iter_join", ["".join(chr(i) for i in range(1, 128))]),
    ("str_copy_no_tail", "j_slices", ["0123456789-abcdefghij"]),
    ("str_copy_no_tail", "j_join_list", ["0123456789"]),
])
def test_control_a_wrong_specialised_shape_turns_value_cells_red(compiler_fault, fault, kernel, vals):
    fn = getattr(SK, kernel)
    assert mismatches(fn, "pandas str", vals) == []  # the release compiler: EQUAL
    compiler_fault(fault)
    assert mismatches(fn, "pandas str", vals), f"{fault} left {kernel} EQUAL on {vals!r}"


# ------------------------------------------------------------------------------------------- measured (soft)
SPEED_ROWS = [  # (kernel, rows, the in-kernel speed-up over CPython it is expected to keep, recorded softly)
    ("in_digits", "long240", 2.0),
    ("iter_join_digits", "long240", 1.6),
    ("iter_count", "long240", 1.5),
    ("clean_phone", "phone", 1.6),
]


@pytest.mark.parametrize("name,kind,floor", SPEED_ROWS)
def test_str_kernel_ops_speed_vs_cpython_is_recorded(engine_env, name, kind, floor):
    from pythscribe import wasm

    fn = getattr(SK, name)
    s = pd.Series(_rows(kind, 4000 if kind == "phone" else 1000), dtype="str")
    u = wasm(fn, fallback="raise")
    assert s.map(u, engine=wasm).tolist() == s.map(fn).tolist()
    vals = s.tolist()
    inv, cpy = [], []
    for _ in range(7):
        s.map(u, engine=wasm)
        inv.append(u.last_timing["invoke_ns"])
        t = time.perf_counter_ns()
        for v in vals:
            fn(v)
        cpy.append(time.perf_counter_ns() - t)
    assert all(math.isfinite(x) and x > 0 for x in inv + cpy)
    ratio = statistics.median(cpy) / statistics.median(inv)
    with warnings.catch_warnings():
        warnings.simplefilter("default")
        soft_perf(ratio >= floor, f"{name} on {kind}: in-kernel {ratio:.2f}x CPython (expected >= {floor}x)")


# ------------------------------------------------------------------------- the code-point-length rejection
# Every operation that searches rejects a needle with MORE CODE POINTS than the row before searching (CPython:
# `len1 < len2`). On a row of wide code points the needle can have more code points and FEWER bytes, so a byte-length
# test admits it and the byte search runs in O(n*m). Rows `"a" * k + W * k`, the needle `"a" * (len(row) + 1)`; the
# ceiling is linear in the row (the guarded rows measure 250-470 instructions per code point), the unguarded search
# is quadratic. The ASCII row (equal widths) is the arm a byte test alone already rejects.
CPLEN_WIDE = {"ascii": "b", "2-byte": "é", "3-byte": "中", "4-byte": "😀"}


def _cplen_ceiling(row: str) -> int:
    return 500 * len(row) + 100_000


def _cplen_run(fn, wide: str, k: int, factor: int = 1):
    from pythscribe import wasm

    row = "a" * k + wide * k
    s = pd.Series([row, row[: k + 1], ""], dtype="str")
    got = s.map(wasm(fn, fallback="raise", fuel=factor * _cplen_ceiling(row)), engine=wasm)
    want = s.map(fn)
    assert got.tolist() == want.tolist()
    assert [type(x) for x in got.tolist()] == [type(x) for x in want.tolist()]


@pytest.mark.parametrize("width", list(CPLEN_WIDE))
@pytest.mark.parametrize("fn", SK.CPLEN_KERNELS, ids=lambda f: f.__name__)
def test_str_kernel_ops_longer_needle_rejected_before_searching(engine_env, fn, width):
    _cplen_run(fn, CPLEN_WIDE[width], 1000)


# the operations that reach the rejection through `cp_longer` (contains, split, partition, replace); find / rfind /
# count / startswith / endswith keep their own code-point bound (`end - start < len(sub)`) in the find helper
CPLEN_GUARDED = ["cpl_in", "cpl_not_in", "cpl_split", "cpl_rsplit", "cpl_partition", "cpl_rpartition", "cpl_replace"]


@pytest.mark.parametrize("name", CPLEN_GUARDED)
def test_control_the_dropped_cplen_rejection_exceeds_the_fuel_ceiling(compiler_fault, name):
    compiler_fault("str_cplen_guard_dropped")
    from pythscribe.runtime import FuelExhausted

    fn = getattr(SK, name)
    for width in ("2-byte", "3-byte", "4-byte"):
        with pytest.raises(FuelExhausted):
            _cplen_run(fn, CPLEN_WIDE[width], 1000)
    # a wrong-speed fault, not a wrong value: the same rows under a generous budget are equal, and the equal-width
    # row stays under its ceiling (the byte test rejects it)
    _cplen_run(fn, CPLEN_WIDE["4-byte"], 1000, factor=200)
    _cplen_run(fn, CPLEN_WIDE["ascii"], 1000)
