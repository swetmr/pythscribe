"""Generate corpus.d/j2a_r3.json -- J2a round 3: THE exhaustive differential over the two models.

Round 3 builds two models once and checks them against CPython 3.14.7 exhaustively (owner decision
2026-11-03, after two review rounds found new blockers on the same surface):

(A) THE builtin type attribute table -- generated from CPython introspection by
    scripts/gen_type_attr_table.py into runtime/src/runtime.js (the runtime reads it; this generator
    parses the SAME committed block and refuses a stale one). For EVERY (type, public name) pair one
    row checks the kind-relevant behaviour: callable, identity of two lookups, equality of two lookups,
    presence in dir(T), hasattr, getattr with a default, the instance read; for a subclassable type also
    the subclass inheritance (identity, or the classmethod's subclass binding), the super() lookup, the
    MRO with a mixin that defines the same name after the builtin (the builtin wins) and before it (the
    mixin wins), and for a data descriptor `T.n.__get__(SD(v))` on a subclass whose class attribute
    shadows the name (the builtin storage, never the shadow).
(B) THE conversion protocols -- one row per (base, protocol configuration): a class over object / int /
    float / complex / str defining a mix of `__float__` / `__index__` / `__complex__` (callable, returning
    a good / bad / subclass value, set to None, raising), run through every entry point: float(),
    float.from_number, math.fsum, complex() (one and two arguments), complex.from_number,
    hex() / a str subscript (PyNumber_Index; `operator.index` is not shipped), int(), and the repetition count (list / str, both operand orders).
(C) every Codex round-1 and round-2 witness of J2a as a named row (j2a_r3_w_r1_* / j2a_r3_w_r2_*).

Each check is probed on its own (one exception never hides the others). Every row executes here first
under the pinned oracle; run.mjs compares the shipped compile path, and the inline `pyths run` path is
driven by tests/differential/j2a_551_595_control.mjs's live arm.

    python3.14 tests/differential/gen_j2a_r3_spots.py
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
    sys.exit("[gen_j2a_r3] runtime.js's attribute table is stale vs CPython: run scripts/gen_type_attr_table.py")

PROBE = (
    "import math\n"
    "def _probe(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "def _rep(f):\n"
    "    try:\n"
    "        r = f()\n"
    "        return type(r).__name__ + ' ' + str(len(r))\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "def _mx(self, *a):\n"
    "    return 'mixin'\n"
)

rows = []

# ---- (A) the attribute table -----------------------------------------------------------------------
VAL = {"str": "'ab'", "bytes": "b'ab'", "bytearray": "bytearray(b'ab')", "int": "5", "float": "2.5",
       "bool": "True", "list": "[1]", "tuple": "(1,)", "dict": "{1: 2}", "set": "{1}",
       "frozenset": "frozenset({1})", "complex": "(1+2j)", "range": "range(1, 5, 2)", "object": "object()"}
NOSUB = {"bool", "range"}
# complex's data names are its representation's storage attributes: a class attribute of that name on
# a complex subclass (a mixin before complex, or a shadowing body) is the documented loud refusal
# (known-limitations, pythscribe #609) -- those two forms are pinned `_xfail` rows, not mixed in.
STORAGE = {("complex", "real"), ("complex", "imag")}
# a representative call of each classmethod / staticmethod (its result's type shows the binding class)
CALL = {("float", "fromhex"): "('0x1p0')", ("float", "from_number"): "(2)",
        ("bytes", "fromhex"): "('41')", ("bytearray", "fromhex"): "('41')",
        ("int", "from_bytes"): "(b'\\x01', 'big')", ("bool", "from_bytes"): "(b'\\x01', 'big')",
        ("complex", "from_number"): "(2)", ("dict", "fromkeys"): "('ab')",
        ("str", "maketrans"): "('a', 'b')", ("bytes", "maketrans"): "(b'a', b'b')",
        ("bytearray", "maketrans"): "(b'a', b'b')"}
DATA = ("gs", "mb")


def chk(label, expr):
    return f"({label!r}, _probe(lambda: {expr}))"


for t, names in TABLE.items():
    if not names:
        continue
    v = VAL[t]
    setup = PROBE
    if t not in NOSUB:
        mix = "".join(f"    {n} = _mx\n" for n in names if (t, n) not in STORAGE)
        setup += (f"class S({t}): pass\n"
                  f"class M:\n{mix}"
                  f"class KM({t}, M): pass\n"
                  f"class MK(M, {t}): pass\n")
    for n, (kind, _owner) in names.items():
        a = f"getattr({t}, {n!r})"
        cs = [chk("callable", f"callable({a})"),
              chk("is", f"{a} is {a}"),
              chk("attr_is", f"{t}.{n} is {t}.{n}"),
              chk("attr_eq", f"{t}.{n} == {t}.{n}"),
              chk("eq", f"{a} == {a}"),
              chk("dir", f"{n!r} in dir({t})"),
              chk("hasattr", f"hasattr({t}, {n!r})"),
              chk("getattr_dflt", f"getattr({t}, {n!r}, 'zz') != 'zz'"),
              chk("inst_hasattr", f"hasattr({v}, {n!r})"),
              chk("inst_callable", f"callable(getattr({v}, {n!r}))"),
              chk("inst_dir", f"{n!r} in dir({v})")]
        if kind in DATA:
            cs.append(chk("inst_value", f"getattr({v}, {n!r})"))
            cs.append(chk("get", f"{a}.__get__({v})"))
            cs.append(chk("get_none", f"{a}.__get__(None, {t}) is {a}"))
        if (t, n) in CALL:
            c = CALL[(t, n)]
            cs.append(chk("call", f"(lambda r: (type(r).__name__, r))({a}{c})"))
            cs.append(chk("attr_call", f"(lambda r: (type(r).__name__, r))({t}.{n}{c})"))
            cs.append(chk("inst_call", f"(lambda r: (type(r).__name__, r))(getattr({v}, {n!r}){c})"))
        row_setup = setup
        if t not in NOSUB:
            sv = f"S({v})"
            sa = f"getattr(S, {n!r})"
            cs += [chk("sub_hasattr", f"hasattr(S, {n!r})"),
                   chk("sub_dir", f"{n!r} in dir(S)"),
                   chk("sub_inst_callable", f"callable(getattr({sv}, {n!r}))"),
                   chk("super_callable", f"callable(super(S, {sv}).{n})"),
                   chk("km_inst_callable", f"callable(getattr(KM({v}), {n!r}))")]
            if (t, n) not in STORAGE:
                cs += [chk("mk_mixin_wins", f"getattr(MK({v}), {n!r})()"),
                       chk("mk_cls_mixin_wins", f"getattr(MK, {n!r}) is M.{n}")]
            if kind in ("cm", "sm"):
                c = CALL[(t, n)]
                cs += [chk("sub_attr_call", f"(lambda r: (type(r).__name__, r))(S.{n}{c})"),
                       chk("sub_inst_attr_call", f"(lambda r: (type(r).__name__, r))({sv}.{n}{c})"),
                       chk("km_attr_call", f"(lambda r: (type(r).__name__, r))(KM.{n}{c})")]
            if kind != "cm":
                cs.append(chk("sub_attr_is", f"S.{n} is {t}.{n}"))
            if kind == "cm":
                c = CALL[(t, n)]
                cs += [chk("sub_call", f"(lambda r: (type(r).__name__, r))({sa}{c})"),
                       chk("sub_eq", f"{sa} == {sa}"),
                       chk("sub_ne_base", f"{sa} == {a}"),
                       chk("super_call", f"(lambda r: (type(r).__name__, r))(super(S, {sv}).{n}{c})"),
                       chk("km_call", f"(lambda r: (type(r).__name__, r))(getattr(KM, {n!r}){c})")]
            else:
                cs += [chk("sub_is", f"{sa} is {a}"),
                       chk("km_is", f"getattr(KM, {n!r}) is {a}")]
            if kind == "sm":
                c = CALL[(t, n)]
                cs.append(chk("super_call", f"super(S, {sv}).{n}{c}"))
            if kind in DATA and (t, n) in STORAGE:
                why = "loud refusal: a class attribute named %s on a complex subclass (storage name, pythscribe #609)" % n
                cs += [chk("sub_value", f"getattr({sv}, {n!r})"),
                       chk("super_value", f"super(S, {sv}).{n}"),
                       chk("km_value", f"getattr(KM({v}), {n!r})")]
                rows.append({"id": f"j2a_r3_attr_{t}_{n}_shadow", "_xfail": why,
                             "_setup": setup + f"class SD({t}):\n    {n} = 99\n",
                             "expr": "[" + chk("shadow_read", f"SD({v}).{n}") + ", "
                             + chk("get_on_shadow_sub", f"{a}.__get__(SD({v}))") + "]"})
                rows.append({"id": f"j2a_r3_attr_{t}_{n}_mixin_first", "_xfail": why,
                             "_setup": setup + f"class M2:\n    {n} = 'mixin'\nclass MK2(M2, {t}): pass\n",
                             "expr": chk("mk_value", f"MK2({v}).{n}")})
            elif kind in DATA:
                row_setup = setup + f"class SD({t}):\n    {n} = 99\n"
                cs += [chk("sub_value", f"getattr({sv}, {n!r})"),
                       chk("super_value", f"super(S, {sv}).{n}"),
                       chk("km_value", f"getattr(KM({v}), {n!r})"),
                       chk("shadow_read", f"SD({v}).{n}"),
                       chk("get_on_shadow_sub", f"{a}.__get__(SD({v}))")]
        rows.append({"id": f"j2a_r3_attr_{t}_{n}", "_setup": row_setup, "expr": "[" + ", ".join(cs) + "]"})

# ---- (B) the conversion protocols ------------------------------------------------------------------
HELPERS = ("class FSUB(float): pass\n"
           "class ISUB(int): pass\n"
           "class CSUB(complex): pass\n")
CONFIGS = {
    "none": "    pass\n",
    "f_float": "    def __float__(self): return 2.5\n",
    "f_int": "    def __float__(self): return 3\n",
    "f_fsub": "    def __float__(self): return FSUB(7.5)\n",
    "f_none": "    __float__ = None\n",
    "f_none_idx": "    __float__ = None\n    def __index__(self): return 7\n",
    "f_raise": "    def __float__(self): raise ValueError('boom')\n",
    "f_idx": "    def __float__(self): return 2.5\n    def __index__(self): return 7\n",
    "i_int": "    def __index__(self): return 7\n",
    "i_bool": "    def __index__(self): return True\n",
    "i_isub": "    def __index__(self): return ISUB(4)\n",
    "i_float": "    def __index__(self): return 3.5\n",
    "i_none": "    __index__ = None\n",
    "i_big": "    def __index__(self): return 2 ** 63 - 1\n",
    "i_huge": "    def __index__(self): return 2 ** 64\n",
    "c_ok": "    def __complex__(self): return 1+2j\n",
    "c_csub": "    def __complex__(self): return CSUB(3+4j)\n",
    "c_bad": "    def __complex__(self): return 3\n",
    "c_none": "    __complex__ = None\n    def __float__(self): return 2.5\n",
    "c_float": "    def __complex__(self): return 5j\n    def __float__(self): return 2.5\n",
}
BASES = {"object": "X()", "int": "X(5)", "float": "X(1.5)", "complex": "X(1+1j)", "str": "X('3')"}
ENTRIES = [
    ("float", "float(x)"),
    ("float_from_number", "float.from_number(x)"),
    ("fsum", "math.fsum([x])"),
    ("complex", "complex(x)"),
    ("complex_from_number", "complex.from_number(x)"),
    ("complex_real2", "complex(x, 1)"),
    ("complex_imag2", "complex(1, x)"),
    ("hex", "hex(x)"),
    ("subscript", "'abcdefghij'[x]"),
    ("int", "int(x)"),
]
REPS = [("rep_list", "[1] * x"), ("rep_list_r", "x * [1]"), ("rep_str", "'ab' * x"), ("rep_str1", "'x' * x")]
for base, mk in BASES.items():
    for cname, body in CONFIGS.items():
        setup = PROBE + HELPERS + f"class X({base}):\n{body}" + f"x = {mk}\n"
        cs = [chk(lbl, e) for lbl, e in ENTRIES]
        cs += [f"({lbl!r}, _rep(lambda: {e}))" for lbl, e in REPS]
        rows.append({"id": f"j2a_r3_conv_{base}_{cname}", "_setup": setup, "expr": "[" + ", ".join(cs) + "]"})

# the repetition count on every sequence kind, in place too (the complex / float subclass with __index__)
REPX = PROBE + ("class CI(complex):\n    def __index__(self): return 2\n"
                "class FI(float):\n    def __index__(self): return 2\n"
                "class N:\n    def __index__(self): return 2 ** 63 - 1\n")
for k, (lbl, e) in enumerate([("list", "[1] * CI(0)"), ("list_r", "CI(0) * [1]"), ("tuple", "(1,) * FI(0.5)"),
                              ("str_r", "FI(0.5) * 'ab'"), ("bytes", "b'ab' * CI(0)"), ("bytearray", "bytearray(b'a') * FI(1.0)"),
                              ("ssize_list", "_rep(lambda: [1] * N())"), ("ssize_str", "_rep(lambda: 'x' * N())"),
                              ("ssize_str2", "_rep(lambda: 'xy' * N())"), ("ssize_bytes", "_rep(lambda: b'x' * N())"),
                              ("ssize_bytes2", "_rep(lambda: b'xy' * N())")]):
    rows.append({"id": f"j2a_r3_rep_{lbl}", "_setup": REPX, "expr": f"_probe(lambda: {e})"})
for lbl, init in (("list", "[1]"), ("bytearray", "bytearray(b'a')")):
    rows.append({"id": f"j2a_r3_rep_imul_{lbl}", "_setup": REPX + f"y = {init}\n"
                 "def _imul():\n    global y\n    y *= CI(0)\n    return y\n", "expr": "(_probe(_imul), y)"})

# ---- (C) the Codex round-1 / round-2 witnesses, by name ---------------------------------------------
W = PROBE + "class F(float): pass\nclass C(complex): pass\nclass S(str): pass\n"
WIT = {
    # round 1 (j2a_codex_r1.md)
    "r1_01_fsum_float_dunder": ("class X:\n    def __float__(self): return 2.5\n", "math.fsum([X()])"),
    "r1_01b_fsum_str": ("", "math.fsum(['a'])"),
    "r1_02_fsum_gen_open": ("g = (x for x in [1e308, 1e308, 7])\n", "(_probe(lambda: math.fsum(g)), next(g, 'done'))"),
    "r1_03_fromhex_long_fraction": ("", "float.fromhex('0x0.' + '0' * 2500000 + '1p10000004')"),
    "r1_04_from_number_float_int": ("class X:\n    def __float__(self): return 3\n", "float.from_number(X())"),
    "r1_04b_from_number_index_float": ("class X:\n    def __index__(self): return 3.5\n", "float.from_number(X())"),
    "r1_05_from_number_int_sub": ("class I(int):\n    def __float__(self): return 42.0\n", "float.from_number(I(7))"),
    "r1_06_data_not_callable": ("", "(callable(range.start), callable(complex.real), callable(complex.imag))"),
    "r1_07_mixin_fromhex": ("class M:\n    def fromhex(self, s): return 99\nclass FM(float, M): pass\n",
                            "(lambda r: (type(r).__name__, r))(getattr(FM(0), 'fromhex')('0x1p0'))"),
    "r1_08_fromhex_classmethod": ("", "(hasattr(0.0, 'fromhex'), float.fromhex is float.fromhex)"),
    "r1_09_complex_sub_from_number": ("", "hasattr(C, 'from_number')"),
    "r1_10_bytes_hex_identity": ("", "bytes.hex is bytes.hex"),
    "r1_s1_bytearray_2_27": ("", "len(bytearray(b'x') * (2 ** 27))"),
    "r1_s2_index_count": ("class N:\n    def __index__(self): return 2\n", "([1] * N(), N() * [1])"),
    "r1_s3_fromhex_str_sub": ("", "float.fromhex(S('1'))"),
    # round 2 (j2a_codex_r2.md)
    "r2_01_float_none_no_index_fallback": ("class X:\n    __float__ = None\n    def __index__(self): return 7\n",
                                           "(_probe(lambda: float.from_number(X())), _probe(lambda: math.fsum([X()])))"),
    "r2_02_complex_from_number_str_sub": ("class S2(str):\n    def __float__(self): return 7.0\n", "complex.from_number(S2('3'))"),
    "r2_03_complex_float_sub_result": ("class X:\n    def __float__(self): return F(7)\n", "complex.from_number(X())"),
    "r2_04_data_descr_storage": ("class F2(float):\n    real = 99\n", "float.real.__get__(F2(2))"),
    "r2_05_bytes_fromhex_eq": ("", "bytes.fromhex == bytes.fromhex"),
    "r2_06_dir_classmethods": ("", "(hasattr(float, 'fromhex'), 'fromhex' in dir(float), 'from_number' in dir(float))"),
    "r2_07_super_fromhex": ("", "(lambda r: (type(r).__name__, r))(super(F, F(0)).fromhex('1'))"),
    "r2_s1_complex_sub_count": ("class C2(complex):\n    def __index__(self): return 2\n", "([1] * C2(0), C2(0) * [1])"),
    "r2_s2_ssize_memoryerror": ("class N:\n    def __index__(self): return 2 ** 63 - 1\n", "_rep(lambda: 'x' * N())"),
}
for rid, (s, e) in WIT.items():
    rows.append({"id": f"j2a_r3_w_{rid}", "_setup": W + s, "expr": f"_probe(lambda: {e})"})

ns = None
for r in rows:  # every row executes here first: a top-level error is a generator bug
    ns = {}
    exec(r["_setup"], ns)
    eval(r["expr"], ns)
out = HERE / "corpus.d" / "j2a_r3.json"
out.write_text(json.dumps(rows, indent=1, ensure_ascii=True) + "\n", encoding="utf-8")
print(f"wrote {len(rows)} rows to {out}")
