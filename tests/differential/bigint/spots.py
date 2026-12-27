"""The bigint-completion SPOT witnesses (spec specs/15-10-26-lib-bigint-completion, validation.md B-S1..B-S15).

Each witness is a whole PROGRAM run through the SHIPPED path (`pyths run`, and for the WASM rows
`pyths compile --target js+wasm` + node) and compared with live CPython 3.14 on the same program
(T5: the oracle runs on the program; nothing here is a recorded expected output).

`PINNED_RED` names the gap class (G1..G5) of each row still RED (on main ab7e850c: all G1..G5 rows, T13);
`fixed_by` is the milestone that turns it green. The runner's ratchet is TWO-SIDED: a row pinned RED
that now matches is a STALE PIN (RED), and an unpinned row that differs is a REGRESSION (RED). A
milestone that fixes a class therefore edits `red` here in the same change.

Programs print `type: message` for an expected exception so the comparison is stdout only.
"""

# A helper prefix shared by the programs: run a thunk, print repr or the exception.
T = (
    "def t(f):\n"
    "    try:\n"
    "        print(repr(f()))\n"
    "    except Exception as e:\n"
    "        print(type(e).__name__ + ':', e)\n"
)

SPOTS = [
    {
        "id": "B-S1",
        "gap": "G1 literal wider than 128 bits",
        "program": "print(123456789012345678901234567890123456789012345678901234567890)\n",
        "lanes": ["js"],
        "fixed_by": "M4",
    },
    {
        "id": "B-S2",
        "gap": "G2 int/int true division above 2**53",
        "program": "print(1897200288808408930378 / 261)\n",
        "lanes": ["js"],
        "fixed_by": "M1",
    },
    {
        "id": "B-S3",
        "gap": "G2 int/int true division above 2**53",
        "program": "print(60353852893480122 / 3045)\nprint(823713378857736422443623664 / 36288624462581633532)\n",
        "lanes": ["js"],
        "fixed_by": "M1",
    },
    {
        "id": "B-S4",
        "gap": "G2b quotient of two out-of-float-range ints",
        "program": T + "t(lambda: 10**400 / 10**399)\nt(lambda: 10**400 / 3)\n",
        "lanes": ["js"],
        "fixed_by": "M1",
    },
    {
        "id": "B-S5",
        "gap": "G3 json.loads integer token above 2**53",
        "program": 'import json\nprint(json.loads("[9007199254740993, -9223372036854775809, 123456789012345678901234567890]"))\n',
        "lanes": ["js"],
        "fixed_by": "M2",
    },
    {
        "id": "B-S6",
        "gap": "G4 int->text digit limit (str/repr/f-string/%d)",
        "program": T + "x = 10**5000\nt(lambda: len(str(x)))\nt(lambda: len(repr(x)))\n"
                       "t(lambda: len(f\"{x}\"))\nt(lambda: len(\"%d\" % x))\n",
        "lanes": ["js"],
        "fixed_by": "M3",
    },
    {
        "id": "B-S7",
        "gap": "G4b sys.get_int_max_str_digits",
        "program": "import sys\nprint(sys.get_int_max_str_digits())\n",
        "lanes": ["js"],
        "fixed_by": "M3",
    },
    {
        "id": "B-S8",
        "gap": "G5 math.log of an int above the float range",
        "program": "import math\nprint(math.log(2**1100), math.log2(2**1100), math.log10(10**400))\n",
        "lanes": ["js"],
        "fixed_by": "M5",
    },
    {
        "id": "B-S9",
        "gap": "(must hold) a 71-bit literal keeps its function off WASM, exact value",
        "program": "def k(n: int) -> int:\n    return n + 1180591620717411303424\n\nprint(k(5))\n",
        "lanes": ["js", "jswasm"],
        "not_admitted": ["k"],
        "fixed_by": None,
    },
    {
        "id": "B-S9w",
        "gap": "G1 the 140-bit-literal twin of B-S9 (off WASM, exact)",
        "program": "def k(n: int) -> int:\n    return n + 1393796574908163946345982392040522594123776\n\nprint(k(5))\n",
        "lanes": ["js", "jswasm"],
        "not_admitted": ["k"],
        "fixed_by": "M4",
    },
    {
        "id": "B-S10",
        "gap": "G2e int/int true division in a WASM-routed function (npm twin re-run)",
        "program": "def f(a: int, b: int) -> float:\n    return a / b\n\nprint(f(9007199254740993, 3))\nprint(f(7, 2))\n",
        "lanes": ["js", "jswasm"],
        "admitted": ["f"],
        "fixed_by": "M1",
    },
    {
        "id": "B-S11",
        "gap": "G2c a safe numerator over an unsafe divisor",
        "program": "print(1 / (2**53 + 1))\nprint(True / (2**53 + 1))\n",
        "lanes": ["js"],
        "fixed_by": "M1",
    },
    {
        "id": "B-S12",
        "gap": "G2d the quotient underflows",
        "program": T + "t(lambda: 1 / 10**400)\nt(lambda: -1 / 10**400)\n",
        "lanes": ["js"],
        "fixed_by": "M1",
    },
    {
        "id": "B-S13",
        "gap": "G4d json.loads integer token above the digit limit",
        "program": T + 'import json\nt(lambda: json.loads("1" * 4301))\n',
        "lanes": ["js"],
        "fixed_by": "M2",
    },
    {
        "id": "B-S14",
        "gap": "G4c json.dumps / Fraction str above the digit limit",
        "program": T + "import json, fractions\nt(lambda: len(json.dumps(10**5000)))\n"
                       "t(lambda: len(str(fractions.Fraction(10**5000))))\n"
                       "t(lambda: len(json.dumps({10**5000: 1})))\n",
        "lanes": ["js"],
        "fixed_by": "M3",
    },
    {
        "id": "B-S15",
        "gap": "G4b set_int_max_str_digits binds json.loads (one cell)",
        "program": 'import sys, json\nsys.set_int_max_str_digits(5000)\nprint(len(str(json.loads("1" * 4500))))\n',
        "lanes": ["js"],
        "fixed_by": "M3",
    },
    # Review r1 (reviews/bigint_review_r1_fable.md). S3: an int past the double range at a
    # float-presentation format sink raises CPython's OverflowError (every sink: format(), the
    # f-string spec and its `.Nf` fast path, str.format, printf %e/%f/%g) and at math's float
    # classifiers (isfinite/isinf/isnan: same class); main gave 'inf' / True / False.
    {
        "id": "B-S16",
        "gap": "R1-S3 float-presentation format of an int past the double range",
        "program": T + (
            "t(lambda: format(10**400, 'e'))\nt(lambda: format(10**400, '.2f'))\nt(lambda: f'{10**400:g}')\n"
            "t(lambda: f'{10**400:.2f}')\nt(lambda: f'{-10**400:%}')\nt(lambda: '{:E}'.format(10**400))\n"
            "t(lambda: '%f' % 10**400)\nt(lambda: '%.3e' % (-10**400))\nt(lambda: '%g' % 10**400)\n"
            "t(lambda: format(2**1024 - 2**970 - 1, 'e'))\nt(lambda: format(2**1024 - 2**970, 'e'))\n"
            "t(lambda: format(10**20, '.3e'))\nt(lambda: '%.2f' % 10**20)\nt(lambda: format(10**400, 'd')[:5])\n"
            "t(lambda: format(10**400, 'n')[:5])\nt(lambda: format(10**400, ',')[:6])\n"
            # the same-class sweep: math's float classifiers convert the int first (CPython)
            "import math\nt(lambda: math.isfinite(10**400))\nt(lambda: math.isinf(-10**400))\n"
            "t(lambda: math.isnan(10**400))\nt(lambda: math.isfinite(10**300))\n"
            "t(lambda: math.isinf(2**1024 - 2**970 - 1))\n"
        ),
        "lanes": ["js", "pkg"],
        "fixed_by": "R1",
    },
    # S1 / S2: the setter's arity message, and sys.int_info's struct-sequence repr.
    {
        "id": "B-S17",
        "gap": "R1-S1/S2 set_int_max_str_digits arity text; sys.int_info repr",
        "program": T + (
            "import sys\nt(lambda: sys.set_int_max_str_digits(640, 1))\nt(lambda: sys.set_int_max_str_digits())\n"
            "print(sys.int_info)\nprint(repr(sys.int_info) == str(sys.int_info))\n"
            "print(sys.int_info[2], len(sys.int_info), sys.int_info.str_digits_check_threshold)\n"
            "print(tuple(sys.int_info), sys.int_info == (30, 4, 4300, 640))\n"
            "a, b, c, d = sys.int_info\nprint(a, b, c, d)\n"
        ),
        "lanes": ["js", "pkg"],
        "fixed_by": "R1",
    },
    # B1: the patch path (JSON.parse + the rule's tokens patched in place) and its fallbacks:
    # a duplicate key, `__proto__`, an array-index key, escapes, a string-dense text (the walk), a
    # token-dense one (the scan), every integral float spelling, and the dict order after a write.
    {
        "id": "B-S18",
        "gap": "R1-B1 json.loads patch path: values, types and order",
        "program": T + (
            "import json\n"
            "docs = ['{\"a\": 1.0, \"b\": 2, \"a\": 1}', '{\"__proto__\": 1.0, \"x\": 9007199254740993}',\n"
            "        '[{\"id\": 1, \"ok\": true, \"v\": 36.0}, {\"id\": 18446744073709551617}]',\n"
            "        '{\"b\": 1, \"0\": 1.0, \"c\": 18446744073709551616}', '[\"\\\\\\\\\\\\\"1.0\", 3, 4.0]',\n"
            "        '{\"k\": \"' + 'lorem 1.0 ' * 40 + '\", \"n\": 7.0}', ' 1e5 ', '[1e400, -0.0, 1E2, 1.5e3, 12.0e-1, 36.00]',\n"
            "        '{\"a\\\\u0062\": 2.0, \"ab\": 1}', '[' + ', '.join(str(i) for i in range(300)) + ', 5.0]']\n"
            "for d in docs:\n    t(lambda: json.loads(d))\n"
            "print([type(x).__name__ for x in json.loads('[1, 1.0, 1e5, 2.5, 9007199254740993, true]')])\n"
            "d = json.loads('{\"b\": 2.0, \"a\": 1, \"big\": 18446744073709551616}')\nd['0'] = 3\nprint(d, list(d))\n"
        ),
        "lanes": ["js", "pkg"],
        "fixed_by": "R1",
    },
]

# The pip-engine leg of B-S10 (validation V-B3 lanes): `wasm(f)` on the data engine. CPython's value,
# or a refusal that names the operation (I9) -- never another value.
PIP_SPOTS = [
    {
        "id": "B-S10-pip",
        "gap": "G2e pip engine: an inexact int `/` is refused naming the operation",
        "program": (
            "from pythscribe import wasm\n"
            "@wasm\n"
            "def f(a: int, b: int) -> float:\n"
            "    return a / b\n"
            "for args in [(7, 2), (9007199254740993, 3), (1, -(2**53) - 1)]:\n"
            "    try:\n"
            "        print(repr(f(*args)))\n"
            "    except OverflowError as e:\n"
            "        print('REFUSED:', e)\n"
        ),
        "oracle_program": (
            "def f(a, b):\n    return a / b\n"
            "for args in [(7, 2), (9007199254740993, 3), (1, -(2**53) - 1)]:\n"
            "    print(repr(f(*args)))\n"
        ),
        # a refusal line must name the operation (true division), never an i64 overflow it is not
        "refusal_must_name": "true division",
        "fixed_by": "M1",
    },
]

# The rows pinned RED NOW, with their gap class. On main ab7e850c this is every G1..G5 row (T13).
# A milestone that fixes a class removes its rows here in the same change (the ratchet is two-sided).
PINNED_RED = {
    # G1 (B-S1, B-S9w: wide literals): fixed by M4
    # G2 (B-S2, B-S3, B-S4, B-S10, B-S11, B-S12, B-S10-pip): fixed by M1
    # G3 (B-S5, B-S13) and G4b (B-S7, B-S15: the sys limit API + its cell binding json.loads): fixed by M2
    # G4 (B-S6, B-S14: the int->text digit limit): fixed by M3
    # G5 (B-S8: int-argument logarithms): fixed by M5
}
