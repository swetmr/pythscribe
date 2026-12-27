"""DEN: `examples/dataframe-engine/data_engine.ipynb` cannot rot.

The notebook's code cells run here as ONE script, in a fresh process, from the notebook's directory, on the release
compiler (`engine_env`). Every equality and refusal claim in the notebook is a `check(...)` / `same(...)` call that
prints `CHECK ok: <tag>` or raises `DEN-CHECK-FAILED <tag>`, and the last cell prints `DEN-CHECKS-PASSED <count>`.
The run passes only when the process exits 0, no check failed, and the number of passed checks is the pinned count
(so a check deleted from the notebook is RED too). The timing section runs on small columns (`DEN_SIZES=100,1000`)
with the notebook's own 30 repetitions: its equality checks still run, its timings are not asserted. Section 5b (the
shared dataset) runs on a small seeded synthetic table, its timing records written to a temporary directory.

The committed notebook must carry the outputs of a complete top-to-bottom run (`jupyter nbconvert --execute`), and its
run log must record a clean exit.

Paired controls, each RED on the check it guards (the mutants are the engine's own `PYTHSCRIBE_TEST_FAULT`s):
`PYTHSCRIBE_NO_JIT=1` (the notebook's strict calls refuse instead of returning CPython's values), `per_row_engine`
(one crossing per row: the compiled-path counters), `fallback_on_data_refusal` (the overflow refusal),
`fallback_silent` (the fallback warning), `str_nan_as_none` and `nan_to_null` on the missing-value section alone (a
missing value handed to the function as the wrong kind), and a copy of the notebook with one `same(...)` check
removed (the pinned count).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate_import

gate_import("pandas")
gate_import("polars")

from m3_common import engine_env  # noqa: E402,F401 -- the release compiler, a per-session engine cache

REPO = Path(__file__).resolve().parents[3]
NB_DIR = REPO / "examples" / "dataframe-engine"
NB = NB_DIR / "data_engine.ipynb"
RUN_LOG = NB_DIR / "data_engine.run.log"

LIGHT_SIZES = "100,1000"
# `check` / `same` calls that pass on a light run (two timing sizes) and on the committed run (three sizes): the
# timing section adds 36 checks per size (4 kernels x (3 for engine=wasm + 2 for engine='python' + 2 for its A/A repeat
# + 2 for the baseline)); the shared-dataset section 5b adds 46 at any size (it runs here on a small seeded synthetic
# table: `TAXI_LIGHT`; its fallback facts are property records with paired controls, `props.py`, which raise on failure)
LIGHT_CHECKS = 191
COMMITTED_CHECKS = 227
TAXI_LIGHT = {"DEMO_TRIPS_N": "30000", "DEMO_TRIPS_BIG_N": "60000", "DEMO_TRIPS_SOURCE": "synthetic",
              "DEMO_TIMING_RUNS": "3"}
SECTION2_CHECKS = 38  # the checks of the cells tagged `den-2` (the missing-value section) alone
_PASSED = re.compile(r"^DEN-CHECKS-PASSED (\d+)$", re.MULTILINE)


def code_cells(nb: dict, tags: tuple[str, ...] | None = None) -> list[str]:
    """The code cells' sources, in order; with `tags`, only the cells carrying one of them (cell metadata)."""
    return ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"
            and (tags is None or set(c.get("metadata", {}).get("tags", [])) & set(tags))]


def script_of(nb: dict, tags: tuple[str, ...] | None = None) -> str:
    cells = code_cells(nb, tags)
    assert cells, f"no code cell tagged {tags}"
    for i, src in enumerate(cells):  # the notebook must stay plain Python: no IPython magics or shell escapes
        bad = [ln for ln in src.splitlines() if ln.lstrip().startswith(("%", "!"))]
        assert not bad, f"code cell {i} uses IPython syntax, which the script run cannot execute: {bad}"
    tail = ['print(f"DEN-CHECKS-PASSED {len(CHECKS)}")'] if tags else []  # a section alone ends with its count
    return "\n\n".join(cells + tail) + "\n"


def run_notebook(tmp: Path, *, nb: dict | None = None, env_extra: dict | None = None,
                 tags: tuple[str, ...] | None = None) -> subprocess.CompletedProcess:
    script = tmp / "den_script.py"
    script.write_text(script_of(nb or json.loads(NB.read_text(encoding="utf-8")), tags), encoding="utf-8")
    env = os.environ.copy()  # engine_env already set PYTHSCRIBE_PYTHS / PYTHSCRIBE_CACHE and lifted NO_JIT / faults
    env.update(DEN_SIZES=LIGHT_SIZES, MPLBACKEND="Agg", PYTHONIOENCODING="utf-8", DEMO_RECORDS_DIR=str(tmp / "records"),
               **TAXI_LIGHT)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, str(script)], cwd=NB_DIR, env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=900, check=False)


def verdict(r: subprocess.CompletedProcess, expected: int = LIGHT_CHECKS) -> str | None:
    """None when the notebook passed: exit 0, no failed check, `expected` checks passed and reported."""
    out = r.stdout + r.stderr
    failed = re.search(r"DEN-CHECK-FAILED [^\n]*", out)
    if failed:
        return failed.group(0)
    if r.returncode != 0:
        return f"exit code {r.returncode}: {out[-3000:]}"
    ok = r.stdout.count("CHECK ok: ")
    m = _PASSED.search(r.stdout)
    if m is None or int(m.group(1)) != ok or ok != expected:
        return f"{ok} checks passed (reported {m.group(1) if m else 'nothing'}), expected {expected}"
    return None


# ------------------------------------------------------------------------------------------------- the gates
def test_den_notebook_cells_pass(engine_env, allow_fallback, tmp_path):
    """Every check in the notebook passes on the compiled path. (`allow_fallback`: sections 3d and 4 make the engine
    fall back on purpose and check the warning; sections 1, 2 and 5 call it with fallback="raise" and check the
    counters, so a silent fallback there fails the notebook itself.)"""
    r = run_notebook(tmp_path)
    assert verdict(r) is None, verdict(r)


def test_den_notebook_is_committed_executed():
    """The committed notebook carries one complete in-order run: every code cell executed (1..n), no error output,
    every check passed (the committed count), the timing table and the plot present, and the run log's clean exit."""
    nb = json.loads(NB.read_text(encoding="utf-8"))
    cells = [c for c in nb["cells"] if c["cell_type"] == "code"]
    assert [c.get("execution_count") for c in cells] == list(range(1, len(cells) + 1))
    outputs = [o for c in cells for o in c.get("outputs", [])]
    assert not [o for o in outputs if o["output_type"] == "error"]
    text = "".join("".join(o.get("text", "")) for o in outputs if o["output_type"] == "stream")
    assert "DEN-CHECK-FAILED" not in text
    assert text.count("CHECK ok: ") == COMMITTED_CHECKS
    assert _PASSED.findall(text) == [str(COMMITTED_CHECKS)]
    assert "median ms" in text and "95% CI ms" in text and "ns / row" in text
    assert any("image/png" in o.get("data", {}) for o in outputs), "the timing plot is missing"
    log = RUN_LOG.read_text(encoding="utf-8")
    assert "jupyter nbconvert --to notebook --execute" in log and "exit code: 0;" in log


# ---------------------------------------------------------------------------------------- the paired controls
CONTROLS = [
    # (id, environment, the failure the notebook must report) -- the whole notebook
    ("no_jit", {"PYTHSCRIBE_NO_JIT": "1"}, r"WasmEngineRefusal: engine=wasm: `clean_phone_s` needs its engine module"),
    ("per_row_engine", {"PYTHSCRIBE_TEST_FAULT": "per_row_engine"}, r"DEN-CHECK-FAILED 1a compiled path ran"),
    ("fallback_on_data_refusal", {"PYTHSCRIBE_TEST_FAULT": "fallback_on_data_refusal"},
     r"DEN-CHECK-FAILED 2 pd\.NA: an unmodelled operation on pd\.NA is refused"),  # the first data refusal
    ("fallback_silent", {"PYTHSCRIBE_TEST_FAULT": "fallback_silent"}, r"DEN-CHECK-FAILED 3d the fallback warns once"),
]


@pytest.mark.parametrize("env_extra,expected", [(e, x) for _, e, x in CONTROLS], ids=[c[0] for c in CONTROLS])
def test_den_control_engine_mutant_is_red(engine_env, allow_fallback, tmp_path, env_extra, expected):
    r = run_notebook(tmp_path, env_extra=env_extra)
    v = verdict(r)
    assert v is not None, f"{env_extra}: the notebook passed under the mutant"
    assert re.search(expected, r.stdout + r.stderr), f"{env_extra}: RED for another reason: {v}"


def test_den_control_dropped_check_is_red(engine_env, allow_fallback, tmp_path):
    """A notebook with one `same(...)` check deleted still exits 0, and the pinned count turns it RED."""
    nb = json.loads(NB.read_text(encoding="utf-8"))
    target = 'same("1b DataFrame.apply(order_total, axis=1) == engine=\'python\'", got_t, ref_t)'
    hits = [c for c in nb["cells"] if c["cell_type"] == "code" and target in "".join(c["source"])]
    assert len(hits) == 1, "the control's target check moved: update the control"
    hits[0]["source"] = "".join(hits[0]["source"]).replace(target, "pass")
    r = run_notebook(tmp_path, nb=nb)
    assert r.returncode == 0, r.stderr[-3000:]
    assert verdict(r) == (f"{LIGHT_CHECKS - 1} checks passed (reported {LIGHT_CHECKS - 1}), expected {LIGHT_CHECKS}")


# The missing-value mutants run the missing-value section on its own (setup + the cells tagged `den-2`): on the whole
# notebook the first casualty would be section 1 (`nan_to_null` makes `order_total` raise on a missing quantity), and
# `str_nan_as_none` leaves every RESULT of `clean_phone_s` unchanged (it returns None for None and nan alike); the
# section's "what the function receives" kernels are what catch it.
SECTION2 = ("den-setup", "den-2")
SECTION2_CONTROLS = [
    ("str_nan_as_none", r"DEN-CHECK-FAILED 2 received: pandas str, missing"),
    # the NaN reaches `dbl` as None, so the kernel raises CPython's TypeError where engine="python" returns nan
    ("nan_to_null", (r"TypeError: unsupported operand type\(s\) for \*: 'NoneType' and 'float'\n"
                     r"raised inside the engine kernel `__pyths_batch_dbl` at row 1")),
]


def test_den_missing_value_section_passes_alone(engine_env, allow_fallback, tmp_path):
    """The controls' twin: the same section, unmutated, passes with all of its checks."""
    r = run_notebook(tmp_path, tags=SECTION2)
    assert verdict(r, SECTION2_CHECKS) is None, verdict(r, SECTION2_CHECKS)


@pytest.mark.parametrize("fault,expected", SECTION2_CONTROLS, ids=[c[0] for c in SECTION2_CONTROLS])
def test_den_control_missing_value_mutant_is_red(engine_env, allow_fallback, tmp_path, fault, expected):
    r = run_notebook(tmp_path, tags=SECTION2, env_extra={"PYTHSCRIBE_TEST_FAULT": fault})
    v = verdict(r, SECTION2_CHECKS)
    assert v is not None, f"{fault}: the missing-value section passed under the mutant"
    assert re.search(expected, r.stdout + r.stderr), f"{fault}: RED for another reason: {v}"
