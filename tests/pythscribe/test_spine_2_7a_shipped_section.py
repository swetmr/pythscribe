"""Spine 2.7a M-B (plan `plans/PLAN_spine_2_7a.md` §1.5/§1.6, §5 M-B): the pip side reads the SHIPPED
`pyths.abi` section -- engine kernels compiled by the fresh `pyths`, rows read through the runtime's own
`pythscribe.runtime.abi.read_abi_section` -- and the row of every SPOT kernel satisfies the soundness
implications against the committed `py -3.14` oracle (`tests/fixtures/spine_2_7a/list_param_oracle.json`):
(G-a) `not py => mutates_reason set` and `mutates >= PY`, (G-b) `py and narrowed => mutates == PY`, and the
pinned SPOT row. The corpus-wide differential is the cargo twin
(`crates/pyths_codegen_wasm/tests/list_params_shipped_2_7a.rs`); this file binds the PIP reader to it.

Paired negative controls (each through the SHIPPED bytes of the test-faults `pyths`, `--test-fault NAME`,
the V-EH-M delivery; a release `pyths` rejects the flag -- `test_settle_call_m1.py`):
  * `abi_rows_dropped`        -> the engine module is TABLE-LESS: the (iii) "an engine module built by
                                 this compiler carries an `exports` table" leg goes RED;
  * `mutates_every_list_param` (g) -> a narrowed SPOT row carries a reason: the SPOT/(G-b) leg goes RED;
  * `mutates_narrow_trusted`  (k) -> an escaping SPOT row is narrowed: the (G-a) leg goes RED.
The test-faults compiler is a REQUIRED oracle for the controls (`scripts/pip_suite_gate.sh` builds it).
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, gate
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import abi

ORACLE = REPO / "tests" / "fixtures" / "spine_2_7a" / "list_param_oracle.json"
ROW_FIELDS = ["name", "kind", "kernel", "params", "returns", "mutates", "mutates_reason", "frozen", "numrepr"]

# (spot id, the pinned shipped row: mutates, escape class or None) -- the M-A SPOT corpus rows the compiler
# ADMITS (19 of the 30). The 11 SPOTs it does NOT admit ship no row and are pinned on the analysis only
# (review r1 N2): tuple_target, ann_only, member_ok, slice_read, append_w, aug_whole, alias_bare_list,
# shadow_len_append, shadow_len_local, capture_g, capture_lambda (`crates/pyths_hir/tests/list_params_2_7a.rs`).
SPOTS = {
    "reverse_list": ([1], None),
    "edit_distance": ([], None),
    "bump": ([0], None),
    "bump_aug": ([0], None),
    "threshold_2d": ([1], None),
    "downscale_nn": ([4], None),
    "dot2": ([], None),
    "alias_w": ([0], "Alias"),
    "box_w": ([0], "ContainerStore"),
    "call_w": ([0], "CallArg"),
    "dot": ([0, 1], "CallArg"),
    "alias_List_int": ([0], "Alias"),
    "shadow_len": ([0], "Shadowed"),
    "iter_ok": ([], None),
    "rebind_w": ([0], "Rebind"),
    "iter_alias": ([0], "IterAlias"),
    "boxed_target": ([0], "BoxedTarget"),
    "list_compare": ([0, 1], "ListCompare"),
    "call_w_raise": ([0, 1], "CallArg"),
}


def _oracle() -> dict[str, dict]:
    doc = json.loads(ORACLE.read_text(encoding="utf-8"))
    assert doc["oracle"] == "CPython 3.14"
    return {k["id"].split(":", 1)[1]: k for k in doc["kernels"] if k["kind"] == "spot"}


def _release_pyths() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, str(e))
        raise


def _tf_pyths() -> Path:
    cand = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(cand).is_file(), f"the test-faults pyths is a REQUIRED oracle for the RED controls: {cand}")
    return Path(cand)


def _compile(pyths: Path, src: str, work: Path, stem: str, fault: str | None = None) -> bytes:
    work.mkdir(parents=True, exist_ok=True)
    p = work / f"{stem}.ps"
    p.write_text(src, encoding="utf-8")
    out = work / f"{stem}.wasm"
    cmd = [str(pyths)] + (["--test-fault", fault] if fault else []) + ["compile", str(p), "--target", "wasm", "-o", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, f"{stem} (fault={fault}): {r.stderr[-800:]}"
    return out.read_bytes()


def table_problems(wasm: bytes) -> list[str]:
    """Leg (iii) of an ENGINE module (one this compiler built): it carries exactly one `pyths.abi` section
    whose `exports` table is present, LAST, and every row has the §1.5 fields in order."""
    sec = abi.read_abi_section(wasm)
    if "exports" not in sec:
        return ["engine module is TABLE-LESS (no `exports` field)"]
    bad = []
    if list(sec)[-1] != "exports":
        bad.append(f"`exports` is not the last field: {list(sec)}")
    names = [r.get("name") for r in sec["exports"]]
    if len(set(names)) != len(names):
        bad.append(f"duplicate rows: {names}")
    for r in sec["exports"]:
        if list(r) != ROW_FIELDS:
            bad.append(f"row fields {list(r)} != {ROW_FIELDS}")
        if r.get("numrepr") is not None or r.get("kind") != "scalar" or r.get("kernel") != "K1":
            bad.append(f"row {r.get('name')}: kind/kernel/numrepr {r.get('kind')}/{r.get('kernel')}/{r.get('numrepr')}")
    return bad


def row_problems(spot: str, wasm: bytes, kernel: dict) -> list[str]:
    """The SPOT row read from the shipped section vs its pin and the oracle's (py, PY)."""
    sec = abi.read_abi_section(wasm)
    rows = {r["name"]: r for r in sec.get("exports", [])}
    row = rows.get(kernel["fn"])
    if row is None:
        return [f"{spot}: no shipped row for `{kernel['fn']}`"]
    want_m, want_class = SPOTS[spot]
    reason = row["mutates_reason"]
    got_class = reason.split(":", 1)[0] if reason is not None else None
    bad = []
    if row["mutates"] != want_m or got_class != want_class:
        bad.append(f"{spot}: shipped row {row['mutates']} {got_class!r} != pinned {want_m} {want_class!r}")
    py_set = set(kernel["PY"])
    if not kernel["py"] and reason is None:
        bad.append(f"{spot}: (G-a) Python refuses but the shipped row narrows")
    if not set(row["mutates"]) >= py_set:
        bad.append(f"{spot}: (G-a) shipped mutates {row['mutates']} does not cover PY {sorted(py_set)}")
    if kernel["py"] and reason is None and set(row["mutates"]) != py_set:
        bad.append(f"{spot}: (G-b) py and narrowed but mutates {row['mutates']} != PY {sorted(py_set)}")
    return bad


@pytest.fixture(scope="module")
def shipped(tmp_path_factory) -> dict[str, bytes]:
    pyths = _release_pyths()
    oracle = _oracle()
    work = tmp_path_factory.mktemp("spine_2_7a_shipped")
    return {s: _compile(pyths, oracle[s]["source"], work, s) for s in SPOTS}


def test_every_engine_module_carries_a_table(shipped):
    """(iii): every module the fresh compiler emits is TABLED (the v0.2.9 table-less form is only ever an
    OLD artifact, never a fresh build)."""
    bad = [f"{s}: {p}" for s, w in shipped.items() for p in table_problems(w)]
    assert not bad, "\n".join(bad)


def test_shipped_spot_rows_satisfy_the_oracle(shipped):
    oracle = _oracle()
    bad = [p for s, w in shipped.items() for p in row_problems(s, w, oracle[s])]
    assert not bad, "\n".join(bad)


@pytest.fixture(scope="module")
def faulted(tmp_path_factory):
    pyths = _tf_pyths()
    oracle = _oracle()
    work = tmp_path_factory.mktemp("spine_2_7a_faulted")
    return lambda fault, spot: _compile(pyths, oracle[spot]["source"], work / fault, spot, fault=fault)


def test_control_abi_rows_dropped_makes_the_engine_module_table_less(faulted):
    assert table_problems(faulted("abi_rows_dropped", "reverse_list")) == ["engine module is TABLE-LESS (no `exports` field)"]


def test_control_fault_g_reaches_the_shipped_row(faulted):
    """(g) `mutates_every_list_param`: the narrowed SPOTs ship a reason and every list param."""
    oracle = _oracle()
    for spot in ("reverse_list", "bump_aug"):
        bad = row_problems(spot, faulted("mutates_every_list_param", spot), oracle[spot])
        assert any("!= pinned" in b for b in bad), (spot, bad)


def test_control_fault_k_reaches_the_shipped_row(faulted):
    """(k) `mutates_narrow_trusted`: an escaping SPOT ships a NARROWED row -> (G-a) RED."""
    oracle = _oracle()
    for spot in ("alias_w", "call_w"):
        bad = row_problems(spot, faulted("mutates_narrow_trusted", spot), oracle[spot])
        assert any("(G-a)" in b for b in bad), (spot, bad)


def test_unknown_compiler_fault_fails_loud(tmp_path):
    """A misspelt compiler fault is REFUSED before any work (never a silently unfaulted control)."""
    src = tmp_path / "k.ps"
    src.write_text(_oracle()["bump"]["source"], encoding="utf-8")
    r = subprocess.run([str(_tf_pyths()), "--test-fault", "abi_rows_droped", "compile", str(src), "--target", "wasm",
                        "-o", str(tmp_path / "k.wasm")], capture_output=True, text=True)
    assert r.returncode == 2 and "unknown --test-fault `abi_rows_droped`" in r.stderr, (r.returncode, r.stderr)
    assert "abi_rows_dropped" in r.stderr and not (tmp_path / "k.wasm").exists()
