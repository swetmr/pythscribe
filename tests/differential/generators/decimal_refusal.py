"""A shared diffkit generator: the compile-time refusal of the `decimal` operations the runtime does not port (#637).

CPython computes every one of these operations; PythScribe refuses them LOUDLY. Where the receiver is STATICALLY a
`decimal.Decimal` the refusal is at COMPILE time (`crates/pyths_codegen_js/src/decimal_refusal.rs`): no statement of
the program runs, both lanes fail at the `pyths compile` / `pyths run` stage with the keyed message. Where the receiver
is known only at run time, the runtime's keyed `PythscribeRefused` is raised at the call.

The case space:

  refused ops     every unported attribute of the SHIPPED runtime (`decimal.js:_UNPORTED`, read from the file), `**` /
                  `pow()` / `**=` with a Decimal or int operand (both orders), the 'N' format type (f-string, format(),
                  `__format__`), a name the module does not export through `getattr` / `hasattr` (round 7: no
                  constructor literal is refused for its exponent; those rows are twins judged against CPython)
  table rows      (round 3) every attribute the runtime refuses at lookup (`_UNPORTED` + `_UNPORTED_SLOTS`) x the
                  lookup spellings (getattr 2 / 3 arguments, `type(x).<n>`, `x.__class__.<n>`, `Decimal.<n>`,
                  `x.__getattribute__`, `Decimal.__getattribute__`, a `getattr` alias, a stored bound method); the power
                  operation's callables (a `pow` alias, `operator.pow` / `__pow__` / `ipow` / `__ipow__`, `builtins.pow`,
                  the from-imports) with the Decimal as base and as exponent; the 'N' format type's spellings (a
                  `format` alias, bound / unbound `__format__`, `builtins.format`, `str.format` templates)
  call shapes     (round 4) every tracked callable's canonical positional call on a static receiver (`SHAPE_CANON`:
                  `pow` with the Decimal as base / exponent / modulus, aliases, `operator.pow` / `__pow__`, `format`,
                  bound / unbound `__format__`, `getattr` 2 / 3 arguments and its alias, bound / unbound
                  `__getattribute__`, the constructor's literal and its alias, `round` / `abs` / `type` results, `str.format`
                  templates; round 7: the constructor's canonicals are ADMITTED, `key` None, so every one of their
                  shapes is a twin) x every shape over CPython's own signature of the callee (`inspect.signature`, or the
                  oracle's "takes no keyword arguments" probe): positional, keywords (each suffix, reversed), `*` of a
                  list / tuple display (whole, split, head), `**` of a dict display (whole, split, with a keyword, a
                  repeated key), `*` and `**` mixed, an empty `*xs` / `**kw`, a non-display `*xs` / `**kw` holding an
                  operand, a duplicate (position + keyword, keyword + `**`), an unknown keyword, a missing and an extra
                  argument, an optional parameter given its default by keyword. The verdict of each shape is the
                  ORACLE's: a CPython spy (a `Decimal` subclass recording where CPython touches the operation, its
                  methods binding exactly as the C ones) says whether the shape reaches the operation (where the spy
                  cannot observe the canonical call, outcome equality with the canonical decides); a shape that reaches
                  it with static operands must be refused at compile time with the canonical's key; the others are
                  twins judged against CPython. The Rust signature table (`decimal_refusal.rs:sig`) is checked against
                  CPython's signatures on every run (`check_sigs`), the spy's against CPython's (`check_spy`).
  materialisation (round 5) the argument tuple and keyword dict as CPython BUILDS them (`nest_rows`): every canonical
                  call (builtins, aliases, bound / unbound dunders, `operator.pow`, the constructor, `str.format` /
                  `str.format_map` templates by index and by name) with its arguments rewritten through generated
                  containers: nesting depth 1..3 x `*` list / tuple / one-element set / dict keys and `**` dict
                  displays x where the split falls x overwrite order (the operand then a decoy, a decoy then the
                  operand, three writes, a repeated literal key) x the replacing entry known (a display) / not
                  static (`**kw`, a computed key, `*xs`) / empty x display-level update vs call-level merge (a
                  repeated keyword raises there) x a non-string key. Each verdict is the oracle's (the spy); every
                  rewriter also declares its intent (reach / divert) and the run fails if CPython disagrees, so
                  both polarities exist for every canonical. A row that reaches the operation with every operand
                  the operation reads held by displays must be refused at compile time (else an ESCAPE); every
                  other row is a twin that must execute (a compile-time refusal of a twin is a FALSE REFUSAL).
  access paths    a literal; a variable; `from decimal import Decimal as D`; `import decimal as dm; dm.Decimal`;
                  `getattr(dm, "Decimal")`; `from decimal import *`; the class object itself; `getattr(x, "<op>")`;
                  a `Decimal`-annotated parameter; the call of a `-> Decimal` function; a ported method's result; a
                  walrus; a `global` and a `nonlocal` binding; a name rebound by `+`; a lambda; a class body
  twins           the admitted near misses, each compared with CPython (or, where the receiver is known only at run
                  time, pinned to the runtime's keyed refusal): an unannotated parameter, a container element, an
                  instance attribute, a user subclass (with and without its own method), a rebound name, a shadowed
                  `Decimal`, a float exponent, a dynamic attribute name, a comprehension variable, ported formats,
                  in-range literals, exported module names, `hasattr`, and non-decimal `**` / `.sqrt` in the module

Every refused row is a program of its own (`group=None`): a compile refusal fails the whole program. A refused row
carries a declared refusal pin (stage + the exact first error line); a twin carries none, or a value pin.

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/decimal_refusal.py

PINS: `decimal_refusal.pins.json`, written by `plans/decport4/gen_refusal_pins.py` from a bootstrap run, which checks
each refused row's message names exactly its expected key and that no twin is refused at compile time.
`DECIMAL_REFUSAL_BOOTSTRAP=1` runs the rows unpinned; `DECIMAL_REFUSAL_TWINS_ONLY=1` runs the twins alone (the
runtime mutants `decimal_refusal.mutants.json` are judged on them:
`diffkit mutants --gen ... --mutants tests/differential/generators/decimal_refusal.mutants.json`).
"""
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402
from decimal import Decimal  # noqa: E402  (the oracle's own class: signatures for the spy check)

PINS = HERE / "decimal_refusal.pins.json"
LANES = ("compile", "run")
BOOTSTRAP = os.environ.get("DECIMAL_REFUSAL_BOOTSTRAP") == "1"

SETUP = r'''
from decimal import Decimal


def _x(f):
    try:
        v = f()
    except Exception as e:
        return ('raise', type(e).__name__, str(e))
    return ('value', type(v).__name__, str(v))
'''


def unported() -> list:
    src = (REPO / "runtime" / "src" / "stdlib" / "decimal.js").read_text(encoding="utf-8")
    m = re.search(r"const _UNPORTED = \[(.*?)\];", src, re.S)
    if m is None:
        raise diffkit.DiffkitError("decimal_refusal: decimal.js's _UNPORTED list moved")
    names = re.findall(r'"([A-Za-z_][A-Za-z0-9_]*)"', m.group(1))
    if len(names) != m.group(1).count('"') // 2 or len(names) < 30:
        raise diffkit.DiffkitError(f"decimal_refusal: implausibly few unported names: {names}")
    return names


def slots() -> list:
    """The refused special-method names (`decimal.js:_UNPORTED_SLOTS`: refused at lookup, `**` through the slot)."""
    src = (REPO / "runtime" / "src" / "stdlib" / "decimal.js").read_text(encoding="utf-8")
    m = re.search(r"const _UNPORTED_SLOTS = \[(.*?)\];", src, re.S)
    if m is None:
        raise diffkit.DiffkitError("decimal_refusal: decimal.js's _UNPORTED_SLOTS list moved")
    return re.findall(r'"([A-Za-z_][A-Za-z0-9_]*)"', m.group(1))


# The builtins CPython defines on some platforms only: `WindowsError`, the alias of OSError that
# `Objects/exceptions.c:_PyBuiltins_AddExceptions` adds under `#ifdef MS_WINDOWS`. The fallback list is the portable set.
PLATFORM_BUILTINS = frozenset({"WindowsError"})


def portable_builtins(names) -> list:
    """`dir(builtins)` without the platform-only names (the same list on every host)."""
    return sorted(set(names) - PLATFORM_BUILTINS)


def check_builtins() -> None:
    """decimal_refusal.rs's PY_BUILTINS (the LOAD_NAME / LOAD_GLOBAL fallback) must be the oracle's portable
    `dir(builtins)`."""
    import builtins
    src = (REPO / "crates" / "pyths_codegen_js" / "src" / "decimal_refusal.rs").read_text(encoding="utf-8")
    m = re.search(r"pub const PY_BUILTINS: &\[&str\] = &\[(.*?)\];", src, re.S)
    if m is None or sorted(re.findall(r'"([^"]+)"', m.group(1))) != portable_builtins(dir(builtins)):
        raise diffkit.DiffkitError("decimal_refusal: decimal_refusal.rs PY_BUILTINS differs from the oracle's dir(builtins)")


POW = "Decimal.__pow__ (**, pow())"
RPOW = "Decimal.__rpow__ (**, pow())"
FMT_N = "format type 'N'"


def refused_rows():
    """(id, program body, expected key). The body runs after SETUP; it must never get to run."""
    rows = []
    for m in unported():
        rows.append((f"lit.{m}", f"print('side effect')\nprint(_x(lambda: Decimal('4').{m}))", f"Decimal.{m}"))
    for m in ("sqrt", "exp", "normalize", "as_tuple"):
        k = f"Decimal.{m}"
        rows += [
            (f"var.{m}", f"d = Decimal('4')\nprint(_x(lambda: d.{m}()))", k),
            (f"alias.{m}", f"from decimal import Decimal as D\nprint(_x(lambda: D('4').{m}()))", k),
            (f"modalias.{m}", f"import decimal as dm\nx = dm.Decimal(4)\nprint(_x(lambda: x.{m}()))", k),
            (f"modgetattr.{m}", f"import decimal as dm\nC = getattr(dm, 'Decimal')\nprint(_x(lambda: C(4).{m}()))", k),
            (f"star.{m}", f"from decimal import *\nprint(_x(lambda: Decimal(4).{m}()))", k),
            (f"classobj.{m}", f"print(_x(lambda: Decimal.{m}))", k),
            (f"getattr.{m}", f"print(_x(lambda: getattr(Decimal(4), '{m}')()))", k),
            (f"getattrdef.{m}", f"print(_x(lambda: getattr(Decimal(4), '{m}', None)))", k),
            (f"param.{m}", f"def f(d: Decimal):\n    return d.{m}()\nprint(_x(lambda: f(Decimal(4))))", k),
            (f"strann.{m}", f"def f(d: 'Decimal'):\n    return d.{m}()\nprint(_x(lambda: f(Decimal(4))))", k),
            (f"annassign.{m}", f"d: Decimal = Decimal(4)\nprint(_x(lambda: d.{m}()))", k),
            (f"ret.{m}", f"def g() -> Decimal:\n    return Decimal(4)\nprint(_x(lambda: g().{m}()))", k),
            (f"chain.{m}", f"print(_x(lambda: Decimal(4).quantize(Decimal('0.1')).{m}()))", k),
            (f"arith.{m}", f"x = Decimal(4)\nx = x + 1\nx *= 2\nprint(_x(lambda: (-x).{m}()))", k),
            (f"walrus.{m}", f"if (y := Decimal(4)):\n    pass\nprint(_x(lambda: y.{m}()))", k),
            (f"global.{m}", f"def setg():\n    global gd\n    gd = Decimal(4)\nsetg()\nprint(_x(lambda: gd.{m}()))", k),
            (f"nonlocal.{m}", f"def outer():\n    v = Decimal(1)\n    def inner():\n        nonlocal v\n"
                              f"        v = Decimal(4)\n    inner()\n    return v.{m}()\nprint(_x(outer))", k),
            (f"real.{m}", f"print(_x(lambda: Decimal(4).real.{m}()))", k),
            (f"abs.{m}", f"print(_x(lambda: abs(Decimal(-4)).{m}()))", k),
            (f"classbody.{m}", f"class K:\n    v = Decimal(4).{m}\nprint(_x(lambda: K.v))", k),
            (f"lambdadef.{m}", f"h = lambda d=Decimal(4).{m}: d\nprint(_x(h))", k),
        ]
    rows += [
        ("pow.dd", "print(_x(lambda: Decimal(2) ** Decimal(3)))", POW),
        ("pow.di", "d = Decimal(2)\nprint(_x(lambda: d ** 2))", POW),
        ("pow.dbool", "print(_x(lambda: Decimal(2) ** True))", POW),
        ("pow.id", "print(_x(lambda: 2 ** Decimal(2)))", RPOW),
        ("pow.builtin", "print(_x(lambda: pow(Decimal(2), 3)))", POW),
        ("pow.builtin3", "print(_x(lambda: pow(Decimal(2), 3, 5)))", POW),
        ("pow.rbuiltin", "print(_x(lambda: pow(2, Decimal(3))))", RPOW),
        ("pow.aug", "d = Decimal(2)\nd **= 3\nprint(_x(lambda: d))", POW),
        ("pow.alias", "import decimal as dm\nprint(_x(lambda: dm.Decimal(2) ** -1))", POW),
        ("fmt.fstr", "print(_x(lambda: f'{Decimal(2):N}'))", FMT_N),
        ("fmt.fstrw", "print(_x(lambda: f'{Decimal(2):>10N}'))", FMT_N),
        ("fmt.format", "print(_x(lambda: format(Decimal(2), 'N')))", FMT_N),
        ("fmt.dunder", "print(_x(lambda: Decimal(2).__format__('.3N')))", FMT_N),
        ("mod.getattr", "import decimal\nprint(_x(lambda: getattr(decimal, 'getcontext')))", "decimal.getcontext"),
        ("mod.hasattr", "import decimal as dm\nprint(_x(lambda: hasattr(dm, 'localcontext')))", "decimal.localcontext"),
        ("mod.Context", "import decimal\nprint(_x(lambda: getattr(decimal, 'Context', None)))", "decimal.Context"),
    ]
    # round 3 (M10): THE operation table's lookup spellings, for EVERY attribute the runtime refuses at lookup (the
    # 33 methods and the two power slots), each on a statically known receiver
    def key_of(n):
        return {"__pow__": POW, "__rpow__": RPOW}.get(n, f"Decimal.{n}")
    for n in unported() + slots():
        k = key_of(n)
        rows += [
            (f"tbl.getattr.{n}", f"d = Decimal(4)\nprint(_x(lambda: getattr(d, '{n}')))", k),
            (f"tbl.getattr3.{n}", f"d = Decimal(4)\nprint(_x(lambda: getattr(d, '{n}', None)))", k),
            (f"tbl.type.{n}", f"d = Decimal(4)\nprint(_x(lambda: type(d).{n}))", k),
            (f"tbl.dunderclass.{n}", f"d = Decimal(4)\nprint(_x(lambda: d.__class__.{n}))", k),
            (f"tbl.cls.{n}", f"print(_x(lambda: Decimal.{n}))", k),
            (f"tbl.getattribute.{n}", f"d = Decimal(4)\nprint(_x(lambda: d.__getattribute__('{n}')))", k),
            (f"tbl.clsgetattribute.{n}", f"print(_x(lambda: Decimal.__getattribute__(Decimal(4), '{n}')))", k),
            (f"tbl.gaalias.{n}", f"ga = getattr\nprint(_x(lambda: ga(Decimal(4), '{n}')))", k),
            (f"tbl.stored.{n}", f"d = Decimal(4)\nm = d.{n}\nprint(_x(lambda: m))", k),
        ]
    for n in slots():
        rows.append((f"lit.{n}", f"print('side effect')\nprint(_x(lambda: Decimal('4').{n}(2)))", key_of(n)))
    # the power operation's callable spellings, with the Decimal as the base (POW) or the exponent (RPOW)
    pow_spellings = {
        "alias": ("p = pow\n", "p"),
        "operator": ("import operator\n", "operator.pow"),
        "operator_dunder": ("import operator\n", "operator.__pow__"),
        "operator_ipow": ("import operator\n", "operator.ipow"),
        "operator_idunder": ("import operator\n", "operator.__ipow__"),
        "operator_as": ("import operator as op\n", "op.pow"),
        "from_operator": ("from operator import pow as opow\n", "opow"),
        "from_operator_ipow": ("from operator import ipow\n", "ipow"),
        "builtins": ("import builtins\n", "builtins.pow"),
        "from_builtins": ("from builtins import pow as bp\n", "bp"),
    }
    for sid, (pre, f) in pow_spellings.items():
        rows += [
            (f"powsp.{sid}.base", f"{pre}print(_x(lambda: {f}(Decimal(2), 3)))", POW),
            (f"powsp.{sid}.dd", f"{pre}print(_x(lambda: {f}(Decimal(2), Decimal(3))))", POW),
            (f"powsp.{sid}.exp", f"{pre}print(_x(lambda: {f}(2, Decimal(3))))", RPOW),
        ]
    # the 'N' format type's spellings
    fmt_spellings = {
        "alias": ("fmt = format\n", "fmt(Decimal(2), '{s}')"),
        "bound": ("f = Decimal(2).__format__\n", "f('{s}')"),
        "unbound": ("", "Decimal.__format__(Decimal(2), '{s}')"),
        "builtins": ("import builtins\n", "builtins.format(Decimal(2), '{s}')"),
        "template_auto": ("", "'<{{:{s}}}>'.format(Decimal(2))"),
        "template_index": ("", "'{{1:{s}}} {{0}}'.format(1, Decimal(2))"),
        "template_name": ("", "'{{x:{s}}}'.format(x=Decimal(2))"),
    }
    for sid, (pre, call) in fmt_spellings.items():
        for si, spec in enumerate(("N", ">8N", "+N")):
            rows.append((f"fmtsp.{sid}.{si}", f"{pre}print(_x(lambda: {call.format(s=spec)}))", FMT_N))
    # round 4 (M13): every call shape of every tracked callable (the oracle decides which reach the operation)
    rows += shape_rows()[0]
    return rows


TWINS = {
    # receivers known only at run time: the runtime's keyed refusal at the call (pinned), never a value
    "rt.param": "def f(d):\n    return d.sqrt()\nprint(_x(lambda: f(Decimal(4))))",
    "rt.elem": "print(_x(lambda: [Decimal(4)][0].sqrt()))",
    "rt.attr": "class H:\n    def __init__(self, v):\n        self.v = v\nprint(_x(lambda: H(Decimal(4)).v.sqrt()))",
    "rt.sub": "class MyD(Decimal):\n    pass\nprint(_x(lambda: MyD(4).sqrt()))",
    "rt.comp": "print(_x(lambda: [x.sqrt() for x in [Decimal(4)]]))",
    "rt.dyn": "n = 'sq' + 'rt'\nprint(_x(lambda: getattr(Decimal(4), n)()))",
    "rt.powparam": "def f(e):\n    return Decimal(2) ** e\nprint(_x(lambda: f(3)))",
    "rt.cond": "import random\nx = Decimal(4) if random.random() < 2 else 4\nprint(_x(lambda: x.sqrt()))",
    "rt.fmtdyn": "s = 'N'\nprint(_x(lambda: format(Decimal(2), s)))",
    # admitted and equal to CPython
    "eq.subown": "class MyD(Decimal):\n    def sqrt(self):\n        return 'own'\nprint(_x(lambda: MyD(4).sqrt()))",
    "eq.rebound": "x = Decimal(1)\nx = 5\nprint(_x(lambda: x ** 2))",
    "eq.shadow": "def f():\n    Decimal = list\n    return Decimal().copy()\nprint(_x(f))",
    "eq.shadowmod": "def f(decimal):\n    return decimal.sqrt()\nclass S:\n    def sqrt(self):\n        return 's'\nprint(_x(lambda: f(S())))",
    "eq.floatexp": "print(_x(lambda: Decimal(2) ** 2.5))",
    "eq.strexp": "print(_x(lambda: Decimal(2) ** 'a'))",
    "eq.fmt": "print(_x(lambda: (f'{Decimal(2):.2f}', format(Decimal('2.675'), '.2f'), f'{Decimal(2):>8}')))",
    "eq.lit": "print(_x(lambda: (Decimal('1E+999999'), Decimal('1E+2251799813685248'), Decimal('1E-1000026'))))",
    # round 7: every exponent inside CPython's exact-conversion limits is a value (no exponent refusal)
    "eq.exp.big": "print(_x(lambda: Decimal('1E+999999999999999999')))",
    "eq.exp.kw": "print(_x(lambda: Decimal(value='1E-2251799813685249')))",
    "eq.exp.adj": "print(_x(lambda: Decimal('12.5E+2251799813685248')))",
    "eq.exp.dyn": "s = '1E+' + '9' * 18\nprint(_x(lambda: Decimal(s)))",
    "eq.exp.limits": "print(_x(lambda: (Decimal('1E-1999999999999999997'), Decimal('0E+999999999999999999'), Decimal((1, (2, 5), -2**62)))))",
    "eq.exp.beyond": "print(_x(lambda: Decimal('1E+1000000000000000000')))",
    "eq.modnames": "import decimal as dm\nprint(_x(lambda: (getattr(dm, 'Decimal') is Decimal, hasattr(dm, 'ROUND_UP'), getattr(dm, 'ROUND_UP'))))",
    "eq.hasattr": "print(_x(lambda: (hasattr(Decimal(1), 'sqrt'), hasattr(Decimal, 'exp'))))",
    "eq.math": "import math\nx = 4\nprint(_x(lambda: (math.sqrt(x), x ** 2, 2 ** x, pow(x, 2), 4 ** 0.5)))",
    "eq.userclass": "class U:\n    def sqrt(self):\n        return 'u'\n    def __pow__(self, o):\n        return 'p'\nu = U()\nprint(_x(lambda: (u.sqrt(), u ** 2, Decimal(1) + 1)))",
    "eq.ported": "d = Decimal('2.5')\nprint(_x(lambda: (d.quantize(Decimal('1')), d.copy_abs(), d.compare(1), abs(d), -d, d.real, d + 1, d * d)))",
    "eq.attrstore": "class B:\n    pass\nb = B()\nb.sqrt = Decimal(2)\nprint(_x(lambda: b.sqrt))",
    "eq.identity": "class M(Decimal):\n    pass\nd = Decimal('1.5')\nm = M('1.5')\nprint(_x(lambda: (Decimal(d) is d, Decimal(value=d) is d, Decimal(d, None) is d, Decimal.from_number(d) is d, Decimal(m) is m, type(Decimal(m)).__name__, M(d) is d, M.from_number(d) is d, Decimal.from_number(m) is m, Decimal.from_float(1.5) is Decimal.from_float(1.5))))",
    "eq.intpow": "print(_x(lambda: (2 ** 10, pow(2, 3, 5), 2 ** -1)))",
    # round 3: the near misses of the new spellings
    "eq.hasattrslots": "print(_x(lambda: (hasattr(Decimal(1), '__pow__'), hasattr(Decimal, '__rpow__'), hasattr(Decimal(1), 'nope'))))",
    "eq.subfloatpow": "class MyD(Decimal):\n    pass\nprint(_x(lambda: MyD(2) ** 2.5))",
    "eq.subrstrpow": "class MyD(Decimal):\n    pass\nprint(_x(lambda: 'a' ** MyD(2)))",
    "eq.operator": "import operator\nprint(_x(lambda: (operator.pow(2, 3), operator.pow(2.5, 2), operator.add(Decimal(1), 2))))",
    "eq.poweralias": "p = pow\nprint(_x(lambda: (p(2, 3), p(2, 3, 5))))",
    "eq.strfmt": "print(_x(lambda: ('{!r:>20}'.format(Decimal(1)), '{0.real}'.format(Decimal(1)), '{:>6}'.format(Decimal(2)), format(Decimal(2), '>5'))))",
    "eq.typeported": "d = Decimal('2.5')\nprint(_x(lambda: (type(d).quantize(d, Decimal(1)), d.__class__, type(d).__name__, d.__format__('.2f'))))",
    "eq.reflfloatpow": "print(_x(lambda: 2.5 ** Decimal(2)))",
}


# ------------------------------------------------------------------------------------------- round 4: call shapes
# Every tracked callable's canonical POSITIONAL call on a static receiver (`id`, prelude, callee, positional argument
# sources, suffix, the expected key, the Rust `Callee` whose signature row binds it). The shapes are generated from
# CPython's own signature of the callee (`inspect.signature`, or, for a builtin without one, the oracle's own
# "takes no keyword arguments" probe), and each shape's verdict is the ORACLE's: a shape whose outcome equals its
# canonical twin's reaches the same operation and must be refused at compile time with the same key; a shape CPython
# rejects (argument binding) or answers differently is a twin judged against CPython. The last field: how many leading
# arguments the operation reads (`ternary_op` reads the modulus only when neither base nor exponent is a Decimal; a
# template renders its fields in order), so a shape that puts one of them in a non-display container is DYNAMIC: its
# receiver is known only at run time.
SHAPE_CANON = [
    ("pow.base", "", "pow", ["Decimal(4)", "2"], "", POW, "Pow", 2),
    ("pow.mod", "", "pow", ["Decimal(4)", "2", "5"], "", POW, "Pow", 2),
    ("pow.modnone", "", "pow", ["Decimal(4)", "2", "None"], "", POW, "Pow", 2),
    ("pow.exp", "", "pow", ["2", "Decimal(4)"], "", RPOW, "Pow", 2),
    ("pow.modulus", "", "pow", ["2", "3", "Decimal(5)"], "", POW, "Pow", 3),
    ("powalias.base", "p = pow\n", "p", ["Decimal(4)", "2"], "", POW, "Pow", 2),
    ("oppow.base", "import operator\n", "operator.pow", ["Decimal(4)", "2"], "", POW, "OpPow", 2),
    ("opdpow.exp", "import operator\n", "operator.__pow__", ["2", "Decimal(4)"], "", RPOW, "OpPow", 2),
    ("opfrom.base", "from operator import pow as opow\n", "opow", ["Decimal(4)", "2"], "", POW, "OpPow", 2),
    ("format", "", "format", ["Decimal(2)", "'>6N'"], "", FMT_N, "Format", 2),
    ("fmtalias", "fmt = format\n", "fmt", ["Decimal(2)", "'>6N'"], "", FMT_N, "Format", 2),
    ("boundfmt", "f = Decimal(2).__format__\n", "f", ["'>5N'"], "", FMT_N, "BoundFormat", 1),
    ("unboundfmt", "", "Decimal.__format__", ["Decimal(2)", "'>4N'"], "", FMT_N, "UnboundFormat", 2),
    ("getattr", "", "getattr", ["Decimal(2)", "'sqrt'"], "", "Decimal.sqrt", "Getattr", 2),
    ("getattr3", "", "getattr", ["Decimal(2)", "'exp'", "None"], "", "Decimal.exp", "Getattr", 2),
    ("gaalias", "ga = getattr\n", "ga", ["Decimal(2)", "'ln'"], "", "Decimal.ln", "Getattr", 2),
    ("boundga", "g = Decimal(2).__getattribute__\n", "g", ["'sqrt'"], "", "Decimal.sqrt", "BoundGetattribute", 1),
    ("unboundga", "", "Decimal.__getattribute__", ["Decimal(2)", "'normalize'"], "", "Decimal.normalize",
     "UnboundGetattribute", 2),
    # (round 7) ADMITTED canonicals (`key` None): the constructor of a value whose exponent the runtime used to refuse;
    # every shape is a twin judged against CPython
    ("ctor", "", "Decimal", ["'1E+999999999999999999'"], "", None, None, 1),
    ("ctor2", "", "Decimal", ["'1E-2251799813685249'", "None"], "", None, None, 1),
    ("ctoralias", "from decimal import Decimal as DA\n", "DA", ["'1E+999999999999999999'"], "", None, None, 1),
    ("round", "", "round", ["Decimal('2.5')", "1"], ".sqrt()", "Decimal.sqrt", "Round", 2),
    ("abs", "", "abs", ["Decimal(-4)"], ".sqrt()", "Decimal.sqrt", "Abs", 1),
    ("type", "", "type", ["Decimal(4)"], ".exp", "Decimal.exp", "Type", 1),
    ("strfmt", "", "'{0:N}|{1}'.format", ["Decimal(2)", "1"], "", FMT_N, None, 1),
    ("strfmt2", "", "'{1}|{0:N}'.format", ["Decimal(2)", "1"], "", FMT_N, None, 2),
    ("fmtmap", "", "'{x:N}|{y}'.format_map", ["{'x': Decimal(2), 'y': 1}"], "", FMT_N, "FormatMap", 1),
]


def rust_sigs() -> dict:
    """`decimal_refusal.rs:sig` and its `SIG_*` constants: Callee name -> (names, posonly, required)."""
    src = (REPO / "crates" / "pyths_codegen_js" / "src" / "decimal_refusal.rs").read_text(encoding="utf-8")
    out = {}
    for lhs, names, po, rq in re.findall(r"((?:Callee::\w+(?:\s*\|\s*)?)+) => s\(&\[([^\]]*)\], (\d+), (\d+)\)", src):
        for c in re.findall(r"Callee::(\w+)", lhs):
            out[c] = (re.findall(r'"(\w+)"', names), int(po), int(rq))
    consts = dict((n, (re.findall(r'"(\w+)"', names), int(po), int(rq))) for n, names, po, rq in re.findall(
        r"const SIG_(\w+): Sig = Sig \{\s*names: &\[([^\]]*)\],\s*posonly: (\d+),\s*required: (\d+)", src))
    if set(consts) != {"FORMAT_MAP"} or len(out) < 12:
        raise diffkit.DiffkitError("decimal_refusal: decimal_refusal.rs's signature table moved")
    out["FormatMap"] = consts["FORMAT_MAP"]
    return out


def _oracle_ns(prelude: str) -> dict:
    import warnings
    warnings.simplefilter("ignore", DeprecationWarning)  # the 'N' format type is deprecated in 3.14
    ns = {}
    exec(SETUP + prelude, ns)
    return ns


def _outcome(ns: dict, expr: str):
    try:
        v = eval(expr, ns)
    except Exception as e:  # noqa: BLE001 -- the oracle's own outcome, compared by type and text
        return ("raise", type(e).__name__, str(e))
    return ("value", type(v).__name__, re.sub(r" at 0x[0-9a-f]+", "", str(v)))


# The reachability spy: a `Decimal` subclass that records the point where CPython touches each table operation (its
# attribute lookup, its `__pow__` / `__rpow__` slot, its `__format__` with the spec), so a shape that reaches the
# operation and THEN raises (a template's later field) is still "reached".
# A subclass is not entered where only the C type's slot is (`ternary_op`'s modulus slot); for such a canonical the
# spy sees nothing and the verdict falls back to the outcome equality above.
# Each spy method binds its arguments exactly as the C method it stands for (`inspect.signature` of the slot wrappers;
# `_decimal.c:dec_format` parses "O|O"; `dec_new` takes `value`, `context` by keyword), so a shape CPython rejects at
# binding is rejected by the spy before it records anything.
SPY = r"""
_log = []
_NO = object()
class _Spy(Decimal):
    def __new__(cls, value='0', context=None):
        r = Decimal.__new__(cls, value, context)
        _log.append(('new',))
        return r
    def __getattribute__(self, name, /):
        _log.append(('attr', name))
        return Decimal.__getattribute__(self, name)
    def __pow__(self, value, mod=None, /):
        _log.append(('attr', '__pow__'))
        return Decimal.__pow__(self, value, mod)
    def __rpow__(self, value, mod=None, /):
        _log.append(('attr', '__rpow__'))
        return Decimal.__rpow__(self, value, mod)
    def __format__(self, spec, override=_NO, /):
        _log.append(('format', spec))
        return Decimal.__format__(self, spec) if override is _NO else Decimal.__format__(self, spec, override)
"""


def check_spy() -> None:
    """The spy's slot signatures are the oracle's (where CPython publishes one)."""
    import inspect
    ns = _oracle_ns(SPY)
    for n in ("__getattribute__", "__pow__", "__rpow__"):
        want = str(inspect.signature(getattr(Decimal, n)))
        got = str(inspect.signature(getattr(ns["_Spy"], n)))
        if want != got:
            raise diffkit.DiffkitError(f"decimal_refusal: the spy's {n}{got} is not CPython's {n}{want}")
    if str(inspect.signature(ns["_Spy"])) != str(inspect.signature(Decimal)):
        raise diffkit.DiffkitError("decimal_refusal: the spy's constructor signature is not CPython's")


def _spied(pre: str, expr: str, key: str):
    """Did CPython touch the operation `key` evaluating `expr` with every Decimal a spy? (None: the spy saw nothing at
    all, not even a construction: it cannot observe this program.)"""
    pre = pre.replace("from decimal import Decimal as DA\n", "DA = _Spy\n").replace("Decimal", "_Spy")
    ns = _oracle_ns(SPY)
    exec(pre, ns)
    del ns["_log"][:]
    _outcome(ns, expr.replace("Decimal", "_Spy"))
    log = ns["_log"]
    if key is None:
        return False  # an admitted canonical: no operation is refused
    if key in (POW, RPOW):
        return ("attr", "__pow__" if key == POW else "__rpow__") in log
    if key == FMT_N:
        return any(e[0] == "format" and e[1].endswith("N") for e in log)
    return ("attr", key.split(".", 1)[1]) in log


def _params(ns: dict, callee: str, args: list) -> list:
    """CPython's parameters of the callee: [(name, positional_only, has_default)] (for the positional arguments)."""
    import inspect
    f = eval(callee, ns)
    try:
        sig = inspect.signature(f)
    except ValueError:
        sig = None
    if sig is not None:
        ps = [p for p in sig.parameters.values()
              if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        if any(p.kind == p.VAR_POSITIONAL for p in sig.parameters.values()):
            return None  # `*args` (str.format): the positions only
        return [(p.name, p.kind == p.POSITIONAL_ONLY, p.default is not p.empty) for p in ps]
    # no signature: the oracle's own probe must say the builtin takes no keywords; its names are never used then
    o = _outcome(ns, f"{callee}({', '.join(args)}, zz_probe=None)")
    if o[0] != "raise" or "takes no keyword arguments" not in o[2]:
        raise diffkit.DiffkitError(f"decimal_refusal: cannot derive {callee}'s parameters from the oracle: {o}")
    return [(f"arg{i}", True, False) for i in range(len(args))]


def check_sigs() -> None:
    """The Rust signature table must be the oracle's: names, positional-only count, required count."""
    rs = rust_sigs()
    for cid, pre, callee, args, _s, key, rc, _n in SHAPE_CANON:
        if key is None:
            continue  # an admitted canonical: the pass binds no signature for it
        ns = _oracle_ns(pre)
        ps = _params(ns, callee, args)
        if ps is None:
            continue
        names, po, rq = rs[rc]
        if all(not n.startswith("arg") for n, _p, _d in ps):
            want = ([n for n, _p, _d in ps], sum(p for _n, p, _d in ps), sum(not d for _n, _p, d in ps))
            got = (names[:len(ps)] if len(names) > len(ps) else names, po, rq)
            # a bound method's signature omits `self`; the Rust row of an unbound call names it
            if (want[0] != got[0] and want[0] != names) or want[1] > po or want[2] != rq:
                raise diffkit.DiffkitError(f"decimal_refusal: {rc} signature {rs[rc]} differs from CPython's {want}")
        elif po != len(names):
            raise diffkit.DiffkitError(f"decimal_refusal: {rc} takes no keywords in CPython; Rust row {rs[rc]}")


def _call(callee, pos, kw=(), star=None, dstar=None, extra_kw=()):
    parts = list(pos)
    if star is not None:
        parts.append(star)
    parts += [f"{n}={v}" for n, v in kw]
    if dstar is not None:
        parts.append(dstar)
    parts += list(extra_kw)
    return f"{callee}({', '.join(parts)})"


def _dict(items):
    return "{" + ", ".join(f"{n!r}: {v}" for n, v in items) + "}"


def shapes_of(callee: str, args: list, params):
    """(shape id, expression, prelude, dyn_from) for every call shape of `callee(*args)`. `dyn_from`: the first argument
    index held by a container whose contents are not a display (None: every argument is static)."""
    m = len(args)
    out = [("pos", _call(callee, args), "", None),
           ("star", _call(callee, [], star=f"*[{', '.join(args)}]"), "", None),
           ("startuple", _call(callee, [], star=f"*({', '.join(args)},)"), "", None)]
    for k in range(1, m):
        out.append((f"starsplit{k}", _call(callee, args[:k], star=f"*[{', '.join(args[k:])}]"), "", None))
        out.append((f"starhead{k}", f"{callee}(*[{', '.join(args[:k])}], {', '.join(args[k:])})", "", None))
    out.append(("extra", _call(callee, args + ["0"] * (4 - m + 1)), "", None))
    out.append(("unknownkw", _call(callee, args, extra_kw=["zz_unknown=1"]), "", None))
    out.append(("emptystar", _call(callee, args, star="*xs"), "xs = []\n", None))
    out.append(("emptydstar", _call(callee, args, dstar="**kw"), "kw = {}\n", None))
    out.append(("dynstar", _call(callee, args[:1], star="*xs"), f"xs = [{', '.join(args[1:])}]\n", 1))
    out.append(("dynall", _call(callee, [], star="*xs"), f"xs = [{', '.join(args)}]\n", 0))
    if m > 1:
        out.append(("missing", _call(callee, args[:1]), "", None))
    if params is None:
        return out
    names = [n for n, _p, _d in params]
    kwable = [i for i, (_n, po, _d) in enumerate(params) if not po]
    for k in range(m):
        # positions [k, m) by keyword (CPython rejects a positional-only one)
        out.append((f"kw{k}", _call(callee, args[:k], kw=list(zip(names[k:m], args[k:]))), "", None))
        out.append((f"dstar{k}", _call(callee, args[:k], dstar="**" + _dict(zip(names[k:m], args[k:]))), "", None))
        if k < m - 1:
            out.append((f"kwdstar{k}", _call(callee, args[:k], kw=[(names[k], args[k])],
                                             dstar="**" + _dict(zip(names[k + 1:m], args[k + 1:]))), "", None))
    if m > 1:
        out.append(("kwrev", _call(callee, [], kw=list(zip(names[:m], args))[::-1]), "", None))
        out.append(("mix", _call(callee, [], star=f"*[{args[0]}]", dstar="**" + _dict(zip(names[1:m], args[1:]))),
                    "", None))
        out.append(("dynkw", _call(callee, args[:1], dstar="**kw"), f"kw = {_dict(zip(names[1:m], args[1:]))}\n",
                    1))
    out.append(("dup.poskw", _call(callee, args, kw=[(names[0], args[0])]), "", None))
    last = m - 1
    out.append(("dup.kwdstar", _call(callee, args[:last], kw=[(names[last], args[last])],
                                     dstar="**" + _dict([(names[last], args[last])])), "", None))
    out.append(("dupdisplay", _call(callee, args[:last], dstar="**{" + f"{names[last]!r}: 0, {names[last]!r}: "
                                    f"{args[last]}" + "}"), "", None))
    if kwable and max(kwable) >= m:
        # an optional parameter the canonical call leaves at its default, given its default by keyword
        i = max(kwable)
        out.append((f"default.{names[i]}", _call(callee, args, kw=[(names[i], "None")]), "", None))
    return out


# The result-kind axis: `Scopes::eval` infers the kind of a tracked callable's RESULT (`pow` / `operator.pow`, `round`,
# `abs`, `type`); a table attribute read on a result that is NOT a Decimal must stay admitted. Each callable is called
# on the operand kinds its arms distinguish (int / Decimal / float / None), every shape positional and by keyword
# where CPython allows it; the oracle decides (an int result: AttributeError; a Decimal: the operation).
KIND_CALLS = [
    ("", "pow", ["2", "3"]), ("", "pow", ["2", "3", "5"]), ("", "pow", ["2", "-1"]), ("", "pow", ["2.5", "2"]),
    ("import operator\n", "operator.pow", ["2", "3"]),
    ("", "round", ["Decimal('2.5')"]), ("", "round", ["Decimal('2.5')", "None"]), ("", "round", ["7", "1"]),
    ("", "round", ["7"]), ("", "round", ["2.5"]), ("", "round", ["Decimal('2.5')", "1"]),
    ("", "abs", ["-2"]), ("", "abs", ["True"]), ("", "abs", ["Decimal(-2)"]), ("", "type", ["2"]),
]


def kind_rows():
    """(refused rows, twins) of the result-kind axis: `<call>.sqrt()` (a table attribute) on each result."""
    refused, twins = [], {}
    for i, (pre, callee, args) in enumerate(KIND_CALLS):
        ns = _oracle_ns(pre)
        params = _params(ns, callee, args)
        exprs = [("pos", f"{callee}({', '.join(args)})")]
        if params is not None:
            names = [n for n, _p, _d in params]
            exprs.append(("kw", f"{callee}({', '.join(f'{n}={a}' for n, a in zip(names, args))})"))
        for sid, call in exprs:
            expr = f"{call}.sqrt()"
            got = _outcome(_oracle_ns(pre), expr)
            rid = f"shape.kind.{i}.{callee.split('.')[-1]}.{sid}"
            if got[0] == "value" and got[1] == "Decimal":
                refused.append((rid, f"{pre}print('side effect')\nprint(_x(lambda: {expr}))", "Decimal.sqrt"))
            else:
                twins[rid] = f"{pre}print(_x(lambda: {expr}))"
    return refused, twins


# The template axis: `str.format` renders its fields in order (`unicode_format.h:output_markup`), each through
# `get_field_object` (the argument, `.name` getattrs, `[key]` items) and `render_field`. Ordered pairs of field kinds
# (a Decimal's 'N' by index / auto / name / attribute, an unported method's lookup, a plain field, a missing index or
# name, an unmatched brace, a conversion, an item, an unknown attribute), formatted with static arguments; the spy
# decides whether (and which operation first) CPython reaches.
TEMPLATE_PARTS = ["{0:N}", "{:N}", "{1}", "{}", "{5}", "{x:N}", "{y}", "}", "{0.real:N}", "{0.sqrt}", "{0!r:N}",
                  "{0[0]:N}", "{0.real.exp}", "{x.nope}"]


def _first_op(pre: str, expr: str):
    """The key of the first table operation CPython touches evaluating `expr` (every Decimal a spy), or None."""
    pre = pre.replace("Decimal", "_Spy")
    ns = _oracle_ns(SPY)
    exec(pre, ns)
    del ns["_log"][:]
    _outcome(ns, expr.replace("Decimal", "_Spy"))
    names = set(unported())
    for e in ns["_log"]:
        if e[0] == "format" and e[1].endswith("N"):
            return FMT_N
        if e[0] == "attr" and e[1] in names:
            return f"Decimal.{e[1]}"
    return None


def template_rows():
    refused, twins = [], {}
    combos = [(a,) for a in TEMPLATE_PARTS] + [(a, b) for a in TEMPLATE_PARTS for b in TEMPLATE_PARTS if a != b]
    for i, parts in enumerate(combos):
        t = "|".join(parts)
        expr = f"{t!r}.format(Decimal(2), 1, x=Decimal(3))"
        rid = f"shape.tmpl.{i}"
        key = _first_op("", expr)
        if key is not None:
            refused.append((rid, f"print('side effect')\nprint(_x(lambda: {expr}))", key))
        else:
            twins[rid] = f"print(_x(lambda: {expr}))"
    # (round 5) `str.format_map` renders the same fields from a mapping: no tuple, so an index / auto field is a
    # ValueError that ends the rendering
    fm = [(a,) for a in TEMPLATE_PARTS] + [p for a in TEMPLATE_PARTS if a != "{x:N}" for p in ((a, "{x:N}"), ("{x:N}", a))]
    for i, parts in enumerate(fm):
        t = "|".join(parts)
        expr = f"{t!r}.format_map({{'x': Decimal(3), 'y': 1, '0': Decimal(2)}})"
        rid = f"shape.tmplmap.{i}"
        key = _first_op("", expr)
        if key is not None:
            refused.append((rid, f"print('side effect')\nprint(_x(lambda: {expr}))", key))
        else:
            twins[rid] = f"print(_x(lambda: {expr}))"
    return refused, twins


# ------------------------------------------------------------------------------------- round 5: materialisation
# The argument tuple and the keyword dict as CPython builds them (`codegen.c:codegen_call_helper_impl`,
# `starunpack_helper_impl`, `codegen_dict`; `LIST_EXTEND`, `DICT_UPDATE`, `DICT_MERGE`). Each canonical call is split
# at `k` (its first `k` operands positional, the rest by keyword where CPython's signature allows it) and its two
# parts are REWRITTEN through generated containers. `_Other` is the decoy operand: it answers every operation itself,
# so a call whose operand a later entry replaced by it no longer reaches the Decimal's operation.
OTHER = r"""
class _Other:
    sqrt = 'OK'
    exp = 'OK'
    ln = 'OK'
    normalize = 'OK'
    real = 'OK'
    def __pow__(self, o, m=None):
        return 'OK'
    def __rpow__(self, o, m=None):
        return 'OK'
    def __format__(self, spec):
        return 'OK'
"""
DECOYS = ["_Other()", "'real'", "'>6'", "'1'", "{'x': _Other(), 'y': 1}"]
# keyword canonicals CPython's signatures do not describe (`str.format(*args, **kwargs)`): (id, callee, positional
# sources, keyword (name, source) pairs, key, the operands the operation reads: indices into positional + keyword)
NEST_KW_CANON = [
    ("strfmtkw", "'{x:N}|{y}'.format", [], [("x", "Decimal(2)"), ("y", "1")], FMT_N, 1),
    ("strfmtmix", "'{0:N}|{y}|{x.real:N}'.format", ["Decimal(2)"], [("y", "1"), ("x", "Decimal(3)")], FMT_N, 1),
    # the field of an operand the operation does not read is rendered FIRST: when only its value is not static it is
    # still certainly passed, so the Decimal's field after it is still reached
    ("strfmtkw2", "'{y}|{x:N}'.format", [], [("x", "Decimal(2)"), ("y", "1")], FMT_N, 1),
]
# The result-kind context: a tracked callable's RESULT used as an operand. An optional parameter a container that is
# not a display may supply makes the result's kind unknown (a twin, known only at run time); every display spelling
# of "not passed" / "passed None" keeps it static. (`{A}`: the extra arguments; `P`: the optional parameter's name.)
# (`pow(2, 3)`'s own result is not a static kind in the pass: `int ** int` may be a float, so it is not listed.)
KINDCTX_CALLS = [("round", "Decimal(2) ** round(Decimal('2.5'){A})", "ndigits"),
                 ("roundalias", "Decimal(2) ** rnd(Decimal('2.5'){A})", "ndigits")]
KINDCTX_ARGS = [  # (id, extra arguments, prelude, known only at run time)
    ("none", "", "", False), ("dempty", ", **{}", "", False), ("dempty2", ", **{**{}, **{**{}}}", "", False),
    ("sempty", ", *[]", "", False), ("sempty2", ", *[*(), *[*[]]]", "", False),
    ("knone", ", P=None", "", False), ("dnone", ", **{'P': None}", "", False),
    ("ownone", ", **{'P': 1, **{'P': None}}", "", False), ("pnone", ", *[*[None]]", "", False),
    ("unk.early", ", **{**kw, 'P': None}", "kw = {}\n", False),
    ("unk.dstar", ", **kw", "kw = {}\n", True), ("unk.dstar2", ", **{**kw}", "kw = {}\n", True),
    ("unk.dstar3", ", **{**{**kw}}", "kw = {}\n", True), ("unk.star", ", *xs", "xs = []\n", True),
    ("unk.star2", ", *[*xs]", "xs = []\n", True), ("unk.late", ", **{'P': None, **kw}", "kw = {}\n", True),
    ("unk.key", ", **{'P': None, kk: None}", "kk = 'P'\n", True),
]


def _L(xs):
    return "[" + ", ".join(xs) + "]"


def _T(xs):
    return "(" + ", ".join(xs) + ("," if len(xs) == 1 else "") + ")"


def _D(items):
    return "{" + ", ".join(items) + "}"


def _kv(n, v):
    return f"{n!r}: {v}"


def pos_rewrites(P: list):
    """(sid, argument fragments, prelude, dyn_from, intent) for the positional operands `P` (dyn_from: the first
    operand index a container that is not a display may supply; intent: 'reach' / 'divert' / None = the oracle's)."""
    k = len(P)
    if k == 0:
        return [("p.none", [], "", None, "reach"),
                ("p.empty3", ["*[*(*[],)]", "*{}"], "", None, "reach")]
    last = P[-1]

    def chain(xs, d=0):
        f = _L if d % 2 == 0 else _T
        return "*" + (f([xs[0]]) if len(xs) == 1 and d else f([xs[0]] + ([chain(xs[1:], d + 1)] if xs[1:] else
                                                                           ["*()"] if d == 0 else [])))
    out = [
        ("p.flat", list(P), "", None, "reach"),
        ("p.chain", [chain(P)], "", None, "reach"),
        ("p.wrap3", ["*" + _L(["*" + _T(["*" + _L(P)])])], "", None, "reach"),
        ("p.wrap3t", ["*" + _T(["*" + _L(["*" + _T(P)])])], "", None, "reach"),
        ("p.empties", ["*" + _L(["*[]", P[0], "*()"] + P[1:] + ["*[*()]"]), "*(*[],)"], "", None, "reach"),
        ("p.tail3", P[:-1] + ["*" + _L(["*" + _L(["*" + _T([last])])])], "", None, "reach"),
        ("p.head2", ["*" + _T(["*" + _L([P[0]])])] + P[1:], "", None, "reach"),
        ("p.each", ["*" + _L(["*" + _T([x])]) for x in P], "", None, "reach"),
        ("p.dictempty", ["*{}", "*" + _L(["*{}"] + P), "*{**{}}"], "", None, "reach"),
        ("p.set1", P[:-1] + ["*{" + last + "}"], "", None, None),
        ("p.setnest", P[:-1] + ["*{*" + _L(["*" + _T([last])]) + "}"], "", None, None),
        ("p.extra", ["*" + _L(P + ["*" + _L(["0", "*[0, 0, 0]"])])], "", None, None),
        ("p.missing", ["*" + _L(P[:-1] + ["*[]", "*(*(),)"])], "", None, None),
        # operands a container that is not a display holds: known only at run time
        ("p.unk.tail", ["*" + _L([P[0], "*xs"])], f"xs = {_L(P[1:])}\n", 1, "reach"),
        ("p.unk.tail0", P + ["*" + _L(["*" + _T(["*xs"])])], "xs = []\n", k, "reach"),
        ("p.unk.head", ["*" + _L(["*xs"] + P)], "xs = []\n", 0, "reach"),
        ("p.unk.mid", ["*" + _L([P[0], "*" + _T(["*xs"])] + P[1:])], "xs = []\n", 1, "reach"),
        ("p.unk.deep", ["*" + _L(["*" + _L(["*" + _L(["*xs"])])])], f"xs = {_L(P)}\n", 0, "reach"),
        ("p.set2", P[:-1] + ["*{" + last + ", " + last + "}"], "", k - 1, None),
    ]
    if last[:1] in "'\"":
        out.append(("p.dictkey", P[:-1] + ["*{" + last + ": 0}"], "", None, "reach"))
        out.append(("p.dictkey2", P[:-1] + ["*{" + last + ": 0, **{" + last + ": 1}, **{}}"], "", None, "reach"))
        out.append(("p.dictkeyunk", P[:-1] + ["*{" + last + ": 0, **kw}"], "kw = {}\n", k - 1, "reach"))
    else:
        out.append(("p.dictkeyns", P[:-1] + ["*{" + last + ": 0}"], "", k - 1, None))
    return out


def kw_rewrites(K: list, decoys: dict, anykw: bool = False):
    """(sid, argument fragments, prelude, unknown, intent) for the keyword operands `K` = [(name, source)].
    `decoys`: name -> a decoy source for the operands the operation reads (the oracle chose each). `unknown`: the
    names whose value an entry that is not static may have replaced (True: every one). `anykw`: the callee takes
    arbitrary keywords (`str.format`), so a key naming no operand is legal."""
    if not K:
        return [("k.none", [], "", False, "reach"),
                ("k.empty3", ["**{**{**{}}, **{}}"], "", False, "reach"),
                ("k.empty.call", ["**{}", "**{**{}}"], "", False, "reach")]
    items = [_kv(n, v) for n, v in K]
    named = [f"{n}={v}" for n, v in K]

    def chain(its):
        return "**" + _D([its[0]] + ([chain(its[1:])] if its[1:] else ["**{}"]))
    out = [
        ("k.flat", ["**" + _D(items)], "", False, "reach"),
        ("k.chain", [chain(items)], "", False, "reach"),
        ("k.wrap3", ["**" + _D(["**" + _D(["**" + _D(items)])])], "", False, "reach"),
        ("k.empties", ["**" + _D(["**{}"] + items + ["**{**{}}"])], "", False, "reach"),
        ("k.split", ["**" + _D(items[:1]), "**" + _D(["**" + _D(items[1:])])], "", False, "reach"),
        ("k.named.nest", named[:1] + ["**" + _D(["**" + _D(items[1:])])], "", False, "reach"),
        ("k.nest.named", ["**" + _D(["**" + _D(items[:1])])] + named[1:], "", False, "reach"),
        # the call's own `**` is a MERGE: an operand that is not static there cannot replace a keyword
        ("k.call.unk", ["**" + _D(items), "**" + _D(["**kw"])], "kw = {}\n", False, "reach"),
        ("k.call.unk.named", named + ["**" + _D(["**" + _D(["**kw"])])], "kw = {}\n", False, "reach"),
        ("k.call.unk.bare", named + ["**kw"], "kw = {}\n", False, "reach"),
        ("k.call.unk.bare2", ["**kw", "**" + _D(items)], "kw = {}\n", False, "reach"),
        # a key that is not a string: TypeError under a signature, legal under str.format
        ("k.nonstr", ["**" + _D(["1: 0"] + items)], "", False, None),
        ("k.nonstr.nest", ["**" + _D(items + ["**" + _D(["**{None: 0}"])])], "", False, None),
        # (below) a key that is not static and names no operand: legal under str.format only, where it may still
        # have replaced an operand, so the operands are known only at run time
    ]
    if anykw:
        out.append(("k.unk.key.other", ["**" + _D(items + ["kk: 0"])], "kk = 'zz_other'\n", True, None))
    for n, v in K:
        d = decoys.get(n)
        if d is None:
            continue
        this, dec = _kv(n, v), _kv(n, d)
        with_dec = [dec if it == this else it for it in items]
        out += [
            # a display's later entry REPLACES the earlier one (`DICT_UPDATE`)
            (f"k.ow.late.{n}", ["**" + _D(with_dec + ["**" + _D([this])])], "", False, "reach"),
            (f"k.ow.early.{n}", ["**" + _D(items + ["**" + _D([dec])])], "", False, "divert"),
            (f"k.ow.late3.{n}", ["**" + _D(with_dec + ["**" + _D(["**" + _D(["**" + _D([this])])])])], "", False, "reach"),
            (f"k.ow.early3.{n}", ["**" + _D(["**" + _D(items), "**" + _D(["**" + _D(["**" + _D([dec])])])])], "", False,
             "divert"),
            (f"k.ow.lit.late.{n}", ["**" + _D(["**" + _D([dec, this])] + [i for i in items if i != this])], "", False,
             "reach"),
            (f"k.ow.lit.early.{n}", ["**" + _D(["**" + _D([this, dec])] + [i for i in items if i != this])], "", False,
             "divert"),
            (f"k.ow.three.{n}", ["**" + _D(items + ["**" + _D([dec, "**" + _D([this])])])], "", False, "reach"),
            (f"k.ow.three2.{n}", ["**" + _D(with_dec + ["**" + _D([this]), dec])], "", False, "divert"),
            (f"k.ow.inner.{n}", ["**" + _D(with_dec + ["**" + _D([dec, "**" + _D([dec, this])])])], "", False, "reach"),
            # an entry that is not static may replace every earlier entry, and none of the later ones
            (f"k.unk.late.empty.{n}", ["**" + _D(items + ["**kw"])], "kw = {}\n", True, "reach"),
            (f"k.unk.late.hit.{n}", ["**" + _D(items + ["**kw"])], f"kw = {_D([dec])}\n", True, "divert"),
            (f"k.unk.early.{n}", ["**" + _D(["**kw"] + items)], f"kw = {_D([dec])}\n", False, "reach"),
            (f"k.unk.deep.late.{n}", ["**" + _D(items + ["**" + _D(["**" + _D(["**kw"])])])], f"kw = {_D([dec])}\n", True,
             "divert"),
            (f"k.unk.deep.early.{n}", ["**" + _D(["**" + _D(["**" + _D(["**kw"])])] + items)], f"kw = {_D([dec])}\n", False,
             "reach"),
            (f"k.unk.reset.{n}", ["**" + _D(items + ["**kw", this])], f"kw = {_D([dec])}\n",
             [n2 for n2, _v in K if n2 != n], "reach"),
            (f"k.unk.key.late.{n}", ["**" + _D(items + [f"kk: {d}"])], f"kk = {n!r}\n", True, "divert"),
            (f"k.unk.key.early.{n}", ["**" + _D([f"kk: {d}"] + items)], f"kk = {n!r}\n", False, "reach"),
            (f"k.unk.key.deep.{n}", ["**" + _D(items + ["**" + _D(["**" + _D([f"kk: {d}"])])])], f"kk = {n!r}\n", True,
             "divert"),
            # the CALL's merge raises on a repeated keyword (`DICT_MERGE`)
            (f"k.call.dup.{n}", ["**" + _D(items), "**" + _D([dec])], "", False, "divert"),
            (f"k.call.dup.nest.{n}", ["**" + _D(with_dec), "**" + _D(["**" + _D(["**" + _D([this])])])], "", False, "divert"),
            (f"k.call.dup.named.{n}", named + ["**" + _D(["**" + _D([dec])])], "", False, "divert"),
        ]
    return out


NEST_STATS = {"rows": 0, "refused": 0, "twins": 0, "dynamic": 0, "diverted": 0, "canonicals": 0, "decoyed operands": 0}
_NEST = None


def nest_rows():
    """(refused rows, twins) of the materialisation axis, each verdict from the oracle."""
    global _NEST
    if _NEST is not None:
        return _NEST
    refused, twins = [], {}
    canon = []
    for cid, pre, callee, args, suffix, key, _rc, nops in SHAPE_CANON:
        params = _params(_oracle_ns(pre), callee, args)
        m = len(args)
        names = [n for n, _p, _d in params[:m]] if params is not None else []
        kwable = [i for i, p in enumerate(params[:m]) if not p[1]] if params is not None else []
        # the splits: all positional; and, where every operand from k on can be a keyword, k = 0 and k = m - 1
        splits = [m] + sorted({k for k in (0, m - 1) if kwable and all(i in kwable for i in range(k, m))})
        for k in splits:
            canon.append((f"{cid}.k{k}", pre, callee, args[:k], list(zip(names[k:m], args[k:])), suffix, key, nops))
    for cid, callee, pos, kws, key, nops in NEST_KW_CANON:
        canon.append((cid, "", callee, pos, kws, "", key, nops))
    for cid, pre, callee, P, K, suffix, key, nops in canon:
        NEST_STATS["canonicals"] += 1
        pre = pre + OTHER

        def call(pf, kf):
            return f"{callee}({', '.join(list(pf) + list(kf))}){suffix}"
        flat = call(P, [f"{n}={v}" for n, v in K])
        cval = _outcome(_oracle_ns(pre), flat)
        if cval[0] != "value":
            raise diffkit.DiffkitError(f"decimal_refusal: nest canonical {cid} does not compute in CPython: {cval}")
        spy = _spied(pre, flat, key)

        def reached(spre, expr):
            if key is None:
                return False  # an admitted canonical: every row is a twin
            return _spied(pre + spre, expr, key) if spy else _outcome(_oracle_ns(pre + spre), expr) == cval
        # the oracle chooses each read operand's decoy: the first candidate whose flat call no longer reaches
        decoys = {}
        for j, (n, _v) in enumerate(K):
            if len(P) + j >= nops:
                continue
            for d in DECOYS:
                if not reached("", call(P, [f"{n2}={d if n2 == n else v2}" for n2, v2 in K])):
                    decoys[n] = d
                    break
        # (an operand no value diverts has none: with a Decimal base, `ternary_op` enters its slot whatever the
        # exponent is; the canonical with the Decimal as the exponent carries that operand's overwrite rows)
        NEST_STATS["decoyed operands"] += len(decoys)
        k = len(P)
        anykw = callee.endswith(".format")
        # an operand is known only at run time when a container that is not a display may supply it: a positional
        # one from index `dyn` on (the keyword ones are bound by name), a keyword one an unknown entry may replace
        rows = [(sid, pf, [f"{n}={v}" for n, v in K], spre, dyn is not None and dyn < min(nops, k), intent)
                for sid, pf, spre, dyn, intent in pos_rewrites(P)]
        rows += [(sid, P, kf, spre,
                  any(k + j < nops for j, (n, _v) in enumerate(K) if unk is True or (unk and n in unk)), intent)
                 for sid, kf, spre, unk, intent in kw_rewrites(K, decoys, anykw)]
        # both parts deep at once
        deep_p = [f for sid, f, _s, _d, _i in pos_rewrites(P) if sid in ("p.wrap3", "p.empty3")]
        deep_k = [f for sid, f, _s, _d, _i in kw_rewrites(K, decoys, anykw) if sid in ("k.wrap3", "k.empty3")]
        rows.append(("pk.deep", deep_p[0], deep_k[0], "", False, "reach"))
        for sid, pf, kf, spre, dynamic, intent in rows:
            expr = call(pf, kf)
            hit = reached(spre, expr)
            if key is not None and intent is not None and hit != (intent == "reach"):
                raise diffkit.DiffkitError(f"decimal_refusal: nest row {cid}.{sid} `{expr}`: the generator intends "
                                           f"{intent}, CPython {'reaches' if hit else 'does not reach'} the operation")
            rid = f"shape.nest.{cid}.{sid}"
            NEST_STATS["rows"] += 1
            if hit and not dynamic:
                refused.append((rid, f"{pre}{spre}print('side effect')\nprint(_x(lambda: {expr}))", key))
                NEST_STATS["refused"] += 1
            else:
                twins[rid] = f"{pre}{spre}print(_x(lambda: {expr}))"
                NEST_STATS["twins"] += 1
                NEST_STATS["dynamic" if hit else "diverted"] += 1
    # `a, b = <display>` unpacks the same materialised sequence (`UNPACK_SEQUENCE` of the built list / tuple)
    for wrap, f in (("list", _L), ("tuple", _T)):
        for sid, pf, spre, dyn, _intent in pos_rewrites(["Decimal(4)", "2"]):
            pre = f"{spre}def _f():\n    a, b = {f(pf) if pf else f([])}\n    return a ** b\n"
            hit = _spied(pre, "_f()", POW)
            rid = f"shape.nest.unpack.{wrap}.{sid}"
            NEST_STATS["rows"] += 1
            if hit and dyn is None:
                refused.append((rid, f"{pre}print('side effect')\nprint(_x(_f))", POW))
                NEST_STATS["refused"] += 1
            else:
                twins[rid] = f"{pre}print(_x(_f))"
                NEST_STATS["twins"] += 1
                NEST_STATS["dynamic" if hit else "diverted"] += 1
    for cid, tmpl, pname in KINDCTX_CALLS:
        for aid, extra, spre, dynamic in KINDCTX_ARGS:
            expr = tmpl.replace("{A}", extra.replace("P", pname))
            spre = "rnd = round\n" + spre.replace("P", pname)
            hit = _spied(spre, expr, POW)
            if not hit:
                raise diffkit.DiffkitError(f"decimal_refusal: kind-context row `{expr}` does not reach the power operation")
            rid = f"shape.nest.kindctx.{cid}.{aid}"
            NEST_STATS["rows"] += 1
            if dynamic:
                twins[rid] = f"{spre}print(_x(lambda: {expr}))"
                NEST_STATS["twins"] += 1
                NEST_STATS["dynamic"] += 1
            else:
                refused.append((rid, f"{spre}print('side effect')\nprint(_x(lambda: {expr}))", POW))
                NEST_STATS["refused"] += 1
    if NEST_STATS["decoyed operands"] < 8:
        raise diffkit.DiffkitError(f"decimal_refusal: too few operands have a decoy (the overwrite axis): {NEST_STATS}")
    _NEST = (refused, twins)
    return _NEST


_SHAPES = None
SHAPE_STATS = {"spy": 0, "equality": 0, "reached-then-raised": 0, "equal-unreached": 0}


def shape_rows():
    """(refused rows [(id, body, key)], twins {id: body}), each verdict from the oracle."""
    global _SHAPES
    if _SHAPES is not None:
        return _SHAPES
    check_sigs()
    check_spy()
    refused, twins = [], {}
    for cid, pre, callee, args, suffix, key, _rc, nops in SHAPE_CANON:
        ns = _oracle_ns(pre)
        canon = _outcome(ns, f"{callee}({', '.join(args)}){suffix}")
        if canon[0] != "value":
            raise diffkit.DiffkitError(f"decimal_refusal: canonical {cid} does not compute in CPython: {canon}")
        # the spy decides where it can see the canonical call reach its operation; else the outcome equality
        spy = _spied(pre, f"{callee}({', '.join(args)}){suffix}", key)
        for sid, expr, spre, dyn_from in shapes_of(callee, args, _params(ns, callee, args)):
            dynamic = dyn_from is not None and dyn_from < nops
            expr = expr + suffix
            body = f"{pre}{spre}print('side effect')\nprint(_x(lambda: {expr}))"
            rid = f"shape.{cid}.{sid}"
            got = _outcome(_oracle_ns(pre + spre), expr)
            reached = key is not None and (_spied(pre + spre, expr, key) if spy else got == canon)
            SHAPE_STATS["spy" if spy else "equality"] += 1
            if spy and (got == canon) != reached:
                SHAPE_STATS["reached-then-raised" if reached else "equal-unreached"] += 1
            if reached and not dynamic:
                refused.append((rid, body, key))
            else:
                twins[rid] = f"{pre}{spre}print(_x(lambda: {expr}))"
    for r_, t_ in (kind_rows(), template_rows(), nest_rows()):
        refused += r_
        twins.update(t_)
    _SHAPES = (refused, twins)
    return _SHAPES


def _pins():
    if BOOTSTRAP or not PINS.is_file():
        return {}
    return json.loads(PINS.read_text(encoding="utf-8"))


def expected() -> dict:
    """refused case id -> the key its message must name."""
    return {f"ref.{i}": k for i, _b, k in refused_rows()}


def cases():
    check_builtins()
    pins = _pins()
    # `DECIMAL_REFUSAL_TWINS_ONLY=1`: the twins alone (the runtime mutant runner needs a baseline that executes)
    twins_only = os.environ.get("DECIMAL_REFUSAL_TWINS_ONLY") == "1"
    for cid, body, _k in ([] if twins_only else refused_rows()):
        cid = f"ref.{cid}"
        yield diffkit.case(cid, "0", setup=SETUP + body + "\n", lanes=LANES, group=None,
                           label=f"decimal refusal {cid}", pins=pins.get(cid, {}))
    for cid, body in list(TWINS.items()) + list(shape_rows()[1].items()):
        cid = f"twin.{cid}"
        # the body's last line `print(<observation>)` is the case's expression (a value pin can name it)
        head, last = body.rsplit("\n", 1) if "\n" in body else ("", body)
        if not (last.startswith("print(") and last.endswith(")")):
            raise diffkit.DiffkitError(f"decimal_refusal: twin {cid} must end with print(<observation>)")
        yield diffkit.case(cid, last[len("print("):-1], setup=SETUP + head + "\n", lanes=LANES, group=None,
                           label=f"decimal twin {cid}", pins=pins.get(cid, {}))
