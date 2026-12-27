#!/usr/bin/env python3
"""Generated differential rows for #734, second part: no match starts or ends inside a character, and a
case-insensitive comparison keeps CPython's or the base's answer.

F1 axes: a zero-width construct (`$`, `\\Z`, `^` and `$` under re.M, `\\A`, `\\b`, `\\B`, look-ahead and look-behind,
positive and negative, an empty alternative, an optional group, `x*`) alone, first in the pattern, last in the pattern
and inside a group, plus the forms that trim or end a line
  x flags (0, re.M)
  x text (a character outside the BMP before, at and after the place the construct first holds; one and several; at
  the start and the end; next to `\\n`)
  x every module function and `Pattern` method, with and without pos / endpos (the calls of `gen_re_astral_rows.py`)
  x observable (the value; every span, group and piece; pos, endpos; the exception).
F2 axes: every ordered pair of BMP characters that CPython or either host engine may treat as equal under re.I (the
closure of lower / upper / casefold / title / swapcase and `re._casefix`)
  x construct (numbered and named back-reference, literal, class, range, negated class)
  x text (the pair alone; the pair after a character outside the BMP)
  x call (fullmatch, search, findall).

    python3.14 tests/differential/gen_re_astral_r2_rows.py --pyths target/release/pyths [--repo .]
        [--base <pyths> --base-repo <tree>] [--json out.json] [--part f1|f2] [--jobs 4]

Counters: as `gen_re_astral_rows.py` (EQUAL, REFUSED, ASCII-CLASS, WRONG; with --base: base-right changed, new
refusals), and `cut`: a head row whose value holds a lone surrogate where CPython's holds none (a piece of a character).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gen_re_astral_rows as g1  # noqa: E402

E, F = "\U0001F600", "\U0001F680"
ZW = ["$", r"\Z", r"\A", "^", r"\b", r"\B", "(?=b)", "(?!b)", "(?<=a)", "(?<!a)", "(?=" + E + ")", "(?!" + E + ")",
      "(?<=" + E + ")", "(?<!" + E + ")", "(?![a-z])", "(?<![a-z])", "(?:|x)", "(?:x|)", "(x)?", "x*"]
TRIM = [r",?\s*$", r"[.!?]*\Z", r"\n?\Z", r"(?:\.\d+)?$", r"\s*\Z", "x*$", r"\s+$", "$|b"]
F1_PATTERNS = [p for z in ZW for p in (z, z + ".", "." + z, "(" + z + ")")] + TRIM
F1_FLAGS = ["0", "re.M"]
F1_TEXTS = [E, E + E, "a" + E, E + "a", "a" + E + "b", "ab" + E, E + "ab", "a" + E + E + "b", E + "\n", "\n" + E,
            "a" + E + "\n" + E + "b", "a\n" + E, E + "\nb" + F, "b" + E + "a", "great " + E, "v" + E + "1.25",
            "a " + E + " b  ", "ab\n", "", "\u00e9" + E + "x"]


def f2_pairs() -> list[str]:
    from re import _casefix
    parent: dict = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            x = parent[x]
        return x
    for cp in range(0x10000):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        c = chr(cp)
        for f in (c.lower(), c.upper(), c.casefold(), c.title(), c.swapcase()):
            if len(f) == 1 and f != c:
                parent[find(f)] = find(c)
    for k, v in _casefix._EXTRA_CASES.items():
        for w in v:
            parent[find(chr(w))] = find(chr(k))
    cls: dict = {}
    for x in list(parent):
        cls.setdefault(find(x), []).append(x)
    return sorted(a + b for v in cls.values() for a in v for b in v if a != b)


def _esc(c: str) -> str:
    return re.escape(c)


F2_CONSTRUCTS = {
    "bref": lambda a: r"(.)\1",
    "nbref": lambda a: r"(?P<a>.)(?P=a)",
    "lit": lambda a: _esc(a),
    "cls": lambda a: "[" + _esc(a) + "]",
    "rng": lambda a: "[" + _esc(a) + "-" + _esc(chr(ord(a) + 1)) + "]",
    "neg": lambda a: "[^" + _esc(a) + "]",
}


def f1_programs():
    k = 0
    for pat in F1_PATTERNS:
        for fl in F1_FLAGS:
            ng = re.compile(pat).groups
            body, ids = [], []
            for ti, t in enumerate(F1_TEXTS):
                for suf, expr in g1.calls(repr(t), len(t)):
                    rid = f"{pat!r}|{fl}|t{ti}|{suf}"
                    ids.append(rid)
                    body.append(f"_row({rid!r}, {ng}, lambda: {expr})")
            head = [g1.PRELUDE, f"Pat = {pat!r}", f"Fl = {fl}"]
            prog = "\n".join(head + ["P = re.compile(Pat, Fl)"] + body) + "\n"
            asc = "\n".join(head + ["Fl = Fl | re.ASCII", "P = re.compile(Pat, Fl)"] + body) + "\n"
            yield f"f1_{k:03d}", prog, ids, asc, pat
            k += 1


def f2_programs():
    pairs = f2_pairs()
    for name, mk in F2_CONSTRUCTS.items():
        body, ids = [], []
        for p in pairs:
            a, b = p[0], p[1]
            pat = mk(a)
            txt = p if name in ("bref", "nbref") else b
            ng = re.compile(pat).groups
            for suf, expr in (("fullmatch", f"re.fullmatch({pat!r}, {txt!r}, re.I)"),
                              ("search_E", f"re.search({pat!r}, {(E + txt)!r}, re.I)"),
                              ("findall_E", f"re.findall({pat!r}, {(txt + E + txt)!r}, re.I)")):
                rid = f"{pat!r}|F2|{p!r}|{suf}"
                ids.append(rid)
                body.append(f"_row({rid!r}, {ng}, lambda: {expr})")
        prog = "\n".join([g1.PRELUDE] + body) + "\n"
        yield f"f2_{name}", prog, ids, prog, ""


def _cut(v: str | None) -> bool:
    return v is not None and re.search(r"\\ud[89a-f][0-9a-f]{2}", v) is not None


def run_program(args):
    pid, src, ids, asc, pat, arms, lanes, py, tmp = args
    _, cout, cerr = g1.run_lane("cpython", py, "", src, tmp, pid + "_c")
    cpy = g1.parse_rows(cout)
    ascr = cpy if asc == src else g1.parse_rows(g1.run_lane("cpython", py, "", asc, tmp, pid + "_a")[1])
    if len(cpy) != len(ids):
        print(f"[re-astral-r2] {pid}: CPython printed {len(cpy)} of {len(ids)} rows: {cerr[-300:]}", file=sys.stderr)
    recs = {}
    for arm, binary, repo in arms:
        for lane in lanes:
            rc, out, err = g1.run_lane(lane, binary, repo, src, tmp, f"{pid}_{arm}_{lane}")
            got = g1.parse_rows(out)
            cerr_text = None if got else (err + out)
            for rid in ids:
                gv = got.get(rid)
                cls = g1.classify(pat or "", cpy.get(rid), ascr.get(rid), gv, cerr_text)
                recs.setdefault(rid, {"cpython": cpy.get(rid)})[f"{arm}_{lane}"] = [cls, gv]
    return pid, recs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", required=True)
    ap.add_argument("--repo", default=str(HERE.parent.parent))
    ap.add_argument("--base")
    ap.add_argument("--base-repo")
    ap.add_argument("--python", default=os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14"))
    ap.add_argument("--json")
    ap.add_argument("--part", default="f1,f2")
    ap.add_argument("--lanes", default="run,compile")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", help="run only the programs whose id contains this")
    a = ap.parse_args()
    g1.TIMEOUT = a.timeout
    arms = [("head", os.path.abspath(a.pyths), os.path.abspath(a.repo))]
    if a.base:
        arms.append(("base", os.path.abspath(a.base), os.path.abspath(a.base_repo)))
    lanes = a.lanes.split(",")
    parts = a.part.split(",")
    progs = (list(f1_programs()) if "f1" in parts else []) + (list(f2_programs()) if "f2" in parts else [])
    progs = [p for p in progs if not a.only or a.only in p[0]]
    records: dict = {}
    with tempfile.TemporaryDirectory(prefix="re734r2-") as td:
        tmp = Path(td)
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            for pid, recs in ex.map(run_program, [(p[0], p[1], p[2], p[3], p[4], arms, lanes, a.python, tmp)
                                                  for p in progs]):
                records.update(recs)
    counts: dict = {}

    def inc(k):
        counts[k] = counts.get(k, 0) + 1
    for rid, rec in records.items():
        part = "F2" if "|F2|" in rid else "F1"
        for lane in lanes:
            h = rec.get(f"head_{lane}")
            if h is None:
                continue
            inc(h[0])
            inc(f"{part} {h[0]}")
            if _cut(h[1]) and not _cut(rec["cpython"]):
                inc("cut")
            b = rec.get(f"base_{lane}")
            if b is not None:
                inc("base " + b[0])
                if b[0] == "EQUAL" and h[1] != b[1]:
                    inc("base-right changed")
                if b[0] == "REFUSED" and h[0] not in ("EQUAL", "REFUSED"):
                    inc("refused on base, now not CPython")
                if b[0] != "REFUSED" and h[0] == "REFUSED":
                    inc("new refusals")
                if h[0] == "WRONG" and h[1] == b[1]:
                    inc(f"{part} WRONG as base")
    total = sum(counts.get(k, 0) for k in ("EQUAL", "REFUSED", "ASCII-CLASS", "WRONG"))
    print(f"[re-astral-r2] rows {len(records)} x lanes {len(lanes)} = {total}: "
          + ", ".join(f"{k} {counts[k]}" for k in sorted(counts)))
    for part in ("F1", "F2"):
        n = sum(counts.get(f"{part} {k}", 0) for k in ("EQUAL", "REFUSED", "ASCII-CLASS", "WRONG"))
        print(f"[re-astral-r2] {part}: rows {n}, equal to CPython {counts.get(part + ' EQUAL', 0)}, "
              f"WRONG {counts.get(part + ' WRONG', 0)} (as base {counts.get(part + ' WRONG as base', 0)})")
    print("[re-astral-r2] " + ", ".join(f"{k} {counts.get(k, 0)}" for k in (
        "cut", "base-right changed", "new refusals", "refused on base, now not CPython")))
    shown = 0
    for rid, rec in records.items():
        for lane in lanes:
            h, b = rec.get(f"head_{lane}"), rec.get(f"base_{lane}")
            if h and h[0] == "WRONG" and (b is None or b[1] != h[1]) and shown < 30:
                shown += 1
                print(f"  WRONG {lane} {rid}\n    cpython {rec['cpython']}\n    head    {h[1]}"
                      + (f"\n    base    {b[1]}" if b else ""))
    if a.json:
        Path(a.json).write_text(json.dumps({"counts": counts, "records": records}, ensure_ascii=False), encoding="utf-8")
    bad = counts.get("base-right changed", 0) + counts.get("refused on base, now not CPython", 0) + counts.get("cut", 0)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
