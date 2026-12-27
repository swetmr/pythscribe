"""The ONE command authority for every process the Lean-leg checks start (`e11_lean.py`, `test_e11_lean.py`): the
built `lake` exe targets, the elan / lean tools, and Python programs. A check and its controls build their commands
here, so they start a program the same way on every host.

  * a native executable carries the platform's suffix: a `lake` `lean_exe` target is `<name>.exe` on Windows and
    `<name>` elsewhere (`built_exe`); a PATH / elan-home tool likewise (`tool`);
  * a Python program is started by the running interpreter, `[sys.executable, script, ...]` (`python_cmd`), never as
    `argv[0]`: Windows' `CreateProcess` starts PE images only and does not read a `#!` line;
  * `Cmd` refuses an argv the target platform cannot start (`startable`), so a wrong command fails where it is built,
    not as a missing-prerequisite failure downstream.

Every function takes the target `platform` (default `sys.platform`) so the Windows command line is built and checked
on any host (`test_lean_commands.py`).
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePath, PureWindowsPath

REPO = Path(__file__).resolve().parents[2]
VERIF = REPO / "verification"
BUILD_BIN = VERIF / ".lake" / "build" / "bin"


def is_windows(platform: str | None = None) -> bool:
    return (platform or sys.platform) == "win32"


def exe_name(stem: str, platform: str | None = None) -> str:
    """The file name of the native executable `stem` on `platform`."""
    return stem + (".exe" if is_windows(platform) else "")


def startable(argv: tuple[str, ...] | list[str], platform: str | None = None) -> str | None:
    """Why `platform` cannot start `argv` directly (None = it can). Windows starts a PE image only: argv[0] must be
    an `.exe`. Elsewhere argv[0] must not be a Windows image name, nor a `.py` file (a Python program is started by
    the interpreter)."""
    if not argv or not argv[0]:
        return "an empty command"
    name = (PureWindowsPath if is_windows(platform) else PurePath)(argv[0]).name.lower()
    if is_windows(platform):
        return None if name.endswith(".exe") else f"{argv[0]!r} is not an .exe: Windows cannot start it directly"
    if name.endswith(".exe"):
        return f"{argv[0]!r} is a Windows image name on {platform or sys.platform}"
    if name.endswith(".py"):
        return f"{argv[0]!r} is a Python script: start it with the interpreter (python_cmd)"
    return None


@dataclass(frozen=True)
class Cmd:
    """An argv prefix for `platform`; `cmd(*args)` is the full argv."""
    argv: tuple[str, ...]
    platform: str = sys.platform

    def __post_init__(self):
        why = startable(self.argv, self.platform)
        if why:
            raise ValueError(f"command authority: {why}")

    def __call__(self, *args: str) -> list[str]:
        return [*self.argv, *map(str, args)]

    def line(self, *args: str) -> str:
        """The command line the platform's process start sees (Windows: `subprocess.list2cmdline`, the MS C
        runtime quoting `CreateProcess` passes on)."""
        argv = self(*args)
        return subprocess.list2cmdline(argv) if is_windows(self.platform) else shlex.join(argv)


def native(path: str | os.PathLike, platform: str | None = None) -> Cmd:
    return Cmd((str(path),), platform or sys.platform)


def built_exe(stem: str, platform: str | None = None, bin_dir: PurePath = BUILD_BIN) -> Path:
    """A `lake` exe target of verification/ (`lake build` writes `.lake/build/bin/<exe_name>`)."""
    return bin_dir / exe_name(stem, platform)


def python_cmd(script: str | os.PathLike, platform: str | None = None, interpreter: str | None = None) -> Cmd:
    """A Python program, started by the running interpreter (or the given one)."""
    return Cmd((interpreter or sys.executable, str(script)), platform or sys.platform)


def tool(name: str, platform: str | None = None, path: str | None = None, home: Path | None = None) -> str | None:
    """A tool on PATH (shutil.which applies PATHEXT on Windows), else elan's home bin (`~/.elan/bin`)."""
    found = shutil.which(name, path=path)
    if found:
        return found
    exe = (home or Path.home()) / ".elan" / "bin" / exe_name(name, platform)
    return str(exe) if exe.is_file() else None
