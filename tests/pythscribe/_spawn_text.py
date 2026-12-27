"""The text-mode child processes the shipped package starts, checked where every one is made: `subprocess.Popen`.

The package reads the output of `node`, the `pyths` compiler and `wasm-opt`, which write UTF-8. A text-mode spawn with
no `encoding` decodes with `locale.getencoding()` (CPython `Lib/subprocess.py`, `Popen.__init__`: `text_mode` and
`encoding is None` -> `_text_encoding()`), the ANSI code page on Windows outside UTF-8 mode. So every text-mode spawn
whose calling frame is in the `pythscribe` package must come from its one spawn helper, `pythscribe/_proc.py`, with
the UTF-8 codec. `install()` (called by `conftest.py`) wraps `subprocess.Popen.__init__`, the one place every spawn
passes through (`subprocess.run`, `check_output`, `call`, `os.popen` and a `Popen` subclass all construct a `Popen`):

* the CALLER is the first frame outside the standard library and this module;
* a text-mode spawn (`encoding`, `errors`, `text` or `universal_newlines` given, as `Popen.__init__` decides it) whose
  caller is a file of the `pythscribe` package and is not `_proc.py`, or whose `encoding` is not the UTF-8 codec,
  raises `SpawnTextError` before the child starts and is recorded; `conftest.py` turns a session with a record RED at
  its end, so a refusal swallowed by a broad `except` in the package still fails the run.

The check reads the spawn, not the source: an alias of `subprocess.run`, a helper function, a computed argument list
all pass through it. The suite runs in UTF-8 mode, where a bare site would read the right text, so this check (not
the decoded text) is what keeps a bare site out; `test_spawn_text.py` holds its paired controls and the witness run
in an interpreter with `-X utf8=0`.
"""
from __future__ import annotations

import codecs
import importlib.util
import inspect
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HELPER = "_proc.py"
_SELF = os.path.normcase(os.path.realpath(__file__))
_STDLIB = tuple(sorted({os.path.normcase(os.path.realpath(p)) + os.sep
                        for p in (sysconfig.get_paths()["stdlib"], sysconfig.get_paths()["platstdlib"]) if p}))

_ORIG_INIT = None
_SIG = None
_ROOTS: tuple | None = None
VIOLATIONS: list = []


class SpawnTextError(RuntimeError):
    """A text-mode spawn of the `pythscribe` package that does not go through `pythscribe/_proc.py` with UTF-8."""


def product_roots() -> tuple:
    """The directories of the `pythscribe` package this process imports: the checkout's, and the one the import
    system finds (an installed copy), each normalised for comparison."""
    global _ROOTS
    if _ROOTS is None:
        roots = {REPO / "pythscribe"}
        try:
            spec = importlib.util.find_spec("pythscribe")
        except (ImportError, ValueError):
            spec = None
        for loc in (spec.submodule_search_locations or []) if spec is not None else []:
            roots.add(Path(loc))
        _ROOTS = tuple(sorted(os.path.normcase(os.path.realpath(r)) + os.sep for r in roots))
    return _ROOTS


def _norm(filename: str) -> str:
    return os.path.normcase(os.path.realpath(filename))


def _is_stdlib(n: str) -> bool:
    """A file of the standard library: under its directory and not in a site-packages / dist-packages directory below
    it (a system Python keeps third-party packages there; their spawns are theirs, not the standard library's)."""
    for p in _STDLIB:
        if n.startswith(p):
            rest = n[len(p):].split(os.sep)
            return not any(part in ("site-packages", "dist-packages") for part in rest[:-1])
    return False


def caller_file(frame, roots: tuple | None = None) -> str | None:
    """The file of the first frame, from `frame` outwards, that is a file of the package, or else neither the standard
    library nor this module (a package installed in a site-packages directory under the standard library's own
    directory is still the package)."""
    roots = product_roots() if roots is None else roots
    f = frame
    while f is not None:
        fn = f.f_code.co_filename
        if not fn.startswith("<"):
            n = _norm(fn)
            if n.startswith(roots) or (n != _SELF and not _is_stdlib(n)):
                return n
        f = f.f_back
    return None


def is_utf8(encoding) -> bool:
    try:
        return codecs.lookup(encoding).name == "utf-8"
    except (LookupError, TypeError):
        return False


def verdict(text_mode, encoding, caller: str | None, roots: tuple | None = None) -> str | None:
    """None when the spawn is admitted; otherwise why it is refused."""
    if not text_mode or caller is None:
        return None
    roots = product_roots() if roots is None else roots
    root = next((r for r in roots if caller.startswith(r)), None)
    if root is None:
        return None
    rel = caller[len(root):].replace(os.sep, "/")
    if rel != HELPER:
        return (f"pythscribe/{rel} starts a text-mode child process itself: read a child's output as text only "
                f"through pythscribe/{HELPER} (run_text, UTF-8)")
    if not is_utf8(encoding):
        return f"pythscribe/{HELPER} starts a text-mode child process with encoding {encoding!r}, not UTF-8"
    return None


def _check(bound: inspect.BoundArguments, frame) -> None:
    a = bound.arguments
    text_mode = a.get("encoding") or a.get("errors") or a.get("text") or a.get("universal_newlines")
    why = verdict(text_mode, a.get("encoding"), caller_file(frame))
    if why is not None:
        VIOLATIONS.append(why)
        raise SpawnTextError(why)


def install() -> None:
    global _ORIG_INIT, _SIG
    if _ORIG_INIT is not None:
        return
    _ORIG_INIT = subprocess.Popen.__init__
    _SIG = inspect.signature(_ORIG_INIT)

    def __init__(self, *args, **kw):
        _check(_SIG.bind(self, *args, **kw), sys._getframe(1))
        return _ORIG_INIT(self, *args, **kw)

    __init__.__wrapped__ = _ORIG_INIT
    subprocess.Popen.__init__ = __init__


def violations() -> list:
    return list(VIOLATIONS)


def forget(why: str) -> None:
    """Drop ONE record (a paired control that planted the violation itself)."""
    VIOLATIONS.remove(why)
