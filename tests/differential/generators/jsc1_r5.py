"""jsc1 round 5: generated rows that reach the branch-changed blocks no earlier row executed, through the shipped path,
against CPython 3.14.7.

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/jsc1_r5.py

Families (each axis taken from the code that decides the behaviour, or from CPython by introspection):

  contains    `x in c` where `c`'s type defines `__iter__` and CPython's iteration of it is the protocol (the type is
              made by `type(...)` with a namespace -- a class the runtime builds at run time -- or by a class
              statement, or gains `__iter__` after its creation), the iterator's `__next__` ending the iteration
              with `StopIteration`, a SUBCLASS of it, a subclass of the subclass, or another exception (which
              propagates); the item found before the end, at the last element, or not at all
              (`listobject.c` / `abstract.c PySequence_Contains` -> `_PySequence_IterSearch`: `PyIter_Next` treats
              any StopIteration subclass as the end)
  dictslot    every slot dunder the runtime answers on a dict VALUE (`__PY_DICT_SLOT_DUNDERS`, read from the
              runtime source), called with 0..3 arguments, through the bound read, `getattr` and a call through
              a parameter: CPython's arity check and its message, which depends on the descriptor KIND
              (`wrapper_descriptor`: typeobject.c `check_num_args` "expected N argument(s), got M"; the named
              `PyArg_UnpackTuple` of `__setitem__`; `method_descriptor` METH_O / METH_NOARGS: "takes exactly one
              argument" / "takes no arguments")

Each cell is the raw value, or `Type: message` of what it raised. Lanes `compile` (package runtime) and `run`
(inlined).

PINS: `jsc1_r5.pins.json`, the exact observation of every row known to differ from CPython, with its reason.
`JSC1_R5_BOOTSTRAP=1` runs the rows unpinned.
"""
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

PINS = HERE / "jsc1_r5.pins.json"
LANES = ("compile", "run")
BOOTSTRAP = os.environ.get("JSC1_R5_BOOTSTRAP") == "1"
SAME = {"same_as": LANES[0]}

SETUP = (
    "def _c(g):\n    try:\n        r = g()\n    except BaseException as e:\n        return type(e).__name__ + ': ' + str(e)\n"
    "    return r if isinstance(r, (str, int, float, bool, type(None))) else type(r).__name__\n"
    "def _p(f, *a):\n    return f(*a)\n"
)

# ---- contains -------------------------------------------------------------------------------------------------------
STOPS = {
    "stop": "StopIteration",
    "sub": "_Sub",
    "subsub": "_SubSub",
    "other": "KeyError",
}
STOP_SETUP = (
    "class _Sub(StopIteration):\n    pass\n"
    "class _SubSub(_Sub):\n    pass\n"
)
# how the container's type gets its `__iter__`, and its iterator's type its `__next__` (module-level classes: a class
# held in a local or a parameter is called bare on both builds, a separate pre-existing defect)
MAKERS = {
    "typecall": (
        "def _init_{k}(self, n=3):\n    self.i = 0\n    self.n = n\n"
        "def _nx_{k}(self):\n    self.i += 1\n    if self.i > self.n:\n        raise {E}('end')\n    return self.i\n"
        "It_{k} = type('It', (), {{'__init__': _init_{k}, '__next__': _nx_{k}}})\n"
        "def _binit_{k}(self, n=3):\n    self.n = n\n"
        "Box_{k} = type('Box', (), {{'__init__': _binit_{k}, '__iter__': lambda self: It_{k}(self.n)}})\n"
    ),
    "classstmt": (
        "class It_{k}:\n    def __init__(self, n=3):\n        self.i = 0\n        self.n = n\n"
        "    def __next__(self):\n        self.i += 1\n        if self.i > self.n:\n            raise {E}('end')\n        return self.i\n"
        "class Box_{k}:\n    def __init__(self, n=3):\n        self.n = n\n    def __iter__(self):\n        return It_{k}(self.n)\n"
    ),
    "assigned": (
        "class It_{k}:\n    def __init__(self, n=3):\n        self.i = 0\n        self.n = n\n"
        "def _nx_{k}(self):\n    self.i += 1\n    if self.i > self.n:\n        raise {E}('end')\n    return self.i\n"
        "It_{k}.__next__ = _nx_{k}\n"
        "class Box_{k}:\n    def __init__(self, n=3):\n        self.n = n\n"
        "Box_{k}.__iter__ = lambda self: It_{k}(self.n)\n"
    ),
}
ITEMS = {"first": 1, "last": 3, "absent": 7, "zero": 0}


def contains_rows():
    out = []
    for mk, tmpl in MAKERS.items():
        setup = SETUP + STOP_SETUP + "".join(tmpl.format(k=k, E=E) for k, E in STOPS.items())
        cells = []
        for k in STOPS:
            for item in ITEMS.values():
                cells.append(f"_c(lambda: {item} in Box_{k}(3))")
                cells.append(f"_c(lambda: {item} not in Box_{k}(3))")
            # an iterator that ends at once, and the iteration itself (the same protocol, another consumer)
            cells.append(f"_c(lambda: 1 in Box_{k}(0))")
            cells.append(f"_c(lambda: list(Box_{k}(2)))")
        out.append((f"jsc1_r5_contains_{mk}", setup, "[" + ", ".join(cells) + "]"))
    return out


# ---- dictslot -------------------------------------------------------------------------------------------------------
def dict_slot_dunders():
    """The slot dunders the runtime answers on a dict value: its own table (`__PY_DICT_SLOT_DUNDERS`)."""
    src = (REPO / "runtime" / "src" / "runtime.js").read_text(encoding="utf-8")
    m = re.search(r"const __PY_DICT_SLOT_DUNDERS = new Set\(\[(.*?)\]\);", src, re.S)
    return re.findall(r'"(__\w+__)"', m.group(1))


ACCESS = {
    "bound": "{{1: 2}}.{n}({a})",
    "getattr": "getattr({{1: 2}}, {n!r})({a})",
    # the bound method passed through a parameter and called there (an attribute read written as an ARGUMENT is a
    # direct member read on both builds, B-DUNDER-ARG: `getattr` gives the call its value)
    "param": "_p(getattr({{1: 2}}, {n!r}){c}{a})",
}


def dictslot_rows():
    out = []
    names = dict_slot_dunders()
    for ak, tmpl in ACCESS.items():
        cells = []
        for n in names:
            for k in range(4):
                a = ", ".join(str(i + 1) for i in range(k))
                cells.append("_c(lambda: " + tmpl.format(n=n, a=a, c=", " if a else "") + ")")
        out.append((f"jsc1_r5_dictslot_{ak}", SETUP, "[" + ", ".join(cells) + "]"))
    return out


def rows():
    return contains_rows() + dictslot_rows()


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
        yield diffkit.case(cid, expr, setup=setup, lanes=LANES, group=cid, label=cid, pins=pins.get(cid, {}))
