#!/usr/bin/env python
"""Build the Gradio `wasm_function` component INTO THIS TREE ONLY.

`gradio cc build` writes its bundle into `templates/component/` next to the `gradio_wasmfunction` package
that `@gradio/preview`'s examine step imports. On a machine where that package is installed in editable
mode from a DIFFERENT checkout (e.g. the main clone, while an agent works in a worktree), the build silently
overwrites the other checkout's committed bundle. That happened twice on 2026-09-24. This wrapper:

- probes, under ONE absolute interpreter and without the caller's cwd on `sys.path` (examine.py runs as a
  script, so its cwd is never importable), where `gradio_wasmfunction` resolves;
- refuses (exit 2) unless that is this tree's component;
- runs `gradio cc build` with `--python-path <the same interpreter>`, so gradio's examine step and its
  `python -m build` step use the interpreter that was probed. Without `--python-path`, gradio picks
  `python3`/`python` from PATH, which may import a different checkout.

Usage:  python scripts/gradio_component_build.py [--python PY]
Fix a refusal by building with an interpreter whose `gradio_wasmfunction` is installed editable from THIS
tree (e.g. the tree's `.pipgate-venv-<tree>` created by `scripts/pip_suite_gate.sh`), or run
`<py> -m pip install -e pythscribe/gradio/wasm_function` from this tree first.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "pythscribe" / "gradio" / "wasm_function"

# The caller's cwd must NOT be importable (examine.py runs as a script and never sees it). `python -c`
# puts '' at sys.path[0]; the probe removes it itself (works on 3.10), and `-P` is added on 3.11+.
_PROBE = (
    "import sys\n"
    "if sys.path and sys.path[0] == '': del sys.path[0]\n"
    "import importlib.util as u, pathlib as p; s = u.find_spec('gradio_wasmfunction'); "
    "print(p.Path(s.origin).resolve().parents[2] if s and s.origin else '')"
)


def resolve_python(python: str) -> Path:
    """An absolute interpreter path, WITHOUT following symlinks: a POSIX venv's bin/python is a symlink to the
    base interpreter, and resolving it would silently run outside the venv. Absolute because the build runs
    with cwd=COMPONENT."""
    found = shutil.which(python) or python
    path = Path(os.path.abspath(found))
    if not path.is_file():
        raise SystemExit(f"interpreter not found: {python}")
    return path


def installed_component_root(python: Path, env: dict[str, str] | None = None) -> Path | None:
    """The component directory `gradio_wasmfunction` resolves to under `python`, or None if not importable."""
    ver = subprocess.run(
        [str(python), "-c", "import sys; print(sys.version_info >= (3, 11))"],
        capture_output=True, text=True, check=True, env=env,
    ).stdout.strip()
    flags = ["-P"] if ver == "True" else []
    out = subprocess.run(
        [str(python), *flags, "-c", _PROBE], capture_output=True, text=True, check=True, env=env,
    ).stdout.strip()
    return Path(out) if out else None


def foreign_install_error(found: Path | None, component: Path = COMPONENT) -> str | None:
    """None when building here is safe; otherwise the refusal message."""
    if found is None or found.resolve() == component.resolve():
        return None
    return (
        f"refusing to build: `gradio_wasmfunction` is importable from {found}, not from this tree "
        f"({component}). `gradio cc build` would write the bundle into that other checkout. Use an "
        f"interpreter whose gradio_wasmfunction is installed editable from this tree (e.g. this tree's "
        f".pipgate-venv), or run `<py> -m pip install -e {component}` first."
    )


def build_argv(python: Path) -> list[str]:
    return [str(python), "-m", "gradio", "cc", "build", "--no-generate-docs", "--python-path", str(python)]


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--python", default=sys.executable, help="interpreter that probes AND builds")
    args = ap.parse_args(argv)
    python = resolve_python(args.python)
    err = foreign_install_error(installed_component_root(python, env=env))
    if err:
        print(err, file=sys.stderr)
        return 2
    return subprocess.run(build_argv(python), cwd=COMPONENT, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
