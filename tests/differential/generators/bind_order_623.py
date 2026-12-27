"""diffkit generator: WHEN a `class` / `def` statement binds its name (CPython's order), every shape.

CPython (Python/codegen.c `codegen_class` / `codegen_function`) evaluates, in order: the decorator
expressions (top to bottom), then the bases (class) or the defaults (def), then the class body
(`__build_class__`: the body, the metaclass call with `__set_name__` / `__init_subclass__`) or the
function object, then applies the decorators bottom-up, and only THEN stores the name -- one store,
last. If any step raises, the name keeps its previous value (or stays unbound). While the statement
runs the name is not yet the new value: the class body, the bases, the defaults and the decorators
read the OLD binding (NameError when there is none). A method body reads the name at CALL time;
`super()` reads the `__class__` cell (the class `__build_class__` made, never a decorator's result).

Axes (each row is one cell of the product, through the shipped `pyths run` path vs CPython 3.14.7):
  * kind: class (no base / a base / an exception base / @dataclass) and def (sync / async / generator);
  * scope: module (inside `try`), function local, function with `global`, nested function with
    `nonlocal`, a class nested in a class body, a function nested in a function;
  * failure point (the CPython steps, from codegen.c): none, a decorator EXPRESSION, a base / default
    expression, the body (first / middle statement, a method default, a nested class body),
    the inner (bottom) decorator APPLICATION, the outer (top) one;
  * prior state: unbound, or previously bound to "before";
  * observables: the name afterwards (unbound -> exception type + message, else a description of the
    value), the event log (the order the steps ran), what the body / a base / a default / a decorator
    sees when it reads the name, a method's late-bound reference, `super()` under a wrapping decorator,
    the recursion of a decorated def.

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/bind_order_623.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/bind_order_623.py \
      --main-pyths <main pyths> --main-repo <main tree>

Lanes `compile` (the package runtime) and `run` (the inline runtime); one program per case (a failed
statement must not leak into another case). PINS (`bind_order_623.pins.json`): the cases where the build
under test is KNOWN to differ from CPython, each with its exact observation and a reason.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

PINS = HERE / "bind_order_623.pins.json"

SETUP = '''log = []
def note(tag, v=None):
    log.append(tag)
    return v
def boom(tag):
    log.append(tag)
    raise ValueError(tag)
def desc(v):
    # which value the name holds: its previous value, or the statement's new one (its marker + tags)
    if isinstance(v, str):
        return ['value', v]
    return ['new', getattr(v, 'ident', None), getattr(v, 'tag', None)]
def wrap_ok(tag):
    def d(obj):
        log.append('apply:' + tag)
        try:
            obj.tag = (getattr(obj, 'tag', None) or '') + tag
        except (AttributeError, TypeError):
            pass
        return obj
    return d
def wrap_bad(tag):
    def d(obj):
        log.append('apply:' + tag)
        raise ValueError('dec:' + tag)
    return d
def dec_expr_bad(tag):
    log.append('decexpr:' + tag)
    raise ValueError('decexpr:' + tag)
class OkBase:
    pass
'''

# --- the statement under test --------------------------------------------------------------
# A statement is built from a kind and a failure point; every recording step appends to `log`.
# NAME is replaced by the bound name (`K` / `g`).


def class_stmt(fail, base):
    decs = []
    if fail == "decexpr":
        decs = ["@dec_expr_bad('top')"]
    elif fail == "dec_inner":
        decs = ["@wrap_ok('top')", "@wrap_bad('bottom')"]
    elif fail == "dec_outer":
        decs = ["@wrap_bad('top')", "@wrap_ok('bottom')"]
    else:
        decs = ["@wrap_ok('top')", "@wrap_ok('bottom')"] if fail == "none_dec" else []
    if fail == "base":
        bases = "(boom('base'))"
    elif base == "exc":
        bases = "(ValueError)"
    elif base == "plain":
        bases = "(OkBase)"
    else:
        bases = ""
    body = ["    ident = 'class'", "    a = note('body:a', 1)"]
    if fail == "body_first":
        body = ["    a = boom('body:a')"]
    elif fail == "body_mid":
        body += ["    b = boom('body:b')", "    c = note('body:c', 3)"]
    elif fail == "method_default":
        body += ["    def m(self, k=boom('default')):", "        return k"]
    elif fail == "nested_class":
        body += ["    class Inner:", "        z = boom('inner')"]
    else:
        body += ["    def m(self):", "        return NAME"]
    return decs + [f"class NAME{bases}:"] + body


def def_stmt(fail, flavour):
    decs = []
    if fail == "decexpr":
        decs = ["@dec_expr_bad('top')"]
    elif fail == "dec_inner":
        decs = ["@wrap_ok('top')", "@wrap_bad('bottom')"]
    elif fail == "dec_outer":
        decs = ["@wrap_bad('top')", "@wrap_ok('bottom')"]
    elif fail == "none_dec":
        decs = ["@wrap_ok('top')", "@wrap_ok('bottom')"]
    default = "boom('default')" if fail == "default" else "note('default', 1)"
    head = {"sync": "def", "async": "async def", "gen": "def"}[flavour]
    body = "    yield k" if flavour == "gen" else "    return k"
    return decs + [f"{head} NAME(k={default}):", body]


CLASS_FAILS = ["none", "none_dec", "decexpr", "base", "body_first", "body_mid", "method_default",
               "nested_class", "dec_inner", "dec_outer"]
# (`__init_subclass__` raising is CPython's other in-`__build_class__` failure point; PythScribe v0.2.10
# refuses a class defining `__init_subclass__` at compile time (boundary:object-model-dunder), so no rows.)
DEF_FAILS = ["none", "none_dec", "decexpr", "default", "dec_inner", "dec_outer"]

# --- scopes: wrap the statement, then observe the name ------------------------------------------
OBSERVE = '''try:
    obs_ = desc(NAME)
except NameError as e:
    obs_ = ['unbound', type(e).__name__, str(e)]
'''


def indent(lines, n):
    return [(" " * n) + ln if ln else ln for ln in lines]


def scoped(stmt, scope, prior):
    """(setup, expr) for one statement in one scope with one prior state."""
    pre = ["NAME = 'before'"] if prior == "before" else []
    guarded = ["try:"] + indent(stmt, 4) + ["except ValueError as e:", "    log.append('VE:' + str(e))"]
    obs = OBSERVE.strip("\n").split("\n")
    if scope == "module":
        src = pre + guarded + obs
        return "\n".join(src), "[log, obs_]"
    if scope == "function":
        body = pre + guarded + obs + ["return [log, obs_]"]
        return "\n".join(["def run():"] + indent(body, 4)), "run()"
    if scope == "global":
        body = ["global NAME"] + guarded + obs + ["return [log, obs_]"]
        return "\n".join(pre + ["def run():"] + indent(body, 4)), "run()"
    if scope == "nonlocal":
        inner = ["nonlocal NAME"] + guarded
        outer = (["NAME = 'before'"] if prior == "before" else ["NAME = None", "del NAME"]) + \
            ["def inner():"] + indent(inner, 4) + ["inner()"] + obs + ["return [log, obs_]"]
        return "\n".join(["def run():"] + indent(outer, 4)), "run()"
    if scope == "classbody":
        # the statement nested in a class body (no `try` there: a class-body `try` is refused, #592): a
        # failure escapes the enclosing class statement, so the HOLDER stays unbound; else its attribute
        holder = ["try:"] + indent(["class Holder:"] + indent(pre + ["pass"] + stmt, 4), 4) + \
            ["except ValueError as e:", "    log.append('VE:' + str(e))",
             "try:", "    obs_ = desc(Holder.NAME)", "except NameError as e:",
             "    obs_ = ['unbound', type(e).__name__, str(e)]"]
        return "\n".join(holder), "[log, obs_]"
    if scope == "nested":
        body = ["def mid():"] + indent(pre + guarded + obs + ["return [log, obs_]"], 4) + ["return mid()"]
        return "\n".join(["def run():"] + indent(body, 4)), "run()"
    raise ValueError(scope)


SCOPES = ["module", "function", "global", "nonlocal", "classbody", "nested"]
PRIORS = ["unbound", "before"]


def matrix_rows():
    rows = []
    for scope in SCOPES:
        for prior in PRIORS:
            for base in ["none", "plain", "exc"]:
                for fail in CLASS_FAILS:
                    if base != "none" and fail == "base":
                        continue
                    name = "K"
                    stmt = [ln.replace("NAME", name) for ln in class_stmt(fail, base)]
                    setup, expr = scoped(stmt, scope, prior)
                    rows.append((f"n623_class_{base}_{fail}_{scope}_{prior}", setup.replace("NAME", name), expr))
            for flavour in ["sync", "async", "gen"]:
                for fail in DEF_FAILS:
                    name = "g"
                    stmt = [ln.replace("NAME", name) for ln in def_stmt(fail, flavour)]
                    setup, expr = scoped(stmt, scope, prior)
                    rows.append((f"n623_def_{flavour}_{fail}_{scope}_{prior}", setup.replace("NAME", name), expr))
    return rows


# --- what the statement itself observes while it runs ------------------------------------------
SEE = '''def seen(f):
    try:
        return desc(f())
    except NameError as e:
        return ['unbound', type(e).__name__, str(e)]
'''


def observe_rows():
    rows = []
    for prior in PRIORS:
        pre = "K = 'before'\n" if prior == "before" else ""
        preg = "g = 'before'\n" if prior == "before" else ""
        # the class body reads its own name (module: LOAD_NAME -> globals)
        rows.append((f"n623_see_classbody_module_{prior}",
                     SEE + pre + "class K:\n    s = seen(lambda: K)\n", "[K.s, desc(K)]"))
        # inside a function: the class block reads an enclosing local (free variable)
        rows.append((f"n623_see_classbody_function_{prior}",
                     SEE + "def run():\n" + ("    K = 'before'\n" if prior == "before" else "") +
                     "    class K:\n        s = seen(lambda: K)\n"
                     "    return [K.s, desc(K)]\n",
                     "run()"))
        # a DIRECT class-body read (no nested scope): module -> globals, function -> the enclosing cell
        rows.append((f"n623_classbody_direct_read_module_{prior}",
                     pre + "try:\n    class K:\n        s = K\nexcept NameError as e:\n"
                     "    log.append([type(e).__name__, str(e)])\n", "[log, K if isinstance(K, str) else K.s]"
                     if prior == "before" else "log"))
        rows.append((f"n623_classbody_direct_read_function_{prior}",
                     "def run():\n" + ("    K = 'before'\n" if prior == "before" else "") +
                     "    try:\n        class K:\n            s = K\n    except NameError as e:\n"
                     "        return [type(e).__name__, str(e)]\n    return ['bound', K.s]\n", "run()"))
        # a def's own default reads its name OUTSIDE any `try` (so nothing else hoists it)
        rows.append((f"n623_see_default_toplevel_{prior}",
                     SEE + preg + "def g(k=seen(lambda: g)):\n    return k\n", "[g(), desc(g)]"))
        rows.append((f"n623_see_default_toplevel_decorated_{prior}",
                     SEE + preg + "def keep(f):\n    return f\n@keep\ndef g(k=seen(lambda: g)):\n    return k\n",
                     "[g(), desc(g)]"))
        rows.append((f"n623_see_default_function_{prior}",
                     SEE + "def run():\n" + ("    g = 'before'\n" if prior == "before" else "") +
                     "    def g(k=seen(lambda: g)):\n        return k\n    return [g(), desc(g)]\n", "run()"))
        # a base expression and a method default read the name being defined
        rows.append((f"n623_see_base_{prior}",
                     SEE + pre + "def base_of(x):\n    log.append(['base sees', x])\n    return OkBase\n"
                     "try:\n    class K(base_of(seen(lambda: K))):\n        pass\nexcept Exception as e:\n"
                     "    log.append(type(e).__name__)\n", "[log, desc(K)]"))
        rows.append((f"n623_see_method_default_{prior}",
                     SEE + pre + "try:\n    class K:\n        def m(self, k=seen(lambda: K)):\n            return k\n"
                     "except Exception as e:\n    log.append(type(e).__name__)\n", "[log, K().m()]"))
        # a decorator reads the name (CPython: still the old binding)
        rows.append((f"n623_see_classdec_{prior}",
                     SEE + pre + "def look(c):\n    log.append(seen(lambda: K))\n    return c\n"
                     "@look\nclass K:\n    pass\n", "[log, desc(K)]"))
        rows.append((f"n623_see_defdec_{prior}",
                     SEE + preg + "def look(f):\n    log.append(seen(lambda: g))\n    return f\n"
                     "@look\ndef g():\n    return 1\n", "[log, g()]"))
        # a default reads the def's own name
        rows.append((f"n623_see_default_{prior}",
                     SEE + preg + "try:\n    def g(k=seen(lambda: g)):\n        return k\n"
                     "except Exception as e:\n    log.append(type(e).__name__)\n", "[log, g()]"))
    # a method's reference to its class name resolves at call time (the decorated value)
    rows.append(("n623_method_late_binding",
                 "def deco(c):\n    c.tag = 'decorated'\n    return c\n@deco\nclass K:\n    def m(self):\n"
                 "        return K\n    def who(self):\n        return K is type(self)\nk = K()\n"
                 "K = 'rebound'\n", "[k.m(), k.who()]"))
    rows.append(("n623_method_reads_rebound_name",
                 "class K:\n    def m(self):\n        return K\nk = K()\nK = 'rebound'\n", "k.m()"))
    # super() reads the __class__ cell: the class __build_class__ made, not a wrapping decorator's result
    rows.append(("n623_super_under_wrapping_decorator",
                 "class B:\n    def hi(self):\n        return 'B.hi'\n"
                 "def wrapper(cls):\n    class Sub(cls):\n        pass\n    return Sub\n"
                 "@wrapper\nclass K(B):\n    def hi(self):\n        return 'K>' + super().hi()\n",
                 "[K().hi(), K.__name__]"))
    # the recursion of a decorated def goes through the decorated name (call-time lookup)
    rows.append(("n623_recursion_through_decorator",
                 "calls = []\ndef count(f):\n    def w(n):\n        calls.append(n)\n        return f(n)\n    return w\n"
                 "@count\ndef fact(n):\n    return 1 if n <= 1 else n * fact(n - 1)\n", "[fact(5), calls]"))
    rows.append(("n623_recursion_through_decorator_local",
                 "def run():\n    calls = []\n    def count(f):\n        def w(n):\n            calls.append(n)\n"
                 "            return f(n)\n        return w\n    @count\n    def fact(n):\n"
                 "        return 1 if n <= 1 else n * fact(n - 1)\n    return [fact(4), calls]\n", "run()"))
    # decorator order: expressions top-down, application bottom-up, ONE store after the last
    rows.append(("n623_decorator_order_class",
                 "log = []\ndef d(tag):\n    log.append('expr:' + tag)\n    def a(c):\n        log.append('apply:' + tag)\n"
                 "        return c\n    return a\n@d('1')\n@d('2')\nclass K:\n    log.append('body')\n", "log"))
    rows.append(("n623_decorator_order_def",
                 "log = []\ndef d(tag):\n    log.append('expr:' + tag)\n    def a(f):\n        log.append('apply:' + tag)\n"
                 "        return f\n    return a\ndef dflt():\n    log.append('default')\n    return 0\n"
                 "@d('1')\n@d('2')\ndef g(k=dflt()):\n    return k\n", "log"))
    # a decorator that replaces the value: the name is the replacement, the JS name kept
    rows.append(("n623_replacing_decorator_names",
                 "def to_str(o):\n    return 'replaced:' + o.__name__\n@to_str\nclass K:\n    pass\n"
                 "@to_str\ndef g():\n    pass\n", "[K, g]"))
    rows.append(("n623_class_and_def_dunder_names",
                 "def same(o):\n    return o\n@same\nclass K:\n    pass\n@same\ndef g():\n    pass\n"
                 "def run():\n    @same\n    class L:\n        pass\n    return [L.__name__, L.__qualname__]\n",
                 "[K.__name__, K.__qualname__, g.__name__, run()]"))
    # an exception that escapes the statement uncaught inside a function: the caller observes
    rows.append(("n623_failed_class_in_loop_keeps_last_good",
                 "def boom():\n    raise ValueError\nout = []\nfor i in range(3):\n    try:\n"
                 "        class K:\n            v = i\n            if i == 1:\n                boom()\n"
                 "    except ValueError:\n        pass\n    out.append(K.v)\n", "out"))
    rows.append(("n623_failed_def_in_loop_keeps_last_good",
                 "def bad(f):\n    raise ValueError\ndef good(f):\n    return f\nout = []\nfor i in range(3):\n"
                 "    try:\n        @(bad if i == 1 else good)\n        def g(v=i):\n            return v\n"
                 "    except ValueError:\n        pass\n    out.append(g())\n", "out"))
    # @dataclass: the same statement order (its generated members name the class through __class__)
    for prior in PRIORS:
        pre = "P = 'before'\n" if prior == "before" else ""
        rows.append((f"n623_dataclass_bad_decorator_{prior}",
                     "from dataclasses import dataclass\n" + pre +
                     "try:\n    @wrap_bad('top')\n    @dataclass\n    class P:\n        x: int = 0\n"
                     "except ValueError as e:\n    log.append('VE:' + str(e))\n"
                     + OBSERVE.replace('NAME', 'P'), "[log, obs_]"))
        rows.append((f"n623_dataclass_bad_default_{prior}",
                     "from dataclasses import dataclass\n" + pre +
                     "try:\n    @dataclass\n    class P:\n        x: int = boom('field')\n"
                     "except ValueError as e:\n    log.append('VE:' + str(e))\n"
                     + OBSERVE.replace('NAME', 'P'), "[log, obs_]"))
    rows.append(("n623_dataclass_eq_after_rebind",
                 "from dataclasses import dataclass\n@dataclass\nclass P:\n    x: int\n"
                 "a = P(1)\nb = P(1)\nc = P(2)\nP = 'rebound'\n", "[a == b, a == c, a != b]"))
    rows.append(("n623_dataclass_eq_under_replacing_decorator",
                 "from dataclasses import dataclass\ndef sub(c):\n    class S(c):\n        pass\n    return S\n"
                 "@sub\n@dataclass\nclass P:\n    x: int\n", "[P(1) == P(1), P(1) == P(2), P.__name__]"))
    # a nested class body reads the outer class name (still unbound: the outer store is last)
    rows.append(("n623_nested_class_body_reads_outer",
                 SEE + "class K:\n    class Inner:\n        s = seen(lambda: K)\n", "[K.Inner.s, desc(K)]"))
    rows.append(("n623_nested_class_body_reads_outer_function",
                 SEE + "def run():\n    class K:\n        class Inner:\n            s = seen(lambda: K)\n"
                 "    return [K.Inner.s, desc(K)]\n", "run()"))
    # a recursion-depth failure in the class body (probe a09 L3), capped by the default limit
    rows.append(("n623_stack_overflow_class_body",
                 "def deep(n):\n    return deep(n + 1)\ntry:\n    class R:\n        a = 1\n        b = deep(0)\n"
                 "except Exception:\n    pass\ntry:\n    r = ['bound', R.a]\nexcept NameError as e:\n"
                 "    r = ['unbound', type(e).__name__, str(e)]\n", "r"))
    return rows


# --- the binding CELL during the construction window (round 2) ---------------------------------
# CPython: a module name is a globals entry (`STORE_GLOBAL` writes it at any time), a captured local
# a cell `MAKE_CELL` creates empty at frame entry (`STORE_DEREF` writes it at any time); the
# definition's own store is last (`codegen_class` / `codegen_function`). So user code running inside
# the window -- a decorator, a helper the class body calls, a default -- can WRITE the name (the
# write stays visible if a later step raises, and the final store overwrites it on success) and a
# READ before the first store raises NameError (`_PyEval_FormatExcCheckArg` / `_PyEval_FormatExcUnbound`).
CELL_SETUP = '''def peek(f):
    try:
        v = f()
    except NameError as e:
        return ['unbound', type(e).__name__, str(e)]
    if isinstance(v, (int, str)) or v is None:
        return ['value', v]
    try:
        return ['obj', v.__name__]
    except AttributeError:
        return ['obj', None]
'''
CELL_SCOPES = ["module_top", "module_try", "function", "function_try", "function_global", "classbody"]
CELL_KINDS = ["class", "def", "async"]
CELL_ACTIONS = ["write", "read", "write_read", "plain_read"]
# where the window's user code sits: a decorator (count 1, or 2 with the writer at the bottom /
# the top), or a helper called by the class body / by the def's default (no decorator)
CELL_SITES = ["dec1", "dec2_bottom", "dec2_top", "helper"]


def cell_writer(fname, decl, name, action, outcome, as_decorator):
    """A def `fname` that runs inside the window: reads / writes `name`, then returns or raises."""
    lines = [f"def {fname}({'obj' if as_decorator else ''}):"]
    if decl and action != "plain_read":
        lines.append(f"    {decl} {name}")
    if action in ("read", "write_read", "plain_read"):
        lines.append(f"    log.append(['sees', peek(lambda: {name})])")
    if action in ("write", "write_read"):
        lines.append(f"    {name} = 42")
    if action == "write_read":
        lines.append(f"    log.append(['sees', peek(lambda: {name})])")
    lines.append(f"    log.append('{fname}')")
    if outcome == "raise":
        lines.append(f"    raise ValueError('{fname}')")
    lines.append("    return obj" if as_decorator else "    return 0")
    return lines


def cell_stmt(kind, site, name):
    decs = []
    if site == "dec1":
        decs = ["@w"]
    elif site == "dec2_bottom":
        decs = ["@wrap_ok('top')", "@w"]
    elif site == "dec2_top":
        decs = ["@w", "@wrap_ok('bottom')"]
    if kind == "class":
        body = ["    ident = 'class'"] + (["    h = w()"] if site == "helper" else [])
        return decs + [f"class {name}:"] + body
    head = "async def" if kind == "async" else "def"
    dflt = "w()" if site == "helper" else "0"
    return decs + [f"{head} {name}(k={dflt}):", "    return k"]


def cell_case(scope, kind, site, action, outcome, prior):
    name = "C" if kind == "class" else "g"
    as_dec = site != "helper"
    stmt = cell_stmt(kind, site, name)
    pre = [f"{name} = 'before'"] if prior == "before" else []
    # (observed through a nested def, not a lambda at this scope's top level: the lambda arm of the census
    # would otherwise hoist the name for every row and mask the def-body arm; the lambda arm has rows below)
    obs = ["def obs_f():", f"    return peek(lambda: {name})", "obs_ = obs_f()"]
    caught = ["try:"] + indent(stmt, 4) + ["except ValueError as e:", "    log.append('VE:' + str(e))"]
    if scope in ("module_top", "module_try"):
        w = cell_writer("w", "global", name, action, outcome, as_dec)
        body = stmt if scope == "module_top" else caught
        return "\n".join(w + pre + body + obs), "[log, obs_]"
    if scope in ("function", "function_try"):
        # the writer's `nonlocal` names `run`'s local, which the statement binds (an empty cell
        # until then, as in CPython)
        w = indent(cell_writer("w", "nonlocal", name, action, outcome, as_dec), 4)
        body = stmt if scope == "function" else caught
        fn = ["def run():"] + indent(pre, 4) + w + indent(body + obs, 4) + ["    return [log, obs_]"]
        return "\n".join(fn), "run()"
    if scope == "function_global":
        # the writer's `global` names the MODULE binding: the function's own local is a different one
        w = cell_writer("w", "global", name, action, outcome, as_dec)
        fn = ["def run():"] + indent(pre + caught + obs, 4) + ["    return [log, obs_]"]
        mod = ["def obs_mf():", f"    return peek(lambda: {name})", "obs_m = obs_mf()"]
        return "\n".join(w + fn + ["r_ = run()"] + mod), "[r_, obs_m]"
    if scope == "classbody":
        # the definition is a class attribute; the writer's `global` names the module binding
        w = cell_writer("w", "global", name, action, outcome, as_dec)
        holder = ["try:", "    class Holder:"] + indent(pre + stmt, 8) + \
            ["except ValueError as e:", "    log.append('VE:' + str(e))",
             "def obs_af():", f"    return peek(lambda: Holder.{name})", "obs_a = obs_af()",
             "def obs_mf():", f"    return peek(lambda: {name})", "obs_m = obs_mf()"]
        return "\n".join(w + holder), "[log, obs_a, obs_m]"
    raise ValueError(scope)


def cell_rows():
    rows = []
    for scope in CELL_SCOPES:
        for kind in CELL_KINDS:
            for site in CELL_SITES:
                for action in CELL_ACTIONS:
                    for outcome in ["ok", "raise"]:
                        # an uncaught raise at the top level / in `run` ends the program: only the
                        # `try` scopes (and the class body, caught around Holder) take a raising writer
                        if outcome == "raise" and scope in ("module_top", "function"):
                            continue
                        for prior in PRIORS:
                            setup, expr = cell_case(scope, kind, site, action, outcome, prior)
                            rid = f"n623b_cell_{scope}_{kind}_{site}_{action}_{outcome}_{prior}"
                            rows.append((rid, CELL_SETUP + setup, expr))
    # dominance: module code created AFTER a depth-0 definition runs only once its store succeeded; code
    # created before it (the decorator, an earlier helper) can run inside the window; a later `del` (or a
    # failed definition inside `try`) makes the name unbound again for every reader
    for kind in ("class", "def"):
        n = "Kd" if kind == "class" else "g"   # (not `C`: the observer program binds that name)
        stmt = (f"@w\nclass {n}:\n    pass\n" if kind == "class" else f"@w\ndef {n}():\n    return 1\n")
        wdef = f"def w(o):\n    global {n}\n    log.append(peek(lambda: {n}))\n    {n} = 42\n    return o\n"
        early = f"def early():\n    return peek(lambda: {n})\n"
        later = f"def later():\n    return peek(lambda: {n})\n"
        rows.append((f"n623b_dom_{kind}_readers", CELL_SETUP + early + wdef + stmt + later,
                     "[log, early(), later()]"))
        # (observed inside the setup, then rebound: the JS lanes' observer reads every user class name
        # after the setup -- `_SJ_TYPES` -- so the name must be bound again when the setup ends)
        rows.append((f"n623b_dom_{kind}_del_after", CELL_SETUP + early + wdef + stmt + later + f"del {n}\n" +
                     f"res_ = [log, early(), later()]\n{n} = 'rebound'\n", "res_"))
        rows.append((f"n623b_dom_{kind}_global_del", CELL_SETUP + wdef + stmt + later +
                     f"def drop():\n    global {n}\n    del {n}\ndrop()\n" +
                     f"res_ = [log, later()]\n{n} = 'rebound'\n", "res_"))
        bad = f"def bad(o):\n    global {n}\n    {n} = 42\n    raise ValueError('bad')\n"
        stmt_bad = stmt.replace("@w", "@bad")
        rows.append((f"n623b_dom_{kind}_failed_in_try", CELL_SETUP + bad + "try:\n" +
                     "".join("    " + ln + "\n" for ln in stmt_bad.splitlines()) +
                     "except ValueError:\n    pass\n" + later, "[log, later()]"))
        rows.append((f"n623b_dom_{kind}_loop_reader", CELL_SETUP + wdef + stmt +
                     f"def hot():\n    out = 0\n    for i in range(50):\n        out += 1 if {n} else 0\n    return out\n",
                     "[log, hot()]"))
    # a writer that runs BEFORE a definition whose window runs no user code (a plain class / an undecorated def):
    # the cell exists from scope entry, so the earlier write lands, and the definition's store then overwrites it
    rows.append(("n623b_prewrite_module",
                 "def f():\n    global Kp, gp\n    Kp = 1\n    gp = 1\nf()\nclass Kp:\n    pass\n"
                 "def gp():\n    return 2\n", "[Kp.__name__, gp()]"))
    rows.append(("n623b_prewrite_function",
                 "def run():\n    def f():\n        nonlocal Kp, gp\n        Kp = 1\n        gp = 1\n    f()\n"
                 "    class Kp:\n        pass\n    def gp():\n        return 2\n    return [Kp.__name__, gp()]\n",
                 "run()"))
    # the lambda arm alone: a LAMBDA decorator (no def body mentions the name) reads it during the window
    for kind, n, stmt in (("class", "Kl", "@look\nclass Kl:\n    pass\n"), ("def", "gl", "@look\ndef gl():\n    return 1\n")):
        rows.append((f"n623b_lambda_decorator_{kind}", CELL_SETUP +
                     f"look = lambda o: (log.append(peek(lambda: {n})), o)[1]\n" + stmt,
                     f"[log, {n}.__name__]"))
    # a decorator FACTORY: the name is mentioned only by a def nested inside a nested def (`@make()`)
    for kind, n, stmt in (("class", "Kf", "class Kf:\n    pass\n"), ("def", "gf", "def gf():\n    return 1\n")):
        fac = f"def make():\n    def w(o):\n        log.append(peek(lambda: {n}))\n        return o\n    return w\n"
        rows.append((f"n623b_factory_decorator_{kind}", CELL_SETUP + fac + "@make()\n" + stmt,
                     f"[log, {n}.__name__]"))
        body = "".join("    " + ln + "\n" for ln in (fac + "@make()\n" + stmt).splitlines())
        rows.append((f"n623b_factory_decorator_{kind}_function", CELL_SETUP + "def run():\n" + body +
                     f"    return [log, {n}.__name__]\n", "run()"))
    # the review's witness, verbatim
    rows.append(("n623b_review_witness",
                 "def deco(obj):\n    global C\n    C = 42\n    return obj\n\n@deco\nclass C:\n    pass\n",
                 "C.__name__"))
    return rows


# --- n623c: the name as a JS object key / property name, every construction shape ------------------
# The construction form writes the definition as the single property of an object literal keyed by the
# user name (named evaluation gives the JS `.name`). Spellings that are special to JS in SOME position:
# the object-literal prototype key; Object.prototype / Function.prototype members (an inherited property
# a lookup could find); class-body-special method names; JS reserved / strict-mode words that are legal
# Python identifiers; global value names; runtime-helper-looking and number-looking identifiers; non-ASCII.
KEY_SPELLINGS = [
    "__proto__", "constructor", "prototype", "toString", "hasOwnProperty", "valueOf", "isPrototypeOf",
    "propertyIsEnumerable", "toLocaleString", "__defineGetter__", "__lookupSetter__",
    "name", "length", "caller", "arguments", "call", "apply", "bind",
    "new", "function", "var", "let", "this", "typeof", "delete", "void", "switch", "default", "case",
    "enum", "static", "super", "const", "instanceof", "eval", "implements", "package",
    "undefined", "NaN", "Infinity", "Object", "Function", "Symbol",
    "_0", "_1e3", "_0x1F", "__", "é", "Ωmega",
]

# shape -> (setup with NAME, observed expression with NAME); `keep` / `tag` decorate, `run()` scopes
KEY_SETUP = ("def keep(o):\n    return o\n"
             "def tag(o):\n    try:\n        o.tagged = 1\n    except (AttributeError, TypeError):\n        pass\n"
             "    return o\n")
# (a function's `__qualname__` is not observed: it is None for every compiled function on main and head,
# a separate gap -- backlog; a class's is stamped by the emitter and is observed)
_DEF_OBS = "[NAME.__name__, NAME()]"
_CLS_OBS = "[NAME.__name__, NAME.__qualname__, type(NAME()).__name__, NAME.v]"
KEY_SHAPES = {
    "def_plain": ("def NAME():\n    return 1\n", _DEF_OBS),
    "def_deco": ("@keep\ndef NAME():\n    return 1\n", _DEF_OBS),
    "def_deco2": ("@keep\n@tag\ndef NAME():\n    return 1\n", _DEF_OBS + " + [NAME.tagged]"),
    "def_async_deco": ("@keep\nasync def NAME():\n    return 1\n", "[NAME.__name__]"),
    "def_gen_deco": ("@keep\ndef NAME():\n    yield 1\n", "[NAME.__name__, list(NAME())]"),
    "def_redef_deco": ("def NAME():\n    return 0\n@keep\ndef NAME():\n    return 1\n", _DEF_OBS),
    "def_recursive_deco": ("@keep\ndef NAME(n=2):\n    return 0 if n == 0 else 1 + NAME(n - 1)\n", _DEF_OBS),
    "class_plain": ("class NAME:\n    v = 1\n", _CLS_OBS),
    "class_deco": ("@keep\nclass NAME:\n    v = 1\n", _CLS_OBS),
    "class_deco_exc": ("@keep\nclass NAME(ValueError):\n    v = 1\n",
                       "[NAME.__name__, NAME.__qualname__, type(NAME()).__name__, NAME.v, repr(NAME('x'))]"),
    "class_redef_deco": ("class NAME:\n    v = 0\n@keep\nclass NAME:\n    v = 1\n", _CLS_OBS),
    "def_nested_deco": ("def run():\n    @keep\n    def NAME():\n        return 1\n    return " + _DEF_OBS + "\n",
                        "run()"),
    "def_nested_plain": ("def run():\n    def NAME():\n        return 1\n    return " + _DEF_OBS + "\n", "run()"),
    "class_nested_deco": ("def run():\n    @keep\n    class NAME:\n        v = 1\n    return " + _CLS_OBS + "\n",
                          "run()"),
    "def_global_deco": ("def run():\n    global NAME\n    @keep\n    def NAME():\n        return 1\nrun()\n", _DEF_OBS),
    "class_global_deco": ("def run():\n    global NAME\n    @keep\n    class NAME:\n        v = 1\nrun()\n", _CLS_OBS),
    "def_nonlocal_deco": ("def run():\n    NAME = None\n    def inner():\n        nonlocal NAME\n        @keep\n"
                          "        def NAME():\n            return 1\n    inner()\n    return " + _DEF_OBS + "\n",
                          "run()"),
    "class_in_class_deco": ("class Holder:\n    @keep\n    class NAME:\n        v = 1\n",
                            "[Holder.NAME.__name__, Holder.NAME.__qualname__, Holder.NAME.v]"),
    "method_plain": ("class Holder:\n    def NAME(self):\n        return 1\n",
                     "[Holder.NAME.__name__, Holder().NAME()]"),
}


# Cells and lanes NOT generated, each a pre-existing PROCESS failure on main and on head (a pin never declares one):
# the program does not run, so it observes nothing about the key. Their main / head / CPython records are kept with
# the round's evidence (`plans/n623c_records/excluded/`, generator `plans/n623c_tools/excluded_gen.py`).
#  * a module- or global-scope DEF / CLASS binding of a JS host global the emitted code reads: `Object` (both lanes:
#    `Object.is` / `Object.defineProperty` in the emitted module) and `Function` / `Symbol` (the `run` lane only: the
#    inline runtime in the same module reads `Function.prototype.bind` / `Symbol.for`); the user binding shadows it
#    (backlog). A class attribute or a method of that spelling, and a function-local binding, run: generated;
#  * a class attribute named after an own property of every JS function (`length`, `name`, `prototype`,
#    `arguments`, `caller`): stored on the class function, read-only or poisoned (backlog).
KEY_HOST_GLOBALS = ("Object", "Function", "Symbol")
KEY_FUNCTION_OWN = ("length", "name", "prototype", "arguments", "caller")
KEY_BINDING_SHAPES_LOCAL = ("def_nested_deco", "def_nested_plain", "class_nested_deco", "def_nonlocal_deco",
                            "class_in_class_deco", "method_plain")
LANES = ("compile", "run")


def key_excluded_lanes(shape, spelling):
    """(lanes not generated, reason) -- `((), None)` for a cell generated on both lanes."""
    if spelling in KEY_FUNCTION_OWN and shape == "class_in_class_deco":
        return LANES, "function-own-property-attribute"
    if spelling in KEY_HOST_GLOBALS and shape not in KEY_BINDING_SHAPES_LOCAL:
        return (LANES if spelling == "Object" else ("run",)), "host-global-shadow"
    return (), None


def key_cells(excluded=False):
    """(id, shape, spelling, setup, expr, lanes): the generated lanes of each cell, or (`excluded`) the others."""
    for spelling in KEY_SPELLINGS:
        sid = spelling.encode("ascii", "backslashreplace").decode().replace("\\", "u")
        for shape, (setup, expr) in KEY_SHAPES.items():
            off, _why = key_excluded_lanes(shape, spelling)
            lanes = tuple(ln for ln in LANES if (ln in off) == excluded)
            if lanes:
                yield f"n623c_key_{shape}_{sid}", shape, spelling, setup, expr, lanes


def key_rows():
    rows = []
    for rid, shape, spelling, setup, expr, lanes in key_cells():
        rows.append((rid, KEY_SETUP + setup.replace("NAME", spelling), expr.replace("NAME", spelling), lanes))
    # the other object-literal key sites the authority renders: a dict-literal string key, a keyword argument
    rows.append(("n623c_site_dict_literal", "d = {'__proto__': 2, 'constructor': 3}\n",
                 "[list(d), d['__proto__'], len(d), type(d).__name__]", LANES))
    rows.append(("n623c_site_kwargs", "def kw(**k):\n    return k\nk = kw(__proto__=1, toString=2)\n",
                 "[sorted(k), k['__proto__'], len(k)]", LANES))
    # the review's witness, verbatim
    rows.append(("n623c_review_witness",
                 "def keep(f):\n    return f\n\n@keep\ndef __proto__():\n    return 1\n",
                 "__proto__.__name__", LANES))
    return rows


# --- round 4 (n623d): the dataclass `toDict()` key site, every special spelling x every arm -----------------
# CPython `dataclasses.asdict` (`_asdict_inner`: one `(f.name, value)` pair per field, a nested dataclass and a list
# of them recursing) is what the emitted `toDict()` mirrors. CPython has no `toDict` and the build does not lower
# `asdict` (a separate gap), so each row reads `q.toDict() if hasattr(q, 'toDict') else asdict(q)`: the build's
# `toDict` against CPython's `asdict`. Observed: the KEYS (every spelling), the number of entries, and the value of
# every entry except a field named `__proto__` (whose STORE `this.__proto__ = v` is a separate, pre-existing
# property-access mechanism; the key is this site's). Arms (`emit.rs` `toDict`): a plain field, a nested dataclass
# field, a list-of-dataclass field, a list-of-int field; and the keyword-object construction `D(NAME=..)`, whose
# destructuring pattern key goes through the same authority. Every positional construction passes both fields: a
# LONE object argument is read as a keyword object by the generated constructor (a separate, pre-existing heuristic).
TODICT_SETUP = ("from dataclasses import dataclass, asdict\n"
                "def dd(o):\n    return o.toDict() if hasattr(o, 'toDict') else asdict(o)\n"
                "def cd(cls, o):\n    return cls.toDict(o) if hasattr(cls, 'toDict') else asdict(o)\n"
                "def seen(d):\n    return [sorted(d), len(d), [d[k] for k in sorted(d) if k != '__proto__']]\n"
                "@dataclass\nclass In:\n    a: int = 1\n")
TODICT_SHAPES = {
    "plain": ("@dataclass\nclass D:\n    NAME: int\n    other: int = 9\nq = D(7, 8)\n", "seen(dd(q))"),
    "nested": ("@dataclass\nclass D:\n    NAME: In\n    other: int = 9\nq = D(In(5), 8)\n", "seen(dd(q))"),
    "list_nested": ("@dataclass\nclass D:\n    NAME: list[In]\n    other: int = 9\nq = D([In(6), In(7)], 8)\n",
                    "seen(dd(q))"),
    "list_int": ("@dataclass\nclass D:\n    NAME: list[int]\n    other: int = 9\nq = D([1, 2], 8)\n", "seen(dd(q))"),
    # the same arms through the class (`D.toDict(q)`): for a field named `__proto__` the instance's own `toDict`
    # is unreachable (the field's store reparents the instance, B-9), the class's method still renders the key
    "plain_cls": ("@dataclass\nclass D:\n    NAME: int\n    other: int = 9\nq = D(7, 8)\n", "seen(cd(D, q))"),
    "nested_cls": ("@dataclass\nclass D:\n    NAME: In\n    other: int = 9\nq = D(In(5), 8)\n", "seen(cd(D, q))"),
    "list_nested_cls": ("@dataclass\nclass D:\n    NAME: list[In]\n    other: int = 9\nq = D([In(6), In(7)], 8)\n",
                        "seen(cd(D, q))"),
    "list_int_cls": ("@dataclass\nclass D:\n    NAME: list[int]\n    other: int = 9\nq = D([1, 2], 8)\n",
                     "seen(cd(D, q))"),
    "kwargs": ("@dataclass\nclass D:\n    NAME: int\n    other: int = 9\nq = D(NAME=7, other=8)\n",
               "seen(dd(q)) + [q.other]"),
}


def todict_cells():
    for spelling in KEY_SPELLINGS:
        sid = spelling.encode("ascii", "backslashreplace").decode().replace("\\", "u")
        for shape, (setup, expr) in TODICT_SHAPES.items():
            yield f"n623d_todict_{shape}_{sid}", shape, spelling, setup, expr


def todict_rows():
    rows = [(rid, TODICT_SETUP + setup.replace("NAME", spelling), expr, LANES)
            for rid, _shape, spelling, setup, expr in todict_cells()]
    # the review's witness through the shipped path (`toDict()` of a dataclass with a `__proto__` field)
    rows.append(("n623d_review_witness",
                 "from dataclasses import dataclass, asdict\n@dataclass\nclass Q:\n    __proto__: int\n    v: int\n"
                 "q = Q(3, 4)\nd = q.toDict() if hasattr(q, 'toDict') else asdict(q)\n",
                 "[sorted(d), len(d)]", LANES))
    return rows


def cases():
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    rows = [(rid, setup, expr, LANES) for rid, setup, expr in matrix_rows() + observe_rows() + cell_rows()]
    for rid, setup, expr, lanes in rows + key_rows() + todict_rows():
        yield diffkit.case(rid, expr, setup=SETUP + setup, lanes=lanes, label=rid,
                           pins={ln: p for ln, p in pins.get(rid, {}).items() if ln in lanes})
