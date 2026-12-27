"""Generate microbench.ps — the V5 paired performance gate of
specs/29-09-26-lib-js-branded-repr (D3 / R3).

The CELL SET IS DERIVED, never hand-listed:
  * every runtime twin that has a check-once fast entry
    (crates/pyths_codegen_js/src/fast_entries.rs, generated from the runtime
    authority) x every receiver arm the fast guard splits on:
      - each builtin kind that owns the method (str / list / tuple / set /
        frozenset), with the CPython-valid canonical arguments of the method
        matrix (tests/differential/gen_method_twin_matrix.py CANON);
      - dict methods on THREE arms: a branded Python dict (str-keyed literal),
        a PyDict (int-keyed literal), and an UNBRANDED JSON-data plain object
        (JS `JSON.parse`, i.e. `await resp.json()` data);
      - the FORWARD arm: a user-class receiver defining the method, and a JS
        interop receiver (URLSearchParams) for the names it implements;
  * creation / copy costs: a dict literal and a dict comprehension in a loop,
    json.loads, copy.copy, copy.deepcopy;
  * keyword-shaped calls (never the fast entry): xs.sort(key=f),
    s.split(',', maxsplit=1).

Every receiver reaches the call OPAQUELY (an unannotated parameter), so the
codegen emits the runtime twin on BOTH builds (no inline fast path), and every
result is stored to a module global (`_sink`) so nothing is optimised away.
Mutating calls that would grow or shrink without bound are PAIRED with their
inverse (documented per cell below).

    python benchmarks/branded_repr/gen_microbench.py   # writes microbench.ps
"""
import ast
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "tests" / "differential"))
import gen_method_twin_matrix as M  # noqa: E402  (CANON = CPython-valid canonical args)

N = 200000  # calls per cell per run (x 5 interleaved runs per build)

FAST = (ROOT / "crates" / "pyths_codegen_js" / "src" / "fast_entries.rs").read_text(encoding="utf-8")
RUNTIME = (ROOT / "runtime" / "src" / "runtime.js").read_text(encoding="utf-8")
helpers = re.findall(r'\("(\w+)", &\[([\d, ]*)\], (true|false)\)', FAST)
twin_name = dict(re.findall(r'export const (\w+) = __pyMethTwin\("(\w+)"', RUNTIME))
methods = sorted({twin_name[h] for h, _a, _v in helpers if h in twin_name})

# Receivers (literal source) per arm.
ARMS = {
    "str": "'abcab'",
    "list": "[3, 1, 2]",
    "tuple": "(3, 1, 2)",
    "set": "{1, 2, 3}",
    "frozenset": "frozenset({1, 2, 3})",
    "dict": "{'b': 1, 'a': 2}",            # branded Python dict
    "pydict": "{2: 'x', 1: 'y'}",          # PyDict (Map)
    "jsonobj": "JSON.parse('{\"b\": 1, \"a\": 2}')",  # UNBRANDED JS plain object
}
INTEROP = {"get": "['a']", "keys": "[]", "values": "[]", "append": "['k', 'v']", "sort": "[]"}
# Mutating calls PAIRED with an inverse so the receiver stays bounded.
PAIR = {
    ("list", "insert"): "r.insert(1, 9); _sink = r.pop(1)",
    ("list", "pop"): "r.append(5); _sink = r.pop(0)",
    ("list", "remove"): "r.append(1); _sink = r.remove(1)",
    ("list", "append"): "_sink = r.append(9); r.pop()",
    ("list", "extend"): "_sink = r.extend([7]); r.pop()",
    ("list", "clear"): "_sink = r.clear(); r.append(1)",
    ("set", "pop"): "r.add(1); _sink = r.pop()",
    ("set", "remove"): "r.add(1); _sink = r.remove(1)",
    ("set", "clear"): "_sink = r.clear(); r.add(1)",
    ("dict", "pop"): "r['a'] = 2; _sink = r.pop('a')",
    ("dict", "popitem"): "r['q'] = 2; _sink = r.popitem()",
    ("dict", "clear"): "_sink = r.clear(); r['a'] = 2",
    ("pydict", "pop"): "r[1] = 2; _sink = r.pop(1)",
    ("pydict", "popitem"): "r[9] = 2; _sink = r.popitem()",
    ("pydict", "clear"): "_sink = r.clear(); r[1] = 2",
    ("jsonobj", "pop"): "r['a'] = 2; _sink = r.pop('a')",
    ("jsonobj", "popitem"): "r['q'] = 2; _sink = r.popitem()",
    ("jsonobj", "clear"): "_sink = r.clear(); r['a'] = 2",
}
SKIP = {("str", "format_map")}  # format_map({}) on 'abcab' is a no-op either way; kept via 'format'


def canon(kind, meth):
    k = {"pydict": "dict", "jsonobj": "dict"}.get(kind, kind)
    if meth not in M.CANON.get(k, {}):
        return None
    args = list(M.CANON[k][meth])
    if kind == "pydict" and meth in M.DICT_I:
        args = list(M.DICT_I[meth])
    return ", ".join(args)


cells = []  # (cell id, receiver src, statement)
for meth in methods:
    for arm, lit in ARMS.items():
        a = canon(arm, meth)
        if a is None or (arm, meth) in SKIP:
            continue
        stmt = PAIR.get((arm if arm in ("pydict", "jsonobj") else arm, meth)) or PAIR.get(
            ({"pydict": "dict", "jsonobj": "dict"}.get(arm, arm), meth))
        cells.append((f"{arm}.{meth}", lit, stmt or f"_sink = r.{meth}({a})"))
    owner = next(k for k in M.KINDS if meth in M.CANON.get(k, {}))
    cells.append((f"user.{meth}", "U()", f"_sink = r.{meth}({', '.join(M.CANON[owner][meth])})"))
    if meth in INTEROP:
        args = ", ".join(repr(x) for x in ast.literal_eval(INTEROP[meth]))
        cells.append((f"interop.{meth}", "URLSearchParams('a=1&b=2')", f"_sink = r.{meth}({args})"))

user = ["class U:"] + [f"    def {m}(self, *a):\n        return 1" for m in methods]
out = [
    "# GENERATED by benchmarks/branded_repr/gen_microbench.py — do not edit.",
    "import json",
    "import copy",
    f"N = {N}",
    "_sink = None",
    "\n".join(user),
    "def _key(x):\n    return x",
]
fns = []
NL8, NL12 = "\n        ", "\n            "
for i, (cid, lit, stmt) in enumerate(cells):
    body = "\n        ".join(s.strip() for s in stmt.split(";"))
    out.append(
        f"def _c{i}(r):\n"
        f"    global _sink\n"
        f"    try:\n"
        f"        t0 = performance.now()\n"
        f"        for i in range(N):\n"
        f"            {body.replace(NL8, NL12)}\n"
        f"        print('CELL {cid}', performance.now() - t0)\n"
        f"    except BaseException as e:\n"
        f"        print('CELLERR {cid}', type(e).__name__)\n"
    )
    fns.append(f"_c{i}({lit})")
# Creation / copy / keyword-shaped cells (no receiver parameter).
extra = {
    "create.dict_literal": "_sink = {'id': i, 'name': 'x'}",
    "create.dict_comp": "_sink = {k: i for k in ('a', 'b')}",
    "create.json_loads": "_sink = json.loads('{\"a\": 1, \"b\": {\"c\": 2}}')",
    "create.copy": "_sink = copy.copy(D0)",
    "create.deepcopy": "_sink = copy.deepcopy(D0)",
    "kw.sort_key": "_sink = L0.sort(key=_key)",
    "kw.split_maxsplit": "_sink = S0.split(',', maxsplit=1)",
}
out.append("D0 = {'a': 1, 'b': {'c': 2}}\nL0 = [3, 1, 2]\nS0 = 'a,b,c'")
for j, (cid, stmt) in enumerate(extra.items()):
    out.append(
        f"def _x{j}():\n"
        f"    global _sink\n"
        f"    try:\n"
        f"        t0 = performance.now()\n"
        f"        for i in range(N):\n"
        f"            {stmt}\n"
        f"        print('CELL {cid}', performance.now() - t0)\n"
        f"    except BaseException as e:\n"
        f"        print('CELLERR {cid}', type(e).__name__)\n"
    )
    fns.append(f"_x{j}()")
out.append("\n".join(fns))
(HERE / "microbench.ps").write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
print(f"{len(fns)} cells ({len(cells)} method cells over {len(methods)} methods) -> microbench.ps")
