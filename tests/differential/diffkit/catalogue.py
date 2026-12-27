"""diffkit catalogue: THE shared edge-value catalogue (RCA_relprep5.md M5; REVIEW B5 "generate the cases from
CPython ... the edge-value catalogue").

Every generator that sweeps a surface crosses it with THESE cells and proves it with `require`; no generator keeps a
value table of its own. Two tables, deliberately independent:

  CELLS   (`FAMILIES`): every value, as name -> expression over the names `SETUP` defines. A cell that needs a
          library says so (`NEEDS`); a generator states what its setup provides (`provides=("pandas",)`).
  KINDS   the REQUIRED manifest: the Values list of the agents' rules ("Edge sweep"), transcribed ONCE as
          (kind id, the rules' words, a predicate over an evaluated VALUE). The manifest names no cell and a cell
          names no kind: which kinds a cell is, is COMPUTED by evaluating its expression (`classify`).

The catalogue is complete only when every kind is the computed kind of some cell (`check`). An axis of a generator is
complete only when the cells it carries are every cell its setup can spell, and so every kind (`require`). Both fail
closed with a `DiffkitError` naming what is absent. Required coverage is therefore never read from the table that
generates the coverage: a kind the rules mandate and no cell has is RED here, for every generator at once.

  import diffkit
  K = diffkit.catalogue
  SETUP = K.SETUP + "..."                      # the program's setup: the names the expressions use
  for name, expr in K.cells(("pandas",)).items(): ...
  K.require(carried_cell_names, ("pandas",), "my generator: the keyword path")

The polars null of the rules is the `None` cell inside a polars column: a data-axis shape, the generator's to build.
The controls are in `test_diffkit_controls.py` (`test_relprep5_*`): every kind dropped is RED, every cell dropped
from an axis is RED, the manifest is pinned, and no subclass predicate holds on the base-coerced twin of its cell.
"""
from __future__ import annotations

import struct
import unicodedata

import core as C

# the names every cell expression may use; a generator's setup starts with this source, verbatim on both sides
SETUP = r'''
import struct


def _f(h):
    return struct.unpack(">d", bytes.fromhex(h))[0]


class IntSub(int):
    pass


class FloatSub(float):
    pass


class ComplexSub(complex):
    pass


class StrSub(str):
    pass


class BytesSub(bytes):
    pass


class ListSub(list):
    pass


class DictSub(dict):
    pass


def _plain_repr(self):
    # a library may print a constant in ITS OWN message (polars: "found value of type Object: <repr>"); the default
    # `object.__repr__` carries a memory address, which differs per process and would differ on both sides for no
    # reason of the code under test
    return "<" + type(self).__name__ + ">"


# an object DEFINING one conversion / comparison slot ...
class Idx:
    __repr__ = _plain_repr

    def __index__(self):
        return 7


class HasInt:
    __repr__ = _plain_repr

    def __int__(self):
        return 7


class HasFloat:
    __repr__ = _plain_repr

    def __float__(self):
        return 0.5


class HasComplex:
    __repr__ = _plain_repr

    def __complex__(self):
        return 1j


class HasEq:
    __repr__ = _plain_repr

    def __eq__(self, other):
        return self is other

    def __hash__(self):
        return 11


class HasHash:
    __repr__ = _plain_repr

    def __hash__(self):
        return 13


# ... one with the slot SET TO None ...
class NoIndex:
    __repr__ = _plain_repr
    __index__ = None


class NoInt:
    __repr__ = _plain_repr
    __int__ = None


class NoFloat:
    __repr__ = _plain_repr
    __float__ = None


class NoComplex:
    __repr__ = _plain_repr
    __complex__ = None


class NoEq:
    __repr__ = _plain_repr
    __eq__ = None


class NoHash:
    __repr__ = _plain_repr
    __hash__ = None


# ... and one whose slot RETURNS A SUBCLASS instance of the type the protocol asks for
class SubIndex:
    __repr__ = _plain_repr

    def __index__(self):
        return IntSub(7)


class SubInt:
    __repr__ = _plain_repr

    def __int__(self):
        return IntSub(7)


class SubFloat:
    __repr__ = _plain_repr

    def __float__(self):
        return FloatSub(0.5)


class SubComplex:
    __repr__ = _plain_repr

    def __complex__(self):
        return ComplexSub(1j)


class SubEq:
    __repr__ = _plain_repr

    def __eq__(self, other):
        return IntSub(self is other)

    def __hash__(self):
        return 17


class SubHash:
    __repr__ = _plain_repr

    def __hash__(self):
        return IntSub(19)
'''

# ------------------------------------------------------------------------------------------------------ the cells
# floats by their exact bits (name -> big-endian hex): no value is spelled as a literal a parser could normalise
FLOAT_BITS = {
    "p0": "0000000000000000", "n0": "8000000000000000", "p1": "3ff0000000000000", "n1": "bff0000000000000",
    "p05": "3fe0000000000000", "n05": "bfe0000000000000", "big": "7e37e43c8800759c", "tiny": "0000000000000001",
    "pinf": "7ff0000000000000", "ninf": "fff0000000000000", "pnan": "7ff8000000000000", "nnan": "fff8000000000000",
    "pnan_payload": "7ff8000000000123", "nnan_payload": "fff800000000beef", "snan": "7ff0000000000001",
}
PROTOCOLS = ("index", "int", "float", "complex", "eq", "hash")
FAMILIES = {
    "float": {n: f"_f({h!r})" for n, h in FLOAT_BITS.items()},
    "int": {"i0": "0", "i1": "1", "im1": "-1", "i2p53": "2**53", "i2p53p1": "2**53 + 1", "imax": "2**63 - 1",
            "imin": "-2**63"},
    "bigint": {"b64": "2**64", "bm70": "-(2**70)", "bhuge": "10**40"},
    # a lone surrogate is built at run time: a `'\\ud83d'` LITERAL is a compile-time refusal (refusal:lone-surrogate-literal)
    "str": {"s_empty": "''", "s_a": "'a'", "s_nonbmp": "'\\U0001F600'", "s_surrogate": "chr(0xD83D)",
            "s_nul": "'a\\x00b'", "s_combining": "'e\\u0301'"},
    "missing": {"m_none": "None", "m_nan": "_f('7ff8000000000000')", "m_nnan": "_f('fff8000000000000')",
                "m_na": "pd.NA", "m_nat": "pd.NaT"},
    "object": {
        "o_intsub": "IntSub(1)", "o_floatsub": "FloatSub(_f('8000000000000000'))", "o_strsub": "StrSub('a')",
        "o_bytessub": "BytesSub(b'a')", "o_listsub": "ListSub([1])", "o_dictsub": "DictSub({'a': 1})",
        "o_index": "Idx()", "o_int": "HasInt()", "o_float": "HasFloat()", "o_complex": "HasComplex()",
        "o_eq": "HasEq()", "o_hash": "HasHash()",
        "o_index_none": "NoIndex()", "o_int_none": "NoInt()", "o_float_none": "NoFloat()",
        "o_complex_none": "NoComplex()", "o_eq_none": "NoEq()", "o_hash_none": "NoHash()",
        "o_index_sub": "SubIndex()", "o_int_sub": "SubInt()", "o_float_sub": "SubFloat()",
        "o_complex_sub": "SubComplex()", "o_eq_sub": "SubEq()", "o_hash_sub": "SubHash()",
        "o_bytes": "b''", "o_bytes2": "b'\\x00\\xff'",
        "o_list0": "[]", "o_list1": "[1]", "o_tuple0": "()", "o_tuple1": "(1,)", "o_dict0": "{}",
        "o_dict1": "{'a': 1}", "o_set0": "set()", "o_set1": "{1}", "o_fset0": "frozenset()",
        "o_fset1": "frozenset({1})",
        "o_true": "True", "o_false": "False"},
}
# what a cell's expression needs beyond SETUP (the library its setup must import, under the name the cell spells)
NEEDS = {"m_na": ("pandas",), "m_nat": ("pandas",)}
LIBRARIES = {"pandas": "import pandas as pd"}


# ---------------------------------------------------------------------------------------- the required manifest
def _bits(v) -> str | None:
    return struct.pack(">d", v).hex() if type(v) is float else None


def _is(tp, value):
    return lambda v: type(v) is tp and v == value


def _float(bits):
    return lambda v: _bits(v) == bits


def _nan(sign):
    return lambda v: type(v) is float and v != v and (_bits(v)[0] in "89abcdef") == sign


def _subclass(base):
    return lambda v: isinstance(v, base) and type(v) is not base and type(v) is not bool


def _plain(v) -> bool:
    """`v` is an instance of a class written in Python directly under `object` (no builtin value type behind it)."""
    tp = type(v)
    return bool(tp.__flags__ & (1 << 9)) and tp.__mro__ == (tp, object)


_MISSING = object()
_RETURNS = {"index": int, "int": int, "float": float, "complex": complex, "eq": int, "hash": int}


def _slot(v, name):
    return vars(type(v)).get(f"__{name}__", _MISSING) if _plain(v) else _MISSING


def _defines(name):
    return lambda v: callable(_slot(v, name))


def _set_to_none(name):
    return lambda v: _slot(v, name) is None


def _returns_subclass(name):
    def pred(v):
        fn = _slot(v, name)
        if not callable(fn):
            return False
        out = fn(v, v) if name == "eq" else fn(v)
        return _subclass(_RETURNS[name])(out)
    return pred


def _container(tp, n):
    return lambda v: type(v) is tp and len(v) == n


def _library(module, name):
    return lambda v: type(v).__module__.partition(".")[0] == module and type(v).__name__ == name


# (kind id, the rules' words, the predicate over a VALUE, what the kind needs)
KINDS = (
    [("int-0", "0", _is(int, 0), ()), ("float-neg-zero", "-0.0", _float("8000000000000000"), ()),
     ("float-zero", "0.0", _float("0000000000000000"), ()), ("int-1", "1", _is(int, 1), ()),
     ("int-neg-1", "-1", _is(int, -1), ()), ("int-2**53", "2**53", _is(int, 2**53), ()),
     ("int-2**53+1", "2**53+1", _is(int, 2**53 + 1), ()), ("int-2**63-1", "2**63-1", _is(int, 2**63 - 1), ()),
     ("int-neg-2**63", "-2**63", _is(int, -2**63), ()),
     ("bigint", "a large bigint", lambda v: type(v) is int and abs(v) >= 2**64, ()),
     ("float-0.5", "0.5", _float("3fe0000000000000"), ()), ("float-neg-0.5", "-0.5", _float("bfe0000000000000"), ()),
     ("float-1e300", "1e300", _float("7e37e43c8800759c"), ()), ("float-5e-324", "5e-324", _float("0000000000000001"), ()),
     ("float-inf", "inf", _float("7ff0000000000000"), ()), ("float-neg-inf", "-inf", _float("fff0000000000000"), ()),
     ("float-nan", "nan", _nan(False), ()), ("float-neg-nan", "-nan (sign-checked)", _nan(True), ()),
     ("bool-True", "True", lambda v: v is True, ()), ("bool-False", "False", lambda v: v is False, ())]
    + [(f"{b.__name__}-subclass", f"a {b.__name__} SUBCLASS instance", _subclass(b), ())
       for b in (int, float, str, bytes, list, dict)]
    + [(f"defines-__{p}__", f"an object defining __{p}__", _defines(p), ()) for p in PROTOCOLS]
    + [(f"__{p}__-set-to-None", f"__{p}__ set to None", _set_to_none(p), ()) for p in PROTOCOLS]
    + [(f"__{p}__-returning-a-subclass", f"__{p}__ returning a subclass", _returns_subclass(p), ()) for p in PROTOCOLS]
    + [("str-empty", "''", _is(str, ""), ()), ("str-a", "'a'", _is(str, "a"), ()),
       ("str-non-BMP", "non-BMP", lambda v: type(v) is str and any(ord(c) > 0xFFFF for c in v), ()),
       ("str-lone-surrogate", "a lone surrogate", lambda v: type(v) is str and any(0xD800 <= ord(c) <= 0xDFFF for c in v), ()),
       ("str-NUL", "NUL", lambda v: type(v) is str and "\x00" in v, ()),
       ("str-combining", "combining marks", lambda v: type(v) is str and any(unicodedata.combining(c) for c in v), ()),
       ("bytes-empty", "b''", _is(bytes, b""), ()), ("None", "None", lambda v: v is None, ()),
       ("pandas-NA", "pandas NA", _library("pandas", "NAType"), ("pandas",)),
       ("pandas-NaT", "pandas NaT", _library("pandas", "NaTType"), ("pandas",))]
    + [(f"{tp.__name__}-{'empty' if n == 0 else '1-element'}", f"an {'empty' if n == 0 else '1-element'} {tp.__name__}",
        _container(tp, n), ()) for tp in (list, tuple, dict, set, frozenset) for n in (0, 1)]
)
SUBCLASS_KINDS = tuple(f"{b.__name__}-subclass" for b in (int, float, str, bytes, list, dict))


# ----------------------------------------------------------------------------------------------------- the API
def _provided(needs, provides) -> bool:
    return all(n in provides for n in needs)


def cells(provides=()) -> dict:
    """{cell name: its expression}, in family order, for a setup that provides `provides` (library names)."""
    unknown = sorted(set(provides) - set(LIBRARIES))
    if unknown:
        raise C.DiffkitError(f"catalogue: unknown library {unknown} (known: {sorted(LIBRARIES)})")
    out = {}
    for fam, table in FAMILIES.items():
        for name, expr in table.items():
            if name in out:
                raise C.DiffkitError(f"catalogue: the cell {name} is named twice")
            if _provided(NEEDS.get(name, ()), provides):
                out[name] = expr
    return out


def family(fam: str, provides=()) -> dict:
    """The cells of one family (`float`, `int`, `bigint`, `str`, `missing`, `object`) a setup can spell."""
    return {n: e for n, e in FAMILIES[fam].items() if _provided(NEEDS.get(n, ()), provides)}


def kinds(provides=()) -> list:
    """The REQUIRED kind ids for a setup that provides `provides`, in the manifest's order."""
    return [k for k, _words, _pred, needs in KINDS if _provided(needs, provides)]


def values(provides=()) -> dict:
    """{cell name: its VALUE}: each expression evaluated once in one fresh namespace of `SETUP` (+ the libraries)."""
    ns: dict = {"__name__": "diffkit_catalogue_cells"}
    exec(SETUP, ns)  # noqa: S102 -- the catalogue's own source
    for lib in provides:
        try:
            exec(LIBRARIES[lib], ns)  # noqa: S102
        except ImportError as e:
            raise C.DiffkitError(f"catalogue: the cells that need {lib} cannot be evaluated here: {e}") from None
    return {name: eval(expr, ns) for name, expr in cells(provides).items()}  # noqa: S307


def classify(provides=()) -> dict:
    """{cell name: the frozenset of kind ids its VALUE is}: computed, never declared."""
    preds = [(k, pred) for k, _words, pred, needs in KINDS if _provided(needs, provides)]
    return {name: frozenset(k for k, pred in preds if pred(v)) for name, v in values(provides).items()}


def cells_of(kind_ids, provides=()) -> set:
    """The cells whose value is one of `kind_ids`."""
    want = set(kind_ids)
    unknown = sorted(want - {k for k, *_ in KINDS})
    if unknown:
        raise C.DiffkitError(f"catalogue: unknown kind {unknown}")
    return {name for name, ks in classify(provides).items() if ks & want}


def check(provides=tuple(LIBRARIES)) -> None:
    """The catalogue is COMPLETE: every required kind is the computed kind of at least one cell. Fails closed."""
    ids = [k for k, *_ in KINDS]
    if len(set(ids)) != len(ids) or not ids:
        raise C.DiffkitError(f"catalogue: the manifest is empty or names a kind twice: {sorted(ids)}")
    have = set().union(*classify(provides).values()) if cells(provides) else set()
    short = [k for k in kinds(provides) if k not in have]
    if short:
        raise C.DiffkitError(f"catalogue: INCOMPLETE: no cell is of the required kind {short} "
                             f"(the rules' Values list; add the cell to diffkit/catalogue.py, never to a generator)")


def require(carried, provides=(), what: str = "a generator axis") -> None:
    """`carried` (cell names) is the WHOLE catalogue a setup providing `provides` can spell: every cell, and so every
    required kind. Fails closed, naming the absent cells and the kinds that go with them."""
    check(provides)
    carried = set(carried)
    by_cell = classify(provides)
    unknown = sorted(carried - set(by_cell))
    if unknown:
        raise C.DiffkitError(f"{what}: carries {unknown}: not catalogue cells for a setup providing {list(provides)}")
    absent = sorted(set(by_cell) - carried)
    have = set().union(*(by_cell[n] for n in carried)) if carried else set()
    lost = [k for k in kinds(provides) if k not in have]
    if absent or lost or not carried:
        raise C.DiffkitError(f"{what}: does not carry the whole catalogue: absent cells {absent}; "
                             f"required kinds no carried cell is: {lost}")
