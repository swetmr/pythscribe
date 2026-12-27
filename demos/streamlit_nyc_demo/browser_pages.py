"""The three in-browser pages (what-if fares, the fare predictor, clustering) as self-contained HTML.

Each page carries its compiled kernel (WebAssembly, base64) and pythscribe's FFI shim
(`pythscribe/ffi/list_buffer.mjs`). The fare tabs share one trip download. Every control change calls the kernel
and redraws the charts inside the tab without a Streamlit rerun or network request.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

import numpy as np

CONTROL_HEIGHT = 22
TRACK_HEIGHT = 18
CONTROL_CSS = """
  .control, .stVerticalBlock[class*="st-key-native-control-"] {
    box-sizing: border-box; height: %dpx; display: grid;
    grid-template: minmax(0, 1fr) / min(13em, 45%%) minmax(0, 1fr) 3.5em;
    align-items: center; gap: 0 10px; font: 13px/18px system-ui, sans-serif;
  }
  .control-label, .control-value {
    display: block; font: 13px/18px system-ui, sans-serif;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .control-label { color: #484f58; }
  .control-value { text-align: right; font-variant-numeric: tabular-nums; font-weight: 600; }
""" % CONTROL_HEIGHT

RESULT_HEADER = (20, 16, 18, 18)
RESULT_TOP = 2
RESULT_GAP = 2
TABLE_ROW_HEIGHT = 18

COMMON_CSS = f"""<style>
  :root {{
    --track-height: {TRACK_HEIGHT}px;
    --result-top: {RESULT_TOP}px;
    --result-gap: {RESULT_GAP}px;
    --table-row-height: {TABLE_ROW_HEIGHT}px;
  }}
""" + """
  :root { --ink: #1f2328; --muted: #5b636e; --line: #d6dae0; }
  html, body { margin: 0; color: var(--ink); font: 13px system-ui, sans-serif; }
  * { box-sizing: border-box; }
  input[type=range] {
    width: 100%; height: var(--track-height); margin: 0; appearance: none; background: transparent; cursor: pointer;
  }
  input[type=range]::-webkit-slider-runnable-track {
    height: 4px; border-radius: 999px;
    background: linear-gradient(to right, var(--accent) var(--progress, 0%), #e2e5eb var(--progress, 0%));
  }
  input[type=range]::-webkit-slider-thumb {
    appearance: none; margin-top: -5px; width: 14px; height: 14px; border: 0; border-radius: 50%;
    background: var(--accent);
  }
  input[type=range]::-moz-range-track {
    height: 4px; border-radius: 999px; background: #e2e5eb;
  }
  input[type=range]::-moz-range-progress {
    height: 4px; border-radius: 999px; background: var(--accent);
  }
  input[type=range]::-moz-range-thumb {
    width: 14px; height: 14px; border: 0; border-radius: 50%; background: var(--accent);
  }
  .result { display: grid; grid-template-columns: minmax(0, 1fr); padding-top: var(--result-top); row-gap: var(--result-gap); }
  .result > * { min-width: 0; min-height: 0; }
  #summary, #detail, #status, #check, th, td { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  #sizes { overflow: hidden; }
  .big { margin: 0; font-size: 15px; font-weight: 700; line-height: 20px; font-variant-numeric: tabular-nums; }
  .sub { color: var(--muted); font-size: 12px; line-height: 16px; }
  .status, .check {
    font-size: 12px; line-height: 18px; padding: 0 6px; border-radius: 5px; background: #f3f5f7;
    font-variant-numeric: tabular-nums;
  }
  .check[data-state=passed] { color: #14633c; font-weight: 700; background: #edf6ef; }
  .check[data-state=failed] { color: #b42318; font-weight: 700; background: #faecea; }
  .check[data-state=unchecked] { visibility: hidden; }
  canvas, table { width: 100%; height: 100%; }
  canvas { display: block; }
  table { table-layout: fixed; border-spacing: 0; font-size: 13px; font-variant-numeric: tabular-nums; }
  td, th { border-bottom: 1px solid var(--line); padding: 0 6px; line-height: calc(var(--table-row-height) - 1px); text-align: left; }
  .n { text-align: right; }
""" + CONTROL_CSS + "</style>"
# Shared JavaScript: load the shim and a kernel, decode the base64 columns, and draw simple charts.
COMMON_JS = r"""
const P = __PAYLOAD__;
const $ = (id) => document.getElementById(id);
function bytes(b64) { const s = atob(b64); const u = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i); return u; }
const f64 = (b64) => new Float64Array(bytes(b64).buffer);
const fmt = (v, d = 0) => v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
async function loadKernel() {
  const ffi = await import(URL.createObjectURL(new Blob([P.shim], { type: "text/javascript" })));
  const kernel = await ffi.instantiate(bytes(P.wasm).buffer);
  return { ffi, kernel };
}
let NET0 = 0;
// The last drawing, redrawn whenever the page is resized (a canvas drawn while its Streamlit tab is hidden has no width)
let DRAW = null;
function redraw(fn) { DRAW = fn; fn(); }
new ResizeObserver(() => { if (DRAW) DRAW(); }).observe(document.body);
const netSinceLoad = () => performance.getEntriesByType("resource").length - NET0;

function canvas(cv) {
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
  cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
  const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
  g.font = "12px system-ui, sans-serif"; return [g, w, h];
}
function ticks(lo, hi, n = 5) {
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw)), e = raw / mag;
  const step = (e >= 7.5 ? 10 : e >= 3.5 ? 5 : e >= 1.5 ? 2 : 1) * mag, out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(+v.toPrecision(12));
  return out;
}
// A frame with axes. xs/ys: {lo, hi, log, ticks, fmt, label}. Returns data -> pixel maps.
function frame(g, w, h, xs, ys, title) {
  const m = { l: 62, r: 12, t: title ? 24 : 10, b: 40 };
  const tx = (v) => (xs.log ? Math.log(v) : v), ty = (v) => (ys.log ? Math.log(v) : v);
  const X = (v) => m.l + (tx(v) - tx(xs.lo)) / (tx(xs.hi) - tx(xs.lo)) * (w - m.l - m.r);
  const Y = (v) => h - m.b - (ty(v) - ty(ys.lo)) / (ty(ys.hi) - ty(ys.lo)) * (h - m.t - m.b);
  g.strokeStyle = "#d6dae0"; g.fillStyle = "#5b636e"; g.lineWidth = 1;
  g.textAlign = "right"; g.textBaseline = "middle";
  for (const v of ys.ticks || ticks(ys.lo, ys.hi)) {
    const y = Y(v); g.beginPath(); g.moveTo(m.l, y); g.lineTo(w - m.r, y); g.stroke();
    g.fillText((ys.fmt || String)(v), m.l - 6, y);
  }
  g.textAlign = "center"; g.textBaseline = "top";
  for (const v of xs.ticks || ticks(xs.lo, xs.hi)) g.fillText((xs.fmt || String)(v), X(v), h - m.b + 5);
  g.fillStyle = "#1f2328"; g.font = "12.5px system-ui, sans-serif";
  if (xs.label) g.fillText(xs.label, (m.l + w - m.r) / 2, h - 16);
  if (title) { g.textAlign = "left"; g.font = "600 13.5px system-ui, sans-serif"; g.fillText(title, m.l, 4); }
  if (ys.label) { g.save(); g.translate(12, (m.t + h - m.b) / 2); g.rotate(-Math.PI / 2); g.textAlign = "center"; g.font = "12.5px system-ui, sans-serif"; g.fillText(ys.label, 0, 0); g.restore(); }
  g.font = "12px system-ui, sans-serif";
  return { X, Y, m };
}
function bars(cv, values, opts) {
  const [g, w, h] = canvas(cv);
  const hi = Math.max(...values, 1e-9) * 1.08;
  const n = values.length;
  const f = frame(g, w, h, { lo: -0.5, hi: n - 0.5, ticks: opts.xticks, fmt: opts.xfmt, label: opts.xlabel },
                  { lo: 0, hi, fmt: opts.yfmt, label: opts.ylabel }, opts.title);
  g.fillStyle = opts.color;
  const bw = (f.X(1) - f.X(0)) * 0.8;
  values.forEach((v, i) => { const x = f.X(i) - bw / 2, y = f.Y(v); g.fillRect(x, y, bw, f.Y(0) - y); });
}
// Overlaid histograms: series = [{counts, color, label}], with outliers counted in the edge bins.
function hist(cv, series, lo, hi, nb, opts) {
  const [g, w, h] = canvas(cv);
  const width = (hi - lo) / nb;
  let top = 1; for (const s of series) for (const v of s.counts) top = Math.max(top, v);
  const f = frame(g, w, h, { lo, hi, fmt: opts.xfmt, label: opts.xlabel }, { lo: 0, hi: top * 1.08, fmt: opts.yfmt, label: opts.ylabel }, opts.title);
  series.forEach((s) => {
    g.fillStyle = s.color; g.globalAlpha = 0.55;
    for (let k = 0; k < nb; k++) { const x0 = f.X(lo + k * width), x1 = f.X(lo + (k + 1) * width), y = f.Y(s.counts[k]); g.fillRect(x0 + 0.5, y, x1 - x0 - 1, f.Y(0) - y); }
    g.globalAlpha = 1;
  });
  legend(g, w, f.m, series);
}
function legend(g, w, m, items) {
  let x = w - m.r - 8; g.textAlign = "right"; g.textBaseline = "middle"; g.font = "12.5px system-ui, sans-serif";
  for (let j = items.length - 1; j >= 0; j--) {
    const it = items[j]; g.fillStyle = "#1f2328"; g.fillText(it.label, x, m.t + 8);
    x -= g.measureText(it.label).width + 6; g.fillStyle = it.color; g.fillRect(x - 12, m.t + 3, 12, 10); x -= 26;
  }
}
function scatter(cv, xs, ys, colors, opts) {
  const [g, w, h] = canvas(cv);
  const visible = Array.from(opts.order || xs.keys()).filter((i) =>
    xs[i] >= opts.x.lo && xs[i] <= opts.x.hi && ys[i] >= opts.y.lo && ys[i] <= opts.y.hi);
  const title = `${opts.title} · ${fmt(xs.length - visible.length)} outside axes`;
  cv.setAttribute("aria-label", title);
  const f = frame(g, w, h, opts.x, opts.y, title);
  if (opts.diag) { g.strokeStyle = "#8b949e"; g.setLineDash([5, 4]); g.beginPath(); g.moveTo(f.X(opts.x.lo), f.Y(opts.x.lo)); g.lineTo(f.X(opts.x.hi), f.Y(opts.x.hi)); g.stroke(); g.setLineDash([]); }
  const r = opts.r || 2.2;
  for (const i of visible) {
    g.fillStyle = colors[i]; g.globalAlpha = opts.alpha || 0.7;
    g.beginPath(); g.arc(f.X(xs[i]), f.Y(ys[i]), r, 0, 2 * Math.PI); g.fill();
  }
  g.globalAlpha = 1;
  if (opts.legend) legend(g, w, f.m, opts.legend);
}
"""


def b64(a: np.ndarray, dtype: str) -> str:
    return base64.b64encode(np.ascontiguousarray(a, dtype=np.dtype(dtype)).tobytes()).decode("ascii")


# The native server controls use the same labels, bounds, steps and number formats.
PUBLISHED = {"per_mile": 3.5, "per_minute": 0.7, "overnight": 1.0, "rush": 2.5, "airport": 1.75}
LRS = [0.0001, 0.0003, 0.001, 0.003, 0.01, 0.03]
LR_DEFAULT, EPOCHS_DEFAULT = LRS[0], 2
EPS_DEFAULT, MIN_DEFAULT = 0.10, 10
FARE_BIN_WIDTH, FARE_OVERFLOW = 2, 98

CONTROLS = {
    "whatif": [
        ("per_mile", "Per-mile rate ($)", 1.0, 6.0, 0.05, PUBLISHED["per_mile"], 2),
        ("per_minute", "Per-minute rate ($)", 0.2, 1.5, 0.05, PUBLISHED["per_minute"], 2),
        ("overnight", "Overnight surcharge ($)", 0.0, 5.0, 0.25, PUBLISHED["overnight"], 2),
        ("rush", "Rush-hour surcharge ($)", 0.0, 6.0, 0.25, PUBLISHED["rush"], 2),
        ("airport", "Airport fee ($)", 0.0, 6.0, 0.25, PUBLISHED["airport"], 2),
    ],
    "train": [
        ("lr", "Learning rate", 0, len(LRS) - 1, 1, LRS.index(LR_DEFAULT), 4),
        ("epochs", "Epochs", 1, 10, 1, EPOCHS_DEFAULT, 0),
    ],
    "cluster": [
        ("eps", "Radius (eps)", 0.02, 0.40, 0.01, EPS_DEFAULT, 2),
        ("min_samples", "Min samples", 2, 40, 1, MIN_DEFAULT, 0),
    ],
}
PALETTE = ["#1f77b4", "#e8590c", "#2b8a3e", "#c2255c", "#7048e8", "#a0522d", "#d6336c", "#0c8599",
           "#b27600", "#5c940d"]
GREEN, RED = "#22744a", "#b42318"

RESULTS = {
    "whatif": ((140, '<canvas id="byhour"></canvas>'), (150, '<canvas id="hist"></canvas>')),
    "train": ((190, '<canvas id="scatter"></canvas>'),),
    "cluster": ((300, '<canvas id="scatter"></canvas>'), (36, '<div class="sub" id="sizes"></div>')),
}


def _result_rows(kind: str, data: dict) -> tuple:
    rows = RESULTS[kind]
    if kind == "train":
        table_height = TABLE_ROW_HEIGHT * (len(data["features"]) + 2)  # Column headings and intercept.
        return ((table_height, '<table id="weights"></table>'), *rows)
    return rows


def _result_tracks(rows: tuple) -> tuple:
    return (*RESULT_HEADER, *(height for height, _ in rows))


def result_height(kind: str, data: dict) -> int:
    """Size both iframes from the same tracks used by the result grid."""
    tracks = _result_tracks(_result_rows(kind, data))
    return RESULT_TOP + sum(tracks) + RESULT_GAP * (len(tracks) - 1)


def _result_view(kind: str, data: dict) -> str:
    rows = _result_rows(kind, data)
    tracks = " ".join(f"{height}px" for height in _result_tracks(rows))
    return (f'<div class="result" data-kind="{kind}" style="grid-template-rows:{tracks}">'
            '<h3 class="big" id="summary"></h3><div class="sub" id="detail"></div>'
            '<div class="status" id="status" data-ready="0" role="status">Loading…</div>'
            '<div class="check" id="check" role="status"></div>' + "".join(html for _, html in rows) + '</div>')


def _page(body: str, script: str, payload: dict, accent: str) -> str:
    if payload["kind"] == "whatif":
        payload = {**payload, "fareBinWidth": FARE_BIN_WIDTH, "fareOverflow": FARE_OVERFLOW}
    data = json.dumps(payload, separators=(",", ":")).replace("</", r"<\/")
    js = (COMMON_JS + RENDER_JS + script).replace("__PAYLOAD__", data)
    return f'<!doctype html>{COMMON_CSS}<style>:root{{--accent:{accent}}}</style>{body}<script type="module">\n{js}\n</script>'


def browser_page(kind: str, kernel: dict, inputs: dict, ref: dict, *, corrupt: bool = False) -> str:
    controls = "".join(
        f'<div class="control"><label class="control-label" for="{key}">{label}</label>'
        f'<input id="{key}" type="range" min="{lo}" max="{hi}" step="{step}" value="{value}">'
        f'<output class="control-value" id="{key}_v" for="{key}"></output></div>'
        for key, label, lo, hi, step, value, _digits in CONTROLS[kind]
    )
    body = controls + _result_view(kind, inputs)
    trip_js = TRIP_JS if kind in ("whatif", "train") else ""
    return _page(body, trip_js + BROWSER_JS, {
        **inputs, **kernel, "kind": kind, "ref": ref, "accent": GREEN, "corrupt": corrupt,
        "controls": CONTROLS[kind], "lrs": LRS,
    }, GREEN)


def server_result(kind: str, data: dict) -> str:
    result = _result_view(kind, data).replace('id="status"', 'id="status" data-testid="server-compute"')
    return _page(result, SERVER_JS, {**data, "kind": kind, "accent": RED}, RED)


RENDER_JS = r"""
const dollars = (v) => "$" + fmt(v);
const moneyAxis = (v) => "$" + (v >= 1000 ? fmt(v / 1000) + "k" : fmt(v));

function renderFare(r) {
  $("summary").textContent = dollars(r.total) + " estimated fare revenue";
  $("detail").textContent = `${fmt(P.n)} trips · ${dollars(P.recordedTotal)} recorded fare amount`;
  redraw(() => {
    const width = P.fareBinWidth, overflow = P.fareOverflow, upper = overflow + width;
    bars($("byhour"), r.byHour, { title: "Estimated revenue by pickup hour", color: P.accent,
      xticks: [0, 3, 6, 9, 12, 15, 18, 21], xfmt: (v) => v + "h", yfmt: moneyAxis, xlabel: "Pickup hour" });
    hist($("hist"), [{counts: r.fareCounts, color: P.accent, label: "Estimate"},
      {counts: P.recordedCounts, color: "#7450b7", label: "Recorded fare amount"}], 0, upper, upper / width, {
      title: "Fare distribution · trip counts", xfmt: dollars, yfmt: fmt,
      xlabel: `Fare · ${dollars(width)} bins · ${dollars(overflow)} and above in the last bin` });
  });
  return { total: String(r.total) };
}

function renderTrain(r) {
  $("summary").textContent = `Held-out R² ${r.r2.toFixed(4)}`;
  $("detail").textContent = `${fmt(P.n_train)} training trips × ${r.epochs} epochs · Last-epoch MSE ${r.loss.toFixed(3)}`;
  $("weights").innerHTML = '<tr><th scope="col">Feature</th><th scope="col" class="n">SGD weight (original units)</th></tr>'
    + ["Intercept ($)", ...P.features].map((f, j) =>
      `<tr><td>${f}</td><td class="n">${r.original[j].toFixed(4)}</td></tr>`).join("");
  redraw(() => scatter($("scatter"), r.recorded, r.pred, r.pred.map(() => P.accent), {
    title: `Predicted vs recorded fare · ${fmt(r.pred.length)} held-out trips`, diag: true, r: 2, alpha: 0.45,
    x: { lo: 0, hi: 100, fmt: dollars, label: "Recorded fare amount ($)" },
    y: { lo: 0, hi: 100, fmt: dollars, label: "Predicted fare ($)" } }));
  return { w: JSON.stringify(Array.from(r.weights)) };
}

function renderCluster(r) {
  const sizes = new Array(r.k).fill(0);
  let noise = 0;
  for (const label of r.labels) {
    if (label < 0) noise++;
    else sizes[label]++;
  }
  const names = r.names || r.labels.map((label) => label < 0 ? "noise" : "#" + label);
  const colors = names.map((name) => name === "noise" ? "#a9b0ba" : P.palette[Number(name.slice(1)) % P.palette.length]);
  const order = Array.from(r.labels.keys()).sort((a, b) => (r.labels[a] < 0 ? 0 : 1) - (r.labels[b] < 0 ? 0 : 1));
  $("summary").textContent = `${r.k} clusters · ${fmt(noise)} noise points`;
  $("detail").textContent = `${fmt(r.labels.length)} trips · Standardized log distance and log fare`;
  redraw(() => scatter($("scatter"), r.miles, r.fare, colors, { title: "Clusters by distance and fare · noise in grey",
    r: 2.5, alpha: 0.75, order,
    x: { lo: 0.1, hi: 60, log: true, ticks: [0.1, 0.3, 1, 3, 10, 30], fmt: (v) => v + " mi", label: "Trip distance (miles, log scale)" },
    y: { lo: 2, hi: 250, log: true, ticks: [3, 10, 30, 70, 200], fmt: dollars, label: "Recorded fare amount ($, log scale)" } }));
  const top = sizes.map((s, i) => [s, i]).sort((a, b) => b[0] - a[0]).slice(0, 8);
  $("sizes").innerHTML = "Largest clusters · " + (top.length ? top.map(([s, i]) =>
    `<span style="color:${P.palette[i % P.palette.length]};font-weight:600">#${i}</span> ${fmt(s)}`).join(" · ") : "None")
    + (r.k > top.length ? ` · ${r.k - top.length} more` : "");
  return { clusters: r.k, noise };
}

const render = {whatif: renderFare, train: renderTrain, cluster: renderCluster}[P.kind];

function checkResult(atReference, checks) {
  const c = $("check");
  const failed = Object.keys(checks).filter((name) => !checks[name]);
  if (!atReference) {
    c.dataset.state = "unchecked";
    c.textContent = "";
  } else if (failed.length) {
    c.dataset.state = "failed";
    c.textContent = "Differs from plain Python · " + failed.join(", ");
  } else {
    c.dataset.state = "passed";
    c.textContent = "Matches plain Python · " + Object.keys(checks).join(", ");
  }
  c.title = c.textContent;
  if (atReference) c.dataset.same = String(!failed.length);
  else delete c.dataset.same;
}
"""

TRIP_JS = Path(__file__).with_name("trip_data.mjs").read_text(encoding="utf-8")

BROWSER_JS = r"""
const sameArray = (a, b) => a.length === b.length && a.every((v, i) => Object.is(v, b[i]));
// NumPy's reductions and dot product can round in a different order from the browser's loops.
const close = (value, ref) => Number.isFinite(value) && Number.isFinite(ref)
  && Math.abs(value - ref) <= 1e-10 + 1e-12 * Math.abs(ref);
const closeArray = (a, b) => a.length === b.length && a.every((v, i) => close(v, b[i]));
const atReference = (settings) => sameArray(settings, P.ref.settings);
const controls = P.controls.map(([key, , lo, hi, , , digits]) => ({key, lo, hi, digits}));

function compressedBytes(url) {
  // Inline Streamlit frames share the parent's origin and can reuse the same download.
  const downloads = window.parent.stnycDownloads ??= new Map();
  if (!downloads.has(url)) {
    downloads.set(url, (async () => {
      const response = await fetch(url);
      if (!response.ok || !response.body) throw new Error(`Trip data request failed (${response.status})`);
      return new Response(response.body.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer();
    })().catch(error => { downloads.delete(url); throw error; }));
  }
  return downloads.get(url);
}

async function setupFare(call) {
  const [tripBytes, refBytes] = await Promise.all([compressedBytes(P.tripsUrl), compressedBytes(P.ref.faresUrl)]);
  const args = fareArrays(decodeTrips(tripBytes, P.n));
  const out = new Float64Array(P.n), hours = new Float64Array(24);
  const referenceFares = new Float64Array(refBytes);
  const binWidth = P.fareBinWidth, binCount = P.recordedCounts.length;
  return (settings) => {
    const [res, ms] = call([...args, ...settings, out, hours]);
    const fares = res.outs[11], byHour = res.outs[12];
    if (P.corrupt) byHour[0] += 100000;  // Test only. The chart and the check both consume this array.
    if (atReference(settings)) checkResult(true, {
      "fares": sameArray(fares, referenceFares), "hourly sums": sameArray(byHour, P.ref.byHour),
      "total": Object.is(res.value, P.ref.total),
    });
    const fareCounts = new Uint32Array(binCount);
    for (const fare of fares) fareCounts[Math.min(binCount - 1, Math.max(0, Math.floor(fare / binWidth)))]++;
    return {result: {total: res.value, fareCounts, byHour}, ms};
  };
}

async function setupTrain(call) {
  const n = P.n, d = P.features.length, nTrain = P.n_train, nTest = n - nTrain;
  const {x, y} = trainingArrays(decodeTrips(await compressedBytes(P.tripsUrl), n), P.mu, P.sd);
  const xTrain = x.subarray(0, nTrain * d), yTrain = y.subarray(0, nTrain);
  const w = new Float64Array(d + 1), show = Math.min(2000, nTest);
  const yTest = y.subarray(nTrain), yMean = yTest.reduce((a, b) => a + b, 0) / nTest;
  const sst = yTest.reduce((s, v) => s + (v - yMean) ** 2, 0);
  return (settings) => {
    const [lr, epochs] = settings;
    const [res, ms] = call([xTrain, yTrain, nTrain, d, lr, epochs, w]);
    const weights = res.outs[6], loss = res.value;
    const pred = new Array(show);
    let ssr = 0;
    for (let i = nTrain; i < n; i++) {
      let p = weights[0];
      for (let j = 0; j < d; j++) p += weights[j + 1] * x[i * d + j];
      if (i - nTrain < show) pred[i - nTrain] = p;
      ssr += (y[i] - p) ** 2;
    }
    const coef = P.features.map((_, j) => weights[j + 1] / P.sd[j]);
    const intercept = weights[0] - coef.reduce((s, c, j) => s + c * P.mu[j], 0);
    const result = {r2: 1 - ssr / sst, epochs, loss, weights, original: [intercept, ...coef],
                    pred, recorded: yTest.subarray(0, show)};
    if (P.corrupt) result.r2 += 1;  // Test only. The heading and the check both consume this number.
    if (atReference(settings)) checkResult(true, {
      "SGD weights": sameArray(result.weights, P.ref.weights),
      "loss": Object.is(result.loss, P.ref.loss),
      "held-out R²": close(result.r2, P.ref.r2),
      "original weights": closeArray(result.original, P.ref.original),
      "scatter points": closeArray(result.pred, P.ref.pred) && sameArray(result.recorded, P.ref.recorded),
    });
    return {result, ms};
  };
}

function setupCluster(call) {
  const px = f64(P.px), py = f64(P.py), miles = f64(P.miles), fare = f64(P.fare), n = px.length;
  const scratch = Array.from({length: 3}, () => new BigInt64Array(n));
  return (settings) => {
    const [res, ms] = call([px, py, ...settings, ...scratch]);
    const labels = Array.from(res.outs[4], Number), k = Number(res.value);
    if (atReference(settings)) checkResult(true, {"DBSCAN labels": sameArray(labels, P.ref.labels),
                                                  "cluster count": k === P.ref.k});
    return {result: {k, labels, miles, fare}, ms};
  };
}

try {
  const {ffi, kernel} = await loadKernel();
  const call = (args) => {
    const start = performance.now();
    const res = ffi.call(kernel, P.fn, P.types, args, {returnType: P.returnType, readBack: P.readBack});
    return [res, performance.now() - start];
  };
  const compute = await {whatif: setupFare, train: setupTrain, cluster: setupCluster}[P.kind](call);
  NET0 = performance.getEntriesByType("resource").length;
  let runs = 0;
  function run() {
    const settings = controls.map(({key, lo, hi, digits}) => {
      const input = $(key), pos = Number(input.value);
      const value = key === "lr" ? P.lrs[pos] : pos;
      input.style.setProperty("--progress", (100 * (pos - lo) / (hi - lo)) + "%");
      input.setAttribute("aria-valuetext", value.toFixed(digits));
      $(key + "_v").textContent = value.toFixed(digits);
      return value;
    });
    if (!atReference(settings)) checkResult(false, {});
    const {result, ms} = compute(settings);
    const observed = render(result);
    $("status").innerHTML = `Kernel call + FFI copies <b>${ms.toFixed(2)} ms</b> · Sliders run locally`;
    Object.assign($("status").dataset, observed, {ready: "1", runs: ++runs, ms: String(ms), net: netSinceLoad()});
  }
  for (const {key} of controls) $(key).addEventListener("input", run);
  run();
} catch (e) {
  $("status").textContent = "Kernel failed to run · " + String(e.message || e);
  $("status").dataset.error = String(e.message || e);
}
"""

SERVER_JS = r"""
const result = P.result;
const observed = render(result);
$("status").innerHTML = `Kernel call <b>${P.ms.toFixed(2)} ms</b> · Streamlit run ${P.run}`;
Object.assign($("status").dataset, observed, {ready: "1", run: P.run, ms: String(P.ms), invocation: P.invocation});
if (P.atReference) {
  $("check").textContent = "Plain-Python answer at the reference settings";
} else {
  checkResult(false, {});
}
"""
