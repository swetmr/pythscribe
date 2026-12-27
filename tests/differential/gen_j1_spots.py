"""Generate the J1 differential corpora (CPython 3.14.7-pinned rows):

  corpus.d/j1_def_defaults.json  -- #598: Python evaluates EVERY default (positional and keyword-only)
      ONCE, when the `def` / `lambda` executes, left to right, positional defaults before keyword-only
      ones; a mutable default is shared by every call. The JS lowering passed keyword-only defaults
      as `__pyKwPop(..., <expr>)` call arguments (re-evaluated per call, a fresh `[]` per call), and a
      METHOD's defaults (positional too) were bare JS default params (re-evaluated per call, and a
      default naming a class-body variable was a ReferenceError).
  corpus.d/j1_cls_receiver.json  -- #503: a `@classmethod`'s receiver (slot 0, any name) is an
      ordinary local in CPython; any binding form may rebind it. The JS lowering bound it as
      `const <name> = this` outside the declared/hoisted binding set, so a `match` capture emitted a
      shadowing case-block `let` (silent: the class leaked through), and every other rebind form was
      a load-time SyntaxError.

The rows enumerate the plan's sibling forms (plans/PLAN_J1.md). Each row is executed here under the
running interpreter first (a row CPython cannot run is a generator bug, not a pin).

Run with the pinned oracle:  python3.14 tests/differential/gen_j1_spots.py
"""
import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "corpus.d"

LOG = (
    "log = []\n"
    "def g(tag):\n"
    "    log.append(tag)\n"
    "    return [len(log)]\n"
)


def row(rid, setup, expr):
    return {"id": rid, "_setup": setup.rstrip("\n"), "expr": expr}


# ---------------------------------------------------------------- #598: def-time defaults
DEFAULTS = [
    # the issue witness, verbatim
    row("j1d_issue_witness",
        "calls = []\n"
        "def g():\n"
        "    calls.append(1); return len(calls)\n"
        "def f(*args, k=g()):\n"
        "    return k\n",
        "[f(), f(), calls]"),
    # the issue's second witness: a mutable keyword-only default is shared
    row("j1d_issue_mutable_shared",
        "def h(*, k=[]):\n"
        "    k.append(1)\n"
        "    return len(k)\n",
        "[h(), h()]"),
    row("j1d_kwonly_after_star_args", LOG +
        "def f(*a, k=g('f')):\n"
        "    k.append(0)\n"
        "    return len(k)\n",
        "[f(), f(1, 2), log]"),
    row("j1d_kwonly_bare_star", LOG +
        "def f(*, k=g('f')):\n"
        "    k.append(0)\n"
        "    return len(k)\n",
        "[f(), f(), log]"),
    row("j1d_kwonly_with_kwargs", LOG +
        "def f(*, k=g('f'), **kw):\n"
        "    k.append(0)\n"
        "    return [len(k), sorted(kw)]\n",
        "[f(), f(z=1), log]"),
    row("j1d_kwonly_positional_and_kwargs", LOG +
        "def f(a, b=g('b'), *rest, k=g('k'), **kw):\n"
        "    return [a, b, rest, k, kw]\n",
        "[f(1), f(1, 2, 3, k=4, q=5), log]"),
    row("j1d_order_pos_then_kwonly", LOG +
        "def f(a=g('pos1'), b=g('pos2'), *, c=g('kw1'), d=g('kw2')):\n"
        "    return 0\n",
        "log"),
    row("j1d_order_star_args_between", LOG +
        "def f(a=g('pos1'), *r, c=g('kw1'), d=g('kw2')):\n"
        "    return [a, c, d]\n",
        "[log, f(), f(), log]"),
    row("j1d_kwonly_explicit_skips_default", LOG +
        "def f(*, k=g('f')):\n"
        "    return k\n",
        "[f(k=5), f(k=6), log]"),
    row("j1d_kwonly_default_snapshot", "base = 10\n"
        "def f(*, k=base + 1):\n"
        "    return k\n"
        "base = 20\n",
        "f()"),
    row("j1d_pos_default_snapshot", "base = 10\n"
        "def f(k=base + 1):\n"
        "    return k\n"
        "base = 20\n",
        "f()"),
    row("j1d_kwonly_name_self_ref", "k = 7\n"
        "def f(*, k=k):\n"
        "    return k\n"
        "k = 8\n",
        "[f(), k]"),
    row("j1d_plain_fn_param_named_self", LOG +
        "def f(self=g('self')):\n"
        "    self.append(0)\n"
        "    return len(self)\n",
        "[f(), f(), log]"),
    row("j1d_plain_fn_param_named_cls", LOG +
        "def f(cls=g('cls')):\n"
        "    cls.append(0)\n"
        "    return len(cls)\n",
        "[f(), f(), log]"),
    row("j1d_nested_def_kwonly", LOG +
        "def outer():\n"
        "    def inner(*, k=g('inner')):\n"
        "        k.append(0)\n"
        "        return len(k)\n"
        "    return inner\n"
        "i1 = outer()\n",
        "[i1(), i1(), log]"),
    row("j1d_nested_def_closure_default", LOG +
        "def outer(v):\n"
        "    def inner(*a, k=[v]):\n"
        "        k.append(0)\n"
        "        return list(k)\n"
        "    return inner\n"
        "i1 = outer(3)\n",
        "[i1(), i1()]"),
    row("j1d_decorated_kwonly", LOG +
        "def deco(fn):\n"
        "    log.append('deco')\n"
        "    return fn\n"
        "@deco\n"
        "def f(*a, k=g('f')):\n"
        "    k.append(0)\n"
        "    return len(k)\n",
        "[f(), f(), log]"),
    row("j1d_async_kwonly", LOG +
        "import asyncio\n"
        "async def af(*, k=g('af')):\n"
        "    k.append(0)\n"
        "    return len(k)\n"
        "async def main():\n"
        "    return [await af(), await af()]\n",
        "[asyncio.run(main()), log]"),
    row("j1d_generator_kwonly", LOG +
        "def gen(*, k=g('gen')):\n"
        "    k.append(0)\n"
        "    yield len(k)\n",
        "[next(gen()), next(gen()), log]"),
    row("j1d_lambda_kwonly", LOG +
        "lam = lambda *, k=g('lam'): (k.append(0), len(k))[1]\n",
        "[lam(), lam(), log]"),
    row("j1d_lambda_star_kwonly", LOG +
        "lam = lambda *a, k=g('lam'): (k.append(0), len(k))[1]\n",
        "[lam(), lam(9), log]"),
    # a lambda inside a def's default resolves ITS OWN parameter, not the enclosing def's hoist
    row("j1d_lambda_in_def_default",
        "def f(a=[1], b=lambda a=2: a):\n"
        "    return [a, b()]\n"
        "g2 = lambda a=[1], b=(lambda a=3: a): [a, b()]\n",
        "[f(), g2()]"),
    row("j1d_lambda_positional_control", LOG +
        "lam = lambda x=g('lam'): (x.append(0), len(x))[1]\n",
        "[lam(), lam(), log]"),
    # methods: every receiver kind, positional and keyword-only
    row("j1d_method_pos", LOG +
        "class C:\n"
        "    def m(self, k=g('m')):\n"
        "        k.append(0)\n"
        "        return len(k)\n"
        "c = C()\n",
        "[log, c.m(), c.m(), C().m(), log]"),
    row("j1d_method_kwonly", LOG +
        "class C:\n"
        "    def m(self, *, k=g('m')):\n"
        "        k.append(0)\n"
        "        return len(k)\n"
        "c = C()\n",
        "[log, c.m(), c.m(), log]"),
    row("j1d_method_star_kwonly", LOG +
        "class C:\n"
        "    def m(self, *a, k=g('m')):\n"
        "        k.append(0)\n"
        "        return len(k)\n"
        "c = C()\n",
        "[c.m(), c.m(1), log]"),
    row("j1d_classmethod_pos_kwonly", LOG +
        "class C:\n"
        "    @classmethod\n"
        "    def cm(cls, a=g('cm_a'), *, k=g('cm_k')):\n"
        "        k.append(0)\n"
        "        return [a, len(k)]\n",
        "[log, C.cm(), C.cm(), C().cm(), log]"),
    row("j1d_staticmethod_pos_kwonly", LOG +
        "class C:\n"
        "    @staticmethod\n"
        "    def sm(a=g('sm_a'), *, k=g('sm_k')):\n"
        "        k.append(0)\n"
        "        return [a, len(k)]\n",
        "[log, C.sm(), C.sm(), log]"),
    row("j1d_init_mutable_shared",
        "class A:\n"
        "    def __init__(self, xs=[]):\n"
        "        xs.append(1)\n"
        "        self.xs = xs\n"
        "a1 = A()\n"
        "a2 = A()\n",
        "[a1.xs is a2.xs, len(a2.xs)]"),
    row("j1d_method_default_class_scope_name",
        "class D:\n"
        "    z = 3\n"
        "    def m(self, k=z, *, j=z + 1):\n"
        "        return [k, j]\n",
        "D().m()"),
    row("j1d_method_default_class_scope_order",
        "z = 'module'\n"
        "class D:\n"
        "    def a(self, k=z):\n"
        "        return k\n"
        "    z = 'class'\n"
        "    def b(self, k=z):\n"
        "        return k\n"
        "    z = 'rebound'\n",
        "[D().a(), D().b(), D.z]"),
    row("j1d_method_default_eval_order_with_body", LOG +
        "class C:\n"
        "    log.append('body1')\n"
        "    def m(self, k=g('m')):\n"
        "        return k\n"
        "    log.append('body2')\n"
        "    def n(self, *, k=g('n')):\n"
        "        return k\n",
        "[log, C().m(), C().n(), log]"),
    row("j1d_method_default_module_snapshot",
        "base = 1\n"
        "class C:\n"
        "    def m(self, k=base * 10):\n"
        "        return k\n"
        "base = 2\n",
        "C().m()"),
    row("j1d_method_default_sibling_method",
        "class C:\n"
        "    def helper(self):\n"
        "        return 'h'\n"
        "    def m(self, f=helper):\n"
        "        return f(self)\n",
        "C().m()"),
    row("j1d_nested_class_in_function", LOG +
        "def make():\n"
        "    class K:\n"
        "        def m(self, *, k=g('K')):\n"
        "            k.append(0)\n"
        "            return len(k)\n"
        "    return K\n"
        "K1 = make()\n"
        "K2 = make()\n",
        "[K1().m(), K1().m(), K2().m(), log]"),
    row("j1d_class_in_method", LOG +
        "class Outer:\n"
        "    def make(self):\n"
        "        class K:\n"
        "            def m(self, k=g('K')):\n"
        "                k.append(0)\n"
        "                return len(k)\n"
        "        return K\n"
        "K = Outer().make()\n",
        "[K().m(), K().m(), log]"),
    # an Exception subclass's `__init__` is the native JS `constructor` arm
    row("j1d_exception_init_default", LOG +
        "class E(Exception):\n"
        "    def __init__(self, msg='x', extra=g('E')):\n"
        "        super().__init__(msg)\n"
        "        extra.append(0)\n"
        "        self.extra = extra\n",
        "[len(E().extra), len(E().extra), log]"),
    row("j1d_class_in_loop", LOG +
        "out = []\n"
        "for i in range(2):\n"
        "    class L:\n"
        "        def m(self, k=g('loop')):\n"
        "            return k\n"
        "    out.append([L().m(), L().m()])\n",
        "[out, log]"),
    row("j1d_method_generator_default", LOG +
        "class C:\n"
        "    def gen(self, k=g('gen')):\n"
        "        k.append(0)\n"
        "        yield len(k)\n",
        "[next(C().gen()), next(C().gen()), log]"),
    row("j1d_method_async_default", LOG +
        "import asyncio\n"
        "class C:\n"
        "    async def am(self, *, k=g('am')):\n"
        "        k.append(0)\n"
        "        return len(k)\n"
        "async def main():\n"
        "    c = C()\n"
        "    return [await c.am(), await c.am()]\n",
        "[asyncio.run(main()), log]"),
    row("j1d_method_const_literal_default_control",
        "class C:\n"
        "    def m(self, a=1, b=None, *, c='x', d=2.5):\n"
        "        return [a, b, c, d]\n",
        "[C().m(), C().m(5, c='y')]"),
    row("j1d_subclass_inherits_shared_default", LOG +
        "class B:\n"
        "    def m(self, k=g('B')):\n"
        "        k.append(0)\n"
        "        return len(k)\n"
        "class S(B):\n"
        "    pass\n",
        "[B().m(), S().m(), log]"),
]

# ---------------------------------------------------------------- #503: the classmethod receiver
def cm(rid, method_src, call, extra=""):
    return row(rid, extra + "class C:\n" + method_src, call)


RECEIVER = [
    cm("j1r_issue_witness",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        match v:\n"
       "            case [1, cls]:\n"
       "                pass\n"
       "        return cls\n",
       "C.f([1, 8])"),
    cm("j1r_match_capture_custom_name",
       "    @classmethod\n"
       "    def f(klass, v):\n"
       "        match v:\n"
       "            case {'k': klass}:\n"
       "                pass\n"
       "        return klass\n",
       "C.f({'k': 3})"),
    cm("j1r_match_star_and_guard",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        match v:\n"
       "            case [1, cls] if cls > 100:\n"
       "                pass\n"
       "            case [2, *cls]:\n"
       "                pass\n"
       "        return cls\n",
       "[C.f([1, 5]), C.f([2, 6, 7]), C.f([9]).__name__]"),
    cm("j1r_match_as_pattern",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        match v:\n"
       "            case (1 | 2) as cls:\n"
       "                pass\n"
       "        return cls\n",
       "[C.f(2), C.f(5).__name__]"),
    cm("j1r_match_no_match_keeps_class",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        match v:\n"
       "            case [1, cls]:\n"
       "                pass\n"
       "        return cls.__name__\n",
       "C.f([2, 8])"),
    cm("j1r_for_target",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        for cls in v:\n"
       "            pass\n"
       "        return cls\n",
       "C.f([4, 5])"),
    cm("j1r_walrus",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        if (cls := v):\n"
       "            pass\n"
       "        return cls\n",
       "C.f(7)"),
    cm("j1r_except_as",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        try:\n"
       "            raise ValueError(v)\n"
       "        except ValueError as cls:\n"
       "            r = str(cls)\n"
       "        return r\n",
       "C.f('e')"),
    cm("j1r_assign",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        cls = v\n"
       "        return cls\n",
       "C.f(9)"),
    cm("j1r_augassign",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        cls = 1\n"
       "        cls += v\n"
       "        return cls\n",
       "C.f(13)"),
    cm("j1r_with_as",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        class Ctx:\n"
       "            def __enter__(s):\n"
       "                return v\n"
       "            def __exit__(s, *a):\n"
       "                return False\n"
       "        with Ctx() as cls:\n"
       "            pass\n"
       "        return cls\n",
       "C.f(12)"),
    cm("j1r_nested_closure_reads_rebound",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        def inner():\n"
       "            return cls\n"
       "        cls = v\n"
       "        return inner()\n",
       "C.f(11)"),
    cm("j1r_comprehension_target_control",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        r = [cls for cls in v]\n"
       "        return [r, cls.__name__]\n",
       "C.f([1, 2])"),
    cm("j1r_tuple_unpack",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        cls, other = v\n"
       "        return [cls, other]\n",
       "C.f((5, 6))"),
    cm("j1r_rebound_then_called",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        cls = str\n"
       "        return cls(v)\n",
       "C.f(42)"),
    cm("j1r_unrebound_construct_control",
       "    def __init__(self, v=0):\n"
       "        self.v = v\n"
       "    @classmethod\n"
       "    def make(cls, v):\n"
       "        return cls(v).v\n",
       "C.make(4)"),
    cm("j1r_subclass_receiver_control",
       "    @classmethod\n"
       "    def f(cls, v):\n"
       "        match v:\n"
       "            case [0]:\n"
       "                pass\n"
       "        return cls.__name__\n",
       "[C.f([0]), D.f([0])]",
       ""),
    cm("j1r_instance_self_match_control",
       "    def f(self, v):\n"
       "        match v:\n"
       "            case [1, self]:\n"
       "                pass\n"
       "        return self\n",
       "C().f([1, 21])"),
    cm("j1r_instance_custom_name_control",
       "    def f(me, v):\n"
       "        match v:\n"
       "            case [1, me]:\n"
       "                pass\n"
       "        return me\n",
       "C().f([1, 22])"),
    cm("j1r_staticmethod_cls_param_control",
       "    @staticmethod\n"
       "    def f(cls, v):\n"
       "        match v:\n"
       "            case [1, cls]:\n"
       "                pass\n"
       "        return cls\n",
       "C.f(0, [1, 31])"),
]
# j1r_subclass_receiver_control needs `class D(C)` after C
RECEIVER = [
    dict(r, _setup=r["_setup"] + "\nclass D(C):\n    pass")
    if r["id"] == "j1r_subclass_receiver_control" else r
    for r in RECEIVER
]

# ---------------------------------------------------------------- J1 round 2 (Codex r1 witnesses + siblings)
# THE model: a class body runs top to bottom in the class namespace; a `def` evaluates its defaults
# at ITS position, against the names bound SO FAR (its own name and later names are not bound yet:
# they resolve past the class to the module / builtins). Code NESTED in a default (a lambda body, a
# comprehension body; never a comprehension's FIRST iterable, nor a lambda's own defaults) does not
# see the class namespace at all.
DEFAULTS_R2 = [
    # B1 (Codex witness): a lambda body in a method default skips the class scope
    row("j1d2_lambda_body_skips_class_scope",
        "z = 100\n"
        "class C:\n"
        "    z = 10\n"
        "    def f(self, k=lambda: z):\n"
        "        return k()\n",
        "C().f()"),
    # B1 siblings: comprehension / genexp bodies skip it; the FIRST iterable and a lambda's own
    # default are evaluated in the class scope
    row("j1d2_comprehension_body_skips_class_scope",
        "z = 'module'\n"
        "class C:\n"
        "    z = 'class'\n"
        "    zs = ['a', 'b']\n"
        "    def f(self, k=[z for _ in range(2)], j=[x + '!' for x in zs], g=list(z for _ in 'x')):\n"
        "        return [k, j, g]\n",
        "C().f()"),
    row("j1d2_lambda_own_default_sees_class_scope",
        "z = 'module'\n"
        "class C:\n"
        "    z = 'class'\n"
        "    def f(self, k=(lambda a=z: a), j=(lambda: (lambda b=z: b)())):\n"
        "        return [k(), j()]\n",
        "C().f()"),
    row("j1d2_class_attr_lambda_skips_class_scope",
        "z = 'module'\n"
        "class C:\n"
        "    z = 'class'\n"
        "    fns = [lambda: z]\n"
        "    names = [z for _ in range(1)]\n",
        "[C.fns[0](), C.names]"),
    row("j1d2_class_in_function_lambda_reads_enclosing_local",
        "z = 'module'\n"
        "def mk():\n"
        "    z = 'local'\n"
        "    class K:\n"
        "        z = 'class'\n"
        "        def m(self, k=z, j=lambda: z):\n"
        "            return [k, j()]\n"
        "    return K\n"
        "K = mk()\n",
        "K().m()"),
    # B2 (Codex witness): a method's own name is not bound when its defaults run
    row("j1d2_own_name_not_yet_bound",
        "m = 7\n"
        "class C:\n"
        "    def m(self, x=m):\n"
        "        return x\n",
        "C().m() == 7"),
    # B2 siblings: a LATER method's name, and both inside a function (class-local name: LOAD_NAME
    # misses the class dict and reads the MODULE, never the enclosing function's local)
    row("j1d2_later_method_name_not_yet_bound",
        "b = 'module-b'\n"
        "class C:\n"
        "    def a(self, k=b):\n"
        "        return k\n"
        "    def b(self):\n"
        "        return 'method'\n",
        "[C().a(), C().b()]"),
    row("j1d2_own_name_in_function_reads_module",
        "m = 'module'\n"
        "def mk():\n"
        "    m = 'local'\n"
        "    class K:\n"
        "        def m(self, x=m):\n"
        "            return x\n"
        "    return K\n"
        "K = mk()\n",
        "K().m()"),
    # B3 (Codex witness): an earlier staticmethod is bound (and callable, 3.10+) under its name
    row("j1d2_staticmethod_called_in_default",
        "class C:\n"
        "    @staticmethod\n"
        "    def helper():\n"
        "        return 7\n"
        "    def f(self, k=helper()):\n"
        "        return k\n",
        "C().f()"),
    row("j1d2_staticmethod_called_in_attr_and_kwonly",
        "class C:\n"
        "    @staticmethod\n"
        "    def helper(n=2):\n"
        "        return [n]\n"
        "    v = helper(5)\n"
        "    def f(self, *, k=helper()):\n"
        "        k.append(0)\n"
        "        return len(k)\n",
        "[C.v, C().f(), C().f()]"),
    row("j1d2_method_alias_before_def_reads_module",
        "def f(self):\n"
        "    return 'module'\n"
        "class C:\n"
        "    g = f\n"
        "    def f(self):\n"
        "        return 'method'\n"
        "    h = f\n",
        "[C().g(), C().f(), C().h()]"),
    # SHOULD-FIX 2 (Codex witness): an earlier nested class is bound under its name
    row("j1d2_nested_class_in_default",
        "class Outer:\n"
        "    class Inner:\n"
        "        pass\n"
        "    def m(self, k=Inner):\n"
        "        return k\n",
        "Outer().m() is Outer.Inner"),
    row("j1d2_nested_class_body_order",
        "Inner = 'module'\n"
        "class Outer:\n"
        "    def a(self, k=Inner):\n"
        "        return k\n"
        "    class Inner:\n"
        "        tag = 'inner'\n"
        "    made = Inner()\n"
        "    def b(self, k=Inner):\n"
        "        return k.tag\n",
        "[Outer().a(), Outer().b(), type(Outer.made).__name__]"),
    # the snapshot routed through async / generator methods and a class in a loop
    row("j1d2_async_and_generator_methods_snapshot",
        "import asyncio\n"
        "z = 'module'\n"
        "class C:\n"
        "    async def am(self, k=z):\n"
        "        return k\n"
        "    z = 'class'\n"
        "    def gm(self, k=z, j=lambda: z):\n"
        "        yield k\n"
        "        yield j()\n",
        "[asyncio.run(C().am()), list(C().gm())]"),
    row("j1d2_class_in_loop_snapshot",
        "out = []\n"
        "z = 'module'\n"
        "for i in range(2):\n"
        "    class K:\n"
        "        z = i\n"
        "        def m(self, k=z, j=lambda: z):\n"
        "            return [k, j()]\n"
        "    out.append(K)\n",
        "[Kc().m() for Kc in out]"),
    # SHOULD-FIX 1 (Codex witness + siblings): an ALLOCATING literal default (bytes, complex, an
    # integral float -- boxed --, a tuple) is the one def-time object, keyword-only included
    row("j1d2_kwonly_bytes_identity",
        "def f(*, k=b'x'):\n"
        "    return k\n",
        "f() is f()"),
    row("j1d2_alloc_literal_identity_all_forms",
        "def f(*, k=2j, j=1.0, t=()):\n"
        "    return [k, j, t]\n"
        "h = lambda k=b'x', j=2j, f=1.0: [k, j, f]\n"
        "class C:\n"
        "    def m(self, k=b'x', *, j=2j, f=1.0):\n"
        "        return [k, j, f]\n",
        "[[a is b for a, b in zip(f(), f())], [a is b for a, b in zip(h(), h())], "
        "[a is b for a, b in zip(C().m(), C().m())]]"),
]

RECEIVER_R2 = [
    # B4 (Codex witness): the receiver MAY still hold the class after a possible rebind
    cm("j1r2_maybe_rebound_still_constructs",
       "    @classmethod\n"
       "    def make(cls, v):\n"
       "        match v:\n"
       "            case [0, cls]:\n"
       "                pass\n"
       "        return cls()\n",
       "isinstance(C.make([]), C)"),
    cm("j1r2_maybe_rebound_both_paths",
       "    def __init__(self, v=0):\n"
       "        self.v = v\n"
       "    @classmethod\n"
       "    def make(cls, v, alt):\n"
       "        if alt:\n"
       "            cls = alt\n"
       "        return cls(v)\n",
       "[C.make(3, None).v, C.make('4', int), C.make(5, lambda x: [x])]"),
    cm("j1r2_maybe_rebound_keywords",
       "    def __init__(self, v=0, w=1):\n"
       "        self.v = v\n"
       "        self.w = w\n"
       "    @classmethod\n"
       "    def make(cls, v, alt):\n"
       "        if alt:\n"
       "            cls = alt\n"
       "        r = cls(v, w=9)\n"
       "        return [r.v, r.w] if isinstance(r, C) else r\n",
       "[C.make(3, None), C.make(4, lambda v, w: [v, w])]"),
    cm("j1r2_custom_receiver_name_constructs",
       "    def __init__(self, v=0):\n"
       "        self.v = v\n"
       "    @classmethod\n"
       "    def make(klass, v):\n"
       "        return [klass(v).v, klass(v=v + 1).v]\n",
       "C.make(6)"),
    cm("j1r2_subclass_maybe_rebound",
       "    @classmethod\n"
       "    def make(cls, v):\n"
       "        for cls in v:\n"
       "            pass\n"
       "        return type(cls()).__name__\n",
       "[C.make([]), D.make([]), C.make([int])]",
       ""),
]
RECEIVER_R2 = [
    dict(r, _setup=r["_setup"] + "\nclass D(C):\n    pass")
    if r["id"] == "j1r2_subclass_maybe_rebound" else r
    for r in RECEIVER_R2
]
DEFAULTS = DEFAULTS + DEFAULTS_R2
RECEIVER = RECEIVER + RECEIVER_R2


# Rows that FAILED on main 66d76d3 (measured with these rows under `pyths run`): every #598 / #503 row
# above except the controls. The J1 fix commits unpinned them; what stays pinned is not a J1 defect.
XFAIL_598 = {
    # pre-existing (main 66d76d3, LOUD): a class-body read of a SIBLING METHOD as a first-class value
    # lowers to the raw `C.prototype.helper` (right for a `__pyClassAttr` install, wrong as a plain
    # function: `handlers = [helper]; C.handlers[0](C())` is the same TypeError on main). Main failed
    # this row with a ReferenceError (`helper` unbound in the per-call default); J1 evaluates the
    # default at def time and now reaches that separate class-body lowering. Backlog (J1 report).
    "j1d_method_default_sibling_method": (
        "pre-existing, loud (not #598): a class-body sibling-method VALUE lowers to the raw "
        "`C.prototype.helper`, so `f(self)` is a TypeError (main: `handlers = [helper]` fails the "
        "same way). J1 backlog."),
}
XFAIL_503 = {}
REASON_598 = ("#598 (J1): a default is evaluated per call, not once at def time (keyword-only defaults "
              "are `__pyKwPop(..., <expr>)` arguments; method defaults are bare JS default params).")
REASON_503 = ("#503 (J1): the classmethod receiver is a `const <name> = this` alias outside the declared/"
              "hoisted set: a match capture shadows it (silent), other rebinds fail to load.")


def pin(rows, xfail, reason):
    """`xfail` maps a pinned row id to its reason (None = the issue's default reason)."""
    return [dict(r, _xfail=xfail[r["id"]] or reason) if r["id"] in xfail else r for r in rows]


def check(rows):
    """Every row must run on this interpreter (the oracle); return nothing, exit on failure."""
    for r in rows:
        src = r["_setup"] + "\nprint(repr(" + r["expr"] + "))\n"
        p = subprocess.run([sys.executable, "-c", src], capture_output=True, text=True)
        if p.returncode != 0:
            sys.exit(f"generator bug: row {r['id']} fails on CPython:\n{p.stderr}")


def main():
    if sys.version_info[:3] != (3, 14, 7):
        sys.exit(f"run under the pinned oracle CPython 3.14.7 (this is {sys.version.split()[0]})")
    for name, rows in (("j1_def_defaults.json", pin(DEFAULTS, XFAIL_598, REASON_598)),
                       ("j1_cls_receiver.json", pin(RECEIVER, XFAIL_503, REASON_503))):
        ids = [r["id"] for r in rows]
        assert len(ids) == len(set(ids)), f"duplicate ids in {name}"
        check(rows)
        (OUT / name).write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        xf = [r["id"] for r in rows if "_xfail" in r]
        print(f"wrote {name}: {len(rows)} rows, {len(xf)} xfail")


if __name__ == "__main__":
    main()
