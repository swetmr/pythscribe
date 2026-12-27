"""E2 generated edge sweep (plan `PLAN_e2splice.md` section 5): number to text on the engine path vs CPython 3.14.7.

The case space is GENERATED, never hand-picked:
  forms      str(v), f"{v}", f"{v!r}", repr(v), format(v, spec), f"{v:spec}", and the `%` operator (expected: the keyed
             refusal `str-form-not-admitted` on every cell; a `%` cell that compiles is a defect)
  specs      from `Python/formatter_unicode.c:parse_internal_render_format_spec`'s grammar
             [[fill]align][sign]['z']['#']['0'][width][grouping]['.' precision][type], type over d n b o x X c e E f
             F g G % and none: every single-axis variation of a base per type, plus a seeded pairwise sample
  values     the cloud_rules catalogue per lane (int / float / bool), missing values on the slot paths
  paths      Series.map (K1 element), DataFrame.apply(axis=1) row field (K2: the NumPy scalar pandas hands over),
             polars map_batches, udf.scalar (with the route observable), a numeric signature whose body builds the
             text (len(...), == text), a parameter used twice
  observable value AND type, the exception class AND message, the refusal reason.
Each cell is EQUAL, EQUAL_RAISE, or REFUSED(<reason>); anything else is DIFF (a defect, never pinned).

The full run's command line is `plans/e2splice/run_sweep.py`; `test_e2_format_sweep.py` runs a reduced spec set.
"""
from __future__ import annotations

import importlib.util
import itertools
import json
import math
import os
import random
import sys
import tempfile
import warnings
from pathlib import Path

TYPES = ["", "d", "n", "b", "o", "x", "X", "c", "e", "E", "f", "F", "g", "G", "%"]
FILL_ALIGN = ["", "<", ">", "^", "=", "*<", "0>", "x^"]
SIGN = ["", "+", "-", " "]
WIDTH = ["", "1", "8", "012"]
GROUP = ["", ",", "_"]
PREC = ["", ".0", ".3", ".17"]

# the shared judge (`engine_math_sweep`) imports the suite's helpers (`m3_common` -> `tests/pythscribe/_jit_cache`)
for _p in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[1]):
    if str(_p) not in sys.path:
        sys.path.append(str(_p))


FLOATS = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 2.0 ** 53, 2.0 ** 53 + 2, 1e300, 5e-324, 1e16, 123.456, 1e-7,
          float("inf"), float("-inf"), float("nan"), -abs(float("nan")), -1.2345678901234567e-300]
INTS = [0, 1, -1, 7, 255, 2 ** 53, 2 ** 53 + 1, 2 ** 63 - 1, -2 ** 63, 1234567]
BOOLS = [True, False]
VALUES = {"float": FLOATS, "int": INTS, "bool": BOOLS}


def gen_specs(max_specs: int | None = None, seed: int = 20261114) -> list[str]:
    """Every single-axis variation of the base `<type>` per type, then a seeded pairwise sample of the full grammar."""
    out: list[str] = []
    for t in TYPES:
        out.append(t)
        for fa in FILL_ALIGN[1:]:
            out.append(f"{fa}10{t}")
        for s in SIGN[1:]:
            out.append(f"{s}{t}")
        out += [f"z{t}", f"#{t}", f"0{t}", f"08{t}"]
        for w in WIDTH[1:]:
            out.append(f"{w}{t}")
        for g in GROUP[1:]:
            out.append(f"{g}{t}")
        for p in PREC[1:]:
            out.append(f"{p}{t}")
    rng = random.Random(seed)
    for _ in range(160):
        fa, s, z, h, zero, w, g, p, t = (rng.choice(FILL_ALIGN), rng.choice(SIGN), rng.choice(["", "z"]),
                                         rng.choice(["", "#"]), rng.choice(["", "0"]), rng.choice(WIDTH),
                                         rng.choice(GROUP), rng.choice(PREC), rng.choice(TYPES))
        out.append(f"{fa}{s}{z}{h}{zero}{w}{g}{p}{t}")
    seen, uniq = set(), []
    for x in out:
        if x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq[:max_specs] if max_specs else uniq


def forms(spec_list: list[str]) -> list[tuple[str, str]]:
    """(form id, body expression over `v`)."""
    out = [("str", "str(v)"), ("fstr", 'f"{v}"'), ("fstr_r", 'f"{v!r}"'), ("repr", "repr(v)"),
           ("format0", "format(v)")]
    for i, sp in enumerate(spec_list):
        out.append((f"format:{sp}", f"format(v, {sp!r})"))
        if "{" not in sp and "}" not in sp and '"' not in sp and "'" not in sp:
            out.append((f"fspec:{sp}", 'f"{v:' + sp + '}"'))
    for p in ("%d", "%f", "%s", "%r", "%.2f"):
        out.append((f"percent:{p}", f'"{p}" % v'))
    return out


def cpython(fn, args):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = fn(*args)
        return ("ok", type(r).__name__, r)
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e).__name__, str(e))


def same(a, b) -> bool:
    """The shared bit-exact judge (`engine_math_sweep.same_outcome`)."""
    from engine_math_sweep import same_outcome

    return same_outcome(a, b)


def write_kernels(cells, d: Path):
    """One module, one def per cell (the engine compiles each def's OWN located source)."""
    lines = ["from __future__ import annotations\n"]
    for c in cells:
        lines.append(c["src"])
    p = d / "e2sweep_kernels.py"
    p.write_text("\n\n".join(lines), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("e2sweep_kernels", p)
    m = importlib.util.module_from_spec(spec)
    sys.modules["e2sweep_kernels"] = m
    spec.loader.exec_module(m)
    return m


def build_cells(paths: list[str], max_specs: int | None):
    specs = gen_specs(max_specs)
    fs = forms(specs)
    sample = set(gen_specs(None)[::7])  # the reduced spec set the non-map paths run
    cells = []
    n = 0
    for (fid, expr), lane in itertools.product(fs, ["float", "int", "bool"]):
        spec_part = fid.split(":", 1)[1] if ":" in fid else ""
        for path in paths:
            if path != "map" and fid.startswith(("format:", "fspec:")) and spec_part not in sample:
                continue
            if path in ("numeric", "row_numeric", "numeric_doc", "numeric_bare", "numeric_tuple") and fid != "str":  # one numeric twin per lane
                continue
            if path == "slot" and fid not in ("str", "fstr", "format0", "repr", "fspec:.2f", "fspec:>10"):
                continue
            n += 1
            name = f"k{n}"
            if path == "map" or path == "polars" or path == "scalar":
                src = f"def {name}(v: {lane}) -> str:\n    return {expr}\n"
            elif path == "row":
                src = f"def {name}(row) -> str:\n    v = row['a']\n    return {expr}\n"
            elif path == "body":
                src = f"def {name}(v: {lane}) -> int:\n    return len({expr})\n"
            elif path == "twice":
                src = f"def {name}(v: {lane}) -> str:\n    return {expr} + '|' + {expr}\n"
            elif path == "scalar_body":  # udf.scalar of a numeric signature whose body builds the text (its export)
                src = f"def {name}(v: {lane}) -> int:\n    return len({expr})\n"
            elif path == "fold":  # a body `str | None` local: its `is None` must not be folded (E2.2a S2)
                src = (f"def {name}(v: {lane}) -> int:\n    s = {expr} if v > 0 else None\n"
                       f"    return -1 if s is None else len(s)\n")
            elif path == "slot":  # a missing-value slot (an object column with None) used directly in the form
                src = f"def {name}(v: {lane}) -> str:\n    return {expr}\n"
            elif path == "numeric":  # the numeric twin: no text in the body; the module digest is an observable
                src = f"def {name}(v: {lane}) -> {lane}:\n    return v\n"
            elif path == "numeric_doc":  # a docstring is not an executed str value (`codegen_function_body`)
                src = f'def {name}(v: {lane}) -> {lane}:\n    """doc"""\n    return v\n'
            elif path == "numeric_bare":  # a bare string statement mid-body evaluates nothing (`codegen_stmt_expr`)
                src = f'def {name}(v: {lane}) -> {lane}:\n    w = v\n    "bare"\n    return w\n'
            elif path == "numeric_tuple":  # a tuple is not a str value
                src = f"def {name}(v: {lane}) -> {lane}:\n    t = (v, v)\n    return t[0]\n"
            elif path == "row_numeric":  # its K2 twin: a field KEY is the host's lookup, never a str value (W1)
                src = f"def {name}(row) -> {lane}:\n    return row['a']\n"
            else:
                raise ValueError(path)
            cells.append({"name": name, "form": fid, "lane": lane, "path": path, "src": src})
    return cells


ROUTE = {}


def scalar_route(fn, v):
    """`udf.scalar` with the route observable (plan E2.2b item 4): the `python_fn` tripwire must stay 0 for a value
    (one oracle replay is allowed for a raise, V-R3-2)."""
    import functools

    from pythscribe.data import engine as E

    u = E.udf_for(fn, fallback="raise")
    if fn.__name__ not in ROUTE:
        u.kernel([type(v).__name__])  # compile from the UDF's own source BEFORE the tripwire wraps it
        calls = []
        ROUTE[fn.__name__] = calls
    calls = ROUTE[fn.__name__]
    n0 = len(calls)
    from e2_helpers import CodeRuns

    runs = CodeRuns(fn)  # the Python executions of the UDF's own code (not a `python_fn` wrapper: E3 records)
    try:
        with runs:
            r = u(v)
    except BaseException:
        calls.extend(runs.calls)
        if len(calls) - n0 > 1:
            raise AssertionError(f"route: {len(calls) - n0} Python runs for one raising call") from None
        raise
    calls.extend(runs.calls)
    if len(calls) != n0:
        raise AssertionError(f"route: the value came from Python ({len(calls) - n0} python_fn calls)")
    return r


def run_cell(m, c):
    import numpy as np
    import pandas as pd

    from pythscribe import wasm

    fn = getattr(m, c["name"])
    vals = VALUES[c["lane"]]
    strict = wasm(fallback="raise")
    dtype = {"float": "float64", "int": "int64", "bool": "bool"}[c["lane"]]
    path = c["path"]
    want = [cpython(fn, (v,)) if path not in ("row", "row_numeric") else None for v in vals]
    rows = []

    def engine_one(v):
        if path == "slot":
            r = tuple(pd.Series([v, None], dtype=object).map(fn, engine=strict).tolist())
        elif path in ("map", "body", "twice", "fold", "numeric", "numeric_doc", "numeric_bare", "numeric_tuple"):
            r = pd.Series([v], dtype=dtype).map(fn, engine=strict).tolist()[0]
        elif path == "polars":
            import polars as pl

            r = wasm(fn, fallback="raise")(pl.Series("v", [v])).to_list()[0]
        elif path in ("scalar", "scalar_body"):
            r = scalar_route(fn, v)
        elif path in ("row", "row_numeric"):
            df = pd.DataFrame({"a": np.array([v], dtype=dtype), "b": np.array([0], dtype=dtype)})
            r = df.apply(fn, axis=1, engine=strict).tolist()[0]
        return r

    for v, w in zip(vals, want):
        if path == "slot":
            w = ("ok", "tuple", tuple(pd.Series([v, None], dtype=object).map(fn).tolist())) if w[0] == "ok" else w
        if path in ("row", "row_numeric"):
            df = pd.DataFrame({"a": np.array([v], dtype=dtype), "b": np.array([0], dtype=dtype)})
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    rr = df.apply(fn, axis=1).tolist()[0]
                w = ("ok", type(rr).__name__, rr)
            except Exception as e:  # noqa: BLE001
                w = ("raise", type(e).__name__, str(e))
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                g = engine_one(v)
            got = ("ok", type(g).__name__, g)
        except Exception as e:  # noqa: BLE001
            reason = getattr(e, "reason", None)
            from pythscribe.decorators import WasmEngineRefusal

            if isinstance(e, WasmEngineRefusal) and reason is not None:
                # a keyed refusal (loud): at compile time it decides the whole cell; at data time (a lane the
                # path does not model, a row-dtype rule) it decides this value
                key = "str-form-not-admitted" if "str-form-not-admitted" in str(e) else reason
                if "cannot be compiled" in str(e):
                    return [{"verdict": "REFUSED", "reason": key, "detail": str(e)[:300]}]
                rows.append({"verdict": "REFUSED", "reason": key, "value": repr(v), "detail": str(e)[:300]})
                continue
            got = ("raise", type(e).__name__, str(e))
        if same(got, w):
            row = {"verdict": "EQUAL" if w[0] == "ok" else "EQUAL_RAISE", "value": repr(v)}
            if path in ("numeric", "row_numeric", "numeric_doc", "numeric_bare", "numeric_tuple"):  # the module bytes are part of the observable (= main's)
                import hashlib

                from pythscribe.data import engine as E

                u = E.udf_for(fn, fallback="raise")
                ks = list(getattr(u, "_kernels", {}).values())
                row["sha"] = ",".join(sorted(hashlib.sha256(k.bytes).hexdigest()[:16] for k in ks
                                             if hasattr(k, "bytes")))
            rows.append(row)
        else:
            rows.append({"verdict": "DIFF", "value": repr(v), "got": repr(got)[:300], "want": repr(w)[:300]})
    return rows


def main(argv):
    out = argv[1]
    paths = ["map", "row", "polars", "scalar", "body", "twice", "scalar_body", "fold", "numeric", "row_numeric", "numeric_doc", "numeric_bare", "numeric_tuple", "slot"]
    max_specs = None
    for a in argv[2:]:
        if a.startswith("--paths="):
            paths = a.split("=", 1)[1].split(",")
        elif a.startswith("--max-specs="):
            max_specs = int(a.split("=", 1)[1])
    cells = build_cells(paths, max_specs)
    d = Path(tempfile.mkdtemp(prefix="e2sweep"))
    sys.path.insert(0, str(d))
    m = write_kernels(cells, d)
    res = []
    for c in cells:
        rows = run_cell(m, c)
        for r in rows:
            res.append({k: c[k] for k in ("form", "lane", "path")} | r)
    Path(out).write_text(json.dumps(res, indent=0), encoding="utf-8")
    from collections import Counter

    cnt = Counter(r["verdict"] for r in res)
    pct = [r for r in res if r["form"].startswith("percent:") and r["verdict"] != "REFUSED"]
    print(f"cells {len(cells)} rows {len(res)} {dict(cnt)} percent-not-refused {len(pct)}")
    return 0


