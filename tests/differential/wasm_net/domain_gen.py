#!/usr/bin/env python3
"""domain_gen — G2 of the WASM production gate (spec 29-09-26 P2 / P3 / D1 / D2): the DERIVED
obligation set of every operator production, generated as wasm_net modules (family `domain`).

DERIVE, DON'T DECLARE (P2). The obligation set is never written by hand:

  * the PRODUCTIONS and their admitted operand classes come from the admission authority
    itself — `pyths op-table` dumps `opcells::op_cell` over every operator × operand class
    (an `Ok(cell)` row is an admitted production; an `Err` row is a pinned refusal);
  * the VALUE vocabulary (D2, closed) is declared ONCE below, per type;
  * the COMPOSITION vocabulary (D2, closed) is declared ONCE below: operand EFFECTS (an
    evaluation-counting helper that also records ORDER), NESTING contexts (every enclosing
    slot the production can sit in — admission decides which it accepts, by being called),
    and operand RELATIONS (the same object / the same value in both operands);
  * non-operator constructs (`range` step, `len`, subscripts, conversions, `math.*`,
    `sum`/`min`/`max`) are generated with `expect_wasm=None`: admission is CALLED on each and
    the admitted ones are the obligations (their refusals are pinned by the differential).

Every generated module runs on the SHIPPED build against CPython 3.14 through wasm_net
(value, exception TYPE, written-back buffers — the effect counter is a written-back buffer —
on every lane), and through the reach run (`prod_exec.py`) for region evidence (P4).

Controls (V2 c/e), both RED:
  DOMAIN_DROP_ROW="<op>:<l>:<r>"   the generator skips an admitted row  → ADMITTED-WITHOUT-OBLIGATION
                                   (`obligation_check`)
  DOMAIN_EMPTY_CLASS="<type>"      the type gets an EXPLICIT empty class list → EMPTY-CLASS-LIST
                                   (`domain_family`, for EVERY type that has a class list — a
                                   drivable one (int/float/bool) or one the control names (str):
                                   an explicit empty list is RED whether or not the type has a
                                   marshalling lane; the lane-gap pin below never excuses it)

Lane gaps are PINNED, not skipped (opus review B2). Admitted op-table rows whose operand class
the net's lanes cannot marshal (`str`, `container`: `+` StrConcat, `==`/`!=` StrEq, `not` Truth,
the Logic rows) sit outside the obligation check because `drivable()` is false for them. Their
key set is pinned in `lane_gaps_baseline.json` (`--pin-lane-gaps --reason`): a NEW admitted
undrivable row is RED (ADMITTED-UNDRIVABLE-UNPINNED), a pinned row that is no longer an admitted
undrivable row is STALE (re-pin with --reason). The pin is the loud, explicit record of the
str/container marshalling-lane gap — a test obligation in the spec's validation.md.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import wasm_net as W  # noqa: E402  (imported lazily by wasm_net.corpus; the module is loaded by then)

# ----------------------------------------------------------------------------- D2: the closed value vocabulary

VALUE_CLASSES: dict[str, dict[str, object]] = {
    "int": {"zero": 0, "one": 1, "minus_one": -1, "negative": -7,
            "pow53_minus_1": 2**53 - 1, "pow53_plus_1": 2**53 + 1, "i64_min": -(2**63), "i64_max": 2**63 - 1},
    # `plain_*`: the finite non-special values every arithmetic arm must also see (the spec's edge
    # classes alone would never execute the plain arm); recorded as the generator's addition.
    "float": {"nan": math.nan, "inf": math.inf, "neg_inf": -math.inf, "neg_zero": -0.0,
              "subnormal": 5e-324, "huge": 1e308, "plain_pos": 2.5, "plain_neg": -1.5},
    "bool": {"true": True, "false": False},
}
STEP_LEN_CLASSES = {"zero": 0, "one": 1, "negative": -3, "overflow": 2**63 - 1, "underflow": -(2**63)}
# small operand sets for the COMPOSITION rows (they check order / multiplicity / nesting, not values)
SMALL = {"int": [3, -7], "float": [2.5, -1.5], "bool": [True, False]}
ZERO = {"int": "0", "float": "0.0", "bool": "False"}
# container lengths: empty, one, a boundary length (the lowering's element chunking is exercised
# by the embedded-class lists; see the obligation note in kg_consult/KG_CONSULT_wasmgate.md)
BOUNDARY_LEN = 4

if os.environ.get("DOMAIN_EMPTY_CLASS"):
    VALUE_CLASSES[os.environ["DOMAIN_EMPTY_CLASS"]] = {}  # the V2(e) control

# Opnd class name (opcells::Opnd::name) -> the net's parameter types that carry it; None = no lane
OPND_TYPES: dict[str, list[str] | None] = {
    "bool": ["bool"], "int": ["int"], "float": ["float"],
    "list": ["list[int]", "list[float]", "list[bool]"],
    "str": None, "container": None,
}
OP_NAMES = {"+": "add", "-": "sub", "*": "mul", "/": "truediv", "//": "floordiv", "%": "mod", "**": "pow",
            "@": "matmul", "==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge",
            "and": "and", "or": "or", "in": "in", "not in": "not_in", "is": "is", "is not": "is_not",
            "&": "bitand", "|": "bitor", "^": "bitxor", "<<": "shl", ">>": "shr", "not": "not", "~": "bitnot",
            "??": "nullish", "|>": "pipeline"}
NOT_PYTHON = {"??", "|>"}  # PythScribe-only spellings: CPython cannot be the oracle for them


# ----------------------------------------------------------------------------- the authority

_TABLE: dict[str, list[dict]] = {}


def op_table(pyths: Path | str) -> list[dict]:
    """`pyths op-table`: one dict per (site, op, l, r) with `cell` (admitted) or `reason` (refused)."""
    key = str(pyths)
    if key not in _TABLE:
        r = subprocess.run([str(pyths), "op-table"], capture_output=True, text=True, encoding="utf-8", check=False)
        if r.returncode != 0 or not r.stdout.strip():
            raise SystemExit(f"[domain_gen] `{pyths} op-table` failed ({r.returncode}): {r.stderr.strip()[:300]}")
        rows = [json.loads(line) for line in r.stdout.splitlines() if line.strip()]
        for row in rows:
            row["key"] = f"{row['op']}:{row['l']}:{row['r'] or '-'}"
        _TABLE[key] = rows
    return _TABLE[key]


def drivable(row: dict) -> bool:
    return OPND_TYPES.get(row["l"]) is not None and (row["r"] is None or OPND_TYPES.get(row["r"]) is not None) \
        and row["op"] not in NOT_PYTHON


def lane_gaps(pyths) -> list[dict]:
    """Admitted rows the lanes cannot drive (no marshaling for the operand class) — owed, not skipped."""
    return [r for r in op_table(pyths) if r["cell"] and not drivable(r)]


LANE_GAPS_PIN = HERE / "lane_gaps_baseline.json"


def lane_gap_check(pyths) -> list[str]:
    """The pinned undrivable-admitted key set (B2): every admitted row `drivable()` skips must be
    pinned in `lane_gaps_baseline.json`; a pinned row that is no longer admitted-and-undrivable is
    STALE. Prints the gap loudly on every run. Returns the problems (empty = pin matches)."""
    now = {r["key"]: r["cell"] for r in lane_gaps(pyths)}
    if not LANE_GAPS_PIN.exists():
        return [f"LANE-GAP-PIN-MISSING — {len(now)} admitted undrivable row(s) and no {LANE_GAPS_PIN.name} "
                f"(pin with `domain_gen.py --pin-lane-gaps --reason TEXT`)"]
    pin = json.loads(LANE_GAPS_PIN.read_text(encoding="utf-8"))
    pinned = pin.get("keys", {})
    by_class: dict[str, list[str]] = {}
    for k in now:
        by_class.setdefault(k.split(":")[1], []).append(k)
    print(f"[domain_gen] LANE GAP (pinned, owed): {len(now)} admitted op-table rows outside the obligation check — "
          + ", ".join(f"{c}={len(v)}" for c, v in sorted(by_class.items())) + f" (see {LANE_GAPS_PIN.name})")
    problems = []
    new = sorted(k for k in now if k not in pinned)
    stale = sorted(k for k in pinned if k not in now)
    changed = sorted(k for k in now if k in pinned and pinned[k] != now[k])
    if new:
        problems.append(f"ADMITTED-UNDRIVABLE-UNPINNED — {len(new)} admitted row(s) the lanes cannot drive and the pin "
                        f"does not list (a NEW gap: drive it or pin it with --reason): {new[:20]}")
    if stale:
        problems.append(f"STALE-LANE-GAP — {len(stale)} pinned row(s) no longer admitted-and-undrivable "
                        f"(re-pin deliberately with `--pin-lane-gaps --reason`): {stale[:20]}")
    if changed:
        problems.append(f"LANE-GAP-CELL-CHANGED — {len(changed)} pinned row(s) admitted by a different cell than pinned: "
                        f"{[(k, pinned[k], now[k]) for k in changed[:10]]}")
    return problems


def pin_lane_gaps(pyths, reason: str) -> None:
    import datetime as dt
    now = {r["key"]: r["cell"] for r in lane_gaps(pyths)}
    old = json.loads(LANE_GAPS_PIN.read_text(encoding="utf-8")) if LANE_GAPS_PIN.exists() else {"keys": {}, "repins": []}
    entry = {"date": dt.date.today().isoformat(), "reason": reason,
             "added": sorted(k for k in now if k not in old["keys"]), "removed": sorted(k for k in old["keys"] if k not in now)}
    out = {"_note": "WASM production gate G2 (spec 29-09-26 P2; opus review B2): the admitted op-table rows whose operand "
                    "class the wasm_net lanes cannot marshal (no str/container lane), so `obligation_check` cannot drive "
                    "them. PINNED so the gap is explicit and loud: a new such row is RED, a removed one is STALE "
                    "(re-pin with `domain_gen.py --pin-lane-gaps --reason`). Closing the gap = adding the lane, then this "
                    "file empties. Keys are `<op>:<l>:<r>`; values are the admitting cell.",
           "keys": dict(sorted(now.items())), "repins": old.get("repins", []) + [entry]}
    LANE_GAPS_PIN.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"[domain_gen] lane-gap pin written: {len(now)} keys (+{len(entry['added'])} / -{len(entry['removed'])})")


# ----------------------------------------------------------------------------- values

def class_values(t: str) -> list:
    """Every value of type `t`'s vocabulary; for list[T]: empty, one element per scalar class
    (each class EMBEDDED), and a boundary-length list of every class."""
    if t.startswith("list["):
        et = t[5:-1]
        cls = list(VALUE_CLASSES[et].values())
        if not cls:
            raise SystemExit(f"[domain_gen] EMPTY-CLASS-LIST: type `{et}` has no value classes (P2: every admitted type needs a non-empty class list)")
        out: list = [[]] + [[v] for v in cls]
        out.append((cls * BOUNDARY_LEN)[:BOUNDARY_LEN] if len(cls) >= BOUNDARY_LEN else cls * BOUNDARY_LEN)
        return out
    cls = list(VALUE_CLASSES[t].values())
    if not cls:
        raise SystemExit(f"[domain_gen] EMPTY-CLASS-LIST: type `{t}` has no value classes (P2: every admitted type needs a non-empty class list)")
    return cls


def small(t: str) -> list:
    if t.startswith("list["):
        et = t[5:-1]
        return [[SMALL[et][0]], [SMALL[et][0], SMALL[et][1]]]
    return SMALL[t]


def elem_type(t: str) -> str:
    return t[5:-1] if t.startswith("list[") else t


def ret_type(row: dict, l: str, r: str | None) -> str | None:
    """The result annotation the production gets (None = sunk; see the ListRepeat sink)."""
    cell = row["cell"]
    if cell in ("Truth", "NumCompare", "ListCompare", "BoolBits", "StrEq"):
        return "bool"
    if cell == "BoolUnary":
        return "int"
    if cell == "Numeric":
        if r is None:
            return l
        if row["op"] == "/" or "float" in (l, r):
            return "float"
        return "int"
    if cell == "Logic":
        return l if l == r else ("float" if "float" in (l, r) else "int")
    if cell == "ListRepeat":
        return "int"  # `len(a * n)`: the net returns scalars
    return None


def pow_ok(x, y) -> bool:
    # a negative base with a FRACTIONAL exponent is complex in Python: outside the kernel domain
    fractional = isinstance(y, float) and math.isfinite(y) and y != math.floor(y)
    return not (fractional and float(x) < 0)


def pair_ok(op: str, x, y) -> bool:
    """Operand pairs outside the kernel domain: a complex `**` result, and an int exponent / shift
    count beyond 70 (CPython would compute a 2**63-digit integer -- minutes per call -- while the
    i64 lowering raises; the bounded class witnesses `2**53+1 ** 1`, `x << 64` stay)."""
    if op == "**" and not pow_ok(x, y):
        return False
    if op in ("**", "<<") and isinstance(y, int) and not isinstance(y, bool) and abs(y) > 70:
        return False
    return True


# ----------------------------------------------------------------------------- templates

def expr(op: str, l: str, r: str | None, a: str = "a", b: str = "b", cell: str | None = None) -> str:
    if r is None:
        return f"not {a}" if op == "not" else f"{op}{a}"
    if cell == "ListRepeat":
        return f"len({a} {op} {b})"
    return f"{a} {op} {b}"


def contexts(E: str, RT: str, params: str, ptypes: list[str], small_calls: list[list], mod_lines: list[str],
             fns: list, prefix: str, needs_ident: set[str], sfx: str = "") -> None:
    """Every NESTING context of the production (P2): admission is CALLED on each (expect_wasm=None);
    the admitted ones are obligations compared against CPython."""
    Z = ZERO[RT]
    rows = [
        ("store", "", [], f"    t = {E}\n    return t", RT),
        ("chain", "", [], f"    x = y = {E}\n    return x", RT),
        ("arg", "", [], f"    return ident_{RT}({E})", RT),
        ("cond", "", [], f"    if {E}:\n        return 1\n    return 0", "int"),
        ("whilecond", "", [], f"    k = 0\n    while {E}:\n        k = k + 1\n        break\n    return k", "int"),
        ("loopbody", "", [], f"    t = {Z}\n    for i in range(2):\n        t = {E}\n    return t", RT),
        ("trybody", "", [], f"    try:\n        t = {E}\n    except ZeroDivisionError:\n        return {Z}\n    return t", RT),
        ("shortcircuit", f", c: {RT}", [RT], f"    return ({E}) or c", RT),
        ("ternary", f", f: bool, c: {RT}", ["bool", RT], f"    return ({E}) if f else c", RT),
        ("substore", f", xs: list[{RT}]", [f"list[{RT}]"], f"    xs[0] = {E}\n    return xs[0]", RT),
    ]
    if RT == "int":
        rows.append(("storeindex", ", xs: list[int]", ["list[int]"], f"    xs[{E}] = 1\n    return xs[0]", "int"))
    for name, extra_params, extra_types, body, ret in rows:
        if name == "arg":
            needs_ident.add(RT)
        mod_lines.append(f"def {prefix}{name}{sfx}({params}{extra_params}) -> {ret}:\n{body}\n")
        extra_vals = []
        for et in extra_types:
            if et == "bool":
                extra_vals.append([True, False])
            elif et.startswith("list["):
                extra_vals.append([[0 if et == "list[int]" else (0.0 if et == "list[float]" else False)] * 3])
            else:
                extra_vals.append([small(et)[0]])
        calls = [c + [W.enc(v) for v in extras] for c in small_calls
                 for extras in _product(extra_vals)]
        fns.append(W.Fn(f"{prefix}{name}{sfx}", ptypes + extra_types, ret, calls, expect_wasm=None))


def _product(lists: list[list]) -> list[list]:
    out: list[list] = [[]]
    for lst in lists:
        out = [o + [v] for o in out for v in lst]
    return out


def tick_name(t: str) -> str:
    return "tick_" + elem_type(t) if not t.startswith("list[") else "tick_" + t[5:-1] + "_list"


HELPERS = {
    "int": "def tick_int(c: list[int], v: int, tag: int) -> int:\n    c[0] = c[0] * 10 + tag\n    return v\n",
    "float": "def tick_float(c: list[int], v: float, tag: int) -> float:\n    c[0] = c[0] * 10 + tag\n    return v\n",
    "bool": "def tick_bool(c: list[int], v: bool, tag: int) -> bool:\n    c[0] = c[0] * 10 + tag\n    return v\n",
}
IDENT = {t: f"def ident_{t}(v: {t}) -> {t}:\n    return v\n" for t in ("int", "float", "bool")}


# ----------------------------------------------------------------------------- the family

def admitted_modules(pyths) -> list[W.Module]:
    """One module per admitted, drivable (op, l-type, r-type): the value vocabulary through the
    plain production, every nesting context, the effect-order row and the relation rows."""
    mods: list[W.Module] = []
    by_op: dict[str, tuple[list[str], list, set[str]]] = {}
    drop = os.environ.get("DOMAIN_DROP_ROW")  # the V2(c) control
    for row in op_table(pyths):
        if not row["cell"] or not drivable(row) or row["key"] == drop:
            continue
        lts = OPND_TYPES[row["l"]]
        rts = OPND_TYPES[row["r"]] if row["r"] else [None]
        per_op = by_op.setdefault(OP_NAMES[row["op"]], ([], [], set()))
        for lt in lts:
            for rt in rts:
                if lt.startswith("list[") and rt and rt.startswith("list[") and lt != rt:
                    continue  # heterogeneous element types: the lanes marshal one element type per list pair
                helpers, lines, fns = _production(row, lt, rt)
                per_op[2].update(helpers)
                per_op[0].extend(lines)
                per_op[1].extend(fns)
    for opn, (lines, fns, helpers) in by_op.items():
        mods.append(W.Module("domain", f"dom_{opn}", "\n".join(sorted(helpers) + lines), fns))
    return mods


def _tname(t: str | None) -> str:
    return "" if t is None else t.replace("list[", "list_").replace("]", "")


def sfx_of(lt: str, rt: str | None) -> str:
    return f"_{_tname(lt)}" + (f"_{_tname(rt)}" if rt else "")


def logic_admits(lt: str, rt: str | None) -> bool:
    """#493a M1/D1: an and/or (`Logic` cell) production is admitted only when both operands are
    the SAME scalar repr (int/int, float/float, bool/bool). A Mixed pair (the value would be a
    union of reprs) or a list operand (the value would be a list) is refused by design."""
    return rt is not None and lt == rt and not lt.startswith("list[")


def plain_types(row_id: str) -> tuple[str, str | None]:
    """The operand types of a `p_plain<sfx>` row id (the inverse of `sfx_of`)."""
    toks = row_id.split("::p_plain_")[1].split("_")
    out, i = [], 0
    while i < len(toks):
        if toks[i] == "list":
            out.append(f"list[{toks[i + 1]}]")
            i += 2
        else:
            out.append(toks[i])
            i += 1
    return out[0], (out[1] if len(out) > 1 else None)


def _production(row: dict, lt: str, rt: str | None) -> tuple[set[str], list[str], list]:
    """(helpers, source lines, fns) of one admitted (op, l-type, r-type) production; every function
    name carries the type suffix so one module per OPERATOR holds every type pair."""
    op, cell = row["op"], row["cell"]
    opn = OP_NAMES[op]
    sfx = sfx_of(lt, rt)
    name = f"dom_{opn}"
    RT = ret_type(row, elem_type(lt) if lt.startswith("list[") else lt, None if rt is None else (elem_type(rt) if rt.startswith("list[") else rt))
    if RT is None:
        raise SystemExit(f"[domain_gen] no return type for cell {cell} ({row['key']}): the cell→template map lacks it (P6)")
    E = expr(op, lt, rt, cell=cell)
    lines: list[str] = []
    fns: list[W.Fn] = []
    helpers: set[str] = set()
    needs_ident: set[str] = set()
    unary = rt is None
    params = f"a: {lt}" + ("" if unary else f", b: {rt}")
    ptypes = [lt] + ([] if unary else [rt])
    # P2 value vocabulary: the full class product through the plain production
    va = class_values(lt)
    vb = class_values(rt) if rt else None
    if unary:
        plain_calls = [[W.enc(x)] for x in va]
    else:
        pairs = [(x, y) for x in va for y in vb if pair_ok(op, x, y)]
        plain_calls = [[W.enc(x), W.enc(y)] for x, y in pairs]
    lines.append(f"def p_plain{sfx}({params}) -> {RT}:\n    return {E}\n")
    # G3 M0 (5): the plain production's admission expectation is DERIVED from the op-table cell
    # (rule, not count): a `Logic` (and/or) cell with a Mixed / list operand pair is refused by
    # design (#493a M1/D1); every other admitted cell is expected admitted.
    fns.append(W.Fn(f"p_plain{sfx}", ptypes, RT, plain_calls,
                    expect_wasm=logic_admits(lt, rt) if cell == "Logic" else True))
    # composition: nesting contexts over the small operand set
    sa, sb = small(lt), (small(rt) if rt else None)
    small_calls = [[W.enc(x)] for x in sa] if unary else [[W.enc(x), W.enc(y)] for x in sa for y in sb if pair_ok(op, x, y)]
    contexts(E, RT, params, ptypes, small_calls, lines, fns, "c_", needs_ident, sfx)
    # composition: operand EFFECTS — order and multiplicity through a written-back counter
    if not lt.startswith("list[") and (rt is None or not rt.startswith("list[")):
        ta, tb = tick_name(lt), (tick_name(rt) if rt else None)
        EE = expr(op, lt, rt, a=f"{ta}(c, a, 1)", b=(f"{tb}(c, b, 2)" if rt else "b"), cell=cell)
        lines.append(f"def e_order{sfx}({params}, c: list[int]) -> {RT}:\n    return {EE}\n")
        fns.append(W.Fn(f"e_order{sfx}", ptypes + ["list[int]"], RT, [c + [W.enc([0])] for c in small_calls], expect_wasm=None))
        helpers |= {HELPERS[elem_type(lt)]} | ({HELPERS[elem_type(rt)]} if rt else set())
    # composition: operand RELATIONS
    if not unary and lt == rt:
        lines.append(f"def r_same_object{sfx}(a: {lt}) -> {RT}:\n    return {expr(op, lt, rt, a='a', b='a', cell=cell)}\n")
        fns.append(W.Fn(f"r_same_object{sfx}", [lt], RT, [[W.enc(x)] for x in va if pair_ok(op, x, x)], expect_wasm=None))
        if lt.startswith("list["):
            # the same list object in both operands (identity before equality: `[nan] == [nan]`)
            fns.append(W.Fn(f"r_alias{sfx}", ptypes, RT, [[W.enc(x), W.enc(x)] for x in va],
                               expect_wasm=logic_admits(lt, rt) if cell == "Logic" else True, alias=[(0, 1)]))  # G3 M0 (5) rule
            lines.append(f"def r_alias{sfx}({params}) -> {RT}:\n    return {E}\n")
        else:
            fns.append(W.Fn(f"r_same_value{sfx}", ptypes, RT, [[W.enc(x), W.enc(x)] for x in va if pair_ok(op, x, x)], expect_wasm=None))
            lines.append(f"def r_same_value{sfx}({params}) -> {RT}:\n    return {E}\n")
    helpers |= {IDENT[t] for t in needs_ident}
    for f in fns:
        assert f.calls, f"{name}::{f.name} has no calls"
    return helpers, lines, fns


def refused_modules(pyths) -> list[W.Module]:
    """The `Err` rows over drivable classes: one module per (l, r) pair; every refused operator is a
    function admission MUST refuse (`expect_wasm=False`); CPython's TypeError is the JS-lane oracle."""
    groups: dict[tuple, list[dict]] = {}
    for row in op_table(pyths):
        if row["cell"] or not drivable(row):
            continue
        groups.setdefault((row["l"], row["r"]), []).append(row)
    mods = []
    for (l, r), rows in sorted(groups.items(), key=lambda kv: str(kv[0])):
        lt = OPND_TYPES[l][0]
        rt = OPND_TYPES[r][0] if r else None
        lines, fns = [], []
        for row in rows:
            opn = OP_NAMES[row["op"]]
            params = f"a: {lt}" + ("" if rt is None else f", b: {rt}")
            E = expr(row["op"], lt, rt)
            lines.append(f"def r_{opn}({params}) -> float:\n    return float({E})\n")
            calls = [[W.enc(x)] for x in small(lt)] if rt is None else [[W.enc(x), W.enc(y)] for x in small(lt) for y in small(rt)]
            fns.append(W.Fn(f"r_{opn}", [lt] + ([] if rt is None else [rt]), "float", calls, expect_wasm=False))
        mods.append(W.Module("domain", f"dom_refused_{_tname(lt)}" + (f"_{_tname(rt)}" if rt else ""), "\n".join(lines), fns))
    return mods


def construct_module() -> W.Module:
    """Non-operator constructs (D1: calls, loops, subscripts, conversions, `math.*`, aggregates):
    admission is CALLED on each (`expect_wasm=None`); every admitted one is an obligation."""
    I, F = class_values("int"), class_values("float")
    LI, LF = class_values("list[int]"), class_values("list[float]")
    steps = list(STEP_LEN_CLASSES.values())
    src = '''import math

def rng_step(n: int, s: int) -> int:
    t = 0
    for i in range(0, n, s):
        t = t + 1
    return t

def rng_len(n: int) -> int:
    t = 0
    for i in range(n):
        t = t + i
    return t

def len_of(xs: list[int]) -> int:
    return len(xs)

def sub_load(xs: list[int], i: int) -> int:
    return xs[i]

def sub_store(xs: list[float], i: int, v: float) -> float:
    xs[i] = v
    return xs[i]

def conv_int(x: float) -> int:
    return int(x)

def conv_float(a: int) -> float:
    return float(a)

def conv_bool_f(x: float) -> bool:
    return bool(x)

def conv_bool_i(a: int) -> bool:
    return bool(a)

def m_sqrt(x: float) -> float:
    return math.sqrt(x)

def m_log(x: float) -> float:
    return math.log(x)

def m_exp(x: float) -> float:
    return math.exp(x)

def m_asin(x: float) -> float:
    return math.asin(x)

def m_floor(x: float) -> int:
    return math.floor(x)

def m_ceil(x: float) -> int:
    return math.ceil(x)

def m_fabs(x: float) -> float:
    return math.fabs(x)

def agg_sum(xs: list[float]) -> float:
    return sum(xs)

def agg_min(xs: list[int]) -> int:
    return min(xs)

def agg_max(xs: list[float]) -> float:
    return max(xs)
'''
    N = [0, 5, -5]
    fns = [
        W.Fn("rng_step", ["int", "int"], "int", [[W.enc(n), W.enc(s)] for n in N for s in steps], expect_wasm=None),
        W.Fn("rng_len", ["int"], "int", [[W.enc(n)] for n in N + [1]], expect_wasm=None),
        W.Fn("len_of", ["list[int]"], "int", [[W.enc(x)] for x in LI], expect_wasm=None),
        W.Fn("sub_load", ["list[int]", "int"], "int", [[W.enc([1, 2, 3]), W.enc(i)] for i in I], expect_wasm=None),
        W.Fn("sub_store", ["list[float]", "int", "float"], "float",
             [[W.enc([0.0, 0.0, 0.0]), W.enc(i), W.enc(v)] for i in I for v in F], expect_wasm=None),
        W.Fn("conv_int", ["float"], "int", [[W.enc(x)] for x in F], expect_wasm=None),
        W.Fn("conv_float", ["int"], "float", [[W.enc(a)] for a in I], expect_wasm=None),
        W.Fn("conv_bool_f", ["float"], "bool", [[W.enc(x)] for x in F], expect_wasm=None),
        W.Fn("conv_bool_i", ["int"], "bool", [[W.enc(a)] for a in I], expect_wasm=None),
        W.Fn("m_sqrt", ["float"], "float", [[W.enc(x)] for x in F], expect_wasm=None),
        W.Fn("m_log", ["float"], "float", [[W.enc(x)] for x in F + [0.0]], expect_wasm=None),
        W.Fn("m_exp", ["float"], "float", [[W.enc(x)] for x in F], expect_wasm=None),
        W.Fn("m_asin", ["float"], "float", [[W.enc(x)] for x in F], expect_wasm=None),
        W.Fn("m_floor", ["float"], "int", [[W.enc(x)] for x in F], expect_wasm=None),
        W.Fn("m_ceil", ["float"], "int", [[W.enc(x)] for x in F], expect_wasm=None),
        W.Fn("m_fabs", ["float"], "float", [[W.enc(x)] for x in F], expect_wasm=None),
        W.Fn("agg_sum", ["list[float]"], "float", [[W.enc(x)] for x in LF + [[1e16, 1.0, -1e16]]], expect_wasm=None),
        W.Fn("agg_min", ["list[int]"], "int", [[W.enc(x)] for x in LI], expect_wasm=None),
        W.Fn("agg_max", ["list[float]"], "float", [[W.enc(x)] for x in LF], expect_wasm=None),
    ]
    return W.Module("domain", "dom_constructs", src, fns)


def domain_family(pyths) -> list[W.Module]:
    # P2 / V2(e): every type that HAS a class list has a NON-EMPTY one — the drivable ones (int/float/
    # bool) and any type the DOMAIN_EMPTY_CLASS control names (an EXPLICIT empty list is RED whether or
    # not the type has a lane; the lane-gap pin records the str/container gap, it never excuses this).
    for t, cls in VALUE_CLASSES.items():
        if not cls:
            n_rows = sum(1 for r in op_table(pyths) if r["cell"] and t in (r["l"], r["r"]))
            lane = "drivable" if OPND_TYPES.get(t) is not None else f"NO lane (its {n_rows} admitted rows are pinned lane gaps)"
            raise SystemExit(f"[domain_gen] EMPTY-CLASS-LIST: type `{t}` has an explicit EMPTY class list — P2: every admitted "
                             f"type needs a non-empty class list ({lane}; admitted by {n_rows} op-table rows)")
        class_values(t)
    return admitted_modules(pyths) + refused_modules(pyths) + [construct_module()]


# ----------------------------------------------------------------------------- the obligation check (V2 c)

def obligation_check(rows_by_id: dict, pyths) -> list[str]:
    """Every admitted, drivable table row must have its generated plain production IN THE RUN
    (a row admission accepts with no generated obligation is RED), and every refused row must
    have its pinned-refusal function. Returns the problems (empty = ok)."""
    problems = lane_gap_check(pyths)  # B2: the undrivable admitted rows are pinned, never silently skipped
    for row in op_table(pyths):
        if not drivable(row):
            continue
        lts = OPND_TYPES[row["l"]]
        rts = OPND_TYPES[row["r"]] if row["r"] else [None]
        if row["cell"]:
            for lt in lts:
                for rt in rts:
                    if lt.startswith("list[") and rt and rt.startswith("list[") and lt != rt:
                        continue
                    rid = f"dom_{OP_NAMES[row['op']]}::p_plain{sfx_of(lt, rt)}"
                    if rid not in rows_by_id:
                        problems.append(f"ADMITTED-WITHOUT-OBLIGATION — op-table admits {row['key']} ({row['cell']}) but the run has no generated row {rid}")
        else:
            lt = OPND_TYPES[row["l"]][0]
            rt = OPND_TYPES[row["r"]][0] if row["r"] else None
            rid = f"dom_refused_{_tname(lt)}" + (f"_{_tname(rt)}" if rt else "") + f"::r_{OP_NAMES[row['op']]}"
            if rid not in rows_by_id:
                problems.append(f"REFUSAL-WITHOUT-ROW — op-table refuses {row['key']} but the run has no pinned-refusal row {rid}")
    return problems


def d3_tag(row_id: str) -> str:
    """The D3 class of a generated RED row (the baseline `tags` entry); G3 closes these."""
    name = row_id.split("::")[0]
    fn = row_id.split("::")[-1]
    if fn.startswith("m_"):
        return "G2-D3:math-domain"
    if name == "dom_pow":
        return "G2-D3:float-pow"
    if fn.startswith("rng_"):
        return "G2-D3:range-step"
    if name == "dom_mul" and "_list_" in fn:
        return "G2-D3:list-repeat-count"
    if name in ("dom_eq", "dom_ne", "dom_lt", "dom_le", "dom_gt", "dom_ge") and "_list_" in fn:
        return "G2-D3:list-identity"
    if fn in ("conv_int", "agg_sum", "agg_min", "agg_max", "sub_load", "sub_store", "len_of"):
        return "G2-D3:construct-edge"
    if fn == "e_order":
        return "G2-D3:effect-order"
    if fn.startswith("c_"):
        return "G2-D3:nesting"
    return "G2-D3:value-class"


if __name__ == "__main__":
    pyths = Path(os.environ.get("PYTHS_BIN") or W.PYTHS)
    if "--pin-lane-gaps" in sys.argv:
        if "--reason" not in sys.argv or sys.argv.index("--reason") + 1 >= len(sys.argv):
            raise SystemExit("[domain_gen] --pin-lane-gaps requires --reason TEXT")
        reason = sys.argv[sys.argv.index("--reason") + 1]
        # review note (opus delta review, 2026-10-09): an EMPTY / whitespace-only reason is refused -- the pin is the
        # loud, explicit record of the owed lanes, and `--reason ""` would record nothing while passing the flag check.
        if not reason.strip():
            raise SystemExit("[domain_gen] --pin-lane-gaps requires a NON-EMPTY --reason TEXT")
        pin_lane_gaps(pyths, reason)
        raise SystemExit(0)
    if "--check-lane-gaps" in sys.argv:
        probs = lane_gap_check(pyths)
        for pr in probs:
            print(f"[domain_gen] FAIL: {pr}")
        raise SystemExit(1 if probs else 0)
    mods = domain_family(pyths)
    n_calls = sum(len(f.calls) for m in mods for f in m.fns)
    gaps = lane_gaps(pyths)
    print(f"[domain_gen] {len(mods)} modules, {sum(len(m.fns) for m in mods)} functions, {n_calls} calls; "
          f"table rows={len(op_table(pyths))} admitted={sum(1 for r in op_table(pyths) if r['cell'])} "
          f"lane-gaps(admitted, undrivable)={len(gaps)}")
    for g in gaps:
        print(f"  gap {g['key']} ({g['cell']})")
