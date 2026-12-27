"""609c r2 fold-fix round (reviews/609c_r2_recheck_fable.md, NB1-NB6 + SF1/SF2): one SPOT per
blocker class, each the reviewer's repro plus every swept sibling arm of the class
(specs/15-10-26-lib-builtin-subclass/KG_CONSULT_609c.md "## r2 fix"), run through BOTH shipped
paths (`pyths run`: the inline runtime; `pyths compile` + node: the package runtime) and compared
with CPython 3.14 (`py -3.14`) on the whole stdout. Every SPOT was RED on d3fdf343 (recorded in
benchmarks/609c_subclass/RESULTS.md "r2 fix").

Paired negative controls (`test_r2_mutant_goes_red`): one mutant per class -- the ONE authority the
fix routes through, reverted on a COPY of runtime/src -- must turn its SPOT RED on the compile path
(each SPOT is GREEN unmutated: `test_r2_spot`). The B1 accessor arm is a LOUD refusal
(`test_r2_accessor_refusal`), paired with its own mutant.

Env as test_609c_differential.py (PYTHSCRIBE_PYTHS, PYTHS_ORACLE_PYTHON, node on PATH).
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from test_609c_differential import RUNTIME_SRC, _compile_against, _pyths, _run, gate_node, run_three

SPOTS = {
    # NB1: set / frozenset / dict OPERATORS read storage (never a user `union` / `update` / `intersection` ...), a subclass operand's user `__or__` / `__ror__` / `__le__` ... wins, in-place forms, mixed set/frozenset kinds, `bytes()` of a bytearray subclass reads its buffer
    "nb1_set_dict_operators": '''
def T(f):
    try:
        r = f()
        print(sorted(r) if isinstance(r, (set, frozenset)) else repr(r), type(r).__name__)
    except Exception as e:
        print(type(e).__name__, e)
class S(set):
    def union(self, *o): return "UNION"
    def intersection(self, *o): return "INTER"
    def difference(self, *o): return "DIFF"
    def symmetric_difference(self, o): return "SYM"
    def issubset(self, o): return "SUB"
    def issuperset(self, o): return "SUP"
    def update(self, *o): return "UPD"
    def intersection_update(self, *o): return "IU"
    def difference_update(self, *o): return "DU"
    def symmetric_difference_update(self, o): return "SDU"
    def isdisjoint(self, o): return "DISJ"
    def copy(self): return "SCOPY"
s = S([1, 2]); t = {2, 3}
for f in [lambda: s | t, lambda: s & t, lambda: s - t, lambda: s ^ t, lambda: t | s, lambda: t & s, lambda: t - s, lambda: t ^ s,
          lambda: s <= t, lambda: s >= t, lambda: s < t, lambda: s > t, lambda: s == {1, 2}, lambda: s != {1, 2}, lambda: 1 in s, lambda: len(s),
          lambda: s | frozenset([9]), lambda: frozenset([9]) | s, lambda: set(s), lambda: frozenset(s)]:
    T(f)
for op in ["|=", "&=", "-=", "^="]:
    u = S([1, 2])
    if op == "|=": u |= t
    elif op == "&=": u &= t
    elif op == "-=": u -= t
    else: u ^= t
    print(op, sorted(set.__iter__(u)), type(u).__name__)
class S3(set):
    def __iter__(self): return iter([7])
    def __contains__(self, x): return True
    def __len__(self): return 99
s3 = S3([1, 2])
for f in [lambda: s3 | {5}, lambda: {5} | s3, lambda: s3 & {1}, lambda: s3 - {1}, lambda: s3 == {1, 2}, lambda: s3 <= {1, 2}, lambda: {1, 2} <= s3]:
    T(f)
class F(frozenset):
    def union(self, *o): return "FUNION"
    def intersection(self, *o): return "FI"
    def difference(self, *o): return "FD"
    def symmetric_difference(self, o): return "FS"
    def issubset(self, o): return "FSUB"
    def issuperset(self, o): return "FSUP"
f1 = F([1])
for f in [lambda: f1 | {2}, lambda: f1 & {1}, lambda: f1 - {1}, lambda: f1 ^ {2}, lambda: f1 <= {1, 2}, lambda: f1 >= set(), lambda: f1 == frozenset([1]), lambda: hash(f1) == hash(frozenset([1]))]:
    T(f)
g = F([1]); g |= {5}; print(sorted(g), type(g).__name__)
g = F([1]); g &= {1}; print(sorted(g), type(g).__name__)
class D(dict):
    def update(self, *a, **k): return "DUPDATE"
    def copy(self): return "DCOPY"
    def get(self, k, d=None): return "G"
    def __eq__(self, o): return "EQ"
    def __iter__(self): return iter(["zz"])
d = D(a=1); d |= {"b": 2}; print(dict.__repr__(d))
d2 = D(a=1)
for f in [lambda: dict.__repr__(d2 | {"c": 3}), lambda: type(d2 | {"c": 3}).__name__, lambda: {"x": 1} | d2, lambda: {"a": 1} == d2, lambda: len(d2), lambda: "a" in d2, lambda: d2["a"]]:
    T(f)
class D3(dict):
    def update(self, *a, **k): return "DUPDATE"
    def copy(self): return "DCOPY"
d3 = D3(a=1)
for f in [lambda: d3 | {"c": 3}, lambda: {"x": 1} | d3, lambda: d3 == {"a": 1}]:
    T(f)
try:
    dd = D3(a=1); dd |= [("k", 5)]; print(dd)
except Exception as e: print(type(e).__name__, e)
class L(list):
    def extend(self, it): return "EXT"
    def copy(self): return "LC"
    def append(self, x): return "APP"
    def count(self, x): return 77
    def index(self, x): return 88
    def __iter__(self): return iter([9])
    def __len__(self): return 50
    def __contains__(self, x): return False
l = L([1, 2])
for f in [lambda: list.__repr__(l + [3]), lambda: type(l + [3]).__name__, lambda: [0] + l, lambda: list.__repr__(l * 2), lambda: 2 * l, lambda: l == [1, 2], lambda: l < [1, 3], lambda: 1 in l, lambda: len(l)]:
    T(f)
m = L([1]); m += [2]; print(list.__repr__(m), type(m).__name__)
m = L([1]); m *= 2; print(list.__repr__(m), type(m).__name__)
class L4(list):
    def extend(self, it): return "EXT"
    def copy(self): return "LC"
l4 = L4([1, 2])
for f in [lambda: l4 + [3], lambda: [0] + l4, lambda: l4 * 2, lambda: l4 == [1, 2]]:
    T(f)
m = L4([1]); m += [2]; print(m, type(m).__name__)
m = L4([1]); m *= 2; print(m, type(m).__name__)
class Tu(tuple):
    def count(self, x): return 5
    def index(self, x): return 6
tu = Tu((1, 2))
for f in [lambda: tu + (3,), lambda: (0,) + tu, lambda: tu * 2, lambda: tu == (1, 2), lambda: tu < (1, 3), lambda: 1 in tu]:
    T(f)
class By(bytes):
    def join(self, x): return "J"
    def count(self, x): return 5
    def find(self, x): return -7
b = By(b"ab")
for f in [lambda: b + b"c", lambda: b"c" + b, lambda: b * 2, lambda: b == b"ab", lambda: b < b"b", lambda: 97 in b, lambda: b"a" in b]:
    T(f)
class Ba(bytearray):
    def extend(self, x): return "BE"
    def __iter__(self): return iter([0])
ba = Ba(b"ab"); ba += b"c"; print(bytes(ba), type(ba).__name__)
ba = Ba(b"ab"); ba *= 2; print(bytes(ba), type(ba).__name__)
class St(str):
    def join(self, x): return "SJ"
    def find(self, x): return -5
    def count(self, x): return 9
st = St("ab")
for f in [lambda: st + "c", lambda: "c" + st, lambda: st * 2, lambda: "a" in st, lambda: st == "ab", lambda: st < "b"]:
    T(f)
''',
    # NB1 sibling: a set / dict / list subclass's user operator dunders win over the storage fast arm (binary, reflected, comparisons)
    "nb1_dunder_priority": '''
def T(f):
    try:
        r = f()
        print(sorted(r) if isinstance(r, (set, frozenset)) else repr(r), type(r).__name__)
    except Exception as e:
        print(type(e).__name__, e)
class SO(set):
    def __or__(self, o): return "OR"
    def __ror__(self, o): return "ROR"
    def __and__(self, o): return "AND"
    def __rand__(self, o): return "RAND"
    def __sub__(self, o): return "SUB"
    def __rsub__(self, o): return "RSUB"
    def __xor__(self, o): return "XOR"
    def __rxor__(self, o): return "RXOR"
    def __le__(self, o): return "LE"
    def __ge__(self, o): return "GE"
    def __eq__(self, o): return "EQ"
    def __contains__(self, x): return "IN"
    def __len__(self): return 42
so = SO([1])
for f in [lambda: so | {2}, lambda: {2} | so, lambda: so & {1}, lambda: {1} & so, lambda: so - {1}, lambda: {1} - so, lambda: so ^ {1}, lambda: {1} ^ so,
          lambda: so <= {1}, lambda: {1} <= so, lambda: so >= {1}, lambda: {1} >= so, lambda: so == {1}, lambda: {1} == so, lambda: 1 in so, lambda: len(so), lambda: bool(so)]:
    T(f)
for op in ["|=", "&=", "-=", "^="]:
    u = SO([1, 2])
    if op == "|=": u |= {3}
    elif op == "&=": u &= {3}
    elif op == "-=": u -= {3}
    else: u ^= {3}
    print(op, repr(u) if isinstance(u, str) else sorted(set.__iter__(u)), type(u).__name__)
class DO(dict):
    def __or__(self, o): return "DOR"
    def __ror__(self, o): return "DROR"
    def __ior__(self, o): return "DIOR"
    def __eq__(self, o): return "DEQ"
    def __contains__(self, k): return "DIN"
do = DO(a=1)
for f in [lambda: do | {}, lambda: {} | do, lambda: do == {}, lambda: {} == do, lambda: "z" in do]:
    T(f)
do |= {}; print(do)
class LO(list):
    def __add__(self, o): return "LADD"
    def __radd__(self, o): return "LRADD"
    def __mul__(self, n): return "LMUL"
    def __rmul__(self, n): return "LRMUL"
    def __lt__(self, o): return "LLT"
    def __gt__(self, o): return "LGT"
    def __eq__(self, o): return "LEQ"
lo = LO([1])
for f in [lambda: lo + [2], lambda: [2] + lo, lambda: lo * 2, lambda: 2 * lo, lambda: lo < [2], lambda: [2] < lo, lambda: lo == [1], lambda: [1] == lo]:
    T(f)
''',
    # NB1 / NB5 sweep: in-place precedence of a user __add__ / __mul__ (list, bytearray), frozenset in-place through the binary operator, dict `|` / `|=` storage, operands overriding __iter__, NotImplemented from the base slots
    "nb1_sweep": '''
def T(f):
    try:
        r = f()
        print(sorted(r) if isinstance(r, (set, frozenset)) else repr(r), type(r).__name__)
    except Exception as e:
        print(type(e).__name__, e)
class LA(list):
    def __add__(self, o): return "LADD"
    def __mul__(self, n): return "LMUL"
la = LA([1]); la += [2]; print(la)
la = LA([1]); la *= 2; print(la)
class BA(bytearray):
    def __add__(self, o): return "BADD"
ba = BA(b"a"); ba += b"b"; print(ba)
class SO(set):
    def __or__(self, o): return "OR"
so = SO([1]); so |= {2}; print(sorted(set.__iter__(so)), type(so).__name__)
class FO(frozenset):
    def __or__(self, o): return "FOR"
    def __and__(self, o): return "FAND"
fo = FO([1]); fo |= {2}; print(fo)
fo = FO([1]); fo &= {1}; print(fo)
fo = FO([1]); fo -= {1}; print(fo, type(fo).__name__)
class DIt(dict):
    def __iter__(self): return iter(["zz"])
    def keys(self): return ["zz"]
    def __getitem__(self, k): return "GI"
    def items(self): return [("zz", 0)]
d = DIt(a=1)
for f in [lambda: dict.__repr__(d | {"b": 2}) if isinstance(d | {"b": 2}, dict) else 0, lambda: {"b": 2} | d, lambda: dict(d), lambda: {**d}]:
    T(f)
e = {"q": 0}; e |= d; print(e)
f2 = DIt(a=1); f2 |= {"c": 3}; print(dict.__repr__(f2))
class S3(set):
    def __iter__(self): return iter([99])
s3 = S3([1, 2])
for f in [lambda: {5} | s3, lambda: {1} & s3, lambda: {1, 7} - s3, lambda: {1} ^ s3, lambda: frozenset([1]) | s3, lambda: s3 | frozenset([3]), lambda: {1, 2} <= s3, lambda: s3 < {1, 2, 3}]:
    T(f)
u = {0}; u |= s3; print(sorted(u))
u = {1, 2, 3}; u -= s3; print(sorted(u))
u = {1, 2, 3}; u &= s3; print(sorted(u))
u = {1, 5}; u ^= s3; print(sorted(u))
for f in [lambda: set.__or__(S3([1]), [2]), lambda: set.__and__({1}, (1,)), lambda: dict.__or__({}, [("a", 1)]), lambda: set.__ior__(set(), [1]), lambda: dict.__ior__({}, [("a", 1)]),
          lambda: frozenset.__or__(frozenset([1]), {2}), lambda: set.__sub__(S3([1, 2]), {1}), lambda: set.__xor__({1}, S3([2]))]:
    T(f)
dd = {"a": 1}; dd |= [("b", 2)]; print(dd)
try:
    dd |= 5
except TypeError as ex: print("TypeError", ex)
class SB(set):
    def __eq__(self, o): return "SEQ"
    def __lt__(self, o): return "SLT"
sb = SB([1])
for f in [lambda: sb == {1}, lambda: {1} == sb, lambda: sb < {1, 2}, lambda: {1, 2} > sb, lambda: sb != {1}]:
    T(f)
''',
    # NB2: match string / int literal patterns compare with `==` on the SUBJECT's type (a token class with __eq__), sequence / mapping sub-patterns, an annotated subject
    "nb2_match_eq": '''
class Tok:
    def __init__(self, v): self.v = v
    def __eq__(self, o): return self.v == o
class EqAll:
    def __eq__(self, o): return True
class B(int): pass
def m(v):
    match v:
        case "if":
            return "kw"
        case 5:
            return "five"
        case "a" | "b":
            return "ab"
        case -3:
            return "neg"
        case _:
            return "other"
print(m(Tok("if")), m(Tok(5)), m(EqAll()), m(Tok(2.5)), m(Tok(b"by")), m(Tok("b")), m(Tok(-3)), m(Tok(1j)))
print(m("if"), m("b"), m(5), m(5.0), m(True), m(b"by"), m("zz"), m(-3), m(1j), m(B(5)))
def n(v):
    match v:
        case ["if", x]:
            return "seq" + str(x)
        case {"k": "v"}:
            return "map"
        case _:
            return "o"
print(n([Tok("if"), 1]), n({"k": Tok("v")}), n(["if", 2]), n({"k": "v"}))
def q(v: str):
    match v:
        case "x":
            return 1
        case _:
            return 0
print(q("x"), q("y"), q(Tok("x")))
print(m(10**20), m(False), m(0), m(2**60))
''',
    # NB3: the `.Nf` / `.NF` / `.0f` f-string sink formats only exact real numbers inline; every other value goes to format() (TypeError without __format__); Fraction / Decimal keep their numeric form
    "nb3_fixed_format": '''
from decimal import Decimal
from fractions import Fraction
def T(f):
    try:
        print(repr(f()))
    except Exception as e:
        print(type(e).__name__, e)
class L(list): pass
class D(dict): pass
class Tu(tuple): pass
class NoFmt: pass
class B(int): pass
class F(float): pass
class Fl(float):
    def __float__(self): return 9.0
class Fx(int):
    def __format__(self, s): return "FX" + s
class HasFloat:
    def __float__(self): return 2.5
vals = [L([1]), L([1, 2]), D(), Tu((2,)), NoFmt(), None, [1], {}, (1,), True, 5, 2.5, B(3), F(2.5), Fl(1.5), Fx(1), HasFloat(), b"x", -0.0,
        float("nan"), float("inf"), 10**20, 1.5e300, 2**80]
for v in vals:
    T(lambda: f"{v:.1f}"); T(lambda: f"{v:.2F}"); T(lambda: f"{v:.0f}"); T(lambda: f"{v:.3f}")
    T(lambda: f"{v:.2e}"); T(lambda: f"{v:,}"); T(lambda: f"{v:>6}"); T(lambda: f"{v:08.2f}"); T(lambda: f"{v:.1%}"); T(lambda: f"{v:g}")
    T(lambda: "{:.1f}".format(v)); T(lambda: format(v, ".1f"))
for v in [Fraction(2, 3), Decimal("1.25"), Fraction(5, 2), Decimal("2.5")]:
    T(lambda: f"{v:.1f}"); T(lambda: f"{v:.2F}"); T(lambda: f"{v:.0f}"); T(lambda: f"{v:.3f}")
''',
    # NB4: keywords through a user __new__ and the follow-on __init__ on every base, `dict.__new__` / `list.__new__` unbound, `super().__new__(cls, *a, **k)`
    "nb4_ctor_kwargs": '''
def T(f):
    try:
        r = f()
        print(repr(r), type(r).__name__, {k: getattr(r, k) for k in ("tag", "n", "x", "k") if hasattr(r, k)} if not isinstance(r, (str, int, dict)) or type(r) not in (str, int, dict) else "")
    except Exception as e:
        print(type(e).__name__, e)
class Pl(list):
    def __new__(cls, *a, **k): return super().__new__(cls)
    def __init__(self, *a, tag=None): super().__init__(a); self.tag = tag
class Ps(str):
    def __new__(cls, v, tag=None):
        o = super().__new__(cls, v.upper()); o.tag = tag; return o
class Pd3(dict):
    def __new__(cls, *a, **k): return super().__new__(cls)
    def __init__(self, *a, **k): super().__init__(*a, **k); self.n = len(k)
class Pd(dict):
    def __new__(cls, **k): return super().__new__(cls)
    def __init__(self, **k): super().__init__(k); self.n = len(k)
class Pset(set):
    def __new__(cls, *a, **k): return super().__new__(cls)
    def __init__(self, it, x=0): super().__init__(it); self.x = x
class Pi(int):
    def __new__(cls, v, x=0):
        o = super().__new__(cls, v); o.x = x; return o
class Pf(float):
    def __new__(cls, v, *, scale=1): return super().__new__(cls, v * scale)
class Pt(tuple):
    def __new__(cls, *a, tag=None):
        o = super().__new__(cls, a); o.tag = tag; return o
class Pfs(frozenset):
    def __new__(cls, it, *, extra=()): return super().__new__(cls, list(it) + list(extra))
class Pb(bytes):
    def __new__(cls, n, *, fill=b"x"): return super().__new__(cls, fill * n)
class Pba(bytearray):
    def __new__(cls, *a, **k): return super().__new__(cls)
    def __init__(self, n, fill=0): super().__init__([fill] * n)
class Pc(complex):
    def __new__(cls, r, *, i=0): return super().__new__(cls, r, i)
class Pdn(dict):
    def __new__(cls, *a, **k): return dict.__new__(cls)
class Pln(list):
    def __new__(cls, *a, **k): return list.__new__(cls, *a, **k)
    def __init__(self, it=(), **k): list.__init__(self, it); self.k = k
class Psk(str):
    def __new__(cls, *a, **k): return super().__new__(cls, *a, **k)
class Pik(int):
    def __new__(cls, *a, **k): return super().__new__(cls, *a, **k)
class Pin(int):
    def __init__(self, v, x=0): self.x = x
class Pdi(dict):
    def __init__(self, *a, tag=None, **k): super().__init__(*a, **k); self.tag = tag
for f in [lambda: Pl(1, 2, tag="t"), lambda: Pl(1, 2, tag="t").tag, lambda: Ps("a", tag=1).tag, lambda: Ps("a", tag=1), lambda: Pd3(a=1), lambda: Pd3(a=1).n,
          lambda: Pd3({"z": 0}, a=1), lambda: Pd(a=1), lambda: Pd(a=1).n, lambda: Pset([1, 2], x=1), lambda: Pset([1, 2], x=1).x, lambda: Pi(5, x=1), lambda: Pi(5, x=1).x,
          lambda: Pf(2.0, scale=3), lambda: Pt(1, 2, tag="q").tag, lambda: Pt(1, 2, tag="q"), lambda: Pfs([1], extra=[2]), lambda: Pb(2, fill=b"y"), lambda: Pba(3, fill=1),
          lambda: Pc(1, i=2), lambda: Pdn(a=1), lambda: Pln([1], z=2), lambda: Pln([1], z=2).k, lambda: Psk("ab"), lambda: Psk(b"ab", encoding="ascii"), lambda: Pik("ff", base=16),
          lambda: Pik("10"), lambda: dict.__new__(Pd), lambda: Pi(x=2, v=7), lambda: Pi(v=7).x, lambda: Pin(3, x=4).x, lambda: Pdi(a=1, tag="T"), lambda: Pdi(a=1, tag="T").tag,
          lambda: Pdi([("b", 2)], tag=0)]:
    T(f)
''',
    # NB4 sibling: each builtin's own keyword rule under a subclass with its own __init__ (tuple / frozenset / float ignore, int / str / bytes / complex bind by name), bytes(source=, encoding=)
    "nb4_builtin_kw_rules": '''
def T(f):
    try:
        r = f()
        print(repr(r), type(r).__name__, {k: getattr(r, k) for k in ("tag", "n", "x", "k") if hasattr(r, k)})
    except Exception as e:
        print(type(e).__name__, e)
class Ti(tuple):
    def __init__(self, it, tag=None): self.tag = tag
class Fsi(frozenset):
    def __init__(self, it, tag=None): self.tag = tag
class Fli(float):
    def __init__(self, v, tag=None): self.tag = tag
class Ii(int):
    def __init__(self, v, tag=None): self.tag = tag
class Si(str):
    def __init__(self, v, tag=None): self.tag = tag
class Bi(bytes):
    def __init__(self, v, tag=None): self.tag = tag
class Ci(complex):
    def __init__(self, v, tag=None): self.tag = tag
class Li(list):
    def __init__(self, it, tag=None): super().__init__(it); self.tag = tag
class Sti(set):
    def __init__(self, it, tag=None): super().__init__(it); self.tag = tag
class Bai(bytearray):
    def __init__(self, it, tag=None): super().__init__(it); self.tag = tag
class Di(dict):
    def __init__(self, it=(), tag=None, **k): super().__init__(it, **k); self.tag = tag
class Tn(tuple): pass
class Fn(float): pass
class In(int): pass
class Sn(str): pass
class Ln(list): pass
class Dn(dict): pass
class Bn(bytes): pass
class Cn(complex): pass
for f in [lambda: Ti((1, 2), tag=3), lambda: Fsi([1], tag=3), lambda: Fli(1.5, tag=3), lambda: Ii(5, tag=3), lambda: Si("a", tag=3), lambda: Bi(b"a", tag=3),
          lambda: Ci(1, tag=3), lambda: Li([1], tag=3), lambda: Sti([1], tag=3), lambda: Bai(b"a", tag=3), lambda: Di({"a": 1}, tag=3, z=9),
          lambda: Ii("10", base=2), lambda: Si(b"ab", encoding="ascii"), lambda: Bi("ab", encoding="ascii"), lambda: Ci(real=1, imag=2),
          lambda: Tn((1,), tag=1), lambda: Fn(1.0, tag=1), lambda: In(5, tag=1), lambda: In("ff", base=16), lambda: Sn(b"a", encoding="ascii"), lambda: Sn(object="q"),
          lambda: Ln([1], tag=1), lambda: Dn(a=1), lambda: Dn({"a": 1}, b=2), lambda: Bn("x", "ascii"), lambda: Bn(source="x", encoding="ascii"), lambda: Cn(imag=2),
          lambda: Ii(x=5), lambda: Si(tag=1, v="z")]:
    T(f)
class Kf(frozenset): pass
class Ks(set): pass
class Kl(float): pass
class Kt(tuple): pass
for f in [lambda: Kf([1], x=1), lambda: Ks([1], x=1), lambda: Kl(1.0, x=1), lambda: Kt((1,), x=1), lambda: bytes("x", encoding="ascii"), lambda: bytes(source=b"x"), lambda: bytes(x=1)]:
    try: print(f())
    except Exception as e: print(type(e).__name__, e)
class Kf2(frozenset): pass
class Ks2(set): pass
for f in [lambda: Kf2([1], [2]), lambda: Ks2([1], [2])]:
    try: print(f())
    except Exception as e: print(type(e).__name__, e)
''',
    # NB5: in-place base calls inside a user __i*__ mutate self (list / dict / set / bytearray, super() and unbound forms)
    "nb5_inplace_base": '''
def T(f):
    try:
        r = f()
        print(repr(r), type(r).__name__)
    except Exception as e:
        print(type(e).__name__, str(e)[:80])
class LI(list):
    def __iadd__(self, o): r = list.__iadd__(self, o); return self
    def __imul__(self, n): list.__imul__(self, n); return self
class DI(dict):
    def __ior__(self, o): dict.__ior__(self, o); return self
class SI(set):
    def __ior__(self, o): set.__ior__(self, o); return self
    def __iand__(self, o): set.__iand__(self, o); return self
    def __isub__(self, o): set.__isub__(self, o); return self
    def __ixor__(self, o): set.__ixor__(self, o); return self
class BI(bytearray):
    def __iadd__(self, o): bytearray.__iadd__(self, o); return self
    def __imul__(self, n): bytearray.__imul__(self, n); return self
class LS(list):
    def __iadd__(self, o): return super().__iadd__(o)
    def __imul__(self, n): return super().__imul__(n)
class SS(set):
    def __ior__(self, o): return super().__ior__(o)
    def __iand__(self, o): return super().__iand__(o)
class DS(dict):
    def __ior__(self, o): return super().__ior__(o)
class BS(bytearray):
    def __iadd__(self, o): return super().__iadd__(o)
li = LI([1])
try:
    li += [2]; print(li, type(li).__name__)
except Exception as e: print(type(e).__name__)
try:
    li *= 2; print(li)
except Exception as e: print(type(e).__name__)
di = DI(a=1)
try:
    di |= {"b": 2}; print(di)
except Exception as e: print(type(e).__name__)
si = SI([1])
try:
    si |= {2}; print(sorted(si)); si &= {2, 3}; print(sorted(si)); si ^= {9}; print(sorted(si)); si -= {9}; print(sorted(si))
except Exception as e: print(type(e).__name__)
bi = BI(b"a")
try:
    bi += b"b"; print(bi); bi *= 2; print(bi)
except Exception as e: print(type(e).__name__)
x = LS([1]); x += [3]; print(x, type(x).__name__); x *= 2; print(x)
y = SS([1]); y |= {4}; print(sorted(y), type(y).__name__); y &= {4}; print(sorted(y))
z = DS(a=1); z |= {"c": 3}; print(z, type(z).__name__)
w = BS(b"q"); w += b"r"; print(w, type(w).__name__)
T(lambda: list.__iadd__(LI([1]), [2])); T(lambda: set.__ior__(SI([1]), {2})); T(lambda: dict.__ior__(DI(a=1), {"q": 1}))
T(lambda: list.__iadd__([1], [2])); T(lambda: list.__imul__([1], 2)); T(lambda: set.__iand__({1, 2}, {2})); T(lambda: bytearray.__iadd__(bytearray(b"a"), b"z"))
T(lambda: list.__iadd__(LI([1]), (5, 6))); T(lambda: set.__isub__(SI([1, 2]), {1})); T(lambda: set.__ixor__(SI([1]), {1, 2}))
T(lambda: bytearray.__imul__(BI(b"ab"), 2)); T(lambda: dict.__ior__({}, [("a", 1)])); T(lambda: set.__ior__(SI([1]), [2]))
''',
    # NB6: complex() honours __complex__ / __float__ / __index__ in CPython order (one- and two-argument forms, keywords), float() / int() / bool() on boxes with user dunders
    "nb6_complex_protocol": '''
import math
def T(f):
    try:
        r = f()
        print(repr(r), type(r).__name__)
    except Exception as e:
        print(type(e).__name__, e)
class Cx(int):
    def __complex__(self): return 7j
class Fl(float):
    def __float__(self): return 9.5
class Fc(float):
    def __complex__(self): return 3j
class Ii(int):
    def __index__(self): return 4
    def __int__(self): return 6
    def __float__(self): return 8.5
class In(int):
    def __int__(self): return 11
class Bo(int):
    def __bool__(self): return False
class Le(list):
    def __len__(self): return 0
class Lb(list):
    def __bool__(self): return True
class Sb(str):
    def __len__(self): return 0
class Sf(str):
    def __float__(self): return 1.25
    def __int__(self): return 3
    def __complex__(self): return 5j
class C:
    def __complex__(self): return 2j
class CF:
    def __float__(self): return 4.5
class CI:
    def __index__(self): return 7
class CInt:
    def __int__(self): return 13
class Fi(float):
    def __index__(self): return 5
    def __int__(self): return 12
class Bad(int):
    def __complex__(self): return 1
for f in [lambda: complex(Cx(1)), lambda: complex(Fl(1.0)), lambda: complex(Fc(1.0)), lambda: complex(Ii(1)), lambda: complex(C()), lambda: complex(CF()), lambda: complex(CI()),
          lambda: complex(Cx(1), 1), lambda: complex(1, Cx(1)), lambda: complex(Fl(1.0), Fl(2.0)), lambda: complex(Sf("1")), lambda: complex(Bad(1)), lambda: complex(CInt()),
          lambda: float(Fl(1.0)), lambda: float(Ii(1)), lambda: float(In(1)), lambda: float(Cx(1)), lambda: float(CF()), lambda: float(CI()), lambda: float(Sf("2.0")),
          lambda: int(Ii(1)), lambda: int(In(1)), lambda: int(Fl(2.7)), lambda: int(Fi(2.7)), lambda: int(CInt()), lambda: int(CI()), lambda: int(Sf("5")),
          lambda: bool(Bo(5)), lambda: bool(Le([1])), lambda: bool(Lb([])), lambda: bool(Sb("a")), lambda: not Bo(5), lambda: "y" if Le([1]) else "n", lambda: "y" if Bo(1) else "n",
          lambda: len(Le([1])), lambda: len(Sb("ab")), lambda: round(Fl(1.0)), lambda: abs(Fl(-1.0)), lambda: [1, 2, 3, 4, 5, 6][Ii(1)], lambda: list(range(Ii(1))),
          lambda: hex(Ii(1)), lambda: "%d" % Ii(1), lambda: "%f" % Fl(1.0), lambda: f"{Fl(1.0)}", lambda: str(Fl(1.0)), lambda: Fl(1.0) + 1, lambda: Cx(1) + 1j,
          lambda: math.sqrt(Fl(4.0)), lambda: math.floor(Fi(2.7)), lambda: Ii(1) + 0, lambda: complex(Fl(1.0)).real, lambda: [x for x in [Bo(1), Le([1]), 0] if x]]:
    T(f)
def T(f):
    try:
        r = f()
        print(repr(r), type(r).__name__)
    except Exception as e:
        print(type(e).__name__, e)
class C:
    def __complex__(self): return 2j
class CF:
    def __float__(self): return 4.5
class CI:
    def __index__(self): return 7
class CN: pass
class CBad:
    def __complex__(self): return 1.5
class CFBad:
    def __float__(self): return 1
class Cs(complex): pass
class CC:
    def __complex__(self): return Cs(3j)
class Fl(float):
    def __float__(self): return 9.5
    def __complex__(self): return 4j
class Big(int): pass
for f in [lambda: complex(C()), lambda: complex(CF()), lambda: complex(CI()), lambda: complex(CN()), lambda: complex(CBad()), lambda: complex(CFBad()),
          lambda: complex(1, C()), lambda: complex(1, CF()), lambda: complex(1, CI()), lambda: complex(1, CN()), lambda: complex(C(), C()), lambda: complex(CF(), CI()),
          lambda: complex("1", 2), lambda: complex(1, "2"), lambda: complex(None), lambda: complex(1, None), lambda: complex([1]), lambda: complex(Cs(1+2j)), lambda: complex(1j, 1j),
          lambda: complex(2**1100), lambda: complex(Big(5)), lambda: complex(True, False), lambda: complex(Fl(1.0)), lambda: complex(1, Fl(1.0)), lambda: complex(Cs(2j), 1),
          lambda: complex(CC()), lambda: complex(real=1, imag=2), lambda: complex(imag=3), lambda: complex(1.5, 2**1100), lambda: complex(CF(), 1j)]:
    T(f)
class C:
    def __complex__(self): return 2j
class Fl(float):
    def __float__(self): return 9.5
class Ii(int):
    def __float__(self): return 8.5
    def __index__(self): return 4
for f in [lambda: complex(C(), 1), lambda: complex(Fl(1.0), 0), lambda: complex(Ii(1), 0), lambda: complex(Ii(1)), lambda: complex(Fl(1.0))]:
    try: print(f())
    except Exception as e: print(type(e).__name__, e)
for f in [lambda: complex(x=1), lambda: complex(1, real=2), lambda: complex(1, 2, imag=3), lambda: complex(1, 2, 3), lambda: complex(real="1j"), lambda: complex(imag="1")]:
    try: print(f())
    except Exception as e: print(type(e).__name__, e)
for f in [lambda: complex(8.0), lambda: complex(8.0, 2.0), lambda: complex(1, 2.0), lambda: complex(2.0, 1), lambda: complex(0.0, -0.0), lambda: 8.0 + 2j, lambda: complex(True, 2.0), lambda: complex(-0.0, 0.0), lambda: complex(1j, -0.0), lambda: complex(-0.0)]:
    try: print(repr(f()))
    except Exception as e: print(type(e).__name__, e)
''',
    # SF1 / SF2: calling a generic alias in every call shape constructs its origin; builtin classmethods through an instance (a user override included)
    "sf1_sf2_alias_classmethods": '''
def T(f):
    try:
        r = f()
        print(repr(r), type(r).__name__)
    except Exception as e:
        print(type(e).__name__, e)
Vec = list[int]
vec = list[int]
def mk(a): return a([1])
D = dict[str, int]
for f in [lambda: Vec([1, 2]), lambda: vec([1]), lambda: list[int](), lambda: mk(Vec), lambda: D(a=1), lambda: dict[str, int]([("a", 1)]), lambda: tuple[int, ...]((1, 2)),
          lambda: set[int]([1]), lambda: frozenset[int]([1]), lambda: type[int](3), lambda: list[int]("ab")]:
    T(f)
class I(int): pass
class B(int): pass
class D2(dict):
    @classmethod
    def fromkeys(cls, it, v=None): return "USERFK"
class By(bytes): pass
class S(str): pass
class Dd(dict): pass
for f in [lambda: I(3).from_bytes(b"\\x02", "little"), lambda: B(1).from_bytes(b"\\x01\\x00", "big"), lambda: D2().fromkeys("ab"), lambda: D2.fromkeys("ab"),
          lambda: By(b"a").fromhex("41"), lambda: S("a").maketrans("a", "b"), lambda: Dd().fromkeys("ab", 1), lambda: (5).from_bytes(b"\\x03", "big"), lambda: {}.fromkeys("a"),
          lambda: b"".fromhex("42"), lambda: "".maketrans("x", "y")]:
    T(f)
def T(f):
    try:
        r = f()
        print(repr(r), type(r).__name__)
    except Exception as e:
        print(type(e).__name__, e)
Vec = list[int]
vec = list[int]
def mk(a): return a([1])
D = dict[str, int]
for f in [lambda: Vec([1, 2]), lambda: vec([1]), lambda: list[int](), lambda: mk(Vec), lambda: D(a=1), lambda: dict[str, int]([("a", 1)]), lambda: tuple[int, ...]((1, 2)),
          lambda: set[int]([1]), lambda: frozenset[int]([1]), lambda: type[int](3), lambda: list[int]("ab"), lambda: callable(Vec), lambda: Vec == list[int],
          lambda: Vec != list[str], lambda: hash(Vec) == hash(list[int]), lambda: {Vec: 1}[list[int]], lambda: str(Vec), lambda: f"{Vec}", lambda: [Vec, D], lambda: Vec.__origin__,
          lambda: Vec.__args__, lambda: bool(Vec), lambda: Vec is Vec, lambda: Vec([1]) == [1], lambda: type(Vec([1])).__name__, lambda: repr(type[int])]:
    T(f)
class X(list[int]):
    pass
class Y(dict[str, int]):
    def __init__(self, **k): super().__init__(**k)
print(X([1]), type(X([1])).__name__, Y(a=1), isinstance(X(), list), X.__mro__[1] is list)
print(type(Vec))
''',
}


@pytest.mark.parametrize("name", sorted(SPOTS))
def test_r2_spot(name: str, tmp_path: Path):
    py, outs = run_three(name, SPOTS[name].lstrip("\n"), tmp_path)
    for path, r in outs.items():
        assert r.returncode == 0, f"{name} [{path}]:\n{r.stdout[-500:]}\n{r.stderr[-2000:]}"
        assert r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n"), \
            f"{name} [{path}]\n  CPython   : {py.stdout!r}\n  PythScribe: {r.stdout!r}"


# ---- one mutant per class: the ONE authority each r2 fix routes through, reverted ---------------
# (file under runtime/src, original text, mutant text, SPOT)
MUTANTS = {
    # NB1: the set operators answer through the method twins again (a user `union` override wins)
    "nb1_store_is_twin": ("runtime.js",
                          "export function __pySetOr(a, b) { return pySetUnion__impl(a, [b]); }",
                          "export function __pySetOr(a, b) { return pySetUnion$1(a, b); }",
                          "nb1_set_dict_operators"),
    # NB1 sibling: a subclass operand skips the special-method protocol (the storage fast arm first)
    "nb1_protocol_skipped": ("operators.js",
                             "    if (a.__pysub__ !== undefined || b.__pysub__ !== undefined) {\n        const r = __pyBinDunder(a, b, name, rname);",
                             "    if (false) {\n        const r = __pyBinDunder(a, b, name, rname);",
                             "nb1_dunder_priority"),
    # NB1 sibling: `d |= x` updates through the receiver's (overridable) method twin
    "nb1_dict_ior_twin": ("runtime.js",
                          "export function __pyDictIor(d, x) { pyUpdate__f_dict(d, x, __FE_EMPTY_KW); return d; } // (the fast entry's own call)",
                          "export function __pyDictIor(d, x) { pyUpdate$1(d, x); return d; }",
                          "nb1_set_dict_operators"),
    # NB2: a str literal pattern compared by identity (the removed fact-licensed `===` row)
    "nb2_str_identity": ("runtime.js",
                         "    if ((ts === \"string\" || ts === \"number\") && (tv === \"string\" || tv === \"number\")) return false;\n    return pyBool(pyEq(s, v));",
                         "    if (tv === \"string\") return false;\n    return pyBool(pyEq(s, v));",
                         "nb2_match_eq"),
    # NB3: the `.Nf` sink coerces an object without __format__ to a number again
    "nb3_fixed_coerces": ("runtime.js",
                          "&& !(x !== null && typeof x === \"object\" && x.__pyfloat__ === true) && !runtimeReal) {",
                          "&& !(x !== null && typeof x === \"object\" && x.__pyfloat__ === true) && !runtimeReal && __pyTypeMeth(x, \"__format__\") !== undefined) {",
                          "nb3_fixed_format"),
    # NB4: the keyword carrier passed positionally to __new__ / __init__ (no per-callee binding)
    "nb4_kw_positional": ("runtime.js",
                          "    if (n === 0 || !__pyIsKw(args[n - 1])) return args;\n    return __pyKwArgs(f, Array.prototype.slice.call(args, 0, n - 1), args[n - 1]);",
                          "    return args;",
                          "nb4_ctor_kwargs"),
    # NB4 sibling: tuple / frozenset / float reject keywords even with the class's own __init__
    "nb4_kw_rule_off": ("runtime.js",
                        "        && __pySubHasUserInit(cls)) {",
                        "        && false) {",
                        "nb4_builtin_kw_rules"),
    # NB5: the in-place hook ignores the base call's bypass (re-enters the override)
    "nb5_hook_reenters": ("operators.js",
                          "    return m !== undefined && a === __PY_SUBREG.bypass ? undefined : m;",
                          "    return m;",
                          "nb5_inplace_base"),
    # NB6: complex() skips __complex__
    "nb6_no_complex_hook": ("operators.js",
                            # (RELPREP2 A3: re-anchored -- #530 r3 reads the TYPE's slot, __pyTypeSlot)
                            "    const c = __pyTypeSlot(v, \"__complex__\");\n    if (c === undefined) return undefined;",
                            "    const c = undefined;\n    if (c === undefined) return undefined;",
                            "nb6_complex_protocol"),
    # SF1: a generic alias is a plain (uncallable) object again
    "sf1_alias_object": ("runtime.js",
                         "    const f = __PY_STAMP.fresh(function (...a) { return __pyCall(origin, a); });",
                         "    const f = {};",
                         "sf1_sf2_alias_classmethods"),
    # SF2: the builtin classmethods are absent through an instance
    "sf2_no_instance_forward": ("runtime.js",
                                "        if (!(name in R.prototype)) {",
                                "        if (false) {",
                                "sf1_sf2_alias_classmethods"),
}


def _mutated_runtime(tmp_path: Path, fname: str, old: str, new: str) -> Path:
    rt = tmp_path / "rt"
    shutil.copytree(RUNTIME_SRC, rt)
    f = rt / fname
    text = f.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"the original text is not exactly once in {fname}: {old[:60]!r}"
    f.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    return rt


@pytest.mark.parametrize("mutant", sorted(MUTANTS))
def test_r2_mutant_goes_red(mutant: str, tmp_path: Path):
    fname, old, new, spot = MUTANTS[mutant]
    # (the SPOT is GREEN unmutated: test_r2_spot; so a RED here is the mutated authority's)
    rt = _mutated_runtime(tmp_path, fname, old, new)
    py, outs = run_three(spot, SPOTS[spot].lstrip("\n"), tmp_path, runtime=rt, paths=("compile",))
    r = outs["compile"]
    same = r.returncode == 0 and r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n")
    assert not same, f"mutant {mutant} stayed GREEN on {spot}: the SPOT would be vacuous"


# ---- the B1 accessor arm: a class attribute named like a representation STORAGE attribute ---------
# (`size` of set / frozenset / dict, `length` / `byteLength` / `buffer` of bytes / bytearray, an
# array's `length`, a complex's `real`) cannot be shielded (a property read cannot tell the runtime
# from Python) -- it is refused LOUDLY at class creation, never a silent `len(s)` of a function.
ACCESSOR_CASES = [
    ("set", "size"), ("frozenset", "size"), ("dict", "size"), ("bytes", "length"), ("bytearray", "byteLength"),
    ("bytes", "buffer"), ("list", "length"), ("complex", "real"),
]
ACCESSOR_ASSIGN = "class X(set): pass\nX.size = lambda self: 1\nprint(len(X([1, 2])))\n"


def _refusal_run(tmp_path: Path, src: str, runtime: Path, tag: str):
    pyths = _pyths()
    gate_node()
    p = tmp_path / f"acc_{tag}.py"
    p.write_text(src, encoding="utf-8")
    outs = {"run": _run([pyths, "run", p], tmp_path)} if runtime == RUNTIME_SRC else {}
    out = tmp_path / f"acc_{tag}.mjs"
    c = _compile_against(pyths, p, runtime, out)
    outs["compile"] = c if c.returncode != 0 else _run(["node", out], tmp_path)
    return outs


def _accessor_program(base: str, name: str) -> str:
    return f"class X({base}):\n    def {name}(self): return 'USER'\nx = X()\nprint(len(x))\n"


@pytest.mark.parametrize("base,name", ACCESSOR_CASES + [("set", "<assign>")])
def test_r2_accessor_refusal(base: str, name: str, tmp_path: Path):
    src = ACCESSOR_ASSIGN if name == "<assign>" else _accessor_program(base, name)
    for path, r in _refusal_run(tmp_path, src, RUNTIME_SRC, f"{base}_{name.strip('<>')}").items():
        assert r.returncode != 0, f"{base}.{name} [{path}] was not refused:\n{r.stdout}"
        assert "is not supported (it is the name of the" in r.stderr and "storage attribute" in r.stderr, \
            f"{base}.{name} [{path}]: {r.stderr[-800:]}"


def test_r2_accessor_refusal_mutant_goes_red(tmp_path: Path):
    rt = _mutated_runtime(tmp_path, "runtime.js",
                          "function __pySubAccessorRefuse(kind, name) {\n    throw new NotImplementedError(",
                          "function __pySubAccessorRefuse(kind, name) {\n    if (false) throw new NotImplementedError(")
    r = _refusal_run(tmp_path, _accessor_program("set", "size"), rt, "mut")["compile"]
    assert r.returncode == 0 and "storage attribute" not in r.stderr, "the refusal mutant did not change the outcome"
