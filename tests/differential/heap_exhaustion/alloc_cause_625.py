"""#625: every allocation path of the pip host x every cause of a failed allocation, generated, on one or two builds.

A failed heap allocation has three causes, told apart from the engine's own signals only:
  fuel    wasmtime's OUT_OF_FUEL trap (the sandbox's execution bound)
  memory  the request cannot be held: `__alloc`'s failure tail (`__ovf == OVF_HEAP_EXHAUSTED`, then `unreachable`),
          the host's refusal of a request past the 32-bit heap, or a pointer handed back past the memory
  trap    a genuine engine trap, which is not an allocation cause
Paths:
  host:list / host:array / host:str   the argument marshaller (`ServerKernel.call` -> `_Instance._alloc_arg`)
  host:batch                          the engine batch buffers (`_Instance._batch_alloc`)
  kernel:list / kernel:str            an allocation inside a scalar kernel (list growth, string builders)
  kernel:batch                        an allocation inside an engine batch kernel (`run_batch`)
Signals are produced two ways: for real (a fuel budget too small, a memory cap too small, a request past 4 GiB, a
module whose `__alloc` predates the checked allocator, a recursion that overflows the stack) and, for the signal
PAIRS no program reaches on demand (a cause with an unrelated trap, a cause with a fuel trap, a trap with no
cause), by an instance-local `__alloc` replacement that imports the kernel's own `__ovf` and traps in the chosen
way, so the trap object is wasmtime's own.

Each row records the outcome exactly: the exception type, its full message (a wasmtime trap: its trap code, the
backtrace offsets are module-specific), the types of `__cause__` / `__context__`, `MemoryError` exactness, and
whether a heap-exhausted cause is left set after the failing exit. The judge requires, per row, the outcome its
cause maps to on that path (the table in `CAUSE_OUTCOME`), and, with a base build, the base's exact outcome on every
row the base has (the established sandbox diagnostics are preserved).

  python3.14 tests/differential/heap_exhaustion/alloc_cause_625.py --build head=<pyths>:<tree> [--build main=<pyths>:<tree>]
  (exit 1 iff the first build has a RED row; each build runs in a child under `spawn.run_capped`)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CAP_BYTES = 2 << 30  # the child's memory cap: every row stays far below it (the largest sandbox is 1 MiB)
MIB = 1 << 20

KERNELS_PS = '''
def two(xs: list[int], ys: list[int]) -> int:
    return len(xs) + len(ys)

def two_a(a: Array[float64], b: Array[float64]) -> float:
    return a[0] + b[0]

def rep(n: int) -> int:
    xs = [7] * n
    return len(xs) + xs[n - 1]

def deep(n: int) -> int:
    if n <= 0:
        return 0
    return deep(n - 1) + 1
'''
STR_PY = '''
from pythscribe import wasm

@wasm
def two_s(a: str, b: str) -> int:
    return len(a) + len(b)

@wasm
def cat(s: str, n: int) -> str:
    out = ""
    i = 0
    while i < n:
        out = out + s
        i += 1
    return out

@wasm
def rl(s: str) -> str:
    return s.replace("a", "bbbbbbbb")

@wasm
def srec(s: str, n: int) -> int:
    if n <= 0:
        return len(s)
    return srec(s, n - 1) + 1

@wasm
def jn(s: str) -> str:
    return f"{s}-{s}-{s}-{s}"
'''
ENGINE_PY = '''
def grow(s: str) -> str:
    return s + s + s + s

def erec(x: int) -> int:
    if x <= 0:
        return 0
    return erec(x - 1) + 1


def busy(x: int) -> int:
    t = 0
    i = 0
    while i < 100000:
        t += i
        i += 1
    return t + x
'''
# The `__alloc` stand-in for the signal pairs: it imports the kernel's own `__ovf`, so the classifier reads the
# real status global, and traps with a wasmtime trap code of the chosen kind.
INJECT_WAT = r'''
(module
  (import "k" "ovf" (global $ovf (mut i32)))
  (global $mode (export "mode") (mut i32) (i32.const 0))
  (func (export "alloc") (param i32) (result i32)
    (if (i32.eq (global.get $mode) (i32.const 1)) (then (global.set $ovf (i32.const 4)) (unreachable)))
    (if (i32.eq (global.get $mode) (i32.const 2)) (then (unreachable)))
    (if (i32.eq (global.get $mode) (i32.const 3))
      (then (global.set $ovf (i32.const 4)) (drop (i32.div_u (i32.const 1) (i32.sub (global.get $mode) (i32.const 3))))))
    (if (i32.eq (global.get $mode) (i32.const 4)) (then (global.set $ovf (i32.const 4)) (loop $l (br $l))))
    (if (i32.eq (global.get $mode) (i32.const 5)) (then (global.set $ovf (i32.const 1)) (unreachable)))
    (i32.const 0)))
'''
INJECT = {  # mode -> (variant name, the cause its signals mean)
    1: ("inject:cause4+unreachable", "memory"),
    2: ("inject:unreachable-no-cause", "trap"),
    3: ("inject:cause4+div-by-zero", "trap"),
    4: ("inject:cause4+fuel", "fuel"),
    5: ("inject:cause1+unreachable", "trap"),
}

# The frames a failed allocation must not leave alive (the observer's own frames are gone when it counts).
PINNED = frozenset({"_alloc8", "_alloc_arg", "_str_record", "_batch_alloc", "call", "call_batch", "run_batch", "marshal",
                    "settle"})

# What each cause must become, per path (the sandbox's diagnostics; CPython's `MemoryError` inside a kernel).
CAUSE_OUTCOME = {
    ("host", "fuel"): "FuelExhausted",
    ("host", "memory"): "SandboxViolation:memory.grow refused",
    ("host", "trap"): "SandboxViolation:trap",
    ("host:batch", "fuel"): "Trap:OUT_OF_FUEL",
    ("host:batch", "memory"): "BatchOutOfMemory",
    ("host:batch", "trap"): "Trap",
    ("kernel", "fuel"): "FuelExhausted",
    ("kernel", "memory"): "MemoryError",
    ("kernel", "trap"): "WasmTrap",
    ("kernel:batch", "fuel"): "FuelExhausted",
    ("kernel:batch", "memory"): "WasmEngineRefusal:single row",
    ("kernel:batch", "trap"): "WasmTrap",
}


# ------------------------------------------------------------------------------------------------ the child
def _child(tree: Path, pyths: Path, work: Path) -> list[dict]:
    sys.path.insert(0, str(tree))
    os.environ["PYTHSCRIBE_PYTHS"] = str(pyths)
    os.environ["PYTHSCRIBE_CACHE"] = str(work / "cache")
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    import subprocess

    import wasmtime as wt

    from pythscribe.runtime import Sandbox, ServerKernel

    rows: list[dict] = []

    import gc
    from types import FrameType

    def pinned() -> int:
        """Frames of the host allocation paths still alive with the cycle collector off: a failure must not leave a
        reference cycle (an exception's traceback through an engine frame) that keeps the caller's frames alive."""
        return sum(1 for f in gc.get_objects() if type(f) is FrameType and f.f_code.co_name in PINNED)

    def observe(path: str, variant: str, cause: str, fn, inst=None) -> None:
        rec = {"path": path, "variant": variant, "cause": cause}
        gc.collect()
        gc.disable()
        try:
            _observe(rec, fn)
        finally:
            rec["frames_pinned"] = pinned()
            gc.enable()
        if inst is not None and inst.ovf is not None:
            rec["stale_cause"] = int(inst.ovf.value(inst.store) or 0) == 4  # OVF_HEAP_EXHAUSTED (a base tree may predate the name)
        rows.append(rec)

    def _observe(rec: dict, fn) -> None:
        try:
            v = fn()
            rec.update(kind="value", value=repr(getattr(v, "value", v))[:80])
        except BaseException as e:  # noqa: BLE001 -- every outcome is recorded exactly
            rec["kind"] = type(e).__name__
            if isinstance(e, wt.Trap):
                rec["trap_code"] = e.trap_code.name if e.trap_code is not None else None
            else:
                rec["message"] = str(e)
            rec["cause_type"] = type(e.__cause__).__name__ if e.__cause__ is not None else None
            rec["context_type"] = type(e.__context__).__name__ if e.__context__ is not None else None
            if isinstance(e, MemoryError):
                rec["exact_memoryerror"] = e.args == () and e.__cause__ is None and e.__context__ is None

    # the scalar module (list / array params, list growth, recursion)
    ps = work / "k.ps"
    ps.write_text(KERNELS_PS, encoding="utf-8")
    r = subprocess.run([str(pyths), "compile", str(ps), "--target", "wasm", "-o", str(work / "k.js")],
                       capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise SystemExit(f"compile failed: {r.stderr[-2000:]}")
    wasm = (work / "k.wasm").read_bytes()
    legacy = None
    if os.environ.get("ALLOC625_LEGACY_PYTHS"):  # a compiler whose `__alloc` hands back a pointer past the memory
        lps = work / "legacy.ps"
        lps.write_text(KERNELS_PS, encoding="utf-8")
        lr = subprocess.run([os.environ["ALLOC625_LEGACY_PYTHS"], "--test-fault", "alloc_grow_ignored", "compile",
                             str(lps), "--target", "wasm", "-o", str(work / "legacy.js")],
                            capture_output=True, text=True, timeout=600)
        if lr.returncode == 0:
            legacy = (work / "legacy.wasm").read_bytes()

    import numpy as np

    def kern(cap=MIB, module=None):
        return ServerKernel.from_wasm(module or wasm, sandbox=Sandbox(memory_bytes=cap, fuel=10 ** 9), name="k625")

    def inject(k, mode):
        inst = k._instance()
        mod = wt.Module(inst.store.engine, wt.wat2wasm(INJECT_WAT))
        i2 = wt.Instance(inst.store, mod, [inst.ovf])
        i2.exports(inst.store)["mode"].set_value(inst.store, mode)
        inst.alloc = i2.exports(inst.store)["alloc"]
        return inst

    host_calls = {
        "host:list": lambda k, n, fuel=None: k.call("two", ["list[int]", "list[int]"], [[1] * n, [2] * 3],
                                                    return_type="int", fuel=fuel),
        "host:array": lambda k, n, fuel=None: k.call("two_a", ["Array[float64]", "Array[float64]"],
                                                     [np.ones(n), np.ones(3)], return_type="float", fuel=fuel),
    }
    for path, call in host_calls.items():
        k = kern()
        observe(path, "real:fuel-budget-1", "fuel", lambda: call(k, 3, fuel=1), k._instance())
        observe(path, "real:after", "none", lambda: call(k, 3), k._instance())
        k = kern()
        observe(path, "real:cap-1MiB-2MiB-arg", "memory", lambda: call(k, 2 * MIB // 8), k._instance())
        observe(path, "real:after", "none", lambda: call(k, 3), k._instance())
        if legacy is not None:
            k = kern(module=legacy)
            observe(path, "legacy:pointer-past-memory", "memory", lambda: call(k, 2 * MIB // 8), k._instance())
        for mode, (variant, cause) in INJECT.items():
            k = kern()
            inst = inject(k, mode)
            observe(path, variant, cause, lambda: call(k, 3), inst)

    # the str marshaller (`_str_record`) and the batch buffers, called on an instance
    def str_rec(inst, size):
        return inst._str_record(inst.store, b"x" * size, "f", 0, None)

    for path, call in (("host:str", str_rec), ("host:batch", lambda inst, size: inst._batch_alloc(inst.store, size))):
        k = kern()
        inst = k._instance()
        inst.store.set_fuel(0)
        observe(path, "real:fuel-0", "fuel", lambda: call(inst, 16), inst)
        inst.store.set_fuel(10 ** 9)
        observe(path, "real:cap-1MiB-2MiB", "memory", lambda: call(inst, 2 * MIB), inst)
        if path == "host:batch":
            observe(path, "real:past-32-bit-heap", "memory", lambda: call(inst, 1 << 32), inst)
            observe(path, "real:past-32-bit-heap+8", "memory", lambda: call(inst, (1 << 32) + 8), inst)
        if legacy is not None:
            lk = kern(module=legacy)
            li = lk._instance()
            observe(path, "legacy:pointer-past-memory", "memory", lambda: call(li, 2 * MIB), li)
        for mode, (variant, cause) in INJECT.items():
            k2 = kern()
            i2 = inject(k2, mode)
            observe(path, variant, cause, lambda: call(i2, 16), i2)

    # inside a scalar kernel: list growth, recursion (a genuine trap)
    k = kern()
    inst = k._instance()
    observe("kernel:list", "real:fuel-budget-30", "fuel",
            lambda: k.call("rep", ["int"], [1000], return_type="int", fuel=30), inst)
    observe("kernel:list", "real:cap-1MiB-2MiB-list", "memory",
            lambda: k.call("rep", ["int"], [2 * MIB // 8], return_type="int"), inst)
    observe("kernel:list", "real:after", "none", lambda: k.call("rep", ["int"], [3], return_type="int"), inst)
    observe("kernel:list", "real:stack-overflow", "trap",
            lambda: k.call("deep", ["int"], [10 ** 7], return_type="int"), inst)

    # inside a str kernel (the pip `@wasm` lane): string builders
    sys.path.insert(0, str(work))
    (work / "str625.py").write_text(STR_PY, encoding="utf-8")
    import str625
    from pythscribe import binding_of

    for name, args_mem, args_fuel in (("cat", ("x" * 4096, 600), ("ab", 50000)),
                                      ("rl", ("a" * (MIB // 4),), ("a" * 50000,)),
                                      ("jn", ("y" * (MIB // 3),), ("y" * 10,))):
        b = binding_of(getattr(str625, name))
        b.ensure_compiled()
        sk = ServerKernel.from_wasm(b.artifact.wasm, sandbox=Sandbox(memory_bytes=MIB, fuel=10 ** 9), name=name)
        si = sk._instance()
        types = ["str"] + ["int"] * (len(args_mem) - 1)
        observe("kernel:str", f"real:{name}:cap-1MiB", "memory",
                lambda: sk.call(name, types, list(args_mem), return_type="str"), si)
        observe("kernel:str", f"real:{name}:fuel-budget-200", "fuel",
                lambda: sk.call(name, types, list(args_fuel), return_type="str", fuel=200), si)
        observe("kernel:str", f"real:{name}:after", "none",
                lambda: sk.call(name, types, ["ab"] + [2] * (len(args_mem) - 1), return_type="str"), si)

    b = binding_of(str625.srec)
    b.ensure_compiled()
    sk = ServerKernel.from_wasm(b.artifact.wasm, sandbox=Sandbox(memory_bytes=MIB, fuel=10 ** 9), name="srec")
    observe("kernel:str", "real:srec:stack-overflow", "trap",
            lambda: sk.call("srec", ["str", "int"], ["ab", 10 ** 7], return_type="int"), sk._instance())

    # inside an engine batch kernel (`run_batch`)
    (work / "eng625.py").write_text(ENGINE_PY, encoding="utf-8")
    import eng625
    from pythscribe.data import engine as E
    from pythscribe.data import layout as L
    from pythscribe.data._batch import run_batch

    def capped(kernel):  # the engine module under a 1 MiB sandbox (its row's own memory)
        return ServerKernel(kernel.bytes, sandbox=Sandbox(memory_bytes=MIB, fuel=10 ** 9), name=kernel.batch)

    kg = E.udf_for(eng625.grow).kernel(["str"])
    sg = capped(kg)
    observe("kernel:batch", "real:per-row-str-past-cap", "memory",
            lambda: run_batch(sg, kg.batch, [L.from_pylist("x", L.UTF8, ["z" * (MIB // 3), "w"])], []).length,
            sg._instance())
    observe("kernel:batch", "real:after", "none",
            lambda: run_batch(sg, kg.batch, [L.from_pylist("x", L.UTF8, ["z", "w"])], []).length, sg._instance())
    kb = E.udf_for(eng625.busy).kernel(["int"])
    kb.server = capped(kb)
    observe("kernel:batch", "real:fuel-per-row-1000", "fuel",
            lambda: run_batch(kb.server, kb.batch, [L.from_pylist("x", L.INT64, [1, 2])], [],
                              fuel_per_row=1000).length,
            kb.server._instance())
    observe("kernel:batch", "real:after", "none",
            lambda: run_batch(kb.server, kb.batch, [L.from_pylist("x", L.INT64, [1, 2])], []).length,
            kb.server._instance())
    kr = E.udf_for(eng625.erec).kernel(["int"])
    sr = capped(kr)
    observe("kernel:batch", "real:stack-overflow", "trap",
            lambda: run_batch(sr, kr.batch, [L.from_pylist("x", L.INT64, [10 ** 7, 1])], []).length, sr._instance())
    return [r for r in rows if r is not None]


# ------------------------------------------------------------------------------------------------ the linked units
UNITS = REPO / "crates" / "pyths_codegen_wasm" / "src" / "crm" / "blob"


def units() -> list[dict]:
    """The CRM / NUM / UCD units linked into emitted modules: each must have NO allocation path of its own (no function
    import, so no `__alloc`; no `memory.grow`), so every allocation its callers make is a row above. `memory.grow` is
    read from the disassembly (binaryen's `wasm-dis`) when it is on PATH; else it is reported as not checked."""
    import shutil
    import subprocess

    import wasmtime as wt

    eng = wt.Engine()
    dis = shutil.which("wasm-dis")
    out = []
    for f in sorted(UNITS.glob("*.wasm")):
        m = wt.Module(eng, f.read_bytes())
        imports = [(i.module, i.name, type(i.type).__name__) for i in m.imports]
        grow = None
        if dis:
            text = subprocess.run([dis, str(f)], capture_output=True, text=True, timeout=120).stdout
            grow = text.count("memory.grow")
        out.append({"unit": f.name, "func_imports": sum(1 for i in imports if i[2] == "FuncType"),
                    "imports": imports, "memory_grow": grow})
    return out


# ------------------------------------------------------------------------------------------------ the judge
def _expected(path: str, cause: str) -> str | None:
    if cause == "none":
        return "value"
    fam = path if path in ("host:batch", "kernel:batch") else path.split(":")[0]
    return CAUSE_OUTCOME[(fam, cause)]


def _matches(row: dict, want: str) -> bool:
    kind, msg = row["kind"], row.get("message") or ""
    if want == "value":
        return kind == "value"
    if want == "FuelExhausted":
        return kind == "FuelExhausted" and "fuel budget" in msg
    if want == "SandboxViolation:memory.grow refused":
        return kind == "SandboxViolation" and msg.endswith(": memory.grow refused") and row["cause_type"] is None \
            and row["context_type"] is None
    if want == "SandboxViolation:trap":
        return kind == "SandboxViolation" and not msg.endswith("memory.grow refused") and row["cause_type"] == "Trap"
    if want.startswith("Trap"):
        code = want.split(":", 1)[1] if ":" in want else None
        return kind == "Trap" and (code is None or row.get("trap_code") == code) and \
            (code is not None or row.get("trap_code") != "OUT_OF_FUEL")
    if want == "BatchOutOfMemory":
        return kind == "BatchOutOfMemory" and msg.startswith("allocating ")
    if want == "MemoryError":
        return kind == "MemoryError" and row.get("exact_memoryerror") is True
    if want == "WasmTrap":
        return kind == "WasmTrap"
    if want == "WasmEngineRefusal:single row":
        return kind == "WasmEngineRefusal" and "a single row does not fit the sandbox memory" in msg
    raise AssertionError(want)


def judge(head: list[dict], base: list[dict] | None) -> dict:
    keyed_base = {}
    for r in base or []:
        keyed_base.setdefault((r["path"], r["variant"]), []).append(r)
    seen: dict = {}
    out = {"rows": 0, "red": [], "misclassified": 0, "stale": 0, "base_rows": 0, "as_base": 0, "differs": []}
    for r in head:
        key = (r["path"], r["variant"])
        idx = seen.get(key, 0)
        seen[key] = idx + 1
        out["rows"] += 1
        want = _expected(r["path"], r["cause"])
        ok = _matches(r, want)
        if not ok:
            out["misclassified"] += 1
            out["red"].append(f"{key}: want {want}, got {r}")
        if r["cause"] == "memory" and r.get("frames_pinned"):
            out["red"].append(f"{key}: a memory failure leaves {r['frames_pinned']} caller frame(s) alive (a cycle)")
        if r.get("stale_cause"):
            out["stale"] += 1
            out["red"].append(f"{key}: OVF_HEAP_EXHAUSTED left set after the failing exit")
        b = keyed_base.get(key, [])
        if idx < len(b):
            out["base_rows"] += 1
            # `frames_pinned` is compared as pinned-or-not: a new helper frame on a path the base already pins adds
            # one to the count without changing the property
            strip = lambda d: {k: (bool(v) if k == "frames_pinned" else v) for k, v in d.items()  # noqa: E731
                               if k not in ("stale_cause",)}
            if strip(b[idx]) == strip(r):
                out["as_base"] += 1
            else:
                why = intended(b[idx], r)
                out["differs"].append({"key": key, "class": why or "REGRESSION", "base": b[idx], "head": r})
                if why is None:
                    out["red"].append(f"{key}: REGRESSION vs the base: {b[idx]} -> {r}")
    out["intended"] = sum(1 for d in out["differs"] if d["class"] != "REGRESSION")
    out["regressions"] = sum(1 for d in out["differs"] if d["class"] == "REGRESSION")
    return out


def intended(base: dict, head: dict) -> str | None:
    """Why a row may differ from the base, computed from the two outcomes (None: a regression).
    - the base build has no heap-exhausted cause: the signal pair `__ovf == 4` + `unreachable` means nothing to it
      (it leaves the cause set, `stale_cause`), so head's row is judged by the cause table alone;
    - inside a kernel the base reported a refused grow as the wrong kind (an out-of-bounds trap at the first write
      past the memory); head raises CPython's `MemoryError()`."""
    if head["cause"] == "memory" and head["variant"].startswith("inject:cause4") and base.get("stale_cause"):
        return "intended: the base has no heap-exhausted cause (the signal pair is new)"
    if head["path"].startswith("kernel") and head["cause"] == "memory" and base["kind"] == "WasmTrap" \
            and "MEMORY_OUT_OF_BOUNDS" in (base.get("message") or "") and head["kind"] == "MemoryError":
        return "intended: an out-of-bounds trap on a refused grow becomes CPython's MemoryError()"
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="append", default=[], help="name=<pyths>:<tree> (first: under test)")
    ap.add_argument("--child", nargs=3, metavar=("TREE", "PYTHS", "WORK"))
    ap.add_argument("--json", type=Path, help="write the rows and the verdict here")
    a = ap.parse_args()
    if a.child:
        print(json.dumps(_child(Path(a.child[0]), Path(a.child[1]), Path(a.child[2]))))
        return 0
    sys.path.insert(0, str(REPO / "tests" / "conformance"))
    import spawn

    results = {}
    for spec in a.build:
        name, rest = spec.split("=", 1)
        pyths, tree = spawn.split_build_paths(rest, 1)  # a Windows drive colon is not the separator (winfix1 M1)
        with tempfile.TemporaryDirectory(prefix=f"alloc625_{name}_") as work:
            rc, out, err = spawn.run_capped([sys.executable, str(Path(__file__).resolve()), "--child", tree, pyths,
                                             work], timeout=1800, limit=CAP_BYTES, env=dict(os.environ))
        if rc != 0:
            print(f"{name}: child failed rc={rc}\n{err[-4000:]}")
            return 2
        results[name] = json.loads(out.strip().splitlines()[-1])
    names = list(results)
    head = results[names[0]]
    base = results[names[1]] if len(names) > 1 else None
    v = judge(head, base)
    us = units()
    bad_units = [u["unit"] for u in us if u["func_imports"] or u["memory_grow"]]
    unchecked = sum(1 for u in us if u["memory_grow"] is None)
    units_line = (f"  linked units {len(us)}: with a function import {sum(1 for u in us if u['func_imports'])}, "
                  f"with memory.grow {sum(1 for u in us if u['memory_grow'])}"
                  + (f" ({unchecked} not disassembled)" if unchecked else ""))
    if not us or bad_units:
        v["red"].append(f"linked units with an allocation path of their own (or none found): {bad_units or 'none'}")
    paths = sorted({r["path"] for r in head})
    causes = sorted({r["cause"] for r in head if r["cause"] != "none"})
    cells = sorted({(r["path"], r["cause"]) for r in head if r["cause"] != "none"})
    print(f"alloc-cause rows {v['rows']} | paths {len(paths)} x causes {len(causes)} = {len(cells)} cells "
          f"(of {len(paths) * len(causes)}) | misclassified {v['misclassified']} | stale cause {v['stale']} | red "
          f"{len(v['red'])} " + (f"| as {names[1]} {v['as_base']}/{v['base_rows']}, intended {v['intended']}, "
                                  f"regressions {v['regressions']}" if base is not None else ""))
    print(units_line)
    for p in paths:
        print(f"  {p:14} " + "  ".join(f"{c}:{sum(1 for r in head if r['path'] == p and r['cause'] == c)}"
                                         for c in causes + ["none"]))
    for line in v["red"]:
        print("  RED", line)
    for d in v["differs"]:
        b, h = d["base"], d["head"]
        print(f"  DIFFERS {d['key']}: {d['class']}: {b['kind']} {(b.get('message') or b.get('trap_code') or '')[:90]!r}"
              f" -> {h['kind']} {(h.get('message') or h.get('trap_code') or '')[:90]!r}")
    if a.json:
        a.json.write_text(json.dumps({"verdict": v, "builds": results}, indent=1), encoding="utf-8")
    return 1 if v["red"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
