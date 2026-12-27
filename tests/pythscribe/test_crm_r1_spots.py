"""#534 C1-C3 r1 (review `c1c3_r1_fable.md`): the cross-lane SPOTs of the two blockers and S3, through the
SHIPPED paths -- the release `pyths` (raw wasmtime lane, the pip engine), node (`WebAssembly.Instance` with an
empty import object), and the pip `@wasm` decorator (compile-on-first-call).

* B1: `mix2` (a list literal AND a math call) compiles, passes the publish gate and returns the CR value on
  every lane; on r0 the gate's store scan read the list header's constant VALUE as an ADDRESS and refused it
  (`evidence/c3/r1/b1_red_green.txt`), and pip silently demoted it to CPython.
* B2: signalling-NaN inputs are decided by CLASS on every lane (`pow(sNaN, ±0) == pow(1, sNaN) == 1.0`, as
  CPython 3.14.7's `math_pow` / `float_pow`; every other routine: NaN). Paired RED control: the module spliced
  WITHOUT input canonicalization (`--crm-mutant no-input-canon`, a test-faults `pyths`) is RED on wasmtime;
  node stays GREEN on that mutant because V8 quiets a signalling NaN at the JS->WASM boundary -- the
  cross-lane trap that let r0 ship (a node-only lane would never see the bug).
* S3: when the publish gate refuses a kernel, the pip fallback names it (`crm-publish-gate-red`, a WARNING),
  so a listed divergence row's UCRT value is never returned SILENTLY.
"""
from __future__ import annotations

import json
import logging
import math
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)

PYTHS = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
NAN = 0x7FF8000000000000
ONE = 0x3FF0000000000000
SNAN, SNAN_B, NSNAN = 0x7FF0000000000001, 0x7FF4000000000000, 0xFFF4000000000000


def f(b: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", b))[0]


def b(x: float) -> int:
    return NAN if x != x else struct.unpack("<Q", struct.pack("<d", x))[0]


def pyths(exe: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run([str(exe), *map(str, args)], capture_output=True, text=True)


@pytest.fixture(scope="module", autouse=True)
def _compiler():
    gate(PYTHS.is_file(), f"the release pyths binary is required at {PYTHS}")


def faults_pyths() -> Path:
    p = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(p).is_file(), f"a test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS) is required for the paired control: {p}")
    return Path(p)


MIX2 = """import math

def list_and_exp(n: int) -> float:
    xs = [1.0, 2.0, 3.0]
    return math.exp(xs[n % 3])
"""

SNAN_KERNELS = """import math

def p(x: float, y: float) -> float:
    return math.pow(x, y)

def s(x: float, y: float) -> float:
    return x ** y

def a2(y: float, x: float) -> float:
    return math.atan2(y, x)

def e1(x: float) -> float:
    return math.exp(x)

def l1(x: float) -> float:
    return math.log(x)

def l2(x: float) -> float:
    return math.log2(x)

def l10(x: float) -> float:
    return math.log10(x)

def si(x: float) -> float:
    return math.sin(x)

def co(x: float) -> float:
    return math.cos(x)

def ta(x: float) -> float:
    return math.tan(x)

def asi(x: float) -> float:
    return math.asin(x)

def aco(x: float) -> float:
    return math.acos(x)

def ata(x: float) -> float:
    return math.atan(x)
"""

ONE_ARG = {"e1": math.exp, "l1": math.log, "l2": math.log2, "l10": math.log10, "si": math.sin, "co": math.cos,
           "ta": math.tan, "asi": math.asin, "aco": math.acos, "ata": math.atan}


def snan_rows() -> list[tuple[str, tuple[int, ...]]]:
    rows = [(k, (x, y)) for k in ("p", "s") for x, y in
            [(SNAN, 0), (SNAN, 1 << 63), (SNAN_B, 0), (NSNAN, 1 << 63), (ONE, SNAN), (ONE, NSNAN),
             (SNAN, b(2.0)), (b(2.0), SNAN), (SNAN, SNAN)]]
    rows += [("a2", (SNAN, ONE)), ("a2", (ONE, NSNAN))]
    rows += [(k, (x,)) for k in ONE_ARG for x in (SNAN, NSNAN)]
    return rows


def cpython(k: str, args: tuple[int, ...]) -> int:
    """THIS interpreter's value for the row (every sNaN row is a value in CPython, never a raise)."""
    a = [f(x) for x in args]
    if k == "p":
        return b(math.pow(*a))
    if k == "s":
        return b(a[0] ** a[1])
    if k == "a2":
        return b(math.atan2(*a))
    return b(ONE_ARG[k](a[0]))


def test_the_cpython_oracle_of_the_snan_rows():
    """The oracle side of B2: CPython decides NaN inputs by class, so `pow(sNaN, ±0) == pow(1, sNaN) == 1.0`."""
    assert cpython("p", (SNAN, 0)) == ONE and cpython("p", (ONE, SNAN)) == ONE and cpython("s", (NSNAN, 1 << 63)) == ONE
    assert cpython("p", (SNAN, b(2.0))) == NAN and cpython("si", (SNAN,)) == NAN


def compile_wasm(tmp: Path, src: str, exe: Path = PYTHS, target: str = "wasm", stem: str = "k") -> Path:
    (tmp / f"{stem}.ps").write_text(src)
    out = tmp / f"{stem}.wasm"
    r = pyths(exe, "compile", tmp / f"{stem}.ps", "--target", target, "-o", out if target == "wasm" else tmp / f"{stem}.js")
    assert r.returncode == 0, r.stderr
    assert pyths(PYTHS, "splice", "--check", out).returncode == 0
    return out


def wasmtime_calls(wasm: Path, calls: list[tuple[str, tuple]]) -> list:
    import wasmtime

    eng = wasmtime.Engine()
    store = wasmtime.Store(eng)
    mod = wasmtime.Module(eng, wasm.read_bytes())
    assert [(i.module, i.name) for i in mod.imports] == [], "W-C6: zero imports"
    ex = wasmtime.Instance(store, mod, []).exports(store)
    return [ex[k](store, *a) for k, a in calls]


NODE_LANE = r"""
const fs = require("fs");
const [wasmPath, callsPath] = process.argv.slice(2);
const calls = JSON.parse(fs.readFileSync(callsPath, "utf8"));
const inst = new WebAssembly.Instance(new WebAssembly.Module(fs.readFileSync(wasmPath)), {});
const dv = new DataView(new ArrayBuffer(8));
const toF = (h) => { dv.setBigUint64(0, BigInt("0x" + h), true); return dv.getFloat64(0, true); };
const toH = (x) => { dv.setFloat64(0, x, true); return dv.getBigUint64(0, true).toString(16); };
const out = calls.map(([k, args]) => {
  const v = inst.exports[k](...args.map((a) => typeof a === "string" ? toF(a) : BigInt(a.i)));
  return typeof v === "bigint" ? v.toString() : (Number.isNaN(v) ? "nan" : toH(v));
});
process.stdout.write(JSON.stringify(out));
"""


def node_calls(tmp: Path, wasm: Path, calls: list[tuple[str, tuple]]) -> list:
    """`calls`: [(export, (("f", bits) | ("i", int), ...))]: an f64 given as its bit pattern, or an i64."""
    node = gate_node()
    (tmp / "lane.js").write_text(NODE_LANE)
    (tmp / "calls.json").write_text(json.dumps([[k, ["%x" % a if t == "f" else {"i": a} for t, a in args]]
                                                for k, args in calls]))
    r = subprocess.run([node, str(tmp / "lane.js"), str(wasm), str(tmp / "calls.json")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return [NAN if v == "nan" else int(v, 16) for v in json.loads(r.stdout)]


def _bits_calls(rows):
    """[(export, ((bits, True), ...))] for the node lane (True = a float given as its bit pattern)."""
    return [(k, tuple(("f", a) for a in args)) for k, args in rows]


# ------------------------------------------------------------------------------------------------ B1
def test_b1_mix2_green_on_wasmtime_and_node(tmp_path):
    src = MIX2 + "\ndef e(x: float) -> float:\n    return math.exp(x)\n"
    for target in ("wasm", "js+wasm"):
        wasm = compile_wasm(tmp_path, src, target=target, stem=f"mix2_{target.replace('+', '_')}")
        got = wasmtime_calls(wasm, [("list_and_exp", (n,)) for n in range(6)])
        want = wasmtime_calls(wasm, [("e", ([1.0, 2.0, 3.0][n % 3],)) for n in range(6)])
        assert [b(x) for x in got] == [b(x) for x in want], target
        nd = node_calls(tmp_path, wasm, [("list_and_exp", (("i", n),)) for n in range(6)])
        assert nd == [b(x) for x in want], target


def test_b1_mix2_green_through_pip_wasm(tmp_path, monkeypatch, import_source):
    """The pip lane r0 demoted SILENTLY to CPython (`not-compilable`): it now runs as WASM, values CR."""
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(PYTHS))
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    from pythscribe import binding_of

    mod = import_source("import math\nfrom pythscribe import wasm\n\n@wasm\n" + MIX2.split("\n", 2)[2]
                        + "\n@wasm\ndef e(x: float) -> float:\n    return math.exp(x)\n", "mix2")
    got = [mod.list_and_exp(n) for n in range(6)]
    want = [mod.e([1.0, 2.0, 3.0][n % 3]) for n in range(6)]
    for name in ("list_and_exp", "e"):
        bd = binding_of(getattr(mod, name))
        assert bd.mode == "server" and bd.python_calls == 0, (name, bd.mode, bd.fallback_reason, bd._jit_reason)
    assert [b(x) for x in got] == [b(x) for x in want]


# ------------------------------------------------------------------------------------------------ B2
def test_b2_snan_rows_equal_cpython_on_wasmtime_and_node(tmp_path):
    wasm = compile_wasm(tmp_path, SNAN_KERNELS)
    rows = snan_rows()
    want = [cpython(k, a) for k, a in rows]
    wt = [b(x) for x in wasmtime_calls(wasm, [(k, tuple(f(x) for x in a)) for k, a in rows])]
    assert wt == want, [(r, hex(g), hex(w)) for r, g, w in zip(rows, wt, want) if g != w]
    nd = node_calls(tmp_path, wasm, _bits_calls(rows))
    assert nd == want, [(r, hex(g), hex(w)) for r, g, w in zip(rows, nd, want) if g != w]


def test_b2_snan_rows_equal_cpython_through_pip_wasm(tmp_path, monkeypatch, import_source):
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(PYTHS))
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    from pythscribe import binding_of

    body = SNAN_KERNELS.split("\n", 2)[2].replace("def ", "@wasm\ndef ")
    mod = import_source("import math\nfrom pythscribe import wasm\n\n" + body, "snan")
    rows = snan_rows()
    got = [b(getattr(mod, k)(*(f(x) for x in a))) for k, a in rows]
    want = [cpython(k, a) for k, a in rows]
    assert got == want, [(r, hex(g), hex(w)) for r, g, w in zip(rows, got, want) if g != w]
    for k in {k for k, _ in rows}:
        bd = binding_of(getattr(mod, k))
        assert bd.mode == "server" and bd.python_calls == 0, (k, bd.mode, bd.fallback_reason)


def test_nc_c11b_the_uncanonicalized_wrapper_is_red_on_wasmtime_and_the_node_trap(tmp_path):
    """The paired control: the SAME kernel spliced with `--crm-mutant no-input-canon`. wasmtime passes the
    signalling NaN through, so `pow(sNaN, 0)` is a NaN (RED); node returns 1.0 on the mutant too (V8 quiets it
    at the boundary), so a node-only lane would be GREEN on the bug."""
    tf = faults_pyths()
    (tmp_path / "k.ps").write_text(SNAN_KERNELS)
    r = pyths(tf, "compile", tmp_path / "k.ps", "--target", "wasm", "--emit-placeholders", "-o", tmp_path / "p.wasm")
    assert r.returncode == 0, r.stderr
    r = pyths(tf, "splice", tmp_path / "p.wasm", "--crm-mutant", "no-input-canon", "--crm-export-raw", "pow",
              "-o", tmp_path / "bad.wasm")
    # the rejected test artifact is written AND the status says it was rejected (exit 3, as the other drivers do)
    assert r.returncode == 3 and "verify_final RED" in r.stderr, (r.returncode, r.stderr)
    chk = pyths(PYTHS, "splice", "--check", tmp_path / "bad.wasm")
    assert chk.returncode != 0 and "call-site wrapper of `cr_pow` differs" in chk.stderr, chk.stderr
    # #493a A-M3b (the main bdc5b520 merge): `math.pow` / `**` are the A3 D5p cells, which decide every NaN
    # input BY CLASS before the routine is called, so the wrapper mutant is unobservable on `p` / `s` (they stay
    # CPython's 1.0). The wrapper itself is driven through its raw entry `__crm_pow` (exported by the splice).
    red = [("__crm_pow", (SNAN, 0)), ("__crm_pow", (SNAN, 1 << 63)), ("__crm_pow", (ONE, SNAN))]
    wt = [b(x) for x in wasmtime_calls(tmp_path / "bad.wasm", [(k, tuple(f(x) for x in a)) for k, a in red])]
    assert all(v == NAN for v in wt), f"NC-C11b: the mutant must be RED on wasmtime (NaN, not 1.0): {[hex(v) for v in wt]}"
    nd = node_calls(tmp_path, tmp_path / "bad.wasm", _bits_calls(red))
    assert nd == [ONE, ONE, ONE], f"the documented node trap: V8 quiets the sNaN, so node is GREEN on the mutant: {nd}"
    cells = [("p", (SNAN, 0)), ("s", (SNAN, 1 << 63)), ("p", (ONE, SNAN))]
    wc = [b(x) for x in wasmtime_calls(tmp_path / "bad.wasm", [(k, tuple(f(x) for x in a)) for k, a in cells])]
    assert wc == [ONE, ONE, ONE], f"the D5p cells decide the NaN rows before the wrapper: {[hex(v) for v in wc]}"


# ------------------------------------------------------------------------------------------------ S3
def test_s3_a_publish_gate_red_is_a_named_loud_fallback_never_a_silent_ucrt_value(tmp_path, monkeypatch, import_source, caplog):
    """A listed divergence row (`exp(2**-53)`: CPython/UCRT 1.0, CR 1+2^-52) through the pip path when the
    publish gate refuses the kernel (`crm_no_splice`: a surviving placeholder, gate (a)). The Python body runs
    and returns the UCRT value, but NOT silently: the binding's reason is `crm-publish-gate-red`, a WARNING
    names the gate, and the resolution record carries the code. Paired: the clean build returns the CR value."""
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(PYTHS))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    import pythscribe.decorators as dec
    from pythscribe import binding_of

    x = f(0x3CA0000000000000)
    ucrt, cr = 0x3FF0000000000000, 0x3FF0000000000001
    assert b(math.exp(x)) == ucrt, "this interpreter's libm is not the listed UCRT value: the SPOT needs the listed platform"
    src = "import math\nfrom pythscribe import wasm\n\n@wasm\ndef ex(x: float) -> float:\n    return math.exp(x)\n"
    # paired GREEN: the clean build returns the CR value as WASM
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache("clean")))
    m0 = import_source(src, "s3clean")
    assert b(m0.ex(x)) == cr and binding_of(m0.ex).mode == "server"
    # RED gate -> the named fallback
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache("red")))
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "crm_no_splice")
    monkeypatch.setenv("PYTHS_WASM_OPT", str(tmp_path / ".no-wasm-opt"))
    m1 = import_source(src.replace("def ex", "def ex2").replace("return math.exp", "return 0.0 + math.exp"), "s3red")
    with caplog.at_level(logging.WARNING, logger="pythscribe"):
        v = m1.ex2(x)
    bd = binding_of(m1.ex2)
    assert b(v) == ucrt and bd.mode == "fallback" and bd.python_calls == 1
    assert bd.fallback_reason == "crm-publish-gate-red", (bd.fallback_reason, bd._jit_reason)
    assert "not correctly rounded" in bd._jit_reason and "(a) a surviving placeholder" in bd._jit_reason, bd._jit_reason
    msgs = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("[reason=crm-publish-gate-red]" in m for m in msgs), msgs
    rec = dec.last_record()
    assert rec["reason"] == "crm-publish-gate-red" and rec["lane"] == "python-fallback", rec


# ------------------------------------------------------------------------------------------- S-r2-1
def test_s_r2_1_a_nan_result_is_always_the_positive_canonical_nan(tmp_path, monkeypatch, import_source):
    """The one by-design observable difference (requirements §4.4, R1/R4): every NaN RESULT of a CORE-MATH
    routine is `+0x7ff8000000000000`, so `math.copysign(1, r)` is +1.0 and `struct.pack` gives the canonical
    bits, while CPython on Windows/UCRT propagates a NaN input's sign and payload (`math.log(-nan)` keeps
    `0xfff8...0001`, copysign -1.0). Values compare by CLASS everywhere else (`==`, `repr`, `math.isnan`)."""
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(PYTHS))
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    from pythscribe import binding_of

    neg_payload = f(0xFFF8000000000001)
    mod = import_source("import math\nfrom pythscribe import wasm\n\n"
                        "@wasm\ndef nl(x: float) -> float:\n    return math.log(x)\n\n"
                        "@wasm\ndef na(x: float) -> float:\n    return math.atan(x)\n\n"
                        "@wasm\ndef np2(x: float) -> float:\n    return math.pow(x, 2.0)\n", "nanres")
    for name, ref in (("nl", math.log), ("na", math.atan), ("np2", lambda x: math.pow(x, 2.0))):
        r = getattr(mod, name)(neg_payload)
        assert binding_of(getattr(mod, name)).mode == "server"
        assert struct.unpack("<Q", struct.pack("<d", r))[0] == NAN and math.copysign(1.0, r) == 1.0, name
        cp = ref(neg_payload)
        assert cp != cp, name  # the same CLASS as CPython
        if os.name == "nt":  # the documented UCRT observable: CPython keeps the input's sign and payload
            assert math.copysign(1.0, cp) == -1.0, (name, struct.pack("<d", cp).hex())
