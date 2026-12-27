"""The two-host requirement of `scripts/pip_suite_gate.sh`, executed over its whole decision space.

The contract: in a FULL run (the mode the release path and CI run) the two-host gate's executed-case markers and its
pinned three-leg inventory are required unconditionally; nothing the run observes can exempt them. Only a PARTIAL
(developer) run may be exempted, only when the selection plugin positively recorded that the collection did not cover
the test file, and such a run says so. In both modes a "not covered" verdict while the positive test completed is RED.

The script's own lines are executed (the inventory and its checker, the pre-pytest requirement assignment, and the
block between `TWO-HOST-REQUIREMENT-BEGIN` / `-END`), never a copy. The expected verdict of each cell comes from the
oracle below, written from the contract, with its own literal inventory (it does not read the script's arrays, so a
shrunken `TWO_HOST_KERNELS` / `TWO_HOST_LEGS` table is a RED cell, not a moved expectation).

Cells: mode {FULL, PARTIAL} x selection lines {none, 0, 1, 0+1} x completion marker {present, absent} x inventory
{complete, empty, each single marker dropped} x pytest rc {0, 1}.
"""
from __future__ import annotations

import itertools
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from conftest import REPO, gate

SCRIPT = REPO / "scripts/pip_suite_gate.sh"
POSITIVE = "test_two_host_kernels_byte_identical_on_wasmtime_and_chicory"
TEST_FILE = "tests/pythscribe/data_engine/test_two_host.py"
# the required inventory, pinned here as literals (independent of the script's tables)
LEGS = ("wasmtime", "chicory-interp", "chicory-compiler")
KERNELS = ("bang", "bnot", "dbl", "div", "fresh_nan", "imix", "kind", "luhn", "opt_int", "payoff", "pos", "slen",
           "total_row", "trunc")
CASES = tuple(f"case\t{leg}\t{k}" for leg in LEGS for k in KERNELS)
NOT_VERIFIED = "[two-host] PARTIAL: coverage NOT verified"
SELECTIONS = {"none": (), "0": ("0",), "1": ("1",), "0+1": ("0", "1")}


def _script_parts() -> str:
    """The executed slice of the script: the inventory + checker, every requirement assignment made between the
    pytest-paths line and the pytest line, then the post-pytest block."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index('TWO_HOST_TEST="')
    end = text.index("\n}\n", text.index("check_two_host_markers() {")) + 3
    inventory = text[start:end]
    pre = text[text.index('PYTEST_PATHS="${PIP_GATE_PYTEST_PATHS'):text.index("gate pip-suite-pytest ")]
    pre_req = [ln for ln in pre.splitlines() if re.match(r"\s*TWO_HOST_REQUIRED=", ln)]
    b0 = text.index("# TWO-HOST-REQUIREMENT-BEGIN")
    block = text[b0:text.index("# TWO-HOST-REQUIREMENT-END", b0)]
    return inventory + "\n" + "\n".join(pre_req) + "\n" + block


def expected(mode: str, sel: tuple, complete: bool, cases: set, rc: int) -> tuple[bool, bool]:
    """(red, exempted) per the contract."""
    exempted = mode == "PARTIAL" and "0" in sel and "1" not in sel
    red = rc != 0
    if "0" in sel and complete:
        red = True                         # a blind selection verdict while the positive test ran
    if not exempted and not (complete and cases >= set(CASES)):
        red = True                         # FULL always; PARTIAL unless positively not covered
    return red, exempted


def _inventories():
    yield "complete", set(CASES)
    yield "empty", set()
    for c in CASES:
        yield "drop:" + c.replace("\t", ":"), set(CASES) - {c}


def _cells():
    for mode, (sname, sel), complete, rc in itertools.product(("FULL", "PARTIAL"), SELECTIONS.items(), (True, False),
                                                              (0, 1)):
        for iname, cases in _inventories():
            if rc == 1 and iname.startswith("drop:"):
                continue                   # rc=1 is RED in every cell already; the drop axis is judged at rc=0
            yield mode, sname, sel, complete, iname, cases, rc


def test_two_host_requirement_full_is_unconditional_over_every_cell():
    bash = shutil.which("bash")
    gate(bool(bash), "bash is required to execute the pip-gate two-host requirement block")
    body = _script_parts()
    gate("check_two_host_markers" in body and "TWO_HOST_REQUIRED=1" in body,
         "the two-host requirement block was not found in scripts/pip_suite_gate.sh")
    cells = list(_cells())
    wrong = []
    with tempfile.TemporaryDirectory() as td:
        prog = Path(td) / "req.sh"
        # one bash process judges every cell (a function per cell; each in its own subshell, so no state leaks)
        lines = ["set -uo pipefail", "judge() {", "( set -e", f"PIP_GATE_MODE=\"$1\"; TWO_HOST_MARKERS=\"$2\"; PYTEST_RC=\"$3\"",
                 body, 'echo "VERDICT rc=$PYTEST_RC"', ") 2>&1", "}"]
        for i, (mode, sname, sel, complete, iname, cases, rc) in enumerate(cells):
            mf = Path(td) / f"m{i}"
            content = [f"selection\t{s}" for s in sel] + sorted(cases)
            if complete:
                content.append(f"complete\t{POSITIVE}")
            mf.write_text("".join(x + "\n" for x in content), encoding="utf-8", newline="\n")
            lines.append(f'echo "CELL {i} BEGIN"; judge {mode} "{mf.as_posix()}" {rc}; echo "CELL {i} END"')
        prog.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        r = subprocess.run([bash, str(prog)], capture_output=True, text=True, timeout=600)
    out = r.stdout
    for i, (mode, sname, sel, complete, iname, cases, rc) in enumerate(cells):
        m = re.search(rf"CELL {i} BEGIN\n(.*?)CELL {i} END\n", out, re.S)
        assert m, f"cell {i} produced no verdict:\n{out[-2000:]}\n{r.stderr[-2000:]}"
        seg = m.group(1)
        v = re.search(r"VERDICT rc=(\d+)", seg)
        got_red = (v is None) or int(v.group(1)) != 0
        got_exempt = NOT_VERIFIED in seg
        want_red, want_exempt = expected(mode, sel, complete, cases, rc)
        if (got_red, got_exempt) != (want_red, want_exempt):
            wrong.append(f"{mode} sel={sname} complete={complete} inventory={iname} rc={rc}: "
                         f"got red={got_red} exempted={got_exempt}, want red={want_red} exempted={want_exempt}")
    assert len(cells) > 500, len(cells)
    full_green = sum(1 for c in cells if c[0] == "FULL" and not expected(c[0], c[2], c[3], c[5], c[6])[0])
    assert full_green == 2, full_green    # FULL is green only with the whole inventory, completed, rc 0, no blind verdict
    assert not wrong, f"{len(wrong)} of {len(cells)} cells disagree with the contract:\n" + "\n".join(wrong[:40])


@pytest.mark.parametrize("pos", ["pre-pytest", "block"])
def test_two_host_requirement_is_set_before_pytest_and_final_in_full(pos):
    """FULL's requirement is decided before the pytest line, and the only later write is the PARTIAL exemption."""
    text = SCRIPT.read_text(encoding="utf-8")
    pytest_line = text.index("gate pip-suite-pytest ")
    writes = [(m.start(), m.group(0)) for m in re.finditer(r"^\s*TWO_HOST_REQUIRED=\S*", text, re.M)]
    before = [w for at, w in writes if at < pytest_line]
    after = [w for at, w in writes if at > pytest_line]
    if pos == "pre-pytest":
        assert [w.strip() for w in before] == ["TWO_HOST_REQUIRED=1"], before
    else:
        assert [w.strip() for w in after] == ["TWO_HOST_REQUIRED=0"], after
        b0 = text.index("# TWO-HOST-REQUIREMENT-BEGIN")
        block = text[b0:text.index("# TWO-HOST-REQUIREMENT-END", b0)]
        exempt_if = block[:block.index("TWO_HOST_REQUIRED=0")].rsplit("\nif ", 1)[1]
        assert exempt_if.startswith('[ "$PIP_GATE_MODE" = PARTIAL ] && '), exempt_if
