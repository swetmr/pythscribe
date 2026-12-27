"""A string operation and a maths call in ONE engine kernel, on every host, against CPython 3.14.7.

The kernels are generated (`_gen_str_math.py` -> `str_math_kernels.py`; the module must equal the generator's
output). Every cell of every kernel is the engine's result compared with CPython's own run of the function on the
same host. A float cell that differs is classified, never waved through: when the kernel calls a correctly rounded
routine (`exp`, `log`, `sin`, ...), the reference is the same function run with those routines correctly rounded
(MPFR, through gmpy2); the engine must equal that reference exactly, and the difference from the host's C library is
then the documented last-digit divergence. Any other differing cell is a defect.
"""
from __future__ import annotations

import math
import struct
import sys
import types
from pathlib import Path

import pytest

import _gen_str_math as G
import str_math_kernels as SM
from conftest import REPO, gate_import
from m3_common import compiler_fault, engine_env, engine_map  # noqa: F401 -- fixtures
from test_str_kernel_ops import HOSTS, VALS, _pl_dtype

sys.path.insert(0, str(REPO / "tests"))
import sweep_judge as J  # noqa: E402 -- THE shared exact judge


def _same(got, want) -> bool:
    """THE comparison of two cells: the shared exact judge (exact type, repr, f64 bits -- so the sign of a zero and a
    NaN's sign and payload -- hash, missing kind). Never a local `==` (which equates `+0.0` with `-0.0`)."""
    return J.equal(J.observe(want), J.observe(got))

pd = pytest.importorskip("pandas")
pl = pytest.importorskip("polars")
pytest.importorskip("pyarrow")
gmpy2 = gate_import("gmpy2")  # the MPFR reference: provisioned by the pip gate, its absence is a FAIL

SOURCES = {name: src for name, src, _ in G.kernels()}


def test_generated_module_is_current():
    assert Path(SM.__file__).read_text(encoding="utf-8") == G.render()
    assert len(SM.KERNELS) == len(SOURCES) > 500
    # non-vacuity: every string operation crossed with every maths call, in every shape
    names = {k.__name__ for k in SM.KERNELS}
    for s, _, _ in G.STR_OPS:
        for m, _, _, iv in G.MATHS:
            assert {f"k_{s}_{m}", f"p_{s}_{m}"} <= names
            if iv:
                assert {f"s_{s}_{m}_{f}" for f, _ in G.FEEDS} <= names


def _cr_math() -> types.ModuleType:
    """`math` with the routines the engine computes correctly rounded replaced by MPFR's correctly rounded ones."""
    ctx = gmpy2.context(precision=53, emin=-1073, emax=1024, subnormalize=True, round=gmpy2.RoundToNearest)

    def cr(f):
        def g(*a):
            with gmpy2.context(ctx):
                return float(f(*(gmpy2.mpfr(float(v)) for v in a)))
        return g

    m = types.ModuleType("math")
    m.__dict__.update({k: getattr(math, k) for k in dir(math) if not k.startswith("__")})
    m.exp, m.log, m.log2, m.sin, m.cos, m.atan = (cr(gmpy2.exp), cr(gmpy2.log), cr(gmpy2.log2), cr(gmpy2.sin),
                                                  cr(gmpy2.cos), cr(gmpy2.atan))
    m.pow = cr(lambda a, b: a ** b)
    return m


CR_MATH = _cr_math()


class _CRFloat(float):
    """A float whose `**` with a float exponent is correctly rounded (the `(x + 0.25) ** 0.5` kernels)."""

    def __pow__(self, e):
        return CR_MATH.pow(float(self), e)


def _cr_reference(name: str):
    src = SOURCES[name].replace("(x + 0.25) ** 0.5", "_CRFloat(x + 0.25) ** 0.5")
    ns = {"math": CR_MATH, "_CRFloat": _CRFloat}
    exec(compile("from __future__ import annotations\n" + src, f"<cr {name}>", "exec"), ns)  # noqa: S102
    return ns[name]


def _bits(v: float) -> int:
    return struct.unpack("<q", struct.pack("<d", v))[0]


def classify(fn, host: str) -> dict:
    """{'equal': n, 'host-last-digit': n, 'defect': [...], 'refused': reason or None} for `fn` on `host`."""
    from pythscribe import wasm

    u = wasm(fn, fallback="raise")
    if host == "polars":
        rd = _pl_dtype([fn(v) for v in VALS])
        oracle = pl.Series("x", VALS).map_elements(fn, return_dtype=rd).to_list()
        try:
            got = pl.Series("x", VALS).to_frame().select(pl.col("x").map_batches(u, return_dtype=rd)).to_series() \
                .to_list()
        except Exception as e:  # noqa: BLE001 -- a refusal is reported by name
            return {"equal": 0, "host-last-digit": 0, "defect": [], "refused": f"{type(e).__name__}: {e}"}
    else:
        dt = "str" if host == "pandas str" else "string[pyarrow]"
        oracle = pd.Series(VALS, dtype=dt).map(fn).tolist()
        try:
            got = engine_map(pd.Series(VALS, dtype=dt), u, engine=wasm).tolist()
        except Exception as e:  # noqa: BLE001
            return {"equal": 0, "host-last-digit": 0, "defect": [], "refused": f"{type(e).__name__}: {e}"}
    assert len(got) == len(oracle) == len(VALS)
    out = {"equal": 0, "host-last-digit": 0, "defect": [], "refused": None}
    ref = _cr_reference(fn.__name__) if fn.__name__ in SM.LIBM else None
    for v, g, o in zip(VALS, got, oracle):
        if _same(g, o):
            out["equal"] += 1
            continue
        r = ref(v) if ref is not None else None
        if r is not None and _same(g, r) and (
                (isinstance(g, float) and abs(_bits(g) - _bits(o)) == 1)
                or (isinstance(g, str) and g != o) or isinstance(g, bool)):
            out["host-last-digit"] += 1
        else:
            out["defect"].append((v[:20], repr(g)[:60], repr(o)[:60], None if r is None else repr(r)[:60]))
    return out


@pytest.mark.parametrize("host", HOSTS)
def test_str_and_maths_in_one_kernel_equal_cpython(engine_env, host):
    totals = {"equal": 0, "host-last-digit": 0, "defect": 0, "refused": 0}
    defects, refused = {}, {}
    for fn in SM.KERNELS:
        c = classify(fn, host)
        totals["equal"] += c["equal"]
        totals["host-last-digit"] += c["host-last-digit"]
        totals["defect"] += len(c["defect"])
        if c["defect"]:
            defects[fn.__name__] = c["defect"][:3]
        if c["refused"]:
            totals["refused"] += 1
            refused[fn.__name__] = c["refused"][:160]
    print(f"STR-MATHS {host}: kernels {len(SM.KERNELS)} cells {len(SM.KERNELS) * len(VALS)} {totals}",
          file=sys.stderr)
    assert not defects, defects
    assert not refused, refused
    assert totals["equal"] + totals["host-last-digit"] == len(SM.KERNELS) * len(VALS)


@pytest.mark.parametrize("fault, kernel", [
    ("engine_copysign_sign_dropped", SM.p_len_copysign),  # a maths mutant choosing a string result
    ("engine_round_nearest_dropped", SM.s_count_round_repeat),  # a maths mutant feeding a string operation
    ("str_copy_no_tail", SM.p_strip_sqrt),  # a string mutant around a maths value
    ("str_iter_cache_lo_only", SM.k_loop_log),  # a string mutant under a correctly rounded routine
])
def test_control_a_mutant_in_either_half_turns_cells_red(compiler_fault, fault, kernel):
    compiler_fault(fault)
    c = classify(kernel, "pandas str")
    assert c["defect"] and not c["refused"], (fault, c)  # wrong VALUES, not a refusal


def test_control_the_judge_sees_the_sign_of_zero_and_of_nan():
    """The judge's paired control: a cell that differs from CPython only in the sign of a zero, or in a NaN's sign,
    is NOT equal (a local `==` judge accepted `+0.0` for `-0.0`; `k_len_copysign("")` is CPython's `-0.0`)."""
    want = SM.k_len_copysign("")
    assert math.copysign(1.0, want) == -1.0 and want == 0.0
    assert _same(-0.0, want) and not _same(0.0, want)
    nan, neg_nan = float("nan"), -float("nan")
    assert _same(nan, nan) and not _same(neg_nan, nan)
    assert not _same(1, 1.0) and not _same(True, 1) and not _same(None, nan)
