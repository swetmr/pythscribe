"""609c r1 fix round (reviews/609c_review_r1_fable.md): one SPOT per blocker class B1-B10 and per
should-fix S1-S4/S6/S7/S9/S10, each the review's repro plus the sibling rows of its class, run
through BOTH shipped paths (`pyths run`: the inline runtime; `pyths compile` + node: the package
runtime) and compared with CPython 3.14 (`py -3.14`) on the whole stdout. The review repros were
RED on cc7d9227 (the review's outputs; re-run at the start of r1, recorded in
benchmarks/609c_subclass/RESULTS.md "r1 fix").

Paired negative controls (`test_r1_mutant_goes_red`): one mutant per class -- the ONE authority the
fix routes through, reverted on a COPY of runtime/src -- must turn its SPOT RED on the compile path.

Env as test_609c_differential.py (PYTHSCRIBE_PYTHS, PYTHS_ORACLE_PYTHON, node on PATH).
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from test_609c_differential import RUNTIME_SRC, run_three

SPOTS = {
    # B1: a Python method named like a JS method of the representation (the guarded call, the
    # self-call, a mixin, a subclass of the subclass, a post-creation assignment, keywords, getattr)
    "b1_shield": '''
class L(list):
    def push(self, v): self.append(v * 10)
    def fill(self, v): return "FILL"
    def at(self, i): return "AT" + str(i)
    def twice(self, v):
        self.push(v)
        self.push(v)
        return self.at(0)
l = L([1, 2]); l.push(3)
print(l, l.fill(0), l, l.twice(2), l)
m = l.push
m(5)
print(l, getattr(l, "at")(3), hasattr(l, "push"), callable(l.push))
def f(x: L):
    x.push(7)
    return x.at(1)
print(f(l), l)
class D(dict):
    def set(self, k, v): self[k] = v * 100
    def has(self, k): return "HAS"
    def get(self, k, d=None): return "G" + str(k)
    def keys(self): return ["x"]
d = D(); d.set("b", 2); print(d, d.has("b"), d.get("b"), list(d.keys()), d["b"], dict(d))
class S(set):
    def has(self, k): return "SHAS"
    def delete(self, k): return "SDEL"
    def add(self, v): return "ADD"
s = S({1}); print(s.has(1), s.delete(1), s, s.add(2), s, 1 in s)
class By(bytes):
    def fill(self, v): return "BFILL"
class Ba(bytearray):
    def set(self, v): return "BASET"
print(By(b"a").fill(1), Ba(b"a").set(1))
class M:
    def push(self, v): return "MIX" + str(v)
class LM(M, list): pass
class L2(L): pass
print(LM([1]).push(2), L2([1]).push(3), L2([1]))
L.map = lambda self, f: "MAPPED"
l = L([1, 2]); print(l.map(None), [x * 2 for x in l], l.push(v=9), getattr(l, "map")(0))
l.append(3); l.extend([4]); l.insert(0, 0); l.sort(); l.reverse(); print(l, l.pop(), l.index(2), l.count(1), l[1:3])
''',
    # B2: CPython's dict_merge rule -- a dict subclass overriding __iter__ goes through keys() +
    # __getitem__ for `dict(x)`, `{**x}`, `f(**x)`, `d.update(x)`, `d | x`, `d |= x`
    "b2_merge": '''
class A(dict):
    def __iter__(self): return iter(["b", "a"])
    def __getitem__(self, k): return "G" + k
class K(dict):
    def keys(self): return ["a"]
class GI(dict):
    def __getitem__(self, k): return 0
a = A(a=1, b=2)
def kw(**k): return k
d = {}; d.update(a)
print(dict(a), {**a}, kw(**a), dict(a, z=0), d)
e = {"z": 0}; e |= a
print(e, {"q": 1} | a, {**a, "x": 1}, list(a), list(a.items()), list(a.values()))
print(dict(K(a=1, b=2)), {**K(a=1, b=2)}, dict(GI(a=1)), {**GI(a=1)})
''',
    # B3: super().__new__ with a CLASS receiver, on every immutable base, both spellings
    "b3_super_new": '''
class Pt(tuple):
    def __new__(cls, a, b): return super().__new__(cls, (a, b))
class Ps(str):
    def __new__(cls, v): return super().__new__(cls, v.upper())
class T(tuple):
    def __new__(cls, *a): return super(T, cls).__new__(cls, a)
class F(float):
    def __new__(cls, v): return super().__new__(cls, v * 2)
class I(int):
    def __new__(cls, v): return super().__new__(cls, v + 1)
class Fs(frozenset):
    def __new__(cls, *a): return super().__new__(cls, a)
class By(bytes):
    def __new__(cls, n): return super().__new__(cls, b"x" * n)
print(Pt(1, 2), Ps("a"), T(1, 2), F(1.5), I(4), type(I(4)).__name__, sorted(Fs(1, 2)), By(2))
''',
    # B4: literal / value / OR / mapping patterns use `==` (a float 2.0 matches `case 2:`, True
    # matches `case 1:`, subclass instances match their literals, a user __eq__ decides)
    "b4_match": '''
class S(str): pass
class B(int): pass
class F(float): pass
class K:
    X = 5
    Y = "y"
class E:
    def __eq__(self, o): return o == 7
def m(v):
    match v:
        case 1:
            return "one"
        case 2 | 3:
            return "two-three"
        case "s":
            return "s"
        case K.X:
            return "kx"
        case K.Y:
            return "ky"
        case None:
            return "none"
        case False:
            return "false"
        case [1, "a"]:
            return "seq"
        case {"k": "v", "n": 2}:
            return "map"
        case _:
            return "other"
print(m(1.0), m(True), m(B(2)), m(F(3.0)), m(S("s")), m(B(5)), m(5.0), m(S("y")), m(None), m(False), m(0), m([B(1), S("a")]))
print(m({"k": S("v"), "n": F(2.0)}), m(E()), m(1), m("s"), m(3), m(2.0), m(-1))
''',
    # B5: a protocol dunder / method assigned on the class after creation (plain and builtin
    # subclasses, setattr, a subclass created before, a mixin, __hash__ = None, __iter__)
    "b5_assign": '''
class L(list): pass
class S(str): pass
L.__len__ = lambda self: 77
S.__str__ = lambda self: "patched"
class L2(L): pass
print(len(L([1])), bool(L()), len(L2([1])), str(S("a")), f"{S('a')}")
setattr(L, "__getitem__", lambda self, i: "G" + str(i))
print(L2([1])[0], L([1])[5])
class C:
    def __init__(self): self.v = 3
class Cd(C): pass
C.__iter__ = lambda self: iter([self.v, self.v])
C.__eq__ = lambda self, o: isinstance(o, C)
C.__hash__ = lambda self: 1
C.__contains__ = lambda self, x: x == self.v
C.__len__ = lambda self: 5
C.__str__ = lambda self: "CS"
print(list(C()), [x for x in Cd()], C() == Cd(), {C(): 1}[C()], 3 in C(), 4 in Cd(), len(C()), str(Cd()))
class E:
    def __eq__(self, o): return True
E.__hash__ = None
try:
    hash(E())
    print("hashable")
except TypeError:
    print("TypeError")
class P:
    def __len__(self): return 1
class Pc(P): pass
P.__len__ = lambda self: 9
print(len(Pc()), len(P()))
S.__len__ = lambda self: 42
S.upper = lambda self: "UP"
print(len(S("ab")), S("ab").upper(), "x".upper())
class B(int): pass
B.__add__ = lambda self, o: "BADD"
B.__index__ = lambda self: 1
print(B(5) + 1, [10, 20][B(0)], 1 + B(5))
''',
    # B6 / S8: every format-spec fast path honours __format__ (`.Nf` / `.NF`, a user class too;
    # `str.format`'s empty spec is `format(v, "")`) and `.NF` keeps its presentation type
    "b6_format": '''
from fractions import Fraction
class Fi(int):
    def __format__(self, spec): return "IF:" + spec
class Fs(str):
    def __format__(self, spec): return "SF:" + spec
class Ff(float):
    def __format__(self, s): return "FF" + s
class F(float): pass
class I(int): pass
class O:
    def __format__(self, s): return "O" + s
print(f"{Fi(1):.1f}", f"{Fs('a'):.1f}", f"{Fi(1):>5}", "{:.1f}".format(Fi(1)), f"{Fi(1):.1F}", f"{Ff(1.0):.3f}", f"{Ff(1.0):.3F}")
print(f"{O():.2f}", f"{O():.2F}", format(O(), ".1f"), f"{F(2.5):.1f}", f"{I(3):.2f}", f"{F(1.0):.2F}")
print(f"{float('inf'):.2F}", f"{float('nan'):.1F}", f"{-float('inf'):.0F}", f"{2.5:.0f}", f"{True:.1f}", f"{Fraction(2, 3):.2f}", f"{10**20:.1f}")
from decimal import Decimal
print("{}".format(Fi(1)), "{}".format(O()), "{0}".format(Fs("a")), "{}".format(1.0), "{}".format([1]), "{}".format(Decimal("1.50")), "{}|{}".format(F(2.0), I(3)))
for v in ["x"]:
    try:
        print(f"{v:.1f}")
    except ValueError as e:
        print("VE", e)
    try:
        print(f"{v:.1F}")
    except ValueError as e:
        print("VE", e)
''',
    # B7 / S10: a primitive box takes the compiled-instance arms; the index-type name source
    "b7_box_identity": '''
class S(str): pass
class B(int): pass
class F(float): pass
s = S("a")
for f in [lambda: s.nosuch, lambda: hasattr(s, "nosuch"), lambda: getattr(s, "nosuch", 5), lambda: len(B(5)), lambda: B(5)[0],
          lambda: [1][F(2.0)], lambda: "a"[S("0")], lambda: F(1.0).x, lambda: iter(B(5)), lambda: callable(B(5)),
          lambda: [1, 2][F(1.0)], lambda: (1, 2)[S("a")], lambda: {"a": 1}[S("a")], lambda: len(S("abc")), lambda: S("abc")[1],
          lambda: list(S("ab")), lambda: B(1) in [1], lambda: S("a") in "abc", lambda: hasattr(B(1), "real"), lambda: B(7).real,
          lambda: F(1.5).hex()]:
    try:
        print(f())
    except Exception as e:
        print(type(e).__name__, e)
def g():
    t = S("ab")
    del t[0]
try:
    g()
except TypeError as e:
    print("TE", e)
''',
    # B8: explicit base-method calls reach the BUILTIN (repr/str of a type object never), the
    # base comparison never re-dispatches (S4: no recursion)
    "b8_base_call": '''
class R(int):
    def __repr__(self): return "R(" + int.__repr__(self) + ")"
class LE(list):
    def __eq__(self, o): return "USER"
print(R(5), str(R(5)), int.__repr__(R(5)), list.__repr__(LE([1])), list.__eq__(LE([1]), [1]))
print(int.__repr__(5), str.__repr__("a"), list.__repr__([1]), dict.__repr__({}), tuple.__repr__((1,)), float.__repr__(2.5))
class S(str):
    def __repr__(self): return "S<" + str.__repr__(self) + ">"
class T(tuple):
    def __repr__(self): return "T" + tuple.__repr__(self)
class LR(list):
    def __repr__(self): return "LR" + list.__repr__(self)
class DR(dict):
    def __repr__(self): return "DR" + dict.__repr__(self)
class E(str):
    def __eq__(self, o): return False
    __hash__ = str.__hash__
class L1(list):
    def __eq__(self, o): return "U"
    def __lt__(self, o): return "ULT"
print(repr(S("a")), T((1,)), LR([1]), DR(a=1), str(LR([2])), f"{LR([3])}")
print(list.__eq__(L1([1]), L1([1])), list.__lt__(L1([1]), L1([2])), set.__eq__({1}, {1}), bytes.__eq__(b"a", b"a"))
print(int.__eq__(5, 5), str.__eq__(E("a"), "a"), E("a") == "a", list.__ne__([1], [2]), list.__eq__([1], (1,)))
print(list.__add__(L1([1]), [2]), list.__mul__([1], 2), dict.__or__({"a": 1}, {"b": 2}))
class DH(dict):
    def __hash__(self): return 4
    def __eq__(self, o): return dict.__eq__(self, o)
print(len({DH(a=1), DH(a=1)}), DH(a=1) == DH(a=2), DH(a=1) == {"a": 1})
''',
    # B9: subscripting a TYPE is CPython's generic alias / TypeError (no load-time crash)
    "b9_generic_alias": '''
Vec = list[int]
print(Vec)
print(dict[str, int], tuple[int, ...], set[int], list[dict[str, int]], tuple[()], type[int])
print(list[int] == list[int], hash(list[int]) == hash(list[int]), Vec.__origin__, Vec.__args__)
class X(list[int]):
    pass
x = X([1])
print(x, type(x).__name__, isinstance(x, list))
class C: pass
for f in [lambda: int[str], lambda: str[0], lambda: C[0]]:
    try:
        print(f())
    except TypeError as e:
        print("TypeError", e)
''',
    # B10: the copy protocol -- the user hook wins (builtin subclasses AND plain classes), the
    # default object reduction, a Map-backed dict deep copy (backlog HIGH, fixed with it)
    "b10_copy": '''
import copy
from collections import OrderedDict, Counter, defaultdict
from dataclasses import dataclass
class Cp(list):
    def __copy__(self): return "COPIED"
    def __deepcopy__(self, memo): return "DEEP"
class Cp2(int):
    def __reduce__(self): return (Cp2, (99,))
print(copy.copy(Cp([1])), copy.deepcopy(Cp([1])), copy.copy(Cp2(1)), copy.deepcopy(Cp2(1)))
class C:
    def __init__(self):
        self.a = [1]
        self.b = {"k": [2]}
c = C(); c2 = copy.copy(c); c3 = copy.deepcopy(c)
print(c2 is c, c2.a is c.a, c3.a is c.a, c3.b == c.b, type(c3).__name__)
class G:
    def __init__(self): self.v = 1
    def __getstate__(self): return {"v": 99}
    def __setstate__(self, st): self.v = st["v"] + 1
print(copy.copy(G()).v, copy.deepcopy(G()).v)
class R2:
    def __init__(self, n): self.n = n
class R:
    def __reduce__(self): return (R2, (5,))
print(copy.copy(R()).n, copy.deepcopy(R()).n)
@dataclass
class P:
    x: int
    y: list
@dataclass(frozen=True)
class Q:
    x: int
p = P(1, [2]); print(copy.copy(p), copy.deepcopy(p).y is p.y, copy.copy(Q(3)), copy.deepcopy(Q(4)))
print(copy.deepcopy({1: "a"}), copy.deepcopy({(1, 2): "t"}), copy.deepcopy({True: 1}), copy.deepcopy({(1, 2): [3]})[(1, 2)])
dd = defaultdict(list); dd["a"].append(1)
for f in (copy.copy, copy.deepcopy):
    x = f(dd); x["b"].append(2); print(type(x).__name__, dict(x))
    print(type(f(OrderedDict(a=1))).__name__, f(Counter("aab")))
class L(list):
    def __init__(self, *a):
        super().__init__(*a)
        self.tag = "t"
l = L([1, [2]]); l2 = copy.deepcopy(l); print(l2, l2.tag, l2[1] is l[1], type(l2).__name__, copy.copy(l).tag)
class Cd(dict):
    def __copy__(self): return "C"
    def __deepcopy__(self, m): return "D"
print(copy.copy(Cd()), copy.deepcopy(Cd()), copy.deepcopy([Cd()]))
''',
    # S1: the builtin classmethods through a subclass type / instance
    "s1_classmethods": '''
class D(dict):
    @classmethod
    def mk(cls): return cls.fromkeys("ab", 1)
class B(bytes): pass
class Ba(bytearray): pass
class I(int): pass
class S(str): pass
print(D.mk(), type(D.mk()).__name__, D.fromkeys("xy"), type(D.fromkeys("x")).__name__)
print(B.fromhex("00ff"), type(B.fromhex("00")).__name__, type(Ba.fromhex("01")).__name__)
print(I.from_bytes(b"\\x05", "big"), type(I.from_bytes(b"\\x05", "big")).__name__, S.maketrans("a", "b"))
d = D(); print(type(d.fromkeys("q")).__name__, type(B(b"x").fromhex("01")).__name__)
''',
    # S2: the stdlib constructors and operators accept a subclass instance as its base value
    "s2_stdlib_boxes": '''
from decimal import Decimal
from fractions import Fraction
import random, math
class B(int): pass
class F(float): pass
class S(str): pass
for f in [lambda: Decimal(B(5)), lambda: Decimal(F(2.5)), lambda: Decimal(S("1.5")), lambda: Fraction(B(1), B(3)), lambda: Fraction(F(0.5)),
          lambda: Fraction(S("3/4")), lambda: Decimal("1.1") * B(2), lambda: Fraction(1, 3) * B(3), lambda: B(3) * Fraction(1, 3),
          lambda: complex(F(2.5)), lambda: complex(B(1), F(2.0)), lambda: complex(S("1+2j")), lambda: Decimal(2) + B(1), lambda: B(1) + Decimal(2),
          lambda: Fraction(1, 2) + F(0.5), lambda: Fraction(1, 2) + 0.5, lambda: Decimal(1) < B(2), lambda: Fraction(1, 2) == F(0.5),
          lambda: math.gcd(B(12), B(8)), lambda: round(F(2.567), B(2)), lambda: divmod(B(7), B(2)), lambda: pow(B(2), B(10), B(1000))]:
    try:
        r = f()
        print(repr(r), type(r).__name__)
    except Exception as e:
        print(type(e).__name__, e)
random.seed(3)
print(random.sample(range(B(10)), B(3)), random.randint(B(1), B(3)), random.randrange(B(5)))
''',
    # S3 / S6 / S7: print's sep/end, CPython's NotImplemented from the box dunders (the operators
    # stay right), `%d` through a float subclass's __int__, bytes() of int subclass elements
    "s367_box_dunders": '''
class S(str): pass
class B(int): pass
class F(float): pass
class Fl(float):
    def __int__(self): return 42
class N(int): pass
print(1, 2, sep=S("x"), end=S("!\\n"))
print(B(5).__add__(1.5), B(5).__mul__("ab"), B(5).__rmul__("ab"), B(5).__add__(2), F(1.5).__add__(1), F(1.5).__add__("a"), B(5).__radd__(1.5))
print(B(5) + 1.5, B(5) * "ab", "ab" * B(2), 1.5 + B(5), F(1.5) + 1, 1 + F(1.5), B(5) - 0.5, B(2) ** 0.5, 2.0 ** B(2), B(7) / 2, B(7) // 2.0, B(7) % 2.5)
print(B(5).__truediv__(2), B(5).__floordiv__(2.0), B(5).__eq__(5.0), B(5).__lt__(6.5), S("a").__eq__(1), F(2.0).__eq__(2), B(2).__eq__(B(2)))
for f in [lambda: S("a").__add__(1), lambda: S("a") + 1, lambda: 1 + S("a"), lambda: B(1) + "a", lambda: "a" + B(1), lambda: B(1) + 1j,
          lambda: B(5) == 5.0, lambda: 5.0 == B(5), lambda: B(5) < 6.5, lambda: 6.5 > B(5), lambda: S("a") < "b", lambda: B(1) < "a",
          lambda: F(2.0) == 2, lambda: B(2) != 2.5, lambda: divmod(B(7), 2.5), lambda: B(5) * [1], lambda: [1] * B(2), lambda: B(3) & 1,
          lambda: B(3) | B(4), lambda: ~B(3), lambda: -F(2.0), lambda: B(1) == None, lambda: B(1) in {1: 2}, lambda: F(1.0) in {1},
          lambda: sorted([B(3), 1.5, F(2.0)])]:
    try:
        print(repr(f()))
    except Exception as e:
        print(type(e).__name__, e)
print("%d" % Fl(2.5), "%d" % B(3), "%s" % S("q"), "%r" % S("q"), "%x" % N(255), "%.1f" % B(2), "%i" % F(2.9))
print(bytes([N(65)]), bytearray([N(66)]), bytes([N(65), 66]), b"ab"[N(1)], [1, 2][N(0)], (1, 2, 3)[N(0):N(2)])
''',
    # S9 + the type-object protocol (found with B8/S9): a type object's own attributes are never
    # its implicit protocol; the primitive type objects answer their unbound methods at load
    "s9_type_objects": '''
print(str.__len__("abc"), int.__hash__(5), str.__add__("a", "b"), int.__format__(5, "x"), str.upper("ab"))
f = str.__len__
print(f("abcd"), hasattr(str, "__len__"), getattr(int, "__add__")(2, 3))
print(f"{list}", format(list, ""), str(list), repr(list), f"{int}", "%s" % (str,), [int, list])
for T in [list, dict, tuple, set, frozenset, bytes, bytearray, str, int, float, complex, bool, object]:
    out = [T.__name__, bool(T), T in [T], {T: 1}[T], T == T]
    for g in (lambda: len(T), lambda: iter(T), lambda: 1 in T, lambda: abs(T), lambda: -T, lambda: T + 1, lambda: T < T, lambda: int(T),
              lambda: float(T), lambda: [1][T], lambda: str(T), lambda: repr(T), lambda: format(T, ""), lambda: hash(T) == hash(T)):
        try:
            out.append(g())
        except Exception as e:
            out.append(type(e).__name__)
    print(*out)
class C:
    def __len__(self): return 3
    def __bool__(self): return False
    def __iter__(self): return iter([1])
    def __contains__(self, x): return True
print(bool(C), C in {C}, hash(C) == hash(C))
for g in (lambda: len(C), lambda: iter(C), lambda: 1 in C):
    try:
        print(g())
    except Exception as e:
        print(type(e).__name__)
d = {int: "i", str: "s", float: "f", list: "l"}
print(d[int], d[str], int in d, len({int, str, int}), isinstance(5, int), type("a") == str, sorted([3, 1], key=int))
''',
}


@pytest.mark.parametrize("name", sorted(SPOTS))
def test_r1_spot(name: str, tmp_path: Path):
    py, outs = run_three(name, SPOTS[name].lstrip("\n"), tmp_path)
    for path, r in outs.items():
        assert r.returncode == 0, f"{name} [{path}]:\n{r.stdout[-500:]}\n{r.stderr[-2000:]}"
        assert r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n"), \
            f"{name} [{path}]\n  CPython   : {py.stdout!r}\n  PythScribe: {r.stdout!r}"


# ---- one mutant per class: the ONE authority each fix routes through, reverted -----------------
# (file under runtime/src, original text, mutant text, SPOT)
MUTANTS = {
    # B1: the guarded call's apply ignores the shield alias (the Reflect.apply it was)
    "b1_apply_ignores_alias": ("runtime.js",
                               "    return Reflect.apply(f.__pypyfn__ === undefined ? f : f.__pypyfn__, t, a);",
                               "    return Reflect.apply(f, t, a);",
                               "b1_shield"),
    # B2: the `**` / dict() / update() authority reads the storage of every dict
    "b2_storage_always": ("runtime.js",
                          "    if (p instanceof Map) return p.__pysub__ !== undefined && __pySubOv(p, \"__iter__\") !== undefined\n        ? __pySubMappingProtocol(p) : Array.from(p.entries());",
                          "    if (p instanceof Map) return Array.from(p.entries());",
                          "b2_merge"),
    # B3: super() derives the MRO from `inst.constructor` for a class receiver too
    "b3_class_receiver": ("classes.js",
                          "    const ctor = typeof inst === \"function\" && Array.isArray(inst.__mro__) ? inst : __pyTypeOf(inst);",
                          "    const ctor = __pyTypeOf(inst);",
                          "b3_super_new"),
    # B4: the match comparison is identity again
    "b4_identity": ("runtime.js",
                    # (r3 P1 widened the primitive exit; the comparison is identity again)
                    "    if (s === v) return true;\n    const ts = typeof s, tv = typeof v;\n    // (two non-identical strs / numbers, or a str and a number: never equal -- r3 P1 the cross pair)\n    if ((ts === \"string\" || ts === \"number\") && (tv === \"string\" || tv === \"number\")) return false;\n    return pyBool(pyEq(s, v));",
                    "    return s === v;",
                    "b4_match"),
    # B5: the post-creation installer declines every name (the raw class-object store it was)
    "b5_installer_off": ("runtime.js",
                         "    if (typeof cls !== \"function\" || cls.prototype == null || typeof name !== \"string\") return false;\n    const proto = cls.prototype;\n    let slot;",
                         "    return false;\n    const proto = cls.prototype;\n    let slot;",
                         "b5_assign"),
    # B6: the `.Nf` fast path skips __format__ again
    "b6_fixed_skips_format": ("runtime.js",
                              # (r2 NB3 rewrote the gate: every non-number goes to format(); reverted here)
                              "        if (typeof x !== \"bigint\" && typeof x !== \"boolean\" && !(x !== null && typeof x === \"object\" && x.__pyfloat__ === true) && !runtimeReal) {",
                              "        if (false) {",
                              "b6_format"),
    # B7: a box is no compiled instance again
    "b7_box_not_instance": ("runtime.js",
                            "    if (o.__pysub__ !== undefined) return o[__PY_BOXV] !== undefined;",
                            "    if (o.__pysub__ !== undefined) return false;",
                            "b7_box_identity"),
    # B8: a base comparison re-dispatches through the operands' overrides
    "b8_cmp_redispatch": ("runtime.js",
                          "        return cmp(__pySubAsBase(self), __pySubAsBase(a0));",
                          "        return cmp(self, a0);",
                          "b8_base_call"),
    # B9: subscripting a type object falls to the instances' __getitem__
    "b9_type_subscript": ("runtime.js",
                          "        || Object.prototype.hasOwnProperty.call(obj, \"__mro__\"))) return __pyTypeSubscript(obj, key);",
                          "        || Object.prototype.hasOwnProperty.call(obj, \"__mro__\")) && false) return __pyTypeSubscript(obj, key);",
                          "b9_generic_alias"),
    # B10: the copy protocol is skipped (the builtin-subclass reduction always, objects passed through)
    "b10_no_hooks": ("stdlib/copy.js",
                     "        const c = __hook(x, \"__copy__\");\n        return c !== undefined ? __pyFnCall(__pyExcHost(c), x) : __objCopy(x, null);",
                     "        return x.__pysub__ !== undefined ? __pySubCopy(x, null, deepcopy) : x;",
                     "b10_copy"),
    # S1: the subclass type has no builtin classmethods
    "s1_no_classmethods": ("runtime.js",
                           # (r2 SF2 added the instance forwarder to `def`; the whole installer is skipped here)
                           # (RELPREP2 A3: re-anchored -- J2a routes the installer through __pyDefClassmeth)
                           "    const def = (name, owner) => {\n        __pyDefClassmeth(R, name, owner);",
                           "    const def = (name, owner) => { return;\n        __pyDefClassmeth(R, name, owner);",
                           "s1_classmethods"),
    # S6: a box operand of an exact operand's method is never its base value
    "s6_no_box_binop": ("operators.js",
                        "    return __PY_BOXES ? __pyBoxBinop(a, b, name) : __pyNotImplemented;",
                        "    return __pyNotImplemented;",
                        "s367_box_dunders"),
    # S9 / type objects: bool() reads a type object's own attributes again
    "s9_typeobj_bool": ("types.js",
                        "    if (typeof x === \"function\") return true;\n    // jsc1 R1 (#572): a BRANDED plain-object dict's keys",
                        "    // jsc1 R1 (#572): a BRANDED plain-object dict's keys",
                        "s9_type_objects"),
}


@pytest.mark.parametrize("mutant", sorted(MUTANTS))
def test_r1_mutant_goes_red(mutant: str, tmp_path: Path):
    fname, old, new, spot = MUTANTS[mutant]
    # (the SPOT is GREEN unmutated: test_r1_spot; so a RED here is the mutated authority's)
    rt = tmp_path / "rt"
    shutil.copytree(RUNTIME_SRC, rt)
    f = rt / fname
    text = f.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"mutant {mutant}: the original text is not exactly once in {fname}"
    f.write_text(text.replace(old, new), encoding="utf-8")
    py, outs = run_three(spot, SPOTS[spot].lstrip("\n"), tmp_path, runtime=rt, paths=("compile",))
    r = outs["compile"]
    same = r.returncode == 0 and r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n")
    assert not same, f"mutant {mutant} stayed GREEN on {spot}: the SPOT would be vacuous"
