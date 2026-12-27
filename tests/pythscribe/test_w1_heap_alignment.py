"""W1 Root A (#509 + #504, plans/PLAN_W1.md): the 8-alignment invariant of the host-marshalled heap.

A kernel whose body pools a string literal (`raise ValueError("...")`) left `__heap_ptr` at the end of the data
section (4-byte sentinel + pool), e.g. 12, and every host rounded only its request SIZE, so every list-param call
was refused by the alignment assert (shim: `list 0 of fill landed at unaligned offset 12`; server:
`ServerFfiError`). The invariant now holds twice by construction:
  * the compiler emits an 8-aligned heap base on every arm (`emit.rs::heap_base`);
  * every host allocation goes through ONE rule (align the bump pointer, then request the size rounded to 8):
    `__pyAlloc8` (settle_call.js: the glue, the three shim copies) and `_Instance._alloc8` (the server).

BOUNDARY TEST (generated): string-pool lengths 0..16 x the param kinds list[int] / list[float] / list[bool] / str
(and a two-list kernel whose first list is an odd-length list[bool]) x the hosts: the shim under node (all three
copies), the shim inside headless Chromium, the js+wasm glue, the twinless wasm-edge glue, the server. Every call
must succeed and equal CPython 3.14.7 on the same source; every emitted heap base must be 8-aligned. The `str`
kernel lives in its own module: a module with a `str` signature takes the A.4 heap arm (already aligned on main),
so sharing a module with it would hide the scalar arm's #509 base.

PAIRED CONTROLS: C-A1 the compiler mutant `heap_base_unaligned` (test-faults pyths) -> the alignment assertion is
RED; C-A2 the host rule off (the shim's pointer-align line cut; the server's `_alloc8` back to a bare `__alloc`)
over C-A1's modules -> the calls are RED with the old `unaligned offset` refusal. And the host rule ALONE
marshals C-A1's modules (a module built before the compiler fix still works).
"""
from __future__ import annotations

import math

import pytest

from conftest import gate, gate_import
import _w1_hosts as H

wasmtime = gate_import("wasmtime")

POOL_LENGTHS = range(0, 17)
ALIGN_LINE = "  ex.__heap_ptr.value = (ex.__heap_ptr.value + 7) & ~7;\n"
MODS = ("list", "str")
STR_ARG = "h" + chr(0xE9) + "llo " + chr(0x1F600)


def kernel_source(n: int, mod: str, decorated: bool) -> str:
    """One module; every kernel pools the same n-char literal (n = 0: no raise, no pool)."""
    guard = f'    if flag < 0:\n        raise ValueError("{"x" * n}")\n' if n else ""
    if mod == "str":
        head = "from pythscribe import wasm\n\n@wasm\n" if decorated else ""
        return head + f"def k_str(s: str, flag: int) -> int:\n{guard}    return len(s)\n"
    return (
        f"def k_int(xs: list[int], flag: int) -> int:\n{guard}    return xs[0] + xs[len(xs) - 1]\n\n"
        f"def k_float(xs: list[float], flag: int) -> float:\n{guard}    return xs[0] * 2.0 + xs[len(xs) - 1]\n\n"
        f"def k_bool(xs: list[bool], flag: int) -> int:\n{guard}    if xs[0]:\n        return len(xs)\n    return 0\n\n"
        f"def k_two(a: list[bool], b: list[float], flag: int) -> float:\n{guard}    return b[0] + len(a)\n"
    )


# (module, fn, param types, python args, return type)
CALLS = [
    ("list", "k_int", ["list[int]", "int"], ([3, -5, 7], 1), "int"),
    ("list", "k_float", ["list[float]", "int"], ([1.5, 2.25], 1), "float"),
    ("list", "k_bool", ["list[bool]", "int"], ([True, False, True], 1), "int"),
    ("str", "k_str", ["str", "int"], (STR_ARG, 1), "int"),
    ("list", "k_two", ["list[bool]", "list[float]", "int"], ([True, False, True], [0.5], 1), "float"),
]
LIST_FNS = {fn for mod, fn, *_ in CALLS if mod == "list"}


def enc(v):
    if isinstance(v, bool):
        return {"bool": v}
    if isinstance(v, (int, float)):
        return {"n": repr(float(v)) if isinstance(v, float) else str(v)}
    if isinstance(v, str):
        return {"str": v}
    if isinstance(v, list):
        return {"arr": [enc(x) for x in v]}
    raise TypeError(v)


def num_of(shown: dict) -> float:
    if "box" in shown:
        shown = shown["box"]
    if "big" in shown:
        return float(int(shown["big"]))
    return float(shown["num"])


def cpython_results(n: int) -> list:
    ns: dict = {}
    for mod in MODS:
        exec(kernel_source(n, mod, decorated=False), ns)  # noqa: S102 -- the generated kernels, the CPython oracle
    return [ns[fn](*args) for _m, fn, _t, args, _r in CALLS]


def build(tmp, n: int, binary=None, fault=None) -> dict:
    """{module: {"wasm", "glue", "edge"}} for pool length n."""
    out = {}
    for mod in MODS:
        d = tmp / f"pool{n}_{mod}{'_' + fault if fault else ''}"
        d.mkdir()
        src = d / "k.ps"
        src.write_text(kernel_source(n, mod, decorated=True), encoding="utf-8")
        H.compile_ps(src, d / "k.wasm", "wasm", binary, fault)
        out[mod] = {"wasm": d / "k.wasm"}
        if fault is None:
            H.compile_ps(src, d / "k.js", "js+wasm")
            H.rewire(d / "k.glue.js")
            out[mod]["glue"] = d / "k.glue.js"
            (d / "edge").mkdir()
            H.compile_ps(src, d / "edge" / "k.js", "wasm-edge")
            out[mod]["edge"] = d / "edge" / "k.js"
    return out


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("w1heap")
    return {n: build(tmp, n) for n in POOL_LENGTHS}


@pytest.fixture(scope="module")
def faulted(tmp_path_factory):
    tf = H.tf_pyths()
    tmp = tmp_path_factory.mktemp("w1heapf")
    return {n: build(tmp, n, tf, "heap_base_unaligned") for n in POOL_LENGTHS}


def shim_spec(mode, shim, mods):
    return {"mode": mode, "shim": str(shim), "calls": [
        {"wasm": str(m[mod]["wasm"]), "fn": fn, "types": t, "args": [enc(a) for a in args],
         "opts": {"returnType": rt}}
        for m in mods for mod, fn, t, args, rt in CALLS]}


def check_rows(results, ns, label):
    """Every call ok and equal to CPython; return the mismatching rows (the controls read them)."""
    bad = []
    i = 0
    for n in ns:
        want = cpython_results(n)
        for (_m, fn, *_), w in zip(CALLS, want):
            r = results[i]
            i += 1
            if "ok" not in r or num_of(r["ok"]) != float(w):
                bad.append((label, n, fn, r, w))
    return bad


def misaligned(mods: dict) -> list:
    return [(n, mod, b) for n, m in mods.items() for mod in MODS
            if (b := H.heap_base(m[mod]["wasm"])) is None or b % 8]


# ------------------------------------------------------------------------------------------- the invariant
def test_emitted_heap_base_is_8_aligned_for_every_pool_length(built):
    bases = {(n, mod): H.heap_base(m[mod]["wasm"]) for n, m in built.items() for mod in MODS}
    assert misaligned(built) == [], bases
    # anti-vacuity: the generator really moves the scalar arm's base across several values
    assert len({b for (_n, mod), b in bases.items() if mod == "list"}) >= 3, bases


def test_control_c_a1_unaligned_base_goes_red(faulted):
    bad = misaligned(faulted)
    assert len(bad) == len(faulted) * len(MODS), bad  # every faulted module is 4 mod 8


# ------------------------------------------------------------------------------------------- the hosts
@pytest.mark.parametrize("copy", sorted(H.SHIM_COPIES))
def test_shim_node_every_pool_length_matches_cpython(built, copy, tmp_path):
    res = H.run_js(shim_spec("shim", H.SHIM_COPIES[copy], built.values()), tmp_path)
    assert check_rows(res, built, f"shim:{copy}") == []


def test_shim_browser_every_pool_length_matches_cpython(built, tmp_path):
    gate(H.browser_available(), "playwright (node) + Chromium are required for the browser leg")
    res = H.run_js(shim_spec("browser", H.SHIM_COPIES["gradio"], built.values()), tmp_path)
    assert check_rows(res, built, "browser") == []


@pytest.mark.parametrize("leg", ["glue", "edge"])
def test_glue_every_pool_length_matches_cpython(built, leg, tmp_path):
    spec = {"mode": "glue", "calls": [
        {"glue": str(m[mod][leg]), "fn": fn, "args": [enc(a) for a in args]}
        for m in built.values() for mod, fn, _t, args, _r in CALLS]}
    res = H.run_js(spec, tmp_path)
    assert check_rows(res, built, leg) == []


def _server_results(mods: dict):
    from pythscribe.runtime import ServerKernel
    out = []
    for n, m in mods.items():
        ks = {mod: ServerKernel.from_wasm(m[mod]["wasm"], name=f"pool{n}_{mod}") for mod in MODS}
        for mod, fn, t, args, rt in CALLS:
            try:
                v = ks[mod].call(fn, t, [list(a) if isinstance(a, list) else a for a in args], return_type=rt).value
                out.append({"ok": {"num": repr(float(v))}})
            except Exception as e:  # noqa: BLE001 -- recorded and compared below
                out.append({"err": type(e).__name__, "msg": str(e)})
    return out


def test_server_every_pool_length_matches_cpython(built):
    from pythscribe.runtime import wasmtime_available
    gate(wasmtime_available(), "wasmtime-py is required for the server path")
    assert check_rows(_server_results(built), built, "server") == []


# ------------------------------------------------------------------------------------------- C-A2
def test_host_rule_alone_marshals_an_unaligned_module(faulted, tmp_path):
    """A module built before the compiler fix (C-A1's base) still marshals: the host rule holds alone."""
    res = H.run_js(shim_spec("shim", H.SHIM_COPIES["ffi"], faulted.values()), tmp_path)
    assert check_rows(res, faulted, "shim-on-faulted") == []
    assert check_rows(_server_results(faulted), faulted, "server-on-faulted") == []


# sweep18b A56: since n645b a list's block is placed by `__pyLayBlock` (its own 8-byte rule; `__pyAlloc8` is the
# fallback for a non-bump allocator), so the shim's rule the lists depend on is the layout line
LAY_ALIGN_LINE = "  const p = at + ((8 - (at % 8)) % 8);\n"


def test_control_c_a2_shim_rule_off_goes_red(faulted, tmp_path):
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    assert text.count(ALIGN_LINE) == 1, "the control's anchor (the __pyAlloc8 align line) drifted"
    assert text.count(LAY_ALIGN_LINE) == 1, "the control's anchor (the __pyLayBlock align line) drifted"
    mutant = tmp_path / "list_buffer.mjs"
    mutant.write_text(text.replace(ALIGN_LINE, "").replace(LAY_ALIGN_LINE, "  const p = at;\n"), encoding="utf-8")
    res = H.run_js(shim_spec("shim", mutant, faulted.values()), tmp_path)
    bad = check_rows(res, faulted, "shim-rule-off")
    # every list-param call is refused; the str-only kernel needs no alignment. Since n645b the fill phase builds the
    # element view at the laid-out offset BEFORE the write-phase #509 assert, so the refusal is either the #509 text
    # or the engine's own typed-array alignment RangeError (both stop the call before any element is written)
    assert {fn for _l, _n, fn, _r, _w in bad} == LIST_FNS, bad
    assert all("unaligned offset" in r.get("msg", "")
               or (r.get("err") == "RangeError" and "should be a multiple of 8" in r.get("msg", ""))
               for *_x, r, _w in bad), bad


def test_control_c_a2_server_rule_off_goes_red(faulted, monkeypatch):
    from pythscribe import runtime as rt
    monkeypatch.setattr(rt._Instance, "_alloc8", lambda self, store, size: self.alloc(store, (size + 7) & ~7))
    bad = check_rows(_server_results(faulted), faulted, "server-rule-off")
    assert {fn for _l, _n, fn, _r, _w in bad} == LIST_FNS, bad
    assert all(r.get("err") == "ServerFfiError" and "unaligned" in r["msg"] for *_x, r, _w in bad), bad


def test_generated_case_space_is_complete():
    """The generator's cross product (anti-vacuity): 17 pool lengths x 5 kernels (4 param kinds + the
    odd-bool-then-float pair)."""
    assert len(POOL_LENGTHS) * len(CALLS) == 85
    kinds = {t for _m, _f, ts, _a, _r in CALLS for t in ts}
    assert {"list[int]", "list[float]", "list[bool]", "str"} <= kinds
    assert all(math.isfinite(float(v)) for n in (0, 16) for v in cpython_results(n))
