"""nanprop r10 (RCA_nanprop.md R10 M10-2; Codex r9 B2's root): the `@wasm` decorator's CPython fallback (#493a
OD1(a): an argument that is not EXACTLY its annotated repr runs the Python body) raises the body's exception exactly
as CPython's own call does: no `__context__`, no `__cause__`. Until r10 the body ran INSIDE `except ReprMismatch`, so
the internal ReprMismatch was chained onto the user's exception (its traceback said "During handling of the above
exception, another exception occurred"); r9's judge observed only `repr(e.args)` and could not see it.

Judged by THE shared exact judge (`observe_exception`: cause / context recursively). The paired negative control is a
copy of the shipped decorator module with r9's in-handler body, which must be RED on the same cell; the generated
control is W1's sweep (`test_w1_edge_sweep_580.py`, its `server-deco` leg: every repr-mismatch raise cell)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate

sys.path.insert(0, str(REPO / "tests"))
import sweep_judge as J  # noqa: E402

KERNEL = "def op_float(x: float) -> float:\n    return x * 2.5\n"


def _module(tmp_path: Path, name: str):
    p = tmp_path / f"{name}.py"
    p.write_text("from pythscribe import wasm\n\n\n@wasm\n" + KERNEL, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(name, p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _observe(fn, *args) -> tuple[dict, str | None]:
    from pythscribe import decorators as D
    o = J.observe_call(fn, *args)
    rec = D.last_record()
    return o, (rec or {}).get("lane")


def _r9_srv():
    """`WasmBinding._srv` with r9's shape: the CPython body run INSIDE `except ReprMismatch` (the shipped source with
    the fix undone, re-indented under the handler), compiled in the decorator module's own namespace."""
    import inspect
    import textwrap
    from pythscribe import decorators as D
    src = textwrap.dedent(inspect.getsource(D.WasmBinding._srv))
    a = "        except ReprMismatch as e:\n            mismatch = e\n        if mismatch is not None:\n"
    assert src.count(a) == 1, "the fix's anchor moved"
    head, _, tail = src.partition(a)
    body, sep, rest = tail.partition("finally:  # a trapping/raising WASM call is still lane `wasm`")
    body_lines = body.split("\n")
    last = body_lines.pop()  # the indentation before `finally:`
    body = "\n".join(("    " + ln) if ln.strip() else ln for ln in body_lines) + "\n" + last
    ns = dict(D.__dict__)
    exec(head + "        except ReprMismatch as e:\n            mismatch = e\n            if True:\n" + body + sep + rest, ns)  # noqa: S102
    return ns["_srv"]


@pytest.fixture()
def jit(tmp_path, monkeypatch):
    from pythscribe.build import BuildError, find_pyths
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"the pyths compiler is required ({e})")
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(tmp_path / "jit"))
    return tmp_path


def test_the_repr_fallback_raises_with_no_chained_context(jit):
    mod = _module(jit, "np_ctx_shipped")
    ns: dict = {}
    exec(KERNEL, ns)  # noqa: S102 -- the CPython oracle: the same body, a plain call
    assert J.compare(J.observe_call(ns["op_float"], 1.5), J.observe_call(mod.op_float, 1.5)) == []  # it compiled
    for arg in ("a", None, b"", [1.5]):
        want = J.observe_call(ns["op_float"], arg)
        got, lane = _observe(mod.op_float, arg)
        assert want["kind"] == "raise" and "context" not in want and "cause" not in want, want
        assert lane == "python-fallback", (arg, lane)  # the repr-mismatch fallback, not a wasm refusal
        assert J.compare(want, got) == [], (arg, got)


def test_control_the_body_inside_the_handler_chains_the_mismatch(jit, monkeypatch):
    """The paired negative control: r9's decorator (the body run inside `except ReprMismatch`) is RED on `context`."""
    from pythscribe import decorators as D
    monkeypatch.setattr(D.WasmBinding, "_srv", _r9_srv())
    mod = _module(jit, "np_ctx_r9")
    ns: dict = {}
    exec(KERNEL, ns)  # noqa: S102
    want = J.observe_call(ns["op_float"], "a")
    got, lane = _observe(mod.op_float, "a")
    assert lane == "python-fallback", lane
    assert J.compare(want, got) == ["context"], got
    assert got["context"]["type"] == "pythscribe.runtime.ReprMismatch", got
