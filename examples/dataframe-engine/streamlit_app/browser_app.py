"""Filter the demos' taxi trips and clean their SYNTHETIC phones IN THE BROWSER TAB: compiled kernels, no rerun.

    pip install -e .[streamlit] -r examples/dataframe-engine/requirements.txt
    streamlit run examples/dataframe-engine/streamlit_app/browser_app.py

The rows are a slice of the one dataset of the demos, `data.load_trips` (the NYC TLC Yellow Taxi records plus the
SYNTHETIC `rider_phone` column; `DEMO_TRIPS_SOURCE=synthetic` uses the labelled synthetic substitute): the first
`DEMO_BROWSER_ROWS` trips (default 20000), a size the page displays, each with its `trip_id`. At start the server
compiles four kernels of `kernels.py` (the same functions the notebooks and the server apps use) to WebAssembly with
the `pyths` compiler, once per server process: `clean_phone_s`, `fare_months`, and the two ROW kernels `tip_pct` and
`trip_minutes`. The page calls a kernel with scalar arguments, so a row kernel is compiled from its own source with
its `row` parameter replaced by one parameter per field it reads (`row["tip_amount"]` becomes `tip_amount`); the page
says so. It also tries to compile `clean_phone_re` (the same cleaning with `re` / `.lower()`) for the browser: the
compiler refuses it, the page shows the refusal, and that column is computed on the server through `engine=wasm`,
whose CPython fallback runs it (one `WasmEngineFallbackWarning`, the result equal to `engine="python"`'s).

Inside the page, the controls filter the slice (fare range, pickup hour, payment type) and pick how many of the
matching rows to compute (default 1000); every change runs the four compiled kernels over those rows in the tab,
through the FFI shim the Gradio and Streamlit adapters use (`pythscribe/ffi/list_buffer.mjs`), and re-renders the
table there. Nothing is sent back: Streamlit does not rerun the script (the server-run counter stays at 1) and the tab
makes no network request.

Each computed row is compared, in the tab, with the same kernel run by CPython (`engine="python"`) on the server for
the same `trip_id` (the "differ from CPython" count). A missing phone (`None`) is not handed to `clean_phone_s`, whose
parameter is a `str`: the tab shows CPython's result for it, `None`, and counts it as missing. Only `streamlit` is
needed beyond pythscribe; the line above installs the server app's packages as well.
"""
from __future__ import annotations

import base64
import html
import importlib.util
import inspect
import json
import os
import sys
import tempfile
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import demo_deps  # noqa: E402

if importlib.util.find_spec("streamlit") is None:
    sys.exit(demo_deps.refusal("streamlit", ["streamlit"]))  # one line on stderr, exit status 1

import streamlit as st  # noqa: E402
import streamlit.components.v1 as components  # noqa: E402

import kernels  # noqa: E402
from pythscribe.build import build_kernel  # noqa: E402

import data  # noqa: E402

SLICE = int(os.environ.get("DEMO_BROWSER_ROWS", "20000"))  # the rows sent to the page (the first SLICE trips)
SOURCE = os.environ.get("DEMO_TRIPS_SOURCE", "tlc")
COLUMNS = ["tpep_pickup_datetime", "tpep_dropoff_datetime", "payment_type", "fare_amount", "tip_amount", "rider_phone"]
ROW_FIELDS = {"tip_pct": [("tip_amount", "float"), ("fare_amount", "float")],
              "trip_minutes": [("pickup_us", "int"), ("dropoff_us", "int")]}
SHIM = Path(importlib.util.find_spec("pythscribe").origin).parent / "ffi" / "list_buffer.mjs"
CONTROL = os.environ.get("PYTHSCRIBE_DEMO_CONTROL", "")  # the headless run's paired control only: "" in a real run


@st.cache_resource
def trips() -> tuple[list[list], str, dict]:
    """The slice, one `[trip_id, pickup hour, payment type, fare, phone, tip, pickup_us, dropoff_us]` row per trip,
    the source label, and `clean_phone_re` over the slice through `engine=wasm` on the server (its CPython fallback)."""
    df = kernels.epoch_us(data.load_trips(SLICE, columns=COLUMNS, source=SOURCE))
    hours = df["tpep_pickup_datetime"].dt.hour.tolist()
    phones = [None if p is None or p != p else p for p in df["rider_phone"].tolist()]
    rows = [[int(i), h, int(t), float(f), p, float(tp), int(a), int(b)] for i, h, t, f, p, tp, a, b in zip(
        df["trip_id"].tolist(), hours, df["payment_type"].tolist(), df["fare_amount"].tolist(), phones,
        df["tip_amount"].tolist(), df["pickup_us"].tolist(), df["dropoff_us"].tolist())]
    return rows, data.source_label(df), regex_twin(df["rider_phone"])


def regex_twin(s) -> dict:
    """`clean_phone_re` through `engine=wasm` on the server: it falls back to CPython; its warnings are counted."""
    import warnings

    from pythscribe import wasm
    from pythscribe.data import fallback_report
    from pythscribe.decorators import WasmEngineFallbackWarning

    before = {(r["function"], r["entry"], r["reason"]): r["calls"] for r in fallback_report()}
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        # the `bypass` control: the plain function in place of the engine
        got = s.map(kernels.clean_phone_re) if CONTROL == "bypass" else s.map(kernels.clean_phone_re, engine=wasm)
    ref = s.map(kernels.clean_phone_re)
    fw = [str(w.message) for w in caught if issubclass(w.category, WasmEngineFallbackWarning)]
    vals = [None if v is None or v != v else v for v in got.tolist()]
    after = {(r["function"], r["entry"], r["reason"]): r["calls"] for r in fallback_report()}
    return {"values": vals, "warnings": len(fw), "warning": fw[0] if fw else "",
            "fallbacks_reported": [[*k, n - before.get(k, 0)] for k, n in after.items() if n > before.get(k, 0)],
            "equals_engine_python": bool(got.equals(ref)),
            "equals_clean_phone_s": vals == [kernels.clean_phone_s(x) if isinstance(x, str) else None
                                             for x in s.tolist()]}


def source_of(fn, name: str) -> str:
    src = textwrap.dedent(inspect.getsource(fn)).rstrip() + "\n"
    head, body = src.split("\n", 1)
    if name in ROW_FIELDS:  # a row kernel: one scalar parameter per field it reads
        params = ", ".join(f"{c}: {t}" for c, t in ROW_FIELDS[name])
        head = f"def {name}({params}) -> float:"
        for c, _ in ROW_FIELDS[name]:
            body = body.replace(f'row["{c}"]', c)
        if "row" in body.replace("return", ""):
            raise ValueError(f"{name}: the row parameter is still read after the rewrite")
    else:
        head = head.replace(f"def {fn.__name__}(", f"def {name}(", 1)
    return head + "\n" + body


def build(fn, name: str) -> dict:
    src = source_of(fn, name)
    out = Path(tempfile.mkdtemp(prefix="pythscribe-browser-demo-"))
    info = build_kernel(out / "kernels.py", name, "@wasm\n" + src, quiet=True)
    return {"wasm_b64": base64.b64encode(info.wasm.read_bytes()).decode("ascii"), "bytes": info.wasm.stat().st_size,
            "source": src}


@st.cache_resource
def compiled() -> dict:
    """The four kernels compiled to WebAssembly, once per server process, into temporary directories (the repository
    is not written). The kernel text is each function's own source, as `python -m pythscribe.build` reads a `@wasm`
    function (a row kernel's `row` rewritten to its fields); the `mutant` control compiles `clean_phone_mut` under
    the name `clean_phone_s`."""
    phone = kernels.clean_phone_mut if CONTROL == "mutant" else kernels.clean_phone_s
    return {"clean_phone_s": build(phone, "clean_phone_s"), "fare_months": build(kernels.fare_months, "fare_months"),
            "tip_pct": build(kernels.tip_pct, "tip_pct"), "trip_minutes": build(kernels.trip_minutes, "trip_minutes")}


@st.cache_resource
def twin_build() -> str:
    """`clean_phone_re` built for the browser: the compiler's refusal text ("" if it compiled)."""
    if CONTROL == "bypass":  # the plain function needs no build: nothing is refused
        return ""
    try:
        build(kernels.clean_phone_re, "clean_phone_re")
    except Exception as e:  # noqa: BLE001 -- the refusal is what the page shows
        return f"{type(e).__name__}: {e}"
    return ""


st.set_page_config(page_title="Taxi trips in your browser", layout="wide")
st.session_state["runs"] = st.session_state.get("runs", 0) + 1
st.title("Filter taxi trips and clean their phones in your browser tab")
st.markdown(
    "The server compiled `clean_phone_s`, `fare_months`, `tip_pct` and `trip_minutes` (`kernels.py`) to WebAssembly "
    "once. Move a control: the compiled kernels run over the matching trips **inside this tab**, with no Streamlit "
    "rerun and no network request. Each result is compared with CPython's (`engine=\"python\"`), computed on the "
    "server for the same `trip_id`. The row kernels take a row; the tab passes scalars, so each is compiled from its "
    "own source with `row[\"<field>\"]` replaced by a parameter per field."
)
st.sidebar.subheader("Server script runs this session")
st.sidebar.html(f'<div style="font-size:2.4rem;font-weight:700" data-testid="server-runs">{st.session_state["runs"]}'
                "</div><div style='color:#888;font-size:12px'>a control change in the table would add one if it "
                "reran the script; it does not</div>")

try:
    module = compiled()
except Exception as e:  # noqa: BLE001 -- no compiler, or a compile refusal: say so; nothing runs in the tab
    st.error(f"the kernels could not be compiled for the browser ({type(e).__name__}: {e}).")
    st.stop()

rows, label, twin = trips()
twin_refusal = twin_build()
st.info(f"data: {label}. `rider_phone` is SYNTHETIC (seeded; not part of the TLC records). "
        f"Rows sent to this tab: {len(rows)} (the first {SLICE} trips; `DEMO_BROWSER_ROWS`).")
st.warning("`clean_phone_re` (the same cleaning with `re` / `.lower()`) cannot be compiled for the browser: "
           + (twin_refusal.split(" -- ")[0][:400] if twin_refusal else "IT COMPILED (unexpected)")
           + f". Its column is computed on the server through `engine=wasm`, which fell back to CPython: "
           f"{twin['warnings']} WasmEngineFallbackWarning; equal to engine=\"python\": {twin['equals_engine_python']}; "
           f"equal to clean_phone_s: {twin['equals_clean_phone_s']}.")
# what the server observed of the twin's column and its browser build (read by the headless check)
st.html('<div data-testid="twin-record" style="display:none">' + html.escape(json.dumps(
    {k: twin[k] for k in ("values", "warnings", "warning", "fallbacks_reported", "equals_engine_python",
                          "equals_clean_phone_s")}
    | {"refusal": twin_refusal})) + "</div>")
# CPython, on the server (engine="python"), keyed by trip_id (the payload's ref_* lists are indexed by trip_id)
ref = {"phone": [kernels.clean_phone_s(r[4]) for r in rows], "fare": [kernels.fare_months(r[3]) for r in rows],
       "tip": [kernels.tip_pct({"tip_amount": r[5], "fare_amount": r[3]}) for r in rows],
       "mins": [kernels.trip_minutes({"pickup_us": r[6], "dropoff_us": r[7]}) for r in rows]}
assert [r[0] for r in rows] == list(range(len(rows))), "the slice's trip_ids are 0..n-1 (the ref lists' index)"
payload = {"mods": {k: v["wasm_b64"] for k, v in module.items()}, "rows": rows, "ref": ref,
           "twin": twin["values"], "twin_refused": bool(twin_refusal), "shim": SHIM.read_text(encoding="utf-8"),
           "shift": CONTROL == "shift",  # the headless run's alignment control only: results keyed off by one row
           "bypass": CONTROL == "bypass"}  # its engine-bypass control only: CPython's results, no kernel called
st.caption("compiled modules: " + ", ".join(f"{k} {v['bytes']} bytes" for k, v in module.items())
           + ", sent once with the page")
with st.expander("the row kernels as compiled for the tab"):
    st.code(module["tip_pct"]["source"] + "\n" + module["trip_minutes"]["source"], language="python")

HTML = r"""
<div id="app" style="font-family:system-ui,sans-serif;font-size:14px">
  <label>fare from <input id="fmin" type="number" value="0" step="1" style="width:5em"> to
    <input id="fmax" type="number" value="100" step="1" style="width:5em"></label>
  <label style="margin-left:1em">pickup hour <select id="hour"><option value="all">all</option>__HOURS__</select></label>
  <label style="margin-left:1em">payment type <select id="pay"><option value="all">all</option>
    <option value="1">1 card</option><option value="2">2 cash</option><option value="3">3 no charge</option>
    <option value="4">4 dispute</option><option value="0">0 unknown</option></select></label><br>
  <label>rows to compute (of the matching trips): <b id="n-label"></b></label><br>
  <input id="n" type="range" min="1" max="__ROWS_MAX__" step="1" value="__N0__" style="width:70%">
  <span style="margin-left:1em">show
    <select id="filter"><option value="all">all</option><option value="clean">cleaned</option>
      <option value="rejected">rejected (None)</option><option value="missing">missing phone</option></select></span>
  <div id="status" data-ready="0" style="margin:.6em 0;font-family:ui-monospace,monospace">loading the kernels...</div>
  <table id="t" style="border-collapse:collapse"><thead><tr><th>trip_id</th><th>hour</th><th>payment</th><th>fare</th>
    <th>tip</th><th>tip_pct (tab)</th><th>trip_minutes (tab)</th><th>fare_months (tab)</th>
    <th>rider_phone (SYNTHETIC)</th><th>clean_phone_s (tab)</th><th>CPython</th>
    <th>clean_phone_re (server, CPython fallback)</th></tr></thead><tbody></tbody></table>
  <pre id="results" hidden></pre>
</div>
<style>#t td,#t th{border:1px solid #ddd;padding:2px 8px;text-align:left}</style>
<script type="module">
const P = __PAYLOAD__;
const status = document.getElementById("status");
let netBefore = 0;
try {
  const ffi = await import(URL.createObjectURL(new Blob([P.shim], { type: "text/javascript" })));
  const load = async (b64) => {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return ffi.instantiate(bytes.buffer);
  };
  const K = {};
  for (const name of ["clean_phone_s", "fare_months", "tip_pct", "trip_minutes"]) K[name] = await load(P.mods[name]);
  netBefore = performance.getEntriesByType("resource").length;
  let calls = 0, runs = 0;
  const $ = (id) => document.getElementById(id);
  const slider = $("n"), filter = $("filter");
  const tbody = document.querySelector("#t tbody");
  const cell = (v) => (v === null ? "None" : JSON.stringify(v));
  const f = (name, types, args, rt) => { calls++; return ffi.call(K[name], name, types, args, { returnType: rt }).value; };
  function run() {
    const fmin = Number($("fmin").value), fmax = Number($("fmax").value), hour = $("hour").value, pay = $("pay").value;
    const n = Number(slider.value);
    const c0 = calls;
    const t0 = performance.now();
    const ids = [];
    for (const r of P.rows) {
      if (ids.length >= n) break;
      const [id, h, t, fare] = r;
      if (fare >= fmin && fare <= fmax && (hour === "all" || h === Number(hour)) && (pay === "all" || t === Number(pay))) ids.push(id);
    }
    const out = ids.map((id) => {
      const [, , , fare, phone, tip, pu, du] = P.rows[id];
      if (P.bypass) {  // the control: the server's CPython results shown, the page's own counter still moved
        calls += 3 + (phone === null ? 0 : 1);
        return { id, fare: P.ref.fare[id], tip: P.ref.tip[id], mins: P.ref.mins[id], phone: P.ref.phone[id] };
      }
      return { id, fare: f("fare_months", ["float"], [fare], "float"),
               tip: f("tip_pct", ["float", "float"], [tip, fare], "float"),
               mins: f("trip_minutes", ["int", "int"], [pu, du], "float"),
               // a missing phone is not a str: never handed to the kernel
               phone: phone === null ? null : f("clean_phone_s", ["str"], [phone], "str | None") };
    });
    if (P.shift) { const k = out.map((o) => o.id); out.forEach((o, j) => { o.id = k[(j + 1) % k.length]; }); }
    const ms = performance.now() - t0;
    runs++;
    let cleaned = 0, rejected = 0, missing = 0, differ = 0, twinDiffer = 0;
    const shown = [];
    for (const o of out) {
      const r = P.rows[o.id];
      const kind = r[4] === null ? "missing" : o.phone === null ? "rejected" : "clean";
      if (kind === "missing") missing++; else if (kind === "rejected") rejected++; else cleaned++;
      if (o.phone !== P.ref.phone[o.id] || !Object.is(o.fare, P.ref.fare[o.id]) || !Object.is(o.tip, P.ref.tip[o.id])
          || !Object.is(o.mins, P.ref.mins[o.id])) differ++;
      if (P.twin[o.id] !== P.ref.phone[o.id]) twinDiffer++;
      if ((filter.value === "all" || filter.value === kind) && shown.length < 15) shown.push([o, kind]);
    }
    tbody.innerHTML = shown.map(([o, kind]) => { const r = P.rows[o.id]; return `<tr data-kind="${kind}" data-id="${o.id}">`
      + `<td>${o.id}</td><td>${r[1]}</td><td>${r[2]}</td><td>${r[3]}</td><td>${r[5]}</td><td>${o.tip}</td><td>${o.mins}</td>`
      + `<td>${o.fare}</td><td>${cell(r[4]).replace(/</g, "&lt;")}</td><td>${cell(o.phone)}</td>`
      + `<td>${cell(P.ref.phone[o.id])}</td><td>${cell(P.twin[o.id])}</td></tr>`; }).join("");
    $("n-label").textContent = n;
    const net = performance.getEntriesByType("resource").length - netBefore;
    status.textContent = `${ids.length} matching trips computed in ${ms.toFixed(1)} ms in this tab (tip_pct, `
      + `trip_minutes, fare_months, clean_phone_s): ${cleaned} phones cleaned, ${rejected} rejected, ${missing} missing; `
      + `${differ} differ from CPython; clean_phone_re (server, CPython fallback) differs from clean_phone_s on `
      + `${twinDiffer}; network requests since load: ${net}`;
    Object.assign(status.dataset, { ready: "1", n: ids.length, ms: ms.toFixed(3), cleaned, rejected, missing, differ,
      twindiffer: twinDiffer, calls, lastcalls: calls - c0, runs, net,
      how: Object.values(K).map((k) => k.how).join(","),
      export: String(Object.entries(K).every(([name, k]) => k.exportNames.includes(name))) });
    $("results").textContent = JSON.stringify({ ids, filters: { fmin, fmax, hour, pay }, out });
  }
  for (const el of [slider, $("fmin"), $("fmax")]) el.addEventListener("input", run);
  for (const el of [filter, $("hour"), $("pay")]) el.addEventListener("change", run);
  run();
} catch (e) {
  status.textContent = "the kernels did not run in this tab: " + String((e && e.message) || e);
  status.dataset.error = String((e && e.message) || e);
}
</script>
"""
page_json = json.dumps(payload).replace("</", "<\\/")  # no "</script>" can end the script element early
hours = "".join(f'<option value="{h}">{h}</option>' for h in range(24))
components.html(HTML.replace("__ROWS_MAX__", str(len(rows))).replace("__N0__", str(min(1000, len(rows))))
                .replace("__HOURS__", hours).replace("__PAYLOAD__", page_json),
                height=760, scrolling=True)
