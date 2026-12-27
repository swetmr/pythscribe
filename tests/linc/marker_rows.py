#!/usr/bin/env python3
"""Generated rows: user attributes named after every runtime marker x the readers of the builtin-subclass kind x the
start kind of `sum`.

    python3.14 tests/linc/marker_rows.py --head <pyths> --main <pyths> [--jobs 4] [--out RECORDS.json]
    python3.14 tests/linc/marker_rows.py --judge RECORDS.json

The attribute NAMES are generated: every `__py<name>__` marker the runtime inventory (tests/linc/marker_inventory.py)
finds in the runtime, plus `__pysubkind__` itself. Each name is set, with each of the VALUES below, as an ordinary
attribute (`setattr`) on an instance of a plain class and of each builtin subclass, and then every PROBE runs: one
Python operation per reader family of the kind (sum with each start kind, positional and keyword; int(); float();
a list index; isinstance; math.floor; a str sink; Fraction; Decimal; itertools; dir(); copy; ...). CPython 3.14.7
is the oracle: an attribute named like a runtime marker is an ordinary attribute there (the type flags decide
`PyUnicode_Check` / `PyLong_Check` / ..., never an attribute). One program per (name, value); a ROW is one probe line
of it: (name, value, probe).

Judge per row: EQUAL (head == CPython), WRONG otherwise; main-correct lost = main == CPython and head != CPython.
Rows of the kind marker `__pysubkind__` are this round's (all must be EQUAL); rows of the other names measure the
markers this round does not move (their head-wrong rows that are main-wrong too are pre-existing, a backlog entry).
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

VALUES = {"str": '"str"', "int": '"int"', "float": '"float"', "bytes": '"bytes"', "tuple": '"tuple"', "true": "True"}

PRELUDE = """import copy, math, itertools
from fractions import Fraction
from decimal import Decimal
class P:
    pass
class I(int):
    pass
class F(float):
    pass
class S(str):
    pass
class B(bytes):
    pass
class BA(bytearray):
    pass
class L(list):
    pass
class T(tuple):
    pass
def mk(kind):
    if kind == 'plain':
        o = P()
    elif kind == 'int':
        o = I(5)
    elif kind == 'float':
        o = F(2.5)
    elif kind == 'str':
        o = S('ab')
    elif kind == 'bytes':
        o = B(b'xy')
    elif kind == 'bytearray':
        o = BA(b'xy')
    elif kind == 'list':
        o = L([1])
    else:
        o = T((1,))
    setattr(o, NAME, VALUE)
    return o
def show(label, f):
    try:
        r = f()
        print(label, 'value', type(r).__name__, repr(r)[:60])
    except Exception as e:
        print(label, 'raised', type(e).__name__, str(e)[:120])
"""
KINDS = ("plain", "int", "float", "str", "bytes", "bytearray", "list", "tuple")
# (probe id, expression over `o`): the reader families of the kind
PROBES = {
    "sum_empty_is": "sum([], o) is o",
    "sum_kw_empty_is": "sum([], start=o) is o",
    "int": "int(o)",
    "float": "float(o)",
    "index": "[1, 2, 3][o]",
    "isinstance": "(isinstance(o, str), isinstance(o, int), isinstance(o, float), isinstance(o, bytes), isinstance(o, tuple))",
    "floor": "math.floor(o)",
    "str_concat": "'x' + o",
    "fraction": "Fraction(o)",
    "decimal": "Decimal(o)",
    "repeat": "list(itertools.islice(itertools.repeat(1, o), 4))",
    "combinations": "list(itertools.combinations([1, 2, 3], o))",
    "in_dir": "NAME in dir(o)",
    "copy": "getattr(copy.copy(o), NAME)",
    "hash_eq": "(o == o, hash(o) == hash(o))",
    "abs": "abs(o)",
    "round": "round(o)",
    "format": "format(o, '') == str(o)",
    "complex": "complex(o)",
}
# the probes whose reader IS the start test of sum: crossed with every start kind (a separate label per kind)
SUM_PROBES = ("sum_empty_is", "sum_kw_empty_is")
# NAMESPACE probes: not readers of a marker, but of the attribute itself (dir(), getattr through copy). The runtime
# reserves every `__py...` attribute name for its own slots (hidden from dir / getattr / __dict__): a separate,
# pre-existing mechanism, measured here and reported, never counted as a kind-reader row
NAMESPACE_PROBES = ("in_dir", "copy")


def marker_names() -> list[str]:
    from marker_inventory import COPIES, inventory  # noqa: E402

    names = set(inventory(COPIES[0])["markers"]) | {"__pysubkind__"}
    return sorted(names) + [CONTROL]


# the CONTROL name: an ordinary attribute (no runtime marker, no reserved prefix). A marker row is caused by the marker
# only when the same probe with the control name is right on that runtime; otherwise the probe itself is wrong there
# (pre-existing, independent of any attribute)
CONTROL = "ordinary_attr"


def program(name: str, value: str) -> str:
    src = PRELUDE.replace("NAME", repr(name)).replace("VALUE", VALUES[value])
    for kind in KINDS:
        for pid, expr in PROBES.items():
            if kind != "plain" and pid not in SUM_PROBES and pid != "isinstance":
                continue
            e = expr.replace("NAME", repr(name))
            src += f"show({f'{pid}.{kind}'!r}, lambda: (lambda o: {e})(mk({kind!r})))\n"
    return src


def cells(names=None):
    for name, value in itertools.product(names or marker_names(), VALUES):
        yield f"{name}.{value}", program(name, value)


def rows(out: str) -> dict:
    """{probe label: the line} of one program's output."""
    r = {}
    for ln in out.splitlines():
        lab, _, rest = ln.partition(" ")
        if "." in lab:
            r[lab] = rest
    return r


def judge_records(records: dict) -> dict:
    """{row id: {cpython, head, main, verdict}} from the per-program records."""
    out = {}
    for pid, rec in records.items():
        c, h, m = rows(rec["cpython"]), rows(rec["head"]), rows(rec["main"])
        for lab, cv in c.items():
            hv, mv = h.get(lab), m.get(lab)
            out[f"{pid}.{lab}"] = {"cpython": cv, "head": hv, "main": mv, "verdict": "EQUAL" if hv == cv else "WRONG",
                                   "main_correct": mv == cv}
    for k, v in out.items():
        name, value, probe = k.split(".", 2)
        base = out.get(f"{CONTROL}.{value}.{probe}")
        # WRONG rows split: MARKER (the probe is right with an ordinary attribute, wrong with this name) or PROBE (wrong
        # with the ordinary attribute too: not this name's doing)
        if v["verdict"] == "WRONG":
            v["verdict"] = "WRONG-PROBE" if base is not None and base["head"] != base["cpython"] else "WRONG-MARKER"
    return out


def summary(records: dict) -> dict:
    rr = judge_records(records)
    ns = {k: v for k, v in rr.items() if k.split(".")[2] in NAMESPACE_PROBES}
    rr = {k: v for k, v in rr.items() if k not in ns}
    kind = {k: v for k, v in rr.items() if k.startswith("__pysubkind__.")}
    other = {k: v for k, v in rr.items() if not k.startswith("__pysubkind__.")}
    lost = sorted(k for k, v in rr.items() if v["main_correct"] and v["verdict"] != "EQUAL")
    return {"programs": len(records), "rows": len(rr), "kind_rows": len(kind),
            "kind_wrong": sum(v["verdict"] == "WRONG-MARKER" for v in kind.values()),
            "kind_wrong_probe": sum(v["verdict"] == "WRONG-PROBE" for v in kind.values()),
            "verdicts": dict(Counter(v["verdict"] for v in rr.values())),
            "other_rows": len(other), "other_wrong": sum(v["verdict"] == "WRONG-MARKER" for v in other.values()),
            "other_wrong_by_name": dict(Counter(k.split(".")[0] for k, v in other.items() if v["verdict"] == "WRONG-MARKER")),
            "other_wrong_main_wrong": sum(v["verdict"] == "WRONG-MARKER" and not v["main_correct"] for v in other.values()),
            "main_correct_lost": len(lost), "lost": lost,
            "namespace_rows": len(ns), "namespace_wrong": sum(v["verdict"] != "EQUAL" for v in ns.values()),
            "namespace_wrong_main_wrong": sum(v["verdict"] != "EQUAL" and not v["main_correct"] for v in ns.values()),
            "namespace_main_correct_lost": sorted(k for k, v in ns.items() if v["main_correct"] and v["verdict"] != "EQUAL"),
            "names": len({k.split(".")[0] for k in rr}),
            "readers": sorted({k.split(".")[2] for k in rr}),
            "wrong_by_name": dict(Counter(k.split(".")[0] for k, v in rr.items() if v["verdict"] != "EQUAL"))}


def _run(cmd, src, td, name):
    """(status, output) of one program, capped at 30 s and a 512 MB node heap (a probe the runtime cannot bound -- an unvalidated count --
    is a HANG, never a stalled sweep)."""
    from view_escape import run_tree  # noqa: E402

    p = Path(td) / f"{name}.py"
    p.write_text(src, encoding="utf-8")
    try:
        # node's heap capped too: an unbounded probe fails as an out-of-memory error, not a machine-wide spike
        r = run_tree(cmd + [str(p)], 30, cwd=td, env=dict(os.environ, NODE_OPTIONS="--max-old-space-size=512"))
    except Exception as e:  # (a timeout)
        return "HANG", str(e)[:200]
    return ("OK" if r.returncode == 0 else "ERR"), (r.stdout if r.returncode == 0 else r.stdout + "\n" + r.stderr)


def run_all(head: str, main: str, jobs: int) -> dict:
    from hash_history_r5 import ORACLE  # noqa: E402

    out = {}
    norm = lambda s, o: o.strip() if s == "OK" else f"[{s}] " + o.strip()[-400:]  # noqa: E731
    with tempfile.TemporaryDirectory(prefix="mr-") as td, ThreadPoolExecutor(jobs) as ex:
        def one(c):
            cid, src = c
            name = "p_" + str(abs(hash(cid)))
            cs, co = _run(ORACLE, src, td, "c" + name)
            hs, ho = _run([head, "run"], src, td, "h" + name)
            ms, mo = _run([main, "run"], src, td, "m" + name)
            return cid, {"cpython_status": cs, "cpython": co.strip(), "head": norm(hs, ho), "main": norm(ms, mo)}
        for cid, rec in ex.map(one, list(cells())):
            out[cid] = rec
    return out


# ---- paired mutants (each must turn generated rows RED: judged on the rows EQUAL on the head) ------------------------
HERE_RT = Path(__file__).resolve().parents[2] / "runtime" / "src"
FAULTS = [
    # sum's start test by the STRING name again (linc10's read): a user attribute forges the kind
    ("sum_start_string_key", HERE_RT / "operators.js",
     [('typeof start === "object" && start[__PY_SUBKIND] === "str"))', 'typeof start === "object" && start.__pysubkind__ === "str"))')],
     "pySum"),
    # (the bytearray-by-name mutant is judged by tests/linc/sum_order.py's rows: its `meth_append_bytes` start)
    # an installer writes the kind under the string name (the readers' symbol then finds nothing)
    ("subrep_writes_string", HERE_RT / "runtime.js",
     [("    Object.defineProperty(P, __PY_SUBKIND, { value: kind, enumerable: false, writable: false, configurable: false });\n"
       "    Object.defineProperty(P, __PY_PLAIN,",
       "    Object.defineProperty(P, \"__pysubkind__\", { value: kind, enumerable: false, writable: false, configurable: false });\n"
       "    Object.defineProperty(P, __PY_PLAIN,")], "__pySubRep"),
    # isinstance(x, str) reads the string name
    ("isinstance_string_key", HERE_RT / "classes.js",
     [('case "str": return typeof obj === "string" || (obj !== null && typeof obj === "object" && obj[__PY_SUBKIND] === "str");',
       'case "str": return typeof obj === "string" || (obj !== null && typeof obj === "object" && obj.__pysubkind__ === "str");')],
     "__pyIsInstanceName"),
]


def controls(base: dict) -> dict:
    from replacement_history import build_with  # noqa: E402

    res = {}
    rows0 = judge_records(base)
    ok = {k for k, v in rows0.items() if v["verdict"] == "EQUAL"}
    for fid, f, pairs, fn in FAULTS:
        binary = build_with(fid, f, pairs)
        out = {}
        with tempfile.TemporaryDirectory(prefix="mrm-") as td, ThreadPoolExecutor(4) as ex:
            def one(c):
                cid, src = c
                hs, ho = _run([binary, "run"], src, td, "h" + str(abs(hash(cid))))
                return cid, dict(base[cid], head=ho.strip() if hs == "OK" else f"[{hs}] " + ho.strip()[-400:])
            for cid, rec in ex.map(one, [c for c in cells() if c[0] in base]):
                out[cid] = rec
        rr = judge_records(out)
        red = sorted(k for k in ok if rr.get(k, {}).get("verdict") != "EQUAL")
        res[fid] = {"function": fn, "rows": len(ok), "red": len(red), "first": red[:3]}
        print(f"[marker-rows-mutant] {fid}: {'RED' if red else 'SURVIVED'} ({len(red)} of {len(ok)} rows)", flush=True)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--head")
    ap.add_argument("--main")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--out")
    ap.add_argument("--judge")
    ap.add_argument("--controls", metavar="RECORDS")
    ap.add_argument("--controls-out")
    a = ap.parse_args(argv)
    if a.controls:
        m = controls(json.loads(Path(a.controls).read_text(encoding="utf-8"))["programs"])
        if a.controls_out:
            Path(a.controls_out).write_text(json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        surv = [k for k, v in m.items() if not v["red"]]
        print(f"[marker-rows] mutants: {len(m) - len(surv)} of {len(m)} RED" + (f"; SURVIVED {surv}" if surv else ""))
        return 1 if surv else 0
    if a.judge:
        records = json.loads(Path(a.judge).read_text(encoding="utf-8"))["programs"]
    else:
        records = run_all(os.path.abspath(a.head), os.path.abspath(a.main), a.jobs)
    expected = {c for c, _ in cells()} if not a.judge else set(records)
    missing = sorted(expected - set(records))
    oracle_err = sorted(c for c, r in records.items() if r.get("cpython_status", "OK") != "OK")
    s = summary(records)
    print(f"[marker-rows] names {s['names']} | programs {s['programs']} (missing {len(missing)}, oracle errors "
          f"{len(oracle_err)}) | rows {s['rows']} {s['verdicts']} | __pysubkind__ rows {s['kind_rows']} wrong {s['kind_wrong']} "
          f"(probe wrong without the marker too {s['kind_wrong_probe']}) | "
          f"other markers rows {s['other_rows']} wrong {s['other_wrong']} (main wrong too {s['other_wrong_main_wrong']}) "
          f"| main-correct lost {s['main_correct_lost']} | namespace rows {s['namespace_rows']} wrong "
          f"{s['namespace_wrong']} (main wrong too {s['namespace_wrong_main_wrong']}, main-correct lost "
          f"{len(s['namespace_main_correct_lost'])})")
    for k in s["lost"][:30]:
        print(f"[marker-rows] LOST {k}")
    if a.out:
        Path(a.out).write_text(json.dumps({"summary": s, "programs": records}, sort_keys=True, indent=0) + "\n",
                               encoding="utf-8")
    return 1 if (s["kind_wrong"] or s["main_correct_lost"] or s["namespace_main_correct_lost"] or missing or oracle_err) else 0


if __name__ == "__main__":
    raise SystemExit(main())
