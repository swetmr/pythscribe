"""E2.1: ONE publish authority (`crm::publish` = the splice, then the publish gate) on every driver, made observable.

With a correct splicer the gate is the identity on the bytes it accepts, so skipping it changes no byte and no value:
the property "every driver publishes only what the gate accepted" is observable only on an artifact the gate must
REJECT. The artifact is `--crm-mutant omit-notices` (a test-faults `pyths` only): it splices correctly, runs the right
values and imports nothing, and drops the notices section the gate's check (c) requires.

Each driver arm asserts the refusal (GREEN on the shipped code); the paired negative control is the fault
`publish_skips_verify` inside `crm::publish`, under which every arm publishes the notices-free module (RED).
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, gate

PYTHS = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))

EXP = "import math\n\ndef k(x: float) -> float:\n    return math.exp(x)\n"
# E2.2 subjects: the NUM codec only, and the CRM routines AND the codec
NUM = "def k(x: float) -> str:\n    return f\"{x:.2f}\"\n"
# (a str kernel cannot read the module binding `math` itself -- A4-O -- so the routine is an explicit numeric helper;
# `math.exp` of an `int`, the operand class the engine's text-scope inclusion list admits for it)
CRM_NUM = ("import math\nfrom pythscribe import wasm\n\n@wasm\ndef e(x: int) -> float:\n    return math.exp(x)\n\n"
           "def k(x: int) -> str:\n    return f\"{e(x):.3e}\"\n")
SUBJECTS = {"crm": (EXP, "k:float"), "num": (NUM, "k:float"), "crm_num": (CRM_NUM, "k:int")}


def scalar_src(src: str) -> str:
    """The scalar drivers' form of a subject: a str kernel is compiled only on an EXPLICIT request (`@wasm`)."""
    if "-> str" not in src:
        return src
    pre = "" if "from pythscribe import wasm" in src else "from pythscribe import wasm\n"
    return pre + src.replace("def k", "@wasm\ndef k")


def faults_pyths() -> Path:
    p = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(p).is_file(), f"a test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS) is required for the paired control: {p}")
    return Path(p)


def run(exe: Path, *args, fault: str | None = None) -> subprocess.CompletedProcess:
    pre = ["--test-fault", fault] if fault else []
    return subprocess.run([str(exe), *pre, *map(str, args)], capture_output=True, text=True)


def checks_clean(path: Path) -> bool:
    """True iff a file exists at `path` and the RELEASE binary's publish gate accepts it."""
    return path.is_file() and run(PYTHS, "splice", "--check", path).returncode == 0


def scalar_arm(tf: Path, tmp: Path, src: str, fault: str | None) -> tuple[bool, str]:
    """(refused, why): the scalar driver must exit non-zero naming check (c), and leave nothing that passes --check."""
    (tmp / "k.ps").write_text(scalar_src(src))
    r = run(tf, "compile", tmp / "k.ps", "--target", "wasm", "--crm-mutant", "omit-notices", "-o", tmp / "out.js",
            fault=fault)
    refused = r.returncode != 0 and "verify_final" in r.stderr and "(c)" in r.stderr and not checks_clean(tmp / "out.wasm")
    return refused, f"rc={r.returncode} stderr={r.stderr[-400:]!r}"


def engine_arm(tf: Path, tmp: Path, src: str, spec: str, fault: str | None) -> tuple[bool, str]:
    (tmp / "k.ps").write_text(src)
    r = run(tf, "compile", tmp / "k.ps", "--target", "wasm", "--engine", spec, "--crm-mutant", "omit-notices",
            "-o", tmp / "out.js", fault=fault)
    refused = (r.returncode != 0 and "error: engine refusal [kernel-not-compilable]" in r.stderr
               and "publish gate" in r.stderr and not (tmp / "out.wasm").exists())
    return refused, f"rc={r.returncode} stderr={r.stderr[-400:]!r}"


def splice_arm(tf: Path, tmp: Path, src: str, fault: str | None) -> tuple[bool, str]:
    (tmp / "k.ps").write_text(scalar_src(src))
    r = run(tf, "compile", tmp / "k.ps", "--target", "wasm", "--emit-placeholders", "-o", tmp / "p.js")
    assert r.returncode == 0, r.stderr
    s = run(tf, "splice", tmp / "p.wasm", "--crm-mutant", "omit-notices", "-o", tmp / "bad.wasm", fault=fault)
    refused = (s.returncode == 3 and "(test mutant) verify_final RED" in s.stderr
               and (tmp / "bad.wasm").is_file() and not checks_clean(tmp / "bad.wasm"))
    return refused, f"rc={s.returncode} stderr={s.stderr[-400:]!r}"


@pytest.fixture(scope="module", autouse=True)
def _compiler():
    gate(PYTHS.is_file(), f"the release pyths binary is required at {PYTHS}")


@pytest.mark.parametrize("subject", sorted(SUBJECTS))
def test_e2_publish_gate_refuses_on_every_driver(tmp_path, subject):
    """GREEN: every driver refuses the omit-notices artifact through `crm::publish`."""
    tf = faults_pyths()
    src, spec = SUBJECTS[subject]
    for arm, call in (("scalar", lambda d: scalar_arm(tf, d, src, None)),
                      ("engine", lambda d: engine_arm(tf, d, src, spec, None)),
                      ("splice", lambda d: splice_arm(tf, d, src, None))):
        d = tmp_path / arm
        d.mkdir()
        ok, why = call(d)
        assert ok, f"{subject} / {arm}: the publish gate's refusal is not observable: {why}"


@pytest.mark.parametrize("subject", sorted(SUBJECTS))
def test_e2_publish_gate_control_publish_skips_verify_is_red(tmp_path, subject):
    """The paired negative control: with the gate skipped inside `crm::publish`, EVERY arm publishes (its refusal
    assertion goes RED): scalar exit 0, the engine compiles, the splice command exits 0 without the RED line."""
    tf = faults_pyths()
    src, spec = SUBJECTS[subject]
    for arm, call in (("scalar", lambda d: scalar_arm(tf, d, src, "publish_skips_verify")),
                      ("engine", lambda d: engine_arm(tf, d, src, spec, "publish_skips_verify")),
                      ("splice", lambda d: splice_arm(tf, d, src, "publish_skips_verify"))):
        d = tmp_path / arm
        d.mkdir()
        ok, why = call(d)
        assert not ok, f"{subject} / {arm}: the arm stays GREEN with the publish gate skipped (vacuous): {why}"


def test_e2_publish_gate_engine_module_is_import_free_and_checks_clean(tmp_path):
    """The published CRM engine module: empty import section (A.3) and the release gate accepts the written file."""
    (tmp_path / "k.ps").write_text(EXP)
    r = run(PYTHS, "compile", tmp_path / "k.ps", "--target", "wasm", "--engine", "k:float", "-o", tmp_path / "k.js")
    assert r.returncode == 0, r.stderr
    w = tmp_path / "k.wasm"
    assert checks_clean(w)
    wasmtime = pytest.importorskip("wasmtime")
    m = wasmtime.Module(wasmtime.Engine(), w.read_bytes())
    assert list(m.imports) == [], [i.module + "." + i.name for i in m.imports]


def engine_compile(exe: Path, tmp: Path, src: str, spec: str, *extra, fault: str | None = None):
    (tmp / "k.ps").write_text(src)
    w = tmp / "k.wasm"
    if w.exists():
        w.unlink()
    r = run(exe, "compile", tmp / "k.ps", "--target", "wasm", "--engine", spec, *extra, "-o", tmp / "k.js",
            "--quiet", fault=fault)
    return r, (w.read_bytes() if w.is_file() else None)


def test_e2_control_a_link_skipped_is_red(tmp_path):
    """E2.1 (a) `engine_link_skipped`: the CRM kernel keeps its placeholder import; the import rule refuses it."""
    tf = faults_pyths()
    r, w = engine_compile(PYTHS, tmp_path, EXP, "k:float")
    assert r.returncode == 0 and w is not None
    r, w = engine_compile(tf, tmp_path, EXP, "k:float", fault="engine_link_skipped")
    assert r.returncode != 0 and w is None and "engine refusal [" in r.stderr, r.stderr


def test_e2_control_b_publish_keyed_on_crm_is_red(tmp_path):
    """E2.1 (b) `engine_publish_keyed_on_crm` (the pre-E2 condition): a NUM-only kernel is not published, keeps its
    placeholder import, and is refused -- the GREEN arm compiles it."""
    tf = faults_pyths()
    r, w = engine_compile(PYTHS, tmp_path, NUM, "k:float")
    assert r.returncode == 0 and w is not None, r.stderr
    r, w = engine_compile(tf, tmp_path, NUM, "k:float", fault="engine_publish_keyed_on_crm")
    assert r.returncode != 0 and w is None, r.stderr


def test_e2_control_d_always_emit_map_breaks_byte_identity(tmp_path):
    """E2.1 (d): with `publish` on EVERY engine module, the identity rule (no placeholder -> the bytes unchanged) is
    observed by the byte-identity exit; the splicer mutant `always-emit-map` (a map section when nothing is spliced)
    changes a non-splicing module's bytes (or is refused) -- RED on identity."""
    tf = faults_pyths()
    plain = "def k(x: float) -> float:\n    return x * 2.0 + 1.0\n"
    _, good = engine_compile(PYTHS, tmp_path, plain, "k:float")
    _, same = engine_compile(tf, tmp_path, plain, "k:float")
    assert good is not None and same == good  # the fault build without a mutant: identical
    r, bad = engine_compile(tf, tmp_path, plain, "k:float", "--crm-mutant", "always-emit-map")
    assert bad != good, "the identity rule is not observable through publish"
