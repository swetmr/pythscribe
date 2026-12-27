"""The CPython differential in parallel slices (tests/differential/shards.mjs, run.mjs --leg / --slice / --verdict).

The claim: the legs of the CI matrix followed by the verdict say what the serial `run.mjs` says -- the same report, the
same exit code -- and the verdict is RED whenever a row of the corpus was not run in exactly one slice of this commit.

Every run below drives a scratch git tree: the shipped *.mjs, a small corpus with every row kind (pass, mismatch, oracle
failure, held xfail, XPASS, valid skip, runnable skip), a stub of the decimal gate and a fake compiler (the technique of
test_differential_timeout_613.py), so the parts under test are the shipped split, records and verdict.

Paired controls: FAULTS plants one fault in the records (or in the tree or the legs' results) and names the line it must
cause; MUTANTS removes one check of the verdict and shows that the verdict then ACCEPTS a fault: it runs to its end,
counts what the clean records count, and exits 0. So every check there has a fault that nothing else catches.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node, js_module_closure

DIFF = REPO / "tests" / "differential"
CI = REPO / ".github" / "workflows" / "ci.yml"
sys.path.insert(0, str(REPO / "tests" / "conformance"))
sys.path.insert(0, str(REPO / "scripts"))
import require_ci_success as rcs  # noqa: E402
import spawn  # noqa: E402  (THE oracle-command splitter)

ROWS_JOB, VERDICT_JOB = "differential-rows", "differential-verdict"

# `<python> compile <x.ps>`: a "compiler" that emits the CPython repr; an expression naming WRONG emits another value,
# one naming NEAR the next double
FAKE_COMPILER = r'''
import math, sys
ps = sys.argv[1]
last = open(ps, encoding="utf-8").read().strip().splitlines()[-1]          # print(repr(<expr>))
expr = last[len("print(repr("):-2]
out = "'WRONG'" if "WRONG" in expr else repr(math.nextafter(eval(expr), 9)) if "NEAR" in expr else repr(eval(expr))
with open(ps[:-3] + ".js", "w", encoding="utf-8") as f:
    f.write("console.log(" + repr(out) + ");\n")
'''
# every call leaves a line in calls.log beside the stub, also one whose result is thrown away
STUB_DECIMAL = ('import { appendFileSync } from "node:fs";\n'
                'export async function runDecimalGate() { appendFileSync(new URL("./calls.log", import.meta.url), "call\\n");\n'
                '    return { ok: %s, lines: ["[decimal] stub: one run"] }; }\n')


def _count(name: str) -> int:
    m = re.search(rf"^export const {name} = (\d+);", (DIFF / "shards.mjs").read_text(encoding="utf-8"), re.M)
    assert m, f"shards.mjs declares no literal {name}"
    return int(m.group(1))


LEGS, LANES = _count("LEGS"), _count("LANES")
SLICES = LEGS * LANES


def _node(run_mjs: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    full = {k: v for k, v in os.environ.items() if k not in ("PYTHS_ORACLE_REQUIRED", "GITHUB_OUTPUT")}
    full.update(PYTHS_BIN=sys.executable, **env)
    return subprocess.run([gate_node(), str(run_mjs), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=full, cwd=str(run_mjs.parents[2]))


def _out(r: subprocess.CompletedProcess) -> str:
    return r.stdout + r.stderr


def _need_oracle() -> None:
    try:
        ok = subprocess.run([*spawn.oracle_argv(), "-c", "print(1)"], capture_output=True).returncode == 0
    except OSError:
        ok = False
    gate(ok, f"the CPython oracle ({' '.join(spawn.oracle_argv())}) is not runnable")


def _corpora(red: bool) -> tuple[list[dict], list[dict]]:
    main = [{"id": f"m{i}", "expr": f"{i} + 1"} for i in range(SLICES + 3)]
    arm = [{"id": "x_held", "expr": "'WRONG'.lower()", "_xfail": "pinned"},
           {"id": "s_valid", "expr": "1 // 0", "_skip": "CPython raises"},
           {"id": "h_near", "expr": "len('NEAR') / 5"},
           {"id": "a_ok", "expr": "'caf\u00e9'", "_setup": "k = 1"}]
    if red:
        arm += [{"id": "r_differs", "expr": "'WRONG' * 2"}, {"id": "r_near", "expr": "len('NEAR') / 5"},
                {"id": "r_oracle", "expr": "1 // 0"},
                {"id": "x_pass", "expr": "1 + 1", "_xfail": "pinned"},
                {"id": "x_oracle", "expr": "1 // 0", "_xfail": "pinned"},
                {"id": "s_runnable", "expr": "2 + 2", "_skip": "claimed"}]
    return main, arm


def _write_corpora(root: Path, main: list[dict], arm: list[dict]) -> None:
    d = root / "tests" / "differential"
    pin = lambda rows: {"rows": len(rows), "skips": [r["id"] for r in rows if "_skip" in r],  # noqa: E731
                        "xfails": [r["id"] for r in rows if "_xfail" in r]}
    (d / "host_libm.json").write_text(json.dumps(
        {"libraries": ["one", "another"], "rows": {"h_near": {"0": ["0.8", "0.8000000000000002"]}}}), encoding="utf-8")
    (d / "corpus.d").mkdir(exist_ok=True)
    (d / "cpython_corpus.json").write_text(json.dumps(main), encoding="utf-8")
    (d / "corpus.d" / "arm.json").write_text(json.dumps(arm), encoding="utf-8")
    (d / "corpus.d" / "MANIFEST.json").write_text(
        json.dumps({"main": pin(main), "corpora": {"arm.json": pin(arm)}}), encoding="utf-8")


def _git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                        "-c", "core.autocrlf=false", *args], cwd=root, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _commit(root: Path) -> None:
    _git(root, "add", "-A", "-f", "tests")
    _git(root, "commit", "-q", "--no-verify", "--allow-empty", "-m", "tree")


def _tree(root: Path, *, red: bool = False, decimal_ok: bool = True) -> Path:
    d = root / "tests" / "differential"
    d.mkdir(parents=True)
    for p in DIFF.glob("*.mjs"):
        shutil.copy2(p, d / p.name)
    (d / "decimal").mkdir()
    (d / "decimal" / "gate.mjs").write_text(STUB_DECIMAL % ("true" if decimal_ok else "false"), encoding="utf-8")
    for rel in ("runtime/asyncio.js", "runtime/src/index.js"):     # the fake JS imports nothing
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("", encoding="utf-8")
    (root / "compile").write_text(FAKE_COMPILER, encoding="utf-8")
    _write_corpora(root, *_corpora(red))
    _git(root, "init", "-q")
    _commit(root)
    return d / "run.mjs"


def _legs(run_mjs: Path, records: Path, only=range(LEGS)) -> tuple[list[subprocess.CompletedProcess], dict]:
    """Every leg, and what the workflow's `needs` object says of them afterwards (the outputs come from GITHUB_OUTPUT)."""
    records.mkdir(parents=True, exist_ok=True)
    out = records.parent / f"{records.name}.outputs"
    runs = [_node(run_mjs, "--leg", f"{k}/{LEGS}", "--records", str(records), GITHUB_OUTPUT=str(out)) for k in only]
    outputs = dict(ln.split("=", 1) for ln in out.read_text(encoding="utf-8").splitlines())
    return runs, {"result": "success" if all(r.returncode == 0 for r in runs) else "failure", "outputs": outputs}


def _verdict(tree: Path, records: Path, legs: dict, **env: str) -> subprocess.CompletedProcess:
    return _node(tree / "tests" / "differential" / "run.mjs", "--verdict", str(records), "--legs", json.dumps(legs), **env)


def _decimal_calls(run_mjs: Path) -> int:
    """How often the decimal gate was called since the last time this was asked."""
    log = run_mjs.parent / "decimal" / "calls.log"
    n = len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0
    log.unlink(missing_ok=True)
    return n


def _report(stdout: str) -> list[str]:
    """The run's report without the lines only the verdict prints (coverage and the time of each leg)."""
    return [ln for ln in stdout.splitlines() if not ln.startswith(("[diff] verdict:", "[diff]   leg "))]


# ------------------------------------------------------------------------------------------ the split says what serial says
@pytest.mark.parametrize("red", [False, True], ids=["green-corpus", "red-corpus"])
def test_legs_then_verdict_report_what_the_serial_run_reports(tmp_path, red):
    _need_oracle()
    run_mjs = _tree(tmp_path / "t", red=red)
    serial = _node(run_mjs)
    assert serial.returncode == (1 if red else 0), _out(serial)
    assert _decimal_calls(run_mjs) == 1
    records = tmp_path / "records"
    legs, state = _legs(run_mjs, records)
    assert _decimal_calls(run_mjs) == 0     # its cases are not corpus rows: once in the serial run, once in the verdict, in no slice
    # a slice, and so its leg, is red exactly when one of its own rows is
    bad = {_slice_of(i, red) for i in ("r_differs", "r_near", "r_oracle", "x_pass", "x_oracle", "s_runnable")} if red else set()
    assert not red or 0 < len({s // LANES for s in bad}) < LEGS, "the red corpus must leave a leg green"
    assert [r.returncode for r in legs] == [int(any(s // LANES == k for s in bad)) for k in range(LEGS)], "\n".join(map(_out, legs))
    exits = dict(re.findall(rf"---- slice (\d+)/{SLICES}: exit (\d+) ----", "".join(r.stdout for r in legs)))
    assert exits == {str(s): str(int(s in bad)) for s in range(SLICES)}
    assert "HARNESS INTEGRITY" not in "".join(map(_out, legs))
    verdict = _verdict(run_mjs.parents[2], records, state)
    assert verdict.returncode == serial.returncode, _out(verdict)
    assert _decimal_calls(run_mjs) == 1
    assert _report(verdict.stdout) == _report(serial.stdout)
    n = sum(map(len, _corpora(red)))
    assert f"[diff] verdict: {n} rows, each in exactly one of {SLICES} slices" in verdict.stdout
    if red:
        # the failed leg made that verdict red by itself: the rows must do it too, told that every leg ended well
        alone = _verdict(run_mjs.parents[2], records, {**state, "result": "success"})
        assert (alone.returncode, alone.stderr, _report(alone.stdout)) == (1, "", _report(serial.stdout)), _out(alone)
        # r_near differs by one double too, and no library's record lists it
        assert "[diff] host libm: 1 row(s)" in verdict.stdout and "[diff]   host libm: h_near: " in verdict.stdout
        for line in ("  - r_differs: ", "  - r_near: ", "  - r_oracle: python: ", "  - x_pass: XPASS", "  - x_oracle: xfail row: python: ",
                     "  - s_runnable: SKIP-RUNNABLE"):
            assert line in verdict.stdout, verdict.stdout


def test_the_verdict_is_red_when_the_decimal_gate_is(tmp_path):
    _need_oracle()
    run_mjs = _tree(tmp_path / "t", decimal_ok=False)
    legs, state = _legs(run_mjs, tmp_path / "records")
    assert {r.returncode for r in legs} == {0}, "\n".join(map(_out, legs))
    verdict = _verdict(run_mjs.parents[2], tmp_path / "records", state)
    assert (verdict.returncode, verdict.stderr) == (1, ""), _out(verdict)
    _mutate(run_mjs.parents[2], "run.mjs", " && decimalGate.ok", "")
    verdict = _verdict(run_mjs.parents[2], tmp_path / "records", state)
    assert (verdict.returncode, verdict.stderr) == (0, ""), _out(verdict)


def test_a_call_of_the_decimal_gate_whose_result_is_thrown_away_is_counted(tmp_path):
    """The control of the counts above: the reports are the same, only the calls tell."""
    _need_oracle()
    run_mjs = _tree(tmp_path / "t")
    args = ("--slice", f"0/{SLICES}", "--record", str(tmp_path / "r.json"))
    for form, calls in ((), 1), (args, 0):
        clean = _node(run_mjs, *form)
        assert (clean.returncode, _decimal_calls(run_mjs)) == (0, calls), _out(clean)
    _mutate(run_mjs.parents[2], "run.mjs", "const decimalGate = slice === null",
            "await runDecimalGate({ execOracle, scratch: SCRATCH });\nconst decimalGate = slice === null")
    for form, calls in ((), 2), (args, 1):
        r = _node(run_mjs, *form)
        assert (r.returncode, r.stdout.count("[decimal] stub"), _decimal_calls(run_mjs)) == (0, 1 - len(form[:1]), calls), _out(r)


def test_the_serial_run_without_an_oracle_says_what_it_always_said(tmp_path):
    """Other gates read these lines; the parallel parts share the code and must not change them."""
    run_mjs = _tree(tmp_path / "t")
    n = sum(map(len, _corpora(False)))
    missing = "oracle CPython (no-such-python-here) not runnable"
    ratchet = f"[diff] corpus.d ratchet validated ({n} rows across 2 corpora)\n"
    r = _node(run_mjs, PYTHS_ORACLE_PYTHON="no-such-python-here")
    assert (r.returncode, r.stdout, r.stderr) == (0, f"{ratchet}[diff] {missing} \u2014 skipping differential EXECUTION\n", "")
    r = _node(run_mjs, PYTHS_ORACLE_PYTHON="no-such-python-here", PYTHS_ORACLE_REQUIRED="1")
    assert (r.returncode, r.stdout, r.stderr) == (1, ratchet, f"[diff] {missing} and PYTHS_ORACLE_REQUIRED=1 \u2014 the "
                                                  "differential did NOT run; refusing a vacuous pass\n")


def test_the_run_without_arguments_ends_without_waiting_for_its_reader(tmp_path):
    """The parallel parts wait until stdout has taken their report; the run without arguments exits at once, as it always did.
    A stdout that never says it took the last write tells the two apart: Node then ends a waiting module with exit code 13."""
    _need_oracle()
    run_mjs = _tree(tmp_path / "t")
    slow = tmp_path / "slow.mjs"
    slow.write_text("const write = process.stdout.write.bind(process.stdout);\n"
                    'process.stdout.write = (d, ...rest) => (d === "" ? false : write(d, ...rest));\n', encoding="utf-8")
    env = {"NODE_OPTIONS": f"--import={slow.as_uri()}"}
    assert _node(run_mjs, **env).returncode == 0
    assert _node(run_mjs, "--slice", f"0/{SLICES}", "--record", str(tmp_path / "r.json"), **env).returncode == 13
    _mutate(run_mjs.parents[2], "run.mjs", "if (slice !== null || recorded !== null) await", "await")
    assert _node(run_mjs, **env).returncode == 13


def test_every_row_of_the_real_corpus_is_in_exactly_one_slice(tmp_path):
    """The shipped selection over the shipped corpus, through the runner's own ratcheted loader."""
    listed = tmp_path / "rows.json"
    r = _node(DIFF / "run.mjs", "--list-rows", str(listed))
    assert r.returncode == 0, _out(r)
    script = ("import { readFileSync } from 'node:fs';"
              f"const {{ SLICES, inSlice }} = await import({json.dumps((DIFF / 'shards.mjs').as_uri())});"
              "const n = JSON.parse(readFileSync(process.argv[1], 'utf8')).rows.length;"
              "const parts = Array.from({ length: SLICES }, (_, s) => Array.from({ length: n }, (_, i) => i).filter((i) => inSlice(i, s)));"
              "console.log(JSON.stringify({ n, sizes: parts.map((p) => p.length), union: new Set(parts.flat()).size }));")
    p = subprocess.run([gate_node(), "--input-type=module", "-e", script, str(listed)], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    man = json.loads((DIFF / "corpus.d" / "MANIFEST.json").read_text(encoding="utf-8"))
    pinned = man["main"]["rows"] + sum(c["rows"] for c in man["corpora"].values())
    assert got["n"] == got["union"] == sum(got["sizes"]) == pinned
    assert len(got["sizes"]) == SLICES and max(got["sizes"]) - min(got["sizes"]) <= 1


# ------------------------------------------------------------------------------------------ paired controls: planted faults
@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> tuple[Path, Path, dict]:
    """One green tree, the records of its legs and the legs' results; every fault works on copies."""
    _need_oracle()
    base = tmp_path_factory.mktemp("shards")
    run_mjs = _tree(base / "t")
    legs, state = _legs(run_mjs, base / "records")
    assert {r.returncode for r in legs} == {0}, "\n".join(map(_out, legs))
    assert sorted(p.name for p in (base / "records").iterdir()) == sorted(f"slice-{s}.json" for s in range(SLICES))
    assert sorted(state["outputs"]) == [f"leg{k}" for k in range(LEGS)] and len(set(state["outputs"].values())) == LEGS
    return base / "t", base / "records", state


def _edit(records: Path, s: int, change) -> None:
    p = records / f"slice-{s}.json"
    rec = json.loads(p.read_text(encoding="utf-8"))
    change(rec)
    p.write_text(json.dumps(rec), encoding="utf-8")


def _row(rec: dict, rid: str) -> dict:
    return next(r for r in rec["rows"] if r["id"] == rid)


def _slice_of(rid: str, red: bool = False) -> int:
    return [r["id"] for rows in _corpora(red) for r in rows].index(rid) % SLICES


def _without(d: dict, *keys: str) -> None:
    for k in keys:
        del d[k]


def _drop_row(records: Path, rid: str) -> None:
    _edit(records, _slice_of(rid), lambda rec: rec["rows"].remove(_row(rec, rid)))


def _add_row(records: Path, s: int, rid: str) -> None:
    _edit(records, s, lambda rec: rec["rows"].append({"id": rid, "py": {"value": "3"}, "ps": {"value": "3"}}))


def _observe(records: Path, rid: str, change) -> None:
    _edit(records, _slice_of(rid), lambda rec: change(_row(rec, rid)))


def _new_row(tree: Path) -> None:
    main, arm = _corpora(False)
    _write_corpora(tree, main, [*arm, {"id": "added_later", "expr": "7"}])
    _commit(tree)


def _edited_row(tree: Path) -> None:
    main, arm = _corpora(False)
    _write_corpora(tree, [{**main[0], "expr": "40 + 2"}, *main[1:]], arm)


def _another_count(tree: Path) -> None:
    p = tree / "tests" / "differential" / "shards.mjs"
    p.write_text(p.read_text(encoding="utf-8").replace(f"export const LEGS = {LEGS};", f"export const LEGS = {LEGS + 1};"),
                 encoding="utf-8")


def _extra(records: Path, s: int) -> None:
    """One more record of slice `s`, true in every field and without rows: only its presence is wrong."""
    rec = json.loads((records / "slice-1.json").read_text(encoding="utf-8"))
    rec.update(slice=s, rows=[])
    (records / "again").mkdir()
    (records / "again" / f"slice-{s}.json").write_text(json.dumps(rec), encoding="utf-8")


# name -> (plant(tree, records, the legs' results), the line the verdict must print)
FAULTS = {
    "leg-failed-older-records": (lambda t, r, legs: legs.update(result="failure"), r'the legs ended as "failure", not "success"'),
    "leg-cancelled": (lambda t, r, legs: legs.update(result="cancelled"), r'the legs ended as "cancelled", not "success"'),
    "record-of-another-run": (lambda t, r, legs: _edit(r, 1, lambda rec: rec.update(writer="another-run")),
                              r"slice-1\.json: written by another-run, the leg's latest attempt is [0-9a-f-]{36}"),
    "record-of-an-earlier-attempt": (lambda t, r, legs: legs["outputs"].update(leg0="the-latest-attempt"),
                                     r"slice-0\.json: written by [0-9a-f-]{36}, the leg's latest attempt is the-latest-attempt"),
    "leg-that-handed-over-no-id": (lambda t, r, legs: legs["outputs"].pop("leg1"), r"the leg's latest attempt is unknown"),
    # the record format before the writer id, in a leg that handed none over: both sides absent, everything else right
    "no-id-on-either-side": (lambda t, r, legs: (legs["outputs"].pop("leg1"), [_edit(r, s, lambda rec: _without(rec, "writer"))
                                                                               for s in range(LANES, 2 * LANES)]),
                             r"written by undefined, the leg's latest attempt is unknown"),
    "slice-number-absent": (lambda t, r, legs: _edit(r, 1, lambda rec: _without(rec, "slice")), r"slice undefined is not awaited"),
    "row-id-absent": (lambda t, r, legs: _observe(r, "m2", lambda row: _without(row, "id")), r"row\(s\) that are not slice 2's"),
    "missing-slice": (lambda t, r, legs: (r / "slice-5.json").unlink(), rf"no record of slice\(s\) 5 of {SLICES}"),
    "missing-leg": (lambda t, r, legs: [(r / f"slice-{s}.json").unlink() for s in range(LANES)],
                    r"no record of slice\(s\) " + ", ".join(map(str, range(LANES)))),
    "no-directory": (lambda t, r, legs: shutil.rmtree(r), r"no record of slice\(s\) 0, 1,"),
    "row-in-no-slice": (lambda t, r, legs: _drop_row(r, "m2"), r'1 of \d+ rows ran in no slice: "m2"'),
    # unobserved it would score as "CPython cannot run it" and VALIDATE the skip
    "skip-row-in-no-slice": (lambda t, r, legs: _drop_row(r, "s_valid"), r'1 of \d+ rows ran in no slice: "s_valid"'),
    "row-in-two-slices": (lambda t, r, legs: _add_row(r, 3, "m2"), r'1 row\(s\) ran more than once: "m2"'),
    "row-twice-in-its-slice": (lambda t, r, legs: _add_row(r, 2, "m2"), r'1 row\(s\) ran more than once: "m2"'),
    "row-of-another-slice": (lambda t, r, legs: (_drop_row(r, "m2"), _add_row(r, 3, "m2")),
                             r"""1 row\(s\) that are not slice 3's: "m2\""""),
    "unknown-row": (lambda t, r, legs: _add_row(r, 3, "nope"), r"""1 row\(s\) that are not slice 3's: "nope\""""),
    "same-slice-twice": (lambda t, r, legs: _extra(r, 1), r"slice 1 is not awaited"),
    # ... vouched for by a leg beyond the last one
    "slice-out-of-range": (lambda t, r, legs: (_extra(r, SLICES), legs["outputs"].update({f"leg{LEGS}": legs["outputs"]["leg0"]})),
                           rf"slice {SLICES} is not awaited"),
    "another-commit": (lambda t, r, legs: _commit(t), r"from commit [0-9a-f]{40}, this tree is [0-9a-f]{40}"),
    "row-added-and-committed": (lambda t, r, legs: _new_row(t), r'rows ran in no slice: "added_later"'),
    "row-edited-not-committed": (lambda t, r, legs: _edited_row(t), r"its corpus is not this tree's corpus"),
    "another-count": (lambda t, r, legs: _another_count(t), rf"no slice|not slice \d+'s"),
    "half-written": (lambda t, r, legs: (r / "slice-4.json").write_text('{"commit": "', encoding="utf-8"),
                     r"slice-4\.json: not a slice record"),
    "unreadable-extra": (lambda t, r, legs: (r / "x.json").write_text('{"commit": "', encoding="utf-8"),
                         r"x\.json: not a slice record"),
    "null-row": (lambda t, r, legs: _edit(r, 4, lambda rec: rec["rows"].append(None)), r"slice-4\.json: not a slice record \(no list of rows\)"),
    # each would score as a failed run of that side, which validates a skip and HOLDS an xfail
    "no-cpython-observation": (lambda t, r, legs: _observe(r, "s_valid", lambda row: row.pop("py")),
                               r'without a full observation: "s_valid"'),
    "no-target-observation": (lambda t, r, legs: _observe(r, "x_held", lambda row: row.pop("ps")),
                              r'without a full observation: "x_held"'),
    "value-and-error": (lambda t, r, legs: _observe(r, "x_held", lambda row: row["ps"].update(error="node failed")),
                        r'without a full observation: "x_held"'),
}


def _copy(ran, tmp_path: Path) -> tuple[Path, Path, dict]:
    tree, records = tmp_path / "t", tmp_path / "records"
    shutil.copytree(ran[0], tree, ignore=shutil.ignore_patterns("target"))
    shutil.copytree(ran[1], records)
    return tree, records, json.loads(json.dumps(ran[2]))


def test_the_unedited_copy_is_green(ran, tmp_path):
    r = _verdict(*_copy(ran, tmp_path))
    assert r.returncode == 0, _out(r)


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_each_planted_fault_is_red_and_named(ran, tmp_path, fault):
    at = _copy(ran, tmp_path)
    plant, line = FAULTS[fault]
    plant(*at)
    r = _verdict(*at)
    assert r.returncode == 1 and "[diff] VERDICT RED" in r.stderr, _out(r)
    assert re.search(line, r.stderr), r.stderr


# check removed (file, text, replacement) -> the faults the verdict then accepts: no other check may catch them
MUTANTS = {
    "legs-result": ("run.mjs", 'if (legs.result !== "success")', "if (false)", ["leg-failed-older-records", "leg-cancelled"]),
    "unreadable": ("shards.mjs", 'refuse(`${file}: not a slice record (${error ?? "no list of rows"})`);', "", ["unreadable-extra"]),
    "awaited": ("shards.mjs", "if (!awaited.delete(s)) refuse(", "awaited.delete(s); if (false) refuse(",
                ["same-slice-twice", "slice-out-of-range"]),
    "commit": ("shards.mjs", "if (!agree(record.commit, commit)) refuse(", "if (false) refuse(", ["another-commit"]),
    "digest": ("shards.mjs", "if (!agree(record.digest, digest)) refuse(", "if (false) refuse(",
               ["row-edited-not-committed"]),
    "writer": ("shards.mjs", "if (!agree(record.writer, writer)) {", "if (false) {",
               ["record-of-another-run", "record-of-an-earlier-attempt", "leg-that-handed-over-no-id"]),
    "absent-ids": ("shards.mjs", 'typeof a === "string" && a !== "" && a === b', "a === b", ["no-id-on-either-side"]),
    "own-slice": ("shards.mjs", "if (foreign.length) refuse(", "if (false) refuse(",
                  ["row-of-another-slice", "unknown-row"]),
    "observation": ("shards.mjs", "if (partial.length) refuse(", "if (false) refuse(",
                    ["no-cpython-observation", "no-target-observation", "value-and-error"]),
    "one-of-two": ("shards.mjs", "Object.keys(o).length === 1", "true", ["value-and-error"]),
    "union": ("shards.mjs", "if (none.length) refuse(", "if (false) refuse(", ["skip-row-in-no-slice"]),
    "twice": ("shards.mjs", "if (twice.length) refuse(", "if (false) refuse(", ["row-twice-in-its-slice"]),
}


def _mutate(tree: Path, name: str, old: str, new: str) -> None:
    p = tree / "tests" / "differential" / name
    src = p.read_text(encoding="utf-8")
    assert src.count(old) == 1, f"{name} no longer contains {old!r} once -- re-aim the mutant"
    p.write_text(src.replace(old, new), encoding="utf-8", newline="\n")


@pytest.mark.parametrize("mutant,fault", [(m, f) for m in sorted(MUTANTS) for f in MUTANTS[m][3]])
def test_without_its_check_the_verdict_accepts_the_fault(ran, tmp_path, mutant, fault):
    at = _copy(ran, tmp_path)
    clean = _verdict(*at)
    _mutate(at[0], *MUTANTS[mutant][:3])
    FAULTS[fault][0](*at)
    r = _verdict(*at)
    assert (r.returncode, r.stderr) == (0, ""), f"{fault} is caught without the {mutant} check too:\n{_out(r)}"
    # the mutant ran the whole verdict to the clean run's counts (the reason given for one xfail or skip may differ)
    counts = lambda out: re.findall(r"^\[diff\] (?:corpus|xfail|skip): .*$|^\[diff\]   \S+: \d+/\d+$", out, re.M)  # noqa: E731
    assert len(counts(clean.stdout)) == 5       # the two corpora, their sum, the xfails, the skips
    assert counts(r.stdout) == counts(clean.stdout) and "[decimal] stub: one run" in r.stdout, _out(r)


# one kind of red row, planted in the records of a green run with green legs -> the term of the exit rule that must see it
RED_ROWS = {
    "differs": (lambda r: _observe(r, "m2", lambda row: row.update(ps={"value": "0"})), "fail === 0 && ", "  - m2: "),
    "cpython-failed": (lambda r: _observe(r, "m2", lambda row: row.update(py={"error": "python failed"})), "fail === 0 && ", "  - m2: python: "),
    "xfail-passes": (lambda r: _observe(r, "x_held", lambda row: row.update(ps=row["py"])), "xpass === 0 && ", "  - x_held: XPASS"),
    "xfail-unobserved": (lambda r: _observe(r, "x_held", lambda row: row.update(py={"error": "python failed"})),
                         "xfailBroken === 0 && ", "  - x_held: xfail row: python: "),
    "skip-runs": (lambda r: _observe(r, "s_valid", lambda row: row.update(py={"value": "1"}, ps={"value": "1"})),
                  "skipRunnable === 0 && ", "  - s_valid: SKIP-RUNNABLE"),
}


@pytest.mark.parametrize("kind", sorted(RED_ROWS))
def test_each_kind_of_red_row_alone_makes_the_verdict_red(ran, tmp_path, kind):
    """The verdict's own exit rule: no failed leg and no other red row stands in for the term under test."""
    tree, records, state = _copy(ran, tmp_path)
    plant, term, line = RED_ROWS[kind]
    plant(records)
    r = _verdict(tree, records, state)
    assert (r.returncode, r.stderr) == (1, "") and line in r.stdout, _out(r)
    _mutate(tree, "run.mjs", "process.exit(fail === 0 && xpass === 0 && xfailBroken === 0 && skipRunnable === 0 && decimalGate.ok",
            "process.exit(fail === 0 && xpass === 0 && xfailBroken === 0 && skipRunnable === 0 && decimalGate.ok".replace(term, ""))
    r = _verdict(tree, records, state)
    assert (r.returncode, r.stderr) == (0, "") and line in r.stdout, _out(r)


NO_RECORD = "if (awaited.size) refuse("
CHECK = """
const { SLICES, LANES, checkRecords, inSlice } = await import(process.argv[1]);
const { change, own } = JSON.parse(process.argv[2]);
const corpus = ["a", "b", "c"].map((id) => ({ id }));           // fewer rows than slices: most slices are empty
const writers = Object.fromEntries(Array.from({ length: SLICES / LANES }, (_, k) => [`leg${k}`, `w${k}`]));
let records = Array.from({ length: SLICES }, (_, s) => ({ file: `slice-${s}.json`, record: { slice: s, commit: "c", digest: "d",
    writer: `w${Math.floor(s / LANES)}`, seconds: 1,
    rows: corpus.filter((_, i) => inSlice(i, s)).map(({ id }) => ({ id, py: { value: "1" }, ps: { value: "1" } })) } }));
const here = { commit: "c", digest: "d", writers };
if (change === "last-slice") records = records.slice(0, -1);
else if (change) {
    for (const { record } of records) own === undefined ? delete record[change] : record[change] = own;
    if (change === "writer") for (const k in writers) own === undefined ? delete writers[k] : writers[k] = own;
    else own === undefined ? delete here[change] : here[change] = own;
}
console.log(JSON.stringify(checkRecords(records, corpus, here).problems));
"""


def _check(shards: Path, **change) -> list[str]:
    r = subprocess.run([gate_node(), "--input-type=module", "-e", CHECK, shards.as_uri(), json.dumps(change)],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_an_identity_absent_on_both_sides_is_red(tmp_path):
    """Commit, corpus digest and writer, each absent, null or empty in every record AND on the verdict's side: "equal"."""
    assert _check(DIFF / "shards.mjs") == []
    says = {"commit": "from commit", "digest": "its corpus is not", "writer": "written by"}
    blunt = tmp_path / "shards.mjs"
    blunt.write_text((DIFF / "shards.mjs").read_text(encoding="utf-8").replace(MUTANTS["absent-ids"][1], "a === b"), encoding="utf-8")
    for field, line in says.items():
        for own in ({}, {"own": None}, {"own": ""}):
            problems = _check(DIFF / "shards.mjs", change=field, **own)
            assert len(problems) == SLICES and all(line in p for p in problems), (field, own, problems)
            assert _check(blunt, change=field, **own) == [], (field, own)       # what plain equality says


def test_a_missing_slice_is_red_also_when_it_is_empty(tmp_path):
    assert _check(DIFF / "shards.mjs", change="last-slice") == [f"no record of slice(s) {SLICES - 1} of {SLICES}"]
    src = (DIFF / "shards.mjs").read_text(encoding="utf-8")
    assert src.count(NO_RECORD) == 1
    (tmp_path / "shards.mjs").write_text(src.replace(NO_RECORD, "if (false) refuse("), encoding="utf-8")
    assert _check(tmp_path / "shards.mjs", change="last-slice") == []


def test_every_check_of_the_records_has_a_mutant():
    src = (DIFF / "shards.mjs").read_text(encoding="utf-8")
    sites = [m.start() for m in re.finditer(r"(?<!const )\brefuse\(", src)]
    assert src.count("problems.push(") == 1 and "const refuse = (problem, ids = []) => { problems.push(problem);" in src
    covered = set()
    for name, old in [(m[0], m[1]) for k, m in MUTANTS.items() if k not in ("one-of-two", "absent-ids")] + [("shards.mjs", NO_RECORD)]:
        if name == "shards.mjs":
            covered.add(next(s for s in sites if s >= src.index(old)))
    assert covered == set(sites), "a check of checkRecords without a mutant (or two mutants of one check)"


def test_a_leg_refuses_another_total_and_a_dead_slice_leaves_no_record(ran, tmp_path):
    """The workflow passes the matrix's own length: a matrix grown or shrunk alone stops every leg before any row."""
    tree, records, state = _copy(ran, tmp_path)
    run_mjs = tree / "tests" / "differential" / "run.mjs"
    for part in (f"0/{LEGS + 1}", f"0/{LEGS - 1}", f"{LEGS}/{LEGS}", "0", "0/"):
        r = _node(run_mjs, "--leg", part, "--records", str(tmp_path / "none"))
        assert r.returncode == 2 and "[diff] --leg" in r.stderr, _out(r)
    assert not (tmp_path / "none").exists()
    # a retry into the same directory whose slices die (no oracle): red, and the earlier run's records do not survive it
    r = _node(run_mjs, "--leg", f"0/{LEGS}", "--records", str(records), PYTHS_ORACLE_PYTHON="no-such-python-here")
    assert r.returncode == 1 and "the differential did NOT run" in r.stderr, _out(r)
    assert sorted(p.name for p in records.iterdir()) == sorted(f"slice-{s}.json" for s in range(LANES, SLICES))
    r = _verdict(tree, records, state)
    assert r.returncode == 1 and "no record of slice(s) 0, 1," in r.stderr, _out(r)
    # one slice retried by hand into its old record: that record is gone too
    r = _node(run_mjs, "--slice", f"{LANES}/{SLICES}", "--record", str(records / f"slice-{LANES}.json"),
              PYTHS_ORACLE_PYTHON="no-such-python-here")
    assert r.returncode == 1 and not (records / f"slice-{LANES}.json").exists(), _out(r)


def test_a_leg_run_again_replaces_its_records_and_its_id(ran, tmp_path):
    """A partial rerun: leg 0 runs again. Its new records with its new id are green, the old ones with the new id are not,
    and old and new side by side (two artifacts) are seen as two."""
    tree, records, state = _copy(ran, tmp_path)
    again, new = _legs(tree / "tests" / "differential" / "run.mjs", tmp_path / "new", only=[0])
    assert again[0].returncode == 0 and new["outputs"]["leg0"] != state["outputs"]["leg0"]
    state["outputs"].update(new["outputs"])
    r = _verdict(tree, records, state)
    assert r.returncode == 1 and r.stderr.count(f"latest attempt is {new['outputs']['leg0']}") == LANES, _out(r)
    shutil.copytree(tmp_path / "new", records / "second-artifact")
    r = _verdict(tree, records, state)
    assert r.returncode == 1 and "is not awaited" in r.stderr and "ran more than once" in r.stderr, _out(r)
    for s in range(LANES):
        (records / f"slice-{s}.json").unlink()
    r = _verdict(tree, records, state)
    assert r.returncode == 0, _out(r)


@pytest.mark.parametrize("part", ["slice", "verdict"])
def test_a_parallel_part_without_an_oracle_is_red(ran, tmp_path, part):
    at = _copy(ran, tmp_path)
    no_oracle = {"PYTHS_ORACLE_PYTHON": "no-such-python-here"}
    run = {"verdict": lambda: _verdict(*at, **no_oracle),
           "slice": lambda: _node(at[0] / "tests" / "differential" / "run.mjs", "--slice", f"0/{SLICES}", "--record",
                                  str(tmp_path / "r.json"), **no_oracle)}[part]
    r = run()
    assert r.returncode == 1 and "refusing a vacuous pass" in r.stderr, _out(r)
    _mutate(at[0], "run.mjs", 'if (argv.length) process.env.PYTHS_ORACLE_REQUIRED = "1";', "")
    r = run()
    assert r.returncode == 0 and "skipping differential EXECUTION" in r.stdout, _out(r)


def _counts(stdout: str) -> list[int]:
    return [int(n) for n in re.search(r"verdict: (\d+) of (\d+) rows scored, (\d+) NOT RUN \(RED\)", stdout).groups()]


def test_a_verdict_without_some_records_reports_everything_else(ran, tmp_path):
    """One run shows every failure: with a slice's record lost, the rows of the others are scored, a red one among them is
    named, no lost row is scored as anything, the decimal gate runs, and the verdict is red."""
    tree, records, state = _copy(ran, tmp_path)
    run_mjs, lost = tree / "tests" / "differential" / "run.mjs", _slice_of("x_held")
    assert lost != _slice_of("m2")
    _decimal_calls(run_mjs)
    (records / f"slice-{lost}.json").unlink()
    _observe(records, "m2", lambda row: row.update(ps={"value": "0"}))
    state["result"] = "failure"
    r = _verdict(tree, records, state)
    n = sum(map(len, _corpora(False)))
    ids = [x["id"] for rows in _corpora(False) for x in rows]
    gone = [i for i in ids if _slice_of(i) == lost]
    assert r.returncode == 1 and _counts(r.stdout) == [n - len(gone), n, len(gone)], _out(r)
    assert "  - m2: " in r.stdout and _decimal_calls(run_mjs) == 1 and "[decimal] stub: one run" in r.stdout
    assert not [i for i in gone if re.search(rf"\b{i}\b", r.stdout)], r.stdout
    assert "[diff] xfail: 0 of 0" in r.stdout and "HARNESS INTEGRITY" not in _out(r)
    # no record at all: nothing is scored, the decimal gate still runs
    shutil.rmtree(records)
    r = _verdict(tree, records, state)
    assert r.returncode == 1 and _counts(r.stdout) == [0, n, n] and _decimal_calls(run_mjs) == 1, _out(r)
    assert r.stdout.count(": no record\n") == LEGS


def test_only_the_corpus_own_rows_count_as_not_scored(ran, tmp_path):
    tree, records, state = _copy(ran, tmp_path)
    _add_row(records, 3, "nope")
    _add_row(records, 3, "m2")
    r = _verdict(tree, records, state)
    n = sum(map(len, _corpora(False)))
    assert r.returncode == 1 and _counts(r.stdout) == [n - 1, n, 1], _out(r)


def test_without_its_check_a_row_that_is_none_ends_the_verdict(ran, tmp_path):
    """The control of `null-row`: the others are scored; without the check the verdict dies before it scores one."""
    at = _copy(ran, tmp_path)
    FAULTS["null-row"][0](*at)
    n, lost = sum(map(len, _corpora(False))), [i for rows in _corpora(False) for r in rows if _slice_of(i := r["id"]) == 4]
    assert _counts(_verdict(*at).stdout) == [n - len(lost), n, len(lost)]
    _mutate(at[0], "shards.mjs", '!record.rows.every((r) => r !== null && typeof r === "object")', "false")
    r = _verdict(*at)
    assert "TypeError" in r.stderr and "rows scored" not in r.stdout, _out(r)


HOST_FAULTS = {
    "not-a-row": ({"nope": {"0": ["0.8", "0.9"]}}, "nope is not a row that must match CPython"),
    "an-xfail": ({"x_held": {"0": ["0.8", "0.9"]}}, "x_held is not a row that must match CPython"),
    "no-value": ({"h_near": {"0": ["0.8", None]}}, "h_near place 0 must hold one float literal per library"),
    "one-library-only": ({"h_near": {"0": ["0.8"]}}, "h_near place 0 must hold one float literal per library"),
    "not-a-float": ({"h_near": {"0": ["0.8", "x"]}}, "h_near place 0 must hold one float literal per library"),
}


@pytest.mark.parametrize("fault", sorted(HOST_FAULTS))
def test_a_host_record_that_is_not_one_is_refused(tmp_path, fault):
    rows, says = HOST_FAULTS[fault]
    run_mjs = _tree(tmp_path / "t")
    (run_mjs.parent / "host_libm.json").write_text(json.dumps({"libraries": ["one", "another"], "rows": rows}), encoding="utf-8")
    r = _node(run_mjs, "--list-rows", str(tmp_path / "rows.json"))
    assert r.returncode == 1 and says in r.stderr, _out(r)


def test_a_lost_record_alone_makes_the_verdict_red(ran, tmp_path):
    """Nothing scored is red and every leg ended well: only the missing record says it. Without that term it is green."""
    tree, records, state = _copy(ran, tmp_path)
    (records / f"slice-{_slice_of('m2')}.json").unlink()
    assert _verdict(tree, records, state).returncode == 1
    _mutate(tree, "run.mjs", "if (legsRed || recordsRed) process.exit(1);", "if (legsRed) process.exit(1);")
    r = _verdict(tree, records, state)
    assert r.returncode == 0 and "VERDICT RED" in r.stderr, _out(r)


def test_the_verdict_needs_the_legs_results(ran, tmp_path):
    tree, records, _ = _copy(ran, tmp_path)
    run_mjs = tree / "tests" / "differential" / "run.mjs"
    for args in ((), ("--legs", ""), ("--legs", "null"), ("--legs", "{}"), ("--legs", '{"result": "success"}')):
        r = _node(run_mjs, "--verdict", str(records), *args)
        assert r.returncode == 2, (args, _out(r))


# each differs from a green run's object in ONE field
LEGS_FAULTS = {
    "result-absent": lambda legs: legs.pop("result"), "result-null": lambda legs: legs.update(result=None),
    "result-list": lambda legs: legs.update(result=["success"]),
    "outputs-absent": lambda legs: legs.pop("outputs"), "outputs-null": lambda legs: legs.update(outputs=None),
    "outputs-text": lambda legs: legs.update(outputs="leg0"),
}


@pytest.mark.parametrize("fault", [*sorted(LEGS_FAULTS), "cut-off"])
def test_the_legs_results_are_refused_for_one_wrong_field(ran, tmp_path, fault):
    tree, records, state = _copy(ran, tmp_path)
    run_mjs = tree / "tests" / "differential" / "run.mjs"
    if fault == "cut-off":
        text, says = json.dumps(state)[:-1], "[diff] --legs is not JSON"
    else:
        LEGS_FAULTS[fault](state)
        text, says = json.dumps(state), "[diff] --legs must be "
    r = _node(run_mjs, "--verdict", str(records), "--legs", text)
    assert (r.returncode, r.stdout) == (2, "") and r.stderr.startswith(says), _out(r)


def test_a_parser_that_assumes_success_accepts_a_missing_result(ran, tmp_path):
    """The control: nothing else in the verdict notices that no one said how the legs ended."""
    tree, records, state = _copy(ran, tmp_path)
    _mutate(tree, "shards.mjs", "try { legs = JSON.parse(text); }", 'try { legs = { result: "success", ...JSON.parse(text) }; }')
    LEGS_FAULTS["result-absent"](state)
    r = _verdict(tree, records, state)
    assert (r.returncode, r.stderr) == (0, ""), _out(r)


# ------------------------------------------------------------------------------------------ the workflow
def _workflow() -> dict:
    import yaml
    return yaml.safe_load(CI.read_text(encoding="utf-8"))


# The two steps that ARE the gate, whole: any other key (another `if`, `continue-on-error`, `shell`, `timeout-minutes`,
# `working-directory`) or any other command could let the step not run, or not fail its job, and the job end green.
LEG_STEP = {"id": "rows", "env": {"PYTHS_ORACLE_REQUIRED": "1"},
            "run": "node tests/differential/run.mjs --leg ${{ matrix.leg }}/${{ strategy.job-total }} "
                   "--records target/differential-records"}
VERDICT_STEP = {"if": "${{ !cancelled() && steps.node.outcome == 'success' }}", "env": {"PYTHS_ORACLE_REQUIRED": "1", "LEGS": "${{ toJSON(needs.differential-rows) }}"},
                "run": 'node tests/differential/run.mjs --verdict target/differential-records --legs "$LEGS"'}
IMAGE = "ubuntu-24.04"      # not `ubuntu-latest`, which moves: a new image is a new C library, compiler and CPython build
JOB_KEYS = {"name", "runs-on", "timeout-minutes", "steps"}


def workflow_problems(ci: dict) -> list[str]:
    """ci.yml runs every leg this tree is cut into, and one verdict over their records."""
    p: list[str] = []
    rows, verdict = ci["jobs"].get(ROWS_JOB), ci["jobs"].get(VERDICT_JOB)
    if not rows or not verdict:
        return [f"ci.yml has no {ROWS_JOB if not rows else VERDICT_JOB} job"]
    if rows["strategy"] != {"fail-fast": False, "matrix": {"leg": list(range(LEGS))}}:
        p.append(f"strategy {rows['strategy']} is not leg 0..{LEGS - 1} (LEGS of shards.mjs), each run to its end")
    for name, job, step, keys in ((ROWS_JOB, rows, LEG_STEP, {"strategy", "outputs"}),
                                  (VERDICT_JOB, verdict, VERDICT_STEP, {"needs", "if"})):
        got = [{k: v for k, v in s.items() if k != "name"} for s in job["steps"] if "run.mjs" in str(s.get("run", ""))]
        if got != [step]:
            p.append(f"{name}: the step is {got}, not exactly {step}")
        if set(job) - JOB_KEYS != keys or job["runs-on"] != IMAGE:
            p.append(f"{name}: runs on {job['runs-on']} with {sorted(set(job) - JOB_KEYS)}, not {sorted(keys)}")
        pins = [s["with"]["python-version"] for s in job["steps"] if "setup-python" in str(s.get("uses"))]
        if pins != ["3.14.7"]:     # docs/python-oracle-policy.md; decimal/oracle.py refuses any other patch release
            p.append(f"{name}: python-version {pins} is not the pinned oracle")
    if ci.get("defaults") or ci.get("env", {}).keys() & {"PYTHS_ORACLE_PYTHON", "PYTHS_BIN", "NODE_OPTIONS"}:
        p.append("the workflow changes the shell, the oracle or the compiler of every job")
    if rows.get("outputs") != {f"leg{k}": f"${{{{ steps.rows.outputs.leg{k} }}}}" for k in range(LEGS)}:
        p.append("the legs do not hand over the ids of their latest attempt")
    if verdict.get("needs") != [ROWS_JOB] or verdict.get("if") != "${{ !cancelled() }}":
        p.append("the verdict must need the legs and run when one of them is red")
    if ["setup-node" in str(s.get("uses")) for s in verdict["steps"] if s.get("id") == "node"] != [True]:
        p.append("the step the verdict waits for is not the one that installs Node")
    up = [s for s in rows["steps"] if "upload-artifact" in str(s.get("uses"))]
    if len(up) != 1 or up[0].get("if") != "${{ !cancelled() }}" or up[0]["with"].get("if-no-files-found") != "error":
        p.append("a red leg must still upload its records")
    down = [s["with"] for s in verdict["steps"] if "download-artifact" in str(s.get("uses"))]
    if down != [{"pattern": "differential-records-*", "path": "target/differential-records"}]:
        p.append(f"the download is {down}: merged into one directory, a second upload of a record would hide the first")
    return p


def test_the_workflow_runs_every_leg_and_one_verdict():
    assert workflow_problems(_workflow()) == []


def _drop(d: dict, *path) -> None:
    for k in path[:-1]:
        d = d[k]
    del d[path[-1]]


def _gate_step(ci: dict, job: str) -> dict:
    return next(s for s in ci["jobs"][job]["steps"] if "run.mjs" in str(s.get("run")))


def _uses(ci: dict, job: str, action: str) -> dict:
    return next(s for s in ci["jobs"][job]["steps"] if action in str(s.get("uses")))


WORKFLOW_FAULTS = {
    "leg-dropped": lambda ci: ci["jobs"][ROWS_JOB]["strategy"]["matrix"]["leg"].pop(),
    "leg-added": lambda ci: ci["jobs"][ROWS_JOB]["strategy"]["matrix"]["leg"].append(LEGS),
    "leg-excluded": lambda ci: ci["jobs"][ROWS_JOB]["strategy"]["matrix"].update(exclude=[{"leg": 0}]),
    "leg-ids-dropped": lambda ci: ci["jobs"][ROWS_JOB]["outputs"].pop("leg0"),
    "verdict-dropped": lambda ci: _drop(ci, "jobs", VERDICT_JOB),
    "verdict-skipped-on-red": lambda ci: _drop(ci, "jobs", VERDICT_JOB, "if"),
    "verdict-skipped-on-push": lambda ci: ci["jobs"][VERDICT_JOB].update({"if": "github.event_name == 'pull_request'"}),
    "verdict-not-waiting": lambda ci: _drop(ci, "jobs", VERDICT_JOB, "needs"),
    "records-merged": lambda ci: _uses(ci, VERDICT_JOB, "download-artifact")["with"].update({"merge-multiple": True}),
    "verdict-lost-with-the-download": lambda ci: _gate_step(ci, VERDICT_JOB).pop("if"),
    "verdict-waits-for-the-download": lambda ci: (_uses(ci, VERDICT_JOB, "setup-node").pop("id"),
                                                  _uses(ci, VERDICT_JOB, "download-artifact").update(id="node")),
    "floating-oracle": lambda ci: _uses(ci, VERDICT_JOB, "setup-python")["with"].update({"python-version": "3.14"}),
    "verdict-is-one-slice": lambda ci: _gate_step(ci, VERDICT_JOB).update(
        run="node tests/differential/run.mjs --slice 0/16 --record x.json"),
    "floating-image": lambda ci: ci["jobs"][ROWS_JOB].update({"runs-on": "ubuntu-latest"}),
    "workflow-shell": lambda ci: ci.update(defaults={"run": {"shell": "bash {0}"}}),
    # what lets the step not run, or not fail its job -- on the leg's step and on the verdict's
    **{f"{what}:{job}": (lambda ci, job=job, plant=plant: plant(ci["jobs"][job], _gate_step(ci, job)))
       for job in (ROWS_JOB, VERDICT_JOB) for what, plant in {
           "step-if": lambda j, s: s.update({"if": "github.event_name == 'pull_request'"}),
           "step-if-failure": lambda j, s: s.update({"if": "${{ failure() }}"}),
           "step-continue-on-error": lambda j, s: s.update({"continue-on-error": True}),
           "job-continue-on-error": lambda j, s: j.update({"continue-on-error": True}),
           "step-shell": lambda j, s: s.update(shell="bash {0}"),
           "job-shell": lambda j, s: j.update(defaults={"run": {"shell": "bash {0}"}}),
           "or-true": lambda j, s: s.update(run=s["run"] + " || true"),
           "then-true": lambda j, s: s.update(run=s["run"] + "; true"),
           "set-plus-e": lambda j, s: s.update(run="set +e\n" + s["run"] + "\necho done"),
           "inside-if": lambda j, s: s.update(run='if [ -n "$X" ]; then ' + s["run"] + "; fi"),
           "background": lambda j, s: s.update(run=s["run"] + " &"),
           "echoed": lambda j, s: s.update(run="echo " + s["run"]),
           "step-dropped": lambda j, s: j["steps"].remove(s),
       }.items()},
}


@pytest.mark.parametrize("fault", sorted(WORKFLOW_FAULTS))
def test_each_workflow_fault_is_red(fault):
    ci = _workflow()
    WORKFLOW_FAULTS[fault](ci)
    assert workflow_problems(ci), fault


def test_the_release_requires_every_leg_and_the_verdict(tmp_path):
    """scripts/require_ci_success.py: the legs and the verdict are required by name, and a drift is RED."""
    import yaml
    legs = {f"CPython differential rows ({k})" for k in range(LEGS)}
    assert {ROWS_JOB, VERDICT_JOB} <= rcs.REQUIRED_CI_JOB_KEYS
    assert {n for n in rcs.REQUIRED_CI_JOBS if n.startswith("CPython differential")} == legs | {"CPython differential verdict"}
    assert rcs.binding_problems() == []
    for fault in ("leg-dropped", "leg-added", "verdict-dropped"):
        ci = _workflow()
        WORKFLOW_FAULTS[fault](ci)
        p = tmp_path / f"{fault}.yml"
        p.write_text(yaml.safe_dump(ci), encoding="utf-8")
        assert rcs.binding_problems(p), fault
    jobs = [{"name": n, "run_attempt": 1, "conclusion": "success"} for n in rcs.REQUIRED_CI_JOBS]
    assert rcs.required_job_problems(jobs) == []
    for name in sorted(legs | {"CPython differential verdict"}):
        assert rcs.required_job_problems([j for j in jobs if j["name"] != name]), name
        assert rcs.required_job_problems([{**j, "conclusion": "failure"} if j["name"] == name else j for j in jobs]), name


def test_the_module_closure_carries_the_slices_module():
    """Every scratch copy of the runner (branded_controls.mjs, the toolkit's) is built from this closure."""
    assert "tests/differential/shards.mjs" in js_module_closure(DIFF / "run.mjs")
