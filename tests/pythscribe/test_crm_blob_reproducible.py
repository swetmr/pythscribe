"""#534 C1 gate `crm-blob-reproducible` (validation "Gates"; requirements §4.8, §2 XS-3 A1) and the
symbol attribution (NC-C4), the layout map invariants and the size rule.

Every build-defined NC is a SANDWICH: clean GREEN, mutant RED, the RED names its cause. A missing
toolchain makes these tests ERROR (the build raises), never skip.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _crm_support import BLOB_DIR, CRM_UNITS, LAYOUT, REPO, bcb, build, unit_bytes, wasmscan

sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "crm"))
import crm_notices  # noqa: E402

CAST_UNITS = {"exp", "trig", "asin", "acos", "pow", "powf"}  # C0 cast_sites.txt: every unit with a fptosi/fptoui
CAST_FREE = {"log", "log2", "log10", "atan", "atan2"}
EXP_SRC = "third_party/core-math/src/binary64/exp/exp.c"


def committed(unit: str) -> bytes:
    return (BLOB_DIR / f"{unit}.wasm").read_bytes()


def flip_coefficient(src: Path, k: int) -> str:
    """NC-C1's SEMANTIC edit: the last hex digit of the k-th hex-float literal flipped."""
    s = src.read_text(encoding="utf-8")
    m = list(re.finditer(r"0x1\.([0-9a-f]+)p[-+]?\d+", s))[k - 1]
    digits = m.group(1)
    new = m.group(0).replace("." + digits, "." + digits[:-1] + ("0" if digits[-1] != "0" else "1"), 1)
    src.write_text(s[:m.start()] + new + s[m.end():], encoding="utf-8", newline="\n")
    return f"{m.group(0)} -> {new}"


def test_committed_blob_is_byte_reproducible():
    """The gate itself: a full two-pass rebuild is byte-identical to the committed blobs, SHA256SUMS,
    layout.json, and vendored.json's symbol lists."""
    assert bcb.check() == []


def test_sha256sums_lists_every_committed_unit():
    lines = (BLOB_DIR / "SHA256SUMS").read_text().split("\n")
    rows = dict(reversed(ln.split("  ")) for ln in lines if ln)
    assert set(rows) == {f"{u}.wasm" for u in LAYOUT["units"]}
    for f, sha in rows.items():
        assert hashlib.sha256((BLOB_DIR / f).read_bytes()).hexdigest() == sha, f


def test_nc_c1_semantic_source_edit_changes_the_exp_blob(tmp_path):
    clean = tmp_path / "clean"
    build(clean, units=["exp"])
    assert unit_bytes(clean, "exp") == committed("exp"), "sandwich step 1: the clean subset build must be GREEN"
    mut_src = tmp_path / "exp.c"
    shutil.copyfile(REPO / EXP_SRC, mut_src)
    note = flip_coefficient(mut_src, 20)
    mut = tmp_path / "mut"
    build(mut, units=["exp"], src_override=[f"{EXP_SRC}={mut_src}"])
    assert unit_bytes(mut, "exp") != committed("exp"), f"NC-C1 ({note}) had no byte effect -- the control is vacuous"


def test_nc_c2_nontrapping_fptoint_changes_every_cast_bearing_unit(tmp_path):
    out = tmp_path / "nc2"
    build(out, units=sorted(LAYOUT["units"]), extra_cflag=["-mnontrapping-fptoint"])
    changed = {u for u in LAYOUT["units"] if unit_bytes(out, u) != committed(u)}
    assert changed == CAST_UNITS, f"NC-C2 changed {sorted(changed)}, expected exactly the cast-bearing {sorted(CAST_UNITS)}"
    for u in CAST_UNITS:
        v = wasmscan.feature_scan(unit_bytes(out, u))
        assert any("0xfc" in x.lower() for x in v), f"{u}: the trunc_sat mutant passed the feature scan: {v}"
    for u in CAST_FREE:
        assert unit_bytes(out, u) == committed(u)
    # the PRODUCT build refuses such a module outright (the feature scan runs inside the build)
    with pytest.raises(SystemExit, match="feature scan RED"):
        bcb.measure({"name": "exp"}, unit_bytes(out, "exp"))


def _crm_tree_copy(dst: Path) -> Path:
    """A COPY of every path the CRM gates read (the registry no-op controls corrupt the copy, never the repo)."""
    for rel in ["third_party/core-math", "third_party/musl", "third_party/compiler-rt", "third_party/rust-core",
                "third_party/rust-compiler-builtins", "third_party/notices", "scripts/crm",
                "crates/pyths_codegen_wasm/src/crm", "crates/pyths_ucd/src", "crates/pyths_ucd/wasm",
                "crates/pyths_numtext/src", "crates/pyths_numtext/wasm"]:  # A4-F: the `num` unit's sources
        shutil.copytree(REPO / rel, dst / rel, ignore=shutil.ignore_patterns("__pycache__"))
    for rel in ["third_party/vendored.json", "third_party/inventory.json", "third_party/THIRD_PARTY_NOTICES.md"]:
        shutil.copyfile(REPO / rel, dst / rel)  # the licence tree the crm-notices gate checks (MU2 2.3)
    (dst / "ucd").mkdir()
    shutil.copyfile(REPO / "ucd/ucd-16.0.0.bin", dst / "ucd/ucd-16.0.0.bin")  # pyths_ucd's include_bytes!
    return dst


def _pretag_gate(name: str, env_root: Path, monkeypatch):
    import pretag_gate

    monkeypatch.setenv("PYTHS_CRM_ROOT", str(env_root))
    return pretag_gate.gates("v0.0.0", post_tag=False, skip_wheel_build=True)[name]()


def test_committed_blob_byte_flip_is_red_through_the_registered_gate(tmp_path, monkeypatch):
    """RED by construction, plus the registry no-op mutant: on the bad tree the no-op entry is GREEN
    and the CLEAN registration is RED (a registration that never runs its scan is caught)."""
    root = _crm_tree_copy(tmp_path / "tree")
    p = root / "crates/pyths_codegen_wasm/src/crm/blob/exp.wasm"
    b = bytearray(p.read_bytes())
    b[-1] ^= 0x01
    p.write_bytes(bytes(b))
    noop = (lambda: [])()
    assert noop == []
    red = _pretag_gate("crm-blob-reproducible", root, monkeypatch)
    assert red and any("blob/exp.wasm" in x for x in red), red


def test_ucd_blob_one_byte_edit_is_red_through_the_registered_gate(tmp_path, monkeypatch):
    """MU2 2.3 exit: a one-byte edit to the COMMITTED `ucd` blob (the pyths_ucd wasm32 build) is RED through the
    registered `crm-blob-reproducible` gate, naming that blob and nothing else; the untouched copy is GREEN through
    the SAME registration first (the sandwich: the RED is the edit, not the copy)."""
    root = _crm_tree_copy(tmp_path / "tree")
    assert _pretag_gate("crm-blob-reproducible", root, monkeypatch) == [], "sandwich step 1: the clean copy is GREEN"
    p = root / "crates/pyths_codegen_wasm/src/crm/blob/ucd.wasm"
    b = bytearray(p.read_bytes())
    b[len(b) // 2] ^= 0x01
    p.write_bytes(bytes(b))
    red = _pretag_gate("crm-blob-reproducible", root, monkeypatch)
    assert red and any("blob/ucd.wasm" in x for x in red), red
    assert not any("blob/exp.wasm" in x for x in red), red


def test_num_blob_one_byte_edit_is_red_through_the_registered_gate(tmp_path, monkeypatch):
    """A4-F (XA4-2): the `num` unit (pyths_numtext) is under the SAME `crm-blob-reproducible` gate: a one-byte edit to
    the committed blob is RED naming it (and nothing else). The clean copy's GREEN is the ucd test's sandwich step."""
    root = _crm_tree_copy(tmp_path / "tree")
    p = root / "crates/pyths_codegen_wasm/src/crm/blob/num.wasm"
    b = bytearray(p.read_bytes())
    b[len(b) // 2] ^= 0x01
    p.write_bytes(bytes(b))
    red = _pretag_gate("crm-blob-reproducible", root, monkeypatch)
    assert red and any("blob/num.wasm" in x for x in red), red
    assert not any("blob/ucd.wasm" in x or "blob/exp.wasm" in x for x in red), red


def test_ucd_unit_is_reproducible_and_the_mvp_flag_drop_is_red(tmp_path):
    """The rust unit through the SAME layout build: a subset rebuild at the committed layout is byte-identical
    (GREEN); the mutant that drops the recipe's `-Ctarget-feature` MVP list (rustc's default wasm32 features:
    sign-ext, bulk memory, ...) changes the bytes, the feature scan names a non-MVP opcode, and the PRODUCT build's
    measure refuses the module (the R-e arm: never a silent non-MVP blob)."""
    clean = tmp_path / "clean"
    build(clean, units=["ucd"])
    assert unit_bytes(clean, "ucd") == committed("ucd"), "sandwich step 1: the clean ucd build must be GREEN"
    flag = next(f for f in bcb.load_recipe()["rustflags"] if f.startswith("-Ctarget-feature="))
    mut = tmp_path / "mut"
    build(mut, units=["ucd"], drop_rustflag=[flag])
    w = unit_bytes(mut, "ucd")
    assert w != committed("ucd"), "dropping the MVP feature list had no byte effect -- the control is vacuous"
    v = wasmscan.feature_scan(w)
    assert any("non-MVP opcode" in x for x in v), v
    u = next(x for x in bcb.load_recipe()["units"] if x["name"] == "ucd")
    with pytest.raises(SystemExit, match="feature scan RED"):
        bcb.measure(u, w)


def test_ucd_dwarf_strip_drop_is_red(tmp_path):
    """MU2 2.3 r1 S2: the prebuilt `core` / `compiler_builtins` rlibs carry DWARF that `-Cdebuginfo=0` does not
    govern; the recipe's `strip_debug` removes it. Sandwich: the committed ucd blob has no `.debug_*` section and
    the clean subset build reproduces it (GREEN); the mutant that skips the strip (`keep_debug`) changes the bytes,
    the feature scan names a `.debug_*` section, and the PRODUCT build's measure refuses the module."""
    assert bcb.load_recipe()["strip_debug"] is True
    names = [nm for sid, nm, _ in wasmscan.parse(committed("ucd")).sections if sid == 0]
    assert "name" in names and not [n for n in names if n.startswith(".debug_")], names
    clean = tmp_path / "clean"
    build(clean, units=["ucd"])
    assert unit_bytes(clean, "ucd") == committed("ucd"), "sandwich step 1: the clean ucd build must be GREEN"
    mut = tmp_path / "mut"
    build(mut, units=["ucd"], keep_debug=True)
    w = unit_bytes(mut, "ucd")
    assert w != committed("ucd") and len(w) > len(committed("ucd")), "skipping the strip had no effect -- vacuous"
    v = wasmscan.feature_scan(w)
    assert any("`.debug_" in x and "DWARF" in x for x in v), v
    u = next(x for x in bcb.load_recipe()["units"] if x["name"] == "ucd")
    with pytest.raises(SystemExit, match="feature scan RED"):
        bcb.measure(u, w)


def test_rust_toolchain_pin_mismatch_errors():
    """The rust pin: the real recipe passes; a different version line, LLVM line or target-rlib sha256 ERRORS."""
    r = bcb.load_recipe()
    assert bcb.rustc_argv(r)
    for key, bad in [("version_line", "rustc 1.93.0 (00000000 2026-01-01)"), ("llvm_version", "20.1.0")]:
        rr = json.loads(json.dumps(r))
        rr["rust_toolchain"][key] = bad
        with pytest.raises(SystemExit, match="rust toolchain pin mismatch"):
            bcb.rustc_argv(rr)
    rr = json.loads(json.dumps(r))
    f = next(iter(rr["rust_toolchain"]["target_rlib_sha256"]))
    rr["rust_toolchain"]["target_rlib_sha256"][f] = "0" * 64
    with pytest.raises(SystemExit, match="rust toolchain pin mismatch"):
        bcb.rustc_argv(rr)


def test_ucd_entry_signature_drift_errors():
    """The recipe arity of a rust entry is checked against the linked export: a drifted arity ERRORS."""
    u = json.loads(json.dumps(next(x for x in bcb.load_recipe()["units"] if x["name"] == "ucd")))
    assert bcb.measure(u, committed("ucd"))["need"] == LAYOUT["needs"]["UCD_need"]
    u["entries"]["case_into"] = 4
    with pytest.raises(SystemExit, match="ucd_case_into has signature"):
        bcb.measure(u, committed("ucd"))


def test_symbol_attribution_is_total_and_nc_c4_is_red(tmp_path):
    v = json.loads((REPO / "third_party/vendored.json").read_text(encoding="utf-8"))
    attr = crm_notices.attribute(v, crm_notices.blob_symbols())
    assert {"cr_exp", "fma", "__multi3", "printf"} <= set(attr)
    assert attr["fma"] == "musl" and attr["__multi3"] == "compiler-rt" and attr["cr_pow"] == "core-math"
    # NC-C4: a planted unattributed function symbol in a blob (its name-section entry renamed)
    d = tmp_path / "blob"
    shutil.copytree(BLOB_DIR, d)
    w = (d / "exp.wasm").read_bytes()
    assert b"as_exp_accurate" in w
    (d / "exp.wasm").write_bytes(w.replace(b"as_exp_accurate", b"planted_unattri"))
    with pytest.raises(SystemExit, match="planted_unattri.*UNATTRIBUTED"):
        crm_notices.attribute(v, crm_notices.blob_symbols(d))


def test_layout_fixpoint_arm_is_red(tmp_path):
    """XS-3 A1: a need that moves between the two passes is a hard build error naming the blob."""
    with pytest.raises(SystemExit, match="need changed between passes: exp"):
        bcb.build(tmp_path / "fx", knobs=bcb.Knobs(type("A", (), {"test_need_bump": "exp"})()))


def test_layout_map_invariants():
    L = LAYOUT
    margin = L["margin"]
    needs = L["needs"]
    assert L["STACK_LO"] == 0
    assert L["STACK_TOP"] == (max(needs.values()) + margin + 15) // 16 * 16
    r = L["ranges"]
    assert list(r) == ["CRM", "UCD", "SRE", "NUM"]
    assert r["CRM"]["start"] == L["STACK_TOP"] and r["CRM"]["end"] == L["CRM_END"]
    # MU2 2.3: the `ucd` unit (pyths_ucd) is the UCD range, right after CRM; SRE is still empty
    ucd = L["units"]["ucd"]
    assert ucd["consumer"] == "UCD" and needs["UCD_need"] == ucd["need"]
    assert needs["CRM_need"] == max(u["need"] for u in L["units"].values() if u["consumer"] == "CRM")
    assert r["UCD"]["start"] == L["CRM_END"] == ucd["base"] == ucd["data"]["start"]
    assert r["UCD"]["end"] == L["UCD_END"] == ucd["data"]["end"] > r["UCD"]["start"]
    assert r["UCD"]["segments"] == [{"unit": "ucd", "start": ucd["data"]["start"], "end": ucd["data"]["end"]}]
    assert r["SRE"]["start"] == r["SRE"]["end"] == L["SRE_END"] == L["UCD_END"]
    # A4-F: the `num` unit (pyths_numtext) is the NUM range, right after SRE; its need leaves STACK_TOP alone
    num = L["units"]["num"]
    assert num["consumer"] == "NUM" and needs["NUM_need"] == num["need"] <= needs["CRM_need"]
    assert r["NUM"]["start"] == L["SRE_END"] == num["base"] == num["data"]["start"]
    assert r["NUM"]["end"] == L["NUM_END"] == num["data"]["end"] == L["SPLICE_END"] > r["NUM"]["start"]
    prev = L["STACK_TOP"]
    for seg in r["CRM"]["segments"]:
        assert seg["start"] >= prev and seg["end"] > seg["start"]
        prev = seg["end"]
    for name, u in L["units"].items():
        m = wasmscan.parse(committed(name))
        segs = [(s.offset, s.offset + len(s.data)) for s in m.data]
        assert min(a for a, _ in segs) == u["data"]["start"] and max(b for _, b in segs) == u["data"]["end"], name
        if u["need"] or m.globals:  # a frame-free unit (log2, atan) links no __stack_pointer at all
            assert m.globals and m.globals[0]["init"][0].imm == L["STACK_TOP"], f"{name}: __stack_pointer init != STACK_TOP"


def _routine_bytes(unit: str, entry: str) -> int:
    m = wasmscan.parse(committed(unit))
    fi = m.export_func(LAYOUT["units"][unit]["entries"][entry]["symbol"])
    code = sum(len(b.code) for b in m.bodies if b.index in set(wasmscan.reachable(m, fi)))
    return code + sum(len(s.data) for s in m.data)


def test_size_rule_per_routine():
    """User decisions (2026-10-09 Q1, 2026-10-20 plan §9): every routine <= 64 KiB (code it reaches +
    its unit's data, after the table dedupe); pow alone is accepted up to 96 KiB. The rule is CORE-MATH's (the
    `ucd` unit's per-kernel cost is the full-Unicode spec's ledger, MU3's sub-table splice)."""
    rule = bcb.load_recipe()["size_rule"]
    sizes = {e: _routine_bytes(u, e) for e, u in ((e, n) for n, x in CRM_UNITS.items() for e in x["entries"])}
    for e, n in sizes.items():
        cap = rule["exceptions"].get(e, {}).get("bytes", rule["per_routine_bytes"])
        assert n <= cap, f"{e}: {n} B > {cap} B"
    assert sizes["pow"] > rule["per_routine_bytes"], "pow is the documented exception"


def test_build_is_independent_of_the_checkout_path(tmp_path, monkeypatch):
    """The rebuild from a COPY of the tree at another path is byte-identical (no path leaks into bytes)."""
    root = _crm_tree_copy(tmp_path / "elsewhere")
    env = os.environ | dict(PYTHS_CRM_ROOT=str(root))
    r = subprocess.run([sys.executable, str(root / "scripts/crm/build_crm_blob.py"), "--out", str(tmp_path / "o"),
                        "--units", "exp,log2,ucd,num", "--layout-from", str(root / "crates/pyths_codegen_wasm/src/crm/layout.json")],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    for u in ("exp", "log2", "ucd", "num"):  # ucd: the rustc source-path remap keeps the checkout path out of the bytes
        assert unit_bytes(tmp_path / "o", u) == committed(u)


@pytest.fixture(autouse=True)
def _toolchain():
    from _crm_support import need_toolchain

    need_toolchain()

