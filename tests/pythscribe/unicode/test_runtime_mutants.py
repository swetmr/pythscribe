"""Paired mutant controls for the MU1 JS runtime (A.4-U validation V-U8, V-U9, V-U10, V-U12, V-U16, V-U17).

Each mutant is the plausible wrong method a validation table names, applied as a text edit to a COPY of the shipped
`runtime/src`; its witness rows are compiled by the real `pyths` and run on node against that copy. A control is
GREEN when every witness DIFFERS from the live CPython outcome (the mutant is caught), and the same witnesses on the
unmutated runtime EQUAL CPython (the control is not vacuous). The mutants are never applied to the real tree.
"""
from __future__ import annotations

import functools
import shutil
from pathlib import Path

import pytest

import _oracle as O

REPO = Path(__file__).resolve().parents[3]
RUNTIME = REPO / "runtime" / "src"

DT = ["from datetime import datetime, date"]
DEC = ["from decimal import Decimal"]
FR = ["from fractions import Fraction"]
JS = ["import json"]
KIND = ["r = 'none'", "try:", "    Decimal('x')", "except ValueError:", "    r = 'V'", "except ArithmeticError:",
        "    r = 'A'"]

# (id, validation row, file, old, new, witnesses [(setup, expr)][, host -- default node])
MUTANTS = [
    # ---- V-U8: str -> number
    ("float_trim_back", "V-U8", "operators.js",
     "const t = __asciiCStrip(__bytesRepr !== null ? x : __ucdTransformNumeric(x));",
     "const t = __asciiCStrip(__bytesRepr !== null ? x : __ucdTransformNumeric(x.trim()));",
     [((), "float('\\ufeff1.5')")]),
    ("float_no_transform", "V-U8", "operators.js",
     "const t = __asciiCStrip(__bytesRepr !== null ? x : __ucdTransformNumeric(x));",
     "const t = __asciiCStrip(__bytesRepr !== null ? x : x);",
     [((), "float('\u0661\u0662\u0663.\u0665')")]),
    ("complex_no_transform", "V-U8", "operators.js",
     "    let t = __ucdTransformNumeric(src);\n", "    let t = src;\n",
     [((), "complex('\u0661e\u0662j')")]),
    ("int_strip_x1c", "V-U8", "operators.js",
     "        s = __ucdTransformNumeric(src);\n    }\n    const sp = (c) => c === \" \" || c === \"\\t\"",
     "        s = __ucdTransformNumeric(src);\n    }\n    const sp = (c) => c === \"\\x1c\" || c === \" \" || c === \"\\t\"",
     # (an explicit base: a plain `int(str)` of ASCII text is decided by the ASCII front, before this strip)
     [((), "int('\\x1c5', 10)")]),
    ("int_transform_applied_to_bytes", "V-U8", "operators.js",
     "        for (const ch of src) s += __pyFnCall(__pyExcHost(ch.charCodeAt), ch, 0) < 128 ? ch : \"?\";",
     "        s = __ucdTransformNumeric(src);",
     [((), "int(b'\\xa05')")]),
    ("float_transform_applied_to_bytes", "V-U8", "operators.js",
     "const t = __asciiCStrip(__bytesRepr !== null ? x : __ucdTransformNumeric(x));",
     "const t = __asciiCStrip(__ucdTransformNumeric(x));",
     [((), "float(b'\\xa01.5')")]),
    ("isdigit_for_isdecimal", "V-U8", "ucd.js",
     "        const d = ((w >>> 14) & 0xF) - 1;\n        if (d < 0) {\n            out += \"?\";",
     "        const d = c === 0xB2 ? 2 : ((w >>> 14) & 0xF) - 1;\n        if (d < 0) {\n            out += \"?\";",
     [((), "int('\u00b2')")]),
    ("int_message_unit_slice", "V-U8", "operators.js",
     "`invalid literal for int() with base ${base}: ${__cpSlice(reprText ?? pyRepr(src), 200)}`",
     "`invalid literal for int() with base ${base}: ${(reprText ?? pyRepr(src)).slice(0, 200)}`",
     [((), "int('\\U0001f600' * 150)")]),
    ("decimal_kind_valueerror", "V-U8", "stdlib/decimal.js",
     "export class DecimalException extends ArithmeticError {", "export class DecimalException extends ValueError {",
     [(DEC + KIND, "r")]),
    ("decimal_no_isspace_strip", "V-U8", "stdlib/decimal.js",
     "    while (j < k && __ucdIsspace(cps[j])) j++;\n    while (k > j && __ucdIsspace(cps[k - 1])) k--;",
     "    while (j < k && (cps[j] === 32 || (cps[j] >= 9 && cps[j] <= 13))) j++;\n"
     "    while (k > j && (cps[k - 1] === 32 || (cps[k - 1] >= 9 && cps[k - 1] <= 13))) k--;",
     [(DEC, "repr(Decimal('\\x1c12\\x1c'))")]),
    ("fraction_raw_message", "V-U8", "stdlib/fractions.js",
     "throw new ValueError(`Invalid literal for Fraction: ${pyRepr(raw)}`);",
     "throw new ValueError(`Invalid literal for Fraction: '${raw}'`);",
     [(FR, "Fraction('\\u200b1')")]),
    ("strptime_ascii_digit_slots", "V-U8", "stdlib/datetime.js",
     "$r, /\\\\d/g, `[${DEC}]`)", "$r, /\\\\d/g, \"[0-9]\")",
     [(DT, "str(datetime.strptime('1\u0662', '%d'))")]),
    ("strptime_y_pivot", "V-U8", "stdlib/datetime.js",
     "year = v <= 68 ? v + 2000 : v + 1900;", "year = 2000 + v;",
     [(DT, "str(datetime.strptime('99', '%y'))")]),
    ("strptime_f_no_pad", "V-U8", "stdlib/datetime.js",
     "fraction = _strpInt(t + \"0\".repeat(6 - __ucdCodePoints(t).length));", "fraction = _strpInt(t);",
     [(DT, "str(datetime.strptime('1.5', '%S.%f'))")]),
    ("strptime_j_ignored", "V-U8", "stdlib/datetime.js",
     "else if (g === \"j\") julian = _strpInt(t);", "else if (g === \"j\") julian = null;",
     [(DT, "str(datetime.strptime('2020 32', '%Y %j'))")]),
    ("strptime_dollar_anchor", "V-U8", "stdlib/datetime.js",
     "const compiled = { re: new RegExp(js, \"u\"), groups };", "const compiled = { re: new RegExp(js + \"$\", \"u\"), groups };",
     [(DT, "str(datetime.strptime('\u0661\u0662', '%H'))")]),
    # ---- V-U9: the comparator sites (the exhaustive leg holds the __ucdCmp mutants)
    ("json_sort_keys_unit_order", "V-U9", "stdlib/json.js",
     "if (ka === \"s\") return __pyStrKeyCmp(a, b);", "if (ka === \"s\") return a < b ? -1 : a > b ? 1 : 0;",
     [(JS, "json.dumps({'\\U0001f600': 1, '\\uff5a': 2}, sort_keys=True)")]),
    ("dir_bare_sort", "V-U9", "runtime.js",
     "return __PY_STAMP.fresh([...out].sort(__pyStrKeyCmp));", "return __PY_STAMP.fresh([...out].sort());",
     [(["class O:", "    pass", "o = O()", "setattr(o, '\\U0001f600', 1)", "setattr(o, '\\uff5a', 2)"],
       "[n for n in dir(o) if not n.startswith('_')]")]),
    # ---- V-U10: repr (the exhaustive leg is test_repr_exhaustive)
    ("repr_unassigned_printed_raw", "V-U10", "ucd.js",
     "export function __ucdPrintable(cp) {\n",
     "export function __ucdPrintable(cp) {\n    if (cp === 0x378) return true;\n",
     [((), "repr('\\u0378')")]),
    # ---- V-U12: the ASCII fast path
    ("ascii_wrong_entry", "V-U12", "ucd.js",
     "return __isAscii(s) ? __pyFnCall(__pyExcHost(s.toLowerCase), s) : undefined;",
     "return __isAscii(s) ? s.toLowerCase().replaceAll(\"i\", \"\\u0131\") : undefined;",
     [((), "'I'.lower()")]),
    # the flag forced true sends every string to the HOST's casing: node 22 / Deno agree with CPython 3.14.7 on every
    # single-cp lower/upper (measured 2026-10-18), Bun 1.3.14 differs on 27 Unicode-16 cps, so the witness runs on Bun
    ("ascii_lying_flag", "V-U12", "ucd.js",
     "export function __isAscii(s) {\n", "export function __isAscii(s) {\n    return true;\n",
     [((), "'\\u1c89'.lower()"), ((), "'\\u019b'.upper()")], "bun"),
    # ---- V-U16: json.dumps escaping
    ("json_ensure_ascii_ignored", "V-U16", "stdlib/json.js",
     "const re = ensureAscii ? /[\\\\\"]|[^\\x20-\\x7e]/g : /[\\x00-\\x1f\\\\\"]/g;",
     "const re = /[\\x00-\\x1f\\\\\"]/g;",
     [(JS, "json.dumps('\\u00e9')")]),
    ("json_upper_hex", "V-U16", "stdlib/json.js",
     "(($r) => __pyFnCall(__pyExcHost($r.toString), $r, 16))(", "(($r) => $r.toString(16).toUpperCase())(",
     [(JS, "json.dumps('\\u00e9')")]),
    ("json_7f_printable", "V-U16", "stdlib/json.js",
     "const re = ensureAscii ? /[\\\\\"]|[^\\x20-\\x7e]/g", "const re = ensureAscii ? /[\\\\\"]|[^\\x20-\\x7f]/g",
     [(JS, "json.dumps('\\x7f')")]),
    # ---- V-U17: format mini-language
    ("format_width_ascii_only", "V-U17", "runtime.js",
     "return c < 0x80 ? (c >= 48 && c <= 57 ? c - 48 : -1) : __ucdDecimal(__pyFnCall(__pyExcHost(ch.codePointAt), ch, 0));",
     "return c < 0x80 ? (c >= 48 && c <= 57 ? c - 48 : -1) : -1;",
     [((), "format(5, '\u0661\u0660')")]),
    ("format_isdigit_for_width", "V-U17", "runtime.js",
     "return c < 0x80 ? (c >= 48 && c <= 57 ? c - 48 : -1) : __ucdDecimal(__pyFnCall(__pyExcHost(ch.codePointAt), ch, 0));",
     "return c < 0x80 ? (c >= 48 && c <= 57 ? c - 48 : -1) : c === 0xB2 ? 2 : __ucdDecimal(ch.codePointAt(0));",
     [((), "format(5, '\u00b25')")]),
    ("format_unicode_zero_flag", "V-U17", "runtime.js",
     "if (i < chars.length && chars[i] === \"0\") { opts.zero = true; i++; }",
     "if (i < chars.length && (chars[i] === \"0\" || chars[i] === \"\\u0660\")) { opts.zero = true; i++; }",
     [((), "format(5, '\u0660\u0665')")]),
    ("field_names_ascii_regex", "V-U17", "runtime.js",
     "const dv = cp < 0x80 ? (cp >= 48 && cp <= 57 ? cp - 48 : -1) : __ucdDecimal(cp);",
     "const dv = cp < 0x80 ? (cp >= 48 && cp <= 57 ? cp - 48 : -1) : -1;",
     [((), "'{\u0661}'.format('a', 'b')")]),
    ("field_half_fix_manual_flag", "V-U17", "runtime.js",
     "            manual = true;\n        }\n        let val;",
     "            manual = /^[0-9]+$/.test(first);\n        }\n        let val;",
     [((), "'{\u0660}{}'.format('a', 'b')")]),
    ("pct_message_raw_char", "V-U17", "runtime.js",
     "const shown = cp >= 0x1f && cp <= 0x7e ? String.fromCharCode(cp) : \"?\";",
     "const shown = String.fromCodePoint(cp);",
     [((), "'%\u0661\u0660d' % 5")]),
    ("pct_message_off_by_one", "V-U17", "runtime.js",
     "const shown = cp >= 0x1f && cp <= 0x7e ? String.fromCharCode(cp) : \"?\";",
     "const shown = cp >= 0x20 && cp <= 0x7e ? String.fromCharCode(cp) : \"?\";",
     [((), "'%\\x1fd' % 5")]),
    # ---- MU1 r1 review blockers (each mutant = the shape the review found, or the natural wrong twin)
    ("b1_neg_flips_nan_sign", "r1-B1", "stdlib/decimal.js",
     "function _unary(a, neg, ctx) {\n    const x = __pyExcHost(_tri)(a);\n    if (_isSpecial(x)) {\n        const ans = _checkNans(a, undefined, ctx);\n"
     "        if (ans !== null) return ans;",
     "function _unary(a, neg, ctx) {\n    const x = __pyExcHost(_tri)(a);\n    if (_isSpecial(x)) {\n        const ans = _checkNans(a, undefined, ctx);\n"
     "        if (ans !== null) return neg ? _dec(_tri(ans).sign ^ 1, _tri(ans).int, _tri(ans).exp) : ans;",
     [(DEC, "str(-Decimal('NaN'))"), (DEC, "str(-Decimal('-NaN5'))")]),
    ("b1_snan_does_not_signal", "r1-B1", "stdlib/decimal.js",
     "        if (an === 2) return __pyFnCall(__pyExcHost(ctx.raise), ctx, \"InvalidOperation\", __pyExcHost(_tri)(a));",
     "        if (false) return ctx.raise(\"InvalidOperation\", _tri(a));",
     [(DEC, "str(abs(Decimal('sNaN')))"), (DEC, "str(-Decimal('-sNaN7'))")]),
    ("b1_pos_is_identity", "r1-B1", "stdlib/decimal.js",
     "    __pos__() { return _run((ctx) => _unary(this, false, ctx)); }",
     "    __pos__() { return this; }",
     [(DEC, "str(+Decimal('-0'))"), (DEC, "str(+Decimal('1.2345678901234567890123456789012'))")]),
    ("b2_no_hour_24_rule", "r1-B2", "stdlib/datetime.js", "    if (H === 24) {", "    if (false) {",
     [(DT, "repr(datetime.fromisoformat('2020-01-01T24:00:00'))"),
      (DT, "repr(datetime.fromisoformat('2020-01-01T24:00:01'))")]),
    ("s1_space_as_digit", "r1-S1", "stdlib/datetime.js", "        if (cp === 0x20) continue;\n", "",
     [(DT, "repr(datetime.strptime('2020-01- 7', '%Y-%m-%d'))")]),
    ("b3a_attr_silent_none", "r1-B3a", "runtime.js", "                val = pyGetattr(val, name);",
     "                val = val == null ? undefined : val[name];",
     [((), "'{0.zz}'.format(3)")]),
    ("b3a_trailing_junk_accepted", "r1-B3a", "runtime.js",
     "                throw new ValueError(\"Only '.' or '[' may follow ']' in format field specifier\");",
     "                break;",
     [((), "'{0[a]b}'.format({'a': 1})")]),
    ("b3a_bracket_blind_scanner", "r1-B3a", "runtime.js",
     "                if (c === \"[\") {\n                    while (j < n && fmt[j] !== \"]\") j++;\n                    continue;\n                }",
     "",
     [((), "'{0[}]}'.format({'}': 7})")]),
    ("b3b_alt_repr_no_point", "r1-B3b", "runtime.js", "            if (opts.alt) {\n                const e = __pyFnCall(__pyExcHost(s.indexOf), s, \"e\");",
     "            if (false) {\n                const e = __pyFnCall(__pyExcHost(s.indexOf), s, \"e\");",
     [((), "format(1e20, '#')"), ((), "format(5e-324, '#10')")]),
]


def _copy(tmp: Path) -> Path:
    dst = tmp / "src"
    shutil.copytree(RUNTIME, dst, ignore=shutil.ignore_patterns("*.map", "*.test.mjs", "fixtures"))
    return dst


def _run_on(src_dir: Path, rows, tmp: Path, name: str, host: str = "node"):
    mjs = O.compile_program(O.row_program(rows), tmp, name)
    text = mjs.read_text(encoding="utf-8").replace(RUNTIME.as_uri(), src_dir.as_uri())
    mjs.write_text(text, encoding="utf-8", newline="\n")
    r = O.run_host(host, mjs)
    try:
        return [O.decode(v) for v in O.last_json_line(r.stdout)]
    except Exception:  # noqa: BLE001
        return [("harness", (r.stderr or r.stdout)[-800:])] * len(rows)


@functools.lru_cache(maxsize=None)
def _cpython(rows_key):
    w = O.scratch_dir("mut_cp")
    try:
        return O.run_rows_cpython(O.oracle("3.14"), [(list(s), e) for s, e in rows_key], w, "cp")
    finally:
        shutil.rmtree(w, ignore_errors=True)


@pytest.fixture(scope="module", autouse=True)
def _need_hosts():
    O.host_cmd("node")
    O.pyths_bin()


_PARAMS = [m if len(m) == 7 else (*m, "node") for m in MUTANTS]


@pytest.mark.parametrize("mid,vrow,rel,old,new,wits,host", _PARAMS, ids=[m[0] for m in _PARAMS])
def test_mutant_is_red_and_shipped_is_green(mid, vrow, rel, old, new, wits, host, tmp_path):
    O.host_cmd(host)
    rows = [(list(s), e) for s, e in wits]
    want = _cpython(tuple((tuple(s), e) for s, e in wits))
    shipped = _run_on(RUNTIME, rows, tmp_path, "shipped", host)
    assert shipped == want, f"{mid}: the SHIPPED runtime differs from CPython on the witness (control vacuous): " \
        f"{O.show(shipped)} vs {O.show(want)}"
    src = _copy(tmp_path)
    f = src / rel
    text = f.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{mid}: mutant anchor not unique in {rel}"
    f.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
    got = _run_on(src, rows, tmp_path, "mutant", host)
    for (s, e), g, w in zip(rows, got, want):
        assert g != w, f"{mid} ({vrow}): the mutant still equals CPython on {e!r} = {O.show(w)} (the control is GREEN " \
            f"on its own witness)"
        assert g[0] != "harness", f"{mid}: the mutant crashed the harness instead of diverging: {O.show(g)}"
