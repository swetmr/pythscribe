#!/usr/bin/env python3
"""The SHIPPING BINDING of C2TypeRepr's digit-limit revision (spec 15-10-26-lib-bigint-completion, H1 / R9).

Three legs per witness, never model<->model:
  (L) the Lean outcome -- `MODEL` below is the SAME outcome the row's `#guard` pins in
      verification/C2TypeRepr.lean (the guard text is required VERBATIM in the file: a drifted or deleted
      guard is RED);
  (C) live CPython 3.14 (PYTHS_ORACLE_PYTHON) on the witness program;
  (S) the SHIPPED path: `pyths run` on the same program (the inline runtime) and `pyths compile` + node
      (the npm package runtime, runtime/src).
Every row must agree on all legs: `ValueError` (the model's `none`) or the exact repr text.

Paired RED control: `--mutant unrevised` replaces the model leg with the UNREVISED statement's prediction
(`preservationC2` / `jsRepr_hybridInt_unlimited` read as claims about the default cell: always the string);
the 4301-digit rows must then go RED against the shipped repr (validation V-B5 (c)).

Usage: PYTHS_ORACLE_PYTHON="py -3.14" python verification/c2_digit_limit_binding.py [--mutant unrevised]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests" / "differential" / "bigint"))
import lanes as L  # noqa: E402

sys.set_int_max_str_digits(0)  # this script builds the expected 4301-digit texts itself (the oracle runs separately)
LEAN = REPO / "verification" / "C2TypeRepr.lean"
SCRATCH = REPO / "target" / "c2_digit_limit_binding"
PRELUDE = "import sys\ndef t(f):\n    try:\n        return repr(f())\n    except ValueError:\n        return 'ValueError'\n"

# id -> (setup, expression whose repr is taken, the #guard text in C2TypeRepr.lean, MODEL outcome)
# MODEL: "ValueError" for the guard's `none`; otherwise the CPython-repr string the guard's `some` pins.
ROWS = [
    ("int_4301", "", "10**4300",
     "#guard jsReprAt 4300 (lowerB (.pint (10 ^ 4300))) == none", "ValueError"),
    ("neg_int_4301", "", "-10**4300",
     "#guard jsReprAt 4300 (lowerB (.pint (-(10 ^ 4300)))) == none", "ValueError"),
    ("list_4301", "", "[1, 10**4300]",
     "#guard jsReprAt 4300 (lowerB (.plist [.pint 1, .pint (10 ^ 4300)])) == none", "ValueError"),
    ("dict_4301", "", "{1: 10**4300}",
     "#guard jsReprAt 4300 (lowerB (.pdict [(.pint 1, .pint (10 ^ 4300))])) == none", "ValueError"),
    ("tuple_4301", "", "(10**4300,)",
     "#guard reprRefAt 4300 (.ptuple [.pint (10 ^ 4300)]) == none", "ValueError"),
    ("int_4300", "", "10**4299",
     "#guard jsReprAt 4300 (lowerB (.pint (10 ^ 4299))) == some (toString ((10 : Int) ^ 4299))", str(10**4299)),
    ("int_4301_cell5000", "sys.set_int_max_str_digits(5000)", "10**4300",
     "#guard jsReprAt 5000 (lowerB (.pint (10 ^ 4300))) == some (toString ((10 : Int) ^ 4300))", str(10**4300)),
    ("list_4301_unlimited", "sys.set_int_max_str_digits(0)", "[10**4300]",
     '#guard jsReprAt 0 (lowerB (.plist [.pint (10 ^ 4300)])) == some ("[" ++ toString ((10 : Int) ^ 4300) ++ "]")',
     "[" + str(10**4300) + "]"),
    ("mixed_small", "", "[8.0, 9007199254740993]",
     '#guard jsReprAt 4300 (lowerB (.plist [.pfloat 8, .pint 9007199254740993])) == some "[8.0, 9007199254740993]"',
     "[8.0, 9007199254740993]"),
]


def unrevised(row) -> str:
    """The UNREVISED statement's prediction: the limit-free repr string (it never raises)."""
    _, setup, expr, _, model = row
    if model != "ValueError":
        return model
    # eval of a FIXED, in-file witness expression (no external input); this process is unlimited
    return repr(eval(expr))  # noqa: S307


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mutant", choices=["unrevised"])
    a = ap.parse_args()
    lean = LEAN.read_text(encoding="utf-8")
    prog_lines = [PRELUDE]
    bad = 0
    for rid, setup, expr, guard, _ in ROWS:
        if guard not in lean:
            print(f"RED {rid}: the pinned #guard is missing from C2TypeRepr.lean (statement drift): {guard}")
            bad += 1
        block = (setup + "\n" if setup else "") + f"print({rid!r}, t(lambda: {expr}))\n"
        if setup:
            block += "sys.set_int_max_str_digits(4300)\n"
        prog_lines.append(block)
    prog = "".join(prog_lines)
    want = L.oracle(prog, SCRATCH / "oracle")
    got_js, _ = L.lane_js(prog, SCRATCH / "js")
    got_pkg, _ = L.lane_pkg(prog, SCRATCH / "pkg")

    def table(out):
        res = {}
        for line in out.splitlines():
            k, _, v = line.partition(" ")
            res[k] = v
        return res

    c, sj, sp = table(want), table(got_js), table(got_pkg)
    for row in ROWS:
        rid = row[0]
        model = unrevised(row) if a.mutant == "unrevised" else row[4]
        m = model
        legs = {"lean": m, "cpython": c.get(rid), "pyths-run": sj.get(rid), "pyths-pkg": sp.get(rid)}
        if len(set(legs.values())) != 1:
            bad += 1
            short = {k: (v if v is None or len(v) < 60 else v[:28] + "..." + f"<{len(v)} chars>") for k, v in legs.items()}
            print(f"RED {rid}: {short}")
        else:
            print(f"ok  {rid}: {m if len(m) < 40 else m[:20] + '...'}")
    print(f"C2 digit-limit binding ({len(ROWS)} rows, mutant {a.mutant}): " + ("GREEN" if bad == 0 else f"RED ({bad})"))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
