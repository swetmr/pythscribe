"""The prod_exec region KEY is crate-hash stable (#534 gates): `<fn>|<file>|<text hash>|<ordinal>`, where `<fn>` is
`regions.demangle` of the coverage function name. The toolchain mangles with Rust v0 (`_R...`), whose crate roots carry
the StableCrateId hash (`Cs<hash>_`), which moves with the crate's Cargo metadata (a feature, a dependency, the
toolchain); the v0 back-references are byte offsets, so a hash of a different LENGTH also moves every later `B<n>_`.
#534 added a dependency to pyths_codegen_wasm and re-keyed all ~9.5k pinned units (9595 "new" + 9502 GONE, no unit
changed). `canonical_v0` drops the crate-root hash and expands the back-references; every other disambiguator (closure
#N, impl, shim) is kept.

SPOT: the real pair from that gate run (the `demote::<[(String, String); 1]>` instantiation, hash and back-reference
both moved) and synthetic exports that differ ONLY in the crate hash give identical region tables.
Paired controls: keyed on the RAW symbol the same two exports share NO key (the fixture really changes the hash);
a changed region TEXT, a different closure index, a different generic argument and a different function each still
produce a different key (a real change still goes GONE).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "prod_exec"))

import regions as R  # noqa: E402

FILE = "crates/pyths_codegen_wasm/src/emit.rs"
OLD, NEW = "Cs5z9dmI2hbOF_", "CsLKUw4FPqJv_"  # the two pyths_codegen_wasm hashes of the 0d4751be gate run
# the demote instantiation as it was mangled under each hash (the back-reference moved BJ_ -> BI_)
DEMOTE_OLD = "_RINvCs5z9dmI2hbOF_18pyths_codegen_wasm6demoteATNtNtCsgEp9m9TvJEj_5alloc6string6StringBJ_Ej1_EB2_"
DEMOTE_NEW = "_RINvCsLKUw4FPqJv_18pyths_codegen_wasm6demoteATNtNtCsgEp9m9TvJEj_5alloc6string6StringBI_Ej1_EB2_"


def _fns(h: str) -> list[str]:
    """Function names whose back-references (if any) point BEFORE the crate hash, so a plain hash swap is exact."""
    return [
        f"_RNvNt{h}18pyths_codegen_wasm4emit9emit_expr",
        f"_RNCNvNt{h}18pyths_codegen_wasm4emit9emit_expr0B5_",      # closure #0 of emit_expr
        f"_RNCNvNt{h}18pyths_codegen_wasm4emit9emit_exprs_0B5_",    # closure #1 of emit_expr
        f"_RNvMs1_Nt{h}18pyths_codegen_wasm4emitNtB5_11WasmEmitter9emit_call",
    ]


SOURCE = {FILE: ["fn a() { x + 1 }", "fn b() { if c { d } else { e } }", "fn z() { y }", "fn w() { v }"]}


def _export(names: list[str]) -> dict:
    # one region per function, on line i+1 (a 1-based span covering the whole line)
    funcs = [{"name": n, "filenames": [str(REPO / FILE)],
              "regions": [[i % 4 + 1, 1, i % 4 + 1, 40, 1, 0, 0, R.CODE_REGION]]} for i, n in enumerate(names)]
    return {"data": [{"functions": funcs}]}


def _keys(names: list[str], source=None) -> set[str]:
    table, _ = R.regions_from_export(_export(names), {k: list(v) for k, v in (source or SOURCE).items()})
    return {r.key for r in table.regions}


def test_the_real_gate_pair_is_one_function():
    assert DEMOTE_OLD != DEMOTE_NEW
    assert R.demangle(DEMOTE_OLD) == R.demangle(DEMOTE_NEW)
    # the expansion is exact: the back-reference named the String path, and the instantiating crate
    assert R.demangle(DEMOTE_NEW) == ("_RINvC18pyths_codegen_wasm6demoteATNtNtC5alloc6string6String"
                                      "NtNtC5alloc6string6StringEj1_EC18pyths_codegen_wasm")


def test_a_crate_hash_change_keeps_every_key():
    old, new = _fns(OLD) + [DEMOTE_OLD], _fns(NEW) + [DEMOTE_NEW]
    for n in old + new:
        R._V0(n).symbol()  # every fixture name PARSES (a pass-through would make this test vacuous)
    assert _keys(old) == _keys(new)
    assert len(_keys(old)) == len(old)  # nothing collapsed


def test_control_keyed_on_the_raw_symbol_the_same_change_rekeys_everything(monkeypatch):
    old, new = _fns(OLD) + [DEMOTE_OLD], _fns(NEW) + [DEMOTE_NEW]
    monkeypatch.setattr(R, "canonical_v0", lambda s: s)  # the pre-fix key (the raw v0 symbol)
    monkeypatch.setattr(R, "stable_v0", lambda s: s)
    assert _keys(old).isdisjoint(_keys(new)), "the fixture must change the crate hash of every name"


def test_control_a_changed_region_text_still_rekeys():
    names = _fns(NEW)
    changed = {FILE: ["fn a() { x + 2 }", *SOURCE[FILE][1:]]}  # region 0's text changed
    before, after = _keys(names), _keys(names, changed)
    assert len(before - after) == 1 and len(after - before) == 1  # one GONE, one new; the rest stay


@pytest.mark.parametrize("a,b", [
    (f"_RNCNvNt{NEW}18pyths_codegen_wasm4emit9emit_expr0B5_", f"_RNCNvNt{NEW}18pyths_codegen_wasm4emit9emit_exprs_0B5_"),
    (DEMOTE_NEW, DEMOTE_NEW.replace("Ej1_E", "Ej2_E")),
    (f"_RNvNt{NEW}18pyths_codegen_wasm4emit9emit_expr", f"_RNvNt{NEW}18pyths_codegen_wasm4emit9emit_stmt"),
    (f"_RNvNt{NEW}18pyths_codegen_wasm4emit9emit_expr", f"_RNvNt{NEW}18pyths_codegen_wasm7numrepr9emit_expr"),
])
def test_control_a_different_function_is_a_different_name(a, b):
    """closure #0 vs #1, a different const generic argument, a different function, a different module."""
    assert R.demangle(a) != R.demangle(b)


def test_an_unknown_shape_passes_through_unchanged():
    for s in ("_RXnotav0symbol", "_RNvC", "plain_c_symbol"):
        assert R.canonical_v0(s) == s


def test_every_pinned_function_name_is_canonical():
    """The committed baseline is keyed on canonical names: each pinned `fn` parses as v0 and carries no crate hash."""
    base = json.loads((REPO / "tests" / "differential" / "wasm_net" / "prod_exec_baseline.json").read_text(encoding="utf-8"))
    fns = {u["fn"] for u in base["unevidenced"].values() if u.get("fn")}  # region AND emitted-arm units
    assert fns
    for fn in fns:
        if fn.startswith("_R"):
            assert R._V0(fn).symbol() == fn, fn  # parses, and is already canonical (no crate hash left)
    for key, u in base["unevidenced"].items():
        if u.get("fn"):
            assert key.startswith(u["fn"] + "|"), key
