"""jsc1: the generated edge sweep for the JS-codegen / JS-runtime fidelity cluster.

One corpus per root, `tests/differential/corpus.d/jsc1_r<n>.json`, every row a differential cell through the SHIPPED
compile path (`tests/differential/run.mjs`, CPython 3.14.7 the oracle). Each root crosses, per cloud_rules.md:

  * the SURFACE by CPython introspection (`dir(dict)` for the method twins, `inspect.signature` where a signature
    exists, the builtin exception tree from `BaseException.__subclasses__()`, ...), never a hand-kept list;
  * the EDGE-VALUE catalogue (`VALUES` below: 0, -0.0, 2**53, 2**63-1, a bigint, inf/nan both signs, True/False,
    subclass instances, objects with `__index__`/`__float__`/`__int__`/`__eq__`/`__hash__`, '' / non-BMP / a lone
    surrogate / NUL / combining marks, b'', None, empty and 1-element containers);
  * the ACCESS PATHS (literal, variable, parameter, container element, attribute, class / instance / subclass /
    super(), getattr / hasattr / dir, a nested or decorated function, a class body, a comprehension, keywords, a
    starred call);
  * the OBSERVABLES (value, type(), repr, ==, hash, is, the exception TYPE and MESSAGE, the sign of zero / NaN).

Every exception arm is pinned as `Type: message` through `_k`, so a wrong error KIND or TEXT is as RED as a wrong
value; the sign of a zero / NaN through `_sg`. Every row is executed under CPython here first (a row that fails under
CPython is a generator bug, not a pin). R3 / R4 run on the shared toolkit (round 3): the same rows are the DIFFKIT
generator `tests/differential/generators/jsc1_r34.py` (both lanes, the exact judge, main vs head on the union of ids,
whole-function coverage over the toolkit's diff-derived inventory (`diffkit coverage --diff-base`), the mutant table
`generators/jsc1_r34.mutants.json`); the branch-local runners are deleted.

A module, not a script (round 5: the branch adds no entrypoint; `scripts/gate_registry.py` R3). Authoring:

    python3.14 -c "import sys; sys.path.insert(0, 'tests/differential'); import gen_jsc1_sweep as G; sys.exit(G.main(sys.argv[1:]))" [--only r1,r2] [--check]
    ... G.main(['--triage', '<pyths-binary>', '<case-id|issue#>', ...])
"""
import argparse
import inspect
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "corpus.d"

K = (
    "import math\n"
    "def _k(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "def _sg(x):\n"
    "    return repr(x) + ('-' if math.copysign(1.0, x) < 0 else '+') if isinstance(x, float) else repr(x)\n"
    "import re\n"
    "def _n(v):\n"
    "    return re.sub(r' at 0x[0-9a-fA-F]+', ' at 0x', repr(v))\n"
    "def _t(f):\n"
    "    try:\n"
    "        r = f()\n"
    "        return (type(r).__name__, repr(r))\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
)

# ---- the edge-value catalogue (cloud_rules.md), as source text --------------------------------------------------
VALUES = {
    "zero": "0", "negzero": "-0.0", "fzero": "0.0", "one": "1", "neg1": "-1", "p53": "2**53", "p53p1": "2**53+1",
    "i63": "2**63-1", "ni63": "-2**63", "big": "10**30", "half": "0.5", "nhalf": "-0.5", "e300": "1e300",
    "tiny": "5e-324", "inf": "float('inf')", "ninf": "float('-inf')", "nan": "float('nan')", "nnan": "-float('nan')",
    "true": "True", "false": "False", "isub": "IntSub(7)", "fsub": "FloatSub(2.5)", "ssub": "StrSub('ab')",
    "bsub": "BytesSub(b'xy')", "lsub": "ListSub([1])", "dsub": "DictSub({1: 2})", "oidx": "HasIndex()",
    "ofloat": "HasFloat()", "oint": "HasInt()", "oeq": "HasEq()", "ohashnone": "HashNone()", "empty_s": "''",
    "a": "'a'", "astral": "'\\U0001F600'", "lone": "'\\ud800'", "nul": "'\\x00'", "combining": "'e\\u0301'",
    "empty_b": "b''", "none": "None", "empty_l": "[]", "one_l": "[1]", "empty_d": "{}", "one_t": "(1,)",
}
VALUE_CLASSES = (
    "class IntSub(int): pass\n"
    "class FloatSub(float): pass\n"
    "class StrSub(str): pass\n"
    "class BytesSub(bytes): pass\n"
    "class ListSub(list): pass\n"
    "class DictSub(dict): pass\n"
    "class HasIndex:\n    def __index__(self): return 3\n"
    "class HasFloat:\n    def __float__(self): return 2.5\n"
    "class HasInt:\n    def __int__(self): return 4\n"
    "class HasEq:\n    def __eq__(self, o): return True\n    def __hash__(self): return 1\n"
    "class HashNone:\n    __hash__ = None\n"
)

ROWS = {}  # corpus name -> list of rows
NOTES = []  # backlog notes printed at the end


# jsc1s (salvage round): the rows rounds 4-5 declared exact
# because the awaited / stored call was armed as the callee's first send. Nothing decides a sender at a call any
# more, so in these rows the cells of a FIRST segment that runs inside a handler are main's again: pinned, with the
# reason, to the exact head observation (an XPASS the day the send is bound to its receiver).
JSC1S_FIRST_SEGMENT = (
    "jsc1s: nothing decides a sender at a call, so the "
    "FIRST segment of a native coroutine reached by `await f()` / a stored call / `asyncio.run(f())` inside a handler "
    "runs unsent: an exception raised and caught there has no `__context__` and a bare `raise` there is `RuntimeError: "
    "No active exception to reraise` (CPython: the awaiting frame's handled exception; main: None and a NameError)")
JSC1S_FIRST_SEGMENT_ROWS = re.compile(
    r"^(r3d_send_agen_chain_\w+|r3d_send_\w+_(first|after)_exact|r3d_send_\w+_orders|r3e_await_forms_exact"
    r"|r3e_module_handler_after_run|r3e_route_coro_(?!server_action_)\w+_exact|r3e_stored_regions_exact)$")
# (`r3e_route_coro_server_action_exact` stays exact: a host-facing activation never had a sender at its call)


# jsc1s: the call lowering is main's again, so a
# dynamic callee that is not a Name of a module defining `__call__` -- a Subscript / Call / walrus callee, `getattr(h,
# 'c')(..)` -- is the raw JS call: a class value raises the engine's loud "Class constructor X cannot be invoked
# without 'new'", a `__call__` instance / a non-callable the engine's "is not a function" (main, cell for cell).
JSC1S_RAW_CALL = (
    "jsc1s: the call lowering is main's -- a Subscript / Call / walrus callee is "
    "the raw JS call, so a class value raises the engine's loud `TypeError: Class constructor X cannot be invoked "
    "without 'new'` and a `__call__` instance / non-callable its `... is not a function` (#540 / #604 owed: a call "
    "authority with a scalar argument transport)")
JSC1S_RAW_CALL_ROWS = re.compile(
    r"^r1_call_(bts|callobj|cls|clsval|dct|exc|five|fl|isub|keyerror|lst|nested|none|obj|s|sub|tru|tup|valueerror)"
    r"_(attr|callres|elem|walrus)$|^r1_call_(bool|dict|list|set|tuple)_(callres|elem)$")


# The exception model (per-activation handled-exception state, implicit chaining, the sender of a native coroutine)
# changed what many pinned rows observe. `generators/jsc1_exception_model.json` holds, as data:
#   exact    rows that carried a pin and now equal CPython on every lane: the pin is dropped, whatever set it;
#   refused  rows where a coroutine nothing has awaited yet reads the handled exception (or an exception field):
#            the unsent-coroutine refusal (docs/known-limitations.md "Handled exceptions and an eager start").
# A row listed `exact` that differs again fails as any unpinned row does; a pinned row that equals CPython is an
# XPASS: the list cannot go stale in either direction.
UNSENT_REFUSED = (
    "a native coroutine that nothing has awaited yet reads the handled exception (`sys.exception()` / "
    "`sys.exc_info()` / a bare `raise` with none of its own) or an exception's `__context__` / `__cause__`: refused "
    "(docs/known-limitations.md, \"Handled exceptions and an eager start\"; CPython runs that code when the coroutine "
    "is first awaited, under the awaiting frame's handled exception)")


def _exception_model(kind):
    if "excmodel" not in _KNOWN_CACHE:
        f = HERE / "generators" / "jsc1_exception_model.json"
        _KNOWN_CACHE["excmodel"] = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    return set(_KNOWN_CACHE["excmodel"].get(kind, []))


def row(corpus, rid, setup, expr, xfail=None):
    r = {"id": f"jsc1_{rid}", "_setup": K + setup, "expr": expr}
    if f"jsc1_{rid}" in _exception_model("exact"):
        ROWS.setdefault(corpus, []).append(r)
        return
    if f"jsc1_{rid}" in _exception_model("refused"):
        xfail = UNSENT_REFUSED
    if xfail is None and JSC1S_FIRST_SEGMENT_ROWS.match(rid):
        xfail = JSC1S_FIRST_SEGMENT
    if xfail is None and JSC1S_RAW_CALL_ROWS.match(rid):
        xfail = JSC1S_RAW_CALL
    if xfail is None and f"jsc1_{rid}" in _known("pre"):
        xfail = CAT_PRE  # (data: the row's whole observation is the merge base's; `generators/jsc1_r12.known.json`)
    if xfail is None and f"jsc1_{rid}" in _known("both"):
        xfail = CAT_BOTH  # (data: the merge base's row is not equal to CPython's either)
    if xfail is None and f"jsc1_{rid}" in _no_implicit_chaining():
        xfail = NO_IMPLICIT_CHAINING  # (data: `generators/jsc1_no_implicit_chaining.json`)
    if xfail is not None:
        r["_xfail"] = xfail  # a pinned known divergence (MANIFEST `xfails`): the row runs and must still differ
    ROWS.setdefault(corpus, []).append(r)


# =================================================================================================================
# R1: the dynamic call and attribute authority (#540 #604 #572 #541 __bool__)
# =================================================================================================================
def gen_r1():
    c = "jsc1_r1.json"
    # ---- (a) a class (or any callable / non-callable) reached as a VALUE, called through every path -------------
    callee_setup = VALUE_CLASSES + (
        "from collections import namedtuple\n"
        "class U:\n"
        "    def __init__(self, v=0, *rest, k=None): self.v = v; self.rest = rest; self.k = k\n"
        "    def __repr__(self): return 'U(%r, %r, %r)' % (self.v, self.rest, self.k)\n"
        "class Sub(U): pass\n"
        "class E(Exception): pass\n"
        "class Call:\n"
        "    def __call__(self, *a, **kw): return ('called', a, kw)\n"
        "class Nested:\n"
        "    class Inner:\n"
        "        def __init__(self, *a): self.a = a\n"
        "        def __repr__(self): return 'Inner%r' % (self.a,)\n"
        "def f(*a, **kw): return ('f', a, kw)\n"
        "lam = lambda *a, **kw: ('lam', a, kw)\n"
        "NT = namedtuple('NT', 'a b')\n"
        "bm = U(7).__repr__\n"
        "ARGS = [(), (1,), (1, 2), (1, 2, 3), (1, 2, 3, 4)]\n"
    )
    # the callee catalogue: Python classes (compiled, nested, exception, namedtuple, builtin types), functions
    # (def, lambda, bound method, a __call__ instance), and the non-callables of the value catalogue
    callees = {
        "cls": "U", "sub": "Sub", "exc": "E", "nested": "Nested.Inner", "int": "int", "str": "str",
        "list": "list", "dict": "dict", "float": "float", "bool": "bool", "tuple": "tuple", "set": "set",
        # (the namedtuple class `NT` is R5's row: its constructor binds through the stdlib binder, P style `NT.__new__`)
        "bytes": "bytes", "type": "type", "valueerror": "ValueError", "keyerror": "KeyError", "def": "f",
        "lam": "lam", "bm": "bm", "callobj": "Call()", "none": "None", "five": "5", "fl": "2.5", "s": "'s'",
        "lst": "[1]", "dct": "{}", "tup": "(1,)", "bts": "b''", "tru": "True", "obj": "object()", "isub": "IntSub(7)",
        "clsval": "type(U(1))",
    }
    # every access path that reaches the call site, as a function of the callee source `C`
    paths = {
        "var": "v = {C}\nres = [_k(lambda a=a: v(*a)) for a in ARGS] + [_k(lambda: v(1, k=2)), _k(lambda: v(*[1, 2])), _t(lambda: v(1))]",
        "param": "def p(c, a): return c(*a)\nres = [_k(lambda a=a: p({C}, a)) for a in ARGS] + [_k(lambda: (lambda c: c(1, k=2))({C})), _t(lambda: p({C}, (1,)))]",
        "param1": "def p1(c): return c(1)\ndef p0(c): return c()\ndef p2(c): return c(1, 2)\ndef p3(c): return c(1, 2, 3)\nres = [_k(lambda: p0({C})), _k(lambda: p1({C})), _k(lambda: p2({C})), _k(lambda: p3({C}))]",
        "elem": "xs = [{C}]\nd = {{'c': {C}}}\nt = ({C},)\nres = [_k(lambda: xs[0](1)), _k(lambda: d['c'](1, 2)), _k(lambda: t[0]()), _k(lambda: xs[0](*[1])), _k(lambda: d['c'](1, k=2))]",
        "attr": "class H: pass\nh = H()\nh.c = {C}\nres = [_k(lambda: h.c(1)), _k(lambda: h.c()), _k(lambda: h.c(1, k=2)), _k(lambda: getattr(h, 'c')(1))]",
        "callres": "def g(): return {C}\nres = [_k(lambda: g()(1)), _k(lambda: g()()), _k(lambda: g()(*[1, 2])), _k(lambda: g()(1, k=2)), _k(lambda: g()(1, 2, 3, 4))]",
        "default": "def q(c={C}): return c(1)\nres = [_k(lambda: q()), _k(lambda: (lambda c={C}: c(2))())]",
        "comp": "res = [_k(lambda c=c: c(1)) for c in [{C}, {C}]] + _k(lambda: [c(1) for c in [{C}]]).split('\\n')",
        "closure": "def outer():\n    c = {C}\n    def inner(): return c(1)\n    return inner()\nres = [_k(outer)]",
        "forvar": "res = []\nfor c in [{C}]:\n    res.append(_k(lambda: c(1)))\n    res.append(_k(lambda: c()))",
        "walrus": "def wf():\n    v = (w := {C})\n    return [_k(lambda: v(1)), _k(lambda: w(2)), _k(lambda: (w := {C})(3))]\nres = wf()",
        "raise": "def r(c): raise c(1)\ndef r0(c): raise c\nres = [_k(lambda: r({C})), _k(lambda: r0({C}))]",
        "callable": "v = {C}\nres = [callable(v), _t(lambda: v(1)), isinstance(v, type)]",
    }
    for cn, C in callees.items():
        for pn, body in paths.items():
            row(c, f"r1_call_{cn}_{pn}", callee_setup + body.replace("{C}", C).replace("{{", "{").replace("}}", "}") + "\n", "res")

    # ---- (b) a dict's attribute namespace is its method twins only (#572) ------------------------------------
    dict_setup = VALUE_CLASSES + (
        "def g(*a): return ('g', a)\n"
        "class D(dict): pass\n"
        "class D2(dict):\n    def foo(self): return 'own'\n"
    )
    makers = {
        "literal": "{}", "ctor": "dict()", "kwctor": "dict(a=1)", "nonempty": "{'x': 1}", "fromlist": "dict([('x', 1)])",
        "sub": "D()", "sub_own": "D2()", "copy": "{'x': 1}.copy()", "comp": "{k: 1 for k in 'x'}",
    }
    # (`__class__` is left out: dir() of a builtin value omits it on main -- a pre-existing dir() gap, backlog)
    names = sorted(n for n in dir(dict) if not n.startswith("_")) + ["foo", "__len__", "__getitem__"]
    for mn, M in makers.items():
        for n in names:
            body = (
                f"d = {M}\n"
                f"d[{n!r}] = g\n"
                f"res = [_n(_k(lambda: d.{n}(*['z'] * 2))), _n(_k(lambda: d.{n}())), _n(_k(lambda: getattr(d, {n!r})(*['z'] * 2))), hasattr(d, {n!r}),"
                f" {n!r} in dir(d), _n(_k(lambda: list(map(d.{n}, [{n!r}, 'q'])))) if {n!r} == 'get' else None,"
                f" _k(lambda: sorted([{n!r}, 'q'], key=d.{n})) if {n!r} == 'get' else None, _k(lambda: callable(d.{n}))]"
            )
            row(c, f"r1_dictns_{mn}_{n.strip('_')}", dict_setup + body, "res")
    # every dict PRODUCER holding a callable under a NON-method key (`foo`) and under a method name: the namespace is
    # still the dict's (R1's any-callable brand rule, at every producer: write, literal, comprehension, copy, deepcopy,
    # update, |, **, dict(), fromkeys, vars, _asdict)
    prod_setup = dict_setup + ("import copy\nfrom collections import namedtuple\nQ = namedtuple('Q', 'foo get')\n"
                               "class O:\n    def __init__(self):\n        self.foo = g\n")
    producers = {
        "write": "d = {}\nd['foo'] = g\n", "literal": "h = g\nd = {'foo': h}\n",
        "comp": "d = {k: g for k in ['foo']}\n", "copy": "d = {'foo': g}.copy()\n",
        "ccopy": "d = copy.copy({'foo': g})\n", "deepcopy": "d = copy.deepcopy({'foo': g})\n",
        "deepnested": "d = copy.deepcopy({'x': {'foo': g}})['x']\n", "update": "d = {}\nd.update(foo=g)\n",
        "ior": "d = {}\nd |= {'foo': g}\n", "star": "d = {**{'foo': g}}\n", "dictkw": "d = dict(foo=g)\n",
        "fromkeys": "d = dict.fromkeys(['foo'], g)\n", "vars": "d = vars(O())\n", "asdict": "d = Q(g, 1)._asdict()\n",
        "setdefault": "d = {}\nd.setdefault('foo', g)\n",
    }
    for pn, P in producers.items():
        row(c, f"r1_dictns_producer_{pn}", prod_setup + P +
            "res = [_k(lambda: d.foo()), hasattr(d, 'foo'), 'foo' in dir(d), _n(_k(lambda: d.get('zz', 5))), _k(lambda: getattr(d, 'foo')),"
            " _n(_k(lambda: d['foo'](1))), sorted(d), _k(lambda: d.copy().foo)]\n", "res")
    # `fromkeys` read through an instance is the TYPE's classmethod (bound to dict, == the type's)
    for mn, M in makers.items():
        row(c, f"r1_dictns_{mn}_fromkeys_cm", dict_setup + f"d = {M}\nB = type(d)\n"
            "res = [d.fromkeys == B.fromkeys, d.fromkeys.__self__ is B, d.fromkeys == dict.fromkeys, getattr(d, 'fromkeys').__self__ is B,"
            " type(d.fromkeys('ab')).__name__, d.fromkeys('ab', 0), _k(lambda: d.fromkeys()), callable(d.fromkeys)]\n", "res")
    # the value read of a bound twin keeps the dict: `v = d.get; d['k'] = 1; v('k')`
    row(c, "r1_dictns_bound_live", dict_setup + "d = {}\nv = d.get\nd['k'] = 9\nres = [v('k'), v('zz', 5), v('zz')]\n", "res")

    # ---- (b2) a dict's slot dunders read as VALUES, twice: CPython's method-wrapper is equal iff the same slot and
    # the same receiver (descrobject.c wrapper_richcompare / wrapper_hash). Axes: every slot the runtime's dict arm
    # answers (read from its own table) x the dict representations and producers x the observables of a bound value.
    import re as _re
    _rt = (HERE.parent.parent / "runtime" / "src" / "runtime.js").read_text(encoding="utf-8")
    slot_names = sorted(_re.findall(r'"(__\w+__)"', _re.search(r"const __PY_DICT_SLOT_DUNDERS = new Set\(\[(.*?)\]\)", _rt, _re.S).group(1)))
    assert len(slot_names) >= 15 and "__len__" in slot_names, slot_names
    slot_makers = {
        "callable": "{'x': 1, 'get': g}", "shadow": "{'__len__': g, 'x': 1}", "pairs": "dict([('foo', g)])", "intkeys": "{1: g}",
        "lit": "{'x': 1}", "ctor": "dict(x=1)", "sub": "D()", "sub_own": "D2()",
    }
    for mn, M in slot_makers.items():
        for n in slot_names:
            other = slot_names[0] if n != slot_names[0] else slot_names[1]
            body = (f"d = {M}\ne = {M}\nm = d.{n}\n"
                    f"res = [_k(lambda: d.{n} == d.{n}), _k(lambda: d.{n} != d.{n}), _k(lambda: m == d.{n}), _k(lambda: d.{n} == e.{n}),"
                    f" _k(lambda: d.{n} == d.{other}), _k(lambda: len({{d.{n}, d.{other}, m}})), _k(lambda: len({{d.{n}: 1, d.{other}: 2}})),"
                    f" _k(lambda: hash(d.{n}) == hash(d.{n})), _k(lambda: hash(m) == hash(m)), _k(lambda: d.{n}.__name__),"
                    f" _k(lambda: d.{n}.__self__ is d), _k(lambda: d.{n}.__qualname__), _k(lambda: len({{d.{n}, d.{n}, m}})),"
                    f" _k(lambda: len({{d.{n}: 1, m: 2}})), _k(lambda: len({{d.{n}, e.{n}}})), _k(lambda: d.{n} is d.{n}), _k(lambda: m is m),"
                    f" _k(lambda: d.{n} in [m]), _k(lambda: [m].index(d.{n})), _k(lambda: callable(d.{n})), _k(lambda: getattr(d, {n!r}) == m)]")
            row(c, f"r1_dictslot_{mn}_{n.strip('_')}", dict_setup + body + "\n", "res")
    # the call through a stored slot value (arity as the wrapper reports it) and the receiver it keeps
    SUBMSG = ("a STORED bound `__getitem__` of a dict subclass called with no argument: CPython's bound method names the "
              "receiver's type (`D.__getitem__() takes exactly one argument (0 given)`), its call form `d.__getitem__()` "
              "names `dict`; the runtime reports the call form's text for both (a loud TypeError on both sides)")
    for mn in ("callable", "intkeys", "sub", "lit"):
        M = slot_makers[mn]
        row(c, f"r1_dictslot_{mn}_call", dict_setup + f"d = {M}\nm = d.__len__\ngi = d.__getitem__\nco = d.__contains__\n"
            "n0 = m()\nd['zz'] = 5\n"
            "res = [n0, m(), _k(lambda: gi('zz')), _k(lambda: gi('nope')), co('zz'), co('nope'), _k(lambda: m(1)), _k(lambda: gi()),"
            " _k(lambda: d.__setitem__('k', 2)), d['k'], _k(lambda: d.__delitem__('k')), 'k' in d, _k(lambda: sorted(map(str, d.__iter__()))),"
            " _k(lambda: d.__eq__(dict(d))), _k(lambda: d.__ne__(dict(d))), _k(lambda: gi(1, 2)), _k(lambda: co(1, 2))]\n",
            "res", xfail=SUBMSG if mn == "sub" else None)
        row(c, f"r1_dictslot_{mn}_arity_text", dict_setup + f"d = {M}\n"
            "res = [_k(lambda: d.__reversed__(1)), _k(lambda: d.__eq__()), _k(lambda: d.__format__())]\n", "res",
            xfail="the TEXT of the arity TypeError of three misused dict dunders (`__reversed__` with an argument, `__eq__` / `__format__` "
                  "with none) is the other descriptor kind's (CPython: `dict.__reversed__() takes no arguments (1 given)`, `expected 1 "
                  "argument, got 0`, `object.__format__() takes exactly one argument (0 given)`): a TypeError on both sides")
    # a bound value's object model beyond `==` / hash (its type, repr, doc): a bound builtin method is a JS function
    row(c, "r1_dictslot_objmodel", dict_setup + "d = {'x': 1, 'get': g}\n"
        "res = [type(d.__len__).__name__, _n(repr(d.__len__)), d.__len__.__doc__, _k(lambda: d.__len__.__objclass__.__name__),"
        " type(d.get).__name__, _n(repr(d.get))]\n", "res",
        xfail="pre-existing on main for every bound builtin method (`type(d.get)`, `repr(xs.append)`): a bound builtin method is "
              "a JS function, so its type name, repr, `__doc__` and `__objclass__` are a function's; backlog B-BOUND-MODEL")
    # the other bound values the attribute authority returns, read twice (each kind of bound value: a method twin of
    # every builtin receiver kind, a numeric method, a generator method, a classmethod through an instance, the
    # unbound twin through the type, a compiled method)
    bound_kinds = {
        "list_append": ("x = [1]", "x.append"), "str_find": ("x = 'ab'", "x.find"), "bytes_find": ("x = b'ab'", "x.find"),
        "ba_find": ("x = bytearray(b'ab')", "x.find"), "set_add": ("x = {1}", "x.add"), "dict_get": ("x = {'a': g}", "x.get"),
        "tuple_count": ("x = (1, 2)", "x.count"), "int_conjugate": ("x = 5", "x.conjugate"), "int_bit_length": ("x = 5", "x.bit_length"),
        "int_to_bytes": ("x = 5", "x.to_bytes"), "bool_bit_count": ("x = True", "x.bit_count"), "float_hex": ("x = 1.5", "x.hex"),
        "float_is_integer": ("x = 2.0", "x.is_integer"), "float_conjugate": ("x = 1.5", "x.conjugate"),
        "big_bit_length": ("x = 10**30", "x.bit_length"), "gen_close": ("x = (i for i in [1])", "x.close"),
        "gen_send": ("x = (i for i in [1])", "x.send"), "gen_next": ("x = (i for i in [1])", "x.__next__"),
        "dict_fromkeys": ("x = {'a': g}", "x.fromkeys"), "type_list_append": ("x = list", "x.append"),
        "type_dict_get": ("x = dict", "x.get"), "type_str_upper": ("x = str", "x.upper"), "inst_method": ("x = D2()", "x.foo"),
        "range_count": ("x = range(3)", "x.count"), "fset_union": ("x = frozenset([1])", "x.union"),
    }
    BOUNDNUM = ("pre-existing on main: a numeric method read as a value (`(5).bit_length`, `(1.5).hex`, `x.conjugate`, "
                "`x.to_bytes`) is a fresh function per read with no shared underlying function, so two reads are not `==` "
                "(CPython: equal); backlog B-BOUND-NUM")
    bound_pre = {"int_conjugate", "int_bit_length", "int_to_bytes", "bool_bit_count", "float_hex", "float_is_integer",
                 "float_conjugate", "big_bit_length"}
    for bn, (mk, acc) in bound_kinds.items():
        row(c, f"r1_boundeq_{bn}", dict_setup + f"{mk}\nm = {acc}\n"
            f"res = [_k(lambda: {acc} == {acc}), _k(lambda: m == {acc}), _k(lambda: {acc} != {acc}), _k(lambda: hash({acc}) == hash(m)),"
            f" _k(lambda: len({{{acc}, m}})), _k(lambda: {acc} in [m])]\n", "res", xfail=BOUNDNUM if bn in bound_pre else None)

    # ---- (b3) the attribute-read authority, arm by arm: every kind of receiver x the attribute kinds its arm answers
    # (the numeric protocol of int / bool / float / complex, a range's data attributes, a type object's surface,
    # descriptors read through an instance / a class / `super()`, a generator's protocol values, a missing name on
    # each receiver kind), each read as a VALUE and through getattr / hasattr
    ap_setup = dict_setup + (
        "class A:\n    f = lambda self: ('f', type(self).__name__)\n    def m(self): return 'm'\n"
        "class B(A):\n    def g(self): return super().m\n    def h(self): return super().f\n"
        "class TE(TypeError): pass\nclass S(str): pass\nclass F(float):\n    r = float.real\n"
        "class GA:\n    def __getattr__(self, n): return ('ga', n)\n"
        "def gen():\n    yield 1\n    yield 2\n")
    num_recv = {"true": "True", "false": "False", "int5": "5", "neg": "-3", "big": "10**30", "flt": "1.5", "fint": "2.0", "cplx": "(1+2j)",
                "isub": "IntSub(7)", "fsub": "FloatSub(2.5)"}
    num_attrs = ("real", "imag", "numerator", "denominator", "conjugate", "bit_length", "bit_count",
                 "as_integer_ratio", "hex", "to_bytes", "from_bytes", "nope")
    PRE = "pre-existing on main (the same observation there): "
    NUMCPLX = PRE + "a complex value's missing attributes (`numerator`, `denominator`, an unknown name) read None"
    ISINT = PRE + "the call form `x.is_integer()` on a value whose type the compiler does not know is the raw JS call (a loud TypeError)"
    for rn_, R_ in num_recv.items():
        cells = ", ".join(f"_t(lambda: x.{a_})" if a_ in ("real", "imag", "numerator", "denominator")
                          else f"_k(lambda: x.{a_}())" if a_ not in ("to_bytes", "from_bytes", "nope")
                          else f"_k(lambda: x.to_bytes(2, 'big'))" if a_ == "to_bytes"
                          else f"_k(lambda: x.from_bytes(b'\\x01', 'big'))" if a_ == "from_bytes" else "_k(lambda: x.nope)"
                          for a_ in num_attrs)
        row(c, f"r1_attrpath_num_{rn_}", ap_setup + f"x = {R_}\nres = [{cells}, [hasattr(x, a) for a in {num_attrs!r}]]\n", "res",
            xfail=NUMCPLX if rn_ == "cplx" else None)
        # the method read as a VALUE through a parameter the compiler cannot type, then called
        row(c, f"r1_attrpath_numval_{rn_}", ap_setup + f"x = {R_}\ndef rd(o, n): return getattr(o, n)\n"
            "res = [_k(lambda: rd(x, 'is_integer')()), _k(lambda: rd(x, 'conjugate')()), _k(lambda: rd(x, 'bit_length')()), _k(lambda: rd(x, 'as_integer_ratio')()),"
            " _k(lambda: rd(x, 'hex')()), _k(lambda: rd(x, 'real'))]\n", "res")
        row(c, f"r1_attrpath_numarity_{rn_}", ap_setup + f"x = {R_}\ndef rd(o, n): return getattr(o, n)\n"
            "res = [_k(lambda: rd(x, 'conjugate')(1)), _k(lambda: rd(x, 'is_integer')(1)), _k(lambda: rd(x, 'bit_length')(1)), _k(lambda: rd(x, 'hex')(1))]\n", "res",
            xfail=PRE + "the arity TypeError of a numeric method read as a value has no type prefix (`conjugate() takes no arguments`; CPython "
                        "`int.conjugate() takes no arguments`), and `complex.conjugate` accepts a surplus argument")
    row(c, "r1_attrpath_num_is_integer_call", ap_setup + "res = [_k(lambda: x.is_integer()) for x in (True, 5, 10**30, 1.5, 2.0)]\n", "res", xfail=ISINT)
    attr_rows = {
        "range_data": "r = range(2, 10, 3)\nres = [r.start, r.stop, r.step, _k(lambda: r.nope), getattr(r, 'step'), hasattr(r, 'start'), range(5).start, range(5).step]",
        "type_base": "res = [_k(lambda: int.__base__ is object), _k(lambda: bool.__base__ is int), _k(lambda: int.__bases__ == (object,))]",
        "type_surface": "res = [object.__bases__, object.__base__, _k(lambda: object.nope), _k(lambda: int.nope), int.__module__, int.__qualname__,"
                        " list.__module__, _k(lambda: A.nope), A.__module__, B.__module__, TE.__module__, TE.__qualname__, _k(lambda: TE.nope), _k(lambda: ValueError.nope),"
                        " _k(lambda: getattr(int, 'nope')), _k(lambda: getattr(A, 'nope')), getattr(int, 'nope', 7), _k(lambda: getattr(A(), 'nope')), getattr(A(), 'nope', 8), _k(lambda: getattr(KeyError, 'nope', 9))]",
        "exc_type_getattr": "res = [_k(lambda: getattr(ValueError, 'nope')), _k(lambda: getattr(TE, 'nope'))]",
        "exc_class_module": "X = type('X', (TypeError,), {})\ndef mk():\n    class L(TypeError): pass\n    return L\nclass TE2(TE): pass\n"
                            "res = [_k(lambda: X.__module__), _k(lambda: mk().__module__), TE2.__module__, _k(lambda: getattr(TE, '__module__')), _k(lambda: TE().__module__), _k(lambda: X().__module__)]",
        "type_methods": "res = [_k(lambda: list.append([1], 2)), _k(lambda: str.upper('a')), _k(lambda: dict.get({'a': 1}, 'a')), _k(lambda: bytes.find(b'ab', b'b')),"
                        " _k(lambda: tuple.count((1, 1), 1)), _k(lambda: set.add({1}, 2)), _k(lambda: frozenset.union(frozenset([1]), [2])), _k(lambda: bytearray.find(bytearray(b'ab'), b'b')),"
                        " _k(lambda: int.from_bytes(b'\\x01', 'big')), _k(lambda: bool.from_bytes(b'\\x01', 'big')), _k(lambda: int.to_bytes(5, 2, 'big')), _k(lambda: (lambda f: f([3], 4))(list.append)),"
                        " _k(lambda: (lambda f: f('b'))(str.upper)), _k(lambda: (lambda f: f(b'\\x02', 'big'))(int.from_bytes))]",
        "super_classattr": "b = B()\nres = [_k(lambda: b.h()()), _k(lambda: A.f is B.f)]",
        "descriptors": "b = B()\nres = [b.g()(), b.m(), b.f(), _k(lambda: B.f(b)), _k(lambda: b.f == b.f), S('a').maketrans({'a': 'b'}), S.maketrans({'a': 'b'}),"
                       " _k(lambda: S('a').maketrans is str.maketrans), F(1.5).r, _k(lambda: F.r is float.real), _k(lambda: type(F.r).__name__), GA().anything, _k(lambda: GA().m)]",
        "generator": "def rd(o, n): return getattr(o, n)\ng = gen()\nth = rd(g, 'throw')\ncl = rd(g, 'close')\nsn = rd(g, 'send')\nnx = rd(g, '__next__')\n"
                     "res = [nx(), sn(None), _k(lambda: th(ValueError('v'))), _k(lambda: cl()), _k(lambda: g.nope), _k(lambda: rd(g, 'nope')), hasattr(g, 'send'), hasattr(g, 'nope'), _k(lambda: nx()),"
                     " _k(lambda: rd(gen(), 'throw') == rd(gen(), 'throw')), _k(lambda: (lambda h: rd(h, 'throw') == rd(h, 'throw'))(gen()))]",
        "host_names": "u = A()\nres = [_k(lambda: u.constructor), _k(lambda: [1].constructor), _k(lambda: 'a'.constructor), _k(lambda: {'x': 1}.constructor), hasattr(u, 'constructor')]",
        "strict_dict": "d = {'x': 1}\nk = {1: 2}\nres = [_k(lambda: d.nope), _k(lambda: k.nope), _k(lambda: d.nope()), hasattr(d, 'nope'), _k(lambda: getattr(d, 'nope')), getattr(d, 'nope', 3), _k(lambda: d.__class__.__name__), _k(lambda: k.__class__ is dict)]",
        "dict_fromkeys_key_eq": "d = {'fromkeys': 5, 'x': 1}\nres = [_k(lambda: d.fromkeys == dict.fromkeys)]",
        "dict_fromkeys_key": "d = {'fromkeys': 5, 'x': 1}\ne = {'fromkeys': g}\nres = [_k(lambda: d.fromkeys('ab')), _k(lambda: e.fromkeys('ab')), _k(lambda: (lambda f: f('c', 1))(d.fromkeys)),"
                             " _k(lambda: e.fromkeys == dict.fromkeys), _k(lambda: e.__class__ is dict), _k(lambda: type(e.fromkeys('a')).__name__)]",
        "none": "n = None\nres = [_k(lambda: n.x), _k(lambda: n.x()), _k(lambda: getattr(n, 'x')), getattr(n, 'x', 1), hasattr(n, 'x'), _k(lambda: n.__class__.__name__)]",
        "exc_native": "def raiser():\n    return [][1]\ntry:\n    try:\n        raiser()\n    except IndexError as e1:\n        (1).nope\nexcept AttributeError as e2:\n    res = [type(e2.__context__).__name__, e2.__cause__, e2.__suppress_context__, e2.args, type(e2.__context__.args).__name__]",
    }
    HOSTNAME = ("pre-existing on main (the JS-interop rule for `.constructor`): the attribute `constructor` of any value reads the JS "
                "constructor (a class object) where CPython raises AttributeError")
    attr_xfail = {
        "exc_type_getattr": PRE + "`getattr` of a missing name on an exception class reports `'type' object has no attribute`",
        "exc_class_module": PRE + "`__module__` of a class made by `type()` with an exception base, and of an exception instance, is not the program's module",
        "host_names": HOSTNAME,
        "super_classattr": PRE + "a class-body lambda read through `super()` is not bound to the instance, and through a subclass it is a new function object",
        "dict_fromkeys_key_eq": PRE + "`fromkeys` read through a plain dict that has a key named `fromkeys` is a fresh function per read",
    }
    for an_, body in attr_rows.items():
        row(c, f"r1_attrpath_{an_}", ap_setup + body + "\n", "res", xfail=attr_xfail.get(an_))
    # every method the signature authority carries, read as a VALUE through its TYPE (the unbound form) and
    # through an instance, twice
    for tname, inst in (("dict", "{'k': 1}"), ("list", "[3, 1, 2]"), ("tuple", "(3, 1, 2)"), ("set", "{1}"), ("frozenset", "frozenset([1])"),
                        ("str", "'ab'"), ("bytes", "b'ab'"), ("bytearray", "bytearray(b'ab')"), ("range", "range(3)")):
        ms = sorted(n for n in dir(eval(tname)) if not n.startswith("_"))
        cells = ", ".join(f"_k(lambda: (callable(T.{m}), T.{m} == T.{m}, x.{m} == x.{m}, callable(getattr(T, {m!r}))))" for m in ms)
        row(c, f"r1_attrpath_typemeth_{tname}", f"x = {inst}\nT = {tname}\nres = [{cells}]\n", "res")


    # the builtins' own argument binding (no argument, a surplus one, a keyword) and the generic entry points on
    # the shapes the catalogue cannot spell as one value
    misc_setup = VALUE_CLASSES + (
        "class A:\n    def m(self): return 'm'\nclass B(A): pass\nclass TE(TypeError): pass\n"
        "class CS(complex): pass\nclass TS(tuple): pass\nclass SS(set): pass\nclass FS(frozenset): pass\nclass BAS(bytearray): pass\n"
        "def gen():\n    yield 1\n    yield True\n    yield 2.0\n"
        "class G:\n    def __getitem__(self, k): return ('gi', k)\n")
    misc = {
        "builtin_arity": "res = [_k(lambda: len()), _k(lambda: len([], [])), _k(lambda: len(obj=[])), _k(lambda: hash()), _k(lambda: hash(1, 2)), _k(lambda: hash(obj=1)),"
                         " _k(lambda: str()), _k(lambda: str(object=5)), _k(lambda: repr()), _k(lambda: bool()), _k(lambda: bool(1, 2)), _k(lambda: dir(1, 2))]",
        "contains_iter": "res = [1 in gen(), True in gen(), 2 in gen(), 2.0 in gen(), 5 in gen(), 1 in iter([1]), _k(lambda: 'a' in gen()), None in gen(), 1 in (x for x in [1.0]), _k(lambda: 1 in 5), _k(lambda: 1 in A)]",
        "getitem_misc": "res = [_k(lambda: 'abc'[10**30]), _k(lambda: [1][10**30]), _k(lambda: b'ab'[2**70]), _k(lambda: (1,)[-10**30]), _k(lambda: G()[1]), _k(lambda: G[1]), _k(lambda: A()[0]), _k(lambda: A[0]),"
                        " _k(lambda: list[int][0]), _k(lambda: 'abc'[True]), _k(lambda: [1, 2][IntSub(1)]), _k(lambda: 'abc'[HasIndex()]), _n(_k(lambda: {1: 2}[HasIndex()])), _k(lambda: range(5)[10**30])]",
        "exc_type_attrs": "res = [TypeError.__qualname__, TypeError.__module__, _k(lambda: [c.__name__ for c in TypeError.__mro__]), _k(lambda: [c.__name__ for c in TypeError.__bases__]), TypeError.__base__.__name__,"
                          " _k(lambda: [c.__name__ for c in ValueError.__mro__]), _k(lambda: [c.__name__ for c in KeyError.__bases__]), KeyError.__base__.__name__, B.__base__.__name__, _k(lambda: A.__base__.__name__),"
                          " _k(lambda: [c.__name__ for c in TE.__mro__]), TE.__base__.__name__, _k(lambda: A.m(A())), _k(lambda: B.m(B())), _n(_k(lambda: A.m)), _k(lambda: TypeError.__name__)]",
        "native_exc_attrs": "def boom():\n    return None.x\nout = []\ntry:\n    try:\n        [][1]\n    except IndexError:\n        boom()\nexcept AttributeError as e:\n"
                            "    out = [type(e.__context__).__name__, e.__cause__, e.__suppress_context__, e.args, _k(lambda: e.nope)]\n"
                            "try:\n    1 + 'a'\nexcept TypeError as e:\n    out += [e.__context__, e.__cause__, e.__suppress_context__, e.args]\nres = out",
        "repr_misc": "res = [repr(TypeError), repr(ValueError), repr(A), repr(type(A())), _n(_k(lambda: repr(A.m))), repr(int), repr(type(None)), repr(type(...)), repr(object), repr(type), str(TypeError), str(A),"
                     " _n(repr(gen())), _n(repr(gen)), _n(repr(len)), _n(repr(A().m)), repr(NotImplemented), repr(...), repr(list[int]), _k(lambda: repr(dict[str, int]))]",
        "dir_misc": "import math\nres = [sorted(n for n in dir() if n in ('A', 'B', 'math', 'gen'))[:4], 'floor' in dir(math), _k(lambda: sorted(dir(A()))[-1]), 'm' in dir(A), 'm' in dir(B()),"
                    " _k(lambda: len(dir(None)) > 5), _k(lambda: 'real' in dir(5)), _k(lambda: 'upper' in dir('a')), _k(lambda: 'append' in dir([])), _k(lambda: 'keys' in dir({}))]",
        "subclass_truth": "class L2(list):\n    def __bool__(self): return False\nclass L3(list):\n    def __len__(self): return 0\nclass S2(set):\n    def __len__(self): return 0\n"
                          "class M2(dict):\n    def __bool__(self): return False\nclass BY(bytes):\n    def __len__(self): return 0\nclass LB(list):\n    def __bool__(self): return 1\n"
                          "class LN(list):\n    def __len__(self): return -1\n"
                          "res = [bool(L2([1])), bool(L3([1])), bool(S2({1})), bool(M2({1: 2})), bool(BY(b'x')), not L2([1]), 'y' if L3([1]) else 'n', len(L3([1])), _k(lambda: bool(LB([1]))),"
                          " _k(lambda: bool(LN([1]))), _k(lambda: len(LN([1]))), any([L2([1])]), bool(ListSub([])), bool(DictSub({})), bool(BytesSub(b'')), bool(SS()), bool(FS([1])), bool(BAS(b'')), bool(TS(()))]",
        "branded_truth": "def gf(): pass\ndef tb(o): return bool(o)\nd = {'x': gf}\ne = {'x': gf}\ne.clear()\nres = [tb(d), tb(e), not d, not e, 'y' if d else 'n', 'y' if e else 'n', any([e]), all([d]), tb({}), tb({'k': 1}), len(d), len(e)]",
        "recursive_repr": "a = []\na.append(a)\nt = ([],)\nt[0].append(t)\nd = {}\nd['self'] = d\nres = [repr(a), repr(t), repr(d), str(a), repr([a, a]), repr('\\t\\n\\r'), repr(b'\\t\\n\\r'), repr(bytearray(b'\\t'))]",
        "class_checks": "from collections import Counter, OrderedDict\nres = [_k(lambda: issubclass(1, int)), _k(lambda: issubclass(int, 1)), _k(lambda: issubclass(int, (int, 1))), _k(lambda: isinstance(1, 1)), _k(lambda: isinstance(1, (int, 'a'))),"
                        " _k(lambda: (5).conjugate(1)), _k(lambda: (1.5).conjugate(1)), _k(lambda: 'a'.conjugate()), _k(lambda: Counter('ab').nope), _k(lambda: OrderedDict().__len__()), _k(lambda: Counter('ab').__len__()),"
                        " _k(lambda: sorted(n for n in dir(len) if not n.startswith('_'))), _k(lambda: 'm' in dir(A())), _k(lambda: len(dir(lambda: 0)) > 3), _k(lambda: len(dir(gen())) > 3), isinstance(gen(), type(gen())), issubclass(type(gen()), object)]",
        "set_order": "a = {1, 2}\nb = {1, 2, 3}\nf = frozenset([1])\nres = [a < b, b > a, a < a, a <= a, b >= a, f < a, a > f, a < f, _k(lambda: a < [1, 2, 3]), _k(lambda: a > 5), SS([1]) < a, a > SS([1]), FS([1]) < b,"
                     " {1} == {1.0}, {1} != {2}, a.issubset(b), set() < a, a > set()]",
    }
    def krow(rid, setup, expr):  # (a row of these families that differs as on the merge base is on the data list)
        cid = f"jsc1_{rid}"
        row(c, rid, setup, expr, xfail=CAT_PRE if cid in _known("pre") else CAT_BOTH if cid in _known("both") else None)
    for mn_, body in misc.items():
        krow(f"r1_misc_{mn_}", misc_setup + body + "\n", "res")
    # a builtin-subclass instance's base dunders, called explicitly (the base's slot through the subclass) and through
    # the base type
    sub_insts = {"int": "IntSub(7)", "float": "FloatSub(2.5)", "str": "StrSub('ab')", "bytes": "BytesSub(b'xy')", "list": "ListSub([1, 2])", "dict": "DictSub({1: 2})",
                 "complex": "CS(1+2j)", "tuple": "TS((1, 2))", "set": "SS([1])", "frozenset": "FS([1])", "bytearray": "BAS(b'ab')"}
    sub_dunders = ("__repr__", "__str__", "__len__", "__bool__", "__hash__", "__iter__", "__reversed__", "__neg__", "__pos__", "__abs__", "__bytes__",
                   "__format__", "__eq__", "__ne__", "__contains__", "__getitem__", "__init__", "__int__", "__float__", "__index__", "__invert__", "__sizeof__nope")
    for sn_, SI in sub_insts.items():
        cells = ", ".join(
            f"_n(_k(lambda: x.{d_}('')))" if d_ == "__format__" else
            f"_n(_k(lambda: x.{d_}(x)))" if d_ in ("__eq__", "__ne__") else
            f"_n(_k(lambda: x.{d_}(0)))" if d_ in ("__contains__", "__getitem__") else
            f"_n(_k(lambda: list(x.{d_}())))" if d_ in ("__iter__", "__reversed__") else
            f"_n(_k(lambda: x.{d_}()))" for d_ in sub_dunders)
        krow(f"r1_subdunder_{sn_}", misc_setup + f"x = {SI}\nres = [{cells}]\n", "res")
        cells = ", ".join(
            f"_n(_k(lambda: T.{d_}(x, '')))" if d_ == "__format__" else
            f"_n(_k(lambda: T.{d_}(x, x)))" if d_ in ("__eq__", "__ne__") else
            f"_n(_k(lambda: T.{d_}(x, 0)))" if d_ in ("__contains__", "__getitem__") else
            f"_n(_k(lambda: list(T.{d_}(x))))" if d_ in ("__iter__", "__reversed__") else
            f"_n(_k(lambda: T.{d_}(x)))" for d_ in sub_dunders)
        krow(f"r1_subdunder_base_{sn_}", misc_setup + f"x = {SI}\nT = {sn_}\nres = [{cells}]\n", "res")

    # bound values of PRIMITIVE receivers in a set / as dict keys: equal receivers by value are one element, different
    # receivers and different methods are distinct
    row(c, "r1_boundeq_receivers", dict_setup + "a = 'ab'\nb = 'cd'\nt = True\nxs = [1]\nys = [1]\n"
        "res = [len({a.find, b.find, a.find}), len({a.find, a.rfind}), len({a.find: 1, b.find: 2, a.upper: 3}), len({xs.append, ys.append, xs.append}),"
        " len({xs.append, xs.pop}), a.find in {a.find}, b.find in {a.find}, {a.find: 'v'}[a.find], _k(lambda: {a.find: 'v'}[b.find] if False else len({a.find: 'v', b.find: 'w'})),"
        " len({xs.append: 1, ys.append: 2}), len({a.find, xs.append})]\n", "res")

    # ---- (c) the `__bool__` / `__len__` slot result contracts (#541) --------------------------------------------
    returns = {
        "true": "True", "false": "False", "one": "1", "zero": "0", "fone": "1.0", "s": "'x'", "none": "None",
        "lst": "[]", "neg1": "-1", "big": "2**70", "isub1": "IntSub(1)", "isub0": "IntSub(0)", "boolsub": "True",
        # the Py_ssize_t boundary of a `__len__` result (the outcome the Lean model `pyBoolM` states)
        "ssmax": "2**63 - 1", "ssmaxp1": "2**63", "ssmaxp2": "2**63 + 1", "ssmin": "-2**63", "p53": "2**53", "p53p1": "2**53 + 1",
        "isubbig": "IntSub(2**63)",
    }
    consumers = ("[_k(lambda: bool(x)), _k(lambda: 'y' if x else 'n'), _k(lambda: not x), _k(lambda: (x and 1) is x),"
                 " _k(lambda: any([x])), _k(lambda: len(list(filter(None, [x])))), _k(lambda: len(x))]")
    for rn, R in returns.items():
        for slot in ("__bool__", "__len__", "both"):
            if slot == "both":
                setup = (VALUE_CLASSES + f"class B:\n    def __bool__(self): return {R}\n    def __len__(self): return 2\nx = B()\n")
            else:
                setup = VALUE_CLASSES + f"class B:\n    def {slot}(self): return {R}\nx = B()\n"
            row(c, f"r1_bool_{slot.strip('_')}_{rn}", setup + f"res = {consumers}\n", "res")
    # a subclass instance and a nested-attribute receiver
    row(c, "r1_bool_sub", VALUE_CLASSES + "class B:\n    def __bool__(self): return 1\nclass S(B): pass\nres = [_k(lambda: bool(S())), _k(lambda: not S())]\n", "res")

    # ---- (d) the binder wording: every method of the builtin container / text types, 0 and 7 arguments ---------
    WB3 = ("WB-3 contract: a positional argument to list.sort is the JS Array.sort comparator divert (emit.rs "
           "container_dispatch_prefers_verbatim); CPython raises 'sort() takes no positional arguments' (#572, open contract question)")
    # the shipped surface = the rows THE method-signature authority (__PY_SIGS in runtime/src/runtime.js) carries;
    # a dir(T) method outside it is the unsupported-method class, listed as a backlog note, never a silent row.
    import re
    rt = (HERE.parent.parent / "runtime" / "src" / "runtime.js").read_text(encoding="utf-8")
    sigs = dict(re.findall(r'^\s*"([\w.]+)":\s*"([^"]*)"', re.search(r"export const __PY_SIGS = \{(.*?)\n\};", rt, re.S).group(1), re.M))
    insts = {"dict": "{'k': 1}", "list": "[3, 1, 2]", "tuple": "(3, 1, 2)", "set": "{1}", "frozenset": "frozenset([1])",
             "str": "'ab'", "bytes": "b'ab'", "bytearray": "bytearray(b'ab')", "range": "range(3)"}
    missing = []
    for tname, inst in insts.items():
        for m in sorted(n for n in dir(eval(tname)) if not n.startswith("_")):
            if f"{tname}.{m}" not in sigs:
                missing.append(f"{tname}.{m}")
                continue
            xf = WB3 if (tname == "list" and m == "sort") else None
            body = (f"x = {inst}\nT = {tname}\n"
                    f"res = [_k(lambda: x.{m}()), _k(lambda: x.{m}(*[1] * 7)), _k(lambda: getattr(x, {m!r})(*[1] * 7)),"
                    f" _k(lambda: T.{m}(x, *[1] * 7)), _k(lambda: x.{m}(1, 2, 3, 4, 5, 6, 7, 8)), _k(lambda: x.{m}(*[None] * 7))]")
            row(c, f"r1_arity_{tname}_{m}", body + "\n", "res", xfail=xf)
    NOTES.append(f"R1 (d): {len(missing)} dir(T) methods have no __PY_SIGS row (unsupported-method class, not swept): {', '.join(missing)}")
    # keyword-shaped and positional-only misuse on the twins (#572 wording)
    row(c, "r1_arity_sort_kw", "xs = [3, 1]\nres = [_k(lambda: xs.sort(key=None, reverse=True)), xs, _k(lambda: xs.sort(reverse=1)), _k(lambda: xs.sort(cmp=None)), _k(lambda: [].sort(key=1))]\n", "res")
    row(c, "r1_arity_update_kw", "d = {}\nres = [_k(lambda: d.update({}, {})), _k(lambda: d.update({}, a=1)), _k(lambda: d.update(a=1, b=2)), d, _k(lambda: d.update(1)), _k(lambda: d.get(k=1)), _k(lambda: d.pop('a', 1, 2))]\n", "res")
    row(c, "r1_arity_sort_positional", "xs = [3, 1]\nres = [_k(lambda: xs.sort(None)), _k(lambda: xs.sort(1, key=None))]\n", "res", xfail=WB3)

    # ---- (e) the compiled-class repr (#541 edges): module-qualified, by qualname -------------------------------
    row(c, "r1_classrepr", VALUE_CLASSES + "class A: pass\nclass B(A): pass\nclass O:\n    class I: pass\nclass E(Exception): pass\n"
        "res = [repr(A), repr(B), B.__mro__, repr(O.I), repr(E), repr(ValueError), repr(type(E())), repr(object), repr(int), str(B), repr(IntSub), IntSub.__mro__, repr(type(1)), repr(type(B)), repr(type), repr([A, int])]\n", "res")


# =================================================================================================================
# The edge-value catalogue through the runtime's generic entry points. Every value of the catalogue, held in a list
# (so no static type reaches the consumer), through every unary consumer and every binary operator the changed
# runtime functions serve (truthiness, len, repr / str, hash and the dict / set key, type, the comparisons, the
# set operators, membership, subscript and slice). One row per consumer x value group; a binary row is one operator
# x a left group x a right group.
# =================================================================================================================
CAT_GROUPS = {
    "ints": ["0", "1", "-1", "2**53", "2**53+1", "2**63-1", "-2**63", "10**30", "True", "False"],
    "floats": ["-0.0", "0.0", "0.5", "-0.5", "1e300", "5e-324", "float('inf')", "float('-inf')", "float('nan')", "-float('nan')", "2.0"],
    "strs": ["''", "'a'", "'ab'", "'\\U0001F600'", "chr(0xD800)", "'\\x00'", "'e\\u0301'", "b''", "b'ab'", "bytearray(b'ab')", "bytearray()", "'\\t\\n\\r\\\\'", "b'\\t\\n\\r\\\\'", '"it\'s"'],
    "conts": ["None", "[]", "[1]", "[1, [2]]", "()", "(1,)", "(1, (2,))", "{}", "{'k': 1}", "{1: 2}", "set()", "{1}", "frozenset()", "frozenset([1])",
              "range(0)", "range(3)", "{'k': 1}.keys()", "{'k': 1}.values()", "{'k': 1}.items()", "1+2j", "0j", "...", "NotImplemented", "slice(1, 2)",
              "(True, 2.0, IntSub(7), int)", "(1, [2])", "frozenset([(1, 2)])"],
    "objs": ["IntSub(7)", "FloatSub(2.5)", "StrSub('ab')", "BytesSub(b'xy')", "ListSub([1])", "DictSub({1: 2})", "HasIndex()", "HasFloat()",
             "HasInt()", "HasEq()", "HashNone()", "Plain()", "LenBool()", "int", "Plain", "len", "(lambda: 0)", "gen1()", "ValueError('x')", "NT(1, 2)",
             "deque([1])", "Cont()", "list[int]", "dict[str, int]", "object", "object()", "type", "TypeError", "ValueError", "L2([1])", "L3([1])",
             "S2({1})", "D3({1: 2})", "B2(b'x')", "T2((1,))", "Miss()", "WithDir()", "WithRepr()", "EqOnly()", "Counter('ab')", "OrderedDict([(1, 2)])", "defaultdict(int)"],
}
CAT_SETUP = VALUE_CLASSES + (
    "from collections import namedtuple, deque, Counter, OrderedDict, defaultdict\nNT = namedtuple('NT', 'a b')\n"
    "class Plain: pass\n"
    "class EqOnly:\n    def __eq__(self, o): return True\n"
    "class LenBool:\n    def __len__(self): return 0\n    def __bool__(self): return True\n"
    "class Cont:\n    def __contains__(self, x): return x\n    def __getitem__(self, i): return ('gi', i)\n    def __len__(self): return 3\n"
    "    def __iter__(self): return iter([1, 2])\n    def __hash__(self): return 7\n    def __eq__(self, o): return isinstance(o, Cont)\n"
    "    def __lt__(self, o): return True\n    def __repr__(self): return 'Cont()'\n"
    "def gen1():\n    yield 1\n"
    "class L2(list):\n    def __bool__(self): return False\n"
    "class L3(list):\n    def __len__(self): return 0\n"
    "class S2(set):\n    def __bool__(self): return False\n    def __len__(self): return 5\n"
    "class D3(dict):\n    def __len__(self): return 0\n"
    "class B2(bytes):\n    def __bool__(self): return False\n"
    "class T2(tuple):\n    def __len__(self): return 0\n"
    "class Miss(dict):\n    def __missing__(self, k): return ('miss', k)\n"
    "class WithDir:\n    def __dir__(self): return ['b', 'a']\n"
    "class WithRepr:\n    def __init__(self): self.__repr__ = lambda: 'inst-repr'\n    def __repr__(self): return 'cls-repr'\n"
    "def _tn(v):\n    return type(v).__name__\n"
    # (a set's printed order is its storage order: the element LIST is observed sorted, the type beside it)
    "def _so(x):\n    return (type(x).__name__, sorted(x, key=repr)) if isinstance(x, (set, frozenset)) else x\n"
)
CAT_UNARY = {
    "bool": "bool(v)", "not": "not v", "ifelse": "'y' if v else 'n'", "len": "len(v)", "repr": "_n(repr(v))", "str": "_n(str(v))",
    "ascii": "_n(ascii(v))", "fstr": "_n(f'{v}')", "format": "_n(format(v))", "hash": "hash(v) == hash(v)", "hashval": "hash(v)", "type": "_tn(v)",
    "typeis": "type(v) is type(v)", "eqself": "v == v", "neself": "v != v", "ltself": "v < v", "leself": "v <= v", "setkey": "len({v, v})",
    "dictkey": "len({v: 1, v: 2})", "inlist": "v in [v]", "index": "[v].index(v)", "count": "[v, v].count(v)", "list": "_n(repr(list(v)))",
    "tuple": "_n(repr(tuple(v)))", "set": "len(set(v))", "sorted": "_n(repr(sorted(v)))", "iter": "_n(repr([x for x in v]))", "reversed": "_n(repr(list(reversed(v))))",
    "getitem0": "_n(repr(v[0]))", "getitemneg": "_n(repr(v[-1]))", "slice": "_n(repr(v[0:1]))", "slicestep": "_n(repr(v[::2]))", "slicerev": "_n(repr(v[::-1]))",
    "contains0": "0 in v", "containsself": "v in v", "dir": "sorted(n for n in dir(v) if not n.startswith('_'))[:3]", "int": "int(v)", "float": "_sg(float(v))",
    "neg": "_n(repr(-v))", "abs": "_n(repr(abs(v)))", "invert": "~v", "callable": "callable(v)", "isinst": "[isinstance(v, t) for t in (int, float, str, bool, list, tuple, dict, set, bytes, object, type)]",
    "issub": "issubclass(type(v), (int, str, list, dict, BaseException))", "minmax": "_n(repr((min([v, v]), max([v, v]))))", "bytes": "bytes(v)",
    "strmod": "_n('%s|%r' % (v, v))", "strmodd": "'%d' % v", "pyidx": "[10, 20, 30][v]", "sub0": "_n(repr(_so(v - v)))", "and": "_n(repr(_so(v & v)))", "or": "_n(repr(_so(v | v)))",
    "xor": "_n(repr(_so(v ^ v)))", "pop": "_n(repr(v.pop()))", "copy": "_n(repr(v.copy()))", "clear": "v.clear()", "idxmeth": "v.index(1)", "countmeth": "v.count(1)",
    "extend": "v.extend([1])", "insert": "v.insert(0, 1)", "remove": "v.remove(1)", "sort": "v.sort()", "decode": "v.decode()", "decodeargs": "v.decode('ascii', 'replace')",
}
CAT_BINARY = {"eq": "a == b", "ne": "a != b", "lt": "a < b", "le": "a <= b", "gt": "a > b", "ge": "a >= b", "sub": "_n(repr(_so(a - b)))", "and": "_n(repr(_so(a & b)))",
              "or": "_n(repr(_so(a | b)))", "xor": "_n(repr(_so(a ^ b)))", "in": "a in b", "getitem": "_n(repr(a[b]))", "isinst": "isinstance(a, type(b))",
              "strmod": "_n(repr(a % b))" }


# The catalogue rows whose observation differs from CPython's exactly as it does on the merge base: a pinned ratchet
# (the row turns RED when any of its cells changes). The list is data, written from a main-vs-head run of these rows
# (`generators/jsc1_r12.known.json`); a row is on it only if both builds give the same observation.
CAT_PRE = ("pre-existing on main: at least one cell of this row differs from CPython, and the whole row's "
           "observation is the same on the merge base")


_KNOWN_CACHE = {}


def _known(kind):
    if kind not in _KNOWN_CACHE:
        f = HERE / "generators" / "jsc1_r12.known.json"
        _KNOWN_CACHE[kind] = set(json.loads(f.read_text(encoding="utf-8")).get(kind, [])) if f.is_file() else set()
    return _KNOWN_CACHE[kind]


NO_IMPLICIT_CHAINING = ("implicit exception chaining is not done on this target (docs/known-limitations.md): "
                        "`__context__` stays None where CPython sets it to the handled exception (_PyErr_SetObject), as on "
                        "v0.2.9")


def _no_implicit_chaining():
    if "nochain" not in _KNOWN_CACHE:
        f = HERE / "generators" / "jsc1_no_implicit_chaining.json"
        _KNOWN_CACHE["nochain"] = set(json.loads(f.read_text(encoding="utf-8"))["rows"]) if f.is_file() else set()
    return _KNOWN_CACHE["nochain"]


CAT_BOTH = ("differs from CPython on the merge base too, with another observation there: the merge base's row is "
            "not equal to CPython's either (judged by the toolkit's row equality when the list was written)")


def gen_cat():
    c = "jsc1_r1.json"
    pre, both = _known("pre"), _known("both")
    def crow(corpus, rid, setup, expr):
        cid = f"jsc1_{rid}"
        row(corpus, rid, setup, expr, xfail=CAT_PRE if cid in pre else CAT_BOTH if cid in both else None)
    for gn, vals in CAT_GROUPS.items():
        mk = "def mk():\n    return [" + ", ".join(vals) + "]\n"
        for un, U in CAT_UNARY.items():
            if un == "hashval" and gn != "ints":
                continue  # (an identity hash -- a NaN's too -- is an address in CPython: not an observation; a str hash is seeded)
            crow(c, f"r1_cat_{un}_{gn}", CAT_SETUP + mk + f"res = [_k(lambda: {U}) for v in mk()]\n", "res")
    for on, O in CAT_BINARY.items():
        for ln, lv in CAT_GROUPS.items():
            for rn, rv in CAT_GROUPS.items():
                mk = "def mka():\n    return [" + ", ".join(lv) + "]\ndef mkb():\n    return [" + ", ".join(rv) + "]\n"
                # (`_n`: an error text can carry an object's address -- `KeyError: <__main__.HasIndex object at 0x..>`)
                cell = f"_n(_k(lambda: {O}))" if on == "getitem" else f"_k(lambda: {O})"
                crow(c, f"r1_cat2_{on}_{ln}_{rn}", CAT_SETUP + mk + f"res = [[{cell} for b in mkb()] for a in mka()]\n", "res")


# =================================================================================================================
# R2: the builtin-type registry (#533 id, #532/#543 deque.insert, #543 dict views / range, #579 dir(float))
# =================================================================================================================
def gen_r2():
    gen_cat()
    import gen_jsc1_reach  # the reach axes (one family per decision structure the roots change)
    gen_jsc1_reach.gen(row, "jsc1_r1.json")
    c = "jsc1_r2.json"
    # ---- (a) id(): refused at compile time (main's behaviour) ----------------------------------------------------
    # Python identity is not answered by this runtime (docs/known-limitations.md D20): each form of the name -- a
    # call on an object, on an immutable value, on a type reached two ways, and the name read as a value -- is the
    # compiler's refusal. The rows are a ratchet: they execute (and turn RED) the day `id` is admitted.
    ID_REFUSED = ("`id` is refused at compile time, in call and in value position (#533; docs/known-limitations.md D20): "
                  "the runtime does not answer Python identity")
    row(c, "r2_id_object", "x = [1, 2]\ny = x\nz = [1, 2]\nres = [id(x) == id(y), id(x) == id(z)]\n", "res", xfail=ID_REFUSED)
    row(c, "r2_id_valuetype_bigint", "a = int('12345678901234567890')\nb = int('12345678901234567890')\nres = [a == b, id(a) == id(b)]\n", "res", xfail=ID_REFUSED)
    row(c, "r2_id_type_mro", "class C:\n    pass\na = C.__mro__[-1]\nb = object\nres = [id(a) == id(b), id(C) == id(type(C()))]\n", "res", xfail=ID_REFUSED)
    row(c, "r2_id_value_position", "ident = id\nx = [1]\nres = [ident(x) == ident(x)]\n", "res", xfail=ID_REFUSED)
    # ---- (b) dict views: the set protocol, hash, subscript, mapping, isdisjoint ---------------------------------
    MAPREF = ("`.mapping` of a dict view is CPython's mappingproxy, a type the runtime does not provide: the read is "
              "the AttributeError it is on main, for keys, values and items views alike (#543; docs/known-limitations.md D21)")
    SNAPDEV = ("pre-existing on main: a dict view's len / iteration / repr / reversed read the elements the view had when "
               "it was created (stale after a later mutation of the dict); backlog B-VIEW-LIVE")
    vsetup = VALUE_CLASSES + "d = {1: 'a', 2: 'b'}\ne = {2: 'b', 3: 'c'}\nL = ListSub([1])\n"
    views = {"keys": "d.keys()", "items": "d.items()", "values": "d.values()"}
    operands = {"set": "{2, 3}", "fset": "frozenset({2})", "list": "[2, 3]", "tuple": "(2,)", "keys2": "e.keys()",
                "items2": "e.items()", "dict": "e", "str": "'ab'", "int": "5", "none": "None", "empty": "set()", "gen": "(x for x in [2])",
                "unhash": "[[1]]"}
    INPLACE_TXT = ("an in-place operator's unsupported-operand TypeError names the BINARY operator ('&' for `&=`): every "
                   "pyI* fallback re-enters the binary helper (pre-existing for every type, e.g. `x = []; x &= 1`; backlog)")
    for vn, V in views.items():
        for on_, O in operands.items():
            body = (f"v = {V}\no = {O}\n"
                    "res = [_k(lambda: sorted(v & o, key=repr)), _k(lambda: sorted(v | o, key=repr)), _k(lambda: sorted(v - o, key=repr)),"
                    " _k(lambda: sorted(v ^ o, key=repr)), _k(lambda: sorted(o & v, key=repr)), _k(lambda: sorted(o - v, key=repr)),"
                    " _k(lambda: type(v & o).__name__), _k(lambda: v.isdisjoint(o)), _k(lambda: sorted(o | v, key=repr)), _k(lambda: sorted(o ^ v, key=repr))]")
            row(c, f"r2_view_{vn}_{on_}", vsetup + body + "\n", "res")
            # the in-place form rebinds to the set result; a dict_values operand's TypeError names `&=` in CPython
            # while every in-place fallback here names the binary operator (pre-existing for every type: backlog)
            ip = (f"v = {V}\no = {O}\nw = v\nres = []\nfor op in ('&', '|', '-', '^'):\n    w = v\n    try:\n"
                  "        if op == '&': w &= o\n        elif op == '|': w |= o\n        elif op == '-': w -= o\n        else: w ^= o\n"
                  "        res.append((type(w).__name__, sorted(w, key=repr), type(v).__name__))\n"
                  "    except BaseException as e:\n        res.append(type(e).__name__ + ': ' + str(e))")
            row(c, f"r2_view_{vn}_{on_}_inplace", vsetup + ip + "\n", "res",
                xfail=INPLACE_TXT if (vn == "values" and on_ not in ("keys2", "items2")) else None)
        body = (f"v = {V}\n"
                "res = [_k(lambda: type(hash(v)).__name__), _k(lambda: hash(v) == hash(v)), _k(lambda: v[0]), _k(lambda: v[0:1]), len(v), 1 in v if 'values' not in repr(v) else 'a' in v,"
                " _k(lambda: list(reversed(v))), repr(v), _k(lambda: v == v), _k(lambda: v == {1, 2}),"
                " _k(lambda: v.isdisjoint()), _k(lambda: v.isdisjoint(1)), _k(lambda: {v}),"
                " type(v).__name__, _k(lambda: v.foo), hasattr(v, 'isdisjoint'), _k(lambda: bool(v)), _k(lambda: bool({}.keys()))]")
        row(c, f"r2_view_{vn}_protocol", vsetup + body + "\n", "res")
        # the rich comparison and membership of a view (dictview_richcompare / dict*_contains), both operand orders
        cmp_ops = {"set12": "{1, 2}", "set123": "{1, 2, 3}", "fset1": "frozenset({1})", "items": "d.items()", "keys": "d.keys()",
                   "list": "[1, 2]", "itemset": "{(1, 'a'), (2, 'b')}", "values": "d.values()", "none": "None"}
        for cn, C in cmp_ops.items():
            body = (f"v = {V}\no = {C}\n"
                    "res = [_k(lambda: v == o), _k(lambda: o == v), _k(lambda: v != o), _k(lambda: v < o), _k(lambda: v <= o),"
                    " _k(lambda: v > o), _k(lambda: v >= o), _k(lambda: o < v), _k(lambda: o >= v)]")
            row(c, f"r2_view_{vn}_cmp_{cn}", vsetup + body + "\n", "res")
        row(c, f"r2_view_{vn}_contains", vsetup + f"v = {V}\n"
            "res = [_k(lambda: 1 in v), _k(lambda: 3 in v), _k(lambda: (1, 'a') in v), _k(lambda: (1, 'z') in v), _k(lambda: [1] in v),"
            " _k(lambda: ([1], 2) in v), _k(lambda: 'a' in v), _k(lambda: (1,) in v), _k(lambda: True in v), _k(lambda: 1.0 in v), _k(lambda: v.count(1)), _k(lambda: v.index(1))]\n", "res")
        row(c, f"r2_view_{vn}_mapping", vsetup + f"v = {V}\n"
            "res = [_k(lambda: v.mapping == d), _k(lambda: v.mapping[1]), _k(lambda: len(v.mapping)), _k(lambda: v.mapping is d),"
            " _k(lambda: type(v.mapping).__name__), _k(lambda: v.mapping.__setitem__(1, 'z')), d[1], _k(lambda: getattr(v, 'mapping')),"
            " _k(lambda: getattr(v, 'mapping', 'dflt')), hasattr(v, 'mapping')]\n", "res", xfail=MAPREF)
    # the MUTATION axis: the dict changes between the view's creation and the operation. Every operation the view
    # protocol has reads the dict as it is when the operation runs (dictobject.c: dictviews_* start from the live
    # dict; dictview_richcompare reads its length; dict*_contains is a lookup). Axes: view kind x mutation x operand
    # (a set, a list, a view of another dict mutated the same way, the dict itself) x operator / comparison /
    # membership / isdisjoint, both operand orders.
    msetup = VALUE_CLASSES + "d = {1: 'a', 2: 'b'}\ne = {2: 'b', 3: 'c'}\n"
    muts = {"none": "", "insert": "d[9] = 'z'\ne[9] = 'z'\n", "delete": "del d[1]\ndel e[3]\n", "replace": "d[2] = 'q'\ne[2] = 'q'\n",
            "clear": "d.clear()\ne.clear()\n", "swap": "del d[1]\nd[9] = 'z'\ndel e[3]\ne[8] = 'y'\n",
            "readd": "d.clear()\nd[1] = 'a'\ne.clear()\ne[1] = 'a'\n", "update": "d.update({7: 'x', 8: 'y'})\ne.update({7: 'x'})\n",
            "pop": "d.pop(2)\ne.popitem()\n", "setdefault": "d.setdefault(5, 'e')\ne.setdefault(2, 'zz')\n", "ior": "d |= {4: 'd'}\ne |= {1: 'a'}\n",
            # the OTHER dict loses the one element the two share (a stale operand would still hold it)
            "dropcommon": "del e[2]\n", "onlycommon": "del d[1]\ndel e[3]\ne[1] = 'a'\n"}
    mviews = {"keys": ("d.keys()", "e.keys()"), "items": ("d.items()", "e.items()"), "values": ("d.values()", "e.values()")}
    moperands = {"set": "{2, 9, (2, 'b'), (9, 'z'), (2, 'q')}", "list": "[1, 9, (1, 'a'), (9, 'z')]", "view2": "w",
                 "dict": "d", "freshkeys": "d.keys()", "freshitems": "d.items()"}
    for vn, (V, W) in mviews.items():
        for mn, MU in muts.items():
            pre = msetup + f"v = {V}\nw = {W}\n" + MU
            for on_, O in moperands.items():
                row(c, f"r2_viewmut_{vn}_{mn}_{on_}_ops", pre + f"o = {O}\n"
                    "res = [_k(lambda: sorted(v & o, key=repr)), _k(lambda: sorted(v | o, key=repr)), _k(lambda: sorted(v - o, key=repr)),"
                    " _k(lambda: sorted(v ^ o, key=repr)), _k(lambda: sorted(o & v, key=repr)), _k(lambda: sorted(o | v, key=repr)),"
                    " _k(lambda: sorted(o - v, key=repr)), _k(lambda: sorted(o ^ v, key=repr)), _k(lambda: v.isdisjoint(o))]\n", "res")
                row(c, f"r2_viewmut_{vn}_{mn}_{on_}_cmp", pre + f"o = {O}\n"
                    "res = [_k(lambda: v == o), _k(lambda: o == v), _k(lambda: v != o), _k(lambda: v < o), _k(lambda: v <= o),"
                    " _k(lambda: v > o), _k(lambda: v >= o), _k(lambda: o < v), _k(lambda: o <= v)]\n", "res")
            row(c, f"r2_viewmut_{vn}_{mn}_setcmp", pre +
                "res = [_k(lambda: v == set(d)), _k(lambda: v == set(d.items())), _k(lambda: v <= set(d) | {0}), _k(lambda: v >= set(d.items())),"
                " _k(lambda: v < set(d) | {0}), _k(lambda: set(d) == v), _k(lambda: v == {1, 2}), _k(lambda: v == {(1, 'a'), (2, 'b')}), _k(lambda: v == v), _k(lambda: v != v)]\n", "res")
            row(c, f"r2_viewmut_{vn}_{mn}_contains", pre +
                "res = [_k(lambda: 1 in v), _k(lambda: 2 in v), _k(lambda: 9 in v), _k(lambda: (1, 'a') in v), _k(lambda: (2, 'b') in v),"
                " _k(lambda: (2, 'q') in v), _k(lambda: (9, 'z') in v), _k(lambda: 'a' in v), _k(lambda: 'z' in v), _k(lambda: 'q' in v), _k(lambda: 'b' in v),"
                " _k(lambda: 7 in v), _k(lambda: (7, 'x') in v), _k(lambda: 'x' in v), _k(lambda: [1] in v)]\n", "res")
            # the consumers main already had, on the same mutated view (the ratchet for B-VIEW-LIVE)
            row(c, f"r2_viewmut_{vn}_{mn}_snapshot", pre +
                "res = [len(v), list(v), repr(v), _k(lambda: list(reversed(v))), bool(v), [x for x in v], sorted(v, key=repr)]\n", "res",
                xfail=None if mn in ("none", "dropcommon") or (vn == "keys" and mn == "replace") else SNAPDEV)
    # an UNHASHABLE probe / element against the views of each dict representation (str keys, int keys, mixed, a
    # dict subclass): every operation that looks a key up raises the dict-key TypeError
    for dn_, D_ in (("strkeys", "{'k': 1, 'j': 2}"), ("intkeys", "{1: 'a', 2: 'b'}"), ("mixed", "{'k': 1, 2: 'b'}"), ("sub", "DictSub({'k': 1})"), ("empty", "{}")):
        for vn in ("keys", "items"):
            row(c, f"r2_view_unhashable_{dn_}_{vn}", VALUE_CLASSES + f"d = {D_}\nv = d.{vn}()\nu = [1, [2]]\nw = [([1], 2), ('k', [3])]\n"
                "res = [_k(lambda: [2] in v), _k(lambda: ([2], 1) in v), _k(lambda: ('k', [1]) in v), _k(lambda: sorted(v & u, key=repr)), _k(lambda: sorted(u & v, key=repr)),"
                " _k(lambda: sorted(v | u, key=repr)), _k(lambda: sorted(v - u, key=repr)), _k(lambda: sorted(v ^ u, key=repr)), _k(lambda: v.isdisjoint(u)),"
                " _k(lambda: sorted(v & w, key=repr)), _k(lambda: v.isdisjoint(w)), _k(lambda: {} in v), _k(lambda: v == u), _k(lambda: v <= {1}), _k(lambda: v & 5), _k(lambda: v.isdisjoint(5))]\n", "res")
    # ---- (c) collections.deque.insert (#532 / #543 deque1) ------------------------------------------------------
    dsetup = VALUE_CLASSES + "from collections import deque\n"
    idx = {"zero": "0", "one": "1", "neg1": "-1", "negbig": "-100", "big": "100", "len": "3", "true": "True", "isub": "IntSub(1)",
           "oidx": "HasIndex()", "flt": "1.0", "s": "'a'", "none": "None", "big63": "2**63", "nbig63": "-2**63"}
    for inn, I in idx.items():
        body = (f"d = deque([1, 2, 3])\nres = [_k(lambda: d.insert({I}, 9)), list(d), _k(lambda: deque([1], maxlen=1).insert({I}, 2)),"
                f" _k(lambda: deque().insert({I}, 7)), _k(lambda: deque([0], maxlen=5).insert({I}, 8))]")
        row(c, f"r2_deque_insert_{inn}", dsetup + body + "\n", "res")
    row(c, "r2_deque_insert_arity", dsetup + "d = deque([1])\nres = [_k(lambda: d.insert()), _k(lambda: d.insert(1)), _k(lambda: d.insert(1, 2, 3)), _k(lambda: d.insert(1, x=2)), _k(lambda: deque.insert(d, 0, 5)), list(d), _k(lambda: getattr(d, 'insert')(0, 6)), list(d), 'insert' in dir(d)]\n", "res")
    row(c, "r2_deque_ops", dsetup + "d = deque()\nd.append(1); d.appendleft(2)\nres = [repr(d), len(d), d[0], d[-1], d.pop(), d.popleft(), _k(lambda: d.pop()), _k(lambda: d.popleft()), _k(lambda: d[0])]\n"
        "d = deque([1, 2, 3], 2)\nres += [repr(d), d.maxlen]\nd.extend([4, 5]); res.append(repr(d))\nd.extendleft([6]); res.append(repr(d))\nd.rotate(1); res.append(repr(d))\nd.clear(); res += [repr(d), bool(d), _k(lambda: deque([1, 2])[1:2]), _k(lambda: deque([1, 2]).insert(0, 3)[1:2])]\n", "res")
    # ---- (d) range: the length rule at the ssize_t edge -----------------------------------------------------------
    RANGEDEV = ("a range is a materialised array on the JS target: a range of more than 2**32-1 items raises "
                "OverflowError('range() result has too many items') at construction, where CPython builds it lazily "
                "and only `len()` raises -- documented value-domain limit (#543 builtin_range_maxsize)")
    rsetup = "import sys\n"
    row(c, "r2_range_len", rsetup + "res = [len(range(0, 10**20, 10**19)), range(0, 10**20, 10**19)[-1], 10**20 - 1 in range(0, 10**20, 10**19), len(range(10, 0)), len(range(0, 7, -1)), len(range(-5, 5, 3)), _k(lambda: len(range(0, 10, 0))), range(2**53, 2**53 + 3)[1], list(range(2**63 - 3, 2**63)), len(range(-2**63, -2**63 + 2))]\n", "res")
    row(c, "r2_range_maxsize", rsetup + "res = [_k(lambda: len(range(sys.maxsize + 1))), _k(lambda: len(range(0, sys.maxsize, 1))), _k(lambda: range(2**32)[5]), _k(lambda: 7 in range(2**40))]\n", "res", xfail=RANGEDEV)
    # ---- (e) #579: dir() of a float lists CPython's float attributes (pinned; fixed on main by J2a r4) ----------
    row(c, "r2_dir_float", VALUE_CLASSES + "res = [[n for n in dir(1.5) if not n.startswith('_')], [n for n in dir(float) if not n.startswith('_')], 'toFixed' in dir(2.0), 'hex' in dir(0.0), 'fromhex' in dir(FloatSub(1.5)), [n for n in dir(-0.0) if not n.startswith('_')] == [n for n in dir(1e300) if not n.startswith('_')], 'conjugate' in dir(float('nan'))]\n", "res")


# =================================================================================================================
# R3: the exception authority (#545 residuals: builtin exception classes as type objects, implicit chaining,
#     bare `raise` without an active exception, sys.exc_info)
# =================================================================================================================
def gen_r3():
    import builtins
    import re as _re
    c = "jsc1_r3.json"
    # ---- (a) the builtin exception tree, walked from BaseException.__subclasses__() (CPython introspection) ---------
    rt = (HERE.parent.parent / "runtime" / "src" / "runtime.js").read_text(encoding="utf-8")
    reg = _re.search(r"function __pyExcByName\(n\) \{.*?for \(const c of \[(.*?)\]\)", rt, _re.S).group(1)
    shipped = {("TypeError" if n.strip() == "TypeError_" else n.strip()) for n in reg.replace("\n", " ").split(",") if n.strip()}
    tree, todo = [], [BaseException]
    while todo:
        k = todo.pop(0)
        if getattr(builtins, k.__name__, None) is k and k.__name__ not in [t.__name__ for t in tree]:
            tree.append(k)
        todo.extend(sorted(k.__subclasses__(), key=lambda t: t.__name__))
    unshipped = [k.__name__ for k in tree if k.__name__ not in shipped]
    NOTES.append(f"R3 (a): {len(unshipped)} builtin exception classes the runtime does not define (not swept): {', '.join(unshipped)}")
    TYPEERR_ID = ("the builtin `TypeError` name is bound per module: the runtime's TypeError class where the module imports it "
                  "(an except / raise / class base), the JS global elsewhere, so `type(e) is TypeError` / `C.__mro__.index(C)` "
                  "with C the JS global differ (pre-existing codegen split, jsc1 R3 backlog B-R3e); type(), MRO, isinstance "
                  "and issubclass agree")
    setup = "def names(t): return [k.__name__ for k in t]\n"
    for k in tree:
        if k.__name__ not in shipped:
            continue
        C = k.__name__
        # (the instance path needs a constructible instance: every shipped class takes positional args)
        inst = "None" if C.startswith("Unicode") and C != "UnicodeError" and C != "UnicodeWarning" else "names(type(C()).__mro__) == names(C.__mro__)"
        body = (f"C = {C}\nclass S(C): pass\nclass S2(S): pass\ndef par(t): return t.__mro__\nbox = [C]\n"
                "res = [C.__name__, C.__qualname__, C.__module__, names(C.__mro__), names(C.__bases__), C.__base__.__name__,"
                " C.__mro__ is C.__mro__, C.__mro__[-1] is object, C.__mro__[0] is C, type(C.__mro__).__name__,"
                " type(C.__bases__).__name__, all(issubclass(C, b) for b in C.__mro__), names(S.__mro__), names(S2.__bases__),"
                f" S.__mro__[1] is C, {inst}, names(getattr(C, '__mro__')),"
                " hasattr(C, '__mro__'), hasattr(C, '__bases__'), names(par(C)), names(box[0].__bases__),"
                " [k.__name__ for k in C.__mro__ if k is not object] == names(C.__mro__)[:-1], len(C.__mro__),"
                " len(C.__mro__), _k(lambda: C.nonexistent_attr), repr(C), repr(C.__mro__[-1]),"
                " _k(lambda: C.__mro__.index(C)), (C.__base__ is C.__bases__[0])]")
        row(c, f"r3_exctype_{C}", setup + body + "\n", "res", xfail=TYPEERR_ID if C == "TypeError" else None)
    row(c, "r3_exctype_object_root", setup + "res = [BaseException.__bases__ == (object,), BaseException.__base__ is object,"
        " names(BaseException.__mro__), object.__bases__, names(Exception.__mro__), ZeroDivisionError.__mro__[1].__name__,"
        " KeyError.__bases__[0].__name__, ArithmeticError in ZeroDivisionError.__mro__, LookupError in KeyError.__mro__]\n", "res")

    # ---- (b) implicit chaining: __context__ / __cause__ / __suppress_context__ ------------------------------------
    obs = ("def ob(e):\n    return (type(e).__name__, repr(e.__context__), repr(e.__cause__), e.__suppress_context__,"
           " type(e.__context__).__name__, e.__context__ is None or isinstance(e.__context__, BaseException))\n"
           "def cap(f):\n    try:\n        f()\n    except BaseException as e:\n        return ob(e)\n    return 'no raise'\n")
    excs = {"value": "ValueError('a')", "key": "KeyError('k')", "user": "E('u')", "noargs": "RuntimeError()", "zde": "ZeroDivisionError('z')"}
    shapes = {
        # raise a new exception inside a handler (named / unnamed binding)
        "inhandler": "def f():\n    try:\n        raise {A}\n    except BaseException:\n        raise {B}\n",
        "inhandler_named": "def f():\n    try:\n        raise {A}\n    except BaseException as x:\n        raise {B}\n",
        "from": "def f():\n    try:\n        raise {A}\n    except BaseException as x:\n        raise {B} from x\n",
        "from_none": "def f():\n    try:\n        raise {A}\n    except BaseException:\n        raise {B} from None\n",
        "from_other": "def f():\n    try:\n        raise {A}\n    except BaseException:\n        raise {B} from TypeError('t')\n",
        "from_class": "def f():\n    try:\n        raise {A}\n    except BaseException:\n        raise {B} from IndexError\n",
        # a runtime error (not a raise statement) inside the handler
        "implicit_err": "def f():\n    try:\n        raise {A}\n    except BaseException:\n        return 1 // 0\n",
        "implicit_key": "def f():\n    try:\n        raise {A}\n    except BaseException:\n        return dict()['missing']\n",
        # raised in a function CALLED from the handler
        "callee": "def g():\n    raise {B}\ndef f():\n    try:\n        raise {A}\n    except BaseException:\n        g()\n",
        # nested handlers: the innermost handled exception is the context
        "nested": "def f():\n    try:\n        raise {A}\n    except BaseException:\n        try:\n            raise TypeError('mid')\n        except TypeError:\n            raise {B}\n",
        # bare re-raise keeps the handled exception (its own context unchanged)
        "reraise": "def f():\n    try:\n        raise {A}\n    except BaseException:\n        raise\n",
        "reraise_named": "def f():\n    try:\n        raise {A}\n    except BaseException as x:\n        raise x\n",
        # an exception raised OUTSIDE any handler has no context
        "plain": "def f():\n    raise {B}\n",
        "after_handler": "def f():\n    try:\n        raise {A}\n    except BaseException:\n        pass\n    raise {B}\n",
        # through a with-body and a loop inside the handler
        "loop": "def f():\n    try:\n        raise {A}\n    except BaseException:\n        for i in range(3):\n            if i == 1:\n                raise {B}\n",
        "method": "class M:\n    def m(self):\n        try:\n            raise {A}\n        except BaseException:\n            raise {B}\ndef f():\n    M().m()\n",
        "module_level_like": "def f():\n    try:\n        try:\n            raise {A}\n        except BaseException:\n            raise {B}\n    except BaseException as y:\n        raise y\n",
    }
    for an, A in (("value", excs["value"]), ("user", excs["user"])):
        for bn, B in excs.items():
            for sn, S in shapes.items():
                body = "class E(Exception): pass\n" + obs + S.replace("{A}", A).replace("{B}", B) + "res = cap(f)\n"
                row(c, f"r3_chain_{sn}_{an}_{bn}", body, "res")
    # the default attributes of a fresh exception, and their assignment protocol
    row(c, "r3_chain_defaults", "class E(Exception): pass\n"
        "e = ValueError('x')\nu = E()\n"
        "res = [e.__context__, e.__cause__, e.__suppress_context__, u.__context__, u.__suppress_context__]\n"
        "e.__cause__ = KeyError('c')\nres += [repr(e.__cause__), e.__suppress_context__]\n"
        "e.__context__ = TypeError('t')\nres += [repr(e.__context__)]\n"
        "e.__cause__ = None\nres += [e.__cause__, e.__suppress_context__]\n"
        "e.__suppress_context__ = False\nres += [e.__suppress_context__]\n"
        "res += [_k(lambda: setattr(e, '__cause__', 5)), _k(lambda: setattr(e, '__context__', 'x'))]\n", "res")

    # ---- (b2) exceptions the RUNTIME raises (not a raise statement): their type object, identity and hierarchy ------
    producers = {
        "add_str": "1 + 'a'", "len_int": "len(5)", "call_none": "None()", "lt_list_int": "[] < 1", "zde": "1 / 0",
        "key": "{}['x']", "index": "[][0]", "attr": "(None).foo", "value": "int('x')", "stop": "next(iter([]))",
        "raise_te": "raise_te()", "unhash": "{[]: 1}", "iter_int": "iter(5)", "neg_sqrt": "math.sqrt(-1)",
        "unpack": "unpack()", "str_idx": "'ab'[5]", "overflow": "math.exp(1000)", "mod_zero": "5 % 0",
    }
    psetup = ("import math\ndef raise_te():\n    raise TypeError('t')\ndef unpack():\n    a, b = [1]\n"
              "def names(t): return [k.__name__ for k in t]\n"
              "def grab(f):\n    try:\n        f()\n    except BaseException as e:\n        return e\n")
    for pn, P in producers.items():
        ns = {}
        exec(psetup, ns)
        te = isinstance(eval(f"grab(lambda: {P})", ns), TypeError)
        # (the identity cells of a TypeError are the pinned per-module binding, below: compared everywhere else)
        ident = ("" if te else " T is TypeError, T is ValueError, T is ZeroDivisionError, T is KeyError, T is AttributeError,"
                 " type(e) in (TypeError, ValueError, ZeroDivisionError, KeyError, IndexError, AttributeError, StopIteration, OverflowError),"
                 " _k(lambda: T.__mro__.index(T)),")
        body = (f"e = grab(lambda: {P})\nT = type(e)\n"
                "res = [T.__name__, T is type(e), names(T.__mro__), names(T.__bases__), T.__module__, T.__qualname__,"
                " isinstance(e, Exception), isinstance(e, BaseException), isinstance(e, T), issubclass(T, Exception),"
                " issubclass(T, BaseException), repr(T), e.__context__, e.__cause__, e.__suppress_context__," + ident +
                " len(e.args) <= 1, T.__mro__[0].__name__, T.__base__.__name__, type(T.__mro__).__name__]")
        row(c, f"r3_runtime_raised_{pn}", psetup + body + "\n", "res")
        if te:
            row(c, f"r3_runtime_raised_{pn}_identity", psetup + f"e = grab(lambda: {P})\nT = type(e)\n"
                "res = [T is TypeError, type(e) in (TypeError, ValueError), _k(lambda: T.__mro__.index(TypeError))]\n", "res", xfail=TYPEERR_ID)
    # the TypeError VALUE in every position (the JS global on this target): class / call / isinstance / except
    row(c, "r3_typeerror_value", "class S(TypeError): pass\ndef names(t): return [k.__name__ for k in t]\n"
        "def cat(f):\n    try:\n        f()\n    except TypeError as e:\n        return ('TypeError', type(e).__name__)\n    except Exception as e:\n        return ('Exception', type(e).__name__)\n"
        "res = [type(TypeError()).__name__, type(TypeError('x')).__mro__[1] is Exception, isinstance(TypeError(), Exception),"
        " issubclass(TypeError, Exception), issubclass(S, TypeError), issubclass(S, Exception), names(S.__mro__), S.__module__,"
        " TypeError.__module__, TypeError.__qualname__, cat(lambda: 1 + 'a'), cat(lambda: S('s')), isinstance(S(), TypeError),"
        " TypeError.__mro__[0].__name__, len(TypeError.__mro__), repr(TypeError), repr(S),"
        " type(S()) is S, Exception in S.__mro__, _k(lambda: TypeError.nonexistent)]\n", "res")
    # the per-module binding of the name itself (a module that never imports the runtime class: the JS global)
    row(c, "r3_typeerror_identity", "res = [type(TypeError()) is TypeError, type(TypeError('x')) is TypeError,"
        " TypeError in TypeError.__mro__, TypeError.__mro__[0] is TypeError]\n", "res", xfail=TYPEERR_ID)

    # ---- (c) bare `raise` with and without an active exception; sys.exc_info -----------------------------------------
    bsetup = "import sys\n"
    row(c, "r3_bare_raise", bsetup +
        "def top():\n    raise\n"
        "def in_handler():\n    try:\n        raise KeyError('k')\n    except KeyError:\n        raise\n"
        "def helper():\n    raise\n"
        "def via_helper():\n    try:\n        raise ValueError('v')\n    except ValueError:\n        helper()\n"
        "def after():\n    try:\n        raise ValueError('v')\n    except ValueError:\n        pass\n    raise\n"
        "def nested_def():\n    try:\n        raise ValueError('v')\n    except ValueError:\n        def inner():\n            raise\n        return inner\n"
        "def info():\n    try:\n        raise KeyError('k')\n    except KeyError:\n        t, v, tb = sys.exc_info()\n        return (t.__name__, v.args, tb is None)\n"
        "def info_after():\n    try:\n        raise KeyError('k')\n    except KeyError:\n        pass\n    return sys.exc_info()\n"
        "def info_callee():\n    try:\n        raise KeyError('k')\n    except KeyError:\n        return helper_info()\n"
        "def helper_info():\n    return type(sys.exception()).__name__\n"
        "res = [_k(top), _k(in_handler), _k(via_helper), _k(after), _k(nested_def()), _k(info), _k(info_after), _k(info_callee)]\n", "res")
    gen_r3b(c)
    row(c, "r3_bare_raise_nosys",
        "def top():\n    raise\n"
        "def helper():\n    raise\n"
        "def via_helper():\n    try:\n        raise ValueError('v')\n    except ValueError:\n        helper()\n"
        "def in_handler():\n    try:\n        raise KeyError('k')\n    except KeyError:\n        raise\n"
        "res = [_k(top), _k(via_helper), _k(in_handler)]\n", "res")


# =================================================================================================================
# R3 round 2: the axes come from CPython's table --
# raise site x boundary (where the handled-exception slot is pushed: except body, exceptional finally, `with`
# cleanup, a generator's own slot) x context preset {unset, None, another exception, a cycle through the handled
# exception, a pre-existing cycle} x `from` {absent, an instance, None, a class, a non-exception, a native error}.
# Each row is one (boundary, site) cell over all of the site's variants; the observation is the full chain
# (type, args, str, __suppress_context__, then __context__ and __cause__ recursively, cycles by identity).
# =================================================================================================================
R3B_OBS = (
    "import sys\n"
    "def chain(e, anc=()):\n"
    "    if e is None:\n"
    "        return None\n"
    "    for a in anc:\n"
    "        if a is e:\n"
    "            return ('<cycle>', type(e).__name__)\n"
    "    anc = anc + (e,)\n"
    "    return (type(e).__name__, repr(e.args), str(e), e.__suppress_context__, chain(e.__context__, anc), chain(e.__cause__, anc))\n"
    "def cap(f):\n"
    "    try:\n"
    "        r = f()\n"
    "    except BaseException as e:\n"
    "        return chain(e)\n"
    "    return ('no raise', repr(r))\n"
    "class H(Exception): pass\n"
    "class K(Exception): pass\n"
    "class W(Exception): pass\n"
    "class NotExc: pass\n"
    "def g_raise():\n    _js = None\n    raise K('g')\n"
    "def g_catch():\n    _js = None\n    try:\n        raise K('i')\n    except K:\n        raise\n"
)
# the `from` operands (do_raise's cause arm: absent, an instance, None, an exception class, a non-exception value,
# a non-exception class, a native JS error on this target)
R3B_FROM = {"": "", "inst": " from IndexError('c')", "none": " from None", "cls": " from IndexError",
            "bad": " from 5", "badcls": " from NotExc", "native": " from TypeError('t')"}
# the context presets of a SAVED exception (raised again by `raise saved`); `cyc` puts the saved exception on the
# handled exception's own context chain (errors.c's cycle cut); `pre` gives the handled exception a pre-existing
# context cycle that does not reach the value (Floyd's stop)
R3B_PRESET = {
    "unset": "saved = K('s')\n",
    "none": "saved = K('s')\nsaved.__context__ = None\n",
    "other": "saved = K('s')\nsaved.__context__ = OSError('o')\n",
    "cyc": "saved = K('s')\ncur = sys.exception()\nif cur is not None:\n    cur.__context__ = saved\n",
    "pre": ("saved = K('s')\na = OSError('a')\nb = OSError('b')\na.__context__ = b\nb.__context__ = a\n"
            "cur = sys.exception()\nif cur is not None:\n    cur.__context__ = a\n"),
    "self": "saved = sys.exception()\nif saved is None:\n    saved = K('nocur')\n",
    # a PREVIOUSLY RAISED exception (its context decided once already) raised again: SetObject overwrites
    "raised": "try:\n    raise K('s')\nexcept K as x0:\n    saved = x0\n",
    "raised_ctx": ("try:\n    try:\n        raise OSError('o')\n    except OSError:\n        raise K('s')\n"
                   "except K as x0:\n    saved = x0\n"),
}


def _r3b_sites():
    """site name -> list of (variant id, statement block that raises)."""
    s = {}
    s["inst"] = [(fn, f"raise K('n'){fs}\n") for fn, fs in R3B_FROM.items()]
    s["cls"] = [(fn, f"raise K{fs}\n") for fn, fs in R3B_FROM.items()]
    s["native"] = [(fn, f"raise TypeError('n'){fs}\n") for fn, fs in R3B_FROM.items()] + [("empty", "raise TypeError()\n")]
    s["saved"] = [(f"{pn}_{fn}", pre + f"raise saved{fs}\n") for pn, pre in R3B_PRESET.items()
                  for fn, fs in (("", ""), ("inst", " from IndexError('c')"))]
    s["runtime"] = [("key", "{}['k']\n"), ("call", "None()\n"), ("int", "int('x')\n"), ("add", "1 + 'a'\n"),
                    ("name", "nope_name_q\n"), ("unbound", "_u = zz\nzz = 1\n")]
    s["callee"] = [("raise", "g_raise()\n"), ("catch", "g_catch()\n")]
    s["bare"] = [("", "raise\n")]
    s["assert"] = [("", "assert False, 'm'\n")]
    s["bad"] = [("int", "raise 5\n"), ("cls", "raise NotExc\n"), ("inst", "raise NotExc()\n")]
    return s


def _ind(block, n):
    return "".join(" " * n + ln + "\n" for ln in block.rstrip("\n").split("\n"))


# boundary name -> (kernel template with @SITE@ at column 0 of an indented placeholder line, indent of the site)
R3B_BOUNDARIES = {
    "top": ("def f():\n@SITE@", 4),
    "except": ("def f():\n    try:\n        raise H('h')\n    except BaseException as h:\n@SITE@", 8),
    "except_unnamed": ("def f():\n    try:\n        raise H('h')\n    except H:\n@SITE@", 8),
    "inner_nomatch": ("def f():\n    try:\n        raise H('h')\n    except BaseException:\n        try:\n@SITE@"
                      "        except ZeroDivisionError:\n            pass\n", 12),
    "inner_reraise": ("def f():\n    try:\n        raise H('h')\n    except BaseException:\n        try:\n@SITE@"
                      "        except BaseException:\n            raise\n", 12),
    "nested_handlers": ("def f():\n    try:\n        raise H('h')\n    except BaseException:\n        try:\n"
                        "            raise W('j')\n        except W:\n@SITE@", 12),
    "after_handler": ("def f():\n    try:\n        raise H('h')\n    except BaseException:\n        pass\n@SITE@", 4),
    "finally_exc": ("def f():\n    try:\n        raise H('h')\n    finally:\n@SITE@", 8),
    "finally_noexc": ("def f():\n    try:\n        pass\n    finally:\n@SITE@", 8),
    "finally_in_handler": ("def f():\n    try:\n        raise H('h')\n    except BaseException:\n        try:\n            pass\n"
                           "        finally:\n@SITE@", 12),
    "finally_exc_in_handler": ("def f():\n    try:\n        raise H('h')\n    except BaseException:\n        try:\n"
                               "            raise W('j')\n        finally:\n@SITE@", 12),
    "finally_after_except": ("def f():\n    try:\n        raise H('h')\n    except ZeroDivisionError:\n        pass\n"
                             "    finally:\n@SITE@", 8),
    "with_exit": ("class CMX:\n    def __enter__(self):\n        return self\n    def __exit__(self, t, v, tb):\n        _js = None\n@SITE@"
                  "def f():\n    with CMX():\n        raise H('h')\n", 8),
    "with_exit_noexc": ("class CMX:\n    def __enter__(self):\n        return self\n    def __exit__(self, t, v, tb):\n        _js = None\n@SITE@"
                        "def f():\n    with CMX():\n        pass\n", 8),
    "with_body_in_handler": ("class CMN:\n    def __enter__(self):\n        return self\n    def __exit__(self, t, v, tb):\n"
                             "        return None\ndef f():\n    try:\n        raise H('h')\n    except BaseException:\n"
                             "        with CMN():\n@SITE@", 12),
    "gen_handler": ("def gen():\n    try:\n        raise H('h')\n    except BaseException:\n@SITE@    yield 1\n"
                    "def f():\n    next(gen())\n", 8),
    "gen_outer_from_handler": ("def gen():\n    yield 0\n@SITE@    yield 1\ndef f():\n    g = gen()\n    next(g)\n"
                               "    try:\n        raise W('w')\n    except BaseException:\n        next(g)\n", 4),
    "gen_susp_from_handler": ("def gen():\n    try:\n        raise H('h')\n    except BaseException:\n        yield 1\n@SITE@"
                              "    yield 2\ndef f():\n    g = gen()\n    next(g)\n    try:\n        raise W('w')\n"
                              "    except BaseException:\n        next(g)\n", 8),
    "gen_susp_from_top": ("def gen():\n    try:\n        raise H('h')\n    except BaseException:\n        yield 1\n@SITE@"
                          "    yield 2\ndef f():\n    g = gen()\n    next(g)\n    next(g)\n", 8),
    "method_class_in_handler": ("def mk():\n    try:\n        raise H('d')\n    except BaseException:\n        class C:\n"
                                "            def m(self):\n                _js = None\n@SITE@        return C\nC = mk()\ndef f():\n    try:\n"
                                "        raise W('w')\n    except BaseException:\n        C().m()\n", 16),
    "callee_from_handler": ("def inner():\n    _js = None\n@SITE@def f():\n    try:\n        raise H('h')\n    except BaseException:\n"
                            "        inner()\n", 4),
    "else_in_handler": ("def f():\n    try:\n        raise H('h')\n    except BaseException:\n        try:\n            pass\n"
                        "        except ZeroDivisionError:\n            pass\n        else:\n@SITE@", 12),
    "loop_in_handler": ("def f():\n    try:\n        raise H('h')\n    except BaseException:\n        for i in range(2):\n"
                        "            if i == 1:\n@SITE@", 16),
}


def gen_r3b(c):
    sites = _r3b_sites()
    for bn, (tmpl, ind) in R3B_BOUNDARIES.items():
        for sn, variants in sites.items():
            body = R3B_OBS
            calls = []
            for i, (vn, block) in enumerate(variants):
                # (`_js = None`: a list keeps each kernel on the JS path; a raise-only def is admitted to WASM, whose
                # glue re-raises a user exception class as a name-tagged Error on main and head alike: backlog B-R3c)
                k = tmpl.replace("@SITE@", _ind(block, ind)).replace("def f():\n", f"def f{i}():\n    _js = None\n")
                k = k.replace("class CMX:", f"class CMX{i}:").replace("with CMX():", f"with CMX{i}():")
                k = k.replace("def gen():", f"def gen{i}():").replace("gen())", f"gen{i}())").replace("g = gen()", f"g = gen{i}()")
                k = k.replace("def inner():", f"def inner{i}():").replace("inner()\n", f"inner{i}()\n")
                k = k.replace("def mk():", f"def mk{i}():").replace("C = mk()", f"C{i} = mk{i}()").replace("C().m()", f"C{i}().m()")
                body += k
                calls.append(f"cap(f{i})")
            row(c, f"r3b_{bn}_{sn}", body + "res = [" + ", ".join(calls) + "]\n", "res")

    # ---- generator throw / close: chained only against the generator's OWN handled exception -------------------
    gens = {
        "out": "def gen():\n    yield 1\n    yield 2\n",
        "inh": "def gen():\n    try:\n        raise H('g')\n    except BaseException:\n        yield 1\n    yield 2\n",
        "fin": "def gen():\n    try:\n        yield 1\n    finally:\n        raise K('fin')\n",
        "genexit": "def gen():\n    try:\n        yield 1\n    except GeneratorExit:\n        raise K('ge')\n",
        "inh_fin": ("def gen():\n    try:\n        raise H('g')\n    except BaseException:\n        try:\n            yield 1\n"
                    "        finally:\n            raise K('fin2')\n"),
        "catch_new": "def gen():\n    try:\n        yield 1\n    except BaseException:\n        raise K('caught')\n",
        "catch_bare": "def gen():\n    try:\n        yield 1\n    except BaseException:\n        raise\n",
        "unstarted": "def gen():\n    yield 1\n",
        # a `yield from` delegate gets the throw (CPython hands it the raw arguments) / a close that returns a value
        "yf": "def inner():\n    try:\n        yield 1\n    except BaseException:\n        raise K('inner')\ndef gen():\n    yield from inner()\n",
        "genexit_ret": "def gen():\n    try:\n        yield 1\n    except GeneratorExit:\n        return 5\n",
        "genexit_none": "def gen():\n    try:\n        yield 1\n    except GeneratorExit:\n        return\n",
        "genexit_ignored": "def gen():\n    try:\n        yield 1\n    except GeneratorExit:\n        yield 2\n",
        "done": "def gen():\n    return\n    yield 1\n",
    }
    ops = {"throw_inst": "g.throw(K('t'))", "throw_cls": "g.throw(K)", "throw_saved": "g.throw(saved)",
           "throw_self": "g.throw(sys.exception() or K('nocur'))", "close": "g.close()"}
    for gn, G in gens.items():
        for cn in ("top", "handler"):
            body = R3B_OBS + G
            calls = []
            for i, (on, O) in enumerate(ops.items()):
                start = "" if gn == "unstarted" else ("    for _ in g:\n        pass\n" if gn == "done" else "    next(g)\n")
                if cn == "top":
                    call = f"    return {O}\n"
                else:
                    call = f"    try:\n        raise W('w')\n    except BaseException:\n        return {O}\n"
                body += (f"def f{i}():\n    saved = K('s')\n    saved.__context__ = OSError('o')\n    g = gen()\n" + start + call)
                calls.append(f"cap(f{i})")
            row(c, f"r3b_genop_{gn}_{cn}", body + "res = [" + ", ".join(calls) + "]\n", "res")

    # ---- the MRO authority: multi-base exception classes (C3 through the type-level MRO; __base__ = best_base) ---
    # round 4 (RCA R4-2 M-MRO-claim): a class with several exception bases is type_new's decision (best_base on the
    # base objects, runtime.js `__pyBestBase`); its generated pair matrix is `gen_r3d` (`r3d_mro_*`).
    classes = ("class Mixin: pass\nclass PlainA: pass\nclass PlainB: pass\nclass MyErr(Exception): pass\n"
               "class Plain: pass\nclass PlainSub(PlainA): pass\nclass CplxMix(Mixin, complex): pass\n"
               "class Three(Mixin, ValueError): pass\nclass ThreeSub(Three): pass\nAlias3 = Three\nclass ViaAlias(Alias3): pass\n"
               "class TEM(TypeError, Mixin): pass\n"
               "class PlainAB(PlainA, PlainB): pass\n"
               "class IntMix(Mixin, int): pass\nclass Single(ValueError): pass\nclass SingleSub(Single, Mixin): pass\n"
               "class MyTE(TypeError): pass\nclass MixErr(Mixin, MyErr): pass\n")
    probes = ("ValueError, KeyError, LookupError, Exception, BaseException, AttributeError, OSError, TypeError,"
              " StopIteration, Mixin, MyErr, PlainA, PlainB, int, object, Single")
    qsetup = (classes + "def names(t): return [k.__name__ for k in t]\n"
              f"PROBES = [{probes}]\n"
              "EXC_PROBES = [ValueError, KeyError, LookupError, Exception, BaseException, AttributeError, OSError, TypeError,"
              " StopIteration, MyErr, Single]\n"
              "def catch(C, X):\n    try:\n        raise C()\n    except X:\n        return True\n    except BaseException:\n        return False\n")
    for C in ("PlainSub", "CplxMix", "Three", "ThreeSub", "ViaAlias", "TEM", "PlainAB", "IntMix",
              "Single", "SingleSub", "MyTE", "MixErr", "ValueError", "TypeError", "KeyError", "OSError"):
        exc = C not in ("PlainAB", "IntMix", "Plain", "PlainSub", "CplxMix")
        q = (f"C = {C}\nres = [names(C.__mro__), names(C.__bases__), C.__base__.__name__, hasattr(C, '__base__'),"
             " [issubclass(C, X) for X in PROBES], [isinstance(C(), X) for X in PROBES]"
             + (", [catch(C, X) for X in EXC_PROBES], catch(C, (KeyError, ZeroDivisionError)), catch(C, (MyErr, LookupError))" if exc else "")
             + "]\n")
        row(c, f"r3b_mro_{C}", qsetup + q, "res")
    # the STATIC `except` legs (a builtin name; a compiled class known at compile time) on a multi-base class whose
    # JS prototype chain is its first base only
    st = []
    for C in ("Three", "ThreeSub", "ViaAlias", "TEM", "SingleSub", "MixErr"):
        for X in ("LookupError", "KeyError", "ValueError", "AttributeError", "TypeError", "MyErr", "Single", "Exception"):
            st.append(f"def s_{C}_{X}():\n    try:\n        raise {C}()\n    except {X}:\n        return True\n"
                      "    except BaseException:\n        return False\n")
    row(c, "r3b_mro_static_except", qsetup + "".join(st)
        + "res = [" + ", ".join(f"s_{C}_{X}()" for C in ("Three", "ThreeSub", "ViaAlias", "TEM", "SingleSub", "MixErr")
                                for X in ("LookupError", "KeyError", "ValueError", "AttributeError", "TypeError", "MyErr", "Single", "Exception")) + "]\n", "res")
    # an `await` inside a handler of a NATIVE `async function` (non-protocol coroutine mode): another task resumed
    # while this one is suspended must NOT see this task's handled exception (review r34b B2; the round-2 D24 leak)
    row(c, "r3b_async_interleave", "import asyncio\nasync def task(name, d):\n    try:\n        raise ValueError(name)\n"
        "    except ValueError:\n        await asyncio.sleep(d)\n        try:\n            raise KeyError(name + '-k')\n"
        "        except KeyError as e:\n            return (name, repr(e.__context__))\n"
        "async def main():\n    return await asyncio.gather(task('a', 0.01), task('b', 0.02))\n"
        "res = asyncio.run(main())\n", "res")
    row(c, "r3b_async_gen_await", "import asyncio\nasync def agen():\n    try:\n        raise ValueError('h')\n"
        "    except ValueError:\n        await asyncio.sleep(0)\n        try:\n            raise KeyError('k')\n"
        "        except KeyError as e:\n            yield repr(e.__context__)\n"
        "async def main():\n    out = []\n    async for v in agen():\n        out.append(v)\n    return out\n"
        "res = asyncio.run(main())\n", "res")
    gen_r3c(c)
    gen_r3d(c)
    gen_r3e(c)
    gen_r3f(c)
    row(c, "r3b_mro_module_setter", "class E(Exception): pass\nclass F(E): pass\nE.__module__ = 'mymod'\n"
        "E.__qualname__ = 'Q'\nres = [E.__module__, F.__module__, E.__qualname__, F.__qualname__, ValueError.__module__,"
        " ValueError.__qualname__, TypeError.__module__]\n", "res")
    # native JS errors (the builtin `TypeError` value here): args, isinstance / issubclass arms
    # a module that never names TypeError as a class base / in an except: the name is the JS global, and a
    # `TypeError(...)` it raises is a NATIVE JS error (known-limitations D22): every isinstance / issubclass arm
    row(c, "r3b_native_typeerror_global", "class Other(Exception): pass\ne = TypeError('m')\ne0 = TypeError()\n"
        "e2 = TypeError('q')\ne2.args = ('x', 1)\n"
        "res = [e.args, e0.args, str(e0), isinstance(e, TypeError), isinstance(e, ValueError), isinstance(e, Other),"
        " isinstance(e, (ValueError, TypeError)), isinstance(e, Exception), isinstance(e, BaseException),"
        " isinstance(e, (Other, KeyError)), issubclass(TypeError, ValueError), issubclass(TypeError, Exception),"
        " e.__context__, e.__cause__, e.__suppress_context__, e2.args]\n", "res")
    row(c, "r3b_native_typeerror", "class MyTE(TypeError): pass\nclass Other(Exception): pass\n"
        "e = TypeError('m')\ne0 = TypeError()\n"
        "res = [e.args, e0.args, str(e0), isinstance(e, TypeError), isinstance(e, ValueError), isinstance(e, Other),"
        " isinstance(e, (ValueError, TypeError)), isinstance(e, Exception), isinstance(MyTE('x'), TypeError),"
        " issubclass(MyTE, TypeError), issubclass(TypeError, ValueError), issubclass(MyTE, (Other, Exception)),"
        " e.__context__, e.__cause__, e.__suppress_context__]\n", "res")
    # __suppress_context__ is a Py_T_BOOL member
    vals = ("True", "False", "0", "1", "None", "'x'", "5", "[]")
    row(c, "r3b_suppress_setter", "def put(v):\n    e = ValueError('q')\n    e.__suppress_context__ = v\n"
        "    return e.__suppress_context__\n"
        "res = [" + ", ".join(f"_k(lambda: put({v}))" for v in vals) + "]\n", "res")


# =================================================================================================================
# R4: the bytes and generator representations (#542 residuals, #527 keywords, #528 residuals)
# =================================================================================================================
# =================================================================================================================
# R3 round 3: every generator / coroutine / async-generator frame OWNS its handled-
# exception state (genobject.c gen_send_ex2: linked on resume, unlinked at every suspension). Generated: activation
# kind (native coroutine, protocol-mode coroutine, async generator, generator) x where it suspends (after its handler,
# inside an except, inside a finally entered by an exception, inside a nested handler, inside an `async with` exit)
# x how it suspends (await, async for, an awaited comprehension, gather, twice, no real suspension) x who observes
# while it is suspended (another task, a generator driven by another task) -- each recording `__context__` and
# `sys.exc_info()` -- plus the activation's own view after it resumes (its exc_info, a raise's context, a bare raise).
# =================================================================================================================
R3C_SUSP = {
    "sleep": "await asyncio.sleep(0.02)",
    "twice": "await asyncio.sleep(0)\n{i}await asyncio.sleep(0.02)",
    "afor": "async for _v in slow():\n{i}    log.append(('A-v', _v))",
    "comp": "log.append(('A-comp', [x async for x in slow()]))",
    "gather": "await asyncio.gather(asyncio.sleep(0.02))",
    "noop": "await noop()",
}
R3C_OBS = {
    # another task raises / catches while A is suspended
    "task": ("async def B():\n    await asyncio.sleep(0)\n    log.append(('B-pre', repr(sys.exc_info()[1])))\n"
             "    try:\n        raise KeyError('b')\n    except KeyError as e:\n"
             "        log.append(('B-ctx', repr(e.__context__), repr(sys.exc_info()[1])))\n"
             "    log.append(('B-post', repr(sys.exc_info()[1])))\n"),
    # a generator driven by another task, while A is suspended
    "gen": ("def G():\n    try:\n        raise KeyError('g')\n    except KeyError as e:\n"
            "        yield ('G-ctx', repr(e.__context__), repr(sys.exc_info()[1]))\n"
            "    yield ('G-post', repr(sys.exc_info()[1]))\n"
            "async def B():\n    await asyncio.sleep(0)\n    for v in G():\n        log.append(v)\n"),
}
R3C_HEAD = ("import asyncio, sys\nlog = []\nasync def noop():\n    return None\n"
            "async def slow():\n    await asyncio.sleep(0.02)\n    yield 1\n"
            "def own(tag):\n    log.append((tag + '-info', repr(sys.exc_info()[1])))\n"
            "    try:\n        raise IndexError(tag)\n    except IndexError as e:\n"
            "        log.append((tag + '-ctx', repr(e.__context__)))\n")


def _r3c_body(place, susp, i):
    """A's statements (indented by `i`) for one placement around one suspension."""
    ind = " " * i
    def S(n):
        return " " * n + R3C_SUSP[susp].replace("{i}", " " * n) + "\n"
    if place == "handled":
        return (f"{ind}try:\n{ind}    raise ValueError('a')\n{ind}except ValueError:\n{ind}    pass\n" + S(i)
                + f"{ind}own('A')\n")
    if place == "except":
        return (f"{ind}try:\n{ind}    raise ValueError('a')\n{ind}except ValueError:\n" + S(i + 4)
                + f"{ind}    own('A')\n{ind}    try:\n{ind}        raise\n{ind}    except ValueError as r:\n"
                f"{ind}        log.append(('A-bare', repr(r)))\n{ind}own('A-out')\n")
    if place == "finally":
        return (f"{ind}try:\n{ind}    try:\n{ind}        raise ValueError('a')\n{ind}    finally:\n" + S(i + 8)
                + f"{ind}        own('A')\n{ind}except ValueError as r:\n{ind}    log.append(('A-caught', repr(r)))\n"
                f"{ind}own('A-out')\n")
    if place == "nested":
        return (f"{ind}try:\n{ind}    raise ValueError('a')\n{ind}except ValueError:\n{ind}    try:\n"
                f"{ind}        raise TypeError('a2')\n{ind}    except TypeError:\n" + S(i + 8)
                + f"{ind}        own('A')\n{ind}    own('A-mid')\n{ind}own('A-out')\n")
    if place == "with":
        # the `async with` cleanup: __aexit__ observes BEFORE its own suspension (after it: R3C residual row)
        return (f"{ind}try:\n{ind}    async with CM():\n{ind}        raise ValueError('a')\n"
                f"{ind}except KeyError as r:\n{ind}    log.append(('A-exit', repr(r), repr(r.__context__)))\n"
                f"{ind}own('A-out')\n")
    raise AssertionError(place)


def gen_r3c(c):
    cm = ("class CM:\n    async def __aenter__(self):\n        return self\n"
          "    async def __aexit__(self, t, v, tb):\n        log.append(('X-in', repr(sys.exc_info()[1])))\n"
          "        {S}\n        raise KeyError('x')\n")
    protocol = "async def _pf():\n    pass\n_pc = _pf()\n_pc.close()\n"
    places = ("handled", "except", "finally", "nested", "with")
    for mode in ("native", "proto"):
        for place in places:
            for susp in R3C_SUSP:
                if place == "with" and susp not in ("sleep", "noop"):
                    continue  # the with arm varies the cleanup's own await (sleep / none)
                if mode == "proto" and susp == "comp":
                    continue  # protocol mode refuses an await inside a comprehension (known-limitations D10)
                for on, obs in R3C_OBS.items():
                    a = "async def A():\n" + _r3c_body(place, susp, 4)
                    setup = (R3C_HEAD + (protocol if mode == "proto" else "")
                             + cm.replace("{S}", "await asyncio.sleep(0.02)" if susp == "sleep" else "await noop()")
                             + a + obs + "async def main():\n    await asyncio.gather(A(), B())\n    return log\n"
                             "res = asyncio.run(main())\n")
                    row(c, f"r3c_coro_{mode}_{place}_{susp}_{on}", setup, "res")
    # async generators: the suspension is an `await` or the generator's own `yield`, consumed by `async for`
    for place in ("handled", "except", "finally", "nested"):
        for susp in ("sleep", "afor", "yield", "noop"):
            for on, obs in R3C_OBS.items():
                body = _r3c_body(place, "sleep" if susp == "yield" else susp, 4)
                if susp == "yield":
                    body = body.replace("await asyncio.sleep(0.02)", "yield 'y'")
                ag = "async def AG():\n" + body + "    yield 'end'\n"
                setup = (R3C_HEAD + ag + obs + "async def A():\n    async for v in AG():\n        log.append(('A-got', v))\n"
                         "        await asyncio.sleep(0.02)\n"
                         "async def main():\n    await asyncio.gather(A(), B())\n    return log\n"
                         "res = asyncio.run(main())\n")
                row(c, f"r3c_agen_{place}_{susp}_{on}", setup, "res")
    # sync generators: suspended at a `yield`, observed by the caller and by another generator between resumptions
    for place in ("handled", "except", "finally", "nested"):
        body = _r3c_body(place, "sleep", 4).replace("await asyncio.sleep(0.02)", "yield 'y'")
        gsetup = ("import sys\nlog = []\n" + R3C_HEAD.split("async def noop")[0].replace("import asyncio, sys\nlog = []\n", "")
                  + "def own(tag):\n    log.append((tag + '-info', repr(sys.exc_info()[1])))\n"
                  "    try:\n        raise IndexError(tag)\n    except IndexError as e:\n"
                  "        log.append((tag + '-ctx', repr(e.__context__)))\n"
                  "def A():\n" + body + "    yield 'end'\n"
                  "def G():\n    try:\n        raise KeyError('g')\n    except KeyError as e:\n"
                  "        yield ('G-ctx', repr(e.__context__), repr(sys.exc_info()[1]))\n")
        for on, drive in (("caller", "g = A()\nlog.append(next(g))\nown('C')\nlog.extend(g)\n"),
                          ("gen", "g = A()\nlog.append(next(g))\nlog.extend(G())\nlog.extend(g)\n"),
                          ("handler", "g = A()\ntry:\n    raise OSError('h')\nexcept OSError:\n    log.append(next(g))\n"
                                      "    own('C')\nlog.extend(g)\n")):
            row(c, f"r3c_gen_{place}_{on}", gsetup + drive + "res = log\n", "res")
    # the AWAITER link (`_PyErr_StackItem.previous_item`): a coroutine AWAITED from a handler, observing after its OWN
    # first suspension, sees the awaiter's chain; a coroutine handed to a task does not
    resid = None
    row(c, "r3c_resid_awaited_inner", "import asyncio, sys\nlog = []\nasync def inner():\n    await asyncio.sleep(0)\n"
        "    log.append(('in-info', repr(sys.exc_info()[1])))\n    try:\n        raise KeyError('k')\n    except KeyError as e:\n"
        "        log.append(('in-ctx', repr(e.__context__)))\nasync def outer():\n    try:\n        raise ValueError('o')\n"
        "    except ValueError:\n        await inner()\n    return log\nres = asyncio.run(outer())\n", "res", xfail=resid)
    row(c, "r3c_resid_aexit_after_await", "import asyncio, sys\nlog = []\nclass CM:\n    async def __aenter__(self):\n"
        "        return self\n    async def __aexit__(self, t, v, tb):\n        await asyncio.sleep(0)\n"
        "        log.append(('X-after', repr(sys.exc_info()[1])))\n        raise KeyError('x')\nasync def outer():\n"
        "    try:\n        async with CM():\n            raise ValueError('a')\n    except KeyError as r:\n"
        "        log.append(('exit', repr(r.__context__)))\n    return log\nres = asyncio.run(outer())\n", "res", xfail=resid)
    row(c, "r3c_resid_awaited_inner_proto", "import asyncio, sys\nlog = []\nasync def inner():\n    await asyncio.sleep(0)\n"
        "    log.append(('in-info', repr(sys.exc_info()[1])))\nasync def outer():\n    try:\n        raise ValueError('o')\n"
        "    except ValueError:\n        await inner()\n    return log\nasync def _pf():\n    pass\n_pc = _pf()\n_pc.close()\n"
        "res = asyncio.run(outer())\n", "res")
    obsr = ("def rec(tag):\n    log.append((tag, repr(sys.exc_info()[1])))\n    try:\n        raise IndexError(tag)\n"
            "    except IndexError as e:\n        log.append((tag + '-ctx', repr(e.__context__)))\n")
    head = "import asyncio, sys\nlog = []\n" + obsr
    aw = {
        # three levels: outer -> mid -> leaf, each suspending before it observes
        "three_levels": ("async def leaf():\n    await asyncio.sleep(0)\n    rec('leaf')\n"
                         "async def mid():\n    try:\n        raise KeyError('m')\n    except KeyError:\n"
                         "        await asyncio.sleep(0)\n        await leaf()\n        rec('mid')\n    rec('mid-out')\n"
                         "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                         "        await mid()\n        rec('outer')\n    rec('outer-out')\n", "outer()"),
        # a coroutine handed to a TASK from inside a handler: driven by the loop (no awaiter)
        "gather_in_handler": ("async def leaf(n):\n    await asyncio.sleep(0)\n    rec('leaf%d' % n)\n"
                              "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                              "        await asyncio.gather(leaf(1), leaf(2))\n        rec('outer')\n", "outer()"),
        "ensure_future_in_handler": ("async def leaf():\n    await asyncio.sleep(0)\n    rec('leaf')\n"
                                     "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                                     "        t = asyncio.ensure_future(leaf())\n        await t\n        rec('outer')\n", "outer()"),
        # an awaited coroutine that completes, then the awaiter suspends again (the completion drops the chain)
        "complete_then_suspend": ("async def leaf():\n    await asyncio.sleep(0)\n    return 1\n"
                                  "async def a():\n    try:\n        raise ValueError('a')\n    except ValueError:\n"
                                  "        await leaf()\n        await asyncio.sleep(0.02)\n        rec('a')\n"
                                  "async def b():\n    await asyncio.sleep(0.01)\n    rec('b')\n"
                                  "async def outer():\n    await asyncio.gather(a(), b())\n", "outer()"),
        # an awaited coroutine that raises out of its own handler after suspending
        "inner_raises": ("async def leaf():\n    await asyncio.sleep(0)\n    raise KeyError('leaf')\n"
                         "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                         "        try:\n            await leaf()\n        except KeyError as e:\n"
                         "            log.append(('caught', repr(e), repr(e.__context__)))\n        rec('outer')\n", "outer()"),
        # an async generator DRIVEN from a handler (`async for` and `__anext__`), observing after its own await
        "agen_driven_for": ("async def ag():\n    await asyncio.sleep(0)\n    rec('ag')\n    yield 1\n    await asyncio.sleep(0)\n"
                            "    rec('ag2')\nasync def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                            "        async for _ in ag():\n            rec('body')\n        rec('outer')\n", "outer()"),
        # a coroutine created OUTSIDE the await operand, awaited later from a handler
        "created_before": ("async def leaf():\n    await asyncio.sleep(0)\n    rec('leaf')\n"
                           "async def outer():\n    c = leaf()\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                           "        await c\n", "outer()"),
        "created_two": ("async def leaf(t):\n    await asyncio.sleep(0)\n    rec(t)\n"
                        "async def outer():\n    c1 = leaf('c1')\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                        "        await leaf('direct')\n        await c1\n", "outer()"),
        # an awaited coroutine that hands coroutines to a TASK itself: it stays driven by its awaiter
        "gather_inside_awaited": ("async def leaf(n):\n    await asyncio.sleep(0)\n    rec('leaf%d' % n)\n"
                                  "async def inner():\n    await asyncio.gather(leaf(1))\n    rec('inner')\n"
                                  "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                                  "        await inner()\n", "outer()"),
        # an awaited coroutine that creates one coroutine BEFORE awaiting another (the operand's FIRST frame is linked)
        "inner_creates_then_awaits": ("async def leaf(t):\n    await asyncio.sleep(0)\n    rec(t)\n"
                                      "async def inner():\n    c = leaf('early')\n    await leaf('direct')\n    await c\n"
                                      "    await asyncio.sleep(0)\n    rec('inner')\n"
                                      "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                                      "        await inner()\n", "outer()"),
        # an awaited method coroutine and an awaited argument coroutine
        "method": ("class K:\n    async def m(self):\n        await asyncio.sleep(0)\n        rec('m')\n"
                   "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                   "        await K().m()\n", "outer()"),
    }
    for an, (body, call) in aw.items():
        xf = None
        if an in ("created_two", "inner_creates_then_awaits"):
            xf = ("ORDER only: a native coroutine starts at its CALL, not when awaited (known-limitations D10, eager to "
                  "its first `await`), so the coroutine created first logs ahead of `leaf('direct')` (on main too); "
                  "every logged handled exception equals CPython's (round 4: the awaited Promise names the frame)")
        row(c, f"r3c_awaiter_{an}", head + body + f"asyncio.run({call})\nres = log\n", "res", xfail=xf)
    # coverage axes (round 3, the measured report): the frame's throw completions and the created-in-handler fallback
    cov = {
        # an `await` that THROWS with no catch in its activation, then a `finally` that suspends again
        "finally_after_throw": ("async def failing():\n    await asyncio.sleep(0)\n    raise KeyError('f')\n"
                                "async def mid():\n    try:\n        await failing()\n    finally:\n"
                                "        await asyncio.sleep(0)\n        rec('fin')\n"
                                "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                                "        try:\n            await mid()\n        except KeyError as e:\n"
                                "            log.append(('caught', repr(e), repr(e.__context__)))\n", "outer()"),
        # an activation completing on a throw (its frame still marked suspended)
        "throw_through": ("async def failing():\n    await asyncio.sleep(0)\n    raise KeyError('f')\n"
                          "async def mid():\n    await failing()\n"
                          "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                          "        try:\n            await mid()\n        except KeyError as e:\n"
                          "            log.append(('caught', repr(e), repr(e.__context__)))\n        rec('after')\n", "outer()"),
        # a coroutine created INSIDE a handler and awaited later (the fallback link of a framed creator)
        "created_in_handler": ("async def leaf():\n    await asyncio.sleep(0)\n    rec('leaf')\n"
                               "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
                               "        c = leaf()\n        x = 1\n        await c\n        rec('outer')\n", "outer()"),
    }
    for an, (body, call) in cov.items():
        row(c, f"r3c_awaiter_{an}", head + body + f"asyncio.run({call})\nres = log\n", "res")
    row(c, "r3c_cov_type_objects", "", "[bytearray.__module__, bytes.__qualname__, list.__module__, range.__qualname__,"
        " slice.__module__, dict.__qualname__, _k(lambda: int.nope)]")
    row(c, "r3c_cov_mro_paths", "class A: pass\nclass B(A): pass\nclass Mixin: pass\nclass MyTE(TypeError): pass\n"
        "def bad_mro():\n    class C(A, B): pass\n    return C\ndef layout():\n    class D(ValueError, int): pass\n    return D\n"
        "def te_mix():\n    class E(TypeError, Mixin): pass\n    return (E.__base__.__name__, [k.__name__ for k in E.__mro__])\n",
        "[_k(bad_mro), _k(lambda: layout().__base__), _k(te_mix), isinstance(MyTE(), TypeError), issubclass(MyTE, (TypeError, KeyError)),"
        " _k(lambda: list(zip(None))), _k(lambda: list(map(abs, None)))]")
    # the traceback model (Pre-existing, backlog B-R3b; review SHOULD-FIX): a raised exception's `__traceback__`
    row(c, "r3c_traceback_absent", "def f():\n    try:\n        raise ValueError('v')\n    except ValueError as e:\n"
        "        return e\ne = f()\nres = [getattr(e, '__traceback__', None) is None, hasattr(e, '__traceback__')]\n", "res",
        xfail="no traceback objects on the JS target: `__traceback__` is None after a raise (pre-existing on main; backlog "
              "B-R3b)")


# =================================================================================================================
# R3 round 4: the awaited object names the activation; type_new's best_base
# =================================================================================================================
# The axes are the branches of the two ported decisions:
#   _SEND / gen_send_ex2 (the link is made where a frame is RESUMED, by the frame whose `await` operand it is):
#     KIND of the awaited activation x where it is CREATED x where it is AWAITED x whether its creator suspends in
#     between (GAP) x whether it observes before or after its own first suspension (FIRST), each observing
#     `sys.exception()`, the `__context__` of a raise, and a bare `raise`;
#   best_base (typeobject.c:3614): ordered PAIRS of exception bases (every builtin exception class with a layout of
#     its own, by introspection, the classes with a slot and no layout, plain ones, module classes) x the ROUTE by
#     which each base reaches the class statement.
R3D_OBS = ("import asyncio, sys\nlog = []\n"
           "def rec(tag):\n    log.append((tag, repr(sys.exception())))\n    try:\n        raise IndexError(tag)\n"
           "    except IndexError as e:\n        log.append((tag + '-ctx', repr(e.__context__)))\n"
           "    try:\n        raise\n    except BaseException as e:\n        log.append((tag + '-bare', type(e).__name__, str(e)))\n")

# the awaited activation: (definitions, the expression that creates the awaitable for tag T)
R3D_KINDS = {
    "coro": ("async def leaf(t):\n{F}    await asyncio.sleep(0)\n    rec(t)\n", "leaf({T})"),
    "method": ("class K:\n    async def m(self, t):\n{F2}        await asyncio.sleep(0)\n        rec(t)\n", "K().m({T})"),
    "static": ("class K:\n    @staticmethod\n    async def s(t):\n{F2}        await asyncio.sleep(0)\n        rec(t)\n", "K.s({T})"),
    "classm": ("class K:\n    @classmethod\n    async def c(cls, t):\n{F2}        await asyncio.sleep(0)\n        rec(t)\n", "K.c({T})"),
    "deep": ("async def leaf(t):\n{F}    await asyncio.sleep(0)\n    rec(t)\n"
             "async def mid(t):\n    await leaf(t)\n    await asyncio.sleep(0)\n    rec(t + '-mid')\n", "mid({T})"),
    # (an async generator STEP awaited directly -- `ag().__anext__()` / `anext(ag())` -- is not a kind here: neither
    # spelling is supported on the JS target, on main too; the step is covered through `async for`, `r3d_comp_*`)
    "closure": ("def make():\n    async def leaf(t):\n{F2}        await asyncio.sleep(0)\n        rec(t)\n    return leaf\nleaf = make()\n",
                "leaf({T})"),
}
# the handled-exception context of a site: None, or the exception a handler / an exceptional finally handles there
R3D_SITES = ("none", "handler", "finally", "nested")


def _r3d_site(site, stmts, ind):
    """`stmts` (a list of lines) placed at `site`, indented by `ind` spaces."""
    i = " " * ind
    body = lambda extra: "".join(i + " " * extra + ln + "\n" for ln in stmts)
    if site == "none":
        return body(0)
    if site == "handler":
        return f"{i}try:\n{i}    raise ValueError('o')\n{i}except ValueError:\n" + body(4)
    if site == "finally":
        return (f"{i}try:\n{i}    try:\n{i}        raise ValueError('o')\n{i}    finally:\n" + body(8)
                + f"{i}except ValueError:\n{i}    pass\n")
    return (f"{i}try:\n{i}    raise ValueError('o')\n{i}except ValueError:\n{i}    try:\n{i}        raise KeyError('n')\n"
            f"{i}    except KeyError:\n" + body(8))


def _r3d_outer(name, kind, create, await_site, gap, tag):
    """One awaiter coroutine function `name`: the awaitable is created at `create` ('inline': in the await
    expression itself, else a site), optionally followed there by a suspension of the creator (`gap`), and awaited
    at `await_site`."""
    mk = R3D_KINDS[kind][1].replace("{T}", repr(tag))
    out = f"async def {name}():\n"
    if create == "inline":
        return out + _r3d_site(await_site, [f"await {mk}", f"rec({tag + '-aw'!r})"], 4)
    made = ["c = " + mk] + (["await asyncio.sleep(0.01)"] if gap else [])
    if create == await_site:
        return out + _r3d_site(await_site, made + ["await c", f"rec({tag + '-aw'!r})"], 4)
    return out + _r3d_site(create, made, 4) + _r3d_site(await_site, ["await c", f"rec({tag + '-aw'!r})"], 4)


def _exc_layout_classes():
    """typeobject.c solid_base by introspection: the builtin exception classes whose instance shape differs from
    their base's (the runtime's `__PY_EXC_LAYOUT` is generated by the same expression)."""
    import builtins
    shape = lambda t: (t.__basicsize__, t.__itemsize__)
    def solid(t):
        b = solid(t.__base__) if t.__base__ else object
        return t if shape(t) != shape(b) else b
    excs = {c for c in vars(builtins).values() if isinstance(c, type) and issubclass(c, BaseException)}
    layout = sorted(c.__name__ for c in excs if solid(c) is c)
    # the classes that define a slot of their own WITHOUT a layout of their own (their slot can sit off the layout
    # chain): `__new__` is BaseException_new's alias everywhere, so it is not a slot of the class
    slots = sorted(c.__name__ for c in excs if solid(c) is not c
                   and any(k in vars(c) for k in ("__init__", "__str__", "__repr__", "__reduce__")))
    return layout, slots


def _runtime_exception_names():
    """The exception classes the JS runtime exports (the names a compiled module can import): read from the runtime."""
    import re as _re
    src = (HERE.parent.parent / "runtime" / "src" / "runtime.js").read_text(encoding="utf-8")
    names = set()
    for m in _re.finditer(r"^export \{([^}]*)\};?$", src, _re.M):
        for part in m.group(1).split(","):
            names.add(part.strip().split(" as ")[-1].strip())
    return names


# the routes by which a base reaches the class statement: (module-level preamble for base A / B of pair i, the two
# base expressions of the class statement, the def line of the maker)
R3D_ROUTES = {
    "direct": lambda i, A, B: ("", A, B, f"def mk{i}():"),
    "alias": lambda i, A, B: (f"XA{i} = {A}\n", f"XA{i}", B, f"def mk{i}():"),
    "ann": lambda i, A, B: (f"YA{i}: type = {A}\n", f"YA{i}", B, f"def mk{i}():"),
    "ann2": lambda i, A, B: (f"YA{i}: type = {A}\nYB{i}: type = {B}\n", f"YA{i}", f"YB{i}", f"def mk{i}():"),
    "call": lambda i, A, B: ("", f"ident({A})", B, f"def mk{i}():"),
    "param": lambda i, A, B: ("", "P", "Q", f"def mk{i}(P={A}, Q={B}):"),
}


# ---- round 5: the frame is opened by the body; the sender is decided at the await --------
# CPython: a coroutine function is whatever `def` object the name is bound to when it is called; the coroutine it
# returns is sent into by the frame that awaits it (`_SEND`), from its first instruction.
# Axis 1, the DEFINITION ROUTES of a coroutine function (review B2: a redefined method broke class creation): every
# way a `def` reaches the name it is called by -- a function, a method, static / class methods, a REDEFINITION (the
# later one wins), the first definition kept under ANOTHER name before the redefinition (both callable), a function
# stored on the class after it, a nested class, a closure made twice, a subclass override calling `super()` -- each
# an (async def | async generator), each called at a creation site and awaited (iterated) at an await site.
R3E_ROUTES = {
    # name: (definitions with {B} = the body's marker (the route name), the call expression for tag {T})
    "fn": ("async def r(t):\n{B}", "r({T})"),
    "fn_redef": ("async def r(t):\n    return 'shadowed'\nasync def r(t):\n{B}", "r({T})"),
    "fn_kept": ("async def r(t):\n{B}first = r\nasync def r(t):\n    return 'second'\n", "first({T})"),
    "method": ("class K:\n    async def m(self, t):\n{B2}", "K().m({T})"),
    "method_redef": ("class K:\n    async def m(self, t):\n        return 'shadowed'\n    async def m(self, t):\n{B2}", "K().m({T})"),
    "method_kept": ("class K:\n    async def m(self, t):\n{B2}    first = m\n    async def m(self, t):\n        return 'second'\n",
                    "K().first({T})"),
    "method_redef3": ("class K:\n    async def m(self, t):\n        return 1\n    async def m(self, t):\n        return 2\n"
                      "    async def m(self, t):\n{B2}", "K().m({T})"),
    "static_redef": ("class K:\n    @staticmethod\n    async def s(t):\n        return 'shadowed'\n    @staticmethod\n"
                     "    async def s(t):\n{B2}", "K.s({T})"),
    "classm_redef": ("class K:\n    @classmethod\n    async def c(cls, t):\n        return 'shadowed'\n    @classmethod\n"
                     "    async def c(cls, t):\n{B2}", "K.c({T})"),
    "sync_then_async": ("class K:\n    def m(self, t):\n        return 'sync'\n    async def m(self, t):\n{B2}", "K().m({T})"),
    "late": ("async def r(self, t):\n{B}class K:\n    pass\nK.late = r\n", "K().late({T})"),
    "nested_class": ("class Outer:\n    class K:\n        async def m(self, t):\n            return 'shadowed'\n"
                     "        async def m(self, t):\n{B3}", "Outer.K().m({T})"),
    # a function the HOST requires to be an `async function` syntactically (a server action: its body starts with
    # the directive) keeps the engine's form: its frame is a fresh one whose sender is the running activation
    "server_action": ("async def r(t):\n    'use server'\n{B}", "r({T})"),
    "closure_twice": ("def make():\n    async def r(t):\n{B2}    return r\nmake()\nr2 = make()\n", "r2({T})"),
    "override_super": ("class Base:\n    async def m(self, t):\n{B2}class K(Base):\n    async def m(self, t):\n"
                       "        return 'shadowed'\n    async def m(self, t):\n        return await super().m(t)\n", "K().m({T})"),
}


def _r3e_body(ind, gen):
    i = " " * ind
    if gen:  # an async generator: one step before and one after a suspension
        return f"{i}rec(t + '-first')\n{i}yield t\n{i}await asyncio.sleep(0)\n{i}rec(t)\n{i}yield t + '2'\n"
    return f"{i}rec(t + '-first')\n{i}await asyncio.sleep(0)\n{i}rec(t)\n{i}return t\n"


# Axis 2, the CALL FORMS of `await <call>` (the emitter's `await_arm_site`): the callee raises and catches in its
# first segment (`rec(t + '-first')`), inside the awaiting frame's handler, so its `__context__` cell says whether
# the call was the callee's first send. (form: (helper definitions, the awaited expression for tag {T}, exact))
R3E_FORMS = {
    "inert": ("", "leaf({T})", True),
    "kw_inert": ("", "leaf(t={T})", True),
    "star_inert": ("ARGS = ({T},)\n", "leaf(*ARGS)", True),
    "dstar_inert": ("KW = {{'t': {T}}}\n", "leaf(**KW)", True),
    "attr_callee": ("class NS:\n    @staticmethod\n    async def f(t):\n        return await leaf(t)\n", "NS.f({T})", True),
    "method": ("class K:\n    async def m(self, t):\n        return await leaf(t)\nk = K()\n", "k.m({T})", True),
    "one_busy_arg": ("def ident(x):\n    return x\n", "leaf(ident({T}))", True),
    "one_busy_kw": ("def ident(x):\n    return x\n", "leaf(t=ident({T}))", True),
    "one_busy_star": ("def ident(x):\n    return x\n", "leaf(*ident(({T},)))", True),
    "busy_then_inert": ("def ident(x):\n    return x\nasync def leaf2a(t, u):\n    return await leaf(t)\n", "leaf2a(ident({T}), 1)", True),
    "inert_then_busy": ("def ident(x):\n    return x\nasync def leaf2b(u, t):\n    return await leaf(t)\n", "leaf2b(1, ident({T}))", True),
    "busy_callee": ("def get():\n    return leaf\n", "get()({T})", True),
    "busy_receiver": ("class KF:\n    async def m(self, t):\n        return await leaf(t)\n", "KF().m({T})", True),
    "busy_receiver_attr": ("class KG:\n    def __init__(self):\n        self.inner = self\n    async def m(self, t):\n"
                           "        return await leaf(t)\n", "KG().inner.m({T})", True),
    "subscript_callee": ("FNS = [leaf]\n", "FNS[0]({T})", True),
    "busy_receiver_and_arg": ("def ident(x):\n    return x\nclass KH:\n    async def m(self, t):\n        return await leaf(t)\n",
                              "KH().m(ident({T}))", False),
    "sync_returns": ("def make(t):\n    return leaf(t)\n", "make({T})", True),
    "through_await": ("async def mid(t):\n    return await leaf(t)\n", "mid({T})", True),
    "conditional": ("", "(leaf({T}) if True else None)", False),
    # the argument that is evaluated creates a coroutine of its own (never this await's operand): a task, whose
    # eager first segment still READS its creator's handled exception (D10)
    "gather_arg": ("", "asyncio.gather(leaf({T}))", False),
    "wrapped": ("def ident(x):\n    return x\n", "ident(leaf({T}))", False),
    "two_busy": ("def ident(x):\n    return x\nasync def leaf2a(t, u):\n    return await leaf(t)\n", "leaf2a(ident({T}), ident(1))", False),

    # an awaited call that fails before its callee runs (an arity error), then a stored coroutine: the failed
    # call's arming must not reach the next call
    "after_failed_call": ("async def then_stored(t):\n    try:\n        await leaf()\n    except TypeError:\n        pass\n"
                          "    cs = [leaf(t)]\n    return await cs[0]\n", "then_stored({T})", False),
    "arg_is_coro": ("async def other(t):\n    rec(t + '-first')\n    return t\nasync def take(c, t):\n    await c\n    return await leaf(t)\n",
                    "take(other({T} + 'o'), {T})", False),
}


# jsc1s: the SYNCHRONOUS FACTORY axis. `await <factory>` inside a handler, where the
# factory is not a coroutine function: it runs user code that creates an UNRELATED coroutine (`side`, stored) before
# it returns the awaited one (`target`). CPython first runs `side` where it is awaited. Every way user code can run
# inside the operand's call: a sync function, a property getter, a `__call__` instance, a decorator's wrapper, a sync
# override of an async method, a lambda, a `*it` argument whose `__iter__` runs code, a class whose `__init__` runs.
R3F_FACTORIES = {
    "sync_fn": ("def make(box):\n    box.append(side('s'))\n    return target('t')\n", "make(box)"),
    "getter": ("class P:\n    def __init__(self, box):\n        self.box = box\n    @property\n    def t(self):\n"
               "        self.box.append(side('s'))\n        return target\n", "P(box).t('t')"),
    "getter_stored": ("class P:\n    def __init__(self, box):\n        self.box = box\n    @property\n    def t(self):\n"
                      "        self.box.append(side('s'))\n        return target\n", "p.t('t')"),
    "call_instance": ("class C:\n    def __call__(self, box):\n        box.append(side('s'))\n        return target('t')\n"
                      "mk = C()\n", "mk(box)"),
    "decorator": ("def deco(f):\n    def w(box):\n        box.append(side('s'))\n        return f('t')\n    return w\n"
                  "@deco\nasync def dt(t):\n    return await target(t)\n", "dt(box)"),
    "override": ("class Base:\n    async def m(self, box):\n        return await target('t')\n"
                 "class Sub(Base):\n    def m(self, box):\n        box.append(side('s'))\n        return target('t')\n"
                 "obj = Sub()\n", "obj.m(box)"),
    "lambda": ("mk = lambda box: (box.append(side('s')), target('t'))[1]\n", "mk(box)"),
    "star_iter": ("class It:\n    def __init__(self, box):\n        self.box = box\n    def __iter__(self):\n"
                  "        self.box.append(side('s'))\n        return iter(['t'])\n", "target(*It(box))"),
    "ctor": ("class Mk:\n    def __init__(self, box):\n        box.append(side('s'))\n    def __await__(self):\n"
             "        return target('t').__await__()\n", "Mk(box)"),
    "param": ("def make(box):\n    box.append(side('s'))\n    return target('t')\nasync def via(f, box):\n"
              "    return await f(box)\n", "via(make, box)"),
}


def gen_r3f(c):
    obs = ("import asyncio\nlog = []\n"
           "async def side(t):\n    try:\n        raise IndexError(t)\n    except IndexError as e:\n"
           "        log.append((t + '-first-ctx', repr(e.__context__)))\n    await asyncio.sleep(0)\n"
           "    try:\n        raise IndexError(t)\n    except IndexError as e:\n"
           "        log.append((t + '-after-ctx', repr(e.__context__)))\n"
           "async def target(t):\n    return 0\n")
    sites = {"none": "{S}", "handler": "try:\n    raise ValueError('o')\nexcept ValueError:\n    {S}",
             "finally": "try:\n    raise KeyError('k')\nexcept KeyError:\n    pass\nfinally:\n    {S}",
             "nested": "try:\n    raise ValueError('o')\nexcept ValueError:\n    try:\n        raise KeyError('n')\n"
                       "    except KeyError:\n        {S}"}

    def at(site, stmt, ind):
        body = sites[site].replace("{S}", stmt)
        return "".join(" " * ind + ln + "\n" for ln in body.splitlines())

    for kind, (defs, expr) in R3F_FACTORIES.items():
        if kind == "ctor":
            continue  # (an `__await__` that returns a native coroutine's iterator: not supported on the JS target, main too)
        for a_site in sites:
            for b_site in ("none", "handler"):
                pre = "    p = P(box)\n" if kind == "getter_stored" else ""
                setup = (obs + defs + "async def outer():\n    box = []\n" + pre + at(a_site, f"await {expr}", 4)
                         + at(b_site if b_site == "none" else "nested", "await box[0]", 4) + "    return log\n"
                         "res = asyncio.run(outer())\n")
                # the unrelated coroutine's first segment is unsent wherever it is created; CPython first runs it at
                # its own `await`: exact when that is outside every handler (the review's W1), R-1 when inside one
                row(c, f"r3f_factory_{kind}_{a_site}_{b_site}", setup, "res",
                    xfail=None if b_site == "none" else JSC1S_FIRST_SEGMENT)
    # ---- an ENGINE-DRIVEN generator close (`break` out of a loop: the engine calls `return()`): its cleanup has no
    # sender for chaining. CPython closes the generator by throwing GeneratorExit in
    # (GeneratorExit is the handled exception in its `finally`): pinned, backlog B-R3i; the pin holds main's cells
    # (the read, no context) and the loud RuntimeError of a bare `raise`, and the caller's chain after the loop.
    close_xf = ("an engine-driven generator close is a return completion (no GeneratorExit thrown in; main too, backlog "
                "B-R3i): in the generator's `finally` `sys.exception()` reads the iterating frame's handled exception "
                "(CPython: GeneratorExit), an exception raised there has no `__context__` and a bare `raise` is "
                "`RuntimeError: No active exception to reraise` (CPython: GeneratorExit both; main: None and a NameError)")
    gens = {
        "sync": ("def g():\n    try:\n        yield 1\n        yield 2\n    finally:\n        rec('fin')\n",
                 "def outer():\n{BODY}", "for v in g():", "outer()"),
        "sync_own": ("def g():\n    try:\n        raise KeyError('own')\n    except KeyError:\n        try:\n"
                     "            yield 1\n            yield 2\n        finally:\n            rec('fin')\n",
                     "def outer():\n{BODY}", "for v in g():", "outer()"),
        "async": ("async def g():\n    try:\n        yield 1\n        yield 2\n    finally:\n        rec('fin')\n",
                  "async def outer():\n{BODY}", "async for v in g():", "asyncio.run(outer())"),
        "async_own": ("async def g():\n    try:\n        raise KeyError('own')\n    except KeyError:\n        try:\n"
                      "            yield 1\n            yield 2\n        finally:\n            rec('fin')\n",
                      "async def outer():\n{BODY}", "async for v in g():", "asyncio.run(outer())"),
    }
    for gk, (gdef, odef, loop, call) in gens.items():
        for site in ("none", "handler", "nested"):
            body = _r3d_site(site, [loop, "    rec('b%d' % v)", "    break", "rec('after')"], 4)
            setup = R3D_OBS + gdef + odef.replace("{BODY}", body) + f"{call}\nres = log\n"
            row(c, f"r3f_gen_close_{gk}_{site}", setup, "res", xfail=close_xf)
    # ---- a compiled class's `__module__` (the judge's observer reads `type(x).__module__`), every read form
    row(c, "r3f_class_module", VALUE_CLASSES +
        "class A: pass\nclass B(A):\n    __slots__ = ()\nclass E1(ValueError): pass\n"
        "class Q:\n    __module__ = 'zz'\nclass G:\n    def __getattr__(self, n): return 'ga:' + n\n"
        "res = [A.__module__, B.__module__, FloatSub.__module__, E1.__module__, Q.__module__, getattr(A, '__module__', '?'), "
        "A().__module__, B().__module__, FloatSub(2.0).__module__, Q().__module__, G().__module__, G().zz, "
        "type(A()).__module__, type(FloatSub(1.0)).__module__, ValueError.__module__, type(1.5).__module__, "
        "hasattr(A, '__module__'), getattr(B(), '__module__', '?'), IntSub.__module__, ListSub([1]).__module__, "
        "IntSub(7).__module__, StrSub('ab').__module__, DictSub({1: 2}).__module__, BytesSub(b'xy').__module__]\n", "res")
    row(c, "r3f_class_module_assigned", "class L: pass\nL.__module__ = 'late'\nclass M(L): pass\nclass N(list): pass\n"
        "N.__module__ = 'nn'\nres = [L.__module__, L().__module__, M().__module__, N([1]).__module__, N.__module__]\n", "res")
    row(c, "r3f_class_module_inherited", "class L: pass\nL.__module__ = 'late'\nclass M(L): pass\nres = [M.__module__]\n", "res",
        xfail="pre-existing (main too: 'late'): a class statement gives every class its own `__module__`; here a subclass "
              "reads the one ASSIGNED on its base through the JS static chain (backlog B-R3o)")
    row(c, "r3f_class_module_exc_instance", "class E1(ValueError): pass\nres = [E1('x').__module__, type(type(E1('x'))).__module__]\n",
        "res", xfail="pre-existing (main too: None for both): the `__module__` of an exception INSTANCE and of the `type` "
                     "type object (backlog B-R3o)")
    # ---- three axes the round's surviving mutants named: the `No active exception to
    # reraise` error itself is raised with no context (never the creator's handled exception below the floor); a
    # BUILTIN value has no `__module__` (only an instance of a compiled class reads its class's); the names the JS
    # global `TypeError` carries itself are not delegated to the runtime class
    row(c, "r3f_bare_raise_context", "import asyncio\nlog = []\ndef bare(tag):\n    try:\n        raise\n"
        "    except BaseException as e:\n        log.append((tag, type(e).__name__, repr(e.__context__), repr(e.__cause__), "
        "e.__suppress_context__))\nasync def f(tag):\n    bare(tag + '-first')\n    await asyncio.sleep(0)\n    bare(tag + '-after')\n"
        "async def main():\n    try:\n        raise KeyError('n')\n    except KeyError:\n        c = f('hand-none')\n    await c\n"
        "    await f('none')\n    try:\n        raise KeyError('n')\n    except KeyError:\n        bare('sync-handler')\n    bare('sync-none')\n"
        "asyncio.run(main())\nres = log\n", "res")
    row(c, "r3f_class_module_builtin_values",
        "res = [_k(lambda: (1.5).__module__), _k(lambda: [1].__module__), _k(lambda: 's'.__module__), _k(lambda: {}.__module__), "
        "_k(lambda: (1,).__module__), _k(lambda: (5).__module__), _k(lambda: None.__module__), _k(lambda: {1}.__module__), "
        "_k(lambda: True.__module__), _k(lambda: (10**30).__module__)]\n", "res")
    row(c, "r3f_typeerror_js_names",
        "res = [_k(lambda: TypeError.name), _k(lambda: TypeError.length), TypeError.__name__, _k(lambda: ValueError.name)]\n", "res",
        xfail="pre-existing (main too; JS-EXC-CLASS): a runtime exception class is a JS class, so its own JS properties "
              "(`name`, `length`) read as attributes where CPython raises AttributeError; the `TypeError` delegate must "
              "leave them the JS global's (this pin holds main's values)")
    # ---- the builtin `TypeError` as a type object: every slot the JS global does not carry is the runtime class's
    row(c, "r3f_typeerror_slots",
        "def tgt(x):\n    return x\ndef a():\n    tgt()\ndef b():\n    return 1 + 'a'\ndef d():\n    return len(5)\n"
        "def u():\n    raise TypeError('u')\nres = []\nfor k in (a, b, d, u):\n    try:\n        k()\n    except Exception as e:\n"
        "        t = type(e)\n        res.append([issubclass(t, TypeError), isinstance(e, TypeError), "
        "getattr(t, '__str__', None) is getattr(TypeError, '__str__', None), "
        "getattr(t, '__repr__', None) is getattr(TypeError, '__repr__', None), t.__module__, t.__qualname__, str(e) != ''])\n"
        "res += [getattr(TypeError, '__str__', None) is getattr(Exception, '__str__', None), hasattr(TypeError, 'zz'), "
        "getattr(TypeError, 'zz', 7), TypeError.__name__, _k(lambda: TypeError.zz)]\n", "res")


def gen_r3e(c):
    d10 = ("known-limitations D10 (the eager start; main too): nothing decides a sender at a call (jsc1s: the object "
           "a call returns is not known until it returns), so the callee's first segment runs unsent: an exception it "
           "raises there gets no context from the awaiting handler, where CPython first runs the coroutine at the "
           "`await`, under the awaiter's")
    # ---- axis 1: definition routes x (coroutine | async generator) x (create site x await site) -----------------
    for gen in (False, True):
        for route, (defs, call) in R3E_ROUTES.items():
            if gen and route in ("override_super", "sync_then_async", "server_action"):
                continue  # (an async generator cannot `return await super()`; the sync twin is a generator axis of R4)
            kd = (defs.replace("{B3}", _r3e_body(12, gen)).replace("{B2}", _r3e_body(8, gen)).replace("{B}", _r3e_body(4, gen)))
            exact, eager = [], []
            n = 0
            for create in ("inline", "none", "handler", "other"):
                for await_site in ("none", "handler"):
                    n += 1
                    tag = f"{create[:2]}{await_site[:2]}"
                    mk = call.replace("{T}", repr(tag))
                    use = (lambda v: [f"out.append([x async for x in {v}])"]) if gen else (lambda v: [f"out.append(await {v})"])
                    fn = f"async def o{n}():\n"
                    if create == "inline":
                        fn += _r3d_site(await_site, use(mk) + [f"rec({tag + '-aw'!r})"], 4)
                    elif create == "other":
                        # created by ANOTHER activation, which completes: only the await names the sender
                        fn += (f"    box = []\n    await mk{n}(box)\n"
                               + _r3d_site(await_site, use("box[0]") + [f"rec({tag + '-aw'!r})"], 4))
                        fn = f"async def mk{n}(box):\n    box.append({mk})\n" + fn
                    elif create == await_site:
                        fn += _r3d_site(await_site, ["c = " + mk] + use("c") + [f"rec({tag + '-aw'!r})"], 4)
                    else:
                        fn += _r3d_site(create, ["c = " + mk], 4) + _r3d_site(await_site, use("c") + [f"rec({tag + '-aw'!r})"], 4)
                    # the eager start: a coroutine's first segment runs at its creation site (an async generator's
                    # body starts at its first step, in the iterating frame: exact everywhere)
                    differs = ((not gen) and create not in ("inline", await_site)
                               and not (create == "other" and await_site == "none"))
                    if route == "server_action":
                        # (no Promise names its frame and nothing sends into it for chaining: it differs wherever
                        # a handler is involved at its creation or its await)
                        differs = "handler" in (create, await_site) or (create == "inline" and await_site == "handler")
                    (eager if differs else exact).append((f"o{n}", fn))
            # (a server action is called through its deferred twin: it starts at its first send, as CPython, so its
            # partition keeps its rows and pins nothing)
            xf_eager = None if route == "server_action" else d10_created
            for label, group, xf in (("exact", exact, None), ("eager", eager, xf_eager)):
                if not group:
                    continue
                setup = (R3D_OBS + "out = []\n" + kd + "".join(fn for _, fn in group)
                         + "async def main():\n" + "".join(f"    log.append({nm!r})\n    await {nm}()\n" for nm, _ in group)
                         + "    return [out, log]\nres = asyncio.run(main())\n")
                row(c, f"r3e_route_{'agen' if gen else 'coro'}_{route}_{label}", setup, "res", xfail=xf)
    # ---- axis 2: the call forms of `await <call>`, at every await site ------------------------------------------
    leaf = "async def leaf(t):\n    rec(t + '-first')\n    await asyncio.sleep(0)\n    rec(t)\n    return t\n"
    for exact in (True, False):
        defs, fns = [], []
        for n, (form, (helpers, expr, ok)) in enumerate(R3E_FORMS.items()):
            if ok != exact:
                continue
            defs.append("".join(ln.replace("{T}", "'unused'") + "\n" for ln in helpers.format(T="{T}").splitlines()
                                if not ln.startswith(("ARGS =", "KW ="))))
            for site in R3D_SITES:
                tag = f"{form}-{site[:2]}"
                pre = "".join(ln.replace("{T}", repr(tag)) + "\n" for ln in helpers.format(T="{T}").splitlines()
                              if ln.startswith(("ARGS =", "KW =")))
                nm = f"f{n}{site[:2]}"
                body = pre.splitlines() + [f"out.append(await {expr.replace('{T}', repr(tag))})", f"rec({tag + '-aw'!r})"]
                fns.append((nm, f"async def {nm}():\n" + _r3d_site(site, body, 4)))
        setup = (R3D_OBS + "out = []\n" + leaf + _r3e_dedupe_defs(defs) + "".join(fn for _, fn in fns)
                 + "async def main():\n" + "".join(f"    log.append({nm!r})\n    await {nm}()\n" for nm, _ in fns)
                 + "    return [out, log]\nres = asyncio.run(main())\n")
        row(c, f"r3e_await_forms_{'exact' if exact else 'unsent'}", setup, "res", xfail=None if exact else d10)
    # ---- axis 2b: the REGIONS of a stored coroutine (`c = leaf(t)` ... `await c`): the call is the callee's first
    # send exactly when the same frame awaits the name later in the same handler region (the emitter's
    # `stored_sends`); every statement kind that keeps or changes the region, the binding forms, the order.
    regions = {
        # name: (the lines inside the awaiting frame's handler, exact)
        "plain": (["c = leaf({T})", "out.append(await c)"], True),
        "annassign": (["c: object = leaf({T})", "out.append(await c)"], True),
        "after_other_await": (["c = leaf({T})", "await asyncio.sleep(0.01)", "out.append(await c)"], True),
        "in_if": (["if True:", "    c = leaf({T})", "out.append(await c)"], True),
        "in_with": (["with CM():", "    c = leaf({T})", "    out.append(await c)"], True),
        "in_loop_then_after": (["for _ in range(1):", "    c = leaf({T})", "out.append(await c)"], True),
        "try_body_then_else": (["try:", "    c = leaf({T})", "except KeyError:", "    pass", "else:", "    out.append(await c)"], True),
        "try_body_then_after": (["try:", "    c = leaf({T})", "finally:", "    pass", "out.append(await c)"], True),
        "walrus": (["out.append(await (c := leaf({T})))"], True),
        "try_body_then_handler": (["try:", "    c = leaf({T})", "    raise KeyError('k')", "except KeyError:", "    out.append(await c)"], False),
        "try_body_then_finally": (["try:", "    c = leaf({T})", "finally:", "    out.append(await c)"], False),
        "inner_handler_then_after": (["try:", "    raise KeyError('k')", "except KeyError:", "    c = leaf({T})", "out.append(await c)"], False),
        "two_inner_handlers": (["try:", "    raise KeyError('k')", "except KeyError:", "    c = leaf({T})",
                                "try:", "    raise KeyError('k')", "except KeyError:", "    out.append(await c)"], False),
        "tuple_target": (["c, d = leaf({T}), 0", "out.append(await c)"], False),
        "container": (["cs = [leaf({T})]", "out.append(await cs[0])"], False),
        "attribute": (["BOX.c = leaf({T})", "out.append(await BOX.c)"], False),
        "passed_on": (["c = leaf({T})", "out.append(await ident(c))"], False),
        # an armed call that makes no coroutine of this runtime, an awaited one that consumes nothing, then a coroutine
        # put in a container: neither arming reaches it
        "stored_plain_then_container": (["s = asyncio.sleep(0)", "cs = [leaf({T})]", "await s", "out.append(await cs[0])"], False),
        "after_plain_await": (["await asyncio.sleep(0)", "cs = [leaf({T})]", "out.append(await cs[0])"], False),
        # an unsent coroutine that COMPLETES inside its call: the creator's own chain is intact after it
        "sync_completing": (["cs = [quick({T})]", "out.append(await cs[0])"], False),
        # a host-facing coroutine function called first: when its first segment ends, its caller is running again
        # (the coroutine created next still has it as its creator)
        "after_host_kind": (["a = act({T} + 'a')", "cs = [leaf({T})]", "await asyncio.sleep(0.01)", "await a",
                             "out.append(await cs[0])"], False),
        "after_host_kind_done": (["a = actq({T} + 'q')", "cs = [leaf({T})]", "await asyncio.sleep(0.01)", "await a",
                                  "out.append(await cs[0])"], False),
        # a host-facing coroutine function with a handler of its own: its own handled exception is its context
        "host_kind_own_handler": (["out.append(await acth({T}))"], True),
        "awaited_by_inner_def": (["c = leaf({T})", "async def inner():", "    return await c", "out.append(await inner())"], False),
    }
    for exact in (True, False):
        fns = []
        for n, (name, (lines, ok)) in enumerate(regions.items()):
            if ok != exact:
                continue
            tag = f"rg-{name}"
            body = [ln.replace("{T}", repr(tag)) for ln in lines] + [f"rec({tag + '-aw'!r})"]
            fns.append((f"g{n}", f"async def g{n}():\n" + _r3d_site("handler", body, 4)))
        setup = (R3D_OBS + "out = []\n" + leaf
                 + "class CM:\n    def __enter__(self):\n        return self\n    def __exit__(self, *a):\n        return False\n"
                 "class Box:\n    pass\nBOX = Box()\ndef ident(x):\n    return x\n"
                 "async def quick(t):\n    rec(t + '-first')\n    return t\n"
                 "async def act(t):\n    'use server'\n    rec(t + '-first')\n    await asyncio.sleep(0)\n    rec(t)\n    return t\n"
                 "async def actq(t):\n    'use server'\n    rec(t + '-first')\n    return t\n"
                 "async def acth(t):\n    'use server'\n    try:\n        raise KeyError(t)\n    except KeyError:\n"
                 "        rec(t + '-own')\n        await asyncio.sleep(0)\n        rec(t + '-own2')\n    return t\n"
                 + "".join(fn for _, fn in fns)
                 + "async def main():\n" + "".join(f"    log.append({nm!r})\n    await {nm}()\n" for nm, _ in fns)
                 + "    return [out, log]\nres = asyncio.run(main())\n")
        row(c, f"r3e_stored_regions_{'exact' if exact else 'unsent'}", setup, "res", xfail=None if exact else d10_created)
    # ---- axis 3: an exception that LEAVES the coroutine reaches its awaiter with CPython's context ---------------
    # (raised before / after the coroutine's first suspension) x (creation site, a gap) x (await site): CPython runs
    # the coroutine at the await, so the context is the AWAITER's handled exception wherever it was created.
    # the callee KINDS: the raise is the coroutine's own; a coroutine that awaits the raising one at its call; one
    # that STORES it first (so an unsent activation is the first sender of another); one whose exception was raised
    # once before (its context is decided again by the second raise, not by the first send)
    esc = ("async def boom(t, late):\n    if late:\n        await asyncio.sleep(0)\n    raise KeyError(t)\n"
           "async def via(t, late):\n    return await boom(t, late)\n"
           "async def via_stored(t, late):\n    d = boom(t, late)\n    return await d\n"
           "async def frm(t, late):\n    if late:\n        await asyncio.sleep(0)\n    raise KeyError(t) from None\n"
           "async def rtcaught(t, late):\n    try:\n        {}[t]\n    except KeyError as e:\n        saved = e\n"
           "    if late:\n        await asyncio.sleep(0)\n    raise saved\n"
           "async def mixed(t, late):\n    try:\n        raise ValueError('m')\n    except ValueError:\n        d = boom(t, late)\n"
           "    return await d\n"
           "async def via_box(t, late):\n    ds = [boom(t, late)]\n    return await ds[0]\n"
           "async def quickc():\n    return 0\n"
           "async def after_quick(t, late):\n    cs = [quickc()]\n    if late:\n        await asyncio.sleep(0)\n    raise KeyError(t)\n"
           "async def again(t, late):\n    try:\n        raise KeyError(t)\n    except KeyError as e:\n        saved = e\n"
           "    if late:\n        await asyncio.sleep(0)\n    try:\n        raise IndexError('i')\n    except IndexError:\n"
           "        raise saved\n"
           "def chain(e):\n    out, seen = [], 0\n    while e is not None and seen < 4:\n        out.append(repr(e))\n"
           "        e = e.__context__\n        seen += 1\n    return out\n")
    fns, n = [], 0
    for late, callee in ((l, k) for l in (False, True) for k in ("boom", "via", "via_stored", "via_box", "after_quick", "again", "frm", "rtcaught", "mixed")):
        for create in ("inline", "none", "handler", "nested", "other"):
            for await_site in R3D_SITES:
                # (no creator suspension between the creation and the await: a native coroutine that FAILS while
                # nothing awaits it is an unhandled rejection, which ends the process -- main too, backlog B-R3k)
                for gap in (False,):
                    n += 1
                    tag = f"{callee}-{'l' if late else 'e'}{create[:2]}{await_site[:2]}"
                    mk = f"{callee}({tag!r}, {late})"
                    catch = lambda v: ["try:", f"    await {v}", "except KeyError as e:", f"    log.append(({tag!r}, chain(e)))"]
                    fn = f"async def e{n}():\n"
                    made = ["c = " + mk] + (["await asyncio.sleep(0.01)"] if gap else [])
                    if create == "inline":
                        fn += _r3d_site(await_site, catch(mk), 4)
                    elif create == "other":
                        fn = (f"async def mk{n}(box):\n    box.append({mk})\n" + fn + f"    box = []\n    await mk{n}(box)\n"
                              + _r3d_site(await_site, catch("box[0]"), 4))
                    elif create == await_site:
                        fn += _r3d_site(await_site, made + catch("c"), 4)
                    else:
                        fn += _r3d_site(create, made, 4) + _r3d_site(await_site, catch("c"), 4)
                    fns.append((f"e{n}", fn))
    setup = ("import asyncio\nlog = []\n" + esc + "".join(fn for _, fn in fns)
             + "async def main():\n" + "".join(f"    await {nm}()\n" for nm, _ in fns)
             + "    return log\nres = asyncio.run(main())\n")
    row(c, "r3e_escape_context", setup, "res")
    # a raise in an UNSENT segment whose exception is kept and RETURNED (never re-raised): only the first send can
    # give it CPython's context. Raised in the first segment / in a later one while the creator is suspended (a gap);
    # by the stored coroutine itself / by a coroutine it awaits (the record belongs to the unsent ancestor).
    ret = ("async def keep(t, late):\n    if late:\n        await asyncio.sleep(0)\n    try:\n        raise KeyError(t)\n"
           "    except KeyError as e:\n        saved = e\n    await asyncio.sleep(0.02)\n    return saved\n"
           "async def keep_via(t, late):\n    return await keep(t, late)\n"
           "def chain(e):\n    out, seen = [], 0\n    while e is not None and seen < 4:\n        out.append(repr(e))\n"
           "        e = e.__context__\n        seen += 1\n    return out\n")
    fns, n = [], 0
    for callee in ("keep", "keep_via"):
        for late in (False, True):
            for create in ("none", "handler"):
                for await_site in ("none", "handler", "nested"):
                    n += 1
                    tag = f"{callee}-{'l' if late else 'e'}{create[:2]}{await_site[:2]}"
                    made = [f"cs = [{callee}({tag!r}, {late})]", "await asyncio.sleep(0.01)"]
                    fns.append((f"k{n}", f"async def k{n}():\n" + _r3d_site(create, made, 4)
                                + _r3d_site(await_site, [f"log.append(({tag!r}, chain(await cs[0])))"], 4)))
    row(c, "r3e_deferred_returned", "import asyncio\nlog = []\n" + ret + "".join(fn for _, fn in fns)
        + "async def main():\n" + "".join(f"    await {nm}()\n" for nm, _ in fns)
        + "    return log\nres = asyncio.run(main())\n", "res")
    # the Pre-existing SHOULD-FIX (main too): `BaseException_str` reads the CURRENT `args`
    # (exceptions.c: the argument-count branches at the call), the runtime shows the text computed by the constructor.
    # A pinned ratchet row; backlog B-R3m. (`KeyError.__str__` is the ported slot: it reads `args`.)
    row(c, "r3e_str_after_args_assigned", "e = ValueError('old')\ne.args = ('new',)\nk = KeyError('old')\nk.args = ('new',)\n"
        "z = ValueError('old')\nz.args = ()\nt = ValueError('old')\nt.args = ('a', 'b')\n",
        "[str(e), repr(e), e.args, str(k), repr(k), str(z), str(t)]",
        xfail="Pre-existing (main too; SHOULD-FIX, backlog B-R3m): `str(e)` of a builtin exception "
              "other than KeyError shows the constructor's text after `e.args` is assigned, where CPython's "
              "BaseException_str reads the current `args`")
    # an `await` whose operand is no awaitable: CPython raises TypeError; the JS `await` returns the value (main
    # too; backlog B-R3n). A pinned ratchet row (it also runs the suspension point with a null operand).
    row(c, "r3e_await_non_awaitable", "import asyncio\ndef nothing():\n    return None\nasync def main():\n    out = []\n"
        "    for v in (None, 3):\n        try:\n            out.append(await ident(v))\n        except TypeError as e:\n"
        "            out.append(str(e))\n    try:\n        out.append(await nothing())\n    except TypeError as e:\n"
        "        out.append(str(e))\n    return out\ndef ident(x):\n    return x\nres = asyncio.run(main())\n", "res",
        xfail="Pre-existing (main too; backlog B-R3n): `await` of a value that is not awaitable returns the value (the JS "
              "`await`), where CPython raises `TypeError: object NoneType can't be used in 'await' expression`")
    # module level (no frame): a coroutine run from inside a handler, then a raise in that handler: the module's
    # handled exception is its context (the floor of the finished coroutine's unsent segments is gone)
    row(c, "r3e_module_handler_after_run", "import asyncio\nlog = []\n"
        "async def bg(t):\n    await asyncio.sleep(0)\n    try:\n        raise KeyError(t)\n    except KeyError as e:\n"
        "        log.append((t, repr(e.__context__)))\n"
        "try:\n    raise ValueError('o')\nexcept ValueError:\n    asyncio.run(bg('in'))\n    try:\n        raise IndexError('i')\n"
        "    except IndexError as e:\n        log.append(('module', repr(e.__context__)))\n"
        "asyncio.run(bg('out'))\ntry:\n    raise IndexError('j')\nexcept IndexError as e:\n    log.append(('module2', repr(e.__context__)))\n",
        "log")


def _r3e_dedupe_defs(blocks):
    """The helper definitions of the forms, each top-level def / class once (several forms share `ident`)."""
    out, seen = [], set()
    for b in blocks:
        cur = []
        for ln in b.splitlines(keepends=True):
            if ln and not ln[0].isspace() and cur:
                blk = "".join(cur)
                if blk not in seen:
                    seen.add(blk)
                    out.append(blk)
                cur = []
            cur.append(ln)
        if cur:
            blk = "".join(cur)
            if blk not in seen:
                seen.add(blk)
                out.append(blk)
    return "".join(out)


d10_created = ("known-limitations D10 (the eager start; main too): a native coroutine that is not awaited where it is "
               "called runs to its first suspension at its CALL, and on while nothing awaits it: UNSENT. It reads its "
               "CREATOR's handled exception there, and an exception it raises and catches there has no context, where "
               "CPython first runs it when it is awaited, under the awaiter's")


def gen_r3d(c):
    import builtins
    # ---- the sender matrix ------------------------------------------------------------------------------------
    d10 = d10_created
    for kind, (defs, _mk) in R3D_KINDS.items():
        for first in (False, True):
            f1 = "    rec(t + '-first')\n" if first else ""
            f2 = "        rec(t + '-first')\n" if first else ""
            kd = defs.replace("{F2}", f2).replace("{F}", f1)
            exact, eager = [], []
            n = 0
            for create in ("inline",) + R3D_SITES:
                for await_site in R3D_SITES:
                    for gap in (False, True):
                        if create == "inline" and gap:
                            continue
                        n += 1
                        tag = f"{create[:2]}{await_site[:2]}{'g' if gap else ''}"
                        fn = _r3d_outer(f"o{n}", kind, create, await_site, gap, tag)
                        # CPython runs the whole coroutine at the await; the eager start runs its first segment at
                        # the creation site, and (with a gap) its later segments while the creator is suspended there
                        # (round 5: a coroutine stored and awaited by the same frame in the SAME handler region is
                        # sent at its call -- `create == await_site` is one site block here; one awaited in another
                        # region is UNSENT until then)
                        differs = create not in ("inline", await_site) and (first or gap)
                        (eager if differs else exact).append((f"o{n}", fn))
            for label, group, xf in (("exact", exact, None), ("eager", eager, d10)):
                if not group:
                    continue
                setup = (R3D_OBS + kd + "".join(fn for _, fn in group)
                         + "async def main():\n" + "".join(f"    log.append({nm!r})\n    await {nm}()\n" for nm, _ in group)
                         + "    return log\nres = asyncio.run(main())\n")
                row(c, f"r3d_send_{kind}_{'first' if first else 'after'}_{label}", setup, "res", xfail=xf)
    # several awaitables created in one site and awaited in every order (review witness 2), per kind; the awaiter
    # has already suspended once (`pre`) or not
    for kind, (defs, mk) in R3D_KINDS.items():
        kd = defs.replace("{F2}", "").replace("{F}", "")
        fns = []
        orders = ("ab", "ba", "abc", "cba", "bca")
        for n, (site, order, pre) in enumerate((s, o, p) for s in R3D_SITES for o in orders for p in (False, True)):
            seq = [f"{v} = " + mk.replace("{T}", repr(f"{v}{n}")) for v in sorted(order)] + [f"await {v}" for v in order]
            fns.append((f"t{n}", f"async def t{n}():\n" + ("    await asyncio.sleep(0)\n" if pre else "")
                        + _r3d_site(site, seq + [f"rec('t{n}')"], 4)))
        setup = (R3D_OBS + kd + "".join(fn for _, fn in fns)
                 + "async def main():\n" + "".join(f"    await {nm}()\n" for nm, _ in fns)
                 + "    return sorted(log)\nres = asyncio.run(main())\n")
        # (sorted: the eager start orders the logs by creation, CPython by await: D10's order, not this axis)
        row(c, f"r3d_send_{kind}_orders", setup, "res")
        # the awaiter is NOT the creator: the awaitable is handed to another coroutine, which awaits it at each site
        fns = []
        for n, (csite, asite) in enumerate((cs, a) for cs in ("none", "handler") for a in R3D_SITES):
            run = f"async def run{n}(c):\n" + _r3d_site(asite, ["await c", f"rec('run{n}')"], 4)
            fns.append((f"p{n}", run + f"async def p{n}():\n"
                        + _r3d_site(csite, [f"await run{n}({mk.replace('{T}', repr(f'p{n}'))})"], 4)))
        setup = (R3D_OBS + kd + "".join(fn for _, fn in fns)
                 + "async def main():\n" + "".join(f"    await {nm}()\n" for nm, _ in fns)
                 + "    return log\nres = asyncio.run(main())\n")
        row(c, f"r3d_send_{kind}_passed", setup, "res")
    # an awaitable that suspends TWICE: its second resume comes after the creator awaited it, so it reads the AWAITER's
    # handled exception whatever handled exception its creator suspended under in between (exact: no D10 arm)
    leaf2 = "async def leaf(t):\n    await asyncio.sleep(0)\n    await asyncio.sleep(0.03)\n    rec(t)\n"
    fns = []
    n = 0
    for create in R3D_SITES:
        for await_site in R3D_SITES:
            if create == await_site:
                continue
            n += 1
            fns.append((f"w{n}", _r3d_outer(f"w{n}", "coro", create, await_site, True, f"{create[:2]}{await_site[:2]}2")))
    row(c, "r3d_send_resumed_after_await", R3D_OBS + leaf2 + "".join(fn for _, fn in fns)
        + "async def main():\n" + "".join(f"    await {nm}()\n" for nm, _ in fns) + "    return log\nres = asyncio.run(main())\n", "res")
    # an async generator in the chain: resumed synchronously by the activation that iterates it (its sender), then
    # by the engine; it creates coroutines itself; the iterating loop body creates coroutines after a step
    leaf0 = R3D_KINDS["coro"][0].replace("{F}", "")
    for n, (osite, msite) in enumerate((o, m) for o in R3D_SITES for m in ("none", "handler")):
        mid_in = "KeyError('m')" if msite == "handler" else None
        # (the generator's FIRST segment creates coroutines inside its own handler: their sender is the generator)
        gbody = ("async def ag():\n    try:\n        raise IndexError('g0')\n    except IndexError:\n"
                 "        a = leaf('g0a')\n        b = leaf('g0b')\n        await b\n        await a\n"
                 "    rec('g0')\n    await asyncio.sleep(0)\n    rec('g1')\n    yield 1\n    rec('g2')\n"
                 "    try:\n        raise IndexError('g')\n    except IndexError:\n"
                 "        a = leaf('ga')\n        b = leaf('gb')\n        await b\n        await a\n        yield 2\n        rec('g3')\n"
                 "    yield 3\n")
        loop = ["async for v in ag():", "    a = leaf('la%d' % v)", "    b = leaf('lb%d' % v)", "    await b", "    await a",
                "    rec('body%d' % v)", "    if v == 2:", "        break", "rec('after')"]
        mid = "async def mid():\n" + (_r3d_site("none", loop, 4) if mid_in is None else
                                       "    try:\n        raise KeyError('m')\n    except KeyError:\n" + _r3d_site("none", loop, 8))
        outer = "async def outer():\n" + _r3d_site(osite, ["await mid()", "rec('outer')"], 4)
        setup = (R3D_OBS + leaf0 + gbody + mid + outer + "async def main():\n    await outer()\n    return sorted(log)\n"
                 "res = asyncio.run(main())\n")
        row(c, f"r3d_send_agen_chain_{osite}_{msite}", setup, "res")
    # `async for` left early: the JS for-await machinery closes the generator at the `break` (a return completion;
    # CPython leaves it to the event loop's finalizer, which throws GeneratorExit in later): its `finally` runs under
    # the iterating activation
    row(c, "r3d_afor_break", R3D_OBS + "async def ag():\n    try:\n        yield 1\n        yield 2\n    finally:\n        rec('fin')\n"
        "async def outer():\n    try:\n        raise ValueError('o')\n    except ValueError:\n"
        "        async for v in ag():\n            rec('b%d' % v)\n            break\n        await asyncio.sleep(0)\n        rec('after')\n"
        "res = asyncio.run(outer()) or log\n", "res",
        xfail="an async generator left by `break` is closed at the `break` by the JS for-await machinery (a return "
              "completion, no GeneratorExit), where CPython finalizes it later with GeneratorExit thrown in (main too; "
              "backlog B-R3i): its `finally` runs earlier and reads the iterating activation's handled exception")
    # a coroutine nothing awaits, whose creator completes on a throw: it is nobody's any more
    row(c, "r3d_send_orphan_after_throw", R3D_OBS + "async def slow(t):\n    await asyncio.sleep(0.02)\n    rec(t)\n"
        "async def failing():\n    await asyncio.sleep(0)\n    raise KeyError('f')\n"
        "async def f():\n    c = slow('orphan')\n    await failing()\n"
        "async def g():\n    try:\n        raise ValueError('g')\n    except ValueError:\n"
        "        try:\n            await f()\n        except KeyError:\n            rec('caught')\n        await asyncio.sleep(0.05)\n"
        "        rec('g')\n"
        "res = asyncio.run(g()) or log\n", "res",
        xfail="known-limitations D10 (the eager start; main too): a coroutine that is created and never awaited RUNS "
              "(CPython never runs it: its records are absent there), under its creator's chain of handled exceptions")
    # the definition hook keeps what a coroutine function IS: its name, keywords, defaults, *args, a decorator, `self`
    row(c, "r3d_send_fn_surface", "import asyncio\ndef deco(f):\n    async def w(*a, **k):\n        return ('deco', await f(*a, **k))\n    return w\n"
        "async def plain(a, b=2, *rest, k=5, **kw):\n    await asyncio.sleep(0)\n    return (a, b, rest, k, sorted(kw.items()))\n"
        "@deco\nasync def decorated(x):\n    return x\n"
        "class K:\n    def __init__(self):\n        self.v = 7\n    async def m(self, a, b=3):\n        return (self.v, a, b)\n"
        "    @staticmethod\n    async def s(a, b=4):\n        return (a, b)\n"
        "    @classmethod\n    async def c(cls, a):\n        return (cls.__name__, a)\n"
        "class Sub(K):\n    async def m(self, a, b=9):\n        return ('sub', await super().m(a, b))\n"
        # coroutine methods under protocol names and under names that are JS reserved words / Object members
        "class It:\n    def __init__(self):\n        self.n = 0\n    def __aiter__(self):\n        return self\n"
        "    async def __anext__(self):\n        await asyncio.sleep(0)\n        self.n += 1\n"
        "        if self.n > 2:\n            raise StopAsyncIteration\n        return self.n\n"
        "class CM:\n    async def __aenter__(self):\n        await asyncio.sleep(0)\n        return 'in'\n"
        "    async def __aexit__(self, *a):\n        await asyncio.sleep(0)\n        return False\n"
        "class Names:\n    async def __call__(self, x):\n        return ('call', x)\n    async def delete(self):\n        return 'delete'\n"
        "    async def class_(self):\n        return 'class_'\n    async def toString(self):\n        return 'toString'\n"
        "    async def new(self):\n        return 'new'\n    async def function(self):\n        return 'function'\n"
        "    async def valueOf(self):\n        return 'valueOf'\n    async def then_(self):\n        return 'then_'\n"
        "async def names():\n    n = Names()\n    out = [v async for v in It()]\n    async with CM() as c:\n        out.append(c)\n"
        "    return out + [await n(5), await n.delete(), await n.class_(), await n.toString(), await n.new(), await n.function(),\n"
        "                  await n.valueOf(), await n.then_()]\n"
        "async def main():\n    k = K()\n    bound = k.m\n"
        "    return [await plain(1), await plain(1, 3, 4, 5, k=6, z=7), await plain(b=8, a=9), await plain(*(1, 2), **{'k': 3}),\n"
        "            await decorated(5), await k.m(1), await k.m(a=1, b=2), await bound(4), await K.s(1), await K.s(1, b=2),\n"
        # (a BAD call -- `plain()` -- raises at the call in CPython and rejects the Promise here, on main too: the
        # arity prologue runs inside the `async function`; backlog B-R3h, not an axis of the hook)
        "            await K.c(3), await Sub().m(1), await Sub.c(4), plain.__name__, K.m.__name__, bound.__name__,\n"
        "            await names()]\n"
        "res = asyncio.run(main())\n", "res")
    # a task takes the coroutine (the loop sends: no chain), by every shim entry, from every site
    tasks = {"ensure_future": "await asyncio.ensure_future(leaf({T}))", "gather": "await asyncio.gather(leaf({T}), leaf({T2}))",
             "gather_exc": "await asyncio.gather(leaf({T}), return_exceptions=True)",
             "stored": "t = asyncio.ensure_future(leaf({T}))\nawait asyncio.sleep(0)\nawait t"}
    leaf = R3D_KINDS["coro"][0].replace("{F}", "")
    for tn, tmpl in tasks.items():
        fns = []
        for n, site in enumerate(R3D_SITES):
            lines = tmpl.replace("{T}", repr(f"{tn}{n}")).replace("{T2}", repr(f"{tn}{n}b")).split("\n")
            fns.append((f"k{n}", f"async def k{n}():\n" + _r3d_site(site, lines + [f"rec('k{n}')"], 4)))
        setup = (R3D_OBS + leaf + "".join(fn for _, fn in fns)
                 + "async def main():\n" + "".join(f"    await {nm}()\n" for nm, _ in fns)
                 + "    return sorted(log)\nres = asyncio.run(main())\n")
        row(c, f"r3d_task_{tn}", setup, "res")
    # ---- a comprehension is inlined in its function (PEP 709); an async generator expression is an async generator
    comp_head = (R3D_OBS + "async def ag(n):\n    for i in range(n):\n        await asyncio.sleep(0)\n        yield i\n"
                 "async def val(x):\n    await asyncio.sleep(0)\n    return x\n"
                 "def see(x):\n    rec('see%r' % (x,))\n    return x\n"
                 "async def other():\n    await asyncio.sleep(0)\n    log.append(('other', repr(sys.exception())))\n")
    comps = {
        "list_afor": "[see(x) async for x in ag(2)]",
        "list_await_elt": "[see(await val(x)) for x in (1, 2)]",
        "list_await_cond": "[see(x) for x in (1, 2) if await val(True)]",
        "list_await_iter": "[see(x) for x in await val((1, 2))]",
        "set_afor": "sorted({see(x) async for x in ag(2)})",
        "dict_afor": "{see(x): see(-x - 1) async for x in ag(2)}",
        "dict_await": "{x: see(await val(x)) for x in (1, 2)}",
        # (the inner async comprehension under a SYNC outer level is a JS SyntaxError on main too -- the sync level's
        # `.map` fast path cannot hold an `await` -- so the nested form has an async outer level; backlog B-R3f)
        "nested": "[[see((x, y)) async for y in ag(2)] async for x in ag(2)]",
        "two_levels": "[see((x, y)) async for x in ag(2) async for y in ag(2)]",
        "empty_afor": "[see(x) async for x in ag(0)]",
        "sync_in_async": "[see(x) for x in (1, 2)]",
        "genexp_afor": "[y async for y in (see(x) async for x in ag(2))]",
        "genexp_await": "[y async for y in (see(await val(x)) for x in (1, 2))]",
        "raises": "[see(x) / 0 async for x in ag(2)]",
    }
    for cn, expr in comps.items():
        fns = []
        for n, site in enumerate(R3D_SITES):
            lines = ["try:", f"    log.append(('r', {expr}))", "except ZeroDivisionError as e:",
                     "    log.append(('zde', repr(e.__context__)))", f"rec('after{n}')"]
            fns.append((f"q{n}", f"async def q{n}():\n" + _r3d_site(site, lines, 4)))
        setup = (comp_head + "".join(fn for _, fn in fns)
                 + "async def main():\n" + "".join(f"    await asyncio.gather({nm}(), other())\n" for nm, _ in fns)
                 + "    return log\nres = asyncio.run(main())\n")
        row(c, f"r3d_comp_{cn}", setup, "res")
    # ---- best_base: ordered pairs of exception bases x the route to the class statement -------------------------
    layout, slots = _exc_layout_classes()
    exported = _runtime_exception_names()
    plain = ["ValueError", "LookupError", "IndexError", "Exception", "TypeError"]
    user = {"MyErr": "class MyErr(Exception): pass\n", "MyKey": "class MyKey(KeyError): pass\n",
            "MyOS": "class MyOS(OSError): pass\n",
            "MyInit": "class MyInit(Exception):\n    def __str__(self): return 'mine'\n"}
    names_ = [n for n in layout + slots + plain if n in exported and n != "BaseException"] + list(user)
    assert {"OSError", "AttributeError", "StopIteration", "KeyError"} <= set(names_), names_
    ns = {k: getattr(builtins, k) for k in names_ if k not in user}
    exec("".join(user.values()), ns)
    probes = ", ".join(names_)
    mro_head = ("".join(user.values()) + "ran = []\ndef ident(x): return x\ndef names(t): return [k.__name__ for k in t]\n"
                f"PROBES = [{probes}, BaseException]\n"
                "def catch(C, X):\n    try:\n        raise C('k')\n    except X:\n        return True\n"
                "    except BaseException:\n        return False\n"
                "def obs(i, mk, inst):\n    try:\n        C = mk()\n    except BaseException as e:\n"
                "        return [i in ran, type(e).__name__ + ': ' + str(e)]\n"
                "    out = [i in ran, names(C.__mro__), names(C.__bases__), C.__base__.__name__, [issubclass(C, X) for X in PROBES]]\n"
                "    if inst:\n        e = C('k')\n        out += [[isinstance(e, X) for X in PROBES], [catch(C, X) for X in PROBES],\n"
                "                str(e), repr(e), e.args, str(C()), str(C('a', 'b'))]\n    return out\n")
    for rn, route in R3D_ROUTES.items():
        for A in names_:
            pre, body, calls = "", "", []
            for i, B in enumerate(names_):
                if B == A:
                    continue
                # generation-time facts from CPython: is the class created, and can it be built from 0 / 1 / 2 args
                inst = False
                try:
                    C = type("C", (ns[A], ns[B]), {})
                    try:
                        C(); C("k"); C("a", "b")
                        inst = True
                    except Exception:
                        inst = False
                except TypeError:
                    pass
                p, ea, eb, df = route(i, A, B)
                pre += p
                body += f"{df}\n    class C({ea}, {eb}):\n        ran.append({i})\n    return C\n"
                calls.append(f"obs({i}, mk{i}, {inst})")
            row(c, f"r3d_mro_{rn}_{A}", mro_head + pre + body + "res = [" + ", ".join(calls) + "]\n", "res")
    # three bases, a mixin among the exception bases, a subclass / an alias of a multi-base class, `type()` with 3 args
    row(c, "r3d_mro_shapes", mro_head + "class Mixin:\n    def who(self): return 'mixin'\n"
        "class VK(ValueError, KeyError): pass\nclass VKSub(VK): pass\nAl = VK\nclass ViaAl(Al): pass\n"
        "class Tri(IndexError, ValueError, MyErr): pass\nclass MVO(Mixin, ValueError, OSError): pass\n"
        "class VMO(ValueError, Mixin, OSError): pass\nclass Dia(VK, MyKey): pass\n"
        "def t3(*bs):\n    return type('T', bs, {})\n"
        # several PLAIN bases that reach the statement as values (no exception among them): the first is the layout base
        "class PA:\n    def a(self): return 'a'\nclass PB:\n    def b(self): return 'b'\n"
        "def dyn(P=PA, Q=PB):\n    class D(P, Q): pass\n    return [names(D.__mro__), names(D.__bases__), D.__base__.__name__, D().a(), D().b()]\n"
        "res = [obs(-1, lambda C=C: C, True) for C in (VK, VKSub, ViaAl, Tri, MVO, VMO, Dia)] + [_k(dyn), "
        "MVO('k').who(), _k(lambda: t3(OSError, AttributeError)), _k(lambda: t3(ImportError, NameError)),"
        " _k(lambda: t3(ValueError, KeyError).__name__), _k(lambda: MVO(2, 'm').errno), _k(lambda: VMO(2, 'm').strerror)]\n", "res")
    # the STATIC `except` legs: a module class named in an `except` clause that is a LATER base of the raised class
    scls = ("class A(Exception): pass\nclass B(Exception): pass\nclass AB(A, B): pass\nclass BA(B, A): pass\n"
            "class KV(MyKey, ValueError): pass\nclass ABSub(AB): pass\nclass EA(MyErr, A): pass\n")
    raised = ("AB", "BA", "KV", "ABSub", "EA")
    caught = ("A", "B", "MyKey", "MyErr", "AB", "KeyError", "ValueError", "LookupError")
    st = "".join(f"def s_{C}_{X}():\n    try:\n        raise {C}('k')\n    except {X}:\n        return True\n"
                 "    except BaseException:\n        return False\n" for C in raised for X in caught)
    row(c, "r3d_mro_static_except", "".join(user.values()) + scls + st
        + "res = [" + ", ".join(f"s_{C}_{X}()" for C in raised for X in caught) + "]\n", "res")
    # cooperative `__init__` across TWO exception bases: a compiled exception class's `__init__` is its JS constructor,
    # whose `super()` is the JS prototype chain (the layout base), not the next class of the MRO
    row(c, "r3d_mro_coop_init", "class A(Exception):\n    def __init__(self, x):\n        super().__init__(x)\n        self.a = 1\n"
        "class B(Exception):\n    def __init__(self, x):\n        super().__init__(x)\n        self.b = 2\n"
        "class C(A, B): pass\nc = C('k')\n"
        "res = [c.a, getattr(c, 'b', 'missing'), c.args, [k.__name__ for k in C.__mro__], isinstance(c, B)]\n", "res",
        xfail="a compiled exception class's `__init__` is its JS constructor: `super().__init__()` reaches the JS "
              "prototype chain (the layout base), so the second exception base's `__init__` never runs (`c.b` is "
              "missing; main too, where the MRO is truncated as well); backlog B-R3j")
    # KeyError's `__str__` slot resolved along the MRO (exceptions.c KeyError_str), against a mixin's `__str__`
    row(c, "r3d_mro_keyerror_str", "class Str:\n    def __str__(self): return 'mixin'\nclass Plain: pass\n"
        "class VK(ValueError, KeyError): pass\nclass KV(KeyError, ValueError): pass\nclass SK(Str, KeyError): pass\n"
        "class KS(KeyError, Str): pass\nclass PK(Plain, KeyError): pass\nclass KOwn(KeyError):\n    def __str__(self): return 'own'\n"
        "class VKOwn(ValueError, KOwn): pass\nclass IK(IndexError, KeyError): pass\n"
        # BaseException_str / ImportError_str / OSError_str have an MRO position too: a mixin AFTER the exception base
        "class VS(ValueError, Str): pass\nclass SV(Str, ValueError): pass\nclass IS(ImportError, Str): pass\n"
        "class OS_(OSError, Str): pass\nclass ES(Exception, Str): pass\n"
        # (`super().__str__()` inside an exception subclass's `__str__` is not resolved by the super proxy, on main
        # too: backlog B-R3g; not an axis of this slot's MRO position)
        "res = [[str(C(*a)) for a in ((), ('k',), (1,), ('a', 'b'), (None,))] + [repr(C('k')), C('k').args]"
        " for C in (KeyError, VK, KV, SK, KS, PK, KOwn, VKOwn, IK, VS, SV, IS, OS_, ES)]"
        " + [ValueError('k').__str__(), KeyError('k').__str__(), type(ValueError('k')).__str__(ValueError('q')),"
        " hasattr(ValueError('k'), '__str__'), '%s|%r' % (KeyError('k'), KeyError('k')), f'{ImportError(1)}', format(KeyError('z'))]\n", "res")


def _printf_conversions():
    """The `bytes %` conversion letters, by probing CPython (a letter the engine rejects says 'unsupported')."""
    import string
    out = []
    for c in string.ascii_letters:
        if c in "hlL":  # the length modifiers (skipped by the grammar, never a conversion)
            continue
        try:
            (b"%" + c.encode()) % (1,)
        except ValueError as e:
            if "unsupported format character" in str(e):
                continue
        except TypeError:
            pass
        out.append(c)
    return out


TYPO_PIN = ("CPython 3.14's keyword-typo suggestion (\". Did you mean 'encoding'?\") is not emitted by THE binder "
            "(__pyBindSig, every builtin): the binder's wording belongs to the stdlib-binder root R5 (another change); "
            "the exception type and the leading text match")


def gen_r4():
    c = "jsc1_r4.json"
    vc = VALUE_CLASSES + (
        "class HasBytes:\n    def __bytes__(self): return b'zz'\n"
        "class BytesBad:\n    def __bytes__(self): return 'no'\n"
        "class BytesSubRet:\n    def __bytes__(self): return BytesSub(b'sub')\n"
        "class IndexBad:\n    def __index__(self): return 'x'\n"
        "class IndexBig:\n    def __index__(self): return 2**64\n"
        "class StrBytes(str):\n    def __bytes__(self): return b'from-bytes'\n"
        "class IntBytes(int):\n    def __bytes__(self): return b'ib'\n"
        "class BA(bytearray): pass\n"
        "class GetItem:\n    def __getitem__(self, k): return 'G' + repr(k)\n"
        "def _tn(f):\n    return re.sub(r' at 0x[0-9a-fA-F]+', ' at 0x', str(_t(f)))\n"
    )
    # ---- (a) construction: kind x source (the catalogue + the count edges + the protocol objects) x arguments ----
    # (the lone surrogate's str LITERAL is a compile-time refusal: pinned by r4_new_lone_surrogate below)
    srcs = {k: v for k, v in VALUES.items() if k != "lone"}
    srcs.update({
        "c2_40": "2**40", "c2_60": "2**60", "c2_63m33": "2**63-33", "c2_63m34": "2**63-34", "c2_64": "2**64", "cn2_64": "-2**64",
        "cnbig": "-10**30", "hasbytes": "HasBytes()", "bytesbad": "BytesBad()", "bytessubret": "BytesSubRet()",
        "indexbad": "IndexBad()", "indexbig": "IndexBig()", "strbytes": "StrBytes('s')", "intbytes": "IntBytes(2)",
        "l_neg": "[-1]", "l_256": "[256]", "l_255": "[0, 255]", "l_big": "[2**70]", "l_float": "[1.5]", "l_none": "[None]",
        "l_str": "['a']", "l_bool": "[True, False]", "l_isub": "[IntSub(65)]", "l_idx": "[HasIndex()]", "t_ok": "(1, 2)",
        "it_ok": "iter([3, 4])", "gen_ok": "(i for i in range(3))", "range3": "range(3)", "d_keys": "{5: 'a'}",
        "set1": "{7}", "ba": "bytearray(b'q')", "bsub_b": "BytesSub(b'r')", "bytes_hi": "b'hi'", "cplx": "1j",
        "obj": "object()", "ba_sub": "BA(b'w')", "str_e": "'\\xe9'",
    })
    argforms = {
        "": "", "enc": ", 'utf-8'", "enc_err": ", 'utf-8', 'strict'", "enc_none": ", None", "enc_int": ", 1",
        "kw_err": ", errors='strict'", "kw_enc": ", encoding='latin-1'", "err_int": ", 'utf-8', 1", "enc_bad": ", 'nope'",
    }
    for kind in ("bytes", "bytearray"):
        for an, af in argforms.items():
            cells = ", ".join(f"_t(lambda: {kind}({sv}{af}))" for sv in srcs.values())
            row(c, f"r4_new_{kind}_{an or 'plain'}", vc + f"res = [{cells}]\n", "res")
        # the access paths: the type as a value, a keyword source, a subclass, `type(b'')`, the unbound __new__
        paths = {
            "value": f"f = {kind}\nres = [_t(lambda: f(v)) for v in VS]\n",
            "kw_source": f"res = [_t(lambda: {kind}(source=v)) for v in VS]\n",
            "subclass": f"class S({kind}): pass\nres = [_t(lambda: S(v)) for v in VS]\n",
            "typeof": f"tobj = type({kind}())\nres = [_t(lambda: tobj(v)) for v in VS]\n",
            "param": f"def mk(v, k={kind}):\n    return k(v)\nres = [_t(lambda: mk(v)) for v in VS]\n",
            "listed": f"fs = [{kind}]\nres = [_t(lambda: fs[0](v)) for v in VS]\n",
        }
        vs = "VS = [" + ", ".join(srcs[k] for k in ("zero", "one", "neg1", "big", "c2_40", "c2_60", "c2_64", "i63", "ni63", "cnbig",
                                                    "true", "isub", "oidx", "indexbad", "indexbig", "hasbytes", "bytesbad",
                                                    "half", "none", "a", "l_neg", "l_256", "l_big", "it_ok", "obj",
                                                    "bytes_hi", "ba", "empty_l")) + "]\n"
        for pn, pb in paths.items():
            row(c, f"r4_new_{kind}_path_{pn}", vc + vs + pb, "res")
        row(c, f"r4_new_{kind}_arity", vc + f"res = [_k(lambda: {kind}(b'a', 'utf-8', 'strict', 1)),"
            f" _k(lambda: {kind}(1, source=2)), _k(lambda: {kind}(encoding='utf-8')), _k(lambda: {kind}(errors='x')),"
            f" _t(lambda: {kind}()), _t(lambda: {kind}(source='a', encoding='ascii'))]\n", "res")
    row(c, "r4_new_kw_typo", vc + "res = [_k(lambda: bytes(sourc=1)), _k(lambda: bytearray(sourc=1))]\n", "res", xfail=TYPO_PIN)
    row(c, "r4_new_capitalised_type_value", vc + "res = []\nfor T in (bytes, bytearray):\n    res.append(_t(lambda: T(3)))\n", "res",
        xfail="a builtin TYPE bound to a Capitalised name is called with `new` (`T is not a constructor`): R1's dynamic-call "
              "lowering, reworked on another change (backlog B-R4c); the lowercase binding of the same value is swept above")
    row(c, "r4_new_lone_surrogate", vc + "s = '\\ud800'\nres = [len(s), _k(lambda: bytes(s, 'utf-8')), _k(lambda: bytearray(s, 'utf-8')),"
        " _k(lambda: bytes(s, 'utf-8', 'surrogatepass'))]\n", "res",
        xfail="a lone-surrogate escape in a str LITERAL is a keyed compile-time refusal (`refusal:lone-surrogate-literal`, "
              "#603): the compiled str cannot hold a lone surrogate with code-point semantics; the run-time value "
              "(`chr(0xD800)`) is swept in the catalogue rows")
    # bytearray subclass __init__ (THE authority through the subclass path) and the sizes reached after a count
    row(c, "r4_new_bytearray_subinit", vc + "class S(bytearray):\n    def __init__(self, *a):\n        super().__init__(*a)\n"
        "res = [_t(lambda: S(3)), _t(lambda: S([-1])), _t(lambda: S(2**64)), _t(lambda: S('a', 'utf-8', 1)), _t(lambda: S(1.5)),"
        " _t(lambda: S(HasIndex())), _t(lambda: S(HasBytes())), _t(lambda: len(S(5))), _t(lambda: S(-1))]\n", "res")
    row(c, "r4_new_counts", vc + "res = [len(bytes(n)) for n in (0, 1, 7, 255, 4096)] + [len(bytearray(n)) for n in (0, 3, 4096)]"
        " + [bytes(3) == b'\\x00' * 3, bytearray(2) == bytearray(b'\\x00\\x00'), type(bytes(IntSub(2))).__name__]\n", "res")

    # ---- (b) bytes % args: the conversion letters (CPython probe) x flags/width/precision x the value catalogue ----
    convs = _printf_conversions()
    NOTES.append(f"R4 (b): bytes % conversion letters from CPython: {''.join(convs)}")
    NOTES.append("R4 (a): the 2**40 count cells assume a host that cannot commit 1 TiB (Linux overcommit heuristic, "
                 "vm.overcommit_memory=0, < 1 TiB RAM+swap): CPython's calloc and the engine's buffer both fail")
    mvals = ", ".join(VALUES[k] for k in ("zero", "negzero", "one", "neg1", "p53", "i63", "big", "half", "e300", "tiny",
                                           "inf", "nnan", "true", "isub", "fsub", "oidx", "ofloat", "oint", "a", "none",
                                           "empty_b", "bsub", "empty_l"))
    mvals += ", b'ab', b'\\xff', bytearray(b'z'), b'q', HasBytes(), BytesBad(), 200, 256, 2**70, '\\xe9', (1,)"
    specs = {"": "", "w5": "5", "lw5": "-5", "p1": ".1", "z5": "05", "alt": "#", "plus": "+", "sp": " ", "star": "*"}
    for cv in convs:
        for sn, sp in specs.items():
            fmt = f"b'<%{sp}{cv}>'"
            arg = "(4, v)" if sp == "*" else "(v,)"
            row(c, f"r4_mod_{cv}_{sn or 'plain'}", vc + f"VS = [{mvals}]\nres = [_tn(lambda: {fmt} % {arg}) for v in VS]\n", "res")
    # the operand kinds and argument forms (single / tuple / mapping / a non-tuple subscriptable / arity), both modes
    forms = {
        "single": "F % 5", "tuple": "F % (1, 2)", "map": "M % {b'a': b'x', b'n': 3}", "map_strkey": "M % {'a': b'x'}",
        "list_map": "b'' % []", "list_pos": "b'%s' % [1]", "getitem": "M % GetItem()", "few": "b'%d %d' % (1,)",
        "many": "b'%d' % (1, 2)", "none_args": "b'' % ()", "int_noconv": "b'' % 5", "bytes_noconv": "b'' % b'x'",
        "pct": "b'%%' % ()", "incomplete": "b'%' % ()", "badconv": "b'%q' % 1", "key_unclosed": "b'%(a' % {}",
        "mixed": "b'%(a)s %s' % {b'a': 1}", "star_bad": "b'%*d' % ('x', 1)", "highbytes": "b'\\xff%s\\x80' % (b'\\xfe',)",
        "len": "len(b'%5d' % 3)", "eq": "(b'%d' % 3) == b'3'", "hash": "hash(b'%d' % 3) == hash(b'3')",
        "ba_left": "bytearray(b'%d') % 3", "sub_left": "BytesSub(b'%d') % 3", "ba_sub_left": "BA(b'%s') % b'q'",
        "inplace": "X", "inplace_ba": "Y", "var_left": "fmt % (b'v',)", "elem_left": "fl[0] % 7",
        "rmod_right": "5 % b'x'", "str_getitem": "'%(k)s' % GetItem()", "str_list_map": "'' % []", "str_bytes_map": "'' % b'x'",
        "str_list_key": "'%(a)s' % [1]", "str_range": "'' % range(2)",
    }
    pre = vc + "F = b'<%d>'\nM = b'%(a)s|%(n)d'\nfmt = b'%s!'\nfl = [b'%x']\nX = b'%d+'\nX %= 9\nY = bytearray(b'%s-')\nY %= b'y'\n"
    row(c, "r4_mod_forms", pre + "res = [" + ", ".join(f"_t(lambda: {e})" for e in forms.values()) + "]\n", "res")
    row(c, "r4_mod_dunder_explicit", vc + "res = [_t(lambda: b'%d'.__mod__(4)), _t(lambda: bytearray(b'%s').__mod__(b'x'))]\n", "res",
        xfail="an explicit dunder-method CALL on a builtin value (`b'%d'.__mod__(4)`) is an AttributeError: the builtin "
              "containers' explicit dunder methods, backlog B-R3c (the operator form is swept above)")
    row(c, "r4_mod_forms_ids", pre + "res = [type(X).__name__, type(Y).__name__, X, Y, (F % 1) is not F, type(BytesSub(b'%d') % 3).__name__]\n", "res")

    # ---- (c) str(object, encoding, errors): every positional/keyword split of the signature, by introspection --------
    sig = inspect.signature(lambda object=b"", encoding="utf-8", errors="strict": None)
    names = list(sig.parameters)
    objs = ["b'hi'", "bytearray(b'ok')", "b'\\xff'", "BytesSub(b'bs')", "'abc'", "StrSub('s')", "5", "None", "b''"]
    encs = ["'utf-8'", "'ascii'", "'latin-1'", "'nope'", "None", "1"]
    errs = ["'strict'", "'replace'", "'ignore'", "'bogus'", "None"]
    import itertools as _it
    for mask in _it.product((0, 1), repeat=3):
        present = [n for n, m in zip(names, mask) if m]
        for k in range(len(present) + 1):
            # only a PREFIX of the signature's order can be positional
            if present[:k] != names[:k]:
                continue
            def call(o, e, r, present=present, k=k):
                vals = {"object": o, "encoding": e, "errors": r}
                parts = [vals[n] for n in present[:k]] + [f"{n}={vals[n]}" for n in present[k:]]
                return f"str({', '.join(parts)})"
            cells = []
            for o in objs:
                for e in (encs if "encoding" in present else ["'utf-8'"]):
                    for r in (errs if "errors" in present else ["'strict'"]):
                        if "object" not in present and o != objs[0]:
                            continue
                        cells.append(f"_t(lambda: {call(o, e, r)})")
            tag = "_".join(present) or "none"
            row(c, f"r4_str_{tag}_{k}pos", vc + "res = [" + ", ".join(cells) + "]\n", "res")
    row(c, "r4_str_errors", vc + "f = str\nres = [_k(lambda: str(1, 2, 3, 4)), _k(lambda: str(b'a', object=b'b')),"
        " _k(lambda: str(b'a', 'utf-8', encoding='utf-8')), _t(lambda: f(b'hi', encoding='ascii')), _k(lambda: f(1, 2, 3, 4)),"
        " _t(lambda: type('')(b'hi', errors='strict')), _t(lambda: str(b'hi', 'utf-8')), _t(lambda: list(map(str, [1, b'x'])))]\n", "res")
    row(c, "r4_str_kw_typo", vc + "res = [_k(lambda: str(b'hi', encodin='utf-8')), _k(lambda: str(b'hi', erors='x'))]\n", "res", xfail=TYPO_PIN)

    # ---- (d) re-entering a running generator: the resumption kind x the generator kind x the re-entry form ---------
    kinds = {
        "def": "def gen():\n    yield 1\n    yield REENTER\n    yield 3\ng = gen()\n",
        "yf": "def gen():\n    yield 1\n    yield from inner()\ndef inner():\n    yield REENTER\ng = gen()\n",
        "meth": "class C:\n    def gen(self):\n        yield 1\n        yield REENTER\nc = C()\ng = c.gen()\n",
        "genexp": "g = (REENTER for _ in range(2))\nnext = next\n",
        "nested": "def gen():\n    def f():\n        return REENTER\n    yield 1\n    yield f()\ng = gen()\n",
    }
    reenters = {"next": "next(g)", "send": "g.send(None)", "throw": "g.throw(KeyError('k'))", "close": "g.close()",
                "dnext": "g.__next__()", "forloop": "[x for x in g]", "list": "list(g)"}
    for kn, kb in kinds.items():
        for rn, rb in reenters.items():
            body = kb.replace("REENTER", rb)
            first = "" if kn == "genexp" else "first = next(g)\n"
            row(c, f"r4_gen_reenter_{kn}_{rn}", body + first +
                "res = [_k(lambda: next(g)), _k(lambda: next(g)), _k(lambda: list(g))]\n", "res")
    row(c, "r4_gen_reenter_catch", "def gen():\n    try:\n        yield next(g)\n    except ValueError as e:\n        yield ('caught', str(e), type(e).__name__)\n"
        "g = gen()\nres = [_k(lambda: next(g)), _k(lambda: next(g))]\n", "res")

    # ---- (e) the class-iterator protocol: what `__iter__` returns x how `__next__` stops x the consumer ----------------
    iters = {
        "self_nonext": "class I:\n    def __iter__(self): return self\n",
        "list": "class I:\n    def __iter__(self): return [1, 2]\n",
        "none": "class I:\n    def __iter__(self): return None\n",
        "int": "class I:\n    def __iter__(self): return 5\n",
        "proper": "class It:\n    def __init__(self): self.i = 0\n    def __next__(self):\n        self.i += 1\n        if self.i > 2: raise StopIteration\n        return self.i\nclass I:\n    def __iter__(self): return It()\n",
        "gen": "class I:\n    def __iter__(self):\n        yield 1\n        yield 2\n",
        "iterof": "class I:\n    def __iter__(self): return iter([4, 5])\n",
    }
    stops = {
        "stop": "raise StopIteration", "stop_arg": "raise StopIteration(42)", "sub": "raise MySI", "sub_arg": "raise MySI(1)",
        "subsub": "raise MySI2('x')", "key": "raise KeyError('k')", "te": "raise TypeError('t')",
    }
    consumers = {"for": "[x for x in O]", "list": "list(O)", "tuple": "tuple(O)", "all": "all(O)", "any": "any(O)",
                 "sum": "sum(O)", "in": "(3 in O)", "sorted": "sorted(O)", "unpack": "unpack(O)", "enum": "list(enumerate(O))",
                 "iter_next": "next(iter(O))", "zip": "list(zip(O, O2))", "set": "set(O)", "dict_fromkeys": "dict.fromkeys(O)",
                 "star": "[*O]", "join": "','.join(map(str, O))", "max": "max(O)", "minmax": "min(O)"}
    cs = "def unpack(o):\n    a, b = o\n    return (a, b)\n"
    for itn, itb in iters.items():
        row(c, f"r4_iter_result_{itn}", cs + itb + "res = [" + ", ".join(
            f"_k(lambda: {e.replace('O2', 'I()').replace('O', 'I()')})" for e in consumers.values()) + "]\n", "res")
    for sn, sb in stops.items():
        body = (cs + "class MySI(StopIteration): pass\nclass MySI2(MySI): pass\n"
                "class I:\n    def __init__(self): self.i = 0\n    def __iter__(self): return self\n"
                f"    def __next__(self):\n        self.i += 1\n        if self.i > 2: {sb}\n        return self.i\n")
        row(c, f"r4_iter_stop_{sn}", body + "res = [" + ", ".join(
            f"_k(lambda: {e.replace('O2', 'I()').replace('O', 'I()')})" for e in consumers.values()) + "]\n", "res")
    # a generator's own `raise StopIteration` subclass (PEP 479: RuntimeError) is not this protocol: pinned by CPython
    row(c, "r4_iter_pep479", "class MySI(StopIteration): pass\ndef g():\n    yield 1\n    raise MySI\n"
        "res = [_k(lambda: list(g()))]\n", "res",
        xfail="PEP 479 (a generator body's StopIteration becomes RuntimeError) is not modelled for ANY StopIteration, plain "
              "or subclass: pre-existing on main (backlog B-R4e), not the class-iterator protocol this root fixes")

    # ---- (f) a growable buffer extended / spliced from ITSELF (the alias), and its siblings -----------------------------
    alias = {
        "extend_self": "b.extend(b)", "extend_slice": "b.extend(b[1:])", "extend_view_list": "b.extend(list(b))",
        "splice_self": "b[0:0] = b", "splice_tail": "b[len(b):] = b", "mul": "b *= 2", "extend_other": "b.extend(bytearray(b'Z'))",
        "extend_bytes": "b.extend(b'Q')", "insert": "b.insert(0, b[1])", "append": "b.append(b[0])",
    }
    for an, ab in alias.items():
        row(c, f"r4_alias_{an}", "def run(f):\n    f()\n    return 'ok'\n" + f"b = bytearray(b'abc')\ndef op():\n    global b\n    {ab}\n"
            "res = [_k(lambda: run(op)), bytes(b), len(b)]\n", "res")
    gen_r4b(c)
    gen_r4c(c)
    row(c, "r4_alias_iadd_self", "def run(f):\n    f()\n    return 'ok'\nb = bytearray(b'abc')\ndef op():\n    global b\n    b += b\n"
        "res = [_k(lambda: run(op)), bytes(b), len(b)]\n", "res",
        xfail="CPython's `b += b` raises BufferError (the operand's buffer export blocks the resize); the JS target has no "
              "buffer-export model and appends (backlog B-R4a, known-limitations D23)")


# =================================================================================================================
# R4 round 2: bytes.__bytes__ identity, the clinic `str` converter, the
# one bytes / bytearray argument clinic, getnextarg's mapping rule, the generator running flag; and the branches the
# round-1 rows never reached (rvjsc1r34 finding 6), each an axis of the code's own branch table.
# =================================================================================================================
def gen_r4b(c):
    bsetup = ("class BS(bytes): pass\nclass BSD(bytes):\n    def __bytes__(self): return self\n"
              "class CB:\n    def __init__(self): self.b = b'cb'\n    def __bytes__(self): return self.b\n"
              "class CBA:\n    def __bytes__(self): return bytearray(b'x')\n"
              "class CBS:\n    def __bytes__(self): return BS(b'sub')\n")
    for vn, V in (("empty", "b''"), ("ab", "b'ab'"), ("sub", "BS(b'q')"), ("subdunder", "BSD(b'd')"),
                  ("bytearray", "bytearray(b'z')"), ("dunder", "CB()"), ("dunder_ba", "CBA()"), ("dunder_sub", "CBS()")):
        row(c, f"r4b_bytes_identity_{vn}", bsetup + f"x = {V}\n"
            "def one():\n    y = bytes(x)\n    return (y is x, type(y).__name__, repr(y), y is getattr(x, 'b', None))\n"
            "def two():\n    y = bytearray(x)\n    return (y is x, type(y).__name__, repr(y))\n"
            "res = [_k(one), _k(two)]\n", "res")
    # the clinic `str` converter: a str, a str SUBCLASS, anything else, positional and keyword
    encs = (("s", "'utf-8'"), ("sub", "StrSub('utf-8')"), ("none", "None"), ("int", "5"), ("bytes", "b'u'"))
    errs = (("absent", None), ("s", "'strict'"), ("sub", "StrSub('ignore')"), ("int", "5"))
    calls = {"str": "str(b'hi', {E}{R})", "str_kw": "str(b'hi', encoding={E}{RK})", "bytes": "bytes('a', {E}{R})",
             "bytes_kw": "bytes('a', encoding={E}{RK})", "bytearray": "bytearray('a', {E}{R})",
             "bytearray_kw": "bytearray(source='a', encoding={E}{RK})", "decode": "b'hi'.decode({E}{R})",
             "decode_kw": "b'hi'.decode(encoding={E}{RK})"}
    for cn, C in calls.items():
        cells = []
        for en, E in encs:
            for rn, R in errs:
                cells.append("_t(lambda: " + C.replace("{E}", E).replace("{R}", "" if R is None else f", {R}")
                             .replace("{RK}", "" if R is None else f", errors={R}") + ")")
        row(c, f"r4b_clinic_{cn}", "class StrSub(str): pass\nres = [" + ", ".join(cells) + "]\n", "res")
    # `errors` is FORWARDED (a lossy encode under ignore / replace / a str-subclass handler)
    fw = [f"_t(lambda: {f}('a\\xe9b', 'ascii', {e}))" for f in ("bytes", "bytearray")
          for e in ("'ignore'", "'replace'", "StrSub('ignore')", "'strict'", "'bogus'")]
    fw += [f"_t(lambda: b'a\\xffb'.decode('utf-8', {e}))" for e in ("'ignore'", "'replace'", "StrSub('replace')")]
    row(c, "r4b_errors_forwarded", "class StrSub(str): pass\nres = [" + ", ".join(fw) + "]\n", "res")
    # one argument clinic for every entry: the builtins and a bytearray subclass's __init__ (counted with keywords)
    argsets = ["()", "('a',)", "('a', 'utf-8')", "('a', 'utf-8', 'strict')", "('a', 'utf-8', 'strict', 'x')",
               "(b'a', 'utf-8', 'strict', 1)", "(1, 2, 3, 4, 5)"]
    kwsets = ["{}", "{'source': 'a', 'encoding': 'utf-8'}", "{'encoding': 'utf-8'}", "{'bogus': 1}",
              "{'source': 'b'}", "{'errors': 'x'}"]
    cells = []
    for A in argsets:
        for KW in kwsets:
            for f in ("S", "bytes", "bytearray"):
                cells.append(f"_t(lambda: {f}(*{A}, **{KW}))")
    row(c, "r4b_bytes_args", "class S(bytearray):\n    def __init__(self, *a, **k):\n        super().__init__(*a, **k)\n"
        "res = [" + ", ".join(cells) + "]\n", "res")
    # getnextarg: a `%(key)` lookup BEFORE the flags / `*`, its value the one pending argument
    fmts = ("'%(a)*d'", "'%(a).*f'", "'%(a)s'", "'%(a)s %s'", "'%s %(a)s'", "'%*d'", "'%(a)*.*f'", "'%(a)d %(a)d'")
    opers = ("{'a': 1}", "{}", "{'a': 'x'}", "(1, 2)", "5", "{'a': 2.5}")
    cells = []
    for F in fmts:
        for O in opers:
            cells.append(f"_t(lambda: {F} % {O})")
            bo = O.replace("'a'", "b'a'").replace("'x'", "b'x'")
            cells.append(f"_t(lambda: b{F} % {bo})")
    row(c, "r4b_printf_mapping_star", "res = [" + ", ".join(cells) + "]\n", "res")
    # the generator running flag (FRAME_EXECUTING): every resumption form re-entering a running generator
    row(c, "r4b_gen_running", "def mk(op):\n    def gen():\n        yield op()\n    return gen()\n"
        "def run(name):\n    holder = []\n    ops = {'next': lambda: next(holder[0]), 'send': lambda: holder[0].send(None),\n"
        "           'throw': lambda: holder[0].throw(KeyError('k')), 'close': lambda: holder[0].close()}\n"
        "    g = mk(ops[name])\n    holder.append(g)\n    try:\n        return ('ok', next(g))\n    except BaseException as e:\n"
        "        return (type(e).__name__, str(e))\n"
        "res = [run('next'), run('send'), run('throw'), run('close')]\n", "res")
    # branches the round-1 rows never executed (rvjsc1r34 finding 6), each from the code's own branch table
    row(c, "r4b_cov_branches",
        "class IterRaises:\n    def __iter__(self): raise ValueError('iter')\n"
        "class IdxRaises:\n    def __index__(self): raise ValueError('idx')\n"
        "class IdxType:\n    def __index__(self): raise TypeError('idxt')\n"
        "class IntSub(int): pass\n"
        "class FloatRaises:\n    def __float__(self): raise ValueError('flt')\n"
        "class OnlyGetitem:\n    def __getitem__(self, i):\n        if i < 2:\n            return i + 65\n        raise IndexError(i)\n"
        "res = [_t(lambda: 1 in IterRaises()), _t(lambda: bytes(IterRaises())), _t(lambda: bytearray(IterRaises())),"
        " _t(lambda: bytes(IdxRaises())), _t(lambda: bytearray(IdxRaises())),"
        " _t(lambda: bytes(IdxType())), _t(lambda: '%.*f' % (2, 1.5)), _t(lambda: b'%.*f' % (2, 1.5)),"
        " _t(lambda: '%*d' % (IntSub(3), 1)), _t(lambda: b'%*d' % (IntSub(3), 1)), _t(lambda: '%f' % FloatRaises()),"
        " _t(lambda: b'%f' % FloatRaises()), _t(lambda: bytes(OnlyGetitem())), _t(lambda: bytearray(OnlyGetitem())),"
        " _t(lambda: str(1, 2, 3, 4)), _t(lambda: str(b'a', 'utf-8', 'strict', 4)), _t(lambda: str(**{}))]\n", "res")


# =================================================================================================================
# =================================================================================================================
# R4 round 3: PyBytes_FromObject / _PyBytes_FromIterator / bytearray___init___impl's
# iterable arm, branch by branch. Generated: constructor (bytes, bytearray, a subclass of each, the type through a
# variable) x the source and the step where it fails (PyObject_GetIter, the first / a later next, the element
# conversion, the range check, the length hint's `__len__` / `__length_hint__` arms) x the exception kind (TypeError,
# a TypeError subclass, ValueError, KeyError, OverflowError, a StopIteration subclass); observed: the result or the
# exception type and message, and the source's step log (which steps ran, in order). Plus the printf engine's dynamic
# `*` width / precision with every sign (the negative-width branch: `b'<%*d>' % (-4, 1)`).
# =================================================================================================================
def gen_r4c(c):
    kinds = {"te": "TypeError('t')", "tesub": "TESub('ts')", "ve": "ValueError('v')", "ke": "KeyError('k')",
             "oe": "OverflowError('o')", "sisub": "SISub('s')"}
    head = ("class TESub(TypeError): pass\nclass SISub(StopIteration): pass\nlog = []\n"
            "class BS(bytes): pass\nclass BAS(bytearray): pass\nfb = bytes\nfba = bytearray\n")
    ctors = {"bytes": "bytes(SRC)", "bytearray": "bytearray(SRC)", "bs": "BS(SRC)", "bas": "BAS(SRC)",
             "var_bytes": "fb(SRC)", "var_bytearray": "fba(SRC)"}
    def src_defs(E):
        return (
            f"def g_first():\n    log.append('n1')\n    raise {E}\n    yield 1\n"
            f"def g_later():\n    log.append('n1')\n    yield 65\n    log.append('n2')\n    raise {E}\n"
            f"def g_conv():\n    log.append('n1')\n    yield 65\n    log.append('n2')\n    yield Bad()\n    log.append('n3')\n    raise {E}\n"
            f"def g_range():\n    log.append('n1')\n    yield 300\n    log.append('n2')\n    raise {E}\n"
            f"class Bad:\n    def __index__(self):\n        log.append('idx')\n        raise {E}\n"
            f"class ItRaise:\n    def __iter__(self):\n        log.append('iter')\n        raise {E}\n"
            f"class NextRaise:\n    def __init__(self): self.i = 0\n    def __iter__(self):\n        log.append('iter')\n        return self\n"
            f"    def __next__(self):\n        self.i += 1\n        log.append('next%d' % self.i)\n"
            f"        if self.i > 2:\n            raise {E}\n        return 64 + self.i\n"
            f"class GetItem:\n    def __getitem__(self, i):\n        log.append('gi%d' % i)\n        if i < 2:\n            return 70 + i\n"
            f"        raise {E}\n"
            f"class LenRaise:\n    def __iter__(self):\n        log.append('iter')\n        return iter([1, 2])\n"
            f"    def __len__(self):\n        log.append('len')\n        raise {E}\n"
            f"class HintRaise:\n    def __iter__(self):\n        log.append('iter')\n        return iter([1, 2])\n"
            f"    def __length_hint__(self):\n        log.append('hint')\n        raise {E}\n")
    sources = ("g_first()", "g_later()", "g_conv()", "g_range()", "ItRaise()", "NextRaise()", "GetItem()",
               "LenRaise()", "HintRaise()")
    for kn, E in kinds.items():
        body = head + src_defs(E)
        cells = []
        for cn, ctor in ctors.items():
            for sname in sources:
                if kn == "sisub" and sname.startswith("g_"):
                    continue  # a StopIteration raised in a generator BODY is PEP 479's (r4c_pep479_gen_body)
                cells.append(f"cell({ctor.replace('SRC', sname)!r}, lambda: {ctor.replace('SRC', sname)})")
        row(c, f"r4c_bytes_iter_{kn}", body + "def cell(label, f):\n    log.clear()\n    r = _k(f)\n    return (label, r, list(log))\n"
            "res = [" + ", ".join(cells) + "]\n", "res")
    # the length hint's value arms (abstract.c PyObject_LengthHint): `__len__` negative / non-int; `__length_hint__`
    # NotImplemented / a float / a negative / a bool / an int subclass / a huge int; `__len__` set to None
    hints = {"len_neg": "def __len__(self): return -1", "len_float": "def __len__(self): return 1.5",
             "len_none": "__len__ = None", "len_big": "def __len__(self): return 2**70",
             "hint_ni": "def __length_hint__(self): return NotImplemented", "hint_float": "def __length_hint__(self): return 2.5",
             "hint_neg": "def __length_hint__(self): return -2", "hint_bool": "def __length_hint__(self): return True",
             "hint_isub": "def __length_hint__(self): return IntSub(3)", "hint_big": "def __length_hint__(self): return 2**70",
             "hint_none": "__length_hint__ = None", "hint_str": "def __length_hint__(self): return '3'",
             "both_len_ok": "def __len__(self): return 2\n    def __length_hint__(self): raise ValueError('never')"}
    for hn, h in hints.items():
        setup = (VALUE_CLASSES + "class S:\n    def __iter__(self): return iter([1, 2])\n    " + h + "\n"
                 "class SubB(bytes): pass\n")
        row(c, f"r4c_bytes_hint_{hn}", setup, "[_k(lambda: bytes(S())), _k(lambda: bytearray(S())), _k(lambda: SubB(S())), _k(lambda: bytes(iter(S())))]")
    # dynamic `*` width / precision: every sign, zero, an int subclass, a bool, and a non-int, for str and bytes
    stars = {"neg": "-4", "zero": "0", "pos": "4", "isub_neg": "IntSub(-3)", "true": "True", "big": "2**40", "float": "1.5"}
    for st, w in stars.items():
        cells = []
        for f in ("<%*d>", "<%-*d>", "<%*s>", "<%.*f>", "<%*.*f>", "<%0*d>", "<%*x>", "<%*c>"):
            args = f"({w}, 2, 1.25)" if f == "<%*.*f>" else (f"({w}, 1.25)" if "f" in f else (f"({w}, 65)" if "c" in f else f"({w}, 1)"))
            bargs = args.replace(", 1)", ", b'q')") if "s" in f else args
            cells.append(f"_t(lambda: {f!r} % {args})")
            cells.append(f"_t(lambda: b{f!r} % {bargs})")
        row(c, f"r4c_mod_star_{st}", VALUE_CLASSES, "[" + ", ".join(cells) + "]")
    # the C ranges of a `*` width (Py_ssize_t) and precision (C int), and of a literal width / precision
    lims = ("2**63 - 1", "2**63", "-2**63", "-2**63 - 1", "2**31", "2**31 - 1", "-2**31 - 1")
    cells = []
    for w in lims:
        for f, a in (("%*d", f"({w}, 1)"), ("%.*d", f"({w}, 1)"), ("%.*s", f"({w}, 'ab')")):
            if w not in ("2**63", "-2**63 - 1") and f == "%*d":
                continue  # a real allocation of that many characters
            if w in ("2**31 - 1",) and f == "%.*d":
                continue
            cells.append(f"_t(lambda: {f!r} % {a})")
            cells.append(f"_t(lambda: b{f!r} % {a.replace(chr(39) + 'ab' + chr(39), 'b' + chr(39) + 'ab' + chr(39))})")
    for lit in ("'%9223372036854775808d' % 1", "b'%9223372036854775808d' % 1", "'%.2147483648f' % 1.0",
                "b'%.2147483648f' % 1.0", "'%.2147483648s' % 'a'", "b'%.99999999999s' % b'a'", "'%.0010s' % 'abc'"):
        cells.append(f"_t(lambda: {lit})")
    row(c, "r4c_mod_star_limits", VALUE_CLASSES, "[" + ", ".join(cells) + "]")
    # coverage axes (round 3): the `%` operator's operand kinds, a dict operand's `%(key)` hit and miss
    mods = ["True % 2", "5 % True", "True % True", "5.5 % 2.0", "-7 % 3", "7 % -3", "-7.5 % 2", "7 % 0", "7.0 % 0.0",
            "2**70 % 3", "-2**70 % 7", "IntSub(7) % 2", "7 % IntSub(4)", "'%s' % True", "b'%d' % True"]
    row(c, "r4c_cov_mod_kinds", VALUE_CLASSES, "[" + ", ".join(f"_t(lambda: {m})" for m in mods) + "]")
    maps = ["'%(a)s' % {'a': 1}", "'%(a)s' % {'b': 1}", "'%(a)s' % dict(a=2)", "'%(a)s|%(b)s' % dict(a=1, b=2)",
            "b'%(a)s' % {b'a': b'x'}", "b'%(a)s' % {b'b': 1}", "'%(a)s' % DictSub(a=3)", "'%.0000000005f' % 1.5",
            "b'%.0000000003s' % b'abcd'", "'%d %d' % (1, 2, 3)", "b'%d' % (1, 2)"]
    row(c, "r4c_cov_mod_maps", VALUE_CLASSES, "[" + ", ".join(f"_t(lambda: {m})" for m in maps) + "]")
    # PEP 479 inside a generator BODY (pre-existing on main: no RuntimeError conversion; backlog B-R4d)
    row(c, "r4c_pep479_gen_body", "class SISub(StopIteration): pass\ndef g():\n    raise SISub('s')\n    yield 1\n"
        "def h():\n    raise StopIteration\n    yield 1\n", "[_k(lambda: list(g())), _k(lambda: bytes(g())), _k(lambda: list(h()))]",
        xfail="a StopIteration raised inside a generator BODY is not converted to `RuntimeError: generator raised "
              "StopIteration` (PEP 479; pre-existing on main; backlog B-R4d)")


def check_under_cpython(rows):
    """Every row must run under CPython (a generator bug is never a pin)."""
    bad = []
    for r in rows:
        ns = {}
        try:
            exec(r["_setup"], ns)
            eval(r["expr"], ns)
        except BaseException as e:  # noqa: BLE001 -- any failure is a generator bug
            bad.append((r["id"], f"{type(e).__name__}: {e}"))
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="comma-separated roots (r1,r2,...)")
    ap.add_argument("--check", action="store_true", help="verify the committed corpora equal the generator output")
    ap.add_argument("--triage", nargs="+", metavar="PYTHS", help="run the plan section-1 programs on <pyths> [ids...]")
    a = ap.parse_args(argv)
    if a.triage:
        sys.path.insert(0, str(HERE))
        import jsc1_triage_programs as t
        t.triage(a.triage[0], a.triage[1:])
        return 0
    gens = {"r1": gen_r1, "r2": gen_r2, "r3": gen_r3, "r4": gen_r4}
    for name, g in gens.items():
        if a.only and name not in a.only.split(","):
            continue
        g()
    rc = 0
    for corpus, rows in ROWS.items():
        ids = [r["id"] for r in rows]
        assert len(ids) == len(set(ids)), "duplicate row ids"
        bad = check_under_cpython(rows)
        if bad:
            for rid, msg in bad:
                print(f"GENERATOR BUG {rid}: {msg}", file=sys.stderr)
            return 1
        text = json.dumps(rows, indent=1, ensure_ascii=True) + "\n"
        out = OUT / corpus
        manifest = json.loads((OUT / "MANIFEST.json").read_text(encoding="utf-8"))
        entry = {"rows": len(rows), "skips": [], "xfails": [r["id"] for r in rows if "_xfail" in r]}
        if a.check:
            if manifest["corpora"].get(corpus) != entry:
                print(f"STALE MANIFEST.json entry for {corpus}", file=sys.stderr)
                rc = 1
        else:
            manifest["corpora"][corpus] = entry
            (OUT / "MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        if a.check:
            if out.read_text(encoding="utf-8") != text:
                print(f"STALE {out}: regenerate with gen_jsc1_sweep.py", file=sys.stderr)
                rc = 1
            else:
                print(f"{corpus}: {len(rows)} rows, up to date")
        else:
            out.write_text(text, encoding="utf-8")
            print(f"wrote {out}: {len(rows)} rows")
    for n in NOTES:
        print("NOTE", n)
    return rc
