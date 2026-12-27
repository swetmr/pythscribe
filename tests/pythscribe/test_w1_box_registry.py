"""W1 r10/r11 (Codex r9 B1, r10 B2; plans/RCA_W1.md sections 9, 10): THE float-box checker registry, the trusted brand.

A boundary admits a non-primitive `list[float]` element only if a REGISTERED class checker attests it (r11: each box
class declares `#pyFloatBrand;` and registers `static __pyIsBox(o) { return #pyFloatBrand in o; }` once, at load; no
shared superclass, no per-box call; `#x in o` runs no user trap and reads no property). This file pins the producer side, which the sweep (`_w1_sweep.py`, the
admit/refuse axis) cannot see from the shim alone:

  * ONE helper, verbatim at every site: the source `crates/pyths_codegen_wasm/src/float_box_registry.js` (bridge.rs
    `include_str!`s it into every glue that boxes an f64), both runtime copies' `operators.js` (`runtime/src`, which the
    compiler embeds, and the wheel's vendored payload `pythscribe/_runtime/pyths-runtime/src`), and the three
    `list_buffer.mjs` copies; the built Gradio chunk carries the key and the lookup.
  * Every float-box class at the source producer sites declares the brand and registers its checker (the whole-tree
    inventory, found by scanning, is `test_w1_box_producers.py`); the shims make no box.
  * End to end under node: the runtime's real `PyFloat` (and `__pyF`, a subclass) and a freshly compiled glue's real
    `__PyFloatW` (a boxed integer-valued f64 return) are ADMITTED by the shim, bit-exactly; the Codex r9 witness is
    REFUSED with zero trap calls.
Paired controls (each RED): the runtime's registration dropped (its boxes refused); a hostile registry slot on
globalThis (an accessor: never called, a module-private registry is used, other modules' boxes refused loudly); a
look-alike checker offered to the registry (ignored: a Number wrapper stays refused, the look-alike is never called).
"""
from __future__ import annotations

import json
import re
import subprocess
import textwrap
from pathlib import Path

import _w1_hosts as H

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / "crates" / "pyths_codegen_wasm" / "src" / "float_box_registry.js"
RUNTIMES = [REPO / "runtime" / "src" / "operators.js", REPO / "pythscribe" / "_runtime" / "pyths-runtime" / "src" / "operators.js"]
BEGIN, END = "// <pyths-float-box-registry:begin>\n", "// <pyths-float-box-registry:end>\n"
KEY = 'Symbol.for("pythscribe.float-box-checkers/2")'


def block(text: str) -> str:
    a = text.index(BEGIN)
    return text[a:text.index(END, a) + len(END)]


# sweep18b A56: excm46h (04195de2a) routes EVERY invocation inside the runtime through the trusted call primitive
# (`__pyFnCall(__pyExcHost(f), this, ...)`); the shims and the glue have no such primitive. The runtime copies are the
# source with exactly that one rewrite of the checker call, the other sites stay verbatim.
CHECK_CALL = ("checks[i](x) === true", "__pyFnCall(__pyExcHost(checks[i]), checks, x) === true")


def runtime_form(src: str) -> str:
    assert src.count(CHECK_CALL[0]) == 1, "the registry's checker call moved: re-derive CHECK_CALL"
    return src.replace(*CHECK_CALL)


def sites() -> list[Path]:
    return RUNTIMES + list(H.SHIM_COPIES.values())


def test_one_helper_verbatim_at_every_site():
    src = SOURCE.read_text(encoding="utf-8")
    assert src.startswith(BEGIN) and src.endswith(END) and src.count(KEY) == 1
    for p in sites():
        t = p.read_text(encoding="utf-8")
        assert t.count(BEGIN) == 1 and block(t) == (runtime_form(src) if p in RUNTIMES else src), p
    assert 'include_str!("float_box_registry.js")' in (REPO / "crates" / "pyths_codegen_wasm" / "src" / "bridge.rs").read_text()
    chunk, _alias = H.gradio_chunk()
    c = chunk.read_text(encoding="utf-8")
    assert c.count("pythscribe.float-box-checkers/2") == 1 and "__pyFloatBoxRegistry(o) === true" in c, chunk
    assert "float-box-registry/1" not in c and "__pyFloatBoxBase" not in c, chunk


def test_every_source_box_class_declares_the_brand_and_registers_once():
    """r11: the source producers (both runtime copies, the emitter) declare the private brand IN the class, with no
    extra superclass and no constructor, and register the checker once; the shims make no box."""
    for p in RUNTIMES:
        t = p.read_text(encoding="utf-8")
        outside = t.replace(block(t), "")
        # (the brand is also the box's creation stamp, so it has no initializer and the box no `#pymade`)
        assert outside.count("export class PyFloat extends Number {\n"
                             "    #pyFloatBrand; // also the box's creation stamp: the stamp's `has` reads it through "
                             "`__pyIsBox` (given below), so a box costs no stamp write\n"
                             "    static __pyIsBox(o) { return #pyFloatBrand in o; }\n") == 1, p
        assert outside.count("__pyFloatBoxRegistry(PyFloat.__pyIsBox);") == 1, p
        assert "extends Number" not in outside.replace("export class PyFloat extends Number {", ""), p
        assert "constructor(" not in outside[outside.index("export class PyFloat"):outside.index("__pyFloatBoxRegistry(PyFloat")], p
        assert "Object.create(PyFloat.prototype" not in outside and "__pyFloatBoxBase" not in t, p
    bridge = (REPO / "crates" / "pyths_codegen_wasm" / "src" / "bridge.rs").read_text(encoding="utf-8")
    assert re.findall(r'"class (\w+) extends (\w+) \{', bridge) == [("__PyFloatW", "Number")]
    assert bridge.count("out.push_str(FLOAT_BOX_CLASS_JS);") == 1
    for p in H.SHIM_COPIES.values():  # the shim makes no box; it only admits
        t = p.read_text(encoding="utf-8")
        assert "extends Number" not in t.replace(block(t), ""), p


KERNEL = textwrap.dedent("""\
    from pythscribe import wasm


    @wasm
    def first(xs: list[float]) -> float:
        return xs[0]


    @wasm
    def eight(x: float) -> float:
        return x + 7.0
    """)


def _node(script: str, work: Path) -> dict:
    f = work / "probe.mjs"
    f.write_text(script, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def _build(tmp_path: Path) -> tuple[Path, Path]:
    (tmp_path / "k.ps").write_text(KERNEL, encoding="utf-8")
    H.compile_ps(tmp_path / "k.ps", tmp_path / "k.wasm", "wasm")
    (tmp_path / "edge").mkdir()
    H.compile_ps(tmp_path / "k.ps", tmp_path / "edge" / "k.js", "wasm-edge")
    return tmp_path / "k.wasm", tmp_path / "edge" / "k.js"


PROBE = """
{pre}
import * as ops from {ops};
import * as shim from {shim};
import * as glue from {glue};
const k = await shim.instantiate({wasm});
const bits = (v) => {{ const d = new DataView(new ArrayBuffer(8)); d.setFloat64(0, v); return d.getBigUint64(0).toString(16).padStart(16, "0"); }};
const run = (x) => {{ try {{ return {{ ok: bits(shim.call(k, "first", ["list[float]"], [[x]]).value) }}; }} catch (e) {{ return {{ err: e.constructor.name, msg: e.message }}; }} }};
let calls = 0;
const h = {{}};
for (const n of ["get", "set", "has", "getOwnPropertyDescriptor", "getPrototypeOf", "setPrototypeOf", "ownKeys",
  "defineProperty", "deleteProperty", "isExtensible", "preventExtensions"]) h[n] = () => {{ calls++; throw new Error("USER HOOK RAN"); }};
const witness = Object.setPrototypeOf(new Number(0.5), new Proxy(ops.PyFloat.prototype, h));
const gbox = await glue.eight(1.0);
const sub = new (class extends ops.PyFloat {{ valueOf() {{ calls++; return 2; }} }})(-0);
const baseproto = Object.setPrototypeOf(new Number(0.5), Object.getPrototypeOf(ops.PyFloat.prototype));
console.log(JSON.stringify({{
  pyfloat: run(new ops.PyFloat(8)), pyF: run(ops.__pyF(-0)), sub: run(sub), glue_is_box: gbox instanceof Number,
  glue: run(gbox), witness: run(witness), setproto: run(Object.setPrototypeOf(new Number(0.5), ops.PyFloat.prototype)),
  baseproto: run(baseproto),
  calls, slot: globalThis.__w1slot,
}}));
"""


def _probe(tmp_path: Path, ops: Path, pre: str = "") -> dict:
    wasm, glue = _build(tmp_path)
    # ES imports are evaluated before the importing module's body: the pre-step is its OWN module, imported first
    (tmp_path / "pre.mjs").write_text(pre + "\nglobalThis.__w1slot = globalThis.__w1slot ?? 0;\n", encoding="utf-8")
    js = PROBE.format(pre='import "./pre.mjs";', ops=json.dumps(ops.as_uri()), shim=json.dumps(H.SHIM_COPIES["ffi"].as_uri()),
                      glue=json.dumps(glue.as_uri()), wasm=json.dumps(str(wasm)))
    return _node(js, tmp_path)


REFUSAL = "expected exactly a float (a number or a float box), got a Number object (not the runtime's float box)"


def test_real_producers_are_admitted_and_the_codex_witness_is_refused_with_zero_calls(tmp_path):
    got = _probe(tmp_path, RUNTIMES[0])
    assert got["pyfloat"] == {"ok": "4020000000000000"}, got
    assert got["pyF"] == {"ok": "8000000000000000"}, got
    assert got["sub"] == {"ok": "8000000000000000"}, got  # a subclass: registered, its valueOf never called
    assert got["glue_is_box"] and got["glue"] == {"ok": "4020000000000000"}, got
    for k in ("witness", "setproto", "baseproto"):
        assert got[k]["err"] == "TypeError" and REFUSAL in got[k]["msg"], got
    assert got["calls"] == 0 and got["slot"] == 0, got


def test_control_registration_dropped_refuses_the_runtimes_boxes(tmp_path):
    """RED control: a runtime copy whose PyFloat does not register its checker -> its boxes refused."""
    rt = tmp_path / "rt"
    import shutil
    shutil.copytree(RUNTIMES[0].parent, rt, ignore=shutil.ignore_patterns("*.test.mjs"))
    t = (rt / "operators.js").read_text(encoding="utf-8")
    line = "__pyFloatBoxRegistry(PyFloat.__pyIsBox);\n"
    assert t.count(line) == 1
    (rt / "operators.js").write_text(t.replace(line, ""), encoding="utf-8")
    got = _probe(tmp_path, rt / "operators.js")
    assert got["pyfloat"]["err"] == "TypeError" and got["sub"]["err"] == "TypeError", got
    assert got["glue"] == {"ok": "4020000000000000"} and got["calls"] == 0, got  # the glue still registers its own


def test_control_a_hostile_registry_slot_is_never_called_and_isolates(tmp_path):
    """A pre-installed ACCESSOR under the registry key (a user getter): no module calls it; each falls back to a
    module-private registry, so a box made by another module is refused loudly (never admitted through a hook)."""
    pre = ("globalThis.__w1slot = 0; Object.defineProperty(globalThis, Symbol.for(\"pythscribe.float-box-checkers/2\"), "
           "{ get() { globalThis.__w1slot++; throw new Error(\"USER HOOK RAN\"); } });")
    got = _probe(tmp_path, RUNTIMES[0], pre=pre)
    assert got["pyfloat"]["err"] == "TypeError" and got["glue"]["err"] == "TypeError", got
    assert got["calls"] == 0 and got["slot"] == 0, got  # the hostile getter was never called


def test_control_a_lookalike_checker_is_ignored(tmp_path):
    """r11: a checker that is not exactly a private-brand test of its parameter (`(o) => true`, counting) offered to the
    SHARED registry before any box is admitted: refused (never called), so a Number wrapper stays refused while the
    runtime's real box is still admitted."""
    wasm, glue = _build(tmp_path)
    (tmp_path / "pre.mjs").write_text("globalThis.__w1slot = 0;\n", encoding="utf-8")
    js = PROBE.format(pre='import "./pre.mjs";', ops=json.dumps(RUNTIMES[0].as_uri()), shim=json.dumps(H.SHIM_COPIES["ffi"].as_uri()),
                      glue=json.dumps(glue.as_uri()), wasm=json.dumps(str(wasm)))
    js = js.replace("let calls = 0;", "let calls = 0;\nconst la = globalThis[Symbol.for(\"pythscribe.float-box-checkers/2\")]"
                    "((o) => { globalThis.__w1slot++; return true; });", 1)
    js = js.replace("console.log(JSON.stringify({", "console.log(JSON.stringify({ la, plain: run(new Number(0.5)),", 1)
    got = _node(js, tmp_path)
    assert got["la"] is False and got["plain"]["err"] == "TypeError" and REFUSAL in got["plain"]["msg"], got
    assert got["pyfloat"] == {"ok": "4020000000000000"} and got["calls"] == 0 and got["slot"] == 0, got
