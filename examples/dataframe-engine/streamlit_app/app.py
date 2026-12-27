"""Filter and compute the demos' taxi trips, and clean an edited table, in Streamlit ON THE SERVER with `engine=wasm`.

    pip install -e .[streamlit] -r examples/dataframe-engine/requirements.txt
    streamlit run examples/dataframe-engine/streamlit_app/app.py

Tab "Taxi trips": the one dataset of the demos (`data.load_trips`, `DEMO_TRIPS_N` rows, default 10000000;
`DEMO_TRIPS_SOURCE=synthetic` for the labelled synthetic substitute), filtered by fare range, pickup hour and payment
type; "Compute" runs `pipeline.trips_handle` (the same handler as the Gradio app): `tip_pct`, `trip_minutes`,
`fare_months` and `clean_phone_s` on the SYNTHETIC `rider_phone`, with `engine=wasm` over every matching trip; the
first rows are shown and checked against `engine="python"`, and `clean_phone_re` (the `re` twin) is shown falling back
to CPython with its warning.

Tab "Edit a table": "Clean" runs `pipeline.clean_table` on the table as edited in `st.data_editor`: `s.map(clean_phone_s,
engine=wasm)`, `df.apply(order_total, axis=1, engine=wasm)` and polars `pl.col("phone").map_batches(
wasm(clean_phone_s))`. The status line shows the engine's batch crossings, or every CPython fallback and its warning.
If pandas, polars or pyarrow is missing, the page shows one error naming it and the install line above, and stops; if
streamlit itself is missing (`demo_deps.manifest("streamlit")`), the script exits with that message on stderr.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import demo_deps  # noqa: E402

_missing = demo_deps.missing("streamlit")  # checked before streamlit is imported
if "streamlit" in _missing:
    sys.exit(demo_deps.refusal("streamlit", _missing))  # no page to show it on: one line on stderr, exit status 1

import streamlit as st  # noqa: E402

if _missing:
    st.error(demo_deps.refusal("streamlit", _missing))  # the whole page: no table, no Clean button
    st.stop()

import pipeline  # noqa: E402

st.title("pythscribe engine=wasm: taxi trips and a table")
table_tab, trips_tab = st.tabs(["Edit a table", "Taxi trips"])

with table_tab:
    st.markdown(
        "Edit the table, then **Clean**. The server runs `clean_phone_s` (`kernels.py`: ten **ASCII** digits after "
        "the separators and a `+1` / `1` / `001` prefix, else `None`) and the row kernel `order_total` through "
        "`engine=wasm` (pandas `Series.map`, `df.apply(axis=1)`, polars `map_batches`)."
    )
    edited = st.data_editor(pipeline.initial_table(), key="customers", hide_index=True, num_rows="fixed")
    if st.button("Clean"):
        out, status, canon = pipeline.handle(edited)
        (st.warning if status.startswith("WARNING") else st.info)(status)
        st.subheader("cleaned on the server (engine=wasm)")
        st.table(out)
        st.code(canon, language="json")

with trips_tab:
    label = st.empty()
    label.markdown(pipeline.config_label())
    c1, c2, c3, c4 = st.columns(4)
    fare = c1.slider("fare range", -50.0, 300.0, (0.0, 100.0), step=1.0)
    hour = c2.selectbox("pickup hour", pipeline.HOURS)
    payment = c3.selectbox("payment type", list(pipeline.PAYMENT_TYPES))
    shown = c4.number_input("rows shown", min_value=0, max_value=1000, value=50, step=10)
    if st.button("Compute"):
        rows, status, check, doc, data_label = pipeline.trips_handle(fare[0], fare[1], hour, payment, int(shown))
        label.markdown(data_label)  # the trips are loaded once per server process (pipeline.trips)
        (st.error if "unavailable" in status else st.warning if "WARNING" in status else st.info)(status)
        (st.success if check.endswith("True") else st.error)(check)
        st.table(rows)
        st.code(doc, language="json")
