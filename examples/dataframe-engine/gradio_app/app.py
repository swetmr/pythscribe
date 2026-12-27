"""Filter and compute the demos' taxi trips, and clean an edited table, in Gradio ON THE SERVER with `engine=wasm`.

    pip install -e .[gradio] -r examples/dataframe-engine/requirements.txt
    python examples/dataframe-engine/gradio_app/app.py

"Taxi trips": the one dataset of the demos (`data.load_trips`, `DEMO_TRIPS_N` rows, default 10000000;
`DEMO_TRIPS_SOURCE=synthetic` for the labelled synthetic substitute), filtered by fare range, pickup hour and payment
type; "Compute" runs `pipeline.trips_handle`: `tip_pct`, `trip_minutes`, `fare_months` and `clean_phone_s` on the
SYNTHETIC `rider_phone`, with `engine=wasm` over every matching trip, shows the first rows, checks them against
`engine="python"` and shows `clean_phone_re` (the `re` twin) falling back to CPython with its warning.

"Edit a table": the "Clean" handler runs `pipeline.clean_table`: `s.map(clean_phone_s, engine=wasm)`,
`df.apply(order_total, axis=1, engine=wasm)` and polars `pl.col("phone").map_batches(wasm(clean_phone_s))` on the
table as you edited it. The status line shows the engine's batch crossings, or every CPython fallback and its warning.
If gradio, pandas, polars or pyarrow (`demo_deps.manifest("gradio")`) is missing, the app exits at start with one
message naming it and the install line above.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import demo_deps  # noqa: E402

if (_refusal := demo_deps.check("gradio")) is not None:
    sys.exit(_refusal)  # once, at start, before gradio is imported: one line on stderr, exit status 1

import gradio as gr  # noqa: E402

import pipeline  # noqa: E402

with gr.Blocks(title="pythscribe engine=wasm: taxi trips and a table") as demo:
    gr.Markdown("## Taxi trips")
    trips_label = gr.Markdown(pipeline.config_label(), elem_id="trips-source")
    with gr.Row():
        fare_lo = gr.Number(value=0.0, label="fare from", elem_id="trips-fare-lo")
        fare_hi = gr.Number(value=100.0, label="fare to", elem_id="trips-fare-hi")
        hour = gr.Dropdown(pipeline.HOURS, value="all", label="pickup hour", elem_id="trips-hour")
        payment = gr.Dropdown(list(pipeline.PAYMENT_TYPES), value="all", label="payment type", elem_id="trips-pay")
        shown = gr.Number(value=50, precision=0, label="rows shown", elem_id="trips-shown")
    compute = gr.Button("Compute", elem_id="trips-run")
    trips_status = gr.Textbox(label="engine status", interactive=False, elem_id="trips-status")
    trips_check = gr.Textbox(label="check", interactive=False, elem_id="trips-check")
    trips_out = gr.Dataframe(label="the first matching trips (computed on the server with engine=wasm)",
                             interactive=False, elem_id="trips-out")
    trips_json = gr.Code(label="engine counters and aggregates over every matching trip", language="json",
                         elem_id="trips-json")
    compute.click(pipeline.trips_handle, inputs=[fare_lo, fare_hi, hour, payment, shown],
                  outputs=[trips_out, trips_status, trips_check, trips_json, trips_label])

    gr.Markdown("## Edit a table")
    gr.Markdown(
        "Edit the table, then **Clean**. The server runs `clean_phone_s` (`kernels.py`: ten **ASCII** digits after "
        "the separators and a `+1` / `1` / `001` prefix, else `None`) and the row kernel `order_total` through "
        "`engine=wasm` (pandas `Series.map`, `df.apply(axis=1)`, polars `map_batches`)."
    )
    table = gr.Dataframe(value=pipeline.initial_table(), interactive=True, label="customers (editable)",
                         datatype=["str", "str", "number", "number", "number"], elem_id="e2-input")
    run = gr.Button("Clean", elem_id="e2-clean")
    result = gr.Dataframe(label="cleaned on the server (engine=wasm)", interactive=False, elem_id="e2-output")
    status = gr.Textbox(label="engine status", interactive=False, elem_id="e2-status")
    canon = gr.Code(label="result (canonical JSON) and engine stats", language="json", elem_id="e2-canon")
    run.click(pipeline.handle, inputs=table, outputs=[result, status, canon])

if __name__ == "__main__":
    demo.launch(server_name="127.0.0.1", server_port=int(os.environ.get("GRADIO_SERVER_PORT", "7860")))
