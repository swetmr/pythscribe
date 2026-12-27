#!/usr/bin/env python3
"""The UTF-8 deviation law bound to the SHIPPED `str.find` kernel (A.4 A4-O task O.4; spec
22-10-26-lib-a4-string-subset requirements §10, validation V-A4-7; design `verification/UTF8_DEVIATION_STATEMENTS.md`
§4.2, with the XA4-4 correction of §4.1: the shipped-kernel M4 witness is `'éax'.find('x')`).

    python verification/utf8_find_shipped_binding.py [--no-selftest]

Rows: (a) every `#guard utf8FindKernel [...] [...] = ...` pin of `verification/Utf8Deviation.lean`, READ FROM THE
LEAN SOURCE, its count pinned (`EXPECTED_PINS`: a dropped pin fails loud); (b) the Stage-3 generator of
`verification/spec_validate_utf8find.py` (`gen_pairs`, seeded: Table 3-6 boundary code points at 0.3 per code
point); (c) the two-call witness (`'ab'` then `'éb'` searched for `'b'` in ONE instance, after a non-ASCII call).

Legs per row (four, all equal): the shipped kernel `@wasm def kfind(word: str, ndl: str) -> int: return
word.find(ndl)` compiled by the shipped `pyths compile --target js+wasm` and run (1) under wasmtime through the pip
runtime (`pythscribe.runtime.ServerKernel`) and (2) through the emitted npm glue on node; (3) the Python
transliteration of the Lean `utf8FindKernel` (`spec_validate_utf8find.py`, itself drift-bound to the Lean by
`spec_lean_drift_utf8.py`); (4) CPython (the pinned 3.14.7 oracle). The `index` twin (`word.index(ndl)`: the
`none` -> ValueError leg) runs on the two kernel legs and CPython. A row where the transliteration equals CPython but
a kernel leg does not is a KERNEL bug; one where the transliteration differs from CPython is a STATEMENT bug (the
verdict names which).

Branch coverage: the fast and convert arms are counted on the MEASURED per-(lowering, arm) counters of a
`--test-fault a4_arm_counters` build (`__a4_arm_ascii_find` / `__a4_arm_walk_find`); either count 0 is RED (the
dead-arm control). Harness integrity: rows loaded == rows run on each leg == rows compared, before the verdict.

Selftests (the paired negative controls, run in the same invocation; `--no-selftest` skips them for a debug run
only): the kernel mutants M1 (`str_find_no_convert`: the conversion deleted) RED on `'éx'.find('x')`, M2
(`str_lying_flag`: `__strFinish` writes 1) RED on `'éx'.find('x')`, M4 (`str_m4_cont_count`: continuation bytes
counted) RED on `'éax'.find('x')` with `'abx'.find('x')` GREEN; pin-dropped (one `#guard` line removed from a temp
copy of the Lean source) RED on the pin count.

Exit: 0 GREEN, 1 RED, 2 a prerequisite is missing (named; under PYTHSCRIBE_REQUIRE_ORACLE=1 a missing
prerequisite is RED). Env: PYTHSCRIBE_PYTHS (the shipped compiler), PYTHSCRIBE_PYTHS_TEST_FAULTS (the test-faults
build), PYTHSCRIBE_ORACLE_ROOT / PYTHS_ORACLE_PYTHON (the oracle).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEAN = ROOT / "verification" / "Utf8Deviation.lean"
sys.path.insert(0, str(ROOT / "tests" / "pythscribe" / "strings"))
import _a4legs as L  # noqa: E402  (the ONE capped spawner, the oracle resolver)
import _a4r as R  # noqa: E402  (the shipped-path legs: compile, pip ServerKernel, node glue, CPython)


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


T = _load(ROOT / "verification" / "spec_validate_utf8find.py", "_utf8_translit")

EXPECTED_PINS = 12
GEN_PAIRS = 300
SEED = 0xA40F
KERNEL = '''@wasm
def kfind(word: str, ndl: str) -> int:
    return word.find(ndl)

@wasm
def kindex(word: str, ndl: str) -> int:
    return word.index(ndl)
'''
_PIN = re.compile(r"^#guard utf8FindKernel \[([^\]]*)\] \[([^\]]*)\] = (none|some (\d+))\s*$")


def _cps(txt: str) -> list[int]:
    return [int(x, 0) for x in txt.replace(" ", "").split(",") if x]


def lean_pins(src: str) -> list[tuple[str, str, int]]:
    """(hay, needle, expected) of every `#guard utf8FindKernel` pin of the Lean source."""
    out = []
    for ln in src.splitlines():
        m = _PIN.match(ln.strip())
        if m:
            hay = "".join(map(chr, _cps(m.group(1))))
            ndl = "".join(map(chr, _cps(m.group(2))))
            out.append((hay, ndl, -1 if m.group(3) == "none" else int(m.group(4))))
    return out


def pin_problems(src: str) -> tuple[list, list[str]]:
    pins = lean_pins(src)
    probs = []
    if len(pins) != EXPECTED_PINS:
        probs.append(f"pin-count: {len(pins)} `#guard utf8FindKernel` pins in Utf8Deviation.lean, pinned "
                     f"EXPECTED_PINS={EXPECTED_PINS} (a dropped / added pin must be a reviewed change)")
    for hay, ndl, want in pins:
        model = T.utf8FindKernel([ord(c) for c in hay], [ord(c) for c in ndl])
        if (-1 if model is None else model) != want:
            probs.append(f"the transliteration disagrees with its own Lean pin on {hay!r}.find({ndl!r})")
    return pins, probs


def rows() -> tuple[list[tuple[str, str, str]], list[str]]:
    pins, probs = pin_problems(LEAN.read_text(encoding="utf-8"))
    out = [("pin", h, n) for h, n, _ in pins]
    out += [("gen", "".join(map(chr, h)), "".join(map(chr, n))) for h, n in T.gen_pairs(GEN_PAIRS, SEED)]
    # the two-call witness: an ASCII view, then a non-ASCII one, in the same instance (every row shares one)
    out += [("two-call", "ab", "b"), ("two-call", "éb", "b"), ("two-call", "ab", "b")]
    return out, probs


def model_find(hay: str, ndl: str) -> int:
    r = T.utf8FindKernel([ord(c) for c in hay], [ord(c) for c in ndl])
    return -1 if r is None else r


def _kernel_calls(rs):
    calls = []
    for _, h, n in rs:
        calls.append(("kfind", ["str", "str"], "int", [h, n]))
        calls.append(("kindex", ["str", "str"], "int", [h, n]))
    return calls


def _norm(o):
    """A leg outcome -> ('ok', int) / ('err', ExcType)."""
    if o[0] == "ok":
        return ("ok", o[1])
    return ("err", o[1])


COUNTER_DRIVER = r'''
import json, sys
import wasmtime
store = wasmtime.Store()
mod = wasmtime.Module.from_file(store.engine, sys.argv[1])
inst = wasmtime.Instance(store, mod, [])
ex = inst.exports(store)
mem = ex["memory"]
rows = json.loads(open(sys.argv[2], encoding="utf-8").read())
def put(t):
    b = t.encode("utf-8")
    p = ex["__alloc"](store, len(b) + 4)
    mem.write(store, len(b).to_bytes(4, "little") + b, p)
    return p
for h, n in rows:
    sp = ex["__heap_ptr"].value(store)
    ex["__err_code"].set_value(store, wasmtime.Val.i32(0))
    ex["kfind"](store, put(h), put(n))
    ex["__heap_ptr"].set_value(store, wasmtime.Val.i32(sp))
print("A4R:" + json.dumps([ex["__a4_arm_ascii_find"].value(store), ex["__a4_arm_walk_find"].value(store)]))
'''


def arm_counts(tf: str, rs, work: Path) -> tuple[int, int]:
    rc, log, d = R.compile_module(KERNEL, work / "counters", fault="a4_arm_counters", pyths=tf)
    if rc != 0:
        raise RuntimeError(f"the counters build did not compile: {log[-600:]}")
    drv = d / "counters.py"
    drv.write_text(COUNTER_DRIVER, encoding="utf-8", newline="\n")
    rf = d / "rows.json"
    rf.write_text(json.dumps([[h, n] for _, h, n in rs]), encoding="utf-8")
    rc, out, err = L.run([sys.executable, str(drv), str(d / "k.wasm"), str(rf)], cwd=d,
                         env={**os.environ, "PYTHONUTF8": "1"})
    a, w = R._a4r_line(out, err, rc)
    return a, w


def kernel_legs(rs, work: Path, fault: str | None = None, pyths: str | None = None) -> dict:
    """{'wasmtime': [...], 'glue': [...]} outcomes for the kfind / kindex calls of every row."""
    rc, log, d = R.compile_module(KERNEL, work, fault=fault, pyths=pyths)
    if rc != 0:
        raise RuntimeError(f"the kernel did not compile ({fault or 'shipped'}): {log[-800:]}")
    calls = _kernel_calls(rs)
    pip = [_norm(x) for x in R.pip_kernel(d, calls)]
    glue = [_norm(x) for x in R.node_glue(d, [(f, a) for f, _, _, a in calls])]
    return {"wasmtime": pip, "glue": glue}


def cpython_leg(rs, work: Path) -> list:
    work.mkdir(parents=True, exist_ok=True)
    calls = []
    for _, h, n in rs:
        calls.append(("kfind", [h, n]))
        calls.append(("kindex", [h, n]))
    return [_norm(x) for x in R.cpython(KERNEL, calls, work)]


def verdict(rs, legs: dict, py: list, problems: list[str]) -> dict:
    n_calls = 2 * len(rs)
    for leg, o in [*legs.items(), ("cpython", py)]:
        if len(o) != n_calls:
            problems.append(f"INTEGRITY: {n_calls} calls loaded, {len(o)} run on the {leg} leg")
    if problems:
        return {"compared": 0}
    compared = 0
    for k, (src, h, n) in enumerate(rs):
        model = model_find(h, n)
        want_find, want_index = py[2 * k], py[2 * k + 1]
        if want_find != ("ok", model):
            problems.append(f"STATEMENT: the Lean transliteration gives {model} on {h!r}.find({n!r}) [{src}], "
                            f"CPython {want_find}")
        want_ix = ("ok", model) if model >= 0 else ("err", "ValueError")
        if want_index != want_ix:
            problems.append(f"STATEMENT: index {h!r}.index({n!r}) CPython {want_index}, the model implies {want_ix}")
        for leg, o in legs.items():
            if o[2 * k] != want_find:
                problems.append(f"KERNEL ({leg}): {h!r}.find({n!r}) [{src}] = {o[2 * k]}, CPython {want_find}, "
                                f"the Lean model {model}")
            if o[2 * k + 1] != want_index:
                problems.append(f"KERNEL ({leg}): {h!r}.index({n!r}) [{src}] = {o[2 * k + 1]}, CPython {want_index}")
        compared += 1
    if compared != len(rs):
        problems.append(f"INTEGRITY: {len(rs)} rows loaded, {compared} compared")
    return {"compared": compared}


SELFTESTS = (
    # (mutant, hay, needle, GREEN control rows)
    ("str_find_no_convert", "éx", "x", [("abx", "x")]),   # M1
    ("str_lying_flag", "éx", "x", [("abx", "x")]),        # M2
    ("str_m4_cont_count", "éax", "x", [("abx", "x")]),    # M4 (XA4-4: 'abx' is the ASCII positive control)
)


def selftests(tf: str | None, work: Path) -> list[str]:
    probs = []
    if tf is None:
        return ["selftest: the test-faults compiler (PYTHSCRIBE_PYTHS_TEST_FAULTS / target/test-faults) is absent"]
    for mutant, h, n, greens in SELFTESTS:
        rs = [("selftest", h, n)] + [("selftest", gh, gn) for gh, gn in greens]
        try:
            legs = kernel_legs(rs, work / mutant, fault=mutant, pyths=tf)
        except RuntimeError as e:
            probs.append(f"selftest {mutant}: {e}")
            continue
        red = legs["wasmtime"][0] != ("ok", model_find(h, n))
        if not red:
            probs.append(f"selftest {mutant}: NOT RED on {h!r}.find({n!r}) (got {legs['wasmtime'][0]})")
        for j, (gh, gn) in enumerate(greens, start=1):
            if legs["wasmtime"][2 * j] != ("ok", model_find(gh, gn)):
                probs.append(f"selftest {mutant}: the GREEN control {gh!r}.find({gn!r}) went RED "
                             f"({legs['wasmtime'][2 * j]})")
        print(f"[utf8-binding] selftest {mutant}: {'RED' if red else 'GREEN (bad)'} on {h!r}.find({n!r}) "
              f"= {legs['wasmtime'][0][1]} (CPython {model_find(h, n)})")
    # pin-dropped: one `#guard utf8FindKernel` line removed from a temp copy
    src = LEAN.read_text(encoding="utf-8").splitlines()
    k = next(i for i, ln in enumerate(src) if ln.startswith("#guard utf8FindKernel"))
    _, p = pin_problems("\n".join(src[:k] + src[k + 1:]))
    if not any(x.startswith("pin-count") for x in p):
        probs.append("selftest pin-dropped: a removed `#guard` pin was NOT caught")
    else:
        print("[utf8-binding] selftest pin-dropped: RED on the pin count")
    return probs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--no-selftest", action="store_true")
    a = ap.parse_args(argv)
    require = os.environ.get("PYTHSCRIBE_REQUIRE_ORACLE") == "1"
    pending = []
    if L.pyths_bin() is None:
        pending.append("the shipped `pyths` compiler (PYTHSCRIBE_PYTHS / target/release)")
    if L.node_bin() is None:
        pending.append("node on PATH (the glue leg)")
    if L.oracle_command()[0] is None:
        pending.append(f"the oracle: {L.oracle_command()[1]}")
    try:
        import wasmtime  # noqa: F401
    except ImportError:
        pending.append("the `wasmtime` package (the pip leg)")
    tf = L.tf_pyths_bin()
    if tf is None:
        pending.append("the test-faults compiler (the arm counters and the selftests)")
    if pending:
        for p in pending:
            print(f"[utf8-binding] PENDING {p}")
        return 1 if require else 2
    rs, problems = rows()
    work = Path(tempfile.mkdtemp(prefix="utf8b_"))
    try:
        legs = kernel_legs(rs, work / "shipped")
        py = cpython_leg(rs, work / "cpython")
        v = verdict(rs, legs, py, problems)
        fast, walk = arm_counts(tf, rs, work)
        if fast == 0 or walk == 0:
            problems.append(f"branch coverage: fast={fast} convert={walk} (both arms must run: the dead-arm control)")
        if not a.no_selftest:
            problems += selftests(tf, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"[utf8-binding] rows={len(rs)} (pins={sum(1 for r in rs if r[0] == 'pin')}, "
          f"gen={sum(1 for r in rs if r[0] == 'gen')}, two-call=3) legs=wasmtime,glue,lean,cpython "
          f"compared={v['compared']} fast={fast} convert={walk}")
    for p in problems[:40]:
        print(f"[utf8-binding] RED {p}")
    print(f"[utf8-binding] {'GREEN' if not problems else 'RED'}: {len(problems)} problem(s)")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
