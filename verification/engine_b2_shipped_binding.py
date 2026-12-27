#!/usr/bin/env python3
"""Spine ML L.2 / V-L2 -- the SHIPPING BINDING of `C2TypeRepr.preservationB2` (the B2 missingness fold).

Three legs per pin, never model<->model (LEAN_B1_B2.md §3):
  (L) every `#guard observeRef (<Src>) .<entry> <row> = some (<Obs>)` pin, parsed from C2TypeRepr.lean (count
      pinned: EXPECTED_PINS), and every `#guard shippedMeta (<Src>) .seriesMap = (.<tag>, .<kind>)` pin (the
      writer knob's classification; EXPECTED_META_PINS);
  (S) the pin's column built as a REAL pandas object (Series.map: the Series; applyObject: + an int `i` column and a
      `str` column, so the common row dtype is `object`; applyMasked: + an `i` column of the SAME masked dtype;
      applyNumpy: + a float64 `i` column), observed through the SHIPPED `engine=wasm` (the release `pyths`, the pip
      reader, the emitted batch entry, wasmtime) with the probes of `tests/pythscribe/data_engine/b2_binding_kernels.py` (`kind`, `ident`,
      `half`, `fabs` -- a maths call over the slot, #617; each a value or the exception class) at chunk size 1 AND the default, plus `last_batch_meta` (the
      per-chunk (type_tag, missing_kind) read back from the WRITTEN ColumnDesc, R-A2-7) on every Series.map pin;
  (P) live pandas 3.0.x `engine="python"` (version-asserted: the F9 bind is void on any other pandas) with the
      same probes.
S == L and P == L at every probe of every pin, and S ran the batch entry: at least one entry into the batch invoker
`runtime._Instance.call_batch` (counted at its entry, so a row that raises counts) and no fallback -- for EVERY probe,
an exception pin included (round 2, Codex D2b r1 B2: with E3 a compile refusal falls back to pandas, which raises
the same class). The theorem's domain is the shipped admission (Codex D2b r1 B1): every `#guard cellAdmitted (<Src>)
.<entry> = false  -- refused: <reason>` pin is refused by the shipped engine with that reason (no crossing, no
fallback), and a sweep over small columns of every `Src` constructor x entry finds a reachable cell refused iff
`cellAdmitted` is false.

Anti-vacuity (each runs in the same invocation; the run FAILS if a false world stays green):
  * the pin counts are pinned (a deleted or unparsed pin is a FAIL);
  * PYTHSCRIBE_TEST_FAULT=nan_to_null (pandas' Arrow-export NaN -> null; `nanToNull_stub_fails`) must turn the
    `npFloat64 [1.5, nan] .seriesMap 1` pin RED;
  * PYTHSCRIBE_TEST_FAULT=compile_always_refuses (every compile refused; E3 falls back to pandas) must turn EVERY
    pin RED on the did-not-run check, the exception pins included;
  * under PYTHSCRIBE_REQUIRE_ORACLE=1, `--no-false-worlds` and a missing prerequisite are RED (exit 1);
  * PYTHSCRIBE_TEST_FAULT=per_chunk_null_count (each chunk classified alone; `perChunkInt64_stub_fails`) must
    turn the `maskedInt64 [3, NA] .seriesMap 0` pin RED at k = 1 through `last_batch_meta` (chunk 0 crosses as
    INT64). The output dtype alone cannot see it (whole-column inference gives float64 in both worlds; V-L2).

Pytest drills (the gate's own controls): tests/pythscribe/data_engine/test_engine_b2_binding.py -- the run GREEN with
both false worlds RED, a dropped pin RED (pin count), a falsified pin RED on both the engine and the pandas legs.

Usage: python3.14 verification/engine_b2_shipped_binding.py [--pyths PATH] [--lean PATH] [--no-false-worlds]
Exit 0 GREEN; 1 RED (a mismatch, a vacuous control, a pin-count drift); 2 environment (pandas / pyths missing).
"""
from __future__ import annotations

import argparse
import math
import os
import re
import struct
import sys
import tempfile
import warnings
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
LEAN = HERE / "C2TypeRepr.lean"
KERNELS_DIR = REPO / "tests" / "pythscribe" / "data_engine"  # b2_binding_kernels.py (outside the R3 script roots)
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(KERNELS_DIR))

EXPECTED_PINS = 21
EXPECTED_META_PINS = 6
EXPECTED_ADMIT_PINS = 7  # `#guard cellAdmitted ...` (5 refused cells, 2 admitted controls)
PROBES_RUN = 0  # engine=wasm probe runs (each pin x probe x chunk size), reported so a shrunk run is visible
CHUNKS = (1, None)  # None = the shipped default chunk size
NAN_BITS = 0x7FF8000000000000
NAN_BITS_F = struct.unpack("<d", struct.pack("<Q", NAN_BITS))[0]

PIN_RE = re.compile(r"^#guard observeRef \((?P<src>\.[^)]*\])\) \.(?P<entry>\w+) (?P<row>\d+) = some (?P<obs>.+?)\s*$")
META_RE = re.compile(r"^#guard shippedMeta \((?P<src>\.[^)]*\])\) \.(?P<entry>\w+) = \(\.(?P<tag>\w+), \.(?P<kind>\w+)\)\s*$")
ADMIT_RE = re.compile(r"^#guard cellAdmitted \((?P<src>\.[^)]*\])\) \.(?P<entry>\w+) = (?P<val>true|false)"
                      r"(?:\s+--\s+refused:\s+(?P<reason>[\w-]+))?\s*$")
SRC_RE = re.compile(r"^\.(npFloat64|maskedFloat64|maskedInt64|objFloatNone) \[(.*)\]$")
ENTRIES = ("seriesMap", "applyObject", "applyMasked", "applyNumpy")


# ------------------------------------------------------------------------------------------------ leg L
def _num(t: str) -> int:
    return int(t, 0)


def parse_src(text: str):
    m = SRC_RE.match(text.strip())
    if not m:
        raise ValueError(f"unparsed Src {text!r}")
    ctor, body = m.group(1), m.group(2).strip()
    items = [x.strip() for x in body.split(",")] if body else []
    if ctor == "npFloat64":
        return ctor, tuple(_num(x) for x in items)
    cells = []
    for x in items:
        if x == "none":
            cells.append(None)
        elif x.startswith("some "):
            cells.append(_num(x[5:].strip()))
        else:
            raise ValueError(f"unparsed cell {x!r} in {text!r}")
    return ctor, tuple(cells)


def parse_obs(text: str):
    t = text.strip()
    if t in (".onone", ".ona"):
        return (t[1:],)
    m = re.match(r"^\(\.(oint|ofloat) (-?[0-9a-fx]+|\(-?\d+\))\)$", t)
    if not m:
        raise ValueError(f"unparsed Obs {text!r}")
    return (m.group(1), int(m.group(2).strip("()"), 0))


def lean_pins(lean: Path = LEAN, admits: list | None = None):
    """The observeRef and shippedMeta pins; with `admits` (a list), the `cellAdmitted` pins are appended to it."""
    pins, metas = [], []
    for ln, line in enumerate(lean.read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("#guard observeRef"):
            m = PIN_RE.match(line)
            if not m:
                raise ValueError(f"C2TypeRepr.lean:{ln}: an observeRef pin the harness cannot parse: {line!r}")
            assert m.group("entry") in ENTRIES, line
            pins.append(dict(line=ln, src=parse_src(m.group("src")), entry=m.group("entry"), row=int(m.group("row")),
                             obs=parse_obs(m.group("obs")), text=line))
        elif line.startswith("#guard shippedMeta"):
            m = META_RE.match(line)
            if not m:
                raise ValueError(f"C2TypeRepr.lean:{ln}: a shippedMeta pin the harness cannot parse: {line!r}")
            metas.append(dict(line=ln, src=parse_src(m.group("src")), entry=m.group("entry"), tag=m.group("tag"),
                              kind=m.group("kind"), text=line))
        elif line.startswith("#guard cellAdmitted") and admits is not None:
            m = ADMIT_RE.match(line)
            if not m or (m.group("val") == "false") != bool(m.group("reason")):
                raise ValueError(f"C2TypeRepr.lean:{ln}: a cellAdmitted pin the harness cannot parse (a `false` pin "
                                 f"names its `-- refused: <reason>`): {line!r}")
            admits.append(dict(line=ln, src=parse_src(m.group("src")), entry=m.group("entry"),
                               admitted=m.group("val") == "true", reason=m.group("reason"), text=line))
    return pins, metas


def cell_admitted(src, entry: str) -> bool:
    """`C2TypeRepr.cellAdmitted` + `objHasFloat`, transliterated (cross-checked on every Lean `cellAdmitted` pin)."""
    ctor, cells = src
    if (ctor, entry) in (("npFloat64", "applyMasked"), ("objFloatNone", "applyMasked"), ("maskedFloat64", "applyNumpy"),
                         ("maskedInt64", "applyNumpy"), ("objFloatNone", "applyNumpy")):
        return False
    if ctor == "objFloatNone":
        return any(c is not None and not is_nan_bits(c) for c in cells)
    return True


def is_nan_bits(b: int) -> bool:
    return (b >> 52) & 0x7FF == 0x7FF and b & ((1 << 52) - 1) != 0


def bits_of(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def float_of(b: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", b))[0]


def expected(obs, probe: str):
    """What each probe must give on a row that observes `obs` (the Lean side, computed from the Obs alone)."""
    k = obs[0]
    if probe == "kind":
        if k == "ona":
            return ("exc", "TypeError")  # math.isnan(pd.NA) (D-3 b-min)
        if k == "onone":
            return ("v", 2)
        if k == "oint":
            return ("v", 0)
        return ("v", 1 if is_nan_bits(obs[1]) else 0)
    if probe == "fabs":  # a maths call over the slot: `math.fabs` of the observed value (CPython's conversion)
        if k == "onone":
            return ("exc", "TypeError")
        return ("float", bits_of(math.fabs(obs[1] if k == "oint" else float_of(obs[1]))))
    if k == "oint":
        return ("int", obs[1] if probe == "ident" else obs[1] // 2)
    if k == "ofloat":
        x = float_of(obs[1])
        return ("float", bits_of(x if probe == "ident" else x // 2))
    raise AssertionError(probe)


# ------------------------------------------------------------------------------------------------ leg S/P
def build(pd, np, src, entry: str):
    ctor, cells = src
    n = len(cells)
    if ctor == "npFloat64":
        col = pd.Series(np.array([float_of(b) for b in cells], dtype="float64"))
    elif ctor == "maskedFloat64":
        # values + mask given explicitly: `pd.array([nan], dtype="Float64")` would turn a real NaN into pd.NA, and
        # the pin's `some nanBits` cell is a REAL NaN with mask False (the masked-row NaN->NA rule's witness)
        vals = np.array([NAN_BITS_F if c is None else float_of(c) for c in cells], dtype="float64")
        mask = np.array([c is None for c in cells], dtype=bool)
        col = pd.Series(pd.arrays.FloatingArray(vals, mask))
        assert col.array._mask.tolist() == mask.tolist(), (col.array._mask, mask)
    elif ctor == "maskedInt64":
        col = pd.Series(pd.array(list(cells), dtype="Int64"))
    else:
        col = pd.Series([None if c is None else float_of(c) for c in cells], dtype=object)
    if ctor in ("npFloat64", "maskedFloat64"):  # a NaN is a VALUE here: the column must carry the pin's exact bits
        data = col.to_numpy() if ctor == "npFloat64" else col.array._data
        got = [bits_of(v) for v, c in zip(data, cells) if c is not None]
        assert got == [c for c in cells if c is not None], (got, cells)
    if entry == "seriesMap":
        return col, None
    if entry == "applyObject":
        df = pd.DataFrame({"x": col, "i": np.arange(n, dtype="int64"), "s": ["a"] * n})
        want = "object"
    elif entry == "applyMasked":
        df = pd.DataFrame({"x": col, "i": pd.array(list(range(n)), dtype=str(col.dtype))})
        want = str(col.dtype)
    else:
        df = pd.DataFrame({"x": col, "i": np.arange(n, dtype="float64")})
        want = "float64"
    C = str(df.iloc[0].dtype)  # D-1's common row dtype, as pandas itself forms the row
    assert C == want, (entry, C, want)
    return df, C


def outcome(fn, row: int, lane: str | None):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = fn()
    except Exception as e:  # noqa: BLE001 -- the exception class IS the observation
        return ("exc", type(e).__name__)
    v = r.tolist()[row]
    if lane == "kind":
        return ("v", v)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return ("other", repr(v))
    if isinstance(v, int):
        return ("int", v)
    return ("float", bits_of(v))


def probes_for(pin):
    """(probe, kernel-name suffix) pairs that apply to the pin's row; value probes only on a value row, and on a
    Series.map pin only where every row of the column is a value (else another row's None decides the call)."""
    k = pin["obs"][0]
    out = [("kind", None)]
    if k in ("oint", "ofloat"):
        suffix = "i" if k == "oint" else "f"
        ctor, cells = pin["src"]
        whole_valued = ctor in ("npFloat64", "maskedFloat64", "maskedInt64") or all(c is not None for c in cells)
        if pin["entry"] != "seriesMap" or whole_valued:
            out += [("ident", suffix), ("half", suffix), ("fabs", suffix)]
        elif ctor == "objFloatNone":
            out += [("ident", "fo")]
    elif k == "onone":  # a `None` row: the maths call raises TypeError (the row kernel probes only this row)
        out += [("fabs", "o")]
    return out


class _Crossings:
    """Counts entries into THE batch invoker (`pythscribe.runtime._Instance.call_batch`, the one caller of a
    `__pyths_batch_*` export) -- at its ENTRY, so a batch whose row raises (an exception pin) counts too. A pin's
    probe only binds the shipped engine if it crossed (Codex D2b r1 B2: with E3 a compile refusal falls back to
    pandas, which raises the same exception class, so the exception alone proves nothing)."""

    def __init__(self):
        self.n = 0

    def __enter__(self):
        from pythscribe import runtime as R

        self._real = real = R._Instance.call_batch
        me = self

        def counting(inst, fn_name, *a, **kw):
            if str(fn_name).startswith("__pyths_batch_"):
                me.n += 1
            return real(inst, fn_name, *a, **kw)

        R._Instance.call_batch = counting
        return self

    def __exit__(self, *exc):
        from pythscribe import runtime as R

        R._Instance.call_batch = self._real
        return False


def _with_env(env: dict, fn):
    saved = {v: os.environ.get(v) for v in env}
    try:
        for v, x in env.items():
            if x is None:
                os.environ.pop(v, None)
            else:
                os.environ[v] = x
        return fn()
    finally:
        for v, x in saved.items():
            if x is None:
                os.environ.pop(v, None)
            else:
                os.environ[v] = x


def shipped_call(udf, call, row: int, lane, fault: str | None, k=None):
    """One engine=wasm call: (outcome, crossed, fell_back, meta, refusal_reason)."""
    from pythscribe.decorators import WasmEngineRefusal

    def go():
        before, fb = udf.fallbacks, udf.fallbacks
        reason = None
        with _Crossings() as cx:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    r = call()
                got = outcome(lambda: r, row, lane)
            except WasmEngineRefusal as e:
                got, reason = ("exc", type(e).__name__), getattr(e, "reason", None)
            except Exception as e:  # noqa: BLE001 -- the exception class IS the observation
                got = ("exc", type(e).__name__)
        return got, cx.n, udf.fallbacks != fb, list(udf.last_batch_meta), reason

    return _with_env({"PYTHSCRIBE_ENGINE_CHUNK_ROWS": str(k) if k else None, "PYTHSCRIBE_TEST_FAULT": fault}, go)


def run_world(pd, np, pins, metas, fault: str | None) -> list[str]:
    """Every pin through S and P; returns the list of RED lines (empty = GREEN)."""
    import b2_binding_kernels as K
    from pythscribe import wasm
    from pythscribe.data import engine as E, layout as L

    tag_of = {"f64": L.FLOAT64, "i64": L.INT64}
    kind_of = {"none_possible": L.NONE_POSSIBLE, "asNone": L.AS_NONE, "asNanFloat": L.AS_NAN_FLOAT,
               "asPdNA": L.AS_PD_NA}
    meta_of = {(m["src"], m["entry"]): (tag_of[m["tag"]], kind_of[m["kind"]]) for m in metas}
    red: list[str] = []
    global PROBES_RUN
    for pin in pins:
        obj, C = build(pd, np, pin["src"], pin["entry"])
        i = pin["row"]
        for probe, suffix in probes_for(pin):
            name = probe if suffix is None else f"{probe}_{suffix}"
            want = expected(pin["obs"], probe) if suffix != "fo" else expected(pin["obs"], probe)
            if pin["entry"] == "seriesMap":
                f = getattr(K, name)
                call_w = lambda f=f: obj.map(f, engine=wasm)  # noqa: E731
                call_p = lambda f=f: obj.map(f)  # noqa: E731
            else:
                f = getattr(K, "r" + name)
                call_w = lambda f=f: obj.apply(f, axis=1, engine=wasm, args=(i,))  # noqa: E731
                call_p = lambda f=f: obj.apply(f, axis=1, args=(i,))  # noqa: E731
            lane = "kind" if probe == "kind" else None
            got_p = outcome(call_p, i, lane)  # leg P: live pandas engine="python", never under a fault
            if got_p != want:
                red.append(f"RED[P] {pin['text']}  probe={name}: pandas engine=python gives {got_p}, the Lean pin "
                           f"{want} (F9: observeRef is not faithful here)")
            for k in CHUNKS:
                udf = E.udf_for(f)
                got_s, crossed, fell_back, meta, _ = shipped_call(udf, call_w, i, lane, fault, k)
                PROBES_RUN += 1
                ran = crossed > 0 and not fell_back
                where = f"k={k or 'default'}" + (f" fault={fault}" if fault else "")
                if got_s != want:
                    red.append(f"RED[S] {pin['text']}  probe={name} {where}: engine=wasm gives {got_s}, the Lean pin {want}")
                if not ran:  # EVERY probe, an exception pin included: a fallback never satisfies a pin
                    red.append(f"RED[S] {pin['text']}  probe={name} {where}: the batch entry did not run "
                               f"({crossed} crossings, fallback={fell_back}): the probe is vacuous")
                if pin["entry"] == "seriesMap" and ran and got_s[0] != "exc":  # a raised batch publishes no meta
                    key = (pin["src"], "seriesMap")
                    if key not in meta_of:
                        red.append(f"RED[L] {pin['text']}: no `#guard shippedMeta` pin for this Series.map column")
                    elif not meta or any(tuple(m) != meta_of[key] for m in meta):
                        red.append(f"RED[S] {pin['text']}  probe={name} {where}: last_batch_meta {meta} != the Lean "
                                   f"shippedMeta {meta_of[key]} on every chunk")
    return red


def build_any(pd, np, src, entry):
    """The REAL pandas object of a cell, or None when no pandas object reaches it. `build` asserts the pin's frame;
    here the frame is formed the way each entry's common row dtype C arises, and the cell exists only if pandas
    forms exactly that C: applyObject -- + an int64 and a str column (C object); applyMasked -- + a column of the
    masked dtype of the source's kind (Float64 for a float/object source, Int64 for an int one: C must come out
    masked); applyNumpy -- + a float64 column (C must come out numpy)."""
    ctor, cells = src
    try:
        col, _ = build(pd, np, src, "seriesMap")
    except AssertionError:
        return None
    if entry == "seriesMap":
        return col, None
    n = len(cells)
    if entry == "applyObject":
        df = pd.DataFrame({"x": col, "i": np.arange(n, dtype="int64"), "s": ["a"] * n})
        ok = lambda C: C == "object"  # noqa: E731
    elif entry == "applyMasked":
        df = pd.DataFrame({"x": col, "i": pd.array(list(range(n)), dtype="Int64" if ctor == "maskedInt64" else "Float64")})
        ok = lambda C: C in ("Int64", "Float64")  # noqa: E731
    else:
        df = pd.DataFrame({"x": col, "i": np.arange(n, dtype="float64")})
        ok = lambda C: C in ("int64", "float64")  # noqa: E731
    C = str(df.iloc[0].dtype)
    return (df, C) if ok(C) else None


def admission_world(pd, np, admits) -> tuple[list[str], int]:
    """The theorem's domain IS the shipped admission (Codex D2b r1 B1). (a) every Lean `cellAdmitted` pin agrees with
    the transliteration, and every `false` pin's cell is REFUSED by the shipped engine with the pinned reason, with no
    crossing and no fallback; (b) a sweep over small columns of every `Src` constructor x every entry: a cell real
    pandas can build is refused by the shipped engine iff `cell_admitted` is False, and an admitted one crosses."""
    import b2_binding_kernels as K
    from pythscribe import wasm
    from pythscribe.data import engine as E

    red, n = [], 0

    def probe(obj, entry):
        f = K.kind if entry == "seriesMap" else K.rkind
        call = (lambda: obj.map(f, engine=wasm)) if entry == "seriesMap" else \
            (lambda: obj.apply(f, axis=1, engine=wasm, args=(0,)))
        return shipped_call(E.udf_for(f), call, 0, "kind", None)

    for a in admits:
        if cell_admitted(a["src"], a["entry"]) != a["admitted"]:
            red.append(f"RED[A] {a['text']}: the transliterated cellAdmitted gives {not a['admitted']}")
        built = build_any(pd, np, a["src"], a["entry"])
        if built is None:
            red.append(f"RED[A] {a['text']}: no pandas object reaches this cell (pin an unreachable cell elsewhere)")
            continue
        got, crossed, fell_back, _, reason = probe(built[0], a["entry"])
        n += 1
        if a["admitted"]:
            if got[1] == "WasmEngineRefusal" or not crossed or fell_back:
                red.append(f"RED[A] {a['text']}: admitted, but the shipped engine gives {got} reason={reason} "
                           f"({crossed} crossings, fallback={fell_back})")
        elif got != ("exc", "WasmEngineRefusal") or reason != a["reason"] or crossed or fell_back:
            red.append(f"RED[A] {a['text']}: excluded, but the shipped engine gives {got} reason={reason!r} "
                       f"({crossed} crossings, fallback={fell_back}); the pin says refused {a['reason']!r}")
    one = struct.unpack("<Q", struct.pack("<d", 1.5))[0]
    alphabet = {"npFloat64": [one, NAN_BITS, 0x8000000000000000], "maskedFloat64": [one, NAN_BITS, None],
                "maskedInt64": [3, -(2 ** 63), None], "objFloatNone": [one, NAN_BITS, None]}
    for ctor, alpha in alphabet.items():
        cols = [(c,) for c in alpha] + [(c, d) for c in alpha for d in alpha]
        for cells in cols:
            for entry in ENTRIES:
                built = build_any(pd, np, (ctor, cells), entry)
                adm = cell_admitted((ctor, cells), entry)
                if built is None:
                    if adm:
                        red.append(f"RED[A] sweep {ctor} {cells} .{entry}: admitted by cellAdmitted but no pandas "
                                   f"object reaches it")
                    continue
                got, crossed, fell_back, _, reason = probe(built[0], entry)
                n += 1
                refused = got == ("exc", "WasmEngineRefusal")
                if adm == refused or (adm and (not crossed or fell_back)):
                    red.append(f"RED[A] sweep {ctor} {cells} .{entry}: cellAdmitted={adm}, shipped gives {got} "
                               f"reason={reason!r} ({crossed} crossings, fallback={fell_back})")
    return red, n


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pyths", default=os.environ.get("PYTHSCRIBE_PYTHS")
                    or str(REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths")))
    ap.add_argument("--no-false-worlds", action="store_true", help="skip the false-world controls (debug only; RED "
                    "under PYTHSCRIBE_REQUIRE_ORACLE=1)")
    ap.add_argument("--lean", default=str(LEAN), help="the Lean source to read the pins from (the drills pass a mutated "
                    "copy; the gate reads verification/C2TypeRepr.lean)")
    a = ap.parse_args(argv)
    require = os.environ.get("PYTHSCRIBE_REQUIRE_ORACLE") == "1"
    env_rc = 1 if require else 2  # under the required gate a missing prerequisite is RED, never a skip
    try:
        import numpy as np
        import pandas as pd
    except ImportError as e:
        print(f"engine-b2-binding: ENVIRONMENT: {e} (pandas 3.0.x is required)")
        return env_rc
    if not pd.__version__.startswith("3.0."):
        print(f"engine-b2-binding: ENVIRONMENT: pandas {pd.__version__}; the F9 bind needs pandas 3.0.x")
        return env_rc
    if not Path(a.pyths).is_file():
        print(f"engine-b2-binding: ENVIRONMENT: no release pyths at {a.pyths}")
        return env_rc
    os.environ["PYTHSCRIBE_PYTHS"] = a.pyths
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    os.environ.pop("PYTHSCRIBE_TEST_COMPILER_FAULT", None)
    os.environ.pop("PYTHSCRIBE_TEST_FAULT", None)
    os.environ.setdefault("PYTHSCRIBE_CACHE", tempfile.mkdtemp(prefix="b2bind-"))

    admits: list = []
    pins, metas = lean_pins(Path(a.lean), admits)
    fails = []
    if require and a.no_false_worlds:
        fails.append("RED --no-false-worlds under PYTHSCRIBE_REQUIRE_ORACLE=1: the false worlds are mandatory")
    if len(admits) != EXPECTED_ADMIT_PINS:
        fails.append(f"RED admission pin count: {len(admits)} `#guard cellAdmitted` pins, EXPECTED_ADMIT_PINS = "
                     f"{EXPECTED_ADMIT_PINS}")
    if len(pins) != EXPECTED_PINS:
        fails.append(f"RED pin count: {len(pins)} `#guard observeRef` pins in C2TypeRepr.lean, EXPECTED_PINS = "
                     f"{EXPECTED_PINS}")
    if len(metas) != EXPECTED_META_PINS:
        fails.append(f"RED meta pin count: {len(metas)} `#guard shippedMeta` pins, EXPECTED_META_PINS = "
                     f"{EXPECTED_META_PINS}")
    print(f"engine-b2-binding: pandas {pd.__version__}, numpy {np.__version__}; {len(pins)} observeRef pins, "
          f"{len(metas)} shippedMeta pins; chunk sizes {[k or 'default' for k in CHUNKS]}")
    green = run_world(pd, np, pins, metas, None)
    fails += green
    print(f"  shipped world: {'GREEN' if not green else f'{len(green)} RED'} ({PROBES_RUN} engine=wasm probe runs, "
          f"every one crossing the batch entry with no fallback)")
    adm_red, adm_n = admission_world(pd, np, admits)
    fails += adm_red
    print(f"  admission (theorem domain == shipped admission): {'GREEN' if not adm_red else f'{len(adm_red)} RED'} "
          f"({len(admits)} cellAdmitted pins + sweep; {adm_n} engine=wasm calls)")
    if not a.no_false_worlds:
        controls = [("nan_to_null", lambda r: "npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .seriesMap 1 " in r),
                    ("per_chunk_null_count",
                     lambda r: "maskedInt64 [some 3, none]) .seriesMap 0 " in r and "k=1" in r and "last_batch_meta" in r)]
        # Codex D2b r1 B2's control: every compile refused (E3 falls back to pandas by default) -> EVERY pin RED on
        # the did-not-run check, the exception pins (whose pandas fallback raises the expected class) by name
        exc_pins = [p for p in pins if expected(p["obs"], "kind")[0] == "exc"]
        reds = run_world(pd, np, pins, metas, "compile_always_refuses")
        not_red = [p["text"] for p in pins if not any(p["text"] in r and "did not run" in r for r in reds)]
        if not exc_pins or not_red:
            fails.append(f"RED control compile_always_refuses: {len(not_red)} pins stayed GREEN under a forced compile "
                         f"refusal + fallback (e.g. {not_red[:1]}); {len(exc_pins)} exception pins")
        else:
            print(f"  false world compile_always_refuses: RED as required (all {len(pins)} pins, the {len(exc_pins)} "
                  f"exception pins included, on 'the batch entry did not run')")
        for fault, hit in controls:
            reds = run_world(pd, np, pins, metas, fault)
            if any(r.startswith("RED[P]") for r in reds):
                fails.append(f"RED control {fault}: the pandas leg moved under a pip fault (the fault leaked)")
            if any(hit(r) for r in reds):
                print(f"  false world {fault}: RED as required ({len(reds)} RED lines, e.g. {next(r for r in reds if hit(r))})")
            else:
                fails.append(f"RED control {fault}: the false world stayed GREEN at its witness pin (vacuous binding)")
    for f in fails:
        print("  " + f)
    print("engine-b2-binding: " + ("GREEN" if not fails else f"FAILED ({len(fails)})"))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
