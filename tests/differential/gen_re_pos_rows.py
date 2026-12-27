#!/usr/bin/env python3
"""Generated differential rows for `re.Pattern.search / match / fullmatch / findall / finditer(string, pos, endpos)`.

Axes (every cell is one row, run through the shipped `pyths run` path and through CPython 3.14.7):
  method   x  pos  x  endpos  x  pattern  x  text,  plus the keyword spellings `pos=` / `endpos=`.
`pos` / `endpos` each take: omitted, 0, 1, the middle, len, len + 1, a negative number, a very large number
(inside and outside a C ssize_t), True, None, a float and a str.

Each row prints the call's observables: the result or None, start / end / span / every group (by index and by
name), pos / endpos of each match, the findall list, each finditer match, or the exception type and message.

    python tests/differential/gen_re_pos_rows.py --pyths target/release/pyths [--base <pyths>] [--json out.json]

Classification per row: EQUAL (head == CPython), KEYED (head raised a `LINC:` refusal), IGNORED (head differs and
equals head's answer with the argument left out), WRONG (any other difference). The run fails unless WRONG and
IGNORED are 0. ENGINE: a row passing neither pos nor endpos (the unchanged path) that differs from CPython.
With --base, the rows the base got right that head changed are counted; one
changed to another value fails the run.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "conformance"))
from spawn import run_capped  # noqa: E402

METHODS = ["search", "match", "fullmatch", "findall", "finditer"]
# (source, flags expression)
PATTERNS = [
    ("a", "0"), ("b", "0"), ("", "0"), (r"\b", "0"), ("(?=b)", "0"), ("(?<!a)", "0"), ("^a", "0"), ("a$", "0"), (r"\Aa", "0"), (r"b\Z", "0"),
    (r"\bb", "0"), (r"a\b", "0"), (r"(?<=a)b", "0"), (r"a(?=b)", "0"),
    ("^b", "re.MULTILINE"), ("a$", "re.MULTILINE"), ("x*", "0"), ("a*", "0"),
    (r"(a)(?P<n>b)?", "0"), (r"\s*(\d+|[-+*/()])", "0"),
]
TEXTS = ["ab", "aab ab", "a\nb\na", "\nab\n", "éaßb a", "\U0001F600ab", "a\U0001F600b", "ab\U0001F600",
         "", "12 + (3*4)"]
OMIT = "<omit>"


def index_values(n: int) -> list[str]:
    return [OMIT, "0", "1", str(n // 2), str(n), str(n + 1), "-1", "-100", "10**9", "2**63 - 1", "2**63",
            "True", "None", "1.0", "'1'"]


PRELUDE = r'''
import re
def _m(m):
    if m is None:
        return None
    gs = tuple(m.group(i) for i in range(NG + 1))
    sp = tuple(m.span(i) for i in range(NG + 1))
    return (m.start(), m.end(), m.span(), gs, sp, m.groupdict(), m.pos, m.endpos)
def _row(rid, f):
    try:
        r = f()
        if hasattr(r, '__next__'):
            r = [_m(x) for x in r]
        elif r is not None and not isinstance(r, list):
            r = _m(r)
        out = repr(r)
    except BaseException as e:
        out = repr(('<raise>', type(e).__name__, str(e)))
    print('ROW', rid, out)
'''


def call_text(method: str, text: str, pos: str, endpos: str, kw: str = "") -> str:
    args = [repr(text)]
    if kw:
        args.append(kw)
    elif pos != OMIT or endpos != OMIT:
        args.append(pos if pos != OMIT else "0")
        if endpos != OMIT:
            args.append(endpos)
    return f"P.{method}({', '.join(args)})"


def rows_for(method: str, pat: str, flags: str):
    """Yield (row id, call expression, call expression with the index arguments left out, which arg)."""
    for ti, text in enumerate(TEXTS):
        vals = index_values(len(text))
        for pi, pos in enumerate(vals):
            for ei, endpos in enumerate(vals):
                # (an `endpos` with `pos` omitted is spelled positionally with pos 0)
                rid = f"{method}|{pat}|{flags}|t{ti}|p{pi}|e{ei}"
                yield rid, call_text(method, text, pos, endpos), call_text(method, text, OMIT, OMIT)
        for kw in ["pos=1", "endpos=1", f"pos={len(text) // 2}, endpos={len(text)}"]:
            rid = f"{method}|{pat}|{flags}|t{ti}|kw:{kw.replace(' ', '')}"
            yield rid, call_text(method, text, OMIT, OMIT, kw), call_text(method, text, OMIT, OMIT)


def program(method: str, pat: str, flags: str) -> tuple[str, dict]:
    import re
    # (the group count is read from CPython's compile: `Pattern.groups` is off the runtime's inclusion table)
    lines = [PRELUDE, f"P = re.compile({pat!r}, {flags})", f"NG = {re.compile(pat).groups}"]
    plain = {}
    for rid, expr, bare in rows_for(method, pat, flags):
        lines.append(f"_row({rid!r}, lambda: {expr})")
        plain[rid] = bare
    # the same call with the index arguments left out (one row per text)
    bare_ids = {b: f"BARE{j}" for j, b in enumerate(sorted(set(plain.values())))}
    for bare, bid in bare_ids.items():
        lines.append(f"_row({bid!r}, lambda: {bare})")
    return "\n".join(lines) + "\n", {rid: bare_ids[b] for rid, b in plain.items()}


def run(cmd: list[str], src: str, tmp: Path, name: str) -> dict:
    f = tmp / f"{name}.py"
    f.write_text(src, encoding="utf-8")
    rc, out, err = run_capped(cmd + [str(f)], cwd=str(tmp), timeout=600, out_limit=64 << 20,
                              oracle=cmd[0].endswith("python3.14"))
    if rc != 0:
        print(f"[re-pos] {name} {cmd[0]}: rc {rc}: {err[-400:]}", file=sys.stderr)
    res = {}
    for line in (out if isinstance(out, str) else out.decode("utf-8", "replace")).splitlines():
        if line.startswith("ROW "):
            rid, _, val = line[4:].partition(" ")
            res[rid] = val
    return res


def classify(cp, hd, bare_cp, bare_hd) -> str:
    if hd is None:
        return "MISSING"
    if hd == cp:
        return "EQUAL"
    if hd.startswith("('<raise>', 'PythscribeRefused', 'LINC:"):
        return "KEYED"
    if hd.startswith("('<raise>', 'NotImplementedError', 'keyword arguments to re.Pattern."):
        return "KEYED"  # the keyword spellings: refused loudly as on the base (#678 C)
    if hd == bare_hd and cp != bare_cp:
        return "IGNORED"  # head answers as if the argument were absent, CPython does not
    return "WRONG"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", required=True)
    ap.add_argument("--base")
    ap.add_argument("--oracle", default=os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14"))
    ap.add_argument("--json")
    ap.add_argument("--methods", default=",".join(METHODS))
    a = ap.parse_args()
    runners = {"cp": [a.oracle], "hd": [str(Path(a.pyths).resolve()), "run"]}
    if a.base:
        runners["base"] = [str(Path(a.base).resolve()), "run"]
    counts: dict[str, int] = {}
    changed = {"keyed": 0, "value": 0}
    report = []
    runs = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for method in a.methods.split(","):
            for k, (pat, flags) in enumerate(PATTERNS):
                src, plain = program(method, pat, flags)
                runs.append((method, k, plain, {n: run(c, src, tmp, f"{method}_{k}") for n, c in runners.items()}))
                print(f"[re-pos] {method} {pat!r}: {len(plain)} rows", file=sys.stderr, flush=True)
    for method, k, plain, got in runs:
        for rid, bare in plain.items():
            cp, hd = got["cp"].get(rid), got["hd"].get(rid)
            cls = classify(cp, hd, got["cp"].get(bare), got["hd"].get(bare))
            if cls == "WRONG" and rid.endswith("|p0|e0"):
                cls = "ENGINE"  # no pos / endpos: the unchanged path (judged against the base, not here)
            counts[cls] = counts.get(cls, 0) + 1
            b = got.get("base", {}).get(rid)
            if a.base and b == cp and hd != cp:
                changed["keyed" if cls == "KEYED" else "value"] += 1
            report.append({"id": rid, "class": cls, "cpython": cp, "head": hd, "base": b})
    total = sum(counts.values())
    line = f"[re-pos] rows {total}: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
    if a.base:
        base_eq = sum(1 for r in report if r["base"] == r["cpython"])
        line += (f" | base equal to CPython {base_eq} | rows right on the base that changed: to a keyed refusal "
                 f"{changed['keyed']}, to another value {changed['value']}")
    print(line)
    shown: dict[str, int] = {}
    for r in report:
        tag = r["class"] if r["class"] != "KEYED" else "KEYED-WAS-RIGHT"
        if r["class"] in ("WRONG", "IGNORED", "MISSING", "ENGINE") or (a.base and r["base"] == r["cpython"] != r["head"]):
            shown[tag] = shown.get(tag, 0) + 1
            if shown[tag] <= 25:
                print(f"  {tag} {r['id']}: cpython={r['cpython']} head={r['head']}")
    if a.json:
        Path(a.json).write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    bad = counts.get("WRONG", 0) + counts.get("IGNORED", 0) + counts.get("MISSING", 0) + changed["value"]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
