"""#534 C1 gate `crm-feature-scan` (validation; requirements §4.2): every committed blob module is MVP-only
(an instruction-level walk), with no imported/exported mutable global, no table, no `producers` /
`target_features` section and no `.debug_*` (DWARF) section (MU2 2.3 r1 S2). NC-C15: each planted violation is
RED, through the same predicate the gate runs (scripts/crm/feature_scan.py) and through the registered pretag
entry."""
from __future__ import annotations

import shutil
import subprocess
import sys

import pytest

from _crm_support import BLOB_DIR, REPO, bcb, wasmscan

sys.path.insert(0, str(REPO / "scripts"))
import feature_scan  # noqa: E402

from test_crm_blob_reproducible import _crm_tree_copy, _pretag_gate  # noqa: E402

FIX = REPO / "tests" / "pythscribe" / "fixtures" / "crm"


def _tc():
    from _crm_support import need_toolchain

    need_toolchain()
    r = bcb.load_recipe()
    return r, bcb.check_toolchain(r)


def _cc_link(tmp, src, extra, export, *, strip=True):
    r, root = _tc()
    o, w = tmp / (src.stem + ".o"), tmp / (src.stem + "_" + export + ".wasm")
    flags = [f for f in r["cflags"]] + extra
    subprocess.run([bcb.tool(root, "clang"), *flags, "-c", str(src), "-o", str(o)], check=True, capture_output=True)
    raw = tmp / "raw.wasm"
    subprocess.run([bcb.tool(root, "wasm-ld"), "--no-entry", f"--export={export}", str(o), "-o", str(raw)], check=True, capture_output=True)
    if strip:
        subprocess.run([bcb.tool(root, "llvm-objcopy"), "--remove-section=producers", "--remove-section=target_features",
                        str(raw), str(w)], check=True, capture_output=True)
    else:
        shutil.copyfile(raw, w)
    return w.read_bytes()


def _custom(name: bytes, payload: bytes = b"") -> bytes:
    body = bytes([len(name)]) + name + payload
    return b"\x00" + bytes([len(body)]) + body


IMPORTED_MUT_GLOBAL = (b"\x00asm\x01\x00\x00\x00"
                       b"\x01\x05\x01\x60\x00\x01\x7f"            # type: () -> i32
                       b"\x02\x0a\x01\x03env\x01g\x03\x7f\x01"     # import env.g (mut i32)
                       b"\x03\x02\x01\x00"                          # func 0 : type 0
                       b"\x0a\x06\x01\x04\x00\x23\x00\x0b")         # global.get 0


def test_committed_blob_is_mvp_only():
    assert feature_scan.scan(sorted(BLOB_DIR.glob("*.wasm"))) == []
    assert len(list(BLOB_DIR.glob("*.wasm"))) == 13  # the 11 CORE-MATH units + `ucd` (MU2 2.3) + `num` (A4-F)


@pytest.mark.parametrize("plant", ["sign-ext", "trunc_sat", "imported-mut-global", "producers", "target_features",
                                   "debug_info"])
def test_nc_c15_each_planted_violation_is_red(plant, tmp_path):
    if plant == "sign-ext":
        w = _cc_link(tmp_path, FIX / "scan_plants.c", ["-msign-ext"], "sext")
        assert b"\xc4" in w
        want = "i64.extend32_s"
    elif plant == "trunc_sat":
        w = _cc_link(tmp_path, FIX / "cast_probe.c", ["-mnontrapping-fptoint"], "p64")
        want = "0xFC prefix"
    elif plant == "imported-mut-global":
        w = IMPORTED_MUT_GLOBAL
        assert wasmscan.parse(w).imports[0][2] == "global"
        want = "IMPORTED MUTABLE global"
    elif plant == "producers":
        w = _cc_link(tmp_path, FIX / "scan_plants.c", [], "sext", strip=False)
        want = "`producers` present"
    elif plant == "target_features":
        w = (BLOB_DIR / "exp.wasm").read_bytes() + _custom(b"target_features", b"\x00")
        want = "`target_features` present"
    else:  # S2: a DWARF section (what the prebuilt Rust rlibs leave in an un-stripped link)
        w = (BLOB_DIR / "ucd.wasm").read_bytes() + _custom(b".debug_info", b"\x00")
        want = "`.debug_info` present"
        assert wasmscan.feature_scan((BLOB_DIR / "ucd.wasm").read_bytes()) == []  # the clean twin is GREEN
    v = wasmscan.feature_scan(w)
    assert any(want in x for x in v), (plant, v)
    # the clean twin of the same construction is GREEN (sandwich): the plant, not the harness, is the cause
    if plant in ("sign-ext", "producers"):
        assert wasmscan.feature_scan(_cc_link(tmp_path, FIX / "scan_plants.c", [], "sext")) == []
    if plant == "trunc_sat":
        assert wasmscan.feature_scan(_cc_link(tmp_path, FIX / "cast_probe.c", [], "p64")) == []


@pytest.mark.parametrize("unit,section", [("exp", b"producers"), ("ucd", b".debug_line")])
def test_planted_module_in_the_blob_dir_is_red_through_the_registered_gate(unit, section, tmp_path, monkeypatch):
    root = _crm_tree_copy(tmp_path / "tree")
    p = root / f"crates/pyths_codegen_wasm/src/crm/blob/{unit}.wasm"
    p.write_bytes(p.read_bytes() + _custom(section, b"\x00"))
    red = _pretag_gate("crm-feature-scan", root, monkeypatch)
    assert red and f"{unit}.wasm" in red[0] and section.decode() in red[0], red
