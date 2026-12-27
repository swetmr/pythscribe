"""#493a M3 SPOTs (validation V1) through the SHIPPED pip `@wasm` server path: the division-family
cells C.4–C.7 (issue #519, a silent wrong value before M3), the restated #496 rule (C.5b), the
raising-cell-in-`try` rule (C.22) and the callee arm (C.18) of the D5c(iii) propagation gate.

Each SPOT names its expected LANE: `server` (admitted; the value / exception comes from the WASM
kernel: `server_calls` +1) or `refused` (compile-time refusal; the body runs as CPython:
`python_calls` +1). Either way the OUTCOME must be CPython's (a value of the same class with the same
IEEE bits, so a NaN's sign and payload and a zero's sign count; or the same exception class; and a list
argument's contents after the call). One documented cell (`_fmod_nan`, `docs/known-limitations.md`): the
NaN of `+inf // y` / `+inf % y` is the engine's documented one on every host, and CPython's there must be
one of the two C library forms.

Recorded deviation (evidence/m3-as-built.md): C.4's channel O (`oDiv2p53`, an operand past 2^53) is
LOUD on pip, like every channel-O cell (C.15): `OverflowError`, never the double-rounded value. The
glue/JS twin gives CPython's quotient. W16's pip column (`(2**53+1)/3` → the value) cannot hold on a
twin-less host; the SPOT asserts the loud outcome.
"""
from __future__ import annotations

import math
import struct

import pytest

from conftest import gate
from _fmod_nan import ENGINE_NAN, bits, cpython_forms, documented_cell  # noqa: E402 -- THE documented fmod NaN
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from numrepr_lanes import same_repr  # THE value judge (a float by its bits)
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import wasmtime_available

INF = math.inf


@pytest.fixture(autouse=True)
def _jit_on(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)


def _req():
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required for the server path")


def _module_src(src: str) -> str:
    out = ["from pythscribe import wasm\n"]
    for ln in src.splitlines(keepends=True):
        if ln.startswith("def f("):
            out.append("@wasm\n")
        out.append(ln)
    return "".join(out)


def _outcome(fn, args):
    """(kind, value-or-exception-class, list args after the call)."""
    args = [list(a) if isinstance(a, list) else a for a in args]
    try:
        r = fn(*args)
        res = ("ok", r)
    except Exception as e:  # noqa: BLE001 -- the exception CLASS is the datum
        res = ("err", type(e).__name__)
    return res, [a for a in args if isinstance(a, list)]


def _same(got, want) -> bool:
    (gk, gv), gl = got
    (wk, wv), wl = want
    if gk != wk or len(gl) != len(wl):
        return False
    if gk == "ok" and not same_repr(gv, wv):
        return False
    if gk == "err" and gv != wv:
        return False
    return all(len(x) == len(y) and all(same_repr(p, q) for p, q in zip(x, y)) for x, y in zip(gl, wl))


DIV = "def f(a: float, b: float) -> float:\n    return a / b\n"
FLOORDIV = "def f(a: float, b: float) -> float:\n    return a // b\n"
MOD = "def f(a: float, b: float) -> float:\n    return a % b\n"
IDIV = "def f(a: int, b: int) -> float:\n    return a / b\n"
C5B = "def f(a: float, b: float) -> float:\n    try:\n        r = a / b\n    except ZeroDivisionError:\n        r = -1.0\n    return r\n"
C22_1 = ("def f(out: list[float], a: float) -> None:\n    try:\n        out[0] = 1.0 / a\n"
         "    except ZeroDivisionError:\n        pass\n")
C22_1V = ("def f(out: list[float], a: float) -> None:\n    try:\n        out[0] = 1.0 / a\n"
          "    except ValueError:\n        pass\n")
C22_2 = ("def f(xs: list[float], n: int, d: float) -> float:\n    acc = 0.0\n    i = 0\n    try:\n"
         "        while i < n:\n            acc = acc + xs[i] / d\n            i = i + 1\n"
         "    except ZeroDivisionError:\n        acc = -1.0\n    return acc\n")
INV = "def inv(a: float) -> float:\n    return 1.0 / a\n\n"
C18_1 = INV + "def f(xs: list[float], a: float) -> None:\n    r = inv(a)\n    xs[0] = r + 1.0\n"
C18_2 = INV + "def f(xs: list[float], a: float) -> float:\n    return xs[int(inv(a))]\n"
INTF = "def f(x: float) -> int:\n    return int(x)\n"
C18_3 = INV + "def f(a: float) -> float:\n    try:\n        r = inv(a)\n    except ZeroDivisionError:\n        r = -1.0\n    return r\n"

FLOOR_INT = "import math\ndef f(a: int) -> int:\n    return math.floor(a)\n"
CEIL_INT = "import math\ndef f(a: int) -> int:\n    return math.ceil(a)\n"
B1_REVIEW = (INV + "def f2(xs: list[float], a: float) -> None:\n    r = inv(a)\n    xs[0] = r\n\n"
             "def f(xs: list[float], a: float) -> None:\n    return f2(xs, a)\n")
B1_C14 = ("def g(xs: list[int], i: float) -> None:\n    xs[0] = xs[i]\n\n"
          "def f(xs: list[int], i: float) -> None:\n    g(xs, i)\n")
B1_MIXED = ("def g(xs: list[float], a: float, b: int) -> None:\n    xs[0] = a if b > 0 else b\n\n"
            "def f(xs: list[float], a: float, b: int) -> None:\n    g(xs, a, b)\n")

# (id, source, args, expected lane)
M3_SPOTS = [
    # W19 / C.5 (#519): the zero divisor raises ZeroDivisionError from the kernel (channel E)
    ("W19-div", DIV, (1.0, 0.0), "server"),
    ("519-div00", DIV, (0.0, 0.0), "server"),
    ("W19-negzero", DIV, (1.0, -0.0), "server"),
    ("519-floordiv0", FLOORDIV, (1.0, 0.0), "server"),
    ("519-mod0", MOD, (1.0, 0.0), "server"),
    # W17/W18 / C.6, C.7 (#519): CPython's float_floor_div / float_rem, incl. the ±inf rows
    ("519-inf-floordiv", FLOORDIV, (INF, 1.0), "server"),
    ("519-neg-floordiv-inf", FLOORDIV, (-1.0, INF), "server"),
    ("519-mod-inf", MOD, (1.0, INF), "server"),
    ("519-negmod-inf", MOD, (-1.0, INF), "server"),
    ("W17", FLOORDIV, (1.0, 0.1), "server"),
    ("W18", MOD, (1.0, 0.1), "server"),
    ("W18-subnormal", MOD, (1e300, 3.498e-309), "server"),
    ("signed-zero-floordiv", FLOORDIV, (-0.0, 1.0), "server"),
    ("signed-zero-mod", MOD, (0.0, -1.0), "server"),
    # W16 / C.4: Int/Int `/` exact, and #519 idiv(1, 0)
    ("W16-exact", IDIV, (7, 2), "server"),
    ("519-idiv10", IDIV, (1, 0), "server"),
    # C.5b / C.22: a division in a try body is refused (the #496 rule / the D5c(iii) gate), so the
    # handler runs on the CPython fallback and the caller's list is CPython's
    ("C.5b", C5B, (1.0, 0.0), "refused"),
    ("C.22-1", C22_1, ([7.5], 0.0), "refused"),
    # #515 / PLAN_445 (requirements D5c option (ii)): the cell stops at its raise site, so the
    # D5c(iii) refusal is lifted; the ZeroDivisionError escapes the ValueError handler and `out`
    # stays CPython's [7.5] on the WASM kernel itself
    ("C.22-1-valueerror", C22_1V, ([7.5], 0.0), "server"),
    ("C.22-2", C22_2, ([1.0, 2.0, 3.0], 3, 0.0), "refused"),
    # C.18 x3: the callee arm; `f` is refused (the pip kernel source is per-function, and the
    # gate refuses the non-tail call), so the outcome is CPython's: ZeroDivisionError, never a
    # WasmTrap, and `xs` unchanged
    ("C.18-1", C18_1, ([7.5], 0.0), "refused"),
    ("C.18-2", C18_2, ([7.5, 8.5], 0.0), "refused"),
    ("C.18-3", C18_3, (0.0,), "refused"),
    # W14 / C.1 (#520): the Int/Float compare is exact
    ("W14", "def f(a: int, b: float) -> bool:\n    return a == b\n", (2**53 + 1, 2.0**53), "server"),
    ("W14-lt", "def f(a: int, b: float) -> bool:\n    return b < a\n", (2**53 + 1, 2.0**53), "server"),
    ("C.2-chain", "def f(a: int, b: float, c: int) -> bool:\n    return a < b <= c\n", (2**53, 2.0**53, 2**53 + 1), "server"),
    # W20 / C.8 (#516): int(float)
    ("W20-trunc", INTF, (2.5,), "server"),
    ("W20-neg", INTF, (-2.7,), "server"),
    ("W20-negzero", INTF, (-0.0,), "server"),
    ("W20-nan", INTF, (math.nan,), "server"),
    ("W20-inf", INTF, (INF,), "server"),
    ("W20-ninf", INTF, (-INF,), "server"),
    # W22 / C.9: math.floor / math.ceil return an int
    ("W22", "import math\ndef f(x: float) -> int:\n    return math.floor(x)\n", (2.5,), "server"),
    ("W22-ceil", "import math\ndef f(x: float) -> int:\n    return math.ceil(x)\n", (-2.5,), "server"),
    ("W22-nan", "import math\ndef f(x: float) -> int:\n    return math.floor(x)\n", (math.nan,), "server"),
    # W23 / W24 / C.12 / C.13: the Bool cells
    ("W23neg", "def f(a: bool) -> int:\n    return -a\n", (True,), "server"),
    ("W23inv", "def f(a: bool) -> int:\n    return ~a\n", (True,), "server"),
    ("W23abs", "def f(a: bool) -> int:\n    return abs(a)\n", (True,), "server"),
    ("W24", "def f(a: bool, b: bool) -> bool:\n    return a & b\n", (True, True), "server"),
    ("W24-xor", "def f(a: bool, b: bool) -> bool:\n    return a ^ b\n", (True, False), "server"),
    # D5 negative shift count: ValueError from the kernel
    ("shift-neg", "def f(a: int, b: int) -> int:\n    return a << b\n", (1, -1), "server"),
    ("shift-neg-r", "def f(a: int, b: int) -> int:\n    return a >> b\n", (8, -1), "server"),
    # W25 / C.14 and W15 / C.3: Refuse cells (CPython's TypeError / exact compare via the fallback)
    ("W25", "def f(xs: list[int], i: float) -> int:\n    return xs[i]\n", ([1, 2], 1.0), "refused"),
    ("W25-range", "def f(n: float) -> int:\n    s = 0\n    for i in range(n):\n        s += i\n    return s\n", (3.0,), "refused"),
    ("W15", "def f(a: list[int], b: list[float]) -> bool:\n    return a == b\n", ([2**53 + 1], [2.0**53]), "refused"),
    # review B2 / C.9 keyed on the argument repr: math.floor/ceil of an Int is the identity (the f64
    # route double-rounds past 2^53: 9007199254740992); of a Bool, its int
    ("B2-floor-int", FLOOR_INT, (2**53 + 1,), "server"),
    ("B2-ceil-int", CEIL_INT, (-(2**53) - 1,), "server"),
    # the bare spelling: the pip kernel source is the def alone (no `from math import`), so `floor`
    # resolves to no function in the module: the B1 backstop refuses it (CPython runs it)
    ("B2-floor-bare", "from math import floor\ndef f(a: int) -> int:\n    return floor(a)\n", (2**53 + 1,), "refused"),
    ("B2-floor-bool", "import math\ndef f(a: bool) -> int:\n    return math.floor(a)\n", (True,), "server"),
    # review B1: a caller of a function refused in the codegen typed phase is never a WASM no-op.
    # The review's reproducer (`return f2(xs, a)` in a `-> None` body; f2 refused by D5c(iii)):
    # value witness xs == [0.5], raise witness ZeroDivisionError.
    ("B1-review-value", B1_REVIEW, ([7.5], 2.0), "refused"),
    ("B1-review-raise", B1_REVIEW, ([7.5], 0.0), "refused"),
    # the statement spelling into a callee refused for a NON-raise reason (C.14, A2 Mixed)
    ("B1-stmt-c14", B1_C14, ([1, 2], 0.0), "refused"),
    ("B1-stmt-mixed", B1_MIXED, ([7.5], 0.5, 1), "refused"),
]


def _oracle(src: str):
    ns: dict = {}
    exec(compile(src, "<oracle>", "exec"), ns)  # noqa: S102 -- the CPython oracle of a test witness
    return ns["f"]


_OP_OF = {FLOORDIV: "//", MOD: "%"}


def expected(src: str, args, want, lane: str = "server"):
    """The outcome a spot must show: CPython's, except a documented cell (`_fmod_nan.documented_cell`: float `//` /
    `%` of an infinite dividend) run by the engine (the server lane), where it is the engine's documented NaN and
    CPython's NaN must be one of the C library forms (anything else from CPython is RED here)."""
    op = _OP_OF.get(src)
    if lane != "server" or op is None or not documented_cell(op, args):
        return want
    (kind, v), lists = want
    assert kind == "ok" and type(v) is float and bits(v) in cpython_forms(args), (op, args, want)
    return ("ok", struct.unpack("<d", struct.pack("<Q", ENGINE_NAN))[0]), lists


@pytest.mark.parametrize("spot", M3_SPOTS, ids=[s[0] for s in M3_SPOTS])
def test_m3_division_cell_spots(spot, import_source):
    from pythscribe import binding_of

    _req()
    sid, src, args, lane = spot
    m = import_source(_module_src(src), f"m3_{sid.replace('.', '_').replace('-', '_')}")
    b = binding_of(m.f)
    b.ensure_compiled()
    want = expected(src, args, _outcome(_oracle(src), args), lane)
    py0, sv0 = b.python_calls, b.server_calls
    got = _outcome(m.f, args)
    assert _same(got, want), f"{sid}: pip {got!r}, CPython {want!r}"
    if lane == "server":
        assert b.mode == "server", f"{sid}: must run on the server lane ({b.mode}: {b.mode_reason})"
        # never the Python body; a RAISING server call (channel E) is not counted as a completed
        # server call, so the server marker is +1 on a value and +0/+1 on a raise
        assert b.python_calls - py0 == 0, f"{sid}: the Python body must not run"
        assert b.server_calls - sv0 in ((1,) if got[0][0] == "ok" else (0, 1)), f"{sid}: lane markers"
    else:
        assert b.mode != "server", f"{sid}: must be refused at compile time, got mode {b.mode}"
        assert (b.server_calls - sv0, b.python_calls - py0) == (0, 1), f"{sid}: fallback marker"


def test_w16_520_channel_o_is_loud_on_pip(import_source):
    """C.4 channel O (`oDiv2p53`): `(2**53+1)/3` is never the double-rounded value on pip; it is the
    loud channel-O OverflowError (the twin-less host), while CPython returns 3002399751580331.0."""
    from pythscribe import binding_of

    _req()
    m = import_source(_module_src(IDIV), "m3_w16_520")
    b = binding_of(m.f)
    b.ensure_compiled()
    assert b.mode == "server", (b.mode, b.mode_reason)
    assert _oracle(IDIV)(2**53 + 1, 3) == 3002399751580331.0
    with pytest.raises(OverflowError):
        m.f(2**53 + 1, 3)


def test_w20_channel_o_is_loud_on_pip(import_source):
    """C.8 channel O (`oI64`): `int(1e19)` is never a saturated value on pip; it is the loud channel-O
    OverflowError of the twin-less host (CPython returns the big int 10**19)."""
    from pythscribe import binding_of

    _req()
    m = import_source(_module_src(INTF), "m3_w20_ovf")
    b = binding_of(m.f)
    b.ensure_compiled()
    assert b.mode == "server", (b.mode, b.mode_reason)
    assert _oracle(INTF)(1e19) == 10**19
    for x in (1e19, 9.3e18, -1e19):
        with pytest.raises(OverflowError):
            m.f(x)


def _f(q: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", q))[0]


def test_control_the_spot_judge_sees_the_nan_sign_and_the_documented_cell_is_exact():
    """The judge's paired control: a NaN with the other sign or another payload, and a zero with the other sign,
    are RED (the earlier judge took any NaN for any NaN, so `519-inf-floordiv` could not see the sign of the NaN
    `fmod` creates). The documented cell expects the engine's NaN EXACTLY (CPython's other C library form is RED
    there), applies to that cell only, and refuses a CPython NaN that is neither C library's form."""
    nan, neg, pay = _f(0x7FF8000000000000), _f(0xFFF8000000000000), _f(0x7FF8000000000001)
    for a, b in ((nan, neg), (neg, nan), (nan, pay), (0.0, -0.0)):
        assert not _same((("ok", a), []), (("ok", b), [])), (a, b)
        assert _same((("ok", a), []), (("ok", a), []))
    want = expected(FLOORDIV, (INF, 1.0), _outcome(_oracle(FLOORDIV), (INF, 1.0)))
    assert bits(want[0][1]) == ENGINE_NAN
    assert not _same((("ok", nan), []), want)  # the dividend-sign NaN where the engine's is documented: RED
    assert _same((("ok", neg), []), want)
    for args in ((-1.0, INF), (1.0, INF), (-INF, 0.0)):  # not documented cells: CPython's outcome itself
        w = _outcome(_oracle(FLOORDIV), args)
        assert expected(FLOORDIV, args, w) is w
    w = _outcome(_oracle(FLOORDIV), (INF, 1.0))  # the Python body runs: CPython's own bits
    assert expected(FLOORDIV, (INF, 1.0), w, "refused") is w
    with pytest.raises(AssertionError):  # a CPython NaN that no C library's fmod gives
        expected(MOD, (INF, 1.0), (("ok", pay), []))