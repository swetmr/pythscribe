#!/usr/bin/env python3
"""#543: the generated sweep of the dict-view escape refusal, against CPython 3.14.7.

Run by the `linc-binding` gate (`tests/linc/controls.py`, which calls `gate()`): the sweep on the shipped binary must
be GREEN, then each paired control (`controls()`) must turn it RED. A module, not an entry point.

A cell is (producer of the view) x (the way the program keeps or consumes it) x (view kind) x (a later mutation of
the dict). Every cell is one program run by the shipped binary (`pyths run`) and by the oracle. Verdicts:
  EQUAL    the head prints what CPython prints;
  REFUSED  the head stops with `LINC:T:dict_<kind>.*#escape` (the loud refusal of a kept view; an over-refusal of a
           program that never reads the view after a mutation is a documented loud refusal, counted);
  SILENT   the head prints something else: the failure this sweep exists to find. The gate: SILENT == 0, and every
           IN-PLACE cell of the syntactic producer `d.<m>()` must be EQUAL (no refusal where nothing escapes). A view
           made through a method VALUE (bound, `getattr`, unbound, `super()`) is refused even when consumed at once:
           the compiler cannot see its consumer (a loud over-refusal, counted per producer).
The axes come from the decision's own inputs: the view methods (`view_escape.rs` VIEWS), the consumer classes the
pre-pass names (eager / lazy builtins, eager methods, comprehensions, a user binding of a consumer name), and every
run-time producer of a view value (the bound method value, `getattr`, the unbound type method, `super()`).
"""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ORACLE = os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14").split()
HEAD_PREFIX: list[str] = []  # `--test-fault <name>` for a control run of a fault build

KINDS = ("keys", "values", "items")
# how the view is made: an expression of `d` and the method name `m`
PRODUCERS = {
    "call": "d.{m}()",
    "boundval": "(lambda f: f())(d.{m})",
    "getattr": "getattr(d, '{m}')()",
    "unbound": "dict.{m}(d)",
    "typeof": "type(d).{m}(d)",
    "super": "Sub(d).view_{m}()",
}
# how the program holds the view across the mutation (KEEP) or consumes it at once (INPLACE); `V` is the producer
KEEP = {
    "assign": "ks = V",
    "listelt": "ks = [V][0]",
    "tupleelt": "ks = (V, 1)[0]",
    "dictval": "ks = {'v': V}['v']",
    "ret": "def g():\n    return V\nks = g()",
    "ident": "def ident(x):\n    return x\nks = ident(V)",
    "lambda": "h = lambda: V\nks = h()",
    "ifexp": "ks = V if True else None",
    "orop": "ks = V or None",
    "walrus": "(ks := V)",
    "shadow_list": "def list(x):\n    return x\nks = list(V)\ndel list",
    "user_join": "class J:\n    def join(self, x):\n        return x\nks = J().join(V)",
    "attr": "class Box:\n    pass\nb = Box()\nb.v = V\nks = b.v",
    "default": "def k(x=None):\n    return x\nks = k(V)",
    "gen_kept": "ks = list(x for x in [V])[0]",
}
INPLACE = {
    "list": "ks = list(V)",
    "sorted": "ks = sorted(V, key=repr)",
    "len": "ks = [len(V)]",
    "for": "ks = []\nfor x in V:\n    ks.append(x)",
    "in": "ks = [('a' in V) or (1 in V) or (('a', 1) in V)]",
    "comp": "ks = [x for x in V]",
    "tuple_star": "ks = [*V]",
    "set_ctor": "ks = sorted(set(V), key=repr)",
    "strjoin": "ks = [', '.join(map(repr, V))]",
    "enumerate_list": "ks = list(enumerate(V))",
    "fstr": "ks = [f'{len(V)}']",
    # dictview_richcompare: set-like against a set / frozenset / list / another view / None
    "eqfresh": "ks = [len(V), {'a': 1}.keys() == {'a'}, {'a': 1}.items() == {('a', 1)}, {'a': 1}.values() == [1], "
               "{'a': 1}.keys() != {'a'}, {'a': 1}.keys() == {'a': 9}.keys(), {'a': 1}.keys() == None, {'a'} == {'a': 1}.keys()]",
}
# consumers that run the elements' `__hash__` / `__eq__` between reads of the view (dictview_richcompare, the set
# algebra): refused by key since linc5, never the copy
REFUSED_INPLACE = {
    "eq": "ks = [V == {'a'}, V != {'a'}, {'a'} == V]",
    "setand": "ks = sorted(V & {'a', 1, ('a', 1)}, key=repr)",
    "isdisjoint": "ks = [V.isdisjoint([])]",
    "viewiter": "ks = list(V.__iter__())",
}
MUTATIONS = {"add": "d['b'] = 2", "delete": "del d['a']", "clear": "d.clear()", "setval": "d['a'] = 9", "none": "pass"}
PRELUDE = "class Sub(dict):\n" + "".join(
    f"    def view_{m}(self):\n        return super().{m}()\n" for m in KINDS) + "d = {'a': 1}\n"
# The `super` producer reads a COPY (`Sub(d)`): CPython's view follows the copy, which no later statement changes.


def cells():
    for (pn, pv), m, (mode, table) in itertools.product(
            PRODUCERS.items(), KINDS, (("keep", KEEP), ("inplace", INPLACE), ("xrefused", REFUSED_INPLACE))):
        for kn, kv in table.items():
            for mn, mv in MUTATIONS.items():
                if mode == "xrefused" and m == "values" and kn in ("setand", "isdisjoint"):
                    continue  # (a values view has no set algebra)
                if mode != "keep" and mn != "add":
                    continue  # an in-place consumer has read its view before any mutation: one mutation suffices
                v = pv.format(m=m)
                body = kv.replace("V", v)
                src = PRELUDE + body + "\n" + mv + "\nprint(repr(list(ks)) if not isinstance(ks, list) else repr(ks))\n"
                yield f"{pn}.{m}.{mode}.{kn}.{mn}", mode, src
    yield from live_cells()


# ---- the dict changes WHILE the view is consumed (linc5; Objects/dictobject.c::dictiter_iternext*) -----------------
# The axes are the branches of the decision (`view_escape.rs`) and of the port (`__PyDictLiveIter`):
#   WHEN other code runs relative to the consumer's reads (in a loop body / a comprehension element or condition, in an
#   argument evaluated after the view call, in an earlier argument's `__str__`, in an element's `__hash__` / `__eq__` /
#   `__lt__` / `__bool__` / `__radd__` / `__repr__`, in a key function, after the expression for a kept lazy consumer)
#   x WHAT it does to the dict (`dictiter`'s size check: a value of an existing key, an insert, a delete, a delete and
#     an insert at the same size, `clear`, nothing)
#   x the consumer (every consumer name the decision reads)
#   x the view kind x the dict's representation (a plain-object dict below and above any small-size path, a Map-backed
#     dict, an object-keyed dict, a dict subclass, OrderedDict / defaultdict / Counter).
# A cell is EQUAL (the value, or the exception type and text) or REFUSED by key (`#escape`: the compile-time decision;
# `#mutated`: the same-size key change the port cannot state); SILENT is RED. The head runs under the runtime's
# self-check (`PYTHS_VIEW_VERIFY=1`): a plain-object dict whose keys change through a path that does not report to the
# live iterator is an internal error (OTHER: RED).
LIVE_PRE = '''
DONE = [False]
HOOK = [None]
class E:
    def __init__(self, v):
        self.v = v
    def __repr__(self):
        if HOOK[0] == 'repr':
            mut()
        return 'E%d' % self.v
    def __hash__(self):
        if HOOK[0] == 'hash':
            mut()
        return hash(self.v)
    def __eq__(self, o):
        if HOOK[0] == 'eq':
            mut()
        return isinstance(o, E) and o.v == self.v
    def __lt__(self, o):
        if HOOK[0] == 'lt':
            mut()
        return self.v < o.v
    def __bool__(self):
        if HOOK[0] == 'bool':
            mut()
        return self.v != 2
    def __radd__(self, o):
        if HOOK[0] == 'add':
            mut()
        return o + self.v
class M:
    def __str__(self):
        mut()
        return 'M'
def mk():
    mut()
    return repr
def kf(x):
    mut()
    return repr(x)
def mutlist():
    mut()
    return [7, 8, 9, 10, 11]
def pair(a, b):
    return (a, b)
'''
# name -> (how the dict is built, the first key, the last key, a new key): every value is an `E`
LIVE_SHAPES = {
    "plain": ("{'a': E(1), 'b': E(2), 'c': E(3)}", "'a'", "'c'", "'z'"),
    "map": ("{1: E(1), 2: E(2), 3: E(3)}", "1", "3", "26"),
    "plainbig": ("{('k%02d' % i): E(i) for i in range(40)}", "'k00'", "'k39'", "'z'"),
    "objkey": ("{E(1): 1, E(2): 2, E(3): 3}", "E(1)", "E(3)", "E(26)"),
    # five keys fill CPython's smallest entry array: an insertion after a deletion compacts it (a skipped entry)
    "plain5": ("{'a': E(1), 'b': E(2), 'c': E(3), 'd': E(4), 'e': E(5)}", "'a'", "'e'", "'z'"),
    "map5": ("{1: E(1), 2: E(2), 3: E(3), 4: E(4), 5: E(5)}", "1", "5", "26"),
    "sub": ("Sub({'a': E(1), 'b': E(2), 'c': E(3)})", "'a'", "'c'", "'z'"),
    "ordered": ("OrderedDict([('a', E(1)), ('b', E(2)), ('c', E(3))])", "'a'", "'c'", "'z'"),
    "orderedsub": ("OSub([('a', E(1)), ('b', E(2)), ('c', E(3))])", "'a'", "'c'", "'z'"),
    "default": ("defaultdict(int, {'a': E(1), 'b': E(2), 'c': E(3)})", "'a'", "'c'", "'z'"),
    "counter": ("Counter({'a': 5, 'b': 4, 'c': 3})", "'a'", "'c'", "'z'"),
}
LIVE_FULL = ("plain", "map")
SELF_CHECK = [True]  # the full consumer cross; the other shapes take LIVE_CORE
# what `undo()` does after each: the dict is its starting size again (dictiter's size error is STICKY: `di_used = -1`)
LIVE_UNDO = {"add": "del d[KN]", "delete": "d[KL] = E(903)", "clear": "d[K0] = E(904)\n    d[KL] = E(905)\n    d[KN] = E(906)"}
LIVE_MUTS = {
    "none": "pass",
    "setval": "d[KL] = E(900)",
    "add": "d[KN] = E(901)",
    "delete": "del d[KL]",
    "deladd": "del d[K0]\n    d[KN] = E(902)",
    "clear": "d.clear()",
    # the LAST key deleted and put back (the same keys in the same order: nothing to see, except for an OrderedDict,
    # whose state counts it), and the FIRST key deleted and put back (it moves behind the position)
    "repop": "v = d.pop(KL)\n    d[KL] = v",
    "repop0": "v = d.pop(K0)\n    d[K0] = v",
}
# consumer -> (the body of `run()`, the element hook that fires `mut()` or None, the kinds it applies to, expectation)
# expectation: "exact" = EQUAL, except that the same-size key change may be REFUSED `#mutated`; "refused" = the
# compile-time decision refuses it (REFUSED `#escape`) whatever the dict does; "any" = EQUAL or REFUSED.
A = KINDS
LIVE_CONSUMERS = {
    # --- a loop body / a comprehension runs between two reads
    "for": ("ks = []\n    for x in V:\n        ks.append(x)\n        mut()\n    return ks", None, A, "exact"),
    "for_break": ("ks = []\n    for x in V:\n        ks.append(x)\n        mut()\n        break\n    return ks", None, A, "exact"),
    "for_second": ("ks = []\n    for x in V:\n        ks.append(x)\n        if len(ks) == 2:\n            mut()\n    return ks", None, A, "exact"),
    "for_else": ("ks = []\n    for x in V:\n        ks.append(x)\n    else:\n        mut()\n    return ks", None, A, "exact"),
    "listcomp": ("return [(x, mut()) for x in V]", None, A, "exact"),
    "compif": ("return [x for x in V if mut() == 0]", None, A, "exact"),
    "setcomp": ("return sorted({repr((x, mut())) for x in V})", None, A, "exact"),
    "dictcomp": ("return {repr(x): mut() for x in V}", None, A, "exact"),
    "genexp": ("return list((x, mut()) for x in V)", None, A, "exact"),
    "nested": ("return [(x, y) for x in V for y in (mut(), 1)]", None, A, "exact"),
    "inner": ("return [(x, y) for y in (1, 2) for x in V if mut() == 0]", None, A, "exact"),
    # --- an argument evaluated AFTER the view call runs before the consumer reads
    "sorted_key": ("return sorted(V, key=mk())", None, A, "exact"),
    "sum_start": ("return sum(V, mut())", None, ("values",), "exact"),
    "max_default": ("return max(V, default=mut(), key=repr)", None, A, "exact"),
    "enum_start": ("return list(enumerate(V, mut()))", None, A, "exact"),
    "zip_later": ("return list(zip(V, mutlist()))", None, A, "exact"),
    "map_later": ("return list(map(pair, V, mutlist()))", None, A, "exact"),
    "list_then": ("return [list(V), mut()]", None, A, "exact"),
    "tuple_then": ("return (tuple(V), mut())", None, A, "exact"),
    "star_then": ("return [*V, mut()]", None, A, "exact"),
    "print_later": ("print(V, mut())\n    return 1", None, A, "refused"),
    "print_name": ("z = 5\n    print(z, V)\n    return 1", None, A, "refused"),
    "print_str_hook": ("print(M(), V)\n    return 1", None, A, "refused"),
    "print_const": ("print('v:', V, sep='')\n    return 1", None, A, "exact"),
    "format_later": ("return [format(V, ''), mut()]", None, A, "exact"),
    # --- an element's hook runs between two reads (CPython's consumer calls it while it iterates)
    "set_hash": ("return sorted(map(repr, set(V)))", "hash", A, "exact"),
    "frozenset_hash": ("return sorted(map(repr, frozenset(V)))", "hash", A, "exact"),
    # (the set methods and a set display's `*` hash while they read: refused)
    "union_hash": ("return sorted(map(repr, set().union(V)))", "hash", A, "refused"),
    "update_hash": ("s = set()\n    s.update(V)\n    return sorted(map(repr, s))", "hash", A, "refused"),
    "starset_hash": ("return sorted(map(repr, {*V}))", "hash", A, "refused"),
    "min_lt": ("return min(V)", "lt", ("values",), "exact"),
    "max_lt": ("return max(V)", "lt", ("values",), "exact"),
    "any_bool": ("return any(V)", "bool", ("values",), "exact"),
    "all_bool": ("return all(V)", "bool", ("values",), "exact"),
    "sum_add": ("return sum(V)", "add", ("values",), "exact"),
    "in_eq": ("return [E(3) in V, E(77) in V, K0 in V, (K0, E(1)) in V, (KL, E(3)) in V, 5 not in V]", "eq", A, "exact"),
    "in_hash": ("return [E(3) in V, K0 in V, KL in V, (KL, E(3)) in V]", "hash", A, "exact"),
    # (CPython copies first -- `dictview_repr`, `builtin_sorted`, `list_extend` --, then the hooks run on the copy)
    "repr_hook": ("return repr(V)", "repr", A, "exact"),
    "str_hook": ("return str(V)", "repr", A, "exact"),
    "fstr_hook": ("return f'{V}|{V!r}'", "repr", A, "exact"),
    "print_hook": ("print(V)\n    return 1", "repr", A, "exact"),
    "sorted_lt": ("return sorted(V)", "lt", ("values",), "exact"),
    "list_hooks": ("return [list(V), tuple(V), len(V), bool(V), [*V]]", "eq", A, "exact"),
    # --- a key function runs between two reads (min / max), or on the copy (sorted)
    "min_key": ("return min(V, key=kf)", None, A, "exact"),
    "max_key": ("return max(V, key=kf)", None, A, "exact"),
    "sorted_kf": ("return sorted(V, key=kf)", None, A, "exact"),
    # --- a lazy consumer is kept: CPython's holds the dictiter made when it was called
    "enum_kept": ("e = enumerate(V)\n    mut()\n    return list(e)", None, A, "exact"),
    "iter_kept": ("it = iter(V)\n    mut()\n    return list(it)", None, A, "exact"),
    "iter_next": ("it = iter(V)\n    a = next(it)\n    mut()\n    return [a, list(it)]", None, A, "exact"),
    "iter_twice": ("it = iter(V)\n    a = next(it)\n    mut()\n    r = []\n    for i in (1, 2):\n        try:\n            r.append(next(it))\n"
                   "        except Exception as e:\n            r.append(type(e).__name__)\n    return [a, r]", None, A, "exact"),
    # (after the size error the dict is put back to its starting size: the error is sticky, the next call raises again)
    "iter_undo": ("it = iter(V)\n    a = next(it)\n    mut()\n    r = []\n    for i in (1, 2, 3):\n        try:\n            r.append(next(it))\n"
                  "        except Exception as e:\n            r.append(type(e).__name__)\n        undo()\n    return [a, r, len(d)]", None, A, "exact"),
    "iter_hint": ("it = iter(V)\n    a = next(it)\n    h0 = it.__length_hint__()\n    mut()\n    return [a, h0, it.__length_hint__()]", None, A, "exact"),
    "iter_type": ("return [type(iter(V)).__name__, mut()]", None, A, "exact"),
    "gen_kept": ("g = (x for x in V)\n    mut()\n    return list(g)", None, A, "exact"),
    "zip_kept": ("z = zip(V, V)\n    mut()\n    return list(z)", None, A, "exact"),
    "map_kept": ("m = map(repr, V)\n    mut()\n    return list(m)", None, A, "exact"),
    "filter_kept": ("f = filter(None, V)\n    mut()\n    return list(f)", None, ("keys", "items"), "exact"),
    "dict_items": ("return [repr(dict(V)), mut()]", None, ("items",), "exact"),
    # --- refused by the decision, whatever the dict does
    "kept": ("ks = V\n    mut()\n    return list(ks)", None, A, "refused"),
    "eq": ("return [V == V, mut()]", None, A, "refused"),
    "and_op": ("return sorted(map(repr, V & {1}))", None, ("keys", "items"), "refused"),
    "attr": ("return V.isdisjoint([])", None, ("keys", "items"), "refused"),
    "rev_for": ("ks = []\n    for x in reversed(V):\n        ks.append(x)\n        mut()\n    return ks", None, A, "refused"),
    "or_for": ("ks = []\n    for x in (V or []):\n        ks.append(x)\n        mut()\n    return ks", None, A, "refused"),
    # (`reversed` copied at once by its consumer: exact)
    "rev_list": ("return [list(reversed(V)), mut()]", None, A, "exact"),
    "ifexp_for": ("ks = []\n    for x in (V if len(d) else []):\n        ks.append(x)\n        mut()\n    return ks", None, A, "exact"),
}
LIVE_CORE = ("for", "for_break", "listcomp", "sum_start", "set_hash", "in_eq", "iter_next", "iter_twice", "iter_undo", "enum_kept",
             "sorted_key", "min_key", "repr_hook", "kept")
LIVE_TAIL = '''
try:
    out = run()
except Exception as e:
    out = (type(e).__name__, str(e))
print(ascii(out))
'''


def live_cells():
    for (sn, (mkd, k0, kl, kn)), m, (cn, (body, hook, kinds, expect)), (mn, mv) in itertools.product(
            LIVE_SHAPES.items(), KINDS, LIVE_CONSUMERS.items(), LIVE_MUTS.items()):
        if m not in kinds or (sn not in LIVE_FULL and cn not in LIVE_CORE):
            continue
        if sn == "objkey" and cn == "in_eq" and mn in ("repop", "repop0"):
            continue  # (the dict's own key lookup re-entered by an `__eq__` that re-inserts the key: on main too, listed)
        if sn in ("ordered", "orderedsub") and cn == "repr_hook":
            continue  # (an OrderedDict's views are named `odict_*` in CPython, `dict_*` here: on main too, listed)
        if sn == "counter" and mn != "none" and "E(" in mv:
            mv = mv.replace("E(", "(")  # (a Counter's values are counts)
        src = ("from collections import OrderedDict, defaultdict, Counter\n" + LIVE_PRE
               + "class Sub(dict):\n    pass\nclass OSub(OrderedDict):\n    pass\n"
               + "def mut():\n    if DONE[0]:\n        return 0\n    DONE[0] = True\n    " + mv + "\n    return 0\n"
               + "def undo():\n    if DONE[0] is not True:\n        return\n    DONE[0] = 2\n    " + LIVE_UNDO.get(mn, "pass") + "\n"
               + f"d = {mkd}\n"
               + "def run():\n    " + body.replace("V", f"d.{m}()") + "\n"
               + (f"HOOK[0] = {hook!r}\n" if hook else "")
               + LIVE_TAIL)
        src = src.replace("K0", k0).replace("KL", kl).replace("KN", kn)
        yield f"live.{sn}.{m}.{cn}.{mn}", "live:" + expect, src


def run_tree(cmd, timeout, **kw):
    """`subprocess.run(..., capture_output=True, text=True)` that, on a timeout, stops the whole process TREE:
    `pyths run` starts node, and killing the parent alone leaves a looping program running."""
    import signal
    win = sys.platform == "win32"
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         **({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if win else {"start_new_session": True}), **kw)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if win:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        p.communicate()
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def run(cmd, src, td, name, env=None):
    p = Path(td) / f"{name}.py"
    p.write_text(src, encoding="utf-8")
    try:
        r = run_tree(cmd + [str(p)], 60, cwd=td, env=env)
    except subprocess.TimeoutExpired:
        return "HANG", ""
    return ("OK" if r.returncode == 0 else "ERR"), (r.stdout + "\n" + r.stderr)


def refusal_key(text: str) -> str:
    """The key of the refusal a run ended with: the MESSAGE's key (a stack trace also quotes the source line that
    throws, with its template text), a compile error's, else the first `LINC:` key of the text."""
    import re
    for pat in (r"PythscribeRefused: (LINC:\S+?): ", r"error: (LINC:\S+?): ", r"(LINC:[A-Z]:[^\s:`$]+)"):
        m = re.search(pat, text)
        if m:
            return m.group(1)
    return ""


def classify(cid, mode, src, binary, td):
    """(cell id, mode, verdict, why, what CPython printed, what the head printed or its refusal)."""
    name = cid.replace(".", "_")
    hs, ho = run([binary, *HEAD_PREFIX, "run"], src, td, "h_" + name,
                 env=dict(os.environ, PYTHS_VIEW_VERIFY="1" if SELF_CHECK[0] else "0"))
    cs, co = run(ORACLE, src, td, "c_" + name)
    c1, h1 = co.split("\n")[0], ho.split("\n")[0]
    if cs != "OK":
        return cid, mode, "ORACLE-ERROR", co[-300:], c1, h1
    if hs == "OK" and h1 == c1:
        return cid, mode, "EQUAL", "", c1, h1
    key = refusal_key(ho)
    if hs == "ERR" and "#escape" in ho and "LINC:T:dict_" in ho:
        return cid, mode, "REFUSED", "", c1, key
    if hs == "ERR" and "#mutated" in ho and "LINC:T:dict_" in ho:
        return cid, mode, "REFUSED-MUTATED", "", c1, key
    if hs == "ERR" and "error: LINC:" in ho:
        return cid, mode, "REFUSED-OTHER", ho.split("error: ", 1)[1].split("\n")[0][:160], c1, key
    return (cid, mode, "SILENT" if hs == "OK" else "OTHER", (ho.strip().split("\n")[0][:160] + " | cpython: " + c1[:80]),
            c1, h1 if hs == "OK" else ho.strip().split("\n")[-1][:160])


def sweep(binary: str, jobs: int = 4, only=None) -> dict:
    """`only`: a predicate on the cell id (a control re-runs the cells its fault belongs to)."""
    out = {}
    todo = [c for c in cells() if only is None or only(c[0])]
    with tempfile.TemporaryDirectory(prefix="vesc-") as td, ThreadPoolExecutor(jobs) as ex:
        for cid, mode, v, why, cpy, head in ex.map(lambda c: classify(*c, binary, td), todo):
            out[cid] = {"mode": mode, "verdict": v, "why": why, "cpython": cpy, "head": head}
    return out


def verdict(res: dict, full: bool = True) -> list[str]:
    bad = []
    n = len(res)
    if (full and n < sum(1 for _ in cells())) or n == 0:
        bad.append(f"only {n} cells ran")
    for cid, r in sorted(res.items()):
        v, mode = r["verdict"], r["mode"]
        wrong = v in ("SILENT", "OTHER", "ORACLE-ERROR", "REFUSED-OTHER")
        # no refusal where nothing escapes: the syntactic in-place consumers, and every live consumer
        wrong |= mode == "inplace" and cid.startswith("call.") and v != "EQUAL"
        # a kept view and the hook-running comparisons are refused (or, off the syntactic path, equal by a copy)
        wrong |= mode == "xrefused" and cid.startswith("call.") and v != "REFUSED"
        if mode == "live:exact":
            # the same-size key change is the one thing the port refuses; everything else is CPython's answer
            # (a delete and an insert at the same size: CPython's answer depends on its entry array)
            wrong |= not (v == "EQUAL" or (v == "REFUSED-MUTATED" and cid.rsplit(".", 1)[1] in ("deladd", "repop", "repop0")))
        if mode == "live:refused":
            wrong |= v != "REFUSED"
        if v == "REFUSED-MUTATED" and not mode.startswith("live:"):
            wrong = True
        if wrong:
            bad.append(f"{v} {mode} {cid}: {r['why']}")
    return bad


def summary(res: dict) -> str:
    from collections import Counter
    c = Counter((r["mode"], r["verdict"]) for r in res.values())
    return ", ".join(f"{m}/{v}={k}" for (m, v), k in sorted(c.items()))


# Paired controls: each plants ONE fault the gate must see (the binary's embedded runtime and the compiler's decision).
# (id, where, anchor, replacement, the cells re-run: a predicate on the cell id, or None for every cell)
def _cells(*prefixes):
    return lambda cid: cid.startswith(prefixes)


_OLD = _cells("call.", "boundval.", "getattr.", "unbound.", "typeof.", "super.")
FAULTS = [
    # the compiler's decision switched off: escaping `.keys()` calls are emitted bare
    ("view_escape_off", "compiler", None, None, None),
    # the run-time check of a bound / unbound view method value removed
    ("twin_bind_unchecked", "runtime", "(...a) => __pyViewEscape(twin(obj, ...a))", "(...a) => twin(obj, ...a)", _OLD),
    # (anchor follows excm46h 04195de2a: the argument tail goes through the trusted call primitive)
    ("unbound_unchecked", "runtime", "return __pyViewEscape(__pyBaseCall(kind, name, a[0], __pyFnCall(__pyExcHost(a.slice), a, 1)));",
     "return __pyBaseCall(kind, name, a[0], __pyFnCall(__pyExcHost(a.slice), a, 1));", _OLD),
    # the dict-view comparison (dictview_richcompare) removed: a view compares like a list again
    ("view_eq_off", "runtime", '&& __pyTypeMeth(va !== undefined ? b : a, "__eq__") === undefined) return __pyViewEq(a, va, b, vb);',
     "&& false) return null;", _cells("call.")),
    # --- linc5: the live view
    # a live view call is emitted as the copy again (the linc4 emission): the witness of the review
    ("view_live_off", "compiler", None, None, _cells("live.plain.", "live.map.")),
    # `x in d.keys()` is the scan of a copy again
    ("view_in_off", "compiler", None, None, _cells("live.plain.", "live.map.", "live.objkey.")),
    # dictiter's size check dropped (a Map-backed dict; a plain-object dict)
    ("live_map_size_off", "runtime", "if (__PY_MAP_SIZE.call(d) !== this.n) {\n                this.n = -1;", "if (false) {\n                this.n = -1;",
     _cells("live.map.", "live.objkey.")),
    ("live_plain_size_off", "runtime", "if (cur.length !== this.n) {\n            this.n = -1; // sticky (`di_used = -1`)",
     "if (false) {\n            this.n = -1;", _cells("live.plain.", "live.plainbig.")),
    # the sticky state dropped (`di_used = -1`): a second next() after the error answers
    ("live_sticky_off", "runtime", "this.n = -1; // sticky (`di_used = -1`)", "", _cells("live.plain.", "live.plainbig.")),
    # the write authorities stop reporting a new key / a deleted key of a plain-object dict
    ("live_touch_write_off", "runtime", "if (__PY_VIEW_WATCH.n !== 0 && !Object.prototype.hasOwnProperty.call(o, pk)) __pyDictTouch(o); // #543: a new key",
     "", _cells("live.plain.", "live.plainbig.")),
    ("live_touch_delete_off", "runtime", "        throw new KeyError(key);\n    }\n    __pyDictTouch(obj);", "        throw new KeyError(key);\n    }",
     _cells("live.plain.", "live.plainbig.")),
    # a delete and an insert at the same size answered from the dict's current order (the layout-dependent case)
    ("live_samesize_off", "runtime", "if (keys === null && d.__pydel !== this.del) __pyViewMutated(", "if (false) __pyViewMutated(",
     _cells("live.map5.", "live.map.")),
    ("live_plain_samesize_off", "runtime", "        // (a reported change at the same size is a deletion AND an insertion, whatever order results)\n        __pyViewMutated(this.name,",
     "        this.v = this.w.v; if (false) __pyViewMutated(this.name,", _cells("live.plain5.", "live.plain.")),
    # the value read from a copy made when the iterator started (the snapshot, inside the iterator)
    ("live_value_copy", "runtime", "        const v = d[k];\n        return name === \"values\" ? v : __pyMarkTuple([k, v]);",
     "        const v = (this.c0 ??= { ...d })[k];\n        return name === \"values\" ? v : __pyMarkTuple([k, v]);", _cells("live.plain.", "live.plainbig.")),
    # OrderedDict's own state rule dropped (it answers like a dict)
    ("live_odict_off", "runtime", "this.od = isMap && __pyIsODict(d);", "this.od = false;",
     _cells("live.ordered.", "live.orderedsub.")),
    # min / max read the whole iterable before the first key call again
    ("minmax_eager", "runtime", "for (const item of args.length === 1 ? pyForIter(args[0]) : args) {",
     "for (const item of args.length === 1 ? [...pyForIter(args[0])] : args) {", _cells("live.plain.", "live.map.")),
    # dictitems_contains compares the key only
    ("in_items_value_off", "runtime", 'return name === "keys" ? has : has && __pyEqBool(v, x[1]);', "return has;",
     _cells("live.plain.", "live.map.")),
]


def controls() -> int:
    rc = 0
    only = os.environ.get("VESC_CONTROL_ONLY")
    for fid, where, old, new, cells_of in FAULTS:
        if only and fid not in only.split(","):
            continue
        rt = REPO / "runtime" / "src" / ("operators.js" if fid == "view_eq_off" else "runtime.js")
        env = dict(os.environ, CARGO_TARGET_DIR=os.environ.get("VESC_CONTROL_TARGET", str(REPO / "target" / "view-escape-controls")))
        orig = rt.read_bytes()
        try:
            if where == "runtime":
                text = orig.decode("utf-8")
                assert text.count(old) == 1, f"{fid}: anchor not unique ({text.count(old)})"
                rt.write_bytes(text.replace(old, new + " /* FAULT " + fid + " */").encode("utf-8"))
                cmd = ["cargo", "build", "--release", "-p", "pyths_cli"]
            else:
                cmd = ["cargo", "build", "--release", "-p", "pyths_cli", "--features", "test-faults"]
            subprocess.run(cmd, cwd=REPO, env=env, check=True, capture_output=True)
            binary = str(Path(env["CARGO_TARGET_DIR"]) / "release" / "pyths")
            HEAD_PREFIX[:] = ["--test-fault", fid] if where == "compiler" else []
            # (a fault that removes a REPORT is seen by the self-check as an internal error; the control shows what the
            # program would print without it)
            SELF_CHECK[0] = not fid.startswith("live_touch_")
            res = sweep(binary, only=cells_of)
        finally:
            HEAD_PREFIX[:] = []
            SELF_CHECK[0] = True
            rt.write_bytes(orig)
        bad = verdict(res, full=cells_of is None)
        silent = sum(1 for r in res.values() if r["verdict"] == "SILENT")
        # RED: the gate fails on the faulted build (a silent cell, or a cell that must be CPython's answer and is not)
        red = len(bad) > 0
        print(f"[view-escape-control] {fid}: {'RED' if red else 'NOT RED (control FAILED)'} ({len(bad)} gate failures of {len(res)} cells, "
              f"{silent} of them SILENT; {summary(res)})")
        rc |= 0 if red else 1
    return rc


def gate(binary: str | None = None) -> int:
    """The sweep on the shipped binary (GREEN required), then the paired controls (each RED required)."""
    binary = binary or str(REPO / "target" / "release" / "pyths")
    if not Path(binary).exists():
        print(f"[view-escape] RED: no binary at {binary}")
        return 1
    res = sweep(binary)
    bad = verdict(res)
    print(f"[view-escape] {len(res)} cells: {summary(res)}")
    for b in bad[:40]:
        print(f"[view-escape] RED {b}")
    print("[view-escape] " + ("RED" if bad else "GREEN: no silent view, no refusal of an in-place or a live view"))
    return (1 if bad else 0) + controls()
