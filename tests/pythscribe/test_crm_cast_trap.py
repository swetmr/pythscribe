"""#534 C1 gate `crm-cast-trap` (validation; requirements §4.2 route A, H8; user decision Q5 = A).

An out-of-range or NaN float->int cast in the blob TRAPS (`unreachable`), never LLVM's silent INT_MIN.
(a) the recipe probes, one per destination type, built with the recipe's flags READ from recipe.json:
    clean inputs return exactly, out-of-range inputs trap; two recipe mutants asserted SEPARATELY:
    (M1) the trap flag dropped -> the link fails on an undefined __ubsan_*; (M2) the instrumentation
    dropped -> the probes return the INT64_MIN / INT32_MIN sentinel.
(b) a planted unbounded `(int64_t) y` at cr_pow's entry traps on the |y| >= 2^63 H8 rows; the clean
    blob returns values on the same rows (the sandwich).
(c) the blob link's report names no __ubsan_* symbol (the build itself refuses one).
"""
from __future__ import annotations

import struct
import subprocess

import pytest

from _crm_support import BLOB_DIR, REPO, bcb, build, run_rows, unit_bytes

FIX = REPO / "tests" / "pythscribe" / "fixtures" / "crm"
POW = "third_party/core-math/src/binary64/pow/pow.c"
INT64_MIN, INT32_MIN = -(2 ** 63), -(2 ** 31)


def probe(tmp, drop: tuple[str, ...] = ()):
    """The cast probe built with the recipe's own flags (minus `drop`); (wasm bytes | None, link stderr)."""
    r = bcb.load_recipe()
    root = bcb.check_toolchain(r)
    flags = [f for f in r["cflags"] + r["sanitizer_cflags"] if f not in drop]
    o, w = tmp / "c.o", tmp / f"c_{len(drop)}_{'_'.join(d.split('=')[0][2:] for d in drop)}.wasm"
    subprocess.run([bcb.tool(root, "clang"), *flags, "-c", str(FIX / "cast_probe.c"), "-o", str(o)], check=True, capture_output=True)
    p = subprocess.run([bcb.tool(root, "wasm-ld"), "--no-entry", "--export=p64", "--export=p32", str(o), "-o", str(w)],
                       capture_output=True, text=True)
    return (w.read_bytes() if p.returncode == 0 else None), p.stderr


def call(wasm, fn, x):
    import wasmtime

    e = wasmtime.Engine()
    s = wasmtime.Store(e)
    inst = wasmtime.Instance(s, wasmtime.Module(e, wasm), [])
    try:
        return inst.exports(s)[fn](s, x)
    except wasmtime.Trap:
        return "TRAP"


CLEAN = {"p64": 2.0 ** 52, "p32": 2.0 ** 30}
OUT_OF_RANGE = {"p64": [1e300, -1e300, float("nan"), 2.0 ** 63], "p32": [2.0 ** 31, 1e300, -1e300, float("nan"), 2.0 ** 52]}


def test_recipe_probes_trap_per_destination_type(tmp_path):
    w, err = probe(tmp_path)
    assert w is not None, err
    for fn, x in CLEAN.items():
        assert call(w, fn, x) == int(x), f"{fn}({x}) must return exactly on its clean input"
    for fn, xs in OUT_OF_RANGE.items():
        for x in xs:
            assert call(w, fn, x) == "TRAP", f"{fn}({x}) must TRAP (route A)"


def test_m1_trap_flag_dropped_fails_the_link_on_ubsan(tmp_path):
    w, err = probe(tmp_path, drop=("-fsanitize-trap=float-cast-overflow",))
    assert w is None and "__ubsan_handle_float_cast_overflow" in err, err


def test_m2_instrumentation_dropped_returns_the_sentinel(tmp_path):
    w, err = probe(tmp_path, drop=("-fsanitize=float-cast-overflow",))
    assert w is not None, err
    for fn, xs in OUT_OF_RANGE.items():
        sentinel = INT64_MIN if fn == "p64" else INT32_MIN
        for x in xs:
            assert call(w, fn, x) == sentinel, f"M2: {fn}({x}) -- the sentinel, no trap"


def _bits(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


H8_POW = [([_bits(x), _bits(y)], None) for x in (0.5, 0.9999999999999999, 1.0000000000000002, 2.0, -2.0)
          for y in (2.0 ** 63, -(2.0 ** 64), 2.0 ** 64, 2.0 ** 70, 2.0 ** 1000, -(2.0 ** 1000))]


def test_planted_unbounded_cast_traps_on_the_h8_rows(tmp_path):
    clean = run_rows((BLOB_DIR / "pow.wasm").read_bytes(), "pow", H8_POW)
    assert "TRAP" not in clean, "the clean blob must return CR bits on every H8 row"
    src = tmp_path / "pow.c"
    s = (REPO / POW).read_text(encoding="utf-8")
    anchor = "double cr_pow (double x, double y) {"
    src.write_text(s.replace(anchor, anchor + " volatile int64_t __planted = (int64_t)y; (void)__planted;", 1), encoding="utf-8")
    out = tmp_path / "planted"
    build(out, units=["pow"], src_override=[f"{POW}={src}"])
    mut = run_rows(unit_bytes(out, "pow"), "pow", H8_POW)
    trapped = [H8_POW[i][0] for i, r in enumerate(mut) if r == "TRAP"]
    assert len(trapped) == len(H8_POW), f"the planted cast must trap on every out-of-int64 H8 row (y = 2^63, |y| >= 2^64; -2^63 itself is INT64_MIN, in range); trapped {len(trapped)}"


def test_blob_link_names_no_ubsan_symbol(tmp_path):
    res = build(tmp_path / "b", units=["pow", "trig"])
    log = (tmp_path / "b" / "build.log").read_text()
    assert "__ubsan" not in log
    assert res["measure"]["pow"]["need"] > 0


@pytest.fixture(autouse=True)
def _toolchain():
    from _crm_support import need_toolchain

    need_toolchain()

