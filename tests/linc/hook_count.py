#!/usr/bin/env python3
"""The generated sweep of dict MEMBERSHIP judged by hook call count, against CPython 3.14.7.

Run by the `linc-binding` gate (`tests/linc/controls.py` calls `gate()`): GREEN on the shipped binary, then each paired
control RED. A module, not an entry point.

A cell is (a stateful hook) x (a membership or lookup operation) x (a dict representation) x (the probe key). The key
class's `__hash__` and `__eq__` append to a log while armed; the hook under test raises, or changes the dict, on its
n-th call. Every program prints the operation's result (or its exception), the hook log (CPython's call count AND
order) and the dict afterwards. CPython: `Objects/dictobject.c::dictkeys_contains` -> `PyDict_Contains` (one hash,
one lookup), `dictitems_contains` (one `PyDict_GetItemRef`, then `found == value`), the values view's
`_PySequence_IterSearch` (`item == x`), `dict_subscript` / `dict_get` / `dict_contains` (one lookup each).
Verdicts: EQUAL; REFUSED (a `LINC:` refusal, loud); PINNED (a cell whose head answer is pinned in
`hook_count_pins.json`: the same answer on main, by a mechanism outside the views, recorded as backlog); SILENT /
OTHER (the head answers something else). Gate: no SILENT / OTHER, every view-membership cell (`kin`, `knot`, `iin`,
`inot`, `vin`) EQUAL, every pin holds.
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
PINS = HERE / "hook_count_pins.json"

PRELUDE = """log = []
state = {'armed': False, 'hash': 0, 'eq': 0}
def hook(which):
    state[which] += 1
    if which == TARGET and state[which] == NTH:
        state['armed'] = False
        ACTION
        state['armed'] = True
"""
KEYCLASS = """class K:
    def __init__(self, n):
        self.n = n
    def __hash__(self):
        if state['armed']:
            log.append('h%d' % self.n)
            hook('hash')
        return 7
    def __eq__(self, o):
        if state['armed']:
            log.append('e%d' % self.n)
            hook('eq')
        return isinstance(o, K) and o.n == self.n
    def __repr__(self):
        return 'K%d' % self.n
k1, k2 = K(1), K(2)
"""
# a str subclass key over a plain-object (str-keyed literal) dict
STRCLASS = """class S(str):
    def __hash__(self):
        if state['armed']:
            log.append('h' + str.__str__(self))
            hook('hash')
        return str.__hash__(self)
    def __eq__(self, o):
        if state['armed']:
            log.append('e' + str.__str__(self))
            hook('eq')
        return str.__eq__(self, o)
k1, k2 = 'a', 'b'
"""
DICTS = {
    "map": "d = {k1: 1, k2: 2}",
    "odict": "from collections import OrderedDict\nd = OrderedDict([(k1, 1), (k2, 2)])",
    "ddict": "from collections import defaultdict\nd = defaultdict(int, [(k1, 1), (k2, 2)])",
    "counter": "from collections import Counter\nd = Counter({k1: 1, k2: 2})",
    "sub": "class D(dict):\n    pass\nd = D([(k1, 1), (k2, 2)])",
    # a subclass of the program whose methods carry the storage's JS method names: CPython's view never calls them
    "subhas": ("class D(dict):\n    def has(self, k):\n        log.append('user-has')\n        return False\n"
               "    def get(self, k, default=None):\n        log.append('user-get')\n        return 'G'\nd = D([(k1, 1), (k2, 2)])"),
    "plain": "d = {'a': 1, 'b': 2}",
    # a set: the same key authority (Objects/setobject.c::set_do_lookup restarts like compare_generic)
    "set": "d = {k1, k2}",
}
PROBES = {"first": "K(1)", "second": "K(2)", "absent": "K(3)", "same": "k2"}
PLAIN_PROBES = {"first": "S('a')", "second": "S('b')", "absent": "S('z')", "same": "S('b')"}
OPS = {
    "kin": "probe in d.keys()",
    "knot": "probe not in d.keys()",
    "iin": "(probe, 2) in d.items()",
    "inot": "(probe, 2) not in d.items()",
    "vin": "probe in d.values()",
    "din": "probe in d",
    "get": "d.get(probe)",
    "item": "d[probe]",
}
SET_OPS = {
    "sin": "probe in d",
    "snot": "probe not in d",
    "sadd": "d.add(probe)",
    "sdisc": "d.discard(probe)",
}
# the operations whose every cell must be CPython's answer (the views, and the key authority they share with sets)
VIEW_OPS = ("kin", "knot", "iin", "inot", "vin", "sin", "snot", "sadd", "sdisc")
ACTIONS = {
    "raise": "raise ValueError('hook %d' % state[which])",
    "clear": "d.clear()",
    "insert": "d[NEWKEY] = 9",
    "delete": "del d[k1]",
}
HOOKS = [("log", None, None, None)] + [
    (f"{a}@{t}{n}", t, n, a) for a in ACTIONS for t in ("hash", "eq") for n in (1, 2)]


def program(dk: str, op: str, probe: str, hook) -> str:
    hid, target, nth, action = hook
    plain = dk == "plain"
    act = "pass" if action is None else ACTIONS[action].replace("NEWKEY", "'q'" if plain else "K(9)")
    if dk == "set":
        act = {"insert": "d.add(K(9))", "delete": "d.discard(k1)"}.get(action, act)
    pre = PRELUDE.replace("TARGET", repr(target)).replace("NTH", repr(nth)).replace("ACTION", act)
    pr = (PLAIN_PROBES if plain else PROBES)[probe]
    after = ("print(r, log, sorted(str(x) for x in list(d)))\n" if dk == "set"
             else "print(r, log, sorted((str(x), v) for x, v in list(d.items())))\n")
    return (pre + (STRCLASS if plain else KEYCLASS) + DICTS[dk] + "\n"
            + f"probe = {pr}\nstate['armed'] = True\ntry:\n    r = {(SET_OPS if dk == 'set' else OPS)[op]}\nexcept Exception as e:\n"
            + "    r = type(e).__name__ + ': ' + str(e)\nstate['armed'] = False\n" + after)


# CPython 3.14.7 itself crashes (SIGSEGV) on these: an OrderedDict cleared by `__eq__` while its values iterator compares
SKIP = {f"odict.vin.{p}.clear@eq2" for p in PROBES}


def cells():
    for dk in DICTS:
        for op in (SET_OPS if dk == "set" else OPS):
            for probe in PROBES:
                for hook in HOOKS:
                    if f"{dk}.{op}.{probe}.{hook[0]}" in SKIP:
                        continue
                    yield f"{dk}.{op}.{probe}.{hook[0]}", op, program(dk, op, probe, hook)


def run(cmd, src, td, name):
    p = Path(td) / f"{name}.py"
    p.write_text(src, encoding="utf-8")
    try:
        r = run_tree(cmd + [str(p)], 60, cwd=td)
    except subprocess.TimeoutExpired:
        return "HANG", ""
    return ("OK" if r.returncode == 0 else "ERR"), (r.stdout if r.returncode == 0 else r.stdout + "\n" + r.stderr)


def _show(s, o):
    return o.strip() if s == "OK" else ("REFUSED " + refusal_key(o) if refusal_key(o) else "ERROR " + o.strip().split("\n")[-1][:160])


def classify(cid, op, src, binary, td, pins, main=None):
    name = cid.replace(".", "_").replace("@", "_")
    cs, co = run(ORACLE, src, td, "c_" + name)
    hs, ho = run([binary, "run"], src, td, "h_" + name)
    rec = {"op": op, "cpython": co.strip(), "head": _show(hs, ho)}
    if main:
        rec["main"] = _show(*run([main, "run"], src, td, "m_" + name))
    if cs != "OK":
        v = "ORACLE-ERROR"
    elif hs == "OK" and ho.strip() == co.strip():
        v = "EQUAL"
    elif cid in pins:
        v = "PINNED" if pins[cid] == rec["head"] else "PIN-CHANGED"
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
    with tempfile.TemporaryDirectory(prefix="hkc-") as td, ThreadPoolExecutor(jobs) as ex:
        for cid, rec in ex.map(lambda c: classify(*c, binary, td, pins, main), todo):
            out[cid] = rec
    return out


def verdict(res: dict, full: bool = True) -> list[str]:
    bad = []
    if (full and len(res) < sum(1 for _ in cells())) or not res:
        bad.append(f"only {len(res)} cells ran")
    for cid, r in sorted(res.items()):
        v = r["verdict"]
        wrong = v in ("SILENT", "OTHER", "ORACLE-ERROR", "PIN-CHANGED")
        wrong |= r["op"] in VIEW_OPS and v != "EQUAL"
        if wrong:
            bad.append(f"{v} {cid}: head {r['head'][:140]!r} | cpython {r['cpython'][:100]!r}")
    return bad


def summary(res: dict) -> str:
    from collections import Counter
    c = Counter(r["verdict"] for r in res.values())
    return ", ".join(f"{v}={n}" for v, n in sorted(c.items()))


def _ops(*ops):
    return lambda cid: cid.split(".")[1] in ops


# Paired controls: each plants back ONE old mechanism into the runtime the binary embeds. (id, anchor, replacement,
# the cells re-run)
_LOOKUP = """        v = __pyDictRead(recv, key);
        has = v !== __PY_DICT_MISS;"""
FAULTS = [
    # linc5's two lookups (`recv.has`, then `recv.get`): the review's blocker 2
    ("items_two_lookups", _LOOKUP, "        has = recv.has(key);\n        if (has && name === \"items\") v = recv.get(key);",
     _ops("iin", "inot")),
    # one lookup, but through the receiver's own methods (a subclass's `has` / `get` answer)
    ("lookup_by_dispatch", _LOOKUP,
     "        has = recv.has(key);\n        v = has ? Map.prototype.get.call(recv, __pyKeyAt(key, __PY_AS_KEY)) : undefined;",
     lambda cid: cid.startswith(("subhas.", "map.")) and cid.split(".")[1] in ("kin", "iin")),
    # the storage lookup resolves the slot twice (a second hash of the probe)
    ("lookup_slot_twice", "        const v = super.get(s);\n        return v !== undefined || super.has(s) ? v : __PY_DICT_MISS;",
     "        const v = this.get(k);\n        return v !== undefined || this.has(k) ? v : __PY_DICT_MISS;",
     _ops("iin", "kin")),
    # the probe search does not restart when a comparison changed the table (compare_generic's DKIX_KEY_CHANGED)
    ("slot_no_restart", "if (idx.dk !== dk || !__pySameKey(__pyDictSlotKey(self, idx, ix), o)) continue start;",
     "if (false) continue start;",
     lambda cid: cid.startswith(("map.", "set.")) and ("clear@eq" in cid or "delete@eq" in cid)),
    # the index read before the probe is hashed (a `__hash__` that clears the dict is not seen)
    ("slot_index_before_hash", "    const h = pyHash(k);\n    const idx = __pyHashIdx.get(self) ?? __pyIdxBuild(self, isMap);\n    return isMap ?",
     "    const idx0 = __pyHashIdx.get(self), s0 = idx0 === undefined ? undefined : { ...idx0, tab: idx0.tab?.slice(), ek: idx0.ek?.slice(), eh: idx0.eh?.slice(), tk: idx0.tk?.slice(), th: idx0.th?.slice() };\n    const h = pyHash(k);\n"
     "    if (s0 !== undefined) Object.assign(idx0, s0);\n"
     "    const idx = __pyHashIdx.get(self) ?? __pyIdxBuild(self, isMap);\n    return isMap ?",
     lambda cid: cid.startswith(("map.", "set.")) and "clear@hash1" in cid),
    # an insertion hashes the key a second time for the index (insertdict hashes once)
    ("store_hash_twice", "    const h = pyHash(k);\n    if (__pyHashIdx.get(self) === undefined) __pyIdxBuild(self, isMap);\n    if (isMap) __pyDictInsertdict",
     "    const h = pyHash(k); pyHash(k);\n    if (__pyHashIdx.get(self) === undefined) __pyIdxBuild(self, isMap);\n    if (isMap) __pyDictInsertdict",
     lambda cid: cid.startswith(("ddict.item.", "set.sadd."))),
    # set_add_entry's found-before-mutation-check order dropped (the key is added back)
    ("set_add_restarts", "                        if (cmp) return; // found_active, BEFORE the mutation check\n"
     "                        // table != so->table || entry->key != startkey: restart; else the probe goes on in so->table\n"
     "                        if (idx.dk !== dk || !__pySameKey(__pySetSlotKey(self, idx.tk, i), o)) continue restart;\n",
     "                        // table != so->table || entry->key != startkey: restart; else the probe goes on in so->table\n"
     "                        if (idx.dk !== dk || !__pySameKey(__pySetSlotKey(self, idx.tk, i), o)) continue restart;\n"
     "                        if (cmp) return;\n", _ops("sadd")),
    # the OrderedDict view iterator reads the value from the entry iterator (no per-step lookup)
    ("odict_iter_no_lookup", "                if (__pyDictRead(d, k) === __PY_DICT_MISS) { __pyFnCall(__pyExcHost(this._done), this); throw new KeyError(k); }\n                // ...",
     "                if (false) { __pyFnCall(__pyExcHost(this._done), this); throw new KeyError(k); }\n                // ...", lambda cid: cid.startswith("odict.vin.")),
    # the OrderedDict iterator's end decided before the state check from the start size (odictiter_nextkey order)
    ("odict_end_by_count", "                this.odEnd = __PY_MAP_SIZE.call(d) === this.n && d.__pydel === this.del ? i + 1 >= this.n",
     "                this.odEnd = true ? i + 1 >= this.n", lambda cid: cid.startswith("odict.vin.")),
]


def controls() -> int:
    rc = 0
    only = os.environ.get("HKC_CONTROL_ONLY")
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
        print(f"[hook-count-control] {fid}: {'RED' if red else 'NOT RED (control FAILED)'} ({len(bad)} gate failures of "
              f"{len(res)} cells, {silent} of them SILENT; {summary(res)})")
        rc |= 0 if red else 1
    return rc


def gate(binary: str | None = None) -> int:
    binary = binary or str(REPO / "target" / "release" / "pyths")
    if not Path(binary).exists():
        print(f"[hook-count] RED: no binary at {binary}")
        return 1
    res = sweep(binary)
    bad = verdict(res)
    print(f"[hook-count] {len(res)} cells: {summary(res)}")
    for b in bad[:40]:
        print(f"[hook-count] RED {b}")
    print("[hook-count] " + ("RED" if bad else "GREEN: every membership reads the dict with CPython's hook calls"))
    return (1 if bad else 0) + controls()
