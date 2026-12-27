"""Generated differential rows for the attribute lookup, NFKC-normalised names and the type of an object.

    python3.14 tests/differential/gen_attr_lookup_621.py

writes `corpus.d/attr_lookup_621.json` and its entry in `corpus.d/MANIFEST.json`. Three families:

* `getter` -- a `@property` getter that changes its own entry in the class before it returns
  (`Objects/object.c:_PyObject_GenericGetAttrWithDict` captures the entry and calls a data descriptor's
  `__get__` before anything else; its result is returned unchanged):
  name (class-private `__x` / public `y`) x effect on the entry (none, rebind to a number, delete, replace
  with a function / a lambda / a property / a builtin data descriptor) x the getter's result (a builtin
  data descriptor, a function, a lambda, a class, a property object, a number) x read path (inside a method,
  an attribute read outside the class, `getattr`, a subclass instance). Observed: whether the first read is
  the getter's result itself, how often the getter ran, and what a second read gives (called when callable).
* `nfkc` -- a non-ASCII spelling whose NFKC form is a hard keyword (`Parser/pegen.c`: keywords are classified
  on the source text; the NAME is normalised afterwards) x binding kind.
* `shadow` -- an attribute named after a host property (`constructor`, `name`, `prototype`, `__proto__`) on
  an instance or a class x its value x an observable that names or uses the object's type (`Py_TYPE`).
* `lookup` -- one value-position read per receiver kind the lookup serves (compiled instances, class objects,
  `super()`, bound methods, functions, generators, builtin values and their subclasses, exceptions).
* `host` -- a name the JS host also defines (`__proto__`, `constructor`, `toString`, `valueOf`,
  `hasOwnProperty`; and a control name) x the kind of its Python entry (class value, a class as a class value,
  method, property,
  staticmethod, classmethod, instance attribute, none) x receiver form (instance, subclass instance, a
  `type()`-made subclass instance, a `type()`-made class from a namespace dict, an exception subclass instance,
  a `type()`-made subclass of it)
  x read path (`.`, `getattr`, `getattr` with a default, `hasattr`, `self.` inside a method).
  `Objects/typeobject.c:find_name_in_mro` looks in type namespaces only, so a Python entry is found whatever
  its spelling and a host member is no entry. Rows tagged `_r54` are the round-5 review's 54-case family.
* `hoststore` -- a store to a host-colliding name (`Objects/object.c:_PyObject_GenericSetAttrWithDict`: a data
  descriptor's `__set__`, else the instance dict): name x entry kind (none, class value, property with a setter,
  read-only property) x store path (`.`, `setattr`, `+=`, `+=` with nothing to read, `self.` in `__init__`,
  `self.` in an exception's
  `__init__`); observed: the value read back, and that the object's type and chain are unchanged.
* `fastpath` -- the lookup's cached fast path (an instance's own attribute where its type has no data descriptor of
  the name): receiver (a compiled instance, a subclass instance, a `type()`-made one, and the receivers the cache
  must refuse: dict / list / int / str / exception subclass instances, a `type()`-made exception subclass) x what
  the type holds under the instance attribute's name (nothing, a method, a class value, a property with a setter,
  a builtin method the base type defines) x read path (`.`, `getattr`, `self.`, after a store, a second
  instance); the same entries under a class-private name set and read inside the class (`self.__v`, read
  twice); an instance attribute named like a builtin base's method or a host member, on every receiver; plus a
  dict subclass whose KEY has the attribute's name.
* `late` -- the type changes after an instance's attribute was read (the lookup's type attribute cache,
  `PyType_Modified`): a data descriptor or a class value added, a descriptor deleted, on the class or a base,
  by an attribute store, `setattr`, or a function; observed before and after, by `.`, `getattr` and `self.`.
  Each read after the change is made twice (the rebuilt record answers the second). A subclass instance read
  after only its base's record was rebuilt (a property stored on the subclass decides).
  Plus a protocol dunder (`__len__`) stored on a class (or a builtin-subclass class) after an instance and a
  subclass exist (with or without a body definition, the subclass's own definition; a function, a lambda,
  another class's method, None), by `.` or `setattr`; observed through `len()`.

Every row is executed here first: a program that fails in CPython is a generator bug. Rows that differ for a
reason outside this surface are pinned with `_xfail` from `generators/attr_lookup_621.pins.json`.
"""
import json
import keyword
import pathlib
import sys

HELPERS = (
    "def _show(v):\n"
    "    if v is None or isinstance(v, (bool, int, float, str, list, tuple, dict)):\n"
    "        return repr(v)\n"
    "    if isinstance(v, property):\n"
    "        return 'property'\n"
    "    if callable(v):\n"
    "        return 'callable:' + str(getattr(v, '__name__', '?'))\n"
    "    return 'obj:' + type(v).__name__\n"
    "def _probe(f):\n"
    "    try:\n"
    "        return _show(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "def _same(f, want):\n"
    "    try:\n"
    "        v = f()\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "    return 'same' if v is want else _show(v)\n"
    "class Plain:\n"
    "    pass\n"
)

# ---------------------------------------------------------------- family `getter`

GETTER_NAMES = [("priv", "__x", "_P__x"), ("pub", "y", "y")]
EFFECTS = [
    ("none", "pass"),
    ("rebind", "P.{n} = 0"),
    ("delete", "del P.{n}"),
    ("func", "P.{n} = fn"),
    ("lam", "P.{n} = lam"),
    ("prop", "P.{n} = property(lambda self: 'np')"),
    ("bdescr", "P.{n} = float.real"),
]
RESULTS = [("freal", "float.real"), ("fn", "fn"), ("lam", "lam"), ("cls", "Plain"), ("pobj", "pobj"), ("int", "5")]
PATHS = [
    ("method", "o.read()"),
    ("outside", "o.{m}"),
    ("getattr", "getattr(o, '{m}')"),
    ("sub", "Q().read()"),
]
# the 54-case subset: private name x the six effects that change the entry x three results x three paths
FIFTY_FOUR = ({"priv"}, {"rebind", "delete", "func", "lam", "prop", "bdescr"}, {"freal", "fn", "cls"},
              {"method", "outside", "getattr"})


def getter_rows():
    for nid, n, m in GETTER_NAMES:
        for eid, eff in EFFECTS:
            for rid, res in RESULTS:
                for pid, path in PATHS:
                    setup = HELPERS + (
                        "_calls = []\n"
                        "def fn(self=None):\n"
                        "    return 'fn:' + type(self).__name__\n"
                        "lam = lambda self=None: 'lam:' + type(self).__name__\n"
                        "def _call(v):\n"
                        "    return v() if callable(v) and not isinstance(v, type) else v\n"
                        "pobj = property(lambda self: 'pobj')\n"
                        "class P:\n"
                        "    @property\n"
                        f"    def {n}(self):\n"
                        "        _calls.append(1)\n"
                        f"        {eff.format(n=n)}\n"
                        f"        return {res}\n"
                        "    def read(self):\n"
                        f"        return self.{n}\n"
                        "class Q(P):\n"
                        "    pass\n"
                        "o = P()\n"
                    )
                    read = path.format(m=m)
                    expr = f"[_same(lambda: {read}, {res}), len(_calls), _probe(lambda: _call({read}))]"
                    tag = "_k54" if (nid in FIFTY_FOUR[0] and eid in FIFTY_FOUR[1] and rid in FIFTY_FOUR[2]
                                     and pid in FIFTY_FOUR[3]) else ""
                    yield {"id": f"al621_getter__{nid}__{eid}__{rid}__{pid}{tag}", "_setup": setup, "expr": expr}


# ---------------------------------------------------------------- family `nfkc`

def fullwidth(word):
    return "".join(chr(ord(c) - ord("a") + 0xFF41) if "a" <= c <= "z" else c for c in word)


KEYWORDS = sorted(k for k in keyword.kwlist if k not in ("None", "True", "False"))
BINDINGS = [
    ("module", "{N} = 7\n", "{N}"),
    ("local", "def f():\n    {N} = 7\n    return {N}\n", "f()"),
    ("param", "def f({N}):\n    return {N}\n", "[f(7), f(**{{'{k}': 8}})]"),
    ("attr", "o = Plain()\no.{N} = 7\n", "[o.{N}, getattr(o, '{k}')]"),
    ("classattr", "class K:\n    {N} = 7\n", "[K.{N}, getattr(K(), '{k}')]"),
    ("defname", "def {N}():\n    return 7\n", "[{N}(), {N}.__name__]"),
    ("classname", "class {N}:\n    pass\n", "[{N}.__name__, type({N}()).__name__]"),
    ("for", "def f():\n    t = 0\n    for {N} in range(4):\n        t += {N}\n    return t\n", "f()"),
    ("global", "{N} = 1\ndef f():\n    global {N}\n    {N} = 7\nf()\n", "{N}"),
    ("nonlocal", "def f():\n    {N} = 1\n    def g():\n        nonlocal {N}\n        {N} = 7\n    g()\n    return {N}\n",
     "f()"),
    ("comp", "", "[{N} * 2 for {N} in range(3)]"),
    ("lambda", "", "(lambda {N}: {N} + 1)(6)"),
    ("importas", "import math as {N}\n", "{N}.floor(7.5)"),
    ("exceptas", "def f():\n    try:\n        raise ValueError('v')\n    except ValueError as {N}:\n        return str({N})\n",
     "f()"),
    ("kwdefault", "class K:\n    def m(self, {N}=7):\n        return {N}\n", "[K().m(), K().m(**{{'{k}': 3}})]"),
]


def nfkc_rows():
    for k in KEYWORDS:
        n = fullwidth(k)
        for bid, setup, expr in BINDINGS:
            yield {"id": f"al621_nfkc__{k}__{bid}", "_setup": HELPERS + setup.format(N=n, k=k),
                   "expr": expr.format(N=n, k=k)}


# ---------------------------------------------------------------- family `shadow`

SHADOWS = [
    ("inst_constructor", "inst", "constructor"),
    ("inst_name", "inst", "name"),
    ("inst_prototype", "inst", "prototype"),
    ("inst_proto", "inst", "__proto__"),
    ("cls_constructor", "cls", "constructor"),
    ("cls_name", "cls", "name"),
]
VALUES = [("int", "int"), ("decoy", "decoy"), ("other", "Other"), ("none", "None")]
OBSERVABLES = [
    ("setter_msg", "_probe(lambda: setattr(p, 'ro', 2))"),
    ("deleter_msg", "_probe(lambda: delattr(p, 'ro'))"),
    ("type_name", "_probe(lambda: type(p).__name__)"),
    ("classmethod", "_probe(lambda: p.c())"),
    ("isinstance", "_probe(lambda: [isinstance(p, P), isinstance(p, Other)])"),
    ("missing_msg", "_probe(lambda: p.missing)"),
    ("binop_msg", "_probe(lambda: p + 1)"),
    ("repr", "_probe(lambda: repr(p).split(' at ')[0])"),
    ("copy", "_probe(lambda: type(copy.copy(p)).__name__)"),
    ("exc_match", "_probe(lambda: _catch(e))"),
    ("exc_type", "_probe(lambda: type(e).__name__)"),
]


def shadow_rows():
    for sid, where, attr in SHADOWS:
        for vid, val in VALUES:
            body = f"    {attr} = {val}\n" if where == "cls" else ""
            store = f"p.{attr} = {val}\ne.{attr} = {val}\n" if where == "inst" else ""
            setup = HELPERS + (
                "import copy\n"
                "class Other:\n"
                "    pass\n"
                "def decoy():\n"
                "    return 'decoy'\n"
                "class P:\n"
                + body +
                "    @property\n"
                "    def ro(self):\n"
                "        return 1\n"
                "    @classmethod\n"
                "    def c(cls):\n"
                "        return cls.__name__\n"
                "class E(Exception):\n"
                + body +
                "    pass\n"
                "def _catch(x):\n"
                "    try:\n"
                "        raise x\n"
                "    except E:\n"
                "        return 'E'\n"
                "    except Exception:\n"
                "        return 'Exception'\n"
                "p = P()\n"
                "e = E('m')\n"
                + store
            )
            for oid, obs in OBSERVABLES:
                yield {"id": f"al621_shadow__{sid}__{vid}__{oid}", "_setup": setup, "expr": obs}


# ---------------------------------------------------------------- family `lookup`
# every receiver kind the lookup serves, read in value position (whole-function coverage of the lookup)

LOOKUP_SETUP = HELPERS + (
    "class A:\n"
    "    k = 1\n"
    "    r = float.real\n"
    "    h = bytes.hex\n"
    "    def m(self):\n"
    "        return 'm:' + type(self).__name__\n"
    "    @staticmethod\n"
    "    def s():\n"
    "        return 's'\n"
    "    @classmethod\n"
    "    def c(cls):\n"
    "        return 'c:' + cls.__name__\n"
    "    @property\n"
    "    def p(self):\n"
    "        return 'p'\n"
    "    def __priv(self):\n"
    "        return 'priv'\n"
    "    def get_priv(self):\n"
    "        return self.__priv\n"
    "    @staticmethod\n"
    "    def priv_of(o):\n"
    "        return o.__v\n"
    "class B(A):\n"
    "    def m(self):\n"
    "        return super().m\n"
    "class G:\n"
    "    def __getattr__(self, name):\n"
    "        return 'ga:' + name\n"
    "class L(list):\n"
    "    tag = 't'\n"
    "class I(int):\n"
    "    pass\n"
    "def gen():\n"
    "    yield 1\n"
    "a = A()\n"
    "a.own = 5\n"
    "b = B()\n"
    "def tagged():\n"
    "    return 1\n"
    "tagged.tag = 'tg'\n"
)
LOOKUPS = [
    ("inst_own", "a.own"), ("inst_classvalue", "a.k"), ("inst_method_value", "_probe(lambda: (a.m)())"),
    ("inst_static_value", "_probe(lambda: (a.s)())"), ("inst_classmethod_value", "_probe(lambda: (a.c)())"),
    ("inst_property", "a.p"), ("inst_builtin_datadescr", "_probe(lambda: a.r)"),
    ("inst_builtin_methoddescr", "_probe(lambda: a.h)"), ("inst_missing", "_probe(lambda: a.nope)"),
    ("inst_getattr_hook", "_probe(lambda: G().nope)"), ("inst_module", "a.__module__"),
    ("inst_missing_dunder", "_probe(lambda: a.__nope__)"), ("inst_private_method_value", "_probe(lambda: a.get_priv()())"),
    ("none_private", "_probe(lambda: A.priv_of(None))"), ("inst_private_missing", "_probe(lambda: A.priv_of(a))"),
    ("getattr_default", "getattr(a, 'nope', 'dflt')"), ("hasattr_pair", "[hasattr(a, 'm'), hasattr(a, 'nope')]"),
    ("class_method", "_probe(lambda: A.m)"), ("class_static", "_probe(lambda: A.s())"),
    ("class_classmethod", "_probe(lambda: A.c())"), ("class_property", "_probe(lambda: A.p)"),
    ("class_builtin_datadescr", "_probe(lambda: A.r)"), ("class_missing", "_probe(lambda: A.nope)"),
    ("subclass_classvalue", "_probe(lambda: B.k)"), ("subclass_method", "_probe(lambda: B.c())"),
    ("subclass_module", "B.__module__"), ("super_method_value", "_probe(lambda: b.m()())"),
    ("bound_method_attr", "_probe(lambda: a.m.__func__.__name__)"),
    ("bound_method_missing", "_probe(lambda: a.m.nope)"), ("function_attr", "tagged.tag"),
    ("generator_close", "_probe(lambda: gen().close())"), ("generator_missing", "_probe(lambda: gen().nope)"),
    ("int_missing", "_probe(lambda: (5).nope)"), ("str_missing", "_probe(lambda: 'a'.nope)"),
    ("list_missing", "_probe(lambda: [1].nope)"), ("dict_method_value", "_probe(lambda: {'a': 1}.get('a'))"),
    ("dict_missing", "_probe(lambda: {'a': 1}.nope)"), ("set_missing", "_probe(lambda: {1}.nope)"),
    ("int_classmethod_value", "_probe(lambda: (5).from_bytes(b'\\x01', 'big'))"),
    ("float_classmethod_value", "_probe(lambda: (0.5).fromhex('0x1p-1'))"),
    ("listsub_attr", "_probe(lambda: L([1]).tag)"), ("listsub_method", "_probe(lambda: L([1, 2]).count(2))"),
    ("intsub_classmethod", "_probe(lambda: type(I(3).from_bytes(b'\\x02', 'big')).__name__)"),
    ("intsub_real", "_probe(lambda: I(3).real)"), ("type_name", "_probe(lambda: int.__name__)"),
    ("type_missing", "_probe(lambda: int.nope)"), ("exc_args", "_probe(lambda: ValueError('v').args)"),
    ("exc_missing", "_probe(lambda: ValueError('v').nope)"), ("exc_module", "_probe(lambda: ValueError('v').__module__)"),
    ("exc_type_of_index", "_probe(lambda: _exc_type(lambda: [][1]))"),
    ("exc_type_of_key", "_probe(lambda: _exc_type(lambda: {}['k']))"),
    ("exc_type_of_zero", "_probe(lambda: _exc_type(lambda: 1 // 0))"),
    ("exc_type_of_none_call", "_probe(lambda: _exc_type(lambda: (lambda f: f())(None)))"),
    ("dir_instance", "sorted(n for n in dir(a) if n in ('own', 'k', 'm', 'p', 'zz'))"),
    ("binop_int_inst", "_probe(lambda: 1 + a)"), ("binop_inst_int", "_probe(lambda: a + 1)"),
    ("inst_own_over_classvalue", "_probe(lambda: _own(A(), 'k', 9))"),
    ("inst_own_over_method", "_probe(lambda: _own(A(), 'm', 3))"),
    ("subclass_classmethod_value", "_probe(lambda: (B.c)())"), ("subclass_static_value", "_probe(lambda: (B.s)())"),
    ("class_classmethod_value", "_probe(lambda: (A.c)())"), ("class_method_value_call", "_probe(lambda: (A.m)(b))"),
    ("gen_close_value", "_probe(lambda: _gv('close'))"), ("gen_send_value", "_probe(lambda: _gv('send'))"),
    ("gen_next_value", "_probe(lambda: _gv('__next__'))"), ("gen_qualname", "_probe(lambda: type(gen().__qualname__).__name__)"),
    ("inst_dunder_eq_value", "_probe(lambda: (a.__eq__)(a))"), ("inst_dunder_hash_value", "_probe(lambda: type((a.__hash__)()).__name__)"),
    ("inst_dunder_str_value", "_probe(lambda: (a.__str__)().split(' at ')[0])"),
    ("inst_class_dunder", "_probe(lambda: a.__class__.__name__)"),
    ("inst_module_own", "_probe(lambda: M().__module__)"), ("counter_module", "_probe(lambda: collections.Counter().__module__)"),
    ("type_module", "_probe(lambda: int.__module__)"), ("type_qualname", "_probe(lambda: int.__qualname__)"),
    ("type_type_missing", "_probe(lambda: type.nope)"), ("exc_class_missing", "_probe(lambda: ValueError.nope)"),
    ("exc_class_module", "_probe(lambda: ValueError.__module__)"),
    ("kwargs_get_value", "_probe(lambda: (lambda **kw: (kw.get)('a'))(a=1))"),
    ("kwargs_len_value", "_probe(lambda: (lambda **kw: (kw.__len__)())(a=1))"),
    ("kwargs_fromkeys_value", "_probe(lambda: (lambda **kw: (kw.fromkeys)(['z']))(a=1))"),
    ("kwargs_missing", "_probe(lambda: (lambda **kw: kw.nope)(a=1))"),
    ("intsub_classmethod_value", "_probe(lambda: type(_bv(I(3), 'from_bytes')(b'\\x02', 'big')).__name__)"),
    ("strsub_static_value", "_probe(lambda: _bv(S('a'), 'maketrans')('a', 'b'))"),
    ("float_real_value", "_probe(lambda: (2.5).real)"), ("bool_imag", "_probe(lambda: True.imag)"),
    ("getattr_subclass_classmethod", "_probe(lambda: getattr(B, 'c')())"),
    ("getattr_subclass_static", "_probe(lambda: getattr(B, 's')())"),
    ("getattr_subclass_method", "_probe(lambda: getattr(B, 'get_priv')(b)())"),
    ("getattr_class_datadescr", "_probe(lambda: getattr(B, 'r'))"),
    ("getattr_exc_class_module", "_probe(lambda: getattr(KeyError, '__module__'))"),
    ("getattr_class_module_unset", "_probe(lambda: getattr(N, '__module__'))"),
    ("getattr_inst_module_unset", "_probe(lambda: getattr(N(), '__module__'))"),
    ("inst_own_proto", "_probe(lambda: _own(N(), '__proto__', 7))"),
    ("inst_missing_proto", "_probe(lambda: N().__proto__)"),
    ("type3_type_is", "_probe(lambda: [type(T3()) is T3, type(T3()).__name__, isinstance(T3(), A)])"),
    ("type3_class_value", "_probe(lambda: [T3().k, T3().z, T3().m()])"),
    ("type3_function_value", "_probe(lambda: T3().f())"),
    ("type3_copy", "_probe(lambda: type(copy.copy(T3())).__name__)"),
    ("type3_exc_match", "_probe(lambda: _exc_type(lambda: _raise(TE('x'))))"),
    ("type3_property_rebinds", "_probe(lambda: [T4().q is float.real, T4().q])"),
    ("type3_sub_type_is", "_probe(lambda: [type(T5()) is T5, type(T5()).__name__, T5().k])"),
    ("type3_inherited_property_rebinds", "_probe(lambda: [T6().q is float.real, len(_qcalls)])"),
]
EXTRA_SETUP = (
    "import collections\n"
    "class M:\n"
    "    __module__ = 'mymod'\n"
    "class N:\n"
    "    pass\n"
    "class S(str):\n"
    "    pass\n"
    "def _own(o, name, v):\n"
    "    setattr(o, name, v)\n"
    "    return getattr(o, name)\n"
    "def _gv(name):\n"
    "    g = gen()\n"
    "    f = getattr(g, name)\n"
    "    return f(None) if name == 'send' else f()\n"
    "import copy\n"
    "T3 = type('T3', (A,), {'z': 2, 'f': lambda self: 'f:' + type(self).__name__})\n"
    "TE = type('TE', (KeyError,), {})\n"
    "def _qget(self):\n"
    "    T4.q = 0\n"
    "    return float.real\n"
    "T4 = type('T4', (), {'q': property(_qget)})\n"
    "class T5(T3):\n"
    "    pass\n"
    "_qcalls = []\n"
    "class PQ:\n"
    "    @property\n"
    "    def q(self):\n"
    "        _qcalls.append(1)\n"
    "        PQ.q = 0\n"
    "        return float.real\n"
    "T6 = type('T6', (PQ,), {})\n"
    "def _raise(e):\n"
    "    raise e\n"
    "def _bv(o, name):\n"
    "    return getattr(o, name)\n"
)
EXC_HELPER = (
    "def _exc_type(f):\n"
    "    try:\n"
    "        f()\n"
    "    except BaseException as e:\n"
    "        return [type(e).__name__, isinstance(e, Exception)]\n"
)


def lookup_rows():
    for lid, expr in LOOKUPS:
        yield {"id": f"al621_lookup__{lid}", "_setup": LOOKUP_SETUP + EXC_HELPER + EXTRA_SETUP, "expr": expr}


# ---------------------------------------------------------------- family `host`

HOST_NAMES = ["__proto__", "constructor", "toString", "valueOf", "hasOwnProperty", "ctl"]
# (kind, class-body text, namespace-dict entry for a `type()`-made class)
HOST_KINDS = [
    ("value", "    {n} = 7\n", "'{n}': 7"),
    ("valcls", "    {n} = Other\n", "'{n}': Other"),
    ("method", "    def {n}(self):\n        return 'm:' + type(self).__name__\n",
     "'{n}': lambda self: 'm:' + type(self).__name__"),
    ("prop", "    @property\n    def {n}(self):\n        return 'p:' + type(self).__name__\n",
     "'{n}': property(lambda self: 'p:' + type(self).__name__)"),
    ("static", "    @staticmethod\n    def {n}():\n        return 's'\n", "'{n}': staticmethod(lambda: 's')"),
    ("cmeth", "    @classmethod\n    def {n}(cls):\n        return 'c:' + cls.__name__\n",
     "'{n}': classmethod(lambda cls: 'c:' + cls.__name__)"),
    ("inst", "    def __init__(self):\n        self.{n} = 7\n", "'__init__': _init"),
    ("none", "", ""),
]
HOST_RECEIVERS = ["inst", "sub", "type3", "typens", "exc", "exc3"]
HOST_PATHS = [
    ("dot", "o.{n}"),
    ("getattr", "getattr(o, '{n}')"),
    ("default", "getattr(o, '{n}', 'dflt')"),
    ("hasattr", "hasattr(o, '{n}')"),
    ("self", "o.rd()"),
]
R54 = ({"__proto__", "ctl"}, {"value", "method", "prop"}, {"inst", "sub", "type3"}, {"dot", "getattr", "hasattr"})


def host_rows():
    for n in HOST_NAMES:
        for kid, body, nsent in HOST_KINDS:
            for rv in HOST_RECEIVERS:
                rd = f"    def rd(self):\n        return self.{n}\n"
                cls_body = body.format(n=n) + rd
                setup = HELPERS + (
                    "def _use(v):\n"
                    "    return ['call', v()] if callable(v) and not isinstance(v, type) else v\n"
                    "def _init(self):\n"
                    f"    self.{n} = 7\n"
                    "def _rd(self):\n"
                    f"    return self.{n}\n"
                    "class Other:\n"
                    "    pass\n"
                )
                if rv in ("inst", "sub", "type3"):
                    setup += "class P:\n" + cls_body
                    setup += {"inst": "o = P()\n", "sub": "class Q(P):\n    pass\no = Q()\n",
                              "type3": "T = type('T', (P,), {})\no = T()\n"}[rv]
                elif rv == "typens":
                    ents = ", ".join(e for e in (nsent.format(n=n), "'rd': _rd") if e)
                    setup += "T = type('T', (), {" + ents + "})\no = T()\n"
                else:
                    setup += "class E(Exception):\n" + cls_body
                    setup += "o = E()\n" if rv == "exc" else "T = type('T', (E,), {})\no = T()\n"
                for pid, path in HOST_PATHS:
                    read = path.format(n=n)
                    expr = f"_probe(lambda: {read})" if pid == "hasattr" else f"_probe(lambda: _use({read}))"
                    tag = "_r54" if (n in R54[0] and kid in R54[1] and rv in R54[2] and pid in R54[3]) else ""
                    nid = {"__proto__": "proto"}.get(n, n)
                    yield {"id": f"al621_host__{nid}__{kid}__{rv}__{pid}{tag}", "_setup": setup, "expr": expr}


# ---------------------------------------------------------------- family `hoststore`

STORE_KINDS = [
    ("none", ""),
    ("value", "    {n} = 7\n"),
    ("propset", "    @property\n    def {n}(self):\n        return self._v\n"
                "    @{n}.setter\n    def {n}(self, v):\n        self._v = v * 10\n"),
    ("propro", "    @property\n    def {n}(self):\n        return 1\n"),
]
STORE_PATHS = [
    ("dot", "o = P()\no.{n} = 2\n"),
    ("setattr", "o = P()\nsetattr(o, '{n}', 2)\n"),
    ("aug", "o = P()\no.{n} = 2\no.{n} += 3\n"),
    ("augmiss", "o = P()\no.{n} += 3\n"),
    ("init", "class I(P):\n    def __init__(self):\n        self.{n} = 2\no = I()\n"),
    ("excinit", "class X(Exception):\n{body}    def __init__(self):\n        self.{n} = 2\no = X()\n"),
]


def hoststore_rows():
    for n in HOST_NAMES:
        if n == "constructor":
            continue  # (a `def constructor` is a compile-time refusal; the shadow family covers its stores)
        for kid, body in STORE_KINDS:
            for pid, store in STORE_PATHS:
                b = body.format(n=n)
                setup = HELPERS + "class P:\n" + (b or "    pass\n") + (
                    "def _store():\n"
                    "    global o\n"
                    + "".join("    " + line + "\n" for line in store.format(n=n, body=b or "    pass\n").splitlines())
                    + "    return o\n"
                    "_err = _probe(_store)\n"
                )
                expr = (f"[_err if not _err.startswith('obj:') else 'ok', _probe(lambda: o.{n}), "
                        "_probe(lambda: [type(o).__name__, [c.__name__ for c in type(o).__mro__]])]")
                nid = {"__proto__": "proto"}.get(n, n)
                yield {"id": f"al621_hoststore__{nid}__{kid}__{pid}", "_setup": setup, "expr": expr}
    # a receiver that takes no attribute
    # (and a READ of `__proto__` through every receiver kind: a host value's chain link is no attribute)
    for rid, recv in (("none", "None"), ("int", "(5)"), ("str", "'s'"), ("type", "int"), ("tuple", "(1,)"),
                      ("list", "[1]"), ("dict", "{'a': 1}"), ("func", "_fn"), ("exc", "ValueError('v')"),
                      ("cls", "Plain"), ("type3cls", "type('T', (), {})"), ("float", "(0.5)")):
        for pid, store in (("dot", "{r}.__proto__ = 1"), ("setattr", "setattr({r}, '__proto__', 1)"),
                           ("aug", "{r}.__proto__ += 1"), ("read", "return {r}.__proto__"),
                           ("getattr", "return getattr({r}, '__proto__')"), ("hasattr", "return hasattr({r}, '__proto__')")):
            if rid in ("list", "dict", "func", "exc", "cls", "type3cls", "float") and pid in ("dot", "setattr", "aug"):
                continue
            setup = HELPERS + "def _fn():\n    pass\ndef _store():\n    " + store.format(r=recv) + "\n"
            yield {"id": f"al621_hoststore__badrecv__{rid}__{pid}", "_setup": setup, "expr": "_probe(_store)"}


# ---------------------------------------------------------------- family `fastpath`

FAST_RECEIVERS = [
    ("inst", "", "P()"), ("sub", "", "Q()"), ("type3", "", "T3()"),
    ("dictsub", "dict", "P()"), ("listsub", "list", "P()"), ("intsub", "int", "P(4)"), ("strsub", "str", "P('s')"),
    ("excsub", "Exception", "P()"), ("exctype3", "Exception", "T3()"),
]
# (what the type holds under the name, class-body text, the name used)
FAST_ENTRIES = [
    ("nothing", "", "w"),
    ("method", "    def w(self):\n        return 'm'\n", "w"),
    ("classvalue", "    w = 'cv'\n", "w"),
    ("propset", "    @property\n    def w(self):\n        return self._w\n"
                "    @w.setter\n    def w(self, v):\n        self._w = v * 10\n", "w"),
    ("basemeth", "", "count"),
]
# the same entries under a class-private name (the body is inside class `P`, so `__v` is `_P__v`)
FAST_PRIVATE_ENTRIES = [
    ("nothing", ""),
    ("method", "    def __v(self):\n        return 'm'\n"),
    ("classvalue", "    __v = 'cv'\n"),
    ("propset", "    @property\n    def __v(self):\n        return self._w\n"
                "    @__v.setter\n    def __v(self, v):\n        self._w = v * 10\n"),
]
# instance attribute names that a builtin base defines as a method (or the host has as a member)
FAST_SHADOW_NAMES = ["append", "get", "upper", "count", "keys", "real", "with_traceback", "length"]
FAST_PATHS = [
    ("dot", "o.{n}"),
    ("getattr", "getattr(o, '{n}')"),
    ("self", "o.rd()"),
    ("second", "o2.{n}"),
]


def fastpath_rows():
    for rid, base, make in FAST_RECEIVERS:
        for eid, body, n in FAST_ENTRIES:
            if eid == "basemeth" and base not in ("list", "str"):
                continue
            for pid, path in FAST_PATHS:
                setup = HELPERS + (
                    f"class P({base}):\n" + body +
                    "    def rd(self):\n"
                    f"        return self.{n}\n"
                    "class Q(P):\n"
                    "    pass\n"
                    "T3 = type('T3', (P,), {})\n"
                    "def _mk():\n"
                    f"    o = {make}\n"
                    f"    o.{n} = 7\n"
                    "    return o\n"
                    "o = _mk()\n"
                    "o2 = _mk()\n"
                )
                expr = (f"[_probe(lambda: {path.format(n=n)}), _probe(lambda: {path.format(n=n)}),"
                        f" _probe(lambda: type(o).__name__)]")
                yield {"id": f"al621_fastpath__{rid}__{eid}__{pid}", "_setup": setup, "expr": expr}
    # a class-private name (`self.__v`, mangled `_P__v`) set and read inside the class: the private read's own
    # cached fast path, twice (the first read builds the shape record, the second is answered from it)
    for rid, base, make in FAST_RECEIVERS:
        for eid, body in FAST_PRIVATE_ENTRIES:
            setup = HELPERS + (
                f"class P({base}):\n" + body +
                "    def put(self):\n"
                "        self.__v = 7\n"
                "    def rd(self):\n"
                "        return self.__v\n"
                "class Q(P):\n"
                "    pass\n"
                "T3 = type('T3', (P,), {})\n"
                f"o = {make}\n"
                "o.put()\n"
            )
            expr = ("[_probe(lambda: o.rd()), _probe(lambda: o.rd()), _probe(lambda: o._P__v),"
                    " _probe(lambda: type(o).__name__)]")
            yield {"id": f"al621_fastpath__{rid}__priv{eid}__self", "_setup": setup, "expr": expr}
    # an instance attribute named like a builtin type's method (or a host member) on every receiver: the
    # instance dict wins over a non-data descriptor (`_PyObject_GenericGetAttrWithDict`)
    for rid, base, make in FAST_RECEIVERS:
        for n in FAST_SHADOW_NAMES:
            setup = HELPERS + (
                f"class P({base}):\n"
                "    def rd(self):\n"
                f"        return self.{n}\n"
                "class Q(P):\n"
                "    pass\n"
                "T3 = type('T3', (P,), {})\n"
                f"o = {make}\n"
                "try:\n"
                f"    o.{n} = 7\n"
                "    st = 'set'\n"
                "except BaseException as e:\n"
                "    st = type(e).__name__\n"
            )
            expr = (f"[st, _probe(lambda: o.{n}), _probe(lambda: getattr(o, {n!r})), _probe(lambda: o.rd()),"
                    f" _probe(lambda: hasattr(o, {n!r}))]")
            yield {"id": f"al621_fastpath__{rid}__shadow_{n}", "_setup": setup, "expr": expr}
    # a dict subclass's key named like an attribute is no attribute; its method stays the method
    for key in ("get", "w", "__proto__", "keys"):
        setup = HELPERS + "class D(dict):\n    pass\nd = D()\nd[" + repr(key) + "] = 5\n"
        yield {"id": f"al621_fastpath__dictkey__{key.strip('_') or key}",
               "_setup": setup, "expr": f"[_probe(lambda: d.{key}), _probe(lambda: getattr(d, {key!r}))]"}


# ---------------------------------------------------------------- family `late`

LATE_NAMES = ["ctl", "__proto__", "toString"]
# (scenario, where the class change happens, the change); the instance holds `o.{n} = 7` before the first read
LATE_CHANGES = [
    ("prop_store", "P.{n} = property(lambda self: 'p2')"),
    ("prop_base", "B.{n} = property(lambda self: 'p2')"),
    ("prop_func", "_install(P, '{n}')"),
    ("prop_setattr", "setattr(P, '{n}', property(lambda self: 'p2'))"),
    ("value_store", "P.{n} = 5"),
    ("method_store", "P.{n} = lambda self: 'm2'"),
    ("prop_then_del", "P.{n} = property(lambda self: 'p2'); del P.{n}"),
    ("prop_then_value", "P.{n} = property(lambda self: 'p2'); P.{n} = 5"),
    ("other_class_prop", "Z.{n} = property(lambda self: 'p2')"),
]
LATE_PATHS = [("dot", "o.{n}"), ("getattr", "getattr(o, '{n}')"), ("self", "o.rd()")]
LATE_RECEIVERS = ["inst", "sub"]
LATE_DUNDER_VALUES = [("func", "_f"), ("lambda", "lambda self: 2"), ("method", "M.m"), ("none", "None")]


def late_rows():
    for n in LATE_NAMES:
        for cid, change in LATE_CHANGES:
            for rv in LATE_RECEIVERS:
                for pid, path in LATE_PATHS:
                    read = path.format(n=n)
                    setup = HELPERS + (
                        "def _use(v):\n"
                        "    return ['call', v()] if callable(v) and not isinstance(v, type) else v\n"
                        "def _install(c, name):\n"
                        "    setattr_ok = property(lambda self: 'p2')\n"
                        f"    c.{n} = setattr_ok\n"
                        "class B:\n"
                        "    def rd(self):\n"
                        f"        return self.{n}\n"
                        "class P(B):\n"
                        "    pass\n"
                        "class Z:\n"
                        "    pass\n"
                        + ("o = P()\n" if rv == "inst" else "class Q(P):\n    pass\no = Q()\n") +
                        f"o.{n} = 7\n"
                        f"first = _probe(lambda: _use({read}))\n"
                        + change.format(n=n).replace("; ", "\n") + "\n"
                    )
                    # (read twice after the change: the first read rebuilds the stale record, the second is
                    # answered from the rebuilt one)
                    expr = f"[first, _probe(lambda: _use({read})), _probe(lambda: _use({read}))]"
                    nid = {"__proto__": "proto"}.get(n, n)
                    yield {"id": f"al621_late__{nid}__{cid}__{rv}__{pid}",
                           "_setup": setup, "expr": expr}
    # a subclass instance whose own prototype has no record yet, read after its BASE's record was (re)built: the
    # subclass's type entry (a property stored on the subclass) decides, never the base's record
    for n in LATE_NAMES:
        for pid, path in LATE_PATHS:
            read = path.format(n=n).replace("getattr(o,", "getattr(q,").replace("o.", "q.")
            setup = HELPERS + (
                "def _use(v):\n"
                "    return ['call', v()] if callable(v) and not isinstance(v, type) else v\n"
                "class B:\n"
                "    def rd(self):\n"
                f"        return self.{n}\n"
                "class P(B):\n"
                "    pass\n"
                "class Q(P):\n"
                "    pass\n"
                "q = Q()\n"
                f"q.{n} = 7\n"
                f"Q.{n} = property(lambda self: 'q2')\n"
                "p = P()\n"
                f"p.{n} = 1\n"
                f"first = [_probe(lambda: _use(p.{n})), _probe(lambda: _use(p.{n}))]\n"
            )
            expr = f"[first, _probe(lambda: _use({read})), _probe(lambda: _use({read}))]"
            nid = {"__proto__": "proto"}.get(n, n)
            yield {"id": f"al621_late__{nid}__sub_after_base__{pid}", "_setup": setup, "expr": expr}
    # a protocol dunder stored on a class after instances (and a subclass) exist: `type_setattro` ->
    # `PyType_Modified` / `update_slot` (`Objects/typeobject.c`), so every implicit lookup (`len()`) sees it, on the
    # class, its subclass and a builtin-subclass class; the value a plain function, a lambda, or another class's
    # method; stored by `.` or `setattr`; and where the class body already defined it (a subclass's flattened copy)
    for base in ("", "list"):
        for body in ("none", "defined", "subdef"):
            for vid, val in LATE_DUNDER_VALUES:
                for how in ("dot", "setattr"):
                    store = f"P.__len__ = {val}" if how == "dot" else f"setattr(P, '__len__', {val})"
                    setup = HELPERS + (
                        "def _f(self):\n"
                        "    return 3\n"
                        "class M:\n"
                        "    def m(self):\n"
                        "        return 4\n"
                        f"class P({base}):\n"
                        + ("    def __len__(self):\n        return 1\n" if body != "none" else "    pass\n") +
                        "class Q(P):\n"
                        + ("    def __len__(self):\n        return 8\n" if body == "subdef" else "    pass\n") +
                        "o = P()\n"
                        "q = Q()\n"
                        "first = [_probe(lambda: len(o)), _probe(lambda: len(q))]\n"
                        f"{store}\n"
                        "o.g = lambda: 5\n"
                        "setattr(o, 'h', lambda: 6)\n"
                    )
                    expr = ("[first, _probe(lambda: len(o)), _probe(lambda: len(q)), _probe(lambda: len(P())),"
                            " _probe(lambda: P.__len__(o)), _probe(lambda: o.g()), _probe(lambda: o.h())]")
                    yield {"id": f"al621_late__dunder__{base or 'obj'}__{body}__{vid}__{how}",
                           "_setup": setup, "expr": expr}
                    if how == "dot" and vid == "func" and body == "none":
                        # the identity of the class-object view through a subclass (its own observable)
                        yield {"id": f"al621_late__dunder__{base or 'obj'}__identity",
                               "_setup": setup, "expr": "_probe(lambda: Q.__len__ is P.__len__)"}


FAMILIES = [("getter", getter_rows), ("nfkc", nfkc_rows), ("shadow", shadow_rows), ("lookup", lookup_rows),
            ("host", host_rows), ("hoststore", hoststore_rows), ("fastpath", fastpath_rows),
            ("late", late_rows)]


def main():
    here = pathlib.Path(__file__).parent
    pins = json.loads((here / "generators" / "attr_lookup_621.pins.json").read_text(encoding="utf-8"))
    reasons = pins["reasons"]
    out, counts = [], {}
    for fam, gen in FAMILIES:
        for row in gen():
            ns = {}
            exec(row["_setup"], ns)  # a CPython error here is a generator bug
            eval(row["expr"], ns)
            r = pins["rows"].get(row["id"])
            if r is not None:
                row["_xfail"] = reasons[r]
            out.append(row)
            counts[fam] = counts.get(fam, 0) + 1
    ids = [r["id"] for r in out]
    assert len(set(ids)) == len(ids)
    stale = set(pins["rows"]) - set(ids)
    assert not stale, f"pins name rows the generator does not make: {sorted(stale)[:5]}"
    dest = here / "corpus.d" / "attr_lookup_621.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    xfails = [r["id"] for r in out if "_xfail" in r]
    manifest_path = dest.with_name("MANIFEST.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["corpora"][dest.name] = {"rows": len(out), "skips": [], "xfails": xfails}
    manifest_path.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                             newline="\n")
    print(f"{len(out)} rows ({', '.join(f'{k} {v}' for k, v in counts.items())}), {len(xfails)} xfail "
          f"-> {dest} (python {sys.version.split()[0]})")


if __name__ == "__main__":
    main()
