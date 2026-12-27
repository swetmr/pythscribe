"""THE shared exact sweep judge (nanprop r5, owner 2026-11-06; REVIEW.md "A gate is vacuous if it can't see the
property it claims").

Every generated edge sweep compares a lane's outcome with CPython's through THIS module and nothing else. Hand-written
judges kept failing the same way (nanprop r3/r4, exc3 r1/r3, W1 r1, n569 r2/r3): they truncated messages, skipped
`args`, and inferred a result's type from the kernel's DECLARED return type instead of observing it. The contract:

OBSERVATION (a JSON-able dict; every value a str, an int list, a bool or None, never a float, so `==` is exact)
  A VALUE (`observe(v)`):
    kind     "value"
    type     the qualified name of `type(v)` AS OBSERVED (`builtins.float`, `numpy.float64`, `__main__.FloatSub`);
             never inferred from a declared type. On a V8 wire (`decode_v8`) the type is decoded from the observed
             representation (a boxed `Number` is a float, an unboxed integer-valued number an int: the JS value model's
             two clauses; the box is the runtime's `__pyfloat__` protocol), never from the kernel's signature
    repr     `repr(v)`, full (no truncation; an int past CPython's 4300-digit `str` limit is still rendered)
    str      `str(v)`, full
    bits     a float's exact IEEE-754 pattern, big-endian hex (`fff8000000000000` is -nan; the sign and the NaN
             payload are in it); a NumPy float scalar's own bytes prefixed by its dtype; None for a non-float
    eq_self  `repr(v == v)` (False for a NaN; `<NA>` for pandas NA; `<raises T>`)
    hash     `repr(hash(v))` where `v` is REFLEXIVE (`v == v`, and for a tuple every element reflexive: a tuple
             compares its elements by identity first, so `(nan,) == (nan,)` of one object is True while its hash
             folds the NaN's identity hash) and hashed by value; else `<not-reflexive>` (a NaN's hash is its object
             identity since 3.10, not a value), `<salted>` (a str / bytes hash, or a tuple / frozenset holding one: randomized per
             process, PYTHONHASHSEED), `<unhashable>`, `<identity>` (the default object hash)
    missing  the missing-value kind: "None", "NaN", "NA" (pandas), "NaT" (pandas / NumPy), or None for a present value
    deep     (nanprop r6, Opus r5 BLOCKER 3) THE STRUCTURE of a container or a complex (None for any other value,
             whose type and bits are the fields above), recursively, as canonical JSON: every node is its exact
             qualified type plus, for a float at ANY depth, its exact bits (sign and payload: `repr` prints every NaN
             as `nan`); a complex its `real` / `imag` bits; a tuple / list its elements in order; a dict its (key,
             value) pairs in iteration order; a set / frozenset its elements in a canonical order (sorted by their own
             canonical JSON); any other value its `repr`. A cycle is `<cycle>`. So `divmod(-nan, 1.5)` vs `(nan, nan)`,
             `complex(-nan, 0)` vs `complex(nan, 0)`, `[1]` vs `[True]`, `(0.0,)` vs `(-0.0,)` and `[IntSub(1)]` vs
             `[1]` all differ. Cycles are detected exactly, by identity against the ancestors (both lanes)
    is       ONLY when the sweep asks for identity (`observe(v, refs=[...])`): the indices of the reference objects
             `v` IS (`[0]` for `+x is x`); an observation path that cannot see Python identity records UNOBSERVED
    x.<name> a lane-specific extra observable the sweep adds explicitly (`extra={"dtype": "float64"}`)
  An EXCEPTION (`observe_exception(e)`):
    kind     "raise"
    type     the qualified name of `type(e)`
    str      `str(e)`, FULL (no truncation), computed ONLY when CPython computes it with no user code (round 2,
             RCA_diffkit.md R2-M3: the class defines no `__str__` of its own and every node of the args, and of every
             field its builtin slot reads, is of an EXACT builtin value type); otherwise `<__str__ not invoked>|arg
             types=<the args' exact types>` (the args' full structure is the `args` field). The same rule on the JS
             lane (`_sj_etext`)
    args     `repr(e.args)`, FULL; never skipped; followed by `|deep=<the args' deep structure>` when a float or a
             complex sits in them at any depth (nanprop r10, Codex r9 B2: `repr` prints every NaN as `nan`, so
             `ValueError(-nan)` and `ValueError(nan)` had one observation). A wire that carries no `args` (a JS
             `Error`) records UNOBSERVED
    cause    (only when `__cause__` is set) its observation, by THIS rule recursively; an exception already on the
             chain is `{"cycle": true, "type": ..}`
    context  (only when `__context__` is set) likewise
    suppress_context  (only when `__suppress_context__` is true) True

COMPARISON (`compare(want, got)` -> the sorted list of differing fields; `[]` means equal)
  Exact on every field of the union of both observations' keys: a field missing on one side differs, and an
  UNOBSERVED field differs from everything, itself included. No field is ever dropped, and there is no tolerance,
  no ignore list and no "either" rule. A sweep that needs a looser relation (a per-arch pin, a documented value-domain
  contract) classifies the cell itself and says so; it never loosens this comparison.

THE V8 LANES (`v8_observe.mjs`, the one JS helper): `observe(v)` / `observeError(e)` record the raw JS value (typeof,
boxed or not, the f64 bits through a Float64Array, a BigInt's digits), `fromWire(a)` builds a JS argument from its
exact bits (an integer-valued float boxed as the value model requires), `callWire(fn, w)` calls with every argument
decoded inline (never held in a JS number array, which V8 may canonicalize); preloaded with `node --import` it also
installs `globalThis.__sweepJudgeObserve` / `__sweepJudgeFloat` for the JS codegen lane's program, which reaches them
ONLY through module-level aliases (bare global names: a bare unbound name compiles to the host global itself, where
`globalThis.<name>` is an attribute read of a host object, which the attribute authority governs) and fixed-arity show helpers (`JS_LANE_SHOW`, `js_lane_call`, `js_lane_float`;
nanprop r8: no value crosses a JS array, apply, spread or `arguments` object); `decode_v8` turns a record into the
observation above. `decode_js_lane` does the same for the JS codegen lane, whose program reports `type()` and `repr`
itself and also hands the raw value to the same JS observer: a representation that contradicts the reported type is
recorded as a conflict (`builtins.float!v8:builtins.int`), never as either side.

SELF-TEST: `test_sweep_judge.py`, mutation controls that must each be RED (a wrong message; a message differing only
after 400 characters; other args, same message; `0` vs `0.0`; `-0.0` vs `0.0`; a NaN of the other sign; a NaN with
another payload; None vs NaN; an equal value that is a different object under `is`; nanprop r6: inside a container or
a complex, `divmod(-nan, 1.5)` vs `(nan, nan)`, `complex(-nan, 0)` vs `complex(nan, 0)`, `[1]` vs `[True]`, `(0.0,)`
vs `(-0.0,)`, a list / dict NaN of the other sign, a tuple NaN payload, `modf` / `frexp` of `-nan` vs `nan`, an int /
float SUBCLASS element; nanprop r8, through the LIVE JS lane: Codex r7's unquieted-sNaN mutant, a NaN-sign-only and a
payload-only mutant, a NaN inside a tuple, and the boundary test that the emitted observer moves no value through an
array, RED on each r7 form; nanprop r9 (Codex r8 B1): the observer's ONE float transport `_sj_rec`, checked on its AST
(`test_the_observer_has_one_float_transport`), an unquieted-sNaN control on EVERY observer arm (scalar, complex real,
complex imag, list element, dict key, dict value, set element, tuple in tuple), coverage cells (each `_sj_show<n>`'s
raise / `is` / propagation arms, cycles, the type-table fall-through, salted / unhashable values, wrong arity), all
in ONE live program whose V8 block coverage of every `_sj_*` function is complete
(`test_the_observer_is_fully_covered_by_its_controls`, `COVERAGE_nanprop.md`), and every judge mutant killed by a
live control, `MUTANTS_nanprop.md`), plus a field-drop check: a judge that ignores any one field lets at least one
control through; nanprop r10 (Codex r9 B1, B2): THE whitelist over the emitted JS of the WHOLE observer program
(`js_float_paths.mjs`, `test_the_observer_float_paths_are_whitelisted`: a value that may be a float has only the named
uses, at every arity; Codex r9's `_sj_show2` array literal first among its RED mutants), the live controls DERIVED from
the observer (each `isinstance` arm of `_sj_deep` / `_sj_chain` and the result itself x each `_sj_show<n>` x each
operand position: `test_the_controls_are_derived_from_the_observer`), an exception's args observed by bits and its
cause / context recursively (Codex r9's `ValueError(-nan)` vs `ValueError(nan)` RED), and the coverage measured over
the full sweep too (`COVERAGE_nanprop.md`). The self-test is a CI gate only through the PROPOSED registry row and its
`pip_suite_gate.sh` line (`plans/PLAN_nanprop.md`, rounds 6 and 10; H5).
"""
from __future__ import annotations

import builtins
import json
import math
import struct
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

__all__ = ["JS_LANE_SHOW", "UNOBSERVED", "V8_OBSERVER", "compare", "decode_js_lane", "decode_v8", "equal",
           "js_lane_call", "js_lane_float", "observe", "observe_call", "observe_exception", "qualname"]

UNOBSERVED = "<unobserved>"
V8_OBSERVER = Path(__file__).resolve().with_name("v8_observe.mjs")
_MISSING = object()


# ------------------------------------------------------------------ THE type-exact readers (nanprop r10 close-out)
# RCA_nanprop.md MC-1 (b), Codex r10 B2: the observer reads a value ONLY through the C slot of its BUILTIN base type,
# never through the value's own (overridable) protocol: `float(v)` called a subclass's `__float__` and measured what it
# returned. The base is the first of `BUILTIN_VALUE_TYPES` in `type(v).__mro__` (by identity; the MRO through
# `type`'s own descriptor, which a metaclass cannot replace). A value with NO builtin base (a user object) is OPAQUE:
# its exact type is observed, none of its methods run. The values of the two LIBRARY packages (`numpy`, `pandas`:
# compiled code, the data engine's own types, never user code) are read through their own methods, keyed on the EXACT
# type's module (a user subclass of `numpy.float64` is not a library type: it is read as a float).
# `TYPE_EXACT_READERS` is THE whitelist: an observer function may hand an observed value only to these (and to the
# observer's own functions), checked on this module's AST (`test_sweep_judge.py::test_the_observer_reads_only_type_exact`)
# and verified to be C slots, never Python functions.
_NoneType = type(None)
BUILTIN_VALUE_TYPES = (bool, int, float, complex, str, bytes, tuple, list, dict, set, frozenset, _NoneType)
LIBRARY_MODULES = ("numpy", "pandas")

_type_mro = type.__dict__["__mro__"].__get__
_type_module = type.__dict__["__module__"].__get__
_type_qualname = type.__dict__["__qualname__"].__get__
_type_name = type.__dict__["__name__"].__get__
_type_dict = type.__dict__["__dict__"].__get__
_pack = struct.pack  # `struct.pack('>d', v)`: CPython's PyFloat_AsDouble, which reads ob_fval of any float instance
_none_repr = _NoneType.__repr__
_bool_repr = bool.__repr__
_int_repr = int.__repr__
_float_repr = float.__repr__
_complex_repr = complex.__repr__
_str_repr = str.__repr__
_str_str = str.__str__
_bytes_repr = bytes.__repr__
_float_eq = float.__eq__
_complex_eq = complex.__eq__
_none_hash = _NoneType.__hash__
_int_hash = int.__hash__
_float_hash = float.__hash__
_complex_hash = complex.__hash__
_str_hash = str.__hash__
_bytes_hash = bytes.__hash__
_frozenset_hash = frozenset.__hash__  # the STORED element hashes (computed at insertion): no element call
_complex_real = complex.__dict__["real"].__get__
_complex_imag = complex.__dict__["imag"].__get__
_tuple_iter = tuple.__iter__
_list_iter = list.__iter__
_dict_items = dict.items  # a `dict_items` view iterated in C over the storage (no key hash, no `__iter__`)
_set_iter = set.__iter__
_frozenset_iter = frozenset.__iter__
_exc_args = BaseException.__dict__["args"].__get__
_exc_cause = BaseException.__dict__["__cause__"].__get__
_exc_context = BaseException.__dict__["__context__"].__get__
_exc_suppress = BaseException.__dict__["__suppress_context__"].__get__

# THE whitelist (name -> passthrough?): a passthrough reader's result is again an observed value (an element, a part)
TYPE_EXACT_READERS = {
    "type": False, "id": False, "_pack": False, "_type_mro": False, "_type_module": False, "_type_qualname": False,
    "_type_name": False, "_type_dict": False,
    "_none_repr": False, "_bool_repr": False, "_int_repr": False, "_float_repr": False, "_complex_repr": False,
    "_str_repr": False, "_str_str": False, "_bytes_repr": False,
    "_float_eq": False, "_complex_eq": False,
    "_none_hash": False, "_int_hash": False, "_float_hash": False, "_complex_hash": False, "_str_hash": False,
    "_bytes_hash": False, "_frozenset_hash": False,
    "_complex_real": True, "_complex_imag": True, "_tuple_iter": True, "_list_iter": True, "_dict_items": True,
    "_set_iter": True, "_frozenset_iter": True,
    "_exc_args": True, "_exc_cause": True, "_exc_context": True, "_exc_suppress": False,
}

_TUPLE_HASH_P1, _TUPLE_HASH_P2, _TUPLE_HASH_P5 = 11400714785074694791, 14029467366897019727, 2870177450012600261
_U64 = (1 << 64) - 1


OPAQUE = "<opaque>"  # repr / str / eq_self / hash of a user object: its methods are never run (its type is observed)


class _Opaque(Exception):
    """A part of the value has no builtin base: its hash / equality would be user code (not observed)."""


def qualname(tp: type) -> str:
    return f"{_type_module(tp)}.{_type_qualname(tp)}"


def _base(tp: type) -> type | None:
    """The builtin value type a value of type `tp` is read as (the first of `BUILTIN_VALUE_TYPES` in its MRO, by
    identity), or None: OPAQUE."""
    for b in _type_mro(tp):
        for t in BUILTIN_VALUE_TYPES:
            if b is t:
                return t
    return None


# R3-M2 / R4-2 (Codex r2 B2: a user class saying `__module__ = 'numpy'` was admitted, and its `__str__` / `__repr__`
# ran): a LIBRARY type is admitted by IDENTITY ONLY; no `__module__` (or any other name of the class) decides it. THE
# table: every class object that IS a value in the namespace of an IMPORTED numpy / pandas module (`sys.modules` keys
# `numpy`, `numpy.*`, `pandas`, `pandas.*`: the import system's keys, not an attribute of the class), minus every class
# that IS a value in the namespace of `builtins` or of an imported STANDARD-LIBRARY module (`sys.stdlib_module_names`):
# a re-exported builtin / `typing` / `enum` / `ctypes` class is dropped by identity, whatever it calls itself. Keyed on
# `id` (no metaclass `__eq__` / `__hash__` runs) and checked with `is`. A user class lives in no library module's
# namespace; a user SUBCLASS of a library type is not in the table (no `__subclasses__` walk); a user module
# (`__main__`, `from numpy import float64`) is never an exclusion source. Rebuilt whenever `len(sys.modules)` changes.
_LIBRARY_TYPES: dict = {}
_LIBRARY_AT = [-1]  # the len(sys.modules) the table was built at
_STDLIB_MODULES = frozenset(sys.stdlib_module_names) | {"builtins"}


def _namespace_classes(roots) -> dict:
    """{id: class} of every class object in the namespace (`__dict__`, a real dict) of each imported module whose
    top-level package is in `roots` (a container test on the `sys.modules` key)."""
    out = {}
    for name, mod in list(sys.modules.items()):
        if type(name) is not str or name.partition(".")[0] not in roots:
            continue
        d = getattr(mod, "__dict__", None)
        if type(d) is not dict:
            continue
        for x in list(d.values()):
            if type in _type_mro(type(x)):
                out[id(x)] = x
    return out


def _library_types() -> dict:
    n = len(sys.modules)
    if _LIBRARY_AT[0] != n:
        lib = _namespace_classes(LIBRARY_MODULES)
        std = _namespace_classes(_STDLIB_MODULES)
        _LIBRARY_TYPES.clear()
        _LIBRARY_TYPES.update({k: x for k, x in lib.items() if std.get(k) is not x})
        _LIBRARY_AT[0] = n
    return _LIBRARY_TYPES


def _library(tp: type) -> bool:
    """`tp` IS one of the imported library types (identity only: R3-M2 / R4-2), never a type that names itself one."""
    return _library_types().get(id(tp)) is tp


def _lookup(tp: type, name: str) -> Any:
    """`_PyType_Lookup`: the class attribute `name` along the MRO, read from each class's own dict (no descriptor runs)."""
    for b in _type_mro(tp):
        d = _type_dict(b)
        if name in d:
            return d[name]
    return _MISSING


def _bits_hex(f: float) -> str:
    return _pack(">d", f).hex()


def _float_bits(v: Any) -> str | None:
    tp = type(v)
    if _library(tp):
        return _library_bits(v)
    return _bits_hex(v) if _base(tp) is float else None


def _bits_is_nan(h: str) -> bool:
    b = int(h, 16)
    return (b >> 52) & 0x7FF == 0x7FF and b & ((1 << 52) - 1) != 0


def missing_kind(v: Any) -> str | None:
    if v is None:
        return "None"
    tp = type(v)
    if _library(tp):
        return _library_missing(v)
    if _base(tp) is float and _bits_is_nan(_bits_hex(v)):
        return "NaN"
    return None


class _NoIntLimit:
    def __enter__(self):
        self.old = sys.get_int_max_str_digits()
        sys.set_int_max_str_digits(0)

    def __exit__(self, *exc):
        sys.set_int_max_str_digits(self.old)


def _xrepr(v: Any, anc: frozenset = frozenset()) -> str:
    """`repr` of `v`'s value as its exact builtin base (CPython's base `repr`, rebuilt over the elements' exact
    reprs: a subclass's own `__repr__` / `__iter__` never runs); `OPAQUE` for a user object."""
    tp = type(v)
    if _library(tp):
        return _library_repr(v)
    b = _base(tp)
    if b is None:
        return OPAQUE
    if b is _NoneType:
        return _none_repr(v)
    if b is bool:
        return _bool_repr(v)
    if b is int:
        return _int_repr(v)
    if b is float:
        return _float_repr(v)
    if b is complex:
        return _complex_repr(v)
    if b is str:
        return _str_repr(v)
    if b is bytes:
        return _bytes_repr(v)
    if id(v) in anc:
        return "[...]" if b is list else "{...}"  # only a list or a dict can be its own ancestor
    inner = anc | {id(v)}
    if b is tuple:
        es = [_xrepr(e, inner) for e in _tuple_iter(v)]
        return "(" + ", ".join(es) + ("," if len(es) == 1 else "") + ")"
    if b is list:
        return "[" + ", ".join([_xrepr(e, inner) for e in _list_iter(v)]) + "]"
    if b is dict:
        return "{" + ", ".join([_xrepr(k, inner) + ": " + _xrepr(x, inner) for k, x in _dict_items(v)]) + "}"
    if b is set:
        es = [_xrepr(e, inner) for e in _set_iter(v)]
        return "{" + ", ".join(es) + "}" if es else "set()"
    es = [_xrepr(e, inner) for e in _frozenset_iter(v)]
    return "frozenset({" + ", ".join(es) + "})" if es else "frozenset()"


def _xstr(v: Any) -> str:
    """`str` of `v`'s value as its exact builtin base (a str's own text; every other builtin's `str` is its repr)."""
    tp = type(v)
    if _library(tp):
        return _library_str(v)
    if _base(tp) is str:
        return _str_str(v)
    return _xrepr(v)


def _xeq_self(v: Any) -> str:
    """`repr(v == v)` through the base's own `__eq__`: a float's / complex's (False for a NaN); every other builtin
    value is equal to itself (a container compares its elements identity-first: CPython's `v == v` is True and runs no
    element `__eq__`); `OPAQUE` for a user object."""
    tp = type(v)
    if _library(tp):
        return eq_self_token(v)
    b = _base(tp)
    if b is None:
        return OPAQUE
    if b is float:
        return "True" if _float_eq(v, v) is True else "False"
    if b is complex:
        return "True" if _complex_eq(v, v) is True else "False"
    return "True"


def eq_self_token(v: Any) -> str:
    """A LIBRARY value's `repr(v == v)` (pandas NA raises on `bool`)."""
    try:
        return repr(v == v)
    except Exception as e:  # noqa: BLE001 -- the raise is the observation
        return f"<raises {qualname(type(e))}>"


def hash_token(reflexive: bool, hash_repr: str | None, *, unhashable: bool, identity: bool, salted: bool = False) -> str:
    """THE hash rule, shared by every observation path: a hash is a value only for a reflexive, value-hashed,
    unsalted object."""
    if unhashable:
        return "<unhashable>"
    if not reflexive:
        return "<not-reflexive>"
    if identity:
        return "<identity>"
    if salted:
        return "<salted>"
    return hash_repr if hash_repr is not None else UNOBSERVED


def _xreflexive(v: Any) -> bool:
    """`v == v` of the exact value, without the identity shortcut a container takes for its elements (a tuple:
    every element reflexive); an opaque element raises `_Opaque`."""
    tp = type(v)
    b = _base(tp)
    if b is float:
        return _float_eq(v, v) is True
    if b is complex:
        return _complex_eq(v, v) is True
    if b is tuple:
        for e in _tuple_iter(v):
            if not _xreflexive(e):
                return False
        return True
    return True


def _xsalted(v: Any) -> bool:
    """A str / bytes hash, or a tuple / frozenset holding one (nanprop r9: a frozenset's hash folds its elements')."""
    b = _base(type(v))
    if b is str or b is bytes:
        return True
    if b is tuple or b is frozenset:
        for e in (_tuple_iter(v) if b is tuple else _frozenset_iter(v)):
            if _xsalted(e):
                return True
    return False


def _xhash(v: Any) -> int:
    """`hash` of the exact value through the base's own `__hash__`; a tuple's by CPython's `tuplehash`
    (Objects/tupleobject.c, xxHash64 lanes) and a frozenset's by its `frozenset_hash` (Objects/setobject.c) over the
    elements' exact hashes. TypeError: unhashable."""
    tp = type(v)
    b = _base(tp)
    if b is None:
        raise _Opaque
    if b is list or b is dict or b is set:
        raise TypeError("unhashable")
    if b is tuple:
        acc = _TUPLE_HASH_P5
        n = 0
        for e in _tuple_iter(v):
            acc = (acc + (_xhash(e) & _U64) * _TUPLE_HASH_P2) & _U64
            acc = ((acc << 31) | (acc >> 33)) & _U64
            acc = (acc * _TUPLE_HASH_P1) & _U64
            n += 1
        acc = (acc + (n ^ (_TUPLE_HASH_P5 ^ 3527539))) & _U64
        if acc == _U64:
            return 1546275796
        return acc - (1 << 64) if acc >= 1 << 63 else acc
    if b is _NoneType:
        return _none_hash(v)
    if b is bool or b is int:
        return _int_hash(v)
    if b is float:
        return _float_hash(v)
    if b is complex:
        return _complex_hash(v)
    if b is str:
        return _str_hash(v)
    if b is bytes:
        return _bytes_hash(v)
    # a frozenset: CPython's `frozenset_hash` (Objects/setobject.c) over the elements' EXACT hashes, as `tuplehash`
    # above (round 2: the JS lane's runtime `frozenset.__hash__` re-hashed its elements, calling a user `__hash__`; the
    # stored hashes CPython uses are not readable there, so BOTH observers compute it from the exact element hashes)
    acc = 0
    n = 0
    for e in _frozenset_iter(v):
        u = _xhash(e) & _U64
        acc ^= (((u ^ 89869747) ^ ((u << 16) & _U64)) * 3644798167) & _U64
        n += 1
    acc ^= ((n + 1) * 1927868237) & _U64
    acc ^= (acc >> 11) ^ (acc >> 25)
    acc = (acc * 69069 + 907133923) & _U64
    if acc == _U64:
        return 590923713
    return acc - (1 << 64) if acc >= 1 << 63 else acc


def _hash_of(v: Any) -> str:
    tp = type(v)
    if _library(tp):
        return _library_hash(v)
    try:
        h = _xhash(v)  # first: unhashable, then opaque (the first such element in order), as the JS lane's walk
    except TypeError:
        return hash_token(True, None, unhashable=True, identity=False)
    except _Opaque:
        return OPAQUE
    return hash_token(_xreflexive(v), _int_repr(h), unhashable=False, identity=False, salted=_xsalted(v))


def _library_hash(v: Any) -> str:
    try:
        rf = bool(v == v) is True
    except Exception:  # noqa: BLE001 -- pandas NA's `bool()` raises: not reflexive
        rf = False
    h = getattr(type(v), "__hash__", None)
    if h is None:
        return hash_token(rf, None, unhashable=True, identity=False)
    try:
        r = repr(hash(v))
    except TypeError:
        return hash_token(rf, None, unhashable=True, identity=False)
    return hash_token(rf, r, unhashable=False, identity=False)


def _library_bits(v: Any) -> str | None:
    dt = getattr(v, "dtype", None)
    if getattr(dt, "kind", None) == "f":
        return f"{dt.str}:{v.tobytes()[::-1].hex()}"
    return None


def _library_missing(v: Any) -> str | None:
    tq = qualname(type(v))
    if tq.endswith("NAType") and tq.startswith("pandas"):
        return "NA"
    if tq.endswith("NaTType") and tq.startswith("pandas"):
        return "NaT"
    if tq in ("numpy.datetime64", "numpy.timedelta64"):
        import numpy as np
        return "NaT" if np.isnat(v) else None
    if getattr(getattr(v, "dtype", None), "kind", None) in ("f", "c"):
        import numpy as np
        return "NaN" if bool(np.isnan(v)) else None
    return None


def _library_repr(v: Any) -> str:
    try:
        with _NoIntLimit():
            return repr(v)
    except Exception as e:  # noqa: BLE001 -- the raise is the observation
        return f"<repr raises {qualname(type(e))}>"


def _library_str(v: Any) -> str:
    with _NoIntLimit():
        return str(v)


def _library_deep(v: Any, tq: str) -> dict:
    dt = getattr(v, "dtype", None)
    if getattr(dt, "kind", None) in ("f", "c") and getattr(v, "ndim", 0) == 0:
        if dt.kind == "c":
            return {"t": tq, "re": _library_bits(v.real), "im": _library_bits(v.imag)}
        return {"t": tq, "b": _library_bits(v)}
    return {"t": tq, "r": _library_repr(v)}


def _deep_node(v: Any, seen: frozenset) -> Any:
    """One node of the `deep` structure (module docstring), read type-exactly."""
    tp = type(v)
    tq = qualname(tp)
    if id(v) in seen:
        return {"t": tq, "cycle": True}
    if _library(tp):
        return _library_deep(v, tq)
    b = _base(tp)
    if b is float:
        return {"t": tq, "b": _bits_hex(v)}
    if b is complex:
        return {"t": tq, "re": _bits_hex(_complex_real(v)), "im": _bits_hex(_complex_imag(v))}
    inner = seen | {id(v)}
    if b is tuple or b is list:
        return {"t": tq, "e": [_deep_node(e, inner) for e in (_tuple_iter(v) if b is tuple else _list_iter(v))]}
    if b is dict:
        return {"t": tq, "kv": [[_deep_node(k, inner), _deep_node(x, inner)] for k, x in _dict_items(v)]}
    if b is set or b is frozenset:
        return {"t": tq, "s": sorted((_deep_node(e, inner) for e in (_set_iter(v) if b is set else _frozenset_iter(v))),
                                     key=lambda n: json.dumps(n, sort_keys=True))}
    with _NoIntLimit():
        return {"t": tq, "r": _xrepr(v)}


_COMPOUND = ("e", "kv", "s", "re")


def _deep_json(node: dict) -> str | None:
    """A top-level node as the `deep` field: None for a scalar (its type and bits are the `type` / `bits` fields)."""
    return json.dumps(node, sort_keys=True, separators=(",", ":")) if any(k in node for k in _COMPOUND) else None


def deep_token(v: Any) -> str | None:
    """THE `deep` field: the recursive structure of a container or complex `v` as canonical JSON, else None (module
    docstring)."""
    return _deep_json(_deep_node(v, frozenset()))


def observe(v: Any, refs: Sequence[Any] | None = None, extra: dict[str, Any] | None = None) -> dict:
    """The observation of a value (module docstring), read type-exactly. `refs`: the objects identity is asked
    against (`is`)."""
    with _NoIntLimit():
        r, s = _xrepr(v), _xstr(v)
    d = {"kind": "value", "type": qualname(type(v)), "repr": r, "str": s, "bits": _float_bits(v), "eq_self": _xeq_self(v),
         "hash": _hash_of(v), "missing": missing_kind(v), "deep": deep_token(v)}
    if refs is not None:
        d["is"] = [i for i, ref in enumerate(refs) if v is ref]
    for k, x in (extra or {}).items():
        d[f"x.{k}"] = x
    return d


def args_token(args_repr: str, node: dict) -> str:
    """THE `args` field (nanprop r10 close-out, RCA MC-2 (b)): `repr(e.args)`, followed by `|deep=` and the args' deep
    structure (`_deep_node`: every element's exact type at every depth, every float by its bits), ALWAYS: r10's
    float-only shortcut dropped the structure of float-free args (`ValueError(I(1))` equalled `ValueError(1)`)."""
    return args_repr + "|deep=" + json.dumps(node, sort_keys=True, separators=(",", ":"))


# THE builtin exception classes, by IDENTITY (round 2: a user class's `__module__` can say "builtins": an exec'd class
# does, so the r1 owner test `__module__ == "builtins"` handed a user `__str__` to the text read)
BUILTIN_EXCEPTIONS = tuple({id(c): c for c in vars(builtins).values()
                            if isinstance(c, type) and issubclass(c, BaseException)}.values())


def _is_builtin_exc(tp: type) -> bool:
    for c in BUILTIN_EXCEPTIONS:
        if tp is c:
            return True
    return False


def _exc_str_owner(tp: type) -> type:
    """The BUILTIN exception class (by identity) that DEFINES the `__str__` C slot `tp`'s text comes from: the first
    one in its MRO whose own dict holds `__str__` (BaseException, KeyError, OSError, ..; for `FileNotFoundError` it is
    `OSError`: round 2, the positions axis caught a field table keyed on the nearest builtin class instead)."""
    for b in _type_mro(tp):
        if _is_builtin_exc(b) and "__str__" in _type_dict(b):
            return b
    return BaseException


def _exc_str_slot(tp: type) -> Any:
    """The `__str__` C slot of `tp`'s nearest builtin exception class (`_exc_str_owner`), never a subclass's own
    `__str__`. A GUARDED slot (round 2, RCA_diffkit.md R2-M3): `BaseException.__str__` calls `str()` of an arg and
    the field-reading slots `str()` / `repr()` of their fields, so a callee bound from it may be called ONLY under
    `if _exc_text_exact(..):` (the AST whitelist checks the guard: `GUARDED_SLOT_FUNCTIONS`)."""
    return _lookup(_exc_str_owner(tp), "__str__")


# the builtin exception classes whose `__str__` C slot reads FIELDS beyond `args`, and those fields (CPython 3.14
# Objects/exceptions.c: OSError_str, SyntaxError_str, ImportError_str, Unicode{Encode,Decode,Translate}Error_str,
# BaseExceptionGroup_str); each is a C member descriptor of the class itself
EXC_TEXT_FIELDS = {
    OSError: ("errno", "strerror", "filename", "filename2"),
    SyntaxError: ("msg", "filename", "lineno"),
    ImportError: ("msg",),
    UnicodeEncodeError: ("encoding", "object", "start", "end", "reason"),
    UnicodeDecodeError: ("encoding", "object", "start", "end", "reason"),
    UnicodeTranslateError: ("object", "start", "end", "reason"),
    BaseExceptionGroup: ("message",),
}
# the field-reading slots that read NO args at all (SyntaxError_str: msg / filename / lineno; the Unicode errors: their
# fields; BaseExceptionGroup_str: its message and the sub-exception COUNT): their args need not be exact. OSError_str
# and ImportError_str fall back to BaseException_str(args), KeyError_str / BaseException_str read the args
EXC_TEXT_ARGS_FREE = (SyntaxError, UnicodeEncodeError, UnicodeDecodeError, UnicodeTranslateError, BaseExceptionGroup)
# the token of an exception text the observer does NOT compute because computing it would run user code; the args'
# exact types follow it (`|arg types=`), and the args' full deep structure is the `args` field
STR_NOT_INVOKED = "<__str__ not invoked>"


def _exc_field_get(owner: type, name: str) -> Any:
    """The C getter of `owner`'s own member descriptor `name` (reads the exception struct's field: no user code)."""
    return _type_dict(owner)[name].__get__


def _exact(v: Any, anc: frozenset = frozenset()) -> bool:
    """`v` is, at EVERY depth, an instance of EXACTLY a builtin value type (`type(v) is int`, ..; a subclass or a user
    object is not) or an exact LIBRARY value (`_library`: numpy / pandas compiled code, read through its own methods
    by every reader of this judge): the values whose `str` / `repr` CPython computes with no user code."""
    tp = type(v)
    if _library(tp):
        return True
    for t in BUILTIN_VALUE_TYPES:
        if tp is t:
            if id(v) in anc:
                return True
            inner = anc | {id(v)}
            if t is tuple or t is list or t is set or t is frozenset:
                for e in (_tuple_iter(v) if t is tuple else _list_iter(v) if t is list else
                          _set_iter(v) if t is set else _frozenset_iter(v)):
                    if not _exact(e, inner):
                        return False
            if t is dict:
                for k, x in _dict_items(v):
                    if not _exact(k, inner) or not _exact(x, inner):
                        return False
            return True
    return False


def _exc_text_exact(e: BaseException, tp: type) -> bool:
    """THE guard of the exception text (round 2, R2-M3): CPython computes `str(e)` with NO user code exactly when the
    class defines no `__str__` of its own (the one found is its nearest builtin class's slot), every node of the args
    is of an exact builtin value type (unless the slot reads no args: `EXC_TEXT_ARGS_FREE`), and, for a field-reading slot (`EXC_TEXT_FIELDS`), the exception's class is
    itself a builtin and every field the slot reads is exact too. The JS lane's `_sj_text_ok` is the same rule."""
    owner = _exc_str_owner(tp)
    if _lookup(tp, "__str__") is not _lookup(owner, "__str__"):
        return False
    if owner not in EXC_TEXT_ARGS_FREE and not _exact(_exc_args(e)):
        return False
    if owner in EXC_TEXT_FIELDS and not _is_builtin_exc(tp):
        return False  # a user subclass of a field-reading class: the JS lane cannot read its fields hook-free either
    for name in EXC_TEXT_FIELDS.get(owner, ()):
        get = _exc_field_get(owner, name)
        if not _exact(get(e)):
            return False
    return True


def _not_invoked(a: tuple) -> str:
    """The text field when `str(e)` is not computed: the token and the args' exact types, in order."""
    ts = []
    for x in _tuple_iter(a):
        ts.append(qualname(type(x)))
    return STR_NOT_INVOKED + "|arg types=" + ",".join(ts)


def observe_exception(e: BaseException, _anc: frozenset = frozenset()) -> dict:
    """The observation of an exception (module docstring), read type-exactly: its exact type, the full `str` through
    its nearest builtin exception class's own `__str__` ONLY under `_exc_text_exact` (else `STR_NOT_INVOKED` and the
    args' exact types: round 2, R2-M3), its args (`args_token`, through `BaseException`'s `args`
    descriptor), and, when set, its `__cause__` / `__context__` (`BaseException`'s descriptors) observed by THIS
    function recursively (an ancestor already on the chain is `{"cycle": true}`), and `__suppress_context__` when true.
    ONE recursive observation for values and exceptions."""
    tp = type(e)
    a = _exc_args(e)
    if _exc_text_exact(e, tp):
        text = _exc_str_slot(tp)
        try:
            with _NoIntLimit():
                s = text(e)
        except Exception as e2:  # noqa: BLE001
            s = f"<str raises {qualname(type(e2))}>"
    else:
        s = _not_invoked(a)
    with _NoIntLimit():
        ar = _xrepr(a)
    d = {"kind": "raise", "type": qualname(tp), "str": s, "args": args_token(ar, _deep_node(a, frozenset()))}
    anc = _anc | {id(e)}
    cause = _exc_cause(e)
    if cause is not None:
        d["cause"] = {"cycle": True, "type": qualname(type(cause))} if id(cause) in anc else observe_exception(cause, anc)
    context = _exc_context(e)
    if context is not None:
        d["context"] = ({"cycle": True, "type": qualname(type(context))} if id(context) in anc
                        else observe_exception(context, anc))
    if _exc_suppress(e) is True:
        d["suppress_context"] = True
    return d


# THE observer functions (the AST whitelist's scope): every function above that reads an observed value
OBSERVER_FUNCTIONS = ("_base", "_library", "_lookup", "_bits_hex", "_float_bits", "_bits_is_nan",
                      "missing_kind", "_xrepr", "_xstr", "_xeq_self", "_xreflexive", "_xsalted", "_xhash",
                      "_hash_of", "_deep_node", "deep_token", "observe", "args_token", "_is_builtin_exc", "_exc_str_owner",
                      "_exc_str_slot", "_exc_field_get", "_exact", "_exc_text_exact", "_not_invoked",
                      "observe_exception")
# the functions that return a builtin C slot (a callee bound from one is a type-exact reader)
SLOT_FUNCTIONS = ("_exc_str_slot", "_exc_field_get")
# the slots that are type-exact for the exception but NOT for what it holds: a callee bound from one may be called ONLY
# inside `if <EXC_TEXT_GUARD>(..):` (round 2, R2-M3; Codex r1 B3's `ValueError(A())` ran `A.__str__` through it)
GUARDED_SLOT_FUNCTIONS = ("_exc_str_slot",)
EXC_TEXT_GUARD = "_exc_text_exact"
# the observer functions' parameters that never hold an observed value (a type, a name, an ancestor set, a hex str,
# an already-observed text / node); the AST whitelist checks every call site passes them a clean value
CLEAN_PARAMS = ("tp", "name", "anc", "_anc", "seen", "h", "refs", "extra", "args_repr", "node", "tq", "owner")
# the LIBRARY arms (numpy / pandas values read through their own compiled methods): exempt from the whitelist, and
# entered only after `_library(type(v))`
LIBRARY_FUNCTIONS = ("eq_self_token", "_library_hash", "_library_bits", "_library_missing", "_library_repr",
                     "_library_str", "_library_deep")


def observe_call(fn: Callable, *args: Any, refs: Sequence[Any] | None = None) -> dict:
    """`fn(*args)`'s observation: its value (identity asked against `refs`), or the exception it raised."""
    try:
        v = fn(*args)
    except Exception as e:  # noqa: BLE001 -- the exception IS the observation
        return observe_exception(e)
    return observe(v, refs=refs)


def compare(want: dict, got: dict) -> list[str]:
    """The fields on which two observations differ (exact; module docstring). `[]` means equal."""
    out = []
    for k in sorted(set(want) | set(got)):
        a, b = want.get(k, _MISSING), got.get(k, _MISSING)
        if a is _MISSING or b is _MISSING or a == UNOBSERVED or b == UNOBSERVED or a != b or type(a) is not type(b):
            out.append(k)
    if want.get("kind") not in ("value", "raise") and "kind" not in out:
        out.append("kind")
    return out


def equal(want: dict, got: dict) -> bool:
    return not compare(want, got)


# ------------------------------------------------------------------------------------------------- the V8 lanes
def _from_bits(h: str) -> float:
    return struct.unpack(">d", bytes.fromhex(h))[0]


def _v8_value(rec: dict) -> tuple[bool, Any]:
    """(decodable, the Python value the JS value model gives this raw record)."""
    js = rec.get("js")
    if js == "number":
        f = _from_bits(rec["bits"])
        if rec.get("boxed"):
            # the value model: a Number box carrying the runtime's float protocol (`__pyfloat__`) is a float (an
            # integer-valued float is boxed); a bare `Number` object is no Python value at all
            return (True, f) if rec.get("pyfloat") else (False, None)
        if math.isfinite(f) and f == int(f):
            return True, int(f)  # an unboxed integer-valued number is an int (its -0 has no int spelling: int 0)
        return True, f  # an unboxed non-integer number (or NaN / inf) is a float
    if js == "bigint":
        return True, int(rec["digits"])
    if js == "boolean":
        return True, bool(rec["v"])
    if js == "string":
        return True, rec["v"]
    if js == "null":
        return True, None
    return False, None


def _implied_type(rec: dict | None) -> str | None:
    if rec is None:
        return None
    ok, v = _v8_value(rec)
    return qualname(type(v)) if ok else None


def decode_v8(rec: dict, *, identity: bool = False) -> dict:
    """A V8 record (`v8_observe.mjs` `observe` / `observeError`) as an observation. `identity`: the sweep asked for
    `is`, which a V8 wire cannot carry (UNOBSERVED)."""
    if rec.get("js") == "error":
        name = str(rec.get("name"))
        cls = getattr(builtins, name, None)
        tq = f"builtins.{name}" if isinstance(cls, type) and issubclass(cls, BaseException) else f"js.{name}"
        return {"kind": "raise", "type": tq, "str": str(rec.get("message")),
                "args": rec["args"] if isinstance(rec.get("args"), str) else UNOBSERVED}
    ok, v = _v8_value(rec)
    if not ok:
        d = {"kind": "value", "type": f"js.{rec.get('js')}:{rec.get('ctor') or ''}", "repr": UNOBSERVED, "str": UNOBSERVED,
             "bits": UNOBSERVED, "eq_self": UNOBSERVED, "hash": UNOBSERVED, "missing": UNOBSERVED, "deep": UNOBSERVED}
    else:
        d = observe(v)
    if identity:
        d["is"] = UNOBSERVED
    return d


def _type_with_conflict(reported: str, v8: dict | None) -> str:
    """The JS lane's reported `type()`, or `reported!v8:implied` when the raw V8 representation contradicts it."""
    implied = _implied_type(v8)
    if implied in ("builtins.int", "builtins.float", "builtins.bool") and reported.startswith("builtins.") \
            and reported != implied:
        return f"{reported}!v8:{implied}"  # the representation contradicts the runtime's own type(): a conflict
    return reported


def _js_bits(rec_s: str) -> str:
    rec = json.loads(rec_s) if rec_s else None
    return rec["bits"] if rec and rec.get("js") == "number" else UNOBSERVED


def _js_float_bits(own_s: str | None, as_float_s: str | None) -> str:
    """A JS-lane float's bits from its TWO records (nanprop r9): `float(v)`'s, cross-checked against `v`'s own when
    that is a number (an unboxed float or a float box: the same f64). Two reads of one float that disagree are a
    transport defect, recorded as `<float(v) bits>!v8:<v bits>`, never as either side."""
    b = _js_bits(as_float_s) if as_float_s else UNOBSERVED
    own = json.loads(own_s) if own_s else None
    if b != UNOBSERVED and own and own.get("js") == "number" and own.get("bits") != b:
        return f"{b}!v8:{own.get('bits')}"
    return b


def _js_deep_node(n: list) -> Any:
    """A JS-lane `_sj_deep` node as THE `deep` node (`_deep_node`): the same canonical shape and order rules."""
    tag, t = n[0], n[1]
    if tag == "f":
        return {"t": _type_with_conflict(t, json.loads(n[2]) if n[2] else None), "b": _js_float_bits(n[2], n[3])}
    if tag == "c":
        return {"t": t, "re": _js_bits(n[2]), "im": _js_bits(n[3])}
    if tag == "e":
        return {"t": t, "e": [_js_deep_node(c) for c in n[2]]}
    if tag == "kv":
        return {"t": t, "kv": [[_js_deep_node(k), _js_deep_node(v)] for k, v in n[2]]}
    if tag == "s":
        return {"t": t, "s": sorted((_js_deep_node(c) for c in n[2]), key=lambda x: json.dumps(x, sort_keys=True))}
    if tag == "cycle":
        return {"t": t, "cycle": True}
    return {"t": t, "r": n[2]}


def _js_exc(n: list) -> dict:
    """A JS-lane `_sj_chain` node as THE exception observation (`observe_exception`): the same fields and rules."""
    if n[0] == "cycle":
        return {"cycle": True, "type": n[1]}
    t, s, a, a_deep, cause, context, suppress = n
    d = {"kind": "raise", "type": t, "str": s, "args": args_token(a, _js_deep_node(a_deep))}
    if cause is not None:
        d["cause"] = _js_exc(cause)
    if context is not None:
        d["context"] = _js_exc(context)
    if suppress:
        d["suppress_context"] = True
    return d


def decode_js_lane(line: str) -> dict:
    """One JS-codegen-lane observation: a JSON object the generated program printed (`JS_LANE_SHOW`): either
    {"raise": [type, str, args]} or the program's own `type()` / `repr` / `str` / `==` / `hash` / `is` reports beside
    the raw V8 records of the value (`v8`) and, for a float instance, of `float(v)` (`v8f`)."""
    o = json.loads(line)
    if "raise" in o:
        return _js_exc(o["raise"])
    v8 = json.loads(o["v8"]) if o.get("v8") else None
    tq = _type_with_conflict(o["type"], v8)
    bits = None
    if o.get("isfloat"):
        bits = _js_float_bits(o.get("v8"), o.get("v8f"))
    eq = o["eq_self"]
    h = OPAQUE if o.get("hash") == OPAQUE else hash_token(
        bool(o.get("reflexive")), o.get("hash"), unhashable=o.get("hash") == "<unhashable>", identity=False,
        salted=bool(o.get("salted")))
    missing = "None" if o.get("isnone") else ("NaN" if bits not in (None, UNOBSERVED) and "!" not in bits
                                               and math.isnan(_from_bits(bits)) else None)
    deep = _deep_json(_js_deep_node(o["deep"])) if "deep" in o else UNOBSERVED
    d = {"kind": "value", "type": tq, "repr": o["repr"], "str": o["str"], "bits": bits, "eq_self": eq, "hash": h,
         "missing": missing, "deep": deep}
    if "is" in o:
        d["is"] = o["is"]
    return d


# the JS codegen lane's in-program observer (Python source the generated program defines; the JS lane cannot import
# this module, so the program reports raw facts and `decode_js_lane` applies THE rules above to them). The program
# defines `_SJ_TYPES` first: {qualified name: class} of the classes the sweep can see. A type is named by IDENTITY
# against that table (`type(x) is cls`: an observation, never an inference); any other type is spelled from its own
# `__module__` / `__qualname__` / `__name__` (the JS runtime reports None for some: recorded as such, so a runtime
# exception that is not an instance of its Python class shows as `None.None|name=ZeroDivisionError`)
#
# nanprop r8 (Codex r7 B1; RCA_nanprop.md R8-B) and r9 (Codex r8 B1; RCA R9 M9-1 option b): ONE bit-preserving
# transport, STRUCTURAL and MEASURED. The r8 observer closed the attribute-call form (`__pyApply(fn, globalThis,
# [v])`) by pattern; Codex r8 then routed the complex arm through a plain array literal (`_sj_obs([float(x.real)][0])`),
# which no pattern lists, and no live control exercised that arm. So, from r9:
#   * ONE emitter. `_sj_rec(v)` is the ONLY function that calls the V8 recorder (`_sj_obs`, a module-level alias: a
#     call of a module-level name lowers to a DIRECT call). Every float the observer reports, at any depth (the
#     result's `v8` / `v8f`; a float node's two records; a complex's real AND imag; container elements, dict keys and
#     values, set elements, nested) reaches the recorder only as `_sj_rec(<the enclosing function's own parameter>)`,
#     optionally under `float()` and `.real` / `.imag`: never a display, subscript, starred value, comprehension or
#     re-bound local. `test_sweep_judge.py::test_the_observer_has_one_float_transport` checks this on the observer's
#     Python AST (structure, not a regex over emitted JS).
#   * TWO records per float, cross-checked: a float's own record and `float(v)`'s must carry the same bits, else the
#     decoder records the conflict (`<bits>!v8:<bits>`), so neither transport is unobservable.
#   * Cycles are detected exactly (an ancestor list compared by `is`, as `_deep_node` compares `id`s).
#   * MEASURED: the live per-arm controls (`test_the_js_lane_controls_are_red`: an unquieted-sNaN mutant per arm) run
#     in ONE program under `NODE_V8_COVERAGE`, and every block of every `_sj_*` function must execute
#     (`test_the_observer_is_fully_covered_by_its_controls`, `COVERAGE_nanprop.md`).
#   * A cell is shown by a FIXED-ARITY helper `_sj_show<n>(cid, f, a0, ..)` calling `f(a0, ..)` (a `*args` rest
#     parameter is a JS Array and `f(*args)` a spread), generated from one template, its `is` report `r is a<i>`; a
#     sweep spells a cell's call ONLY through `js_lane_call` and a payload operand ONLY through `js_lane_float`.
#   * `array_sites()` (`test_sweep_judge.py`) stays as a secondary lint over the emitted JS.
#
# nanprop r10 (Codex r9 B1: `_sj_show2` moved the kernel's result through an array literal BEFORE the checked recorder;
# RCA R10 M10-1 option b): the r9 check listed forbidden forms at the recorder's argument only. From r10:
#   * ONE template with NO intermediate binding: `_sj_show<n>` passes `f(a0, ..)` straight into `_sj_emit<n>` as a call
#     argument; an exception raised after `_sj_emit<n>` was entered (`_sj_entered`) is an observer fault and
#     propagates. The deep walk iterates with plain `for` loops (no comprehension: it lowers to a `pySeq(..)` copy).
#   * THE check is a WHITELIST over the emitted JS of every observer function (`js_float_paths.mjs`).
#   * An exception is observed by `_sj_chain` / `_sj_exc_node` (args by `_sj_deep`, cause / context recursively),
#     the same rule as `observe_exception` (Codex r9 B2).
JS_LANE_MAX_ARITY = 4
JS_LANE_OBSERVE = "_sj_obs"
JS_LANE_RECORD = "_sj_rec"
JS_LANE_FLOAT = "_sj_flt"
JS_LANE_EXACT_FLOAT = "_sj_ffl"  # r10 close-out: `float.__float__`, THE type-exact float read (never `float(x)`)

_JS_LANE_HEAD = r"""
_sj_obs = __sweepJudgeObserve
_sj_flt = __sweepJudgeFloat
_sj_out = __sweepJudgeEmit
_sj_entered = [False]
_sj_ffl = float.__float__
_sj_frepr = float.__repr__
_sj_feq = float.__eq__
_sj_fhash = float.__hash__
_sj_irepr = int.__repr__
_sj_ihash = int.__hash__
_sj_crepr = complex.__repr__
_sj_ceq = complex.__eq__
_sj_chash = complex.__hash__
_sj_srepr = str.__repr__
_sj_sstr = str.__str__
_sj_shash = str.__hash__
_sj_brepr = bytes.__repr__
_sj_bhash = bytes.__hash__
_sj_titer = tuple.__iter__
_sj_liter = list.__iter__
_sj_siter = set.__iter__
_sj_fsiter = frozenset.__iter__
_sj_exc = (@@SJ_EXC@@)
_sj_exc_fields = (@@SJ_EXC_FIELDS@@)


def _sj_rec(v):
    return _sj_obs(v)


def _sj_type(x):
    for qn, tp in _SJ_TYPES.items():
        if type(x) is tp:
            return qn
    return str(type(x).__module__) + '.' + str(type(x).__qualname__) + '|name=' + str(getattr(type(x), '__name__', None))


def _sj_refl(x):
    if isinstance(x, float):
        return _sj_feq(x, x) is True
    if isinstance(x, complex):
        return _sj_ceq(x, x) is True
    if isinstance(x, tuple):
        for e in _sj_titer(x):
            if not _sj_refl(e):
                return False
    return True


def _sj_salted(x):
    if isinstance(x, (str, bytes)):
        return True
    if isinstance(x, tuple):
        for e in _sj_titer(x):
            if _sj_salted(e):
                return True
    if issubclass(type(x), frozenset):
        for e in _sj_fsiter(x):
            if _sj_salted(e):
                return True
    return False


def _sj_xrepr(x, anc):
    for a in anc:
        if a is x:
            return ('[' if isinstance(x, list) else '{') + '.' * 3 + (']' if isinstance(x, list) else '}')
    if x is None:
        return 'None'
    if isinstance(x, bool):
        return 'True' if x is True else 'False'
    if isinstance(x, int):
        return _sj_irepr(x)
    if isinstance(x, float):
        return _sj_frepr(x)
    if isinstance(x, complex):
        return _sj_crepr(x)
    if isinstance(x, str):
        return _sj_srepr(x)
    if isinstance(x, bytes):
        return _sj_brepr(x)
    if isinstance(x, tuple):
        anc.append(x)
        es = []
        for e in _sj_titer(x):
            es.append(_sj_xrepr(e, anc))
        anc.pop()
        return '(' + ', '.join(es) + (',' if len(es) == 1 else '') + ')'
    if isinstance(x, list):
        anc.append(x)
        es = []
        for e in _sj_liter(x):
            es.append(_sj_xrepr(e, anc))
        anc.pop()
        return '[' + ', '.join(es) + ']'
    if isinstance(x, dict):
        anc.append(x)
        es = []
        for p in dict.items(x):
            kv = []
            for q in _sj_titer(p):
                kv.append(_sj_xrepr(q, anc))
            es.append(': '.join(kv))
        anc.pop()
        return '{' + ', '.join(es) + '}'
    if isinstance(x, frozenset):
        if issubclass(type(x), frozenset):
            anc.append(x)
            es = []
            for e in _sj_fsiter(x):
                es.append(_sj_xrepr(e, anc))
            anc.pop()
            return 'frozenset({' + ', '.join(es) + '})' if len(es) > 0 else 'frozenset()'
    if isinstance(x, set):
        anc.append(x)
        es = []
        for e in _sj_siter(x):
            es.append(_sj_xrepr(e, anc))
        anc.pop()
        return '{' + ', '.join(es) + '}' if len(es) > 0 else 'set()'
    return '<opaque>'


def _sj_xstr(x):
    if isinstance(x, str):
        return _sj_sstr(x)
    return _sj_xrepr(x, [])


def _sj_xeq(x):
    if isinstance(x, float):
        return 'True' if _sj_feq(x, x) is True else 'False'
    if isinstance(x, complex):
        return 'True' if _sj_ceq(x, x) is True else 'False'
    if x is None or isinstance(x, (bool, int, str, bytes, tuple, list, dict, set, frozenset)):
        return 'True'
    return '<opaque>'


def _sj_thash(x):
    acc = 2870177450012600261
    n = 0
    for e in _sj_titer(x):
        h = _sj_xhash(e)
        if h == '<unhashable>' or h == '<opaque>':
            return h
        acc = (acc + (int(h) & 18446744073709551615) * 14029467366897019727) & 18446744073709551615
        acc = ((acc << 31) | (acc >> 33)) & 18446744073709551615
        acc = (acc * 11400714785074694791) & 18446744073709551615
        n = n + 1
    acc = (acc + (n ^ 2870177450013471926)) & 18446744073709551615
    m = int(acc == 18446744073709551615)
    return repr((acc - ((acc >> 63) << 64)) * (1 - m) + 1546275796 * m)


def _sj_fhash_x(x):
    acc = 0
    n = 0
    for e in _sj_fsiter(x):
        h = _sj_xhash(e)
        if h == '<unhashable>' or h == '<opaque>':
            return h
        u = int(h) & 18446744073709551615
        acc = acc ^ ((((u ^ 89869747) ^ ((u << 16) & 18446744073709551615)) * 3644798167) & 18446744073709551615)
        n = n + 1
    acc = acc ^ (((n + 1) * 1927868237) & 18446744073709551615)
    acc = acc ^ (acc >> 11) ^ (acc >> 25)
    acc = (acc * 69069 + 907133923) & 18446744073709551615
    m = int(acc == 18446744073709551615)
    return repr((acc - ((acc >> 63) << 64)) * (1 - m) + 590923713 * m)


def _sj_xhash(x):
    if x is None:
        return repr(hash(None))
    if isinstance(x, int):
        return repr(_sj_ihash(x))
    if isinstance(x, float):
        return repr(_sj_fhash(x))
    if isinstance(x, complex):
        return repr(_sj_chash(x))
    if isinstance(x, str):
        return repr(_sj_shash(x))
    if isinstance(x, bytes):
        return repr(_sj_bhash(x))
    if issubclass(type(x), frozenset):
        return _sj_fhash_x(x)
    if isinstance(x, tuple):
        return _sj_thash(x)
    if isinstance(x, (list, dict, set)):
        return '<unhashable>'
    return '<opaque>'


def _sj_float_node(x):
    return ["f", _sj_type(x), _sj_rec(x), _sj_rec(_sj_ffl(x))]


def _sj_complex_node(x):
    return ["c", _sj_type(x), _sj_rec(_sj_ffl(x.real)), _sj_rec(_sj_ffl(x.imag))]


def _sj_deep(x, anc):
    for a in anc:
        if a is x:
            return ["cycle", _sj_type(x)]
    if isinstance(x, float):
        return _sj_float_node(x)
    if isinstance(x, complex):
        return _sj_complex_node(x)
    if isinstance(x, tuple):
        anc.append(x)
        es = []
        for e in _sj_titer(x):
            es.append(_sj_deep(e, anc))
        anc.pop()
        return ["e", _sj_type(x), es]
    if isinstance(x, list):
        anc.append(x)
        es = []
        for e in _sj_liter(x):
            es.append(_sj_deep(e, anc))
        anc.pop()
        return ["e", _sj_type(x), es]
    if isinstance(x, dict):
        anc.append(x)
        kv = []
        for p in dict.items(x):
            pair = []
            for q in _sj_titer(p):
                pair.append(_sj_deep(q, anc))
            kv.append(pair)
        anc.pop()
        return ["kv", _sj_type(x), kv]
    if isinstance(x, frozenset):
        if issubclass(type(x), frozenset):
            anc.append(x)
            es = []
            for e in _sj_fsiter(x):
                es.append(_sj_deep(e, anc))
            anc.pop()
            return ["s", _sj_type(x), es]
    if isinstance(x, set):
        anc.append(x)
        es = []
        for e in _sj_siter(x):
            es.append(_sj_deep(e, anc))
        anc.pop()
        return ["s", _sj_type(x), es]
    return ["r", _sj_type(x), _sj_xrepr(x, [])]


def _sj_exact(x, anc):
    for a in anc:
        if a is x:
            return True
    t = type(x)
    if x is None or t is bool or t is int or t is float or t is complex or t is str or t is bytes:
        return True
    if not (t is tuple or t is list or t is set or t is frozenset or t is dict):
        return False
    ok = True
    if isinstance(x, tuple):
        anc.append(x)
        for e in _sj_titer(x):
            if not _sj_exact(e, anc):
                ok = False
        anc.pop()
    if isinstance(x, list):
        anc.append(x)
        for e in _sj_liter(x):
            if not _sj_exact(e, anc):
                ok = False
        anc.pop()
    if isinstance(x, dict):
        anc.append(x)
        for p in dict.items(x):
            for q in _sj_titer(p):
                if not _sj_exact(q, anc):
                    ok = False
        anc.pop()
    if t is frozenset:
        if isinstance(x, frozenset):
            anc.append(x)
            for e in _sj_fsiter(x):
                if not _sj_exact(e, anc):
                    ok = False
            anc.pop()
    if t is set:
        if isinstance(x, set):
            anc.append(x)
            for e in _sj_siter(x):
                if not _sj_exact(e, anc):
                    ok = False
            anc.pop()
    return ok


def _sj_text_ok(e):
    t = type(e)
    found = False
    for b in _sj_exc:
        if not found and issubclass(t, b):
            found = True
            if getattr(t, '__str__', None) is not getattr(b, '__str__', None):
                return False
    free = False
    for fb, names, reads in _sj_exc_fields:
        if issubclass(t, fb) and not reads:
            free = True
    if not free and not _sj_exact(e.args, []):
        return False
    for fb, names, reads in _sj_exc_fields:
        if issubclass(t, fb):
            builtin = False
            for b in _sj_exc:
                if t is b:
                    builtin = True
            if not builtin:
                return False
            for n in names:
                if not _sj_exact(getattr(e, n, None), []):
                    return False
    return True


def _sj_noinv(a):
    ts = []
    if type(a) is tuple:
        for x in _sj_titer(a):
            ts.append(_sj_type(x))
    return '<__str__ not invoked>|arg types=' + ','.join(ts)


def _sj_etext(e):
    if _sj_text_ok(e):
        return str(e)
    return _sj_noinv(e.args)


def _sj_exc_node(e, anc):
    return [_sj_type(e), _sj_etext(e), _sj_xrepr(e.args, []), _sj_deep(e.args, []), _sj_chain(e.__cause__, anc),
            _sj_chain(e.__context__, anc), e.__suppress_context__ is True]


def _sj_chain(e, anc):
    if e is None:
        return None
    if isinstance(e, BaseException):
        for a in anc:
            if a is e:
                return ["cycle", _sj_type(e)]
        anc.append(e)
        n = _sj_exc_node(e, anc)
        anc.pop()
        return n
    return _sj_exc_node(e, anc)


def _sj_raise(cid, e):
    _sj_out(cid, {"raise": _sj_chain(e, [])})


def _sj_v8f(r):
    if isinstance(r, float):
        return _sj_rec(_sj_ffl(r))
    return ''


def _sj_emit(cid, r, ids):
    o = {"type": _sj_type(r), "repr": _sj_xrepr(r, []), "str": _sj_xstr(r),
         "eq_self": _sj_xeq(r), "hash": _sj_xhash(r), "reflexive": _sj_refl(r), "salted": _sj_salted(r),
         "isfloat": isinstance(r, float), "isnone": r is None, "is": ids,
         "v8": _sj_rec(r), "v8f": _sj_v8f(r),
         "deep": _sj_deep(r, [])}
    _sj_out(cid, o)
"""

# the parameters of the observer's functions that never hold an observed value (a cell id string, the kernel, the
# observer's own `is` list and ancestor stack); `js_float_paths.mjs` checks every call site passes a clean value there
JS_LANE_NONFLOAT_PARAMS = ("cid", "f", "ids", "anc")


def _js_lane_show_n(n: int) -> str:
    """ONE template per arity (nanprop r10, RCA R10 M10-1 (b) 1): `_sj_show<n>(cid, f, a0, ..)` passes the kernel's
    result STRAIGHT into `_sj_emit<n>` as a call argument (no binding of any kind); `_sj_emit<n>` reports `r is a<i>`
    per operand and hands the value to `_sj_emit`. A raise of the kernel is observed; an exception raised once
    `_sj_emit<n>` was entered is an observer fault and PROPAGATES (as CPython's `observe_call` lets it)."""
    ps = "".join(f", a{i}" for i in range(n))
    call = ", ".join(f"a{i}" for i in range(n))
    ids = "".join(f"    if r is a{i}:\n        ids.append({i})\n" for i in range(n))
    return (f"\n\ndef _sj_emit{n}(cid, r{ps}):\n    _sj_entered[0] = True\n    ids = []\n{ids}"
            f"    _sj_emit(cid, r, ids)\n"
            f"\n\ndef _sj_show{n}(cid, f{ps}):\n    _sj_entered[0] = False\n    try:\n"
            f"        _sj_emit{n}(cid, f({call}){ps})\n    except Exception as e:\n        if _sj_entered[0]:\n"
            f"            raise\n        _sj_raise(cid, e)\n")


# round 2 (R2-M3): the builtin exception classes the JS lane's text rule tests against (`_sj_text_ok`), MOST-DERIVED
# first (CPython's own hierarchy, by MRO length), minus the names pyths does not define (its compile refuses them);
# and the field-reading classes with the fields their builtin text slot reads (the same table as `EXC_TEXT_FIELDS`)
JS_LANE_EXC_UNSUPPORTED = ("TabError", "IndentationError", "ExceptionGroup", "BaseExceptionGroup", "_IncompleteInputError")
JS_LANE_EXC = tuple(sorted({id(c): c for c in vars(builtins).values() if isinstance(c, type)
                            and issubclass(c, BaseException) and c.__name__ not in JS_LANE_EXC_UNSUPPORTED}.values(),
                           key=lambda c: (-len(c.__mro__), c.__name__)))
_JS_LANE_HEAD = _JS_LANE_HEAD.replace("@@SJ_EXC@@", ", ".join(c.__name__ for c in JS_LANE_EXC) + ",").replace(
    "@@SJ_EXC_FIELDS@@", ", ".join(f"({c.__name__}, {f!r}, {c not in EXC_TEXT_ARGS_FREE})" for c, f in EXC_TEXT_FIELDS.items()
                                   if c.__name__ not in JS_LANE_EXC_UNSUPPORTED) + ",")
JS_LANE_SHOW = _JS_LANE_HEAD + "".join(_js_lane_show_n(n) for n in range(JS_LANE_MAX_ARITY + 1))


def js_lane_call(cid: str, fn: str, arg_srcs: Sequence[str]) -> str:
    """THE spelling of one JS-lane cell: `_sj_show<n>('<cid>', fn, a0, ..)`, each operand a direct parameter."""
    if len(arg_srcs) > JS_LANE_MAX_ARITY:
        raise ValueError(f"js_lane_call: arity {len(arg_srcs)} > JS_LANE_MAX_ARITY {JS_LANE_MAX_ARITY}")
    return f"_sj_show{len(arg_srcs)}({cid!r}, {fn}" + "".join(f", {a}" for a in arg_srcs) + ")"


def js_lane_float(bits_hex: str) -> str:
    """THE spelling of an f64 operand that has no Python literal (a payload or signalling NaN), from its exact
    big-endian bits: `_sj_flt('<hex>')`, a direct call of the module-level alias (never an attribute call)."""
    if len(bits_hex) != 16 or any(c not in "0123456789abcdef" for c in bits_hex):
        raise ValueError(f"js_lane_float: not 16 lowercase hex digits: {bits_hex!r}")
    return f"{JS_LANE_FLOAT}({bits_hex!r})"
