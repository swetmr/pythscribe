"""Each claimed property, recorded with its observation and a paired control that must fail.

A notebook states a property (say "the regex twin's result equals engine='python'") by recording it here:

    P = props.Recorder("data_engine.ipynb", "records/data_engine_properties.jsonl")
    P.record("twin_equals_python", "pandas", holds=..., observed={...},
             control="one result cell changed", control_holds=..., control_observed={...})

Each record is one JSON line: the property, the arm (pandas, polars, a Spark form, ...), what was observed, whether it
holds, and the control: the same check applied where the property is false by construction, which must NOT hold. A
record whose property fails, or whose control passes, raises at once, so a notebook never prints a property it did
not see. The summaries in this folder's README and run reports are generated from these files.

`fallback_warnings(call)` runs `call()` and returns its result and the `WasmEngineFallbackWarning` messages it
issued, with every warning recorded (`simplefilter("always")`: CPython's own once-per-location filter cannot hide one).

**Every entry, every property (`EntryMatrix`).** A notebook that shows an engine entry (`s.map(f, engine=wasm)`,
`ps.map_in_arrow`, `flink.udf(..., func_type="general")`, ...) states four facts about it, and each is observed on a
run of THAT entry, never of a sibling:

* `compiled_ran`: a kernel the engine compiles (`clean_phone_s`, `fare_months`, `tip_pct`), run through the entry
  with `fallback="raise"`, crossed into the compiled kernel (the engine's own counters moved) and nothing fell back;
* `fallback_ran_and_warned`: the twin the engine does not compile (`clean_phone_re`, `tip_pct_fsum`), run through the
  entry under the default fallback, ran on CPython: the fallback was counted for THIS entry's name with the expected
  reason (`fallback_report`), no compiled call was made, and each process (or worker task) that ran it issued exactly
  one `WasmEngineFallbackWarning` naming the kernel, the entry and the reason;
* `strict_refuses`: the twin through the entry with `fallback="raise"` raised `WasmEngineRefusal` naming the kernel
  and the reason;
* `equals_cpython`: both results equal the plain Python function's (the entry's own CPython twin) row by row.

`Activity` is the one observation: inside a `with Activity(names):` block it reads, for the kernels named, the engine's
own counters (every live engine UDF's batch crossings, rows and fallbacks; an entry object's own `stats`, such as a
Flink adapter's), the process's `fallback_report()` and every warning issued. In a Spark or Flink worker the same
block runs around each batch (`worker_probe`), and each batch's observation is appended to a file.

The paired control of each entry is the ENGINE BYPASS: the same four observations with the plain Python function
swapped in for the entry (what a demo that never called the engine would run). Its result still equals CPython's, but
nothing compiles, nothing falls back, no warning is issued and nothing refuses, so the entry's check must go RED; a
bypass the check cannot tell from the engine stops the notebook.
"""
from __future__ import annotations

import json
import os
import time
import uuid
import warnings
from pathlib import Path
from typing import Any, Callable

PROPERTIES = ("twin_equals_python", "one_fallback_warning", "raise_refuses", "rows_aligned")
ENTRY_PROPERTIES = ("compiled_ran", "fallback_ran_and_warned", "strict_refuses", "equals_cpython")


class PropertyFailed(AssertionError):
    pass


def fallback_warnings(call: Callable[[], Any]) -> tuple[Any, list[str]]:
    from pythscribe.decorators import WasmEngineFallbackWarning

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = call()
    return out, [str(w.message) for w in caught if issubclass(w.category, WasmEngineFallbackWarning)]


def refusal(call: Callable[[], Any]) -> tuple[str | None, str]:
    """(the exception's type name, its message) if `call()` raised, else (None, "")."""
    try:
        call()
    except Exception as e:  # noqa: BLE001 -- the record names the type and text
        return type(e).__name__, str(e)
    return None, ""


class Recorder:
    def __init__(self, notebook: str, path: str | Path, *, fresh: bool = True):
        self.notebook = notebook
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if fresh:
            self.path.write_text("", encoding="utf-8")
        self.records: list[dict] = []

    def record(self, prop: str, arm: str, *, holds: bool, observed: dict, control: str, control_holds: bool,
               control_observed: dict) -> dict:
        rec = {"notebook": self.notebook, "property": prop, "arm": arm, "holds": bool(holds), "observed": observed,
               "control": control, "control_holds": bool(control_holds), "control_observed": control_observed,
               "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        rec = _shown_all(rec)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
        self.records.append(rec)
        print(f"PROPERTY {prop} [{arm}]: holds {rec['holds']}; control ({control}): holds {rec['control_holds']}"
              f" -> {'RED as required' if not rec['control_holds'] else 'GREEN: THE CONTROL DID NOT FAIL'}")
        if not rec["holds"] or rec["control_holds"]:
            raise PropertyFailed(f"PROPERTY-FAILED {prop} [{arm}]: {json.dumps(rec, default=str)[:1500]}")
        return rec

    def summary(self) -> str:
        props = sorted({r["property"] for r in self.records}, key=lambda p: (PROPERTIES + (p,)).index(p))
        ok = [p for p in props if all(r["holds"] and not r["control_holds"] for r in self.records
                                      if r["property"] == p)]
        return (f"PROPERTIES {self.notebook}: {len(ok)}/{len(props)} recorded with a RED control "
                f"({', '.join(props)}); {len(self.records)} records in {self.path.name}")


# ================================================================================ every entry, every property
_SAMPLE = 3  # warning texts kept per task (every warning is counted)


def _engine():
    from pythscribe.data import engine as E

    return E


def _counters(names: frozenset) -> list:
    """(UDF, crossings, rows, fallbacks) of every live engine UDF of this process running a kernel in `names`: the
    engine keeps one registry of its UDFs (a weak set); the UDFs are held here until the block ends, so none is
    collected (and its id reused) between the two readings."""
    E = _engine()
    return [(u, u.batch_crossings, u.batch_rows, u.fallbacks) for u in list(E._UDF_REGISTRY) if u.name in names]


def _report() -> dict:
    from pythscribe.data import fallback_report

    return {(r["function"], r["entry"], r["reason"]): r["calls"] for r in fallback_report()}


def _stats(obj: Any) -> dict:
    s = getattr(obj, "stats", None)
    if s is None:
        return {}
    d = s.as_dict() if hasattr(s, "as_dict") else dict(vars(s))
    return {k: v for k, v in d.items() if isinstance(v, int) and not isinstance(v, bool)}


class Activity:
    """What the engine did inside the block, for the kernels named: `result` = {"crossings", "rows", "fallbacks"}
    (the engine UDFs' own counters), `"entry_stats"` (the counters of `stats_of`, an entry object with `.stats`, such
    as a Flink adapter), `"fallbacks_reported"` (the rows `fallback_report()` gained: function, entry, reason, calls)
    and `"warnings"` (every `WasmEngineFallbackWarning` issued; `simplefilter("always")`)."""

    def __init__(self, names, stats_of: Any = None):
        self.names = frozenset([names] if isinstance(names, str) else names)
        self.stats_of = stats_of
        self.result: dict = {}

    def __enter__(self) -> "Activity":
        from pythscribe.decorators import WasmEngineFallbackWarning

        self._W = WasmEngineFallbackWarning
        self._before = {id(u): (u, c, r, f) for u, c, r, f in _counters(self.names)}
        self._rep = _report()
        self._st = _stats(self.stats_of)
        self._cw = warnings.catch_warnings(record=True)
        self._caught = self._cw.__enter__()
        warnings.simplefilter("always")
        return self

    def __exit__(self, *exc) -> bool:
        self._cw.__exit__(*exc)
        cross = rows = fb = 0
        for u, c, r, f in _counters(self.names):
            b = self._before.get(id(u))
            b = (0, 0, 0) if b is None or b[0] is not u else b[1:]
            cross, rows, fb = cross + c - b[0], rows + r - b[1], fb + f - b[2]
        rep = _report()
        names = self.names
        gained = [{"function": k[0], "entry": k[1], "reason": k[2], "calls": n - self._rep.get(k, 0)}
                  for k, n in rep.items() if n > self._rep.get(k, 0) and k[0].rsplit(".", 1)[-1] in names]
        st = _stats(self.stats_of)
        self.result = {"crossings": cross, "rows": rows, "fallbacks": fb,
                       "entry_stats": {k: v - self._st.get(k, 0) for k, v in st.items()} if st else None,
                       "fallbacks_reported": gained,
                       "warnings": [str(w.message) for w in self._caught if issubclass(w.category, self._W)]}
        for w in self._caught:  # every other warning goes on to the caller unchanged
            if not issubclass(w.category, self._W):
                warnings.warn_explicit(w.message, w.category, w.filename, w.lineno)
        self._before = None
        return False


def merge(acts: list[dict]) -> dict:
    """One observation of several blocks (the batches of one worker task): counters summed, reports merged."""
    out = {"crossings": 0, "rows": 0, "fallbacks": 0, "entry_stats": None, "fallbacks_reported": {}, "warnings": 0,
           "warning_texts": [], "calls": 0}
    for a in acts:
        out["calls"] += a.get("calls", 1)
        for k in ("crossings", "rows", "fallbacks"):
            out[k] += a[k]
        if a.get("entry_stats"):
            es = out["entry_stats"] = out["entry_stats"] or {}
            for k, v in a["entry_stats"].items():
                es[k] = es.get(k, 0) + v
        for r in a["fallbacks_reported"] if isinstance(a["fallbacks_reported"], list) else \
                [{"function": f, "entry": e, "reason": r, "calls": n} for (f, e, r), n in a["fallbacks_reported"].items()]:
            key = (r["function"], r["entry"], r["reason"])
            out["fallbacks_reported"][key] = out["fallbacks_reported"].get(key, 0) + r["calls"]
        ws = a["warnings"] if isinstance(a["warnings"], list) else []
        out["warnings"] += len(ws) if isinstance(a["warnings"], list) else a["warnings"]
        out["warning_texts"] = (out["warning_texts"] + (ws or a.get("warning_texts", [])))[:_SAMPLE]
    return out


def as_json(task: dict) -> dict:
    t = dict(task)
    t["fallbacks_reported"] = [{"function": f, "entry": e, "reason": r, "calls": n}
                               for (f, e, r), n in t["fallbacks_reported"].items()]
    return t


def _signature(m: dict) -> tuple:
    # what a cell reads from a task's observation, apart from its row count
    es = m["entry_stats"] or {}
    return (m["warnings"], m["crossings"] > 0, es.get("compiled_calls", 0) > 0, m["fallbacks"] > 0,
            es.get("fallback_calls", 0) > 0, tuple(sorted(m["fallbacks_reported"])))


def worker_probe(body: Callable, directory: str | Path, tag: str, names, stats_of: Any = None,
                 rows: int | None = None) -> Callable:
    """`body` (an engine UDF's own body, or the plain body of the bypass control) observed call by call by
    `Activity`, in whatever process runs it. Each deserialised copy of the probe is one worker TASK (Spark and Flink
    unpickle a UDF per task; the engine binds one UDF per unpickled shipment), identified by a token; the task's
    merged observation is written to `<directory>/<tag>.<pid>.<token>.json` (local mode: the workers share this
    machine's file system) after every batch call, and, for a scalar body (one row per call), whenever what a cell
    reads changes, every 1000 calls, and when `rows` rows have been seen."""
    d = str(directory)
    state: dict = {}  # a new dict in every unpickled copy: one per worker task
    keep = frozenset([names] if isinstance(names, str) else names)

    def probe(*cols):
        tok = state.setdefault("token", uuid.uuid4().hex[:12])
        acc = state.setdefault("acc", {"crossings": 0, "rows": 0, "fallbacks": 0, "entry_stats": None,
                                       "fallbacks_reported": {}, "warnings": 0, "warning_texts": [], "calls": 0,
                                       "input_rows": 0})
        with Activity(keep, stats_of) as a:
            out = body(*cols)
        m = merge([acc, {**a.result, "calls": 1}])
        # a batch (a pandas Series per column: vectorised forms) counts its rows; a scalar call (one row's values) one
        batch = bool(cols) and hasattr(cols[0], "shape")
        m["input_rows"] = acc["input_rows"] + (len(cols[0]) if batch else 1)
        state["acc"] = m
        if batch or acc["calls"] == 0 or _signature(m) != _signature(acc) or m["calls"] % 1000 == 0 \
                or m["input_rows"] == rows:
            path = os.path.join(d, f"{tag}.{os.getpid()}.{tok}.json")
            with open(path + ".part", "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "task": tok, **as_json(m)}, f)
            os.replace(path + ".part", path)
        return out
    return probe


def worker_probe_iter(batches: Callable, directory: str | Path, tag: str, names, stats_of: Any = None) -> Callable:
    """`worker_probe` for an iterator body (Spark's `mapInArrow(func)`: `func(iterator of batches)` yields batches):
    each output batch is pulled inside its own `Activity` block, so the engine work done for it is observed."""
    d = str(directory)
    state: dict = {}
    keep = frozenset([names] if isinstance(names, str) else names)

    def probe(it):
        tok = state.setdefault("token", uuid.uuid4().hex[:12])
        seen = {"rows": 0}

        def counted():
            for b in it:
                seen["rows"] += b.num_rows
                yield b
        inner = batches(counted())
        while True:
            acc = state.setdefault("acc", {"crossings": 0, "rows": 0, "fallbacks": 0, "entry_stats": None,
                                           "fallbacks_reported": {}, "warnings": 0, "warning_texts": [], "calls": 0,
                                           "input_rows": 0})
            before = seen["rows"]
            with Activity(keep, stats_of) as a:
                try:
                    out = next(inner)
                except StopIteration:
                    out = None
            m = merge([acc, {**a.result, "calls": 0 if out is None else 1}])
            m["input_rows"] = acc["input_rows"] + seen["rows"] - before
            state["acc"] = m
            path = os.path.join(d, f"{tag}.{os.getpid()}.{tok}.json")
            with open(path + ".part", "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "task": tok, **as_json(m)}, f)
            os.replace(path + ".part", path)
            if out is None:
                return
            yield out
    return probe


def worker_tasks(directory: str | Path, tag: str) -> list[dict]:
    """The observations `worker_probe(..., tag)` wrote, one per worker task."""
    out = []
    for p in sorted(Path(directory).glob(f"{tag}.*.json")):
        t = json.loads(p.read_text(encoding="utf-8"))
        t["fallbacks_reported"] = {(r["function"], r["entry"], r["reason"]): r["calls"] for r in t["fallbacks_reported"]}
        out.append(t)
    return out


def local_tasks(act: Activity, input_rows: int) -> list[dict]:
    """An in-process block's observation as the one task it is."""
    t = merge([{**act.result, "calls": 1}])
    t["pid"], t["task"], t["input_rows"] = os.getpid(), "local", input_rows
    return [t]


class Outcome:
    """One run of an entry: its result (None if it raised), the observation of every process / task that ran it, and
    the exception it raised (type name, text) or None."""

    def __init__(self, result: Any, tasks: list[dict], error: tuple[str, str] | None = None):
        self.result, self.tasks, self.error = result, tasks, error


def error_of(e: BaseException | None) -> tuple[str, str] | None:
    return None if e is None else (type(e).__name__, str(e))


def _arrow(x: Any):
    import pyarrow as pa

    if isinstance(x, pa.ChunkedArray):
        return x.combine_chunks()
    if isinstance(x, pa.Array):
        return x
    return None


def _bits(v: Any) -> Any:
    import math
    import struct

    if isinstance(v, float):
        return ("float", struct.pack("<d", v)) if not math.isnan(v) else ("nan", math.copysign(1.0, v))
    return (type(v).__name__, v)


def _pylist(x: Any) -> tuple[list, str]:
    if hasattr(x, "to_pylist"):
        return x.to_pylist(), str(x.type)
    if hasattr(x, "to_list") and hasattr(x, "dtype") and not hasattr(x, "index"):  # polars
        return x.to_list(), str(x.dtype)
    if hasattr(x, "tolist") and hasattr(x, "dtype"):  # pandas / numpy
        return [v.item() if hasattr(v, "item") and not isinstance(v, (str, bytes)) else v for v in x.tolist()], \
            str(x.dtype)
    return list(x), "list"


def same_values(got: Any, ref: Any) -> tuple[bool, str]:
    """Row by row: the same type (dtype), the same missing cells (None, nan and pd.NA kept apart), every other cell
    equal, a float by its bits (so -0.0 and a NaN's sign count)."""
    import numpy as np

    g, r = _arrow(got), _arrow(ref)
    if g is not None and r is not None:
        import pyarrow as pa
        import pyarrow.compute as pc

        if len(g) != len(r) or g.type != r.type:
            return False, f"{len(g)} rows of {g.type} vs {len(r)} of {r.type}"
        gn, rn = np.asarray(g.is_null()), np.asarray(r.is_null())
        if not (gn == rn).all():
            i = int(np.flatnonzero(gn != rn)[0])
            return False, f"missing cells differ; first at row {i}: {g[i]} vs {r[i]}"
        if pa.types.is_floating(g.type):
            gv = np.asarray(g.fill_null(0.0).to_numpy(zero_copy_only=False), dtype=np.float64).view(np.int64)
            rv = np.asarray(r.fill_null(0.0).to_numpy(zero_copy_only=False), dtype=np.float64).view(np.int64)
            diff = (gv != rv) & ~gn
        else:
            diff = ~np.asarray(pc.fill_null(pc.equal(g, r), True)) & ~gn
        bad = np.flatnonzero(diff)
        return (bad.size == 0), ("" if bad.size == 0 else f"{bad.size} rows differ; first at row {int(bad[0])}: "
                                 f"{g[int(bad[0])]} vs {r[int(bad[0])]}")
    gl, gt = _pylist(got)
    rl, rt = _pylist(ref)
    if gt != rt or len(gl) != len(rl):
        return False, f"{len(gl)} rows of {gt} vs {len(rl)} of {rt}"
    for i, (a, b) in enumerate(zip(gl, rl)):
        if _bits(a) != _bits(b):
            return False, f"row {i}: {a!r} vs {b!r}"
    return True, ""


def one_changed(x: Any) -> Any:
    """`x` with its first non-missing cell changed (the equality cell's paired control)."""
    import pyarrow as pa

    a = _arrow(x)
    if a is None:
        vals, _ = _pylist(x)
        out = list(vals)
        i = next(k for k, v in enumerate(out) if v is not None and v == v)
        out[i] = "+1-000-000-0000" if isinstance(out[i], str) and out[i] != "+1-000-000-0000" else (
            "x" if isinstance(out[i], str) else out[i] + 1)
        if hasattr(x, "index") and hasattr(x, "dtype"):  # pandas: the same dtype and index
            import pandas as pd

            return pd.Series(out, index=x.index, dtype=x.dtype, name=x.name)
        if hasattr(x, "dtype") and hasattr(x, "to_list"):  # polars
            import polars as pl

            return pl.Series(x.name, out, dtype=x.dtype)
        return out
    i = next(k for k in range(len(a)) if a[k].is_valid)
    v = a[i].as_py()
    repl = ("+1-000-000-0000" if v != "+1-000-000-0000" else "x") if isinstance(v, str) else v + 1
    return pa.concat_arrays([a.slice(0, i), pa.array([repl], a.type), a.slice(i + 1)])


def _names_entry_and_reason(text: str, kernel: str, entry_key: str, reason: str) -> bool:
    return f"`{kernel}` ran on the CPython oracle" in text and f"entry `{entry_key}`" in text and \
        f"reason `{reason}`" in text


def _compiled_cell(o: Outcome) -> tuple[bool, dict]:
    t = o.tasks
    crossings = sum(x["crossings"] for x in t)  # the engine UDFs' batch crossings
    calls = sum((x["entry_stats"] or {}).get("compiled_calls", 0) for x in t)  # an entry object's compiled calls
    fell = sum(x["fallbacks"] + (x["entry_stats"] or {}).get("fallback_calls", 0) for x in t)
    rep = sum(sum(x["fallbacks_reported"].values()) for x in t)
    warned = sum(x["warnings"] for x in t)
    holds = o.error is None and bool(t) and crossings + calls > 0 and fell == 0 and rep == 0 and warned == 0
    return holds, {"tasks": len(t), "udf_batch_crossings": crossings, "entry_compiled_calls": calls,
                   "kernel_rows": sum(x["rows"] for x in t),
                   "input_rows": sum(x.get("input_rows", 0) for x in t), "fallbacks": fell, "fallbacks_reported": rep,
                   "warnings": warned, "error": None if o.error is None else o.error[0]}


def by_process(tasks: list[dict]) -> list[dict]:
    """The tasks of each worker process merged into one observation (an entry whose engine UDF lives per PROCESS, such
    as `frame.apply(f, axis=1, engine=wasm)` called inside a worker: one UDF per (function, options) per process)."""
    out: dict = {}
    for t in tasks:
        out.setdefault(t.get("pid"), []).append(t)
    merged = []
    for pid, ts in out.items():
        m = merge(ts)
        m["pid"], m["task"], m["input_rows"] = pid, f"{len(ts)} task(s)", sum(t.get("input_rows", 0) for t in ts)
        merged.append(m)
    return merged


def _fallback_cell(o: Outcome, kernel: str, entry_key: str, reason: str, per: str = "task") -> tuple[bool, dict]:
    t = by_process(o.tasks) if per == "process" else o.tasks
    per_task = [{"pid": x.get("pid"), "task": x.get("task"), "input_rows": x.get("input_rows"),
                 "compiled": x["crossings"] + (x["entry_stats"] or {}).get("compiled_calls", 0),
                 "fallbacks_reported": sorted([list(k) + [n] for k, n in x["fallbacks_reported"].items()]),
                 "warnings": x["warnings"],
                 "named": all(_names_entry_and_reason(m, kernel, entry_key, reason) for m in x["warning_texts"])}
                for x in t]
    keys_ok = all(x["fallbacks_reported"] and all(k[1] == entry_key and k[2] == reason and k[3] > 0
                                                 for k in x["fallbacks_reported"]) for x in per_task)
    holds = (o.error is None and bool(t) and keys_ok and all(x["compiled"] == 0 and x["warnings"] == 1 and x["named"]
                                                              for x in per_task))
    return holds, {"per": per, "tasks": len(t), "per_task": per_task[:8], "input_rows": sum(x.get("input_rows", 0) for x in t),
                   "warning": (t[0]["warning_texts"][:1] or [None])[0][:400] if t and t[0]["warning_texts"] else None,
                   "error": None if o.error is None else o.error[0]}


def _strict_cell(o: Outcome, kernel: str, reason: str, refusal: str = "WasmEngineRefusal") -> tuple[bool, dict]:
    text = o.error[1] if o.error else ""
    line = next((ln.strip() for ln in text.splitlines() if refusal in ln or f"{reason}]" in ln),
                text.splitlines()[0] if text else "")
    holds = o.error is not None and refusal in (o.error[0] + text) and f"`{kernel}`" in text and f"{reason}]" in text
    return holds, {"raised": None if o.error is None else o.error[0], "refusal": line[:400]}


class EntryMatrix:
    """Every claimed entry x `ENTRY_PROPERTIES`, each cell observed on a run of that entry, with the engine bypass as
    the paired control. One JSON line per cell in `path` (and one `entry_check` line per entry)."""

    def __init__(self, notebook: str, path: str | Path, *, fresh: bool = True):
        self.notebook = notebook
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if fresh:
            self.path.write_text("", encoding="utf-8")
        self.rows: list[dict] = []

    def _write(self, rec: dict) -> None:
        rec = _shown_all({"notebook": self.notebook, **rec,
                          "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
        self.rows.append(rec)

    def observe(self, run: Callable, plain: Callable, compiled: Callable, twin: Callable, entry_key: str,
                reason: str, equal: Callable, per: str = "task", strict: tuple | None = None) -> dict:
        tw = run(twin, None)  # first: the twin's first engine call in each process / task (one warning each)
        co = run(compiled, "raise")
        st = run(twin, "raise")
        ref_c, ref_t = plain(compiled), plain(twin)
        cells = {"compiled_ran": _compiled_cell(co),
                 "fallback_ran_and_warned": _fallback_cell(tw, twin.__name__, entry_key, reason, per),
                 "strict_refuses": _strict_cell(st, twin.__name__, *(strict or (reason,)))}
        eq_c = equal(co.result, ref_c) if co.error is None else (False, f"raised {co.error[0]}")
        eq_t = equal(tw.result, ref_t) if tw.error is None else (False, f"raised {tw.error[0]}")
        cells["equals_cpython"] = (eq_c[0] and eq_t[0], {"compiled": eq_c[0], "twin": eq_t[0],
                                                         "detail": (eq_c[1] or eq_t[1])[:300]})
        return {"cells": cells, "twin_result": tw.result if tw.error is None else None, "ref_t": ref_t,
                "compiled_result": co.result if co.error is None else None}

    def entry(self, entry: str, *, run: Callable, bypass: Callable, plain: Callable, compiled: Callable,
              twin: Callable, entry_key: str, reason: str, equal: Callable = same_values,
              changed: Callable = one_changed, per: str = "task", strict: tuple | None = None) -> dict:
        """`run(fn, fallback)` and `bypass(fn, fallback)` -> `Outcome`: the entry, and the same call with the plain
        Python function in place of the engine (observed the same way); `plain(fn)` -> CPython's result. `per` is
        the unit that warns once: "task" (one engine UDF per unpickled shipment) or "process". `strict` = (the
        refusal's reason key, the exception it raises) when they differ from the fallback's (`reason`,
        `WasmEngineRefusal`): a browser build refuses with the compiler's own key and `BuildError`."""
        got = self.observe(run, plain, compiled, twin, entry_key, reason, equal, per, strict)
        ctl = self.observe(bypass, plain, compiled, twin, entry_key, reason, equal, per, strict)
        self.last = got
        eq_ctl = equal(changed(got["twin_result"]), got["ref_t"])[0] if got["twin_result"] is not None else True
        failed = []
        for prop in ENTRY_PROPERTIES:
            holds, obs = got["cells"][prop]
            if prop == "equals_cpython":
                c_holds, c_obs, c_name = eq_ctl, {"changed": "the first non-missing cell of the twin's result"}, \
                    "one cell of the entry's result changed"
            else:
                c_holds, c_obs = ctl["cells"][prop]
                c_name = "engine bypass: the plain Python function in place of the entry"
            rec = {"entry": entry, "entry_key": entry_key, "property": prop, "holds": bool(holds), "observed": obs,
                   "control": c_name, "control_holds": bool(c_holds), "control_observed": c_obs,
                   "kernels": {"compiled": compiled.__name__, "twin": twin.__name__, "reason": reason}}
            self._write(rec)
            print(f"ENTRY {entry} x {prop}: holds {rec['holds']}; control ({c_name}): holds {rec['control_holds']}"
                  f" -> {'RED as required' if not rec['control_holds'] else 'GREEN: THE CONTROL DID NOT FAIL'}")
            if not rec["holds"] or rec["control_holds"]:
                failed.append(prop)
        bypass_props = {p: bool(ctl["cells"][p][0]) for p in ENTRY_PROPERTIES}
        check = {"entry": entry, "entry_key": entry_key, "property": "entry_check",
                 "holds": not failed, "observed": {p: bool(got["cells"][p][0]) for p in ENTRY_PROPERTIES},
                 "control": "engine bypass: the plain Python function in place of the entry",
                 "control_holds": all(bypass_props.values()), "control_observed": bypass_props}
        self._write(check)
        print(f"ENTRY {entry}: all {len(ENTRY_PROPERTIES)} properties hold: {check['holds']}; the bypass control's "
              f"check: {'RED as required' if not check['control_holds'] else 'GREEN: THE BYPASS WAS NOT SEEN'} "
              f"(the bypass held: {[p for p, v in bypass_props.items() if v]})")
        if failed or check["control_holds"]:
            raise PropertyFailed(f"ENTRY-FAILED {entry}: {failed or 'the bypass control did not fail'}: "
                                 f"{json.dumps(self.rows[-5:], default=str)[:2000]}")
        return check

    def summary(self) -> str:
        cells = [r for r in self.rows if r["property"] != "entry_check"]
        checks = [r for r in self.rows if r["property"] == "entry_check"]
        return (f"ENTRIES {self.notebook}: {len(checks)} entries x {len(ENTRY_PROPERTIES)} properties = {len(cells)} "
                f"cells, observed {sum(r['holds'] for r in cells)}, controls RED "
                f"{sum(not r['control_holds'] for r in cells)}/{len(cells)}; engine-bypass controls RED "
                f"{sum(not r['control_holds'] for r in checks)}/{len(checks)}; in {self.path.name}")


# ================================================================================ a kernel and its fallback twin
# A twin claimed to compute "the same value" as a kernel (`tip_pct_fsum` for `tip_pct`) is checked against THAT
# kernel, not only against its own CPython result: both are run on generated rows whose fields take every edge float
# below, and each pair of results is compared by its IEEE-754 bits (`struct`), so a zero's sign, a NaN's sign and
# payload, an infinity and a subnormal all count.
def _f(bits: int) -> float:
    import struct

    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def edge_floats() -> list[float]:
    """The edge-value catalogue, each value with both signs: zero, the smallest and largest subnormals, the smallest
    normal, tiny and huge values, the largest finite float, infinity, the quiet NaN and a NaN with a payload, plus
    ordinary values around one and the fares of the data."""
    mags = [0x0000000000000000, 0x0000000000000001, 0x0000000000000002, 0x000FFFFFFFFFFFFF, 0x0010000000000000,
            0x7FEFFFFFFFFFFFFF, 0x7FF0000000000000, 0x7FF8000000000000, 0x7FF8000000000ABC]
    out = [_f(m) for m in mags] + [1e-300, 1e-200, 1e-20, 0.01, 0.5, 1.0, 1.0 / 3.0, 2.5, 10.0, 100.0, 1e20, 1e300]
    return [v for x in out for v in (x, -x if x == x else _f(0x8000000000000000 | _bits_u64(x)))]


def _bits_u64(v: float) -> int:
    import struct

    return struct.unpack("<Q", struct.pack("<d", v))[0]


def float_bits(v: Any) -> tuple[str, str]:
    """(the type's name, the 64 bits as hex for a float): what the twin comparison compares."""
    return (type(v).__name__, f"{_bits_u64(v):016x}" if isinstance(v, float) else repr(v))


def twin_rows(fields: tuple[str, ...] = ("fare_amount", "tip_amount"), *, random_rows: int = 20000,
              seed: int = 20261129) -> list[dict]:
    """Every combination of `edge_floats()` over `fields`, then `random_rows` rows whose fields are uniformly random
    64-bit patterns (every exponent, every NaN payload) or a random edge value scaled by a random float."""
    import itertools
    import random

    edges = edge_floats()
    rows = [dict(zip(fields, combo)) for combo in itertools.product(edges, repeat=len(fields))]
    rng = random.Random(seed)
    for _ in range(random_rows):
        rows.append({f: (_f(rng.getrandbits(64)) if rng.random() < 0.5 else
                         rng.choice(edges) * _f(rng.getrandbits(64) & 0x3FFFFFFFFFFFFFFF)) for f in fields})
    return rows


def result_class(v: Any) -> str:
    import math

    if not isinstance(v, float):
        return type(v).__name__
    neg = "-" if math.copysign(1.0, v) < 0 else "+"
    if math.isnan(v):
        return neg + "nan"
    if math.isinf(v):
        return neg + "inf"
    if v == 0.0:
        return neg + "0"
    return neg + ("subnormal" if abs(v) < 2.2250738585072014e-308 else "normal")


# The result classes the generated rows must reach for a float kernel: a gate that never saw a negative zero cannot
# check the twin keeps one.
TWIN_CLASSES = ("+0", "-0", "+subnormal", "-subnormal", "+normal", "-normal", "+inf", "-inf", "+nan", "-nan")


def twin_equivalence(original: Callable, twin: Callable, rows: list[dict],
                     required: tuple[str, ...] = TWIN_CLASSES) -> dict:
    """`original(row)` and `twin(row)` on every row, compared by `float_bits`. `holds`: no row differs and the
    original's results reached every class of `required` (else the rows could not show a difference there)."""
    differing, classes = [], {}
    for row in rows:
        a, b = original(row), twin(row)
        c = result_class(a)
        classes[c] = classes.get(c, 0) + 1
        if float_bits(a) != float_bits(b):
            shown_row = {k: float_bits(v)[1] for k, v in row.items()} if isinstance(row, dict) else repr(row)
            differing.append({"row": shown_row, "original": float_bits(a),
                              "twin": float_bits(b)})
    missing = [c for c in required if c not in classes]
    return {"original": original.__name__, "twin": twin.__name__, "rows": len(rows), "bit_differing": len(differing),
            "first_differing": differing[:5], "result_classes": dict(sorted(classes.items())),
            "classes_missing": missing, "holds": not differing and not missing}


def column_bits(values: Any) -> list[tuple[str, str]]:
    """A result column (pandas / polars Series, list) as `float_bits` per cell (numpy floats as Python floats)."""
    vals, _ = _pylist(values)
    return [float_bits(v) for v in vals]


def twin_equivalence_columns(original_col: Any, twin_col: Any) -> dict:
    """The same comparison on two result columns of one frame (the engine's results for the kernel and its twin)."""
    a, b = column_bits(original_col), column_bits(twin_col)
    bad = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    return {"rows": len(a), "bit_differing": len(bad) + abs(len(a) - len(b)),
            "first_differing": [{"i": i, "original": a[i], "twin": b[i]} for i in bad[:5]],
            "holds": len(a) == len(b) and not bad}


# ================================================================================ messages as the demos show them
# Some engine and compiler messages carry the project's internal reference labels (plan sections, design-decision
# ids). The demos print those messages through `shown`, which replaces each label with a plain description and keeps
# every refusal key (`[kernel-not-compilable]`, `[str-form-not-admitted]`, ...); the record files hold the messages
# as shown. The engine's own text is unchanged (the release notes list each message and the file that writes it).
PLAIN_WORDING = (
    (": it is an MU3 arm, admitted when MU3 lands (plan A4-O O.5)", ": this release does not compile it"),
    ("[A.4 str-form-not-admitted]", "[str-form-not-admitted]"),
    (" lanes (D-11):", " lanes:"),
    ("(D-3 b-min models only", "(the engine models only"),
    ("; D-8 admits one exact builtin type)", "; the engine admits one exact builtin type)"),
    (" (no Timestamp model yet, D-5)", " (no Timestamp model yet)"),
    (" (R-A2-3a)", ""),
)
def shown(message: str | None) -> str:
    """`message` as a demo prints it: the internal labels in PLAIN_WORDING replaced, every refusal key kept."""
    out = message or ""
    for old, new in PLAIN_WORDING:
        out = out.replace(old, new)
    return out


def _shown_all(x: Any) -> Any:
    if isinstance(x, str):
        return shown(x)
    if isinstance(x, dict):
        return {k: _shown_all(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_shown_all(v) for v in x]
    return x
