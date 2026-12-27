#!/usr/bin/env python3
"""LINC: the REPLACEMENT-HISTORY generator of the dict / set core (the mutation-over-time axis of a lookup).

    python3.14 tests/linc/replacement_history.py --head <pyths> [--main <pyths>] [--jobs 4] [--out RECORDS.json]

Every cell is one program: a container (set, frozenset, dict, a dict's keys / items view) holding colliding keys (a
class `K` whose `__hash__` is 1 and whose `__eq__` logs every call), one operation with an equal-but-distinct probe key
(membership, get, setitem, delitem / discard / remove, add, setdefault, pop), and a HISTORY the first comparison runs
from inside `__eq__` before it answers: nothing; the same key deleted and re-inserted (`remove` + `add`, `pop` + setitem);
`popitem()` / `pop()` + re-insert; an equal but DISTINCT key re-inserted; `clear()`; `clear()` + the same key re-inserted;
an unrelated insertion; the key deleted only; a raising comparison. Each history is crossed with three comparison
behaviours (by value, always equal, stateful: unequal on its first call) and four table states (one key; three keys;
three keys after a deletion left a dummy before them; twelve keys, past the linear probes). A frozenset (no mutation check in CPython) runs the histories that
mutate ANOTHER set. The observables: the operation's answer or exception, the exact `__hash__` / `__eq__` call sequence
(which key, in order), and the container's contents afterwards. CPython 3.14.7 is the oracle; each cell runs on CPython,
main and head through `pyths run`.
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hash_history_r5 import _run, _verdict, ORACLE  # noqa: E402

PRELUDE = """log = []
st = {'armed': False, 'calls': 0}
class K:
    def __init__(self, n):
        self.n = n
    def __hash__(self):
        log.append('h%d' % self.n)
        return 1
    def __eq__(self, other):
        log.append('e%d' % self.n)
        st['calls'] += 1
        if st['armed']:
            st['armed'] = False
            history(self)
        return EQ
def show(c):
    if isinstance(c, dict):
        return [(k.n, v) for k, v in c.items()]
    return sorted(x.n for x in c)
"""

EQS = {
    "value": "isinstance(other, K) and other.n == self.n",
    "always": "True",
    "stateful": "st['calls'] > 1 and isinstance(other, K) and other.n == self.n",
}

# history bodies, per container family (C is the container the operation reads; S an unrelated set)
SET_HIST = {
    "none": "pass",
    "same_readd": "C.remove(me)\n    C.add(me)",
    "pop_readd": "x = C.pop()\n    C.add(x)",
    "equal_readd": "C.remove(me)\n    C.add(K(me.n))",
    "clear": "C.clear()",
    "clear_readd": "C.clear()\n    C.add(me)",
    "other_insert": "for i in range(40, 46):\n        C.add(K(i))",
    "delete_only": "C.discard(me)",
    "raise": "raise ValueError('cmp %d' % me.n)",
}
DICT_HIST = {
    "none": "pass",
    "same_readd": "v = C.pop(me)\n    C[me] = v",
    "pop_readd": "k, v = C.popitem()\n    C[k] = v",
    "equal_readd": "v = C.pop(me)\n    C[K(me.n)] = v",
    "clear": "C.clear()",
    "clear_readd": "v = C[me]\n    C.clear()\n    C[me] = v",
    "other_insert": "for i in range(40, 46):\n        C[K(i)] = i",
    "delete_only": "del C[me]",
    "raise": "raise ValueError('cmp %d' % me.n)",
}
FROZEN_HIST = {"none": "pass", "other_set": "S.add(K(50))\n    S.discard(K(51))", "raise": "raise ValueError('cmp %d' % me.n)"}

# table states: the stored keys, the deletion that leaves a dummy, and the probe key's number
STATES = {
    "one": ("[K(1)]", None, 1),
    "three": ("[K(1), K(2), K(3)]", None, 2),
    "dummy": ("[K(0), K(1), K(2), K(3)]", 0, 2),
    # twelve colliding keys: the probe outgrows LINEAR_PROBES, so the table's grown size (the resize policy) decides
    # the order of the comparisons past the linear run
    "many": ("[K(i) for i in range(12)]", None, 11),
}

SET_OPS = {
    "in": "r = K(P) in C",
    "add": "C.add(K(P))\n    r = None",
    "discard": "C.discard(K(P))\n    r = None",
    "remove": "C.remove(K(P))\n    r = None",
}
DICT_OPS = {
    "in": "r = K(P) in C",
    "get": "r = C.get(K(P), 'absent')",
    "setitem": "C[K(P)] = 99\n    r = None",
    "delitem": "del C[K(P)]\n    r = None",
    "setdefault": "r = C.setdefault(K(P), 77)",
    "pop": "r = C.pop(K(P), 'absent')",
    "keys_in": "r = K(P) in C.keys()",
    "items_in": "r = (K(P), P * 10) in C.items()",
}


def program(family: str, op: str, hist: str, eq: str, state: str) -> str:
    keys, dele, p = STATES[state]
    if family == "dict":
        body, ops = DICT_HIST[hist], DICT_OPS
        build = f"C = {{k: k.n * 10 for k in {keys}}}\n" + (f"del C[K({dele})]\n" if dele is not None else "")
    elif family == "set":
        body, ops = SET_HIST[hist], SET_OPS
        build = f"C = set({keys})\n" + (f"C.discard(K({dele}))\n" if dele is not None else "")
    else:
        body, ops = FROZEN_HIST[hist], {"in": "r = K(P) in C"}
        build = (f"_t = set({keys})\n" + (f"_t.discard(K({dele}))\n" if dele is not None else "")
                 + "C = frozenset(_t)\nS = {K(52)}\n")
    src = PRELUDE.replace("EQ", EQS[eq]) + f"def history(me):\n    {body}\n" + build
    src += ("log.clear()\nst['calls'] = 0\nst['armed'] = True\ntry:\n    " + ops[op].replace("P", str(p))
            + "\n    print('result', r)\nexcept Exception as e:\n    print('raised', type(e).__name__, [getattr(a, 'n', a) for a in e.args])\n"
            + "print('log', log)\nprint('after', show(C))\n")
    return src


# set.pop() takes the entries in TABLE order from the pop finger, so the table's size after the growth (set_add_entry's
# load check: used*4) is observable: keys whose hashes agree modulo the smaller table and differ modulo the larger
SETPOP_HASHES = (1, 33, 65, 97, 9, 41, 73, 105, 17, 49, 81, 113)


def setpop_program(n: int, step: int, how: str) -> str:
    """`add`: the keys added one by one (set_add_entry's growth); `merge`: two of them, then `|=` a set of the rest
    (set_merge's big resize first)."""
    hs = [SETPOP_HASHES[(i * step) % len(SETPOP_HASHES)] for i in range(n)]
    src = ("class H:\n    def __init__(self, h):\n        self.h = h\n    def __hash__(self):\n        return self.h\n"
           "    def __eq__(self, o):\n        return self is o\n")
    if how == "add":
        src += f"s = set()\nfor h in {hs}:\n    s.add(H(h))\n"
    else:
        src += f"s = {{H({hs[0]}), H({hs[1]})}}\ns |= set(H(h) for h in {hs[2:]})\n"
    return src + "out = []\nwhile s:\n    out.append(s.pop().h)\nprint(out)\n"


def huge_program() -> str:
    """A set grown past 50000 entries (set_add_entry's load check then grows to used*2, not used*4): its size, and the
    order of the first pops (the table's)."""
    return ("class H:\n    def __init__(self, h):\n        self.h = h\n    def __hash__(self):\n        return self.h\n"
            "    def __eq__(self, o):\n        return self is o\n"
            "s = set()\nfor h in range(0, 80000 * 7, 7):\n    s.add(H(h))\nprint(len(s), [s.pop().h for _ in range(12)])\n")


def cells():
    yield "setpop.pop.huge.n80000.s7", "setpop", huge_program()
    for how, n, step in itertools.product(("add", "merge"), range(5, 13), (1, 5, 7)):
        yield f"setpop.pop.{how}.n{n}.s{step}", "setpop", setpop_program(n, step, how)
    for family, ops, hists in (("set", SET_OPS, SET_HIST), ("dict", DICT_OPS, DICT_HIST), ("frozenset", {"in": 0}, FROZEN_HIST)):
        for op, hist, eq, state in itertools.product(ops, hists, EQS, STATES):
            yield f"{family}.{op}.{hist}.{eq}.{state}", family, program(family, op, hist, eq, state)


def classify(cid, family, src, head, main, td):
    name = cid.replace(".", "_")
    cs, co = _run(ORACLE, src, td, "c_" + name)
    hs, ho = _run([head, "run"], src, td, "h_" + name)
    rec = {"family": family, "head": _verdict(cs, co, hs, ho), "cpython": co.strip()}
    if main:
        ms, mo = _run([main, "run"], src, td, "m_" + name)
        rec["main"] = _verdict(cs, co, ms, mo)
        if rec["main"] != "EQUAL":
            rec["main_out"] = mo.strip()[-600:]
    if rec["head"] != "EQUAL":
        rec["head_out"] = ho.strip()[-600:]
    return cid, rec


def sweep(head: str, main: str | None, jobs: int, only: str = "", ids=None) -> dict:
    out = {}
    todo = [c for c in cells() if only in c[0] and (ids is None or c[0] in ids)]
    with tempfile.TemporaryDirectory(prefix="rh-") as td, ThreadPoolExecutor(jobs) as ex:
        for cid, rec in ex.map(lambda c: classify(*c, head, main, td), todo):
            out[cid] = rec
    return out


def summary(res: dict) -> dict:
    head = Counter(r["head"] for r in res.values())
    main = Counter(r.get("main") for r in res.values())
    lost = sorted(cid for cid, r in res.items() if r.get("main") == "EQUAL" and r["head"] != "EQUAL")
    return {"rows": len(res), "head": dict(head), "main": dict(main), "head_wrong": head.get("DIFF", 0),
            "head_refused": head.get("REFUSED", 0), "oracle_errors": head.get("ORACLE-ERROR", 0),
            "main_correct_lost": len(lost), "lost": lost,
            "head_not_equal": sorted(cid for cid, r in res.items() if r["head"] != "EQUAL")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--head", required=True)
    ap.add_argument("--main")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", default="")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    res = sweep(os.path.abspath(a.head), os.path.abspath(a.main) if a.main else None, a.jobs, a.only)
    s = summary(res)
    print(f"[replacement-history] rows {s['rows']} | head {s['head']} | main {s['main']} | "
          f"main-correct lost {s['main_correct_lost']}")
    for cid in s["head_not_equal"][:40]:
        print(f"[replacement-history] head {res[cid]['head']} (main {res[cid].get('main')}): {cid}")
    if a.out:
        Path(a.out).write_text(json.dumps({"summary": s, "cells": res}, indent=0, sort_keys=True) + "\n",
                               encoding="utf-8")
    other = [c for c in s["head_not_equal"] if not d26(c)]
    print(f"[replacement-history] head not EQUAL: {len(other)}")
    return 1 if s["main_correct_lost"] or other or s["oracle_errors"] else 0



# ---- the gate (run by tests/linc/controls.py, the `linc-binding` row) and its paired mutants ----------------------
def d26(cid: str) -> bool:
    """No row is exempt: a dict whose `__eq__` CLEARS it and re-inserts gets its minimum-size table back (PyDict_Clear
    -> free_keys_object, then new_keys_object reusing the freed block), as CPython does: no restart."""
    return False


HERE = Path(__file__).resolve().parent
_RT, _OPS = HERE.parents[1] / "runtime" / "src" / "runtime.js", HERE.parents[1] / "runtime" / "src" / "operators.js"
# (id, file, [(anchor, replacement)], the cell prefix whose rows judge it, the function)
FAULTS = [
    ("dict_clear_new_identity", _RT, [("        idx.dk = __PY_EMPTY_KEYS;\n        idx.mask = 7;", "        idx.dk = {};\n        idx.mask = 7;")],
     "dict.", "__pyIdxClear"),
    # (dictcore1: the table holds no entry records -- an object key is its own storage key -- so "the record changed"
    # and "the key changed" are one test; the mutant keeps the table check and drops the slot key's: a key replaced in
    # the same table goes unseen)
    ("dict_restart_on_record", _RT, [("if (idx.dk !== dk || !__pySameKey(__pyDictSlotKey(self, idx, ix), o)) continue start;",
                                      "if (idx.dk !== dk) continue start;")], "dict.", "__pyDictLookup"),
    ("dict_first_slot_shifted", _RT, [("let i = big === null ? h % (mask + 1) : big.i, p = h;",
                                       "let i = big === null ? (h + 1) % (mask + 1) : big.i, p = h;")], "dict.", "__pyDictLookup"),
    ("set_lookkey_restart_on_record", _RT, [
        ("                            if (idx.dk !== dk || !__pySameKey(__pySetSlotKey(self, idx.tk, i), o)) continue restart;",
         "                            if (idx.dk !== dk) continue restart;")], "set.in.", "__pySetLookkey"),
    ("set_add_restart_on_record", _RT, [
        ("so->table\n                        if (idx.dk !== dk || !__pySameKey(__pySetSlotKey(self, idx.tk, i), o)) continue restart;",
         "so->table\n                        if (idx.dk !== dk) continue restart;")], "set.add.", "__pySetAddEntry"),
    # set_add_entry_takeref: `cmp > 0` -> found_active BEFORE the table / key check (moved after it)
    ("set_add_check_before_found", _RT, [
        ("                        if (cmp) return; // found_active, BEFORE the mutation check\n", ""),
        ("continue restart;\n                        tk = idx.tk; th = idx.th;\n",
         "continue restart;\n                        tk = idx.tk; th = idx.th;\n                        if (cmp) return;\n")],
     "set.add.", "__pySetAddEntry"),
    # set_add_entry_takeref's load check: the table grows to used*4 (used*2 past 50000)
    ("set_resize_used2", _RT, [("        if (idx.fill * 5 >= mask * 3) __pySetResize(idx, idx.used > 50000 ? idx.used * 2 : idx.used * 4);",
                                "        if (idx.fill * 5 >= mask * 3) __pySetResize(idx, idx.used * 2);")], "setpop.pop.add.", "__pySetAddEntry"),
    # set_merge_lock_held: one big resize before the entries are merged
    ("set_merge_no_resize", _RT, [("    if ((so.fill + o.used) * 5 >= so.mask * 3) __pySetResize(so, (so.used + o.used) * 2);\n", "")],
     "setpop.pop.merge.", "__pySetMerge"),
    ("set_clear_new_table", _RT, [("Object.assign(idx, __pyIdxEmpty(false, idx.finger, idx.small));",
                                   "Object.assign(idx, __pyIdxEmpty(false, idx.finger));")], "set.", "__pyIdxClear"),
    ("set_probe_stale_table", _RT, [("                            tk = idx.tk; th = idx.th;\n                        }",
                                     "                        }")], "set.", "__pySetLookkey"),
]


def build_with(fid: str, f: Path, pairs) -> str:
    """The binary of the tree with `pairs` planted in `f` (restored afterwards), built into its own target dir."""
    import subprocess as sp
    tgt = os.environ.get("LINC9_MUTANT_TARGET", str(HERE.parents[1] / "target" / "linc9-mutants"))
    orig = f.read_bytes()
    try:
        text = orig.decode("utf-8")
        for old, new in pairs:
            assert text.count(old) == 1, f"{fid}: anchor not unique ({text.count(old)}): {old[:60]!r}"
            text = text.replace(old, new, 1)
        f.write_bytes(text.encode("utf-8"))
        sp.run(["cargo", "build", "--release", "-p", "pyths_cli"], cwd=HERE.parents[1], check=True, capture_output=True,
               env=dict(os.environ, CARGO_TARGET_DIR=tgt))
    finally:
        f.write_bytes(orig)
    return str(Path(tgt) / "release" / "pyths")


def controls(base: dict, only=None) -> dict:
    """Each mutant built and run on the rows of its prefix that are EQUAL on the head; {id: {rows, red, first}}."""
    res = {}
    for fid, f, pairs, prefix, fn in FAULTS:
        if only and fid not in only:
            continue
        ids = {c for c, r in base.items() if c.startswith(prefix) and r["head"] == "EQUAL"}
        v = sweep(build_with(fid, f, pairs), None, 4, ids=ids)
        red = sorted(c for c in ids if v[c]["head"] != "EQUAL")
        res[fid] = {"function": fn, "rows": len(ids), "red": len(red), "first": red[:3]}
        print(f"[replacement-history-mutant] {fid}: {'RED' if red else 'SURVIVED'} ({len(red)} of {len(ids)} rows)", flush=True)
    return res


def gate(binary: str | None = None) -> int:
    """Every row EQUAL on the shipped binary except the counted D26 rows; then every mutant RED on its rows."""
    binary = binary or str(HERE.parents[1] / "target" / "release" / "pyths")
    res = sweep(binary, None, 4)
    bad_rows = sorted(c for c, r in res.items() if r["head"] != "EQUAL" and not (d26(c) and r["head"] == "DIFF"))
    n26 = sum(1 for c, r in res.items() if r["head"] != "EQUAL" and d26(c))
    print(f"[replacement-history] rows {len(res)} | EQUAL {sum(r['head'] == 'EQUAL' for r in res.values())} | "
          f"D26 {n26} | other {len(bad_rows)}")
    for c in bad_rows:
        print(f"[replacement-history] RED {c}: {res[c]['head']}")
    m = controls(res)
    survived = [k for k, v in m.items() if not v["red"]]
    print(f"[replacement-history] mutants: {len(m) - len(survived)} of {len(m)} RED" + (f"; SURVIVED {survived}" if survived else ""))
    return (1 if bad_rows or not res else 0) + (1 if survived else 0)


if __name__ == "__main__":
    raise SystemExit(main())
