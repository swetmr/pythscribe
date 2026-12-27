"""A shared diffkit generator: DUNDER LOOKUP, every receiver kind x every dunder CPython lists on it x access path.

What CPython answers for `R.__x__` is decided by its type lookup: the first class of the MRO whose own dict holds
the name (typeobject.c `_PyType_Lookup`), bound by the descriptor's kind (object.c `PyObject_GenericGetAttr` for an
instance; `type_getattro` for a class, which falls back to the metatype's attribute). The case space is that
decision's inputs, enumerated by introspection of the oracle, never from a list:

  receivers   every builtin class of the runtime's dunder table (`scripts/gen_type_attr_table.py`: the value types,
              `type`, the builtin exception classes); compiled classes (plain, derived, defining slots of their
              own, one per builtin base, an exception subclass); an instance of each, and the builtin values
              (ints of each representation, floats, complex, str, bytes, containers, a range, exceptions, None,
              functions, a generator, a bound method, a builtin function, a module, dict views, iterators, a
              slice, the singletons, a deque) -- each bound to a variable once, so the lookup is what a cell observes
  names       every dunder of `dir(R)` (a class: also of `dir(type(R))`, the metatype step), and one no class has
  cells       repeated-read equality; the value read against `getattr`; `hasattr`; `callable`; `is None`; the
              name and qualified name; the type of what a call of the value answers; the value itself when it is
              plain data; for a class, identity with its base's attribute (ONE descriptor per owner)
  literals    the same repeated read on a LITERAL receiver written twice (the constant's identity is part of what
              CPython answers there)
  pairs       two receivers of one type in two variables (one literal twice, two values, an exact value and a
              subclass instance): every dunder and every public method, read on both and compared

Each cell is the raw value, or `Type: message` of what it raised. One program per receiver and lane (`compile`:
the package runtime; `run`: the inlined one).

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/dunder_lookup.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/dunder_lookup.py \
      --main-pyths <main pyths> --main-repo <main tree>

PINS: `dunder_lookup.pins.json`, the exact observation of every row that is known to differ from CPython, with
its reason. `DUNDER_LOOKUP_BOOTSTRAP=1` runs the rows unpinned (to record a build's observations).
"""
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

PINS = HERE / "dunder_lookup.pins.json"
LANES = ("compile", "run")
BOOTSTRAP = os.environ.get("DUNDER_LOOKUP_BOOTSTRAP") == "1"
CHUNK = 6

SETUP = (
    "import json, math, re\nfrom collections import deque, Counter, OrderedDict, defaultdict\nfrom functools import partial\n"
    "class C:\n    pass\n"
    "class D(C):\n    pass\n"
    "class Q:\n    def __init__(self, v=0):\n        self.v = v\n    def __eq__(self, o):\n        return isinstance(o, Q) and o.v == self.v\n"
    "    def __hash__(self):\n        return 7\n    def __len__(self):\n        return 3\n    def __repr__(self):\n        return 'Q()'\n    def m(self):\n        return 1\n"
    "class IntSub(int):\n    pass\n"
    "class FloatSub(float):\n    pass\n"
    "class StrSub(str):\n    pass\n"
    "class BytesSub(bytes):\n    pass\n"
    "class ListSub(list):\n    pass\n"
    "class TupleSub(tuple):\n    pass\n"
    "class DictSub(dict):\n    pass\n"
    "class SetSub(set):\n    pass\n"
    "class E(ValueError):\n    pass\n"
    "def fn(a=1):\n    return a\n"
    "def gen():\n    yield 1\n"
    # a compiled class and a function that carry the NAME of a builtin class (they are not that class); a builtin
    # subclass that defines a slot itself; a compiled exception class named like a builtin one (made in a function:
    # at module level the emitted program declares the name twice and does not load)
    "class generator:\n    pass\n"
    "def method():\n    return 1\n"
    "class LenList(list):\n    def __len__(self):\n        return 9\n"
    "def _mk_shadow():\n    class OSError(ValueError):\n        pass\n    return OSError\n"
    "Shadow = _mk_shadow()\n"
    # constants of the module returned from functions: CPython's compiler keeps ONE object per distinct constant of a
    # compilation unit, whatever scope holds the occurrence
    "def _k_float():\n    return 2.0\n"
    "def _k_tuple():\n    return (1, 'a')\n"
    "def _k_complex():\n    return 1+2j\n"
    "def _k_bytes():\n    return b'\\x01\\x02'\n"
    "def _t(g):\n    return type(g()()).__name__\n"
    "def _val(g):\n    v = g()\n    return v if isinstance(v, (str, int, float, bool, type(None))) else type(v).__name__\n"
    "def _c(g):\n    try:\n        return g()\n    except BaseException as e:\n        return type(e).__name__ + ': ' + str(e)\n"
)
CLASSES = ["C", "D", "Q", "IntSub", "FloatSub", "StrSub", "BytesSub", "ListSub", "TupleSub", "DictSub", "SetSub", "E", "generator",
           "LenList", "Shadow"]
VALUES = {
    "c": "C()", "d": "D()", "q": "Q(1)", "intsub": "IntSub(7)", "floatsub": "FloatSub(0.5)", "strsub": "StrSub('x')",
    "bytessub": "BytesSub(b'x')", "listsub": "ListSub([1])", "tuplesub": "TupleSub((1,))", "dictsub": "DictSub({1: 2})",
    "setsub": "SetSub({1})", "e": "E('x')",
    "int": "5", "zero": "0", "true": "True", "bigint": "2**70", "float": "1.5", "floatint": "2.0", "nan": "float('nan')",
    "complex": "1j", "str": "'a'", "empty": "''", "bytes": "b'a'", "bytearray": "bytearray(b'a')", "list": "[1]",
    "tuple": "(1,)", "dict": "{'a': 1}", "intdict": "{1: 2}", "set": "{1}", "frozenset": "frozenset({1})",
    "range": "range(3)", "valueerror": "ValueError('x')", "keyerror": "KeyError('k')", "none": "None", "fn": "fn",
    "lam": "(lambda: 1)",
    "gen": "gen()", "boundm": "Q(1).m", "builtinfn": "len", "module": "math", "keys": "{'a': 1}.keys()",
    "values": "{'a': 1}.values()", "items": "{'a': 1}.items()", "listiter": "iter([1])", "enumerate": "enumerate([1])",
    "zip": "zip([1])", "map": "map(len, [])", "slice": "slice(1)", "notimplemented": "NotImplemented", "ellipsis": "...",
    "deque": "deque([1])", "counter": "Counter('ab')", "ordereddict": "OrderedDict()", "defaultdict": "defaultdict(int)",
    "generatorinst": "generator()", "lenlist": "LenList([1])", "shadowinst": "Shadow('x')", "fn_named_method": "method",
    # instances of classes of the runtime's own that the table has no row for
    "pattern": "re.compile('a')", "partial": "partial(fn)",
    # a dict no producer of the program built, holding KEYS named like slots (a dict's dunder is its type's slot)
    "jsondict": "json.loads('{\"__len__\": 5, \"__eq__\": 1, \"__contains__\": 2, \"a\": 3}')",
}
# a class statement whose bases hold two layouts AND a base that is not acceptable: CPython reports the layout conflict
SIBLING_BASES = ("list, dict, bool", "dict, list, bool", "list, bool, dict", "bool, list, dict", "list, bool", "list, dict")
LITERALS = {"tuple": "(1,)", "tuple2": "(1, 'a')", "bytes": "b'a'", "complex": "1j", "floatint": "2.0", "float": "1.5", "str": "'a'",
            "int": "5", "bigint": "1180591620717411303424", "true": "True", "none": "None",
            # jsc1s5: the constants CPython folds from signs and `real + imag`, and a constant nested in a tuple
            "negfloat": "-2.0", "negzero": "-0.0", "complexsum": "1+2j", "negimag": "-1j", "nested": "((1,), b'a', 2.0)"}


# a tuple holding one constant of every kind (None, the bools, an int of each representation, floats, a str, bytes, a
# complex, a nested tuple)
CONSTS = "(None, True, False, 1, 2**70, 1.5, 2.0, -0.0, 'a', b'x', 1j, (3, (4,)))"
# two receivers of one type, bound to two variables: the same literal twice, two values, a subclass instance -- what
# bound-method equality compares is the receivers' IDENTITY
PAIRS = {"floatint": ("2.0", "2.0"), "floatint_diff": ("2.0", "3.0"), "float_mixed": ("2.0", "1.5"), "float": ("1.5", "1.5"),
         "float_diff": ("1.5", "2.5"), "floatsub": ("FloatSub(2.0)", "FloatSub(2.0)"), "float_sub": ("2.0", "FloatSub(2.0)"),
         "sub_float": ("FloatSub(2.0)", "2.0"), "nan": ("float('nan')", "float('nan')"), "zero_negzero": ("0.0", "-0.0"),
         "int": ("5", "5"), "int_diff": ("5", "6"), "bigint": ("2**70", "2**70"), "bool_int": ("True", "1"), "int_float": ("2", "2.0"), "str": ("'a'", "'a'"),
         "str_diff": ("'a'", "'b'"), "list": ("[1]", "[1]"), "instance": ("C()", "C()"),
         # a value CPython's compiler holds as one constant, and its neighbours that are not one
         "tuple": ("(1,)", "(1,)"), "tuple_diff": ("(1,)", "(2,)"), "tuple_bool_int": ("(1,)", "(True,)"),
         "tuple_zero": ("(0.0,)", "(-0.0,)"), "tuple_built": ("tuple([1])", "tuple([1])"),
         "tuple_consts": (CONSTS, CONSTS), "tuple_list": ("(1, [2])", "(1, [2])"), "tuple_fn": ("(1, fn)", "(1, fn)"),
         "tuple_sub": ("(IntSub(1),)", "(IntSub(1),)"), "tuplesub": ("TupleSub((1,))", "TupleSub((1,))"),
         "bytes": ("b'a'", "b'a'"), "bytes_diff": ("b'a'", "b'b'"), "bytearray": ("bytearray(b'a')", "bytearray(b'a')"),
         "complex": ("1j", "1j"), "complex_diff": ("1j", "2j"),
         "tuple_bools": ("(True,)", "(False,)"), "tuple_float_int": ("(1.5,)", "(1,)"), "tuple_floatint_int": ("(2.0,)", "(2,)"),
         "tuple_strs": ("('a',)", "('b',)"), "bytessub": ("BytesSub(b'x')", "BytesSub(b'x')"),
         # jsc1s5: a value built at run time is its own object however equal it is (CPython: two receivers); a
         # constant is one object wherever the module writes it (a function's constant, a signed or complex
         # constant, a constant nested in a tuple); the same object under two names
         "float_built": ("float('2')", "float('2')"), "floatint_lit_built": ("2.0", "float('2')"),
         "complex_built": ("complex('1+2j')", "complex('1+2j')"), "complex_lit": ("1+2j", "1+2j"),
         "complex_lit_built": ("1+2j", "complex('1+2j')"), "bytes_built": ("bytes([1, 2])", "bytes([1, 2])"),
         "bytes_lit_built": ("b'\\x01\\x02'", "bytes([1, 2])"), "tuple_lit_built": ("(1, 'a')", "tuple([1, 'a'])"),
         "floatint_fn": ("2.0", "_k_float()"), "tuple_fn": ("(1, 'a')", "_k_tuple()"), "complex_fn": ("1+2j", "_k_complex()"),
         "bytes_fn": ("b'\\x01\\x02'", "_k_bytes()"), "negfloat": ("-2.0", "-2.0"), "negzero": ("-0.0", "-0.0"),
         "zero_negzero_lit": ("0.0", "-0.0"), "negimag": ("-1j", "-1j"), "tuple_nested": ("((1,),)[0]", "(1,)"),
         "alias_built": ("float('2')", "a"), "alias_bytes_built": ("bytes([1, 2])", "a"), "alias_lit": ("(1,)", "a")}


# jsc1s6: DIFFERENT SPELLINGS of one constant. CPython's compiler folds a sign, `real +/- imag` and a tuple of
# constants to a value and merges constants by that typed value (`_PyCode_ConstantKey`: the type, the value, the
# sign of a zero apart, recursively through tuples), so `2.0` and `+2.0`, `1j` and `0+1j` are ONE object while
# `0.0` and `-0.0`, `(1,)` and `(True,)` are two. The spellings are generated from a grammar over atoms; CPython
# groups them by value (`==`, plus the sign of each zero), and every pair of a group -- merged or not, CPython
# decides -- is a cell set.
SPELL_REALS = ("2.0", "0.0", "1e300", "2", "0", "1")
SPELL_IMAGS = ("1j", "0j", "2.0j")
SPELL_SIGNS = ("", "+", "-", "--", "+-", "-+", "-(-{})", "+(+{})")


def _signed(atom):
    return [p.format(atom) if "{}" in p else p + atom for p in SPELL_SIGNS]


def spellings():
    """The constant spellings: signed reals and imaginaries, `real +/- imag` over signed parts, tuples of them."""
    out = []
    for r in SPELL_REALS:
        out += _signed(r)
    for i in SPELL_IMAGS:
        out += _signed(i)
    for r in ("0", "0.0", "-0.0", "1", "1.0", "-1", "2.0"):
        for op in ("+", "-"):
            for i in ("1j", "0j", "-1j", "-0j", "2j"):
                out.append(f"{r}{op}{i}")
    base = out[:]
    for e in base[::3]:
        out.append(f"({e},)")
        out.append(f"({e}, 'a')")
        out.append(f"(({e},), b'x')")
    out += ["(True,)", "(1,)", "(+1,)", "(1.0,)", "(+1.0,)", "(1+0j,)", "((True,),)", "((1,),)", "((+1,),)"]
    return out


def _spell_value_key(v):
    """The oracle's grouping: equal by `==` with the sign of every zero (CPython's merge key, type aside)."""
    import math
    if isinstance(v, tuple):
        return ("t",) + tuple(_spell_value_key(x) for x in v)
    if isinstance(v, complex):
        return ("n", v, math.copysign(1, v.real), math.copysign(1, v.imag))
    if isinstance(v, (int, float)):
        return ("n", v, math.copysign(1, v))
    return ("o", v)


def spelling_pairs():
    """Every pair of distinct spellings of one value group (CPython decides whether a pair is one object)."""
    groups = {}
    for e in spellings():
        v = eval(e)
        k = _spell_value_key(v)
        if e not in groups.setdefault(k, []):
            groups[k].append(e)
    pairs = []
    for es in groups.values():
        for i in range(len(es)):
            for j in range(i + 1, len(es)):
                pairs.append((es[i], es[j]))
    return pairs


def _spell_cells(i, ea, eb):
    """The observables of one pair (`a{i}` / `b{i}` at module level, `f{i}()` the second spelling in a function)."""
    a, b, f = f"a{i}", f"b{i}", f"f{i}()"
    v = eval(ea)
    m = "__len__" if isinstance(v, tuple) else "__abs__"
    cs = [f"{a} is {b}", f"{a} is {f}", f"{a} == {b}", f"repr({b})", f"type({b}).__name__",
          f"{a}.{m} == {b}.{m}", f"getattr({a}, {m!r}) == getattr({b}, {m!r})", f"len({{{a}.{m}, {b}.{m}}})"]
    if isinstance(v, complex):
        cs += [f"_sg({b}.real)", f"_sg({b}.imag)"]
    elif isinstance(v, float):
        cs += [f"_sg({b})"]
    return cs


def spelling_rows():
    out = []
    pairs = spelling_pairs()
    per = 6
    for r in range(0, len(pairs), per):
        setup = SETUP + "import math\ndef _sg(x):\n    return math.copysign(1, x)\n"
        cs = []
        for i, (ea, eb) in enumerate(pairs[r:r + per]):
            setup += f"a{i} = {ea}\nb{i} = {eb}\ndef f{i}():\n    return {eb}\n"
            cs += _spell_cells(i, ea, eb)
        out.append((f"dunder_spell_{r // per}_0", setup, "[" + ", ".join(f"_c(lambda: {c})" for c in cs) + "]"))
    return out


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def builtin_classes():
    """The builtin classes a program can name: the rows of the runtime's generated dunder table."""
    g = _load(REPO / "scripts" / "gen_type_attr_table.py", "_gen_type_attr_table")
    table = g.parse_dunders((REPO / "runtime" / "src" / "runtime.js").read_text(encoding="utf-8"))
    import builtins
    return [n for n in table if not n.startswith("_") and hasattr(builtins, n)] + ["deque", "defaultdict", "Counter", "OrderedDict"]


def refused_names():
    """The dunders the compiler refuses to read (boundary.rs DUNDER_ATTRS): a program holding one is not compiled."""
    src = (REPO / "crates" / "pyths_codegen_js" / "src" / "boundary.rs").read_text(encoding="utf-8")
    m = re.search(r"pub const DUNDER_ATTRS: &\[&str\] = &\[(.*?)\];", src, re.S)
    return set(re.findall(r'"(\w+)"', m.group(1)))


def _dunders(names):
    return sorted(n for n in names if len(n) > 4 and n.startswith("__") and n.endswith("__"))


def receivers():
    """[(key, setup line, receiver expression, the oracle's object, is a class)]"""
    ns = {}
    exec(SETUP, ns)  # the oracle's own objects: the names come from `dir()` of the real receiver
    out = []
    for n in builtin_classes():
        out.append((f"T_{n}", "", n, eval(n, ns), True))
    for n in CLASSES:
        out.append((f"K_{n}", "", n, ns[n], True))
    for k, e in VALUES.items():
        out.append((f"v_{k}", f"r = {e}\n", "r", eval(e, ns), False))
    return out


def cells(R, n, base):
    out = [f"{R}.{n} == {R}.{n}", f"getattr({R}, {n!r}) == {R}.{n}", f"hasattr({R}, {n!r})", f"callable({R}.{n})",
           f"{R}.{n} is None", f"{R}.{n}.__name__", f"{R}.{n}.__qualname__",
           # the value CALLED with no argument: the type of what it answers (never the value: an identity hash or
           # an address is not stable between two runs), or what it raises; and the value itself when it is plain
           # data (a str, a number, None), else its type's name. Both read it inside a thunk: an attribute read
           # written as an ARGUMENT is lowered as a direct member read
           f"_t(lambda: {R}.{n})", f"_val(lambda: {R}.{n})"]
    if base is not None:
        out.append(f"{R}.{n} is {base}.{n}")
    return out


def rows():
    """[(case id, setup, expression)]: one row per (receiver, chunk of names)."""
    bad = refused_names()
    out = []
    for key, pre, R, obj, is_class in receivers():
        names = set(dir(obj))
        base = None
        if is_class:
            names |= set(dir(type(obj)))
            b = obj.__base__
            base = b.__name__ if b is not None and (b.__module__ == "builtins" or b.__name__ in CLASSES) else None
        names = [n for n in _dunders(names) if n not in bad] + ["__nope__"]
        for i in range(0, len(names), CHUNK):
            cs = []
            for n in names[i:i + CHUNK]:
                cs += cells(R, n, base if base is not None and n != "__nope__" else None)
            out.append((f"dunder_{key}_{i // CHUNK}", SETUP + pre, "[" + ", ".join(f"_c(lambda: {c})" for c in cs) + "]"))
    ns = {}
    exec(SETUP, ns)
    for key, lit in LITERALS.items():
        names = [n for n in _dunders(dir(eval(lit, ns))) if n not in bad]
        for i in range(0, len(names), CHUNK * 4):
            # the direct read and `getattr` (two lowerings of one lookup), and the hash a set of the two reads keys on
            cs = [c for n in names[i:i + CHUNK * 4] for c in (
                f"({lit}).{n} == ({lit}).{n}", f"getattr({lit}, {n!r}) == getattr({lit}, {n!r})",
                f"len({{getattr({lit}, {n!r}), getattr({lit}, {n!r})}})")]
            out.append((f"dunder_lit_{key}_{i // (CHUNK * 4)}", SETUP, "[" + ", ".join(f"_c(lambda: {c})" for c in cs) + "]"))
    g = _load(REPO / "scripts" / "gen_type_attr_table.py", "_gen_type_attr_table")
    public = g.parse((REPO / "runtime" / "src" / "runtime.js").read_text(encoding="utf-8"))
    for key, (ea, eb) in PAIRS.items():
        a = eval(ea, ns)
        tn = type(a).__mro__[-2].__name__ if type(a).__module__ != "builtins" and len(type(a).__mro__) > 2 else type(a).__name__
        # the receivers' identity itself, then per dunder: the direct read, `getattr`, and the hash a set keys on
        cs = ["a is b"] + [c for n in _dunders(dir(a)) if n not in bad for c in (
            f"a.{n} == b.{n}", f"getattr(a, {n!r}) == getattr(b, {n!r})", f"len({{getattr(a, {n!r}), getattr(b, {n!r})}})")]
        for n, (kind, _owner) in sorted(public.get(tn, {}).items()):
            if kind == "md":
                cs += [f"a.{n} == b.{n}", f"{tn}.{n}.__get__(a) == {tn}.{n}.__get__(b)"]
        for i in range(0, len(cs), CHUNK * 4):
            out.append((f"dunder_pair_{key}_{i // (CHUNK * 4)}", SETUP + f"a = {ea}\nb = {eb}\n",
                        "[" + ", ".join(f"_c(lambda: {c})" for c in cs[i:i + CHUNK * 4]) + "]"))
    # two neighbours of this mechanism that are wrong on the merge base too (pinned rows, each with its own close):
    # the unbound call of a slot bool inherits from int, and the layout check of a class statement
    out.append(("dunder_sibling_bool_slots_0", SETUP, "[" + ", ".join(
        f"_c(lambda: {c})" for n in ("__and__", "__or__", "__xor__") for a, b in (("True", "False"), ("True", "True"), ("False", "1"))
        for c in (f"bool.{n}({a}, {b})", f"type(bool.{n}({a}, {b})).__name__")) + "]"))
    out += spelling_rows()
    out.append(("dunder_sibling_bases_0", SETUP + "".join(
        f"def mk{i}():\n    class X({b}):\n        pass\n    return [k.__name__ for k in X.__mro__]\n"
        for i, b in enumerate(SIBLING_BASES)), "[" + ", ".join(f"_c(lambda: mk{i}())" for i in range(len(SIBLING_BASES))) + "]"))
    return out


SAME = {"same_as": LANES[0]}  # in the pins file: this lane's pin is exactly the first lane's (stored once)


def load_pins():
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    for p in pins.values():
        for lane in list(p):
            if p[lane] == SAME:
                p[lane] = p[LANES[0]]
    return pins


def cases():
    pins = load_pins() if not BOOTSTRAP else {}
    for cid, setup, expr in rows():
        # one program per receiver: a receiver the compiler refuses takes no other receiver's rows with it
        yield diffkit.case(cid, expr, setup=setup, lanes=LANES, group=cid.rsplit("_", 1)[0], label=cid,
                           pins=pins.get(cid, {}))
