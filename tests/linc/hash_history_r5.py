#!/usr/bin/env python3
"""Generated STATEFUL histories of dict / set / frozenset / view operations, judged by the exact sequence of
`__hash__` / `__eq__` calls, against CPython 3.14.7 (the oracle), the head binary and the main binary.

    python3.14 tests/linc/hash_history_r5.py --head BIN --main BIN [--n N] [--out FILE] [--jobs J]

A program is one container kind, a seed and a history of L operations drawn from the kind's alphabet (insert,
delete, re-insert, clear, pop, popitem, update, setdefault, get, membership, views, frozenset construction, ...)
over a key catalogue mixing primitive keys (`1`, `True`, `1.0`, `2**61` -- all hash 1 -- `9` -- the same first slot
of an 8-slot table -- `-7`) with protocol keys of colliding hashes: `K(n)` (hash 1, equal by `n`), `KI(n)` (hash
1, also equal to the int `n`), `KM(n)` (hash -7: the unsigned perturbation), each built FRESH at the operation (an
equal-but-distinct key) or taken from a pool of kept objects (identity), and the canonical form's edge values (one
NaN object, `-0.0`, `0`, `0.0`). Every hook call appends to a log; a
per-program SCHEDULE attaches an action to the n-th hook call: raise, mutate the same container (insert / delete /
clear), or run an operation on ANOTHER container (a nested dict / set operation that runs its own hooks). Every
step prints its result (or exception type and message) and the hook calls it made, in order; the program ends with
the container's contents. CPython decides each step in `Objects/dictobject.c` / `Objects/setobject.c`.

A row's verdict against CPython: EQUAL, REFUSED (a keyed refusal, or a caught loud refusal whose message is the first
difference: counted, never a pass), DIFF. The summary counts
wrong-vs-CPython for the head and for main, and `main-correct lost` (main EQUAL, head not).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from view_escape import run_tree, refusal_key  # noqa: E402

ORACLE = os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14").split()

PRELUDE = '''log = []
st = {'n': 0, 'armed': False}
SCHED = SCHEDULE
c = None
o = None
class K:
    def __init__(self, n):
        self.n = n
    def __repr__(self):
        return type(self).__name__ + str(self.n)
    def _hook(self, what):
        if not st['armed']:
            return
        st['n'] += 1
        log.append(what + repr(self))
        act = SCHED.get(st['n'])
        if act is not None:
            act_run(act)
    def __hash__(self):
        self._hook('h')
        return 1
    def __eq__(self, other):
        self._hook('e')
        return isinstance(other, K) and other.n == self.n
class KI(K):
    def __eq__(self, other):
        self._hook('e')
        if type(other) is int or type(other) is bool or type(other) is float:
            return other == self.n
        return isinstance(other, K) and other.n == self.n
    def __hash__(self):
        self._hook('h')
        return 1
class KM(K):
    def __hash__(self):
        self._hook('h')
        return -7
def act_run(a):
    st['armed'] = False
    try:
        if a == 'raise':
            raise ValueError('hook raised at call %d' % st['n'])
        if a == 'clear':
            if type(c) is not frozenset:
                c.clear()
        elif a == 'ins':
            if type(c) is dict:
                c[K(7)] = 70
            elif type(c) is set:
                c.add(K(7))
        elif a == 'del':
            if type(c) is dict:
                if len(c):
                    del c[next(iter(c))]
            elif type(c) is set:
                c.discard(1)
                c.discard(K(1))
        elif a == 'other':
            st['armed'] = True
            if type(o) is dict:
                o[K(5)] = 50
            else:
                o.add(K(5))
        elif a == 'other_del':
            st['armed'] = True
            o.discard(K(6)) if type(o) is set else o.pop(K(6), None)
    finally:
        st['armed'] = True
POOL = [K(1), K(2), KI(1), KM(1), K(3)]
NAN = float('nan')
def show(x):
    return sorted(repr(e) for e in x)
'''

# key catalogue: id -> source expression (fresh each time it is evaluated)
KEYS = {
    "1": "1", "T": "True", "F1": "1.0", "B61": "2**61", "9": "9", "N7": "-7", "2": "2",
    "K1": "K(1)", "K2": "K(2)", "K3": "K(3)", "K4": "K(4)", "KI1": "KI(1)", "KI2": "KI(2)", "KM1": "KM(1)",
    "P0": "POOL[0]", "P1": "POOL[1]", "P2": "POOL[2]", "P3": "POOL[3]", "P4": "POOL[4]",
    # the edge values of the key canonical form: one NaN object (CPython: found by identity), the zeros (hash 0)
    "NAN": "NAN", "MZ": "-0.0", "Z": "0", "FZ": "0.0",
}
KEY_IDS = list(KEYS)


def _dict_ops(k: str) -> list[str]:
    return [
        f"c[{k}] = 30\nr = None", f"del c[{k}]\nr = None", f"r = c.pop({k})", f"r = c.pop({k}, 'dflt')",
        f"r = c.get({k})", f"r = {k} in c", f"r = c[{k}]", f"r = c.setdefault({k}, 40)",
        f"c.update([({k}, 41)])\nr = None", f"r = {k} in c.keys()", f"r = ({k}, 30) in c.items()",
        f"c.update({{{k}: 42}})\nr = None", f"c |= {{{k}: 43}}\nr = None",
    ]


def _set_ops(k: str) -> list[str]:
    return [
        f"c.add({k})\nr = None", f"c.discard({k})\nr = None", f"c.remove({k})\nr = None", f"r = {k} in c",
        f"c.update([{k}])\nr = None", f"c |= {{{k}}}\nr = None", f"c.update({{{k}, 2}})\nr = None",
        f"r = len(c | {{{k}}})",
    ]


NOKEY = {
    "dict": ["r = c.popitem()", "c.clear()\nr = None", "r = len(c)", "r = sorted(repr(x) for x in c.values())",
             "c = c.copy()\nr = len(c)", "c = dict(c)\nr = len(c)", "c = {**c}\nr = len(c)", "c.update(o)\nr = len(c)",
             "r = len(set(c))"],
    "set": ["r = c.pop()", "c.clear()\nr = None", "r = len(c)", "c = c.copy()\nr = len(c)", "c = set(c)\nr = len(c)",
            "c.update(o)\nr = len(c)", "c = c | o\nr = len(c)"],
}
STARTS = {
    "dict": ["c = {}", "c = {1: 10, K(2): 20}", "c = {K(1): 1, K(2): 2, K(3): 3}", "c = {9: 0, 1: 1, KM(2): 2}"],
    "set": ["c = set()", "c = {1, K(2)}", "c = {K(1), K(2), K(3)}", "c = set([9, 1, KM(2)])"],
}
OTHERS = {"dict": "o = {K(5): 0, K(6): 1}", "set": "o = {K(5), K(6)}"}
ACTIONS = ["raise", "clear", "ins", "del", "other", "other_del"]
# the final probes (frozenset: the container is converted first; views: through the view)
FINAL = ["K1", "K2", "1", "KI1", "B61", "9", "KM1", "N7", "P0", "P2", "NAN", "Z"]


def _step(label: str, stmt: str) -> str:
    body = "\n".join("    " + ln for ln in stmt.split("\n"))
    return (f"n0 = len(log)\ntry:\n{body}\nexcept Exception as e:\n    r = type(e).__name__ + ': ' + str(e)\n"
            f"print({label!r}, r, log[n0:])\n")


def program(kind: str, seed: int) -> str:
    rng = random.Random(f"{kind}:{seed}")
    base = "dict" if kind in ("dict", "dictview") else "set"
    sched = {}
    if kind == "setfill":
        # set_add_entry's freeslot refilled DURING the search: one or two deletions leave dummies; the next `add`
        # meets a dummy (its freeslot), then a comparison whose hook adds a key of the same hash to the SAME set,
        # which takes that dummy; CPython's `freeslot->hash != -1` restarts the search (the hook's call number is
        # drawn around the add's first comparisons)
        sched[rng.randint(3, 7)] = "ins"
    elif rng.random() < 0.7:
        for _ in range(rng.randint(1, 3)):
            sched[rng.randint(1, 14)] = rng.choice(ACTIONS)
    src = PRELUDE.replace("SCHEDULE", repr(dict(sorted(sched.items()))))
    src += ("c = {K(1), K(2), K(3)}" if kind == "setfill" else rng.choice(STARTS[base])) + "\n" + OTHERS[base] + "\n"
    if kind == "frozenset" and rng.random() < 0.5:
        src += "c = set(frozenset(c))\n"
    src += "st['armed'] = True\n"
    length = rng.randint(3, 9)
    if kind == "setfill":
        for j, kid in enumerate(rng.sample(["K1", "K2", "K3"], rng.randint(1, 2))):
            src += _step(f"del{j}", f"c.discard({KEYS[kid]})\nr = None")
        src += _step("fill", f"c.add({KEYS[rng.choice(['K4', 'KI2', '2', 'P4'])]})\nr = None")
    # bias: two or more deletions followed by insertions
    for i in range(length):
        if rng.random() < 0.8:
            k = KEYS[rng.choice(KEY_IDS)]
            ops = _dict_ops(k) if base == "dict" else _set_ops(k)
            if i < length // 2 and rng.random() < 0.5:
                op = ops[1]  # a deletion early
            elif i >= length // 2 and rng.random() < 0.4:
                op = ops[0]  # an insertion late
            else:
                op = rng.choice(ops)
        else:
            op = rng.choice(NOKEY[base])
        src += _step(f"op{i}", op)
    if kind == "frozenset":
        src += _step("frozen", "c = frozenset(c)\nr = len(c)")
    if kind == "dictview":
        src += _step("view", "r = len(c.keys())")
    for kid in FINAL:
        k = KEYS[kid]
        if kind == "dictview":
            src += _step(f"in-keys {kid}", f"r = {k} in c.keys()")
            src += _step(f"set-of-keys {kid}", f"r = {k} in set(c.keys())")
        else:
            src += _step(f"in {kid}", f"r = {k} in c")
        if base == "dict":
            src += _step(f"get {kid}", f"r = c.get({k})")
    src += "st['armed'] = False\n"
    src += ("print(sorted((repr(k), v) for k, v in c.items()), len(c))\n" if base == "dict"
            else "print(type(c).__name__, show(c), len(c))\n")
    return src


KINDS = ("dict", "set", "frozenset", "dictview", "setfill")


def cells(n: int):
    for kind in KINDS:
        for seed in range(n):
            yield f"{kind}.{seed}", kind, program(kind, seed)


def _run(cmd, src, td, name):
    p = Path(td) / f"{name}.py"
    p.write_text(src, encoding="utf-8")
    try:
        r = run_tree(cmd + [str(p)], 120, cwd=td)
    except Exception as e:  # (a timeout)
        return "HANG", str(e)
    return ("OK" if r.returncode == 0 else "ERR"), (r.stdout if r.returncode == 0 else r.stdout + "\n" + r.stderr)


def _verdict(cs, co, s, out):
    if cs != "OK":
        return "ORACLE-ERROR"
    if s == "OK" and out.strip() == co.strip():
        return "EQUAL"
    if s == "ERR" and refusal_key(out):
        return "REFUSED"
    # a loud refusal the program caught and printed (the first line that differs carries the runtime's own
    # `PythScribe:` refusal message): counted as refused, never a pass
    if s == "OK":
        first = next((h for c, h in zip(co.splitlines(), out.splitlines()) if c != h), "")
        if "PythScribe:" in first or "LINC:" in first:
            return "REFUSED"
    return "DIFF"


def classify(cid, kind, src, head, main, td):
    name = cid.replace(".", "_")
    cs, co = _run(ORACLE, src, td, "c_" + name)
    hs, ho = _run([head, "run"], src, td, "h_" + name)
    rec = {"kind": kind, "head": _verdict(cs, co, hs, ho)}
    if main:
        ms, mo = _run([main, "run"], src, td, "m_" + name)
        rec["main"] = _verdict(cs, co, ms, mo)
    if rec["head"] != "EQUAL":
        rec["cpython_tail"] = co.strip()[-400:]
        rec["head_tail"] = ho.strip()[-400:]
    return cid, rec


def sweep(head: str, main: str | None, n: int, jobs: int) -> dict:
    out = {}
    with tempfile.TemporaryDirectory(prefix="hh5-") as td, ThreadPoolExecutor(jobs) as ex:
        for cid, rec in ex.map(lambda c: classify(*c, head, main, td), list(cells(n))):
            out[cid] = rec
    return out


def uses_nan(cid: str) -> bool:
    """Does the row's history use the NaN key? CPython hashes a NaN by its object identity (its address: the
    `float.__hash__` of a NaN is `object.__hash__`), so the NaN's slot, and with it the probe order of the other keys
    and `set.pop()`, depends on an address (not reproducible across interpreters, and not always across CPython runs);
    the runtime's NaN has no identity (docs/known-limitations.md D9)."""
    kind, seed = cid.split(".")
    src = program(kind, int(seed))
    return "NAN" in src[src.index("st['armed'] = True"):]


def summary(res: dict) -> dict:
    rows = len(res)
    # (a head DIFF on a NaN row is counted as D9-ORDER, reported beside the wrong count, never as a pass)
    res = {cid: (dict(r, head="D9-ORDER") if r["head"] == "DIFF" and uses_nan(cid) else r) for cid, r in res.items()}
    head = Counter(r["head"] for r in res.values())
    main = Counter(r.get("main") for r in res.values())
    lost = sorted(cid for cid, r in res.items() if r.get("main") == "EQUAL" and r["head"] != "EQUAL")
    return {"rows": rows, "head": dict(head), "main": dict(main), "head_d9_order": head.get("D9-ORDER", 0),
            "head_wrong": head.get("DIFF", 0), "head_refused": head.get("REFUSED", 0),
            "main_wrong": main.get("DIFF", 0), "main_refused": main.get("REFUSED", 0),
            "oracle_errors": head.get("ORACLE-ERROR", 0), "main_correct_lost": len(lost), "lost": lost}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--head", required=True)
    ap.add_argument("--main")
    ap.add_argument("--n", type=int, default=150)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    res = sweep(os.path.abspath(a.head), os.path.abspath(a.main) if a.main else None, a.n, a.jobs)
    s = summary(res)
    if a.out:
        Path(a.out).write_text(json.dumps({"summary": s, "rows": res}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[hash-history-r5] rows {s['rows']} | head wrong {s['head_wrong']} refused {s['head_refused']} "
          f"D9-order {s['head_d9_order']} | main wrong {s['main_wrong']} refused {s['main_refused']} | main-correct lost {s['main_correct_lost']} | "
          f"oracle errors {s['oracle_errors']}")
    return 0 if s["head_wrong"] == 0 and s["main_correct_lost"] == 0 and s["oracle_errors"] == 0 and s["rows"] else 1


if __name__ == "__main__":
    sys.exit(main())


# ---- mutants: each plants ONE change of a ported line (several anchors when the mechanism needs them) into the runtime
# the binary embeds, rebuilds, and re-runs the rows of the kinds it belongs to; each must turn a row RED.
# (id, [(anchor, replacement), ...], kinds, the function)
_SET, _DICT = ("set", "frozenset", "setfill"), ("dict", "dictview")
FAULTS = [
    ("set_first_dummy", [("                    freeslot = i; // every dummy the probe meets: the LAST one is used",
                          "                    if (freeslot < 0) freeslot = i;")], _SET, "__pySetAddEntry"),
    ("set_freeslot_no_recheck", [("            if (tk[freeslot] !== __PY_SET_DUMMY) continue restart; // freeslot->hash != -1: a comparison filled it\n", "")],
     _SET, "__pySetAddEntry"),
    # (`set_add_check_before_found`, the mutation check moved before found_active: judged by the rows that reach it,
    # tests/linc/replacement_history.py FAULTS, since the restart compares the key pointer: these histories never
    # answer True from a comparison whose slot changed)
    # (`set_resize_used2`: judged by tests/linc/replacement_history.py FAULTS on its set.pop() rows, whose order is
    # the grown table's: these histories no longer reach a table size that changes an answer)
    # round four's mechanism: a found-entry FLAG shared by every operation (a nested set add sets it, the outer dict
    # insertion reads it)
    ("shared_found_register", [("                        if (cmp) return; // found_active, BEFORE the mutation check",
                                "                        if (cmp) { globalThis.__plantActive = true; return; }"),
                               ("    const st = __pyDictLookup(self, k, c, h, proto, idx, true);\n    if (st !== __PY_KEY_ABSENT) {\n        Map.prototype.set.call(self, st, v);",
                                "    const st = __pyDictLookup(self, k, c, h, proto, idx, true);\n    if (globalThis.__plantActive === true) { globalThis.__plantActive = false; return; }\n"
                                "    if (st !== __PY_KEY_ABSENT) {\n        Map.prototype.set.call(self, st, v);")], _DICT, "__pyDictInsertdict"),
    ("set_lookkey_found_before_check", [("                        const cmp = pyBool(pyEq(o, k));\n                        if (!frozenset) {",
                                         "                        const cmp = pyBool(pyEq(o, k));\n                        if (cmp) return st;\n"
                                         "                        if (!frozenset) {")],
     _SET, "__pySetLookkey"),
    ("set_lookkey_no_linear", [("            let probes = i + 9 <= mask ? 9 : 0; // LINEAR_PROBES", "            let probes = 0;")], _SET, "__pySetLookkey"),
    ("dict_no_restart", [("if (idx.dk !== dk || !__pySameKey(__pyDictSlotKey(self, idx, ix), o)) continue start;",
                          "if (false) continue start;")],
     _DICT, "__pyDictLookup"),
    ("dict_dummy_ends_probe", [("            } else if (ix === __PY_IX_EMPTY) {\n                return key ? __PY_KEY_ABSENT : -1; // DKIX_EMPTY",
                                "            } else {\n                return key ? __PY_KEY_ABSENT : -1; // DKIX_EMPTY")], _DICT, "__pyDictLookup"),
    ("eq_code_stored_proto", [("    return proto || __pyIsProtoKey(o);", "    return proto;")], _SET + _DICT, "__pyKeyEqCode"),
    ("setdefault_two_lookups", [("        const st = __pyDictLookup(this, k, c, h, proto, null, true);\n        if (st !== __PY_KEY_ABSENT) return super.get(st);",
                                 "        __pyDictLookup(this, k, c, h, proto, null, true);\n        const st = __pyDictLookup(this, k, c, h, proto, null, true);\n        if (st !== __PY_KEY_ABSENT) return super.get(st);")],
     _DICT, "PyDict[pyths.dict.setdefault]"),
    ("set_merge_rehash", [("    if (isSet) __pySetMerge(self, other); else __pySetUpdateDict(self, other);",
                           "    if (isSet) return false; else __pySetUpdateDict(self, other);")],
     _SET, "__pySetUpdateInternal / __pySetMerge"),
    # (`set_merge_no_resize`: judged by tests/linc/replacement_history.py FAULTS on its set.pop() rows after `|=`)
    ("set_update_dict_rehash", [("    if (isSet) __pySetMerge(self, other); else __pySetUpdateDict(self, other);",
                                 "    if (isSet) __pySetMerge(self, other); else return false;")], _DICT, "__pySetUpdateInternal / __pySetUpdateDict"),
    ("dict_merge_rehash", [("            if (obj instanceof PyDict && __pyIsTableDict(o, obj)) {", "            if (false) {")], _DICT, "pyUpdate (dict) / __pyDictDictMerge"),
    ("dict_copy_no_clone", [("    if (o.used >= Math.floor((o.ek.length * 2) / 3)) {", "    if (false) {")], _DICT, "__pyDictCopyPort"),
    ("dict_merge_no_clone", [("        if (o.used === o.ek.length && (o.mask === 7 || __pyUsable((o.mask + 1) >> 1) < o.used)) {", "        if (false) {")],
     _DICT, "__pyDictDictMerge"),
]


def _run_kind_rows(binary: str, kinds, n: int, cache: dict, jobs: int = 4) -> dict:
    """{cid: verdict} of the mutant binary over the rows of `kinds` (CPython's outputs cached across mutants)."""
    todo = [c for c in cells(n) if c[1] in kinds]
    out = {}
    with tempfile.TemporaryDirectory(prefix="hh5m-") as td, ThreadPoolExecutor(jobs) as ex:
        def one(c):
            cid, kind, src = c
            name = cid.replace(".", "_")
            if cid not in cache:
                cache[cid] = _run(ORACLE, src, td, "c_" + name)
            cs, co = cache[cid]
            hs, ho = _run([binary, "run"], src, td, "h_" + name)
            return cid, _verdict(cs, co, hs, ho)
        for cid, v in ex.map(one, todo):
            out[cid] = v
    return out


def controls(n: int = 60, only=None) -> dict:
    """Each mutant built and run; {id: {function, kinds, rows, red, first}}."""
    import subprocess as sp
    rt = HERE.parents[1] / "runtime" / "src" / "runtime.js"
    tgt = os.environ.get("LINC8_MUTANT_TARGET", str(HERE.parents[1] / "target" / "linc8-mutants"))
    cache, res = {}, {}
    for fid, pairs, kinds, fn in FAULTS:
        if only and fid not in only:
            continue
        orig = rt.read_bytes()
        try:
            text = orig.decode("utf-8")
            for old, new in pairs:
                assert text.count(old) == 1, f"{fid}: anchor not unique ({text.count(old)}): {old[:60]!r}"
                text = text.replace(old, new, 1)
            rt.write_bytes(text.encode("utf-8"))
            sp.run(["cargo", "build", "--release", "-p", "pyths_cli"], cwd=HERE.parents[1], check=True, capture_output=True,
                   env=dict(os.environ, CARGO_TARGET_DIR=tgt))
        finally:
            rt.write_bytes(orig)
        v = _run_kind_rows(str(Path(tgt) / "release" / "pyths"), kinds, n, cache)
        red = sorted(c for c, x in v.items() if x not in ("EQUAL", "REFUSED"))
        line = orig.decode("utf-8")[:orig.decode("utf-8").index(pairs[0][0])].count("\n") + 1
        res[fid] = {"function": fn, "kinds": list(kinds), "line": line, "rows": len(v), "red": len(red), "first": red[:3]}
        print(f"[hash-history-r5-mutant] {fid}: {'RED' if red else 'SURVIVED'} ({len(red)} of {len(v)} rows)", flush=True)
    return res


def gate(binary: str | None = None, n: int = 150, mutant_n: int = 40) -> int:
    """The `linc-binding` gate's run: every row EQUAL (or a counted refusal) on the shipped binary, then every mutant
    RED on its rows."""
    binary = binary or str(HERE.parents[1] / "target" / "release" / "pyths")
    res = sweep(binary, None, n, 4)
    s = summary(res)
    print(f"[hash-history-r5] rows {s['rows']} | head wrong {s['head_wrong']} refused {s['head_refused']} | "
          f"oracle errors {s['oracle_errors']}")
    bad = 1 if (s["head_wrong"] or s["oracle_errors"] or not s["rows"]) else 0
    for cid, r in sorted(res.items()):
        if r["head"] not in ("EQUAL", "REFUSED") and not uses_nan(cid):
            print(f"[hash-history-r5] RED {cid}: {r['head']}")
    m = controls(mutant_n)
    survived = [k for k, v in m.items() if not v["red"]]
    print(f"[hash-history-r5] mutants: {len(m) - len(survived)} of {len(m)} RED" + (f"; SURVIVED {survived}" if survived else ""))
    return bad + (1 if survived else 0)
