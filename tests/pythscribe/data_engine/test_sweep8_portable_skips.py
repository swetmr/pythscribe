"""The data-engine sweep's tests skip a platform-only test WITHOUT touching a platform-only name first: a POSIX-only
`os` / `signal` / `select` attribute or module (`os.uname`, `os.fork`, `fcntl`, ...) is used only in a test that a
`skipif` decorator guards, or after the test's own `if <guard>: pytest.skip(...)`, whose condition reads it only
through `hasattr` (on Windows `os.uname` does not exist: calling it to decide the skip raises `AttributeError`). The
decision is `sys.platform` / `os.name` / `hasattr`, which exist on every platform (`Python/sysmodule.c`)."""
from __future__ import annotations

import ast
import glob
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = sorted({*glob.glob(os.path.join(HERE, "test_636_*.py")), *glob.glob(os.path.join(HERE, "test_638_*.py")),
                *glob.glob(os.path.join(HERE, "test_d1repro_*.py")), *glob.glob(os.path.join(HERE, "test_remote_*.py")),
                *glob.glob(os.path.join(HERE, "d1repro", "*.py")), os.path.join(HERE, "_sealed_patch.py"),
                os.path.abspath(__file__)})
# names that CPython defines only on POSIX builds ("Availability: Unix" in the library reference)
POSIX_ONLY = {
    "os": {"uname", "fork", "forkpty", "getuid", "geteuid", "getgid", "getegid", "getpgid", "setpgid", "setsid",
           "killpg", "sysconf", "pathconf", "statvfs", "getloadavg", "WNOHANG", "O_NONBLOCK", "O_CLOEXEC",
           "register_at_fork", "sched_getaffinity", "mkfifo", "pipe2", "wait3", "wait4", "chown", "lchown", "fchown",
           "chroot", "nice", "getgroups", "setuid", "setgid", "openpty", "ttyname", "O_EVTONLY"},
    "signal": {"SIGKILL", "SIGALRM", "SIGHUP", "SIGUSR1", "SIGUSR2", "SIGCHLD", "alarm", "setitimer", "pthread_kill"},
    "select": {"poll", "epoll", "kqueue", "kevent"},
}
POSIX_MODULES = {"fcntl", "pwd", "grp", "resource", "termios", "posix"}


def _posix_uses(node, under_hasattr=False):
    """(line, name) of every POSIX-only attribute read in `node`, except as a `hasattr(...)` argument."""
    out = []
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "hasattr":
        return out
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if node.attr in POSIX_ONLY.get(node.value.id, ()) or node.value.id in POSIX_MODULES:
            out.append((node.lineno, f"{node.value.id}.{node.attr}"))
    for ch in ast.iter_child_nodes(node):
        out += _posix_uses(ch)
    return out


def _is_skip(stmt) -> bool:
    if not isinstance(stmt, ast.If):
        return False
    for s in stmt.body:
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call):
            f = s.value.func
            if isinstance(f, ast.Attribute) and f.attr == "skip":
                return True
    return False


def _decorator_guards(fn) -> bool:
    for d in fn.decorator_list:
        if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ("skipif",):
            return True
    return False


def violations(source: str, name: str) -> list:
    tree = ast.parse(source)
    out = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or not fn.name.startswith("test_"):
            continue
        for d in fn.decorator_list:  # (a decorator's own condition is evaluated at import, on every platform)
            out += [f"{name}:{ln} {n} in a decorator of {fn.name}" for ln, n in _posix_uses(d)]
        if _decorator_guards(fn):
            continue
        guarded = False
        for stmt in fn.body:
            if _is_skip(stmt):
                out += [f"{name}:{ln} {n} decides the skip of {fn.name}" for ln, n in _posix_uses(stmt.test)]
                guarded = True
                continue
            if not guarded:
                out += [f"{name}:{ln} {n} before the skip of {fn.name}" for ln, n in _posix_uses(stmt)
                        if not _is_skip(stmt)]
    return out


@pytest.mark.parametrize("path", FILES, ids=[os.path.relpath(p, HERE) for p in FILES])
def test_sweep8_platform_checks_are_portable(path):
    with open(path, encoding="utf-8") as fh:
        bad = violations(fh.read(), os.path.relpath(path, HERE))
    if bad:
        pytest.fail(f"RED[portable_skips]: {bad}", pytrace=False)


def test_sweep8_portable_scan_sees_each_form():
    """The scan (anti-vacuity): an `os.uname()` deciding a skip, a fork before the skip, and a POSIX module are found;
    a `hasattr` guard, a `sys.platform` guard and a `skipif`-decorated test are not."""
    src = (
        "import os, sys, pytest, fcntl\n"
        "def test_a():\n    if not os.uname().sysname == 'Linux':\n        pytest.skip('x')\n    os.fork()\n"
        "def test_b():\n    os.fork()\n    if not hasattr(os, 'fork'):\n        pytest.skip('x')\n"
        "def test_c():\n    fcntl.flock(0, 0)\n"
        "def test_ok1():\n    if not hasattr(os, 'fork') or not sys.platform.startswith('linux'):\n"
        "        pytest.skip('x')\n    os.fork()\n"
        "@pytest.mark.skipif(not hasattr(os, 'fork'), reason='fork')\ndef test_ok2():\n    os.fork()\n")
    got = violations(src, "probe")
    want = ["probe:3 os.uname decides the skip of test_a", "probe:7 os.fork before the skip of test_b",
            "probe:11 fcntl.flock before the skip of test_c"]
    if got != want:
        pytest.fail(f"RED[portable_scan]: {got}", pytrace=False)
