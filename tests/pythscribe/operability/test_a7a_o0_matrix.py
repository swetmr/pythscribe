"""A.7a O0 integrity gates (class 2) and their paired controls (each a FIXTURE run of the one runner).
Rows: V-T1, V-EX1 (a)(b)(c)(d1)(d2), V-M2, the evidence validator (incl. `not-evaluable`), V-D1 (stale / all-of)."""
from __future__ import annotations

from _a7a_fixtures import _no_jit_by_default  # noqa: F401  (fixtures; also puts this dir on sys.path)

import ast
import copy
import hashlib
from pathlib import Path

import a7a_matrix as M
from a7a_matrix import Call, run_matrix

REPO = Path(__file__).resolve().parents[3]
REQ_CELL = ("SS", "none", "W1", "KN")


def _rec(lane="wasm", body=0, sha="ab" * 32, key=("s", "v", "none")):
    return {"schema": "a7a.resolution/1", "kernel": "k", "lane": lane, "source_sha256": "s", "module_sha256": sha if lane == "wasm" else None,
            "export": "scalar", "entry": "decorator", "host": "wasmtime", "spec_key": key, "reason": None if lane == "wasm" else "no-artifact",
            "python_body_delta": body, "compile_delta": 0, "mode": "server"}


def _fx(calls_or_exc):
    def ev():
        if isinstance(calls_or_exc, Exception):
            raise calls_or_exc
        return calls_or_exc
    return {REQ_CELL: ev}


def _verdict(res, cell=REQ_CELL):
    return [r for r in res.rows if tuple(r["cell"]) == cell and r["kind"] == "verdict"][0]["verdict"]


# ------------------------------------------------------------------------------------------------ V-T1
def test_v_t1_live_table_is_total_over_the_derived_product():  # V-T1 (H)
    assert M.table_errors(M.TABLE) == []
    assert sorted(set(M.derived_product()) - set(M.TABLE)) == M.DASH_GOLDEN
    assert len(M.DASH_GOLDEN) == 33 and len(M.TABLE) == len(M.derived_product()) - 33 == 119


def test_v_t1_controls_each_plant_goes_red():  # V-T1 paired controls
    plants = []
    t = dict(M.TABLE); del t[("SS", "PD", "W1", "KR")]; plants.append(t)               # delete SS×PD×W1×KR (KE stays)
    t = dict(M.TABLE); del t[("SS", "PL", "W1", "KR")]; plants.append(t)               # delete the UD-10 REF cell
    t = dict(M.TABLE); t[REQ_CELL] = {"label": "REQ|DEP"}; plants.append(t)            # two statuses
    t = dict(M.TABLE); t[("SB", "none", "W2", "KN")] = M.REQ(); plants.append(t)        # a "—" pair given a status
    t = dict(M.TABLE); t[("SS", "PA", "W1", "KE")] = {"label": "DEP", "deferred": "UD-4: x"}; plants.append(t)  # no loudness
    for t in plants:
        assert run_matrix(t, {}).exit_code == 1
    t = dict(M.TABLE); del t[REQ_CELL]
    assert any("missing cell" in h for h in run_matrix(t, {}).hard)
    # a non-"—" pair marked "—": the dash list itself diverges from the one exclusion rule
    assert M.table_errors(M.TABLE, dash=M.DASH_GOLDEN + [REQ_CELL])
    for bad in ({"label": "DEP", "deferred": "UD-2: x", "loudness": "l"}, M.REF("x"), M.UNCL()):  # deferred/REF/unclaimed in a phrase
        t = dict(M.TABLE); t[REQ_CELL] = bad
        assert any("phrase" in e for e in M.table_errors(t)), bad


# ------------------------------------------------------------------------------------------------ V-EX1
def test_v_ex1_a_loud_red_cells_never_set_the_exit_code():  # V-EX1 (a)
    loud = [Call((1, 0), ("raise", ZeroDivisionError), ("ok", 0), _rec())]      # wasm raises where CPython returns
    flip = [Call((1,), ("ok", 1), ("ok", 1), _rec(lane="python-fallback", body=1))]  # spine-mandated lane flip
    for ev in (_fx(loud), _fx(flip), _fx(M.MissingDependency("langgraph"))):
        res = run_matrix(M.TABLE, ev)
        assert res.exit_code == 0 and _verdict(res) == "RED", res.hard


def test_v_ex1_b_totality_fault_fails_the_exit():  # V-EX1 (b)
    t = dict(M.TABLE); del t[("GS", "none", "W4", "KN")]
    assert run_matrix(t, {}).exit_code == 1


def test_v_ex1_c_a_runner_that_asserts_on_a_verdict_breaks_leg_a(monkeypatch):  # V-EX1 (c)
    orig = M.run_matrix

    def asserting(*a, **k):
        res = orig(*a, **k)
        res.hard += [f"verdict RED {r['cell']}" for r in res.rows if r.get("verdict") == "RED"]  # the mutant
        return res
    monkeypatch.setattr(M, "run_matrix", asserting)
    loud = [Call((1, 0), ("raise", ZeroDivisionError), ("ok", 0), _rec())]
    assert M.run_matrix(M.TABLE, _fx(loud)).exit_code == 1  # leg (a)'s "exit stays 0" now fails: RED


def test_v_ex1_d_silent_value_mismatch_fails_the_exit():  # V-EX1 (d1)(d2), UD-7
    d1 = [Call((2, 3), ("ok", 7), ("ok", 6), _rec())]
    d2 = [Call((5, 0), ("ok", 0), ("raise", ZeroDivisionError), _rec())]          # x // 0 -> 0
    assert run_matrix(M.TABLE, _fx(d1)).exit_code == 1
    assert run_matrix(M.TABLE, _fx(d2)).exit_code == 1


def test_v_ex1_d_controls_mutant_row_writer_and_mutant_comparator(monkeypatch):  # V-EX1 (d) controls
    d1 = [Call((2, 3), ("ok", 7), ("ok", 6), _rec())]
    d2 = [Call((5, 0), ("ok", 0), ("raise", ZeroDivisionError), _rec())]
    monkeypatch.setattr(M, "silent", lambda k, o: False)  # mutant runner: only writes a RED row
    assert run_matrix(M.TABLE, _fx(d1)).exit_code == 0 and run_matrix(M.TABLE, _fx(d2)).exit_code == 0  # RED vs the hard leg
    monkeypatch.setattr(M, "silent", lambda k, o: k[0] == "ok" and o[0] == "ok" and not M.same(k, o))  # kernel_ok ∧ oracle_ok ∧ kv≠ov
    assert run_matrix(M.TABLE, _fx(d1)).exit_code == 1 and run_matrix(M.TABLE, _fx(d2)).exit_code == 0  # (d2) escapes: RED


def test_i3_comparator_spots():  # I3 comparator test obligations
    nan = float("nan")
    assert M.same(("ok", nan), ("ok", nan))
    for k, o in ((-0.0, 0.0), (1, True), (1, 1.0)):
        assert M.silent(("ok", k), ("ok", o))
    assert not M.silent(("raise", TypeError), ("raise", ValueError)) and not M.same(("raise", TypeError), ("raise", ValueError))


# ------------------------------------------------------------------------------------------------ V-M2 / validator
def test_v_m2_record_self_consistency_and_its_mutant():  # V-M2 (H)
    assert M.record_inconsistent(_rec()) is None and M.record_inconsistent(_rec("python-fallback", 1)) is None
    mutant = [Call((1,), ("ok", 1), ("ok", 1), _rec(lane="wasm", body=1))]
    assert M.record_inconsistent(mutant[0].rec) and run_matrix(M.TABLE, _fx(mutant)).exit_code == 1


def test_evidence_validator_and_not_evaluable_kind():  # validator (H) + the r4 `not-evaluable` obligation
    res = run_matrix(M.TABLE, {})
    ne = [r for r in res.rows if r["kind"] == "not-evaluable"]
    assert ne and all(tuple(r["cell"])[3] == "KR" and tuple(r["cell"])[1] == "PL" for r in ne)
    assert all(M.validate_row(r, M.TABLE) == [] for r in res.rows)
    bad = copy.deepcopy(ne[0]); bad["cell"] = list(REQ_CELL)  # not-evaluable on a non-REF cell
    assert M.validate_row(bad, M.TABLE)
    bad = copy.deepcopy(res.rows[0]); bad["profile"] = "release"; bad["baseline_sha"] = None
    assert M.validate_row(bad, M.TABLE)


def test_v_k1_control3_s_passing_while_ref_writes_not_evaluable_fails(monkeypatch):  # V-K1 control 3 (switch-paired)
    probes = dict(M.PROBES, S=lambda: True)
    monkeypatch.setattr(M, "PROBES", probes)
    res = run_matrix(M.TABLE, {}, probes=probes)
    assert res.exit_code == 1 and any("V-K1" in h for h in res.hard)


# ------------------------------------------------------------------------------------------------ V-D1
def test_v_d1_stale_label_is_a_row_never_an_exit_and_all_of_holds():  # V-D1 + control
    cell = ("SS", "PD", "W1", "KR")  # DEP(S, M4)
    probes = dict(M.PROBES, S=lambda: True, M4=lambda: True)
    res = run_matrix(M.TABLE, {}, probes=probes)
    assert any(r["kind"] == "stale-dep-label" and tuple(r["cell"]) == cell for r in res.rows)
    assert not any("stale" in h for h in res.hard)
    for alone in ("S", "M4", "M3"):  # any-of mutant check: each single probe alone keeps it DEP, no stale row
        pr = dict(M.PROBES, **{alone: (lambda: True)})
        assert M.effective(M.TABLE[cell], pr) == ("DEP", False)


# ------------------------------------------------------------------------------------------------ B2: REQ (unclaimed)
UNCL_CELL = ("SB", "none", "W1", "KN")  # §2: REQ (unclaimed) -- a hard gate like REQ, just in no phrase set


def test_v_ex1_d_unclaimed_cell_silent_mismatch_fails_the_exit(monkeypatch):  # V-EX1 (d) on REQ (unclaimed), UD-7
    assert M.TABLE[UNCL_CELL]["label"] == "REQ (unclaimed)" and M.is_effective_req("REQ (unclaimed)")
    for calls in ([Call((2, 3), ("ok", 7), ("ok", 6), _rec())], [Call((5, 0), ("ok", 0), ("raise", ZeroDivisionError), _rec())]):
        ev = {UNCL_CELL: (lambda c=calls: c)}
        res = run_matrix(M.TABLE, ev)
        assert res.exit_code == 1 and any("UD-7" in h and "SB" in h for h in res.hard), res.hard
    # paired control: the pre-fix runner (`eff == "REQ"` verbatim) only writes a RED row on the unclaimed cell
    monkeypatch.setattr(M, "is_effective_req", lambda status: status == "REQ")
    res = run_matrix(M.TABLE, {UNCL_CELL: lambda: [Call((2, 3), ("ok", 7), ("ok", 6), _rec())]})
    assert res.exit_code == 0 and _verdict(res, UNCL_CELL) == "RED"  # the hard leg above goes RED under this mutant


# ------------------------------------------------------------------------------------------------ S2: producer count forms
def _record_constructors_strict(src: str) -> int:
    """V-M2 single-producer count: a dict display OR a `dict(...)` call whose schema value is the RECORD_SCHEMA
    name, any `<x>.RECORD_SCHEMA` attribute, or the literal schema string."""
    schema = "a7a.resolution/1"

    def is_schema(v) -> bool:
        return ((isinstance(v, ast.Name) and v.id == "RECORD_SCHEMA") or (isinstance(v, ast.Attribute) and v.attr == "RECORD_SCHEMA")
                or (isinstance(v, ast.Constant) and v.value == schema))
    n = 0
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Dict) and any(is_schema(v) for v in node.values):
            n += 1
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict"
              and any(is_schema(k.value) for k in node.keywords)):
            n += 1
    return n


def test_v_m2_single_producer_strict_count_and_each_plant():  # V-M2 single-producer leg (S2 forms)
    srcs = {p: p.read_text(encoding="utf-8") for p in (REPO / "pythscribe").rglob("*.py")}
    assert sum(_record_constructors_strict(s) for s in srcs.values()) == 1
    dec = srcs[REPO / "pythscribe" / "decorators.py"]
    for plant in ('{"schema": RECORD_SCHEMA, "lane": "wasm"}', 'dict(schema=RECORD_SCHEMA, lane="wasm")',
                  '{"schema": D.RECORD_SCHEMA, "lane": "wasm"}', '{"schema": "a7a.resolution/1", "lane": "wasm"}',
                  'dict(schema="a7a.resolution/1", lane="wasm")'):
        assert _record_constructors_strict(dec + f"\n\ndef _second():\n    return {plant}\n") == 2, plant


# ------------------------------------------------------------------------------------------------ S5: inherited record
def test_s5_record_of_another_kernel_is_an_integrity_failure():  # S5 + its paired control
    own = dict(_rec(), kernel="kn_kernels.price_cents")
    ok = run_matrix(M.TABLE, _fx([Call((1,), ("ok", 1), ("ok", 1), own, kernel_id="kn_kernels.price_cents")]))
    assert ok.exit_code == 0, ok.hard
    stale = dict(_rec(), kernel="kn_kernels.per_unit")  # the previous call's record, inherited
    res = run_matrix(M.TABLE, _fx([Call((1,), ("ok", 1), ("ok", 1), stale, kernel_id="kn_kernels.price_cents")]))
    assert res.exit_code == 1 and any("another kernel" in h for h in res.hard)


# ------------------------------------------------------------------------------------------------ B3: pre-marshal raise
def test_b3_loud_pre_marshal_raise_is_evidence_and_a_false_record_would_be_class_2():  # V-M2 control (runner side)
    no_rec = [Call((1, 2), ("raise", TypeError), ("raise", TypeError), None)]  # the fixed producer: no record
    res = run_matrix(M.TABLE, _fx(no_rec))
    assert res.exit_code == 0 and _verdict(res) == "RED"  # loud: a RED evidence row, never a hard failure
    false_rec = [Call((1, 2), ("raise", TypeError), ("raise", TypeError), _rec("python-fallback", 0))]  # the pre-fix record
    assert run_matrix(M.TABLE, _fx(false_rec)).exit_code == 1  # D-6 inversion: a loud user error turned class 2
