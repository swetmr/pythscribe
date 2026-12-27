"""MU3 3.1 / 3.2 (spec 25-09-26-lib-full-unicode-strings, V-U11, V-U12): the U-4 arms against live CPython 3.14.7.

The heavy leg is `_mu3.py`, run by the pinned oracle under the ONE capped spawner. It needs the test-faults `pyths`
(the arms sit behind `str_binder::UCD_ARMS_LIVE` until the splice, 3.3, and the semantics gate, 3.5, land). Each paired
control below is a compile-time plant that must turn the differential RED on its named kernel.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import _a4legs as L  # noqa: E402
from conftest import gate  # noqa: E402
from conformance import spawn  # noqa: E402

MU3 = HERE / "_mu3.py"
GB = 1 << 30


def _wasmtime_dir() -> str:
    """The directory holding THIS (gate venv) interpreter's `wasmtime` package: the pinned oracle that runs `_mu3.py`
    is a bare provisioned CPython 3.14.7 under PYTHSCRIBE_ORACLE_ROOT with no third-party packages (C7 B15)."""
    try:
        import wasmtime
    except ImportError:
        gate(False, "MU3: wasmtime (the pip leg's runtime) is required in the test interpreter")
        raise
    return str(Path(wasmtime.__file__).resolve().parent.parent)


def run(*extra: str, fault: str = "ucd_arms_live", timeout: int = 900) -> tuple[int, dict]:
    tf = L.tf_pyths_bin()
    gate(tf is not None, "MU3: the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS)")
    cmd, why = L.oracle_command()
    gate(cmd is not None, f"MU3: {why}")
    rc, out, err = spawn.run_capped([*cmd, str(MU3), "--pyths", tf, "--fault", fault, "--wasmtime-from",
                                     _wasmtime_dir(), *extra], timeout=timeout, limit=2 * GB)
    assert out.strip(), f"no report (rc {rc}): {err[-800:]}"
    return rc, json.loads(out.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def green() -> dict:
    rc, rep = run()
    assert rc == 0 and rep["verdict"] == "GREEN", rep
    return rep


def test_v_u11_every_admitted_arm_equals_cpython(green):
    assert green["rows"] == green["compared"]
    assert green["rows"] > 200_000, "the corpus shrank"
    assert green["kernels"] >= 45


def test_v_u12_heap_poison_over_every_kernel():
    """R-U-W4 (a1): the free heap is poisoned with i32 1 before every call; the answers do not move."""
    rc, rep = run("--curated-only", "--poison")
    assert rc == 0 and rep["verdict"] == "GREEN", rep


@pytest.mark.parametrize(
    "fault,kernel",
    [
        ("ucd_arms_live+ucd_wrong_ascii_entry", "k_lower"),  # V-U12 wrong-ASCII-entry
        ("ucd_arms_live+str_lying_flag", "k_upper"),  # V-U12 lying-ASCII-flag
        ("ucd_arms_live+ucd_byte_case", "k_upper"),  # V-U11 resurrected `emit_string_case`
        ("ucd_arms_live+ucd_translate_fixed_width", "k_tr_dict"),  # V-U11 fixed-width translate
        ("ucd_arms_live+str_propagated_flag", "k_tr_upper"),  # V-U12 propagated-flag
        ("ucd_arms_live+str_literal_flag", "k_lit"),  # V-U12 literal-flag
    ],
)
def test_paired_controls_are_red(fault, kernel):
    rc, rep = run("--curated-only", fault=fault)
    assert rc == 1 and rep["verdict"] == "RED", rep
    assert kernel in rep["by_kernel"], rep


def _compile(tmp_path: Path, src: str) -> subprocess.CompletedProcess:
    pyths = L.pyths_bin()
    gate(pyths is not None, "MU3: the `pyths` compiler")
    ps = tmp_path / "mu3off.ps"
    ps.write_bytes(src.encode("utf-8"))
    return subprocess.run([pyths, "compile", str(ps), "--target", "js+wasm", "-o", str(tmp_path / "mu3off.js"), "--no-dts",
                           "--quiet"], capture_output=True, text=True, encoding="utf-8", cwd=str(tmp_path), check=False,
                          timeout=120)


@pytest.mark.parametrize(
    "body,needle",
    [
        ("return word.upper()", "reads the Unicode database"),
        ("return word.strip()", "reads the Unicode database"),
        ("return ' '.join(word.split())", "reads the Unicode database"),
        ("return word.encode()", "not supported in a compiled kernel"),
        ("return word.expandtabs()", "not supported in a compiled kernel"),
    ],
)
def test_the_switch_keeps_the_shipped_refusal_by_name(tmp_path, body, needle):
    """OQ-1: a release compiler refuses the arm, named, and a non-U-4 method stays refused either way."""
    r = _compile(tmp_path, f"@wasm\ndef f1(word: str) -> str:\n    {body}\n")
    text = r.stderr + r.stdout
    assert r.returncode != 0 and "cannot be honored" in text, text
    assert needle in text, text


def test_a_lone_surrogate_literal_is_refused_by_name(tmp_path):
    r = _compile(tmp_path, '@wasm\ndef f1(word: str) -> str:\n    return word + "\\ud800"\n')
    text = r.stderr + r.stdout
    assert r.returncode != 0 and "lone-surrogate" in text, text


def test_mu3_oracle_without_wasmtime_is_a_loud_prereq(tmp_path):
    """C7 B15 control: the oracle leg with no reachable wasmtime (site-packages off, an empty --wasmtime-from) stops at
    PREREQ rc 2 naming wasmtime -- never a traceback, never a GREEN."""
    cmd, why = L.oracle_command()
    gate(cmd is not None, f"MU3: {why}")
    rc, out, err = spawn.run_capped([*cmd, "-I", "-S", str(MU3), "--pyths", "unused", "--wasmtime-from", str(tmp_path)],
                                    timeout=120, limit=2 * GB)
    rep = json.loads(out.strip().splitlines()[-1])
    assert rc == 2 and rep["verdict"] == "PREREQ" and "wasmtime" in rep["why"], (rc, out, err[-400:])
