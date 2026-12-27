"""nanprop r5 (Codex r4 BLOCKER 1): the browser glue carries an f64 argument's exact bits on EVERY call.

Root cause of the r4 pass-to-fail rows (`s_c_add_nega`, `s_c_add_negab`, `s_c_sub_negab` on `(-nan, -5e-324)` under
V8): each `__pyk$<fn>` wrapper marshalled its arguments into a JS ARRAY literal (`__a = [__f64Arg(a), ...]`). An
all-number array gets V8's double elements kind, and V8 canonicalizes a NaN stored into a double backing store once
the wrapper tiers up, so the 10th call's `-nan` reached the export as `+nan`. On main binaryen's `(-a) + b -> b - a`
rewrite happened to hide it; head's sign-bit `-x` lowering (correctly) does not rewrite, so the loss became visible.
The fix is at the root, in the bridge (`bridge.rs`, the call-argument RECORD `__a = { a0: ..., a1: ... }`): an
object field keeps the f64 bits. This gate drives the SHIPPED glue under node for 40 calls per NaN pattern; its paired
control restores the array literal in the same artifact and goes RED.
"""
from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_node

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sweep_judge import compare, decode_v8, observe  # noqa: E402

KERNELS = '''from pythscribe import wasm


@wasm
def nega(a: float, b: float) -> float:
    return (-a) + b


@wasm
def ident(a: float) -> float:
    return a
'''

# -nan, a negative payload NaN and a positive payload NaN (big-endian hex of the f64 bits)
PATTERNS = ["fff8000000000000", "fff80000deadbeef", "7ff80000deadbeef"]
CALLS = 40

RUNNER = r"""
import { pathToFileURL } from "node:url";
import { observe, callWire, emit } from %(observer)s;
const [,, gluePath, fn, patterns, calls, second] = process.argv;
const m = await import(pathToFileURL(gluePath).href);
const out = {};
for (const h of JSON.parse(patterns)) {
  const seen = [];
  // the wire records are objects; each f64 is decoded inline at the call (never held in a JS number array)
  const w = second === "none" ? [{ t: "float", b: h }] : [{ t: "float", b: h }, { t: "float", b: second }];
  for (let i = 0; i < Number(calls); i++) seen.push(observe(callWire(m[fn], w)));
  out[h] = seen;
}
emit(out);  // R4-3: the recorder writes its records (never JSON.stringify)
"""


def _f(bits: str) -> float:
    return struct.unpack(">d", bytes.fromhex(bits))[0]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    node = gate_node()
    from pythscribe.build import build_module
    d = tmp_path_factory.mktemp("glue_nan")
    src = d / "kernels.py"
    src.write_text(KERNELS, encoding="utf-8")
    try:
        build_module(src, force=True, quiet=True)
    except Exception as e:  # noqa: BLE001 -- the compiler is a precondition of this gate
        gate(False, f"the @wasm build is required: {e}")
    return node, d


def _run(node: str, d: Path, glue: Path, fn: str, second: str) -> dict:
    from sweep_judge import V8_OBSERVER
    runner = d / f"run_{fn}_{glue.stem}.mjs"
    runner.write_text(RUNNER % {"observer": json.dumps(V8_OBSERVER.as_uri())}, encoding="utf-8")
    p = subprocess.run([node, str(runner), str(glue), fn, json.dumps(PATTERNS), str(CALLS), second],
                       capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(p.stdout)


def _losses(raw: dict, fn: str, second: float | None) -> dict:
    """Every call whose observation is not CPython's (the shared exact judge: type, repr, f64 bits)."""
    bad = {}
    for h, seen in raw.items():
        a = _f(h)
        want = observe(a if second is None else (-a) + second)
        for i, o in enumerate(seen):
            diff = compare(want, decode_v8(o))
            if diff:
                bad.setdefault(h, []).append((i + 1, diff))
    return bad


def _glue(d: Path, fn: str) -> Path:
    return d / "__pythscribe__" / fn / f"{fn}.glue.js"


def test_the_argument_record_is_an_object_never_an_array(built):
    _node, d = built
    seg = _glue(d, "nega").read_text(encoding="utf-8").split("function __pyk$nega")[1].split("\n}\n")[0]
    assert "return (__a = { a0: __f64Arg(a), a1: __f64Arg(b) });" in seg, seg
    assert "(__a) => __wasm.nega(__a.a0, __a.a1)" in seg, seg
    assert "__a = [" not in seg and "__a[" not in seg, seg


@pytest.mark.parametrize("fn,second", [("nega", -5e-324), ("ident", None)])
def test_every_call_keeps_the_nan_bits(built, fn, second):
    """The r4 witness `(-a) + b` on `(-nan, -5e-324)` and the identity kernel, 40 calls per pattern (V8 tiers the
    wrapper up within the first ~10): every call equals CPython exactly (the sign and the payload)."""
    node, d = built
    raw = _run(node, d, _glue(d, fn), fn, "none" if second is None else struct.pack(">d", second).hex())
    assert all(len(v) == CALLS for v in raw.values()), raw
    assert _losses(raw, fn, second) == {}


def test_control_the_array_record_loses_the_nan_sign(built):
    """The paired control: the same artifact with the pre-r5 array literal restored (`__a = [...]`, `__a[i]`) loses
    a NaN's bits on some call (RED), so the gate above sees the property it claims."""
    node, d = built
    glue = _glue(d, "ident")
    js = glue.read_text(encoding="utf-8")
    mut = re.sub(r"return \(__a = \{ (.*?) \}\);", lambda m: "return (__a = [" + re.sub(r"\ba\d+: ", "", m.group(1))
                 + "]);", js)
    mut = re.sub(r"__a\.a(\d+)", r"__a[\1]", mut)
    assert mut != js and "__a = [__f64Arg(a)]" in mut
    mglue = glue.with_name("ident_array_mutant.glue.js")
    mglue.write_text(mut, encoding="utf-8")
    bad = _losses(_run(node, d, mglue, "ident", "none"), "ident", None)
    assert bad, "the array-record mutant kept every NaN: the gate cannot see the V8 canonicalization"
    print("[glue control] lost:", json.dumps({h: v[:2] for h, v in bad.items()}))
