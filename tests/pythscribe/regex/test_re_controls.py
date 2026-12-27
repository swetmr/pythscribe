"""R0.4 -- the runner's paired controls (spec 25-09-26-lib-regex, validation 3.1): C-12 the collection-count assertion
(`tests/pythscribe/_collection_guard.py`, asserted from OUTSIDE this directory by `tests/pythscribe/conftest.py`: the
directory dropped by a conftest-level ignore, one file ignored, SPOT / XFAIL / DEFERRED rows deleted, a skip added ->
`collected n < expected m` / a named skip), C-13 the oracle disabled under PYTHSCRIBE_REQUIRE_ORACLE=1 (a named
failure, never a pass on pinned literals), C-14 the runner's encoder made non-injective (the echo self-check names the
colliding pair `'\\r1'` / `'\\xd1'`).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(REPO / "tests" / "pythscribe" / "unicode"))
sys.path.insert(0, str(REPO / "tests" / "conformance"))
import conftest  # noqa: E402

import _collection_guard as G  # noqa: E402
import _oracle as O  # noqa: E402
import _re_shipped as J  # noqa: E402
import _re_spots_xfail as XF  # noqa: E402
import spawn  # noqa: E402  (the ONE capped spawner)

GUARD_HEADER = "C-12 regex collection-count assertion"


def _pytest(args, tmp_path: Path | None = None, plugin: str | None = None, require: bool = False):
    """One capped pytest child over the REAL tree (cwd = the repo root); `plugin` = the mutant's source, loaded with
    `-p` exactly as a conftest's hooks would be. Returns (rc, stdout + stderr)."""
    env = os.environ | {"PYTHSCRIBE_REQUIRE_ORACLE": "1" if require else ""}
    env.pop("PYTEST_ADDOPTS", None)
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args]
    if plugin is not None:
        assert tmp_path is not None
        (tmp_path / "c12_mutant_plugin.py").write_text(plugin, encoding="utf-8")
        env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), str(HERE), env.get("PYTHONPATH", "")])
        cmd += ["-p", "c12_mutant_plugin"]
    rc, out, err = spawn.run_capped(cmd, cwd=str(REPO), env=env, timeout=900)
    return rc, out + err


def _collected(out: str) -> int:
    m = re.search(r"(\d+) tests? collected", out)
    assert m, out[-3000:]
    return int(m.group(1))


def test_c12_collection_count_green():
    """The real directory: the guard is silent and the count is exactly the literal table's total (390 SPOT rows,
    280 of them strict-xfail (SWEEP18B R3 A97: was 284; SWEEP18B R2 A63: was 293; SWEEP18B A38: was 318; RELPREP2: was 324), 12 DEFERRED groups); `-k` deselection does not shrink it (deselected still count)."""
    rc, out = _pytest(["--collect-only", str(HERE)])
    assert rc == 0 and GUARD_HEADER not in out, out[-3000:]
    assert _collected(out) == sum(G.REGEX_FILES.values())
    assert (G.SPOT_ROWS, G.SPOT_XFAIL, G.DEFERRED_GROUPS) == (390, 280, 12)
    assert len(XF.XFAIL) == G.SPOT_XFAIL
    rc, out = _pytest(["--collect-only", str(HERE), "-k", "c13"])
    assert rc == 0 and GUARD_HEADER not in out, out[-3000:]
    # a single file (a deliberately narrowed run) is out of the guard's scope
    rc, out = _pytest(["--collect-only", str(HERE / "test_re_controls.py")])
    assert rc == 0 and GUARD_HEADER not in out, out[-3000:]


# the spec's own C-12 mutant (validation 3.1): the directory dropped from collection at the conftest level. A conftest's
# `collect_ignore_glob = ["regex/*"]` is implemented by pytest's `pytest_ignore_collect`; this plugin is that hook.
IGNORE_DIR = '''
from pathlib import Path
import os
REGEX = os.path.normcase(str(Path(%r).resolve()))
def pytest_ignore_collect(collection_path, config):
    p = os.path.normcase(str(Path(collection_path).resolve()))
    if p == REGEX or p.startswith(REGEX + os.sep):
        return True
    return None
''' % str(HERE)


def test_c12_conftest_drop_of_the_directory_is_red(tmp_path):
    """CONTROL C-12 (the spec's mutant): tests/pythscribe/regex dropped from collection at the conftest level -> the
    OUTSIDE guard fails with `collected 0 < expected <m>` (the drop no longer takes the assertion with it)."""
    rc, out = _pytest(["--collect-only", str(HERE)], tmp_path, IGNORE_DIR)
    want = sum(G.REGEX_FILES.values())
    assert rc == 1 and GUARD_HEADER in out and f"tests/pythscribe/regex: collected 0 < expected {want}" in out, out[-3000:]


@pytest.mark.parametrize("name", ["test_sre_structural.py", "test_sre_provenance.py", "test_re_spots.py"])
def test_c12_one_ignored_file_is_red(name):
    """CONTROL C-12: one gate file ignored (r1 B1 (b): V-S5 / V-S6 vanished unseen under the old floor) -> the guard
    names the file and its literal count."""
    rc, out = _pytest(["--collect-only", str(HERE), f"--ignore={HERE / name}"])
    assert rc == 1 and f"tests/pythscribe/regex/{name}: collected 0 < expected {G.REGEX_FILES[name]}" in out, out[-3000:]


DELETE_ROWS = '''
import _re_spots as SP, _re_spots_xfail as XF
MODE = %r
def pytest_configure(config):
    if MODE == "agreeing":       # one agreeing (non-xfail) row deleted
        rid = next(r["id"] for r in SP.ROWS if r["id"] not in XF.XFAIL)
        SP.ROWS[:] = [r for r in SP.ROWS if r["id"] != rid]
    elif MODE == "xfail":        # one xfail row deleted together with its XFAIL entry
        rid = next(iter(XF.XFAIL))
        SP.ROWS[:] = [r for r in SP.ROWS if r["id"] != rid]
        del XF.XFAIL[rid]
    elif MODE == "deferred":     # one DEFERRED group deleted
        del SP.DEFERRED[-1]
'''


@pytest.mark.parametrize("mode,line", [
    ("agreeing", "SPOT rows (test_spot): collected 389 < expected 390"),
    ("xfail", "strict-xfail SPOT rows: collected 279 < expected 280"),
    ("deferred", "DEFERRED groups (test_deferred_group): collected 11 < expected 12"),
])
def test_c12_deleted_rows_are_red(tmp_path, mode, line):
    """CONTROL C-12 (r1 B1 (c)): a SPOT row, an XFAIL row with its entry, or a DEFERRED group deleted from the tables
    -> the literal counts (which do not move with the tables) name the drop."""
    rc, out = _pytest(["--collect-only", str(HERE)], tmp_path, DELETE_ROWS % mode)
    assert rc == 1 and line in out, out[-3000:]


SKIP_MARK = '''
import pytest
def pytest_collection_modifyitems(config, items):
    for it in items:
        if "regex" in it.nodeid and "test_re_node_units" in it.nodeid:
            it.add_marker(pytest.mark.skip(reason="conftest skip"))
'''

SKIP_AT_SETUP = '''
import pytest
@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    if "test_re_node_units" in item.nodeid:
        pytest.skip("conftest skip at setup")
'''


def test_c12_conftest_skip_marker_is_red(tmp_path):
    """CONTROL C-12 (the "conftest skip" reading): a skip marker added to regex items keeps the count but is named."""
    rc, out = _pytest(["--collect-only", str(HERE)], tmp_path, SKIP_MARK)
    assert rc == 1 and "test_re_node_units.py::test_re_node_unit_files_pass: carries a skip marker" in out, out[-3000:]


def test_c12_runtime_skip_under_require_oracle_is_red(tmp_path):
    """CONTROL C-12: a skip raised at setup (count intact) under PYTHSCRIBE_REQUIRE_ORACLE=1 -> the session is RED and
    names the skipped test; the same run without REQUIRE_ORACLE stays a plain skip."""
    args = [str(HERE), "-k", "test_re_node_unit_files_pass"]
    rc, out = _pytest(args, tmp_path, SKIP_AT_SETUP, require=True)
    assert rc == 1 and "SKIPPED under PYTHSCRIBE_REQUIRE_ORACLE=1" in out and "test_re_node_unit_files_pass" in out, \
        out[-3000:]
    rc, out = _pytest(args, tmp_path, SKIP_AT_SETUP, require=False)
    assert rc == 0 and "1 skipped" in out, out[-3000:]


def test_c13_oracle_disabled_is_a_named_failure(monkeypatch):
    """CONTROL C-13: the 3.14.7 oracle hidden under PYTHSCRIBE_REQUIRE_ORACLE=1 -> `require_oracle` FAILS with its named
    message (the runner never falls back to pinned literals or the running interpreter)."""
    monkeypatch.setattr(conftest, "REQUIRE_ORACLE", True)
    monkeypatch.setenv(O.HIDE_ENV, "3.14")
    O._probe.cache_clear()
    with pytest.raises(pytest.fail.Exception) as ei:
        O.oracle("3.14")
    assert "CPython 3.14.7 (the pinned 3.14) is not available" in str(ei.value) and "required oracle" in str(ei.value)
    with pytest.raises(pytest.fail.Exception):
        J.run_rows([{"id": "x", "op": ("search", "a", "", "a", None)}])
    monkeypatch.delenv(O.HIDE_ENV)
    O._probe.cache_clear()


def test_c13_oracle_present_is_green():
    assert O.oracle("3.14")


def test_c14_non_injective_encoder_is_red():
    """CONTROL C-14 (r1 S4): the encoder made `\\u` + variable-length hex -> the echo self-check names the colliding pair."""
    J.echo_self_check(J.ECHO_PAIR, J.ENCODER_SRC)  # green
    with pytest.raises(AssertionError, match=r"not injective: '\\r1' and '\\xd1'"):
        J.echo_self_check(J.ECHO_PAIR, J.ENCODER_SRC_MUTANT)


def test_c14_echo_compares_against_the_harness_not_cpython():
    """V-J0: the echo expected string is harness-computed; a shipped encoding that disagrees is named."""
    strings = ["a", "\r1", "\xd1", "\U0001f600"]
    enc = J.harness_encoder()
    shipped = {f"H-echo-{i}": "L(s:" + enc(s) + ",s:''" + ")" for i, s in enumerate(strings)}
    J.echo_self_check(strings, J.ENCODER_SRC, shipped)
    shipped["H-echo-1"] = "L(s:'\\ud1',s:'')"
    with pytest.raises(AssertionError, match=r"echo '\\r1': shipped"):
        J.echo_self_check(strings, J.ENCODER_SRC, shipped)


def test_c15_shipped_side_probes_only_admitted_flags():
    """C-15 (RCA_sweep18 A12): the shipped side probes exactly the flag names `admission/inclusion.json` A["re"] admits
    (read from the table, not a list in the runner): a planted table that admits `A` makes the runner probe it, one that
    admits nothing makes it probe nothing; CPython's side probes every flag."""
    import json

    table = json.loads((REPO / "admission" / "inclusion.json").read_text(encoding="utf-8"))
    admitted = set(table["A"]["re"])
    assert J.shipped_flag_names() == tuple(n for n in J.FLAG_NAMES if n in admitted)
    assert set(J.FLAG_NAMES) - set(J.shipped_flag_names()), "every flag admitted: the probe split is moot"
    assert "A" in J.shipped_flag_names({"A": {"re": [*admitted, "A"]}})
    assert J.shipped_flag_names({"A": {"re": []}}) == ()
    cp = J.emit_program([{"id": "x", "op": ("search", "a", "", "a", None)}])
    for n in J.FLAG_NAMES:
        assert f'"{n}": getattr(re, "{n}", None)' in cp


def test_c15_probing_a_refused_flag_kills_the_shipped_program(tmp_path):
    """C-15 paired control: the pre-fix prologue (every flag probed) on the shipped binary dies with the LINC refusal
    before its first row (RED); the admitted-only prologue completes and the row needing a refused flag scores the
    measured `EXC:AttributeError`."""
    refused = [n for n in J.FLAG_NAMES if n not in J.shipped_flag_names()]
    assert refused
    rows = [{"id": "ok", "op": ("search", "a", "", "a", None)}, {"id": "rf", "op": ("search", "a", refused[0], "a", None)}]
    pyths = O.pyths_bin()

    def run(probe):
        p = tmp_path / f"p{len(probe)}.ps"
        p.write_text(J.emit_program(rows, J.ENCODER_SRC, probe, J.shipped_match_attrs()), encoding="ascii", newline="\n")
        rc, out, err = J._child([pyths, "--quiet", "run", str(p)], tmp_path)
        return rc, J.parse_out(out), err

    rc, (res, done), err = run(J.FLAG_NAMES)
    assert rc != 0 and not done and not res and "LINC:A:re." in err, (rc, res, err[-400:])
    rc, (res, done), err = run(J.shipped_flag_names())
    assert rc == 0 and done, (rc, err[-400:])
    assert res["ok"].startswith("M(") and res["rf"] == "EXC:AttributeError:'module re has no attribute " + refused[0] + "'", res


def test_c16_shipped_side_reads_only_admitted_match_attributes():
    """C-16 (RCA_sweep18 A38): `norm` reads on the shipped side exactly the Match attributes `admission/inclusion.json`
    T["re.Match"] admits (read from the table): a planted table that admits `regs` makes the runner read it, one that
    admits nothing makes it read none; CPython's side reads every one."""
    import json

    table = json.loads((REPO / "admission" / "inclusion.json").read_text(encoding="utf-8"))
    admitted = set(table["T"]["re.Match"])
    assert J.shipped_match_attrs() == tuple(n for n in J.MATCH_ATTRS if n in admitted)
    assert set(J.MATCH_ATTRS) - set(J.shipped_match_attrs()), "every attribute admitted: the split is moot"
    assert "regs" in J.shipped_match_attrs({"T": {"re.Match": [*admitted, "regs"]}})
    assert J.shipped_match_attrs({"T": {"re.Match": []}}) == ()
    cp = J.emit_program([{"id": "x", "op": ("search", "a", "", "a", None)}])
    assert "MATTRS = {" + ", ".join(f'"{n}": True' for n in J.MATCH_ATTRS) + "}" in cp


def test_c16_reading_a_refused_match_attribute_kills_the_shipped_program(tmp_path):
    """C-16 paired control: the pre-fix renderer (every Match attribute read) on the shipped binary dies with the LINC
    refusal at the first Match row (RED); the admitted-only renderer completes and renders a refused attribute `?`, as
    CPython's side renders an absent one."""
    refused = [n for n in J.MATCH_ATTRS if n not in J.shipped_match_attrs()]
    assert refused
    rows = [{"id": "ok", "op": ("search", "a", "", "a", None)}]
    pyths = O.pyths_bin()

    def run(attrs):
        p = tmp_path / f"m{len(attrs)}.ps"
        p.write_text(J.emit_program(rows, J.ENCODER_SRC, J.shipped_flag_names(), attrs), encoding="ascii", newline="\n")
        rc, out, err = J._child([pyths, "--quiet", "run", str(p)], tmp_path)
        return rc, J.parse_out(out), err

    rc, (res, done), err = run(J.MATCH_ATTRS)
    assert rc != 0 and not done and "LINC:T:re.Match." in err, (rc, res, err[-400:])
    rc, (res, done), err = run(J.shipped_match_attrs())
    assert rc == 0 and done, (rc, err[-400:])
    assert res["ok"].startswith("M(") and res["ok"].count("s:'?'") == len(refused), res


def test_c17_a_linc_refused_row_is_peeled_and_only_it(tmp_path):
    """C-17 (RCA_sweep18 A38): a row whose subject is a name LINC refuses (`m.lastindex`) ends the shipped batch at that
    row (RED before: the whole spot family died); the runner peels exactly that row (`REFUSED:<key>`, confirmed by
    running it alone) and keeps every other row's outcome."""
    rows = [{"id": "ok", "op": ("search", "a", "", "a", None)},
            {"id": "rf", "op": ("attrs", "(a)", "", "a", None)},
            {"id": "ok2", "op": ("search", "b", "", "b", None)}]
    pyths = O.pyths_bin()
    p = tmp_path / "batch.ps"
    p.write_text(J.emit_program(rows, J.ENCODER_SRC, J.shipped_flag_names(), J.shipped_match_attrs()),
                 encoding="ascii", newline="\n")
    rc, out, err = J._child([pyths, "--quiet", "run", str(p)], tmp_path)
    res, done = J.parse_out(out)
    assert rc != 0 and not done and list(res) == ["ok"] and "LINC:T:re.Match.lastindex" in err, (rc, res, err[-300:])
    got = J.run_rows(rows)["pyths"]
    assert got["rf"] == "REFUSED:LINC:T:re.Match.lastindex", got
    assert got["ok"] == res["ok"] and got["ok2"].startswith("M("), got


def test_c17_control_a_row_that_dies_otherwise_is_not_peeled(tmp_path, monkeypatch):
    """C-17 paired control: peeling is only for a row that ALONE dies on a LINC refusal; a batch whose culprit dies
    for another reason alone stays a HarnessFailure (fail-closed)."""
    rows = [{"id": "ok", "op": ("search", "a", "", "a", None)}, {"id": "rf", "op": ("attrs", "(a)", "", "a", None)}]
    real = J._child

    def child(argv, cwd):
        rc, out, err = real(argv, cwd)
        if "peel_one" in str(argv[-1]):
            return 1, "", "Error: something else"
        return rc, out, err

    monkeypatch.setattr(J, "_child", child)
    with pytest.raises(J.HarnessFailure, match="alone it does not die on a LINC refusal"):
        J.run_rows(rows)
