"""#585 round 10: no validation site runs user code.

The host checks that the classes a kernel run read are still what its compiled model assumed, and on the batch lanes
predicts what CPython's rerun of a row may raise. Every such check reads Python state only through one authority
(`pythscribe.runtime.status`: `_fn_namespaces`, `_str_keyed`, `_global`, `_exact_name`, `_mro_names`): identities,
exact types and runtime-owned data. A dict whose keys are not all exact `str` is never probed (the probe would call a
stored key's `__eq__`: `Objects/dictobject.c:compare_generic`), a class's name and MRO are read through the `type`
getsets (no metaclass hook), and a name or class-dict key that is not an exact `str` is UNDECIDED. Where the check
cannot decide, the call takes main's path: the kernel's own answer (main runs no Python state at all), and on the
replay main's acceptance (`rerun(row, Exception)`).

The rows are generated: every validation site's path (a caught raise, an escaping raise, a tuple handler, the
unbound batch replay, the bound batch replay) x the hook catalogue (`MUTATIONS`: a globals or builtins key that is a
`str` subclass with raising / lying / stateful `__eq__`, a colliding or stateful `__hash__`, a non-`str` key; a class
`__name__` / `__qualname__` / `__module__` with such hooks; class-dict keys; metaclass `__getattribute__`, a `__name__`
property, `__eq__` / `__hash__`; a function `__name__` with a raising `__eq__` on the stale path) x the time of the
mutation (`first`: before any call; `warm`: after a validated call; `rebound`: after a call on a rebound class).
Each call records the observable, the user hooks the whole call ran, and (on head) the hooks run INSIDE the
validation sites, which must be 0. `plans/sweep5/witness_r10.py` runs the same rows on main and judges head against
main and CPython; here head is judged against CPython and the compiled model's own answer.

Paired RED controls: `exc_lookup_by_user_hooks`, `exc_replay_by_user_eq`, `exc_peek_by_user_hooks`.
"""
from __future__ import annotations

import builtins
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

KSRC = '''\
class C0(ValueError):
    pass


class H0(KeyError):
    pass


def f(n: int) -> int:
    try:
        if n > 0:
            raise C0
    except ValueError:
        return 7
    except Exception:
        return 8
    return 0


def g(n: int) -> int:
    if n > 0:
        raise C0
    return 0


def t(n: int) -> int:
    try:
        if n > 0:
            raise C0
    except (H0, C0):
        return 7
    return 0
'''

# the user objects a mutation installs; every hook counts its calls in HOOKS["n"]
HOOKS_SRC = '''
HOOKS = {"n": 0}


def _key(eq, h=None):
    class K(str):
        def __eq__(self, o):
            HOOKS["n"] += 1
            return eq(self, o)

        def __ne__(self, o):
            HOOKS["n"] += 1
            r = eq(self, o)
            return NotImplemented if r is NotImplemented else not r

        def __hash__(self):
            return (h or str.__hash__)(self)
    return K


def _boom(*a):
    raise RuntimeError("user hook")


def _stateful():
    seen = [0]

    def eq(s, o):
        seen[0] += 1
        if seen[0] == 1:
            return str.__eq__(s, o)
        raise RuntimeError("second lookup")
    return eq


def _hash_once():
    seen = [0]

    def h(s):
        HOOKS["n"] += 1
        seen[0] += 1
        if seen[0] == 1:
            return str.__hash__(s)
        raise RuntimeError("second hash")
    return h


KRaise = _key(_boom)
KTrue = _key(lambda s, o: True)
KFalse = _key(lambda s, o: False)


class MGet(type):
    def __getattribute__(cls, a):
        if a in ("__name__", "__mro__", "__dict__", "__qualname__", "__module__", "__bases__"):
            HOOKS["n"] += 1
        return type.__getattribute__(cls, a)


class MProp(type):
    @property
    def __name__(cls):
        HOOKS["n"] += 1
        raise RuntimeError("metaclass __name__")


class MEq(type):
    def __eq__(cls, o):
        HOOKS["n"] += 1
        raise RuntimeError("metaclass eq")

    def __hash__(cls):
        HOOKS["n"] += 1
        raise RuntimeError("metaclass hash")


class Fresh(ValueError):
    pass


class FreshK(KeyError):
    pass
'''

# mutation name -> statements run on the namespace (the kernel's bound one and CPython's own alike)
_REKEY = 'X = {v}\ndel C0\nglobals()[{k}("C0")] = X\n'
MUTATIONS = {
    # V1 / V2 / V7 / E1: the binding's globals key is a `str` subclass (the dict's keys turn GENERAL)
    "gkey-eq-raises": _REKEY.format(v="C0", k="KRaise"),
    "gkey-eq-true": _REKEY.format(v="C0", k="KTrue"),
    "gkey-eq-true-other-class": _REKEY.format(v="FreshK", k="KTrue"),
    "gkey-eq-false": _REKEY.format(v="C0", k="KFalse"),
    "gkey-eq-stateful": _REKEY.format(v="Fresh", k="_key(_stateful())"),  # Codex r9 #1
    "gkey-eq-stateful-same": _REKEY.format(v="C0", k="_key(_stateful())"),
    "gkey-hash-stateful": _REKEY.format(v="C0", k="_key(lambda s, o: str.__eq__(s, o), h=_hash_once())"),
    "gkey-colliding-extra": 'globals()[_key(lambda s, o: False, h=lambda s: hash("C0"))("zz")] = 1\n',
    "gkey-int": "globals()[1] = 2\n",
    "gkey-handler-raises": 'X = H0\ndel H0\nglobals()[KRaise("H0")] = X\n',
    # the same in the builtins (`LOAD_GLOBAL` reaches them after a globals miss)
    "bkey-eq-raises": '__builtins__[KRaise("C0")] = C0\ndel C0\n',
    "bkey-eq-stateful": '__builtins__[_key(_stateful())("C0")] = Fresh\ndel C0\n',
    # V3 / V6: the class's own names
    "name-eq-raises": 'C0.__name__ = KRaise("C0")\n',  # Codex r9 #2 (on the replay)
    "name-eq-true-other": 'C0.__name__ = KTrue("D")\n',
    "name-eq-false": 'C0.__name__ = KFalse("C0")\n',
    "name-eq-stateful": 'C0.__name__ = _key(_stateful())("C0")\n',
    "qualname-eq-raises": 'C0.__qualname__ = KRaise("C0")\n',
    "module-eq-raises": 'C0.__module__ = KRaise("w")\n',
    "base-name-eq-raises": 'class C0(Fresh):\n    pass\nFresh.__name__ = KRaise("ValueError")\n',
    # V3 / V7: class-dict keys (a class namespace keeps a `str` subclass key; `setattr` interns an exact `str`)
    "ckey-eq-raises": 'C0 = type("C0", (ValueError,), {KRaise("k"): 1, "__module__": "w"})\n',
    "ckey-colliding-init": 'C0 = type("C0", (ValueError,), {_key(_boom, h=lambda s: hash("__init__"))("__init_"): 1})\n',
    "ckey-int": 'import warnings\nwith warnings.catch_warnings():\n    warnings.simplefilter("ignore")\n'
                '    C0 = type("C0", (ValueError,), {1: 2, "__module__": "w"})\n',
    # V3 / V6 / V7: metaclass hooks
    "meta-getattribute": "class C0(ValueError, metaclass=MGet):\n    pass\n",
    "meta-name-property": "class C0(ValueError, metaclass=MProp):\n    pass\n",
    "meta-eq-hash": "class C0(ValueError, metaclass=MEq):\n    pass\n",
    # decided answers (no hook involved): the binding removed, rebound to another builtin base, rebound to a class
    # whose MRO names differ (the unbound replay's divergence refusal)
    "deleted": "del C0\n",
    "rebind-other-base": "class C0(KeyError):\n    pass\n",
    "rebind-fresh": "C0 = Fresh\n",
    # V8: the stale path's fallback function lookup (its `__name__` a `str` subclass whose `__eq__` raises)
    "fn-name-stale": "for _f in (f, g, t):\n    _f.__name__ = KRaise(_f.__name__)\n"
                     "class C0(ValueError):\n    def __init__(self, *a):\n        ValueError.__init__(self, *a)\n",
}

TIMINGS = {
    "first": lambda m: [("exec", m), "call", "call", "call"],
    "warm": lambda m: ["call", ("exec", m), "call", "call"],
    "rebound": lambda m: ["call", ("exec", "class C0(ValueError):\n    pass\n"), "call", ("exec", m), "call", "call"],
}

PATHS = ("caught", "escape", "tuple", "replay-unbound", "replay-bound")
_EXPORT = {"caught": "f", "escape": "g", "tuple": "t", "replay-unbound": "g", "replay-bound": "g"}

_TN = type.__dict__["__name__"]


def _data(s) -> str:
    return str.__str__(s)  # a `str` subclass's data (`unicode_str`): no user code


def _obs(call) -> list:
    """The call's observable, read without user code: ["ok", value] / ["err", class name data, len(args)]."""
    try:
        return ["ok", call()]
    except BaseException as e:  # noqa: BLE001
        return ["err", _data(_TN.__get__(type(e), type)), len(e.args)]


def _ns() -> dict:
    ns: dict = {"__name__": "w", "__builtins__": dict(builtins.__dict__)}
    exec(compile(HOOKS_SRC + KSRC, "w", "exec"), ns)  # noqa: S102 -- the program (and the oracle)
    return ns


def _batch(S, exceptions, fn_label: str, code: int, rerun):
    """The batch lane's replay of one raised row: `read_batch_status` with the data lanes' rerun closure."""
    rec = struct.pack("<IIIII", S.ST_RAISED, 0, code, 0, 0) + bytes(76)
    kw = {"rerun": rerun}
    if exceptions is not None:
        kw["exceptions"] = exceptions
    S.read_batch_status(fn_label, S.ST_RAISED, rec, None, 0, **kw)


def _rerun(fn):
    """`pythscribe.data.engine._rerun`'s shape: CPython's own run of the row, its exception kept if it is an `etype`."""
    def rerun(row, etype):
        try:
            fn(1)
        except BaseException as e:  # noqa: BLE001 -- the oracle's own exception IS the answer
            return e if isinstance(e, etype) else None
        return None
    return rerun


class _Probe:
    """Counts the user hooks run INSIDE the validation sites (head only; main has none)."""

    def __init__(self, S, ns: dict):
        self.S, self.ns, self.n, self.saved = S, ns, 0, []

    def _wrap(self, owner, attr):
        real = owner.__dict__[attr]
        probe = self

        def wrapped(*a, **k):
            h0 = probe.ns["HOOKS"]["n"]
            try:
                return real(*a, **k)
            finally:
                probe.n += probe.ns["HOOKS"]["n"] - h0
        self.saved.append((owner, attr, real))
        setattr(owner, attr, wrapped)

    def __enter__(self):
        CE = getattr(self.S, "CustomExceptions", None)
        if CE is not None and hasattr(CE, "holds"):
            for attr in ("holds", "rerun_expect", "fallback_function"):
                self._wrap(CE, attr)
        RE = getattr(self.S, "RerunExpect", None)
        if RE is not None:
            real_init = RE.__init__
            probe = self

            def init(obj, etype, ok, held=None):
                def ok2(e):
                    h0 = probe.ns["HOOKS"]["n"]
                    try:
                        return ok(e)
                    finally:
                        probe.n += probe.ns["HOOKS"]["n"] - h0
                real_init(obj, etype, ok2, held)
            self.saved.append((RE, "__init__", real_init))
            RE.__init__ = init
        return self

    def __exit__(self, *a):
        for owner, attr, real in reversed(self.saved):
            setattr(owner, attr, real)


def run_case(wasm: bytes, path: str, mutation: str, timing: str) -> list[dict]:
    """One generated case on the tree whose `pythscribe` is first on `sys.path`. Per call: the kernel / replay
    observable, CPython's, the user hooks each whole call ran, and the hooks inside the validation sites."""
    from pythscribe.runtime import ServerKernel
    from pythscribe.runtime import status as S

    export = _EXPORT[path]
    ns, py = _ns(), _ns()
    bindable = hasattr(S, "CustomExceptions") and hasattr(S.CustomExceptions, "bind_function")
    k = ServerKernel(wasm, name="w")
    code = 100
    exc_rows = None
    if bindable:
        exc_rows = k.exceptions.rows
        code = next(c for c, (n, _m) in exc_rows.items() if n == "C0")
        if path in ("caught", "escape", "tuple"):
            k.exceptions.bind_function(ns[export])
    replay_ce = None
    if bindable and path.startswith("replay"):
        replay_ce = S.CustomExceptions(exc_rows)
        if path == "replay-bound":
            replay_ce.bind_function(ns[export])
    rows = []
    try:
        for st in TIMINGS[timing](MUTATIONS[mutation]):
            if st != "call":
                exec(st[1], ns)  # noqa: S102
                exec(st[1], py)  # noqa: S102
                continue
            with _Probe(S, ns) as probe:
                h0 = ns["HOOKS"]["n"]
                if path.startswith("replay"):
                    got = _obs(lambda: _batch(S, replay_ce, export, code, _rerun(ns[export])))
                else:
                    got = _obs(lambda: k.call(export, ["int"], [1], return_type="int").value)
                h1 = ns["HOOKS"]["n"]
            p0 = py["HOOKS"]["n"]
            want = _obs(lambda: py[export](1))
            rows.append({"got": got, "cpython": want, "hooks": h1 - h0, "hooks_cpython": py["HOOKS"]["n"] - p0,
                         "validation_hooks": probe.n})
    finally:
        k.close()
    return rows


def all_cases() -> list[tuple[str, str, str]]:
    return [(p, m, t) for p in PATHS for m in sorted(MUTATIONS) for t in sorted(TIMINGS)]


# the compiled model's own answer per path on the unmutated program (main's path answers this, or CPython's run)
MODEL = {"caught": ["ok", 7], "tuple": ["ok", 7], "escape": ["err", "C0", 0], "replay-unbound": ["err", "C0", 0],
         "replay-bound": ["err", "C0", 0]}


# ---- pytest: head against CPython and the model --------------------------------------------------------------------
from conftest import gate  # noqa: E402
from pythscribe.runtime import wasmtime_available  # noqa: E402
from test_custom_exc_585_r8 import _wasm  # noqa: E402 -- the compiled module, built once per source


def _judge_head(path: str, rows: list[dict]) -> list[str]:
    bad = []
    for i, r in enumerate(rows):
        if r["validation_hooks"]:
            bad.append(f"call {i}: {r['validation_hooks']} user hooks inside validation")
        if r["got"] != r["cpython"] and r["got"] != MODEL[path] and r["got"][:2] != ["err", "WasmInternalError"]:
            bad.append(f"call {i}: {r['got']} is neither CPython's {r['cpython']} nor the model's {MODEL[path]}")
        # the whole call's user hooks: a kernel call runs none (main's path or CPython's own run of a function whose
        # raise reads no hook in this catalogue); the escape's raise and the replay's rerun run exactly CPython's
        want = 0 if path in ("caught", "tuple") else r["hooks_cpython"]
        if r["hooks"] != want:
            bad.append(f"call {i}: {r['hooks']} hooks, expected {want} (CPython {r['hooks_cpython']})")
    return bad


@pytest.mark.parametrize("mutation", sorted(MUTATIONS))
def test_585_r10_no_validation_site_runs_user_code(tmp_path, monkeypatch, mutation):
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    wasm = _wasm(tmp_path, KSRC)
    bad = []
    for path in PATHS:
        for timing in sorted(TIMINGS):
            rows = run_case(wasm, path, mutation, timing)
            bad += [f"{path}/{timing} {b}" for b in _judge_head(path, rows)]
    assert not bad, bad


@pytest.mark.parametrize("path", ["caught", "tuple"])
def test_585_r10_codex_b1_stateful_globals_key(tmp_path, monkeypatch, path):
    """Codex r9 #1: the globals key `"C0"` (a `str` subclass, `__eq__` True once, then raising) bound to
    `Fresh(ValueError)`: CPython returns 7 (one `__eq__`); the kernel's own answer is 7 and the host runs no hook."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    for timing in ("first", "warm"):
        rows = run_case(_wasm(tmp_path, KSRC), path, "gkey-eq-stateful", timing)
        for r in rows:
            assert r["got"] == ["ok", 7] and r["hooks"] == 0 and r["validation_hooks"] == 0, rows
        # CPython: `f` loads `C0` once (7); `t` loads it twice (the raise, then the handler tuple: the second probe raises)
        assert timing == "warm" or rows[0]["cpython"] == (["ok", 7] if path == "caught" else ["err", "RuntimeError", 1])


def test_585_r10_codex_b2_unbound_replay_name_eq_raises(tmp_path, monkeypatch):
    """Codex r9 #2: unbound batch replay after `C0.__name__ = Name("C0")` with a raising `__eq__`: the user's `C0`
    is raised (main and CPython), never `RuntimeError`."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    rows = run_case(_wasm(tmp_path, KSRC), "replay-unbound", "name-eq-raises", "first")
    assert all(r["got"] == r["cpython"] == ["err", "C0", 0] and r["validation_hooks"] == 0 for r in rows), rows


@pytest.mark.parametrize("fault,path,mutation", [
    ("exc_lookup_by_user_hooks", "caught", "gkey-eq-stateful"),
    ("exc_lookup_by_user_hooks", "tuple", "gkey-eq-raises"),
    ("exc_replay_by_user_eq", "replay-unbound", "name-eq-raises"),
    ("exc_replay_by_user_eq", "replay-unbound", "meta-name-property"),
    ("exc_peek_by_user_hooks", "replay-bound", "gkey-eq-raises"),
])
def test_585_r10_controls_go_red(tmp_path, monkeypatch, fault, path, mutation):
    """Each control restores one pre-round-10 read: a user hook runs inside validation (RED)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    rows = run_case(_wasm(tmp_path, KSRC), path, mutation, "first")
    assert any(r["validation_hooks"] for r in rows), rows  # RED for `test_585_r10_no_validation_site_runs_user_code`


def test_585_r10_keys_kind_reader_matches_a_scan(monkeypatch):
    """The keys-kind read (`_str_keyed`) agrees with a scan of the keys on dicts of every kind, and the scan is what
    decides where the layout is not verified."""
    from pythscribe.runtime import status as S

    class K(str):
        pass

    class O:
        pass

    o = O()
    o.a = 1
    mixed = {"a": 1, K("b"): 2}
    del mixed[K("b")]  # GENERAL keys, all exact `str` now: the read is conservative (False), never wrong
    cases = [({}, True), ({"a": 1}, True), ({1: 1}, False), ({K("a"): 1}, False), (vars(o), True),
             (dict(builtins.__dict__), True), (mixed, None)]
    for d, want in cases:
        got = S._str_keyed(d, None)
        assert not got or all(type(k) is str for k in d), d  # never True with a non-`str` key
        if want is not None:
            assert got is want, (d, got)
    if getattr(sys, "_is_gil_enabled", lambda: True)():  # the layout this build has: the O(1) read is in use
        assert S._KEYS_KIND is not None
    monkeypatch.setattr(S, "_KEYS_KIND", None)
    for d, _want in cases:
        assert S._str_keyed(d, None) is all(type(k) is str for k in d)


def test_585_r10_load_global_probes_once():
    """E1: the executor's `LOAD_GLOBAL` probes each exact dict once (CPython's `_PyDict_LoadGlobal`): a stateful key
    sees one `__eq__` call, as in CPython."""
    from pythscribe.runtime import status as S

    ns = _ns()
    exec(MUTATIONS["gkey-eq-stateful"], ns)  # noqa: S102
    assert S._load_global(ns["g"], "C0") is ns["Fresh"]
    assert ns["HOOKS"]["n"] == 1


def test_585_r10_undecided_name_takes_mains_path_without_a_fallback(tmp_path, monkeypatch):
    """A `str`-subclass `__name__` (data `"D"`) is UNDECIDED: the kernel's own answer, with no Python function of the
    export's name bound (the `anchor` shape): 7, as main and CPython. Deciding from the data (`"D" != "C0"`) would
    send the call to a fallback that does not exist (a loud refusal)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    from pythscribe.runtime import ServerKernel

    ns, py = _ns(), _ns()
    ns["anchor"] = types_fn(ns)
    k = ServerKernel(_wasm(tmp_path, KSRC), name="w")
    k.exceptions.bind_function(ns["anchor"])
    del ns["f"]
    for d in (ns, py):
        exec(MUTATIONS["name-eq-true-other"], d)  # noqa: S102
    got = [_obs(lambda: k.call("f", ["int"], [1], return_type="int").value) for _ in range(3)]
    k.close()
    assert got == [_obs(lambda: py["f"](1))] * 3 == [["ok", 7]] * 3, got


def types_fn(ns: dict):
    import types

    return types.FunctionType(compile("def anchor():\n    pass\n", "w", "exec").co_consts[0], ns, "anchor")


def test_585_r10_non_function_binding_is_undecided(monkeypatch):
    """A bound object that is not an exact function: its `__globals__` is an attribute read (user code). The check
    takes main's path (True) and calls nothing; the fallback lookup finds nothing (None)."""
    from pythscribe.runtime import status as S

    calls = []

    class Callable_:
        @property
        def __globals__(self):
            calls.append("globals")
            return {}

        @property
        def __name__(self):
            calls.append("name")
            return "f"

        def __call__(self, *a):
            return 0
    obj = Callable_()
    ce = S.CustomExceptions({100: ("E", ("E", "IndexError", "LookupError", "Exception", "BaseException", "object"))})
    ce.bind_function(obj)
    assert ce.holds((100,)) is True and ce.model_holds() is True
    assert ce.fallback_function("f") is None
    exp = ce.rerun_expect("f", 100, None)
    assert exp.etype is Exception and exp.ok(KeyError())
    assert calls == []


def test_585_r10_builtins_dict_subclass_is_undecided():
    """A function whose builtins namespace is a `dict` subclass (its `get` / `__getitem__` are user code): never
    probed, UNDECIDED (main's path), whatever the class."""
    from pythscribe.runtime import status as S

    calls = []

    class B(dict):
        def get(self, *a):
            calls.append("get")
            return dict.get(self, *a)

        def __getitem__(self, k):
            calls.append("getitem")
            return dict.__getitem__(self, k)
    g = {"__builtins__": B(builtins.__dict__)}
    fn = types_fn(g)
    assert type(fn.__builtins__) is B
    ce = S.CustomExceptions({100: ("E", ("E", "IndexError", "LookupError", "Exception", "BaseException", "object"))})
    ce.bind_function(fn)
    assert ce.holds((100,)) is True and calls == []
    assert ce.rerun_expect("f", 100, None).etype is Exception and calls == []


def test_585_r10_unbound_replay_refuses_a_divergent_class(tmp_path, monkeypatch):
    """The unbound replay's predicate decides with exact names: a rerun raising a `ValueError` subclass whose MRO
    names are not the row's (`C0 = Fresh`, or `class C0(KeyError)` under the same name) is the divergence refusal
    (round 3's contract, unchanged)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    rows = run_case(_wasm(tmp_path, KSRC), "replay-unbound", "rebind-fresh", "first")
    assert all(r["got"][:2] == ["err", "WasmInternalError"] and r["cpython"][:2] == ["err", "Fresh"] for r in rows), rows
    rows = run_case(_wasm(tmp_path, KSRC), "replay-unbound", "deleted", "first")
    assert all(r["got"][:2] == ["err", "WasmInternalError"] for r in rows), rows
    # the same name on another MRO (`class C0(KeyError)`): still a class other than the row's
    rows = run_case(_wasm(tmp_path, KSRC), "replay-unbound", "rebind-other-base", "first")
    assert all(r["got"][:2] == ["err", "WasmInternalError"] and r["cpython"][:2] == ["err", "C0"] for r in rows), rows


MSG_SRC = '''\
class C0(ValueError):
    pass


def h(n: int) -> int:
    if n > 0:
        raise C0("hello")
    return 0
'''


def test_585_r10_bound_message_raise_is_returned_untouched(tmp_path, monkeypatch):
    """Codex r9 #3: a bound `raise C0("hello")` reaches `status_exception` with `fresh=False` (`_do_raise` of the
    instance `C0("hello")` returned): the host adds no note and keeps no code (`err_code_of` None); a bare `raise C0`
    and the unbound decode are annotated (code 100). The behaviour as it stands, pinned (it kills the round-6/8
    mutants `py-se-held-annotated` / `py-scalar-held-annotated`, whose equivalence argument was false); whether the
    message-bearing raise should carry the code is a contract question (`plans/sweep5/RESIDUALS.md`)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    from pythscribe.runtime import ServerKernel
    from pythscribe.runtime import status as S

    wasm = _wasm(tmp_path, MSG_SRC)
    ns: dict = {"__name__": "w"}
    exec(compile(MSG_SRC, "w", "exec"), ns)  # noqa: S102
    bound = ServerKernel(wasm, name="w")
    bound.exceptions.bind_function(ns["h"])
    unbound = ServerKernel(wasm, name="w")
    got = []
    for k in (bound, unbound):
        try:
            k.call("h", ["int"], [1], return_type="int")
        except BaseException as e:  # noqa: BLE001
            got.append((_data(_TN.__get__(type(e), type)), e.args, S.err_code_of(e), getattr(e, "__notes__", None)))
        k.close()
    assert got[0] == ("C0", ("hello",), None, None), got
    assert got[1][:3] == ("C0", ("hello",), 100) and got[1][3], got


def leaf_last_source(depth: int, width: int) -> str:
    """Codex r8's witness shape (R10-2): `except (H0, .., H{width-2}, C{depth-1})`, the leaf LAST after `width - 1`
    unrelated `KeyError` handlers; `t(1)` raises the leaf. At width 9 and depth 1,000: nine distinct notes."""
    src = "class C0(ValueError):\n    pass\n" + "".join(f"class C{i}(C{i - 1}):\n    pass\n" for i in range(1, depth))
    src += "".join(f"class H{j}(KeyError):\n    pass\n" for j in range(width - 1))
    names = ", ".join([f"H{j}" for j in range(width - 1)] + [f"C{depth - 1}"])
    return src + (f"\ndef t(n: int) -> int:\n    try:\n        if n > 0:\n            raise C{depth - 1}\n"
                  f"    except ({names},):\n        return 7\n    return 0\n")


@pytest.mark.parametrize("depth", [1, 50, 1000])
@pytest.mark.parametrize("width", [1, 9])
def test_585_r10_leaf_last_tuple_counts(tmp_path, monkeypatch, depth, width):
    """The benchmark's judge counts, pinned: width 1 notes the leaf alone (one O(1) `_checked` per warm call at every
    depth); width 9 notes nine classes, one cached set check (no `_checked`, `_validate` or relation walk)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    from pythscribe.runtime import ServerKernel
    from pythscribe.runtime import status as S

    n = {"checked": 0, "validate": 0, "relations": 0, "notes": 0}
    rc, rv, rr, rh = (S.CustomExceptions._checked, S.CustomExceptions._validate, S.CustomExceptions._relations_hold,
                      S.CustomExceptions.holds)

    def holds(self, codes, *a):
        n["notes"] = len(codes)
        return rh(self, codes, *a)
    for name, real, key in (("_checked", rc, "checked"), ("_validate", rv, "validate"),
                            ("_relations_hold", rr, "relations")):
        monkeypatch.setattr(S.CustomExceptions, name, (lambda r, k: lambda self, *a: (n.__setitem__(k, n[k] + 1),
                                                                                      r(self, *a))[1])(real, key))
    monkeypatch.setattr(S.CustomExceptions, "holds", holds)
    src = leaf_last_source(depth, width)
    ns: dict = {"__name__": "w"}
    exec(compile(src, "w", "exec"), ns)  # noqa: S102
    k = ServerKernel(_wasm(tmp_path, src), name="w")
    k.exceptions.bind_function(ns["t"])
    assert k.call("t", ["int"], [1], return_type="int").value == 7
    for _ in range(3):
        before = dict(n)
        assert k.call("t", ["int"], [1], return_type="int").value == ns["t"](1) == 7
        got = {x: n[x] - before[x] for x in ("checked", "validate", "relations")}
        assert n["notes"] == width and got == {"checked": 1 if width == 1 else 0, "validate": 0, "relations": 0}, got
    k.close()


# ---- round 10 mutant-adequacy rows (the survivors of the first `mutants_r10.py` run, each killed by a direct row) ----

_ROW_A = ("A", ("A", "ValueError", "Exception", "BaseException", "object"))
_ROW_B = ("B", ("B", "ValueError", "Exception", "BaseException", "object"))


class _SubStr(str):
    """A `str` subclass: as a class-dict key or a `__name__`, the authority reads nothing through it (UNDECIDED)."""


def _module(src: str) -> tuple[dict, object]:
    g = {"__builtins__": builtins.__dict__, "__name__": "m"}
    exec(compile(src, "m", "exec"), g)
    return g, types_fn(g)


def test_585_r10_an_undecided_class_is_never_cached_in_a_set():
    """`holds` over a set where one class is UNDECIDED (a `str`-subclass `__name__`) takes main's path for that call
    and caches nothing: when that class is then decided stale (deleted), the next call answers False."""
    from pythscribe.runtime import status as S

    g, fn = _module("class A(ValueError):\n    pass\n\n\nclass B(ValueError):\n    pass\n")
    g["B"].__name__ = _SubStr("B")
    ce = S.CustomExceptions({100: _ROW_A, 101: _ROW_B})
    ce.bind_function(fn)
    assert ce.holds((100, 101)) is True
    assert ce.holds((100, 101)) is True
    del g["B"]
    assert ce.holds((100, 101)) is False


def test_585_r10_a_class_bound_under_another_name_is_not_the_row():
    """`A = Z` where `class Z(ValueError)` has the row's shape: `raise A` raises a `Z`, not the row's class (decided by
    the exact `__name__`), so the kernel's model does not hold."""
    from pythscribe.runtime import status as S

    g, fn = _module("class Z(ValueError):\n    pass\n\n\nA = Z\n")
    ce = S.CustomExceptions({100: _ROW_A})
    ce.bind_function(fn)
    assert ce.holds((100,)) is False


def test_585_r10_a_str_subclass_class_dict_key_is_undecided_everywhere():
    """A class whose own dict holds a `str`-subclass key (a class namespace may): `_validate` cannot decide without
    reading through the key, so `holds` takes main's path (True, not a refusal); `_plain_exception_class` is
    UNDECIDED (not plain, not refused), and the bound replay predicts main's `rerun(row, Exception)`."""
    from pythscribe.runtime import status as S

    g, fn = _module("")
    g["A"] = type("A", (ValueError,), {"__module__": "m", _SubStr("x"): 1})
    assert any(type(k) is _SubStr for k in vars(g["A"]))
    ce = S.CustomExceptions({100: _ROW_A})
    ce.bind_function(fn)
    assert ce.holds((100,)) is True
    assert S._plain_exception_class(g["A"]) is S.UNDECIDED
    exp = ce.rerun_expect("f", 100, None)
    assert exp.etype is Exception and exp.ok(KeyError())


def test_585_r10_plain_exception_class_reads_the_user_part_only():
    """`_plain_exception_class`: a class constructed by BaseException's own slots is plain (the builtin tail's own
    `__new__` / `__init__` are not the user's); a user `__init__` or `__new__` is not."""
    from pythscribe.runtime import status as S

    g, _fn = _module("class A(ValueError):\n    pass\n\n\nclass I(ValueError):\n    def __init__(self, *a):\n"
                     "        pass\n\n\nclass N(ValueError):\n    def __new__(cls, *a):\n"
                     "        return ValueError.__new__(cls)\n")
    assert S._plain_exception_class(g["A"]) is True
    assert S._plain_exception_class(g["I"]) is False
    assert S._plain_exception_class(g["N"]) is False


def test_585_r10_fallback_function_returns_the_bound_function_by_its_own_name():
    """The bound function is the fallback for its own export even when its globals do not hold it."""
    from pythscribe.runtime import status as S

    g, fn = _module("")
    assert "anchor" not in g
    ce = S.CustomExceptions({100: _ROW_A})
    ce.bind_function(fn)
    assert ce.fallback_function("anchor") is fn


def test_585_r10_fallback_lookup_never_probes_a_general_globals_dict():
    """The fallback lookup of another export: a globals dict holding a `str`-subclass key whose hash collides with the
    export is never probed (its `__eq__` would run): no fallback, no call."""
    from pythscribe.runtime import status as S

    calls = []

    class K(str):
        def __hash__(self):
            return hash("other")

        def __eq__(self, o):
            calls.append("eq")
            return False

    g, fn = _module("def other():\n    return 1\n")
    g[K("zz")] = 1
    calls.clear()  # (the insertion itself compared the colliding keys)
    ce = S.CustomExceptions({100: _ROW_A})
    ce.bind_function(fn)
    assert ce.fallback_function("other") is None and calls == []


def test_585_r10_peek_global_control_probes_twice():
    """`_peek_global` (the `exc_peek_by_user_hooks` control only) is round 3's lookup: `name in ns` then `ns[name]`, so
    a colliding stateful key's `__eq__` runs twice; a namespace that is not an exact dict is not read at all."""
    from pythscribe.runtime import status as S

    calls = []

    class K(str):
        def __hash__(self):
            return hash("C0")

        def __eq__(self, o):
            calls.append("eq")
            return str.__eq__(self, o)

    g, fn = _module("")
    g[K("C0")] = ValueError
    found, v = S._peek_global(fn, "C0")
    assert found is True and v is ValueError and calls == ["eq", "eq"]

    class D(dict):
        def __contains__(self, k):
            calls.append("contains")
            return dict.__contains__(self, k)
    fn2 = types_fn(D(g))
    calls.clear()
    assert S._peek_global(fn2, "C0") == (None, None) and calls == []


def test_585_r10_merged_scalar_replays_a_decoded_exception_after_the_handler(monkeypatch):
    """R10-3 (the merge): `WasmUdf._scalar` decides on the kernel's exception AFTER its handler (main's `caught`
    pattern) and reads the kernel code from the host registry (the branch's `err_code_of`): a kernel-decoded user
    exception is replayed (`_replay_scalar`) with no attribute of it read; any other exception the authority refuses
    to route propagates as itself, with no `__context__` from the handler."""
    from types import SimpleNamespace

    from pythscribe.data import engine as E
    from pythscribe.runtime import status as S

    calls = []

    class Hooked(ValueError):
        def __getattribute__(self, n):
            calls.append(n)
            return object.__getattribute__(self, n)

    box: dict = {}

    def call(*a):
        raise box["exc"]

    k = SimpleNamespace(scalar_export="f", server=SimpleNamespace(call=call))
    udf = SimpleNamespace(name="u", fallback="python", python_fn=lambda *a: 0, _current=lambda: None,
                          _scalar_verdict=lambda key, rec: False, kernel=lambda lanes, rec=None: k)
    monkeypatch.setattr(E, "_usable_compiler_identity", lambda: None)
    replayed = []

    def replay(self, raised, data, args):
        replayed.append(raised)
        return KeyError("replayed")

    monkeypatch.setattr(E, "_replay_scalar", replay)
    decoded = Hooked("kernel")
    S.host_annotate(decoded, 100, "note")
    calls.clear()
    box["exc"] = decoded
    with pytest.raises(KeyError) as ei:
        E.WasmUdf._scalar(udf, 3, (), {})
    assert replayed == [decoded] and calls == [] and ei.value.__context__ is None

    monkeypatch.setattr(E, "offer_fallback", lambda *a, **kw: False)
    other = RuntimeError("other")
    box["exc"] = other
    with pytest.raises(RuntimeError) as ei:
        E.WasmUdf._scalar(udf, 3, (), {})
    assert ei.value is other and ei.value.__context__ is None and replayed == [decoded]
