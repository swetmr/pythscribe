"""609c generators (spec 15-10-26-lib-builtin-subclass, validation.md V1 / V9 + the C-S SPOTs).

V1  the GENERATED differential: base in the 11 subclassable bases x a subclass with no override and
    one per protocol dunder / method overridden x every operation of the axis list (operators incl.
    reflected and in-place, builtin functions, the base's methods from CPython's `dir(B)`, iteration,
    unpacking, subscription and slicing, containment, truthiness, repr/str/format/f-strings,
    sorted/min/max, json.dumps, copy.copy/deepcopy). Each row prints `id: <repr of result>
    <type name>` (or `id: !<ExcType>: <message>`). A no-override row has a PLAIN TWIN (`id~p`): the
    same operation on the equal base value, in the same program (R10: plain rows run in a program
    that also defines subclasses), so a row is scored against CPython AND a plain-value gap that is
    not this spec's class is told apart (test_609c_differential._row_ok).
V9  the key-authority PBT (I10): generated key pairs over the key kinds x dict/set operations.
SPOT the C-S1 .. C-S20 witnesses (validation.md), one program.

Every program is deterministic (no salted hash values are printed: `hash(x) == hash(y)` only).
"""
from __future__ import annotations

import random

BASES = ["list", "tuple", "dict", "str", "int", "float", "set", "frozenset", "bytes", "bytearray",
         "complex"]

# a constructor argument per base and an equal plain value
SAMPLE = {
    "list": ("[3, 1, 2]", "[3, 1, 2]"),
    "tuple": ("(3, 1, 2)", "(3, 1, 2)"),
    "dict": ("{'a': 1, 'b': 2}", "{'a': 1, 'b': 2}"),
    "str": ("'hello'", "'hello'"),
    "int": ("5", "5"),
    "float": ("2.5", "2.5"),
    # small ints in ascending order: CPython's hash order and PythScribe's insertion order agree
    # (set iteration order is a documented, value-independent difference, not this spec's class)
    "set": ("{1, 2, 3}", "{1, 2, 3}"),
    "frozenset": ("{1, 2, 3}", "frozenset({1, 2, 3})"),
    "bytes": ("b'abc'", "b'abc'"),
    "bytearray": ("b'abc'", "bytearray(b'abc')"),
    "complex": ("1+2j", "(1+2j)"),
}
# a second operand of the same kind
OTHER = {
    "list": "[9]", "tuple": "(9,)", "dict": "{'z': 9}", "str": "'xy'", "int": "3", "float": "0.5",
    "set": "{9}", "frozenset": "frozenset({9})", "bytes": "b'xy'", "bytearray": "bytearray(b'xy')",
    "complex": "2j",
}
ITERABLE = {"list", "tuple", "dict", "str", "set", "frozenset", "bytes", "bytearray"}
HASHABLE = {"tuple", "str", "int", "float", "frozenset", "bytes", "complex"}
SEQUENCE = {"list", "tuple", "str", "bytes", "bytearray"}
NUMERIC = {"int", "float", "complex"}
MUTABLE_SEQ = {"list", "bytearray"}
JSONABLE = {"list", "tuple", "dict", "str", "int", "float"}
ORDERED = {"list", "tuple", "str", "int", "float", "bytes", "bytearray", "set", "frozenset"}

# method calls per base with arguments (CPython's dir(B) minus dunders; arguments chosen so the
# call succeeds on the sample; every method of the base appears)
METHODS = {
    "list": ["append(4)", "extend([5])", "insert(0, 7)", "pop()", "remove(1)", "index(2)", "count(3)",
             "sort()", "reverse()", "copy()", "clear()"],
    "tuple": ["index(2)", "count(3)"],
    "dict": ["get('a')", "keys()", "values()", "items()", "pop('a')", "popitem()", "setdefault('c', 3)",
             "update({'d': 4})", "copy()", "clear()", "fromkeys(['q'])"],
    "str": ["upper()", "lower()", "capitalize()", "casefold()", "center(9, '*')", "count('l')",
            "encode()", "endswith('o')", "expandtabs()", "find('l')", "format()", "format_map({})",
            "index('e')", "isalnum()", "isalpha()", "isascii()", "isdecimal()", "isdigit()",
            "isidentifier()", "islower()", "isnumeric()", "isprintable()", "isspace()", "istitle()",
            "isupper()", "join(['a', 'b'])", "ljust(8)", "lstrip('h')", "partition('l')",
            "removeprefix('he')", "removesuffix('lo')", "replace('l', 'L')", "rfind('l')",
            "rindex('l')", "rjust(8)", "rpartition('l')", "rsplit('l')", "rstrip('o')", "split('l')",
            "splitlines()", "startswith('h')", "strip('h')", "swapcase()", "title()",
            "translate({104: 72})", "zfill(8)", "maketrans('a', 'b')"],
    "int": ["bit_length()", "bit_count()", "conjugate()", "to_bytes(2, 'big')", "as_integer_ratio()",
            "is_integer()", "real", "imag", "numerator", "denominator"],
    "float": ["is_integer()", "conjugate()", "as_integer_ratio()", "hex()", "real", "imag"],
    "set": ["add(4)", "discard(1)", "remove(2)", "pop()", "copy()", "union({7})", "intersection({1, 2})",
            "difference({1})", "symmetric_difference({1, 9})", "issubset({1, 2, 3, 4})",
            "issuperset({1})", "isdisjoint({8})", "update({5})", "intersection_update({1, 2, 3})",
            "difference_update({3})", "symmetric_difference_update({6})", "clear()"],
    "frozenset": ["copy()", "union({7})", "intersection({1, 2})", "difference({1})",
                  "symmetric_difference({1, 9})", "issubset({1, 2, 3, 4})", "issuperset({1})",
                  "isdisjoint({8})"],
    "bytes": ["upper()", "decode()", "hex()", "count(b'a')", "find(b'b')", "index(b'c')", "split(b'b')",
              "join([b'x', b'y'])", "replace(b'a', b'z')", "startswith(b'a')", "strip(b'a')",
              "partition(b'b')", "center(7)", "isalpha()", "title()", "zfill(5)"],
    "bytearray": ["append(100)", "extend(b'de')", "pop()", "insert(0, 65)", "remove(98)", "reverse()",
                  "copy()", "upper()", "decode()", "hex()", "find(b'b')", "split(b'b')", "clear()"],
    "complex": ["conjugate()", "real", "imag"],
}

# operations per base: (label, expression over x / p / o) — `x` the subclass instance, `p` the equal
# plain value, `o` a second operand
def operations(base: str) -> list[tuple[str, str]]:
    ops = [
        ("type_is_X", "type(x) is X"),
        ("type_name", "type(x).__name__"),
        ("isinstance", f"isinstance(x, {base})"),
        ("issubclass", f"issubclass(X, {base})"),
        ("eq_plain", "x == p"),
        ("eq_plain_r", "p == x"),
        ("ne_plain", "x != p"),
        ("repr", "repr(x)"),
        ("str", "str(x)"),
        ("fstr", "f'{x}'"),
        ("format", "format(x)"),
        ("bool", "bool(x)"),
        ("not", "not x"),
        ("if", "'T' if x else 'F'"),
        ("copy", "(copy.copy(x), type(copy.copy(x)).__name__)"),
        ("deepcopy", "(copy.deepcopy(x), type(copy.deepcopy(x)).__name__)"),
    ]
    if base in ITERABLE:
        ops += [
            ("len", "len(x)"),
            ("list", "list(x)"),
            ("tuple", "tuple(x)"),
            ("comp", "[e for e in x]"),
            ("for", "_for(x)"),
            ("sorted", "sorted(x)"),
            ("star", "[*x]"),
            ("unpack", "_unpack(x)"),
            ("call_star", "_args(*x)"),
            ("in_first", "_first(p) in x"),
            ("not_in", "'zz9' not in x" if base in ("str",) else "999 not in x" if base not in ("bytes", "bytearray") else "b'zz' not in x"),
            ("iter_next", "next(iter(x))"),
            ("enumerate", "list(enumerate(x))"),
            ("zip", "list(zip(x, x))"),
            ("any_all", "(any(x), all(x))"),
            ("set_of", "sorted(set(x)) if not isinstance(_first(p), (list, dict)) else 0"),
        ]
        if base not in ("dict", "str", "bytes", "bytearray"):
            ops += [("min", "min(x)"), ("max", "max(x)"), ("sum", "sum(x)")]
    if base in SEQUENCE:
        ops += [
            ("idx0", "x[0]"),
            ("idx_neg", "x[-1]"),
            ("slice", "(x[0:2], type(x[0:2]).__name__)"),
            ("slice_step", "x[::-1]"),
            ("add", f"(x + {OTHER[base]}, type(x + {OTHER[base]}).__name__)"),
            ("radd", f"({OTHER[base]} + x, type({OTHER[base]} + x).__name__)"),
            ("mul", "(x * 2, type(x * 2).__name__)"),
            ("rmul", "(2 * x, type(2 * x).__name__)"),
            ("lt", f"x < {OTHER[base]}"),
            ("gt_plain", "x > p"),
            ("iadd", f"_iadd(x, {OTHER[base]})"),
            ("imul", "_imul(x, 2)"),
        ]
    if base == "dict":
        ops += [
            ("getitem", "x['a']"),
            ("getitem_miss", "x['zz']"),
            ("contains_key", "'a' in x"),
            ("or", "(x | {'q': 0}, type(x | {'q': 0}).__name__)"),
            ("ror", "({'q': 0} | x, type({'q': 0} | x).__name__)"),
            ("kw", "_kw(**x)"),
            ("dict_of", "dict(x)"),
            ("json", "json.dumps(x)"),
            ("items_list", "list(x.items())"),
        ]
    if base in ("set", "frozenset"):
        ops += [
            ("or", "(sorted(x | {9}), type(x | {9}).__name__)"),
            ("and", "(sorted(x & {1, 9}), type(x & {1, 9}).__name__)"),
            ("sub", "(sorted(x - {1}), type(x - {1}).__name__)"),
            ("xor", "(sorted(x ^ {1, 9}), type(x ^ {1, 9}).__name__)"),
            ("le", "x <= {1, 2, 3, 4}"),
            ("ror", "(sorted({9} | x), type({9} | x).__name__)"),
        ]
    if base in NUMERIC:
        ops += [
            ("add", f"(x + {OTHER[base]}, type(x + {OTHER[base]}).__name__)"),
            ("radd", f"({OTHER[base]} + x, type({OTHER[base]} + x).__name__)"),
            ("sub", "(x - 1, type(x - 1).__name__)"),
            ("rsub", "(10 - x, type(10 - x).__name__)"),
            ("mul", "(x * 2, type(x * 2).__name__)"),
            ("truediv", "x / 2"),
            ("pow", "x ** 2"),
            ("neg", "(-x, type(-x).__name__)"),
            ("pos", "(+x, type(+x).__name__)"),
            ("abs", "(abs(x), type(abs(x)).__name__)"),
            ("iadd", "_iadd(x, 1)"),
            ("eq_num", "x == 5" if base == "int" else "x == 2.5" if base == "float" else "x == 1+2j"),
            ("hash_eq_plain", "hash(x) == hash(p)"),
            ("dict_key", "{x: 'k'}[p]"),
            ("set_member", "p in {x}"),
        ]
        if base != "complex":
            ops += [
                ("floordiv", "(x // 2, type(x // 2).__name__)"),
                ("mod", "(x % 2, type(x % 2).__name__)"),
                ("lt", "x < 3"),
                ("round", "(round(x), type(round(x)).__name__)"),
                ("int_of", "(int(x), type(int(x)).__name__)"),
                ("float_of", "(float(x), type(float(x)).__name__)"),
                ("divmod", "divmod(x, 2)"),
                ("json", "json.dumps(x)"),
                ("fmt_spec", "format(x, '>8')"),
                ("fstr_spec", "f'{x:+}'"),
                ("max_plain", "max(x, 0)"),
                ("sorted_mix", "sorted([x, 1, 3])"),
            ]
        if base == "int":
            ops += [
                ("index_list", "[10, 20, 30, 40, 50, 60][x]"),
                ("slice_bound", "[0, 1, 2, 3, 4, 5, 6][1:x]"),
                ("range", "list(range(x))"),
                ("str_mul", "'ab' * x"),
                ("bin", "bin(x)"),
                ("hex", "hex(x)"),
                ("and", "(x & 3, type(x & 3).__name__)"),
                ("lshift", "x << 2"),
                ("chr", "chr(x + 60)"),
            ]
    if base == "str":
        ops += [
            ("join_of", "'-'.join([x, x])"),
            ("join_type", "type(''.join([x])).__name__"),
            ("in_str", "'ell' in x"),
            ("str_in", "x in 'say hello'"),
            ("pct", "'%s|%r' % (x, x)"),
            ("pct_self", "x % ()"),
            ("upper_type", "type(x.upper()).__name__"),
            ("hash_eq_plain", "hash(x) == hash(p)"),
            ("dict_key", "{x: 'k'}[p]"),
            ("dict_key_r", "{p: 'k'}[x]"),
            ("set_member", "p in {x}"),
            ("json", "json.dumps(x)"),
            # (the subclass is named directly: calling a class through `type(x)(...)` is a separate,
            # loud gap -- a JS class needs `new` -- recorded in the v0.2.11 backlog)
            ("int_of", "int(X('42') if type(x) is X else '42')"),
            ("float_of", "float(X('2.5') if type(x) is X else '2.5')"),
            ("ord", "ord(x[0])"),
            ("sorted_mix", "sorted([x, 'abc', 'zzz'])"),
            ("cmp", "x < 'help'"),
            ("fmt_spec", "format(x, '>8')"),
            ("concat_plain", "x + p"),
        ]
    if base in ("tuple", "frozenset", "bytes"):
        ops += [("hash_eq_plain", "hash(x) == hash(p)"), ("dict_key", "{x: 'k'}[p]"),
                ("set_member", "p in {x}")]
    if base in ("list", "tuple"):
        ops += [("json", "json.dumps(x)")]
    if base in MUTABLE_SEQ:
        ops += [("setitem", "_setitem(x, 0, 65)"), ("delitem", "_delitem(x, 0)")]
    if base == "dict":
        ops += [("setitem", "_setitem(x, 'n', 5)"), ("delitem", "_delitem(x, 'a')")]
    if base in ("list", "dict", "set", "bytearray"):
        ops += [("unhashable", "hash(x)")]
    for m in METHODS[base]:
        attr = m.split("(")[0]
        if base == "dict" and m in ("keys()", "values()", "items()"):
            # a dict view is consumed in the expression that makes it: a view kept beyond it (bound,
            # returned from a lambda) is the LINC refusal `LINC:T:dict_keys.*#escape` (main, linc)
            ops.append((f"m_{attr}", f"(repr(x.{m}), type(x.{m}).__name__, x)"))
        elif "(" in m:
            ops.append((f"m_{attr}", f"_meth(x, '{attr}', lambda v: v.{m})"))
        else:
            ops.append((f"a_{attr}", f"(x.{m}, type(x.{m}).__name__)"))
    return ops


# the dunder / method overrides per base: (name, def-body returning a MARKER)
def overrides(base: str) -> list[tuple[str, str]]:
    out = [("__repr__", "def __repr__(self):\n        return 'R!'"),
           ("__str__", "def __str__(self):\n        return 'S!'"),
           ("__eq__", "def __eq__(self, o):\n        return 'EQ!'"),
           ("__ne__", "def __ne__(self, o):\n        return 'NE!'"),
           ("__bool__", "def __bool__(self):\n        return False"),
           ("__format__", "def __format__(self, spec):\n        return 'F!' + spec"),
           ("__hash__", "def __hash__(self):\n        return 42\n    def __eq__(self, o):\n        return True")]
    if base in ITERABLE:
        out += [("__len__", "def __len__(self):\n        return 7"),
                ("__iter__", "def __iter__(self):\n        return iter(['IT'])"),
                ("__contains__", "def __contains__(self, k):\n        return 'IN!'")]
    if base in SEQUENCE or base == "dict":
        out += [("__getitem__", "def __getitem__(self, i):\n        return 'GI!'")]
    if base in SEQUENCE or base in NUMERIC or base in ("set", "frozenset", "dict"):
        out += [("__add__", "def __add__(self, o):\n        return 'ADD!'"),
                ("__radd__", "def __radd__(self, o):\n        return 'RADD!'"),
                ("__mul__", "def __mul__(self, o):\n        return 'MUL!'"),
                ("__lt__", "def __lt__(self, o):\n        return 'LT!'"),
                ("__iadd__", "def __iadd__(self, o):\n        return 'IADD!'")]
    if base in NUMERIC:
        out += [("__neg__", "def __neg__(self):\n        return 'NEG!'"),
                ("__abs__", "def __abs__(self):\n        return 'ABS!'"),
                ("__sub__", "def __sub__(self, o):\n        return 'SUB!'"),
                ("__rsub__", "def __rsub__(self, o):\n        return 'RSUB!'")]
    if base == "int":
        out += [("__index__", "def __index__(self):\n        return 2"),
                ("__int__", "def __int__(self):\n        return 9"),
                ("__float__", "def __float__(self):\n        return 9.5")]
    if base in MUTABLE_SEQ or base == "dict":
        out += [("__setitem__", "def __setitem__(self, k, v):\n        print('SI!', k, v)"),
                ("__delitem__", "def __delitem__(self, k):\n        print('DI!', k)")]
    if base == "dict":
        out += [("__missing__", "def __missing__(self, k):\n        return 'MISS!'")]
    # one plain method override per base (a method twin must call it)
    first = METHODS[base][0].split("(")[0]
    if "(" in METHODS[base][0]:
        out.append((f"m_{first}", f"def {first}(self, *a):\n        return 'METH!'"))
    return out


PRELUDE = '''import copy, json
def _k(f):
    try:
        r = f()
        return repr(r) + ' ' + type(r).__name__
    except BaseException as e:
        m = str(e)
        if ' at 0x' in m:
            m = m[:m.index(' at 0x')] + '>'
        return '!' + type(e).__name__ + ': ' + m
def _del(d, k):
    del d[k]
    return len(d)
def _for(x):
    out = []
    for e in x:
        out.append(e)
    return out
def _unpack(x):
    a, *b = x
    return (a, b)
def _args(*a):
    return a
def _kw(**k):
    return sorted(k.items())
def _first(v):
    for e in v:
        return e
def _iadd(x, o):
    y = x
    y += o
    return (y, type(y).__name__, y is x)
def _imul(x, n):
    y = x
    y *= n
    return (y, type(y).__name__, y is x)
def _setitem(x, k, v):
    x[k] = v
    return x
def _delitem(x, k):
    del x[k]
    return x
def _meth(x, name, call):
    r = call(x)
    return (r, type(r).__name__, x)
'''


def v1_program(base: str, override: tuple[str, str] | None) -> str:
    """One V1 program: base x (no override | one override) x every operation of the base."""
    arg, plain = SAMPLE[base]
    body = override[1] if override else "pass"
    lines = [PRELUDE, f"class X({base}):\n    {body}\n"]
    ops = operations(base)
    for label, expr in ops:
        # each row builds FRESH values (mutating methods must not leak into the next row)
        lines.append(f"x = X({arg}); p = {plain}")
        lines.append(f"print({label!r} + ': ' + _k(lambda: {expr}))")
        # the plain twin: the same operation on the equal base value (`x` rebound to it) -- it
        # tells a plain-value gap (not this spec's class) from a subclass divergence
        lines.append(f"x = {plain}; p = {plain}")
        lines.append(f"print({label + '~p'!r} + ': ' + _k(lambda: {expr}))")
    return "\n".join(lines) + "\n"


def v1_programs() -> dict[str, str]:
    out = {}
    for b in BASES:
        out[f"v1_{b}_plain"] = v1_program(b, None)
        for name, body in overrides(b):
            out[f"v1_{b}_{name.strip('_')}"] = v1_program(b, (name, body))
    return out


# ---- V9: the key authority (I10) --------------------------------------------------------------
KEY_KINDS = {
    "s": ("'a'", "exact str"),
    "i": ("1", "exact int"),
    "f": ("1.0", "exact float"),
    "b": ("True", "exact bool"),
    "t": ("(1, 'a')", "exact tuple"),
    "fs": ("frozenset({1})", "exact frozenset"),
    "S0": ("S0('a')", "str box, no override"),
    "I0": ("I0(1)", "int box, no override"),
    "F0": ("F0(1.0)", "float box, no override"),
    "T0": ("T0((1, 'a'))", "tuple subclass, no override"),
    "Sh": ("Sh('a')", "str box: __hash__ = str.__hash__ + custom __eq__ accepting str"),
    "Sr": ("Sr('a')", "str box: __hash__ = str.__hash__ + custom __eq__ rejecting str"),
    "Sc": ("Sc('a')", "str box: custom __hash__ -> 1 + __eq__ (isinstance S)"),
    "Se": ("Se('a')", "str box: __eq__ only (unhashable)"),
    "P": ("P(1)", "plain class: __hash__ by value + value __eq__"),
    "Pn": ("Pn()", "plain class: neither (identity)"),
    "Pe": ("Pe()", "plain class: __eq__ only (unhashable)"),
    "K1": ("K1()", "plain class: __hash__ -> 1, __eq__ accepts 1"),
}
V9_CLASSES = '''class S0(str):
    pass
class I0(int):
    pass
class F0(float):
    pass
class T0(tuple):
    pass
class Sh(str):
    __hash__ = str.__hash__
    def __eq__(self, o):
        return str.__eq__(self, o)
class Sr(str):
    __hash__ = str.__hash__
    def __eq__(self, o):
        return isinstance(o, Sr)
class Sc(str):
    def __hash__(self):
        return 1
    def __eq__(self, o):
        return isinstance(o, Sc)
class Se(str):
    def __eq__(self, o):
        return True
class P:
    def __init__(self, v):
        self.v = v
    def __hash__(self):
        return hash(self.v)
    def __eq__(self, o):
        return isinstance(o, P) and o.v == self.v
class Pn:
    pass
class Pe:
    def __eq__(self, o):
        return True
class K1:
    def __hash__(self):
        return 1
    def __eq__(self, o):
        return o == 1 or isinstance(o, K1)
_PN = Pn()
def _kind(k):
    return {'Pn': lambda: _PN}.get(k, lambda: None)()
'''
V9_PLAIN = {"s", "i", "f", "b", "t", "fs", "P", "Pn", "Pe", "K1"}


def v9_program(seed: int, n: int, plain_only: bool = False) -> str:
    rnd = random.Random(seed)
    kinds = sorted(V9_PLAIN) if plain_only else sorted(KEY_KINDS)
    classes = V9_CLASSES
    if plain_only:
        # no builtin subclass in the program (main refuses one): the plain-class definitions only
        classes = classes[classes.index("class P:"):]
    lines = [PRELUDE, classes]
    for i in range(n):
        a = rnd.choice(kinds)
        b = rnd.choice(kinds)
        ea = "_PN" if a == "Pn" else KEY_KINDS[a][0]
        eb = "_PN" if b == "Pn" else KEY_KINDS[b][0]
        op = rnd.choice(["dict2", "lookup", "in", "set2", "setin", "del", "hash_eq", "first_key"])
        rid = f"k{i}_{a}_{b}_{op}"
        if op == "dict2":
            e = f"(lambda d: (len(d), sorted(map(repr, d.values()))))({{{ea}: 1, {eb}: 2}})"
        elif op == "lookup":
            e = f"{{{ea}: 'x'}}[{eb}]"
        elif op == "in":
            e = f"{eb} in {{{ea}: 0}}"
        elif op == "set2":
            e = f"len({{{ea}, {eb}}})"
        elif op == "setin":
            e = f"{eb} in {{{ea}}}"
        elif op == "del":
            e = f"_del({{{ea}: 0}}, {eb})"
        elif op == "hash_eq":
            e = f"({ea} == {eb}, hash({ea}) == hash({eb}) if {ea} == {eb} else None)"
        else:
            e = f"(lambda d: (type(list(d)[0]).__name__, len(d)))({{{ea}: 1, {eb}: 2}})"
        lines.append(f"print({rid!r} + ': ' + _k(lambda: {e}))")
    # the named rows (validation.md V9 + test obligations)
    named = [
        ("cs4", "(lambda d: (d['a'], 'a' in {S0('a')}, type(list(d)[0]).__name__))({S0('a'): 1})"),
        ("cs8", "hash(Se('a'))"),
        ("cs16", "(lambda d: (len(d), d[Sc('a')]))({Sc('a'): 1, 'a': 2})"),
        ("cs17", "(P(1) in {P(1): 'a'}, len({P(1), P(1)}))"),
        ("cross_arm", "{1: 'x'}[K1()]"),
        ("cross_arm_rev", "{K1(): 'k'}[1]"),
        ("cross_arm_store", "(lambda d: (len(_setitem(d, 1, 'one')), list(d.values()), type(list(d)[0]).__name__))({K1(): 'k'})"),
        ("cross_arm_store2", "(lambda d: (len(_setitem(d, K1(), 'y')), list(d.values()), type(list(d)[0]).__name__))({1: 'x'})"),
        ("arm3_accept", "len({Sh('a'): 1, 'a': 2})"),
        ("arm3_reject", "len({Sr('a'): 1, 'a': 2})"),
        ("first_inserted", "(lambda d: (type(list(d)[0]).__name__, d['a']))({S0('a'): 1, 'a': 2})"),
        ("first_inserted_r", "(lambda d: type(list(d)[0]).__name__)({'a': 1, S0('a'): 2})"),
        ("int_float_fold", "len({I0(1): 1, 1.0: 2, True: 3})"),
        ("hash_int", "(hash(I0(-1)), hash(-1), hash(I0(2**61)) == hash(2**61))"),
        ("hash_float", "(hash(F0(1.5)) == hash(1.5), hash(F0(2.0)) == hash(2))"),
        ("plain_unhashable", "hash(Pe())"),
        ("inherited_hash_none", "hash(type('Q', (Pe,), {})())" if False else "0"),
    ]
    for rid, e in named:
        if plain_only and any(t in e for t in ("S0", "I0", "F0", "T0", "Sh", "Sr", "Sc", "Se")):
            continue
        lines.append(f"print({rid!r} + ': ' + _k(lambda: {e}))")
    return "\n".join(lines) + "\n"


# ---- the C-S SPOT witnesses (validation.md) ---------------------------------------------------
SPOTS: dict[str, str] = {
    "C-S1": "class L(list):\n    pass\nx = L([1, 2])\nprint(len(x), x[0], isinstance(x, list), x + [3], type(x + [3]).__name__)\n",
    "C-S2": "class L(list):\n    def __len__(self):\n        return 7\nprint(len(L()), bool(L()))\n",
    "C-S3": "class L(list):\n    def __iter__(self):\n        return iter([9])\nprint([e for e in L([1])], list(L([1])))\n",
    "C-S4": "class S(str):\n    pass\nd = {S('a'): 1}\nprint(d['a'], 'a' in {S('a')}, type(list(d)[0]).__name__, S('ab').upper(), type(S('a').upper()).__name__)\n",
    "C-S5": "class B(int):\n    pass\nprint(not B(), True if B() else False, B(3) + 1, type(B(3) + 1).__name__, [0, 1][B(1)])\n",
    "C-S6": "class S(str):\n    def __new__(cls, v=''):\n        return str.__new__(cls, str(v).upper())\nprint(S(1), S('x'), type(S('x')).__name__)\n",
    "C-S7": "class R(list):\n    def __radd__(self, o):\n        return 'radd'\nprint([1] + R())\n",
    "C-S8": "class E(str):\n    def __eq__(self, o):\n        return True\ntry:\n    hash(E('a'))\nexcept TypeError:\n    print('unhashable')\n",
    "C-S9": ("for mk in ('bool', 'ld', 'is'):\n    try:\n        if mk == 'bool':\n            class X(bool):\n                pass\n"
             "        elif mk == 'ld':\n            class A(list, dict):\n                pass\n        else:\n"
             "            class Y(int, str):\n                pass\n    except TypeError as e:\n        print(e)\n"),
    "C-S10": "class D(dict):\n    def __missing__(self, k):\n        return k * 2\nprint(D()[3], D(a=1))\n",
    "C-S11": "class L(list):\n    pass\na = L([1])\na.attr = 'x'\nprint(a, len(a), a == [1], a.attr)\n",
    "C-S12": "class L(list):\n    def __len__(self):\n        return 7\ndef ln(xs: list) -> int:\n    return len(xs)\nprint(ln(L([1])))\n",
    "C-S13": ("class S(str):\n    def __eq__(self, o):\n        return True\n    __hash__ = str.__hash__\n"
              "def eq(a: str, b: str) -> bool:\n    return a == b\nprint(eq(S('a'), 'b'), eq('b', S('a')))\n"),
    "C-S14": "class B(int):\n    def __add__(self, o):\n        return 99\ndef add(a: int, b: int) -> int:\n    return a + b\nprint(add(B(1), 2))\n",
    "C-S15": "class D(dict):\n    pass\nd = D(a=1)\nd.attr = 9\nprint(isinstance(d, dict), len(d), d, d.attr)\n",
    "C-S16": ("class S(str):\n    def __hash__(self):\n        return 1\n    def __eq__(self, o):\n        return isinstance(o, S)\n"
              "d = {S('a'): 1, 'a': 2}\nprint(len(d), d[S('a')])\n"),
    "C-S17": ("class P:\n    def __init__(self, v):\n        self.v = v\n    def __hash__(self):\n        return self.v\n"
              "    def __eq__(self, o):\n        return isinstance(o, P) and o.v == self.v\nd = {P(1): 'a'}\nprint(P(1) in d, len({P(1), P(1)}))\n"),
    "C-S18": ("class F(float):\n    def __add__(self, o):\n        return -1.0\ndef fadd(a: float, b: float) -> float:\n    return a + b\n"
              "print(fadd(F(2.0), 1.0), F(2.0) + 1, repr(F(2.0)), int(F(2.9)))\n"),
    "C-S19": "from collections import OrderedDict\nclass C(OrderedDict):\n    def __len__(self):\n        return 99\nprint(len(C(a=1)))\n",
    "C-S20": ("from collections import namedtuple\nclass P(namedtuple('P', 'x y')):\n    def __len__(self):\n        return 7\n"
              "def ln(t: tuple) -> int:\n    return len(t)\nprint(ln(P(1, 2)))\n"),
}
STRUCTURAL_SPOTS = ["C-S1", "C-S2", "C-S3", "C-S7", "C-S10", "C-S11", "C-S12", "C-S15", "C-S19", "C-S20"]
# C-S9 needs `class X(int, str)` (a primitive base); C-S17 is the I10 key authority (plain classes)
PRIMITIVE_SPOTS = ["C-S4", "C-S5", "C-S6", "C-S8", "C-S9", "C-S13", "C-S14", "C-S16", "C-S17", "C-S18"]


# ---- V2: construction (I3) -------------------------------------------------------------------
V2_REFUSED = ["bool", "type(None)", "range", "slice", "type(lambda: 0)"]  # type([].append): the bound-builtin type name is a v0.2.11 backlog row
V2_CONFLICTS = ["list, dict", "tuple, list", "dict, set", "bytes, bytearray", "list, bytes", "type, tuple"]


def v2_program(base: str) -> str:
    arg, plain = SAMPLE[base]
    rows = [PRELUDE]
    mut = base in ("list", "dict", "set", "bytearray")
    rows.append(f"class A({base}):\n    pass\n")
    rows.append(f"class WithInit({base}):\n    def __init__(self, *a, **k):\n        self.seen = (a, sorted(k.items()))\n")
    if mut:
        rows.append(f"class SuperInit({base}):\n    def __init__(self, *a, **k):\n        super().__init__(*a, **k)\n        self.tag = 1\n")
        rows.append(f"class UnboundInit({base}):\n    def __init__(self, *a):\n        {base}.__init__(self, *a)\n")
    rows.append("class Mixin:\n    def who(self):\n        return 'mixin'\n    def __init__(self, *a, **k):\n        self.mixed = len(a)\n")
    rows.append(f"class MB(Mixin, {base}):\n    pass\n")
    rows.append(f"class BM({base}, Mixin):\n    pass\n")
    calls = [("noarg", "A()"), ("pos", f"A({arg})"), ("withinit", f"(WithInit({arg}), WithInit({arg}).seen)"),
             ("mb", f"(MB({arg}), MB({arg}).who(), getattr(MB({arg}), 'mixed', None))"),
             ("bm", f"(BM({arg}), BM({arg}).who(), getattr(BM({arg}), 'mixed', None))"),
             ("mro", "[c.__name__ for c in MB.__mro__]"), ("mro2", "[c.__name__ for c in BM.__mro__]"),
             ("bases", "[c.__name__ for c in A.__bases__]"), ("toomany", f"A({arg}, {arg})"),
             ("isinst", f"(isinstance(A(), {base}), issubclass(MB, {base}), issubclass(A, Mixin), isinstance(MB(), Mixin))")]
    if mut:
        calls += [("superinit", f"(SuperInit({arg}), SuperInit({arg}).tag)"), ("unbound", f"UnboundInit({arg})")]
    if base == "dict":
        calls += [("kw", "A(a=1, b=2)"), ("kwpos", "A([('a', 1)], b=2)"), ("superkw", "SuperInit([('x', 1)], y=2)"),
                  ("kwinit", "WithInit(a=1).seen")]
    if base in ("list", "tuple", "set", "frozenset"):
        calls += [("int_arg", "A(3)"), ("gen", "A(v for v in [1, 2])")]
    for label, e in calls:
        rows.append(f"print({label!r} + ': ' + _k(lambda: {e}))")
    return "\n".join(rows) + "\n"


def v2_refusals_program() -> str:
    rows = [PRELUDE]
    for i, b in enumerate(V2_REFUSED):
        rows.append(f"try:\n    class R{i}({b}):\n        pass\n    print('admitted {i}')\nexcept TypeError as e:\n    print('{i}:', e)\n")
    for i, b in enumerate(V2_CONFLICTS):
        rows.append(f"try:\n    class C{i}({b}):\n        pass\n    print('admitted c{i}')\nexcept TypeError as e:\n    print('c{i}:', e)\n")
    return "\n".join(rows) + "\n"


# ---- V6: instance attributes are metadata, never contents (I5) ------------------------------
def v6_program(base: str) -> str:
    arg, plain = SAMPLE[base]
    rows = [PRELUDE, f"class A({base}):\n    pass\n", f"x = A({arg})\nx.attr = 'meta'\nx.n = 7\n"]
    ops = [("len", "len(x)" if base in ITERABLE else "0"), ("repr", "repr(x)"), ("eq", "x == p"),
           ("list", "list(x)" if base in ITERABLE else "0"),
           ("json", "json.dumps(x)" if base in JSONABLE else "0"),
           ("copy", "(copy.copy(x), copy.copy(x).attr, copy.deepcopy(x).n)"),
           ("attr", "(x.attr, x.n)")]
    if base == "dict":
        ops += [("kw", "_kw(**x)"), ("items", "sorted(x.items())"), ("nonstr", "_setitem(x, 5, 'five')"),
                ("after_update", "(x.update({'z': 0}), len(x), x.attr)")]
    if base == "list":
        ops += [("star", "[*x]"), ("after_extend", "(x.extend([8]), len(x), x.attr)"),
                ("after_clear", "(x.clear(), len(x), x.attr)")]
    if base in ("set", "bytearray"):
        ops += [("after_clear", "(x.clear(), len(x), x.attr)")]
    rows.append(f"p = {plain}")
    for label, e in ops:
        rows.append(f"print({label!r} + ': ' + _k(lambda: {e}))")
    return "\n".join(rows) + "\n"


STRUCTURAL = ["list", "tuple", "dict", "set", "frozenset", "bytes", "bytearray", "complex"]


PRIMITIVE = ["str", "int", "float"]

# I1 for the str sinks that read an ARGUMENT's data (a str subclass instance passed to a plain
# str's methods, `in`, ord, bytes, join, maketrans, translate, sorting, comparisons)
# I1 for the int / float sinks that read an ARGUMENT's value (indices, slices, counts, %-format,
# ternary pow, bytes(n), math, round's ndigits, sorting / hashing across int and float)
# I10 arm 4 (validation.md test obligations): @dataclass keys (eq=True unhashable, frozen hashes by
# its fields, eq=False identity) and an inherited `__hash__ = None`
DATACLASS_KEYS_PROGRAM = "from dataclasses import dataclass\n@dataclass\nclass P:\n    x: int\n@dataclass(frozen=True)\nclass F:\n    x: int\n@dataclass(eq=False)\nclass N:\n    x: int\ndef t(f):\n    try:\n        print(f())\n    except TypeError as e:\n        print('TypeError', e)\nt(lambda: {P(1): 1})\nt(lambda: {P(1)})\nt(lambda: hash(P(1)))\nt(lambda: (len({F(1), F(1), F(2)}), {F(1): 'a'}[F(1)], hash(F(1)) == hash(F(1))))\nt(lambda: (len({N(1), N(1)}), N(1) in {N(1)}))\nclass E:\n    def __eq__(self, o):\n        return True\nclass E2(E):\n    pass\nt(lambda: hash(E2()))\nt(lambda: {E2(): 1})\nclass H:\n    def __eq__(self, o):\n        return True\n    __hash__ = None\nt(lambda: {H()})\n"
NUM_ARGS_PROGRAM = "class I(int):\n    pass\nclass F(float):\n    pass\ndef t(f):\n    try:\n        r = f()\n        print(repr(r), type(r).__name__)\n    except Exception as e:\n        print('!', type(e).__name__, e)\nxs = [5, 6, 7]\nt(lambda: xs[I(1)])\nt(lambda: xs[I(0):I(2)])\nt(lambda: list(xs).pop(I(0)))\nt(lambda: (lambda y: (y.insert(I(1), 9), y))(list(xs)))\nt(lambda: xs.index(6, I(0)))\nt(lambda: (1, 2, 3)[I(2)])\nt(lambda: 'hello'[I(1)])\nt(lambda: 'hello'.center(I(9), '*'))\nt(lambda: 'ab' * I(3))\nt(lambda: [0] * I(2))\nt(lambda: b'ab'[I(0)])\nt(lambda: bytes(I(3)))\nt(lambda: bytearray(I(2)))\nt(lambda: range(I(1), I(5), I(2))[I(1)])\nt(lambda: chr(I(65)))\nt(lambda: round(2.567, I(2)))\nt(lambda: format(I(255), 'x'))\nt(lambda: '%d|%x|%5.1f' % (I(7), I(255), F(2.25)))\nt(lambda: '{:>5}'.format(I(3)))\nt(lambda: int('ff', I(16)))\nt(lambda: pow(I(2), I(10), I(1000)))\nt(lambda: divmod(I(7), I(2)))\nt(lambda: abs(I(-3)))\nt(lambda: sum([I(1), I(2)]))\nt(lambda: max([I(1), I(5), 3]))\nt(lambda: sorted([F(2.5), 1, I(2)]))\nt(lambda: I(3) == 3.0)\nt(lambda: F(2.0) == 2)\nt(lambda: hash(F(2.0)) == hash(2))\nt(lambda: {I(1): 'a'}[1.0])\nt(lambda: isinstance(I(1), int) and not isinstance(I(1), bool))\nt(lambda: I(5) / I(2))\nt(lambda: I(5) // F(2.0))\nt(lambda: -F(1.5))\nt(lambda: float(I(3)))\nt(lambda: int(F(3.9)))\nt(lambda: str(F(1e16)))\nt(lambda: repr(F(0.1)))\nt(lambda: F(1.5).is_integer())\nt(lambda: I(10).to_bytes(2, 'big'))\ndef math_ok():\n    import math\n    return (math.floor(F(2.5)), math.sqrt(I(16)), math.isclose(F(1.0), 1))\nt(lambda: math_ok())\nt(lambda: list(enumerate('ab', I(1))))\nt(lambda: [1, 2, 3, 4][::I(2)])\nt(lambda: 'abcdef'[I(1):I(4):I(2)])\n"
STR_ARGS_PROGRAM = "class S(str):\n    pass\na = S('l')\ndef t(f):\n    try:\n        r = f()\n        print(repr(r), type(r).__name__)\n    except Exception as e:\n        print('!', type(e).__name__, e)\ns = 'hello'\nt(lambda: s.startswith(S('he')))\nt(lambda: s.endswith((S('lo'), 'x')))\nt(lambda: s.find(a))\nt(lambda: s.index(a))\nt(lambda: s.count(a))\nt(lambda: s.replace(a, S('L')))\nt(lambda: s.split(a))\nt(lambda: s.rsplit(a))\nt(lambda: s.strip(S('ho')))\nt(lambda: s.partition(a))\nt(lambda: s.rpartition(a))\nt(lambda: s.removeprefix(S('he')))\nt(lambda: s.removesuffix(S('lo')))\nt(lambda: s.center(9, S('*')))\nt(lambda: s.ljust(9, S('*')))\nt(lambda: s.rfind(a))\nt(lambda: s.lstrip(S('h')))\nt(lambda: s.join([S('a'), 'b']))\nt(lambda: '{}-{}'.format(S('a'), 1))\nt(lambda: s.translate({104: S('H')}))\nt(lambda: str.maketrans(S('a'), S('b')))\nt(lambda: s.encode(S('utf-8')))\nt(lambda: s.expandtabs(3))\nt(lambda: s.splitlines())\nt(lambda: s < S('z'))\nt(lambda: sorted(['b', S('a')]))\nt(lambda: s in [S('hello')])\nt(lambda: S('hello') in ['hello'])\nt(lambda: {'hello': 1}.get(S('hello')))\nt(lambda: max(S('a'), 'b'))\nt(lambda: s == S('hello'))\nt(lambda: s + S('!'))\nt(lambda: '%s' % S('x'))\nt(lambda: len(S('héllo')))\nt(lambda: ord(S('a')))\nt(lambda: chr(97) == S('a'))\nt(lambda: int(S(' 42 ')))\nt(lambda: float(S('1e3')))\nt(lambda: bytes(S('ab'), 'ascii'))\nt(lambda: S('ab').encode())\nt(lambda: list(map(str.upper, [S('a')])))\nt(lambda: S('a').upper().upper())\n"


def spot_programs() -> dict[str, str]:
    """V2 / V6 for every base (M1 landed the structural family, M2 the primitive one)."""
    out = {f"v2_{b}": v2_program(b) for b in STRUCTURAL + PRIMITIVE}
    out["v2_refusals"] = v2_refusals_program()
    out.update({f"v6_{b}": v6_program(b) for b in STRUCTURAL + PRIMITIVE})
    out["v1_str_args"] = STR_ARGS_PROGRAM
    out["v1_num_args"] = NUM_ARGS_PROGRAM
    out["v9_dataclass_keys"] = DATACLASS_KEYS_PROGRAM
    return out
