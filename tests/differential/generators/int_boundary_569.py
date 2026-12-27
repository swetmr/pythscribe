"""The worked example of a diffkit generator (tests/differential/README.md "Adding a generator"): n569's P3 axis,
the generated 2**53 boundary rows, ported from `pbt_int_repr_569.py` (cloud/n569-intrepr e6b19bb8, `P3_BUILD`,
`P3_OUTER`, `p3_cases()`: copied verbatim, so the ids, the expressions and their order are n569's).

  +-2**53 + k (k in -3..3), each built 9 ways (arithmetic, shift, a float product through int(), a literal, a
  variable, an identity call, a container element) x 31 outer forms (* + - & | ^ // % ** << >> unary -, a float
  mix, bool mixes, comparisons, divmod, copysign of the product) = 2 x 9 x 7 x 31 = 3906 cases, ONE program per lane.

Lanes: `compile` (the package runtime) and `run` (the inline runtime), as n569 ran them. Everything else (the
observer, the id protocol, main vs head, the classification) is the toolkit's:

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/int_boundary_569.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/int_boundary_569.py \
      --main-pyths <main pyths> --main-repo <main tree>

PINS: the cases where the build under test is KNOWN to differ from CPython carry the exact observation, with a
reason, in `int_boundary_569.pins.json` (empty when every case equals CPython); `diffkit run` replays them value
for value.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

PINS = HERE / "int_boundary_569.pins.json"

# --- verbatim from pbt_int_repr_569.py (n569 r8) -------------------------------------------------------------------
PRE = "import math, operator\nx0 = 0\nxm = -7\nb0 = False\nxb = 9007199254740991 + 1\nxn = -9007199254740991 - 1\n" \
      "def _id(v):\n    return v\n"

P3_BUILD = {
    +1: ["(9007199254740991 + 1)", "(9007199254740993 - 1)", "(4503599627370496 * 2)", "(1 << 53)",
         "int(4503599627370496.0 * 2.0)", "9007199254740992", "xb", "_id(9007199254740992)", "[9007199254740992][0]"],
    -1: ["(-9007199254740991 - 1)", "(-9007199254740993 + 1)", "(-4503599627370496 * 2)", "(-(1 << 53))",
         "int(-4503599627370496.0 * 2.0)", "-9007199254740992", "xn", "_id(-9007199254740992)", "[-9007199254740992][0]"],
}
P3_OUTER = ["({v} * 0)", "(0 * {v})", "({v} * 1)", "({v} * -1)", "({v} + 0)", "(-5 + {v})", "({v} - {v})",
            "({v} - 1)", "(1 - {v})", "({v} * 2 - {v})", "(({v} * 0) + 1)", "({v} & 7)", "({v} | 0)", "({v} ^ 1)",
            "(7 & {v})", "({v} // 3)", "({v} % 7)", "(-{v})", "({v} ** 1)", "({v} << 1)", "({v} >> 1)",
            "int({v} * -0.5)", "({v} + 0.5)", "({v} * 0.0)", "({v} * True)", "({v} + False)", "(True + {v})",
            "({v} == 9007199254740992)", "({v} < 9007199254740993)", "divmod({v}, 5)[1]",
            # r8 (Codex r7 witness): the sign of a NaN / zero through the product, observed by copysign as well
            "math.copysign(1.0, {v} * 1)"]


def p3_cases():
    out = []
    for sign, builds in P3_BUILD.items():
        for b in builds:
            for k in range(-3, 4):
                v = b if k == 0 else f"({b} {'+' if k > 0 else '-'} {abs(k)})"
                out += [o.format(v=v) for o in P3_OUTER]
    return out
# --- end verbatim ---------------------------------------------------------------------------------------------------


def cases():
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    for i, e in enumerate(p3_cases()):
        cid = f"P3.{i:04d}"
        yield diffkit.case(cid, e, setup=PRE, lanes=("compile", "run"), group="P3", label=f"P3 {e}",
                           pins=pins.get(cid, {}))
