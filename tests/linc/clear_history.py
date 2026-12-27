#!/usr/bin/env python3
"""LINC: clear() / reallocation histories of a dict, run from inside a key's __eq__ while a lookup is suspended.

    python3.14 tests/linc/clear_history.py --head <pyths> --main <pyths> [--jobs 4] [--out RECORDS.json]
    python3.14 tests/linc/clear_history.py --judge RECORDS.json        re-judge committed records (no runs)

The decision under test is the lookup restart of Objects/dictobject.c (v3.14.7) do_lookup / compare_generic
(`dk == mp->ma_keys && ep->me_key == startkey`), whose table identity comes from new_keys_object /
free_keys_object as PyDict_Clear, insert_to_emptydict, dictresize and insertion_resize call them. Whether a table
allocated after clear() gets the memory of a freed one is an allocator decision; the runtime's rule
(docs/known-limitations.md D27) is that a table allocated at the size of one the dict released takes its identity.

Families:
  main  9 consumers x 5 initial sizes x 17 histories (clear only, clear + an equal distinct key, clear + refill to m
        keys, grow then clear + refill, clear + refill twice, clear + update from a dict of m keys (the merge's clone),
        grow / delete / insert without clear)
  r7    7 consumers x 6 initial sizes x 6 refill sizes x 3 comparison behaviours (the review's 756-row shape)
  cont  9 consumers x 5 sizes x {a same-size resize without clear (dummies compacted)} x 2 comparison behaviours, and
        9 consumers x 2 sizes x a refill that puts the probe's equal twin after the compared key, compared unequal
        first (the search goes on in the table the history left)
Observables: the answer or exception, the exact __hash__ / __eq__ call sequence, the contents afterwards.

The judge, per row (CPython 3.14.7 is the oracle):
  EQUAL  head == CPython;
  ALLOC  (judge_all) a row whose refill reaches the SAME table size as the one the lookup holds (the allocator-dependent case:
         CPython's answer depends on whether its allocator reused the block), where CPython's output is head's plus
         exactly one restart (one more comparison of the same stored key, nothing else different);
  WRONG  anything else.
main-correct lost = rows where main == CPython and head != CPython.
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

PRELUDE = """log = []
st = {'armed': False, 'fired': False, 'n': 0}
class K:
    def __init__(self, i, t=0):
        self.i = i
        self.t = t
    def __hash__(self):
        log.append('h%d' % self.i)
        return self.i
    def __eq__(self, o):
        log.append('e%d' % self.i if self.t == 0 else 'e%d.%d' % (self.i, self.t))
        if st['armed']:
            st['n'] += 1
            EQHOOK
            if not st['fired']:
                st['fired'] = True
                history(self)
        return EQRESULT
    def __repr__(self):
        return 'K%d' % self.i
"""
# the comparison behaviours: (hook line, result)
EQS = {
    "always": ("pass", "True"),
    "value": ("pass", "isinstance(o, K) and o.i == self.i"),
    "raise2": ("if st['n'] > 1: raise ValueError('compared twice')", "True"),
    # unequal on the first comparison (the one whose hook runs the history), then by value and tag: the search goes on
    # past the compared slot, in the table the history left
    "first_false": ("pass", "st['n'] > 1 and isinstance(o, K) and (o.i, o.t) == (self.i, self.t)"),
}
CONS = {"lookup": "r = d[p]", "get": "r = d.get(p, 'absent')", "in": "r = p in d", "keys_in": "r = p in d.keys()",
        "items_in": "r = (p, 0) in d.items()", "setitem": "d[p] = 2\n    r = None", "delitem": "del d[p]\n    r = None",
        "setdefault": "r = d.setdefault(p, 3)", "pop": "r = d.pop(p, 'absent')"}
R7_CONS = ("in", "keys_in", "items_in", "setitem", "delitem", "setdefault", "pop")


def _refill(m: int) -> str:
    return f"d.clear()\n    d[me] = 0\n    for j in range(1, {m}):\n        d[K(j)] = j"


_GROW = "for j in range(100, 140):\n        d[K(j)] = j\n    "
HIST = {"clear_only": ("d.clear()", None), "clear_other": ("d.clear()\n    d[K(0)] = 0", None)}
for _m in (1, 3, 6, 12, 30):
    HIST[f"refill{_m}"] = (_refill(_m), _m)
for _m in (1, 6, 12, 30):
    HIST[f"grow_refill{_m}"] = (_GROW + _refill(_m), _m)
for _m in (1, 12):
    HIST[f"refill_twice{_m}"] = (_refill(_m) + "\n    " + _refill(_m), _m)
# refilled by `update` from a dict built with the compared key first: dict_dict_merge into an EMPTY dict clones the
# source's keys (clone_combined_dict_keys: a new keys object of the SOURCE's size), the third allocation path; a fresh
# dict cleared before any table exists is the clear with nothing to release
for _m in (1, 6, 12, 30):
    HIST[f"clear_update{_m}"] = (f"src = {{me: 0}}\n    for j in range(1, {_m}):\n        src[K(j)] = j\n"
                                 "    fresh = {}\n    fresh.clear()\n    d.clear()\n    d.update(src)", _m)
HIST["grow_del_insert"] = (_GROW + "for j in range(100, 140):\n        del d[K(j)]\n    d[K(200)] = 200", None)
# the probe's equal twin (same hash, tag 1) refilled after the compared key: a search that goes on without restarting
# finds it in the NEXT slot of the refilled table
CONT_HIST = {f"refill_twin{_m}": (_refill(_m) + "\n    d[K(0, 1)] = 99", _m + 1) for _m in (1, 3)}
SIZES = (1, 3, 6, 12, 30)
R7_SIZES = (1, 5, 6, 10, 11, 12)


def table_state(n: int) -> tuple[int, int]:
    """(slots, usable) of a dict filled by n insertions from empty (insert_to_emptydict, insertion_resize: used*3)."""
    size, usable, used = 8, 5, 0
    for _ in range(n):
        if usable <= 0:
            size = 8
            while size < used * 3:
                size <<= 1
            usable = (size << 1) // 3 - used
        used += 1
        usable -= 1
    return size, usable


def table_size(n: int) -> int:
    return table_state(n)[0]


def compact_hist(n0: int) -> str:
    """No clear: fill the table's remaining usable entries, delete them, insert one more: insertion_resize to used*3,
    which is the SAME size (dictresize allocates the new keys while the old are alive: a new identity, a restart)."""
    _, usable = table_state(n0)
    return (f"for j in range(100, {100 + usable}):\n        d[K(j)] = j\n    for j in range(100, {100 + usable}):\n"
            f"        del d[K(j)]\n    d[K(300)] = 300")


def program(cons: str, n0: int, hist_body: str, eq: str, probe: str = "K(0)") -> str:
    hook, res = EQS[eq]
    src = PRELUDE.replace("EQHOOK", hook).replace("EQRESULT", res)
    src += f"def history(me):\n    {hist_body}\n"
    src += (f"d = {{}}\na = K(0)\nd[a] = 0\nfor i in range(1, {n0}):\n    d[K(i)] = i\np = {probe}\n"
            "log.clear()\nst['armed'] = True\ntry:\n    " + CONS[cons]
            + "\n    print('result', r)\nexcept Exception as e:\n    print('raised', type(e).__name__, e)\n"
            "st['armed'] = False\nprint('log', log)\nprint('after', sorted((k.i, k.t, v) for k, v in d.items()))\n")
    return src


def cells():
    """(cid, src, same_size): same_size marks a row whose refill reaches the table size the lookup holds."""
    for cons, n0, (hn, (body, m)) in itertools.product(CONS, SIZES, HIST.items()):
        yield (f"main.{cons}.n{n0}.{hn}.always", program(cons, n0, body, "always"),
               m is not None and table_size(m) == table_size(n0))
    for cons, n0, m, eq in itertools.product(R7_CONS, R7_SIZES, R7_SIZES, ("always", "value", "raise2")):
        yield (f"r7.{cons}.n{n0}.m{m}.{eq}", program(cons, n0, _refill(m), eq), table_size(m) == table_size(n0))
    # the same-size resize without a clear (dummies compacted), and the search going on past an unequal compared key
    for cons, n0, eq in itertools.product(CONS, SIZES, ("always", "first_false")):
        yield f"cont.{cons}.n{n0}.compact.{eq}", program(cons, n0, compact_hist(n0), eq), False
    for cons, n0, (hn, (body, m)) in itertools.product(CONS, (1, 3), CONT_HIST.items()):
        yield (f"cont.{cons}.n{n0}.{hn}.first_false", program(cons, n0, body, "first_false", "K(0, 1)"),
               table_size(m) == table_size(n0))


def judge(rec: dict) -> str:
    c, h, m = rec["cpython"], rec["head"], rec["main"]
    if rec.get("cpython_status", "OK") != "OK":
        return "ORACLE-ERROR"
    if h == c:
        return "EQUAL"
    if rec["same_size"] and one_restart_more(c, h):
        return "ALLOC"
    return "WRONG"


def one_restart_more(c: str, h: str) -> bool:
    """CPython's output is head's plus exactly one restart: every line equal but the call log, and CPython's log is
    head's with one more comparison of the probe's stored twin (`e0`: a restart re-probes from the first slot and
    compares the same stored key again)."""
    cl, hl = c.splitlines(), h.splitlines()
    if len(cl) != len(hl):
        return False
    diff = [i for i, (x, y) in enumerate(zip(cl, hl)) if x != y]
    if len(diff) != 1 or not cl[diff[0]].startswith("log ") or not hl[diff[0]].startswith("log "):
        return False
    import ast

    try:
        clog, hlog = ast.literal_eval(cl[diff[0]][4:]), ast.literal_eval(hl[diff[0]][4:])
    except (ValueError, SyntaxError):
        return False
    return len(clog) == len(hlog) + 1 and any(clog[i] == "e0" and clog[:i] + clog[i + 1:] == hlog for i in range(len(clog)))


def _lines(out: str) -> dict:
    return {ln.split(" ", 1)[0]: ln for ln in out.splitlines()}


def judge_all(records: dict) -> dict:
    """{cid: verdict}. `judge` per row, then a same-size `raise2` row whose CPython run restarted: the restart's one
    extra comparison of the stored key raised (`compared twice`), so CPython's answer is that exception. It is ALLOC
    when CPython's call log is head's plus exactly that comparison (`e0`), and head's answer and contents equal head's
    on the row's `always` twin (the same history, a comparison that does not raise), which is itself EQUAL or ALLOC."""
    v = {cid: judge(r) for cid, r in records.items()}
    for cid, r in records.items():
        if v[cid] != "WRONG" or not r["same_size"] or not cid.endswith(".raise2"):
            continue
        twin = cid[: -len("raise2")] + "always"
        if twin not in records or v.get(twin) not in ("EQUAL", "ALLOC"):
            continue
        c, h, t = _lines(r["cpython"]), _lines(r["head"]), _lines(records[twin]["head"])
        if c.get("raised") != "raised ValueError compared twice" or "log" not in c or "log" not in h:
            continue
        import ast

        try:
            clog, hlog = ast.literal_eval(c["log"][4:]), ast.literal_eval(h["log"][4:])
        except (ValueError, SyntaxError):
            continue
        if clog == hlog + ["e0"] and h.get("result") == t.get("result") and h.get("raised") == t.get("raised") \
                and h.get("after") == t.get("after"):
            v[cid] = "ALLOC"
    return v


def summary(records: dict) -> dict:
    jv = judge_all(records)
    v = Counter(jv.values())
    lost = sorted(cid for cid, r in records.items() if r["main"] == r["cpython"] and r["head"] != r["cpython"])
    fam = {f: dict(Counter(jv[c] for c in records if c.startswith(f + "."))) for f in ("main", "r7", "cont")}
    return {"rows": len(records), "verdicts": dict(v), "families": fam, "main_correct_lost": len(lost), "lost": lost,
            "main_equal": sum(r["main"] == r["cpython"] for r in records.values())}


def run_all(head: str, main: str, jobs: int, oracle=None, ids=None, cache=None) -> dict:
    """Every cell (or the cells `ids`) on CPython, head and main; `cache`: records whose CPython / main outputs are
    reused (a mutant run re-runs the head only)."""
    from hash_history_r5 import _run, ORACLE  # noqa: E402

    oracle = oracle or ORACLE
    todo = [c for c in cells() if ids is None or c[0] in ids]
    out = {}
    norm = lambda s, o: o.strip() if s == "OK" else f"[{s}] " + o.strip()[-300:]  # noqa: E731
    with tempfile.TemporaryDirectory(prefix="ch-") as td, ThreadPoolExecutor(jobs) as ex:
        def one(c):
            cid, src, same = c
            name = cid.replace(".", "_")
            hs, ho = _run([head, "run"], src, td, "h_" + name)
            if cache is not None and cid in cache:
                return cid, dict(cache[cid], head=norm(hs, ho))
            cs, co = _run(oracle, src, td, "c_" + name)
            ms, mo = _run([main, "run"], src, td, "m_" + name)
            return cid, {"same_size": same, "cpython_status": cs, "cpython": co.strip(), "head": norm(hs, ho),
                         "main": norm(ms, mo)}
        for cid, rec in ex.map(one, todo):
            out[cid] = rec
    return out


# ---- paired mutants: each must turn generated rows RED (judged on the rows EQUAL / ALLOC on the head) ---------------
HERE = Path(__file__).resolve().parent
_RT = HERE.parents[1] / "runtime" / "src" / "runtime.js"
FAULTS = [
    # every allocation a new identity (the linc10 shape for sizes above the minimum; no table is ever "the same")
    ("dict_alloc_ignores_size", [("    const dk = rel === undefined ? undefined : rel[log2];\n    if (dk === undefined) return {};",
                                  "    const dk = undefined;\n    if (dk === undefined) return {};")], "__pyDictTableAlloc"),
    # a released table not recorded (a resize or a clear forgets the identity it frees)
    ("dict_release_forgets", [("    (idx.rel ??= [])[31 - Math.clz32(idx.mask + 1)] = idx.dk; // (by size class: log2 of the size)", "    idx.rel ??= [];")],
     "__pyDictTableRelease"),
    # the released identity handed to a table of ANY size (the size test dropped)
    ("dict_alloc_any_size", [("    const dk = rel === undefined ? undefined : rel[log2];\n    if (dk === undefined) return {};\n    rel[log2] = undefined;",
                              "    const j = rel === undefined ? -1 : rel.findLastIndex((x) => x !== undefined);\n"
                              "    const dk = j < 0 ? undefined : rel[j];\n    if (dk === undefined) return {};\n"
                              "    rel[j] = undefined;")], "__pyDictTableAlloc"),
    # a resize allocates after freeing the old table (dictresize's order reversed: a same-size resize keeps identity)
    ("dict_resize_free_first", [("    const size = 1 << log2, dk = __pyDictTableAlloc(idx, size);\n    __pyDictTableRelease(idx);",
                                 "    const size = 1 << log2;\n    __pyDictTableRelease(idx);\n    const dk = __pyDictTableAlloc(idx, size);")],
     "__pyDictResize"),
    # clear() allocates the minimum-size table at once instead of leaving the static empty keys (a following merge's
    # clone then allocates a second, new identity while the first is current)
    ("dict_clear_eager_alloc", [("        idx.dk = __PY_EMPTY_KEYS;\n        idx.mask = 7;",
                                 "        idx.dk = __pyDictTableAlloc(idx, 8);\n        idx.mask = 7;")], "__pyIdxClear"),
    # the lookup goes on in the arrays it read before the comparison (not the reused table's current contents)
    ("dict_lookup_stale_arrays", [("                        tab = idx.tab; ek = idx.ek; eh = idx.eh;\n", "")], "__pyDictLookup"),
]


def controls(base: dict, main_bin: str, only=None) -> dict:
    from replacement_history import build_with  # noqa: E402

    res = {}
    for fid, pairs, fn in FAULTS:
        if only and fid not in only:
            continue
        bv = judge_all(base)
        ok = {c for c in base if bv[c] in ("EQUAL", "ALLOC")}
        v = run_all(build_with(fid, _RT, pairs), main_bin, 4, ids=ok, cache=base)
        mv = judge_all(v)
        red = sorted(c for c in ok if mv[c] not in ("EQUAL", "ALLOC"))
        res[fid] = {"function": fn, "rows": len(ok), "red": len(red), "first": red[:3]}
        print(f"[clear-history-mutant] {fid}: {'RED' if red else 'SURVIVED'} ({len(red)} of {len(ok)} rows)", flush=True)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--head")
    ap.add_argument("--main")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--out")
    ap.add_argument("--judge")
    ap.add_argument("--controls", metavar="RECORDS", help="run the paired mutants over these head records")
    ap.add_argument("--controls-out")
    a = ap.parse_args(argv)
    if a.controls:
        base = json.loads(Path(a.controls).read_text(encoding="utf-8"))["cells"]
        m = controls(base, os.path.abspath(a.main))
        if a.controls_out:
            Path(a.controls_out).write_text(json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        survived = [k for k, v in m.items() if not v["red"]]
        print(f"[clear-history] mutants: {len(m) - len(survived)} of {len(m)} RED" + (f"; SURVIVED {survived}" if survived else ""))
        return 1 if survived else 0
    if a.judge:
        records = json.loads(Path(a.judge).read_text(encoding="utf-8"))["cells"]
    else:
        if not (a.head and a.main):
            ap.error("--head and --main are required to run")
        records = run_all(os.path.abspath(a.head), os.path.abspath(a.main), a.jobs)
    expected = {c[0] for c in cells()}
    missing = sorted(expected - set(records))
    s = summary(records)
    print(f"[clear-history] rows {s['rows']} (generator {len(expected)}, missing {len(missing)}) | {s['verdicts']} | "
          f"families {s['families']} | main==CPython {s['main_equal']} | main-correct lost {s['main_correct_lost']}")
    for cid in s["lost"][:20]:
        print(f"[clear-history] LOST {cid}")
    jv = judge_all(records)
    for cid in sorted(c for c in records if jv[c] == "WRONG")[:20]:
        print(f"[clear-history] WRONG {cid}")
    if a.out:
        Path(a.out).write_text(json.dumps({"summary": s, "cells": records}, sort_keys=True, indent=0) + "\n",
                               encoding="utf-8")
    bad = s["verdicts"].get("WRONG", 0) + s["verdicts"].get("ORACLE-ERROR", 0) + s["main_correct_lost"] + len(missing)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
