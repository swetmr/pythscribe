"""#493a A-M3b — the loud-row authority (plan 4.1b) and the expected-cell pin (validation V2.5), each
read from the SHIPPED compiler (`pyths numrepr-table`), with their paired controls:

* NC34 — the loud-predicate family is ONE authority: (a) a flipped `loud_pred.py` predicate
  (`oDiv2p53` keyed on `>= 2^53`) fails the fixture test; (b) a flipped fixture bit fails it; (c) a
  `loud_rows.json` row with a wildcard cell / an unknown kind / a cell id not in the table fails
  the schema test. (The Lean `#guard`s over the same fixture are L8, A-M5.)
* the generated files equal the table: `tests/pythscribe/loud_rows.json` == `pyths numrepr-table
  --format loud-rows`, `verification/numrepr-table.txt` == `--format text`.
* NC35 — the expected-cell pin: the `nc35_table_override` table (a `test-faults` build) flips
  `pow(Int,Float)` and `truediv(Bool,Int)` to Refuse → the pin goes RED, while the CPython-or-refuse
  property alone stays GREEN on those cells' witnesses (they run on the fallback) — which is why
  the pin exists.
"""
from __future__ import annotations

import copy
import json

import pytest

import loud_pred as lp
from conftest import REPO
from numrepr_lanes import compile_to, cpython, numrepr_table, pyths, run_direct, same_outcome, tf_pyths

HERE = REPO / "tests" / "pythscribe"
WITNESSES = json.loads((HERE / "loud_pred_witnesses.json").read_text(encoding="utf-8"))
LOUD_ROWS_FILE = HERE / "loud_rows.json"
TABLE_TXT = REPO / "verification" / "numrepr-table.txt"
EXPECTED = json.loads((HERE / "numrepr_expected_cells.json").read_text(encoding="utf-8"))


def _val(v: dict):
    (k, x), = v.items()
    return {"int": int, "float": float, "bool": bool, "complex": lambda _: 1j}[k](x)


def _row(r: dict):
    args = [_val(a) for a in r["args"]]
    o = r["outcome"]
    return args, (("ok", _val(o["ok"])) if "ok" in o else ("err", o["err"]))


def fixture_mismatches(pred, rows) -> list[str]:
    bad = []
    for r in rows:
        args, out = _row(r)
        if pred(r["kind"], r["op"], args, out) != r["holds"]:
            bad.append(f"{r['kind']} {r['op']}{tuple(args)} -> {out}: want holds={r['holds']}")
    return bad


def test_fixture_covers_every_kind_both_ways():
    for k in lp.KINDS:
        holds = {r["holds"] for r in WITNESSES["rows"] if r["kind"] == k}
        assert holds == {True, False}, f"{k}: needs >= 1 positive and >= 1 negative witness"


def test_loud_pred_agrees_with_the_fixture_and_kinds_are_disjoint():
    assert fixture_mismatches(lp.loud_pred, WITNESSES["rows"]) == []
    for r in WITNESSES["rows"]:
        args, out = _row(r)
        assert len(lp.holding_kinds(r["op"], args, out)) <= 1, r


def test_nc34a_a_flipped_predicate_goes_red():
    def mutant(kind, op, args, out):
        if kind == "oDiv2p53":  # `>= 2^53` instead of `> 2^53`
            ints = [lp._int(a) for a in args]
            return (op == "truediv" and all(i is not None for i in ints) and ints[1] != 0
                    and (abs(ints[0]) >= 2**53 or abs(ints[1]) >= 2**53))
        return lp.loud_pred(kind, op, args, out)

    assert fixture_mismatches(mutant, WITNESSES["rows"]), "NC34 (a) must go RED"


def test_nc34b_a_flipped_fixture_bit_goes_red():
    rows = copy.deepcopy(WITNESSES["rows"])
    rows[0]["holds"] = not rows[0]["holds"]
    assert fixture_mismatches(lp.loud_pred, rows), "NC34 (b) must go RED"


# ---------------------------------------------------------------- S1: the cross-copy differential
# Review m3b r1 S1: the two copies of `loud_pred` (Rust `numrepr_table::loud_pred`, Python
# `loud_pred.py`) must agree on GENERATED rows, not only the 25 fixture rows. The Rust side is the
# SHIPPED compiler's `pyths numrepr-table --format loud-eval` (stdin rows -> the kinds holding per row).
_INT_POOL = [0, 1, -1, 2, -2, 3, 7, -7, 2**53 - 1, 2**53, 2**53 + 1, -(2**53) - 1, 2**62, 2**63 - 1, 2**63,
             -(2**63), -(2**63) - 1, 2**64, -(2**64), 2**127 - 1, 2**127, -(2**127), 2**200, -(2**200)]
_FLOAT_POOL = [0.0, -0.0, 0.5, -1.5, 3.0, 2.0**53, 9007199254740993.0, 1e300, -1e300, float("inf"), float("-inf"),
               float("nan"), 5e-324]
_ERRS = ["IndexError", "ZeroDivisionError", "ValueError", "OverflowError", "TypeError"]


def _enc(v):
    if type(v) is bool:
        return {"bool": v}
    if type(v) is int:
        return {"int": str(v)}
    if type(v) is float:
        return {"float": repr(v)}
    return {"complex": True}


def _generated_rows(ops, n=6000, seed=493):
    import random
    rnd = random.Random(seed)

    def val():
        r = rnd.random()
        if r < 0.55:
            return rnd.choice(_INT_POOL)
        if r < 0.7:
            return rnd.choice([True, False])
        if r < 0.95:
            return rnd.choice(_FLOAT_POOL)
        return 1j

    rows = []
    for _ in range(n):
        op = rnd.choice(ops)
        args = [val() for _ in range(rnd.choice([0, 1, 2, 2, 2, 3]))]
        out = ("err", rnd.choice(_ERRS)) if rnd.random() < 0.25 else ("ok", val())
        rows.append((op, args, out))
    # directed: every fixture row, and each loud kind's boundary on both sides
    for r in WITNESSES["rows"]:
        a, o = _row(r)
        rows.append((r["op"], a, o))
    for a in (2**53, 2**53 + 1, -(2**53), -(2**53) - 1):
        for b in (3, 2**53 + 1, 0, True):
            rows.append(("truediv", [a, b], ("ok", 1.0)))
    for a, b in ((0, -1), (2, -1), (True, -1), (2, 0), (-3, -2**70)):
        rows.append(("pow", [a, b], ("ok", 0.5)))
    for o in (2**63 - 1, 2**63, -(2**63), -(2**63) - 1, 2**300, True):
        rows.append(("add", [1, 2], ("ok", o)))
    for op in ("floordiv", "mod", "subscript", "subscript_store"):
        rows += [(op, [5, 0], ("err", "ZeroDivisionError")), (op, [5, False], ("ok", 0)), (op, [1, 2], ("err", "IndexError"))]
    return rows


def _rust_holding(rows) -> list[list[str]]:
    import subprocess
    doc = {"rows": [{"op": op, "args": [_enc(a) for a in args],
                     "outcome": ({"ok": _enc(o[1])} if o[0] == "ok" else {"err": o[1]})} for op, args, o in rows]}
    r = subprocess.run([str(pyths()), "numrepr-table", "--format", "loud-eval"], input=json.dumps(doc),
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (f"the shipped pyths has no `numrepr-table --format loud-eval` (rebuild it): {r.stderr}")
    got = json.loads(r.stdout)
    assert len(got) == len(rows)
    return got


def _cross_copy_mismatches(holding, ops) -> list[str]:
    rows = _generated_rows(ops)
    rust = _rust_holding(rows)
    return [f"{op}{tuple(a)} -> {o}: rust {rk} python {holding(op, a, o)}"
            for (op, a, o), rk in zip(rows, rust) if holding(op, a, o) != rk]


def _ops(shipped_table):
    return sorted({r["op"] for r in shipped_table} | {"subscript", "subscript_store"})


def test_s1_loud_pred_cross_copy_differential(shipped_table):
    """The Rust and Python loud predicates agree on >= 6000 generated rows (every table op token +
    the subscript ops; ints past i64 / i128, bools, the float specials, complex, raised outcomes) and
    on the directed boundary rows of every kind."""
    bad = _cross_copy_mismatches(lp.holding_kinds, _ops(shipped_table))
    assert bad == [], f"{len(bad)} cross-copy mismatches, e.g. {bad[:5]}"


def test_s1_cross_copy_differential_goes_red_on_a_flipped_python_branch(shipped_table):
    """S1 paired control: flip ONE branch of the Python copy (`oIntNegPow` keyed on `b <= 0`) -> the
    differential reports mismatches (RED)."""
    def mutant(op, args, out):
        ks = {k for k in lp.KINDS if k != "oIntNegPow" and lp.loud_pred(k, op, args, out)}
        ints = [lp._int(a) for a in args]
        if op == "pow" and len(ints) == 2 and None not in ints and ints[1] <= 0 and ints[0] != 0:
            ks.add("oIntNegPow")
        return [k for k in lp.KINDS if k in ks]

    assert _cross_copy_mismatches(mutant, _ops(shipped_table)), "S1 control must go RED"


def loud_rows_problems(doc: dict, table_ids: set[str]) -> list[str]:
    bad = []
    kinds = doc.get("kinds", {})
    if set(kinds) != set(lp.KINDS) or any(lp.CHANNEL[k] != c for k, c in kinds.items()):
        bad.append(f"kinds/channels differ from loud_pred.py: {kinds}")
    for cid, ks in doc.get("rows", {}).items():
        if "*" in cid or "?" in cid:
            bad.append(f"wildcard cell id {cid!r}")
        if cid not in table_ids:
            bad.append(f"cell id {cid!r} is not a table cell")
        for k in ks:
            if k not in lp.KINDS:
                bad.append(f"{cid}: {k!r} is not a LoudKind")
    return bad


@pytest.fixture(scope="module")
def shipped_table():
    rows = [json.loads(l) for l in numrepr_table(pyths(), "json").splitlines() if l.strip()]
    return rows


def test_loud_rows_schema_and_generation(shipped_table):
    ids = {r["id"] for r in shipped_table if r["kind"] == "cell"}
    doc = json.loads(LOUD_ROWS_FILE.read_text(encoding="utf-8"))
    assert loud_rows_problems(doc, ids) == []
    assert LOUD_ROWS_FILE.read_text(encoding="utf-8").replace("\r\n", "\n") == numrepr_table(pyths(), "loud-rows")
    assert TABLE_TXT.read_text(encoding="utf-8").replace("\r\n", "\n") == numrepr_table(pyths(), "text")
    # every declared loud kind is the table's column (no extra / missing row)
    want = {r["id"]: r["loud"] for r in shipped_table if r["kind"] == "cell" and r["loud"]}
    assert doc["rows"] == want


def test_nc34c_schema_rejects_a_wildcard_unknown_kind_or_stray_id(shipped_table):
    ids = {r["id"] for r in shipped_table if r["kind"] == "cell"}
    doc = json.loads(LOUD_ROWS_FILE.read_text(encoding="utf-8"))
    for mutate in (lambda d: d["rows"].__setitem__("add(*,*)", ["oI64"]),
                   lambda d: d["rows"].__setitem__("add(Int,Int)", ["oBig"]),
                   lambda d: d["rows"].__setitem__("hypot(Float,Float)", ["oI64"])):
        m = copy.deepcopy(doc)
        mutate(m)
        assert loud_rows_problems(m, ids), "NC34 (c) must go RED"


def expected_cell_problems(table_rows: list[dict]) -> list[str]:
    cells = [r["id"] for r in table_rows if r["kind"] == "cell"]
    bad = []
    if len(cells) != EXPECTED["count"]:
        bad.append(f"cell count {len(cells)} != the pinned {EXPECTED['count']}")
    missing = sorted(set(EXPECTED["cells"]) - set(cells))
    extra = sorted(set(cells) - set(EXPECTED["cells"]))
    if missing:
        bad.append(f"pinned cells now Refuse / absent: {missing}")
    if extra:
        bad.append(f"cells not in the pin: {extra}")
    return bad


def test_expected_cell_pin_holds(shipped_table):
    assert len(EXPECTED["cells"]) == EXPECTED["count"]
    assert expected_cell_problems(shipped_table) == []


def test_nc35_flipped_cells_fail_the_pin_but_not_the_property(tmp_path):
    tf = tf_pyths()
    rows = [json.loads(l) for l in numrepr_table(tf, "json", fault="nc35_table_override").splitlines() if l.strip()]
    bad = expected_cell_problems(rows)
    assert any("pow(Int,Float)" in b and "truediv(Bool,Int)" in b for b in bad), f"NC35 must go RED: {bad}"
    # the test-faults binary without the fault is GREEN (the fault, not the binary, is RED)
    clean = [json.loads(l) for l in numrepr_table(tf, "json").splitlines() if l.strip()]
    assert expected_cell_problems(clean) == []
    # ... while the CPython-or-refuse property is GREEN on the flipped cells: refused, the
    # function is not a WASM export, and the fallback is CPython (the pin is the only witness).
    src = ("def anchor(x: int) -> int:\n    return x\n\n"
           "def f(a: int, b: float) -> float:\n    return a ** b\n\ndef g(a: bool, b: int) -> float:\n    return a / b\n")
    w = compile_to(tf, src, tmp_path, "nc35", "wasm", fault="nc35_table_override")
    assert run_direct(w, "f", ["int", "float"], "float", [2, 0.5])[0] == ("refused",)
    assert run_direct(w, "g", ["bool", "int"], "float", [True, 2])[0] == ("refused",)
    w_ok = compile_to(tf, src, tmp_path, "nc35_clean", "wasm")
    assert same_outcome(run_direct(w_ok, "f", ["int", "float"], "float", [2, 0.5])[0], cpython(src, "f", [2, 0.5])[0])
