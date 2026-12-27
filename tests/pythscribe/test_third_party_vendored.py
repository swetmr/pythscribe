"""#534 C1 licences (validation "licences" row; requirements §4.7; W-C7 / NC-C3 / NC-C3b).

The expectation of every licence surface starts from the BLOB (its symbols, attributed through
third_party/vendored.json), never from vendored.json alone."""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

import pytest

from _crm_support import REPO

sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "crm"))
import crm_notices  # noqa: E402
import verify_wheel_license as vwl  # noqa: E402

from test_crm_blob_reproducible import _crm_tree_copy, _pretag_gate  # noqa: E402

VENDORED = json.loads((REPO / "third_party/vendored.json").read_text(encoding="utf-8"))


def repo_text(rel: str):
    p = REPO / rel
    return p.read_text(encoding="utf-8") if p.is_file() else None


def blob_notice(component: str) -> str:
    """`third_party/notices/<file>` of a blob component, read from the GENERATED inventory (the generator owns the
    file name), never spelled here -- a stale spelling would silently stop a mutation from reaching its file."""
    inv = json.loads((REPO / "third_party/inventory.json").read_text(encoding="utf-8"))
    [row] = [r for r in inv["vendored_blob"] if r["component"] == component]
    rel = f"third_party/notices/{row['notice']}"
    assert (REPO / rel).is_file(), rel
    return rel


def test_the_shipped_licence_tree_carries_every_copyright_line_and_text():
    assert vwl.crm_notice_problems(repo_text) == []


def test_fourteen_distinct_core_math_copyright_lines_at_the_pin():
    cm = next(c for c in VENDORED["components"] if c["name"] == "core-math")
    lines = crm_notices.component_copyright_lines(cm)
    assert len(lines) == 14 and all(ln.startswith("Copyright") for ln in lines)


def test_section_text_is_fresh_and_carries_both_mit_texts():
    text = crm_notices.section_text()
    assert (REPO / "crates/pyths_codegen_wasm/src/crm/notices.txt").read_text(encoding="utf-8") == text
    assert (REPO / "third_party/core-math/LICENSE").read_text(encoding="utf-8").strip() in text
    assert "Copyright © 2005-2020 Rich Felker, et al." in text
    assert "compiler-rt" not in text, "the LLVM exception: no compiler-rt notice owed in object form"


def test_nc_c3_component_removed_from_vendored_json_is_red_on_every_surface():
    v = copy.deepcopy(VENDORED)
    v["components"] = [c for c in v["components"] if c["name"] != "musl"]
    with pytest.raises(SystemExit, match="`fma`: UNATTRIBUTED"):
        crm_notices.present_components(v)          # the generator / section text / pyths licenses source
    with pytest.raises(SystemExit, match="UNATTRIBUTED"):
        crm_notices.section_text(v)


def test_nc_c3_through_the_wheel_check_and_the_registered_gate(tmp_path, monkeypatch):
    root = _crm_tree_copy(tmp_path / "tree")
    v = copy.deepcopy(VENDORED)
    v["components"] = [c for c in v["components"] if c["name"] != "core-math"]
    (root / "third_party/vendored.json").write_text(json.dumps(v), encoding="utf-8")
    monkeypatch.setattr(crm_notices, "VENDORED", root / "third_party/vendored.json")
    assert any("UNATTRIBUTED" in x for x in vwl.crm_notice_problems(repo_text))
    red = _pretag_gate("crm-notices", root, monkeypatch)
    assert red and "UNATTRIBUTED" in red[0], red


def test_nc_c3b_one_copyright_line_removed_from_the_notice_is_red():
    victim = "Copyright (c) 2022 CERN."
    notice = blob_notice("core-math")

    def edited(rel: str):
        t = repo_text(rel)
        return t.replace(victim + "\n", "", 1) if t and rel in (notice, "third_party/THIRD_PARTY_NOTICES.md") else t

    red = vwl.crm_notice_problems(edited)
    assert any(victim in x for x in red), red
    assert any(victim in x and notice.rsplit("/", 1)[1] in x for x in red), "the notice FILE edit reached its check"


# ---------------------------------------------------------------- MU2 2.3: the Rust notices (user decision 2026-10-22)

RUST = ("rust-core", "rust-compiler-builtins")
RUST_LINE = "Copyright: The Rust Project Developers (see https://thanks.rust-lang.org)"


def test_the_rust_notices_are_owed_and_reach_the_licence_tree():
    """rust-core / rust-compiler-builtins owe a notice in object form; their notice texts are the vendored copies of
    the pinned toolchain's files; THIRD_PARTY_NOTICES.md (= `pyths licenses`) carries each licence text byte-exact and
    the sourced copyright line."""
    owed = {c["name"]: c for c in crm_notices.owed_components()}
    md = (REPO / "third_party/THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for name in RUST:
        c = owed[name]
        assert c["notice_required_in_object_form"] is True
        assert crm_notices.component_copyright_lines(c) == [RUST_LINE]
        assert all(nf in c["notice_source"] or nf.endswith("COPYRIGHT-library.txt") for nf in c["notice_files"])
        assert (REPO / c["notice_files"][0]).read_text(encoding="utf-8").strip() in md
    assert md.count(f"- {RUST_LINE}") == 2
    assert "Permission is hereby granted, free of charge, to any\nperson obtaining" in md  # rust-lang/rust LICENSE-MIT


def test_the_section_covers_the_spliced_units_only_and_carries_rust_once_ucd_is_spliced(monkeypatch):
    """An emitted module carries the notices of the code it contains: in MU2 only CORE-MATH units are spliced, so
    the section has no Rust notice; the MU3 switch (`SPLICED_CONSUMERS` += "UCD") makes the section carry both Rust
    components' copyright line and MIT text (the test obligation MU3 inherits)."""
    text = crm_notices.section_text()
    assert RUST_LINE not in text and "rust-core" not in text
    monkeypatch.setattr(crm_notices, "SPLICED_CONSUMERS", ("CRM", "UCD"))
    both = crm_notices.section_text()
    assert both.startswith(text.split("== core-math")[0])
    for name in RUST:
        assert f"== {name} (" in both
    assert RUST_LINE in both
    assert (REPO / "third_party/rust-core/LICENSE-MIT").read_text(encoding="utf-8").strip() in both


@pytest.mark.parametrize("mutation", ["no-notice-file", "absent-notice-file", "no-copyright-line", "invented-line"])
def test_a_missing_required_notice_is_red(mutation):
    """The ONE authority `owed_components` is RED -- never a silent skip -- for each way an owed notice can go
    missing; the unmutated vendored.json is GREEN (sandwich)."""
    assert {c["name"] for c in crm_notices.owed_components(VENDORED)} >= set(RUST)
    v = copy.deepcopy(VENDORED)
    c = next(x for x in v["components"] if x["name"] == "rust-core")
    if mutation == "no-notice-file":
        c["notice_files"] = []
        want = "third-party component `rust-core`"
    elif mutation == "absent-notice-file":
        c["notice_files"] = ["third_party/rust-core/NOT-THERE"] + c["notice_files"]
        want = "absent or empty"
    elif mutation == "no-copyright-line":
        c["copyright_lines"] = []
        want = "resolves no copyright line"
    else:
        c["copyright_lines"] = ["Copyright (c) 2026 Somebody Invented"]
        want = "never invented"
    with pytest.raises(SystemExit, match=re.escape(want)):
        crm_notices.owed_components(v)


def test_a_missing_rust_notice_is_red_through_the_wheel_check_and_the_registered_gate(tmp_path, monkeypatch):
    """Sandwich through the registered `crm-notices` gate: the clean tree copy is GREEN, then the rust-core notice
    removed from the committed licence tree (its notices/ file + its THIRD_PARTY_NOTICES.md copyright line) is RED,
    naming the component."""
    root = _crm_tree_copy(tmp_path / "tree")
    assert _pretag_gate("crm-notices", root, monkeypatch) == [], "sandwich step 1: the clean copy is GREEN"
    (root / blob_notice("rust-core")).unlink()
    red = _pretag_gate("crm-notices", root, monkeypatch)
    assert red and "rust-core" in red[0] and "missing" in red[0], red

    def no_line(rel: str):
        t = repo_text(rel)
        # both Rust components share the one line, so every occurrence goes (the md check is per line)
        return t.replace(f"- {RUST_LINE}\n", "") if t and rel.endswith("THIRD_PARTY_NOTICES.md") else t

    assert any("rust-core" in x and RUST_LINE in x for x in vwl.crm_notice_problems(no_line))


def test_headerless_file_without_a_notice_file_is_red():
    musl = copy.deepcopy(next(c for c in VENDORED["components"] if c["name"] == "musl"))
    musl["notice_files"] = []
    with pytest.raises(SystemExit, match="no copyright header"):
        crm_notices.component_copyright_lines(musl)
