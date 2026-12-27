"""The Lean gate's evidence emission (plan 7.2; validation S8, C28 c, C31 c): `gate --emit-evidence`
writes ONE lean-whole-tree-gate summary through the writer on a GREEN gate (exit 0), nothing on a
RED gate (exit 3), and nothing on an oracle/writer refusal (exit 4). The gate itself (lake build +
kernel replay) is stubbed here; its verdict logic is unchanged and CI-gated elsewhere.
"""
from __future__ import annotations

import importlib.util
import re

import pytest

from tools.evidence import core, selftest

from . import _gatetree as G

_DRIVER = G.REAL / "verification" / "comparator" / "whole_tree_axiom_gate.py"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def driver(monkeypatch):
    mod = _load("whole_tree_axiom_gate_under_test", _DRIVER)
    monkeypatch.setattr(mod, "cmd_gate", lambda do_build=True: 0)
    monkeypatch.setattr(mod, "lean_kernel_version", lambda: "4.31.0")
    monkeypatch.setattr(mod, "source_theorems", lambda: {"A": ["t1", "t2"], "B": ["t3"]})
    monkeypatch.setattr(mod, "covered_modules", lambda: ["A", "B"])
    return mod


def test_pinned_axioms_are_the_gate_s_pin():
    mod = _load("wtag_pin", _DRIVER)
    hc = _load("headline_claims_pin", G.REAL / "verification" / "comparator" / "headline_claims.py")
    assert set(mod.PINNED_AXIOMS) == hc.PINNED_AXIOMS
    lean = (G.REAL / "verification" / "AxiomGate.lean").read_text(encoding="utf-8")
    m = re.search(r"def pinned : List Name := \[([^\]]*)\]", lean)
    assert m and {x.strip().lstrip("`") for x in m.group(1).split(",")} == set(mod.PINNED_AXIOMS)


_PIN_DEF = re.compile(r"^PINNED_AXIOMS\s*(?::[^=]*)?=", re.M)
_PIN_AUTHORITY = "verification/comparator/headline_claims.py"


def _pin_definers(files):
    return sorted(rel for rel, text in files if _PIN_DEF.search(text))


def test_pinned_axioms_have_one_source():
    """ONE authority (headline_claims.PINNED_AXIOMS): the Lean gate driver, lean_gate.sh and the evidence tooling
    import/derive it and never re-assign a second copy (a divergent copy would let the emitted `axiom_pin` and the
    gate's whitelist disagree). Paired negative control: the same scan over a planted second assignment is RED."""
    roots = ("verification/comparator", "tools/evidence", "scripts")
    files = [(p.relative_to(G.REAL).as_posix(), p.read_text(encoding="utf-8", errors="replace"))
             for r in roots for p in (G.REAL / r).rglob("*") if p.is_file() and p.suffix in (".py", ".sh")]
    assert _pin_definers(files) == [_PIN_AUTHORITY], _pin_definers(files)
    planted = files + [("verification/comparator/whole_tree_axiom_gate.py",
                        'PINNED_AXIOMS = ("Classical.choice", "Quot.sound", "propext")\n')]
    assert _pin_definers(planted) != [_PIN_AUTHORITY], "the one-source scan must go RED on a planted second copy"


def test_green_gate_emits_one_valid_summary(ctx, driver):
    r = ctx.clone("lean-ok")
    assert driver.cmd_emit(do_build=False, root=r) == driver.EMIT_OK
    data = (r / core.EVIDENCE).read_bytes()
    errs, recs = core.validate_bytes(data, ctx.reg, core.schema_versions(r))
    assert errs == [] and len(recs) == 1
    rec = recs[0]
    assert rec["producer"] == "lean-whole-tree-gate" and rec["binding_strength"] == "machine-checked"
    assert rec["counts"]["n"] == rec["counts"]["match"] == 3 and rec["findings"] == []
    assert rec["detail"] == {"axiom_pin": ["Classical.choice", "Quot.sound", "propext"], "modules": 2}
    assert rec["oracle"] == {"name": "lean4-kernel", "version": "4.31.0"}
    assert driver.cmd_emit(do_build=False, root=r) == driver.EMIT_OK        # identical re-emit: a no-op
    assert (r / core.EVIDENCE).read_bytes() == data


@pytest.mark.parametrize("gate_rc,why", [(1, "the kernel/axiom/completeness gate is RED"),
                                          (2, "`lake build` FAILED (toolchain/build breakage")])
def test_red_gate_emits_nothing_exit_3(ctx, driver, monkeypatch, capsys, gate_rc, why):
    r = ctx.clone(f"lean-red-{gate_rc}")
    monkeypatch.setattr(driver, "cmd_gate", lambda do_build=True: gate_rc)
    assert driver.cmd_emit(do_build=False, root=r) == driver.EMIT_GATE_RED
    assert (r / core.EVIDENCE).read_bytes() == b""
    assert why in capsys.readouterr().out            # r1 N-1: a build breakage is named as such


@pytest.mark.parametrize("case", ["toolchain-disagrees", "unregistered-version", "dirty-tree"])
def test_refusals_exit_4_and_write_nothing(ctx, driver, monkeypatch, case):
    r = ctx.clone(f"lean-{case}")
    if case == "toolchain-disagrees":
        def boom():
            raise ValueError("lean 4.30.0 disagrees with verification/lean-toolchain (4.31.0)")
        monkeypatch.setattr(driver, "lean_kernel_version", boom)
    elif case == "unregistered-version":                     # C31 c for the Lean oracle
        monkeypatch.setattr(driver, "lean_kernel_version", lambda: "4.99.0")
    else:
        (r / "README.md").write_text("# dirty\n", encoding="utf-8", newline="\n")
    assert driver.cmd_emit(do_build=False, root=r) == driver.EMIT_REFUSED
    assert (r / core.EVIDENCE).read_bytes() == b""


def test_the_same_record_under_conformance_harness_is_rejected(ctx, driver):
    """S8 / plan 7 exit: the C4-inverse is discriminating."""
    r = ctx.clone("lean-s8")
    from tools.evidence import write
    rec = driver.lean_summary_record(r, write.head(r), 3, 2, "4.31.0", write)
    with pytest.raises(write.WriteRefused, match="ceiling"):
        write.append([dict(rec, producer="conformance-harness")], root=r)
    appended, _ = write.append([rec], root=r)
    assert len(appended) == 1 and selftest.lean_summary       # accepted under its own producer


def test_lean_emit_v2_guarantee_after_cutover():
    """Schema v2 (spec 19-11-26 P2, SPOT G5): after the cutover the driver emits ONE FORMAL_PROOF summary whose
    guarantee is its own registered claim over its registered model, supported by itself; an identical re-emit
    is a no-op; after a model-file change the emit is refused (exit 4). Driven through the shipped driver and
    writer in a production fixture repository (tools.evidence.factory), in a subprocess."""
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-E", "-s", "-S", "-m", "tools.evidence.selftest_v2", "--only", "G5p2"],
                       cwd=G.REAL, capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    for arm in ("the driver emits one FORMAL_PROOF summary, published: dev GREEN: GREEN",
                "guarantee [self] over its registered model, info, both emits exit 0: GREEN",
                "the emit exits 4: GREEN", "the toolchain restored, the emit exits 0: GREEN"):
        assert arm in r.stdout, arm
