"""Spine V-A1-1 (R-A1-2, R-A2-13, I-5): `import pythscribe` imports none of pandas / polars / numpy / pyarrow.

Two legs, as validation.md states them:
  * a subprocess runs `import pythscribe` and checks `sys.modules` for the four (the live import graph);
  * an AST scan of `pythscribe/**/*.py` finds no MODULE-LEVEL import of them (an import inside a function is the lazy
    form the engine uses; one in any other module-scope block -- `if`, `try`, `for`, `while`, `with`, `match`, a
    class body -- still runs at import and is flagged).
Paired control (the spec's): the same scan over a fixture tree with a planted module-level `import numpy` flags it,
and so do the `from numpy import ...`, the `if`-guarded and the `try`-guarded spellings; a function-local import in
the same fixture stays unflagged (the scan is not "flag everything"). r2 (B4): the loop / `while` / class-body /
`with` / `match` / nested spellings, and the Codex witness planted in a copy of the shipped package. Both controls are
registered in the M6 control registry.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PKG = REPO / "pythscribe"
HEAVY = ("pandas", "polars", "numpy", "pyarrow")


def _module_level_imports(tree: ast.Module) -> list[tuple[int, str]]:
    """Every import statement that executes when the module is imported: one in ANY statement block reached from the
    module body (`if` / `elif` / `else`, `for` / `while` incl. `else`, `try` / `except` / `else` / `finally` /
    `except*`, `with`, `match` cases, and class bodies, which run at import), at any nesting depth. Only a `def` body
    (a function or a method) is not executed at import, so it is the one block not entered: the lazy form.
    (D1 r2, B4: the r1 scanner entered `if` / `try` / `with` only, so `for _ in (0,): import pandas` hid.)"""
    out: list[tuple[int, str]] = []

    def visit(node):
        for n in ast.iter_child_nodes(node):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue  # executed only when called (decorators / defaults hold expressions, never an import)
            if isinstance(n, ast.Import):
                out.extend((n.lineno, a.name) for a in n.names)
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                out.append((n.lineno, n.module))
            visit(n)

    visit(tree)
    return out


def heavy_module_level_imports(root: Path) -> list[str]:
    hits = []
    for p in sorted(root.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for line, name in _module_level_imports(tree):
            if name.split(".")[0] in HEAVY:
                hits.append(f"{p.relative_to(root).as_posix()}:{line}: {name}")
    return hits


def test_v_a1_1_import_pythscribe_loads_no_heavy_module():
    env = {k: v for k, v in os.environ.items() if k != "PYTHONSTARTUP"}
    code = ("import sys, pythscribe, pythscribe.data; "
            f"print(sorted(m for m in {HEAVY!r} if m in sys.modules))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=str(REPO),
                       timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]", f"`import pythscribe` pulled in {r.stdout.strip()}"


def test_v_a1_1_no_module_level_heavy_import_in_the_package():
    assert PKG.is_dir()
    assert heavy_module_level_imports(PKG) == []


def test_control_a_planted_module_level_import_is_flagged(tmp_path):
    """The V-A1-1 paired control: the scan over a fixture tree with planted imports must flag each of them."""
    root = tmp_path / "pkg"
    (root / "sub").mkdir(parents=True)
    (root / "__init__.py").write_text("import json\n\ndef lazy():\n    import numpy\n    return numpy\n")
    (root / "planted.py").write_text("import numpy\n")
    (root / "sub" / "from_form.py").write_text("from pandas import Series\n")
    (root / "sub" / "guarded.py").write_text("import sys\nif sys:\n    import polars as pl\n")
    (root / "sub" / "tried.py").write_text("try:\n    import pyarrow.compute\nexcept ImportError:\n    pass\n")
    (root / "sub" / "clean.py").write_text("class C:\n    def m(self):\n        import pandas\n"
                                          "    async def a(self):\n        import numpy\n"
                                          "f = lambda: __import__('polars')\n")
    # r2 (B4): every other module-scope statement block executes at import too
    (root / "sub" / "looped.py").write_text("for _ in (0,):\n    import pandas\n")
    (root / "sub" / "looped_else.py").write_text("for _ in ():\n    pass\nelse:\n    import numpy\n")
    (root / "sub" / "whiled.py").write_text("while True:\n    from polars import col\n    break\n")
    (root / "sub" / "classed.py").write_text("class K:\n    import pyarrow\n    def m(self):\n        import numpy\n")
    (root / "sub" / "withed.py").write_text("import contextlib\nwith contextlib.nullcontext():\n    import numpy.linalg\n")
    (root / "sub" / "matched.py").write_text("match 1:\n    case 1:\n        import pandas\n")
    (root / "sub" / "nested.py").write_text("import sys\nif sys:\n    for _ in (0,):\n        try:\n            pass\n"
                                           "        finally:\n            class Q:\n                import polars\n")
    assert heavy_module_level_imports(root) == [
        "planted.py:1: numpy",
        "sub/classed.py:2: pyarrow",
        "sub/from_form.py:1: pandas",
        "sub/guarded.py:3: polars",
        "sub/looped.py:2: pandas",
        "sub/looped_else.py:4: numpy",
        "sub/matched.py:3: pandas",
        "sub/nested.py:8: polars",
        "sub/tried.py:2: pyarrow.compute",
        "sub/whiled.py:2: polars",
        "sub/withed.py:3: numpy.linalg",
    ]


def test_control_a_loop_import_planted_in_the_real_package_is_flagged(tmp_path):
    """The Codex r1 witness (B4), on a copy of the SHIPPED package: `for _ in (0,): import pandas` appended to
    `pythscribe/ffi/__init__.py` is invisible to the live leg (nothing imports `pythscribe.ffi` at `import pythscribe`)
    and must be flagged by the scan; the unplanted copy stays clean (the premise)."""
    import shutil

    pkg = tmp_path / "pythscribe"
    shutil.copytree(PKG, pkg, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.wasm", "*.so", "*.pyd"))
    assert heavy_module_level_imports(pkg) == []
    target = pkg / "ffi" / "__init__.py"
    assert target.is_file()
    n = len(target.read_text(encoding="utf-8").splitlines())
    with target.open("a", encoding="utf-8") as fh:
        fh.write("\nfor _ in (0,):\n    import pandas\n")
    assert heavy_module_level_imports(pkg) == [f"ffi/__init__.py:{n + 3}: pandas"]
