"""A.11 "cheap batch" — the loud crash classes v0.2.10 fixes (plan/v0.2.10_plan.md §9, 2026-10-15),
pinned through the SHIPPED compiler: #536 (unsupported stdlib import -> compile-time refusal), #537
(codegen emitted invalid JS), #538 (builtin exception names unbound; SystemExit at top level;
`__name__`), builtin `hash()`, #539 (missing method on a builtin type -> CPython AttributeError, not
"X is not a function"), #567 (gate_registry: an installed node_modules bin is a tool, not a repo
script).

Every SPOT is RED on the pre-batch compiler (main 2ac7924d: the program loads with
ERR_MODULE_NOT_FOUND / a SyntaxError / a ReferenceError, or `hash` is refused) and GREEN on this
branch; the differential rows compare LIVE against CPython 3.14, never a recorded value. The drift
tests bind the three machine-readable sources (`cpython_stdlib_names.rs`, the runtime's exception
class declarations, the stdlib shims' export surface) to their authority (the oracle / node).

Env: PYTHSCRIBE_PYTHS (the compiler; otherwise `pythscribe.build.find_pyths`), PYTHS_ORACLE_PYTHON
(the CPython 3.14 oracle; default `py -3.14` on Windows), node on PATH. PYTHSCRIBE_REQUIRE_ORACLE=1
turns a missing prerequisite into a failure (conftest.gate).
"""
from __future__ import annotations

import builtins
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_node
from pythscribe.build import BuildError, find_pyths

REPO = Path(__file__).resolve().parents[2]
RUNTIME_JS = REPO / "runtime" / "src" / "runtime.js"
EMIT_RS = REPO / "crates" / "pyths_codegen_js" / "src" / "emit.rs"
STDLIB_NAMES_RS = REPO / "crates" / "pyths_codegen_js" / "src" / "cpython_stdlib_names.rs"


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
         f"CPython 3.14 oracle required (PYTHS_ORACLE_PYTHON={raw!r} answered {v.stdout!r} {v.stderr[-200:]!r})")
    return cmd


def _run(argv: list[str], cwd: Path, timeout: int = 180) -> subprocess.CompletedProcess:
    env = os.environ | {"PYTHS_NO_CACHE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0",
           "PYTHONUTF8": "1"}
    return subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def _norm(s: str) -> str:
    return s.replace("\r\n", "\n")


def _write(tmp: Path, name: str, src: str) -> Path:
    p = tmp / name
    p.write_text(src, encoding="utf-8", newline="\n")
    return p


def _compile(tmp: Path, src: str, name: str = "prog.ps") -> tuple[subprocess.CompletedProcess, Path]:
    p = _write(tmp, name, src)
    out = p.with_suffix(".mjs")
    r = _run([str(_pyths()), "compile", "--target", "js", str(p), "-o", str(out), "--no-dts"], tmp)
    return r, out


def _check(tmp: Path, src: str) -> subprocess.CompletedProcess:
    p = _write(tmp, "chk.ps", src)
    return _run([str(_pyths()), "check", str(p)], tmp)


def _run_ps(tmp: Path, src: str) -> subprocess.CompletedProcess:
    gate_node()
    p = _write(tmp, "run.ps", src)
    return _run([str(_pyths()), "run", str(p)], tmp)


def _cpython(tmp: Path, src: str) -> subprocess.CompletedProcess:
    p = _write(tmp, "oracle.py", src)
    return _run([*_oracle(), "-X", "utf8", str(p)], tmp)


def _assert_same_stdout(tmp: Path, src: str) -> None:
    """The live differential: `pyths run` prints exactly what CPython 3.14 prints (and both exit 0)."""
    py = _cpython(tmp, src)
    assert py.returncode == 0, f"oracle failed: {py.stderr[-500:]}"
    ps = _run_ps(tmp, src)
    assert ps.returncode == 0, f"pyths run failed: {ps.stderr[-800:]}"
    assert _norm(ps.stdout) == _norm(py.stdout)


def _refused(r: subprocess.CompletedProcess, *needles: str) -> None:
    assert r.returncode in (1, 2), f"expected a compile-time refusal, got rc {r.returncode}: {r.stderr[-400:]}"
    assert "panicked" not in r.stderr
    assert "Node.js execution failed" not in r.stderr, "refusal must come from the COMPILE phase"
    for n in needles:
        assert n in r.stderr, f"diagnostic does not name {n!r}: {r.stderr[-600:]}"


# ───────────────────────────────────────────── #536: unsupported stdlib imports refuse at compile time

@pytest.mark.parametrize("src, needle", [
    ("import pprint\nprint(1)\n", "standard-library module 'pprint' is not supported"),
    ("import os.path\nprint(1)\n", "'os.path' is not supported"),
    ("from collections.abc import Iterable\nprint(1)\n", "'collections.abc' is not supported"),
    # 609b ships a minimal `types` (coroutine, CoroutineType): every other name is the #536
    # missing-name refusal, still at compile time.
    ("from types import SimpleNamespace\nprint(1)\n", "`types` module has no attribute 'SimpleNamespace'"),
    ("import typing\nprint(1)\n", "'typing' is not supported"),
    # interpreter-provided dunder modules are never npm packages (were mangled to a `--main--` package)
    ("import __main__\nprint(1)\n", "'__main__' is not supported"),
    ("import __hello__\nprint(1)\n", "'__hello__' is not supported"),
], ids=["pprint", "os.path", "collections.abc", "types", "typing-namespace", "dunder-main", "frozen-hello"])
def test_536_unsupported_stdlib_module_refused(tmp_path, src, needle):
    r, out = _compile(tmp_path, src)
    _refused(r, needle, "see the coverage policy in docs/known-limitations.md")
    assert not out.exists(), "a refused program must not leave an artifact"
    _refused(_check(tmp_path, src), needle)


@pytest.mark.parametrize("src, needles", [
    ("from sys import nosuch\nprint(1)\n", ("`from sys import nosuch`", "'nosuch'", "`sys` module")),
    ("import sys\nprint(sys.getsizeof(1))\n", ("`sys.getsizeof`", "'getsizeof'")),
    ("import math as m\nprint(m.nosuch)\n", ("`m.nosuch`", "`math` module")),
    # a single-underscore name is checked like any other (only dunders are module-protocol attributes)
    ("import sys\nprint(sys._getframe())\n", ("`sys._getframe`", "'_getframe'")),
    ("from sys import _getframe\nprint(1)\n", ("`from sys import _getframe`", "'_getframe'")),
], ids=["from-import-missing-name", "module-attr-call", "aliased-module-attr", "private-attr", "private-from"])
def test_536_missing_export_refused(tmp_path, src, needles):
    _refused(_compile(tmp_path, src)[0], *needles)
    _refused(_check(tmp_path, src), *needles)


def test_536_twins_still_compile_and_run(tmp_path):
    # the admitted neighbours: a runtime module, a real export, a re-exported alias (random.normalvariate
    # was dropped by the old export parser), asyncio, the compile-time-erased from-forms, a dunder read
    src = ("from __future__ import annotations\n"
           "from typing import List\n"
           "from dataclasses import dataclass\n"
           "import math\n"
           "import sys\n"
           "from sys import argv\n"
           "import random\n"
           "from random import normalvariate\n"
           "import asyncio\n"
           "print(math.floor(2.5), sys.__name__, type(argv).__name__, callable(normalvariate), "
           "callable(random.normalvariate))\n")
    _assert_same_stdout(tmp_path, src)


def _oracle_eval(expr: str) -> object:
    cmd = _oracle()
    r = subprocess.run([*cmd, "-c", f"import json, sys, builtins; print(json.dumps({expr}))"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_cpython_stdlib_names_match_oracle():
    """`cpython_stdlib_names.rs` IS CPython 3.14's `sys.stdlib_module_names` — the machine-readable source
    of the #536 refusal; a stale list fails here."""
    body = STDLIB_NAMES_RS.read_text(encoding="utf-8")
    embedded = set(re.findall(r'^\s+"([A-Za-z0-9_.]+)",$', body, re.M))
    oracle = set(_oracle_eval("sorted(sys.stdlib_module_names)"))
    assert embedded == oracle, f"only embedded: {sorted(embedded - oracle)}; only oracle: {sorted(oracle - embedded)}"


def _stdlib_modules() -> list[str]:
    src = EMIT_RS.read_text(encoding="utf-8")
    m = re.search(r"const STDLIB_MODULES: &\[&str\] = &\[(.*?)\];", src, re.S)
    assert m, "STDLIB_MODULES not found in emit.rs"
    return re.findall(r'"([a-z_]+)"', m.group(1))


def _node_exports(module: str) -> list[str]:
    gate_node()
    js = REPO / "runtime" / "src" / "stdlib" / f"{module}.js"
    r = subprocess.run(["node", "--input-type=module", "-e",
                        f"import * as m from {json.dumps(js.resolve().as_uri())}; "
                        "console.log(JSON.stringify(Object.keys(m)))"],
                       capture_output=True, text=True, timeout=120, cwd=str(REPO))
    assert r.returncode == 0, r.stderr
    return [k for k in json.loads(r.stdout) if not k.startswith("_")]


@pytest.mark.parametrize("module", _stdlib_modules())
def test_stdlib_export_surface_matches_runtime(tmp_path, module):
    """DRIFT TEST. Since linc (main, f502fb561) THE authority of what `from X import ...` admits is the LINC
    inclusion table (admission/inclusion.json axis A, built from the runtime + binary by execution), a subset of
    what node exports from runtime/src/stdlib/X.js. Every admitted name must be importable (a parser that misses
    an export form -- `export { a as b }` on main -- fails here); every exported name the table does NOT admit is
    the loud `LINC:A:X.name` refusal (an export the table forgot is RED, never a silent gap); a name node does not
    export is refused too (the gate is live, not vacuous)."""
    names = _node_exports(module)
    assert names, f"{module} exports nothing?"
    table = json.loads((REPO / "admission" / "inclusion.json").read_text(encoding="utf-8"))["A"]
    admitted = sorted(n for n in table.get(module, []) if not n.startswith("_"))
    assert admitted, f"the inclusion table admits nothing of {module}"
    assert set(admitted) <= set(names), f"admitted but not exported by {module}.js: {sorted(set(admitted) - set(names))}"
    # a name that is also a builtin is imported inside a function; at MODULE level it either compiles or is refused by
    # its own key (`compile`, `exit`: a builtin the runtime does not have, so a read before the binding has no answer)
    shadow = [n for n in admitted if hasattr(builtins, n)]
    src = "".join(f"from {module} import {n}\n" for n in admitted if n not in shadow)
    src += "def f():\n" + "".join(f"    from {module} import {n}\n" for n in shadow) + "    return 1\nprint(f())\n"
    r, _ = _compile(tmp_path, src, f"surf_{module}.ps")
    assert r.returncode == 0, f"an admitted export of {module} was refused:\n{r.stderr[-800:]}"
    for n in shadow:
        top, _ = _compile(tmp_path, f"from {module} import {n}\n", f"shadow_{module}_{n}.ps")
        if top.returncode != 0:
            _refused(top, f"LINC:B:builtins.{n}")
    evicted = sorted(set(names) - set(admitted))
    if evicted:
        r2, _ = _compile(tmp_path, "".join(f"from {module} import {n}\n" for n in evicted) + "print(1)\n",
                         f"evicted_{module}.ps")
        assert r2.returncode in (1, 2), r2.stderr[-400:]
        missing = [n for n in evicted if f"LINC:A:{module}.{n}" not in r2.stderr]
        assert not missing, f"exported, not admitted, and not the LINC refusal: {missing}\n{r2.stderr[-800:]}"
    _refused(_compile(tmp_path, f"from {module} import zz_not_an_export\n", f"miss_{module}.ps")[0],
             "'zz_not_an_export'")


# ───────────────────────────────────────────── #537: codegen never emits unloadable JS

@pytest.mark.parametrize("src", [
    # range(*t): the for-range fast path bound `...pyTuple` to a const
    "t = (1, 4)\nfor i in range(*t):\n    print(i)\nfor j in range(*(0, 6, 2)):\n    print(j)\n",
    # lambda: (yield x) is a generator function, bound to the receiver inside a method
    "def f():\n    x = lambda: (yield 3)\n    g = x()\n    print(next(g))\n    try:\n        next(g)\n"
    "    except StopIteration:\n        print('done')\nf()\n"
    "class C:\n    def __init__(self):\n        self.k = 7\n    def m(self):\n        return lambda: (yield self.k)\n"
    "print(next(C().m()()))\n",
    # a starred NESTED pattern in an unpacking target
    "(*(a, b),) = 1, 2\nprint(a, b)\n*(c, d), e = 1, 2, 3\nprint(c, d, e)\n(x, y), z = 'XY', 'Z'\nprint(x, y, z)\n"
    "(*(p, q),) = 'XY'\nprint(p, q)\n",
    # nested tuple targets with a NON-literal source: arity-checked at every level, and two such
    # statements in one scope (each hoists its own temp — nk AssignmentsTest32)
    "def src():\n    return 'this', 'that'\n(a, b), c = ['XY', 'Z']\nprint(a, b, c)\n"
    "(d, e), f = list('xy'), 3\nprint(d, e, f)\n"
    "try:\n    (g, h), i = src()\nexcept ValueError as ex:\n    print(ex)\n"
    "def inner():\n    (p, q), r = ['ab', 1]\n    (s, t), u = ['cd', 2]\n    return p, q, r, s, t, u\nprint(inner())\n",
    # await inside a list/dict/set comprehension in an async def (implicitly async comprehensions)
    "import asyncio\nasync def f(i):\n    return i * 2\nasync def main():\n    xs = [await f(i) for i in range(4)]\n"
    "    print(xs)\n    d = {i: await f(i) for i in range(3)}\n    print(d)\n"
    "    s = {await f(i) for i in range(3) if i > 0}\n    print(sorted(s))\n"
    "    ys = [j for j in range(2) for k in [await f(j)]]\n    print(ys)\nasyncio.run(main())\n",
    # augmented assignment through a slice (nk InplaceOperationsTest): container + bounds evaluated once,
    # read, in-place op, store back — never a call as the JS assignment target
    "h = [1, 2, 3, 4]\nh[1:2] += (2, 3)\nh[:1] *= 2\nalias = h\nh[2:] += [7]\nprint(h, alias is h)\n"
    "calls = []\ndef g():\n    calls.append('g')\n    return h\ndef lo():\n    calls.append('lo')\n    return 0\n"
    "g()[lo():2] += ['z']\nprint(h, calls)\nt = list(range(6))\nt[::2] += []\nprint(t)\n"
    "try:\n    t[::2] += [1]\nexcept ValueError as e:\n    print(e)\n"
    # CPython's order: t, a, b, load, v, op, store (#594)
    "log = []\nclass Seq:\n    def __getitem__(self, k):\n        log.append('load')\n        return Acc()\n"
    "    def __setitem__(self, k, v):\n        log.append('store')\nclass Acc:\n    def __iadd__(self, o):\n"
    "        log.append('op')\n        return self\ndef tt():\n    log.append('t')\n    return Seq()\n"
    "def a():\n    log.append('a')\n    return 0\ndef b():\n    log.append('b')\n    return 2\n"
    "def v():\n    log.append('v')\n    return 1\ntt()[a():b()] += v()\nprint(log)\n",
    # the store sink both slice forms share: an immutable receiver is CPython's TypeError (a tuple was
    # spliced IN PLACE -- silent -- and a str hit the host's "arr.splice is not a function")
    "tu = (1, 2, 3)\nfor i in range(4):\n    try:\n        if i == 0:\n            tu[0:1] += (9,)\n"
    "        elif i == 1:\n            tu[0:1] = (9,)\n        elif i == 2:\n            s = 'abc'\n"
    "            s[0:1] = 'z'\n        else:\n            n = None\n            n[0:1] = [1]\n"
    "    except TypeError as e:\n        print(e)\nprint(tu)\nl = [1, 2]\nl[0:1] = (7, 8)\nprint(l)\n"
    # the delete sink of the same class (`del tu[0:1]` spliced the tuple in place)
    "try:\n    del tu[0:1]\nexcept TypeError as e:\n    print(e)\nprint(tu)\ndel l[::2]\nprint(l)\n",
], ids=["range-star", "lambda-yield", "nested-star-target", "await-in-comprehension", "nested-nonliteral-source",
        "slice-augassign", "slice-store-immutable"])
def test_537_lowering_classes_match_cpython(tmp_path, src):
    r, out = _compile(tmp_path, src)
    assert r.returncode == 0, r.stderr[-600:]
    chk = subprocess.run(["node", "--check", str(out)], capture_output=True, text=True)
    assert chk.returncode == 0, f"emitted JS does not parse:\n{chk.stderr[-600:]}"
    _assert_same_stdout(tmp_path, src)


def test_537_class_body_control_flow_is_refused(tmp_path):
    # an `if` that binds a method ran INSIDE the JS class body (SyntaxError at load): now a compile-time refusal
    src = "class K:\n    if True:\n        def m(self):\n            return 1\nprint(K().m())\n"
    _refused(_compile(tmp_path, src)[0], "`if` statement directly in a class body", "class `K`")  # relprep0210a (4c4385c60): no internal ids in messages
    # the admitted neighbours: a class-body expression statement and a plain attribute
    _assert_same_stdout(tmp_path, "class K:\n    x = 2\n    print('body')\n    def m(self):\n        return self.x\n"
                                  "print(K().m())\n")


def _corpus_programs(corpus: str) -> list[Path]:
    root = REPO / "tests" / "conformance" / corpus
    cfg = json.loads((root / "corpus.json").read_text(encoding="utf-8"))
    base = root / cfg.get("programs_dir", "programs")
    out: list[Path] = []
    for g in cfg.get("globs", ["*.py"]):
        out.extend(sorted(base.glob(g)))
    return out


def _strip_js_literals(js: str) -> str:
    """Blank out string / template literals and comments (good enough for compiler output, which emits no
    regex literals in assignment position): the call-target scan below must not match inside a printed
    string such as "f(x) = 1"."""
    out: list[str] = []
    i, n = 0, len(js)
    while i < n:
        c = js[i]
        if c in "'\"`":
            q = c
            i += 1
            while i < n and js[i] != q:
                i += 2 if js[i] == "\\" else 1
            i += 1
            out.append('""')
        elif js.startswith("//", i):
            j = js.find("\n", i)
            i = n if j < 0 else j
        elif js.startswith("/*", i):
            j = js.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


# A CALL as an assignment target (`pySlice(h, 1, 2, null) += v`): V8 parses it (web compat) and throws
# `ReferenceError: Invalid left-hand side in assignment` only when the statement RUNS, so `node --check`
# alone is blind to it (nk InplaceOperationsTest passed --check and crashed at load).
_CALL_TARGET_RE = re.compile(r"\)\s*(?:\*\*|<<|>>>|>>|&&|\|\||\?\?|[-+*/%&|^])?=(?![=>])")


def _call_assignment_targets(js: str) -> list[str]:
    code = _strip_js_literals(js)
    return [code[max(0, m.start() - 60):m.end() + 10].replace("\n", " ") for m in _CALL_TARGET_RE.finditer(code)]


@pytest.mark.parametrize("corpus", ["micropython", "nuitka_basics", "rustpython", "p2w_golden"])
def test_537_every_compiled_corpus_module_parses(tmp_path, corpus):
    """BOUNDARY CONTROL for #537: every program of the corpus that `pyths compile` accepts yields a module
    node's parser accepts (`node --check`) and that has no call expression as an assignment target (V8 defers
    that early error to run time, so --check cannot see it). A green compile must never produce unloadable JS."""
    gate_node()
    progs = _corpus_programs(corpus)
    assert len(progs) > 10, corpus
    pyths = _pyths()
    bad: list[str] = []
    compiled = 0
    for p in progs:
        out = tmp_path / (p.stem + ".mjs")
        r = _run([str(pyths), "compile", "--target", "js", str(p), "-o", str(out), "--no-dts"], tmp_path, timeout=120)
        if r.returncode != 0 or not out.exists():
            continue  # a refusal is loud by design; a crash is the harness's business, not this parser gate
        compiled += 1
        chk = subprocess.run(["node", "--check", str(out)], capture_output=True, text=True, timeout=120)
        if chk.returncode != 0:
            bad.append(f"{p.name}: {chk.stderr.strip().splitlines()[-1][:160] if chk.stderr.strip() else '?'}")
        for hit in _call_assignment_targets(out.read_text(encoding="utf-8")):
            bad.append(f"{p.name}: call as an assignment target (a run-time ReferenceError): {hit}")
        out.unlink(missing_ok=True)
    assert compiled > 0
    assert not bad, f"{len(bad)} compiled module(s) of {corpus} do not parse:\n" + "\n".join(bad[:20])


def test_537_call_target_scan_is_not_vacuous():
    """Paired control for the scan above: it flags the pre-fix InplaceOperationsTest shape and ignores the
    look-alikes compiler output legitimately contains (comparison, arrow, a printed string, a comment)."""
    assert _call_assignment_targets("pySlice(h, 1, 2, null) += pyTuple(2, 3);\nf(x)=1;")
    assert len(_call_assignment_targets("a(b) **= 2; c(d) ??= 3;")) == 2
    assert not _call_assignment_targets(
        'if (f(x) === 1) {}\nconst g = (a) => a;\npyPrint("f(x) = 1");\n// h(y) = 2\nx = (y) >= 2;')


# ───────────────────────────────────────────── #538: builtin exception names, SystemExit, __name__

def test_538_system_exit_statuses(tmp_path):
    r = _run_ps(tmp_path, "print('a')\nraise SystemExit\n")
    assert (r.returncode, _norm(r.stdout), r.stderr.strip()) == (0, "a\n", "")
    r = _run_ps(tmp_path, "import sys\nprint('x')\nsys.exit(3)\n")
    assert (r.returncode, _norm(r.stdout)) == (3, "x\n"), r.stderr[-300:]
    assert "Node.js execution failed" not in r.stderr, "sys.exit(3) is a silent status, not a crash report"
    r = _run_ps(tmp_path, "raise SystemExit(0)\n")
    assert r.returncode == 0
    r = _run_ps(tmp_path, "import sys\nsys.exit('bye')\n")
    assert r.returncode == 1 and r.stderr.startswith("bye"), (r.returncode, r.stderr[:200])
    # SystemExit raised from inside a function, caught by `except BaseException`, re-raised: still the status
    r = _run_ps(tmp_path, "def f():\n    raise SystemExit(5)\ntry:\n    f()\nexcept BaseException as e:\n"
                          "    print('code', e.code)\n    raise\n")
    assert (r.returncode, _norm(r.stdout)) == (5, "code 5\n")


def test_538_except_exception_lets_base_only_through(tmp_path):
    # (each class is raised DIRECTLY: calling a class held in a variable is #540, a different class)
    src = ("def probe(n):\n"
           "    try:\n"
           "        if n == 0:\n            raise KeyboardInterrupt('x')\n"
           "        if n == 1:\n            raise SystemExit('x')\n"
           "        if n == 2:\n            raise GeneratorExit('x')\n"
           "        if n == 3:\n            raise MemoryError('x')\n"
           "        raise EOFError('x')\n"
           "    except Exception as e:\n        print('Exception', type(e).__name__)\n"
           "    except BaseException as e:\n        print('BaseException', type(e).__name__, e.args)\n"
           "for n in range(5):\n    probe(n)\n"
           "try:\n    raise FileNotFoundError(2, 'No such file', 'x.txt')\nexcept OSError as e:\n"
           "    print(type(e).__name__, e.errno, e.strerror, e.filename, str(e))\n"
           "print(issubclass(ModuleNotFoundError, ImportError), issubclass(BrokenPipeError, OSError),\n"
           "      issubclass(RecursionError, RuntimeError), issubclass(UserWarning, Exception),\n"
           "      isinstance(EOFError(), Exception), isinstance(KeyboardInterrupt(), Exception))\n"
           "e = MemoryError('m')\nprint(repr(e), e.args)\n")
    _assert_same_stdout(tmp_path, src)


def test_538_dunder_name_is_main_for_the_entry_module(tmp_path):
    _assert_same_stdout(tmp_path, "print(__name__)\nif __name__ == '__main__':\n    print('main')\n"
                                  "def f():\n    __name__ = 'local'\n    return __name__\nprint(f(), __name__)\n")


def _runtime_exception_tree() -> dict[str, str]:
    """{python name: python parent name} from the runtime's column-0 `class X extends Y {` declarations
    whose next line stamps `static __name__` — exactly what emit.rs `builtin_exception_names` reads."""
    lines = RUNTIME_JS.read_text(encoding="utf-8").splitlines()
    js: dict[str, tuple[str, str]] = {}
    for i, line in enumerate(lines):
        m = re.match(r"^class (\w+) extends (\w+)\s*\{", line)
        if not m or i + 1 >= len(lines):
            continue
        n = re.match(r'^\s*static __name__ = "(\w+)";', lines[i + 1])
        if n:
            js[m.group(1)] = (n.group(1), m.group(2))
    tree: dict[str, str] = {}
    for jsname, (py, parent) in js.items():
        # rooted at BaseException?
        cur, hops = jsname, 0
        while cur in js and cur != "BaseException" and hops < 64:
            cur = js[cur][1]
            hops += 1
        if cur == "BaseException":
            tree[py] = "object" if py == "BaseException" else js[parent][0] if parent in js else parent
    return tree


REQUIRED_538 = {"SystemExit", "KeyboardInterrupt", "GeneratorExit", "EOFError", "MemoryError", "OSError",
                "FileNotFoundError", "FileExistsError", "PermissionError", "TimeoutError", "ImportError",
                "ModuleNotFoundError", "RecursionError", "BufferError", "SystemError", "Warning", "UserWarning",
                "DeprecationWarning", "ConnectionError", "BrokenPipeError"}


# CPython 3.14 builtin exceptions the runtime does NOT declare, each with its reason. The drift test below
# requires every OTHER builtin exception, so a class CPython adds (or one dropped from the runtime) fails.
NOT_DECLARED_538 = {
    # except* / exception groups are a separate feature (not lowered): the name is a loud NameError
    "ExceptionGroup", "BaseExceptionGroup",
}


# CPython builtin names that are ALIASES of an exception class (bound under a name != its __name__), keyed to
# the class. The runtime binds every one except these, each with its reason.
NOT_BOUND_ALIASES = {
    # Windows-only CPython alias of OSError (absent on POSIX CPython); a web target has no platform split
    "WindowsError",
}


def _runtime_exception_aliases() -> dict[str, str]:
    """{alias: python class name} from the runtime's column-0 `const X = Y;` lines whose Y is a declared
    exception class -- exactly what emit.rs `builtin_exception_names` reads as bound alias names."""
    src = RUNTIME_JS.read_text(encoding="utf-8")
    decl = dict(re.findall(r'^class (\w+) extends \w+\s*\{\n\s*static __name__ = "(\w+)";', src, re.M))
    return {a: decl[t] for a, t in re.findall(r"^const (\w+) = (\w+);$", src, re.M) if t in decl}


def _assert_same_stdout_windows_oracle(tmp: Path, src: str) -> None:
    """A #538 OSError grid is CPython's WINDOWS behaviour (PC/errmap.h: winerror_to_errno, the Winsock errnomap
    entries 10004..10061, `[WinError N]`), what the pinned oracle (`py -3.14` on Windows) prints. A POSIX CPython
    has no winerror slot and no Winsock errnomap rows, so the grid is judged only against a Windows oracle; on any
    other host the skip is an explicit, allow-listed one (tools/skip_allowlist.py), never a silent pass."""
    plat = _oracle_eval("sys.platform")
    if plat != "win32":
        pytest.skip(f"#538 Windows-oracle grid: the oracle is CPython on {plat!r} (no winerror / Winsock errnomap)")
    _assert_same_stdout(tmp, src)


def test_538_evicted_oserror_attributes_are_loud_refusals(tmp_path):
    """linc (main): `OSError.winerror` and `characters_written` are out of the inclusion table; reading either is
    the loud LINC refusal, never a value (the #538 grids above no longer read them)."""
    for src, key in (("e = OSError('x')\nprint(e.winerror)\n", "LINC:T:OSError.winerror"),
                     ("e = BlockingIOError(11, 'x', 5)\nprint(e.characters_written)\n",
                      "LINC:T:BlockingIOError.characters_written")):
        r = _run_ps(tmp_path, src)
        assert r.returncode != 0 and key in r.stderr, (key, r.returncode, r.stderr[-600:])
        assert "PythscribeRefused" in r.stderr, r.stderr[-600:]


def test_538_oserror_aliases_match_cpython(tmp_path):
    """Differential (r1 S5): `IOError` / `EnvironmentError` are OSError itself (RED before: ReferenceError)."""
    src = ("print(IOError is OSError, EnvironmentError is OSError, IOError.__name__, EnvironmentError.__name__)\n"
           "try:\n    raise IOError('disk full')\nexcept OSError as e:\n"
           "    print(type(e).__name__, e.args, str(e))\n"
           "class E(EnvironmentError):\n    pass\n"
           "try:\n    raise E('x')\nexcept IOError as e:\n    print(type(e).__name__, isinstance(e, OSError))\n"
           "def f():\n    return EnvironmentError\nprint(f() is OSError)\n")
    _assert_same_stdout(tmp_path, src)


_OSERROR_GRID = 'CASES = [(), ("a",), ("disk", "full"), (2, "x"), (2, "x", "f"), (2, "x", None), (2, "x", ""), (2, "x", b"f"), (2, "x", 3),\n         (2, "x", "f", None), (2, "x", "f", 5), (2, "x", None, 5), (2, "x", "f", None, "g"), (2, "x", "f", 5, "g"),\n         (2, "x", "f", 5, None), (2, "x", None, None, "g"), (2, "x", "f", None, "g", 7), (2.0, "x"), (None, "x"),\n         (2, None), (True, "x"), ("d", "x", "f"), ("d", "x", "f", None, "g"), (2**70, "x"), (-2, "x"),\n         (2, "x", "f", 0), (2, "x", "f", -5), (2, "x", "f", 258), (2, "x", "f", 10061), (2, "x", "f", 12000),\n         (2, "x", "f", True), (2, "x", "f", "w"), (2, "x", "f", 2**31), (1, "p"), (13, "p", "f"), (17, "e"),\n         (3, "s"), (4, "i"), (10, "c"), (11, "a"), (20, "nd"), (21, "d"), (32, "pipe"), (138, "t"), (10035, "w"),\n         (10036, "ip"), (10037, "al"), (10053, "ab"), (10054, "rs"), (10058, "sh"), (10060, "to"), (10061, "rf"),\n         (12, "nomem"), (22, "inval")]\nfor args in CASES:\n    try:\n        e = OSError(*args)\n        print(repr(args), "|", type(e).__name__, "|", str(e), "|", repr(e), e.args, e.errno, e.strerror, e.filename,\n              e.filename2, isinstance(e, OSError))\n    except Exception as x:\n        print(repr(args), "EXC", type(x).__name__, x)\nfor args in [(2, "x"), (13, "p", "f")]:\n    try:\n        raise OSError(*args)\n    except FileNotFoundError as e:\n        print("FNF caught", e)\n    except PermissionError as e:\n        print("PE caught", e)\nfor args in [(2, "x"), (10061, "r")]:\n    try:\n        raise IOError(*args)\n    except ConnectionError as e:\n        print("conn", type(e).__name__, e)\n    except OSError as e:\n        print("os", type(e).__name__, e)\nprint(type(EnvironmentError(17, "e")).__name__, type(FileNotFoundError(13, "x")).__name__, str(FileNotFoundError(13, "x")))\nclass My(OSError):\n    pass\nm = My(2, "x")\nprint(type(m).__name__, str(m), m.errno)\ne = OSError(2, "x"); e.errno = 5; print(str(e), e.args)\ne = OSError(2, "x"); e.strerror = "y"; e.filename = "q"; print(str(e))\ne = OSError("a"); e.errno = 2; e.strerror = "x"; print(str(e))\ne = OSError("a"); e.errno = 2; print(str(e))\n'


def test_538_oserror_errno_subclass_and_formatting_match_cpython(tmp_path):
    """Differential (A.11 r1, #538 OSError fidelity; RED on 48471a0d -- 57 of the grid's lines differed):
    THE OSError authority. `OSError(errno, ...)` constructs the subclass CPython's errnomap picks (every
    mapped errno on the pinned Windows oracle, incl. the Winsock socket values and both ETIMEDOUTs; IOError /
    EnvironmentError are OSError itself; a subclass or a user subclass is never remapped); any 2..5-argument
    form parses whatever the errno's type (`[Errno disk] full`, `[Errno None] x`, `[Errno True] x`); a
    non-None filename trims `args`; the 4th argument is the Windows `winerror` (winerror_to_errno, `[WinError
    N]`, OverflowError outside a C long); filename2 renders ` -> 'g'`; 0/1/6+ arguments are the plain
    BaseException shape; str() follows later attribute assignment."""
    _assert_same_stdout_windows_oracle(tmp_path, _OSERROR_GRID)


_OSERROR_WINERROR_SWEEP = 'def row(w):\n    try:\n        e = OSError(0, "x", None, w)\n        return f"{w} {type(e).__name__} {e.errno} {e.args[0]} {e}"\n    except Exception as x:\n        return f"{w} EXC {type(x).__name__} {x}"\nws = list(range(-5, 2200)) + list(range(9990, 12010))\nws += [2**31 - 1, 2**31, -2**31, -2**31 - 1, 2**63, True, False]\nws += [0x80070000 + k - 2**32 for k in (2, 5, 32, 258, 10013, 10035, 10061, 65535)]\nws += [0x80080005 - 2**32, 0x80070000 - 2**32]\nfor w in ws:\n    print(row(w))\nfor w in (10004, 10013, 10035):\n    try:\n        raise OSError(0, "boom", "f.txt", w)\n    except InterruptedError as e:\n        print("InterruptedError caught", e)\n    except PermissionError as e:\n        print("PermissionError caught", e)\n    except BlockingIOError as e:\n        print("BlockingIOError caught", e)\n'


def test_538_oserror_winerror_sweep_matches_cpython(tmp_path):
    """Exhaustive differential (r2 new-B1; RED on 6fda77ff -- 16 of 4245 lines): winerror -5..2199 and
    9990..12009, the C-long bounds (+-2**31: OverflowError), 2**63, bools, FACILITY_WIN32 HRESULTs
    (0x8007xxxx unwrapped to the low 16 bits; 0x8008xxxx not), against `py -3.14`: errno, args[0], the
    errnomap TYPE and str for every value -- including the six Winsock codes PC/errmap.h maps to POSIX errnos
    (10004 InterruptedError, 10009, 10013 PermissionError, 10014, 10022, 10024) -- plus catching them by
    subclass."""
    _assert_same_stdout_windows_oracle(tmp_path, _OSERROR_WINERROR_SWEEP)


_OSERROR_ERRNOMAP_SWEEP = 'def row(n, extra):\n    try:\n        e = OSError(n, "x", *extra)\n        cw = "-"\n        return f"{n!r} {extra!r} {type(e).__name__} | {e} | {e.args} | {e.filename!r} | {cw}"\n    except Exception as x:\n        return f"{n!r} {extra!r} EXC {type(x).__name__} {x}"\nns = list(range(-10, 300)) + list(range(9990, 12010))\nns += [2**31 - 1, 2**31, -2**31, 2**63, 2**70, True, False]\nfor n in ns:\n    print(row(n, ()))\nfor n in (1, 2, 11, 13, 32, 10035, 10036, 10037, 10060, 10061, 22):\n    for extra in ((5,), ("f",), (5, None), (5, None, "g"), (5, 10013)):\n        print(row(n, extra))\n'


def test_538_oserror_errnomap_sweep_matches_cpython(tmp_path):
    """Exhaustive differential (r2): `type(OSError(n, "x"))` for n in -10..299, 9990..12009, the C-long and
    Py_ssize_t edges, bools; plus the 3/4/5-argument forms for every mapped family (RED on 6fda77ff -- 23 of
    2392 lines: the errnomap route into BlockingIOError took a numeric 3rd argument as `filename`, and a
    winerror 10013 was not translated)."""
    _assert_same_stdout_windows_oracle(tmp_path, _OSERROR_ERRNOMAP_SWEEP)


_BLOCKING_IO_GRID = 'def show(label, make):\n    try:\n        e = make()\n    except Exception as x:\n        print(label, "EXC", type(x).__name__, x)\n        return\n    cw = "-"\n    print(label, "|", type(e).__name__, "|", e, "|", repr(e), "|", e.args, "|", repr(e.filename), "|",\n          repr(e.filename2), "|", cw)\nclass Sub(BlockingIOError):\n    pass\nthirds = [5, True, False, 0, -1, -2, 2**63 - 1, 2**63, -2**63, -2**63 - 1, 5.5, "f", b"f", None, ""]\nfor third in thirds:\n    for tail in ((), (None,), (None, "g"), (10035,)):\n        args = (11, "x", third) + tail\n        show(f"direct {args!r}", lambda: BlockingIOError(*args))\n        show(f"errnomap {args!r}", lambda: OSError(*args))\n        show(f"wsa {args!r}", lambda: OSError(10035, "x", third, *tail))\n        show(f"subclass {args!r}", lambda: Sub(*args))\nshow("two-arg", lambda: BlockingIOError(11, "x"))\nshow("one-arg", lambda: BlockingIOError("x"))\ntry:\n    raise OSError(11, "would block", 7)\nexcept BlockingIOError as x:\n    print("caught", x, x.args)\n'


def test_538_blocking_io_error_characters_written_matches_cpython(tmp_path):
    """Differential grid (r2 new-B2; RED on 6fda77ff -- 246 of 248 lines): (exactly) BlockingIOError's numeric
    3rd argument is `characters_written` (int/bool, Py_ssize_t range: 2**63 is ValueError, a float TypeError;
    -1 reads as AttributeError), never `filename`: str() shows no `: 5`, `args` is not trimmed, `.filename`
    stays None -- directly, through the errnomap (`OSError(11, ...)`, `OSError(10035, ...)`), with the
    4th/5th arguments, while a SUBCLASS and a str/bytes/None 3rd argument keep the filename path; the
    `characters_written` getter/setter on any OSError."""
    _assert_same_stdout_windows_oracle(tmp_path, _BLOCKING_IO_GRID)


def test_bound_builtin_exception_names_match_cpython_minus_not_declared():
    """ONE source of truth for the bound exception NAMES and the hierarchy: CPython 3.14's builtins. The
    runtime's classes (which emit.rs derives its BUILTIN_EXCEPTIONS from) must be a sub-tree with identical
    parents and cover the #538 names; every CPython builtin exception class is bound except NOT_DECLARED_538,
    and every builtin ALIAS name (`IOError`, ...) is bound to the same class except NOT_BOUND_ALIASES; the
    runtime's BaseException-only name set must equal CPython's direct non-Exception children of
    BaseException."""
    aliases = _runtime_exception_aliases()
    oracle_aliases = _oracle_eval(
        "{k: c.__name__ for k, c in vars(builtins).items() "
        "if isinstance(c, type) and issubclass(c, BaseException) and k != c.__name__}")
    assert {k: v for k, v in oracle_aliases.items() if k not in NOT_BOUND_ALIASES} == aliases, \
        (aliases, oracle_aliases)
    assert NOT_BOUND_ALIASES <= set(oracle_aliases) | {"WindowsError"}
    assert not (NOT_BOUND_ALIASES & set(aliases)), "a bound alias is still listed in NOT_BOUND_ALIASES"
    tree = _runtime_exception_tree()
    assert REQUIRED_538 <= set(tree), sorted(REQUIRED_538 - set(tree))
    oracle = _oracle_eval(
        "{c.__name__: c.__mro__[1].__name__ for c in vars(builtins).values() "
        "if isinstance(c, type) and issubclass(c, BaseException)}")
    wrong = {k: (v, oracle.get(k)) for k, v in tree.items() if oracle.get(k) != v}
    assert not wrong, f"runtime parent != CPython parent: {wrong}"
    missing = set(oracle) - set(tree) - NOT_DECLARED_538
    assert not missing, f"CPython builtin exceptions the runtime does not declare: {sorted(missing)}"
    assert not (NOT_DECLARED_538 & set(tree)), "a declared class is still listed in NOT_DECLARED_538"
    assert NOT_DECLARED_538 <= set(oracle), sorted(NOT_DECLARED_538 - set(oracle))
    src = RUNTIME_JS.read_text(encoding="utf-8")
    m = re.search(r'const __PY_BASE_ONLY_NAMES = new Set\(\[(.*?)\]\);', src)
    assert m
    base_only = set(re.findall(r'"(\w+)"', m.group(1)))
    expected = set(_oracle_eval(
        "sorted(c.__name__ for c in BaseException.__subclasses__() if not issubclass(c, Exception))"))
    # linc (main, f502fb561): the LINC refusal class is a BaseException-only name of PythScribe's own (no CPython
    # builtin): `except Exception` must never swallow a refusal
    assert "PythscribeRefused" in base_only, base_only
    assert base_only - {"PythscribeRefused"} == expected, (base_only, expected)
    # the predicate's class arm matches the name arm: no base-only class is an Exception in the runtime
    for n in base_only & set(tree):
        cur = n
        while cur in tree and cur not in ("BaseException", "object"):
            assert cur != "Exception", f"{n} must not derive from Exception"
            cur = tree[cur]


# ───────────────────────────────────────────── builtin hash()

def test_hash_numeric_identity_and_unhashables(tmp_path):
    src = ("print(hash(1) == hash(1.0) == hash(True), hash(0) == hash(0.0) == hash(False) == hash(-0.0))\n"
           "print(hash(-1), hash(-2), hash(2**61 - 1), hash(2**61 - 2), hash(2**64), hash(-(2**70) + 3))\n"
           "print(hash(1.5), hash(-2.5), hash(1e300), hash(5e-324), hash(float('inf')), hash(float('-inf')), "
           "isinstance(hash(float('nan')), int))\n"  # CPython 3.10+: hash(nan) is identity-based, not pinnable
           "print(hash(None), hash((1, 2)), hash(()), hash((1.0, True, None, (2, 3))), hash(frozenset([1, 2])), "
           "hash(frozenset()), hash(1 + 2j), hash(2.5 - 1j))\n"
           "print(hash((1, 2)) == hash((1.0, 2.0)), hash(frozenset([1, 2.0])) == hash(frozenset([1.0, 2])))\n"
           "print(hash('a') == hash('a'), hash('a') != hash('b'), hash(b'ab') == hash(b'ab'), "
           "isinstance(hash('x'), int))\n"
           "for bad in ([1], {1: 2}, {1}, bytearray(b'a'), (1, [2])):\n"
           "    try:\n        hash(bad)\n    except TypeError as e:\n        print(e)\n"
           "class H:\n    def __hash__(self):\n        return 2**70 + 5\n"
           "class E:\n    def __eq__(self, o):\n        return True\n"
           "class N:\n    __hash__ = None\n"
           "class P:\n    pass\n"
           "print(hash(H()), hash(H()) == hash(2**70 + 5))\n"
           "for bad in (E(), N()):\n    try:\n        hash(bad)\n    except TypeError as e:\n        print(e)\n"
           "p = P()\nprint(hash(p) == hash(p), isinstance(hash(p), int), hash(p) == hash(P()))\n"
           "print(sorted(map(hash, [3, 2.0, True])))\n")
    _assert_same_stdout(tmp_path, src)


def _hash_pbt_values(rng: random.Random, n: int) -> list[str]:
    def atom() -> str:
        k = rng.randrange(7)
        if k == 0:
            return str(rng.randrange(-10**6, 10**6))
        if k == 1:
            return str(rng.choice([-1, 1]) * rng.randrange(2**53, 2**80))
        if k == 2:
            return repr(rng.uniform(-1e6, 1e6))
        if k == 3:
            return repr(rng.choice([0.5, -0.5, 1e-9, 2.0**60, -(2.0**61), 1e300, 2.5, 0.1, 1e-310]))
        if k == 4:
            return rng.choice(["True", "False", "None"])
        if k == 5:
            return f"float({rng.randrange(-10**9, 10**9)})"
        return f"{rng.randrange(-3, 4)}.{rng.randrange(0, 10)}"

    def value(depth: int) -> str:
        if depth < 2 and rng.random() < 0.35:
            elts = [value(depth + 1) for _ in range(rng.randrange(0, 4))]
            return "(" + ", ".join(elts) + ("," if len(elts) == 1 else "") + ")"
        if depth < 2 and rng.random() < 0.15:
            return "frozenset([" + ", ".join(value(depth + 1) for _ in range(rng.randrange(0, 4))) + "])"
        return atom()

    return [value(0) for _ in range(n)]


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_hash_pbt_matches_cpython(tmp_path, seed):
    """Property: for every generated int/float/bool/None/tuple/frozenset value, hash(v) == CPython's — the
    numeric hash is CPython's exactly, so `x == y ⇒ hash(x) == hash(y)` holds across the numeric tower."""
    rng = random.Random(seed)
    vals = _hash_pbt_values(rng, 80)
    src = "".join(f"print(hash({v}))\n" for v in vals)
    _assert_same_stdout(tmp_path, src)


# ───────────────────────────────────────────── #539: a missing method on a builtin type

def test_539_missing_method_is_attribute_error(tmp_path):
    src = ("for recv, name in (([1, 2], 'foo'), ({'a': 1}, '__setitem__'), ((1, 2), 'add'), ('s', 'bar'), "
           "({1}, 'zap'), (1.5, 'frob')):\n"
           "    try:\n        getattr(recv, name)\n    except AttributeError as e:\n        print(e)\n"
           "d = {}\ntry:\n    d.zap('a', 1)\nexcept AttributeError as e:\n    print(type(e).__name__, e)\n"
           "xs = [1]\ntry:\n    xs.foo()\nexcept AttributeError as e:\n    print(type(e).__name__, e)\n"
           "s = 'abc'\ntry:\n    s.frobnicate(1, 2)\nexcept AttributeError as e:\n    print(type(e).__name__, e)\n"
           "print(xs.count(1), s.upper(), d.get('a', 0))\n")
    r = _run_ps(tmp_path, src)
    assert r.returncode == 0, r.stderr[-600:]
    out = _norm(r.stdout)
    # the direct method calls (main binds `dict.__setitem__` as CPython does: the dict miss is `zap` now)
    assert "AttributeError 'dict' object has no attribute 'zap'\n" in out
    assert "AttributeError 'list' object has no attribute 'foo'\n" in out
    assert "AttributeError 'str' object has no attribute 'frobnicate'\n" in out
    assert "is not a function" not in r.stderr + out
    assert out.endswith("1 ABC 0\n")  # the admitted neighbours (tabled methods) are untouched


def test_539_uncaught_miss_is_a_python_exception(tmp_path):
    r = _run_ps(tmp_path, "d = {}\nd.zap('a', 1)\n")
    assert r.returncode != 0
    assert "AttributeError: 'dict' object has no attribute 'zap'" in r.stderr
    assert "is not a function" not in r.stderr


# #539 remainder (user decision 2026-10-15, "Guard untyped calls"): a method call on a receiver of UNKNOWN
# static type goes through THE codegen guard (emit.rs `emit_guarded_method_call` -> runtime __pyCallMiss):
# the receiver and the attribute are read ONCE, before the arguments; a MISSING method is CPython's
# AttributeError at the load (the arguments never run), an existing NON-CALLABLE attribute CPython's
# TypeError("'int' object is not callable") at the call (after the arguments). Typed receivers keep their
# emission. THE host-error normaliser (__pyExcNorm) keeps the non-call host messages (None receiver reads,
# a bound method's missing __dict__, `x.attr is not iterable`).

_UNTYPED_MISS = (
    "def miss(o):\n    return o.nosuch()\n"
    "def gen():\n    yield 1\n"
    "class Node:\n    def __init__(self):\n        self.child = None\n"
    "    def child_name(self):\n        return self.child.name\n"
    "for label, thunk in (('gen', lambda: miss(gen())), ('ellipsis', lambda: miss(Ellipsis)),\n"
    "                     ('prop', lambda: miss(property())), ('inst', lambda: miss(Node())),\n"
    "                     ('nonechild', lambda: Node().child_name()), ('len5', lambda: len(5)),\n"
    "                     ('noneplus', lambda: None + 1), ('raised', lambda: (_ for _ in ()).throw(TypeError('t')))):\n"
    "    try:\n        thunk()\n"
    "    except AttributeError as e:\n        print(label, type(e).__name__, isinstance(e, AttributeError))\n"
    "    except TypeError as e:\n        print(label, type(e).__name__, e)\n"
    "class CM:\n    def __enter__(self):\n        return self\n"
    "    def __exit__(self, t, v, tb):\n        print('exit', t.__name__, type(v).__name__)\n        return True\n"
    "with CM():\n    miss(gen())\n"
    "try:\n    miss(Ellipsis)\nexcept Exception as e:\n    print('exception', type(e).__name__)\n"
)


def test_539_untyped_receiver_miss_matches_cpython_kind(tmp_path):
    """Differential: every missing method on an untyped receiver (generator, Ellipsis, property, a compiled
    instance) and a None receiver's raw read are AttributeError — caught by `except AttributeError`, seen
    by `__exit__` and by `except Exception` — while Python TypeErrors (runtime-raised or user-raised) stay
    TypeError. RED on main: the host TypeError fell into the `except TypeError` arm (the method misses now
    raise at the guard; the None receiver's raw read stays the normaliser's)."""
    _assert_same_stdout(tmp_path, _UNTYPED_MISS)


# (jsc1s4, a5b1c1f3e: `Ellipsis.__reduce__` is no longer a runtime miss -- CPython's type lookup finds the dunder
# and the runtime answers it with its documented NotImplementedError, pinned in the test after this one)
@pytest.mark.parametrize("call", ["p = property()\np.getter(len)"])
def test_539_corpus_receivers_missing_in_runtime_are_attribute_error(tmp_path, call):
    """SPOT (our side only — CPython HAS these methods): two corpus receivers (mp builtin_property, rp
    builtin_ellipsis) miss in the runtime; through the guard the miss is a catchable Python AttributeError
    naming the attribute, and uncaught it is reported as one (never the host text)."""
    name = re.findall(r"\.(\w+)\(", call)[-1]
    caught = "try:\n" + "".join(f"    {ln}\n" for ln in call.splitlines()) + \
             "except AttributeError as e:\n    print('AE', e)\n"
    r = _run_ps(tmp_path, caught)
    assert r.returncode == 0, r.stderr[-600:]
    assert _norm(r.stdout).startswith("AE ") and f"has no attribute '{name}'" in r.stdout, r.stdout
    u = _run_ps(tmp_path, call + "\n")
    assert u.returncode != 0
    assert "AttributeError: '" in u.stderr and f"object has no attribute '{name}'" in u.stderr, u.stderr[-800:]
    assert "is not a function" not in u.stderr


def test_539_ellipsis_reduce_is_the_documented_dunder_refusal(tmp_path):
    """jsc1s4: a builtin dunder the representation does not carry (`ellipsis.__reduce__`) is found by the type
    lookup (as in CPython) and refused loudly at its use, never an AttributeError or a host TypeError."""
    u = _run_ps(tmp_path, "Ellipsis.__reduce__()\n")
    assert u.returncode != 0
    assert "NotImplementedError: ellipsis.__reduce__ as a first-class value is not supported by PythScribe" in u.stderr, \
        u.stderr[-800:]
    assert "is not a function" not in u.stderr


def test_539_guard_resolves_python_attribute_protocol(tmp_path):
    """Differential: the guard's miss arm asks the Python attribute protocol before raising — a generator's
    protocol methods (rp protocol_iternext: `it.__next__()` was AttributeError on the branch, TypeError on
    main), a class `__getattr__`, a callable object stored as an attribute (its `__call__`, with keywords),
    a builtin function stored as an attribute, and a method reached through a class value."""
    src = ("def g():\n    yield 1\n    yield 2\n"
           "it = g()\nprint(it.__next__(), next(it))\n"
           "class GA:\n    def __getattr__(self, name):\n        return lambda *a: (name, a)\n"
           "print(GA().whatever(1, 2))\n"
           "class Callable:\n    def __call__(self, x, k=0):\n        return x * 10 + k\n"
           "class Holder:\n    def __init__(self):\n        self.f = Callable()\n        self.g = len\n"
           "h = Holder()\nprint(h.f(4), h.f(4, k=2), h.g([1, 2]))\n"
           "class P:\n    def __init__(self):\n        self.v = 3\n    def m(self, x):\n        return self.v + x\n"
           "def through_class(cls, inst):\n    return cls.m(inst, 4)\n"
           "print(through_class(P, P()))\n")
    _assert_same_stdout(tmp_path, src)


def test_539_guard_keyword_calls_through_untyped_receivers_match_cpython(tmp_path):
    """Differential (r1 B1 / S14): KEYWORD calls through an untyped receiver bind by name. The method reached
    through its CLASS value (`cls.m(inst, 3, k=4)`; RED before: `(3, {'k': 4}, 0)` -- the keyword carrier bound
    to `y`), its `**kwargs` and inherited (subclass class value) twins, a classmethod / staticmethod through the
    class AND the instance, an inherited method on a subclass instance, a callable instance stored as an
    attribute (`h.c(1, k=2)`) and called directly (`c(1, k=2)`), and an unexpected keyword (TypeError; the
    text's `A.` qualname prefix is a separate pre-existing gap, so only the kind is compared)."""
    src = ("class A:\n    def m(self, x, y=10, *, k=0):\n        return (x, y, k)\n"
           "    def n(self, x, **kw):\n        return (x, sorted(kw.items()))\n"
           "    @classmethod\n    def cm(cls, x, *, k=0):\n        return (cls.__name__, x, k)\n"
           "    @staticmethod\n    def sm(x, *, k=0):\n        return (x, k)\n"
           "class B(A):\n    pass\n"
           "class C:\n    def __call__(self, x, *, k=0):\n        return ('call', x, k)\n"
           "class H:\n    def __init__(self):\n        self.c = C()\n"
           "def go(a, cls, b, bcls, h, c):\n"
           "    for t in (lambda: cls.m(a, 3, k=4), lambda: cls.m(a, 3, y=1, k=4), lambda: cls.n(a, 1, z=2),\n"
           "              lambda: bcls.m(b, 3, k=4), lambda: bcls.n(b, 1, z=2), lambda: b.m(3, k=4),\n"
           "              lambda: cls.cm(1, k=2), lambda: a.cm(1, k=2), lambda: bcls.cm(5, k=6),\n"
           "              lambda: cls.sm(1, k=2), lambda: a.sm(1, k=2), lambda: h.c(1, k=2), lambda: c(1, k=2)):\n"
           "        print(t())\n"
           "    try:\n        cls.m(a, 3, q=1)\n    except TypeError:\n        print('TypeError q')\n"
           "go(A(), A, B(), B, H(), C())\n")
    _assert_same_stdout(tmp_path, src)


def test_539_class_through_keyword_only_call_matches_the_typed_path(tmp_path):
    """SPOT (r1 B1, `cls.m(a, k=4)`): the keyword must never bind to a positional parameter (RED before:
    `({'k': 4}, 10, 0)`). The class-through call binds exactly like the typed call `a.m(k=4)`. Merge with the
    A.11 M batch (2026-10-17): the M batch's R25 (#514) arity fix closed the keyword binder's former
    missing-required gap, so both paths now raise CPython's `TypeError: A.m() missing 1 required positional
    argument: 'x'` -- this SPOT is pinned to the CPython oracle (it was pinned path-to-path while the gap was open)."""
    src = ("class A:\n    def m(self, x, y=10, *, k=0):\n        return (x, y, k)\n"
           "def go(a, cls):\n"
           "    for t in (lambda: cls.m(a, k=4), lambda: a.m(k=4)):\n"
           "        try:\n            print(t())\n        except TypeError as e:\n            print('TypeError', e)\n"
           "go(A(), A)\n")
    _assert_same_stdout(tmp_path, src)
    r = _run_ps(tmp_path, src)
    assert "{'k': 4}" not in r.stdout, r.stdout


_GUARD_KINDS = (
    "log = []\n"
    "def note(x):\n    log.append(x)\n    return x\n"
    "class N:\n    def __init__(self):\n        self.n = 5\n        self.cb = None\n"
    "    def call(self):\n        return self.n(note('arg'))\n"
    "class Box:\n    pass\n"
    "def miss(o):\n    return o.nosuch(note('miss-arg'))\n"
    "def get(o):\n    log.append('recv')\n    return o\n"
    "def kw_miss(o):\n    return o.nosuch(note('a'), k=note('kw'))\n"
    "for label, thunk in (('missing', lambda: miss(Box())), ('noncallable', lambda: N().call()),\n"
    "                     ('none-attr', lambda: N().cb()), ('recv-once', lambda: get(Box()).nosuch()),\n"
    "                     ('kw-missing', lambda: kw_miss(Box())), ('str-recv', lambda: miss('abc')),\n"
    "                     ('int-recv', lambda: miss(7)), ('none-recv', lambda: miss(None))):\n"
    "    for kind in ('AE', 'TE', 'EX'):\n"
    "        log.clear()\n"
    "        try:\n"
    "            if kind == 'AE':\n"
    "                try:\n                    thunk()\n"
    "                except AttributeError as e:\n                    print(label, 'AE', e, log)\n"
    "            elif kind == 'TE':\n"
    "                try:\n                    thunk()\n"
    "                except TypeError as e:\n                    print(label, 'TE', e, log)\n"
    "                except AttributeError as e:\n                    print(label, 'TE-arm AE', e, log)\n"
    "            else:\n"
    "                try:\n                    thunk()\n"
    "                except Exception as e:\n                    print(label, 'EX', type(e).__name__, e, log)\n"
    "        except Exception as e:\n"
    "            print(label, kind, 'escaped', type(e).__name__, e, log)\n"
    "m = Box()\ntry:\n    m.nope(note('module-level'))\nexcept AttributeError as e:\n    print('module', e, log)\n"
)


def test_539_guard_kind_text_and_order_match_cpython(tmp_path):
    """Differential (the #539 remainder): a MISSING method on an untyped receiver is AttributeError with
    CPython's text and its arguments (positional and keyword) NEVER run; an existing NON-CALLABLE attribute
    (`self.n = 5; self.n()`, a None-valued one) is TypeError("'int' object is not callable") AFTER its
    arguments ran; the receiver expression runs once; each is caught by exactly the CPython clause
    (`except AttributeError` / `except TypeError` / `except Exception`), in a function frame and at module
    level, on str / int / None receivers too. RED on main (host TypeError "o.nosuch is not a function",
    arguments evaluated) and on the pre-guard branch (both kinds AttributeError, arguments evaluated)."""
    _assert_same_stdout(tmp_path, _GUARD_KINDS)


def test_539_guard_await_and_yield_arguments_match_cpython(tmp_path):
    """Differential: `await` / `yield` inside the arguments of a guarded call (the inline form holds them —
    no arrow wrapper), a miss before an awaited argument (the await never starts), starred positional and
    `**` keyword arguments bound by name through the guard."""
    src = ("import asyncio\n"
           "class A:\n    async def m(self, x):\n        return x + 1\n"
           "class Box:\n    pass\n"
           "async def val(log, x):\n    log.append(('arg', x))\n    return x\n"
           "async def main():\n    log = []\n    a = A()\n"
           "    def recv(o):\n        log.append('recv')\n        return o\n"
           "    r = await recv(a).m(await val(log, 1))\n    print(r, log)\n    log.clear()\n"
           "    try:\n        await recv(Box()).nosuch(await val(log, 2))\n"
           "    except AttributeError as e:\n        print('AE', e, log)\n"
           "asyncio.run(main())\n"
           "def g(o):\n    r = o.m((yield 'first'))\n    yield r\n"
           "class B:\n    def m(self, x):\n        return ('m', x)\n"
           "it = g(B())\nprint(next(it))\nprint(it.send(9))\n"
           "it2 = g(Box())\ntry:\n    print(next(it2))\nexcept AttributeError as e:\n    print('gen AE', e)\n"
           "class K:\n    def __init__(self):\n        self.calls = 0\n"
           "    def bump(self, *a, **k):\n        self.calls += 1\n        return (a, sorted(k.items()))\n"
           "def through(o, xs, kw):\n    return o.bump(*xs, 9, **kw)\n"
           "k = K()\nprint(through(k, [1, 2], {'z': 3}), k.calls)\n")
    _assert_same_stdout(tmp_path, src)


_JS_OBJ = """let reads = 0;
class Counter { constructor() { this.n = 0; } inc(by) { this.n += by; return this; } }
export const obj = {
  get getterFn() { reads += 1; return function (x) { return [this === obj, x]; }; },
  own(x) { return this === obj ? x * 2 : -1; },
  counter: new Counter(),
  data: 7,
};
export function readCount() { return reads; }
"""


def test_539_js_interop_hit_path_unchanged(tmp_path):
    """SPOT through a JS-interop object (a relatively imported JS module): a JS object's callable property is
    called exactly as a raw member call — `this` is the object (own method and getter-returned function),
    a getter runs ONCE per call, a prototype method chains — and only the MISS path changes: a missing
    property is AttributeError, a non-callable one TypeError (main: host "obj.missing is not a function")."""
    gate_node()
    (tmp_path / "jsobj.js").write_text(_JS_OBJ, encoding="utf-8", newline="\n")
    src = ("from .jsobj import obj, readCount\n"
           "def drive(o):\n    return o.own(21), o.getterFn(5), o.counter.inc(3).inc(4).n\n"
           "print(drive(obj), readCount())\n"
           "try:\n    obj.missing(1)\nexcept AttributeError as e:\n    print('AE', e)\n"
           "try:\n    obj.data(1)\nexcept TypeError as e:\n    print('TE', e)\n")
    r, out = _compile(tmp_path, src)
    assert r.returncode == 0, r.stderr[-400:]
    js = out.read_text(encoding="utf-8")
    assert "__pyApply(($cr = o, $cm = $cr.own," in js, js  # the untyped receiver IS guarded
    rt = (REPO / "runtime" / "src" / "index.js").as_uri()
    js = js.replace('"pyths-runtime"', f'"{rt}"').replace('"./jsobj"', '"./jsobj.js"')
    out.write_text(js, encoding="utf-8", newline="\n")
    n = _run(["node", str(out)], tmp_path)
    assert n.returncode == 0, n.stderr[-800:]
    assert _norm(n.stdout) == ("(42, [True, 5], 7) 1\n"
                               "AE 'dict' object has no attribute 'missing'\n"
                               "TE 'int' object is not callable\n"), n.stdout


def test_539_typed_receivers_keep_raw_emission(tmp_path):
    """Emission pins: the guard is decided once at compile time. A typed `self.m()` (a method the class or a
    same-module base defines), `super().m()`, a tabled builtin method and a stdlib namespace call keep the raw
    emission; a non-member name on `self`, a decorated member (a property may return anything) and an
    untyped receiver are guarded; the normaliser appears once per catch, as the first catch statement."""
    src = ("import math\n"
           "class A:\n    def base(self):\n        return 1\n"
           "class B(A):\n    def m(self, x):\n        return x\n"
           "    @property\n    def p(self):\n        return len\n"
           "    def run(self, xs, o):\n"
           "        xs.append(1)\n"
           "        return self.m(1) + self.base() + super().base() + math.floor(2.5) + self.p(xs) + self.cb(2) + o.q(3)\n"
           "def f(o):\n    try:\n        return o.m(1)\n    except AttributeError:\n        return 0\n")
    r, out = _compile(tmp_path, src)
    assert r.returncode == 0, r.stderr[-400:]
    js = _norm(out.read_text(encoding="utf-8"))
    for raw in ("this.m(1)", "this.base()", ".base()", "math.floor(2.5)"):
        assert raw in js, (raw, js)
    for guarded in ("$cm = $cr.p,", "$cm = $cr.cb,", "($cr = o, $cm = $cr.q,", "($cr = o, $cm = $cr.m,"):
        assert guarded in js, (guarded, js)
    assert "$cr = this, $cm = $cr.m," not in js and "$cm = $cr.base" not in js, js
    # merge with the M batch: ONE catch-entry normaliser call (__pyNormExc composes THE host-error
    # normaliser __pyExcNorm with the C1 ReferenceError mapping), still the first catch statement.
    # excm46: the catch entry is `__pyExcEnter($exc)` (the exception-context frame), which applies __pyNormExc
    # itself on every path (runtime.js `__pyExcEnter`) -- still one call, the first catch statement
    assert "} catch ($exc) {\n        $exc = __pyExcEnter($exc);\n" in js, js
    assert js.count("__pyExcEnter($exc)") == 1 and "__pyNormExc($exc)" not in js and "__pyExcNorm($exc)" not in js
    rt = RUNTIME_JS.read_text(encoding="utf-8")
    enter = rt[rt.index("export function __pyExcEnter(e, xs) {"):]
    enter = enter[:enter.index("\n}\n")]
    assert enter.count("e = __pyNormExc(e);") == 2, "__pyExcEnter no longer normalises on both of its paths"


def test_539_builtin_method_name_on_untyped_receiver_stays_typeerror(tmp_path):
    """Differential (kind): a raw call of a name that IS a builtin type's method (`copy`, `index`, the
    __PY_SIGS authority) on an untyped builtin receiver is NOT retagged — CPython raises TypeError for these
    bad calls, never AttributeError (tests/differential silent490_fast_list_mutators_kw / mt_nt_index went
    TypeError -> AttributeError without this arm)."""
    src = ("def kind(f):\n    try:\n        f()\n    except AttributeError:\n        return 'AE'\n"
           "    except TypeError:\n        return 'TE'\n    return 'ok'\n"
           "print(kind(lambda: (lambda zs: zs.copy(1))([1])), kind(lambda: (lambda t: t.index())((1, 2))))\n")
    _assert_same_stdout(tmp_path, src)


# ───────────────────────────────────────────── bound methods: eq / hash / no __dict__ (mp boundmeth1)

def test_bound_method_eq_hash_invariant_matches_cpython(tmp_path):
    """Property, checked live against CPython over every pair of a battery of method values from EVERY
    binder (compiled method, builtin list/str/dict twin, generator protocol value, a class whose __eq__
    always answers True, an unhashable receiver): `==` agrees with CPython, and `x == y ⇒ hash(x) ==
    hash(y)`. RED before: `hash(a.f) == hash(a.f)` was False (each access hashed a fresh wrapper)."""
    src = ("class A:\n    def f(self):\n        return 0\n    def g(self):\n        return 1\n"
           "class B:\n    def __eq__(self, o):\n        return True\n    def f(self):\n        return 2\n"
           "def gen():\n    yield 1\n"
           "a1, a2, b1, b2, xs, ys, d, s, g = A(), A(), B(), B(), [1], [1], {}, 'abc', gen()\n"
           "ms = [a1.f, a1.f, a1.g, a2.f, b1.f, b1.f, b2.f, xs.append, xs.append, ys.append, xs.pop, d.get,\n"
           "      d.get, s.upper, s.upper, s.lower, g.close, g.close, g.send]\n"
           "for i, x in enumerate(ms):\n"
           "    print(i, ''.join('1' if x == y else '0' for y in ms), all(hash(x) == hash(y) for y in ms if x == y),\n"
           "          isinstance(hash(x), int))\n"
           "print(a1.f != a1.f, a1.f != a2.f, a1.f == None, None != a1.f)\n"
           "for m in (a1.f, b1.f):\n"
           "    try:\n        m.x = 1\n    except AttributeError as e:\n        print(e)\n")
    _assert_same_stdout(tmp_path, src)


def test_bound_method_store_is_the_only_nonextensible_value():
    """The normaliser names the type 'method' from the host 'object is not extensible' text alone; that is
    sound only while bound methods are the ONLY Python-visible value the runtime makes non-extensible."""
    sites = []
    for f in sorted((REPO / "runtime" / "src").rglob("*.js")):
        for i, ln in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"Object\.(preventExtensions|seal)\(", ln) and not ln.lstrip().startswith("//"):
                sites.append(f"{f.name}:{ln.strip()}")
    # int0210g (e5c8cb7f0): the compiled-class method read seals its bound method at the bind
    # (`__pyBindOf(val | cmf, inst)`, THE bound-method constructor) -- still bound methods only
    assert len(sites) == 3 and all("bound" in s or "__pyBoundStamp" in s or "__pyBindOf(" in s for s in sites), sites


# ───────────────────────────────────────────── gen.throw() through `yield from` (mp gen_yield_from_throw3)

def test_gen_throw_through_yield_from_matches_cpython(tmp_path):
    """CPython's _gen_throw: while delegating, the delegate's own `throw` gets the RAW arguments (a class
    is passed as the class, 123 as 123); a generator delegate takes the same step (its yield / return /
    raise drive the outer); a delegate without `throw` (or not delegating) normalises HERE — a non-exception
    is TypeError to the CALLER with the generator NOT resumed; a separate value for an instance is
    TypeError. RED before: the class was instantiated (`throw ` printed), throw(123) threw a raw 123."""
    src = (
        "class Iter:\n    def __iter__(self):\n        return self\n    def __next__(self):\n        return 1\n"
        "    def throw(self, *a):\n        print('throw', a)\n        if a[0] is KeyError:\n            raise StopIteration(7)\n"
        "        return 456\n"
        "class Iter2:\n    def __iter__(self):\n        return self\n    def __next__(self):\n        return 1\n"
        "def gen():\n    r = yield from Iter()\n    print('yf result', r)\n    yield 'after'\n"
        "def gen2():\n    yield from Iter2()\n"
        "def inner():\n    try:\n        yield 'i1'\n    except ValueError as e:\n        print('inner caught', e.args)\n"
        "        yield 'i2'\n    return 'ret'\n"
        "def outer():\n    r = yield from inner()\n    print('outer got', r)\n    yield 'o'\n"
        "def plain():\n    try:\n        yield 1\n    except TypeError:\n        print('plain caught TypeError')\n    yield 2\n"
        "g = gen(); next(g)\n"
        "print(g.throw(ZeroDivisionError)); print(g.throw(123)); print(g.throw(ValueError, 'v'))\n"
        "print(g.throw(KeyError))\n"
        "for bad in (123, 'x'):\n    g = gen2(); next(g)\n"
        "    try:\n        g.throw(bad)\n    except TypeError as e:\n        print('TE', e)\n    print(next(g))\n"
        "g = outer(); print(next(g)); print(g.throw(ValueError('a'))); print(next(g))\n"
        "g = outer(); next(g)\ntry:\n    g.throw(123)\nexcept TypeError as e:\n    print('outer TE', e)\n"
        "g = plain(); next(g)\ntry:\n    g.throw(123)\nexcept TypeError as e:\n    print('caller TE', e)\n"
        "print(next(g))\n"
        "g = plain(); next(g)\ntry:\n    g.throw(ValueError(), 1)\nexcept TypeError as e:\n    print('TE', e)\n"
        "g = plain(); next(g)\ntry:\n    g.throw(ValueError, (1, 2))\nexcept ValueError as e:\n    print('VE', e.args)\n"
        "g = gen(); next(g); g.close(); print('closed')\n"
    )
    _assert_same_stdout(tmp_path, src)


def test_lambda_generator_yield_from_does_not_poison_another_generator(tmp_path):
    """Differential (r1 B2a): a LAMBDA generator delegating with `yield from` (new on this branch) is hooked
    like a def, and the handoff is cleared on every hook entry -- so an UNRELATED generator's `throw()` is
    caught by its own `except` (RED before: an uncaught internal throw-request object escaped). Also the
    lambda's own throw-through-yield-from and its repr name."""
    src = ("yf = lambda it: (yield from it)\n"
           "def deleg():\n    try:\n        yield 10\n        yield 20\n    except KeyError:\n"
           "        yield 'deleg caught'\n"
           "def unrelated():\n    try:\n        yield 'u1'\n        yield 'u2'\n    except KeyError:\n"
           "        yield 'unrelated caught'\n"
           "g2 = yf(deleg())\nprint(next(g2))\nu = unrelated()\nprint(next(u))\nprint(u.throw(KeyError('k')))\n"
           "g3 = yf(deleg())\nprint(next(g3))\nprint(g3.throw(KeyError('d')))\n"
           "try:\n    u2 = unrelated()\n    next(u2)\n    u2.throw(ValueError('v'))\n"
           "except Exception as e:\n    print(type(e).__name__, e)\n"
           "print(repr(yf(iter([]))).split(' at ')[0])\n")
    _assert_same_stdout(tmp_path, src)


def test_lambda_generator_send_and_siblings_match_cpython(tmp_path):
    """Differential (r1 B2b): `(lambda: (yield 1))().send(5)` is CPython's just-started TypeError (RED before:
    accepted silently, then `next` raised an uncaught StopIteration); the started generator then sends
    normally. Siblings: a lambda generator inside a method (the `.bind(this)` form keeps the hook), a
    generator expression's next/send(None), and an async-def generator driven by asyncio."""
    src = ("lam = lambda: (yield 1)\ngen = lam()\n"
           "try:\n    gen.send(5)\nexcept TypeError as e:\n    print('TypeError:', e)\n"
           "print(next(gen))\n"
           "try:\n    gen.send(7)\nexcept StopIteration as e:\n    print('stop', e.value)\n"
           "class K:\n    def __init__(self):\n        self.v = 4\n"
           "    def mk(self):\n        return (lambda: (yield self.v))()\n"
           "kg = K().mk()\ntry:\n    kg.send(1)\nexcept TypeError:\n    print('method lambda TypeError')\n"
           "print(list(kg))\n"
           "ge = (x for x in range(3))\nprint(next(ge), ge.send(None), list(ge))\n"
           "import asyncio\n"
           "async def agen():\n    yield 1\n    yield 2\n"
           "async def main():\n    print([x async for x in agen()])\n"
           "asyncio.run(main())\n")
    _assert_same_stdout(tmp_path, src)


# ───────────────────────────────────────────── #567: gate_registry — node_modules bins are tools

def _registry_check() -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(REPO / "scripts" / "gate_registry.py"), "check"],
                          cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=600)


@pytest.mark.skipif(not (REPO / "scripts" / "gate_registry.py").exists(), reason="dev tree only")
def test_567_registry_verdict_is_independent_of_installed_node_modules():
    """Paired control: PASS with tests/libinterop/node_modules/vitest/vitest.mjs installed (a shebang'd tool
    entry run.mjs spawns), PASS with a gitignored scratch script present, PASS with node_modules absent, and
    still RED on a genuinely unregistered (untracked, NOT ignored) repo script."""
    nm = REPO / "tests" / "libinterop" / "node_modules"
    had_nm = nm.exists()
    fake = nm / "vitest" / "vitest.mjs"
    probe = REPO / "scripts" / "zz_unregistered_a11_cheap_probe.mjs"
    try:
        if not fake.exists():
            fake.parent.mkdir(parents=True, exist_ok=True)
            fake.write_text("#!/usr/bin/env node\nprocess.exit(0)\n", encoding="utf-8", newline="\n")
        with_nm = _registry_check()
        assert "GATE-REGISTRY: PASS" in with_nm.stdout + with_nm.stderr, \
            f"installed node_modules made the check RED:\n{(with_nm.stdout + with_nm.stderr)[-1200:]}"
        assert "node_modules/vitest" not in with_nm.stdout + with_nm.stderr
        # #567 issue arm 2: gitignored run OUTPUT (the cross-engine scratch a differential run leaves) is not
        # discovered -- precondition: git really ignores it, so the PASS is not vacuous
        scratch_dir = REPO / "tests" / "differential" / ".xengine_scratch"
        had_scratch = scratch_dir.exists()
        scratch = scratch_dir / "zz_a11_cheap_scratch_probe.mjs"
        scratch_dir.mkdir(parents=True, exist_ok=True)
        scratch.write_text("#!/usr/bin/env node\nprocess.exit(0)\n", encoding="utf-8", newline="\n")
        try:
            ign = subprocess.run(["git", "-C", str(REPO), "check-ignore", "-q", str(scratch)])
            assert ign.returncode == 0, "control precondition: .xengine_scratch must be gitignored"
            with_scratch = _registry_check()
            out = with_scratch.stdout + with_scratch.stderr
            assert "GATE-REGISTRY: PASS" in out and scratch.name not in out, out[-1200:]
        finally:
            scratch.unlink(missing_ok=True)
            if not had_scratch:
                shutil.rmtree(scratch_dir, ignore_errors=True)
        if not had_nm:
            shutil.rmtree(nm)
            without = _registry_check()
            assert "GATE-REGISTRY: PASS" in without.stdout + without.stderr, (without.stdout + without.stderr)[-1200:]
        probe.write_text("#!/usr/bin/env node\nprocess.exit(0)\n", encoding="utf-8", newline="\n")
        red = _registry_check()
        text = red.stdout + red.stderr
        assert "GATE-REGISTRY: FAIL" in text and probe.name in text, text[-1200:]
    finally:
        probe.unlink(missing_ok=True)
        if not had_nm and nm.exists():
            shutil.rmtree(nm, ignore_errors=True)


@pytest.mark.skipif(not (REPO / "scripts" / "gate_registry.py").exists(), reason="dev tree only")
def test_567_runnable_esm_library_heuristic_is_paired(tmp_path):
    """Paired control for #567 arm 3 (r1 S4): the `_runnable` ES-module LIBRARY heuristic. GREEN arms: a
    runtime-style library (column-0 exports, process.argv/process.exit inside functions) is DATA (not
    runnable) -- RED if the heuristic is removed; a script that exports AND has an ES main guard, and a script
    whose only `export` lines sit in a template literal it writes (tests/differential/auto_route_test.mjs's
    shape), are RUNNABLE -- RED under the un-narrowed heuristic, which silently dropped them. Plus the real
    files: runtime/src/runtime.js is data, tests/differential/auto_route_test.mjs is runnable."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("gate_registry_s4", REPO / "scripts" / "gate_registry.py")
    gr = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = gr          # dataclasses resolve the defining module through sys.modules
    spec.loader.exec_module(gr)
    files = {
        "lib.mjs": "export function f() { if (process.argv.length < 2) process.exit(1); }\nexport const x = 1;\n",
        "main_guard.mjs": ("import { pathToFileURL } from 'node:url';\nexport function helper() { return 1; }\n"
                           "if (import.meta.url === pathToFileURL(process.argv[1]).href) process.exit(helper());\n"),
        "writes_fixture.mjs": ("import { writeFileSync } from 'node:fs';\nwriteFileSync('stub.mjs', `\n"
                               "export function createElement() {}\nexport const Fragment = null;\n`);\n"
                               "if (!process.argv[2]) process.exit(1);\n"),
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8", newline="\n")
    r = gr._Resolver(tmp_path)
    assert r._runnable("lib.mjs") is False
    assert r._runnable("main_guard.mjs") is True
    assert r._runnable("writes_fixture.mjs") is True
    real = gr._Resolver(REPO)
    assert real._runnable("runtime/src/runtime.js") is False
    assert real._runnable("tests/differential/auto_route_test.mjs") is True
