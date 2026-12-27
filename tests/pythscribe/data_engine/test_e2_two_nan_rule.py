"""The documented two-NaN rule of the inclusion checker (`engine_host_divergences.json`, entry `two-nan-propagation`;
`engine_math_sweep.two_nan_verdict`, read by `e2_inclusion.judge_cell` and the helper sweep), and the exact judging of
every other NaN cell on every host (another host by its record of CPython's outcomes, `host_outcomes.py`,
`engine_math_sweep.host_oracle_outcomes`).

The owner's rule, exactly: when BOTH operands of float `+ - * /` (2026-11-20) or of `math.fmod` (2026-11-13) are NaN,
which NaN comes back is the CPU's, the C compiler's or the C library's choice, and CPython differs between hosts
(Windows' CPython returns the second NaN of `nan + -nan`, Linux's the first). Such a cell must be A NaN, the operand
NaN its row of the list allows -- per host for CPython and NumPy, once for the engine. Nothing else is documented: a
single NaN operand (quiet or signalling, either sign, either position), every non-NaN result and every other
operation's two-NaN result (`//`, `%`, `math.atan2`, ...) are exact bit for bit on every host.

  * the list itself: it documents exactly the owner's set (the reader refuses any other: the paired control adds
    `%`, `//`, `math.atan2`, `**` or drops one, RED); every operation has an engine row and a row per host; each
    recorded witness is inside its row; this host's rows match what CPython and NumPy return here;
  * the judge: the Windows witness (CPython `0xfff8...`, engine `0x7ff8...`) is documented on Windows and RED on Linux;
    the Windows `%` cells (two NaNs; one signalling NaN) are judged exactly by the Windows record and RED there,
    and a planted wider list / no host model accept them (the controls); another host's cell is its recorded
    outcome, and a cell missing from the record is an error;
  * the paired controls (RED): a one-NaN cell whose result has a flipped sign, payload or quiet bit; a two-NaN cell
    that returns a non-NaN, a NaN that is neither operand's, or an engine NaN outside its row;
  * through the SHIPPED compiler: the Windows witness's kernel (`v + y`, both floats) is established on every host with
    its two-NaN cells documented; the exact judge planted back fails it on Windows; a planted engine that
    flips a one-NaN result's sign, or returns `0.0` for two NaN operands, fails it on every host; the `%`
    kernel (and `%` of an int by a float, whose dividend is never infinite) is established on Linux and NOT on
    Windows, and the planted quiet-only axis establishes `%` of an int by a float again.
"""
from __future__ import annotations

import math
import struct
from pathlib import Path

import pytest

from conftest import gate_import
from m3_common import compiler_fault, engine_env  # noqa: F401 -- fixtures

np = gate_import("numpy")
gate_import("pandas")

import e2_inclusion as S  # noqa: E402
import engine_math_sweep as M  # noqa: E402

REPO = Path(__file__).resolve().parents[3]


def f(q: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", q))[0]


def q(v) -> int:
    return struct.unpack("<Q", struct.pack("<d", float(v)))[0]


NAN, NEG_NAN = f(0x7FF8000000000000), f(0xFFF8000000000000)
PAY, NEG_PAY = f(0x7FF8000000000001), f(0xFFF80000DEADBEEF)
SNAN, NEG_SNAN = f(0x7FF0000000000001), f(0xFFF00000DEADBEEF)
# the documented set: float `+ - * /` (computed by the engine) and `math.fmod` (refused: no engine result)
ARITH = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b, "/": lambda a, b: a / b}
DOCUMENTED = dict(ARITH, **{"math.fmod": math.fmod})
# judged exactly on every cell, two NaN operands included
EXACT_TWO = {"//": lambda a, b: a // b, "%": lambda a, b: a % b, "math.atan2": math.atan2}
OPS = dict(ARITH, **EXACT_TWO)


@pytest.fixture
def measured_on_linux(monkeypatch):
    """The rows whose sides are glibc's results, written into the test (not measured here), judge them as the
    derivation does on the host they come from: `linux-x86_64` is "this host" (its outcome is the given one) and every
    other host is judged through its record (`host_outcomes.py`). On a Linux host this changes nothing; on Windows it
    judges the Windows side through the committed Windows record, which the record check pins to this host's
    CPython (`test_host_outcomes.py`)."""
    monkeypatch.setattr(M, "this_host", lambda: "linux-x86_64")


# ------------------------------------------------------------------------------------------------ the list
def test_the_list_covers_every_operation_on_every_host_and_its_witnesses_are_inside_their_rows():
    e = M._divergence_list()
    assert set(e["ops"]) == set(DOCUMENTED) == M.OWNER_DOCUMENTED_OPS
    assert {"linux-x86_64", "windows-x86_64"} <= set(e["hosts"])
    for op in e["ops"]:
        assert set(e["engine"][op]) <= {"first", "second"}
        assert bool(e["engine"][op]) == (op in ARITH)  # `math.fmod` is not compiled: no engine NaN is allowed
        for h, row in e["hosts"].items():
            for side in ("cpython", "numpy"):
                assert row[side][op] and set(row[side][op]) <= {"first", "second"}, (h, side, op)
    for w in e["witnesses"]:
        ops = [f(int(x, 16)) for x in w["operands"]]
        assert w["choice"] in e["hosts"][w["host"]][w["implementation"]][w["op"]]
        assert q(M.nan_of(w["choice"], ops)) == int(w["result"], 16)
        if "engine" in w:
            assert q(M.nan_of(e["engine"][w["op"]][0], ops)) == int(w["engine"], 16)
    win = next(w for w in e["witnesses"] if w["host"] == "windows-x86_64")
    assert win["op"] == "+" and win["choice"] == "second" and e["engine"]["+"] == ["first"]


WIDER_OPS = ["+", "-", "*", "/", "//", "%", "math.atan2"]


def _planted_entry(ops: list[str]) -> dict:
    """The shipped entry with its operation set replaced by `ops` (every row carries `ops`, so only the set differs)."""
    import copy

    e = copy.deepcopy(M._divergence_list())
    e["ops"] = list(ops)
    for row in [e["engine"]] + [r for sides in e["hosts"].values() for k, r in sides.items() if k != "label"]:
        keep = {k: v for k, v in row.items() if k in ("how", "label", "kept")}
        row.clear()
        row.update(keep, **{op: ["first", "second"] for op in ops})
    return e


@pytest.mark.parametrize("ops", [WIDER_OPS, ["+", "-", "*", "/", "math.fmod", "%"],
                                 ["+", "-", "*", "/", "math.fmod", "//"],
                                 ["+", "-", "*", "/", "math.fmod", "math.atan2"],
                                 ["+", "-", "*", "/", "math.fmod", "**"], ["+", "-", "*", "/"],
                                 ["+", "-", "*", "math.fmod"]])
def test_control_a_list_documenting_any_other_set_is_red(ops):
    """The reader admits exactly the owner's set: a list that adds any other operation (`//`, `%`,
    `math.atan2`, `**`) or drops one is refused before any judge reads it."""
    assert M.check_divergence_entry(_planted_entry(sorted(M.OWNER_DOCUMENTED_OPS)))  # the planting itself is valid
    with pytest.raises(ValueError, match="owner's rule"):
        M.check_divergence_entry(_planted_entry(ops))
    # the `ops` field alone naming another set (every row unchanged) is refused
    for extra in (["%"], ["/"]):
        e = _planted_entry(sorted(M.OWNER_DOCUMENTED_OPS))
        e["ops"] = sorted(set(e["ops"]) ^ set(extra))
        with pytest.raises(ValueError, match="owner's rule"):
            M.check_divergence_entry(e)
    # a row keeping a signalling NaN for an operation outside the set is refused
    e = _planted_entry(sorted(M.OWNER_DOCUMENTED_OPS))
    e["hosts"]["windows-x86_64"]["cpython"]["kept"] = ["math.fmod", "%"]
    with pytest.raises(ValueError, match="keeps a signalling NaN"):
        M.check_divergence_entry(e)
    # a row naming an extra operation (the `ops` set unchanged) is refused too
    e = _planted_entry(sorted(M.OWNER_DOCUMENTED_OPS))
    e["hosts"]["windows-x86_64"]["cpython"]["%"] = ["second"]
    with pytest.raises(ValueError, match="owner's rule"):
        M.check_divergence_entry(e)


def test_the_two_nan_remainder_is_exact_and_red_on_windows_and_documented_under_a_wider_list(measured_on_linux):
    """`0x7ff8000000000001 % 0xfff80000deadbeef`: Windows CPython the second NaN (recorded), the engine the first.
    Shipped list: not a documented cell, judged exactly: RED on the Windows record, exact on Linux. The wider list
    planted (bypassing the reader): DOCUMENTED -- the defect the owner's set closes."""
    ops = [PAY, NEG_PAY]
    sides = [("cpython", ("ok", PAY)), ("engine", ("ok", PAY))]  # this host's CPython: the first (glibc fmod)
    assert not M.two_nan_cell("%", ops)
    assert S.judge_cell("%", ops, sides, "linux-x86_64") == (True, "exact")
    ok, kind = S.judge_cell("%", ops, sides, "windows-x86_64")
    assert not ok and kind == "differs", kind
    planted = _planted_entry(WIDER_OPS)
    saved = M._divergence_list.cache
    M._divergence_list.cache = planted
    try:
        assert S.judge_cell("%", ops, sides, "windows-x86_64") == (True, "documented")
    finally:
        M._divergence_list.cache = saved
    with pytest.raises(ValueError):
        M.check_divergence_entry(planted)


def test_a_negative_divisor_quietens_the_signalling_remainder_on_every_host(measured_on_linux):
    """`float_rem`'s sign fix-up (`mod += wx` when the signs differ; a NaN is not negative) adds the divisor to the
    NaN `fmod` returned, and the SSE2 addition quietens it: `sNaN % -1.5` is the quiet NaN on Windows too (the
    record holds what CPython does there; a per-operation 'kept' rule would have called this cell RED)."""
    operands = [SNAN, -1.5]
    quiet = ("ok", f(q(SNAN) | 0x0008000000000000))
    sides = [("cpython", quiet), ("engine", quiet)]
    for host in ("linux-x86_64", "windows-x86_64"):
        assert S.judge_cell("%", operands, sides, host) == (True, "exact"), host
    kept = [("cpython", quiet), ("engine", ("ok", SNAN))]
    assert S.judge_cell("%", operands, kept, "windows-x86_64") == (False, "differs")


@pytest.mark.parametrize("operands", [(SNAN, 1.0), (1.0, SNAN), (NEG_SNAN, 1.0), (1.0, NEG_SNAN)])
def test_the_signalling_remainder_is_red_on_windows_and_accepted_without_the_host_model(operands, measured_on_linux):
    """A signalling NaN through float `%`: the UCRT's `fmod` keeps it (`0x7ff0000000000001`),
    glibc and the engine quieten it. Exact on this host; RED on the Windows record; the planted
    no-host model (this host's result on every host) accepts it."""
    nan = next(v for v in operands if v != v)
    quiet = ("ok", f(q(nan) | 0x0008000000000000))
    sides = [("cpython", quiet), ("engine", quiet)]
    assert S.judge_cell("%", list(operands), sides, "linux-x86_64") == (True, "exact")
    assert S.judge_cell("%", list(operands), sides, "windows-x86_64") == (False, "differs")
    win = M.host_oracle_outcomes("%", "cpython", list(operands), quiet, "windows-x86_64")
    assert [q(v[1]) for v in win] == [q(nan)]  # the witness: the signalling NaN itself, kept
    S._NO_HOST_MODEL[0] = True
    try:
        assert S.judge_cell("%", list(operands), sides, "windows-x86_64") == (True, "exact")
    finally:
        S._NO_HOST_MODEL[0] = False


def test_fmod_two_nan_row_keeps_a_signalling_nan_only_where_its_row_says_so():
    """`math.fmod` is documented (not compiled): on Windows the UCRT returns the second NaN UNQUIETENED (`kept`), on
    Linux glibc the first, quietened. The kept form is inside the Windows row and outside the Linux one; no engine
    result is ever inside the engine row."""
    ops = (SNAN, NEG_SNAN)
    assert M.two_nan_cell("math.fmod", ops)
    kept_second = [("cpython", "ok", NEG_SNAN)]
    assert M.two_nan_verdict("math.fmod", ops, kept_second, host="windows-x86_64") == "documented"
    assert M.two_nan_verdict("math.fmod", ops, kept_second, host="linux-x86_64").startswith("RED")
    quiet_first = [("cpython", "ok", f(q(SNAN) | 0x0008000000000000))]
    assert M.two_nan_verdict("math.fmod", ops, quiet_first, host="linux-x86_64") == "documented"
    assert M.two_nan_verdict("math.fmod", ops, [("engine", "ok", f(q(SNAN) | 0x0008000000000000))],
                             host="linux-x86_64").startswith("RED")


@pytest.mark.parametrize("op", ["math.sqrt", "math.sin", "math.atan"])
def test_b_judges_a_math_call_on_a_numpy_scalar_as_the_same_cpython_call(op):
    """(B) on Windows: `math.*` of a NumPy scalar is the same CPython call on the same C double as of the Python
    float, so whatever that host's library returns for a signalling NaN, both sides return it: the NumPy variant is
    established there (the unknown fact refuses the Python key through (A), not through (B))."""
    assert M.oracle_side([np.float64(1.0)], op) == "cpython"
    for h in ("linux-x86_64", "windows-x86_64"):
        assert S.check_b(op, "np.float64", "float", h)[0], (op, h)


def test_another_hosts_cell_is_its_record_and_a_missing_row_is_an_error(measured_on_linux):
    """Another host's outcome of an operation CPython takes from the C library is THAT host's recorded outcome,
    whatever this host returned: `inf // 1.0` on Windows is the UCRT's `0x7ff8000000000000` (this host's
    `0xfff8...` does not stand in for it), a raise there is a raise; an operation CPython's own code or one SSE2
    instruction decides (`+`, `<`) is this host's; this host's own outcome is the measured one. A cell outside the
    record (`math.sqrt(0.1)`: 0.1 is not in the catalogue) raises, and a NumPy side judged on Python operands is
    refused, never answered with another cell's row."""
    import host_outcomes as H

    linux_nan = ("ok", NEG_NAN)
    assert [q(v[1]) for v in M.host_oracle_outcomes("//", "cpython", [math.inf, 1.0], linux_nan,
                                                    "windows-x86_64")] == [0x7FF8000000000000]
    assert [q(v[1]) for v in M.host_oracle_outcomes("%", "cpython", [math.inf, 1.0], linux_nan,
                                                    "windows-x86_64")] == [0x7FF8000000000000]
    assert S.judge_cell("//", [math.inf, 1.0], [("cpython", linux_nan), ("engine", linux_nan)],
                        "windows-x86_64") == (False, "differs")
    assert S.judge_cell("//", [math.inf, 1.0], [("cpython", linux_nan), ("engine", linux_nan)],
                        "linux-x86_64") == (True, "exact")
    # a raise recorded there: `0.0 // 0.0` raises ZeroDivisionError on every host; a value here would be RED there
    assert M.host_oracle_outcomes("//", "cpython", [0.0, 0.0], ("ok", 0.0), "windows-x86_64") == [
        ("raise", "ZeroDivisionError", None)]
    zde = ("raise", "ZeroDivisionError", "division by zero")
    assert M.host_oracle_outcomes("//", "cpython", [0.0, 0.0], zde, "windows-x86_64") == [zde]
    for op, operands, local in (("+", [SNAN, 1.0], ("ok", NAN)), ("<", [1.0, 0.1], ("ok", False))):
        assert M.host_oracle_outcomes(op, "cpython", operands, local, "windows-x86_64") == [local]
    assert M.host_oracle_outcomes("//", "cpython", [math.inf, 1.0], linux_nan, M.this_host()) == [linux_nan]
    with pytest.raises(H.MissingHostRecord, match="no row math.sqrt float"):
        M.host_oracle_outcomes("math.sqrt", "cpython", [0.1], ("ok", math.sqrt(0.1)), "windows-x86_64")
    with pytest.raises(ValueError, match="NumPy side judged on Python operands"):
        M.host_oracle_outcomes("//", "numpy", [math.inf, 1.0], linux_nan, "windows-x86_64")
    # the NumPy side reads its own row (NumPy's `//` of an np.float64 calls the C library's fmod too)
    assert [q(v[1]) for v in M.host_oracle_outcomes("//", "numpy", [np.float64(math.inf), 1.0], linux_nan,
                                                    "windows-x86_64")] == [0x7FF8000000000000]


def test_this_hosts_rows_are_what_cpython_and_numpy_return_here():
    host = M.this_host()
    rows = M._divergence_list()["hosts"].get(host)
    if rows is None:
        pytest.skip(f"no row of the list for {host}: the judge allows either operand's NaN there")
    for op, fn in DOCUMENTED.items():
        for a, b in ((PAY, NEG_PAY), (NEG_PAY, PAY), (NAN, NEG_NAN), (NEG_NAN, NAN)):
            for side, x, y in (("cpython", a, b), ("numpy", np.float64(a), np.float64(b))):
                got = q(fn(x, y))
                ok = [c for c in rows[side][op] if got == q(M.nan_of(c, (a, b)))]
                assert ok, f"{side} {op}({a!r}, {b!r}) returned {got:#x}, outside its row {rows[side][op]} on {host}"


def test_known_limitations_documents_the_entry_for_each_operation():
    text = (REPO / "docs" / "known-limitations.md").read_text(encoding="utf-8")
    assert "two-nan-propagation" in text
    sec = text[text.index("two-nan-propagation") - 3000:text.index("two-nan-propagation") + 3000]
    for op in ("`+`", "`-`", "`*`", "`/`", "`math.fmod`"):
        assert op in sec, op
    # `//`, `%`, `math.atan2` (not in the owner's set) are named as exact, not documented
    assert "not documented" in sec and all(op in sec for op in ("`//`", "`%`", "`math.atan2`"))


# ------------------------------------------------------------------------------------------------ the judge
def test_the_windows_witness_is_documented_on_windows_and_each_host_is_held_to_its_own_row():
    ops = (NAN, NEG_NAN)
    sides = [("cpython", "ok", NEG_NAN), ("engine", "ok", NAN)]  # Windows CPython 0xfff8..., the engine 0x7ff8...
    assert M.two_nan_cell("+", ops)
    assert M.two_nan_verdict("+", ops, sides, host="windows-x86_64") == "documented"
    # the same CPython result on Linux is outside the Linux row (glibc's build returns the first NaN): RED
    assert M.two_nan_verdict("+", ops, sides, host="linux-x86_64").startswith("RED")
    assert M.two_nan_verdict("+", ops, [("cpython", "ok", NAN), ("engine", "ok", NAN)],
                             host="linux-x86_64") == "documented"


@pytest.mark.parametrize("host", ["linux-x86_64", "windows-x86_64"])
@pytest.mark.parametrize("op", sorted(OPS))
def test_control_one_nan_cell_with_a_flipped_result_bit_is_red(op, host, measured_on_linux):
    """A single NaN operand is exact on every host: a result whose sign or a payload bit is flipped is RED (and the
    two-NaN rule does not cover the cell). The operands are catalogue values (another host's side is its record) and
    CPython's result is the operand NaN, quietened, on every host (asserted here; the Linux side is the given one,
    `measured_on_linux`, and the Windows side reads its record)."""
    for operands in ((PAY, 2.5), (2.5, NEG_PAY), (NAN, -1.5)):
        nan = next(v for v in operands if v != v)
        want = ("ok", f(q(nan) | 0x0008000000000000))
        assert q(OPS[op](*operands)) == q(want[1]), (op, operands)  # CPython here
        for flip in (1 << 63, 1 << 1, 0x0008000000000000):  # the sign, a payload bit, the quiet bit
            got = ("ok", f(q(want[1]) ^ flip))
            assert not M.two_nan_cell(op, operands)
            ok, kind = S.judge_cell(op, list(operands), [("cpython", want), ("engine", got)], host)
            assert not ok, (op, operands, hex(flip), kind)
        assert S.judge_cell(op, list(operands), [("cpython", want), ("engine", want)], host) == (True, "exact")


@pytest.mark.parametrize("host", ["linux-x86_64", "windows-x86_64"])
@pytest.mark.parametrize("op", sorted(EXACT_TWO))
def test_two_nan_cells_off_the_owners_set_are_judged_exactly(op, host, measured_on_linux):
    """`//`, `%`, `math.atan2` with two NaN operands: not documented, so the engine must equal the oracle's NaN bit
    for bit: the other operand's NaN is RED on this host."""
    ops = (PAY, NEG_PAY)
    assert not M.two_nan_cell(op, ops)
    if host == M.this_host():
        want = ("ok", EXACT_TWO[op](*ops))
        other = f(q(NEG_PAY) | 0x0008000000000000) if q(want[1]) == q(PAY) else f(q(PAY) | 0x0008000000000000)
        assert S.judge_cell(op, list(ops), [("cpython", want), ("engine", want)], host) == (True, "exact")
        assert S.judge_cell(op, list(ops), [("cpython", want), ("engine", ("ok", other))], host)[0] is False
    else:  # Windows, its record: `%` the second (the UCRT's fmod), `//` the first ((vx - mod) / wx: SSE2's first
        # source), `math.atan2` the second (the UCRT's atan2); exactly one of the two operand NaNs is that host's
        first, second = ("ok", PAY), ("ok", NEG_PAY)
        verdicts = {e: S.judge_cell(op, list(ops), [("cpython", first), ("engine", e)], host)[0] for e in (first, second)}
        assert verdicts == {"%": {first: False, second: True}, "//": {first: True, second: False},
                            "math.atan2": {first: False, second: True}}[op], verdicts


@pytest.mark.parametrize("host", ["linux-x86_64", "windows-x86_64"])
@pytest.mark.parametrize("op", sorted(ARITH))
def test_control_two_nan_cell_that_is_not_an_operand_nan_is_red(op, host):
    """A two-NaN cell must return A NaN, an operand's (sign and payload), the one its row allows: a non-NaN, a
    canonical NaN for payload operands, a sign-flipped operand, or an engine NaN outside the engine row is RED."""
    ops = (PAY, NEG_PAY)
    eng = M.nan_of(M.allowed_choices(op, "engine")[0], ops)
    other = M.nan_of("second" if M.allowed_choices(op, "engine")[0] == "first" else "first", ops)
    oracle = M.nan_of(M.allowed_choices(op, "cpython", host)[0], ops)
    good = S.judge_cell(op, list(ops), [("cpython", ("ok", oracle)), ("engine", ("ok", eng))], host)
    assert good == (True, "documented")
    for bad in (0.0, 1.5, math.inf, NAN, f(q(eng) ^ (1 << 63)), other):
        ok, kind = S.judge_cell(op, list(ops), [("cpython", ("ok", oracle)), ("engine", ("ok", bad))], host)
        assert not ok and kind.startswith("RED"), (op, bad, kind)
    ok, kind = S.judge_cell(op, list(ops), [("cpython", ("ok", oracle)), ("engine", ("raise", "ValueError", ""))],
                            host)
    assert not ok
    # a result of another class (an int where CPython gives a float NaN) is RED before the NaN rule is read
    assert S.judge_cell(op, list(ops), [("cpython", ("ok", oracle)), ("engine", ("ok", 0))], host) == \
        (False, "result class")


# ------------------------------------------------------------------- through the shipped compiler (the witness kernel)
def _witness_kernel(tmp_path):
    src = S.kernel_source(0, "+", "float,float", "float")
    assert "return v + y" in src and "t = str(v)" in src  # the witness's kernel, from the derivation's own generator
    import sys

    sys.path.insert(0, str(tmp_path))
    return S._module([src], tmp_path)


def test_the_witness_kernel_is_established_on_every_host_with_its_two_nan_cells_documented(engine_env, tmp_path):
    m = _witness_kernel(tmp_path)
    verdict, wit, n, st = S.check_a(m, 0, "+", "float,float", ["linux-x86_64", "windows-x86_64"])
    assert verdict == "ok", wit
    assert st["by_host"] == {"linux-x86_64": "ok", "windows-x86_64": "ok"}
    nans = sum(1 for v in S.FLOATS if v != v)
    assert st["documented"] == nans * nans  # every two-NaN cell of the catalogue
    assert st["single_nan_exact"] == 2 * nans * (len(S.FLOATS) - nans)
    assert n == len(S.FLOATS) ** 2


def test_control_exact_judge_fails_the_witness_kernel_on_the_windows_facts(engine_env, tmp_path):
    m = _witness_kernel(tmp_path)
    S._EXACT_TWO_NAN[0] = True
    try:
        verdict, wit, n, st = S.check_a(m, 0, "+", "float,float", ["linux-x86_64", "windows-x86_64"])
    finally:
        S._EXACT_TWO_NAN[0] = False
    assert st["by_host"]["windows-x86_64"] == "fail" and verdict == "fail", st
    assert st["by_host"]["linux-x86_64"] == "ok"  # the exact judge's list depends on this host's choice
    assert all(v != v for v in wit[0])  # the failing cell is a two-NaN cell


def _kernel(tmp_path, op: str, key: str, res: str = "float"):
    import sys

    sys.path.insert(0, str(tmp_path))
    return S._module([S.kernel_source(0, op, key, res)], tmp_path)


def test_the_remainder_kernel_is_exact_here_and_not_established_on_windows(compiler_fault, tmp_path):
    """The text kernel `t = str(v); return v % y` (both floats) through the engine over the whole catalogue, as the
    derivation runs it (the test-faults compiler with the inclusion list not read: the shipped one refuses the key):
    every cell exact on Linux, signalling NaNs included; on Windows it fails (two NaNs: the UCRT's second; one
    signalling NaN: kept; `+inf % y`: the dividend's sign), so the key is not established. Each host is judged by its
    own CPython: measured on this host, recorded for the other (`host_outcomes.py`)."""
    compiler_fault("engine_inclusion_open")
    m = _kernel(tmp_path, "%", "float,float")
    verdict, wit, n, st = S.check_a(m, 0, "%", "float,float", ["linux-x86_64", "windows-x86_64"])
    assert st["by_host"] == {"linux-x86_64": "ok", "windows-x86_64": "fail"} and verdict == "fail", st
    assert st["documented"] == 0 and st["signalling_exact"] > 0
    assert n == len(S.FLOATS) ** 2


def test_the_signalling_axis_carries_the_windows_remainder_finding(compiler_fault, tmp_path):
    """`%` of an int by a float: an int dividend is never infinite, so the only cells where the UCRT's `fmod` and
    the engine differ are the signalling-NaN divisors (the UCRT keeps one, glibc and the engine quieten it). With the
    shipped axis the key is established on Linux and not on Windows; a planted quiet-only axis establishes it on both
    (the axis, not only the host model, carries the finding). Run as the derivation runs it (the list not read); each
    host is judged by its own CPython (measured here, recorded for the other)."""
    compiler_fault("engine_inclusion_open")
    m = _kernel(tmp_path, "%", "int,float")
    hosts = ["linux-x86_64", "windows-x86_64"]
    verdict, wit, n, st = S.check_a(m, 0, "%", "int,float", hosts)
    assert st["by_host"] == {"linux-x86_64": "ok", "windows-x86_64": "fail"}, st
    assert any(M.is_signalling(q(v)) for v in wit[0] if isinstance(v, float) and v != v), wit
    saved = list(S.FLOATS)
    S.FLOATS[:] = [v for v in S.FLOATS if not any(v is x for x in S.SIGNALLING_NANS)]
    try:
        verdict, wit, n, st = S.check_a(m, 0, "%", "int,float", hosts)
    finally:
        S.FLOATS[:] = saved
    assert verdict == "ok" and st["by_host"] == {"linux-x86_64": "ok", "windows-x86_64": "ok"}, st


@pytest.mark.parametrize("plant", ["flip-one-nan-sign", "two-nan-not-a-nan"])
def test_control_planted_engine_fails_the_witness_kernel_on_every_host(engine_env, tmp_path, plant):
    m = _witness_kernel(tmp_path)

    def planted(vals, got):
        n = sum(v != v for v in vals)
        if got[0] != "ok":
            return got
        if plant == "flip-one-nan-sign" and n == 1:
            return ("ok", f(q(got[1]) ^ (1 << 63)))
        if plant == "two-nan-not-a-nan" and n == 2:
            return ("ok", 0.0)
        return got

    S._PLANT_ENGINE[0] = planted
    try:
        verdict, wit, n, st = S.check_a(m, 0, "+", "float,float", ["linux-x86_64", "windows-x86_64"])
    finally:
        S._PLANT_ENGINE[0] = None
    assert verdict == "fail" and set(st["by_host"].values()) == {"fail"}, st
    assert sum(v != v for v in wit[0]) == (1 if plant == "flip-one-nan-sign" else 2)
