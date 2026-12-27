# NYC taxi trips: full-data Streamlit demo

A Streamlit app that shows, on real NYC taxi data, what compiling ordinary Python functions with pythscribe does:
on the server through `engine=wasm`, and inside the browser tab.

```bash
python -m pip install pythscribe==0.2.10 streamlit==1.63.0 pandas==3.0.5 numpy==2.4.6 numba==0.65.1 pyarrow==25.0.1 altair==6.2.2
python -m streamlit run demos/streamlit_nyc_demo/app.py --server.port 8533
```

Run these commands from the repository root. This is the tested dependency set. Streamlit needs `st.iframe` and
pandas needs `engine=` support for both `apply` and `map`. Numba is optional. The first start downloads the data
(about 48 MB) if needed and builds three browser kernels with the compiler pinned by PythScribe.

## The four tabs

1. **Race on the server.** Pick a function (`fare_estimate`, `vowel_score`, `zone_key`) and 10k / 100k / all 2,922,625 eligible trips (default),
   press Run. Plain pandas, `engine=wasm(fallback="raise")`, and NumPy run in sequence with a live stopwatch.
   The `fare_estimate` and `vowel_score` races also run a Numba arm when Numba is installed.
   The 1,000-row warm-up call includes the execution, any conversions, and
   compilation or cache lookup. The table shows the elapsed time for every arm and a speed-up only for arms whose
   answers match row for row. The distribution chart shows the plain-pandas reference. The `zone_key` NumPy arm
   uses `frompyfunc` to call the original Python function once per name. Both fare distributions use $2 bins
   with a final bin for fares of $98 and above.
2. **What-if fares.** Five sliders for the fare rules. Each panel recomputes all 2,922,625 eligible trips'
   fares on every move and redraws estimated
   fare revenue, hourly sums and the comparison with recorded fare amounts. The simplified estimate uses one
   average speed for the whole trip. The first displayed timing measures the first kernel call in the iframe.
3. **Train a fare predictor.** Linear regression by plain SGD (one update per trip, in order) on distance,
   duration, pickup hour, weekday and airport pickup. Both panels train on the first 80% (2,338,100 trips)
   and score R² on the remaining 584,525. The scatter shows the first 2,000 held-out trips. The NumPy
   closed-form least-squares reference is timed during each Streamlit run.
4. **Cluster trips.** DBSCAN on 10,000 trips (log distance vs log fare, standardized), re-clustered in each
   panel on every eps or min-samples move. scikit-learn's DBSCAN
   is shown as a reference only if it is installed.

Each Streamlit rerun recomputes and times all three plain-Python kernels. The sidebar counts reruns from zero.
The sidebar shows build times in the session that builds the browser kernels and byte sizes in every session.
Browser sliders run locally with zero network requests and zero Streamlit reruns. The green browser tracks and
red server tracks are styled for Firefox and Chromium. At the reference settings, the browser compares all 2,922,625
fares, 24 hourly sums and total, or all 10,000 DBSCAN labels and the cluster count. The predictor compares the six
standardized SGD weights, last-epoch loss, and plotted recorded fares exactly. Held-out R², original-unit weights,
and plotted predictions allow an absolute difference of `1e-10 + 1e-12 × |server value|` for floating-point
evaluation order. At other settings the badge row stays blank. The predictor and cluster scatter
titles count points outside the plotted axes on each side.

`check_kernels.py` compares the kernels at several settings via the browser's FFI shim under Node.js 22
and verifies the decoded fare inputs and standardized predictor inputs against the Python arrays.
The Playwright 1.62.0 drive checks layout, slider colours and behaviour and refreshes four screenshots at 1536×864.

```bash
python demos/streamlit_nyc_demo/check_kernels.py
python -m pip install playwright==1.62.0
python -m playwright install chromium firefox
python demos/streamlit_nyc_demo/drive_headless.py http://127.0.0.1:8533 --browser chromium
python demos/streamlit_nyc_demo/drive_headless.py http://127.0.0.1:8533 --browser firefox --viewport 1536x864
```

Run `python demos/streamlit_nyc_demo/check_kernels.py --corrupt-hourly` for the offline negative control. It changes
one hourly sum and exits 1 with a `[DIFFERENT]` line showing both elapsed times.

For the browser negative control, start a separate Streamlit process with `STNYC_TEST_CORRUPT_HOURLY=1` on another
port in 8540–8549. Run the same drive against that URL with `--expect-corruption`. The test changes one displayed
hourly sum and the displayed held-out R² and requires both badges to turn red. This run preserves the normal
screenshots.

## Browser transfer

The what-if and predictor iframes share a single 16.77 MiB gzip download from Streamlit's same-origin
media endpoint. The payload stores integer cents, seconds and categorical columns, with a bit-for-bit
round-trip check before serving. The browser decodes those values as float64 and standardizes the
predictor features with the server's training statistics. Default fare results come from a second gzip
asset so the reference badge can compare every fare exactly. The server caches the reference results
per process and recomputes and times its displayed invocations on every rerun. The normal launch command
above works with the default Streamlit configuration.

DBSCAN scans all pairs of points (100 million distances at 10,000 trips), roughly 0.4 seconds through the
browser shim in Node and about 20 seconds in plain Python.

## Data

The NYC Taxi & Limousine Commission's yellow-taxi trip records for January 2023 and its taxi-zone lookup table
(https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page), published under the City of New York's open-data
terms of use. They are downloaded once into the user cache directory (`pythscribe-demos/tlc`) and checked against:

| file | SHA-256 |
|---|---|
| `yellow_tripdata_2023-01.parquet` | `32df6f67578fa86c484a6b5ef23a5281992ff085521082340b0f9e5889e9a572` |
| `taxi_zone_lookup.csv` | `1a99e105092230f8620f301edcca7f80d3080642ff404d28ed957d3fa222c8ed` |

The app keeps ordinary trips (positive fare and distance, distance under 100 miles, 1 to 180 minutes, a rate code)
and shuffles them with `random_state=0`. All eligible trips are available to the race, fare and training tabs; the
first 10,000 go into DBSCAN.

## Files

* `app.py`: the Streamlit app.
* `nyc_kernels.py`: the functions: the three race functions with their NumPy / Numba rewrites, and the three browser
  kernels (`fare_whatif`, `sgd_fit`, `dbscan`).
* `nyc_common.py`: data download, filtering and packing, and kernel building.
* `browser_pages.py`: the HTML / JavaScript of the three in-browser panels.
* `trip_data.mjs`: the shared browser and Node trip decoder and predictor preprocessing.
* `race.py`: the arms of the race.
* `check_kernels.py`, `shim_runner.mjs`: compiled vs plain-Python checks.
* `drive_headless.py`: drives a running app with Playwright and takes the screenshots in `screenshots/`.

The demo is sized for a 1536 × 864 viewport. Clustering intentionally retains a 10,000-trip sample (DBSCAN scans all pairs).

