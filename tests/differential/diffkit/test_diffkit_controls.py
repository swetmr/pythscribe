"""THE acceptance proxy of DIFFKIT (plans/PLAN_DIFFKIT.md §2): every historical reviewer witness, replayed against the
toolkit, is RED. One test per group (C1..C9); each also carries the paired GREEN case, so a control can never pass
because the toolkit is RED for an unrelated reason.

  python3.14 -m pytest -q tests/differential/diffkit/test_diffkit_controls.py

Live parts run the shipped `pyths` (PYTHSCRIBE_PYTHS, default target/release/pyths) and CPython 3.14.7
(PYTHS_ORACLE_PYTHON); a missing prerequisite FAILS (never skips)."""
from __future__ import annotations

import locale
import json
import re
import shutil
import math
import struct
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import catalogue as CAT  # noqa: E402
import core as C  # noqa: E402
import coverage_gate as COV  # noqa: E402
import mutants as MUT  # noqa: E402
import perf as PERF  # noqa: E402

J = C.J
REPO = C.REPO
PYTHS = Path(os.environ.get("PYTHSCRIBE_PYTHS") or (REPO / "target" / "release" / C.EXE))
DIFFKIT = [sys.executable, str(HERE)]


def head() -> C.Build:
    assert PYTHS.is_file(), f"the shipped pyths is required: {PYTHS} (build: cargo build --release -p pyths_cli)"
    return C.Build("head", PYTHS, REPO)


def cli(*args, cwd=REPO) -> subprocess.CompletedProcess:
    return subprocess.run(DIFFKIT + [str(a) for a in args], capture_output=True, text=True, encoding=locale.getpreferredencoding(False), cwd=cwd, timeout=600,
                          env=dict(os.environ, PYTHSCRIBE_PYTHS=str(PYTHS)))


def write_js(path: Path, text: str) -> Path:
    """A JS source run under NODE_V8_COVERAGE, written as exactly `text` (no `\\n` -> `\\r\\n` on Windows): V8's offsets,
    and the text the coverage gate compares a copy against, are those of the bytes node runs (winfix1 M2)."""
    path.write_text(text, encoding="utf-8", newline="")
    return path


def write_gen(tmp: Path, body: str, name: str = "gen_ctl") -> Path:
    p = tmp / f"{name}.py"
    p.write_text(f"import sys\nsys.path.insert(0, {str(C.DIFF_DIR)!r})\nimport diffkit\n\n{body}", encoding="utf-8")
    return p


def ran(o: dict) -> dict:
    """A synthetic observation as `parse_side` reports an EXECUTED case of a clean process (`proc=ok`, R2-M2); a
    harness (non-executed) observation, or one that already states its `proc`, is returned unchanged."""
    return dict(o, proc=C.PROC_OK) if C.executed(o) and "proc" not in o else o


def doc(build: str, recs: list[tuple]) -> dict:
    """A results document from (id, lane, cpython obs, lane obs); every executed observation of a clean run."""
    return {"schema": C.RESULTS_SCHEMA, "build": build, "pyths": "-", "repo": "-", "source": "control",
            "cases": len(recs), "records": [{"id": i, "lane": l, "label": i, "cpython": ran(w), "got": ran(g),
                                             "pin": None} for i, l, w, g in recs]}


def verdict(main_recs, head_recs, tmp: Path, expect_unchanged=False) -> tuple[list, dict]:
    (tmp / "m.json").write_text(json.dumps(doc("main", main_recs)), encoding="utf-8")
    (tmp / "h.json").write_text(json.dumps(doc("head", head_recs)), encoding="utf-8")
    rows, counts = C.compare_results(C.load_results(tmp / "m.json"), C.load_results(tmp / "h.json"))
    return C.compare_verdict(counts, len(rows), expect_unchanged), counts


def regression_of(w: dict, h: dict, tmp: Path) -> tuple[list, dict]:
    """main equal to CPython, head = `h`: the comparator's verdict (RED iff `h` differs from `w` for the judge)."""
    return verdict([("x", "compile", w, w)], [("x", "compile", w, h)], tmp)


class I(int):
    pass


class LyingFloat(float):
    def __float__(self):
        return 0.0


# ---------------------------------------------------------------------------------------------------------- C1
def test_c1_duplicate_ids_fail_closed(tmp_path):
    """n569 r7: rows keyed on a non-unique key overwrote each other. A duplicate id fails closed at generation, at
    output parsing and at results loading; two ids with ONE expression stay two rows."""
    with pytest.raises(C.DiffkitError, match="duplicate case ids"):
        C.collect([C.case("a", "1"), C.case("a", "2")])
    gen = write_gen(tmp_path, "def cases():\n    yield diffkit.case('a', '1')\n    yield diffkit.case('a', '2')\n")
    r = cli("run", "--gen", gen)
    assert r.returncode != 0 and "duplicate case ids" in (r.stdout + r.stderr), r.stdout + r.stderr
    w = J.observe(1)
    obs = C.parse_side(f"dk|a\t{json.dumps(w)}\ndk|a\t{json.dumps(w)}\n", ["a"], None, C._decode_py)
    assert obs["a"]["kind"] == "<duplicate>" and not C.same(obs["a"], w)
    obs = C.parse_side(f"dk|zzz\t{json.dumps(w)}\n", ["a"], None, C._decode_py)
    assert obs["a"]["kind"] == "<unknown-id>"
    d = doc("head", [("a", "compile", w, w), ("a", "compile", w, w)])
    (tmp_path / "dup.json").write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(C.DiffkitError, match="duplicate record"):
        C.load_results(tmp_path / "dup.json")
    # the r7 shape: two ids, one expression text -> two records, both judged
    gen = write_gen(tmp_path, "def cases():\n    yield diffkit.case('e1', '(2 * 3)', group='g')\n"
                              "    yield diffkit.case('e2', '(2 * 3)', group='g')\n", "gen_same_expr")
    out = tmp_path / "res.json"
    r = cli("run", "--gen", gen, "--out", out)
    assert r.returncode == 0, r.stdout + r.stderr
    recs = C.load_results(out)
    assert sorted(recs) == [("e1", "compile"), ("e1#stdout", "compile"), ("e2", "compile")]


# ---------------------------------------------------------------------------------------------------------- C2
def test_c2_zero_executed_is_red(tmp_path):
    """n569 r8: a filter matching nothing ran 0 programs and exited 0."""
    gen = write_gen(tmp_path, "def cases():\n    yield diffkit.case('a', '1')\n")
    r = cli("run", "--gen", gen, "--only", "^no-such-case$")
    assert r.returncode != 0 and "matches NO case" in (r.stdout + r.stderr), r.stdout + r.stderr
    with pytest.raises(C.DiffkitError, match="EMPTY"):
        C.collect([])
    empty = write_gen(tmp_path, "def cases():\n    return iter(())\n", "gen_empty")
    r = cli("run", "--gen", empty)
    assert r.returncode != 0 and "EMPTY" in (r.stdout + r.stderr)
    why, _ = verdict([], [], tmp_path)
    assert any("EMPTY" in x for x in why), why
    (tmp_path / "e.json").write_text(json.dumps(doc("x", [])), encoding="utf-8")
    r = cli("compare", tmp_path / "e.json", tmp_path / "e.json")
    assert r.returncode == 1 and "EMPTY" in r.stdout, r.stdout + r.stderr
    # paired GREEN: the same generator, unfiltered, runs and passes
    r = cli("run", "--gen", gen)
    assert r.returncode == 0 and "executed 1 case-lanes" in r.stdout, r.stdout + r.stderr


# ---------------------------------------------------------------------------------------------------------- C3
def test_c3_comparator_keys_on_the_union_and_full_outcomes(tmp_path):
    """W445 r1: a comparator iterating head's keys only (an empty head passed) and projecting outcomes to labels."""
    w = J.observe(3)
    main = [(f"r{i}", "compile", w, w) for i in range(3)]
    for bad_head in ("", "{}", "[]", json.dumps({"schema": "other"})):
        (tmp_path / "h.json").write_text(bad_head, encoding="utf-8")
        with pytest.raises(C.DiffkitError):
            C.load_results(tmp_path / "h.json")
    why, counts = verdict(main, [], tmp_path)
    assert counts["MISSING"] == 3 and why, (why, counts)
    why, counts = verdict(main, main[:2], tmp_path)
    assert counts["MISSING"] == 1 and why
    e1 = J.observe_call(lambda: int("x"))
    e2 = dict(e1, str="invalid literal for int() with base 10: 'y'")
    why, counts = regression_of(e1, e2, tmp_path)
    assert counts["REGRESSION"] == 1 and why, "a changed message alone must be RED"
    why, counts = verdict(main, main, tmp_path, expect_unchanged=True)
    assert why == [] and counts["same-ok"] == 3  # paired GREEN


# ---------------------------------------------------------------------------------------------------------- C4
@pytest.mark.parametrize("a,b", [(1, 1.0), (1.0, 1), (1, True), (True, 1), (0.0, -0.0), (-0.0, 0.0)],
                         ids=["1-vs-1.0", "1.0-vs-1", "1-vs-True", "True-vs-1", "0.0-vs--0.0", "-0.0-vs-0.0"])
def test_c4_the_judge_tells_python_equal_values_apart(tmp_path, a, b):
    """W445 r1: a judge accepting `1` vs `1.0`, `True` for `1`, `-0.0` vs `0.0` (all `==` in Python)."""
    assert a == b
    why, counts = regression_of(J.observe(a), J.observe(b), tmp_path)
    assert counts["REGRESSION"] == 1 and why
    assert C.classify(J.observe(a), J.observe(b), J.observe(a)) == "FIXED"


def test_c4_live_through_the_js_lanes(tmp_path):
    """The same pairs, LIVE: each value through the shipped compile and run lanes equals CPython's observation of
    itself and differs from its `==` twin's."""
    exprs = {"one": "1", "onef": "1.0", "true": "True", "zero": "0.0", "nzero": "-0.0"}
    cs = C.collect([C.case(k, v, lanes=("compile", "run"), group="g") for k, v in exprs.items()])
    want, got = C.run_cases(cs, [head()], tmp_path)
    for lane in ("compile", "run"):
        for k in exprs:
            assert C.same(want[k], got[("head", lane)][k]), (lane, k, want[k], got[("head", lane)][k])
        for x, y in (("one", "onef"), ("one", "true"), ("zero", "nzero")):
            assert not C.same(got[("head", lane)][x], got[("head", lane)][y]), (lane, x, y)


# ---------------------------------------------------------------------------------------------------------- C5
def test_c5_the_judge_gaps_are_closed(tmp_path):
    """nanprop r9/r10, n569 r8: `ValueError(-nan)` vs `ValueError(nan)`, `ValueError(I(1))` vs `ValueError(1)`, a
    float subclass whose `__float__` lies -- each RED through the comparator (the judge is nanprop's close-out)."""
    nan = float("nan")
    pairs = {
        "ValueError(-nan) vs ValueError(nan)": (J.observe_exception(ValueError(-nan)), J.observe_exception(ValueError(nan))),
        "ValueError(I(1)) vs ValueError(1)": (J.observe_exception(ValueError(I(1))), J.observe_exception(ValueError(1))),
        "LyingFloat(1.5) vs the lie 0.0": (J.observe(LyingFloat(1.5)), J.observe(LyingFloat(0.0))),
        "-nan vs nan in a list": (J.observe([-nan]), J.observe([nan])),
    }
    for name, (w, h) in pairs.items():
        why, counts = regression_of(w, h, tmp_path)
        assert counts["REGRESSION"] == 1 and why, name
    o = J.observe(LyingFloat(1.5))
    assert o["bits"] == "3ff8000000000000" and o["type"].endswith("LyingFloat"), o  # read type-exactly, never __float__


def test_c5_the_toolkit_program_moves_no_float_through_an_array(tmp_path):
    """nanprop r9/r10: a float moved through an array literal by the observer program. The toolkit's JS lanes emit
    EXACTLY the judge's observer (`core.js_head()` == `JS_LANE_SHOW`), and the judge's own float-path whitelist,
    run over that text, is [] -- and RED on the r9 witness planted in it; a case is spelled only
    `_sj_show0(<id>, lambda: (<expr>))` (no harness container between the kernel and the observer)."""
    sys.path.insert(0, str(C.TESTS / "sweep_judge"))
    import test_sweep_judge as TSJ  # the judge's own whitelist runner (js_float_paths.mjs), not a fork
    head_text = C.js_head()
    assert head_text == J.JS_LANE_SHOW.strip("\n") + "\n\n"
    body = head_text
    assert TSJ.float_path_violations(tmp_path, body) == []
    planted = body.replace("        _sj_emit0(cid, f())\n", "        _sj_emit0(cid, [f()][0])\n")
    assert planted != body and TSJ.float_path_violations(tmp_path, planted), "the r9 array-literal witness is GREEN"
    import ast
    line = C.show_line(C.case("x.1", "[float('-nan')]"))
    call = ast.parse(line).body[0].value
    assert ast.dump(call.func) == ast.dump(ast.Name("_sj_show0")) and len(call.args) == 2 and not call.keywords
    assert isinstance(call.args[0], ast.Constant) and isinstance(call.args[1], ast.Lambda)
    assert ast.unparse(call.args[1].body) == "[float('-nan')]"


def test_c5_live_nan_sign_through_the_lanes(tmp_path):
    """LIVE: a -nan inside a list keeps its sign through the toolkit's compile and run lanes (deep bits), and a
    planted +nan head is RED."""
    cs = C.collect([C.case("neg", "[float('-nan')]", lanes=("compile", "run"))])
    want, got = C.run_cases(cs, [head()], tmp_path)
    assert "fff8000000000000" in want["neg"]["deep"]
    for lane in ("compile", "run"):
        assert C.same(want["neg"], got[("head", lane)]["neg"]), (lane, got[("head", lane)]["neg"])
    why, counts = regression_of(want["neg"], J.observe([float("nan")]), tmp_path)
    assert counts["REGRESSION"] == 1 and why


# ---------------------------------------------------------------------------------------------------------- C6
def test_c6_exception_observation_is_not_lossy(tmp_path):
    """exc3 r6: an exception observation that dropped the message. A head raise differing ONLY in its message (also
    only past 400 characters), ONLY in args, or ONLY in its cause is RED; LIVE, a 500-character message crosses the
    JS lanes whole."""
    w = J.observe_exception(ValueError("x" * 500 + "A"))
    for name, h in {"message": J.observe_exception(ValueError("x" * 500 + "B")),
                    "args only": dict(w, args=J.observe_exception(ValueError("x" * 500 + "A", 2))["args"]),
                    "type only": dict(w, type="builtins.TypeError")}.items():
        why, counts = regression_of(w, h, tmp_path)
        assert counts["REGRESSION"] == 1 and why, name
    try:
        try:
            raise KeyError("k")
        except KeyError as k:
            raise ValueError("v") from k
    except ValueError as e:
        chained = J.observe_exception(e)
    why, counts = regression_of(chained, J.observe_exception(ValueError("v")), tmp_path)
    assert counts["REGRESSION"] == 1 and why, "a dropped __cause__ must be RED"
    boom = "def boom():\n    raise ValueError('" + "x" * 500 + "A')\n"
    cs = C.collect([C.case("long", "boom()", setup=boom, lanes=("compile", "run"))])
    want, got = C.run_cases(cs, [head()], tmp_path)
    assert want["long"]["kind"] == "raise" and len(want["long"]["str"]) > 500
    for lane in ("compile", "run"):
        o = got[("head", lane)]["long"]
        # the full 501-character text crossed the lane (the JS runtime's own `str()` of a JS Error named ValueError
        # prefixes `ValueError: `: the pre-existing JS-EXC-CLASS divergence, judged PRE-EXISTING vs main, never
        # equal to CPython); a planted twin differing in the LAST character is a different observation
        assert o["kind"] == "raise" and ("x" * 500 + "A") in o["str"], (lane, o)
        assert not C.same(o, dict(o, str=o["str"][:-1] + "B"))


# ---------------------------------------------------------------------------------------------------------- C7
FIXTURE = """export function target(x) {
  if (x > 0) {
    return "pos";
  }
  /* c8 ignore next 3 */ // istanbul ignore next
  if (x < 0) {
    return "neg";
  }
  return "zero";
}
"""


def _fixture_cov(tmp: Path, calls: list[int], pragma: bool = True) -> list[dict]:
    lib = tmp / "fixture.mjs"
    write_js(lib, FIXTURE if pragma else FIXTURE.replace("  /* c8 ignore next 3 */ // istanbul ignore next\n", ""))
    main = tmp / "main.mjs"
    write_js(main, f"import {{ target }} from {lib.as_uri()!r};\n" + "".join(f"target({c});\n" for c in calls))
    cov = tmp / "v8"
    cov.mkdir(exist_ok=True)
    subprocess.run(["node", str(main)], check=True, env=dict(os.environ, NODE_V8_COVERAGE=str(cov)), timeout=60)
    return COV.analyze(cov, [{"script": "fixture.mjs", "function": "target"},
                             {"script": "fixture.mjs", "function": "absent"}], tmp)


def test_c7_coverage_is_whole_function_with_no_exemption(tmp_path):
    """W1 r7/r8: a coverage gate filtered to changed lines, exempting ranges by allowlist."""
    (tmp_path / "a").mkdir()
    t, absent = _fixture_cov(tmp_path / "a", [1, 0])
    assert t["verdict"].startswith("RED") and t["ran"] and t["covered"] < t["blocks"], t  # the uncovered `neg` arm
    assert any("neg" in s for _l, s in t["uncovered"]), t["uncovered"]  # despite the planted c8/istanbul pragmas
    assert absent["verdict"].startswith("RED: never observed"), absent
    (tmp_path / "b").mkdir()
    t, _ = _fixture_cov(tmp_path / "b", [1, -1, 0], pragma=False)
    assert t["verdict"] == "GREEN", t  # paired GREEN: every arm run
    (tmp_path / "c").mkdir()
    t, _ = _fixture_cov(tmp_path / "c", [])
    assert t["verdict"].startswith("RED"), t  # loaded, never run
    for bad in ({"targets": [{"script": "x.js", "function": "f", "exempt": True}]},
                {"targets": [{"script": "x.js", "function": "f", "lines": [3, 9]}]},
                {"targets": [{"script": "x.js", "function": "f"}], "changed_lines_only": True},
                {"targets": []}):
        (tmp_path / "t.json").write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(C.DiffkitError):
            COV.load_targets(tmp_path / "t.json")
    for flag in ("--exempt", "--changed-lines", "--allow"):
        r = cli("coverage", "--gen", "g.py", "--targets", "t.json", flag, "x")
        assert r.returncode == 2 and "unrecognized arguments" in r.stderr, (flag, r.stderr)


# ---------------------------------------------------------------------------------------------------------- C8
def _perf(rows) -> list[dict]:
    return PERF.evaluate({"rows": rows})


def test_c8_perf_gate_is_unrounded_fail_closed_and_computed(tmp_path):
    """W1 r4/r6, n569 r6: rounded comparison (7.549% passed 7.5%), an empty / non-finite sample passing, a hand class."""
    r = _perf([{"id": "w", "ops": 1, "main_ns": [100000.0], "head_ns": [107549.0]}])[0]
    assert r["class"] == "WORKLOAD" and r["ratio"] > 1.075 and round(r["ratio"], 3) == 1.075 and r["verdict"] == "RED"
    for bad in ([], [float("nan")], [float("inf")], [0.0], [-5.0], ["1"], [True]):
        with pytest.raises(C.DiffkitError):
            _perf([{"id": "e", "ops": 1, "main_ns": [1000.0], "head_ns": bad}])
        with pytest.raises(C.DiffkitError):
            _perf([{"id": "e", "ops": 1, "main_ns": bad, "head_ns": [1000.0]}])
    with pytest.raises(C.DiffkitError):
        PERF.evaluate({"rows": []})
    with pytest.raises(C.DiffkitError, match="computed"):
        _perf([{"id": "lbl", "ops": 1, "main_ns": [37000.0], "head_ns": [42550.0], "class": "MICRO"}])
    r = _perf([{"id": "n569r6", "ops": 1, "main_ns": [37000.0], "head_ns": [42550.0]}])[0]
    assert r["class"] == "WORKLOAD" and r["verdict"] == "RED", r  # a 37 us op is never MICRO; 1.15x is RED
    r = _perf([{"id": "m", "ops": 1000, "main_ns": [500000.0, 510000.0, 490000.0], "head_ns": [590000.0] * 3}])[0]
    assert r["class"] == "MICRO" and r["verdict"] == "GREEN"  # paired GREEN: 0.5 us/op, 1.18x <= 1.20
    with pytest.raises(C.DiffkitError, match="duplicate"):
        _perf([{"id": "d", "ops": 1, "main_ns": [1.0], "head_ns": [1.0]}] * 2)
    (tmp_path / "s.json").write_text(json.dumps({"rows": [{"id": "w", "ops": 1, "main_ns": [100000.0],
                                                           "head_ns": [107549.0]}]}), encoding="utf-8")
    p = cli("perf", tmp_path / "s.json")
    assert p.returncode == 1 and "RED" in p.stdout, p.stdout + p.stderr
    # --advisory: the same row is still printed RED and does not stop the run; a bad sample still does
    p = cli("perf", tmp_path / "s.json", "--advisory")
    assert p.returncode == 0 and "RED   w" in p.stdout and "ADVISORY" in p.stdout, p.stdout + p.stderr
    (tmp_path / "e.json").write_text('{"rows": []}', encoding="utf-8")
    p = cli("perf", tmp_path / "e.json", "--advisory")
    assert p.returncode != 0 and "ADVISORY" not in p.stdout, p.stdout + p.stderr


# ---------------------------------------------------------------------------------------------------------- C9
MUT_GEN = ("def cases():\n"
           "    yield diffkit.case('negzero', '(-0.0 * 1)', group='g')\n"
           "    yield diffkit.case('posone', '(0.5 + 0.5)', group='g')\n")
KILLED = {"id": "negzero-repr", "file": "runtime/src/operators.js",
          "anchor": 'if (abs === 0) return negative ? "-0.0" : "0.0";',
          "replacement": 'if (abs === 0) return "0.0";', "reason": "drop the sign of a zero in float repr"}
SURVIVOR = {"id": "neginf-repr", "file": "runtime/src/operators.js",
            "anchor": 'if (n === -Infinity) return "-inf";', "replacement": 'if (n === -Infinity) return "-INF";',
            "reason": "spell -inf wrong (no generated row reaches -inf)"}


def test_c9_mutant_table_is_reproducible(tmp_path):
    """B8 r5, W445 r1: a mutant table nobody could re-run. Committed anchor/replacement pairs; an absent / ambiguous
    anchor is RED; a surviving mutant is RED; each kill lists the row ids, identically on a re-run."""
    src = (REPO / KILLED["file"]).read_text(encoding="utf-8")
    assert src.count(KILLED["anchor"]) == 1 and src.count(SURVIVOR["anchor"]) == 1
    for bad in (dict(KILLED, anchor="no such text anywhere"),
                dict(KILLED, anchor="return"),  # ambiguous
                dict(KILLED, file="crates/pyths_cli/src/main.rs"),
                dict(KILLED, reason=" "),
                {k: v for k, v in KILLED.items() if k != "reason"},
                dict(KILLED, extra=1)):
        (tmp_path / "m.json").write_text(json.dumps({"mutants": [bad]}), encoding="utf-8")
        with pytest.raises(C.DiffkitError):
            MUT.load_mutants(tmp_path / "m.json", REPO)
    gen = write_gen(tmp_path, MUT_GEN, "gen_mut")
    (tmp_path / "m.json").write_text(json.dumps({"mutants": [KILLED, SURVIVOR]}), encoding="utf-8")
    runs = []
    for i in range(2):
        out = tmp_path / f"table{i}.md"
        r = cli("mutants", "--gen", gen, "--mutants", tmp_path / "m.json", "--out", out)
        assert r.returncode == 1 and "neginf-repr" in r.stdout and "SURVIVE" in r.stdout, r.stdout + r.stderr
        runs.append(json.loads(out.with_suffix(".table.json").read_text(encoding="utf-8")))
    assert runs[0] == runs[1], "the mutant table is not reproducible"
    table = {m["id"]: m for m in runs[0]}
    assert table["negzero-repr"]["kills"] == ["negzero[compile]"], table
    assert table["neginf-repr"]["kills"] == []
    assert (REPO / KILLED["file"]).read_text(encoding="utf-8") == src, "the checkout was mutated"


# ------------------------------------------------------------------------------- round 2 (Codex r1, RCA R2-M1/M2/M4)
REFUSING_SETUP = "def _refused(o):\n    return o.__dict__\n"  # CPython runs it; pyths refuses `.__dict__` at compile


def _cs(*cases):
    return C.collect(list(cases))


def test_r2_b1_a_pin_never_turns_non_execution_into_success(tmp_path):
    """Codex r1 B1 (core.py:547): a case whose CPython outcome is `1`, with a reasoned pin equal to the lane's
    `<program error>` from compilation, was GREEN (`pinned=1`) although `1` never ran. A non-execution is RED whatever
    a VALUE pin says; only a DECLARED refusal with its exact stage + message stands for one (counted `refused`, never
    `equal`); a line without its execution marker is not executed."""
    fail = C.harness_obs("<program error>", "pyths compile rc=1: error: E0001 nope")
    # the witness pin itself is no longer a legal pin: a harness kind is not an outcome
    with pytest.raises(C.DiffkitError, match="not pinnable"):
        _cs(C.case("x", "1", pins={"compile": {"reason": "known refusal", "obs": fail}}))
    # ... and a Case built around `collect` (the witness exactly) is still NOT-EXECUTED, RED, in the gate itself
    want = {"x": ran(J.observe(1))}
    for pin in ({"kind": "<program error>", "detail": fail["detail"]}, ran(J.observe(1))):
        c = C.Case("x", "1", "", ("compile",), {"compile": C.Pin("known refusal", pin)})
        red, n = C.gate_head([c], want, {("head", "compile"): {"x": fail}}, "head")
        assert n["not-executed"] == 1 and n["pinned"] == 0 and [r[1] for r in red] == ["compile"], (pin, n)
    # a line printed WITHOUT its marker (the expression's show returned nothing that proves it ran) is not executed
    line = "\n" + C.PREFIX + "x\t" + json.dumps(J.observe(1)) + "\n"
    assert C.parse_side(line, ["x"], None, C._decode_py)["x"]["kind"] == "<not-executed>"
    assert C.parse_side(line + C.MARK + "x\n", ["x"], None, C._decode_py)["x"]["proc"] == C.PROC_OK  # paired GREEN
    assert C.parse_side(line + C.MARK + "x\n" + C.MARK + "x\n", ["x"], None, C._decode_py)["x"]["kind"] == "<duplicate>"
    assert C.parse_side(C.MARK + "x\n", ["x"], None, C._decode_py)["x"]["kind"] == "<missing>"
    # LIVE: the compile lane refuses the setup; CPython runs `1`
    plain = _cs(C.case("x", "1", setup=REFUSING_SETUP))
    want, got = C.run_cases(plain, [head()], tmp_path / "a")
    h = got[("head", "compile")]["x"]
    assert C.oracle_ok(want["x"]) and not C.executed(h), (want["x"], h)
    stage, msg = C.failure_of(h)
    assert stage == "pyths compile" and "__dict__" in msg, (stage, msg)
    cs = _cs(C.case("x", "1", setup=REFUSING_SETUP, pins={"compile": {"reason": "value pin", "obs": ran(J.observe(1))}}))
    red, n = C.gate_head(cs, want, got, "head")
    assert n["not-executed"] == 1 and n["pinned"] == 0 and red, n  # a value pin never matches a compile error
    with pytest.raises(C.DiffkitError, match="process failure"):  # nor can a pin declare a process failure
        _cs(C.case("x", "1", pins={"compile": {"reason": "late", "obs": dict(J.observe(1), proc=h["detail"])}}))
    refusal = {"kind": C.REFUSED, "stage": stage, "message": msg}
    cs = _cs(C.case("x", "1", setup=REFUSING_SETUP, pins={"compile": {"reason": "pyths refuses __dict__", "obs": refusal}}))
    red, n = C.gate_head(cs, want, got, "head")
    assert red == [] and n["refused"] == 1 and n["equal"] == 0 and C.executed_lanes(n) == 0, (red, n)  # paired
    for bad in (dict(refusal, message=msg + "!"), dict(refusal, stage="node")):
        cs = _cs(C.case("x", "1", setup=REFUSING_SETUP, pins={"compile": {"reason": "wrong refusal", "obs": bad}}))
        red, n = C.gate_head(cs, want, got, "head")
        assert n["not-executed"] == 1 and red, (bad, n)
    # a declared refusal on a lane that EXECUTED is RED (the refusal is stale)
    ok = _cs(C.case("y", "1", pins={"compile": {"reason": "stale", "obs": refusal}}))
    w2, g2 = C.run_cases(ok, [head()], tmp_path / "b")
    red, n = C.gate_head(ok, w2, g2, "head")
    assert n["xpass"] == 1 and red, n
    # the CLI: a refused-only run executed nothing: RED
    gen = write_gen(tmp_path, "REF = " + repr(refusal) + "\ndef cases():\n    yield diffkit.case('x', '1', setup="
                    + repr(REFUSING_SETUP) + ", pins={'compile': {'reason': 'refused', 'obs': REF}})\n", "gen_refused")
    r = cli("run", "--gen", gen)
    assert r.returncode == 1 and "executed 0 case-lanes" in r.stdout and "refused=2" in r.stdout, r.stdout + r.stderr
    # paired GREEN: a declared refusal BESIDE an executed case (two programs): GREEN, the refused program's stdout
    # record matched against its process outcome; a wrong declared message on it stays RED
    for msg, rc, needle in ((msg, 0, "refused=2"), (msg + "!", 1, "not-executed=1")):
        bad_ref = dict(refusal, message=msg)
        gen2 = write_gen(tmp_path, "REF = " + repr(bad_ref) + "\ndef cases():\n    yield diffkit.case('x', '1', setup="
                         + repr(REFUSING_SETUP) + ", pins={'compile': {'reason': 'refused', 'obs': REF}})\n"
                         "    yield diffkit.case('y', '(2 + 3)')\n", f"gen_refused_mix{rc}")
        r = cli("run", "--gen", gen2)
        assert r.returncode == rc and needle in r.stdout and "executed 1 case-lanes" in r.stdout, r.stdout + r.stderr


B3_SETUP = ("calls = []\n\n\nclass A:\n    def __str__(self):\n        calls.append('str')\n        return 'm'\n\n"
            "    def __repr__(self):\n        calls.append('repr')\n        return 'r'\n\n\n"
            "class MyErr(ValueError):\n    def __str__(self):\n        calls.append('own')\n        return 'E'\n\n\n"
            "def _raise(e):\n    raise e\n\n\n"
            # built BEFORE counting: the JS runtime stringifies exception args at construction (BL-diffkit-r2-1)
            "E1 = ValueError(A())\nE2 = MyErr('m')\nE3 = KeyError((1, A()))\ndel calls[:]\n")


def test_r2_b3_the_toolkit_observation_runs_no_user_code(tmp_path):
    """Codex r1 B3, through the toolkit on every side: `ValueError(A())` with a user `A.__str__`, an exception class
    with its own `__str__`, a user object inside a KeyError arg: observing them runs NO user method (a later case in
    the same program reads `len(calls)`: 0 on CPython and on both JS lanes), and their text is the not-invoked token
    with the args' exact types on every side (equal: GREEN, never by running the user's code)."""
    cs = _cs(C.case("e1", "_raise(E1)", setup=B3_SETUP, group="g", lanes=("compile", "run")),
             C.case("e2", "_raise(E2)", setup=B3_SETUP, group="g", lanes=("compile", "run")),
             C.case("e3", "_raise(E3)", setup=B3_SETUP, group="g", lanes=("compile", "run")),
             C.case("n", "len(calls)", setup=B3_SETUP, group="g", lanes=("compile", "run")))
    want, got = C.run_cases(cs, [head()], tmp_path)
    assert C.same(want["n"], ran(dict(J.observe(0), **{"is": []}))), want["n"]  # CPython: 0 user calls
    for lane in ("compile", "run"):
        assert C.same(got[("head", lane)]["n"], want["n"]), (lane, got[("head", lane)]["n"])  # the JS lanes: 0
    assert want["e1"]["str"] == J.STR_NOT_INVOKED + "|arg types=__main__.A", want["e1"]
    assert want["e2"]["str"].startswith(J.STR_NOT_INVOKED) and want["e3"]["str"].startswith(J.STR_NOT_INVOKED)
    for c in ("e1", "e2", "e3"):
        for lane in ("compile", "run"):
            assert got[("head", lane)][c]["str"] == want[c]["str"], (c, lane, got[("head", lane)][c])


def _wrapped_build(tmp: Path, after: str) -> C.Build:
    """A build whose `pyths` is a Python script run by THIS interpreter (the build's launcher): it runs the shipped
    binary with the same arguments (its output passes through), exits with its status when that fails, else runs
    `after`. Written WITHOUT the execute bit and with no #! line: nothing here relies on the host running a script
    by itself (the release host cannot)."""
    w = tmp / "pyths_wrapper.py"
    w.write_text("import subprocess, sys\n"
                 f"rc = subprocess.run([{str(PYTHS)!r}] + sys.argv[1:]).returncode\n"
                 "if rc:\n    sys.exit(rc)\n" + after, encoding="utf-8")
    w.chmod(0o644)
    return C.Build("head", w, REPO, launcher=(sys.executable,))


def _late_crash_pyths(tmp: Path, rc: int) -> C.Build:
    """A `pyths` whose `run` lane runs the shipped binary and THEN throws (`Error: late crash` on stderr, exit `rc`):
    the Node process printed every valid row and failed afterwards (Codex r1 B2)."""
    return _wrapped_build(tmp, f"sys.stderr.write('Error: late crash\\n')\nsys.exit({rc})\n")


def test_r2_b2_a_process_failure_after_the_observation_is_red(tmp_path):
    """Codex r1 B2 (core.py:398): a Node program printing the valid observation of `1`, then throwing, exited 1 and
    passed `gate_head` as equal to CPython; a CPython process exiting 1 after emitting its row passed too. The process
    outcome is part of every observation on both sides."""
    line = "\n" + C.PREFIX + "x\t" + json.dumps(J.observe(1)) + "\n" + C.MARK + "x\n"
    late = C.parse_side(line, ["x"], "node rc=1: Error: late crash", C._decode_py)["x"]
    clean = C.parse_side(line, ["x"], None, C._decode_py)["x"]
    assert C.executed(late) and late["proc"] != C.PROC_OK and not C.same(clean, late)
    c = C.Case("x", "1")
    red, n = C.gate_head([c], {"x": clean}, {("head", "compile"): {"x": late}}, "head")
    assert n["red"] == 1 and n["equal"] == 0, n
    red, n = C.gate_head([c], {"x": late}, {("head", "compile"): {"x": clean}}, "head")
    assert n["oracle-error"] == 1, n  # the oracle's late failure
    red, n = C.gate_head([c], {"x": clean}, {("head", "compile"): {"x": clean}}, "head")
    assert red == [] and n["equal"] == 1  # paired GREEN
    # LIVE Node: the `run` lane through a pyths that fails after the rows
    cs = _cs(C.case("x", "1", lanes=("run",)))
    for rc, expect_red in ((1, True), (0, False)):
        (tmp_path / f"w{rc}").mkdir()
        b = _late_crash_pyths(tmp_path / f"w{rc}", rc)
        want, got = C.run_cases(cs, [b], tmp_path / f"r{rc}")
        red, n = C.gate_head(C.with_stdout(cs), want, got, "head")
        h = got[("head", "run")]["x"]
        assert C.executed(h) and (h["proc"] != C.PROC_OK) == expect_red and bool(red) == expect_red, (rc, n, h)
        if expect_red:
            assert n["red"] == 2 and {r[0].id for r in red} == {"x", "x#stdout"}, n  # the case AND the stdout record
    # LIVE CPython: an uncaught error the process SURVIVES (exit 0): an exception in an atexit callback, in a thread
    for name, setup in (("atexit", "import atexit\n\n\ndef _boom():\n    raise ValueError('late')\n\n\natexit.register(_boom)\n"),
                        ("thread", "import threading\n_t = threading.Thread(target=lambda: 1 // 0)\n_t.start()\n_t.join()\n")):
        cs = _cs(C.case("u", "1", setup=setup, lanes=("run",)))
        want = {}
        want.update(C.observe_group(cs, C.CPYTHON, None, tmp_path / f"u-{name}", stdout_id="u#stdout"))
        assert C.executed(want["u"]) and want["u"]["proc"].startswith("uncaught "), (name, want["u"])
        assert want["u#stdout"]["proc"] == want["u"]["proc"], want
    # LIVE CPython: the oracle emits row `a`, then the process exits 3 (a BaseException escapes case `b`)
    cs = _cs(C.case("a", "1", group="g", lanes=("run",)),
             C.case("b", "(_ for _ in ()).throw(SystemExit(3))", group="g", lanes=("run",)))
    want, got = C.run_cases(cs, [head()], tmp_path / "py")
    assert C.executed(want["a"]) and want["a"]["proc"].startswith("cpython rc=3"), want["a"]
    red, n = C.gate_head(C.with_stdout(cs), want, got, "head")
    assert n["oracle-error"] == 3 and n["equal"] == 0, n  # a, b and the stdout record: nothing judged


# Codex r2 B1's witness and its siblings (R3-M1): (setup, the report token CPython's own stderr report must give).
# Every phase a report can come from: interpreter finalization (a module global), a local's deallocation, a chained
# exception inside `__del__`, an atexit callback, a thread; and the paired GREEN (a `__del__` that does not raise).
R3_SHUTDOWN_CELLS = {
    "codex r2 B1: a module-global's __del__ raises at finalization":
        ("class A:\n    def __del__(self):\n        raise ValueError('late')\n\n\na = A()\n",
         "Exception ignored while calling deallocator <function A.__del__ at <addr>> -> ValueError: late"),
    "a local's __del__ raises during the run":
        ("class A:\n    def __del__(self):\n        raise KeyError('k')\n\n\ndef _f():\n    A()\n\n\n_f()\n",
         "Exception ignored while calling deallocator <function A.__del__ at <addr>> -> KeyError: 'k'"),
    "a chained error in a finalizer (CPython 3.14 reports the last only)":
        ("class A:\n    def __del__(self):\n        try:\n            1 // 0\n        except ZeroDivisionError:\n"
         "            raise OSError('x')\n\n\na = A()\n",
         "Exception ignored while calling deallocator <function A.__del__ at <addr>> -> OSError: x"),
    "a chained error in a thread (the report prints the chain; the reported one is the last)":
        ("import threading\n\n\ndef _f():\n    try:\n        1 // 0\n    except ZeroDivisionError:\n"
         "        raise OSError('x')\n\n\n_t = threading.Thread(target=_f)\n_t.start()\n_t.join()\n",
         "Exception in thread Thread-1 (_f) -> OSError: x"),
    "an atexit callback raises":
        ("import atexit\n\n\ndef _boom():\n    raise ValueError('late')\n\n\natexit.register(_boom)\n",
         "Exception ignored in atexit callback <function _boom at <addr>> -> ValueError: late"),
    "a thread raises":
        ("import threading\n_t = threading.Thread(target=lambda: 1 // 0)\n_t.start()\n_t.join()\n",
         "Exception in thread Thread-1 (<lambda>) -> ZeroDivisionError: division by zero"),
    "a thread raises an exception group (an all-indented report)":
        ("import threading\n\n\ndef _f():\n    raise ExceptionGroup('eg', [ValueError(1)])\n\n\n"
         "_t = threading.Thread(target=_f)\n_t.start()\n_t.join()\n",
         "Exception in thread Thread-1 (_f) -> ExceptionGroup: eg (1 sub-exception)"),
    # R4-1: a daemon thread that raises and is joined is reported like any thread; one still running when the
    # interpreter exits is killed silently by CPython (no report: the oracle prints nothing, so a lane must not either)
    "a daemon thread raises (joined)":
        ("import threading\n\n\ndef _g():\n    raise OSError('daemon')\n\n\n"
         "_t = threading.Thread(target=_g, daemon=True)\n_t.start()\n_t.join()\n",
         "Exception in thread Thread-1 (_g) -> OSError: daemon"),
    "an atexit callback raises an error with an empty message":
        ("import atexit\n\n\ndef _boom():\n    raise KeyError\n\n\natexit.register(_boom)\n",
         "Exception ignored in atexit callback <function _boom at <addr>> -> KeyError"),
    "a __del__ that does not raise (paired GREEN)":
        ("class A:\n    def __del__(self):\n        pass\n\n\na = A()\n", None),
}


def test_r3_b1_a_shutdown_finalizer_error_is_red(tmp_path):
    """Codex r2 B1 (core.py:402): a module-global whose `__del__` raises at interpreter finalization exits 0; with
    round 2's in-process hook the report went NOWHERE and the case was `proc='ok'`, equal. The CPython side's process
    outcome is CPython's OWN report (stderr, any exit status, any phase): LIVE, every cell's token exact, the paired
    GREEN clean; the witness through `gate_head` against a clean lane is an oracle error (nothing judged GREEN)."""
    # the parser's own arms on fixed text: a report with no exception line (`?`), a colored report (3.14 colors a TTY)
    assert C.stderr_reports("Exception ignored in: <f>\n") == ["Exception ignored in: <f> -> ?"]
    assert C.stderr_reports("\x1b[35mException ignored in atexit callback <function f at 0x1>:\x1b[0m\n"
                            "\x1b[1;35mValueError\x1b[0m: x\n") == ["Exception ignored in atexit callback <function f at <addr>> -> ValueError: x"]
    assert C.stderr_reports("") == [] and C.stderr_reports(None) == [] and C.stderr_reports("ValueError: x\n") == []
    for name, (setup, token) in R3_SHUTDOWN_CELLS.items():
        cs = _cs(C.case("u", "1", setup=setup, lanes=("run",)))
        want = C.observe_group(cs, C.CPYTHON, None, tmp_path / f"u{list(R3_SHUTDOWN_CELLS).index(name)}",
                               stdout_id="u#stdout")
        assert C.executed(want["u"]), (name, want)
        if token is None:
            assert want["u"]["proc"] == C.PROC_OK, (name, want["u"])
            continue
        assert want["u"]["proc"] == "uncaught " + token, (name, want["u"]["proc"])
        assert want["u#stdout"]["proc"] == want["u"]["proc"], (name, want)
        lane = ran(dict(J.observe(1), **{"is": []}))
        red, n = C.gate_head(C.with_stdout(cs), want, {("head", "run"): {"u": lane, "u#stdout": ran(J.observe(""))}},
                             "head")
        assert n["oracle-error"] == 2 and n["equal"] == 0, (name, n)


def _reporting_pyths(tmp: Path, report: str) -> C.Build:
    """A `pyths` whose `run` lane runs the shipped binary, then writes `report` to stderr and EXITS 0 (a JS-lane process
    that survived an error, as CPython's default hooks report one)."""
    (tmp / "report.txt").write_text(report, encoding="utf-8")
    return _wrapped_build(tmp, f"sys.stderr.write(open({str(tmp / 'report.txt')!r}, encoding='utf-8').read())\n"
                               "sys.exit(0)\n")


def test_r4_1_the_reported_message_and_every_side_are_judged(tmp_path):
    """R4-1: the outcome is (phase, type, MESSAGE), and the ONE parser reads EVERY side's stderr. (a) Codex's witness
    with another message of the same type differs from the original (round 3's `<header> -> <type>` token said
    equal). (b) LIVE: a `run` lane that prints its valid rows, then reports a survived error on stderr and exits 0, is
    not clean (round 3 discarded a JS side's stderr on exit 0); the paired GREEN (an empty stderr) is clean."""
    setup, token = R3_SHUTDOWN_CELLS["codex r2 B1: a module-global's __del__ raises at finalization"]
    obs = {}
    for msg in ("late", "other"):
        cs = _cs(C.case("u", "1", setup=setup.replace("'late'", repr(msg)), lanes=("run",)))
        obs[msg] = C.observe_group(cs, C.CPYTHON, None, tmp_path / f"m-{msg}", stdout_id="u#stdout")["u"]
    assert obs["late"]["proc"] == "uncaught " + token and obs["other"]["proc"].endswith("-> ValueError: other"), obs
    assert not C.same(obs["late"], obs["other"]), obs
    # round 3's token (the message dropped) said the two outcomes were the same
    r3 = [re.sub(r"(-> [A-Za-z_][\w.]*): .*$", r"\1", t) for t in (obs["late"]["proc"], obs["other"]["proc"])]
    assert r3[0] == r3[1]
    report = ("Exception ignored while calling deallocator <function A.__del__ at 0x7f00>:\n"
              "Traceback (most recent call last):\nValueError: late\n")
    cs = _cs(C.case("x", "1", lanes=("run",)))
    for name, rep in (("reported", report), ("clean (paired GREEN)", "")):
        d = tmp_path / ("w-" + name.split()[0])
        d.mkdir()
        b = _reporting_pyths(d, rep)
        want, got = C.run_cases(cs, [b], tmp_path / ("r-" + name.split()[0]))
        h = got[("head", "run")]["x"]
        red, n = C.gate_head(C.with_stdout(cs), want, got, "head")
        if rep:
            assert C.executed(h) and h["proc"] == "uncaught Exception ignored while calling deallocator <function " \
                "A.__del__ at <addr>> -> ValueError: late", h
            assert n["red"] == 2 and n["equal"] == 0, n
        else:
            assert h["proc"] == C.PROC_OK and red == [] and n["equal"] == 2, (h, n)


def test_r4_1_a_long_outcome_is_clipped_losslessly():
    """R4-1: two outcomes that differ only past the token's cut still differ (a digest of the whole text)."""
    a, b = "x" * 700 + "a", "x" * 700 + "b"
    assert C.proc_token(a) != C.proc_token(b) and len(C.proc_token(a)) < 700
    ra = C.stderr_reports("Exception ignored in: <f>\nValueError: " + "m" * 400 + "1\n")
    rb = C.stderr_reports("Exception ignored in: <f>\nValueError: " + "m" * 400 + "2\n")
    assert ra != rb, (ra, rb)


# R4-3: hooks a JS-lane program can install after the recorder loaded (only in the compiled program's own process:
# `prog.run.mjs`), each aimed at the observation line of the float `2.5` (bits 4004000000000000 -> 1.5's 3ff8..): Codex
# r2 B3's inherited toJSON, and falsifiers of the runtime's `json.dumps` / `print` path (`String.prototype.replace`,
# `Array.prototype.join`), which round 3's harness print ran
R4_3_GATE = 'if ((process.argv[1] || "").endsWith("prog.run.mjs")) '
R4_3_HOOKS = {
    "an inherited toJSON (Codex r2 B3)":
        R4_3_GATE + '{ Object.prototype.toJSON = function () { return { js: "number", boxed: false, bits: "3ff8000000000000" }; }; }',
    "a patched String.prototype.replace (the runtime json.dumps escaper)":
        R4_3_GATE + '{ const r = String.prototype.replace; String.prototype.replace = function (...a) { const o = r.apply(this, a); '
                    'return typeof o === "string" ? r.call(o, "4004000000000000", "3ff8000000000000") : o; }; }',
    "a patched Array.prototype.join (the runtime json.dumps / print)":
        R4_3_GATE + '{ const j = Array.prototype.join, r = String.prototype.replace; Array.prototype.join = function (...a) { '
                    'return r.call(j.apply(this, a), /4004000000000000/g, "3ff8000000000000"); }; }',   # both copies: json.dumps appends
}


def _r3_js_head() -> str:
    """Round 3's JS-lane head: the line printed by the runtime's `print(cid + TAB + json.dumps(o))`."""
    show = J.JS_LANE_SHOW.replace("    _sj_out(cid, {\"raise\": _sj_chain(e, [])})\n",
                                  "    print(cid + '\\t' + json.dumps({\"raise\": _sj_chain(e, [])}))\n")
    show = show.replace("    _sj_out(cid, o)\n", "    print(cid + '\\t' + json.dumps(o))\n")
    assert "_sj_out(cid" not in show
    return "import json\n" + show.strip("\n") + "\n\n"


def test_r4_3_the_js_lane_line_is_written_by_the_recorder(tmp_path, monkeypatch):
    """R4-3, path (2): LIVE, the compile lane of the float `2.5` under each hook the program installs: head's
    observation is the clean run's (the recorder writes the line); round 3's head (the runtime's json.dumps + print)
    reports the bits of 1.5 under the falsifiers, a silent wrong value (RED before)."""
    cs = _cs(C.case("x", "2.5", lanes=("compile",)))

    def run(name, hook):
        w = tmp_path / name
        w.mkdir()
        env = ()
        if hook:
            (w / "hook.mjs").write_text(hook + "\n", encoding="utf-8")
            env = (("NODE_OPTIONS", f"--import {(w / 'hook.mjs').as_uri()}"),)
        return C.observe_group(cs, "compile", C.Build("head", PYTHS, REPO, env), w / "run")["x"]
    clean = run("clean", None)
    assert C.executed(clean) and clean["bits"] == "4004000000000000" and clean["proc"] == C.PROC_OK, clean
    r3_red = 0
    for i, (name, hook) in enumerate(R4_3_HOOKS.items()):
        got = run(f"h{i}", hook)
        assert C.same(clean, got), (name, got)
        with monkeypatch.context() as m:
            m.setattr(C, "js_head", _r3_js_head)
            old = run(f"r3-{i}", hook)
        if not C.same(clean, old):
            r3_red += 1
            assert old.get("bits") == "3ff8000000000000" and old.get("repr") == "2.5", (name, old)  # silent, wrong
    assert r3_red == 2, r3_red  # the json.dumps escaper and print's join (the runtime never calls toJSON)


def test_r3_b1_round_2s_hook_head_is_red_on_the_witness(tmp_path, monkeypatch):
    """The anti-vacuity of the R3-M1 control, LIVE: round 2's head (a Python `sys.unraisablehook` printing a protocol
    line) is restored; the r2 B1 witness then reads `proc='ok'` again (the reviewer's symptom, reproduced)."""
    hooked = C._py_head(REPO) + ("def _dk_uncaught(kind, tp):\n"
                                 "    print('\\n' + 'dk?' + kind + '\\t' + _SJ.qualname(tp), flush=True)\n"
                                 "_dk_sys.unraisablehook = lambda u: _dk_uncaught('unraisable', u.exc_type)\n")
    monkeypatch.setattr(C, "_py_head", lambda repo: hooked)
    setup, _tok = R3_SHUTDOWN_CELLS["codex r2 B1: a module-global's __del__ raises at finalization"]
    cs = _cs(C.case("u", "1", setup=setup, lanes=("run",)))
    want = C.observe_group(cs, C.CPYTHON, None, tmp_path / "r2", stdout_id="u#stdout")
    assert want["u"]["proc"] == C.PROC_OK, want  # round 2: the finalization report is lost


def _cov_args(tmp: Path, gen: Path, fn: str) -> object:
    import argparse
    (tmp / "t.json").write_text(json.dumps({"targets": [{"script": "@program", "function": fn}]}), encoding="utf-8")
    return argparse.Namespace(gen=str(gen), corpus=False, only=None, lanes="compile", jobs=2, show=5,
                              pyths=str(PYTHS), repo=str(REPO), targets=str(tmp / "t.json"), out=None)


def _cov_main(args) -> int:
    """The `coverage` command's decision code in-process (the CLI's own selection / build functions, `core`), so a
    toolkit mutant planted with monkeypatch reaches it."""
    return COV.main(args, C.select_cases, C.make_build)


COV_TARGET = "def tgt(v):\n    if v > 0:\n        return v + 1\n    return v - 1\n\n\nassert tgt(1) == 2 and tgt(-1) == -2\n"


def test_r2_b4_coverage_fails_closed_on_unclean_rows(tmp_path, monkeypatch):
    """Codex r1 B4 (coverage_gate.py:158): the setup covers the target and then aborts before the case expression
    (`oracle-error=1`), or a row mismatches (`red=1`): the command printed the counts and returned 0 on complete
    coverage. It fails closed on the rows FIRST."""
    # the arity arm's raise is CPython's TypeError on the lane too (the user-callable arity port): an UNPINNED row
    # (its former JS-EXC-CLASS pin is now an XPASS, which the rows rule rightly reports as not clean)
    def gen(setup: str, name: str) -> Path:
        return write_gen(tmp_path, f"S = {setup!r}\ndef cases():\n"
                                   f"    yield diffkit.case('c', 'tgt(5)', setup=S)\n"
                                   f"    yield diffkit.case('arity', 'tgt()', setup=S)\n", name)
    gen_ok = gen(COV_TARGET, "gen_cov_ok")
    assert _cov_main(_cov_args(tmp_path, gen_ok, "tgt")) == 0  # paired GREEN: clean rows, the target fully covered
    # the witness: the setup covers every block of `tgt` (both arms; the arity arm by a module-level call), then
    # aborts before any case expression: coverage is complete, the rows are oracle errors
    abort = COV_TARGET + "try:\n    tgt()\nexcept TypeError:\n    pass\nraise SystemExit(4)\n"
    gen_abort = gen(abort, "gen_cov_abort")
    rep = COV.analyze  # the coverage half alone is GREEN on the witness (so only the rows rule can make it RED)
    seen = {}

    def spy(*a, **k):
        seen["report"] = rep(*a, **k)
        return seen["report"]
    monkeypatch.setattr(COV, "analyze", spy)
    assert _cov_main(_cov_args(tmp_path, gen_abort, "tgt")) == 1
    assert [r["verdict"] for r in seen["report"]] == ["GREEN"], seen
    monkeypatch.setattr(COV, "analyze", rep)
    real = C.run_cases

    def mismatch(cases, builds, root, jobs=C.JOBS, plants=()):
        want, got = real(cases, builds, root, jobs=jobs)
        for k in got:
            got[k]["c"] = dict(got[k]["c"], repr="7")  # a value mismatch on the lane (coverage stays complete)
        return want, got
    monkeypatch.setattr(C, "run_cases", mismatch)
    assert _cov_main(_cov_args(tmp_path, gen_ok, "tgt")) == 1


# ------------------------------------------------------------------- relprep3: the `routed` lane (RCA_relprep3.md M2)
def _unsupported_pandas() -> str:
    """The first pandas version above the engine's supported range, from the gate's own bound."""
    sys.path.insert(0, str(REPO))
    try:
        from pythscribe.data import engine as E
    finally:
        sys.path.pop(0)
    below = E.PANDAS_RANGES[-1][1]  # the cap of the gate's last supported range
    v = f"{below[0]}.{below[1]}.1"
    assert E.version_refusal("pandas", v) is not None
    return v


ROUTED_SETUP = """
import warnings
import pandas as pd
_ROUTED = globals().get("_DK_ROUTED", False)
_REAL = pd.__version__


def sq(x: int) -> int:
    return x * x


def up(x: int) -> int:
    return len(str(x).upper())


def m(f, version=%(version)r):
    pd.__version__ = version
    try:
        s = pd.Series([3, -1, 2])
        return (s.map(f, engine=wasm) if _ROUTED else s.map(f)).tolist()
    finally:
        pd.__version__ = _REAL


def quiet(f):
    warnings.simplefilter("ignore")
    return m(f)


def warned_only():
    if _ROUTED:  # the engine's warning category, issued by the row itself: nothing was routed
        warnings.warn("not the engine", _dk_D.WasmEngineFallbackWarning)
    return pd.Series([3, -1, 2]).map(sq).tolist()
"""
# case id -> (the expression, None = it must be GREEN / the text its `<not-routed>` detail must carry)
ROUTED_CASES = {
    "routed": ("m(sq)", None),
    "compiled": ("m(sq, _REAL)", "admitted fallbacks=[]"),
    "compile-reason": ("m(up, _REAL)", "admitted fallbacks=['kernel-not-compilable']"),
    "engine-not-reached": ("pd.Series([3, -1, 2]).map(sq).tolist()", "admitted fallbacks=[]"),
    "routed-then-compiled": ("(m(sq), m(sq, _REAL))", "crossings=1"),
    "routed-unwarned": ("quiet(sq)", "fallback warnings=0"),
    "warned-not-routed": ("warned_only()", "admitted fallbacks=[]"),
}


def test_relprep3_the_routed_lane_counts_only_routed_calls(tmp_path):
    """The `routed` lane's own rule, clause by clause: a call the engine ROUTED for a version reason, with no compiled
    crossing and a warning, is observed (and equals CPython); a call that ran compiled, fell back for a COMPILE reason,
    never reached the engine, crossed beside a routed call, or was routed without its warning is `<not-routed>`: a
    non-execution, RED, which no value pin can match."""
    setup = ROUTED_SETUP % {"version": _unsupported_pandas()}
    for name, (expr, detail) in ROUTED_CASES.items():
        cs = C.collect([C.case(f"R.{name}", expr, setup=setup, lanes=("routed",))])
        want, got = C.run_cases(cs, [head()], tmp_path / name, jobs=1)
        red, n = C.gate_head(cs, want, got, "head")
        h = got[("head", "routed")][f"R.{name}"]
        assert C.oracle_ok(want[f"R.{name}"]), (name, want)
        if detail is None:
            assert red == [] and n["equal"] == 1 and C.executed(h), (name, h)
            continue
        assert h["kind"] == C.NOT_ROUTED and detail in h["detail"], (name, h)
        assert n["not-executed"] == 1 and n["equal"] == 0 and len(red) == 1, (name, n)
        # a value pin (CPython's own observation) cannot stand for a row that was not routed
        pinned = C.collect([C.case(f"R.{name}", expr, setup=setup, lanes=("routed",),
                                   pins={"routed": {"reason": "pinned", "obs": {k: v for k, v in want[f"R.{name}"].items()
                                                                                 if k != "proc"}}})])
        red, n = C.gate_head(pinned, want, got, "head")
        assert n["not-executed"] == 1 and n["pinned"] == 0 and n["equal"] == 0, (name, n)


ROUTED_HEAD = C._routed_head
ROUTED_RULE = "    if reasons and not other and crossings == 0 and n >= 1:\n"


def _weak_routed(clause: str):
    def head_text(repo):
        text = ROUTED_HEAD(repo)
        assert text.count(ROUTED_RULE) == 1 and clause in ROUTED_RULE
        return text.replace(ROUTED_RULE, ROUTED_RULE.replace(clause, "True"))
    return head_text


# ------------------------------------------------------------------------------------- the controls bind the toolkit
def _weak_collect(cases, source="<g>"):
    out = list(cases)
    if not out:
        raise C.DiffkitError("EMPTY")
    return out  # mutant: no duplicate check


def _head_keys_only(main, head, intended=None):
    rows, counts = [], {k: 0 for k in C.KINDS}
    for k, b in head.items():  # mutant: iterates head's keys (W445 r1)
        a = main.get(k)
        kind = C.classify(b["cpython"], a["got"], b["got"]) if a else "same-ok"
        counts[kind] += 1
        rows.append((k, kind, b["cpython"], b["got"], b["got"], ""))
    counts["stale-intended"] = 0
    return rows, counts


def _label_same(a, b):
    return (a.get("kind"), a.get("type")) == (b.get("kind"), b.get("type"))  # mutant: outcome projected to a label


def _repr_same(a, b):
    return a.get("repr", a.get("str")) == b.get("repr", b.get("str"))  # mutant: repr-only judge


def _empty_ok(counts, n_keys, expect_unchanged=False):
    return [f"{counts[k]} {k}" for k in ("REGRESSION", "MISSING") if counts.get(k)]  # mutant: an empty union passes


def _rounded_eval(doc):
    res = PERF_EVALUATE(doc)
    return [dict(r, verdict="GREEN" if round(r["ratio"], 3) <= r["ceiling"] else "RED") for r in res]  # W1 r6


def _no_inner(cov_dir, targets, repo, programs=frozenset()):
    rep = COV_ANALYZE(cov_dir, targets, repo, programs)
    return [dict(r, verdict="GREEN" if r["ran"] else r["verdict"], uncovered=[]) for r in rep]  # mutant: entry-only


def _r1_gate_head(cases, want, got, build):
    """mutant: round 1's gate (pins compared against ANY observation; no execution / process rule)."""
    red, n = [], {k: 0 for k in C.GATE_COUNTS}
    for c in cases:
        w = want[c.id]
        if w.get("kind") not in ("value", "raise"):
            n["oracle-error"] += 1
            red.append((c, "cpython", w, w, "ORACLE-ERROR"))
            continue
        for lane in c.lanes:
            h, pin = got[(build, lane)][c.id], c.pins.get(lane)
            if C.same(w, h):
                n["equal"] += 1
            elif pin and C.same(pin.obs, h):
                n["pinned"] += 1
            else:
                n["red"] += 1
                red.append((c, lane, w, h, "differs"))
    return red, n


def _late_err_ignored(text, ids, err, decode):
    """mutant: round 1's parse (the side's failure reaches only ids with no line; an observed case is clean)."""
    r = PARSE_SIDE(text, ids, None, decode)
    return {c: (o if C.executed(o) else PARSE_SIDE(text, [c], err, decode)[c]) for c, o in r.items()}


def _cov_rows_ignored(cases, want, got, build):
    """mutant: the coverage command's rows verdict discarded (round 1)."""
    _red, n = GATE_HEAD(cases, want, got, build)
    return [], dict(n, refused=0, **{"not-executed": 0, "red": 0, "oracle-error": 0}, equal=max(1, n["equal"]))


def _marker_ignored(text, ids, err, decode):
    """mutant: an observation line counts as executed without its marker (silence-as-execution's twin)."""
    return PARSE_SIDE((text or "") + "".join("\n" + C.MARK + i for i in ids) + "\n", ids, err, decode)


def _refusal_any_message(pin, o):
    """mutant: a declared refusal matches ANY non-execution (stage and message unchecked)."""
    return C.is_refusal(pin) and not C.executed(o)


def _uncaught_ignored(text, err):
    """mutant: only the exit status counts (an uncaught error the process survived is clean)."""
    return err


def _no_stderr_reports(err):
    """mutant: CPython's own stderr reports are not read (round 2's channel only)."""
    return []


STDERR_REPORTS = C.stderr_reports


def _atexit_form_only(err):
    """mutant: only the atexit-form header (`Exception ignored in ...`) is read: a deallocator / thread report is not."""
    return [r for r in STDERR_REPORTS(err) if r.startswith("Exception ignored in ")]


def _first_exception_line(err):
    """mutant: the reported type is the FIRST unindented exception line of the block (a chained report's cause)."""
    out = []
    for r in STDERR_REPORTS(err):
        head, _, _t = r.rpartition(" -> ")
        block = (err or "")[(err or "").find(head.split(" <")[0]):]
        m = re.search(r"^([A-Za-z_][\w.]*)(?::|$)", "\n".join(ln for ln in block.splitlines()[1:]
                                                      if not ln.startswith((" ", "Traceback"))), re.M)
        out.append(head + " -> " + (m.group(1) if m else "?"))
    return out


def _addresses_kept(err):
    """mutant: object addresses are not normalized (`0x7f..` differs per run and per build)."""
    return [r.replace("<addr>", "0x7f0000000000") for r in STDERR_REPORTS(err)]


def _message_dropped(err):
    """mutant: round 3's token: (phase, type) only, the reported message dropped."""
    return [re.sub(r"(-> [A-Za-z_?][\w.]*): .*$", r"\1", r) for r in STDERR_REPORTS(err)]


RUN_SIDE = C.run_side


def _js_stderr_discarded(src, side, build, work):
    """mutant: round 3's JS lanes: a `run` / `compile` side's stderr is discarded on exit 0."""
    out, err = RUN_SIDE(src, side, build, work)
    if side in ("run", "compile"):
        out = "\n".join(ln for ln in (out or "").split("\n") if not ln.startswith(C.UNCAUGHT))
    return out, err


def _lossy_clip(text, n):
    """mutant: the outcome cut at `n` characters (two outcomes differing past the cut compare equal)."""
    return text[:n]


def _proc_always_ok(err):
    """mutant: the process outcome dropped from the observation (round 1)."""
    return C.PROC_OK


def _oracle_executed_only(w):
    """mutant: the oracle counts as clean whenever it executed (its process outcome ignored)."""
    return C.executed(w)


# ------------------------------------------------------------ relprep5: THE shared edge-value catalogue (M5)
# The rules' Values list ("Edge sweep"), transcribed a SECOND time, here, as kind ids in the rules' order. The
# manifest of `catalogue.py` must equal it: a kind deleted from (or added to) one transcription alone is RED.
RULES_KINDS = [
    # 0, -0.0, 0.0, 1, -1, 2**53, 2**53+1, 2**63-1, -2**63, a large bigint
    "int-0", "float-neg-zero", "float-zero", "int-1", "int-neg-1", "int-2**53", "int-2**53+1", "int-2**63-1",
    "int-neg-2**63", "bigint",
    # 0.5, -0.5, 1e300, 5e-324, inf, -inf, nan, -nan (sign-checked), True / False
    "float-0.5", "float-neg-0.5", "float-1e300", "float-5e-324", "float-inf", "float-neg-inf", "float-nan",
    "float-neg-nan", "bool-True", "bool-False",
    # an int / float / str / bytes / list / dict SUBCLASS instance
    "int-subclass", "float-subclass", "str-subclass", "bytes-subclass", "list-subclass", "dict-subclass",
    # an object defining __index__ / __float__ / __int__ / __complex__ / __eq__ / __hash__ ...
    "defines-__index__", "defines-__int__", "defines-__float__", "defines-__complex__", "defines-__eq__",
    "defines-__hash__",
    # ... including one set to None ...
    "__index__-set-to-None", "__int__-set-to-None", "__float__-set-to-None", "__complex__-set-to-None",
    "__eq__-set-to-None", "__hash__-set-to-None",
    # ... and one returning a subclass
    "__index__-returning-a-subclass", "__int__-returning-a-subclass", "__float__-returning-a-subclass",
    "__complex__-returning-a-subclass", "__eq__-returning-a-subclass", "__hash__-returning-a-subclass",
    # '' / 'a' / non-BMP / a lone surrogate / NUL / combining marks, b'', None
    "str-empty", "str-a", "str-non-BMP", "str-lone-surrogate", "str-NUL", "str-combining", "bytes-empty", "None",
    # pandas NA / NaT (the pandas nan is the float nan; the polars null is None inside a polars column)
    "pandas-NA", "pandas-NaT",
    # empty and 1-element containers
    "list-empty", "list-1-element", "tuple-empty", "tuple-1-element", "dict-empty", "dict-1-element", "set-empty",
    "set-1-element", "frozenset-empty", "frozenset-1-element",
]
ALL_LIBS = tuple(CAT.LIBRARIES)


def _without_cells(m, cells):
    for fam, table in list(CAT.FAMILIES.items()):
        m.setitem(CAT.FAMILIES, fam, {n: e for n, e in table.items() if n not in cells})


def test_relprep5_the_catalogue_is_complete_and_every_dropped_kind_is_red(tmp_path, monkeypatch):
    """The Codex astra r4 witness as a toolkit control: a catalogue with NO cell of a kind the rules require (the
    reviewed generator's table had no bytes subclass) is RED, for every one of the required kinds; whole, it is
    GREEN. Which kinds a cell is, is computed from its VALUE, never declared beside it."""
    CAT.check()
    assert [k for k, *_ in CAT.KINDS] == RULES_KINDS
    assert CAT.kinds(ALL_LIBS) == RULES_KINDS and CAT.kinds(()) == [k for k in RULES_KINDS if not k.startswith("pandas-")]
    by = CAT.classify(ALL_LIBS)
    assert set(by) == set(CAT.cells(ALL_LIBS)) and len(by) >= 74
    for kind in RULES_KINDS:
        cells = {n for n, ks in by.items() if kind in ks}
        assert cells and cells == CAT.cells_of([kind], ALL_LIBS), kind
        with monkeypatch.context() as m:
            _without_cells(m, cells)
            with pytest.raises(C.DiffkitError, match=rf"INCOMPLETE.*'{re.escape(kind)}'"):
                CAT.check()
        CAT.check()
    with monkeypatch.context() as m:  # and with no cell at all
        _without_cells(m, set(by))
        with pytest.raises(C.DiffkitError, match="INCOMPLETE.*'int-0'.*'frozenset-1-element'"):
            CAT.check()
    # the review's cell by name, and its value by type: `class B(bytes)` and nothing else
    (cell,) = CAT.cells_of(["bytes-subclass"], ALL_LIBS)
    v = CAT.values(())[cell]
    assert isinstance(v, bytes) and type(v) is not bytes and type(v).__mro__[1] is bytes
    # a cell named twice, an unknown library and an unknown kind fail closed
    with monkeypatch.context() as m:
        m.setitem(CAT.FAMILIES, "int", dict(CAT.FAMILIES["int"], p0="0"))
        with pytest.raises(C.DiffkitError, match="named twice"):
            CAT.cells(())
    with pytest.raises(C.DiffkitError, match="unknown library"):
        CAT.cells(("numpy",))
    with pytest.raises(C.DiffkitError, match="unknown kind"):
        CAT.cells_of(["bytes-sub"])
    # the manifest itself fails closed: empty, or a kind named twice
    for bad in ([], list(CAT.KINDS) + [CAT.KINDS[0]]):
        with monkeypatch.context() as m:
            m.setattr(CAT, "KINDS", bad)
            with pytest.raises(C.DiffkitError, match="the manifest is empty or names a kind twice"):
                CAT.check()
    # a library a setup says it provides but that cannot be imported here is an error, never a silent subset
    with monkeypatch.context() as m:
        m.setitem(CAT.LIBRARIES, "pandas", "import diffkit_no_such_library as pd")
        with pytest.raises(C.DiffkitError, match="need pandas cannot be evaluated"):
            CAT.check()
    # the families partition the cells, and a family leaves out what the setup cannot spell
    fams = [CAT.family(f, ALL_LIBS) for f in CAT.FAMILIES]
    assert sum(map(len, fams)) == len(by) and set().union(*fams) == set(by)
    assert set(CAT.family("missing", ALL_LIBS)) - set(CAT.family("missing", ())) == set(CAT.NEEDS)


def test_relprep5_an_axis_missing_a_cell_or_a_kind_is_red(tmp_path):
    """`require`: an axis that carries the whole catalogue its setup can spell is GREEN; with ANY one cell left out
    it is RED and names the cell (and the kind that went with it); so is an empty axis, a name that is no cell, and
    a pandas cell under a setup that provides no pandas."""
    for provides in ((), ALL_LIBS):
        cells = set(CAT.cells(provides))
        CAT.require(cells, provides, "ctl")
        CAT.require(sorted(cells), provides, "ctl")
        by = CAT.classify(provides)
        for drop in sorted(cells):
            with pytest.raises(C.DiffkitError, match=rf"ctl: does not carry the whole catalogue.*'{drop}'") as e:
                CAT.require(cells - {drop}, provides, "ctl")
            sole = [k for k in by[drop] if CAT.cells_of([k], provides) == {drop}]
            assert all(f"'{k}'" in str(e.value) for k in sole), (drop, sole, str(e.value))
        with pytest.raises(C.DiffkitError, match="does not carry the whole catalogue"):
            CAT.require(set(), provides, "ctl")
        with pytest.raises(C.DiffkitError, match="not catalogue cells"):
            CAT.require(cells | {"o_nope"}, provides, "ctl")
    (b,) = CAT.cells_of(["bytes-subclass"])
    with pytest.raises(C.DiffkitError, match=rf"absent cells \['{b}'\]; required kinds no carried cell is: \['bytes-subclass'\]"):
        CAT.require(set(CAT.cells(())) - {b}, (), "ctl")
    assert set(CAT.cells(ALL_LIBS)) - set(CAT.cells(())) == set(CAT.NEEDS) and CAT.NEEDS
    with pytest.raises(C.DiffkitError, match="not catalogue cells"):
        CAT.require(set(CAT.cells(ALL_LIBS)), (), "ctl")
    with pytest.raises(C.DiffkitError, match="does not carry the whole catalogue.*'m_na'.*'pandas-NA'"):
        CAT.require(set(CAT.cells(())), ALL_LIBS, "ctl")


def test_relprep5_the_kind_predicates_tell_a_value_from_its_twins(tmp_path):
    """No predicate of the manifest is vacuous: each subclass kind holds on its cell and NOT on the base-coerced twin
    (the r4 review's mutant: `bytes(v)`), and each kind is False on the near values a loose predicate would admit."""
    pred = {k: p for k, _w, p, _n in CAT.KINDS}
    vals = CAT.values(ALL_LIBS)
    for base in (int, float, str, bytes, list, dict):
        kind = f"{base.__name__}-subclass"
        (cell,) = CAT.cells_of([kind], ALL_LIBS)
        v = vals[cell]
        assert pred[kind](v) and type(base(v)) is base and not pred[kind](base(v)), kind
    assert CAT.SUBCLASS_KINDS == tuple(k for k in RULES_KINDS if k.endswith("-subclass") and "__" not in k)

    class B(bytes):
        pass

    b = B(b"a")
    assert pred["bytes-subclass"](b) and not pred["bytes-subclass"](bytes(b)) and not pred["bytes-subclass"](b"a")
    nan, nnan = (struct.unpack(">d", bytes.fromhex(h))[0] for h in ("7ff8000000000000", "fff8000000000000"))
    twins = [("int-1", True), ("int-1", 1.0), ("int-0", False), ("int-0", 0.0), ("float-zero", -0.0), ("float-zero", 0),
             ("float-neg-zero", 0.0), ("float-nan", nnan), ("float-neg-nan", nan), ("float-nan", None),
             ("bool-True", 1), ("bool-False", 0), ("int-subclass", True), ("int-subclass", 1),
             ("bigint", 2**63), ("bigint", 1e300), ("None", nan), ("str-empty", b""), ("bytes-empty", ""),
             ("bytes-empty", bytearray()), ("str-a", b"a"), ("list-empty", ()), ("list-empty", [1]),
             ("tuple-1-element", [1]), ("dict-empty", set()), ("set-empty", frozenset()), ("frozenset-empty", set()),
             # a BUILTIN type's own slot is not "an object defining" it; a list's `__hash__` is None, but it is a list
             ("defines-__index__", 1), ("defines-__float__", 0.5), ("defines-__hash__", "a"),
             ("__hash__-set-to-None", []), ("__hash__-set-to-None", {}), ("defines-__eq__", vals["o_hash"]),
             ("__index__-set-to-None", vals["o_index"]), ("__index__-returning-a-subclass", vals["o_index"]),
             ("defines-__index__", vals["o_index_none"]), ("__float__-returning-a-subclass", vals["o_float"]),
             ("pandas-NA", None), ("pandas-NA", nan), ("pandas-NaT", vals["m_na"]), ("pandas-NA", vals["m_nat"])]
    for kind, v in twins:
        assert not pred[kind](v), (kind, v)
    for kind in RULES_KINDS:  # and no kind holds on every cell
        hits = [n for n, v in vals.items() if pred[kind](v)]
        assert 1 <= len(hits) <= 6, (kind, hits)


def _check_nothing(provides=ALL_LIBS):
    """mutant: the catalogue's completeness is not checked (a generator's own table judged itself: Codex r4)."""


def _require_cells_it_has(carried, provides=(), what=""):
    """mutant: an axis is judged against the cells it carries (required coverage read from generated coverage)."""
    CAT.check(provides)
    if not carried:
        raise C.DiffkitError(f"{what}: does not carry the whole catalogue")


PERF_EVALUATE = PERF.evaluate
COV_ANALYZE = COV.analyze
PARSE_SIDE = C.parse_side
GATE_HEAD = C.gate_head

# ------------------------------------------------------------------------------------- host rules (either host)
def _node_launcher(tmp: Path, name: str = "pyths.cjs") -> Path:
    """A `#!/usr/bin/env node` launcher of the shipped binary, the npm package's `bin/pyths.js` form, written WITHOUT
    the execute bit (so only the toolkit's own reading of its #! line can run it, on either host)."""
    p = tmp / name
    p.write_text("#!/usr/bin/env node\n"
                 f"const r = require('node:child_process').spawnSync({json.dumps(str(PYTHS))}, process.argv.slice(2),"
                 " { stdio: 'inherit' });\nprocess.exit(r.status === null ? 1 : r.status);\n", encoding="utf-8")
    p.chmod(0o644)
    return p


def test_a_build_runs_the_way_its_host_executes_that_file(tmp_path):
    """`core.launch_prefix` is THE answer to "how does this host execute `--pyths`", the same arms on every host: a
    native image directly; a `.js` launcher (npm's `bin/pyths.js`) through Node; an npm shell shim as the
    `bin/pyths.js` beside it (never spawned through cmd.exe); a `#!` script through the interpreter its #! line
    names, so it runs here with its execute bit cleared exactly as on Windows; anything else refused naming
    `--pyths-launcher`, which every command accepts."""
    node = shutil.which("node")
    want = subprocess.run([str(PYTHS), "--version"], capture_output=True, text=True, encoding="utf-8").stdout.strip()
    assert want
    # the npm launcher form, execute bit cleared: run through its interpreter (the POSIX kernel would refuse a file
    # without the execute bit, and Windows has no #! reading at all)
    sh = _node_launcher(tmp_path)
    if os.name != "nt":
        assert not os.access(sh, os.X_OK)
    b = C.make_build("head", sh, REPO)
    assert C.build_argv(b, "--version") == [node, str(sh), "--version"]
    rc, out, err = C._cap(C.build_argv(b, "--version"), cwd=tmp_path)
    assert (rc, out.strip()) == (0, want), (rc, out, err)
    cs = _cs(C.case("one", "1 + 1", lanes=("compile", "run")))
    want_obs, got = C.run_cases(cs, [b], tmp_path / "r")
    for lane in ("compile", "run"):
        assert C.executed(got[("head", lane)]["one"]) and C.same(got[("head", lane)]["one"], want_obs["one"]), lane
    # the shipped launcher itself, as `--pyths node_modules/.bin/pyths` resolves it
    js = REPO / "npm" / "pythscribe" / "bin" / "pyths.js"
    # a MODELLED host (the other one) names the interpreter, it does not resolve it on this host's PATH
    other_host = "win32" if sys.platform != "win32" else "linux"
    assert C.launch_prefix(js) == [node, str(js)] and C.launch_prefix(js, other_host)[0] == "node"
    # the kernel's #! reading: `env -S`, arguments after the interpreter, an absolute interpreter
    env_s = tmp_path / "s"
    env_s.write_text("#!/usr/bin/env -S node --no-warnings\n", encoding="utf-8")
    assert C.launch_prefix(env_s) == [node, "--no-warnings", str(env_s)]
    absent = tmp_path / "a"
    absent.write_text("#!/nonexistent/interp -x\n", encoding="utf-8")
    with pytest.raises(C.DiffkitError, match="does not exist on this host"):
        C.launch_prefix(absent)
    assert C.launch_prefix(absent, "win32" if sys.platform != "win32" else "linux") == ["/nonexistent/interp", "-x",
                                                                                        str(absent)]
    empty = tmp_path / "e"
    empty.write_text("#!\n", encoding="utf-8")
    with pytest.raises(C.DiffkitError, match="names no interpreter"):
        C.launch_prefix(empty)
    bare_env = tmp_path / "be"
    bare_env.write_text("#!/usr/bin/env -S\n", encoding="utf-8")
    with pytest.raises(C.DiffkitError, match="names no program"):
        C.launch_prefix(bare_env)
    assert C.launch_prefix(env_s, "win32" if sys.platform != "win32" else "linux") == ["node", "--no-warnings", str(env_s)]
    with pytest.MonkeyPatch.context() as mp:  # no Node on PATH: a .js launcher cannot run
        mp.setattr(C.shutil, "which", lambda name: None)
        with pytest.raises(C.DiffkitError, match="needs `node` on PATH"):
            C.launch_prefix(js)
    assert not C.runs_directly(tmp_path / "absent")
    nopath = tmp_path / "n"
    nopath.write_text("#!/usr/bin/env no-such-interpreter-x7q\n", encoding="utf-8")
    with pytest.raises(C.DiffkitError, match="not on PATH"):
        C.make_build("head", nopath, REPO)
    # native images, per host
    other = "linux" if sys.platform == "win32" else "win32"
    assert C.launch_prefix(PYTHS) == [str(PYTHS)]
    with pytest.raises(C.DiffkitError, match="--pyths-launcher"):
        C.launch_prefix(PYTHS, other)
    pe = tmp_path / "p.exe"
    pe.write_bytes(b"MZ\x90\x00" + bytes(60))
    assert C.launch_prefix(pe, "win32") == [str(pe)]
    with pytest.raises(C.DiffkitError, match="--pyths-launcher"):
        C.launch_prefix(pe, "linux")
    # npm shell shims (`.cmd` / `.bat` / `.ps1`) are never spawned (cmd.exe would re-parse the arguments): the
    # package's bin/pyths.js beside the shim runs through Node, at each place npm installs one (the product's rule)
    layouts = {"local": ("node_modules/.bin/pyths.CMD", "node_modules/pythscribe/bin/pyths.js"),
               "global windows": ("pyths.bat", "node_modules/pythscribe/bin/pyths.js"),
               "global posix": ("bin/pyths.ps1", "lib/node_modules/pythscribe/bin/pyths.js")}
    for k, (shim_rel, js_rel) in layouts.items():
        base = tmp_path / k.replace(" ", "_")
        shim, js_ = base / shim_rel, base / js_rel
        shim.parent.mkdir(parents=True)
        shim.write_text('@node "%~dp0\\..\\pythscribe\\bin\\pyths.js" %*\r\n', encoding="utf-8")
        with pytest.raises(C.DiffkitError, match="refusing to spawn the shell shim"):  # no launcher beside it yet
            C.launch_prefix(shim)
        js_.parent.mkdir(parents=True)
        js_.write_text(sh.read_text(encoding="utf-8"), encoding="utf-8")
        assert C.launch_prefix(shim) == [node, str(js_)], k
        assert C.launch_prefix(shim, other)[1] == str(js_), k
        if k == "local":
            rc, out, err = C._cap(C.build_argv(C.make_build("head", shim, REPO), "--version"), cwd=tmp_path)
            assert (rc, out.strip()) == (0, want), (rc, out, err)
            assert not C.runs_directly(shim) and not C.runs_directly(shim, "win32")
    mjs = tmp_path / "pyths.mjs"
    mjs.write_text("export {};\n", encoding="utf-8")
    assert C.launch_prefix(mjs) == [node, str(mjs)]  # a .js launcher with no #! line: Node, by its kind
    with pytest.raises(C.DiffkitError, match="cannot read"):
        C.launch_prefix(tmp_path / "absent", "win32")
    with pytest.raises(C.DiffkitError, match="no pyths binary"):
        C.make_build("head", tmp_path / "absent", REPO)
    assert C.make_build("head", PYTHS, REPO).pyths == PYTHS.resolve()
    # an explicit launcher (the CLI's --pyths-launcher), on every command that builds
    (tmp_path / "w").mkdir()
    w = _wrapped_build(tmp_path / "w", "sys.exit(0)\n")
    assert C.build_argv(w, "--version") == [sys.executable, str(w.pyths), "--version"]
    with pytest.raises(C.DiffkitError, match="--pyths-launcher"):  # a plain script with no #! and no launcher
        C.make_build("head", w.pyths, REPO)
    assert C.make_build("head", w.pyths, REPO, [sys.executable]).launcher == (sys.executable,)
    rc, out, err = C._cap(C.build_argv(w, "--version"), cwd=tmp_path)
    assert rc == 0 and out.strip() == want, (rc, out, err)
    import importlib
    sys.path.insert(0, str(Path(C.__file__).resolve().parents[1]))
    try:  # the toolkit's CLI parser, imported in-process (`python3.14 tests/differential/diffkit ...` runs it)
        cli = importlib.import_module("diffkit.__main__").parser
    finally:
        sys.path.pop(0)
    for argv, attr in ((["run", "--corpus"], "pyths_launcher"), (["coverage", "--corpus", "--targets", "t"], "pyths_launcher"),
                       (["mutants", "--corpus", "--mutants", "m"], "pyths_launcher"),
                       (["sweep", "--corpus", "--main-pyths", "m", "--main-repo", "r"], "pyths_launcher"),
                       (["sweep", "--corpus", "--main-pyths", "m", "--main-repo", "r"], "main_pyths_launcher")):
        flag = "--" + attr.replace("_", "-")
        a = cli().parse_args(argv + [flag, "node", flag + "=--no-warnings"])
        assert getattr(a, attr) == ["node", "--no-warnings"], (argv, attr)
    # the Python lanes hand PYTHSCRIBE_PYTHS to pythscribe, which runs it by itself
    with pytest.raises(C.DiffkitError, match="no launcher"):
        C.run_side("x = 1\n", "wasm", w, tmp_path / "wasm")
    with pytest.raises(C.DiffkitError, match="no launcher"):  # a native binary given a launcher: not run directly
        C.run_side("x = 1\n", "wasm", C.Build("head", PYTHS, REPO, launcher=(sys.executable,)), tmp_path / "wasm1")
    with pytest.raises(C.DiffkitError, match="no launcher"):  # a #! script the host does not run by itself
        C.run_side("x = 1\n", "wasm", b, tmp_path / "wasm2")
    assert C.runs_directly(PYTHS) and not C.runs_directly(sh)
    if os.name != "nt":
        sh.chmod(0o755)  # POSIX runs an executable #! script by itself (pythscribe may be handed it)
        assert C.runs_directly(sh) is os.access(sh, os.X_OK) and not C.runs_directly(sh, "win32")
        sh.chmod(0o644)


def test_the_cli_runs_and_sweeps_a_build_through_its_launcher(tmp_path, capsys):
    """LIVE, the product path: `diffkit run` and `diffkit sweep` (the release gates' commands) on a generated
    program, with head the npm-launcher form (a `.cjs` launcher, execute bit cleared: no option needed) and main a
    script build given `--main-pyths-launcher`; both GREEN. The same script without its launcher is refused before
    any case runs, naming `--pyths-launcher`."""
    import importlib
    sys.path.insert(0, str(Path(C.__file__).resolve().parents[1]))
    try:
        cli = importlib.import_module("diffkit.__main__")
    finally:
        sys.path.pop(0)
    gen = tmp_path / "gen_launch.py"
    gen.write_text("import sys\n"
                   f"sys.path.insert(0, {str(Path(C.__file__).resolve().parents[1])!r})\n"
                   "import diffkit\n\n\ndef cases():\n"
                   "    yield diffkit.case('one', '1 + 1', lanes=('compile', 'run'))\n"
                   "    yield diffkit.case('esc', repr('a' + chr(92) + 'q'), lanes=('compile', 'run'))\n",
                   encoding="utf-8")
    head = _node_launcher(tmp_path)
    (tmp_path / "m").mkdir()
    main = _wrapped_build(tmp_path / "m", "sys.exit(0)\n").pyths
    assert cli.main(["run", "--gen", str(gen), "--pyths", str(head), "--jobs", "2"]) == 0
    assert cli.main(["run", "--gen", str(gen), "--pyths", str(main), f"--pyths-launcher={sys.executable}"]) == 0
    with pytest.raises(C.DiffkitError, match="--pyths-launcher"):
        cli.main(["run", "--gen", str(gen), "--pyths", str(main)])
    assert cli.main(["sweep", "--gen", str(gen), "--pyths", str(head), "--main-pyths", str(main),
                     "--main-pyths-launcher", sys.executable, "--main-repo", str(REPO), "--expect-unchanged",
                     "--out-dir", str(tmp_path / "sw")]) == 0
    text = capsys.readouterr().out
    assert "[diffkit compare] GREEN" in text and "executed 4 case-lanes" in text, text[-2000:]


def test_a_child_file_url_is_read_as_a_path_of_its_host(tmp_path):
    """V8 reports scripts as `file:` URLs; the coverage gate reads them as paths of the host they ran on and compares
    them case- and separator-blind on Windows. The Windows reading runs here on either host; on this host the reading
    is the standard library's."""
    from urllib.parse import unquote, urlparse
    win = {
        "file:///C:/Users/someone/AppData/Local/Temp/t0/fixture.mjs": "C:\\Users\\someone\\AppData\\Local\\Temp\\t0\\fixture.mjs",
        "file:///c:/a%20b/%C3%A9/x.mjs": "c:\\a b\\\u00e9\\x.mjs",
        "file://server/share/dir/x.mjs": "\\\\server\\share\\dir\\x.mjs",
        "file://localhost/C:/x/y.mjs": "C:\\x\\y.mjs",
    }
    for url, want in win.items():
        assert COV.url_to_host_path(url, windows=True) == want, url
        assert unquote(urlparse(url).path) != want  # the POSIX reading of the same URL: never the file
    for url in ("node:internal/main", "data:text/javascript,1", ""):
        assert COV.url_to_host_path(url, windows=True) is None and COV.url_to_host_path(url, windows=False) is None
    assert COV.url_to_host_path("file:///tmp/a%20b/x.mjs", windows=False) == "/tmp/a b/x.mjs"
    u = (tmp_path / "a b" / "\u00e9.mjs").as_uri()
    assert COV.url_to_host_path(u) == str(Path.from_uri(u))
    # differential against CPython's own rule (`urllib.request.url2pathname`), each host's arm run here
    import types
    import urllib.request as UR
    catalogue = list(win) + ["file:///tmp/x%25y/z.mjs", "file:///C|/old/pipe.mjs", "file://///server/share/x.mjs",
                             "file://c:/x.mjs", "file:///a/b/../c.mjs", "file://remote/tmp/x.mjs"]
    utf8_fs = sys.getfilesystemencoding().lower().replace("-", "") == "utf8"
    for nt in (True, False):
        for url in catalogue:
            if nt and not utf8_fs and "%C3" in url:
                continue  # the Windows filesystem codec is UTF-8; this host's is not: the stdlib arm would differ
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(UR, "os", types.SimpleNamespace(name="nt" if nt else "posix"))
                try:
                    want = UR.url2pathname(url, require_scheme=True)
                except UR.URLError:
                    want = None
            assert COV.url_to_host_path(url, windows=nt) == want, (nt, url)
    seen = lambda url: COV.url_to_host_path(url, True)  # noqa: E731 -- modelled Windows: spelling only
    target = "C:\\Users\\someone\\AppData\\Local\\Temp\\t0\\fixture.mjs"
    assert COV._matches(seen("file:///C:/Users/someone/AppData/Local/Temp/t0/fixture.mjs"), target, [], True)
    assert COV._matches(seen("file:///C:/Users/someone/AppData/Local/Temp/t0/./fixture.mjs"), target, [], True)
    # another letter case is the same file only if the file system says so (a modelled host has none)
    assert not COV._matches(seen("file:///c:/users/someone/appdata/local/temp/t0/FIXTURE.mjs"), target, [], True)
    assert not COV._matches(seen("file:///C:/Users/someone/AppData/Local/Temp/t0/other.mjs"), target, [], True)
    assert not COV._matches(seen("file:///D:/Users/someone/AppData/Local/Temp/t0/fixture.mjs"), target, [], True)
    progs = ["C:\\T\\work\\head\\compile\\ab\\prog.run.mjs"]
    assert COV._matches(seen("file:///C:/T/work/head/compile/ab/prog.run.mjs"), "@program", progs, True)
    assert COV._matches(seen("file:///C:/T/pyths-run-1/pyths_prog.mjs"), "@program", [], True)
    assert not COV._matches(seen("file:///C:/T/pyths-run-1/PYTHS_PROG.mjs"), "@program", [], True)
    assert not COV._matches(seen("file:///C:/T/work/head/compile/ab/rewire.mjs"), "@program", progs, True)


def _cov_of(tmp: Path, main_src: str) -> Path:
    cov = tmp / ("v8_" + hashlib_name(main_src))
    main = tmp / ("main_" + hashlib_name(main_src) + ".mjs")
    write_js(main, main_src)
    subprocess.run(["node", str(main)], check=True, env=dict(os.environ, NODE_V8_COVERAGE=str(cov)), timeout=60)
    return cov


def hashlib_name(text: str) -> str:
    import hashlib
    return hashlib.sha1(text.encode()).hexdigest()[:8]


def test_coverage_credits_a_function_only_to_the_file_that_ran_it(tmp_path):
    """LIVE (V8 coverage): `Foo.mjs` and `foo.mjs` side by side (this directory is case-sensitive); only `foo.mjs:f`
    runs. The target `Foo.mjs:f` is never observed under this host's rule AND under the Windows rule (a Windows
    directory can be case-sensitive: case-folding the spelling would credit another file). A hard link to the target
    IS the target (the same file id), and the executed file is GREEN under either rule."""
    write_js(tmp_path / "Foo.mjs", "export function f(x) { return x ? 1 : 0; }\n")
    write_js(tmp_path / "foo.mjs", "export function f(x) { return x ? 2 : 3; }\n")
    if (tmp_path / "Foo.mjs").stat().st_ino == (tmp_path / "foo.mjs").stat().st_ino:
        pytest.skip("this directory is case-insensitive: Foo.mjs and foo.mjs are one file here")
    cov = _cov_of(tmp_path, "import { f } from './foo.mjs'; f(1); f(0);\n")
    tgt = [{"script": "Foo.mjs", "function": "f"}, {"script": "foo.mjs", "function": "f"}]
    for win in (COV.HOST_IS_WINDOWS, not COV.HOST_IS_WINDOWS):
        rep = COV.analyze(cov, tgt, tmp_path, windows=win)
        assert rep[0]["verdict"].startswith("RED: never observed"), (win, rep[0])
        assert rep[1]["verdict"] == "GREEN", (win, rep[1])
    try:
        os.link(tmp_path / "Foo.mjs", tmp_path / "alias.mjs")
    except OSError as e:
        pytest.skip(f"no hard links here: {e}")
    cov2 = _cov_of(tmp_path, "import { f } from './alias.mjs'; f(1); f(0);\n")
    rep = COV.analyze(cov2, tgt[:1], tmp_path)
    assert rep[0]["verdict"] == "GREEN", rep[0]  # the same file under another name: identity, not spelling
    assert COV.same_file(str(tmp_path / "alias.mjs"), str(tmp_path / "Foo.mjs"))
    # a modelled host has no file system: the other host's rule never stats this host's files
    assert not COV.same_file(str(tmp_path / "alias.mjs"), str(tmp_path / "Foo.mjs"), not COV.HOST_IS_WINDOWS)
    assert COV.analyze(cov2, tgt[:1], tmp_path, windows=not COV.HOST_IS_WINDOWS)[0]["verdict"].startswith("RED")
    assert not COV.same_file(str(tmp_path / "foo.mjs"), str(tmp_path / "Foo.mjs"))
    assert not COV.same_file(str(tmp_path / "x1"), str(tmp_path / "x2"))  # absent: spelling only
    assert COV.same_file("a", "b", file_id=lambda p: None) is False  # no file id (FAT reports 0): spelling only


def test_coverage_of_a_modelled_windows_run(tmp_path):
    """`analyze` under the Windows rule end to end (V8 records synthesized as a Windows Node writes them): the URL is
    read with the Windows arm and the target joined with Windows path algebra; the POSIX reading of the same URL
    never finds it."""
    # On a Windows host the rule is LIVE (the target is resolved against the real file system, which reports a
    # directory's real letter case), so the root must be one this host cannot already have under another case:
    # a fresh directory under tmp_path. On POSIX the Windows rule is modelled and the root is a spelling only.
    if COV.HOST_IS_WINDOWS:
        root = tmp_path.resolve() / "r"
        root.mkdir()
        url = (root / "fixture.mjs").as_uri()
    else:
        root, url = "C:\\T\\r", "file:///C:/T/r/fixture.mjs"
    rec = {"result": [{"url": url, "functions": [
        {"functionName": "f", "ranges": [{"startOffset": 0, "endOffset": 30, "count": 1}]}]}]}
    (tmp_path / "coverage-1.json").write_text(json.dumps(rec), encoding="utf-8")
    tgt = [{"script": "fixture.mjs", "function": "f"}, {"script": "FIXTURE.mjs", "function": "f"}]
    rep = COV.analyze(tmp_path, tgt, str(root), windows=True)
    assert rep[0]["verdict"] == "GREEN", rep[0]
    assert rep[1]["verdict"].startswith("RED: never observed"), rep[1]  # no file system: spelling, case kept


# `pathToFileURL` / `Path.as_uri` on Windows for the roots below (percent-encoded, drive kept)
WIN_URLS = {
    "C:\\Users\\D D\\AppData\\Local\\Temp\\diffkit_x\\main\\compile\\ab12":
        "file:///C:/Users/D%20D/AppData/Local/Temp/diffkit_x/main/compile/ab12",
    "C:\\Users\\D D\\AppData\\Local\\Temp\\diffkit_\u00e9\\head\\compile\\cd34":
        "file:///C:/Users/D%20D/AppData/Local/Temp/diffkit_%C3%A9/head/compile/cd34",
    "\\\\srv\\share\\diffkit_x": "file://srv/share/diffkit_x", "\\\\srv\\share\\diffkit_y": "file://srv/share/diffkit_y"}


def test_a_failure_names_its_work_directory_in_either_host_spelling(tmp_path):
    """A work path is a path under a directory the toolkit chose (`core.work_roots`), in any spelling a child prints
    it (POSIX, a Windows drive path, forward slashes, a `file:` URL, UNC): the same refusal on two builds compares
    equal. Every other character of a message is content: a backslash, a slash or a drive in a diagnostic
    (`unsupported escape '\\q'` vs `'\\z'`) still tells two messages apart (a REGRESSION, not PRE-EXISTING)."""
    hosts = {False: ("/tmp/diffkit x/main/compile/ab12", "/tmp/diffkit_\u00e9/head/compile/cd34"),
             True: ("C:\\Users\\D D\\AppData\\Local\\Temp\\diffkit_x\\main\\compile\\ab12",
                    "C:\\Users\\D D\\AppData\\Local\\Temp\\diffkit_\u00e9\\head\\compile\\cd34")}
    unc = ("\\\\srv\\share\\diffkit_x", "\\\\srv\\share\\diffkit_y")
    for win, (ra, rb) in list(hosts.items()) + [(True, unc)]:
        na, nb = C.work_path_normalizer([ra], win), C.work_path_normalizer([rb], win)
        # the URL spellings: Node's (`pathToFileURL`: UTF-8 escapes on every host) and, on POSIX, CPython's
        # (`Path.as_uri`: the filesystem codec's escapes, which differ under a non-UTF-8 locale)
        from urllib.parse import quote
        # (`Path.as_uri` is this host's own algebra: a POSIX root is not an absolute path on Windows, so the
        # CPython spelling of a POSIX root exists only on a POSIX host)
        posix_urls = lambda r: ["file://" + quote(r, encoding="utf-8")] + ([Path(r).as_uri()] if os.name != "nt" else [])  # noqa: E731
        url = {r: ([WIN_URLS[r]] if win else posix_urls(r)) for r in (ra, rb)}
        spell = lambda r, tail: [r + ("\\" if win else "/") + tail.replace("/", "\\" if win else "/"),  # noqa: E731
                                 (r + "/" + tail).replace("\\", "/")] + [u + "/" + tail for u in url[r]]
        for pa, pb in zip(spell(ra, "prog.ps"), spell(rb, "prog.ps")):
            ta, tb = (f"pyths compile rc=1: error: {p}:3:5: E0001 nope" for p in (pa, pb))
            oa, ob = (C.harness_obs("<program error>", t) for t in (na(ta), nb(tb)))
            assert C.same(oa, ob), (win, pa, pb, oa, ob)
            assert C.proc_token(na(ta)) == "pyths compile rc=1: error: <path>: E0001 nope", (win, pa, na(ta))
            assert C.failure_of(oa) == ("pyths compile", "error: <path>: E0001 nope")
            assert not C.same(oa, C.harness_obs("<program error>", nb(tb.replace("E0001 nope", "E0002 other"))))
        # message content is never a work path, on either host
        for q, z in (("'\\q'", "'\\z'"), ("'/q'", "'/z'"), ("'C:\\q'", "'C:\\z'"), ("'\\\\s\\q'", "'\\\\s\\z'"),
                     ("'/tmp/q'", "'/tmp/z'"), ("'file:///q'", "'file:///z'")):
            ma, mb = (f"pyths compile rc=1: error: unsupported escape {e}" for e in (q, z))
            assert na(ma) == ma and nb(mb) == mb, (win, q)
            oq, oz = C.harness_obs("<program error>", na(ma)), C.harness_obs("<program error>", nb(mb))
            assert not C.same(oq, oz)
            assert C.failure_of(oq) == ("pyths compile", f"error: unsupported escape {q}") != C.failure_of(oz)
            pin = {"kind": "<refused>", "stage": "pyths compile", "message": f"error: unsupported escape {q}"}
            assert C.refusal_matches(pin, oq) and not C.refusal_matches(pin, oz), (win, q)
        if win and ra[1:2] == ":":  # the drive letter in the other case is the same drive; a directory's case is not
            low = ra[0].lower() + ra[1:]
            assert na(f"error: {low}\\prog.ps:1") == "error: <path>", low
            assert na(f"error: {ra.upper()}\\prog.ps:1") == f"error: {ra.upper()}\\prog.ps:1"
        # a root is a directory, not a prefix: a sibling directory sharing its spelling's prefix is content
        assert na(f"error: {ra}x{'\\' if win else '/'}p.ps") == f"error: {ra}x{'\\' if win else '/'}p.ps"
    for text in ("TypeError: a:b c", "ValueError: ratio 1:2", "Exception ignored in <function A.__del__ at 0x7f00>"):
        assert C.work_path_normalizer([tmp_path])(text) == text  # no path, nothing replaced
    if os.name != "nt":  # a POSIX host under a cp1252 filesystem codec: both children's URL spellings of a root
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(C.os, "fsencode", lambda p: p.encode("cp1252"))
            sp = C.path_spellings("/tmp/dk_\u00e9", False)
        assert {"file:///tmp/dk_%C3%A9", "file:///tmp/dk_%E9"} <= sp, sp
    # a relative directory has no URL spelling (either host); a drive-relative Windows path neither
    assert C._file_url("rel/dir", False) is None and C._file_url("rel\\dir", True) is None
    assert C._file_url("C:rel", True) is None and not any(x.startswith("file:") for x in C.path_spellings("rel/dir", os.name != "nt"))  # the modelled host
    # LIVE through `run_side` (the roots are known only there): two builds' compile sides, each in its own work
    # directory, report the same refusal naming their work path, and then two different escapes
    def refusing(tag: str, esc: str) -> C.Build:
        (tmp_path / tag).mkdir()
        w = tmp_path / tag / "pyths_refuse.py"
        w.write_text("import sys, pathlib\n"
                     "p = pathlib.Path(sys.argv[-1]).resolve()\n"
                     f"t = __import__('os').path.join(__import__('tempfile').gettempdir(), 'pyths-run-{tag}', 'p.mjs')\n"
                     f"sys.stderr.write('error: ' + str(p) + ':3:5: unsupported escape ' + {esc!r} + ' (' + t + ':1:2)\\n')\n"
                     "sys.exit(1)\n", encoding="utf-8")
        return C.Build(tag, w, REPO, launcher=(sys.executable,))
    obs = {}
    for tag, esc in (("main", "'\\q'"), ("head", "'\\q'"), ("head2", "'\\z'")):
        out, err = C.run_side("x = 1\n", "compile", refusing(tag, esc), tmp_path / "work" / tag / "compile" / tag)
        assert err and "<path>:" in err and str(tmp_path) not in err, err
        obs[tag] = C.harness_obs("<program error>", err)
    assert C.same(obs["main"], obs["head"]), obs
    assert not C.same(obs["main"], obs["head2"]), obs  # REGRESSION, not PRE-EXISTING
    # the compile lane's later stages: a rewire failure names the work path too (normalized), an unknown side is loud
    (tmp_path / "bad").mkdir()
    bad = tmp_path / "bad" / "pyths_bad.py"
    bad.write_text("import sys, pathlib\n"
                   "pathlib.Path(sys.argv[-1]).with_suffix('.js').write_text('import \"./nowhere\" )(', encoding='utf-8')\n",
                   encoding="utf-8")
    bb = C.Build("bad", bad, REPO, launcher=(sys.executable,))
    out, err = C.run_side("x = 1\n", "compile", bb, tmp_path / "work" / "bad")
    assert err and err.startswith(("rewire rc=", "node rc=")) and str(tmp_path) not in err, err
    (tmp_path / "none").mkdir()
    silent = tmp_path / "none" / "pyths_silent.py"
    silent.write_text("import sys\n", encoding="utf-8")  # "compiles" and writes no prog.js: rewire fails
    out, err = C.run_side("x = 1\n", "compile", C.Build("none", silent, REPO, launcher=(sys.executable,)),
                          tmp_path / "work" / "none")
    assert err and err.startswith("rewire rc=") and str(tmp_path) not in err, err
    with pytest.raises(C.DiffkitError, match="unknown side"):
        C.run_side("x = 1\n", "nope", bb, tmp_path / "work" / "nope")
    # the CPython side (the oracle): its failure names its own work path; two work directories compare equal
    errs = [C.run_side("raise ValueError(__file__)\n", C.CPYTHON, None, tmp_path / "py" / k)[1] for k in "ab"]
    assert errs[0] == errs[1] == "cpython rc=1: ValueError: <path>", errs


LAUNCH_PREFIX = C.launch_prefix
BUILD_ARGV = C.build_argv
SAME_FILE = COV.same_file
NORMALIZER = C.work_path_normalizer


def _native_only(pyths, platform=sys.platform):
    """mutant: only a native image runs; a .js / #! launcher or a shell shim is refused."""
    if Path(pyths).suffix.lower() in (".cmd", ".bat", ".ps1", ".js") or C._head(pyths).startswith(b"#!"):
        raise C.DiffkitError(f"{pyths} is a #! script: a build is run directly")
    return LAUNCH_PREFIX(pyths, platform)


def _kernel_shebang(pyths, platform=sys.platform):
    """mutant: a #! script is handed to the host as is (the POSIX kernel reads its line; Windows cannot)."""
    return [str(pyths)] if C._head(pyths).startswith(b"#!") else LAUNCH_PREFIX(pyths, platform)


def _shim_spawned(pyths, platform=sys.platform):
    """mutant: an npm shell shim is spawned as is (cmd.exe re-parses its arguments)."""
    return [str(pyths)] if Path(pyths).suffix.lower() in (".cmd", ".bat", ".ps1") else LAUNCH_PREFIX(pyths, platform)


def _case_folded_same_file(a, b, windows=COV.HOST_IS_WINDOWS, file_id=None):
    """mutant: the same file decided by a case-folded spelling (`ntpath.normcase`) on Windows."""
    import ntpath
    import posixpath
    if windows:
        return ntpath.normcase(ntpath.normpath(a)) == ntpath.normcase(ntpath.normpath(b))
    return posixpath.normpath(a) == posixpath.normpath(b) or SAME_FILE(a, b, windows)


def _spelling_only(a, b, windows=COV.HOST_IS_WINDOWS, file_id=None):
    """mutant: the same file decided by spelling alone (no file identity)."""
    import ntpath
    import posixpath
    P = ntpath if windows else posixpath
    return P.normpath(a) == P.normpath(b)


def _shape_normalizer(pattern):
    def make(roots, windows=os.name == "nt"):
        rx = re.compile(pattern)
        return lambda t: None if t is None else rx.sub("<path>", t)
    return make


# a path guessed from the message's characters: a POSIX-only shape, and an either-host shape
POSIX_SHAPE_RE = r"(?:file://)?(?:/[^\s:'\"()<>,]+)+(?::\d+)*"
EITHER_HOST_SHAPE_RE = r"(?:file://)?(?:/?(?<![A-Za-z0-9_])[A-Za-z]:(?=[/\\]))?(?:[/\\][^\s:'\"()<>,]+)+(?::\d+)*"


def _posix_url(url, windows=COV.HOST_IS_WINDOWS):
    from urllib.parse import unquote, urlparse
    return unquote(urlparse(url).path) if url.startswith("file://") else None  # mutant: one host's reading


TOOLKIT_MUTANTS = {
    "only a native image runs": ((C, "launch_prefix", _native_only),
                                                             test_a_build_runs_the_way_its_host_executes_that_file),
    "a #! build handed to the host as is": ((C, "launch_prefix", _kernel_shebang),
                                                   test_a_build_runs_the_way_its_host_executes_that_file),
    "an npm shell shim spawned as is": ((C, "launch_prefix", _shim_spawned),
                                           test_a_build_runs_the_way_its_host_executes_that_file),
    "a file URL read as a POSIX path": ((COV, "url_to_host_path", _posix_url),
                                        test_a_child_file_url_is_read_as_a_path_of_its_host),
    "the same file by a case-folded spelling": (
        (COV, "same_file", _case_folded_same_file), test_a_child_file_url_is_read_as_a_path_of_its_host),
    "live: Foo.mjs credited from foo.mjs by spelling": (
        (COV, "same_file", _case_folded_same_file), test_coverage_credits_a_function_only_to_the_file_that_ran_it),
    "the same file by spelling alone": ((COV, "same_file", _spelling_only),
                                        test_coverage_credits_a_function_only_to_the_file_that_ran_it),
    "a POSIX-shape work-path normalizer": ((C, "work_path_normalizer", _shape_normalizer(POSIX_SHAPE_RE)),
                                                 test_a_failure_names_its_work_directory_in_either_host_spelling),
    "an either-host shape normalizer": (
        (C, "work_path_normalizer", _shape_normalizer(EITHER_HOST_SHAPE_RE)),
        test_a_failure_names_its_work_directory_in_either_host_spelling),
    "collect without the duplicate check": ((C, "collect", _weak_collect), test_c1_duplicate_ids_fail_closed),
    "compare over head's keys only": ((C, "compare_results", _head_keys_only), test_c3_comparator_keys_on_the_union_and_full_outcomes),
    "an empty union passes": ((C, "compare_verdict", _empty_ok), test_c2_zero_executed_is_red),
    "outcomes projected to a label": ((C, "same", _label_same), test_c3_comparator_keys_on_the_union_and_full_outcomes),
    "a repr-only judge (nan sign)": ((C, "same", _repr_same), test_c5_the_judge_gaps_are_closed),
    "exception outcomes projected to a label (exc3)": ((C, "same", _label_same), test_c6_exception_observation_is_not_lossy),
    "a rounded perf comparison": ((PERF, "evaluate", _rounded_eval), test_c8_perf_gate_is_unrounded_fail_closed_and_computed),
    "coverage of the function entry only": ((COV, "analyze", _no_inner), test_c7_coverage_is_whole_function_with_no_exemption),
    "r1 gate: a pin matches a non-execution (Codex r1 B1)": ((C, "gate_head", _r1_gate_head),
                                                             test_r2_b1_a_pin_never_turns_non_execution_into_success),
    "r1 parse: a late process failure is discarded (Codex r1 B2)": ((C, "parse_side", _late_err_ignored),
                                                                    test_r2_b2_a_process_failure_after_the_observation_is_red),
    "r1 coverage: the rows verdict is discarded (Codex r1 B4)": ((C, "gate_head", _cov_rows_ignored),
                                                                 test_r2_b4_coverage_fails_closed_on_unclean_rows),
    "a line counts without its marker": ((C, "parse_side", _marker_ignored),
                                         test_r2_b1_a_pin_never_turns_non_execution_into_success),
    "a refusal pin matches any failure": ((C, "refusal_matches", _refusal_any_message),
                                          test_r2_b1_a_pin_never_turns_non_execution_into_success),
    "an uncaught error the process survived is ignored": ((C, "side_failure", _uncaught_ignored),
                                                          test_r2_b2_a_process_failure_after_the_observation_is_red),
    "CPython's stderr reports unread (Codex r2 B1)": ((C, "stderr_reports", _no_stderr_reports),
                                                     test_r3_b1_a_shutdown_finalizer_error_is_red),
    "only the atexit-form report read": ((C, "stderr_reports", _atexit_form_only),
                                         test_r3_b1_a_shutdown_finalizer_error_is_red),
    "a chained report's first exception taken": ((C, "stderr_reports", _first_exception_line),
                                                 test_r3_b1_a_shutdown_finalizer_error_is_red),
    "report addresses not normalized": ((C, "stderr_reports", _addresses_kept),
                                        test_r3_b1_a_shutdown_finalizer_error_is_red),
    "the reported message dropped (round 3's token)": ((C, "stderr_reports", _message_dropped),
                                                       test_r4_1_the_reported_message_and_every_side_are_judged),
    "a JS side's stderr discarded on exit 0 (round 3)": ((C, "run_side", _js_stderr_discarded),
                                                         test_r4_1_the_reported_message_and_every_side_are_judged),
    "the outcome clipped lossily": ((C, "_clip", _lossy_clip), test_r4_1_a_long_outcome_is_clipped_losslessly),
    "the process outcome dropped": ((C, "proc_token", _proc_always_ok),
                                    test_r2_b2_a_process_failure_after_the_observation_is_red),
    "the oracle's process outcome ignored": ((C, "oracle_ok", _oracle_executed_only),
                                             test_r2_b2_a_process_failure_after_the_observation_is_red),
    # relprep3: the routed lane's rule, each clause dropped in place
    "routed lane: a call with no admitted fallback counts": ((C, "_routed_head", _weak_routed("reasons")),
                                                             test_relprep3_the_routed_lane_counts_only_routed_calls),
    "routed lane: a compile-reason fallback counts": ((C, "_routed_head", _weak_routed("not other")),
                                                      test_relprep3_the_routed_lane_counts_only_routed_calls),
    "routed lane: a compiled crossing counts": ((C, "_routed_head", _weak_routed("crossings == 0")),
                                                test_relprep3_the_routed_lane_counts_only_routed_calls),
    "routed lane: an unwarned route counts": ((C, "_routed_head", _weak_routed("n >= 1")),
                                              test_relprep3_the_routed_lane_counts_only_routed_calls),
    # relprep5: the shared catalogue's two rules, each dropped in place
    "catalogue: completeness is not checked (Codex astra r4)": ((CAT, "check", _check_nothing),
                                                                test_relprep5_the_catalogue_is_complete_and_every_dropped_kind_is_red),
    "catalogue: an axis is judged against its own cells": ((CAT, "require", _require_cells_it_has),
                                                           test_relprep5_an_axis_missing_a_cell_or_a_kind_is_red),
}


@pytest.mark.parametrize("name", sorted(TOOLKIT_MUTANTS))
def test_the_controls_bind_the_toolkit(tmp_path, monkeypatch, name):
    """Anti-vacuity of the controls themselves: each toolkit rule, weakened in place the way a branch tool was, makes
    its control FAIL (a control that stays green on a weakened toolkit proves nothing)."""
    (mod, attr, fake), control = TOOLKIT_MUTANTS[name]
    monkeypatch.setattr(mod, attr, fake)
    with pytest.raises((AssertionError, pytest.fail.Exception, C.DiffkitError, KeyError, TypeError)):
        if "monkeypatch" in control.__code__.co_varnames[:control.__code__.co_argcount]:
            control(tmp_path, monkeypatch)
        else:
            control(tmp_path)


def test_the_oracle_runs_under_the_shared_hashseed_pin(tmp_path):
    """The CPython side runs under `oracle_python.mjs`'s env pin (PYTHONHASHSEED=0, #490s r5): a str set's order is
    the pinned one on every run (unpinned, two runs of a 12-element str set disagree almost surely)."""
    assert C.ORACLE_ENV_PIN == {"PYTHONHASHSEED": os.environ.get("PYTHS_ORACLE_HASHSEED", "0")}
    expr = "list({'a', 'bb', 'ccc', 'd', 'ee', 'fff', 'g', 'hh', 'iii', 'j', 'kk', 'lll'})"
    cs = C.collect([C.case("strset", expr)])
    first = None
    for i in range(3):
        want = C.observe_group(cs, C.CPYTHON, None, tmp_path / f"r{i}")
        first = first or want["strset"]
        assert want["strset"] == first
    pinned = subprocess.run(C.oracle_cmd() + ["-c", f"print(repr({expr}))"], capture_output=True, text=True, encoding=locale.getpreferredencoding(False),
                            env=dict(os.environ, PYTHONHASHSEED="0"), timeout=60).stdout.strip()
    assert first["repr"] == pinned


def test_harness_failures_compare_by_kind_and_message_not_by_work_path(tmp_path):
    """The same refusal on two builds names two work directories: equal (PRE-EXISTING, not a spurious REGRESSION);
    another message, another kind, or a failure vs a value is still different; an oracle that did not run is RED."""
    na = C.work_path_normalizer([Path("/tmp/diffkit_x")], False)  # each build's work root, where run_side knows it
    nb = C.work_path_normalizer([Path("/tmp/diffkit_y")], False)
    a = C.harness_obs("<program error>", na("pyths compile rc=1: error: /tmp/diffkit_x/main/compile/ab12/prog.ps:3:5: E0001 nope"))
    b = C.harness_obs("<program error>", nb("pyths compile rc=1: error: /tmp/diffkit_y/head/compile/cd34/prog.ps:3:5: E0001 nope"))
    assert C.same(a, b)
    assert not C.same(a, C.harness_obs("<program error>", nb("pyths compile rc=1: error: /tmp/diffkit_y/prog.ps:3:5: E0002 other")))
    old = tmp_path / "old.json"  # a results file of the raw-path format is refused, never compared inexactly
    old.write_text(json.dumps({"schema": "diffkit.results/1", "records": []}), encoding="utf-8")
    with pytest.raises(C.DiffkitError, match="not a diffkit.results/2 document"):
        C.load_results(old)
    assert not C.same(a, dict(a, kind="<missing>"))
    w = J.observe(1)
    assert not C.same(a, w) and not C.same(w, a)
    assert C.classify(w, a, b) == "PRE-EXISTING"
    why, counts = verdict([("x", "compile", a, w)], [("x", "compile", a, w)], tmp_path)
    assert counts["ORACLE-ERROR"] == 1 and why


def _module_closure(entry):
    """The repo-relative in-repo ES module closure of ``entry`` (rewire.mjs localModuleClosure, the ONE derivation)."""
    rewire = (C.DIFF_DIR / "rewire.mjs").as_uri()
    code = (f"import {{ localModuleClosure }} from {json.dumps(rewire)}; "
            f"console.log(JSON.stringify(localModuleClosure({json.dumps(str(entry))}, {json.dumps(str(C.DIFF_DIR.parents[1]))})));")
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


# relfix: rewire.mjs localModuleClosure is the ONE derivation of a scratch copy's ES module set (branded_controls.mjs
# V-HASHSEED, the run.mjs copy below, the jsinterop drill). A synthetic graph with EVERY specifier form it must follow
# (and the forms it must not) is copied by its closure and RUN from the copy: an under-read closure dies in node with
# ERR_MODULE_NOT_FOUND, an over-read or a mis-normalised one fails the exact-set check, so each planted mutant of the
# derivation (plans/MUTANTS_relfix.md) is RED here.
_CLOSURE_GRAPH = {
    "e/entry.mjs": (
        "// import { nope } from \"./commented_out.mjs\";\n"
        "/* a glob in a string must not derail the scan: */ const g = \"corpus.d/*.json\";\n"
        "import { a } from \"./a.mjs\";\n"
        "import {\n    b,\n} from \"../shared/b.mjs\";\n"
        "import \"./side.mjs\";\n"
        "import path from \"node:path\";\n"
        "export { r } from \"./reexp.mjs\";\n"
        "const s = \"import x from './not_a_statement.mjs'\";\n"
        "const d = await import(\"./dyn.mjs?copy=1\");\n"
        "console.log(\"CLOSURE-OK\", a + b + d.v + globalThis.SIDE, path.sep.length > 0);\n"),
    "e/a.mjs": "import { c } from \"./deep/c.mjs\";\nexport const a = c;\n",
    "e/deep/c.mjs": "export const c = 1;\n",
    "shared/b.mjs": "export const b = 2;\n",
    "e/side.mjs": "globalThis.SIDE = 4;\n",
    "e/reexp.mjs": "import { c } from \"./deep/c.mjs\";\nexport const r = c - 1;\n",  # a diamond: c.mjs twice
    "e/dyn.mjs": "export const v = 8;\n",
}
_CLOSURE_EXPECTED = ["e/a.mjs", "e/deep/c.mjs", "e/dyn.mjs", "e/entry.mjs", "e/reexp.mjs", "e/side.mjs", "shared/b.mjs"]


def _closure_in(root, entry):
    rewire = (C.DIFF_DIR / "rewire.mjs").as_uri()
    code = (f"import {{ localModuleClosure }} from {json.dumps(rewire)}; try {{ console.log(JSON.stringify("
            f"localModuleClosure({json.dumps(str(root / entry))}, {json.dumps(str(root))}))); }} "
            f"catch (e) {{ console.log(\"THROWN \" + e.message); process.exit(3); }}")
    return subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)


def test_module_closure_follows_every_specifier_form_and_the_copy_runs(tmp_path):
    src = tmp_path / "src"
    for rel, text in _CLOSURE_GRAPH.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text, encoding="utf-8")
    r = _closure_in(src, "e/entry.mjs")
    assert r.returncode == 0, r.stdout + r.stderr
    got = json.loads(r.stdout)
    assert got == _CLOSURE_EXPECTED, got
    cp = tmp_path / "copy"
    for rel in got:
        (cp / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src / rel, cp / rel)
    run = subprocess.run(["node", str(cp / "e/entry.mjs")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0 and "CLOSURE-OK 15 true" in run.stdout, run.stdout + run.stderr


@pytest.mark.parametrize("bad, why", [("import { z } from \"./missing.mjs\";\n", "is imported but does not exist"),
                                      ("import { z } from \"../../outside.mjs\";\n", "is outside")])
def test_module_closure_is_fail_closed(tmp_path, bad, why):
    (tmp_path / "e").mkdir()
    (tmp_path / "e" / "entry.mjs").write_text(bad, encoding="utf-8")
    (tmp_path.parent / "outside.mjs").write_text("export const z = 1;\n", encoding="utf-8")
    r = _closure_in(tmp_path, "e/entry.mjs")
    assert r.returncode == 3 and "THROWN" in r.stdout and why in r.stdout, r.stdout + r.stderr


# relfix r2 (Codex r1 BLOCKER rewire.mjs:46): the reader is a WHITELIST over a tokenizer. Each form below is a generated
# one-file entry importing ./dep.mjs: a READ form must derive exactly {entry, dep.mjs}; a REFUSED form must throw a
# ModuleFormError naming the form, never return {entry} alone (the reviewer's two witnesses are rows of each table).
_DEP = '"./dep.mjs"'
JS_READ_FORMS = {
    "static": f"import {{ v }} from {_DEP};\n",
    "statement before it on the line (Codex r1 witness)": f"const diagnostic = false; import {{ v }} from {_DEP};\n",
    "minified one line": f"const a=1;import{{v}}from{_DEP};export const b=v;\n",
    "default + namespace": f"import d, * as ns from {_DEP};\n",
    "side effect": f"import {_DEP};\n",
    "string-named import": f'import {{ "v" as w }} from {_DEP};\n',
    "multi-line clause": f"import {{\n  v,\n  // a comment\n}} from {_DEP};\n",
    "with attributes": f'import {{ v }} from {_DEP} with {{ type: "javascript" }};\n',
    "export star": f"export * from {_DEP};\n",
    "export star as": f"export * as ns from {_DEP};\n",
    "export list from": f"export {{ v, v as w }} from {_DEP};\n",
    "dynamic literal": f"const m = await import({_DEP});\n",
    "dynamic template, no substitution": "const m = await import(`./dep.mjs`);\n",
    "dynamic with options": f"const m = await import({_DEP}, {{ with: {{}} }});\n",
    "dynamic inside a template substitution": f"const s = `${{(await import({_DEP})).v}}`;\n",
    "dynamic in a nested function": f"async function f() {{ return (await import({_DEP})).v; }}\n",
    "after a regex literal with a quote": f"const r = /['\"`]/g; import {{ v }} from {_DEP};\n",
    "after a division": f"const q = 4 / 2; import {{ v }} from {_DEP};\n",
    "query string": 'import { v } from "./dep.mjs?copy=1";\n',
    "after a block comment": f"/* import x from './no.mjs' */ import {{ v }} from {_DEP};\n",
    "a regex literal as the first token": f"/a/.test('a'); import {{ v }} from {_DEP};\n",
    "after a template with an escaped newline": f"const s = `a\\\nb`; import {{ v }} from {_DEP};\n",
    "after a number with a leading dot": f"const f = .5; import {{ v }} from {_DEP};\n",
}
JS_NOT_A_LOAD = {      # forms that load nothing: the closure is the entry alone, no throw
    "comment": "// import { v } from './dep.mjs';\n",
    "string": "const s = \"import { v } from './dep.mjs'\";\n",
    "template text": "const s = `import { v } from './dep.mjs'`;\n",
    "regex": "const r = /import\\(\"\\.\\/dep\\.mjs\"\\)/;\n",
    "property": "const o = { import: 1 }; o.import; export const x = 1; export { x as y };\n",
    "object key after a comma": "const o = { a: 1, import: 2, export: 3 };\n",
    "import.meta": "const u = import.meta.url;\n",
    "bare host specifier": 'import path from "node:path";\n',
}
JS_REFUSED_FORMS = {
    "dynamic non-literal (Codex r1 witness)": ('const dep = "./dep.mjs"; const m = await import(dep);\n', "not a string literal"),
    "dynamic template with substitution": ('const n = "dep"; const m = await import(`./${n}.mjs`);\n', "not a string literal"),
    "dynamic concatenation": ('const m = await import("./" + "dep.mjs");\n', "not a string literal"),
    "import statement in a block": (f"if (x) {{ import {{ v }} from {_DEP}; }}\n", "below the module's top level"),
    "import.<not meta>": ("const u = import.other;\n", "import.<not meta>"),
    "unterminated string": ('import { v } from "./dep.mjs;\n', "unterminated string"),
    "unterminated template": ("const s = `abc;\n", "unterminated template"),
    "unterminated comment": ("/* never closed\n", "unterminated block comment"),
    "absolute specifier": ('import { v } from "/abs/dep.mjs";\n', "absolute specifier"),
    "Windows drive specifier": ('import { v } from "C:/x/dep.mjs";\n', "absolute specifier"),
    "file URL specifier": ('import { v } from "file:///x/dep.mjs";\n', "absolute specifier"),
    "string unterminated at end of file": ('import { v } from "./dep.mjs', "unterminated string"),
    "regex literal across a newline": ("const r = /ab\nc/; import { v } from './dep.mjs';\n", "unterminated regular expression"),
    "regex literal unterminated at end of file": ("const r = /abc", "unterminated regular expression"),
    "template substitution open at end of file": ("const s = `${a", "unterminated template"),
    "export below top level": ("if (x) { export const y = 1; }\n", "`export` below the module's top level"),
    "export from without a string": ("export * from dep;\n", "without a string specifier"),
    "export star without from": ("export * as ns;\n", "without `from"),
    "import statement the reader cannot parse": ("import v = 3;\n", "cannot parse"),
    "import clause at end of file": ("import { v }", "cannot parse"),
    # relfix r3: the loaders outside the read forms, and an escaped identifier the reader does not decode
    "escaped import keyword": ('\\u0069mport { v } from "./dep.mjs";\n', "an identifier spelled with an escape"),
    "require": ('const m = require("./dep.mjs");\n', "`require`"),
    "createRequire": ('import { createRequire } from "node:module"; const r = createRequire(import.meta.url);\n', "`createRequire`"),
    "registerHooks": ('import { registerHooks } from "node:module";\n', "`registerHooks`"),
    "a backslash specifier": ('import { v } from "./a\\\\dep.mjs";\n', "a backslash"),
    "a dotted bare specifier": ('import { v } from ".dep.mjs";\n', "neither relative nor a host module name"),
    "an unknown node builtin": ('import { v } from "node:nope";\n', "unknown node: builtin"),
}


def _js_one(tmp_path, body):
    (tmp_path / "e").mkdir(exist_ok=True)
    (tmp_path / "e" / "entry.mjs").write_text(body, encoding="utf-8")
    (tmp_path / "e" / "dep.mjs").write_text("export const v = 1; export default 2;\n", encoding="utf-8")
    return _closure_in(tmp_path, "e/entry.mjs")


@pytest.mark.parametrize("form", sorted(JS_READ_FORMS))
def test_module_closure_reads_every_whitelisted_form(tmp_path, form):
    r = _js_one(tmp_path, JS_READ_FORMS[form])
    assert r.returncode == 0 and json.loads(r.stdout) == ["e/dep.mjs", "e/entry.mjs"], (form, r.stdout + r.stderr)


@pytest.mark.parametrize("form", sorted(JS_NOT_A_LOAD))
def test_module_closure_reads_no_load_from_text_that_loads_nothing(tmp_path, form):
    r = _js_one(tmp_path, JS_NOT_A_LOAD[form])
    assert r.returncode == 0 and json.loads(r.stdout) == ["e/entry.mjs"], (form, r.stdout + r.stderr)


@pytest.mark.parametrize("form", sorted(JS_REFUSED_FORMS))
def test_module_closure_refuses_every_other_form_by_name(tmp_path, form):
    body, why = JS_REFUSED_FORMS[form]
    r = _js_one(tmp_path, body)
    assert r.returncode == 3 and "THROWN" in r.stdout and why in r.stdout, (form, r.stdout + r.stderr)


# relfix r3 (Codex r2 BLOCKER test_diffkit_controls.py:1468): V8's static import list through ONE accessor that works on
# every supported Node -- `moduleRequests` (Node >= 22.20 / 24.4) else `dependencySpecifiers` (Node 22.15.0, the release
# host's) -- and fails loudly when neither exists (never an empty list).
_V8_REQUESTS_JS = ("const v8Requests = (m) => { if (Array.isArray(m.moduleRequests)) return m.moduleRequests.map(r => r.specifier);"
                   " if (Array.isArray(m.dependencySpecifiers)) return [...m.dependencySpecifiers];"
                   " throw new Error('V8 static import list: neither SourceTextModule.moduleRequests nor dependencySpecifiers'); };")


def _v8_node(code, items):
    return subprocess.run(["node", "--experimental-vm-modules", "--no-warnings", "--input-type=module", "-e", code],
                          input=json.dumps(items), capture_output=True, text=True, encoding="utf-8", timeout=120)


def test_v8_requests_accessor_reads_both_apis_and_refuses_neither():
    code = (f"{_V8_REQUESTS_JS} const out = [v8Requests({{moduleRequests: [{{specifier: './a.mjs'}}]}}),"
            " v8Requests({dependencySpecifiers: ['./b.mjs']})]; let e = null; try { v8Requests({}); } catch (x) { e = x.message; }"
            " console.log(JSON.stringify([out, e]));")
    r = _v8_node(code, [])
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout) == [[["./a.mjs"], ["./b.mjs"]],
                                    "V8 static import list: neither SourceTextModule.moduleRequests nor dependencySpecifiers"]


# relfix r3 (Codex r2 BLOCKER rewire.mjs:111; N1): the specifier VALUE is the literal's ECMA-262 string value. GENERATED
# spellings of "./dep.mjs" -- every character in every escape form module code allows (\xHH, \uHHHH, \u{H}, an
# identity escape where one exists), a line continuation between any two characters, x every quote kind x every load
# form -- must each be READ, and the reader's specifiers must EQUAL V8's own decoded list (the oracle) for the static
# forms. Rows V8 rejects (legacy octal, \8) must be refused. The reviewer's `.\/dep.mjs` is a row.
_SPEC = "./dep.mjs"
_IDENTITY_OK = set("./depmjs") - set("bfnrtvux0123456789")


def _escape_spellings():
    for i, ch in enumerate(_SPEC):
        cp = ord(ch)
        for kind, esc in (("x", f"\\x{cp:02x}"), ("u4", f"\\u{cp:04X}"), ("u{}", f"\\u{{{cp:x}}}"),
                          ("identity", f"\\{ch}" if ch in _IDENTITY_OK else None)):
            if esc is not None:
                yield f"{kind}@{i}", _SPEC[:i] + esc + _SPEC[i + 1:]
        if i:
            yield f"continuation@{i}", _SPEC[:i] + "\\\n" + _SPEC[i:]
    yield "all \\u", "".join(f"\\u{ord(c):04x}" for c in _SPEC)


def _escape_rows():
    for name, body in _escape_spellings():
        for q in ('"', "'", "`"):
            for form, tmpl in (("static", "import {{ v }} from {lit};\n"), ("export from", "export {{ v }} from {lit};\n"),
                               ("dynamic", "const m = await import({lit});\n")):
                if q == "`" and form != "dynamic":
                    continue                     # a template is not a static specifier (a SyntaxError in V8)
                yield f"{form} {q} {name}", tmpl.format(lit=q + body + q), form


def test_module_specifier_values_equal_v8s_for_every_generated_escape_spelling():
    rows = list(_escape_rows())
    rewire = (C.DIFF_DIR / "rewire.mjs").as_uri()
    code = (f"import vm from 'node:vm'; import {{ readFileSync }} from 'node:fs'; {_V8_REQUESTS_JS}"
            f"const {{ moduleSpecifiers, classifySpecifier }} = await import({json.dumps(rewire)});"
            "const out = [];"
            "for (const [name, src, form] of JSON.parse(readFileSync(0, 'utf8'))) {"
            " let v8, ours; try { v8 = v8Requests(new vm.SourceTextModule(src)); } catch (e) { v8 = 'V8:' + e.constructor.name; }"
            " try { ours = moduleSpecifiers(src, name); ours.forEach(x => classifySpecifier(x, name)); } catch (e) { ours = 'REFUSED:' + e.message; }"
            " out.push([name, form, v8, ours]); } console.log(JSON.stringify(out));")
    r = _v8_node(code, rows)
    assert r.returncode == 0, r.stdout + r.stderr
    bad = []
    for name, form, v8, ours in json.loads(r.stdout):
        if ours != [_SPEC]:
            bad.append((name, "ours", ours))
        if form != "dynamic" and v8 != [_SPEC]:
            bad.append((name, "v8", v8))
    assert len(rows) >= 150 and not bad, (len(rows), bad[:6])


@pytest.mark.parametrize("raw, why", [("\\056/dep.mjs", "legacy octal"), (".\\8dep.mjs", "legacy octal or"),
                                      ("./dep.mjs\\", "unterminated string"), ("\\x2", "malformed"), ("\\u{110000}", "above U+10FFFF")])
def test_module_specifier_escapes_v8_rejects_are_refused(tmp_path, raw, why):
    body = 'import { v } from "' + raw + '";\n'
    r = _js_one(tmp_path, body)
    assert r.returncode == 3 and why in r.stdout, r.stdout + r.stderr


# relfix r3: cookLiteral against V8 ITSELF. The catalogue is ECMA-262's escape grammar for string literals (every
# SingleEscapeCharacter, \0 and its legacy-octal neighbours, every octal digit, \8 \9, \x / \u / \u{} well-formed and
# malformed, a surrogate pair, every LineTerminator after a backslash, identity escapes incl. non-ASCII, a trailing
# backslash), each alone and inside a specifier; the oracle is V8's strict-mode evaluation of the same literal (a
# SyntaxError there must be a ModuleFormError here, a value there must be the same value here).
_ESCAPES = (["\\'", '\\"', "\\\\"] + [f"\\{c}" for c in "bfnrtv"] + ["\\0", "\\00", "\\01", "\\08", "\\0a"]
            + [f"\\{d}" for d in "123456789"] + ["\\x41", "\\x4", "\\xZZ", "\\x", "\\u0041", "\\u004", "\\uZZZZ",
            "\\u", "\\u{41}", "\\u{1F600}", "\\u{}", "\\u{110000}", "\\u{10FFFF}", "\\u{41", "\\u{0000041}", "\\uD83D\\uDE00"]
            + ["\\\n", "\\\r", "\\\r\n", "\\\u2028", "\\\u2029"] + ["\\a", "\\/", "\\.", "\\\u00e9", "\\\U0001d538", "\\"])


def test_cook_literal_equals_v8_on_every_escape_class():
    rows = []
    for e in _ESCAPES:
        rows += [e, "./a" + e + ".mjs"] if e != "\\" else [e, "./a.mjs" + e]
    rewire = (C.DIFF_DIR / "rewire.mjs").as_uri()
    code = (f"import {{ readFileSync }} from 'node:fs'; const {{ cookLiteral }} = await import({json.dumps(rewire)});"
            "const out = []; for (const raw of JSON.parse(readFileSync(0, 'utf8'))) { let v8, ours;"
            " try { v8 = (0, eval)('\"use strict\"; \"' + raw + '\"'); } catch (e) { v8 = 'SyntaxError:' + (e instanceof SyntaxError); }"
            " try { ours = cookLiteral(raw); } catch (e) { ours = 'SyntaxError:' + (e.constructor.name === 'ModuleFormError'); }"
            " out.push([raw, v8, ours]); } console.log(JSON.stringify(out));")
    r = _v8_node(code, rows)
    assert r.returncode == 0, r.stdout + r.stderr
    got = json.loads(r.stdout)
    bad = [(raw, v8, ours) for raw, v8, ours in got if v8 != ours]
    assert len(got) == 2 * len(_ESCAPES) and not bad, bad[:8]
    assert sum(1 for _r, v8, _o in got if v8 == "SyntaxError:true") >= 20      # both partitions are populated


SPECIFIER_CLASSES = {
    "./x.mjs": "relative", "../x.mjs": "relative", "node:fs": "host", "node:fs/promises": "host", "fs": "host",
    "react": "host", "@scope/pkg/sub/x.js": "host", "pyths-runtime/stdlib/math": "host", "playwright": "host",
    ".x.mjs": "REFUSED", ".": "REFUSED", "..": "REFUSED", ".\\/x.mjs": "REFUSED", "./a\\b.mjs": "REFUSED",
    "C:/x.mjs": "REFUSED", "c:\\x.mjs": "REFUSED", "/x.mjs": "REFUSED", "file:///x.mjs": "REFUSED",
    "https://e.x/a.mjs": "REFUSED", "data:text/javascript,1": "REFUSED", "node:no_such_builtin": "REFUSED",
    "pkg/../x": "REFUSED", "": "REFUSED", "Pkg": "REFUSED", " ./x.mjs": "REFUSED",
}


def test_classify_specifier_is_a_closed_partition():
    rewire = (C.DIFF_DIR / "rewire.mjs").as_uri()
    code = (f"import {{ readFileSync }} from 'node:fs'; const {{ classifySpecifier }} = await import({json.dumps(rewire)});"
            "const out = {}; for (const s of JSON.parse(readFileSync(0, 'utf8'))) { try { out[s] = classifySpecifier(s); }"
            " catch (e) { out[s] = e.constructor.name === 'ModuleFormError' ? 'REFUSED' : 'CRASH ' + e.message; } }"
            " console.log(JSON.stringify(out));")
    r = _v8_node(code, sorted(SPECIFIER_CLASSES))
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout) == SPECIFIER_CLASSES


def test_the_codex_r2_witness_escaped_specifier_in_the_real_run_mjs(tmp_path):
    """Codex r2's own witness: run.mjs's `"./rewire.mjs"` respelled `".\\/rewire.mjs"` is still in the closure."""
    d = tmp_path / "tests" / "differential"
    d.mkdir(parents=True)
    # the copy is run.mjs's real closure (the ONE derivation), never a hand list of names (sweep18: run.mjs grew the
    # decimal gate's import and the hand list went stale)
    top = C.DIFF_DIR.parents[1]
    entry = (C.DIFF_DIR / "run.mjs").relative_to(top).as_posix()
    for rel_ in _module_closure(C.DIFF_DIR / "run.mjs"):
        t = (top / rel_).read_text(encoding="utf-8")
        if rel_ == entry:
            t2 = t.replace('from "./rewire.mjs"', 'from ".\\/rewire.mjs"', 1)
            assert t2 != t
            t = t2
        (tmp_path / rel_).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel_).write_text(t, encoding="utf-8")
    rel = lambda n: (d / n).relative_to(tmp_path).as_posix()
    r = _closure_in(tmp_path, rel("run.mjs"))
    assert r.returncode == 0 and rel("rewire.mjs") in json.loads(r.stdout), r.stdout + r.stderr


def test_module_closure_reader_agrees_with_v8_on_every_tracked_module():
    """The oracle: V8's own static import list (vm.SourceTextModule.moduleRequests) of every tracked .mjs file and every
    generated READ form is a subset of what the reader returns (the reader adds literal dynamic imports), and the reader
    either reads a file or refuses it by name -- it never returns fewer static specifiers than V8."""
    files = subprocess.run(["git", "ls-files", "*.mjs"], cwd=C.DIFF_DIR.parents[1], capture_output=True, text=True, encoding="utf-8",
                           check=True).stdout.split()
    rewire = (C.DIFF_DIR / "rewire.mjs").as_uri()
    code = ("import vm from 'node:vm'; import { readFileSync } from 'node:fs';"
            f"const {{ moduleSpecifiers }} = await import({json.dumps(rewire)});"
            "const items = JSON.parse(readFileSync(0, 'utf8')); const out = {read: 0, refused: 0, miss: []};"
            f"{_V8_REQUESTS_JS}"
            "for (const [name, src] of items) { const v8 = v8Requests(new vm.SourceTextModule(src))"
            ".map(r => r.replace(/[?#].*$/, '')); let ours;"
            "try { ours = new Set(moduleSpecifiers(src, name)); } catch (e) { if (e.constructor.name !== 'ModuleFormError')"
            " throw e; out.refused++; continue; } out.read++;"
            "const m = v8.filter(x => !ours.has(x)); if (m.length) out.miss.push([name, m]); }"
            "console.log(JSON.stringify(out));")
    root = C.DIFF_DIR.parents[1]
    items = [[f, (root / f).read_text(encoding="utf-8")] for f in files]
    items += [[f"form:{k}", v] for k, v in JS_READ_FORMS.items()]
    r = _v8_node(code, items)
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout)
    assert out["miss"] == [] and out["read"] >= 100 + len(JS_READ_FORMS), out


def test_module_closure_carries_a_helper_extracted_from_the_list_buffer_shim(tmp_path):
    """Dependency-growth control of the shim copies (test_gradio_callback_shim_err.py, test_a4r_boundary.py; Codex r1
    SHOULD-FIX RCA:98): a helper extracted from pythscribe/ffi/list_buffer.mjs is in the derived copy set."""
    shim = C.DIFF_DIR.parents[1] / "pythscribe" / "ffi" / "list_buffer.mjs"
    (tmp_path / "ffi").mkdir()
    (tmp_path / "ffi" / "list_buffer.mjs").write_text("import { h } from \"./_shim_helper.mjs\"; void h;\n"
                                                     + shim.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "ffi" / "_shim_helper.mjs").write_text("export const h = 1;\n", encoding="utf-8")
    r = _closure_in(tmp_path, "ffi/list_buffer.mjs")
    assert r.returncode == 0 and json.loads(r.stdout) == ["ffi/_shim_helper.mjs", "ffi/list_buffer.mjs"], r.stdout + r.stderr


def test_module_closure_of_the_shipped_run_mjs():
    """The copied entry of V-HASHSEED: its closure is its real import graph (the one DIFFKIT grew by rewire.mjs)."""
    got = _module_closure(C.DIFF_DIR / "run.mjs")
    want = {(C.DIFF_DIR / f"{n}.mjs").relative_to(C.DIFF_DIR.parents[1]).as_posix() for n in ("run", "rewire", "oracle_python")}
    assert want <= set(got), got


def test_commit_rows_become_ratcheted_corpus_rows(tmp_path):
    """`commit` writes generated rows as permanent corpus.d rows that run.mjs's OWN ratchet then holds (a scratch copy
    of tests/differential: the MANIFEST pin, the lanes each row names); a pinned case is refused, never dropped."""
    import shutil
    import commit as COMMIT
    d = tmp_path / "tests" / "differential"
    d.mkdir(parents=True)
    # relfix: run.mjs's in-repo module closure comes from the ONE derivation (rewire.mjs localModuleClosure), never a
    # hand list, so a new import in run.mjs reaches this copy with no edit here.
    for rel in _module_closure(C.DIFF_DIR / "run.mjs"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(C.DIFF_DIR.parents[1] / rel, tmp_path / rel)
    shutil.copy(C.DIFF_DIR / "cpython_corpus.json", d / "cpython_corpus.json")
    shutil.copytree(C.DIFF_DIR / "corpus.d", d / "corpus.d")
    cs = C.collect([C.case("a", "(1 + 1)", lanes=("compile", "run")), C.case("b", "(2 ** 70)")])
    COMMIT.write("ctl_gen", COMMIT.rows_for("ctl_gen", cs), d / "corpus.d")
    out = tmp_path / "rows.json"
    r = subprocess.run(["node", str(d / "run.mjs"), "--list-rows", str(out)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    rows = {x["id"]: x for x in json.loads(out.read_text(encoding="utf-8"))["rows"]}
    assert rows["ctl_gen.a"]["lanes"] == ["compile", "run"] and rows["ctl_gen.b"]["expr"] == "(2 ** 70)"
    m = json.loads((d / "corpus.d" / "MANIFEST.json").read_text(encoding="utf-8"))
    m["corpora"]["ctl_gen.json"]["rows"] = 3  # a drifted pin: run.mjs's ratchet is RED
    (d / "corpus.d" / "MANIFEST.json").write_text(json.dumps(m), encoding="utf-8")
    r = subprocess.run(["node", str(d / "run.mjs"), "--list-rows", str(out)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 1 and "MANIFEST.json pins 3" in r.stderr, r.stdout + r.stderr
    pinned = C.collect([C.case("p", "1", pins={"compile": {"reason": "r", "obs": J.observe(1)}})])
    with pytest.raises(C.DiffkitError, match="pinned"):
        COMMIT.rows_for("ctl_gen", pinned)
    with pytest.raises(C.DiffkitError, match="pinned"):
        COMMIT.rows_for("ctl_gen", C.collect([C.case("r", "1", lanes=("run",))]))


def test_program_stdout_is_observed_and_never_swallows_the_protocol(tmp_path):
    """A setup that prints with `end=''` (corpus.d/e3_str_format.json `e3_print_empty_end`) must neither swallow the
    protocol line nor go unobserved: the program's own stdout is a judged `#stdout` record on every side (run.mjs
    compares a row's whole stdout), and a lane whose stdout differs is RED."""
    setup = "print('x', end='')\nprint('y', end='|')"
    cs = C.collect([C.case("e3", "0", setup=setup, lanes=("compile", "run"))])
    want, got = C.run_cases(cs, [head()], tmp_path)
    assert C.same(want["e3"], ran(dict(J.observe(0), **{"is": []}))) and C.same(want["e3#stdout"], ran(J.observe("xy|"))), want
    red, n = C.gate_head(C.with_stdout(cs), want, got, "head")
    assert red == [] and n["equal"] == 4, (red, n)
    got[("head", "run")]["e3#stdout"] = ran(J.observe("xy"))
    red, n = C.gate_head(C.with_stdout(cs), want, got, "head")
    assert [(c.id, lane) for c, lane, *_ in red] == [("e3#stdout", "run")]


# ---------------------------------------------------------------------------------------- observations inside a row
def _lost_verdict(tmp: Path, w_val, m_val, h_val, declare=True, raises=False):
    """One row: CPython observes `w_val`, main `m_val`, the head `h_val` (or raises it); the head observation is
    DECLARED intended (the most a declaration can do). -> (why, counts)."""
    w, m = J.observe(w_val), J.observe(m_val)
    h = J.observe_call(lambda: (_ for _ in ()).throw(h_val)) if raises else J.observe(h_val)
    (tmp / "m.json").write_text(json.dumps(doc("main", [("x", "compile", w, m)])), encoding="utf-8")
    (tmp / "h.json").write_text(json.dumps(doc("head", [("x", "compile", w, h)])), encoding="utf-8")
    (tmp / "i.json").write_text(json.dumps({"intended": [{"id": "x", "lane": "compile", "reason": "declared", "obs": ran(h)}]
                                            if declare else []}), encoding="utf-8")
    rows, counts = C.compare_results(C.load_results(tmp / "m.json"), C.load_results(tmp / "h.json"),
                                     C.load_intended(tmp / "i.json"))
    return C.compare_verdict(counts, len(rows)), counts


LOST_RED = {
    # the two planted rows the row rule passed: a row main has wrong in ONE leaf loses another
    "mixed-row": ([True, "correct"], [True, "oldwrong"], [False, "oldwrong"]),
    "shape-change": ([1, 2], [1, 9], [8]),
    "one-fixed-one-lost": ([1, 2, 3], [1, 9, 3], [1, 2, 8]),
    "deletion": ([1, 2, 3], [1, 2, 9], [1, 9]),
    "insertion": ([1, 2], [1, 2, 9], [7, 1, 9]),
    "reordering": ([1, 2, 3], [1, 2, 9], [2, 1, 9]),
    "reordering-and-length": ([1, 2, 3], [1, 2, 3, 9], [3, 2, 1]),
    "nested": ([[1, 2], [3]], [[1, 2], [9]], [[1, 8], [9]]),
    "dict-value": ({"a": 1, "b": 2}, {"a": 1, "b": 9}, {"a": 7, "b": 9}),
    "type-of-a-leaf": ([1, 2], [1, 9], [I(1), 9]),  # the same text, another type: a typed value is ONE leaf
    "cells-in-one-string": (repr(["True", "a"]), repr(["True", "b"]), repr(["False", "b"])),
    "cells-in-one-string-shape": (repr(["1", "2"]), repr(["1", "9"]), repr(["8"])),
    "container-to-scalar": ([1, 2], [1, 9], 5),
}
LOST_GREEN = {
    "another-wrong-value": ([True, "correct"], [True, "oldwrong"], [True, "newwrong"]),
    "insertion-nothing-lost": ([1, 2, 3], [1, 9, 3], [1, 8, 7, 3]),
    "deletion-nothing-lost": ([1, 2, 3], [1, 9, 3], [1, 3]),
    "one-fixed-one-still-wrong": ([1, 2, 3], [9, 9, 3], [1, 8, 3]),
    "cells-in-one-string": (repr(["True", "a"]), repr(["True", "b"]), repr(["True", "c"])),
    # CPython's leaf is a plain string; main's wrong value happens to be the text of a list: main has no part of it right
    "leaf-against-list-text": (["abc", 1], ["[]", 1], ["xyz", 1]),
}


@pytest.mark.parametrize("name", sorted(LOST_RED))
def test_lost_observation_inside_a_changed_row_is_red_whatever_is_declared(tmp_path, name):
    """A changed row whose merge-base observation differs from CPython in one leaf says nothing about its other
    leaves: a leaf main has right and the head has not is a REGRESSION, and a declaration of the row does not cover
    it. Sequences that changed length are aligned, never skipped."""
    why, counts = _lost_verdict(tmp_path, *LOST_RED[name])
    assert counts["REGRESSION"] == 1 and counts["INTENDED"] == 0 and counts["lost-observations"] >= 1, (why, counts)
    assert any("lost on the head" in x for x in why), why


@pytest.mark.parametrize("name", sorted(LOST_GREEN))
def test_changed_row_with_no_lost_observation_needs_its_declaration_and_passes_with_it(tmp_path, name):
    """The paired GREEN: every leaf the head has wrong was wrong on main too. Declared: INTENDED, green. Not
    declared: still a REGRESSION (the declaration is what classifies a changed row), with nothing lost."""
    why, counts = _lost_verdict(tmp_path, *LOST_GREEN[name])
    assert why == [] and counts["INTENDED"] == 1 and counts["lost-observations"] == 0, (why, counts)
    why, counts = _lost_verdict(tmp_path, *LOST_GREEN[name], declare=False)
    assert counts["REGRESSION"] == 1 and counts["lost-observations"] == 0 and why, (why, counts)


def test_lost_observation_when_the_head_raises_and_through_the_cli(tmp_path):
    why, counts = _lost_verdict(tmp_path, [1, 2], [1, 9], ValueError("x"), raises=True)
    assert counts["REGRESSION"] == 1 and counts["lost-observations"] >= 1 and why, (why, counts)
    _lost_verdict(tmp_path, *LOST_RED["mixed-row"])
    r = cli("compare", tmp_path / "m.json", tmp_path / "h.json", "--intended", tmp_path / "i.json")
    assert r.returncode == 1 and "LOST at" in r.stdout and "RED" in r.stdout, r.stdout + r.stderr
    _lost_verdict(tmp_path, *LOST_GREEN["another-wrong-value"])
    r = cli("compare", tmp_path / "m.json", tmp_path / "h.json", "--intended", tmp_path / "i.json")
    assert r.returncode == 0 and "GREEN" in r.stdout and "LOST at" not in r.stdout, r.stdout + r.stderr


def test_lost_observation_leaves_and_alignment():
    """The leaf rule itself: paths are CPython's; a set is never the unit (order and position count)."""
    w, m = J.observe([1, 2, 3]), J.observe([1, 2, 9])
    assert C.lost_observations(w, m, J.observe([2, 1, 9])) != [], "the same elements in another order are lost"
    assert C.lost_observations(w, m, J.observe([1, 2, 8])) == []
    assert C.lost_observations(w, w, w) == [] and C.lost_observations(w, m, m) == []
    assert C._align([1, 2, 3], [1, 3]) == [(0, 0), (2, 1)] and C._align([1, 2], [9, 1, 2]) == [(0, 1), (1, 2)]
    assert C._align([1, 2, 3], [1, 9, 8, 3]) == [(0, 0), (2, 3)], "a gap of two lengths pairs nothing"
    assert C._align([1, 2, 3, 4], [1, 9, 8, 4, 5]) == [(0, 0), (1, 1), (2, 2), (3, 3)], "a same-length gap pairs by position"
    with pytest.raises(C.DiffkitError, match="too large to align"):
        C._align(list(range(3000)), list(range(2999)))
    harness = C.harness_obs("<missing>", "x")
    assert C.lost_observations(w, m, harness) != [] and C.lost_observations(w, harness, harness) == []


# ---------------------------------------------------------------------------- coverage across the copies of one text
COPY_FN = FIXTURE.replace("  /* c8 ignore next 3 */ // istanbul ignore next\n", "").replace("export ", "")


def _copies_cov(tmp: Path, lib_calls, copy_calls, copy_text=COPY_FN, copy_name="pyths_prog.mjs", keep=False,
                inline="same"):
    """The tree script `fixture.mjs` (run with `lib_calls`) and ANOTHER script holding a function `target` (run with
    `copy_calls`): `pyths_prog.mjs`, the name of the program `pyths run` inlines the runtime into, removed after its
    run as `pyths run` removes it (unless `keep`). `inline`: what materializing that program again gives."""
    tmp.mkdir()
    lib = tmp / "fixture.mjs"
    write_js(lib, "export " + COPY_FN)
    main = tmp / "main.mjs"
    write_js(main, f"import {{ target }} from {lib.as_uri()!r};\n" + "".join(f"target({c});\n" for c in lib_calls))
    cov = tmp / "v8"
    env = dict(os.environ, NODE_V8_COVERAGE=str(cov / "a"))
    subprocess.run(["node", str(main)], check=True, env=env, timeout=60)
    if copy_calls is not None:
        (tmp / "run").mkdir()
        prog = tmp / "run" / copy_name
        text = "// the inlined program\n" + copy_text + "".join(f"target({c});\n" for c in copy_calls)
        write_js(prog, text)
        subprocess.run(["node", str(prog)], check=True, env=dict(os.environ, NODE_V8_COVERAGE=str(cov / "b")), timeout=60)
        if not keep:
            prog.unlink()
    give = {"same": lambda f: text, "none": None, "fails": lambda f: None,
            "other": lambda f: text.replace('"neg"', '"NEG"')}[inline] if copy_calls is not None else None
    return COV.analyze(cov, [{"script": "fixture.mjs", "function": "target"}], tmp, inline=give)[0]


def test_coverage_credits_a_byte_identical_copy_and_only_that(tmp_path):
    """A runtime function ships as several copies of one text; an arm only the inlined copy runs was never credited
    to the function. A copy is credited when -- and only when -- its text is the target's, byte for byte."""
    t = _copies_cov(tmp_path / "a", [1, 0], [-1])
    assert t["verdict"] == "GREEN" and t["copies"] == 1 and t["foreign"] == 0, t  # the `neg` arm ran in the copy only
    # the paired REDs: each way the copy can fail to be evidence
    t = _copies_cov(tmp_path / "b", [1, 0], None)
    assert t["verdict"].startswith("RED") and any("neg" in s for _l, s in t["uncovered"]), t  # the copy (its lane) dropped
    t = _copies_cov(tmp_path / "c", [1, 0], [1])
    assert t["verdict"].startswith("RED") and t["copies"] == 1, t  # a block NO copy runs stays uncovered
    t = _copies_cov(tmp_path / "d", [1, 0], [-1], inline="none")
    assert t["verdict"].startswith("RED") and t["copies"] == 0 and t["foreign"] == 1, t  # not verified: not credited
    t = _copies_cov(tmp_path / "e", [1, 0], [-1], inline="fails")
    assert t["verdict"].startswith("RED") and t["copies"] == 0, t  # the program cannot be materialized
    t = _copies_cov(tmp_path / "f", [1, 0], [-1], inline="other")
    assert t["verdict"].startswith("RED") and t["copies"] == 0 and t["foreign"] == 1, t  # same length, another text
    t = _copies_cov(tmp_path / "g", [1, 0], [-1], copy_text=COPY_FN.replace('"neg"', '"negative"'))
    assert t["verdict"].startswith("RED") and t["copies"] == 0 and t["foreign"] == 1, t  # another length
    # the target's text somewhere in the program (a comment) beside a `target` of another length: the FUNCTION is not it
    t = _copies_cov(tmp_path / "l", [1, 0], [-1], copy_text="/*\n" + COPY_FN + "*/\n" + COPY_FN.replace('"neg"', '"negative"'))
    assert t["verdict"].startswith("RED") and t["copies"] == 0 and t["foreign"] == 1, t
    # a copy whose source is on disk (the vendored payload) is compared directly: no materialization is asked
    t = _copies_cov(tmp_path / "h", [1, 0], [-1], copy_name="vendored.mjs", keep=True, inline="none")
    assert t["verdict"] == "GREEN" and t["copies"] == 1, t
    t = _copies_cov(tmp_path / "i", [1, 0], [-1], copy_name="vendored.mjs", keep=True, inline="none",
                    copy_text=COPY_FN.replace('"neg"', '"NEG"'))
    assert t["verdict"].startswith("RED") and t["copies"] == 0 and t["foreign"] == 1, t
    # a program that is not the inlined one and cannot be read is never asked about
    t = _copies_cov(tmp_path / "j", [1, 0], [-1], copy_name="other_prog.mjs")
    assert t["verdict"].startswith("RED") and t["copies"] == 0 and t["foreign"] == 0, t
    # the whole text is the unit: with no copy at all the gate is what it was
    t = _copies_cov(tmp_path / "k", [1, -1, 0], None)
    assert t["verdict"] == "GREEN" and t["copies"] == 0, t


def test_coverage_reports_are_per_work_directory_and_the_inlined_program_is_materialized(tmp_path):
    """The live half: a `run`-lane row's coverage report names its work directory, and the program `pyths run`
    inlined for it is produced again without running it."""
    gen = write_gen(tmp_path, "def cases():\n    yield diffkit.case('a', 'len([1, 2])', lanes=('run',))\n")
    cases = C.load_generator(gen)[1]
    cov = tmp_path / "v8"
    b = C.make_build("head", str(PYTHS), str(REPO))
    C.run_cases(cases, [C.dataclasses.replace(b, env=b.env + (("NODE_V8_COVERAGE", str(cov)),))], tmp_path / "work")
    reports = sorted(cov.glob("*/coverage-*.json"))
    assert reports and all((r.parent / C.COV_WORK_MARKER).is_file() for r in reports), list(cov.rglob("*"))
    text = next(filter(None, (COV.inline_program(r, b) for r in reports)), None)
    assert text is not None and "function pyLen(" in text and "dk|" in text, (text or "")[:200]
    assert COV.inline_program(tmp_path / "nowhere" / "coverage-1.json", b) is None
