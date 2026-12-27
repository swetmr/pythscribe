"""#534 C1 (requirements §4.7): the ONE derivation of the CORE-MATH blob's licence notices.

Every licence surface -- the wheel's and npm package's `THIRD_PARTY_NOTICES.md` (through
`scripts/gen_third_party_notices.py`), `pyths licenses`, and the `pythscribe.notices` custom section
of every emitted module that contains a routine -- derives its expectation HERE, and HERE starts from
the BLOB, not from `vendored.json` alone:

1. read every committed blob module's `name` section (its function symbols);
2. attribute each symbol to the ONE `third_party/vendored.json` component whose `symbols` list holds
   it (an unattributed symbol, or one claimed twice, is RED -- NC-C4);
3. the components present = those with >= 1 attributed symbol (so deleting a component from
   vendored.json makes its symbols unattributed and turns EVERY surface RED -- NC-C3, never a silent
   loss of its notice);
4. for each present component that owes a notice in object form, the VERBATIM per-file copyright
   lines of its vendored source files (years included); a headerless file falls back to its
   component's notice file, and a headerless file whose component has no notice file is RED. A
   component whose code is a PREBUILT object (the Rust `core` / `compiler_builtins` rlibs of the `ucd`
   unit, MU2 2.3) names its `copyright_lines` explicitly; each must be a verbatim line of one of its
   notice files (sourced, never invented);
5. `owed_components` (MU2 2.3, user decision 2026-10-22) is the ONE "who ships a notice" authority:
   every present THIRD-PARTY component must have a notice file, and one that owes a notice in object
   form must resolve >= 1 copyright line -- else RED (never a silent skip). The wheel's notices
   (`gen_third_party_notices.py`), `pyths licenses` and the wheel check (`verify_wheel_license.py`)
   all iterate it.

The `pythscribe.notices` SECTION covers the components of the SPLICED units only (`SPLICED_CONSUMERS`):
an emitted module carries the notices of the code it contains. In MU2 only CORE-MATH routines are
spliced; MU3 adds `"UCD"` when it splices a `ucd_*` routine, and the section then carries the Rust
notices (pinned by test_third_party_vendored.py).

A.4 A4-F (decision Q2, XA4-2): the NUM consumer (`pyths_numtext`) is spliced too. Its section text is a SEPARATE
file (`notices_num.txt`, the NUM group), so the CRM group's `notices.txt` -- carried by every CORE-MATH kernel -- is
unchanged (R-A4-55: a module with no str keeps its bytes); a module carries the text of each GROUP it splices
(`crm::Blob::notices_for`). The CRM group is CRM / UCD / SRE (one file, the MU2 rule), the NUM group is NUM.

    python scripts/crm/crm_notices.py --write   # (re)write crates/pyths_codegen_wasm/src/crm/notices.txt + notices_num.txt
    python scripts/crm/crm_notices.py --check   # RED unless both section texts are fresh, every owed notice
                                                # resolves, and the committed licence tree carries it
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

# PYTHS_CRM_ROOT: a test-only override (the registry no-op controls run the gate over a corrupted COPY of the tree)
ROOT = Path(os.environ.get("PYTHS_CRM_ROOT") or Path(__file__).resolve().parents[2])
sys.path.insert(0, str(Path(__file__).resolve().parent))
import wasmscan  # noqa: E402

VENDORED = ROOT / "third_party" / "vendored.json"
BLOB_DIR = ROOT / "crates" / "pyths_codegen_wasm" / "src" / "crm" / "blob"
SECTION_TEXT = ROOT / "crates" / "pyths_codegen_wasm" / "src" / "crm" / "notices.txt"
SECTION_TEXT_NUM = ROOT / "crates" / "pyths_codegen_wasm" / "src" / "crm" / "notices_num.txt"
SOURCE_SUFFIXES = (".c", ".h")
FIRST_PARTY_LICENCE = "LicenseRef-PythScribe"
# the consumers whose units are SPLICED into emitted modules (crm/splice.rs `plan` skips every other unit);
# MU3 adds "UCD" in the same change that splices a `ucd_*` routine; A4-F added "NUM" (its own section group)
SPLICED_CONSUMERS = ("CRM", "NUM")
# the section GROUP of each consumer: one section text per group (CRM -> notices.txt, NUM -> notices_num.txt)
GROUP = {"CRM": "CRM", "UCD": "CRM", "SRE": "CRM", "NUM": "NUM"}
GROUP_HEADER = {
    "CRM": ["This WebAssembly module contains correctly rounded math routines compiled from the",
            "following MIT-licensed sources (PythScribe #534)."],
    "NUM": ["This WebAssembly module contains the number<->text codec of its string kernels (PythScribe",
            "pyths_numtext, A.4 A4-F), compiled with the following MIT OR Apache-2.0 Rust library code."],
}


class NoticeError(SystemExit):
    def __init__(self, msg: str):
        super().__init__(f"crm_notices: RED -- {msg}")


def blob_symbols(blob_dir: Path = BLOB_DIR) -> dict[str, set[str]]:
    out = {}
    for p in sorted(blob_dir.glob("*.wasm")):
        m = wasmscan.parse(p.read_bytes())
        out[p.stem] = set(m.func_names.values())
    if not out:
        raise NoticeError(f"no blob module under {blob_dir}")
    return out


def _unit_components() -> tuple[dict[str, set[str]], set[str]]:
    """Per RUST unit of the recipe: the components its symbols may belong to (its `attribution` crates + its
    `member_attribution` archive members); and the union of them. A C unit's symbols belong to the other components."""
    recipe = json.loads((ROOT / "scripts" / "crm" / "recipe.json").read_text(encoding="utf-8"))
    allowed: dict[str, set[str]] = {}
    for u in recipe["units"]:
        if u.get("kind", "c") == "rust":
            allowed[u["name"]] = {c for _, c in u["attribution"]} | set(u.get("member_attribution", {}).values())
    return allowed, set().union(*allowed.values()) if allowed else set()


def attribute_units(vendored: dict, symbols: dict[str, set[str]]) -> dict[tuple[str, str], str]:
    """THE attribution: (unit, symbol) -> the ONE `vendored.json` component that owns it. A symbol name two
    components list (A4-F: `__multi3` is compiler-rt's in the C units and rust-compiler-builtins' in the Rust `num`
    unit) is resolved by the unit's kind (a Rust unit: its recipe attribution; a C unit: the non-Rust components);
    still ambiguous, or unowned, is RED (NC-C3 / NC-C4)."""
    owner: dict[str, list[str]] = {}
    for c in vendored["components"]:
        for s in c.get("symbols", []):
            owner.setdefault(s, []).append(c["name"])
    allowed, rust = _unit_components()
    out: dict[tuple[str, str], str] = {}
    problems = []
    for unit, syms in sorted(symbols.items()):
        for s in sorted(syms):
            o = owner.get(s, [])
            if len(o) > 1:
                o = [c for c in o if c in allowed[unit]] if unit in allowed else [c for c in o if c not in rust]
            if len(o) != 1:
                problems.append(f"blob `{unit}` symbol `{s}`: " + ("UNATTRIBUTED" if not o else f"claimed by {o}"))
            else:
                out[(unit, s)] = o[0]
    if problems:
        raise NoticeError("symbol attribution failed (NC-C3/NC-C4):\n  " + "\n  ".join(problems))
    return out


def attribute(vendored: dict, symbols: dict[str, set[str]]) -> dict[str, str]:
    """symbol -> component over the C units, then the Rust units (a name both list keeps its C owner): the
    symbol-level view of [`attribute_units`] (which every licence surface uses)."""
    allowed, _ = _unit_components()
    per = attribute_units(vendored, symbols)
    out: dict[str, str] = {}
    for (unit, s), c in sorted(per.items(), key=lambda kv: (kv[0][0] in allowed, kv[0])):
        out.setdefault(s, c)
    return out


def spliced_units(blob_dir: Path = BLOB_DIR, consumers: tuple[str, ...] | None = None) -> set[str]:
    """The units of the spliced consumers (default: `SPLICED_CONSUMERS`, read at call time), from the ONE layout
    map beside the blob directory."""
    consumers = SPLICED_CONSUMERS if consumers is None else consumers
    lay = json.loads((Path(blob_dir).parent / "layout.json").read_text(encoding="utf-8"))
    out = {n for n, u in lay["units"].items() if u["consumer"] in consumers}
    if not out:
        raise NoticeError(f"no unit of the spliced consumers {consumers} in the layout map")
    return out


def present_components(vendored: dict | None = None, blob_dir: Path = BLOB_DIR,
                       units: set[str] | None = None) -> list[dict]:
    """The components with >= 1 attributed symbol in `units` (default: every unit). The attribution itself
    is always TOTAL over every unit (NC-C3/NC-C4), whatever `units` selects."""
    v = vendored if vendored is not None else json.loads(VENDORED.read_text(encoding="utf-8"))
    syms = blob_symbols(blob_dir)
    attr = attribute_units(v, syms)
    names = {attr[(u, s)] for u, ss in syms.items() if units is None or u in units for s in ss}
    return [c for c in v["components"] if c["name"] in names]


def file_copyright_lines(path: Path) -> list[str]:
    head = path.read_text(encoding="utf-8").splitlines()[:30]
    return [ln.strip() for ln in head if "Copyright" in ln]


def component_copyright_lines(c: dict, root: Path = ROOT) -> list[str]:
    """The verbatim union (first-seen order over the sorted file list) of the component's per-file
    copyright lines; a headerless source file contributes its component notice file's lines."""
    notice_lines: list[str] = []
    for nf in c.get("notice_files", []):
        notice_lines += file_copyright_lines(root / nf)
    out: list[str] = []
    for f in c.get("files", []):
        p = root / f["path"]
        if p.suffix not in SOURCE_SUFFIXES:
            continue
        lines = file_copyright_lines(p)
        if not lines:
            if not c.get("notice_files"):
                raise NoticeError(f"{f['path']} has no copyright header and component `{c['name']}` has no notice file")
            lines = notice_lines
            if not lines:
                raise NoticeError(f"{f['path']} is headerless and `{c['name']}`'s notice file has no copyright line")
        for ln in lines:
            if ln not in out:
                out.append(ln)
    explicit = c.get("copyright_lines", [])
    if explicit:
        have = {ln.strip() for nf in c.get("notice_files", []) if (root / nf).is_file()
                for ln in (root / nf).read_text(encoding="utf-8").splitlines()}
        for ln in explicit:
            if ln not in have:
                raise NoticeError(f"component `{c['name']}`: copyright line {ln!r} is not a verbatim line of its notice "
                                  f"files {c.get('notice_files', [])} (a copyright line is sourced, never invented)")
            if ln not in out:
                out.append(ln)
    return out


def owed_components(vendored: dict | None = None, blob_dir: Path = BLOB_DIR, root: Path = ROOT) -> list[dict]:
    """The ONE "who ships a third-party notice" authority (every licence surface iterates it): the present
    components (over EVERY unit) that have a notice file. RED -- never a silent skip -- when a present
    third-party component has no notice file, a listed notice file is absent or empty, or a component that owes
    a notice in object form resolves no copyright line."""
    out, problems = [], []
    for c in present_components(vendored, blob_dir):
        nfs = c.get("notice_files", [])
        if not nfs:
            if c["licence"] != FIRST_PARTY_LICENCE:
                problems.append(f"third-party component `{c['name']}` ({c['licence']}) is in the blob but has no notice file")
            continue
        missing = [nf for nf in nfs if not (root / nf).is_file() or not (root / nf).read_text(encoding="utf-8").strip()]
        if missing:
            problems.append(f"component `{c['name']}`: notice file(s) {missing} absent or empty")
            continue
        if c.get("notice_required_in_object_form") and not component_copyright_lines(c, root):
            problems.append(f"component `{c['name']}` owes a notice in object form but resolves no copyright line")
            continue
        out.append(c)
    if problems:
        raise NoticeError("a required notice is missing:\n  " + "\n  ".join(problems))
    return out


def mit_permission_text(c: dict, root: Path = ROOT) -> str:
    """The component's licence text, verbatim: CORE-MATH's LICENSE whole; musl's COPYRIGHT between its
    two ruled lines (the MIT block, without the contributor list)."""
    text = (root / c["notice_files"][0]).read_text(encoding="utf-8")
    if c["name"] == "rust-compiler-builtins":
        # A4-F: its LICENSE.txt carries the MIT text between two ruled lines, then the Apache-2.0 texts; the code
        # is used under MIT (MIT OR Apache-2.0), so the section carries the MIT block only (as for musl)
        parts = [p for p in re.split(r"(?m)^-{20,}\s*$", text)]
        mit = [p for p in parts if p.lstrip("\n").startswith("MIT License")]
        if not mit:
            raise NoticeError("rust-compiler-builtins LICENSE.txt: the ruled MIT block was not found")
        return mit[0].strip("\n") + "\n"
    if c["name"] == "musl":
        parts = text.split("-" * 70)
        if len(parts) < 3:
            raise NoticeError("musl COPYRIGHT: the ruled MIT block was not found")
        return parts[1].strip("\n") + "\n"
    return text if text.endswith("\n") else text + "\n"


def section_text(vendored: dict | None = None, blob_dir: Path = BLOB_DIR, root: Path = ROOT,
                 group: str = "CRM") -> str:
    """The `pythscribe.notices` custom section content (U5) of one section GROUP: the union of the copyright lines
    of every component PRESENT IN A SPLICED UNIT of the group (the `SPLICED_CONSUMERS` whose `GROUP` it is) that owes
    a notice in object form, then that component's MIT text. (An emitted module carries the notices of the code it
    can contain.)"""
    consumers = tuple(c for c in SPLICED_CONSUMERS if GROUP[c] == group)
    present = {c["name"] for c in present_components(vendored, blob_dir, spliced_units(blob_dir, consumers))}
    comps = [c for c in owed_components(vendored, blob_dir, root)
             if c["name"] in present and c.get("notice_required_in_object_form")]
    out = [*GROUP_HEADER[group], ""]
    for c in comps:
        out.append(f"== {c['name']} ({c['upstream']}, {c['pin']}) ==")
        out += component_copyright_lines(c, root)
        out.append("")
        out.append(mit_permission_text(c, root).rstrip("\n"))
        out.append("")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    texts = {SECTION_TEXT: section_text(), SECTION_TEXT_NUM: section_text(group="NUM")}
    if a.write:
        for path, text in texts.items():
            path.write_bytes(text.encode("utf-8"))
            print(f"crm_notices: wrote {path.relative_to(ROOT)} ({len(text.encode())} B)")
        return 0
    for path, text in texts.items():
        have = path.read_bytes() if path.is_file() else b""
        if have != text.encode("utf-8"):
            print(f"crm_notices --check: RED -- {path.relative_to(ROOT)} is not a fresh derivation", file=sys.stderr)
            return 1
    # every owed notice reaches the COMMITTED licence tree (the wheel's THIRD_PARTY_NOTICES.md + notices/ +
    # inventory.json, which `pyths licenses` prints): the same predicate the per-wheel check runs
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import verify_wheel_license  # noqa: E402

    def committed(rel: str):
        p = ROOT / rel
        return p.read_text(encoding="utf-8") if p.is_file() else None

    tree = verify_wheel_license.crm_notice_problems(committed)
    if tree:
        print("crm_notices --check: RED -- the committed licence tree lacks an owed notice:", file=sys.stderr)
        for x in tree:
            print("  " + x, file=sys.stderr)
        return 1
    owed = [c["name"] for c in owed_components()]
    print(f"crm_notices --check: OK -- section fresh; owed notices {owed} all in third_party/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
