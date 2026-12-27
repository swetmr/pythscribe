"""Generate corpus.d/j2a_r4.json -- J2a round 4: the descriptor protocol per KIND, identity, NaN sign,
the math-argument authority, dir() of a value, and every Codex round-3 witness.

Round 4 (Codex r3: 7 BLOCKERs, 1 SHOULD-FIX, 2 NITs; owner decision 2026-11-04: PythScribe matches
CPython's object IDENTITY for these values too). Every group is GENERATED from a model, never hand-picked:

(A) THE descriptor protocol, per table kind (scripts/gen_type_attr_table.py's committed block, parsed
    here and refused when stale). For EVERY (type, public name) pair, the kind's whole protocol:
      * md (method_descriptor): `__get__` present, `__objclass__`, `__name__` / `__qualname__`,
        `__get__(None, T)` is the descriptor, `T.n is T.n`, binding via `__get__(v)` (its `__self__`,
        equality of two bindings), the receiver check ("doesn't apply"), and -- for a subclassable
        type -- assignment into a user class body read through an instance (`h = bytes.hex`), the
        subclass-instance binding through `__get__`, and `S.n is T.n`;
      * cm (classmethod): equality of reads through the class, an instance, a subclass, a subclass
        instance and `super()` (two super objects), `__self__` of each, the class each call builds,
        and a class-body alias;
      * sm (staticmethod): the one function through the class, an instance, a subclass instance,
        `super()` and a class body;
      * gs / mb (getset / member descriptor): `__get__` / `__set__` / `__delete__` present,
        `__objclass__` / `__name__` / `__qualname__`, not callable, `__get__(v)`, `__get__(None, T)`,
        the readonly `__set__` / `__delete__` texts, the receiver check, and a class-body alias read
        through an instance (`r = float.real`) and through the class.
(B) identity: every conversion path where CPython returns the argument itself for an exact object
    (float(), float.from_number, complex(), complex.from_number, int(), the data descriptors, the
    unbound numeric methods, `+f`, the `__float__` / `__complex__` / `__index__` / `__int__` exact
    results), each with its non-exact twin (a subclass instance gives a new exact object).
(C) NaN sign: every float parse (float() of str / bytes / a str subclass, float.fromhex, complex() of
    a str, json.loads) on every spelling, read through math.copysign.
(D) THE math-argument authority: every math / cmath function and the random distributions that
    convert a C double, over the protocol argument kinds (`__float__`, `__index__`, `__float__ = None`,
    a bad `__float__` result, a float subclass with an override, a str, None, an int past the double
    range, bool). Rows whose only divergence is the host Math.* value / domain of the P6 functions
    (not correctly rounded, TRUST) are pinned `_xfail`, never mixed in.
(E) dir() of every builtin value shape, and of the struct sequence sys.int_info.
(F) every Codex round-3 witness by name (j2a_r4_w_*).

Each check is probed on its own (one exception never hides the others). Every row executes here first
under the pinned oracle; run.mjs compares the shipped compile path, and the inline `pyths run` path is
driven by tests/differential/j2a_551_595_control.mjs's live arm.

    python3.14 tests/differential/gen_j2a_r4_spots.py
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
    sys.exit("[gen_j2a_r4] runtime.js's attribute table is stale vs CPython: run scripts/gen_type_attr_table.py")

PROBE = (
    "import math\n"
    "def _probe(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
)

rows = []


def chk(label, expr):
    return f"({label!r}, _probe(lambda: {expr}))"


def row(rid, setup, checks, xfail=None):
    r = {"id": rid, "_setup": PROBE + setup, "expr": "[" + ", ".join(checks) + "]"}
    if xfail:
        r = {"id": rid, "_xfail": xfail, "_setup": r["_setup"], "expr": r["expr"]}
    rows.append(r)


VAL = {"str": "'ab'", "bytes": "b'ab'", "bytearray": "bytearray(b'ab')", "int": "5", "float": "2.5",
       "bool": "True", "list": "[1]", "tuple": "(1,)", "dict": "{1: 2}", "set": "{1}",
       "frozenset": "frozenset({1})", "complex": "(1+2j)", "range": "range(1, 5, 2)"}
NOSUB = {"bool", "range"}
CALL = {("float", "fromhex"): "('0x1p0')", ("float", "from_number"): "(2)",
        ("bytes", "fromhex"): "('41')", ("bytearray", "fromhex"): "('41')",
        ("int", "from_bytes"): "(b'\\x01', 'big')", ("bool", "from_bytes"): "(b'\\x01', 'big')",
        ("complex", "from_number"): "(2)", ("dict", "fromkeys"): "('ab')",
        ("str", "maketrans"): "('a', 'b')", ("bytes", "maketrans"): "(b'a', b'b')",
        ("bytearray", "maketrans"): "(b'a', b'b')"}
# complex's data names are its representation's storage attributes: a class attribute of that name on
# a complex subclass is the documented loud refusal (known-limitations, pythscribe #609), so the
# class-body alias of complex.real / complex.imag is not generated (j2a_r3 pins those forms).
STORAGE = {("complex", "real"), ("complex", "imag")}

# ---- (A) the descriptor protocol per kind -----------------------------------------------------------
for T, names in TABLE.items():
    if T == "object":
        continue
    v = VAL[T]
    sub = T not in NOSUB
    for n, (kind, owner) in names.items():
        d = f"{T}.{n}"
        setup = f"v = {v}\n"
        if sub:
            setup += f"class S({T}): pass\nsv = S({v})\nsv2 = S({v})\n"
        c = []
        if kind == "md":
            c += [chk("has_get", f"hasattr({d}, '__get__')"),
                  chk("objclass", f"{d}.__objclass__ is {owner}"),
                  chk("names", f"({d}.__name__, {d}.__qualname__)"),
                  chk("get_none", f"{d}.__get__(None, {T}) is {d}"),
                  chk("same", f"{d} is {d}"),
                  chk("callable", f"callable({d})"),
                  chk("bind_self", f"{d}.__get__(v).__self__ is v"),
                  chk("bind_eq", f"{d}.__get__(v) == {d}.__get__(v)"),
                  chk("bad_recv", f"{d}.__get__(object())")]
            if sub:
                setup += f"class B({T}):\n    al = {d}\nbv = B({v})\n"
                c += [chk("sub_same", f"S.{n} is {d}"),
                      chk("sub_bind_self", f"{d}.__get__(sv).__self__ is sv"),
                      chk("super_self", f"super(S, sv).{n}.__self__ is sv"),
                      chk("super_eq", f"super(S, sv).{n} == super(S, sv).{n}"),
                      chk("super_callable", f"callable(super(S, sv).{n})"),
                      chk("body_cls", f"B.al is {d}"),
                      chk("body_inst_self", f"bv.al.__self__ is bv"),
                      chk("body_inst_callable", "callable(bv.al)")]
        elif kind in ("cm", "sm"):
            call = CALL[(T, n)]
            c += [chk("cls_eq", f"{d} == {d}"),
                  chk("cls_is", f"{d} is {d}"),
                  chk("inst_eq", f"{d} == v.{n}"),
                  chk("cls_call", f"type({d}{call}).__name__"),
                  chk("inst_call", f"type(v.{n}{call}).__name__")]
            if kind == "cm":
                c += [chk("cls_self", f"{d}.__self__ is {T}"), chk("inst_self", f"v.{n}.__self__ is {T}")]
            if sub:
                setup += f"class B({T}):\n    al = {d}\nbv = B({v})\n"
                c += [chk("sub_eq_inst", f"S.{n} == sv.{n}"),
                      chk("sub_eq_base", f"S.{n} == {d}"),
                      chk("sub_call", f"type(S.{n}{call}).__name__"),
                      chk("sub_inst_call", f"type(sv.{n}{call}).__name__"),
                      chk("super_eq", f"super(S, sv).{n} == super(S, sv2).{n}"),
                      chk("super_eq_inst", f"super(S, sv).{n} == sv.{n}"),
                      chk("super_call", f"type(super(S, sv).{n}{call}).__name__"),
                      chk("super_cls_call", f"type(super(S, S).{n}{call}).__name__"),
                      chk("body_cls_call", f"type(B.al{call}).__name__"),
                      chk("body_inst_call", f"type(bv.al{call}).__name__"),
                      chk("body_eq", f"B.al == {d}")]
                if kind == "cm":
                    c += [chk("sub_self", f"S.{n}.__self__ is S"),
                          chk("sub_inst_self", f"sv.{n}.__self__ is S"),
                          chk("super_self", f"super(S, sv).{n}.__self__ is S")]
                else:
                    c += [chk("sub_inst_is", f"sv.{n} is {d}"), chk("super_is", f"super(S, sv).{n} is {d}")]
        else:  # gs / mb
            c += [chk("has_get_set_del", f"(hasattr({d}, '__get__'), hasattr({d}, '__set__'), hasattr({d}, '__delete__'))"),
                  chk("objclass", f"{d}.__objclass__ is {owner}"),
                  chk("names", f"({d}.__name__, {d}.__qualname__)"),
                  chk("callable", f"callable({d})"),
                  chk("same", f"{d} is {d}"),
                  chk("get", f"{d}.__get__(v)"),
                  chk("get_none", f"{d}.__get__(None, {T}) is {d}"),
                  chk("set", f"{d}.__set__(v, 2)"),
                  chk("delete", f"{d}.__delete__(v)"),
                  chk("set_bad_recv", f"{d}.__set__(object(), 2)"),
                  chk("get_bad_recv", f"{d}.__get__(object())")]
            if sub and (T, n) not in STORAGE:
                setup += f"class B({T}):\n    al = {d}\nbv = B({v})\n"
                c += [chk("body_inst", f"bv.al"), chk("body_cls", f"B.al is {d}"),
                      chk("sub_get", f"{d}.__get__(sv)")]
        row(f"j2a_r4_descr_{T}_{n}", setup, c)

# ---- (B) identity -----------------------------------------------------------------------------------
ID_SETUP = (
    "f = 1.0\ng = 2.5\nz = 1j\nw = 3+4j\nn = 10**30\n"
    "class FS(float): pass\n"
    "class CS(complex): pass\n"
    "class IS(int): pass\n"
    "class FF:\n    def __float__(self): return f\n"
    "class FR:\n    def __float__(self): return FS(3.0)\n"
    "class CC:\n    def __complex__(self): return z\n"
    "class II:\n    def __index__(self): return n\n"
    "class IN:\n    def __int__(self): return n\n"
)
ID = {
    "float_exact": "(float(f) is f, float(g) is g)",
    "float_slot_exact_result": "float(FF()) is f",
    "float_slot_sub_result": "(type(float(FR())).__name__, float(FR()))",
    "float_sub_arg": "(type(float(FS(2.0))).__name__, float(FS(2.0)))",
    "float_from_number_exact": "(float.from_number(f) is f, float.from_number(g) is g)",
    "float_from_number_slot": "float.from_number(FF()) is f",
    "float_from_number_sub": "type(float.from_number(FS(2.0))).__name__",
    "float_from_number_subclass_cls": "type(FS.from_number(f)).__name__",
    "complex_from_number_exact": "(complex.from_number(z) is z, complex.from_number(w) is w)",
    "complex_from_number_slot": "complex.from_number(CC()) is z",
    "complex_from_number_sub": "type(complex.from_number(CS(1, 2))).__name__",
    "complex_exact": "(complex(z) is z, complex(w) is w)",
    "complex_slot": "complex(CC()) is z",
    "complex_sub_arg": "type(complex(CS(1, 2))).__name__",
    "complex_two_args": "complex(z, 0) is z",
    "int_exact": "(int(n) is n, int(II()) is n, int(IN()) is n)",
    "int_sub": "type(int(IS(4))).__name__",
    "float_real_get": "(float.real.__get__(f) is f, float.real.__get__(g) is g, f.real is f, g.real is g)",
    "float_real_get_sub": "type(float.real.__get__(FS(3.0))).__name__",
    "int_real_get": "(int.real.__get__(n) is n, int.numerator.__get__(n) is n, n.real is n, n.numerator is n)",
    "int_real_get_sub": "type(int.numerator.__get__(IS(4))).__name__",
    "float_conjugate": "(f.conjugate() is f, float.conjugate(f) is f, g.conjugate() is g)",
    "int_conjugate": "(n.conjugate() is n, int.conjugate(n) is n, True.conjugate(), (5).conjugate())",
    "complex_conjugate": "(z.conjugate() is z, z.conjugate())",
    "float_pos": "(+f is f, +g is g)",
    "fsum_single": "math.fsum([f]) is f",
    "index_hex": "hex(II())",
}
for rid, e in ID.items():
    row(f"j2a_r4_id_{rid}", ID_SETUP, [chk(rid, e)])

# ---- (C) NaN sign ------------------------------------------------------------------------------------
NAN_SETUP = "import json\nfrom decimal import Decimal\nsg = lambda x: math.copysign(1, x)\nclass SS(str): pass\n"
for sp in ["nan", "-nan", "+nan", "-NaN", " -nan\n", "NAN", "-inf", "inf"]:
    c = [chk("float", f"sg(float({sp!r}))"), chk("fromhex", f"sg(float.fromhex({sp!r}))"),
         chk("bytes", f"sg(float({sp!r}.encode()))"), chk("str_sub", f"sg(float(SS({sp!r})))"),
         chk("complex_real", f"sg(complex({sp!r}).real)")]
    if not sp.startswith(" "):
        c.append(chk("complex_imag", f"sg(complex({sp!r} + 'j').imag)"))
    row(f"j2a_r4_nan_{sp.strip().replace('-', 'm').replace('+', 'p')}_{len(sp)}", NAN_SETUP, c)
row("j2a_r4_nan_ops", NAN_SETUP, [chk("neg", "(sg(-float('nan')), sg(-(-float('nan'))), sg(abs(float('-nan'))))"),
                                  chk("json", "(json.dumps(float('-nan')), sg(json.loads('NaN')))"),
                                  chk("repr", "(repr(float('-nan')), str(float('-nan')))"),
                                  chk("from_number", "sg(float.from_number(float('-nan')))"),
                                  chk("decimal", "(sg(float(Decimal('-nan'))), sg(float(Decimal('-NaN123'))), sg(float(Decimal('nan'))))"),
                                  chk("copysign", "(sg(math.copysign(float('nan'), -1)), math.isnan(float('-nan')))")])

# ---- (D) the math-argument authority ------------------------------------------------------------------
ARG_SETUP = (
    "import cmath, random\n"
    "class X:\n    __float__ = lambda s: 2.5\n"
    "class XQ:\n    __float__ = lambda s: 0.25\n"
    "class XI:\n    __index__ = lambda s: 3\n"
    "class XN:\n    __float__ = None\n"
    "class XB:\n    __float__ = lambda s: 'a'\n"
    "class XC:\n    __complex__ = lambda s: 1j\n"
    "class SF(float):\n    def __float__(s): return 99.0\n"
    "class Fl:\n    def __floor__(s): return 'F'\n    def __ceil__(s): return 'C'\n    def __trunc__(s): return 'T'\n"
)
ARGS = [("X", "X()"), ("XI", "XI()"), ("XN", "XN()"), ("XB", "XB()"), ("SF", "SF(0.5)"), ("str", "'4'"),
        ("None", "None"), ("big", "10**400"), ("bool", "True")]
ONE = ["fabs", "sqrt", "exp", "expm1", "log1p", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos",
       "atan", "sinh", "cosh", "tanh", "asinh", "acosh", "atanh", "degrees", "radians", "isfinite", "isinf",
       "isnan", "ceil", "floor", "trunc"]
TWO = ["atan2", "copysign", "fmod", "pow", "hypot", "isclose", "log"]
# the P6 host routines (expm1 log1p sinh cosh tanh asinh acosh atanh, hypot: host Math.*, not correctly
# rounded, TRUST) diverge in VALUE or DOMAIN on a few arguments; those exact cells are pinned, not mixed in
HOST = {("acosh", "XI"): "host Math.acosh value (1 ulp; P6 routine, TRUST: not correctly rounded)",
        ("acosh", "SF"): "acosh has no domain guard (nan, CPython ValueError): P6 host routine, backlog",
        ("atanh", "X"): "atanh has no domain guard (nan, CPython ValueError): P6 host routine, backlog",
        ("atanh", "XI"): "atanh has no domain guard (nan, CPython ValueError): P6 host routine, backlog",
        ("atanh", "bool"): "atanh(1.0) has no domain guard (inf, CPython ValueError): P6 host routine, backlog"}
# (lincint: `math.hypot` is a port of CPython's `vector_norm` now; its two rows equal CPython and are unpinned)
for fn in ONE:
    for nm, a in ARGS:
        rid = f"j2a_r4_marg_{fn}_{nm}"
        row(rid, ARG_SETUP, [chk(f"{fn}({nm})", f"math.{fn}({a})")], xfail=HOST.get((fn, nm)))
for fn in TWO:
    for nm, a in ARGS:
        rid = f"j2a_r4_marg2_{fn}_{nm}"
        row(rid, ARG_SETUP, [chk(f"{fn}({nm}, 1.5)", f"math.{fn}({a}, 1.5)"), chk(f"{fn}(1.5, {nm})", f"math.{fn}(1.5, {a})")],
            xfail=HOST.get((fn, nm)))
row("j2a_r4_marg_round_dunders", ARG_SETUP, [chk("dunders", "(math.floor(Fl()), math.ceil(Fl()), math.trunc(Fl()))"),
                                             chk("trunc_missing", "math.trunc(X())"),
                                             chk("floor_float", "(math.floor(X()), math.ceil(XI()))")])
for nm, a in ARGS + [("XC", "XC()"), ("c", "1+1j"), ("f", "2.0")]:
    row(f"j2a_r4_carg_{nm}", ARG_SETUP, [chk("sqrt", f"cmath.sqrt({a})"), chk("phase", f"cmath.phase({a})"),
                                         chk("exp", f"cmath.exp({a})"), chk("polar", f"cmath.polar({a})")],
        xfail="host cmath.sqrt value of a complex (1 ulp; TRUST: not correctly rounded)" if nm == "c" else None)
row("j2a_r4_rarg", ARG_SETUP, [chk("expovariate", "random.Random(1).expovariate(XQ())"),
                               chk("vonmises", "random.Random(1).vonmisesvariate(XQ(), 1.0)"),
                               chk("lognormvariate_bad", "random.Random(1).lognormvariate('a', 1.0)")])
# a value that REACHES random's math-argument conversion (lognormvariate's exp(normalvariate(...))): an
# index-only object built by the user's own operators -- PyFloat_AsDouble takes its __index__
row("j2a_r4_rarg_index_only", ARG_SETUP + "class Q:\n    def __index__(s): return 3\n    def __radd__(s, o): return s\n"
    "class W:\n    def __rmul__(s, o): return Q()\n",
    [chk("lognormvariate_index", "random.Random(1).lognormvariate(0, W())")])

# ---- (E) dir() of a value -----------------------------------------------------------------------------
DIR_SETUP = "import sys\npub = lambda o: [n for n in dir(o) if not n.startswith('_')]\n"
for T, v in VAL.items():
    row(f"j2a_r4_dir_{T}", DIR_SETUP, [chk("dir", f"pub({v})"), chk("eq_type", f"pub({v}) == pub({T})")])
row("j2a_r4_dir_int_info", DIR_SETUP, [chk("fields", "pub(sys.int_info)"), chk("bits", "'bits_per_digit' in dir(sys.int_info)"),
                                       chk("n_fields", "(sys.int_info.n_fields, sys.int_info.n_sequence_fields, sys.int_info.n_unnamed_fields)")])

# ---- (F) every Codex round-3 witness ------------------------------------------------------------------
W = (
    "import sys\n"
    "class S(str):\n    __index__ = lambda self: 7\n"
    "class F(float): pass\n"
    "class B(bytes):\n    h = bytes.hex\n"
    "class X:\n    __float__ = lambda self: 2.5\n"
)
WIT = {
    "b1_int_str_sub_explicit_base": "int(S('101'), 2)",
    "b1_sibling_base0": "int(S('0b101'), 0)",
    "b1_sibling_no_base_index": "int(S('101'))",
    "b2_dir_struct_seq": "'bits_per_digit' in dir(sys.int_info)",
    "b3_classmethod_sub_instance": "F.fromhex == F(0).fromhex",
    "b3_classmethod_super": "super(F, F(0)).fromhex == super(F, F(0)).fromhex",
    "b4_method_descr_class_body": "B(b'A').h()",
    "b4_method_descr_get": "hasattr(bytes.hex, '__get__')",
    "b5_from_number_identity": "(lambda f, z: (float.from_number(f) is f, complex.from_number(z) is z))(1.0, 1j)",
    "b6_data_descr_identity": "(lambda f: float.real.__get__(f) is f)(1.0)",
    "b7_fromhex_neg_nan": "math.copysign(1, float.fromhex('-nan'))",
    "b7_sibling_float_neg_nan": "math.copysign(1, float('-nan'))",
    "sf_math_fabs_float_slot": "math.fabs(X())",
    "nit_rep_small_counts": "[s * k for s in ('ab', 'x', '') for k in (-1, 0, 1, 2, 3, True)]",
    # the one-check path's size bound (a safe-int count past the engine's string ceiling: MemoryError)
    "nit_rep_safe_int_past_cap": "_probe(lambda: len('ab' * 2 ** 40))",
    "nit_rep_safe_int_past_cap_r": "_probe(lambda: len(2 ** 40 * 'x'))",
}
for rid, e in WIT.items():
    row(f"j2a_r4_w_{rid}", W, [chk(rid, e)])

for r in rows:  # every row executes here first: a top-level error is a generator bug
    ns = {}
    exec(r["_setup"], ns)
    eval(r["expr"], ns)
out = HERE / "corpus.d" / "j2a_r4.json"
out.write_text(json.dumps(rows, indent=1, ensure_ascii=True) + "\n", encoding="utf-8")
print(f"wrote {len(rows)} rows to {out} ({sum(1 for r in rows if '_xfail' in r)} _xfail)")
