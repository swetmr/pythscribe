"""J1 r4 four-axis cross product (Codex r3 BLOCKER 6): constructs x catalogue x paths x observables.

Imported by `gen_j1_sweep.py` (which writes, runs and compares every row); not run on its own.

Axes (PLAN_J1_r4 section 4):
  * constructs -- the class-creation steps, enumerated from CPython: `CLASS_STEPS` is checked
    against `ast.ClassDef._fields` and `ast.FunctionDef._fields` (a new field of either is a
    generator ERROR), and against what `type.__new__` does with the finished namespace (hash/eq,
    MRO ownership, `__set_name__`, `__init_subclass__`): every step has at least one construct;
  * the edge-value catalogue (`cloud_rules.md`), as source literals (`VALUES`);
  * access paths (`PATHS`): attribute read, getattr, bound, unbound, subclass instance, super(),
    inherited through the class object, mixin MRO (both base orders);
  * observables, all printed per cell: value repr, type, the sign of zero / NaN (`copysign`),
    `==` and `hash` of two reads, `is` identity of two reads, the method's `__name__` /
    `__qualname__`, the exception type AND message, the evaluation-order log.

One row = one (construct, path); its program creates the class ONCE PER VALUE (the value written
as a literal at the construct's position -- unrolled, so every cell is its own class creation)
and prints the list of per-value cells, so a row's output names the failing cell. The call-order
constructs (`CALLS`) and base-shape constructs (`BASES`) cross their own operand/callee axes.
"""
import ast

# ------------------------------------------------------------------ catalogue (cloud_rules.md)
VALUES = [
    ("zero", "0"), ("negzero", "-0.0"), ("poszero", "0.0"), ("one", "1"), ("negone", "-1"),
    ("p53", "2**53"), ("p53p1", "2**53+1"), ("i64max", "2**63-1"), ("i64min", "-2**63"),
    ("big", "10**30"), ("half", "0.5"), ("neghalf", "-0.5"), ("huge", "1e300"),
    ("denorm", "5e-324"), ("inf", "math.inf"), ("neginf", "-math.inf"), ("nan", "math.nan"),
    ("negnan", "-math.nan"), ("true", "True"), ("false", "False"), ("intsub", "I(5)"),
    ("floatsub_negzero", "F(-0.0)"), ("floatsub_nan", "F(-math.nan)"), ("strsub", "S('s')"),
    ("listsub", "L([1])"), ("dictsub", "Dd(a=1)"), ("index_obj", "Ix()"), ("eq_obj", "Eq()"),
    ("unhashable_obj", "NoHash()"), ("empty_str", "''"), ("str_a", "'a'"),
    ("nonbmp", "'\\U0001F600'"), ("nul", "'\\x00'"), ("combining", "'e\\u0301'"),
    ("bytes_empty", "b''"), ("none", "None"), ("empty_list", "[]"), ("one_list", "[1]"),
    ("empty_dict", "{}"), ("empty_tuple", "()"), ("one_tuple", "(1,)"),
]

PRELUDE = """\
import math
LOG = []
def note(t, v=None):
    LOG.append(t)
    return t if v is None else v
class I(int):
    pass
class F(float):
    pass
class S(str):
    pass
class L(list):
    pass
class Dd(dict):
    pass
class Ix:
    def __index__(self):
        return 3
    def __repr__(self):
        return 'Ix()'
class Eq:
    def __eq__(self, o):
        return isinstance(o, Eq)
    def __hash__(self):
        return 11
    def __repr__(self):
        return 'Eq()'
class NoHash:
    __hash__ = None
    def __repr__(self):
        return 'NoHash()'
def meta(f):
    try:
        return [f.__name__, f.__qualname__]
    except Exception as e:
        return ['meta-exc', type(e).__name__, str(e)]
def obs(v1, v2):
    r = [type(v1).__name__, repr(v1)]
    if isinstance(v1, float):
        r.append(math.copysign(1.0, v1))
    try:
        r.append(v1 == v2)
    except Exception as e:
        r.append(['eq-exc', type(e).__name__])
    try:
        r.append(hash(v1) == hash(v2))
    except Exception as e:
        r.append(['hash-exc', type(e).__name__, str(e)])
    r.append(v1 is v2)
    return r
def metacell(make, read):
    try:
        C = make()
        return meta(read(C)[1])
    except Exception as e:
        return ['exc', type(e).__name__, str(e)]
def cell(make, read):
    del LOG[:]
    try:
        C = make()
        v1, meth = read(C)
        v2, _ = read(C)
        return [obs(v1, v2), list(LOG)]
    except Exception as e:
        return ['exc', type(e).__name__, str(e), list(LOG)]
"""

# ------------------------------------------------------------------ constructs
# Each construct: (class-creation step(s) it exercises, the `make()` body that builds and returns
# the class with the value literal at `{V}`, the method kind the paths read: 'plain' | 'static' |
# 'classm' | 'attr').  The method `m` returns the value.
CONSTRUCTS = {
    "default_plain": ("defaults", "class C:\n    def m(self, k={V}):\n        return k\n", "plain"),
    "default_kwonly": ("defaults",
                       "class C:\n    def m(self, *, k={V}):\n        return k\n", "plain"),
    "default_static": ("staticmethod",
                       "class C:\n    @staticmethod\n    def m(k={V}):\n        return k\n", "static"),
    "default_classm": ("classmethod",
                       "class C:\n    @classmethod\n    def m(cls, k={V}):\n        return k\n",
                       "classm"),
    "property_attr": ("property",
                      "class C:\n    a = {V}\n    @property\n    def p(self):\n        return self.a\n"
                      "    def m(self):\n        return self.p\n", "plain"),
    "decorated_default": ("decorators",
                          "def deco(f):\n    note('apply')\n    return f\n"
                          "class C:\n    @note('dec-expr', deco)\n"
                          "    def m(self, k=note('default', {V})):\n        return k\n", "plain"),
    "walrus_default": ("walrus",
                       "class C:\n    def m(self, k=(q := {V})):\n        return [k, C.q][0]\n",
                       "plain"),
    "walrus_default_own_name": ("walrus+def binding",
                                "class C:\n    def m(self, k=(m := {V})):\n        return k\n",
                                "plain"),
    "walrus_body": ("walrus",
                    "class C:\n    x = (q := {V})\n    def m(self, k=q):\n        return k\n", "plain"),
    "dup_def": ("duplicate defs",
                "class C:\n    def m(self):\n        return 'first'\n"
                "    def m(self, k={V}):\n        return k\n", "plain"),
    "dup_static_then_plain": ("duplicate defs",
                              "class C:\n    @staticmethod\n    def m():\n        return 'static'\n"
                              "    def m(self, k={V}):\n        return k\n", "plain"),
    "dup_plain_then_static": ("duplicate defs",
                              "class C:\n    def m(self):\n        return 'plain'\n"
                              "    @staticmethod\n    def m(k={V}):\n        return k\n", "static"),
    "attr_then_def": ("def binding",
                      "class C:\n    m = 'attr'\n    def m(self, k={V}):\n        return k\n", "plain"),
    "def_then_attr": ("namespace rebinding",
                      "def other(self, k={V}):\n    return k\n"
                      "class C:\n    def m(self):\n        return 'def'\n    m = other\n", "plain"),
    "class_attr": ("body statement",
                   "class C:\n    a = {V}\n    def m(self):\n        return self.a\n", "plain"),
    "docstring": ("docstrings",
                  "class C:\n    'doc'\n    def m(self, k={V}):\n        'mdoc'\n        return k\n",
                  "plain"),
    "nested_scope_lambda": ("nested scopes",
                            "class C:\n    k = 'class-k'\n"
                            "    def m(self, k=(lambda: {V})()):\n        return k\n", "plain"),
    "nested_class_attr": ("nested class",
                          "class C:\n    class Inner:\n        v = {V}\n"
                          "    def m(self, k=Inner.v):\n        return k\n", "plain"),
    "global_in_body": ("global",
                       "class C:\n    global G\n    G = {V}\n    def m(self, k=G):\n        return k\n",
                       "plain"),
    "cls_construct": ("cls()",
                      "class C:\n    def __init__(self, v=None):\n        self.v = v\n"
                      "    @classmethod\n    def make(cls):\n        return cls({V})\n"
                      "    def m(self):\n        return type(self).make().v\n", "plain"),
    "eq_dup_hash": ("hash/eq finalization",
                    "class A:\n    def __hash__(self):\n        return 77\n"
                    "class C(A):\n    def __eq__(self, o):\n        return False\n"
                    "    def __eq__(self, o):\n        return True\n"
                    "    def m(self, k={V}):\n        try:\n            return [k, hash(self)]\n"
                    "        except TypeError as e:\n            return [k, str(e)]\n", "plain"),
    "mro_dup_owner": ("MRO ownership",
                      "class A:\n    def f(self):\n        return 'A'\n"
                      "class B(A):\n    def f(self):\n        return 'x'\n    def f(self):\n"
                      "        return 'B'\n"
                      "class Cc(A):\n    def f(self):\n        return 'C'\n"
                      "class C(B, Cc):\n    def m(self, k={V}):\n        return [k, self.f()]\n",
                      "plain"),
}

# the CPython class-creation steps a construct must cover (introspected below)
CLASS_STEPS = {
    # ast.ClassDef fields
    "name": "cls_construct", "bases": "BASES", "keywords": "BASES", "body": "class_attr",
    "decorator_list": "decorated_default", "type_params": None,  # PEP 695: not parsed (pinned)
    # ast.FunctionDef fields
    "args": "default_plain", "returns": None, "type_comment": None,
    # type.__new__ on the finished namespace
    "__hash__/__eq__": "eq_dup_hash", "mro": "mro_dup_owner",
    "__set_name__": "BOUNDARY", "__init_subclass__": "BOUNDARY",
}
STEP_REASONS = {
    "type_params": "PEP 695 generics are not parsed in v0.2.10 (pinned in the r3 sweep)",
    "returns": "an annotation, never evaluated at class creation under PEP 649 (3.14)",
    "type_comment": "never evaluated",
}


def check_steps():
    fields = set(ast.ClassDef._fields) | set(ast.FunctionDef._fields)
    known = set(CLASS_STEPS)
    missing = [f for f in fields if f not in known]
    if missing:
        raise SystemExit(f"gen_j1_cross: class-creation fields without a construct: {missing}")
    for step, c in CLASS_STEPS.items():
        if c is None and step not in STEP_REASONS:
            raise SystemExit(f"gen_j1_cross: step {step} has neither a construct nor a reason")
        if c not in (None, "BASES", "BOUNDARY") and c not in CONSTRUCTS:
            raise SystemExit(f"gen_j1_cross: step {step} names an unknown construct {c}")


# ------------------------------------------------------------------ access paths
# (path, kinds it applies to) -> a `read(C)` body returning (value, method object)
PATHS = {
    "attr": "    o = C()\n    return o.m(), C.m\n",
    "getattr": "    return getattr(C(), 'm')(), getattr(C, 'm')\n",
    "bound": "    b = C().m\n    return b(), b\n",
    "unbound": {"plain": "    return C.m(C()), C.m\n", "static": "    return C.m(), C.m\n",
                "classm": "    return C.m(), C.m\n"},
    "subclass": "    class D(C):\n        pass\n    return D().m(), D.m\n",
    "super": {"plain": "    class E(C):\n        def m(self):\n            return super().m()\n"
                       "    return E().m(), C.m\n",
              "static": "    class E(C):\n        @staticmethod\n        def m():\n"
                        "            return super(E, E).m()\n    return E.m(), C.m\n",
              "classm": "    class E(C):\n        @classmethod\n        def m(cls):\n"
                        "            return super().m()\n    return E.m(), C.m\n"},
    "inherited_cls": {"plain": "    class D(C):\n        pass\n    return D.m(D()), D.m\n",
                      "static": "    class D(C):\n        pass\n    return D.m(), D.m\n",
                      "classm": "    class D(C):\n        pass\n    return D.m(), D.m\n"},
    "mixin_first": "    class X:\n        def m(self):\n            return 'X'\n"
                   "    class M(C, X):\n        pass\n    return M().m(), M.m\n",
    "mixin_second": "    class X:\n        def other(self):\n            return 'X'\n"
                    "    class M(X, C):\n        pass\n    return M().m(), M.m\n",
}


def path_body(path, kind):
    p = PATHS[path]
    if isinstance(p, dict):
        return p[kind]
    return p


def ind(text, k):
    pad = " " * k
    return "".join(pad + ln if ln.strip() else ln for ln in text.splitlines(True))


def construct_rows(row):
    check_steps()
    rows = []
    for cname, (_step, tmpl, kind) in CONSTRUCTS.items():
        for path in PATHS:
            body = PRELUDE
            body += "def read(C):\n" + path_body(path, kind)
            cells = []
            for vname, vsrc in VALUES:
                fn = f"make_{vname}"
                body += f"def {fn}():\n" + ind(tmpl.replace("{V}", vsrc), 4) + "    return C\n"
                cells.append(f"[{vname!r}, cell({fn}, read)]")
            body += "RES = [\n" + "".join(f"    {c},\n" for c in cells) + "]\n"
            rows.append(row(f"j1x_{cname}_{path}", body, "RES"))
            # the method-object observables (`__name__` / `__qualname__`), one value: they do not
            # depend on the value, and a gap there must not mask the value cells above
            mbody = (PRELUDE + "def read(C):\n" + path_body(path, kind) + "def make():\n"
                     + ind(tmpl.replace("{V}", "1"), 4) + "    return C\n")
            rows.append(row(f"j1x_meta_{cname}_{path}", mbody, "metacell(make, read)"))
    return rows


# ------------------------------------------------------------------ (b) call evaluation order
# callee kinds x call shapes x catalogue values. Each operand logs; the value travels through the
# call and comes back.
CALLEES = {
    "function": "def target(*a, **k):\n    return [list(a), sorted(k.items())]\ncallee = target\n",
    "class_ctor": "class Target:\n    def __init__(self, *a, **k):\n"
                  "        self.r = [list(a), sorted(k.items())]\ncallee = Target\n",
    "class_ctor_direct": "class Target:\n    def __init__(self, *a, **k):\n"
                         "        self.r = [list(a), sorted(k.items())]\n",
    "bound_method": "class T:\n    def go(self, *a, **k):\n        return [list(a), sorted(k.items())]\n"
                    "callee = T().go\n",
    "callable_obj": "class T:\n    def __call__(self, *a, **k):\n"
                    "        return [list(a), sorted(k.items())]\ncallee = T()\n",
    "cls_receiver": "class Target:\n    def __init__(self, *a, **k):\n"
                    "        self.r = [list(a), sorted(k.items())]\n"
                    "    @classmethod\n    def make(cls, f):\n        return f(cls)\n"
                    "callee = None\n",
    "class_body_value": "def target(*a, **k):\n    return [list(a), sorted(k.items())]\n"
                        "callee = target\n",
}
SHAPES = {
    "star_dstar": "*s({V}), **kw()",
    "star_kw": "*s({V}), x=kw()",
    "pos_star_dstar": "note('p', 1), *s({V}), **kw()",
    "star_star_dstar": "*s({V}), *s2(), **kw()",
    "kw_dstar": "a=note('a', {V}), **kw()",
    "star_dstar_kw": "*s({V}), **kw(), y=note('y', 2)",
}
CALL_PRELUDE = """\
class It:
    def __init__(self, v):
        self.v = v
    def __iter__(self):
        LOG.append('iter')
        return iter([self.v])
def s(v):
    LOG.append('star')
    return It(v)
def s2():
    LOG.append('star2')
    return It('s2')
def kw():
    LOG.append('kw')
    return {'z': 1}
"""


def call_text(callee, shape, vsrc):
    args = SHAPES[shape].replace("{V}", vsrc)
    unwrap = ".r" if callee in ("class_ctor", "class_ctor_direct", "cls_receiver") else ""
    if callee == "class_ctor_direct":
        # THE constructor rewrite (`new Target(...__pyKwArgs(Target, ..))`): the callee is a name
        return f"    return Target({args}){unwrap}\n"
    if callee == "cls_receiver":
        return (f"    out = Target.make(lambda cls: note('callee', cls)({args}))\n"
                f"    return out{unwrap}\n")
    if callee == "class_body_value":
        return (f"    class H:\n        f = callee\n        r = note('callee', f)({args})\n"
                f"    return H.r\n")
    return f"    return note('callee', callee)({args}){unwrap}\n"


def call_rows(row):
    rows = []
    for callee, ctext in CALLEES.items():
        for shape in SHAPES:
            body = PRELUDE + CALL_PRELUDE + ctext
            cells = []
            for vname, vsrc in VALUES:
                fn = f"go_{vname}"
                body += f"def {fn}():\n" + call_text(callee, shape, vsrc)
                cells.append(f"[{vname!r}, callcell({fn})]")
            body += ("def callcell(f):\n    del LOG[:]\n    try:\n        r = f()\n"
                     "        return [repr(r), list(LOG)]\n    except Exception as e:\n"
                     "        return ['exc', type(e).__name__, str(e), list(LOG)]\n")
            body += "RES = [\n" + "".join(f"    {c},\n" for c in cells) + "]\n"
            rows.append(row(f"j1x_call_{callee}_{shape}", body, "RES"))
    # the callee-rebinding operand (Codex r3 B5 second witness), every callee route
    for callee in ("ctor_param", "function_param", "module_cell"):
        body = PRELUDE + "class A:\n    pass\nclass B:\n    pass\n"
        if callee == "ctor_param":
            body += ("def run(K):\n    return type(K(*[], **((K := B) and {}))).__name__\n"
                     "RES = [run(A)]\n")
        elif callee == "function_param":
            body += ("def fa(*a, **k):\n    return 'fa'\ndef fb(*a, **k):\n    return 'fb'\n"
                     "def run(k):\n    return k(*[], **((k := fb) and {}))\nRES = [run(fa)]\n")
        else:
            body += ("def fa(*a, **k):\n    return 'fa'\ndef fb(*a, **k):\n    return 'fb'\n"
                     "kk = fa\ndef rebind():\n    global kk\n    kk = fb\n    return {}\n"
                     "RES = [kk(*[], **rebind()), kk(*[], x=rebind())]\n")
        rows.append(row(f"j1x_callee_rebind_{callee}", body, "RES"))
    # an UPPERCASE function-valued parameter called with keywords (pinned: pre-existing, = main)
    rows.append(row("j1x_callee_rebind_upper_function_param",
                    PRELUDE + "def fa(*a, **k):\n    return 'fa'\ndef fb(*a, **k):\n    return 'fb'\n"
                    "def run(K):\n    return K(*[], **((K := fb) and {}))\n", "run(fa)"))
    return rows


# builtin callees of the lone-`*` + keyword shape (each has its own lowering: the marker must
# never reach one unexpanded, and the operand order is CPython's)
BUILTIN_CALLS = {
    "print": "print(*s2v([1, 2]), sep=kv('-'))",
    "print_pos_star": "print(note('p', 0), *s2v([1]), end=kv('!\\n'))",
    "max": "max(*s2v([[3, 1, 2]]), key=kv(lambda x: -x))",
    "min": "min(*s2v([3, 1, 2]), key=kv(abs))",
    "sorted": "sorted(*s2v([[3, 1, 2]]), reverse=kv(True))",
    "dict": "dict(*s2v([[('a', 1)]]), b=kv(2))",
    "dict_dstar": "dict(*s2v([[('a', 1)]]), **kv({'b': 2}))",
    "str_format": "'{}-{x}'.format(*s2v([1]), x=kv(2))",
    "str_format_dstar": "'{}-{x}'.format(*s2v([1]), **kv({'x': 3}))",
    "int_to_bytes": "(5).to_bytes(*s2v([2]), byteorder=kv('big'))",
    "int_from_bytes": "int.from_bytes(*s2v([b'\\x00\\x05']), byteorder=kv('big'))",
    "enumerate": "list(enumerate(*s2v([['a']]), start=kv(3)))",
    "zip": "list(zip(*s2v([[1], [2]]), strict=kv(True)))",
    "int_base": "int(*s2v(['11']), base=kv(2))",
    "str_split": "'a b c'.split(*s2v([' ']), maxsplit=kv(1))",
    "sum": "sum(*s2v([[1, 2]]), start=kv(10))",
    "lambda": "(lambda *a, **kw: (a, sorted(kw.items())))(*s2v([1]), z=kv(2))",
    "partial": "functools.partial(lambda a, b: a - b, *s2v([5]), b=kv(1))()",
}
BUILTIN_PRELUDE = """\
import functools
def s2v(v):
    LOG.append('star')
    return v
def kv(v):
    LOG.append('kw')
    return v
"""


def builtin_rows(row):
    rows = []
    for name, call in BUILTIN_CALLS.items():
        body = (PRELUDE + BUILTIN_PRELUDE + "def go():\n    del LOG[:]\n    try:\n"
                f"        r = {call}\n    except Exception as e:\n"
                "        r = ['exc', type(e).__name__, str(e)]\n    return [repr(r), list(LOG)]\n")
        rows.append(row(f"j1x_builtin_{name}", body, "go()"))
    return rows


# ------------------------------------------------------------------ (a)2 base expression shapes
BASE_SHAPES = {
    "name": "note('name', A)",
    "attribute": "ns.B if note('attr') else None",
    "subscript": "bases[note('sub', 0)]",
    "call": "at('call', B2)",
    "ifexp": "(A2 if note('ifexp') else B2)",
    "walrus": "(Q := note('walrus', A3))",
}
PLAIN_BASE = {"plain_name": "A", "plain_attribute": "ns.B", "plain_subscript": "bases[0]"}
BASES_PRELUDE = """\
class A:
    def who(self):
        return 'A'
class A2:
    def who2(self):
        return 'A2'
class A3:
    def who3(self):
        return 'A3'
class B2:
    def who4(self):
        return 'B2'
class NS:
    pass
ns = NS()
class Bx:
    def whob(self):
        return 'B'
ns.B = Bx
bases = [type('Bs', (), {'whos': lambda self: 'Bs'})]
def at(t, v):
    LOG.append(t)
    return v
"""


def base_rows(row):
    rows = []
    shapes = list(BASE_SHAPES.items()) + list(PLAIN_BASE.items())
    for i, (n1, e1) in enumerate(shapes):
        for n2, e2 in shapes[i + 1:]:
            body = PRELUDE + BASES_PRELUDE
            body += ("try:\n    class C(" + e1 + ", " + e2 + "):\n        x = note('body', 1)\n"
                     "    RES = [LOG, [b.__name__ for b in C.__bases__], [k.__name__ for k in C.__mro__]]\n"
                     "except Exception as e:\n    RES = ['exc', type(e).__name__, str(e), LOG]\n")
            rows.append(row(f"j1x_bases_{n1}__{n2}", body, "RES"))
    # a body rebinding a base name (a single plain base re-read after the body would see it)
    rows.append(row("j1x_bases_body_rebinds_base_name",
                    PRELUDE + BASES_PRELUDE + "class C(A):\n    global A\n    A = A2\n",
                    "[C.__bases__[0].__name__, C.__mro__[1].__name__, C().who()]"))
    rows.append(row("j1x_bases_body_call_rebinds_base_name",
                    PRELUDE + BASES_PRELUDE
                    + "def rb():\n    global A\n    A = A2\n    return 1\n"
                      "class C(A, B2):\n    x = rb()\n",
                    "[[b.__name__ for b in C.__bases__], C().who()]"))
    return rows


# the Codex r3 witnesses and the cell of the cross product that contains each
CODEX_R3_CELLS = {
    "b1_dup_eq_hash": "j1x_eq_dup_hash_attr",
    "b1_dup_mro_owner": "j1x_mro_dup_owner_attr",
    "b2_dup_name": "j1x_dup_def_bound",
    "b3_walrus_own_name": "j1x_walrus_default_own_name_attr",
    "b4_base_order": "j1x_bases_subscript__call",
    "b5_star_kw_ctor": "j1x_call_class_ctor_direct_star_dstar",
    "b5_callee_rebind": "j1x_callee_rebind_ctor_param",
    "b6_floatsub_static_getattr": "j1x_default_static_getattr",
}


def all_cross_rows(row):
    rows = construct_rows(row) + call_rows(row) + builtin_rows(row) + base_rows(row)
    ids = {r["id"] for r in rows}
    for w, cid in CODEX_R3_CELLS.items():
        if cid not in ids:
            raise SystemExit(f"gen_j1_cross: Codex r3 witness {w} has no cell ({cid})")
    return rows
