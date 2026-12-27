"""nanprop (owner Q-nanprop-1 = B, 2026-11-06; spine I-13 / IC-5 as amended): the generated NaN-sign sweep as a gate.

The generator is `nanprop_sweep.py` (its docstring: the op tables read from the code, the operand catalogue, the
paths, the observables and the classes). This module runs it through the SHIPPED paths and binds its verdicts:

  * every PROPAGATION and EXACT cell equals CPython 3.14.7 on every lane through THE shared exact judge
    (`tests/sweep_judge/`, nanprop r5: the observed qualified type, repr, str, f64 bits, `==` / hash, `is`, the
    missing kind, a raise's type and FULL message and args, the engine lanes' dtype), except the committed non-pass
    verdicts (a loud refusal, a D-1 NumPy-scalar cell, and a classified pre-existing RED family below);
  * every FRESH-RUNTIME / FRESH-FOLDED / BOTH-NaN / PENDING-CRM cell equals its committed per-arch pin
    (`nanprop_pins_<arch>.json`);
  * IC-5 as worded (nanprop r3): a FRESH-RUNTIME NaN (computed from runtime values) equals CPython's on every lane
    (the host CPU's NaN); a FRESH-FOLDED NaN (literals only) equals CPython's on the engine and JS lanes and is
    CPython's or binaryen's canonical +nan on the server / browser artifacts; the one documented exception is the
    NaN float `%` / `//` create from an infinite dividend, which CPython takes from the C library's `fmod` (the
    Windows UCRT: the dividend's sign) and the engine's WebAssembly lanes give as the CPU's default on every host
    (`_fmod_nan.documented_fresh`, docs/known-limitations.md; the cells stay pinned per arch);
  * the gates that require every NaN cell of a kernel to pass accept a BOTH-NaN cell of an operation on the owner's
    two-NaN list only through THE shared two-NaN judge (`documented_two_nan`: the engine's NaN in the list's engine
    row, CPython's measured NaN in this host's row; the MSVC build of CPython returns the second NaN of `+`);
  * `float('-nan')` and its spellings (the str-to-float leg) are PROPAGATION cells on every lane;
  * the sweep is not vacuous: the op set covers the code's tables and each lane checks a floor of compiled cells;
  * nanprop r4 (Codex r3): the surface is CPython's by introspection, cross-checked against the compiler's tables
    (every member of either a classified row); the subnormal witness `-5e-324` on every lane; the int / bool siblings
    never take the float sign path; the NumPy element (`nparray`) and `np.float64` / float-subclass paths;
  * nanprop r6 (Opus r5): NO inexact exemption. A failing EXACT / PROPAGATION cell is RED unless it is a known RED
    pinned with its EXACT observation and a reason (`nanprop_sweep.RED_REASONS`: EXC-MESSAGE, JS-EXC-CLASS, IDENTITY,
    JS-MATH, I64-OVERFLOW, GLUE-TWIN-MATH; each the same on main, each a backlog entry; nanprop r8 retracted
    JS-NAN-MOD / JS-COMPLEX-NAN as judge artifacts): another
    observation, or a pass, is RED (`pinned_red`, `pin_diffs`); the warm-call SHIM lanes (`shim`, `shimc`: the
    settleCall hosts, every cell called `SHIM_CALLS` times); the judge sees inside containers and complex values;
  * nanprop r5 (Codex r4): the V8-GLUE exemption is GONE (its cells were a real regression: the glue's array-literal
    argument record, fixed in the bridge, `test_glue_nan_record.py`); the r4 pass-to-fail rows pass on both V8 lanes;
    the operands are the GENERATED catalogue (`catalogue_floats`: 0.5 / -0.5 / 1.0 / -1.0 / 1e300 / -1e300 / ...) and
    every op sees every catalogue value in every position (the covering cross); the witness `-x` on 0.5 is -0.5 on
    every lane; the verdicts are the shared judge's (a judge stub that accepts everything turns mutants green).

Paired controls (each RED under its mutation; plus the judge controls: a substituted `ValueError('incorrect message')`,
the message substitution on every passing live raise cell, a dropped catalogue value, the judge stub; the judge's own
mutation self-test is `tests/sweep_judge/test_sweep_judge.py`):
  * `nan_canonicalization_on` (PYTHSCRIBE_TEST_FAULT): the pre-amendment engine (Cranelift NaN canonicalization ON)
    -> the PROPAGATION rows of every wasmtime lane go RED;
  * `f64_sign_opcodes` (the test-faults `pyths --test-fault`): float `-x` / `abs(x)` emitted as the bare `f64.neg`
    / `f64.abs` again, which binaryen `-Os` and Cranelift rewrite around -> the composite PROPAGATION rows go RED.

Re-pin (an intended change only): the `run` then `report --write-pins nanprop_pins_<arch>.json` commands in
`nanprop_sweep.py`'s docstring, and say why in the commit.
"""
from __future__ import annotations

import json
import os
import platform
import re
import struct
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "conformance"))
sys.path.insert(0, str(HERE.parents[2] / "tests"))

import nanprop_sweep as N  # noqa: E402
import sweep_judge as J  # noqa: E402 -- THE shared exact sweep judge
import spawn  # noqa: E402
from conftest import gate  # noqa: E402
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (a short root, never tmp_path)
from _fmod_nan import documented_fresh  # noqa: E402 -- THE documented fmod NaN (docs/known-limitations.md)
import engine_math_sweep as E  # noqa: E402 -- THE two-NaN judge (`two_nan_verdict`, the owner's documented list)
from m3_common import REPO, faults_pyths  # noqa: E402

PINS = HERE / f"nanprop_pins_{platform.machine()}.json"
LANES = ("map", "apply", "polars", "server", "browser", "js")
WASM_LANES = ("map", "apply", "polars", "server", "browser")
# the floor of compiled value-equal PROPAGATION cells per lane (`value_floor_counts`; a shrunk generator or a lane
# that stopped compiling is RED). nanprop r5 run: map 908, polars 908, apply 3928, server 5052, browser 5148,
# browserw 5148, js 6553, nparray 7904; r6 run: js 6836, shim 5052, shimc 5052 (the others unchanged)
PROPAGATION_FLOOR = {"map": 880, "polars": 880, "apply": 3800, "server": 4900, "browser": 5000, "js": 6300,
                     "nparray": 7700, "browserw": 5000, "shim": 4900, "shimc": 4900, "shimg": 4900, "shimcg": 4900}
# the former JS-lane backlog (the JS codegen's `math.floor/ceil/trunc` of nan / +-inf returned the float where
# CPython raises ValueError / OverflowError): main fixed all twelve (sweep18b A52: each now raises CPython's exact
# exception), so the ratchet is retired into a fixed-row guard, listed exactly
JS_FIXED = {f"js|s_m_{fn}|{v}" for fn in ("floor", "ceil", "trunc") for v in ("-nan", "nan", "inf", "-inf")}


def _pins() -> dict:
    gate(PINS.is_file(), f"no NaN-sign pins for this arch ({platform.machine()}): generate {PINS.name} (docstring)")
    return json.loads(PINS.read_text(encoding="utf-8"))


def pinned_red(cid: str, c: dict, pins: dict) -> str | None:
    """nanprop r6 (Opus r5 BLOCKER 2): the REASON of a failing cell that is a known RED pinned EXACTLY (its full
    observation equals the pinned one), else None. There is no family rule: a cell whose observation differs from its
    pin in any field is not a known red."""
    v = pins["non_pass"].get(cid)
    if not isinstance(v, dict) or c["verdict"] != "fail":
        return None
    return v["reason"] if pins["observations"].get(v["fail"]) == N.pin_view(c) else None


def _env(**extra) -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(REPO)] + [p for p in [env.get("PYTHONPATH")] if p])
    env.pop("PYTHSCRIBE_TEST_FAULT", None)
    env.pop("PYTHSCRIBE_NO_JIT", None)  # the suite's per-test default; the sweep compiles every kernel it drives
    env.update(extra)
    return env


def _clip(err: str, head: int = 1000, tail: int = 4000) -> str:
    """A long stderr by its two ends: `run_capped` names a hit cap on the FIRST line, the traceback is at the end."""
    return err if len(err) <= head + tail else f"{err[:head]}\n[... {len(err) - head - tail} characters ...]\n{err[-tail:]}"


def _sweep(tmp: Path, name: str, *args: str, **env) -> dict:
    out = tmp / f"{name}.json"
    e = _env(PYTHSCRIBE_CACHE=str(new_jit_cache()), **env)
    gate(bool(e.get("PYTHSCRIBE_PYTHS")) or (REPO / "target" / "release" / "pyths").is_file(),
         "the release pyths (PYTHSCRIBE_PYTHS or target/release/pyths) is required")
    e.setdefault("PYTHSCRIBE_PYTHS", str(REPO / "target" / "release" / "pyths"))
    prog = f"import sys; sys.path.insert(0, {str(HERE)!r}); import nanprop_sweep as N; sys.exit(N.main())"
    rc, so, se = spawn.run_capped([sys.executable, "-W", "ignore", "-c", prog, "run", "--out", str(out), *args],
                                  # a time limit, not a check: one head sweep measured about 62 min on a loaded
                                  # 4-core Windows host (review rvwinde1 S3), so 2400 s cut it there
                                  cwd=str(REPO), env=e, timeout=7200, limit=3 << 30, out_limit=16 << 20)
    assert rc == 0, (rc, so[-2000:], _clip(se))
    doc = json.loads(out.read_text(encoding="utf-8"))
    doc["refusals"] = sorted({str(c.get("refused"))[:200] for c in doc["cells"].values() if c["verdict"] == "refused"})
    return doc


@pytest.fixture(scope="module")
def head(tmp_path_factory):
    return _sweep(tmp_path_factory.mktemp("nanprop"), "head")


def test_the_result_is_written_piece_by_piece_and_a_failed_sweep_shows_both_ends_of_stderr(tmp_path):
    """The write holds a small part of the text in memory, and writes what `json.dumps` gives; the control is that
    `json.dumps` + `write_text`, measured the same way, holds more than the whole text."""
    import tracemalloc
    doc = {"cells": {f"lane|k{i}|v": {"class": "EXACT", "verdict": "pass", "got": {"h": f"{i:016x}" * 25}} for i in range(5000)}}

    def peak(write) -> int:
        tracemalloc.start()
        try:
            write()
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    streamed = peak(lambda: N.write_result(a, doc))
    whole = peak(lambda: b.write_text(json.dumps(doc, indent=0, sort_keys=True), encoding="utf-8"))
    size = b.stat().st_size
    print(f"[nanprop result] {size} bytes; peak while writing: {streamed} streamed, {whole} whole")
    assert a.read_bytes() == b.read_bytes()
    assert streamed < size / 2 and whole > size, (streamed, size, whole)
    err = "RESOURCE_LIMIT (posix signature)\n" + "w" * 9000 + "\nMemoryError"
    assert _clip(err).startswith("RESOURCE_LIMIT") and _clip(err).endswith("MemoryError") and len(_clip(err)) < len(err)
    assert _clip("short") == "short"


def test_propagation_and_exact_cells_equal_cpython(head):
    """Every PROPAGATION / EXACT cell equals CPython through the shared judge, or is a non-pass verdict, or is a known
    RED pinned with its EXACT observation (a cell that fails differently from its pin is RED here)."""
    cells = head["cells"]
    pins = _pins()
    print("[nanprop sweep]", json.dumps(head["summary"], sort_keys=True))
    bad = {cid: (c["expr"], c["want"], c["got"]) for cid, c in cells.items()
           if c["class"] in ("PROPAGATION", "EXACT") and c["verdict"] == "fail" and pinned_red(cid, c, pins) is None}
    assert bad == {}, json.dumps(dict(list(bad.items())[:20]), indent=1, default=str)


def test_fixed_js_rows_stay_fixed(head):
    """The retired ratchet (sweep18b A52): the twelve JS `math.floor/ceil/trunc` rows of nan / +-inf pass (CPython's
    exact ValueError / OverflowError); one that fails again is RED here as well as against the pins."""
    v = {cid: head["cells"][cid]["verdict"] for cid in JS_FIXED}
    assert v == {cid: "pass" for cid in JS_FIXED}, v


def test_known_reds_are_exact_pins_with_a_reason(head):
    """Every known RED is an exact pinned observation with a reason (`RED_REASONS`, a backlog entry); the counts per
    reason and lane are printed for the report. The IDENTITY reds (Opus r5 SHOULD-FIX: `-x is x` on the JS lane) are
    among them, pinned, not fixed here."""
    from collections import Counter
    pins = _pins()
    assert pins["reasons"] == N.RED_REASONS
    n = Counter()
    for cid, v in pins["non_pass"].items():
        if isinstance(v, dict):
            assert v["reason"] in N.RED_REASONS and v["fail"] in pins["observations"], (cid, v)
            n[(v["reason"], cid.split("|")[0])] += 1
    print("[nanprop known-red]", json.dumps({f"{r}|{lane}": k for (r, lane), k in sorted(n.items())}))
    assert n[("IDENTITY", "js")] > 0
    live = Counter(pinned_red(cid, c, pins) for cid, c in head["cells"].items()
                   if c["class"] in ("PROPAGATION", "EXACT") and c["verdict"] == "fail")
    assert None not in live, "a failing cell outside the exact pins (test_propagation_and_exact_... names it)"


def test_pinned_classes_and_non_pass_verdicts_equal_the_arch_pins(head):
    """The whole pin document, exactly, in EITHER direction: a pinned cell whose observation changes, a known red
    that now passes (it leaves `non_pass`), a new non-pass verdict: each is RED (re-pin an intended change only)."""
    diff = N.pin_diffs(_pins(), N.pins_of(head["cells"]))
    for part in ("pins", "non_pass"):
        assert diff[part] == {}, f"{part}: {len(diff[part])} cells differ (pinned, now):\n" + json.dumps(
            dict(list(diff[part].items())[:25]), indent=1)


def test_control_a_known_red_is_red_when_its_observation_changes_in_either_direction(head):
    """Opus r5 BLOCKER 2's witnesses as mutations of the live run: a known red (EXC-MESSAGE, JS math, IDENTITY) given
    another message, another NaN sign, None for NaN, or turned into a pass is RED against the pins; so is an
    EXC-MESSAGE cell whose message differs only after 400 characters."""
    pins = _pins()
    reds = {cid: v["reason"] for cid, v in pins["non_pass"].items() if isinstance(v, dict)}
    picked = {}
    for cid, r in sorted(reds.items()):
        picked.setdefault(r, cid)
    assert {"EXC-MESSAGE", "IDENTITY"} <= set(picked), picked
    for r, cid in picked.items():
        c = head["cells"][cid]
        assert pinned_red(cid, c, pins) == r, (cid, r)
        g = c["got"]
        if g["kind"] == "raise":
            muts = [dict(g, str="incorrect message"), dict(g, str=g["str"] + "a" * 400 + "x"),
                    dict(g, args="('incorrect message',)")]
        else:
            muts = [dict(g, bits="7ff8000000000000" if g.get("bits") != "7ff8000000000000" else "fff8000000000000"),
                    J.observe(None), dict(g, repr="incorrect")]
        base = N.pins_of({cid: c})
        for m in muts:
            mc = dict(c, got=m)
            mc["verdict"] = N.verdict(mc)
            assert pinned_red(cid, mc, pins) is None, (cid, m)
            if mc["verdict"] == "fail" and N.red_reason(cid, mc) is not None:  # another observation, same label: RED
                assert N.pin_diffs(base, N.pins_of({cid: mc}))["non_pass"].get(cid), (cid, m)
        passed = dict(c, got=dict(c["want"]))
        passed["verdict"] = N.verdict(passed)
        assert passed["verdict"] == "pass"
        assert N.pin_diffs(base, N.pins_of({cid: passed}))["non_pass"][cid] == ("fail:" + N.pin_view(c), None)


def value_floor_counts(cells: dict) -> dict:
    """Per lane: the compiled PROPAGATION cells whose value equals CPython's on every observable but (at most) `is`
    (the classified IDENTITY family: the JS lane's `is` on an unboxed float is value equality), so a lane that stops
    compiling or a shrunk generator is RED, while the identity divergence stays a pinned RED family of its own."""
    from collections import Counter
    n = Counter()
    for cid, c in cells.items():
        if c["class"] == "PROPAGATION" and c["verdict"] in ("pass", "fail") and (
                c["verdict"] == "pass" or J.compare(c["want"], c["got"]) == ["is"]):
            n[cid.split("|")[0]] += 1
    return dict(n)


def test_the_sweep_is_not_vacuous(head):
    """Anti-shrink: every lane checks a floor of compiled PROPAGATION passes, every class appears, and the op set is
    the code's: every ENGINE_OPS float row and every `pyths op-table` float row has a kernel."""
    s = head["summary"]
    vf = value_floor_counts(head["cells"])
    print("[nanprop floors]", json.dumps(vf, sort_keys=True))
    for lane, floor in PROPAGATION_FLOOR.items():
        assert vf.get(lane, 0) >= floor, (lane, vf.get(lane), s[lane])
    for lane in ("server", "browser", "js"):
        assert {"EXACT", "PROPAGATION", "BOTH-NaN", "PENDING-CRM"} <= set(s[lane]), (lane, s[lane])
    for lane in LANES:  # both fresh-NaN cases (IC-5) are generated rows on every lane
        assert {"FRESH-RUNTIME", "FRESH-FOLDED"} <= set(s[lane]), (lane, s[lane])
        assert s[lane]["FRESH-RUNTIME"]["pass"] > 0 and sum(s[lane]["FRESH-FOLDED"].values()) > 0, (lane, s[lane])
    ops = {c["op"] for c in head["cells"].values()}
    eng = {r[0] for r in N.engine_float_rows()}
    scal = {r[0] for r in N.scalar_float_rows(os.environ.get("PYTHSCRIBE_PYTHS")
                                               or str(REPO / "target" / "release" / "pyths"))}
    assert eng <= ops and scal <= ops, (sorted(eng - ops), sorted(scal - ops))
    assert {f"math.{f}" for f in N.crm_routines()} <= ops


# binaryen's own NaN (`f64.const nan`): what `-Os` folds a literal-only fresh NaN to on the artifact lanes (the
# server @wasm module, and the SAME module under V8: the glue lanes and, nanprop r6, the settleCall shim lanes)
BINARYEN_NAN = "7ff8000000000000"
ARTIFACT_LANES = ("server", "browser", "browserw", "shim", "shimc", "shimg", "shimcg")


# the lanes that run the engine's WebAssembly (a numeric kernel, an `@wasm` function): every lane but the JS backend
ENGINE_FMOD_LANES = frozenset(set(LANES) | set(ARTIFACT_LANES) | {"nparray"}) - {"js"}


def documented_two_nan(cid: str, c: dict, host: str | None = None) -> bool:
    """A BOTH-NaN cell of an operation on the owner's documented two-NaN list (`engine_host_divergences.json`), on a
    lane that runs the engine's WebAssembly, whose only difference from CPython is WHICH operand NaN came back: THE
    shared judge `two_nan_verdict`, on the operands the operation sees (the cell's catalogue operands through its
    form's transform), finds the engine's result in the list's engine row AND CPython's result (measured here) in
    `host`'s CPython row. On Linux CPython's choice is the engine's, so such a cell passes outright there; the MSVC
    build of CPython returns the second NaN of `+` and `*` (this sweep, on Windows). Anything else (a flipped sign, a lost payload, a NaN that is
    neither operand's, the JS lane, another class or operation, a cell whose operands are not two catalogue floats)
    is not documented."""
    parts = cid.split("|")
    if c.get("class") != "BOTH-NaN" or parts[0] not in ENGINE_FMOD_LANES or len(parts) != 4:
        return False
    want, got = c.get("want") or {}, c.get("got") or {}
    if got.get("kind") != "value" or J.compare(want, got) != ["bits"]:
        return False
    base, _, form = (c.get("op") or "").partition(":")
    xf = N.COMPOSITE_XF.get(form) if form else (None, None)
    vals = dict(N.FLOATS)
    if xf is None or parts[2] not in vals or parts[3] not in vals:
        return False
    ops = [f(vals[n]) if f else vals[n] for f, n in zip(xf, parts[2:])]
    if not E.two_nan_cell(base, ops):
        return False
    as_float = lambda b: struct.unpack(">d", bytes.fromhex(b))[0]  # noqa: E731
    return E.two_nan_verdict(base, ops, [("engine", "ok", as_float(got["bits"])),
                                         ("cpython", "ok", as_float(want["bits"]))], host) == "documented"


# THE expectation of the JS lane's fresh fmod NaN where CPython takes another (#827, open: the JavaScript `pyths`
# emits returns the negative NaN for `+inf % y`, `+inf // y` and `divmod(+inf, y)` on every host, CPython on Windows
# the dividend's sign; docs/known-limitations.md). One list, per host: each cell with CPython's bits and the JS lane's.
JS_FMOD_827 = HERE / "nanprop_js_fmod_827.json"


def js_fmod_827(host: str | None = None) -> dict:
    """The listed cells of `host` (this host by default): {cell id: {"want": CPython's bits, "got": the JS lane's}}."""
    import host_outcomes

    doc = json.loads(JS_FMOD_827.read_text(encoding="utf-8"))
    assert doc["issue"] == 827, doc.get("issue")
    return doc["hosts"].get(host or host_outcomes.this_host(), {})


def _listed_827(cid: str, c: dict, listed: dict) -> bool:
    """The cell is listed, fails, and both observations are the listed ones exactly (CPython's the listed `want`, the
    JS lane's the listed `got`: every field of the shared judge's observation)."""
    e = listed.get(cid)
    return (e is not None and c["class"] == "FRESH-RUNTIME" and c["verdict"] == "fail"
            and c["want"] == e["want"] and c.get("got") == e["got"])


def ic5_listed_unmet(cells: dict, listed: dict | None = None) -> dict:
    """The listed #827 cells this run does not show exactly as listed: missing, passing, or another observation (each
    RED: the list changes only with the code it describes)."""
    listed = js_fmod_827() if listed is None else listed
    return {cid: (cells.get(cid) or {}).get("got") for cid in listed
            if cid not in cells or not _listed_827(cid, cells[cid], listed)}


def ic5_fresh_violations(cells: dict, listed: dict | None = None) -> dict:
    """IC-5's two fresh-NaN sentences, checked cell by cell: FRESH-RUNTIME equals CPython on every lane; FRESH-FOLDED
    equals CPython on the engine and JS lanes, and on the server / browser / shim artifacts (one module) is CPython's or binaryen's +nan
    (for the bare folded value, `_id`; the wrapped forms are pinned). One documented exception
    (`docs/known-limitations.md`; `_fmod_nan.documented_fresh`): the FRESH NaN of float `%` / `//` (an infinite
    dividend) is the engine's NaN on the lanes that run the engine's WebAssembly, where CPython's is a C library form;
    its observation is pinned per arch like every FRESH-RUNTIME cell. On the JS lane the same NaN is an expectation
    naming #827 (`JS_FMOD_827`): a listed cell observed exactly as listed."""
    listed = js_fmod_827() if listed is None else listed
    bad = {}
    for cid, c in cells.items():
        lane, name = cid.split("|")[:2]
        if c["verdict"] in ("refused", "contract"):
            continue
        if c["class"] == "FRESH-RUNTIME" and c["verdict"] != "pass":
            g = c["got"] or {}
            if lane in ENGINE_FMOD_LANES and J.compare(c["want"], g) == ["bits"] and documented_fresh(
                    c.get("op"), c["want"].get("bits"), g.get("bits")):
                continue
            if _listed_827(cid, c, listed):
                continue
            bad[cid] = (c["expr"], c["want"], c["got"])
        elif c["class"] == "FRESH-FOLDED" and c["verdict"] != "pass":
            if lane not in ARTIFACT_LANES or (name.endswith("_id") and c["got"].get("bits") != BINARYEN_NAN):
                bad[cid] = (c["expr"], c["want"], c["got"])
    return bad


def test_the_pins_writer_writes_the_same_bytes_on_every_host(tmp_path, monkeypatch, capsys):
    """The pin files are committed: the sweep's own writer (`report --write-pins`) writes LF line ends on every host
    (Windows' text mode would write CRLF), and every committed pin file is LF only. The paired control: the same
    document with CRLF line ends is seen."""
    obs = tmp_path / "run.json"
    obs.write_text(json.dumps({"arch": "X", "python": "3", "fault": None, "cells": {}, "summary": {}}),
                   encoding="utf-8")
    out = tmp_path / "pins.json"
    monkeypatch.setattr(sys, "argv", ["nanprop_sweep", "report", str(obs), "--write-pins", str(out)])
    assert N.main() == 0
    capsys.readouterr()
    written = out.read_bytes()
    assert b"\n" in written and b"\r" not in written
    committed = sorted(HERE.glob("nanprop_pins_*.json"))
    assert committed and all(b"\r" not in p.read_bytes() for p in committed), committed
    assert b"\r" in written.replace(b"\n", b"\r\n")  # the control: a CRLF copy is seen


def test_control_the_documented_two_nan_choice_is_exact():
    """The paired control of `documented_two_nan` (no run needed): the Windows witness `(-a) + b` with a = b = -nan
    (the `+` sees +nan, -nan; the engine returns the first, the MSVC build of CPython the second) is documented on
    Windows and NOT on Linux, where CPython's row is the first NaN; and every other difference stays RED: the engine
    returning the second NaN, a NaN that is neither operand's, the JS lane, another class, an operation off the list,
    a changed repr, a list cell."""
    def obs(bits: str) -> dict:
        return J.observe(struct.unpack(">d", bytes.fromhex(bits))[0])

    def cell(op="+:nega", got="7ff8000000000000", want="fff8000000000000", cls="BOTH-NaN"):
        return {"class": cls, "op": op, "want": obs(want), "got": obs(got), "verdict": "fail"}
    w = "shim|s_c_add_nega|-nan|-nan"
    assert documented_two_nan(w, cell(), "windows-x86_64")
    assert documented_two_nan("server|s_c_add_negab|-nan|nan", cell(op="+:negab"), "windows-x86_64")
    red = {
        "linux row": (w, cell(), "linux-x86_64"),
        "engine second": (w, cell(got="fff8000000000000", want="7ff8000000000000"), "windows-x86_64"),
        "neither operand": (w, cell(got="7ff8000000000001"), "windows-x86_64"),
        "js lane": ("js|s_c_add_nega|-nan|-nan", cell(), "windows-x86_64"),
        "propagation": (w, cell(cls="PROPAGATION"), "windows-x86_64"),
        "off the list": ("shim|s_b_mod_ff|nan|-nan", cell(op="%"), "windows-x86_64"),
        "list cell": ("shim|sl_float_lnega_0|-nan|[-nan]", cell(op="+:lnega"), "windows-x86_64"),
    }
    repr_changed = cell()
    repr_changed["got"] = dict(repr_changed["got"], repr="-nan")
    red["repr"] = (w, repr_changed, "windows-x86_64")
    still = {k for k, (cid, c, host) in red.items() if documented_two_nan(cid, c, host)}
    assert still == set(), still


def test_ic5_fresh_runtime_follows_the_cpu_and_fresh_folded_is_cpython_or_binaryen_nan(head):
    bad = ic5_fresh_violations(head["cells"])
    assert bad == {}, json.dumps(dict(list(bad.items())[:20]), indent=1, default=str)
    unmet = ic5_listed_unmet(head["cells"])
    assert unmet == {}, json.dumps(dict(list(unmet.items())[:20]), indent=1, default=str)


def test_control_the_827_js_list_is_exact():
    """The paired control of `JS_FMOD_827` (no run needed): every listed cell, observed as listed, is accepted; with
    one entry removed that cell is RED; a listed cell observed passing, with other JS bits, with another difference
    than the bits, or not run at all is RED; an unlisted JS cell with the same observation is RED; the list is the
    JS lane's only, of `%`, `//` and `divmod` cells with an infinite dividend."""
    listed = js_fmod_827("windows-x86_64")
    assert len(listed) == 76, len(listed)
    ops = {}
    for cid, e in listed.items():
        lane, name = cid.split("|")[:2]
        assert lane == "js" and name.split("_")[2] in ("mod", "fdiv", "divmod"), cid
        ops[name.split("_")[2]] = ops.get(name.split("_")[2], 0) + 1
        assert "7ff8000000000000" in json.dumps(e["want"]) and "fff8000000000000" in json.dumps(e["got"]), cid
    assert ops == {"mod": 37, "fdiv": 37, "divmod": 2}, ops

    def cell(e, **got):
        c = {"class": "FRESH-RUNTIME", "expr": "e", "op": "%", "want": e["want"], "got": dict(e["got"], **got),
             "compiled": True}
        c["verdict"] = N.verdict(c)
        return c
    cells = {cid: cell(e) for cid, e in listed.items()}
    assert all(c["verdict"] == "fail" for c in cells.values())
    assert ic5_fresh_violations(cells, listed) == {} and ic5_listed_unmet(cells, listed) == {}
    for first in (sorted(listed)[0], "js|s_f_divmod|inf|1.5"):
        fewer = {k: v for k, v in listed.items() if k != first}
        assert set(ic5_fresh_violations(cells, fewer)) == {first}  # one entry removed: RED
        e = listed[first]
        passing = dict(cell(e), got=e["want"])
        passing["verdict"] = N.verdict(passing)
        assert passing["verdict"] == "pass"
        for changed in (passing, cell(e, repr="-nan"), cell(e, bits="7ff8000000000001", deep=None),
                        cell(e, type="builtins.int")):
            assert first in ic5_listed_unmet(dict(cells, **{first: changed}), listed), changed["got"]
        assert first in ic5_listed_unmet({k: v for k, v in cells.items() if k != first}, listed)  # not run
    other = "js|s_b_sub_ff|inf|inf"
    assert set(ic5_fresh_violations(dict(cells, **{other: cell(listed[sorted(listed)[0]])}), listed)) == {other}
    assert js_fmod_827("no-such-host") == {}


def test_float_of_a_nan_string_keeps_its_sign_on_every_lane(head):
    """The str-to-float leg (owner contract: `float('-nan')` is PROPAGATION): every lane has the cells; a cell is a
    compiled PASS or a loud refusal (a lane that does not admit `str`), never a fail; the JS lane runs them all and
    gives `math.copysign(1.0, float('-nan'))` = -1.0 (J2a r4 on main)."""
    cells = head["cells"]
    for lane in LANES:
        mine = {cid: c for cid, c in cells.items() if c["op"] == "float(str)" and cid.startswith(lane + "|")}
        assert len(mine) >= 2 * len(N.STR_NANS), (lane, sorted(mine))
        assert all(c["class"] == "PROPAGATION" for c in mine.values()), lane
        assert {c["verdict"] for c in mine.values()} <= {"pass", "refused"}, {
            cid: (c["want"], c["got"]) for cid, c in mine.items() if c["verdict"] not in ("pass", "refused")}
    js = {cid: c for cid, c in cells.items() if c["op"] == "float(str)" and cid.startswith("js|")}
    assert {c["verdict"] for c in js.values()} == {"pass"}, {cid: c["got"] for cid, c in js.items()}
    assert cells["js|s_str_param|'-nan'"]["got"]["bits"] == "fff8000000000000"
    assert cells["js|s_str_lit0|1.0"]["got"]["bits"] == "fff8000000000000"


def test_control_the_ic5_fresh_check_is_discriminating():
    """A FRESH-RUNTIME sign flip is RED on any lane; a FRESH-FOLDED +nan is accepted only on the artifact lanes; a
    FRESH-FOLDED value that is neither CPython's nor binaryen's NaN is RED there too."""
    nnan, nan = J.observe(N.FLOATS[0][1]), J.observe(N.FLOATS[1][1])

    def cell(cls, got):
        c = {"class": cls, "expr": "e", "want": nnan, "got": dict(got), "compiled": True}
        c["verdict"] = N.verdict(c)
        return c
    assert ic5_fresh_violations({"server|s_b_sub_ff|inf|inf": cell("FRESH-RUNTIME", nan)})
    assert ic5_fresh_violations({"map|e_fold_inf_m_inf_id|1.0": cell("FRESH-FOLDED", nan)})
    assert not ic5_fresh_violations({"server|s_fold_inf_m_inf_id|1.0": cell("FRESH-FOLDED", nan)})
    odd = dict(nan, bits="7ff8000000000001")
    assert ic5_fresh_violations({"browser|s_fold_inf_m_inf_id|1.0": cell("FRESH-FOLDED", odd)})
    assert N.classify("fold", [1.0], nnan) == "FRESH-FOLDED"
    assert N.classify("arith", [float("inf"), float("inf")], nnan) == "FRESH-RUNTIME"
    assert N.classify("str", ["-nan"], nnan) == "PROPAGATION"
    # the documented fmod NaN (`+inf % y`, `+inf // y`: CPython's is the C library's; the Windows UCRT's `+nan`,
    # the engine's `-nan`) passes ONLY on a lane that runs the engine's WebAssembly, ONLY for `%` / `//`, ONLY with
    # the engine's NaN against a C library form, and only when the bits are the one difference
    def fresh(op, want, got):
        c = cell("FRESH-RUNTIME", got)
        c["want"], c["op"] = want, op
        c["verdict"] = N.verdict(c)
        return c
    win = dict(nan)  # CPython on Windows: the dividend's sign
    assert win["bits"] == "7ff8000000000000" and nnan["bits"] == "fff8000000000000"
    for lane in ("map", "apply", "polars", "server", "browser", "shim", "nparray"):
        assert not ic5_fresh_violations({f"{lane}|s_b_mod_ff|inf|1.5": fresh("%", win, nnan)}), lane
        assert not ic5_fresh_violations({f"{lane}|s_b_fdiv_ff|inf|1.5": fresh("//", win, nnan)}), lane
    assert ic5_fresh_violations({"js|s_b_mod_ff|inf|1.5": fresh("%", win, nnan)}, {})  # the JS backend: not this rule
    assert ic5_fresh_violations({"server|s_b_mod_ff|inf|1.5": fresh("%", nnan, win)})  # the other sign: RED
    assert ic5_fresh_violations({"server|s_b_sub_ff|inf|inf": fresh("-", win, nnan)})  # another operation: RED
    assert ic5_fresh_violations({"server|s_b_mod_ff|inf|1.5": fresh("%", dict(win, bits="7ff8000000000001"),
                                                                     nnan)})  # no C library's NaN: RED
    assert ic5_fresh_violations({"server|s_b_mod_ff|inf|1.5": fresh("%", win, dict(nnan, repr="-nan"))})  # +repr


def test_a_negated_nan_against_a_nan_is_both_nan_and_without_the_transform_it_is_not():
    """`(-a) + xs[k]` with `a = -nan`, `xs[k] = -nan` adds `+nan` and `-nan`: two NaNs of different sign at the `+`
    (BOTH-NaN, pinned per arch: MSVC's CPython returns the second, gcc's the first), not one NaN used twice. The
    classifier sees the operands the arithmetic sees (`LIST_XF`); the paired control drops the transform and the cell
    is misread as PROPAGATION."""
    want = {"kind": "value", "missing": "NaN"}
    sp = next(s for s in N.list_specs("list[float]", "float") if s.name == "sl_float_lnega_0")
    ops, names = next(c for c in sp.cells if c[1] == ("[-nan]", "-nan"))
    assert N.classify(sp.kind, sp.seen(list(ops)), want) == "BOTH-NaN"
    assert N.classify(sp.kind, list(ops), want) == "PROPAGATION"  # the transform dropped: the misreading
    one = next(c for c in sp.cells if c[1] == ("[-nan]", "1.5"))[0]
    assert N.classify(sp.kind, sp.seen(list(one)), want) == "PROPAGATION"  # one NaN: still exact


def test_control_the_op_table_coverage_check_sees_a_dropped_row(monkeypatch):
    """The coverage check above is not vacuous: a table row the generator drops is missing from the op set."""
    rows = N.engine_float_rows()
    monkeypatch.setattr(N, "engine_float_rows", lambda: [r for r in rows if r[0] != "*"])
    assert "*" not in {s.op for s in N.engine_k2_specs()}
    assert "*" in {r[0] for r in rows}


def test_control_canonicalization_on_turns_the_propagation_rows_red(tmp_path):
    """The pre-amendment engine (`cranelift_nan_canonicalization = True`): every wasmtime lane's PROPAGATION rows go
    RED; the V8 lanes (browser, js) are unaffected (the fault is the server engine's)."""
    run = _sweep(tmp_path, "canon", "--paths", "map,apply,polars,server", "--kernels", r"^(b_mul_|rb_mul_|s_b_mul_|"
                 r"u_neg|s_u_neg)", PYTHSCRIBE_TEST_FAULT="nan_canonicalization_on")
    s = run["summary"]
    print("[nanprop control canon]", json.dumps(s, sort_keys=True))
    # discriminating (Opus r5 NIT): EVERY compiled PROPAGATION cell of a multiply kernel whose CPython NaN is not the
    # canonical +nan (a negative or payload NaN) fails under the fault, on every wasmtime lane, and has a floor
    # (r6 run: map 81, polars 81, apply 65, server 113); a fault that left most of them passing would be RED here
    from collections import Counter
    must = {cid: c["verdict"] for cid, c in run["cells"].items()
            if c["class"] == "PROPAGATION" and c["verdict"] != "refused" and "_mul_" in cid.split("|")[1]
            and c["want"].get("bits") not in (None, BINARYEN_NAN)}
    n = Counter(cid.split("|")[0] for cid in must)
    print("[nanprop control canon] non-canonical multiply cells", json.dumps(n, sort_keys=True))
    for lane, floor in (("map", 80), ("polars", 80), ("apply", 60), ("server", 110)):
        assert n[lane] >= floor, (lane, n)
    assert {cid: v for cid, v in must.items() if v != "fail"} == {}


def test_control_bare_sign_opcodes_turn_the_composite_rows_red(tmp_path):
    """`-x` / `abs(x)` back on `f64.neg` / `f64.abs`: binaryen `-Os` and Cranelift rewrite around them, and the
    composite PROPAGATION rows go RED on the engine (Cranelift) and the server / browser artifact (binaryen)."""
    tf = faults_pyths()
    gate(tf is not None, "the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS or target/test-faults) is required")
    # (the wrapper adds the fault flag to every pyths call of the sweep, the server and browser lanes' direct ones
    # too; a `.cmd` on Windows, as tests/pythscribe/test_crm_finalize_order.py writes its wasm-opt wrapper)
    if os.name == "nt":
        wrap = tmp_path / "pyths.cmd"
        wrap.write_text(f'@"{tf}" --test-fault f64_sign_opcodes %*\r\n', encoding="utf-8")
    else:
        wrap = tmp_path / "pyths"
        wrap.write_text(f'#!/bin/sh\nexec "{tf}" --test-fault f64_sign_opcodes "$@"\n', encoding="utf-8")
        wrap.chmod(0o755)
    run = _sweep(tmp_path, "signops", "--paths", "map,apply,server,browser", "--kernels",
                 r"^(c_mul_negab|rc_mul_negab|rc_add_nega|s_c_add_nega|s_c_mul_negab|s_fold_inf_d_inf_abs)",
                 PYTHSCRIBE_PYTHS=str(wrap))
    s = run["summary"]
    print("[nanprop control sign opcodes]", json.dumps(s, sort_keys=True))
    for lane in ("map", "apply", "server", "browser"):
        assert s[lane]["PROPAGATION"]["fail"] > 0, (lane, s[lane], run["refusals"][:5])


def test_control_the_classifier_and_verdict_are_discriminating():
    """The classifier and the verdict: a sign flip on a PROPAGATION cell is `fail`, a fallback is never `pass`, a
    refusal is `refused`, and a composite `(-a) + b` with a = b = nan is a BOTH-NaN cell (two NaNs of different sign)."""
    nan, nnan = N.FLOATS[1][1], N.FLOATS[0][1]
    want = J.observe(nnan)
    assert N.classify("arith", [nnan, 1.5], want) == "PROPAGATION"
    assert N.classify("arith", [float("inf"), 0.0], want) == "FRESH-RUNTIME"
    assert N.classify("arith", [nnan, nan], want) == "BOTH-NaN"
    assert N.classify("crm", [nnan], want) == "PENDING-CRM"
    assert N.verdict({"want": want, "got": J.observe(nan), "compiled": True}) == "fail"
    assert N.verdict({"want": want, "got": dict(want), "compiled": False}) == "refused"
    assert N.verdict({"want": want, "got": dict(want), "compiled": True, "refused": "R: no"}) == "refused"
    assert N.verdict({"want": want, "got": dict(want), "compiled": True}) == "pass"
    spec = N.Spec("k", "+", "float,float", "arith", ["a", "b"], ["float", "float"], "(-a) + b", "float", [],
                  xf=N.COMPOSITE_XF["nega"])
    assert N.classify("arith", spec.seen([nan, nan]), J.observe(nnan)) == "BOTH-NaN"
    assert re.match(r"^\w+$", N._ident("**"))


def test_control_the_verdict_is_the_shared_judges(monkeypatch):
    """The sweep has no comparison of its own (Codex r4 B3/B4, owner 2026-11-06): its verdict is
    `sweep_judge.compare`. With the judge replaced by a stub that accepts everything, a wrong-message cell and a
    wrong-sign cell PASS (so the real verdict's RED is the shared judge's)."""
    assert not hasattr(N, "judge") and not hasattr(N, "obs") and not hasattr(N, "err")
    bad_msg = {"want": J.observe_exception(ValueError("a" * 400 + "right")),
               "got": J.observe_exception(ValueError("a" * 400 + "wrong")), "compiled": True}
    bad_sign = {"want": J.observe(N.FLOATS[0][1]), "got": J.observe(N.FLOATS[1][1]), "compiled": True}
    assert N.verdict(bad_msg) == "fail" and N.verdict(bad_sign) == "fail"
    monkeypatch.setattr(J, "compare", lambda w, g: [])
    monkeypatch.setattr(J, "equal", lambda w, g: True)
    assert N.verdict(bad_msg) == "pass" and N.verdict(bad_sign) == "pass"


def test_control_the_v8_decoder_observes_the_representation():
    """Codex r4 B4's witness through the sweep's verdict: CPython `abs(-0.0)` is the float 0.0; an UNBOXED 0 (an int
    in the JS value model) is RED whatever the kernel declares; the runtime's float box is the pass."""
    want = N.oracle("abs(a)", ["a"], [-0.0])
    unboxed = J.decode_v8({"js": "number", "boxed": False, "bits": "0" * 16})
    boxed = J.decode_v8({"js": "number", "boxed": True, "pyfloat": True, "bits": "0" * 16})
    assert N.verdict({"want": want, "got": unboxed, "compiled": True}) == "fail"
    assert N.verdict({"want": want, "got": boxed, "compiled": True}) == "pass"


# ------------------------------------------------------------------------------------- nanprop r4 (Codex r3)
def test_the_surface_is_cpython_introspected_and_cross_checked(head):
    """B1: the op surface is CPython's (`cpython_surface`, by introspection), cross-checked against the compiler's
    tables (`compiler_surface`): every CPython member has generated kernels with cells on the server and JS lanes
    (a CPYTHON-ONLY member's cells are, expectedly, mostly refusals), and every COMPILER-ONLY member is classified in
    `COMPILER_ONLY` (none unclassified, none stale)."""
    from collections import Counter, defaultdict
    rows = head["surface"]
    by = {r["member"]: r for r in rows}
    print("[nanprop surface]", json.dumps(Counter(r["class"] for r in rows), sort_keys=True))
    lanes_of = defaultdict(set)
    for cid in head["cells"]:
        lane, name = cid.split("|")[:2]
        lanes_of[name].add(lane)
    for k in N.cpython_surface():
        assert by[k]["kernels"], f"CPython member {k} has no generated kernel"
        assert any({"server", "js"} <= lanes_of[n] for n in by[k]["kernels"]), (k, by[k]["kernels"])
    co = {r["member"] for r in rows if r["class"] == "COMPILER-ONLY"}
    assert co == set(N.COMPILER_ONLY), ("unclassified", sorted(co - set(N.COMPILER_ONLY)),
                                        "stale", sorted(set(N.COMPILER_ONLY) - co))


def test_control_the_surface_probe_and_cross_check_are_discriminating(monkeypatch):
    """The probe reads CPython (a float dunder reached: `-a` via `__neg__`; `~a` and `a is b` reach none, so they are
    not members); a member the generator drops shows no kernel; an unclassified compiler-only member is seen."""
    cs = N.cpython_surface()
    assert cs["u-"]["via"] == "__neg__" and cs["//"]["via"] == "__floordiv__" and cs["round/2"]["params"] == (
        "float", "int")
    assert "u~" not in cs and "is" not in cs and "math.factorial/1" not in cs and "math.cbrt/1" in cs
    pyths = os.environ.get("PYTHSCRIBE_PYTHS") or str(REPO / "target" / "release" / "pyths")
    gate(Path(pyths).is_file(), "the release pyths is required")
    specs = [x for x in N.scalar_specs(pyths) if x.member != "math.cbrt/1"]
    assert {r["member"]: r for r in N.surface_rows(pyths, specs)}["math.cbrt/1"]["kernels"] == []
    monkeypatch.setattr(N, "COMPILER_ONLY", {k: v for k, v in N.COMPILER_ONLY.items() if k != "len/1"})
    rows = N.surface_rows(pyths, specs)
    assert {r["member"] for r in rows if r["class"] == "COMPILER-ONLY" and not r["reason"]} == {"len/1"}


SUBNORMAL_KERNEL = {"map": "u_neg", "polars": "u_neg", "apply": "ru_neg", "nparray": "ar_u_neg"}


def test_the_subnormal_negation_witness_on_every_lane(head):
    """B1's witness: `def f(x: float): return -x` with 5e-324 gives -5e-324 (CPython 3.14.7), on every lane, and
    the store form (`out[0] = -x[0]`) keeps the bits too."""
    for lane in PROPAGATION_FLOOR:
        c = head["cells"][f"{lane}|{SUBNORMAL_KERNEL.get(lane, 's_u_neg')}|5e-324"]
        assert c["verdict"] == "pass" and c["got"]["repr"] == "-5e-324" and c["got"]["bits"] == "8000000000000001", (
            lane, c)
    w = head["cells"]["nparray|aw_u_neg|5e-324"]
    assert w["verdict"] == "pass" and w["got"]["bits"] == "8000000000000001", w


def test_int_and_bool_operands_do_not_take_the_float_sign_path(head):
    """B1: the int / bool siblings of the float sign-bit ops: `-True == -1`, `-0 == 0`, an int stays an int, on
    every lane that compiles them (no fail; each lane has compiled passes)."""
    sib = {cid: c for cid, c in head["cells"].items() if cid.split("|")[1].startswith(("s_ui_", "ui_", "rui_"))}
    pins = _pins()
    bad = {cid: (c["want"], c["got"]) for cid, c in sib.items() if c["verdict"] == "fail"
           and pinned_red(cid, c, pins) not in ("I64-OVERFLOW", "IDENTITY")}  # `-(-2**63)`: loud; exact pins
    assert bad == {}, json.dumps(dict(list(bad.items())[:20]), indent=1, default=str)
    for lane in ("map", "polars", "apply", "server", "browser", "js"):
        assert any(c["verdict"] == "pass" for cid, c in sib.items() if cid.startswith(lane + "|")), lane
    for lane in ("server", "js"):
        neg = head["cells"][f"{lane}|s_ui_neg_b|True"]
        assert neg["verdict"] == "pass" and neg["got"]["type"] == "builtins.int" and neg["got"]["repr"] == "-1", neg
        z = head["cells"][f"{lane}|s_ui_neg_i|0"]
        # CPython's `-0 is 0` is True (the small-int cache); the JS lane's is False: the IDENTITY family, pinned
        assert (z["verdict"] == "pass" or pinned_red(f"{lane}|s_ui_neg_i|0", z, pins) == "IDENTITY") and (
            z["got"]["type"], z["got"]["repr"]) == ("builtins.int", "0"), z


def test_numpy_element_and_scalar_paths(head):
    """B1: the NumPy paths. The element lane (`Array[float64, 1]`, returned and stored) has compiled PROPAGATION
    passes and no unclassified fail; `np.float64` scalars into float parameters are generated server cells, each a
    PASS, a D-1 `contract` cell or a loud refusal, never a fail."""
    cells = head["cells"]
    arr = {cid: c for cid, c in cells.items() if cid.startswith("nparray|")}
    assert any(cid.startswith("nparray|aw_") for cid in arr) and any(cid.startswith("nparray|ar_") for cid in arr)
    assert not any(c["class"] == "PROPAGATION" and c["verdict"] == "fail" for c in arr.values())
    w = cells["nparray|aw_u_neg|-nan"]
    assert w["verdict"] == "pass" and w["got"]["bits"] == "7ff8000000000000", w
    nps = {cid: c for cid, c in cells.items() if cid.startswith("server|") and "|np:" in cid}
    assert len(nps) > 1000, len(nps)
    assert {c["verdict"] for c in nps.values()} <= {"pass", "contract", "refused"}, {
        cid: (c["want"], c["got"]) for cid, c in list(nps.items()) if c["verdict"] == "fail"}
    # an `np.float64` / float-SUBCLASS argument is not exactly `float`: the binding takes the exact-type fallback
    # (#493a OD1(a)), never the kernel (so these cells are `refused`, not compiled passes); the value the fallback
    # returns must still be CPython's own, exactly (type, repr, sign, bits)
    fb = {cid: c for cid, c in cells.items() if cid.startswith("server|") and ("|np:" in cid or "|sub:" in cid)
          and c.get("refused") is None}
    assert len(fb) > 10000 and all(not c["compiled"] for c in fb.values()), len(fb)
    bad = {cid: (c["want"], c["got"]) for cid, c in fb.items() if not J.equal(c["want"], c["got"])}
    assert bad == {}, json.dumps(dict(list(bad.items())[:10]), indent=1, default=str)


def test_control_a_wrong_exception_message_is_red():
    """B2's control: CPython's `math.sqrt(-1.0)` raises ValueError('expected a nonnegative input, got -1.0'); the
    substituted ValueError('incorrect message') is RED, as are other args, a message that differs only after 400
    characters, and a V8 `Error` (its `args` UNOBSERVED: never a pass, Codex r4 B3)."""
    want = N.oracle("math.sqrt(a)", ["a"], [-1.0])
    assert want["type"] == "builtins.ValueError" and want["str"] == "expected a nonnegative input, got -1.0", want

    def v(got):
        return N.verdict({"want": want, "got": got, "compiled": True})
    good = J.observe_exception(ValueError("expected a nonnegative input, got -1.0"))
    assert v(good) == "pass"
    assert v(J.observe_exception(ValueError("incorrect message"))) == "fail"
    assert v(dict(good, args="('other',)")) == "fail"
    assert v({k: x for k, x in good.items() if k != "str"}) == "fail"
    v8 = J.decode_v8({"js": "error", "name": "ValueError", "message": want["str"], "args": None})
    assert v8["args"] == J.UNOBSERVED and v(v8) == "fail"
    w4 = J.observe_exception(ValueError("a" * 400 + "right"))
    assert N.verdict({"want": w4, "got": J.observe_exception(ValueError("a" * 400 + "wrong")), "compiled": True}) == "fail"


def test_control_a_substituted_message_turns_every_passing_raise_cell_red(head):
    """B2's control on the live run: every compiled raise cell that passes goes RED once its message is replaced by
    'incorrect message' (the judge sees the message on every lane)."""
    from collections import Counter
    n = Counter()
    for cid, c in head["cells"].items():
        if c["verdict"] == "pass" and c["got"].get("kind") == "raise":
            mut = dict(c, got=dict(c["got"], str="incorrect message"))
            assert N.verdict(mut) == "fail", cid
            n[cid.split("|")[0]] += 1
    print("[nanprop message control]", json.dumps(n, sort_keys=True))
    assert n["map"] + n["apply"] + n["polars"] > 0, n


# ------------------------------------------------------------------------------------- nanprop r5 (Codex r4)
R4_REGRESSION = [f"s_c_{k}" for k in ("add_nega", "add_negab", "sub_negab")]


def test_the_r4_pass_to_fail_rows_pass_on_both_v8_lanes(head):
    """Codex r4 B1: `s_c_add_nega` / `s_c_add_negab` / `s_c_sub_negab` on (-nan, -5e-324) failed on head through the
    browser glue (the array-literal argument record); they pass now on the cold and the warm V8 lane, with no
    family exemption, and so does every other cell of those kernels."""
    for lane in ("browser", "browserw", "server"):
        for k in R4_REGRESSION:
            c = head["cells"][f"{lane}|{k}|-nan|-5e-324"]
            assert c["verdict"] == "pass", (lane, k, c["want"], c["got"])
        bad = {cid: c["verdict"] for cid, c in head["cells"].items() if cid.startswith(lane + "|")
               and cid.split("|")[1] in R4_REGRESSION and c["verdict"] == "fail" and not documented_two_nan(cid, c)}
        assert bad == {}, bad


WITNESS = {"map": "u_neg", "polars": "u_neg", "apply": "ru_neg", "nparray": "ar_u_neg"}


def test_the_half_negation_witness_on_every_lane(head):
    """Codex r4 B2's witness: `def f(x: float): return -x` with 0.5 gives -0.5 (CPython 3.14.7), on every lane; and
    the other catalogue members the r4 generator lacked are cells of the same kernel (0.5, -0.5, 1.0, -1.0, 1e300,
    -1e300, 2**53), each a pass."""
    for lane in PROPAGATION_FLOOR:
        k = WITNESS.get(lane, "s_u_neg")
        c = head["cells"][f"{lane}|{k}|0.5"]
        assert c["verdict"] == "pass" and c["got"]["repr"] == "-0.5", (lane, c)
        for v in ("-0.5", "1.0", "-1.0", "1e+300", "-1e+300", "9007199254740992.0"):
            c = head["cells"][f"{lane}|{k}|{v}"]
            assert c["verdict"] == "pass", (lane, v, c["want"], c["got"])


def test_the_catalogue_is_generated_and_every_op_sees_every_value(head):
    """Codex r4 B2: the float operands are the generated catalogue (every cloud_rules float class, both signs, the
    payload NaNs), and every kernel over float operands sees EVERY catalogue value in EVERY float position (the
    covering cross), on the lanes that run it."""
    names = [n for n, _ in N.FLOATS]
    for v in ("0.5", "-0.5", "1.0", "-1.0", "1e+300", "-1e+300", "5e-324", "-5e-324", "-0.0", "0.0", "inf", "-inf",
              "nan", "-nan", "nan:deadbeef", "-nan:deadbeef", "9007199254740992.0", "2.2250738585072014e-308"):
        assert v in names, v
    assert len(set(names)) == len(names) == 28
    bits = {J.observe(v)["bits"] for _, v in N.FLOATS}
    assert {"fff80000deadbeef", "7ff80000deadbeef", "fff8000000000000", "7ff8000000000000"} <= bits
    assert any(isinstance(v, int) and abs(v) > 2**63 for _, v in N.BIGS) and ("True", True) in N.BOOLS
    missing = coverage_gaps(N.engine_k1_specs() + N.engine_k2_specs()
                            + N.scalar_specs(os.environ.get("PYTHSCRIBE_PYTHS") or str(REPO / "target/release/pyths")))
    assert missing == {}, dict(list(missing.items())[:10])
    # ... and the RUN has those cells: every catalogue value is a cell of `s_b_add_ff` in both positions on the
    # server lane, and of `s_u_neg` on every scalar lane
    for lane in ("server", "browser", "browserw", "js"):
        got = {cid.split("|")[2] for cid in head["cells"] if cid.startswith(f"{lane}|s_u_neg|")}
        assert set(names) <= got, (lane, sorted(set(names) - got))
    for pos in (2, 3):
        got = {cid.split("|")[pos] for cid in head["cells"] if cid.startswith("server|s_b_add_ff|")}
        assert set(names) <= got, (pos, sorted(set(names) - got))


def coverage_gaps(specs: list) -> dict:
    """{kernel: [(position, missing catalogue names)]} of every kernel whose float positions miss a catalogue value
    (a float position is one whose operands are floats in at least one cell)."""
    names = {n for n, _ in N.FLOATS}
    out = {}
    for s in specs:
        if not s.cells or s.kind in ("str", "fold") or s.form == "const":
            continue
        # `hash(nan)` is the NaN object's identity hash since 3.10, not a value: `hash/1` has no NaN cells by design
        exempt = {n for n in names if n.lstrip("-").startswith("nan")} if s.member == "hash/1" else set()
        width = len(s.cells[0][1])
        for pos in range(width):
            seen = {c[1][pos] for c in s.cells}
            if any(isinstance(c[0][pos], float) for c in s.cells) and not (names - exempt) <= seen:
                out.setdefault(s.name, []).append((pos, sorted(names - exempt - seen)))
    return out


def test_control_a_dropped_catalogue_value_is_seen(monkeypatch):
    """The coverage check is not vacuous: a generator whose catalogue loses 0.5 leaves gaps in every float kernel."""
    real_cover = N._cover

    def cover(full, part=None):
        strip = [[(n, v) for n, v in vs if n != "0.5"] for vs in full]
        return real_cover(strip, part)
    monkeypatch.setattr(N, "_cover", cover)
    k2 = N.engine_k2_specs()
    gaps = coverage_gaps(k2)
    assert gaps and all(("0.5" in m) for g in gaps.values() for _p, m in g), gaps


# ------------------------------------------------------------------------------------- nanprop r6 (Opus r5)
SHIM_LANES = ("shim", "shimc", "shimg", "shimcg")  # nanprop r7: + the accessor path of each host


def test_the_warm_call_shim_lanes(head):
    """Opus r5 BLOCKER 1 / SHOULD-FIX 1: the settleCall hosts (the shim and the BUILT Gradio chunk) carry every
    argument's bits on every call: each compiled shim cell was called `SHIM_CALLS` (>= 6) times and its observation
    is the first call that differs from CPython's; no PROPAGATION cell fails (a lost sign on ANY call would), and the
    r4 / r5 witness kernels pass on every NaN cell."""
    assert N.SHIM_CALLS >= 6
    cells = head["cells"]
    for lane in SHIM_LANES:
        mine = {cid: c for cid, c in cells.items() if cid.startswith(lane + "|")}
        live = [c for c in mine.values() if c["compiled"]]
        assert len(live) > 10000 and all(c["calls"] == N.SHIM_CALLS for c in live), (lane, len(live))
        bad = {cid: (c["want"], c["got"], c["bad_calls"]) for cid, c in mine.items()
               if c["class"] == "PROPAGATION" and c["verdict"] == "fail"}
        assert bad == {}, json.dumps(dict(list(bad.items())[:10]), indent=1, default=str)
        # every call of a cell observes the SAME value (main: `s_b_mod_bf|True|-nan` lost its sign on call 1 only)
        unstable = {cid: c["bad_calls"] for cid, c in mine.items() if c["compiled"] and c["distinct"] != 1}
        assert unstable == {}, unstable
        for k in R4_REGRESSION + ["s_u_neg", "s_c_u_negneg"]:
            # every NaN cell that has a wire (a float SUBCLASS operand has none: `refused`, recorded)
            nan_cells = {cid: c for cid, c in mine.items() if cid.split("|")[1] == k and "nan" in cid
                         and "sub:" not in cid}
            assert nan_cells and all(c["verdict"] == "pass" or documented_two_nan(cid, c)
                                     for cid, c in nan_cells.items()), (
                lane, k, {cid: c["verdict"] for cid, c in nan_cells.items()
                          if c["verdict"] != "pass" and not documented_two_nan(cid, c)})


def test_control_the_array_record_shim_is_red_on_the_shim_lane(tmp_path):
    """The shim lane's paired control: the shipped shim with the pre-r6 call restored (the record copied into
    `new Array(n)` and spread) loses a NaN's bits on some call of some cell (RED: on head every call of every compiled
    shim cell equals CPython, `test_the_warm_call_shim_lanes` + the pins)."""
    src = (REPO / "pythscribe" / "ffi" / "list_buffer.mjs").read_text(encoding="utf-8")
    anchor = "(a) => callRecord(f, a)"
    assert src.count(anchor) == 1
    mut = tmp_path / "list_buffer_array_mutant.mjs"
    mut.write_text(src.replace(anchor, '(a) => { const c = new Array(a.n); for (let i = 0; i < a.n; i++) '
                                       'c[i] = a["a" + i]; return f(...c); }'), encoding="utf-8")
    run = _sweep(tmp_path, "shimctl", "--paths", "server,shim", "--kernels",
                 r"^s_(u_neg|c_add_nega|c_add_negab|c_sub_negab|c_u_negneg|b_add_ff|b_mul_ff)$",
                 PYTHSCRIBE_NANPROP_SHIM=str(mut))
    lost = {cid: (c["class"], c["bad_calls"]) for cid, c in run["cells"].items()
            if cid.startswith("shim|") and c.get("bad_calls")}
    print("[nanprop control shim array record]", json.dumps(run["summary"].get("shim"), sort_keys=True),
          json.dumps(lost, sort_keys=True))
    # a call whose observation differs from CPython's (a lost NaN sign or payload): any class, any call
    assert lost, run["summary"]["shim"]


def test_subclass_and_dunder_objects_through_the_unary_siblings(head):
    """Opus r5 SHOULD-FIX 4 (cloud_rules values): an int SUBCLASS instance and objects defining `__float__` (one
    returning -nan, one a float subclass, one set to None) / `__index__` / `__int__` / `__eq__` / `__hash__`, through
    `-x`, `+x`, `abs`, `float`, `math.fabs`, `int`, `not`, each via a `float`- and an `int`-annotated parameter. On the
    server a non-exact argument takes the exact-type fallback: every value / exception it gives is CPython's own,
    exactly (or a loud refusal); the JS lane's cells pass or are exact pinned reds; the V8 / shim lanes have no wire
    for them (refused, never a silent gap). The witness: `-F()` with `F.__float__` -> -nan is `TypeError: bad operand
    type for unary -: 'FloatTo'` on every scalar lane that runs it."""
    cells = head["cells"]
    pins = _pins()
    names = {n for n, _ in N.OBJS}
    for lane in ("server", "js", "browser", "browserw", "shim", "shimc"):
        mine = {cid: c for cid, c in cells.items() if cid.startswith(lane + "|s_o_")}
        assert {cid.split("|")[2] for cid in mine} == names, lane
        assert len(mine) == len(names) * len(N.OBJ_OPS) * 2, (lane, len(mine))
    srv = {cid: c for cid, c in cells.items() if cid.startswith("server|s_o_")}
    fb = {cid: c for cid, c in srv.items() if c.get("refused") is None}
    assert len(fb) > 200 and all(not c["compiled"] for c in fb.values())
    bad = {cid: (c["want"], c["got"]) for cid, c in fb.items() if not J.equal(c["want"], c["got"])}
    assert bad == {}, json.dumps(dict(list(bad.items())[:10]), indent=1, default=str)
    js = {cid: c for cid, c in cells.items() if cid.startswith("js|s_o_")}
    assert all(c["verdict"] == "pass" or pinned_red(cid, c, pins) for cid, c in js.items())
    w = cells["server|s_o_neg_f|obj:FloatTo(NNAN)"]
    assert (w["got"]["type"], w["got"]["str"]) == ("builtins.TypeError", "bad operand type for unary -: 'FloatTo'"), w
    f = cells["js|s_o_float_f|obj:FloatTo(NNAN)"]
    assert f["verdict"] == "pass" and f["got"]["bits"] == "fff8000000000000", f


# ------------------------------------------------------------------------------------- nanprop r7 (Codex r6)
def test_the_shim_parameter_axis_is_the_decoders_abi_table(head):
    """Codex r6 B2 (RCA M7-2): the shim lanes' parameter types are the decoder's own table (`ARG_WIRE_TYPES`, read
    from each shipped host): every accepted type has generated kernels on every shim lane, the list kernels put each
    catalogue value (NaN and -0.0 included) at every element position, and Codex's witness `sum_squares([-nan])` (here
    `xs[0] * xs[0]` over the decoded list) keeps CPython's `fff8000000000000` on every lane and access path."""
    cells = head["cells"]
    pyths = os.environ.get("PYTHSCRIBE_PYTHS") or str(REPO / "target" / "release" / "pyths")
    for lane, host in N.shim_hosts().items():
        abi = N.shim_abi(host)
        assert set(abi) == {"int", "float", "bool", "str", "list[int]", "list[float]"}, abi
        specs = N.shim_specs(N.scalar_specs(pyths), abi)
        for g in N.SHIM_PATHS.values():
            mine = {cid.split("|")[1] for cid in cells if cid.startswith(f"{lane}{g}|")}
            missing = sorted({x.name for x in specs} - mine)
            assert missing == [], (lane + g, missing[:10])
            for t, el in abi.items():
                if el is None:
                    continue
                for k in range(max(N.LIST_LENS)):  # every position holds every catalogue value
                    at = {cid.split("|")[2].strip("[]").split(",")[k]
                          for cid in cells if cid.startswith(f"{lane}{g}|sl_{el}_id_{k}|")}
                    want = {n for n, _ in (N._vals(el, True) if el == "int" else N.FLOATS)}
                    assert want <= at, (lane + g, t, k, sorted(want - at))
            w = cells[f"{lane}{g}|sl_float_sq_0|[-nan]"]
            assert w["verdict"] == "pass" and w["got"]["bits"] == "fff8000000000000", w
            assert w["want"]["bits"] == "fff8000000000000"


def test_control_an_accepted_type_without_a_generator_arm_is_an_error():
    """The paired control: a decoder table that accepts a type the generator has no arm for (`list[bool]`, or a new
    scalar) makes the sweep fail, never skip the type."""
    abi = N.shim_abi(REPO / "pythscribe" / "ffi" / "list_buffer.mjs")
    for extra in ({"list[bool]": "bool"}, {"complex": None}):
        with pytest.raises(RuntimeError, match="no shim generator arm"):
            N.shim_specs([], {**abi, **extra})


@pytest.mark.parametrize("mutant", sorted(N.SHIM_MUTANTS))
def test_each_shim_mutant_is_killed_by_a_generated_row(head, tmp_path, mutant):
    """cloud_rules "Edge sweep" step 5: each mutant of the lines nanprop r7 changed in the settleCall host (canonicalize
    a decoded NaN list element / a scalar NaN, reread a slot, flip the write-back sign, a plain-Array record, reorder a
    list) turns at least one GENERATED shim-lane row RED that passes on the shipped shim (`MUTANTS_nanprop.md`)."""
    src = (REPO / "pythscribe" / "ffi" / "list_buffer.mjs").read_text(encoding="utf-8")
    mut = tmp_path / "list_buffer.mjs"
    mut.write_text(N.shim_mutant(src, mutant), encoding="utf-8")
    run = _sweep(tmp_path, f"mut_{mutant}", "--paths", "server,shim,shimg", "--kernels", N.MUTANT_KERNELS,
                 PYTHSCRIBE_NANPROP_SHIM=str(mut))

    def ok(cid, c):  # CPython's result, or the documented two-NaN choice (THE judge; Linux: a pass outright), the
        # same value on every call (a documented cell's observation is its first call: a later call's change is seen
        # by `distinct`, as `test_the_warm_call_shim_lanes` requires of head)
        return (c["verdict"] == "pass" or documented_two_nan(cid, c)) and c.get("distinct", 1) == 1
    killed = sorted(cid for cid, c in run["cells"].items() if cid.split("|")[0] in ("shim", "shimg")
                    and ok(cid, head["cells"][cid]) and not ok(cid, c))
    print(f"[nanprop mutant] {mutant}: {len(killed)} rows killed; first {killed[:3]}")
    assert killed, f"mutant {mutant} survived every generated row: an axis is missing"
    # e29d10r: the round-10 shim reads a lone list argument once (no second read before the call), so a reread is
    # seen at the write-back: the `reread-arg` pin is the mutating kernel's row (the identity row passes either way)
    must = {"canon-list-nan": "shim|sl_float_sq_0|[-nan]", "writeback-sign": "shim|sl_float_mut_0|[-0.0]",
            "reread-arg": "shimg|sl_float_mut_0|[-0.0]", "list-reorder": "shim|sl_float_id_0|[-nan,1.5]"}
    if mutant in must:
        assert must[mutant] in killed, (mutant, killed[:10])


def _chunk_problems(plan: dict, chunks: list[dict]) -> list[str]:
    """Every kernel in exactly one chunk, in plan order, no chunk past BROWSER_CHUNK, the plan's other keys kept."""
    probs = []
    flat = [k["fn"] for c in chunks for k in c["kernels"]]
    if flat != [k["fn"] for k in plan["kernels"]]:
        probs.append(f"kernels {len(flat)} != plan {len(plan['kernels'])} (or reordered)")
    probs += [f"chunk {i}: {len(c['kernels'])} kernels" for i, c in enumerate(chunks) if len(c["kernels"]) > N.BROWSER_CHUNK]
    probs += [f"chunk {i}: warm {c.get('warm')}" for i, c in enumerate(chunks) if c.get("warm") != plan.get("warm")]
    return probs


_PLAN = {"warm": 200, "kernels": [{"fn": f"k{i}", "glue": f"g{i}", "cells": [{"id": f"c{i}"}]} for i in range(2 * 96 + 7)]}


def test_the_browser_lane_runs_every_kernel_once_in_bounded_chunks():
    """sweep18b A49: the V8 lanes run their kernels in node processes of at most BROWSER_CHUNK kernels (one
    process importing all 684 glue modules peaked at 4.0 GB, past the gate's 3 GiB cap), and no kernel is lost."""
    chunks = N.browser_chunks(_PLAN)
    assert len(chunks) == 3 and _chunk_problems(_PLAN, chunks) == []


def test_control_a_chunker_that_drops_the_tail_or_oversizes_is_red():
    """Paired control: the coverage check sees a lost remainder and an oversized chunk."""
    ks = _PLAN["kernels"]
    dropped = [dict(_PLAN, kernels=ks[i:i + 96]) for i in range(0, len(ks) - len(ks) % 96, 96)]
    assert _chunk_problems(_PLAN, dropped) == [f"kernels 192 != plan {len(ks)} (or reordered)"]
    assert _chunk_problems(_PLAN, [_PLAN]) == [f"chunk 0: {len(ks)} kernels"]


def _pow_js_lane(tmp_path, monkeypatch, rounds=None):
    gate(bool(os.environ.get("PYTHSCRIBE_PYTHS")), "the release pyths (PYTHSCRIBE_PYTHS)")
    pyths = os.environ["PYTHSCRIBE_PYTHS"]
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    if rounds is not None:
        monkeypatch.setattr(N, "JS_UNCATCHABLE_ROUNDS", rounds)
    specs = [s for s in N.scalar_specs(pyths) if s.name == "s_b_pow_ff"]
    assert len(specs) == 1
    return N.run_js(tmp_path, specs, pyths)


def test_the_js_lane_records_an_uncatchable_refusal_and_runs_every_later_cell(tmp_path, monkeypatch):
    """sweep18b A50: `(-x) ** y` (a complex in CPython) raises the uncatchable `PythscribeRefused`; the JS lane
    records that cell refused with the refusal's own line and still runs every other cell of the program."""
    res = _pow_js_lane(tmp_path, monkeypatch)
    refused = {k: v["refused"] for k, v in res.items() if v.get("refused")}
    assert refused and all(r.startswith("PythscribeRefused: complex-result") for r in refused.values()), refused
    # exactly the cells whose CPython result is a complex (a dropped stdout tail never moves the attribution)
    assert set(refused) == {k for k, v in res.items() if v["want"].get("type") == "builtins.complex"}, refused
    assert len(refused) < len(res)


def test_control_without_the_rerun_the_cells_after_a_refusal_print_nothing(tmp_path, monkeypatch):
    """Paired control: with no re-run round the program stops at the first refusal, and the later cells are
    `no output` -- the pre-A50 lane, which emptied 35409 of the sweep's 40561 JS cells."""
    res = _pow_js_lane(tmp_path, monkeypatch, rounds=0)
    assert any((v.get("refused") or "").startswith("no output") for v in res.values())
