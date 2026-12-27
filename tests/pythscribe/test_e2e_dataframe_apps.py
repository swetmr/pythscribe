"""E2 (= C12 re-scoped, owner 2026-11-03; plans/PLAN_e2_dataframe_apps.md): the DataFrame apps of
`examples/dataframe-engine`, a Gradio app and a Streamlit app whose "Clean" handler runs ON THE SERVER
`s.map(clean_phone_s, engine=wasm)`, `df.apply(order_total, axis=1, engine=wasm)` and polars
`pl.col("phone").map_batches(wasm(clean_phone_s))` on the table the user edited (`gr.Dataframe` / `st.data_editor`).
Driven headless with Playwright.

E (per framework): the test EDITS the table in the browser (`_e2_frames.EDITS`, each changing its cell: José's phone
retyped as non-ASCII text holding ten ASCII digits, Ada's unit price 9.5 cleared), clicks Clean, and asserts
  * (r2 B2) the frame the handler received (the app's test hook dumps it) equals the initial table except at exactly
    the edited cells, which hold the new values: a dropped edit fails;
  * (r2 B1) the handler's REAL output frames (dumped too) equal `clean_table(<that frame>, "python")`'s -- pandas
    `s.map(f)`, `df.apply(f, axis=1)`, polars `map_elements` -- under `assert_frame_equal(check_exact=True)` (pandas
    and polars: values, dtypes, index, column order, NA kind) plus the explicit dtype list; the page shows that
    output (its canonical JSON = canon(the dumped output));
  * (r2 B3) the engine path was really taken: per UDF `batch_crossings` (clean_phone_s: 2, the pandas map + the
    polars batch; order_total: 1) and `batch_rows` (= crossings x rows) moved, `fallbacks` is 0, no warning, and the
    page's status line says so.
Paired controls, each RED on the claim it guards:
  C-nojit (the engine-path claim, r2 B3): `PYTHSCRIBE_NO_JIT=1`: the SAME exact result (the app keeps answering on
    CPython) but the engine-path check is RED, and the page's status line shows the fallback warning.
  C-mutant (the value claim): `PYTHSCRIBE_E2_CONTROL=mutant` (a kernel that never drops a `1` prefix): RED.
  C-dtype (r2 B1): `PYTHSCRIBE_E2_CONTROL=dtype` (`total` returned as object, same values): the canonical cells
    match engine="python"'s, the dtype-exact check is RED.
  C-dropped (r2 B2): the price edit is not made: the edit check is RED.
  C-nakind (r3 B1, the Codex r2 witness): `PYTHSCRIBE_E2_CONTROL=nakind` (`phone_clean_pl` row 2 `nan` where the
    reference holds `None`): `assert_frame_equal(check_exact=True)` alone is GREEN, the cell-kind check is RED.
r3: the page's canonical JSON is compared with `canon(<the REFERENCE>)`, never only with the output being checked.

T (per framework, the taxi trips of `data.load_trips`, here `DEMO_TRIPS_SOURCE=synthetic`, `DEMO_TRIPS_N=200000`):
the test sets the filters in the browser (fare range, pickup hour, payment type; the rows shown), clicks Compute, and
asserts
  * the arguments the handler received are the ones set, and the trips the kernels ran on are exactly
    `filter_trips(<the trips>, <those arguments>)` recomputed in a child;
  * the rows shown (the handler's REAL output, dumped) equal `trips_calc(<those rows>, "python")` (pandas `apply`,
    `map`), exactly: `assert_frame_equal(check_exact=True)` plus the per-cell kinds;
  * every kernel took the engine path over every matching trip (1 batch crossing, all rows, 0 fallbacks), while
    `clean_phone_re` fell back to CPython once on the shown rows, equal to engine="python" and to `clean_phone_s`,
    and the page shows its warning, the data label (SYNTHETIC) and its own check line ending in True.
Every shown row carries its `trip_id`, and the page's check line also states that each shown result is CPython's on
the inputs of its own trip (`pipeline.rows_by_trip_id`, the rows joined by trip_id).
Paired controls: T-mutant (`PYTHSCRIBE_E2_CONTROL=mutant`: `clean_phone_mut` on the engine path): the value check is
RED and the page's own check line says False; T-shift (`PYTHSCRIBE_E2_CONTROL=shift`: each shown result moved one row
off its trip): the value check and the page's by-trip_id check are RED; T-nojit (`PYTHSCRIBE_NO_JIT=1`): the same exact rows, the engine-path
check RED, the page's status line a WARNING.
"""
from __future__ import annotations

import json
import os
import pickle
import shutil
from pathlib import Path

import pytest

import _e2_frames as F
from _app_harness import GradioApp
from _streamlit_harness import REPO, StreamlitApp
from conftest import gate, gate_import

EXAMPLE = REPO / "examples" / "dataframe-engine"
NEW_PHONE, EXPECT_NEW = F.NEW_PHONE, F.EXPECT_NEW
COLS = ["name", "phone", "qty", "unit_price", "discount"]
TRIPS_N = 200_000
TRIP_ARGS = (5.0, 60.0, "13", "1 card", 40)  # fare from, fare to, pickup hour, payment type, rows shown


@pytest.fixture(autouse=True, scope="module")
def _need_stack():
    for m in ("playwright.sync_api", "pandas", "polars"):
        gate_import(m)


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture
def app_copy(tmp_path):
    pyths = os.environ.get("PYTHSCRIBE_PYTHS") or str(REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(pyths).is_file(), "a release `pyths` (target/release) is required: the apps compile their engine modules")
    dst = tmp_path / "dataframe-engine"
    shutil.copytree(EXAMPLE, dst, ignore=shutil.ignore_patterns("__pycache__", "_app.log"))
    dump = tmp_path / "received.pkl"
    env = {"PYTHSCRIBE_PYTHS": pyths, "PYTHSCRIBE_NO_JIT": "", "PYTHSCRIBE_E2_DUMP": str(dump),
           "PYTHSCRIBE_E2_CONTROL": "", "PYTHSCRIBE_CACHE": str(tmp_path / "cache"), "PYTHONUTF8": "1",
           "PYTHSCRIBE_E2_TRIPS_DUMP": str(tmp_path / "trips.pkl"), "DEMO_TRIPS_SOURCE": "synthetic",
           "DEMO_TRIPS_N": str(TRIPS_N)}
    return dst, dump, env


def _reference(app_dir: Path, received) -> dict:
    """`clean_table(<the received frame>, "python")` (pandas frame + polars frame) and the initial table, computed in
    a child (the example's own modules, no clash with other tests' `kernels` / `pipeline`)."""
    with open(app_dir / "_received.pkl", "wb") as fh:
        pickle.dump(received, fh)
    return F.run_example(
        "import pipeline\n"
        f"df = pickle.load(open({str(app_dir / '_received.pkl')!r}, 'rb'))\n"
        "ref, ref_pl, _ = pipeline.clean_table(df, 'python')\n"
        "result = {'ref': ref, 'ref_pl': ref_pl, 'initial': pipeline.initial_table()}\n", cwd=app_dir)


def _canon_ref(app_dir: Path, ref) -> dict:
    """`pipeline.canon` of engine="python"'s frame: per column its dtype, per cell `[type name, repr]`."""
    with open(app_dir / "_ref.pkl", "wb") as fh:
        pickle.dump(ref, fh)
    return F.run_example("import pipeline\n"
                         f"result = pipeline.canon(pickle.load(open({str(app_dir / '_ref.pkl')!r}, 'rb')))\n",
                         cwd=app_dir)


def _canon_ref_cells(app_dir: Path, ref) -> dict:
    """The canonical cells (r1's equality, which erases dtype) of engine="python"'s frame."""
    return _canon_ref(app_dir, ref)["cells"]


def _dumped(dump: Path) -> dict:
    with open(dump, "rb") as fh:
        return pickle.load(fh)


def _canon_child(app_dir: Path, dump: Path) -> dict:
    """`pipeline.canon(<the dumped output>)`: what the page must show."""
    return F.run_example("import pipeline\n"
                         f"result = pipeline.canon(pickle.load(open({str(dump)!r}, 'rb'))['output'])\n", cwd=app_dir)


# ------------------------------------------------------------------------------------------------- drivers
def _drive_gradio(browser, app_dir: Path, env: dict, edits) -> tuple[dict, str]:
    gate_import("gradio")
    with GradioApp(app_dir / "gradio_app", env=env, timeout=180) as app:
        page = browser.new_page()
        page.goto(app.url, wait_until="load")
        page.locator('#e2-input [data-testid="cell-1-1"]').wait_for(timeout=90_000)

        def edit(row: int, col: str, value) -> None:
            """One edit, confirmed through the cell's own text and retried a bounded number of times. A cell is cleared
            by selecting it and pressing Delete, never through its editor: Gradio's editor commits once when it loses
            focus and again when it closes, and a number cell that lost focus first is stored as 0, not as missing.
            A cleared number cell SHOWS "0" either way, so its text only confirms that the old value is gone; what the
            handler received is `assert_edits_landed`'s check."""
            c = page.locator(f'#e2-input [data-testid="cell-{row}-{COLS.index(col)}"]')

            def text() -> str:  # the first line: a selected cell also carries its menu button
                return c.inner_text().split("\n")[0].strip()

            before = text()

            def landed() -> bool:
                return text() != before if value is None else text() == str(value)

            for _ in range(4):
                if value is None:
                    c.click()
                    page.keyboard.press("Delete")
                else:
                    c.dblclick()
                    box = page.locator("#e2-input textarea, #e2-input input[type=text], #e2-input input:not([type])").first
                    try:
                        box.wait_for(timeout=5_000)
                    except Exception:
                        continue
                    box.fill(str(value))
                    box.press("Enter")
                for _ in range(30):
                    if landed():
                        return
                    page.wait_for_timeout(100)
            raise AssertionError(f"the edit of row {row}, {col} did not land: the cell shows {text()!r}, before {before!r}")

        for r, c, v in edits:
            edit(r, c, v)
        page.locator("#e2-clean").click()
        page.wait_for_function("() => { const c = document.querySelector('#e2-canon'); return c && /\\\"stats\\\"/.test(c.innerText); }",
                               timeout=180_000)
        text = page.locator("#e2-canon .cm-content").inner_text()
        status = page.locator("#e2-status textarea").input_value()
        page.close()
    return json.loads(text), status


def _drive_streamlit(browser, app_dir: Path, env: dict, edits) -> tuple[dict, str]:
    gate_import("streamlit")
    with StreamlitApp(app_dir / "streamlit_app", env=env, timeout=180) as app:
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(app.url, wait_until="load")
        page.get_by_role("tab", name="Edit a table").click()
        grid = page.locator('[data-testid="stDataFrame"]').first
        grid.wait_for(timeout=90_000)

        def idle() -> None:  # no script run in flight (an edit reruns the script), then let the grid repaint
            page.wait_for_function(
                "() => !document.querySelector('[data-testid=stStatusWidget] [data-testid=stStatusWidgetRunningIcon]')"
                " && !/Running/.test((document.querySelector('[data-testid=stStatusWidget]')||{}).innerText||'')",
                timeout=60_000)
            page.wait_for_timeout(1000)

        idle()
        canvas = grid.locator("canvas").first
        box = canvas.bounding_box()
        rh = 35.0  # the glide grid's default header and row height (st.data_editor)

        def goto(row: int, col: int) -> None:  # column 0 by mouse, then arrow keys to the right
            page.mouse.click(box["x"] + 20, box["y"] + rh * (row + 1) + rh / 2)
            for _ in range(col):
                page.keyboard.press("ArrowRight")

        def text(col: int, row: int) -> str:  # glide's accessibility table mirrors every cell's current text
            return grid.locator(f'[data-testid="glide-cell-{col}-{row}"]').text_content() or ""

        def until(pred) -> bool:
            for _ in range(30):
                if pred():
                    return True
                page.wait_for_timeout(100)
            return False

        # each gesture is confirmed through the grid's own a11y text (a click that lands before the canvas is
        # interactive is retried, never assumed)
        for r, c, v in edits:
            ci = COLS.index(c)
            done = (lambda: text(ci, r).strip() in ("", "None")) if v is None else (lambda: text(ci, r) == str(v))
            for _ in range(4):
                goto(r, ci)
                if v is None:
                    page.keyboard.press("Delete")
                else:
                    page.keyboard.press("Enter")  # opens glide's overlay editor (a textarea in the page portal)
                    editor = page.locator("#portal textarea, textarea.gdg-input").first
                    try:
                        editor.wait_for(state="visible", timeout=5_000)
                    except Exception:
                        continue
                    editor.fill(str(v))
                    editor.press("Enter")
                idle()
                if until(done):
                    break
            assert done(), (r, c, text(ci, r))
        page.get_by_role("button", name="Clean").click()
        page.wait_for_function(
            "() => [...document.querySelectorAll('[data-testid=stCode] code, code')].some(e => e.textContent.includes('\"stats\"'))",
            timeout=180_000)
        canon = next(t for t in page.eval_on_selector_all("code", "els => els.map(e => e.textContent)") if '"stats"' in t)
        status = next((ln for ln in page.locator("body").inner_text().splitlines()
                       if ln.startswith(("engine=wasm ran every step", "WARNING: engine=wasm"))), "")
        page.close()
    return json.loads(canon), status


DRIVERS = {"gradio": _drive_gradio, "streamlit": _drive_streamlit}


def _engine_path_taken(stats: dict, n: int) -> bool:
    c, r = stats.get("clean_phone_s") or stats.get("clean_phone_mut"), stats.get("order_total")
    return bool(c and r) and c["batch_crossings"] == 2 and c["batch_rows"] == 2 * n and c["fallbacks"] == 0 \
        and r["batch_crossings"] == 1 and r["batch_rows"] == n and r["fallbacks"] == 0 and stats["warnings"] == []


def _run(framework: str, browser, app_copy, edits=F.EDITS, **extra) -> dict:
    app_dir, dump, env = app_copy
    shown, status = DRIVERS[framework](browser, app_dir, {**env, **extra}, edits)
    d = _dumped(dump)
    ref = _reference(app_dir, d["received"])
    return {"received": d["received"], "out": d["output"], "out_pl": d["output_pl"], "ref": ref["ref"],
            "ref_pl": ref["ref_pl"], "initial": ref["initial"], "shown": shown, "status": status,
            "canon_out": _canon_child(app_dir, dump)}


def _assert_corpus(df) -> None:  # the corpus is non-ASCII with missing rows
    import math
    phones = df["phone"].tolist()
    assert any(isinstance(v, str) and not v.isascii() for v in phones)
    assert any(v is None or (isinstance(v, float) and math.isnan(v)) for v in phones), phones


# ------------------------------------------------------------------------------------------------- E
@pytest.mark.parametrize("framework", ["gradio", "streamlit"])
def test_e_edited_table_cleaned_on_the_engine_equals_engine_python(framework, browser, app_copy):
    r = _run(framework, browser, app_copy)
    n = len(r["received"])
    print(f"[E2 {framework}] stats={r['shown']['stats']} status={r['status']!r} "
          f"received.unit_price={r['received']['unit_price'].tolist()[:2]} total={r['out']['total'].tolist()[:2]}")
    F.assert_edits_landed(r["initial"], r["received"])       # B2: every edit reached the handler
    _assert_corpus(r["received"])
    F.assert_same_result(r["out"], r["out_pl"], r["ref"], r["ref_pl"])  # B1: exact, dtypes + cell kinds included
    ref_canon = _canon_ref(app_copy[0], r["ref"])
    assert r["shown"]["output"] == ref_canon                 # r3 B1: the page shows the REFERENCE's dtypes and cells
    assert r["canon_out"] == ref_canon                       # (per cell [type, repr]: None, nan, pd.NA kept apart)
    assert r["out"]["phone_clean"].tolist()[1] == EXPECT_NEW, r["out"]["phone_clean"].tolist()
    import math
    assert math.isnan(r["out"]["total"].tolist()[0]), r["out"]["total"].tolist()  # Ada's cleared price
    assert _engine_path_taken(r["shown"]["stats"], n), r["shown"]["stats"]  # B3: crossings > 0 AND 0 fallbacks
    assert r["status"].startswith("engine=wasm ran every step") and "no CPython fallback" in r["status"], r["status"]


# ------------------------------------------------------------------------------------------------- controls
@pytest.mark.parametrize("framework", ["gradio", "streamlit"])
def test_c_nojit_same_values_but_the_engine_path_check_is_red(framework, browser, app_copy, allow_fallback):
    r = _run(framework, browser, app_copy, PYTHSCRIBE_NO_JIT="1")
    st = r["shown"]["stats"]
    print(f"[E2 {framework} C-nojit] stats={st} status={r['status'][:160]!r}")
    F.assert_edits_landed(r["initial"], r["received"])
    F.assert_same_result(r["out"], r["out_pl"], r["ref"], r["ref_pl"])  # the app answers, exactly
    assert not _engine_path_taken(st, len(r["received"]))   # RED: the engine-path check fails
    assert st["clean_phone_s"]["fallbacks"] == 2 and st["order_total"]["fallbacks"] == 1, st
    assert all(v["batch_crossings"] == 0 for k, v in st.items() if k != "warnings"), st
    s = r["status"]  # the page SAYS so
    assert s.startswith("WARNING: engine=wasm fell back to CPython") and "compiler-unavailable" in s \
        and "ran on the CPython oracle" in s, s


@pytest.mark.parametrize("framework", ["gradio", "streamlit"])
def test_c_mutant_kernel_makes_the_value_check_red(framework, browser, app_copy):
    r = _run(framework, browser, app_copy, PYTHSCRIBE_E2_CONTROL="mutant")
    # the mutant never drops a `1` prefix: Nadia's "+1 (555) 321-0000 ext 9" is None where engine="python" cleans it
    bad = [i for i, (a, b) in enumerate(zip(r["out"]["phone_clean"].tolist(), r["ref"]["phone_clean"].tolist()))
           if not (a == b or (a != a and b != b))]
    print(f"[E2 {framework} C-mutant] diverging phone_clean rows={bad}")
    with pytest.raises(AssertionError):                       # RED: E's equality does not hold
        F.assert_same_result(r["out"], r["out_pl"], r["ref"], r["ref_pl"])
    assert bad
    assert _engine_path_taken(r["shown"]["stats"], len(r["received"]))  # the mutant ran on the engine too


@pytest.mark.parametrize("framework", ["gradio", "streamlit"])
def test_c_dtype_only_change_makes_the_exact_check_red(framework, browser, app_copy):
    r = _run(framework, browser, app_copy, PYTHSCRIBE_E2_CONTROL="dtype")
    print(f"[E2 {framework} C-dtype] total dtype={r['out']['total'].dtype} ref={r['ref']['total'].dtype}")
    assert all(a == b or (a != a and b != b) for a, b in zip(r["out"]["total"].tolist(), r["ref"]["total"].tolist()))
    assert r["shown"]["output"]["cells"] == _canon_ref_cells(app_dir=app_copy[0], ref=r["ref"])  # same cells
    with pytest.raises(AssertionError):                       # RED: the dtype differs
        F.assert_same_result(r["out"], r["out_pl"], r["ref"], r["ref_pl"])


@pytest.mark.parametrize("framework", ["gradio", "streamlit"])
def test_c_dropped_edit_makes_the_edit_check_red(framework, browser, app_copy):
    r = _run(framework, browser, app_copy, edits=[e for e in F.EDITS if e[1] != "unit_price"])
    print(f"[E2 {framework} C-dropped] received.unit_price[0]={r['received']['unit_price'].tolist()[0]!r}")
    with pytest.raises(AssertionError, match="did not reach the handler"):
        F.assert_edits_landed(r["initial"], r["received"])


def test_c_a_cleared_price_received_as_zero_makes_the_edit_check_red(app_copy):
    """What Gradio's cell editor can store for a cleared number cell (`_drive_gradio`): 0.0 is not a missing price."""
    initial = F.run_example("import pipeline\nresult = pipeline.initial_table()\n", cwd=app_copy[0])
    received = initial.copy()
    for r, c, v in F.EDITS:
        received.loc[r, c] = float("nan") if v is None else v
    F.assert_edits_landed(initial, received)
    received.loc[0, "unit_price"] = 0.0
    with pytest.raises(AssertionError, match="did not reach the handler: got 0.0"):  # RED: 0.0 is not missing
        F.assert_edits_landed(initial, received)


@pytest.mark.parametrize("framework", ["gradio", "streamlit"])
def test_c_nakind_none_stored_as_nan_makes_the_exact_check_red(framework, browser, app_copy):
    """r3 B1 (the Codex r2 witness): `phone_clean_pl` row 2 (Zoë, no phone) holds `nan` where the reference holds
    `None`. `assert_frame_equal(check_exact=True)` alone passes it; the cell-kind check and the page check are RED."""
    import pandas.testing as pdt

    r = _run(framework, browser, app_copy, PYTHSCRIBE_E2_CONTROL="nakind")
    got, want = r["out"]["phone_clean_pl"].tolist()[2], r["ref"]["phone_clean_pl"].tolist()[2]
    print(f"[E2 {framework} C-nakind] phone_clean_pl[2] out={got!r} ref={want!r}")
    assert want is None and isinstance(got, float) and got != got, (got, want)
    pdt.assert_frame_equal(r["out"], r["ref"], check_exact=True)  # the witness: the frame equality alone is GREEN
    with pytest.raises(AssertionError, match="cell kinds differ"):  # RED: the per-cell kind check
        F.assert_same_result(r["out"], r["out_pl"], r["ref"], r["ref_pl"])
    assert r["shown"]["output"] != _canon_ref(app_copy[0], r["ref"])  # RED: the page differs from the reference


# ------------------------------------------------------------------------------------------------- T: the trips
def _gradio_pick(page, elem: str, value: str) -> None:
    box = page.locator(f"#{elem} input").first
    box.click()
    box.fill(value)
    page.locator(f'[role="option"][aria-label="{value}"], ul[role="listbox"] li[data-value="{value}"]').first.click()
    page.wait_for_timeout(200)


def _drive_gradio_trips(browser, app_dir: Path, env: dict, args) -> dict:
    gate_import("gradio")
    lo, hi, hour, pay, shown = args
    with GradioApp(app_dir / "gradio_app", env=env, timeout=180) as app:
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(app.url, wait_until="load")
        page.locator("#trips-run").wait_for(timeout=90_000)
        for elem, v in (("trips-fare-lo", lo), ("trips-fare-hi", hi), ("trips-shown", shown)):
            box = page.locator(f"#{elem} input")
            box.fill(str(v))
            box.press("Tab")
        _gradio_pick(page, "trips-hour", hour)
        _gradio_pick(page, "trips-pay", pay)
        page.locator("#trips-run").click()
        page.wait_for_function("() => { const c = document.querySelector('#trips-json'); "
                               "return c && /trips_stats/.test(c.innerText); }", timeout=180_000)
        shown_doc = json.loads(page.locator("#trips-json .cm-content").inner_text())
        out = {"doc": shown_doc, "status": page.locator("#trips-status textarea").input_value(),
               "check": page.locator("#trips-check textarea").input_value(),
               "label": page.locator("#trips-source").inner_text()}
        page.close()
    return out


def _drive_streamlit_trips(browser, app_dir: Path, env: dict, args) -> dict:
    gate_import("streamlit")
    lo, hi, hour, pay, shown = args
    with StreamlitApp(app_dir / "streamlit_app", env=env, timeout=180) as app:
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(app.url, wait_until="load")
        page.get_by_role("tab", name="Taxi trips").click()
        page.get_by_role("button", name="Compute").wait_for(timeout=120_000)

        def idle() -> None:
            page.wait_for_function(
                "() => !document.querySelector('[data-testid=stStatusWidget] [data-testid=stStatusWidgetRunningIcon]')"
                " && !/Running/.test((document.querySelector('[data-testid=stStatusWidget]')||{}).innerText||'')",
                timeout=60_000)
            page.wait_for_timeout(500)

        # the two-thumb fare slider: each thumb moved by its arrow keys, one unit (1.0) per press, from (0, 100)
        thumbs = page.locator('[data-testid="stSlider"] input')  # react-aria: one hidden range input per thumb
        for k, (start, target) in enumerate(((0.0, lo), (100.0, hi))):
            thumbs.nth(k).focus()
            key = "ArrowRight" if target > start else "ArrowLeft"
            for _ in range(int(abs(target - start))):
                page.keyboard.press(key)
            idle()
        for label, v in (("pickup hour", hour), ("payment type", pay)):
            sel = page.locator('[data-testid="stSelectbox"]').filter(has_text=label)
            sel.locator("input").click()
            page.keyboard.type(v)
            page.locator('[role="option"]').filter(has_text=v).first.click()
            idle()
        box = page.locator('[data-testid="stNumberInput"] input')
        box.fill(str(shown))
        box.press("Enter")
        idle()
        page.get_by_role("button", name="Compute").click()
        page.wait_for_function(
            "() => [...document.querySelectorAll('code')].some(e => e.textContent.includes('trips_stats'))",
            timeout=180_000)
        doc = next(t for t in page.eval_on_selector_all("code", "els => els.map(e => e.textContent)")
                   if "trips_stats" in t)
        lines = page.locator("body").inner_text().splitlines()
        out = {"doc": json.loads(doc), "status": next((ln for ln in lines if ln.startswith("trips:")), ""),
               "check": next((ln for ln in lines if ln.startswith("check: the")), ""),
               "label": next((ln for ln in lines if ln.startswith("data:")), "")}
        page.close()
    return out


TRIP_DRIVERS = {"gradio": _drive_gradio_trips, "streamlit": _drive_streamlit_trips}


def _run_trips(framework: str, browser, app_copy, **extra) -> dict:
    app_dir, _, env = app_copy
    env = {**env, **extra}
    page = TRIP_DRIVERS[framework](browser, app_dir, env, TRIP_ARGS)
    with open(env["PYTHSCRIBE_E2_TRIPS_DUMP"], "rb") as fh:
        d = pickle.load(fh)
    with open(app_dir / "_trips_in.pkl", "wb") as fh:
        pickle.dump(d, fh)
    ref = F.run_example(  # the oracle, in a child: the same data, filter recomputed, engine="python"
        "import pipeline\n"
        f"d = pickle.load(open({str(app_dir / '_trips_in.pkl')!r}, 'rb'))\n"
        "lo, hi, hour, pay, shown = d['args']\n"
        "view = pipeline.filter_trips(pipeline.trips(), lo, hi, hour, pay)\n"
        "ref, _ = pipeline.trips_calc(d['shown_input'], 'python')\n"
        "result = {'view_index': view.index.to_numpy(), 'ref': ref, 'n': len(view),\n"
        "          'label': pipeline.data_label(pipeline.trips())}\n",
        env={"DEMO_TRIPS_SOURCE": "synthetic", "DEMO_TRIPS_N": str(TRIPS_N)}, cwd=app_dir)
    return {"dump": d, "ref": ref, "page": page}


def _assert_trip_rows(out, ref) -> None:
    import pandas.testing as pdt

    pdt.assert_frame_equal(out, ref, check_exact=True)
    kinds = {c: [F.cell_kind(v) for v in out[c].tolist()] for c in out.columns}
    want = {c: [F.cell_kind(v) for v in ref[c].tolist()] for c in ref.columns}
    assert kinds == want, "cell kinds differ"


def _trips_engine_path(stats: dict, n: int) -> bool:
    names = {"tip_pct", "trip_minutes", "fare_months"}
    phone = stats.get("clean_phone_s") or stats.get("clean_phone_mut")
    return bool(phone) and names <= set(stats) and all(
        v["batch_crossings"] == 1 and v["batch_rows"] == n and v["fallbacks"] == 0
        for v in [stats[k] for k in names] + [phone])


@pytest.mark.parametrize("framework", ["gradio", "streamlit"])
def test_t_trips_filtered_and_computed_on_the_engine_equal_engine_python(framework, browser, app_copy, allow_fallback):
    """(`allow_fallback`: the `clean_phone_re` twin falls back to CPython on purpose; the four compiled kernels'
    counters are checked to show 0 fallbacks.)"""
    r = _run_trips(framework, browser, app_copy)
    d, ref, page = r["dump"], r["ref"], r["page"]
    print(f"[T {framework}] args={d['args']} matching={ref['n']} shown={len(d['output'])} stats={d['stats']} "
          f"twin={ {k: v for k, v in d['twin'].items() if k != 'warning'} } check={page['check']!r}")
    assert d["args"] == TRIP_ARGS, d["args"]                         # the filters set in the page reached it
    assert list(d["view_index"]) == list(ref["view_index"]) and ref["n"] > TRIP_ARGS[4]  # exactly the matching trips
    assert len(d["output"]) == TRIP_ARGS[4]
    _assert_trip_rows(d["output"], ref["ref"])                       # the rows shown == engine="python"'s
    assert _trips_engine_path(d["stats"], ref["n"]), d["stats"]      # every kernel over every matching trip
    t = d["twin"]
    assert t["fallbacks"] == 1 and t["batch_crossings"] == 0 and t["reason"] == "kernel-not-compilable", t
    assert t["equals_engine_python"] and t["equals_clean_phone_s"], t
    assert page["doc"]["trips_stats"] == d["stats"] and page["doc"]["rows_equal_engine_python"] is True
    assert d["by_trip_id"] is True and page["doc"]["rows_by_trip_id"] is True
    assert list(d["output"].columns)[0] == "trip_id" and set(d["output"]["trip_id"]) <= set(ref["view_index"])
    assert page["check"].endswith(": True"), page["check"]
    assert page["status"].startswith("trips: engine=wasm ran every kernel") and "no CPython fallback" in page["status"]
    assert "clean_phone_re ran on the CPython oracle" in page["status"].replace("`", ""), page["status"]  # (markdown)
    assert "SYNTHETIC SUBSTITUTE" in page["label"] and "rider_phone column is SYNTHETIC" in page["label"], page["label"]


@pytest.mark.parametrize("framework", ["gradio", "streamlit"])
def test_t_mutant_kernel_makes_the_trips_value_check_red(framework, browser, app_copy, allow_fallback):
    r = _run_trips(framework, browser, app_copy, PYTHSCRIBE_E2_CONTROL="mutant")
    d, ref, page = r["dump"], r["ref"], r["page"]
    bad = [i for i, (a, b) in enumerate(zip(d["output"]["phone_clean"].tolist(), ref["ref"]["phone_clean"].tolist()))
           if not (a == b or (a != a and b != b))]
    print(f"[T {framework} T-mutant] diverging phone_clean rows={bad[:5]} check={page['check']!r}")
    with pytest.raises(AssertionError):                               # RED: the value check
        _assert_trip_rows(d["output"], ref["ref"])
    assert bad
    assert page["check"].startswith("check: the") and ": False" in page["check"], page["check"]  # the page says so
    assert _trips_engine_path(d["stats"], ref["n"]), d["stats"]       # the mutant ran on the engine


@pytest.mark.parametrize("framework", ["gradio", "streamlit"])
def test_t_nojit_same_rows_but_the_trips_engine_path_check_is_red(framework, browser, app_copy, allow_fallback):
    r = _run_trips(framework, browser, app_copy, PYTHSCRIBE_NO_JIT="1")
    d, ref, page = r["dump"], r["ref"], r["page"]
    print(f"[T {framework} T-nojit] stats={d['stats']} status={page['status'][:160]!r}")
    _assert_trip_rows(d["output"], ref["ref"])                       # the app answers, exactly
    assert not _trips_engine_path(d["stats"], ref["n"])              # RED: the engine-path check
    assert all(v["fallbacks"] == 1 and v["batch_crossings"] == 0 for v in d["stats"].values()), d["stats"]
    assert page["status"].startswith("trips: WARNING: engine=wasm fell back to CPython"), page["status"]


@pytest.mark.parametrize("framework", ["gradio", "streamlit"])
def test_t_shift_results_one_row_off_make_the_trip_id_check_red(framework, browser, app_copy, allow_fallback):
    r = _run_trips(framework, browser, app_copy, PYTHSCRIBE_E2_CONTROL="shift")
    d, ref, page = r["dump"], r["ref"], r["page"]
    print(f"[T {framework} T-shift] by_trip_id={d['by_trip_id']} check={page['check']!r}")
    with pytest.raises(AssertionError):                               # RED: the value check
        _assert_trip_rows(d["output"], ref["ref"])
    assert d["by_trip_id"] is False and page["doc"]["rows_by_trip_id"] is False  # RED: the by-trip_id check
    assert page["check"].endswith("its own trip_id's inputs: False"), page["check"]
