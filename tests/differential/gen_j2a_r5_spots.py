"""Generate corpus.d/j2a_r5.json -- J2a round 5: the sweep cells the round-4 review found missing, and the
rows of the two round-5 root fixes.

Round 5 (Fable r4: 6 SHOULD-FIX, 4 NIT; no blocker). Every group is GENERATED from a model, never
hand-picked:

(A) the UNBOUND call `T.n(v)` of every method descriptor (md) of every builtin type in THE attribute table
    (scripts/gen_type_attr_table.py's committed block, parsed here and refused when stale), with every
    SIBLING builtin receiver of T (an int / bool / int subclass for float's names, a float / float subclass
    for int's, bytearray for bytes', bytes for bytearray's, a tuple for list's, a list for tuple's, a
    frozenset for set's, ...) and `object()`: CPython's receiver check runs before any argument parsing, so
    every cell is the "descriptor 'n' for 'T' objects doesn't apply to a 'U' object" TypeError, or (bool for
    int, a subclass instance of T) the method's own answer -- both through the ONE receiver check.
    The fix behind it: runtime.js __pyBaseCall (float's unbound path took an unboxed integral Number --
    an int -- as a float: `float.hex(5)` answered '0x1.4p+2').
(B) the `type()` observable of every md / cm / sm name (one row per type and kind): PINNED `_xfail` --
    every builtin callable is a JS function whose type() is 'function' (`len`, `'a'.upper`, user methods
    alike), so CPython's method_descriptor / builtin_function_or_method type names are a documented
    deviation (docs/known-limitations.md), never a partial rename that would break `type(a) == type(b)`.
(C) the subclass twins of the round-4 identity rows (`+FS(2.0)`, `FS(2.0).conjugate()`, the unbound and
    the data-descriptor forms, and int's), each read through type() and the value.
(D) the math-argument axis over a PLAIN float subclass instance, a plain int subclass instance and an int
    subclass with `__float__` (CPython's PyFloat_AsDouble takes a float subclass's STORAGE and an int
    subclass's `__float__` slot), for every math / cmath function of round 4's (D) group.
(E) the complex-shaped object (numeric `real` / `imag` attributes, no protocol): every cmath function, the
    binary complex dunders on both sides, complex() and the protocol twins (the same object WITH
    `__complex__` / `__float__` / `__index__`). The fix behind it: cmath.js __c and operators.js
    __toComplex recognise a cross-copy complex by the `__pycomplex__` brand only. And the dunders' REAL
    operand kinds: a float / int subclass instance by its storage, an int past the double range is
    OverflowError (main: None / inf).
(F) the slot-wrapper receiver check (`float.__add__(5, 1)`): CPython's wrapper_descriptor text ("requires a
    'float' object but received a 'int'") is PINNED `_xfail` -- PythScribe raises the TypeError with the
    method_descriptor text on every kind (pre-existing on int / str / list; backlog).

Each check is probed on its own (one exception never hides the others). Every row executes here first under
the pinned oracle; run.mjs compares the shipped compile path and tests/differential/j2a_551_595_control.mjs
drives the inline `pyths run` path and the paired mutants.

    python3.14 tests/differential/gen_j2a_r5_spots.py
"""
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import gen_type_attr_table as gta  # noqa: E402

TABLE = gta.parse(gta.RUNTIME.read_text(encoding="utf-8"))
if TABLE != gta.build():
    sys.exit("[gen_j2a_r5] runtime.js's attribute table is stale vs CPython: run scripts/gen_type_attr_table.py")

PROBE = (
    "import math\n"
    "def _probe(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
)

# (a row that reads only cmath's functions binds no `math` namespace: crm_link_surface.rs's token
# over-approximation counts a `.exp` / `.log` / `.sin` / `.cos` member read on ANY receiver as a math routine
# while `math` is bound, and cmath's functions link no core-math routine)
PROBE_NOMATH = PROBE.replace("import math\n", "")

rows = []


def chk(label, expr):
    return f"({label!r}, _probe(lambda: {expr}))"


def row(rid, setup, checks, xfail=None, probe=PROBE):
    r = {"id": rid, "_setup": probe + setup, "expr": "[" + ", ".join(checks) + "]"}
    if xfail:
        r = {"id": rid, "_xfail": xfail, "_setup": r["_setup"], "expr": r["expr"]}
    rows.append(r)


# ---- (A) the unbound call with every sibling receiver ----------------------------------------------------
RECV_SETUP = (
    "class IS(int): pass\nclass FS(float): pass\nclass BS(bytes): pass\nclass LS(list): pass\n"
    "class TS(tuple): pass\nclass SS(str): pass\n"
)
# the sibling receivers of each type: the builtin values a reader could mistake for T, then object()
SIB = {
    "float": ["5", "True", "IS(5)", "(1+2j)", "'2.5'", "None"],
    "int": ["2.5", "FS(2.0)", "(1+2j)", "'5'", "b'5'"],
    "bool": ["2.5", "FS(2.0)"],
    "complex": ["2.5", "5", "FS(2.0)"],
    "bytes": ["bytearray(b'A')", "'A'", "[65]"],
    "bytearray": ["b'A'", "BS(b'A')", "'A'", "[65]"],
    "str": ["b'A'", "2.5", "5", "['A']"],
    "list": ["(1,)", "TS((1,))", "'a'", "range(2)", "{1}"],
    "tuple": ["[1]", "LS([1])", "'a'", "range(2)"],
    "dict": ["[(1, 2)]", "{1}", "frozenset({1})"],
    "set": ["frozenset({1})", "[1]", "{1: 2}"],
    "frozenset": ["{1}", "[1]", "{1: 2}"],
    "range": ["[1, 3]", "(1, 3)", "5"],
}
# a receiver of T itself (positive cell: the receiver check passes and the method answers)
OWN = {"float": "FS(2.5)", "int": "IS(5)", "bool": "True", "bytes": "BS(b'A')", "list": "LS([1])",
       "tuple": "TS((1,))", "str": "SS('A')"}
for T, names in TABLE.items():
    if T == "object":
        continue
    md = [n for n, (kind, _o) in names.items() if kind == "md"]
    if not md:
        continue
    for i, recv in enumerate(SIB[T] + ["object()"]):
        c = [chk(f"{T}.{n}({recv})", f"{T}.{n}({recv})") for n in md]
        row(f"j2a_r5_unbound_{T}_sib{i}", RECV_SETUP, c)
    if T in OWN:
        # zero-argument methods only (an argument error would hide the receiver check's answer)
        zero = [n for n in md if n in ("hex", "conjugate", "is_integer", "as_integer_ratio", "bit_length",
                                       "bit_count", "upper", "lower", "copy", "isdigit", "decode", "is_integer")]
        if zero:
            row(f"j2a_r5_unbound_{T}_own", RECV_SETUP,
                [chk(f"{T}.{n}({OWN[T]})", f"{T}.{n}({OWN[T]})") for n in zero])

# the unbound call with a VALID receiver -- a fresh subclass instance per call (the method's own answer, the
# receiver's state after a mutator): every md name of the structural types, its arguments from one spec per
# name (a name without a spec is listed in SKIPPED_VALID, so the coverage is explicit). The inline `pyths run`
# path dispatches these through the method-twin registry, which it fills only with the twins the program
# carries (main: "type object 'list' has no attribute 'copy'")
VALID_SETUP = RECV_SETUP + "class DS(dict): pass\nclass ST(set): pass\nclass FZ(frozenset): pass\nclass BA(bytearray): pass\n"
VALID_RECV = {"list": "LS([3, 1, 2])", "tuple": "TS((1, 2, 1))", "dict": "DS({1: 2, 3: 4})", "set": "ST({1, 2})",
              "frozenset": "FZ({1, 2})", "str": "SS('a b,c')", "bytes": "BS(b'a b,c')", "bytearray": "BA(b'a b,c')",
              "range": "range(1, 9, 2)"}
SEQ_ARG = {"str": "'b'", "bytes": "b'b'", "bytearray": "b'b'"}
def valid_args(T, n):
    seq = SEQ_ARG.get(T)
    spec = {
        "append": "4" if T == "list" else "66", "extend": "[4]" if T == "list" else "b'x'", "insert": "0, 9" if T == "list" else "0, 66",
        "count": "1" if T in ("list", "tuple", "range") else seq, "index": "1" if T in ("list", "tuple") else "3" if T == "range" else seq,
        "remove": "3" if T in ("list", "set") else "98", "pop": "" if T != "dict" else "1",
        "get": "1", "setdefault": "5, 6", "update": "{7: 8}" if T == "dict" else "{9}",
        "add": "3", "discard": "1", "difference": "{1}", "difference_update": "{1}", "intersection": "{1}",
        "intersection_update": "{1}", "isdisjoint": "{5}", "issubset": "{1, 2, 3}", "issuperset": "{1}",
        "symmetric_difference": "{2, 5}", "symmetric_difference_update": "{2, 5}", "union": "{5}",
        "center": "9", "ljust": "9", "rjust": "9", "zfill": "9", "endswith": seq, "startswith": seq,
        "find": seq, "rfind": seq, "rindex": seq, "partition": seq, "rpartition": seq,
        "removeprefix": seq, "removesuffix": seq, "replace": f"{seq}, {seq}", "join": f"[{seq}, {seq}]",
        "split": "", "rsplit": "", "format": "", "format_map": "{}", "encode": "", "decode": "",
        "translate": "{98: 66}" if T == "str" else "None", "resize": "2", "expandtabs": "4",
    }
    return spec.get(n, "")
for T, recv in VALID_RECV.items():
    md = [n for n, (kind, _o) in TABLE[T].items() if kind == "md"]
    c = []
    for n in md:
        a = valid_args(T, n)
        c.append(chk(f"{T}.{n}", f"(lambda r: ({T}.{n}(r{', ' + a if a else ''}), r))({recv})"))
    row(f"j2a_r5_unbound_{T}_valid", VALID_SETUP, c)

# ---- (B) type() of the md / cm / sm names (pinned) --------------------------------------------------------
TYPE_XFAIL = ("type() of a builtin method / class / static method object is 'function' (every builtin callable "
              "is a JS function; CPython: method_descriptor / builtin_function_or_method): documented deviation, "
              "docs/known-limitations.md")
for T, names in TABLE.items():
    if T == "object":
        continue
    for kind in ("md", "cm", "sm"):
        ns = [n for n, (k, _o) in names.items() if k == kind]
        if ns:
            row(f"j2a_r5_type_{T}_{kind}", "", [chk(f"type({T}.{n})", f"type({T}.{n}).__name__") for n in ns],
                xfail=TYPE_XFAIL)
# the observables of the same objects that DO match (the gs / mb kinds, and type() equality across kinds)
row("j2a_r5_type_data_descr", "",
    [chk("gs", "type(float.real).__name__"), chk("mb", "type(range.start).__name__"),
     chk("gs_is", "type(float.real) is type(int.real)"), chk("mb_vs_gs", "type(range.start) is type(float.real)")])

# ---- (C) the subclass twins of the identity rows -------------------------------------------------------
ID_SETUP = "class FS(float): pass\nclass IS(int): pass\nfs = FS(2.0)\nis_ = IS(4)\n"
ID = {
    "float_pos": "(type(+fs).__name__, +fs, +fs is fs)",
    "float_conjugate": "(type(fs.conjugate()).__name__, fs.conjugate(), fs.conjugate() is fs)",
    "float_conjugate_unbound": "(type(float.conjugate(fs)).__name__, float.conjugate(fs) is fs)",
    "float_real": "(type(fs.real).__name__, fs.real is fs, type(float.real.__get__(fs)).__name__)",
    "float_neg_neg": "(type(-(-fs)).__name__, type(abs(fs)).__name__)",
    "float_float": "(type(float(fs)).__name__, float(fs) is fs)",
    "int_pos": "(type(+is_).__name__, +is_, +is_ is is_)",
    "int_conjugate": "(type(is_.conjugate()).__name__, is_.conjugate() is is_, type(int.conjugate(is_)).__name__)",
    "int_real": "(type(is_.real).__name__, type(is_.numerator).__name__, type(int.real.__get__(is_)).__name__)",
    "int_int": "(type(int(is_)).__name__, int(is_) is is_)",
    "bool_twins": "(type(+True).__name__, type(True.conjugate()).__name__, type(True.real).__name__)",
}
for rid, e in ID.items():
    row(f"j2a_r5_id_{rid}", ID_SETUP, [chk(rid, e)])

# ---- (D) the math-argument axis: plain subclass instances -----------------------------------------------
ARG_SETUP = (
    "import cmath\n"
    "class FS(float): pass\n"
    "class IS(int): pass\n"
    "class I2(int):\n    def __float__(s): return 9.5\n"
)
ARGS = [("FS", "FS(0.5)"), ("FSneg", "FS(-0.0)"), ("IS", "IS(4)"), ("I2", "I2(4)")]
ONE = ["fabs", "sqrt", "exp", "expm1", "log1p", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos",
       "atan", "sinh", "cosh", "tanh", "asinh", "acosh", "atanh", "degrees", "radians", "isfinite", "isinf",
       "isnan", "ceil", "floor", "trunc"]
TWO = ["atan2", "copysign", "fmod", "pow", "hypot", "isclose", "log"]
# the P6 host routines (host Math.*: not correctly rounded, no domain guard; TRUST) and math.fmod's missing
# zero-divisor guard (pre-existing on main for EVERY zero divisor: backlog) diverge on these exact cells; each
# is its own pinned row, never mixed into the cells that must match
ULP = "host Math.* value (1 ulp; P6 routine, TRUST: not correctly rounded)"
DOM = "no domain guard (nan, CPython ValueError): P6 host routine, backlog"
HOST = {("acosh", "FS"): DOM, ("acosh", "FSneg"): DOM, ("atanh", "IS"): DOM, ("atanh", "I2"): DOM,
        ("cosh", "I2"): ULP, ("cexp", "I2"): ULP,  # (lincint: the two `hypot` rows equal CPython now: unpinned)
        ("fmod", "FSneg", 1): "math.fmod(x, 0) is nan, CPython ValueError 'math domain error' (pre-existing on main "
                              "for every zero divisor, plain floats included): backlog"}


def cells(nm, a):
    out = [(fn, (fn, nm), f"{fn}({nm})", f"math.{fn}({a})") for fn in ONE]
    for fn in TWO:
        out += [(fn, (fn, nm, 0), f"{fn}({nm}, 1.5)", f"math.{fn}({a}, 1.5)"),
                (fn, (fn, nm, 1), f"{fn}(1.5, {nm})", f"math.{fn}(1.5, {a})")]
    out += [("csqrt", ("csqrt", nm), "cmath.sqrt", f"cmath.sqrt({a})"),
            ("cphase", ("cphase", nm), "cmath.phase", f"cmath.phase({a})"),
            ("cexp", ("cexp", nm), "cmath.exp", f"cmath.exp({a})"),
            ("cpolar", ("cpolar", nm), "cmath.polar", f"cmath.polar({a})"),
            ("cisnan", ("cisnan", nm), "cmath.isnan", f"cmath.isnan({a})")]
    return out


for nm, a in ARGS:
    ok = [chk(lbl, e) for _fn, key, lbl, e in cells(nm, a) if key not in HOST]
    row(f"j2a_r5_marg_{nm}", ARG_SETUP, ok + [chk("copysign_sign", f"math.copysign(1, {a})")])
    for _fn, key, lbl, e in cells(nm, a):
        if key in HOST:
            row("j2a_r5_marg_host_" + "_".join(str(k) for k in key), ARG_SETUP, [chk(lbl, e)], xfail=HOST[key],
                probe=PROBE if lbl.startswith(tuple(ONE + TWO)) else PROBE_NOMATH)
# the zero-divisor guard on a PLAIN float too (the same pinned backlog cell, so its fix is seen)
row("j2a_r5_marg_host_fmod_zero_plain", ARG_SETUP, [chk("fmod", "(math.fmod(1.5, 0.0), math.fmod(1.5, -0.0))")],
    xfail=HOST[("fmod", "FSneg", 1)])

# ---- (E) the complex-shaped object ------------------------------------------------------------------------
P_SETUP = (
    "import cmath\n"
    "class P:\n    real = 1\n    imag = 0\n"
    "class PF:\n    real = 1.5\n    imag = 2.5\n"
    "class PC:\n    real = 1\n    imag = 0\n    def __complex__(s): return 3j\n"
    "class PFl:\n    real = 1\n    imag = 0\n    def __float__(s): return 2.5\n"
    "class PI:\n    real = 1\n    imag = 0\n    def __index__(s): return 3\n"
)
CM = ["phase", "polar", "sqrt", "exp", "log", "isnan", "isinf", "isfinite", "sin", "cos"]
# (the protocol twins read only the functions whose value is exact for their argument: a host-rounded value
# is round 4's pinned P6 class, not this row's subject)
EXACT = ["phase", "polar", "isnan", "isinf", "isfinite"]
for nm in ["P", "PF", "PC", "PFl", "PI"]:
    c = [chk(f"cmath.{f}", f"cmath.{f}({nm}())") for f in (CM if nm in ("P", "PF") else EXACT)]
    c += [chk("add", f"1j + {nm}()"), chk("radd", f"{nm}() + 1j"), chk("mul", f"(1+2j) * {nm}()"),
          chk("rsub", f"{nm}() - 1j"), chk("truediv", f"1j / {nm}()"), chk("pow", f"1j ** {nm}()"),
          chk("eq", f"1j == {nm}()"), chk("complex", f"complex({nm}())"),
          chk("complex_from_number", f"complex.from_number({nm}())"), chk("isclose", f"cmath.isclose({nm}(), 1)")]
    row(f"j2a_r5_cshape_{nm}", P_SETUP, c, probe=PROBE_NOMATH)
# the brand's positive twins: exact and subclass complex values through the same functions
row("j2a_r5_cshape_complex_values", P_SETUP + "class CS(complex): pass\n",
    [chk("phase", "(cmath.phase(1j), cmath.phase(CS(0, 1)), cmath.phase(-1+0j))"),
     chk("ops", "(1j + CS(1, 1), CS(1, 1) * 2j, (1+1j) == CS(1, 1))"),
     chk("polar", "cmath.polar(CS(3, 4))")])

# the binary complex dunders' coercion of the REAL operand kinds (complex's to_complex: an int by PyLong_AsDouble,
# OverflowError past the double range; a float / int SUBCLASS instance by its storage, never its `__float__`)
CN_SETUP = ("class CS(complex): pass\nclass FS(float): pass\nclass IS(int): pass\n"
            "class I2(int):\n    def __float__(s): return 9.5\n"
            "class F2(float):\n    def __float__(s): return 9.5\n")
CN = {"sub": [("cs_fs", "CS(1, 2) + FS(1.0)"), ("add_fs", "1j + FS(1.5)"), ("radd_fs", "FS(1.5) + 1j"),
              ("mul_is", "1j * IS(3)"), ("rmul_is", "IS(3) * 1j"), ("i2_storage", "1j + I2(4)"),
              ("f2_storage", "1j + F2(0.5)"), ("eq_fs", "1j == FS(0.0)"), ("dunder_fs", "(1j).__add__(FS(2.0))"),
              ("sub_bool", "1j - True"), ("div_fs", "1j / FS(2.0)")],
      "long": [("add_big", "1j + 10**400"), ("radd_big", "10**400 + 1j"), ("add_big_sub", "1j + IS(10**400)"),
               ("mul_2_63", "2**63 * 1j"), ("add_neg_big", "1j - 10**400")]}
for k, cells in CN.items():
    row(f"j2a_r5_cnum_{k}", CN_SETUP, [chk(n, e) for n, e in cells])
row("j2a_r5_cnum_pow_int_sub", CN_SETUP, [chk("pow_is", "1j ** IS(2)"), chk("pow_fs", "1j ** FS(2.0)")],
    xfail="complex ** an int / float SUBCLASS exponent takes the general (polar) power, CPython the integral "
          "fast path ((-1+1.2246e-16j) vs (-1+0j)); pre-existing on main: backlog")

# ---- (F) the slot-wrapper receiver check (pinned) --------------------------------------------------------
SLOT_XFAIL = ("slot-wrapper (wrapper_descriptor) receiver check text: CPython 'descriptor '__x__' requires a 'T' "
              "object but received a 'U'', PythScribe the method_descriptor 'doesn't apply' text (same TypeError; "
              "pre-existing on every kind): backlog")
SLOT = [("float", "__add__", "5, 1"), ("float", "__mul__", "True, 2"), ("float", "__neg__", "5"),
        ("float", "__repr__", "5"), ("int", "__add__", "2.5, 1"), ("str", "__len__", "5"),
        ("list", "__len__", "(1,)"), ("bytes", "__len__", "bytearray(b'A')")]
for T, n, a in SLOT:
    row(f"j2a_r5_slotwrap_{T}_{n.strip('_')}", "", [chk(f"{T}.{n}", f"{T}.{n}({a})")], xfail=SLOT_XFAIL)
# its method_descriptor siblings (dunders CPython defines as methods) carry the "doesn't apply" text: match
row("j2a_r5_slotwrap_md_siblings", "",
    [chk(f"{T}.{n}", f"{T}.{n}({a})") for T, n, a in [("float", "__format__", "5, ''"), ("float", "__round__", "5"),
                                                       ("float", "__getnewargs__", "5"), ("int", "__format__", "2.5, ''"),
                                                       ("float", "__trunc__", "5")]])

for r in rows:  # every row executes here first: a top-level error is a generator bug
    ns = {}
    exec(r["_setup"], ns)
    eval(r["expr"], ns)
out = HERE / "corpus.d" / "j2a_r5.json"
out.write_text(json.dumps(rows, indent=1, ensure_ascii=True) + "\n", encoding="utf-8")
print(f"wrote {len(rows)} rows to {out} ({sum(1 for r in rows if '_xfail' in r)} _xfail)")
