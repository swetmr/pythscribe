"""The command authority (`lean_commands.py`) builds a command each platform can start, for the real check and its
controls alike. The Windows command line is BUILT here on any host (`platform="win32"`) and checked: the gate exe
carries `.exe`, a Python program is started by the interpreter. Needs no Lean.

The review's two Windows witnesses (round 2) are replayed against the round-2 spellings (RED) and the authority
(GREEN), and planted mutant authorities (the suffix dropped; a script as `argv[0]`) must each be caught by the SAME
check (`check_windows_commands`), so the check is not vacuous.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path, PureWindowsPath

import pytest

import e11_lean as LN
import lean_commands as LC

WIN_PY = r"C:\Program Files\Python314\python.exe"
WIN_BIN = PureWindowsPath(r"C:\src\pythscribe\verification\.lake\build\bin")


def windows_commands(authority=LC) -> dict[str, list[str]]:
    """The two commands the V-L3 check and its bypass control start, as the authority builds them for Windows."""
    gate = authority.native(authority.built_exe("axiomgate", "win32", WIN_BIN), "win32")
    stub = authority.python_cmd(r"C:\tmp\e11\axiomgate_stub.py", "win32", interpreter=WIN_PY)
    return {"gate": gate("JsWasmMirror"), "stub": stub("C2TypeRepr"),
            "gate_line": gate.line("JsWasmMirror"), "stub_line": stub.line("C2TypeRepr")}


def check_windows_commands(cmds: dict[str, list[str]]) -> None:
    gate, stub = cmds["gate"], cmds["stub"]
    assert PureWindowsPath(gate[0]).name == "axiomgate.exe", f"the gate exe without its Windows suffix: {gate}"
    assert gate[1:] == ["JsWasmMirror"], gate
    assert stub[0] == WIN_PY and PureWindowsPath(stub[1]).suffix == ".py" and stub[2:] == ["C2TypeRepr"], \
        f"a Python program not started by the interpreter: {stub}"
    for argv in (gate, stub):
        assert LC.startable(argv, "win32") is None, LC.startable(argv, "win32")
    # the exact line CreateProcess receives (MS C runtime quoting): the spaced interpreter path is one quoted word
    assert cmds["stub_line"] == f'"{WIN_PY}" C:\\tmp\\e11\\axiomgate_stub.py C2TypeRepr', cmds["stub_line"]
    assert cmds["gate_line"] == subprocess.list2cmdline(gate) and cmds["gate_line"].endswith("axiomgate.exe JsWasmMirror")


def test_the_windows_command_lines_carry_the_suffix_and_the_interpreter():
    cmds = windows_commands()
    check_windows_commands(cmds)
    print(f"[e11ctl3] win32 gate: {cmds['gate_line']}")
    print(f"[e11ctl3] win32 stub: {cmds['stub_line']}")


def test_the_posix_command_lines_are_unchanged():
    gate = LC.native(LC.built_exe("axiomgate", "linux", Path("/src/verification/.lake/build/bin")), "linux")
    assert Path(gate("X")[0]).name == "axiomgate"
    stub = LC.python_cmd("/tmp/s.py", "linux", interpreter="/usr/bin/python3")
    assert stub("X") == ["/usr/bin/python3", "/tmp/s.py", "X"]


def _raw_cmd(argv: tuple[str, ...], platform: str) -> LC.Cmd:
    """A Cmd built WITHOUT the authority's refusal (as a hand-built argv would be)."""
    c = object.__new__(LC.Cmd)
    object.__setattr__(c, "argv", argv)
    object.__setattr__(c, "platform", platform)
    return c


class _NoSuffix:  # mutant authority 1: the round-2 spelling (`.../bin/axiomgate` on every host)
    python_cmd = staticmethod(LC.python_cmd)

    @staticmethod
    def built_exe(stem, platform=None, bin_dir=LC.BUILD_BIN):
        return bin_dir / stem

    @staticmethod
    def native(path, platform=None):
        return _raw_cmd((str(path),), platform)


class _ScriptAsArgv0:  # mutant authority 2: the round-2 stub (the script run directly, shebang relied on)
    built_exe = staticmethod(LC.built_exe)
    native = staticmethod(LC.native)

    @staticmethod
    def python_cmd(script, platform=None, interpreter=None):
        return _raw_cmd((str(script),), platform)


@pytest.mark.parametrize("mutant", [_NoSuffix, _ScriptAsArgv0], ids=["suffix_dropped", "script_as_argv0"])
def test_control_a_mutant_authority_is_red(mutant):
    with pytest.raises(AssertionError):
        check_windows_commands(windows_commands(mutant))


def test_the_authority_refuses_an_unstartable_command():
    for argv, plat in [(("C:/x/axiomgate",), "win32"), (("C:/x/stub.py",), "win32"), (("/x/stub.py",), "linux"),
                       (("/x/axiomgate.exe",), "linux"), ((), "linux")]:
        with pytest.raises(ValueError, match="command authority"):
            LC.Cmd(argv, plat)


def test_review_witness_1_a_windows_build_has_only_axiomgate_exe(tmp_path):
    """Witness 1: the Windows build dir holds `axiomgate.exe` only. The round-2 lookup (`bin/axiomgate`) misses it,
    so every Lean node failed its prerequisite check; the authority finds it."""
    (tmp_path / "axiomgate.exe").write_bytes(b"MZ")
    round2 = tmp_path / "axiomgate"
    assert not round2.exists()  # RED under round 2
    found = LC.built_exe("axiomgate", "win32", tmp_path)
    assert found.is_file() and found.name == "axiomgate.exe"  # GREEN through the authority


def test_review_witness_2_the_bypass_stub_is_started_by_the_interpreter(tmp_path):
    """Witness 2: round 2 started the bypass stub as `argv[0]` (a `#!` script), which Windows cannot start; the
    authority starts it as `[interpreter, stub]`, and here it is actually run that way on this host."""
    assert LC.startable((str(tmp_path / "axiomgate"),), "win32") is not None  # the round-2 argv: RED on Windows
    stub = tmp_path / "axiomgate_stub.py"
    stub.write_text("import sys\nprint('ran', sys.argv[1:])\n", encoding="utf-8")
    cmd = LC.python_cmd(stub)
    assert cmd.argv[0] == sys.executable
    r = subprocess.run(cmd("C2TypeRepr"), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ran ['C2TypeRepr']", (r.returncode, r.stdout, r.stderr)


def test_e11_lean_starts_every_process_through_the_authority():
    """`e11_lean` names the gate through the authority (no hand-built path), on this host's platform."""
    assert LN.gate_exe() == LC.built_exe("axiomgate")
    assert LN.gate_exe().name == LC.exe_name("axiomgate")
