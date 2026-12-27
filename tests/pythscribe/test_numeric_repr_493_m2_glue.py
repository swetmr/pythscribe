"""#493a M2 — the js+wasm glue and the twinless edge boundary (plan §3.2, requirements A4 / A5(e) /
E.16 / OD1(a)), driven through the SHIPPED `pyths compile --target js+wasm|wasm-edge` output under
node. Each SPOT compares with CPython on the same source; each paired control (NC11, NC37 (b)/(d),
NC-Z3 glue, NC-Z9 glue/edge) runs a PATCHED COPY of the real emitted glue and must go RED.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, gate
from pythscribe.build import BuildError, find_pyths

RUNTIME_INDEX = REPO / "runtime" / "src" / "index.js"

KERNELS = '''
def f(a: int) -> int:
    return a

def fl(x: float) -> float:
    return x

def fb(b: bool) -> bool:
    return b

def g(xs: list[float]) -> None:
    xs[0] = 1.5

def gs(xs: list[float]) -> None:
    xs[1] = xs[0] * 2.0

def gi(xs: list[int]) -> int:
    return xs[0]

def h(x: float) -> float:
    return x // 2

def big(a: int) -> int:
    return a * 4

def f2(a: int) -> float:
    return a

def wb_ro(xs: list[float]) -> float:
    return xs[0]

def wb_some(xs: list[float]) -> None:
    xs[1] = xs[1] + 1.0
    xs[2] = xs[2] * -1.0

def wb_alias(xs: list[float], ys: list[float]) -> None:
    xs[0] = xs[0] + 1.0

def wb_raise(xs: list[float]) -> float:
    return xs[5]

def wb_pair(xs: list[float], ys: list[float]) -> float:
    return ys[0]

def wb_ovf(xs: list[float], a: int) -> int:
    return a * a
'''

FROZEN = '''
def scale(a: Array[uint8, 1], s: float, out: Array[uint8, 1]) -> None:
    for i in range(len(a)):
        out[i] = int(a[i] * s)

def kf(a: Array[float64, 1]) -> float:
    return a[0] + a[1]

def ki(a: Array[int64, 1], n: int) -> int:
    return a[0] + n

def kb(a: Array[int64, 1], b: bool) -> bool:
    return b

def plain(x: float) -> float:
    return x
'''


def _pyths() -> Path:
    try:
        p = find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(shutil.which("node") is not None, "node required for the glue lane")
    return p


def _rewire(path: Path) -> None:
    js = path.read_text(encoding="utf-8")
    js = re.sub(r'from\s+["\']pyths-runtime["\']', f'from "{RUNTIME_INDEX.as_uri()}"', js)
    # #534 C6: the CR link prologue is a side-effect import (`import "pyths-runtime/crm/<f>";`);
    # normalise it to the `from` form so the rewrite below resolves it like every other subpath
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from\s+["\']pyths-runtime/([\w/.-]+)["\']',
                lambda m: f'from "{(RUNTIME_INDEX.parent / (m.group(1) + ".js")).as_uri()}"', js)
    path.write_text(js, encoding="utf-8")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    pyths = _pyths()
    d = tmp_path_factory.mktemp("m2glue")
    out = {}
    for name, src in (("k", KERNELS), ("z", FROZEN)):
        (d / f"{name}.ps").write_text(src, encoding="utf-8")
        r = subprocess.run([str(pyths), "compile", str(d / f"{name}.ps"), "--target", "js+wasm", "-o", str(d / f"{name}.js")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        _rewire(d / f"{name}.glue.js")
        out[name] = d / f"{name}.glue.js"
        e = d / f"edge_{name}"
        e.mkdir()
        r = subprocess.run([str(pyths), "compile", str(d / f"{name}.ps"), "--target", "wasm-edge", "-o", str(e / f"{name}.js")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        out[f"edge_{name}"] = e / f"{name}.js"
    return out


SHOW = r'''
const show = (v) => {
  if (Array.isArray(v)) return v.map(show);
  if (v != null && v.__pyfloat__ === true) return ["float", String(v.valueOf())];
  if (typeof v === "number") return [Number.isInteger(v) ? "int" : "float", String(v)];
  if (typeof v === "bigint") return ["int", v.toString()];
  if (typeof v === "boolean") return ["bool", String(v)];
  if (v instanceof Uint8Array) return ["u8", Array.from(v).join(",")];
  return [typeof v, String(v)];
};
const run = (fn) => { try { return show(fn()); } catch (e) { return ["throw", e.name, String(e.message)]; } };
'''


def _node(glue: Path, body: str) -> list:
    """Import `glue` as `m`, run `body` (it fills `R`), return R as JSON."""
    code = SHOW + f'const m = await import({json.dumps(glue.as_uri())});\nconst R = [];\n{body}\nconsole.log(JSON.stringify(R));\n'
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _fn_segment(js: str, name: str) -> str:
    """The emitted wrapper `export function <name>(...)` up to the next export, so a control
    patches THIS export only."""
    a = js.index(f"export function {name}(")
    b = js.find("\nexport function ", a + 1)
    return js[a:] if b < 0 else js[a:b]


def _patched(src: Path, dst_name: str, edits: list[tuple[str, str]]) -> Path:
    js = src.read_text(encoding="utf-8")
    for old, new in edits:
        assert old in js, f"the control's anchor is missing from the shipped glue: {old[:80]}"
        js = js.replace(old, new, 1)
    dst = src.with_name(dst_name)
    dst.write_text(js, encoding="utf-8")  # same directory: the loader finds the same .wasm
    return dst


# --------------------------------------------------------------------------------- SPOTs (glue)
def test_glue_spots_equal_cpython(built):
    R = _node(built["k"], '''
R.push(run(() => m.f(2.5)));            // E.4: an int param given 2.5 -> the twin -> 2.5
R.push(run(() => m.f(2)));              // match: WASM
R.push(run(() => m.f(true)));           // W13
R.push(run(() => m.fl(2)));             // W2: host-float rule -> WASM -> the float 2.0
R.push(run(() => m.fb(1)));             // a bool param given 1
{ const xs = [1.5, 2]; m.g(xs); R.push(show(xs)); }       // W10: host-float rule, 2 written back as 2.0
{ const xs = [1.5, 0.5]; m.gs(xs); R.push(show(xs)); }    // E.2: 3.0 written back as a float
R.push(run(() => m.gi([true, 1])));     // W11 shape
R.push(run(() => m.gi([2.5])));         // W12 shape
R.push(run(() => m.h(7)));              // W1b: host-float rule -> 7.0 // 2 == 3.0
R.push(run(() => m.f(2n ** 63n - 1n))); // E.16: in range
R.push(run(() => m.f(2n ** 63n)));      // E.16: the twin's exact value
R.push(run(() => m.gi([2n ** 63n])));   // E.16 element: the #364 ladder -> the twin
R.push(run(() => m.fl(1n)));            // a BigInt is NOT a host float -> the twin -> the int 1
R.push(run(() => m.fl(true)));          // a boolean is NOT a host float -> the twin -> True
R.push(run(() => m.fl("1")));           // a string is NOT a host float -> the twin -> "1"
R.push(run(() => m.fl(NaN)));           // a non-finite Number IS a host float (WASM)
R.push(run(() => m.fl(-Infinity)));
R.push(run(() => m.gi([1.5, 2])));      // a float into a list[int] param still reroutes -> 1.5
{ const xs = [1, 0.5, 2]; m.gs(xs); R.push(show(xs)); }   // list[float] of integer Numbers: WASM
''')
    # USER DECISION (locked 2026-10-09): a JS Number into a `float` / `list[float]` param IS a
    # Python float (integer-valued included); the CPython reference of `fl(2)` from a JS host is
    # `fl(2.0)`. An int / list[int] param keeps M2's exact check (`f(2.5)`, `gi([2.5])` reroute).
    assert R == [
        ["float", "2.5"], ["int", "2"], ["bool", "true"], ["float", "2"], ["int", "1"],
        [["float", "1.5"], ["float", "2"]], [["float", "1.5"], ["float", "3"]],
        ["bool", "true"], ["float", "2.5"], ["float", "3"],
        ["int", str(2**63 - 1)], ["int", str(2**63)], ["int", str(2**63)],
        ["int", "1"], ["bool", "true"], ["string", "1"], ["float", "NaN"], ["float", "-Infinity"],
        ["float", "1.5"], [["float", "1"], ["float", "2"], ["float", "2"]],
    ], R


HOST_FLOAT_INT_READ = [
    # the public entry's classifier; the list marshal asks the entry's classifier (`isF`) for an
    # integer-valued Number, so this one helper is the whole host rule (B1). W1 (#580): the rule's ONE
    # text is `__pyHostIsFloat` in the embedded settle body (`__gIsFloat` is that function)
    ('function __pyHostIsFloat(x) {\n  return typeof x === "number" ||',
     'function __pyHostIsFloat(x) {\n  return (typeof x === "number" && !Number.isInteger(x)) ||'),
]


def test_nc_host_float_int_read_is_red(built):
    """Paired control of the host-float rule: the pre-decision int reading of an integer-valued
    Number re-planted in the public entry's classifier -> `fl(2)` / `h(7)` / `g([1.5, 2])`
    leave WASM for the int-semantics twin (RED vs the SPOTs above); a non-integer Number is
    unaffected."""
    glue = _patched(built["k"], "k_nc_hostfloat.glue.js", HOST_FLOAT_INT_READ)
    R = _node(glue, '''
R.push(run(() => m.fl(2)));
R.push(run(() => m.h(7)));
{ const xs = [1.5, 2]; m.g(xs); R.push(show(xs)); }
R.push(run(() => m.fl(2.5)));
''')
    assert R == [["int", "2"], ["int", "3"], [["float", "1.5"], ["int", "2"]], ["float", "2.5"]], R


def test_w33_refused_return_is_an_int(built):
    """W33: `f2(5)` for `def f2(a: int) -> float: return a` is refused by D2 (M1) and the module
    function (JS) returns CPython's int 5."""
    js = built["k"].with_name("k.js")
    _rewire(js)
    code = SHOW + f'const m = await import({json.dumps(js.as_uri())});\nconsole.log(JSON.stringify(run(() => m.f2(5))));\n'
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.strip().splitlines()[-1]) == ["int", "5"]


def test_edge_twinless_refuses_loudly(built):
    """E.7: a twinless wasm-edge build throws a TypeError-class error on a repr mismatch, never
    coerces; a matching call succeeds; E.16 throws the range error; S8 channel O is an
    `OverflowError`."""
    R = _node(built["edge_k"], '''
R.push(run(() => m.f(2.5)));
R.push(run(() => m.f(2)));
R.push(run(() => m.fl(2n)));
R.push(run(() => m.gi([true])));
R.push(run(() => m.f(2n ** 63n)));
R.push(run(() => m.gi([2n ** 63n])));
R.push(run(() => m.big(2n ** 62n)));
R.push(run(() => m.fl(2)));
''')
    assert R[0][:2] == ["throw", "TypeError"] and "not exactly `int`" in R[0][2]
    assert R[1] == ["int", "2"]
    assert R[2][:2] == ["throw", "TypeError"] and R[3][:2] == ["throw", "TypeError"]
    assert R[4][0] == "throw" and "OverflowError" in R[4][2]
    assert R[5][0] == "throw" and "OverflowError" in R[5][2]
    assert R[6][:2] == ["throw", "OverflowError"]
    assert R[7] == ["float", "2"], "host-float rule: an integer Number into a float param runs WASM"


def test_z4_flipped_array_kernel_glue_takes_the_guarded_boundary(built):
    """Z.4 FLIPPED (#493b Mb1a): an ARRAY-kernel export takes the same guarded (A4) boundary as every
    export. `scale(u8, 2, out)`: the integer Number `2` IS a float at the JS-host boundary (the locked
    host-float rule), so WASM runs and fills `out` (no twin); one kernel per return type returns the exact
    value; the scalar export in the same module is guarded too."""
    glue = built["z"]
    # an array kernel's wrapper carries NO twin call at all (the no-reroute rule), so there is nothing to hook:
    # the absence of `__jsfb.scale(` IS the "twin never ran" witness
    assert "__jsfb.scale(" not in glue.read_text(encoding="utf-8")
    R = _node(glue, '''
const out = new Uint8Array(3);
m.scale(new Uint8Array([1, 2, 3]), 2, out);
R.push(show(out)); R.push(false);
R.push(run(() => m.kf(new Float64Array([6.5, 6.5]))));
R.push(run(() => m.ki(new BigInt64Array([5n]), 2)));
R.push(run(() => m.kb(new BigInt64Array([5n]), true)));
R.push(run(() => m.plain(2n)));
''')
    assert R[0] == ["u8", "2,4,6"] and R[1] is False, R
    assert R[2] == ["float", "13"] and R[3] == ["int", "7"] and R[4] == ["bool", "true"], R
    assert R[5] == ["int", "2"], "the scalar export in the same module is guarded (a BigInt -> the twin)"


TO_B4 = '''
def fk(a: Array[float64, 1], x: float) -> float:
    return x

def caller_float(a):
    return [fk(a, 2.5), fk(a, 2.0)]

def caller_int(a):
    return fk(a, 2)
'''

TO_B4_CALLS = '''
const a = new Float64Array([1.5]);
R.push(run(() => m.caller_float(a)));
R.push(run(() => m.caller_int(a)));
R.push(run(() => m.fk(a, 2)));
'''


@pytest.fixture(scope="module")
def to_b4(tmp_path_factory):
    pyths = _pyths()
    d = tmp_path_factory.mktemp("to_b4")
    (d / "fk.ps").write_text(TO_B4, encoding="utf-8")
    r = subprocess.run([str(pyths), "compile", str(d / "fk.ps"), "--target", "js+wasm", "-o", str(d / "fk.js")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    _rewire(d / "fk.js")
    _rewire(d / "fk.glue.js")
    return d


def test_to_b4_compiled_caller_of_an_array_kernel_takes_the_exact_entry(to_b4):
    """TO-B4 (#581): a compiled caller reaches an Array kernel through the EXACT entry (`__pyx$fk`, `__gIsFloatX`), so
    a Python int in a `float` slot is never read as a float. A float stays a float in every echo. CPython echoes the
    int `2`; an Array kernel has no twin (NC27), so the shipped outcome is the loud twinless TypeError, never `2.0`.
    The host-float rule stays at the public export only."""
    R = _node(to_b4 / "fk.js", TO_B4_CALLS)
    assert R[0] == [["float", "2.5"], ["float", "2"]], R
    assert R[1][0] == "throw" and "TypeError" in R[1][2] and "fk" in R[1][2], R
    assert R[2] == R[1], "the compiled module re-exports the exact entry"
    host = _node(to_b4 / "fk.glue.js", "R.push(run(() => m.fk(new Float64Array([1.5]), 2)));")
    assert host == [["float", "2"]], host


def test_nc_b57_host_float_rule_on_the_compiled_entry_is_red(to_b4):
    """NC-B57: the compiled entry takes the host classifier again (the v0.2.9 `__f64Arg` admission): `fk(a, 2)`
    returns the float `2.0` where CPython returns the int `2`, with no error."""
    glue = _patched(to_b4 / "fk.glue.js", "fk_nc57.glue.js",
                    [("return __pyk$fk(__gIsFloatX, a, x);", "return __pyk$fk(__gIsFloat, a, x);")])
    js = (to_b4 / "fk.js").read_text(encoding="utf-8").replace("./fk.glue.js", f"./{glue.name}")
    mutated = to_b4 / "fk_nc57.js"
    mutated.write_text(js, encoding="utf-8")
    R = _node(mutated, TO_B4_CALLS)
    assert R[1] == ["float", "2"], R


# ------------------------------------------------------------------------ paired controls (RED)
def test_nc11_glue_guard_removed_is_red(built):
    """NC11: the v0.2.9 int marshaller restored (`BigInt(Math.trunc(a))`, no repr guard) -> `f(2.5)`
    returns 2."""
    seg = _fn_segment(built["k"].read_text(encoding="utf-8"), "f")
    guard = re.search(r"\n\s*if \(!__gIsInt\(a\)\) throw __gReprFault\([^\n]*\);", seg).group(0)
    mutant = seg.replace(guard, "").replace(
        "return (__a = { a0: (typeof a === \"bigint\" ? a : BigInt(a)) });",
        "return (__a = { a0: (typeof a === \"bigint\" ? a : BigInt(Math.trunc(a))) });")
    assert mutant != seg and "Math.trunc" in mutant
    glue = _patched(built["k"], "k_nc11.glue.js", [(seg, mutant)])
    assert _node(glue, "R.push(run(() => m.f(2.5)));") == [["int", "2"]]


def test_nc37bd_glue_range_arms_removed_are_red(built):
    """NC37 (b): the scalar `__i64Oob` arm removed -> `f(2n**63n)` wraps to -2**63; (d): the element
    range arm removed -> `gi([2n**63n])` wraps."""
    js = built["k"].read_text(encoding="utf-8")
    seg = _fn_segment(js, "f")
    scalar = re.search(r"\n\s*if \(__i64Oob\(a\)\) throw new PythsBoundaryFault\([^\n]*\);", seg).group(0)
    elem = re.search(r"\n\s*if \(__i64Oob\(e\)\) throw new PythsBoundaryFault\([^\n]*", js).group(0)
    glue = _patched(built["k"], "k_nc37.glue.js", [(seg, seg.replace(scalar, "")), (elem, "")])
    R = _node(glue, "R.push(run(() => m.f(2n ** 63n))); R.push(run(() => m.gi([2n ** 63n])));")
    assert R == [["int", str(-(2**63))], ["int", str(-(2**63))]], R


def test_array_kernel_glue_never_reroutes_to_the_twin(built):
    """#493b Mb1a (requirements §2 "Channel O and array kernels", plan 1.0b; NC27): inside an ARRAY kernel
    the glue never reroutes to the JS twin for ANY reason. A repr mismatch (a BigInt `s` for the `float`
    param of `scale`) takes the TWINLESS disposition: a loud TypeError, the twin never runs, `out` untouched.
    The scalar export `plain` in the same module still reroutes (`R[2]`)."""
    glue = _patched(built["z"], "z_noreroute.glue.js", [("__twin = true; return __jsfb.plain(", "globalThis.__TWIN_HIT = true; __twin = true; return __jsfb.plain(")])
    assert "__jsfb.scale(" not in glue.read_text(encoding="utf-8"), "an array kernel's wrapper carries no twin call"
    R = _node(glue, '''
const out = new Uint8Array(3);
R.push(run(() => m.scale(new Uint8Array([1, 2, 3]), 2n, out)));
R.push(show(out));
R.push(run(() => m.plain(2n))); R.push(Boolean(globalThis.__TWIN_HIT));
''')
    # the twinless disposition is `throw-type`: the boundary fault names the Python `TypeError` in its message
    # (the glue's fault object is the `PythsBoundaryFault` RangeError every boundary fault uses)
    assert R[0][0] == "throw" and "TypeError" in R[0][2] and "scale" in R[0][2], R
    assert R[1] == ["u8", "0,0,0"], R
    assert R[2] == ["int", "2"] and R[3] is True, R


def test_glue_classifier_is_the_runtime_authority(built):
    """G.1/G.2: the glue-local `__gIsInt` agrees with the runtime value-boundary authority
    `__isFloat` (an int = a number that is not a float), and `__gIsFloat` is that authority WIDENED
    by the JS-host rule (user decision 2026-10-09: any JS Number is a float at a float param), over
    a battery of every numeric form; the INTERNAL entry's `__gIsFloatX` (B1: compiled module ->
    its own kernel) IS the authority, exactly. The authority is imported through the PACKAGE
    boundary `pyths-runtime/core` (runtime/src/core.js)."""
    js = built["k"].read_text(encoding="utf-8")
    defs = "\n".join(l for l in js.splitlines() if l.startswith(("const __gIsFloat", "const __gIsInt")))
    assert defs.count("const ") == 3, defs
    # W1 (#580): `__gIsFloat` is the settle body's `__pyHostIsFloat` (the ONE host-rule text), carried along
    a = js.index("function __pyHostIsFloat(x) {")
    defs += "\n" + js[a: js.index("\n}\n", a) + 3]
    core = (RUNTIME_INDEX.parent / "core.js").as_uri()
    code = f'''import {{ __isFloat, __pyF, PyFloat }} from {json.dumps(core)};
{defs}
const vals = [0, -0, 1, -7, 2.5, NaN, Infinity, -Infinity, 2 ** 53, 2 ** 60, 3n, -(2n ** 70n), __pyF(2), __pyF(-0), __pyF(2.5), new PyFloat(8), true, false, "1", null, undefined];
const bad = vals.filter((v) => __gIsFloat(v) !== (typeof v === "number" || __isFloat(v)) || __gIsInt(v) !== ((typeof v === "number" || typeof v === "bigint") && !__isFloat(v)) || __gIsFloatX(v) !== __isFloat(v));
console.log(JSON.stringify(bad.map(String)));'''
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.strip().splitlines()[-1]) == []


RANGE_SRC = "def f(a: int) -> int:\n    return a\n\ndef gi(xs: list[int]) -> int:\n    return xs[0]\n"
RANGE_CALLS = '''
for (const v of [2n ** 63n, -(2n ** 63n) - 1n, 1e19, -1e19, 2 ** 63, 2n ** 64n, 2n ** 63n - 1n, -(2n ** 63n)]) {
  R.push(run(() => m.f(v)));
  R.push(run(() => m.gi([v])));
}
'''


@pytest.fixture(scope="module")
def range_built(tmp_path_factory):
    pyths = _pyths()
    d = tmp_path_factory.mktemp("m2range")
    (d / "o.ps").write_text(RANGE_SRC, encoding="utf-8")
    out = {}
    for tgt, sub in (("js+wasm", "g"), ("wasm-edge", "e")):
        (d / sub).mkdir()
        r = subprocess.run([str(pyths), "compile", str(d / "o.ps"), "--target", tgt, "-o", str(d / sub / "o.js")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        g = d / sub / ("o.glue.js" if sub == "g" else "o.js")
        _rewire(g)
        out[sub] = g
    return out


def _cpy(v):  # CPython: the identity on the int (a JS Number 2**63 / 1e19 is that exact int)
    return ["int", str(int(v))]


VALUES = [2**63, -(2**63) - 1, 10**19, -(10**19), 2**63, 2**64, 2**63 - 1, -(2**63)]


def test_e16_i64_range_class_never_wraps(range_built):
    """E.16, review of 264cea4a: every i64 carrier (BigInt AND integer Number) at +-2**63, 2**63-1,
    2**64, +-1e19, scalar AND list element, equals CPython on js+wasm (the exact twin) or throws the
    loud range error on wasm-edge -- never a wrapped value."""
    R = _node(range_built["g"], RANGE_CALLS)
    for i, v in enumerate(VALUES):
        for k in (0, 1):
            got = R[2 * i + k]
            assert got[0] == "int" and int(got[1]) == v or (got[0] == "int" and float(got[1]) == float(v)), (v, k, got)
    E = _node(range_built["e"], RANGE_CALLS)
    for i, v in enumerate(VALUES):
        for k in (0, 1):
            got = E[2 * i + k]
            if -(2**63) <= v < 2**63:
                assert got[0] == "int" and int(got[1]) == v, (v, k, got)
            else:
                assert got[:2] == ["throw", "RangeError"] and "OverflowError" in got[2], (v, k, got)


@pytest.mark.parametrize("sub", ["g", "e"])
def test_e16_range_arm_removed_wraps_red(range_built, sub):
    """The paired control: every `__i64Oob` use deleted from a patched copy of the shipped glue ->
    the Number carrier 1e19 wraps silently (RED)."""
    js = range_built[sub].read_text(encoding="utf-8")
    mutant = re.sub(r"\n\s*if \(__i64Oob\([a-z]+\)\) throw new PythsBoundaryFault\([^\n]*", "", js)
    assert mutant != js
    glue = range_built[sub].with_name("o_norange.js" if sub == "e" else "o_norange.glue.js")
    glue.write_text(mutant, encoding="utf-8")
    R = _node(glue, "R.push(run(() => m.f(1e19))); R.push(run(() => m.gi([1e19])));")
    wrapped = str(10**19 - 2**64)
    assert R == [["int", wrapped], ["int", wrapped]], R


# ------------------------------------------------------------------------------- the browser shim
SHIM = REPO / "pythscribe" / "ffi" / "list_buffer.mjs"
SHIM_COPIES = [REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
               REPO / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs"]


def _shim(shim: Path, wasm: Path, body: str) -> list:
    code = SHOW + f'''const ffi = await import({json.dumps(shim.as_uri())});
const kernel = await ffi.instantiate({json.dumps(str(wasm))});
const call = (fn, types, args, opts) => ffi.call(kernel, fn, types, args, opts || {{ returnType: "int" }}).value;
const R = [];
{body}
console.log(JSON.stringify(R));'''
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


SHIM_CALLS = '''
R.push(run(() => call("fb", ["bool"], [2], { returnType: "bool" })));
R.push(run(() => call("fb", ["bool"], ["x"], { returnType: "bool" })));
R.push(run(() => call("fb", ["bool"], [true], { returnType: "bool" })));
R.push(run(() => call("f", ["int"], [true])));
R.push(run(() => call("f", ["int"], [5])));
R.push(run(() => call("fl", ["float"], [2], { returnType: "float" })));
R.push(run(() => call("gi", ["list[int]"], [[true, 1]])));
R.push(run(() => call("f", ["int"], [2n ** 63n])));
R.push(run(() => call("gi", ["list[int]"], [[2n ** 63n]])));
'''


def test_shim_exact_bool_and_e16(built):
    """E.8 + E.16 (shim): a `bool` param given `2`/`"x"` throws; an `int` param given `true` throws;
    a `float` param given `2` is accepted (the adapter contract); a list[int] element `true`
    throws; `f(2n**63n)` / `gi([2n**63n])` throw the range error."""
    R = _shim(SHIM, built["k"].with_name("k.wasm"), SHIM_CALLS)
    assert R[0][:2] == ["throw", "TypeError"] and R[1][:2] == ["throw", "TypeError"], R
    assert R[2] == ["bool", "true"] and R[3][:2] == ["throw", "TypeError"] and R[4] == ["int", "5"], R
    assert R[5] == ["int", "2"] or R[5] == ["float", "2"], R  # the kernel's identity on 2.0
    assert R[6][:2] == ["throw", "TypeError"], R
    assert R[7][0] == "throw" and "i64" in R[7][2] and R[8][0] == "throw" and "i64" in R[8][2], R


def test_shim_copies_are_byte_identical():
    """§3.3: the Gradio frontend and Streamlit copies are the ONE source, byte for byte."""
    src = SHIM.read_bytes()
    for c in SHIM_COPIES:
        assert c.read_bytes() == src, f"{c} drifted from {SHIM}"


def test_nc13_shim_bool_coercion_is_red(built, tmp_path):
    """NC13: a patched copy of the shim with the v0.2.9 `args[i] ? 1 : 0` (no exact-bool guard) ->
    the `bool` param given `2` succeeds (RED)."""
    js = SHIM.read_text(encoding="utf-8")
    guard = '        exactOr(typeof x === "boolean", i, "a bool");\n'  # W1 r2 / nanprop r7: the record field `x`
    assert guard in js
    m = tmp_path / "list_buffer_nc13.mjs"
    m.write_text(js.replace(guard, ""), encoding="utf-8")
    R = _shim(m, built["k"].with_name("k.wasm"), 'R.push(run(() => call("fb", ["bool"], [2], { returnType: "bool" })));')
    assert R == [["bool", "true"]], R


def test_shim_frozen_descriptor_is_a_constant_false(built):
    """#493b Mb1a TO-B6 (shim): the `frozen` descriptor is a constant `false`; `true` is refused (no frozen arm
    exists), `false` / omitted runs the guarded boundary on an array kernel (`ki(a, 2)` -> 7)."""
    wasm = built["z"].with_name("z.wasm")
    R = _shim(SHIM, wasm, '''
R.push(run(() => call("ki", ["Array[int64, 1]", "int"], [new BigInt64Array([5n]), 2], { returnType: "int", frozen: true })));
R.push(run(() => call("ki", ["Array[int64, 1]", "int"], [new BigInt64Array([5n]), 2], { returnType: "int", frozen: false })));
R.push(run(() => call("ki", ["Array[int64, 1]", "int"], [new BigInt64Array([5n]), 2], { returnType: "int" })));
R.push(run(() => call("plain", ["float"], [2.5], { returnType: "float", frozen: true })));
''')
    # the refusal is pinned by its SEMANTIC text (the shim names the mismatch and the row's value), never by a
    # review marker in the message (the NC-Z9 marker pin went stale once; backlog 2026-10-20)
    assert R[0][0] == "throw" and "frozen-bit-mismatch" in R[0][2] and "says false" in R[0][2], R
    assert R[1] == ["int", "7"] and R[2] == ["int", "7"], R
    assert R[3][0] == "throw" and "frozen-bit-mismatch" in R[3][2] and "says false" in R[3][2], R


# ------------------------------------------- E.2 write-back: keep-in-place of unwritten float slots
# `__list_write_back` (non-frozen) writes `__f64Box(v)` into a plain array, but allocates the box only
# when the slot does not already hold exactly that float (brand + `valueOf()` bit-for-bit, read from
# the CURRENT element); a shadow of the marshalled bytes is a fast reject in front of that test.
# The CURRENT element can differ from the shadow only if the caller's list changed between its
# marshal and its write-back. Since G3 C9 (the alias scan) a non-frozen export never marshals one
# list twice, so the remaining path is host code run by a LATER argument's marshal: a forged float's
# `valueOf` (the same re-entry the F1 rows use) that rewrites the slot to the same value in another
# repr (an unboxed host Number 1, which the runtime reads as the int 1).
WB_BODY = '''
const { __pyF } = await import(%s);
const isF = (v) => v != null && v.__pyfloat__ === true;
{ const a = __pyF(1), b = __pyF(2); const xs = [a, b, 0.5];
  const r = m.wb_ro(xs);
  R.push([show(r), show(xs), xs[0] === a, xs[1] === b]); }
{ const a = __pyF(1), b = __pyF(2), c = __pyF(0); const xs = [a, b, c];
  m.wb_some(xs);
  R.push([show(xs), xs[0] === a, xs[1] === b, xs[2] === c, isF(xs[2]) && Object.is(xs[2].valueOf(), -0)]); }
{ const xs = [__pyF(1)];
  m.wb_alias(xs, xs);
  R.push(show(xs)); }
{ const xs = [__pyF(3), 2.5]; m.wb_ro(xs); m.wb_ro(xs); R.push(show(xs)); }
{ const xs = [__pyF(1)]; let n = 0;
  const forged = { __pyfloat__: true, valueOf() { if (n++ === 0) xs[0] = 1; return 2; } };
  const r = m.wb_pair(xs, [forged]);
  R.push([show(r), show(xs), n > 0]); }
'''


def _wb_body() -> str:
    return WB_BODY % json.dumps(RUNTIME_INDEX.as_uri())


def test_e2_write_back_keeps_unwritten_floats(built):
    """E.2 SPOT (CPython 3.14 on the same kernels: a read-only kernel leaves `xs` as it was;
    `wb_some` gives [1.0, 3.0, -0.0]; `wb_alias(xs, xs)` binds ONE list to both params, so
    `xs[0] = xs[0] + 1.0` gives [2.0] -- the G3 C9 alias scan reroutes the call to the exact JS twin
    (before C9, two independent buffers and a last-writer-wins write-back gave [1.0], a silent wrong
    value); `wb_pair([1.0], [2.0])` returns 2.0 and leaves `xs == [1.0]`, a float, even when a later
    argument's `valueOf` rewrote `xs[0]` to the unboxed host Number 1 during marshal). Every slot is a
    float of the right value; an unwritten boxed slot keeps the caller's object."""
    R = _node(built["k"], _wb_body())
    assert R[0] == [["float", "1"], [["float", "1"], ["float", "2"], ["float", "0.5"]], True, True], R
    assert R[1] == [[["float", "1"], ["float", "3"], ["float", "0"]], True, False, False, True], R
    assert R[2] == [["float", "2"]], R
    assert R[3] == [["float", "3"], ["float", "2.5"]], R
    assert R[4] == [["float", "2"], [["float", "1"]], True], R


@pytest.mark.parametrize("mutant", ["shadow_only", "loose_equal"])
def test_e2_write_back_keep_test_mutants_are_red(built, mutant):
    """Paired controls for the keep-in-place test. `shadow_only`: trust the marshalled-bytes shadow
    without re-reading the CURRENT element -> in the `wb_pair` row the shadow (1.0) matches the
    unwritten slot, so the host Number 1 that the forged `valueOf` stored is kept and reads back as
    the int 1 (RED: CPython's float 1.0 expected). (The old `wb_alias(xs, xs)` witness is unusable
    since G3 C9 reroutes aliased lists to the twin before any marshal: the unmutated glue gives
    [2.0] too.) `loose_equal`: `===` for `Object.is` -> the slot holding a 0.0 box is kept when the
    kernel wrote -0.0 (RED)."""
    js = built["k"].read_text(encoding="utf-8")
    keep = ("if (Object.is(sh.getFloat64(i * 8, true), v)) { const e = arr[i]; "
            "if (e != null && e.__pyfloat__ === true && Object.is(e.valueOf(), v)) continue; }")
    assert keep in js
    new = ("if (Object.is(sh.getFloat64(i * 8, true), v)) continue;" if mutant == "shadow_only" else
           "if (sh.getFloat64(i * 8, true) === v) { const e = arr[i]; if (e != null && e.__pyfloat__ === true && e.valueOf() === v) continue; }")
    glue = _patched(built["k"], f"k_wb_{mutant}.glue.js", [(keep, new)])
    R = _node(glue, _wb_body())
    if mutant == "shadow_only":
        assert R[4][1] == [["int", "1"]], R
    else:
        assert R[1][4] is False, R


# ------------------------------------------- F1: the write-back shadow never outlives its call
# `__list_to_wasm` leaves a per-call shadow in the module-local `__wbShadow` (a list holding a boxed
# float); the write-back takes it, and the arena `finally` drops what an ABORTED call left (only the
# entries at or above that call's `__sp`, so a nested call's `finally` keeps an enclosing call's). The
# probe export is appended to a copy of the shipped glue; nothing else is changed.
SHADOW_PROBE = "\nexport const __wbShadowSize = () => __wbShadow.size;\n"
SHADOW_DROP = "    if (__wbShadow.size !== 0) __wbShadowDrop(__sp);\n"
SHADOW_BODY = """
const { __pyF } = await import(%s);
const sz = () => m.__wbShadowSize();
{ const xs = [__pyF(1)]; R.push(run(() => m.wb_raise(xs))); R.push(sz()); }
{ const xs = [__pyF(1)]; R.push(run(() => m.wb_alias(xs, [true]))); R.push(sz()); }
{ const xs = [__pyF(1)]; R.push(run(() => m.wb_ovf(xs, 2 ** 40))); R.push(sz()); }
{ const a = __pyF(1); let n = 0;
  const forged = { __pyfloat__: true, valueOf() { if (n++ === 0) m.wb_ro([__pyF(7)]); return 2; } };
  const xs = [a]; const r = m.wb_pair(xs, [forged]); R.push([show(r), xs[0] === a, sz()]); }
"""


def _probed(src: Path, name: str, edits: list[tuple[str, str]]) -> Path:
    js = src.read_text(encoding="utf-8")
    for old, new in edits:
        assert old in js, f"the control's anchor is missing from the shipped glue: {old[:80]}"
        js = js.replace(old, new)
    dst = src.with_name(name)
    dst.write_text(js + SHADOW_PROBE, encoding="utf-8")
    return dst


def _shadow_run(built, name: str, edits: list[tuple[str, str]]) -> list:
    return _node(_probed(built["k"], name, edits), SHADOW_BODY % json.dumps(RUNTIME_INDEX.as_uri()))


def test_f1_write_back_shadow_released_on_abort(built):
    """SPOT: after a raising call (`wb_raise`: IndexError, as CPython; settleCall writes back before
    it raises), after a marshal-fault call (`wb_alias(xs, [true])`: a later param's repr fault,
    rerouted to the twin) and after an `__ovf` reroute (`wb_ovf`: 2**80, as CPython) the shadow map
    is empty -- the last two never reach the write-back that takes the shadow; a call
    re-entered from inside another call's marshal (a forged float's `valueOf`) leaves the enclosing
    call's shadow alone (its unwritten slot keeps the caller's object) and the map ends empty."""
    R = _shadow_run(built, "k_shadow.glue.js", [])
    assert R[0][0] == "throw" and R[0][1] == "IndexError", R
    assert R[2] == ["undefined", "undefined"] and R[4] == ["int", str(2 ** 80)], R
    assert R[1] == 0 and R[3] == 0 and R[5] == 0, R
    assert R[6] == [["float", "2"], True, 0], R


@pytest.mark.parametrize("mutant", ["no_drop", "clear_all"])
def test_f1_shadow_release_mutants_are_red(built, mutant):
    """Paired controls (H4). `no_drop`: the arena `finally` without the drop -> the two aborted calls
    (marshal fault, `__ovf` reroute) each leave their shadow (size 1, RED). `clear_all`: a nested call's `finally` clears the WHOLE map ->
    the enclosing call loses its shadow, so its unwritten boxed slot is re-boxed (identity lost, RED)."""
    new = "" if mutant == "no_drop" else "    __wbShadow.clear();\n"
    R = _shadow_run(built, f"k_shadow_{mutant}.glue.js", [(SHADOW_DROP, new)])
    if mutant == "no_drop":
        assert R[3] == 1 and R[5] == 1, R
    else:
        assert R[6][1] is False, R


# ------------------------------------------------- compiled module -> its own kernel (B1, Fable r1)
# In a js+wasm build the compiled MODULE imports its @wasm kernels from `./<stem>.glue.js`, so
# compiled Python code reaches the same glue a JS host does. There an unboxed integer Number IS a
# Python int (floats are boxed `__pyF`), so the module's own calls must take the EXACT-repr entry
# (`__pyx$<name>`: M2's `__gIsFloat` mirroring the runtime authority), never the host-float rule of
# the public export. Every row is CPython's output on the same source.
MODULE = '''
def fl(x: float) -> float:
    return x

def h(x: float) -> float:
    return x // 2

def g(xs: list[float]) -> None:
    xs[0] = 1.5

def gs(xs: list[float]) -> None:
    xs[1] = xs[0] * 2.0

print(fl(2))
print(h(7))
xs = [1.5, 2]
g(xs)
print(xs)
print(type(fl(2)).__name__)
print(fl(x=2))
print(fl(2.0), fl(2.5), h(7.0))
ys = [1.5, 0.5]
gs(ys)
print(ys)
'''

MODULE_CPYTHON = "2\n3\n[1.5, 2]\nint\n2\n2.0 2.5 3.0\n[1.5, 3.0]\n"


@pytest.fixture(scope="module")
def module_built(tmp_path_factory):
    pyths = _pyths()
    d = tmp_path_factory.mktemp("m2mod")
    (d / "mod.ps").write_text(MODULE, encoding="utf-8")
    r = subprocess.run([str(pyths), "compile", str(d / "mod.ps"), "--target", "js+wasm", "-o", str(d / "mod.js")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    _rewire(d / "mod.js")
    _rewire(d / "mod.glue.js")
    return d / "mod.js"


def _run_module(js: Path) -> str:
    r = subprocess.run(["node", str(js)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return r.stdout.replace("\r\n", "\n")


def test_module_to_kernel_spot_equals_cpython(module_built):
    """T13 SPOT (B1): compiled module code calling its own kernels keeps CPython's int/float
    identity -- `fl(2)` is the int 2, `h(7)` is 3, `g([1.5, 2])` leaves the int 2 in place."""
    assert MODULE_CPYTHON == subprocess.run(
        [__import__("sys").executable, "-c", MODULE], capture_output=True, text=True, check=True
    ).stdout.replace("\r\n", "\n")
    assert _run_module(module_built) == MODULE_CPYTHON


def test_nc_module_through_host_entry_is_red(module_built):
    """Paired control: the compiled module re-pointed at the PUBLIC (host-float) entries -> an
    integer Number from compiled code is read as a float and the SPOT above goes RED."""
    js = module_built.read_text(encoding="utf-8")
    pointed = re.sub(r"__pyx\$(\w+\$?) as \1\b", r"\1", js)
    assert pointed != js, "the module's exact-entry imports are missing"
    dst = module_built.with_name("mod_nc_host.js")
    dst.write_text(pointed, encoding="utf-8")
    out = _run_module(dst)
    assert out != MODULE_CPYTHON
    assert out.splitlines()[:4] == ["2.0", "3.0", "[1.5, 2.0]", "float"], out


# ------------------------------------------- compiled module -> ANOTHER module's kernel (B2, Fable)
# USER DECISION (locked 2026-10-09): the JS host-float rule lives ONLY at the glue's public
# `<name>` export and the packagers (shim / Gradio / Streamlit). A compiled module's ESM export of a
# @wasm kernel is the EXACT-repr binding (its own `__pyx$<name>` import), so a compiled importer
# (`from .m import fl` in `n.ps`) keeps CPython's int/float identity by construction. Every row
# below is CPython's output on the same two-module package.
XMOD_M = '''
def fl(x: float) -> float:
    return x

def h(x: float) -> float:
    return x // 2

def g(xs: list[float]) -> None:
    xs[0] = 1.5
'''

XMOD_N = '''
from .m import fl, g, h

print(fl(2))
print(h(7))
print(type(fl(2)).__name__)
xs = [1.5, 2]
g(xs)
print(xs)
print(fl(x=2))
print(fl(*[2]))
print(list(map(fl, [2, 2.5])))
'''

XMOD_CPYTHON = "2\n3\nint\n[1.5, 2]\n2\n2\n[2, 2.5]\n"


@pytest.fixture(scope="module")
def xmod_built(tmp_path_factory):
    pyths = _pyths()
    d = tmp_path_factory.mktemp("m2xmod")
    (d / "m.ps").write_text(XMOD_M, encoding="utf-8")
    (d / "n.ps").write_text(XMOD_N, encoding="utf-8")
    for stem, target in (("m", "js+wasm"), ("n", "js")):
        r = subprocess.run([str(pyths), "compile", str(d / f"{stem}.ps"), "--target", target, "-o", str(d / f"{stem}.js")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        _rewire(d / f"{stem}.js")
    _rewire(d / "m.glue.js")
    # the compiler emits the bundler-style extensionless specifier `"./m"` (Vite resolves it);
    # node's ESM loader needs the file name, so resolve it the way the bundler would.
    nj = (d / "n.js").read_text(encoding="utf-8")
    assert 'from "./m";' in nj, nj
    (d / "n.js").write_text(nj.replace('from "./m";', 'from "./m.js";'), encoding="utf-8")
    assert (d / "m.wasm").is_file(), "m's kernels were not compiled to WASM"
    return d


def test_cross_module_kernel_spot_equals_cpython(xmod_built, tmp_path):
    """T13 SPOT (B2): `n.ps` calling `m.ps`'s @wasm kernels through `from .m import ...` gets the
    exact-repr binding -- `fl(2)` is the int 2, `h(7)` is 3, `g([1.5, 2])` leaves the int 2,
    and the kwarg / star-arg / first-class (`map`) call forms agree."""
    pkg = tmp_path / "xpkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "m.py").write_text(XMOD_M, encoding="utf-8")
    (pkg / "n.py").write_text(XMOD_N, encoding="utf-8")
    ref = subprocess.run([__import__("sys").executable, "-m", "xpkg.n"], cwd=str(tmp_path),
                         capture_output=True, text=True, check=True).stdout.replace("\r\n", "\n")
    assert ref == XMOD_CPYTHON, ref
    assert _run_module(xmod_built / "n.js") == XMOD_CPYTHON


def test_nc_cross_module_through_glue_public_entry_is_red(xmod_built):
    """Paired control (B2): `n` re-pointed from the compiled module `./m.js` at the glue's PUBLIC
    (host-float) entries `./m.glue.js` -> an integer Number from compiled code is read as a float
    and the SPOT above goes RED on every float-identity row."""
    js = (xmod_built / "n.js").read_text(encoding="utf-8")
    pointed = js.replace('from "./m.js"', 'from "./m.glue.js"')
    assert pointed != js, "n's import of the compiled module is missing"
    dst = xmod_built / "n_nc_glue.js"
    dst.write_text(pointed, encoding="utf-8")
    out = _run_module(dst)
    assert out != XMOD_CPYTHON
    assert out.splitlines() == ["2.0", "3.0", "float", "[1.5, 2.0]", "2.0", "2.0", "[2.0, 2.5]"], out
