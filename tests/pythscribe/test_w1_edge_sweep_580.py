"""W1 EDGE SWEEP (plans/PLAN_W1.md; round 3, Codex r1 B1, B3, B4 and r2 B2, B3): the generated cross product of
`_w1_sweep.py` (its docstring lists the axes) through every WASM host, CPython 3.14.7 the oracle, judged by THE shared
exact judge (`tests/sweep_judge/`) and the committed pins (`w1_sweep_pins.json`).

#580 (the shim's `list[float]` arm checks every element with THE JS-host float rule `__pyHostIsFloat`, never the
`Float64Array.set` coercion) and W1 r2 B1 (each caller-supplied slot is read ONCE) are rows of this sweep.

Gates:
  * the lanes are introspected from the shim AND the server, and agree; every lane has kernels;
  * the case space is the generated cross product (its size is computed from the generator, and pinned);
  * `gate()` is green: no UNCLASSIFIED cell, every non-MATCH cell pinned with its exact outcome and reason;
  * the lone-surrogate str cells are classified: carried where a twin answers (the js+wasm glue, the `@wasm`
    decorator's documented CPython reroute), a LOUD R-A4-10 refusal on the twinless hosts (pinned, and
    docs/known-limitations.md "W1");
  * the shim (node, Chromium, built chunk) and the twinless glue give ONE outcome on the float lanes (one rule);
  * an ACCESSOR element (a getter: 0.5, then 2.0) crosses as its FIRST read on every shim leg;
  * the `@wasm` leg PROVES its path: every kernel inside the decorator's FFI grammar is bound on the server path
    (the cells record wasm / python-body per call); the batch leg runs with `fallback="raise"`.
  * the Codex r2 cells are generated and classified: `len_list_float([True])`, the empty-list assignment, a scalar
    float box (refused loudly on the shims, as on main: its identity cannot cross).
Paired controls (each RED): a wrong TypeError message and a substituted opaque object fed to the comparator; identity
alone; the W1 r1 element double-read shim (the getter row); the #580 element check cut (the coercions come back);
W1 r2's scalar float box acceptance (the identity loss comes back).

Round 4 (Codex r3 B2, B3, B4): the length axis (`_w1_sweep.LENGTHS`: 0, 1, 2, 31, 32, 33, 64, 65, 1000) x the block
boundary slots x the element kinds x (JS) an accessor or a side-effecting float box at those slots, the empty typed
arrays, and the assignment into every buffer form (`set0_list_float((), 0.5)` is CPython's TypeError). New controls
(each RED): round 3's block read (the ordering witness: a box at slot 0 that writes slot 1), a fast-body double read
(the 32-element getter), the post-walk length re-check cut (an accessor that appends), and a `new Number(1.0)`
substituted for a float result (the judge's V8 observer sees the runtime's float brand).

Round 5 (Codex r4 B1): the position axis is derived from the shim's BLOCK, and the full catalogue sits at each derived
position (`at_L`, `first_L`, and after a float box on the slow path). MUTANT ADEQUACY: eight mutants of
`__pyF64ListIn` / `__pyF64ListSlow` (`MUTANTS`; plans/MUTANTS_W1.md) must each turn generated rows RED, including the
named rows. The Codex r4 witness (`first_list_float([-0.0] + [0.25] * 31)` is -0.0, and -nan keeps its sign at every
derived position) is asserted on every shim leg.

Round 6 (Opus r5 B1): the STATEMENT axis (`_w1_sweep.body_cases`): every one of `__pyF64ListIn`'s 32 unrolled statements
(`body_slots()`, parsed from the shim) at k = 0 and k = BLOCK of a 65-element list x the full catalogue, a distinct
filler per slot, an accessor per slot, and a fresh (poisoned) buffer per cell. Opus's surviving mid-body mutants
(`copyerr-slot15`, `swap-14-15`, `reread-slot15`, ...) are planted and each must die. The catalogue gains the NaN
payloads (a signalling NaN crosses quieted: a documented value-domain row, `reason()`).

Round 7 (Codex r6 B1, orchestrator option (b)): the ELEMENT-KIND axis of the slow path (`_w1_sweep.slow_cases`): the
kinds are derived from the tests `__pyF64ListSlow` applies (`slow_branches()`, parsed from the shim): a plain Number, a
constant and a CHANGING accessor, a float box, a Proxy of one, branded valueOf / Symbol.toPrimitive objects, a changing
accessor of a box, the refused kinds, and a throwing read / conversion; crossed with the position relative to the switch
into the slow path at every derived switch point, and the catalogue. `cross_list_cases`: a list-0 read that resizes list 1.
Codex's `v[k] = a[k]` (`reread-slow`) and six more mutants of the slow path and `call` must each die. The measured
branch coverage of the changed functions is `test_w1_coverage.py`.

Round 8 (Codex r7 B1, orchestrator option (b)): the CALL-COUNT observable. The ECMA-262 steps the slow path applies to an
element (`[[Get]]`, the brand read, Number -> ToNumeric -> ToPrimitive -> OrdinaryToPrimitive -> ToNumber; the branch
table in plans/RCA_W1.md section 7) are transcribed into the generator's model, every user-hookable step is a STATEFUL,
COUNTED hook (an index accessor, the brand accessor, @@toPrimitive / valueOf / toString accessors and functions, a Proxy's
get / has / getOwnPropertyDescriptor traps; on a plain object, a branded and an unbranded Number subclass, `new Number`),
the hooks' first answers are the FULL catalogue, and every hooked row is judged on value AND per-hook call counts
(`x.hooks`). Codex's double-conversion mutant (`conv-twice-slow`) and four of mine die (`valueOf-direct-slow` on counts
alone); Codex's `rms_gain` witness is 2.0 with one valueOf call on every shim copy. B2: the Array lanes take the full
catalogue AS the array argument (`arg:None`: CPython's TypeError), and the host-ABI rows (`lane` "abi") reach the
contract arms of `call`, `settleCall` and `__pyOvfError` (`test_w1_coverage.py` gates them whole).

Round 9 (Codex r8 B1-B3; the coverage policy, plans/RCA_W1.md section 8): the boundary no longer CONVERTS a foreign
object. A non-Number `list[float]` element is admitted only as the runtime's own float box (`__pyF64Box`, no hook
called), every other element is a TypeError naming the index and the kind, with ZERO hook calls. The r8 conversion model
is deleted; the ADMIT / REFUSE axis (`_w1_sweep.ADM_KINDS`, derived from `__pyF64Box`'s tests) x position x length is
judged on value, the exact refusal and the call counts. The brief's controls: `hook-call-on-refuse` (RED on counts
alone) and `admit-number-wrapper`. B2: every non-list value as an Array argument is CPython's kind (TypeError) with the
pinned message on every twinless host.

One bit is not pinned (docs/known-limitations.md D17): on the two Chromium legs a signalling NaN may come back with its
quiet bit set (`_w1_sweep.outcomes`, the one place). Controls, each RED: a sign flip, a payload change, the quiet bit on
any other leg, one bit of a cell that sends no signalling NaN. The batch lane runs on both pandas string storages.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import Counter

import pytest

from conftest import REPO, REQUIRE_ORACLE, gate, gate_import
import _w1_hosts as H
import _w1_sweep as S
from _w1_runner_js import RUNNER_JS

gate_import("wasmtime")
gate_import("numpy")

HERE = REPO / "tests" / "pythscribe"
PINS = HERE / "w1_sweep_pins.json"
ROWS = 331961  # r10: + the 4-way cross product (26,880 per shim leg) and the registry-state axis; r11: + forged-brand, 2 states, 2 registry rows; the marshal axis, the trap causes and the heap limit; + the pyarrow batch leg and 2 array-storage cells
# the shim's list[float] loop (W1 r3): the fast path's tail read, and the slow path's refusal
F64_TAIL = '    x = a[k];\n    if (typeof x !== "number") return __pyF64ListSlow(v, a, n, k, x);\n    v[k] = x;\n'
# r4: the fast body's last slot, and the same slot stored by a SECOND read (Codex r3 B3's fast-body double-read mutant)
F64_BODY31 = ('    x = a[k + 31]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 31, '
              + ", ".join(f"x{q}" for q in range(31)) + '), a, n, k + 31, x); v[k + 31] = x;\n')
BODY31_DOUBLE_READ = F64_BODY31.replace("v[k + 31] = x;", "v[k + 31] = a[k + 31];")
# r4: round 3's fast path (Codex r3 B2): a whole 32-slot block read BEFORE any box in it is converted
F64_FAST_BEGIN = "function __pyF64ListIn(v, a) {"
F64_SLOW_BEGIN = "// The slow path of `__pyF64ListIn`"
R3_BLOCK_READ = """function __pyF64ListIn(v, a) {
  const n = a.length;
  let k = 0;
  for (; k + 32 <= n; k += 32) {
    const got = [];
    for (let j = 0; j < 32; j++) got.push(a[k + j]);
    if (got.some((x) => typeof x !== "number")) return __r3Slow(v, a, n, k, got);
    for (let j = 0; j < 32; j++) v[k + j] = got[j];
  }
  for (; k < n; k++) {
    const x = a[k];
    if (typeof x !== "number") return __r3Slow(v, a, n, k, [x]);
    v[k] = x;
  }
  return n;
}
function __r3Slow(v, a, n, k, got) {
  for (let j = 0; k < n; k++, j++) {
    const x = j < got.length ? got[j] : a[k];
    if (typeof x === "number") v[k] = x;
    else if (__pyHostIsFloat(x)) v[k] = Number(x);
    else return ~k;
  }
  return n;
}

"""
POST_WALK_LEN = "  // W1 r4 (the sweep's length axis): an element read that resized THIS list"
R1_DOUBLE_READ = F64_TAIL.replace("    v[k] = x;\n", "    v[k] = a[k];\n")  # the stored value is a second read
F64_REFUSE = "      if (f === undefined) { __pyF64Refused = x; return ~k; }\n      v[k] = f;\n"
CHECK_CUT = "      v[k] = f === undefined ? Number(x) : f;\n"  # the #580 element check cut (main's coercion)
SCALAR_FLOAT = '          exactOr(typeof x === "number", i, "a float (a number)");\n          callArgs[__pyAKey(i)] = x;\n'  # nanprop r7: the record field
R2_BOX_ACCEPT = ('          exactOr(__pyHostIsFloat(x), i, "a float (a number or a float box)");\n'
                 '          callArgs[__pyAKey(i)] = Number(x);\n')  # W1 r2: the box accepted, a fresh Number returned
FLOAT_LANES = ("float", "list[float]")
JS_SHIM_LEGS = ("shim-node", "shim-browser", "chunk-browser")
LONE = ("'\\ud800'", "'\\udc00'")


def _sweep(tmp_path, legs=None, shim=None, extra_env=None) -> list[dict]:
    out = tmp_path / "rows.json"
    cmd = [sys.executable, "-X", "utf8", "-W", "ignore", "-c",  # the sweep's text-mode precondition (_utf8_mode.py)
           f"import sys; sys.path.insert(0, {str(HERE)!r}); import _w1_sweep as s; raise SystemExit(s.main())",
           "--tree", str(REPO), "--pyths", str(H.pyths()), "--out", str(out)]
    if legs:
        cmd += ["--legs", ",".join(legs)]
    if shim:
        cmd += ["--shim", str(shim)]
    env = os.environ | dict(PYTHONHASHSEED="0", **(extra_env or {}))  # the judge observes str hashes (salted per process otherwise)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, env=env)
    assert r.returncode == 0, r.stderr[-4000:]
    rows = json.loads(out.read_text(encoding="utf-8"))
    _UNREG[str(out)] = json.loads(out.with_name(out.name + ".unregistered.json").read_text(encoding="utf-8"))
    return rows


_UNREG: dict = {}  # W1 r11: per sweep run, the glue-made boxes the registry did not attest


def _legs():
    gate(H.browser_available(), "playwright (node) + Chromium are required for the browser legs")
    gate_import("pandas")
    if not S.has_pyarrow():  # a run that requires every oracle fails here; any other runs without that one leg
        assert not REQUIRE_ORACLE, "pyarrow is required for the batch-pyarrow leg"
        return sorted(S.ALL_LEGS - {"batch-pyarrow"})
    return sorted(S.ALL_LEGS)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    return _sweep(tmp_path_factory.mktemp("w1sweep"), _legs())


@pytest.fixture(scope="module")
def pins():
    return S.load_pins(PINS.read_text(encoding="utf-8"))


def _by(rows):
    return {S.key(r): r for r in rows}


def test_lanes_are_introspected_from_both_hosts_and_all_have_kernels():
    lanes = S.lanes(H.SHIM_COPIES["ffi"])
    assert set(lanes) == S.py_lanes()
    assert {"int", "float", "bool", "str", "list[int]", "list[float]", "list[bool]"} <= set(lanes)
    assert all(S.kernel_templates(ln) for ln in lanes)
    with pytest.raises(KeyError):
        S.kernel_templates("list[str]")  # a lane with no template is an error, never a silent skip


def test_case_space_is_the_generated_cross_product(rows):
    klist = S.kernels(S.lanes(H.SHIM_COPIES["ffi"]))
    js = sum(len(S.cases(ln, fn, pt, js=True)) for ln, fn, pt, _r, _i in klist)
    py = sum(len(S.cases(ln, fn, pt, js=False)) for ln, fn, pt, _r, _i in klist)
    batch = sum(len(S.catalogue()) for ln, fn, pt, _r, _i in klist if (ln in S.SCALAR or ln == "str") and len(pt) == 1)
    body = sum(len(S.body_cases(ln, fn)) for ln, fn, pt, _r, _i in klist)  # r6: the shim legs only
    assert body == 65 + 65 * len(S._vals(True)) + 1 + 65 + 65 * len(S._vals(True))  # at_L: 65 fillers + 65 x V; sum_L: 1 + 65 getters + 65 x V
    # r7: the slow-path axis (at_list_float, the shim legs): 4 switch points x (every probe at the switch slot + each
    # continuing switch x every probe at s - 1 / s + 1 / n - 1 + each refusing switch x 3 probes at s + 1 / n - 1)
    slow = sum(len(S.slow_cases(ln, fn)) for ln, fn, pt, _r, _i in klist)
    # r8: behind the `box` switch every probe (`slow_probes()`), behind every other continuing switch the `few` probes;
    # r9: every probe at the switch slot again in a Proxy array (`pslow`), but the catalogue and index-accessor probes
    npr, few = len(S.slow_probes()), len(S.slow_probes(full=False))
    npx = npr - sum(1 for lab, _e in S.slow_probes() if lab.startswith(("cat:", "get-chg(")))
    sw = S.slow_switches()
    cont, refuse = sum(1 for _l, _e, c in sw if c), sum(1 for _l, _e, c in sw if not c)
    behind = npr + (cont - 1) * few
    t = len(S.SLOW_THROWS) + 1
    per_s = {0: (npr + npx + 2 * behind + refuse * 2 * t), S.BLOCK - 1: (npr + npx + 3 * behind + refuse * 2 * t),
             S.BLOCK: (npr + npx + 3 * behind + refuse * 2 * t), 2 * S.BLOCK: (npr + npx + 1 * behind)}
    assert slow == sum(per_s.values()), (slow, per_s)
    # r10 (Codex r9 B2): THE 4-way cross product (kind x value x length x position x context), asserted complete
    hook = sum(len(S.cross_cases(ln, fn)) for ln, fn, pt, _r, _i in klist)
    assert hook == S.cross_combinations(), hook
    assert sum(len(S.cross_list_cases(ln)) for ln in ("list[int]", "list[float]", "list[bool]")) == 2 + 4 + 2
    abi_shim, abi_glue = len(S.abi_cases("shim")), len(S.abi_cases("glue"))
    # r10: the registry-state axis, on the node legs (glue-twin skips the non-extensible state: its runtime import)
    reg = len(S.registry_cases())
    nst = len(S.REG_STATES)
    # the marshal axis (shim-node): growth at 7 slots x (no box, a box at every other slot) x 2 kernels, and without a box
    # on the two scalar lanes; per dtype 10 storage relations x 3 kernels x 2 elements, and 2 views refused whole; the
    # allocator (2), a caller's allocation (2), the kernel's own memory (4 objects x 3 positions, and one row of a list)
    nd = len(S.marshal_dtypes())
    assert {f"Array[{d}]" for d in S.marshal_dtypes()} == {ln for ln in S.lanes(H.SHIM_COPIES["ffi"]) if ln.startswith("Array[")}
    marshal = len(S.marshal_cases())
    assert marshal == 7 * (2 * S.BLOCK + 1) * 2 + 2 * 7 * 2 + nd * (10 * 3 * 2 + 2) + 2 + 2 + 4 * 3 + 1, marshal
    want = {**{lg: js + body + slow + hook for lg in ("shim-browser", "chunk-browser")},
            "shim-node": js + body + slow + hook + abi_shim + nst * reg + marshal,
            "glue-twin": js + abi_glue + (nst - 1) * reg + 2, "glue-edge": js + abi_glue + nst * reg,
            "server-raw": py, "server-deco": py, "batch-python": batch}
    if S.has_pyarrow():
        want["batch-pyarrow"] = batch
    assert Counter(r["leg"] for r in rows) == want
    assert len(rows) == sum(want.values()) == ROWS - (0 if S.has_pyarrow() else batch)


def test_every_glue_made_box_is_registered(rows):
    """W1 r11 (Codex r10 B1): every float box a freshly compiled glue returns (both glue legs) is attested by the shared
    registry; the probe also runs the glue's checker (its coverage). RED control: the producer mutants below."""
    assert rows
    ((_out, unreg),) = [(o, u) for o, u in _UNREG.items() if "w1sweep" in o][:1] or [(None, None)]
    assert unreg == [], unreg[:5]


def test_gate_is_green(rows, pins):
    bad = S.gate(rows, pins)
    assert bad == [], "\n".join(bad[:60])


def test_lone_surrogate_cells_are_classified(rows):
    cells = [r for r in rows if r["lane"] == "str" and r["value"] in LONE]
    # 2 kernels x 2 lone surrogates x 7 per-call legs, + the 1-param ident_str x 2 on each batch leg
    batch_legs = {r["leg"] for r in rows} & set(S.BATCH_LEGS)
    assert len(cells) == 2 * 2 * len(S.ALL_LEGS - set(S.BATCH_LEGS)) + 2 * len(batch_legs)
    for r in cells:
        if r["leg"] in ("glue-twin", "server-deco"):
            assert r["class"] == "MATCH", r  # carried: the twin / the documented CPython reroute answers
            if r["leg"] == "server-deco":
                assert r["path"] == "python-body", r
        elif r["leg"] == "batch-pyarrow":  # pandas refuses to build the column, for both engines: nothing crosses
            assert r["class"] == "MATCH" and r["storage"] == "refused by pandas", r
            assert r["got"]["type"] == "builtins.UnicodeEncodeError", r
        elif r["leg"] == "batch-python":  # `fallback="raise"`: no twin by request, the engine's own loud UTF-8 refusal
            assert r["class"].startswith("R-A4-10 strict str codec"), r
            assert "is not valid UTF-8 (surrogates not allowed" in r["got"]["str"], r
        else:
            assert r["class"].startswith("R-A4-10 strict str codec"), r
            assert "lone surrogate" in r["got"]["str"] and "refused at the WASM boundary" in r["got"]["str"], r
    doc = (REPO / "docs" / "known-limitations.md").read_text(encoding="utf-8")
    assert "W1 — a lone surrogate in a `str` argument" in doc


def test_the_batch_lane_runs_on_both_string_storages(rows):
    """Each batch leg holds its `str` columns in its own storage, and the 16 cells the storage decides: 14 lone-surrogate
    cells (pandas refuses to build the pyarrow column; the engine refuses the python one) and two `str`-subclass cells
    (pyarrow storage keeps the text, so the kernel runs and answers as CPython; python storage keeps the object, refused)."""
    by, legs = _by(rows), {r["leg"] for r in rows}
    assert "batch-python" in legs and ("batch-pyarrow" in legs) == S.has_pyarrow()
    fns = [(ln, fn) for ln, fn, pt, _r, _i in S.kernels(S.lanes(H.SHIM_COPIES["ffi"])) if (ln in S.SCALAR or ln == "str") and len(pt) == 1]
    for leg in legs & set(S.BATCH_LEGS):
        cells = [r for r in rows if r["leg"] == leg and "storage" in r and r["value"] not in LONE]
        assert cells and {r["storage"] for r in cells} == {S.BATCH_LEGS[leg]}, leg
    for lane, fn in fns:
        for v in LONE:
            c = by[f"batch-python|{lane}|{fn}|{v}"]
            assert "is not valid UTF-8 (surrogates not allowed" in c["got"]["str"], c
            if "batch-pyarrow" in legs:
                c = by[f"batch-pyarrow|{lane}|{fn}|{v}"]
                assert c["storage"] == "refused by pandas" and c["got"]["type"] == "builtins.UnicodeEncodeError", c
    for k in ("bool|op_bool", "str|ident_str"):
        c = by[f"batch-python|{k}|StrSub('a')"]
        assert c["got"]["kind"] == "raise" and "is not exactly str" in c["got"]["str"], c
        if "batch-pyarrow" in legs:
            c = by[f"batch-pyarrow|{k}|StrSub('a')"]
            assert c["class"] == "MATCH" and c["got"]["kind"] == "value", c


def test_a_signalling_nan_crosses_by_the_arrays_storage(rows):
    """One call, one signalling NaN, two storages of the caller's array: from raw doubles the engine sets the quiet bit,
    from objects it keeps every bit. (The other `first_list_bool` cells leave the storage to how the array was built.)"""
    by = _by(rows)
    got = {st: by[f"glue-twin|list[bool]|first_list_bool|snan:7ff4000000000001 in {st}-storage array"] for st in ("a double", "an object")}
    assert (got["a double"]["got"]["bits"], got["a double"]["class"]) == ("7ffc000000000001", S.SNAN_REASON), got
    assert (got["an object"]["got"]["bits"], got["an object"]["class"]) == ("7ff4000000000001", "MATCH"), got


def test_the_shims_and_the_twinless_glue_follow_one_rule(rows):
    by = _by(rows)

    def out(r):  # the accept / refuse decision (the shim and glue decode a returned value by different contracts)
        g = r["got"]
        return ("raise", g["type"]) if g["kind"] == "raise" else ("ok",)
    diff = []
    for r in rows:
        # a SCALAR float box (`js:box(..)` into a `float` param): the shims refuse it, as main does (Codex r2 B2: its
        # identity cannot cross); the glue's own rule still takes it (its identity on wasm-edge: pre-existing, pinned)
        scalar_box = "js:box(" in r["value"] and (r["lane"] == "float" or r["fn"].startswith("set0_"))
        # an accessor or side-effecting slot (r4) tests the READ ORDER, not the float rule: the glue reads such a
        # slot by its own (pre-existing, = main) path, pinned per cell
        effect = r["value"].rsplit(":", 1)[-1].startswith(("getter", "get ", "box sets", "box pushes", "box truncates"))
        # r10: the registry-state rows run on the node legs only (each state its own node process)
        if r["leg"] == "glue-edge" and r["lane"] in FLOAT_LANES and not effect and not scalar_box \
                and not r["value"].startswith("registry:"):
            outs = {lg: out(by[f"{lg}|{r['lane']}|{r['fn']}|{r['value']}"]) for lg in JS_SHIM_LEGS + ("glue-edge",)}
            if len(set(outs.values())) != 1:
                diff.append((r["fn"], r["value"], outs))
    assert diff == [], diff


def test_an_accessor_element_crosses_as_its_first_read(rows):
    cells = [r for r in rows if r["value"] == "getter A then B" and r["leg"] in JS_SHIM_LEGS]
    assert len(cells) == 3 * 3 * len(JS_SHIM_LEGS)  # first_L, op_L and sum_L, x the 3 list lanes
    # r4: an accessor at every boundary slot of every length (sum_L / len_L read every slot / the length)
    at = [r for r in rows if r["value"].endswith(":getter A then B") and r["leg"] in JS_SHIM_LEGS]
    want = 2 * 3 * sum(len(S.positions(n)) for n in S.LENGTHS) * len(JS_SHIM_LEGS)
    # r6: plus an accessor at EVERY slot of the 65-element statement-axis list (sum_list_float, the shim legs)
    want += (2 * S.BLOCK + 1) * len(JS_SHIM_LEGS)
    assert len(at) == want, (len(at), want)
    for r in cells + at:
        assert r["class"] == "MATCH", r


def test_the_decorator_leg_proves_its_path(rows):
    deco = [r for r in rows if r["leg"] == "server-deco"]
    unbound = {r["fn"] for r in deco if r["path"].startswith("unbound:")}
    # list[bool] is outside the decorator's FFI grammar (pre-existing; every call there is the Python body)
    assert unbound == {f for f in {r["fn"] for r in deco} if "list_bool" in f}, unbound
    assert {r["path"] for r in deco if r["fn"] in unbound} == {"unbound:signature-not-bindable"}
    for fn in {r["fn"] for r in deco} - unbound:
        ran = [r for r in deco if r["fn"] == fn and r["path"] == "wasm"]
        assert ran, fn  # the kernel itself answered (each cell's verdict is the gate's, against the pins)


# ------------------------------------------------------------------------------------------------ controls
def _red_on(rows, pins, cell) -> list[str]:
    """The gate's verdict with ONE cell replaced (the rest of the run is green): the problems naming that cell."""
    k = S.key(cell)
    swapped = [cell if S.key(r) == k else r for r in rows]
    return [b for b in S.gate(swapped, pins) if k in b]


def _one(rows, pred):
    for r in rows:
        if pred(r):
            return r
    raise AssertionError("no cell for the control")


def test_control_wrong_typeerror_message_goes_red(rows, pins):
    # a cell where CPython raises TypeError and the host MATCHes it exactly ...
    r = _one(rows, lambda r: r["class"] == "MATCH" and r["want"].get("type") == "builtins.TypeError")
    bad = json.loads(json.dumps(r))
    bad["got"]["str"] = "an entirely different TypeError message"
    bad["diff"] = S.compare(bad["got"], bad["want"])
    bad["class"] = S.reason(bad)
    assert bad["diff"] == "str"
    assert _red_on(rows, pins, bad) != []
    # ... and a PINNED refusal whose message drifts
    p = _one(rows, lambda r: r["class"].startswith("boundary refusal") and r["leg"] == "shim-node"
             and "expected exactly" in r["got"]["str"])
    drift = json.loads(json.dumps(p))
    drift["got"]["str"] = drift["got"]["str"].replace("expected exactly", "expected")
    assert drift["got"] != p["got"] and _red_on(rows, pins, drift) != []


def test_control_substituted_opaque_object_goes_red(rows, pins):
    r = _one(rows, lambda r: r["class"] == "MATCH" and r["fn"] == "ident_float" and r["leg"] == "server-deco"
             and r["want"].get("is") == [0])
    bad = json.loads(json.dumps(r))
    bad["got"] = S.norm(dict(S.J.observe(S.Opaque(), refs=[]), **{"is": []}))
    bad["diff"] = S.compare(bad["got"], bad["want"])
    bad["class"] = S.reason(bad)
    assert bad["diff"] and _red_on(rows, pins, bad) != []
    # identity alone: the same value, a different object
    same_val = json.loads(json.dumps(r))
    same_val["got"]["is"] = []
    assert S.compare(same_val["got"], same_val["want"]) == "is"
    same_val["diff"] = "is"
    same_val["class"] = S.reason(same_val)
    assert _red_on(rows, pins, same_val) != []  # a NEW identity loss is a new non-MATCH cell, never absorbed


def _mutant(tmp_path, old, new):
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    assert text.count(old) == 1, f"the control's anchor drifted: {old!r}"
    m = tmp_path / "list_buffer.mjs"
    m.write_text(text.replace(old, new), encoding="utf-8")
    return m


def test_control_w1r1_element_double_read_goes_red(tmp_path, pins):
    rows = _sweep(tmp_path, ["shim-node"], _mutant(tmp_path, F64_TAIL, R1_DOUBLE_READ))
    g = _by(rows)["shim-node|list[float]|first_list_float|getter A then B"]
    assert g["class"] != "MATCH" and g["got"]["bits"] == S.f64_bits(2.0), g  # checked 0.5, marshalled 2.0
    assert any("shim-node|list[float]|first_list_float|getter A then B" in b for b in S.gate(rows, pins))


def test_control_r3_block_read_goes_red(tmp_path, pins):
    """Codex r3 B2: round 3 read a whole 32-slot block before converting a box in it. r9: the boundary converts nothing
    (a box with a side-effecting valueOf is refused, its valueOf never called), so the ordering witness is closed by
    construction; the block read is still RED: it reads the slots PAST a refused element (a throwing accessor after a
    `new Number` raises where the walk must stop at the refusal)."""
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    a, b = text.index(F64_FAST_BEGIN), text.index(F64_SLOW_BEGIN)
    m = tmp_path / "list_buffer.mjs"
    m.write_text(text[:a] + R3_BLOCK_READ + text[b:], encoding="utf-8")
    rows = _sweep(tmp_path, ["shim-node"], m)
    k = "shim-node|list[float]|at_list_float|slow65:new-Number@0,throw-read@1"
    g = _by(rows)[k]
    assert g["got"]["kind"] == "raise" and g["got"]["str"] == S.THROW_MSG["get"], g
    assert any(k in b for b in S.gate(rows, pins))


def test_control_fast_body_double_read_goes_red(tmp_path, pins):
    """Codex r3 B3: a double read in the 32-slot body is invisible to every short list; the 32-element getter row
    (slot 31 inside the body) sees it."""
    rows = _sweep(tmp_path, ["shim-node"], _mutant(tmp_path, F64_BODY31, BODY31_DOUBLE_READ))
    k = "shim-node|list[float]|sum_list_float|len32@31:getter A then B"
    g = _by(rows)[k]
    assert g["class"] != "MATCH" and g["got"]["repr"] == "9.75" and g["want"]["repr"] == "8.25", g
    assert all(r["class"] == pins.get(S.key(r), {"class": "MATCH"})["class"] for r in rows
               if r["value"] in ("getter A then B", "one:0.5", "many:0.5")), "the short-list rows must not see it"
    assert any(k in b for b in S.gate(rows, pins))


def test_control_post_walk_length_check_cut_goes_red(tmp_path, pins):
    """r4: an accessor element that APPENDS to its own list while it is read: refused on every lane (the kernel would
    see n elements of a longer list); with the re-check cut, list[int] and list[bool] truncate silently."""
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    i = next(j for j, ln in enumerate(lines) if ln.startswith(POST_WALK_LEN))
    m = tmp_path / "list_buffer.mjs"
    m.write_text("".join(lines[:i] + lines[i + 3:]), encoding="utf-8")
    assert "length changed while it was marshalled" in lines[i + 2]
    rows = _sweep(tmp_path, ["shim-node"], m)
    bad = S.gate(rows, pins)
    for lane in ("int", "bool"):
        k = f"shim-node|list[{lane}]|len_list_{lane}|len1@0:get pushes"
        assert _by(rows)[k]["got"]["kind"] == "value" and any(k in b for b in bad), (k, bad[:10])


V8_WRAPPER_JS = r"""
const { observe, emit } = await import(process.argv[2]);
const { PyFloat } = await import(process.argv[3]);
emit({ wrapper: observe(new Number(1.0)), brand: observe(new PyFloat(1.0)), bare: observe(1.0) });  // R4-3
"""


def test_control_number_wrapper_is_not_a_float(tmp_path, rows, pins):
    """Codex r3 B4: the judge's V8 observer must see the runtime's float brand (`__isFloat`: `__pyfloat__ === true`). A
    `new Number(1.0)` in place of `op_float(0.5)`'s float result goes RED; the runtime's own `PyFloat(1.0)` MATCHes."""
    js = tmp_path / "wrap.mjs"
    js.write_text(V8_WRAPPER_JS, encoding="utf-8")
    r = subprocess.run(["node", str(js), (REPO / "tests" / "sweep_judge" / "v8_observe.mjs").as_uri(),
                        (REPO / "runtime" / "src" / "operators.js").as_uri()], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    rec = json.loads(r.stdout.strip().splitlines()[-1])
    assert rec["wrapper"] != rec["brand"], rec  # the records differ: the brand is observed
    want = S.J.observe(1.0)
    assert S.J.compare(want, S.J.decode_v8(rec["brand"])) == []
    assert S.J.compare(want, S.J.decode_v8(rec["wrapper"])) != []
    cell = _one(rows, lambda c: c["leg"] == "glue-twin" and c["fn"] == "op_float" and c["value"] == "0.5")
    assert cell["class"] == "MATCH" and cell["want"]["repr"] == "1.0", cell
    bad = json.loads(json.dumps(cell))
    bad["got"] = S.norm(S.J.decode_v8(rec["wrapper"]))
    bad["diff"] = S.compare(bad["got"], bad["want"])
    bad["class"] = S.reason(bad)
    assert bad["diff"] and _red_on(rows, pins, bad) != []


# ------------------------------------------------------------------------------- W1 r5: mutant adequacy (Codex r4 B1)
# cloud_rules "Edge sweep" step 5 / REVIEW.md "A sweep proves its coverage by killing mutants": mutants of the CHANGED
# lines of the shim's `list[float]` loop (`__pyF64ListIn`: the unrolled body and the tail). Each must turn at least one
# GENERATED row RED (the gate against the committed pins), including the named rows below. plans/MUTANTS_W1.md is the
# table (mutant, file:line, the rows killed).
def _body(line: str) -> bool:
    """A line of the unrolled 32-slot body (`x = a[k + j]; if (...) return ...; v[k + j] = x;`), never the tail."""
    return line.startswith("    x = a[k") and '; if (typeof x !== "number") return __pyF64ListSlow(' in line


def _tail(line: str) -> bool:
    return line == "    v[k] = x;\n"


def _in_fast(text: str, edit) -> str:
    """Apply `edit(line) -> line` to the lines of `__pyF64ListIn` only; the edit must change at least one line."""
    a = text.index(F64_FAST_BEGIN)
    b = text.index(F64_SLOW_BEGIN)
    lines = text[a:b].splitlines(keepends=True)
    new = [edit(ln) for ln in lines]
    assert new != lines, "the mutant's anchor drifted (no line changed)"
    return text[:a] + "".join(new) + text[b:]


def _store(f):
    """Rewrite a body line's store `v[k + j] = x;` (or `v[k] = x;`) through `f(slot, value_expr) -> statement`."""
    def edit(ln):
        if not _body(ln):
            return ln
        m = re.search(r"v\[(k(?: \+ \d+)?)\] = x;\n$", ln)
        return ln[:m.start()] + f(m.group(1)) + "\n"
    return edit


def _swap_30_31(ln):
    if _body(ln) and ln.endswith("v[k + 30] = x;\n"):
        return ln.replace("v[k + 30] = x;", "v[k + 31] = x;")
    if _body(ln) and ln.endswith("v[k + 31] = x;\n"):
        return ln.replace("v[k + 31] = x;", "v[k + 30] = x;")
    return ln


MUTANTS = {
    # Codex r4 B1's mutant: Math.abs on every store of the 32-slot body (the tail untouched)
    "abs-body": (lambda t: _in_fast(t, _store(lambda s: f"v[{s}] = Math.abs(x);")),
                 ["list[float]|first_list_float|len32@0:-0.0", "list[float]|at_list_float|len32@31:-nan",
                  "list[float]|at_list_float|len64@32:-0.0"]),
    # a NaN canonicalized in the body (JS `NaN` is the positive quiet NaN 0x7ff8...)
    "nan-canon-body": (lambda t: _in_fast(t, _store(lambda s: f"v[{s}] = x === x ? x : NaN;")),
                       ["list[float]|at_list_float|len32@0:-nan", "list[float]|at_list_float|len33@31:-nan"]),
    # two elements reordered: body slots 30 and 31 stored into each other's place
    "reorder-body": (lambda t: _in_fast(t, _swap_30_31),
                     ["list[float]|at_list_float|len32@31:0.5", "list[float]|at_list_float|len32@31:-0.0"]),
    # an element reread: body slot 0 stored from a SECOND read of the caller's slot
    "reread-body": (lambda t: _in_fast(t, lambda ln: ln.replace("v[k] = x;", "v[k] = a[k];") if _body(ln) else ln),
                    ["list[float]|sum_list_float|len32@0:getter A then B"]),
    # the tail: Math.abs on the tail store (lists shorter than a body, and the slots after the last body)
    "abs-tail": (lambda t: _in_fast(t, lambda ln: "    v[k] = Math.abs(x);\n" if _tail(ln) else ln),
                 ["list[float]|first_list_float|len31@0:-0.0", "list[float]|at_list_float|len33@32:-nan",
                  "list[float]|at_list_float|len65@64:-0.0"]),
    # an element dropped: the tail stops one slot early (the last element is never written)
    "drop-last-tail": (lambda t: _in_fast(t, lambda ln: ln.replace("for (; k < n; k++) {", "for (; k < n - 1; k++) {")),
                       ["list[float]|at_list_float|len31@30:0.5", "list[float]|at_list_float|len65@64:1e300"]),
}


SLOW_STORE = '    if (typeof x === "number") v[k] = x;\n'


def _in_slow(text: str, new_store: str) -> str:
    """Replace the slow path's (`__pyF64ListSlow`) Number store, exactly once."""
    a = text.index(F64_SLOW_BEGIN)
    assert text.count(SLOW_STORE, a) == 1, "the mutant's anchor drifted"
    return text[:a] + text[a:].replace(SLOW_STORE, new_store, 1)


MUTANTS.update({
    # r5 self-review: the slow path stores every slot after the first non-Number (a float box at slot 0 hands it the walk)
    "nan-canon-slow": (lambda t: _in_slow(t, '    if (typeof x === "number") v[k] = x === x ? x : NaN;\n'),
                       ["list[float]|at_list_float|len32@31:-nan after box@0", "list[float]|at_list_float|len2@1:-nan after box@0"]),
    "abs-slow": (lambda t: _in_slow(t, '    if (typeof x === "number") v[k] = Math.abs(x);\n'),
                 ["list[float]|at_list_float|len33@32:-0.0 after box@0", "list[float]|at_list_float|len65@64:-inf after box@0"]),
})


# W1 r6 (Opus r5 B1): the reviewer's surviving mutants, re-planted from their descriptions, MID-body (slots 1, 14, 15,
# 30; r5's placements sat on the boundary slots the r5 axis already covered). Each must die on the r6 statement axis
# (`_w1_sweep.body_cases`: every statement x the catalogue, distinct fillers, a fresh buffer per cell).
def _slot_line(j: int):
    return f"    x = a[k + {j}]; if" if j else "    x = a[k]; if"


def _at_slot(j: int, f):
    """Apply `f(line) -> line` to the ONE body line of slot j (it must change)."""
    def edit(ln):
        if _body(ln) and ln.startswith(_slot_line(j) + " "):
            out = f(ln)
            assert out != ln, ("the slot mutant's anchor drifted", j)
            return out
        return ln
    return edit


def _slot_store(j: int, new: str):
    return _at_slot(j, lambda ln: ln.replace(f"v[k + {j}] = x;", new))


def _swap_14_15(ln):
    if _body(ln) and ln.endswith("v[k + 14] = x;\n"):
        return ln.replace("v[k + 14] = x;", "v[k + 15] = x;")
    if _body(ln) and ln.endswith("v[k + 15] = x;\n"):
        return ln.replace("v[k + 15] = x;", "v[k + 14] = x;")
    return ln


F = "list[float]|"
MUTANTS.update({
    "abs-slot15": (lambda t: _in_fast(t, _slot_store(15, "v[k + 15] = Math.abs(x);")),
                   [F + "at_list_float|body65@15:-0.0", F + "at_list_float|body65@47:-0.0"]),
    "nancanon-slot15": (lambda t: _in_fast(t, _slot_store(15, "v[k + 15] = x === x ? x : NaN;")),
                        [F + "at_list_float|body65@15:-nan", F + "at_list_float|body65@47:-nan"]),
    # Opus's copy-paste typo on line 170: slot 15 is never written (the fresh buffer's poison is read there)
    "copyerr-slot15": (lambda t: _in_fast(t, _slot_store(15, "v[k + 14] = x;")),
                       [F + "at_list_float|body65:filler@15", F + "at_list_float|body65@15:0.5",
                        F + "at_list_float|body65@14:-0.0"]),
    "reread-slot15": (lambda t: _in_fast(t, _slot_store(15, "v[k + 15] = a[k + 15];")),
                      [F + "sum_list_float|body65@15:getter A then B", F + "sum_list_float|body65@47:getter A then B"]),
    "abs-slot1": (lambda t: _in_fast(t, _slot_store(1, "v[k + 1] = Math.abs(x);")),
                  [F + "at_list_float|body65@1:-0.0", F + "at_list_float|body65@33:-nan"]),
    "abs-slot30": (lambda t: _in_fast(t, _slot_store(30, "v[k + 30] = Math.abs(x);")),
                   [F + "at_list_float|body65@30:-inf", F + "at_list_float|body65@62:-0.0"]),
    "swap-14-15": (lambda t: _in_fast(t, _swap_14_15),
                   [F + "at_list_float|body65:filler@14", F + "at_list_float|body65:filler@15"]),
    # the slow path entered one slot early from statement 15 (`k + 14`): the box is stored at 14 and read again at 15
    "obo-slowidx-15": (lambda t: _in_fast(t, _at_slot(15, lambda ln: ln.replace(
        ", a, n, k + 15, x)", ", a, n, k + 14, x)"))),
                       [F + "sum_list_float|body65@15:js:box(1.0)", F + "at_list_float|body65@15:'a'"]),
    # r6 (own): the store drops the block offset (`v[15]`): right in the first body, wrong in the second (k = 32), which
    # is why the statement axis runs each statement twice (a 2 * BLOCK + 1 list)
    "nok-slot15": (lambda t: _in_fast(t, _slot_store(15, "v[15] = x;")),
                   [F + "at_list_float|body65:filler@47", F + "at_list_float|body65@47:0.5"]),
})


# W1 r7 (Codex r6 B1, orchestrator option (b)): the reviewer's slow-path reread, plus mutants of the slow path's other
# branches and of `call`'s per-list length check (the one changed line r6's rows did not reach, COVERAGE_W1.md). Each
# must die on the r7 axes (`_w1_sweep.slow_cases`: the element kinds the slow path branches on x the switch position x
# the catalogue; `cross_list_cases`: a list-0 read that resizes list 1).
def _replace_once(old: str, new: str, after: str | None = None):
    def edit(text):
        a = text.index(after) if after else 0
        assert text.count(old, a) == 1, ("the mutant's anchor drifted", old)
        return text[:a] + text[a:].replace(old, new, 1)
    return edit


SLOW_REFUSE = "      if (f === undefined) { __pyF64Refused = x; return ~k; }\n"
SLOW_EXIT = "    if (++k >= n) return n;\n"
BOX_BEGIN = "function __pyF64Box(x) {"
MUTANTS.update({
    # Codex r6 B1: the slow path's Number store from a SECOND read (the witness: a box at 0, a changing getter at 1)
    "reread-slow": (lambda t: _in_slow(t, '    if (typeof x === "number") v[k] = a[k];\n'),
                    [F + "at_list_float|slow65:box@0,get-chg(0.5)@1", F + "at_list_float|slow65:box@31,get-chg(-0.0)@64",
                     F + "at_list_float|slow65:box-sub@32,get-chg(-0.0)@33"]),
    # the walk goes on reading after a refusal (CPython never reads the slots past the one the boundary refuses)
    "read-past-refusal-slow": (_replace_once(SLOW_REFUSE, "      if (f === undefined) { __pyF64Refused = x; const r = ~k; "
                                             "while (++k < n) a[k]; return r; }\n", F64_SLOW_BEGIN),
                               [F + "at_list_float|slow65:new-Number@0,throw-read@1",
                                F + "at_list_float|slow65:null@31,throw-read@64"]),
    # the end test one slot late (`a[n]` is read: undefined, refused)
    "exit-late-slow": (_replace_once(SLOW_EXIT, "    if (++k > n) return n;\n", F64_SLOW_BEGIN),
                       [F + "at_list_float|slow65:box@0,num(0.5)@64", F + "at_list_float|slow65@64:box(-0.0)"]),
    # `cut-alloc-len-check` (call's per-list length check cut) moved to tests/pythscribe/test_e29d3_order.py::MUTANTS3
    # (`per-turn-length-check-cut`): since e29d3 a list takes its turn after the earlier lists' hooks, so a list-0 read
    # that resizes list 1 is SEEN (CPython's order), and the check guards only a length that moves between the turn's
    # two reads (a Proxy `length` trap: round 3's `lentrap` rows; test_control_length_check_cut_goes_red above)
})


# W1 r9 (Codex r8 B1, the coverage policy) and r10 (Codex r9 B1, the TRUSTED registry; plans/RCA_W1.md section 9):
# mutants of the ADMISSION rule (`__pyF64Box`) and of the slow path's use of it. Each must die on the admit/refuse axis
# (`_w1_sweep.ADM_KINDS` x value x position x length: `cross_cases` / `slow_cases`), on value, the exact refusal, or the
# hooks' call counts (zero on every kind). The brief's controls first.
BOX_HAS = "  if (!__pyFloatBoxHas(x)) return undefined;\n"
BOX_READ = ("  // W1 r11: a registered checker attests its class's brand, not that the class is a Number subclass; a branded non-Number\n"
            "  // has no [[NumberData]] (`thisNumberValue` throws: no trap, no property) and is refused\n"
            "  try { return __pyNumData(x); } catch (e) { return undefined; }\n")
# r9's STRUCTURAL rule (the prototype walk Codex r9 B1 drove user traps through), restored as a mutant
R9_STRUCTURAL = (
    "const __pyOwn = Function.prototype.call.bind(Object.prototype.hasOwnProperty);\n"
    "const __pyProtoOf = Object.getPrototypeOf;\nconst __pyDescOf = Object.getOwnPropertyDescriptor;\n"
    "const __pyNumProto = Number.prototype;\nconst __pyToPrim = Symbol.toPrimitive;\n"
    "function __pyF64Box(x) {\n  if (typeof x !== \"object\" || x === null) return undefined;\n  let f;\n"
    "  try { f = __pyNumData(x); } catch (e) { return undefined; }\n  if (__pyOwn(x, \"__pyfloat__\")) return undefined;\n"
    "  for (let o = x; o !== null && o !== __pyNumProto; o = __pyProtoOf(o)) {\n"
    "    if (__pyOwn(o, \"valueOf\") || __pyOwn(o, \"toString\") || __pyOwn(o, __pyToPrim)) return undefined;\n"
    "    if (o !== x && __pyOwn(o, \"__pyfloat__\")) return typeof __pyDescOf(o, \"__pyfloat__\").get === \"function\" ? f : undefined;\n"
    "  }\n  return undefined;\n}\n")
SLOW_BOX_STORE = "      v[k] = f;\n"  # (not SLOW_STORE: that name is the Number store `_in_slow` mutates)
X = F + "at_list_float|"
MUTANTS.update({
    # the brief's control: a hook call re-enabled on the refused kinds (the brand read, r1-r8's first step): RED on counts
    "hook-call-on-refuse": (_replace_once(SLOW_REFUSE, "      if (f === undefined) { __pyF64Refused = x; if (x != null) "
                                          "x.__pyfloat__; return ~k; }\n", F64_SLOW_BEGIN),
                            [X + "slow65@0:plain-brand-valueOf(0.5)", X + "slow65@0:proxy-box(0.5)",
                             X + "slow65@32:numsub-brand(-0.0)", X + "cross65@64:proto-proxy-box(0.5)"]),
    # the brief's control: a `Number` wrapper admitted (the registration test cut: any genuine Number object)
    "admit-unregistered": (_replace_once(BOX_HAS, "", "function __pyF64Box(x) {"),
                           [X + "slow65@0:new-Number(0.5)", X + "slow65@31:numsub(-0.0)",
                            X + "slow65@0:setproto-number-box(0.5)", X + "cross32@31:proto-proxy-box(-0.0)"]),
    # Codex r9 B1: r9's structural walk restored: a Number with a Proxy prototype runs (or throws from) user traps
    "structural-walk-restored": (_replace_once("const __pyNumData = Function.prototype.call.bind(Number.prototype.valueOf);\n"
                                               "function __pyF64Box(x) {\n" + BOX_HAS + BOX_READ + "}\n",
                                               "const __pyNumData = Function.prototype.call.bind(Number.prototype.valueOf);\n"
                                               + R9_STRUCTURAL),
                                 [X + "slow65@0:proto-proxy-box-throw(0.5)", X + "slow65@0:proto-proxy-box(0.5)",
                                  X + "slow65@0:box-own-valueOf(0.5)", X + "cross65@32:proto-proxy-chain(-0.0)"]),
    # the registration test replaced by the STRUCTURAL brand read r1-r8 used (`x.__pyfloat__`): a user getter / a Proxy
    # trap runs, and an unregistered Number subclass carrying the brand getter is admitted
    "brand-read-for-registration": (_replace_once(BOX_HAS, "  if (!(x != null && x.__pyfloat__ === true)) return undefined;\n",
                                                  "function __pyF64Box(x) {"),
                                    [X + "slow65@0:numsub-brand(0.5)", X + "slow65@0:proto-proxy-box-throw(0.5)",
                                     X + "slow65@0:box-own-brand(0.5)"]),
    # the admitted box CONVERTED (`Number(x)`) instead of read: equal on every hook-free box, seen on the value and the
    # counts of a registered box that carries hooks
    "convert-admitted": (_replace_once(SLOW_BOX_STORE, "      v[k] = Number(x);\n", F64_SLOW_BEGIN),
                         [X + "slow65@0:box-own-valueOf(0.5)", X + "slow65@0:box-sub-valueOf(0.5)",
                          X + "slow65@0:box-proto-proxy-throw(0.5)"]),
    # Codex r9 B2: a CONDITIONAL sign-loss of the slow-path store (the length class of one body): the witness
    "sign-loss-slow-n32": (_replace_once(SLOW_BOX_STORE, "      v[k] = n === 32 && f === 0 ? 0 : f;\n", F64_SLOW_BEGIN),
                           [X + "cross32@31:box-sub(-0.0)", X + "cross32@0:box(-0.0)"]),
    # Codex r9 B2's mutant, as he described it: conditional on the KIND as well (a box SUBCLASS instance: one prototype
    # deeper than a box; r11: the box extends Number directly, so a subclass instance is two prototypes from
    # Number.prototype) and the length class. r9's axes never put a subclass at -0.0 in a 32-list: only the r10 cross
    # product kills it (`test_the_kind_conditional_sign_loss_is_killed_only_by_the_cross_product`)
    "sign-loss-slow-sub-n32": (_replace_once(SLOW_BOX_STORE, "      v[k] = n === 32 && f === 0 && "
                                             "Object.getPrototypeOf(Object.getPrototypeOf(x)) !== Number.prototype ? 0 : f;\n",
                                             F64_SLOW_BEGIN),
                               [X + "cross32@31:box-sub(-0.0)", X + "cross32:box@30,box-sub(-0.0)@31"]),
    # sign-loss at the last slot only (any length), and past the first block only
    "sign-loss-slow-last": (_replace_once(SLOW_BOX_STORE, "      v[k] = k === n - 1 && f === 0 ? 0 : f;\n", F64_SLOW_BEGIN),
                            [X + "cross32@31:box-sub(-0.0)", X + "cross2@1:box-own-getters(-0.0)"]),
    "sign-loss-slow-number-late": (_replace_once('    if (typeof x === "number") v[k] = x;\n',
                                                 '    if (typeof x === "number") v[k] = k > 32 && x === 0 ? 0 : x;\n',
                                                 F64_SLOW_BEGIN),
                                   [X + "cross65:box@0,num(-0.0)@64", X + "cross64:box@62,num(-0.0)@63"]),
    # the NaN sign canonicalised in the slow-path store (a box of -nan)
    "nan-canon-slow-box": (_replace_once(SLOW_BOX_STORE, "      v[k] = f !== f ? NaN : f;\n", F64_SLOW_BEGIN),
                           [X + "cross33@32:box(-nan)", X + "cross1@0:box-sub(-nan)"]),
})


# W1 r11 (Codex r10 B1/B2; plans/RCA_W1.md section 10): mutants of the CHANGED lines of the checker registry helper (the
# shim's copy: it decides the registry-state rows where the shim defines the shared registry, `registry:module-first`)
# and of the stored-value read. The "drop the brand from one producer" mutant is `test_r11_brand_dropped_from_the_
# emitted_producer_is_killed` below (it plants the emitter's class text, not the shim).
REG_SHAPE = "            if (m === null || m[1] !== m[2]) return false;\n"
REG_SLOT = '        return typeof r === "function" && exec(native, src(r)) === null ? r : make();\n'
REG_HAS = 'const __pyFloatBoxHas = (o) => typeof o === "object" && o !== null && __pyFloatBoxRegistry(o) === true;\n'
REG_BEGIN = "// <pyths-float-box-registry:begin>"
R = F + "at_list_float|registry:"
MUTANTS.update({
    # any function accepted as a checker: the runner's look-alike `(o) => true` then admits every object
    "registry-accepts-any-checker": (_replace_once(REG_SHAPE, "            if (false) return false;\n", REG_BEGIN),
                                     [R + "module-first:new-Number@0"]),
    # the parameter test cut: a checker testing another binding is accepted (it throws at admission)
    "registry-accepts-mismatched-checker": (_replace_once(REG_SHAPE, "            if (m === null) return false;\n", REG_BEGIN),
                                            [R + "module-first:new-Number@0"]),
    # a pre-installed slot accepted without the toString test: a callable Proxy is then called (its traps run)
    "registry-slot-accepts-native": (_replace_once(REG_SLOT, '        return typeof r === "function" ? r : make();\n', REG_BEGIN),
                                     [R + "not-a-registry:box@0", R + "not-a-registry:new-Number@0"]),
    # the object guard cut: a Symbol / null element reaches `#brand in x` (a TypeError of the engine's, not the refusal)
    "registry-has-no-object-guard": (_replace_once(REG_HAS, "const __pyFloatBoxHas = (o) => __pyFloatBoxRegistry(o) === true;\n",
                                                   REG_BEGIN),
                                     [X + "pslow65@0:symbol(-0.0)", X + "pslow65@0:symbol(-nan)"]),
    # a branded non-Number admitted (the stored-value read's refusal cut)
    "admit-branded-non-number": (_replace_once("  try { return __pyNumData(x); } catch (e) { return undefined; }\n",
                                               "  try { return __pyNumData(x); } catch (e) { return 0; }\n", BOX_BEGIN),
                                 [X + "cross1@0:forged-brand(-0.0)", R + "module-first:forged-brand@1"]),
})


def apply_mutant(text: str, name: str) -> str:
    return MUTANTS[name][0](text)


def killed(rows, pins) -> set[str]:
    """The cells the gate turns RED (every problem names its cell key)."""
    out = set()
    for b in S.gate(rows, pins):
        for pre in ("UNCLASSIFIED ", "NEW non-MATCH ", "CHANGED pinned ", "FIXED (re-pin) ", "GONE pinned "):
            if b.startswith(pre):
                out.add(b[len(pre):].split(": ", 1)[0])
    return out


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_mutant_is_killed_by_generated_rows(tmp_path, pins, name):
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    m = tmp_path / "list_buffer.mjs"
    m.write_text(apply_mutant(text, name), encoding="utf-8")
    rows = _sweep(tmp_path, ["shim-node"], m)
    dead = killed(rows, pins)
    assert dead, f"mutant {name} SURVIVED: an axis is missing (extend the generator, never a hand row)"
    for k in MUTANTS[name][1]:
        assert f"shim-node|{k}" in dead, (name, k, sorted(dead)[:20])


@pytest.mark.parametrize("old, new", [
    ("\\n__pyFloatBoxRegistry(__PyFloatW.__pyIsBox);\\n", "\\n"),                       # the registration dropped
    ("#pyFloatBrand; static __pyIsBox(o) { return #pyFloatBrand in o; } ", ""),  # the brand (and its checker) dropped
])
def test_r11_brand_dropped_from_the_emitted_producer_is_killed(tmp_path, pins, old, new):
    """W1 r11 (MUTANTS_W1.md "drop the brand from one producer"): the emitter's box class (`bridge.rs`
    FLOAT_BOX_CLASS_JS, the class every glue and the runner's box carry) without its registration, or without its brand
    and checker: every box the producer makes is unregistered, the shim refuses it, generated rows RED."""
    bridge = (REPO / "crates" / "pyths_codegen_wasm" / "src" / "bridge.rs").read_text(encoding="utf-8")
    assert bridge.count(old) == 1, old
    mutated = bridge.replace(old, new)
    if "__pyIsBox(o)" not in mutated.split("FLOAT_BOX_CLASS_JS: &str = ", 1)[1].split("\n", 1)[0]:
        mutated = mutated.replace("\\n__pyFloatBoxRegistry(__PyFloatW.__pyIsBox);\\n", "\\n")  # nothing left to register
    mb = tmp_path / "bridge.rs"
    mb.write_text(mutated, encoding="utf-8")
    rows = _sweep(tmp_path, ["shim-node"], None, {"W1_MUTANT_BRIDGE": str(mb)})
    dead = killed(rows, pins)
    for k in [X + "slow65@0:box(0.5)", X + "slow65@0:box-sub(-0.0)", X + "cross32@31:box-sub(-0.0)"]:
        assert f"shim-node|{k}" in dead, (k, sorted(dead)[:20])


def test_the_position_axis_is_derived_from_the_shim(tmp_path):
    """r5: BLOCK is read from `__pyF64ListIn`'s own loop; the lengths and positions follow from it, and a shim whose loop
    changed shape fails loudly (never a silently stale axis)."""
    b = S.block_size(H.SHIM_COPIES["ffi"])
    assert b == S.BLOCK == 32
    assert S.LENGTHS == (0, 1, 2, b - 1, b, b + 1, 2 * b, 2 * b + 1, 1000)
    assert S.catalogue_positions(2 * b) == [0, b - 1, b, 2 * b - 1]
    assert S.catalogue_positions(b) == [0, b - 1]
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    for i, broken in enumerate((text.replace("k + 32 <= n; k += 32", "k + 16 <= n; k += 32"),
                                text.replace("    x = a[k + 31]; if", "    // x = a[k + 31]; if"))):
        assert broken != text
        p = tmp_path / f"probe{i}.mjs"
        p.write_text(broken, encoding="utf-8")
        with pytest.raises(RuntimeError, match="re-derive the length axis|unrolls slots"):
            S.block_size(p)


def test_the_statement_axis_is_derived_from_the_shim(tmp_path):
    """r6: the body's statements are parsed from `__pyF64ListIn`; every slot of a 2 * BLOCK + 1 list is on the axis, and a
    shim whose statements change is refused (a duplicated or dropped statement), never a silently stale axis."""
    assert S.body_slots(H.SHIM_COPIES["ffi"]) == list(range(32))
    labels = [lab for lab, _a in S.body_cases("list[float]", "at_list_float")]
    for p in range(65):
        assert f"body65:filler@{p}" in labels and f"body65@{p}:-0.0" in labels and f"body65@{p}:snan:7ff4000000000001" in labels
    assert S.body_cases("list[int]", "at_list_int") == [] and S.body_cases("list[float]", "first_list_float") == []
    fills = {S.body_filler(i) for i in range(65)}
    assert len(fills) == 65 and not fills & {v for _l, v in S.catalogue() if type(v) is float}
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    dup = text.replace("    x = a[k + 15]; if", "    x = a[k + 14]; if", 1)
    p = tmp_path / "dup.mjs"
    p.write_text(dup, encoding="utf-8")
    with pytest.raises(RuntimeError, match="unrolls a slot twice"):
        S.body_slots(p)


def test_opus_r5_witness_rows_match_on_every_shim_leg(rows):
    """Opus r5 B1: the value at a MID-body slot crosses bit-exactly (`-0.0` at slot 15: 8000000000000000), the whole
    filler list reads back slot by slot, and a signalling NaN is the documented value-domain row (quiet bit set only)."""
    by = _by(rows)
    for leg in JS_SHIM_LEGS:
        for p in (1, 14, 15, 30, 47):
            c = by[f"{leg}|list[float]|at_list_float|body65@{p}:-0.0"]
            assert c["class"] == "MATCH" and c["got"]["bits"] == S.f64_bits(-0.0), c
            c = by[f"{leg}|list[float]|at_list_float|body65:filler@{p}"]
            assert c["class"] == "MATCH" and c["got"]["bits"] == S.f64_bits(S.body_filler(p)), c
            c = by[f"{leg}|list[float]|sum_list_float|body65@{p}:getter A then B"]
            assert c["class"] == "MATCH", c
        c = by[f"{leg}|list[float]|at_list_float|body65@15:snan:7ff4000000000001"]
        assert c["class"].startswith("value domain: a signalling NaN") and c["got"]["bits"] == "7ffc000000000001", c
        c = by[f"{leg}|list[float]|at_list_float|body65@15:nan:7ff80000deadbeef"]
        assert c["class"] == "MATCH" and c["got"]["bits"] == "7ff80000deadbeef", c


def test_control_snan_rule_admits_only_the_quiet_bit():
    """The sNaN value-domain rule is not a NaN wildcard: a lost sign or payload stays UNCLASSIFIED."""
    want = {"kind": "value", "type": "builtins.float", "repr": "nan", "str": "nan", "bits": "fff4000000000001"}
    for bits, ok in (("fffc000000000001", True), ("7ffc000000000001", False), ("fff8000000000000", False),
                     ("fffc000000000003", False)):
        cell = {"got": dict(want, bits=bits), "want": want, "diff": "bits", "leg": "shim-node", "lane": "list[float]",
                "value": "x"}
        assert (S.reason(cell).startswith("value domain: a signalling NaN")) is ok, bits


def test_codex_r4_witness_rows_are_generated_and_match(rows):
    """Codex r4 B1: `first_list_float([-0.0] + [0.25] * 31)` is -0.0, and -nan keeps its sign at every derived position,
    on every shim leg and the twinless glue's float lane (the shims' contract: a Number crosses bit-exactly)."""
    by = _by(rows)
    for leg in JS_SHIM_LEGS:
        c = by[f"{leg}|list[float]|first_list_float|len32@0:-0.0"]
        assert c["class"] == "MATCH" and c["got"]["bits"] == S.f64_bits(-0.0), c
        for n in S.FULL_LENGTHS:
            for p in S.catalogue_positions(n):
                for lab, x in (("-0.0", -0.0), ("-nan", -float("nan"))):
                    c = by[f"{leg}|list[float]|at_list_float|len{n}@{p}:{lab}"]
                    assert c["class"] == "MATCH" and c["got"]["bits"] == S.f64_bits(x), c
    # the full catalogue (and the JS-only values) sits at every derived position, in every lane
    for lane in ("int", "float", "bool"):
        for lab, _v in S.catalogue():
            assert f"shim-node|list[{lane}]|at_list_{lane}|len65@64:{lab}" in by
            assert f"server-raw|list[{lane}]|at_list_{lane}|len33@32:{lab}" in by


def test_control_element_check_cut_goes_red(tmp_path, pins):
    rows = _sweep(tmp_path, ["shim-node"], _mutant(tmp_path, F64_REFUSE, CHECK_CUT))
    bad = S.gate(rows, pins)
    # the #580 coercions come back: a bool element as 0/1, a str as NaN, None as 0 ... each a RED cell
    for v in ("one:True", "one:'a'", "one:None", "ok,v:True", "many:None"):
        k = f"shim-node|list[float]|first_list_float|{v}"
        assert any(k in b for b in bad), (k, bad[:20])
    assert len(bad) >= 15, bad


def test_control_r2_scalar_box_acceptance_goes_red(tmp_path, pins):
    """Codex r2 B2: W1 r2 accepted a scalar float box and returned a fresh Number (`ident_float(f) is f` lost)."""
    rows = _sweep(tmp_path, ["shim-node"], _mutant(tmp_path, SCALAR_FLOAT, R2_BOX_ACCEPT))
    g = _by(rows)["shim-node|float|ident_float|js:box(1.0)"]
    assert g["got"]["kind"] == "value" and "is" in g["diff"].split(","), g
    assert any("shim-node|float|ident_float|js:box(1.0)" in b for b in S.gate(rows, pins))


def _classified(c, pins) -> bool:
    """Documented by rule, or pinned as pre-existing with exactly this outcome (the main-vs-head data)."""
    if c["class"] != "UNCLASSIFIED":
        return True
    p = pins.get(S.key(c))
    return p is not None and p["class"] == S.PRE and p["got"] == c["got"] and p["diff"] == c["diff"]


def test_codex_r2_cells_are_generated_and_classified(rows, pins):
    by = _by(rows)
    for leg in S.ALL_LEGS - set(S.BATCH_LEGS):
        # CPython `len_list_float([True])` is 1 (a bool is an int); every host has the cell, judged and classified
        c = by[f"{leg}|list[float]|len_list_float|one:True"]
        assert c["want"]["repr"] == "1" and _classified(c, pins), c
        # the empty-container assignment: CPython raises IndexError
        e = by[f"{leg}|list[float]|set0_list_float|assign-empty:0.5"]
        assert e["want"]["type"] == "builtins.IndexError" and _classified(e, pins), e
    for leg in JS_SHIM_LEGS:  # the scalar float box: LOUD, as on main (its identity cannot cross)
        c = by[f"{leg}|float|ident_float|js:box(1.0)"]
        assert c["got"]["kind"] == "raise" and "expected exactly a float (a number)" in c["got"]["str"], c


def test_codex_r3_cells_are_generated_and_classified(rows, pins):
    by = _by(rows)
    for leg in ("server-raw", "server-deco"):
        # CPython `set0_list_float((), 0.5)` raises TypeError (a tuple has no item assignment)
        c = by[f"{leg}|list[float]|set0_list_float|tuple:assign-empty:0.5"]
        assert c["want"]["type"] == "builtins.TypeError" and _classified(c, pins), c
    for leg in ("shim-node", "shim-browser", "chunk-browser", "glue-twin", "glue-edge"):
        for ta in ("Float64Array", "Float32Array"):  # the empty JS typed arrays
            c = by[f"{leg}|list[float]|first_list_float|{ta}:[] (empty)"]
            assert c["want"]["type"] == "builtins.IndexError" and _classified(c, pins), c
    for leg in JS_SHIM_LEGS:
        # the r3 ordering witness on the sweep's sum kernel: [box(0.5) whose valueOf writes slot 1] + 31 x 0.25. r10: the
        # box is REGISTERED (made by the box constructor): admitted by its stored 0.5, its valueOf (the effect) never
        # called, so slot 1 keeps its value: the sum of the list as given (CPython reads a float subclass's stored
        # double without calling it)
        for n in (2, 31, 32, 33, 64, 65, 1000):
            c = by[f"{leg}|list[float]|sum_list_float|len{n}@0:box sets [1]"]
            assert c["class"] == "MATCH" and c["got"]["type"] == "builtins.float", c
    for n in S.LENGTHS:  # every length reaches every leg
        assert f"server-raw|list[float]|sum_list_float|len{n}:all-ok" in by
        assert f"shim-node|list[float]|sum_list_float|len{n}:all-ok" in by


# ------------------------------------------------------------------------------- the rms_gain witnesses (Codex r3, r7, r8)
# r9 (Codex r8 B1, the coverage policy): every witness element carries a user conversion hook, so the shipped shim REFUSES
# it with a TypeError naming the argument, the index and the kind, and calls NONE of its hooks. Codex r8's witness: `x`
# branded, `@@toPrimitive = null`, a counted valueOf (.5 then 2): r8 head returned 2.0 with one call, the null-as-zero
# mutant 2.0155644370746373 with none; now refused, zero calls.
RMS_JS = r"""
import { readFileSync } from "node:fs";
const m = await import(process.argv[2]);
const k = await m.instantiate(new Uint8Array(readFileSync(process.argv[3])));
const Box = (await import(process.argv[4])).PyFloat;  // r10: the runtime's REAL box (registered), never a look-alike
let calls = 0;
const cnt = (a, b) => function () { calls++; return calls === 1 ? a : b; };
const witnesses = {
  r3: (xs) => { xs[0] = { __pyfloat__: true, valueOf() { calls++; xs[1] = 2.0; return 0.5; } }; return 0; },
  r7: (xs) => { xs[0] = new Box(0.5); xs[1] = { __pyfloat__: true, valueOf: cnt(0.5, 2.0) }; return 1; },
  r8: (xs) => { xs[0] = new Box(0.5); xs[1] = { __pyfloat__: true, [Symbol.toPrimitive]: null, valueOf: cnt(0.5, 2) }; return 1; },
  r8box: (xs) => { xs[0] = new Box(0.5); const b = new Box(0.5); b[Symbol.toPrimitive] = null; b.valueOf = cnt(0.5, 2); xs[1] = b; return 1; },
  r9: (xs) => {
    const h = {};
    for (const n of ["get", "has", "getOwnPropertyDescriptor", "getPrototypeOf", "ownKeys"]) h[n] = () => { calls++; throw new Error("USER HOOK RAN"); };
    xs[0] = Object.setPrototypeOf(new Number(0.5), new Proxy(Box.prototype, h)); return 0;
  },
};
const out = {};
for (const [w, put] of Object.entries(witnesses)) {
  calls = 0;
  const xs = new Array(65).fill(0.5);
  const at = put(xs);
  try { out[w] = { v: m.call(k, "rms_gain", ["list[float]", "float"], [xs, 1.0], { returnType: "float" }).value, calls, at }; }
  catch (e) { out[w] = { err: e.name, msg: e.message, calls, at }; }
}
const ok = [new Box(0.5), new Box(1.0), ...new Array(63).fill(0.5)];
out.boxes = { v: m.call(k, "rms_gain", ["list[float]", "float"], [ok, 1.0], { returnType: "float" }).value };
console.log(JSON.stringify(out));
"""


@pytest.mark.parametrize("copy", sorted(H.SHIM_COPIES))
def test_the_rms_gain_witnesses_are_refused_without_a_hook_call(tmp_path, copy):
    src = REPO / "examples" / "gradio-wasm" / "__pythscribe__" / "rms_gain" / "rms_gain.ps"
    H.compile_ps(src, tmp_path / "rms.wasm", "wasm")
    (tmp_path / "rms.mjs").write_text(RMS_JS, encoding="utf-8")
    r = subprocess.run(["node", str(tmp_path / "rms.mjs"), H.SHIM_COPIES[copy].as_uri(), str(tmp_path / "rms.wasm"),
                        (REPO / "runtime" / "src" / "operators.js").as_uri()], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout.strip().splitlines()[-1])
    # r10: Codex r9 B1's witness (a Number whose prototype is a throwing Proxy of the REAL box prototype): refused, zero
    # calls; r8box is a REGISTERED box carrying hooks: admitted by its stored value, its hooks never called
    kinds = {"r3": "an object", "r7": "an object", "r8": "an object", "r9": "a Number object (not the runtime's float box)"}
    for w, kind in kinds.items():
        g = got[w]
        assert g["err"] == "TypeError" and g["calls"] == 0, (w, g)
        assert g["msg"] == (f"pythscribe ffi: rms_gain param 0[{g['at']}]: expected exactly a float (a number or a float box), "
                            f"got {kind} (a repr mismatch is refused, never coerced, and none of its hooks is called)"), (w, g)
    # the runtime's own boxes are admitted by their value (no hook): CPython's analogue
    ns: dict = {"wasm": lambda f: f}
    exec(src.read_text(encoding="utf-8").replace("from pythscribe import wasm\n", ""), ns)  # noqa: S102 -- the oracle
    assert got["boxes"]["v"] == ns["rms_gain"]([0.5, 1.0] + [0.5] * 63, 1.0)
    assert got["r8box"]["calls"] == 0 and got["r8box"]["v"] == ns["rms_gain"]([0.5] * 65, 1.0), got["r8box"]


# ------------------------------------------------------------------------------- W1 r2: a length moved mid-marshal
LEN_KERNEL = "def two(a: list[float], b: list[float]) -> float:\n    return a[0] + b[0]\n"
LEN_CHECK = "  if (n !== n0) throw new __pyTypeError("  # e29d10r: the round-10 read phase holds it at two spaces
# e29d3 (the one ordered marshal, plans/RCA_e29d.md R3): list 1 takes its turn AFTER list 0's hooks ran, so a resize by
# list 0's accessor is SEEN (CPython evaluates `a` completely, then `b`: `a[0] + b[0]` reads the resized `b`). The
# per-turn re-check (LEN_CHECK) guards a length that moves between the turn's two reads (around its allocation): a
# Proxy whose `length` trap answers 1, then 4 (LEN_TRAP_JS).
LEN_JS = r"""
import { readFileSync } from "node:fs";
const m = await import(process.argv[2]);
const k = await m.instantiate(new Uint8Array(readFileSync(process.argv[3])));
const b = [2.0];
const a = [undefined];
Object.defineProperty(a, 0, { get() { b.push(9.0, 9.0, 9.0); return 0.5; }, enumerable: true });
try { console.log(JSON.stringify({ ok: m.call(k, "two", ["list[float]", "list[float]"], [a, b], { returnType: "float" }).value })); }
catch (e) { console.log(JSON.stringify({ err: e.name, msg: e.message })); }
"""


def _len_run(tmp_path, shim, js=LEN_JS):
    (tmp_path / "k.ps").write_text(LEN_KERNEL, encoding="utf-8")
    H.compile_ps(tmp_path / "k.ps", tmp_path / "k.wasm", "wasm")
    (tmp_path / "len.mjs").write_text(js, encoding="utf-8")
    r = subprocess.run(["node", str(tmp_path / "len.mjs"), shim.as_uri(), str(tmp_path / "k.wasm")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


LEN_TRAP_JS = r"""
import { readFileSync } from "node:fs";
const m = await import(process.argv[2]);
const k = await m.instantiate(new Uint8Array(readFileSync(process.argv[3])));
let reads = 0;
const b = new Proxy([2.0, 9.0, 9.0, 9.0], { get(t, key) { if (key === "length") return reads++ === 0 ? 1 : 4; return t[key]; } });
try { console.log(JSON.stringify({ ok: m.call(k, "two", ["list[float]", "list[float]"], [[0.5], b], { returnType: "float" }).value })); }
catch (e) { console.log(JSON.stringify({ err: e.name, msg: e.message })); }
"""


@pytest.mark.parametrize("copy", sorted(H.SHIM_COPIES))
def test_a_length_moved_by_an_earlier_argument_is_seen(tmp_path, copy):
    """An accessor element of list 0 resizes list 1 before list 1's turn: list 1 is marshalled with the length it has
    then, as CPython evaluates the arguments in order (`a[0] + b[0]` = 0.5 + 2.0)."""
    got = _len_run(tmp_path, H.SHIM_COPIES[copy])
    assert got == {"ok": 2.5}, got


@pytest.mark.parametrize("copy", sorted(H.SHIM_COPIES))
def test_a_length_moved_while_marshalling_is_refused(tmp_path, copy):
    """A list whose length moves between its turn's two reads (around its allocation): REFUSED (never written past
    the buffer, never truncated)."""
    got = _len_run(tmp_path, H.SHIM_COPIES[copy], LEN_TRAP_JS)
    assert got["err"] == "TypeError" and "length changed while it was marshalled (1 -> 4)" in got["msg"], got


def test_control_length_check_cut_goes_red(tmp_path):
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines(keepends=True) if ln.startswith(LEN_CHECK))
    m = tmp_path / "list_buffer.mjs"
    m.write_text(text.replace(line, ""), encoding="utf-8")
    got = _len_run(tmp_path, m, LEN_TRAP_JS)
    assert "ok" in got, got  # silent: list 1's 4 elements were written into its 1-slot buffer


def test_codex_r6_witness_rows_match_on_every_shim_leg(rows):
    """Codex r6 B1: a CHANGING accessor after the switch into the slow path crosses as its FIRST read (CPython reads it
    once), at every derived switch point, behind every continuing switch kind; a read past a refusal never happens."""
    by = _by(rows)
    n = 2 * S.BLOCK + 1
    for leg in JS_SHIM_LEGS:
        for sl, _enc, cont in S.slow_switches():
            for s in (0, S.BLOCK - 1, S.BLOCK):
                if cont:
                    c = by[f"{leg}|list[float]|at_list_float|slow{n}:{sl}@{s},get-chg(0.5)@{s + 1}"]
                    assert c["class"] == "MATCH" and c["got"]["bits"] == S.f64_bits(0.5), c
                    c = by[f"{leg}|list[float]|at_list_float|slow{n}:{sl}@{s},get-chg-box(-0.0)@{n - 1}"]
                    assert c["class"] == "MATCH" and c["got"]["bits"] == S.f64_bits(-0.0), c
                else:
                    c = by[f"{leg}|list[float]|at_list_float|slow{n}:{sl}@{s},throw-read@{s + 1}"]
                    assert c["got"]["kind"] == "raise" and "RangeError" not in c["got"]["type"], c
                    assert c["class"].startswith("boundary refusal"), c


def test_every_hook_count_equals_the_model_and_refused_kinds_call_none(rows):
    """r9 (Codex r8 B1) / r10 (Codex r9 B1, the trusted registry): every hooked row (an index accessor, a Proxy array, an
    {adm} kind) is judged on its per-hook call counts, and on every shim leg the counts equal the model's: one read per
    index, and ZERO calls of any hook an element carries, admitted or refused, with NO exception (r9's `ADM_HOOKS`
    allowance is deleted). Admitted == registered (read by its stored value); every refused kind is a TypeError naming
    the index and the kind."""
    hooked = [r for r in rows if r["leg"] in JS_SHIM_LEGS and "x.hooks" in r["want"]]
    assert len(hooked) > 20000, len(hooked)
    bad = [S.key(r) for r in hooked if "x.hooks" in r["diff"].split(",")]
    assert bad == [], bad[:20]
    assert not hasattr(S, "ADM_HOOKS")
    by = _by(rows)
    n = 2 * S.BLOCK + 1
    for leg in JS_SHIM_LEGS:
        for kind, ok in S.ADM_KINDS:
            for s in (0, S.BLOCK - 1, S.BLOCK, 2 * S.BLOCK):
                c = by[f"{leg}|list[float]|at_list_float|slow{n}@{s}:{kind}(0.5)"]
                assert json.loads(c["got"]["x.hooks"]) == {}, (c["value"], c["got"]["x.hooks"])
                if ok:
                    assert c["class"] == "MATCH" and c["got"]["bits"] == S.f64_bits(0.5), c
                else:
                    assert c["got"]["type"] == "builtins.TypeError" and c["class"].startswith("boundary refusal"), c
                    assert f"param 0[{s}]: expected exactly a float (a number or a float box), got " in c["got"]["str"], c
                    assert "none of its hooks is called" in c["got"]["str"], c
        # Codex r8's null-@@toPrimitive objects: no conversion runs, zero calls (the registered box admitted by value)
        c = by[f"{leg}|list[float]|at_list_float|slow{n}:box@0,box-own-toPrimitive-null(0.5)@1"]
        assert c["class"] == "MATCH" and json.loads(c["got"]["x.hooks"]) == {}, c
        c = by[f"{leg}|list[float]|at_list_float|slow{n}:box@0,plain-brand-toPrimitive-null(0.5)@1"]
        assert c["got"]["type"] == "builtins.TypeError" and json.loads(c["got"]["x.hooks"]) == {}, c


def test_codex_r9_proxy_prototype_witness_is_refused_with_zero_calls(rows):
    """Codex r9 B1: `new Number(0.5)` whose prototype is a Proxy of the REAL box prototype with a throwing trap
    (`proto-proxy-box-throw`; and the transparent `proto-proxy-box` r9 admitted after five traps) is refused with the
    pinned TypeError after ZERO user calls, at every position of every length, on every shim leg; so is every
    Proxy / setPrototypeOf / re-prototyped kind. r9's arbitrary `Error("USER HOOK RAN")` never surfaces."""
    by = _by(rows)
    refused = [k for k, ok in S.ADM_KINDS if not ok]
    for kind in ("proto-proxy-box-throw", "proto-proxy-box", "proto-proxy-chain", "setproto-number-box",
                 "setproto-plain-box", "create-box-proto", "base-proto-number", "proxy-box-throw",
                 "proxy-plain-throw", "numsub-brand"):
        assert kind in refused, kind
    seen = 0
    for r in rows:
        if r["leg"] not in JS_SHIM_LEGS or not r["value"].startswith("cross"):
            continue
        kind = r["value"].rsplit(",", 1)[-1].split(":", 1)[-1].split("(", 1)[0]
        if kind not in refused:
            continue
        g = r["got"]
        assert g["kind"] == "raise" and g["type"] == "builtins.TypeError" and json.loads(g["x.hooks"]) == {}, (S.key(r), g)
        assert "USER HOOK RAN" not in g["str"] and "none of its hooks is called" in g["str"], g
        seen += 1
    assert seen > 10000, seen
    for leg in JS_SHIM_LEGS:
        c = by[f"{leg}|list[float]|at_list_float|cross1@0:proto-proxy-box-throw(0.5)"]
        assert c["got"]["str"].endswith("got a Number object (not the runtime's float box) (a repr mismatch is refused, "
                                        "never coerced, and none of its hooks is called)"), c


def test_codex_r9_sign_loss_witness_is_generated_and_matches(rows):
    """Codex r9 B2: a 32-element list with `box-sub(-0.0)` at index 31 keeps the bits 8000000000000000 (CPython, base
    and head), on every shim leg; the sign-loss mutant `sign-loss-slow-n32` is killed by it (`MUTANTS`)."""
    by = _by(rows)
    for leg in JS_SHIM_LEGS:
        c = by[f"{leg}|list[float]|at_list_float|cross32@31:box-sub(-0.0)"]
        assert c["class"] == "MATCH" and c["got"]["bits"] == "8000000000000000" and c["want"]["bits"] == "8000000000000000", c
    assert X + "cross32@31:box-sub(-0.0)" in MUTANTS["sign-loss-slow-n32"][1]


def test_control_the_count_observable_sees_a_hook_call(tmp_path, rows, pins):
    """The observable's paired control (the brief's): re-enabling ONE hook call on the refused kinds (the brand read,
    r1-r8's first step) leaves every value and refusal unchanged, and the gate turns those rows RED on the counts alone."""
    name = "hook-call-on-refuse"
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    m = tmp_path / "list_buffer.mjs"
    m.write_text(apply_mutant(text, name), encoding="utf-8")
    mrows = _sweep(tmp_path, ["shim-node"], m)
    head = {S.key(r): r for r in rows if r["leg"] == "shim-node"}
    count_only = [r for r in mrows if r["got"] != head[S.key(r)]["got"] and
                  {k: v for k, v in r["got"].items() if k != "x.hooks"} ==
                  {k: v for k, v in head[S.key(r)]["got"].items() if k != "x.hooks"}]
    assert len(count_only) > 100, len(count_only)
    assert all(r["class"] == "UNCLASSIFIED" for r in count_only)
    dead = killed(mrows, pins)
    assert {S.key(r) for r in count_only} <= dead


def _arg_cells(rows, leg, fn="first_a_float64"):
    return [r for r in rows if r["leg"] == leg and r["fn"] == fn and r["value"].startswith("arg:")]


def test_the_array_lanes_take_the_full_catalogue_as_the_argument(rows):
    """Codex r7 B2: every catalogue value is passed AS the array (`arg:<value>`), on every leg, and r9 (Codex r8 B2) every
    non-list value (`arg:nonlist:<value>`: None, int, float, str, bytes, dict, set, tuple, generator). No such cell is a
    silent value: where CPython raises, every host raises."""
    n = len(S._vals(True)) + len(S.nonlist())
    for leg in S.ALL_LEGS - set(S.BATCH_LEGS):
        cells = _arg_cells(rows, leg)
        assert len(cells) == (n if leg not in ("server-raw", "server-deco") else len(S.catalogue()) + len(S.nonlist())), (leg, len(cells))
    for r in rows:
        if r["value"].startswith("arg:") and r["lane"].startswith("Array[") and r["want"]["kind"] == "raise":
            assert r["got"]["kind"] == "raise" or r["class"] == "MATCH", r


@pytest.mark.parametrize("leg", JS_SHIM_LEGS + ("glue-edge",))
def test_a_non_buffer_argument_is_cpythons_kind_with_the_pinned_message(rows, leg):
    """r9 (Codex r8 B2): on every TWINLESS host, an Array argument that is no buffer (every catalogue and non-list value
    whose JS form is not an ArrayBuffer view; for a 2-D param, not an Array) raises EXACTLY a TypeError (CPython's kind:
    `first_a_float64(None)` is "'NoneType' object is not subscriptable") with the PINNED message
    (`_w1_sweep.nonbuffer_message`), never "any exception". A wrong-dtype buffer keeps its boundary-fault refusal."""
    seen = 0
    for r in rows:
        if r["leg"] != leg or not r["lane"].startswith("Array[") or not r["value"].startswith("arg:"):
            continue
        lab = r["value"][4:]
        e = dict(S.nonlist_by_label().get(lab[8:]) or {}) if lab.startswith("nonlist:") else S.js_value_by_label(lab)
        ndim = 2 if r["fn"].startswith("first2_") else 1
        kind = S.nonbuffer_kind(e, leg)
        if kind is None or (ndim == 2 and "arr" in e):
            continue
        typ, msg = S.nonbuffer_message(leg, r["fn"], r["lane"][6:-1], ndim, kind)
        assert r["got"]["kind"] == "raise" and r["got"]["type"] == "builtins.TypeError" and r["got"]["str"] == msg, \
            (r["value"], r["got"], msg)
        if r["want"]["kind"] == "raise" and r["want"]["type"] == "builtins.TypeError":
            assert r["got"]["type"] == r["want"]["type"]
        seen += 1
    assert seen > 200, seen
    none = _by(rows)[f"{leg}|Array[float64]|first_a_float64|arg:None"]
    assert none["want"]["type"] == "builtins.TypeError" and none["want"]["str"] == "'NoneType' object is not subscriptable"
    assert none["got"]["type"] == "builtins.TypeError", none


CODEX_R10_PIN = "shim-browser|float|ident_float|snan:7ff4000000000001"  # Codex r10 B3's witness cell


def test_control_the_gate_takes_exact_pins_only():
    """nanprop r10 close-out (Codex r10 B3, RCA_nanprop.md MC-3 (b)): no class-level movement is admitted. A NaN-bit
    value-domain cell (sNaN quieted, a fresh NaN's bits) that is unpinned, pinned with other bits, or pinned but now
    MATCH is RED, exactly like any other class (the r8 exemption `_engine_bits` admitted all three)."""
    assert not hasattr(S, "_engine_bits") and not hasattr(S, "ENGINE_BITS")
    snan = {"class": S.SNAN_REASON, "diff": "bits", "got": {"kind": "value", "bits": "7ffc000000000001"}}
    # integration (plans/MERGE_W1_CHAIN.md): W1 r9 deleted the fresh-NaN rule and its reason constant, so the sNaN
    # quiet-bit class is the one NaN-bit value-domain class left to control
    base = {"leg": "shim-browser", "lane": "list[float]", "fn": "at_list_float", "value": "v", "want": {}}
    for p in (snan,):
        row = dict(base, **p)
        k = S.key(row)
        assert S.gate([row], {k: p}) == []  # exactly pinned: green
        assert any(b.startswith("NEW non-MATCH") for b in S.gate([row], {}))  # unpinned: RED
        other = dict(p, got={"kind": "value", "bits": "7ff8000000000000"})
        assert any(b.startswith("CHANGED pinned") for b in S.gate([row], {k: other}))  # other bits: RED
        match = dict(base, **{"class": "MATCH", "diff": "", "got": {}})
        assert any(b.startswith("FIXED (re-pin)") for b in S.gate([match], {k: p}))  # pinned, now MATCH: RED
    row = dict(base, **{"class": "UNCLASSIFIED", "diff": "bits", "got": {"kind": "value", "bits": "fff8000000000000"}})
    assert S.gate([row], {S.key(row): snan})  # an UNCLASSIFIED cell is RED whatever its pin


def test_control_codex_r10_pin_removed_or_turned_match_goes_red(rows, pins):
    """Codex r10 B3's two witnesses on the REAL generated rows and the committed pins: a removed pin is RED (`NEW
    non-MATCH`), and `shim-browser|float|ident_float|snan:7ff4000000000001` turned MATCH is RED (`FIXED (re-pin)`); the
    unmodified pins are green on both cells. The removed pin is the glue's cell: on a Chromium leg "no pin, came back
    quieted" is the one outcome `outcomes` accepts."""
    by, removed = _by(rows), "glue-twin|float|ident_float|snan:7ff4000000000001"
    for k in (CODEX_R10_PIN, removed):
        assert k in pins and k in by, k
        assert by[k]["class"] == S.SNAN_REASON and pins[k]["class"] == S.SNAN_REASON
    assert S.gate(rows, pins) == []  # the whole generated sweep, the committed pins: green
    bad = S.gate(rows, {k: v for k, v in pins.items() if k != removed})
    assert len(bad) == 1 and bad[0].startswith(f"NEW non-MATCH {removed}:"), bad[:3]
    as_match = [dict(r, **{"class": "MATCH", "diff": "", "got": r["want"]}) if S.key(r) == CODEX_R10_PIN else r
                for r in rows]
    bad = S.gate(as_match, pins)
    assert len(bad) == 1 and bad[0].startswith(f"FIXED (re-pin) {CODEX_R10_PIN}:"), bad[:3]


def _with_bits(row: dict, mask: int) -> dict:
    """The cell as a run would give it with these bits of its float flipped, classified as `sweep` classifies it."""
    got = {**row["got"], "bits": f"{int(row['got']['bits'], 16) ^ mask:016x}"}
    cell = {**row, "got": got, "diff": S.compare(got, row["want"]) or ""}
    return {**cell, "class": S.reason(cell) if cell["diff"] else "MATCH"}


FOUR = [f"list[float]|at_list_float|slow65:box@64,{k}@63" for lab, _b in S.NAN_PAYLOADS[:2] for k in (f"num({lab})", f"cat:{lab}")]


def _exact(cell: dict, pins: dict) -> dict:
    """The cell as its pin has it (a loaded run may have brought it back quieted)."""
    p = pins.get(S.key(cell), {"got": cell["want"], "diff": "", "class": "MATCH"})
    return {**cell, **p}


def test_the_quiet_bit_is_accepted_on_the_chromium_legs_only(rows, pins):
    """The four cells that flip on a loaded machine, on both Chromium legs: pinned exact, green exact and green quieted,
    and the recorder keeps the pins either way. RED: a sign flip, a payload change (alone, or beside the quiet bit), and the
    quiet bit on any other leg; one bit of a Chromium cell that sends no signalling NaN."""
    by = _by(rows)

    def red(c):
        k = S.key(c)
        return S.gate([c], {k: pins[k]} if k in pins else {})
    chromium = ("shim-browser", "chunk-browser")  # named here, not read from the rule under test
    for leg in chromium:
        for f in FOUR:
            cell = _exact(by[f"{leg}|{f}"], pins)
            assert cell["snan"] and cell["class"] == "MATCH" and S.is_snan_bits(cell["got"]["bits"]), cell
            quieted = _with_bits(cell, S.QUIET_BIT)
            assert quieted["class"] == S.SNAN_REASON and red(cell) == red(quieted) == []
            one = {k: p for k, p in pins.items() if k == S.key(cell)}
            assert S.quieted_cells([quieted], one) == [S.key(cell)] and S.record_pins([quieted], one) == (one, [])
    cell = _exact(by[f"shim-browser|{FOUR[0]}"], pins)
    for mask in (1 << 63, 1 << 63 | S.QUIET_BIT, 1 << 1, 1 << 1 | S.QUIET_BIT, 1 << 50):  # sign; payload
        assert red(_with_bits(cell, mask)), hex(mask)
    # every cell of every other leg that keeps a signalling NaN's bits: the same bits quieted are RED
    others = [r for r in rows if r.get("snan") and r["leg"] not in chromium and S.is_snan_bits(r["got"].get("bits"))]
    assert {r["leg"] for r in others} == {"shim-node", "glue-twin", "glue-edge"}
    assert [S.key(r) for r in others if red(r)] == [] == [S.key(r) for r in others if not red(_with_bits(r, S.QUIET_BIT))]
    for f in ("at_list_float|len33@32:0.5", "at_list_float|len33@32:nan:7ff80000deadbeef"):
        cell = by[f"shim-browser|list[float]|{f}"]
        assert cell["class"] == "MATCH" and "snan" not in cell
        assert red(_with_bits(cell, 1)) and red(_with_bits(cell, S.QUIET_BIT))


def test_only_the_quiet_bit_of_a_signalling_nan_may_differ():
    """`only_quieted` field by field: each signalling NaN on its own, inside a list's text too; nothing else, and never a
    quiet bit cleared. Which cells send one is read from the encoded bits, not from a label."""
    q, s, n = "7ffc000000000001", "7ff4000000000001", "-7ff4000000000001"
    after = '[[{"bits": "%s"}, {"bits": "%s"}]]'
    exact = {"kind": "value", "bits": s, "x.after": after % (s, s)}
    for got, ok in (({"bits": q}, True), ({"x.after": after % (q, s)}, True), ({"x.after": after % (q, q)}, True), ({"bits": n}, False),
                    ({"bits": "7ffc000000000003"}, False), ({"kind": "raise"}, False), ({"more": 1}, False)):
        assert S.only_quieted({**exact, **got}, exact) is ok, got
    assert not S.only_quieted(exact, {**exact, "bits": q})  # cleared
    assert not S.only_quieted({"kind": "value"}, {"kind": "value", "bits": s})
    assert S.holds_snan([{"arr": [{"n": "1"}, {"bx": {"nanbits": s}}]}]) and S.holds_snan([{"ta": "Float64Array", "v": ["bits:" + s]}])
    assert not S.holds_snan([{"arr": [{"nanbits": q}, {"str": s}]}, {"ta": "Float64Array", "v": ["bits:" + q, "1.5"]}])


def _flags_taken(tmp_path, flags: list[str]) -> dict[str, bool]:
    """Does Chromium's V8 know each flag? It stops reading `--js-flags` at the first name it does not know, so a flag
    that is known lets the one after it (`--expose-gc`) take effect."""
    js = tmp_path / "flags.mjs"
    js.write_text(
        'import { createRequire } from "node:module";\n'
        'const { chromium } = createRequire(import.meta.url)("playwright");\n'
        "const out = {};\n"
        "for (const f of JSON.parse(process.argv[2])) {\n"
        '  const b = await chromium.launch({ args: ["--js-flags=" + f + " --expose-gc"] });\n'
        "  const p = await b.newPage();\n"
        '  out[f] = await p.evaluate(() => typeof gc === "function");\n'
        "  await b.close();\n"
        "}\n"
        "process.stdout.write(JSON.stringify(out));\n", encoding="utf-8")
    r = subprocess.run(["node", str(js), json.dumps(flags)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def test_chromium_takes_every_v8_flag_the_sweep_sets(tmp_path):
    """An unknown flag is dropped in silence with every flag after it: `--no-concurrent-maglev` was, and the Chromium
    legs' signalling-NaN cells moved from run to run. The control: that name, and a made-up one, are seen as not taken."""
    [line] = re.findall(r'"--js-flags=([^"]*)"', RUNNER_JS)
    flags = line.split()
    assert len(flags) >= 2, flags
    unknown = ["--no-concurrent-maglev", "--no-such-flag"]
    assert _flags_taken(tmp_path, flags + unknown) == {**dict.fromkeys(flags, True), **dict.fromkeys(unknown, False)}


def test_control_a_stale_pin_goes_red(rows, pins):
    """A pin whose outcome is not this tree's, and a pin of no cell, each RED on the whole generated sweep."""
    k = next(k for k in sorted(pins) if k.startswith("glue-edge|abi|ident_int|abi:ovf:"))
    bad = S.gate(rows, {**pins, k: {**pins[k], "got": {**pins[k]["got"], "str": "another text"}}})
    assert len(bad) == 1 and bad[0].startswith(f"CHANGED pinned {k}:"), bad[:3]
    bad = S.gate(rows, {**pins, "glue-edge|abi|ident_int|abi:ovf:999": pins[k]})
    assert bad == ["GONE pinned glue-edge|abi|ident_int|abi:ovf:999"]


def test_recording_reproduces_the_pins_and_refuses_an_unclassified_cell(rows, pins):
    """`--record` on an unchanged tree writes the committed file, byte for byte (the pre-existing cells keep their class);
    an UNCLASSIFIED cell with any other outcome than its pre-existing pin's, or with no pin, is refused by name."""
    new, refused = S.record_pins(rows, pins)
    assert refused == [] and new == pins
    if S.host_format("int32") == "i":  # the committed file holds this host's codes (`key_on_host`)
        assert S.dump_pins(new) == PINS.read_text(encoding="utf-8")
    one = [r for r in rows if r["leg"] == "glue-twin"]
    assert S.record_pins(one, pins) == (pins, [])  # the pins of the legs a run did not sweep are kept
    k = next(k for k, p in pins.items() if p["class"] == S.PRE)
    moved = [dict(r, got={**r["got"], "str": "moved"}) if S.key(r) == k else r for r in rows]
    assert S.record_pins(moved, pins)[1] == [k]
    assert S.record_pins(rows, {q: p for q, p in pins.items() if q != k})[1] == [k]


def _overlap(value: str) -> bool:
    """Do the two views a `marshal` row names share an element? (The label states each window.)"""
    m = re.search(r"one buffer, elements 0-2 and (\d)-", value)
    return value.startswith("one view twice") or m is not None and int(m.group(1)) <= 2


def test_array_arguments_are_refused_exactly_when_they_share_storage_and_one_is_written(rows):
    """Both directions, over every generated relation, dtype and written argument: a call the shim accepts is CPython's
    answer and leaves CPython's arrays; the refusal names both arguments, and nothing else is refused."""
    seen = Counter()
    for r in rows:
        if r["lane"] != "marshal" or not r["fn"].startswith("pair_"):
            continue
        shared = _overlap(r["value"]) and not r["fn"].startswith("pair_r_")
        if shared:
            assert r["got"].get("str", "").startswith("ValueError: args-share-storage: arguments `param 0` and `param 1`"), r
        elif r["value"].startswith("an empty one"):
            assert r["got"]["type"] == r["want"]["type"] == "builtins.IndexError", r
        else:
            assert r["class"] == "MATCH", r
        seen[shared] += 1
    assert seen[True] == 5 * 4 * 2 * 2 and seen[False] == 5 * (10 * 3 * 2) - seen[True], seen


# a planted fault per state the marshal axis generates -> the row that must turn RED
MARSHAL_MUTANTS = {
    "growth: a stored slot is not stored again (left at a box)": (
        "    case 9: v[k + 8] = x8; // falls through\n", "    case 9: // falls through\n", "set0_list_float|grow@1,box@9"),
    "growth: a stored slot is not stored again (block end)": (
        " v = __pyF64Redo(); v[k] = x0; v[k + 1] = x1; v[k + 2] = x2;", " v = __pyF64Redo(); v[k] = x0; v[k + 1] = x1;",
        "set0_list_float|grow@1"),
    "growth: the tail goes on past the slot": (
        "if (v[k] === undefined) return __pyF64ListSlow(__pyF64Redo(), a, n, k, x);", "if (v[k] === undefined) v = __pyF64Redo();",
        "set0_list_float|grow@64"),
    "growth: the slow walk drops the value in hand": (
        "{ v = __pyF64Redo(); continue; }", "{ v = __pyF64Redo(); }", "set0_list_float|grow@32,box@0"),
    "commit: a moved block keeps its reserved address": (
        "          ptrs[b.i] = p;\n          callArgs[__pyAKey(b.i)] = p;\n", "          ptrs[b.i] = p;\n", "three|guarded allocator [0]"),
    "commit: a moved block's elements are not copied": (
        "        if (b.stage !== null) __pyTASet(", "        if (b.stage !== null && !moved) __pyTASet(", "three|guarded allocator [1]"),
    "commit: a caller's allocation is handed out again": (
        "(__pyGGet(ex.__heap_ptr) >>> 0) < hp)", "(__pyGGet(ex.__heap_ptr) >>> 0) < 0)", "fills|a getter at slot 1 allocates"),
    "two arrays: a write to the second argument is not seen": (
        "&& (inW[i] || inW[j]) &&", "&& inW[i] &&", "pair_w1_float64|one view twice [1]"),
    "two arrays: one element shared is not seen": (
        "__pyExt(ext, arr, __pyTABuffer(arr), n * d.esize);", "__pyExt(ext, arr, __pyTABuffer(arr), (n - 1) * d.esize);",
        "pair_w1_float64|one buffer, elements 0-2 and 2-3 [0]"),
    "kernel memory: a refused element hides it": (
        "if (w !== null) throw __pyAliasRefusal(w);\n      }\n      throw e;", "}\n      throw e;",
        "rows_after|a refused element, then a row over the kernel's memory"),
    "a view of another class is read": (
        "if (__pyTATag(arr) !== d.name) throw", "if (false) throw", "first_a_int32|another class claiming to be Int32Array"),
    "a detached buffer is read as empty": (
        "if (__pyDetached(arr)) throw", "if (false) throw", "first_a_int32|a detached buffer"),
}


@pytest.fixture(scope="module")
def marshal_kernels(tmp_path_factory):
    w = tmp_path_factory.mktemp("marshal")
    src = S.kernel_source(S.lanes(H.SHIM_COPIES["ffi"]))
    (w / "k.ps").write_text(src, encoding="utf-8")
    S.compile_ps(str(H.pyths()), w / "k.ps", w / "k.wasm", "wasm")
    return w / "k.wasm", S.oracle_ns(src)


def _marshal_red(tmp_path, kernels, shim, pins) -> set[str]:
    """The marshal cells the gate turns RED for one shim copy."""
    rows = []
    for lab, fn, got, want in S.marshal_rows(str(H.pyths()), shim, kernels[0], tmp_path, kernels[1]):
        cell = {"leg": "shim-node", "lane": "marshal", "fn": fn, "value": lab, "got": got, "want": want, "diff": S.compare(got, want) or ""}
        rows.append(dict(cell, **{"class": S.reason(cell) if cell["diff"] else "MATCH"}))
    return killed(rows, {k: p for k, p in pins.items() if k.startswith("shim-node|marshal|")})


def test_the_unmutated_shim_is_green_on_the_marshal_axis(tmp_path, marshal_kernels, pins):
    assert _marshal_red(tmp_path, marshal_kernels, H.SHIM_COPIES["ffi"], pins) == set()


@pytest.mark.parametrize("name", sorted(MARSHAL_MUTANTS))
def test_a_marshal_fault_is_killed_by_a_generated_row(tmp_path, marshal_kernels, pins, name):
    old, new, cell = MARSHAL_MUTANTS[name]
    dead = _marshal_red(tmp_path, marshal_kernels, _mutant(tmp_path, old, new), pins)
    assert f"shim-node|marshal|{cell}" in dead, (name, sorted(dead)[:12])


@pytest.mark.parametrize("leg", JS_SHIM_LEGS + ("glue-edge",))
def test_bytes_argument_is_the_pinned_wrong_dtype_deviation(rows, leg):
    """r10 (Codex r9 should-fix; plans/RCA_W1.md section 9, docs/known-limitations.md D18): a `bytes` argument is, on the
    JS hosts, a Uint8Array -- an ArrayBuffer VIEW, indistinguishable from a uint8 array of the wrong dtype. It keeps the
    wrong-dtype boundary refusal (a RangeError with this EXACT text) on every twinless host for every 1-D Array lane
    but uint8, where it crosses as the uint8 buffer it is. CPython returns (`b"ab"[0]` is 97): a pinned, documented
    deviation (neither TypeError nor RangeError is CPython's kind), never a silent value."""
    seen = 0
    for r in rows:
        if r["leg"] != leg or r["value"] != "arg:nonlist:bytes" or not r["fn"].startswith(("first_a_", "set0_a_")):
            continue
        dtype = r["lane"][6:-1]
        if dtype == "uint8":
            continue
        ctor = S.TA[dtype]
        if leg.startswith("glue-"):
            msg = (f"pythscribe: Array[{dtype}] expects a {ctor} buffer (dtype/width match); got Uint8Array — refused "
                   "(rerouted to the JS path, never read at the wrong width)")
        else:
            msg = (f"pythscribe ffi: {r['fn']} param 0: Array[{dtype}] expects a {ctor} buffer (dtype/width match); got "
                   "Uint8Array — refused (never read at the wrong width)")
        assert r["got"]["kind"] == "raise" and r["got"]["type"] == "js.RangeError" and r["got"]["str"] == msg, (S.key(r), r["got"])
        seen += 1
    assert seen == 8, seen  # 4 dtypes x (first_a, set0_a)
    u8 = _by(rows)[f"{leg}|Array[uint8]|first_a_uint8|arg:nonlist:bytes"]
    assert u8["got"]["kind"] == "value" and u8["got"]["repr"] == "97", u8


def test_the_kind_conditional_sign_loss_is_killed_only_by_the_cross_product(tmp_path, pins):
    """r10 (Codex r9 B2): the kind- and length-conditional sign-loss of the slow-path store survives every row OUTSIDE
    the 4-way cross product (the r9 axes) and dies on the cross product's rows, Codex's witness first."""
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    m = tmp_path / "list_buffer.mjs"
    m.write_text(apply_mutant(text, "sign-loss-slow-sub-n32"), encoding="utf-8")
    dead = killed(_sweep(tmp_path, ["shim-node"], m), pins)
    assert "shim-node|list[float]|at_list_float|cross32@31:box-sub(-0.0)" in dead
    assert sorted(k for k in dead if "|cross" not in k) == [], sorted(dead)[:20]
