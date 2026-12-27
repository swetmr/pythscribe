# pythscribe `@wasm` demos

Self-contained demos of compiling Python with pythscribe: `engine=wasm` on pandas, and `@wasm` running
**in the browser** with no server round-trip. Everything here needs only the `pythscribe` pip package (which bundles the `pyths`
compiler) plus the extras in `requirements.txt`.

```
pip install -r requirements.txt
```

Run the commands below from this `demos/` folder.

## 1. `gradio_multitab_demo.ipynb` — Gradio, client-side `@wasm` across a full app
A multi-tab Gradio app (launched inline from the notebook), four focused tabs, each making a distinct
point: an **isomorphic card (Luhn) validator** and an **on-device PII scan** (client-side via Gradio's
`js=` hook — the number/text **never leaves the browser**); a **server-side image filter** (`@wasm` vs
plain Python, ~50×); and the **placement-ceiling** tab — a compiled-`@wasm` slider (the loan calculator
looped 20k×, ~tens of ms in the browser, 0 server calls) beside a native server-callback slider that
round-trips (~1 s per drag).

A **🔒 network monitor** (top-right) proves the privacy claim rather than asserting it: it instruments
`fetch`/`XHR` and counts data actually POSTed to the server. Type a card number in the Luhn/PII tabs
and it stays **0** (nothing left the browser); it only ticks when a tab genuinely round-trips (the
image filter, or the placement-ceiling native slider).

Run: open in Jupyter and run all cells (the last cell calls `app.launch(...)`).

## 2. `wasm_features_demo.ipynb` — the honest `@wasm` capability + timing tour
Compiled `@wasm` vs plain Python vs NumPy vs Numba across representative kernels (edit-distance,
crc32, viterbi, k-means, feature-hashing, mandelbrot, …): median-of-100 timing with bootstrap CIs,
`@wasm == Python` bit-for-bit correctness, a fuel-sandbox trap, and the server == browser == CPython
isomorphism. Honest about where NumPy/Numba win — the point is fidelity + browser/sandbox placement.

Run: open in Jupyter and run all cells.

**Speedup gate.** The notebook carries a benchmark of record (`BENCHMARK_SPEEDUPS`: the
median-of-100 `@wasm` speedup over plain Python per kernel, all seven on the `server` path) and refuses a
run where any kernel drops below half its benchmark or below 1.0×. A plain local run is **HARD** (an
`AssertionError` stops it); set `PYTHSCRIBE_PERF_MODE=soft` to get a `WARNING` per kernel instead — the
mode CI / shared runners use, since timing is host-varying and must never red a shared runner. The gate
is exercised both ways by `tests/pythscribe/test_wasm_speedup.py`.

## 3. `streamlit_slider_demo/` — Streamlit, a slider with **zero server reruns**
Streamlit reruns the whole script on every widget interaction. This demo puts a compiled-`@wasm`
slider (recomputes **inside the component iframe**, 0 reruns, a fraction of a second) beside a native
`st.slider` wired to the SAME function in plain Python on the server (a full script rerun + "Running…"
spinner, several seconds per drag). Same math, two placements — the sharpest illustration of the Streamlit rerun ceiling.

It uses `client_callback(fn, shape="node")` + `slider_compute(...)` from `pythscribe.streamlit`. Note
this Streamlit path is narrower and less ergonomic than `@wasm` in Gradio (which has a first-class `js=`
hook): the host is one slider driving an arity-1 scalar kernel. `streamlit_slider_demo/app.py` shows the whole call,
and the docstrings of `pythscribe.streamlit.slider_compute` and `client_callback` describe the API.

```
streamlit run streamlit_slider_demo/app.py
```

## 4. `data_engine_final.ipynb` — `engine=wasm` on pandas in five minutes
Plain Python per-row functions (`s.map(f)`, `df.apply(f, axis=1)`) compiled to WebAssembly and run over the
whole column in one call: the same answers as plain Python, where it is faster and where it is not (vectorised
NumPy, tiny tables of cheap functions), plus functions Numba cannot run (text columns, `None` on a nullable
column). Every number is measured when you run the notebook.

Run: open in Jupyter and run all cells.

## 5. `nyc_taxi_final_cloud.ipynb` — NYC taxi trips: `engine=wasm` next to NumPy, Numba, Bodo, Spark and Flink
One million real NYC TLC yellow-cab trips (January 2023) and three per-row functions (`fare_estimate`,
`vowel_score`, `zone_key`), timed in-process against NumPy, Numba and Bodo and then run as Spark and Flink UDFs,
with every method's answers checked against pandas. The committed copy carries the outputs of a run on a
machine with a JVM; Spark and Flink need their own environments to re-run those sections.

## 6. `streamlit_nyc_demo/` — Streamlit on the full NYC taxi data, server and browser side by side
Four tabs on the NYC TLC trips (2,922,625 eligible; clustering uses a 10,000-trip sample): a race (plain pandas vs `engine=wasm` vs NumPy, and Numba when
installed), what-if fares, a fare predictor trained by SGD, and DBSCAN clustering. Each of the last three shows the
same kernel twice: a browser slider that recomputes inside the page with zero reruns and zero network requests, and
a server slider running plain Python. Sized for a 1536 × 864 viewport. See
[`streamlit_nyc_demo/README.md`](streamlit_nyc_demo/README.md) for the tested dependency set.

```
python -m streamlit run streamlit_nyc_demo/app.py --server.port 8533
```

## Notes
- The notebooks' `@wasm` kernels **compile on first call** (they need `pyths`, bundled in the wheel);
  no build step required.
- The Streamlit app ships **prebuilt artifacts** in `streamlit_slider_demo/__pythscribe__/`, so it
  runs immediately; to rebuild after editing the kernel:
  `python -m pythscribe.build streamlit_slider_demo/kernels.py`.
- `assets/photo_640x480.jpg` is the sample image for the Gradio image-filter tab.
