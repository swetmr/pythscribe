"""609a — the three lifted A.11 refusal classes, PBT / differential against CPython 3.14.

Plan: `plans/PLAN_609a.md`. Classes: B1 bytes / bytearray methods, B5 builtin iterator objects as
values, R24 seeded random (MT19937). Every program is generated (seeded, `_gen_609a.py`) and run
THREE ways — `pyths run` (the shipped inline runtime), `pyths compile` + node against the package
runtime (`runtime/src`), and `py -3.14` — and the two PythScribe outputs must equal CPython's line
for line. The one tolerance: the `d` lines of the random program (the transcendental distributions,
TRUST.md's transcendental float contract) compare their floats within 1e-9 * max(1, |CPython value|)
(absolute below 1, relative above; a ULP bound cannot hold: `mu + z*sigma` cancels, and the measured
worst case is 512 ULP = 8.9e-16 absolute, see docs/known-limitations.md D5); every int, bool,
structure and every other line is exact.

Paired negative controls (anti-vacuity): each class has a mutant of its ONE runtime authority,
applied to a COPY of `runtime/src`; the same program run against the mutant must DIFFER from
CPython (the differential discriminates the authority, so a green run is not vacuous).

Env: PYTHSCRIBE_PYTHS (the compiler; otherwise `pythscribe.build.find_pyths`), PYTHS_ORACLE_PYTHON
(default `py -3.14` on Windows), node on PATH. PYTHSCRIBE_REQUIRE_ORACLE=1 turns a missing
prerequisite into a failure (conftest.gate).
"""
from __future__ import annotations

import math
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_node
from pythscribe.build import BuildError, find_pyths

import _gen_609a as G

REPO = Path(__file__).resolve().parents[2]
RUNTIME_SRC = REPO / "runtime" / "src"


def _pyths() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
        raise  # unreachable


def _oracle() -> list[str]:
    raw = os.environ.get("PYTHS_ORACLE_PYTHON") or ("py -3.14" if sys.platform == "win32" else "python3.14")
    cmd = [raw] if Path(raw).is_file() else shlex.split(raw)
    try:
        v = subprocess.run([*cmd, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        gate(False, f"CPython 3.14 oracle required (PYTHS_ORACLE_PYTHON={raw!r}: {e})")
        raise  # unreachable
    gate(v.returncode == 0 and v.stdout.split() == ["3", "14"],
         f"CPython 3.14 oracle required (PYTHS_ORACLE_PYTHON={raw!r} answered {v.stdout!r})")
    return cmd


def _run(argv, cwd: Path) -> subprocess.CompletedProcess:
    env = os.environ | {"PYTHS_NO_CACHE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0"}
    return subprocess.run([str(a) for a in argv], cwd=str(cwd), env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)


def _compile_against(pyths: Path, src: Path, runtime: Path, out: Path) -> None:
    """`pyths compile` + rewrite the runtime specifiers onto `runtime` (a runtime/src tree)."""
    r = _run([pyths, "compile", src, "-o", out], src.parent)
    assert r.returncode == 0, f"compile failed:\n{r.stdout}\n{r.stderr}"
    base = runtime.resolve().as_uri()
    js = out.read_text(encoding="utf-8")
    js = js.replace('from "pyths-runtime"', f'from "{base}/index.js"')
    # #534 C6: the CR link prologue is a side-effect import (`import "pyths-runtime/crm/<f>";`);
    # normalise it to the `from` form so the rewrite below resolves it like every other subpath
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{base}/{m.group(1)}.js"', js)
    out.write_text(js, encoding="utf-8")


_FLOAT = re.compile(r"-?\d+\.\d+(?:e[-+]?\d+)?|-?\d+e[-+]?\d+|-?inf|nan")


def _close(a: float, b: float) -> bool:
    """|a - b| <= 1e-9 * max(1, |a|): absolute below 1, relative above. Cancellation in the affine
    tail (`mu + z*sigma`) turns a 1-ULP libm difference into hundreds of ULPs of a small result, but
    never into more than a few ULPs of the OPERANDS, so this bound holds with a ~10^5 margin (measured
    worst 2.9e-15 over 84k draws) and still fails on any wrong draw or wrong formula (O(1) errors)."""
    if math.isnan(a) or math.isnan(b):
        return math.isnan(a) and math.isnan(b)
    return abs(a - b) <= 1e-9 * max(1.0, abs(a))


def test_transcendental_tolerance_is_discriminating():
    """609a r1 B4: the d-line bound accepts the reviewer's cancellation witness (gauss(1, 2) = 3.37e-3,
    256 ULP apart, 1.1e-16 absolute) and rejects a wrong draw (a 1e-6 error) and a sign error."""
    assert _close(0.0033743886697380487, 0.0033743886697379377)
    assert _close(1234.5678, 1234.5678 * (1 + 1e-15))
    assert not _close(0.0033743886697380487, 0.0033743886697380487 + 1e-6)
    assert not _close(2.5, -2.5)
    assert not _close(1e6, 1e6 * (1 + 1e-8))


def _line_eq(cpy: str, got: str) -> bool:
    if cpy == got:
        return True
    # only the transcendental-distribution lines (` d [`) get the documented tolerance
    if " d [" not in cpy:
        return False
    fa, fb = _FLOAT.findall(cpy), _FLOAT.findall(got)
    if len(fa) != len(fb) or _FLOAT.sub("F", cpy) != _FLOAT.sub("F", got):
        return False
    return all(_close(float(x), float(y)) for x, y in zip(fa, fb))


def _diffs(cpy: str, got: str) -> list[str]:
    a, b = cpy.splitlines(), got.splitlines()
    out = []
    for i in range(max(len(a), len(b))):
        x = a[i] if i < len(a) else "<missing>"
        y = b[i] if i < len(b) else "<missing>"
        if not _line_eq(x, y):
            out.append(f"line {i + 1}\n  CPython   : {x[:300]}\n  PythScribe: {y[:300]}")
    return out


PROGRAMS = {
    **{f"bytes_{s}": (lambda s=s: G.bytes_program(s, 700)) for s in (1, 2, 3, 4, 5, 6)},
    **{f"iter_{s}": (lambda s=s: G.iter_program(s, 450)) for s in (1, 2, 3, 4)},
    "random_seeds": lambda: G.random_program(G.SEEDS, 40),
    "random_many": lambda: G.random_many_program(70, 1500),
    # 609a review r1 (B1-B5, S1-S3, S5-S8): one SPOT program, both shipped paths
    "r1_fixes": G.r1_program,
}


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_shipped_paths_match_cpython(name: str, tmp_path: Path):
    """`pyths run` (inline runtime) AND `pyths compile` + node (package runtime) == CPython 3.14."""
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    src = tmp_path / f"{name}.py"
    src.write_text(PROGRAMS[name](), encoding="utf-8")
    py = _run([*oracle, "-X", "utf8", src], tmp_path)
    assert py.returncode == 0, f"the oracle failed on the generated program:\n{py.stderr[-2000:]}"
    assert len(py.stdout.splitlines()) > 20, "an empty differential proves nothing"

    run = _run([pyths, "run", src], tmp_path)
    assert run.returncode == 0, f"pyths run failed:\n{run.stdout[-1500:]}\n{run.stderr[-3000:]}"
    d = _diffs(py.stdout, run.stdout)
    assert not d, f"`pyths run` diverges from CPython at {len(d)} line(s):\n" + "\n".join(d[:12])

    out = tmp_path / f"{name}.mjs"
    _compile_against(pyths, src, RUNTIME_SRC, out)
    node = _run(["node", out], tmp_path)
    assert node.returncode == 0, f"compiled program failed under node:\n{node.stderr[-3000:]}"
    d = _diffs(py.stdout, node.stdout)
    assert not d, f"`pyths compile` diverges from CPython at {len(d)} line(s):\n" + "\n".join(d[:12])


# (file under runtime/src, original text, mutant text, program) — each mutant breaks ONE authority.
MUTANTS = {
    "bytes_space_class": ("operators.js",
                          "function __bSpace(c) { return c === 0x20 || (c >= 0x09 && c <= 0x0d); }",
                          "function __bSpace(c) { return c === 0x20 || (c >= 0x09 && c <= 0x0d && c !== 0x0b); }",
                          "bytes_1"),
    "bytes_identity": ("operators.js",
                       "function __bSelf(self) { return __bIsBA(self) ? __bOut(self, self) : self; }",
                       "function __bSelf(self) { return __bOut(self, self); }",
                       "bytes_2"),
    "iter_type_brand": ("runtime.js",
                        "__PyMapIter.prototype.__pytypeobj__ = pyMap;",
                        "__PyMapIter.prototype.__pytypeobj__ = pyFilter;",
                        "iter_1"),
    "iter_one_shot": ("runtime.js",
                      "        const out = __PY_STAMP.has(s) ? __PY_STAMP.fresh(__pyListCopy(s, this.i)) : Array.prototype.slice.call(s, this.i);\n        this.s = null;",
                      "        const out = __PY_STAMP.has(s) ? __PY_STAMP.fresh(__pyListCopy(s, this.i)) : Array.prototype.slice.call(s, this.i);",
                      "iter_2"),
    "mt_tempering": ("stdlib/random.js",
                     "y ^= (y << 7) & 0x9d2c5680;",
                     "y ^= (y << 7) & 0x9d2c5780;",
                     "random_seeds"),
    "mt_init_by_array": ("stdlib/random.js",
                         "mt[i] = ((mt[i] ^ Math.imul(p, 1664525)) + key[j] + j) | 0;",
                         "mt[i] = ((mt[i] ^ Math.imul(p, 1664527)) + key[j] + j) | 0;",
                         "random_many"),
    # ---- 609a review r1: one mutant per fixed class ----
    "r1_slice_sink": ("runtime.js",  # B1: the slice sink of iterators / generators / non-sequences
                      "    if (obj == null || typeof obj === \"function\" || obj?.__pyiter__ === true || __isJsGenerator(obj)\n"
                      "        || (typeof obj !== \"string\" && typeof obj.length !== \"number\")) {",
                      "    if (false) {",
                      "r1_fixes"),
    "r1_param_ops": ("stdlib/random.js",  # B2: Number() coercion instead of the operators authority
                     "        const d = __s(b, a);",
                     "        const d = Number(b) - Number(a);",
                     "r1_fixes"),
    "r1_static_arity": ("operators.js",  # B3: the bytes static-method arity authority
                        "        if (n !== 2) throw new TypeError_(`maketrans expected 2 arguments, got ${n}`);",
                        "",
                        "r1_fixes"),
    "r1_iter_type_call": ("runtime.js",  # B3: calling an unnamed iterator type object
                          "function () { throw new TypeError_(`cannot create '${n}' instances`); }",
                          "function () { return null; }",
                          "r1_fixes"),
    "r1_random_ctor": ("stdlib/random.js",  # B5: Random.__init__(self, x=None)
                       "        } else if (n > 1) {",
                       "        } else if (n > 9) {",
                       "r1_fixes"),
    "r1_iter_brand": ("runtime.js",  # S1: the cross-instance brand
                      'Object.defineProperty(__PyIterBase.prototype, "__pyiter__", { value: true, enumerable: false });',
                      "",
                      "iter_1"),
}


@pytest.mark.parametrize("mutant", sorted(MUTANTS))
def test_mutant_runtime_goes_red(mutant: str, tmp_path: Path):
    """The paired negative control: a one-site mutant of the class's authority makes the SAME
    differential diverge from CPython."""
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    rel, old, new, prog = MUTANTS[mutant]
    rt = tmp_path / "rt"
    shutil.copytree(RUNTIME_SRC, rt, ignore=shutil.ignore_patterns("*.test.mjs", "*.map", "fixtures"))
    target = rt / rel
    text = target.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"mutant anchor drifted in runtime/src/{rel}: {old!r}"
    target.write_text(text.replace(old, new), encoding="utf-8")

    src = tmp_path / f"{prog}.py"
    src.write_text(PROGRAMS[prog](), encoding="utf-8")
    py = _run([*oracle, "-X", "utf8", src], tmp_path)
    assert py.returncode == 0, py.stderr[-1500:]
    out = tmp_path / f"{prog}.mjs"
    _compile_against(pyths, src, rt, out)
    node = _run(["node", out], tmp_path)
    d = _diffs(py.stdout, node.stdout) if node.returncode == 0 else ["the mutant crashed"]
    assert d, f"mutant {mutant} left the differential GREEN — the control is vacuous"


def test_getrandbits_large_is_linear(tmp_path: Path):
    """609a r1 S8: getrandbits(2**26) through `pyths run` returns CPython's value well inside 60 s (the
    pre-fix `v << 32n | w` assembly was quadratic: 2**31 - 1 bits never finished). The paired control:
    the quadratic assembly, swapped into a runtime copy, misses the same deadline."""
    pyths = _pyths()
    oracle = _oracle()
    gate_node()
    src = tmp_path / "big.py"
    src.write_text("import random\nprint(random.Random(5).getrandbits(1 << 26) % 1000003)\n", encoding="utf-8")
    py = _run([*oracle, src], tmp_path)
    r = subprocess.run([str(pyths), "run", str(src)], cwd=str(tmp_path), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout == py.stdout, (r.stdout, r.stderr[-500:], py.stdout)

    rt = tmp_path / "rt"
    shutil.copytree(RUNTIME_SRC, rt, ignore=shutil.ignore_patterns("*.test.mjs", "*.map", "fixtures"))
    target = rt / "stdlib" / "random.js"
    text = target.read_text(encoding="utf-8")
    old = '        return __norm(BigInt("0x" + hex.join("")));'
    assert text.count(old) == 1, "S8 control anchor drifted"
    quad = '        let v = 0n; for (const h of hex) v = (v << 32n) | BigInt("0x" + h); return __norm(v);'
    target.write_text(text.replace(old, quad), encoding="utf-8")
    out = tmp_path / "big.mjs"
    _compile_against(pyths, src, rt, out)
    with pytest.raises(subprocess.TimeoutExpired):
        subprocess.run(["node", str(out)], capture_output=True, text=True, timeout=60)
