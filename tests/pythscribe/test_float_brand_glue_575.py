"""#575 (plan PLAN_wasm_gate_g3.md C3) — the glue's brand-only float box through the SHIPPED
`pyths compile --target js+wasm` output under node.

`__f64Box` builds `__PyFloatW` (the `__pyfloat__` brand, none of PyFloat's dunders) for every
integer-valued f64 returned from WASM. The SPOT drives a compiled JS caller that consumes the WASM
kernel's return through `if`, the ternary, `not`, `bool()`, unary `-`/`+` and `abs()` and compares
with CPython. The paired controls run the SAME shipped artifacts against a COPY of the runtime with
one brand arm deleted (`pyBool`, then `pyNeg`) and must go RED.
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

RUNTIME_SRC = REPO / "runtime" / "src"

SRC = '''
def k(xs: list[float]) -> float:
    return xs[0]

def truth(v) -> str:
    if v:
        return "T"
    return "F"

def probe() -> list:
    a = k([0.0])
    b = k([5.0])
    c = k([-0.0])
    return [truth(a), "T" if k([0.0]) else "F", not k([0.0]), repr(-b), repr(+b), repr(abs(c)), repr(-c), bool(c)]
'''

# CPython 3.14 on the same source (k = identity on xs[0]); checked with `py -3.14`:
# ['F', 'F', True, '-5.0', '5.0', '0.0', '0.0', False]
CPYTHON = ["F", "F", True, "-5.0", "5.0", "0.0", "0.0", False]


def _pyths() -> Path:
    try:
        p = find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(shutil.which("node") is not None, "node required for the glue lane")
    return p


def _rewire(path: Path, index: Path) -> None:
    js = path.read_text(encoding="utf-8")
    js = re.sub(r'from\s+["\']pyths-runtime["\']', f'from "{index.as_uri()}"', js)
    path.write_text(js, encoding="utf-8")


def _build(d: Path, runtime_src: Path) -> Path:
    (d / "k.ps").write_text(SRC, encoding="utf-8")
    r = subprocess.run([str(_pyths()), "compile", str(d / "k.ps"), "--target", "js+wasm", "-o", str(d / "k.js")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    glue = (d / "k.glue.js").read_text(encoding="utf-8")
    # The witness must really cross the WASM boundary through the brand-only box.
    # W1 r10: the box extends THE shared float-box base (plans/RCA_W1.md section 9; still a Number subclass with only
    # the brand: the base adds a private field and a static, none of PyFloat's dunders)
    assert "class __PyFloatW extends Number { #pyFloatBrand;" in glue and "__f64Box" in glue
    assert "__pyFloatBoxRegistry(__PyFloatW.__pyIsBox);" in glue  # W1 r11: the class registers its checker once
    assert 'from "./k.glue.js"' in (d / "k.js").read_text(encoding="utf-8")
    for f in ("k.js", "k.glue.js"):
        _rewire(d / f, runtime_src / "index.js")
    return d / "k.js"


def _probe(mod: Path) -> list:
    code = f"const m = await import({json.dumps(mod.as_uri())});\nconsole.log(JSON.stringify(m.probe()));\n"
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _runtime_copy(dst: Path, edits: dict[str, tuple[str, str]]) -> Path:
    """A copy of runtime/src/*.js (+ stdlib) with each `file: (old, new)` edit applied once."""
    shutil.copytree(RUNTIME_SRC, dst, ignore=shutil.ignore_patterns("*.test.*", "*.map", "*fixture*"))
    for name, (old, new) in edits.items():
        p = dst / name
        js = p.read_text(encoding="utf-8")
        assert js.count(old) == 1, f"the control's anchor is missing from runtime/src/{name}: {old[:80]}"
        p.write_text(js.replace(old, new, 1), encoding="utf-8")
    return dst


PYBOOL_ARM = "    if (x.__pyfloat__ === true) return __pyFnCall(__pyExcHost(x.valueOf), x) !== 0;\n"
PYNEG_ARM = "    if (a != null && a.__pyfloat__ === true) return __pyF(-__pyFnCall(__pyExcHost(a.valueOf), a));\n"


def test_spot_glue_float_box_matches_cpython(tmp_path):
    assert _probe(_build(tmp_path, RUNTIME_SRC)) == CPYTHON


@pytest.mark.parametrize("which", ["pyBool", "pyNeg"])
def test_control_deleting_brand_arm_goes_red(tmp_path, which):
    edits = {"types.js": (PYBOOL_ARM, "")} if which == "pyBool" else {"operators.js": (PYNEG_ARM, "")}
    rt = _runtime_copy(tmp_path / "rt", edits)
    out = tmp_path / "out"
    out.mkdir()
    got = _probe(_build(out, rt))
    assert got != CPYTHON, f"control stayed GREEN with the {which} brand arm deleted"
    if which == "pyBool":
        assert got[:3] == ["T", "T", False], got  # the #575 witness: `if k([0.0])` taken
    else:
        assert got[3] == "-5", got                 # -box(5) -> int -5
