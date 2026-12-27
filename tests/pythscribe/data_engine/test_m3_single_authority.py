"""Spine M3 (plans/PLAN_spine_M3.md D-M3-2, §5): ONE batch invoker and ONE OutRecord status reader, as AST lints
over `pythscribe/`:

  * `.call_batch(...)` is called only by `data/_batch.py` (the host-neutral `run_batch`) and by
    `runtime/__init__.py` (`ServerKernel.call_batch` -> `_Instance.call_batch`, the one export resolve-and-invoke);
  * `read_batch_status(...)` is called only by `runtime/__init__.py` (inside `_Instance.call_batch`);
  * nothing else under `pythscribe/` names a `__pyths_batch_` export in a call.
Paired controls: the same lints over a copy of the tree with a PLANTED second invoker / second reader are RED.
"""
from __future__ import annotations

import ast
import shutil
from pathlib import Path

from m3_common import REPO

PKG = REPO / "pythscribe"
INVOKERS = {"data/_batch.py", "runtime/__init__.py"}
READERS = {"runtime/__init__.py"}


def _calls(root: Path, attr: str) -> set[str]:
    hits = set()
    for p in root.rglob("*.py"):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                f = n.func
                name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
                if name == attr:
                    hits.add(p.relative_to(root).as_posix())
    return hits


def _string_batch_calls(root: Path) -> set[str]:
    """Files that call an export by a literal `__pyths_batch_` name (`exports["__pyths_batch_f"](...)`)."""
    hits = set()
    for p in root.rglob("*.py"):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Subscript):
                s = n.func.slice
                if isinstance(s, ast.Constant) and isinstance(s.value, str) and s.value.startswith("__pyths_batch_"):
                    hits.add(p.relative_to(root).as_posix())
    return hits


def check(root: Path) -> list[str]:
    bad = []
    if not _calls(root, "call_batch") <= INVOKERS:
        bad.append(f"call_batch called outside {sorted(INVOKERS)}: {sorted(_calls(root, 'call_batch') - INVOKERS)}")
    if not _calls(root, "read_batch_status") <= READERS:
        bad.append(f"read_batch_status called outside {sorted(READERS)}: "
                   f"{sorted(_calls(root, 'read_batch_status') - READERS)}")
    if _string_batch_calls(root):
        bad.append(f"a batch export invoked by name: {sorted(_string_batch_calls(root))}")
    return bad


def test_one_invoker_and_one_status_reader():
    assert _calls(PKG, "call_batch") == INVOKERS  # non-vacuous: both authorities exist
    assert _calls(PKG, "read_batch_status") == READERS
    assert check(PKG) == []


def test_control_a_planted_second_invoker_and_reader_are_red(tmp_path):
    root = tmp_path / "pythscribe"
    shutil.copytree(PKG, root, ignore=shutil.ignore_patterns("__pycache__", "_bin", "_runtime", "*.wasm", "*.js"))
    (root / "data" / "rogue.py").write_text(
        "def go(k, cols):\n    return k.call_batch('__pyths_batch_f', cols, [])\n\n"
        "def read(rec):\n    from ..runtime.status import read_batch_status\n    read_batch_status('f', 0, rec, None, 0)\n\n"
        "def by_name(ex, store):\n    return ex['__pyths_batch_f'](store, 8, 64)\n", encoding="utf-8")
    bad = check(root)
    assert len(bad) == 3, bad
