#!/usr/bin/env python3
"""The generated sweep of hash-index HISTORIES judged by hook call count, against CPython 3.14.7.

Run by the `linc-binding` gate (`tests/linc/controls.py` calls `gate()`): GREEN on the shipped binary, then each paired
control RED. A module, not an entry point.

A cell is (a container) x (a hook mode) x (a history of two operations) and ends with the same colliding lookups. The
first family pairs every operation on the first six keys; the second starts with an operation that grows the table
past a resize, inserts a key of another hash into the probe's first slot, or a key of a negative hash, then any
operation on any key. The
keys mix the primitive int `1` (and `True`, which equals it) with protocol keys of the SAME hash: `K(n)` (equal by
`n`) and `KI(n)` (also equal to the int `n`), whose `__hash__` / `__eq__` append to a log while armed; `2` is a
primitive key of another hash. The container starts as `{1, K(2)}` (a dict: `{1: 10, K(2): 20}`), so a protocol key
already shares its bucket with a primitive one. Every operation prints its result (or exception) and the hook calls
it made, in order; the lookups (`in`, `.get`, `[]` for a dict) print the same, then the contents. CPython decides
each step in `Objects/dictobject.c` (`insertdict`, `delitem_common`, `_PyDict_Pop_KnownHash`, `dict_popitem_impl`,
`PyDict_Clear`, `_Py_dict_lookup` / `do_lookup` / `compare_generic`: active entries only) and
`Objects/setobject.c` (`set_add_entry`, `set_discard_entry`, `set_pop`, `set_clear_internal`, `set_lookkey`); a
frozenset is built from the set the history left (`make_new_set` -> `set_update_internal`).
Hook modes: `log` (every call logged) and `raise@eq2` (the second `__eq__` call raises: a hook that runs once more
than CPython's is loud). Verdicts: EQUAL; SILENT / OTHER (the head answers something else). Gate: every cell EQUAL.
"""
from __future__ import annotations

import itertools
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

PRELUDE = """log = []
st = {'armed': False, 'eq': 0, 'raise_at': RAISE_AT}
class K:
    def __init__(self, n):
        self.n = n
    def __hash__(self):
        if st['armed']:
            log.append('h' + repr(self))
        return 1
    def _eq(self):
        if st['armed']:
            log.append('e' + repr(self))
            st['eq'] += 1
            if st['eq'] == st['raise_at']:
                raise ValueError('eq call %d' % st['eq'])
    def __eq__(self, o):
        self._eq()
        return isinstance(o, K) and o.n == self.n
    def __repr__(self):
        return 'K%d' % self.n
class KM(K):
    def __hash__(self):
        if st['armed']:
            log.append('h' + repr(self))
        return -7
    def __repr__(self):
        return 'KM%d' % self.n
class KI(K):
    def __eq__(self, o):
        self._eq()
        if type(o) is int or type(o) is bool:
            return o == self.n
        return isinstance(o, K) and o.n == self.n
    __hash__ = K.__hash__
    def __repr__(self):
        return 'KI%d' % self.n
def show(c):
    return sorted(repr(x) for x in c)
"""
# the keys an operation names (each built fresh at the operation: a probe equal to, never identical with, a stored key)
KEYS = {"1": "1", "T": "True", "K1": "K(1)", "K2": "K(2)", "KI1": "KI(1)", "2": "2"}
# ... and the second family's: `9` (hash 9: the same first slot as hash 1 in an 8-slot table, never compared with it),
# `KM1` (a protocol key of a NEGATIVE hash, -7: the unsigned perturbation) and `-7` (the primitive of that hash)
EXTRA = {"9": "9", "M1": "KM(1)", "N7": "-7"}
START = {"dict": "c = {1: 10, K(2): 20}", "set": "c = {1, K(2)}", "frozenset": "c = {1, K(2)}"}


def _ops(kind: str, keys=KEYS) -> dict[str, str]:
    """op id -> the statement (its value, when it has one, in `r`)."""
    ops = {}
    for kid, k in keys.items():
        if kind == "dict":
            ops[f"ins{kid}"] = f"c[{k}] = 30\nr = None"
            ops[f"del{kid}"] = f"del c[{k}]\nr = None"
            ops[f"pop{kid}"] = f"r = c.pop({k})"
        else:
            ops[f"ins{kid}"] = f"c.add({k})\nr = None"
            ops[f"del{kid}"] = f"c.discard({k})\nr = None"
            ops[f"pop{kid}"] = f"c.remove({k})\nr = None"
    ops["entry"] = "r = c.popitem()" if kind == "dict" else "r = c.pop()"
    ops["clear"] = "c.clear()\nr = None"
    if keys is not KEYS:
        # seven protocol keys of hash 1 at once: the table resizes (dictresize / set_table_resize) mid-way
        ops["grow"] = ("for j in range(3, 10):\n    c[K(j)] = j\nr = len(c)" if kind == "dict"
                       else "for j in range(3, 10):\n    c.add(K(j))\nr = len(c)")
    return ops


ALL_KEYS = {**KEYS, **EXTRA}
# the second family's first operation: each changes the table in a way the first family's never does
PREFIX = ("grow", "ins9", "insM1", "insN7")


def _step(label: str, stmt: str) -> str:
    body = "\n".join("    " + ln for ln in stmt.split("\n"))
    return (f"n0 = len(log)\ntry:\n{body}\nexcept Exception as e:\n    r = type(e).__name__ + ': ' + str(e)\n"
            f"print({label!r}, r, log[n0:])\n")


def program(kind: str, mode: str, hist: tuple[str, ...]) -> str:
    ops = _ops(kind, ALL_KEYS)
    src = PRELUDE.replace("RAISE_AT", "2" if mode == "raise@eq2" else "0") + START[kind] + "\nst['armed'] = True\n"
    for i, op in enumerate(hist):
        src += _step(f"op{i} {op}", ops[op])
    if kind == "frozenset":
        src += _step("frozen", "c = frozenset(c)\nr = len(c)")
    for kid in ("K1", "K2", "1", "KI1", "2", "9", "M1", "N7"):
        k = ALL_KEYS[kid]
        src += _step(f"in {kid}", f"r = {k} in c")
        if kind == "dict":
            src += _step(f"get {kid}", f"r = c.get({k})")
            src += _step(f"item {kid}", f"r = c[{k}]")
    src += "st['armed'] = False\n"
    src += ("print(sorted((repr(k), v) for k, v in c.items()), len(c))\n" if kind == "dict"
            else "print(type(c).__name__, show(c), len(c))\n")
    return src


# (the histories: every ordered pair of operations; the raise mode over the dict and the set)
def cells():
    for kind in ("dict", "set", "frozenset"):
        alphabet = list(_ops(kind))
        for mode in ("log", "raise@eq2"):
            if mode == "raise@eq2" and kind == "frozenset":
                continue
            for hist in itertools.product(alphabet, repeat=2):
                yield f"{kind}.{mode}.{'+'.join(hist)}", kind, program(kind, mode, hist)
            for hist in itertools.product(PREFIX, list(_ops(kind, ALL_KEYS))):
                yield f"{kind}.{mode}.{'+'.join(hist)}", kind, program(kind, mode, hist)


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


def classify(cid, kind, src, binary, td, main=None):
    name = cid.replace(".", "_").replace("@", "_").replace("+", "_")
    cs, co = run(ORACLE, src, td, "c_" + name)
    hs, ho = run([binary, "run"], src, td, "h_" + name)
    rec = {"kind": kind, "cpython": co.strip(), "head": _show(hs, ho)}
    if main:
        rec["main"] = _show(*run([main, "run"], src, td, "m_" + name))
    if cs != "OK":
        v = "ORACLE-ERROR"
    elif hs == "OK" and ho.strip() == co.strip():
        v = "EQUAL"
    elif hs == "ERR" and refusal_key(ho):
        v = "REFUSED"
    else:
        v = "SILENT" if hs == "OK" else "OTHER"
    rec["verdict"] = v
    return cid, rec


def sweep(binary: str, jobs: int = 4, only=None, main=None) -> dict:
    todo = [c for c in cells() if only is None or only(c[0])]
    out = {}
    with tempfile.TemporaryDirectory(prefix="hhs-") as td, ThreadPoolExecutor(jobs) as ex:
        for cid, rec in ex.map(lambda c: classify(*c, binary, td, main), todo):
            out[cid] = rec
    return out


def verdict(res: dict, full: bool = True) -> list[str]:
    bad = []
    if (full and len(res) < sum(1 for _ in cells())) or not res:
        bad.append(f"only {len(res)} cells ran")
    for cid, r in sorted(res.items()):
        if r["verdict"] != "EQUAL":
            bad.append(f"{r['verdict']} {cid}: head {r['head'][-160:]!r} | cpython {r['cpython'][-120:]!r}")
    return bad


def summary(res: dict) -> str:
    from collections import Counter
    c = Counter((r["kind"], r["verdict"]) for r in res.values())
    return ", ".join(f"{k}/{v}={n}" for (k, v), n in sorted(c.items()))


def _hist(pred):
    return lambda cid: pred(cid.split(".")[0], cid.split(".", 2)[2].split("+"))


_DEL_THEN = _hist(lambda kind, h: kind in ("dict", "set") and h[0] in ("del1", "pop1", "delT", "popT"))
# Paired controls: each plants back ONE old mechanism into the runtime the binary embeds. (id, anchor, replacement,
# the cells re-run)
FAULTS = [
    # linc6's mechanism (the review's blocker 2): deleting a PRIMITIVE key leaves its index entry (the hash it was
    # unfiled by was the register's "none"), so a later colliding probe compares the deleted key again
    ("primitive_removal_keeps_entry",
     "    if (idx !== undefined && ix >= 0) { if (isMap) __pyDictIdxDel(idx, ix, last); else __pySetIdxDel(idx, ix); }",
     "    if (idx !== undefined && ix >= 0 && typeof st !== \"number\" && typeof st !== \"string\") { if (isMap) __pyDictIdxDel(idx, ix, last); else __pySetIdxDel(idx, ix); }",
     _DEL_THEN),
    # linc6's primitive fast path: a stored primitive key answers without the probe (an arm-3 key of its hash earlier
    # in the probe sequence is never compared)
    ("primitive_fast_path", "    if (!proto && __pyHashIdx.get(self) === undefined) return key ? c : __PY_KEY_NOTAB;",
     "    if (!proto && (__pyHashIdx.get(self) === undefined || (isMap ? Map : Set).prototype.has.call(self, c))) return key ? c : __PY_KEY_NOTAB;",
     _hist(lambda kind, h: "insN7" in h or "ins1" in h)),
    # find_empty_slot: a DUMMY is not reused (the re-inserted key goes after the others of its hash)
    ("dummy_not_reused", "        while (free ? tab[i] >= 0 : tab[i] !== want) { p = __pyPerturbNext(p); i = (i * 5 + p + 1) & mask; }",
     "        while (free ? tab[i] !== __PY_IX_EMPTY : tab[i] !== want) { p = __pyPerturbNext(p); i = (i * 5 + p + 1) & mask; }",
     _hist(lambda kind, h: kind == "dict" and h[0] in ("del1", "pop1", "delT", "popT"))),
    # set_add_entry: the freeslot (the last dummy the probe met) is not used
    ("set_freeslot_off", "                    freeslot = i; // every dummy the probe meets: the LAST one is used",
     "                    ;", _hist(lambda kind, h: kind == "set" and h[0] in ("del1", "pop1", "entry"))),
    # set_lookkey without its LINEAR_PROBES (the insertion keeps them: lookups miss entries)
    ("set_linear_probes_off", "            let probes = i + 9 <= mask ? 9 : 0; // LINEAR_PROBES",
     "            let probes = 0;", _hist(lambda kind, h: kind in ("set", "frozenset") and h[0] in ("grow", "ins9"))),
    # frozenset(s) built by adding each element (a hash call each) instead of set_merge
    ("frozen_merge_rehash", "        if (src != null && !__pySetUpdateInternal(this, src)) for (const v of __pySetStore(src)) this.add(v); // 609c",
     "        if (src != null) for (const v of __pySetStore(src)) this.add(v); // 609c", _hist(lambda kind, h: kind == "frozenset" and h[0] in ("ins1", "insK1", "grow"))),
    # pop_lock_held's empty check dropped (an empty dict hashes the key)
    ("pop_empty_hashes", "        if (super.size === 0) return __PY_DICT_MISS;\n        const c = typeof k",
     "        const c = typeof k", _hist(lambda kind, h: kind == "dict" and h[0] == "clear")),
    # popitem / set.pop remove by KEY (a search: the stored key's `__hash__` called again)
    ("entry_removal_by_key", "        const pf = obj[__PY_SET_POPFIRST];", "        const pf = undefined;",
     _hist(lambda kind, h: kind == "set" and "entry" in h)),
    # dict.pop looks the key up three times (has, get, delete)
    ("pop_three_lookups", "            const pp = obj[__PY_DICT_POP];", "            const pp = undefined;",
     _hist(lambda kind, h: kind == "dict" and any(x.startswith("pop") for x in h))),
]


def controls() -> int:
    rc = 0
    only = os.environ.get("HHS_CONTROL_ONLY")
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
        red = len(bad) > 0
        print(f"[hash-history-control] {fid}: {'RED' if red else 'NOT RED (control FAILED)'} ({len(bad)} gate failures "
              f"of {len(res)} cells; {summary(res)})")
        rc |= 0 if red else 1
    return rc


def gate(binary: str | None = None) -> int:
    binary = binary or str(REPO / "target" / "release" / "pyths")
    if not Path(binary).exists():
        print(f"[hash-history] RED: no binary at {binary}")
        return 1
    res = sweep(binary)
    bad = verdict(res)
    print(f"[hash-history] {len(res)} cells: {summary(res)}")
    for b in bad[:40]:
        print(f"[hash-history] RED {b}")
    print("[hash-history] " + ("RED" if bad else "GREEN: every history keeps CPython's entries and hook calls"))
    return (1 if bad else 0) + controls()
