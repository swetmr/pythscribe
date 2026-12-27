"""A view onto WebAssembly linear memory must not outlive a memory growth: the JS hosts.

`WebAssembly.Memory.buffer` is detached whenever linear memory grows, so a typed-array view over it is valid only
until the next call into the module that may allocate. A store through a view of a detached buffer is dropped
silently (a `DataView` throws). Reading a caller's list can run caller code (an accessor element, a Proxy trap, a
getter behind a hole), and caller code can call back into the same instance and grow its memory. Each shim
(`list_buffer.mjs`: the pip node lane, the Streamlit component, the Gradio frontend, and the built Gradio chunk)
therefore walks a caller's list into a JS-owned staged array and copies it in through `__pyToLinear`, the one place a
list's element view over linear memory is created; a genuine TypedArray is written directly (reading it runs no
caller code).

The generated differential: kernel kind (`list[float]` / `list[int]` / `list[bool]` element sum, an element pick that
carries a NaN payload, an in-place out-parameter, an out-parameter plus a `str` result, a 1-D and a 2-D `Array`) x
list length across the 64 KiB page x the list's carrier (plain Array, BigInt elements, an accessor, a Proxy, a getter
behind a hole, a Proxy of a TypedArray, a TypedArray and a subclass of one) x where caller code runs (none, the first /
a middle / the last element, in the marshal or the write-back) x how much the caller code allocates (nothing, a small
re-entrant call, a re-entrant call that grows memory) x host. Every row runs on a fresh instance. The oracle is
CPython 3.14.7 running the same kernel source over the same values. A shim row must equal CPython exactly (value,
the read-back list, the re-entrant call's own value) and read each element once; a growth row must prove it grew.
The npm glue (a `DataView` marshaller) must never be wrong; its growth rows are LOUD, the reported arm.

A caller's argument (or 2-D row) that is itself a view of the kernel's own memory is refused by key
(`arg-aliases-linear-memory`) before anything is allocated (`test_e29d6_alias.py`); this generator's arguments live on
the JS heap.

Paired controls: the same shim with a cached view restored at each changed site goes RED (`MUTANTS`); the
single-authority whitelist goes RED when a view over linear memory is added anywhere in the shim.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

import _e29d6_judge as JD

import pytest

from conftest import gate, gate_node

ROOT = Path(__file__).resolve().parents[2]
SHIMS = {
    "ffi": ROOT / "pythscribe" / "ffi" / "list_buffer.mjs",
    "streamlit": ROOT / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
    "gradio-frontend": ROOT / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
}
OBSERVER = ROOT / "tests" / "sweep_judge" / "v8_observe.mjs"
CHUNK_DIR = ROOT / "pythscribe" / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component"

KERNELS = '''from pythscribe import wasm, Array, float64


@wasm
def fsum(xs: list[float]) -> float:
    s = 0.0
    for x in xs:
        s += x
    return s


@wasm
def pick(xs: list[float], i: int) -> float:
    return xs[i]


@wasm
def isum(xs: list[int]) -> int:
    s = 0
    for x in xs:
        s += x
    return s


@wasm
def bcount(xs: list[bool]) -> int:
    s = 0
    for x in xs:
        if x:
            s += 1
    return s


@wasm
def scale(xs: list[float], k: float) -> None:
    for i in range(len(xs)):
        xs[i] = xs[i] * k


@wasm
def mut_s(xs: list[float], n: int) -> str:
    xs[0] = 2.0
    xs[len(xs) - 1] = 3.0
    return "ab" * n


@wasm
def fsl(xs: list[float], s: str) -> float:
    return xs[len(xs) - 1] + len(s)


@wasm
def twol(xs: list[float], ys: list[float]) -> float:
    return xs[0] + ys[0]


@wasm
def slen(s: str) -> int:
    return len(s)


@wasm
def neg(x: float) -> float:
    return -x


@wasm
def ispos(x: float) -> bool:
    return x > 0.0


@wasm
def bnot(xs: list[float], b: bool) -> bool:
    return not b


@wasm
def tot1(a: Array[float64]) -> float:
    s = 0.0
    for i in range(len(a)):
        s = s + a[i]
    return s


@wasm
def tot2(a: Array[float64, 2]) -> float:
    s = 0.0
    for i in range(len(a)):
        for j in range(a.shape[1]):
            s = s + a[i, j]
    return s


@wasm
def ascale(a: Array[float64]) -> None:
    for i in range(len(a)):
        a[i] = a[i] * 2.0


@wasm
def ascale2(a: Array[float64, 2]) -> None:
    for i in range(len(a)):
        for j in range(a.shape[1]):
            a[i, j] = a[i, j] * 2.0


@wasm
def iinc(xs: list[int]) -> None:
    for i in range(len(xs)):
        xs[i] = xs[i] + 1


@wasm
def bflip(xs: list[bool]) -> None:
    for i in range(len(xs)):
        xs[i] = not xs[i]


@wasm
def mraise(xs: list[float], k: int) -> None:
    xs[0] = 7.0
    if k > 0:
        raise ValueError("boom")
'''

# ------------------------------------------------------------------------------------------- the site table
# Every place a view / pointer / offset into linear memory, or a value derived from the instance, is held across a step
# that may invalidate it (plans/RCA_e29d.md sections 1 and R2), with its disposition after round 2. The evidence line's
# counts are computed from these tables. Dispositions: copy (the data crosses through JS-owned storage), re-derived (the
# view is made after the last step that may invalidate it and used at once), intrinsic (read or written through a
# TypedArray intrinsic captured at load: no caller hook), already safe (nothing is held), reported (an open arm, with
# its backlog id and its pinned rows; not closed here), refused (refused by key before anything is allocated:
# `arg-aliases-linear-memory`).
SITES = {
    "S1 shim list[float] plain/Proxy element walk": "copy",
    "S2 shim list[float] Proxy-of-Float64Array set": "copy",
    "S3 shim list[int] plain element walk": "copy",
    "S4 shim list[int] Proxy-of-Int32Array/BigInt64Array": "copy",
    "S5 shim list[bool] element walk": "copy",
    "S6 shim list header DataView": "re-derived",
    "S7 shim arrayToWasm 2-D rows (each row copied into the stage at its read; round 1 cached the reference)": "copy",
    "S8 shim arrayToWasm 1-D write + header": "re-derived",
    "S9 shim arrayWriteBack (round 1 wrongly 'safe': the caller's set received the view)": "intrinsic",
    "S10 shim writeBack outs copies": "copy",
    "S11 shim writeBack header check": "re-derived",
    "S12 shim str result record after writeBack": "already safe",
    "S13 shim __pyStrToRecord": "re-derived",
    "S14 shim readListReturn / __check_err": "re-derived",
    "S15 shim heapBytes": "already safe",
    "S16 shim ABI custom section (not linear memory)": "already safe",
    "S17 shim views reaching caller code (round 1 wrongly 'none': S9; now none reach a caller object)": "intrinsic",
    "S18 shim list source that views this instance's memory (aliased / detached by the call's allocation)": "refused",
    "S19 shim 1-D Array / 2-D row source that views this instance's memory": "refused",
    "S20 shim genuine TypedArray lengths (an own length accessor ran and could misstate it)": "intrinsic",
    "S21 shim status record across a re-entrant write-back setter (SILENT-ish: the raise reads as code 0), B-e29d2-3": "reported",
    "G1 glue __list_to_wasm view across element reads (loud), B-e29d-1": "reported",
    "G2 glue __list_write_back view across setters (loud), B-e29d-1": "reported",
    "G3 glue __array_to_wasm 2-D (loud), B-e29d-1": "reported",
    "G4 glue str codec / __list_from_wasm / shadow": "already safe",
    "G5 glue __array_write_back hands the view to the caller's set, B-e29d2-1": "reported",
    "G6 glue sources viewing the instance's memory, B-e29d2-2": "reported",
    "G7 glue status record across a re-entrant write-back setter (SILENT: the raise is lost), B-e29d2-3": "reported",
    "I1 realm intrinsics replaced after load receive views (DataView / codec / slice), B-e29d2-4": "reported",
    "P1 pip call marshal writes": "already safe",
    "P2 pip write_back reads": "already safe",
    "P3 pip _read_str_result": "already safe",
    "P4 pip call_batch write / OutRecord / result reads": "already safe",
    "P5 pip status err_msg": "already safe",
    "P6 pip run_batch across chunks": "already safe",
    "P7 pip layout readers over copies": "already safe",
    "P8 pip _cdata producer views (not linear memory)": "already safe",
}

# Every point where caller code runs inside the shim's `call` (it can re-enter the instance and grow its memory), and
# what is held across it after round 2 (plans/RCA_e29d.md R2.5).
REENTRANT = {
    "R1 snapshotArgs argument getters": "already safe",
    "R2 effectiveReadBack / opts getters": "already safe",
    "R3 __gAliased reads of caller views": "already safe",
    "R4 step 1 length traps (offsets held)": "already safe",
    "R5 step 2 element walks (the stage)": "copy",
    "R6 step 2b row getters / arrRowOk reads (each row copied at its read)": "copy",
    "R7 write-back setters / row getters (each view re-derived after the hook)": "re-derived",
    "R7s write-back setters vs the status record (one reader, settleCall; B-e29d2-3)": "reported",
    "R8 str / list return decode (no caller code)": "already safe",
}

# Every operation that hands something to code the shim does not own (plans/RCA_e29d.md R2.6).
CALLER = {
    "C1 arrayWriteBack 1-D set": "intrinsic",
    "C2 arrayWriteBack 2-D row set": "intrinsic",
    "C3 writeListInPlace set / setters (receive a copy)": "copy",
    "C4 outs returned (copies or the caller's own array)": "copy",
    "C5 str / list return value (a JS string / a fresh Array)": "copy",
    "C6 getters / traps / constructor reads (receive nothing of ours)": "already safe",
    "C-I realm intrinsics replaced after load, B-e29d2-4": "reported",
}
DISPOSITIONS = {"copy", "re-derived", "intrinsic", "already safe", "reported", "refused"}

# ------------------------------------------------------------------------------------------- the value catalogue
F_CAT = ["0000000000000000", "8000000000000000", "3ff0000000000000", "bff0000000000000", "3fe0000000000000",
         "bfe0000000000000", "3ff8000000000000", "4340000000000000", "7e37e43c8800759c", "0000000000000001",
         "7ff0000000000000", "fff80000deadbeef"]  # 0, -0, 1, -1, .5, -.5, 1.5, 2**53, 1e300, 5e-324, inf, -nan(payload)
F_SUM_CAT = F_CAT[:-2]  # a sum over inf / NaN is IEEE in both, but keep the sums informative
I_CAT = [0, 1, -1, 3, 2 ** 31 - 1, -(2 ** 31), 2 ** 40, -(2 ** 40)]
I32_CAT = [0, 1, -1, 3, 2 ** 31 - 1, -(2 ** 31), 12345]
B_CAT = [1, 0, 1, 1, 0]

F_LENS = [1, 64, 8191, 8192, 8193]  # 8-byte elements: the element block crosses the 64 KiB page at 8191
B_LENS = [1, 64, 16383, 16384, 16385]  # 4-byte elements
BIG = 1 << 17  # a re-entrant list of 1 MiB of 8-byte elements: grows a fresh instance's memory
SMALL = 4

KINDS = {  # fn -> (element kind, param types, return type, read-back, extra args, lengths)
    "fsum": ("float", ["list[float]"], "float", [], [], F_LENS + [(1 << 20) + 1]),  # + a list past the scratch cap
    "pick": ("float", ["list[float]", "int"], "float", [], None, F_LENS),
    "isum": ("int", ["list[int]"], "int", [], [], F_LENS),
    "bcount": ("bool", ["list[bool]"], "int", [], [], B_LENS),
    "scale": ("float", ["list[float]", "float"], "None", [0], [-1.5], F_LENS),
    "mut_s": ("float", ["list[float]", "int"], "str", [0], [3], F_LENS),
    "fsl": ("float", ["list[float]", "str"], "float", [], ["é漢\U0001f600x"], F_LENS),
}
CARRIERS = {
    "float": ["plain", "accessor", "proxy", "protoHole", "proxyTyped", "typed", "typedSub"],
    "int": ["plain", "bigint", "accessor", "proxy", "protoHole", "proxyTyped", "typed", "typedSub", "typed64"],
    "bool": ["plain", "accessor", "proxy", "protoHole"],
}
HOOKED = {"accessor", "proxy", "protoHole", "proxyTyped"}


def _f(h: str) -> float:
    return struct.unpack(">d", bytes.fromhex(h))[0]


def _bits(x: float) -> str:
    return struct.pack(">d", x).hex()


def _cat(fn: str, kind: str, carrier: str) -> list:
    if kind == "float":
        return F_CAT if fn == "pick" else F_SUM_CAT
    if kind == "int":
        return I32_CAT if carrier in ("typed", "typedSub", "proxyTyped") else I_CAT
    return B_CAT


def _vals(fn: str, kind: str, carrier: str, n: int, seed: int) -> list:
    """Element k of a row is `cat[(k * 7 + seed) % len(cat)]`; the plan carries (cat, seed), the runner expands it
    by the same rule (a long list never crosses as text)."""
    cat = _cat(fn, kind, carrier)
    return [cat[(k * 7 + seed) % len(cat)] for k in range(n)]


def plan_rows(lens_of=None, hosts_subset: bool = False) -> list[dict]:
    """The generated rows (each a JSON-able dict). `hosts_subset` trims the lengths for the glue (one module instance
    per row stays alive in Node's module map)."""
    rows = []
    for fn, (kind, types, rt, rb, extra, lens) in KINDS.items():
        if hosts_subset:
            lens = [lens[0], lens[1], lens[4]]
        for n in lens:
            for carrier in CARRIERS[kind]:
                hooks = carrier in HOOKED
                combos = [(-1, -1, "get", 0)]
                if hooks:
                    for pos in sorted({0, n // 2, n - 1}):
                        for reN in (SMALL, BIG):
                            combos.append((pos, -1, "get", reN))
                            if rb:
                                combos.append((pos, -1, "set", reN))
                    if n >= 2:  # two re-entrant calls inside one walk: the first and the last element
                        for reN in (SMALL, BIG):
                            combos.append((0, n - 1, "get", reN))
                for pos, pos2, phase, reN in combos:
                    seed = len(rows)
                    vals = _vals(fn, kind, carrier, n, seed)
                    ex = list(extra) if extra is not None else [n // 3]  # pick: an index inside the list
                    re_val = {"float": "3ff8000000000000", "int": "3", "bool": 1}[kind]
                    wire = [str(v) for v in vals] if kind == "int" else vals  # floats are hex bits already
                    rows.append({"id": len(rows), "fn": fn, "kind": kind, "types": types, "rt": rt, "readBack": rb,
                                 "extra": ex, "reExtra": [0] if fn == "pick" else ex, "n": n, "carrier": carrier, "pos": pos, "pos2": pos2, "phase": phase, "reN": reN,
                                 "reVal": re_val, "vals": wire,
                                 "gen": {"cat": [str(c) for c in _cat(fn, kind, carrier)] if kind == "int"
                                         else _cat(fn, kind, carrier), "seed": seed}})
    # Array[float64] (genuine buffers only) and Array[float64, 2] (an accessor row at the first / middle / last row)
    for nrows, ncols in ((1, 1), (3, 2), (2, 4097), (8193, 1)):
        n = nrows * ncols
        vals = _vals("fsum", "float", "plain", n, nrows)
        rows.append({"id": len(rows), "fn": "tot1", "kind": "float", "types": ["Array[float64]"], "rt": "float",
                     "readBack": [], "extra": [], "reExtra": [], "n": n, "carrier": "typed", "pos": -1, "phase": "get", "reN": 0,
                     "reVal": "3ff8000000000000", "vals": vals, "gen": {"cat": F_SUM_CAT, "seed": nrows}})
        for pos in sorted({-1, 0, nrows // 2, nrows - 1}):
            for reN in ((0,) if pos < 0 else (SMALL, BIG)):
                rows.append({"id": len(rows), "fn": "tot2", "kind": "float", "types": ["Array[float64, 2]"],
                             "rt": "float", "readBack": [], "extra": [], "reExtra": [], "n": n, "nrows": nrows, "ncols": ncols,
                             "carrier": "rows", "pos": pos, "phase": "get", "reN": reN,
                             "reVal": "3ff8000000000000", "vals": vals, "gen": {"cat": F_SUM_CAT, "seed": nrows}})
    return rows


# ------------------------------------------------------------------------------------------- the CPython oracle
def _oracle_ns() -> dict:
    ns: dict = {}
    # the compiler reads `Array[...]` as an annotation; on CPython the decorator is the identity and the annotation a stub
    src = KERNELS.replace("from pythscribe import wasm, Array, float64",
                          "class Array:\n    __class_getitem__ = classmethod(lambda c, k: c)\n\n\nfloat64 = float\n\n\n"
                          "def wasm(f):\n    return f")
    exec(compile(src, "<e29d kernels>", "exec"), ns)  # noqa: S102 -- the test's own kernel source, on CPython
    return ns


def _py_list(row: dict) -> list:
    k = row["kind"]
    if k == "float":
        return [_f(h) for h in row["vals"]]
    if k == "int":
        return [int(v) for v in row["vals"]]
    return [bool(v) for v in row["vals"]]


def _enc(rt: str, v) -> str:
    if rt == "float":
        return _bits(v)
    if rt == "int":
        return str(int(v))
    if rt == "str":
        units = struct.unpack(f"<{len(v.encode('utf-16-le')) // 2}H", v.encode("utf-16-le"))
        return ",".join(str(u) for u in units)
    return "None"


def _enc_list(kind: str, xs: list) -> list:
    if kind == "float":
        return [_bits(x) for x in xs]
    if kind == "int":
        return [str(x) for x in xs]
    return [1 if x else 0 for x in xs]


def expected(ns: dict, row: dict) -> dict:
    """CPython's value (a Python object, judged against the JS side's raw record by its declared type) and, for a
    read-back list, the list it holds after the call."""
    fn = ns[row["fn"]]
    if row["fn"] in ("tot1", "tot2"):
        import numpy as np
        xs = np.array([_f(h) for h in row["vals"]], dtype=np.float64)
        if row["fn"] == "tot2":
            xs = xs.reshape(row["nrows"], row["ncols"])
        return {"value": float(fn(xs)), "rt": "float"}
    xs = _py_list(row)
    v = fn(xs, *row["extra"])
    out = {"value": v, "rt": row["rt"]}
    if row["readBack"]:
        out["list"] = xs
    return out


def expected_inner(ns: dict, row: dict):
    if row["reN"] == 0:
        return None
    if row["fn"] == "tot2":
        return ("float", 0.0)
    k, w = row["kind"], row["reVal"]
    elem = _f(w) if k == "float" else int(w) if k == "int" else bool(w)
    xs = [elem] * row["reN"]
    return (row["rt"], ns[row["fn"]](xs, *row["reExtra"]))


def elem_ok(kind: str, v, raw: dict) -> bool:
    """One element of a caller's list after the write-back, against CPython's: exactly its value, in the element type
    the caller's carrier holds (a plain Array: a Number / BigInt / boolean; a TypedArray: its Number or BigInt)."""
    if kind == "float":
        return JD.matches_declared("float", v, raw)
    if kind == "int":
        return (raw.get("js") == "number" and abs(v) <= 2 ** 53 - 1 and raw.get("bits") == JD._bits(float(v))) or \
            (raw.get("js") == "bigint" and raw.get("digits") == str(v))
    return (raw.get("js") == "boolean" and raw.get("v") is v) or \
        (raw.get("js") == "number" and raw.get("bits") == JD._bits(1.0 if v else 0.0))


# ------------------------------------------------------------------------------------------- the hosts
def chunk_path() -> Path:
    found = sorted(CHUNK_DIR.glob("list_buffer-*.js"))
    assert len(found) == 1, found
    return found[0]


def export_names(path: Path) -> dict:
    src = path.read_text(encoding="utf-8")
    m = re.search(r"export\s*\{([^}]*)\}\s*;?\s*$", src)
    if m is None:
        return {"call": "call", "instantiate": "instantiate"}
    pairs = dict(re.findall(r"([\w$]+)\s+as\s+([\w$]+)", m.group(1)))
    return {n: pairs[n] for n in ("call", "instantiate")}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    node = gate_node()
    from pythscribe.build import build_module
    d = tmp_path_factory.mktemp("e29d")
    src = d / "kernels.py"
    src.write_text(KERNELS, encoding="utf-8")
    try:
        build_module(src, force=True, quiet=True)
    except Exception as e:  # noqa: BLE001 -- the compiler is a precondition of this gate
        gate(False, f"the @wasm build is required: {e}")
    return node, d


def run_host(node: str, d: Path, host: str, module: Path, rows: list[dict], tag: str, env=None,
             branch: list | None = None, with_branch: bool = False):
    plan = d / f"plan_{tag}.json"
    out = d / f"out_{tag}.json"
    wire = [{k: v for k, v in r.items() if k != "vals"} for r in rows]  # the runner expands `gen`
    plan.write_text(json.dumps({"art": str(d / "__pythscribe__"), "rows": wire, "branch": branch or []}),
                    encoding="utf-8")
    names = json.dumps(export_names(module)) if host == "shim" else "{}"
    runner = d / "e29d_growth_runner.mjs"
    if not runner.exists() or runner.read_text(encoding="utf-8") != RUNNER_JS:
        runner.write_text(RUNNER_JS, encoding="utf-8")
    p = subprocess.run([node, "--max-old-space-size=3072", str(runner), host, str(module), names, str(plan), str(out),
                        str(OBSERVER)],
                       capture_output=True, text=True, timeout=1800, env=env)
    assert p.returncode == 0, p.stderr[-3000:]
    doc = json.loads(out.read_text(encoding="utf-8"))
    return (doc["rows"], doc["branch"]) if with_branch else doc["rows"]


# The node executor of the plan (written next to the build at run time, like the other shim gates' runners).
RUNNER_JS = r'''// The forced-growth differential's JS executor (tests/pythscribe/test_e29d_growth.py builds the plan and judges).
//
// One row = one call of one kernel through one host, with the list argument carried by one carrier, and caller code
// (a getter in the marshal phase, a setter in the write-back phase) at one position that calls back into the SAME
// instance; a "big" re-entry passes a list large enough to grow linear memory. Every row runs on a fresh instance, so
// a big re-entry always grows it. The row records what the caller sees (the value, the read-back list, the error) and
// the facts the judge needs to prove the row exercised what it claims (did memory grow, how many times did the
// position's hook run). Values cross as exact text (f64 bits as hex, ints as decimal), never through a serializer.
//
//   node e29d_growth_runner.mjs <host> <module path> <names json> <plan json> <out path>
// host: "shim" (a list_buffer.mjs copy or the built chunk; <names> maps call/instantiate to its export names) or
// "glue" (<module path> is the build's __pythscribe__ directory; each row imports <fn>.glue.js fresh).
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [, , host, modPath, namesJson, planPath, outPath, observerPath] = process.argv;
const OB = await import(pathToFileURL(observerPath).href);
const P = JSON.parse(readFileSync(planPath, "utf8"));
P.rows = P.rows || [];
const f64 = new Float64Array(1), u64 = new BigUint64Array(f64.buffer);
const num = (h) => { u64[0] = BigInt("0x" + h); return f64[0]; };
const bits = (x) => { f64[0] = x; return u64[0].toString(16).padStart(16, "0"); };
const codeUnits = (s) => { const o = []; for (let i = 0; i < s.length; i++) o.push(s.charCodeAt(i)); return o.join(","); };

let ffi = null;
if (host === "shim") {
  const ns = await import(pathToFileURL(modPath).href);
  const N = JSON.parse(namesJson);
  ffi = { call: ns[N.call], instantiate: ns[N.instantiate] };
}
const wasmBytes = new Map();
const bytesOf = (fn) => { if (!wasmBytes.has(fn)) wasmBytes.set(fn, readFileSync(`${P.art}/${fn}/${fn}.wasm`)); return wasmBytes.get(fn); };
let glueSeq = 0;

// one element of kind `t` from its wire text
function elem(t, w, carrier) {
  if (t === "float") return num(w);
  if (t === "int") return carrier === "bigint" ? BigInt(w) : Number(w);
  return w === 1;
}
const TYPED = { float: Float64Array, int: Int32Array };

// the carrier: the caller's list object, with caller code at `pos` (getter on read, setter on write)
function makeList(row, vals, hook) {
  const t = row.kind, c = row.carrier;
  if (c === "typed64") return BigInt64Array.from(vals, (v) => BigInt(v));
  if (c === "typed" || c === "typedSub") {
    const C = TYPED[t];
    const S = c === "typedSub" ? class extends C {} : C;
    const a = new S(vals.length);
    for (let k = 0; k < vals.length; k++) a[k] = vals[k];
    return a;
  }
  const base = vals.slice();
  if (c === "plain" || c === "bigint") return base;
  // the hooked positions: `pos`, and `pos2` when the row has caller code at two elements (two re-entrant calls
  // inside one walk)
  const P = row.pos < 0 ? [] : row.pos2 >= 0 ? [row.pos, row.pos2] : [row.pos];
  if (c === "accessor") {
    for (const q of P) {
      let store = base[q];
      Object.defineProperty(base, q, {
        get() { hook("get"); return store; }, set(v) { hook("set"); store = v; }, enumerable: true, configurable: true,
      });
    }
    return base;
  }
  if (c === "protoHole") {
    const stores = new Map();
    const proto = Object.create(Array.prototype);
    for (const q of P) {
      stores.set(q, base[q]);
      delete base[q];
      Object.defineProperty(proto, q, { get() { hook("get"); return stores.get(q); }, set(v) { hook("set"); stores.set(q, v); } });
    }
    if (P.length) { Object.setPrototypeOf(base, proto); base.__stores = stores; }
    return base;
  }
  if (c === "proxy" || c === "proxyTyped") {
    const target = c === "proxy" ? base : (() => { const a = new TYPED[t](vals.length); for (let k = 0; k < vals.length; k++) a[k] = vals[k]; return a; })();
    const keys = new Set(P.map(String));
    return new Proxy(target, {
      get(o, k) { if (keys.has(k)) hook("get"); const v = o[k]; return typeof v === "function" ? v.bind(o) : v; },
      set(o, k, v) { if (keys.has(k)) hook("set"); o[k] = v; return true; },
    });
  }
  throw new Error("unknown carrier " + c);
}

// a 2-D Array[float64, 2] argument: an Array of Float64Array rows, row `pos` behind an accessor
function makeRows(row, vals) {
  const rows = [];
  for (let r = 0; r < row.nrows; r++) rows.push(new Float64Array(vals.slice(r * row.ncols, (r + 1) * row.ncols)));
  return rows;
}

// the caller's list after the call, element by element, as the raw records of what it holds
function readList(t, a, n) {
  const o = [];
  for (let k = 0; k < n; k++) o.push(OB.observe(a[k]));
  return o;
}

function encodeValue(rt, v) {
  // the npm glue returns a float as the runtime's own float box (`__pyfloat__`), whose value is its Number
  if (rt === "float" && v !== null && typeof v === "object" && v.__pyfloat__ === true) return "box:" + bits(v.valueOf());
  if (rt === "float") return typeof v === "number" ? bits(v) : "nonnumber:" + typeof v;
  if (rt === "int") return typeof v === "number" || typeof v === "bigint" ? String(v) : "nonint:" + typeof v;
  if (rt === "str") return typeof v === "string" ? codeUnits(v) : "nonstr:" + typeof v;
  return v === undefined || v === null ? "None" : "nonnone:" + typeof v;
}

const out = [];
for (const row of P.rows) {
  const rec = { id: row.id };
  let kernel = null, glue = null, mem;
  if (host === "shim") {
    kernel = await ffi.instantiate(bytesOf(row.fn));
    mem = () => kernel.exports.memory.buffer.byteLength;
  } else {
    glue = await import(pathToFileURL(`${P.art}/${row.fn}/${row.fn}.glue.js`).href + `?row=${glueSeq++}`);
    mem = null; // the glue hides its instance: growth is proven on the shim rows and by the re-entry's own size
  }
  const cat = row.gen.cat, seed = row.gen.seed;
  const vals = new Array(row.n);
  for (let k = 0; k < row.n; k++) vals[k] = elem(row.kind, cat[(k * 7 + seed) % cat.length], row.carrier);
  // the re-entrant call: the same kernel on a list of `reN` copies of the row's re-entry element
  let fired = 0, getCount = 0, setCount = 0, inner = null, done = false;
  const reenter = () => {
    const ivals = new Array(row.reN).fill(elem(row.kind, row.reVal, row.carrier === "bigint" ? "bigint" : "plain"));
    const iargs = row.fn === "tot2" ? [[new Float64Array(row.reN)]] : [ivals, ...row.reExtra];
    try {
      const v = host === "shim"
        ? ffi.call(kernel, row.fn, row.types, iargs, { returnType: row.rt, readBack: row.readBack }).value
        : glue[row.fn](...iargs);
      inner = OB.observe(v);
    } catch (e) { inner = OB.observeError(e); }
  };
  const hook = (phase) => {
    if (done) return; // the judge's own read of the list after the call is not the boundary's
    if (phase === "get") getCount++; else setCount++;
    if (phase === row.phase && row.reN > 0 && fired < (row.pos2 >= 0 ? 2 : 1)) { fired++; reenter(); }
  };
  let arg0;
  if (row.fn === "tot2") {
    const rows = makeRows(row, vals);
    arg0 = rows.slice();
    if (row.pos >= 0) {
      const r0 = rows[row.pos];
      Object.defineProperty(arg0, row.pos, { get() { hook("get"); return r0; }, enumerable: true, configurable: true });
    }
  } else if (row.fn === "tot1") {
    arg0 = new Float64Array(vals);
  } else {
    arg0 = makeList(row, vals, hook);
  }
  const args = [arg0, ...row.extra];
  const before = mem ? mem() : 0;
  try {
    const v = host === "shim"
      ? ffi.call(kernel, row.fn, row.types, args, { returnType: row.rt, readBack: row.readBack }).value
      : glue[row.fn](...args);
    done = true;
    rec.raw = OB.observe(v);
    if (row.readBack.length) rec.listRaw = readList(row.kind, row.carrier === "protoHole" && arg0.__stores ? new Proxy(arg0, { get(o, k) { const q = Number(k); return o.__stores.has(q) ? o.__stores.get(q) : o[k]; } }) : arg0, vals.length);
  } catch (e) {
    rec.raw = OB.observeError(e);
  }
  done = true;
  rec.grew = mem ? mem() > before : null;
  rec.fired = fired;
  rec.gets = getCount;
  rec.sets = setCount;
  rec.inner = inner;
  out.push(rec);
}
// ---- the branch axis: one row per branch of the changed functions that the value rows above do not take (a refusal,
// a module that lacks an export, a lane the compiler does not emit); each row names its branch, the judge its outcome
const branchOut = [];
if (host === "shim") {
  const ns = await import(pathToFileURL(modPath).href);
  const fresh = async (fn) => ffi.instantiate(bytesOf(fn));
  // a kernel whose exports are the module's, with `over` replacing or hiding (undefined) named exports
  // (a plain copy: the instance's exports object is frozen, so a Proxy may not substitute its properties)
  const withExports = (k, over) => ({ ...k, exports: { ...k.exports, ...over } });
  const B = {
    "arr1-nonbuffer": async () => ffi.call(await fresh("tot1"), "tot1", ["Array[float64]"], [[1, 2]], { returnType: "float" }),
    "arr1-wrongdtype": async () => ffi.call(await fresh("tot1"), "tot1", ["Array[float64]"], [new Int32Array(2)], { returnType: "float" }),
    "arr2-nonarray": async () => ffi.call(await fresh("tot2"), "tot2", ["Array[float64, 2]"], [new Float64Array(2)], { returnType: "float" }),
    "arr2-badrow": async () => ffi.call(await fresh("tot2"), "tot2", ["Array[float64, 2]"], [[new Float64Array(2), new Int32Array(2)]], { returnType: "float" }),
    "arr2-ragged": async () => ffi.call(await fresh("tot2"), "tot2", ["Array[float64, 2]"], [[new Float64Array(2), new Float64Array(3)]], { returnType: "float" }),
    "unaligned": async () => { const k = await fresh("fsum"); return ffi.call(withExports(k, { __alloc: (n) => k.exports.__alloc(n + 8) + 4 }), "fsum", ["list[float]"], [[1.5]], { returnType: "float" }); },
    "len-changed-cross": async () => { const ys = [2.5]; const xs = [0]; Object.defineProperty(xs, 0, { get() { ys.push(9); return 1.5; }, enumerable: true }); return ffi.call(await fresh("twol"), "twol", ["list[float]", "list[float]"], [xs, ys], { returnType: "float" }); },
    "len-changed-f64": async () => { const xs = [1.5, 0]; Object.defineProperty(xs, 1, { get() { xs.push(1); return 2.5; }, enumerable: true }); return ffi.call(await fresh("fsum"), "fsum", ["list[float]"], [xs], { returnType: "float" }); },
    "len-changed-int": async () => { const xs = [1, 0]; Object.defineProperty(xs, 1, { get() { xs.push(1); return 2; }, enumerable: true }); return ffi.call(await fresh("isum"), "isum", ["list[int]"], [xs], { returnType: "int" }); },
    "len-changed-bool": async () => { const xs = [true, false]; Object.defineProperty(xs, 1, { get() { xs.push(true); return false; }, enumerable: true }); return ffi.call(await fresh("bcount"), "bcount", ["list[bool]"], [xs], { returnType: "int" }); },
    "bad-f64-elem": async () => ffi.call(await fresh("fsum"), "fsum", ["list[float]"], [[1.5, "x"]], { returnType: "float" }),
    "bad-int-elem": async () => ffi.call(await fresh("isum"), "isum", ["list[int]"], [[1, true]], { returnType: "int" }),
    "bad-bool-elem": async () => ffi.call(await fresh("bcount"), "bcount", ["list[bool]"], [[true, 1]], { returnType: "int" }),
    "no-fn": async () => ffi.call(await fresh("fsum"), "nope", ["list[float]"], [[1.5]], { returnType: "float" }),
    "bad-param-type": async () => ffi.call(await fresh("fsum"), "fsum", ["list[str]"], [["a"]], { returnType: "float" }),
    "readback-scalar": async () => ffi.call(await fresh("pick"), "pick", ["list[float]", "int"], [[1.5], 0], { returnType: "float", readBack: [1] }),
    "rt-omitted": async () => ffi.call(await fresh("isum"), "isum", ["list[int]"], [[1, 2, 3]]),
    "rt-bad": async () => ffi.call(await fresh("isum"), "isum", ["list[int]"], [[1]], { returnType: "complex" }),
    "frozen-rowsnull": async () => ffi.call({ ...(await fresh("fsum")), rows: null }, "fsum", ["list[float]"], [[1.5, 2.25]], { returnType: "float" }),
    "frozen-true": async () => ffi.call({ ...(await fresh("fsum")), rows: null }, "fsum", ["list[float]"], [[1.5]], { returnType: "float", frozen: true }),
    "aliased": async () => { const xs = [1.5]; return ffi.call(await fresh("twol"), "twol", ["list[float]", "list[float]"], [xs, xs], { returnType: "float" }); },
    "str-only": async () => ffi.call(await fresh("slen"), "slen", ["str"], ["\u00e9\u6f22\u{1f600}x"], { returnType: "int" }),
    "no-alloc-str": async () => ffi.call(withExports(await fresh("slen"), { __alloc: undefined }), "slen", ["str"], ["ab"], { returnType: "int" }),
    "no-heap-ptr": async () => ffi.call(withExports(await fresh("neg"), { __heap_ptr: undefined }), "neg", ["float"], [2.5], { returnType: "float" }),
    "int-raw-number": async () => { const k = await fresh("isum"); const f = k.exports.isum; return ffi.call(withExports(k, { isum: (...a) => Number(f(...a)) }), "isum", ["list[int]"], [[4, 5]], { returnType: "int" }); },
    "bool-param-false": async () => ffi.call(await fresh("bnot"), "bnot", ["list[float]", "bool"], [[1.5], false], { returnType: "bool" }),
    "bool-param-true": async () => ffi.call(await fresh("bnot"), "bnot", ["list[float]", "bool"], [[1.5], true], { returnType: "bool" }),
    "bool-rt": async () => ffi.call(await fresh("ispos"), "ispos", ["float"], [2.5], { returnType: "bool" }),
    "list-rt": async () => {
      // a module whose export returns a `list[float]` record (the E1 lane; the compiler admits no such @wasm return)
      const k = await fresh("fsum");
      const ex = k.exports;
      const f = () => { const p = ex.__alloc(8 + 16); const dv = new DataView(ex.memory.buffer); dv.setInt32(p, 2, true); dv.setInt32(p + 4, 2, true); dv.setFloat64(p + 8, 1.25, true); dv.setFloat64(p + 16, -0, true); return p; };
      return ffi.call(withExports(k, { fsum: f }), "fsum", ["list[float]"], [[1.0]], { returnType: "list[float]" });
    },
    "rt-table-extended": async () => {
      if (!ns.SCALAR_RETURNS) return { value: "no-table" };
      ns.SCALAR_RETURNS.add("zz");
      try { return ffi.call(await fresh("isum"), "isum", ["list[int]"], [[1]], { returnType: "zz" }); } finally { ns.SCALAR_RETURNS.delete("zz"); }
    },
  };
  for (const name of P.branch || []) {
    const rec = { id: name };
    try {
      const r = await B[name]();
      const v = r.value;
      rec.raw = Array.isArray(v) ? { js: "array", items: v.map((x) => OB.observe(x)) } : OB.observe(v);
    } catch (e) {
      rec.raw = OB.observeError(e);
    }
    branchOut.push(rec);
  }
}
// each record's fields are primitives the runner itself produced (no caller object is serialized)
writeFileSync(outPath, JSON.stringify({ rows: out, branch: branchOut }));
'''


DETACHED = re.compile(r"^TypeError: Cannot perform (DataView\.prototype\.[gs]et\w+|%TypedArray%\.prototype\.set) "
                      r"on a detached ArrayBuffer")


# Pre-existing on main, no growth involved: the glue's `__list_write_back` assigns a BigInt into a caller's Int32Array
# `list[int]` (a read-only kernel included), a loud TypeError where CPython returns (backlog B-e29d-2).
GLUE_I32_WB = re.compile(r"^TypeError: Cannot convert a BigInt value to a number")


def judge(ns: dict, rows: list[dict], got: list[dict], *, glue: bool) -> dict:
    """{'correct', 'loud', 'wrong': [(row, why)], 'grew', 'fired'} over every row."""
    assert len(got) == len(rows) and [g["id"] for g in got] == [r["id"] for r in rows], "every row ran, in order"
    res = {"correct": 0, "loud": [], "wrong": [], "grew": 0, "fired": 0, "rows": len(rows)}
    for row, g in zip(rows, got):
        want = expected(ns, row)
        why = []
        e = JD.err_of(g["raw"])
        if e is not None:
            text = f"{e['name']}: {e['message']}"
            growth_reentry = row["reN"] == BIG and g["fired"] >= 1
            if glue and growth_reentry and DETACHED.match(text):
                res["loud"].append((row["id"], text[:90]))
                continue
            if glue and row["fn"] == "isum" and row["carrier"] in ("typed", "typedSub") and GLUE_I32_WB.match(text):
                res["loud"].append((row["id"], text[:90]))  # pre-existing, growth-free (backlog B-e29d-2)
                continue
            why.append(("error", text))
        else:
            if not JD.matches_declared(want["rt"], want["value"], g["raw"]):
                why.append(("value", want["rt"], repr(want["value"])[:60], g["raw"]))
            if "list" in want:
                got_l = g.get("listRaw") or []
                bad = [k for k, x in enumerate(want["list"]) if k >= len(got_l) or not elem_ok(row["kind"], x, got_l[k])]
                if bad or len(got_l) != len(want["list"]):
                    why.append(("list", bad[:5], len(got_l)))
            wi = expected_inner(ns, row)
            if g["fired"] and wi is not None and not JD.matches_declared(wi[0], wi[1], g["inner"]):
                why.append(("inner", wi, g["inner"]))
        if not glue:
            # read once (nanprop r7 / W1): the position's getter runs exactly once in the marshal
            want_gets = 2 if row.get("pos2", -1) >= 0 else 1
            if row["pos"] >= 0 and row["carrier"] in HOOKED | {"rows"} and g["gets"] != want_gets:
                why.append(("gets", g["gets"]))
            # a growth re-entry that fired must have grown this fresh instance (else the row proves nothing)
            if row["reN"] == BIG and g["fired"] and not g["grew"]:
                why.append(("no-growth",))
        if g["fired"]:
            res["fired"] += 1
        if g.get("grew"):
            res["grew"] += 1
        if why:
            res["wrong"].append((row["id"], row["fn"], row["carrier"], row["n"], row["pos"], row["phase"], row["reN"], why))
        else:
            res["correct"] += 1
    return res


def _summary(host: str, r: dict) -> str:
    return (f"E29D-ROWS host={host} rows={r['rows']} correct={r['correct']} loud={len(r['loud'])} "
            f"wrong={len(r['wrong'])} fired={r['fired']} grew={r['grew']}")


@pytest.mark.parametrize("host", [*SHIMS, "gradio-chunk"])
def test_shim_rows_equal_cpython_under_forced_growth(built, host):
    node, d = built
    module = chunk_path() if host == "gradio-chunk" else SHIMS[host]
    rows = plan_rows()
    got = run_host(node, d, "shim", module, rows, host)
    r = judge(_oracle_ns(), rows, got, glue=False)
    print(_summary(host, r))
    assert not r["wrong"], r["wrong"][:8]
    assert not r["loud"]
    # anti-vacuity: the growth rows grew (judged per row above), and every hooked carrier of every kind fired one
    fired_growth = {(row["fn"], row["carrier"], row["phase"]) for row, g in zip(rows, got)
                    if row["reN"] == BIG and g["fired"] and g["grew"]}
    for fn, (kind, _t, _rt, rb, _e, _l) in KINDS.items():
        for c in CARRIERS[kind]:
            if c in HOOKED:
                assert (fn, c, "get") in fired_growth, (fn, c)
    assert ("tot2", "rows", "get") in fired_growth
    assert r["grew"] > 0 and r["fired"] > 0


def test_glue_rows_are_never_wrong_and_loud_only_on_growth(built):
    """The npm glue's `DataView` marshaller throws on a detached buffer: a LOUD arm (reported, backlog B-e29d-1).
    It must never compute a wrong value, and it is loud only where a re-entrant call grew memory."""
    node, d = built
    rows = [r for r in plan_rows(hosts_subset=True) if r["fn"] != "pick" or r["carrier"] != "bigint"]
    for r in rows:
        if r["reN"] == BIG:
            r["reN"] = 1 << 15  # the glue keeps one instance per row alive: a smaller growth (256 KiB) still grows
    got = run_host(node, d, "glue", d, rows, "glue")
    for r in rows:
        if r["reN"] == 1 << 15:
            r["reN"] = BIG  # judged as a growth re-entry
    r = judge(_oracle_ns(), rows, got, glue=True)
    print(_summary("npm-glue", r))
    assert not r["wrong"], r["wrong"][:8]
    assert r["loud"], "the glue's loud arm is exercised (its growth rows reach the DataView)"


# ------------------------------------------------------------------------------------------- the branch axis
# One row per branch of the changed functions (`call`, its `marshal`, `arrayToWasm`, `__pyToLinear`, `__pyGenuine`)
# that the value rows do not take: each refusal arm (judged on its exact class and message, the boundary's documented
# loud contract), and each lane the compiler does not emit (a module without `__heap_ptr` / `__alloc`, an `int` export
# returning a Number, a `list[float]` return record, no `exports` table, a caller-extended return table), judged on
# the value CPython computes. `_F(x)` is the runner's encoding of a returned Number: its f64 bits, then its text.
def _F(x: float):
    """A returned Number of exactly x's bits (the JS value of a declared `float` / `int` return)."""
    return lambda raw: raw.get("js") == "number" and raw.get("bits") == JD._bits(x)


def _B(b: bool):
    return lambda raw: raw == {"js": "boolean", "v": b}


BRANCH = {
    "arr1-nonbuffer": ("TypeError", "pythscribe ffi: tot1 param 0: Array[float64] expects a Float64Array buffer; got an object, which is not a buffer — refused, never read"),
    "arr1-wrongdtype": ("RangeError", "pythscribe ffi: tot1 param 0: Array[float64] expects a Float64Array buffer (dtype/width match); got Int32Array — refused (never read at the wrong width)"),
    "arr2-nonarray": ("TypeError", "pythscribe ffi: tot2 param 0: Array[float64, 2] expects an array of Float64Array rows; got an object, which is not an array — refused, never read"),
    "arr2-badrow": ("RangeError", "pythscribe ffi: tot2 param 0: Array[float64, 2] row 1 must be a Float64Array buffer (dtype/width match) — refused"),
    "arr2-ragged": ("RangeError", "pythscribe ffi: tot2 param 0: Array[float64, 2] is ragged (row 1 length 3 != 2); only C-contiguous rectangular 2-D arrays cross — refused"),
    "unaligned": ("Error", "pythscribe ffi: list 0 of fsum landed at unaligned offset 4; the allocator layout changed"),
    # xs[0]'s getter appends to ys: ys is read at ITS turn (after xs), so its length then is the one marshalled, and
    # the kernel's `xs[0] + ys[0]` is CPython's 1.5 + 2.5 (the length was read up front before round 3, then refused)
    "len-changed-cross": ("value", _F(4.0)),
    "len-changed-f64": ("TypeError", "pythscribe ffi: fsum param 0: the list's length changed while it was marshalled (2 -> 3); refused, never written past its buffer"),
    "len-changed-int": ("TypeError", "pythscribe ffi: isum param 0: the list's length changed while it was marshalled (2 -> 3); refused, never written past its buffer"),
    "len-changed-bool": ("TypeError", "pythscribe ffi: bcount param 0: the list's length changed while it was marshalled (2 -> 3); refused, never written past its buffer"),
    "bad-f64-elem": ("TypeError", "pythscribe ffi: fsum param 0[1]: expected exactly a float (a number or a float box), got a string (a repr mismatch is refused, never coerced, and none of its hooks is called)"),
    "bad-int-elem": ("TypeError", "pythscribe ffi: isum param 0[1]: expected exactly an int (number|bigint) (a repr mismatch is refused, never coerced)"),
    "bad-bool-elem": ("TypeError", "pythscribe ffi: bcount param 0[1]: expected exactly a bool (a repr mismatch is refused, never coerced)"),
    "no-fn": ("Error", "pythscribe ffi: wasm exports no function named nope"),
    "bad-param-type": ("Error", "pythscribe ffi: unsupported param type list[str] (param 0 of fsum)"),
    "readback-scalar": ("Error", "pythscribe ffi: readBack index 1 is not a list or array param"),
    "rt-omitted": ("value", _F(6.0)),
    "rt-bad": ("Error", "pythscribe ffi: isum: unsupported return type complex (the shim returns int, float, bool, None, str, str | None, list[int], list[float], list[bool]); refused, never decoded as undefined"),
    "frozen-rowsnull": ("value", _F(3.75)),
    "frozen-true": ("Error", "pythscribe ffi: fsum: the descriptor's frozen bit is true; only `false` exists in this version; refused"),
    "aliased": ("TypeError", "pythscribe ffi: twol: list arguments alias one object (one object in CPython, two independent buffers on the WASM fast path; refused, never marshalled apart)"),
    "str-only": ("value", _F(float(len("\u00e9\u6f22\U0001f600x")))),
    "no-alloc-str": ("Error", "pythscribe ffi: slen has list/array/str params but the wasm exports no __alloc/__heap_ptr"),
    "no-heap-ptr": ("value", _F(-2.5)),
    "int-raw-number": ("value", _F(9.0)),
    "bool-rt": ("value", _B(True)),
    "bool-param-false": ("value", _B(True)),
    "bool-param-true": ("value", _B(False)),
    "list-rt": ("value", lambda raw: raw.get("js") == "array" and [_F(1.25)(raw["items"][0]), _F(-0.0)(raw["items"][1])] == [True, True]
                and len(raw["items"]) == 2),
    "rt-table-extended": ("Error", "pythscribe ffi: isum: the return decode has no arm for zz; refused"),
}


def branch_error(name: str, message: str) -> dict:
    return {"js": "error", "name": name, "message": message, "args": None}


def judge_branch(got: list[dict], *, chunk: bool = False, table: dict | None = None) -> list:
    table = BRANCH if table is None else table
    assert [g["id"] for g in got] == list(table), "every branch row ran, in order"
    bad = []
    for g in got:
        kind, pat = table[g["id"]]
        if chunk and g["id"] == "rt-table-extended" and g["raw"] == {"js": "string", "v": "no-table"}:
            continue  # the built chunk does not export its return table
        if kind == "value":
            ok = JD.err_of(g["raw"]) is None and pat(g["raw"])
        else:
            # the COMPLETE raw DIFFKIT record (`v8_observe.mjs` observeError: its class, its whole message, its args),
            # compared exactly: no pattern, no prefix
            ok = g["raw"] == branch_error(kind, pat)
        if not ok:
            bad.append((g["id"], kind, pat, g))
    return bad


@pytest.mark.parametrize("host", [*SHIMS, "gradio-chunk"])
def test_branch_rows(built, host):
    node, d = built
    module = chunk_path() if host == "gradio-chunk" else SHIMS[host]
    _rows, got = run_host(node, d, "shim", module, [], f"branch_{host}", branch=list(BRANCH), with_branch=True)
    if os.environ.get("E29D_BRANCH_DUMP"):
        Path(os.environ["E29D_BRANCH_DUMP"] + f".{host}.json").write_text(json.dumps(got))
    bad = judge_branch(got, chunk=host == "gradio-chunk")
    print(f"E29D-BRANCH host={host} rows={len(got)} wrong={len(bad)}")
    assert not bad, bad[:5]


def test_branch_judge_sees_the_whole_message(built):
    """Paired control of `judge_branch` (review r7 blocker 3): a change anywhere in an error's message, its class or
    its args is RED. Planted on real records (the last character and the middle character of every pinned message, the
    class, the args) and on a 222-character message changed at character 212 (the review's witness: a long export
    name). Every plant's verdict is recorded (`E29D8_RECORD=1`)."""
    node, d = built
    _rows, got = run_host(node, d, "shim", SHIMS["ffi"], [], "branch_ctl", branch=list(BRANCH), with_branch=True)
    assert judge_branch(got) == []
    errs = [i for i, g in enumerate(got) if g["raw"].get("js") == "error"]
    assert errs
    verdicts = []

    def plant(name: str, rows: list, table=None) -> None:
        verdicts.append({"plant": name, "red": bool(judge_branch(rows, table=table))})

    for i in errs:
        rid = got[i]["id"]
        for pos in (len(got[i]["raw"]["message"]) - 1, len(got[i]["raw"]["message"]) // 2):
            planted = json.loads(json.dumps(got))
            m = planted[i]["raw"]["message"]
            planted[i]["raw"]["message"] = m[:pos] + ("#" if m[pos] != "#" else "%") + m[pos + 1:]
            plant(f"{rid}:message@{pos}", planted)
        planted = json.loads(json.dumps(got))
        planted[i]["raw"]["name"] = "Error" if planted[i]["raw"]["name"] != "Error" else "TypeError"
        plant(f"{rid}:class", planted)
        planted = json.loads(json.dumps(got))
        planted[i]["raw"]["args"] = [planted[i]["raw"]["message"]]
        plant(f"{rid}:args", planted)
    # the review's witness shape: 222 characters, character 212 changed
    rid = got[errs[0]]["id"]
    kind, msg = BRANCH[rid]
    long = (msg + " " + "p" * 222)[:222]
    table = {**BRANCH, rid: (kind, long)}
    planted = json.loads(json.dumps(got))
    planted[errs[0]]["raw"]["message"] = long
    unplanted_green = judge_branch(planted, table=table) == []
    planted[errs[0]]["raw"]["message"] = long[:212] + "q" + long[213:]
    plant(f"{rid}:message-222@212", planted, table)
    red = sum(v["red"] for v in verdicts)
    print(f"E29D-BRANCH-CONTROL rows={len(got)} error-rows={len(errs)} plants={len(verdicts)} red={red}")
    if os.environ.get("E29D8_RECORD") == "1":
        out = ROOT / "plans" / "e29d10_observations" / "judge_branch_plants.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"rows": len(got), "error_rows": len(errs), "unplanted_green": unplanted_green,
                                   "verdicts": verdicts}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert unplanted_green
    assert red == len(verdicts), [v for v in verdicts if not v["red"]]


# ------------------------------------------------------------------------------------------- paired controls
# Each mutant restores a view over linear memory held across caller code (or drops the copy) at ONE changed site.
_BLOCK8 = ("v[k + 7] = y7;\n    if (v[k + 7] === undefined) { v = mk(); v[k] = y0; v[k + 1] = y1; v[k + 2] = y2; v[k + 3] = y3; "
           "v[k + 4] = y4; v[k + 5] = y5; v[k + 6] = y6; v[k + 7] = y7; }\n  }\n  for (; k < n; k++) {\n    x = a[k];\n    if (typeof x ")
MUTANTS = {
    # each list walk writes straight into its block; the mutants make a growth's re-derive a no-op (the float walk
    # re-derives into a JS-owned array; the int / bool walks do not store a block again), so a store after a growth
    # is dropped silently: the pre-fix shape
    "f64-redo-not-linear": ("    __pyF64Redo = mk;", "    __pyF64Redo = () => new Float64Array(n);"),
    "i64-block-not-stored-again": (_BLOCK8 + '=== "boolean") return ~k;',
                                   "v[k + 7] = y7;\n  }\n  for (; k < n; k++) {\n    x = a[k];\n    if (typeof x === \"boolean\") return ~k;"),
    "bool-block-not-stored-again": (_BLOCK8 + '!== "boolean") return __pyListBad(x, k);',
                                    "v[k + 7] = y7;\n  }\n  for (; k < n; k++) {\n    x = a[k];\n    if (typeof x !== \"boolean\") return __pyListBad(x, k);"),
    "genuine-by-instanceof": ("  return __pyIsView(a) && a instanceof Ctor;", "  return a instanceof Ctor;"),
    # a list's header says one element more than was marshalled; the block one element short
    "list-header-length-off-by-one": ("          __pyDVSetI32(dv, p, b.n, true);\n          __pyDVSetI32(dv, p + 4, b.n, true);", "          __pyDVSetI32(dv, p, b.n + 1, true);\n          __pyDVSetI32(dv, p + 4, b.n + 1, true);"),
    "list-block-one-element-short": ("  const b = __pyLayBlock(st, i, HEADER_BYTES + n0 * ELEM_BYTES[t], true, n0, null, 0, 0, 0);", "  const b = __pyLayBlock(st, i, HEADER_BYTES + (n0 - 1) * ELEM_BYTES[t], true, n0, null, 0, 0, 0);"),
    # lists do not stage (one copy,
    # written in place), so this generator's list rows cannot reach the stage scratch
}


def mutant_shim(d: Path, name: str) -> Path:
    old, new = MUTANTS[name]
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    assert src.count(old) == 1, f"mutant {name}: its site moved"
    p = d / f"list_buffer_{name}.mjs"
    p.write_text(src.replace(old, new), encoding="utf-8")
    return p


@pytest.mark.parametrize("name", list(MUTANTS))
def test_mutant_goes_red(built, name):
    node, d = built
    rows = plan_rows()
    got = run_host(node, d, "shim", mutant_shim(d, name), rows, f"mut_{name}")
    r = judge(_oracle_ns(), rows, got, glue=False)
    print(f"E29D-MUTANT {name} rows_red={len(r['wrong'])}")
    out = os.environ.get("E29D_MUTANT_TABLE")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"mutant": name, "red": len(r["wrong"]), "first": r["wrong"][:2]}, default=str) + "\n")
    assert r["wrong"], f"mutant {name} survived: no generated row went RED"


# ------------------------------------------------------------------------------------------- the single authority
# The whole-program whitelist: every expression in the shim that reads `ex.memory.buffer`, with the function it sits
# in. A new view over linear memory anywhere (a cached view, a view held across a walk) changes this multiset.
WHITELIST = {
    # every `memory.buffer` read, and every read of the live buffer through the intrinsic getter (`__pyMemBuffer`, or
    # `__pyMemBuffer0`: the same read without recording), in the shim. Round 8: the read phase writes each argument
    # into the free heap at its block's offset through a view made where the walk asks for it (re-derived after a
    # growth); the commit allocates, then writes the headers; no view of linear memory is held across caller code.
    # Round 10: the read phase's helpers are module functions over `call`'s state (`__pyLayBlock`, `__pyListView`,
    # `__pyElemAlias`, `__pyScanAll`); the same reads.
    ('__check_err', 'const buf = ex.memory ? ex.memory.buffer : null;'),
    ('__pyAliasOf', 'return b !== undefined && __pyOwnsBuffer(ex.memory, bufs, __pyMemBuffer(ex.memory), b);'),
    # #645: THE ownership decision against the memory's ACTUAL current buffer (compared; a shared memory's superseded
    # buffer by its storage, `__pySharesStorage`: a 1-byte view of each, used at once)
    # #645 r2: the status record the synced blocks read the exports through (the str codec's `ex.memory.buffer`)
    ('__pyStatusOf', 'const s = { memory: mem instanceof __pyWAMemory ? { get buffer() { return __pyMemBuffer0(mem); } } : mem };'),
    # #645: the 2-D row loop re-reads the current buffer once caller code may have replaced it; compared, never viewed
    ('__pyArrHead', 'const view = new __pyDV(__pyMemBuffer0(ex.memory));'),
    ('__pyElemAlias', 'const w = __pyDeepAlias(st.ex, st.bufs, __pyMemBuffer0(st.mem), x, `${st.fn} param ${i}[${k}]`, false);'),
    # the registry's one-entry cache: the memory's current buffer, compared, never viewed
    ('__pyInstBufs', 'const b = __pyMemBuffer0(mem);'),
    # the layout: does the block fit the current memory (else JS-owned storage)
    ('__pyLayBlock', 'const fits = st.layEnd <= __pyBufLength(__pyMemBuffer0(st.mem));'),
    # the read phase: a list block's elements in the free heap at its laid-out offset (a FRESH view over the current
    # buffer each time the walk asks for one: caller code in the read phase may grow memory), or its JS-owned storage
    ('__pyListView', 'return b.stage === null ? new Ctor(__pyMemBuffer0(st.mem), b.p + HEADER_BYTES, len) : new Ctor(b.stage, HEADER_BYTES, len);'),
    ('__pyScanAll', 'const live = __pyMemBuffer(st.mem);'),
    ('__pyStrFromRecord', 'const buf = ex.memory.buffer;'),
    ('__pyStrToRecord', 'new DataView(ex.memory.buffer).setUint32(p, bytes.length, true);'),
    ('__pyStrToRecord', 'new Uint8Array(ex.memory.buffer).set(bytes, p + 4);'),
    ('arrayWriteBack', '__pyTASet(arr, new d.ctor(ex.memory.buffer, ptr + ARRAY_ELEM_OFFSET, nrows));'),
    ('arrayWriteBack', '__pyTASet(row, new d.ctor(ex.memory.buffer, ptr + ARRAY_ELEM_OFFSET + r * ncols * d.esize, ncols));'),
    ('arrayWriteBack', 'const view = new DataView(ex.memory.buffer);'),
    ('call', 'arrayToWasm(ex, bufs, __pyMemBuffer0(mem), arg(i), spec.dtype, spec.ndim, `${fn} param ${i}`, (nrows, ncols) => {'),
    ('call', 'const dv = new __pyDV(__pyMemBuffer0(mem));'),
    ('call', 'const hdrN = new DataView(ex.memory.buffer).getInt32(ptrs[i], true);'),
    ('call', 'const live0 = bufs !== undefined ? __pyMemBuffer0(mem) : undefined;'),
    ('call', 'if (b.stage !== null) __pyTASet(new __pyU8(__pyMemBuffer0(mem), p, b.bytes), new __pyU8(b.stage, b.list ? HEADER_BYTES : ARRAY_ELEM_OFFSET, b.bytes - (b.list ? HEADER_BYTES : ARRAY_ELEM_OFFSET)), b.list ? HEADER_BYTES : ARRAY_ELEM_OFFSET);'),
    ('call', 'if (bufs !== undefined) { const lb = __pyMemBuffer0(mem); if (lb !== live0) __pyWSAdd(bufs, lb); }'),
    ('call', 'if (c.stage === null) { c.stage = new __pyAB(c.bytes); __pyTASet(new __pyU8(c.stage), new __pyU8(__pyMemBuffer0(mem), c.p, c.bytes)); }'),
    ('call', 'outs[i] = new Float64Array(ex.memory.buffer, p + HEADER_BYTES, n).slice();'),
    ('call', 'outs[i] = new Int32Array(ex.memory.buffer, p + HEADER_BYTES, n).slice();'),
    ('call', 'outs[i] = readI64List(ex.memory.buffer, p + HEADER_BYTES, n);'),
    ('call', 'return (Ctor, len) => (b.stage === null ? new Ctor(__pyMemBuffer0(mem), b.p + ARRAY_ELEM_OFFSET, len) : new Ctor(b.stage, ARRAY_ELEM_OFFSET, len));'),
    ('call', 'return { value, outs, heapBytes: bufs !== undefined ? __pyBufLength(__pyMemBuffer0(mem)) : ex.memory.buffer.byteLength };'),
    ('readListReturn', 'const buf = ex.memory.buffer;'),
    # round 3 (n645c): THE ownership authority reads the current buffer's identity, and the memory's kind; no view
    # (round 4 deleted `__pyIsMemSAB`, the structural test)
    ('__pyOwnsBuffer', 'return b === __pyMemBuffer(mem);'),
    ('__pyOwnsBuffer', 'if (__pyMemBuffer0(mem) === live) return false;'),
    ('__pyMemShared', 'try { __pySABLen(__pyMemBuffer0(mem)); s = true; } catch (e) { s = false; }'),
}
_FN = re.compile(r"^(?:export\s+)?(?:async\s+)?function\s+([\w$]+)\s*\(")


def memory_sites(src: str) -> set:
    """{(enclosing top-level function, the statement)} of every `memory.buffer` read in the shim (and every read of
    the live buffer through the intrinsic getter, `__pyMemBuffer(` / `__pyMemBuffer0(`: a view made over it is a view of
    linear memory too). The shim declares
    every function at the top level (`function name(` at column 0), so the enclosing function is the last one opened."""
    sites, fn = [], None
    for line in src.splitlines():
        m = _FN.match(line)
        if m:
            fn = m.group(1)
        if ("memory.buffer" in line or "__pyMemBuffer(" in line or "__pyMemBuffer0(" in line) and not line.lstrip().startswith("//"):
            sites.append((fn, line.strip()))
    assert len(sites) == len(set(sites)), "a duplicated statement would hide a new site"
    return set(sites)


def test_single_view_authority_whitelist():
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    assert memory_sites(src) == WHITELIST


def test_single_view_authority_control_goes_red():
    """The paired control: a view made ahead of the walk and held across it (the pre-fix shape) is a new site, so the
    whitelist fails."""
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    old = "      r = __pyF64ListIn(mk(), a);"
    assert src.count(old) == 1
    bad = src.replace(old, "      const cached = new Float64Array(st.ex.memory.buffer, 0, n);\n"
                           "      r = __pyF64ListIn(cached, a);")
    assert memory_sites(bad) != WHITELIST


def test_copies_identical():
    """The three shim copies are byte-identical (the fix lives in one source)."""
    digests = {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in SHIMS.items()}
    assert len(set(digests.values())) == 1, digests


def test_site_table_counts():
    from collections import Counter
    c = Counter(SITES.values())
    print(f"E29D-SITES enumerated={len(SITES)} re-entrant={len(REENTRANT)} caller-overridable={len(CALLER)} "
          + " ".join(f"{k.replace(' ', '-')}={c[k]}" for k in sorted(DISPOSITIONS)))
    for table in (SITES, REENTRANT, CALLER):
        assert set(table.values()) <= DISPOSITIONS
    # the review's two findings are enumerated, and no row claims a view never reaches caller code while S9 is open
    assert SITES["S9 shim arrayWriteBack (round 1 wrongly 'safe': the caller's set received the view)"] == "intrinsic"
    assert any(k.startswith("S7 ") and v == "copy" for k, v in SITES.items())


# Measured coverage of every changed function, over the generated rows of this module AND the round-2 module:
# tests/pythscribe/test_e29d2_sources.py::test_changed_functions_fully_covered_by_generated_rows.
