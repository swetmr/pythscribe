#!/usr/bin/env python3
"""Generated differential rows for #734: `re` positions and `.` / classes count code points on a `str` that holds a
character outside the Basic Multilingual Plane.

Axes (every cell is one row, run through CPython 3.14.7 and through the shipped paths `pyths run` and
`pyths compile` + node, for a head binary and optionally a base binary):
  pattern form (literal, `.`, classes, negated classes, ranges across the BMP boundary, quantifiers, groups,
  alternation, anchors, look-around, back-references, escapes, `\\w \\W \\b \\d \\s`)
  x flags (0, I, S, M, and X as the int flag 64)
  x text (ASCII, BMP non-ASCII, one character outside the BMP at the start / middle / end, several, case pairs
  outside the BMP, `ſ` / `K` for the ASCII word classes, a lone surrogate made at run time, empty)
  x function (the eight module functions; the five `Pattern` search methods with pos / endpos; `Pattern.sub`,
  `subn`, `split`; a `sub` callable that reads `m.start()` / `m.end()`)
  x observable (the value; for a match: span, every group's span and text, groupdict, pos, endpos, the
  `string` slice and repr; the exception type and message).

    python3.14 tests/differential/gen_re_astral_rows.py --pyths target/release/pyths [--repo .]
        [--base <pyths> --base-repo <tree>] [--json out.json] [--only <substring>]

Classification per row and lane: EQUAL (head == CPython); REFUSED (head raised a `LINC:` refusal or the documented
`NotImplementedError`, or the program was refused at compile time); ASCII-CLASS (the pattern uses `\\w \\W \\b \\B
\\d \\D` and head equals CPython run with `re.ASCII`: D-B8-re, out of scope); WRONG (any other difference). With
--base, a row the base got right (EQUAL) that head changed is counted (`base-right changed`). The run fails unless
WRONG and base-right changed are 0.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "conformance"))
from spawn import run_capped  # noqa: E402

E, F = "\U0001F600", "\U0001F680"
DU, DL = "\U00010400", "\U00010428"   # DESERET CAPITAL / SMALL LONG I: a case pair outside the BMP
PATTERNS = [
    # literals
    "b", "ab", E, "a" + E, E + "b",
    # `.`
    ".", "a.b", ".+", "..", ".b",
    # classes, negated classes, ranges (across the BMP boundary too)
    "[ab]", "[^a]", "[^ab]+", "[a-c]+", "[" + E + "b]", "[^" + E + "]", "[^" + E + "b]+",
    r"[\u00e0-\U0001F64F]", r"[\U0001F600-\U0001F64F]+", r"[\uFF00-\U00010000]", "[a-" + E + "]+",
    "[" + DU + "-\U0001044F]", "[]" + E + "]",
    # quantifiers
    "a*", "x*", ".?", E + "+", E + "{2}", ".{2,3}", "b{,2}", ".*?b", "(?:" + E + "b)+", "b{",
    # groups, back-references, alternation
    "(a)(.)", "(?P<n>.)b", r"(.)\1", "(?P<n>.)(?P=n)", "(a)|(.)", "b|" + E, "x|.",
    # anchors
    "^.", ".$", r"\A.", r".\Z", "^b",
    # look-around
    "(?=b).", "(?<=" + E + ")b", "(?<=.)b", "a(?=..)", "(?<!a)b", "(?!b).", "(?<=a).",
    # escapes
    re.escape(E + "#a"), r"\#.", r"\x61.", r"\u00e9", r"\U0001F600|b", r"[\x61-\x62]",
    # the ASCII word / digit / space classes (D-B8-re)
    r"\w+", r"\W", r"\b.", r"\d", r"\s.",
    # case-insensitive matching outside the BMP
    DU, "[" + DU + "]",
]
FLAGS = ["0", "re.I", "re.S", "re.M"]
X_PATTERNS = ["b", ".", "[^a]"]     # VERBOSE (the int 64: `re.X` itself is off the inclusion table)
TEXTS = ["ab\nb", "\u00e9a\u00dfb\n\u041f\u0440b", E + "ab", "a" + E + "b", "ab" + E,
         "a" + E + E + "b" + F + "\n" + E + "b", DL + "b" + DU + "a", "\u017fKsk b", "\u017fK" + E + "b", "", E]
# a lone surrogate: the compiler refuses the literal; `chr` makes one at run time
LONE = ("chr(0xD800)", "'a' + chr(0xD800) + 'b'")

PRELUDE = r'''
import re
def _m(m, ng):
    if m is None:
        return None
    return (m.span(), tuple(m.span(i) for i in range(ng + 1)), tuple(m.group(i) for i in range(ng + 1)),
            m.groupdict(), m.pos, m.endpos, m.string[m.start():m.end()], repr(m))
def _row(rid, ng, f):
    try:
        r = f()
        if hasattr(r, '__next__'):
            r = [_m(x, ng) for x in r]
        elif r is not None and not isinstance(r, (list, str, tuple)):
            r = _m(r, ng)
        out = repr(r)
    except BaseException as e:
        out = repr(('<raise>', type(e).__name__, str(e)))
    print('ROW', rid, out)
def _cb(m):
    return '%d:%d' % (m.start(), m.end())
'''


def calls(text_src: str, n: int) -> list[tuple[str, str]]:
    """(row suffix, call expression) for one text; `Pat` / `Fl` name the pattern and the flags in the program."""
    t = text_src
    out = [
        ("search", f"re.search(Pat, {t}, Fl)"), ("match", f"re.match(Pat, {t}, Fl)"),
        ("fullmatch", f"re.fullmatch(Pat, {t}, Fl)"), ("findall", f"re.findall(Pat, {t}, Fl)"),
        ("finditer", f"re.finditer(Pat, {t}, Fl)"),
        ("sub_tpl", f"re.sub(Pat, r'<\\g<0>>', {t}, 0, Fl)"), ("sub_cb", f"re.sub(Pat, _cb, {t}, 0, Fl)"),
        ("subn_2", f"re.subn(Pat, '#', {t}, 2, Fl)"), ("split", f"re.split(Pat, {t}, 0, Fl)"),
        ("split_1", f"re.split(Pat, {t}, 1, Fl)"),
        ("P.sub_cb", f"P.sub(_cb, {t})"), ("P.subn", f"P.subn('<\\\\g<0>>', {t})"), ("P.split", f"P.split({t})"),
    ]
    idx = sorted({0, 1, 2, n // 2, max(n - 1, 0), n})
    pe = list(dict.fromkeys([()] + [(p,) for p in idx] + [(p, e) for p in (0, 1, 2) for e in idx if e >= p] + [(n, 1)]))
    for meth in ("search", "match", "fullmatch", "findall", "finditer"):
        for args in pe:
            a = ", ".join(str(x) for x in args)
            out.append((f"P.{meth}({a.replace(' ', '')})", f"P.{meth}({t}{', ' if a else ''}{a})"))
    return out


def programs():
    """Yield (program id, source, [row ids], ascii_oracle_source)."""
    groups = []
    for pat in PATTERNS:
        for fl in FLAGS:
            groups.append((pat, fl, [(repr(t), len(t)) for t in TEXTS] + [(src, len(eval(src))) for src in LONE]))
    for pat in X_PATTERNS:
        groups.append((pat, "64", [(repr(t), len(t)) for t in TEXTS[2:5]]))
    for k, (pat, fl, texts) in enumerate(groups):
        ng = re.compile(pat).groups
        body, ids = [], []
        for ti, (tsrc, n) in enumerate(texts):
            for suf, expr in calls(tsrc, n):
                rid = f"{pat!r}|{fl}|t{ti}|{suf}"
                ids.append(rid)
                body.append(f"_row({rid!r}, {ng}, lambda: {expr})")
        head = [PRELUDE, f"Pat = {pat!r}", f"Fl = {fl}"]
        prog = "\n".join(head + [f"P = re.compile(Pat, Fl) if Fl != 64 else None"] + body) + "\n"
        # (the X programs have no compiled pattern: their Pattern rows raise the same as the module rows would)
        asc = "\n".join(head[:1] + [f"Pat = {pat!r}", f"Fl = ({fl}) | re.ASCII",
                                    "P = re.compile(Pat, Fl) if Fl != (64 | re.ASCII) else None"] + body) + "\n"
        yield f"p{k:03d}", prog, ids, asc


def parse_rows(out: str) -> dict:
    rows = {}
    for line in out.splitlines():
        if line.startswith("ROW "):
            rid, _, val = _split_row(line[4:])
            rows[rid] = val
    return rows


def _split_row(s: str):
    # the row id is a Python repr (starts with a quote) followed by `|...` parts; the value follows the first space
    # after the id, and ids hold no space outside their repr: find the end of the leading repr first
    q = s[0]
    i = 1
    while True:
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == q:
            break
        i += 1
    j = s.index(" ", i)
    return s[:j], None, s[j + 1:]


TIMEOUT = 600


def run_lane(kind: str, binary: str, repo: str, src: str, tmp: Path, name: str) -> tuple[int, str, str]:
    f = tmp / f"{name}.py"
    f.write_text(src, encoding="utf-8")
    env = dict(os.environ, PYTHS_NO_CACHE="1", PYTHONIOENCODING="utf-8")
    if kind == "cpython":
        return run_capped([binary, "-W", "ignore", str(f)], cwd=str(tmp), env=env, timeout=TIMEOUT, out_limit=64 << 20, oracle=True)
    if kind == "run":
        return run_capped([binary, "run", str(f)], cwd=str(tmp), env=env, timeout=TIMEOUT, out_limit=64 << 20)
    ps = tmp / f"{name}.ps"
    ps.write_text(src, encoding="utf-8")
    rc, out, err = run_capped([binary, "compile", str(ps)], cwd=str(tmp), env=env, timeout=TIMEOUT)
    if rc != 0:
        return rc, out, err
    mjs = tmp / f"{name}.run.mjs"
    rc, out, err = run_capped(["node", str(HERE / "rewire.mjs"), str(tmp / f"{name}.js"), str(mjs), repo],
                              cwd=str(tmp), env=env, timeout=TIMEOUT)
    if rc != 0:
        return rc, out, err
    return run_capped(["node", str(mjs)], cwd=str(tmp), env=env, timeout=TIMEOUT, out_limit=64 << 20)


def _astral(s: str) -> bool:
    return any(ord(c) > 0xFFFF for c in s) or "\\U" in s


def _repr_end(s: str) -> int:
    q, i = s[0], 1
    while s[i] != q:
        i += 2 if s[i] == "\\" else 1
    return i + 1


REFUSAL = re.compile(r"LINC:|not supported by PythScribe|PythscribeRefused")
CLASSY = re.compile(r"\\[wWbBdD]")


def classify(pat: str, cpy: str | None, asc: str | None, got: str | None, compile_err: str | None) -> str:
    if got is None:
        return "REFUSED" if compile_err is not None and REFUSAL.search(compile_err) else "WRONG"
    if got == cpy:
        return "EQUAL"
    if got.startswith("('<raise>'") and REFUSAL.search(got):
        return "REFUSED"
    if CLASSY.search(pat) and got == asc:
        return "ASCII-CLASS"
    return "WRONG"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", required=True)
    ap.add_argument("--repo", default=str(HERE.parent.parent))
    ap.add_argument("--base")
    ap.add_argument("--base-repo")
    ap.add_argument("--python", default=os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14"))
    ap.add_argument("--json")
    ap.add_argument("--only")
    ap.add_argument("--lanes", default="run,compile")
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    global TIMEOUT
    TIMEOUT = a.timeout
    arms = [("head", os.path.abspath(a.pyths), os.path.abspath(a.repo))]
    if a.base:
        arms.append(("base", os.path.abspath(a.base), os.path.abspath(a.base_repo)))
    lanes = a.lanes.split(",")
    records = {}
    counts: dict = {}
    with tempfile.TemporaryDirectory(prefix="re734-") as td:
        tmp = Path(td)
        for pid, src, ids, asc in programs():
            if a.only and a.only not in src:
                continue
            _, cout, cerr = run_lane("cpython", a.python, "", src, tmp, pid + "_c")
            _, aout, _ = run_lane("cpython", a.python, "", asc, tmp, pid + "_a")
            cpy, ascr = parse_rows(cout), parse_rows(aout)
            if len(cpy) != len(ids):
                print(f"[re-astral] {pid}: CPython printed {len(cpy)} of {len(ids)} rows: {cerr[-300:]}", file=sys.stderr)
            pat = eval(src.split("\nPat = ", 1)[1].split("\n", 1)[0])
            for arm, binary, repo in arms:
                for lane in lanes:
                    rc, out, err = run_lane(lane, binary, repo, src, tmp, f"{pid}_{arm}_{lane}")
                    got = parse_rows(out)
                    cerr_text = None if got else (err + out)
                    for rid in ids:
                        g = got.get(rid)
                        cls = classify(pat, cpy.get(rid), ascr.get(rid), g, cerr_text)
                        records.setdefault(rid, {"cpython": cpy.get(rid)})[f"{arm}_{lane}"] = [cls, g]
    texts = [repr(t) for t in TEXTS] + list(LONE)
    for rid, rec in records.items():
        pend = _repr_end(rid)
        pat_s, ti = eval(rid[:pend]), int(rid[pend + 1:].split("|")[1][1:])
        ti += 2 if rid[pend + 1:].startswith("64|") else 0  # (the X programs run TEXTS[2:5])
        tval = eval(texts[ti]) if ti < len(texts) else ""
        inside = _astral(pat_s) or _astral(tval)
        for lane in lanes:
            h = rec.get(f"head_{lane}")
            if h is None:
                continue
            b = rec.get(f"base_{lane}")
            if h[0] == "WRONG" and not inside and b is not None and b[1] == h[1]:
                # (no code point outside the BMP in the pattern or the text: not #734's domain; head == base)
                h[0] = "OUTSIDE-UNCHANGED"
            counts[h[0]] = counts.get(h[0], 0) + 1
            b = rec.get(f"base_{lane}")
            if b is not None:
                counts["base " + b[0]] = counts.get("base " + b[0], 0) + 1
                if b[0] == "EQUAL" and h[1] != b[1]:
                    counts["base-right changed"] = counts.get("base-right changed", 0) + 1
                if b[0] == "REFUSED" and h[0] not in ("EQUAL", "REFUSED"):
                    counts["refused on base, now not CPython"] = counts.get("refused on base, now not CPython", 0) + 1
                if b[0] != "REFUSED" and h[0] == "REFUSED":
                    counts["new refusals"] = counts.get("new refusals", 0) + 1
    total = sum(counts.get(k, 0) for k in ("EQUAL", "REFUSED", "ASCII-CLASS", "OUTSIDE-UNCHANGED", "WRONG"))
    print(f"[re-astral] rows {len(records)} x lanes {len(lanes)} = {total}: "
          + ", ".join(f"{k} {counts[k]}" for k in sorted(counts)))
    wrong = [(rid, lane) for rid, rec in records.items() for lane in lanes
             if rec.get(f"head_{lane}", ["?"])[0] == "WRONG"]
    for rid, lane in wrong[:25]:
        rec = records[rid]
        print(f"  WRONG {lane} {rid}\n    cpython {rec['cpython']}\n    head    {rec[f'head_{lane}'][1]}")
    if a.json:
        Path(a.json).write_text(json.dumps({"counts": counts, "records": records}, ensure_ascii=False), encoding="utf-8")
    return 1 if wrong or counts.get("base-right changed", 0) or counts.get("refused on base, now not CPython", 0) else 0


if __name__ == "__main__":
    sys.exit(main())
