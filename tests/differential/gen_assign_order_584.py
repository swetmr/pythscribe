"""Generate corpus.d/assign_order_584.json -- CPython-pinned rows for the ASSIGNMENT EVALUATION ORDER.

The class (#584): the JS lowering of a store target (`pySetItem(t, i, v)`, `pySetSlice(t, a, b, s, v)`,
`t.a = v`) evaluates left to right, so the target's subexpressions ran BEFORE the right-hand side,
while CPython evaluates the RHS first ("Assignment statements"; `dis`: `t[i] = v` is LOAD v, LOAD t,
LOAD i, STORE_SUBSCR). A raising RHS then left the target's side effects visible -- a SILENT
divergence. CPython's order per form, which every row here pins:

  * plain / annotated-with-value / slice / attribute: RHS, then target subexpressions, then store;
  * augmented `t[i] op= v`: t, i, LOAD t[i], v, op, store (target FIRST -- not "RHS first");
  * annotated without a value `t[i]: T`: t, i are evaluated, nothing is stored;
  * chained `a = t[i] = v`: v once, then each target left to right, each evaluated at its store;
  * unpack `t[i], u.a = v`: v, UNPACK (every element), then each target left to right;
  * (`with cm as t[i]` / `for t[i] in it` are rejected LOUDLY by the PythScribe parser: no rows.)

Each row is a property instance drawn by a seeded generator (random.Random(584)): a form, and for
each of its parts (receiver / index / bound / value) either a recording call or a raising one.
The row's value is the event log + the final state, so an order change is a value change.

Run with the pinned oracle:  py -3.14 tests/differential/gen_assign_order_584.py
Every row is executed here first (a row that fails to run is a generator bug, not a pin).
"""
import json
import pathlib
import random
import sys

SETUP = (
    "log = []\n"
    "def note(tag, v):\n"
    "    log.append(tag)\n"
    "    return v\n"
    "def boom(tag):\n"
    "    log.append(tag)\n"
    "    raise ValueError(tag)\n"
    "class O:\n"
    "    def __init__(self):\n"
    "        self.p = 10\n"
    "        self.q = 20\n"
    "class CM:\n"
    "    def __enter__(self):\n"
    "        log.append('enter')\n"
    "        return 7\n"
    "    def __exit__(self, a, b, c):\n"
    "        log.append('exit')\n"
    "        return False\n"
    "xs = [0, 1, 2, 3]\n"
    "ys = [5, 6]\n"
    "o = O()\n"
    "o2 = O()\n"
)

STATE = "[log, xs, ys, o.p, o.q, o2.p, o2.q]"


def part(rng, tag, ok_value, raising):
    """A recording call for one part of a statement, or (when `raising`) a raising one."""
    return f"boom('{tag}')" if raising else f"note('{tag}', {ok_value})"


def wrap(stmt_lines, scope):
    body = "\n".join("        " + s for s in stmt_lines)
    if scope == "func":
        return (
            "def run():\n"
            "    try:\n" + body + "\n"
            "    except ValueError as e:\n"
            "        log.append('VE:' + str(e))\n"
            "    return " + STATE + "\n"
        ), "run()"
    # module scope: the statement runs while the module initialises
    mod = "\n".join("    " + s for s in stmt_lines)
    return (
        "try:\n" + mod + "\n"
        "except ValueError as e:\n"
        "    log.append('VE:' + str(e))\n"
    ), STATE


# form -> (parts, builder(parts dict) -> statement lines)
FORMS = {
    "sub": (["a", "i", "v"], lambda p: [f"{p['a']}[{p['i']}] = {p['v']}"]),
    "attr": (["a", "v"], lambda p: [f"{p['a']}.p = {p['v']}"]),
    "slice": (["a", "lo", "hi", "v"], lambda p: [f"{p['a']}[{p['lo']}:{p['hi']}] = {p['v']}"]),
    "aug_sub": (["a", "i", "v"], lambda p: [f"{p['a']}[{p['i']}] += {p['v']}"]),
    "aug_attr": (["a", "v"], lambda p: [f"{p['a']}.p += {p['v']}"]),
    "ann_sub": (["a", "i", "v"], lambda p: [f"{p['a']}[{p['i']}]: int = {p['v']}"]),
    "ann_attr": (["a", "v"], lambda p: [f"{p['a']}.p: int = {p['v']}"]),
    "ann_sub_novalue": (["a", "i"], lambda p: [f"{p['a']}[{p['i']}]: int"]),
    "ann_attr_novalue": (["a"], lambda p: [f"{p['a']}.p: int"]),
    "chain_name_sub": (["a", "i", "v"], lambda p: [f"y = {p['a']}[{p['i']}] = {p['v']}", "log.append(y)"]),
    "chain_sub_attr": (["a", "i", "b", "v"], lambda p: [f"{p['a']}[{p['i']}] = {p['b']}.q = {p['v']}"]),
    "unpack_sub_attr": (["a", "i", "b", "v"], lambda p: [f"{p['a']}[{p['i']}], {p['b']}.q = {p['v']}"]),
    "star_unpack": (["a", "i", "v"], lambda p: [f"first, *mid, {p['a']}[{p['i']}] = {p['v']}", "log.append(first)", "log.append(mid)"]),
}

# the OK value each part evaluates to, per form (receiver, index, ...)
OK = {
    "a": {"attr": "o", "aug_attr": "o", "ann_attr": "o", "ann_attr_novalue": "o"},
    "b": {},
}


def ok_value(form, name):
    if name == "a":
        return OK["a"].get(form, "xs")
    if name == "b":
        return "o2"
    if name in ("i",):
        return "1"
    if name == "lo":
        return "1"
    if name == "hi":
        return "3"
    if name == "v":
        if form == "slice":
            return "[8, 9, 9]"
        if form in ("unpack_sub_attr",):
            return "(41, 42)"
        if form == "star_unpack":
            return "(1, 2, 3, 4)"
        return "40"
    raise KeyError(name)


def fixed_rows():
    """Hand-pinned SPOTs for the rebind / alias arms the generator does not draw."""
    rows = []
    # the RHS rebinds a global the target reads (the target must see the NEW binding)
    rows.append(("fx_global_rebind_index",
                 SETUP + "k = 0\ndef bump():\n    global k\n    k = 2\n    return 99\n"
                         "def run():\n    xs[k] = bump()\n    return [xs, k]\n", "run()"))
    rows.append(("fx_global_rebind_recv",
                 SETUP + "def swap():\n    global xs\n    xs = [7, 7, 7, 7]\n    return 5\n"
                         "def run():\n    old = xs\n    xs[0] = swap()\n    return [old, xs]\n", "run()"))
    # walrus in the RHS binds the index name first
    rows.append(("fx_walrus_index",
                 SETUP + "def run():\n    i = 0\n    xs[i] = (i := 3)\n    return [xs, i]\n", "run()"))
    # a chained Name RHS rebound by an earlier unpack target
    rows.append(("fx_chain_unpack_rebind",
                 SETUP + "def run():\n    v = [5]\n    [v] = c = v\n    return [v, c]\n", "run()"))
    # a chained Name RHS rebound by an earlier target's call
    rows.append(("fx_chain_call_rebind",
                 SETUP + "w = 1\ndef rb():\n    global w\n    w = 9\n    return 0\n"
                         "def run():\n    xs[rb()] = c = w\n    return [xs, c, w]\n", "run()"))
    # unpack targets that alias the unpacked sequence: every element is read first
    rows.append(("fx_unpack_alias_swap",
                 SETUP + "def run():\n    zs = [1, 2]\n    zs[1], zs[0] = zs\n    return zs\n", "run()"))
    rows.append(("fx_unpack_alias_star",
                 SETUP + "def run():\n    zs = [1, 2, 3]\n    zs[2], *m, zs[0] = zs\n    return [zs, m]\n", "run()"))
    # unpack of a dict / generator into subscript targets (UNPACK iterates)
    rows.append(("fx_unpack_dict_keys",
                 SETUP + "def run():\n    zs = [0, 0]\n    zs[0], zs[1] = {'x': 1, 'y': 2}\n    return zs\n", "run()"))
    rows.append(("fx_unpack_generator",
                 SETUP + "def g():\n    log.append('g1')\n    yield 1\n    log.append('g2')\n    yield 2\n"
                         "def run():\n    zs = [0, 0]\n    zs[note('i0', 0)], zs[note('i1', 1)] = g()\n    return [log, zs]\n",
                 "run()"))
    # the bare fast path stays exact: inert RHS / inert target
    rows.append(("fx_inert_literal",
                 SETUP + "def run():\n    xs[note('i', 0)] = 5\n    return [log, xs]\n", "run()"))
    rows.append(("fx_inert_name_target_call",
                 SETUP + "def run():\n    v = 6\n    xs[note('i', 0)] = v\n    return [log, xs]\n", "run()"))
    rows.append(("fx_inert_hot_loop",
                 SETUP + "def run():\n    out = [0] * 5\n    for i in range(5):\n        out[i] = i * i\n    return out\n",
                 "run()"))
    # an attribute store on a computed receiver with a raising RHS
    rows.append(("fx_attr_recv_call_raise",
                 SETUP + "def run():\n    try:\n        note('a', o).p = boom('v')\n    except ValueError:\n        pass\n"
                         "    return [log, o.p]\n", "run()"))
    # exception-subclass __init__ (native-constructor lowering) with a chained self target
    rows.append(("fx_exc_init_chain",
                 SETUP + "class E(Exception):\n    def __init__(self, m):\n        super().__init__(m)\n"
                         "        self.a = self.b = m\n"
                         "def run():\n    e = E('z')\n    return [e.a, e.b]\n", "run()"))
    # a non-final star binds a LIST even for a tuple RHS
    rows.append(("fx_star_mid_tuple_is_list",
                 SETUP + "def run():\n    t = (1, 2, 3, 4)\n    a, *m, b = t\n    *n, c = t\n    return [m, n]\n", "run()"))
    # r1 B1: a chained Name RHS is read ONCE even when a target's STORE runs user code (a property
    # setter / __setitem__ rebinding the name): only an all-bare-Name chain may re-read it.
    rows.append(("fx_chain_setter_rebind",
                 SETUP + "v = 1\nclass P:\n    def __init__(self):\n        self._x = 0\n"
                         "    @property\n    def x(self):\n        return self._x\n"
                         "    @x.setter\n    def x(self, val):\n        global v\n        v = 99\n        self._x = val\n"
                         "def run():\n    global v\n    v = 1\n    p = P()\n    zs = [0]\n"
                         "    p.x = zs[0] = v\n    return [p._x, zs[0], v]\n", "run()"))
    rows.append(("fx_chain_setitem_rebind",
                 SETUP + "v = 1\nclass D:\n    def __init__(self):\n        self.k = 0\n"
                         "    def __setitem__(self, key, val):\n        global v\n        v = 99\n        self.k = val\n"
                         "def run():\n    global v\n    v = 1\n    d = D()\n    zs = [0]\n"
                         "    d['k'] = zs[0] = v\n    return [d.k, zs[0], v]\n", "run()"))
    # r1 B2: a lambda's defaults are evaluated at creation -- before the target.
    rows.append(("fx_lambda_default_order",
                 SETUP + "def g():\n    log.append('g')\n    return 1\n"
                         "def run():\n    xs[note('i', 0)] = lambda x=g(): x\n    return [log, xs[0]()]\n", "run()"))
    rows.append(("fx_lambda_nodefault_inert",
                 SETUP + "def run():\n    xs[note('i', 0)] = lambda y: y + 1\n    return [log, xs[0](1)]\n", "run()"))
    # KG neighbour operators.js::__byteArraySetSlice: a bytearray slice store reaches the same hoist
    rows.append(("fx_bytearray_slice_raise",
                 SETUP + "def run():\n    ba = bytearray(b'abcd')\n    try:\n"
                         "        note('a', ba)[note('lo', 0):note('hi', 2)] = boom('v')\n"
                         "    except ValueError:\n        pass\n    return [log, bytes(ba)]\n", "run()"))
    return rows


# Known-RED residuals of the SAME unpack contract on paths #584 does not touch, pinned as manifest
# xfails (#599: the row RUNS and must still diverge; a pin is a ratchet edit) until their issue lands:
# (id, setup, expr, reason). A reason of None un-pins the row: it is then an ordinary row that must MATCH.
# The four red577_* rows and red594_slice_augassign were un-pinned on 2026-11-03 (G1, #599): run as xfails on
# main 7e7fc05a they were XPASS -- they already match CPython (#577's __pyUnpack, dab7447f), so their skips
# had hidden a fix. Their ids are kept so the corpus row set is unchanged.
GEN_MID_RAISE = ("def g():\n    log.append('g1')\n    yield 1\n    log.append('g2')\n"
                 "    raise ValueError('mid')\n")
GEN_TWO = "def g2():\n    log.append('g1')\n    yield 1\n    log.append('g2')\n    yield 2\n"


def red_rows():
    rows = []
    rows.append(("red577_names_mid_raise",
                 SETUP + GEN_MID_RAISE + "def run():\n    a = 'old'\n    b = 'old'\n    try:\n"
                 "        a, b = g()\n    except ValueError:\n        pass\n    return [a, b]\n",
                 "run()", None))
    rows.append(("red577_star_last_mid_raise",
                 SETUP + GEN_MID_RAISE + "def run():\n    a = 'old'\n    rest = 'old'\n    try:\n"
                 "        a, *rest = g()\n    except ValueError:\n        pass\n    return [a, rest]\n",
                 "run()", None))
    rows.append(("red577_attrs_mid_raise",
                 SETUP + GEN_MID_RAISE + "def run():\n    try:\n        o.p, o.q = g()\n"
                 "    except ValueError:\n        pass\n    return [o.p, o.q]\n",
                 "run()", None))
    rows.append(("red577_attrs_interleave",
                 SETUP + GEN_TWO + "def run():\n    note('a', o).p, note('b', o).q = g2()\n"
                 "    return [log, o.p, o.q]\n",
                 "run()", None))
    # #593 (the two star-last rows below) is fixed: a subscript / slice element stores element-wise.
    rows.append(("red593_star_last_dict_item",
                 SETUP + "def run():\n    d = {}\n    d[1], *rest = (1, 2, 3)\n    return [d[1], rest]\n",
                 "run()", None))
    rows.append(("red593_star_last_slice",
                 SETUP + "def run():\n    zs = [0, 0, 0]\n    zs[0], *zs[1:] = (1, 2, 3)\n    return zs\n",
                 "run()", None))
    rows.append(("red594_slice_augassign",
                 SETUP + "def run():\n    zs = [1, 2, 3]\n    zs[0:2] += [9]\n    return zs\n",
                 "run()", None))
    return rows


def main():
    rng = random.Random(584)
    rows = []
    seen = set()
    for form, (parts, build) in FORMS.items():
        combos = []
        # every single-raising-part combo + the all-OK combo, in both scopes
        for raising in [None] + parts:
            for scope in ("func", "module"):
                combos.append((raising, scope))
        # plus random two-raising-part draws (the FIRST raise in CPython order must win)
        for _ in range(3):
            if len(parts) >= 2:
                two = tuple(sorted(rng.sample(parts, 2)))
                combos.append((two, rng.choice(("func", "module"))))
        for raising, scope in combos:
            rs = (raising,) if isinstance(raising, str) else (raising or ())
            p = {n: part(rng, n, ok_value(form, n), n in rs) for n in parts}
            body, expr = wrap(build(p), scope)
            rid = f"ao584_{form}_{scope}_" + ("ok" if not rs else "raise_" + "_".join(rs))
            if rid in seen:
                continue
            seen.add(rid)
            rows.append((rid, SETUP + body, expr))
    rows += fixed_rows()
    rows = [(rid, setup, expr, None) for rid, setup, expr in rows] + red_rows()

    out = []
    for rid, setup, expr, skip in rows:
        ns = {}
        exec(compile(setup, rid, "exec"), ns)
        eval(expr, ns)  # must not raise: a raising row is a generator bug
        row = {"id": rid, "_setup": setup.rstrip("\n"), "expr": expr}
        if skip:
            row["_xfail"] = skip  # #599: the row RUNS and must still diverge (MANIFEST xfails)
        out.append(row)
    dst = pathlib.Path(__file__).parent / "corpus.d" / "assign_order_584.json"
    dst.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {len(out)} rows -> {dst}", file=sys.stderr)


if __name__ == "__main__":
    main()
