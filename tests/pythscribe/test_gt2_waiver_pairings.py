"""#518 (GT2): paired negative controls for two still-waivered shipped gates, so their waivers can be dropped.

wasm-cluster-a-binding (verification/wasm_cluster_a_shipped_binding.py; lean_gate.sh + ci.yml)
  Its docstring claims "an n>0 Lean edit -> RED", but only `EXPECTED_PINS` was ever checked. The mutants are
  GENERATED from the Lean source the gate reads (PythExpandVerify.lean): every `#guard pyBoolM` pin flipped
  (true <-> false), every `pyBoolM` definition clause the gate evaluates altered, and one pin dropped. The gate runs
  in-process on a scratch copy of the Lean file (its `LEAN` path re-pointed), against the real ship binary.
  * an IN-DOMAIN pin flip (the value maps to a WASM input, `lean_value_to_input` != None) -> RED naming the pin;
  * an OUT-OF-DOMAIN pin flip (dict / str / lenObj: WASM admission refuses the type) is the gate's documented model
    boundary: it stays GREEN and the gate prints it in its `outside the WASM domain` list -- asserted here, so the
    boundary is a measured fact rather than a claim;
  * a clause mutant -> RED (the Lean-clause rows' expected values are computed from the clause);
  * a dropped pin -> RED (`EXPECTED_PINS`).
  Green-before: the unmutated copy is GREEN (so no mutant passes because the gate fails for an unrelated reason).

jsinterop-suite (tests/jsinterop/run.mjs; ci.yml)
  Pinned-expectation suite. Mutants generated from cases.json: EVERY case's expectation altered at once (each
  case id must be reported as a failure), an EMPTY cases.json and a SHRUNK one (both RED via the new count pin),
  and a filtered run (`run.mjs <id>`), which is a diagnostic narrowing and must not print the gate's PASS line.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node

sys.path.insert(0, str(REPO / "tests" / "conformance"))
import spawn  # noqa: E402

VERIF = REPO / "verification"
LEAN = VERIF / "PythExpandVerify.lean"


def _pyths() -> str:
    exe = "pyths.exe" if os.name == "nt" else "pyths"
    for cand in (os.environ.get("PYTHS_BIN"), os.environ.get("PYTHSCRIBE_PYTHS"), str(REPO / "target" / "release" / exe)):
        if cand and Path(cand).is_file():
            return cand
    gate(False, f"no pyths binary (set PYTHS_BIN or build target/release/{exe})")
    raise AssertionError("unreachable")


def _oracle_ok() -> bool:
    try:
        return subprocess.run([*spawn.oracle_argv(), "-c", "print(1)"], capture_output=True).returncode == 0
    except OSError:
        return False


# ------------------------------------------------------------------------------------------ wasm-cluster-a-binding
def _binding_module():
    gate(_oracle_ok(), "the CPython oracle is not runnable")
    gate(bool(shutil.which("node")), "node is required")
    os.environ.setdefault("PYTHS_BIN", _pyths())
    import importlib.util
    spec = importlib.util.spec_from_file_location("gt2_wasm_cluster_a", VERIF / "wasm_cluster_a_shipped_binding.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _run_binding(mod, lean_text: str, tmp: Path) -> tuple[int, str]:
    p = tmp / "PythExpandVerify.lean"
    p.write_text(lean_text, encoding="utf-8", newline="\n")
    old_lean, old_argv = mod.LEAN, sys.argv
    mod.LEAN, sys.argv = p, [str(VERIF / "wasm_cluster_a_shipped_binding.py")]
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            try:
                rc = mod.main()
            except AssertionError as e:              # the gate's own integrity asserts (pin count, clause shape)
                print(f"ASSERTION: {e}")
                rc = 1
            except SystemExit as e:                  # eval_clause's clean FAIL
                print(str(e))
                rc = 1 if e.code not in (0, None) else 0
    finally:
        mod.LEAN, sys.argv = old_lean, old_argv
    return rc, buf.getvalue()


def _pin_mutants(text: str, mod) -> list[tuple[str, str, bool]]:
    """(name, mutated text, in_domain) for every `#guard pyBoolM` pin flipped."""
    out = []
    for m in mod.GUARD.finditer(text):
        val, lit = m.group(1), m.group(2)
        flipped = "false" if lit == "true" else "true"
        line = m.group(0)
        new = line[: -len(lit)] + flipped
        out.append((f"pin-flip:{val}", text[: m.start()] + new + text[m.end():], mod.lean_value_to_input(val) is not None))
    return out


def _clause_mutants(text: str, mod) -> list[tuple[str, str]]:
    """Every pyBoolM clause the gate EVALUATES (.num / .list / .bool), altered: the first `0` -> `1`, else the body
    replaced by its boolean opposite literal."""
    m = mod.CLAUSE.search(text)
    assert m, "pyBoolM definition not found -- re-aim the control"
    out = []
    body_start = m.start(1)
    for lm in re.finditer(r"^  \| \.(\w+)(?: (\w+))? => (.+)$", m.group(1), re.M):
        ctor, body = lm.group(1), lm.group(3)
        if ctor not in ("num", "list", "bool"):
            continue
        new_body = body.replace("0", "1", 1) if "0" in body else ("true" if body.strip() == "false" else "false")
        a, b = body_start + lm.start(3), body_start + lm.end(3)
        out.append((f"clause:{ctor}", text[:a] + new_body + text[b:]))
    return out


def test_wasm_cluster_a_binding_is_green_before(tmp_path):
    mod = _binding_module()
    rc, out = _run_binding(mod, LEAN.read_text(encoding="utf-8"), tmp_path)
    assert rc == 0 and "[wasm_cluster_a_binding] OK:" in out, out


def test_wasm_cluster_a_binding_every_generated_lean_mutant_is_red_or_a_declared_boundary(tmp_path):
    mod = _binding_module()
    text = LEAN.read_text(encoding="utf-8")
    pins = _pin_mutants(text, mod)
    clauses = _clause_mutants(text, mod)
    assert len(pins) == mod.EXPECTED_PINS and len(clauses) == 3, (len(pins), len(clauses))
    survivors, boundary = [], []
    for name, mutated, in_domain in pins:
        rc, out = _run_binding(mod, mutated, tmp_path)
        val = name.split(":", 1)[1]
        if in_domain:
            if not (rc == 1 and re.search(rf"FAIL: pin:{re.escape(val)}:(truth|not): Lean literal", out)):
                survivors.append((name, rc, out[-600:]))
        else:
            # the model boundary: GREEN, and the gate itself names the value as outside the WASM domain
            assert rc == 0 and val in out.split("outside the WASM domain", 1)[1].splitlines()[0], (name, out[-600:])
            boundary.append(val)
    for name, mutated in clauses:
        rc, out = _run_binding(mod, mutated, tmp_path)
        if not (rc == 1 and "FAIL: def:" in out):
            survivors.append((name, rc, out[-600:]))
    # one pin dropped -> the count pin
    first = mod.GUARD.search(text)
    rc, out = _run_binding(mod, text[: first.start()] + "-- dropped\n" + text[first.end() + 1:], tmp_path)
    if not (rc == 1 and "pinned — acknowledge the change" in out):
        survivors.append(("pin-dropped", rc, out[-600:]))
    assert not survivors, f"Lean mutants the gate did NOT catch: {survivors}"
    # the boundary is exactly the out-of-domain pins (computed by the gate's own mapping), and it is not everything
    assert 0 < len(pins) - len(boundary), "no pin is bound on the WASM path -- the gate would be vacuous"


# ------------------------------------------------------------------------------------------ jsinterop-suite
JSI = REPO / "tests" / "jsinterop"


def _module_closure(entry: Path) -> list[str]:
    """The repo-relative in-repo ES module closure of ``entry`` (tests/differential/rewire.mjs localModuleClosure)."""
    rewire = (REPO / "tests" / "differential" / "rewire.mjs").as_uri()
    code = (f"import {{ localModuleClosure }} from {json.dumps(rewire)}; "
            f"console.log(JSON.stringify(localModuleClosure({json.dumps(str(entry))}, {json.dumps(str(REPO))})));")
    r = subprocess.run([gate_node(), "--input-type=module", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


def _jsi_tree(tmp: Path, cases: list[dict] | None) -> Path:
    d = tmp / "tests" / "jsinterop"
    d.mkdir(parents=True)
    # relfix: run.mjs's in-repo module closure (rewire.mjs localModuleClosure, the ONE derivation), never a hand list
    for rel in _module_closure(JSI / "run.mjs"):
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, tmp / rel)
    src_cases = json.loads((JSI / "cases.json").read_text(encoding="utf-8"))
    (d / "cases.json").write_text(json.dumps(src_cases if cases is None else cases), encoding="utf-8")
    shutil.copytree(REPO / "runtime", tmp / "runtime", ignore=shutil.ignore_patterns("node_modules"))
    return d / "run.mjs"


def _jsi_run(run_mjs: Path, *args: str) -> subprocess.CompletedProcess:
    env = os.environ | {"PYTHS_BIN": _pyths()}
    return subprocess.run([gate_node(), str(run_mjs), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, cwd=str(run_mjs.parents[2]))


def _committed_cases() -> list[dict]:
    return json.loads((JSI / "cases.json").read_text(encoding="utf-8"))


def _jsi_real_verdict() -> str:
    """The suite's verdict line on the REAL tree."""
    r = subprocess.run([gate_node(), str(JSI / "run.mjs")], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=os.environ | {"PYTHS_BIN": _pyths()}, cwd=str(REPO))
    return next(ln for ln in r.stdout.splitlines() if ln.startswith("[jsinterop] ") and " total" in ln)


def test_jsinterop_green_before_and_every_expectation_mutant_is_red(tmp_path):
    cases = _committed_cases()
    # GREEN-before is GREEN, never mere agreement with the real tree: the real suite passes every committed case,
    # and the scratch copy (the mutants' baseline) reproduces that GREEN verdict
    green = f"[jsinterop] {len(cases)} pass / {len(cases)} total"
    assert _jsi_real_verdict() == green, f"the real jsinterop suite is not GREEN: {_jsi_real_verdict()!r}"
    r = _jsi_run(_jsi_tree(tmp_path / "green", None))
    out = r.stdout + r.stderr
    assert r.returncode == 0 and green in out.splitlines(), out
    mutated = []
    for c in cases:
        c = dict(c)
        if c.get("expect_compile_error"):
            c["expect_compile_error"] = False         # the pinned compile failure is now "expected to run"
        else:
            exp = c["expected"]
            c["expected"] = (exp + ["<gt2-mutant>"]) if isinstance(exp, list) else exp + "<gt2-mutant>"
        mutated.append(c)
    r = _jsi_run(_jsi_tree(tmp_path / "mut", mutated))
    out = r.stdout + r.stderr
    assert r.returncode == 1 and f"[jsinterop] 0 pass / {len(cases)} total" in out, out
    missing = [c["id"] for c in cases if f"  - {c['id']}:" not in out]
    assert not missing, f"mutated cases not reported as failures: {missing}"


@pytest.mark.parametrize("shape", ["empty", "shrunk", "grown"])
def test_jsinterop_case_count_is_pinned(tmp_path, shape):
    cases = _committed_cases()
    rows = {"empty": [], "shrunk": cases[:-1], "grown": cases + [dict(cases[0], id="gt2_extra_case")]}[shape]
    r = _jsi_run(_jsi_tree(tmp_path, rows))
    out = r.stdout + r.stderr
    assert r.returncode == 1 and "[jsinterop] CASE COUNT" in out, out


def test_jsinterop_filtered_run_is_not_the_gate_verdict(tmp_path):
    cases = _committed_cases()
    r = _jsi_run(_jsi_tree(tmp_path, None), cases[0]["id"])
    out = r.stdout + r.stderr
    assert r.returncode == 0 and "[jsinterop] 1 pass / 1 total (FILTERED: not the gate verdict)" in out, out
    r = _jsi_run(_jsi_tree(tmp_path / "x", None), "gt2-no-such-case")
    assert r.returncode == 1 and "selected no case" in r.stdout + r.stderr, r.stdout + r.stderr


def test_jsinterop_every_case_representation_and_mode_is_judged(tmp_path):
    """The coverage axes of run.mjs's module body (COVERAGE_GT2.md): `src` / `expected` as a string or an array, a
    trailing newline, `--show` (a passing and a failing case), a non-array cases.json, the default binary path, and a
    pinned compile error that now compiles. Each variant is derived from a committed case."""
    cases = _committed_cases()
    c0 = next(c for c in cases if not c.get("expect_compile_error"))
    cerr = next(c for c in cases if c.get("expect_compile_error"))
    src = "\n".join(c0["src"]) if isinstance(c0["src"], list) else c0["src"]
    exp = c0["expected"]
    variants = [dict(c0, id="gt2_str_src", src=src), dict(c0, id="gt2_str_src_nl", src=src + "\n"),
                dict(c0, id="gt2_arr_expected", expected=(exp if isinstance(exp, list) else exp.split("\n"))),
                dict(c0, id="gt2_compiles_but_pinned_error", expect_compile_error=True), dict(cerr),
                dict(c0, id="gt2_runtime_fail", src="raise ValueError('gt2')")]
    run_mjs = _jsi_tree(tmp_path, variants)
    ids = [v["id"] for v in variants[:3]]
    r = _jsi_run(run_mjs, *ids)
    assert r.returncode == 0 and "[jsinterop] 3 pass / 3 total (FILTERED" in r.stdout, r.stdout + r.stderr
    r = _jsi_run(run_mjs, "gt2_compiles_but_pinned_error")
    assert r.returncode == 1 and "expected a compile error but compilation succeeded" in r.stdout, r.stdout
    r = _jsi_run(run_mjs, "--show", c0["id"], cerr["id"], "gt2_str_src", "gt2_runtime_fail")
    assert r.returncode == 0 and "=== gt2_str_src ===" in r.stdout and f"=== {cerr['id']} ===\n[FAILED]" in r.stdout, r.stdout
    assert "=== gt2_runtime_fail ===\n[FAILED]" in r.stdout and "ValueError" in r.stdout, r.stdout
    # a non-array cases.json -> CASE COUNT
    (run_mjs.parent / "cases.json").write_text("{}", encoding="utf-8")
    r = _jsi_run(run_mjs)
    assert r.returncode == 1 and "cases.json holds a non-array" in r.stdout, r.stdout
    # the default binary path (no PYTHS_BIN): the tree's own target/release/pyths
    (run_mjs.parent / "cases.json").write_text(json.dumps(variants[:1]), encoding="utf-8")
    exe = "pyths.exe" if os.name == "nt" else "pyths"
    (tmp_path / "target" / "release").mkdir(parents=True)
    shutil.copy2(_pyths(), tmp_path / "target" / "release" / exe)
    env = {k: v for k, v in os.environ.items() if k != "PYTHS_BIN"}
    r = subprocess.run([gate_node(), str(run_mjs), "gt2_str_src"], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, cwd=str(tmp_path))
    assert r.returncode == 0 and "[jsinterop] 1 pass / 1 total" in r.stdout, r.stdout + r.stderr
