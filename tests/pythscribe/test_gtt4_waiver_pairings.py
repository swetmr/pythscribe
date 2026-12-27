"""#518 / #482 tranche 4 (GTT4): paired negative controls for the remaining waived shipped gates.

Every pairing has one shape. The gate's REAL entrypoint (the committed script, copied byte-identically into a scratch
MIRROR of the files it resolves, and hash-checked against the repository copy) runs on a CLEAN fixture and must be
GREEN; then each fault is planted into the mirror's INPUTS (never into the gate) and the same entrypoint must be RED
for its pinned reason. The planted faults are generated from the fixture where a family exists (every kernel leg,
every template, every scaffolded file, every compound statement the corpus uses). Each observed outcome is emitted
as a pytest property (`_record`; inert outside a `--junitxml` run) BEFORE the assertion that judges it.

Fixture links go through `_dir_link` (a symlink, else a directory junction), files are copied, and every child is
spawned with an argv list (no shell), so each control runs on a Windows host as well as on POSIX.

livermore-differential (tests/differential/livermore/run.mjs)
  Mirror: run.mjs + the 24 kernels + oracle_python.mjs + a copy of runtime/. A planted runtime copy perturbs the
  printed output of ONE program (one kernel on one leg: `<kernel>.js.run.mjs` or `<kernel>.js_wasm.run.mjs`), so the
  gate must report exactly that kernel (`23 pass / 24`). A removed kernel is RED on the kernel-count pin; an
  unrunnable oracle under PYTHS_ORACLE_REQUIRED=1 is RED (without it the script's documented skip is recorded as the
  measured boundary: that is how ci.yml calls it).

grammar-differential-fuzz-gen (tests/differential/fuzz_gen.mjs) and identifier-sanitization
(tests/differential/gen_identifier_cases.mjs)
  Mirror: the script + harness.mjs + oracle_python.mjs + the ship binary + a runtime copy. A planted output
  divergence in ONE generated case (fuzz: the first and the last case of the seed; identifiers: one case per
  template) must be RED naming exactly that case. The shape checks: an oracle that rejects every candidate leaves
  the fuzzer short of its n programs (`CASE COUNT RED`); an oracle that rejects one legal identifier shrinks the
  suite (`SHAPE RED`); an unrunnable oracle under PYTHS_ORACLE_REQUIRED=1 is RED.

pbt-cluster-a (tests/differential/wasm_net/pbt_cluster_a.py)
  Mirror: tests/differential/wasm_net/ + oracle_python.py. The raw-export runner (`run_wasm_direct.mjs`) returns a
  wrong value for ONE function (generated over an int, a bool and a float return): RED naming it. HYPOTHESIS_MAX of
  0 / -1 / a non-integer: `EXAMPLE BUDGET RED` (never a Hypothesis traceback).

test-packaging (scripts/test-packaging.mjs)
  Mirror: the script + runtime/ + the three packages + SKILL*.md. Planted broken packages: the runtime tarball
  without its sources, the vite plugin no longer compiling `.ps`, the scaffolder dropping each generated file
  (generated over its 5 files), a scaffold template that does not compile. Measured boundary: a broken
  next-plugin-pyths is GREEN (the script packs it but never installs it).

grammar-fuzz (scripts/grammar-fuzz.py --generate 2000 --fail-on-new)
  Mirror: a throwaway git repository holding the script, grammar/pyths.lark and a tracked corpus (the 24 Livermore
  kernels). The clean grammar is the shipped one with ONE generated edit: the `"await" factor` alternative removed,
  which is the class main is RED on (pre-existing; plans/RCA_gtt4.md section 6). Planted false accepts: the `:` of
  each compound header the generator reaches made optional (untriaged signature RED). Planted false rejects: each
  compound statement the corpus uses dropped from `?compound_stmt` (`false reject(s)` RED). The shape checks: an
  untracked corpus (population 0) and a grammar that derives one string (fewer than the requested 2000) are RED.

wasm-net (tests/differential/wasm_net/wasm_net.py)
  A LIVE planted miscompile. Mirror: wasm_net/ + oracle_python.py + a runtime copy + the pythscribe package (a
  directory link). Setup (not a verdict): the mirror's baseline is pinned with `--update-baseline` from the
  test-faults compiler with NO fault. Clean: the same compiler, the gate's CI argv -> `ratchet OK`. Planted:
  WASM_NET_TEST_FAULT = one codegen fault -> the two-sided ratchet fails with REGRESSION. Clean and planted differ
  only in the fault, so the RED is attributable to it alone.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node

sys.path.insert(0, str(REPO / "tests" / "conformance"))
import spawn  # noqa: E402

EXE = ".exe" if os.name == "nt" else ""
DIFF = REPO / "tests" / "differential"
# A RED that carries one of these crashed or failed to load: it is not the planted-reason RED.
CRASH = ("Traceback (most recent call last)", "ERR_MODULE_NOT_FOUND", "SyntaxError:", "ReferenceError:",
         "Cannot find module")


# ------------------------------------------------------------------------------------------ shared helpers
def _record(record_property, gate_id: str, case: str, kind: str, expect: str, observed: str, rc: int | None,
            reason: str = "") -> None:
    """One observed control outcome, as a pytest property. kind: clean (expect GREEN), plant (expect RED for the
    pinned reason), boundary (a declared non-RED cell, expect GREEN). Called BEFORE the assertion that judges it."""
    record_property("control_case", json.dumps(
        {"gate": gate_id, "case": case, "kind": kind, "expect": expect, "observed": observed, "rc": rc,
         "reason": reason[-300:], "platform": os.name}, sort_keys=True))


def _dir_link(link: Path, target: Path) -> None:
    """A directory link (THE shared helper `_platform_links.dir_link`: a symlink, else a junction; never a skip),
    its parent made first."""
    from _platform_links import dir_link

    link.parent.mkdir(parents=True, exist_ok=True)
    dir_link(link, target)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


IGNORE = shutil.ignore_patterns("node_modules", "__pycache__", ".scratch", "evidence", "corpus_dump", ".hypothesis")


def _mirror(root: Path, rels: list[str]) -> Path:
    """Copy each repo-relative file / directory to the same path under `root`; return `root`."""
    for rel in rels:
        src, dst = REPO / rel, root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, ignore=IGNORE, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
    return root


def _entry(root: Path, rel: str) -> Path:
    """The mirrored entrypoint, proven byte-identical to the committed one (the gate is never edited)."""
    p = root / rel
    assert _sha(p) == _sha(REPO / rel), f"the mirrored {rel} differs from the repository copy"
    return p


def _pyths() -> str:
    for cand in (os.environ.get("PYTHS_BIN"), os.environ.get("PYTHSCRIBE_PYTHS"),
                 str(REPO / "target" / "release" / f"pyths{EXE}")):
        if cand and Path(cand).is_file():
            return cand
    gate(False, f"no pyths binary (set PYTHS_BIN or build target/release/pyths{EXE})")
    raise AssertionError("unreachable")


def _tf_pyths() -> str:
    for cand in (os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS"),
                 str(REPO / "target" / "test-faults" / "release" / f"pyths{EXE}")):
        if cand and Path(cand).is_file():
            return cand
    gate(False, "no test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS; pip_suite_gate.sh builds it)")
    raise AssertionError("unreachable")


def _oracle() -> list[str]:
    argv = spawn.oracle_argv()
    try:
        ok = subprocess.run([*argv, "-c", "import sys; assert sys.version_info[:2] == (3, 14)"],
                            capture_output=True).returncode == 0
    except OSError:
        ok = False
    gate(ok, f"oracle CPython 3.14 not runnable as {argv!r} (PYTHS_ORACLE_PYTHON)")
    return argv


def _bin_into(root: Path, src: str) -> None:
    """The ship binary at <root>/target/release/pyths[.exe] (harness.mjs resolves it there): a hard link, else a copy."""
    dst = root / "target" / "release" / f"pyths{EXE}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _run(argv: list, cwd: Path, extra: dict | None = None, drop: tuple = (), timeout: int = 1800) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k not in drop and k not in ("PYTHS_ORACLE_REQUIRED", "GTT4_PLANT")}
    env.update(extra or {})
    r = subprocess.run([str(a) for a in argv], cwd=str(cwd), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _verdict(rc: int) -> str:
    return "GREEN" if rc == 0 else "RED"


def _no_crash(out: str) -> list[str]:
    return [c for c in CRASH if c in out]


# The planted runtime fault: appended to a COPY of runtime/src/index.js. `export *` re-exports pyPrint from
# operators.js; this local export shadows it (an ES module's own export wins over a star export). It prints one extra
# token for the ONE program whose entry file name GTT4_PLANT names; every other program is unchanged.
RUNTIME_PLANT = """
// GTT4 planted fault (a scratch fixture only; never in the repository runtime).
import { pyPrint as __gtt4RealPrint } from "./operators.js";
const __gtt4Program = process.env.GTT4_PLANT || "";
const __gtt4Entry = String(process.argv[1] || "").replace(/\\\\/g, "/").split("/").pop();
export function pyPrint(...args) {
    if (__gtt4Program && __gtt4Entry === __gtt4Program) return __gtt4RealPrint(...args, "GTT4_PLANTED");
    return __gtt4RealPrint(...args);
}
"""


def _plant_runtime(root: Path) -> None:
    idx = root / "runtime" / "src" / "index.js"
    text = idx.read_text(encoding="utf-8")
    assert 'export * from "./operators.js";' in text, "runtime/src/index.js no longer star-exports operators.js"
    idx.write_text(text + RUNTIME_PLANT, encoding="utf-8", newline="\n")


# An oracle wrapper (run by the oracle interpreter itself): forwards to the real oracle, except that it answers
# `-c <code>` with exit 1 when <code> matches GTT4_ORACLE_REJECT (a regex). The availability probe `print(1)` is
# always forwarded, so the gate believes the oracle is healthy.
ORACLE_PLANT = r'''
import json, os, re, subprocess, sys
real = json.loads(os.environ["GTT4_REAL_ORACLE"])
args = sys.argv[1:]
pat = os.environ.get("GTT4_ORACLE_REJECT")
# The program under judgment is `-c <code>`, or, through spawnOracleProgram (tests/differential/oracle_python.mjs), the
# bytes on stdin of a constant `-c` driver that reads them: the pattern is matched against the PROGRAM in both forms.
data = None
code = args[1] if len(args) >= 2 and args[0] == "-c" else None
if code is not None and "stdin.buffer.read()" in code:
    data = sys.stdin.buffer.read()
    code = data.decode("utf-8")
if pat and code is not None and code != "print(1)" and re.search(pat, code):
    sys.stderr.write("gtt4 planted oracle: rejected\n")
    sys.exit(1)
sys.exit(subprocess.run([*real, *args], input=data).returncode)
'''


def _planted_oracle(root: Path, oracle: list[str], reject: str) -> dict:
    script = root / "gtt4_oracle.py"
    script.write_text(ORACLE_PLANT, encoding="utf-8")
    assert not any(c.isspace() for c in str(script)) and not any(any(c.isspace() for c in a) for a in oracle), \
        "the oracle argv is whitespace-split by oracle_python.mjs: a path with a space cannot be planted"
    return {"PYTHS_ORACLE_PYTHON": " ".join([*oracle, str(script)]), "GTT4_REAL_ORACLE": json.dumps(oracle),
            "GTT4_ORACLE_REJECT": reject}


NO_ORACLE = "gtt4-no-such-python"


# ------------------------------------------------------------------------------------------ livermore-differential
LIVERMORE = "tests/differential/livermore/run.mjs"


def _kernels() -> list[str]:
    ks = sorted(p.stem for p in (DIFF / "livermore").glob("k[0-9][0-9]_*.ps"))
    assert len(ks) == 24, ks
    return ks


def _livermore_fixture(root: Path, planted: bool, drop: str | None = None) -> Path:
    rels = [LIVERMORE, "tests/differential/oracle_python.mjs", "runtime"]
    rels += [f"tests/differential/livermore/{k}.ps" for k in _kernels() if k != drop]
    _mirror(root, rels)
    if planted:
        _plant_runtime(root)
    return _entry(root, LIVERMORE)


def _livermore_failed(out: str) -> list[str]:
    return re.findall(r"^  - (k\d\d_\w+):", out, re.M)


def test_livermore_clean_fixture_green_and_one_kernel_divergence_per_leg_is_red_naming_it(tmp_path, record_property):
    gate_node()
    oracle, pyths = _oracle(), _pyths()
    env = {"PYTHS_BIN": pyths, "PYTHS_ORACLE_PYTHON": " ".join(oracle)}
    entry = _livermore_fixture(tmp_path / "clean", planted=False)
    rc, out = _run(["node", entry], entry.parent, env)
    _record(record_property, "livermore-differential", "clean", "clean", "GREEN", _verdict(rc), rc, out)
    assert rc == 0 and "[livermore] 24 pass / 24 kernels" in out, out[-2000:]
    entry = _livermore_fixture(tmp_path / "planted", planted=True)
    ks = _kernels()
    for k in (ks[0], ks[-1]):
        for leg in ("js", "js_wasm"):
            rc, out = _run(["node", entry], entry.parent, {**env, "GTT4_PLANT": f"{k}.{leg}.run.mjs"})
            failed = _livermore_failed(out)
            ok = rc == 1 and failed == [k] and "[livermore] 23 pass / 24 kernels" in out and not _no_crash(out)
            _record(record_property, "livermore-differential", f"plant:{k}:{leg}", "plant", "RED",
                    _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
            assert ok, (k, leg, failed, out[-2000:])
            leg_line = re.search(rf"^      {'js' if leg == 'js' else 'wasm'}:\s+(.*)$", out, re.M)
            assert leg_line and "GTT4_PLANTED" in leg_line.group(1), out[-2000:]


def test_livermore_kernel_settled_to_the_js_twin_is_red_naming_it(tmp_path, record_property):
    """The js+wasm leg must COMPLETE in WASM, not only print CPython's value. k14 at loop 210 drives `int(xx[k])` past
    2**63 (the `__ovf` flag of the int(float) lowering), so the glue re-runs the exact JS twin and the output still
    equals CPython's: only the route check can see it. Loop 209 stays in WASM (the boundary row, GREEN)."""
    gate_node()
    oracle, pyths = _oracle(), _pyths()
    env = {"PYTHS_BIN": pyths, "PYTHS_ORACLE_PYTHON": " ".join(oracle)}
    k = "k14_pic_1d"
    for loop, want in ((209, "GREEN"), (210, "RED")):
        entry = _livermore_fixture(tmp_path / f"loop{loop}", planted=False)
        ps = entry.parent / f"{k}.ps"
        text = ps.read_text(encoding="utf-8")
        assert "k14_pic1d(600, 2)" in text, "the k14 driver call changed"
        ps.write_text(text.replace("k14_pic1d(600, 2)", f"k14_pic1d(600, {loop})"), encoding="utf-8", newline="\n")
        rc, out = _run(["node", entry], entry.parent, env)
        if want == "GREEN":
            ok = rc == 0 and "[livermore] 24 pass / 24 kernels" in out
        else:
            ok = (rc == 1 and _livermore_failed(out) == [k] and "[livermore] 23 pass / 24 kernels" in out
                  and "did not complete in WASM (1 call(s), 1 settled to the JS twin)" in out and not _no_crash(out))
        _record(record_property, "livermore-differential", f"{'boundary' if want == 'GREEN' else 'plant'}:{k}:loop{loop}",
                "boundary" if want == "GREEN" else "plant", want,
                _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
        assert ok, (loop, out[-2000:])


def test_livermore_dropped_kernel_and_required_oracle_are_red(tmp_path, record_property):
    gate_node()
    oracle, pyths = _oracle(), _pyths()
    env = {"PYTHS_BIN": pyths, "PYTHS_ORACLE_PYTHON": " ".join(oracle)}
    entry = _livermore_fixture(tmp_path / "drop", planted=False, drop=_kernels()[11])
    rc, out = _run(["node", entry], entry.parent, env)
    ok = rc == 1 and "expected 24 kernels, found 23" in out
    _record(record_property, "livermore-differential", "plant:kernel-dropped", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-2000:]
    entry = _livermore_fixture(tmp_path / "oracle", planted=False)
    rc, out = _run(["node", entry], entry.parent, {**env, "PYTHS_ORACLE_PYTHON": NO_ORACLE, "PYTHS_ORACLE_REQUIRED": "1"})
    ok = rc == 1 and "refusing a vacuous pass" in out
    _record(record_property, "livermore-differential", "plant:oracle-absent-required", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-2000:]
    rc, out = _run(["node", entry], entry.parent, {**env, "PYTHS_ORACLE_PYTHON": NO_ORACLE})
    _record(record_property, "livermore-differential", "boundary:oracle-absent-not-required", "boundary", "GREEN",
            _verdict(rc), rc, out)
    assert rc == 0 and "skipping" in out, out[-2000:]


# ------------------------------------------------------------------------------------------ fuzz-gen / identifiers
FUZZ = "tests/differential/fuzz_gen.mjs"
IDENT = "tests/differential/gen_identifier_cases.mjs"
FUZZ_SEED, FUZZ_N = 20260703, 300


def _harness_fixture(root: Path, script: str, planted: bool) -> Path:
    _mirror(root, [script, "tests/differential/harness.mjs", "tests/differential/oracle_python.mjs", "runtime"])
    _bin_into(root, _pyths())
    if planted:
        _plant_runtime(root)
    return _entry(root, script)


def test_fuzz_gen_clean_green_and_planted_case_divergence_is_red_naming_the_case(tmp_path, record_property):
    gate_node()
    oracle = _oracle()
    env = {"PYTHS_ORACLE_PYTHON": " ".join(oracle)}
    entry = _harness_fixture(tmp_path / "clean", FUZZ, planted=False)
    rc, out = _run(["node", entry], tmp_path / "clean", env)
    _record(record_property, "grammar-differential-fuzz-gen", "clean", "clean", "GREEN", _verdict(rc), rc, out)
    assert rc == 0 and f"[S2] fuzzer: {FUZZ_N} pass / {FUZZ_N} total" in out, out[-2000:]
    entry = _harness_fixture(tmp_path / "planted", FUZZ, planted=True)
    for k in (0, FUZZ_N - 1):
        rc, out = _run(["node", entry], tmp_path / "planted", {**env, "GTT4_PLANT": f"s2_seed{FUZZ_SEED}_case{k}.run.mjs"})
        named = re.findall(r"^  case index: (\d+)", out, re.M)
        ok = (rc == 1 and named == [str(k)] and f"[S2] fuzzer: {FUZZ_N - 1} pass / {FUZZ_N} total" in out
              and "GTT4_PLANTED" in out and not _no_crash(out))
        _record(record_property, "grammar-differential-fuzz-gen", f"plant:case{k}", "plant", "RED",
                _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
        assert ok, (k, named, out[-2000:])


def test_fuzz_gen_oracle_rejecting_every_candidate_is_case_count_red_and_required_oracle_is_red(tmp_path, record_property):
    gate_node()
    oracle = _oracle()
    root = tmp_path / "fx"
    entry = _harness_fixture(root, FUZZ, planted=False)
    # n=20 keeps the all-rejected walk (n * 20 draws) short; the count contract is relative to the requested n
    rc, out = _run(["node", entry, "--n", "20"], root, _planted_oracle(root, oracle, r"sys\.stdout\.write"))
    ok = rc == 1 and "CASE COUNT RED: compared 0 of the 20 requested programs" in out
    _record(record_property, "grammar-differential-fuzz-gen", "plant:oracle-rejects-all", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-2000:]
    rc, out = _run(["node", entry], root, {"PYTHS_ORACLE_PYTHON": NO_ORACLE, "PYTHS_ORACLE_REQUIRED": "1"})
    ok = rc == 1 and "refusing a vacuous pass" in out
    _record(record_property, "grammar-differential-fuzz-gen", "plant:oracle-absent-required", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-2000:]


IDENT_TEMPLATES = ("var_binding", "fn_param", "fn_name", "dict_key", "attr_name")


def test_identifier_clean_green_and_one_case_per_template_is_red_naming_it(tmp_path, record_property):
    gate_node()
    oracle = _oracle()
    env = {"PYTHS_ORACLE_PYTHON": " ".join(oracle)}
    entry = _harness_fixture(tmp_path / "clean", IDENT, planted=False)
    rc, out = _run(["node", entry], tmp_path / "clean", env)
    _record(record_property, "identifier-sanitization", "clean", "clean", "GREEN", _verdict(rc), rc, out)
    assert rc == 0 and "[S1] identifier suite: 179 pass / 179 total (1 excluded via skip-list)" in out, out[-2000:]
    entry = _harness_fixture(tmp_path / "planted", IDENT, planted=True)
    words = ("constructor", "__proto__", "toString", "let", "NaN")
    for word, tpl in zip(words, IDENT_TEMPLATES):
        cid = f"s1_{re.sub(r'[^a-zA-Z0-9_]', '_', word)}_{tpl}"
        rc, out = _run(["node", entry], tmp_path / "planted", {**env, "GTT4_PLANT": f"{cid}.run.mjs"})
        named = re.findall(r"^  - (s1_\w+) \(word=", out, re.M)
        ok = (rc == 1 and named == [cid] and "[S1] identifier suite: 178 pass / 179 total" in out
              and not _no_crash(out))
        _record(record_property, "identifier-sanitization", f"plant:{cid}", "plant", "RED",
                _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
        assert ok, (cid, named, out[-2000:])


def test_identifier_oracle_rejecting_one_legal_identifier_is_shape_red_and_required_oracle_is_red(tmp_path, record_property):
    gate_node()
    oracle = _oracle()
    root = tmp_path / "fx"
    entry = _harness_fixture(root, IDENT, planted=False)
    # the identifier filter spawns `compile("let = 1", ...)`: the planted oracle calls `let` a keyword
    rc, out = _run(["node", entry], root, _planted_oracle(root, oracle, r'^compile\("let = 1"'))
    ok = rc == 1 and "SHAPE RED: identifiers 35 (pinned 36), cases 174 (pinned 179)" in out
    _record(record_property, "identifier-sanitization", "plant:oracle-drops-let", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-2000:]
    rc, out = _run(["node", entry], root, {"PYTHS_ORACLE_PYTHON": NO_ORACLE, "PYTHS_ORACLE_REQUIRED": "1"})
    ok = rc == 1 and "refusing a vacuous pass" in out
    _record(record_property, "identifier-sanitization", "plant:oracle-absent-required", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-2000:]


# ------------------------------------------------------------------------------------------ pbt-cluster-a
PBT = "tests/differential/wasm_net/pbt_cluster_a.py"
DIRECT_LINE = "  process.stdout.write(JSON.stringify(results));"
# The planted raw-export fault: the FIRST `ok` outcome of the named function returns a wrong value.
DIRECT_PLANT = """
function __gtt4Wrong(v) {
  if (v === "True") return "False";
  if (v === "False") return "True";
  if (/^-?\\d+$/.test(v)) return (BigInt(v) + 1n).toString();
  if (/^[0-9a-f]{16}$/.test(v)) return v.slice(0, 15) + (v[15] === "0" ? "1" : "0");
  return v + "?";
}
function __gtt4Plant(results) {
  const fn = process.env.GTT4_PLANT_FN;
  const outs = fn && results ? results[fn] : null;
  const i = Array.isArray(outs) ? outs.findIndex((o) => o && o.kind === "ok") : -1;
  if (i >= 0) outs[i] = { ...outs[i], value: __gtt4Wrong(outs[i].value) };
  return results;
}
"""


def _pbt_fixture(root: Path, planted: bool) -> Path:
    _mirror(root, ["tests/differential/wasm_net", "tests/differential/oracle_python.py",
                   "verification/message-table.json"])
    if planted:
        p = root / "tests/differential/wasm_net/run_wasm_direct.mjs"
        text = p.read_text(encoding="utf-8")
        assert text.count(DIRECT_LINE) == 1, "run_wasm_direct.mjs no longer writes its results in one place"
        p.write_text(text.replace(DIRECT_LINE, "  process.stdout.write(JSON.stringify(__gtt4Plant(results)));")
                     + DIRECT_PLANT, encoding="utf-8", newline="\n")
    return _entry(root, PBT)


def _pbt_env(oracle: list[str], **kw: str) -> dict:
    return {"PYTHS_BIN": _pyths(), "PYTHS_ORACLE_PYTHON": " ".join(oracle), **kw}


def test_pbt_clean_green_and_a_wrong_raw_export_value_is_red_naming_the_function(tmp_path, record_property):
    gate_node()
    oracle = _oracle()
    try:
        import hypothesis  # noqa: F401
    except ImportError:
        gate(False, "hypothesis is a [test] dependency")
    entry = _pbt_fixture(tmp_path / "clean", planted=False)
    rc, out = _run([*oracle, entry], tmp_path / "clean", _pbt_env(oracle), drop=("HYPOTHESIS_MAX",))
    _record(record_property, "pbt-cluster-a", "clean", "clean", "GREEN", _verdict(rc), rc, out)
    assert rc == 0 and "fixed shapes: 40 batches" in out and "(40 examples," in out, out[-2000:]
    entry = _pbt_fixture(tmp_path / "planted", planted=True)
    for fn in ("val_or", "chain3", "val_or_f"):
        rc, out = _run([*oracle, entry], tmp_path / "planted", _pbt_env(oracle, GTT4_PLANT_FN=fn), drop=("HYPOTHESIS_MAX",))
        ok = rc == 1 and re.search(rf"AssertionError: {fn}\[.*\]: CPython .* vs WASM-direct", out) is not None
        _record(record_property, "pbt-cluster-a", f"plant:{fn}", "plant", "RED",
                _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
        assert ok, (fn, out[-2500:])


@pytest.mark.parametrize("budget", ["0", "-1", "forty"])
def test_pbt_example_budget_cannot_reach_zero(tmp_path, record_property, budget):
    oracle = _oracle()
    entry = _pbt_fixture(tmp_path / "fx", planted=False)
    rc, out = _run([*oracle, entry], tmp_path / "fx", _pbt_env(oracle, HYPOTHESIS_MAX=budget))
    ok = rc == 1 and "EXAMPLE BUDGET RED" in out and "Traceback" not in out
    _record(record_property, "pbt-cluster-a", f"plant:HYPOTHESIS_MAX={budget}", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-2000:]


# ------------------------------------------------------------------------------------------ test-packaging
PACKAGING = "scripts/test-packaging.mjs"
SCAFFOLD = "packages/create-pyths-app/index.js"
SCAFFOLD_FILES = {"package.json": 'join(projectDir, "package.json")', "next.config.mjs": 'join(projectDir, "next.config.mjs")',
                  "app/layout.ps": 'join(projectDir, "app", "layout.ps")', "app/page.ps": 'join(projectDir, "app", "page.ps")',
                  "components/header.ps": 'join(projectDir, "components", "header.ps")'}


def _packaging_fixture(root: Path) -> Path:
    _mirror(root, [PACKAGING, "runtime", "packages/vite-plugin-pyths", "packages/next-plugin-pyths",
                   "packages/create-pyths-app", "SKILL.md", "SKILL.psc.md"])
    return _entry(root, PACKAGING)


def _edit(p: Path, old: str, new: str) -> None:
    text = p.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{p.name}: the plant site {old!r} is not unique (re-aim the control)"
    p.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


def _plant_runtime_no_sources(root: Path) -> None:
    p = root / "runtime" / "package.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["files"] = [f for f in d["files"] if not f.startswith("src/")]
    p.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8", newline="\n")


def _plant_scaffold_template(root: Path) -> None:
    p = root / SCAFFOLD
    text = p.read_text(encoding="utf-8")
    at = text.index(SCAFFOLD_FILES["app/page.ps"])
    head, tail = text[:at], text[at:]
    assert "\ndef Home():" in tail
    p.write_text(head + tail.replace("\ndef Home():", "\ndef Home(:", 1), encoding="utf-8", newline="\n")


PACKAGING_PLANTS = {
    "runtime-tarball-without-sources": (_plant_runtime_no_sources, "FAIL vite build"),
    "vite-plugin-stops-compiling-ps": (lambda r: _edit(r / "packages/vite-plugin-pyths/index.js",
                                                       'if (!id.endsWith(".ps") && !id.endsWith(".psc")) return null;',
                                                       "return null;"), "FAIL vite build"),
    "scaffold-template-does-not-compile": (_plant_scaffold_template, "FAIL pyths compile app/page.ps"),
    **{f"scaffold-drops-{f}": ((lambda site: lambda r: _edit(r / SCAFFOLD, site, site[:-1] + ' + ".gtt4-dropped")'))(site),
                               f"FAIL generated file missing: {f}") for f, site in SCAFFOLD_FILES.items()},
}


def test_packaging_clean_green_and_each_planted_broken_package_is_red(tmp_path, record_property):
    gate_node()
    gate(shutil.which("npm") is not None or shutil.which("npm.cmd") is not None, "npm is required (npm pack / install)")
    env = {"PYTHS_BIN": _pyths()}
    entry = _packaging_fixture(tmp_path / "clean")
    rc, out = _run(["node", entry], tmp_path / "clean", env)
    _record(record_property, "test-packaging", "clean", "clean", "GREEN", _verdict(rc), rc, out)
    assert rc == 0 and "S6 packaging suite: GREEN" in out and "FAIL" not in out, out[-2500:]
    for name, (plant, reason) in PACKAGING_PLANTS.items():
        root = tmp_path / name.replace("/", "_")
        entry = _packaging_fixture(root)
        plant(root)
        rc, out = _run(["node", entry], root, env)
        ok = rc == 1 and "S6 packaging suite: FAILED" in out and reason in out
        _record(record_property, "test-packaging", f"plant:{name}", "plant", "RED",
                _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
        assert ok, (name, out[-2500:])


def test_packaging_broken_next_plugin_is_the_measured_boundary(tmp_path, record_property):
    gate_node()
    root = tmp_path / "fx"
    entry = _packaging_fixture(root)
    (root / "packages/next-plugin-pyths/index.js").write_text("this is not javascript (\n", encoding="utf-8")
    rc, out = _run(["node", entry], root, {"PYTHS_BIN": _pyths()})
    _record(record_property, "test-packaging", "boundary:next-plugin-broken", "boundary", "GREEN", _verdict(rc), rc, out)
    assert rc == 0 and "npm pack next-plugin-pyths" in out, out[-2500:]


# ------------------------------------------------------------------------------------------ grammar-fuzz
GFUZZ = "scripts/grammar-fuzz.py"
GFUZZ_ARGV = ["--generate", "2000", "--fail-on-new"]     # ci.yml's exact argv
# The pre-sweep18 grammar's stale `await` rule (await at unary level, wrapping any factor): planted back, it is a
# false accept (`await -x`, `await await x`) the authoritative parser rejects.
AWAIT_PRIMARY = '?await_primary: "await" atom_expr -> await_expr | atom_expr'
STALE_AWAIT = '?factor: _unary_op factor | "await" factor -> await_expr | power'


def _git_env(tmp: Path) -> dict:
    (tmp / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n[commit]\n\tgpgSign = false\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="gtt4", GIT_AUTHOR_EMAIL="gtt4@example.invalid", GIT_COMMITTER_NAME="gtt4",
               GIT_COMMITTER_EMAIL="gtt4@example.invalid", GIT_CONFIG_GLOBAL=str(tmp / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
    return env


def _clean_grammar() -> str:
    """The real grammar, unmodified (it is GREEN on the real tree since sweep18)."""
    text = (REPO / "grammar" / "pyths.lark").read_text(encoding="utf-8")
    assert text.count("?factor: _unary_op factor | power") == 1 and text.count(AWAIT_PRIMARY) == 1, \
        "the factor / await_primary rules moved: re-derive the planted stale-await fixture"
    return text


def _gfuzz_fixture(root: Path, grammar: str, corpus: bool = True) -> Path:
    _mirror(root, [GFUZZ])
    (root / "grammar").mkdir(parents=True)
    (root / "grammar" / "pyths.lark").write_text(grammar, encoding="utf-8", newline="\n")
    if corpus:
        _mirror(root, [f"tests/differential/livermore/{k}.ps" for k in _kernels()])
    env = _git_env(root.parent)
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "fixture"]):
        assert subprocess.run(["git", *args], cwd=str(root), env=env, capture_output=True).returncode == 0, args
    return _entry(root, GFUZZ)


def _gfuzz(entry: Path, root: Path, argv: list | None = None) -> tuple[int, str]:
    try:
        import lark  # noqa: F401
    except ImportError:
        gate(False, "lark is a [test] dependency (grammar-fuzz parses with it)")
    return _run([sys.executable, entry, *(GFUZZ_ARGV if argv is None else argv)], root, {"PYTHS_BIN": _pyths()})


def _compound_used_by_corpus() -> list[str]:
    src = "".join((DIFF / "livermore" / f"{k}.ps").read_text(encoding="utf-8") for k in _kernels())
    return [s for s, kw in (("if_stmt", "if"), ("while_stmt", "while"), ("for_stmt", "for"))
            if re.search(rf"^\s*{kw}\b", src, re.M)]


def test_grammar_fuzz_clean_fixture_is_green(tmp_path, record_property):
    entry = _gfuzz_fixture(tmp_path / "clean", _clean_grammar())
    rc, out = _gfuzz(entry, tmp_path / "clean")
    _record(record_property, "grammar-fuzz", "clean", "clean", "GREEN", _verdict(rc), rc, out)
    assert rc == 0 and "OK — no untriaged divergence" in out and "generated (grammar-valid) : 2000" in out, out[-3000:]


def test_grammar_fuzz_planted_false_accepts_are_red(tmp_path, record_property):
    clean = _clean_grammar()
    for rule, kw in (("if_stmt", "if"), ("while_stmt", "while"), ("for_stmt", "for")):
        m = re.search(rf'^{rule}: "{kw}" (.*?) ":" suite', clean, re.M)
        assert m, rule
        grammar = clean[:m.start()] + m.group(0).replace('":" suite', '[":"] suite', 1) + clean[m.end():]
        root = tmp_path / rule
        rc, out = _gfuzz(_gfuzz_fixture(root, grammar), root)
        ok = rc == 1 and re.search(r"untriaged false-accept signature 'Expected ':'", out) is not None and not _no_crash(out)
        _record(record_property, "grammar-fuzz", f"plant:false-accept:{rule}-colon-optional", "plant", "RED",
                _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
        assert ok, (rule, out[-3000:])
    # the stale `await` rule (await over any factor) planted back: `await -x` / `await await x` are false accepts
    grammar = clean.replace("?factor: _unary_op factor | power", STALE_AWAIT, 1).replace(AWAIT_PRIMARY, "?await_primary: atom_expr", 1)
    root = tmp_path / "stale-await"
    rc, out = _gfuzz(_gfuzz_fixture(root, grammar), root)
    ok = rc == 1 and re.search(r"untriaged false-accept signature 'Unexpected token: (await|~|\+|-)'", out) is not None \
        and not _no_crash(out)
    _record(record_property, "grammar-fuzz", "plant:false-accept:stale-await-over-factor", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-3000:]


def test_grammar_fuzz_planted_false_rejects_are_red(tmp_path, record_property):
    clean = _clean_grammar()
    head = re.search(r"^\?compound_stmt: (.*)$", clean, re.M)
    assert head
    used = _compound_used_by_corpus()
    assert len(used) >= 2, used
    for rule in used:
        alts = [a.strip() for a in head.group(1).split("|")]
        assert rule in alts, (rule, alts)
        line = "?compound_stmt: " + " | ".join(a for a in alts if a != rule)
        grammar = clean[:head.start()] + line + clean[head.end():]
        root = tmp_path / rule
        rc, out = _gfuzz(_gfuzz_fixture(root, grammar), root)
        ok = rc == 1 and re.search(r"\d+ false reject\(s\) — the grammar must accept", out) is not None and not _no_crash(out)
        _record(record_property, "grammar-fuzz", f"plant:false-reject:{rule}-dropped", "plant", "RED",
                _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
        assert ok, (rule, out[-3000:])


def test_grammar_fuzz_shape_checks_are_red(tmp_path, record_property):
    root = tmp_path / "no-corpus"
    rc, out = _gfuzz(_gfuzz_fixture(root, _clean_grammar(), corpus=False), root)
    ok = rc == 1 and "SHAPE: false-reject population 0" in out
    _record(record_property, "grammar-fuzz", "plant:false-reject-population-empty", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-3000:]
    clean = _clean_grammar()
    m = re.search(r"^file_input: .*$", clean, re.M)
    assert m
    tiny = clean[:m.start()] + 'file_input: "pass" _NEWLINE' + clean[m.end():]
    root = tmp_path / "tiny-language"
    rc, out = _gfuzz(_gfuzz_fixture(root, tiny), root)
    ok = rc == 1 and re.search(r"SHAPE: \d+ grammar-valid derivations judged, 2000 requested", out) is not None
    _record(record_property, "grammar-fuzz", "plant:derivations-short-of-requested", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-3000:]
    # a verdict over a skipped side (or zero derivations) judged nothing: --fail-on-new fails closed, and an
    # abbreviated flag is an argument error, never a silently matched registered flag
    entry = _gfuzz_fixture(tmp_path / "skips", clean)
    for name, argv, want in (
            ("both-sides-skipped", ["--skip-false-accept", "--skip-false-reject", "--fail-on-new"],
             r"SKIPPED: the false-accept side did not run.*\n.*SKIPPED: the false-reject side did not run"),
            ("false-accept-skipped", ["--generate", "2000", "--skip-false-accept", "--fail-on-new"],
             r"SKIPPED: the false-accept side did not run"),
            ("false-reject-skipped", ["--generate", "2000", "--skip-false-reject", "--fail-on-new"],
             r"SKIPPED: the false-reject side did not run"),
            ("zero-derivations", ["--generate", "0", "--fail-on-new"], r"SHAPE: --generate 0 requests no derivation"),
            ("abbreviated-flag", ["--generate", "2000", "--fail"], r"unrecognized arguments: --fail")):
        rc, out = _gfuzz(entry, tmp_path / "skips", argv)
        ok = rc != 0 and re.search(want, out) is not None and "OK — no untriaged divergence" not in out
        _record(record_property, "grammar-fuzz", f"plant:{name}", "plant", "RED",
                _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
        assert ok, (name, out[-3000:])


# ------------------------------------------------------------------------------------------ wasm-net
WASM_NET = "tests/differential/wasm_net/wasm_net.py"
WASM_NET_FAULT = "floordiv_naive"


def _wasm_net_fixture(root: Path) -> Path:
    """The net's mirror: its directory, the oracle module, a runtime copy, and the pip arm's package (a directory
    link: the arm imports `pythscribe` from the tree root). The committed baseline is replaced in the setup step."""
    _mirror(root, ["tests/differential/wasm_net", "tests/differential/oracle_python.py", "runtime",
                   "verification/message-table.json"])  # (the runners read the error-code table)
    _dir_link(root / "pythscribe", REPO / "pythscribe")
    return _entry(root, WASM_NET)


def _wasm_net(entry: Path, root: Path, tag: str, extra: dict, *args: str) -> tuple[int, str]:
    return _run([sys.executable, entry, *args], root, {"WASM_NET_SCRATCH": str(root.parent / f"{tag}_scratch"), **extra},
                drop=("WASM_NET_TEST_FAULT", "WASM_NET_MUTANT", "WASM_NET_DROP_ROW", "WASM_NET_LEGACY_NORM"), timeout=5400)


# sweep18: the parser's own plants. A gate line runs the whole-corpus verdict; a narrowing / re-pin / dump-only
# mode, or an abbreviation of one, must never be a GREEN exit there. Each is refused at parse time (rc 2, before
# any compile), and each is admitted only with the explicit WASM_NET_NO_VERDICT=1 acknowledgement.
WASM_NET_PARSER_PLANTS = {
    "abbreviated update": ["--upd"],
    "abbreviated narrowing": ["--on", "stmts"],
    "narrowing": ["--only", "stmts"],
    "re-pin": ["--update-baseline"],
    "dump-only": ["--dump-corpus", "DUMP"],
    "severity-only": ["--severity-from-report", "REPORT"],
}


def test_wasm_net_parser_refuses_non_verdict_modes_in_a_gate_run(tmp_path):
    red = {}
    for name, argv in WASM_NET_PARSER_PLANTS.items():
        argv = [str(tmp_path / "x") if a in ("DUMP", "REPORT") else a for a in argv]
        r = subprocess.run([sys.executable, str(REPO / WASM_NET), *argv], cwd=str(REPO), capture_output=True,
                           text=True, timeout=120, env={k: v for k, v in os.environ.items() if k != "WASM_NET_NO_VERDICT"})
        red[name] = r.returncode == 2 and ("REFUSED" in r.stderr or "unrecognized arguments" in r.stderr)
    assert all(red.values()), red
    # the acknowledgement admits the dump-only mode (the dev path still works)
    r = subprocess.run([sys.executable, str(REPO / WASM_NET), "--dump-corpus", str(tmp_path / "dump")], cwd=str(REPO),
                       capture_output=True, text=True, timeout=300, env=os.environ | {"WASM_NET_NO_VERDICT": "1"})
    assert r.returncode == 0 and "corpus dumped" in r.stdout, r.stdout + r.stderr


def test_wasm_net_live_planted_miscompile_is_red_and_the_same_compiler_unfaulted_is_green(tmp_path, record_property):
    gate_node()
    oracle = _oracle()
    env = {"PYTHS_BIN": _tf_pyths(), "PYTHS_ORACLE_PYTHON": " ".join(oracle)}
    root = tmp_path / "net"
    entry = _wasm_net_fixture(root)
    # SETUP (not a gate verdict): the mirror's two-sided baseline is pinned from this very compiler with no fault, so
    # the clean run below compares like with like on any platform (the committed baseline is the repository's own pin)
    rc, out = _wasm_net(entry, root, "pin", {**env, "WASM_NET_NO_VERDICT": "1"}, "--update-baseline")
    assert rc == 0, f"pinning the fixture baseline failed:\n{out[-3000:]}"
    rc, out = _wasm_net(entry, root, "clean", env)
    _record(record_property, "wasm-net", "clean:test-faults-compiler-no-fault", "clean", "GREEN", _verdict(rc), rc, out)
    assert rc == 0 and "ratchet OK" in out, out[-3000:]
    rc, out = _wasm_net(entry, root, "fault", {**env, "WASM_NET_TEST_FAULT": WASM_NET_FAULT})
    regress = next((ln for ln in out.splitlines() if "FAIL: REGRESSION" in ln), "")
    ok = rc != 0 and "_floordiv" in regress and not _no_crash(out)
    _record(record_property, "wasm-net", f"plant:codegen-fault:{WASM_NET_FAULT}", "plant", "RED",
            _verdict(rc) if ok or rc == 0 else "RED-wrong-reason", rc, out)
    assert ok, out[-3000:]
