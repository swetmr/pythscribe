"""NYC taxi trips with server benchmarks and paired browser and server kernels.

    streamlit run demos/streamlit_nyc_demo/app.py --server.port 8533
"""
from __future__ import annotations

import gzip
import logging
import os
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st
from streamlit import runtime

st.set_page_config(page_title="NYC taxi trips · compiled Python", layout="wide", initial_sidebar_state="expanded")
if not callable(getattr(st, "iframe", None)):
    st.error(f"This demo requires Streamlit with st.iframe. Install the tested streamlit==1.63.0 "
             f"(found {st.__version__}). See the README for the full dependency set.")
    st.stop()

sys.path.insert(0, str(Path(__file__).resolve().parent))

import browser_pages as bp  # noqa: E402
import nyc_common as common  # noqa: E402
import nyc_kernels as nk  # noqa: E402
import race  # noqa: E402

st.session_state["runs"] = st.session_state.get("runs", -1) + 1
RUNS = st.session_state["runs"]

st.html("<style>" + bp.CONTROL_CSS + """
  .stMainBlockContainer.block-container { padding-top: 3.75rem; padding-bottom: 4px; max-width: 1480px; }
  .block-container h1 { font-size: 20px; line-height: 24px; padding: 0; }
  .stMainBlockContainer p, [data-testid="stSidebar"] p { font-size: 13px; }
  [data-testid="stSidebar"] h2 { font-size: 18px; padding-block: 4px; }
  .stMainBlockContainer [data-testid="stHeading"] [data-testid="stMarkdownContainer"]:has(h1) {
    margin-bottom: 0;
  }
  .stTabs [role="tablist"] { gap: 0; width: 100%; border-bottom: 1px solid #b8c1cc; }
  .stTabs [role="tab"] {
    flex: 1 1 25%; box-sizing: border-box; min-width: 0; height: 40px; padding: 8px 12px;
    justify-content: center; text-align: center;
  }
  .stTabs [role="tab"] + [role="tab"] { border-left: 1px solid #b8c1cc; }
  .stTabs [role="tab"] p { font-size: 16px; font-weight: 600; margin: 0; }
  .stTabs [role="tabpanel"] { padding-top: 12px; }
  .stMainBlockContainer > [data-testid="stVerticalBlock"],
  [role="tabpanel"] > [data-testid="stVerticalBlock"] { gap: 12px; }
  [role="tabpanel"]:has(.st-key-r_fn) [data-testid="stColumn"] > [data-testid="stVerticalBlock"] { gap: 4px; }
  [role="tabpanel"] [data-testid="stCaptionContainer"] { margin: 0; }
  [role="tabpanel"] [data-testid="stCaptionContainer"] p { line-height: 1.25; margin: 0; }
  [data-testid="stSidebar"] [data-testid="stVerticalBlock"] { gap: .5rem; }
  [data-testid="stSidebar"] hr { margin-block: .5rem; }
  .stVerticalBlock[class*="st-key-paired-panel-"] {
    box-sizing: border-box; padding: 5px 14px;
    border: 1px solid var(--accent); border-radius: 10px;
  }
  .stVerticalBlock .paired-title {
    color: var(--accent); font: 700 14px/18px system-ui, sans-serif; margin: 0; padding: 0;
  }
  .stVerticalBlock[class*="st-key-native-control-"] { overflow: visible; }
  [class*="st-key-native-control-"] [data-testid="stSliderTickBar"],
  [class*="st-key-native-control-"] [data-testid="stSliderThumbValue"] { display: none; }
  [class*="st-key-native-control-"] .stSlider [role="group"] > [data-orientation] > div:first-child {
    height: 4px; left: -7px; right: -7px; border-radius: 999px;
    background: linear-gradient(to right, var(--accent) var(--position), #e2e5eb var(--position));
  }
  [class*="st-key-native-control-"] .stSlider [role="group"] > [data-orientation] > div:has(input[type="range"]) {
    width: 14px; height: 14px; background-color: var(--accent);
  }
  .clock { font-variant-numeric: tabular-nums; padding: 4px 10px; background: #f3f5f7; border-radius: 5px; }
  .legend-swatch { display: inline-block; width: .72em; height: .72em; border-radius: 50%; margin-right: .45em; }
""" + f"""
  [class*="st-key-paired-panel-browser-"] {{ --accent: {bp.GREEN}; }}
  [class*="st-key-paired-panel-server-"] {{ --accent: {bp.RED}; }}
  [class*="st-key-native-control-"] .stSlider [role="group"] {{ padding: 0 7px; }}
  [class*="st-key-native-control-"] .stSlider [role="group"] > [data-orientation] {{
    height: {bp.TRACK_HEIGHT}px; padding: 0;
  }}
</style>
""")


@st.cache_resource(show_spinner="Loading eligible NYC taxi trips…")
def trips_and_info():
    return common.load_trips()


@st.cache_resource(show_spinner="Building the WebAssembly kernels…")
def kernels():
    built = common.build_browser_kernels()
    shim = common.shim_path().read_text(encoding="utf-8")
    payloads = {}
    for name, (_, types, return_type, read_back) in nk.BROWSER_KERNELS.items():
        payloads[name] = {"fn": name, "wasm": built[name]["wasm_b64"], "shim": shim, "types": types,
                          "returnType": return_type, "readBack": read_back}
    build_id = time.perf_counter_ns()
    st.session_state["browser-kernel-build-id"] = build_id
    return built, payloads, build_id


@st.cache_resource
def fare_inputs():
    trips = trips_and_info()[0]
    cols = common.fare_columns(trips, len(trips))
    packed = common.pack_trips(cols)
    inputs = [cols[key].tolist() if key in ("miles", "minutes") else cols[key].astype(int).tolist()
              for key in common.FARE_INPUTS]
    return inputs, packed, float(cols["actual"].sum()), fare_counts(cols["actual"])


@st.cache_resource
def regression():
    trips = trips_and_info()[0]
    reg = common.regression_data(trips, len(trips))
    return reg, reg["x_train"].tolist(), reg["y_train"].tolist()


@st.cache_resource
def cluster_data():
    pts = common.cluster_points(trips_and_info()[0], common.CLUSTER_ROWS)
    return pts, pts["px"].tolist(), pts["py"].tolist(), {name: bp.b64(col, "<f8") for name, col in pts.items()}


@st.cache_resource
def references():
    return {}, threading.Lock()


def media_url(payload, coordinate):
    # Register each run so Streamlit keeps the asset live for this session.
    url = runtime.get_instance().media_file_mgr.add(payload, "application/octet-stream", coordinate)
    prefix = st.get_option("server.baseUrlPath").strip("/")
    return f"/{prefix}{url}" if prefix else url


def fare_counts(fares):
    bins = np.arange(0, bp.FARE_OVERFLOW + 2 * bp.FARE_BIN_WIDTH, bp.FARE_BIN_WIDTH)
    return np.histogram(np.clip(fares, 0, bp.FARE_OVERFLOW), bins)[0].tolist()


def timed(func, *args):
    start = time.perf_counter()
    result = func(*args)
    return result, (time.perf_counter() - start) * 1000


def timed_kernel(func, *args, record=True):
    result, ms = timed(func, *args)
    if not record:
        return result, ms, None
    key = f"kernel-invocations-{func.__name__}"
    invocation = st.session_state.get(key, 0) + 1
    st.session_state[key] = invocation
    return result, ms, invocation


def fare_whatif_py(settings, *, record=True):
    inputs = fare_inputs()[0]
    fares, by_hour = [0.0] * len(inputs[0]), [0.0] * 24
    total, ms, invocation = timed_kernel(nk.fare_whatif, *inputs, *settings, fares, by_hour, record=record)
    return {"total": total, "fares": np.asarray(fares, dtype="<f8"), "byHour": by_hour}, ms, invocation


def sgd_py(settings, *, record=True):
    reg, xl, yl = regression()
    weights = [0.0] * (reg["d"] + 1)
    loss, ms, invocation = timed_kernel(nk.sgd_fit, xl, yl, reg["n_train"], reg["d"], *settings, weights,
                                         record=record)
    return {"loss": loss, "weights": weights}, ms, invocation


def dbscan_py(settings, *, record=True):
    _, px, py, _ = cluster_data()
    labels = [0] * len(px)
    k, ms, invocation = timed_kernel(nk.dbscan, px, py, *settings, labels, [0] * len(px), [0] * len(px),
                                     record=record)
    return {"k": k, "labels": labels}, ms, invocation


def native_controls(kind):
    values = []
    for key, label, lo, hi, step, default, digits in bp.CONTROLS[kind]:
        with st.container(key=f"native-control-{key}", height=bp.CONTROL_HEIGHT, border=False, gap=None):
            st.html(f'<div class="control-label">{label}</div>')
            if key == "lr":
                value = st.select_slider(label, bp.LRS, value=bp.LRS[default], key=f"srv-{key}",
                                         format_func=lambda rate: f"{rate:.4f}", label_visibility="collapsed")
            else:
                value = st.slider(label, lo, hi, default, step, format=f"%.{digits}f" if digits else "%d",
                                  key=f"srv-{key}", label_visibility="collapsed")
                value = round(value, digits)
            position = bp.LRS.index(value) if key == "lr" else value
            st.html(f'<span class="control-value">{value:.{digits}f}</span>'
                    f'<style>.st-key-native-control-{key}{{--position:{100 * (position - lo) / (hi - lo)}%}}</style>')
        values.append(value)
    return tuple(values)


def paired_panels(kind, kernel_name, compute, defaults, shared, browser, prepare_view):
    left, right = st.columns(2, gap="medium")
    height = bp.result_height(kind, shared)
    with right.container(key=f"paired-panel-server-{kind}", gap=None):
        st.html('<h2 class="paired-title">Plain Python on the server</h2>')
        settings = native_controls(kind)
        result, ms, invocation = compute(settings)
        at_reference = settings == defaults
        view = prepare_view(result, settings)
        data = {**shared, "result": view, "ms": ms, "run": RUNS, "invocation": invocation,
                "atReference": at_reference}
        st.iframe(bp.server_result(kind, data), height=height)
    cache, lock = references()
    with lock:
        if kind not in cache:
            default_result = result if at_reference else compute(defaults, record=False)[0]
            ref = dict(default_result, settings=defaults)
            if kind == "whatif":
                ref["fares"] = gzip.compress(ref["fares"].tobytes(), compresslevel=1, mtime=0)
            elif kind == "train":
                ref.update(view if at_reference else prepare_view(default_result, defaults))
            cache[kind] = ref
        ref = cache[kind].copy()
    if kind == "whatif":
        ref["faresUrl"] = media_url(ref.pop("fares"), "stnyc-reference-fares")
    with left.container(key=f"paired-panel-browser-{kind}", gap=None):
        st.html('<h2 class="paired-title">Compiled in the browser</h2>')
        # Match the native rows above the result iframe with rows inside the browser iframe.
        corrupt = kind in ("whatif", "train") and os.environ.get("STNYC_TEST_CORRUPT_HOURLY") == "1"
        st.iframe(bp.browser_page(kind, browser_kernels[kernel_name], {**shared, **browser}, ref,
                                  corrupt=corrupt),
                  height=height + bp.CONTROL_HEIGHT * len(bp.CONTROLS[kind]))
    return settings, result


def fare_view(result, _settings):
    return {"total": result["total"], "byHour": result["byHour"], "fareCounts": fare_counts(result["fares"])}


def train_view(result, settings):
    reg = regression()[0]
    w = result["weights"]
    xte = reg["x_test"].reshape(-1, reg["d"])
    pred = w[0] + xte @ np.asarray(w[1:])
    icpt, coef = common.original_units(w, reg["mu"], reg["sd"])
    return {**result, "r2": common.r2(pred, reg["y_test"]), "epochs": settings[1],
            "original": [icpt, *coef], "pred": pred[:2000].tolist(), "recorded": reg["y_test"][:2000].tolist()}


def cluster_view(result, _settings):
    pts = cluster_data()[0]
    lab = np.asarray(result["labels"])
    names = np.where(lab < 0, "noise", np.char.add("#", lab.astype(str)))
    return {**result, "miles": pts["miles"].tolist(), "fare": pts["fare"].tolist(), "names": names.tolist()}


@st.cache_data
def numba_zone_key_probe() -> str:
    try:
        import numba
        from numba.core.errors import NumbaError
    except ImportError:
        return ""
    try:
        numba.njit(nk.zone_key)("Upper East Side North")
    except NumbaError as error:
        detail = str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
        return f"Numba probe refused the original function ({detail})."
    return "Numba probe ran the original function successfully on one zone name."


st.title("NYC taxi trips · compiled Python")
trips, info = trips_and_info()
with st.sidebar:
    st.subheader("Server reruns this session")
    st.html(f'<div style="font-size:1.4rem;font-weight:700;color:{bp.RED}" data-testid="server-rerun-count">{RUNS}</div>'
            '<div style="font-size:13px">Native Streamlit controls rerun the script. Browser sliders run locally.</div>')
    st.divider()
    st.markdown("**January 2023 yellow taxi trips**  \n[NYC Taxi & Limousine Commission](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page)")
    st.caption(f"{info['file_rows']:,} source rows · all {info['ordinary']:,} eligible trips for fares, training and the full race · {common.CLUSTER_ROWS:,} for clustering")
    st.html(f'<div style="font-size:14px"><span class="legend-swatch" style="background:{bp.GREEN}"></span>'
            f'Compiled in the browser<br><span class="legend-swatch" style="background:{bp.RED}"></span>'
            'Plain Python on the server</div>')

try:
    km, browser_kernels, build_id = kernels()
except Exception as error:
    logging.getLogger(__name__).exception("Could not build browser kernels")
    st.error(f"The browser kernels could not be built ({type(error).__name__}). See the Streamlit log for details.")
    st.stop()

with st.sidebar:
    st.markdown("**Browser kernel builds**")
    built_here = st.session_state.get("browser-kernel-build-id") == build_id
    if built_here:
        st.caption("Build times measured in this session")
    for name, v in km.items():
        duration = f"  ·  {v['seconds']:.2f} s" if built_here else ""
        st.caption(f"`{name}`  ·  {v['bytes']:,} bytes{duration}")

tab_race, tab_whatif, tab_train, tab_cluster = st.tabs(
    ["Server race", "What-if fares", "Train a fare predictor", "Cluster trips"])

with tab_whatif:
    st.caption("Simplified fare estimate using one average speed for the whole trip.")
    _, packed_trips, recorded_total, recorded_counts = fare_inputs()
    trips_url = media_url(packed_trips, "stnyc-trips")
    paired_panels("whatif", "fare_whatif", fare_whatif_py, tuple(bp.PUBLISHED.values()),
                  {"n": len(trips), "recordedTotal": recorded_total, "recordedCounts": recorded_counts},
                  {"tripsUrl": trips_url}, fare_view)

with tab_train:
    reg = regression()[0]
    st.caption(f"Linear regression by SGD in trip order, scored on {reg['n_test']:,} held-out trips.")
    paired_panels("train", "sgd_fit", sgd_py, (bp.LR_DEFAULT, bp.EPOCHS_DEFAULT),
                  {"features": common.FEATURES, "n_train": reg["n_train"]},
                  {"n": len(trips), "tripsUrl": trips_url, "mu": reg["mu"].tolist(), "sd": reg["sd"].tolist()}, train_view)
    design = np.column_stack([np.ones(reg["n_train"]), reg["x_train"].reshape(-1, reg["d"])])
    (w, *_), ms = timed(np.linalg.lstsq, design, reg["y_train"], None)
    xte = reg["x_test"].reshape(-1, reg["d"])
    score = common.r2(w[0] + xte @ w[1:], reg["y_test"])
    intercept, coefficients = common.original_units(w, reg["mu"], reg["sd"])
    st.caption(f"NumPy least-squares reference (closed form) · Solver call {ms:.2f} ms · Held-out R² {score:.4f}  \n"
               "Weights in table order · " + " / ".join(f"{v:.4f}" for v in [intercept, *coefficients]))

with tab_cluster:
    st.caption(f"DBSCAN on {common.CLUSTER_ROWS:,} trips · Groups neighbours within eps, including the trip itself.")
    settings, result = paired_panels("cluster", "dbscan", dbscan_py, (bp.EPS_DEFAULT, bp.MIN_DEFAULT),
                                    {"palette": bp.PALETTE}, cluster_data()[3], cluster_view)
    try:
        from sklearn.cluster import DBSCAN
    except ImportError:
        pass
    else:
        pts = cluster_data()[0]
        sample = np.column_stack([pts["px"], pts["py"]])
        fit, ms = timed(DBSCAN(eps=settings[0], min_samples=settings[1]).fit, sample)
        same_noise = np.array_equal(fit.labels_ < 0, np.asarray(result["labels"]) < 0)
        st.caption(f"scikit-learn DBSCAN reference (indexed search) · Fit call {ms:.2f} ms · "
                   f"{int(fit.labels_.max() + 1)} clusters · Same noise points: {same_noise}")

# ---- tab 1: the race (last in the script, so the other tabs are drawn before a long race blocks the run) --------
with tab_race:
    race_caption = st.empty()
    c1, c2, c3 = st.columns([2, 2, 1])
    fn_name = c1.selectbox("Function", list(race.FUNCTIONS), key="r_fn",
                           format_func=lambda n: f"{n}: {race.FUNCTIONS[n]['what']}")
    n_rows = c2.radio("Trips", [10_000, 100_000, len(trips)], index=2, horizontal=True, key="r_rows",
                      format_func=lambda n: f"All {n:,}" if n == len(trips) else f"{n:,}")
    c3.write("")
    go = c3.button("Run the race", type="primary", key="r_go")
    arms = race.FUNCTIONS[fn_name]["arms"]()
    labels = ['`engine=wasm(fallback="raise")`' if arm.kind == "compiled" else arm.label for arm in arms]
    race_caption.caption(f"Race arms in run order for `{fn_name}` · " + " · ".join(labels))
    if fn_name == "zone_key":
        probe = numba_zone_key_probe()
        if probe:
            st.caption(probe)

    def stopwatch(slot, label: str, fn, *args):
        """Run `fn(*args)` in a worker thread; tick a clock in `slot` until it ends. The time reported is measured
        around the call inside the worker."""
        box: dict = {}

        def work():
            try:
                start = time.perf_counter()
                box["out"] = fn(*args)
                box["seconds"] = time.perf_counter() - start
            except BaseException as error:  # noqa: BLE001 -- re-raised in the script thread
                box["error"] = error

        worker = threading.Thread(target=work, daemon=True)
        t0 = time.perf_counter()
        worker.start()
        while worker.is_alive():
            slot.markdown(f'<div class="clock">{label}: running… <b>{time.perf_counter() - t0:5.1f} s</b></div>',
                          unsafe_allow_html=True)
            worker.join(0.1)
        if "error" in box:
            raise box["error"]
        slot.markdown(f'<div class="clock">{label}: done in <b>{box["seconds"]:.3f} s</b></div>',
                      unsafe_allow_html=True)
        return box["out"], box["seconds"]

    if go:
        rows, tiny = trips.iloc[:n_rows], trips.iloc[:race.WARMUP_ROWS]
        clock = st.empty()
        warm = {}
        for arm in arms:
            if arm.prepare is not None:
                _, warm[arm.label] = stopwatch(clock, f"{arm.label} · 1,000-row warm-up call", arm.prepare, tiny)
        results, reference = [], None
        for arm in arms:
            out, seconds = stopwatch(clock, arm.label, arm.run, rows)
            if reference is None:
                reference = out
            results.append({"arm": arm.label, "kind": arm.kind, "note": arm.note,
                            "warm-up (s)": warm.get(arm.label), "seconds": seconds,
                            "same": race.same_answers(out, reference)})
        ref = pd.Series(np.asarray(reference))
        if fn_name == "fare_estimate":
            bins = np.arange(0, bp.FARE_OVERFLOW + 2 * bp.FARE_BIN_WIDTH, bp.FARE_BIN_WIDTH)
            chart = {"bins": bins[:-1].tolist(),
                     "estimate": np.histogram(np.clip(ref, 0, bp.FARE_OVERFLOW), bins)[0].tolist(),
                     "actual": np.histogram(np.clip(rows["fare_amount"], 0, bp.FARE_OVERFLOW), bins)[0].tolist()}
        elif fn_name == "vowel_score":
            vc = ref.value_counts().sort_index()
            chart = {"score": vc.index.tolist(), "trips": vc.tolist()}
        else:
            vc = ref.value_counts().head(10)
            chart = {"key": vc.index.tolist(), "trips": vc.tolist()}
        st.session_state["race"] = {"fn": fn_name, "rows": n_rows, "results": results, "chart": chart, "run": RUNS}
        clock.empty()

    res = st.session_state.get("race")
    if res is None:
        st.caption("No race yet in this session. Press Run.")
    else:
        plain = res["results"][0]["seconds"]
        table = pd.DataFrame([{
            "arm": r["arm"],
            "1,000-row warm-up call (s)": "" if r["warm-up (s)"] is None else f'{r["warm-up (s)"]:.3f}',
            "seconds": r["seconds"],
            "rows per second": res["rows"] / r["seconds"],
            "speed-up vs plain": f'{plain / r["seconds"]:.1f}x' if r["same"] else "—",
            "same answers on every row": "yes" if r["same"] else "NO",
            "what it runs": r["note"] or "the function as written",
        } for r in res["results"]])
        st.markdown(f"**Race result · `{res['fn']}` · {res['rows']:,} trips · Rerun {res['run']}**")
        st.dataframe(table.style.format({"seconds": "{:.3f}", "rows per second": "{:,.0f}"}),
                     hide_index=True, width="stretch")
        import altair as alt

        chart_height = 185
        left, right = st.columns(2)
        with left:
            st.caption("Seconds per arm (log scale; shorter is faster)")
            base = 10 ** np.floor(np.log10(table["seconds"].min()))     # the bars start here (a log axis has no 0)
            bars = alt.Chart(table).mark_bar().encode(
                x=alt.X("seconds", scale=alt.Scale(type="log", domainMin=base)), x2=alt.datum(base),
                y=alt.Y("arm", sort=None, title=None),
                color=alt.Color("arm", legend=None, scale=alt.Scale(domain=table["arm"].tolist(),
                                                                range=["#8b949e", "#1f7a46", "#4c6ef5", "#e8590c"][:len(table)])),
                tooltip=["arm", "seconds"]).properties(height=chart_height)
            st.altair_chart(bars, width="stretch")
        with right:
            ch = res["chart"]
            if res["fn"] == "fare_estimate":
                overflow = f"${bp.FARE_OVERFLOW} and above"
                st.caption(f"Plain-pandas estimate and recorded fare · \\${bp.FARE_BIN_WIDTH} bins · "
                           f"\\{overflow} in the last bin")
                series = ["Estimate", "Recorded fare amount"]
                bins = pd.DataFrame({"fare": ch["bins"], "bin": [
                    overflow if start == bp.FARE_OVERFLOW else f"${start} to under ${start + bp.FARE_BIN_WIDTH}"
                    for start in ch["bins"]
                ], series[0]: ch["estimate"], series[1]: ch["actual"]})
                counts = bins.melt(id_vars=["fare", "bin"], var_name="series", value_name="trips")
                fares = alt.Chart(counts).mark_line(point=True).encode(
                    x=alt.X("fare:Q", title="Fare ($)"), y=alt.Y("trips:Q", title="Trips"),
                    color=alt.Color("series:N", title=None,
                                    scale=alt.Scale(domain=series, range=["#1f7a46", "#8250df"])),
                    tooltip=[alt.Tooltip("bin:N", title="Fare bin"), alt.Tooltip("series:N", title="Series"),
                             alt.Tooltip("trips:Q", title="Trips", format=",d")]).properties(
                                 height=chart_height).interactive()
                st.altair_chart(fares, width="stretch")
            elif res["fn"] == "vowel_score":
                st.caption("Plain-pandas reference · Per-character scores")
                st.bar_chart(pd.DataFrame({"trips": ch["trips"]}, index=pd.Index(ch["score"], name="score")),
                             height=chart_height, color="#1f7a46")
            else:
                st.caption("Plain-pandas reference · Ten most common zone keys")
                st.bar_chart(pd.DataFrame({"trips": ch["trips"]}, index=pd.Index(ch["key"], name="key")),
                             height=chart_height, color="#1f7a46", horizontal=True)
        st.caption("Warm-up call times include execution, any data conversion, and compilation or cache lookup. "
                   "Speed-ups require a row-for-row match with plain pandas.")
