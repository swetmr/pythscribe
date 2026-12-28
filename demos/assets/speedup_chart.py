"""The speed-up chart of the README (`demos/assets/speedup_wasm.png`): the numbers behind it, and the code that draws it.

Run `python demos/assets/speedup_chart.py` (needs matplotlib). It writes `speedup_wasm.png` next to this file, or the
path given as its argument. All numbers live in the data blocks below. Each is plain-Python time / tool time in the
same run, and every PythScribe result returned the plain-Python answers.

One machine and one environment for every row: a Google Compute Engine c3-highmem-8 VM (8 vCPUs, Intel Xeon
Platinum 8481C, Ubuntu 24.04), Python 3.12.3, pythscribe 0.2.10 installed from PyPI, pandas 3.0.6, NumPy 2.5.5,
Numba 0.68.1, Bodo 2026.12, PySpark 4.3.0. Measured on 2026-12-28, one notebook at a time on an otherwise idle
machine. The numbers are the ones stored in the committed notebooks.

Run-to-run spread on that machine: the algorithms notebook ran eight times. In seven runs every speed-up agreed
within 3% (edit distance 14.2x to 14.6x); in one, plain Python ran slower on two kernels (edit distance 15.6x,
feature hashing 4.0x). The committed run is a middle one. A second run of the data engine notebook agreed within 2%.

Where each number comes from:
  * "Algorithms": `demos/wasm_features_demo.ipynb`, raw timings in ms (median of 100 runs).
  * "Business rules" and "Text processing": `demos/data_engine_final.ipynb`; the rows marked with a
    dagger are from `demos/nyc_taxi_final_cloud.ipynb` (1M NYC taxi trips).
  * "Inside Spark and Flink": `demos/nyc_taxi_final_cloud.ipynb`. Flink is the steady-state records
    per second of a long-running job (35,566 plain, 131,491 with the engine).
Timings depend on the machine and on the Python version (plain Python is faster on newer versions, so the
speed-ups over it are smaller there); rerun the notebooks to get yours.
"""
import math
import sys
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter

# Colors: the wasm features demo's scheme (@wasm coral, NumPy blue, Numba green), plus Bodo and native SQL.
TOOLS = {
    "engine": ("PythScribe (@wasm / engine=wasm), function unchanged", "#FF7F50"),
    "numpy": ("NumPy (rewritten)", "#0096FF"),
    "numba": ("Numba (rewritten)", "#77a866"),
    "bodo": ("Bodo", "#a17cc4"),
    "sql": ("Native SQL, no Python: the in-JVM ceiling", "#c8c8c8"),
}
TEXT, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e4e4e4"
VM = " †"   # the 1M NYC taxi trips rows
FONT = 7.6       # the smallest text anywhere in the figure
plt.rcParams["font.family"] = ["Lato", "Carlito", "Calibri", "Segoe UI", "DejaVu Sans"]   # the first one installed is used

# The algorithm kernels' raw timings (ms, median of 100 runs), from the wasm features demo; speed-ups are computed.
SEQ = " *"   # sequential: each step depends on the previous one, so it does not vectorize across steps
KERNELS = {
    "Edit distance (dynamic programming)" + SEQ: {"plain": 32.86, "engine": 2.28, "numba": 1.08},
    "Nested float loops (Mandelbrot)": {"plain": 18.75, "engine": 0.65, "numba": 0.42},
    "Checksum state machine (CRC-32)" + SEQ: {"plain": 2.69, "engine": 0.39, "numba": 3.01},
    "HMM decoding (Viterbi)" + SEQ: {"plain": 6.31, "engine": 0.90, "numpy": 1.30, "numba": 0.73},
    "Nearest-centroid assignment (k-means)": {"plain": 3.35, "engine": 0.58, "numpy": 0.49, "numba": 3.80},
    "Feature hashing of tokens": {"plain": 2.15, "engine": 0.63, "numpy": 0.38, "numba": 8.92},
}


def kernel(name):
    times = KERNELS[name]
    return name, {tool: times["plain"] / t for tool, t in times.items() if tool != "plain"}


# (panel title, [(function description, {tool: speed-up}), ...])
DATA = [
    ("Business rules: branches over several columns", [
        ("Tiered shipping price (2 columns)", {"engine": 414.27 / 3.11, "numpy": 414.27 / 1.49}),
        ("Taxi fare rules (6 columns, nested)" + VM, {"engine": 71.1, "numpy": 302.2, "numba": 945.5, "bodo": 7.4}),
        ("Loan offer (many rules per row)", {"engine": 2517.31 / 41.37}),
        ("Billing rules keyed on a text column", {"engine": 27.0}),
        ("Scoring with missing values (None/NaN)", {"engine": 13.0}),
    ]),
    ("Algorithms: loops, DP and hashing", [kernel(name) for name in KERNELS]),
    ("Text processing", [   # Numba left out here: slower than plain Python (0.3x) or it did not compile the function
        ("Per-character score" + VM, {"engine": 2.9, "numpy": 2.1, "bodo": 1.8}),
        ("Split, filter and join words" + VM, {"engine": 2.4, "numpy": 1.1}),
        ("Digit checksum in a string (Luhn)", {"engine": 3.32}),
        ("Text comparison", {"engine": 1.74}),
        ("Phone-number cleaning", {"engine": 1.90}),
    ]),
    ("Inside Spark and Flink (Python UDFs, 1M trips)" + VM, [
        ("Spark: taxi fare rules", {"engine": 6.446 / 1.639, "sql": 6.446 / 0.387}),
        ("Flink streaming: taxi fare rules", {"engine": 131491 / 35566, "sql": 12.5}),
    ]),
]
LOWER_BOUNDS = {("Flink streaming: taxi fare rules", "sql")}           # shown as "at least"
# range across runs (slowest engine run / fastest plain run, and the reverse): thin black line
INTERVALS = {("Flink streaming: taxi fare rules", "engine"): (124826 / 35617, 134669 / 35435)}
PANEL_NOTES = {
    3: "Light gray: the same rules as native SQL, no Python;\n"
       "roughly what the compiled function could approach inside the JVM.\n"
       "Flink: steady-state records per second of a long-running job\n"
       "(35,566 plain vs 131,491 PythScribe); black line: range across runs.\n"
       "Spark text UDFs about 1\u00d7; the Flink entry takes numeric columns only.",
}
BAR, GAP = 0.8, 0.9   # bar thickness and the space between function groups, in bar units
ORDER = ["engine", "numpy", "numba", "bodo", "sql"]
MIN_PANEL_HEIGHT = 9.0   # a panel with few bars keeps normal bar thickness; its spare space holds the note


def layout(rows):
    """y position of every bar, and the centre of each function group."""
    bars, centres, y = [], [], 0.0
    for name, values in rows:
        start = y
        for tool in [t for t in ORDER if t in values]:
            bars.append((y, name, tool, values[tool]))
            y += BAR
        centres.append((start + y - BAR) / 2)
        y += GAP
    return bars, centres, y - GAP


def label(value):
    """Whole numbers from 10x up, one decimal below; a slow-down is shown as "<1x", never rounded up to 1x."""
    return f"{value:.0f}\u00d7" if value >= 9.95 else f"{value:.1f}\u00d7"


fig, axes = plt.subplots(2, 2, figsize=(12.23, 5.6), dpi=150)
fig.patch.set_facecolor("white")
for index, (ax, (title, rows)) in enumerate(zip(axes.flat, DATA)):
    bars, centres, total = layout(rows)
    for y, name, tool, value in bars:
        color = TOOLS[tool][1]
        if value < 1:   # slower than plain Python: a marker on the 1x line
            ax.plot([1], [y], marker="s", markersize=3.5, color=color, zorder=3)
            ax.text(1.15, y, "<1\u00d7", va="center", ha="left", fontsize=FONT, color=TEXT, fontweight="bold")
            continue
        ax.barh(y, value - 1, left=1, height=BAR * 0.82, color=color, linewidth=0)
        if abs(math.log10(value)) < 0.06:   # about 1x: the bar has no length, so mark it
            ax.plot([value], [y], marker="s", markersize=3.5, color=color, zorder=3)
        end = value
        if (name, tool) in INTERVALS:
            low, high = INTERVALS[(name, tool)]
            ax.errorbar(value, y, xerr=[[value - low], [high - value]], fmt="none", ecolor="black",
                        elinewidth=0.8, capsize=3, capthick=0.8, zorder=3)
            end = high
        text = ("at least " if (name, tool) in LOWER_BOUNDS else "") + label(value)
        ax.text(end * 1.13, y, text, va="center", ha="left", fontsize=FONT, color=TEXT, fontweight="bold")
    ax.set_xscale("log")
    ax.set_xlim(1, 3500)
    ax.set_ylim(max(total, MIN_PANEL_HEIGHT) + 0.2, -0.6)   # each panel spreads its own bars over its height
    ax.set_yticks(centres, [name for name, _ in rows], fontsize=FONT + 1.2, color=TEXT)
    ax.axvline(1, color=TEXT, linewidth=1.6)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _p: f"{v:g}\u00d7"))
    ax.tick_params(axis="x", labelsize=FONT, colors=MUTED, length=0)
    ax.tick_params(axis="y", length=4, width=0.8, color=TEXT, pad=3)
    ax.minorticks_off()
    ax.grid(True, axis="x", which="major", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.set_title(title, loc="center", fontsize=FONT + 3, color=TEXT, fontweight="bold", pad=8)
    if index in PANEL_NOTES:
        ax.text(0.015, 0.03, PANEL_NOTES[index], transform=ax.transAxes, fontsize=FONT, color=MUTED,
                va="bottom", linespacing=1.55)

fig.legend(handles=[Patch(color=color, label=label_) for label_, color in TOOLS.values()],
           loc="upper center", ncol=5, frameon=False, fontsize=FONT + 1.5, bbox_to_anchor=(0.5, 1.0),
           handlelength=1.5, handleheight=0.9, columnspacing=1.6)
fig.tight_layout(rect=(0, 0, 1, 0.945), h_pad=3.2, w_pad=4)

# thin separators between the four panels, placed midway between their contents
fig.canvas.draw()
renderer = fig.canvas.get_renderer()
box = {k: ax.get_tightbbox(renderer).transformed(fig.transFigure.inverted()) for k, ax in
       zip(["tl", "tr", "bl", "br"], axes.flat)}
x_mid = (max(box["tl"].x1, box["bl"].x1) + min(box["tr"].x0, box["br"].x0)) / 2
y_mid = (min(box["tl"].y0, box["tr"].y0) + max(box["bl"].y1, box["br"].y1)) / 2
top, bottom = max(box["tl"].y1, box["tr"].y1), min(box["bl"].y0, box["br"].y0)
fig.add_artist(Line2D([x_mid, x_mid], [bottom, top], transform=fig.transFigure, color="#cfcfcf", linewidth=0.8))
fig.add_artist(Line2D([0.012, 0.988], [y_mid, y_mid], transform=fig.transFigure, color="#cfcfcf", linewidth=0.8))

# centre each panel title over its whole quadrant (labels included), not just over the plot area
for ax, (left, right) in zip(axes.flat, [(0.012, x_mid), (x_mid, 0.988)] * 2):
    pos = ax.get_position()
    ax.title.set_x(((left + right) / 2 - pos.x0) / pos.width)
    ax.title.set_ha("center")

out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("speedup_wasm.png")
fig.savefig(out, facecolor="white")
print(out)
