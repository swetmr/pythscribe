"""#496 — a `try/except ZeroDivisionError` around a division-family op (`/`, `//`, `%`, `divmod`)
must NOT be admitted to the WASM fast path: on a zero divisor integer `//`/`%` TRAP
(`i64.div_s`/`i64.rem_s`) and true `/` yields `inf`, so the catchable ZeroDivisionError CPython
raises is never dispatched and the handler is dropped (a C3 error-occurrence divergence). The
refuse-to-admit fix (`crates/pyths_hir/src/wasm_analysis.rs`) routes the shape to the JS backend,
which raises a catchable ZeroDivisionError and runs the handler exactly as CPython does.

This is the end-to-end SPOT + PBT differential (the compiler-crate unit tests in
`crates/pyths_codegen_wasm/tests/wasm_test.rs::test_496_*` prove the admission logic directly).

Anti-vacuity (feedback_anti_vacuity_paired_control):
  * PAIRED NEGATIVE CONTROL — `_wasm_admits()` returns False for every zerodiv shape. A mutant that
    drops the refuse-to-admit guard re-admits the shape (`_wasm_admits()` -> True) and every
    `assert not _wasm_admits(...)` goes RED (and the admitted WASM path would then trap → wrong
    result). `test_496_positive_control_sound_shapes_still_admit` proves the "not admitted" check
    DISCRIMINATES (sound shapes DO admit), so the negative assertions are not vacuously green.
  * ORACLE — the JS-path result is compared to the CPython oracle (this interpreter) as a SPOT on
    the pinned repro and a PBT sweep; the handler-running iterations (i%3==0 → 446 at n=10) are the
    load-bearing part.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node
from pythscribe.build import find_pyths
from pythscribe.runtime import ServerKernel, wasmtime_available

RUNTIME_DIR = REPO / "runtime"  # the `pyths-runtime` package the emitted JS imports


# --------------------------------------------------------------------------- helpers
def _compile(src: str, work: Path, stem: str, target: str) -> tuple[int, Path]:
    p = work / f"{stem}.ps"
    p.write_text(src, encoding="utf-8")
    out = work / (f"{stem}.js" if target == "js" else f"{stem}.wasm")
    r = subprocess.run(
        [str(find_pyths()), "compile", str(p), "--target", target, "-o", str(out)],
        capture_output=True, text=True,
    )
    return r.returncode, out


def _wasm_admits(src: str, work: Path, stem: str) -> bool:
    """True iff the (undecorated) kernel is WASM-admitted — a non-empty `.wasm` is emitted. The
    `--target wasm` compile never errors on a non-eligible function (it just stays JS), so a
    zero-byte / missing artifact means 'refused from WASM, routes to JS'."""
    rc, wasm = _compile(src, work, stem, "wasm")
    assert rc == 0, f"wasm compile errored unexpectedly for {stem}"
    return wasm.is_file() and wasm.stat().st_size > 0


def _wasm_exports(src: str, work: Path, stem: str) -> set[str]:
    """The function names the emitted `.wasm` exports (empty if none emitted). Used for the B1
    callee case, where the dividing callee IS WASM-eligible but the guarded caller must NOT be."""
    rc, wasm = _compile(src, work, stem, "wasm")
    assert rc == 0
    if not (wasm.is_file() and wasm.stat().st_size > 0):
        return set()
    return set(ServerKernel.from_wasm(wasm, name=stem).exports)


@pytest.fixture(scope="module")
def jsrun(tmp_path_factory):
    """A node runner for compiled-JS kernels: vendors `pyths-runtime` into a local node_modules so
    the emitted `import ... from "pyths-runtime"` resolves, then calls one exported function."""
    gate_node()
    work = tmp_path_factory.mktemp("zd496")
    shutil.copytree(RUNTIME_DIR, work / "node_modules" / "pyths-runtime")

    def run(src: str, stem: str, fn: str, args: list) -> object:
        rc, js = _compile(src, work, stem, "js")
        assert rc == 0, f"js compile failed for {stem}"
        drv = work / f"drv_{stem}.mjs"
        drv.write_text(
            f'import {{ {fn} }} from "./{js.name}";\n'
            f"const r = {fn}(...{json.dumps(args)});\n"
            "process.stdout.write(JSON.stringify(r));\n",
            encoding="utf-8",
        )
        p = subprocess.run([shutil.which("node"), str(drv)], capture_output=True, text=True, cwd=str(work))
        assert p.returncode == 0, f"node run failed for {stem}: {p.stderr}"
        return json.loads(p.stdout)

    return run


# --------------------------------------------------------------------------- the pinned repro
ZDIV_SRC = """\
def zdiv(n: int) -> int:
    total = 0
    i = 0
    while i < n:
        try:
            total = total + 100 // (i % 3)
        except ZeroDivisionError:
            total = total - 1
        i = i + 1
    return total
"""


def _zdiv_ref(n: int) -> int:
    total = 0
    i = 0
    while i < n:
        try:
            total = total + 100 // (i % 3)
        except ZeroDivisionError:
            total = total - 1
        i = i + 1
    return total


def test_496_zdiv_not_wasm_admitted(tmp_path):
    """PAIRED CONTROL: the pinned repro is refused from WASM (routes to JS). Mutant re-admitting → RED."""
    assert not _wasm_admits(ZDIV_SRC, tmp_path, "zdiv")


def test_496_zdiv_spot_js_equals_cpython_446(jsrun):
    """SPOT: the JS path runs the `except ZeroDivisionError` handler on the i%3==0 iterations,
    giving CPython's 446 at n=10 — no trap, exact."""
    assert _zdiv_ref(10) == 446  # the oracle value, spelled out
    assert jsrun(ZDIV_SRC, "zdiv", "zdiv", [10]) == 446


@pytest.mark.parametrize("n", [0, 1, 3, 7, 8, 10, 31, 100, 301])
def test_496_zdiv_pbt_js_equals_cpython(jsrun, n):
    assert jsrun(ZDIV_SRC, "zdiv", "zdiv", [n]) == _zdiv_ref(n), f"JS path != CPython at n={n}"


# --------------------------------------------------------------------------- siblings %, /, divmod
ZMOD_SRC = "def zmod(a: int, b: int) -> int:\n    try:\n        return 100 % b\n    except ZeroDivisionError:\n        return -1\n"
ZDIVF_SRC = "def zdivf(a: float, b: float) -> float:\n    try:\n        return a / b\n    except ZeroDivisionError:\n        return -1.0\n"
ZDM_SRC = "def zdm(a: int, b: int) -> int:\n    try:\n        return divmod(a, b)[0]\n    except ZeroDivisionError:\n        return -1\n"


def test_496_sibling_mod_not_wasm_admitted(tmp_path):
    assert not _wasm_admits(ZMOD_SRC, tmp_path, "zmod")


def test_496_sibling_truediv_not_wasm_admitted(tmp_path):
    # `/` yields inf on zero (silent-wrong, not a trap) — the refusal covers it too.
    assert not _wasm_admits(ZDIVF_SRC, tmp_path, "zdivf")


def test_496_sibling_divmod_not_wasm_admitted(tmp_path):
    # NB: `divmod` is not in WASM_CALL_BUILTINS, so this shape is already refused for that reason
    # too (not purely the #496 guard) — an already-refused sibling. The DISCRIMINATING witness is
    # the JS-path == CPython check below; the guard-specific paired control is the Rust
    # wasm_test.rs::test_496_* set. Kept here as an end-to-end sound-routing witness.
    assert not _wasm_admits(ZDM_SRC, tmp_path, "zdm")


def test_496_siblings_js_equal_cpython(jsrun):
    # `%` by zero → handler → -1; non-zero → 100 % b.
    assert jsrun(ZMOD_SRC, "zmod", "zmod", [100, 0]) == -1
    assert jsrun(ZMOD_SRC, "zmod", "zmod", [100, 7]) == 100 % 7
    # true `/` by zero → ZeroDivisionError → handler → -1.0; non-zero → exact float.
    assert jsrun(ZDIVF_SRC, "zdivf", "zdivf", [7.0, 0.0]) == -1.0
    assert jsrun(ZDIVF_SRC, "zdivf", "zdivf", [7.0, 2.0]) == 7.0 / 2.0
    # divmod by zero → ZeroDivisionError → handler → -1; non-zero → floor-quotient.
    assert jsrun(ZDM_SRC, "zdm", "zdm", [100, 0]) == -1
    assert jsrun(ZDM_SRC, "zdm", "zdm", [100, 7]) == divmod(100, 7)[0]


# --------------------------------------------------------------------------- handler-class coverage
BARE_SRC = "def zbare(a: int, b: int) -> int:\n    try:\n        return a // b\n    except:\n        return -1\n"
EXC_SRC = "def zexc(a: int, b: int) -> int:\n    try:\n        return a // b\n    except Exception:\n        return -1\n"
# `except OverflowError` was not a WASM-admitted handler type until #493a M3b (849ed999); it is admitted now and
# sound (an int `//` raises no OverflowError in CPython; the WASM i64 overflow is the out-of-band `__ovf` channel),
# pinned below by a SPOT on the shipped module (C7 B7).
OVF_SRC = "def zovf(a: int, b: int) -> int:\n    try:\n        return a // b\n    except OverflowError:\n        return -1\n"


def test_496_bare_and_exception_handlers_not_wasm_admitted(tmp_path):
    assert not _wasm_admits(BARE_SRC, tmp_path, "zbare")  # bare except catches ZeroDivisionError
    assert not _wasm_admits(EXC_SRC, tmp_path, "zexc")    # except Exception catches it


def _zovf_ref(a: int, b: int) -> int:
    try:
        return a // b
    except OverflowError:
        return -1


# The documented outcome of each `zovf(a, b)` row on the pip server path (`ServerKernel.call`, no fallback), from the
# spec, never from what the module happens to do (C7-fix r2, Codex r1 B1):
#   * b == 0: CPython raises ZeroDivisionError, which `except OverflowError` does not catch. WASM: channel E, the
#     emitted zero-divisor check sets `__err_code` to its generated code (#565 `int_divmod_zero`, 32) and the ladder
#     raises the builtin ZeroDivisionError('division by zero') carrying that `.wasm_err_code` (spec 23-09-26 requirements.md (ii): "the call raises the same exception class as the
#     reference (channel E)").
#   * (a, b) == (-2**63, -1): CPython RETURNS 9223372036854775808 (= 2**63, outside i64). The CONTRACT is channel O,
#     spec 23-09-26-lib-493a-scalar-numeric-repr/requirements.md row C.15 ("i64 overflow of Int ... loud
#     `OverflowError` (pip) / exact twin (glue)"; its SPOT: "`i64Min // -1` -> channel O (CPython `2**63`)"), with
#     the pip shape fixed by the same file's "pip's channel-O `OverflowError` carries `.wasm_channel == "O"`" and the
#     `__ovf` value 1 (`status.channel_o_exception`: an i64 overflow). A channel-E OverflowError (code 9) would be
#     CAUGHT by the kernel's own handler (silent -1), which is exactly the hole this row closes.
#   * every other i64 row: CPython's exact value, of type int.
I64_MIN, I64_MAX = -(2 ** 63), 2 ** 63 - 1
ZOVF_EDGE = (0, 1, -1, 2, -2, 3, 7, -7, 2 ** 31, 2 ** 53, 2 ** 53 + 1, 2 ** 62, I64_MAX, I64_MAX - 1, I64_MIN,
             I64_MIN + 1)


def _zovf_expected(a: int, b: int) -> tuple[str, object]:
    """('ok', CPython's value) | ('zerodiv', None) | ('channel-O', None): the documented outcome (see above)."""
    try:
        v = _zovf_ref(a, b)
    except ZeroDivisionError:
        return "zerodiv", None
    if not (I64_MIN <= v <= I64_MAX):
        assert (a, b) == (I64_MIN, -1) and v == 9223372036854775808  # the only i64 x i64 `//` outside i64
        return "channel-O", None
    return "ok", v


def _server_outcome(wasm: Path, fn: str, args: list) -> tuple[str, object]:
    """('ok', value) or ('raise', the exception OBJECT): the class, message and channel attributes stay checkable."""
    try:
        return "ok", ServerKernel.from_wasm(wasm, name=fn).call(fn, ["int", "int"], args, return_type="int").value
    except Exception as e:  # noqa: BLE001 - the exception object is the observable, checked by _check_zovf
        return "raise", e


def _check_zovf(a: int, b: int, got: tuple[str, object]) -> None:
    """Exactly the documented outcome: anything else (another class, a WasmTrap, a channel-E OverflowError, the
    handler's -1, a bool or a float for an int) fails."""
    kind, want = _zovf_expected(a, b)
    tag, obj = got
    if kind == "ok":
        assert tag == "ok" and type(obj) is int and obj == want, (a, b, got, want)
    elif kind == "zerodiv":
        assert tag == "raise" and type(obj) is ZeroDivisionError, (a, b, got)
        # #565: the emitted zero-divisor check is a GENERATED raise: its own code (`int_divmod_zero`, the table's) and
        # CPython's args (`l_divmod`'s "division by zero")
        from pythscribe.runtime.generated_raises import GENERATED_RAISES
        code = 32
        assert GENERATED_RAISES[code] == ("ZeroDivisionError", ("division by zero",))
        assert getattr(obj, "wasm_err_code", None) == code, (a, b, got, vars(obj))
        assert obj.args == ("division by zero",), (a, b, obj.args)
        assert not hasattr(obj, "wasm_channel"), (a, b, got)
    else:
        assert tag == "raise" and type(obj) is OverflowError, (a, b, got)
        assert getattr(obj, "wasm_channel", None) == "O" and getattr(obj, "wasm_ovf", None) == 1, (a, b, vars(obj))
        assert not hasattr(obj, "wasm_err_code"), ("a channel-E OverflowError, which the handler catches", a, b)
        assert str(obj).startswith("zovf: i64 overflow inside the WASM kernel"), (a, b, str(obj))


# --- the paired controls: length-preserving mutants of the SHIPPED module's bytes (no rebuild, no product lever)
_I64_CONST_MIN = bytes([0x42]) + bytes([0x80] * 9) + bytes([0x7F])     # i64.const -9223372036854775808
_I64_CONST_ZERO_PADDED = bytes([0x42]) + bytes([0x80] * 9) + bytes([0x00])  # i64.const 0, same length


def _leb_u32(buf: bytes, i: int) -> tuple[int, int]:
    v = shift = 0
    while True:
        b = buf[i]
        i += 1
        v |= (b & 0x7F) << shift
        shift += 7
        if b < 0x80:
            return v, i


def _global_export_index(wasm: bytes, name: str) -> int:
    """The global index a module exports under `name` (a minimal reader of the export section, id 7)."""
    i = 8
    while i < len(wasm):
        sid = wasm[i]
        size, j = _leb_u32(wasm, i + 1)
        if sid == 7:
            n, k = _leb_u32(wasm, j)
            for _ in range(n):
                ln, k = _leb_u32(wasm, k)
                nm = wasm[k:k + ln].decode()
                kind = wasm[k + ln]
                idx, k = _leb_u32(wasm, k + ln + 1)
                if nm == name and kind == 3:
                    return idx
        i = j + size
    raise AssertionError(f"no exported global {name}")


def _mutate_zovf(wasm: Path, mutant: str) -> Path:
    """`guard_removed`: the `i64Min // -1` guard compares against 0 instead of i64Min, so `i64.div_s` traps
    (INTEGER_OVERFLOW). `ovf_as_value_error` / `ovf_as_channel_e_overflow`: the guard sets `__err_code` (1 =
    ValueError / 9 = OverflowError, channel E) instead of `__ovf`. Each must turn `_check_zovf` RED on the row."""
    buf = bytearray(wasm.read_bytes())
    ovf, err = _global_export_index(bytes(buf), "__ovf"), _global_export_index(bytes(buf), "__err_code")
    assert ovf < 0x80 and err < 0x80
    if mutant == "guard_removed":
        assert buf.count(_I64_CONST_MIN) == 1, "the emitted guard's i64Min literal is not unique: re-aim the mutant"
        at = buf.find(_I64_CONST_MIN)
        buf[at:at + len(_I64_CONST_MIN)] = _I64_CONST_ZERO_PADDED
    else:
        code = {"ovf_as_value_error": 1, "ovf_as_channel_e_overflow": 9}[mutant]
        setter = bytes([0x41, 0x01, 0x24, ovf])                       # i32.const 1; global.set __ovf
        assert buf.count(setter) == 1, "the guard's `__ovf = 1` store is not unique: re-aim the mutant"
        at = buf.find(setter)
        buf[at:at + 4] = bytes([0x41, code, 0x24, err])               # i32.const code; global.set __err_code
    out = wasm.with_name(f"zovf_{mutant}.wasm")
    out.write_bytes(bytes(buf))
    return out


def test_496_overflowerror_handler_admitted_and_sound(tmp_path):
    """OverflowError sibling (C7 B7). Until #493a M3b `except OverflowError` was not WASM-admitted; since 849ed999 the
    WASM path handles OverflowError handlers, so `try: a // b / except OverflowError` IS admitted. It is SOUND, which
    this SPOT + generated grid pins on the shipped module (wasmtime) against CPython 3.14.7: every i64 x i64 row of the
    edge catalogue (16 x 16 = 256 rows) has exactly its documented outcome (`_zovf_expected`): CPython's int, the
    channel-E ZeroDivisionError the handler does not catch, or, at `-2**63 // -1`, the channel-O OverflowError
    (requirements.md C.15), never the handler's -1."""
    assert _wasm_admits(OVF_SRC, tmp_path, "zovf")
    gate(wasmtime_available(), "wasmtime-py needed to run the admitted WASM kernel")
    wasm = tmp_path / "zovf.wasm"
    rows = [(a, b) for a in ZOVF_EDGE for b in ZOVF_EDGE]
    kinds: dict = {}
    for a, b in rows:
        _check_zovf(a, b, _server_outcome(wasm, "zovf", [a, b]))
        kind = _zovf_expected(a, b)[0]
        kinds[kind] = kinds.get(kind, 0) + 1
    assert kinds == {"ok": 239, "zerodiv": 16, "channel-O": 1}, kinds  # the grid reaches all three outcomes


@pytest.mark.parametrize("mutant", ["guard_removed", "ovf_as_value_error", "ovf_as_channel_e_overflow"])
def test_496_overflowerror_control_mutated_module_is_red(tmp_path, mutant):
    """PAIRED CONTROLS of the soundness SPOT (Codex r1 B1): the r1 predicate accepted any non-ZeroDivisionError
    raise. On a mutated module the `-2**63 // -1` row ends in a WasmTrap (guard removed), a ValueError, or a channel-E
    OverflowError (`__err_code` 9, no `.wasm_channel`: the class a kernel-side `raise OverflowError` uses, which the
    r1 predicate could not tell from channel O); `_check_zovf` must reject each, while the other rows of the same
    module still pass."""
    assert _wasm_admits(OVF_SRC, tmp_path, "zovf")
    gate(wasmtime_available(), "wasmtime-py needed to run the admitted WASM kernel")
    bad = _mutate_zovf(tmp_path / "zovf.wasm", mutant)
    got = _server_outcome(bad, "zovf", [I64_MIN, -1])
    expected_escape = {
        "guard_removed": lambda g: g[0] == "raise" and type(g[1]).__name__ == "WasmTrap" and "INTEGER_OVERFLOW" in str(g[1]),
        "ovf_as_value_error": lambda g: g[0] == "raise" and type(g[1]) is ValueError,
        "ovf_as_channel_e_overflow": lambda g: g[0] == "raise" and type(g[1]) is OverflowError
        and getattr(g[1], "wasm_err_code", None) == 9,
    }[mutant]
    assert expected_escape(got), (mutant, got)  # the mutant really produces the escape it models
    with pytest.raises(AssertionError):
        _check_zovf(I64_MIN, -1, got)
    for a, b in [(7, 2), (-7, 2), (I64_MAX, -1), (I64_MIN + 1, -1)]:  # the mutant is local to the guard
        _check_zovf(a, b, _server_outcome(bad, "zovf", [a, b]))


def test_496_overflowerror_js_glue_equals_cpython(jsrun):
    """The same shape on the JS path (exact ints): CPython's value, the ZeroDivisionError propagating."""
    assert jsrun(OVF_SRC, "zovf", "zovf", [7, 2]) == _zovf_ref(7, 2)
    assert jsrun(OVF_SRC, "zovf", "zovf", [-7, 2]) == _zovf_ref(-7, 2)


# --------------------------------------------------------------------------- B2: `**` zero-to-negative
# CPython: `0 ** -1` → ZeroDivisionError. On WASM `**` yields a silent wrong value (int) / inf
# (float) / OverflowError via the glue — the handler is dropped. It must be refused.
ZPOW_SRC = "def zpow(a: int, b: int) -> int:\n    try:\n        return a ** b\n    except ZeroDivisionError:\n        return -1\n"


def _zpow_ref(a: int, b: int) -> int:
    try:
        return a ** b
    except ZeroDivisionError:
        return -1


def test_496_pow_not_wasm_admitted(tmp_path):
    """PAIRED CONTROL (B2): `**` under `except ZeroDivisionError` is refused. Mutant re-admitting → RED."""
    assert not _wasm_admits(ZPOW_SRC, tmp_path, "zpow")


def test_496_pow_spot_js_equals_cpython(jsrun):
    """SPOT (B2): `0 ** -1` runs the handler on the JS path → -1, matching CPython; a normal power
    is exact."""
    assert _zpow_ref(0, -1) == -1  # CPython: ZeroDivisionError caught
    assert jsrun(ZPOW_SRC, "zpow", "zpow", [0, -1]) == -1
    assert jsrun(ZPOW_SRC, "zpow", "zpow", [2, 5]) == 2 ** 5


# --------------------------------------------------------------------------- B1: division in a CALLEE
# A division inside a WASM-admitted CALLEE, under the caller's ZeroDivisionError handler, TRAPS
# across the WASM call boundary (uncatchable) and drops the handler. The transitive `may_zerodiv`
# closure must refuse the CALLER (only the caller — the dividing callee is itself eligible).
CALLEE_SRC = (
    "def h(a: int, b: int) -> int:\n    return a // b\n\n"
    "def g(a: int, b: int) -> int:\n    try:\n        return h(a, b)\n    except ZeroDivisionError:\n        return -1\n"
)
TRANSITIVE_SRC = (
    "def h(a: int, b: int) -> int:\n    return a // b\n\n"
    "def mid(a: int, b: int) -> int:\n    return h(a, b) + 1\n\n"
    "def g(a: int, b: int) -> int:\n    try:\n        return mid(a, b)\n    except Exception:\n        return -1\n"
)


def _g_ref(a: int, b: int) -> int:
    def h(a, b):
        return a // b
    try:
        return h(a, b)
    except ZeroDivisionError:
        return -1


def test_496_callee_division_caller_not_wasm_admitted(tmp_path):
    """PAIRED CONTROL (B1): the guarded CALLER `g` is refused from WASM while the dividing callee
    `h` stays eligible. Mutant dropping the transitive `may_zerodiv` refusal → `g` re-admitted (in
    exports) → RED (and its WASM path would trap, dropping the handler)."""
    gate(wasmtime_available(), "wasmtime-py needed to read wasm exports")
    exports = _wasm_exports(CALLEE_SRC, tmp_path, "callee")
    assert "h" in exports, "the dividing callee `h` should stay WASM-eligible"
    assert "g" not in exports, "the guarded caller `g` must be refused from WASM (B1)"
    # transitive g -> mid -> h under `except Exception`
    texports = _wasm_exports(TRANSITIVE_SRC, tmp_path, "transitive")
    assert "g" not in texports, "the transitive caller `g` must be refused from WASM (B1)"


def test_496_callee_division_spot_js_equals_cpython(jsrun):
    """SPOT (B1): on the sound JS path `g` runs the handler on a zero divisor → -1 (== CPython), and
    the normal case is exact — no trap."""
    assert _g_ref(7, 0) == -1 and _g_ref(7, 2) == 3
    assert jsrun(CALLEE_SRC, "callee", "g", [7, 0]) == -1
    assert jsrun(CALLEE_SRC, "callee", "g", [7, 2]) == 3


# --------------------------------------------------------------------------- over-refusal controls
OKV_SRC = "def okv(a: int, b: int) -> int:\n    try:\n        return a // b\n    except ValueError:\n        return -1\n"
NOTRY_SRC = "def q(a: int, b: int) -> int:\n    return a // b\n"
NODIV_SRC = "def nod(a: int, b: int) -> int:\n    try:\n        return a + b\n    except ZeroDivisionError:\n        return -1\n"
# B1 over-refusal: a callee that does NOT divide, under the caller's `except ZeroDivisionError`.
CALL_NODIV_SRC = (
    "def sq(a: int) -> int:\n    return a * a\n\n"
    "def gg(a: int, b: int) -> int:\n    try:\n        return sq(a) + b\n    except ZeroDivisionError:\n        return -1\n"
)


def test_496_positive_control_sound_shapes_still_admit(tmp_path):
    """DISCRIMINATION control (so the negative assertions are not vacuous), and no-over-refusal:
      * `except ValueError` does NOT catch a ZeroDivisionError → the division is sound on WASM;
      * a bare `//` with no try/except is untouched;
      * `except ZeroDivisionError` around a try body with NO division is sound;
      * a call to a NON-dividing callee under `except ZeroDivisionError` is not over-refused (B1).
    All MUST still be WASM-admitted."""
    assert _wasm_admits(OKV_SRC, tmp_path, "okv")
    assert _wasm_admits(NOTRY_SRC, tmp_path, "q")
    assert _wasm_admits(NODIV_SRC, tmp_path, "nod")
    gate(wasmtime_available(), "wasmtime-py needed to read wasm exports")
    assert "gg" in _wasm_exports(CALL_NODIV_SRC, tmp_path, "callnodiv")
