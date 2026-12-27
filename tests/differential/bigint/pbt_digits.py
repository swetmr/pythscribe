#!/usr/bin/env python3
"""V-B5: I6, the int<->str digit limit, ONE rule for every sink -- generated from the I6 census.

    PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/bigint/pbt_digits.py [--lanes js,pkg]
        [--mutant NAME] [--json out.json]

Every int->text and text->int sink of the census (requirements I6) x values of exactly 4300 and 4301
digits x both signs (plus a non-round value of each length, Hypothesis-drawn), each printed as the
output's LENGTH or `ValueError: <message>`, vs CPython; the unlimited sinks (hex/bin/oct, `%x`, `:b`/`:x`,
`int(s, 16)`, Decimal, `float(s)`) at 5000 digits must NOT raise; the `set_int_max_str_digits` boundary
rows; and the same sinks after `set_int_max_str_digits(5000)` (one cell, both directions).

Paired negative controls (--mutant, pkg lane on a patched runtime copy; each must go RED):
  repr | format | json_scalar | json_key | fraction_str | fraction_parse | int_parse
      one sink drops its limit (a direct conversion)            -> that sink's 4301-digit rows RED (a)
  hexlimit   the limit applied to a power-of-two base            -> the unlimited rows RED (b)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanes as L  # noqa: E402

SEED = 20261018
sys.set_int_max_str_digits(0)  # this generator writes the 4301/5000-digit texts itself
SCRATCH = L.REPO / "target" / "bigint_pbt_digits"

# (name, expression over `x` (an int) or `s` (its decimal text) / `sb` (bytes) / `sh` (hex text))
INT_TO_TEXT = [
    ("str", "str(x)"), ("repr", "repr(x)"), ("ascii", "ascii(x)"),
    ("format", "format(x)"), ("format_d", "format(x, 'd')"), ("format_n", "format(x, 'n')"),
    ("format_comma", "format(x, ',')"), ("format_under", "format(x, '_')"), ("format_width", "format(x, '>5000')"),
    ("pct_d", "'%d' % x"), ("pct_i", "'%i' % x"), ("pct_u", "'%u' % x"), ("pct_s", "'%s' % x"),
    ("pct_r", "'%r' % x"), ("pct_a", "'%a' % x"), ("str_format", "'{}'.format(x)"),
    ("str_format_r", "'{!r}'.format(x)"), ("str_format_d", "'{:d}'.format(x)"),
    ("fstr", "f'{x}'"), ("fstr_s", "f'{x!s}'"), ("fstr_r", "f'{x!r}'"), ("fstr_a", "f'{x!a}'"),
    ("fstr_d", "f'{x:d}'"), ("fstr_comma", "f'{x:,}'"),
    ("list_str", "str([x])"), ("tuple_repr", "repr((x,))"), ("dict_key_repr", "repr({x: 1})"),
    ("dict_val_repr", "repr({1: x})"), ("set_repr", "repr({x})"),
    ("json_dumps", "json.dumps(x)"), ("json_dumps_list", "json.dumps([x])"),
    ("json_dumps_key", "json.dumps({x: 1})"),
    ("fraction_str", "str(Fraction(x))"), ("fraction_repr", "repr(Fraction(x))"),
    ("fraction_str_den", "str(Fraction(1, x))"),
]
TEXT_TO_INT = [
    ("int_s", "int(s)"), ("int_s7", "int(s7, 7)"), ("int_bytes", "int(sb)"), ("json_loads", "json.loads(s)"),
    ("fraction_parse", "Fraction(s)"), ("fraction_parse_ratio", "Fraction(s + '/7')"),
]
UNLIMITED = [
    ("hex", "hex(x)"), ("bin", "bin(x)"), ("oct", "oct(x)"), ("pct_x", "'%x' % x"),
    ("format_b", "format(x, 'b')"), ("format_x", "format(x, 'x')"), ("int_s16", "int(sh, 16)"),
    ("decimal", "Decimal(x)"), ("decimal_str", "str(Decimal(x))"), ("float_s", "float(s)"),
]
SETTERS = [("set0", "sys.set_int_max_str_digits(0)"), ("set640", "sys.set_int_max_str_digits(640)"),
           ("set639", "sys.set_int_max_str_digits(639)"), ("set4300", "sys.set_int_max_str_digits(4300)")]


def gen_values():
    from hypothesis import given, settings, strategies as st, HealthCheck
    got = []

    @settings(max_examples=6, derandomize=True, database=None, deadline=None,
              suppress_health_check=list(HealthCheck))
    @given(st.integers(1, 8), st.integers(0, 10**40))
    def collect(lead, tail):
        got.append((lead, tail))

    collect()
    vals = {}
    for digits in (4300, 4301):
        vals[f"pow{digits}"] = 10 ** (digits - 1)
        lead, tail = got[digits % len(got)]
        vals[f"gen{digits}"] = lead * 10 ** (digits - 1) + tail
    return vals


def program(vals, setup=""):
    lines = ["import sys", "import json", "from fractions import Fraction", "from decimal import Decimal",
             setup,
             "def t(f):",
             "    try:",
             "        r = f()",
             "        return str(len(r)) if isinstance(r, str) else ('int' if isinstance(r, int) else type(r).__name__)",
             "    except ValueError as e:",
             "        return 'ValueError: ' + str(e)",
             ]
    for vname, v in vals.items():
        for sign, sv in (("pos", v), ("neg", -v)):
            lines.append(f"x = int('{sv:x}', 16)")
            # the text of x, written as a literal (converting x would itself be a sink under test)
            lines.append(f"s = '{sv}'")
            lines.append("s7 = '1' * len(s.lstrip('-'))")
            lines.append("sb = s.encode()")
            lines.append(f"sh = '{sv:x}'")
            for name, expr in INT_TO_TEXT + TEXT_TO_INT:
                lines.append(f"print('{vname}.{sign}.{name}', t(lambda: {expr}))")
    big = 10 ** 4999
    lines.append(f"x = int('{big:x}', 16)")
    lines.append(f"s = '{big}'")
    lines.append(f"sh = '{big:x}'")
    for name, expr in UNLIMITED:
        lines.append(f"print('u5000.{name}', t(lambda: {expr}))")
    return "\n".join(lines) + "\n"


SETTER_PROG = """import sys
def t(f):
    try:
        f()
        return 'ok ' + str(sys.get_int_max_str_digits())
    except ValueError as e:
        return 'ValueError: ' + str(e)
""" + "".join(f"print('{n}', t(lambda: {e}))\n" for n, e in SETTERS)

MUTANTS = {
    "repr": [("operators.js", "    if (typeof obj === \"bigint\") return __pyIntToDec(obj); // I6: THE int->text authority",
              "    if (typeof obj === \"bigint\") return obj.toString();")],
    "format": [("runtime.js", "            digits = radix === 10 ? __pyIntToDec(n) : n.toString(radix);",
                "            digits = n.toString(radix);")],
    "json_scalar": [("stdlib/json.js", "    if (typeof v === \"bigint\") return __pyIntToDec(v); // I6: THE int->text authority",
                     "    if (typeof v === \"bigint\") return v.toString();")],
    "json_key": [("stdlib/json.js", "    if (typeof k === \"bigint\") return __pyIntToDec(k); // I6: THE int->text authority",
                  "    if (typeof k === \"bigint\") return k.toString();")],
    "fraction_str": [("stdlib/fractions.js",
                      "        return this.#d === 1n ? __pyIntToDec(this.#n) : `${__pyIntToDec(this.#n)}/${__pyIntToDec(this.#d)}`;",
                      "        return this.#d === 1n ? `${this.#n}` : `${this.#n}/${this.#d}`;")],
    "fraction_parse": [("stdlib/fractions.js", "        __pyIntTextLimit(intPart.length); // I6: CPython int()s each digit group separately\n", "")],
    "int_parse": [("operators.js", "    if ((b & (b - 1)) !== 0) __pyIntTextLimit(ndigits); // I6: THE limit cell (sys.set_int_max_str_digits)", "")],
    "hexlimit": [("runtime.js", "            digits = radix === 10 ? __pyIntToDec(n) : n.toString(radix);",
                  "            digits = radix === 10 ? __pyIntToDec(n) : (__pyIntToDec(n), n.toString(radix));")],
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lanes", default="js,pkg")
    ap.add_argument("--mutant", choices=sorted(MUTANTS))
    ap.add_argument("--json")
    a = ap.parse_args()
    t0 = time.time()
    vals = gen_values()
    lanes = a.lanes.split(",")
    rt = L.RUNTIME_DIR
    if a.mutant:
        rt = L.mutant_runtime(SCRATCH / f"mut_{a.mutant}", MUTANTS[a.mutant])
        lanes = ["pkg"]
    jobs = [("default", program(vals)), ("cell5000", program(vals, "sys.set_int_max_str_digits(5000)")),
            ("setters", SETTER_PROG)]
    report = {"seed": SEED, "values": {k: len(str(v)) for k, v in vals.items()}, "mutant": a.mutant, "jobs": {}}
    bad_total = lines = 0
    for name, prog in jobs:
        w = SCRATCH / (a.mutant or "base") / name
        want = L.oracle(prog, w / "oracle")
        lines += len(want.splitlines())
        res = {}
        for lane in lanes:
            got = (L.lane_js(prog, w / "js") if lane == "js" else L.lane_pkg(prog, w / "pkg", runtime_dir=rt))[0]
            bad, shown = L.compare_lines(want, got, limit=8)
            res[lane] = {"mismatches": bad, "first": shown}
            bad_total += bad
            if bad:
                print(f"RED {name} [{lane}]: {bad} lines differ")
                for sh in shown:
                    print("    " + sh[:300])
        report["jobs"][name] = res
    report["oracle_lines"] = lines
    report["mismatches"] = bad_total
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"V-B5: seed {SEED}, {len(INT_TO_TEXT)} int->text + {len(TEXT_TO_INT)} text->int sinks x "
          f"{2 * len(vals)} values + {len(UNLIMITED)} unlimited + {len(SETTERS)} setter rows, cells default/5000, "
          f"lanes {lanes}, mutant {a.mutant}: {lines} oracle lines, {bad_total} mismatches -> "
          f"{'GREEN' if bad_total == 0 else 'RED'} ({round(time.time() - t0, 1)}s)")
    return 0 if bad_total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
