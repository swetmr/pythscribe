#!/usr/bin/env python3
"""The CPython reference of `pyths_numtext` (spec 22-10-26-lib-a4-string-subset, plan A4-F F.1; gate V-A4-10's native leg).

    py -3.14 crates/pyths_numtext/tests/gen_reference.py           # (re)write tests/reference.jsonl
    py -3.14 crates/pyths_numtext/tests/gen_reference.py --check   # RED unless the committed file is byte-identical
                                                                    # to a fresh generation under the live oracle

Run under the pinned oracle CPython 3.14.7 (asserted). Every row is DETERMINISTIC (one seeded generator), so the
committed file is a pure function of (this script, the oracle). Rows, one JSON object per line:

  {"t":"fmt","k":K,"v":V,"c":C,"s":SPEC,"r":R}   format(value, SPEC); C=1: format(str(value), SPEC)
       K: "i" int (V decimal text) | "f" float (V = 16 hex digits of the bits) | "b" bool (V 0/1) | "s" str (V the
       text) | "n" None.   R: ["ok", the text] | ["err", exception type name]
  {"t":"pf","s":TEXT,"r":["ok", BITS_HEX] | ["err"]}            float(TEXT)  (TEXT is ASCII)
  {"t":"pi","s":TEXT,"b":BASE,"r":["ok", DEC] | ["big"] | ["err"]}   int(TEXT, BASE) (big: valid, outside i64)

The generator draws: floats from BIT PATTERNS (subnormals, +-0.0, +-inf, nan, powers of 2 and 10 and their
neighbours, exact ties k/2^m at every printed precision, the 1e16 / 1e-5 / 1e21 thresholds, huge and tiny exponents)
x every presentation x precision 0..20 x width x fill (incl. non-ASCII) x align x sign x '#' x '0' x ',' / '_';
i64 edges x d/b/o/x/X/float presentations x grouping x width; str (non-ASCII, astral) x width / precision / align;
specs CPython rejects for the operand type (the codec must refuse them); the float()/int() ASCII grammar.
"""
from __future__ import annotations

import json
import math
import random
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "reference.jsonl"
SEED = 20261029
WANT = "3.14.7"


def bits(x: float) -> str:
    return struct.pack(">d", x).hex()


def from_bits(h: str) -> float:
    return struct.unpack(">d", bytes.fromhex(h))[0]


def cps(s: str) -> list[int]:
    return [ord(c) for c in s]


def run(fn):
    try:
        return ["ok", fn()]
    except Exception as e:  # noqa: BLE001 -- the reference records CPython's exception TYPE
        return ["err", type(e).__name__]


FILLS = ["", "<", ">", "^", "=", "*<", "*>", "*^", "*=", "é^", "0=", "0<", " >", "𝔸>", "_<", ",>"]
SIGNS = ["", "+", "-", " "]
ALTS = ["", "#"]
ZEROS = ["", "0"]
WIDTHS = ["", "1", "5", "8", "12", "17", "26"]
GROUPS = ["", ",", "_"]
PRECS = ["", ".0", ".1", ".2", ".3", ".4", ".6", ".9", ".12", ".15", ".16", ".17", ".20"]
FTYPES = ["", "e", "E", "f", "F", "g", "G", "%"]
ITYPES = ["", "d", "b", "o", "x", "X", "e", "f", "g", "%", "E", "G", "F"]
BAD = ["z", "z.2f", ".2,f", ".3_f", "n", "c", "s", ".2d", "#s", "+s", "=5s", ",s", "q", "5.", "..2", ",_", "_,", "x5",
       "05,.2z", ".2fs", "{}", "%%", "+-5", "5x2"]


def spec_of(r: random.Random, types) -> str:
    return (r.choice(FILLS) + r.choice(SIGNS) + r.choice(ALTS) + r.choice(ZEROS) + r.choice(WIDTHS)
            + r.choice(GROUPS) + r.choice(PRECS) + r.choice(types))


def special_floats() -> list[float]:
    xs = [0.0, -0.0, math.inf, -math.inf, math.nan, -math.nan, 5e-324, -5e-324, 2.2250738585072014e-308,
          2.225073858507201e-308, 1.7976931348623157e308, -1.7976931348623157e308, 0.1, 0.2, 0.3, 1 / 3, 2 / 3,
          0.5, 1.5, 2.5, 3.5, -2.5, 0.125, 0.375, 2.675, 1.005, 1234567.891, 9.995, 9.9995, 0.05, 0.15, 0.25, 0.35,
          123456789.0, 1e100, 1e-100, 1e300, 1e-300, 1e308, 4.35, 1.25, 1.45, 999999.5, 0.9999995, 99.5, 9.5]
    for e in range(-25, 26):
        p = 10.0 ** e
        xs += [p, math.nextafter(p, math.inf), math.nextafter(p, 0.0), -p]
    for e in (-1074, -1022, -1000, -100, -53, -52, -1, 0, 1, 52, 53, 54, 63, 64, 100, 1000, 1023):
        xs += [2.0 ** e]
    for m in range(1, 9):  # exact ties k / 2^m
        for k in range(1, 2 ** m, 2):
            xs += [k / 2 ** m, 7 + k / 2 ** m, 123 + k / 2 ** m]
    return xs


def random_float(r: random.Random) -> float:
    c = r.random()
    if c < 0.45:
        while True:
            x = struct.unpack(">d", r.getrandbits(64).to_bytes(8, "big"))[0]
            if not math.isnan(x):
                return x
    if c < 0.75:
        return round(r.uniform(-1e7, 1e7), r.randint(0, 9))
    if c < 0.9:
        return r.uniform(-2, 2) * 10.0 ** r.randint(-30, 30)
    return r.randint(-10 ** 6, 10 ** 6) / 2 ** r.randint(0, 12)


INT_EDGES = [0, 1, -1, 7, -7, 9, 10, 99, 100, 255, -255, 999, 1000, -1000, 1234, 12345, 123456, 1234567, 2 ** 31 - 1,
             -2 ** 31, 2 ** 32, 2 ** 53, 2 ** 53 + 1, -2 ** 53 - 1, 2 ** 63 - 1, -2 ** 63, -2 ** 63 + 1, 10 ** 18,
             -(10 ** 18), 4096, 65535, 0xDEADBEEF]

STRS = ["", "a", "ab", "abc", "hello world", "é", "éa", "aé", "日本語", "𝔸", "a𝔸b", "\x00", "ñandú", "x" * 30,
        "é" * 7, "﻿", "á"]


def fmt_rows(r: random.Random) -> list[dict]:
    rows = []
    fl = special_floats() + [random_float(r) for _ in range(900)]

    def add_float(x, s, c=0):
        rows.append({"t": "fmt", "k": "f", "v": bits(x), "c": c, "s": s,
                     "r": run(lambda: format(str(x), s) if c else format(x, s))})

    def add_int(i, s, c=0):
        rows.append({"t": "fmt", "k": "i", "v": str(i), "c": c, "s": s,
                     "r": run(lambda: format(str(i), s) if c else format(i, s))})

    for x in fl:  # str / repr of every float, and the core presentations at every precision 0..20
        add_float(x, "")
    for x in special_floats()[:80]:
        for p in range(0, 21):
            for t in ("f", "e", "g", "%", ""):
                add_float(x, f".{p}{t}")
    for _ in range(7000):
        add_float(r.choice(fl), spec_of(r, FTYPES))
    for _ in range(600):
        add_float(r.choice(fl), r.choice(FILLS) + r.choice(WIDTHS) + r.choice(PRECS), 1)  # !s / !r then a str spec
    ints = INT_EDGES + [r.randint(-2 ** 63, 2 ** 63 - 1) for _ in range(150)] + [r.randint(-99999, 99999)
                                                                                 for _ in range(150)]
    for i in ints:
        add_int(i, "")
    for _ in range(5000):
        t = r.choice(ITYPES)
        s = (r.choice(FILLS) + r.choice(SIGNS) + r.choice(ALTS) + r.choice(ZEROS) + r.choice(WIDTHS)
             + r.choice(GROUPS) + (r.choice(PRECS) if t in "efg%EGF" and t else "") + t)
        add_int(r.choice(ints), s)
    for _ in range(300):
        add_int(r.choice(ints), r.choice(FILLS) + r.choice(WIDTHS) + r.choice(PRECS), 1)
    for b in (True, False):
        for s in ["", "d", ">6", "x", "#b", "+", "05", ".2f", "e", "%", "^7", ",", "s", ".3"]:
            rows.append({"t": "fmt", "k": "b", "v": int(b), "c": 0, "s": s, "r": run(lambda: format(b, s))})
            rows.append({"t": "fmt", "k": "b", "v": int(b), "c": 1, "s": s, "r": run(lambda: format(str(b), s))})
    for s in ["", ">5", "s", "^9", "x"]:
        rows.append({"t": "fmt", "k": "n", "v": 0, "c": 0, "s": s, "r": run(lambda: format(None, s))})
        rows.append({"t": "fmt", "k": "n", "v": 0, "c": 1, "s": s, "r": run(lambda: format(str(None), s))})
    sfills = ["", "<", ">", "^", "*<", "é>", "𝔸^", "0<", "0>"]
    for st in STRS:
        for _ in range(60):
            s = r.choice(sfills) + r.choice(["", "0"]) + r.choice(WIDTHS) + r.choice(["", ".0", ".1", ".2", ".5"]) \
                + r.choice(["", "s"])
            rows.append({"t": "fmt", "k": "s", "v": st, "c": 0, "s": s, "r": run(lambda: format(st, s))})
    for b in BAD:  # specs CPython rejects (or 3.10-3.14 disagree on): the codec must refuse every one
        for k, v, val in (("f", bits(1.5), 1.5), ("i", "42", 42), ("s", "ab", "ab")):
            rows.append({"t": "fmt", "k": k, "v": v, "c": 0, "s": b, "r": run(lambda: format(val, b))})
    return rows


PF_TOKENS = ["0", "1", "5", "9", "12", "007", ".", "e", "E", "+", "-", "_", " ", "\t", "\n", "\x0b", "\x1c", "inf",
             "INF", "nan", "NaN", "infinity", "x", "a", "1e5", "1_000", "e-3", "E+10", "\x00", "j", "999999999999"]


def pf_rows(r: random.Random) -> list[dict]:
    rows = []
    texts = set()
    for _ in range(5000):
        texts.add("".join(r.choice(PF_TOKENS) for _ in range(r.randint(0, 6))))
    for _ in range(1500):  # well-formed random decimals (dec2flt's hard cases: long mantissas, ties, extremes)
        m = "".join(r.choice("0123456789") for _ in range(r.randint(1, 40)))
        cut = r.randint(0, len(m))
        t = m[:cut] + "." + m[cut:] if r.random() < 0.7 else m
        if r.random() < 0.6:
            t += r.choice("eE") + r.choice(["", "+", "-"]) + str(r.randint(0, 400))
        if r.random() < 0.2:
            t = "_".join(t[i:i + 3] for i in range(0, len(t), 3))
        texts.add(r.choice(["", "-", "+"]) + t)
    texts |= {"", " ", "1", "-0", "+0.0", "1.", ".5", "1.e5", ".e5", "e5", "1e", "1e+", "inf", "-inf", "+Infinity",
              "infinit", "nan", "-nan", "+NAN", "nan(1)", "1_0", "_1", "1_", "1__0", "1_.5", "1._5", "1e_5", "1_e5",
              " 1.5 ", "\t1\n", "1 2", "0x10", "1e400", "-1e400", "1e-400", "2.2250738585072011e-308",
              "4.9406564584124654e-324", "2.4703282292062327e-324", "2.4703282292062328e-324",
              "9007199254740993", "179769313486231580793728971405303415079934132710037826936173778980444968292764750946649"
              "017977587207096330286416692887910946555547851940402630657488671505820681908902000708383676273854845817711"
              "531764475730270069855571366959622842914819860834936475292719074168444365510704342711559699508093042880177"
              "90400.0"}
    for t in sorted(texts):
        def one():
            v = float(t)
            return bits(v)
        try:
            rows.append({"t": "pf", "s": t, "r": ["ok", one()]})
        except ValueError:
            rows.append({"t": "pf", "s": t, "r": ["err"]})
    return rows


PI_TOKENS = ["0", "1", "7", "9", "a", "f", "z", "Z", "x", "X", "o", "b", "B", "_", "+", "-", " ", "\t", "0x", "0o",
             "0b", "00", "12", "ff", "\x00", "\x1c", "999999999999999999999"]
BASES = [0, 2, 8, 10, 16, 36, 1, 37, 3]


def pi_rows(r: random.Random) -> list[dict]:
    rows = []
    cases = set()
    for _ in range(6000):
        cases.add(("".join(r.choice(PI_TOKENS) for _ in range(r.randint(0, 5))), r.choice(BASES)))
    for t in ["", "0", "-0", "+7", " 12 ", "0x_ff", "0x__ff", "0_0", "0_7", "00", "010", "0b101", "0o17", "0xFF",
              "9223372036854775807", "9223372036854775808", "-9223372036854775808", "-9223372036854775809",
              "1_000_000", "_1", "1_", "1__0", "z", "Z0", "0x"]:
        for base in (0, 10, 16, 36, 2, 8):
            cases.add((t, base))
    for t, base in sorted(cases):
        try:
            v = int(t, base)
            res = ["ok", str(v)] if -2 ** 63 <= v < 2 ** 63 else ["big"]
        except ValueError:
            res = ["err"]
        rows.append({"t": "pi", "s": t, "b": base, "r": res})
    return rows


def generate() -> bytes:
    if sys.version.split()[0] != WANT:
        raise SystemExit(f"gen_reference: run under the pinned oracle CPython {WANT} (this is {sys.version.split()[0]})")
    r = random.Random(SEED)
    rows = fmt_rows(r) + pf_rows(r) + pi_rows(r)
    return ("\n".join(json.dumps(x, ensure_ascii=True, separators=(",", ":")) for x in rows) + "\n").encode("ascii")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    data = generate()
    if "--check" in argv:
        old = OUT.read_bytes() if OUT.is_file() else b""
        if old != data:
            print(f"numtext-reference: RED -- {OUT.name} differs from a fresh generation under CPython {WANT} "
                  f"({len(old)} vs {len(data)} bytes); regenerate it", file=sys.stderr)
            return 1
        print(f"numtext-reference: OK -- {OUT.name} ({data.count(b'\n')} rows) is fresh under CPython {WANT}")
        return 0
    OUT.write_bytes(data)
    print(f"gen_reference: wrote {OUT} ({data.count(b'\n')} rows, {len(data)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
