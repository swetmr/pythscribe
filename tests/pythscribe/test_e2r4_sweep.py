"""E2 round 4 (Fable r3 BLOCKER): the GENERATED edge sweep of the DataFrame apps' handler (examples/dataframe-engine).

Every case is generated, never hand-picked, by crossing four axes (cloud_rules.md "Edge sweep"):

* the cell CATALOGUE (`catalogue()`): None, nan, -nan, pd.NA, pd.NaT, a polars null, '', -0.0, 0.0, inf, -inf, a big
  int, a non-BMP / a lone-surrogate / a NUL string, True / False (a bool in a number column);
* the column ROLES of both apps (they share the ONE handler, `pipeline.clean_table`): `name` (text, passed through),
  `phone` (text, the `clean_phone_s` input), `qty` / `unit_price` / `discount` (numbers, the `order_total` inputs),
  each planted at three rows of the base table: 0 (finite numbers), 3 (its `qty` already missing) and 10 (an added
  row whose `unit_price` is 0.0 and `discount` 1.0, so `inf` there makes a FRESH NaN);
* the ACCESS PATHS: the input table as a pandas `object` frame, or built in polars and handed over through the
  polars -> pandas conversion (`to_pandas()`); the outputs of `Series.map` (`phone_clean`), `df.apply(axis=1)`
  (`total`), polars `map_batches` (the polars frame), polars -> pandas (`out_pl.to_pandas()` and the shown
  `phone_clean_pl`) and the handler's own input coercion; and the EMPTY table (pandas, and polars -> pandas);
* the OBSERVABLES, per cell: value (`repr`), the exact type and the missing-value kind (`cell_kind`), the sign of
  zero and NaN (`cell_sign`, `math.copysign`); per column the dtype; and, when a path raises, the exception type
  AND message.

Each case runs `clean_table(df, "wasm")` against `clean_table(df, "python")` (the CPython 3.14.7 oracle) in ONE child
process (`_sweep`), and asserts that the engine answered: per UDF `batch_crossings > 0`, 0 fallbacks, no warning --
so a case proves the compiled path by itself. The empty table is the one exception, stated: pandas and polars call
no function on 0 rows, and the engine follows them (V-A2-9c: no compile, no crossing); its case pins 0 crossings
AND 0 fallbacks, and its values / dtypes still go through the same checker.

The NaN-sign contract is PROPAGATION (owner, 2026-11-05). Until nanprop the engine canonicalised every NaN an
ARITHMETIC operation returns to `+nan` (`cranelift_nan_canonicalization`, IC-5); nanprop turns that off (owner
Q-nanprop-1 = B), and both classes below are now EMPTY (nanprop r8 re-pin, from CPython 3.14.7 bits). A `total` cell
may differ from CPython ONLY in the sign of a NaN, in two pinned classes, each an EXACT ratchet (a pinned case that
stops diverging is RED too; a divergence outside the pins is a blocker):
* `FRESH`: no input of the row is NaN and CPython's NaN comes from an invalid operation (`inf * 0.0`,
  `0.0 * -inf`): its sign is CPU-defined even in CPython (x86 `-nan`, ARM `+nan`) -- the documented value-domain
  contract (pinned on x86; on other CPUs the class must be empty);
* `PROPAGATED_ARITH`: a `-nan` typed into a number cell flows through the product (`-nan * 9.5 * 0.9`): CPython keeps
  the sign (on every CPU). E2 r4 pinned the engine's `+nan` here as an open contract question; propagation through
  arithmetic is the contract (owner, REVIEW.md), and with canonicalisation off the engine keeps the sign: EMPTY.
Every other difference is a blocker.

Paired controls (`test_control_*`): the handler with every zero / NaN `total` sign-flipped
(`PYTHSCRIBE_E2_CONTROL=sign`) and with every shown `None` as `nan` (`kindall`) turns the sweep RED, through the same
checker the cases use.

E2 r5 (Fable r4 SHOULD-FIX 1 and 3):
* No case is GREEN with nothing compared. A case whose INPUT cannot be built and a case where both engines raise
  are pinned as EXACT key sets with the exact exception (type, message) and, for a raise, the handler line that
  raised (`where`); a case moving into or out of either set is RED on every one of its output rows.
* Those sets depend on pandas' STRING STORAGE (`pd.options.mode.string_storage`, which `astype("str")` follows): with
  `pyarrow` a lone surrogate is refused by `astype("str")`; with `python` it is accepted, a surrogate `name` passes
  through and a surrogate `phone` is refused by polars (`pl.from_pandas`) before any kernel runs. Every sweep run
  sets the storage EXPLICITLY and records the one it observed, so no result depends on the default. The surrogate
  cases run under EACH importable storage (`test_surrogate_*`), together with the str lane itself
  (`Series.map(clean_phone_s, engine=wasm)` on an explicit `pd.StringDtype(storage)` series): pyarrow storage cannot
  build that series; on python storage the engine refuses the lone surrogate at the batch boundary with
  `WasmEngineRefusal` (spine N-7) under `fallback="python"` AND `"raise"` (a data refusal is never handed to the
  CPython fallback), where CPython cleans the row to "+1-555-123-4567": a loud refusal, pinned, never a silent
  value. A storage-swap control checks each storage's results against the other's expectations: RED both ways.
"""
from __future__ import annotations

import importlib.util
import math
import os
import pickle
import platform
import tempfile
from pathlib import Path

import pytest

import _e2_frames as F
from conftest import gate, gate_import

PYTHS = os.environ.get("PYTHSCRIBE_PYTHS") or str(F.REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))

ROLES = ["name", "phone", "qty", "unit_price", "discount"]
TEXT_ROLES = {"name", "phone"}
ROWS = [0, 3, 10]
ZERO_ROW = ("Zed", "555-000-1111", 1.0, 0.0, 1.0)  # row 10: inf * 0.0 and 0.0 * (1 - inf) are fresh NaNs
POLARS_NULL = "<polars null>"
OUTPATHS = ["input", "Series.map", "df.apply", "map_batches", "polars->pandas"]
X86 = platform.machine().lower() in ("x86_64", "amd64", "i386", "i686", "x86")


def catalogue() -> dict:
    """The edge-cell catalogue: {id: value}. A polars null is the marker POLARS_NULL (it exists only in polars)."""
    import pandas as pd

    return {"None": None, "nan": float("nan"), "-nan": -float("nan"), "pd.NA": pd.NA, "pd.NaT": pd.NaT,
            "polars-null": POLARS_NULL, "empty-str": "", "-0.0": -0.0, "0.0": 0.0, "inf": math.inf, "-inf": -math.inf,
            "bigint": 2 ** 80, "non-BMP": "\U0001F642 555 123 4567", "surrogate": "\ud800 555 123 4567",
            "NUL": "555\x00123\x004567", "True": True, "False": False}


def _polars_ok(role: str, v) -> bool:
    """Can `v` sit in the role's polars column (`String` / `Float64`)? A null always can; nothing else is coerced."""
    if v is POLARS_NULL:
        return True
    if role in TEXT_ROLES:
        return type(v) is str
    return type(v) is float


def generate() -> tuple[list, list]:
    """(the cases, the inapplicable crossings). A case is (case id, input path, role, row, catalogue id)."""
    cases, skipped = [], []
    for cid, v in catalogue().items():
        for role in ROLES:
            for row in ROWS:
                for inpath in ("pandas", "polars"):
                    key = f"{inpath}-{role}-r{row}-{cid}"
                    if inpath == "pandas" and v is POLARS_NULL:
                        skipped.append((key, "a polars null exists only in a polars frame"))
                    elif inpath == "polars" and v is None:
                        skipped.append((key, "None in polars IS the polars null (case polars-null)"))
                    elif inpath == "polars" and not _polars_ok(role, v):
                        skipped.append((key, f"{type(v).__name__} has no polars {'String' if role in TEXT_ROLES else 'Float64'} cell"))
                    else:
                        cases.append((key, inpath, role, row, cid))
    cases += [("pandas-empty", "pandas", None, None, None), ("polars-empty", "polars", None, None, None)]
    return cases, skipped


CASES, INAPPLICABLE = generate()
CASE_IDS = [c[0] for c in CASES]

# ---- the pinned NaN-sign ratchets: exactly these `total` cells differ from CPython, in the sign of a NaN only.
# nanprop r8 (re-pinned on the merged tree from CPython 3.14.7 bits, one row at a time; evidence
# `plans/nanprop_e2_repin_evidence.txt`, produced by `plans/nanprop_e2_repin_evidence.py`): the 26 rows E2 r4 pinned
# existed because the engine canonicalised every arithmetic NaN to `+nan` (`cranelift_nan_canonicalization`, IC-5),
# which nanprop turns off (owner Q-nanprop-1 = B, 2026-11-05). On x86-64 every one of them now has the engine's bits
# EQUAL to CPython's (`fff8000000000000` both sides), so each pin is REMOVED (none widened, none added):
# FRESH (no input NaN; CPython's NaN sign is CPU-defined): E2 r4 pinned the 12 cells `{pandas,polars}-{qty,unit_price,
#   discount}-r10-{inf,-inf}` (`inf * 0.0`). Reason for each removal: the engine's fresh NaN is now the CPU's own
#   (x86 `-nan`), the same instruction result CPython gets; on ARM both are `+nan`. The class stays, EMPTY on every CPU.
FRESH: set[str] = set()
# PROPAGATED_ARITH (a -nan input through the product; CPython keeps the sign on every CPU): E2 r4 pinned the 14 cells
#   `{pandas,polars}-qty-r{0,3,10}--nan`, `-unit_price-r{0,10}--nan`, `-discount-r{0,10}--nan`. Reason for each
#   removal: the operand's sign now propagates through `*` (no canonicalisation), so `-nan * 9.5 * 0.9` is `-nan` as
#   in CPython. This also settles E2 r4's open contract question: propagation through arithmetic IS the contract
#   (owner, REVIEW.md "the NaN sign means PROPAGATION"). The class stays, EMPTY: any such divergence is a blocker.
PROPAGATED_ARITH: set[str] = set()

# ---- E2 r5 (Fable r4 SHOULD-FIX 3): the cases that compare no output value are pinned EXACTLY, with their exception.
# Their key sets depend on pandas' string storage (Fable r4 SHOULD-FIX 1), which every sweep run sets explicitly.
STORAGES_ALL = ("python", "pyarrow")
HAVE_PYARROW = importlib.util.find_spec("pyarrow") is not None
STORAGES = [s for s in STORAGES_ALL if s == "python" or HAVE_PYARROW]
SWEEP_STORAGE = "pyarrow" if HAVE_PYARROW else "python"  # the main sweep's (explicit) storage
SURROGATE_REFUSAL = ("builtins.UnicodeEncodeError",
                     "'utf-8' codec can't encode character '\\ud800' in position 0: surrogates not allowed")
# A polars `String` column cannot hold a lone surrogate: the `strict=True` constructor refuses it (any storage).
INPUT_REFUSED = {f"polars-{role}-r{row}-surrogate" for role in ("name", "phone") for row in ROWS}
# The handler line that raises, per storage: pyarrow refuses in `astype("str")` (both text columns); python
# storage accepts it there, and polars refuses the `phone` column in `pl.from_pandas` (a `name` passes through).
RAISE_WHERE = {"pyarrow": 'df[c] = df[c].astype("str")', "python": 'pl_phone = pl.from_pandas(df[["phone"]])'}


def both_raise(storage: str) -> dict:
    """{case key: the handler line that raises} of the cases where the engine and CPython raise the SAME exception
    (`SURROGATE_REFUSAL`), under pandas' string storage `storage`."""
    roles = ("name", "phone") if storage == "pyarrow" else ("phone",)
    return {f"pandas-{role}-r{row}-surrogate": RAISE_WHERE[storage] for role in roles for row in ROWS}


# The str lane itself on a lone surrogate (spine N-7: the batch boundary encodes UTF-8 and refuses a lone surrogate,
# naming the row; a stated loud refusal, not a silent value). CPython keeps the ten ASCII digits and cleans the row.
LANE_REFUSAL = ("pythscribe.decorators.WasmEngineRefusal",
                # relprep0210a (4c4385c60): user-facing messages carry no internal ids -- the ` (N-7)` suffix is gone
                "engine=wasm: column None (parameter 'raw'): row 0 is not valid UTF-8 (surrogates not allowed at 0)")
LANE_CPYTHON = ["+1-555-123-4567"]
LANE_CPYTHON_DTYPE = "str"

CHILD = r"""
import math, pickle, sys, traceback, warnings
import pandas as pd, polars as pl
import pipeline
spec = pickle.load(open(SPEC, "rb"))
DEFAULT_STORAGE = pd.Series(["a"], dtype=object).astype("str").dtype.storage  # before the explicit choice
if spec["storage"]:  # pandas' string storage, set explicitly (`astype("str")` follows it)
    pd.set_option("mode.string_storage", spec["storage"])
META = {"storage": pd.Series(["a"], dtype=object).astype("str").dtype.storage, "default_storage": DEFAULT_STORAGE}

def exc_t(e):
    return (type(e).__module__ + "." + type(e).__qualname__, str(e))

def where(e):  # the handler (pipeline.py) line that raised, or None
    fr = [f for f in traceback.extract_tb(e.__traceback__) if f.filename.endswith("pipeline.py")]
    return fr[-1].line.strip() if fr else None

def lane(st):
    # the shipped str lane on an explicit `pd.StringDtype(st)` series holding the lone-surrogate cell
    from kernels import clean_phone_s
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineFallbackWarning
    try:
        s = pd.Series([spec["catalogue"]["surrogate"]], dtype=pd.StringDtype(st, na_value=float("nan")))
    except Exception as e:
        return {"construct_exc": exc_t(e)}
    o = {"dtype": repr(s.dtype)}
    k = wasm(clean_phone_s, fallback="python")
    for fb in ("python", "raise"):  # the handler's mode first (a fallback warning is raised once per process)
        b = (k.batch_crossings, k.fallbacks)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", WasmEngineFallbackWarning)
            try:
                g = s.map(clean_phone_s, engine=wasm(fallback=fb))
                o[fb] = {"cells": g.tolist(), "dtype": str(g.dtype)}
            except Exception as e:
                o[fb] = {"exc": exc_t(e)}
        o[fb].update(crossings=k.batch_crossings - b[0], fallbacks=k.fallbacks - b[1],
                     warnings=[str(w.message) for w in caught if issubclass(w.category, WasmEngineFallbackWarning)])
    x = s.map(clean_phone_s)
    o["cpython"] = {"cells": x.tolist(), "dtype": str(x.dtype)}
    return o

if spec["lane"]:
    META["lane"] = lane(spec["storage"])
cat, cases, zero_row, control = spec["catalogue"], spec["cases"], spec["zero_row"], spec["control"]
PN = spec["polars_null"]
base = pd.concat([pipeline.initial_table(), pd.DataFrame([zero_row], columns=pipeline.COLUMNS)], ignore_index=True)
SCHEMA = {"name": pl.String, "phone": pl.String, "qty": pl.Float64, "unit_price": pl.Float64, "discount": pl.Float64}

def build(inpath, role, row, cid):
    if role is None:  # the empty table
        df = base.iloc[0:0].copy()
        return df if inpath == "pandas" else pl.from_pandas(df).cast(SCHEMA).to_pandas()
    v = cat[cid]
    if inpath == "pandas":
        df = base.copy().astype(object)
        df.loc[row, role] = v
        return df
    # the base table's missing cells (pandas holds them as nan / None) are polars nulls; the planted cell as given
    cols = {c: [None if x is None or (isinstance(x, float) and x != x) else x for x in base[c].tolist()]
            for c in pipeline.COLUMNS}
    cols[role][row] = None if v is PN else v
    return pl.DataFrame(cols, schema=SCHEMA, strict=True).to_pandas()

def run(df, engine):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # numpy's "invalid value" on inf * 0.0 (CPython path)
            out, out_pl, stats = pipeline.clean_table(df, engine)
        return {"out": out, "out_pl": out_pl, "stats": stats, "exc": None}
    except Exception as e:
        return {"exc": exc_t(e), "where": where(e)}

result = {"__meta__": META}
for key, inpath, role, row, cid in cases:
    try:
        df = build(inpath, role, row, cid)
    except Exception as e:
        result[key] = {"input_exc": exc_t(e)}
        continue
    r = {"received": df.copy(), "wasm": run(df.copy(), "wasm")}
    if not control:
        r["python"] = run(df.copy(), "python")
    result[key] = r
"""


def _sweep(tmp: Path, control: str = "", cases=None, storage: str = SWEEP_STORAGE, lane: bool = False) -> dict:
    """Run the cases in ONE child under pandas' string storage `storage` (set explicitly; the child records the one
    it observed in `result["__meta__"]["storage"]`, and with `lane` the str-lane probe in `["lane"]`)."""
    gate(Path(PYTHS).is_file(), "a release `pyths` (target/release) is required: the engine compiles the kernels")
    tmp.mkdir(parents=True, exist_ok=True)
    spec = tmp / "spec.pkl"
    with open(spec, "wb") as fh:  # a pickle this test writes for its own child (not an untrusted input)
        pickle.dump({"catalogue": catalogue(), "cases": CASES if cases is None else cases, "zero_row": ZERO_ROW,
                     "control": control, "polars_null": POLARS_NULL, "storage": storage, "lane": lane}, fh)
    env = {"PYTHSCRIBE_PYTHS": PYTHS, "PYTHSCRIBE_NO_JIT": "", "PYTHSCRIBE_CACHE": str(tmp / "cache"),
           "PYTHSCRIBE_E2_CONTROL": control}
    return F.run_example(f"SPEC = {str(spec)!r}\n" + CHILD, env, timeout=1800)


@pytest.fixture(scope="module")
def sweep():
    for m in ("pandas", "polars", "numpy"):
        gate_import(m)
    with tempfile.TemporaryDirectory(prefix="e2r4-") as td:
        res = _sweep(Path(td))
    assert res["__meta__"]["storage"] == SWEEP_STORAGE, res["__meta__"]  # the storage really set
    yield res


SURROGATE_CASES = [c for c in CASES if c[4] == "surrogate"]


@pytest.fixture(scope="module")
def surrogate_runs():
    """{storage: the surrogate cases + the str-lane probe run under that storage}, for EACH importable storage."""
    for m in ("pandas", "polars", "numpy"):
        gate_import(m)
    with tempfile.TemporaryDirectory(prefix="e2r5-") as td:
        yield {st: _sweep(Path(td) / st, cases=SURROGATE_CASES, storage=st, lane=True) for st in STORAGES}


# ------------------------------------------------------------------------------------------------- the checker
def _row_inputs_nan(received, row: int) -> bool:
    """Is any `order_total` input of the row NaN, as the handler coerces it (`to_numeric(errors="coerce")`)?"""
    import pandas as pd

    vals = [pd.to_numeric(pd.Series([received[c].tolist()[row]], dtype=object), errors="coerce").astype("float64")[0]
            for c in ("qty", "unit_price", "discount")]
    return any(math.isnan(v) for v in vals)


def _columns(res: dict, outpath: str) -> dict:
    """{label: list of cells} and {label: dtype} the output path exposes."""
    out, out_pl = res["out"], res["out_pl"]
    if outpath == "input":
        cols = {c: out[c] for c in ROLES}
        return {c: s.tolist() for c, s in cols.items()}, {c: str(s.dtype) for c, s in cols.items()}
    if outpath == "Series.map":
        return {"phone_clean": out["phone_clean"].tolist()}, {"phone_clean": str(out["phone_clean"].dtype)}
    if outpath == "df.apply":
        return {"total": out["total"].tolist()}, {"total": str(out["total"].dtype)}
    if outpath == "map_batches":
        return {"pl.phone": out_pl["phone"].to_list()}, {"pl.phone": str(out_pl.schema["phone"])}
    conv = out_pl.to_pandas()["phone"]
    return ({"to_pandas.phone": conv.tolist(), "phone_clean_pl": out["phone_clean_pl"].tolist()},
            {"to_pandas.phone": str(conv.dtype), "phone_clean_pl": str(out["phone_clean_pl"].dtype)})


def _udfs_for(outpath: str) -> tuple:
    return {"Series.map": ("clean_phone_s",), "df.apply": ("order_total",), "map_batches": ("clean_phone_s",),
            "polars->pandas": ("clean_phone_s",)}.get(outpath, ("clean_phone_s", "order_total"))


def check_case(key: str, r: dict, ref: dict | None, outpath: str, storage: str) -> tuple[list[str], list[str]]:
    """(problems, ratchet hits) of ONE case on ONE output path. `r` is the case's result (wasm side); `ref` the
    engine="python" result; `storage` pandas' string storage the run used (its `__meta__`). Empty problems = GREEN.
    Used by every case AND by the controls. A case that compares no value is GREEN only as a pinned exact refusal."""
    problems, hits = [], []
    if "input_exc" in r:  # the INPUT could not be built: only the pinned set, with the pinned exception
        if key not in INPUT_REFUSED:
            problems.append(f"input refused, NOT pinned (INPUT_REFUSED): {r['input_exc']!r}")
        elif tuple(r["input_exc"]) != SURROGATE_REFUSAL:
            problems.append(f"pinned input refusal changed: {r['input_exc']!r} vs {SURROGATE_REFUSAL!r}")
        return problems, hits
    if key in INPUT_REFUSED:
        problems.append("pinned input refusal (INPUT_REFUSED) no longer refused: update the pin")
    w, p = r["wasm"], ref
    pinned_where = both_raise(storage).get(key)
    if w["exc"] or p["exc"]:
        if w["exc"] != p["exc"]:
            problems.append(f"exception differs: engine {w['exc']!r} vs CPython {p['exc']!r}")
        elif pinned_where is None:
            problems.append(f"both raise, NOT pinned (both_raise({storage!r})): {w['exc']!r} at {w.get('where')!r}")
        elif tuple(w["exc"]) != SURROGATE_REFUSAL or (w.get("where"), p.get("where")) != (pinned_where, pinned_where):
            problems.append(f"pinned both-raise changed ({storage}): {w['exc']!r} at {w.get('where')!r} / "
                            f"{p.get('where')!r} vs {SURROGATE_REFUSAL!r} at {pinned_where!r}")
        return problems, hits
    if pinned_where is not None:
        problems.append(f"pinned both-raise ({storage}) no longer raises: update the pin")
    # the engine answered: crossings > 0 (the empty table: 0 by design, pinned), no fallback, no warning
    st, empty = w["stats"], len(r["received"]) == 0
    for u in _udfs_for(outpath):
        c = st[u]["batch_crossings"]
        if (c != 0) if empty else (c <= 0):
            problems.append(f"{u}: batch_crossings={c} ({'0 pinned on an empty table' if empty else 'must be > 0'})")
        if st[u]["fallbacks"]:
            problems.append(f"{u}: {st[u]['fallbacks']} CPython fallback(s) ({st[u]['fallback_reason']})")
    if st["warnings"]:
        problems.append(f"engine warnings: {st['warnings']}")
    if any(p["stats"][u]["batch_crossings"] for u in ("clean_phone_s", "order_total")):
        problems.append("the engine=python reference crossed the engine")
    got, got_dt = _columns(w, outpath)
    want, want_dt = _columns(p, outpath)
    if got_dt != want_dt:
        problems.append(f"dtypes differ: engine {got_dt} vs CPython {want_dt}")
    for col in want:
        if len(got[col]) != len(want[col]):
            problems.append(f"{col}: {len(got[col])} rows vs {len(want[col])}")
            continue
        for i, (g, x) in enumerate(zip(got[col], want[col])):
            og, ox = F.cell_obs(g), F.cell_obs(x)
            if og == ox:
                continue
            nan_sign_only = (og[0] == ox[0] and og[2] == ox[2] and isinstance(g, float) and math.isnan(g)
                             and og[1] != ox[1])
            if col == "total" and nan_sign_only:
                cls = "PROPAGATED_ARITH" if _row_inputs_nan(r["received"], i) else "FRESH"
                hits.append((key, i, cls, og[1], ox[1]))
                pinned = (key in FRESH and X86) if cls == "FRESH" else key in PROPAGATED_ARITH
                if not (pinned and og[1] == 1.0 and ox[1] == -1.0):
                    problems.append(f"{col}[{i}]: NaN sign engine {og[1]} vs CPython {ox[1]} ({cls}, "
                                    f"{'pinned but the signs moved' if pinned else 'NOT pinned: a blocker'})")
                continue
            problems.append(f"{col}[{i}]: engine (kind, sign, repr) {og} vs CPython {ox}")
    if outpath == "df.apply" and r.get("received") is not None and not empty:  # exact ratchet: a pin must still hit
        row = int(key.split("-r")[1].split("-")[0]) if "-r" in key else None
        pinned = (key in FRESH and X86) or key in PROPAGATED_ARITH
        if pinned and not any(h[1] == row for h in hits):
            problems.append(f"pinned NaN-sign ratchet {key!r} no longer diverges at row {row}: update the pin")
    return problems, hits


# ------------------------------------------------------------------------------------------------- the cases
@pytest.mark.parametrize("outpath", OUTPATHS)
@pytest.mark.parametrize("case", CASE_IDS)
def test_sweep(case, outpath, sweep):
    r = sweep[case]
    problems, hits = check_case(case, r, r.get("python"), outpath, sweep["__meta__"]["storage"])
    if hits:
        print(f"[e2r4 ratchet] {case} {outpath} {hits}")
    assert not problems, f"{case} via {outpath}: " + "; ".join(problems)


def test_generated_counts(sweep):
    """T7/T8: the generated space, counted -- cases, inapplicable crossings, inputs refused, cases where both paths
    raise the same exception, and the ratchet hits per class."""
    storage = sweep["__meta__"]["storage"]
    built = [k for k in CASE_IDS if "input_exc" not in sweep[k]]
    raised = [k for k in built if sweep[k]["wasm"]["exc"]]
    hits = [h for k in built for h in check_case(k, sweep[k], sweep[k]["python"], "df.apply", storage)[1]]
    by = {c: sorted({h[0] for h in hits if h[2] == c}) for c in ("FRESH", "PROPAGATED_ARITH")}
    print(f"[e2r4 sweep] storage={storage} catalogue={len(catalogue())} roles={len(ROLES)} rows={len(ROWS)} "
          f"cases={len(CASES)} x outpaths={len(OUTPATHS)} -> {len(CASES) * len(OUTPATHS)} rows; "
          f"inapplicable={len(INAPPLICABLE)} input-refused={len(CASES) - len(built)} both-raise={len(raised)} "
          f"ratchet FRESH={len(by['FRESH'])} PROPAGATED_ARITH={len(by['PROPAGATED_ARITH'])}")
    assert len(CASES) > 250 and len(built) > 200
    assert bucket_problems(sweep, storage) == []
    assert set(by["FRESH"]) == (FRESH if X86 else set()), set(by["FRESH"]) ^ FRESH
    assert set(by["PROPAGATED_ARITH"]) == PROPAGATED_ARITH, set(by["PROPAGATED_ARITH"]) ^ PROPAGATED_ARITH


def bucket_problems(res: dict, storage: str, keys=None) -> list[str]:
    """Fable r4 SHOULD-FIX 3: the input-refused and both-raise cases of a run are EXACTLY the pinned sets (for the
    run's string storage), each with the pinned exception and (for a raise) the pinned handler line."""
    keys = CASE_IDS if keys is None else keys
    refused = {k for k in keys if "input_exc" in res[k]}
    raised = {k for k in keys if "input_exc" not in res[k] and (res[k]["wasm"]["exc"] or res[k]["python"]["exc"])}
    want_refused = INPUT_REFUSED & set(keys)
    want_raised = set(both_raise(storage)) & set(keys)
    out = []
    if refused != want_refused:
        out.append(f"input-refused set moved: +{sorted(refused - want_refused)} -{sorted(want_refused - refused)}")
    if raised != want_raised:
        out.append(f"both-raise set ({storage}) moved: +{sorted(raised - want_raised)} -{sorted(want_raised - raised)}")
    for k in sorted(refused | raised):
        problems, _ = check_case(k, res[k], res[k].get("python"), "input", storage)
        out += [f"{k}: {p}" for p in problems]
    return out


# ------------------------------------------------------------------------------------------------- string storage
def surrogate_problems(res: dict, storage: str) -> list[str]:
    """Fable r4 SHOULD-FIX 1: every expectation, per pandas string storage, of the lone-surrogate cases (all roles,
    both input paths, every output path) and of the str lane, checked on ONE run. Empty = GREEN."""
    out = []
    if res["__meta__"]["storage"] != storage:
        out.append(f"the run used storage {res['__meta__']['storage']!r}, not {storage!r}")
    if res["__meta__"]["default_storage"] != ("pyarrow" if HAVE_PYARROW else "python"):  # the README's default
        out.append(f"pandas' default string storage is {res['__meta__']['default_storage']!r} "
                   f"(pyarrow importable: {HAVE_PYARROW})")
    keys = [c[0] for c in SURROGATE_CASES]
    out += bucket_problems(res, storage, keys)
    for k in keys:  # every surrogate case through the same checker as the sweep (the pinned sets included)
        for op in OUTPATHS:
            out += [f"{k} via {op}: {p}" for p in check_case(k, res[k], res[k].get("python"), op, storage)[0]]
    passed = [k for k in keys if "input_exc" not in res[k] and not res[k]["wasm"]["exc"]
              and k.startswith("pandas-name-")]
    if storage == "python":  # a surrogate `name` passes the handler unchanged, on both engines (value, kind, repr)
        if len(passed) != len(ROWS):
            out.append(f"python storage: surrogate names answered {passed}, want one per row {ROWS}")
        for k in passed:
            row = int(k.split("-r")[1].split("-")[0])
            for side in ("wasm", "python"):
                cell = res[k][side]["out"]["name"].tolist()[row]
                if F.cell_obs(cell) != F.cell_obs(catalogue()["surrogate"]):
                    out.append(f"{k} {side}: name cell {F.cell_obs(cell)} is not the planted surrogate")
                if str(res[k][side]["out"]["name"].dtype) != "str":
                    out.append(f"{k} {side}: name dtype {res[k][side]['out']['name'].dtype}")
    elif passed:
        out.append(f"pyarrow storage: surrogate names answered {passed}, want all refused by astype")
    lane = res["__meta__"]["lane"]
    if storage == "pyarrow":  # pyarrow storage cannot hold a lone surrogate: the str series is never built
        if lane.get("construct_exc") is None or tuple(lane["construct_exc"]) != SURROGATE_REFUSAL:
            out.append(f"pyarrow storage: the str series was not refused as pinned: {lane!r}")
    else:  # python storage holds it; the engine's str lane refuses it (N-7), CPython cleans the row
        if "construct_exc" in lane:
            out.append(f"python storage refused the str series: {lane['construct_exc']!r}")
        else:
            cp = lane["cpython"]
            if [F.cell_obs(x) for x in cp["cells"]] != [F.cell_obs(x) for x in LANE_CPYTHON] or cp["dtype"] != LANE_CPYTHON_DTYPE:
                out.append(f"CPython map: {cp!r}, want {LANE_CPYTHON} as {LANE_CPYTHON_DTYPE}")
            # A DATA refusal is never offered to the CPython fallback (`_data_step`): under BOTH modes the engine
            # raises the N-7 refusal, with no crossing, no fallback and no warning -- loud, never a silent value.
            for fb in ("python", "raise"):
                got = lane[fb]
                if tuple(got.get("exc") or ()) != LANE_REFUSAL or (got["crossings"], got["fallbacks"], got["warnings"]) != (0, 0, []):
                    out.append(f"str lane (fallback={fb!r}): {got!r}, pinned the refusal {LANE_REFUSAL!r} with "
                               f"0 crossings, 0 fallbacks, no warning")
    return out


@pytest.mark.parametrize("storage", STORAGES_ALL)
def test_surrogate_per_string_storage(storage, surrogate_runs):
    """Fable r4 SHOULD-FIX 1 (README "A lone surrogate"): pyarrow storage refuses a lone surrogate in `astype("str")`
    on both engines; python storage passes a surrogate `name` through, polars refuses a surrogate `phone`
    (`pl.from_pandas`), and the engine's str lane refuses it (N-7, under both fallback modes) where CPython cleans
    the row."""
    gate(storage in surrogate_runs, f"pandas' {storage!r} string storage needs pyarrow, not importable")
    problems = surrogate_problems(surrogate_runs[storage], storage)
    print(f"[e2r5 surrogate {storage}] cases={len(SURROGATE_CASES)} x {len(OUTPATHS)} paths, "
          f"lane={surrogate_runs[storage]['__meta__']['lane']!r}; problems={len(problems)}")
    assert problems == [], problems[:5]


def test_control_storage_swap_turns_the_surrogate_check_red(surrogate_runs):
    """Paired control (SHOULD-FIX 1): collapse the storage branch -- check each storage's run against the OTHER
    storage's expectations. Both must be RED; a checker that ignored the storage would stay GREEN."""
    gate(set(STORAGES) == set(STORAGES_ALL), "the swap needs both storages (pyarrow not importable)")
    for got, want in (("python", "pyarrow"), ("pyarrow", "python")):
        res = {**surrogate_runs[got], "__meta__": {**surrogate_runs[got]["__meta__"], "storage": want}}
        red = surrogate_problems(res, want)
        print(f"[e2r5 control storage-swap] {got} run vs {want} expectations: RED {len(red)}; first: {red[:1]}")
        assert red, f"{got} run passed the {want} expectations: the storage branch is not seen"


def test_control_bucket_moves_turn_red(sweep):
    """Paired control (SHOULD-FIX 3): a case moving INTO the both-raise set (the r4 scenario: pandas starts refusing
    the NUL string), OUT of the input-refused set, or a pinned refusal with another message, is RED -- on the
    case's own sweep rows (`check_case`) and in the counts (`bucket_problems`)."""
    storage = sweep["__meta__"]["storage"]
    nul = "pandas-phone-r0-NUL"
    exc = {"exc": ("builtins.ValueError", "NUL not allowed"), "where": RAISE_WHERE[storage]}
    moved_in = {**sweep, nul: {**sweep[nul], "wasm": exc, "python": exc}}
    ref = next(iter(INPUT_REFUSED))
    moved_out = {**sweep, ref: sweep["pandas" + ref[len("polars"):]]}
    reworded = {**sweep, ref: {"input_exc": ("builtins.UnicodeEncodeError", "another message")}}
    for name, res, key in (("into both-raise", moved_in, nul), ("out of input-refused", moved_out, ref),
                           ("refusal reworded", reworded, ref)):
        rows = [op for op in OUTPATHS if check_case(key, res[key], res[key].get("python"), op, storage)[0]]
        counts = bucket_problems(res, storage)
        print(f"[e2r5 control bucket {name}] {key}: RED rows {len(rows)}/{len(OUTPATHS)}; counts RED {len(counts)}: "
              f"{counts[:1]}")
        assert rows == OUTPATHS and counts, (name, rows, counts)


def test_empty_table_keeps_str_on_both_paths(sweep):
    """Fable r3 SHOULD-FIX (README.md:62): an empty table keeps `phone_clean: str` (not `object`)."""
    for key in ("pandas-empty", "polars-empty"):
        out = sweep[key]["wasm"]["out"]
        assert {c: str(t) for c, t in out.dtypes.items()} == F.EXPECTED_DTYPES_EMPTY == F.expected_dtypes(0, 0)
        assert {c: str(t) for c, t in sweep[key]["python"]["out"].dtypes.items()} == F.EXPECTED_DTYPES_EMPTY


# ------------------------------------------------------------------------------------------------- the controls
def _red(sweep_ref: dict, ctl: dict) -> list:
    red = []
    for key in CASE_IDS:
        if "input_exc" in ctl[key]:
            continue
        for op in OUTPATHS:
            problems, _ = check_case(key, ctl[key], sweep_ref[key]["python"], op, ctl["__meta__"]["storage"])
            if problems:
                red.append((key, op, "; ".join(problems)))
    return red


@pytest.mark.parametrize("control, path, needle", [
    ("sign", "df.apply", "NaN sign"),          # a planted sign mismatch (zero or NaN)
    ("kindall", "polars->pandas", "phone_clean_pl"),  # a planted missing-value kind mismatch (None -> nan)
])
def test_control_planted_mismatch_turns_the_sweep_red(control, path, needle, sweep, tmp_path):
    ctl = _sweep(tmp_path, control)
    red = _red(sweep, ctl)
    on_path = [x for x in red if x[1] == path]
    print(f"[e2r4 control {control}] RED rows={len(red)} (on {path}: {len(on_path)}); first: {on_path[:1]}")
    assert on_path, f"control {control}: the sweep stayed GREEN"
    assert any(needle in x[2] for x in on_path), on_path[:3]
    if control == "sign":  # zeros flip too (-0.0 vs 0.0: kind, sign, repr), and the pinned ratchets move
        assert any("total[" in x[2] and "(kind, sign, repr)" in x[2] for x in on_path), on_path[:3]
        assert any("pinned" in x[2] for x in on_path), on_path[:3]
