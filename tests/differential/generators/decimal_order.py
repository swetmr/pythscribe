"""A shared diffkit generator: WHERE the `decimal` refusals happen, against CPython's own evaluation order (#637).

The contract: an operation the runtime does not port is refused where CPython would FIRST TOUCH it, so no side effect
runs that CPython would not have run before that point. An unported method is touched at its ATTRIBUTE LOOKUP
(`codegen.c:maybe_optimize_method_call`: LOAD_ATTR, then the arguments, then CALL), `**` at the type-slot dispatch
after both operands (`bytecodes.c:BINARY_OP` -> `abstract.c:ternary_op`), a format spec at `PyObject_Format` after the
value and the spec (`FORMAT_WITH_SPEC`).

The case space: call SHAPES (a method call with an argument side effect, every unported attribute; `getattr` with a
literal and a computed name; the class call; `type(x).<m>`; a bound method stored and called later; a list display;
a conditional; keyword and starred arguments; `operator.attrgetter`; the power operator / builtin /
`operator.pow` with operand side effects; the dynamic format spec) x RECEIVERS (a run-time `Decimal`, a run-time
subclass instance without an override, the run-time class, and the STATIC literal). Every row records the side effects
in `events`; the refusal, when it happens, is appended as ('raised', type, key).

The oracle of the ORDER is a CPython SPY run of the same shape (`spy_program`): the receiver is a `Spy` whose
`__getattribute__` (and its metaclass's) and slots append 'TOUCH' where CPython touches the operation. A row's events
before our refusal must equal the spy's events before its first 'TOUCH' (`plans/decport3/gen_order_pins.py` checks it
and writes the pins). A static receiver must be refused at COMPILE time (no event at all) wherever the operation is
static too. The `eq.*` rows (hasattr, a float exponent, a subclass's store, the TypeError operands) must EQUAL CPython.

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/decimal_order.py
  python3.14 tests/differential/diffkit mutants --gen ... --mutants tests/differential/generators/decimal_order.mutants.json

`DECIMAL_ORDER_BOOTSTRAP=1` runs the rows unpinned; `DECIMAL_ORDER_RUNTIME_ONLY=1` leaves out the compile-time
refusals (the mutant runner's baseline).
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

PINS = HERE / "decimal_order.pins.json"
LANES = ("compile", "run")
BOOTSTRAP = os.environ.get("DECIMAL_ORDER_BOOTSTRAP") == "1"


def _js_list(var: str) -> list:
    src = (REPO / "runtime" / "src" / "stdlib" / "decimal.js").read_text(encoding="utf-8")
    m = re.search(rf"const {var} = \[(.*?)\];", src, re.S)
    if m is None:
        raise diffkit.DiffkitError(f"decimal_order: decimal.js's {var} list moved")
    return re.findall(r'"([A-Za-z_][A-Za-z0-9_]*)"', m.group(1))


def refused_attrs() -> list:
    return _js_list("_UNPORTED") + _js_list("_UNPORTED_SLOTS")


SETUP = r'''
from decimal import Decimal
import operator
events = []


def touch(i):
    events.append(i)
    return i


def spec(s):
    events.append('spec')
    return s


def nm(s):
    events.append('name')
    return s


def touches():
    events.append('star')
    return [1]


def _id(x):
    return x


class MyD(Decimal):
    pass


def _run(f):
    try:
        r = f()
        events.append(('completed', repr(r)))
    except Exception as e:
        events.append(('raised', type(e).__name__, str(e).split(': not supported')[0]))
'''

# the spy that stands in for the receiver in the CPython ORDER oracle: it appends 'TOUCH' where CPython touches the
# operation (an attribute lookup of a refused name on the instance or the class, a power / format slot)
SPY = r'''
WATCH = set(@WATCH@)


class SpyMeta(type):
    def __getattribute__(cls, n):
        if n in WATCH:
            events.append('TOUCH')
        return type.__getattribute__(cls, n)


class Spy(metaclass=SpyMeta):
    def __getattribute__(self, n):
        if n in WATCH:
            events.append('TOUCH')
        return object.__getattribute__(self, n)

    def __pow__(self, o, m=None):
        events.append('TOUCH')
        return 1

    def __rpow__(self, o, m=None):
        events.append('TOUCH')
        return 1

    def __format__(self, s):
        events.append('TOUCH')
        return ''

    def quantize(self, *a):
        return self


def _any(self, *a, **k):
    return 1


for _n in WATCH:
    if _n not in ('__pow__', '__rpow__'):
        setattr(Spy, _n, _any)
'''

# receivers: (id, instance expression, class expression)
RECEIVERS = {
    "dyn": ("_id(Decimal(4))", "_id(Decimal)"),
    "sub": ("_id(MyD(4))", "_id(MyD)"),
    "static": ("Decimal(4)", "Decimal"),
}
SPY_RECEIVERS = ("_id(Spy())", "_id(Spy)")

POW = "Decimal.__pow__ (**, pow())"
RPOW = "Decimal.__rpow__ (**, pow())"
FMT_N = "format type 'N'"


def shapes():
    """(id, body lines using R (an instance) / K (its class), the refused key). The body is a function `_shape`."""
    out = []
    for n in refused_attrs():
        key = {"__pow__": POW, "__rpow__": RPOW}.get(n, f"Decimal.{n}")
        out.append((f"call.{n}", f"return R.{n}(touch(1))", key))
    k = "Decimal.sqrt"
    out += [
        ("getattr", "return getattr(R, 'sqrt')(touch(1))", k),
        ("getattr3", "return getattr(R, 'sqrt', None)(touch(1))", k),
        ("getattr.dynname", "return getattr(R, nm('sqrt'))(touch(1))", k),
        ("classcall", "return K.sqrt(R, touch(1))", k),
        ("typecall", "return type(R).sqrt(R, touch(1))", k),
        ("dunderclass", "return R.__class__.exp(R, touch(1))", "Decimal.exp"),
        ("stored", "m = R.sqrt\n    touch(1)\n    return m()", k),
        ("storedcls", "m = K.ln\n    touch(1)\n    return m(R)", "Decimal.ln"),
        ("display", "return [touch(1), R.sqrt, touch(2)]", k),
        ("cond", "return R.sqrt(touch(1)) if touch(0) == 0 else 0", k),
        ("kwarg", "return R.sqrt(context=touch(1))", k),
        ("starred", "return R.max(*touches())", "Decimal.max"),
        ("twoargs", "return R.max(touch(1), touch(2))", "Decimal.max"),
        ("chained", "return R.quantize(Decimal(1)).sqrt(touch(1))", k),
        ("attrgetter", "f = operator.attrgetter('exp')\n    touch(1)\n    return f(R)", "Decimal.exp"),
        ("dunderpow", "return R.__pow__(touch(2))", POW),
        ("dunderrpow", "return R.__rpow__(touch(2))", RPOW),
        ("getattrpow", "return getattr(R, '__pow__')(touch(2))", POW),
        ("powop", "return R ** touch(2)", POW),
        ("rpowop", "return touch(2) ** R", RPOW),
        ("powaug", "x = R\n    x **= touch(2)\n    return x", POW),
        ("powbuiltin3", "return pow(R, touch(2), touch(5))", POW),
        ("powoperator", "return operator.pow(touch(2), R)", RPOW),
        ("fmtdyn", "return f'{R:{spec(\"N\")}}'", FMT_N),
        ("fmtbuiltin", "return format(R, spec('>5N'))", FMT_N),
        ("fmtmethod", "return '{:N}'.format(touch(0) or R)", FMT_N),
    ]
    return out


# equal to CPython on every receiver (the refusal must not reach these): presence, NotImplemented operands, stores
EQ = {
    "hasattr": "return (hasattr(R, 'sqrt'), hasattr(K, '__pow__'), hasattr(R, '__rpow__'), hasattr(R, 'nope'))",
    "hasattrother": "return (hasattr(None, 'sqrt'), hasattr(1, 'sqrt'), hasattr(len, 'sqrt'), hasattr(Decimal, 'quantize'), hasattr({}, 'toString'))",
    "floatpow": "return R ** touch(2.5)",
    "strpow": "return (R ** _id('a'), pow(R, _id('a')))",
    "nonepow": "return R ** _id(None)",
    "modulepow": "try:\n        R + _id(operator)\n    except TypeError:\n        return 'TypeError'",
    "strrpow": "return touch('a') ** R",
    "floatrpow": "return touch(2.5) ** R",
    "pow3float": "return pow(R, touch(2.5), 5)",
    "ported": "return (R.quantize(Decimal(touch(1))), R.copy_abs(), R + touch(1), -R, abs(R))",
    "fmtported": "return (format(R, spec('>5')), f'{R:{spec(\".1f\")}}')",
}
EQ_SUB = {
    "hasattrprop": "class P:\n        @property\n        def v(self):\n            raise AttributeError('v')\n"
                   "    return (hasattr(P(), 'v'), hasattr(_id(MyD(1)), 'sqrt'))",
    "substore": "x = _id(MyD(4))\n    x.sqrt = touch(5)\n    return x.sqrt",
    "subown": "class O(Decimal):\n        def sqrt(self, *a):\n            return 'own'\n        def __pow__(self, o):\n            return 'p'\n"
               "    o = _id(O(4))\n    return (o.sqrt(touch(1)), o ** touch(2), getattr(o, 'sqrt')())",
}


def _body(lines: str, inst: str, cls: str) -> str:
    lines = re.sub(r"\bK\b", cls, re.sub(r"\bR\b", inst, lines))
    return "def _shape():\n    " + lines + "\n_run(_shape)\n"


def rows():
    """(id, program body after SETUP, refused key or None for an equality row)."""
    out = []
    for sid, lines, key in shapes():
        for rid, (inst, cls) in RECEIVERS.items():
            out.append((f"ord.{sid}.{rid}", _body(lines, inst, cls), key))
    for sid, lines in EQ.items():
        for rid, (inst, cls) in RECEIVERS.items():
            out.append((f"eq.{sid}.{rid}", _body(lines, inst, cls), None))
    for sid, lines in EQ_SUB.items():
        out.append((f"eq.{sid}", "def _shape():\n    " + lines + "\n_run(_shape)\n", None))
    return out


def spy_program(cid: str) -> str:
    """The CPython order oracle of an `ord.*` row: the same shape, the receiver a Spy (`print(repr(tuple(events)))`)."""
    for sid, lines, _key in shapes():
        for rid in RECEIVERS:
            if cid == f"ord.{sid}.{rid}":
                watch = json.dumps(sorted(set(refused_attrs())))
                return (SETUP + SPY.replace("@WATCH@", watch) + _body(lines, *SPY_RECEIVERS)
                        + "print(repr(tuple(events)))\n")
    raise KeyError(cid)


def expected() -> dict:
    return {cid: key for cid, _b, key in rows() if key is not None}


def _pins():
    if BOOTSTRAP or not PINS.is_file():
        return {}
    return json.loads(PINS.read_text(encoding="utf-8"))


def cases():
    pins = _pins()
    # `DECIMAL_ORDER_RUNTIME_ONLY=1`: only the rows that EXECUTE (the runtime mutant runner needs a baseline without
    # compile-time refusals; those rows read no runtime)
    runtime_only = os.environ.get("DECIMAL_ORDER_RUNTIME_ONLY") == "1"
    for cid, body, _key in rows():
        if runtime_only and any(p["obs"].get("kind") == "<refused>" for p in pins.get(cid, {}).values()):
            continue
        yield diffkit.case(cid, "tuple(events)", setup=SETUP + body, lanes=LANES, group=None,
                           label=f"decimal order {cid}", pins=pins.get(cid, {}))
