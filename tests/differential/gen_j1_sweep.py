"""J1 edge sweep: class bodies run top to bottom in the class namespace (#598, #503).

J1 r4 (Codex r3 BLOCKER 6): the rows below are joined by the four-axis cross product of
`gen_j1_cross.py` (`j1x_*`: constructs introspected from CPython's class-creation steps x the
edge-value catalogue x access paths x observables, plus the call-order and base-shape crosses),
and every Codex r3 witness is a row (`j1s_codex_r3_*`) AND a cell of that product.

The r3 description follows.

Generates `corpus.d/j1_class_body_sweep.json` (run by `tests/differential/run.mjs`, the package
path) from four axes, never from a hand-picked list:

  * constructs  -- every leaf of CPython's `ast.stmt` and `ast.expr`, enumerated at run time by
                   introspection; a leaf without a disposition below is a generator ERROR, so a new
                   node kind cannot be skipped silently;
  * decorators  -- none, staticmethod, classmethod, property, a side-effecting user decorator,
                   stacked user decorators, a user decorator over staticmethod;
  * defaults    -- literal, mutable literal, side-effecting call, walrus, a class name bound
                   earlier, a name the class binds LATER (module fallback), a module-only name,
                   -0.0, a negative NaN, 2**100, an int-subclass instance, a raising default;
  * access      -- instance, class, subclass, super(), getattr, and the class defined in a
                   function / a method / a loop / a conditional;

observing value, type, repr, `is` identity, the sign of zero and NaN (`math.copysign`), the
exception type and message, and the order of side effects (a log list). Every Codex r1 / r2 J1
witness is a row (`j1s_codex_*`).

Modes (CPython 3.14.7 is the oracle; every row is run on it first):
  python3.14 tests/differential/gen_j1_sweep.py                 # write the corpus (+ pins)
  python3.14 tests/differential/gen_j1_sweep.py --inline BIN    # every row through `BIN run`
  python3.14 tests/differential/gen_j1_sweep.py --inline FAULT_BIN --fault NAME [--only RE]
        # a paired control: the rows the fault turns RED (shipped path of the fault build)
  python3.14 tests/differential/gen_j1_sweep.py --compare MAIN HEAD
        # inline path on two binaries: per-row fixed / intended / REGRESSION classification

The package path (`pyths compile` + node) is `run.mjs` over the written corpus.
"""
import ast
import json
import pathlib
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import gen_j1_cross  # noqa: E402  (J1 r4: the four-axis cross product)

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "corpus.d" / "j1_class_body_sweep.json"
MANIFEST = HERE / "corpus.d" / "MANIFEST.json"

# Rows that diverge on main AND head for a reason outside J1, pinned `_xfail` (run.mjs: they must
# still MISMATCH; a fix turns them XPASS, RED, so the pin is dropped deliberately). Each pin names
# its reason; every pinned row is LOUD (a compile refusal / load error) except where stated.
PIN_RULES = [
    (r"^j1s_x_prop_", "LOUD, pre-existing (= main): a @property getter with a defaulted parameter "
     "lowers to a JS getter with a formal parameter (SyntaxError at load); backlog v0.2.11"),
    (r"^j1s_expr_(TemplateStr|Interpolation)_", "LOUD, pre-existing (= main): PEP 750 template "
     "strings are not parsed (v0.2.10 scope)"),
    (r"^j1s_stmt_(If|For|While|With|Try|TryStar|Match|Import|ImportFrom|Delete|Assert|"
     r"Raise)$", "LOUD, pre-existing (= main): a compound / other statement directly in a class body "
     "is a compile refusal (#537 / #592)"),
    (r"^j1s_stmt_TypeAlias$", "LOUD, pre-existing (= main): the PEP 695 `type` statement is not parsed"),
    (r"^j1s_order_class_body_defined_decorator$", "LOUD, pre-existing (= main): a decorator defined in "
     "the class body (a plain function of the namespace) is lowered as a method with a receiver; "
     "backlog v0.2.11"),
    # (J1 r4: `j1s_pre_float_str_negnan` is unpinned -- J2a, merged in 81212f2a, keeps the sign)
    # J1 r4 cross product (gen_j1_cross.py): every pin below is = main (the --compare run in
    # PLAN_J1_r4 section 6 classifies each row), outside the class-creation / call-order model
    # (jsc1: a bound method's `__qualname__` is its function's, so the 19 `j1x_meta_*_bound` rows and the 9 rows of
    # a static / class method read through a subclass MATCH CPython and are unpinned; what is left of that pin:)
    (r"^j1x_meta_default_classm_bound$", "SILENT, pre-existing (= main): a bound classmethod's `__name__` "
     "reads ''; the function's own metadata is right; backlog v0.2.11"),
    (r"^j1x_meta_decorated_default_", "SILENT, pre-existing (= main): a user-decorated method is the "
     "runtime forwarder (`__name__` 'fwd'), even when the decorator returns the function itself; "
     "backlog v0.2.11"),
    (r"^j1x_(meta_def_then_attr_|def_then_attr_(attr|subclass|super|mixin_first|mixin_second)$)",
     "pre-existing (= main): a module function bound as a class "
     "attribute (`m = other`) does not bind `self` through an instance (LOUD TypeError) and its "
     "metadata reads the class slot's; backlog v0.2.11"),
    (r"^j1x_(meta_)?default_classm_(super|mixin_second)$", "LOUD, pre-existing (= main): a "
     "classmethod reached through super() / a second-base mixin calls `this.constructor.m` "
     "(TypeError); backlog v0.2.11"),
    (r"^j1x_(meta_)?cls_construct_mixin_second$", "LOUD, pre-existing (= main): a classmethod of a "
     "second-base mixin called through an instance has no `constructor`; backlog v0.2.11"),
    (r"^j1x_cls_construct_(attr|getattr|bound|unbound|subclass|super|inherited_cls|mixin_first)$",
     "SILENT, pre-existing (= main), not a class-body surface: a float literal evaluated twice is "
     "two objects (CPython: one code constant, `is` True); backlog v0.2.11"),
    # (jsc1 merge: `^j1x_call_(class_ctor|cls_receiver)_(?!direct_)` -- a class reached through a call result / a
    # lambda parameter and called with keywords -- dropped: jsc1 R1's call authority constructs it (`__pyCallKw`),
    # so all 12 rows MATCH CPython (run.mjs XPASS on the merged tree))
    # (`^j1x_callee_rebind_upper_function_param$` -- an UPPERCASE parameter holding a function called with keywords
    # -- dropped: a capitalised function-scope callee is called through the call authority (`__pyCall` /
    # `__pyCallKw`), so the row MATCHES CPython (run.mjs XPASS))
]

PRELUDE = """\
import math
LOG = []
def note(t, v=None):
    LOG.append(t)
    return t if v is None else v
def mk(tag):
    LOG.append('expr:' + tag)
    def deco(f):
        LOG.append('apply:' + tag)
        return f
    return deco
def obs(v):
    r = [type(v).__name__, repr(v)]
    if isinstance(v, float):
        r.append(math.copysign(1.0, v))
    return r
class I(int):
    pass
z = 'module-z'
w = 'module-w'
mod_only = 'module-only'
n = 'module-n'
"""


def ind(text, k):
    pad = " " * k
    return "".join(pad + ln if ln.strip() else ln for ln in text.splitlines(True))


def row(rid, setup, expr):
    return {"id": rid, "_setup": setup.rstrip("\n"), "expr": expr}


# ------------------------------------------------------------------ axis: defaults
DEFAULTS = {
    "lit": "7",
    "mut": "[]",
    "call": "note('default', 5)",
    "walrus": "(q := note('walrus', 3))",
    "earlier": "z",
    "later": "w",
    "modonly": "mod_only",
    "negzero": "-0.0",
    "negnan": "-math.nan",
    "big": "2**100",
    "subcls": "I(5)",
    "raises": "1 // 0",
}

# ------------------------------------------------------------------ axis: decorators
# (decorator lines, signature receiver, is_property, kind)
DECORATORS = {
    "plain": ([], "self, ", False),
    "static": (["@staticmethod"], "", False),
    "classm": (["@classmethod"], "cls, ", False),
    "prop": (["@property"], "self, ", False),
    "user": (["@mk('u')"], "self, ", False),
    "stacked": (["@mk('a')", "@mk('b')"], "self, ", False),
    "user_static": (["@mk('u')", "@staticmethod"], "", False),
}


def class_text(dec, dflt):
    decs, recv, _ = DECORATORS[dec]
    lines = ["class C:", "    z = note('class-z', 'class-z')"]
    lines += ["    " + d for d in decs]
    lines.append(f"    def m({recv}k={DEFAULTS[dflt]}):")
    lines.append("        return k")
    lines.append("    w = note('class-w', 'class-w')")
    return "\n".join(lines) + "\n"


def call_on(obj, dec):
    return f"{obj}.m" if dec == "prop" else f"{obj}.m()"


# ------------------------------------------------------------------ axis: access paths
def access(path, dec, ctext):
    """(setup text that leaves the class bound to `C`, an expression reading the method)."""
    sub = "class D(C):\n    pass\n"
    if path == "inst":
        return ctext, call_on("C()", dec)
    if path == "cls":
        if dec == "prop":
            return ctext, "C.m.fget(C())"
        if dec in ("plain", "user", "stacked"):
            return ctext, "C.m(C())"
        return ctext, "C.m()"
    if path == "sub":
        return ctext + sub, call_on("D()", dec)
    if path == "super":
        sup = "super().m" if dec == "prop" else "super().m()"
        return ctext + f"class E(C):\n    def via(self):\n        return {sup}\n", "E().via()"
    if path == "getattr":
        if dec == "prop":
            return ctext, "getattr(C(), 'm')"
        return ctext, "getattr(C(), 'm')()"
    if path == "in_func":
        return "def make():\n" + ind(ctext, 4) + "    return C\nC = make()\n", call_on("C()", dec)
    if path == "in_method":
        return ("class Holder:\n    def build(self):\n" + ind(ctext, 8)
                + "        return C\nC = Holder().build()\n"), call_on("C()", dec)
    if path == "in_loop":
        return ("made = []\nfor _i in range(2):\n" + ind(ctext, 4)
                + "    made.append(C)\nC = made[-1]\n"), call_on("C()", dec)
    if path == "in_cond":
        return "if len(LOG) >= 0:\n" + ind(ctext, 4), call_on("C()", dec)
    raise KeyError(path)


ACCESS = ["inst", "cls", "sub", "super", "getattr", "in_func", "in_method", "in_loop", "in_cond"]


def cross_rows():
    rows = []
    for dec in DECORATORS:
        for dflt in DEFAULTS:
            for path in ACCESS:
                setup, read = access(path, dec, class_text(dec, dflt))
                if dflt == "raises":
                    # the default raises at class creation: observe the exception and the log
                    body = ("try:\n" + ind(setup, 4) + "    RES = ['made']\n"
                            "except Exception as e:\n    RES = ['exc', type(e).__name__, str(e)]\n")
                else:
                    body = (setup + "def run():\n    try:\n"
                            f"        v1 = {read}\n        v2 = {read}\n"
                            "        return [obs(v1), v1 is v2]\n"
                            "    except Exception as e:\n"
                            "        return ['exc', type(e).__name__, str(e)]\n"
                            "RES = run()\n")
                expr = "[RES, LOG]"
                if dflt == "walrus":
                    expr = "[RES, LOG, getattr(C, 'q', 'absent')]"
                rows.append(row(f"j1s_x_{dec}_{dflt}_{path}", PRELUDE + body, expr))
    return rows


# ------------------------------------------------------------------ axis: constructs (from ast)
# Each ast.stmt leaf: a class-body snippet (with a method default reading what it bound), or the
# reason it is not a class-body statement (checked: CPython must reject it with SyntaxError).
STMT = {
    "Assign": "    a = note('assign', 1)\n    def m(self, k=a):\n        return k\n",
    "AnnAssign": "    a: int = note('ann', 2)\n    def m(self, k=a):\n        return k\n",
    "Expr": "    note('expr-stmt')\n    def m(self, k=len(LOG)):\n        return k\n",
    "FunctionDef": "    def f(self):\n        return 'f'\n    def m(self, k=f):\n        return callable(k)\n",
    "AsyncFunctionDef": ("    async def f(self):\n        return 'f'\n"
                         "    def m(self, k=f):\n        return callable(k)\n"),
    "ClassDef": "    class Inner:\n        v = 3\n    def m(self, k=Inner.v):\n        return k\n",
    "Pass": "    pass\n    def m(self, k=7):\n        return k\n",
    "Global": "    global gx\n    gx = note('global', 5)\n    def m(self, k=gx):\n        return [k, gx]\n",
    # refused in a class body on main and head (#537 / #592): pinned rows
    "If": "    if note('if', True):\n        a = 1\n    def m(self, k=a):\n        return k\n",
    "For": "    for a in [note('for', 1)]:\n        pass\n    def m(self, k=a):\n        return k\n",
    "AsyncFor": None,  # SyntaxError outside an async function
    "While": "    while not LOG:\n        a = note('while', 1)\n    def m(self, k=a):\n        return k\n",
    "With": None,  # see WITH below (needs a context manager)
    "AsyncWith": None,  # SyntaxError outside an async function
    "Try": "    try:\n        a = note('try', 1)\n    except Exception:\n        a = 0\n    def m(self, k=a):\n        return k\n",
    "TryStar": "    try:\n        a = note('trystar', 1)\n    except* Exception:\n        a = 0\n    def m(self, k=a):\n        return k\n",
    "Match": "    match note('match', 1):\n        case 1:\n            a = 1\n    def m(self, k=a):\n        return k\n",
    "Import": "    import math as mm\n    def m(self, k=mm.floor(2.5)):\n        return k\n",
    "ImportFrom": "    from math import floor\n    def m(self, k=floor(2.5)):\n        return k\n",
    "Delete": "    a = 1\n    del a\n    def m(self, k=z):\n        return k\n",
    "AugAssign": "    a = 1\n    a += note('aug', 1)\n    def m(self, k=a):\n        return k\n",
    "Assert": "    assert note('assert', True)\n    def m(self, k=7):\n        return k\n",
    "Raise": "    raise ValueError(note('raise', 'stop'))\n",
    "TypeAlias": "    type A = int\n    def m(self, k=A.__name__):\n        return k\n",
    "Nonlocal": None,  # see NONLOCAL below (needs an enclosing function)
    "Return": None,
    "Break": None,
    "Continue": None,
}
NOT_APPLICABLE = {"AsyncFor", "AsyncWith", "Return", "Break", "Continue"}
WITH = ("class CM:\n    def __enter__(self):\n        return note('enter', 1)\n"
        "    def __exit__(self, *a):\n        return False\n")
NONLOCAL = ("def outer():\n    nx = 0\n    class C:\n        nonlocal nx\n        nx = note('nonlocal', 6)\n"
            "        def m(self, k=nx):\n            return k\n    return [C, nx]\nC, NX = outer()\n")

# Each ast.expr leaf: an expression evaluated at the class scope (as a class attribute value and
# as a method default), reading the earlier class names `z = 'class-z'` / `n = 3` where it can.
EXPR = {
    "Name": "z",
    "Constant": "5",
    "Attribute": "z.upper()",
    "Subscript": "z[0]",
    "Slice": "z[1:3]",
    "BinOp": "z + '!'",
    "UnaryOp": "-n",
    "BoolOp": "n and z",
    "Compare": "n < 5",
    "IfExp": "z if n else 'no'",
    "Call": "len(z)",
    "Starred": "[*z]",
    "List": "[z]",
    "Tuple": "(z, n)",
    "Set": "{n}",
    "Dict": "{'k': z}",
    "ListComp": "[c for c in z]",
    "SetComp": "{len(c) for c in z}",
    "DictComp": "{c: n for c in z}",
    "GeneratorExp": "list(c for c in z)",
    "Lambda": "(lambda: z)()",
    "JoinedStr": "f'{z}'",
    "FormattedValue": "f'{n:03d}'",
    "NamedExpr": "(nz := n + 1)",
    "TemplateStr": "t'{z}'.strings",
    "Interpolation": "t'{n}'.interpolations[0].value",
    "Await": None,
    "Yield": None,
    "YieldFrom": None,
}
EXPR_NOT_APPLICABLE = {"Await", "Yield", "YieldFrom"}
# the class-scope SKIP in nested scopes (CPython: a lambda / comprehension body never sees the
# class namespace): each must read the MODULE binding
SKIP_SCOPE = {
    "lambda_body": "(lambda: z)()",
    "listcomp_body": "[z for _ in range(1)]",
    "genexp_body": "list(z for _ in range(1))",
    "lambda_default_class_scope": "(lambda k=z: k)()",
}


def leaves(base):
    out = []
    for s in base.__subclasses__():
        out += leaves(s) if s.__subclasses__() else [s.__name__]
    return sorted(out)


def construct_rows():
    rows = []
    stmt_leaves = leaves(ast.stmt)
    expr_leaves = leaves(ast.expr)
    missing = [x for x in stmt_leaves if x not in STMT] + [x for x in expr_leaves if x not in EXPR]
    if missing:
        sys.exit(f"gen_j1_sweep: ast leaves without a disposition: {missing}")
    for x in NOT_APPLICABLE:
        snippet = {"AsyncFor": "    async for a in b:\n        pass\n",
                   "AsyncWith": "    async with a:\n        pass\n",
                   "Return": "    return 1\n", "Break": "    break\n",
                   "Continue": "    continue\n"}[x]
        try:
            compile("class C:\n" + snippet, "<na>", "exec")
            sys.exit(f"gen_j1_sweep: {x} in a class body compiled; it needs a row")
        except SyntaxError:
            pass
    for x in EXPR_NOT_APPLICABLE:
        e = {"Await": "await f()", "Yield": "(yield 1)", "YieldFrom": "(yield from [1])"}[x]
        try:
            compile(f"class C:\n    a = {e}\n", "<na>", "exec")
            sys.exit(f"gen_j1_sweep: {x} at class level compiled; it needs a row")
        except SyntaxError:
            pass
    for x in stmt_leaves:
        if x in NOT_APPLICABLE:
            continue
        if x == "With":
            body = WITH + "class C:\n    with CM() as a:\n        pass\n    def m(self, k=a):\n        return k\n"
        elif x == "Nonlocal":
            body = NONLOCAL
        else:
            body = "class C:\n    z = 'class-z'\n" + STMT[x]
        prog = ("try:\n" + ind(body, 4) + "    RES = C().m()\nexcept Exception as e:\n"
                "    RES = ['exc', type(e).__name__, str(e)]\n")
        expr = "[RES, LOG, NX]" if x == "Nonlocal" else "[RES, LOG]"
        rows.append(row(f"j1s_stmt_{x}", PRELUDE + prog, expr))
    for x in expr_leaves:
        if x in EXPR_NOT_APPLICABLE:
            continue
        e = EXPR[x]
        attr = f"class C:\n    z = 'class-z'\n    n = 3\n    a = {e}\n    def m(self):\n        return self.a\n"
        dflt = f"class C:\n    z = 'class-z'\n    n = 3\n    def m(self, k={e}):\n        return k\n"
        for where, body in (("attr", attr), ("default", dflt)):
            prog = ("try:\n" + ind(body, 4) + "    RES = obs(C().m())\nexcept Exception as e:\n"
                    "    RES = ['exc', type(e).__name__, str(e)]\n")
            extra = ", getattr(C, 'nz', 'absent')" if x == "NamedExpr" else ""
            rows.append(row(f"j1s_expr_{x}_{where}", PRELUDE + prog, f"[RES, LOG{extra}]"))
    for k, e in SKIP_SCOPE.items():
        for where in ("attr", "default"):
            body = (f"class C:\n    z = 'class-z'\n    a = {e}\n    def m(self):\n        return self.a\n"
                    if where == "attr" else
                    f"class C:\n    z = 'class-z'\n    def m(self, k={e}):\n        return k\n")
            rows.append(row(f"j1s_scope_{k}_{where}", PRELUDE + body, "C().m()"))
    return rows


# ------------------------------------------------------------------ ordering / duplicates / walrus
ORDER = [
    ("dec_expr_before_default",
     "class C:\n    @mk('d')\n    def m(self, k=note('default', 1)):\n        return k\n", "LOG"),
    ("stacked_order",
     "class C:\n    @mk('top')\n    @mk('bottom')\n    def m(self, k=note('default', 1)):\n        return k\n",
     "LOG"),
    ("apply_before_next_default",
     "class C:\n    @mk('d')\n    def a(self):\n        pass\n    def b(self, k=len(LOG)):\n        return k\n",
     "[C().b(), LOG]"),
    ("class_dec_expr_before_body",
     "@mk('cls')\nclass C:\n    x = note('body', 1)\n", "LOG"),
    ("nested_class_dec_order",
     "class O:\n    @mk('inner')\n    class Inner:\n        x = note('inner-body', 1)\n    y = note('after', 2)\n",
     "LOG"),
    ("nested_class_base_reads_ns",
     "class O:\n    class B:\n        v = 1\n    class Inner(B):\n        pass\n", "O.Inner.v"),
    ("dup_static_slot_timing",
     "def f():\n    return 1\nclass C:\n    @staticmethod\n    def f():\n        return 'first'\n"
     "    def g(self, k=f()):\n        return k\n    @staticmethod\n    def f():\n        return 'second'\n",
     "[C().g(), C.f(), C().f()]"),
    ("dup_plain_slot_timing",
     "class C:\n    def f(self):\n        return 'first'\n    a = f\n    def f(self):\n        return 'second'\n",
     "[C().f(), C().a()]"),
    ("dup_static_then_plain",
     "class C:\n    @staticmethod\n    def f():\n        return 'static'\n    def f(self):\n        return 'plain'\n",
     "C().f()"),
    ("dup_plain_then_classmethod",
     "class C:\n    def f(self):\n        return 'plain'\n    @classmethod\n    def f(cls):\n        return cls.__name__\n",
     "[C.f(), C().f()]"),
    ("dup_decorated_each",
     "class C:\n    @mk('one')\n    def f(self):\n        return 1\n    @mk('two')\n    def f(self):\n        return 2\n",
     "[C().f(), LOG]"),
    ("dup_docstring_last_def",
     "class C:\n    def f(self):\n        'first doc'\n        return 1\n    def f(self):\n        'second doc'\n"
     "        return 2\n    @staticmethod\n    def s():\n        'static doc'\n        return 0\n",
     "[C.f.__doc__, C.s.__doc__, C().f()]"),
    ("base_call_once_after_decorators",
     "class B:\n    pass\n@mk('dec')\nclass C(note('base', B)):\n    x = note('body', 1)\n", "[LOG, C.x]"),
    ("multi_base_call_order",
     "class A:\n    pass\nclass B:\n    pass\nclass C(A, note('base2', B)):\n    x = note('body', 1)\n",
     "[LOG, C.__mro__[1].__name__, C.__mro__[2].__name__]"),
    ("class_body_defined_decorator",
     "class C:\n    def deco(f):\n        LOG.append('deco')\n        return f\n    @deco\n    def m(self):\n"
     "        return 'm'\n", "[C().m(), LOG]"),
    ("walrus_default_binds_class",
     "a = 0\nclass C:\n    def f(self, k=(a := 7)):\n        return k\n", "[a, C.a, C().f()]"),
    ("walrus_attr_binds_class",
     "a = 0\nclass C:\n    x = (a := 5) + 1\n    y = a\n", "[a, C.a, C.x, C.y]"),
    ("walrus_read_later_default",
     "class C:\n    x = (b := 4)\n    def f(self, k=b):\n        return k\n", "[C().f(), C.b]"),
    ("walrus_in_lambda_body_is_local",
     "a = 0\nclass C:\n    g = lambda: [(a := 9), a][1]\n", "[C.g(), a, hasattr(C, 'a')]"),
    ("ctor_star_kwargs_order",
     "a = []\ndef g():\n    a.append(7)\n    return {}\nclass K:\n    def __init__(self, *args, **kw):\n"
     "        self.args = list(args)\n", "K(*a, **g()).args"),
]

# ------------------------------------------------------------------ every Codex J1 witness
CODEX = [
    # round 1
    ("r1_b1_lambda_default_skips_class",
     "z=100\nclass C:\n z=10\n def f(self,k=lambda:z): return k()\n", "C().f()"),
    ("r1_b2_default_before_own_name",
     "m=7\nclass C:\n def m(self,x=m): return x\n", "C().m()==7"),
    ("r1_b3_staticmethod_in_default",
     "class C:\n @staticmethod\n def helper(): return 7\n def f(self,k=helper()): return k\n", "'ok'"),
    ("r1_b4_match_capture_then_construct",
     "class C:\n @classmethod\n def make(cls,v):\n  match v:\n   case [0,cls]: pass\n  return cls()\n",
     "isinstance(C.make([]),C)"),
    ("r1_sf1_kwonly_bytes_identity",
     "def f(*,k=b'x'): return k\n", "f() is f()"),
    ("r1_sf2_nested_class_default",
     "class Outer:\n class Inner: pass\n def m(self,k=Inner): return k\n", "Outer().m() is Outer.Inner"),
    # round 2
    ("r2_b1_decorator_before_later_default",
     "log=[]\ndef deco(f): log.append(1); return f\nclass C:\n @deco\n def a(self): pass\n"
     " def b(self,k=len(log)): return k\n", "C().b()"),
    ("r2_b2_static_slot_at_position",
     "def f(): return 1\nclass C:\n @staticmethod\n def f(): return 1\n def g(self,k=f()): return k\n"
     " @staticmethod\n def f(): return 2\n", "C().g()"),
    ("r2_b3_walrus_default_binds_class",
     "a=0\nclass C:\n def f(self,k=(a:=7)): return k\n", "a"),
    ("r2_b4_nonlocal_receiver_constructs",
     "class C:\n @classmethod\n def make(cls):\n  def inner():\n   nonlocal cls\n   return cls()\n"
     "  return inner()\n", "isinstance(C.make(),C)"),
    ("r2_b5_class_value_call_order",
     "a=[]\ndef g(): a.append(7); return {}\ndef f(*args,**kw): return list(args)\nclass C:\n f=f\n"
     " x=f(*a,**g())\n", "C.x"),
    ("r2_b6_static_negzero_getattr",
     "import math\nclass C:\n @staticmethod\n def f(x=-0.0): return x\n",
     "math.copysign(1.0,getattr(C,'f')())"),
    # receiver siblings of r2 B4 / B5
    ("r2_b4_nonlocal_rebind_dispatches",
     "class C:\n @classmethod\n def make(cls):\n  def inner():\n   nonlocal cls\n   cls = list\n"
     "  inner()\n  return cls()\n", "C.make()"),
    ("r2_b4_nonlocal_read_kwargs",
     "class C:\n def __init__(self, v=0):\n  self.v = v\n @classmethod\n def make(cls):\n"
     "  def inner():\n   nonlocal cls\n   return cls(v=3)\n  return inner()\n", "C.make().v"),
    # round 3 (each also a cell of gen_j1_cross.CODEX_R3_CELLS)
    ("r3_b1_dup_eq_unhashable",
     "class A:\n def __hash__(self): return 77\nclass C(A):\n def __eq__(self,o): return False\n"
     " def __eq__(self,o): return True\ndef h():\n try: return hash(C())\n except TypeError as e: return str(e)\n",
     "h()"),
    ("r3_b1_dup_mixin_owner",
     "class A:\n def f(self): return 'A'\nclass B(A):\n def f(self): return 'x'\n def f(self): return 'B'\n"
     "class C(A):\n def f(self): return 'C'\nclass D(B,C): pass\n", "D().f()"),
    ("r3_b2_dup_name",
     "class C:\n def f(self): return 1\n def f(self): return 2\n",
     "[C().f.__name__, C.f.__name__, C.f.__qualname__, [n for n in dir(C) if n.startswith('$')]]"),
    ("r3_b3_walrus_own_method",
     "f=0\nclass C:\n def f(self,k=(f:=7)): return k\n", "[C().f(), f]"),
    ("r3_b4_base_source_order",
     "log=[]\ndef at(t,v): log.append(t); return v\nclass A: pass\nclass B: pass\nbases=[A]\n"
     "class C(bases[at('first',0)],at('second',B)): pass\n", "log"),
    ("r3_b5_star_operand_before_kw",
     "log=[]\ndef star(): log.append('star'); return []\ndef kw(): log.append('kw'); return {}\n"
     "class K: pass\nK(*star(),**kw())\n", "log"),
    ("r3_b5_ctor_callee_first",
     "class A: pass\nclass B: pass\ndef run(K): return type(K(*[],**((K:=B) and {}))).__name__\n",
     "run(A)"),
    ("r3_b6_floatsub_static_getattr",
     "import math\nclass F(float): pass\nclass C:\n @staticmethod\n def f(x=F(-0.0)): return x\n",
     "[type(getattr(C,'f')()).__name__, math.copysign(1.0, getattr(C,'f')())]"),
    ("r2_b5_receiver_star_kwargs_order",
     "a=[]\ndef g(): a.append(7); return {}\nclass C:\n def __init__(self, *args, **kw):\n"
     "  self.args = list(args)\n @classmethod\n def make(cls):\n  cls = cls\n  return cls(*a, **g())\n",
     "C.make().args"),
]


def all_rows():
    rows = cross_rows() + construct_rows() + gen_j1_cross.all_cross_rows(row)
    for rid, body, expr in ORDER:
        rows.append(row(f"j1s_order_{rid}", PRELUDE + body, expr))
    for rid, body, expr in CODEX:
        rows.append(row(f"j1s_codex_{rid}", body, expr))
    # the NaN-sign observable at module level: the class path uses -math.nan (sign kept by pyths);
    # float('-nan') loses the sign before any class is involved (pinned, backlog)
    rows.append(row("j1s_pre_float_str_negnan", "import math",
                    "[math.copysign(1.0, float('-nan')), math.copysign(1.0, -math.nan)]"))
    return rows


def pin_reason(rid):
    import re
    for pat, why in PIN_RULES:
        if re.search(pat, rid):
            return why
    return None


# ------------------------------------------------------------------ running
def program(r):
    return r["_setup"] + "\n" + f"print(repr({r['expr']}))\n"


def run_py(r):
    p = subprocess.run([sys.executable, "-c", program(r)], capture_output=True, text=True,
                       timeout=60)
    return p.returncode, p.stdout.rstrip("\n"), p.stderr.strip().splitlines()[-1:] or [""]


FAULT = []  # `--fault NAME`: run the fault build's shipped path under one test fault


def run_pyths(binary, r, tmp):
    f = pathlib.Path(tmp) / f"{r['id']}.py"
    f.write_text(program(r), encoding="utf-8")
    try:
        p = subprocess.run([binary, *FAULT, "run", str(f)], capture_output=True, text=True, timeout=120,
                           env={**__import__("os").environ, "PYTHS_NO_CACHE": "1"})
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    err = [ln for ln in p.stderr.splitlines() if "Error" in ln or "error" in ln][:1]
    return p.returncode, p.stdout.rstrip("\n"), (err[0] if err else "")


def outcome(binary, r, oracle, tmp):
    rc, out, err = run_pyths(binary, r, tmp)
    if rc != 0:
        return "loud", err
    return ("match", out) if out == oracle else ("silent", out)


def main(argv):
    rows = all_rows()
    if "--fault" in argv:
        FAULT[:] = ["--test-fault", argv[argv.index("--fault") + 1]]
    if "--only" in argv:
        import re
        pat = re.compile(argv[argv.index("--only") + 1])
        rows = [r for r in rows if pat.search(r["id"])]
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)), "duplicate row ids"
    with ThreadPoolExecutor(8) as ex:
        oracle = dict(zip(ids, ex.map(run_py, rows)))
    bad = [i for i, (rc, _, _) in oracle.items() if rc != 0]
    if bad:
        sys.exit(f"gen_j1_sweep: CPython cannot run {len(bad)} rows: {bad[:5]} {oracle[bad[0]][2]}")
    expect = {i: o[1] for i, o in oracle.items()}
    if not argv:
        out = []
        for r in rows:
            r = dict(r)
            why = pin_reason(r["id"])
            if why:
                r["_xfail"] = why
            out.append(r)
        OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        man = json.loads(MANIFEST.read_text(encoding="utf-8"))
        man["corpora"][OUT.name] = {"rows": len(out), "skips": [],
                                    "xfails": [r["id"] for r in out if "_xfail" in r]}
        MANIFEST.write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8")
        print(f"gen_j1_sweep: {len(out)} rows ({sum('_xfail' in r for r in out)} pinned) -> {OUT}")
        return
    with tempfile.TemporaryDirectory() as tmp:
        if argv[0] == "--inline":
            bins = {"bin": argv[1]}
        elif argv[0] == "--compare":
            bins = {"main": argv[1], "head": argv[2]}
        else:
            sys.exit(__doc__)
        res = {}
        for label, b in bins.items():
            d = pathlib.Path(tmp) / label
            d.mkdir()
            with ThreadPoolExecutor(4) as ex:
                res[label] = dict(zip(ids, ex.map(lambda r: outcome(b, r, expect[r["id"]], d), rows)))
        report = {}
        for i in ids:
            per = {k: v[i] for k, v in res.items()}
            report[i] = {"cpython": expect[i], **{k: list(v) for k, v in per.items()}}
        if argv[0] == "--inline":
            counts = {}
            for i in ids:
                counts[res["bin"][i][0]] = counts.get(res["bin"][i][0], 0) + 1
            print(f"gen_j1_sweep --inline: {len(ids)} rows: {counts}")
            for i in ids:
                if res["bin"][i][0] != "match":
                    print(f"  {res['bin'][i][0]:6} {i}: {res['bin'][i][1][:160]!r}  (cpython {expect[i][:100]!r})")
        else:
            cls = {}
            for i in ids:
                m, h = res["main"][i][0], res["head"][i][0]
                if m == h == "match":
                    c = "same-match"
                elif h == "match":
                    c = "fixed"
                elif m == "match":
                    c = "REGRESSION"
                elif m == h and res["main"][i][1] == res["head"][i][1]:
                    c = f"same-{h}"
                else:
                    c = f"changed-{m}->{h}"
                cls.setdefault(c, []).append(i)
                report[i]["class"] = c
            print(f"gen_j1_sweep --compare: {len(ids)} rows")
            for c, v in sorted(cls.items()):
                print(f"  {c}: {len(v)}")
            for c, v in sorted(cls.items()):
                if c not in ("same-match", "fixed"):
                    for i in v:
                        print(f"  [{c}] {i}: main={res['main'][i][1][:90]!r} head={res['head'][i][1][:90]!r}"
                              f" cpython={expect[i][:90]!r}")
        if "--json" in argv:
            pathlib.Path(argv[argv.index("--json") + 1]).write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
