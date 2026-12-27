"""The engine entries the pandas / polars demos show, each beside its plain Python twin, and the fresh process each
entry's properties are observed in.

    out = entries.run("pandas s.map(f, engine=wasm)", frame, kernels.clean_phone_s, ["rider_phone"], fallback="raise")
    ref = entries.plain("pandas s.map(f, engine=wasm)", frame, kernels.clean_phone_s, ["rider_phone"])

`FORMS` maps each entry to (the engine call, the plain call, the entry name the engine reports in its warning and in
`fallback_report()`). The notebooks and the apps' handler call these same functions, so the entry observed is the
entry shown.

`observed(form, kernel, fallback, data_path, cols, bypass)` runs ONE call of an entry in a NEW Python process
on the rows of a file (`save`: a pandas frame pickled, a polars frame as Parquet, so the child reads the same dtypes),
inside `props.Activity`, and returns a `props.Outcome`: the engine warns once per
(kernel, reason) per process, so each entry's warning is observed in a process where that entry is the first to run
the kernel. `bypass=True` runs the plain call instead (the paired control: the engine bypassed).
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent


def _wasm(fallback):
    from pythscribe import wasm

    return wasm(fallback=fallback) if fallback is not None else wasm


# ---------------------------------------------------------------------------------------------------- pandas
def pd_series_map(frame, fn, cols, fallback=None):
    return frame[cols[0]].map(fn, engine=_wasm(fallback))


def pd_series_map_plain(frame, fn, cols):
    return frame[cols[0]].map(fn)


def pd_frame_apply(frame, fn, cols, fallback=None):
    return frame[cols].apply(fn, axis=1, engine=_wasm(fallback))


def pd_frame_apply_plain(frame, fn, cols):
    return frame[cols].apply(fn, axis=1)


def pd_wrapper(frame, fn, cols, fallback=None):
    # `wasm(f)(s)` (one column: `s.map(f)`) / `wasm(f)(df)` (several: `df.apply(f, axis=1)`): pandas 2.2's entry
    from pythscribe import wasm

    x = frame[cols[0]] if len(cols) == 1 else frame[cols]
    return (wasm(fn, fallback=fallback) if fallback is not None else wasm(fn))(x)


def pd_wrapper_plain(frame, fn, cols):
    return frame[cols[0]].map(fn) if len(cols) == 1 else frame[cols].apply(fn, axis=1)


# ---------------------------------------------------------------------------------------------------- polars
def _pl_dtype(fn):
    import polars as pl

    ret = getattr(fn, "__annotations__", {}).get("return")
    return pl.Float64 if ret in (float, "float") else pl.Int64 if ret in (int, "int") else pl.String


def pl_map_batches(frame, fn, cols, fallback=None):
    import polars as pl

    from pythscribe import wasm

    e = pl.col(cols[0]) if len(cols) == 1 else pl.struct(*cols)
    w = wasm(fn, fallback=fallback) if fallback is not None else wasm(fn)
    return frame.select(e.map_batches(w, return_dtype=_pl_dtype(fn)).alias("r")).to_series()


def pl_map_elements(frame, fn, cols):
    import polars as pl

    e = pl.col(cols[0]) if len(cols) == 1 else pl.struct(*cols)
    return frame.select(e.map_elements(fn, return_dtype=_pl_dtype(fn), skip_nulls=len(cols) == 1).alias("r")).to_series()


FORMS: dict[str, tuple[Callable, Callable, str, str]] = {
    # entry shown: (engine call, plain call, the engine's entry name, the frame library)
    "pandas s.map(f, engine=wasm)": (pd_series_map, pd_series_map_plain, "Series.map", "pandas"),
    "pandas df.apply(f, axis=1, engine=wasm)": (pd_frame_apply, pd_frame_apply_plain, "engine.apply.rows", "pandas"),
    "pandas wasm(f)(s)": (pd_wrapper, pd_wrapper_plain, "udf.series", "pandas"),
    "pandas wasm(f)(df)": (pd_wrapper, pd_wrapper_plain, "engine.apply.rows", "pandas"),
    "polars pl.col(c).map_batches(wasm(f))": (pl_map_batches, pl_map_elements, "udf.polars", "polars"),
    "polars pl.struct(...).map_batches(wasm(f))": (pl_map_batches, pl_map_elements, "udf.polars.rows", "polars"),
}


def run(form: str, frame, fn, cols, fallback=None):
    return FORMS[form][0](frame, fn, cols, fallback)


def plain(form: str, frame, fn, cols):
    return FORMS[form][1](frame, fn, cols)


# ------------------------------------------------------------------------------------- one call, a new process
def save(frame, path: str | Path) -> Path:
    """The rows a child process reads: a pandas frame pickled (its dtypes exactly), a polars frame as Parquet."""
    path = Path(path)
    if hasattr(frame, "to_pickle"):
        frame.to_pickle(path)
    else:
        frame.write_parquet(path)
    return path


def load(path: str | Path, lib: str, cols: list[str]):
    if lib == "polars":
        import polars as pl

        return pl.read_parquet(path, columns=cols)
    import pandas as pd

    return pd.read_pickle(path)[cols]


def _child(form: str, kernel: str, fallback, path: str, cols: list[str], bypass: bool):
    sys.path.insert(0, str(HERE))
    import kernels
    import props

    fn = getattr(kernels, kernel)
    eng, pln, _, lib = FORMS[form]
    frame = load(path, lib, cols)
    err = out = None
    with props.Activity([kernel]) as a:
        try:
            out = pln(frame, fn, cols) if bypass else eng(frame, fn, cols, fallback)
        except Exception as e:  # noqa: BLE001 -- the outcome names the type and text
            err = props.error_of(e)
    return out, props.local_tasks(a, len(frame)), err


def observed(form: str, kernel: Callable, fallback, path: str | Path, cols: list[str], *, bypass: bool = False):
    """One call of `form` in a NEW Python process (`python -c`, so nothing of this process, its `__main__` included,
    is imported there), its outcome returned through a pickle file."""
    import os
    import pickle
    import subprocess
    import tempfile

    import props

    with tempfile.TemporaryDirectory(prefix="demo_entry_") as td:
        args, res = Path(td) / "args.pkl", Path(td) / "outcome.pkl"
        args.write_bytes(pickle.dumps((form, kernel.__name__, fallback, str(path), list(cols), bypass)))
        code = ("import pickle, sys\n"
                f"sys.path.insert(0, {str(HERE)!r})\n"
                "import entries\n"
                f"a = pickle.loads(open({str(args)!r}, 'rb').read())\n"
                f"open({str(res)!r}, 'wb').write(pickle.dumps(entries._child(*a)))\n")
        p = subprocess.run([sys.executable, "-c", code], cwd=str(HERE), env=dict(os.environ), capture_output=True,
                           text=True)
        if p.returncode != 0:
            raise RuntimeError(f"the entry's process exited {p.returncode}: {p.stderr[-3000:]}")
        out, tasks, err = pickle.loads(res.read_bytes())
    return props.Outcome(out, tasks, err)


def matrix_entry(M, form: str, path: str | Path, frame, *, compiled: Callable, twin: Callable, cols: list[str],
                 reason: str = "kernel-not-compilable") -> dict:
    """One entry of `props.EntryMatrix` `M`: every run in a new process on the rows of `path` (`frame` is the same
    rows in this process, for CPython's result)."""
    return M.entry(form, run=lambda fn, fb: observed(form, fn, fb, path, cols),
                   bypass=lambda fn, fb: observed(form, fn, fb, path, cols, bypass=True),
                   plain=lambda fn: plain(form, frame, fn, cols), compiled=compiled, twin=twin,
                   entry_key=FORMS[form][2], reason=reason)
