"""MEMORY of the polars entry's `String` reader: `read_polars` (the polars-native layout, or a decline to the generic
read) holds at most a constant more than `read_capsule` (the generic PyCapsule read every other producer takes) on
real workloads, whatever the column's shape AND however the read ends:
  * success: many short rows, wide rows, several chunks (short or wide), rows that widen to UCS-4 when decoded;
  * a refusal the generic read decides: an invalid row in the first chunk followed by a large tail (of wide rows, or
    of many short rows), or in the last chunk after a large prefix; a chunk over the i32 cap after a small first
    chunk and before a large tail; the column's total over the cap with every chunk under it (the cap patched in the
    measured process, so the workload stays small);
  * a decline to the generic read: one oversized row alone, among short rows, last after a slice of short rows, or in
    a middle chunk; polars raising inside the native read part way through the column.
Each workload also asserts the outcome (the column, or the refusal's reason and row) equals the generic read's, and
whether the native layout made the column, so a gate that passes because every column was declined is RED.

Each measurement runs in a fresh process: the column is built, the peak resident size is reset (`/proc/self/
clear_refs`), ONE read is made, and the rise of the peak (`VmHWM`) is the reader's.

Paired controls (each a planted mutant of `_pandas_reader`, by constant or by source substitution, in the measured
process): the column's chunks collapsed into one (read everything, then validate: the round-2 structure); the whole
column joined at once; an oversized row joined natively; polars computing on a one-row column; a one-row slice of byte
lengths. Each must exceed the bound on its workload.

Linux only (it reads `/proc/self/status`).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("polars")
if not os.path.exists("/proc/self/clear_refs"):
    pytest.skip("the peak-RSS reset needs Linux /proc", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[3]
BOUND_MIB = 64  # the native read's constant allowance over the generic read (RCA_strpol round 3, R3-5)
MIB = 1 << 20

_BAD = "bad()"  # the generator's `bad_start` column: an invalid byte in row 1 (built in the measured process)
_WIDE = "pl.Series('s', ['x' * MIB])"  # one 1 MiB row
_SHORT = "pl.int_range(0, {n}, eager=True).cast(pl.String).str.zfill(16).alias('s')"  # n rows of 16 bytes

# name -> (the column, as a Python expression over `pl`, `MIB`, `bad`; whether the native layout must make it; the
# measured process's settings: `cap` patches the i32 cap, `join_raises_at` makes polars' n-th join raise)
WORKLOADS = {
    # success
    "short_rows": ("pl.Series('s', [f'{i:016d}' for i in range(2_000_000)])", True, {}),
    "wide_rows": ("pl.Series('s', [f'{i:01000d}' for i in range(200_000)])", True, {}),
    "multi_chunk": ("pl.concat([pl.Series('s', [f'{i:016d}' for i in range(250_000)])] * 8, rechunk=False)", True, {}),
    "multi_chunk_wide": (f"pl.concat([pl.Series('s', ['y' * 4096] * 4096)] * 8, rechunk=False)", True, {}),
    "ucs4_widening": ("pl.Series('s', ['a' * 1023 + '\\U0001d538'] * 50_000)", True, {}),
    # a refusal (the generic read's), decided at the first, a middle or the last chunk
    "invalid_first_wide_tail": (f"pl.concat([{_BAD}] + [{_WIDE}] * 192, rechunk=False)", False, {}),
    "invalid_first_short_tail": (f"pl.concat([{_BAD}, {_SHORT.format(n=8_000_000)}], rechunk=False)", False, {}),
    "invalid_last_wide_prefix": (f"pl.concat([{_WIDE}] * 128 + [{_BAD}], rechunk=False)", False, {}),
    "chunk_over_cap": (f"pl.concat([pl.Series('s', ['z' * 4096] * 1024), pl.Series('s', ['x' * MIB] * 96)]"
                       f" + [{_WIDE}] * 128, rechunk=False)", False, {"cap": 64 * MIB}),
    "total_over_cap": ("pl.concat([pl.Series('s', ['x' * MIB] * 32)] * 8, rechunk=False)", False, {"cap": 100 * MIB}),
    # a decline to the generic read
    "one_big_row": ("pl.Series('s', ['x' * (256 * MIB)])", False, {}),
    "short_rows_and_big_row": ("pl.Series('s', [f'{i:08d}' for i in range(100_000)] + ['x' * (128 * MIB)])", False, {}),
    "big_row_alone_in_last_slice": ("pl.Series('s', ['ab'] * (1 << 18) + ['x' * (128 * MIB)])", False, {}),
    "big_row_in_middle_chunk": (f"pl.concat([{_WIDE}] * 64 + [pl.Series('s', ['o' * (8 * MIB), 'p'])] + [{_WIDE}] * 64,"
                                " rechunk=False)", False, {}),
    "polars_error_part_way": (f"pl.concat([{_SHORT.format(n=1_000_000)}] * 6, rechunk=False)", False,
                              {"join_raises_at": 4}),
}

_PROBE = r"""
import gc, inspect, json, sys, textwrap
sys.path.insert(0, sys.argv[1])
import polars as pl
from pythscribe.data import _pandas_reader as R
cfg = json.loads(sys.argv[2])
from pythscribe.data import _normalize as N
for k, v in cfg.get("consts", {}).items():
    setattr(R, k, v)
if cfg.get("plant"):
    fn, old, new = cfg["plant"]
    src = inspect.getsource(getattr(R, fn)).replace("\r\n", "\n")
    assert src.count(old) == 1, old
    ns = {}
    exec(compile(textwrap.dedent(src.replace(old, new)), R.__file__, "exec"), R.__dict__, ns)
    setattr(R, fn, ns[fn])
if cfg.get("cap"):
    N.I32_MAX = cfg["cap"]
MIB = 1 << 20
sys.path.insert(0, sys.argv[1] + "/tests/pythscribe/data_engine")
def bad():
    import _gen_polars_str as G
    return dict(G.invalid_utf8_columns())["invalid/bad_start"]
s = eval(cfg["column"])
if cfg.get("join_raises_at"):
    NS = type(s.str)
    real_join, joins = NS.join, [0]
    def join(ns, *a, **kw):
        joins[0] += 1
        if joins[0] == cfg["join_raises_at"]:
            raise pl.exceptions.ComputeError("planted: polars raised part way through the column")
        return real_join(ns, *a, **kw)
    NS.join = join
made, real = [], R._polars_utf8
def spy(*a, **kw):
    col = real(*a, **kw)
    made.append(col is not None)
    return col
R._polars_utf8 = spy
pl.Series("t", ["warm", "up"]).str.len_bytes().max()  # polars' thread pool, outside the measurement
gc.collect()
import ctypes
ctypes.CDLL("libc.so.6").malloc_trim(0)  # the column's construction temporaries back to the OS: not reused unseen
def stat(k):
    for line in open("/proc/self/status"):
        if line.startswith(k):
            return int(line.split()[1])
open("/proc/self/clear_refs", "w").write("5")
base = stat("VmRSS")
try:
    col = getattr(R, cfg["reader"])(s, "s")
    out = ["ok", memoryview(col.data).nbytes, bytes(col.offsets[-4:]).hex()]
except Exception as e:
    out = ["raise", type(e).__name__, getattr(e, "reason", None), getattr(e, "row", None)]
col = None
peak = stat("VmHWM")
print(json.dumps({"delta_kib": peak - base, "made": made, "outcome": out}))
"""


def _peak(column: str, reader: str, **cfg) -> dict:
    out = subprocess.run([sys.executable, "-c", _PROBE, str(ROOT), json.dumps({"column": column, "reader": reader,
                                                                                **cfg})],
                         capture_output=True, text=True, timeout=600, cwd=ROOT)
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["delta_kib"] > 0, got  # a measurement, not an empty sample
    return got


def _excess_mib(name: str, **cfg) -> tuple:
    """(native read's peak minus the generic read's, MiB, unrounded; whether the native layout made the column; the
    outcome, asserted equal on both reads)."""
    column, _, settings = WORKLOADS[name]
    g = _peak(column, "read_capsule", **settings)
    p = _peak(column, "read_polars", **settings, **cfg)
    assert g["outcome"] == p["outcome"], (g, p)
    return (p["delta_kib"] - g["delta_kib"]) / 1024, p["made"] == [True], p["outcome"]


# the outcome kinds the workloads must cover (RCA_strpol R3-3): the column made natively; the generic read's refusal
# at its first, a middle and the last chunk, and over the cap per chunk and per column; the generic read's success
# after a decline
KINDS = {"short_rows": "success", "invalid_first_wide_tail": "invalid-utf8", "invalid_first_short_tail": "invalid-utf8",
         "invalid_last_wide_prefix": "invalid-utf8",
         "chunk_over_cap": "string-data-too-large", "total_over_cap": "string-data-too-large",
         "big_row_in_middle_chunk": "ok after a decline", "polars_error_part_way": "ok after a decline"}


@pytest.mark.timeout(1200)
@pytest.mark.parametrize("name", sorted(WORKLOADS))
def test_polars_str_read_peak_within_generic_plus_constant(name):
    excess, made, outcome = _excess_mib(name)
    assert made is WORKLOADS[name][1], (name, made)  # the path the bound is claimed for actually ran
    want = KINDS.get(name)
    if want in ("invalid-utf8", "string-data-too-large"):  # the refusal the workload is built for (not a crash)
        assert outcome[0] == "raise" and outcome[2] == want, (name, outcome)
    elif want is not None:
        assert outcome[0] == "ok", (name, outcome)
    assert excess <= BOUND_MIB, (name, excess)


# control -> (the workload, the planted mutant): each must exceed the bound
_COLLAPSED = ["_polars_utf8_chunks", "sizes = s.chunk_lengths()", "sizes = [n]"]
CONTROLS = {
    # read everything, then validate (the chunks collapsed into one): on a refusal decided at the first chunk
    "read_all_then_validate_wide_tail": ("invalid_first_wide_tail", {"plant": _COLLAPSED}),
    "read_all_then_validate_short_tail": ("invalid_first_short_tail", {"plant": _COLLAPSED}),
    "whole_column_join": ("wide_rows", {"consts": {"POLARS_JOIN_BYTES": 1 << 40, "POLARS_SLICE_ROWS": 1 << 40}}),
    "oversized_row_joined": ("short_rows_and_big_row", {"plant": ["_polars_chunk_size", "if lens is None or "
                                                                 "lens.max() > POLARS_ROW_BYTES:", "if lens is None:"]}),
    "one_row_column_computed": ("one_big_row", {"plant": ["_polars_utf8", "if len(s) < 2:", "if len(s) < 0:"],
                                                "consts": {"POLARS_ROW_BYTES": 1 << 40}}),
    "one_row_slice_measured": ("big_row_alone_in_last_slice", {"plant": ["_polars_lens", "s.slice(w0, max(k, 2))",
                                                                         "s.slice(r, k)"]}),
}


@pytest.mark.timeout(1200)
@pytest.mark.parametrize("control", sorted(CONTROLS))
def test_control_polars_str_read_peak_is_red(control):
    name, cfg = CONTROLS[control]
    excess, _, _ = _excess_mib(name, **cfg)
    assert excess > BOUND_MIB, (control, excess)
