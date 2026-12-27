"""The PYTHSCRIBE_* / PYTHS_* environment names, checked at the environment boundary against ONE committed list.

`gate_env_allowlist.txt` (beside this file) is the list: every family name the tests, the pip package, the gate
script, CI, the compiler and the runtime use. It is the single source of the read gate, the stripping and the
child check below, and of the static gate (`test_gate_env_names.py`). The FAMILY is every `PYTHSCRIBE_*` and
`PYTHS_*` name; a family name not on the list is OFF-LIST.

A NAME is compared as the host compares it (`host_name`): Windows environment names are case-insensitive
(`Lib/os.py:_create_environ_mapping`, `nt` branch: `encodekey` upper-cases, and a child's environment block is
looked up case-insensitively), so under nt semantics `pythscribe_pyths_x` IS `PYTHSCRIBE_PYTHS_X`; POSIX names are
case-sensitive, so there it is a different variable (not in the family).

The environment reaches test code through one object, `os.environ` (`os.getenv` and `from os import environ` read
the same object). A read can also go through a COPY of it, and a plain `dict` cannot check a read (CPython's
`dict.get` / `dict.__getitem__` / `in` call no Python code for a str key: `Objects/dictobject.c:_Py_dict_lookup`).
So every copy is either a checked copy or refused:

* `os.environ.copy()`, `os.environ | m`, `m | os.environ` return a `CheckedEnv` (a dict whose reads and writes are
  checked the same way), and so do the same operations on a `CheckedEnv`;
* a plain bulk copy of `os.environ` made by test code (`dict(os.environ)`, `{**os.environ}`, `dict(**os.environ)`,
  `d.update(os.environ)`) raises `GateEnvCopyError`: CPython builds each of them
  by calling the source's `keys()` (`Objects/dictobject.c:dict_merge` -> `PyMapping_Keys`), where the copy is
  refused when the calling frame is test code (`tests/pythscribe/`).

The VALUE of an off-list name never reaches test code: `install()` removes every off-list family name from the
process environment before any test module is collected (`os.environ.__delitem__` -> `unsetenv`, so the C
environment a child process inherits loses it too). A copy of any depth (`dict(os.environ.copy())`,
`{**os.environ.copy()}`, `dict(os.environ.items())`, a grandchild's environment) is made from an environment that no
longer holds it. The removed names are reported (`removed()`, the pytest header). The checked surfaces keep
raising: `os.environ` / `CheckedEnv` reads and writes, `os.putenv`, and a child started with an explicit
environment holding an off-list name (`subprocess.Popen._execute_child`, `os.execve` and the `os.exec*e` /
`os.exec*pe` functions that call it, `os.spawnve` / `os.spawnvpe` and the `os.spawn*e` functions that call them,
`os.posix_spawn` / `os.posix_spawnp`), or two names the host would merge into one. `leaks()` lists any off-list
name back in the process environment (asserted at session start and finish). `conftest.py` installs the check
for the whole pip suite.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GATE = REPO / "scripts" / "pip_suite_gate.sh"
ALLOWLIST = Path(__file__).resolve().with_name("gate_env_allowlist.txt")
TEST_TREE = str(Path(__file__).resolve().parent) + os.sep
FAMILY_PREFIXES = ("PYTHSCRIBE_", "PYTHS_")
LIST_ENTRY = re.compile(r"^(?:PYTHSCRIBE|PYTHS)_[A-Z0-9_]+$")
# the compiler-binary names the gate script passes to pytest (C7 B16: the list's `PYTHSCRIBE_PYTHS*` entries)
EXPORT = re.compile(r"(?:^|\s)(?:export\s+)?(PYTHSCRIBE_PYTHS[A-Z0-9_]*)=", re.M)
IS_NT = os.name == "nt"


class GateEnvNameError(RuntimeError):
    """An off-list `PYTHSCRIBE_*` / `PYTHS_*` name was used through the environment. Not a `KeyError`, so
    `os.environ.get` / `in` cannot swallow it."""


class GateEnvCopyError(RuntimeError):
    """Test code made a plain (unchecked) copy of the environment."""


def gate_exports(text: str | None = None) -> frozenset:
    """The `PYTHSCRIBE_PYTHS*` names `scripts/pip_suite_gate.sh` exports (checked against the list's entries)."""
    if text is None:
        text = GATE.read_text(encoding="utf-8")
    names = frozenset(EXPORT.findall(text))
    if not names:
        raise GateEnvNameError(f"{GATE} exports no PYTHSCRIBE_PYTHS* name")
    return names


def allowlist(text: str | None = None) -> frozenset:
    """The committed list (`gate_env_allowlist.txt`): one family name per line, `#` comments. An empty list, or an
    entry that is not an upper-case family name, is an error (a malformed entry would admit nothing)."""
    if text is None:
        text = ALLOWLIST.read_text(encoding="utf-8")
    names = []
    for line in text.splitlines():
        n = line.split("#", 1)[0].strip()
        if not n:
            continue
        if not LIST_ENTRY.match(n):
            raise GateEnvNameError(f"{ALLOWLIST.name}: {n!r} is not an upper-case PYTHSCRIBE_* / PYTHS_* name")
        names.append(n)
    if not names:
        raise GateEnvNameError(f"{ALLOWLIST} lists no name: the allow-list is empty")
    return frozenset(names)


def host_name(key, nt: bool | None = None):
    """The name the host's environment gives `key` (`Lib/os.py:_create_environ_mapping`): upper-cased under nt
    semantics, unchanged under POSIX. A bytes key (`os.environb`, a bytes `env` mapping) is decoded first."""
    if isinstance(key, bytes):
        key = os.fsdecode(key)
    if not isinstance(key, str):
        return None
    if IS_NT if nt is None else nt:
        return key.upper()
    return key


def in_family(name) -> bool:
    return isinstance(name, str) and name.startswith(FAMILY_PREFIXES)


def admitted(key, nt: bool | None = None) -> bool:
    """Whether the environment may hold `key`: it is not a family name (as the host names it), or it is listed."""
    n = host_name(key, nt)
    return not in_family(n) or n in _ALLOWED


_ALLOWED: frozenset = frozenset()
_SELF = os.path.realpath(__file__)
_IN_TREE: dict = {}


def _check(key, nt: bool | None = None) -> None:
    if not admitted(key, nt):
        n = host_name(key, nt)
        named = f"`{key}`" if n == key else f"`{key}` (the host's name: `{n}`)"
        raise GateEnvNameError(
            f"{named} is used through the environment, but it is not on tests/pythscribe/{ALLOWLIST.name}")


def _caller_is_test_code(depth: int) -> bool:
    """Whether the Python frame `depth` levels above the caller of this function is test code (not this module)."""
    f = sys._getframe(depth + 1)
    fn = f.f_code.co_filename
    hit = _IN_TREE.get(fn)
    if hit is None:
        real = os.path.realpath(fn)
        hit = _IN_TREE[fn] = real.startswith(TEST_TREE) and real != _SELF
    return hit


def _refuse_plain_copy(what: str) -> None:
    raise GateEnvCopyError(
        f"a plain copy of {what} cannot check the names read from it: use `os.environ.copy()` or "
        "`os.environ | {...}` (a checked copy) instead of `dict(..)`, `{**..}` or `.update(..)`")


class CheckedEnv(dict):
    """A copy of the environment whose reads and writes are checked like `os.environ`'s."""

    def __getitem__(self, key):
        _check(key)
        return super().__getitem__(key)

    def get(self, key, default=None):
        _check(key)
        return super().get(key, default)

    def __contains__(self, key):
        _check(key)
        return super().__contains__(key)

    def __setitem__(self, key, value):
        _check(key)
        super().__setitem__(key, value)

    def __delitem__(self, key):
        _check(key)
        super().__delitem__(key)

    def pop(self, key, *default):
        _check(key)
        return super().pop(key, *default)

    def setdefault(self, key, default=None):
        _check(key)
        return super().setdefault(key, default)

    def __init__(self, *args, **kw):
        super().__init__()
        self.update(*args, **kw)

    def update(self, *args, **kw):
        """`dict.update` with every key checked. The input is read ONCE, by CPython's own algorithm
        (`Objects/dictobject.c:dict_update_arg`: an exact dict or an object with `keys` -> `PyDict_Merge`, anything
        else -> `PyDict_MergeFromSeq2`; then the keyword arguments, `dict_update_common`), into a snapshot whose
        keys are checked before it is applied: an iterator or generator is consumed once. On an error while
        reading the input, the pairs CPython would already have merged are checked and applied, then the error
        is re-raised (CPython leaves them in place)."""
        if len(args) > 1:
            raise TypeError(f"update expected at most 1 argument, got {len(args)}")
        snap: dict = {}
        err = None
        try:
            if args:
                dict.update(snap, args[0])
            if kw:
                dict.update(snap, kw)
        except BaseException as e:  # noqa: BLE001 - re-raised below, after the partial merge
            err = e
        for k in snap:
            _check(k)
        dict.update(self, snap)
        if err is not None:
            raise err.with_traceback(err.__traceback__)

    def copy(self):
        return CheckedEnv(self._items())

    def _items(self):
        return dict.items(self)

    def __or__(self, other):
        if not isinstance(other, (dict, os._Environ)):  # type: ignore[attr-defined]
            return NotImplemented
        r = self.copy()
        r.update(other)
        return r

    def __ror__(self, other):
        if not isinstance(other, (dict, os._Environ)):  # type: ignore[attr-defined]
            return NotImplemented
        r = CheckedEnv()
        r.update(other)
        dict.update(r, self._items())
        return r

    def __ior__(self, other):
        self.update(other)
        return self

    def __reduce__(self):
        return (CheckedEnv, (dict(self._items()),))


class _CheckedEnviron(os._Environ):  # type: ignore[name-defined]
    def __getitem__(self, key):
        _check(key)
        return super().__getitem__(key)

    def __setitem__(self, key, value):
        _check(key)
        super().__setitem__(key, value)

    def __delitem__(self, key):
        _check(key)
        super().__delitem__(key)

    def setdefault(self, key, value):
        _check(key)
        return super().setdefault(key, value)

    def _present(self):
        return [(self.decodekey(k), self.decodevalue(v)) for k, v in self._data.items()]

    def copy(self):
        return CheckedEnv(self._present())

    def __or__(self, other):
        if not isinstance(other, (dict, os._Environ)):  # type: ignore[attr-defined]
            return NotImplemented
        r = self.copy()
        r.update(other)
        return r

    def __ror__(self, other):
        if not isinstance(other, (dict, os._Environ)):  # type: ignore[attr-defined]
            return NotImplemented
        r = CheckedEnv()
        r.update(other)
        dict.update(r, self._present())
        return r

    def keys(self):
        if _caller_is_test_code(1):
            _refuse_plain_copy("os.environ")
        return super().keys()


_REMOVED: list = []
_ORIG_EXECUTE_CHILD = None
_ORIG_PUTENV = None


def _off_list(key, nt: bool | None = None) -> bool:
    return not admitted(key, nt)


def _view() -> list:
    """The process environment as `os.environ` holds it: (name, value) pairs, no hook run."""
    e = os.environ
    return [(e.decodekey(k), e.decodevalue(v)) for k, v in dict.items(e._data)]


def leaks() -> list:
    """The off-list family names present in the process environment (empty once `install` has run, unless a write
    bypassed every hook)."""
    return sorted(k for k, _ in _view() if _off_list(k))


def removed() -> list:
    """The off-list names `install` removed from the process environment (reported in the pytest header)."""
    return list(_REMOVED)


def check_child_env(env, nt: bool | None = None):
    """The environment a child process is started with: `None` (inherit) becomes the stripped process environment,
    so a value written below `os.environ` (a C-level `putenv`) is not inherited either; an explicit mapping holding
    an off-list name (as the host names it), or two keys the host merges into one name, raises."""
    if env is None:
        return dict(_view())
    seen: dict = {}
    for k in list(env):
        n = host_name(k, nt)
        if not admitted(k, nt):
            named = f"`{k}`" if n == k else f"`{k}` (the host's name: `{n}`)"
            raise GateEnvNameError(
                f"a child process is started with {named} in its environment, but it is not on "
                f"tests/pythscribe/{ALLOWLIST.name}")
        if n in seen and in_family(n):
            raise GateEnvNameError(
                f"a child process is started with both `{seen[n]}` and `{k}`, one name `{n}` to the host: which "
                f"value it keeps is the host's choice")
        seen[n] = k
    return env


def _strip() -> None:
    for k in leaks():
        _REMOVED.append(k)
        os._Environ.__delitem__(os.environ, k)  # type: ignore[attr-defined]  # unsetenv + the view


_ORIG_OS: dict = {}


def _hook_os_spawns() -> None:
    """`os.execve` (which `os.execle`, `os.execlpe` and `os.execvpe` reach through the module global `execve`,
    `Lib/os.py:_execvpe`), `os.spawnve` / `os.spawnvpe` (`os.spawnle` / `os.spawnlpe` call them; on POSIX they fork
    and `execve` in the child, where a refusal could not reach the parent, so they are checked before the fork),
    `os.posix_spawn` / `os.posix_spawnp`: the `env` argument is checked like a `subprocess` one."""
    def wrap(name, env_at):
        orig = getattr(os, name, None)
        if orig is None or name in _ORIG_OS:
            return
        _ORIG_OS[name] = orig

        def hooked(*args, **kw):
            env = kw["env"] if "env" in kw else (args[env_at] if len(args) > env_at else None)
            if env is not None:
                check_child_env(env)
            return orig(*args, **kw)

        hooked.__name__ = name
        setattr(os, name, hooked)

    wrap("execve", 2)          # execve(path, argv, env)
    wrap("spawnve", 3)         # spawnve(mode, file, args, env)
    wrap("spawnvpe", 3)        # spawnvpe(mode, file, args, env)
    wrap("posix_spawn", 2)     # posix_spawn(path, argv, env, ...)
    wrap("posix_spawnp", 2)    # posix_spawnp(path, argv, env, ...)


def _hook_spawn() -> None:
    global _ORIG_EXECUTE_CHILD, _ORIG_PUTENV
    import inspect
    import subprocess

    if _ORIG_EXECUTE_CHILD is None:
        _ORIG_EXECUTE_CHILD = subprocess.Popen._execute_child
        sig = inspect.signature(_ORIG_EXECUTE_CHILD)

        def _execute_child(*args, **kw):
            b = sig.bind(*args, **kw)
            b.arguments["env"] = check_child_env(b.arguments["env"])
            return _ORIG_EXECUTE_CHILD(*b.args, **b.kwargs)

        subprocess.Popen._execute_child = _execute_child
    if _ORIG_PUTENV is None:
        _ORIG_PUTENV = os.putenv

        def putenv(key, value):
            _check(key)
            return _ORIG_PUTENV(key, value)

        os.putenv = putenv
    _hook_os_spawns()


def install(allowed: frozenset | None = None) -> None:
    """Make `os.environ` (the one object every reader shares) the checking mapping, remove every off-list family
    name from the process environment (before any test code runs: `conftest.py` calls this at import), and
    check the environment of every child process."""
    global _ALLOWED
    _ALLOWED = allowlist() if allowed is None else frozenset(allowed)
    if type(os.environ) is not _CheckedEnviron:
        os.environ.__class__ = _CheckedEnviron
    _strip()
    _hook_spawn()


def allowed() -> frozenset:
    return _ALLOWED
