"""The CPython 3.14.7 side of the `decimal` gate (tests/differential/decimal/gate.mjs; run by tests/differential/run.mjs).

Prints ONE JSON document on stdout: every case below, each run on CPython's C `decimal` (libmpdec), with its result
string and the set of signals it raised. The JS side replays every case on the SHIPPED runtime module and requires the
same result and the same signals.

  dectest  the CPython-shipped General Decimal Arithmetic files (`Lib/test/decimaltestdata/` at v3.14.7, sha256 in
           `dectest/SHA256SUMS`), read as `Lib/test/test_decimal.py:IBMTestCases` reads them (`eval_line`,
           `eval_directive`, `eval_equation`: the comment and `#` rules, the directives precision / rounding /
           maxexponent / minexponent / clamp, quote folding, operands read EXACTLY by `Decimal(v, context)`, except
           `tosci` / `toeng`, whose operand is `context.create_decimal(v)`), every trap OFF. The file's own expected
           result is carried too (`cpython == decTest` is reported per file).
  random   a seeded differential: every ported operation under all 8 roundings, clamp 0 / 1, small and default
           exponent ranges, coefficients of 1 to 60 digits, signed zeros and the specials.
  hash     `hash(Decimal(v))` on seeded finite values, signed zeros and the infinities.
  format   `format(Decimal(v), spec)` under the default context, over a generated spec grid (fill, align, sign, z, #,
           0, width, grouping, precision, fractional grouping, every type) and value grid; an error is its type and
           message.
  cmp      the six rich comparisons of a Decimal with a float (by its hex), an int, a Fraction and a complex
           (`_decimal.c:convert_op_cmp`, `dec_richcompare`): the bool, NotImplemented, or the signal raised.
  fromfloat  `Decimal(f)` / `Decimal.from_float(f)` of floats by bit pattern (signed zeros, a sign-bit NaN, subnormal).
  trap     + - * / // % divmod quantize under the DEFAULT context (traps InvalidOperation / DivisionByZero / Overflow):
           the value, or the signal class raised and its list of conditions (`_decimal.c:dec_addstatus`).
  fast     add / subtract / multiply / quantize at the edges of the runtime's guarded fast paths, with TRAPS: operands
           whose result has prec - 1, prec or prec + 1 digits, an adjusted exponent at Emin - 1 .. Emin + 1 and
           Emax - 1 .. Emax + 1, an exponent at Etop / Etiny, exact cancellation (x + -x under every rounding), exponent
           gaps around 40, zeros; quantize targets around the bounds; each under every rounding, clamp 0 / 1, and a
           trap set (none, Inexact, Rounded, Subnormal, Clamped, Underflow, Overflow): the value and the flags, or the
           signal class raised and its list of conditions.
  expbound the exponent boundaries of the value model: operands whose exponent is 2**31, 2**51, 2**53, 2**63,
           MPD_MAX_EMAX, MPD_MIN_EMIN, MPD_MIN_ETINY, each -1 / +0 / +1 and both signs, with five coefficients; every
           ported unary operation, `tosci` / `toeng` through `Context.create_decimal`, and every ported binary
           operation with seven partners (int, a fraction, the opposite exponent, the next exponent, itself, the
           default Emax, Infinity) in both orders; each case under one of four contexts in rotation (the default with
           its traps; Emax = MPD_MAX_EMAX / Emin = MPD_MIN_EMIN, clamp 0 and clamp 1; a small one): the value and the
           flags, or the signal class raised and its list of conditions.

    python3.14 tests/differential/decimal/oracle.py
"""
from __future__ import annotations

import decimal as C
import itertools
import json
import random
import sys
from pathlib import Path

assert sys.version_info[:3] == (3, 14, 7), f"the pinned oracle is CPython 3.14.7, not {sys.version}"
# The C library under `decimal`: CPython 3.14.7 is shipped with either (the Windows installer 4.0.0, the Linux builds of
# actions/python-versions 2.5.1), and this document is byte-identical over both. Another one is not known to be.
LIBMPDEC = ("2.5.1", "4.0.0")
assert C.__libmpdec_version__ in LIBMPDEC, f"libmpdec {C.__libmpdec_version__} is not one of {LIBMPDEC}"

HERE = Path(__file__).resolve().parent
# file -> the operations of that file the port covers (a file's other operations are not read)
FILES = {
    "add": {"add", "subtract", "apply"}, "subtract": {"subtract"}, "multiply": {"multiply"}, "divide": {"divide"},
    "divideint": {"divideint"}, "remainder": {"remainder"}, "quantize": {"quantize"},
    "base": {"tosci", "toeng", "apply"}, "compare": {"compare"}, "abs": {"abs"}, "minus": {"minus"},
    "plus": {"plus"}, "copyabs": {"copyabs"}, "copynegate": {"copynegate"}, "copysign": {"copysign"},
}
METHOD = {"tosci": "to_sci_string", "toeng": "to_eng_string", "apply": "_apply", "divideint": "divide_int",
          "copyabs": "copy_abs", "copynegate": "copy_negate", "copysign": "copy_sign"}
ROUNDING = {"ceiling": C.ROUND_CEILING, "down": C.ROUND_DOWN, "floor": C.ROUND_FLOOR, "half_down": C.ROUND_HALF_DOWN,
            "half_even": C.ROUND_HALF_EVEN, "half_up": C.ROUND_HALF_UP, "up": C.ROUND_UP, "05up": C.ROUND_05UP}
ERRORS = {"clamped": "Clamped", "conversion_syntax": "InvalidOperation", "division_by_zero": "DivisionByZero",
          "division_impossible": "InvalidOperation", "division_undefined": "InvalidOperation", "inexact": "Inexact",
          "invalid_context": "InvalidOperation", "invalid_operation": "InvalidOperation", "overflow": "Overflow",
          "rounded": "Rounded", "subnormal": "Subnormal", "underflow": "Underflow"}
SIGNALS = [C.Clamped, C.DivisionByZero, C.Inexact, C.Overflow, C.Rounded, C.Subnormal, C.Underflow,
           C.InvalidOperation, C.FloatOperation]
ROUNDINGS = list(ROUNDING.values())


def fix_quotes(val: str) -> str:
    val = val.replace("''", "SingleQuote").replace('""', "DoubleQuote")
    val = val.replace("'", "").replace('"', "")
    return val.replace("SingleQuote", "'").replace("DoubleQuote", '"')


def new_context(d: dict) -> C.Context:
    return C.Context(prec=d["prec"], rounding=d["rounding"], Emax=d["Emax"], Emin=d["Emin"], clamp=d["clamp"],
                     capitals=d.get("capitals", 1), traps=dict.fromkeys(SIGNALS, 0), flags=dict.fromkeys(SIGNALS, 0))


def run_case(op: str, d: dict, vals: list) -> tuple:
    ctx = new_context(d)
    args = [ctx.create_decimal(v) for v in vals] if op in ("tosci", "toeng") else [C.Decimal(v, ctx) for v in vals]
    if op == "divmod":
        r = ctx.divmod(*args)
        res = [str(x) for x in r]
    else:
        r = getattr(ctx, METHOD.get(op, op))(*args)
        res = str(r)
    return res, sorted(sig.__name__ for sig in SIGNALS if ctx.flags[sig])


def dectest_rows() -> list:
    out = []
    for stem, ops in FILES.items():
        d = {"prec": 28, "rounding": C.ROUND_HALF_EVEN, "Emax": 999999, "Emin": -999999, "clamp": 0}
        for raw in (HERE / "dectest" / f"{stem}.decTest").read_text(encoding="utf-8").splitlines():
            s = raw
            if s.find(" -> ") >= 0 and s[:2] != "--" and not s.startswith("  --"):
                s = (s.split("->")[0] + "->" + s.split("->")[1].split("--")[0]).strip()
            else:
                s = s.split("--")[0].strip()
            if "#" in s or not s:
                continue
            if ":" in s and "->" not in s:
                key, value = (x.strip().lower() for x in s.split(":"))
                if key == "rounding":
                    d["rounding"] = ROUNDING[value]
                elif key in ("precision", "maxexponent", "minexponent", "clamp"):
                    d[{"precision": "prec", "maxexponent": "Emax", "minexponent": "Emin", "clamp": "clamp"}[key]] = int(value)
                continue
            lhs, rhs = s.split("->")
            L = lhs.strip().split()
            tid, op, valstemp = L[0], L[1].lower(), L[2:]
            R = rhs.strip().split()
            ans, theirs = R[0], R[1:]
            if op not in ops:
                continue
            vals, conglomerate, quote = [], "", 0
            for val in valstemp:
                if val.count("'") % 2 == 1:
                    quote = 1 - quote
                if quote:
                    conglomerate = conglomerate + " " + val
                    continue
                val = conglomerate + val
                conglomerate = ""
                vals.append(fix_quotes(val))
            row = {"set": "dectest", "file": stem, "id": tid, "op": op, "ctx": dict(d), "operands": vals,
                   "expected": fix_quotes(ans), "expected_flags": sorted({ERRORS[x.lower()] for x in theirs})}
            try:
                row["cpython"], row["cpython_flags"] = run_case(op, d, vals)
            except Exception as e:  # noqa: BLE001 - recorded, never hidden (a context CPython rejects, a too-long string)
                row["cpython_error"] = f"{type(e).__name__}: {e}"
            out.append(row)
    return out


B53 = 2 ** 53
RANDOM_OPS = ["add", "subtract", "multiply", "divide", "divideint", "remainder", "divmod", "quantize", "compare",
              "abs", "minus", "plus", "tosci", "toeng", "apply"]
UNARY = {"abs", "minus", "plus", "tosci", "toeng", "apply"}


def coefficient(r: random.Random) -> int:
    k = r.random()
    if k < 0.2:
        return r.choice([B53 - 1, B53, B53 + 1, 10 ** 28 - 1, 10 ** 28, 10 ** 27, 5 * 10 ** r.randrange(1, 30),
                         25 * 10 ** r.randrange(0, 18), 15, 45, 55, 95, 105, 9, 99, 999])
    if k < 0.5:
        return r.randrange(0, 1000)
    if k < 0.85:
        return r.randrange(0, 10 ** r.randrange(1, 30))
    return r.randrange(0, 10 ** r.randrange(30, 60))


def operand(r: random.Random) -> str:
    k = r.random()
    if k < 0.04:
        return r.choice(["NaN", "-NaN", "sNaN", "NaN123", "-sNaN7", "Inf", "-Infinity"])
    if k < 0.10:
        return r.choice(["0", "-0", "0E+3", "-0E-7", "0.000", "0E+999999", "-0E-1000000"])
    c = coefficient(r)
    e = r.choice([0, 0, -2, -4, r.randrange(-20, 21), r.randrange(-400, 401), r.randrange(-1000030, -999970),
                  r.randrange(999970, 1000030)])
    return f"{'-' if r.random() < 0.4 else ''}{c}E{e:+d}"


def context(r: random.Random) -> dict:
    prec = r.choice([1, 2, 3, 5, 7, 9, 16, 28, 28, 28, 34, r.randrange(1, 60)])
    emax = r.choice([999999, 999999, 999999, 384, 96, 9, r.randrange(prec, 500)])
    emin = -r.choice([999999, 999999, 999999, 383, 95, 9, r.randrange(1, 500)])
    return {"prec": prec, "rounding": r.choice(ROUNDINGS), "Emax": emax, "Emin": emin,
            "clamp": 1 if r.random() < 0.3 else 0}


def random_rows(n: int = 40000, seed: int = 20261119) -> list:
    r = random.Random(seed)
    rows = []
    for i in range(n):
        d = context(r)
        op = RANDOM_OPS[i % len(RANDOM_OPS)]
        vals = [operand(r) for _ in range(1 if op in UNARY else 2)]
        if op == "quantize" and r.random() < 0.8:
            vals[1] = f"1E{-r.randrange(0, 12):+d}"
        if op in ("divide", "divideint", "remainder", "divmod") and r.random() < 0.5:
            vals[1] = f"{'-' if r.random() < 0.3 else ''}{r.randrange(1, 10 ** r.randrange(1, 8))}E{r.randrange(-5, 6):+d}"
        res, flags = run_case(op, d, vals)
        rows.append({"set": "random", "id": f"rnd{i}", "op": op, "ctx": d, "operands": vals, "cpython": res,
                     "cpython_flags": flags})
    return rows


def hash_rows() -> list:
    r = random.Random(20261119)
    vals = ["0", "-0", "0E+5", "-0.000", "1", "-1", "2", "2.0", "2.00", "-1.5", "0.5", "Infinity", "-Infinity", "1E+400",
            "1E-400", "123456789012345678901234567890E-10", "-7E+999999", "3.14159", "1E-1000025", "9E+999999"]
    for _ in range(20000):
        c = r.randrange(0, 10 ** r.randrange(1, 40))
        vals.append(f"{'-' if r.random() < 0.5 else ''}{c}E{r.randrange(-60, 61):+d}")
    return [{"set": "hash", "id": f"h{i}", "v": v, "hash": str(hash(C.Decimal(v)))} for i, v in enumerate(vals)]


FORMAT_VALUES = ["0", "-0", "0.00", "-0.000", "0E+5", "-0E-9", "1", "-1", "1.5", "-1.5", "2.675", "2.665", "0.125",
                 "1234.5678", "-1234567.891", "12345678901234567890.125", "1E+30", "1.23E-10", "-9.999E+5",
                 "0.000001234", "123456789012345678901234567890.5", "5E-7", "999.995", "0.5", "-0.05", "NaN",
                 "-NaN12", "sNaN", "Infinity", "-Infinity", "100", "1E+2", "7.000E+3"]


HAND_SPECS = 64


def format_specs() -> list:
    specs = ["", " ", "+", "-", "z", "#", "0", "08", "010.2f", "=+12.3f", "*^15,.2f", "<10", ">10", "^10", "x<8",
             "\U0001f600^9", "\x00>6", ",", "_", ",.2f", "_.3e", ".2_f", "._f", ".3,f", "z.1f", "z.0f", "#.0f", "#.0e",
             "#g", ".0", ".0g", ".0e", ".0f", ".0%", ".1%", "%", "e", "E", "f", "F", "g", "G", "n", ".3n", "08,",
             "08,.2f", ".30e", ".40f", ".1g", ".28g", "+.2e", " .2f", "<05", "x<05", ".2s", "d", "x", "c", ",n",
             "\u0665", ".\u0662f", "1_0", "0>10.4f", "-^+10"]
    assert len(specs) == HAND_SPECS
    for fill, align, sign, z, alt, zero, width, sep, prec, ty in itertools.product(
            ["", "*"], ["", "<", ">", "^", "="], ["", "+", " "], ["", "z"], ["", "#"], ["", "0"], ["", "9"],
            ["", ","], ["", ".2", ".0"], ["", "f", "e", "g", "%"]):
        if fill and not align:
            continue
        specs.append(f"{fill}{align}{sign}{z}{alt}{zero}{width}{sep}{prec}{ty}")
    return specs


def format_rows() -> list:
    rows = []
    i = 0
    specs = format_specs()
    r = random.Random(20261119)
    for n, spec in enumerate(specs):
        # the hand-listed specs over every value; each generated spec over two seeded values
        for v in (FORMAT_VALUES if n < HAND_SPECS else r.sample(FORMAT_VALUES, 2)):
            try:
                out = {"ok": format(C.Decimal(v), spec)}
            except Exception as e:  # noqa: BLE001 - the error IS the observable
                out = {"err": type(e).__name__, "msg": str(e)}
            rows.append({"set": "format", "id": f"f{i}", "v": v, "spec": spec, **out})
            i += 1
    return rows


CMP_DECIMALS = ["0", "-0", "0.5", "-0.5", "0.1", "1", "-1", "2.675", "1E+999999", "1E-1000026", "NaN", "-NaN", "sNaN",
                "Infinity", "-Infinity", "9007199254740993", "0.1000000000000000055511151231257827021181583404541015625",
                "12345678901234567890123456789"]
CMP_OTHERS = [("float", x) for x in ["0x0p+0", "-0x0p+0", "0x1p-1", "-0x1p-1", "0x1.999999999999ap-4", "0x1p+0", "inf",
                                         "-inf", "nan", "0x1p+53", "0x1.0000000000001p+53", "0x1p-1074", "0x1.fffffffffffffp+1023"]] \
    + [("int", x) for x in ["0", "1", "-1", "9007199254740993", str(10 ** 30)]] \
    + [("frac", x) for x in ["1/2", "-1/2", "1/3", "2675/1000"]] + [("complex", x) for x in ["0.5", "1"]]
CMP_OPS = ["eq", "ne", "lt", "le", "gt", "ge"]


def _other(kind, text):
    from fractions import Fraction
    return {"float": float.fromhex, "int": int, "frac": Fraction, "complex": lambda t: complex(float(t), 0.0)}[kind](text)


def _outcome(f):
    try:
        r = f()
    except C.DecimalException as e:
        return {"err": type(e).__name__, "conds": [c.__name__ for c in e.args[0]]}
    except Exception as e:  # noqa: BLE001 - the error IS the observable
        return {"err": type(e).__name__, "msg": str(e)}
    if isinstance(r, tuple):
        return {"ok": [str(x) for x in r]}
    return {"ok": r if isinstance(r, bool) else str(r)}


def cmp_rows() -> list:
    rows = []
    for d in CMP_DECIMALS:
        for kind, text in CMP_OTHERS:
            for op in CMP_OPS:
                o = _other(kind, text)
                f = getattr(C.Decimal(d), f"__{op}__")
                out = _outcome(lambda: f(o))
                if out.get("ok") is NotImplemented or out.get("ok") == "NotImplemented":
                    out = {"ok": "NotImplemented"}
                rows.append({"set": "cmp", "id": f"c{len(rows)}", "d": d, "kind": kind, "other": text, "op": op, **out})
    return rows


TRAP_VALUES = ["0", "-0", "1", "-7", "2.5", "1E+999999", "9.99E+999999", "1E-999999", "1E-1000026", "Infinity",
               "-Infinity", "NaN", "sNaN", "12345678901234567890123456789", "1E+30", "1E-10"]
TRAP_OPS = ["add", "sub", "mul", "truediv", "floordiv", "mod", "divmod", "quantize"]


def trap_rows() -> list:
    rows = []
    for a in TRAP_VALUES:
        for b in TRAP_VALUES:
            for op in TRAP_OPS:
                x, y = C.Decimal(a), C.Decimal(b)
                f = (lambda: x.quantize(y)) if op == "quantize" else getattr(x, f"__{op}__")
                out = _outcome(f if op == "quantize" else (lambda: f(y)))
                rows.append({"set": "trap", "id": f"t{len(rows)}", "a": a, "b": b, "op": op, **out})
    return rows


FLOATS = ["0x0p+0", "-0x0p+0", "0x1p-1", "-0x1.999999999999ap-4", "0x1.5p+0", "inf", "-inf", "nan", "-nan", "0x1p+53",
          "0x1.0000000000001p+53", "0x0.0000000000001p-1022", "0x1.fffffffffffffp+1023", "-0x1.5f5e1p+19"]


def fromfloat_rows() -> list:
    """`Decimal(f)` and `Decimal.from_float(f)` of each float (by its hex; `-nan` is the sign-bit NaN)."""
    import math
    rows = []
    for t in FLOATS:
        f = math.copysign(float("nan"), -1.0) if t == "-nan" else float.fromhex(t)
        for how in ("ctor", "from_float"):
            out = _outcome(lambda: C.Decimal(f) if how == "ctor" else C.Decimal.from_float(f))
            rows.append({"set": "fromfloat", "id": f"ff{len(rows)}", "f": t, "how": how, **out})
    return rows


FAST_TRAPS = [[], [], ["Inexact"], ["Rounded"], ["Subnormal"], ["Clamped"], ["Underflow"], ["Overflow"],
              ["Inexact", "Rounded"]]


def fast_operands(r: random.Random, d: dict, op: str) -> list:
    """Two operand strings at the edges of the fast paths of `op` under the context `d` (see the module docstring)."""
    p, emin, emax = d["prec"], d["Emin"], d["Emax"]
    etiny, etop = emin - p + 1, emax - p + 1

    def coeff(k):
        k = max(k, 1)
        return r.choice([10 ** k - 1, 10 ** (k - 1), r.randrange(10 ** (k - 1), 10 ** k), 5 * 10 ** (k - 1)])

    def num(c, e, neg=None):
        neg = r.random() < 0.4 if neg is None else neg
        return f"{'-' if neg else ''}{c}E{e:+d}"

    def at_adj(k, adj):  # a k-digit coefficient whose adjusted exponent is `adj`
        return coeff(k), adj - max(k, 1) + 1

    lens = [p - 1, p, p + 1, 1, r.randrange(1, p + 2)]
    adjs = [emin - 1, emin, emin + 1, 0, emax - 1, emax, emax + 1, r.randrange(emin, emax + 1)]
    if op in ("add", "subtract"):
        k = r.choice(lens)
        c, e = at_adj(k, r.choice(adjs))
        kind = r.randrange(5)
        if kind == 0:  # exact cancellation, or one unit away
            c2 = c + r.choice([0, 0, 1, -1]) if c > 1 else c
            same = (op == "add")
            return [num(c, e, False), num(c2, e, same)] if r.random() < 0.5 else [num(c, e, True), num(c2, e, not same)]
        if kind == 1:  # an exponent gap around the fast path's limit
            gap = r.choice([0, 1, 2, 39, 40, 41, p, p + 1, p + 2])
            return [num(c, e), num(coeff(r.choice(lens)), e - gap if r.random() < 0.5 else e + gap)]
        if kind == 2:  # a carry: 99..9 + 1 at the last place
            return [num(10 ** max(k, 1) - 1, e, False), num(r.choice([1, 5, 9]), e, op == "subtract")]
        if kind == 3:  # a zero operand
            return [num(0, r.choice([e, e - 3, etiny, etop, emax + 1])), num(c, e)] if r.random() < 0.5 \
                else [num(c, e), num(0, r.choice([e, e + 3, etiny - 1, etop + 1]))]
        return [num(c, e), num(coeff(r.choice(lens)), r.choice([etiny, etop, e, e - 1, emin, emax]))]
    if op == "multiply":
        k1 = r.randrange(1, p + 2)
        k2 = max(1, r.choice([p - k1, p - k1 + 1, p - k1 + 2, 1, r.randrange(1, p + 2)]))
        target = r.choice(adjs + [etiny, etop])
        e1 = r.randrange(min(emin, -5), max(emax, 5) + 1) if r.random() < 0.2 else target // 2
        c1, c2 = coeff(k1), coeff(k2)
        e2 = target - (e1 + k1 - 1) - (k2 - 1) + r.choice([0, 0, -1, 1])
        if r.random() < 0.1:
            c1 = 0
        return [num(c1, e1), num(c2, e2)]
    # quantize
    k = r.choice(lens)
    c, e = at_adj(k, r.choice(adjs))
    adj = e + max(k, 1) - 1
    qe = r.choice([e - 1, e, e + 1, e + 2, e + k, adj - p + 1, adj - p, adj - p + 2, emin, emax, etiny, etiny - 1,
                   emax + 1, etop, etop + 1])
    if r.random() < 0.05:
        c = 0
    return [num(c, e), f"1E{qe:+d}"]


def fast_rows(n: int = 8192, seed: int = 20261126) -> list:
    r = random.Random(seed)
    rows = []
    for i in range(n):
        op = ["add", "subtract", "multiply", "quantize"][i % 4]
        prec = r.choice([1, 2, 5, 9, 28, 28, r.randrange(1, 40)])
        emax = r.choice([999999, 96, 9, r.randrange(prec, 200)])
        d = {"prec": prec, "rounding": ROUNDINGS[(i // 4) % 8], "Emax": emax, "Emin": -r.choice([999999, 95, 9, emax]),
             "clamp": 1 if r.random() < 0.3 else 0, "traps": r.choice(FAST_TRAPS)}
        vals = fast_operands(r, d, op)
        ctx = new_context(d)
        for t in d["traps"]:
            ctx.traps[getattr(C, t)] = 1
        args = [C.Decimal(v, ctx) for v in vals]
        try:
            res = getattr(ctx, METHOD.get(op, op))(*args)
            out = {"ok": str(res), "flags": sorted(sig.__name__ for sig in SIGNALS if ctx.flags[sig])}
        except C.DecimalException as e:
            out = {"err": type(e).__name__, "conds": [c.__name__ for c in e.args[0]]}
        rows.append({"set": "fast", "id": f"fp{i}", "op": op, "ctx": d, "operands": vals, **out})
    return rows


# (the exponent catalogue of the `expbound` set: CPython's own limits, `mpdecimal.h`, and the JS number's edges)
MAX_EMAX, MIN_EMIN, MIN_ETINY = 999999999999999999, -999999999999999999, -1999999999999999997


def expbound_exponents() -> list:
    out = []
    for b in (2 ** 31, 2 ** 51, 2 ** 53, 2 ** 63, MAX_EMAX, MIN_EMIN, MIN_ETINY):
        for e in (b - 1, b, b + 1):
            for v in (e, -e):
                if v not in out:
                    out.append(v)
    return out


EXPB_COEFFS = ["1", "-1", "0", "1234567890123456789012345678", "12.5"]
EXPB_UNARY = ["abs", "minus", "plus", "apply", "copyabs", "copynegate", "tosci", "toeng"]
EXPB_BINARY = ["add", "subtract", "multiply", "divide", "divideint", "remainder", "divmod", "quantize", "compare",
               "copysign"]
EXPB_CONTEXTS = [
    {"prec": 28, "rounding": C.ROUND_HALF_EVEN, "Emax": 999999, "Emin": -999999, "clamp": 0,
     "traps": ["InvalidOperation", "DivisionByZero", "Overflow"]},
    {"prec": 28, "rounding": C.ROUND_HALF_UP, "Emax": MAX_EMAX, "Emin": MIN_EMIN, "clamp": 0, "traps": []},
    {"prec": 9, "rounding": C.ROUND_FLOOR, "Emax": MAX_EMAX, "Emin": MIN_EMIN, "clamp": 1, "traps": []},
    {"prec": 5, "rounding": C.ROUND_05UP, "Emax": 9, "Emin": -9, "clamp": 0, "traps": []},
]


def expbound_rows() -> list:
    rows = []
    k = 0

    def add(op, vals):
        nonlocal k
        d = EXPB_CONTEXTS[k % len(EXPB_CONTEXTS)]
        ctx = new_context(d)
        for t in d["traps"]:
            ctx.traps[getattr(C, t)] = 1
        try:
            args = [ctx.create_decimal(v) for v in vals] if op in ("tosci", "toeng") else [C.Decimal(v, ctx) for v in vals]
            if op == "divmod":
                res = [str(x) for x in ctx.divmod(*args)]
            else:
                res = str(getattr(ctx, METHOD.get(op, op))(*args))
            out = {"ok": res, "flags": sorted(sig.__name__ for sig in SIGNALS if ctx.flags[sig])}
        except C.DecimalException as e:
            out = {"err": type(e).__name__, "conds": [c.__name__ for c in e.args[0]]}
        # (the exponent limits as strings: JSON numbers above 2**53 do not survive JSON.parse)
        dj = {**d, "Emax": str(d["Emax"]), "Emin": str(d["Emin"])}
        rows.append({"set": "expbound", "id": f"eb{k}", "op": op, "ctx": dj, "operands": vals, **out})
        k += 1
    for e in expbound_exponents():
        for c in EXPB_COEFFS:
            x = f"{c}E{e:+d}"
            for op in EXPB_UNARY:
                add(op, [x])
            for y in ["7", "0.5", f"1E{-e:+d}", f"1E{e + 1:+d}", x, "1E+999999", "-Infinity"]:
                for op in EXPB_BINARY:
                    add(op, [x, y])
                    add(op, [y, x])
    # the lowercase exponent (`capitals=0`): Context.to_sci_string / to_eng_string read the context's own capitals
    # (`_decimal.c:ctx_mpd_to_sci`); only these two take it, a Decimal's str() reads the current context's
    for i, e in enumerate((2 ** 53, -(2 ** 53), MAX_EMAX, 5)):
        for op in ("tosci", "toeng"):
            _add_ctx(rows, k, op, [f"12.5E{e:+d}"], {**EXPB_CONTEXTS[i % len(EXPB_CONTEXTS)], "capitals": 0})
            k += 1
    return rows


def _add_ctx(rows: list, k: int, op: str, vals: list, d: dict) -> None:
    """One expbound row under the context `d` (the rotation of `add` aside)."""
    ctx = new_context(d)
    for t in d["traps"]:
        ctx.traps[getattr(C, t)] = 1
    try:
        args = [ctx.create_decimal(v) for v in vals]
        out = {"ok": str(getattr(ctx, METHOD[op])(*args)), "flags": sorted(sig.__name__ for sig in SIGNALS if ctx.flags[sig])}
    except C.DecimalException as e:
        out = {"err": type(e).__name__, "conds": [c.__name__ for c in e.args[0]]}
    dj = {**d, "Emax": str(d["Emax"]), "Emin": str(d["Emin"])}
    rows.append({"set": "expbound", "id": f"eb{k}", "op": op, "ctx": dj, "operands": vals, **out})


def encode(doc, fault_non_ascii: bool = False) -> str:
    """THE wire text: ASCII-only JSON (every non-ASCII code unit, lone surrogates included, as a `\\uXXXX` escape), so
    the bytes do not depend on the host's stdio encoding (a Windows pipe is the ANSI code page, e.g. cp1252).
    `fault_non_ascii` is the pipe control's planted fault: the raw text, which such a pipe cannot carry."""
    return json.dumps(doc, ensure_ascii=not fault_non_ascii)


def main(argv: list) -> None:
    # `--stdout-encoding ENC`: the Windows-pipe control (gate.mjs) re-wraps stdout in ENC (strict), the encoding a
    # piped stdout of `python -I` gets on that host; the bytes must equal the native run's.
    # `--fault-non-ascii`: the control's planted fault (the pre-fix wire), which must fail under cp1252.
    enc = argv[argv.index("--stdout-encoding") + 1] if "--stdout-encoding" in argv else None
    fault = "--fault-non-ascii" in argv
    C.setcontext(C.Context())  # the default context, as a fresh process has it
    doc = {"dectest": dectest_rows(), "random": random_rows(), "hash": hash_rows(), "format": format_rows(),
           "cmp": cmp_rows(), "trap": trap_rows(), "fromfloat": fromfloat_rows(), "fast": fast_rows(),
           "expbound": expbound_rows()}
    text = encode(doc, fault)
    if enc is not None:
        import io
        out = io.TextIOWrapper(sys.stdout.buffer, encoding=enc, errors="strict", newline="")
        out.write(text)
        out.flush()
        out.detach()
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main(sys.argv[1:])
