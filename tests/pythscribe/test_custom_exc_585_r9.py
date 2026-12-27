"""#585 round 9: checking a bound kernel's classes runs no user code, and a tuple handler costs the same at any depth.

R9-1. The host checks that the classes a run read are the ones the kernel's compiled model assumed. It reads only
identities and string DATA: `__name__` is compared by `str.__eq__` (the C slot), a class-dict key is used as its exact
`str` data (`str.__str__`), a value's type is tested by identity. CPython's run of `raise C0` / `except ...` reads no
`__name__`, `__qualname__`, `__module__` or dict key (`Objects/typeobject.c:type_call` uses the class's slots;
`Python/errors.c:PyErr_GivenExceptionMatches` compares identities), so the user's `__eq__` / `__ne__` / `__hash__` /
methods on those objects are called the same number of times by both: never.

R9-2. When a run reads several classes (the raised one and every class a tuple handler names), the set is checked as
one cached entry, with its relation (`PyType_IsSubtype`) computed once per (binding, type state): a tuple handler on a
1,000-class chain does no ancestry walk on a warm call.

Every row compares the kernel with CPython's own run of the same steps on its own namespace: the value of each call,
the user hooks called during the calls, and (head) the host's class work per call.
Paired RED controls: `exc_name_by_user_eq` (the name compared with `==`), `exc_key_by_user_hooks` (a `str` subclass
key used as itself), `exc_relation_uncached` (the set's relation recomputed on every call).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from conftest import gate
from pythscribe.runtime import ServerKernel, wasmtime_available
from pythscribe.runtime import status as S

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_custom_exc_585_r8 import _wasm  # noqa: E402 -- the compiled module, built once per source

ONE = '''\
class C0(ValueError):
    pass


def f(n: int) -> int:
    try:
        if n > 0:
            raise C0
    except ValueError:
        return 7
    return 0
'''

# the user objects a mutation installs; every hook counts its calls in HOOKS[kind]
HOOKS_SRC = '''
HOOKS = {"eq": 0, "ne": 0, "hash": 0, "startswith": 0, "meta": 0}


def _mk(eq, ne=None, h=None):
    class Name(str):
        def __eq__(self, o):
            HOOKS["eq"] += 1
            return eq(self, o)

        def __ne__(self, o):
            HOOKS["ne"] += 1
            return (ne or (lambda s, o: not eq(s, o)))(self, o)

        def __hash__(self):
            HOOKS["hash"] += 1
            return (h or str.__hash__)(self)

        def startswith(self, *a):
            HOOKS["startswith"] += 1
            raise RuntimeError("startswith")
    return Name


def _boom(*a):
    raise RuntimeError("user hook")


RaisingEq = _mk(_boom)
RaisingNe = _mk(lambda s, o: str.__eq__(s, o), ne=_boom)
LyingTrue = _mk(lambda s, o: True)
LyingFalse = _mk(lambda s, o: False)
RaisingHash = _mk(lambda s, o: str.__eq__(s, o), h=_boom)
CollidingKey = _mk(_boom, h=lambda s: hash("__init__"))


class Meta(type):
    def __eq__(cls, o):
        HOOKS["meta"] += 1
        raise RuntimeError("metaclass eq")

    def __hash__(cls):
        HOOKS["meta"] += 1
        raise RuntimeError("metaclass hash")


class Odd(metaclass=Meta):
    pass
'''

# mutation name -> statements run on the namespace (the kernel's bound one and CPython's own alike)
MUTATIONS = {
    "name-eq-raises": 'C0.__name__ = RaisingEq("C0")',
    "name-ne-raises": 'C0.__name__ = RaisingNe("C0")',
    "name-eq-lies-true": 'C0.__name__ = LyingTrue("D")',
    "name-eq-lies-false": 'C0.__name__ = LyingFalse("C0")',
    "name-hash-raises": 'C0.__name__ = RaisingHash("C0")',
    "qualname-eq-raises": 'C0.__qualname__ = RaisingEq("C0")',
    "qualname-hash-raises": 'C0.__qualname__ = RaisingHash("C0")',
    "module-eq-raises": 'C0.__module__ = RaisingEq("w")',
    "module-hash-raises": 'C0.__module__ = RaisingHash("w")',
    # (`setattr` interns its name as an exact `str`; a class namespace keeps a `str` subclass key as it is)
    "key-eq-raises": 'C0 = type("C0", (ValueError,), {RaisingEq("k"): 1, "__module__": "w"})',
    "key-dunder-colliding": 'C0 = type("C0", (ValueError,), {CollidingKey("__init_"): 1, "__module__": "w"})',
    "key-lies-true": 'C0 = type("C0", (ValueError,), {LyingTrue("k"): 1, "__module__": "w"})',
    "key-in-class-body": 'class C0(ValueError):\n    locals()[RaisingEq("k")] = 1\n',
    "value-metaclass-hooks": "C0.k = Odd()",
    "class-metaclass-hooks": "class C0(ValueError, metaclass=Meta):\n    pass\n",
    "int-key": 'import warnings\nwith warnings.catch_warnings():\n    warnings.simplefilter("ignore")\n'
               '    C0 = type("C0", (ValueError,), {1: 2, "__module__": "w"})\n',
}


def _ns(src: str) -> dict:
    ns: dict = {"__name__": "w"}
    exec(compile(HOOKS_SRC + src, "w", "exec"), ns)  # noqa: S102 -- the oracle
    return ns


def _out(call):
    try:
        return ("ok", call())
    except BaseException as e:  # noqa: BLE001
        return ("err", type(e).__name__, tuple(repr(a) for a in e.args))


def _hooks(ns: dict) -> int:
    return sum(ns["HOOKS"].values())


def _run(tmp_path, src: str, steps: list, export: str, arg: int = 1):
    """`steps`: "call" | ("exec", text). Returns, per call, (kernel observable, CPython observable, user hooks called
    during the kernel call, during CPython's call)."""
    ns, py = _ns(src), _ns(src)
    k = ServerKernel(_wasm(tmp_path, src), name="w")
    k.exceptions.bind_function(ns[export])
    rows = []
    for st in steps:
        if st == "call":
            h0 = _hooks(ns)
            got = _out(lambda: k.call(export, ["int"], [arg], return_type="int").value)
            h1 = _hooks(ns)
            p0 = _hooks(py)
            want = _out(lambda: py[export](arg))
            rows.append((got, want, h1 - h0, _hooks(py) - p0))
        else:
            exec(st[1], ns)  # noqa: S102
            exec(st[1], py)  # noqa: S102
    k.close()
    return rows


# first: the mutation before the first call; warm: after one call validated and cached the class
TIMINGS = {
    "first": lambda m: [("exec", m), "call", "call", "call"],
    "warm": lambda m: ["call", ("exec", m), "call", "call"],
}


@pytest.mark.parametrize("timing", sorted(TIMINGS))
@pytest.mark.parametrize("mutation", sorted(MUTATIONS))
def test_585_r9_class_check_runs_no_user_hook(tmp_path, monkeypatch, mutation, timing):
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    rows = _run(tmp_path, ONE, TIMINGS[timing](MUTATIONS[mutation]), "f")
    for got, want, hk, hp in rows:
        assert got == want, rows
        assert hk == hp == 0, rows  # CPython's run calls none of them; neither does the host


def test_585_r9_codex_witness_without_a_fallback(tmp_path, monkeypatch):
    """The reported sequence: a `str` subclass name whose `__eq__` raises, three identical calls, and no Python
    function of the export's name for the host to fall back on (the kernel's own answer must be CPython's)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    ns, py = _ns(ONE + "\ndef anchor():\n    pass\n"), _ns(ONE)
    oracle = ns.pop("f")
    k = ServerKernel(_wasm(tmp_path, ONE), name="w")
    k.exceptions.bind_function(ns["anchor"])
    exec(MUTATIONS["name-eq-raises"], ns)  # noqa: S102
    exec(MUTATIONS["name-eq-raises"], py)  # noqa: S102
    got = [_out(lambda: k.call("f", ["int"], [1], return_type="int").value) for _ in range(3)]
    k.close()
    assert got == [_out(lambda: py["f"](1)) for _ in range(3)] == [("ok", 7)] * 3, got
    assert _out(lambda: oracle(1)) == ("ok", 7)


@pytest.mark.parametrize("fault,mutation", [("exc_name_by_user_eq", "name-eq-raises"),
                                            ("exc_name_by_user_eq", "name-eq-lies-false"),
                                            ("exc_key_by_user_hooks", "key-eq-raises")])
def test_585_r9_control_user_hooks_go_red(tmp_path, monkeypatch, fault, mutation):
    """Round 8's comparisons (the name by `==`, a key by its own methods): the user hook runs on a warm call (RED)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    rows = _run(tmp_path, ONE, TIMINGS["warm"](MUTATIONS[mutation]), "f")
    assert any(hk != hp or got != want for got, want, hk, hp in rows), rows  # RED


# ---- R9-2: tuple handlers on chains ---------------------------------------------------------------------------------
def tuple_source(depth: int, width: int) -> str:
    """`C0(ValueError)`, `C{i}(C{i-1})` up to `depth` classes; `width - 1` classes `H{j}(KeyError)`; `t(1)` raises the
    leaf and catches it with `except (H0, .., C0)` (the ROOT: the match needs the leaf's ancestry); `t(0)` returns 0."""
    src = "class C0(ValueError):\n    pass\n" + "".join(f"class C{i}(C{i - 1}):\n    pass\n" for i in range(1, depth))
    src += "".join(f"class H{j}(KeyError):\n    pass\n" for j in range(width - 1))
    names = ", ".join([f"H{j}" for j in range(width - 1)] + ["C0"])
    src += (f"\ndef t(n: int) -> int:\n    try:\n        if n > 0:\n            raise C{depth - 1}\n"
            f"    except ({names},):\n        return 7\n    return 0\n")
    return src


def _counting(monkeypatch) -> dict:
    n = {"checked": 0, "validate": 0, "relations": 0}
    rc, rv, rr = S.CustomExceptions._checked, S.CustomExceptions._validate, S.CustomExceptions._relations_hold

    def checked(self, *a):
        n["checked"] += 1
        return rc(self, *a)

    def validate(self, *a):
        n["validate"] += 1
        return rv(self, *a)

    def relations(self, *a):
        n["relations"] += 1
        return rr(self, *a)
    monkeypatch.setattr(S.CustomExceptions, "_checked", checked)
    monkeypatch.setattr(S.CustomExceptions, "_validate", validate)
    monkeypatch.setattr(S.CustomExceptions, "_relations_hold", relations)
    return n


def _tuple_rows(tmp_path, monkeypatch, depth, width, steps):
    src = tuple_source(depth, width)
    n = _counting(monkeypatch)
    ns, py = _ns(src), _ns(src)
    k = ServerKernel(_wasm(tmp_path, src), name="w")
    k.exceptions.bind_function(ns["t"])
    rows = []
    for st in steps:
        if st == "call":
            before = dict(n)
            got = _out(lambda: k.call("t", ["int"], [1], return_type="int").value)
            rows.append((got, _out(lambda: py["t"](1)), {x: n[x] - before[x] for x in n}))
        else:
            exec(st[1], ns)  # noqa: S102
            exec(st[1], py)  # noqa: S102
    k.close()
    return rows


@pytest.mark.parametrize("depth", [1, 50, 1000])
@pytest.mark.parametrize("width", [1, 9, 32])
def test_585_r9_tuple_handler_warm_calls_do_no_class_work(tmp_path, monkeypatch, depth, width):
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    rows = _tuple_rows(tmp_path, monkeypatch, depth, width, ["call"] * 4)
    assert all(got == want == ("ok", 7) for got, want, _c in rows), rows
    for _got, _want, c in rows[1:]:
        assert c["validate"] == 0 and c["relations"] == 0, rows  # steady state: no validation, no relation walk
        # one class (`except (C0,)` with a depth-1 chain notes one row) keeps round 8's single O(1) check
        assert c["checked"] == (1 if depth == 1 and width == 1 else 0), rows


@pytest.mark.parametrize("depth", [2, 50, 1000])
@pytest.mark.parametrize("width", [1, 9, 32])
def test_585_r9_tuple_handler_sees_a_rebase(tmp_path, monkeypatch, depth, width):
    """After warm calls, the leaf is re-based onto a fresh `ValueError` subclass: CPython's tuple no longer matches
    (the leaf escapes). The cached set must not answer for the old ancestry."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    rebase = f"class Fresh(ValueError):\n    pass\nC{depth - 1}.__bases__ = (Fresh,)\n"
    rows = _tuple_rows(tmp_path, monkeypatch, depth, width, ["call", "call", ("exec", rebase), "call", "call"])
    assert [r[0] for r in rows] == [r[1] for r in rows], rows
    assert rows[-1][1][0] == "err", rows


@pytest.mark.parametrize("width", [9, 32])
def test_585_r9_tuple_handler_sees_a_rebinding_and_a_rename(tmp_path, monkeypatch, width):
    """What moves no type epoch: a rename and a handler name rebound to another class. Each is seen on the next call
    and CPython-equal; a rename back (equal data, a new object) and a redefinition of the same shape are re-checked
    once, then answered from the cached set again."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    rows = _tuple_rows(tmp_path, monkeypatch, 50, width,
                       ["call", "call", ("exec", 'H0.__name__ = "Other"'), "call",
                        ("exec", 'H0.__name__ = "".join(["H", "0"])'), "call", "call",
                        ("exec", "class H0(KeyError):\n    pass\n"), "call", "call"])
    assert [r[0] for r in rows] == [r[1] for r in rows], rows
    assert rows[2][2]["validate"] >= 1, rows  # the rename was seen (not the row's model), not answered from the set
    assert rows[3][2]["checked"] >= 1 and rows[4][2]["checked"] == 0, rows  # renamed back: re-checked once
    assert rows[5][2]["validate"] == 1 and rows[6][2]["checked"] == 0, rows  # the redefinition: validated once


def test_585_r9_control_relation_uncached_goes_red(tmp_path, monkeypatch):
    """The set's relation recomputed on every call: a warm call walks the ancestry again (RED)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "exc_relation_uncached")
    rows = _tuple_rows(tmp_path, monkeypatch, 1000, 9, ["call"] * 3)
    assert all(got == want for got, want, _c in rows), rows
    assert rows[-1][2]["relations"] == 1, rows  # RED for `..._warm_calls_do_no_class_work`


def test_585_r9_binding_a_namespace_drops_the_cached_sets(tmp_path, monkeypatch):
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    src = tuple_source(50, 9)
    ns, other = _ns(src), _ns(src)
    k = ServerKernel(_wasm(tmp_path, src), name="w")
    k.exceptions.bind_function(ns["t"])
    assert k.call("t", ["int"], [1], return_type="int").value == 7
    assert k.exceptions._sets
    k.exceptions.bind_function(other["t"])
    assert not k.exceptions._sets
    del other["C0"]  # the new namespace's run cannot evaluate its handler: CPython raises NameError
    got = _out(lambda: k.call("t", ["int"], [1], return_type="int").value)
    k.close()
    assert got[:2] == ("err", "NameError"), got



@pytest.mark.parametrize("width", [9, 32])
def test_585_r9_tuple_handler_class_found_in_builtins_stays_cached(tmp_path, monkeypatch, width):
    """A handler class the run finds in the function's `__builtins__` (`LOAD_GLOBAL` falls through the globals,
    `_PyDict_LoadGlobal`): CPython-equal, and every call after the move answers from the cached set with no class work
    (the set's binding check looks in the builtins as the run does; the class object is the one it cached)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    import builtins

    src = tuple_source(50, width)
    n = _counting(monkeypatch)
    ns = {"__name__": "w", "__builtins__": dict(builtins.__dict__)}
    py = {"__name__": "w", "__builtins__": dict(builtins.__dict__)}
    for d in (ns, py):
        exec(compile(HOOKS_SRC + src, "w", "exec"), d)  # noqa: S102 -- the oracle
    k = ServerKernel(_wasm(tmp_path, src), name="w")
    k.exceptions.bind_function(ns["t"])
    move = '__builtins__["H0"] = H0\ndel H0\n'
    rows = []
    for st in ["call", "call", ("exec", move), "call", "call", "call"]:
        if st == "call":
            before = dict(n)
            got = _out(lambda: k.call("t", ["int"], [1], return_type="int").value)
            rows.append((got, _out(lambda: py["t"](1)), {x: n[x] - before[x] for x in n}))
        else:
            exec(st[1], ns)  # noqa: S102
            exec(st[1], py)  # noqa: S102
    k.close()
    assert "H0" not in ns and "H0" in ns["__builtins__"]
    assert all(got == want == ("ok", 7) for got, want, _c in rows), rows
    # the same class object, now found in the builtins: the cached set holds (binding by identity, as the run reads it)
    for _got, _want, c in rows[2:]:
        assert c == {"checked": 0, "validate": 0, "relations": 0}, rows


@pytest.mark.parametrize("width", [9, 32])
def test_585_r9_without_a_type_watcher_no_set_is_cached(tmp_path, monkeypatch, width):
    """No type watcher could be registered (`_type_watch` -> False: every `PyType_AddWatcher` slot taken): nothing
    tells the host that a class changed, so no validation is cached and neither is a set. Each call checks its
    classes in full, and a rebase is seen on the next call (CPython-equal)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    monkeypatch.setattr(S, "_type_watch", lambda: False)
    src = tuple_source(50, width)
    ns, py = _ns(src), _ns(src)
    k = ServerKernel(_wasm(tmp_path, src), name="w")
    k.exceptions.bind_function(ns["t"])
    rebase = "class Fresh(ValueError):\n    pass\nC49.__bases__ = (Fresh,)\n"
    rows = []
    for st in ["call", "call", ("exec", rebase), "call", "call"]:
        if st == "call":
            rows.append((_out(lambda: k.call("t", ["int"], [1], return_type="int").value), _out(lambda: py["t"](1)),
                         len(k.exceptions._sets), len(k.exceptions._valid)))
        else:
            exec(st[1], ns)  # noqa: S102
            exec(st[1], py)  # noqa: S102
    k.close()
    assert [r[0] for r in rows] == [r[1] for r in rows], rows
    assert rows[-1][1][0] == "err", rows
    assert all(r[2] == 0 and r[3] == 0 for r in rows), rows  # nothing cached without a watcher


def test_585_r9_a_class_with_a_non_string_key_is_not_modeled(tmp_path, monkeypatch):
    """A class whose namespace holds a non-`str` key (only `type()` with a dict makes one; CPython warns): `_validate`
    refuses to model it, so no validation is cached and each call is CPython's own run of the function. The answer is
    CPython's either way; the refusal is the decision pinned here."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    ns, py = _ns(ONE), _ns(ONE)
    k = ServerKernel(_wasm(tmp_path, ONE), name="w")
    k.exceptions.bind_function(ns["f"])
    assert _out(lambda: k.call("f", ["int"], [1], return_type="int").value) == ("ok", 7)
    assert k.exceptions._valid  # the plain class is modeled
    for d in (ns, py):
        exec(MUTATIONS["int-key"], d)  # noqa: S102
    for _ in range(2):
        assert _out(lambda: k.call("f", ["int"], [1], return_type="int").value) == _out(lambda: py["f"](1))
        assert not any(e[0] is ns["C0"] for e in k.exceptions._valid.values())
    k.close()
