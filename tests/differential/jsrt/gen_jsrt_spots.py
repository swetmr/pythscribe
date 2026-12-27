"""Generate tests/differential/jsrt/cases.json -- CPython-pinned SPOTs for the JS backend's
compiler-RESERVED user-identifier mapping (#jsrt; the authority is
crates/pyths_codegen_js/src/reserved.rs::sanitize_ident, the set reserved.rs::compiler_reserved_names,
its committed mirror verification/reserved-names.txt).

Each case is a program in which a USER binding spells a runtime-helper name -- the three witnesses
that found the class (`pyLen` / `pyPrint` / `__pyF` function-locals: a silent wrong value, CPython 2 /
`hello` / 3.5), one representative per prefix family of the reserved set (`py*`, `__py*`, `Py*`,
`__UNBOUND`, `__reqNum`, the inline-only helpers), and one per user-name EMISSION SITE the fix sweeps
(def / class / lambda / param / kwargs / star-params / dataclass field / import alias / global /
nonlocal / walrus / for- and comprehension targets / except and match targets / generator / decorator /
nested def / module export + compiled importer / async def). The GREEN pins (`props`) hold a helper name
in PROPERTY positions (method name, class attribute, dict key, keyword argument) -- those must stay
verbatim, so the program's exactness is the pin that the mapping is not over-applied.

Fields:
  family     the reserved-set prefix family the bound name belongs to (`py`, `__py`, `Py`, `__UNBOUND`,
             `__reqNum`, `inline`), or `props` (the GREEN pin), or `site` (an emission-site sweep case)
  names      the reserved names the program binds as USER identifiers
  arms       run (`pyths run`; also the in-crate codegen_inline path), compile (`pyths compile` + node;
             sibling `files` compiled beside the entry), wasm (`--target js+wasm` + node), bundle
             (`pyths bundle` + node), emit (`pyths compile` only: the `assert_js` substrings must occur
             in the emitted module -- a structural pin for a case with no CPython oracle)
  reachable  True when the old mapping (the `js_reserved_in_user_ns` mutant) makes the program
             diverge from CPython (a wrong value or a loud failure); False when the binding never
             meets an emitted helper reference (a pin only)
  src        the PythScribe program (`files`: sibling modules for the bundle arm, written `.ps` for
             pyths and `.py` for the oracle)
  expected   the pinned `py -3.14` stdout

Run with the pinned oracle:  py -3.14 tests/differential/jsrt/gen_jsrt_spots.py [--check]
(`--check` writes nothing: exit 1 when the committed cases.json differs from a re-derivation.)
"""
import json
import pathlib
import re
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "conformance"))
import spawn  # noqa: E402  (THE capped spawner)
ROOT = HERE.parent.parent.parent
TABLE = ROOT / "verification" / "reserved-names.txt"
R = ["run", "compile"]


def c(family, names, src, *, arms=R, reachable=True, files=None, oracle_src=None, assert_js=None):
    row = {"family": family, "names": list(names), "arms": list(arms), "reachable": reachable, "src": src}
    if files:
        row["files"] = dict(files)
    if oracle_src is not None:
        row["oracle_src"] = oracle_src
    if assert_js is not None:
        # a STRUCTURAL case (the `emit` arm): pinned substrings of the emitted module, no oracle
        row["assert_js"] = list(assert_js)
    return row


# #jsrt r2: the sibling module of the module-interface SPOTs. It binds two helper names at module
# level AND uses the helpers they spell (`len`, `str`), so under the pre-fix mapping its emitted
# `function pyLen` / `let pyStr` collide with the runtime imports (loud) -- the SPOTs are reachable.
HELPER = ("def pyLen(x):\n    return len(x) + 40\n"
          "def default():\n    return 'dflt'\n"
          "pyStr = str(7) + 'u'\n"
          "plain = 7\n")


def inline_only_names() -> list[str]:
    """The inline-only helpers of the committed table (reserved names that are not runtime imports)."""
    manifest = set(re.findall(
        r'"([A-Za-z_][A-Za-z0-9_]*)"',
        re.search(r"pub const EMITTABLE_RUNTIME_SYMBOLS: &\[&str\] = &\[(.*?)\n\];",
                  (ROOT / "crates" / "pyths_codegen_js" / "src" / "emit.rs").read_text(encoding="utf-8"),
                  re.S).group(1)))
    names = [l.strip() for l in TABLE.read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.startswith("#")]
    return [n for n in names if n not in manifest]


def inline_case() -> dict:
    """Every inline-only helper bound at MODULE level as a user function, with triggers that pull
    several helpers into the inline prelude (division, float formatting, a list comparison, a float
    power, printf-style %) so the old mapping redeclares them (SyntaxError) under `pyths run`."""
    names = inline_only_names()
    body = "".join(f"def {n}(a, b):\n    return 'u:{n}'\n" for n in names)
    trig = ("print(7 / 2, 7 // 2, 7 % 3)\nprint(f'{1.5:.2f}', '%d-%s' % (3, 'x'))\nprint([1, 2] < [1, 3], 2 ** 0.5)\n"
            "print(round(2.675, 2), divmod(7, 2))\n")
    prints = "".join(f"print({n}(1, 2))\n" for n in names)
    return c("inline", names, body + trig + prints, arms=["run"])


CASES = [
    # ---- the three witnesses that found the class (silent wrong values) ----------------------
    c("py", ["pyLen"], "def g(xs):\n    pyLen = lambda x: 99\n    return len(xs)\nprint(g([1, 2]))\n"),
    c("py", ["pyPrint"], "def f():\n    pyPrint = lambda *a: None\n    print('hello')\nf()\n"),
    c("__py", ["__pyF"], "def h():\n    __pyF = lambda x: 100\n    return 1.5 + 2.0\nprint(h())\n"),
    # ---- one representative per prefix family -------------------------------------------------
    # a non-string-keyed dict literal is `new PyDict([...])`; the local `PyDict = 7` shadowed the class
    c("Py", ["PyDict"], "def k():\n    PyDict = 7\n    d = {1: 'a', 2: 'b'}\n    return len(d) + PyDict\nprint(k())\n"),
    c("Py", ["PySet"], "def k():\n    PySet = 7\n    s = {1, 2}\n    return len(s) + PySet\nprint(k())\n"),
    c("Py", ["PyObject"], "def k():\n    PyObject = 5\n    class C:\n        pass\n    return C.__name__, PyObject\nprint(k())\n"),
    c("__reqNum", ["__reqNum"], "def f():\n    __reqNum = lambda v: 0\n    x = 2.5\n    return -x\nprint(f())\n"),
    # a module cell (`global` write from a function) imports __UNBOUND; the user's module-level
    # `__UNBOUND` redeclared it (SyntaxError) before the fix
    c("__UNBOUND", ["__UNBOUND"],
      "__UNBOUND = 1\ndef setg():\n    global cnt\n    cnt = 5\nsetg()\nprint(cnt + __UNBOUND)\n"),
    # ---- the emission-site sweep (every user-name binding / reference position) ---------------
    # (every module-level case also uses the helper through an unknown-typed value -- `len(xs)` on a
    # parameter, a non-string-keyed dict literal -- so the PACKAGE path imports it too and the old
    # mapping's module-level redeclaration is loud on the compile arm, not only under the inline prelude)
    c("site", ["pyLen", "PyDict"],
      "class pyLen:\n    pass\nclass PyDict(pyLen):\n    def __init__(self):\n        self.v = 1\n"
      "def n(xs):\n    return len(xs)\ndef mk():\n    return {1: 'a'}\n"
      "print(pyLen.__name__, PyDict.__name__, isinstance(PyDict(), pyLen), PyDict().v, n([1, 2]), mk()[1])\n"),
    # each site case also USES the helper in the binding's scope (a `len(xs)` on an unknown-typed
    # value, …), so the old mapping meets a real collision there: a wrong value or a loud failure
    c("site", ["pyLen"], "f = lambda pyLen, xs: pyLen + len(xs)\nprint(f(1, [1, 2]))\n"),
    c("site", ["pyLen", "PyDict"],
      "def kw(xs, pyLen=3, PyDict=4):\n    return pyLen * 10 + PyDict + len(xs)\nxs = [1]\nprint(kw(xs, PyDict=5))\n"
      "print(kw(xs, pyLen=1, PyDict=2))\nprint(kw(xs, 2))\n"),
    c("site", ["pyLen", "PyDict"],
      "def f(*pyLen, **PyDict):\n    return len(pyLen) + len(PyDict), sorted(PyDict)\nprint(f(1, 2, a=3))\n"),
    # a dataclass FIELD named like a helper is a constructor parameter + a property; neither scope
    # meets an emitted helper reference, so this is a pin of the sanitized field/param spelling only
    c("site", ["pyLen"],
      "from dataclasses import dataclass\n@dataclass\nclass D:\n    pyLen: int = 2\nprint(D().pyLen, D(pyLen=5).pyLen, D(7))\n",
      reachable=False),
    c("site", ["pyAbs"], "import math as pyAbs\ndef a(x):\n    return abs(x)\nprint(pyAbs.sqrt(16.0), a(-2.5))\n"),
    c("site", ["pyMax"], "pyMax = 0\ndef bump(x):\n    global pyMax\n    pyMax += max(x, 1)\nbump(2)\nbump(0)\nprint(pyMax)\n"),
    c("site", ["pyLen"],
      "def outer(xs):\n    pyLen = 1\n    def inner():\n        nonlocal pyLen\n        pyLen += len(xs)\n    inner()\n    return pyLen\nprint(outer([1, 2]))\n"),
    c("site", ["pyLen"], "def n(xs):\n    return len(xs)\nif (pyLen := n([1])) == 1:\n    print(pyLen)\n"),
    c("site", ["pyMin", "pyMax"], "for pyMin, pyMax in [(1, 2), (3, 4)]:\n    print(min(pyMin, pyMax) + max(pyMin, pyMax))\n"),
    c("site", ["pyStr", "pyInt"],
      "print([str(pyStr) for pyStr in range(3)])\nprint({pyInt: int(pyInt) * 2 for pyInt in range(2)})\n"
      "print(sum(int(pyInt) for pyInt in [1, 2]))\n"),
    c("site", ["pyRepr"], "try:\n    raise ValueError('x')\nexcept ValueError as pyRepr:\n    print(pyRepr, repr(pyRepr))\n"),
    c("site", ["pyLen"], "def show(xs):\n    match 5:\n        case pyLen:\n            print(len(xs) + pyLen)\nshow([1, 2])\n"),
    c("site", ["pyNext"],
      "def gen():\n    pyNext = 0\n    while pyNext < 2:\n        yield pyNext + next(iter([10]))\n        pyNext += 1\nprint(list(gen()))\n"),
    c("site", ["pyAbs"], "def pyAbs(fn):\n    return fn\n@pyAbs\ndef g():\n    return 1\ndef a(x):\n    return abs(x)\nprint(g(), a(-2))\n"),
    c("site", ["pyStr"], "def outer():\n    def pyStr():\n        return 'inner'\n    return pyStr() + str(1)\nprint(outer())\n"),
    # ---- the SYNTHESISED helper references (#jsrt `$rt:` marker) --------------------------------
    # the parser lowers f-string conversions / format specs to calls of runtime helpers spelled as
    # bare Name nodes; before the `$rt:` marker a user binding of the same name was the callee
    # (function-local: a silent wrong value; module-level: a loud redeclaration)
    c("py", ["pyStr"], "def f():\n    pyStr = lambda x: 'U'\n    return f\"{1!s}\"\nprint(f())\n"),
    c("py", ["pyRepr"], "def f():\n    pyRepr = lambda x: 'U'\n    return f\"{'a'!r}\"\nprint(f())\n"),
    c("py", ["pyAscii"], "def f():\n    pyAscii = lambda x: 'U'\n    return f\"{'\\u00e9'!a}\"\nprint(f())\n"),
    c("py", ["pyFixed"], "def f():\n    pyFixed = lambda *a: 'U'\n    return f\"{1.5:.2f}\"\nprint(f())\n"),
    c("py", ["pyFormatSpec"], "def f():\n    pyFormatSpec = lambda *a: 'U'\n    return f\"{5:>3}\"\nprint(f())\n"),
    c("py", ["pyFormatDynamic"], "def f():\n    pyFormatDynamic = lambda *a: 'U'\n    w = 4\n    return f\"{5:{w}}\"\nprint(f())\n"),
    c("py", ["pyRepr"], "def f():\n    pyRepr = lambda x: 'U'\n    x = 3\n    return f\"{x=}\"\nprint(f())\n"),
    c("py", ["pyStr"], "def pyStr(x):\n    return 'U'\nprint(f\"{1!s}\", pyStr(2))\n"),
    c("site", ["pyLen"],
      "class pyLen(Exception):\n    pass\ndef n(xs):\n    return len(xs)\ntry:\n    raise pyLen('e')\nexcept pyLen as e:\n    print('caught', e, n([1]))\n"),
    c("site", ["pyLen"], "import asyncio\nasync def f(xs):\n    pyLen = 3\n    return pyLen + len(xs)\nprint(asyncio.run(f([1, 2])))\n"),
    c("site", ["pyLen"],
      "def n(xs):\n    return len(xs)\npyLen = 1\ndel pyLen\ntry:\n    print(pyLen)\nexcept NameError:\n    print('unbound')\nprint(n([1, 2]))\n"),
    # a module-level `def pyLen` is EXPORTED under its sanitized JS name; a compiled importer
    # (`from helper import pyLen`) sanitizes identically, so the two modules bind by construction
    c("site", ["pyLen", "PyDict"],
      "from helper import pyLen, PyDict\nprint(pyLen(4), PyDict().v)\n",
      arms=["bundle"], files={"helper": "def pyLen(x):\n    return x * 2\nclass PyDict:\n    def __init__(self):\n        self.v = 'h'\n"}),
    # a WASM-routed def whose caller binds a helper name locally (the js+wasm arm)
    c("site", ["pyLen"],
      "def sq(x: int) -> int:\n    return x * x\ndef g(xs):\n    pyLen = 99\n    return sq(len(xs)) + pyLen\nprint(g([1, 2, 3]))\n",
      arms=["run", "compile", "wasm"]),
    # ---- GREEN pins: PROPERTY positions stay verbatim ------------------------------------------
    c("props", [],
      "class C:\n    pyLen = 3\n    def PyDict(self):\n        return 7\n    def m(self):\n        return self.pyLen\n"
      "c = C()\nprint(c.PyDict(), c.m(), C.pyLen)\nd = {'pyLen': 1, '__pyF': 2}\nprint(d['pyLen'] + d['__pyF'], sorted(d))\n"
      "def kw(**k):\n    return k['pyLen']\nprint(kw(pyLen=5))\nprint(len([1, 2, 3]))\n",
      reachable=False),
    inline_case(),
    # ---- r2: the MODULE INTERFACE carries the PYTHON name (r1 review B1 / B2 / B3 / SF-1) --------
    # B1: a sibling's helper-named bindings read through the namespace object, getattr, hasattr and
    # a call -- `export { pyLen$ as pyLen }` publishes the Python name (r1 read None / MISSING /
    # False / AttributeError: silent wrong values); both module paths
    c("site", ["pyLen", "pyStr"],
      "import helper as H\nprint(H.pyStr)\nprint(getattr(H, 'pyStr', 'MISSING'))\nprint(hasattr(H, 'pyLen'))\n"
      "print(H.plain)\nx = H.pyStr\nprint(x == '7u')\nprint(H.pyLen([1, 2]))\nprint(len('abc'), str(5))\n",
      arms=["compile", "bundle"], files={"helper": HELPER}),
    # B1 (named form): `from helper import` requests the verbatim Python name and binds `pyLen$`
    c("site", ["pyLen", "pyStr"],
      "from helper import pyLen, pyStr, plain\nprint(pyLen([1]), pyStr, plain, len('ab'))\n",
      arms=["compile", "bundle"], files={"helper": HELPER}),
    # B2: a WASM-routed def whose name spells a helper the module ALSO uses (`max`): the glue's
    # entry and the module's import are both `__pyx$pyMax` (one shared rule, pyths_syntax::
    # js_reserved); r1 requested `__pyx$pyMax$` (link error). `run`, default `compile` (auto-routing)
    # and the explicit js+wasm target.
    c("site", ["pyMax"],
      "def pyMax(n: int) -> int:\n    t = 0\n    for i in range(n):\n        t += i * i\n    return t\n\n"
      "def PyList(n: int) -> int:\n    return n + 1\n\nprint(pyMax(10), PyList(2), max(3, 4))\n",
      arms=["run", "compile", "wasm"]),
    # B3: @component props (and the `**rest` spread) destructure under the sanitized binding
    # (`{pyLen: pyLen$, xs, ...pyStr$}`), matching the body; r1 wrote the raw names (ReferenceError),
    # and pre-fix the prop shadowed the helper `len(...)` lowers to (TypeError)
    c("site", ["pyLen", "pyStr"],
      "@component\ndef C(pyLen, xs, **pyStr):\n    return pyLen + len(xs) + len(pyStr)\n\nprint(C(pyLen=10, xs=[1, 2], a=1, b=2))\n",
      oracle_src="def component(f):\n    return f\n\n@component\ndef C(pyLen, xs, **pyStr):\n    return pyLen + len(xs) + len(pyStr)\n\n"
                 "print(C(pyLen=10, xs=[1, 2], a=1, b=2))\n"),
    # SF-1: an UNLISTED npm package's exports are requested verbatim (`default` = the ESM default
    # export, `pyLen`) and bound locally sanitized -- structural, there is no CPython oracle for a JS
    # package (r1 requested `default$` / `pyLen$`: link errors)
    c("site", ["pyLen"],
      "from jslib import default, pyLen, plain\nprint(default(), pyLen(1), plain)\n",
      arms=["emit"], assert_js=['import { default as default$, pyLen as pyLen$, plain } from "jslib"']),
]


def oracle(row: dict) -> str:
    if "assert_js" in row:
        return ""  # a structural (`emit`) case has no CPython leg
    with tempfile.TemporaryDirectory() as td:
        d = pathlib.Path(td)
        for name, text in row.get("files", {}).items():
            (d / f"{name}.py").write_text(text, encoding="utf-8")
        (d / "case.py").write_text(row.get("oracle_src", row["src"]), encoding="utf-8")
        rc, out, err = spawn.run_capped([sys.executable, "-E", "-s", "-X", "utf8", "case.py"], cwd=str(d),
                                        timeout=60, oracle=True)
    if rc != 0:
        raise SystemExit(f"CPython raised on a {row['family']} SPOT (a generator bug, not a pin):\n{row['src']}\n{err}")
    return out.replace("\r\n", "\n")


def render() -> str:
    """The committed text of cases.json, derived from CASES, the reserved table and the pinned oracle."""
    for i, row in enumerate(CASES):
        row["id"] = f"{row['family']}_{i:02d}"
        row["expected"] = oracle(row)
        if "files" in row:
            row["files"] = {f"{k}.ps": v for k, v in row["files"].items()}
    return json.dumps({"oracle": "py -3.14", "cases": CASES}, indent=1) + "\n"


def main(argv: list[str]) -> int:
    """`--check` (relfix2, M1b): regenerate in memory and compare with the committed file byte for byte; exit 1
    naming the cases that differ. cases.json is DERIVED (the `inline` case from verification/reserved-names.txt,
    every `expected` from CPython), so a table change without a re-run leaves it stale."""
    if sys.version_info[:2] != (3, 14):
        print(f"run with the pinned oracle (py -3.14), not {sys.version}", file=sys.stderr)
        return 2
    check = "--check" in argv
    text = render()
    path = HERE / "cases.json"
    if "--path" in argv:  # the newline-drift control checks a scratch copy (never the committed file)
        path = pathlib.Path(argv[argv.index("--path") + 1])
    if check:
        # relfix2 r2 (Codex r1 F5): the contract is BYTES. `read_text()` would fold `\r\n` into `\n` (universal
        # newlines), so a CRLF conversion of the file would be reported in sync; compare the raw bytes instead.
        have_b = path.read_bytes() if path.is_file() else b""
        if have_b == text.encode("utf-8"):
            print(f"jsrt cases.json is in sync ({len(CASES)} cases)")
            return 0
        have = have_b.decode("utf-8", errors="replace")
        if have.replace("\r\n", "\n") == text:
            print("jsrt cases.json is STALE: its line endings differ from the rendering (CRLF where the generator "
                  "writes LF); re-run: py -3.14 tests/differential/jsrt/gen_jsrt_spots.py", file=sys.stderr)
            return 1
        try:
            old = {c["id"]: c for c in json.loads(have)["cases"]}
        except (ValueError, KeyError, TypeError):
            old = {}
        new = {c["id"]: c for c in json.loads(text)["cases"]}
        diff = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
        print(f"jsrt cases.json is STALE: {len(diff)} case(s) differ from a re-derivation ({', '.join(diff) or 'format'}); "
              f"re-run: py -3.14 tests/differential/jsrt/gen_jsrt_spots.py", file=sys.stderr)
        return 1
    path.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {len(CASES)} cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
