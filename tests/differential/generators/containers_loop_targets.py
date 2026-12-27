"""A shared diffkit generator: CONTAINER FILLS and LOOP / STORE TARGETS, from the CPython branches that decide them.

Four mechanisms, each generated from the branch table of the CPython 3.14.7 code that decides it:

  extend   `Objects/listobject.c:_list_extend` (the receiver itself; an exact list / tuple / set / dict / dict
           view; any other iterable through `list_extend_iter_lock_held`, each item appended as it arrives, the
           items before an error kept) for `xs.extend(src)` and `xs += src`, on a provably-list receiver and an
           unknown one; `Objects/dictobject.c:merge_from_seq2_lock_held` for `d.update(pairs)` and `dict(pairs)`
           (each pair stored as it arrives, `PySequence_Fast` of each element, the numbered length message).
           Axes: the source kind (every branch, plus a source that raises after k items and one that reads the
           receiver) x the shared edge-value catalogue as the items.
  loops    `Python/codegen.c:codegen_for` / `codegen_sync_comprehension_generator` -> `assignment_helper`
           (`UNPACK_SEQUENCE` / `UNPACK_EX`), decided by `Python/ceval.c:_PyEval_UnpackIterableStackRef`.
           Axes: the loop form (a `for` statement binding fresh names, pre-bound names written bare, names the body
           reassigns, a module-level loop; list / set / dict comprehensions with and without a filter, a
           generator expression, a second `for` clause) x the target shape (flat, list, nested, starred first /
           middle / last, nested beside a star) x the item (an exact tuple / list / dict of each arity around the
           target's, a str, a generator, an endless iterator, a set, a tuple subclass overriding `__iter__`, a
           user iterable, a non-iterable) x the catalogue as the bound values (identity included).
  sets     `Objects/setobject.c:setiter_iternext` (the size recorded at creation compared before each item and at
           exhaustion; the sticky error state) and `setiter_len`. Axes: the iteration site (a `for` over a set
           literal and over an unknown value, each comprehension form, a generator expression, `iter` / `next`,
           `map`, `min` with a key, a set subclass) x the mutation (add new / existing, discard present / absent,
           pop, clear, update, the in-place operators, a same-size change then break, a change on the last item)
           x the catalogue's hashable cells as the element.
  stores   `codegen.c:assignment_helper` for a starred pattern: `UNPACK_EX`, then each element in Store context
           (`STORE_SUBSCR` / `STORE_ATTR` / `STORE_NAME`) in order. Axes: the element kinds (name, a dict item with
           an int / str key, a list index, a list slice, an attribute, a property, an object recording its
           `__setitem__` calls) x the star position x the star's own target kind x the right-hand side (exact,
           longer, too short, a str, a generator) x the catalogue as the stored values.

Every case returns raw values (the observer judges them): the state the operation leaves, what it raised, and the
identity of each stored value with the value given. One program per group and lane (`compile`, `run`).

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/containers_loop_targets.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/containers_loop_targets.py \\
      --main-pyths <main pyths> --main-repo <main tree>
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

K = diffkit.catalogue
LANES = ("compile", "run")
PINS = HERE / "containers_loop_targets.pins.json"
HG_PINS = HERE / "containers_loop_targets.hg_pins.json.gz"
BOOTSTRAP = os.environ.get("CONTAINERS_LOOP_TARGETS_BOOTSTRAP") == "1"
CHUNK = 40

HELPERS = r'''
class Boom(Exception):
    pass


def gen_of(items, fail_after=-1):
    i = 0
    for v in items:
        if i == fail_after:
            raise Boom("boom at " + str(i))
        yield v
        i += 1
    if fail_after >= i:
        raise Boom("boom at end")


class UserIter:
    def __init__(self, items):
        self.items = items

    def __iter__(self):
        return iter(self.items)


class TupIter(tuple):
    def __iter__(self):
        return iter(["over", "ridden"])


class ListIter(list):
    def __iter__(self):
        return iter(["over", "ridden"])


class TupSub(tuple):
    pass


class ListSubP(list):
    pass


class SetSubP(set):
    pass


def count_from(n):
    while True:
        yield n
        n += 1


def src_of(kind, items):
    if kind == "list":
        return list(items)
    if kind == "tuple":
        return tuple(items)
    if kind == "gen":
        return gen_of(items)
    if kind == "iter":
        return iter(list(items))
    if kind == "user":
        return UserIter(list(items))
    if kind == "listsub":
        return ListSubP(items)
    if kind == "tuplesub":
        return TupSub(items)
    if kind == "listiter":
        return ListIter(items)
    if kind == "tupiter":
        return TupIter(items)
    if kind == "map":
        return map(lambda v: v, list(items))
    if kind == "set":
        return set(items)
    if kind == "frozenset":
        return frozenset(items)
    if kind == "dict":
        return dict.fromkeys(items)
    if kind == "keys":
        return dict.fromkeys(items).keys()
    if kind == "values":
        return {i: v for i, v in enumerate(items)}.values()
    if kind == "items":
        return {i: v for i, v in enumerate(items)}.items()
    if kind == "str":
        return "".join(str(v) for v in items)
    if kind == "range":
        return range(len(items))
    raise ValueError(kind)


def caught(e):
    return ("raised", type(e).__name__, str(e))


# ---- extend: the four access paths -------------------------------------------------------------------------
# (each provably-list local has its own name: a name's type facts are shared across the module's functions, and
# `xs` is a parameter elsewhere)
def ext_local(src):
    xl = [0]
    try:
        xl.extend(src)
    except Exception as e:
        return (caught(e), xl)
    return ("ok", xl)


def ext_param(xs, src):
    try:
        xs.extend(src)
    except Exception as e:
        return (caught(e), xs)
    return ("ok", xs)


def iadd_local(src):
    xs = [0]
    ys = xs
    try:
        xs += src
    except Exception as e:
        return (caught(e), xs, ys is xs)
    return ("ok", xs, ys is xs)


def iadd_param(xs, src):
    ys = xs
    try:
        xs += src
    except Exception as e:
        return (caught(e), xs, ys is xs)
    return ("ok", xs, ys is xs)


def ext_self_local():
    xs = [1, 2]
    xs.extend(xs)
    return xs


def ext_self_param(xs):
    xs.extend(xs)
    return xs


def iadd_self_local():
    xs = [1, 2]
    xs += xs
    return xs


def iadd_self_param(xs):
    xs += xs
    return xs


def ext_reads_local(n):
    xr = [1, 2]
    xr.extend(len(xr) for _ in range(n))
    return xr


def ext_reads_param(xs, n):
    xs.extend(len(xs) for _ in range(n))
    return xs


def iadd_reads_local(n):
    xs = [1, 2]
    xs += (len(xs) for _ in range(n))
    return xs


def ext_display_local(v):
    xd = [0]
    xd.extend([v, v])
    xd.extend((v,))
    return (xd, xd[-1] is v)


def ext_cell_local(src):
    xc = []
    xc.extend(src)
    return xc


# ---- dict.update / dict(): pairs ---------------------------------------------------------------------------
def upd(d, src):
    try:
        d.update(src)
    except Exception as e:
        return (caught(e), d)
    return ("ok", d)


def upd_kw(d, src):
    try:
        d.update(src, z=26)
    except Exception as e:
        return (caught(e), d)
    return ("ok", d)


def dict_ctor(src):
    try:
        return ("ok", dict(src))
    except Exception as e:
        return caught(e)


def dict_ctor_kw(src):
    try:
        return ("ok", dict(src, z=26))
    except Exception as e:
        return caught(e)


def dict_ctor_star(m):
    try:
        return ("ok", dict(**m))
    except Exception as e:
        return caught(e)


# ---- sets: iteration while the body mutates the set --------------------------------------------------------
def mutate(s, how, x, n, n0):
    if how == "add_new":
        s.add(("new", n))
    elif how == "add_existing":
        s.add(x)
    elif how == "discard_cur":
        s.discard(x)
    elif how == "discard_absent":
        s.discard(("absent",))
    elif how == "pop":
        s.pop()
    elif how == "clear":
        s.clear()
    elif how == "update_new":
        s.update([("u", n)])
    elif how == "update_existing":
        s.update([x])
    elif how == "ior":
        s |= {("o", n)}
    elif how == "isub":
        s -= {x}
    elif how == "iand":
        s &= set()
    elif how == "last_add":
        if n == n0:
            s.add(("last", n))
    elif how == "last_discard":
        if n == n0:
            s.discard(x)
    elif how == "none":
        pass
    else:
        raise ValueError(how)


def set_for_lit(how, k):
    s = {k}
    n = 0
    try:
        for x in s:
            n += 1
            mutate(s, how, x, n, 1)
    except RuntimeError as e:
        return (caught(e), n, len(s))
    return ("ok", n, len(s))


def set_for_lit2(how):
    s = {1, 2}
    n = 0
    try:
        for x in s:
            n += 1
            mutate(s, how, x, n, 2)
    except RuntimeError as e:
        return (caught(e), n, len(s))
    return ("ok", n, len(s))


def set_for_param(s, how):
    n0 = len(s)
    n = 0
    try:
        for x in s:
            n += 1
            mutate(s, how, x, n, n0)
    except RuntimeError as e:
        return (caught(e), n, len(s))
    return ("ok", n, len(s))


def set_same_size_break(s):
    n = 0
    for x in s:
        n += 1
        s.discard(x)
        s.add(("swap", n))
        break
    return (n, len(s))


def set_listcomp(s, how):
    n0 = len(s)
    box = [0]
    def step(x):
        box[0] += 1
        mutate(s, how, x, box[0], n0)
        return box[0]
    try:
        r = [step(x) for x in s]
    except RuntimeError as e:
        return (caught(e), box[0], len(s))
    return ("ok", len(r), len(s))


def set_listcomp_if(s, how):
    n0 = len(s)
    box = [0]
    def step(x):
        box[0] += 1
        mutate(s, how, x, box[0], n0)
        return True
    try:
        r = [x for x in s if step(x)]
    except RuntimeError as e:
        return (caught(e), box[0], len(s))
    return ("ok", len(r), len(s))


def set_setcomp(s, how):
    n0 = len(s)
    box = [0]
    def step(x):
        box[0] += 1
        mutate(s, how, x, box[0], n0)
        return box[0]
    try:
        r = {step(x) for x in s}
    except RuntimeError as e:
        return (caught(e), box[0], len(s))
    return ("ok", len(r), len(s))


def set_dictcomp(s, how):
    n0 = len(s)
    box = [0]
    def step(x):
        box[0] += 1
        mutate(s, how, x, box[0], n0)
        return box[0]
    try:
        r = {step(x): 0 for x in s}
    except RuntimeError as e:
        return (caught(e), box[0], len(s))
    return ("ok", len(r), len(s))


def set_genexp(s, how):
    n0 = len(s)
    box = [0]
    def step(x):
        box[0] += 1
        mutate(s, how, x, box[0], n0)
        return box[0]
    try:
        r = list(step(x) for x in s)
    except RuntimeError as e:
        return (caught(e), box[0], len(s))
    return ("ok", len(r), len(s))


def set_nested_comp(s, how):
    n0 = len(s)
    box = [0]
    def step(x):
        box[0] += 1
        mutate(s, how, x, box[0], n0)
        return box[0]
    try:
        r = [step(x) for _ in [0] for x in s]
    except RuntimeError as e:
        return (caught(e), box[0], len(s))
    return ("ok", len(r), len(s))


def set_map(s, how):
    n0 = len(s)
    box = [0]
    def step(x):
        box[0] += 1
        mutate(s, how, x, box[0], n0)
        return box[0]
    try:
        r = list(map(step, s))
    except RuntimeError as e:
        return (caught(e), box[0], len(s))
    return ("ok", len(r), len(s))


def set_iter_next(s, how):
    it = iter(s)
    out = []
    x = next(it)
    mutate(s, how, x, 1, len(s))
    for _ in range(3):
        try:
            out.append(("v", next(it)))
        except RuntimeError as e:
            out.append(caught(e))
        except StopIteration:
            out.append("stop")
    return (len(out), [o if o == "stop" or o[0] == "raised" else "item" for o in out])


def set_length_hint(s, how):
    it = iter(s)
    before = it.__length_hint__()
    mutate(s, how, None, 1, len(s))
    return (before, it.__length_hint__())


class GetItemOnly:
    def __init__(self, items):
        self.items = list(items)

    def __getitem__(self, i):
        return self.items[i]


class IterTypeErr:
    def __iter__(self):
        raise TypeError("iter refused")


class IterValueErr:
    def __iter__(self):
        raise ValueError("iter failed")


class IterNonIter:
    def __iter__(self):
        return 5


class IAddHook:
    def __init__(self, ni):
        self.ni = ni
        self.log = []

    def __iadd__(self, o):
        self.log.append(("iadd", o))
        if self.ni:
            return NotImplemented
        return ("from-iadd", o)

    def __add__(self, o):
        self.log.append(("add", o))
        return ("from-add", o)


def iadd_any(a, b):
    try:
        a += b
    except Exception as e:
        return caught(e)
    return a


def iadd_hook(ni):
    h = IAddHook(ni)
    r = iadd_any(h, 5)
    return (r, h.log)


def set_update_sub():
    s = {1}
    s.update(SetSubP({2, 3}))
    s.difference_update(SetSubP({2}))
    return sorted(s)


class Mapping:
    def keys(self):
        return ["m1", "m2"]

    def __getitem__(self, k):
        return k + "!"


def set_self_op(how):
    s = {1, 2}
    if how == "update":
        s.update(s)
    elif how == "difference_update":
        s.difference_update(s)
    elif how == "intersection_update":
        s.intersection_update(s)
    elif how == "symmetric_difference_update":
        s.symmetric_difference_update(s)
    elif how == "ior":
        s |= s
    elif how == "isub":
        s -= s
    elif how == "iand":
        s &= s
    elif how == "ixor":
        s ^= s
    return sorted(s)


def dict_iter_next(how):
    d = {1: 1, 2: 2}
    it = iter(d)
    next(it)
    if how == "add":
        d[3] = 3
    elif how == "del":
        del d[2]
    out = []
    for _ in range(3):
        try:
            out.append(("v", next(it)))
        except RuntimeError as e:
            out.append(caught(e))
        except StopIteration:
            out.append("stop")
    return out


# ---- stores: starred patterns whose elements are not plain names -------------------------------------------
class Rec:
    def __init__(self):
        self.log = []

    def __setitem__(self, k, v):
        if type(k).__name__ == "slice":
            self.log.append(("slice", k.start, k.stop, k.step, v))
        else:
            self.log.append(("item", k, v))


class Obj:
    pass


class Prop:
    def __init__(self):
        self.log = []

    @property
    def p(self):
        return self.log

    @p.setter
    def p(self, v):
        self.log.append(("p", v))
'''

# The catalogue's own `_f` decodes a cell's IEEE bits with `struct`, which the JS lanes do not compile; this decoder
# spells the same values with `math` (a payload NaN decodes to the quiet NaN of its sign). It replaces `_f` on BOTH
# sides, so every cell is the same value to CPython and to the build under test.
_STRUCT_F = 'import struct\n\n\ndef _f(h):\n    return struct.unpack(">d", bytes.fromhex(h))[0]\n'
_MATH_F = (
    "import math\n\n\ndef _f(h):\n    b = int(h, 16)\n    sign = -1.0 if b >> 63 else 1.0\n"
    "    e = (b >> 52) & 2047\n    m = b & ((1 << 52) - 1)\n    if e == 2047:\n"
    "        if m == 0:\n            return sign * math.inf\n        return math.copysign(math.nan, sign)\n"
    "    if e == 0:\n        return sign * (float(m) * 2.0 ** -1074)\n"
    "    return sign * (float(m + (1 << 52)) * 2.0 ** (e - 1075))\n"
)
if _STRUCT_F not in K.SETUP:
    raise diffkit.DiffkitError("containers_loop_targets: the catalogue's `_f` changed; update the math decoder")
SETUP = K.SETUP.replace(_STRUCT_F, _MATH_F) + HELPERS

# ---------------------------------------------------------------------------------------------------------------
# axes

CELLS = K.cells(())  # name -> expression over K.SETUP


def _hashable_cells():
    vals = K.values(())
    out = []
    for name in CELLS:
        try:
            hash(vals[name])
        except TypeError:
            continue
        out.append(name)
    return out


HASHABLE = _hashable_cells()

# _list_extend's branch table: identity is its own row; every other source kind; a raising source after k items
EXT_KINDS = ["list", "tuple", "gen", "iter", "user", "listsub", "tuplesub", "listiter", "tupiter", "map", "set",
             "frozenset", "dict", "keys", "values", "items", "str", "range"]
EXT_ITEMS = ["[]", "[1]", "[1, 2, 3]"]
NON_ITERABLES = ["5", "None", "2.5", "True", "Obj()"]

# loop targets: (shape id, target source, value expression); the names each binds
SHAPES = [
    ("ab", "a, b", "(a, b)", 2, None),
    ("lab", "[a, b]", "(a, b)", 2, None),
    ("a1", "a,", "(a,)", 1, None),
    ("abc", "a, b, c", "(a, b, c)", 3, None),
    ("a_bc", "a, (b, c)", "(a, b, c)", 2, None),
    ("ab_c", "(a, b), c", "(a, b, c)", 2, None),
    ("a_sb", "a, *b", "(a, b)", 2, 1),
    ("sa_b", "*a, b", "(a, b)", 2, 0),
    ("a_sb_c", "a, *b, c", "(a, b, c)", 3, 1),
    ("a_bsc", "a, [b, *c]", "(a, b, c)", 2, None),
    ("ab_sc", "(a, b), *c", "(a, b, c)", 2, 1),
]
NAMES = ("a", "b", "c")

LOOP_FORMS = {
    # name -> function source template over T (target) and V (value)
    "for_fresh": "def @F@(items):\n    out = []\n    for @T@ in items:\n        out.append(@V@)\n    return out\n",
    "for_bound": ("def @F@(items):\n    a = b = c = 'unset'\n    try:\n        for @T@ in items:\n            pass\n"
                  "    except ValueError as e:\n        return (caught(e), (a, b, c))\n    return ('ok', (a, b, c))\n"),
    "for_reassigned": ("def @F@(items):\n    out = []\n    for @T@ in items:\n        out.append(@V@)\n"
                       "        a = 'rebound'\n    return out\n"),
    "for_else": ("def @F@(items):\n    out = []\n    for @T@ in items:\n        out.append(@V@)\n    else:\n"
                 "        out.append('else')\n    return out\n"),
    "listcomp": "def @F@(items):\n    return [@V@ for @T@ in items]\n",
    "listcomp_if": "def @F@(items):\n    return [@V@ for @T@ in items if True]\n",
    # (the element is a repr: CPython hashes each element as it is produced, the build after the loop)
    "setcomp": "def @F@(items):\n    return sorted({repr(@V@) for @T@ in items})\n",
    "dictcomp": "def @F@(items):\n    return list({repr(@V@): @V@ for @T@ in items}.items())\n",
    "genexp": "def @F@(items):\n    return list(@V@ for @T@ in items)\n",
    "nested_comp": "def @F@(items):\n    return [@V@ for _ in [0] for @T@ in items]\n",
}


def items_for(arity, star):
    """The item axis of _PyEval_UnpackIterableStackRef: exact list / tuple / dict around the arity (CPython says
    `got N` for these), a str, a generator and an endless iterator (no `got`), a set, overriding / user iterables,
    and non-iterables (`cannot unpack non-iterable`)."""
    out = []
    lens = sorted({max(arity - 2, 0), max(arity - 1, 0), arity, arity + 1, arity + 3})
    for n in lens:
        seq = ", ".join(str(i + 1) for i in range(n))
        out.append((f"tuple{n}", f"[({seq}{',' if n == 1 else ''})]"))
        out.append((f"list{n}", f"[[{seq}]]"))
        out.append((f"dict{n}", "[{" + ", ".join(f"{i + 1}: 0" for i in range(n)) + "}]"))
        out.append((f"str{n}", "['" + "xyzwv"[:n] + "']"))
        out.append((f"gen{n}", f"[gen_of([{seq}])]"))
        out.append((f"set{n}", "[{" + seq + "}]" if n else "[set()]"))
        out.append((f"user{n}", f"[UserIter([{seq}])]"))
        out.append((f"tupsub{n}", f"[TupSub([{seq}])]"))
        out.append((f"listsub{n}", f"[ListSubP([{seq}])]"))
        out.append((f"range{n}", f"[range({n})]"))
        out.append((f"keys{n}", "[{" + ", ".join(f"{i + 1}: 0" for i in range(n)) + "}.keys()]"))
        out.append((f"dictsub{n}", "[DictSub({" + ", ".join(f"{i + 1}: 0" for i in range(n)) + "})]"))
        out.append((f"iterobj{n}", f"[iter([{seq}])]"))
        out.append((f"strdict{n}", "[{" + ", ".join(f"'k{i}': 0" for i in range(n)) + "}]"))
    out.append(("tupiter", "[TupIter([1, 2, 3])]"))
    if star is None:
        out.append(("endless", "[count_from(1)]"))
    out.append(("raising_gen", "[gen_of([1, 2, 3], 1)]"))
    for i, v in enumerate(NON_ITERABLES):
        out.append((f"noniter{i}", f"[{v}]"))
    out.append(("two_items_second_bad", "[" + ("(1, 2, 3), " if arity != 3 else "(1, 2), ") + "(9,)]"))
    out.append(("empty", "[]"))
    return out


def ext_rows():
    out = []
    for path in ("ext_local", "iadd_local"):
        for kind in EXT_KINDS:
            for items in EXT_ITEMS:
                out.append((f"ext.{path}.{kind}.{len(eval(items))}", f"{path}(src_of('{kind}', {items}))"))
        for k in (0, 1, 3):
            out.append((f"ext.{path}.raising.{k}", f"{path}(gen_of([1, 2, 3], {k}))"))
        for i, v in enumerate(NON_ITERABLES):
            out.append((f"ext.{path}.noniter{i}", f"{path}({v})"))
    for path in ("ext_param", "iadd_param"):
        for recv in ("[0]", "ListSubP([0])"):
            r = "sub" if "Sub" in recv else "list"
            for kind in EXT_KINDS:
                out.append((f"ext.{path}.{r}.{kind}", f"{path}({recv}, src_of('{kind}', [1, 2]))"))
            for k in (0, 1, 3):
                out.append((f"ext.{path}.{r}.raising.{k}", f"{path}({recv}, gen_of([1, 2, 3], {k}))"))
            for i, v in enumerate(NON_ITERABLES):
                out.append((f"ext.{path}.{r}.noniter{i}", f"{path}({recv}, {v})"))
    for rid, e in (("hook", "iadd_hook(False)"), ("hook_ni", "iadd_hook(True)"), ("int", "iadd_any(1, 2)"),
                   ("str", "iadd_any('a', 'b')"), ("tuple", "iadd_any((1,), (2,))"),
                   ("tuple_list", "iadd_any((1,), [2])"), ("bytearray", "list(iadd_any(bytearray(b'a'), b'bc'))"),
                   ("bytearray_ba", "list(iadd_any(bytearray(b'a'), bytearray(b'bc')))"),
                   ("bytes", "list(iadd_any(b'a', b'b'))"),
                   ("set_update_sub", "set_update_sub()")):
        out.append((f"ext.iadd_other.{rid}", e))
    for f in ("ext_self_local()", "iadd_self_local()", "ext_self_param([1, 2])", "iadd_self_param([1, 2])",
              "ext_self_param(ListSubP([1, 2]))"):
        out.append((f"ext.self.{f.split('(')[0]}.{'sub' if 'Sub' in f else 'list'}", f))
    # the bulk-append bound of the exact list / tuple branch (`list_extend_fast` reads by index whatever the
    # length; the runtime appends in bulk up to 8192 items, one by one past it): each side of the bound, a list,
    # a tuple and the receiver itself, observed by length and by the items at both ends and the bound
    for n in (8191, 8192, 8193, 20000):
        for kind in ("list", "tuple"):
            out.append((f"ext.bulk.ext.{kind}.{n}",
                        f"(lambda r: (r[0], len(r[1]), r[1][:2], r[1][-2:], r[1][8191:8194]))(ext_param([0], src_of('{kind}', range({n}))))"))
            out.append((f"ext.bulk.iadd.{kind}.{n}",
                        f"(lambda r: (r[0], len(r[1]), r[1][:2], r[1][-2:], r[1][8191:8194]))(iadd_param([0], src_of('{kind}', range({n}))))"))
        out.append((f"ext.bulk.self.{n}", f"(lambda r: (len(r), r[:2], r[-2:], r[{n} - 1:{n} + 2]))(ext_self_param(list(range({n}))))"))
    for n in (0, 1, 3):
        for f in ("ext_reads_local({n})", "iadd_reads_local({n})", "ext_reads_param([1, 2], {n})"):
            out.append((f"ext.reads.{f.split('(')[0]}.{n}", f.format(n=n)))
    return out


def ext_cell_rows():
    out = []
    for name in CELLS:
        out.append((f"extcell.gen.{name}", f"(lambda v: (lambda r: (r, r[-1] is v))(ext_cell_local(gen_of([v]))))({name})"))
        out.append((f"extcell.tuple.{name}", f"(lambda v: (lambda r: (r, r[-1] is v))(iadd_param([], (v,))[1]))({name})"))
        out.append((f"extcell.display.{name}", f"ext_display_local({name})"))
        out.append((f"extcell.upd.{name}", f"(lambda v: (lambda r: (r, r[1][0] is v))(upd({{}}, gen_of([(0, v)]))))({name})"))
    return out


def upd_rows():
    out = []
    srcs = {
        "pairs_list": "[(1, 2), (3, 4)]",
        "pairs_lists": "[[1, 2], [3, 4]]",
        "pairs_gen": "gen_of([(1, 2), (3, 4)])",
        "pairs_raise0": "gen_of([(1, 2), (3, 4)], 0)",
        "pairs_raise1": "gen_of([(1, 2), (3, 4)], 1)",
        "pairs_raise_end": "gen_of([(1, 2), (3, 4)], 2)",
        "short_elt": "[(1, 2), (3,)]",
        "long_elt": "[(1, 2, 3)]",
        "short_second_gen": "gen_of([(1, 2), (3,), (5, 6)])",
        "str_elts": "['ab', 'cd']",
        "str_bad": "['ab', 'c']",
        "int_elt": "[(1, 2), 5]",
        "none_elt": "[None]",
        "dict_elt": "[{1: 0, 2: 0}]",
        "set_elt": "[{7}]",
        "user_elt": "[UserIter([5, 6])]",
        "listiter_elt": "[ListIter([1, 2, 3])]",
        "tupiter_elt": "[TupIter([1, 2, 3])]",
        "gen_elt": "[gen_of([5, 6])]",
        "gen_elt_bad": "[gen_of([5, 6, 7])]",
        "set_of_pairs": "{(1, 2)}",
        "iter_pairs": "iter([(1, 2), (3, 4)])",
        "user_pairs": "UserIter([(1, 2)])",
        "map_pairs": "map(lambda v: (v, v), [1, 2])",
        "zip_pairs": "zip([1, 2], 'ab')",
        "enumerate": "enumerate('ab')",
        "empty": "[]",
        "dict_src": "{1: 2}",
        "str_key_dict": "{'a': 1, 'b': 2}",
        "mapping": "Mapping()",
        "noniter": "5",
        "elt_iter_typeerror": "[IterTypeErr()]",
        "elt_iter_valueerror": "[IterValueErr()]",
        "elt_iter_noniter": "[IterNonIter()]",
        # `PyObject_GetIter`'s arms past the type slot: the sequence protocol, a plain-object dict (its keys), an
        # object with neither, a boxed integral float
        "getitem_elt": "[GetItemOnly([5, 6])]",
        "getitem_elt_bad": "[GetItemOnly([5, 6, 7])]",
        "strdict_elt": "[{'a': 0, 'b': 0}]",
        "obj_elt": "[Obj()]",
        "float_elt": "[1.0]",
    }
    for name, src in srcs.items():
        out.append((f"upd.update.{name}", f"upd({{0: 0}}, {src})"))
        out.append((f"upd.update_kw.{name}", f"upd_kw({{0: 0}}, {src})"))
        out.append((f"upd.ctor.{name}", f"dict_ctor({src})"))
        out.append((f"upd.ctor_kw.{name}", f"dict_ctor_kw({src})"))
    # a str-keyed dict literal is the plain-object representation, which refuses a non-str key loudly (a documented
    # value-domain contract): its rows store str keys
    str_srcs = {
        "pairs_list": "[('a', 2), ('b', 4)]",
        "pairs_gen": "gen_of([('a', 2), ('b', 4)])",
        "pairs_raise1": "gen_of([('a', 2), ('b', 4)], 1)",
        "short_elt": "[('a', 2), ('b',)]",
        "str_elts": "['ab', 'cd']",
        "str_bad": "['ab', 'c']",
        "int_elt": "[('a', 2), 5]",
        "user_elt": "[UserIter(['k', 'v'])]",
        "elt_iter_typeerror": "[IterTypeErr()]",
        "elt_iter_valueerror": "[IterValueErr()]",
        "str_key_dict": "{'a': 1, 'b': 2}",
        "mapping": "Mapping()",
        "empty": "[]",
        "noniter": "5",
    }
    for name, src in str_srcs.items():
        out.append((f"upd.update_strd.{name}", f"upd({{'s': 0}}, {src})"))
        out.append((f"upd.update_empty.{name}", f"upd({{}}, {src})"))
        out.append((f"upd.ctor_str.{name}", f"dict_ctor({src})"))
    # (`dict(**{1: 2})` is the call site's keyword check, outside this mechanism)
    for name, m in (("str_keys", "{'a': 1}"), ("empty", "{}")):
        out.append((f"upd.ctor_star.{name}", f"dict_ctor_star({m})"))
    return out


def loop_rows():
    """{group: (setup addition, [(id, expr)])}: one program per (form, shape)."""
    groups = {}
    for form, tmpl in LOOP_FORMS.items():
        for sid, tgt, val, arity, star in SHAPES:
            fname = f"L_{form}_{sid}"
            src = tmpl.replace("@F@", fname).replace("@T@", tgt).replace("@V@", val)
            rows = []
            for iid, items in items_for(arity, star):
                rows.append((f"loop.{form}.{sid}.{iid}", f"{fname}({items})"))
            groups[f"loop.{form}.{sid}"] = (src, rows)
    # the bound values: every catalogue cell through each form's flat and starred target, identity included
    for form in ("for_fresh", "listcomp", "genexp", "for_bound"):
        rows = []
        src = ""
        for sid, tgt, val in (("ab", "a, b", "(a is v, b is v, a, b)"), ("a_sb", "a, *b", "(a is v, b[0] is v, a, b)")):
            fname = f"LC_{form}_{sid}"
            if form == "for_fresh":
                src += f"def {fname}(v):\n    out = []\n    for {tgt} in [(v, v)]:\n        out.append({val})\n    return out\n"
            elif form == "listcomp":
                src += f"def {fname}(v):\n    return [{val} for {tgt} in [(v, v)]]\n"
            elif form == "genexp":
                src += f"def {fname}(v):\n    return list({val} for {tgt} in [[v, v]])\n"
            else:
                src += (f"def {fname}(v):\n    a = b = 'unset'\n    for {tgt} in [(v, v)]:\n        pass\n"
                        f"    return {val}\n")
            for name in CELLS:
                rows.append((f"loopcell.{form}.{sid}.{name}", f"{fname}({name})"))
        groups[f"loopcell.{form}"] = (src, rows)
    # module-level loops (the hoisted module bindings), run at setup and read by the cases
    mod = (
        "M1 = []\nfor ma, mb in [(1, 2), (3, 4)]:\n    M1.append((ma, mb))\n"
        "try:\n    for ma, mb in [(5, 6), (7, 8, 9)]:\n        pass\n    M2 = 'no error'\nexcept ValueError as e:\n"
        "    M2 = (caught(e), ma, mb)\n"
        "try:\n    for mc, (md, me) in [(1, (2, 3)), (4, (5,))]:\n        pass\n    M3 = 'no error'\nexcept ValueError as e:\n"
        "    M3 = (caught(e), mc, md, me)\n"
        "for *mf, mg in ['abc']:\n    pass\nM4 = (mf, mg)\n"
        "M5 = [x + y for x, y in [(1, 2), (3, 4)]]\n"
        "try:\n    M6 = [x for x, y in [(1, 2), (3,)]]\nexcept ValueError as e:\n    M6 = caught(e)\n"
    )
    groups["loop.module"] = (mod, [(f"loop.module.M{i}", f"M{i}") for i in range(1, 7)])
    return groups


SET_HOWS = ["add_new", "add_existing", "discard_cur", "discard_absent", "pop", "clear", "update_new",
            "update_existing", "ior", "isub", "iand", "last_add", "last_discard", "none"]
SET_SITES = ["set_for_param", "set_listcomp", "set_listcomp_if", "set_setcomp", "set_dictcomp", "set_genexp",
             "set_nested_comp", "set_map"]


def set_rows():
    out = []
    for how in SET_HOWS:
        out.append((f"set.lit2.{how}", f"set_for_lit2('{how}')"))
        for site in SET_SITES:
            for s in ("{1}", "{1, 2}", "SetSubP({1, 2})", "set()"):
                tag = {"{1}": "one", "{1, 2}": "two", "SetSubP({1, 2})": "sub", "set()": "empty"}[s]
                out.append((f"set.{site}.{tag}.{how}", f"{site}({s}, '{how}')"))
        for s, tag in (("{1, 2}", "two"), ("{1}", "one"), ("SetSubP({1, 2})", "sub")):
            out.append((f"set.iter_next.{tag}.{how}", f"set_iter_next({s}, '{how}')"))
    for how in ("add_new", "discard_cur", "pop", "clear", "none"):
        out.append((f"set.length_hint.{how}", f"set_length_hint({{1, 2}}, '{how}')"))
    for how in ("add", "del", "none"):
        out.append((f"set.dict_iter_next.{how}", f"dict_iter_next('{how}')"))
    for how in ("update", "difference_update", "intersection_update", "symmetric_difference_update", "ior", "isub",
                "iand", "ixor"):
        out.append((f"set.self_op.{how}", f"set_self_op('{how}')"))
    out.append(("set.same_size_break", "set_same_size_break({1, 2})"))
    out.append(("set.same_size_break_one", "set_same_size_break({1})"))
    out.append(("set.frozenset_for", "[x for x in frozenset({1})]"))
    for name in HASHABLE:
        for how in ("add_new", "discard_cur", "none"):
            out.append((f"setcell.lit.{how}.{name}", f"set_for_lit('{how}', {name})"))
    return out


# stores: (element kind -> (target spelling, observable))
STORE_ELTS = {
    "name": "n",
    "dint": "d[1]",
    "dstr": "d['k']",
    "lidx": "zs[0]",
    "lneg": "zs[-1]",
    "slice": "zs[1:3]",
    "attr": "o.a",
    "prop": "pr.p",
    "rec": "rc[5]",
    "recslice": "rc[1:]",
    "dnested": "d[2]",
}
STAR_ELTS = {
    "name": "*n",
    "dint": "*d[3]",
    "slice": "*zs[1:]",
    "attr": "*o.b",
    "rec": "*rc[7]",
    "recslice": "*rc[::2]",
    "prop": "*pr.p",
}
# the stored values are strings: a slice element stores an ITERABLE (a non-iterable value reaching a list slice is
# `list_ass_slice`'s own message, not this mechanism's)
RHS = {
    "tuple3": "('a', 'bc', 'def')",
    "tuple5": "('a', 'bc', 'def', 'g', 'hi')",
    "list4": "['a', 'bc', 'def', 'g']",
    "short1": "('a',)",
    "empty": "()",
    "str3": "'xyz'",
    "gen4": "gen_of(['a', 'bc', 'def', 'g'])",
    "raising": "gen_of(['a', 'bc', 'def'], 2)",
    "dict3": "{'a': 0, 'bc': 0, 'def': 0}",
    "noniter": "5",
}


def store_fn(fname, pattern):
    return (f"def {fname}(rhs):\n    n = 'unset'\n    d = {{}}\n    zs = [0, 0, 0, 0, 0]\n    o = Obj()\n"
            f"    pr = Prop()\n    rc = Rec()\n    try:\n        {pattern} = rhs\n    except Exception as e:\n"
            f"        return (caught(e), n, d, zs, getattr(o, 'a', None), getattr(o, 'b', None), pr.log, rc.log)\n"
            f"    return ('ok', n, d, zs, getattr(o, 'a', None), getattr(o, 'b', None), pr.log, rc.log)\n")


def store_rows():
    groups = {}
    # the star position x the star's target x one non-name element beside it
    for skind, star in STAR_ELTS.items():
        src = ""
        rows = []
        for ekind, elt in STORE_ELTS.items():
            if ekind == "name" and skind == "name":
                continue
            for pos, pattern in (("last", f"{elt}, {star}"), ("first", f"{star}, {elt}"),
                                 ("middle", f"{elt}, {star}, d[9]")):
                fname = f"S_{skind}_{ekind}_{pos}"
                src += store_fn(fname, pattern)
                for rid, rhs in RHS.items():
                    rows.append((f"store.{skind}.{ekind}.{pos}.{rid}", f"{fname}({rhs})"))
        groups[f"store.{skind}"] = (src, rows)
    # the stored values: every catalogue cell through `d[1], *rest` and `zs[0], *zs[1:]`, identity included
    src = ("def SC_d(v):\n    d = {}\n    d[1], *rest = (v, v)\n    return (d, d[1] is v, rest[0] is v)\n"
           "def SC_z(v):\n    zs = [0, 0]\n    zs[0], *zs[1:] = (v, v)\n    return (zs, zs[0] is v, zs[1] is v)\n"
           "def SC_a(v):\n    o = Obj()\n    o.a, *o.b = [v, v]\n    return (o.a is v, o.b[0] is v, o.a, o.b)\n")
    rows = []
    for name in CELLS:
        for f in ("SC_d", "SC_z", "SC_a"):
            rows.append((f"storecell.{f}.{name}", f"{f}({name})"))
    groups["storecell"] = (src, rows)
    return groups


# The provable-list lowering of `xs.extend(a)` (`emit_inline_spec` ExtendList) is licensed only in a module that
# defines no list subclass (the catalogue's setup defines one), so its rows run in a program of their own.
INLINE_SETUP = r'''
class Boom(Exception):
    pass


def gen_of(items, fail_after=-1):
    i = 0
    for v in items:
        if i == fail_after:
            raise Boom("boom at " + str(i))
        yield v
        i += 1


def inl_ext(src):
    xa = [0]
    try:
        xa.extend(src)
    except Exception as e:
        return ("raised", type(e).__name__, str(e), xa)
    return ("ok", xa)


def inl_ext_reads(n):
    xb = [1, 2]
    xb.extend(len(xb) for _ in range(n))
    return xb


def inl_ext_self():
    xc = [1, 2]
    xc.extend(xc)
    return xc


def inl_ext_display(v):
    xd = [0]
    xd.extend([v, v + 1])
    xd.extend((v,))
    xd.extend([])
    return xd


def inl_iadd(src):
    xe = [0]
    ye = xe
    try:
        xe += src
    except Exception as e:
        return ("raised", type(e).__name__, str(e), xe, ye is xe)
    return ("ok", xe, ye is xe)
'''


def inline_rows():
    out = []
    for name, src in (("list", "[1, 2]"), ("tuple", "(1, 2)"), ("str", "'ab'"), ("dict", "{1: 0, 2: 0}"),
                      ("set", "{1}"), ("range", "range(3)"), ("gen", "gen_of([1, 2])"), ("raise0", "gen_of([1, 2], 0)"),
                      ("raise1", "gen_of([1, 2], 1)"), ("iter", "iter([1, 2])"), ("noniter", "5"), ("none", "None")):
        out.append((f"inl.ext.{name}", f"inl_ext({src})"))
        out.append((f"inl.iadd.{name}", f"inl_iadd({src})"))
    for n in (0, 1, 3):
        out.append((f"inl.reads.{n}", f"inl_ext_reads({n})"))
    out.append(("inl.self", "inl_ext_self()"))
    out.append(("inl.display", "inl_ext_display(7)"))
    return out


# ---- the unpack result is read by index only; the set iterator is filled at creation; every item is on the
# stack before the first store ------------------------------------------------------------------------------------
# (a) Host names. `_PyEval_UnpackIterableStackRef` reads the items through the iterator protocol and builds the
# starred part with `PySequence_List`: no attribute of the source is looked up. The axis is EVERY function-valued
# name of the JS array representation's prototype (introspected from the Node that runs the build, never a hand
# list; the Python keywords among them cannot be class attributes), each set as a DATA class attribute of a list and
# of a tuple subclass, plus a list / tuple subclass whose `__getitem__` logs (CPython's unpack never calls it).
def _host_names():
    import keyword
    import subprocess
    js = ('console.log(JSON.stringify(Object.getOwnPropertyNames(Array.prototype)'
          '.filter(n => n !== "constructor" && typeof Array.prototype[n] === "function")))')
    try:
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60)
        names = json.loads(r.stdout)
    except Exception as e:  # fails closed: the axis cannot be empty
        raise diffkit.DiffkitError(f"containers_loop_targets: cannot introspect Array.prototype through node: {e}")
    names = sorted(n for n in names if n.isidentifier() and not keyword.iskeyword(n))
    if len(names) < 20 or "slice" not in names:
        raise diffkit.DiffkitError(f"containers_loop_targets: implausible Array.prototype census {names}")
    return names


HOST_NAMES = _host_names()

# the fit item of each loop shape, over a container constructor `K` (a nested position is a `K` too); the long item
# adds one top-level element (too many values for a fixed shape, a longer star otherwise)
FIT = {
    "ab": "K([1, 2])", "lab": "K([1, 2])", "a1": "K([1])", "abc": "K([1, 2, 3])",
    "a_bc": "K([1, K([2, 3])])", "ab_c": "K([K([1, 2]), 3])", "a_sb": "K([1, 2, 3])", "sa_b": "K([1, 2, 3])",
    "a_sb_c": "K([1, 2, 3, 4])", "a_bsc": "K([1, K([2, 3, 4])])", "ab_sc": "K([K([1, 2]), 3, 4])",
}
# assignment-only shapes whose elements are stores that are not names (a dict item, an attribute) beside a name,
# a star or a nested pattern
STORE_SHAPES = [
    ("d_b", "d[0], b", "K([1, 2])"),
    ("d_sb", "d[0], *b", "K([1, 2, 3])"),
    ("sb_d", "*b, d[0]", "K([1, 2, 3])"),
    ("o_b", "o.a, b", "K([1, 2])"),
    ("o_sb", "o.a, *b", "K([1, 2, 3])"),
    ("o_sb_c", "o.a, *b, c", "K([1, 2, 3, 4])"),
    ("d_bc", "d[0], (b, c)", "K([1, K([2, 3])])"),
    ("sd_b", "*d[0], b", "K([1, 2, 3])"),
]
HN_FORMS = ("for", "listcomp", "genexp", "nested_comp", "assign")


def _long(fit):
    return fit[:-2] + ", 9])"


def hostname_groups():
    groups = {}
    kinds = [(f"list.{n}", f"HL_{n}") for n in HOST_NAMES] + [(f"tuple.{n}", f"HT_{n}") for n in HOST_NAMES]
    kinds += [("list.getlog", "GetLogL"), ("tuple.getlog", "GetLogT")]
    extra = "".join(f"class HL_{n}(list):\n    {n} = 0\n\n\nclass HT_{n}(tuple):\n    {n} = 0\n\n\n" for n in HOST_NAMES)
    extra += ("GLOG = []\n\n\nclass GetLogL(list):\n    def __getitem__(self, i):\n        GLOG.append(('getitem', i))\n"
              "        return list.__getitem__(self, i)\n\n\nclass GetLogT(tuple):\n    def __getitem__(self, i):\n"
              "        GLOG.append(('getitem', i))\n        return tuple.__getitem__(self, i)\n\n\n"
              "def hn_obs(r):\n    log = GLOG[:]\n    GLOG.clear()\n    return (r, log)\n\n\n")
    shapes = [(sid, tgt, val) for sid, tgt, val, _ar, _st in SHAPES]
    for sid, tgt, val in shapes:
        extra += (f"def HN_for_{sid}(item):\n    a = b = c = 'unset'\n    out = []\n    try:\n"
                  f"        for {tgt} in [item]:\n            out.append({val})\n    except Exception as e:\n"
                  f"        return hn_obs((caught(e), out))\n    return hn_obs(('ok', out, type(b).__name__))\n"
                  f"def HN_listcomp_{sid}(item):\n    try:\n        return hn_obs(('ok', [{val} for {tgt} in [item]]))\n"
                  f"    except Exception as e:\n        return hn_obs(caught(e))\n"
                  f"def HN_genexp_{sid}(item):\n    try:\n        return hn_obs(('ok', list({val} for {tgt} in [item])))\n"
                  f"    except Exception as e:\n        return hn_obs(caught(e))\n"
                  f"def HN_nested_comp_{sid}(item):\n    try:\n"
                  f"        return hn_obs(('ok', [{val} for _ in [0] for {tgt} in [item]]))\n"
                  f"    except Exception as e:\n        return hn_obs(caught(e))\n"
                  f"def HN_assign_{sid}(item):\n    a = b = c = 'unset'\n    try:\n        {tgt} = item\n"
                  f"    except Exception as e:\n        return hn_obs((caught(e), a, b, c))\n"
                  f"    return hn_obs(('ok', a, b, c, type(b).__name__))\n")
    for sid, tgt, _fit in STORE_SHAPES:
        extra += (f"def HN_assign_{sid}(item):\n    b = c = 'unset'\n    d = {{}}\n    o = Obj()\n    try:\n"
                  f"        {tgt} = item\n    except Exception as e:\n"
                  f"        return hn_obs((caught(e), b, c, d, getattr(o, 'a', None)))\n"
                  f"    return hn_obs(('ok', b, c, d, getattr(o, 'a', None), type(b).__name__))\n")
    for kid, K in kinds:
        rows = []
        for form in HN_FORMS:
            for sid, _tgt, _val in shapes:
                fit = FIT[sid].replace("K(", f"{K}(")
                rows.append((f"hn.{form}.{sid}.fit.{kid}", f"HN_{form}_{sid}({fit})"))
                rows.append((f"hn.{form}.{sid}.long.{kid}", f"HN_{form}_{sid}({_long(fit)})"))
        for sid, _tgt, fit in STORE_SHAPES:
            fit = fit.replace("K(", f"{K}(")
            rows.append((f"hn.assign.{sid}.fit.{kid}", f"HN_assign_{sid}({fit})"))
            rows.append((f"hn.assign.{sid}.long.{kid}", f"HN_assign_{sid}({_long(fit)})"))
        groups[f"hn.{kid}"] = (extra, rows)
    return groups


# (b) `setobject.c:set_iter` fills the iterator when it is CREATED (the size, the position); `setiter_iternext`
# compares, then is sticky, and an exhausted iterator returns NULL with no further check. Axes: every site that
# acquires a set's iterator before advancing it x the mutation x WHEN it happens (after acquisition and before the
# first advancement, between advancements, after exhaustion) x the set kind.
SETPRE_SITES = {
    "genexp": "(x for x in s)",
    "genexp_cond": "(x for x in s if True)",
    "map": "map(lambda v: v, s)",
    "filter": "filter(None, s)",
    "zip": "zip(s)",
    "enumerate": "enumerate(s)",
    "iter": "iter(s)",
    "iter_iter": "iter(iter(s))",
}
SETPRE_HOWS = ["add_new", "add_existing", "discard_cur", "discard_absent", "pop", "clear", "update_new", "ior",
               "isub", "restore", "none"]
SETPRE_WHEN = ("pre", "mid", "post")
SETPRE_KINDS = {"lit": "{1, 2}", "one": "{3}", "sub": "SetSubP({1, 2})", "empty": "set()"}


def setpre_groups():
    extra = "def setpre_mut(s, how):\n    x = min(s) if s else 0\n    if how == 'pop' and not s:\n        return\n"
    extra += ("    if how == 'restore':\n        s.add(('r',))\n        s.discard(('r',))\n    else:\n"
              "        mutate(s, how, x, 1, len(s))\n\n\n")
    for site, expr in SETPRE_SITES.items():
        extra += (f"def SP_{site}(s, how, when):\n    out = []\n    it = {expr}\n    if when == 'pre':\n"
                  f"        setpre_mut(s, how)\n    for k in range(5):\n        if when == 'mid' and k == 1:\n"
                  f"            setpre_mut(s, how)\n        try:\n            out.append(('v', next(it)))\n"
                  f"        except RuntimeError as e:\n            out.append(caught(e))\n"
                  f"        except StopIteration:\n            out.append('stop')\n"
                  f"        if when == 'post' and out[-1] == 'stop' and out.count('stop') == 1:\n"
                  f"            setpre_mut(s, how)\n"
                  f"    return (out, len(s))\n\n\n")
    rows = []
    for site in SETPRE_SITES:
        for how in SETPRE_HOWS:
            for when in SETPRE_WHEN:
                for kt, s in SETPRE_KINDS.items():
                    rows.append((f"setpre.{site}.{how}.{when}.{kt}", f"SP_{site}({s}, '{how}', '{when}')"))
    return {"setpre": (extra, rows)}


# (c) `codegen.c:assignment_helper`: `UNPACK_SEQUENCE` / `UNPACK_EX` put EVERY item on the stack, then each element
# is stored in order. Axes: the pattern (the store that runs user code first, last, beside a star in each position,
# in a nested pattern) x that store's kind (a property setter, a `__setitem__`) x what the store does to the SOURCE
# (overwrite an item, append, clear, pop, insert at the front) x the source kind (a list, a list subclass, a list
# subclass whose `__getitem__` logs). The observables: the other targets, the store log, the source afterwards.
ALIAS_PATTERNS = {
    "m_b": ("M, b", "[1, 2]"),
    "b_m": ("b, M", "[1, 2]"),
    "m_b_c": ("M, b, c", "[1, 2, 3]"),
    "m_sb": ("M, *b", "[1, 2, 3]"),
    "sb_m": ("*b, M", "[1, 2, 3]"),
    "m_sb_c": ("M, *b, c", "[1, 2, 3, 4]"),
    "b_sc_m": ("b, *c, M", "[1, 2, 3, 4]"),
    "m_bc": ("M, (b, c)", "[1, [2, 3]]"),
    "bm_c": ("(b, M), c", "[[1, 2], 3]"),
    "sm_b": ("*M, b", "[1, 2, 3]"),
}
ALIAS_STORES = {"prop": "pa.x", "item": "ri[0]"}
ALIAS_HOWS = ("overwrite", "append", "clear", "pop", "insert", "none")
ALIAS_SRCS = {"list": "list", "listsub": "ListSubP", "getlog": "GetLogA"}


def alias_groups():
    extra = (
        "ALIAS = {'src': None, 'how': 'none', 'log': []}\n\n\n"
        "def alias_mut(v):\n    ALIAS['log'].append(('store', v))\n    s = ALIAS['src']\n    how = ALIAS['how']\n"
        "    if how == 'overwrite':\n        s[1] = 99\n    elif how == 'append':\n        s.append(77)\n"
        "    elif how == 'clear':\n        s.clear()\n    elif how == 'pop':\n        s.pop()\n"
        "    elif how == 'insert':\n        s.insert(0, 'z')\n\n\n"
        "class MutProp:\n    @property\n    def x(self):\n        return None\n\n    @x.setter\n    def x(self, v):\n"
        "        alias_mut(v)\n\n\n"
        "class MutItem:\n    def __setitem__(self, k, v):\n        alias_mut((k, v))\n\n\n"
        "class GetLogA(list):\n    def __getitem__(self, i):\n        ALIAS['log'].append(('getitem', i))\n"
        "        return list.__getitem__(self, i)\n\n\n"
    )
    rows = []
    for pid, (pat, items) in ALIAS_PATTERNS.items():
        for mk, m in ALIAS_STORES.items():
            fname = f"AL_{pid}_{mk}"
            extra += (f"def {fname}(src, how):\n    ALIAS['src'] = src\n    ALIAS['how'] = how\n    ALIAS['log'] = []\n"
                      f"    pa = MutProp()\n    ri = MutItem()\n    b = c = 'unset'\n    try:\n"
                      f"        {pat.replace('M', m)} = src\n    except Exception as e:\n"
                      f"        return (caught(e), b, c, ALIAS['log'], list.__repr__(src))\n"
                      f"    return ('ok', b, c, ALIAS['log'], list.__repr__(src))\n\n\n")
            for how in ALIAS_HOWS:
                for sk, ctor in ALIAS_SRCS.items():
                    rows.append((f"alias.{pid}.{mk}.{how}.{sk}", f"{fname}({ctor}({items}), '{how}')"))
    return {"alias": (extra, rows)}


# (b') the ELEMENT each site produces: `setiter_iternext` returns the stored key object itself. The runtime keeps a
# canonical slot for a bool, a tuple, a float and the other builtin hashables, and restores the element from it ONLY
# while no class of the program defines `__hash__` (with one, every key is stored as itself), so this axis runs in a
# program of its own whose setup defines no class: every catalogue cell that evaluates to a builtin hashable with
# the math decoder alone (value, type and identity observed).
def _builtin_hashables():
    ns = {}
    exec(_MATH_F, ns)
    out = []
    for name, expr in CELLS.items():
        try:
            v = eval(expr, dict(ns))
            hash(v)
        except Exception:
            continue
        if type(v).__module__ == "builtins":
            if type(v) is str and any(0xD800 <= ord(ch) <= 0xDFFF for ch in v):
                # (a lone-surrogate escape in a str literal is a separate, pre-existing lexer defect: the value
                # is built with chr() so this axis observes the set iterator, not the lexer)
                expr = "(" + " + ".join(f"chr({ord(ch)})" for ch in v) + ")" if v else "''"
            out.append((name, expr))
    if len(out) < 10:
        raise diffkit.DiffkitError(f"containers_loop_targets: implausible builtin-hashable census {out}")
    return out


SETELEM_SETUP = _MATH_F + "\n\n" + "".join(
    f"def SE_{site}(v):\n    s = {{v}}\n    x = next({expr}, ('end',))\n"
    f"    if '{site}' in ('zip', 'enumerate'):\n        x = x[-1]\n"
    f"    return (x is v, type(x).__name__, x)\n\n\n" for site, expr in SETPRE_SITES.items()) + (
    "def SE_for(v):\n    out = []\n    for x in {v}:\n        out.append((x is v, type(x).__name__, x))\n"
    "    return out\n\n\ndef SE_comp(v):\n    return [(x is v, type(x).__name__, x) for x in {v}]\n\n\n"
    "def SE_two(v):\n    s = {v, 'other'}\n    return sorted([(x is v, type(x).__name__, repr(x)) for x in s])\n")


def setelem_rows():
    rows = []
    for name, expr in _builtin_hashables():
        for site in list(SETPRE_SITES) + ["for", "comp", "two"]:
            rows.append((f"setelem.{site}.{name}", f"SE_{site}({expr})"))
    return rows


# (d) Host-property reads. CPython decides every behaviour of this generator from the TYPE (`Py_TYPE(v)`,
# `PyList_CheckExact` / `PyTuple_CheckExact` / `PyDict_CheckExact`, `tp_iter`, `PySequence_Fast`), never from an
# attribute of the value, so no user attribute runs and none changes the answer. The axis is EVERY property name the
# runtime helpers of these mechanisms read with member syntax, plus the names they look up by a string key
# (`__pySubOv(x, "__iter__")`, a `constructor` descriptor), read from the runtime source at generation time (never a
# hand list), `constructor` required, and every string-keyed brand the runtime installs on a prototype. Each name is occupied by a counting getter that raises and by a data value, both
# from the class body (a name Python would mangle is skipped there) and by `setattr` after creation, on a subclass of
# set / frozenset / list / tuple / dict / str and of a user iterable. The observables: what each operation of the
# mechanisms returns or raises, the getter calls made while building its inputs, and the getter calls the operation
# itself made (CPython: 0, except where CPython itself looks the name up: `__iter__` through `tp_iter`, `keys` of a
# non-dict `update` argument).
_RUNTIME = HERE.parents[2] / "runtime" / "src"
HG_HELPERS = (
    ("runtime.js", "export function __pyUnpack(v, n, star = -1) {"),
    ("runtime.js", "function __pyUnpackSaysGot(v) {"),
    ("runtime.js", "list: function pyExtend__list(xs, other) {"),
    ("runtime.js", "dict: function pyUpdate__dict(obj, o, kw) {"),
    ("runtime.js", "function __pyUpdatePairShape(p, i) {"),
    ("runtime.js", "function __pyPairElemIter(p) {"),
    ("runtime.js", "function __pySeqProtoIter(o) {"),
    ("runtime.js", "function __pySetUpdOperand(o) {"),
    ("runtime.js", "Object.defineProperty(PySet.prototype, Symbol.iterator, {"),
    ("runtime.js", "class __PyHashIter extends __PyIterBase {"),
    ("runtime.js", "export function pyDict(src, kwargs) {"),
    ("operators.js", "export function pyIAdd(a, b, fctx) {"),
)


def _js_block(text, head):
    at = text.find(head)
    if at < 0 or text.find(head, at + 1) >= 0:
        raise diffkit.DiffkitError(f"containers_loop_targets: helper {head!r} not found exactly once in the runtime")
    depth = 0
    for j in range(text.index("{", at + len(head) - 1), len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[at:j + 1]
    raise diffkit.DiffkitError(f"containers_loop_targets: helper {head!r} is unbalanced")


def _hg_names():
    import keyword
    import re
    names = set()
    tested = set()
    for fname, head in HG_HELPERS:
        block = _js_block((_RUNTIME / fname).read_text(encoding="utf-8"), head)
        block = re.sub(r"/\*.*?\*/", "", re.sub(r"//[^\n]*", "", block), flags=re.S)
        names.update(re.findall(r"(?<!\.)\.(?!\.)\s*([A-Za-z_$][\w$]*)", block))
        # names read by a string key: `__pySubOv(x, "n")`, `__pyTypeMeth(x, "n")`, `getOwnPropertyDescriptor(x, "n")`
        names.update(re.findall(r"(?:__pySubOv|__pyTypeMeth|__pyTypeSlot|getOwnPropertyDescriptor)\("
                                r"(?:[^,()]|\([^()]*\))+,\s*\"([A-Za-z_$][\w$]*)\"", block))
    # + every string-keyed BRAND the runtime installs (`Object.defineProperty(<x>, "__py..."`, `P.prototype.__py... =`)
    # or tests (`x.__py...__ === true`): a protocol helper that tests a brand by name reads it from the value
    for fname in ("runtime.js", "operators.js"):
        text = (_RUNTIME / fname).read_text(encoding="utf-8")
        names.update(re.findall(r"defineProperty\([^,()]+,\s*\"(__py\w+)\"", text))
        names.update(re.findall(r"\.prototype\.(__py\w+)\s*=[^=]", text))
        names.update(re.findall(r"\.(__py\w+__)\s*===?\s*true\b", text))
        tested.update(re.findall(r"\.(__py\w+__)\s*===?\s*true\b", text))
    names = sorted(n for n in names if n.isidentifier() and not keyword.iskeyword(n))
    for need in ("constructor", "length", "size", "__pysub__", "__iter__", "__pyiter__", "__pyfloat__"):
        if need not in names:
            raise diffkit.DiffkitError(f"containers_loop_targets: implausible helper-name census (no {need!r}): {names}")
    if not {"__pyiter__", "__pyfloat__"} <= tested:
        raise diffkit.DiffkitError(f"containers_loop_targets: implausible brand-test census {sorted(tested)}")
    return names, sorted(n for n in tested if n in names)


# (a brand the runtime tests `=== true` is also occupied by `True`: a `__py*` class attribute is stored as its plain
# value, so `True` is the occupant such a test can see)
HG_NAMES, HG_TRUE_NAMES = _hg_names()
# (base, the class's items, the pairs it is built from as an update source, an element built as a 2-item pair)
HG_BASES = {
    "set": ("{1, 2, 3}", "[(1, 2), (3, 4)]", "[5, 6]"),
    "frozenset": ("{1, 2, 3}", "[(1, 2), (3, 4)]", "[5, 6]"),
    "list": ("[1, 2, 3]", "[(1, 2), (3, 4)]", "[5, 6]"),
    "tuple": ("(1, 2, 3)", "[(1, 2), (3, 4)]", "[5, 6]"),
    "dict": ("{1: 0, 2: 0, 3: 0}", "{1: 2, 3: 4}", "{5: 0, 6: 0}"),
    "str": ("'abc'", "'ab'", "'56'"),
    "HGIter": ("[1, 2, 3]", "[(1, 2), (3, 4)]", "[5, 6]"),
    "HGSeq": ("[1, 2, 3]", "[(1, 2), (3, 4)]", "[5, 6]"),
}
HG_OPS = ("unpack_long", "unpack_fit", "unpack_short", "unpack_star", "unpack_star_short", "for_target", "comp_target",
          "genexp_target", "extend", "iadd", "update_src", "update_elt", "dict_elt", "iterate", "genexp", "iter_next",
          "length_hint", "set_update")
HG_SETUP = r'''
HGCALLS = [0]


def hg_fail(self):
    HGCALLS[0] += 1
    raise RuntimeError("host-name getter")


class HGIter:
    def __init__(self, items):
        self.items = list(items)

    def __iter__(self):
        return iter(self.items)


class HGSeq:
    def __init__(self, items):
        self.items = list(items)

    def __getitem__(self, i):
        return self.items[i]


def hg_make(base, name, kind, how):
    try:
        if how == "setattr":
            class HGC(base):
                pass
            setattr(HGC, name, property(hg_fail) if kind == "get" else True if kind == "true" else 0)
            return HGC
        return HG_BODY[(base.__name__, name, kind)]()
    except Exception as e:
        return ("create failed", type(e).__name__, str(e))


def hg_op(C, items, pairs, pair, op):
    """(what the operation returned or raised, the getter calls made while BUILDING its inputs, the getter calls
    made by the OPERATION itself)"""
    if type(C) is tuple:
        return C
    HGCALLS[0] = 0
    try:
        v = C(items)
        src = C(pairs) if op == "update_src" else None
        elt = C(pair) if op in ("update_elt", "dict_elt") else None
    except Exception as e:
        return ("construction failed", caught(e), HGCALLS[0])
    built = HGCALLS[0]
    HGCALLS[0] = 0
    try:
        if op == "unpack_long":
            a, b = v
            r = (a, b)
        elif op == "unpack_fit":
            a, b, c = v
            r = sorted([repr(a), repr(b), repr(c)])
        elif op == "unpack_short":
            a, b, c, d = v
            r = (a, b, c, d)
        elif op == "unpack_star":
            a, *b = v
            r = (type(b).__name__, len(b))
        elif op == "unpack_star_short":
            a, b, c, d, *e = v
            r = e
        elif op == "for_target":
            r = []
            for a, b in [v]:
                r.append((a, b))
        elif op == "comp_target":
            r = [(a, b) for a, b in [v]]
        elif op == "genexp_target":
            r = list((a, b) for a, b in [v])
        elif op == "extend":
            xs = [0]
            xs.extend(v)
            r = sorted(repr(x) for x in xs)
        elif op == "iadd":
            xs = [0]
            ys = xs
            xs += v
            r = (sorted(repr(x) for x in xs), ys is xs)
        elif op == "update_src":
            d = {}
            d.update(src)
            r = sorted(d.items())
        elif op == "update_elt":
            d = {}
            d.update([elt])
            r = sorted(d.items())
        elif op == "dict_elt":
            r = sorted(dict([elt]).items())
        elif op == "iterate":
            r = sorted(repr(x) for x in v)
        elif op == "genexp":
            r = sorted(repr(x) for x in (y for y in v))
        elif op == "iter_next":
            it = iter(v)
            r = [repr(next(it))]
            r += sorted(repr(x) for x in it)
        elif op == "length_hint":
            it = iter(v)
            r = it.__length_hint__()
        elif op == "set_update":
            s = {9}
            s.update(v)
            n = len(s)
            s.difference_update(v)
            r = (n, sorted(s))
        else:
            raise ValueError(op)
        return ("ok", r, built, HGCALLS[0])
    except Exception as e:
        return (caught(e), built, HGCALLS[0])
'''


def _hg_mangled(n):
    return n.startswith("__") and not n.endswith("__")


def hg_groups():
    """One program per name: its classes (both kinds, both installs, every base) and every operation."""
    groups = {}
    for n in HG_NAMES:
        body = []
        table = []
        kinds = ("get", "data", "true") if n in HG_TRUE_NAMES else ("get", "data")
        for b in HG_BASES:
            for kind in kinds:
                if _hg_mangled(n):
                    continue
                cn = f"HGB_{b}_{kind}"
                occ = (["def hg_get(self):", "    return hg_fail(self)", f"{n} = property(hg_get)"]
                       if kind == "get" else [f"{n} = True"] if kind == "true" else [f"{n} = 0"])
                # (built when the case runs, inside hg_make's try: a class body that fails to build is observed
                # as such, like a failing `setattr`)
                cls = "".join(f"        {line}\n" for line in occ)
                body.append(f"def {cn}():\n    class HGB({b}):\n{cls}    return HGB\n\n\n")
                table.append(f"    ({b!r}, {n!r}, {kind!r}): {cn},\n")
        extra = "".join(body) + "HG_BODY = {\n" + "".join(table) + "}\n"
        rows = []
        for b, (items, pairs, pair) in HG_BASES.items():
            for kind in kinds:
                for how in ("body", "setattr"):
                    if how == "body" and _hg_mangled(n):
                        continue
                    for op in HG_OPS:
                        rows.append((f"hg.{n}.{b}.{kind}.{how}.{op}",
                                     f"hg_op(hg_make({b}, {n!r}, {kind!r}, {how!r}), {items}, {pairs}, {pair}, {op!r})"))
        groups[f"hg.{n}"] = (HG_SETUP + extra, rows)
    return groups


def all_groups():
    """{group id: (setup addition, [(case id, expr)])}"""
    groups = {}

    def chunked(prefix, rows, extra=""):
        for i in range(0, len(rows), CHUNK):
            groups[f"{prefix}.{i // CHUNK}"] = (extra, rows[i:i + CHUNK])

    groups["inl"] = (None, inline_rows())
    for i in range(0, len(se := setelem_rows()), CHUNK):
        groups[f"setelem.{i // CHUNK}"] = ("SETELEM", se[i:i + CHUNK])
    chunked("ext", ext_rows())
    chunked("extcell", ext_cell_rows())
    chunked("upd", upd_rows())
    for g, (extra, rows) in loop_rows().items():
        chunked(g, rows, extra)
    chunked("set", set_rows())
    for g, (extra, rows) in store_rows().items():
        chunked(g, rows, extra)
    for gs in (hostname_groups(), setpre_groups(), alias_groups(), hg_groups()):
        for g, (extra, rows) in gs.items():
            chunked(g, rows, extra)
    return groups


def axes_check(groups):
    """Every catalogue cell is carried by each value axis, read back from the GENERATED case ids (fails closed:
    diffkit.catalogue.require)."""
    ids = [cid for _extra, rows in groups.values() for cid, _ in rows]
    for prefix, what in (("extcell.gen.", "the extend item axis (a generator source)"),
                         ("extcell.tuple.", "the += item axis (an exact tuple source)"),
                         ("extcell.display.", "the extend item axis (a list display)"),
                         ("extcell.upd.", "the dict.update value axis"),
                         ("loopcell.for_fresh.ab.", "the for-statement bound-value axis"),
                         ("loopcell.for_bound.a_sb.", "the bare-write starred bound-value axis"),
                         ("loopcell.listcomp.ab.", "the comprehension bound-value axis"),
                         ("loopcell.genexp.a_sb.", "the generator-expression starred bound-value axis"),
                         ("storecell.SC_d.", "the starred-store dict-item value axis"),
                         ("storecell.SC_z.", "the starred-store slice value axis"),
                         ("storecell.SC_a.", "the starred-store attribute value axis")):
        carried = {cid[len(prefix):] for cid in ids if cid.startswith(prefix)}
        K.require(carried, (), f"containers_loop_targets: {what}")


def load_pins():
    """The pins: the hand-reasoned file, plus the `hg.*` pins (generated by the host-property sweep, compact and
    gzip'd, each reason stored once) expanded to the same {id: {lane: {reason, obs}}} shape."""
    import gzip
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    if HG_PINS.is_file():
        doc = json.loads(gzip.decompress(HG_PINS.read_bytes()).decode("utf-8"))
        for cid, lanes in doc["pins"].items():
            pins[cid] = {lane: {"reason": doc["reasons"][r], "obs": obs} for lane, (r, obs) in lanes.items()}
    return pins


def cases():
    groups = all_groups()
    axes_check(groups)
    pins = load_pins() if not BOOTSTRAP else {}
    for g, (extra, rows) in groups.items():
        setup = INLINE_SETUP if extra is None else SETELEM_SETUP if extra == "SETELEM" else SETUP + extra
        for cid, expr in rows:
            yield diffkit.case(cid, expr, setup=setup, lanes=LANES, group=g, label=cid, pins=pins.get(cid, {}))
