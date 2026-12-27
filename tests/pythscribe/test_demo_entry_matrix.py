"""Every engine entry the demos claim, x every property, observed on that entry's own runs (`props.EntryMatrix`).

1. The observer's own cells, each with the observations that must turn it RED: a fallback counted under a SIBLING
   entry's name (the blind spot of an observation made on another entry), a second or a missing warning, a compiled
   call during the fallback run, a fallback during the compiled run, a refusal that names another kernel or reason,
   and an entry whose bypass cannot be told apart from it (the matrix must stop).
2. The apps' trips filter (`pipeline.trips_calc`, the handler the Streamlit and Gradio apps' filters call): the
   entries it runs are exactly `pipeline.TRIPS_STEPS`'s, and each is checked through the matrix, every run in a new
   process, on the filtered trips, with the engine bypassed as its control.

`DEMO_ENTRY_RECORDS_DIR` names where the apps' records are written (default: the test's temporary directory).
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "dataframe-engine"
pd = pytest.importorskip("pandas")


@pytest.fixture(scope="module")
def demo():
    # the example imports its siblings by plain names (`import kernels`): in one pytest process another file's `kernels`
    # may already be in `sys.modules`. This example's own are imported afresh, and the others' put back afterwards
    names = [f.stem for f in EXAMPLE.glob("*.py")]
    held = {n: sys.modules.pop(n) for n in names if n in sys.modules}
    sys.path.insert(0, str(EXAMPLE))
    try:
        yield {m: importlib.import_module(m) for m in ("props", "entries", "kernels")}
    finally:
        if str(EXAMPLE) in sys.path:
            sys.path.remove(str(EXAMPLE))
        for n in names:
            sys.modules.pop(n, None)
        sys.modules.update(held)


def task(**kw) -> dict:
    t = {"pid": 1, "task": "t", "input_rows": 10, "crossings": 0, "rows": 0, "fallbacks": 0, "entry_stats": None,
         "fallbacks_reported": {}, "warnings": 0, "warning_texts": [], "calls": 1}
    t.update(kw)
    return t


WARN = ("engine=wasm: `clean_phone_re` ran on the CPython oracle (entry `udf.polars`, reason `kernel-not-compilable`), "
        "so this result is engine=\"python\"'s")
FELL = {("kernels.clean_phone_re", "udf.polars", "kernel-not-compilable"): 10}


# ------------------------------------------------------------------------------------------- 1. the observer
def test_compiled_cell_holds_only_for_a_compiled_run(demo):
    P = demo["props"]
    ok = P.Outcome([1], [task(crossings=1, rows=10)])
    assert P._compiled_cell(ok)[0]
    for bad in (task(crossings=0), task(crossings=1, fallbacks=1), task(crossings=1, warnings=1),
                task(crossings=1, fallbacks_reported=FELL)):
        assert not P._compiled_cell(P.Outcome([1], [bad]))[0], bad
    assert not P._compiled_cell(P.Outcome(None, [task(crossings=1)], ("WasmEngineRefusal", "x")))[0]
    assert not P._compiled_cell(P.Outcome([1], []))[0]  # no task observed: not a pass
    assert P._compiled_cell(P.Outcome([1], [task(entry_stats={"compiled_calls": 3})]))[0]  # a Flink adapter's count


def test_fallback_cell_holds_only_on_this_entry_with_one_warning(demo):
    P = demo["props"]
    good = task(fallbacks=1, fallbacks_reported=FELL, warnings=1, warning_texts=[WARN])
    assert P._fallback_cell(P.Outcome([1], [good]), "clean_phone_re", "udf.polars", "kernel-not-compilable")[0]
    cases = {
        "counted under a sibling entry": ("udf.series", good),
        "another reason": ("udf.polars", task(fallbacks=1, warnings=1, warning_texts=[WARN.replace(
            "kernel-not-compilable", "x")], fallbacks_reported={("kernels.clean_phone_re", "udf.polars", "x"): 1})),
        "no warning": ("udf.polars", {**good, "warnings": 0, "warning_texts": []}),
        "two warnings": ("udf.polars", {**good, "warnings": 2, "warning_texts": [WARN, WARN]}),
        "a compiled call too": ("udf.polars", {**good, "crossings": 1}),
        "not reported": ("udf.polars", {**good, "fallbacks_reported": {}}),
    }
    for name, (entry, t) in cases.items():
        assert not P._fallback_cell(P.Outcome([1], [t]), "clean_phone_re", entry, "kernel-not-compilable")[0], name
    two = P.Outcome([1], [good, {**good, "task": "u", "warnings": 0, "warning_texts": []}])  # a task that never warned
    assert not P._fallback_cell(two, "clean_phone_re", "udf.polars", "kernel-not-compilable")[0]
    # per process: the two tasks of one worker process share its engine UDF, so ONE warning between them holds
    assert P._fallback_cell(two, "clean_phone_re", "udf.polars", "kernel-not-compilable", per="process")[0]


def test_strict_cell_holds_only_for_the_named_refusal(demo):
    P = demo["props"]
    txt = "WasmEngineRefusal: engine=wasm: `clean_phone_re` cannot be compiled [kernel-not-compilable]"
    assert P._strict_cell(P.Outcome(None, [], ("WasmEngineRefusal", txt)), "clean_phone_re", "kernel-not-compilable")[0]
    for err in (None, ("ValueError", "boom"), ("WasmEngineRefusal", txt.replace("clean_phone_re", "other")),
                ("WasmEngineRefusal", txt.replace("[kernel-not-compilable]", "[x]"))):
        assert not P._strict_cell(P.Outcome([1], [], err), "clean_phone_re", "kernel-not-compilable")[0], err


def test_the_matrix_stops_when_the_bypass_is_not_seen(demo, tmp_path):
    """The control of the control: an `entry` whose observations do not depend on the engine (here a fake that
    reports the same compiled / fallback / refusal facts for the bypass) must stop the notebook."""
    P, K = demo["props"], demo["kernels"]

    def fake(fn, fallback):
        if fn is K.clean_phone_re and fallback == "raise":
            return P.Outcome(None, [], ("WasmEngineRefusal", "`clean_phone_re` [kernel-not-compilable]"))
        if fn is K.clean_phone_re:
            return P.Outcome(["a"], [task(fallbacks=1, warnings=1, warning_texts=[WARN], fallbacks_reported=FELL)])
        return P.Outcome(["a"], [task(crossings=1)])

    M = P.EntryMatrix("t", tmp_path / "m.jsonl")
    with pytest.raises(P.PropertyFailed, match="ENTRY-FAILED e: .*compiled_ran.*fallback_ran_and_warned.*strict_refuses"):
        M.entry("e", run=fake, bypass=fake, plain=lambda fn: ["a"], compiled=K.clean_phone_s, twin=K.clean_phone_re,
                entry_key="udf.polars", reason="kernel-not-compilable")
    M2 = P.EntryMatrix("t", tmp_path / "m2.jsonl")
    plainly = lambda fn, fb: P.Outcome(["a"], [task()])  # noqa: E731 -- the bypass: nothing engine-side happened
    assert M2.entry("e", run=fake, bypass=plainly, plain=lambda fn: ["a"], compiled=K.clean_phone_s,
                    twin=K.clean_phone_re, entry_key="udf.polars", reason="kernel-not-compilable")["holds"]
    rows = (tmp_path / "m2.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 5  # four cells and the entry's check


def test_same_values_sees_type_missing_kind_and_float_bits(demo):
    P = demo["props"]
    assert P.same_values(pd.Series([1.0, None], dtype="float64"), pd.Series([1.0, float("nan")]))[0]
    assert not P.same_values(pd.Series([0.0]), pd.Series([-0.0]))[0]
    assert not P.same_values(pd.Series(["a", None], dtype=object), pd.Series(["a", float("nan")], dtype=object))[0]
    assert not P.same_values(pd.Series([1.0]), pd.Series([1.0], dtype="float32"))[0]
    s = pd.Series(["+1-555-246-8100", None], dtype=object)
    assert not P.same_values(P.one_changed(s), s)[0]


# ------------------------------------------------------------------------------------------- 2. the apps' filter
def _pyths() -> Path:
    p = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    if not p.is_file():
        pytest.skip("a release `pyths` (PYTHSCRIBE_PYTHS, or target/release) is required")
    return p


def test_the_trips_filter_runs_exactly_the_observed_entries(demo, monkeypatch, allow_fallback):
    """`trips_calc(view, "wasm")` calls `entries.run` once per computed column, with the forms TRIPS_STEPS names
    (so the matrix below observes the calls the apps make); "python" calls `entries.plain` with the same forms."""
    monkeypatch.setenv("DEMO_TRIPS_N", "2000")
    monkeypatch.setenv("DEMO_TRIPS_SOURCE", "synthetic")
    pipeline = importlib.import_module("pipeline")
    E = demo["entries"]
    seen = []
    for name in ("run", "plain"):
        real = getattr(E, name)
        monkeypatch.setattr(E, name, lambda form, *a, real=real, name=name, **k: (seen.append((name, form)),
                                                                                  real(form, *a, **k))[1])
    view = pipeline.filter_trips(pipeline.trips(), 0.0, 100.0)
    pipeline.trips_calc(view.head(50), "wasm")
    pipeline.trips_calc(view.head(50), "python")
    want = [f for f, _, _ in pipeline.TRIPS_STEPS.values()]
    assert seen == [("run", f) for f in want] + [("plain", f) for f in want], seen


def test_the_trips_filter_entries_every_property(demo, tmp_path, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(_pyths()))
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "")  # the engine compiles here (the suite's default is the fallback)
    monkeypatch.setenv("DEMO_TRIPS_N", "200000")
    monkeypatch.setenv("DEMO_TRIPS_SOURCE", "synthetic")
    P, E, K = demo["props"], demo["entries"], demo["kernels"]
    pipeline = importlib.import_module("pipeline")
    view = pipeline.filter_trips(pipeline.trips(), 5.0, 60.0, "all", "1 card")  # what a user's filter selects
    cols = ["rider_phone", "tip_amount", "fare_amount"]
    sample = E.save(view[cols], tmp_path / "view.pkl")
    frame = E.load(sample, "pandas", cols)
    out = Path(os.environ.get("DEMO_ENTRY_RECORDS_DIR", tmp_path))
    M = P.EntryMatrix("apps: pipeline.trips_calc (the Streamlit and Gradio trips filters)", out / "apps_entries.jsonl")
    twins = {"tip_pct": K.tip_pct_fsum, "clean_phone_s": K.clean_phone_re}
    forms = {}
    for form, fn, _ in pipeline.TRIPS_STEPS.values():
        if fn.__name__ in twins:
            forms[form] = fn
    assert set(forms) == {f for f, _, _ in pipeline.TRIPS_STEPS.values()}  # every form the filter runs is checked
    for form, fn in forms.items():
        c = ["rider_phone"] if fn is K.clean_phone_s else ["tip_amount", "fare_amount"]
        E.matrix_entry(M, form, sample, frame, compiled=fn, twin=twins[fn.__name__], cols=c)
    print(f"[apps] {len(view)} filtered trips; " + M.summary())
    cells = [r for r in M.rows if r["property"] != "entry_check"]
    assert len(cells) == 4 * len(forms) and all(r["holds"] and not r["control_holds"] for r in M.rows)


# ------------------------------------------------------------------------------------------- 3. the observer's mutants
def test_activity_observes_a_real_fallback(demo, allow_fallback):
    """`Activity` on a real engine call: with the suite's PYTHSCRIBE_NO_JIT=1 the engine has no compiler, so
    `s.map(f, engine=wasm)` falls back (`compiler-unavailable`): one fallback counted on the UDF, one report row for
    the `Series.map` entry, one warning; nothing compiled."""
    assert observe_real_fallback(demo["props"], demo["kernels"])


def observe_real_fallback(P, K) -> bool:
    from pythscribe import wasm

    s = pd.Series(["555-246-8100", None, "x"], dtype=object)
    with P.Activity(["clean_phone_re"]) as a:
        s.map(K.clean_phone_re, engine=wasm)
    r = a.result
    rep = [(x["entry"], x["calls"]) for x in r["fallbacks_reported"]]
    return (r["crossings"] == 0 and r["fallbacks"] >= 1 and len(r["warnings"]) <= 1
            and rep and all(e == "Series.map" and n >= 1 for e, n in rep)
            and all("`clean_phone_re` ran on the CPython oracle" in m for m in r["warnings"]))


PROPS_MUTANTS = {
    "the fallback's entry name not compared": ('k[1] == entry_key and k[2] == reason', 'k[2] == reason'),
    "the warning count not checked": ('x["compiled"] == 0 and x["warnings"] == 1 and x["named"]', 'x["compiled"] == 0 and x["named"]'),
    "no compiled crossing required": ("crossings + calls > 0 and fell == 0", "fell == 0"),
    "the refusal's kernel not checked": ('refusal in (o.error[0] + text) and f"`{kernel}`" in text', "refusal in (o.error[0] + text)"),
    "the fallbacks not read from the report": ('if n > self._rep.get(k, 0) and k[0].rsplit(".", 1)[-1] in names]',
                                               'if False]'),
    "a fallback during the compiled run ignored": ("fell == 0 and rep == 0 and warned == 0", "warned == 0"),
}


def _props_mutant(old: str, new: str):
    import types

    src = (EXAMPLE / "props.py").read_text(encoding="utf-8")
    assert src.count(old) == 1, old
    mod = types.ModuleType("demo_props_mutant")
    mod.__dict__["__file__"] = str(EXAMPLE / "props.py")
    exec(compile(src.replace(old, new), "props_mutant.py", "exec"), mod.__dict__)
    return mod


def _observer_checks(P, K, tmp: Path) -> dict:
    """The checks of sections 1 and 3, as functions of a props module (True = the check passed)."""
    good = task(fallbacks=1, fallbacks_reported=FELL, warnings=1, warning_texts=[WARN])
    txt = "WasmEngineRefusal: `clean_phone_re` cannot be compiled [kernel-not-compilable]"

    def bypass_seen():
        fake = lambda fn, fb: (P.Outcome(None, [], ("WasmEngineRefusal", txt)) if fn is K.clean_phone_re and fb  # noqa: E731
                               else P.Outcome(["a"], [good if fn is K.clean_phone_re else task(crossings=1)]))
        try:
            P.EntryMatrix("t", tmp / "x.jsonl").entry("e", run=fake, bypass=fake, plain=lambda fn: ["a"],
                                                     compiled=K.clean_phone_s, twin=K.clean_phone_re,
                                                     entry_key="udf.polars", reason="kernel-not-compilable")
        except P.PropertyFailed:
            return True
        return False
    return {
        "sibling entry RED": not P._fallback_cell(P.Outcome([1], [good]), "clean_phone_re", "udf.series",
                                                  "kernel-not-compilable")[0],
        # the warning names this entry, the report counted the call under a sibling's name
        "report under a sibling entry RED": not P._fallback_cell(P.Outcome([1], [{**good, "warning_texts": [
            WARN.replace("udf.polars", "udf.series")]}]), "clean_phone_re", "udf.series", "kernel-not-compilable")[0],
        "two warnings RED": not P._fallback_cell(P.Outcome([1], [{**good, "warnings": 2}]), "clean_phone_re",
                                                 "udf.polars", "kernel-not-compilable")[0],
        "no crossing RED": not P._compiled_cell(P.Outcome([1], [task()]))[0],
        "fallback in the compiled run RED": not P._compiled_cell(P.Outcome([1], [task(crossings=1, fallbacks=1)]))[0],
        "other kernel's refusal RED": not P._strict_cell(P.Outcome(None, [], ("WasmEngineRefusal", txt.replace(
            "clean_phone_re", "other"))), "clean_phone_re", "kernel-not-compilable")[0],
        "bypass not seen stops": bypass_seen(),
        "a real fallback observed": observe_real_fallback(P, K),
    }


def test_props_unmutated_passes_every_observer_check(demo, tmp_path, allow_fallback):
    got = _observer_checks(demo["props"], demo["kernels"], tmp_path)
    assert all(got.values()), got


@pytest.mark.parametrize("mutant", sorted(PROPS_MUTANTS))
def test_props_mutants_are_caught(demo, tmp_path, mutant, allow_fallback):
    P = _props_mutant(*PROPS_MUTANTS[mutant])
    got = _observer_checks(P, demo["kernels"], tmp_path)
    red = [k for k, ok in got.items() if not ok]
    print(f"[mutant] {mutant}: RED in {red}")
    assert red, f"no observer check sees the mutant {mutant!r}"
