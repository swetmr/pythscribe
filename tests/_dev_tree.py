"""Tests that read a file only the development tree has.

The published tree is a snapshot of this one without its internal files (plans, specs, the release scripts). A test in a
published module that reads such a file names it here, in one of two ways:

    @dev_only("plans/x.py")          the test exists only where the file does: on the published tree the name is bound to
    def test_...():                  None, so pytest collects nothing (no skip to list, no test that passes on nothing)

    FILES = present([...])           a list of files to read: the published tree keeps the ones it has

    @dev_history("763b24ff8")        the same for a test that reads a commit of the development history (`git show
    def test_...():                  REV:path`): the published tree is one squashed commit and has none of them;
                                     no argument: a test that searches the history (`git log --grep`)

On the development tree neither narrows anything: a named file or commit that is missing is an error at import. A
module whose subject is a stripped file, or whose every test reads the development history, is not a case for this
helper: the snapshot strips the module.
`tests/assurance/test_dev_tree.py` checks that every path named through `dev_only` is one the snapshot strips.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def is_dev(root: Path = ROOT) -> bool:
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import gate_registry
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    return gate_registry.tree_kind(root) == "dev"


def present(rels, root: Path = ROOT) -> tuple:
    """`rels`, less the ones the published tree does not have; on the development tree every one must exist."""
    rels = tuple(rels)
    missing = [r for r in rels if not (root / r).exists()]
    if missing and is_dev(root):
        raise FileNotFoundError(f"named by a test and missing from the development tree: {missing}")
    return tuple(r for r in rels if r not in missing)


def dev_only(*rels: str, root: Path = ROOT):
    """The decorated test where every path of `rels` exists, None on a published tree without one of them."""
    kept = present(rels, root) == rels
    return lambda test: test if kept else None


def _resolves(rev: str, root: Path) -> bool:
    p = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"],
                       capture_output=True, text=True)
    return p.returncode == 0


def dev_history(*revs: str, root: Path = ROOT):
    """The decorated test where the tree is the development tree and every commit of `revs` is in its history; None on
    a published tree. On the development tree a commit that does not resolve is an error (a shallow or partial clone
    cannot run the test it names)."""
    if not is_dev(root):
        return lambda test: None
    missing = [r for r in revs if not _resolves(r, root)]
    if missing:
        raise LookupError(f"named by a test and missing from the development history: {missing}")
    return lambda test: test
