#!/usr/bin/env python3
"""run_engine_direct — the DIRECT lane of an ENGINE module (spine M3) for the prod_exec reach run.

The scalar direct lane (`run_wasm_direct.mjs`) calls scalar exports; an engine module's batch entry
`__pyths_batch_<fn>(in_ptr, out_ptr) -> i32` reads a whole `pyths-0.2.10-arrow-batch-v1` InBatch from linear
memory, so it needs the M2 writer. This runner instantiates the module under raw wasmtime (no imports: an
engine module has none), and for every call writes the InBatch with the SHIPPED writer
(`pythscribe.data.layout.write_batch`), zeroes the `__pe<N>` probe globals, invokes the batch entry ONCE,
reads the probes back, decodes the OutRecord status, and restores the heap pointer.

  python run_engine_direct.py <module.wasm> <calls.json>   ->   stdout: {"<fn>": [outcome, ...]}

calls.json: {"fn": "<target>", "calls": [{"tag": "INT64", "missing_kind": 0, "values": [...],
             "valid": [...] | null, "consts": [["INT64", 3], ...], "expect": "ok|raised|refused-output|..."}]}
             spine M4 (a K2 row kernel): a call may instead carry "columns": [{"tag", "values", "valid",
             "missing_kind", "dict": {"tag", "values", "valid"} | null}, ...] (one per projected field, a DICT
             column's values are its i32 codes) and "n_rows" (a kernel reading no field has no column)
outcome: {"kind": "ok" | "err" | "trap", "status": <OutRecord status or null>, "row": <row>,
          "expect_ok": bool, "probes": {"N": count}}
"""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import wasmtime as wt  # noqa: E402

from pythscribe.data import layout as L  # noqa: E402

STATUS = {L.ST_OK: "ok", L.ST_RAISED: "raised", L.ST_REFUSED_OUTPUT: "refused-output",
          L.ST_INTERNAL: "internal", L.ST_REFUSED_OP: "refused-op"}


def _decode(v):
    """JSON cannot carry nan / inf / big ints losslessly: strings `nan`, `inf`, `-inf`, `int:<digits>`."""
    if isinstance(v, str):
        if v.startswith("int:"):
            return int(v[4:])
        return float(v)
    return v


def _column(d: dict):
    """One wire column of a call: fixed-width / BOOL through the shipped `from_pylist`, or (spine M4) a DICT
    column -- its values the i32 codes, its dictionary a fixed-width column (a 0 `valid` flag in the dictionary is a
    NULL dictionary value, TO-SF4; its data slot keeps the value given, so a reader that ignores the bit is visible)."""
    import struct

    from pythscribe.data._normalize import NormalizedColumn, pack_bits

    values = [_decode(v) for v in d["values"]]
    if d.get("dict") is None:
        return L.from_pylist("x", L.TYPE_TAGS[d["tag"]], values, d.get("valid"), missing_kind=d.get("missing_kind", 0))
    dd = d["dict"]
    dtag = L.TYPE_TAGS[dd["tag"]]
    dvals = [_decode(v) for v in dd["values"]]
    dvalid = dd.get("valid") or [True] * len(dvals)
    if dtag == L.BOOL:
        ddata = pack_bits([bool(v) for v in dvals])
    else:
        ddata = struct.pack("<" + L.FIXED_FMT[dtag] * len(dvals), *dvals)
    dnull = dvalid.count(False)
    dcol = NormalizedColumn("d", dtag, L.NONE_POSSIBLE, len(dvals), dnull, ddata, pack_bits(dvalid) if dnull else None)
    valid = d.get("valid") or [True] * len(values)
    nnull = valid.count(False)
    codes = struct.pack("<" + "i" * len(values), *[int(v) for v in values])
    return NormalizedColumn("x", L.DICT, d.get("missing_kind", 0), len(values), nnull, codes,
                            pack_bits(valid) if nnull else None, None, dcol)


def main() -> int:
    wasm_path, calls_path = sys.argv[1], sys.argv[2]
    spec = json.loads(Path(calls_path).read_text(encoding="utf-8"))
    engine = wt.Engine()
    module = wt.Module(engine, Path(wasm_path).read_bytes())
    if list(module.imports):
        print(json.dumps({"error": "an engine module imports nothing; this one does"}))
        return 2
    store = wt.Store(engine)
    inst = wt.Instance(store, module, [])
    ex = inst.exports(store)
    names = [e.name for e in module.exports]
    probes = [n for n in names if n.startswith("__pe") and n[4:].isdigit()]
    fn = spec["fn"]
    batch = ex["__pyths_batch_" + fn]
    mem, alloc, heap = ex["memory"], ex["__alloc"], ex["__heap_ptr"]
    status_globals = [ex[n] for n in ("__ovf", "__err_code", "__err_msg", "__refuse") if n in names]
    out = []
    for c in spec["calls"]:
        cols = [_column(d) for d in c["columns"]] if "columns" in c else [_column(c)]
        n_rows = c.get("n_rows")
        args = [L.ArgSlot(L.TYPE_TAGS[t], _decode(v)) for t, v in c.get("consts", [])]
        sp = heap.value(store)
        heap.set_value(store, (sp + 7) & ~7)
        size = L.batch_size(cols, args)
        base = alloc(store, (size + 7) & ~7)
        rec = alloc(store, L.OUT_RECORD_SIZE)
        mem.write(store, L.write_batch(cols, args, base=base, n_rows=n_rows), base)
        mem.write(store, bytes(L.OUT_RECORD_SIZE), rec)
        for g in status_globals:
            g.set_value(store, 0)
        for p in probes:
            ex[p].set_value(store, 0)
        r = {"kind": "ok", "status": None, "row": None}
        try:
            batch(store, base, rec)
            st, row = struct.unpack("<II", bytes(mem.read(store, rec, rec + 8)))
            r["status"], r["row"] = STATUS.get(st, f"status-{st}"), row
            r["kind"] = "ok" if st == L.ST_OK else "err"
        except (wt.Trap, wt.WasmtimeError) as e:
            r["kind"], r["status"] = "trap", f"trap: {str(e).splitlines()[0][:120]}"
        r["probes"] = {p[4:]: ex[p].value(store) for p in probes if ex[p].value(store)}
        want = c.get("expect")
        r["expect_ok"] = want is None or r["status"] == want or (want == "trap" and r["kind"] == "trap")
        heap.set_value(store, sp)
        out.append(r)
    print(json.dumps({fn: out}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
