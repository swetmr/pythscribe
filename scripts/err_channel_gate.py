#!/usr/bin/env python3
"""THE #565 error-channel gate, decided on the EMITTED module (#652) -- since sweep5b a TEST PROXY over the sink check.

Round 2 (sweep5b B1): the per-site authorization of every `__err_code` write is the COMPILER's own check at the
module's publication, on every build (`crates/pyths_codegen_wasm/src/err_ledger.rs`: each write is authorized by its
own provenance -- the user `raise` statement at that span, the `assert` at that span, or the generated site kind's
table row -- at the codegen output, and the splice may add, drop or change no write). This gate is its proxy over a
corpus: every corpus source is compiled through the shipped binary (a module the sink check refused is a FINDING,
named with the check's site), the module-level policy below is re-decided on the emitted bytes (its class-code rule
is module-wide, hence only a proxy: the per-site decision is the sink's), the coverage and the lanes are checked,
and the in-run controls include the sink plants through the test-faults binary (`--test-fault err_ledger_*`, built
here), each of which the compiler must refuse.

Every module the compiler emits for the raise corpus is read by `tools/err_channel_scan` (the workspace's
`wasmparser`): every `global.set` of the `__err_code` export, in every function body, with the instruction that
produced its value. Whatever Rust source spelling made a write, the write is an instruction of the module, so the
decision does not depend on how the emitter is spelled. One policy, per module:

  * the channel is the `__err_code` export: exactly one export, a defined mutable `i32` global;
  * every write is `i32.const c; global.set <channel>` (any other producer is a finding);
  * `c` is 0 (a reset); or a generated-raise code of `verification/message-table.json` `generated_raises` (32..99);
    or a code >= 100 that is a row of the module's OWN `pyths.abi` `exceptions` field (#585); or a class code
    (1..10) JUSTIFIED by the module's source: a user `raise <Class>` / `raise <Class>(...)` of that class, or an
    `assert` for AssertionError (CPython's own parse, `ast`);
  * coverage: every generated code of the table is written by at least one corpus module (else the corpus misses a
    site and the gate is RED: an unreached site is an unchecked one);
  * fail closed: a corpus module that no longer compiles is a finding.

Lanes: every non-engine corpus source is emitted three ways -- `pyths compile` (the in-process publish), the pip
`build_kernel` driver (`--emit-placeholders`, then `pyths splice`) and that splice with the raw entries exported
(`--crm-export-raw all`, the `__crm_<f>` bodies; for a module that carries a CORE-MATH region) -- so every CORE-MATH body the splicer can write is scanned.

The in-run controls (`--selftest`, also run by the default invocation): planted modules -- a generated write turned
into its class code, into an unassigned code, into a custom code the module does not carry, into a non-constant
producer, a non-mutable channel, a dropped corpus entry, a module
that no longer compiles -- each must turn the verdict RED.

  python scripts/err_channel_gate.py [--pyths BIN] [--records OUT.json]   # corpus + policy + in-run controls
Exit 0 iff every module passes, coverage is complete and every control is RED.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TABLE = REPO / "verification" / "message-table.json"
SCAN = REPO / "tools" / "err_channel_scan"
ABI = b"pyths.abi"
CLASS_CODES = {"ValueError": 1, "TypeError": 2, "IndexError": 3, "KeyError": 4, "ZeroDivisionError": 5,
               "AssertionError": 6, "RuntimeError": 7, "Exception": 8, "OverflowError": 9, "AttributeError": 10}

# ---- the corpus ------------------------------------------------------------------------------------------------------
# (id, source, engine spec or None). The raise rows of tests/differential/gen_565_raise_rows.py (every generated site
# kind with its differential twin) plus the sites those rows do not reach, the user-raise twins of every class code and
# the #585 custom-class modules.
CHANNEL = "\n\ndef g_assert(a: int) -> int:\n    assert a > 0\n    return a\n"
EXTRA = [
    # sweep5b B1: the round-1 witness shape (a generated site beside an `assert` and a user class raise)
    ("mixed_565_witness", "class E(ValueError):\n    pass\n\n\ndef f(a: int, b: int) -> int:\n    return a << b\n\n\n"
     "def g(x: int) -> int:\n    assert x > 0\n    return x\n\n\n"
     "def h(x: int) -> int:\n    if x > 5:\n        raise E(\"big\")\n    return 10 // x\n", None),
    # the sites the differential rows do not reach (value-dependent entries, NumPy element cells, engine-only cells)
    ("np_array_index", "def f(a: Array[int32, 1], i: int) -> int:\n    return a[i]\n", None),
    ("np_int_range", "def f(a: Array[uint8, 1], n: int) -> int:\n    return a[0] + n\n", None),
    ("np_float_store", "def f(a: Array[int32, 1], x: float) -> int:\n    a[0] = x\n    return a[0]\n", None),
    ("np_neg_int_pow", "def f(a: Array[int32, 1], n: int) -> int:\n    return a[0] ** n\n", None),
    ("str_len_none", "@wasm\ndef maybe_e(word: str) -> str | None:\n    return None if word == \"\" else word + \"e\"\n\n\n"
     "@wasm\ndef f(word: str) -> int:\n    return len(maybe_e(word))\n", None),
    ("engine_int_parse", "def k(s: str) -> int:\n    return int(s)\n", "k:str"),
    ("engine_range_float", "def k(x: float) -> int:\n    t = 0\n    for i in range(x):\n        t += i\n    return t\n",
     "k:float"),
    ("engine_missing_int", "def k(x: int) -> int:\n    return x + 1\n", "k:int"),
]
for _cls in CLASS_CODES:
    EXTRA.append((f"user_raise_{_cls}", f"def f(a: int) -> int:\n    if a < 0:\n        raise {_cls}\n    return a\n", None))
    EXTRA.append((f"user_raise_msg_{_cls}",
                  f"def f(a: int) -> int:\n    if a < 0:\n        raise {_cls}(\"m\")\n    return a\n", None))
EXTRA.append(("user_custom_chain", "class C1(IndexError):\n    pass\n\n\nclass C2(C1):\n    pass\n\n\n"
              "def f(a: int) -> int:\n    if a < 0:\n        raise C2(\"m\")\n    if a == 0:\n        raise C1\n    return a\n",
              None))


def corpus() -> list[tuple[str, str, str | None]]:
    sys.path.insert(0, str(REPO / "tests" / "differential"))
    try:
        import gen_565_raise_rows as R  # noqa: PLC0415 -- the differential's own cases
    finally:
        sys.path.pop(0)
    out = [(c["id"], c["src"], None) for c in R.CASES]
    out += [(i, s + CHANNEL, e) for i, s, e in EXTRA]
    return out


# ---- the table and the module's own section ------------------------------------------------------------------------
def generated_codes(path: Path = TABLE) -> dict[int, str]:
    return {r["code"]: r["id"] for r in json.loads(path.read_text(encoding="utf-8"))["generated_raises"]}


def _leb(data: bytes, i: int) -> tuple[int, int]:
    v = s = 0
    while True:
        b = data[i]
        i += 1
        v |= (b & 0x7F) << s
        s += 7
        if not b & 0x80:
            return v, i


def section_rows(wasm: bytes) -> set[int] | None:
    """The codes of the module's `pyths.abi` `exceptions` rows (empty: no field; None: no section / not JSON)."""
    i = 8
    while i < len(wasm):
        sid = wasm[i]
        size, j = _leb(wasm, i + 1)
        if sid == 0:
            n, k = _leb(wasm, j)
            if wasm[k:k + n] == ABI:
                try:
                    sec = json.loads(wasm[k + n:j + size])
                except ValueError:
                    return None
                rows = sec.get("exceptions") if isinstance(sec, dict) else None
                return {r["code"] for r in rows if isinstance(r, dict) and type(r.get("code")) is int} \
                    if isinstance(rows, list) else set()
        i = j + size
    return None


def justified_class_codes(source: str) -> set[int]:
    """The class codes the module's SOURCE raises itself: `raise K` / `raise K(...)` of a builtin class K, and
    AssertionError for an `assert` (CPython's parse of the source; a raise of a module class is a row code)."""
    out: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assert):
            out.add(CLASS_CODES["AssertionError"])
        elif isinstance(node, ast.Raise) and node.exc is not None:
            e = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            if isinstance(e, ast.Name) and e.id in CLASS_CODES:
                out.add(CLASS_CODES[e.id])
    return out


# ---- the policy ------------------------------------------------------------------------------------------------------
def judge(fact: dict, source: str, wasm: bytes, gen: dict[int, str]) -> list[str]:
    """The findings for one module (empty: it passes)."""
    if not fact.get("valid"):
        return [f"module does not validate: {fact.get('error')}"]
    if fact["err_global"] is None:
        return [] if fact["err_type"] == "absent" else [f"`__err_code` export is {fact['err_type']}"]
    if fact["err_exports"] != 1 or fact["err_type"] != "i32 mut":
        return [f"the error channel is `{fact['err_type']}` ({fact['err_exports']} exports), not one mutable i32"]
    rows = section_rows(wasm)
    just = justified_class_codes(source)
    out = []
    for w in fact["writes"]:
        where = f"func {w['func']} @{w['offset']}"
        c = w["value"]
        if w["producer"] != "i32.const":
            out.append(f"{where}: the channel is written from `{w['producer']}`, not a constant")
        elif c == 0 or c in gen:
            continue
        elif c >= 100:
            if rows is None or c not in rows:
                out.append(f"{where}: code {c} is not a row of the module's own `exceptions` field")
        elif c in CLASS_CODES.values():
            if c not in just:
                out.append(f"{where}: class code {c} with no user raise of that class in the module's source "
                           "(a compiler-generated raise must set its generated code)")
        else:
            out.append(f"{where}: code {c} is neither a reset, a generated code, a class code nor a row code")
    return out


def run_policy(mods: list[dict], gen: dict[int, str]) -> tuple[dict, list[str]]:
    """mods: [{id, source, wasm (bytes) or None, fact}] -> (per-module findings, coverage findings)."""
    per = {}
    written: set[int] = set()
    for m in mods:
        if m["wasm"] is None:
            # fail closed: a corpus module the compiler (or the splice) no longer emits is an unchecked module; one
            # the sink check refused names the check's site
            err = " ".join((m.get("stderr") or "").split())
            if "[err-channel]" in err:
                per[m["id"]] = ["refused by the error-channel sink check: "
                                + err[err.index("[err-channel]"):][:300]]
                continue
            per[m["id"]] = [f"no module emitted (rc {m.get('compile_rc')}): {err[-200:]}"]
            continue
        per[m["id"]] = judge(m["fact"], m["source"], m["wasm"], gen)
        written |= {w["value"] for w in m["fact"].get("writes", []) if w["producer"] == "i32.const"}
    missing = sorted(set(gen) - written)
    cov = [f"generated code {c} ({gen[c]}) is written by no corpus module" for c in missing]
    return per, cov


def red(per: dict, cov: list[str]) -> bool:
    return bool(cov) or any(per.values())


# ---- running ---------------------------------------------------------------------------------------------------------
def build_scanner() -> Path:
    target = Path(os.environ.get("ERR_CHANNEL_SCAN_TARGET", REPO / "target" / "err_channel_scan"))
    r = subprocess.run(["cargo", "build", "--release", "--quiet", "--manifest-path", str(SCAN / "Cargo.toml")],
                       env={**os.environ, "CARGO_TARGET_DIR": str(target)}, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"err_channel_gate: the scanner did not build:\n{r.stderr[-2000:]}")
    exe = target / "release" / ("err_channel_scan.exe" if os.name == "nt" else "err_channel_scan")
    return exe


def scan(exe: Path, paths: list[Path]) -> list[dict]:
    if not paths:
        return []
    r = subprocess.run([str(exe), *map(str, paths)], capture_output=True, text=True)
    facts = [json.loads(line) for line in r.stdout.splitlines() if line.strip()]
    if len(facts) != len(paths):
        raise SystemExit(f"err_channel_gate: the scanner answered {len(facts)} of {len(paths)} modules: {r.stderr}")
    return facts


def compile_corpus(pyths: Path, work: Path) -> list[dict]:
    mods = []
    for cid, src, engine in corpus():
        d = work / cid
        d.mkdir(parents=True)
        ps = d / "m.ps"
        ps.write_text(src, encoding="utf-8")
        if engine is None:
            cmd = [str(pyths), "compile", str(ps), "--target", "wasm", "-o", str(d / "m.wasm"), "--quiet"]
        else:
            cmd = [str(pyths), "compile", str(ps), "--target", "wasm", "--engine", engine, "-o", str(d / "m.js"),
                   "--quiet"]
        env = {**os.environ, "PYTHS_NO_CACHE": "1"}
        r = subprocess.run(cmd, capture_output=True, text=True, env=env)
        wasm = d / "m.wasm"
        mods.append({"id": cid, "source": src, "engine": engine, "path": wasm,
                     "wasm": wasm.read_bytes() if r.returncode == 0 and wasm.is_file() else None,
                     "compile_rc": r.returncode, "stderr": r.stderr[-400:] if r.returncode else ""})
        if engine is not None:
            continue
        # the pip `build_kernel` driver: placeholders, then `pyths splice` (the same `crm::publish`), and the splice
        # with the raw entries exported (`__crm_<f>`: the raw-entry bodies the default splice does not emit)
        ph = d / "ph.wasm"
        r = subprocess.run([str(pyths), "compile", str(ps), "--target", "wasm", "--emit-placeholders", "-o", str(ph),
                            "--quiet"], capture_output=True, text=True, env=env)
        for lane, extra in (("splice", []), ("splice-raw", ["--crm-export-raw", "all"])):
            out = d / f"{lane}.wasm"
            if lane == "splice-raw" and (not (d / "splice.wasm").is_file()
                                         or (d / "splice.wasm").read_bytes() == ph.read_bytes()):
                continue  # no CORE-MATH region in this module: no raw entry can be exported (the splice refuses)
            rs = subprocess.run([str(pyths), "splice", str(ph), "-o", str(out), *extra], capture_output=True, text=True,
                                env=env) if r.returncode == 0 else r
            mods.append({"id": f"{cid}@{lane}", "source": src, "engine": None, "path": out,
                         "wasm": out.read_bytes() if rs.returncode == 0 and out.is_file() else None,
                         "compile_rc": rs.returncode, "stderr": rs.stderr[-400:] if rs.returncode else ""})
    return mods


# ---- the sink controls (sweep5b B1): the compiler itself must refuse each planted write ------------------------------
# the round-1 witness module: a generated site (`a << b`, code 39) beside an `assert` (class code 6, which round 1
# authorized module-wide) and a user raise of the module's own class
SINK_WITNESS = ("class E(ValueError):\n    pass\n\n\ndef f(a: int, b: int) -> int:\n    return a << b\n\n\n"
                "def g(x: int) -> int:\n    assert x > 0\n    return x\n\n\n"
                "def h(x: int) -> int:\n    if x > 5:\n        raise E(\"big\")\n    return 10 // x\n")
# plant -> the site the refusal must name (the function of the planted write; the splice half names the module)
SINK_PLANTS = {"err_ledger_6_for_39": "in `f`", "err_ledger_off_table": "in `f`",
               "err_ledger_user_wrong_class": "in `h`", "err_ledger_table_row_dropped": "in `f`",
               "err_ledger_mislabel": "in `f`", "err_ledger_splice_adds_write": "differ from the codegen output"}


def build_tf_pyths() -> Path | None:
    target = Path(os.environ.get("ERR_CHANNEL_TF_TARGET", REPO / "target" / "test-faults"))
    r = subprocess.run(["cargo", "build", "--release", "--quiet", "-p", "pyths_cli", "--features", "test-faults"],
                       cwd=REPO, env={**os.environ, "CARGO_TARGET_DIR": str(target)}, capture_output=True, text=True)
    exe = target / "release" / ("pyths.exe" if os.name == "nt" else "pyths")
    return exe if r.returncode == 0 and exe.is_file() else None


def sink_controls(tf: Path | None, work: Path) -> list[dict]:
    """Each plant compiled through the test-faults binary must be REFUSED by the compiler with an `[err-channel]`
    error; the unplanted witness must compile (else the controls prove nothing)."""
    if tf is None:
        return [{"name": "sink-test-faults-binary", "red": False, "findings": ["the test-faults pyths did not build"]}]
    d = work / "sink"
    d.mkdir()
    ps = d / "w.ps"
    ps.write_text(SINK_WITNESS, encoding="utf-8")
    env = {**os.environ, "PYTHS_NO_CACHE": "1", "RUST_BACKTRACE": "0"}
    base = subprocess.run([str(tf), "compile", str(ps), "--target", "wasm", "-o", str(d / "base.wasm"), "--quiet"],
                          capture_output=True, text=True, env=env)
    out = [{"name": "sink-witness-compiles", "red": base.returncode == 0,  # (a GREEN baseline: `red` = holds)
            "findings": [] if base.returncode == 0 else [base.stderr[-300:]]}]
    for plant, site in SINK_PLANTS.items():
        r = subprocess.run([str(tf), "--test-fault", plant, "compile", str(ps), "--target", "wasm", "-o",
                            str(d / f"{plant}.wasm"), "--quiet"], capture_output=True, text=True, env=env)
        msg = " ".join((r.stdout + r.stderr).split())
        refused = r.returncode != 0 and "[err-channel]" in msg and site in msg
        out.append({"name": f"sink-{plant}", "red": refused,
                    "findings": [msg[msg.index("[err-channel]"):][:240] if "[err-channel]" in msg else msg[-240:]]})
    return out


# ---- the in-run controls ---------------------------------------------------------------------------------------------
def _patch_const(wasm: bytes, offset: int, new: bytes) -> bytes | None:
    """Replace the `i32.const` that produces the write at `offset` (the `global.set` opcode's offset) by `new`, which
    must have the same byte length as the const instruction (opcode + LEB)."""
    # walk back over the global.set immediate is unnecessary: `offset` IS the global.set opcode; the const ends there
    for width in range(2, 7):
        start = offset - width
        if start >= 0 and wasm[start] == 0x41:
            if width == len(new):
                return wasm[:start] + new + wasm[offset:]
    return None


def _sleb(v: int, width: int) -> bytes | None:
    """`v` as a signed LEB128 of exactly `width` bytes (padded), or None when it does not fit: a plant whose value
    is truncated would go RED for another value's reason (sweep5 #565 mutant `gate-rows-unchecked`: 150 in one byte
    is 22, an unassigned code, so the row check itself was never exercised)."""
    out = bytearray()
    x = v
    for i in range(width):
        out.append((x & 0x7F) | (0x80 if i < width - 1 else 0))
        x >>= 7
    back = 0
    for i, b in enumerate(out):
        back |= (b & 0x7F) << (7 * i)
    if out[-1] & 0x40:
        back -= 1 << (7 * width)
    return bytes(out) if back == v else None


def _const_width(wasm: bytes, offset: int) -> int | None:
    """The byte length (opcode + LEB) of the `i32.const` that ends at `offset` (the `global.set`), or None."""
    for k in range(2, 7):
        if offset - k >= 0 and wasm[offset - k] == 0x41:
            return k
    return None


def controls(mods: list[dict], gen: dict[int, str], exe: Path, work: Path) -> list[dict]:
    """Each control plants one violation into a passing corpus module (or the corpus) and requires RED."""
    out = []
    base = [m for m in mods if m["wasm"] is not None]
    gen_mod = next((m for m in base if any(w["value"] in gen for w in m["fact"]["writes"])
                    and not justified_class_codes(m["source"]) - {6}), None)
    if gen_mod is None:
        return [{"name": "no-generated-module", "red": False}]
    w = next(w for w in gen_mod["fact"]["writes"] if w["value"] in gen)
    rows = {r["code"]: r for r in json.loads(TABLE.read_text(encoding="utf-8"))["generated_raises"]}
    cls = CLASS_CODES[rows[w["value"]]["class"]]
    unassigned = next(c for c in range(32, 100) if c not in gen)
    # every planted value must FIT the site's const (else it is truncated to another value and goes RED for that
    # value's reason): a custom code >= 100 needs a two-byte LEB, i.e. a generated write of a code >= 64
    sites = [(m, w2, _const_width(m["wasm"], w2["offset"])) for m in base for w2 in m["fact"]["writes"]
             if w2["value"] in gen and not justified_class_codes(m["source"]) - {6}]

    def site_for(v: int):
        if _sleb(v, (_const_width(gen_mod["wasm"], w["offset"]) or 2) - 1) is not None:
            return gen_mod, w
        return next(((m, w2) for m, w2, k in sites if k and _sleb(v, k - 1) is not None), (None, None))

    plants = {"generated-write-as-class-code": cls, "unassigned-code": unassigned, "custom-code-not-a-row": 150,
              "non-constant-producer": None}
    for name, val in plants.items():
        m, ww = site_for(val if val is not None else 0)
        if m is None:
            out.append({"name": name, "red": False, "findings": [f"no corpus write site fits the value {val}"]})
            continue
        width = _const_width(m["wasm"], ww["offset"])
        leb = _sleb(val, width - 1) if (width and val is not None) else None
        # `nop`s then `global.get <channel>`, the const's width: a non-constant producer of the same value type
        new = None if not width else (b"\x41" + leb) if leb is not None else \
            (b"\x01" * (width - 2) + b"\x23" + bytes([m["fact"]["err_global"]])) if val is None else None
        pw = _patch_const(m["wasm"], ww["offset"], new) if new is not None else None
        if pw is None:
            # a plant that cannot be built is a control that proves nothing: NOT RED (named), never a crash
            out.append({"name": name, "red": False, "findings": [f"the plant could not be built at func "
                                                                 f"{ww['func']} @{ww['offset']} (value {val})"]})
            continue
        p = work / f"plant_{name}.wasm"
        p.write_bytes(pw)
        fact = scan(exe, [p])[0]
        # the plant must have LANDED: the scanner reads the planted value (or the non-constant producer) at the site
        at = [x for x in fact.get("writes", []) if x["offset"] == ww["offset"]]
        landed = bool(at) and (at[0]["value"] == val if val is not None else at[0]["producer"] != "i32.const")
        per, cov = run_policy([{**m, "id": name, "wasm": pw, "fact": fact}], gen)
        out.append({"name": name, "red": landed and bool(per[name]), "landed": landed, "findings": per[name][:2]})
    # the channel not a mutable i32 (a fact-level plant: the scanner's `err_type` is what the policy reads)
    per, cov = run_policy([{**gen_mod, "fact": {**gen_mod["fact"], "err_type": "i32 const"}}], gen)
    out.append({"name": "channel-not-mutable", "red": bool(per[gen_mod["id"]])})
    # the user's own raise is the only justification: the same write with the justifying raise removed is RED
    just_mod = next((m for m in base if any(w2["value"] in justified_class_codes(m["source"]) - {6}
                                            for w2 in m["fact"]["writes"])), None)
    if just_mod is not None:
        stripped = re.sub(r"\braise\s+\w+(\(.*\))?", "pass", just_mod["source"])  # the raise statement, as `pass`
        per, _ = run_policy([{**just_mod, "source": stripped}], gen)
        out.append({"name": "class-code-without-user-raise", "red": bool(per[just_mod["id"]])})
    else:
        out.append({"name": "class-code-without-user-raise", "red": False})
    # coverage: the corpus without every module that writes one generated code
    c0 = min(gen)
    kept = [m for m in base if not any(w2["value"] == c0 for w2 in m["fact"]["writes"])]
    per, cov = run_policy(kept, gen)
    out.append({"name": f"corpus-misses-code-{c0}", "red": bool(cov)})
    # fail closed: a corpus module that stops compiling is not silently dropped
    per, _ = run_policy([{**gen_mod, "wasm": None, "compile_rc": 1}], gen)
    out.append({"name": "module-not-emitted", "red": bool(per[gen_mod["id"]])})
    # sweep5b: a module the compiler's sink check refused is a finding naming the check's site
    per, _ = run_policy([{**gen_mod, "wasm": None, "compile_rc": 101,
                          "stderr": "internal compiler error: [err-channel] in `f` (defined function #1): planted"}],
                        gen)
    out.append({"name": "sink-refused-module-is-a-finding",
                "red": any("error-channel sink check" in x and "in `f`" in x for x in per[gen_mod["id"]])})
    return out


def main(argv: list[str]) -> int:
    pyths = Path(argv[argv.index("--pyths") + 1]) if "--pyths" in argv else \
        Path(os.environ.get("PYTHS_BIN", REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths")))
    if not pyths.is_file():
        print(f"err_channel_gate: no compiler at {pyths} (build `cargo build --release -p pyths_cli` first)")
        return 2
    gen = generated_codes()
    exe = build_scanner()
    with tempfile.TemporaryDirectory(prefix="errch_") as td:
        work = Path(td)
        mods = compile_corpus(pyths, work)
        emitted = [m for m in mods if m["wasm"] is not None]
        for m, f in zip(emitted, scan(exe, [m["path"] for m in emitted])):
            m["fact"] = f
        per, cov = run_policy(mods, gen)
        ctl = controls(mods, gen, exe, work) + sink_controls(build_tf_pyths(), work)
    bad = {k: v for k, v in per.items() if v}
    writes = sum(len(m["fact"]["writes"]) for m in emitted)
    print(f"err_channel_gate: {len(emitted)}/{len(mods)} corpus modules emitted, {writes} channel writes, "
          f"{len(bad)} modules with findings, generated codes covered {len(gen) - len(cov)}/{len(gen)}, "
          f"controls RED {sum(c['red'] for c in ctl)}/{len(ctl)}")
    for k, v in bad.items():
        for f in v:
            print(f"  FINDING {k}: {f}")
    for f in cov:
        print(f"  COVERAGE {f}")
    for c in ctl:
        if not c["red"]:
            print(f"  CONTROL NOT RED: {c['name']}")
    if "--records" in argv:
        Path(argv[argv.index("--records") + 1]).write_text(json.dumps({
            "modules": [{"id": m["id"], "engine": m["engine"], "compile_rc": m["compile_rc"],
                         "writes": m.get("fact", {}).get("writes"), "findings": per.get(m["id"])} for m in mods],
            "coverage": cov, "controls": ctl}, indent=1), encoding="utf-8")
    ok = not bad and not cov and all(c["red"] for c in ctl)
    print("err_channel_gate: PASS" if ok else "err_channel_gate: FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
