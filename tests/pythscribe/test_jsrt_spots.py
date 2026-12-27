"""#jsrt -- the JS backend's compiler-RESERVED user-identifier mapping, through the SHIPPED binary.

A user identifier that spells a runtime helper (`pyLen`, `pyPrint`, `__pyF`, `PyDict`, `__UNBOUND`,
`__reqNum`, an inline-prelude helper) is emitted as `<name>$` in every JS binding / reference position
by ONE authority, `reserved::sanitize_ident` -- the same `$`-suffix rule JS reserved words already had.
Pre-fix, `def g(xs): pyLen = lambda x: 99; return len(xs)` returned 99 (CPython 2): the user's local
shadowed the module-level runtime import the emitted `pyLen(xs)` resolves to.

tests/differential/jsrt/jsrt_spots.py drives the CPython-pinned SPOTs (tests/differential/jsrt/cases.json:
the three witnesses, one per reserved-name family, one per emission site, the property-position GREEN
pin, the inline-helper module binding) through `pyths run`, `pyths compile` + node, `--target js+wasm`
and `pyths bundle`. The in-crate half (the codegen_inline arm, the mutant, the derivation and the
committed-table drift gate) is crates/pyths_codegen_js/src/reserved_controls.rs.

Paired negative control: the test-faults build's `--test-fault js_reserved_in_user_ns` restores the
pre-fix mapping -- every reachable SPOT must then diverge (the harness is RED on a SPOT that stays green,
and on a "mutant" binary that cannot run a non-colliding program).
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

from conftest import REPO, gate
from pythscribe.build import BuildError, find_pyths

HARNESS = REPO / "tests" / "differential" / "jsrt" / "jsrt_spots.py"


def _harness():
    spec = importlib.util.spec_from_file_location("jsrt_spots", HARNESS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _release() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, str(e))
        raise


def _tf_pyths() -> Path:
    cand = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(cand).is_file(), f"the test-faults pyths (cargo build --release --bin pyths --features "
                               f"pyths_cli/test-faults --target-dir target/test-faults) is a REQUIRED oracle: {cand}")
    return Path(cand)


def test_jsrt_every_reserved_spot_is_exact_and_the_pre_fix_mapping_mutant_turns_it_red():
    # GREEN here means: every SPOT is CPython-exact on every shipped arm AND, with the pre-fix mapping
    # (runtime helpers user-bindable), every reachable SPOT diverged (RED otherwise)
    assert _harness().main(["--pyths", str(_release()), "--mutant", str(_tf_pyths())]) == 0


def test_jsrt_a_mutant_that_cannot_run_is_not_a_control():
    # the release binary has no `--test-fault`: used as the "mutant" it fails every arm, which must
    # NOT count as divergence -- the harness's own probe turns this RED
    assert _harness().main(["--pyths", str(_release()), "--mutant", str(_release())]) == 1
