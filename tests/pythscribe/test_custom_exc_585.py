"""#585: a user exception class (code >= 100) escaping a WASM kernel is the SAME class on every host.

The module carries its custom classes in its own `pyths.abi` section (`exceptions`: code, name, CPython `__mro__`
names; `crates/pyths_codegen_wasm/src/abi.rs::exception_rows`). Every host reads those rows:
* the pip server lane (`status.CustomExceptions`): the decorated function's OWN class object (looked up at raise
  time in its module globals, as CPython's `raise E` loads it), else a stand-in subclass of the REAL builtin base;
* the browser shims (`list_buffer.mjs` x3 + the built Gradio chunk) and the npm glue: an `Error` named as the class
  with `.code` and `.pyMro` (JS has no Python class objects).

SPOTs run the shipped path against CPython 3.14.7 (`raise E` / `raise E("m")`, a subclass chain, `except <base>` on the
host, the write-back before the raise). Paired RED controls: the compiler fault `abi_exceptions_dropped` (no rows
emitted), the pip faults `exc_table_ignored` / `exc_standin_plain_exception` / `exc_namespace_ignored`, and a
malformed `exceptions` field refused at load on both readers.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, faults_pyths, gate, gate_node
from _jit_cache import new_jit_cache  # noqa: E402
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import AbiMismatchError, ServerKernel, wasmtime_available
from pythscribe.runtime import abi as _abi

SHIM = REPO / "pythscribe" / "ffi" / "list_buffer.mjs"
KSRC = '''
class E(IndexError):
    pass


class F(E):
    pass


def f(xs: list[int], out: list[int]) -> int:
    out[1] = 5
    raise E


def g(n: int) -> int:
    if n > 0:
        raise F("boom")
    return n


def h(n: int) -> int:
    try:
        if n > 0:
            raise F
    except E:
        return 1
    return 0
'''
# (fn, param types, args, read_back) -> CPython's own outcome is computed from KSRC below
CALLS = [("f", ["list[int]", "list[int]"], [[1, 2, 3], [7, 7, 7]], [1]),
         ("g", ["int"], [3], []),
         ("g", ["int"], [-2], []),
         ("h", ["int"], [4], [])]


def _pyths() -> Path:
    try:
        return Path(find_pyths())
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
        raise


def _tf_pyths() -> Path:
    return faults_pyths()


def _earlier(fault: str | None = None) -> list[str]:
    """The command of a compiler that makes a kernel for a function that raises or handles a class of its module, as an
    earlier compiler did. Today's makes none (`[exc-user-class]`, `test_own_exception_class.py`); a module compiled
    before still loads, and these tests hold what every host does with it."""
    return [str(_tf_pyths()), "--test-fault", fault or "own_exc_unchecked"]


def _compile(tmp: Path, target: str = "wasm", fault: str | None = None) -> Path:
    src = tmp / "k585.ps"
    src.write_text(KSRC, encoding="utf-8")
    out = tmp / ("k585.wasm" if target == "wasm" else "k585.js")
    cmd = _earlier(fault) + ["compile", str(src), "--target", target, "-o", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr
    return out if target == "wasm" else tmp / "k585.wasm"


def _cpython(fn, args):
    ns: dict = {}
    exec(compile(KSRC, "<k585>", "exec"), ns)  # noqa: S102 -- the oracle
    a = [list(x) if isinstance(x, list) else x for x in args]
    try:
        return ("ok", ns[fn](*a), a, None, None)
    except Exception as e:  # noqa: BLE001
        return ("err", type(e).__name__, a, e.args, [c.__name__ for c in type(e).__mro__])


def _server(wasm: Path, fault: str | None, monkeypatch):
    gate(wasmtime_available(), "wasmtime-py required")
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    k = ServerKernel.from_wasm(wasm, name="k585")
    out = []
    for fn, pt, args, rb in CALLS:
        a = [list(x) if isinstance(x, list) else x for x in args]
        try:
            r = k.call(fn, pt, a, read_back=rb, return_type="int")
            out.append(("ok", r.value, a, None, None))
        except Exception as e:  # noqa: BLE001
            out.append(("err", type(e).__name__, a, e.args, [c.__name__ for c in type(e).__mro__]))
    k.close()
    return out


def test_585_builtin_mro_table_is_cpythons():
    """The emitter's builtin MRO table (`abi.rs::BUILTIN_EXCEPTION_MRO`) and the shim's twin are CPython's
    `__mro__` names, introspected from the running oracle (never written from memory)."""
    import builtins

    rs = (REPO / "crates" / "pyths_codegen_wasm" / "src" / "abi.rs").read_text(encoding="utf-8")
    block = rs[rs.index("pub const BUILTIN_EXCEPTION_MRO"):]
    block = block[:block.index("];") + 2]
    rows = re.findall(r'\(\s*"(\w+)",\s*&\[([^\]]*)\],?\s*\)', block)
    assert len(rows) == 10, rows
    js = SHIM.read_text(encoding="utf-8")
    jblock = js[js.index("const BUILTIN_EXCEPTION_MRO = {"):]
    jblock = jblock[:jblock.index("};")]
    jrows = dict(re.findall(r'(\w+): \[([^\]]*)\]', jblock))
    for name, mro in rows:
        want = [c.__name__ for c in getattr(builtins, name).__mro__]
        assert re.findall(r'"(\w+)"', mro) == want, name
        assert re.findall(r'"(\w+)"', jrows[name]) == want, name


def test_585_section_rows(tmp_path):
    """The emitted section carries one row per class: code, name and CPython's MRO names (the classes as CPython
    builds them from the same source)."""
    sec = _abi.read_abi_section(_compile(tmp_path).read_bytes())
    ns: dict = {}
    exec(compile(KSRC, "<k585>", "exec"), ns)  # noqa: S102
    assert sec["exceptions"] == [
        {"code": 100, "name": "E", "mro": [c.__name__ for c in ns["E"].__mro__]},
        {"code": 101, "name": "F", "mro": [c.__name__ for c in ns["F"].__mro__]},
    ]
    assert list(sec)[-1] == "exports", "`exports` stays the LAST field"


def test_585_section_absent_without_custom_classes(tmp_path):
    """A module with no user class keeps its section byte for byte (no `exceptions` field)."""
    src = tmp_path / "plain.ps"
    src.write_text("def k(a: int) -> int:\n    if a < 0:\n        raise ValueError\n    return a\n", encoding="utf-8")
    r = subprocess.run([str(_pyths()), "compile", str(src), "--target", "wasm", "-o", str(tmp_path / "plain.wasm")],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert "exceptions" not in _abi.read_abi_section((tmp_path / "plain.wasm").read_bytes())


def test_585_spot_server_direct_equals_cpython(tmp_path, monkeypatch):
    """`ServerKernel` from bare bytes (no Python namespace): the stand-in classes, CPython's class NAME, MRO, args
    and write-back, and `except IndexError` on the host catches `E`."""
    got = _server(_compile(tmp_path), None, monkeypatch)
    for (fn, _pt, args, _rb), s in zip(CALLS, got):
        assert s == _cpython(fn, args), (fn, args, s)


def test_585_spot_server_standin_is_stable_and_catchable(tmp_path):
    gate(wasmtime_available(), "wasmtime-py required")
    k = ServerKernel.from_wasm(_compile(tmp_path), name="k585")
    seen = []
    for _ in range(2):
        with pytest.raises(IndexError) as ei:
            k.call("g", ["int"], [1], return_type="int")
        seen.append(type(ei.value))
        assert ei.value.wasm_err_code == 101
    assert seen[0] is seen[1], "the stand-in class is created once per kernel"
    assert issubclass(seen[0], k.exceptions._standin(100)), "F's stand-in derives from E's"
    k.close()


@pytest.fixture
def _jit(monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)


def test_585_decorator_lane_runs_cpython_for_a_user_class(import_source, _jit):
    """The `@wasm` lane compiles each kernel ALONE (`_static.kernel_source`), so a kernel raising a module class is
    refused by the compiler and runs as CPython: exact by construction (`type(e) is m.E`). Pinned so a change that
    starts compiling such a kernel must route it through the module's rows (the namespace binding below)."""
    _pyths()
    gate(wasmtime_available(), "wasmtime-py required for the server path")
    m = import_source("from pythscribe import wasm\n" + KSRC.replace("\ndef ", "\n@wasm\ndef "), "exc585")
    from pythscribe import binding_of

    b = binding_of(m.f)
    b.ensure_compiled()
    assert b.mode == "fallback" and "custom exception" in b._jit_reason, (b.mode, b._jit_reason)
    out = [7, 7, 7]
    with pytest.raises(m.E) as ei:
        m.f([1, 2, 3], out)
    assert type(ei.value) is m.E and out == [7, 5, 7]


def _ns_kernel(tmp_path, ns_src: str):
    """A ServerKernel whose rows are resolved against the globals of a function defined in `ns_src`."""
    gate(wasmtime_available(), "wasmtime-py required")
    ns: dict = {"__name__": "user_mod"}
    exec(compile(ns_src + "\ndef anchor():\n    pass\n", "<user_mod>", "exec"), ns)  # noqa: S102
    k = ServerKernel.from_wasm(_compile(tmp_path), name="k585")
    k.exceptions.bind_function(ns["anchor"])
    return k, ns


def test_585_spot_bound_namespace_raises_the_modules_own_class(tmp_path):
    """With the defining module's namespace bound, the escaping exception IS that module's class object, with
    CPython's args and the write-back before the raise."""
    k, ns = _ns_kernel(tmp_path, KSRC)
    out = [7, 7, 7]
    with pytest.raises(ns["E"]) as ei:
        k.call("f", ["list[int]", "list[int]"], [[1, 2, 3], out], read_back=[1], return_type="int")
    assert type(ei.value) is ns["E"] and ei.value.args == () and out == [7, 5, 7]
    with pytest.raises(IndexError) as ei:
        k.call("g", ["int"], [3], return_type="int")
    assert type(ei.value) is ns["F"] and ei.value.args == ("boom",)
    assert type(ei.value).__module__ == "user_mod"
    k.close()


# (label, the namespace mutation) -- each is judged against CPython running the SAME source on the SAME namespace
class _Other(IndexError):
    pass


def _ctor_returns_int(_m=None):
    return 42


REBIND = [
    ("rebound-to-another-class", lambda ns: ns.__setitem__("E", _Other)),
    ("rebound-to-a-builtin-class", lambda ns: ns.__setitem__("E", ValueError)),
    ("rebound-to-an-instance", lambda ns: ns.__setitem__("E", KeyError("held"))),
    ("rebound-to-a-non-exception", lambda ns: ns.__setitem__("E", 42)),
    ("rebound-to-a-class-returning-a-non-instance",
     lambda ns: ns.__setitem__("E", type("Q", (IndexError,), {"__new__": lambda cls: 42}))),
    ("deleted", lambda ns: ns.__delitem__("E")),
    ("deleted-but-a-builtin-of-that-name", lambda ns: (ns.__delitem__("E"),
                                                       ns.__setitem__("__builtins__", {"E": IndexError}))),
    ("call-site-rebound-to-a-function", lambda ns: ns.__setitem__("F", lambda m: ValueError(m.upper()))),
    ("call-site-rebound-to-a-non-callable", lambda ns: ns.__setitem__("F", 42)),
    ("call-site-constructor-raises", lambda ns: ns.__setitem__("F", type("R", (IndexError,), {
        "__init__": lambda self, m: (_ for _ in ()).throw(RuntimeError("ctor " + m))}))),
    ("call-site-deleted", lambda ns: ns.__delitem__("F")),
]


def _outcome(call):
    out = [7, 7, 7]
    try:
        call(out)
    except BaseException as e:  # noqa: BLE001
        return type(e), e.args, str(e), out, e
    return None, None, None, out, None


@pytest.mark.parametrize("label", [r[0] for r in REBIND])
def test_585_rebinding_is_resolved_at_raise_time_like_cpython(tmp_path, label):
    """B1 (round 2): the class is resolved at RAISE time by CPython's own steps (`LOAD_GLOBAL` then
    `Python/ceval.c:do_raise`, the CALL first for `raise F("boom")`), so every rebinding of the bound namespace
    raises exactly what CPython raises from the same source on the same namespace: the same class object (or
    CPython's `TypeError` / `NameError`), the same args and message, the write-back before the raise."""
    mutate = dict(REBIND)[label]
    k, ns = _ns_kernel(tmp_path, KSRC)
    mutate(ns)
    for fn, pt, args, rb in [("f", ["list[int]", "list[int]"], [[1, 2, 3]], [1]), ("g", ["int"], [3], [])]:
        want = _outcome(lambda out: ns[fn](*([list(a) for a in args] + [out] if fn == "f" else args)))
        got = _outcome(lambda out: k.call(fn, pt, ([list(a) for a in args] + [out]) if fn == "f" else args,
                                          read_back=rb, return_type="int"))
        assert got[:4] == want[:4], (label, fn, got[:4], want[:4])
    k.close()


def test_585_rebinding_to_a_held_instance_raises_that_object(tmp_path):
    """`raise E` where `E` names an instance raises THAT object (CPython: `do_raise` on an instance)."""
    k, ns = _ns_kernel(tmp_path, KSRC)
    held = KeyError("held")
    ns["E"] = held
    with pytest.raises(KeyError) as ei:
        k.call("f", ["list[int]", "list[int]"], [[1, 2, 3], [7, 7, 7]], read_back=[1], return_type="int")
    assert ei.value is held
    # CPython raises the held object untouched: no host annotation lands on an object the user's namespace owns
    assert not hasattr(held, "wasm_err_code")
    assert getattr(held, "__notes__", []) == []
    k.close()


def _collected_kernel(tmp_path):
    import gc

    k, ns = _ns_kernel(tmp_path, KSRC)
    del ns["anchor"]
    ns.clear()
    gc.collect()
    return k


def test_585_lost_binding_is_loud(tmp_path):
    """B1: the kernel never pins the bound function (no kernel -> module dict -> binding cycle); once the function
    is collected the class the source names at raise time is unknown, so the raise is LOUD (`WasmInternalError`),
    never a stand-in that could differ from what CPython raises."""
    from pythscribe.decorators import WasmInternalError

    k = _collected_kernel(tmp_path)
    with pytest.raises(WasmInternalError, match="was collected") as ei:
        k.call("g", ["int"], [1], return_type="int")
    # the refusal names the class the row records AND its code (`g` raises `F`)
    code = next(c for c, row in k.exceptions.rows.items() if row[0] == "F")
    assert f"the kernel raised `F` (WASM error code {code}), but" in str(ei.value), str(ei.value)
    k.close()


def test_585_control_lost_binding_standin_goes_red(tmp_path, monkeypatch):
    """PAIRED RED: the round-1 silent fallback (a lost binding decoded as the stand-in) -> an `IndexError`
    subclass reaches the caller where the shipped path is loud."""
    k = _collected_kernel(tmp_path)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "exc_lost_binding_standin")
    with pytest.raises(IndexError):
        k.call("g", ["int"], [1], return_type="int")
    k.close()


def test_585_never_bound_uses_the_standin(tmp_path):
    """A bare `ServerKernel(bytes)` was never bound: the stand-in (CPython's class name and MRO names)."""
    gate(wasmtime_available(), "wasmtime-py required")
    k = ServerKernel.from_wasm(_compile(tmp_path), name="k585")
    with pytest.raises(IndexError) as ei:
        k.call("g", ["int"], [1], return_type="int")
    assert [c.__name__ for c in type(ei.value).__mro__] == ["F", "E", "IndexError", "LookupError", "Exception",
                                                           "BaseException", "object"]
    k.close()


def test_585_control_table_ignored_goes_red(tmp_path, monkeypatch):
    """PAIRED RED: the server decode ignores the module's rows -> the pre-#585 generic `Exception`."""
    got = _server(_compile(tmp_path), "exc_table_ignored", monkeypatch)
    assert got[0][:2] == ("err", "Exception") and got[0] != _cpython(*CALLS[0][:1], CALLS[0][2])


def test_585_control_standin_without_builtin_base_goes_red(tmp_path, monkeypatch):
    """PAIRED RED: a stand-in that drops the builtin base (a name-only class) breaks the MRO the SPOT asserts."""
    got = _server(_compile(tmp_path), "exc_standin_plain_exception", monkeypatch)
    assert got[0] != _cpython(CALLS[0][0], CALLS[0][2]) and got[0][1] == "AssertionError", got[0]


def test_585_control_namespace_ignored_goes_red(tmp_path, monkeypatch):
    """PAIRED RED: never looking the class up in the bound namespace -> `type(e) is E` fails."""
    k, ns = _ns_kernel(tmp_path, KSRC)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "exc_namespace_ignored")
    with pytest.raises(IndexError) as ei:
        k.call("f", ["list[int]", "list[int]"], [[1, 2, 3], [7, 7, 7]], read_back=[1], return_type="int")
    assert type(ei.value) is not ns["E"]
    k.close()


def _compile_refused(tmp: Path, fault: str) -> str:
    """The test-faults compile of KSRC under `fault`: it must be REFUSED; returns the compiler's stderr."""
    src = tmp / "k585.ps"
    src.write_text(KSRC, encoding="utf-8")
    r = subprocess.run([str(_tf_pyths()), "--test-fault", fault, "compile", str(src), "--target", "wasm", "-o",
                        str(tmp / "k585.wasm")], capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode != 0, "the compiler published a module whose user raises have no rows"
    return r.stderr


def _rows_dropped(tmp: Path) -> Path:
    """The shipped module with its `exceptions` rows removed from the `pyths.abi` section: the module the
    `abi_exceptions_dropped` fault used to publish (round 2: the sink check refuses to publish it, so the host-side
    half of the control is planted on the section instead)."""
    wasm = _compile(tmp)
    out = tmp / "k585_norows.wasm"
    # (round 6: with its `exception_uses`, which names only codes the rows carry)
    out.write_bytes(_patched_section(wasm.read_bytes(), lambda s: {k: v for k, v in s.items()
                                                                   if k not in ("exceptions", "exception_uses")}))
    assert "exceptions" not in _abi.read_abi_section(out.read_bytes())
    return out


def test_585_control_compiler_drops_rows_goes_red(tmp_path, monkeypatch):
    """PAIRED RED (compiler side): `abi_exceptions_dropped` emits no rows. Round 2: the error-channel sink check
    (`err_ledger::check`) refuses that module at publication, naming the user raise whose code has no row; and a
    module without its rows makes the server fall back to `Exception`."""
    err = _compile_refused(tmp_path, "abi_exceptions_dropped")
    assert "[err-channel]" in err and "whose code is not 100" in err, err
    got = _server(_rows_dropped(tmp_path), None, monkeypatch)
    assert got[0][:2] == ("err", "Exception")


def _patched_section(wasm: bytes, mutate) -> bytes:
    """The module with its `pyths.abi` payload replaced by `mutate(section)` (re-encoded in place)."""
    sec = _abi.read_abi_section(wasm)
    old = json.dumps(sec, separators=(",", ":"), ensure_ascii=False).encode()
    assert old in wasm, "the section payload is the canonical JSON"
    new = json.dumps(mutate(sec), separators=(",", ":"), ensure_ascii=False).encode()
    old_sec = _abi.encode_custom_section(_abi.ABI_SECTION_NAME, old)
    assert old_sec in wasm
    return wasm.replace(old_sec, _abi.encode_custom_section(_abi.ABI_SECTION_NAME, new))


MALFORMED = {
    "code-below-100": lambda s: {**s, "exceptions": [{**s["exceptions"][0], "code": 7}] + s["exceptions"][1:]},
    "mro-wrong-builtin": lambda s: {**s, "exceptions": [{**s["exceptions"][0], "mro": ["E", "ValueError", "Exception",
                                                                                         "BaseException", "object"]},
                                                        s["exceptions"][1]]},
    "mro-not-own-name": lambda s: {**s, "exceptions": [s["exceptions"][0], {**s["exceptions"][1], "mro": ["G"]}]},
    "extra-field": lambda s: {**s, "exceptions": [{**s["exceptions"][0], "x": 1}] + s["exceptions"][1:]},
    "empty": lambda s: {**s, "exceptions": []},
    "name-not-identifier": lambda s: {**s, "exceptions": [{**s["exceptions"][0], "name": "1x",
                                                           "mro": ["1x"] + s["exceptions"][0]["mro"][1:]},
                                                          {**s["exceptions"][1], "mro": ["F", "1x"]
                                                           + s["exceptions"][1]["mro"][2:]}]},
}


@pytest.mark.parametrize("plant", sorted(MALFORMED))
def test_585_malformed_rows_refused_on_both_readers(tmp_path, plant):
    """A malformed `exceptions` field is refused at load by the pip reader AND the shim (never decoded)."""
    gate(wasmtime_available(), "wasmtime-py required")
    bad = _patched_section(_compile(tmp_path).read_bytes(), MALFORMED[plant])
    with pytest.raises(AbiMismatchError) as ei:
        ServerKernel(bad, name="bad")
    assert ei.value.field == "exceptions"
    assert str(ei.value).startswith(f"`{_abi.ABI_SECTION_NAME}` `exceptions`: "), str(ei.value)  # names the section
    p = tmp_path / "bad.wasm"
    p.write_bytes(bad)
    assert "refused" in _shim_run(p)[0]["load_error"]


SHIM_RUNNER = r'''
import * as ffi from %(shim)s;
import { readFileSync } from "node:fs";
let k;
try { k = await ffi.instantiate(readFileSync(%(wasm)s)); }
catch (e) { console.log(JSON.stringify([{ load_error: e.message }])); process.exit(0); }
const out = [];
for (const [fn, types, args, rb] of %(calls)s) {
  try { out.push({ ok: Number(ffi.call(k, fn, types, args, { returnType: "int", readBack: rb }).value), args }); }
  catch (e) { out.push({ name: e.name, message: e.message, code: e.code, mro: e.pyMro, ctor: e.constructor.name, args }); }
}
console.log(JSON.stringify(out));
'''


def _shim_run(wasm: Path, shim: Path = SHIM):
    node = gate_node()
    js = wasm.parent / "run585.mjs"
    js.write_text(SHIM_RUNNER % {"shim": json.dumps(shim.as_uri()), "wasm": json.dumps(str(wasm)),
                                 "calls": json.dumps(CALLS)}, encoding="utf-8")
    r = subprocess.run([node, str(js)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _js_equals_cpython(got):
    for (fn, _pt, args, _rb), j in zip(CALLS, got):
        c = _cpython(fn, args)
        if c[0] == "ok":
            assert j.get("ok") == c[1], (fn, j)
            continue
        msg = c[1] + (f": {c[3][0]}" if c[3] else "")
        assert (j["name"], j["message"], j["mro"], j["ctor"], j["args"]) == (c[1], msg, c[4], "Error", c[2]), (fn, j)


@pytest.mark.parametrize("copy", ["ffi", "streamlit/wasm_component", "gradio/wasm_function/frontend"])
def test_585_spot_every_shim_copy_equals_cpython(tmp_path, copy):
    """Each shim copy: the class name, CPython's `str(e)` in the `Name: msg` form, `.pyMro` == CPython's MRO, and
    the write-back before the raise."""
    _js_equals_cpython(_shim_run(_compile(tmp_path), REPO / "pythscribe" / copy / "list_buffer.mjs"))


def test_585_spot_built_gradio_chunk_carries_the_table():
    """The built Gradio chunk (build output) carries the same decode: the table reader and `pyMro`."""
    comp = REPO / "pythscribe" / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component"
    chunks = list(comp.glob("list_buffer-*.js"))
    assert len(chunks) == 1, chunks
    text = chunks[0].read_text(encoding="utf-8")
    assert "pyMro" in text and "exceptions" in text and "is not exactly {code, name, mro[, live]}" in text
    # round 6 (R6-3): a `live` row claims no class here (main's generic diagnostic); nothing is marked `.pyLive`
    assert "!own.live ? own : void 0" in text and "e.pyLive" not in text and "__pyExcLiveText" not in text
    # round 2: the repeated-key refusal and the identity (structure) parent rule are in the built chunk too
    assert "repeats the key" in text and "ambiguous" in text


def test_585_control_shim_drops_rows_goes_red(tmp_path):
    """PAIRED RED (shim): the module without its rows -> the shim's generic `Exception (custom exception, ...)`."""
    got = _shim_run(_rows_dropped(tmp_path))
    assert got[0]["name"] == "Exception" and "custom exception" in got[0]["message"]


def test_585_spot_glue_equals_cpython(tmp_path):
    """The WASI glue (`bridge.rs __check_err`): name, message, `.pyMro` from the module's own section rows."""
    node = gate_node()
    _compile(tmp_path, target="wasi")
    js = tmp_path / "run_glue.mjs"
    js.write_text(
        "const m = await import(%s);\nconst out = [];\n"
        "for (const [fn, types, args] of %s) {\n"
        "  try { out.push({ ok: Number(m[fn](...args)), args }); }\n"
        "  catch (e) { out.push({ name: e.name, message: e.message, mro: e.pyMro, ctor: e.constructor.name, args }); }\n"
        "}\nconsole.log(JSON.stringify(out));\n" % (json.dumps((tmp_path / "k585.js").as_uri()), json.dumps(CALLS)),
        encoding="utf-8")
    r = subprocess.run([node, "--no-warnings", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    _js_equals_cpython(json.loads(r.stdout.strip().splitlines()[-1]))


@pytest.mark.parametrize("plant", sorted(MALFORMED))
def test_585_malformed_rows_refused_by_the_glue(tmp_path, plant):
    """The WASI glue refuses the same malformed tables at load (its rows are checked against its own (code, name)
    pairs, then the same MRO rule), never decoding them."""
    node = gate_node()
    _compile(tmp_path, target="wasi")
    w = tmp_path / "k585.wasm"
    w.write_bytes(_patched_section(w.read_bytes(), MALFORMED[plant]))
    r = subprocess.run([node, "--no-warnings", "-e", f"import({json.dumps((tmp_path / 'k585.js').as_uri())})"
                        ".then(() => console.log('LOADED'), (e) => console.log('REFUSED ' + e.message))"],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert "REFUSED" in r.stdout and "`exceptions`" in r.stdout, r.stdout + r.stderr


def test_585_integral_float_code_is_the_same_number_on_every_reader(tmp_path):
    """JSON has one number type: `100.0` IS 100 to the JS readers, so the pip reader takes it as 100 too."""
    gate(wasmtime_available(), "wasmtime-py required")
    sec = _abi.read_abi_section(_compile(tmp_path).read_bytes())
    rows = [{**sec["exceptions"][0], "code": 100.0}] + sec["exceptions"][1:]
    assert _abi.exceptions_rows({"exceptions": rows}) == _abi.exceptions_rows(sec)


HOOK = r"""
const P = WebAssembly.Global.prototype, d = Object.getOwnPropertyDescriptor(P, "value");
globalThis.__hooks = 0;
Object.defineProperty(P, "value", { configurable: true,
  get() { globalThis.__hooks++; return d.get.call(this); }, set(v) { globalThis.__hooks++; d.set.call(this, v); } });
"""


def _hooked_run(tmp_path, shim: Path):
    node = gate_node()
    wasm = _compile(tmp_path)
    js = tmp_path / "hook585.mjs"
    # the accessor is replaced AFTER the shim loaded (a caller's later patch; the shim captured the real one)
    js.write_text(("const ffi = await import(%s);\n" + HOOK.replace("%", "%%") + "const { readFileSync } = await import('node:fs');\n"
                  "const k = await ffi.instantiate(readFileSync(%s));\nconst h0 = globalThis.__hooks;\n"
                  "try { ffi.call(k, 'g', ['int'], [3], { returnType: 'int' }); console.log('{}'); }\n"
                  "catch (e) { console.log(JSON.stringify({ name: e.name, message: e.message, mro: e.pyMro,"
                  " hooks: globalThis.__hooks - h0 })); }\n") % (json.dumps(shim.as_uri()), json.dumps(str(wasm))),
                  encoding="utf-8")
    r = subprocess.run([node, str(js)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_585_spot_settle_record_path_keeps_the_table(tmp_path):
    """A caller-replaced `WebAssembly.Global.prototype.value` sends settleCall through the per-call record
    (`__pySettleTarget`): the record carries the exports' table, and the replaced accessor is never called."""
    got = _hooked_run(tmp_path, SHIM)
    ns: dict = {}
    exec(compile(KSRC, "<k585>", "exec"), ns)  # noqa: S102
    assert got == {"name": "F", "message": "F: boom", "mro": [c.__name__ for c in ns["F"].__mro__], "hooks": 0}


def test_585_control_settle_record_without_table_goes_red(tmp_path):
    """PAIRED RED: a shim copy whose settle record does not carry the table decodes the generic `Exception`."""
    text = SHIM.read_text(encoding="utf-8")
    line = "  if (t !== undefined) __pyWMSet(__pyExcTables, s, t);\n"
    assert text.count(line) == 1
    mutant = tmp_path / "list_buffer_mutant.mjs"
    mutant.write_text(text.replace(line, ""), encoding="utf-8")
    got = _hooked_run(tmp_path, mutant)
    assert got["name"] == "Exception" and "custom exception, code 101" in got["message"], got


BUILTIN_EXC_SRC = 'def b(n: int) -> int:\n    if n > 0:\n        raise Exception("b")\n    return n\n'


def _builtin_exception_shim(tmp_path, shim: Path) -> str:
    node = gate_node()
    src = tmp_path / "b8.ps"
    src.write_text(BUILTIN_EXC_SRC, encoding="utf-8")
    subprocess.run([str(_pyths()), "compile", str(src), "--target", "wasm", "-o", str(tmp_path / "b8.wasm")],
                   check=True, capture_output=True)
    r = subprocess.run([node, "-e", "import(%s).then(async (ffi) => { const k = await ffi.instantiate(require('fs')"
                        ".readFileSync(%s)); try { ffi.call(k, 'b', ['int'], [1], { returnType: 'int' }); } "
                        "catch (e) { console.log(e.name + '|' + e.message); } })"
                        % (json.dumps(shim.as_uri()), json.dumps(str(tmp_path / "b8.wasm")))],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    return r.stdout.strip()


def test_585_spot_builtin_exception_is_not_labelled_custom(tmp_path):
    """A builtin `raise Exception("b")` (code 8) decodes as CPython's `Exception: b` (as the glue does), never as
    a custom class: only a code >= 100 without a row is `Exception (custom exception, code N)`."""
    assert _builtin_exception_shim(tmp_path, SHIM) == "Exception|Exception: b"


def test_585_control_builtin_exception_labelled_custom_goes_red(tmp_path):
    """PAIRED RED: the pre-#585 head test (`name === "Exception"`) labels the builtin code 8 a custom exception."""
    text = SHIM.read_text(encoding="utf-8")
    # the #565 merge adds `!gen` (a generated code 32..99 is never a custom row); the plant keeps it
    old = "row === undefined && !gen && code >= 100 ?"
    assert text.count(old) == 1
    mutant = tmp_path / "list_buffer_mutant.mjs"
    mutant.write_text(text.replace(old, 'row === undefined && !gen && name === "Exception" ?'), encoding="utf-8")
    assert _builtin_exception_shim(tmp_path, mutant) == "Exception|Exception (custom exception, code 8): b"


def _batch(rows, rerun):
    import struct

    from pythscribe.runtime import status as S

    rec = struct.pack("<IIIII", S.ST_RAISED, 0, 101, 0, 0) + bytes(76)
    S.read_batch_status("k", S.ST_RAISED, rec, None, 0, rerun=rerun,
                        exceptions=S.CustomExceptions(_abi.exceptions_rows({"exceptions": rows})))


def test_585_batch_rerun_returns_cpythons_own_exception(tmp_path):
    """The batch lane's rerun (CPython's own run of the row) raises the user's REAL class, never a stand-in: it is
    matched on the row's builtin ancestor and its MRO names, and returned by identity."""
    gate(wasmtime_available(), "wasmtime-py required")
    rows = _abi.read_abi_section(_compile(tmp_path).read_bytes())["exceptions"]
    ns: dict = {}
    exec(compile(KSRC, "<k585>", "exec"), ns)  # noqa: S102
    seen = []

    def rerun(row, etype):
        try:
            ns["g"](3)
        except BaseException as e:  # noqa: BLE001
            seen.append(e)
            return e if isinstance(e, etype) else None

    with pytest.raises(BaseException) as ei:
        _batch(rows, rerun)
    assert ei.value is seen[0] and type(ei.value) is ns["F"]

    # a rerun raising a DIFFERENT class (same builtin base, other MRO) is a divergence, never returned
    def other(row, etype):
        return IndexError("x")

    from pythscribe.decorators import WasmInternalError

    with pytest.raises(WasmInternalError):
        _batch(rows, other)


def test_585_control_batch_rerun_on_the_standin_goes_red(tmp_path, monkeypatch):
    """PAIRED RED: matching the rerun on the stand-in class (`_standin(code)`) loses CPython's own exception."""
    gate(wasmtime_available(), "wasmtime-py required")
    from pythscribe.decorators import WasmInternalError
    from pythscribe.runtime import status as S

    monkeypatch.setattr(S.CustomExceptions, "rerun_match", lambda self, code: (self._standin(code), self.rows[code][1]))
    rows = _abi.read_abi_section(_compile(tmp_path).read_bytes())["exceptions"]
    ns: dict = {}
    exec(compile(KSRC, "<k585>", "exec"), ns)  # noqa: S102

    def rerun(row, etype):
        try:
            ns["g"](3)
        except BaseException as e:  # noqa: BLE001
            return e if isinstance(e, etype) else None

    with pytest.raises(WasmInternalError):
        _batch(rows, rerun)


# ---------------------------------------------------------------------------------------------------------------
# B2 (round 2): the argument forms the error channel cannot carry are refused at compile time, keyed, BY NAME, and
# the function is routed (CPython / JS raise CPython's own exception). The forms are the admission code's own list
# (`emit.rs::typed_check_stmt` `StmtKind::Raise` arm); every one is a generated row here.
# ---------------------------------------------------------------------------------------------------------------
RAISE_FORMS = {
    # name: (raise statement, admitted?)
    "bare_user": ("raise E", True),
    "lit_user": ('raise E("m")', True),
    "bare_builtin": ("raise ValueError", True),
    "empty_builtin": ("raise ValueError()", True),
    "lit_builtin": ('raise ValueError("m")', True),
    "kw": ('raise ValueError(msg="m")', False),
    "starred": ('raise ValueError(*xs)', False),
    "two_args": ('raise ValueError("a", "b")', False),
    "nonlit_int": ("raise ValueError(n)", False),
    "nonlit_user": ("raise E(n)", False),
    "empty_user": ("raise E()", True),  # round 6 (R6-2): admitted, as on main
}
FORMS_SRC = "class E(ValueError):\n    pass\n\n\nxs = [1, 2]\n" + "".join(
    f"\n\ndef {name}(n: int) -> int:\n    if n < 0:\n        {stmt}\n    return n\n"
    for name, (stmt, _ok) in RAISE_FORMS.items())


def _compile_verbose(tmp: Path, src_text: str, stem: str, fault: str | None = "own_exc_unchecked"):
    """`fault=None`: the shipped compiler; otherwise the test build under `fault` (`_earlier`)."""
    src = tmp / f"{stem}.ps"
    src.write_text(src_text, encoding="utf-8")
    out = tmp / f"{stem}.wasm"
    cmd = (_earlier(fault) if fault else [str(_pyths())]) + ["compile", str(src), "--target", "wasm", "-o", str(out), "--verbose"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr
    log = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr)
    skipped = dict(re.findall(r"Skipped (\w+): (.*)", log))
    if not out.exists():  # every function routed: no module is written
        return out, skipped, []
    exports = _abi.read_abi_section(out.read_bytes())["exports"]
    return out, skipped, [e if isinstance(e, str) else e["name"] for e in exports]


def _forms_cpython(name):
    ns: dict = {}
    exec(compile(FORMS_SRC, "<forms>", "exec"), ns)  # noqa: S102
    try:
        return ns[name](-1)
    except BaseException as e:  # noqa: BLE001
        return type(e).__name__, e.args, [c.__name__ for c in type(e).__mro__]


@pytest.mark.parametrize("name", sorted(RAISE_FORMS))
def test_585_raise_argument_forms_admitted_or_routed(tmp_path, name):
    """Each form: admitted (and then the server decode == CPython) or refused with `[raise-args]`, by name, and
    absent from the module's exports (routed)."""
    wasm, skipped, exports = _compile_verbose(tmp_path, FORMS_SRC, "forms")
    if RAISE_FORMS[name][1]:
        assert name in exports and name not in skipped, (name, skipped.get(name))
        gate(wasmtime_available(), "wasmtime-py required")
        k = ServerKernel.from_wasm(wasm, name="forms")
        try:
            k.call(name, ["int"], [-1], return_type="int")
            raise AssertionError("no raise")
        except AssertionError:
            raise
        except BaseException as e:  # noqa: BLE001
            got = (type(e).__name__, e.args, [c.__name__ for c in type(e).__mro__])
        k.close()
        assert got == _forms_cpython(name), (name, got)
    else:
        assert name not in exports, name
        assert skipped.get(name, "").startswith("[raise-args]"), (name, skipped.get(name))
        # the keyed reason names the form (each arm of the admission, not only the refusal)
        assert f"with {RAISE_FORM_REASON[name]} is not supported" in skipped[name], (name, skipped[name])


RAISE_FORM_REASON = {"kw": "a keyword argument", "starred": "a starred argument", "two_args": "more than one argument",
                     "nonlit_int": "an argument that is not a str literal",
                     "nonlit_user": "an argument that is not a str literal"}


def test_585_control_raise_args_admitted_goes_red(tmp_path):
    """PAIRED RED: the compiler fault `raise_args_admitted` (the round-1 admission) compiles the refused forms, and
    the exception reaches the host with args that differ from CPython's."""
    wasm, skipped, exports = _compile_verbose(tmp_path, FORMS_SRC, "forms", fault="raise_args_admitted")
    refused = [n for n, (_s, ok) in RAISE_FORMS.items() if not ok]
    gate(wasmtime_available(), "wasmtime-py required")
    k = ServerKernel.from_wasm(wasm, name="forms")
    diverged = []
    for name in refused:
        if name not in exports:
            continue
        try:
            k.call(name, ["int"], [-1], return_type="int")
            got = "no raise"
        except BaseException as e:  # noqa: BLE001
            got = (type(e).__name__, e.args, [c.__name__ for c in type(e).__mro__])
        if got != _forms_cpython(name):
            diverged.append(name)
    k.close()
    assert {"two_args", "nonlit_int"} <= set(diverged), (diverged, exports)


# ---------------------------------------------------------------------------------------------------------------
# B3 (round 2): a repeated key anywhere in the `pyths.abi` JSON is refused by EVERY reader (pip, the three shim
# copies + the built Gradio chunk, the WASI glue); `exceptions: null` is refused by every reader too.
# ---------------------------------------------------------------------------------------------------------------
def _canon(sec) -> bytes:
    return json.dumps(sec, separators=(",", ":"), ensure_ascii=False).encode()


def _patched_raw(wasm: bytes, mutate_text) -> bytes:
    """The module with its `pyths.abi` payload TEXT replaced by `mutate_text(text)` (repeated keys cannot be
    written through `json.dumps`)."""
    old = _canon(_abi.read_abi_section(wasm))
    new = mutate_text(old.decode()).encode()
    assert new != old
    old_sec = _abi.encode_custom_section(_abi.ABI_SECTION_NAME, old)
    assert old_sec in wasm
    return wasm.replace(old_sec, _abi.encode_custom_section(_abi.ABI_SECTION_NAME, new))


DUP_KEYS = {
    # the table repeated: the LAST wins under a plain parse (a table no other reader sees)
    "exceptions-twice": lambda t: t.replace('"exceptions":', '"exceptions":[{"code":100,"name":"E","mro":["E",'
                                             '"ValueError","Exception","BaseException","object"]}],"exceptions":', 1),
    # the first copy null, the second the real table
    "exceptions-null-then-table": lambda t: t.replace('"exceptions":', '"exceptions":null,"exceptions":', 1),
    # a key repeated INSIDE a row (the code the JS reader and a lossy reader would disagree on)
    "code-twice-in-a-row": lambda t: t.replace('{"code":100,', '{"code":101,"code":100,', 1),
    # a key repeated outside the table
    "exports-twice": lambda t: t.replace('"exports":', '"exports":[],"exports":', 1),
}
# the key each plant repeats: the refusal names it (`_DuplicateKey.key` -> `AbiMismatchError.actual`)
DUP_KEY_OF = {"exceptions-twice": "exceptions", "exceptions-null-then-table": "exceptions",
              "code-twice-in-a-row": "code", "exports-twice": "exports"}
NULL_TABLE = lambda t: re.sub(r'"exceptions":\[.*?\]\}\],', '"exceptions":null,', t, count=1)  # noqa: E731


def _js_load(wasm_path: Path, shim: Path) -> str:
    node = gate_node()
    r = subprocess.run([node, "-e", "import(%s).then(async (ffi) => { try { await ffi.instantiate(require('fs')"
                        ".readFileSync(%s)); console.log('LOADED'); } catch (e) { console.log('REFUSED ' + e.message);"
                        " } })" % (json.dumps(shim.as_uri()), json.dumps(str(wasm_path)))],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _glue_load(tmp_path: Path, mutate_text, fault: str | None = None) -> str:
    node = gate_node()
    _compile(tmp_path, target="wasi", fault=fault)
    w = tmp_path / "k585.wasm"
    w.write_bytes(_patched_raw(w.read_bytes(), mutate_text))
    r = subprocess.run([node, "--no-warnings", "-e", f"import({json.dumps((tmp_path / 'k585.js').as_uri())})"
                        ".then(() => console.log('LOADED'), (e) => console.log('REFUSED ' + e.message))"],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    return r.stdout.strip()


SHIM_COPIES = ["ffi", "streamlit/wasm_component", "gradio/wasm_function/frontend"]


@pytest.mark.parametrize("plant", sorted(DUP_KEYS))
def test_585_repeated_key_refused_by_every_reader(tmp_path, plant):
    gate(wasmtime_available(), "wasmtime-py required")
    bad = _patched_raw(_compile(tmp_path).read_bytes(), DUP_KEYS[plant])
    with pytest.raises(AbiMismatchError) as ei:
        ServerKernel(bad, name="bad")
    assert ei.value.field == "section" and "repeats the key" in str(ei.value)
    assert ei.value.actual == DUP_KEY_OF[plant] and f"repeats the key {DUP_KEY_OF[plant]!r}" in str(ei.value)
    p = tmp_path / "bad.wasm"
    p.write_bytes(bad)
    for copy in SHIM_COPIES:
        out = _js_load(p, REPO / "pythscribe" / copy / "list_buffer.mjs")
        assert out.startswith("REFUSED") and "repeats the key" in out, (copy, out)
    out = _glue_load(tmp_path / "glue", DUP_KEYS[plant]) if (tmp_path / "glue").mkdir() is None else None
    assert out.startswith("REFUSED") and "repeats the key" in out, out


def test_585_null_table_refused_by_every_reader(tmp_path):
    """`exceptions: null` is NOT "no table": pip and every JS reader refuse it alike (absent is the only no-table)."""
    gate(wasmtime_available(), "wasmtime-py required")
    bad = _patched_raw(_compile(tmp_path).read_bytes(), NULL_TABLE)
    assert _abi.read_abi_section(bad)["exceptions"] is None
    with pytest.raises(AbiMismatchError) as ei:
        ServerKernel(bad, name="bad")
    assert ei.value.field == "exceptions"
    assert str(ei.value).startswith(f"`{_abi.ABI_SECTION_NAME}` `exceptions`: "), str(ei.value)  # names the section
    p = tmp_path / "bad.wasm"
    p.write_bytes(bad)
    for copy in SHIM_COPIES:
        out = _js_load(p, REPO / "pythscribe" / copy / "list_buffer.mjs")
        assert out.startswith("REFUSED") and "`exceptions`" in out, (copy, out)
    (tmp_path / "glue").mkdir()
    out = _glue_load(tmp_path / "glue", NULL_TABLE)
    assert out.startswith("REFUSED") and "`exceptions`" in out, out


def test_585_control_pip_lossy_parse_goes_red(tmp_path, monkeypatch):
    """PAIRED RED (pip): the round-1 lossy parse (`abi_dup_keys_ignored`) loads the repeated-key module."""
    gate(wasmtime_available(), "wasmtime-py required")
    bad = _patched_raw(_compile(tmp_path).read_bytes(), DUP_KEYS["exceptions-twice"])
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "abi_dup_keys_ignored")
    ServerKernel(bad, name="bad").close()  # loads: the RED the shipped reader refuses


def test_585_control_shim_lossy_parse_goes_red(tmp_path):
    """PAIRED RED (shim): a copy without the repeated-key scan loads the same module."""
    text = SHIM.read_text(encoding="utf-8")
    call = "const dup = __pyJsonDupKey(text);"
    assert text.count(call) == 1, "the scan is called once, in readAbiSection"
    mutant = tmp_path / "list_buffer_mutant.mjs"
    mutant.write_text(text.replace(call, "const dup = null;"), encoding="utf-8")
    bad = tmp_path / "bad.wasm"
    bad.write_bytes(_patched_raw(_compile(tmp_path).read_bytes(), DUP_KEYS["exceptions-twice"]))
    assert _js_load(bad, mutant) == "LOADED"


def test_585_control_glue_lossy_parse_goes_red(tmp_path):
    """PAIRED RED (glue): the compiler fault `glue_dup_keys_ignored` emits a glue without the scan -> it loads the
    repeated-key module the shipped glue refuses."""
    out = _glue_load(tmp_path, DUP_KEYS["exports-twice"], fault="glue_dup_keys_ignored")
    assert out == "LOADED", out


def test_585_plain_module_glue_refuses_repeated_keys_too(tmp_path):
    """A module WITHOUT user classes: its glue refuses a repeated key as pip and the shim do (every reader)."""
    node = gate_node()
    src = tmp_path / "plain.ps"
    src.write_text("def k(a: int) -> int:\n    if a < 0:\n        raise ValueError\n    return a\n", encoding="utf-8")
    r = subprocess.run([str(_pyths()), "compile", str(src), "--target", "wasi", "-o", str(tmp_path / "plain.js")],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    w = tmp_path / "plain.wasm"
    w.write_bytes(_patched_raw(w.read_bytes(), lambda t: t.replace('"abi":', '"abi":0,"abi":', 1)))
    r = subprocess.run([node, "--no-warnings", "-e", f"import({json.dumps((tmp_path / 'plain.js').as_uri())})"
                        ".then(() => console.log('LOADED'), (e) => console.log('REFUSED ' + e.message))"],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert "REFUSED" in r.stdout and "repeats the key" in r.stdout, r.stdout + r.stderr
    with pytest.raises(AbiMismatchError):
        ServerKernel(w.read_bytes(), name="plain")


def test_585_dup_key_scanner_agrees_with_pythons_parser():
    """The JS scanner (`__pyJsonDupKey`) and the pip hook find the same repeated key on adversarial JSON
    (escapes, nesting, keys equal after unescaping, strings that look like keys)."""
    node = gate_node()
    cases = ['{"a":1,"a":2}', '{"a":1,"\\u0061":2}', '{"a":{"b":1},"b":2}', '{"a":[{"b":1,"b":2}]}',
             '{"a":"\\"a\\":","b":1}', '{"x":{"y":{"z":1,"z":2}}}', '{"a":[1,{"a":2}],"a2":3}', '{}',
             '{"a\\\\":1,"a\\\\":2}', '{"k":[],"k ":1}']
    js = ("import { __pyJsonDupKey } from %s;\nconsole.log(JSON.stringify(%s.map((t) => __pyJsonDupKey(t))));"
          % (json.dumps(SHIM.as_uri()), json.dumps(cases)))
    r = subprocess.run([node, "--input-type=module", "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)

    def py(t):
        try:
            json.loads(t, object_pairs_hook=_abi._no_duplicate_keys)
            return None
        except _abi._DuplicateKey as e:
            assert e.key == e.args[0], (e.key, e.args)
            return e.key
    assert got == [py(t) for t in cases], (got, [py(t) for t in cases])


# ---------------------------------------------------------------------------------------------------------------
# B4 (round 2): a user class that SHADOWS a builtin exception name (`class ValueError(ValueError)`) and a class
# deriving from it: rows identified by identity (structure) on every reader, never by name; a raise / handler of the
# shadowed name itself is routed with `[exc-shadow]`. Every builtin name the compiler knows is a row.
# ---------------------------------------------------------------------------------------------------------------
SHADOW_NAMES = ["ValueError", "TypeError", "IndexError", "KeyError", "ZeroDivisionError", "AssertionError",
                "RuntimeError", "Exception", "OverflowError", "AttributeError", "BaseException", "ArithmeticError",
                "LookupError"]


def _shadow_src(n: str) -> str:
    return (f"class {n}({n}):\n    pass\n\n\nclass G({n}):\n    pass\n\n\n"
            f"def r(n: int) -> int:\n    if n < 0:\n        raise G(\"m\")\n    return n\n\n\n"
            f"def s(n: int) -> int:\n    if n < 0:\n        raise {n}\n    return n\n\n\n"
            f"def t(n: int) -> int:\n    try:\n        if n < 0:\n            raise G\n    except {n}:\n"
            f"        return 1\n    return 0\n")


def _shadow_cpython(n: str):
    ns: dict = {"__name__": "shadow_mod"}
    exec(compile(_shadow_src(n) + "\ndef anchor():\n    pass\n", "<shadow>", "exec"), ns)  # noqa: S102
    return ns


@pytest.mark.parametrize("n", SHADOW_NAMES)
def test_585_shadowing_a_builtin_name(tmp_path, n):
    """Per builtin name: either the deriving class's raise is compiled and EVERY reader decodes CPython's class
    (name, MRO names; the bound pip decode the module's own object), or it is routed; the raise and the handler of
    the shadowed name itself are always routed with `[exc-shadow]` (never raised / caught as the builtin)."""
    wasm, skipped, exports = _compile_verbose(tmp_path, _shadow_src(n), "shadow")
    assert "s" not in exports and skipped["s"].startswith("[exc-shadow]"), skipped.get("s")
    assert "t" not in exports, skipped.get("t")
    ns = _shadow_cpython(n)
    if "r" not in exports:
        assert "not supported" in skipped["r"], skipped.get("r")  # a base the channel has no code for: routed
        return
    mro = [c.__name__ for c in ns["G"].__mro__]
    rows = _abi.read_abi_section(wasm.read_bytes())["exceptions"]
    assert rows == [{"code": 100, "name": n, "mro": [c.__name__ for c in ns[n].__mro__]},
                    {"code": 101, "name": "G", "mro": mro}], rows
    gate(wasmtime_available(), "wasmtime-py required")
    k = ServerKernel.from_wasm(wasm, name="shadow")
    with pytest.raises(BaseException) as ei:
        k.call("r", ["int"], [-1], return_type="int")
    assert [c.__name__ for c in type(ei.value).__mro__] == mro and ei.value.args == ("m",)
    assert isinstance(ei.value, getattr(__import__("builtins"), n)), "the builtin base is the REAL builtin"
    k.exceptions.bind_function(ns["anchor"])
    with pytest.raises(BaseException) as ei:
        k.call("r", ["int"], [-1], return_type="int")
    assert type(ei.value) is ns["G"] and ei.value.args == ("m",)
    k.close()
    calls = json.dumps([["r", ["int"], [-1], []]])
    for copy in SHIM_COPIES:
        node = gate_node()
        js = tmp_path / "shadow_run.mjs"
        js.write_text(SHIM_RUNNER.replace("%(calls)s", calls) % {
            "shim": json.dumps((REPO / "pythscribe" / copy / "list_buffer.mjs").as_uri()),
            "wasm": json.dumps(str(wasm))}, encoding="utf-8")
        r = subprocess.run([node, str(js)], capture_output=True, text=True, encoding="utf-8", timeout=120)
        j = json.loads(r.stdout.strip().splitlines()[-1])[0]
        assert (j.get("name"), j.get("mro"), j.get("message")) == ("G", mro, "G: m"), (copy, j)


def test_585_control_parent_by_name_goes_red(tmp_path, monkeypatch):
    """PAIRED RED (pip): the round-1 reader found a row's parent by NAME -- for `class ValueError(ValueError)` +
    `class G(ValueError)` it picks the wrong parent, so the decode no longer equals CPython's MRO (or refuses)."""
    wasm, _s, exports = _compile_verbose(tmp_path, _shadow_src("ValueError"), "shadow")
    assert "r" in exports
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "abi_exc_parent_by_name")
    want = [c.__name__ for c in _shadow_cpython("ValueError")["G"].__mro__]
    try:
        k = ServerKernel.from_wasm(wasm, name="shadow")
    except AbiMismatchError:
        return  # refused at load: also RED (the shipped reader loads and decodes it)
    with pytest.raises(BaseException) as ei:
        k.call("r", ["int"], [-1], return_type="int")
    k.close()
    assert [c.__name__ for c in type(ei.value).__mro__] != want


def test_585_control_shadow_admitted_goes_red(tmp_path, monkeypatch):
    """PAIRED RED (compiler): `exc_shadow_admitted` compiles `raise ValueError` where the module's `ValueError` is
    its own class -> the host gets the BUILTIN `ValueError`, not CPython's user class."""
    wasm, skipped, exports = _compile_verbose(tmp_path, _shadow_src("ValueError"), "shadow", fault="exc_shadow_admitted")
    assert "s" in exports, skipped.get("s")
    gate(wasmtime_available(), "wasmtime-py required")
    k = ServerKernel.from_wasm(wasm, name="shadow")
    with pytest.raises(BaseException) as ei:
        k.call("s", ["int"], [-1], return_type="int")
    k.close()
    want = [c.__name__ for c in _shadow_cpython("ValueError")["ValueError"].__mro__]
    assert [c.__name__ for c in type(ei.value).__mro__] != want


# ---- #585 round 3 ------------------------------------------------------------------------------------------------
CTOR_SRC = '''
class E(IndexError):
    pass


def f(n: int) -> int:
    raise E("m")


def g(n: int) -> int:
    raise E
'''


def _ctor_ns(binding: str):
    """A namespace where `E` names a COUNTING binding (`ns['calls']` counts constructor calls)."""
    ns: dict = {"__name__": "ctor", "calls": 0}
    exec(compile(CTOR_SRC + "\ndef anchor():\n    pass\n", "<ctor>", "exec"), ns)  # noqa: S102 -- the oracle

    def bump():
        ns["calls"] += 1
        return ns["calls"]
    if binding == "factory":  # Codex r2 #1
        ns["E"] = lambda *a: ValueError(str(bump()))
    elif binding == "new-other-type":  # `_PyErr_SetObject` normalizes: CPython calls the class twice
        ns["E"] = type("E", (IndexError,), {"__new__": lambda c, *a: (bump(), KeyError("o"))[1]})
    elif binding == "init-counting":
        ns["E"] = type("E", (IndexError,), {"__init__": lambda self, *a: (bump(), IndexError.__init__(self, *a))[1]})
    return ns


def _ctor_batch(ns, fn: str, msg, with_rerun: bool):
    import struct

    from pythscribe.runtime import status as S

    ce = S.CustomExceptions({100: ("E", ("E", "IndexError", "LookupError", "Exception", "BaseException", "object"))})
    ce.bind_function(ns["anchor"])
    rec = struct.pack("<IIIII", S.ST_RAISED, 0, 100, 0, 0) + bytes(76)

    def rerun(row, etype):
        try:
            ns[fn](1)
        except BaseException as e:  # noqa: BLE001 -- CPython's own run of the row
            return e if isinstance(e, etype) else None
        return None
    try:
        S.read_batch_status(fn, S.ST_RAISED, rec, None, 0, kernel_message=msg, rerun=rerun if with_rerun else None,
                            exceptions=ce)
    except BaseException as e:  # noqa: BLE001
        return [c.__name__ for c in type(e).__mro__], e.args
    return None, None


@pytest.mark.parametrize("binding", ["factory", "new-other-type", "init-counting"])
@pytest.mark.parametrize("fn,msg", [("f", "m"), ("g", None)])
def test_585_r3_one_construction_per_raise_on_every_batch_path(binding, fn, msg):
    """Round 3 (Codex r2 #1): the raise runs ONCE -- by the rerun on the rerun path (the decode only predicts,
    `CustomExceptions.rerun_expect`), by the decode without one -- so the exception and the number of constructor
    calls equal CPython's own raise on the same namespace."""
    ns = _ctor_ns(binding)
    try:
        ns[fn](1)
    except BaseException as e:  # noqa: BLE001
        want = ([c.__name__ for c in type(e).__mro__], e.args, ns["calls"])
    for with_rerun in (True, False):
        ns = _ctor_ns(binding)
        got = _ctor_batch(ns, fn, msg, with_rerun)
        assert (*got, ns["calls"]) == want, (binding, fn, with_rerun)


def test_585_r3_control_rerun_path_constructing_twice_goes_red(monkeypatch):
    """PAIRED RED: the round-2 rerun arm (the decode RUNS the raise to learn the type, then the rerun runs it again)
    gives Codex's `ValueError('2')`."""
    from pythscribe.runtime import status as S

    def twice(self, fn_label, code, msg):
        got = self.raise_time(fn_label, code, msg)  # the round-2 executor before the rerun
        if got is None:
            return None
        if isinstance(got[0], Exception) and type(got[0]).__name__ == "WasmInternalError":
            return got[0]
        t = type(got[0])
        return S.RerunExpect(t, lambda e: type(e) is t)
    monkeypatch.setattr(S.CustomExceptions, "rerun_expect", twice)
    ns = _ctor_ns("factory")
    assert _ctor_batch(ns, "f", "m", True)[1] == ("2",) and ns["calls"] == 2


def test_585_r3_normalization_failure_note_like_cpython(tmp_path):
    """`Python/errors.c:_PyErr_SetObject`: a `__new__` returning another type is normalized by calling the class
    again with the instance; a failure carries CPython's note."""
    from pythscribe.runtime import status as S

    calls = []

    def new(c, *a):
        calls.append(a)
        if len(calls) == 1:
            return KeyError("o")
        raise ValueError("second")
    cls = type("C", (IndexError,), {"__new__": new})
    try:
        raise cls
    except BaseException as e:  # noqa: BLE001 -- CPython's own
        want = (type(e), e.args, getattr(e, "__notes__", None), len(calls))
    calls.clear()
    got, _fresh = S._do_raise(cls)
    assert (type(got), got.args, getattr(got, "__notes__", None), len(calls)) == want


SCOPE_SRC = '''
class E(IndexError):
    pass


def f(n: int, E: int) -> int:
    if n > 0:
        raise E
    return n
'''


def test_585_r3_local_raise_name_is_routed_and_equal_to_cpython(tmp_path):
    """Round 3 (Codex r2 #2): a raise operand bound in the function is refused `[exc-scope]` (CPython reads the
    local, `TypeError: exceptions must derive from BaseException`); it never reaches the `LOAD_GLOBAL` decode."""
    _wasm, skipped, exports = _compile_verbose(tmp_path, SCOPE_SRC, "scope")
    assert "f" not in exports and skipped["f"].startswith("[exc-scope]"), skipped


SHIPPED_KEYS = {
    # key: (program, the function refused with it); each compiled by the SHIPPED pyths, not the test build
    "[raise-args]": (FORMS_SRC, "two_args"),
    "[exc-shadow]": (_shadow_src("ValueError"), "s"),
    "[exc-scope]": (SCOPE_SRC, "f"),
}


@pytest.mark.parametrize("key", sorted(SHIPPED_KEYS))
def test_585_the_three_refusal_keys_on_the_shipped_compiler(tmp_path, key):
    """`[raise-args]`, `[exc-shadow]` and `[exc-scope]` as the shipped compiler gives them (the rows above that read
    them compile a kernel as an earlier compiler did, under `own_exc_unchecked`)."""
    src, fn = SHIPPED_KEYS[key]
    _wasm, skipped, exports = _compile_verbose(tmp_path, src, "k", fault=None)
    assert fn not in exports and skipped.get(fn, "").startswith(key), (fn, skipped.get(fn))


def test_585_r3_control_scope_admitted_goes_red(tmp_path):
    """PAIRED RED (compiler): `exc_scope_admitted` compiles it, and the bound decode raises the GLOBAL class where
    CPython raises the local's TypeError."""
    wasm, skipped, exports = _compile_verbose(tmp_path, SCOPE_SRC, "scope", fault="exc_scope_admitted")
    assert "f" in exports, skipped
    gate(wasmtime_available(), "wasmtime-py required")
    ns: dict = {"__name__": "scope"}
    exec(compile(SCOPE_SRC + "\ndef anchor():\n    pass\n", "<scope>", "exec"), ns)  # noqa: S102
    k = ServerKernel.from_wasm(wasm, name="scope")
    k.exceptions.bind_function(ns["anchor"])
    with pytest.raises(BaseException) as ei:
        k.call("f", ["int", "int"], [1, 3], return_type="int")
    k.close()
    with pytest.raises(TypeError):
        ns["f"](1, 3)
    assert type(ei.value) is ns["E"]  # not CPython's TypeError: RED


CLASS_SRC = '''
class E(IndexError, ValueError):
    pass


def f(n: int) -> int:
    if n > 0:
        raise E
    return n
'''


def test_585_r5_two_base_class_runs_as_cpython(tmp_path):
    """Round 5 (Codex r4 #1): a class the row's single-base chain does not describe (two bases) is ADMITTED (main ran
    it); its row is `live` (the closed census cannot fix it). Bound, the model check sees the MRO differ and the call
    is CPython's own (an `IndexError` AND a `ValueError`). Unbound (no Python namespace) the escape claims no class
    (round 6, R6-3): main's own generic diagnostic."""
    wasm, skipped, exports = _compile_verbose(tmp_path, CLASS_SRC, "cls")
    assert "f" in exports, skipped
    rows = _abi.read_abi_section(wasm.read_bytes())["exceptions"]
    assert [r.get("live") for r in rows] == [True], rows
    gate(wasmtime_available(), "wasmtime-py required")
    k = ServerKernel.from_wasm(wasm, name="cls")
    with pytest.raises(Exception) as ei:
        k.call("f", ["int"], [1], return_type="int")
    assert type(ei.value) is Exception and "custom exception (WASM error code 100)" in str(ei.value)
    assert k.call("f", ["int"], [-1], return_type="int").value == -1
    k.close()
    ns: dict = {"__name__": "user_mod"}
    exec(compile(CLASS_SRC + "\ndef anchor():\n    pass\n", "<user_mod>", "exec"), ns)  # noqa: S102
    k = ServerKernel.from_wasm(wasm, name="cls")
    k.exceptions.bind_function(ns["anchor"])
    with pytest.raises(BaseException) as ei:
        k.call("f", ["int"], [1], return_type="int")
    assert type(ei.value) is ns["E"] and isinstance(ei.value, ValueError)
    k.close()


from pythscribe.runtime import status as _S  # noqa: E402

S = _S


def _cpython_raise(value):
    """What CPython's own `raise value` raises (type name, args or TypeError text, notes)."""
    try:
        raise value
    except BaseException as e:  # noqa: BLE001
        return _obs(e)


def _obs(e):
    return (type(e).__name__, str(e) if isinstance(e, TypeError) else tuple(map(repr, e.args)),
            getattr(e, "__notes__", None))


def _norm_class(kind):
    class Bad(Exception):
        def __repr__(self):
            raise RuntimeError("no repr")

    class E(Exception):
        def __new__(cls, *a):
            if not a:
                return Bad("y") if kind == "badrepr" else ValueError("x")
            if kind == "nonexc":
                return 5
            if kind == "ok":
                return Exception.__new__(cls, *a)
            raise KeyError("second")

    return E


@pytest.mark.parametrize("kind", ["nonexc", "badrepr", "raises", "ok"])
def test_585_r3_normalization_arms_equal_cpython(kind):
    """`Python/errors.c:_PyErr_SetObject` normalization of an instance that is not of the raised class, every arm:
    the second call returns a non-exception (TypeError + note), raises (its exception + note), succeeds (the
    normalized instance); a failing `repr` of the first instance gives `get_normalization_failure_note`'s
    `args=<unknown>`."""
    want = _cpython_raise(_norm_class(kind))
    got, fresh = S._do_raise(_norm_class(kind))
    assert _obs(got) == want and fresh is True


def test_585_r3_rerun_expect_runs_no_user_code_on_a_mapping_namespace():
    """`rerun_expect` never calls a namespace that is not an exact dict (`_PyDict_LoadGlobal` is exact-dict only; a
    dict subclass's lookup is user code): its prediction is then 'any exception' (only the rerun decides). A code the
    module has no row for predicts nothing (None)."""
    import types

    calls = []

    class NS(dict):
        def __getitem__(self, k):
            calls.append(k)
            return dict.__getitem__(self, k)

        def __contains__(self, k):
            calls.append(k)
            return dict.__contains__(self, k)

    ns = NS(E=IndexError)
    fn = types.FunctionType((lambda: None).__code__, ns)
    ce = S.CustomExceptions({100: ("E", ("E", "IndexError", "LookupError", "Exception", "BaseException", "object"))})
    ce.bind_function(fn)
    exp = ce.rerun_expect("f", 100, None)
    # round 10: an undecidable namespace takes main's path (`rerun(row, Exception)`, whatever it raised accepted)
    assert exp.etype is Exception and exp.ok(KeyError()) and exp.held is None
    assert calls == []
    assert ce.rerun_expect("f", 999, None) is None


def test_585_r3_peek_global_skips_an_absent_builtins():
    """`_peek_global` on an object with `__globals__` but no `__builtins__` reads the globals only."""
    from types import SimpleNamespace

    assert S._peek_global(SimpleNamespace(__globals__={"E": 1}), "E") == (True, 1)
    assert S._peek_global(SimpleNamespace(__globals__={}), "E") == (False, None)


# ---- round 4: the host annotation runs no user code (Codex r3 #3) ------------------------------------------------
class _NoteHostile(ValueError):
    """`add_note` / `__setattr__` overridden: CPython's raise never calls either."""

    def add_note(self, note):
        raise RuntimeError("annotation ran")

    def __setattr__(self, k, v):
        raise RuntimeError("setattr ran")


def _hostile_outcome(call):
    try:
        call()
    except BaseException as e:  # noqa: BLE001
        return type(e), e.args
    return None, None


def test_585_r4_host_note_runs_no_user_code_scalar(tmp_path):
    """The scalar server lane raises CPython's `_NoteHostile()` (the rebound class), carrying the host note in its
    `__notes__` and `.wasm_err_code` without calling the class's `add_note` / `__setattr__`."""
    k, ns = _ns_kernel(tmp_path, KSRC)
    ns["E"] = _NoteHostile
    want = _hostile_outcome(lambda: ns["f"]([1, 2, 3], [7, 7, 7]))
    try:
        k.call("f", ["list[int]", "list[int]"], [[1, 2, 3], [7, 7, 7]], read_back=[1], return_type="int")
    except BaseException as e:  # noqa: BLE001
        got = e
    assert (type(got), got.args) == want == (_NoteHostile, ())
    # round 5: a class with members is not the kernel's model (`CustomExceptions.model_holds`): the call IS CPython's
    # own run of `f` (no kernel code, nothing written into the user's object)
    assert vars(got) == {} and S.err_code_of(got) is None
    k.close()


def _bound_batch(ns, rows, rerun=None):
    import struct

    from pythscribe.runtime import status as S

    ex = S.CustomExceptions(_abi.exceptions_rows({"exceptions": rows}))
    ex.bind_function(ns["anchor"])
    rec = struct.pack("<IIIII", S.ST_RAISED, 0, 100, 0, 0) + bytes(76)
    S.read_batch_status("k", S.ST_RAISED, rec, None, 0, rerun=rerun, exceptions=ex)


def test_585_r4_host_note_runs_no_user_code_batch(tmp_path):
    """The batch lane without a rerun resolves the same rebound class and annotates it without user code."""
    gate(wasmtime_available(), "wasmtime-py required")
    rows = _abi.read_abi_section(_compile(tmp_path).read_bytes())["exceptions"]
    ns: dict = {"__name__": "user_mod"}
    exec(compile(KSRC + "\ndef anchor():\n    pass\n", "<user_mod>", "exec"), ns)  # noqa: S102
    ns["E"] = _NoteHostile
    with pytest.raises(BaseException) as ei:
        _bound_batch(ns, rows)
    assert type(ei.value) is _NoteHostile and ei.value.args == ()
    assert vars(ei.value) == {} and S.err_code_of(ei.value) == 100


def test_585_r4_control_note_dispatch_goes_red(tmp_path, monkeypatch):
    """PAIRED RED: the round-3 annotation (`exc.add_note(...)`, `exc.wasm_err_code = ...`) runs the user's code (the
    batch decode, where the rebound class is raised by the host)."""
    from pythscribe.runtime import status as S

    gate(S._TEST_BUILD, "a test build reads PYTHSCRIBE_TEST_FAULT")
    gate(wasmtime_available(), "wasmtime-py required")
    rows = _abi.read_abi_section(_compile(tmp_path).read_bytes())["exceptions"]
    ns: dict = {"__name__": "user_mod"}
    exec(compile(KSRC + "\ndef anchor():\n    pass\n", "<user_mod>", "exec"), ns)  # noqa: S102
    ns["E"] = _NoteHostile
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "exc_note_dispatch")
    with pytest.raises(RuntimeError, match="ran"):
        _bound_batch(ns, rows)


def test_585_r4_host_note_leaves_a_non_list_notes_alone():
    """`__notes__` that is not a list is left as it is (no note, no exception), as `BaseException_add_note` refuses it."""
    from pythscribe.runtime import status as S

    e = ValueError()
    vars(e)["__notes__"] = ("kept",)
    S.host_annotate(e, 100, "n")
    assert e.__notes__ == ("kept",) and e.wasm_err_code == 100
    e2 = ValueError()
    S.host_annotate(e2, 101, "first")
    S.host_annotate(e2, 101, "second")
    assert e2.__notes__ == ["first", "second"]


@pytest.mark.parametrize("hook", ["getattribute", "dict-property"])
def test_585_r4_host_note_reads_no_user_attribute_hook(hook):
    """The host reaches the instance dict through `BaseException`'s C getset, never `exc.__dict__` (which a user
    `__getattribute__` or a class-level `__dict__` property intercepts): the annotation lands and no user code runs
    (mutant `py-note-instance-dict`)."""
    from pythscribe.runtime import status as S

    ran = []
    if hook == "getattribute":
        class H(ValueError):
            def __getattribute__(self, n):
                ran.append(n)
                return object.__getattribute__(self, n)
    else:
        class H(ValueError):
            @property
            def __dict__(self):
                ran.append("__dict__")
                return {}
    e = H()
    S.host_annotate(e, 100, "n")
    assert ran == [], ran
    assert S.err_code_of(e) == 100 and ran == [], ran
    d = BaseException.__dict__["__dict__"].__get__(e)
    assert d == {}, d  # round 5: the user's object is not written


def test_585_r4_normalization_note_is_cpythons_unbound_add_note():
    """`_PyErr_SetObject`'s normalization note goes through the C `BaseException_add_note` (never the class's own
    `add_note`), and its failure is ignored: `_do_raise` equals CPython's own `raise N` on both arms."""
    from pythscribe.runtime import status as S

    class Boom(Exception):
        def add_note(self, n):
            raise RuntimeError("override ran")

    class N(ValueError):
        def __new__(cls, *a):
            if a:
                raise Boom("norm")
            return KeyError("k")

    class BadNotes(Exception):
        @property
        def __notes__(self):
            raise RuntimeError("notes read")

    class M(ValueError):
        def __new__(cls, *a):
            if a:
                raise BadNotes("norm")
            return KeyError("k")

    for cls in (N, M):
        try:
            raise cls
        except BaseException as e:  # noqa: BLE001
            want = (type(e), e.args, list(vars(e).get("__notes__", [])))
        got, _ = S._do_raise(cls)
        assert (type(got), got.args, list(vars(got).get("__notes__", []))) == want, cls


def test_585_status_record_without_a_table_maps_a_user_code_generically():
    """A `StatusRecord` built without the module's table (the host-side allocation records, `_failed_alloc_cause`)
    defaults to the EMPTY table: a user code (>= 100) is the generic loud `Exception` naming the code, never an
    `AttributeError` from a missing table (mutant `py-rec-exceptions-default-none`)."""
    from pythscribe.runtime import status as S

    class G:
        def __init__(self, v=0):
            self.v = v

        def value(self, store):
            return self.v

        def set_value(self, store, v):
            self.v = v

    rec = S.StatusRecord(None, G(), G(100), G(0), None, "k", None)
    assert rec.exceptions is S.NO_CUSTOM_EXCEPTIONS
    exc = S.status_exception(rec, 100)
    assert type(exc) is Exception and "custom exception (WASM error code 100)" in str(exc), repr(exc)
