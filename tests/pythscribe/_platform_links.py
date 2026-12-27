"""THE platform forms of two scratch-fixture steps, shared by every test that makes them: a directory link and a
venv's interpreter. Never a skip: a host that can make neither link form fails the test."""
from __future__ import annotations

import os
from pathlib import Path


def dir_link(link: Path, target: Path) -> None:
    """A directory link for a scratch fixture: a symlink, else (Windows without the symlink privilege, WinError 1314)
    a directory junction, which needs no privilege. Never a skip: a host that can make neither is a failure."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as e:
        if os.name != "nt":
            raise
        import _winapi
        try:
            _winapi.CreateJunction(str(target), str(link))
        except OSError as e2:
            raise AssertionError(f"neither a directory symlink ({e}) nor a junction ({e2}) can be made") from e2


def venv_python(venv: Path) -> Path:
    """The interpreter of a venv made by `python -m venv`: `Scripts/python.exe` on Windows, `bin/python` elsewhere."""
    return venv / "Scripts" / "python.exe" if os.name == "nt" else venv / "bin" / "python"
