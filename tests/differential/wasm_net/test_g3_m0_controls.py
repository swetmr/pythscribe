"""G3 M0 paired negative controls (PLAN_wasm_gate_g3 §4 M0): each M0 gate goes RED when its
property is bypassed. Pure (no compile, no node): the rows are real rows of the M0 re-baseline
run, frozen in `g3_m0_fixture.json` (full notes, state, exec), plus synthetic V8 cases.

    python -m pytest tests/differential/wasm_net/test_g3_m0_controls.py -q
"""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import g3_classes  # noqa: E402
import wasm_net  # noqa: E402

FIX = json.loads((HERE / "g3_m0_fixture.json").read_text(encoding="utf-8"))
ROWS = FIX["rows"]
BY_ID = {r["id"]: r for r in ROWS}


def _cap(notes: list[str], k: int) -> list[str]:
    """The pre-M0 truncation: the first k mismatch notes PER ARM."""
    seen: dict[str, int] = {}
    out = []
    for n in notes:
        arm = n.split(":", 1)[0]
        seen[arm] = seen.get(arm, 0) + 1
        if seen[arm] <= k:
            out.append(n)
    return out


def test_full_notes_show_the_pow_value_note_and_cap3_hides_it():
    """M0 (2) + control 1: from the FULL note set the plain `**` row is SILENT-VALUE (the 2.5**2.5
    1-ulp is its 7th note); truncating back to 3 notes per arm flips it (the F2(a) defect)."""
    notes = BY_ID["dom_pow::p_plain_float_float"]["notes"]
    assert any("2.5, 2.5" in n and "value " in n for n in notes), "non-vacuity: the witness note"
    assert wasm_net.d3_severity(notes) == "SILENT-VALUE"
    assert wasm_net.d3_severity(_cap(notes, 3)) != "SILENT-VALUE", "control: the 3-note cap must flip it"


def test_missing_raise_is_silent_and_the_legacy_classifier_fails_the_drill():
    """M0 (2) + control 2: `err(X) != ok(v)` is SILENT-MISSING-RAISE (F2(b)); the pre-G3 classifier
    (a missing raise counted LOUD) fails the severity drill on the same rows."""
    mr = [r for r in ROWS if r["red"] and any(re.search(r"err\([^)]*\) != ok\(", n) for n in r["notes"])
                                             and not any("value " in n or "lists-after" in n for n in r["notes"])]
    assert mr, "non-vacuity: the fixture carries a pure missing-raise row"
    assert g3_classes.severity_drill(ROWS) == []
    assert g3_classes.severity_drill(ROWS, classify=wasm_net.d3_severity_legacy), "control: the legacy classifier must go RED"


def test_attribution_check_and_its_control():
    """M0 (3) + control 4: every RED arm names its executing arm; dropping the field is RED."""
    assert g3_classes.attribution_check(ROWS) == []
    stripped = copy.deepcopy(ROWS)
    for r in stripped:
        r["exec"] = {}
    assert g3_classes.attribution_check(stripped), "control: rows without the arm field must go RED"


def test_twin_attribution_is_read_from_the_settle_outcome():
    """N5: a glue-lane mismatch the exact JS twin produced is attributed `twin`, not `wasm`."""
    assert wasm_net.exec_arm("glue", {"kind": "ok", "arm": "twin"}, True) == "twin"
    assert wasm_net.exec_arm("glue", {"kind": "ok"}, True) == "wasm"
    assert wasm_net.exec_arm("glue", {"kind": "ok"}, False) == "plain-js"
    # the `exact` arm (the glue's internal `__pyx$<name>`) settles through the same settleCall
    assert wasm_net.exec_arm("exact", {"kind": "ok", "arm": "twin"}, True) == "twin"
    assert wasm_net.exec_arm("exact", {"kind": "ok"}, True) == "wasm"
    assert wasm_net.exec_arm("exact", {"kind": "ok"}, False) == "plain-js"
    assert wasm_net.exec_arm("pip", {"kind": "ok", "arm": "cpython"}, True) == "cpython"
    assert wasm_net.exec_arm("js", {"kind": "ok"}, True) == "plain-js"


def _row(rid, js="ok", direct="ok", glue="RED", notes=("glue: call#0 [1]: value 1 != 2",)):
    return {"id": rid, "red": True, "notes": list(notes), "exec": {"glue": ["wasm"]},
            "state": {"js": {"status": js}, "glue": {"status": glue}, "direct": {"status": direct}, "pip": {"status": "ok"}}}


def test_v8_quarantine_rules_and_controls():
    """M0 (4) + control 3 (+ r2 obligation 3, `fnshape:`): a construct quarantine closes only a
    construct row whose JS arm is GREEN; a boundary row given a construct quarantine is RED; a
    `fnshape:` closure whose shape the net's admission still admits is RED."""
    construct = _row("dom_add::c_x")                       # classes -> tag:..., construct
    boundary = _row("dom_or::c_arg_list_float_float")      # C2 -> boundary
    js_red = _row("dom_sub::c_y", js="RED")
    shaped_refused = _row("dom_mul::c_z", direct="refused(expected)")
    shaped_admitted = _row("dom_mul::c_w", direct="RED")
    rows = [construct, boundary, js_red, shaped_refused, shaped_admitted]
    g3 = g3_classes.g3_rows(rows, {})
    assert g3["dom_or::c_arg_list_float_float"]["cell_kind"] == "boundary"
    assert g3_classes.v8_check(rows, {"dom_add::c_x": "construct", "dom_mul::c_z": "fnshape:list-mul"}, g3) == []
    assert g3_classes.v8_check(rows, {"dom_or::c_arg_list_float_float": "construct"}, g3), "boundary + construct quarantine"
    assert g3_classes.v8_check(rows, {"dom_sub::c_y": "construct"}, g3), "Q4: quarantine over a RED JS arm"
    assert g3_classes.v8_check(rows, {"dom_mul::c_w": "fnshape:list-mul"}, g3), "fnshape while still admitted"


def test_every_red_fixture_row_has_a_cell_kind_and_class():
    g3 = g3_classes.g3_rows(ROWS, FIX.get("tags", {}))
    for r in ROWS:
        if r["red"]:
            v = g3[r["id"]]
            assert v["cell_kind"] in ("construct", "boundary") and v["classes"], r["id"]


def test_mixed_and_or_expectation_is_derived_from_the_cell():
    """M0 (5): and/or `p_plain` admission expectation is the `Logic` cell rule, not a count."""
    import domain_gen
    assert domain_gen.logic_admits("float", "float") and domain_gen.logic_admits("int", "int")
    assert not domain_gen.logic_admits("float", "int")
    assert not domain_gen.logic_admits("list[int]", "list[int]")
    assert domain_gen.plain_types("dom_and::p_plain_float_list_int") == ("float", "list[int]")


def _c1_row(rid: str = "dom_mul::c1_witness") -> dict:
    """A synthetic RED row carrying class C1 (an int list element written back as float bits)."""
    return {"id": rid, "red": True, "arms": {}, "state": {"glue": {"status": "RED"}},
            "exec": {"glue": ["wasm"]},
            "notes": ["glue: call#0 [[1]]: lists-after {'0': ['3ff0000000000000']} != {'0': ['int:1']}"]}


def test_m0_exit_clause4_is_computed_and_its_control():
    """S5: the C1/C2/C12-JS clause is COMPUTED, not asserted: a surviving C1 row tagged `#493a-M2`
    holds; the same row untagged (or carrying another owner tag) fails the clause."""
    row = _c1_row()
    assert "C1" in g3_classes.classes_of(row), "non-vacuity: the witness row is class C1"
    clause = "every C1/C2/C12-JS row is GREEN or listed and tagged `#493a-M2`"

    def holds(tags):
        return {c: ok for c, ok, _ in g3_classes.m0_exit(ROWS + [row], tags)}[clause]

    assert holds({row["id"]: "#493a-M2"}) is True
    assert holds({}) is False, "control: an untagged surviving C1 row must fail the clause"
    assert holds({row["id"]: "#508"}) is False, "control: another owner tag must fail the clause"
    green = dict(row, red=False)
    assert {c: ok for c, ok, _ in g3_classes.m0_exit(ROWS + [green], {})}[clause] is True


def test_r6_host_column_is_persisted_and_its_control():
    """S1 / M0 (6): a cpython-arm call carrying the R6 host-CPython bits is persisted on its row
    (`r6`: call index -> the host bits); dropping the column from the arm output drops it."""
    mod = wasm_net.Module("dom", "dom_r6", "", [wasm_net.Fn("f", ["float"], "float", [[2.5]])])
    py = {"f": [{"kind": "ok", "value": "4004000000000000", "lists": {}, "r6": ["4004000000000001"]}]}
    ok = {"f": [{"kind": "ok", "value": "4004000000000000", "lists": {}}]}
    rows = wasm_net.evaluate(mod, py, ok, ok, ok, {}, {}, None, ok, exact=ok, admitted={"f"})
    row = [r for r in rows if r.id == "dom_r6::f"][0]
    assert row.r6 == {"0": ["4004000000000001"]}, row.r6
    py_dropped = {"f": [{k: v for k, v in py["f"][0].items() if k != "r6"}]}
    rows = wasm_net.evaluate(mod, py_dropped, ok, ok, ok, {}, {}, None, ok, exact=ok, admitted={"f"})
    assert [r for r in rows if r.id == "dom_r6::f"][0].r6 == {}, "control: no host column, no r6"
