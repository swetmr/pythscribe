"""609c M3 — I8 boundaries (spec 15-10-26-lib-builtin-subclass, validation.md V7).

(a) WASM: a builtin-subclass instance never enters a kernel as its base value. Every exact-kind
    admission test of the npm js+wasm glue answers false for it WITHOUT coercing it (no
    `valueOf` / `toString` / `Symbol.toPrimitive` call), so the call takes the exact JS twin:
    C-S14 (an int subclass overriding `__add__`), C-S18 (a float subclass), a list subclass
    overriding `__len__` / `__iter__` / `__getitem__` (str / dict / tuple parameters are not in the
    WASM scope: their functions stay on the JS path). The pip
    engine's exactness predicate (`pythscribe.runtime._non_exact`) answers True for every subclass
    instance (its ReprMismatch runs the Python body: the regression row).
(b) Host boundaries: a str / int / float subclass instance crosses as its BASE value through
    `JSON.stringify` (interop), `String(x)`, a template literal / `Math.*` (ToPrimitive), and the
    native-sink unbox `__pyJs` (React children / props, `Array(n)`).

Paired negative controls (each must go RED):
  * mark-the-box: the float box carries the #451 exact-float mark -> the glue admits it -> C-S18 RED;
  * admit-to-marshal: the emitted glue's `__gIsInt` admits any object (and coerces it) -> C-S14 RED;
    and the container guard dropped -> the list-subclass row RED;
  * render-as-object: `__pyJs` without its box arm -> `Array(I(3))` has one element -> RED; the box's
    `toJSON` removed -> `JSON.stringify(S('hi'))` is `{}` -> RED.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate_node
import _gen_609c as G
from test_609c_differential import RUNTIME_SRC, _oracle, _pyths, _run

REPO = Path(__file__).resolve().parents[2]

WASM_PROGRAMS = {
    "C-S14": G.SPOTS["C-S14"],
    "C-S18": G.SPOTS["C-S18"],
    "list_sub": (
        "class L(list):\n    def __len__(self):\n        return 2\n    def __iter__(self):\n        return iter([10.0, 20.0])\n"
        "    def __getitem__(self, i):\n        return 100.0\n"
        "def total(xs: list[float]) -> float:\n    s = 0.0\n    for x in xs:\n        s += x\n    return s\n"
        "def first(xs: list[float]) -> float:\n    return xs[0]\n"
        "def n(xs: list[float]) -> int:\n    return len(xs)\n"
        "print(total(L([1.0, 2.0, 3.0])), first(L([1.0, 2.0])), n(L([1.0, 2.0, 3.0])), total([1.0, 2.0]))\n"),
    "int_float_plain": (
        "class I(int):\n    pass\nclass F(float):\n    pass\n"
        "def add(a: int, b: int) -> int:\n    return a + b\n"
        "def fadd(a: float, b: float) -> float:\n    return a + b\n"
        "print(add(I(1), 2), type(add(I(1), 2)).__name__, fadd(F(2.0), 1.0), add(1, 2), fadd(0.5, 0.25))\n"),
}

HOST_PROGRAM = (
    "class S(str):\n    pass\nclass I(int):\n    pass\nclass F(float):\n    pass\n"
    "s, i, f = S('hi'), I(3), F(2.5)\n"
    "print(JSON.stringify(s), JSON.stringify(i), JSON.stringify(f), JSON.stringify([s, i]))\n"
    "print(String(s), String(i), Math.floor(f), Math.max(i, 1))\n"
    "print(len(Array(i)), f'<{s}|{i}|{f}>')\n"
)
HOST_EXPECTED = '"hi" 3 2.5 ["hi",3]\nhi 3 2 3\n3 <hi|3|2.5>\n'


def _compile_wasm(pyths: Path, src: Path, runtime: Path, glue_mutant=None) -> Path:
    """`pyths compile` (js+wasm) with the module + glue pointed at `runtime`; optionally mutate the
    emitted glue text (a paired control on the shipped artifact)."""
    out = src.with_suffix(".mjs")
    r = _run([pyths, "compile", src, "-o", out, "--no-dts", "--target", "js+wasm"], src.parent)
    assert r.returncode == 0, r.stdout + r.stderr
    base = runtime.resolve().as_uri()
    for f in src.parent.glob(src.stem + "*.js"):
        pass
    for f in [out, *src.parent.glob(src.stem + ".glue.js")]:
        js = f.read_text(encoding="utf-8")
        js = js.replace('from "pyths-runtime"', f'from "{base}/index.js"')
        # #534 C6: the CR link prologue is a side-effect import (`import "pyths-runtime/crm/<f>";`);
        # normalise it to the `from` form so the rewrite below resolves it like every other subpath
        js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
        js = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{base}/{m.group(1)}.js"', js)
        if glue_mutant is not None and f.name.endswith(".glue.js"):
            js2 = glue_mutant(js)
            assert js2 != js, "the glue mutant did not apply"
            js = js2
        f.write_text(js, encoding="utf-8")
    return out


def _admitted_to_wasm(src: Path) -> bool:
    glue = src.with_suffix(".glue.js")
    return glue.exists() and "__gIsInt" in glue.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", sorted(WASM_PROGRAMS))
def test_v7a_wasm_boundary_takes_the_twin(name: str, tmp_path: Path):
    pyths, oracle = _pyths(), _oracle()
    gate_node()
    src = tmp_path / f"{name.replace('-', '_')}.py"
    src.write_text(WASM_PROGRAMS[name], encoding="utf-8")
    py = _run([*oracle, "-X", "utf8", src], tmp_path)
    assert py.returncode == 0, py.stderr
    out = _compile_wasm(pyths, src, RUNTIME_SRC)
    assert _admitted_to_wasm(src), f"{name}: no function was admitted to WASM -- the row proves nothing"
    r = _run(["node", out], tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n"), \
        f"{name}\n  CPython   : {py.stdout!r}\n  PythScribe: {r.stdout!r}"
    # the shipped `pyths run` path too
    rr = _run([pyths, "run", src], tmp_path)
    assert rr.returncode == 0, rr.stderr[-2000:]
    assert rr.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n"), rr.stdout


def test_v7a_admission_never_coerces(tmp_path: Path):
    """A counting box: an object carrying the subclass brand whose every coercion hook counts. The
    exported kernel entry must take the twin (here: the twin's TypeError) with ZERO coercions."""
    pyths = _pyths()
    gate_node()
    src = tmp_path / "k.py"
    src.write_text("def add(a: int, b: int) -> int:\n    return a + b\n"
                   "def tot(xs: list[float]) -> float:\n    t = 0.0\n    for x in xs:\n        t += x\n    return t\n",
                   encoding="utf-8")
    out = _compile_wasm(pyths, src, RUNTIME_SRC)
    assert _admitted_to_wasm(src)
    script = tmp_path / "count.mjs"
    script.write_text(
        f"import {{ add, tot }} from {out.resolve().as_uri()!r};\n"
        "let n = 0;\n"
        "const box = () => { const o = Object.create({ __pysub__: Object, [Symbol.for('pyths.subkind')]: 'x' });\n"
        "  for (const k of ['valueOf', 'toString', 'toJSON']) o[k] = () => { n++; return 1; };\n"
        "  o[Symbol.toPrimitive] = () => { n++; return 1; }; return o; };\n"
        "const lst = () => { const a = [1.5, 2.5]; Object.defineProperty(a, '__pysub__', { value: Array }); return a; };\n"
        "const res = [];\n"
        "for (const [f, args] of [[add, [box(), 2]], [tot, [lst()]]]) {\n"
        "  try { res.push(String(f(...args))); } catch (e) { res.push(e.name); }\n"
        "}\n"
        "console.log(JSON.stringify({ n, res }));\n", encoding="utf-8")
    r = _run(["node", script], tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    import json
    got = json.loads(r.stdout.strip().splitlines()[-1])
    # the admission reads only typeof / the subclass brand: no coercion hook runs on the int box,
    # and the WASM value of add (3) never appears (the JS twin runs on the object and raises); the
    # list subclass reaches the twin, which sums its elements by iteration (4 both ways: the value
    # alone cannot tell the paths apart, the glue mutant `admit_list_sub` does)
    assert got["n"] == 0, got
    assert got["res"][0] != "3", got


def test_v7a_pip_exactness_predicate():
    """The pip engine's ONE exactness predicate answers True (not exact) for every builtin-subclass
    instance, so its ReprMismatch runs the CPython body (I8)."""
    sys.path.insert(0, str(REPO))
    from pythscribe.runtime import _non_exact

    class I(int):
        pass

    class F(float):
        pass

    class S(str):
        pass

    class L(list):
        pass

    assert _non_exact("int", I(1)) and _non_exact("float", F(1.0)) and _non_exact("str", S("a"))
    assert _non_exact("list[int]", L([1])) and _non_exact("list[int]", [I(1)]) and _non_exact("list[float]", [F(1.0)])
    # the near-miss twins: exact values are admitted
    assert not _non_exact("int", 1) and not _non_exact("float", 1.0) and not _non_exact("list[int]", [1, 2])


def test_v7b_host_boundaries(tmp_path: Path):
    pyths = _pyths()
    gate_node()
    src = tmp_path / "host.py"
    src.write_text(HOST_PROGRAM, encoding="utf-8")
    for argv in ([pyths, "run", src],):
        r = _run(argv, tmp_path)
        assert r.returncode == 0, r.stderr[-2000:]
        assert r.stdout.replace("\r\n", "\n") == HOST_EXPECTED, r.stdout
    out = tmp_path / "host.mjs"
    c = _run([pyths, "compile", src, "-o", out, "--no-dts", "--target", "js"], tmp_path)
    assert c.returncode == 0, c.stderr
    _relink(out, RUNTIME_SRC)
    r = _run(["node", out], tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.replace("\r\n", "\n") == HOST_EXPECTED, r.stdout


def _relink(out: Path, runtime: Path):
    base = runtime.resolve().as_uri()
    js = out.read_text(encoding="utf-8").replace('from "pyths-runtime"', f'from "{base}/index.js"')
    # #534 C6: the CR link prologue is a side-effect import (`import "pyths-runtime/crm/<f>";`);
    # normalise it to the `from` form so the rewrite below resolves it like every other subpath
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{base}/{m.group(1)}.js"', js)
    out.write_text(js, encoding="utf-8")


# ---- paired negative controls ------------------------------------------------------------------
RT_MUTANTS = {
    # mark-the-box: the float box carries the #451 exact-float mark
    "mark_the_box": ("runtime.js",
                     '    Object.defineProperty(P, __PY_SUBKIND, { value: kind, enumerable: false, writable: false, configurable: false });\n    const V = (o) => o[__PY_BOXV];',
                     '    Object.defineProperty(P, __PY_SUBKIND, { value: kind, enumerable: false, writable: false, configurable: false });\n'
                     '    if (kind === "float") Object.defineProperty(P, "__pyfloat__", { value: true });\n    const V = (o) => o[__PY_BOXV];',
                     "C-S18"),
    # render-as-object: the native-sink unbox drops the box arm
    "render_as_object": ("operators.js",
                         "        : v !== null && typeof v === \"object\" && v[__PY_SUBKIND] !== undefined && __pyUnbox(v) !== v ? __pyJs(__pyUnbox(v)) : v);",
                         "        : v);",
                         "host"),
    "tojson_dropped": ("runtime.js",
                       '    fix("toJSON", function () { return kind === "float" ? Number(V(this)) : V(this); });\n',
                       "",
                       "host"),
}


@pytest.mark.parametrize("mutant", sorted(RT_MUTANTS))
def test_v7_runtime_mutant_goes_red(mutant: str, tmp_path: Path):
    pyths = _pyths()
    gate_node()
    fname, old, new, prog = RT_MUTANTS[mutant]
    rt = tmp_path / "rt"
    shutil.copytree(RUNTIME_SRC, rt)
    f = rt / fname
    text = f.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{mutant}: the original text is not exactly once in {fname}"
    f.write_text(text.replace(old, new), encoding="utf-8")
    if prog == "host":
        src = tmp_path / "host.py"
        src.write_text(HOST_PROGRAM, encoding="utf-8")
        out = tmp_path / "host.mjs"
        c = _run([pyths, "compile", src, "-o", out, "--no-dts", "--target", "js"], tmp_path)
        assert c.returncode == 0, c.stderr
        _relink(out, rt)
        r = _run(["node", out], tmp_path)
        same = r.returncode == 0 and r.stdout.replace("\r\n", "\n") == HOST_EXPECTED
    else:
        oracle = _oracle()
        src = tmp_path / "p.py"
        src.write_text(WASM_PROGRAMS[prog], encoding="utf-8")
        py = _run([*oracle, "-X", "utf8", src], tmp_path)
        out = _compile_wasm(pyths, src, rt)
        r = _run(["node", out], tmp_path)
        same = r.returncode == 0 and r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n")
    assert not same, f"mutant {mutant} stayed GREEN: the gate would be vacuous"


GLUE_MUTANTS = {
    # admit-to-marshal: the int admission admits (and the marshal coerces) any object
    "admit_int_box": ("C-S14", lambda js: js.replace(
        'const __gIsInt = (x) => typeof x === "bigint" || (typeof x === "number" && Number.isInteger(x));',
        'const __gIsInt = (x) => x != null;')),
    # the container guard dropped: a list subclass is marshalled by its storage
    "admit_list_sub": ("list_sub", lambda js: js.replace(".__pysub__ !== undefined)", ".__pysub__ === Symbol())")),
}


@pytest.mark.parametrize("mutant", sorted(GLUE_MUTANTS))
def test_v7_glue_mutant_goes_red(mutant: str, tmp_path: Path):
    pyths, oracle = _pyths(), _oracle()
    gate_node()
    prog, mut = GLUE_MUTANTS[mutant]
    src = tmp_path / "p.py"
    src.write_text(WASM_PROGRAMS[prog], encoding="utf-8")
    py = _run([*oracle, "-X", "utf8", src], tmp_path)
    out = _compile_wasm(pyths, src, RUNTIME_SRC, glue_mutant=mut)
    r = _run(["node", out], tmp_path)
    same = r.returncode == 0 and r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n")
    assert not same, f"glue mutant {mutant} stayed GREEN: the admission gate would be vacuous"
