"""609c r3 final fixes (reviews/609c_r3_check_fable.md): R3-B1 -- the reflected special method of a
right operand pre-empted a builtin LEFT operand's slot when the right's class is NOT a subtype of the
left's. THE rule (CPython binary_op1 / do_richcompare) lives in operators.js: `__pyProperSub` (the
builtin-aware subtype test), `__pyLeftSlotFamily` (binary operators, in `__pyBinDunder`) and
`__pyLeftCmpTakes` (pyEq / pyNe / pyLt / pyLe / pyGt / pyGe). The SPOTs were RED on 59e92eeb (both
paths) and are GREEN on both shipped paths vs `py -3.14`; each mutant reverts the rule on a copy of
runtime/src and must turn its SPOT RED. (P1, the match cross-kind fast exit, is perf only: its
semantics are pinned by test_609c_r2.py nb2_match_eq.)
"""
from __future__ import annotations

from pathlib import Path

import pytest

from test_609c_differential import run_three
from test_609c_r2 import _mutated_runtime

SPOTS = {
    # R3-B1: a builtin LEFT operand's slot runs before a NON-subtype right's reflected method (CPython binary_op1 / do_richcompare): set / frozenset / dict operators and comparisons with sibling / frozenset-vs-set / right-only-__ror__ subclasses, the subtype controls (reflected wins), the numeric twins (`1.5 + IO(2)`, `True + IO(2)`, `2.0 == IO(2)`; `1 + FL(2.0)` stays the float's reflected), str / list / tuple compares, in-place forms
    "r3b1_slot_priority": '''
def T(f):
    try:
        r = f()
        print(sorted(r) if isinstance(r, (set, frozenset)) and not isinstance(r, str) else repr(r), type(r).__name__)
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
    def __lt__(self, o): return "LT"
    def __gt__(self, o): return "GT"
    def __le__(self, o): return "LE"
    def __ge__(self, o): return "GE"
    def __eq__(self, o): return "EQ"
    def __ne__(self, o): return "NE"
    __hash__ = None
class FO(frozenset):
    def __ror__(self, o): return "FROR"
    def __rand__(self, o): return "FRAND"
    def __gt__(self, o): return "FGT"
    def __eq__(self, o): return "FEQ"
    __hash__ = frozenset.__hash__
class SX(set): pass
class SO2(SX):
    def __ror__(self, o): return "SO2-ROR"
    def __gt__(self, o): return "SO2-GT"
class RO(set):
    def __ror__(self, o): return "ONLY-ROR"
class DO(dict):
    def __ror__(self, o): return "DROR"
    def __or__(self, o): return "DOR"
    def __eq__(self, o): return "DEQ"
class DX(dict): pass
class LO(list):
    def __radd__(self, o): return "LRADD"
    def __gt__(self, o): return "LGT"
    def __eq__(self, o): return "LEQ"
class TO(tuple):
    def __gt__(self, o): return "TGT"
    def __eq__(self, o): return "TEQ"
class IO(int):
    def __radd__(self, o): return "IRADD"
    def __rmul__(self, o): return "IRMUL"
    def __rsub__(self, o): return "IRSUB"
    def __gt__(self, o): return "IGT"
    def __eq__(self, o): return "IEQ"
    def __ror__(self, o): return "IROR"
    __hash__ = int.__hash__
class FL(float):
    def __radd__(self, o): return "FRADD"
    def __gt__(self, o): return "FLGT"
    __hash__ = float.__hash__
class SS(str):
    def __radd__(self, o): return "SRADD"
    def __gt__(self, o): return "SGT"
    def __eq__(self, o): return "SEQ"
    __hash__ = str.__hash__
so = SO([1]); fz = frozenset([2]); st = {2}; sx = SX([3]); fo = FO([1]); ro = RO([5]); so2 = SO2([4])
rows = [
    lambda: fz | so, lambda: fz & so, lambda: fz - so, lambda: fz ^ so, lambda: fz < so, lambda: fz > so, lambda: fz <= so, lambda: fz >= so,
    lambda: fz == so, lambda: fz != so, lambda: st | fo, lambda: st & fo, lambda: st < fo, lambda: st > fo, lambda: st == fo, lambda: st != fo,
    lambda: sx | so, lambda: sx & so, lambda: sx < so, lambda: sx > so, lambda: sx == so, lambda: sx | ro, lambda: fz | ro, lambda: st | ro,
    lambda: st | so, lambda: st & so, lambda: st - so, lambda: st ^ so, lambda: st < so, lambda: st > so, lambda: st == so, lambda: st != so,
    lambda: fz | fo, lambda: fz & fo, lambda: fz > fo, lambda: fz == fo, lambda: sx | so2, lambda: sx > so2, lambda: so | st, lambda: so < st,
    lambda: fo | st, lambda: fo | so, lambda: so | fo, lambda: so2 | sx, lambda: ro | st, lambda: ro | fz,
    lambda: DX(a=1) | DO(b=2), lambda: {"a": 1} | DO(b=2), lambda: DO(b=2) | DX(a=1), lambda: DX(a=1) == DO(a=1), lambda: {"a": 1} == DO(a=1), lambda: DX(a=1) != DO(a=1),
    lambda: [1] + LO([2]), lambda: [1] < LO([2]), lambda: [1] == LO([1]), lambda: (1,) < TO((2,)), lambda: (1,) == TO((1,)), lambda: [1] > LO([0]),
    lambda: 1.5 + IO(2), lambda: True + IO(2), lambda: 5 + IO(2), lambda: 2.5 * IO(2), lambda: 1.5 - IO(1), lambda: 1.5 < IO(2), lambda: 1.5 > IO(2),
    lambda: 2.0 == IO(2), lambda: True == IO(1), lambda: 1 == IO(1), lambda: True | IO(2), lambda: 3 | IO(4), lambda: 1.5 != IO(2),
    lambda: 1 + FL(2.0), lambda: 2.5 + FL(1.0), lambda: 1 < FL(2.0), lambda: 2.5 < FL(3.0), lambda: "a" + SS("b"), lambda: "a" < SS("b"), lambda: "a" == SS("a"),
    lambda: [2] * IO(2), lambda: "ab" * IO(2),
]
for i, f in enumerate(rows):
    print(i, end=' ')
    T(f)
x = frozenset([2]); x |= so; print(sorted(x), type(x).__name__)
x = frozenset([2]); x -= so; print(sorted(x), type(x).__name__)
x = frozenset([2]); x &= fo; print(sorted(x), type(x).__name__)
x = {2}; x |= so; print(sorted(x), type(x).__name__)
d = DX(a=1); d |= DO(b=2); print(dict.__repr__(d), type(d).__name__)
''',
    # R3-B1: the reviewer's repro verbatim (sets printed sorted: set display order is a separate, pre-existing repr difference)
    "r3b1_review_repro": '''
def R(x): return sorted(x) if isinstance(x, (set, frozenset)) else x
class QSO(set):
    def __or__(self, o): return "OR"
    def __ror__(self, o): return "ROR"
    def __rand__(self, o): return "RAND"
    def __rsub__(self, o): return "RSUB"
    def __rxor__(self, o): return "RXOR"
    def __lt__(self, o): return "LT"
    def __gt__(self, o): return "GT"
class QFO(frozenset):
    def __ror__(self, o): return "FROR"
class QSX(set): pass
class QRO(set):
    def __ror__(self, o): return "ONLY-ROR"
class QDO(dict):
    def __ror__(self, o): return "DROR"
class QDX(dict): pass
qso = QSO([1]); fz = frozenset([2]); st = {2}; sx = QSX([3])
print(R(fz | qso), R(fz & qso), R(fz - qso), R(fz ^ qso))          # left: plain frozenset; QSO is not a frozenset subtype
print(R(fz < qso), R(fz > qso), R(fz <= qso))
print(R(st | QFO([1])), R(st < QFO([1])))                  # left: plain set; QFO is not a set subtype
print(R(sx | qso), R(sx < qso), R(sx | QRO([5])), R(fz | QRO([5])))  # sibling subclasses; right has only __ror__
print(R(st | qso), R(fz | QFO([1])), R(sx | qso) if False else "-")  # (control) subtype right: reflected wins
x = frozenset([2]); x |= qso; print(R(x), type(x).__name__)
print(R(QDX(a=1) | QDO(b=2)))
''',
}


@pytest.mark.parametrize("name", sorted(SPOTS))
def test_r3_spot(name: str, tmp_path: Path):
    py, outs = run_three(name, SPOTS[name].lstrip("\n"), tmp_path)
    for path, r in outs.items():
        assert r.returncode == 0, f"{name} [{path}]:\n{r.stdout[-500:]}\n{r.stderr[-2000:]}"
        assert r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n"), \
            f"{name} [{path}]\n  CPython   : {py.stdout!r}\n  PythScribe: {r.stdout!r}"


MUTANTS = {
    # the binary operators: the left builtin's slot never runs first (the r2 behaviour)
    "r3_binary_slot_off": ("operators.js",
                           "    if (__pyLeftIsBuiltin(a, am) && b !== null && typeof b === \"object\" && !__pyProperSub(b, a)) {",
                           "    if (false) {",
                           "r3b1_slot_priority"),
    # the subtype test drops the builtin kind (a frozenset subclass counts as a set subtype)
    "r3_subtype_by_instanceof": ("operators.js",
                                 "    const ka = __pyExactKind(a);\n    return ka !== null && ka === __pySubKind(b); // a builtin subclass of a's exact type",
                                 "    return a !== null && typeof a === \"object\" && b instanceof a.constructor;",
                                 "r3b1_review_repro"),
    # the comparisons: the right's reflected method is consulted for a builtin left again
    "r3_cmp_slot_off": ("operators.js",
                        "    return fa !== null && fa === __pyOpFamily(b) && (eq || fa !== \"dict\") && !__pyIntTakesFloat(a, b) && !__pyProperSub(b, a);",
                        "    return false;",
                        "r3b1_slot_priority"),
}


@pytest.mark.parametrize("mutant", sorted(MUTANTS))
def test_r3_mutant_goes_red(mutant: str, tmp_path: Path):
    fname, old, new, spot = MUTANTS[mutant]
    rt = _mutated_runtime(tmp_path, fname, old, new)
    py, outs = run_three(spot, SPOTS[spot].lstrip("\n"), tmp_path, runtime=rt, paths=("compile",))
    r = outs["compile"]
    same = r.returncode == 0 and r.stdout.replace("\r\n", "\n") == py.stdout.replace("\r\n", "\n")
    assert not same, f"mutant {mutant} stayed GREEN on {spot}: the SPOT would be vacuous"
