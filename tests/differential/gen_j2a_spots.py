"""Generate corpus.d/j2a_551_595.json -- CPython-pinned SPOTs + seeded PBT rows for J2a (#551, #595).

#551  math.fsum was a naive left-to-right sum (`fsum([0.1]*10)` -> 0.9999999999999999, CPython 1.0;
      `fsum([1e100, 1e-100, -1e100])` -> 0.0, CPython 1e-100: a SILENT wrong value). The runtime now ports
      CPython's math_fsum (Shewchuk partials, half-even across partials, the inf/nan/overflow rules).
      Rows: hand edges (cancellation, half-even ties, -0.0, ints past 2**53, inf/nan, "-inf + inf",
      "intermediate overflow") plus SEEDED PBT lists drawn to stress the partials (mixed exponents,
      exact cancellation pairs, near-ties); every row's value is pinned by the oracle.
#595  sequence repeat had no CPython size bound (`[1] * 2**62` -> RangeError after ~12 s, CPython
      MemoryError; `[] * 2**62` never returned, CPython []). The ONE rule `__repBound` (operators.js, and
      its inline mirror in pyths_codegen_js emit.rs) answers BEFORE allocating: empty / n <= 0 -> empty;
      len*n past ssize_t -> str/bytes OverflowError, list/tuple/bytearray MemoryError; past the engine
      ceiling -> MemoryError. Rows cover list/tuple/str/bytes/bytearray, both operand orders, `*=`, the
      astral (code-point length) str path, and the empty / non-positive counts.

Every row runs through the SHIPPED compile path in tests/differential/run.mjs; the paired negative control
is tests/differential/j2a_551_595_control.mjs (four runtime mutants, each must turn named rows RED).

#530 (added 2026-11-03): the builtin type objects' attribute surface -- corpus.d/j2a_530.json (see its section).

Run with the pinned oracle:  python3.14 tests/differential/gen_j2a_spots.py
"""
import json
import math
import pathlib
import random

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
    "inf = float('inf')\n"
    "nan = float('nan')\n"
    "big = 2 ** 62\n"
)

rows = []


def fsum_row(rid, lst_src):
    rows.append({"id": f"j2a_fsum_{rid}", "_setup": PROBE, "expr": f"_probe(lambda: math.fsum({lst_src}))"})


# ---- #551 hand edges ---------------------------------------------------------------------------
fsum_row("tenth_x10", "[0.1] * 10")                      # the issue's first witness
fsum_row("cancel_tiny", "[1e100, 1e-100, -1e100]")       # the issue's second witness
fsum_row("empty", "[]")
fsum_row("negzero", "[-0.0]")
fsum_row("negzero2", "[-0.0, -0.0]")
fsum_row("ints_past_2_53", "[1, 2 ** 53, 1]")
fsum_row("bigint_elem", "[10 ** 20, 1.5]")
fsum_row("bool_elems", "[True, True, 0.5]")
fsum_row("halfeven_up", "[1.0, 1e-16, 1e-16]")
fsum_row("halfeven_tie", "[2.0 ** 53, -0.5, -2.0 ** -54]")
fsum_row("halfeven_tie2", "[2.0 ** 53, 1.0, 2.0 ** -100]")
fsum_row("triple", "[1e16, 1.0, 1e-16]")
fsum_row("huge_cancel", "[1.7e308, 1.7e308, -1.7e308]")  # intermediate overflow
fsum_row("overflow", "[1e308, 1e308]")
fsum_row("inf_plus", "[inf, 1.0, -5.0]")
fsum_row("neg_inf", "[-inf, 1e308, 1e308]")
fsum_row("inf_minus_inf", "[inf, -inf]")
fsum_row("nan", "[nan, 1.0]")
fsum_row("nan_inf", "[inf, nan]")
fsum_row("gen_input", "(x / 10 for x in range(1, 11))")
fsum_row("float_str_err", "[1.0, 'a']")  # r2: fsum converts through THE PyFloat_AsDouble port (was a skip)
fsum_row("alternating", "[(-1.0) ** k / (k + 1) for k in range(200)]")
fsum_row("subnormal", "[5e-324, 5e-324, -5e-324, 2.2250738585072014e-308]")

# ---- #551 seeded PBT ---------------------------------------------------------------------------
rng = random.Random(0x551)


def draw():
    kind = rng.randrange(6)
    if kind == 0:   # mixed exponents
        return rng.uniform(-1, 1) * 10.0 ** rng.randint(-30, 30)
    if kind == 1:   # decimal-ish fractions (the 0.1 class)
        return rng.randint(-999, 999) / 10 ** rng.randint(1, 4)
    if kind == 2:   # wide exponents
        return math.ldexp(rng.uniform(0.5, 1.0) * rng.choice((-1, 1)), rng.randint(-1000, 1000))
    if kind == 3:   # integers, some past 2**53
        return rng.choice((rng.randint(-10 ** 6, 10 ** 6), rng.randint(2 ** 53, 2 ** 60)))
    if kind == 4:   # near-ties around 1
        return 1.0 + rng.choice((-1, 1)) * 2.0 ** -rng.randint(40, 60)
    return rng.choice((1e16, -1e16, 1.0, -1.0, 0.5, 1e-16))


for k in range(40):
    xs = [draw() for _ in range(rng.randint(2, 12))]
    if k % 3 == 0:  # exact cancellation pairs, shuffled
        xs += [-x for x in xs[: len(xs) // 2]]
        rng.shuffle(xs)
    fsum_row(f"pbt{k:02d}", "[" + ", ".join(repr(x) for x in xs) + "]")


# ---- #595 repeat bound -------------------------------------------------------------------------
def rep_row(rid, expr):
    rows.append({"id": f"j2a_rep_{rid}", "_setup": PROBE, "expr": f"_rep(lambda: {expr})"})


rep_row("list_big", "[1] * big")
rep_row("list_big_r", "big * [1, 2]")
rep_row("list_2_40", "[0] * 2 ** 40")
rep_row("list_ssize_max", "[1, 2, 3] * (2 ** 63 - 1)")
rep_row("tuple_big", "(1,) * big")
rep_row("str1_big", "'a' * big")
rep_row("str2_big", "'ab' * big")                 # OverflowError: repeated string is too long
rep_row("str_astral", "'\\U0001F600' * big")      # one code point: MemoryError (not the UTF-16 length 2)
rep_row("str_astral2", "'\\U0001F600x' * big")    # two code points: OverflowError
rep_row("bytes1_big", "b'a' * big")
rep_row("bytes2_big", "b'ab' * big")              # OverflowError: repeated bytes are too long
rep_row("bytearray_big", "bytearray(b'ab') * big")
rep_row("empty_list", "[] * big")
rep_row("empty_tuple", "() * big")
rep_row("empty_str", "'' * big")
rep_row("empty_bytes", "b'' * big")
rep_row("neg", "[1, 2] * -big")
rep_row("zero", "'xy' * 0")
rep_row("small_list", "[1, 2] * 3")
rep_row("small_str", "'xy' * 4")
rep_row("small_tuple", "3 * (1, 2)")
rep_row("bool_count", "[7] * True")
rows.append({"id": "j2a_rep_imul_list", "_setup": PROBE + "x = [1, 2]\n"
             "def _imul():\n    global x\n    x *= big\n    return x\n",
             "expr": "(_rep(_imul), x)"})
rows.append({"id": "j2a_rep_imul_bytearray", "_setup": PROBE + "y = bytearray(b'ab')\n"
             "def _imul():\n    global y\n    y *= big\n    return y\n",
             "expr": "(_rep(_imul), y)"})
rows.append({"id": "j2a_rep_imul_empty", "_setup": PROBE + "z = []\n"
             "def _imul():\n    global z\n    z *= big\n    return z\n",
             "expr": "(_rep(_imul), z)"})

# ---- round 2 (Codex r1): #551 the item conversion and the iterator protocol -------------------------
# fsum converts each item as CPython's PyFloat_AsDouble does (a float / float subclass: its value; else
# the TYPE's __float__, whose result must be a float; else __index__; else "must be real number"), and
# pulls the input with the iterator protocol so an error leaves a generator OPEN (`next(g)` still yields).
R2 = PROBE + (
    "class XF:\n    def __float__(self): return 2.5\n"
    "class XI:\n    def __float__(self): return 3\n"
    "class XIdx:\n    def __index__(self): return 7\n"
    "class XIdxF:\n    def __index__(self): return 3.5\n"
    "class XIdxBig:\n    def __index__(self): return 10 ** 400\n"
    "class XRaise:\n    def __float__(self): raise ValueError('boom')\n"
    "class FS(float):\n    def __float__(self): return 99.0\n"
    "class IS(int):\n    def __float__(self): return 42.0\n"
    "class It:\n    def __init__(self): self.i = 0\n    def __iter__(self): return self\n"
    "    def __next__(self):\n        self.i += 1\n        if self.i > 3: raise StopIteration\n        return self.i / 4\n"
)


def fsum2(rid, expr, setup=""):
    rows.append({"id": f"j2a_fsum_r2_{rid}", "_setup": R2 + setup, "expr": f"_probe(lambda: {expr})"})


fsum2("float_dunder", "math.fsum([XF()])")                       # Codex: pyths nan
fsum2("str_only", "math.fsum(['a'])")                            # Codex: pyths nan
fsum2("none", "math.fsum([1.0, None])")
fsum2("complex", "math.fsum([1j])")
fsum2("bytes", "math.fsum([b'1'])")
fsum2("float_returns_int", "math.fsum([XI()])")
fsum2("index_only", "math.fsum([XIdx(), 0.5])")
fsum2("index_returns_float", "math.fsum([XIdx(), XIdxF()])")
fsum2("index_big", "math.fsum([XIdxBig()])")
fsum2("float_dunder_raises", "math.fsum([1.0, XRaise()])")
fsum2("float_sub_value", "math.fsum([FS(1.5), 1.0])")             # PyFloat_Check: the value, not __float__
fsum2("int_sub_override", "math.fsum([IS(7)])")                  # an int subclass's own __float__
fsum2("bigint_overflow", "math.fsum([10 ** 400])")
fsum2("iter_protocol", "math.fsum(It())")
fsum2("not_iterable", "math.fsum(5)")
fsum2("gen_overflow_open", "(_probe(lambda: math.fsum(g)), next(g, 'done'))",
      "g = (x for x in [1e308, 1e308, 7])\n")                    # Codex: pyths 'done' (generator closed)
fsum2("gen_typeerror_open", "(_probe(lambda: math.fsum(g)), next(g, 'done'))",
      "g = (x for x in [1.0, 'a', 5])\n")
fsum2("gen_inf_nan_open", "(_probe(lambda: math.fsum(g)), next(g, 'done'))",
      "g = (x for x in [inf, -inf, 9])\n")

# ---- round 2 (Codex r1): #595 the count's index protocol and the bytearray ceiling ----------------
R2R = PROBE + (
    "class N:\n    def __index__(self): return 2\n"
    "class NBig:\n    def __index__(self): return 2 ** 62\n"
    "class NHuge:\n    def __index__(self): return 2 ** 64\n"
    "class NBad:\n    def __index__(self): return 2.0\n"
    "class NR:\n    def __index__(self): return 2\n    def __rmul__(self, o): return 'rmul'\n"
    "class S(str): pass\n"
)


def rep2(rid, expr, setup=""):
    rows.append({"id": f"j2a_rep_r2_{rid}", "_setup": R2R + setup, "expr": f"_probe(lambda: {expr})"})


rep2("bytearray_2_27", "len(bytearray(b'x') * (2 ** 27))")       # Codex: pyths MemoryError (list ceiling)
rep2("bytearray_2_27_r", "len((2 ** 27) * bytearray(b'y'))")
rep2("bytearray_big", "bytearray(b'ab') * big")                    # past ssize: MemoryError, never OverflowError
rep2("bytearray_content", "bytearray(b'ab') * 5")
rep2("list_index", "[1] * N()")                                  # Codex: pyths TypeError
rep2("list_index_r", "N() * [1]")
rep2("tuple_index", "(1, 2) * N()")
rep2("str_index", "'ab' * N()")
rep2("str_index_r", "N() * 'ab'")
rep2("bytes_index", "b'ab' * N()")
rep2("bytearray_index", "bytearray(b'ab') * N()")
rep2("strsub_index", "S('ab') * N()")
rep2("index_big", "_rep(lambda: [1] * NBig())")
rep2("index_huge", "[1] * NHuge()")
rep2("index_bad", "[1] * NBad()")
rep2("rmul_wins", "[1] * NR()")
rep2("float_count", "[1] * 2.0")
rows.append({"id": "j2a_rep_r2_bytearray_imul_2_27", "_setup": R2R + "w = bytearray(b'z')\n"
             "def _imul():\n    global w\n    w *= 2 ** 27\n    return len(w)\n", "expr": "(_probe(_imul), len(w))"})
rows.append({"id": "j2a_rep_r2_imul_list_index", "_setup": R2R + "x = [1, 2]\n"
             "def _imul():\n    global x\n    x *= N()\n    return x\n", "expr": "(_probe(_imul), x)"})
rows.append({"id": "j2a_rep_r2_imul_bytearray_index", "_setup": R2R + "y = bytearray(b'ab')\n"
             "def _imul():\n    global y\n    y *= N()\n    return y\n", "expr": "(_probe(_imul), y)"})
rows.append({"id": "j2a_rep_r2_imul_str_index", "_setup": R2R + "z = 'ab'\n"
             "def _imul():\n    global z\n    z *= N()\n    return z\n", "expr": "(_probe(_imul), z)"})

# ---- #530 the builtin type objects' attribute surface (orchestrator add-on, 2026-11-03) -----------
# `hasattr(str, 'maketrans')` was a silent False (V1, release/v0.2.10_closenow_3147.md). The sibling
# sweep over every public name of the builtin types found bytes/bytearray hex/decode(/resize),
# float.fromhex/from_number, complex.from_number/real/imag, range.start/stop/step and bool's
# int-inherited surface missing too. Rows go to their own corpus, corpus.d/j2a_530.json.
rows_551_595 = rows
rows = []
TYPES = ["str", "bytes", "bytearray", "int", "float", "bool", "list", "tuple", "dict", "set", "frozenset",
         "complex", "range", "object"]
for t in TYPES:
    names = [n for n in dir(eval(t)) if not n.startswith("_")]
    rows.append({"id": f"j2a530_has_{t}", "_setup": PROBE,
                 "expr": f"[n for n in {names!r} if not hasattr({t}, n)] + [hasattr({t}, 'no_such_zz')]"})


def r530(rid, expr, setup=""):
    rows.append({"id": f"j2a530_{rid}", "_setup": PROBE + setup, "expr": f"_probe(lambda: {expr})"})


r530("maketrans_value", "getattr(str, 'maketrans')('ab', 'xy')")
r530("maketrans_alias", "(lambda f: f('a', 'b', 'c'))(str.maketrans)")
r530("bytes_hex_unbound", "bytes.hex(b'\\x01\\xff', ':')")
r530("bytes_decode_unbound", "bytes.decode(b'hi')")
r530("bytes_hex_wrong_recv", "bytes.hex('x')")
r530("bytes_hex_bytearray_recv", "bytes.hex(bytearray(b'a'))")
r530("bytearray_decode_unbound", "bytearray.decode(bytearray(b'ok'))")
r530("bytearray_resize_unbound", "(lambda b: (bytearray.resize(b, 4), b))(bytearray(b'ab'))")
r530("bool_bit_length", "bool.bit_length(True)")
r530("bool_as_ratio", "bool.as_integer_ratio(False)")
r530("bool_repr_kept", "bool.__repr__(True)")
# Pre-existing, NOT #530's surface (no attribute is missing): bool's TYPE object keeps the metatype
# repr stand-in as `bool.__repr__` (int's is replaced by the r1 B8 unbound installer, bool has none), so
# `bool.__repr__(True)` gives "<class 'bool'>". A pinned _xfail (g1r2: a runnable row is never a skip) until that
# dunder fix lands (backlog).
rows[-1]["_xfail"] = "pre-existing: bool.__repr__ is the type repr stand-in (no unbound-dunder installer for bool; J2a backlog entry)"
r530("float_from_number", "[float.from_number(5), float.from_number(True), float.from_number(2.5)]")
r530("float_from_number_str", "float.from_number('1')")
r530("float_from_number_big", "float.from_number(10 ** 400)")
r530("float_from_number_arity", "float.from_number()")
r530("complex_from_number", "[complex.from_number(2), complex.from_number(1.5), complex.from_number(3j)]")
r530("complex_from_number_str", "complex.from_number('1')")
r530("float_sub_classmethods", "(type(F.fromhex('0x1p0')).__name__, type(F.from_number(2)).__name__, F.fromhex('0x1.8p1'))",
     "class F(float):\n    pass\n")
for i, hx in enumerate(["zz", "0x", ".p1", "1.", " -0X1.8P+1 ", "inf", "-Infinity", "-nan", "0x1p2000",
                        "0x1.fffffffffffff8p1023", "0x1.fffffffffffffp1023", "0x1p-1074", "0x1p-1075",
                        "0x3p-1076", "0x1.0000000000000801p0", "0x1.00000000000008p0", "0x1.00000000000018p0",
                        "0x.8p-1073", "0x0p0", "-0x0.0p99999999", "0x1p+99999999", "1p-99999999",
                        "0x1.8", "abc.defp-3", "0x1p1.5", "0x1__0"]):
    r530(f"fromhex_{i:02d}", f"float.fromhex({hx!r})")
r530("fromhex_type", "float.fromhex(5)")
rng = random.Random(0x530)
for k in range(30):  # seeded PBT: random doubles (subnormals included) through hex() and back, plus a
    x = rng.choice((rng.uniform(-1e300, 1e300), math.ldexp(rng.random(), rng.randint(-1080, 1024)),
                    rng.uniform(-1, 1)))
    h = x.hex()
    h2 = h.replace("p", f"{rng.randrange(16):x}{rng.randrange(16):x}p") if k % 2 else h  # extra digits: rounding
    r530(f"fromhex_pbt{k:02d}", f"float.fromhex({h2!r})")

# ---- round 2 (Codex r1): ONE model for the builtin type attributes, float.fromhex, from_number ------
# Every name round 1 exposed, enumerated against CPython: classmethods bind per read (and through an
# instance / a subclass), data descriptors are not callable, method / data descriptors are ONE object per
# type, and the names are in the builtin-name authority (a mixin after the builtin never wins).
A2 = PROBE + (
    "class F(float): pass\n"
    "class C(complex): pass\n"
    "class B(bytes): pass\n"
    "class BA(bytearray): pass\n"
    "class I(int): pass\n"
    "class SS(str): pass\n"
)
MIX = ("class M:\n    def fromhex(self, s): return 99\n    def from_number(self, x): return 98\n"
       "    def hex(self): return 'mixin'\n    def decode(self): return 'mixin'\n    def maketrans(self, *a): return 'mixin'\n")


def a2(rid, expr, setup=""):
    rows.append({"id": f"j2a530_r2_{rid}", "_setup": A2 + setup, "expr": f"_probe(lambda: {expr})"})


DATA = [("range", "start"), ("range", "stop"), ("range", "step"), ("complex", "real"), ("complex", "imag"),
        ("int", "real"), ("int", "imag"), ("int", "numerator"), ("int", "denominator"), ("float", "real"),
        ("float", "imag"), ("bool", "real"), ("bool", "imag"), ("bool", "numerator"), ("bool", "denominator")]
a2("data_not_callable", "[callable(getattr(t, n)) for t, n in [" + ", ".join(f"({t}, {n!r})" for t, n in DATA) + "]]")
a2("data_identity", "[getattr(t, n) is getattr(t, n) for t, n in [(range, 'start'), (complex, 'real'), (int, 'real'), (float, 'imag'), (bool, 'numerator')]]")
a2("data_call_refused", "range.start(range(3))")
a2("data_get", "[range.start.__get__(range(3, 9)), complex.imag.__get__(2j), int.numerator.__get__(True), float.real.__get__(2.5)]")
a2("data_get_wrong", "complex.real.__get__(1.5)")
a2("data_repr", "[repr(range.step), repr(complex.real), repr(int.real), repr(float.imag)]")
a2("bool_inherits_int", "[bool.real is int.real, bool.bit_length is int.bit_length, bool.numerator.__get__(True)]")
a2("sub_data", "[(callable(getattr(K, n)), getattr(K, n) is getattr(T, n)) for K, T, n in [(C, complex, 'real'), (I, int, 'numerator'), (F, float, 'imag')]]")
a2("method_identity", "[bytes.hex is bytes.hex, bytes.decode is bytes.decode, bytearray.hex is bytearray.hex, bytearray.resize is bytearray.resize, bytes.hex is bytearray.hex]")
a2("sub_method", "[B.hex is bytes.hex, BA.decode is bytearray.decode, B(b'ab').hex(), B.hex(B(b'\\x01'))]")
a2("classmeth_identity", "[float.fromhex is float.fromhex, float.from_number is float.from_number, complex.from_number is complex.from_number, bytes.fromhex is bytes.fromhex, bytearray.fromhex is bytearray.fromhex]")
a2("staticmeth_identity", "[str.maketrans is str.maketrans, bytes.maketrans is bytes.maketrans, SS.maketrans is str.maketrans, B.maketrans is bytes.maketrans]")
a2("classmeth_instance", "[hasattr(0.0, 'fromhex'), hasattr(1.5, 'from_number'), hasattr(1j, 'from_number'), hasattr('', 'maketrans'), hasattr(b'', 'fromhex'), hasattr(0, 'from_bytes')]")
a2("classmeth_instance_call", "[(2.5).fromhex('0x1p1'), (1.5).from_number(3), (1j).from_number(2), ''.maketrans('a', 'b'), F(1.0).fromhex('0x1p2')]")
a2("classmeth_instance_types", "[type(F(1.0).fromhex('0x1p2')).__name__, type(C(1).from_number(2)).__name__, type(B(b'').fromhex('41')).__name__]")
a2("float_sub_fromhex", "(type(F.fromhex('0x1p0')).__name__, F.fromhex('0x1p0'), type(F.from_number(3)).__name__)")
a2("complex_sub_from_number", "(hasattr(C, 'from_number'), type(C.from_number(2)).__name__, C.from_number(1.5))")  # Codex
a2("mro_float_mixin", "(type(getattr(FM(0), 'fromhex')('0x1p0')).__name__, getattr(FM(0), 'fromhex')('0x1p0'), FM.from_number(2))",
   MIX + "class FM(float, M): pass\n")  # Codex
a2("mro_complex_mixin", "(CM.from_number(2), type(CM.from_number(2)).__name__)", MIX + "class CM(complex, M): pass\n")
# a mixin DATA attribute after complex: complex.real wins in CPython (was refused as a storage-name collision)
a2("mro_complex_data_mixin", "(CR(3).real, CR(3).imag, CR.real is complex.real)",
   "class MR:\n    real = 'mixin'\n    imag = 'mixin'\nclass CR(complex, MR): pass\n")
a2("mro_bytes_mixin", "(BM(b'a').hex(), BM(b'b').decode(), BM.maketrans(b'a', b'b')[97])", MIX + "class BM(bytes, M): pass\n")
a2("mro_str_mixin", "SM('').maketrans('a', 'b')", MIX + "class SM(str, M): pass\n")
a2("codex_hasattr_identity", "(hasattr(0.0, 'fromhex'), float.fromhex is float.fromhex)")  # Codex: pyths (False, True)
a2("codex_callable", "(callable(range.start), callable(complex.real), callable(complex.imag))")  # Codex: pyths all True
a2("codex_bytes_hex_identity", "bytes.hex is bytes.hex")  # Codex: pyths False
# float.from_number / complex.from_number: the protocol return types, the int subclass's own __float__
FN = A2 + ("class Y:\n    def __float__(self): return 3\n"
           "class Z:\n    def __index__(self): return 3.5\n"
           "class ZI:\n    def __index__(self): return 4\n"
           "class IO(int):\n    def __float__(self): return 42.0\n"
           "class FO(float):\n    def __float__(self): return 99.0\n"
           "class CX:\n    def __complex__(self): return 3\n"
           "class CXok:\n    def __complex__(self): return 1+2j\n")


def fn2(rid, expr):
    rows.append({"id": f"j2a530_r2_fn_{rid}", "_setup": FN, "expr": f"_probe(lambda: {expr})"})


fn2("float_returns_int", "float.from_number(Y())")       # Codex: pyths 3.0
fn2("index_returns_float", "float.from_number(Z())")     # Codex: pyths 3.5
fn2("index_ok", "float.from_number(ZI())")
fn2("int_sub_override", "float.from_number(IO(7))")      # Codex: pyths 7.0
fn2("float_sub_value", "float.from_number(FO(1.5))")     # PyFloat_Check: the stored value
fn2("none", "float.from_number(None)")
fn2("complex_arg", "float.from_number(1j)")
fn2("sub_cls", "(type(F.from_number(IO(7))).__name__, F.from_number(IO(7)))")
fn2("c_float_returns_int", "complex.from_number(Y())")
fn2("c_index_returns_float", "complex.from_number(Z())")
fn2("c_index_ok", "complex.from_number(ZI())")
fn2("c_complex_dunder_bad", "complex.from_number(CX())")
fn2("c_complex_dunder_ok", "complex.from_number(CXok())")
fn2("c_none", "complex.from_number(None)")
# float.fromhex: the long-fraction exponent compensation, str subclasses, CPython's grammar / OverflowError
for i, hx in enumerate(["'0x0.' + '0' * 2500000 + '1p10000004'",          # Codex: pyths 0.0625
                        "'0x1' + '0' * 300 + 'p-1200'", "'0x0.' + '0' * 300 + '1p1204'", "'0x0.' + '0' * 10 + '1p+2000'",
                        "'0x1.' + '0' * 400 + '1p0'", "'0x1.' + '0' * 12 + '8' + '0' * 300 + '1p0'",
                        "'0x1.' + '0' * 12 + '18p0'", "'0x' + 'f' * 30 + 'p-120'",
                        "'0x0p99999999999999999999999'", "'0x1p99999999999999999999999'", "'0x1p-99999999999999999999999'",
                        "'0x1p99999999 zz'", "'0x1p-99999999 zz'", "'0x1p'", "'0x1p+'", "'p1'", "'0xp1'", "'0x.p1'",
                        "'0x1.p1'", "'0x.1p1'", "'\\x0b0x1p3\\x0c'", "'0x1p3\\u3000'", "'0x\\uff11'", "'00x1'", "'0x0x1'",
                        "'1e5'", "'- 0x1'", "'+-0x1'", "'infinit'", "'nAn'", "'+inf '", "'0x1.fffffffffffff7ffp1023'",
                        "'0x1.fffffffffffff8p1023'", "'0x0.00000000000008p-1022'", "'0x0.00000000000018p-1022'"]):
    rows.append({"id": f"j2a530_r2_fromhex_{i:02d}", "_setup": A2, "expr": f"_probe(lambda: float.fromhex({hx}))"})
a2("fromhex_str_sub", "float.fromhex(SS(' 0x1p3 '))")  # Codex: pyths TypeError
a2("fromhex_bytes", "float.fromhex(b'0x1')")

rows_530 = rows
ns = {}
for r in rows_551_595 + rows_530:  # every row executes here first: a top-level error is a generator bug
    exec(r["_setup"], ns)
    eval(r["expr"], ns)
for name, rs in (("j2a_551_595.json", rows_551_595), ("j2a_530.json", rows_530)):
    out = pathlib.Path(__file__).resolve().parent / "corpus.d" / name
    out.write_text(json.dumps(rs, indent=1, ensure_ascii=True) + "\n", encoding="utf-8")
    print(f"wrote {len(rs)} rows to {out}")
