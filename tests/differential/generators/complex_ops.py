"""A shared diffkit generator: EVERY complex operation through the compiled lanes, judged against the release host.

The operations and rows are `complex_ops_rows.py`'s (CPython's `Objects/complexobject.c` number protocol, methods and
constructor, `Python/bltinmodule.c`'s `sum`, every function and constant of `Modules/cmathmodule.c`): `**` and the
builtin `pow`, `+ - * /` with an int operand, unary `-` / `+`, `abs`, `conjugate`, `bool`, `complex(z)`,
`complex(a, b)`, `complex(str)`, `complex.from_number`, `repr`, `sum`, the `cmath` functions with a complex, a float
and an int argument, `rect`, `log` with a base, `isclose` with its tolerances, the constants. Each case is one ROW of
that space written as a Python expression (a compiled program can spell every operand except a NaN payload and a
signalling NaN: those rows stay with the operand-bit gate, `tests/pythscribe/test_complex_ops_records.py`):

  rows        every row of an operation whose operands are spellable, at most CAP per operation (every k-th row of the
              record's order: the row space is the product of the operand axes, so a stride keeps every axis value)
  paths       operands through `_id(...)` (their type is known only at run time) and, every 4th case, as literals
  lanes       `compile` (the package path) and `run` (the inline path)
  expected    the release host's RECORD (`complex_ops_bits.records.json.gz`, CPython 3.14.7 for Windows x86-64), never
              this host's live oracle where the two differ: such a row is pinned to the record's value. A row the
              runtime answers differently from the record (`complex_ops_route.py`: the host maths library's
              digit in a port) is pinned to its
              committed answer (`complex_ops_finite.expected.json.gz`), the documented divergence

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/complex_ops.py
"""
import json
import struct
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import diffkit  # noqa: E402
import sweep_judge as J  # noqa: E402 -- THE shared exact judge (diffkit put `tests/` on the path)
import complex_ops_route as ROUTE  # noqa: E402
import complex_ops_rows as R  # noqa: E402

C = sys.modules["core"]  # diffkit's core, as the package loaded it: THE oracle runner (`run_side`)
LANES = ("compile", "run")
CAP = 400
LIBM = HERE / "complex_ops.libm.json"
MARK = "host|"
HOST_REASON = ("host oracle: this host's CPython build answers this row differently from the release host's build "
               "(CPython 3.14.7 for Windows x86-64: another compiled operand order, or another C library); the "
               "release host's answer is the committed record, and the runtime must answer it")
FINITE_REASON = ("documented divergence (docs/known-limitations.md, complex operations): the port of CPython's code "
                 "answers this row, and one of its library calls answers the host maths library's digit; its "
                 "committed answer is "
                 "complex_ops_finite.expected.json.gz (the row equals the record once the library's values are the "
                 "release host's: tests/pythscribe/test_complex_ops_records.py, the replay judge)")
LIBM_REASON = ("documented host-maths divergence: a finite part of this row goes through the host "
               "maths library (`Math.*` / the linked correctly rounded pow) and differs from the release host's "
               "ucrtbase.dll in its last digits; the row equals the record once the library's values are the release "
               "host's (tests/pythscribe/test_complex_ops_records.py, the replay judge)")

SETUP = r'''
import cmath


def _id(v):
    return v


def _x(f):
    try:
        return f()
    except Exception as e:
        return ('raise', type(e).__name__, str(e))


class _IntSub(int):
    pass


def _sqrt_after_error(z):
    try:
        cmath.exp(complex(0.0, float("inf")))
    except ValueError:
        pass
    return cmath.sqrt(z)
'''

_SPECIAL = {"7ff0000000000000": "float('inf')", "fff0000000000000": "float('-inf')", "7ff8000000000000": "float('nan')",
            "fff8000000000000": "(-float('nan'))"}


def literal(bits):
    """The Python expression of a float with exactly these bits, or None when a program cannot spell it (a NaN with a
    payload, a signalling NaN)."""
    if bits in _SPECIAL:
        return _SPECIAL[bits]
    v = struct.unpack(">d", bytes.fromhex(bits))[0]
    if v != v:
        return None
    return repr(v) if v >= 0 and bits[0] in "01234567" else f"({v!r})"


FORMS = {
    "pow": "({0} ** {1})", "pow_builtin": "pow({0}, {1})", "add": "({0} + {1})", "sub": "({0} - {1})",
    "mul": "({0} * {1})", "div": "({0} / {1})", "neg": "(-{0})", "pos": "(+{0})", "abs": "abs({0})",
    "conjugate": "{0}.conjugate()", "bool": "bool({0})", "complex1": "complex({0})",
    "from_number": "complex.from_number({0})", "repr": "repr({0})", "complex2": "complex({0}, {1})",
    "complex_str": "complex({0})", "sum2": "sum([{0}, {1}])", "cmath.rect": "cmath.rect({0}, {1})",
    "cmath.log2": "cmath.log({0}, {1})", "cmath.isclose": "cmath.isclose({0}, {1})",
    "cmath.isclose_tol": "cmath.isclose({0}, {1}, rel_tol={2}, abs_tol={3})",
}
for _n in R.CMATH1:
    FORMS["cmath." + _n] = "cmath." + _n + "({0})"
FORMS["pow3"] = "pow({0}, {1}, {2})"
FORMS["cmath.sqrt_after_error"] = "_sqrt_after_error({0})"
for _n in ("__truediv__", "__rtruediv__", "__pow__", "__rpow__"):
    FORMS["slot." + _n] = "{0}." + _n + "({1})"
FORMS["slot.__pow__mod"] = "{0}.__pow__({1}, {2})"
FORMS["slot.__pow__none"] = "{0}.__pow__({1}, None)"
for _n in ("__neg__", "__abs__", "__bool__"):
    FORMS["float." + _n] = "{0}." + _n + "()"
for _n in R.CONSTS:
    FORMS["cmath.const." + _n] = "cmath." + _n
assert set(FORMS) == set(R.OPS), "an operation of the row space has no expression form (or a form has no operation)"


def operand_exprs(row, wrap):
    """The operand expressions of a row, or None when one cannot be spelled."""
    out, vals = [], list(row[1:])
    for k in row[0]:
        if k == "x":
            return None  # (a complex of the other runtime copy with chosen bits: the operand-bit gate's rows)
        if k == "c":
            re, im = literal(vals.pop(0)), literal(vals.pop(0))
            if re is None or im is None:
                return None
            e = f"complex({re}, {im})"
        elif k == "f":
            e = literal(vals.pop(0))
            if e is None:
                return None
        elif k == "i":
            e = vals.pop(0)
            e = f"({e})" if not e[0].isalpha() else e
        else:
            e = repr(vals.pop(0))
        out.append(f"_id({e})" if wrap else e)
    return out


def selected():
    """[(case id, op, row index, expression)]: the spellable rows of each operation, a stride when over CAP."""
    out = []
    for op in R.OPS:
        if op == "pow":
            rows = [(i, r) for i, r in enumerate(R.rows(op)) if r[0] != "ff"]  # float ** float: corpus.d/pypow_specials
        elif op.startswith("slot."):
            # (a slot's NotImplemented as a VALUE: the lanes' observer has no spelling for that object; the
            # operand-bit gate observes it)
            rows = [(i, r) for i, r in enumerate(R.rows(op)) if r[0] != "cs"]
        elif op == "from_number":
            # (no `-float('nan')` argument of a classmethod call: its sign is lost in the call's argument transport
            # under NODE_V8_COVERAGE, on main too -- the pre-existing finding `complex_arith.py` records; the row
            # is the operand-bit gate's)
            rows = [(i, r) for i, r in enumerate(R.rows(op)) if not (r[0] == "f" and r[1] == "fff8000000000000")]
        else:
            rows = list(enumerate(R.rows(op)))
        ok = [(i, r) for i, r in rows if operand_exprs(r, True) is not None]
        step = max(1, -(-len(ok) // CAP))
        # (an offset per shape keeps the stride from aliasing with an operand axis' period)
        ok = [t for n, t in enumerate(ok) if n % step == (len(t[1][0]) * 7) % step]
        for n, (i, r) in enumerate(ok):
            wrap = n % 4 != 3
            out.append((f"co.{op}.{i}{'' if wrap else '.lit'}", op, i, FORMS[op].format(*operand_exprs(r, wrap))))
    return out


def oracle_answers(exprs):
    """{case id: the oracle interpreter's observation, in `complex_ops_rows.show`'s spelling} (one oracle program)."""
    lines = [SETUP, "import struct as _s\n", "def _h(x):\n    return _s.pack('>d', x).hex()\n",
             "def _show(v):\n"
             "    t = type(v)\n"
             "    if t is complex:\n        return _h(v.real) + ',' + _h(v.imag)\n"
             "    if t is float:\n        return 'f:' + _h(v)\n"
             "    if t is bool:\n        return 'b:' + str(v)\n"
             "    if t is int:\n        return 'i:' + str(v)\n"
             "    if t is str:\n        return 's:' + v\n"
             "    if t is tuple and len(v) == 3 and v[0] == 'raise':\n        return v[1] + ':' + v[2]\n"
             "    if t is tuple:\n        return 't:' + ','.join(_h(x) for x in v)\n"
             "    if v is NotImplemented:\n        return 'n:NotImplemented'\n"
             "    return '?:' + t.__name__\n"]
    lines += [f"print({MARK + cid!r} + '\\t' + _show(_x(lambda: {expr})), flush=True)\n" for cid, expr in exprs.items()]
    with tempfile.TemporaryDirectory() as td:
        out, err = C.run_side("".join(lines), C.CPYTHON, None, Path(td))
    if err is not None:
        raise diffkit.DiffkitError(f"the host-oracle program failed: {err}")
    got = dict(l[len(MARK):].split("\t", 1) for l in out.splitlines() if l.startswith(MARK))
    if set(got) != set(exprs):
        raise diffkit.DiffkitError(f"the host-oracle program answered {len(got)} of {len(exprs)} cases")
    return got


def libm_rows():
    """{op: {row index: the runtime's committed observation}} (rows that differ from the record by library digits)."""
    doc = json.loads(LIBM.read_text(encoding="utf-8"))
    return {op: {int(i): o for i, o in rows.items()} for op, rows in doc["rows"].items()}


def cases():
    doc = R.load_records()
    libm = libm_rows()
    finite = ROUTE.load_expected()
    sel = selected()
    answers = oracle_answers({cid: expr for cid, _, _, expr in sel})
    want = {op: R.recorded(doc, R.RELEASE, op) for op in R.OPS}
    for cid, op, i, expr in sel:
        fin = finite[op].get(i)
        record, own = want[op][i], (fin[0] if fin is not None else libm.get(op, {}).get(i))
        expect = own if own is not None else record
        pins = {}
        if answers[cid] != expect:
            obs = J.observe_call(lambda: R.value(expect), refs=[])
            reason = FINITE_REASON if fin is not None else LIBM_REASON if own is not None else HOST_REASON
            pins = {lane: diffkit.Pin(reason, obs) for lane in LANES}
        yield diffkit.case(cid, f"_x(lambda: {expr})", setup=SETUP, lanes=LANES, group=f"complexops_{op.replace('.', '_')}",
                           label=f"complexops {expr}", pins=pins)
    # `/` on a builtin-subclass instance: the runtime's box helper is ALSO named `__truediv__` (the coverage gate
    # judges every function of a target's name), so its rows ride with the complex slot's; judged by the live oracle
    for n, expr in enumerate(("_IntSub(7) / 2", "_IntSub(7) / 2.5", "2 / _IntSub(7)", "_IntSub(7) / _IntSub(2)", "_IntSub(1) / 0")):
        yield diffkit.case(f"co.box.truediv.{n}", f"_x(lambda: {expr})", setup=SETUP, lanes=LANES, group="complexops_box",
                           label=f"complexops {expr}")
