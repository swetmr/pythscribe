"""E1 r3/r4: the generated edge sweep of the Gradio / Streamlit `@wasm` adapters is a GATE (cloud_rules.md "Edge sweep
BEFORE you report"). `_e1r3_sweep.py` generates every (kernel x edge value x entry point) cell, both directions, with
CPython as the oracle; this file runs it on the shipped tree and asserts:

  * no cell is a silent wrong value (`MISMATCH` == 0);
  * the surface is COMPLETE (r4): every member of `CROSSED_RETURN_TYPES` x (`_TAB_SCALAR_PARAMS` + `_TAB_LIST_PARAMS`),
    introspected from the shipped adapter, has a generated kernel; every scalar-protocol adapter package and every
    in-tab client is driven; every selected kernel has one row per entry point (the sweep exits 3 otherwise);
  * the rows E1 r3 fixed stay `match` (B2: ints past the 4300-digit limit on every path; lone surrogate str ARGUMENTS
    on both adapters' tab route), and main's three silent int/bool-for-float cells stay loud;
  * (r5, fable r4 BLOCKER) each README mechanism row is pinned by its PATH, not only its class: a `match` is satisfied
    equally by the tab and by the fallback after a tab error, so `PATH_PINS` names which one produced the value (the
    Gradio tab computes a lone-surrogate str and returns it as its code points: `browser-wasm`; Streamlit's WASM
    boundary refuses it: `python-fallback` with `browser_error`), and the lowered-kernel set is exactly the README's
    "in the tab: yes" returns (`TAB_RETURNS`);
  * (r5, SHOULD-FIX a) every row is settled: no `harness-error` (a Node chunk died) and no `pending` row;
  * (r5, SHOULD-FIX b) a NaN COMPUTED in the tab (`k_fresh_nan`: `inf - inf`) and its negation have the pinned bits for
    this architecture (`FRESH_NAN_PINS`; owner contract: a fresh NaN's sign is CPU-defined, propagation guaranteed);
  * the catalogue rows r4 added (subclass instances, `[I(1)]`, True-for-int, 1-for-bool, 3-for-float, an `__index__`
    object, bytes, bytearray, dict, None for a scalar parameter) keep EXACTLY their pinned outcome
    (`e1r3_catalogue_pins.json`: class, outcome kind, path, exception class or fallback route);
  * the cell count equals the generated space and the match count does not fall below the pinned floor.

PAIRED NEGATIVE CONTROLS: the same generator with each fixed class re-opened in-process (`--mutant`) goes RED:
`decimal_int_wire` (round 2's decimal int wire), `raw_args` (round 2's raw payload arguments), `int_for_float`
(main's silent int -> float argument conversion), `str_return_throws` (the shim's `encodeReturn` throws on a
lone-surrogate str result: every row stays `match` through the fallback, the PATH pins go RED), `kill_chunk` (one Node
chunk dies: the settled-rows check goes RED); and the surface grown by one member the sweep has no rule or driver
for (`new_return_type`, `new_param_type`, `new_adapter`, `new_client`) exits 3 naming it.

A missing tool (node, gradio and the serializer its ORJSONResponse calls, streamlit) is a FAILURE under the gate's required mode
(PYTHSCRIBE_REQUIRE_ORACLE=1, set by the pip suite gate), a skip only outside it (`conftest.gate`).
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import conftest
import pytest
from conftest import gate

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _e1r3_sweep as S

PINS = HERE / "e1r3_catalogue_pins.json"

# the rows E1 r3 fixed (each `match` on the branch; `refused` on origin/main fd11c6cd)
B2_ROWS = [f"{e}|{k}|{c}" for e in ("gradio:tab", "gradio:no-artifact", "streamlit:tab", "streamlit:no-artifact")
           for k, c in (("k_pow10", "n4300"), ("k_pow10", "n5000"), ("k_negpow10", "n5000"), ("k_iid", "ten_4300"),
                        ("k_iid", "ten_5000"), ("k_iid", "neg_ten_5000"), ("k_optint", "ten_5000"),
                        ("k_lint", "ten_5000"))]
B2_ROWS += [f"{e}|k_pow10|n4300" for e in ("gradio:browser-error", "gradio:deadline", "streamlit:browser-error",
                                           "streamlit:deadline")]
STR_ARG_ROWS = [f"{e}|{k}|{c}" for e in ("gradio:tab", "streamlit:tab") for k in ("k_slen", "k_sid")
                for c in ("lone_high", "lone_low", "pair_as_two", "long_lone")]
# main's silent int/bool-for-float cells: CPython returns the int / bool; the branch never converts the argument
LOUD_ROWS = ["gradio:tab|k_fid|int_3", "streamlit:tab|k_fid|int_3", "gradio:tab|k_fid|bool_true"]
# the branch run of 2026-11-05 (12780 cells: 4950 match, 556 raises-match, 2691 refused, 4583 n/a, 0 MISMATCH);
# r5 adds the fresh-NaN kernels (72 cells, all `match` on x86_64) and the dict-subclass rows (all loud)
MATCH_FLOOR = 5022

# fable r4 BLOCKER: the README's per-adapter mechanism rows, pinned by the PATH that produced the value (a sweep `match`
# alone is satisfied equally by the tab and by the Python fallback after a tab error). `python-fallback` rows must
# also carry the tab's `browser_error` (the call went to the tab and was refused there, not routed around it).
PATH_PINS = {
    # str (README str row): the Gradio tab computes a lone-surrogate str and the result leaves it as its code points
    **{f"gradio:tab|{k}|{c}": "browser-wasm" for k in ("k_sid", "k_slen") for c in ("lone_high", "lone_low", "long_lone")},
    # Streamlit's WASM boundary refuses a lone-surrogate argument; the direct fallback answers
    **{f"streamlit:tab|{k}|{c}": "python-fallback" for k in ("k_sid", "k_slen") for c in ("lone_high", "lone_low", "long_lone")},
    # two lone surrogates that are a PAIR in UTF-16: `decodeArgs` refuses the non-canonical wire on both adapters
    **{f"{e}:tab|{k}|pair_as_two": "python-fallback" for e in ("gradio", "streamlit") for k in ("k_sid", "k_slen")},
    # int (README int row): past i64 the Gradio tab computes exactly; the Streamlit tab refuses, the fallback answers
    **{f"gradio:tab|{k}": "browser-wasm" for k in ("k_pow10|n4300", "k_pow10|n5000", "k_negpow10|n5000")},
    **{f"streamlit:tab|{k}": "python-fallback" for k in ("k_pow10|n4300", "k_pow10|n5000", "k_negpow10|n5000")},
    # float (README float row): a NaN computed IN the tab, on both adapters ...
    **{f"{e}:tab|{k}|{c}": "browser-wasm" for e in ("gradio", "streamlit") for k in S.FRESH_NAN_KERNELS
       for c in ("big", "neg_big")},
    # ... while a non-finite float ARGUMENT never enters the tab: the payload routes it to the fallback up front
    **{f"{e}:tab|k_fid|{c}": "no-tab" for e in ("gradio", "streamlit") for c in ("nan", "neg_nan", "inf", "neg_inf")},
}
# the README's "in the browser tab: yes" returns: a kernel is lowered iff its return is one of these
TAB_RETURNS = frozenset({"float", "int", "bool", "str", "None", "str | None"})
# fable r4 SHOULD-FIX b (owner contract 2026-11-05): a FRESH NaN's sign is CPU / engine-defined, so it is PINNED per
# architecture (the bits on the tab legs and client_side); propagation (`-nan`) is guaranteed on every architecture.
# x86_64 (Linux CI and Windows x64): `inf - inf` sets the sign, as CPython's own subtraction does there.
FRESH_NAN_PINS = {
    "x86_64": {"k_fresh_nan": "000000000000f8ff", "k_fresh_nan_neg": "000000000000f87f"},
}
_ARCH = {"amd64": "x86_64", "x86_64": "x86_64", "x64": "x86_64"}
UNSETTLED = ("harness-error", "pending")

TOOLS = ("node", "gradio", "streamlit")


def _missing_tools() -> list[str]:
    miss = [] if shutil.which("node") else ["node"]
    miss += [m for m in TOOLS[1:] if importlib.util.find_spec(m) is None]
    if "gradio" not in miss:
        import gradio.routes

        from _gradio_serializer import serializer_of

        if serializer_of(gradio.routes) is None:
            miss.append("the serializer gradio.routes.ORJSONResponse calls")
    return miss


def _need_tools():
    miss = _missing_tools()
    gate(not miss, f"the e1r3 edge sweep needs {', '.join(miss)} (the tab legs run the real shim in Node; "
                   "the serializer hops are the frameworks' own)")


def outcome_pin(row: dict) -> str:
    """The exact outcome of a row: class | outcome kind | path | the exception class (error) or the route (value)."""
    g = row["got"]
    if g["kind"] in ("error", "refused"):
        detail = g.get("msg", "").split(":", 1)[0]
    elif g["kind"] == "value":
        detail = "fallback (no tab)" if str(g.get("route", "")).startswith("fallback (no tab)") else "settled"
    else:
        detail = g.get("why", "")
    return f"{row['cls']}|{g['kind']}|{g.get('path')}|{detail}"


def _run(tmp_path: Path, *extra: str) -> tuple[int, dict[str, dict], dict, str]:
    out = tmp_path / "rows.jsonl"
    argv = ["--out", str(out), *extra]
    code = f"import sys; sys.path.insert(0, {str(HERE)!r}); import _e1r3_sweep as S; sys.exit(S.main({argv!r}))"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=3000, env=os.environ.copy())
    log = r.stdout[-3000:] + r.stderr[-3000:]
    assert r.returncode in (0, 3), log  # 3: the sweep ran and its surface check is RED
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    meta = next(row for row in rows if row["id"] == "_meta")
    return r.returncode, {row["id"]: row for row in rows if row["id"] != "_meta"}, meta, log


@pytest.fixture(scope="module")
def branch_run(tmp_path_factory):
    _need_tools()
    rc, rows, meta, log = _run(tmp_path_factory.mktemp("sweep"))
    assert rc == 0, log
    return rows, meta


@pytest.fixture(scope="module")
def branch_rows(branch_run):
    return branch_run[0]


def test_e1r3_sweep_has_no_silent_wrong_value(branch_rows):
    bad = {k: (r["want"], r["got"]) for k, r in branch_rows.items() if r["cls"] == "MISMATCH"}
    assert bad == {}, json.dumps(bad, indent=1)[:4000]


def test_e1r3_sweep_surface_is_complete(branch_run):
    import pythscribe.gradio as G

    rows, meta = branch_run
    assert meta["surface_problems"] == [], meta["surface_problems"]
    returns, params = S.surface_of(G)
    assert (meta["surface"]["returns"], meta["surface"]["params"]) == (list(returns), list(params))
    assert S.configure(returns, params) == []
    sig = S.signatures(S.KERNELS)
    swept = {sig[row["kernel"]] for row in rows.values()}
    assert {(p, r) for p in params for r in returns} <= swept
    assert {row["entry"].split(":")[0] for row in rows.values()} == set(S.DRIVERS) | set(S.CLIENT_DRIVERS.values())
    assert len(rows) == meta["expected_cells"] == sum(len(v) for v in S.CASES.values()) * len(S.ENTRIES)


def fixed_row_problems(rows: dict, meta: dict, ids=None) -> list[str]:
    """Every way the README's pinned rows can drift: class, the PATH that produced the value, the lowered set.
    `ids`: only these row ids (a control's sub-sweep); None = all, and a missing row is a problem."""
    out = []

    def row(k):
        if k not in rows:
            if ids is None:
                out.append(f"{k}: missing")
            return None
        return None if ids is not None and k not in ids else rows[k]

    for k in B2_ROWS + STR_ARG_ROWS:
        if (r := row(k)) is not None and r["cls"] != "match":
            out.append(f"{k}: cls {r['cls']} (want match): {r['got']}")
    for k in LOUD_ROWS:
        if (r := row(k)) is not None and r["cls"] != "refused":
            out.append(f"{k}: cls {r['cls']} (want refused): {r['got']}")
    for k, path in PATH_PINS.items():
        if (r := row(k)) is None:
            continue
        g = r["got"]
        if path == "no-tab":  # routed to the fallback at dispatch (`browser_refused`): the tab never saw the call
            if r["cls"] != "match" or g.get("path") != "python-fallback" or not str(g.get("route", "")).startswith("fallback (no tab)"):
                out.append(f"{k}: cls {r['cls']} path {g.get('path')!r} route {g.get('route')!r} (want match, no tab): {str(g)[:200]}")
        elif r["cls"] != "match" or g.get("path") != path:
            out.append(f"{k}: cls {r['cls']} path {g.get('path')!r} (want match via {path}): {str(g)[:200]}")
        elif path == "python-fallback" and not g.get("browser_error"):
            out.append(f"{k}: python-fallback without the tab's browser_error (routed around the tab?): {g}")
        elif path == "browser-wasm" and g.get("browser_error"):
            out.append(f"{k}: browser-wasm with a browser_error: {g}")
    # the kernels of THIS run, rebuilt from the surface it recorded (never the module globals another test configured)
    src, gen_cases, _ = S.generated(tuple(meta["surface"]["returns"]), tuple(meta["surface"]["params"]))
    sig = S.signatures(S.HAND_KERNELS + src)
    want_lowered = {k: sig[k][1] in TAB_RETURNS for k in {**S.HAND_CASES, **gen_cases}}
    if meta["lowered"] != want_lowered:
        diff = {k: (meta["lowered"].get(k), want_lowered.get(k)) for k in set(meta["lowered"]) | set(want_lowered)
                if meta["lowered"].get(k) != want_lowered.get(k)}
        out.append(f"lowered set != the README's in-tab returns (got, want): {diff}")
    return out


def unsettled(rows: dict) -> dict[str, int]:
    """Rows whose outcome never arrived: a dead Node chunk (`harness-error`) or a row never settled (`pending`)."""
    counts: dict[str, int] = {}
    for r in rows.values():
        if r["cls"] in UNSETTLED:
            counts[r["cls"]] = counts.get(r["cls"], 0) + 1
    return counts


def fresh_nan_problems(rows: dict, arch: str) -> list[str]:
    """The fresh-NaN rows on the tab legs and client_side carry this architecture's pinned bits, and the negation
    flips exactly the sign (propagation, every architecture)."""
    pins = FRESH_NAN_PINS.get(arch)
    if pins is None:
        return [f"no FRESH_NAN_PINS entry for architecture {arch!r}: run the sweep there and pin its bits"]
    out = []
    for k in S.FRESH_NAN_KERNELS:
        for c in ("big", "neg_big"):
            for e in ("gradio:tab", "streamlit:tab", "client_side:tab"):
                r = rows[f"{e}|{k}|{c}"]
                if r["cls"] not in ("match", "nan-sign-pin") or r["got"].get("obs", {}).get("bits") != pins[k]:
                    out.append(f"{r['id']}: {r['cls']} {r['got']} (want bits {pins[k]})")
    a, b = (int.from_bytes(bytes.fromhex(pins[k]), "little") for k in S.FRESH_NAN_KERNELS)
    if a ^ b != 1 << 63:
        out.append(f"pins {pins} do not differ by exactly the sign bit")
    return out


def test_e1r3_sweep_fixed_rows_stay_fixed(branch_run):
    rows, meta = branch_run
    assert fixed_row_problems(rows, meta) == []


def test_e1r3_sweep_every_row_is_settled(branch_rows):
    assert unsettled(branch_rows) == {}


def test_e1r3_sweep_fresh_nan_is_pinned(branch_rows):
    import platform

    machine = platform.machine()
    assert fresh_nan_problems(branch_rows, _ARCH.get(machine.lower(), machine)) == []


def test_e1r3_sweep_catalogue_rows_are_pinned(branch_rows):
    pins = json.loads(PINS.read_text(encoding="utf-8"))
    got = {k: outcome_pin(r) for k, r in branch_rows.items() if r["case"] in S.CATALOGUE_R4}
    assert set(got) == set(pins), (sorted(set(got) ^ set(pins))[:20])
    changed = {k: (pins[k], got[k]) for k in pins if got[k] != pins[k]}
    assert changed == {}, json.dumps(changed, indent=1)[:4000]
    # every pinned outcome is loud or CPython's own value: never a silent different value
    assert not any(p.startswith("MISMATCH") for p in pins.values())


def test_e1r3_sweep_match_floor(branch_rows):
    counts: dict[str, int] = {}
    for r in branch_rows.values():
        counts[r["cls"]] = counts.get(r["cls"], 0) + 1
    assert counts.get("match", 0) >= MATCH_FLOOR, counts


# the lone-surrogate str RESULT rows of the Gradio tab (the README's return-direction clause)
STR_RETURN_TAB_ROWS = [f"gradio:tab|k_sid|{c}" for c in ("lone_high", "lone_low", "long_lone")]


@pytest.mark.parametrize("mutant,only,red", [
    ("decimal_int_wire", "k_pow10,k_iid", [r for r in B2_ROWS if "k_pow10|n4300" in r or "k_iid|ten_4300" in r]),
    ("raw_args", "k_slen", [r for r in STR_ARG_ROWS if "k_slen" in r]),
    ("int_for_float", "k_fid", None),  # None: the control is a MISMATCH appearing
    ("str_return_throws", "k_sid,k_slen", "path"),  # every row stays `match`; the PATH pins go RED
    ("kill_chunk", "k_iid,k_sid", "settled"),  # one Node chunk dies; its rows must not settle as fallback matches
], ids=list(S.MUTANTS))
def test_e1r3_sweep_controls_red(tmp_path, mutant, only, red):
    _need_tools()
    rc, rows, meta, log = _run(tmp_path, "--only", only, "--mutant", mutant)
    assert rc == 0, log
    if red is None:
        assert any(r["cls"] == "MISMATCH" for r in rows.values()), f"{mutant}: no MISMATCH (the sweep is vacuous)"
    elif red == "path":
        # the class-only check of r4 stays GREEN on this mutant (the fallback answers with the same value) ...
        assert all(rows[k]["cls"] == "match" for k in STR_RETURN_TAB_ROWS), [rows[k]["got"] for k in STR_RETURN_TAB_ROWS]
        # ... the PATH pins go RED, naming each lone-surrogate result row of the Gradio tab
        probs = fixed_row_problems(rows, meta, ids=set(rows))
        assert all(any(p.startswith(k + ":") and "python-fallback" in p for p in probs) for k in STR_RETURN_TAB_ROWS), probs
        # the argument-only rows (`k_slen` returns a float) still compute in the tab: the mutant is the RETURN arm only
        assert not any(p.startswith("gradio:tab|k_slen|") for p in probs), probs
    elif red == "settled":
        bad = unsettled(rows)
        assert bad != {}, f"{mutant}: a dead Node chunk settled as fallback matches\n{log}"  # the gate's predicate: RED
        dead = [r for r in rows.values() if r["cls"] == "harness-error"]
        # exactly ONE chunk died (the first kernel's tab jobs: k_iid) ...
        assert 0 < len(dead) <= S.CHUNK and {r["kernel"] for r in dead} == {"k_iid"}, (bad, log)
        assert all(r["got"]["kind"] == "harness-error" and r["entry"].endswith(":tab") for r in dead), dead[:3]
        # ... and the rest of the run settled from the tab: a PARTIAL failure
        assert any(r["kernel"] == "k_sid" and r["got"].get("path") == "browser-wasm" for r in rows.values())
    else:
        still = [k for k in red if rows[k]["cls"] == "match"]
        assert still == [], f"{mutant}: these rows stayed green: {still}"


def test_e1r3_sweep_control_sets_are_pinned():
    """fable r4 NIT: a mutant deleted from the tables (and its parametrize row) must not shrink the controls silently."""
    assert S.MUTANTS == ("decimal_int_wire", "raw_args", "int_for_float", "str_return_throws", "kill_chunk")
    assert S.NODE_MUTANTS == ("str_return_throws", "kill_chunk")
    assert S.SURFACE_MUTANTS == ("new_return_type", "new_param_type", "new_adapter", "new_client")


@pytest.mark.parametrize("mutant,needle", [
    ("new_return_type", "return type 'list[str]' has no generator rule"),
    ("new_param_type", "parameter type 'list[bool]' has no generator rule"),
    ("new_adapter", "adapter module pythscribe.sweepfake is not driven"),
    ("new_client", "in-tab client pythscribe.gradio.sweepfake_client.client_side is not driven"),
], ids=list(S.SURFACE_MUTANTS))
def test_e1r3_sweep_surface_controls_red(tmp_path, mutant, needle):
    _need_tools()
    rc, _rows, meta, log = _run(tmp_path, "--only", "k_bid", "--mutant", mutant)
    assert rc == 3, f"{mutant}: the sweep stayed green on a grown surface\n{log}"
    assert any(needle in p for p in meta["surface_problems"]), meta["surface_problems"]
    assert "SURFACE INCOMPLETE" in log


def test_e1r3_sweep_missing_tool_fails_in_required_mode(monkeypatch):
    """The paired control of the registration fix: under the gate's required mode a missing tool FAILS, never skips."""
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None)
    monkeypatch.setattr(conftest, "REQUIRE_ORACLE", True)
    with pytest.raises(pytest.fail.Exception, match="REQUIRED oracle prerequisite missing: .*node"):
        _need_tools()
    monkeypatch.setattr(conftest, "REQUIRE_ORACLE", False)
    with pytest.raises(pytest.skip.Exception):
        _need_tools()
