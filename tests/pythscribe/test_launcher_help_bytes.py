"""`pyths --help` (`pythscribe._launcher._help`): the native help reaches the launcher's stdout / stderr as the binary's
own bytes, on every stream kind, with no decode step (rvwinbrow2 should-fix 1).

The native binary writes UTF-8 with `\\n` line ends. A launcher that decodes it and writes it back through the text
layer re-encodes it in the stream's encoding: outside UTF-8 mode on Windows that is the ANSI code page, so a file or a
pipe gets cp1252 instead of the binary's bytes, and a character outside cp1252 raises `UnicodeEncodeError`. The
witness runs the launcher in its own interpreter outside UTF-8 mode (`-X utf8=0`; on POSIX the C locale with coercion
off), with its stdout a file and a pipe, against a stand-in binary whose help holds characters inside and outside
cp1252, and against the real compiler. The paired control puts the decode / re-encode back (winbrow2's `_help`, through
`run_text`) and must give other bytes. On Windows the console arm reads the console's screen back: the console must
show the help's characters.
"""
from __future__ import annotations

import codecs
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import _utf8_mode
from conftest import REPO, gate

# U+2014 is in cp1252 (0x97); U+2192 and U+6F22 are not; U+201D's UTF-8 ends in 0x9D, a byte cp1252 leaves undefined
HELP = "PythScribe \u2014 caf\u00e9 \u2192 \u201dx\u201d \u6f22\nUsage: pyths [OPTIONS] <COMMAND>\n\nCommands:\n  compile\n"
CONSOLE_HELP = "PythScribe \u2014 caf\u00e9 \u2192 \u201dx\u201d\nUsage: pyths [OPTIONS] <COMMAND>\n"  # no double-width cell


def _writer(text: str, stream: str = "stdout", rc: int = 0) -> list[str]:
    """argv of the stand-in binary (this Python, the platform's launcher for Python): writes `text` as UTF-8 bytes."""
    return ["-c", f"import sys; sys.{stream}.buffer.write({text.encode('utf-8')!r}); sys.exit({rc})"]


CHILD = r'''
import json, locale, sys
from pathlib import Path
probe, tree, src = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, tree)
if src == "-":
    from pythscribe._launcher import _help
else:  # the planted launcher source, executed the way test_wheel_m1 executes it
    ns = {"__name__": "planted_launcher", "__file__": src}
    exec(compile(Path(src).read_text(encoding="utf-8"), src, "exec"), ns)
    _help = ns["_help"]
Path(probe).write_text(json.dumps({"utf8_mode": sys.flags.utf8_mode, "encoding": locale.getencoding(),
                                   "stdout": sys.stdout.encoding}), encoding="utf-8")
sys.exit(_help(Path(sys.argv[4]), sys.argv[5:]))
'''

# winbrow2's `_help`: the help decoded as UTF-8 and written back through the text layer (the stream's encoding)
DECODE_REENCODE = '''

def _help(binary, argv):
    from pythscribe._proc import run_text

    p = run_text([str(binary), *argv], capture_output=True, check=False)
    sys.stdout.write(p.stdout)
    sys.stderr.write(p.stderr)
    (sys.stdout if p.returncode == 0 else sys.stderr).write(LAUNCHER_HELP)
    sys.stdout.flush()
    sys.stderr.flush()
    return p.returncode
'''


def _non_utf8_env() -> dict:
    env = os.environ.copy()
    for k in ("PYTHONUTF8", "PYTHONIOENCODING", "LANG", "LC_CTYPE", "PYTHONLEGACYWINDOWSSTDIO"):
        env.pop(k, None)
    env.update(LC_ALL="C", PYTHONCOERCECLOCALE="0")
    return env


def _launcher_help_bytes() -> bytes:
    from pythscribe._launcher import LAUNCHER_HELP

    return LAUNCHER_HELP.encode("utf-8")


def run_help(tmp_path: Path, kind: str, binary: Path, argv: list[str], src: str = "-") -> tuple[int, bytes, bytes, dict]:
    """The launcher's `_help` in an interpreter outside UTF-8 mode, its stdout and stderr a file (`kind` "file") or a
    pipe ("pipe"). Returns (exit code, stdout bytes, stderr bytes, the child's own encoding facts)."""
    probe = tmp_path / f"probe_{kind}.json"
    cmd = [sys.executable, "-X", "utf8=0", "-c", CHILD, str(probe), str(REPO), src, str(binary), *argv]
    if kind == "pipe":
        r = subprocess.run(cmd, capture_output=True, env=_non_utf8_env(), timeout=120)
        out, err, rc = r.stdout, r.stderr, r.returncode
    else:
        fo, fe = tmp_path / f"out_{kind}.bin", tmp_path / f"err_{kind}.bin"
        with open(fo, "wb") as o, open(fe, "wb") as e:
            rc = subprocess.run(cmd, stdout=o, stderr=e, env=_non_utf8_env(), timeout=120).returncode
        out, err = fo.read_bytes(), fe.read_bytes()
    facts = json.loads(probe.read_text(encoding="utf-8"))
    # anti-vacuity: the launcher ran outside UTF-8 mode, its streams in a code page that is not UTF-8
    assert facts["utf8_mode"] == 0 and _utf8_mode.problem(0, facts["encoding"]) is not None, facts
    assert codecs.lookup(facts["stdout"]).name != "utf-8", facts
    return rc, out, err, facts


def _binary_bytes(binary: Path, argv: list[str]) -> tuple[int, bytes, bytes]:
    r = subprocess.run([str(binary), *argv], capture_output=True, timeout=120)
    return r.returncode, r.stdout, r.stderr


@pytest.mark.parametrize("kind", ["file", "pipe"])
def test_witness_help_on_stdout_is_the_binarys_bytes_outside_utf8_mode(tmp_path, kind):
    stand_in = Path(sys.executable)
    brc, bout, berr = _binary_bytes(stand_in, _writer(HELP))
    assert brc == 0 and bout == HELP.encode("utf-8") and berr == b""
    rc, out, err, _ = run_help(tmp_path, kind, stand_in, _writer(HELP))
    assert rc == 0, err[-2000:]
    assert out == bout + _launcher_help_bytes(), out[:400]
    assert err == b"", err[-2000:]


@pytest.mark.parametrize("kind", ["file", "pipe"])
def test_witness_usage_on_stderr_is_the_binarys_bytes_outside_utf8_mode(tmp_path, kind):
    """`pyths` with no arguments: the native usage goes to stderr with a non-zero exit, the launcher section after it."""
    stand_in = Path(sys.executable)
    argv = _writer(HELP, "stderr", 2)
    brc, bout, berr = _binary_bytes(stand_in, argv)
    assert brc == 2 and bout == b"" and berr == HELP.encode("utf-8")
    rc, out, err, _ = run_help(tmp_path, kind, stand_in, argv)
    assert rc == 2 and out == b"", (rc, out[:400])
    assert err == berr + _launcher_help_bytes(), err[:400]


@pytest.mark.parametrize("kind", ["file", "pipe"])
def test_witness_the_real_compiler_help_is_its_own_bytes_outside_utf8_mode(tmp_path, kind):
    from pythscribe.build import BuildError, find_pyths

    try:
        pyths = find_pyths()
    except BuildError as e:
        gate(False, f"the pyths compiler is required for the real-binary witness ({e})")
        raise
    brc, bout, _ = _binary_bytes(pyths, ["--help"])
    assert brc == 0 and b"Usage" in bout and bout.decode("utf-8"), bout[:200]
    rc, out, err, _ = run_help(tmp_path, kind, pyths, ["--help"])
    assert rc == 0, err[-2000:]
    assert out == bout + _launcher_help_bytes(), (out[:300], bout[:300])


@pytest.mark.parametrize("kind", ["file", "pipe"])
def test_control_the_decode_and_reencode_put_back_is_red(tmp_path, kind):
    """The paired control: the same witness against the launcher source with winbrow2's `_help` put back (decode as
    UTF-8, write through the text layer). Outside UTF-8 mode its bytes are not the binary's: the stream's code page
    cannot encode U+2192, the write raises and the help is cut."""
    import pythscribe._launcher as launcher

    planted = tmp_path / "launcher_planted.py"
    planted.write_text(Path(launcher.__file__).read_text(encoding="utf-8") + DECODE_REENCODE, encoding="utf-8")
    stand_in = Path(sys.executable)
    rc, out, err, _ = run_help(tmp_path, kind, stand_in, _writer(HELP), src=str(planted))
    assert out != HELP.encode("utf-8") + _launcher_help_bytes(), "the control did not catch the decode / re-encode"
    assert rc != 0 and b"UnicodeEncodeError" in err, (rc, err[-1500:])


CONSOLE_CHILD = r'''
import ctypes, json, sys
from ctypes import wintypes
from pathlib import Path
out_path, tree = sys.argv[1], sys.argv[2]
sys.path.insert(0, tree)
from pythscribe._launcher import _help
rc = _help(Path(sys.argv[3]), sys.argv[4:])
k = ctypes.WinDLL("kernel32", use_last_error=True)
class COORD(ctypes.Structure):
    _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]
class SMALL_RECT(ctypes.Structure):
    _fields_ = [("L", wintypes.SHORT), ("T", wintypes.SHORT), ("R", wintypes.SHORT), ("B", wintypes.SHORT)]
class CSBI(ctypes.Structure):
    _fields_ = [("size", COORD), ("cursor", COORD), ("attr", wintypes.WORD), ("window", SMALL_RECT), ("max", COORD)]
h = k.GetStdHandle(-11)
info = CSBI()
assert k.GetConsoleScreenBufferInfo(h, ctypes.byref(info))
w, rows = info.size.X, info.cursor.Y + 1
buf = ctypes.create_unicode_buffer(w * rows)
n = wintypes.DWORD()
assert k.ReadConsoleOutputCharacterW(h, buf, w * rows, COORD(0, 0), ctypes.byref(n))
text = buf.value[: n.value]
Path(out_path).write_text(json.dumps({"rc": rc, "utf8_mode": sys.flags.utf8_mode,
                                      "raw": type(sys.stdout.buffer.raw).__name__,
                                      "lines": [text[i:i + w].rstrip() for i in range(0, len(text), w)]}),
                          encoding="utf-8")
'''


@pytest.mark.skipif(os.name != "nt", reason="the Windows console screen buffer exists only on Windows")
def test_witness_the_windows_console_shows_the_help_characters(tmp_path):
    """Outside UTF-8 mode, a console stdout: the launcher's bytes go to the console's byte layer, which takes UTF-8;
    read back from the screen buffer, every character of the help is there (the base showed mojibake here)."""
    res = tmp_path / "console.json"
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE: a console of its own, not shown
    r = subprocess.run([sys.executable, "-X", "utf8=0", "-c", CONSOLE_CHILD, str(res), str(REPO), sys.executable,
                        *_writer(CONSOLE_HELP)], env=_non_utf8_env(), creationflags=subprocess.CREATE_NEW_CONSOLE,
                       startupinfo=si, timeout=120)
    assert r.returncode == 0 and res.is_file(), r.returncode
    got = json.loads(res.read_text(encoding="utf-8"))
    assert got["rc"] == 0 and got["utf8_mode"] == 0 and got["raw"] == "_WindowsConsoleIO", got
    want = CONSOLE_HELP.splitlines()
    assert got["lines"][: len(want)] == want, got["lines"][:4]
    assert "pythscribe launcher commands (Python; not part of the native `pyths` binary above):" in got["lines"], got
