"""#534 C1: the vendored-source provenance authority helpers (the `crm-source-provenance` gate).

`third_party/vendored.json` is the ONE attribution authority (requirements §4.7): every component
(licence, notice files, source files with their sha256, and -- for blob sources -- the blob function
symbols it covers). This module READS it for the gate and, with `--write-files`, refreshes the
`files` sha256 lists when a vendored file is deliberately changed (an AUTHORING step; the gate never
calls it, so the gate's expectation is always the COMMITTED sha, never a regeneration).

    python scripts/crm/provenance.py --check          # the crm-source-provenance predicate
    python scripts/crm/provenance.py --write-files    # authoring: re-hash the listed trees
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

# PYTHS_CRM_ROOT: a test-only override (the registry no-op controls run the gate over a corrupted COPY of the tree)
ROOT = Path(os.environ.get("PYTHS_CRM_ROOT") or Path(__file__).resolve().parents[2])
VENDORED = ROOT / "third_party" / "vendored.json"
# The trees whose EVERY file must be listed (a new unlisted file is RED).
COVERED_TREES = {
    "core-math": ["third_party/core-math"],
    "musl": ["third_party/musl"],
    "compiler-rt": ["third_party/compiler-rt"],
    "pythscribe-crm-shim": ["scripts/crm/shim"],
    # MU2 2.3 (user decision 2026-10-22): the Rust notice texts, copied from the pinned toolchain (the code is the
    # prebuilt rlib, pinned by sha256 in recipe.json `rust_toolchain`)
    "rust-core": ["third_party/rust-core"],
    "rust-compiler-builtins": ["third_party/rust-compiler-builtins"],
}
EXTRA_FILES = {
    "pythscribe-crm-shim": ["scripts/crm/crm_diag_stub.c", "scripts/crm/build_crm_blob.py",
                            "scripts/crm/build_crm_blob.sh", "scripts/crm/recipe.json",
                            "scripts/crm/wasmscan.py", "scripts/crm/fenv_readers.py",
                            "scripts/crm/feature_scan.py", "scripts/crm/crm_notices.py"],
}
PROVENANCE_FILES = {
    "core-math": "third_party/core-math/PROVENANCE.md",
    "musl": "third_party/musl/PROVENANCE.md",
    "compiler-rt": "third_party/compiler-rt/PROVENANCE.md",
    "rust-core": "third_party/rust-core/PROVENANCE.md",
    "rust-compiler-builtins": "third_party/rust-compiler-builtins/PROVENANCE.md",
}


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load(path: Path = VENDORED) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def tree_files(name: str, root: Path = ROOT) -> list[str]:
    out = []
    for t in COVERED_TREES.get(name, []):
        for p in sorted((root / t).rglob("*")):
            if p.is_file() and p.name != "PROVENANCE.md" and "__pycache__" not in p.parts:
                out.append(p.relative_to(root).as_posix())
    return out + EXTRA_FILES.get(name, [])


def check(vendored: dict | None = None, root: Path = ROOT) -> list[str]:
    """[] iff every listed file hashes to its committed sha256 (in vendored.json AND in the component's
    PROVENANCE.md), and every file of a covered tree is listed."""
    v = vendored if vendored is not None else load()
    problems = []
    comps = {c["name"]: c for c in v["components"]}
    for name in COVERED_TREES:
        if name not in comps:
            problems.append(f"component `{name}` missing from vendored.json")
    for c in v["components"]:
        listed = {f["path"]: f["sha256"] for f in c.get("files", [])}
        prov = None
        if c["name"] in PROVENANCE_FILES:
            pp = root / PROVENANCE_FILES[c["name"]]
            prov = pp.read_text(encoding="utf-8") if pp.is_file() else ""
            if not prov:
                problems.append(f"{PROVENANCE_FILES[c['name']]}: missing")
        for path, want in sorted(listed.items()):
            p = root / path
            if not p.is_file():
                problems.append(f"{path}: listed in vendored.json but absent")
                continue
            got = sha256_file(p)
            if got != want:
                problems.append(f"{path}: sha256 {got} != committed {want} (vendored source edited)")
            if prov is not None and want not in prov:
                problems.append(f"{path}: committed sha256 {want[:16]}... not recorded in {PROVENANCE_FILES[c['name']]}")
        if c["name"] in COVERED_TREES:
            for path in tree_files(c["name"], root):
                if path not in listed:
                    problems.append(f"{path}: a file of the vendored tree is NOT LISTED in vendored.json")
    return problems


def write_files() -> None:
    v = load()
    for c in v["components"]:
        if c["name"] in COVERED_TREES:
            c["files"] = [{"path": p, "sha256": sha256_file(ROOT / p)} for p in tree_files(c["name"])]
    VENDORED.write_bytes((json.dumps(v, indent=1) + "\n").encode())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--write-files", action="store_true")
    a = ap.parse_args(argv)
    if a.write_files:
        write_files()
        return 0
    problems = check()
    if problems:
        print(f"crm-source-provenance: RED ({len(problems)}):", file=sys.stderr)
        for p in problems:
            print("  " + p, file=sys.stderr)
        return 1
    print("crm-source-provenance: OK -- every vendored file matches its committed sha256 and is listed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
