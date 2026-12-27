#!/usr/bin/env python3
"""Shipped-binding differential for the Lean truthiness / arith models on the WASM path
(v0.2.5 Cluster A, #485 / #487).

The Lean models `pyBoolM` (PythExpandVerify.lean, the `#guard` pins) and `AOp` /
`preservationC1C3C4` (C1C3C4Outcome.lean) are `binds`-edges to the JS runtime
(`types.js::pyBool`, `operators.js`). The WASM backend now lowers truthiness through ONE
authority (`emit.rs::emit_truthiness`) and `and`/`or`/comparisons through the same value
contract — so the model literals must ALSO equal what the real `pyths --target js+wasm`
`.wasm` computes, run on the RAW export (no JS twin), with CPython as the third leg:

    Lean literal  ==  real pyths WASM (direct)  ==  CPython           (three-legged bind)

This is a differential against the SHIPPED artifact — never model == model.

Rows:
  * every `#guard pyBoolM (<value>) = <bool>` pin whose value is WASM-representable
    (`.list …` -> a `list[int]` param, `.num n` -> int, `.bool b` -> bool) is run through
    `1 if x else 0` / `not x` (every truthiness lowering site); pins on `.str` / `.dict`
    / `.set` / `.lenObj` / `.none` are reported as OUTSIDE the WASM domain (admission
    refuses those types, #364) — printed, never silently dropped;
  * the `pyBoolM` DEFINITION clauses for num / bool / list are READ FROM THE LEAN SOURCE
    (`| .num n => n ≠ 0`, `| .list xs => 0 < xs.length`, `| .bool b => b`) and evaluated
    on extra literals (nonzero ints, 2^32, a non-empty all-zero list, NaN, -0.0) — the
    expected value comes from the parsed clause, so editing the Lean definition changes
    the expectation (a `n > 0` edit turns the `-3` row RED);
  * `AOp` (`-`, `//`) rows are a CPYTHON DIFFERENTIAL of the shipped WASM lowering on the
    theorem's operand domain (int / float pairs): they are NOT a Lean-literal bind — the
    Lean reference side `refArith` is CPython's semantics by construction (the theorem
    proves target == reference; this script checks shipped-WASM == CPython on the same
    inputs) — and are labelled as such in the output;
  * the C4 error-KIND rows (`C4_ROWS`: `//` by zero on (int,int), (float,float), (float,int),
    and its sibling `%` on (int,int), which shares the one zero-divisor guard) assert that
    CPython raises ZeroDivisionError, that the RAW export reports exactly
    `{kind: err, exc: ZeroDivisionError}` through the `__err_code` channel (no trap, no
    `__ovf`, no other kind), and that the glue arm raises ZeroDivisionError relayed from
    that WASM status (NOT a twin re-run). The boundary is a gate, not a remark: a raw
    export that traps, sets `__ovf`, returns a value or reports another kind goes RED.

C4 boundary on the raw export, per raise source (measured on the shipped binary with
`py -3.14` as the oracle, 2026-10-23; a non-frozen scalar/list kernel unless stated):
  * int `//` / `%` by zero: err(ZeroDivisionError) via `__err_code` since spine M3
    `bbce8ad7` (`emit.rs::emit_int_zero_divisor_guard`, called first by
    `emit_checked_i64_floordiv` / `_mod`). Before it, `i64.div_s` / `rem_s` TRAPPED: that
    was the NEW-W5 class this row used to pin as a trap.  — GATED HERE.
  * float `//` by zero, (float,float) and (float,int): err(ZeroDivisionError) via
    `__err_code` (the #493a M3 C.4-C.7 division-family raise cells, `fbabadd7`). — GATED HERE.
  * other raises (list index out of range, an explicit `raise <builtin>`, a failed
    `assert`): err(<that class>) via `__err_code`. Not gated here; bound by
    `exc_propagation_shipped_binding.py` (the `raise-*` and subscript rows) and the
    CVE-2026-15903 bounds-check row in TRUST.md.
  * int overflow past i64 (e.g. `2**62 * 4`): NOT an error. The raw export sets `__ovf`
    and the glue re-runs the call on the exact JS twin (CPython returns the big int).
  * `try` / `except ZeroDivisionError` around `a // b`: not WASM-admitted; the function
    stays JS (no raw export).
  * ARRAY (`Array[...]`) kernels take the same lowering since #493b Mb1a (the frozen arm is deleted): int `//` / `%`
    by zero still TRAP on the raw export (`divide by zero` / `remainder by zero`) and the
    glue's twin re-run raises ZeroDivisionError; float `//`, `/`, `%` by zero return
    inf / inf / nan (NumPy element semantics). Outside this gate's domain (#493b owns it).

Paired negative controls (in-run, always): the compiled `.wasm` is copied and patched
in the `a_fdiv_ii` and `a_mod_ii` bodies only (length-preserving byte edits of the shared
zero-divisor guard, `PLANT_FNS`):
  * `trap`: the guard condition becomes `i32.const 0`, so `7 // 0` / `7 % 0` reach
    `i64.div_s` / `i64.rem_s` and TRAP (the pre-`bbce8ad7` world);
  * `wrong-kind`: the guard raises code 1 (ValueError) instead of its generated ZeroDivisionError code (#565).
The C4 checker must report a failure on each plant (else `PAIRED CONTROL FAILED`).
`--plant trap|wrong-kind` applies the plant to the gated module itself (the run must go RED): the
raw-export C4 rows fail, and so does the glue arm of the same int rows (`arm: twin` for `trap`, the
pre-`bbce8ad7` world; `ValueError` for `wrong-kind`), a second, independent signal.

Harness-integrity: the pin COUNT is pinned (EXPECTED_PINS: a regex drift that drops a
`#guard` line fails loud), and rows loaded == rows with BOTH outcomes present == rows compared.

Run from the repo root (needs target/{release,debug}/pyths[.exe], node, the oracle):
    python verification/wasm_cluster_a_shipped_binding.py
Env: PYTHS_BIN, PYTHS_ORACLE_PYTHON (e.g. "py -3.14").
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NET = ROOT / "tests" / "differential" / "wasm_net"
sys.path.insert(0, str(NET))
import wasm_net  # noqa: E402

LEAN = ROOT / "verification" / "PythExpandVerify.lean"
# A pin is a VALUE outcome (`= .val true|false`); the model's exceptional outcome (`= .overflow`, a `__len__`
# result past Py_ssize_t) has no WASM-representable input and is bound on the JS path by the message table.
GUARD = re.compile(r"^#guard pyBoolM \((.+?)\) = \.val (true|false)", re.M)
# The `#guard pyBoolM` pins in PythExpandVerify.lean at this commit (a pin added or
# dropped must be acknowledged here, never absorbed silently).
EXPECTED_PINS = 7
CLAUSE = re.compile(r"^def pyBoolM : PyValue → PyTruth\n((?:  \| .*\n)+)", re.M)


def lean_clauses(text: str) -> dict[str, tuple[str, str]]:
    """The `pyBoolM` definition clauses, keyed by constructor: {".num": ("n", "n ≠ 0"), ...}."""
    m = CLAUSE.search(text)
    assert m, "pyBoolM definition not found in the Lean source"
    out = {}
    for line in m.group(1).splitlines():
        cm = re.match(r"\s*\| \.(\w+)(?: (\w+))? => (.+)$", line)
        assert cm, line
        body = cm.group(3).strip()
        # a value clause is `.val <bool>` / `.val (<expr>)`; the `.lenObj` clause (the one with the
        # exceptional outcome) is outside the WASM domain and is kept as written
        vm = re.fullmatch(r"\.val (?:\((.+)\)|(\w+))", body)
        if vm:
            body = vm.group(1) or vm.group(2)
        out["." + cm.group(1)] = (cm.group(2) or "", body)
    return out


def eval_clause(clause: tuple[str, str], value) -> bool:
    """Evaluate a Lean truthiness clause on a modeled value with a tiny translator
    (`≠` -> `!=`, `xs.length` -> `len(xs)`, `decide (..)` -> `(..)`, `true/false`)."""
    var, body = clause
    # Token-level translation (word boundaries: a clause body containing e.g. `decidable`
    # or `construe` is not corrupted); an untranslatable clause fails as a clean RED.
    expr = re.sub(r"≠", "!=", body)
    expr = re.sub(r"\b(\w+)\.length\b", r"len(\1)", expr)
    expr = re.sub(r"\bdecide\b", "", expr)
    expr = re.sub(r"\btrue\b", "True", expr)
    expr = re.sub(r"\bfalse\b", "False", expr)
    env = {var: value} if var else {}
    env["len"] = len
    # eval is deliberate here: the expression is the pyBoolM clause text read from the
    # repository-controlled Lean source (never external input), evaluated with no builtins.
    try:
        return bool(eval(expr, {"__builtins__": {}}, env))  # noqa: S307
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"[wasm_cluster_a_binding] FAIL: cannot evaluate the Lean clause {body!r}: {e}") from e

PROBE = '''
def t_list(xs: list[int]) -> int:
    return 1 if xs else 0

def n_list(xs: list[int]) -> bool:
    return not xs

def t_num(a: int) -> int:
    return 1 if a else 0

def n_num(a: int) -> bool:
    return not a

def t_float(a: float) -> int:
    return 1 if a else 0

def t_bool(a: bool) -> int:
    return 1 if a else 0

def a_sub_ii(a: int, b: int) -> int:
    return a - b

def a_sub_ff(a: float, b: float) -> float:
    return a - b

def a_sub_if(a: int, b: float) -> float:
    return a - b

def a_fdiv_ii(a: int, b: int) -> int:
    return a // b

def a_fdiv_ff(a: float, b: float) -> float:
    return a // b

def a_fdiv_fi(a: float, b: int) -> float:
    return a // b

def a_mod_ii(a: int, b: int) -> int:
    return a % b
'''

# C4 error-KIND rows: (id, probe fn, params, ret, args, CPython class, provenance). The raw
# export must report exactly err(<class>) via `__err_code`; the glue must relay it (no twin).
C4_ROWS = [
    ("C4:ofdiv 7 // 0 (int,int)", "a_fdiv_ii", ["int", "int"], "int", ["7", "0"], "ZeroDivisionError",
     "bbce8ad7 emit_int_zero_divisor_guard"),
    ("C4:ofdiv -7 // 0 (int,int)", "a_fdiv_ii", ["int", "int"], "int", ["-7", "0"], "ZeroDivisionError",
     "bbce8ad7 emit_int_zero_divisor_guard"),
    ("C4:omod 7 % 0 (int,int, sibling of //)", "a_mod_ii", ["int", "int"], "int", ["7", "0"], "ZeroDivisionError",
     "bbce8ad7 emit_int_zero_divisor_guard"),
    ("C4:ofdiv 7.5 // 0.0 (float,float)", "a_fdiv_ff", ["float", "float"], "float", [7.5, 0.0], "ZeroDivisionError",
     "fbabadd7 #493a division-family raise cell"),
    ("C4:ofdiv 7.5 // 0 (float,int)", "a_fdiv_fi", ["float", "int"], "float", [7.5, "0"], "ZeroDivisionError",
     "fbabadd7 #493a division-family raise cell"),
]


def check_c4_raw(rid: str, want_exc: str, raw: dict) -> str | None:
    """The C4 raw-export statement for one row: exactly err(<want_exc>) through `__err_code`.
    Returns the failure text, or None. A trap, an `__ovf`, a value or another kind is RED."""
    if raw.get("kind") == "err" and raw.get("exc") == want_exc:
        return None
    if raw.get("kind") == "trap":
        return (f"{rid}: C4 raw export TRAPPED ({raw.get('exc')}) where the shipped boundary is "
                f"err({want_exc}) via __err_code -- the zero-divisor guard is gone (the pre-bbce8ad7 world)")
    return f"{rid}: C4 raw export reported {raw} where the shipped boundary is err({want_exc}) via __err_code"


def check_c4_glue(rid: str, want_exc: str, glue: dict) -> str | None:
    """The glue relays the kind from the WASM status: err(<want_exc>) and NOT a twin re-run."""
    if glue.get("kind") == "err" and glue.get("exc") == want_exc and glue.get("arm") != "twin":
        return None
    return f"{rid}: C4 glue arm {glue}: expected err({want_exc}) relayed from the WASM status (no twin re-run)"


# ---- the paired plants: length-preserving byte edits of ONE function body's zero-divisor guard.
def _uleb(b: bytes, i: int) -> tuple[int, int]:
    out = shift = 0
    while True:
        byte = b[i]
        i += 1
        out |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return out, i


def _wasm_layout(data: bytes) -> tuple[dict, list, int]:
    """(exports {name: (kind, index)}, code bodies [(start, end)], imported function count)."""
    assert data[:8] == b"\0asm\x01\0\0\0", "not a wasm v1 module"
    i, exports, bodies, nimp = 8, {}, [], 0
    while i < len(data):
        sid = data[i]
        size, i = _uleb(data, i + 1)
        end = i + size
        j = i
        if sid == 2:  # imports
            n, j = _uleb(data, j)
            for _ in range(n):
                for _s in range(2):
                    ln, j = _uleb(data, j)
                    j += ln
                kind = data[j]
                j += 1
                if kind == 0:
                    _, j = _uleb(data, j)
                    nimp += 1
                elif kind in (1, 2):
                    if kind == 1:
                        j += 1  # reftype
                    flag, j = _uleb(data, j)
                    _, j = _uleb(data, j)
                    if flag & 1:
                        _, j = _uleb(data, j)
                elif kind == 3:
                    j += 2  # valtype, mutability
                elif kind == 4:
                    j += 1
                    _, j = _uleb(data, j)
                else:
                    raise SystemExit(f"[wasm_cluster_a_binding] FAIL: plant: unknown import kind {kind}")
        elif sid == 7:  # exports
            n, j = _uleb(data, j)
            for _ in range(n):
                ln, j = _uleb(data, j)
                name = data[j:j + ln].decode()
                j += ln
                kind = data[j]
                idx, j = _uleb(data, j + 1)
                exports[name] = (kind, idx)
        elif sid == 10:  # code
            n, j = _uleb(data, j)
            for _ in range(n):
                sz, j = _uleb(data, j)
                bodies.append((j, j + sz))
                j += sz
        i = end
    return exports, bodies, nimp


def plant_c4(wasm: bytes, fn: str, mode: str) -> bytes:
    """Patch the zero-divisor guard of export `fn` (and nothing else):
    `local.get b; i64.eqz; if; i32.const C; global.set __err_code` (emit_int_zero_divisor_guard), where C is the
    generated-raise code of `int_divmod_zero` (#565; verification/message-table.json, a one-byte sleb128 < 64).
      trap       -> `i32.const 0; nop..` replaces `local.get b; i64.eqz` (the guard never fires)
      wrong-kind -> `i32.const 1` (the ValueError class code) replaces `i32.const C`
    Exactly one guard must match in that body, else the plant is vacuous and the run fails."""
    exports, bodies, nimp = _wasm_layout(wasm)
    kind, fidx = exports[fn]
    assert kind == 0, f"{fn} is not a function export"
    gk, err_g = exports["__err_code"]
    assert gk == 3, "__err_code is not a global export"
    start, end = bodies[fidx - nimp]
    body = wasm[start:end]
    table = json.loads((Path(__file__).resolve().parent / "message-table.json").read_text(encoding="utf-8"))
    zde = next(r["code"] for r in table["generated_raises"] if r["id"] == "int_divmod_zero")
    assert 0 < zde < 64, "the guard's code is not a one-byte sleb128"
    tail = bytes([0x50, 0x04, 0x40, 0x41, zde, 0x24]) + _leb_bytes(err_g)
    hits = []
    k = body.find(tail)
    while k != -1:
        hits.append(k)
        k = body.find(tail, k + 1)
    if len(hits) != 1:
        raise SystemExit(f"[wasm_cluster_a_binding] FAIL: plant {mode}: {len(hits)} zero-divisor guard(s) in {fn}, "
                         "expected exactly 1 (the plant would be vacuous) -- re-derive the guard bytes")
    k = hits[0]
    b = bytearray(body)
    if mode == "trap":
        # walk back over `local.get <uleb>`: the byte before the eqz ends a uleb, preceded by 0x20
        s = k - 1
        while s > 0 and b[s - 1] & 0x80:
            s -= 1
        assert b[s - 1] == 0x20, "the guard is not `local.get b; i64.eqz`"
        span = k + 1 - (s - 1)  # local.get + uleb + i64.eqz
        b[s - 1:k + 1] = bytes([0x41, 0x00]) + bytes([0x01] * (span - 2))
    elif mode == "wrong-kind":
        b[k + 4] = 0x01  # i32.const C (the generated ZeroDivisionError) -> 1 (ValueError)
    else:
        raise SystemExit(f"[wasm_cluster_a_binding] unknown plant {mode!r}")
    return wasm[:start] + bytes(b) + wasm[end:]


def _leb_bytes(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


# The functions whose zero-divisor guard the plants patch (the int `//` and `%` lowerings share it).
PLANT_FNS = ("a_fdiv_ii", "a_mod_ii")


def plant_all(wasm: bytes, mode: str) -> bytes:
    for fn in PLANT_FNS:  # length-preserving, so the other body offsets stay valid
        wasm = plant_c4(wasm, fn, mode)
    return wasm


# What each plant must actually produce on the raw export (non-vacuity: the patch did what it says).
PLANT_EXPECT = {
    "trap": lambda o: o.get("kind") == "trap",
    "wrong-kind": lambda o: o.get("kind") == "err" and o.get("exc") == "ValueError",
}


def lean_value_to_input(v: str):
    """Map a modeled `PyValue` literal to (probe fn, param type, JSON arg) or None when
    the value is outside the WASM domain."""
    v = v.strip()
    if v.startswith(".list"):
        body = v[len(".list"):].strip()
        assert body.startswith("[") and body.endswith("]"), v
        inner = body[1:-1].strip()
        elems = [] if not inner else [int(re.search(r"-?\d+", e).group()) for e in inner.split(",")]
        return "t_list", "n_list", "list[int]", [str(e) for e in elems]
    if v.startswith(".num"):
        return "t_num", "n_num", "int", str(int(v[len(".num"):].strip().strip("()")))
    if v.startswith(".bool"):
        return "t_bool", None, "bool", v.endswith("true")
    return None


def main() -> int:
    plant = None
    args = sys.argv[1:]
    if args[:1] == ["--plant"] and len(args) == 2 and args[1] in PLANT_EXPECT:
        plant = args[1]
    elif args:
        print(f"usage: {Path(__file__).name} [--plant {'|'.join(PLANT_EXPECT)}]", file=sys.stderr)
        return 2
    if not Path(wasm_net.PYTHS).exists() or not shutil.which("node"):
        print("[wasm_cluster_a_binding] pyths binary or node missing", file=sys.stderr)
        return 2
    text = LEAN.read_text(encoding="utf-8")
    pins = GUARD.findall(text)
    assert len(pins) == EXPECTED_PINS, f"{len(pins)} `#guard pyBoolM` pins found, {EXPECTED_PINS} pinned — acknowledge the change"
    clauses = lean_clauses(text)
    for k in (".num", ".list", ".bool"):
        assert k in clauses, f"pyBoolM clause {k} missing: {clauses}"

    rows = []  # (id, fn, params, ret, args, expected-normalized-value or None, note)
    outside = []
    for val, lit in pins:
        m = lean_value_to_input(val)
        if m is None:
            outside.append((val, lit))
            continue
        tfn, nfn, pty, arg = m
        want_t = "1" if lit == "true" else "0"
        rows.append((f"pin:{val}:truth", tfn, [pty], "int", [arg], want_t))
        if nfn:
            rows.append((f"pin:{val}:not", nfn, [pty], "bool", [arg], "False" if lit == "true" else "True"))
    # Definition clauses on extra literals: the EXPECTED value is computed from the
    # parsed Lean clause (`.num n => n ≠ 0` etc.), not written by hand here. Lean's
    # `.num` carries an Int; the float rows apply its `n ≠ 0` rule to a Python float
    # (the model's documented "numeric zero, int/float alike" reading; NaN is non-zero).
    def lit(b: bool) -> str:
        return "1" if b else "0"

    num, lst, bl = clauses[".num"], clauses[".list"], clauses[".bool"]
    extra = [
        ("def:num 5", "t_num", ["int"], "int", ["5"], lit(eval_clause(num, 5))),
        ("def:num -3", "t_num", ["int"], "int", ["-3"], lit(eval_clause(num, -3))),
        ("def:num 2^40", "t_num", ["int"], "int", [str(2**40)], lit(eval_clause(num, 2**40))),
        ("def:num 2^32 (would wrap to 0)", "t_num", ["int"], "int", [str(2**32)], lit(eval_clause(num, 2**32))),
        ("def:list [0,0] (non-empty all-zero)", "t_list", ["list[int]"], "int", [["0", "0"]], lit(eval_clause(lst, [0, 0]))),
        ("def:list [7]", "t_list", ["list[int]"], "int", [["7"]], lit(eval_clause(lst, [7]))),
        ("def:float 0.0", "t_float", ["float"], "int", [0.0], lit(eval_clause(num, 0.0))),
        ("def:float -0.0", "t_float", ["float"], "int", ["-0.0"], lit(eval_clause(num, -0.0))),
        ("def:float nan (truthy)", "t_float", ["float"], "int", ["nan"], lit(eval_clause(num, float("nan")))),
        ("def:float 2.5", "t_float", ["float"], "int", [2.5], lit(eval_clause(num, 2.5))),
        ("def:bool false", "t_bool", ["bool"], "int", [False], lit(eval_clause(bl, False))),
        # GT2 (#518): the clause on BOTH bool values -- with `False` alone, a `.bool b => false` clause edit was
        # invisible (tests/pythscribe/test_gt2_waiver_pairings.py, the clause:bool mutant)
        ("def:bool true", "t_bool", ["bool"], "int", [True], lit(eval_clause(bl, True))),
    ]
    rows.extend(extra)
    # AOp C1 value rows: the model's reference side is CPython; the WASM lowering must
    # agree with CPython (checked below via the CPython arm, no literal here).
    aop = []
    for a, b in [(7, 3), (-7, 3), (7, -3), (0, 5), (2**40, 7), (-(2**40), 7), (5, 2), (-5, 2)]:
        aop.append((f"AOp:osub {a} {b}", "a_sub_ii", ["int", "int"], "int", [str(a), str(b)], None))
        aop.append((f"AOp:ofdiv {a} {b}", "a_fdiv_ii", ["int", "int"], "int", [str(a), str(b)], None))
    for a, b in [(7.5, 2.0), (-7.5, 2.0), (7.5, -2.0), (0.5, 0.25), (1e300, 3.0)]:
        aop.append((f"AOp:osub {a} {b}", "a_sub_ff", ["float", "float"], "float", [a, b], None))
        aop.append((f"AOp:ofdiv {a} {b}", "a_fdiv_ff", ["float", "float"], "float", [a, b], None))
    aop.append(("AOp:osub 7 2.5", "a_sub_if", ["int", "float"], "float", ["7", 2.5], None))
    aop.append(("AOp:ofdiv 7.5 2", "a_fdiv_fi", ["float", "int"], "float", [7.5, "2"], None))
    rows.extend(aop)
    loaded = len(rows)

    scratch = Path(tempfile.mkdtemp(prefix="wasm_cluster_a_binding_"))
    src = scratch / "probe.ps"
    src.write_text(PROBE.lstrip("\n"), encoding="utf-8")
    out = scratch / "probe.js"
    r = wasm_net.run([str(wasm_net.PYTHS), "compile", str(src), "--target", "js+wasm", "-o", str(out), "--verbose"],
                     env={**os.environ, "PYTHS_NO_CACHE": "1"})
    log = wasm_net.ANSI.sub("", (r.stdout or "") + (r.stderr or ""))
    if r.returncode != 0 or not out.with_suffix(".wasm").exists():
        print(log)
        return 1
    admitted = wasm_net.wasm_admitted(log)
    need = {fn for _, fn, *_ in rows} | {fn for _, fn, *_ in C4_ROWS}
    missing = sorted(need - admitted)
    assert not missing, f"probe functions not admitted to WASM: {missing}\n{log}"
    wasm_net.rewire(out)
    glue = out.with_suffix(".glue.js")
    if glue.exists():
        wasm_net.rewire(glue)

    # Group rows per function into one spec.
    spec = {"functions": {}}
    index = {}
    for rid, fn, params, ret, args, want in rows:
        f = spec["functions"].setdefault(fn, {"params": params, "ret": ret, "calls": []})
        index[rid] = (fn, len(f["calls"]))
        f["calls"].append(args)
    sp = scratch / "probe.spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    direct = wasm_net.arm_json(["node", str(NET / "run_wasm_direct.mjs"), str(out.with_suffix(".wasm")), str(sp)], cwd=str(scratch))
    py = wasm_net.arm_json([*wasm_net.ORACLE, str(NET / "cpython_arm.py"), str(src), str(sp)], cwd=str(ROOT),
                            env=wasm_net.oracle_env())
    assert isinstance(direct, dict), direct
    assert isinstance(py, dict), py
    # Integrity (opus r3/NEW-r3-4, r4): every arm returned EXACTLY one outcome per call of
    # every probe function — a runner that truncates or drops a call fails here, loudly.
    for fname, f in spec["functions"].items():
        n = len(f["calls"])
        assert len(direct.get(fname, [])) == n, f"direct arm returned {len(direct.get(fname, []))} outcomes for {fname}, {n} calls"
        assert len(py.get(fname, [])) == n, f"cpython arm returned {len(py.get(fname, []))} outcomes for {fname}, {n} calls"

    executed = 0
    missing_outcomes = 0
    failures = []
    for rid, fn, params, ret, args, want in rows:
        f, i = index[rid]
        o = direct[f][i]
        p = py[f][i]
        if o is None or p is None:
            failures.append(f"{rid}: an arm produced no outcome (direct={o}, cpython={p})")
            missing_outcomes += 1
            continue
        executed += 1
        ok, note = wasm_net.same(p, o)
        if not ok:
            failures.append(f"{rid}: CPython {p} != WASM-direct {o} ({note})")
            continue
        if want is not None and (o["kind"] != "ok" or o["value"] != want):
            failures.append(f"{rid}: Lean literal {want} != WASM-direct {o}")
        elif want is not None and p["value"] != want:
            failures.append(f"{rid}: Lean literal {want} != CPython {p}")

    # C4 error-KIND rows (the boundary per source is in the module docstring): CPython raises
    # ZeroDivisionError; the RAW export reports exactly that kind via `__err_code`; the glue
    # relays it from the WASM status (no twin re-run).
    c4_spec = {"functions": {}}
    c4_index = []
    for rid, fn, params, ret, args, _exc, _prov in C4_ROWS:
        f = c4_spec["functions"].setdefault(fn, {"params": params, "ret": ret, "calls": []})
        c4_index.append((fn, len(f["calls"])))
        f["calls"].append(args)
    c4p = scratch / "c4.spec.json"
    c4p.write_text(json.dumps(c4_spec), encoding="utf-8")
    wasm_path = out.with_suffix(".wasm")
    shipped_wasm = wasm_path.read_bytes()

    def c4_direct_arm(wasm_file: Path) -> dict:
        d = wasm_net.arm_json(["node", str(NET / "run_wasm_direct.mjs"), str(wasm_file), str(c4p)], cwd=str(scratch))
        assert isinstance(d, dict), d
        for fname, f in c4_spec["functions"].items():
            assert len(d.get(fname, [])) == len(f["calls"]), f"C4 direct arm returned {d.get(fname)} for {fname}"
        return d

    if plant:  # --plant: the gated module itself is the mutant (this run must go RED)
        wasm_path.write_bytes(plant_all(shipped_wasm, plant))
        print(f"[wasm_cluster_a_binding] PLANT {plant}: the zero-divisor guard of {list(PLANT_FNS)} patched in the gated module")
    d4 = c4_direct_arm(wasm_path)
    g4 = wasm_net.arm_json(["node", str(NET / "run_module.mjs"), str(out), str(c4p)], cwd=str(scratch))
    p4 = wasm_net.arm_json([*wasm_net.ORACLE, str(NET / "cpython_arm.py"), str(src), str(c4p)], cwd=str(ROOT),
                            env=wasm_net.oracle_env())
    assert isinstance(g4, dict), g4
    assert isinstance(p4, dict), p4
    c4_seen = []
    for (rid, fn, _p, _r, _a, want_exc, prov), (fname, i) in zip(C4_ROWS, c4_index):
        c4_direct, c4_glue, c4_py = d4[fname][i], g4[fname][i], p4[fname][i]
        if not (c4_py["kind"] == "err" and c4_py["exc"] == want_exc):
            failures.append(f"{rid}: C4 oracle: expected {want_exc}, got {c4_py}")
        for msg in (check_c4_raw(rid, want_exc, c4_direct), check_c4_glue(rid, want_exc, c4_glue)):
            if msg:
                failures.append(msg)
        c4_seen.append((rid, prov, c4_py, c4_direct, c4_glue))

    # Paired negative controls (in-run): each plant of the shipped module must turn the C4
    # checker RED on the `a_fdiv_ii` rows, and must itself produce what it claims.
    controls = []
    for mode, expect in PLANT_EXPECT.items():
        pw = scratch / f"plant_{mode}.wasm"
        pw.write_bytes(plant_all(shipped_wasm, mode))
        dp = c4_direct_arm(pw)
        reds = []
        planted_rows = 0
        for (rid, fn, _p, _r, _a, want_exc, _prov), (fname, i) in zip(C4_ROWS, c4_index):
            if fn not in PLANT_FNS:
                continue
            planted_rows += 1
            o = dp[fname][i]
            if not expect(o):
                failures.append(f"PAIRED CONTROL FAILED: plant {mode} on {rid} produced {o}, not the planted outcome")
            msg = check_c4_raw(rid, want_exc, o)
            if msg is None:
                failures.append(f"PAIRED CONTROL FAILED: plant {mode} on {rid} ({o}) passed the C4 checker")
            else:
                reds.append(msg)
        if planted_rows == 0:
            failures.append(f"PAIRED CONTROL FAILED: plant {mode} is vacuous (no C4 row on a planted function)")
        controls.append((mode, reds))

    # (Row accounting: a null outcome is a recorded failure; the real integrity gate is
    # the per-function outcome COUNT check above, which a truncating runner fails.)
    if missing_outcomes:
        failures.append(f"integrity: {missing_outcomes} row(s) produced no outcome on an arm")
    print(f"[wasm_cluster_a_binding] pyths={wasm_net.PYTHS} oracle={' '.join(wasm_net.ORACLE)}")
    print(f"[wasm_cluster_a_binding] pyBoolM pins found: {len(pins)}; bound on the WASM path: {len(pins) - len(outside)}; "
          f"outside the WASM domain (admission refuses the type): {[v for v, _ in outside]}")
    print(f"[wasm_cluster_a_binding] rows loaded/executed(both outcomes, compared): {loaded}/{executed} "
          f"(pyBoolM: {2 * (len(pins) - len(outside)) - 1} pin rows + {len(extra)} Lean-clause rows = Lean literal == WASM == CPython; "
          f"AOp: {len(aop)} rows = CPython DIFFERENTIAL of the shipped WASM lowering on the theorem's operand domain, not a Lean-literal bind)")
    def show(o: dict) -> str:
        return o["kind"] + (f"({o['exc']})" if o.get("exc") else "") + (" via twin" if o.get("arm") == "twin" else "")

    for rid, prov, c4_py, c4_direct, c4_glue in c4_seen:
        print(f"[wasm_cluster_a_binding] {rid}: CPython={show(c4_py)}; raw export={show(c4_direct)}; "
              f"glue={show(c4_glue)} [{prov}]")
    for mode, reds in controls:
        for msg in reds:
            print(f"[wasm_cluster_a_binding] RED-OK plant {mode}: {msg}")
    for f in failures:
        print(f"[wasm_cluster_a_binding] FAIL: {f}")
    shutil.rmtree(scratch, ignore_errors=True)
    if failures:
        return 1
    print("[wasm_cluster_a_binding] OK: Lean literal == WASM-direct == CPython on every pyBoolM row; WASM-direct == CPython "
          f"on every AOp row; C4: the raw export carries the kind via __err_code on all {len(C4_ROWS)} rows "
          f"(glue relays it, no twin); {len(controls)} paired plants RED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
