"""Paired controls of the env-name check at the sink (`_gate_env.py`, installed by `conftest.py`).

* GREEN: the gate's names read through every form (constant, concatenation, `os.getenv`, `in`, `.get`).
* (c) planted off-list reads: a name built at run time, `os.getenv`, `in`, `.get`, `.pop`, `monkeypatch.setenv`
  of a `PYTHSCRIBE_PYTHS*` name the gate does not export: each raises.
* (b) one name dropped from the committed list: its read raises; an empty list is itself an error.
* The check is installed for the whole suite (the `os.environ` object is the checking class), from the committed
  list `gate_env_allowlist.txt` (sweep14e: the whole PYTHSCRIBE_* / PYTHS_* family, not only PYTHSCRIBE_PYTHS*).
* Host name semantics (sweep14e): under Windows semantics a lower-case / mixed-case spelling of an off-list name IS
  that name (`Lib/os.py:_create_environ_mapping`, nt `encodekey` upper-cases) and is refused at every surface; under
  POSIX it is another variable and passes.
"""
from __future__ import annotations

import os
import sys

import pytest

import _gate_env
from _gate_env import GateEnvNameError

STALE = "_".join(["PYTHSCRIBE", "PYTHS", "FAULTS"])  # built at run time: no source spelling for a scan to see
# off-list names of both families (sweep14e), built at run time too
OFFS = ("_".join(["PYTHSCRIBE", "REVIEW", "OFFLIST"]), "_".join(["PYTHS", "REVIEW", "OFFLIST"]))


def test_gate_env_sink_is_installed_for_the_suite():
    assert type(os.environ).__name__ == "_CheckedEnviron"
    assert _gate_env.allowed() == _gate_env.allowlist()
    assert {n for n in _gate_env.allowed() if n.startswith("PYTHSCRIBE_PYTHS")} == _gate_env.gate_exports()
    assert {"PYTHSCRIBE_PYTHS", "PYTHSCRIBE_PYTHS_TEST_FAULTS", "PYTHS_BIN"} <= _gate_env.allowed()
    assert not set(OFFS) & _gate_env.allowed()


def test_gate_env_sink_exported_names_read_in_every_form():
    name = "PYTHSCRIBE_" + "PYTHS"
    os.environ.get(name)
    os.getenv(name)
    _ = name in os.environ
    os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS", "")
    os.environ.get("PATH")  # other families are not checked


@pytest.mark.parametrize("name", (STALE,) + OFFS, ids=["pythscribe-pyths", "pythscribe", "pyths"])
@pytest.mark.parametrize("form", ["get", "getenv", "in", "getitem", "pop", "setdefault"])
def test_gate_env_sink_planted_off_list_read_is_red(form, name):
    with pytest.raises(GateEnvNameError, match=name):
        {
            "get": lambda: os.environ.get(name),
            "getenv": lambda: os.getenv(name, ""),
            "in": lambda: name in os.environ,
            "getitem": lambda: os.environ[name],
            "pop": lambda: os.environ.pop(name, None),
            "setdefault": lambda: os.environ.setdefault(name, "x"),
        }[form]()


def test_gate_env_sink_planted_off_list_write_is_red(monkeypatch):
    with pytest.raises(GateEnvNameError, match=STALE):
        monkeypatch.setenv(STALE, "1")


def _keep_env(name):
    """Save an on-list name's value, so a control that drops it from the list (which also removes it from the
    environment) can put it back."""
    saved = dict.get(os.environ._data, os.environ.encodekey(name))
    def restore():
        if saved is not None:
            dict.__setitem__(os.environ._data, os.environ.encodekey(name), saved)
            _gate_env._ORIG_PUTENV(os.environ.encodekey(name), saved)
    return restore


def test_gate_env_sink_dropped_list_entry_is_red():
    full = _gate_env.allowed()
    restore = _keep_env("PYTHSCRIBE_PYTHS_TEST_FAULTS")
    try:
        os.environ["PYTHSCRIBE_PYTHS_TEST_FAULTS"] = "x"
        _gate_env.install(full - {"PYTHSCRIBE_PYTHS_TEST_FAULTS"})
        assert "PYTHSCRIBE_PYTHS_TEST_FAULTS" in _gate_env.removed()  # dropped from the list -> stripped
        with pytest.raises(GateEnvNameError, match="PYTHSCRIBE_PYTHS_TEST_FAULTS"):
            os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS")
    finally:
        _gate_env.install(full)
        restore()
    os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS")
    with pytest.raises(GateEnvNameError):
        _gate_env.gate_exports("echo no exports here\n")
    with pytest.raises(GateEnvNameError):
        _gate_env.allowlist("# nothing listed\n")


# ---- copies of the environment (Codex r1 B4): a read through any copy is checked, or the copy is refused ----

from _gate_env import CheckedEnv, GateEnvCopyError  # noqa: E402


@pytest.mark.parametrize("form", ["copy", "or", "ror", "copy_of_copy", "or_of_copy"])
def test_gate_env_sink_read_through_a_checked_copy_is_red(form):
    """Codex witness 1: `os.environ.copy().get(<computed off-list name>, "wrong-binary")` raises at the read."""
    env = {
        "copy": lambda: os.environ.copy(),
        "or": lambda: os.environ | {"X_SWEEP14B": "1"},
        "ror": lambda: {"X_SWEEP14B": "1"} | os.environ,
        "copy_of_copy": lambda: os.environ.copy().copy(),
        "or_of_copy": lambda: os.environ.copy() | {"X_SWEEP14B": "1"},
    }[form]()
    assert isinstance(env, CheckedEnv)
    with pytest.raises(GateEnvNameError, match=STALE):
        env.get(STALE, "wrong-binary")
    with pytest.raises(GateEnvNameError, match=STALE):
        _ = STALE in env
    with pytest.raises(GateEnvNameError, match=STALE):
        env[STALE] = "1"
    # the exported names and other families read normally from the copy
    env.get("PYTHSCRIBE_PYTHS")
    env.get("PATH")
    assert env.get("X_SWEEP14B", "1") == "1"


@pytest.mark.parametrize("form", ["dict", "dict_kw", "display", "display_more", "update", "kwargs",
                                  "environ_alias"])
def test_gate_env_sink_plain_copy_is_refused(form):
    """Codex witness 2: `dict(os.environ).get(<computed off-list name>, ..)` raises (at the copy: a plain dict
    cannot check the later read), and so does every other plain bulk copy test code can write."""
    with pytest.raises(GateEnvCopyError):
        {
            "dict": lambda: dict(os.environ).get(STALE, "wrong-binary"),
            "dict_kw": lambda: dict(os.environ, X_SWEEP14B="1"),
            "display": lambda: {**os.environ},
            "display_more": lambda: {**os.environ, "X_SWEEP14B": "1"},
            "update": lambda: {}.update(os.environ),
            "environ_alias": lambda: dict(__import__("os").environ),
            "kwargs": lambda: (lambda **kw: kw)(**os.environ),
        }[form]()


def test_gate_env_sink_checked_copy_feeds_a_child_process():
    """A checked copy is what the suite passes to children: subprocess reads it (items), pickling keeps its type."""
    import pickle
    import subprocess
    env = os.environ | {"X_SWEEP14B": "ok"}
    r = subprocess.run([sys.executable, "-c", "import os; print(os.environ['X_SWEEP14B'])"], env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "ok"
    assert type(pickle.loads(pickle.dumps(env))) is CheckedEnv


def test_gate_env_sink_dropped_list_entry_is_red_through_a_copy():
    full = _gate_env.allowed()
    restore = _keep_env("PYTHSCRIBE_PYTHS_TEST_FAULTS")
    try:
        _gate_env.install(full - {"PYTHSCRIBE_PYTHS_TEST_FAULTS"})
        with pytest.raises(GateEnvNameError, match="PYTHSCRIBE_PYTHS_TEST_FAULTS"):
            os.environ.copy().get("PYTHSCRIBE_PYTHS_TEST_FAULTS")
    finally:
        _gate_env.install(full)
        restore()


# ---- the value never reaches test code: off-list names are removed before tests run ----

import json  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

HERE = Path(__file__).resolve().parent

# The child installs the gate as conftest.py does, then reads the off-list name through every plain copy form
# (`dict(..copy())`, `{**..copy()}`, `dict(..items())`), a copy of a copy, `items()` iteration and a grandchild
# process. `nostrip` is the mutant: the removal switched off.
CHILD = r"""
import json, os, subprocess, sys
sys.path.insert(0, sys.argv[1])
import _gate_env
if sys.argv[2] == "nostrip":
    _gate_env._strip = lambda: None
_gate_env.install()
def read(f):
    try:
        return f()
    except Exception as e:
        return "raised " + type(e).__name__
def reads(k):
    return {
        "dict_copy": read(lambda: dict(os.environ.copy()).get(k, "default")),
        "display_copy": read(lambda: {**os.environ.copy()}.get(k, "default")),
        "dict_items": read(lambda: dict(os.environ.items()).get(k, "default")),
        "copy_of_copy": read(lambda: dict(dict(os.environ.copy())).get(k, "default")),
        "items_iter": read(lambda: ([v for n, v in os.environ.items() if n == k] or ["default"])[0]),
        "grandchild": read(lambda: subprocess.run(
            [sys.executable, "-c", "import os; print(os.environ.get('" + k + "', 'default'))"],
            capture_output=True, text=True).stdout.strip()),
    }
out = {k: reads(k) for k in json.loads(sys.argv[3])}
out["removed"] = _gate_env.removed()
out["leaks"] = _gate_env.leaks()
print(json.dumps(out))
"""


SEEDED = sorted((STALE,) + OFFS)


def _run_child(mode):
    env = dict(_gate_env._view())
    for k in SEEDED:
        env[k] = "ambient-wrong"
    # started with the off-list name on purpose: bypass this process's spawn check (it would refuse the env)
    orig = subprocess.Popen._execute_child
    subprocess.Popen._execute_child = _gate_env._ORIG_EXECUTE_CHILD
    try:
        r = subprocess.run([sys.executable, "-c", CHILD, str(HERE), mode, json.dumps(SEEDED)], env=env,
                           capture_output=True, text=True, timeout=120)
    finally:
        subprocess.Popen._execute_child = orig
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


READS = ["dict_copy", "display_copy", "dict_items", "copy_of_copy", "items_iter", "grandchild"]


def test_gate_env_sink_copies_of_any_depth_find_nothing():
    """`dict(os.environ.copy())`, `{**os.environ.copy()}`, `dict(os.environ.items())` (and a copy of a
    copy, `items()`, a grandchild) read the off-list name: none sees the ambient value; the removal is reported."""
    out = _run_child("strip")
    for k in SEEDED:                                    # every off-list name, of both families
        assert out[k] == {r: "default" for r in READS}, (k, out)
    assert out["removed"] == SEEDED and out["leaks"] == [], out


def test_gate_env_sink_copies_find_the_value_without_the_removal():
    """The removal switched off (mutant): the same reads return the ambient value, so the row above is not vacuous."""
    out = _run_child("nostrip")
    # with the value left in the environment, no read finds nothing: each copy form raises at the name (the
    # checked copy refuses to hold it) or, in a grandchild, sees the ambient value
    for k in SEEDED:
        assert all(out[k][r] != "default" for r in READS), (k, out)
        assert out[k]["grandchild"] == "ambient-wrong", (k, out)
    assert out["removed"] == [] and out["leaks"] == SEEDED, out


def test_gate_env_sink_readded_name_is_red():
    """Control: an off-list name put back into the stripped environment below every hook is reported by `leaks()`
    (the session-end guard), and a child started without an explicit env does not inherit a C-level `putenv`."""
    ek = os.environ.encodekey(STALE)
    assert _gate_env.leaks() == []
    dict.__setitem__(os.environ._data, ek, os.environ.encodevalue("x"))
    try:
        assert _gate_env.leaks() == [STALE]
    finally:
        dict.__delitem__(os.environ._data, ek)
    assert _gate_env.leaks() == []
    _gate_env._ORIG_PUTENV(ek, os.environ.encodevalue("c-level"))
    try:
        r = subprocess.run([sys.executable, "-c", f"import os; print(os.environ.get({STALE!r}, 'default'))"],
                           capture_output=True, text=True, timeout=60)
        assert r.stdout.strip() == "default", r
    finally:
        os.unsetenv(ek)


@pytest.mark.parametrize("form", ["putenv", "child_env", "child_env_checked"])
def test_gate_env_sink_planted_off_list_write_below_the_mapping_is_red(form):
    with pytest.raises(GateEnvNameError, match=STALE):
        {
            "putenv": lambda: os.putenv(STALE, "1"),
            "child_env": lambda: subprocess.run([sys.executable, "-c", "pass"], env={STALE: "1", "PATH": "/"}),
            "child_env_checked": lambda: subprocess.run(
                [sys.executable, "-c", "pass"], env=dict.__or__(dict(os.environ.copy()), {STALE: "1"})),
        }[form]()


# ---- `CheckedEnv.update` / `|=` / the constructor read their input ONCE, as `dict` does ----

class _Mapping:
    def __init__(self, d):
        self._d = dict(d)

    def keys(self):
        return list(self._d)

    def __getitem__(self, k):
        return self._d[k]


class _KeysOnly(_Mapping):
    """`keys()` and `__getitem__` only: CPython's `dict_update_arg` takes the mapping path on the `keys` attribute."""


class _DictSub(dict):
    pass


P = "PYTHSCRIBE_PYTHS"

SHAPES = {
    "dict": lambda pairs: dict(pairs),
    "dict_sub": lambda pairs: _DictSub(pairs),
    "mapping": lambda pairs: _Mapping(pairs),
    "keys_only": lambda pairs: _KeysOnly(pairs),
    "list": lambda pairs: list(pairs),
    "tuple": lambda pairs: tuple(pairs),
    "iterator": lambda pairs: iter(list(pairs)),
    "generator": lambda pairs: (p for p in list(pairs)),
    "str_pairs": lambda pairs: [k[0] + v[0] for k, v in pairs],  # length-2 strings are pairs
}

INPUTS = {
    "existing": [(P, "head-binary")],
    "new": [("X_GATE_ENV_ROW", "1")],
    "duplicate": [(P, "a"), ("X_GATE_ENV_ROW", "1"), (P, "b")],
    "empty": [],
}


def _apply(target, op, arg, kw):
    if op == "update":
        if arg is None:
            target.update(**kw)
        else:
            target.update(arg, **kw)
        return target
    if op == "ior":
        target |= arg
        return target
    raise AssertionError(op)


def _rows():
    for shape in SHAPES:
        for name, pairs in INPUTS.items():
            for op in ("update", "ior", "ctor"):
                for with_kw in (False, True):
                    if op == "ior" and with_kw:
                        continue
                    yield shape, name, op, with_kw


def _outcome(fn):
    try:
        v = fn()
        return ("ok", list(dict.items(v)))
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e).__name__, str(e))


@pytest.mark.parametrize("shape,name,op,with_kw", list(_rows()))
def test_gate_env_sink_checked_update_matches_dict(shape, name, op, with_kw):
    base = [(P, "main-binary"), ("PATH", "/bin")]
    kw = {"X_KW": "k"} if with_kw else {}

    def run(cls):
        arg = SHAPES[shape](INPUTS[name])
        if op == "ctor":
            return _outcome(lambda: cls(arg, **kw))
        t = cls(base)
        return _outcome(lambda: _apply(t, op, arg, kw))

    assert run(CheckedEnv) == run(dict)


@pytest.mark.parametrize("bad", ["three_tuple", "non_iterable_elem", "non_iterable_arg", "two_args", "str_elem"])
@pytest.mark.parametrize("op", ["update", "ior"])
def test_gate_env_sink_checked_update_error_rows_match_dict(bad, op):
    """Error path: CPython merges the pairs before a bad element and leaves them; the message is CPython's."""
    def run(cls):
        t = cls([(P, "main-binary")])
        arg = {
            "three_tuple": lambda: iter([("X_A", "1"), ("X_B", "2", "3"), ("X_C", "4")]),
            "non_iterable_elem": lambda: iter([("X_A", "1"), 5]),
            "non_iterable_arg": lambda: 5,
            "two_args": lambda: None,
            "str_elem": lambda: ["ab", "abc"],
        }[bad]()
        try:
            if bad == "two_args":
                if op == "ior":
                    return ("skip",)
                t.update({}, {})
            elif op == "update":
                t.update(arg)
            else:
                t |= arg
            return ("ok", list(dict.items(t)))
        except Exception as e:  # noqa: BLE001
            return ("raise", type(e).__name__, str(e), list(dict.items(t)))

    assert run(CheckedEnv) == run(dict)


def test_gate_env_sink_checked_update_still_checks_every_key():
    """The materialized snapshot is checked: an off-list key in any input shape raises and applies nothing."""
    for shape in SHAPES:
        if shape == "str_pairs":
            continue
        t = CheckedEnv([(P, "main-binary")])
        with pytest.raises(GateEnvNameError, match=STALE):
            t.update(SHAPES[shape]([("X_OK", "1"), (STALE, "x")]))
        assert dict(dict.items(t)) == {P: "main-binary"}, shape
    with pytest.raises(GateEnvNameError, match=STALE):
        CheckedEnv(iter([(STALE, "x")]))
    with pytest.raises(GateEnvNameError, match=STALE):
        CheckedEnv().update(**{STALE: "x"})


def test_gate_env_sink_update_takes_an_iterator():
    """An iterator input of `update` / `|=` takes effect, as with a plain dict."""
    for env in (dict(os.environ.copy()), os.environ.copy()):
        env[P] = "main-binary"
        env.update(iter([(P, "head-binary")]))
        assert env[P] == "head-binary"
        env |= iter([(P, "head2")])
        assert env[P] == "head2"


# ---- host name semantics (sweep14e): Windows names are case-insensitive ----

LOWER = "_".join(["pythscribe", "review", "offlist"])      # off-list, lower-case
MIXED = "_".join(["Pyths", "Review", "Offlist"])           # off-list, mixed-case
LISTED_LOWER = "_".join(["pythscribe", "pyths"])            # the listed PYTHSCRIBE_PYTHS, lower-case
CASES = {"lower": LOWER, "mixed": MIXED}


@pytest.mark.parametrize("case", CASES)
def test_gate_env_sink_case_folded_name_on_windows_semantics_is_red(case):
    name = CASES[case]
    assert _gate_env.host_name(name, nt=True) in OFFS
    assert not _gate_env.admitted(name, nt=True)
    with pytest.raises(GateEnvNameError, match=name):
        _gate_env._check(name, nt=True)
    with pytest.raises(GateEnvNameError, match=name):
        _gate_env.check_child_env({name: "1", "PATH": "/"}, nt=True)
    with pytest.raises(GateEnvNameError, match=name):
        _gate_env.check_child_env({name.encode(): b"1"}, nt=True)          # a bytes env mapping
    # the listed name spelled lower-case IS the listed name on Windows
    _gate_env._check(LISTED_LOWER, nt=True)
    _gate_env.check_child_env({LISTED_LOWER: "1"}, nt=True)


@pytest.mark.parametrize("case", CASES)
def test_gate_env_sink_case_folded_name_on_posix_semantics_passes(case):
    """On POSIX the spelling is another variable, outside the family: admitted, and a child given it does not see
    the upper-case name."""
    name = CASES[case]
    assert _gate_env.host_name(name, nt=False) == name and _gate_env.admitted(name, nt=False)
    _gate_env._check(name, nt=False)
    assert _gate_env.check_child_env({name: "1"}, nt=False) == {name: "1"}
    if os.name != "nt":
        up = name.upper()
        r = subprocess.run([sys.executable, "-c", f"import os; print(os.environ.get({name!r}), {up!r} in os.environ)"],
                           env=os.environ | {name: "v"}, capture_output=True, text=True, timeout=60)
        assert r.stdout.split() == ["v", "False"], r


def test_gate_env_sink_two_spellings_of_one_windows_name_are_red():
    """Two keys the host merges into one name: which value the child keeps is the host's choice, so refused."""
    with pytest.raises(GateEnvNameError, match="one name"):
        _gate_env.check_child_env({"PYTHSCRIBE_PYTHS": "a", LISTED_LOWER: "b"}, nt=True)
    _gate_env.check_child_env({"PYTHSCRIBE_PYTHS": "a", LISTED_LOWER: "b"}, nt=False)   # two variables on POSIX


def _spawn_forms(name):
    """Every child-start surface, given an environment holding `name`. Each is refused BEFORE any child starts. The
    executable does not exist: were a check missing (a mutant), the call fails with its own OSError (or a 127 exit
    status) instead of starting a child, and `os.execve` cannot replace the test process."""
    env = {name: "1", "PATH": os.environ.get("PATH", "")}
    exe = os.path.join(os.path.dirname(sys.executable), "no-such-gate-env-probe")
    return {
        "subprocess": lambda: subprocess.run([exe, "-c", "pass"], env=env, timeout=60),
        "execve": lambda: os.execve(exe, [exe, "-c", "pass"], env),
        "execvpe": lambda: os.execvpe(exe, [exe, "-c", "pass"], env),
        "execle": lambda: os.execle(exe, exe, "-c", "pass", env),
        "spawnve": lambda: os.spawnve(os.P_WAIT, exe, [exe, "-c", "pass"], env),
        "spawnle": lambda: os.spawnle(os.P_WAIT, exe, exe, "-c", "pass", env),
        "posix_spawn": lambda: os.posix_spawn(exe, [exe, "-c", "pass"], env),
        "posix_spawnp": lambda: os.posix_spawnp(exe, [exe, "-c", "pass"], env),
        "env_kw": lambda: os.execve(exe, [exe, "-c", "pass"], env=env),        # `env` by keyword
        "spawnve_kw": lambda: os.spawnve(os.P_WAIT, exe, [exe, "-c", "pass"], env=env),
    }


SPAWN_FORMS = list(_spawn_forms("X"))


@pytest.mark.parametrize("form", SPAWN_FORMS)
@pytest.mark.parametrize("name", [STALE, *OFFS, LOWER, MIXED],
                         ids=["pythscribe-pyths", "pythscribe", "pyths", "lower", "mixed"])
def test_gate_env_sink_child_start_with_off_list_name_is_red(monkeypatch, form, name):
    """`subprocess`, `os.execve` / `execvpe` / `execle`, `os.spawnve` / `spawnle`, `os.posix_spawn[p]`: an
    environment holding an off-list name is refused before the child starts (lower / mixed case under Windows
    semantics)."""
    fn = _spawn_forms(name).get(form)
    if form.startswith("posix_spawn") and not hasattr(os, "posix_spawn"):
        pytest.skip("no os.posix_spawn on this host")
    if name in (LOWER, MIXED):
        monkeypatch.setattr(_gate_env, "IS_NT", True)
    with pytest.raises(GateEnvNameError, match=name):
        fn()


def test_gate_env_sink_case_folded_os_environ_read_on_windows_semantics_is_red(monkeypatch):
    monkeypatch.setattr(_gate_env, "IS_NT", True)
    for name in (LOWER, MIXED):
        with pytest.raises(GateEnvNameError, match=name):
            os.environ.get(name)
        with pytest.raises(GateEnvNameError, match=name):
            os.putenv(name, "1")
        with pytest.raises(GateEnvNameError, match=name):
            os.environ.copy()[name] = "1"
    os.environ.get(LISTED_LOWER)


def test_gate_env_sink_control_no_host_normalization_admits_the_lower_case_child(monkeypatch):
    """Mutant: names compared as spelled (the r4 sink). The lower-case off-list child key is admitted: rows RED."""
    monkeypatch.setattr(_gate_env, "host_name", lambda key, nt=None: key)
    assert _gate_env.check_child_env({LOWER: "1"}, nt=True) == {LOWER: "1"}
    _gate_env._check(MIXED, nt=True)


def test_gate_env_sink_control_unhooked_os_spawn_admits_the_off_list_child(monkeypatch):
    """Mutant: `os.posix_spawn` without the hook (the r4 sink) starts the child with the off-list name. (`os.spawnve`
    unhooked is still refused, inside the forked child, by the hooked module-global `execve` that
    `Lib/os.py:_spawnvef` calls: exit 127, invisible to the parent -- why the hook checks before the fork.)"""
    if not hasattr(os, "posix_spawn"):
        pytest.skip("no os.posix_spawn on this host")
    monkeypatch.setattr(os, "posix_spawn", _gate_env._ORIG_OS["posix_spawn"])
    env = {OFFS[1]: "leaked", "PATH": os.environ.get("PATH", "")}
    code = f"import os, sys; sys.exit(0 if os.environ.get({OFFS[1]!r}) == 'leaked' else 3)"
    pid = os.posix_spawn(sys.executable, [sys.executable, "-c", code], env)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
    if os.name == "nt":
        return
    monkeypatch.setattr(os, "spawnve", _gate_env._ORIG_OS["spawnve"])
    assert os.spawnve(os.P_WAIT, sys.executable, [sys.executable, "-c", code], env) == 127


def _host_argv(argv, nt=None):
    """`argv` as `os.spawn*` / `os.exec*` must be given it on this host. On Windows the child receives ONE command
    line: the C runtime joins the elements with spaces WITHOUT quoting and the child splits the line again, so each
    element is quoted with `subprocess.list2cmdline` (what `subprocess` itself does); POSIX passes the array."""
    if os.name == "nt" if nt is None else nt:
        return [subprocess.list2cmdline([a]) for a in argv]
    return list(argv)


def _split_windows_command_line(line):
    """The Microsoft C runtime's split of a command line into argv (the rules `subprocess.list2cmdline` documents:
    blanks separate arguments outside double quotes; 2n backslashes before a quote give n backslashes and the quote
    toggles quoting; 2n+1 backslashes before a quote give n backslashes and a literal quote; other backslashes are
    literal; `""` inside quotes is a literal quote)."""
    args, cur, have, quoted, i = [], [], False, False, 0
    while i < len(line):
        c = line[i]
        if c == "\\":
            j = i
            while j < len(line) and line[j] == "\\":
                j += 1
            n = j - i
            if j < len(line) and line[j] == '"':
                cur.append("\\" * (n // 2))
                if n % 2:
                    cur.append('"')
                    i = j + 1
                else:
                    i = j
                have = True
                continue
            cur.append("\\" * n)
            have, i = True, j
            continue
        if c == '"':
            if quoted and i + 1 < len(line) and line[i + 1] == '"':
                cur.append('"')
                i += 2
                continue
            quoted, have, i = not quoted, True, i + 1
            continue
        if c in " \t" and not quoted:
            if have:
                args.append("".join(cur))
            cur, have, i = [], False, i + 1
            continue
        cur.append(c)
        have, i = True, i + 1
    if have:
        args.append("".join(cur))
    return args


_LISTED_CHILD = "import os, sys; sys.exit(0 if os.environ.get('PYTHSCRIBE_PYTHS') == 'listed' else 3)"


def test_gate_env_sink_spawn_argv_survives_the_windows_command_line():
    """The quoting `_host_argv` applies on nt gives the child its argv back under the Windows split, for an
    interpreter path with spaces and the positive control's program; the unquoted join (the r5 row as written)
    splits the program at every blank: its child would run `python -c import`."""
    for exe in (sys.executable, r"C:\Program Files\Python314\python.exe", r"C:\a b\x\\"):
        argv = [exe, "-c", _LISTED_CHILD]
        line = " ".join(_host_argv(argv, nt=True))
        assert _split_windows_command_line(line) == argv, line
        assert line == subprocess.list2cmdline(argv)
    edge = ["", 'say "hi"', "tab\there", "back\\slash", "end\\", '\\"', "a b\\\\"]
    assert _split_windows_command_line(" ".join(_host_argv(edge, nt=True))) == edge
    unquoted = _split_windows_command_line(" ".join(_host_argv([r"C:\py\python.exe", "-c", _LISTED_CHILD], nt=False)))
    assert unquoted[:4] == [r"C:\py\python.exe", "-c", "import", "os,"], unquoted
    assert _host_argv(["a b"], nt=False) == ["a b"]
    assert _split_windows_command_line('"a""b c" d') == ['a"b c', "d"]   # `""` inside quotes: a literal quote


def test_gate_env_sink_spawn_row_under_an_emulated_windows_command_line():
    """Codex r5 F3, live on this host: `nt_spawnve` stands in for `nt.spawnve` (the C runtime joins argv with
    blanks, unquoted, and the child splits the line by the Microsoft rules), then really starts the child. The r5
    row's unquoted argv gives the child `-c import` (SyntaxError, exit 1); `_host_argv` gives it its program back
    (exit 0). The environment goes through the gate's own check, as the hooked `os.spawnve` does."""
    real = _gate_env._ORIG_OS.get("spawnve")
    if real is None or os.name == "nt":
        pytest.skip("the emulation runs on POSIX; on Windows the positive row runs the real nt.spawnve")

    def nt_spawnve(mode, path, argv, env, /):
        _gate_env.check_child_env(env)
        return real(mode, path, _split_windows_command_line(" ".join(argv)), env)

    env = {"PYTHSCRIBE_PYTHS": "listed", "PATH": os.environ.get("PATH", "")}
    argv = [sys.executable, "-c", _LISTED_CHILD]
    assert nt_spawnve(os.P_WAIT, sys.executable, _host_argv(argv, nt=True), env) == 0
    assert nt_spawnve(os.P_WAIT, sys.executable, argv, env) == 1      # the r5 row: SyntaxError in the child


def test_gate_env_sink_child_start_with_listed_names_runs():
    """GREEN twin of the child-start rows: an environment of listed and non-family names starts the child through
    every hooked surface that returns (the hook passes the call through unchanged). `os.spawnve` takes the argv
    as the host passes it (`_host_argv`: one quoted command line on Windows)."""
    env = {"PYTHSCRIBE_PYTHS": "listed", "PATH": os.environ.get("PATH", "")}
    code = _LISTED_CHILD
    exe = sys.executable
    assert subprocess.run([exe, "-c", code], env=env, timeout=60).returncode == 0
    assert os.spawnve(os.P_WAIT, exe, _host_argv([exe, "-c", code]), env) == 0
    if os.name == "nt":
        # `nt.spawnve(mode, path, argv, env, /)` (Modules/posixmodule.c, clinic): `env` is positional-only there,
        # and the hook passes the call through unchanged, so CPython's own TypeError comes back
        with pytest.raises(TypeError):
            os.spawnve(os.P_WAIT, exe, _host_argv([exe, "-c", code]), env=env)
    else:
        assert os.spawnve(os.P_WAIT, exe, _host_argv([exe, "-c", code]), env=env) == 0
    if hasattr(os, "posix_spawn"):
        pid = os.posix_spawn(exe, [exe, "-c", code], env)
        assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
        pid = os.posix_spawnp(exe, [exe, "-c", code], env)         # `env` is positional-only here
        assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0


def test_gate_env_sink_list_and_name_edge_rows():
    """The list refuses a malformed entry (a lower-case name would admit nothing); a key that is not a name (an
    int) is outside the family and admitted, as `os.environ` itself would reject it with its own TypeError."""
    with pytest.raises(GateEnvNameError, match="not an upper-case"):
        _gate_env.allowlist("PYTHS_BIN\npyths_lower_case\n")
    assert _gate_env.allowlist("PYTHS_BIN  # a comment\n\n# only a comment\n") == frozenset({"PYTHS_BIN"})
    assert _gate_env.host_name(5) is None and _gate_env.admitted(5)
    assert _gate_env.host_name(b"pyths_x", nt=True) == "_".join(["PYTHS", "X"])
