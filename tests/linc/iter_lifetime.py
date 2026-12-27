#!/usr/bin/env python3
"""The generated sweep of iterator LIFETIME across an early loop exit, against CPython 3.14.7.

Run by the `linc-binding` gate (`tests/linc/controls.py` calls `gate()`): the sweep on the shipped binary must be
GREEN, then each paired control (`controls()`) must turn it RED. A module, not an entry point.

A cell is (iterator source) x (early exit) x (what the program does with the iterator afterwards). The program holds
the iterator (`it = ...`), leaves a consumer of it early, then consumes the rest. CPython's loop exit only drops the
loop's reference (`Python/codegen.c::codegen_unwind_fblock`, FOR_LOOP: POP_TOP), so the rest is still there; a JS
`for...of` instead calls the iterator's `return()` (IteratorClose). Verdicts:
  EQUAL    the head prints what CPython prints;
  REFUSED  the head stops with a `LINC:` refusal (loud);
  PINNED   a cell whose answer is pinned in `iter_lifetime_pins.json`, each with the reason of its class, and only
           where main prints the same: a Python generator (a JS generator's own `return()` finishes it; CPython's answer
           depends on whether the program still holds it, a compile-time decision), and the dict's OWN iterator
           (`iter(d)`, not a view) after a mutation (a snapshot of the keys on main and the head alike), and the
           coroutine wrapper (`coro.__await__()`: its JS `return()` closes the coroutine, and that same method makes
           it generator-shaped for the `yield from` / `await` delegation, so it cannot simply be dropped);
  SILENT   the head prints something else: the failure this sweep exists to find. Gate: no SILENT / OTHER cell,
           every dict-view cell EQUAL, and every pinned cell prints its pin.
The source axis is the set of iterator objects the runtime makes (the KG's iterator neighbours: `__pyIterOf`'s per
container iterators, `__PyFilterIter`, map / zip / enumerate / reversed, `__PyCallIter`, `__PyGetitemIter`, the
coroutine wrapper) plus every dict view over every dict representation; the exit axis is every way a consumer stops
early (a loop's break / return / exception / an inner loop, and the runtime's short-circuiting consumers).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
from view_escape import run_tree, refusal_key  # noqa: E402

ORACLE = os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14").split()
PINS = HERE / "iter_lifetime_pins.json"

# the dict representations: a plain-object dict (a str-keyed literal), the Map-backed dict, its stdlib subclasses,
# a subclass of the program
DICTS = {
    "plain": "d = {'a': 1, 'b': 2, 'c': 3}",
    "map": "d = {1: 'x', 2: 'y', 3: 'z'}",
    "mapstr": "d = dict(a=1, b=2, c=3)",
    "odict": "from collections import OrderedDict\nd = OrderedDict([('a', 1), ('b', 2), ('c', 3)])",
    "ddict": "from collections import defaultdict\nd = defaultdict(int, {'a': 1, 'b': 2, 'c': 3})",
    "counter": "from collections import Counter\nd = Counter({'a': 1, 'b': 2, 'c': 3})",
    "sub": "class D(dict):\n    pass\nd = D(a=1, b=2, c=3)",
}
NEWKEY = {"map": "4"}
SOURCES = {}
for _dk, _pre in DICTS.items():
    for _m in ("keys", "values", "items"):
        SOURCES[f"{_dk}.{_m}"] = (_pre + f"\nit = iter(d.{_m}())", "dict")
    SOURCES[f"{_dk}.self"] = (_pre + "\nit = iter(d)", "dict")
SOURCES.update({
    "list": ("it = iter([1, 2, 3])", "other"),
    "tuple": ("it = iter((1, 2, 3))", "other"),
    "str": ("it = iter('abc')", "other"),
    "bytes": ("it = iter(b'abc')", "other"),
    "set": ("it = iter({1, 2, 3})", "other"),
    "range": ("it = iter(range(1, 4))", "other"),
    "map": ("it = map(abs, [-1, -2, -3])", "other"),
    "filter": ("it = filter(None, [0, 1, 2, 3])", "other"),
    "zip": ("it = zip([1, 2, 3], 'abc')", "other"),
    "enumerate": ("it = enumerate('abc')", "other"),
    "reversed": ("it = reversed([1, 2, 3])", "other"),
    "callsentinel": ("n = [0]\ndef step():\n    n[0] += 1\n    return n[0]\nit = iter(step, 4)", "other"),
    "getitem": ("class Seq:\n    def __getitem__(self, i):\n        if i >= 3:\n            raise IndexError(i)\n"
                "        return i + 1\nit = iter(Seq())", "other"),
    "iterofview": ("d = {'a': 1, 'b': 2, 'c': 3}\nit = iter(iter(d.values()))", "dict"),
    "enumview": ("d = {'a': 1, 'b': 2, 'c': 3}\nit = enumerate(d.values())", "dict"),
    "mapview": ("d = {1: 'x', 2: 'y', 3: 'z'}\nit = map(str, d.keys())", "dict"),
    "coro": ("class A:\n    def __await__(self):\n        yield 1\n        yield 2\n        yield 3\n"
             "async def co():\n    await A()\nit = co().__await__()", "pinned"),
    "generator": ("def gen():\n    yield 1\n    yield 2\n    yield 3\nit = gen()", "pinned"),
    "genexpr": ("it = (x for x in [1, 2, 3])", "pinned"),
    # a generator whose `finally` shows WHEN it is closed (CPython: at exhaustion, never at a loop exit while
    # the program holds it), and the itertools objects (the shims: generators and runtime iterators)
    "genfin": ("def gen():\n    try:\n        yield 1\n        yield 2\n        yield 3\n    finally:\n        print('fin')\n"
               "it = gen()", "pinned"),
    "chain": ("import itertools\nit = itertools.chain([1], [2, 3])", "pinned"),
    "islice": ("import itertools\nit = itertools.islice([1, 2, 3, 4], 3)", "pinned"),
    "takewhile": ("import itertools\nit = itertools.takewhile(lambda v: v < 9, [1, 2, 3])", "pinned"),
    "accumulate": ("import itertools\nit = itertools.accumulate([1, 1, 1])", "pinned"),
    "pairwise": ("import itertools\nit = itertools.pairwise([1, 2, 3, 4])", "pinned"),
    "starmap": ("import itertools\nit = itertools.starmap(pow, [(1, 1), (2, 1), (3, 1)])", "pinned"),
    "zip_longest": ("import itertools\nit = itertools.zip_longest([1, 2, 3], [4])", "pinned"),
    # an ITERABLE the program holds whose `__iter__` makes a NEW iterator each time: the next loop starts again
    "fresh": ("class Fresh:\n    def __iter__(self):\n        return iter([1, 2, 3])\nit = Fresh()", "iterable"),
    # ... a generator `__iter__`: the loop's generator is a temporary (CPython closes it when the loop drops it)
    "genmeth": ("class G:\n    def __iter__(self):\n        try:\n            yield 1\n            yield 2\n            yield 3\n"
                "        finally:\n            print('cfin')\nit = G()", "iterable"),
    # a TEMPORARY generator (`for x in gen():`): CPython closes it when the loop drops it, its `finally` runs there
    "gentemp": ("def gen():\n    try:\n        yield 1\n        yield 2\n        yield 3\n    finally:\n        print('fin')\n"
                "it = None", "temp"),
})
# how the consumer ACQUIRES the iterator the program holds in `it` (the loop's / consumer's expression): the
# name itself; a class whose `__iter__` returns it (the review's witness: the class-protocol bridge); a list subclass
# whose `__iter__` returns it (the builtin-subclass bridge); `iter(it)`; a call that returns it. The later
# consumption is always of `it`.
ACQ = {"direct": "it", "src": "Source()", "subsrc": "LS()", "iterof": "iter(it)", "call": "held()"}
ACQ_PRE = ("class Source:\n    def __iter__(self):\n        return it\nclass LS(list):\n    def __iter__(self):\n"
           "        return it\ndef held():\n    return it\n")
# the sources every acquisition runs over (one per iterator class; the others take `direct` only)
ACQ_SOURCES = ("plain.values", "map.keys", "odict.items", "sub.values", "list", "set", "map", "zip", "enumerate",
               "filter", "callsentinel", "getitem", "generator", "genfin", "coro", "chain", "islice")
# the early exits: each consumes part of `it` and prints what it saw
EXITS = {
    "break": "for x in SRC:\n    print('got', x)\n    break",
    "return": "def f():\n    for x in SRC:\n        return x\nprint('got', f())",
    "raise": "try:\n    for x in SRC:\n        raise ValueError(x)\nexcept ValueError as e:\n    print('got', e.args[0])",
    "nested": "for _ in range(2):\n    for x in SRC:\n        print('got', x)\n        break",
    "continue_break": "for x in SRC:\n    if x is None:\n        continue\n    print('got', x)\n    break",
    "inner_func": "def g(src):\n    for x in src:\n        print('got', x)\n        break\ng(SRC)\ng(SRC)",
    "in_direct": "print('got', 2 in SRC or 'b' in SRC or ('b', 2) in SRC or 'y' in SRC)",
    "any": "print('got', any(SRC))",
    "any_genexpr": "print('got', any(True for x in SRC))",
    "all_genexpr": "print('got', all(False for x in SRC))",
    "zip": "print('got', list(zip(SRC, [0])))",
    "listcomp_break": "for x in SRC:\n    print('got', [y for y in [x]])\n    break",
}
# what the program does afterwards
AFTER = {
    "list": "print(list(it))",
    "next": "try:\n    print(next(it))\nexcept StopIteration:\n    print('stop')",
    "loop": "for x in it:\n    print('rest', x)\nprint('done')",
    "mutate": "d[{nk}] = 9\ntry:\n    print(list(it))\nexcept RuntimeError as e:\n    print('RuntimeError', e)",
}


def cells():
    """(cell id, kind, program). The id of an acquisition other than the name itself carries it: `<source>@<acq>`."""
    for sid, (pre, kind) in SOURCES.items():
        dk = sid.split(".")[0]
        acqs = ("direct",) + (tuple(a for a in ACQ if a != "direct") if sid in ACQ_SOURCES else ())
        for acq in acqs:
            src = ACQ[acq] if kind != "temp" else "gen()"
            sname = sid if acq == "direct" else f"{sid}@{acq}"
            for eid, ex in EXITS.items():
                afters = {"after": "print('after')"} if kind == "temp" else AFTER
                for aid, af in afters.items():
                    if aid == "mutate" and kind != "dict":
                        continue
                    if aid == "next" and kind == "iterable":
                        continue
                    nk = NEWKEY.get(dk, "4" if sid == "mapview" else "'q'")
                    body = ex.replace("SRC", src)
                    yield (f"{sname}.{eid}.{aid}", kind,
                           pre + "\n" + (ACQ_PRE if acq != "direct" else "") + body + "\n" + af.replace("{nk}", nk) + "\n")


def run(cmd, src, td, name):
    p = Path(td) / f"{name}.py"
    p.write_text(src, encoding="utf-8")
    try:
        r = run_tree(cmd + [str(p)], 60, cwd=td)
    except subprocess.TimeoutExpired:
        return "HANG", ""
    return ("OK" if r.returncode == 0 else "ERR"), (r.stdout if r.returncode == 0 else r.stdout + "\n" + r.stderr)


def classify(cid, kind, src, binary, td, pins, main=None):
    name = cid.replace(".", "_")
    cs, co = run(ORACLE, src, td, "c_" + name)
    hs, ho = run([binary, "run"], src, td, "h_" + name)
    rec = {"kind": kind, "cpython": co.strip()}
    if main:
        ms, mo = run([main, "run"], src, td, "m_" + name)
        rec["main"] = mo.strip() if ms == "OK" else ("REFUSED " + refusal_key(mo) if refusal_key(mo) else "ERROR " + mo.strip().split("\n")[-1][:160])
    rec["head"] = ho.strip() if hs == "OK" else ("REFUSED " + refusal_key(ho) if refusal_key(ho) else "ERROR " + ho.strip().split("\n")[-1][:160])
    if cs != "OK":
        v = "ORACLE-ERROR"
    elif cid in pins:
        v = "PINNED" if pins[cid] == rec["head"] else "PIN-CHANGED"
    elif hs == "OK" and ho.strip() == co.strip():
        v = "EQUAL"
    elif kind == "pinned":
        v = "UNPINNED"
    elif hs == "ERR" and refusal_key(ho):
        v = "REFUSED"
    else:
        v = "SILENT" if hs == "OK" else "OTHER"
    rec["verdict"] = v
    return cid, rec


def sweep(binary: str, jobs: int = 4, only=None, main=None) -> dict:
    pins = json.loads(PINS.read_text(encoding="utf-8"))["pins"] if PINS.exists() else {}
    todo = [c for c in cells() if only is None or only(c[0])]
    out = {}
    with tempfile.TemporaryDirectory(prefix="itl-") as td, ThreadPoolExecutor(jobs) as ex:
        for cid, rec in ex.map(lambda c: classify(*c, binary, td, pins, main), todo):
            out[cid] = rec
    return out


def verdict(res: dict, full: bool = True) -> list[str]:
    bad = []
    if (full and len(res) < sum(1 for _ in cells())) or not res:
        bad.append(f"only {len(res)} cells ran")
    for cid, r in sorted(res.items()):
        v = r["verdict"]
        wrong = v in ("SILENT", "OTHER", "ORACLE-ERROR", "PIN-CHANGED", "UNPINNED")
        # a dict view / the coroutine wrapper: nothing to refuse, CPython's answer is required (or its pin)
        wrong |= r["kind"] in ("dict", "coro") and v not in ("EQUAL", "PINNED")
        if wrong:
            bad.append(f"{v} {cid}: head {r['head'][:120]!r} | cpython {r['cpython'][:80]!r}")
    return bad


def summary(res: dict) -> str:
    from collections import Counter
    c = Counter((r["kind"], r["verdict"]) for r in res.values())
    return ", ".join(f"{k}/{v}={n}" for (k, v), n in sorted(c.items()))


def _cells(*prefixes):
    return lambda cid: cid.startswith(prefixes)


_DICT = _cells(*[f"{d}." for d in DICTS], "iterofview.", "enumview.", "mapview.")
# Paired controls: each plants back ONE old mechanism into the runtime the binary embeds.
# (id, anchor, replacement, the cells re-run)
# (follows main's excm46h / the creation stamp: the drain loop calls through __pyFnCall and stamps its list)
_DRAIN = ("    __drain() {\n        const out = __PY_STAMP.fresh([]);\n"
          "        for (let v = __pyFnCall(__pyExcHost(this._n), this); v !== __PY_END; v = __pyFnCall(__pyExcHost(this._n), this)) out.push(v);\n"
          "        return out;\n    }\n    // dictiter_len")
_GEN = ("generator.", "genfin.", "chain.", "coro.", "genexpr.", "islice.")
# the standard-library iterator objects (itertools): no close, so a loop's exit never changes them (pyForIter's rule)
_LIB = ("chain.", "islice.", "takewhile.", "accumulate.", "pairwise.", "starmap.", "zip_longest.")
FAULTS = [
    # linc5's `return()`: a JS consumer's IteratorClose finished the dict iterator (round two's blocker)
    ("dictiter_return_done", _DRAIN,
     "    return(v) { if (this.d !== null) this._done(); return { value: v, done: true }; }\n" + _DRAIN, _DICT),
    # linc6's `return()`: the watch released unless the iterator's own [Symbol.iterator]() marked it kept (round
    # three's blocker: an iterator a class `__iter__` returns is never marked)
    ("dictiter_kept_return", _DRAIN,
     "    [Symbol.iterator]() { this.kept = true; return this; }\n"
     "    return(v) { if (!this.kept && this.w !== null) this._unwatch(); return { value: v, done: true }; }\n" + _DRAIN,
     _cells("plain.values@")),
    # the loop authority bypassed: a loop's exit closes a standard-library iterator (an itertools object: main's answer)
    ("libiter_loop_closes", "        return __pyIsLibIter(x) ? __pyNoClose(x) : x;",
     "        return x;", lambda cid: cid.startswith(_LIB) and cid.split(".")[1] in ("break", "return", "raise", "nested")),
    # ... and a generator expression's close closes its standard-library source
    ("libiter_genexp_closes", "    const r = __pyIsLibIter(it) ? __pyNoClose(it) : it; // (not closed when the genexp is)",
     "    const r = it;", lambda cid: cid.startswith(_LIB) and cid.split(".")[1] in ("any_genexpr", "all_genexpr")),
]


def controls() -> int:
    rc = 0
    only = os.environ.get("ITL_CONTROL_ONLY")
    rt = REPO / "runtime" / "src" / "runtime.js"
    for fid, old, new, cells_of in FAULTS:
        if only and fid not in only.split(","):
            continue
        env = dict(os.environ, CARGO_TARGET_DIR=os.environ.get("VESC_CONTROL_TARGET", str(REPO / "target" / "view-escape-controls")))
        orig = rt.read_bytes()
        try:
            text = orig.decode("utf-8")
            assert text.count(old) == 1, f"{fid}: anchor not unique ({text.count(old)})"
            rt.write_bytes(text.replace(old, new + " /* FAULT " + fid + " */").encode("utf-8"))
            subprocess.run(["cargo", "build", "--release", "-p", "pyths_cli"], cwd=REPO, env=env, check=True, capture_output=True)
            res = sweep(str(Path(env["CARGO_TARGET_DIR"]) / "release" / "pyths"), only=cells_of)
        finally:
            rt.write_bytes(orig)
        bad = verdict(res, full=False)
        silent = sum(1 for r in res.values() if r["verdict"] == "SILENT")
        red = len(bad) > 0
        print(f"[iter-lifetime-control] {fid}: {'RED' if red else 'NOT RED (control FAILED)'} ({len(bad)} gate failures of "
              f"{len(res)} cells, {silent} of them SILENT; {summary(res)})")
        rc |= 0 if red else 1
    return rc


def gate(binary: str | None = None) -> int:
    binary = binary or str(REPO / "target" / "release" / "pyths")
    if not Path(binary).exists():
        print(f"[iter-lifetime] RED: no binary at {binary}")
        return 1
    res = sweep(binary)
    bad = verdict(res)
    print(f"[iter-lifetime] {len(res)} cells: {summary(res)}")
    for b in bad[:40]:
        print(f"[iter-lifetime] RED {b}")
    print("[iter-lifetime] " + ("RED" if bad else "GREEN: every retained iterator continues after an early exit as in CPython"))
    return (1 if bad else 0) + controls()
