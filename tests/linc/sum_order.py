#!/usr/bin/env python3
"""LINC: the acquisition-order generator of `sum(iterable, start)` (Python/bltinmodule.c::builtin_sum_impl: the
iterator is acquired FIRST, then a str / bytes / bytearray start is refused, then the iterator is consumed).

    python3.14 tests/linc/sum_order.py --head <pyths> [--main <pyths>] [--out RECORDS.json]

Cells: iterables (an `__iter__` that raises; one that logs and returns a logging iterator; one returning a non-iterator;
a non-iterable; a list; a generator that logs its first step; a str) x starts (none, '', a str subclass, b'',
bytearray(), 0, [], 0.5, None, a bytes subclass with an `append` method) x the start's channel (positional, keyword), and the arity errors. Observables: what each hook logged and in
which order, the value or the exception's type and message.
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
class Raises:
    def __iter__(self):
        log.append('iter')
        raise ValueError('from iter')
class It:
    def __init__(self):
        self.n = 0
    def __iter__(self):
        log.append('iter')
        return self
    def __next__(self):
        log.append('next')
        self.n += 1
        if self.n > 2:
            raise StopIteration
        return [self.n]
class NotIter:
    def __iter__(self):
        log.append('iter')
        return 5
class Plain:
    pass
def gen():
    log.append('gen')
    yield [1]
class S(str):
    pass
class PropRaises:
    @property
    def subkind(self):
        log.append('prop')
        raise KeyError('from property')
    def __add__(self, o):
        log.append('add')
        return self
class PropStr:
    @property
    def subkind(self):
        log.append('prop')
        return 'str'
    def __add__(self, o):
        log.append('add')
        return self
class MethAppend(bytes):
    def append(self, x):
        log.append('append')
class PropAppend(bytes):
    @property
    def append(self):
        log.append('prop')
        raise KeyError('from property')
"""
ITERS = {"raises": "Raises()", "logging": "It()", "non_iterator": "NotIter()", "not_iterable": "Plain()",
         "list": "[[1], [2]]", "generator": "gen()", "str": "'ab'"}
STARTS = {"none": None, "str": "''", "str_sub": "S('x')", "bytes": "b''", "bytearray": "bytearray()", "int": "0",
          "list": "[]", "float": "0.5", "None": "None",
          "prop_raises": "PropRaises()", "prop_str": "PropStr()", "prop_append_bytes": "PropAppend(b'')",
          # a bytes subclass with an `append` METHOD is bytes (PyBytes_Check is the type's flag, not an attribute)
          "meth_append_bytes": "MethAppend(b'')"}


def program(it: str, start: str, chan: str) -> str:
    s = STARTS[start]
    call = f"sum({ITERS[it]})" if s is None else (f"sum({ITERS[it]}, {s})" if chan == "pos" else f"sum({ITERS[it]}, start={s})")
    return PRELUDE + (f"try:\n    print('value', {call})\nexcept Exception as e:\n"
                      "    print('raised', type(e).__name__, e)\nprint('log', log)\n")


ARITY = {"none": "sum()", "three": "sum([[1]], [], [])", "two_and_kw": "sum([[1]], [], start=[])",
         "kw_only": "sum(start=0)"}
# `sum([], s) is s`: the start object itself comes back from an empty iterable, for every non-refused start kind
# (a float start is excluded: CPython's float fast path returns a NEW float, an identity JS numbers cannot carry)
IDENTITY = {"list": "[]", "obj": "Plain()", "prop_raises": "PropRaises()", "tuple": "(1,)"}
# The property starts probe sum's OWN start check, so they pair with the iterables that fail before any addition:
# once an item is added, pyAdd's own marker read (a runtime-wide name collision, also on main; backlog) is observed.
PROP_STARTS = {"prop_raises", "prop_str", "prop_append_bytes"}
PROP_ITERS = {"raises", "non_iterator", "not_iterable"}
# (`sum(iterable=[1])`: CPython names the missing positional argument; the runtime's keyword parser names the unexpected
# keyword first: main's message too, outside the acquisition order; a backlog entry)


def cells():
    for name, call in ARITY.items():
        yield f"arity.{name}.call", PRELUDE + (f"try:\n    print('value', {call})\nexcept Exception as e:\n"
                                               "    print('raised', type(e).__name__, e)\n")
    for name, val in IDENTITY.items():
        yield f"identity.{name}.call", PRELUDE + (f"s = {val}\ntry:\n    print('value', sum([], s) is s, sum((), start=s) is s)\n"
                                                  "except Exception as e:\n    print('raised', type(e).__name__, e)\nprint('log', log)\n")
    for it, start, chan in itertools.product(ITERS, STARTS, ("pos", "kw")):
        if start == "none" and chan == "kw":
            continue
        if start in PROP_STARTS and it not in PROP_ITERS:
            continue
        yield f"{it}.{start}.{chan}", program(it, start, chan)


def classify(cid, src, head, main, td):
    name = cid.replace(".", "_")
    cs, co = _run(ORACLE, src, td, "c_" + name)
    hs, ho = _run([head, "run"], src, td, "h_" + name)
    rec = {"head": _verdict(cs, co, hs, ho), "cpython": co.strip()}
    if main:
        ms, mo = _run([main, "run"], src, td, "m_" + name)
        rec["main"] = _verdict(cs, co, ms, mo)
    if rec["head"] != "EQUAL":
        rec["head_out"] = ho.strip()[-600:]
    return cid, rec


def sweep(head: str, main: str | None, jobs: int = 4) -> dict:
    with tempfile.TemporaryDirectory(prefix="sumo-") as td, ThreadPoolExecutor(jobs) as ex:
        return dict(ex.map(lambda c: classify(*c, head, main, td), list(cells())))


def summary(res: dict) -> dict:
    head = Counter(r["head"] for r in res.values())
    main = Counter(r.get("main") for r in res.values())
    lost = sorted(c for c, r in res.items() if r.get("main") == "EQUAL" and r["head"] != "EQUAL")
    return {"rows": len(res), "head": dict(head), "main": dict(main), "head_wrong": head.get("DIFF", 0),
            "main_correct_lost": len(lost), "lost": lost,
            "head_not_equal": sorted(c for c, r in res.items() if r["head"] != "EQUAL")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--head", required=True)
    ap.add_argument("--main")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    res = sweep(os.path.abspath(a.head), os.path.abspath(a.main) if a.main else None)
    s = summary(res)
    print(f"[sum-order] rows {s['rows']} | head {s['head']} | main {s['main']} | main-correct lost {s['main_correct_lost']}")
    for c in s["head_not_equal"]:
        print(f"[sum-order] head {res[c]['head']} (main {res[c].get('main')}): {c}")
    if a.out:
        Path(a.out).write_text(json.dumps({"summary": s, "cells": res}, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    return 1 if s["head_wrong"] or s["main_correct_lost"] else 0



# ---- the gate (run by tests/linc/controls.py, the `linc-binding` row) and its paired mutants ----------------------
_OPS = Path(__file__).resolve().parents[2] / "runtime" / "src" / "operators.js"
FAULTS = [
    ("sum_start_before_iter", _OPS, [("    let src = iterable;\n",
                                      "    if (typeof start === \"string\") throw new TypeError_(\"sum() can't sum strings [use ''.join(seq) instead]\");\n"
                                      "    let src = iterable;\n")], "pySum"),
    ("sum_native_not_iterable", _OPS, [("    if (src == null || typeof src[Symbol.iterator] !== \"function\") src = pyForIter(src);\n", "")], "pySum"),
    # (anchors follow main's excm46h: the acquisition calls through __pyFnCall)
    ("sum_refusal_without_acquisition", _OPS, [("    const it = __pyFnCall(__pyExcHost(src[Symbol.iterator]), src); // PyObject_GetIter (its exceptions first)\n", ""),
                                               ("    src = { [Symbol.iterator]: () => it };\n", "")], "pySum"),
    # the start's kind read through a name a program can define (a user property / attribute of that name then answers);
    # the runtime's own slot name cannot be planted: the compiler refuses a program that defines it
    ("sum_start_getter_runs", _OPS, [("start[__PY_SUBKIND] === \"str\"", "start.subkind === \"str\"")], "pySum"),
    # the bytearray start told by a user-settable `append` attribute, not by its class
    ("sum_bytearray_by_name", _OPS, [("    else if (start instanceof PyByteArray) refuse",
                                      "    else if (start instanceof Uint8Array && typeof start.append === \"function\") refuse")], "pySum"),
    ("sum_start_checked_before_acquire", _OPS, [("    const it = __pyFnCall(__pyExcHost(src[Symbol.iterator]), src); // PyObject_GetIter (its exceptions first)\n", ""),
                                                ("    if (refuse !== null) throw new TypeError_(refuse);\n",
                                                 "    if (refuse !== null) throw new TypeError_(refuse);\n    const it = __pyFnCall(__pyExcHost(src[Symbol.iterator]), src);\n")], "pySum"),
]


def gate(binary: str | None = None) -> int:
    """Every row EQUAL on the shipped binary; then every mutant RED on the rows."""
    import replacement_history as rh
    binary = binary or str(Path(__file__).resolve().parents[2] / "target" / "release" / "pyths")
    res = sweep(binary, None)
    bad = sorted(c for c, r in res.items() if r["head"] != "EQUAL")
    print(f"[sum-order] rows {len(res)} | not EQUAL {len(bad)}")
    for c in bad:
        print(f"[sum-order] RED {c}: {res[c]['head']}")
    survived = []
    for fid, f, pairs, fn in FAULTS:
        v = sweep(rh.build_with(fid, f, pairs), None)
        red = [c for c in res if res[c]["head"] == "EQUAL" and v[c]["head"] != "EQUAL"]
        print(f"[sum-order-mutant] {fid}: {'RED' if red else 'SURVIVED'} ({len(red)} of {len(res)} rows)", flush=True)
        if not red:
            survived.append(fid)
    return (1 if bad or not res else 0) + (1 if survived else 0)


if __name__ == "__main__":
    raise SystemExit(main())
