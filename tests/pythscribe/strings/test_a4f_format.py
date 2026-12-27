"""V-A4-10 -- formatting equals CPython; F.1's reference + size ledger; F.3's parse half (spec
22-10-26-lib-a4-string-subset, plan A4-F exit).

GREEN rows and their paired negative controls (each control must turn the verdict RED with ITS reason):

* the formatting corpus (every admitted presentation x the generated values, the nine SPOTs) on the JS twin, the pip
  `@wasm` wasmtime lane and the node glue == CPython 3.14.7 (`a4f_format.run`); controls: the four codec mutants
  (half-away, 17-digit-repr, exp-threshold, byte-width), each RED on its SPOT on BOTH WASM hosts with the committed-blob
  sandwich GREEN (`run_mutant`), and a perturbed leg outcome RED in the comparator;
* the parse half (F.3): the committed `num` unit's `num_parse_float` / `num_parse_int` exports == `float(s)` /
  `int(s, base)` on every ASCII-grammar reference row; control: the export driven without its PEP 515 scratch RED;
* the native reference (`crates/pyths_numtext/tests/reference.jsonl`) is a fresh generation under the oracle;
  control: a perturbed copy RED;
* the size ledger equals the committed blob's measurement; control: a tampered ledger number RED.
"""
from __future__ import annotations

import locale
import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4legs as L  # noqa: E402
import a4f_format as F  # noqa: E402
import a4f_size_ledger as SL  # noqa: E402
from conftest import copy_py_closure, gate  # noqa: E402

REPO = F.REPO
GEN = REPO / "crates" / "pyths_numtext" / "tests" / "gen_reference.py"


def _prereqs():
    cmd, why = L.oracle_command()
    gate(cmd is not None, f"A4-F harness oracle: {why}")
    gate(L.pyths_bin() is not None, "A4-F harness: the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")
    gate(L.node_bin() is not None, "A4-F harness: node on PATH (the JS twin and the glue leg)")
    try:
        import wasmtime  # noqa: F401
    except ImportError:
        gate(False, "A4-F harness: wasmtime in the test interpreter")
    return cmd


@pytest.fixture(scope="module")
def green(tmp_path_factory):
    _prereqs()
    return F.run(work=tmp_path_factory.mktemp("a4f"))


def test_v_a4_10_formatting_equals_cpython_on_every_leg(green):
    v = green
    print("[a4f]", v.stats)
    assert v.green, v.problems[:20] + v.pending
    s = v.stats
    assert s["rows"] >= 2000 and s["kernels"] >= 90, s
    # every WASM row equal; the JS twin equal except the PINNED pre-existing class (strict ratchet in `compare`)
    assert s["equal"]["wasmtime"] == s["equal"]["glue"] == s["rows"], s
    assert s["equal"]["js"] + sum(s["js_known"].values()) == s["rows"], s


def test_v_a4_10_comparator_and_integrity_controls_are_red():
    """The comparator can fail: a perturbed WASM outcome, a dropped row, a refused (non-admitted) row are RED."""
    c = F.build(per=2)
    for r in c.rows:
        r.expect = None  # the comparator alone (the SPOT statements are checked on the real run)
    ok = ("ok", ("s", "x"))
    base = {"cpython": [ok] * len(c.rows), "glue": [ok] * len(c.rows)}
    v = F.Verdict()
    F.compare(c, copy.deepcopy(base), v)
    assert v.green, v.problems
    for name, mutate, reason in [
        ("perturbed", lambda o: o["glue"].__setitem__(3, ("ok", ("s", "y"))), "glue != CPython"),
        ("dropped", lambda o: o["glue"].pop(), "INTEGRITY"),
        ("refused", lambda o: o["glue"].__setitem__(0, ("compile", "cannot be honored")), "ADMISSION")]:
        outs = copy.deepcopy(base)
        mutate(outs)
        v = F.Verdict()
        F.compare(c, outs, v)
        assert any(reason in p for p in v.problems), (name, v.problems)


@pytest.mark.parametrize("mutant", sorted(F.MUTANTS))
def test_v_a4_10_codec_mutant_is_red_on_both_wasm_hosts(mutant, tmp_path):
    from _crm_support import RELEASE_MACHINE, need_toolchain

    _prereqs()
    need_toolchain(RELEASE_MACHINE)     # the mutant codec is built by scripts/crm/build_crm_blob.py
    v = F.run_mutant(mutant, work=tmp_path)
    print("[a4f mutant]", mutant, v.stats)
    assert not v.pending, v.pending
    # run_mutant reports a problem when the mutant stayed GREEN on a host or the committed sandwich was not GREEN
    assert v.problems == [], v.problems
    spot = F.MUTANTS[mutant][1]
    for host in ("glue", "wasmtime"):
        assert v.stats[f"committed/{host}/{spot}"] == "equal", v.stats
        assert v.stats[f"mutant/{host}/{spot}"] != "equal", (host, v.stats)


def test_f3_parse_half_equals_cpython_float_and_int_on_the_ascii_grammar(tmp_path):
    _prereqs()
    v = F.run_parse_wasm(tmp_path / "ok")
    print("[a4f parse]", v.stats)
    assert v.green, v.problems[:20]
    assert v.stats["float_rows"] > 4000 and v.stats["int_rows"] > 4000, v.stats
    # paired control: the export driven without its scratch area (a null `scratch`: the ABI then answers ValueError)
    # is RED, on the underscore rows among others (the checker is bound to the export's answers)
    bad = F.run_parse_wasm(tmp_path / "mut", no_scratch=True)
    assert any("_" in p.split("):")[0] for p in bad.problems), bad.problems[:5]
    assert len(bad.problems) > 1000, len(bad.problems)


def test_f1_reference_is_fresh_and_a_perturbed_copy_is_red(tmp_path):
    cmd = _prereqs()
    r = subprocess.run([*cmd, "-I", str(GEN), "--check"], capture_output=True, text=True, encoding=locale.getpreferredencoding(False))
    assert r.returncode == 0, r.stdout + r.stderr
    d = tmp_path / "tests"
    d.mkdir()
    copy_py_closure(GEN, d, isolated=True)  # relfix r2: GEN's import closure (THE derivation; it runs `-I`)
    rows = (GEN.parent / "reference.jsonl").read_text(encoding="ascii").splitlines()
    rows[7] = rows[7].replace('"ok"', '"err"', 1) if '"ok"' in rows[7] else rows[7] + " "
    (d / "reference.jsonl").write_text("\n".join(rows) + "\n", encoding="ascii", newline="\n")
    r = subprocess.run([*cmd, "-I", str(d / GEN.name), "--check"], capture_output=True, text=True, encoding=locale.getpreferredencoding(False))
    assert r.returncode == 1 and "numtext-reference: RED" in r.stderr, r.stdout + r.stderr


def test_f1_size_ledger_is_current_and_a_tampered_ledger_is_red():
    row = SL.measure()
    ledger = json.loads(SL.LEDGER.read_text(encoding="utf-8"))
    assert SL.problems(row, ledger) == []
    assert row["need"] <= row["crm_need"] and row["entries"]["format"]["reach_code_plus_data"] <= 65536
    bad = dict(ledger, wasm_bytes=ledger["wasm_bytes"] + 1)
    assert any("wasm_bytes" in p for p in SL.problems(row, bad))
