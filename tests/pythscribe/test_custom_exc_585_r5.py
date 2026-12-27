"""#585 round 5: a class use is decided at its sink, and the host's metadata never touches the user's object.

* R5-2 (Codex r4 #1): every class statement registers (main's registry); a use the kernel models is checked, on the
  bound pip host, against the module's state before each call (`status.CustomExceptions.model_holds`: the ports of
  `LOAD_GLOBAL`, `type_call`'s `_PyType_Lookup` of `__new__` / `__init__` / `__del__`, the MRO by identity, the class
  namespace `type_new` builds); a state the model does not describe runs the export's Python function instead
  (CPython's own run). A row the compiler's closed census cannot fix carries `"live": true`; escaping a kernel on a
  host with no Python namespace it is refused loudly, never a stand-in.
* R5-3 (Codex r4 #2): `status.host_annotate` writes nothing into (and reads nothing from) an exception of a user
  class: the code is kept by identity (`status.err_code_of`). Every hook x scalar / batch / batch-rerun equals CPython.

Paired RED controls: `exc_meta_in_dict` (the round-4 write), `exc_model_check_skipped`, `exc_model_check_by_name`.
"""
from __future__ import annotations

import pytest

from conftest import gate
from pythscribe.runtime import ServerKernel, wasmtime_available
from pythscribe.runtime import abi as _abi
from pythscribe.runtime import status as S
from test_custom_exc_585 import KSRC, _bound_batch, _compile, _compile_verbose, _jit  # noqa: F401 (fixture)

RERUN_SRC = KSRC + "\n\ndef anchor():\n    pass\n\n\ndef r():\n    raise E\n"


class _Boom(RuntimeError):
    pass


def _hook_class(hook: str) -> type:
    """Codex r4 #2's class (an instance dict that is a dict subclass with hooks) and its siblings: every hook the
    round-4 annotation reached. CPython's `raise Other` runs none of them after construction."""
    def boom(*_a, **_k):
        raise _Boom("annotation ran")

    if hook in ("dict_setitem", "dict_get", "dict_contains"):
        meth = {"dict_setitem": "__setitem__", "dict_get": "get", "dict_contains": "__contains__"}[hook]
        D = type("D", (dict,), {meth: boom})

        class Other(ValueError):
            def __init__(self, *a):
                super().__init__(*a)
                self.__dict__ = D()
        return Other
    if hook == "setattr":
        return type("Other", (ValueError,), {"__setattr__": boom})
    if hook == "getattribute":
        def ga(self, n):
            if n in ("wasm_err_code", "__notes__", "__dict__", "add_note"):
                raise _Boom("annotation ran")
            return object.__getattribute__(self, n)
        return type("Other", (ValueError,), {"__getattribute__": ga})
    if hook == "add_note":
        return type("Other", (ValueError,), {"add_note": boom})
    if hook == "dict_property":
        return type("Other", (ValueError,), {"__dict__": property(boom)})
    raise AssertionError(hook)


HOOKS = ["dict_setitem", "dict_get", "dict_contains", "setattr", "getattribute", "add_note", "dict_property"]


def _obs(e: BaseException) -> tuple:
    """What a program can see of the exception, read without the user's hooks."""
    d = BaseException.__dict__["__dict__"].__get__(e)
    return (type(e).__name__, BaseException.__dict__["args"].__get__(e), dict(dict.items(d)))


def _ns(other: type) -> dict:
    ns: dict = {"__name__": "user_mod"}
    exec(compile(RERUN_SRC, "<user_mod>", "exec"), ns)  # noqa: S102
    ns["E"] = other
    return ns


def _path(path: str, ns: dict, rows, tmp_path) -> BaseException:
    if path == "scalar":
        k = ServerKernel.from_wasm(_compile(tmp_path), name="k585")
        k.exceptions.bind_function(ns["anchor"])
        try:
            k.call("f", ["list[int]", "list[int]"], [[1, 2, 3], [7, 7, 7]], read_back=[1], return_type="int")
        except BaseException as e:  # noqa: BLE001
            return e
        finally:
            k.close()
        raise AssertionError("no raise")

    def rerun(row, etype):
        try:
            ns["r"]()
        except BaseException as e:  # noqa: BLE001 -- CPython's own run of the row
            return e if isinstance(e, etype) else None
        return None
    try:
        _bound_batch(ns, rows, rerun if path == "batch_rerun" else None)
    except BaseException as e:  # noqa: BLE001
        return e
    raise AssertionError("no raise")


@pytest.fixture(scope="module")
def _rows(tmp_path_factory):
    gate(wasmtime_available(), "wasmtime-py required")
    return _abi.read_abi_section(_compile(tmp_path_factory.mktemp("rows")).read_bytes())["exceptions"]


@pytest.mark.parametrize("path", ["scalar", "batch", "batch_rerun"])
@pytest.mark.parametrize("hook", HOOKS)
def test_585_r5_host_metadata_runs_no_user_code(hook, path, _rows, tmp_path):
    """Codex r4 #2 by class: E rebound to a class with a hook; every path raises CPython's own `Other()` untouched
    (no `wasm_err_code`, no note in its dict; no hook ran). A kernel-decoded exception's code is the host's, by
    identity (`err_code_of`); the scalar lane's model check sends the call to CPython (no code)."""
    other = _hook_class(hook)
    ns = _ns(other)
    try:
        ns["r"]()
    except BaseException as e:  # noqa: BLE001
        want = _obs(e)
    got = _path(path, _ns(other) if path != "scalar" else ns, _rows, tmp_path)
    assert not isinstance(got, _Boom), got
    assert _obs(got) == want, (_obs(got), want)
    assert S.err_code_of(got) == (None if path == "scalar" else 100)


@pytest.mark.parametrize("hook", ["dict_setitem", "dict_get", "dict_contains"])
def test_585_r5_control_meta_in_dict_goes_red(hook, _rows, tmp_path, monkeypatch):
    """PAIRED RED: `exc_meta_in_dict` (round 4: the metadata written into the instance dict) runs the dict's hook."""
    gate(S._TEST_BUILD, "a test build reads PYTHSCRIBE_TEST_FAULT")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "exc_meta_in_dict")
    got = _path("batch", _ns(_hook_class(hook)), _rows, tmp_path)
    assert isinstance(got, _Boom), got  # RED


def test_585_r5_err_code_of_without_weakref_is_none():
    """A user class without `__weakref__` (`__slots__ = ()`) gets no metadata at all (CPython's object, untouched)."""
    cls = type("Slotted", (ValueError,), {"__slots__": ()})
    e = cls()
    S.host_annotate(e, 100, "n")
    assert S.err_code_of(e) is None and BaseException.__dict__["__dict__"].__get__(e) == {}
    v = ValueError()
    S.host_annotate(v, 3, "note")
    assert S.err_code_of(v) == 3 and v.__notes__ == ["note"]


def test_585_r5_registry_entry_dies_with_the_exception():
    import gc

    e = type("U", (ValueError,), {})()
    S.host_annotate(e, 101, "n")
    k = id(e)
    assert k in S._HOST_META
    del e
    gc.collect()
    assert k not in S._HOST_META


# ---- R5-2: the model check and the fallback ------------------------------------------------------------------------
# (label, the module source; every program calls `f(1)` / `f(0)`). Each is a row Codex r4 #1 named.
MODEL_SRC = {
    "identity-decorated": '''
def deco(c):
    return c


@deco
class E(ValueError):
    pass


def f(n: int) -> int:
    try:
        if n > 0:
            raise E
    except E:
        return 1
    return 0


def g(n: int) -> int:
    if n > 0:
        raise E
    return n
''',
    "two-identical": '''
class E(ValueError):
    pass


class E(ValueError):
    pass


def f(n: int) -> int:
    try:
        if n > 0:
            raise E
    except E:
        return 1
    return 0


def g(n: int) -> int:
    if n > 0:
        raise E
    return n
''',
    "computed-data": '''
def X():
    return 1


class E(ValueError):
    x = X()


def f(n: int) -> int:
    try:
        if n > 0:
            raise E
    except E:
        return 1
    return 0


def g(n: int) -> int:
    if n > 0:
        raise E
    return n
''',
    "rebound-after": '''
class E(ValueError):
    pass


def f(n: int) -> int:
    try:
        if n > 0:
            raise E
    except ValueError:
        return 1
    return 0


def g(n: int) -> int:
    if n > 0:
        raise E
    return n


E = KeyError
''',
    "redefined-other-base": '''
class E(ValueError):
    pass


def f(n: int) -> int:
    try:
        if n > 0:
            raise E
    except ValueError:
        return 1
    return 0


def g(n: int) -> int:
    if n > 0:
        raise E
    return n


class E(KeyError):
    pass
''',
    "init-member": '''
class E(ValueError):
    def __init__(self, *a):
        raise KeyError("from init")


def f(n: int) -> int:
    try:
        if n > 0:
            raise E
    except E:
        return 1
    return 0


def g(n: int) -> int:
    if n > 0:
        raise E
    return n
''',
}


def _module(src: str) -> dict:
    ns: dict = {"__name__": "user_mod"}
    exec(compile(src, "<user_mod>", "exec"), ns)  # noqa: S102
    return ns


def _outcome(call) -> tuple:
    try:
        return ("value", call())
    except BaseException as e:  # noqa: BLE001
        return ("raise", type(e).__name__, [c.__name__ for c in type(e).__mro__], e.args)


def _kernel(tmp_path, label: str):
    wasm, skipped, exports = _compile_verbose(tmp_path, MODEL_SRC[label], label)
    return wasm, skipped, exports


@pytest.mark.parametrize("label", sorted(MODEL_SRC))
def test_585_r5_every_class_use_is_admitted_and_equals_cpython(label, tmp_path):
    """Every row compiles (no `[exc-class]` / `[exc-rebind]` refusal: main ran them), and the bound pip host equals
    CPython on every call: the kernel where the module's state is its model, CPython's own run where it is not."""
    wasm, skipped, exports = _kernel(tmp_path, label)
    assert {"f", "g"} <= set(exports), skipped
    gate(wasmtime_available(), "wasmtime-py required")
    ns = _module(MODEL_SRC[label])
    k = ServerKernel.from_wasm(wasm, name=label)
    k.exceptions.bind_function(ns["f"])
    try:
        for fn in ("f", "g"):
            for n in (1, 0):
                got = _outcome(lambda: k.call(fn, ["int"], [n], return_type="int").value)
                assert got == _outcome(lambda: ns[fn](n)), (label, fn, n, got)
    finally:
        k.close()


def test_585_r5_kernel_runs_where_the_model_holds(tmp_path):
    """An identity decorator leaves the class the row describes: the check holds and the KERNEL runs (fuel is
    metered only on the kernel's own run)."""
    wasm, _s, _e = _kernel(tmp_path, "identity-decorated")
    gate(wasmtime_available(), "wasmtime-py required")
    ns = _module(MODEL_SRC["identity-decorated"])
    k = ServerKernel.from_wasm(wasm, name="deco")
    k.exceptions.bind_function(ns["f"])
    assert k.exceptions.model_holds()
    k.close()
    ns2 = _module(MODEL_SRC["rebound-after"])
    wasm2, _s, _e = _kernel(tmp_path, "rebound-after")
    k2 = ServerKernel.from_wasm(wasm2, name="reb")
    k2.exceptions.bind_function(ns2["f"])
    assert not k2.exceptions.model_holds()
    k2.close()


def _red(tmp_path, monkeypatch, fault: str, label: str) -> bool:
    gate(S._TEST_BUILD, "a test build reads PYTHSCRIBE_TEST_FAULT")
    wasm, _s, _e = _kernel(tmp_path, label)
    gate(wasmtime_available(), "wasmtime-py required")
    ns = _module(MODEL_SRC[label])
    k = ServerKernel.from_wasm(wasm, name=label)
    k.exceptions.bind_function(ns["f"])
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    try:
        return any(_outcome(lambda: k.call(fn, ["int"], [n], return_type="int").value) != _outcome(lambda: ns[fn](n))
                   for fn in ("f", "g") for n in (1, 0))
    finally:
        k.close()


@pytest.mark.parametrize("label", ["rebound-after", "redefined-other-base", "init-member"])
def test_585_r5_control_model_check_skipped_goes_red(label, tmp_path, monkeypatch):
    """PAIRED RED: `exc_model_check_skipped` runs the kernel's model whatever the module binds."""
    assert _red(tmp_path, monkeypatch, "exc_model_check_skipped", label)


def test_585_r5_control_model_check_by_name_goes_red(tmp_path, monkeypatch):
    """PAIRED RED: `exc_model_check_by_name` accepts a class of the row's NAME (a later `class E(KeyError)`)."""
    assert _red(tmp_path, monkeypatch, "exc_model_check_by_name", "redefined-other-base")


def test_585_r5_fallback_without_a_python_function_is_loud(tmp_path):
    """The model does not hold and no Python function of the export is bound: refused, never run on the model."""
    from pythscribe.decorators import WasmInternalError

    wasm, _s, _e = _kernel(tmp_path, "rebound-after")
    gate(wasmtime_available(), "wasmtime-py required")
    ns = _module(MODEL_SRC["rebound-after"])
    del ns["f"]
    k = ServerKernel.from_wasm(wasm, name="reb")
    k.exceptions.bind_function(ns["g"])
    with pytest.raises(WasmInternalError, match="no Python function"):
        k.call("f", ["int"], [1], return_type="int")
    assert _outcome(lambda: k.call("g", ["int"], [1], return_type="int").value) == _outcome(lambda: ns["g"](1))
    k.close()


def test_585_r5_decorator_binds_the_decode_to_the_decorated_function(import_source, _jit):
    """`@wasm`'s server lane (`decorators._server_capability`) binds the kernel's decode and model check to the
    decorated function's OWN module (its `__globals__`), named after the artifact's function: the namespace every
    `raise E` / `model_holds` reads. (No `@wasm` kernel carries a user-class row today -- each kernel compiles alone
    -- so the binding is pinned directly.)"""
    gate(wasmtime_available(), "wasmtime-py required for the server path")
    m = import_source("from pythscribe import wasm\n\n@wasm\ndef g5(x: int) -> int:\n    return x + 1\n", "exc585dec")
    from pythscribe import binding_of

    b = binding_of(m.g5)
    b.ensure_compiled()
    assert b.mode == "server", (b.mode, b.mode_reason)
    ce = b.server.exceptions
    assert ce.bound_function() is b.python_fn and b.python_fn.__globals__ is vars(m)
    assert ce.module_name == b.artifact.function == "g5"
    assert m.g5(2) == 3


def test_585_r5_mapping_namespace_is_never_read():
    """A namespace that is not an exact dict (its lookup is user code) is never read. Round 10 (R10-1): the check
    cannot decide without user code, so it takes main's path (the kernel's own answer: `holds` is True), as for a
    globals dict holding a non-`str` key."""
    import types

    calls = []

    class NS(dict):
        def __getitem__(self, k):
            calls.append(k)
            return dict.__getitem__(self, k)

    ns = NS(E=type("E", (IndexError,), {}))
    fn = types.FunctionType((lambda: None).__code__, ns)
    ce = S.CustomExceptions({100: ("E", ("E", "IndexError", "LookupError", "Exception", "BaseException", "object"))})
    ce.bind_function(fn)
    assert ce.model_holds() is True and calls == []


# ---- R5-2 on the hosts without a Python namespace: main's decode, plus the `live` marker -------------------------
import json  # noqa: E402
import subprocess  # noqa: E402

from conftest import REPO, gate_node  # noqa: E402
from test_custom_exc_585 import SHIM_RUNNER  # noqa: E402

LIVE_SRC = '''
def deco(c):
    return c


@deco
class E(ValueError):
    pass


class C(KeyError):
    pass


def f(n: int) -> int:
    if n > 0:
        raise E
    return n


def g(n: int) -> int:
    if n > 0:
        raise C("m")
    return n
'''
LIVE_CALLS = [("f", ["int"], [1], []), ("g", ["int"], [1], []), ("f", ["int"], [0], [])]
COPIES = ["ffi", "streamlit/wasm_component", "gradio/wasm_function/frontend"]
E_MRO = ["E", "ValueError", "Exception", "BaseException", "object"]
C_MRO = ["C", "KeyError", "LookupError", "Exception", "BaseException", "object"]


def _live_wasm(tmp_path, target: str = "wasm", fault=None):
    from test_custom_exc_585 import _earlier

    src = tmp_path / "live.ps"
    src.write_text(LIVE_SRC, encoding="utf-8")
    out = tmp_path / ("live.wasm" if target == "wasm" else "live.js")
    cmd = _earlier(fault) + ["compile", str(src), "--target", target, "-o", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr
    return tmp_path / "live.wasm"


SHIM_LIVE_RUNNER = SHIM_RUNNER.replace("ctor: e.constructor.name, args", "ctor: e.constructor.name, live: e.pyLive, args")


def _shim(tmp_path, wasm, shim):
    node = gate_node()
    js = tmp_path / "runlive.mjs"
    js.write_text(SHIM_LIVE_RUNNER % {"shim": json.dumps(shim.as_uri()), "wasm": json.dumps(str(wasm)),
                                      "calls": json.dumps(LIVE_CALLS)}, encoding="utf-8")
    r = subprocess.run([node, str(js)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _judge_js(got):
    """The JS hosts name both classes as main did (CPython's names and MROs here); only the decorated (live) row
    carries `.pyLive` (its class is the module state's at raise time, which no JS host has)."""
    assert (got[0]["name"], got[0]["message"], got[0]["mro"], got[0].get("live")) == ("E", "E", E_MRO, True), got[0]
    assert (got[1]["name"], got[1]["message"], got[1]["mro"], got[1].get("live")) == ("C", "C: m", C_MRO, None), got[1]
    assert got[2]["ok"] == 0


def _judge_shim(got):
    """Round 6 (R6-3): a shim holds no Python class, so for the decorated (`live`) row it claims none -- main's own
    generic diagnostic, byte for byte (no `.pyMro`, no `.pyLive`); the closed row keeps CPython's name and MRO."""
    assert (got[0]["name"], got[0]["message"], got[0].get("mro"), got[0].get("live")) == (
        "Exception", "Exception (custom exception, code 100)", None, None), got[0]
    assert (got[1]["name"], got[1]["message"], got[1]["mro"], got[1].get("live")) == ("C", "C: m", C_MRO, None), got[1]
    assert got[2]["ok"] == 0


def test_585_r5_live_flag_marks_only_the_unfixed_class(tmp_path):
    wasm = _live_wasm(tmp_path)
    rows = {r["name"]: r for r in _abi.read_abi_section(wasm.read_bytes())["exceptions"]}
    assert rows["E"].get("live") is True and "live" not in rows["C"], rows


@pytest.mark.parametrize("copy", COPIES)
def test_585_r6_shim_gives_mains_diagnostic_for_a_live_class(tmp_path, copy):
    _judge_shim(_shim(tmp_path, _live_wasm(tmp_path), REPO / "pythscribe" / copy / "list_buffer.mjs"))


def test_585_r6_gradio_chunk_decides_as_its_frontend_source():
    """The BUILT Gradio chunk (it imports the component's runtime, so it is read, not run): the same `live` rule as
    the frontend copy -- the row is dropped, nothing marked."""
    chunk = REPO / "pythscribe/gradio/wasm_function/backend/gradio_wasmfunction/templates/component/list_buffer-C7RwQZYS.js"
    text = chunk.read_text(encoding="utf-8")
    assert "const row = own !== void 0 && !own.live ? own : void 0;" in text and "e.pyLive" not in text


def test_585_r5_control_rows_all_closed_goes_red(tmp_path):
    """PAIRED RED (compiler): `exc_rows_all_closed` marks every row closed: the shim then fabricates the decorated
    `E` as its compile-time class (round 5's F1), which `_judge_shim` refuses."""
    wasm = _live_wasm(tmp_path, fault="exc_rows_all_closed")
    got = _shim(tmp_path, wasm, REPO / "pythscribe" / "ffi" / "list_buffer.mjs")
    assert got[0]["name"] == "E"  # RED: a class this host cannot construct, claimed
    with pytest.raises(AssertionError):
        _judge_shim(got)


def test_585_r5_shim_refuses_a_false_live_flag(tmp_path):
    from test_custom_exc_585 import _patched_section

    wasm = _live_wasm(tmp_path)

    def plant(sec):
        for r in sec["exceptions"]:
            if r["name"] == "C":
                r["live"] = False
        return sec
    bad = tmp_path / "bad.wasm"
    bad.write_bytes(_patched_section(wasm.read_bytes(), plant))
    got = _shim(tmp_path, bad, REPO / "pythscribe" / "ffi" / "list_buffer.mjs")
    assert "load_error" in got[0] and "live" in got[0]["load_error"], got
    from pythscribe.runtime import AbiMismatchError

    with pytest.raises(AbiMismatchError, match="live"):
        ServerKernel(bad.read_bytes(), name="bad")


def test_585_r5_glue_names_a_live_class_as_main_did(tmp_path):
    """The WASI glue (`bridge.rs __check_err`): the same names, MROs and `.pyLive` as the shims."""
    node = gate_node()
    _live_wasm(tmp_path, target="wasi")
    js = tmp_path / "run_glue.mjs"
    js.write_text(
        "const m = await import(%s);\nconst out = [];\n"
        "for (const [fn, types, args] of %s) {\n"
        "  try { out.push({ ok: Number(m[fn](...args)), args }); }\n"
        "  catch (e) { out.push({ name: e.name, message: e.message, code: e.code, mro: e.pyMro, live: e.pyLive, args }); }\n"
        "}\nconsole.log(JSON.stringify(out));\n" % (json.dumps((tmp_path / "live.js").as_uri()), json.dumps(LIVE_CALLS)),
        encoding="utf-8")
    r = subprocess.run([node, "--no-warnings", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    _judge_js(json.loads(r.stdout.strip().splitlines()[-1]))


def test_585_r5_glue_refuses_a_flipped_live_flag(tmp_path):
    """The glue bakes each row's flag: a section whose flag differs is not this glue's module (refused at load)."""
    from test_custom_exc_585 import _patched_section

    node = gate_node()
    w = _live_wasm(tmp_path, target="wasi")

    def plant(sec):
        for r in sec["exceptions"]:
            r.pop("live", None)
        return sec
    w.write_bytes(_patched_section(w.read_bytes(), plant))
    r = subprocess.run([node, "--no-warnings", "-e", f"import({json.dumps((tmp_path / 'live.js').as_uri())})"
                        ".then(() => console.log('LOADED'), (e) => console.log('REFUSED ' + e.message))"],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert "REFUSED" in r.stdout and "live" in r.stdout, r.stdout + r.stderr


def test_585_r6_pip_unbound_gives_mains_diagnostic_for_a_live_class(tmp_path):
    """Round 6 (R6-3): the unbound pip host holds no namespace, so it claims no class for the `live` row: main's own
    `Exception("<fn>: custom exception (WASM error code 100) raised inside the @wasm kernel")`; the closed row keeps
    the class (a stand-in of CPython's name and MRO)."""
    gate(wasmtime_available(), "wasmtime-py required")
    k = ServerKernel.from_wasm(_live_wasm(tmp_path), name="live")
    with pytest.raises(Exception) as ei:
        k.call("f", ["int"], [1], return_type="int")
    assert type(ei.value) is Exception and ei.value.args == (
        "f: custom exception (WASM error code 100) raised inside the @wasm kernel",), ei.value
    with pytest.raises(KeyError) as ei:
        k.call("g", ["int"], [1], return_type="int")
    assert type(ei.value).__name__ == "C" and "__pyths_live__" not in type(ei.value).__dict__
    k.close()


def test_585_r6_control_unbound_live_row_decoded_goes_red(tmp_path, monkeypatch):
    """PAIRED RED (host): `exc_live_row_decoded` restores round 5's decode of a `live` row (a fabricated `E()`)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "exc_live_row_decoded")
    k = ServerKernel.from_wasm(_live_wasm(tmp_path), name="live")
    with pytest.raises(BaseException) as ei:
        k.call("f", ["int"], [1], return_type="int")
    assert type(ei.value).__name__ == "E"  # RED: the class claimed
    k.close()


# ---- round 5: the model check's own rows, one per part of it (each kills a different weakening) ---------------------
_IDX_MRO = ("IndexError", "LookupError", "Exception", "BaseException", "object")


def _holds(ns_items: dict, rows: dict, live=frozenset()) -> bool:
    import types

    ns: dict = {"__name__": "user_mod", **ns_items}
    fn = types.FunctionType((lambda: None).__code__, ns)
    ce = S.CustomExceptions(rows, live=live)
    ce.bind_function(fn)
    return ce.model_holds()


_ROW_E = {100: ("E", ("E", *_IDX_MRO))}


def test_585_r5_model_holds_for_the_plain_class():
    assert _holds({"E": type("E", (IndexError,), {})}, _ROW_E) is True
    assert _holds({"E": type("E", (IndexError,), {"x": 1})}, _ROW_E) is True  # closed: plain data


def test_585_r5_model_fails_for_a_metaclass():
    """`type_call` is the call only for metaclass `type`: a metaclass `__call__` is user code."""
    class M(type):
        def __call__(cls, *a):
            raise RuntimeError("meta")

    assert _holds({"E": M("E", (IndexError,), {})}, _ROW_E) is False


def test_585_r5_model_fails_for_another_root_base():
    assert _holds({"E": type("E", (KeyError,), {})}, _ROW_E) is False


def test_585_r5_model_fails_for_a_parent_that_is_not_the_live_one():
    """`PyType_IsSubtype` reads the live MRO by identity: a `P` rebound to an equal-looking class is another class."""
    p_old = type("P", (IndexError,), {})
    rows = {100: ("P", ("P", *_IDX_MRO)), 101: ("C", ("C", "P", *_IDX_MRO))}
    c = type("C", (p_old,), {})
    assert _holds({"P": p_old, "C": c}, rows) is True
    assert _holds({"P": type("P", (IndexError,), {}), "C": c}, rows) is False


def test_585_r5_model_fails_for_a_user_construction_slot():
    """`_PyType_Lookup` of `__init__` / `__new__` / `__del__` over the MRO: the class's own and an inherited one."""
    def init(self, *a):
        raise KeyError("init")

    assert _holds({"E": type("E", (IndexError,), {"__init__": init})}, _ROW_E) is False
    assert _holds({"E": type("E", (IndexError,), {"__new__": staticmethod(lambda c, *a: None)})}, _ROW_E) is False
    p = type("P", (IndexError,), {"__del__": lambda self: None})
    rows = {100: ("P", ("P", *_IDX_MRO)), 101: ("C", ("C", "P", *_IDX_MRO))}
    assert _holds({"P": p, "C": type("C", (p,), {})}, rows) is False


def test_585_r5_model_members_closed_and_live():
    """A closed row may carry plain immutable data, never a dunder member; a live row carries nothing."""
    assert _holds({"E": type("E", (IndexError,), {"__str__": lambda self: "s"})}, _ROW_E) is False
    assert _holds({"E": type("E", (IndexError,), {"x": [1]})}, _ROW_E) is False
    assert _holds({"E": type("E", (IndexError,), {"x": 1})}, _ROW_E, live=frozenset({100})) is False


def test_585_r5_fallback_function_is_a_plain_function_of_an_exact_dict():
    import types

    class Hooked(dict):
        def __contains__(self, k):
            raise RuntimeError("contains ran")

    ns: dict = {"__name__": "user_mod", "f": len}
    anchor = types.FunctionType((lambda: None).__code__, ns)
    ce = S.CustomExceptions(_ROW_E)
    ce.bind_function(anchor)
    assert ce.fallback_function("f") is None  # a builtin is no export's Python function
    hooked = Hooked(__name__="user_mod", f=anchor)
    ce2 = S.CustomExceptions(_ROW_E)
    fn2 = types.FunctionType((lambda: None).__code__, hooked)  # (held: the binding is weak)
    ce2.bind_function(fn2)
    assert ce2.bound_function() is fn2
    assert ce2.fallback_function("f") is None  # (the namespace's lookup is user code: never run)


def test_585_r5_host_owned_needs_metaclass_type_and_an_exact_dict():
    """A builtin exception whose instance `__dict__` was replaced by a dict subclass, and a class whose metaclass
    hooks `__hash__` / `__eq__`, are not the host's: nothing is written into them, the registry keeps the code."""
    calls = []

    class D(dict):
        def __contains__(self, k):
            calls.append("contains")
            return dict.__contains__(self, k)

        def get(self, *a):
            calls.append("get")
            return dict.get(self, *a)

    e = ValueError("x")
    e.__dict__ = D()
    S.host_annotate(e, 7, "note")  # (a builtin instance is not weakly referenceable: no metadata, CPython's object)
    assert calls == [] and dict(vars(e)) == {} and S.err_code_of(e) is None

    class M(type):
        def __hash__(cls):
            calls.append("hash")
            return 1

        def __eq__(cls, other):
            calls.append("eq")
            return False

    X = M("X", (ValueError,), {})
    x = X("y")
    S.host_annotate(x, 8, "note")
    assert calls == [] and vars(x) == {} and S.err_code_of(x) == 8


def test_585_r5_engine_replay_annotates_and_checks_the_class(monkeypatch):
    """`data/engine._replay_scalar`: CPython's own exception carries the host's code (a builtin class: `.wasm_err_code`
    and the note); a CPython run that raises another class is a divergence (`WasmInternalError`), never returned."""
    from pythscribe.data import engine as E
    from pythscribe.decorators import WasmInternalError

    class U:
        name, fallback = "u", "python"

    raised = ValueError("kernel")
    S.host_annotate(raised, 41, "kernel note")

    def replay():  # (the body runs only inside an open call)
        u = U()
        with E._Run(u, "udf.scalar"):
            return E._replay_scalar(u, raised, None, ())

    def same(*a):
        raise ValueError("cpython")

    monkeypatch.setattr(E, "_oracle_fn", lambda udf: same)
    got = replay()
    assert type(got) is ValueError and got.args == ("cpython",) and S.err_code_of(got) == 41

    def other(*a):
        raise KeyError("k")

    monkeypatch.setattr(E, "_oracle_fn", lambda udf: other)
    assert type(replay()) is WasmInternalError


def test_585_r5_engine_scalar_as_batch_reads_the_host_code_first(monkeypatch):
    """`data/engine._scalar_as_batch` on the exception its batch call raised: a kernel-decoded one (the host registry)
    propagates before any attribute of it is read (no `__getattribute__` runs); another exception propagates unless
    its `reason` is one of the engine's value-domain refusals, which becomes the route's keyed refusal."""
    from types import SimpleNamespace

    from pythscribe.data import engine as E

    calls = []

    class Hooked(ValueError):
        def __getattribute__(self, n):
            calls.append(n)
            return object.__getattribute__(self, n)

    box: dict = {}

    def run_batch(*a, **k):
        raise box["exc"]

    monkeypatch.setattr(E, "run_batch", run_batch)
    monkeypatch.setattr(E, "_raw_call", lambda udf, a, kw: (lambda *x: None))
    monkeypatch.setattr(E, "_rerun", lambda g, col: None)
    udf = SimpleNamespace(name="u", fuel=None)
    k = SimpleNamespace(server=None, batch="b")

    def call():
        return E._scalar_as_batch(udf, k, None, [], (), {})

    decoded = Hooked("kernel")
    S.host_annotate(decoded, 100, "note")
    box["exc"] = decoded
    with pytest.raises(Hooked) as ei:
        call()
    assert ei.value is decoded and calls == []

    other = RuntimeError("other")
    other.reason = "not-a-domain-reason"  # type: ignore[attr-defined]
    box["exc"] = other
    with pytest.raises(RuntimeError) as ei:
        call()
    assert ei.value is other

    dom = RuntimeError("overflow")
    dom.reason = "output-int64-overflow"  # type: ignore[attr-defined]
    box["exc"] = dom
    with pytest.raises(BaseException) as ei:
        call()
    assert ei.value is not dom and getattr(ei.value, "route", None) == "scalar-batch-abi"
    assert ei.value.domain_reason == "output-int64-overflow"
