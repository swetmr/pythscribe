#!/usr/bin/env python3
"""Generated differential rows for #734, third part: on a text holding a character outside the BMP, a construct whose
host-engine rule differs from CPython's matcher (`Modules/_sre/sre_lib.h`, `Lib/re/_parser.py`) gives CPython's
answer, a keyed refusal, or base's answer; never a wrong value where base was right.

Axes:
  construct (the table `CONSTRUCTS`: a reference to an unset group, numbered and named; a group inside a repeat that a
  later iteration did not use; a repeat whose item can match the empty string; an empty alternative; a lazy repeat
  that can match nothing; a group that took no part, as `findall`, `split` and a `sub` template see it; `^` and `$`
  under re.M next to a host line terminator)
  x text (a character outside the BMP at the start, in the middle, at the end, alone, two in a row; with the letters
  the patterns name) x every call of rounds 1 and 2 (`gen_re_astral_rows.calls`) x flags (0, re.I, re.M, re.S).
Part `bmp747`: the reference-to-an-unset-group patterns on texts inside the BMP (#747), reported, not required.

    python3.14 tests/differential/gen_re_astral_r3_rows.py --pyths target/release/pyths [--repo .]
        [--base <pyths> --base-repo <tree>] [--json out.json] [--part r3,bmp747] [--lanes run,compile] [--jobs 4]

Counters as `gen_re_astral_r2_rows.py`, plus, with --base: `wrong where base was right` (a head row not equal to
CPython whose base row is), `refused with a key`.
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
import gen_re_astral_r2_rows as g2  # noqa: E402

E, F = "\U0001F600", "\U0001F680"

# construct key -> patterns (CPython's rule, `Modules/_sre/sre_lib.h` unless named)
CONSTRUCTS = {
    # SRE_OP_GROUPREF / GROUPREF_IGNORE (and `(?P=n)`): a group that took no part does not match
    "ref_unset": [r"(x)?.\1", r"(?P<q>x)?.(?P=q)", r"(x)?\1", r"(?:(a)|b)\1", r"(x)?b\1", r"(x)?.\1$",
                  r"(?:(x)|y)+?.\1", r"(x)?(?=\1)", r"(?:(x)|.)\1", r"(['\"])?(\w+)\1", r"(x)?y\1",
                  r"(a)|b\1", r"(x)?(.)\1\2", r"(?P<q>x)?(?P<r>.)(?P=q)(?P=r)?"],
    # SRE_OP_MAX_UNTIL / MIN_UNTIL keep a group's last value across iterations (the host clears it per iteration)
    "rep_group": [r"(?:(a)|b)+", r"(?:(a)|.)+", r"(?:(a)|b)+\1", r"(?:(a)|.)*?\1", r"((a)|b)+",
                  r"(?:(a)|b){2}", r"(?:(x)|.)+$", r"(?:(a)|b|.)+?\1"],
    # MAX_UNTIL: an iteration that matched empty ends the repeat, its groups kept (the host fails that iteration)
    "rep_empty": [r"(a?)*", r"(?:|a)*", r"(a|)*", r"(a*)+", r"(a*)*b", r"(|a)+", r"(?:a|())*", r"(?:|.)*",
                  r"(a?)*.", r"(?:|x)+?.", r"(?:a*)*$", r"(.?)*\1"],
    # BRANCH: alternatives in order, an empty one first or last
    "alt_empty": [r"(|a)", r"(?:|.)", r"(a|)", r"|a", r"a||b", r"(?:|x).", r"(x|)."],
    # MIN_REPEAT_ONE / MIN_UNTIL: a lazy repeat that can match nothing
    "lazy_empty": [r".??", r".*?", r"(?:" + E + ")*?", r"(a)??", r"(.)??\1", r".{0,2}?", r"x*?.", r".+?"],
    # Lib/re/__init__.py findall / split / _compile_template: a group that took no part ('', None, '')
    "unset_out": [r"(a)|b", r"(a)|(b)", r"(x)?(.)", r"(?P<n>x)?(.)", r"(x)|."],
    # SRE_AT_BEGINNING_LINE / SRE_AT_END_LINE: a line ends only at "\n" (the host: also "\r", U+2028, U+2029)
    "ml_anchor": [r"^.", r".$", r"^$", r"[^x]\r^b", r"a$\r?", r"^", r"$"],
}
FLAGS = ["0", "re.I", "re.M", "re.S"]
TEXTS = [E, E + E, "x" + E + "x", E + "ab", "ab" + E, "a" + E + "b", "x" + E, E + "x", "a" + E + E + "b",
         "y" + E + "xyx", "ab" + E + "ab", E + "\r" + "b", "a" + E + "\r\nb" + F, "a" + E + "\u2028b"]
BMP_TEXTS = ["", "a", "x", "ab", "xax", "y xyx", "say 'hi' and bye", "\u00e9b", "\u4e2dx\u4e2d", "xyx\n"]


def programs(part: str):
    k = 0
    pats = [(c, p) for c, ps in CONSTRUCTS.items() for p in ps] if part == "r3" else \
        [("ref_unset", p) for p in CONSTRUCTS["ref_unset"]]
    texts = TEXTS if part == "r3" else BMP_TEXTS
    flags = FLAGS if part == "r3" else ["0", "re.I"]
    for c, pat in pats:
        for fl in flags:
            ng = re.compile(pat).groups
            body, ids = [], []
            for ti, t in enumerate(texts):
                for suf, expr in g1.calls(repr(t), len(t)):
                    rid = f"{pat!r}|{c}|{fl}|t{ti}|{suf}"
                    ids.append(rid)
                    body.append(f"_row({rid!r}, {ng}, lambda: {expr})")
            head = [g1.PRELUDE, f"Pat = {pat!r}", f"Fl = {fl}"]
            prog = "\n".join(head + ["P = re.compile(Pat, Fl)"] + body) + "\n"
            yield f"{part}_{k:03d}", prog, ids, prog, pat
            k += 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths")
    ap.add_argument("--from-json", help="count the records of an earlier --json run instead of running")
    ap.add_argument("--repo", default=str(HERE.parent.parent))
    ap.add_argument("--base")
    ap.add_argument("--base-repo")
    ap.add_argument("--python", default=os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14"))
    ap.add_argument("--json")
    ap.add_argument("--part", default="r3,bmp747")
    ap.add_argument("--lanes", default="run,compile")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", help="run only the programs whose pattern contains this")
    a = ap.parse_args()
    g1.TIMEOUT = a.timeout
    arms = [("head", os.path.abspath(a.pyths or "."), os.path.abspath(a.repo))]
    if a.base:
        arms.append(("base", os.path.abspath(a.base), os.path.abspath(a.base_repo)))
    lanes = a.lanes.split(",")
    progs = [p for part in a.part.split(",") for p in programs(part)]
    progs = [p for p in progs if not a.only or a.only in p[4]]
    records: dict = {}
    if a.from_json:
        records = {tuple(k.split("|", 1)): v for k, v in json.loads(Path(a.from_json).read_text("utf-8"))["records"].items()}
        progs = []
    with tempfile.TemporaryDirectory(prefix="re734r3-") as td:
        tmp = Path(td)
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            for pid, recs in ex.map(g2.run_program, [(p[0], p[1], p[2], p[3], "", arms, lanes, a.python, tmp)
                                                     for p in progs]):
                records.update({(pid.rsplit("_", 1)[0], rid): v for rid, v in recs.items()})
    counts: dict = {}

    def inc(k):
        counts[k] = counts.get(k, 0) + 1
    shown: list = []
    for (part, rid), rec in records.items():
        con = rid.split("|")[-4] if part == "r3" else "bmp747"
        for lane in lanes:
            h = rec.get(f"head_{lane}")
            if h is None:
                continue
            for key in (part, f"{part} {con}"):
                inc(f"{key} rows")
                inc(f"{key} {h[0]}")
            b = rec.get(f"base_{lane}")
            if g2._cut(h[1]) and not g2._cut(rec["cpython"]):
                inc(f"{part} cut as base" if b is not None and b[1] == h[1] else f"{part} new cut")
            if b is None:
                continue
            inc(f"{part} base {b[0]}")
            if b[0] == "EQUAL" and h[1] != b[1]:
                inc(f"{part} base-right changed")
                if h[0] != "EQUAL":
                    inc(f"{part} wrong where base was right")
                    inc(f"{part} {con} wrong where base was right")
                    shown.append((lane, rid, rec, h, b))
            if b[0] != "REFUSED" and h[0] == "REFUSED":
                inc(f"{part} new refusals")
            if b[0] == "REFUSED" and h[0] not in ("EQUAL", "REFUSED"):
                inc(f"{part} refused on base, now not CPython")
            if h[0] == "WRONG" and h[1] == b[1]:
                inc(f"{part} WRONG as base")
            if b[0] != "EQUAL" and h[0] == "EQUAL":
                inc(f"{part} fixed")
    for part in ("r3", "bmp747"):
        if f"{part} rows" not in counts:
            continue
        for k in ("base-right changed", "wrong where base was right", "new refusals", "new cut",
                  "refused on base, now not CPython"):
            counts.setdefault(f"{part} {k}", 0)
        print(f"[re-astral-r3] {part}: rows {counts[part + ' rows']}: " + ", ".join(
            f"{k[len(part) + 1:]} {counts[k]}" for k in sorted(counts)
            if k.startswith(part + " ") and k != part + " rows" and len(k[len(part) + 1:].split()) <= 1
            or k.startswith(part + " base ") or k[len(part) + 1:] in (
                "base-right changed", "wrong where base was right", "new refusals", "WRONG as base", "fixed", "cut as base", "new cut",
                "refused on base, now not CPython")))
        cons = sorted({k.split()[1] for k in counts if k.startswith(part + " ") and k.endswith(" rows")
                       and len(k.split()) == 3})
        for con in cons:
            print(f"[re-astral-r3]   {con}: rows {counts.get(f'{part} {con} rows', 0)}, EQUAL "
                  f"{counts.get(f'{part} {con} EQUAL', 0)}, REFUSED {counts.get(f'{part} {con} REFUSED', 0)}, "
                  f"WRONG {counts.get(f'{part} {con} WRONG', 0)}, ASCII-CLASS {counts.get(f'{part} {con} ASCII-CLASS', 0)}, "
                  f"wrong where base was right {counts.get(f'{part} {con} wrong where base was right', 0)}")
    for lane, rid, rec, h, b in shown[:40]:
        print(f"  WRONG-BASE-RIGHT {lane} {rid}\n    cpython {rec['cpython']}\n    head    {h[1]}\n    base    {b[1]}")
    if a.json:
        Path(a.json).write_text(json.dumps({"counts": counts, "records": {f"{p}|{r}": v for (p, r), v in records.items()}},
                                           ensure_ascii=False), encoding="utf-8")
    bad = counts.get("r3 wrong where base was right", 0) + counts.get("r3 new cut", 0) \
        + counts.get("r3 refused on base, now not CPython", 0) + counts.get("bmp747 base-right changed", 0)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
