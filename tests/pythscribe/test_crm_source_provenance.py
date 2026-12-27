"""#534 C1 gate `crm-source-provenance` (validation; requirements §4.8): every vendored source, shim header
and the build recipe hash to the sha256 committed in third_party/vendored.json AND the component's
PROVENANCE.md; a file of a vendored tree that is not listed is RED. Runs without the toolchain (push CI).

NC-C14: a COMMENT-only edit to exp.c leaves the blob byte-identical (so crm-blob-reproducible stays GREEN
-- the reason this gate exists) and is RED here."""
from __future__ import annotations

import shutil
import sys

from _crm_support import REPO, build, unit_bytes, BLOB_DIR

sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "crm"))
import provenance  # noqa: E402

from test_crm_blob_reproducible import _crm_tree_copy, _pretag_gate  # noqa: E402

EXP = "third_party/core-math/src/binary64/exp/exp.c"


def test_vendored_sources_match_their_committed_hashes():
    assert provenance.check() == []


def test_every_component_is_present_and_the_19_core_math_files_are_listed():
    v = provenance.load()
    cm = next(c for c in v["components"] if c["name"] == "core-math")
    srcs = [f["path"] for f in cm["files"] if f["path"].endswith((".c", ".h"))]
    assert len(srcs) == 19, srcs


def test_nc_c14_comment_only_edit_is_red_here_and_invisible_to_the_blob(tmp_path, monkeypatch):
    root = _crm_tree_copy(tmp_path / "tree")
    src = root / EXP
    src.write_bytes(src.read_bytes().replace(b"/* Correctly rounded", b"/*  Correctly rounded", 1))
    red = provenance.check(root=root)
    assert any(EXP in x and "edited" in x for x in red), red
    # the registered pretag entry is RED on the same bad tree (registry no-op control)
    reg = _pretag_gate("crm-source-provenance", root, monkeypatch)
    assert reg and EXP in reg[0], reg
    # ... and the blob cannot see it: the comment-edited exp.c compiles to the committed exp.wasm
    out = tmp_path / "b"
    build(out, units=["exp"], src_override=[f"{EXP}={src}"])
    assert unit_bytes(out, "exp") == (BLOB_DIR / "exp.wasm").read_bytes()


def test_an_unlisted_file_in_a_vendored_tree_is_red(tmp_path):
    root = _crm_tree_copy(tmp_path / "tree")
    (root / "third_party/musl/src/math/exp2.c").write_text("double exp2(double x){return x;}\n")
    red = provenance.check(root=root)
    assert any("exp2.c" in x and "NOT LISTED" in x for x in red), red


def test_a_sha_missing_from_provenance_md_is_red(tmp_path):
    root = _crm_tree_copy(tmp_path / "tree")
    pm = root / "third_party/core-math/PROVENANCE.md"
    v = provenance.load()
    sha = next(f["sha256"] for c in v["components"] for f in c["files"] if f["path"] == EXP)
    pm.write_text(pm.read_text(encoding="utf-8").replace(sha, "0" * 64), encoding="utf-8")
    red = provenance.check(root=root)
    assert any("not recorded" in x and EXP in x for x in red), red


def test_a_removed_component_is_red():
    v = provenance.load()
    v["components"] = [c for c in v["components"] if c["name"] != "musl"]
    assert any("`musl` missing" in x for x in provenance.check(vendored=v))
