#!/usr/bin/env python3
"""A.5 exceptions fold -- the SHIPPING BINDING of `ExcPropagation.lean` (phase 1).

Three legs per witness, never model<->model:
  (L) the Lean reference value -- `EXPECTED` below is the SAME literal the `#guard hostRef ...` pins in
      ExcPropagation.lean §9 assert (outcome kind/value + the caller-visible lists);
  (C) live CPython: the witness source `exec`'d here (pins the oracle: C == L);
  (S) the SHIPPED path: `pyths compile --target wasm` + `pythscribe.runtime.ServerKernel` (wasmtime, the
      #515 issue's harness) and, when node is present, `pyths compile --target js+wasm` + the emitted
      glue under node (the settle order `stop -> write back -> raise`). S == C.
A witness whose `f` is NOT WASM-admitted is reported REFUSED (it runs on the exact CPython/JS path): the
Lean statement is then not shipping-bound on WASM for that shape, and the run says so.

Paired RED controls (anti-vacuity, d'):
  * the runtime settle fault `raise_before_write_back` (PYTHSCRIBE_TEST_FAULT, no rebuild needed) on
    `515-partial`: the pre-raise mutation `out[1] = 5` must be DROPPED -> differs from CPython (= the Lean
    M14 world `raiseBeforeWBW`);
  * `--mutant drop-check`: the harness compares S against a deliberately wrong expectation for one row
    and must report a failure (proves the comparison is live).
  * TABLE-PERMUTATION controls (round-2 B2, the shipped twin of Lean M15): the host code -> name table
    with codes 1/2 swapped -- glue: the emitted `__ERROR_NAMES` literal rewritten in the compiled .js;
    server: `pythscribe.runtime.status.ERROR_NAMES` swapped in-process -- must turn the `raise-ValueError`
    row RED (reported TypeError). A rewrite that finds no literal to swap is itself a FAIL (vacuous control).
  * ORD_INT guard plants (2026-10-23): the `ord-int` row (int `//` 0 in a callee; ZeroDivisionError since
    bbce8ad7) is GATED, and `inv`'s zero-divisor guard byte-patched to `trap` / `wrong-kind` must each give
    its planted outcome AND a CHANGED (failing) row state.
Rows `esc-user` / `esc-two` (round-2 B1, issue #585) let a USER exception class escape. CPython names it `E` /
`G`; the glue does too; the SERVER (`status.status_exception`) reported a generic `Exception` for every code
>= 100 until #585 (Lean M16 `serverTodayW`, now the PRE-#585 server of main `226784b48`), and the rows were
pinned KNOWN-RED. #585 carries the classes in the module's `pyths.abi` `exceptions` rows; the pins were
removed in that change. S1 (phase 2): a KNOWN-RED row whose direct arm now equals CPython is a STALE
PIN and FAILS the run (exit 1);
`--mutant stale-pin` pins a GREEN row and must FAIL. S2 (phase 2): the esc rows assert CLASS IDENTITY AND
MRO, not just `__name__` -- CPython and the direct arm must raise an object whose `type(e).__mro__` carries
every name in ESC_BASES (`isinstance(e, IndexError)` for esc-user, `isinstance(e, E)` and `isinstance(e,
IndexError)` for esc-two); since #585 it bites on every run of the direct arm. Before #729 the glue arm had
NO class objects (bridge.rs emitted `new Error(name); err.name = name`, + `.pyMro` from the section rows since
#585), so its identity was name-only and its constructor was asserted to be `Error`. Since #729 the glue raises
the module's own class, so the glue arm asserts what the direct arm asserts: the raised object's class chain (its
constructor, then each JS base class, by name) carries every name in ESC_BASES.
OWN-CLASS rows (2026-12-22): the compiler makes no kernel for a function that raises or handles a class of its own
module (`[exc-user-class]`), so its admission is a strict part of the model's `admitted` and the Lean statements, which
quantify over all of `admitted`, hold for every kernel it makes. For the rows of OWN_CLASS the shipped leg asserts that
refusal (no export `f`, the key, the function's name) and, with node, that the `js+wasm` module (its JavaScript body)
equals CPython, class identity included. The Lean value stays bound to an EXECUTED kernel: the bytes an earlier compiler
made from the same source (`exc_earlier_kernels.json`, compared by source text), which every host still loads. Control:
an earlier kernel put where the shipped one goes must FAIL the refusal check.
Ratchet row (NOT a WASM-lowering witness): `twin-ord-b1-index` -- an integer-valued float argument reroutes the
call to the JS twin. It was pinned at a divergent outcome (the index call evaluated BEFORE the raising RHS,
`out[0] = 99` kept; PLAN_445 r1 "reported, unfixed sibling"); the twin now evaluates the RHS first, as CPython
does, so the pin is CPython's outcome and the row is GATED: any other outcome is CHANGED and fails the run.

TABLE TRANSLITERATION leg (lock revision 1, 2026-10-31, A4-E code 10): the Lean tables are HAND transliterations of
shipped sources, and code 10 has no `raise-K` row (the typed str checker refuses a user `raise AttributeError`; only
the engine's missing-slot str cells raise it, on the pandas lanes -- `tests/pythscribe/data_engine/test_a4e_try.py`
/ `test_a4e_cells.py` are its shipped-path witnesses). So the LITERALS themselves are bound here, every run, with no
binary: Lean `builtinCode` == `pyths_hir::exception_code`; Lean `glueFixedNames` == the UNCONDITIONAL rows of the
`bridge.rs __ERROR_NAMES` literal and Lean `glueStrRow` == the rows under its `if str_glue` (R-A4-55: row 10 is
conditional in the SOURCE, not just present); Lean `serverBuiltinNames` == `status.py ERROR_NAMES`. Paired RED
controls (in memory, every run): a Lean row 10 renamed, the bridge's `if str_glue` guard removed (row 10
unconditional), the status row 10 dropped, `exception_code("AttributeError")` moved to 11. `--tables-only` runs just
this leg (no binary). The table leg reads SOURCES only, so on its own it can certify an emitted artifact that lacks
a row (Codex C4 r1 BLOCKER: `let str_glue = false;` planted before the row-10 conditional leaves it and all four of its
controls GREEN while the emitted glue decodes code 10 as `Exception`).

EXECUTED CODE-TABLE leg (C4 round 2, 2026-11-04; every mode with a binary, before the witness rows): for EVERY arm of
`exception_code` (parsed, never hand-listed; == the Lean literals by the table leg) and BOTH module kinds (a str module:
`@wasm def f(s: str) -> str`, which takes the str glue; a scalar module: `def f(a: int) -> int`), the code is RAISED
through the EMITTED artifact: a carrier `raise ValueError` / `raise TypeError` pair is compiled, the single byte where
they differ (the raise site's `i32.const`, inside the code section; anything else FAILS) is set to the code, and the
UNCHANGED emitted glue runs it under node and the server arm under wasmtime. The caught class and message must equal
the Lean pin (the Lean glue literal of that kind with `lookupName`'s fallback; the server literal) and CPython 3.14.7's
`raise K` (class, `str(e)`, the exception line); where the compiler REFUSES `raise K` in that kind (code 10 in both
kinds, R-A4-22; the scalar glue's decode of 10 is the `|| 'Exception'` fallback, R-A4-55/S5) the row is UNREACHABLE
from source and the Lean pin alone binds it. Where `raise K` / `raise K("m")` is admitted, the DIRECT row compares glue
and server with CPython too (one KNOWN-RED message pin, pre-existing: the glue writes `KeyError: m` where CPython's line
is `KeyError: 'm'`; a stale pin FAILS). Paired RED controls (in-run): `codex-plant-no-str-row` (the str glue with its
emitted row-10 line removed: the artifact Codex's plant emits), `scalar-glue-gains-row-10`, `server-row-10-dropped`,
`table-row-dropped` (coverage). The source-level plant itself (bridge.rs with `let str_glue = false;`, rebuilt) turns
this leg RED: recorded in EXC_PROPAGATION_STATEMENTS.md §11. `--code-table-only` runs the table leg + this leg.
With the glue arm requested (no `--no-glue`), a missing `node` FAILS the run (never a silent skip).

GENERATED EDGE SWEEP leg (C4 round 3, Codex C4 r2 BLOCKER at this file's direct rows: messages were only bare or `"m"`
and `msg == ""` emitted the bare class): `exc_propagation_edge_sweep.py` runs in every FULL run (glue arm on), and in
the quick `--no-glue` leg only with `--edge-sweep` (Fable C4 r3: the quick leg stays lock + direct arm, about 30 s) -- every code-table class
and a user subclass of each x the argument catalogue x six access paths x three probe kinds, at the glue, the server and
`pyths run`, vs CPython 3.14.7 -- with its own paired controls; pre-existing divergences are pinned in
`exc_edge_sweep_pins.json` (stale pins FAIL). The direct rows here now run bare `raise K`, `K("")` and `K("m")`.

Usage: python verification/exc_propagation_shipped_binding.py [--pyths PATH] [--no-glue [--edge-sweep]] [--mutant drop-check|stale-pin]
                                                              [--tables-only | --code-table-only]
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

# ---- the table transliteration leg (lock revision 1): Lean literals vs the shipped sources ----------------------
LEAN_SRC = Path(__file__).resolve().parent / "ExcPropagation.lean"
BRIDGE_RS = REPO / "crates" / "pyths_codegen_wasm" / "src" / "bridge.rs"
STATUS_PY = REPO / "pythscribe" / "runtime" / "status.py"
HIR_RS = REPO / "crates" / "pyths_hir" / "src" / "wasm_analysis.rs"
_LEAN_ROW = re.compile(r"\((\d+),\s*\.([A-Za-z]+)\)")
_LEAN_ARM = re.compile(r"\|\s*\.([A-Za-z]+)\s*=>\s*some\s+(\d+)")


def _cpy_name(lean: str) -> str:
    """Lean constructor -> CPython class name: `valueError` -> `ValueError`, `exception` -> `Exception`."""
    return lean[0].upper() + lean[1:]


def _lean_def_body(text: str, name: str) -> str:
    """The text of a column-0 `def <name>` up to the next blank line (the literal tables are one paragraph each)."""
    m = re.search(rf"^def {re.escape(name)}\b[^\n]*\n(.*?)(?:\n\s*\n|\Z)", text, re.S | re.M)
    if m is None:
        raise SystemExit(f"table leg: `def {name}` not found in {LEAN_SRC.name} (the parser is stale)")
    return m.group(0)


def lean_tables(text: str) -> dict:
    """The four Lean literals, as {code: CPython name} / {CPython name: code}."""
    rows = lambda name: {int(c): _cpy_name(k) for c, k in _LEAN_ROW.findall(_lean_def_body(text, name))}  # noqa: E731
    arms = _LEAN_ARM.findall(_lean_def_body(text, "builtinCode"))
    return {"glue_fixed": rows("glueFixedNames"), "glue_str": rows("glueStrRow"), "server": rows("serverBuiltinNames"),
            "codegen": {_cpy_name(k): int(c) for k, c in arms}}


def bridge_tables(text: str) -> tuple[dict[int, str], dict[int, str]]:
    """(unconditional rows, rows under `if str_glue`) of the `__ERROR_NAMES` literal `bridge.rs` emits."""
    block = text.split("const __ERROR_NAMES = {", 1)[1].split("function __check_err", 1)[0]
    pair = re.compile(r"(\d+)\s*:\s*'([A-Za-z]+)'")
    if "if str_glue {" in block:
        head, rest = block.split("if str_glue {", 1)
        cond, tail = rest.split("}", 1)
    else:
        head, cond, tail = block, "", ""
    uncond = {int(c): n for c, n in pair.findall(head) + pair.findall(tail) if 1 <= int(c) < 100}
    return uncond, {int(c): n for c, n in pair.findall(cond) if 1 <= int(c) < 100}


def status_table(text: str) -> dict[int, str]:
    block = text.split("ERROR_NAMES = {", 1)[1].split("}", 1)[0]
    return {int(c): n for c, n in re.findall(r'(\d+)\s*:\s*"([A-Za-z]+)"', block) if 1 <= int(c) < 100}


def hir_table(text: str) -> dict[str, int]:
    body = text.split("pub fn exception_code", 1)[1].split("_ => return None", 1)[0]
    return {n: int(c) for n, c in re.findall(r'"([A-Za-z]+)"\s*=>\s*(\d+)', body)}


def table_violations(lean: str, bridge: str, status: str, hir: str) -> list[str]:
    L = lean_tables(lean)
    uncond, cond = bridge_tables(bridge)
    srv, cg = status_table(status), hir_table(hir)
    bad = []
    if L["glue_fixed"] != uncond:
        bad.append(f"Lean glueFixedNames {L['glue_fixed']} != bridge.rs unconditional __ERROR_NAMES rows {uncond}")
    if L["glue_str"] != cond:
        bad.append(f"Lean glueStrRow {L['glue_str']} != bridge.rs rows under `if str_glue` {cond} (R-A4-55: row 10 must be "
                   "CONDITIONAL in the source)")
    if L["server"] != srv:
        bad.append(f"Lean serverBuiltinNames {L['server']} != status.py ERROR_NAMES {srv}")
    if L["codegen"] != cg:
        bad.append(f"Lean builtinCode {L['codegen']} != pyths_hir::exception_code {cg}")
    if {**L["glue_fixed"], **L["glue_str"]} != L["server"]:
        bad.append("Lean: glue fixed+str rows != server rows (the 508-pin twin)")
    if len(L["glue_fixed"]) < 9 or 10 not in L["glue_str"] or 10 not in L["server"] or cg.get("AttributeError") != 10:
        bad.append(f"table leg parsed too little (vacuous): {L} / hir {cg}")
    return bad


def table_leg() -> list[str]:
    """The leg + its paired controls; returns the failure lines (empty = GREEN)."""
    lean, bridge = LEAN_SRC.read_text(encoding="utf-8"), BRIDGE_RS.read_text(encoding="utf-8")
    status, hir = STATUS_PY.read_text(encoding="utf-8"), HIR_RS.read_text(encoding="utf-8")
    fails = [f"TABLE: {p}" for p in table_violations(lean, bridge, status, hir)]
    controls = {
        "lean-row-10-renamed": (lean.replace("[(10, .attributeError)]", "[(10, .exception)]"), bridge, status, hir),
        "bridge-row-10-unconditional": (lean, re.sub(r"if str_glue \{\n(\s*out\.push_str\(\"  10: 'AttributeError',\\n\"\);\n)\s*\}",
                                                    r"\1", bridge), status, hir),
        "status-row-10-dropped": (lean, bridge, re.sub(r'\n\s*10: "AttributeError",', "", status, count=1), hir),
        "hir-attributeerror-11": (lean, bridge, status, hir.replace('"AttributeError" => 10', '"AttributeError" => 11')),
    }
    for name, texts in controls.items():
        if texts == (lean, bridge, status, hir):
            fails.append(f"PAIRED CONTROL FAILED: table mutant {name} did not change its source (anchor stale, vacuous)")
        elif not table_violations(*texts):
            fails.append(f"PAIRED CONTROL FAILED: table mutant {name} stayed GREEN")
        else:
            print(f"RED-OK   table mutant {name:30s} -> {table_violations(*texts)[0][:110]}")
    if not fails:
        L = lean_tables(lean)
        print(f"OK       tables: Lean builtinCode == exception_code ({len(L['codegen'])} arms); glue fixed rows "
              f"{sorted(L['glue_fixed'])} == bridge.rs unconditional; glue str row {sorted(L['glue_str'])} == the "
              f"`if str_glue` row; server {sorted(L['server'])} == status.py")
    return fails


# ---- the GENERATED-RAISE leg (#565, lock revision 5) ---------------------------------------------------------------
# The Lean model binds the generated codes three ways, and each is checked here against what ships:
#   STATIC    the Lean region `genRaiseRows` (+ the `gen<Entry>` constants) == the codegen `GenRaise` enum's
#             `code()` / `class()` (crates/pyths_hir/src/generated_raises.rs) == the pip `GENERATED_RAISES` == the JS
#             `__PY_GENERATED_RAISES`; the Lean `siteCode` names the entries emit.rs's three model sites name (the list
#             load / store `emit_index_oob(GenRaise::..)`, the `DivCell::IntTrueDiv` arm); `codes_caught_by` carries the
#             generated leg over `GenRaise::ALL` by class (Lean `genCaught := genRaiseRows`).
#   EXECUTED  the shipped binary's kernels for the model's three sites (`xs[3]`, `xs[3] = 9`, `1 / a` with a = 0) are run
#             on the server arm with `status.code_exception` observed: the RAW `__err_code` must equal the Lean
#             `siteCode`, and the raised class / `str(e)` must equal CPython 3.14.7 (glue too: name + message); the
#             handler twins (`except IndexError` / `except ZeroDivisionError` catch, a user `class E(IndexError)` does
#             not) must equal CPython.
# Paired RED controls (in memory, every run): a Lean row's class changed, a Lean site code moved to the store entry,
# the emit.rs division arm moved to the float entry, the `codes_caught_by` generated leg removed, a pip row's class
# changed; executed: the Lean pin moved (the observed 35 vs a pinned 3: main's site code) and a kernel whose
# `i32.const 35; global.set` is byte-patched to 3 (main's emission) -- each must turn the leg RED.
GENRAISE_RS = REPO / "crates" / "pyths_hir" / "src" / "generated_raises.rs"
GEN_PY = REPO / "pythscribe" / "runtime" / "generated_raises.py"
GEN_JS = REPO / "crates" / "pyths_codegen_wasm" / "src" / "generated_raises.js"
EMIT_RS = REPO / "crates" / "pyths_codegen_wasm" / "src" / "emit.rs"


def _camel(s: str) -> str:
    return "".join(p.capitalize() for p in s.split("_"))


def lean_gen(text: str) -> dict:
    rows = {int(c): _cpy_name(k) for c, k in _LEAN_ROW.findall(_lean_def_body(text, "genRaiseRows"))}
    consts = {n: int(c) for n, c in re.findall(r"^def gen([A-Z][A-Za-z0-9]*) : Nat := (\d+)$", text, re.M)}
    sites = dict(re.findall(r"\|\s*\.(listLoad|listStore|div)\s*=>\s*gen([A-Z][A-Za-z0-9]*)", _lean_def_body(text, "siteCode")))
    shipped = _lean_def_body(text, "shippedW")
    return {"rows": rows, "consts": consts, "sites": sites,
            "caught_all": re.search(r"genCaught\s*:=\s*genRaiseRows\b", shipped) is not None,
            "gen_site": re.search(r"\bgen\s*:=\s*siteCode\b", shipped) is not None}


def rs_gen(text: str) -> tuple[dict[str, int], dict[str, str]]:
    code_b = text.split("pub const fn code(self)", 1)[1].split("pub const fn", 1)[0]
    cls_b = text.split("pub const fn class(self)", 1)[1].split("pub const fn", 1)[0]
    return ({n: int(c) for n, c in re.findall(r"GenRaise::(\w+)\s*=>\s*(\d+)", code_b)},
            dict(re.findall(r'GenRaise::(\w+)\s*=>\s*"(\w+)"', cls_b)))


def py_gen(text: str) -> dict[int, str]:
    ns: dict = {}
    exec(compile(text, "generated_raises.py", "exec"), ns)  # noqa: S102 -- the repo's own generated table
    return {c: v[0] for c, v in ns["GENERATED_RAISES"].items()}


def js_gen(text: str) -> dict[int, str]:
    return {int(c): n for c, n in re.findall(r'^\s*(\d+): \["(\w+)"', text, re.M)}


def emit_sites(text: str) -> dict:
    div = re.search(r"DivCell::IntTrueDiv\s*=>\s*GenRaise::(\w+)", text)
    oob = set(re.findall(r"emit_index_oob\(GenRaise::(\w+)", text))
    body = text.split("fn codes_caught_by(", 1)[1].split("\n    fn ", 1)[0] if "fn codes_caught_by(" in text else ""
    leg = re.search(r"for\s+site\s+in\s+GenRaise::ALL\s*\{\s*if\s+site\.class\(\)\s*==\s*name\s*\{\s*out\.push\(site\.code\(\)\);",
                    body) is not None
    return {"div": div.group(1) if div else None, "oob": oob, "caught_leg": leg}


def gen_violations(lean: str, rs: str, py: str, js: str, emit: str) -> list[str]:
    L = lean_gen(lean)
    codes, classes = rs_gen(rs)
    rs_rows = {codes[n]: classes.get(n) for n in codes}
    bad = []
    if len(L["rows"]) < 20 or len(codes) != len(classes):
        bad.append(f"generated leg parsed too little (vacuous): Lean {len(L['rows'])} rows, Rust {len(codes)}/{len(classes)}")
    if L["rows"] != rs_rows:
        bad.append(f"Lean genRaiseRows != GenRaise code()/class() (diff {sorted(set(L['rows'].items()) ^ set(rs_rows.items()))[:4]})")
    if L["rows"] != py_gen(py):
        bad.append("Lean genRaiseRows != pythscribe/runtime/generated_raises.py GENERATED_RAISES classes")
    if L["rows"] != js_gen(js):
        bad.append("Lean genRaiseRows != generated_raises.js __PY_GENERATED_RAISES classes")
    if L["consts"] != codes:
        bad.append(f"Lean gen<Entry> constants != GenRaise::code() (diff {sorted(set(L['consts'].items()) ^ set(codes.items()))[:4]})")
    E = emit_sites(emit)
    want = {"listLoad": "ListIndex", "listStore": "ListAssignIndex", "div": E["div"]}
    if L["sites"] != want:
        bad.append(f"Lean siteCode {L['sites']} != the emit.rs sites {want}")
    for s in ("ListIndex", "ListAssignIndex"):
        if s not in E["oob"]:
            bad.append(f"emit.rs: no `emit_index_oob(GenRaise::{s}` site (the Lean {s} site has no shipped referent)")
    if not (E["caught_leg"] and L["caught_all"] and L["gen_site"]):
        bad.append(f"codes_caught_by generated leg {E['caught_leg']} / Lean shippedW genCaught := genRaiseRows "
                   f"{L['caught_all']} / gen := siteCode {L['gen_site']}: the handler match is not bound")
    return bad


def gen_static_leg() -> list[str]:
    texts = tuple(p.read_text(encoding="utf-8") for p in (LEAN_SRC, GENRAISE_RS, GEN_PY, GEN_JS, EMIT_RS))
    lean, rs, py, js, emit = texts
    fails = [f"GEN: {p}" for p in gen_violations(*texts)]
    controls = {
        "lean-row-class-changed": (lean.replace("(35, .indexError)", "(35, .keyError)", 1), rs, py, js, emit),
        "lean-site-to-store-entry": (lean.replace(".listLoad => genListIndex", ".listLoad => genListAssignIndex", 1),
                                     rs, py, js, emit),
        "emit-div-arm-float-entry": (lean, rs, py, js, emit.replace("DivCell::IntTrueDiv => GenRaise::IntTrueDivZero",
                                                                    "DivCell::IntTrueDiv => GenRaise::FloatDivZero", 1)),
        "emit-caught-leg-removed": (lean, rs, py, js, emit.replace("out.push(site.code());", "let _ = site;", 1)),
        "pip-row-class-changed": (lean, rs, py.replace("35: ('IndexError'", "35: ('KeyError'", 1), js, emit),
    }
    for name, t in controls.items():
        if t == texts:
            fails.append(f"PAIRED CONTROL FAILED: generated mutant {name} did not change its source (anchor stale, vacuous)")
        elif not gen_violations(*t):
            fails.append(f"PAIRED CONTROL FAILED: generated mutant {name} stayed GREEN")
        else:
            print(f"RED-OK   generated mutant {name:28s} -> {gen_violations(*t)[0][:110]}")
    if not fails:
        L = lean_gen(lean)
        print(f"OK       generated: Lean genRaiseRows ({len(L['rows'])} rows) == GenRaise == pip == JS; siteCode "
              f"{L['sites']} == emit.rs; codes_caught_by generated leg bound")
    return fails


# every row carries the error channel (a guard `raise`, as the model's `pickBody` does): a module without one lowers an
# out-of-range index to `unreachable` (a trap the fallback net re-runs), outside the model's `err_propagates` fragment
GUARD = "    if i > 100:\n        raise ValueError\n"
GEN_ROWS = {
    # id: (source, ptypes, rtype, args, Lean site)
    "gen-load": ("def f(xs: list[int], i: int) -> int:\n" + GUARD + "    return xs[i]\n", ["list[int]", "int"], "int",
                 [[1, 2, 3], 3], "listLoad"),
    "gen-store": ("def f(xs: list[int], i: int) -> int:\n" + GUARD + "    xs[i] = 9\n    return 0\n", ["list[int]", "int"],
                  "int", [[1, 2, 3], 3], "listStore"),
    "gen-div": ("def f(i: int) -> float:\n" + GUARD + "    return 1 / i\n", ["int"], "float", [0], "div"),
}
# (a CAUGHT ÷0 -- `try: x = 1 / i except ZeroDivisionError` -- is not WASM-admitted today: it runs on the exact path,
# so the generated ZeroDivisionError code's handler leg is held by the Lean H4g law + the static `codes_caught_by` leg)
GEN_TWINS = {
    "gen-caught": ("def f(xs: list[int], i: int) -> int:\n    try:\n        x = xs[i]\n    except IndexError:\n"
                   "        return -1\n    return x\n", ["list[int]", "int"], "int", [[1, 2, 3], 3]),
    "gen-caught-exc": ("def f(xs: list[int], i: int) -> int:\n    try:\n        x = xs[i]\n    except Exception:\n"
                       "        return -2\n    return x\n", ["list[int]", "int"], "int", [[1, 2, 3], 3]),
    "gen-miss": ("def f(xs: list[int], i: int) -> int:\n    try:\n        x = xs[i]\n    except ValueError:\n"
                 "        return -1\n    return x\n", ["list[int]", "int"], "int", [[1, 2, 3], 3]),
    "gen-user-miss": ("class E(IndexError):\n    pass\n\ndef f(xs: list[int], i: int) -> int:\n    try:\n        x = xs[i]\n"
                      "    except E:\n        return -1\n    return x\n", ["list[int]", "int"], "int", [[1, 2, 3], 3]),
}


def lean_site_codes(text: str) -> dict[str, int]:
    L = lean_gen(text)
    return {site: L["consts"][entry] for site, entry in L["sites"].items()}


def observe_code(wasm: Path, pt, rt, args) -> tuple:
    """Run on the server arm, recording the RAW `__err_code` the status decode receives."""
    from pythscribe.runtime import Sandbox, ServerKernel
    from pythscribe.runtime import status as _st
    seen: list[int] = []
    orig = _st.code_exception

    def spy(code, msg):
        seen.append(code)
        return orig(code, msg)
    _st.code_exception = spy
    name, msg = "NO-RAISE", ""
    try:
        k = ServerKernel.from_wasm(wasm, name=wasm.stem, sandbox=Sandbox(fuel=10_000_000))
        rb = [i for i, t in enumerate(pt) if t.startswith("list")]
        k.call("f", pt, [list(x) if isinstance(x, list) else x for x in args], read_back=rb, return_type=rt)
    except Exception as e:  # noqa: BLE001
        name, msg = type(e).__name__, str(e)
    finally:
        _st.code_exception = orig
    return (seen[-1] if seen else None), name, msg


def gen_row_fails(wid: str, obs: tuple, pin: int, cpy: tuple) -> list[str]:
    code, name, msg = obs
    bad = []
    if code != pin:
        bad.append(f"{wid}: the shipped kernel set __err_code {code}, the Lean siteCode pins {pin}")
    if (name, msg) != (cpy[0], cpy[1]):
        bad.append(f"{wid}: server raised {name}({msg!r}), CPython {cpy[0]}({cpy[1]!r})")
    return bad


def patch_code(wasm: bytes, old: int, new: int) -> bytes:
    pat = bytes([0x41, old, 0x24])
    if wasm.count(pat) != 1:
        raise RuntimeError(f"patch: `i32.const {old}; global.set` occurs {wasm.count(pat)} times, expected 1 (vacuous)")
    return wasm.replace(pat, bytes([0x41, new, 0x24]))


def gen_exec_leg(pyths: Path, work: Path, glue: bool) -> list[str]:
    fails = []
    pins = lean_site_codes(LEAN_SRC.read_text(encoding="utf-8"))
    for wid, (src, pt, rt, args, site) in GEN_ROWS.items():
        c = cpython_raise(src, args)
        d = work / f"gen_{wid}"
        d.mkdir()
        w = compile_ps(pyths, src, d, "k", "wasm")
        obs = observe_code(w, pt, rt, args)
        bad = gen_row_fails(wid, obs, pins[site], c)
        if glue:
            gd = work / f"geng_{wid}"
            gd.mkdir()
            g = run_glue(compile_ps(pyths, src, gd, "k", "js+wasm"), args)
            want_msg = f"{c[0]}: {c[1]}" if c[1] else c[0]
            if g[0] != "err" or g[1] != c[0] or g[4] != want_msg:
                bad.append(f"{wid}: glue {g[1]}({g[4]!r}) != CPython {want_msg!r}")
        fails += bad
        if not bad:
            print(f"OK       {wid:20s} __err_code {obs[0]} == Lean siteCode .{site}; {obs[1]}({obs[2]!r}) == CPython"
                  + (" (glue too)" if glue else ""))
        if wid == "gen-load":
            # executed paired controls: the Lean pin moved to main's class code, and main's emission (35 -> 3)
            if not gen_row_fails(wid, obs, 3, c):
                fails.append("PAIRED CONTROL FAILED: generated exec control lean-pin-class-code stayed GREEN")
            else:
                print(f"RED-OK   generated exec control lean-pin-class-code -> {gen_row_fails(wid, obs, 3, c)[0][:100]}")
            pw = d / "k_main.wasm"
            pw.write_bytes(patch_code(w.read_bytes(), pins[site], 3))
            pobs = observe_code(pw, pt, rt, args)
            pb = gen_row_fails(wid, pobs, pins[site], c)
            if not pb:
                fails.append(f"PAIRED CONTROL FAILED: generated exec control main-emission stayed GREEN ({pobs})")
            else:
                print(f"RED-OK   generated exec control main-emission      -> {pb[0][:100]}")
    for wid, (src, pt, rt, args) in GEN_TWINS.items():
        want = norm(cpython(src, args))
        d = work / f"gent_{wid}"
        d.mkdir()
        if wid in OWN_CLASS:
            kernel, bad = own_class_leg(pyths, wid, src, d)
            fails += bad
        else:
            kernel = compile_ps(pyths, src, d, "k", "wasm")
        s = norm(run_direct(kernel, pt, rt, args))
        if s[0] == "refused":
            fails.append(f"{wid}: not WASM-admitted (the twin is vacuous)")
        elif s != want:
            fails.append(f"{wid}: direct {s} != CPython {want}")
        else:
            print(f"OK       {wid:20s} direct == CPython {want}")
    return fails


PICK = "def pick(xs: list[int], i: int) -> int:\n    if i > 100:\n        raise ValueError\n    return xs[i]\n\n"
FXO = "def f(xs: list[int], out: list[int]) -> int:\n"
L2 = ["list[int]", "list[int]"]

# id -> (source, param types, return type, args, EXPECTED (kind, value-or-class, lists))
# EXPECTED mirrors the Lean `#guard hostRef` pins (ExcPropagation.lean §9) one to one.
W = {
    "515-issue": (PICK + FXO + "    v = pick(xs, 10)\n    out[0] = 99\n    return v\n", L2, "int",
                  [[1, 2, 3], [7, 7, 7]], ("err", "IndexError", [[1, 2, 3], [7, 7, 7]])),
    "515-partial": (PICK + FXO + "    out[1] = 5\n    v = pick(xs, 10)\n    out[0] = 99\n    return v\n", L2, "int",
                    [[1, 2, 3], [7, 7, 7]], ("err", "IndexError", [[1, 2, 3], [7, 5, 7]])),
    "515-hang": (PICK + FXO + "    i = 0\n    while pick(xs, i) != 5:\n        i = i + 1\n    out[0] = i\n    return i\n",
                 L2, "int", [[1, 2, 3], [7, 7, 7]], ("err", "IndexError", [[1, 2, 3], [7, 7, 7]])),
    "445-try-call": (PICK + FXO + "    x = 0\n    try:\n        x = pick(xs, 10)\n    except IndexError:\n        x = -1\n"
                     "    out[0] = x\n    return x\n", L2, "int", [[1, 2, 3], [7, 7, 7]], ("ok", -1, [[1, 2, 3], [-1, 7, 7]])),
    "445-dummy": (FXO + "    x = 5\n    try:\n        x = xs[10]\n    except IndexError:\n        pass\n    return x\n",
                  L2, "int", [[1, 2, 3], [7, 7, 7]], ("ok", 5, [[1, 2, 3], [7, 7, 7]])),
    "445-out-buffer": (FXO + "    try:\n        out[0] = xs[10]\n    except IndexError:\n        pass\n    return 0\n",
                       L2, "int", [[1, 2, 3], [7, 7, 7]], ("ok", 0, [[1, 2, 3], [7, 7, 7]])),
    "nested-try": (FXO + "    try:\n        try:\n            x = xs[10]\n        except ValueError:\n            pass\n"
                   "    except IndexError:\n        return -1\n    return 0\n", L2, "int", [[1, 2, 3], [7, 7, 7]],
                   ("ok", -1, [[1, 2, 3], [7, 7, 7]])),
    "tuple-handler": (FXO + "    try:\n        x = xs[10]\n    except (ValueError, KeyError):\n        return -1\n    return 0\n",
                      L2, "int", [[1, 2, 3], [7, 7, 7]], ("err", "IndexError", [[1, 2, 3], [7, 7, 7]])),
    "exc-vs-runtime": (FXO + "    try:\n        raise Exception\n    except RuntimeError:\n        return -1\n    return 0\n",
                       L2, "int", [[1, 2, 3], [7, 7, 7]], ("err", "Exception", [[1, 2, 3], [7, 7, 7]])),
    "subclass-caught": ("class E(IndexError):\n    pass\n\n" + FXO + "    try:\n        raise E\n    except IndexError:\n"
                        "        return -1\n    return 0\n", L2, "int", [[1, 2, 3], [7, 7, 7]], ("ok", -1, [[1, 2, 3], [7, 7, 7]])),
    "base-not-caught": ("class E(IndexError):\n    pass\n\n" + FXO + "    try:\n        x = xs[10]\n    except E:\n"
                        "        return -1\n    return 0\n", L2, "int", [[1, 2, 3], [7, 7, 7]], ("err", "IndexError", [[1, 2, 3], [7, 7, 7]])),
    "handler-clears": (FXO + "    try:\n        x = xs[10]\n    except IndexError:\n        x = -1\n    out[0] = x\n    return x\n",
                       L2, "int", [[1, 2, 3], [7, 7, 7]], ("ok", -1, [[1, 2, 3], [-1, 7, 7]])),
    "ord-b1": ("def inv(a: float) -> float:\n    return 1.0 / a\n\ndef f(xs: list[float], a: float) -> None:\n    xs[10] = inv(a)\n",
               ["list[float]", "float"], "None", [[1.0, 2.0, 3.0], 0.0], ("err", "ZeroDivisionError", [[1.0, 2.0, 3.0]])),
    "reraise-in-handler": (FXO + "    try:\n        try:\n            x = xs[10]\n        except IndexError:\n            raise KeyError\n"
                           "    except KeyError:\n        return -2\n    return 0\n", L2, "int", [[1, 2, 3], [7, 7, 7]],
                           ("ok", -2, [[1, 2, 3], [7, 7, 7]])),
    # B1: a USER class escapes uncaught (Lean `wEsc`): pre-raise write kept, class named `E`.
    "esc-user": ("class E(IndexError):\n    pass\n\n" + FXO + "    out[1] = 5\n    raise E\n", L2, "int",
                 [[1, 2, 3], [7, 7, 7]], ("err", "E", [[1, 2, 3], [7, 5, 7]])),
    # B1: the SECOND registered class escapes (Lean `wEsc2`, code 101): registration-order numbering.
    "esc-two": ("class E(IndexError):\n    pass\n\nclass G(E):\n    pass\n\n" + FXO + "    raise G\n    return 0\n",
                L2, "int", [[1, 2, 3], [7, 7, 7]], ("err", "G", [[1, 2, 3], [7, 7, 7]])),
}
# B2: one row per admitted builtin, raised UNCAUGHT (Lean `wRaise k`): a typo at any code 1..8 in any host
# table goes RED here. (OverflowError, code 9, is not WASM-raisable; it is pinned by the Lean literal guards
# and tests/pythscribe/test_server_err_code_508.py only.)
ADMITTED = ["ValueError", "TypeError", "IndexError", "KeyError", "ZeroDivisionError", "AssertionError",
            "RuntimeError", "Exception"]
for _k in ADMITTED:
    W[f"raise-{_k}"] = (FXO + f"    raise {_k}\n    return 0\n", L2, "int", [[1, 2, 3], [7, 7, 7]],
                        ("err", _k, [[1, 2, 3], [7, 7, 7]]))
# S2: the MRO names (class identity + bases) the esc rows must carry, checked by isinstance-style membership
# in `type(e).__mro__` on CPython and on the direct arm, and in the glue arm's class chain (see the docstring).
ESC_BASES = {"esc-user": ["E", "IndexError"], "esc-two": ["G", "E", "IndexError"]}
# KNOWN-RED direct-arm pins. Empty since #585 landed: the server reads the module's own `exceptions` rows (the
# `pyths.abi` section) and raises the user class, so `esc-user` / `esc-two` equal CPython (class, MRO, write-back);
# their pins were removed in that change (S1: a stale pin FAILS the run).
KNOWN_RED_DIRECT: dict = {}
# Ratchet row (direct/server arm): an int `//` by zero inside a callee, before a store. It was a LOUD TRAP
# (pin ("err","WasmTrap",[[1,2,3]])) until spine M3 bbce8ad7, whose `emit_int_zero_divisor_guard` raises
# ZeroDivisionError through `__err_code` first; the run reported `NOW-FIXED (update the pin)`, so the pin
# is updated to the measured outcome, which equals CPython (nothing written back). The row is now GATED:
# any other outcome -- a return to the trap included -- is CHANGED and fails the run. Paired in-run
# controls (ORD_INT_PLANTS): the zero-divisor guard of `inv` byte-patched by the cluster-A gate's ONE plant
# helper (`plant_c4`): `trap` must reproduce the old pin and turn the row RED, `wrong-kind` must raise
# ValueError and turn it RED. (Lean side: ExcPropagation.lean's `BOp` docstring still says an int `//` by
# zero traps; it is under the spec_lock_exc.py `--statements-at f806a1a2` provenance lock and is NOT edited
# here -- an open question for the lock owner.)
ORD_INT = ("def inv(a: int) -> int:\n    return 1 // a\n\ndef f(xs: list[int], a: int) -> None:\n    xs[10] = inv(a)\n",
           ["list[int]", "int"], "None", [[1, 2, 3], 0], ("err", "ZeroDivisionError", [[1, 2, 3]]))
# plant mode -> the outcome the patched module must produce (non-vacuity of the control)
ORD_INT_PLANTS = {"trap": ("err", "WasmTrap", [[1, 2, 3]]), "wrong-kind": ("err", "ValueError", [[1, 2, 3]])}


def ord_int_state(d, pin, icp):
    """(state, fails?) of the ORD_INT row for a direct-arm outcome `d`."""
    if d == pin:
        return ("PINNED (== CPython)" if pin == icp else "PINNED (divergent)"), False
    if d == icp:
        return "NOW-FIXED (update the pin)", False
    return "CHANGED", True
# the JS-twin store-order ratchet row. Pinned at ("err","ZeroDivisionError",[[7.5],[99]]) (index call first) until the
# 2026-12-20 full run measured CPython's outcome (RHS first, nothing written to `out`); now pinned there and GATED.
TWIN = ("def inv(a: float) -> float:\n    return 1.0 / a\n\ndef index(out: list[int]) -> int:\n    out[0] = 99\n    return 0\n\n"
        "def f(xs: list[float], out: list[int], a: float) -> None:\n    xs[index(out)] = inv(a)\n",
        [[7.5], [7], 0.0], ("err", "ZeroDivisionError", [[7.5], [7]]))


def cpython(src, args):
    ns: dict = {}
    exec(compile(src, "<w>", "exec"), ns)  # noqa: S102 -- the oracle
    a = [list(x) if isinstance(x, list) else x for x in args]
    try:
        v = ns["f"](*a)
        return ("ok", v, [x for x in a if isinstance(x, list)], [])
    except Exception as e:  # noqa: BLE001
        return ("err", type(e).__name__, [x for x in a if isinstance(x, list)], [c.__name__ for c in type(e).__mro__])


def compile_ps(pyths, src, work: Path, stem, target):
    p = work / f"{stem}.ps"
    p.write_text(src, encoding="utf-8")
    out = work / (f"{stem}.wasm" if target == "wasm" else f"{stem}.js")
    r = subprocess.run([str(pyths), "compile", str(p), "--target", target, "-o", str(out)], capture_output=True, text=True,
                       encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(f"{stem}/{target}: {r.stderr[-600:]}")
    return out


# the witnesses that raise or handle a class of their own module: no kernel today, an earlier compiler's kernel below
OWN_CLASS = ("subclass-caught", "base-not-caught", "esc-user", "esc-two", "gen-user-miss")
EARLIER_KERNELS = Path(__file__).resolve().parent / "exc_earlier_kernels.json"


def earlier_kernel(wid: str, src: str, work: Path) -> Path:
    """The kernel an earlier compiler made from this very source."""
    row = json.loads(EARLIER_KERNELS.read_text(encoding="utf-8"))[wid]
    if row["source"] != src:
        raise RuntimeError(f"{wid}: {EARLIER_KERNELS.name} was made from another source")
    out = work / f"earlier_{wid.replace('-', '_')}.wasm"
    out.write_bytes(base64.b64decode(row["wasm"]))
    return out


def own_class_fails(wid: str, wasm: Path, said: str) -> list[str]:
    """The shipped compiler makes no kernel for `f` and says so, by default, with the key and the function's name."""
    from pythscribe.runtime import ServerKernel
    bad = []
    if wasm.is_file() and "f" in ServerKernel.from_wasm(wasm, name=wasm.stem).exports:
        bad.append(f"{wid}: `f` uses a class of its own module and has a kernel")
    if not re.search(r"function `f` is not in the wasm output: \[exc-user-class\] `f` ", said):
        bad.append(f"{wid}: the compiler does not say that `f` has no kernel: {said[-200:]!r}")
    return bad


def own_class_leg(pyths: Path, wid: str, src: str, work: Path) -> tuple[Path, list[str]]:
    """(an earlier compiler's kernel, what is wrong with today's refusal)"""
    d = work / f"own_{wid.replace('-', '_')}"
    d.mkdir()
    (d / "k.ps").write_text(src, encoding="utf-8")
    r = subprocess.run([str(pyths), "compile", str(d / "k.ps"), "--target", "wasm", "-o", str(d / "k.wasm")],
                       capture_output=True, text=True, encoding="utf-8")
    said, old = r.stdout + r.stderr, earlier_kernel(wid, src, d)
    fails = own_class_fails(wid, d / "k.wasm", said)
    if r.returncode != 0:  # the message is read from a compile that succeeded (a module with no kernel left is no error)
        fails.append(f"{wid}: the compile failed (rc {r.returncode}): {said[-200:]!r}")
    if not own_class_fails(wid, old, said) or not own_class_fails(wid, d / "k.wasm", ""):
        fails.append(f"PAIRED CONTROL FAILED: {wid}: a kernel, or a silent refusal, passed the own-class check")
    if not fails:
        print(f"REFUSED  {wid:20s} [exc-user-class], named by default; RED-OK an earlier kernel in its place, a dropped message")
    return old, fails


def run_direct(wasm, ptypes, rtype, args, fault=None):
    from pythscribe.runtime import FuelExhausted, Sandbox, ServerKernel
    if not Path(wasm).is_file():  # no function admitted: pyths emits no .wasm
        return ("refused", None, None, [])
    k = ServerKernel.from_wasm(wasm, name=wasm.stem, sandbox=Sandbox(fuel=50_000_000))
    if "f" not in k.exports:
        return ("refused", None, None, [])
    a = [list(x) if isinstance(x, list) else x for x in args]
    rb = [i for i, t in enumerate(ptypes) if t.startswith("list")]
    old = os.environ.get("PYTHSCRIBE_TEST_FAULT")
    if fault:
        os.environ["PYTHSCRIBE_TEST_FAULT"] = fault
    mro: list = []
    try:
        r = k.call("f", ptypes, a, read_back=rb, return_type=rtype)
        res = ("ok", None if rtype == "None" else r.value)
    except FuelExhausted:
        res = ("err", "FuelExhausted")
    except Exception as e:  # noqa: BLE001
        res = ("err", type(e).__name__)
        mro = [c.__name__ for c in type(e).__mro__]
    finally:
        if fault:
            if old is None:
                os.environ.pop("PYTHSCRIBE_TEST_FAULT", None)
            else:
                os.environ["PYTHSCRIBE_TEST_FAULT"] = old
    return (*res, [x for x in a if isinstance(x, list)], mro)


DRV = r"""
import { readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
const spec = JSON.parse(await readFile(process.argv[2], "utf8"));
const mod = await import(pathToFileURL(spec.module).href);
const rt = await import("pyths-runtime");
const args = spec.args;
const chainOf = (x) => {  // the raised object's class chain: its constructor, then each JS base class by name
  const chain = [];
  for (let c = x && x.constructor; typeof c === "function" && c !== Function.prototype; c = Object.getPrototypeOf(c)) chain.push(c.name);
  return chain;
};
// wasmfinal1 r2 (review C; #768 finding 1: read from the PROTOTYPE chain, never from `x.constructor`): the IDENTITY of
// the raised object against CPython's MRO `id.mro`: `inst` -- x instanceof the program's own class of each name (the
// module's export) or the runtime's builtin class (null: none to test); `chain` -- position i of the object's prototype
// chain is named mro[i] only if it IS that class's prototype (then `Error`: Error.prototype), any other prototype is
// "?<its own constructor's name, or anon>"; `leaf` -- the object's own prototype IS the module's class `id.cls`'s
const classOf = (n) => { const C = mod[n] ?? rt[n]; return typeof C === "function" ? C : null; };
const protoChain = (x, mro) => {
  const names = [...mro, "Error"], want = [...mro.map((n) => classOf(n)?.prototype), Error.prototype], out = [];
  let p = x === null || x === undefined ? null : Object.getPrototypeOf(Object(x));
  for (let i = 0; p && p !== Object.prototype && i < 64; p = Object.getPrototypeOf(p), i++) {
    if (i < want.length && want[i] !== undefined && p === want[i]) { out.push(names[i]); continue; }
    const own = Object.getOwnPropertyDescriptor(p, "constructor");
    out.push("?" + (own && typeof own.value === "function" ? own.value.name : "anon"));
  }
  return out;
};
const ident = (x, id) => ({ name: x && x.name, chain: protoChain(x, id.mro), msg: x && x.message,
  leaf: x !== null && x !== undefined && typeof mod[id.cls] === "function" && Object.getPrototypeOf(Object(x)) === mod[id.cls].prototype,
  inst: id.mro.map((n) => { const C = classOf(n); return C ? x instanceof C : null; }) });
let out;
try { const v = mod.f(...args); out = { ok: true, v: v === undefined ? null : v, args }; }
catch (e) {
    out = { ok: false, name: e && e.name, chain: chainOf(e), msg: e && e.message, args };
    if (spec.id) {
      out.ident = ident(e, spec.id);
      // the identity controls, built from the REAL caught object: a wrong leaf class above the right chain;
      // unrelated constructors that only share the expected names; the right object with a wrong message
      const W = { Wrong: class extends e.constructor {} }.Wrong;
      let B = Error;
      for (const n of [...spec.id.mro].reverse()) B = { [n]: class extends B {} }[n];
      const sn = new B(e.message); Object.defineProperty(sn, "name", { value: e.name });
      // #768 finding 1: a subclass whose prototype has its own `constructor` deleted
      const L = { Wrong: class extends e.constructor {} }.Wrong;
      delete L.prototype.constructor;
      out.plants = { "wrong-leaf": ident(new W(e.message), spec.id), "same-name": ident(sn, spec.id),
                     "wrong-msg": ident(new e.constructor(String(e.message) + "!"), spec.id),
                     "lost-ctor": ident(new L(e.message), spec.id) };
    }
}
process.stdout.write(JSON.stringify(out));
"""


def run_glue(js: Path, args, id_spec=None):
    d = js.parent
    nm = d / "node_modules" / "pyths-runtime"
    if not nm.exists():
        shutil.copytree(REPO / "runtime", nm)
    (d / "_drv.mjs").write_text(DRV, encoding="utf-8")
    (d / "_spec.json").write_text(json.dumps({"module": str(js), "args": args, "id": id_spec}), encoding="utf-8")
    try:
        p = subprocess.run([shutil.which("node"), "--no-warnings", str(d / "_drv.mjs"), str(d / "_spec.json")],
                           capture_output=True, text=True, encoding="utf-8", cwd=str(d), timeout=60)
    except subprocess.TimeoutExpired:
        return ("err", "Timeout", [], [], None, {})
    if p.returncode != 0:
        return ("err", "NodeFailure:" + p.stderr[-200:], [], [], None, {})
    o = json.loads(p.stdout)
    lists = [x for x in o["args"] if isinstance(x, list)]
    return ("ok", o["v"], lists, [], None, o) if o["ok"] else ("err", o["name"], lists, o.get("chain") or [], o.get("msg"), o)


def esc_identity(wid: str, src: str, args):
    """CPython's identity of the esc row's raised exception (wasmfinal1 r2, review C): the class, its MRO without
    `object`, and `str(e)`. The glue object must be an instance of the program's class and of every MRO class
    (`inst`), have that class's prototype as its own prototype (`leaf`), have the prototype chain MRO + the JS `Error`
    root in order, each position the prototype of that class (`chain`; #768 finding 1: read from prototypes, never from
    `constructor`), and carry `str(e)` as its message (`msg`)."""
    ns: dict = {}
    exec(compile(src, "<w>", "exec"), ns)  # noqa: S102 -- the oracle
    try:
        ns["f"](*[list(x) if isinstance(x, list) else x for x in args])
    except Exception as e:  # noqa: BLE001
        mro = [c.__name__ for c in type(e).__mro__ if c is not object]
        return {"cls": type(e).__name__, "mro": mro, "str": str(e)}
    raise RuntimeError(f"{wid}: CPython did not raise")


def esc_identity_fails(wid: str, ob: dict | None, cpy: dict) -> list[str]:
    if not ob:
        return [f"{wid}: glue raised no observable object"]
    want = {"chain": cpy["mro"] + ["Error"], "leaf": True, "inst": [True] * len(cpy["mro"]), "msg": cpy["str"]}
    return [f"{wid}: glue {k} {ob.get(k)!r} != CPython's {v!r}" for k, v in want.items() if ob.get(k) != v]


def norm(o):
    kind, v, lists = o[:3]
    return (kind, v, [[float(y) if isinstance(y, float) else y for y in x] for x in (lists or [])])


# ---- the EXECUTED code-table leg (Codex C4 r1 BLOCKER, 2026-11-04) ------------------------------------------------
# The table leg above reads the generator's SOURCE; a binding that reads the source proves nothing about the emitted
# artifact (Codex's plant: `let str_glue = false;` before the row-10 conditional keeps that leg GREEN while the emitted
# glue lacks row 10 and decodes code 10 as `Exception`). This leg EXECUTES the emitted artifact for EVERY row of the
# codegen code table (`pyths_hir::exception_code`, parsed -- never hand-listed; asserted == the Lean literals by the
# table leg), on both module kinds (the str glue: a `str` in the export signature; the scalar glue: none):
#   PLANTED  a carrier `raise ValueError` (code 1) is compiled, and its ONE raise site `i32.const 1; global.set
#            __err_code` in `f` is rewritten to `i32.const c` (length-preserving; exactly one hit, else the row is
#            vacuous and FAILS). The emitted glue is run UNCHANGED under node and the .wasm on the server arm: this is
#            the only way to execute code 10, whose sole shipped raise site is the engine's missing-slot str cell
#            (`$pyths_str_attr`; a user `raise AttributeError` is refused). The caught class AND message must equal
#            the Lean pin (the Lean glue literal for that kind, with `lookupName`'s `|| 'Exception'` fallback; the
#            server literal) and CPython 3.14.7's `raise K` -- except where the code is UNREACHABLE in that kind (the
#            compiler refuses `raise K` there: scalar code 10, R-A4-55/S5), where the pin alone binds.
#   DIRECT   `raise K` and `raise K("m")` compiled from source, where the compiler admits them on WASM: glue and
#            server == CPython (class, message, MRO on the server).
# Paired RED controls (in-run): `codex-plant-no-str-row` (the emitted str glue with its row-10 line removed -- the
# artifact Codex's plant emits), `scalar-glue-gains-row-10`, `server-row-10-dropped`, `table-row-dropped` (the
# generated row set shrunk: the coverage check must FAIL).
KIND_SRC = {
    # kind -> (source template, param types, return type, args); the str kernel needs the explicit `@wasm`
    "str": ("@wasm\ndef f(s: str) -> str:\n    raise {r}\n    return s\n", ["str"], "str", ["a"]),
    "scalar": ("def f(a: int) -> int:\n    raise {r}\n    return a\n", ["int"], "int", [3]),
}
CARRIER_CLS, CARRIER_CODE = "ValueError", 1
STR_ROW_LINE = "  10: 'AttributeError',\n"  # the line `bridge.rs` emits under `if str_glue`


def codegen_rows() -> list[tuple[int, str]]:
    """The code table to execute: every arm of the shipped `exception_code`, sorted by code."""
    return sorted((c, n) for n, c in hir_table(HIR_RS.read_text(encoding="utf-8")).items())


def lean_pin(L: dict, host: str, kind: str, code: int) -> str:
    """The Lean model's decode of `code` on `host` for a module of `kind` (`lookupName`, fallback `Exception`)."""
    table = L["server"] if host == "server" else {**L["glue_fixed"], **(L["glue_str"] if kind == "str" else {})}
    return table.get(code, "Exception")


def cpython_raise(src: str, args) -> tuple[str, str, list[str], str]:
    """(class name, str(e), MRO names, the traceback's last line `Name[: str(e)]`) of CPython running `src`'s f."""
    import traceback
    ns: dict = {"wasm": lambda fn: fn}
    exec(compile(src, "<code-table>", "exec"), ns)  # noqa: S102 -- the oracle
    try:
        ns["f"](*args)
    except Exception as e:  # noqa: BLE001
        return (type(e).__name__, str(e), [c.__name__ for c in type(e).__mro__],
                traceback.format_exception_only(e)[-1].rstrip("\n"))
    return "NO-RAISE", "", [], ""


# KNOWN-RED (pre-existing on main, not this branch's regression; backlog): the emitted glue builds the JS message as
# `${name}: ${raw literal}` (bridge.rs __check_err), so `raise KeyError("m")` reads `KeyError: m` where CPython's
# exception line (and the pyths JS runtime's `String(e)`) is `KeyError: 'm'` (KeyError's str is the key's repr). Pinned
# at the CURRENT glue outcome; a row whose glue now equals CPython is a STALE PIN and FAILS (remove it in that change).
KNOWN_RED_GLUE_MSG = {("KeyError", "str", "m"): "KeyError: m", ("KeyError", "scalar", "m"): "KeyError: m"}
# ... and the same `${name}: ${raw}` format on `K("")` (C4 r3, found by the generated edge sweep; pre-existing on main
# d9a2a51a): the glue reads `ValueError: ` where CPython's exception line is `ValueError` (empty str(e): no colon) and
# `KeyError: ''` for KeyError. Every class the compiler admits a `raise K("")` for, both kinds; `pin_glue_empty` adds
# the rows for the classes the code table yields (a pin no row observes FAILS, so the set cannot over-claim).
def pin_glue_empty(names) -> None:
    for n in names:
        for kind in KIND_SRC:
            KNOWN_RED_GLUE_MSG[(n, kind, "")] = f"{n}: "


def plant_err_code(w1: bytes, w2: bytes, new: int) -> bytes:
    """`w1` / `w2` are the SAME carrier compiled with `raise ValueError` (code 1) / `raise TypeError` (code 2): they must
    differ in exactly ONE byte, the raise site's `i32.const` immediate (`0x41 <1|2>` followed by `global.set`, 0x24), in
    the code section. That byte of `w1` is set to `new` (length-preserving). Anything else FAILS (the plant would be
    vacuous or would patch something other than the user's raise site)."""
    assert 0 <= new < 64, "single-byte sleb only"
    from wasm_cluster_a_shipped_binding import _uleb

    def code_section(w: bytes) -> tuple[int, int]:
        j = 8
        while j < len(w):
            size, body = _uleb(w, j + 1)
            if w[j] == 10:
                return body, body + size
            j = body + size
        raise RuntimeError("plant: no code section")
    # the carriers are compared on their CODE SECTION only: a custom section (the embedded source / its digest) differs
    # with the raised class's spelling and is never executed
    (a0, a1), (b0, b1) = code_section(w1), code_section(w2)
    if a1 - a0 != b1 - b0 or a0 != b0:
        raise RuntimeError(f"plant: the code-1 / code-2 carriers' code sections differ in place or length "
                           f"({a0}..{a1} / {b0}..{b1})")
    diff = [i for i in range(a0, a1) if w1[i] != w2[i]]
    if len(diff) != 1:
        raise RuntimeError(f"plant: the code-1 / code-2 carriers differ in {len(diff)} byte(s), expected exactly 1")
    i = diff[0]
    if not (w1[i] == CARRIER_CODE and w2[i] == 2 and w1[i - 1] == 0x41 and w1[i + 1] == 0x24):
        raise RuntimeError(f"plant: the differing byte at {i} is not `i32.const 1|2; global.set` "
                           f"({w1[i - 1:i + 2].hex()} / {w2[i - 1:i + 2].hex()})")
    j, k = 8, None  # the byte must lie inside the code section (id 10)
    while j < len(w1):
        sid = w1[j]
        size, body = _uleb(w1, j + 1)
        if sid == 10 and body <= i < body + size:
            k = sid
        j = body + size
    if k != 10:
        raise RuntimeError(f"plant: the differing byte at {i} is outside the code section")
    return w1[:i] + bytes([new]) + w1[i + 1:]


def glue_file(d: Path, stem: str) -> Path:
    return d / f"{stem}.glue.js"


def run_server_raw(wasm: Path, ptypes, rtype, args) -> tuple[str, str, list[str]]:
    """(class name, str(e), MRO names) of the server arm, or ('NO-RAISE'|'refused', ...)."""
    from pythscribe.runtime import Sandbox, ServerKernel
    if not wasm.is_file():
        return "refused", "", []
    k = ServerKernel.from_wasm(wasm, name=wasm.stem, sandbox=Sandbox(fuel=10_000_000))
    if "f" not in k.exports:
        return "refused", "", []
    try:
        k.call("f", ptypes, list(args), read_back=[], return_type=rtype)
    except Exception as e:  # noqa: BLE001
        return type(e).__name__, str(e), [c.__name__ for c in type(e).__mro__]
    return "NO-RAISE", "", []


class CodeTableBuild:
    """One emitted carrier per kind (js+wasm, compiled once) and its planted copies."""

    def __init__(self, pyths: Path, work: Path):
        self.pyths, self.work, self.n = pyths, work, 0

    def emit(self, kind: str, raise_: str, sub: str) -> tuple[Path, Path | None]:
        """Compile the kind's template with `raise <raise_>` to js+wasm in a fresh dir; (dir, .wasm or None)."""
        src, *_ = KIND_SRC[kind]
        self.n += 1
        d = self.work / f"ct_{sub}_{self.n}"
        d.mkdir()
        try:
            compile_ps(self.pyths, src.format(r=raise_), d, "k", "js+wasm")
        except RuntimeError as e:
            # an explicit `@wasm` the compiler cannot honour is a REFUSAL (the admission verdict); anything else is a
            # failure of the leg itself
            if "cannot be honored" not in str(e):
                raise
            return d, None
        w = d / "k.wasm"
        return d, (w if w.is_file() else None)

    def planted(self, kind: str, code: int, glue_edit=None) -> tuple[Path, Path]:
        d, w = self.emit(kind, CARRIER_CLS, f"{kind}_c{code}")
        _, w2 = self.emit(kind, "TypeError", f"{kind}_c{code}_twin")
        if w is None or w2 is None:
            raise RuntimeError(f"code-table carrier `raise {CARRIER_CLS}` / `raise TypeError` ({kind}) is not WASM-admitted: "
                               "the leg is vacuous")
        w.write_bytes(plant_err_code(w.read_bytes(), w2.read_bytes(), code))
        if glue_edit is not None:
            g = glue_file(d, "k")
            g.write_text(glue_edit(g.read_text(encoding="utf-8")), encoding="utf-8")
        return d, w


def code_table_observe(b: CodeTableBuild, kind: str, code: int, glue: bool, glue_edit=None, server_names=None):
    """Planted observation of `code` in a `kind` module: {'glue': (name, msg), 'server': (name, msg)}."""
    _, pt, rt, args = KIND_SRC[kind]
    d, w = b.planted(kind, code, glue_edit)
    obs = {}
    if glue:
        o = run_glue(d / "k.js", list(args))
        obs["glue"] = (o[1], o[4]) if o[0] == "err" else ("NO-RAISE", None)
    if server_names is not None:
        from pythscribe.runtime import status as _st
        saved = dict(_st.ERROR_NAMES)
        try:
            _st.ERROR_NAMES.clear()
            _st.ERROR_NAMES.update(server_names)
            s = run_server_raw(w, pt, rt, args)
        finally:
            _st.ERROR_NAMES.clear()
            _st.ERROR_NAMES.update(saved)
    else:
        s = run_server_raw(w, pt, rt, args)
    obs["server"] = (s[0], s[1])
    return obs


def code_table_row_fails(L: dict, kind: str, code: int, cls: str, obs: dict, cpy: tuple, reachable: bool) -> list[str]:
    """The comparison of ONE planted row (also the function every paired control re-runs)."""
    bad = []
    for host, (name, msg) in obs.items():
        pin = lean_pin(L, host, kind, code)
        want_msg = pin if host == "glue" else ""  # a planted code carries no __err_msg: the glue message is the name
        if name != pin or msg != want_msg:
            bad.append(f"code {code} ({cls}) {kind} {host}: emitted artifact raised {name!r} message {msg!r} != Lean pin "
                       f"{pin!r} message {want_msg!r}")
        elif pin != cpy[0] and reachable:
            bad.append(f"code {code} ({cls}) {kind} {host}: Lean pin {pin!r} != CPython {cpy[0]!r} on a code the "
                       f"compiler ADMITS in a {kind} module")
    return bad


def code_table_leg(pyths: Path, work: Path, glue: bool) -> list[str]:
    """Execute every codegen code-table row through the str glue, the scalar glue and the server; returns failures."""
    fails: list[str] = []
    L = lean_tables(LEAN_SRC.read_text(encoding="utf-8"))
    rows = codegen_rows()
    pin_glue_empty(n for _, n in rows if n != "AttributeError")  # code 10: `raise AttributeError` is refused (R-A4-22)
    b = CodeTableBuild(pyths, work)
    if not glue:
        print("NOTE     code-table leg: glue arm OFF (--no-glue); the server arm runs alone")
    executed: dict[str, set[int]] = {"str": set(), "scalar": set()}
    known_red_msg: list = []
    reach: dict[tuple[str, int], bool] = {}
    for code, cls in rows:
        for kind, (tmpl, pt, rt, args) in KIND_SRC.items():
            cpy = cpython_raise(tmpl.format(r=cls), args)
            if cpy[0] != cls or cpy[1] != "":
                fails.append(f"code {code} ({cls}): CPython `raise {cls}` gave {cpy[:2]} (oracle drift)")
                continue
            # DIRECT: the compiler decides admission; admitted -> the shipped outcome must be CPython's
            d, w = b.emit(kind, cls, f"{kind}_d{code}")
            reachable = w is not None
            reach[(kind, code)] = reachable
            if reachable:
                # None = the bare class; "" is `K("")` (Codex C4 r2 BLOCKER: `msg == ""` used to emit the bare class,
                # but CPython's `raise KeyError("")` reads `KeyError: ''`). The full argument catalogue x paths x
                # observables is the generated edge sweep (exc_propagation_edge_sweep.py), run as a leg below.
                for msg in (None, "", "m"):
                    rs = cls if msg is None else f"{cls}({msg!r})"
                    c2 = cpython_raise(tmpl.format(r=rs), args)
                    dd, ww = (d, w) if msg is None else b.emit(kind, rs, f"{kind}_dm{code}")
                    if ww is None:
                        fails.append(f"code {code} ({cls}) {kind}: `raise {rs}` refused while `raise {cls}` is admitted")
                        continue
                    sv = run_server_raw(ww, pt, rt, args)
                    if (sv[0], sv[1]) != c2[:2] or not all(n in sv[2] for n in c2[2][:-1]):
                        fails.append(f"code {code} ({cls}) {kind} direct server `raise {rs}`: {sv} != CPython {c2}")
                    if glue:
                        o = run_glue(dd / "k.js", list(args))
                        got = (o[1], o[4]) if o[0] == "err" else ("NO-RAISE", None)
                        pin = KNOWN_RED_GLUE_MSG.get((cls, kind, msg))
                        if pin is not None and got == (c2[0], pin) and pin != c2[3]:
                            known_red_msg.append((cls, kind, msg))
                            print(f"KNOWN-RED code-table {code:2d} {cls:18s} {kind:6s} direct glue `raise {rs}` message "
                                  f"{got[1]!r} != CPython {c2[3]!r} (pinned; pre-existing glue message format)")
                        elif pin is not None and got == (c2[0], c2[3]):
                            fails.append(f"code {code} ({cls}) {kind} direct glue `raise {rs}`: STALE PIN -- the glue now "
                                         f"equals CPython {c2[3]!r}; remove it from KNOWN_RED_GLUE_MSG")
                        elif got != (c2[0], c2[3]):
                            fails.append(f"code {code} ({cls}) {kind} direct glue `raise {rs}`: {got} != CPython "
                                         f"{(c2[0], c2[3])}")
            # PLANTED: the code itself, through the UNCHANGED emitted glue and the server
            try:
                obs = code_table_observe(b, kind, code, glue)
            except RuntimeError as e:
                fails.append(f"code {code} ({cls}) {kind}: {e}")
                continue
            bad = code_table_row_fails(L, kind, code, cls, obs, cpy, reachable)
            fails += bad
            executed[kind].add(code)
            if not bad:
                tag = "direct+planted" if reachable else "planted; UNREACHABLE from source in this kind (refused)"
                hosts = " ".join(f"{h}={n}" for h, (n, _) in obs.items())
                cmp_ = "== CPython" if all(n == cpy[0] for n, _ in obs.values()) else f"!= CPython {cpy[0]} (unreachable: the Lean pin binds)"
                print(f"OK       code-table {code:2d} {cls:18s} {kind:6s} {hosts} == Lean pin {cmp_}  [{tag}]")
    # coverage: the executed set IS the generated table (and the Lean literal's), per kind
    want = {c for c, _ in rows}
    fails += code_table_coverage(executed, want, set(L["server"]))
    # ---- paired RED controls -------------------------------------------------------------------------------
    cls10 = dict(rows).get(10)
    if cls10 != "AttributeError":
        fails.append(f"code-table controls vacuous: codegen row 10 is {cls10!r}")
        return fails
    cpy10 = cpython_raise(KIND_SRC["str"][0].format(r=cls10), KIND_SRC["str"][3])

    def drop_row(t: str) -> str:
        if t.count(STR_ROW_LINE) != 1:
            raise RuntimeError(f"control anchor: {t.count(STR_ROW_LINE)} emitted row-10 line(s) in the str glue, expected 1")
        return t.replace(STR_ROW_LINE, "")

    def add_row(t: str) -> str:
        anchor = "  8: 'Exception', 9: 'OverflowError',\n"
        if STR_ROW_LINE in t or t.count(anchor) != 1:
            raise RuntimeError("control anchor: the scalar glue already carries row 10, or its row-9 line moved")
        return t.replace(anchor, anchor + STR_ROW_LINE)

    srv_drop = {k: v for k, v in __import__("pythscribe.runtime.status", fromlist=["x"]).ERROR_NAMES.items() if k != 10}
    controls = [("codex-plant-no-str-row", "str", dict(glue_edit=drop_row), glue),
                ("scalar-glue-gains-row-10", "scalar", dict(glue_edit=add_row), glue),
                ("server-row-10-dropped", "str", dict(server_names=srv_drop), True)]
    for name, kind, kw, active in controls:
        if not active:
            print(f"NOTE     code-table control {name}: glue arm off, not run")
            continue
        try:
            obs = code_table_observe(b, kind, 10, glue and "glue_edit" in kw, **kw)
        except RuntimeError as e:
            fails.append(f"PAIRED CONTROL FAILED: code-table control {name}: {e} (vacuous)")
            continue
        if "server_names" in kw:
            obs = {"server": obs["server"]}
        else:
            obs = {"glue": obs["glue"]}
        bad = code_table_row_fails(L, kind, 10, cls10, obs, cpy10, reach.get((kind, 10), False))
        if not bad:
            fails.append(f"PAIRED CONTROL FAILED: code-table control {name} stayed GREEN ({obs})")
        else:
            print(f"RED-OK   code-table control {name:26s} -> {bad[0][:120]}")
    if glue and sorted(known_red_msg) != sorted(KNOWN_RED_GLUE_MSG):
        fails.append(f"code-table KNOWN-RED message pins not all observed: {sorted(known_red_msg)} vs {sorted(KNOWN_RED_GLUE_MSG)}")
    shrunk = {k: v - {10} for k, v in executed.items()}
    if not code_table_coverage(shrunk, want, set(L["server"])):
        fails.append("PAIRED CONTROL FAILED: code-table control table-row-dropped stayed GREEN (coverage check vacuous)")
    else:
        print(f"RED-OK   code-table control {'table-row-dropped':26s} -> {code_table_coverage(shrunk, want, set(L['server']))[0][:120]}")
    if not fails:
        print(f"OK       code-table leg: {len(rows)} codegen rows x {len(KIND_SRC)} kinds executed "
              f"({'glue + server' if glue else 'server'}); codes {sorted(want)}")
    return fails


def code_table_coverage(executed: dict, want: set, lean_codes: set) -> list[str]:
    bad = []
    if want != lean_codes:
        bad.append(f"code-table coverage: codegen codes {sorted(want)} != Lean server literal codes {sorted(lean_codes)}")
    for kind, got in executed.items():
        if got != want:
            bad.append(f"code-table coverage: {kind} kind executed codes {sorted(got)} != the generated table {sorted(want)}")
    if len(want) < 10:
        bad.append(f"code-table coverage: only {len(want)} codegen rows parsed (vacuous)")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", default=os.environ.get("PYTHSCRIBE_PYTHS", str(REPO / "target" / "release" / "pyths.exe")))
    ap.add_argument("--no-glue", action="store_true")
    ap.add_argument("--mutant", choices=["drop-check", "stale-pin"])
    ap.add_argument("--edge-sweep", action="store_true", dest="edge_sweep",
                    help="also run the generated edge sweep in the quick --no-glue leg (it always runs in a full run)")
    ap.add_argument("--tables-only", action="store_true", dest="tables_only",
                    help="only the table transliteration leg (Lean literals vs the shipped sources; no binary)")
    ap.add_argument("--code-table-only", action="store_true", dest="code_table_only",
                    help="only the table leg + the EXECUTED code-table leg (every code through the emitted glue + server)")
    a = ap.parse_args()
    # the table transliteration leg runs first, binary or not: it binds the Lean literals (code 10 included) to the
    # shipped sources, and its paired controls must go RED (lock revision 1)
    table_fails = table_leg() + gen_static_leg()
    if a.tables_only:
        if table_fails:
            print("FAIL:\n  " + "\n  ".join(table_fails))
            return 1
        print("TABLE LEG GREEN")
        return 0
    pyths = Path(a.pyths)
    if not pyths.is_file():  # S3: a missing binary is a clear verdict, not a FileNotFoundError traceback
        print(f"BINARY MISSING: {pyths} is not a file -- set PYTHSCRIBE_PYTHS=<path to pyths.exe> (or pass --pyths); "
              f"the shipping binding cannot run without the compiler under test", file=sys.stderr)
        print("EXC-PROPAGATION BINDING RED (binary missing)")
        return 2
    glue = not a.no_glue and shutil.which("node") is not None
    fails, refused, rows, known_red, now_fixed = list(table_fails), [], 0, [], []
    if a.mutant == "stale-pin":  # S1 control: a GREEN row carried as KNOWN-RED must FAIL (stale pin)
        KNOWN_RED_DIRECT["raise-KeyError"] = (("err", "Nonsense", [[1, 2, 3], [7, 7, 7]]), "stale-pin control")
        # ... and the code-table leg's glue MESSAGE pins: a row that equals CPython carried as KNOWN-RED must FAIL too
        KNOWN_RED_GLUE_MSG[("ValueError", "str", "m")] = "ValueError: stale-pin control"
    if not a.no_glue and not glue:  # the glue arm was asked for: a missing node is a FAIL, never a silent skip
        fails.append("node not found: the glue arm (and the code-table leg's str/scalar glue) cannot run -- pass --no-glue "
                     "to run the server arm alone")
    if a.code_table_only:
        with tempfile.TemporaryDirectory(prefix="excbind_ct_") as td:
            fails += code_table_leg(pyths, Path(td), glue)
        if fails:
            print("FAIL:\n  " + "\n  ".join(fails))
            return 1
        print("CODE-TABLE LEG GREEN")
        return 0
    with tempfile.TemporaryDirectory(prefix="excbind_") as td:
        work = Path(td)
        (work / "ct").mkdir()
        fails += code_table_leg(pyths, work / "ct", glue)
        (work / "gen").mkdir()
        fails += gen_exec_leg(pyths, work / "gen", glue)
        for wid, (src, pt, rt, args, exp) in W.items():
            stem = "k_" + wid.replace("-", "_")
            c4 = cpython(src, args)
            c = norm(c4)
            if c != norm(exp):
                fails.append(f"{wid}: CPython {c} != Lean-pinned {exp}")
            if wid in ESC_BASES and not all(b in c4[3] for b in ESC_BASES[wid]):
                fails.append(f"{wid}: CPython MRO {c4[3]} lacks {ESC_BASES[wid]} (S2 isinstance contract)")
            want = c if a.mutant != "drop-check" or wid != "515-issue" else ("ok", 0, [])
            if wid in OWN_CLASS:
                kernel, bad = own_class_leg(pyths, wid, src, work)
                fails += bad
                refused.append(wid)
            else:
                kernel = compile_ps(pyths, src, work, stem, "wasm")
            s = run_direct(kernel, pt, rt, args)
            rows += 1
            if s[0] == "refused":
                refused.append(wid)
                print(f"REFUSED  {wid:20s} f not WASM-admitted (runs on the exact CPython/JS path)")
            elif wid in KNOWN_RED_DIRECT:
                pin, issue = KNOWN_RED_DIRECT[wid]
                if norm(s) == norm(pin):
                    known_red.append(wid)
                    print(f"KNOWN-RED {wid:19s} direct {norm(s)} != CPython {want}  (pinned, {issue})")
                elif norm(s) == want:
                    now_fixed.append(wid)
                    print(f"NOW-FIXED {wid:19s} direct == CPython ({issue} landed: remove the pin -- phase-2 exit E1)")
                    fails.append(f"{wid}: STALE PIN (S1) -- direct == CPython {want} but the row is still pinned "
                                 f"KNOWN-RED ({issue}); remove it from KNOWN_RED_DIRECT in the same change")
                else:
                    fails.append(f"{wid}: direct {norm(s)} matches neither the {issue} pin nor CPython {want}")
            elif norm(s) != want:
                fails.append(f"{wid}: direct {norm(s)} != CPython {want}")
            elif wid in ESC_BASES and not all(b in s[3] for b in ESC_BASES[wid]):
                fails.append(f"{wid}: direct raised {s[1]} with MRO {s[3]} lacking {ESC_BASES[wid]} (S2 isinstance contract)")
            else:
                print(f"OK       {wid:20s} {'earlier kernel' if wid in OWN_CLASS else 'direct'} == CPython == Lean  {c}" + (f"  MRO ⊇ {ESC_BASES[wid]}" if wid in ESC_BASES else ""))
            if glue:
                gd = work / f"g_{stem}"
                gd.mkdir()
                cid = esc_identity(wid, src, args) if wid in ESC_BASES else None
                g4 = run_glue(compile_ps(pyths, src, gd, stem, "js+wasm"), args,
                              {"cls": cid["cls"], "mro": cid["mro"]} if cid else None)
                g = norm(g4)
                idf = esc_identity_fails(wid, g4[5].get("ident"), cid) if cid else []
                if g != want:
                    fails.append(f"{wid}: glue {g} != CPython {want}")
                elif wid in ESC_BASES and not all(b in g4[3] for b in ESC_BASES[wid]):
                    fails.append(f"{wid}: glue raised a {g4[3]} object, whose class chain lacks {ESC_BASES[wid]} (S2 isinstance contract)")
                elif idf:
                    fails += idf
                else:
                    print(f"OK       {wid:20s} glue   == CPython" + (
                        f"  identity: instanceof the program's {cid['cls']} and every MRO class, own prototype IS "
                        f"{cid['cls']}.prototype, prototype chain {(g4[5].get('ident') or {}).get('chain')} == MRO + "
                        f"Error, message {cid['str']!r} == str(e)" if cid else ""))
                if cid:  # the identity controls (review C): each planted object must FAIL the same check
                    for pk, po in (g4[5].get("plants") or {}).items():
                        pf = esc_identity_fails(wid, po, cid)
                        if not pf:
                            fails.append(f"PAIRED CONTROL FAILED: identity {pk} on {wid} stayed GREEN: {po}")
                        else:
                            print(f"RED-OK   identity {pk:10s} on {wid}: {pf[0]}"[:300])
                    if len(g4[5].get("plants") or {}) != 4:
                        fails.append(f"PAIRED CONTROL FAILED: {wid}: {len(g4[5].get('plants') or {})} of 4 identity plants observed")
        # RED control: settle fault drops the pre-raise mutation (Lean M14)
        src, pt, rt, args, exp = W["515-partial"]
        red = norm(run_direct(compile_ps(pyths, src, work, "red_wb", "wasm"), pt, rt, args, fault="raise_before_write_back"))
        if red == norm(exp) or red[2][1] != [7, 7, 7]:
            fails.append(f"PAIRED CONTROL FAILED: raise_before_write_back did not go red: {red}")
        else:
            print(f"RED-OK   raise_before_write_back on 515-partial -> {red} (CPython {norm(exp)})")
        # #585 RED control: the module's `exceptions` rows ignored by the server decode (the pre-#585 server, Lean
        # M16) -> esc-user reports a generic Exception again, and the row is no longer CPython's
        src, pt, rt, args, exp = W["esc-user"]
        red = run_direct(earlier_kernel("esc-user", src, work), pt, rt, args, fault="exc_table_ignored")
        if norm(red) == norm(exp) or red[1] != "Exception":
            fails.append(f"PAIRED CONTROL FAILED: exc_table_ignored did not turn esc-user red: {norm(red)}")
        else:
            print(f"RED-OK   exc_table_ignored on esc-user -> {norm(red)} (CPython {norm(exp)})")
        # TABLE-PERMUTATION controls (Lean M15 on the shipped path): swap codes 1/2 in each host table.
        vsrc, vpt, vrt, vargs, vexp = W["raise-ValueError"]
        from pythscribe.runtime import status as _st
        saved = dict(_st.ERROR_NAMES)
        if _st.ERROR_NAMES.get(1) != "ValueError" or _st.ERROR_NAMES.get(2) != "TypeError":
            fails.append(f"server table control vacuous: ERROR_NAMES 1/2 = {saved.get(1)}/{saved.get(2)}")
        try:
            _st.ERROR_NAMES[1], _st.ERROR_NAMES[2] = saved[2], saved[1]
            sv = norm(run_direct(compile_ps(pyths, vsrc, work, "perm_srv", "wasm"), vpt, vrt, vargs))
        finally:
            _st.ERROR_NAMES.clear()
            _st.ERROR_NAMES.update(saved)
        if sv[:2] != ("err", "TypeError"):
            fails.append(f"PAIRED CONTROL FAILED: server-table-swap did not go red: {sv}")
        else:
            print(f"RED-OK   server ERROR_NAMES 1<->2 swap on raise-ValueError -> {sv} (CPython {norm(vexp)})")
        if glue:
            pd = work / "perm_glue"
            pd.mkdir()
            js = compile_ps(pyths, vsrc, pd, "perm_glue", "js+wasm")
            lit, swapped = "1: 'ValueError', 2: 'TypeError'", "1: 'TypeError', 2: 'ValueError'"
            hits = 0
            for f in list(pd.glob("*.js")) + list(pd.glob("*.mjs")):
                txt = f.read_text(encoding="utf-8")
                if lit in txt:
                    hits += txt.count(lit)
                    f.write_text(txt.replace(lit, swapped), encoding="utf-8")
            if hits != 1:
                fails.append(f"glue table control vacuous: found {hits} __ERROR_NAMES literal(s) to swap")
            gv = norm(run_glue(js, vargs))
            if gv[:2] != ("err", "TypeError"):
                fails.append(f"PAIRED CONTROL FAILED: glue-table-swap did not go red: {gv}")
            else:
                print(f"RED-OK   glue __ERROR_NAMES 1<->2 swap on raise-ValueError -> {gv} (CPython {norm(vexp)})")
        isrc, ipt, irt, iargs, ipin = ORD_INT
        iwasm = compile_ps(pyths, isrc, work, "ord_int", "wasm")
        d = norm(run_direct(iwasm, ipt, irt, iargs))
        icp = norm(cpython(isrc, iargs))
        istate, ibad = ord_int_state(d, norm(ipin), icp)
        print(f"RATCHET  ord-int direct {d} vs CPython {icp}: {istate}")
        if ibad:
            fails.append(f"ord-int ratchet changed unexpectedly: {d} (pin {norm(ipin)})")
        # paired controls: the guard of `inv` patched (plant_c4: exactly one guard must match, else SystemExit)
        sys.path.append(str(Path(__file__).resolve().parent))
        from wasm_cluster_a_shipped_binding import plant_c4
        for mode, outcome in ORD_INT_PLANTS.items():
            pw = work / f"ord_int_plant_{mode.replace('-', '_')}.wasm"
            pw.write_bytes(plant_c4(iwasm.read_bytes(), "inv", mode))
            pd_ = norm(run_direct(pw, ipt, irt, iargs))
            pstate, pbad = ord_int_state(pd_, norm(ipin), icp)
            if pd_ != norm(outcome) or not pbad:
                fails.append(f"PAIRED CONTROL FAILED: ord-int plant {mode} -> {pd_} (want {norm(outcome)}), "
                             f"row state {pstate} (want CHANGED)")
            else:
                print(f"RED-OK   ord-int plant {mode} (inv's zero-divisor guard patched) -> {pd_}: {pstate}")
        # ratchet row: the JS-twin store order (pinned current outcome)
        if glue:
            tsrc, targs, tpin = TWIN
            td2 = work / "twin"
            td2.mkdir()
            t = norm(run_glue(compile_ps(pyths, tsrc, td2, "twin", "js+wasm"), targs))
            cp = norm(cpython(tsrc, targs))
            state = (("PINNED (== CPython)" if norm(tpin) == cp else "STILL-DIVERGENT (pinned)") if t == norm(tpin)
                     else ("NOW-FIXED (update the pin)" if t == cp else "CHANGED"))
            print(f"RATCHET  twin-ord-b1-index glue {t} vs CPython {cp}: {state}")
            if state == "CHANGED":
                fails.append(f"twin ratchet changed unexpectedly: {t}")
    # the GENERATED EDGE SWEEP (C4 round 3, Codex C4 r2 BLOCKER): every code-table class and a user subclass of each x
    # the argument catalogue x the access paths x the observables, through the glue, the server and `pyths run`, vs
    # CPython 3.14.7 (`py -3.14`); its own paired controls (`empty-msg-bare`, `observable-dropped`, `row-dropped`) run
    # in-run. Part of every FULL binding run (glue arm on: release.sh Phase 6, the nightly/merge full run), and of the
    # quick `--no-glue` leg only with `--edge-sweep` (Fable C4 r3 SHOULD-FIX: the sweep is a ratchet that moves only with
    # a compiler/runtime change, while the quick leg runs on every Lean-touching lean_gate.sh run).
    if glue or a.edge_sweep:
        sw = [sys.executable, str(Path(__file__).resolve().parent / "exc_propagation_edge_sweep.py"), "--pyths", str(pyths)]
        if not glue:
            sw.append("--no-glue")
        try:
            r = subprocess.run(sw, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
            out, rc = r.stdout, r.returncode
        except subprocess.TimeoutExpired:
            out, rc = "", 124
        for line in out.splitlines():
            if line.startswith(("SWEEP", "SURROGATE", "RED-OK", "CAUSE", "EDGE SWEEP", "PEAK-RAM", "FAIL", "  ")):
                print(("EDGE     " + line)[:320])
        if rc != 0:
            fails.append(f"edge sweep RED (exit {rc}); run verification/exc_propagation_edge_sweep.py for the rows")
        elif "EDGE SWEEP GREEN" not in out:  # a sweep that exits 0 without its verdict line did not run
            fails.append("edge sweep exited 0 without its `EDGE SWEEP GREEN` verdict")
    else:
        print("NOTE     edge sweep: OFF in the quick --no-glue leg (pass --edge-sweep; it runs in every full binding run)")
    print(f"\nrows={rows} refused={len(refused)} {refused} known-red(direct)={known_red} now-fixed={now_fixed} "
          f"glue={'on' if glue else 'off'} pyths={pyths}")
    if fails:
        print("FAIL:\n  " + "\n  ".join(fails))
        return 1
    print("BINDING GREEN" + (f" (except the pinned KNOWN-RED direct rows {known_red})" if known_red else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
