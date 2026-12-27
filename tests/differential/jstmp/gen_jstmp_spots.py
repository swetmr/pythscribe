"""Generate tests/differential/jstmp/cases.json -- one CPython-pinned SPOT per compiler-temporary
family of the JS backend (#jstmp; the family registry is
crates/pyths_codegen_js/src/js_temps.rs::JS_TEMP_FAMILIES).

Each case is a program in which a USER binding spells the family's pre-fix / mutant temporary name
(`old`, e.g. `__ri_0`) and reads it where the temporary is live. Before #jstmp that read resolved
to the compiler temporary (a silent wrong value: `__ri_0 = 100; for i in range(3): t += __ri_0`
printed 3, CPython 300) or the binding collided with it (a SyntaxError / TypeError). After #jstmp
every temporary lives in the `$` namespace no Python identifier can spell, so the program prints
CPython's output.

Fields:
  family     the JS_TEMP_FAMILIES entry
  old        the user-namespace spelling the program collides with: the BASE compiler's minted name
             (`pre_fix: collides`, checked by jstmp_spots.py --base), or the mutant's
             `__<family><suffix>` spelling when the base was already outside the user namespace
             (`pre_fix: safe`: the #452/#453 `fresh_temp` families bo / cr / comp_it / result /
             gen_it, and the `$`-infix def / ld / wasm_)
  arms       run (`pyths run` and the in-crate codegen_inline path), compile (`pyths compile` +
             node), wasm (`--target js+wasm` + node), bundle (`pyths bundle` + node)
  reachable  False when no user code runs inside the temporary's JS scope (the SPOT then only pins
             that a user binding of `old` stays exact; the mutant cannot turn it RED -- recorded),
             or the emission path is dead (`nest`, `x`)
  src        the PythScribe program; `oracle_src` (optional) is the CPython-runnable equivalent for
             the PythScribe-extension forms (`?.`, `@dataclass(collect_errors=True)`)
  files      sibling modules (bundle cases), written `.ps` for pyths and `.py` for the oracle
  expected   the pinned `py -3.14` stdout

Run with the pinned oracle:  py -3.14 tests/differential/jstmp/gen_jstmp_spots.py
"""
import json
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "conformance"))
import spawn  # noqa: E402  (THE capped spawner)
R = ["run", "compile"]

AIT = ("class A:\n    def __init__(self):\n        self.i = 0\n    def __aiter__(self):\n        return self\n"
       "    async def __anext__(self):\n        self.i += 1\n        if self.i > 2:\n            raise StopAsyncIteration\n        return self.i\n"
       "async def f():\n    out = []\n    async for v in A():\n        out.append((v, @@))\n    return out\n@@ = 'user'\n"
       "c = f()\ntry:\n    c.send(None)\nexcept StopIteration as e:\n    print(e.value)\n")


def c(family, old, src, *, arms=R, reachable=True, pre_fix="collides", oracle_src=None, files=None):
    src = src.replace("@@", old)
    row = {"family": family, "old": old, "arms": list(arms), "reachable": reachable, "pre_fix": pre_fix,
           "src": src}
    if oracle_src is not None:
        row["oracle_src"] = oracle_src.replace("@@", old)
    if files:
        row["files"] = {k: v.replace("@@", old) for k, v in files.items()}
    return row


CASES = [
    # ---- loops -------------------------------------------------------------------------------
    c("ri_", "__ri_0", "@@ = 100\nt = 0\nfor i in range(3):\n    t += @@\nprint(t)\n"),
    c("r_start_", "__r_start_0", "@@ = 100\nt = 0\nfor i in range(1, 3):\n    t += @@\nprint(t)\n"),
    c("r_stop_", "__r_stop_0", "@@ = 100\nt = 0\nfor i in range(3):\n    t += @@\nprint(t)\n"),
    c("r_step_", "__r_step_0", "@@ = 100\nt = 0\nfor i in range(0, 6, 2):\n    t += @@\nprint(t)\n"),
    c("for_broke_", "__for_broke_0",
      "def f():\n    out = []\n    for i in [1, 2]:\n        out.append(@@)\n    else:\n        out.append('else')\n    return out\n"
      "@@ = 'user'\nprint(f())\n"),
    c("for_it", "__for_it0",
      "def f():\n    out = []\n    for a, b in [(1, 2), (3, 4)]:\n        out.append((a, b, @@))\n    return out\n"
      "@@ = 'user'\nprint(f())\n", pre_fix="safe"),
    c("while_broke_", "__while_broke_0",
      "def f():\n    out = []\n    i = 0\n    while i < 2:\n        i += 1\n        out.append(@@)\n    else:\n        out.append('else')\n    return out\n"
      "@@ = 'user'\nprint(f())\n"),
    c("ai", "__ai1", AIT),
    c("an", "__an1", AIT),
    # ---- exceptions --------------------------------------------------------------------------
    c("exc", "__exc", "@@ = 'user'\ntry:\n    raise ValueError('boom')\nexcept ValueError:\n    print(@@)\n"),
    c("else_", "__else_0",
      "def f():\n    try:\n        x = @@\n    except ValueError:\n        x = 'except'\n    else:\n        x = x + '+else'\n    return x\n"
      "@@ = 'user'\nprint(f())\n"),
    c("fx", "__fx0", "import sys\ndef f():\n    try:\n        pass\n    finally:\n        r = @@\n    return r\n@@ = 'user'\nprint(f())\n"),
    # the raw catch binding of the exc_info finally wrapper: its catch block holds compiler code only
    c("fe", "__fe",
      "import sys\n@@ = 'user'\ndef f():\n    try:\n        raise ValueError('v')\n    except ValueError:\n        r = 'caught'\n    finally:\n        r2 = @@\n    return r, r2\nprint(f())\n",
      reachable=False),
    # jsc1 R3 (#545): the catch binding a handler's exit hands to __pyExcLeave; its catch block holds compiler code only
    c("cx", "__cx",
      "@@ = 'user'\ndef f():\n    try:\n        raise ValueError('a')\n    except ValueError:\n        raise KeyError(@@)\n"
      "try:\n    f()\nexcept KeyError as e:\n    print(e.args[0], type(e).__name__)\n",
      reachable=False),
    # ---- assignment / unpack / aug -----------------------------------------------------------
    c("unpack", "__unpack0", "def f(t):\n    (a, b), c = t\n    return a, b, c, @@\n@@ = 'user'\nprint(f(((1, 2), 3)))\n"),
    # the nested-target hoist is a dead path since #606 C8 (nested targets go element-wise)
    c("nest", "__nest0", "def f(t):\n    (a, b), *c = t\n    return a, b, c, @@\n@@ = 'user'\nprint(f(((1, 2), 3, 4)))\n",
      reachable=False, pre_fix="safe"),
    c("chain_", "__chain_0", "def f():\n    x = y = [1]\n    return x, y, @@\n@@ = 'user'\nprint(f())\n"),
    # #592: a class-body assignment's value (`$clsv<n>`) and its unpacked elements (`$clsel<n>`),
    # module-scope consts emitted post-class (new families: the base had no such temporary)
    c("clsv", "__clsv0", "@@ = 'user'\nclass C:\n    a = b = [1]\nprint(C.a, C.b, @@)\n", pre_fix="safe"),
    c("clsel", "__clsel2", "@@ = 'user'\nclass C:\n    x, *y = [1, 2]\nprint(C.x, C.y, @@)\n", pre_fix="safe"),
    c("rhs", "__rhs0", "def g():\n    return 5\ndef f(xs):\n    xs[0] = g()\n    return xs, @@\n@@ = 'user'\nprint(f([0]))\n"),
    c("aug_o", "__aug_o0", "def f(xs):\n    xs[0:1] += [@@]\n    return xs\n@@ = 'user'\nprint(f([1, 2]))\n"),
    c("aug_l", "__aug_l0", "def f(xs):\n    xs[0:1] += [@@]\n    return xs\n@@ = 'user'\nprint(f([1, 2]))\n"),
    c("aug_u", "__aug_u0", "def f(xs):\n    xs[0:1] += [@@]\n    return xs\n@@ = 'user'\nprint(f([1, 2]))\n"),
    c("aug_s", "__aug_s0", "def f(xs):\n    xs[0:1] += [@@]\n    return xs\n@@ = 'user'\nprint(f([1, 2]))\n"),
    c("aug_k", "__aug_k1",
      "class C:\n    def __init__(self):\n        self.d = {'a': 'x'}\ndef f(c, k):\n    c.d[k] += @@\n    return c.d\n@@ = '+user'\nprint(f(C(), 'a'))\n"),
    c("bo", "__bo", "def f(a, b):\n    x = a or b\n    return x, @@\n@@ = 'user'\nprint(f(0, 2))\n", pre_fix="safe"),
    c("match", "__match0",
      "def f(v):\n    match v:\n        case 1:\n            return @@\n        case _:\n            return 'other'\n@@ = 'user'\nprint(f(1))\n"),
    # the slots of a keyword class sub-pattern's looked-up attribute (`case P(a=x)`)
    c("matchkw", "__matchkw0",
      "class P:\n    def __init__(self):\n        self.a = 'attr'\ndef f(v):\n    match v:\n        case P(a=x):\n"
      "            return (x, @@)\n        case _:\n            return 'other'\n@@ = 'user'\nprint(f(P()))\n"),
    # ---- comparisons / comprehensions --------------------------------------------------------
    # the chain's operands are arrow parameters; the REST of the chain is the arrow body
    c("cmp", "__cmp0",
      "def mid():\n    return 2\ndef h(v):\n    return 3 if v == 'user' else 0\ndef f():\n    return 1 < mid() < h(@@)\n@@ = 'user'\nprint(f())\n"),
    c("cmpl", "__cmpl0",
      "def lo():\n    return 1\ndef mid():\n    return 2\ndef h(v):\n    return 3 if v == 'user' else 0\ndef f():\n    return lo() < mid() < h(@@)\n@@ = 'user'\nprint(f())\n"),
    # two generators: the loop IIFE (the single-generator form is a `.filter`/`.map` chain)
    c("comp_it", "__comp_it", "@@ = 'user'\ndef f(xs):\n    return [(x, @@) for x in xs for y in [0] if x]\nprint(f([1, 0, 2]))\n", pre_fix="safe"),
    c("result", "__result", "@@ = 'user'\ndef f(xs):\n    return [(x, @@) for x in xs for y in [0] if x]\nprint(f([1, 0, 2]))\n", pre_fix="safe"),
    c("gen_it", "__gen_it", "@@ = 'user'\ndef f(xs):\n    return list((x, @@) for x in xs)\nprint(f([1, 2]))\n", pre_fix="safe"),
    # ---- calls -------------------------------------------------------------------------------
    c("cr", "__cr", "class O:\n    def m(self):\n        return 'm'\ndef f(o):\n    return o.m(), @@\n@@ = 'user'\nprint(f(O()))\n", pre_fix="safe"),
    c("cm", "__cm0",
      "class CM:\n    def __enter__(self):\n        return 'v'\n    def __exit__(self, *a):\n        return False\ndef f():\n    with CM() as c:\n        return c, @@\n@@ = 'user'\nprint(f())\n"),
    c("pc", "__pc", "def mk():\n    return lambda *a: a\ndef f(@@):\n    return mk()(*[@@, @@])\nprint(f('user'))\n"),
    # a keyword call on a non-simple receiver now goes through the #539 call guard ($cr / $cm)
    # unless the receiver is a typed builtin whose method is UNTABLED (`(1 + 2).bit_count(x=v)`),
    # which CPython refuses before any value is used: no CPython-exact program reads the temp
    c("recv", "__recv0",
      "class K:\n    def m(self, a, k=0):\n        return a, k\nclass H:\n    def __init__(self):\n        self.k = K()\ndef f(@@):\n    return H().k.m(@@, k=@@)\nprint(f('a'))\n",
      reachable=False, pre_fix="safe"),
    c("opt", "__opt1", "def h(a, b=0):\n    return (a, b)\nclass R:\n    def m(self, a, b=0):\n        return (a, b)\ndef f(g):\n    return g?.(1, b=@@)\ndef k(r):\n    return r?.m(1, b=@@)\n@@ = 'user'\nprint(f(h), f(None), k(R()), k(None))\n",
      oracle_src="def h(a, b=0):\n    return (a, b)\nclass R:\n    def m(self, a, b=0):\n        return (a, b)\ndef f(g):\n    return None if g is None else g(1, b=@@)\ndef k(r):\n    return None if r is None else r.m(1, b=@@)\n@@ = 'user'\nprint(f(h), f(None), k(R()), k(None))\n"),
    c("optrecv", "__optrecv0", "def f(xs):\n    return xs?.index(@@)\n@@ = 2\nprint(f([1, 2]), f(None))\n",
      oracle_src="def f(xs):\n    return None if xs is None else xs.index(@@)\n@@ = 2\nprint(f([1, 2]), f(None))\n"),
    # `xs.count(v)` has no inline row (InlineSpec::CountList is unreferenced by the method table)
    c("x", "__x", "def f(@@):\n    xs = [1, 2, 1, 3]\n    return xs.count(@@)\nprint(f(1))\n", reachable=False, pre_fix="safe"),
    # `s.isascii()` -> `[...s].every($c => ...)`: the lambda body holds compiler code only
    c("c", "__c", "def f(@@):\n    s = 'ab'\n    return s.isascii(), @@\nprint(f('user'))\n", reachable=False),
    # `x.__name__` -> `(($o) => ...)(x)`: the argument is evaluated outside the arrow
    c("o", "__o", "def g():\n    pass\ndef f(@@):\n    return @@.__name__\nprint(f(g))\n", reachable=False),
    # ---- defs / classes / decorators ---------------------------------------------------------
    c("def", "__def0_a", "def f(a=[1]):\n    return a, @@\n@@ = 'user'\nprint(f())\n", pre_fix="safe"),
    c("ld", "__ld0", "y = [1]\ng = lambda a=y: (a, @@)\n@@ = 'user'\nprint(g())\n", pre_fix="safe"),
    c("pykwrest", "__pykwrest", "def f(*, k=1):\n    return k, @@\n@@ = 'user'\nprint(f(k=2))\n"),
    c("kwonly", "__kwonly1", "def f(a, *, k=1):\n    return a, k, @@\n@@ = 'user'\nprint(f(0, k=2))\n"),
    # the class-attribute hoist is emitted at the class's (module) scope, after the class
    c("clsattr", "__clsattr0", "def g():\n    return (1, 2)\n@@ = 'user'\nclass K:\n    a, b = g()\nprint(K.a, K.b, @@)\n"),
    # a `__name` read inside a class is private-name-mangled (`__self` -> `_K__self`), so the only
    # user spelling that can meet the receiver alias is in a class whose name is all underscores,
    # where nothing is mangled
    c("self", "__self",
      "class _:\n    def __init__(self):\n        self.v = 1\n    def m(self):\n        def inner():\n            return self.v, @@\n        return inner()\n@@ = 'user'\nprint(_().m())\n"),
    c("dec", "__dec1",
      "def deco(tag):\n    def w(fn):\n        fn.tag = getattr(fn, 'tag', '') + tag\n        return fn\n    return w\ndef outer():\n    @deco('a')\n    @deco('b')\n    def g():\n        return 1\n    return g.tag, @@\n@@ = 'user'\nprint(outer())\n"),
    # J1 r3: the hidden class-literal key of a twice-defined method name. A Python class body cannot
    # spell `__mfn0` as a class-namespace key (name mangling: `_K__mfn0`), so no user code runs
    # against the key: the SPOT pins that a user binding of the spelling stays exact.
    c("mfn", "__mfn0",
      "@@ = 'user'\nclass K:\n    def f(self):\n        return 1\n    def f(self):\n        return 2\nprint(K().f(), @@)\n",
      reachable=False),
    # the dataclass validation list: the constructor body holds compiler code + the field params
    c("errors", "__errors",
      "from dataclasses import dataclass\n@@ = 'user'\n@dataclass(collect_errors=True)\nclass U:\n    age: int\nprint(U(3).age, @@)\n",
      reachable=False,
      oracle_src="from dataclasses import dataclass\n@@ = 'user'\n@dataclass\nclass U:\n    age: int\nprint(U(3).age, @@)\n"),
    # dcrest1: the dataclass constructor (type_call) holds the call's arguments and `__init__`'s return value in
    # `$dcargs` / `$dcret`; no user code runs in the constructor's own JS scope (recorded unreachable)
    c("dcargs", "__dcargs",
      "from dataclasses import dataclass\n@@ = 'user'\n@dataclass\nclass U:\n    a: int\n    b: str = 'x'\nprint(U(1), U(3, b=@@), @@)\n",
      reachable=False, pre_fix="safe"),
    c("dcret", "__dcret",
      "from dataclasses import dataclass\n@@ = 'user'\n@dataclass\nclass U:\n    a: str\nprint(U(@@).a, @@)\n",
      reachable=False, pre_fix="safe"),
    c("pyModG_", "__pyModG_x",
      "x = 'module'\ndef f():\n    x = 'local'\n    @@ = lambda: 'user'\n    class K:\n        y = x\n        x = 'cls'\n    return K.y, @@()\nprint(f())\n"),
    # jsc1s5: a module constant the runtime represents by an object, declared once in the preamble (`$k<n>`); a user
    # binding of the mutant's spelling is a second declaration of the name (the program does not load)
    c("k", "__k0", "@@ = 'user'\ndef f():\n    return 2.0, (1,), @@\nprint(f(), f()[1] is (1,))\n", pre_fix="safe"),
    # #858: `pyths run` starts the module itself and emits the name as a constant, so only `compile` has the temporary
    c("modname", "__modname", "@@ = 'user'\ndef f():\n    return len(__name__) > 0, @@\nprint(f())\n", arms=["compile"], pre_fix="safe"),
    # ---- imports / modules -------------------------------------------------------------------
    c("pyStar", "__pyStar0", "from math import *\n@@ = 'user'\nprint(@@, floor(2.5))\n"),
    c("pyimp_", "__pyimp_sqrt_0", "from math import sqrt\nsqrt = 5\nfrom math import sqrt\n@@ = 'user'\nprint(sqrt(4.0), @@)\n"),
    c("wasm_", "__wasm_abs",
      "print(abs(-5))\n\n\ndef abs(x: int) -> int:\n    return x * 7\n\n\nprint(abs(-5))\n@@ = 'user'\nprint(@@)\n",
      arms=["wasm"], pre_fix="safe"),
    c("pyMod_", "__pyMod_helper", "from helper import val\n@@ = 'user'\nprint(val, @@)\n",
      arms=["bundle"], files={"helper": "val = 'helper'\n"}),
    c("pyModDefault", "__pyModDefault0", "from helper import val\nprint(val)\n",
      arms=["bundle"], files={"helper": "val = 'helper'\n__default__ = val\n@@ = 'user'\n"}),
    # the checked helper of a computed `import_module(<expr>)` (one per module, `function $importModule`)
    c("importModule", "__importModule", "@@ = 'user'\nm = await import_module('./hel' + 'per.js')\n"
      "print(m.val, @@)\n", arms=["compile"], pre_fix="safe", files={"helper": "val = 'helper'\n"},
      oracle_src="@@ = 'user'\nimport importlib\nm = importlib.import_module('hel' + 'per')\nprint(m.val, @@)\n"),
]


def oracle(row: dict) -> str:
    with tempfile.TemporaryDirectory() as td:
        d = pathlib.Path(td)
        for name, text in row.get("files", {}).items():
            (d / f"{name}.py").write_text(text, encoding="utf-8")
        (d / "case.py").write_text(row.get("oracle_src", row["src"]), encoding="utf-8")
        rc, out, err = spawn.run_capped([sys.executable, "-E", "-s", "-X", "utf8", "case.py"], cwd=str(d),
                                        timeout=60, oracle=True)
    if rc != 0:
        raise SystemExit(f"CPython raised on the {row['family']} SPOT (a generator bug, not a pin):\n{err}")
    return out.replace("\r\n", "\n")


def main() -> int:
    if sys.version_info[:2] != (3, 14):
        print(f"run with the pinned oracle (py -3.14), not {sys.version}", file=sys.stderr)
        return 2
    seen = set()
    for row in CASES:
        assert row["family"] not in seen, row["family"]
        seen.add(row["family"])
        row["expected"] = oracle(row)
        # sibling modules are written with the pyths source suffix by the harness
        if "files" in row:
            row["files"] = {f"{k}.ps": v for k, v in row["files"].items()}
    (HERE / "cases.json").write_text(json.dumps({"oracle": "py -3.14", "cases": CASES}, indent=1) + "\n",
                                     encoding="utf-8", newline="\n")
    print(f"wrote {len(CASES)} cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
