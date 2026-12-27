"""jsc1: the REACH axes of the generated sweep -- one family per decision structure of the runtime that the
attribute / call / exception / bytes roots (R1..R4) change, each the cross product of that structure's own inputs
(the argument kinds a function tests, the byte classes a decoder branches on, the shapes a dispatcher tells apart),
observed as `Type: message` or a `repr` through `_k`, CPython 3.14.7 the oracle.

A module of `gen_jsc1_sweep` (its `gen_r1` calls `gen(row, corpus)`); it has no command line and no row list of its
own: every row is produced by an axis below.
"""
import itertools


def _cells(exprs):
    return "res = [" + ", ".join(f"_k(lambda: {e})" for e in exprs) + "]\n"


# ---- the bytes decoder: codec name x error handler x byte pattern ------------------------------------------------
DEC_CODECS = {"utf8": "utf-8", "utf8u": "UTF_8", "u8": "u8", "sig": "utf-8-sig", "sigu": "UTF_8_SIG", "ascii": "ascii", "a646": "646",
              "latin1": "latin-1", "l1": "L1", "bogus": "no-such-codec"}
DEC_ERRORS = {"strict": "strict", "ignore": "ignore", "replace": "replace", "spass": "surrogatepass", "bogus": "no-such-handler"}
# every class of byte the decoder branches on: ASCII, each lead-byte range, continuation counts short / wrong /
# right, the BOM (whole, each truncation, not leading), an encoded surrogate (whole, truncated, bad tail), overlong
# and out-of-range sequences, a lone continuation byte
DEC_INPUTS = [
    "b''", "b'abc'", "b'\\xef\\xbb\\xbfabc'", "b'\\xef\\xbb\\xbf'", "b'\\xef\\xbb'", "b'\\xef'", "b'\\xef\\xbbx'", "b'\\xefxy'",
    "b'x\\xef\\xbb\\xbfy'", "b'\\xef\\xbb\\xbf\\xef\\xbb\\xbf'", "b'ab\\xef\\xbb\\xbe'", "b'\\xee\\xbb\\xbfa'", "b'\\xef\\xba\\xbfa'",
    "b'\\xc3\\xa9'", "b'\\xc3'", "b'\\xc3x'", "b'a\\xc3'", "b'\\xe2\\x82\\xac'", "b'\\xe2\\x82'", "b'\\xe2'", "b'\\xe2\\x82x'", "b'\\xe2x\\x82'",
    "b'\\xf0\\x9f\\x98\\x80'", "b'\\xf0\\x9f\\x98'", "b'\\xf0\\x9f'", "b'\\xf0'", "b'\\xf0\\x9f\\x98x'", "b'\\xf0\\x9fx\\x80'", "b'\\xf0x\\x98\\x80'",
    "b'\\xed\\xa0\\x80'", "b'\\xed\\xbf\\xbf'", "b'\\xed\\xa0'", "b'\\xed'", "b'\\xed\\xa0x'", "b'\\xed\\x9f\\xbf'", "b'\\xed\\xc0\\x80'", "b'a\\xed\\xb0\\x80b'",
    "b'\\xed\\xa0\\x80\\xed\\xb0\\x80'", "b'\\xc0\\x80'", "b'\\xc1\\xbf'", "b'\\xe0\\x80\\x80'", "b'\\xf4\\x90\\x80\\x80'", "b'\\xf5\\x80\\x80\\x80'",
    "b'\\xe0\\xa0\\x80'", "b'\\xe0\\x9f\\xbf'", "b'\\xf0\\x90\\x80\\x80'", "b'\\xf0\\x8f\\xbf\\xbf'", "b'\\xf4\\x8f\\xbf\\xbf'", "b'\\xf0\\x80'", "b'\\xe0\\x80'",
    "b'\\xf4\\x90'", "b'\\xf1\\x80\\x80'", "b'\\xf1\\x80\\x80\\x80'", "b'\\xdf\\xbf'", "b'\\xc2\\x80'", "b'\\xc2\\x7f'", "b'\\xef\\xbf\\xbd'", "b'\\xee\\x80\\x80'",
    "b'\\x80'", "b'\\xbf'", "b'\\xff'", "b'\\xfe\\xff'", "b'a\\x80b\\xffc'", "b'\\x00'", "b'\\x7f\\x80'",
]


def gen_decode(row, c):
    for cn, enc in DEC_CODECS.items():
        for en, err in DEC_ERRORS.items():
            cells = [f"ascii({b}.decode({enc!r}, {err!r}))" for b in DEC_INPUTS]
            row(c, f"r1_reach_decode_{cn}_{en}", _cells(cells), "res")
    # the argument forms of the two entry points (the method and `str(b, enc, err)`), and the receiver kinds
    forms = ["b.decode()", "b.decode('utf-8')", "b.decode(encoding='ascii')", "b.decode(errors='replace')", "b.decode('ascii', errors='ignore')",
             "b.decode(None)", "b.decode('utf-8', None)", "b.decode(1)", "b.decode('utf-8', 2)", "b.decode(b'utf-8')", "b.decode('a', 'b', 'c')",
             "str(b, 'utf-8')", "str(b, 'ascii', 'replace')", "str(b, encoding='latin-1')", "str(b, errors='ignore')", "str(b, 'utf-8-sig')",
             "str(b, 1)", "str(b, 'utf-8', 1)", "str(b, None)", "str(b, 'utf-8', 'surrogatepass')", "str(b, 'nope')", "str(b, 'utf-8', 'nope')"]
    for rn, R in (("bytes", "b'\\xef\\xbb\\xbfa\\xed\\xa0\\x80\\xff'"), ("ba", "bytearray(b'\\xef\\xbb\\xbfa\\xed\\xa0\\x80\\xff')"), ("empty", "b''"),
                  ("eba", "bytearray()"), ("sub", "BS(b'\\xc3\\xa9\\xff')"), ("clean", "b'ok'")):
        row(c, f"r1_reach_decode_forms_{rn}", "class BS(bytes):\n    pass\n" + f"b = {R}\n" + _cells([f"ascii({f})" for f in forms]), "res")


# ---- the three-argument type(): argument kind x position, and what the class it builds answers --------------------
TN_SETUP = (
    "class U:\n    a = 'ua'\n    def m(self):\n        return 'um'\n"
    "class V:\n    def w(self):\n        return 'vw'\n"
    "class E(ValueError):\n    pass\n"
    "def fm(self, x=1):\n    return ('fm', x)\n"
    "class Call:\n    def __call__(self, *a):\n        return ('called', len(a))\n"
    "def tn(n, b, d):\n"
    "    T = type(n, b, d)\n"
    "    o = T()\n"
    "    return [_k(lambda: T.__name__), _k(lambda: [k.__name__ for k in T.__mro__]), _k(lambda: [k.__name__ for k in T.__bases__]),\n"
    "            _k(lambda: T.a), _k(lambda: o.a), _k(lambda: o.m()), _k(lambda: o.fm()), _k(lambda: o.fm(5)), _k(lambda: T.K.__name__),\n"
    "            _k(lambda: isinstance(o, U)), _k(lambda: type(o) is T), _k(lambda: T.__module__), _k(lambda: o.n), _k(lambda: o.c(1, 2)),\n"
    "            _k(lambda: o.lam()), _k(lambda: T.__qualname__), _k(lambda: issubclass(T, U)), _k(lambda: T.fm(o, 2)), _k(lambda: o.w())]\n")
TN_NAMES = {"str": "'X'", "int": "1", "none": "None", "bytes": "b'X'", "empty": "''", "ssub": "SS('Y')"}
TN_BASES = {"none": "()", "obj": "(object,)", "u": "(U,)", "uv": "(U, V)", "vu": "(V, U)", "list": "[U]", "nonev": "None", "int1": "(1,)", "str1": "('U',)",
            "bint": "(int,)", "blist": "(list,)", "ubint": "(U, int)", "exc": "(ValueError,)", "e": "(E,)", "exc2": "(ValueError, KeyError)", "ue": "(U, E)",
            "dup": "(U, U)", "uobj": "(U, object)", "obju": "(object, U)", "inst": "(U(),)", "fn": "(fm,)", "typ": "(type,)"}
TN_DICTS = {"empty": "{}", "attr": "{'a': 'da', 'n': 3}", "fn": "{'fm': fm}", "lam": "{'lam': lambda self: 'L'}", "cls": "{'K': U}", "call": "{'c': Call()}",
            "mixed": "{'a': 1, 'fm': fm, 'K': V, 'n': None}", "list": "[]", "none": "None", "pairs": "[('a', 1)]", "dictfn": "dict(a='ka', fm=fm)",
            "intkey": "{1: 'x', 'a': 'ia'}", "dsub": "DS({'a': 'sa'})", "str": "'abc'", "module": "{'__module__': 'mod', 'a': 'ma'}",
            "slots": "{'__slots__': ()}", "init": "{'__init__': lambda self: setattr(self, 'n', 7)}", "proto": "{'__proto__': 5, 'a': 'pa'}"}


def gen_typenew(row, c):
    setup = TN_SETUP + "class SS(str):\n    pass\nclass DS(dict):\n    pass\n"
    for bn, B in TN_BASES.items():
        row(c, f"r1_reach_typenew_bases_{bn}", setup + _cells([f"tn({N}, {B}, {D})" for N, D in
                                                               itertools.product(("'X'",), TN_DICTS.values())]), "res")
    for nn, N in TN_NAMES.items():
        row(c, f"r1_reach_typenew_name_{nn}", setup + _cells([f"tn({N}, {B}, {D})" for B, D in
                                                              itertools.product(("()", "(U,)", "None", "(1,)"), ("{}", "{'a': 1}", "None"))]), "res")
    row(c, "r1_reach_typenew_arity", setup + _cells(["type()", "type('X', ())", "type('X', (), {}, 1)", "type(1).__name__", "type('X', (), {}, k=1)",
                                                     "type(name='X', bases=(), dict={})", "type('X', (), {}).__name__", "type('X', (U,), {})().m()",
                                                     "type.__new__(type, 'X', (), {}).__name__", "type(type('X', (), {})).__name__"]), "res")


# ---- a call through a class attribute: what the attribute is x how the call is spelled ----------------------------
CC_SETUP = (
    "class Call:\n    def __init__(self, k):\n        self.k = k\n    def __call__(self, *a):\n        return ('called', self.k, a)\n"
    "class Plain:\n    pass\n"
    "def free(*a):\n    return ('free', a)\n"
    "class C:\n"
    "    class Inner:\n        def __init__(self, *a):\n            self.a = a\n"
    "    class InnerE(ValueError):\n        pass\n"
    "    n = 5\n    none = None\n    s = 'str'\n    lst = [1]\n    ci = Call(8)\n    pl = Plain()\n    fn = free\n    lam = lambda *a: ('lam', len(a))\n"
    "    typ = int\n    exc = KeyError\n    bi = len\n"
    "    def m(self, *a):\n        return ('m', a)\n"
    "    @staticmethod\n    def sm(*a):\n        return ('sm', a)\n"
    "    @classmethod\n    def cm(cls, *a):\n        return ('cm', cls.__name__, a)\n"
    "    @property\n    def pr(self):\n        return 'prop'\n"
    "class D(C):\n    pass\n"
    "c = C()\nd = D()\n"
    "def show(v):\n    return (type(v).__name__, getattr(v, 'a', None), getattr(v, 'args', None)) if not isinstance(v, (tuple, int, str, list, type(None))) else v\n")
CC_ATTRS = ("Inner", "InnerE", "n", "none", "s", "lst", "ci", "pl", "fn", "lam", "typ", "exc", "bi", "m", "sm", "cm", "pr", "nope")
CC_ARGS = {"a0": "", "a1": "13", "a2": "c, 13", "star": "*[1, 2]", "kw": "k=1", "self": "c", "lst": "[3]"}


def gen_classcall(row, c):
    for recv in ("C", "D", "c", "d", "type(c)", "c.__class__"):
        rn = recv.replace("(", "_").replace(")", "").replace(".", "_")
        for an, A in CC_ARGS.items():
            row(c, f"r1_reach_classcall_{rn}_{an}", CC_SETUP + _cells([f"show({recv}.{a}({A}))" for a in CC_ATTRS]), "res")
    # the same attributes read as values and called later, and through getattr
    row(c, "r1_reach_classcall_builtinsub", "class LS(list):\n    n = 5\nclass E(ValueError):\n    n = 5\nclass DS(dict):\n    pass\nls = LS([1])\ne = E('x')\nds = DS()\n" + _cells(
        ["LS.append(ls, 1)", "ls", "LS.nope(ls)", "LS.n(1)", "LS.pop(ls)", "LS.__len__(ls)", "E.with_traceback(e, None) is e", "E.nope(e)", "E.n()", "E.__str__(e)", "E.args",
         "DS.get(ds, 1, 'd')", "DS.keys(ds)", "DS.nope(ds)", "DS.fromkeys([1])", "LS.copy(ls)", "LS.__add__(ls, [2])", "E.add_note(e, 'n')", "DS.__setitem__(ds, 1, 2)", "ds"]), "res")
    row(c, "r1_reach_classcall_stored", CC_SETUP + _cells([f"show((lambda f: f(13))(C.{a}))" for a in CC_ATTRS]
                                                          + [f"show(getattr(D, '{a}')(13))" for a in CC_ATTRS]), "res")


# ---- the bases of a class statement: every pair of base kinds (the layout / MRO decisions of type_new) ------------
CB_SETUP = ("from collections import deque, namedtuple\nNT = namedtuple('NT', 'a b')\nclass U:\n    pass\nclass V:\n    pass\n"
            "class E(ValueError):\n    pass\nclass L(list):\n    pass\nclass UV(U, V):\n    pass\n")
CB_BASES = ["5", "None", "'s'", "U()", "len", "list[int]", "dict[str, int]", "list", "dict", "int", "str", "tuple", "set", "frozenset", "bytes", "bytearray", "float", "complex", "bool", "object", "type",
            "range", "U", "V", "E", "L", "UV", "ValueError", "KeyError", "TypeError", "Exception", "BaseException", "OSError", "StopIteration",
            "deque", "NT", "slice"]


def _cb_def(i, bases):
    return (f"def mk{i}():\n    class X({bases}):\n        pass\n"
            "    return ([k.__name__ for k in X.__mro__], [k.__name__ for k in X.__bases__], X.__base__.__name__)\n")


def gen_classbases(row, c):
    for a in CB_BASES:
        combos = [a] + [f"{a}, {b}" for b in CB_BASES]
        setup = CB_SETUP + "".join(_cb_def(i, cb) for i, cb in enumerate(combos))
        row(c, "r1_reach_bases_" + "".join(ch if ch.isalnum() else "_" for ch in a), setup + _cells([f"mk{i}()" for i in range(len(combos))]), "res")
    triples = [f"{a}, {b}, {d}" for a, b, d in itertools.product(("U", "E", "list", "KeyError"), ("V", "ValueError", "dict", "L"), ("UV", "OSError", "object", "int"))]
    row(c, "r1_reach_bases_triples", CB_SETUP + "".join(_cb_def(i, cb) for i, cb in enumerate(triples)) + _cells([f"mk{i}()" for i in range(len(triples))]), "res")


# ---- a dict holding a callable: how the dict is produced x where the callable sits x what it is -------------------
# (a dict's attribute namespace is `dict`'s, whatever its keys hold: `d.foo` is an AttributeError, `d.get` the method)
DB_SETUP = (
    "import copy\n"
    "class U:\n    def m(self):\n        return 'um'\n"
    "class Call:\n    def __call__(self, *a):\n        return 'called'\n"
    "def fdef(*a):\n    return 'fdef'\n"
    "nc = 1\n"
    "def probe(d, v):\n"
    "    return [_k(lambda: d.foo), _k(lambda: d.get('foo') is v), _k(lambda: callable(d.get)), _k(lambda: d.get('zz', 5)),\n"
    "            _k(lambda: hasattr(d, 'foo')), _k(lambda: hasattr(d, 'zed')), _k(lambda: 'foo' in dir(d)), _k(lambda: 'get' in dir(d)),\n"
    "            _k(lambda: type(d).__name__), _k(lambda: len(d)), _k(lambda: list(d)), _k(lambda: sorted(d.keys())), _k(lambda: d.foo()),\n"
    "            _k(lambda: d['get'] is v), _k(lambda: d['foo'] is v), _k(lambda: list(copy.deepcopy(d))), _k(lambda: hasattr(copy.deepcopy(d), 'foo')),\n"
    "            _k(lambda: list(copy.copy(d))), _k(lambda: hasattr(dict(d), 'foo')), _k(lambda: d == dict(d)), _k(lambda: d.items() is not None),\n"
    "            _k(lambda: getattr(d, 'foo', 'dflt')), _k(lambda: d.copy() == d), _k(lambda: len(copy.deepcopy(d)))]\n")
DB_KEYS = ["get", "foo", "items", "zed", "1", "copy"]
DB_KINDS = {"def": "fdef", "lam": "(lambda *a: 'L')", "cls": "U", "bi": "len", "bound": "U().m", "inst": "Call()", "none": "None", "typ": "int"}
# producers of a dict that holds `V` under 'foo' (and 'get'), other than a literal of string keys
DB_PRODUCERS = {
    "ctor_kw": "dict(get=V, foo=V, zed=nc)", "ctor_pairs": "dict([('get', V), ('foo', V)])", "ctor_zip": "dict(zip(['get', 'foo'], [V, V]))",
    "fromkeys": "dict.fromkeys(['get', 'foo'], V)", "comp": "{k: V for k in ('get', 'foo')}", "spread": "{**{'zed': nc}, 'get': V, 'foo': V}",
    "spread_only": "{**{'get': V, 'foo': V}}", "computed": "{KEYG: V, KEYF: V}", "merge": "{'zed': nc} | {'get': V, 'foo': V}",
    "copy": "{'get': V, 'foo': V}.copy()", "deepcopy": "copy.deepcopy({'get': V, 'foo': V})", "kwargs": "kw(get=V, foo=V)", "kwargs0": "kw()",
    "kwsplat": "kw(**{'get': V, 'foo': V})", "intkey": "{1: V, 'foo': V, 'get': V}", "empty": "{}", "nested": "{'get': {'foo': V}, 'foo': V}",
    "proto": "{'__proto__': V, 'foo': V, 'get': V}", "indexfirst": "{'zed': nc, '1': V, 'foo': V, 'get': V}", "dsub": "DS({'get': V, 'foo': V})",
    "tuplekey": "{('a', 1): V, 'foo': V, 'get': V}", "nonekey": "{None: V, 'foo': V, 'get': V}",
}
DB_STORES = {"none": "pass", "setitem": "d['foo'] = V", "setitem_new": "d['bar'] = V; d['foo'] = V", "setitem_int": "d[1] = V; d['foo'] = V",
             "update": "d.update({'foo': V})", "update_kw": "d.update(foo=V)", "setdefault": "d.setdefault('foo', V)",
             "ior": "d |= {'foo': V}", "replace_nc": "d['foo'] = V; d['foo'] = nc; d['get'] = nc", "delete": "d['foo'] = V; del d['foo']; d['foo'] = V",
             "setattr": "setattr(d, 'foo', V)", "setitem_twice": "d['foo'] = V; d['foo'] = V; d['get'] = V"}
# every step guarded: a producer or a store that raises is an observation, never a crash of the program
DB_RUN = ("def run(mk, st):\n"
          "    try:\n        d = mk()\n    except BaseException as e:\n        return 'mk ' + type(e).__name__ + ': ' + str(e)\n"
          "    try:\n        st(d)\n        s = 'ok'\n    except BaseException as e:\n        s = type(e).__name__ + ': ' + str(e)\n"
          "    return [s] + probe(d, V)\n"
          + "".join(f"def st_{n}(d):\n" + "".join(f"    {x.strip()}\n" for x in body.split(";")) for n, body in DB_STORES.items()))


def gen_dictbrand(row, c):
    for n in range(1, len(DB_KEYS) + 1):
        for kn, V in DB_KINDS.items():
            cells = []
            for pos in [None] + list(range(n)):
                lit = "{" + ", ".join(f"'{DB_KEYS[i]}': {'V' if i == pos else 'nc'}" for i in range(n)) + "}"
                cells.append(f"probe({lit}, V)")
            cells.append("probe({" + ", ".join(f"'{DB_KEYS[i]}': V" for i in range(n)) + "}, V)")
            row(c, f"r1_reach_dictbrand_lit{n}_{kn}", DB_SETUP + f"V = {V}\n" + "res = [" + ", ".join(cells) + "]\n", "res")
    psetup = DB_SETUP + "class DS(dict):\n    pass\ndef kw(**k):\n    return k\nKEYG = 'get'\nKEYF = 'foo'\n" + DB_RUN
    for pn, P in DB_PRODUCERS.items():
        for kn, V in DB_KINDS.items():
            row(c, f"r1_reach_dictbrand_{pn}_{kn}", psetup + f"V = {V}\nres = [" + ", ".join(f"run(lambda: {P}, st_{sn})" for sn in DB_STORES) + "]\n", "res")


# ---- the iterator protocol of a class: which dunder x where it is defined x what `__iter__` returns ---------------
IT_RETURNS = {"self": "self", "gen": "(x for x in [1, 2])", "listiter": "iter([1, 2])", "list": "[1, 2]", "int": "5", "none": "None",
              "nextobj": "Nx()", "str": "'ab'", "selfnonext": "NoNext()", "tupleiter": "iter((1, 2))", "rangeiter": "iter(range(2))",
              "itersub": "ItSub()", "dictkeys": "{1: 2}.keys()", "zip": "zip([1], [2])"}
IT_BASES = {"plain": "", "list": "list", "exc": "ValueError", "user": "Base", "dict": "dict", "str": "str", "tuple": "tuple"}
IT_SETUP = (
    "class Nx:\n    def __init__(self):\n        self.n = 0\n"
    "    def __next__(self):\n        self.n += 1\n        if self.n > 2:\n            raise StopIteration\n        return self.n\n"
    "class NoNext:\n    pass\n"
    "class StopSub(StopIteration):\n    pass\n"
    "class ItSub:\n    def __init__(self):\n        self.n = 0\n    def __iter__(self):\n        return self\n"
    "    def __next__(self):\n        self.n += 1\n        if self.n > 2:\n            raise StopSub('done')\n        return self.n * 10\n"
    "class Base:\n    pass\n"
    "def nx(self):\n    self.n = getattr(self, 'n', 0) + 1\n    if self.n > 2:\n        raise StopIteration\n    return self.n\n"
    "def nx_sub(self):\n    self.n = getattr(self, 'n', 0) + 1\n    if self.n > 2:\n        raise StopSub\n    return self.n\n"
    "def nx_err(self):\n    raise KeyError('boom')\n"
    "def use(mk):\n"
    "    return [_k(lambda: list(mk())), _k(lambda: [x for x in mk()]), _k(lambda: next(iter(mk()))), _k(lambda: tuple(mk())),\n"
    "            _k(lambda: sorted(mk())), _k(lambda: 2 in mk()), _k(lambda: sum(mk())), _k(lambda: [*mk()]), _k(lambda: next(mk())),\n"
    "            _k(lambda: len(list(zip(mk(), mk())))), _k(lambda: list(enumerate(mk()))), _k(lambda: max(mk())), _k(lambda: dict.fromkeys(mk())),\n"
    "            _k(lambda: list(map(str, mk()))), _k(lambda: type(iter(mk())).__name__), _k(lambda: iter(mk()) is not None), _k(lambda: set(mk()))]\n")
IT_NEXTS = {"none": None, "stop": "nx", "stopsub": "nx_sub", "err": "nx_err", "int": "5"}


def gen_iterproto(row, c):
    for bn, B in IT_BASES.items():
        for nn, NX in IT_NEXTS.items():
            defs, cells = "", []
            for i, (rn, R) in enumerate(IT_RETURNS.items()):
                head = f"class C{i}({B}):\n" if B else f"class C{i}:\n"
                # (a) both dunders in the class body, (b) assigned on the class after its creation, (c) through setattr
                body = f"    def __iter__(self):\n        return {R}\n" + (f"    __next__ = {NX}\n" if NX else "")
                defs += head + body
                defs += (f"class D{i}({B}):\n    pass\n" if B else f"class D{i}:\n    pass\n")
                defs += f"def it{i}(self):\n    return {R}\n"
                defs += f"def late{i}():\n    D{i}.__iter__ = it{i}\n" + (f"    D{i}.__next__ = {NX}\n" if NX else "") + f"    return D{i}()\n"
                defs += (f"class S{i}({B}):\n    pass\n" if B else f"class S{i}:\n    pass\n")
                defs += f"def sa{i}():\n    setattr(S{i}, '__iter__', it{i})\n" + (f"    setattr(S{i}, '__next__', {NX})\n" if NX else "") + f"    return S{i}()\n"
                cells += [f"use(lambda: C{i}())", f"use(late{i})", f"use(sa{i})"]
            row(c, f"r1_reach_iterproto_{bn}_{nn}", IT_SETUP + defs + "res = [" + ", ".join(cells) + "]\n", "res")


# ---- type(): the value catalogue of every representation the runtime tells apart ----------------------------------
TY_SETUP = (
    "import collections, itertools, functools, asyncio\n"
    "from collections import namedtuple, deque, OrderedDict, Counter, defaultdict, ChainMap\n"
    "NT = namedtuple('NT', 'a b')\n"
    "class U:\n    pass\nclass IntSub(int):\n    pass\nclass StrSub(str):\n    pass\nclass ListSub(list):\n    pass\nclass DictSub(dict):\n    pass\n"
    "class SetSub(set):\n    pass\nclass TupSub(tuple):\n    pass\nclass FloatSub(float):\n    pass\nclass BytesSub(bytes):\n    pass\nclass BaSub(bytearray):\n    pass\n"
    "class FsSub(frozenset):\n    pass\nclass E(ValueError):\n    pass\nclass E2(E, KeyError):\n    pass\nclass NTSub(NT):\n    pass\nclass OdSub(OrderedDict):\n    pass\n"
    "def gen():\n    yield 1\n"
    "async def co():\n    return 1\n"
    "async def agen():\n    yield 1\n"
    "def closed(c):\n    c.close()\n    return c\n"
    "def caught(f):\n    try:\n        f()\n    except BaseException as e:\n        return e\n    return None\n"
    "def ty(mk):\n"
    "    return [_k(lambda: type(mk()).__name__), _k(lambda: type(mk()) is type(mk())), _k(lambda: [k.__name__ for k in type(mk()).__mro__]),\n"
    "            _k(lambda: type(type(mk())).__name__), _k(lambda: mk().__class__ is type(mk())), _k(lambda: isinstance(mk(), type(mk()))),\n"
    "            _k(lambda: type(mk()).__qualname__), _k(lambda: type(mk()).__module__), _k(lambda: issubclass(type(mk()), object)),\n"
    "            _k(lambda: type(mk()) == type(mk())), _k(lambda: type(mk()).__base__.__name__), _k(lambda: isinstance(mk(), object)),\n"
    "            _k(lambda: _n(mk())), _k(lambda: _n(str(mk()))), _k(lambda: sorted(n for n in dir(mk()) if not n.startswith('_'))[:5]),\n"
    "            _k(lambda: '__class__' in dir(mk())), _k(lambda: _n(str(type(mk())))), _k(lambda: mk().__mro__)]\n")
TY_VALUES = {
    "scalars": ["0", "2**70", "1.5", "2.0", "True", "None", "'s'", "b'b'", "1j", "...", "NotImplemented"],
    "containers": ["[1]", "(1,)", "{1}", "{1: 2}", "{'a': 1}", "frozenset({1})", "bytearray(b'a')", "range(3)", "slice(1)", "NT(1, 2)", "deque([1])",
                   "OrderedDict(a=1)", "Counter('ab')", "defaultdict(int)", "ChainMap({})", "memory_none()"],
    "subs": ["IntSub(1)", "StrSub('a')", "ListSub([1])", "DictSub({1: 2})", "SetSub({1})", "TupSub((1,))", "FloatSub(1.5)", "BytesSub(b'a')", "BaSub(b'a')",
             "FsSub({1})", "NTSub(1, 2)", "OdSub(a=1)", "U()", "E('x')", "E2('x')"],
    "iters": ["iter([1])", "iter((1,))", "iter('a')", "iter({1})", "iter({1: 2})", "iter(range(2))", "iter(b'a')", "iter(bytearray(b'a'))", "reversed([1])",
              "enumerate([1])", "zip([1], [2])", "map(str, [1])", "filter(None, [1])", "{1: 2}.keys()", "{1: 2}.values()", "{1: 2}.items()",
              "iter({1: 2}.items())", "iter(deque([1]))", "reversed(range(2))", "itertools.count()", "itertools.chain([1])", "iter(frozenset({1}))",
              "reversed({1: 2})", "iter(NT(1, 2))", "reversed((1, 2))", "iter(ListSub([1]))"],
    "callables": ["gen", "gen()", "len", "U", "int", "type", "(lambda: 0)", "U().__init__", "[].append", "{}.get", "'s'.upper", "functools.partial(len)",
                  "closed(co())", "co", "agen()", "agen", "str.upper", "dict.get", "NT._make", "object()", "object", "staticmethod(len)", "property()"],
    "raised": ["caught(lambda: [][1])", "caught(lambda: {}['k'])", "caught(lambda: 1 // 0)", "caught(lambda: int('x'))", "caught(lambda: None.x)",
               "caught(lambda: [] + 1)", "caught(lambda: undefined_name)", "caught(lambda: 'a'.nope())", "caught(lambda: (1).real())", "caught(lambda: len(5))",
               "caught(lambda: next(iter([])))", "caught(lambda: {}.popitem())", "caught(lambda: [].pop())", "caught(lambda: b'\\xff'.decode())",
               "caught(lambda: 'x'.encode('ascii').decode('nope'))", "caught(lambda: float('1e400') ** 9999999)", "caught(lambda: 2.0 ** 99999)",
               "caught(lambda: [1, 2].index(9))", "caught(lambda: U().nope)", "caught(lambda: iter(5))", "caught(lambda: {[1]: 2})", "caught(lambda: hash([]))",
               "caught(lambda: int(None))", "caught(lambda: (1, 2)[5])", "caught(lambda: 'abc'[9])", "caught(lambda: [1][2**70])", "caught(lambda: raise_(E('x')))",
               "caught(lambda: raise_(E2('x')))", "caught(lambda: raise_(TypeError('t')))", "caught(lambda: raise_(KeyboardInterrupt()))",
               "caught(lambda: raise_(StopAsyncIteration()))", "caught(lambda: raise_(OSError(2, 'x')))",
               "caught(lambda: f_rec())", "caught(lambda: 1 + 'a')", "caught(lambda: 'a' * 'b')", "caught(lambda: U() < U())", "caught(lambda: -'a')",
               "caught(lambda: U()())", "caught(lambda: [1].nope)", "caught(lambda: del_missing())", "caught(lambda: unbound())"],
}


def gen_typeof(row, c):
    setup = TY_SETUP + ("def memory_none():\n    return None\ndef raise_(e):\n    raise e\nasync def co_raise():\n    raise E('async')\n"
                        "def f_rec():\n    return f_rec()\ndef del_missing():\n    d = {}\n    del d['k']\n"
                        "def unbound():\n    if False:\n        zz = 1\n    return zz\n")
    for gn, vals in TY_VALUES.items():
        for i in range(0, len(vals), 6):
            row(c, f"r1_reach_typeof_{gn}_{i // 6}", setup + "res = [" + ", ".join(f"ty(lambda: {v})" for v in vals[i:i + 6]) + "]\n", "res")


# ---- unbound builtin methods: type x every name CPython lists on it x receiver kind -------------------------------
UB_TYPES = {"int": ("5", "True", "IntSub(7)", "2**70"), "float": ("1.5", "2.0", "FloatSub(0.5)", "float('nan')"), "complex": ("1j", "complex(2, 0)"),
            "bool": ("True",), "str": ("'aB'", "StrSub('x')", "''"), "bytes": ("b'aB'", "BytesSub(b'x')"), "bytearray": ("bytearray(b'aB')",),
            "list": ("[2, 1]", "ListSub([1])"), "tuple": ("(2, 1)",), "dict": ("{'a': 1}", "{1: 2}", "DictSub({1: 2})"), "set": ("{1, 2}",),
            "frozenset": ("frozenset({1})",), "deque": ("deque([1, 2])",), "object": ("U()", "5")}
UB_SETUP = ("from collections import deque\nclass U:\n    pass\nclass IntSub(int):\n    pass\nclass FloatSub(float):\n    pass\nclass StrSub(str):\n    pass\n"
            "class BytesSub(bytes):\n    pass\nclass ListSub(list):\n    pass\nclass DictSub(dict):\n    pass\n")
UB_WRONG = ("None", "U()", "5", "'s'", "[1]", "1.5", "b'b'")


def _ub_names(tn):
    import collections
    T = collections.deque if tn == "deque" else getattr(__import__("builtins"), tn)
    keep = ("__len__", "__add__", "__eq__", "__contains__", "__getitem__", "__repr__", "__str__", "__iter__", "__bool__", "__neg__", "__int__",
            "__float__", "__index__", "__mul__", "__lt__", "__init__", "__format__", "__sizeof_", "__reversed__", "__abs__", "__invert__", "__round__")
    return [n for n in dir(T) if not n.startswith("_") or n in keep]


def gen_unbound(row, c):
    for tn, recvs in UB_TYPES.items():
        names = _ub_names(tn)
        for i in range(0, len(names), 8):
            cells = []
            for n in names[i:i + 8]:
                for R in recvs:
                    cells += [f"_n({tn}.{n}({R}))", f"_n({tn}.{n}({R}, 1))", f"_n({tn}.{n}({R}, 'a', 2))"]
                cells += [f"_n({tn}.{n}())", f"{tn}.{n} == {tn}.{n}", f"{tn}.{n}.__name__", f"_n({tn}.{n})", f"_n(str({tn}.{n}))", f"{tn}.{n}.__qualname__"]
                cells += [f"_n({tn}.{n}({W}))" for W in UB_WRONG]
            row(c, f"r1_reach_unbound_{tn}_{i // 8}", UB_SETUP + _cells(cells), "res")
    row(c, "r1_reach_unbound_missing", UB_SETUP + _cells([f"{tn}.nope({recvs[0]})" for tn, recvs in UB_TYPES.items()]
                                                         + [f"getattr({tn}, 'nope', 'dflt')" for tn in UB_TYPES] + [f"hasattr({tn}, 'nope')" for tn in UB_TYPES]), "res")


# ---- a dynamic call: every builtin callable and a module's functions, through each path that is not a plain name ---
DC_ARGS = ("", "1", "'5'", "[3, 1]", "1, 2", "k=1", "*[2]", "None", "1.5", "'a', 'b', 'c'")


def _dc_builtins():
    import builtins
    skip = {"breakpoint", "input", "exit", "quit", "help", "open", "print", "exec", "eval", "compile", "globals", "locals", "vars", "id", "memoryview",
            "copyright", "credits", "license", "__import__", "__build_class__", "super", "classmethod", "staticmethod", "property", "aiter", "anext",
            "delattr", "setattr", "object", "type", "dir"}
    return [n for n in dir(builtins) if n[0].islower() and not n.startswith("_") and n not in skip and callable(getattr(builtins, n))]


def _dc_math():
    """CPython's `math` functions that the runtime's own `math` module exports (its export list is the compiler's
    table of supported names: any other name is a compile-time refusal)."""
    import math
    import pathlib
    import re
    src = (pathlib.Path(__file__).resolve().parents[2] / "runtime" / "src" / "stdlib" / "math.js").read_text(encoding="utf-8")
    exported = set(re.findall(r"^export (?:function|const|let) ([A-Za-z_]\w*)", src, re.M)) | set(
        n.strip().split(" as ")[-1] for blk in re.findall(r"^export \{([^}]*)\}", src, re.M) for n in blk.split(","))
    return [n for n in dir(math) if not n.startswith("_") and callable(getattr(math, n)) and n in exported]


def gen_dyncall(row, c):
    setup = "import math, functools, operator\nclass H:\n    pass\nh = H()\ndef call(f, *a, **k):\n    return f(*a, **k)\n"
    names = _dc_builtins()
    for i in range(0, len(names), 6):
        cells = []
        for n in names[i:i + 6]:
            cells += [f"_n((lambda f: f({A}))({n}))" for A in DC_ARGS]
            cells += [f"_n([{n}][0](1))", f"_n({{'f': {n}}}['f']('5'))", f"_n(call({n}, 1))", f"_n(call({n}))", f"_n(functools.partial({n})(1))",
                      f"_n(list(map({n}, [1, 2])))", f"callable({n})", f"{n}.__name__"]
        row(c, f"r1_reach_dyncall_builtin_{i // 6}", setup + _cells(cells), "res")
    names = _dc_math()
    for i in range(0, len(names), 8):
        cells = []
        for n in names[i:i + 8]:
            cells += [f"(lambda f: f({A}))(math.{n})" for A in ("", "1", "0.5", "1, 2", "'a'", "x=1", "4, 2, 1", "None")]
            cells += [f"[math.{n}][0](1)", f"call(math.{n}, 2)", f"functools.partial(math.{n}, 1)()", f"math.{n}.__name__", f"callable(math.{n})"]
        row(c, f"r1_reach_dyncall_math_{i // 8}", setup + _cells(cells), "res")
    # an attribute holding each kind of callable, called through the attribute (the guarded untyped call)
    kinds = {"int5": "5", "str": "'s'", "list": "[1]", "cls": "H", "def": "call", "lam": "(lambda *a: len(a))", "bi": "len", "typ": "int", "exc": "ValueError", "inst": "H()", "none": "None",
             "bound": "[].append", "partial": "functools.partial(len)", "math": "math.sqrt", "callable": "CallMe()", "owncall": "own()"}
    asetup = setup + ("class CallMe:\n    def __call__(self, *a):\n        return ('called', a)\n"
                      "def own():\n    o = H()\n    o.__call__ = lambda *a: 'own'\n    return o\n")
    # a list subclass whose methods are named like members of the list's host representation
    shield = ("class Sh(list):\n    def push(self, *a):\n        return ('push', a)\n    def map(self, *a):\n        return ('map', a)\n"
              "    def includes(self, *a):\n        return ('includes', a)\n    def forEach(self, *a):\n        return 'each'\n")
    for kn, V in kinds.items():
        row(c, f"r1_reach_dyncall_shielded_{kn}", asetup + shield + f"h.c = {V}\nxs = [{V}]\nsh = Sh([1, 2])\nh.push = {V}\n" + _cells(
            ["_n(h.c())", "_n(h.c([1]))", "_n(h.c(1, 2))", "_n(sh.push(3))", "_n(sh.map())", "_n(sh.includes(1))", "_n(h.push([1]))", "_n(xs[0]([1]))", "_n(sh)", "_n(len(sh))",
             "_n((lambda o: o.push(1))(sh))", "_n((lambda o: o.c([1]))(h))", "_n((lambda o: o.push([1]))(h))", "_n((lambda o: o.forEach(print))(sh))", "_n(h.c(k=1))",
             "_n((lambda o: o.map(str))(sh))", "_n(sh.append(5))", "_n(list(sh))", "_n((lambda o: o.includes(2))(sh))", "_n(Sh.push(sh, 9))"]), "res")
        row(c, f"r1_reach_dyncall_attr_{kn}", asetup + f"h.c = {V}\nxs = [{V}]\nd = {{'c': {V}}}\n" + _cells(
            ["_n(h.c())", "_n(h.c([1]))", "_n(h.c(1, 2))", "_n(xs[0]([1]))", "_n(d['c']([1]))", "_n((lambda f: f([1]))(h.c))", "_n(call(h.c, [1]))",
             "_n(getattr(h, 'c')([1]))", "_n(h.c(k=1))", "_n((lambda f: f(**{'a': 1}))(h.c))", "_n(call(h.c, k=1))", "_n((lambda f: f(1, **{}))(h.c))",
             "_n((lambda f: f(*[], **{'x': 2}))(xs[0]))", "_n(h.nope(k=1))", "_n(h.c.nope(k=1))", "_n(xs[0].nope(**{'a': 1}))", "_n(None.nope(k=1))", "_n(d.nope(k=1))", "_n(getattr(h, 'nope', None)(k=1))", "_n(h.c(*[[1]]))", "callable(h.c)", "_n((h.c)([4]))"]), "res")


# ---- a method-twin name on a receiver that is not the twin's type: an object whose class answers the name ----------
def _twin_names():
    out = []
    for T in (list, dict, str, set, bytes):
        for n in dir(T):
            if not n.startswith("_") and n not in out:
                out.append(n)
    return out


def gen_foreignrecv(row, c):
    setup = ("class G:\n    def __getattr__(self, n):\n        return lambda *a: (n, a)\n"
             "class Own:\n    def append(self, x):\n        return ('own-append', x)\n    def get(self, k, d=None):\n        return ('own-get', k, d)\n"
             "    def keys(self):\n        return ['own-keys']\n    def upper(self):\n        return 'OWN'\n    def items(self):\n        return [('k', 'v')]\n"
             "    def pop(self, *a):\n        return ('own-pop', a)\n    def update(self, *a, **k):\n        return ('own-update', a, sorted(k))\n"
             "    def copy(self):\n        return 'own-copy'\n    def count(self, x):\n        return ('own-count', x)\n    def index(self, *a):\n        return ('own-index', a)\n"
             "class Bare:\n    pass\n"
             "class GNone:\n    def __getattr__(self, n):\n        raise AttributeError('no ' + n)\n"
             "class LS(list):\n    def append(self, x):\n        return ('ls-append', x)\n    def pop(self, *a):\n        return ('ls-pop', a)\n"
             "    def index(self, *a):\n        return ('ls-index', a)\n    def count(self, *a):\n        return ('ls-count', a)\n    def copy(self):\n        return 'ls-copy'\n"
             "    def sort(self, *a, **k):\n        return 'ls-sort'\n    def extend(self, *a):\n        return 'ls-extend'\n"
             "class LS0(list):\n    pass\n"
             "class DS(dict):\n    def get(self, *a):\n        return ('ds-get', a)\n    def keys(self):\n        return ['ds-keys']\n    def items(self):\n        return [('ds', 'items')]\n"
             "    def pop(self, *a):\n        return ('ds-pop', a)\n    def update(self, *a, **k):\n        return 'ds-update'\n    def copy(self):\n        return 'ds-copy'\n    def values(self):\n        return ['ds-values']\n"
             "class SS(str):\n    def upper(self):\n        return 'ss-upper'\n    def split(self, *a):\n        return ['ss-split']\n    def find(self, *a):\n        return ('ss-find', a)\n"
             "class SetS(set):\n    def add(self, x):\n        return ('sets-add', x)\n    def union(self, *a):\n        return 'sets-union'\n    def copy(self):\n        return 'sets-copy'\n"
             "g = G()\no = Own()\nb = Bare()\ngn = GNone()\nls = LS([1, 2])\nds = DS({1: 2})\nss = SS('ab')\nsets = SetS({1})\nls0 = LS0([1])\n")
    names = _twin_names()
    for i in range(0, len(names), 10):
        cells = []
        for n in names[i:i + 10]:
            cells += [f"g.{n}()", f"g.{n}(1)", f"o.{n}(1)", f"b.{n}(1)", f"gn.{n}()", f"o.{n}()", f"o.{n}(1, 2)"]
            cells += [f"(lambda x: x.{n}())({R})" for R in ("g", "o", "b", "gn", "ls", "ds", "ss", "sets", "ls0")]
            cells += [f"(lambda x: x.{n}(1))({R})" for R in ("g", "o", "ls", "ds", "ss", "sets")]
        row(c, f"r1_reach_foreignrecv_{i // 10}", setup + _cells(cells), "res")


# ---- bytes / bytearray methods: every name CPython lists x argument shape -----------------------------------------
def gen_bytesmeth(row, c):
    names = [n for n in dir(bytearray) if not n.startswith("_")]
    for rn, R in (("bytes", "b'aB c'"), ("ba", "bytearray(b'aB c')"), ("sub", "BS(b'aB c')"), ("empty", "b''")):
        for i in range(0, len(names), 9):
            cells = []
            for n in names[i:i + 9]:
                cells += [f"_n({R}.{n}())", f"_n({R}.{n}(b'a'))", f"_n({R}.{n}(1))", f"_n({R}.{n}(b'a', b'b'))", f"_n({R}.{n}('s'))", f"_n({R}.{n}(None))",
                          f"_n({R}.{n}(1, 2, 3))", f"_n({R}.{n}(x=1))"]
            row(c, f"r1_reach_bytesmeth_{rn}_{i // 9}", "class BS(bytes):\n    pass\n" + _cells(cells), "res")
    row(c, "r1_reach_bytesmeth_allocsub", "class BA(bytearray):\n    pass\n" + _cells(
        [f"len(BA({n}))" for n in ("0", "3", "b'ab'", "9007199254740991", "9007199254740000", "4503599627370496", "1125899906842624", "281474976710656", "2**62", "2**63",
                                   "-1", "'s'", "None", "1.5", "[1, 2]", "True")] + ["BA(3)", "type(BA(2)).__name__", "BA(b'ab') + b'c'", "len(BA())"]), "res")
    row(c, "r1_reach_bytesmeth_alloc", _cells(["len(bytearray(2**62))", "len(bytearray(2**63))", "len(bytearray(2**64))", "len(bytearray(-1))", "len(bytes(2**62))",
                                               "len(bytearray(2**53))", "len(bytearray(9007199254740991))", "len(bytearray(9007199254740000))", "len(bytearray(4503599627370496))", "len(bytearray(1125899906842624))",
                                               "len(bytearray(281474976710656))", "len(bytes(4503599627370496))", "len(bytearray(2**50))", "len(bytearray(2**52))", "len(bytearray(2**53 - 1))", "len(bytearray(2**48))", "len(bytearray(0))", "len(bytearray(3))", "bytearray(b'ab').insert(-1, 5)",
                                               "(lambda b: (b.insert(-1, 5), bytes(b)))(bytearray(b'ab'))", "(lambda b: (b.insert(-100, 5), bytes(b)))(bytearray(b'ab'))",
                                               "(lambda b: (b.insert(100, 5), bytes(b)))(bytearray(b'ab'))", "(lambda b: (b.insert(0, 256), bytes(b)))(bytearray(b'ab'))",
                                               "(lambda b: (b.insert(1, 5), bytes(b)))(bytearray(b'ab'))", "(lambda b: (b.insert(2, 5), bytes(b)))(bytearray(b'ab'))",
                                               "(lambda b: (b.insert(True, 5), bytes(b)))(bytearray(b'ab'))", "(lambda b: (b.insert('a', 5), bytes(b)))(bytearray(b'ab'))",
                                               "(lambda b: (b.insert(2**70, 5), bytes(b)))(bytearray(b'ab'))", "(lambda b: (b.insert(-2**70, 5), bytes(b)))(bytearray(b'ab'))"]), "res")


# ---- printf-style formatting: operand type x flags x width x precision x conversion -------------------------------
PF_CONVS = "diouxXeEfFgGcrsa%by"
PF_VALUES = ("5", "-5", "2**70", "1.5", "True", "'s'", "b'by'", "None", "IntSub(7)", "'\U0001F600'", "(1,)", "[1]", "bytearray(b'q')", "65", "0", "float('nan')")


def gen_printf(row, c):
    setup = "class IntSub(int):\n    pass\nclass Idx:\n    def __index__(self):\n        return 3\n"
    specs = ["", "5", "-5", "05", ".2", "5.2", "*", "*.*", ".*", "+", " ", "#", ".99999999999", "l", "h", "L", "(k)", ".0", "-*"]
    for sn, (pre, wrap) in {"str": ("'", "'"), "bytes": ("b'", "'"), "astral": ("'\U0001F600", "'"), "ba": ("bytearray(b'", "')")}.items():
        for cv in PF_CONVS:
            cells = []
            for sp in specs:
                fmt = f"{pre}<%{sp}{cv}>{wrap}"
                stars = sp.count("*")
                if stars:
                    # every kind of star operand (int, int subclass, bool, str, an int past ssize_t, __index__, negative, float)
                    for SA in ("4", "IntSub(6)", "True", "False", "'w'", "2**70", "Idx()", "-3", "1.5", "0", "70", "-70"):
                        for V in PF_VALUES[:3]:
                            cells.append(f"_n({fmt} % ({(SA + ', ') * stars}{V},))")
                    continue
                for V in PF_VALUES:
                    arg = "{'k': " + V + "}" if sp == "(k)" else V if V.startswith("(") else f"({V},)"
                    cells.append(f"_n({fmt} % {arg})")
            row(c, f"r1_reach_printf_{sn}_{'pct' if cv == '%' else cv + ('u' if cv.isupper() else '')}", setup + _cells(cells), "res")
    row(c, "r1_reach_printf_shapes", setup + _cells(
        ["'%d %d' % (1,)", "'%d' % (1, 2)", "'%(a)s %(b)s' % {'a': 1, 'b': 2}", "'%(a)s' % 5", "'%s %(a)s' % {'a': 1}", "'%' % ()", "'%5' % 1", "'%.' % 1",
         "'%(a' % {'a': 1}", "'%*d' % (1.5, 2)", "'%*d' % ('w', 2)", "'%.*f' % (2**40, 1.5)", "'%*d' % (2**70, 1)", "'%.*d' % (-2**40, 1)", "'%*d' % (5,)",
         "'%c' % 0x110000", "'%c' % -1", "'%c' % 'ab'", "'%c' % 1.5", "b'%c' % 256", "b'%c' % b'ab'", "b'%b' % 's'", "b'%s' % 1", "b'%r' % 's'", "b'%a' % 'é'",
         "'%y' % 1", "'\U0001F600%y' % 1", "'%\U0001F600' % 1", "'a\U0001F600b%\x01' % 1", "b'%y' % 1", "'%s' % Idx()", "'%d' % Idx()", "'%x' % Idx()",
         "'%x' % 1.5", "'%d' % '5'", "'%i' % None", "'%s%s' % ('a', 'b', 'c')", "'%%' % ()", "'%%' % 5", "'%d%%' % 5", "'%5%' % ()", "'%-5%|' % ()",
         "b'%.99999999999d' % 1", "'%.2147483648f' % 1.5", "b'%(k)s' % {b'k': b'v'}", "b'%(k)s' % {'k': b'v'}"]), "res")


# ---- exception construction and text: every builtin exception class x argument shape -------------------------------
def _exc_classes():
    import builtins
    return sorted(n for n in dir(builtins) if isinstance(getattr(builtins, n), type) and issubclass(getattr(builtins, n), BaseException)
                  and n not in ("ExceptionGroup", "BaseExceptionGroup", "EnvironmentError", "IOError") and not n.endswith("Warning"))


def gen_excshape(row, c):
    setup = ("import json, asyncio, re\nclass E(ValueError):\n    pass\nclass EI(Exception):\n    def __init__(self, a, b=2):\n        self.a = a\n"
             "def ex(mk):\n"
             "    return [_k(lambda: type(mk()).__name__), _k(lambda: str(mk())), _k(lambda: repr(mk())), _k(lambda: mk().args), _k(lambda: [k.__name__ for k in type(mk()).__mro__]),\n"
             "            _k(lambda: mk().__cause__), _k(lambda: mk().__context__), _k(lambda: mk().__suppress_context__), _k(lambda: type(mk()).__module__)]\n"
             "def mut(e):\n    r = []\n    for v in (None, 'm', 5):\n        try:\n            e.message = v\n            r.append((str(e), repr(e), e.args))\n"
             "        except BaseException as x:\n            r.append(type(x).__name__ + ': ' + str(x))\n    return r\n")
    names = _exc_classes()
    for i in range(0, len(names), 5):
        cells = []
        for n in names[i:i + 5]:
            cells += [f"ex(lambda: {n}())", f"ex(lambda: {n}('m'))", f"ex(lambda: {n}(1, 'b'))", f"ex(lambda: {n}(k=1))", f"ex(lambda: {n}('m', k=1))",
                      f"ex(lambda: {n}(None))", f"ex(lambda: {n}(2, 'msg', 'file'))"]
        row(c, f"r1_reach_excshape_{i // 5}", setup + "res = [" + ", ".join(cells) + "]\n", "res")
    row(c, "r1_reach_excshape_stdlib", setup + "res = [" + ", ".join(
        ["ex(lambda: json.JSONDecodeError('m', 'doc', 0))", "ex(lambda: asyncio.CancelledError())", "ex(lambda: asyncio.TimeoutError())", "ex(lambda: asyncio.InvalidStateError('s'))",
         "ex(lambda: E(k=1))", "ex(lambda: E('m', k=1))", "ex(lambda: EI(1))", "ex(lambda: EI(1, b=3))",
         "ex(lambda: EI())", "ex(lambda: asyncio.QueueEmpty())", "ex(lambda: json.JSONDecodeError('m', 'doc', 0, k=1))"]) + "]\n", "res")
    row(c, "r1_reach_excshape_message", setup + "res = [" + ", ".join(f"_k(lambda: mut({n}('orig')))" for n in ("ValueError", "E", "KeyError", "OSError", "Exception", "TypeError", "EI")) + "]\n", "res")
    # the name `TypeError` read only as a VALUE in the module (no except / raise / class base names it)
    row(c, "r1_reach_excshape_typeerror_value", "class U:\n    pass\nclass E(ValueError):\n    pass\nclass M(ValueError, KeyError):\n    pass\ndef caught(f):\n    try:\n        f()\n    except Exception as e:\n        return e\n"
        "def m(exc, T):\n    try:\n        raise exc\n    except T:\n        return 'caught'\n    except BaseException as e:\n        return 'other ' + type(e).__name__\n" + _cells(
        ["m(E('x'), TypeError)", "m(ValueError('v'), TypeError)", "m(caught(lambda: [] + 1), TypeError)", "m(E('x'), (KeyError, TypeError))", "m(M('x'), TypeError)", "m(M('x'), (TypeError, LookupError))",
         "m(caught(lambda: [] + 1), (TypeError,))", "m(E('x'), 5)", "m(E('x'), (TypeError, 5))", "isinstance(M('x'), TypeError)", "isinstance(E('x'), (KeyError, TypeError))",
         "issubclass(U, TypeError)", "issubclass(E, TypeError)", "isinstance(caught(lambda: [] + 1), TypeError)", "isinstance(caught(lambda: int('x')), TypeError)", "TypeError.__name__",
         "[k.__name__ for k in TypeError.__mro__]", "TypeError('x').args", "type(TypeError('x')) is TypeError", "issubclass(TypeError, Exception)", "issubclass(TypeError, TypeError)",
         "TypeError.__module__", "TypeError.__qualname__", "isinstance(TypeError('x'), TypeError)", "type(caught(lambda: [] + 1)).__name__", "TypeError.__base__.__name__",
         "[k.__name__ for k in TypeError.__bases__]", "str(TypeError('m'))", "repr(TypeError('m', 2))", "TypeError('m', k=1)", "U().__mro__", "(1).__mro__", "None.__mro__", "'s'.__mro__"]), "res")


# ---- coroutine wrappers and delegation: what drives the awaitable x what is sent ----------------------------------
def gen_awaitdrive(row, c):
    setup = ("import asyncio\n"
             "class Aw:\n    def __await__(self):\n        x = yield 1\n        y = yield (2, x)\n        return (x, y)\n"
             "async def co():\n    return await Aw()\n"
             "async def plain():\n    return 'p'\n"
             "async def boom():\n    raise ValueError('b')\n"
             "def g_from():\n    r = yield from co().__await__()\n    return ('g', r)\n"
             "def drive(it, sends):\n    out = []\n    try:\n        out.append(next(it))\n        for s in sends:\n            out.append(it.send(s))\n"
             "    except StopIteration as e:\n        out.append(('stop', e.value))\n    except BaseException as e:\n        out.append(type(e).__name__ + ': ' + str(e))\n    return out\n")
    setup += ("def stop9(x):\n    raise StopIteration(9)\ndef g_map():\n    r = yield from map(stop9, [1, 2])\n    return ('map', r)\n"
              "def g_filter():\n    r = yield from filter(stop9, [1, 2])\n    return ('filter', r)\n"
              "class It9:\n    def __iter__(self):\n        return self\n    def __next__(self):\n        raise StopIteration(9)\n"
              "def g_it():\n    r = yield from It9()\n    return ('it', r)\ndef g_zip():\n    r = yield from zip(It9(), [1])\n    return ('zip', r)\n"
              "def g_enum():\n    r = yield from enumerate(It9())\n    return ('enum', r)\ndef g_iter():\n    r = yield from iter(It9())\n    return ('iter', r)\n"
              "def g_mapit():\n    r = yield from map(str, It9())\n    return ('mapit', r)\n")
    its = {"gmap": "g_map()", "gfilter": "g_filter()", "git": "g_it()", "gzip": "g_zip()", "genum": "g_enum()", "giter": "g_iter()", "gmapit": "g_mapit()", "wrapper": "co().__await__()", "gfrom": "g_from()", "iterw": "iter(co().__await__())", "plainw": "plain().__await__()", "boomw": "boom().__await__()"}
    sends = ("[]", "[7]", "[7, 8]", "[None, None]", "[7, 8, 9]", "[None]")
    for n, I in its.items():
        row(c, f"r1_reach_awaitdrive_{n}", setup + _cells([f"drive({I}, {S})" for S in sends]
                                                           + [f"type({I}).__name__"]), "res")
    forms = ("asyncio.gather(plain(), plain())", "asyncio.gather(plain(), bogus=1)", "asyncio.gather(plain(), return_exceptions=True)",
             "asyncio.gather(boom(), plain(), return_exceptions=True)", "asyncio.gather(boom(), plain())", "asyncio.gather()",
             "asyncio.gather(plain(), return_exceptions=False, other=2)", "asyncio.gather(plain(), return_exceptions=1)", "asyncio.gather(plain(), co())")
    row(c, "r1_reach_awaitdrive_gather", setup + "async def t(mk):\n    try:\n        return repr(await mk())\n    except BaseException as e:\n        return type(e).__name__ + ': ' + str(e)\n"
        "async def main():\n    out = []\n" + "".join(f"    out.append(await t(lambda: {f}))\n" for f in forms) + "    return out\nres = asyncio.run(main())\n", "res")


def gen_misc(row, c):
    hk = ("toString", "constructor", "valueOf", "hasOwnProperty", "__proto__", "isPrototypeOf", "length", "name", "prototype", "toLocaleString")
    for kn, V in DB_KINDS.items():
        cells = []
        for k in hk:
            cells += [f"hk({{}}, '{k}')", f"hk({{'a': 1}}, '{k}')", f"hk({{'{k}': nc}}, '{k}')", f"hk(dict(a=1), '{k}')"]
        row(c, f"r1_reach_dictbrand_hostkey_{kn}", DB_SETUP + f"V = {V}\n"
            "def hk(d, k):\n    d[k] = V\n    return [_k(lambda: d[k] is V), _k(lambda: sorted(d)), _k(lambda: len(d)), _k(lambda: getattr(d, k)), _k(lambda: hasattr(d, k)),\n"
            "            _k(lambda: k in d), _k(lambda: callable(d.get)), _k(lambda: type(d).__name__), _k(lambda: d.get(k) is V), _k(lambda: k in dir(d))]\n"
            + "res = [" + ", ".join(cells) + "]\n", "res")
    row(c, "r1_reach_reprobj", "import fractions, decimal, datetime, re, functools, itertools, collections, operator, types, string, random, copy\nclass U:\n    pass\n" + _cells(
        [f"_n({e})" for e in ("fractions.Fraction(1, 2)", "decimal.Decimal('1.5')", "datetime.date(2020, 1, 2)", "datetime.timedelta(days=1)", "datetime.datetime(2020, 1, 2, 3, 4)",
                              "re.compile('a+')", "re.match('a', 'a')", "functools.partial(len)", "itertools.count()", "itertools.repeat(1, 2)", "collections.ChainMap({'a': 1})",
                              "operator.itemgetter(1)", "operator.attrgetter('a')", "types.SimpleNamespace(a=1)", "collections.OrderedDict(a=1)", "collections.Counter('aab')",
                              "collections.deque([1], 2)", "collections.defaultdict(int, a=1)", "slice(1, 2, 3)", "range(1, 5, 2)", "datetime.time(1, 2)", "datetime.timezone.utc",
                              "functools.partial(len, [1])", "itertools.chain([1])", "decimal.Decimal('NaN')", "fractions.Fraction(-3)", "re.compile('a', re.I)", "complex(1, -0.0)",
                              "collections.namedtuple('P', 'x y')(1, 2)", "types.SimpleNamespace()", "copy.copy(U()).__class__.__name__")]
        + [f"_n(str({e}))" for e in ("fractions.Fraction(1, 2)", "decimal.Decimal('1.5')", "datetime.date(2020, 1, 2)", "datetime.timedelta(days=1)", "re.compile('a+')",
                                    "collections.ChainMap({'a': 1})", "types.SimpleNamespace(a=1)", "collections.deque([1], 2)")]), "res")
    # str() / repr() of the objects whose text is a slot of their own type (singletons, type objects, generic
    # aliases, descriptors, the exceptions that define `__str__` themselves)
    objs = ("...", "NotImplemented", "None", "type(None)", "type(...)", "type(NotImplemented)", "type(len)", "type(type)", "type(lambda: 0)", "list[int]",
            "dict[str, int]", "tuple[int, ...]", "int.real", "complex.imag", "int.numerator", "float.real", "type(iter([]))", "type({}.keys())",
            "caught(lambda: 'é'.encode('ascii'))", "caught(lambda: b'\\xff'.decode('ascii'))", "caught(lambda: {}['k'])", "caught(lambda: {}[('a', 1)])",
            "UnicodeTranslateError('s', 0, 1, 'why')", "UnicodeEncodeError('ascii', 's', 0, 1, 'why')",
            "UnicodeDecodeError('ascii', b's', 0, 1, 'why')", "ImportError('m', name='n')", "KeyError('k')", "KeyError()", "KeyError('a', 'b')", "OSError(2, 'msg')",
            "OSError(2, 'msg', 'file')", "OSError('only')", "StopIteration(5)", "SystemExit(3)", "ModuleNotFoundError('m')", "type(caught(lambda: {}['k']))",
            "list[int].__origin__", "list[int].__args__", "type(list[int])")
    row(c, "r1_reach_strslots", "def caught(f):\n    try:\n        f()\n    except BaseException as e:\n        return e\n" + _cells(
        [f"_n(str({o}))" for o in objs] + [f"_n({o})" for o in objs] + [f"_n('%s|%r' % ({o}, {o}))" for o in objs[:12]]
        + [f"_n(format({o}))" for o in objs[:12]] + [f"_n(f'{{{o}}}')" for o in objs[:6]]), "res")
    # super() of a builtin subclass reaching the base: every name CPython lists on the base
    for tn, recvs in UB_TYPES.items():
        if tn in ("object", "bool", "deque"):
            continue
        names = _ub_names(tn) + ["nope", "real", "imag", "numerator"]
        for i in range(0, len(names), 12):
            part = names[i:i + 12]
            cls = f"class S({tn}):\n" + "".join(f"    def c_{n}(self, *a):\n        return super().{n}(*a)\n    def v_{n}(self):\n        return super().{n}\n" for n in part)
            mk = recvs[0]
            cells = []
            for n in part:
                cells += [f"_n(S({mk}).c_{n}())", f"_n(S({mk}).c_{n}(1))", f"_n(S({mk}).c_{n}())", f"_n(S({mk}).c_{n}('a', 2))", f"_n(callable(S({mk}).v_{n}()))",
                          f"_n(S({mk}).v_{n}() == S({mk}).v_{n}())"]
            row(c, f"r1_reach_superbase_{tn}_{i // 12}", cls + _cells(cells), "res")


def gen(row0, c):
    def row(corpus, rid, setup, expr, xfail=None):
        # the observation of a reach row is ONE string, the repr of its cells (each cell is already a string: a
        # `repr` or `Type: message`), so a pinned row stores one value instead of a typed tree
        # (`_n`: the repr with every object address normalised -- a default repr or an error text can carry one)
        row0(corpus, rid, setup + "res = _n(res)\n", expr, xfail)
    gen_decode(row, c)
    gen_typenew(row, c)
    gen_classcall(row, c)
    gen_classbases(row, c)
    gen_dictbrand(row, c)
    gen_iterproto(row, c)
    gen_typeof(row, c)
    gen_unbound(row, c)
    gen_dyncall(row, c)
    gen_foreignrecv(row, c)
    gen_bytesmeth(row, c)
    gen_printf(row, c)
    gen_excshape(row, c)
    gen_awaitdrive(row, c)
    gen_misc(row, c)
