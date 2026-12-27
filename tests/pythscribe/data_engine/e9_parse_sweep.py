"""`int(s)` / `int(s, base)` / `float(s)` on the engine path vs CPython 3.14.7: the generated edge sweep.

The case space is GENERATED, never hand-picked:
  inputs     every str constant of CPython 3.14.7's own `test_int.py` / `test_float.py` / `test_long.py` /
             `test_int_literal.py` (`e9_cpython_parse_inputs.json`, extracted by AST), then the products of the
             grammar's branches (`PyLong_FromString`, `long_from_string_base`, `_Py_string_to_number_with_underscores`,
             `float_from_string_inner`, `_Py_dg_strtod`, `_Py_parse_inf_or_nan`): sign x surrounding whitespace (every
             `Py_ISSPACE` byte, the U+001C..U+001F bytes it excludes, every Unicode `isspace` code point) x bodies
             (digit runs, underscores at every position, the base prefixes, the int64 and 2**53 boundaries, 640 / 641
             characters, inf / nan spellings in mixed case, exponent forms, the subnormal / overflow boundaries), the
             zero digit and the nine of every Unicode decimal block, and every divergent code point
  kernels    int(s), float(s), each direct and caught (`except ValueError`), int(s, B) for a base literal, the K2 base
             column, `except Exception` / bare `except:` / `except (ValueError, TypeError)`, a nested fallback with an
             `OverflowError` that must NOT be caught, a str expression argument
  paths      Series.map (K1), DataFrame.apply(axis=1) (K2 field), polars map_batches
  observable the value's type and exact bits (sign of zero, NaN sign), the exception class AND message (CPython's own
             object), the refusal reason
Every row is judged per input (one row per call, so one raising row hides nothing): EQUAL / EQUAL_RAISE /
REFUSED(<reason>, expected) / REFUSED_OVER (a loud refusal where the plan's contract computes a value: counted, not a
defect) / DIFF (a defect, never pinned). Expected refusals (the plan's channel-O classes) come from an independent
Python model: a valid literal outside int64, a valid int literal whose transformed text exceeds 640 characters, a
code point of the committed per-minor divergence lists before the transform's cut.
"""
from __future__ import annotations

import importlib.util
import json
import math
import struct
import sys
import tempfile
import unicodedata
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
I64 = (-(2 ** 63), 2 ** 63 - 1)
THRESHOLD = 640

# ------------------------------------------------------------------ the independent model of the contract


def divergent_cps() -> set[int]:
    out: set[int] = set()
    for m in ("3.10", "3.11", "3.12", "3.13"):
        d = json.loads((REPO / "pythscribe" / "_semantics_divergence" / m / "ucd.json").read_text(encoding="utf-8"))
        for op in ("decimal", "isspace"):
            for a, b in d["ops"][op]:
                out.update(range(a, b + 1))
    return out


DIVERGENT = divergent_cps()


def transform(s: str) -> tuple[str, bool]:
    """`_PyUnicode_TransformDecimalAndSpaceToASCII` (CPython 3.14.7, read from `unicodedata`) and whether a divergent
    code point is met before the cut."""
    if s.isascii():
        return s, False
    out = []
    for ch in s:
        cp = ord(ch)
        if cp < 127:
            out.append(ch)
            continue
        if cp in DIVERGENT:
            return "".join(out), True
        if ch.isspace():
            out.append(" ")
            continue
        d = unicodedata.decimal(ch, -1)
        if d < 0:
            out.append("?")
            break
        out.append(chr(48 + d))
    return "".join(out), False


def expected_refusal(s: str, kind: str, base: int = 10) -> bool:
    t, div = transform(s)
    if div:
        return True
    if kind != "int":
        return False
    old = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(0)
        v = int(s, base)
    except (ValueError, TypeError):
        return False
    finally:
        sys.set_int_max_str_digits(old)
    return len(t.encode()) > THRESHOLD or not (I64[0] <= v <= I64[1])


# ------------------------------------------------------------------ the generated inputs

ASCII_WS = [" ", "\t", "\n", "\r", "\x0b", "\x0c"]
NOT_WS = ["\x1c", "\x1d", "\x1e", "\x1f", "\x00", "\x85"]  # U+0085 is a Unicode space (>= 127): transformed


def unicode_spaces() -> list[str]:
    return [chr(c) for c in range(127, 0x110000) if 0xD800 > c or c > 0xDFFF if chr(c).isspace()]


def decimal_zeros() -> list[int]:
    """The zero of every Unicode decimal block (>= 127)."""
    return [c for c in range(127, 0x110000) if (c < 0xD800 or c > 0xDFFF) and unicodedata.decimal(chr(c), -1) == 0]


def core_inputs() -> list[str]:
    """Inputs every path and every subset runs (each a branch of the port table a subset could miss)."""
    div = sorted(DIVERGENT)
    return ["12", " 7 ", "x", "-3", "٣", "١٢٣", "１２３", "٣.٥", "\u3000 12\u3000", "\xa01.5\u2028", "1\u0301",
            chr(div[0]), "1" + chr(div[5]), "x" + chr(div[-1]), "\u3000" + chr(div[20]) + "1",
            # the transform's cut: a non-ASCII non-digit, then a divergent code point (CPython stops at the `'?'`)
            "\xdf" + chr(div[3]), "\xbd" + chr(div[7]) + "1",
            "9223372036854775807", "9223372036854775808", "-9223372036854775808", "-9223372036854775809",
            "1" * 640, "1" * 641, "0" * 640 + "1", "ff", "0x1f", "z", "1_000", "nan", "-nan", "-0.0", "inf", "1e309",
            "2.4703282292062328e-324"]


def gen_inputs(reduced: bool = False) -> list[str]:
    cp_inputs = json.loads((HERE / "e9_cpython_parse_inputs.json").read_text(encoding="utf-8"))["inputs"]
    out: list[str] = list(cp_inputs)
    bodies_int = ["0", "1", "7", "00", "007", "10", "1_0", "1__0", "_1", "1_", "123456789", "0_0", "0x1f", "0X1F",
                  "0o17", "0O17", "0b101", "0B101", "0x_1f", "0x__1f", "0b", "0x", "0o", "0b2", "0o8", "0xg", "z",
                  "Z", "zz", "1e5", "1.0", "1.", ".1", "", "+", "-", "+-1", "--1", "1-", "1 2", "١٢٣", "１２３",
                  "9223372036854775807", "9223372036854775808", "9223372036854775806", "18446744073709551616",
                  "0" * 30 + "1", "1" + "0" * 18, "1" + "0" * 19, "99999999999999999999",
                  "1" * 640, "1" * 641, "0" * 640 + "1", "0" * 639 + "1", "1" * 4300, "1" * 4301, "1" * 5000 + "x",
                  "ff", "FF", "0ff", "10", "z" * 5]
    bodies_float = ["1.5", "1e5", "1E5", "1e+5", "1e-5", "1.e5", ".5e1", "1e", "1e+", "e5", ".", ".e1", "1..0",
                    "1.0.0", "inf", "INF", "iNf", "infinity", "Infinity", "INFINITY", "infinit", "infinityy", "nan",
                    "NaN", "nAn", "nan(1)", "nana", "in", "na", "0.0", "00.00", "1_000.000_1", "1_000._1",
                    "1._0", "1_e5", "1e_5", "1e5_0", "1.5_", "_1.5", "0x1p0", "1d5", "1f", "1.5j",
                    "2.4703282292062327e-324", "2.4703282292062328e-324", "4.9406564584124654e-324",
                    "2.2250738585072011e-308", "2.2250738585072014e-308", "1.7976931348623157e308",
                    "1.7976931348623158e308", "1.7976931348623159e308", "1e309", "1e-400", "1e99999999999999999999",
                    "1e-99999999999999999999", "9007199254740993", "9007199254740992.5", "0.1", "0.30000000000000004",
                    "123456789012345678901234567890e-20", "1" * 400 + ".5", "0." + "0" * 400 + "1",
                    "٣.٥", "١e٢", "１.５", "1" * 800]
    signs = ["", "+", "-"]
    pads = ["", " ", "\t\n", " \x0b\x0c\r "] + ([] if reduced else NOT_WS + ["　", "\xa0", " ", "   "])
    for body in bodies_int + bodies_float:
        for sg in signs:
            for pad in pads:
                out.append(pad + sg + body + pad)
        for pad in (["\x1c", "\x00", "　"] if reduced else ASCII_WS + NOT_WS):
            out.append(pad + body)
            out.append(body + pad)
    if not reduced:
        for ch in unicode_spaces():
            out += [ch + "12" + ch, ch + "1.5" + ch]
        for z in decimal_zeros():
            out.append("".join(chr(z + d) for d in range(10)))  # the block's ten digits
            out.append(chr(z + 3) + "." + chr(z + 5))
            out.append("-" + chr(z + 9) + "_" + chr(z))
        for cp in sorted(DIVERGENT)[::3]:
            out += [chr(cp), "1" + chr(cp), "x" + chr(cp), "\xdf" + chr(cp), "　" + chr(cp) + "1"]
        # mixed: a non-ASCII non-digit after / before digits (the cut), combining marks, non-BMP, surrogates
        out += ["1́", "\U0001d7ce\U0001d7cf", "1\U0001f600", "\U0001f6002", "12−", "−1",
                "1\ud800", "\udc00", "ß", "1ß", "Ⅷ", "²", "1²", "½", "𝟘𝟙"]
    out += core_inputs()
    seen: dict[str, None] = {}
    for s in out:
        seen.setdefault(s, None)
    return list(seen)


# ------------------------------------------------------------------ kernels

SHAPES = {
    # name: (path set, kind, source body over `s`; `k` is the def)
    "int_direct": (("map", "polars"), "int", "def {n}(s: str) -> int:\n    return int(s)\n"),
    "float_direct": (("map", "polars"), "float", "def {n}(s: str) -> float:\n    return float(s)\n"),
    "int_caught": (("map",), "int",
                   "def {n}(s: str) -> int:\n    try:\n        return int(s)\n    except ValueError:\n        return -999\n"),
    "float_caught": (("map",), "float",
                     "def {n}(s: str) -> float:\n    try:\n        return float(s)\n    except ValueError:\n"
                     "        return -999.5\n"),
    "int_exception": (("map",), "int",
                      "def {n}(s: str) -> int:\n    try:\n        return int(s)\n    except Exception:\n"
                      "        return -7\n"),
    "int_bare": (("map",), "int",
                 "def {n}(s: str) -> int:\n    try:\n        return int(s)\n    except:\n        return -8\n"),
    "float_tuple": (("map",), "float",
                    "def {n}(s: str) -> float:\n    try:\n        return float(s)\n    except (ValueError, TypeError):\n"
                    "        return -9.0\n"),
    # int(float(s)) of an infinite text raises OverflowError, which `except ValueError` must not catch
    "nested": (("map",), "int",
               "def {n}(s: str) -> int:\n    try:\n        return int(s)\n    except ValueError:\n        try:\n"
               "            return int(float(s))\n        except ValueError:\n            return -1\n"),
    "expr_arg": (("map",), "float", "def {n}(s: str) -> float:\n    return float(s + '0')\n"),
    # `try` / `except` / `else`: the probe form; a handler that falls through with an `else` that can raise (its
    # ValueError must NOT be caught by the handler, `codegen_try_except`)
    "try_else": (("map",), "int",
                 "def {n}(s: str) -> int:\n    try:\n        v = int(s)\n    except ValueError:\n        return 0\n"
                 "    else:\n        return v + 1\n"),
    "try_else_flow": (("map",), "int",
                      "def {n}(s: str) -> int:\n    r = 0\n    try:\n        v = int(s)\n    except ValueError:\n"
                      "        r = -5\n        v = 0\n    else:\n        r = int(s + '1') * 3\n    return r + v\n"),
    "float_local": (("map",), "float", "def {n}(s: str) -> float:\n    v = float(s)\n    return v * 2.0\n"),
    # str iteration (`reversed` / `enumerate` over a str: the luhn shape and its siblings)
    "iter_luhn": (("map",), "int",
                  "def {n}(s: str) -> int:\n    t = 0\n    for i, c in enumerate(reversed(s)):\n        try:\n"
                  "            d = int(c)\n        except ValueError:\n            d = 0\n        if i % 2 == 1:\n"
                  "            d *= 2\n        t += d\n    return t\n"),
    "iter_rev": (("map",), "str",
                 "def {n}(s: str) -> str:\n    t = ''\n    for c in reversed(s):\n        t += c\n    return t\n"),
    "iter_enum": (("map",), "int",
                  "def {n}(s: str) -> int:\n    t = 0\n    for i, c in enumerate(s):\n        t += (i + 1) * ord(c)\n"
                  "    return t\n"),
    "iter_break_else": (("map",), "int",
                        "def {n}(s: str) -> int:\n    m = 0\n    for i, c in enumerate(reversed(s)):\n"
                        "        if c == ' ':\n            break\n        if c == '1':\n            continue\n"
                        "        m = m * 3 + i\n    else:\n        m = -m\n    return m\n"),
    "iter_after": (("map",), "str",
                   "def {n}(s: str) -> str:\n    c = '-'\n    for i, c in enumerate(reversed(s)):\n        pass\n"
                   "    return c\n"),
    # a list whose length grows inside the loop: CPython's `enumerate` sees the growth; the engine must refuse
    "iter_list_grows": (("map",), "int",
                        "def {n}(s: str) -> int:\n    xs = s.split('1')\n    t = 0\n    for i, w in enumerate(xs):\n"
                        "        if i < 3:\n            xs.append(w)\n        t += i\n    return t\n"),
    "row_int": (("row",), "int", "def {n}(row) -> int:\n    return int(row['s'])\n"),
    "row_float": (("row",), "float",
                  "def {n}(row) -> float:\n    try:\n        return float(row['s'])\n    except ValueError:\n"
                  "        return -1.0\n"),
}
def _int_ok(t: str) -> bool:
    try:
        int(t)
        return True
    except ValueError:
        return False


# the (kind, text) pairs a shape's CPython run parses, in order (default: its own kind on `s`); the contract's
# refusal is expected when any of them is a channel-O case
TEXTS = {
    "expr_arg": lambda s: [("float", s + "0")],
    "nested": lambda s: [("int", s)] + ([] if _int_ok(s) else [("float", s)]),
    "try_else_flow": lambda s: [("int", s)] + ([("int", s + "1")] if _int_ok(s) else []),
    "iter_luhn": lambda s: [("int", c) for c in s],
    "iter_rev": lambda s: [],
    "iter_enum": lambda s: [],
    "iter_break_else": lambda s: [],
    "iter_after": lambda s: [],
}
# shapes the contract REFUSES at compile time (any value is a DIFF). `nested` (sweep18b A20): its handler body is a
# `try` whose `int(float(s))` can raise OverflowError OUT of the handler, which WASM cannot raise with the active
# exception as `__context__`; excm46k (9d04e9bfc) refuses it, keyed `wasm-handler-unproven`
# (docs/known-limitations.md)
REFUSED_SHAPES = {"iter_list_grows", "nested"}
REFUSED_KEYS = {"nested": "wasm-handler-unproven"}

BASES = [0, 2, 8, 16, 36]
ROW_BASES = [-(2 ** 63), -1, 0, 1, 2, 8, 10, 16, 36, 37, 2 ** 32 + 10, 2 ** 63 - 1]


def build_kernels(d: Path):
    src = ["from __future__ import annotations\n"]
    cells = []
    for name, (paths, kind, body) in SHAPES.items():
        src.append(body.format(n=f"k_{name}"))
        cells.append({"shape": name, "paths": paths, "kind": kind, "fn": f"k_{name}", "base": 10})
    for b in BASES:
        src.append(f"def k_base{b}(s: str) -> int:\n    return int(s, {b})\n")
        cells.append({"shape": f"int_base{b}", "paths": ("map",), "kind": "int", "fn": f"k_base{b}", "base": b})
    src.append("def k_rowbase(row) -> int:\n    return int(row['s'], row['b'])\n")
    cells.append({"shape": "row_base", "paths": ("rowbase",), "kind": "int", "fn": "k_rowbase", "base": None})
    p = d / "e9sweep_kernels.py"
    p.write_text("\n\n".join(src), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("e9sweep_kernels", p)
    m = importlib.util.module_from_spec(spec)
    sys.modules["e9sweep_kernels"] = m
    spec.loader.exec_module(m)
    return m, cells


# ------------------------------------------------------------------ the observer and the judge


def obs_value(v):
    if isinstance(v, float):
        return ("float", struct.pack("<d", v).hex())
    return (type(v).__name__, repr(v))


def run_one(fn, path, s, base, engine):
    import pandas as pd

    from pythscribe import wasm

    strict = wasm(fallback="raise")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if path == "map":
            ser = pd.Series([s], dtype="str")
            r = ser.map(fn, engine=strict) if engine else ser.map(fn)
            return r.tolist()[0]
        if path in ("row", "rowbase"):
            df = pd.DataFrame({"s": pd.Series([s], dtype="str"), "b": pd.Series([base or 0], dtype="int64")})
            r = df.apply(fn, axis=1, engine=strict) if engine else df.apply(fn, axis=1)
            return r.tolist()[0]
        if path == "polars":
            import polars as pl

            ser = pl.Series("s", [s], dtype=pl.String)
            if engine:
                return wasm(fn, fallback="raise")(ser).to_list()[0]
            return ser.map_elements(fn, return_dtype=pl.Int64 if fn.__name__.startswith("k_int") else pl.Float64)\
                .to_list()[0]
    raise ValueError(path)


def outcome(fn, path, s, base, engine):
    try:
        v = run_one(fn, path, s, base, engine)
        return {"ok": True, "obs": obs_value(v)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "exc": type(e).__name__, "msg": str(e), "reason": getattr(e, "reason", None)}


INPUT_ERRORS = ("UnicodeEncodeError", "ArrowInvalid", "ArrowTypeError")


def judge(py, en, exp_ref: bool) -> str:
    if not py["ok"] and py["exc"] in INPUT_ERRORS:
        return "INPUT_UNREPRESENTABLE" if (not en["ok"] and en["exc"] in INPUT_ERRORS) else "DIFF"
    if not en["ok"] and en.get("reason") is not None and en["exc"] in ("WasmEngineRefusal", "WasmOutputOverflow"):
        return "REFUSED" if exp_ref else "REFUSED_OVER"
    if exp_ref:
        return "DIFF"  # a value (or a raise) where the contract requires the loud refusal
    if py["ok"] and en["ok"]:
        return "EQUAL" if py["obs"] == en["obs"] else "DIFF"
    if not py["ok"] and not en["ok"]:
        return "EQUAL_RAISE" if (py["exc"], py["msg"]) == (en["exc"], en["msg"]) else "DIFF"
    return "DIFF"


def tiny_inputs() -> list[str]:
    """The test suite's slice: the core inputs and every 20th CPython test input."""
    cp_inputs = json.loads((HERE / "e9_cpython_parse_inputs.json").read_text(encoding="utf-8"))["inputs"]
    out = core_inputs() + cp_inputs[::20]
    return list(dict.fromkeys(out))


def run(out: str | None, reduced: bool = False, paths: tuple[str, ...] | None = None,
        tiny: bool = False) -> list[dict]:
    inputs = tiny_inputs() if tiny else gen_inputs(reduced)
    d = Path(tempfile.mkdtemp(prefix="e9sweep"))
    sys.path.insert(0, str(d))
    m, cells = build_kernels(d)
    sub = inputs if tiny else inputs[::4] if not reduced else inputs[::3]  # the K2 / polars / literal-base subset
    rows = []
    for c in cells:
        fn = getattr(m, c["fn"])
        for path in c["paths"]:
            if paths and path not in paths:
                continue
            its = inputs if (path == "map" and c["base"] == 10) else sub + [x for x in core_inputs() if x not in sub]
            for s in its:
                bases = ROW_BASES if path == "rowbase" else [c["base"]]
                for b in bases:
                    # an invalid base is CPython's ValueError before the text is read (`long_new_impl`)
                    texts = TEXTS.get(c["shape"], lambda x, k=c["kind"]: [(k, x)])(s)
                    exp_ref = any(expected_refusal(t, k, b if b is not None else 10) for k, t in texts) \
                        if (b is None or 0 <= b <= 36 and b != 1) else False
                    exp_ref = exp_ref or c["shape"] in REFUSED_SHAPES
                    py = outcome(fn, path, s, b, False)
                    if py["ok"] and py["obs"][0] == "int" and not (I64[0] <= int(py["obs"][1]) <= I64[1]):
                        exp_ref = True  # the kernel's CPython result is an int outside int64 (channel O)
                    en = outcome(fn, path, s, b, True)
                    v = judge(py, en, exp_ref)
                    row = {"shape": c["shape"], "path": path, "input": s, "base": b, "verdict": v}
                    if v not in ("EQUAL", "EQUAL_RAISE"):
                        row["python"] = py
                        row["engine"] = {k: (x[:300] if isinstance(x, str) else x) for k, x in en.items()}
                    rows.append(row)
    if out:
        Path(out).write_text(json.dumps(rows, ensure_ascii=True, indent=0), encoding="utf-8")
    return rows


def summary(rows: list[dict]) -> dict:
    from collections import Counter

    return dict(Counter(r["verdict"] for r in rows))


def main(argv: list[str]) -> int:
    out = argv[1]
    reduced = "--reduced" in argv
    tiny = "--tiny" in argv
    paths = None
    for a in argv[2:]:
        if a.startswith("--paths="):
            paths = tuple(a.split("=", 1)[1].split(","))
    rows = run(out, reduced, paths, tiny)
    s = summary(rows)
    print(f"rows {len(rows)} {s}")
    return 0 if not s.get("DIFF") else 1
