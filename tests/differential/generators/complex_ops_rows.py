"""The operand-bit row space of EVERY `complex` operation, and the CPython observation of a row (stdlib only).

`complex_arith_rows.py` holds `+ - * /` with complex and float operands. This module holds every other operation
CPython defines on a complex (`Objects/complexobject.c`: the number protocol, the methods, the constructor) and the
`cmath` module (`Modules/cmathmodule.c`), over the same operand bit patterns:

  pow        (and the builtin `pow` with two arguments) complex_pow: c_powi (a small integral exponent) and _Py_c_pow (hypot / pow / atan2 / exp / log / cos /
             sin of the C library); complex ** complex, complex ** float, float ** complex, complex ** int,
             int ** complex, and a negative float to a fractional power (float_pow hands it to complex_pow)
  add sub    COMPLEX_BINOP with an int operand (real_to_double, then the `_Py_cr_*` / `_Py_rc_*` kernels)
  mul div
  neg pos    complex_neg / complex_pos / complex_abs / complex_bool / complex.conjugate, `complex(z)`,
  abs ...    complex.from_number, repr; the slots called by name; three-argument pow; an operand that is not a number
  complex2   complex_new_impl with two arguments (a complex argument is combined: `cr.real -= ci.imag`,
             `ci.real += cr.imag`); complex_str: complex_from_string_inner
  sum2       builtin sum over two complexes (bltinmodule.c: the complex arm of builtin_sum_impl)
  cmath.*    every function of the module, a complex and a real argument; rect, log with a base, isclose (and its tolerances); constants

WHICH NaN a part answers is fixed by the build's compiled operand order AND, for the operations that call the C
library with a NaN (`**`, `cmath.phase`, `cmath.polar`), by that library's own convention, so every row is observed on
each recorded build and committed (`complex_ops_bits.records.json.gz`). The release host's build is the oracle.

A library, not an entry point. From this directory, with CPython 3.14.7 on any platform:

  python -c "import complex_ops_rows as m; m.record('<out.json>')"          this build's observations, as a file
  python -c "import complex_ops_rows as m; raise SystemExit(m.check_host())"
      this build against its committed record (exit 1 on any difference): how a host confirms the record
"""
import cmath
import gzip
import itertools
import json
import operator
import os
import platform
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import complex_arith_rows as A  # noqa: E402

BITS = A.BITS


def f(h):
    return struct.unpack(">d", bytes.fromhex(h))[0]


def h(x):
    return struct.pack(">d", x).hex()


# the exponent's real part: BITS, and the values complex_pow / the C library's pow branch on: 2, -1, 3 (c_powi),
# 0.5, +-100 (the last c_powi exponents), +-101 (odd, past c_powi), 102 (even), 1e22 (an even integer past 2**53),
# 2**52 + 1 (the largest odd magnitude class), -0.5
EXPR = BITS + tuple(h(v) for v in (2.0, -1.0, 3.0, 0.5, 100.0, -100.0, 101.0, -101.0, 102.0, 1e22, 4503599627370497.0, -0.5))
# a real base: BITS, and 2, 0.5, -2, -1 (float ** complex is TO_COMPLEX, then the same kernels)
FBASE = BITS + tuple(h(v) for v in (2.0, 0.5, -2.0, -1.0))
# a negative finite float base (float_pow: a fractional exponent hands the operation to complex_pow)
NEGF = tuple(b for b in FBASE if b[0] in "89abcdef" and b[:3] not in ("7ff", "fff") and b != "8000000000000000")
# int operands (real_to_double / PyLong_AsDouble): zero, units, the c_powi bounds, an int that is not a double, an
# int past the double range (OverflowError), the bools
INTS = ("0", "1", "-1", "2", "3", "-2", "100", "101", "-100", "-101", "9007199254740993", "10**400", "True", "False")
# phi of rect: BITS, and finite nonzero angles in each quadrant
PHI = BITS + tuple(h(v) for v in (0.5, 2.0, -2.0, 4.0))
STRS = ("nan", "-nan", "+nan", "nanj", "-nanj", "nan+nanj", "-nan-nanj", "nan-nanj", "-nan+nanj", "1-nanj", "inf-nanj",
        "-inf+nanj", "(nan+nanj)", " ( -nan-nanj ) ", "NaN", "-NAN+INFJ", "-infj", "-0j", "-0-0j", "infinity-infinityj",
        "1e400", "-1e400j", "j", "-j", "1+j", "nan+j", "-nan-j", "", "nanx", "nan+nan")
CMATH1 = ("sqrt", "exp", "log", "log10", "sin", "cos", "tan", "sinh", "cosh", "tanh", "asin", "acos", "atan", "asinh",
          "acosh", "atanh", "phase", "polar", "isnan", "isinf", "isfinite")
CONSTS = ("pi", "e", "tau", "inf", "nan", "infj", "nanj")

_C = tuple(itertools.product(BITS, repeat=2))
# a second complex operand where the full square would only repeat a kernel's rows: every real part, a finite and a
# NaN imaginary part
_C2 = tuple((b, i) for b in BITS for i in ("3ff0000000000000", "fff8000000000000"))
NOT_A_NUMBER = ("a",)  # an operand no complex slot accepts (NotImplemented, then the operator's TypeError)


def _shape(shape, *axes):
    return [(shape,) + tuple(x for part in combo for x in (part if isinstance(part, tuple) else (part,)))
            for combo in itertools.product(*axes)]


def _build():
    """{op: (callable, [row, ...])}: every operation with its rows, in the order every record uses."""
    ops = {}
    # `x`: a complex of the OTHER runtime copy (the package's beside the inlined one); to CPython it is a complex
    other = _shape("cx", _C, _C2) + _shape("xc", _C2, _C) + _shape("cs", _C, NOT_A_NUMBER) + _shape("sc", NOT_A_NUMBER, _C)
    ops["pow"] = (operator.pow, _shape("cc", _C, EXPR, BITS) + _shape("cf", _C, EXPR) + _shape("fc", FBASE, _C)
                  + _shape("ci", _C, INTS) + _shape("ic", INTS, _C) + _shape("ff", NEGF, EXPR) + other)
    ops["pow_builtin"] = (pow, _shape("cf", _C, EXPR) + _shape("ic", INTS, _C))
    # three-argument pow: complex_pow's "complex modulo", whichever operand is the complex
    ops["pow3"] = (lambda a, b, c: pow(a, b, c), _shape("cii", _C, ("2",), ("3",)) + _shape("ici", ("2",), _C, ("3",))
                   + _shape("iic", ("2",), ("3",), _C))
    for name, fn in (("add", operator.add), ("sub", operator.sub), ("mul", operator.mul), ("div", operator.truediv)):
        ops[name] = (fn, _shape("ci", _C, INTS) + _shape("ic", INTS, _C) + other)
    # the slots called by name (`z.__rtruediv__(w)`): the only route to a reflected slot's complex-operand arm, and
    # NotImplemented as a VALUE
    for name in ("__truediv__", "__rtruediv__", "__pow__", "__rpow__"):
        ops["slot." + name] = ((lambda a, b, name=name: getattr(a, name)(b)),
                               _shape("cc", _C, _C2) + _shape("cf", _C, BITS) + _shape("ci", _C, INTS) + _shape("cs", _C, NOT_A_NUMBER))
    # the power slot with its third argument: a modulus is "complex modulo", None is no modulus
    ops["slot.__pow__mod"] = ((lambda a, b, c: a.__pow__(b, c)), _shape("cii", _C, ("2",), ("3",)) + _shape("cfi", _C, EXPR, ("3",)))
    ops["slot.__pow__none"] = ((lambda a, b: a.__pow__(b, None)), _shape("ci", _C, ("2", "101")) + _shape("cf", _C, EXPR))
    # the same-named float slots (float_neg / float_abs / float_bool), every float bit pattern
    for name in ("__neg__", "__abs__", "__bool__"):
        ops["float." + name] = ((lambda a, name=name: getattr(a, name)()), _shape("f", FBASE))
    c1 = _shape("c", _C)
    ops["neg"] = (operator.neg, c1)
    ops["pos"] = (operator.pos, c1)
    ops["abs"] = (abs, c1)
    ops["conjugate"] = (lambda z: z.conjugate(), c1)
    ops["bool"] = (bool, c1)
    ops["complex1"] = (complex, c1 + _shape("f", BITS) + _shape("i", INTS))
    ops["from_number"] = (complex.from_number, c1 + _shape("f", BITS) + _shape("i", INTS))
    ops["repr"] = (repr, c1)
    ops["complex2"] = (complex, _shape("ff", BITS, BITS) + _shape("cf", _C, BITS) + _shape("fc", BITS, _C)
                       + _shape("cc", _C, _C) + _shape("ci", _C, INTS) + _shape("ic", INTS, _C))
    ops["complex_str"] = (complex, _shape("s", STRS))
    ops["sum2"] = (lambda a, b: sum([a, b]), _shape("cc", _C, _C))
    for name in CMATH1:
        ops["cmath." + name] = (getattr(cmath, name), c1 + _shape("f", BITS) + _shape("i", INTS))
    # C's errno across calls: cmath_sqrt_impl's zero arm returns WITHOUT setting errno, so the call must not see the
    # EDOM a previous call (here exp(infj), a ValueError) left behind
    ops["cmath.sqrt_after_error"] = (_sqrt_after_error, c1)
    ops["cmath.rect"] = (cmath.rect, _shape("ff", BITS, PHI))
    ops["cmath.log2"] = (cmath.log, _shape("cc", _C, _C) + _shape("cf", _C, FBASE))
    ops["cmath.isclose"] = (cmath.isclose, _shape("cc", _C, _C))
    # (the tolerances: every bit pattern, for an equal, a close, a far, an infinite and a NaN pair)
    one = "3ff0000000000000"
    pairs = [(one, BITS[0], x, BITS[0]) for x in (one, "3ff0000000000001", "bff8000000000000", "7ff0000000000000", "7ff8000000000000")]
    ops["cmath.isclose_tol"] = (lambda a, b, r, t: cmath.isclose(a, b, rel_tol=r, abs_tol=t), _shape("ccff", pairs, BITS, BITS))
    for name in CONSTS:
        ops["cmath.const." + name] = ((lambda name=name: getattr(cmath, name)), [("",)])
    return ops


def _sqrt_after_error(z):
    try:
        cmath.exp(complex(0.0, float("inf")))
    except ValueError:
        pass
    return cmath.sqrt(z)


_OPS = _build()
OPS = tuple(_OPS)


def rows(op):
    return _OPS[op][1]


def total():
    return sum(len(rs) for _, rs in _OPS.values())


def _int(tok):
    special = {"10**400": 10 ** 400, "True": True, "False": False}
    return special[tok] if tok in special else int(tok)


def operands(row):
    """The Python operands of a row: its shape letter by letter (c or x: two bit strings, f: one, i: an int token,
    s: a str)."""
    out, vals = [], list(row[1:])
    for k in row[0]:
        if k in "cx":
            out.append(complex(f(vals.pop(0)), f(vals.pop(0))))
        elif k == "f":
            out.append(f(vals.pop(0)))
        elif k == "i":
            out.append(_int(vals.pop(0)))
        else:
            out.append(vals.pop(0))
    return out


def show(v):
    """One observation string per result: every float as its bits, with the result's exact type.
    complex "re,im" | float "f:bits" | bool "b:True" | int "i:n" | str "s:text" | tuple "t:" of float bits."""
    t = type(v)
    if t is complex:
        return h(v.real) + "," + h(v.imag)
    if t is float:
        return "f:" + h(v)
    if t is bool:
        return "b:" + str(v)
    if t is int:
        return "i:" + str(v)
    if t is str:
        return "s:" + v
    if t is tuple and all(type(x) is float for x in v):
        return "t:" + ",".join(h(x) for x in v)
    if v is NotImplemented:
        return "n:NotImplemented"
    return "?:" + t.__name__


def observe(op, row):
    try:
        return show(_OPS[op][0](*operands(row)))
    except Exception as e:  # every exception is an observation: its exact type and message
        return type(e).__name__ + ":" + str(e)


def value(obs):
    """The Python value of an observation (the inverse of `show`); an exception is ('raise', name, text)."""
    head = obs[:2]
    if head == "f:":
        return f(obs[2:])
    if head == "b:":
        return obs[2:] == "True"
    if head == "i:":
        return int(obs[2:])
    if head == "s:":
        return obs[2:]
    if head == "t:":
        return tuple(f(x) for x in obs[2:].split(","))
    if head == "n:":
        return NotImplemented
    if len(obs) == 33 and obs[16] == ",":
        return complex(f(obs[:16]), f(obs[17:]))
    name, text = obs.split(":", 1)
    return ("raise", name, text)


def c_library():
    """What identifies the C library this interpreter's maths calls run in (the NaN a `**` answers depends on it):
    on Windows the file version of the loaded ucrtbase.dll; elsewhere the libc's name and version."""
    if sys.platform != "win32":
        return " ".join(platform.libc_ver()) or "unknown"
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32")
    k.GetModuleHandleW.restype = wintypes.HMODULE
    k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    k.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    buf = ctypes.create_unicode_buffer(1024)
    k.GetModuleFileNameW(k.GetModuleHandleW("ucrtbase.dll"), buf, 1024)
    v = ctypes.WinDLL("version")
    n = v.GetFileVersionInfoSizeW(buf.value, None)
    data = ctypes.create_string_buffer(n)
    v.GetFileVersionInfoW(buf.value, 0, n, data)
    p, ln = ctypes.c_void_p(), wintypes.UINT()
    v.VerQueryValueW(data, "\\", ctypes.byref(p), ctypes.byref(ln))
    ms, ls = struct.unpack_from("<II", ctypes.string_at(p.value, ln.value), 8)
    return f"ucrtbase {ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"


def record(path, out=None):
    """Write this interpreter's observation of every row of every op:
    {"python", "platform", "machine", "c_library", "rows": {op: n}, "table", "obs": {op: [index into table per row]}}."""
    table, index, obs = [], {}, {}
    for op in OPS:
        col = obs[op] = []
        for r in rows(op):
            o = observe(op, r)
            if o not in index:
                index[o] = len(table)
                table.append(o)
            col.append(index[o])
        if out:
            out(f"complex_ops_rows: recorded {op}: {len(col)} rows")
    doc = {"python": sys.version, "platform": sys.platform, "machine": platform.machine(), "c_library": c_library(),
           "rows": {op: len(rows(op)) for op in OPS}, "table": table, "obs": obs}
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, separators=(",", ":"))
        fh.write("\n")
    return doc


RECORDS = "complex_ops_bits.records.json.gz"
# The release host's build: CPython 3.14.7 for Windows x86-64 on Windows 10 (its C library is ucrtbase 10.0.19041.x).
RELEASE = "windows"


def build_of_host():
    """The name of the recorded build this interpreter is: by platform, and on Windows by the C library's generation
    (ucrtbase 10.0.26100 and later answer other NaNs from pow than every earlier one)."""
    if sys.platform == "linux":
        return "linux"
    if sys.platform == "win32":
        lib = c_library().split()[-1].split(".")
        return "windows11_24h2" if len(lib) > 2 and int(lib[2]) >= 26100 else "windows"
    return None


def load_records(path=None):
    """The committed records: {"bits", "ops": {op: n rows}, "table", "builds": {name: {"python", "platform",
    "machine", "c_library", "obs": {op: [index into table per row]}}}}. Fails closed on a record that is not over
    THIS row space."""
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), RECORDS)
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        doc = json.load(fh)
    if tuple(doc["bits"]) != BITS or doc["ops"] != {op: len(rows(op)) for op in OPS}:
        raise ValueError(f"{path}: not a record of this row space (bits / ops / rows differ)")
    for name, b in doc["builds"].items():
        for op in OPS:
            col = b["obs"].get(op)
            if col is None or len(col) != len(rows(op)) or not all(0 <= i < len(doc["table"]) for i in col):
                raise ValueError(f"{path}: build {name!r} op {op!r}: not one observation per row")
    return doc


def recorded(doc, build, op):
    """The recorded observations of one build for one op, one string per row."""
    t = doc["table"]
    return [t[i] for i in doc["builds"][build]["obs"][op]]


def check_host(path=None, out=print):
    """This interpreter against the committed record of its build. Returns the number of differing rows (0 = the
    record is this build's), or -1 when no build is recorded for this host."""
    doc = load_records(path)
    build = build_of_host()
    if build not in doc["builds"]:
        out(f"complex_ops_rows: no build recorded for this host ({sys.platform}, {c_library()})")
        return -1
    bad = 0
    for op in OPS:
        want = recorded(doc, build, op)
        diff = [(r, w, g) for r, w in zip(rows(op), want) for g in (observe(op, r),) if g != w]
        bad += len(diff)
        if diff:
            out(f"complex_ops_rows: {build} {op}: {len(want)} rows, {len(diff)} differ from the record")
        for r, w, g in diff[:8]:
            out(f"   {r}: recorded {w}  this host {g}")
    b = doc["builds"][build]
    out(f"complex_ops_rows: {build}: {total()} rows of {len(OPS)} operations, {bad} differ from the record")
    out(f"complex_ops_rows: this host: {sys.version} [{sys.platform}] {c_library()}; recorded: {b['python']} {b['c_library']}")
    return bad
