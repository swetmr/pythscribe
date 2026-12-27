"""prod_exec channel B, the FAST merged path (`prod_exec.b_selection` / `channel_b` / `b_exclusion_problems`).

Channel B used one `llvm-cov export` per per-tag profile (~8.5 h for the corpus); it is now one merge + one export
per tier. The mechanism under test is the SELECTION (which per-tag profiles a merge takes) and the conservative
evidence rule; `regions.merged_counts` is stubbed here by an exact model of a merge (counters SUM over the inputs,
a region's count is a counter EXPRESSION of them -- `entry - taken` -- clamped below at 0), so the tests run without
an instrumented binary. The real-binary twin is the CONTROL check prod_exec runs on `prod_exec_ctl` every run.

SPOTs: an executed function's profile and an executing module's phase profiles are selected; a region whose two
counters fell into two different tags (a checkpoint boundary) is evidenced by the sum, not by a lone tag.
Paired controls (RED if the mechanism is wrong): the profile of an UNEXECUTED function is excluded and its units
stay unevidenced -- with the `b-select-unexecuted` lever the same run credits them and the exclusion control
reports it; a module with no executed call contributes nothing; the per-tag reading of the boundary region is the
spurious positive the merge removes.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "differential" / "wasm_net"))

import prod_exec as PE  # noqa: E402

# per profile file stem -> {counter: value}; a unit's count is an expression over counters
COUNTERS: dict[str, dict[str, int]] = {}
UNITS = {
    "u_called": lambda c: c["called"],            # emitted only for the called function
    "u_uncalled": lambda c: c["uncalled"],        # emitted only for the uncalled function
    "u_module": lambda c: c["mod"],               # a module phase
    "u_boundary": lambda c: c["b_entry"] - c["b_taken"],  # entry in __module_pre__, taken branch in __module_post__
}


def _fake_merged_counts(pyths, profiles, out_profdata, span_index):
    tot: dict[str, int] = defaultdict(int)
    for p in profiles:
        for k, v in COUNTERS[Path(p).stem.split("@", 1)[-1]].items():
            tot[k] += v
    out = {}
    for u, f in UNITS.items():
        n = max(0, f(tot))
        if n > 0:
            out[u] = n
    if profiles:
        Path(out_profdata).parent.mkdir(parents=True, exist_ok=True)  # as the real merged_counts
        Path(out_profdata).write_text("merged", encoding="utf-8")
        COUNTERS[Path(out_profdata).stem] = dict(tot)  # a merged file can be merged again (the union)
    return out


class _Fn:
    def __init__(self, name):
        self.name = name


class _Mod:
    def __init__(self, name, fns):
        self.name, self.fns = name, [_Fn(f) for f in fns]


class _Res:
    def __init__(self, mod, executed):
        self.mod, self.executed = mod, defaultdict(int, executed)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(PE.R, "merged_counts", _fake_merged_counts)
    monkeypatch.setattr(PE, "MUTANT", "")
    COUNTERS.clear()
    COUNTERS.update({
        "pe_called": {"called": 3}, "pe_uncalled": {"uncalled": 1},
        "__module_pre__": {"mod": 1, "b_entry": 2}, "__module_post__": {"b_taken": 2},
        "dead_fn": {"called": 0, "uncalled": 5},
    })
    prof = tmp_path / "prof"
    for mod, stems in {PE.CTL: ["pe_called", "pe_uncalled", "__module_pre__", "__module_post__"],
                       "nocalls": ["dead_fn", "__module_pre__"]}.items():
        (prof / mod).mkdir(parents=True)
        for s in stems:
            (prof / mod / f"{s}.profdata").write_text("x", encoding="utf-8")
    results = [_Res(_Mod(PE.CTL, ["pe_called", "pe_uncalled"]), {"pe_called": 3}),
               _Res(_Mod("nocalls", ["dead_fn"]), {})]
    return results, prof, tmp_path / "work"


def test_selection_takes_executed_functions_and_executing_modules(world):
    results, prof, _ = world
    fn_sel, mod_sel, excluded = PE.b_selection(results, prof)
    stems = lambda xs: sorted(f"{Path(x).parent.name}/{Path(x).stem}" for x in xs)  # noqa: E731
    assert stems(fn_sel) == [f"{PE.CTL}/pe_called"]
    assert stems(mod_sel) == [f"{PE.CTL}/__module_post__", f"{PE.CTL}/__module_pre__"]
    assert stems(excluded) == ["nocalls/__module_pre__", "nocalls/dead_fn", f"{PE.CTL}/pe_uncalled"]


def test_channel_b_evidences_the_selected_units_only(world):
    results, prof, work = world
    b, sizes = PE.channel_b(results, prof, work, "pyths", {})
    assert b == {"u_called": "B:function", "u_module": "B:module"}, b
    assert "u_uncalled" not in b and "u_boundary" not in b  # excluded / a sum of 0
    assert sizes == {"function": 1, "module": 2, "excluded": 3}


def test_spot_the_per_tag_reading_of_a_boundary_region_is_spurious(world):
    """The old per-tag path read `entry - taken` per tag: 2 in __module_pre__ (llvm-cov reported 2 there and
    INT64_MAX in __module_post__ on the real `if !self.lambdas.is_empty()` element-section region). The merge sums
    the counters first: 0, never executed."""
    results, prof, work = world
    pre = _fake_merged_counts("pyths", [str(prof / PE.CTL / "__module_pre__.profdata")], work / "x.profdata", {})
    assert pre.get("u_boundary") == 2  # the lone-tag reading
    b, _ = PE.channel_b(results, prof, work, "pyths", {})
    assert "u_boundary" not in b


def test_the_exclusion_control_is_green_on_the_honest_selection(world):
    results, prof, work = world
    assert PE.b_exclusion_problems(results, prof, work, "pyths", {}) == []


def test_control_selecting_an_unexecuted_function_is_red(world, monkeypatch):
    results, prof, work = world
    monkeypatch.setattr(PE, "MUTANT", "b-select-unexecuted")
    b, _ = PE.channel_b(results, prof, work, "pyths", {})
    assert "u_uncalled" in b  # the lever really changes the selection
    problems = PE.b_exclusion_problems(results, prof, work, "pyths", {})
    assert problems and "credited" in problems[0], problems


def test_control_an_unobservable_exclusion_is_red(world):
    results, prof, work = world
    COUNTERS["pe_uncalled"] = {"called": 1}  # pe_uncalled reaches nothing the rest of the module does not
    problems = PE.b_exclusion_problems(results, prof, work, "pyths", {})
    assert problems and "unobservable" in problems[0], problems


def test_control_a_missing_per_function_profile_is_red(world):
    results, prof, work = world
    (prof / PE.CTL / "pe_uncalled.profdata").unlink()
    problems = PE.b_exclusion_problems(results, prof, work, "pyths", {})
    assert problems and "no per-function profile" in problems[0], problems


# ----------------------------------------------------------------------------- codex r1 S4: the work dir guard

@pytest.mark.parametrize("work", ["", "prof", "prof/m", "prof/../prof/sub", "src", "src/deep"])
def test_s4_analyse_refuses_a_work_dir_overlapping_an_input(tmp_path, work):
    """`analyse` deletes `work`: an ancestor (`""` = the parent of both), an equal or a descendant of the profiles /
    sources -- `..` spellings resolved -- is refused BEFORE anything is touched (codex: `--work` = the scratch's
    parent deleted the read-only profiles)."""
    prof, src = tmp_path / "prof", tmp_path / "src"
    (prof / "m").mkdir(parents=True)
    (prof / "m" / "f.profdata").write_text("x", encoding="utf-8")
    src.mkdir()
    with pytest.raises(SystemExit, match="overlaps"):
        PE.analyse([], prof, tmp_path / work, "pyths", source_root=src)
    assert (prof / "m" / "f.profdata").exists() and src.exists()


def test_s4_a_disjoint_work_dir_passes_the_guard(tmp_path):
    prof, src = tmp_path / "prof", tmp_path / "src"
    prof.mkdir()
    src.mkdir()
    PE.check_work_dir(tmp_path / "work", [prof, src, tmp_path / "pe.exe"])  # no raise
    assert PE.analyse([], prof, tmp_path / "work", str(tmp_path / "pe.exe"), source_root=src) is None  # no profiles


def test_s4_replay_refuses_codex_ancestor_work_dir(tmp_path, monkeypatch):
    """The REAL entrypoint: `--scratch T/pe/scratch --work T/pe` (codex's case) exits before reading anything."""
    sys.path.insert(0, str(REPO / "tools" / "prod_exec"))
    import replay  # noqa: E402
    scratch = tmp_path / "pe" / "scratch"
    (scratch / "prof").mkdir(parents=True)
    (scratch / "results.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["replay.py", "--scratch", str(scratch), "--pyths", str(tmp_path / "pe.exe"),
                                      "--source-root", str(tmp_path / "src"), "--filter-root", str(tmp_path / "co"),
                                      "--work", str(tmp_path / "pe"), "--baseline", str(tmp_path / "b.json")])
    with pytest.raises(SystemExit, match="overlaps"):
        replay.main()
    assert (scratch / "results.json").exists()
    # the descendant direction and the build checkout (an ancestor-only input) through the same guard
    monkeypatch.setattr(sys, "argv", [*sys.argv[:-4], "--work", str(scratch / "w"), "--baseline", str(tmp_path / "b.json")])
    with pytest.raises(SystemExit, match="overlaps"):
        replay.main()
    with pytest.raises(SystemExit, match="contains"):
        PE.check_work_dir(tmp_path, [], ancestors=[tmp_path / "co"])
