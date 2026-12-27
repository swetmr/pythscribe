#!/usr/bin/env python3
"""json.loads / json.load parse-failure SPOT: CPython's json.JSONDecodeError, through the SHIPPED paths.

    PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/json_decode_error_spots.py           # the gate
    PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/json_decode_error_spots.py --emit    # regenerate the corpus

ONE program probes every document of DOCS (malformed ones covering each CPython 3.14 message class,
positions across lines and astral characters, and the NaN / Infinity documents CPython accepts but the
host JSON.parse refuses) plus the except / isinstance / attribute / json.load / constructor surface, and
prints one line per probe. The line set must equal live CPython's on BOTH shipped lanes:

  js   `pyths run` (the inline runtime; the stdlib loads from the materialized package -- the CROSS-COPY arm)
  pkg  `pyths compile --target js` + node over runtime/src (the npm package)

Paired NEGATIVE CONTROL (same run): the pkg lane over a runtime copy whose parse-failure authority
rethrows the host's raw SyntaxError (the pre-fix behaviour) must be RED. Exit 0 iff both lanes match and
the mutant is RED. `--emit` writes the durable rows tests/differential/corpus.d/json_decode_error_spots.json
(one row per document, run by tests/differential/run.mjs; ratcheted by corpus.d/MANIFEST.json).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "bigint"))
import lanes as L  # noqa: E402

SCRATCH = L.REPO / "target" / "json_decode_error_spots"
CORPUS = HERE / "corpus.d" / "json_decode_error_spots.json"
BS = "\\"
Q = '"'

DOCS: list[tuple[str, str]] = [
    # Expecting value
    ("ev_empty", ""),
    ("ev_ws_only", " \t\n\r "),
    ("ev_open_array", "["),
    ("ev_array_after_comma", "[1,"),
    ("ev_leading_comma", "[,1]"),
    ("ev_object_member", '{"a":'),
    ("ev_object_member_ws", '{"a": }'),
    ("ev_minus", "-"),
    ("ev_minus_x", "-x"),
    ("ev_nul", "nul"),
    ("ev_tru", "[tru]"),
    ("ev_fals", "fals"),
    ("ev_bare_word", "x"),
    ("ev_plus", "+1"),
    ("ev_dot", ".5"),
    ("ev_minus_in_array", "[-]"),
    ("ev_neg_nan", "[-NaN]"),
    ("ev_lower_nan", "[nan]"),
    ("ev_single_quote", "['a']"),
    ("ev_nested_deep", "[[[[{" + Q + "k" + Q + ": [x]}]]]]"),
    # Expecting ',' delimiter
    ("ed_array_space", "[1 2]"),
    ("ed_object_space", '{"a": 1 "b": 2}'),
    ("ed_unclosed_array", "[1"),
    ("ed_unclosed_object", '{"a": 1'),
    ("ed_wrong_close", "[1}"),
    ("ed_nested_unclosed", "[[1]"),
    ("ed_strings", '["a" "b"]'),
    ("ed_leading_zero", "[01]"),
    ("ed_bad_fraction", "[1.]"),
    ("ed_bad_exponent", "[1e]"),
    ("ed_bad_exponent_sign", "[1.5e+]"),
    ("ed_constant_tail", "[nullx]"),
    ("ed_bignum_then", "[123456789012345678901234567890 x]"),
    # Expecting property name enclosed in double quotes
    ("ep_open_object", "{"),
    ("ep_single_quote_key", "{'a': 1}"),
    ("ep_bare_key", "{a: 1}"),
    ("ep_number_key", "{1: 2}"),
    ("ep_comma_only", "{,}"),
    ("ep_double_comma", '{"a": 1,,}'),
    ("ep_after_comma_eof", '{"a": 1,'),
    # Expecting ':' delimiter
    ("ec_missing_colon", '{"a" 1}'),
    ("ec_key_eof", '{"a"'),
    ("ec_key_close", '{"a"}'),
    # Illegal trailing comma before end of array / object
    ("et_array", "[1,]"),
    ("et_array_ws", "[1, \n ]"),
    ("et_object", '{"a": 1,}'),
    ("et_object_ws", '{"a": 1 , \n }'),
    # Extra data
    ("ex_two_numbers", "1 2"),
    ("ex_two_arrays", "[] []"),
    ("ex_object_tail", "{}x"),
    ("ex_two_strings", '"a" "b"'),
    ("ex_null_tail", "nullx"),
    ("ex_double_fraction", "1.5.5"),
    ("ex_leading_zero", "01"),
    ("ex_neg_leading_zero", "-01"),
    ("ex_double_exponent", "1e5e5"),
    ("ex_infinity_tail", "Infinityx"),
    ("ex_ws_then_tail", "[1]  \n  ,"),
    # Invalid \escape
    ("ie_x", Q + BS + "x" + Q),
    ("ie_q_in_array", '["a' + BS + 'q"]'),
    ("ie_upper_u", Q + BS + "U0041" + Q),
    ("ie_single_quote", Q + BS + "'" + Q),
    # Invalid \uXXXX escape
    ("iu_short", Q + BS + "u12" + Q),
    ("iu_bad_digit", Q + BS + "u12g4" + Q),
    ("iu_letters", Q + BS + "uZZZZ" + Q),
    ("iu_pair_short", Q + BS + "ud800" + BS + "u12" + Q),
    ("iu_pair_bad", Q + BS + "ud800" + BS + "uzzzz" + Q),
    ("iu_at_end", Q + BS + "u0041"),
    ("iu_at_end_short", Q + BS + "u00"),
    ("iu_pair_tail_short", Q + BS + "ud800" + BS + "udc0"),
    ("iu_pair_tail_bad", Q + BS + "ud800" + BS + "uzzzz"),
    ("iu_pair_unterminated", Q + BS + "ud800" + BS + "udc00"),
    ("iu_pair_then_escape", Q + BS + "ud800" + BS + "x" + Q),
    # Unterminated string starting at
    ("us_plain", '"abc'),
    ("us_in_array", '["abc'),
    ("us_key", '{"a'),
    ("us_trailing_backslash", '"abc' + BS),
    ("us_escaped_quote", '"abc' + BS + '"'),
    ("us_value", '{"a": "b'),
    # Invalid control character at
    ("cc_tab", '"a\tb"'),
    ("cc_newline", '"\n"'),
    ("cc_nul_in_array", '["\x00"]'),
    ("cc_unit_separator", '"\x1f"'),
    ("cc_in_key", '{"a\x01": 1}'),
    # the BOM check (json.loads)
    ("bom", "﻿[]"),
    # positions: lines, CRLF, astral characters (pos is a code-point index)
    ("pos_lines", "[1,\n2,\n3 4]"),
    ("pos_object_lines", '{\n  "a": 1,\n  "b": x\n}'),
    ("pos_crlf", "\r\n[1,]"),
    ("pos_astral_string", '["\U0001F600", x]'),
    ("pos_astral_two", '"\U0001F600\U0001F600" x'),
    ("pos_astral_lines", '["\U0001F600",\n "\U0001F600\U0001F600" y]'),
    ("pos_bmp_wide", '["é中", ]'),
    # documents CPython ACCEPTS that the host JSON.parse refuses (the NaN / Infinity constants)
    ("ok_nan", "NaN"),
    ("ok_infinities", "[Infinity, -Infinity, 1]"),
    ("ok_nan_member", '{"a": NaN, "b": [1.5, -Infinity]}'),
    ("ok_neg_infinity", "  -Infinity  "),
    # valid documents (the JSON.parse path, unchanged)
    ("ok_plain", '{"a": [1, 2.5, "x"], "b": null, "c": true}'),
    ("ok_escapes", '["' + BS + 'u00e9' + BS + 'n' + BS + 'ud83d' + BS + 'ude00"]'),
]

PRELUDE = r'''import json
from json import JSONDecodeError


def probe(doc):
    try:
        return "ok " + repr(json.loads(doc))
    except ValueError as e:
        return " | ".join([type(e).__name__, repr(e.msg), str(e.pos), str(e.lineno), str(e.colno), str(e),
                           str(isinstance(e, ValueError)), str(isinstance(e, Exception)),
                           str(isinstance(e, json.JSONDecodeError)), str(isinstance(e, JSONDecodeError)),
                           str(e.doc == doc), repr(e.args), repr(e)])


def forms(doc):
    out = []
    try:
        json.loads(doc)
        out.append("no-raise")
    except (ValueError, json.JSONDecodeError) as e:
        out.append("tuple:" + type(e).__name__)
    try:
        json.loads(doc)
    except json.JSONDecodeError as e:
        out.append("attr:" + str(e.pos))
    try:
        json.loads(doc)
    except JSONDecodeError as e:
        out.append("name:" + str(e.colno))
    try:
        json.loads(doc)
    except Exception as e:
        out.append("exc:" + str(e.lineno))
    try:
        json.loads(doc)
    except KeyError:
        out.append("WRONG: KeyError caught it")
    except ValueError:
        out.append("value-after-keyerror")
    errs = (TypeError, ValueError)
    try:
        json.loads(doc)
    except errs as e:
        out.append("dyn:" + type(e).__name__)
    return " ".join(out)


class Reader:
    def __init__(self, text):
        self.text = text

    def read(self):
        return self.text


def load_probe(doc):
    try:
        return "ok " + repr(json.load(Reader(doc)))
    except ValueError as e:
        return "load " + type(e).__name__ + " " + str(e)


'''


def program() -> str:
    lines = [PRELUDE, "DOCS = ["]
    lines += [f"    ({i!r}, {d!r})," for i, d in DOCS]
    lines += ["]", "for i, d in DOCS:", "    print(i, probe(d))",
              "print('forms', forms('[1,]'))", "print('forms', forms('{\"a\" 1}'))",
              "print('load', load_probe('[1, 2'))", "print('load', load_probe('{\"k\": [NaN]}'))",
              "e = json.JSONDecodeError('custom', 'ab\\ncd\\nef', 7)",
              "print('ctor', e.msg, e.doc == 'ab\\ncd\\nef', e.pos, e.lineno, e.colno, str(e), isinstance(e, ValueError))",
              "e = json.JSONDecodeError('m', 'x', 0)",
              "print('ctor0', e.lineno, e.colno, str(e))",
              "print('issub', issubclass(json.JSONDecodeError, ValueError), issubclass(json.JSONDecodeError, Exception),"
              " issubclass(json.JSONDecodeError, KeyError), json.JSONDecodeError.__name__)",
              "a = []",
              "a.append(a)",
              "try:",
              "    json.dumps(a)",
              "except ValueError as e:",
              "    print('dumps', isinstance(e, ValueError), isinstance(e, Exception), isinstance(e, KeyError),"
              " isinstance(e, TypeError), issubclass(type(e), ValueError), issubclass(type(e), LookupError))",
              "try:",
              "    json.loads('[')",
              "except ValueError as e:",
              "    print('neg', isinstance(e, KeyError), isinstance(e, TypeError), isinstance(e, ArithmeticError))",
              ""]
    return "\n".join(lines)


# The durable rows' setup names no JSONDecodeError, so on a runtime without the fix each row shows the
# raw failure itself (the uncaught host SyntaxError), not just the missing export.
SETUP = """import json
def probe(doc):
    try:
        return ("ok", json.loads(doc))
    except ValueError as e:
        return (type(e).__name__, e.msg, e.pos, e.lineno, e.colno, str(e), e.doc == doc, e.args,
                isinstance(e, ValueError))"""


def emit() -> int:
    rows = [{"id": f"jde_{i}", "_setup": SETUP, "expr": f"probe({d!r})"} for i, d in DOCS]
    CORPUS.write_text(json.dumps(rows, indent=1, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {len(rows)} rows to {CORPUS.relative_to(L.REPO)}")
    return 0


RAW_MUTANT = ("stdlib/json.js", "function __jsonParseFailed(s, err) {\n",
              "function __jsonParseFailed(s, err) {\n    throw err; // MUTANT: the pre-fix raw host error\n")
# a validator mutant: the \uXXXX end-of-text bound off by one (`>=`, CPython's is `>`) -- only the PBT
# (and the iu_at_end SPOT) can see it
BOUND_MUTANT = ("stdlib/json.js", 'if (end > n) return fail("Invalid \\\\uXXXX escape", next - 1);',
                'if (end >= n) return fail("Invalid \\\\uXXXX escape", next - 1);')

# ---- PBT: generated malformed documents, the runtime's loads vs CPython's, one process each side ----
ALPHABET = list('[]{}",: \n\t\r\\0123456789-+.eEtrufalsnNIiy/u') + ["\U0001F600", "\x01", "é", "﻿"]
NODE_PBT = """import { pathToFileURL } from "node:url";
import { readFileSync } from "node:fs";
const json = await import(pathToFileURL(process.argv[2] + "/src/stdlib/json.js").href);
const rt = await import(pathToFileURL(process.argv[2] + "/src/operators.js").href);
const docs = JSON.parse(readFileSync(process.argv[3], "utf8"));
const out = docs.map((d) => {
  try { return ["ok", rt.pyRepr(json.loads(d))]; }
  catch (e) {
    if (e instanceof json.JSONDecodeError) return ["err", e.msg, Number(e.pos), e.lineno, e.colno, String(e.message)];
    return ["crash", String(e && e.name) + ": " + String(e && e.message)];
  }
});
process.stdout.write(JSON.stringify(out));
"""
PY_PBT = """import json, sys
docs = json.load(open(sys.argv[1], encoding="utf-8"))
out = []
for d in docs:
    try:
        out.append(["ok", repr(json.loads(d))])
    except json.JSONDecodeError as e:
        out.append(["err", e.msg, e.pos, e.lineno, e.colno, str(e)])
    except RecursionError:
        out.append(["skip"])
sys.stdout.write(json.dumps(out))
"""


def gen_docs(n: int, seed: int) -> list[str]:
    import random
    rnd = random.Random(seed)

    def value(depth: int):
        k = rnd.randrange(9 if depth < 4 else 5)
        if k == 0:
            return rnd.choice([None, True, False])
        if k == 1:
            return rnd.randrange(-10**6, 10**6)
        if k == 2:
            return rnd.choice([0.5, -2.25, 1e-7, 3.0, float("nan"), float("inf"), -float("inf")])
        if k in (3, 4):
            return "".join(rnd.choice("ab \"\\\né\U0001F600\x01/") for _ in range(rnd.randrange(5)))
        if k in (5, 6):
            return [value(depth + 1) for _ in range(rnd.randrange(4))]
        return {"k" + str(i) + rnd.choice(["", "é", "\U0001F600"]): value(depth + 1) for i in range(rnd.randrange(4))}

    docs = []
    while len(docs) < n:
        base = json.dumps(value(0), indent=rnd.choice([None, None, 1]), ensure_ascii=rnd.random() < 0.5)
        d = list(base)
        for _ in range(rnd.randrange(0, 4)):
            op = rnd.randrange(4)
            pos = rnd.randrange(len(d) + 1)
            if op == 0:
                d.insert(pos, rnd.choice(ALPHABET))
            elif op == 1 and d:
                del d[min(pos, len(d) - 1)]
            elif op == 2 and d:
                d[min(pos, len(d) - 1)] = rnd.choice(ALPHABET)
            else:
                d = d[:pos]
        docs.append("".join(d))
    return docs


def pbt(runtime_dir: Path, n: int, seed: int, tag: str) -> tuple[int, int, list[str]]:
    work = (SCRATCH / f"pbt_{tag}").resolve()
    work.mkdir(parents=True, exist_ok=True)
    docs = gen_docs(n, seed)
    (work / "docs.json").write_text(json.dumps(docs), encoding="utf-8")
    (work / "pbt.mjs").write_text(NODE_PBT, encoding="utf-8")
    (work / "pbt.py").write_text(PY_PBT, encoding="utf-8")
    rc, so, se = L.spawn.run_capped(L.spawn.oracle_argv() + ["-X", "utf8", str(work / "pbt.py"), str(work / "docs.json")],
                                    cwd=str(work), timeout=120, oracle=True, out_limit=L.OUT_LIMIT)
    if rc != 0:
        raise SystemExit(f"PBT oracle failed: {se[-500:]}")
    want = json.loads(so)
    rc, so, se = L.spawn.run_capped(["node", str(work / "pbt.mjs"), str(runtime_dir), str(work / "docs.json")],
                                    cwd=str(work), timeout=120, out_limit=L.OUT_LIMIT)
    if rc != 0:
        raise SystemExit(f"PBT node side failed: {se[-500:]}")
    got = json.loads(so)
    bad, shown, errs = 0, [], 0
    for d, w, g in zip(docs, want, got):
        if w == ["skip"]:
            continue
        errs += w[0] == "err"
        if w != g:
            bad += 1
            if len(shown) < 8:
                shown.append(ascii(f"{d!r}: CPython {w} vs runtime {g}"))
    return bad, errs, shown


# ---- review r1 SF2: class PATTERNS over exceptions agree with `except` (the cross-copy arm included) ----
MATCH_PROG = r'''import json


def match_probe(e):
    out = []
    match e:
        case KeyError():
            out.append("KeyError")
        case ValueError():
            out.append("ValueError")
        case _:
            out.append("fell")
    match e:
        case Exception():
            out.append("Exception")
        case _:
            out.append("fell")
    match e:
        case TypeError() | ArithmeticError():
            out.append("WRONG")
        case BaseException():
            out.append("BaseException")
        case _:
            out.append("fell")
    match e:
        case LookupError():
            out.append("WRONG")
        case _:
            out.append("not-lookup")
    return " ".join(out)


for d in ["[1,]", "{", "x", "[1 2]"]:
    try:
        json.loads(d)
    except Exception as e:
        print("match loads", repr(d), match_probe(e))
a = []
a.append(a)
try:
    json.dumps(a)
except Exception as e:
    print("match dumps", match_probe(e))
try:
    json.dumps({1, 2})
except Exception as e:
    match e:
        case TypeError():
            print("match dumps-set TypeError")
        case _:
            print("match dumps-set fell")
try:
    int("x")
except Exception as e:
    print("match local", match_probe(e))
try:
    {}["k"]
except Exception as e:
    match e:
        case LookupError():
            print("match local-key LookupError")
        case _:
            print("match local-key fell")
for v in [5, "s", None, [1], 2.5]:
    match v:
        case Exception():
            print("nonexc WRONG", repr(v))
        case BaseException():
            print("nonexc WRONG base", repr(v))
        case _:
            print("nonexc ok", repr(v))
'''
# the pre-fix lowering of a builtin-exception class pattern, restored in the emitted JS
MATCH_MUTANT = (r"\((\$match\d*) instanceof Error && __pyExcMatch\(\1, (\w+)\)", r"(\1 instanceof \2")

# ---- review r1 SF3 / SF4: json.loads' argument rule, json.load without read() ----
SF3_ARGS = ["123", "None", "['[1]']", "1.5", "True", "{'a': 1}", "(1,)",
            "b'[1]'", "bytearray(b'{\"a\": 2}')", "b'\\xef\\xbb\\xbf[3]'", "b''", "b'[1'", "b'\\xff['",
            "b'\"\\xed\\xa0\\x80\"'", "b'\\xef\\xbb\\xbf\\xff'", "b'  \\xc3\\xa9'"]
for _s in ('[1]', '["é"]', '"\U0001F600"'):
    for _e in ('utf-16', 'utf-16-le', 'utf-16-be', 'utf-32', 'utf-32-le', 'utf-32-be'):
        SF3_ARGS.append(repr(_s.encode(_e)))
SF3_ARGS += [repr(b'\xff\xfe[\x00'), repr(b'[\x001\x00]'), repr(b'\x00\x00\x00[\x00\x00\x00'), repr(b'[\x00\x00\x00]\x00'),
             repr(b'\x00\x00\x11\x00' + b'\x00' * 4), repr('"\ud800"'.encode('utf-16-le', 'surrogatepass')),
             repr('"\udc00"'.encode('utf-32-be', 'surrogatepass')), repr(b'\x00['), repr(b'[\x00')]
SF3_PROG = "\n".join([
    "import json",
    "",
    "",
    "def arg_probe(x):",
    "    try:",
    "        return 'ok ' + repr(json.loads(x))",
    "    except Exception as e:",
    "        return type(e).__name__ + ': ' + str(e)",
    "",
    "",
    "class NoRead:",
    "    pass",
    "",
    "",
    "def load_probe(x):",
    "    try:",
    "        return 'ok ' + repr(json.load(x))",
    "    except Exception as e:",
    "        return type(e).__name__ + ': ' + str(e)",
    "",
    "",
    *[f"print('arg', {i}, arg_probe({a}))" for i, a in enumerate(SF3_ARGS)],
    "print('load', load_probe(NoRead()))",
    "print('load', load_probe(5))",
    "print('load', load_probe(None))",
    "print('load', load_probe('[1]'))",
    "",
])
SF3_MUTANT = ("stdlib/json.js", '    if (typeof s !== "string") s = __jsonArgText(s);', "")
SF4_MUTANT = ("stdlib/json.js", "    throw new AttributeError(`'${__pyTypeName(file)}' object has no attribute 'read'`);",
              '    throw new Error("json.load() requires file I/O");')


def lane_xcopy(prog: str, work: Path, sub=None) -> str:
    """`pyths compile` + node with TWO runtime copies -- the program on runtime/src, the stdlib json module on
    a separate copy (what `pyths run` does: the inline runtime + the materialized package) -- with an
    optional regex rewrite of the emitted JS (the pre-fix lowering, for the paired control)."""
    import re
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    other = L.mutant_runtime(work / "stdlib_copy", [])
    p = work / "prog.ps"
    p.write_text(prog, encoding="utf-8", newline="\n")
    js = work / "prog.js"
    if js.exists():
        js.unlink()
    rc, so, se = L.spawn.run_capped([str(L.PYTHS), "compile", str(p), "--target", "js", "-o", str(js), "--no-dts"],
                                    cwd=str(work), env={**L.os.environ, "PYTHS_NO_CACHE": "1"}, timeout=L.TIMEOUT)
    if rc != 0 or not js.exists():
        return f"<compile rc={rc}> {(so + se)[-300:]}\n"
    text = js.read_text(encoding="utf-8")
    if sub is not None:
        text, k = re.subn(sub[0], sub[1], text)
        if k == 0:
            raise SystemExit("the emitted-JS mutant did not apply: a control that cannot bite is vacuous")
    text = re.sub(r'from\s+["\']pyths-runtime/stdlib/(\w+)["\']',
                  lambda m: f'from "{(other / "src" / "stdlib" / (m.group(1) + ".js")).as_uri()}"', text)
    js.write_text(text, encoding="utf-8")
    L.rewire(js)
    (work / "run.mjs").write_text(L.RUNNER, encoding="utf-8")
    rc, out, err = L.spawn.run_capped(["node", str(work / "run.mjs"), str(js)], cwd=str(work), timeout=L.TIMEOUT,
                                      out_limit=L.OUT_LIMIT)
    out = out.replace("\r\n", "\n")
    return out if out or rc == 0 else f"<rc={rc}> {err[-300:]}\n"


def review_spots() -> bool:
    ok = True
    for name, prog, lanes, mutants in (
        ("SF2 class patterns", MATCH_PROG,
         (("js", lambda w: L.lane_js(MATCH_PROG, w)[0]), ("xcopy", lambda w: lane_xcopy(MATCH_PROG, w)),
          ("pkg", lambda w: L.lane_pkg(MATCH_PROG, w)[0])),
         (("instanceof-lowering mutant (xcopy)", lambda w: lane_xcopy(MATCH_PROG, w, MATCH_MUTANT)),)),
        ("SF3/SF4 argument rule", SF3_PROG,
         (("js", lambda w: L.lane_js(SF3_PROG, w)[0]), ("pkg", lambda w: L.lane_pkg(SF3_PROG, w)[0])),
         (("JSON.parse-coercion mutant (pkg)",
           lambda w: L.lane_pkg(SF3_PROG, w, runtime_dir=L.mutant_runtime(w / "rt", [SF3_MUTANT]))[0]),
          ("load-without-read mutant (pkg)",
           lambda w: L.lane_pkg(SF3_PROG, w, runtime_dir=L.mutant_runtime(w / "rt", [SF4_MUTANT]))[0]))),
    ):
        tag = name.split()[0].replace("/", "_")
        want = L.oracle(prog, SCRATCH / f"{tag}_oracle")
        n = len(want.splitlines())
        for lane, run in lanes:
            bad, shown = L.compare_lines(want, run(SCRATCH / f"{tag}_{lane}"), limit=8)
            print(f"{name} [{lane}]: {n - bad}/{n} lines match CPython")
            for s in shown:
                print("   ", ascii(s))
            ok &= bad == 0
        for mname, run in mutants:
            bad, _ = L.compare_lines(want, run(SCRATCH / f"{tag}_{mname.split()[0]}"))
            print(f"{name} {mname}: {'RED' if bad else 'GREEN (the control did not bite)'} ({bad} lines differ)")
            ok &= bad > 0
    return ok


def main() -> int:
    if "--emit" in sys.argv[1:]:
        return emit()
    if "--review-only" in sys.argv[1:]:
        return 0 if review_spots() else 1
    ok = True
    n = 3000
    bad, errs, shown = pbt(L.RUNTIME_DIR, n, 20261018, "shipped")
    print(f"PBT ({n} generated documents, {errs} malformed): {n - bad}/{n} equal CPython's outcome")
    for s in shown:
        print("   ", s)
    ok &= bad == 0
    mut = L.mutant_runtime(SCRATCH / "mut_bound", [BOUND_MUTANT])
    mbad, _, _ = pbt(mut, n, 20261018, "mut_bound")
    print(f"PBT \\uXXXX-bound mutant: {'RED' if mbad else 'GREEN (the control did not bite)'} ({mbad} differ)")
    ok &= mbad > 0
    prog = program()
    want = L.oracle(prog, SCRATCH / "oracle")
    ok = True
    for lane, got in (("js (pyths run)", L.lane_js(prog, SCRATCH / "js")[0]),
                      ("pkg (runtime/src)", L.lane_pkg(prog, SCRATCH / "pkg")[0])):
        bad, shown = L.compare_lines(want, got, limit=12)
        print(f"{lane}: {len(want.splitlines()) - bad}/{len(want.splitlines())} lines match CPython")
        for s in shown:
            print("   ", s)
        ok &= bad == 0
    mut = L.mutant_runtime(SCRATCH / "mut_raw", [RAW_MUTANT])
    got = L.lane_pkg(prog, SCRATCH / "mut", runtime_dir=mut)[0]
    bad, _ = L.compare_lines(want, got)
    print(f"raw-rethrow mutant: {'RED' if bad else 'GREEN (the control did not bite)'} ({bad} lines differ)")
    ok &= bad > 0
    ok &= review_spots()
    print("json JSONDecodeError SPOT: " + ("GREEN (PBT + both lanes = CPython, both mutants RED)" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
