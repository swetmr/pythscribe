"""A shared diffkit generator: the decimal refusal's binding analysis in CLASS and MODULE bodies, in statement order (#637).

A class body runs top to bottom with name lookups (`Python/codegen.c:codegen_nameop` emits LOAD_NAME for a name bound
in the class block; `Python/bytecodes.c:LOAD_NAME` reads the class namespace, then the module globals, then the
builtins, never an enclosing function's local). So whether `x.sqrt()` in a class body looks the method up on a
`Decimal` depends on which statements of the body ran before it, and on the module global `x`. A module body falls
back to the builtins the same way. The compile-time refusal may fire only where EVERY execution of the lookup sees a
`Decimal` (the static fact); everywhere else the program must run as CPython does (or reach the runtime's keyed refusal
at the lookup, where CPython's receiver IS a `Decimal`).

The case space (generated, not hand-picked; one READ per program): class bodies made of 1..3 statements from {READ, x = Decimal, x = Other,
w = (x := Decimal)} that contain a READ, under each module global {none, x = Decimal, x = Other}; the same bodies of
length <= 2 inside a function whose own local `x` is a Decimal (it must NOT be seen); MODULE bodies made of 1..3
statements from {READ, = Decimal, = Other, del, if True: = Decimal, if False: = Decimal, walrus} for a plain name `x`
(no fallback: NameError) and a builtin name `max` (fallback: the builtin); module loops whose body reads before it
binds; a function reading the builtin name before / after the module binds it. (An `if` / `del` / `for` / `try`
directly in a CLASS body is refused by the compiler, #592: those orderings are exercised in module bodies, which run in
the same LOAD_NAME order, and in the unit tests of `decimal_refusal.rs`.)

Each program has ONE lookup site (it may run more than once, in a loop); it prints whether CPython's receiver is
a `Decimal` (`recv Decimal` / `recv other`) before the lookup, so the oracle states the static
fact: `plans/decport3/gen_scopes_pins.py` accepts a compile-time refusal only when every CPython `recv` line is
`Decimal` (or the read never runs with a value), and a run-time difference only when it is the keyed refusal at a
`Decimal` receiver.

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/decimal_scopes.py

`DECIMAL_SCOPES_BOOTSTRAP=1` runs the rows unpinned.
"""
import itertools
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

PINS = HERE / "decimal_scopes.pins.json"
LANES = ("compile", "run")
BOOTSTRAP = os.environ.get("DECIMAL_SCOPES_BOOTSTRAP") == "1"

SETUP = r'''
from decimal import Decimal


OBS = []


def _rec(s):
    OBS.append(s)


class Other:
    def sqrt(self):
        return 7
'''

# (a `try` directly in a class body is not supported by the compiler, #592: the guard is around the class statement)
READ = "r{i} = (_rec('recv Decimal' if type(x) is Decimal else 'recv other'), x.sqrt())[1]"
ELEMS = {
    "R": READ,
    "BD": "x = Decimal(4)",
    "BO": "x = Other()",
    "DEL": "x = 0\ndel x",
    "IFT": "if len('a') > 0:\n    x = Decimal(4)",
    "IFF": "if len('a') > 1:\n    x = Decimal(4)",
    "WAL": "w = (x := Decimal(4))",
}
GLOBALS = {"none": "", "gD": "x = Decimal(4)\n", "gO": "x = Other()\n"}


def _indent(s: str, n: int) -> str:
    return "\n".join((" " * n + l) if l else l for l in s.split("\n"))


def _body(seq) -> str:
    out, k = [], 0
    for e in seq:
        if e == "R":
            out.append(READ.format(i=k))
            k += 1
        else:
            out.append(ELEMS[e])
    return "\n".join(out)


# the class-body elements the compiler admits (an `if` / `del` / `for` / `try` directly in a class body is refused,
# #592: those orderings are generated for MODULE bodies, which run in the same LOAD_NAME order)
CLASS_ELEMS = ("R", "BD", "BO", "WAL")
CLS_OBS = "(tuple(OBS), [repr(getattr(C, 'r%d' % i, None)) for i in range(3)])"


def _guarded_class(seq) -> str:
    return ("try:\n    class C:\n" + _indent(_body(seq), 8) + "\nexcept Exception as e:\n"
            "    _rec('err ' + type(e).__name__)\n    C = None\n")


def _module_body(seq, name: str) -> str:
    out, k = [], 0
    for e in seq:
        if e == "R":
            out.append("try:\n    " + READ.format(i=k).replace("x", name) + "\nexcept Exception as e:\n"
                       "    _rec('err ' + type(e).__name__)")
            k += 1
        elif e == "DEL":
            out.append(f"try:\n    del {name}\nexcept NameError:\n    pass")
        else:
            out.append(ELEMS[e].replace("x", name))
    return "\n".join(out) + "\n"


def rows():
    out = []
    for n in (1, 2, 3):
        for seq in itertools.product(CLASS_ELEMS, repeat=n):
            if seq.count("R") != 1:
                continue  # one lookup site per program: the refusal is judged at that site
            sid = "_".join(seq)
            for gid, g in GLOBALS.items():
                out.append((f"cls.{gid}.{sid}", g + _guarded_class(seq), CLS_OBS))
            if n <= 2:
                # inside a function whose own local `x` is a Decimal: the class body's LOAD_NAME never sees it
                fn = "def f():\n    x = Decimal(4)\n" + _indent(_guarded_class(seq), 4) + "\n    return C\nC = f()\n"
                out.append((f"fn.{sid}", fn, CLS_OBS))
    # module bodies: every element, a plain name (no fallback: NameError) and a builtin name (fallback: the builtin)
    for n in (1, 2, 3):
        for seq in itertools.product(ELEMS, repeat=n):
            if seq.count("R") != 1:
                continue
            sid = "_".join(seq)
            for name in ("x", "max"):
                out.append((f"mod.{name}.{sid}", _module_body(seq, name), "tuple(OBS)"))
    # module loops: the read before the binding in the same loop body
    for name in ("x", "max"):
        for bid, b in (("BD", "Decimal(4)"), ("BO", "Other()")):
            out.append((f"loop.{name}.{bid}", "for _i in range(2):\n" + _indent(_module_body(["R"], name), 4)
                        + f"\n    {name} = {b}\n", "tuple(OBS)"))
    # a function reading a module global that is a builtin name, before / after the module binds it
    fread = ("def g():\n    try:\n        return (_rec('recv Decimal' if type(max) is Decimal else 'recv other'), "
             "max.sqrt())[1]\n"
             "    except Exception as e:\n        _rec('err ' + type(e).__name__)\n")
    out += [
        ("fnglobal.before", fread + "g()\nmax = Decimal(4)\n", "tuple(OBS)"),
        ("fnglobal.after", fread + "max = Decimal(4)\ng()\n", "tuple(OBS)"),
    ]
    return out


def _pins():
    if BOOTSTRAP or not PINS.is_file():
        return {}
    return json.loads(PINS.read_text(encoding="utf-8"))


def cases():
    pins = _pins()
    for cid, body, expr in rows():
        yield diffkit.case(cid, expr, setup=SETUP + body, lanes=LANES, group=None,
                           label=f"decimal scopes {cid}", pins=pins.get(cid, {}))
