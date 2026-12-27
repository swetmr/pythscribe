"""#493a A-M3b — the shared SHIPPED-path lanes of the A3 table tests (SPOTs, controls, the V2 PBT).

One compile authority (`pyths compile`, optionally `--test-fault`), one CPython oracle, one
comparator (`same_repr`, validation V2.4) and four lanes:

* `pip`    — the `@wasm` decorator path (compile-on-first-call -> wasmtime -> `ServerKernel.call`);
* `direct` — the same wasmtime `ServerKernel` on the `.wasm` the CLI emits (no decorator);
* `glue`   — the js+wasm glue under node (the twin reroute on channel O / a trap);
* `cpython`— the oracle: the same source executed by the interpreter running the test.

An outcome is `("ok", value)` or `("err", class name, channel)`, where `channel` is the pip
exception's `.wasm_channel` (`"O"`, `"R"`) or `"E"` (`.wasm_err_code`) or `None`.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import struct
import subprocess
from pathlib import Path

from conftest import REPO, gate
from _jit_cache import new_jit_cache  # THE JIT cache root authority (PYTHSCRIBE_CACHE; short, refused past 80)
from _fmod_nan import bits  # a float's IEEE bits

RUNTIME_DIR = REPO / "runtime"


def same_repr(a, b) -> bool:
    """THE value judge of the #493 suites (V2.4): the same Python type AND value; a float by its IEEE bits (a NaN's
    sign, payload and quiet bit, a zero's sign), where CPython's bits are the expectation; a list element by
    element."""
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        return bits(a) == bits(b)
    if isinstance(a, list):
        return len(a) == len(b) and all(same_repr(x, y) for x, y in zip(a, b))
    return a == b


def pyths() -> Path:
    from pythscribe.build import BuildError, find_pyths

    try:
        return Path(find_pyths())
    except BuildError as e:  # a missing compiler is a FAIL, never a skip
        gate(False, f"pyths compiler required ({e})")
        raise


def tf_pyths() -> Path:
    """The `--features pyths_cli/test-faults` build: REQUIRED for the shipped-path RED controls."""
    cand = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(cand).is_file(), f"the test-faults pyths is a REQUIRED oracle for the RED controls: {cand}")
    return Path(cand)


def compile_to(pyths_bin: Path, src: str, work: Path, stem: str, target: str,
               fault: str | None = None, extra: list[str] | None = None) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    p = work / f"{stem}.ps"
    p.write_text(src, encoding="utf-8")
    out = work / (f"{stem}.wasm" if target == "wasm" else f"{stem}.js")
    cmd = ([str(pyths_bin)] + (["--test-fault", fault] if fault else [])
           + ["compile", str(p), "--target", target, "-o", str(out)] + (extra or []))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, f"{stem} ({target}, fault={fault}): {r.stderr[-1200:]}"
    return out


def numrepr_trace(pyths_bin: Path, src: str, work: Path, stem: str, fault: str | None = None) -> list[dict]:
    """`pyths compile --emit-numrepr-trace`: the AST-node -> cell-id map of every admitted function."""
    work.mkdir(parents=True, exist_ok=True)
    p = work / f"{stem}.ps"
    p.write_text(src, encoding="utf-8")
    cmd = [str(pyths_bin)] + (["--test-fault", fault] if fault else []) + ["compile", str(p), "--emit-numrepr-trace"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-1200:]
    return json.loads(r.stdout.strip().splitlines()[-1])["cells"]


def numrepr_table(pyths_bin: Path, fmt: str = "json", fault: str | None = None) -> str:
    cmd = [str(pyths_bin)] + (["--test-fault", fault] if fault else []) + ["numrepr-table", "--format", fmt]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _classify_exc(e: BaseException):
    ch = getattr(e, "wasm_channel", None)
    if ch is None and getattr(e, "wasm_err_code", None):
        ch = "E"
    return ("err", type(e).__name__, ch)


def cpython(src: str, fn: str, args: list):
    ns: dict = {}
    exec(compile(src, "<oracle>", "exec"), ns)  # noqa: S102 -- the CPython oracle of the same source
    a = [list(x) if isinstance(x, list) else x for x in args]
    try:
        return ("ok", ns[fn](*a)), a
    except Exception as e:  # noqa: BLE001 -- the exception CLASS is the datum
        return ("err", type(e).__name__, None), a


def run_direct(wasm: Path, fn: str, ptypes: list[str], rtype: str, args: list, fault_env: str | None = None):
    from pythscribe.runtime import FuelExhausted, Sandbox, ServerKernel

    k = ServerKernel.from_wasm(wasm, name=wasm.stem, sandbox=Sandbox(fuel=50_000_000))
    if fn not in k.exports:
        return ("refused",), args
    a = [list(x) if isinstance(x, list) else x for x in args]
    rb = [i for i, t in enumerate(ptypes) if t.startswith("list")]
    old = os.environ.get("PYTHSCRIBE_TEST_FAULT")
    if fault_env:
        os.environ["PYTHSCRIBE_TEST_FAULT"] = fault_env
    try:
        r = k.call(fn, ptypes, a, read_back=rb, return_type=rtype)
        return ("ok", None if rtype == "None" else r.value), a
    except FuelExhausted:
        return ("err", "FuelExhausted", None), a
    except Exception as e:  # noqa: BLE001
        return _classify_exc(e), a
    finally:
        if fault_env:
            if old is None:
                os.environ.pop("PYTHSCRIBE_TEST_FAULT", None)
            else:
                os.environ["PYTHSCRIBE_TEST_FAULT"] = old


_NODE_DRV = r"""
import { readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
const spec = JSON.parse(await readFile(process.argv[2], "utf8"));
const mod = await import(pathToFileURL(spec.module).href);
const bitsOf = (f) => { const d = new DataView(new ArrayBuffer(8)); d.setFloat64(0, f); return d.getBigUint64(0).toString(16).padStart(16, "0"); };
const ofBits = (h) => { const d = new DataView(new ArrayBuffer(8)); d.setBigUint64(0, BigInt("0x" + h)); return d.getFloat64(0); };
const enc = (v) => {
  if (v === undefined || v === null) return {t: "None"};
  if (typeof v === "boolean") return {t: "bool", v};
  if (typeof v === "bigint") return {t: "int", v: v.toString()};
  if (v != null && v.__pyfloat__ === true) { const f = v.valueOf(); return {t: "float", v: Object.is(f, -0) ? "-0" : String(f), b: bitsOf(f)}; }
  if (typeof v === "number") return {t: "num", v: Object.is(v, -0) ? "-0" : String(v), b: bitsOf(v)};
  if (Array.isArray(v)) return {t: "list", v: v.map(enc)};
  return {t: typeof v, v: String(v)};
};
const dec = (a) => a.t === "big" ? BigInt(a.v) : a.t === "f" ? ofBits(a.b) : a.v;
const out = [];
for (const call of spec.calls) {
  const args = call.map(dec);
  try { const v = mod[spec.fn](...args); out.push({ok: true, v: enc(v), args: args.map(enc)}); }
  catch (e) { out.push({ok: false, name: e && e.name, msg: String(e && e.message), args: args.map(enc)}); }
}
process.stdout.write(JSON.stringify(out));
"""


def _enc_arg(x):
    if isinstance(x, bool):
        return {"t": "v", "v": x}
    if isinstance(x, int):
        return {"t": "big", "v": str(x)} if abs(x) > 2**53 else {"t": "v", "v": x}
    if isinstance(x, float):  # by its IEEE bits: a NaN's sign and payload cross too
        return {"t": "f", "b": f"{bits(x):016x}"}
    if isinstance(x, list):
        return {"t": "v", "v": x}
    return {"t": "v", "v": x}


def _dec_val(o: dict, rtype: str):
    t, v = o["t"], o.get("v")
    if t == "None":
        return None
    if t == "bool":
        return v
    if t == "int":
        return int(v)
    if t in ("num", "float"):
        f = struct.unpack(">d", bytes.fromhex(o["b"]))[0]  # by its IEEE bits (a NaN's sign kept)
        if t == "float" or rtype == "float" or not math.isfinite(f) or f != int(f):
            return f  # a #451 boxed float, a float slot, or a non-integral JS number is a float
        if rtype == "bool":
            return bool(f)
        return int(f)
    return v


def run_glue_many(js: Path, fn: str, rtype: str, calls: list[list], timeout: int = 120):
    """The js+wasm glue under node, one process for many calls of `fn`. A JS error's `name` is the
    exception class (`OverflowError`, `PythscribeRefused`, `ZeroDivisionError`, ...)."""
    gate(shutil.which("node") is not None, "node is REQUIRED for the glue lane")
    d = js.parent
    nm = d / "node_modules" / "pyths-runtime"
    if not nm.exists():
        shutil.copytree(RUNTIME_DIR, nm, ignore=shutil.ignore_patterns("node_modules", "test", "tests"))
    (d / "_drv.mjs").write_text(_NODE_DRV, encoding="utf-8")
    spec = d / f"_spec_{fn}.json"
    spec.write_text(json.dumps({"module": str(js), "fn": fn, "calls": [[_enc_arg(a) for a in c] for c in calls]}),
                    encoding="utf-8")
    p = subprocess.run([shutil.which("node"), "--no-warnings", str(d / "_drv.mjs"), str(spec)],
                       capture_output=True, text=True, cwd=str(d), timeout=timeout)
    assert p.returncode == 0, p.stderr[-1200:]
    out = []
    for o in json.loads(p.stdout):
        if o["ok"]:
            out.append(("ok", _dec_val(o["v"], rtype)))
        else:
            out.append(("err", o["name"], None))
    return out


def run_pip(src: str, fn: str, args: list, work: Path, stem: str, pyths_bin: Path | None = None):
    """The `@wasm` decorator path on `fn` (every other def of `src` stays a plain module function).
    Returns (outcome, lane) with lane `server` (the kernel ran: `python_calls` +0) or `python`."""
    from conftest import import_module_from
    from pythscribe import binding_of

    work.mkdir(parents=True, exist_ok=True)
    body = "from pythscribe import wasm\n" + src.replace(f"def {fn}(", f"@wasm\ndef {fn}(", 1)
    p = work / f"{stem}.py"
    p.write_text(body, encoding="utf-8")
    keys = ("PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_CACHE", "PYTHSCRIBE_PYTHS")
    old = {k: os.environ.get(k) for k in keys}
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    os.environ["PYTHSCRIBE_CACHE"] = str(new_jit_cache("njc"))
    if pyths_bin is not None:
        os.environ["PYTHSCRIBE_PYTHS"] = str(pyths_bin)
    try:
        m = import_module_from(p, f"m3b_{stem}")
        b = binding_of(getattr(m, fn))
        b.ensure_compiled()
        a = [list(x) if isinstance(x, list) else x for x in args]
        py0 = b.python_calls
        try:
            res = ("ok", getattr(m, fn)(*a))
        except Exception as e:  # noqa: BLE001
            res = _classify_exc(e)
        lane = "python" if b.python_calls - py0 else ("server" if b.mode == "server" else "python")
        return res, lane, a
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def same_outcome(got, want) -> bool:
    """CPython's value under `same_repr`, or the same exception class (channel ignored)."""
    if got[0] != want[0]:
        return False
    if got[0] == "ok":
        return same_repr(got[1], want[1])
    return got[1] == want[1]
