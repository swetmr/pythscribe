"""A.4 A4-R shipped-path legs (spec 22-10-26-lib-a4-string-subset, plan A4-R exit; validation V-A4-1..V-A4-5).

One `.ps` module (several `@wasm` string functions, so calls between them are real `$body` calls) is compiled by the
SHIPPED `pyths compile --target js+wasm` (or the test-faults build with `--test-fault NAME`) and driven on:

  pip     the pip runtime's wasmtime host (`pythscribe.runtime.ServerKernel`, `_Instance.call`): a pip `@wasm`
          kernel source is ONE def, so the multi-function module is loaded directly (build plan B-10); the
          single-def kernels also run through the decorator in the A4-0 harness's wasmtime leg
  glue    the emitted npm glue on node (its JS twin, settleCall, the strict codec)
  shim    `pythscribe/ffi/list_buffer.mjs` (or a patched copy) on node: the browser shim's `call`
  chrome  the same shim in Playwright Chromium (PENDING when Chromium is not installed); Firefox / WebKit are
          reported PENDING by name when absent (nothing is installed)

Strings cross every leg as code-point arrays, so a lone surrogate, NUL and U+FEFF survive the harness itself.
Every child goes through the ONE capped spawner (`_a4legs.run` -> tests/conformance/spawn.run_capped).
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4legs as L  # noqa: E402

REPO = L.REPO
SHIM = REPO / "pythscribe" / "ffi" / "list_buffer.mjs"
SHIM_COPIES = {
    "ffi": SHIM,
    "streamlit": REPO / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
    "gradio-frontend": REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
}
CHUNK_DIR = REPO / "pythscribe" / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component"
CODEC_SRC = REPO / "crates" / "pyths_codegen_wasm" / "src" / "str_codec.js"
CODEC_BEGIN = "// <pyths-str-codec:begin>"
CODEC_END = "// <pyths-str-codec:end>"
_EXE = ".exe" if os.name == "nt" else ""


def tf_pyths() -> str | None:
    """The `--features pyths_cli/test-faults` build (PYTHSCRIBE_PYTHS_TEST_FAULTS, else target/test-faults)."""
    c = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(REPO / "target" / "test-faults" / "release" / f"pyths{_EXE}")
    return c if Path(c).is_file() else None


def codec_region(text: str) -> str:
    text = text.replace("\r\n", "\n")
    if text.count(CODEC_BEGIN) != 1 or text.count(CODEC_END) != 1:
        raise ValueError("expected exactly one str-codec marker pair")
    return text[text.index(CODEC_BEGIN): text.index(CODEC_END) + len(CODEC_END)]


def chunk() -> Path:
    cs = sorted(CHUNK_DIR.glob("list_buffer-*.js"))
    assert len(cs) == 1, cs
    return cs[0]


# ------------------------------------------------------------------------------------------------- compile
def compile_module(src: str, work: Path, *, fault: str | None = None, target: str = "js+wasm",
                   pyths: str | None = None) -> tuple[int, str, Path]:
    """Compile `src` (`k.ps`) into `work`; returns (rc, log, work). The compiler's own wasm-opt is OFF."""
    work.mkdir(parents=True, exist_ok=True)
    ps = work / "k.ps"
    ps.write_text(src, encoding="utf-8", newline="\n")
    exe = pyths or (tf_pyths() if fault else L.pyths_bin())
    if exe is None:
        raise RuntimeError("no pyths compiler (PYTHSCRIBE_PYTHS / the test-faults build)")
    env = os.environ | {"PYTHS_NO_CACHE": "1", "PYTHS_WASM_OPT": str((work / ".no-wasm-opt").resolve())}
    cmd = [exe] + (["--test-fault", fault] if fault else []) + ["compile", str(ps), "--target", target, "-o",
                                                                 str(work / "k.js"), "--no-dts", "--quiet"]
    rc, out, err = L.run(cmd, cwd=work, env=env)
    log = L._ANSI.sub("", out + err)
    if rc == 0:
        for f in ("k.js", "k.glue.js"):
            if (work / f).is_file():
                L.rewire(work / f)
    return rc, log, work


# ------------------------------------------------------------------------------------------------- encoding
def enc(v):
    if v is None:
        return ["n"]
    if isinstance(v, bool):
        return ["b", v]
    if isinstance(v, int):
        return ["i", str(v)]
    if isinstance(v, str):
        return ["s", [ord(c) for c in v]]
    raise TypeError(v)


def dec(x):
    tag = x[0]
    if tag == "ok":
        return ("ok", dec(x[1]))
    if tag == "err":
        return ("err", x[1], "".join(map(chr, x[2])) if len(x) > 2 else "")
    if tag == "s":
        return "".join(map(chr, x[1]))
    if tag == "n":
        return None
    if tag == "b":
        return bool(x[1])
    if tag == "i":
        return int(x[1])
    raise ValueError(x)


_JS_COMMON = r'''
const S = (cps) => String.fromCodePoint(...cps);
const arg = (a) => (a[0] === "s" ? S(a[1]) : a[0] === "i" ? Number(a[1]) : a[0] === "b" ? a[1] : null);
const enc = (x) => {
  if (x === null || x === undefined) return ["n"];
  if (typeof x === "boolean") return ["b", x];
  if (typeof x === "bigint") return ["i", x.toString()];
  if (typeof x === "number") return ["i", String(x)];
  if (typeof x === "string") { const cps = []; for (let i = 0; i < x.length; i++) cps.push(x.charCodeAt(i)); return ["u", cps]; }
  return ["r", String(x)];
};
const errOf = (e) => { const m = String((e && e.message) || ""); const cps = []; for (let i = 0; i < m.length; i++) cps.push(m.charCodeAt(i)); return ["err", (e && (e.__pyname__ || e.name)) || "Error", cps]; };
'''


def _js_dec(x):
    # JS strings come back as UTF-16 code UNITS (so a lone surrogate survives); re-pair them in Python
    if x[0] == "u":
        b = b"".join(struct.pack("<H", u) for u in x[1])
        return b.decode("utf-16-le", errors="surrogatepass")
    if x[0] == "err":
        return ("err", x[1], "".join(map(chr, x[2])))
    return dec(x)


def _js_out(x):
    if x[0] == "ok":
        return ("ok", _js_dec(x[1]))
    if x[0] == "err":
        return ("err", x[1], "".join(map(chr, x[2])))
    raise ValueError(x)


def node_glue(work: Path, calls: list) -> list:
    """Call the emitted glue's exports on node: calls = [(fn, [args...])]."""
    drv = work / "glue_drv.mjs"
    drv.write_text(_JS_COMMON + r'''
const [entry, callsPath] = process.argv.slice(2);
const fs = await import("node:fs");
const { pathToFileURL } = await import("node:url");
const calls = JSON.parse(fs.readFileSync(callsPath, "utf8"));
let mod;
try { mod = await import(pathToFileURL(entry).href); }
catch (e) { console.log("A4R:" + JSON.stringify(calls.map(() => errOf(e)))); process.exit(0); }
const out = [];
for (const [fn, args] of calls) {
  try { out.push(["ok", enc(mod[fn](...args.map(arg)))]); } catch (e) { out.push(errOf(e)); }
}
console.log("A4R:" + JSON.stringify(out));
''', encoding="utf-8", newline="\n")
    cf = work / "glue_calls.json"
    cf.write_text(json.dumps([[f, [enc(a) for a in args]] for f, args in calls]), encoding="utf-8")
    rc, out, err = L.run([L.node_bin(), str(drv), str(work / "k.js"), str(cf)], cwd=work)
    return [_js_out(o) for o in _a4r_line(out, err, rc)]


def node_shim(work: Path, calls: list, *, shim_text: str | None = None, wasm: Path | None = None) -> list:
    """Call through the browser shim (`call(kernel, fn, paramTypes, args, {returnType})`) on node; calls =
    [(fn, [param types], return type, [args...])]. `shim_text` serves a patched copy (a host mutant)."""
    sh = work / "shim_under_test.mjs"
    sh.write_text(shim_text if shim_text is not None else SHIM.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    drv = work / "shim_drv.mjs"
    drv.write_text(_JS_COMMON + r'''
const [shimPath, wasmPath, callsPath] = process.argv.slice(2);
const fs = await import("node:fs");
const { pathToFileURL } = await import("node:url");
const ffi = await import(pathToFileURL(shimPath).href);
const calls = JSON.parse(fs.readFileSync(callsPath, "utf8"));
const out = [];
let k;
try { k = await ffi.instantiate(new Uint8Array(fs.readFileSync(wasmPath))); }
catch (e) { console.log("A4R:" + JSON.stringify(calls.map(() => errOf(e)))); process.exit(0); }
for (const [fn, types, ret, args] of calls) {
  try { out.push(["ok", enc(ffi.call(k, fn, types, args.map(arg), { returnType: ret }).value)]); } catch (e) { out.push(errOf(e)); }
}
console.log("A4R:" + JSON.stringify(out));
''', encoding="utf-8", newline="\n")
    cf = work / "shim_calls.json"
    cf.write_text(json.dumps([[f, t, r, [enc(a) for a in args]] for f, t, r, args in calls]), encoding="utf-8")
    rc, out, err = L.run([L.node_bin(), str(drv), str(sh), str(wasm or (work / "k.wasm")), str(cf)], cwd=work)
    return [_js_out(o) for o in _a4r_line(out, err, rc)]


PIP_DRIVER = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from pythscribe.runtime import ServerKernel
calls = json.loads(open(sys.argv[3], encoding="utf-8").read())


def arg(a):
    t = a[0]
    return ("".join(map(chr, a[1])) if t == "s" else int(a[1]) if t == "i" else bool(a[1]) if t == "b" else None)


def enc(x):
    if x is None:
        return ["n"]
    if isinstance(x, bool):
        return ["b", x]
    if isinstance(x, int):
        return ["i", str(x)]
    if isinstance(x, str):
        return ["s", [ord(c) for c in x]]
    return ["r", repr(x)]


out = []
try:
    k = ServerKernel.from_wasm(sys.argv[2])
except Exception as e:
    print("A4R:" + json.dumps([["err", type(e).__name__, [ord(c) for c in str(e)]]] * len(calls)))
    raise SystemExit(0)
inst = None
for fn, types, ret, args in calls:
    try:
        out.append(["ok", enc(k.call(fn, types, [arg(a) for a in args], return_type=ret).value)])
    except Exception as e:
        out.append(["err", type(e).__name__, [ord(c) for c in str(e)]])
print("A4R:" + json.dumps(out))
'''


def pip_kernel(work: Path, calls: list, *, wasm: Path | None = None, fault: str | None = None) -> list:
    """Call through the pip runtime's wasmtime host (ONE `ServerKernel`, so successive calls reuse one instance
    per thread: the two-call witness); `fault` sets PYTHSCRIBE_TEST_FAULT (a pip-side mutant)."""
    drv = work / "pip_drv.py"
    drv.write_text(PIP_DRIVER, encoding="utf-8", newline="\n")
    cf = work / "pip_calls.json"
    cf.write_text(json.dumps([[f, t, r, [enc(a) for a in args]] for f, t, r, args in calls]), encoding="utf-8")
    env = os.environ | {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    env.pop("PYTHSCRIBE_TEST_FAULT", None)
    if fault:
        env["PYTHSCRIBE_TEST_FAULT"] = fault
    rc, out, err = L.run([sys.executable, str(drv), str(REPO), str(wasm or (work / "k.wasm")), str(cf)], cwd=work, env=env)
    return [dec(o) for o in _a4r_line(out, err, rc)]


def _a4r_line(out: str, err: str, rc: int):
    for ln in reversed(out.splitlines()):
        if ln.startswith("A4R:"):
            return json.loads(ln[4:])
    raise RuntimeError(f"no A4R line (rc={rc}): {(err or out)[-1500:]}")


def cpython(src: str, calls: list, work: Path) -> list:
    """CPython 3.14.7 (the oracle) on the SAME module text (the `@wasm` decorators dropped)."""
    cmd, why = L.oracle_command()
    if cmd is None:
        raise RuntimeError(why)
    body = "\n".join(ln for ln in src.splitlines() if ln.strip() != "@wasm")
    prog = PIP_ORACLE.replace("#BODY#", body)
    py = work / "oracle.py"
    py.write_text(prog, encoding="utf-8", newline="\n")
    cf = work / "oracle_calls.json"
    cf.write_text(json.dumps([[f, [enc(a) for a in args]] for f, args in calls]), encoding="utf-8")
    rc, out, err = L.run([*cmd, "-I", str(py), str(cf)], cwd=work, env=L.oracle_env(), oracle=True)
    return [dec(o) for o in _a4r_line(out, err, rc)]


PIP_ORACLE = r'''
import json, sys
#BODY#


def arg(a):
    t = a[0]
    return ("".join(map(chr, a[1])) if t == "s" else int(a[1]) if t == "i" else bool(a[1]) if t == "b" else None)


def enc(x):
    if x is None:
        return ["n"]
    if isinstance(x, bool):
        return ["b", x]
    if isinstance(x, int):
        return ["i", str(x)]
    if isinstance(x, str):
        return ["s", [ord(c) for c in x]]
    return ["r", repr(x)]


out = []
for fn, args in json.loads(open(sys.argv[1], encoding="utf-8").read()):
    try:
        out.append(["ok", enc(globals()[fn](*[arg(a) for a in args]))])
    except Exception as e:
        out.append(["err", type(e).__name__, [ord(c) for c in str(e)]])
print("A4R:" + json.dumps(out))
'''


# ------------------------------------------------------------------------------------------------- the section
def replace_abi_section(wasm: bytes, patch) -> bytes:
    """`wasm` with its `pyths.abi` section replaced by `patch(parsed_json) -> json` (a host-mutant fixture)."""
    from pythscribe.runtime import abi as A

    def leb(b, i):
        r = s = 0
        while True:
            x = b[i]
            i += 1
            r |= (x & 0x7F) << s
            if not x & 0x80:
                return r, i
            s += 7
    out = bytearray(wasm[:8])
    i = 8
    payload = None
    while i < len(wasm):
        sid = wasm[i]
        size, j = leb(wasm, i + 1)
        end = j + size
        if sid == 0:
            n, k = leb(wasm, j)
            if wasm[k:k + n] == b"pyths.abi":
                payload = json.loads(wasm[k + n:end])
                i = end
                continue
        out += wasm[i:end]
        i = end
    assert payload is not None, "no pyths.abi section"
    out += A.encode_custom_section("pyths.abi", json.dumps(patch(payload), separators=(",", ":")).encode("utf-8"))
    return bytes(out)


def copy_tree_for_chunk(root: Path) -> Path:
    for f in CHUNK_DIR.iterdir():
        if f.is_file():
            shutil.copy(f, root / f.name)
    return root / chunk().name
