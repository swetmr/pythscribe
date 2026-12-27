"""The server-side race, with a small warm-up invocation before timed runs of the compiled arms.

Every arm returns an array-like of one answer per row; the page compares it, row for row, with plain pandas.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

import nyc_kernels as k

WARMUP_ROWS = 1_000


@dataclass
class Arm:
    label: str
    kind: str
    run: Callable[[pd.DataFrame], object]        # rows -> answers
    prepare: Callable[[pd.DataFrame], object] | None = None
    note: str = ""
    state: dict = field(default_factory=dict)


def _engine():
    from pythscribe import wasm

    return wasm(fallback="raise")    # a compile refusal raises: a "wasm" time can never be a Python time


def fare_arms() -> list[Arm]:
    cols = k.FARE_COLUMNS
    arms = [
        Arm("plain pandas apply", "plain", lambda df: df[cols].apply(k.fare_estimate, axis=1)),
        Arm("engine=wasm", "compiled", lambda df: df[cols].apply(k.fare_estimate, axis=1, engine=_engine()),
            prepare=lambda df: df[cols].apply(k.fare_estimate, axis=1, engine=_engine()),
            note="the same row function, unchanged"),
        Arm("NumPy (rewritten)", "rewrite", lambda df: k.fare_numpy(df), note="the rules rewritten as np.where"),
    ]
    nb = k.numba_versions()
    if nb is not None:
        fare_numba = nb[0]

        def run(df):
            return fare_numba(*[df[c].to_numpy() for c in cols])

        arms.append(Arm("Numba (rewritten)", "rewrite", run, prepare=run,
                        note="the rules rewritten as a loop over arrays"))
    return arms


def vowel_arms() -> list[Arm]:
    arms = [
        Arm("plain pandas map", "plain", lambda df: df["pickup_zone"].map(k.vowel_score)),
        Arm("engine=wasm", "compiled", lambda df: df["pickup_zone"].map(k.vowel_score, engine=_engine()),
            prepare=lambda df: df["pickup_zone"].map(k.vowel_score, engine=_engine()),
            note="the same function, unchanged"),
        Arm("NumPy (rewritten)", "rewrite", lambda df: k.vowel_score_numpy(df["pickup_zone"]),
            note="a table of character codes, counted with array operations"),
    ]
    nb = k.numba_versions()
    if nb is not None:
        import numba

        vowel_numba = nb[1]
        arm = Arm("Numba (rewritten, typed List)", "rewrite", lambda df: None,
                  note="the loop over a numba.typed.List of the names; building the List is timed with the run")

        def run(df):
            return vowel_numba(numba.typed.List(df["pickup_zone"].tolist()))

        arm.run = run
        arm.prepare = run
        arms.append(arm)
    return arms


def key_arms() -> list[Arm]:
    frompyfunc = np.frompyfunc(k.zone_key, 1, 1)
    return [
        Arm("plain pandas map", "plain", lambda df: df["pickup_zone"].map(k.zone_key)),
        Arm("engine=wasm", "compiled", lambda df: df["pickup_zone"].map(k.zone_key, engine=_engine()),
            prepare=lambda df: df["pickup_zone"].map(k.zone_key, engine=_engine()),
            note="the same function, unchanged"),
        Arm("NumPy (frompyfunc)", "python callback", lambda df: frompyfunc(df["pickup_zone"].to_numpy(dtype=object)),
            note="calls the Python function once per name"),
    ]


FUNCTIONS = {
    "fare_estimate": {"arms": fare_arms, "what": "simplified TLC fare rules over six columns"},
    "vowel_score": {"arms": vowel_arms, "what": "a per-character score of the pickup zone name"},
    "zone_key": {"arms": key_arms, "what": "a text cleaner with a generator inside join"},
}


def same_answers(result, reference) -> bool:
    a = pd.Series(np.asarray(result)).reset_index(drop=True)
    b = pd.Series(np.asarray(reference)).reset_index(drop=True)
    return bool(a.equals(b))


def timed(fn, *args):
    start = time.perf_counter()
    out = fn(*args)
    return out, time.perf_counter() - start
