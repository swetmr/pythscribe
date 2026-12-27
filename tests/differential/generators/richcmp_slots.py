"""A shared diffkit generator: THE rich-comparison protocol (#639), every comparison slot state x every operator x
operand classes (subclasses included) x complex, with the order of the slot calls observed.

What CPython answers is decided by `object.c:do_richcompare` (the reflected slot first when the right operand's type
is a proper subtype of the left's, the left slot, the reflected slot once unless already asked, then identity for
== / != and a TypeError for ordering) and `typeobject.c:slot_tp_richcompare` (the slot is found by the type lookup
WHATEVER its value: a method is called, any other value is called with the other operand, so `None` raises), with
`object.__ne__` inverting the `__eq__` slot, and `complexobject.c:complex_richcompare` (NotImplemented for a
non-number, an exact int comparison). The axes are those branches:

  slot matrix   one class per (slot, state): slot in __eq__ __ne__ __lt__ __le__ __gt__ __ge__, state in a method
                answering a value / answering NotImplemented / raising, the slot set to None, set to a callable
                instance; plus a class with no slot. Each is crossed with every operator, both orders, against the
                REFERENCE operands: an int, a float, a str, None, a complex, a Fraction, an int-subclass instance,
                another instance of the same class, an instance of a subclass that inherits the slots, of a subclass
                that overrides all six, and of an unrelated class that logs all six. Every slot call is logged (owner
                class, receiver type, operand type), so the CALL ORDER is observed, not only the answer.
  catalogue     the classes whose slot is None / answers NotImplemented / answers a value (`__eq__`, `__ne__`,
                `__lt__`) against EVERY cell of the shared edge-value catalogue (`K.require`), every operator, both orders
  complex       complex cells (0j, 1+0j, -0.0+0j, 1j, 2**53, 1e308, NaN parts, a complex subclass with and without its
                own `__eq__`) against every catalogue cell, == != < >=, both orders
  rebind        do_richcompare looks each slot up when it reaches that call (slot_tp_richcompare's lookup), so a
                slot an EARLIER call changes is seen as it is then: every operator x the type relation (one class,
                unrelated, right a proper subtype with its own slots / inheriting them, left a subtype) x which slot
                call (1st, 2nd) changes x the class (left's, right's) x the slot (the operator, its swap, `__eq__`,
                `__ne__`) x the change (a new method, one answering NotImplemented, None, deleted) x what the changing
                call answers (NotImplemented, a value); for == / != also classes with `__eq__` only (object.__ne__
                reads `__eq__` when called), and classes defining only the operator's own slot (the reflected slot is
                absent when the order is decided). Every slot call is logged.
  lookup        slot_tp_richcompare looks each slot up INSIDE its call, and lookup_maybe_method BINDS a descriptor
                there, once, with the instance: a comparison slot that is a property (a class-body `@property`, a
                `property` object as a class attribute, a property assigned after the class was created, a getter
                raising AttributeError, a getter reading `self`) on the left's class / the right's, for every operator,
                the type relations (one class, unrelated, right a proper subtype, left a subtype, the same object,
                None on either side), every class defining all six slots or only the property; the getter may mutate
                the slots DURING the lookup (every other slot of both classes, or its own slot); the bound callable
                answers NotImplemented or a value. Every getter call, bound call and slot call is logged, so the
                lookup COUNT and moment are observed (`!=` also with the property on `__eq__`: object.__ne__)
  access paths  containers (`in`, list / tuple ==, index / count / remove, dict / set probe with an equal hash),
                sorted / min / max, `operator.eq` / `operator.lt`, a `match` value pattern, a slot assigned after the
                class was created, a variable / parameter / element / attribute receiver

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/richcmp_slots.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/richcmp_slots.py \
      --main-pyths <main pyths> --main-repo <main tree>

PINS: `richcmp_slots.pins.json` (rows known to differ, each with its reason). `RICHCMP_SLOTS_BOOTSTRAP=1` runs the
rows unpinned.
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

K = diffkit.catalogue
PINS = HERE / "richcmp_slots.pins.json"
LANES = ("compile", "run")
BOOTSTRAP = os.environ.get("RICHCMP_SLOTS_BOOTSTRAP") == "1"

_STRUCT_F = '''import struct


def _f(h):
    return struct.unpack(">d", bytes.fromhex(h))[0]
'''
assert K.SETUP.count(_STRUCT_F) == 1, "the catalogue setup changed: re-derive richcmp_slots' float constructor"
# (no `struct` in the JS runtime's standard library: every catalogue bit pattern from float arithmetic; a NaN keeps
# its sign, its payload is not observed by a comparison)
_PLAIN_F = '''import math as _m


def _f(h):
    v = {"0000000000000000": 0.0, "3ff0000000000000": 1.0, "3fe0000000000000": 0.5, "7e37e43c8800759c": 1e300,
         "0000000000000001": 5e-324, "7ff0000000000000": float("inf")}
    if h in v:
        return v[h]
    if h[0] in "89abcdef":
        return -_f("%x" % (int(h[0], 16) - 8) + h[1:])
    return float("nan")
'''

SLOTS = ["eq", "ne", "lt", "le", "gt", "ge"]
STATES = ["val", "ni", "raise", "none", "call"]
OPS = {"==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}


def _class_src(slot, state):
    name = f"S_{slot}_{state}"
    body = "    __repr__ = _plain_repr\n"
    if state == "val":
        body += (f"    def __{slot}__(self, o):\n        LOG.append(('{name}', type(self).__name__, type(o).__name__))\n"
                 f"        return '{slot}'\n")
    elif state == "ni":
        body += (f"    def __{slot}__(self, o):\n        LOG.append(('{name}', type(self).__name__, type(o).__name__))\n"
                 "        return NotImplemented\n")
    elif state == "raise":
        body += (f"    def __{slot}__(self, o):\n        LOG.append(('{name}', type(self).__name__, type(o).__name__))\n"
                 f"        raise ValueError('{name}')\n")
    elif state == "none":
        body += f"    __{slot}__ = None\n"
    elif state == "call":
        body += f"    __{slot}__ = _Call('{name}')\n"
    if slot == "eq":
        body += "    def __hash__(self):\n        return 7\n"  # keep the instances hashable (a class binding __eq__ loses __hash__)
    src = f"class {name}:\n{body}\n\n"
    src += f"class {name}_Sub({name}):\n    pass\n\n\n"
    ov = "".join(f"    def __{s}__(self, o):\n        LOG.append(('{name}_Ov.{s}', type(self).__name__, type(o).__name__))\n"
                 f"        return 'ov_{s}'\n" for s in SLOTS)
    src += f"class {name}_Ov({name}):\n{ov}\n\n"
    return src


SETUP = K.SETUP.replace(_STRUCT_F, _PLAIN_F) + r'''
import operator
import json
from fractions import Fraction
LOG = []


class SetSub(set):
    pass


class _Call:
    def __init__(self, tag):
        self.tag = tag

    def __call__(self, o):
        LOG.append((self.tag, 'call', type(o).__name__))
        return 'called'


class Plain:
    __repr__ = _plain_repr


class Plain_Sub(Plain):
    pass


class Logger:
    __repr__ = _plain_repr

    def __eq__(self, o):
        LOG.append(('Logger.eq', type(self).__name__, type(o).__name__))
        return NotImplemented

    def __ne__(self, o):
        LOG.append(('Logger.ne', type(self).__name__, type(o).__name__))
        return NotImplemented

    def __lt__(self, o):
        LOG.append(('Logger.lt', type(self).__name__, type(o).__name__))
        return NotImplemented

    def __le__(self, o):
        LOG.append(('Logger.le', type(self).__name__, type(o).__name__))
        return NotImplemented

    def __gt__(self, o):
        LOG.append(('Logger.gt', type(self).__name__, type(o).__name__))
        return NotImplemented

    def __ge__(self, o):
        LOG.append(('Logger.ge', type(self).__name__, type(o).__name__))
        return NotImplemented

    def __hash__(self):
        return 7


class CEq(complex):
    def __eq__(self, o):
        LOG.append(('CEq.eq', type(self).__name__, type(o).__name__))
        return 'ceq'

    def __hash__(self):
        return 3


class HashOneNoEq:
    __repr__ = _plain_repr
    __eq__ = None

    def __hash__(self):
        return 1


class S_eq_desc:
    __repr__ = _plain_repr
    __eq__ = property(lambda self: 'bound')

    def __hash__(self):
        return 7


def _attr_err(self):
    raise AttributeError('no')


def _val_err(self):
    raise ValueError('getter')


class S_eq_prop_call:
    __repr__ = _plain_repr
    __eq__ = property(lambda self: (lambda o: ('prop', type(o).__name__)))
    __lt__ = property(lambda self: (lambda o: ('plt', type(o).__name__)))

    def __hash__(self):
        return 7


class S_eq_prop_none:
    __repr__ = _plain_repr
    __eq__ = property(None)

    def __hash__(self):
        return 7


class S_eq_prop_attr:
    __repr__ = _plain_repr
    __eq__ = property(_attr_err)

    def __hash__(self):
        return 7


class S_eq_prop_err:
    __repr__ = _plain_repr
    __eq__ = property(_val_err)

    def __hash__(self):
        return 7


class Bm:
    def m(self):
        return 1


BM = Bm()


class Late:
    __repr__ = _plain_repr


Late.__eq__ = None


class Holder:
    def __init__(self, v):
        self.v = v


def _id(v):
    return v


def _o(v):
    if isinstance(v, type):
        return ('class', v.__name__)
    if type(v) is tuple:
        return tuple(_o(x) for x in v)
    if type(v) is list:
        return [_o(x) for x in v]
    if type(v) in (int, float, complex, str, bool, type(None)):
        return v
    if isinstance(v, Fraction):
        return ('Fraction', v.numerator, v.denominator)
    return ('obj', type(v).__name__)


def _x(f):
    LOG.clear()
    try:
        r = _o(f())
    except Exception as e:
        r = ('raise', type(e).__name__, str(e))
    return (r, [tuple(t) for t in LOG])


def _match(v):
    match v:
        case 1:
            return 'one'
        case _:
            return 'other'
''' + "".join(_class_src(s, st) for s in SLOTS for st in STATES)

CLASSES = [f"S_{s}_{st}" for s in SLOTS for st in STATES] + ["Plain"]
REFS = {"int": "1", "float": "1.5", "str": "'a'", "none": "None", "cplx": "1j", "frac": "Fraction(1, 2)",
        "intsub": "IntSub(1)", "same": "{c}()", "sub": "{c}_Sub()", "ov": "{c}_Ov()", "logger": "Logger()"}
CAT_CLASSES = ["S_eq_none", "S_eq_ni", "S_eq_val", "S_ne_none", "S_lt_none", "S_lt_val"]
CPLX = {"c0": "0j", "c1": "(1+0j)", "cnz": "complex(-0.0, 0)", "cj": "1j", "c53": "complex(2**53)",
        "cbig": "complex(1e308)", "cnanr": "complex(float('nan'), 0)", "cnani": "complex(1, float('nan'))",
        "csub": "ComplexSub(1)", "ceq": "CEq(1)", "chj": "complex(0.5, 1.0)", "chnj": "complex(-0.5, -0.0)"}
PATHS = [
    "1 in [S_eq_none()]", "S_eq_none() in [1]", "[S_eq_none()] == [1]", "(1,) == (S_eq_none(),)", "[1].count(S_eq_none())",
    "[1].index(S_eq_none())", "(lambda l: (l.remove(S_eq_none()), l))([1])", "HashOneNoEq() in {1: 2}",
    "{1: 2}.get(HashOneNoEq(), 'missing')", "HashOneNoEq() in {1}", "1 in {HashOneNoEq()}", "len({1, HashOneNoEq()})",
    "(lambda x: [x] == [x])(S_eq_none())", "(lambda x: x in [x])(S_eq_none())", "(lambda x: x == x)(S_eq_none())",
    "sorted([S_lt_none(), S_lt_none()])", "sorted([S_gt_none(), S_gt_none()])", "min(S_lt_none(), S_lt_none())",
    "max(S_lt_none(), S_lt_none())", "operator.eq(1, S_eq_none())", "operator.ne(S_ne_none(), 1)",
    "operator.lt(1, S_gt_none())", "_match(S_eq_none())", "_match(S_eq_val())", "Late() == 1", "1 == Late()",
    "Late() != Late()", "_id(S_eq_none()) == _id(1)", "[S_eq_none()][0] == 1", "Holder(S_eq_none()).v == 1",
    "1 == Holder(S_eq_call()).v", "S_eq_none.__eq__", "S_eq_none().__eq__", "hash(S_eq_none())",
    "S_eq_none() is not None", "not S_eq_none()", "S_eq_val() != 1", "S_ne_val() == 1", "S_eq_ni() != S_eq_ni()",
    "S_eq_raise() != 1", "1 != S_eq_raise()", "S_lt_none() < S_lt_none_Sub()", "S_lt_none_Sub() > S_lt_none()",
    "S_lt_val() < S_lt_val_Sub()", "S_lt_val_Sub() < S_lt_val()", "S_lt_val() < S_lt_val_Ov()",
    "1j == Fraction(1)", "Fraction(1) == (1+0j)", "(1+0j) != Fraction(1)", "complex(2**53) == 2**53 + 1",
    "complex(1e308) == 10**400", "10**400 != complex(1e308)", "CEq(1) != 1", "1 != CEq(1)", "CEq(1) == 1",
    "(1+0j).__eq__('a')", "(1+0j).__ne__(1)", "(1+0j).__lt__(1)", "1j < 1", "(1+0j) == True", "(0j) == False",
    # CLASS objects: a base's class-body `__eq__ = None` is no slot of its subclass OBJECT (type's own == decides)
    "S_eq_none_Sub == 1", "1 == S_eq_none_Sub", "S_eq_none_Sub == S_eq_none", "S_eq_none_Sub != S_eq_none_Sub",
    "S_lt_none_Sub < S_lt_none_Sub", "S_eq_call_Sub == 1", "[S_eq_none_Sub] == [S_eq_none_Sub]",
    # a DESCRIPTOR (a property: a class defining __get__ is refused at compile time) bound to a comparison slot
    "S_eq_desc() == 1", "1 == S_eq_desc()", "S_eq_prop_call() == 1", "1 == S_eq_prop_call()", "S_eq_prop_call() < 2",
    "2 > S_eq_prop_call()", "S_eq_prop_none() == 1", "(lambda x: x == x)(S_eq_prop_none())", "S_eq_prop_attr() == 1",
    "S_eq_prop_attr() != 1", "S_eq_prop_err() == 1", "1 != S_eq_prop_err()",
]
# the builtin values whose OWN richcompare answers (the storage arms of every comparison operator), crossed pairwise
PAIRS = {"s_a": "'a'", "s_b": "'b'", "s_e": "''", "y_a": "b'a'", "y_b": "b'ab'", "ba": "bytearray(b'a')", "l1": "[1]",
         "l12": "[1, 2]", "t1": "(1,)", "t12": "(1, 2)", "st1": "{1}", "st12": "{1, 2}", "fs1": "frozenset({1})",
         "d1": "{'a': 1}", "d2": "{'a': 2}", "rg": "range(3)", "i1": "1", "f15": "1.5", "tr": "True", "is1": "IntSub(1)",
         "fsb": "FloatSub(1.5)", "ss": "StrSub('a')", "ls": "ListSub([1])", "ds": "DictSub({'a': 1})", "nn": "None",
         "ga": "list[int]", "ga2": "list[int]", "ob": "object", "ty": "type", "bm": "BM.m", "bm2": "BM.m", "fn": "len",
         "c1": "1j",
         # the remaining storage arms: two distinct float boxes of one value, unequal same-length containers, dicts of
         # different sizes, a dict against a JSON-built one (a non-string key), a set subclass, the `object` root of a
         # class's MRO, plain functions
         "f2": "float('2')", "f2b": "float('2')", "l2": "[2]", "y_c": "b'b'", "st2": "{2}", "d12": "{'a': 1, 'b': 2}",
         "di": "{1: 2}", "jd": "json.loads('{\"1\": 2}')", "ssub": "SetSub({1})", "mro": "Plain.__mro__[-1]",
         "pf": "_id", "pf2": "_plain_repr", "md": "operator", "um": "Bm.m", "um2": "Bm.m"}


RB_OPS = {"==": ("__eq__", "__eq__"), "!=": ("__ne__", "__ne__"), "<": ("__lt__", "__gt__"),
          "<=": ("__le__", "__ge__"), ">": ("__gt__", "__lt__"), ">=": ("__ge__", "__le__")}
RB_RELS = ("same", "unrel", "sub", "subinh", "sup")  # the expression: L() op L() / L() op R() / ... / R() op L()
RB_ACTS = ("fn", "ni", "none", "del")
_ALL6 = ("__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__")


def _rb_class(name, base, slots):
    head = f"    class {name}({base}):\n" if base else f"    class {name}:\n"
    body = "".join(f"        def {sl}(self, o):\n            return hit('{name}.{sl}', self, o)\n" for sl in slots)
    return head + "        __hash__ = object.__hash__\n" + body  # (hashable whatever the slots are)


def _rb_setup():
    """`_rb(op, rel, shape, k, tcls, tslot, act, ret)`: fresh classes L / R per row (no state between rows)."""
    src = _RB_HEAD
    shapes = [("all", _ALL6), ("eqonly", ("__eq__",))] + [(f"own{sl}", (sl,)) for sl in _ALL6 if sl != "__eq__"]
    for shape, slots in shapes:
        src += f"    if shape == '{shape}':\n"
        src += _indent(_rb_class("L", None, slots), 4)
        src += "        if rel in ('sub', 'sup'):\n"
        src += _indent(_rb_class("R", "L", slots), 8)
        src += "        elif rel == 'subinh':\n            class R(L):\n                pass\n"
        src += "        else:\n"
        src += _indent(_rb_class("R", None, slots), 8)
    src += "    a, b = (L(), L()) if rel == 'same' else ((R(), L()) if rel == 'sup' else (L(), R()))\n    try:\n"
    for i, op in enumerate(RB_OPS):
        src += f"        {'if' if i == 0 else 'elif'} op == '{op}':\n            r = _o(a {op} b)\n"
    src += ("    except Exception as e:\n        r = ('raise', type(e).__name__, str(e))\n"
            "    return (r, [tuple(t) for t in log])\n")
    return src


def _indent(text, n):
    return "".join(" " * n + line + "\n" for line in text.splitlines())


_RB_HEAD = '''

def _rb(op, rel, shape, k, tcls, tslot, act, ret):
    log = []
    st = [0]

    def change():
        C = L if tcls == 'L' else R
        if act == 'fn':
            def f(self, o):
                log.append(('new', type(self).__name__, type(o).__name__))
                return 'new'
            setattr(C, tslot, f)
        elif act == 'ni':
            def g(self, o):
                log.append(('ni2', type(self).__name__, type(o).__name__))
                return NotImplemented
            setattr(C, tslot, g)
        elif act == 'none':
            setattr(C, tslot, None)
        else:
            delattr(C, tslot)

    def hit(tag, self, o):
        log.append((tag, type(self).__name__, type(o).__name__))
        st[0] += 1
        if st[0] == k:
            change()
            if ret == 'val':
                return tag
        return NotImplemented
'''


def _rb_rows():
    for op, (name, swapped) in RB_OPS.items():
        eqne = op in ("==", "!=")
        # all six slots / `__eq__` only (== and !=) / ONLY the operator's own slot (the reflected one is absent when
        # do_richcompare decides the order, so a call that adds it must not make it asked: checked_reverse_op)
        own = "eqonly" if name == "__eq__" else f"own{name}"
        for shape in (("all", "eqonly", own) if op == "!=" else ("all", own)):
            tslots = list(dict.fromkeys([name, swapped, "__eq__", "__ne__"]))
            for rel in RB_RELS:
                for k in (1, 2):
                    for tcls in ("L", "R"):
                        for tslot in tslots:
                            for act in RB_ACTS:
                                defined = _ALL6 if shape == "all" else (("__eq__",) if shape == "eqonly" else (name,))
                                if act == "del" and (tslot not in defined or (rel == "subinh" and tcls == "R")):
                                    continue  # (no own attribute to delete: delattr itself raises)
                                for ret in ("ni", "val"):
                                    cid = f"rebind.{op}.{shape}.{rel}.k{k}.{tcls}{tslot}.{act}.{ret}"
                                    yield (cid, f"_rb({op!r}, {rel!r}, {shape!r}, {k}, {tcls!r}, {tslot!r}, "
                                                f"{act!r}, {ret!r})", f"rebind_{name.strip('_')}")


# ── the lookup axis (slot_tp_richcompare -> lookup_maybe_method: one binding per slot call, with the instance) ──
LK_RELS = ("same", "unrel", "sub", "sup", "ident", "nonel", "noner")
LK_KINDS = ("prop", "obj", "objdef", "late", "err", "errset")  # (every getter logs `self.v`: the binding receiver is observed)
LK_MUTS = ("none", "others", "own")


def _lk_tslot(op, rel, side):
    """The descriptor's slot name: the one do_richcompare asks the descriptor's class for (its instance's side)."""
    name, swapped = RB_OPS[op]
    left_cls = "R" if rel == "sup" else ("-" if rel == "nonel" else "L")
    return name if side == left_cls else swapped


def _lk_class(cname, base, shape, tslot, kind, has):
    head = f"    class {cname}({base}):\n" if base else f"    class {cname}:\n"
    body = "        __hash__ = object.__hash__\n"
    body += f"        def __init__(self):\n            self.v = '{cname}-inst'\n"
    for sl in (_ALL6 if shape == "all" else ()):
        if has and sl == tslot and kind != "late":
            continue
        body += f"        def {sl}(self, o):\n            return hit('{cname}.{sl}', self, o)\n"
    if has and kind in ("prop", "err", "errset"):
        body += f"        @property\n        def {tslot}(self):\n            return get('{cname}.{tslot}', self)\n"
    elif has and kind == "obj":
        body += f"        {tslot} = property(lambda self: get('{cname}.{tslot}', self))\n"
    elif has and kind == "objdef":  # (a class-body def as the getter: a method, bound with the instance)
        body += (f"        def _g{tslot}(self):\n            return get('{cname}.{tslot}', self)\n"
                 f"        {tslot} = property(_g{tslot})\n")
    src = head + body
    if has and kind == "late":
        src += f"    setattr({cname}, '{tslot}', property(lambda self: get('{cname}.{tslot}', self)))\n"
    if has and kind == "errset":  # (the getter's AttributeError comes from assigning a property with no setter)
        src += f"    {cname}.ro = property(lambda self: 0)\n"
    return src


_LK_HEAD = r"""

def {fn}(op, rel, ret, mut):
    log = []
    st = [0]

    def newf(nm):
        def f(self, o):
            log.append(('new', nm, type(self).__name__, type(o).__name__))
            return 'new'
        return f

    def get(tag, self):
        log.append(('get', tag, type(self).__name__, getattr(self, 'v', None)))
        st[0] += 1
        if st[0] == 1 and mut == 'others':
            for C in (L, R):
                for sl in {all6!r}:
                    if not (C is {dcls} and sl == {tslot!r}) and not (C is R and R is not L and issubclass(R, L) and {dcls} is L and sl == {tslot!r}):
                        setattr(C, sl, newf(C.__name__ + '.' + sl))
        elif st[0] == 1 and mut == 'own':
            setattr({dcls}, {tslot!r}, newf('own.' + {tslot!r}))
        if {kind!r} == 'err':
            raise AttributeError('no ' + tag)
        if {kind!r} == 'errset':
            self.ro = 1

        def bound(o):
            log.append(('call', tag, type(o).__name__))
            return NotImplemented if ret == 'ni' else tag
        return bound

    def hit(tag, self, o):
        log.append((tag, type(self).__name__, type(o).__name__))
        return NotImplemented
"""


def _lk_fn(shape, tslot, kind, side, rel_kind):
    """The setup of one (shape, slot, descriptor kind, side, R relation) group: fresh classes per call."""
    fn = f"_lk_{shape}_{tslot.strip('_')}_{kind}_{side}_{rel_kind}"
    dcls = "L" if side == "L" else "R"
    src = _LK_HEAD.format(fn=fn, all6=_ALL6, dcls=dcls, tslot=tslot, kind=kind)
    src += _indent(_lk_class("L", None, shape, tslot, kind, side == "L"), 0)
    if rel_kind == "sub":
        src += _indent(_lk_class("R", "L", shape, tslot, kind, side == "R"), 0)
    else:
        src += _indent(_lk_class("R", None, shape, tslot, kind, side == "R"), 0)
    src += ("    if rel == 'same':\n        a, b = L(), L()\n    elif rel == 'ident':\n        a = b = L()\n"
            "    elif rel == 'nonel':\n        a, b = None, L()\n    elif rel == 'noner':\n        a, b = L(), None\n"
            "    elif rel == 'sup':\n        a, b = R(), L()\n    else:\n        a, b = L(), R()\n    try:\n")
    for i, op in enumerate(RB_OPS):
        src += f"        {'if' if i == 0 else 'elif'} op == '{op}':\n            r = _o(a {op} b)\n"
    src += ("    except Exception as e:\n        r = ('raise', type(e).__name__, str(e))\n"
            "    return (r, [tuple(t) for t in log])\n")
    return fn, src


_LK_GLUE = r"""

class _LkP:
    __hash__ = object.__hash__

    @property
    def __eq__(self):
        return lambda o: ('LkP', type(self).__name__)


T_none = type('T_none', (), {'__eq__': None, '__hash__': object.__hash__})
T_call = type('T_call', (), {'__lt__': _Call('T_call.__lt__')})
T_prop = type('T_prop', (), {'__eq__': property(lambda s: (lambda o: ('T_prop', type(s).__name__))),
                             '__hash__': object.__hash__})
"""
# the type() builder's class attributes on a program that has a registered comparison getter (the exact lookup reads a
# runtime view of the value, not a user getter), and the registered getter itself
LK_GLUE_ROWS = ["T_none() == 1", "1 == T_none()", "T_none() != 1", "T_call() < 1", "2 > T_call()", "T_prop() == 1",
                "1 != T_prop()", "_LkP() == 1", "1 == _LkP()", "_LkP() != _LkP()", "[_LkP()] == [1]", "1 in [_LkP()]"]


def _lk_rows():
    """(id, expr, group, setup source) for the lookup axis."""
    for i, e in enumerate(LK_GLUE_ROWS):
        yield (f"lookup.glue.{i:02d}", e, "lookup_glue", _LK_GLUE)
    for op in RB_OPS:
        for rel in LK_RELS:
            rel_kind = "sub" if rel in ("sub", "sup") else "unrel"
            for side in (("L", "R") if rel in ("unrel", "sub", "sup") else ("L",)):
                tslots = [_lk_tslot(op, rel, side)]
                if op == "!=":
                    tslots.append("__eq__")  # object.__ne__ calls the `__eq__` slot (a class with only `__eq__`)
                for tslot in tslots:
                    for shape in (("only",) if (op == "!=" and tslot == "__eq__") else ("all", "only")):
                        for kind in LK_KINDS:
                            fn, src = _lk_fn(shape, tslot, kind, side, rel_kind)
                            for ret in ("ni", "val"):
                                for mut in LK_MUTS:
                                    cid = f"lookup.{op}.{rel}.{side}{tslot}.{shape}.{kind}.{ret}.{mut}"
                                    yield (cid, f"{fn}({op!r}, {rel!r}, {ret!r}, {mut!r})", f"lookup_{fn}", src)


def _pins():
    if BOOTSTRAP or not PINS.is_file():
        return {}
    return json.loads(PINS.read_text(encoding="utf-8"))


def cases():
    pins = _pins()
    rows = []
    # the slot matrix, against the reference operands
    for c in CLASSES:
        for rn, rexpr in REFS.items():
            r = rexpr.format(c=c)
            if c == "Plain" and rn in ("ov",):
                continue
            for op in OPS:
                rows.append((f"slot.{c}.{rn}.{OPS[op]}", f"({c}() {op} {r})", f"slot_{c}"))
                rows.append((f"slotr.{c}.{rn}.{OPS[op]}", f"({r} {op} {c}())", f"slot_{c}"))
    # the catalogue axis
    cat = K.cells()
    K.require(set(cat), (), "richcmp_slots: the catalogue axis")
    for c in CAT_CLASSES:
        for on, oe in cat.items():
            for op in OPS:
                rows.append((f"cat.{c}.{on}.{OPS[op]}", f"({c}() {op} {oe})", f"cat_{c}"))
                rows.append((f"catr.{c}.{on}.{OPS[op]}", f"({oe} {op} {c}())", f"cat_{c}"))
    # complex against the catalogue
    K.require(set(cat), (), "richcmp_slots: the complex axis")
    for cn, ce in CPLX.items():
        for on, oe in cat.items():
            for op in ("==", "!=", "<", ">="):
                rows.append((f"cplx.{cn}.{on}.{OPS[op]}", f"({ce} {op} {oe})", f"cplx_{cn}"))
                rows.append((f"cplxr.{cn}.{on}.{OPS[op]}", f"({oe} {op} {ce})", f"cplx_{cn}"))
    for i, p in enumerate(PATHS):
        rows.append((f"path.{i:02d}", p, "paths"))
    for an, ae in PAIRS.items():
        for bn, be in PAIRS.items():
            for op in OPS:
                rows.append((f"pair.{an}.{bn}.{OPS[op]}", f"({ae} {op} {be})", f"pair_{an}"))
    rows.extend(_rb_rows())
    rb_setup = SETUP + _rb_setup()
    for cid, expr, group in rows:
        yield diffkit.case(cid, f"_x(lambda: {expr})", setup=rb_setup if group.startswith("rebind_") else SETUP,
                           lanes=LANES, group=f"richcmp_{group}",
                           label=f"richcmp {expr}", pins=pins.get(cid, {}))
    for cid, expr, group, src in _lk_rows():
        yield diffkit.case(cid, f"_x(lambda: {expr})", setup=SETUP + src, lanes=LANES, group=f"richcmp_{group}",
                           label=f"richcmp {expr}", pins=pins.get(cid, {}))
