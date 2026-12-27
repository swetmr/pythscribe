"""Generate corpus.d/pypow_specials.json -- CPython-pinned SPOT rows for the float power authority
(#pypow-specials: runtime/src/operators.js __pyFloatPow, CPython float_pow / math_pow), driven through
the SHIPPED compile path by run.mjs.

The silent wrong values this closes (all on main bdc5b520, plain-JS runtime):
  * 1.0 ** nan, (-1.0) ** inf, 1.0 ** -inf answered nan (JS `**`); CPython: 1.0
  * a statically float pair lowered to a BARE JS `**`: 0.0 ** -1.0 answered inf (CPython
    ZeroDivisionError), 1e300 ** 2.0 answered inf (OverflowError), (-8.0) ** 0.5 answered nan
  * 0.0 ** -inf raised ZeroDivisionError on the helper path (CPython: inf)
  * math.pow followed JS Math.pow: math.pow(1.0, nan) nan, math.pow(0.0, -1.0) inf (CPython ValueError
    "math domain error"), math.pow(-8.0, 0.5) nan (ValueError), math.pow(1e300, 2.0) inf
    (OverflowError "math range error")

Every row crosses one arm of the contract with the whole special-value grid YS:
  bare   `x ** y_i` on module-level float names (the codegen's statically-float lowering)
  dyn    an unannotated `a ** b` (the helper path, no float-context flag)
  math   math.pow(x, y)
  sinks  pow(x, y), pow(x, y, None), operator.pow(x, y), `a **= b`
  int    an int / bool base with a float exponent (int.__pow__ declines to float_pow)
  iexp   a float base with an int / bool exponent
  rand   random.weibullvariate's (-log u) ** (1/beta) arm (the stdlib's plain-Number power)
A negative base to a non-integer power is complex in CPython; the runtime raises there (a LOUD
pre-existing divergence, backlog), so those cells are left out of the grid rows and pinned by the
`neg_frac_loud` row of tests/differential/pow_specials_pbt.py instead.

The grid bases are chosen so every finite result is EXACT (0.25 ** 0.5, 4.0 ** -0.5, 2.0 ** -1074):
the plain-JS exponentiation is V8's, not correctly rounded (2.0 ** -0.5 is one ulp off CPython's
libm), a last-ulp accuracy gap outside this special-value contract (the WASM path's #534 pow is CR).

Run with the pinned oracle:  py -3.14 tests/differential/gen_pypow_spots.py
"""
import json
import pathlib

XS = ["0.0", "-0.0", "1.0", "-1.0", "inf", "-inf", "nan", "0.25", "-0.5", "4.0", "-2.0", "-3.0",
      "1e-300", "1e300", "-1e300", "5e-324"]
YS = ["0.0", "-0.0", "1.0", "-1.0", "inf", "-inf", "nan", "0.5", "-0.5", "2.0", "-2.0", "3.0", "-3.0",
      "1e300", "-1e300", "9007199254740991.0", "1e-300"]
INTS = ["0", "1", "-1", "4", "-2", "True", "False"]
IEXP = ["0", "1", "-1", "2", "-2", "3", "-3", "1023", "-1074", "True", "False"]

HEAD = (
    "import math\nimport operator\nimport random\n"
    "nan = float('nan')\ninf = float('inf')\n"
    "def _p(f):\n"
    "    try:\n"
    "        return repr(f())\n"
    "    except BaseException as e:\n"
    "        return type(e).__name__ + ': ' + str(e)\n"
    "def D(a, b):\n    return a ** b\n"
    "def I(a, b):\n    a **= b\n    return a\n"
)


def is_neg_frac(x, y):
    xv, yv = float(x.replace("inf", "1e999")), float(y.replace("inf", "1e999"))
    return xv < 0 and xv != float("-inf") and yv == yv and abs(yv) != float("inf") and yv != int(yv)


def ys_for(x):
    return [y for y in YS if not is_neg_frac(x, y)]


def lst(vals):
    return "[" + ", ".join(vals) + "]"


def tag(v):
    return (v.replace("True", "T").replace("False", "F").replace("-", "m").replace(".", "p")
            .replace("+", "").replace("e", "E"))


rows = []
for x in XS:
    ys = ys_for(x)
    # bare: module-level float names, one statement per exponent (the statically-float lowering)
    setup = [HEAD, f"x = {x}"]
    for i, y in enumerate(ys):
        setup.append(f"y{i} = {y}")
    setup.append("r = []")
    for i in range(len(ys)):
        setup.append(f"try:\n    r.append(repr(x ** y{i}))\nexcept Exception as e:\n"
                     f"    r.append(type(e).__name__ + ': ' + str(e))")
    rows.append({"id": f"pp_bare_{tag(x)}", "_setup": "\n".join(setup), "expr": "r"})
    pre = HEAD + f"x = {x}\nYS = {lst(ys)}"
    rows.append({"id": f"pp_dyn_{tag(x)}", "_setup": pre, "expr": "[_p(lambda: D(x, y)) for y in YS]"})
    rows.append({"id": f"pp_math_{tag(x)}", "_setup": pre, "expr": "[_p(lambda: math.pow(x, y)) for y in YS]"})
    rows.append({"id": f"pp_sinks_{tag(x)}", "_setup": pre,
                 "expr": "[[_p(lambda: pow(x, y)), _p(lambda: pow(x, y, None)), "
                         "_p(lambda: operator.pow(x, y)), _p(lambda: I(x, y))] for y in YS]"})
for n in INTS:
    pre = HEAD + f"x = {n}\nYS = {lst(ys_for({'True': '1', 'False': '0'}.get(n, n)))}"
    rows.append({"id": f"pp_int_{tag(n)}", "_setup": pre,
                 "expr": "[[_p(lambda: D(x, y)), _p(lambda: math.pow(x, y))] for y in YS]"})
for x in XS:
    pre = HEAD + f"x = {x}\nES = {lst(IEXP)}"
    rows.append({"id": f"pp_iexp_{tag(x)}", "_setup": pre,
                 "expr": "[[_p(lambda: D(x, e)), _p(lambda: math.pow(x, e)), _p(lambda: pow(x, e))] for e in ES]"})
rows.append({"id": "pp_rand_weibull", "_setup": HEAD + "def W(s):\n    random.seed(s)\n"
             "    return random.weibullvariate(1.0, 1e-300)\n",
             "expr": "[_p(lambda: W(s)) for s in range(8)]"})

out = pathlib.Path(__file__).resolve().parent / "corpus.d" / "pypow_specials.json"
out.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8", newline="\n")
print(f"{len(rows)} rows -> {out}")
