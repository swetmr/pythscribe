"""How a call that raised is recorded: every kind of exception x the place where it arises.

The list of kinds is checked against the package: a new exception class without a row fails
`test_every_exception_class_of_the_package_has_a_row`. `python tests/pythscribe/checks/strict/test_strict_ends.py`
prints the counts."""
from __future__ import annotations

import importlib
import inspect
import pkgutil
import sys
import tempfile
import warnings
from collections import namedtuple
from contextlib import contextmanager
from pathlib import Path

import pytest

import strict_harness as H
from strict_harness import observe, rows_of

from m3_common import engine_env  # noqa: F401 -- fixture

Kind = namedtuple("Kind", "make end")
STOPPED, FAILED, NOTHING = ("stopped", None), ("engine error", None), None


def refused(key):
    return ("refused", key)


def _with(e, **kw):
    for k, v in kw.items():
        setattr(e, k, v)
    return e


def kinds() -> dict:
    """name -> how to make one, and how a call it ends is recorded."""
    import wasmtime as wt

    from pythscribe import decorators as D
    from pythscribe import runtime as R
    from pythscribe.data import _cdata, _normalize as N
    from pythscribe.runtime import abi, array_buffer as AB, status as S

    out = {
        # a refusal names its reason
        "WasmEngineRefusal": Kind(lambda: D._refusal(D.WasmEngineRefusal, "x", reason="column-element-not-exact"),
                                  refused("column-element-not-exact")),
        "WasmOutputOverflow": Kind(lambda: D._refusal(D.WasmOutputOverflow, "x", reason="output-int64-overflow"),
                                   refused("output-int64-overflow")),
        "DataEngineVersionError": Kind(lambda: _with(D.DataEngineVersionError("x"), reason="unsupported-pandas-version"),
                                       refused("unsupported-pandas-version")),
        "WasmRefused": Kind(lambda: _with(R.WasmRefused("x"), wasm_refuse_reason="complex-result"), refused("complex-result")),
        # a check at the boundary
        "ArrayMarshalError": Kind(lambda: AB.ArrayMarshalError("x"), refused("argument-not-exact")),
        "ServerFfiError": Kind(lambda: R.ServerFfiError("x"), refused("binding-not-modelled")),
        "PythscribeAliasingError": Kind(lambda: R.PythscribeAliasingError("x"), refused("binding-not-modelled")),
        "WritebackLengthDrift": Kind(lambda: R.WritebackLengthDrift("x"), refused("binding-not-modelled")),
        "BoundaryFinding": Kind(lambda: R.BoundaryFinding("f", R.Finding("param-types-mismatch", "x")),
                                refused("param-types-mismatch")),
        "BoundaryFinding without a key": Kind(lambda: R.BoundaryFinding("f", R.Finding("frozen-bit-mismatch", "x")),
                                              refused("binding-not-modelled")),
        "LayoutError": Kind(lambda: N.LayoutError("x"), refused("binding-not-modelled")),
        "DictIndexOutOfRange": Kind(lambda: N.DictIndexOutOfRange("x"), refused("binding-not-modelled")),
        "ArrowImportError": Kind(lambda: _cdata.ArrowImportError("x"), refused("binding-not-modelled")),
        "AbiMismatchError": Kind(lambda: abi.AbiMismatchError("x", field="exports"), refused("abi-mismatch")),
        "RuntimeUnavailable": Kind(lambda: R.RuntimeUnavailable("x"), refused("no-wasmtime")),
        "an int result that does not fit": Kind(lambda: S.channel_o_exception(_with(H.Seen, fn="f"), 1),
                                                refused("output-int64-overflow")),
        "an inexact quotient": Kind(lambda: S.channel_o_exception(_with(H.Seen, fn="f"), S.OVF_INT_TRUEDIV),
                                    refused("int-truediv-inexact")),
        # a limit of the sandbox
        "FuelExhausted": Kind(lambda: R.FuelExhausted("x"), STOPPED),
        "HeapRequestRefused": Kind(lambda: R.HeapRequestRefused("x"), STOPPED),
        "SandboxViolation over the memory cap": Kind(lambda: R._over_memory("x"), STOPPED),
        "a list repeat past the heap": Kind(lambda: S.channel_o_exception(_with(H.Seen, fn="f"), S.OVF_LIST_REPEAT), STOPPED),
        "the heap used up": Kind(lambda: S.channel_o_exception(_with(H.Seen, fn="f"), S.OVF_HEAP_EXHAUSTED), STOPPED),
        # the compiled code failed
        "WasmInternalError": Kind(lambda: D.WasmInternalError("x"), FAILED),
        "WasmTrap": Kind(lambda: R.WasmTrap("x"), FAILED),
        "SandboxViolation": Kind(lambda: R.SandboxViolation("x"), FAILED),
        "ArrayReadBackError": Kind(lambda: AB.ArrayReadBackError("x"), FAILED),
        "wasmtime.WasmtimeError": Kind(lambda: wt.WasmtimeError("x"), FAILED),
        "wasmtime.Trap": Kind(lambda: wt.Trap("x"), FAILED),
        "a refusal without a known reason": Kind(lambda: _with(R.WasmRefused("x"), wasm_refuse_reason="unknown-reason-99"),
                                                 FAILED),
        # these say nothing about the rule
        "LayoutTooLarge": Kind(lambda: N.LayoutTooLarge("x"), NOTHING),
        "InvalidUtf8": Kind(lambda: N.InvalidUtf8(0, "x"), NOTHING),
        "ModeError": Kind(lambda: D.ModeError("x"), NOTHING),
    }
    for t in (ValueError, TypeError, OverflowError, MemoryError, RuntimeError, ZeroDivisionError, OSError, RecursionError,
              UserWarning, KeyboardInterrupt, SystemExit):
        out[t.__name__] = Kind(lambda t=t: t("x"), NOTHING)
    return out


# classes a caller never sees from a call, or that no call raises
ELSEWHERE = {
    "ReprMismatch": "an inexact argument: the wrapper turns it into a fallback or a refusal",
    "StrBoundaryRefused": "the same, for a str", "BatchOutOfMemory": "the batch is halved", "ModelStale": "CPython's run follows",
    "_FallBack": "internal", "Unsupported": "internal", "StructShape": "internal", "UnrepresentableName": "internal",
    "UnvalidatedExport": "internal", "UnconvertibleChild": "internal", "_SealHookLive": "internal", "_SealUnconfirmed": "internal",
    "_DuplicateKey": "internal", "_Malformed": "the optimizer", "_Refused": "the optimizer", "_NotInTab": "a browser tab",
    "CachePathTooLong": "internal", "MissingDivergenceList": "the build", "BuildError": "the build", "CrmPublishGateError": "the build",
    "NativeFormatError": "the build", "RunnerError": "the build", "ToolchainMissing": "the build", "FfiError": "another entry point",
    "ArtifactError": "decoration", "ArtifactNotFoundError": "decoration", "StaticDecorationError": "decoration",
    "SourceUnavailable": "decoration", "ArtifactWarning": "a warning",
    "WasmEngineFallbackWarning": "a warning", "WasmGranularityWarning": "a warning",
}


def exception_classes() -> set[str]:
    import pythscribe

    found = set()
    for m in pkgutil.walk_packages(pythscribe.__path__, "pythscribe."):
        if m.name.endswith("__main__"):  # (a command: importing it runs it)
            continue
        try:
            mod = importlib.import_module(m.name)
        except Exception:  # noqa: BLE001 -- an adapter whose framework is not installed
            continue
        found |= {n for n, c in vars(mod).items()
                  if inspect.isclass(c) and issubclass(c, BaseException) and c.__module__.startswith("pythscribe")}
    return found


def test_every_exception_class_of_the_package_has_a_row():
    named = {k.split(" ")[0] for k in kinds()}
    found = exception_classes()
    assert not found - named - set(ELSEWHERE) and not set(ELSEWHERE) - found


def test_control_a_class_without_a_row(monkeypatch):
    from pythscribe import decorators as D

    monkeypatch.setattr(D, "WasmNews", type("WasmNews", (RuntimeError,), {"__module__": D.__name__}), raising=False)
    assert exception_classes() - {k.split(" ")[0] for k in kinds()} - set(ELSEWHERE) == {"WasmNews"}


# ---------------------------------------------------------------- the places
THROWS = '''

THROW = [None]


def throws(x: float) -> float:
    raise THROW[0]


@wasm
def d_throws(x: float) -> float:
    raise THROW[0]
'''


@contextmanager
def _patched(*targets):
    """Each (object, name) raises the exception while the context is open."""
    real = [(o, n, getattr(o, n)) for o, n in targets]
    try:
        yield lambda e: [setattr(o, n, _raiser(e)) for o, n in targets]
    finally:
        for o, n, f in real:
            setattr(o, n, f)


def _raiser(e):
    def boom(*a, **kw):
        raise e
    return boom


def places() -> dict:
    """place -> (what raises there, the end of the call whatever the exception; None: the exception decides)."""
    from pythscribe import runtime as R
    from pythscribe.data import _assemble, engine as E
    from pythscribe.runtime import status as S

    return {
        "before entry": (((R, "bind_positional"), (E, "_shape"), (E, "udf_for")), "nothing"),
        "at the boundary": (((R._Instance, "call"), (R._Instance, "call_batch")), None),
        "in the kernel": (((S, "settle"), (S, "read_batch_status")), None),
        "after the kernel": (((R, "_decode_result"), (_assemble, "pandas_series")), None),
    }


def calls(mod) -> dict:
    """entry -> (the rule, the call), compiled; and the same entries for a rule that runs on CPython."""
    import pandas as pd

    from pythscribe import wasm

    udf, s = wasm(mod.float_rule), pd.Series([1.5])
    slow = wasm(mod.throws)
    # (a fresh rule object per call is not needed: the fallback is decided per call)
    return {"decorator": ((mod.twice, lambda: mod.twice(1.5)), (mod.d_throws, lambda: mod.d_throws(1.5))),
            "udf.scalar": ((mod.float_rule, lambda: udf(1.5)), (mod.throws, lambda: slow(1.5))),
            "Series.map": ((mod.float_rule, lambda: s.map(mod.float_rule, engine=wasm)),
                           (mod.throws, lambda: s.map(mod.throws, engine=wasm)))}


def seen_ends(fn, call):
    try:
        s = observe(fn, call)
    except BaseException as e:  # noqa: BLE001 -- an interrupt passes through the observer
        from pythscribe.data import run_records

        s = H.Seen(("raise", type(e).__name__, None, str(e)), 0, 0, [],
                   [r for r in run_records() if r["function"].endswith("." + H.raw(fn).__qualname__)])
    return s


def matrix(mod) -> tuple[int, list[str]]:
    wrong, n = [], 0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for entry, ((fn, call), (slow, slow_call)) in calls(mod).items():
            call()
            for name, kind in kinds().items():
                for place, (targets, fixed) in places().items():
                    want = NOTHING if fixed == "nothing" else kind.end
                    with _patched(*targets) as put:
                        put(kind.make())
                        s = seen_ends(fn, call)
                    n += 1
                    got = [r[:4] for r in rows_of(s.records)]
                    if s.out[0] != "raise" or got != ([(entry, *want, 1)] if want else []):
                        wrong.append(f"{entry}, {name}, {place}: {got}, expected {want}; {s.out}")
                # in the Python body: the call is a fallback whatever the body raises
                mod.THROW[0] = kind.make()
                s = seen_ends(slow, slow_call)
                n += 1
                got = [r[:2] + r[3:4] for r in rows_of(s.records)]
                if got != [(entry, "fallback", 1)]:
                    wrong.append(f"{entry}, {name}, in the Python body: {rows_of(s.records)}; {s.out}")
    return n, wrong


def load(folder):
    mod = H.load_rules(folder, H.RULES + THROWS)
    return mod


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    return tmp_path_factory.mktemp("ends")


def test_every_kind_of_exception_at_every_place(engine_env, folder, allow_fallback):  # noqa: F811
    n, wrong = matrix(load(folder))
    assert n > 600 and not wrong, f"{len(wrong)} of {n}:\n" + "\n".join(wrong[:12])


def test_control_a_record_made_by_exclusion(engine_env, folder, allow_fallback, monkeypatch):  # noqa: F811
    """The rule this test replaces: whatever no list names is `engine error`."""
    from pythscribe import decorators as D

    real = D.call_end
    monkeypatch.setattr(D, "call_end", lambda e: real(e) or ("engine error", None))
    _, wrong = matrix(load(folder))
    assert any("ValueError, at the boundary" in w for w in wrong)


def test_an_instance_of_the_users_class_is_not_asked():
    from pythscribe import decorators as D

    class Trap(Exception):
        def __getattribute__(self, name):
            raise AssertionError(f"asked for {name}")

    assert D.call_end(Trap()) is None


# ---------------------------------------------------------------- the same ends from ordinary programs
PROGRAMS = '''from __future__ import annotations

from pythscribe import wasm


@wasm
def total(a: Array[float64, 1]) -> float:
    t = 0.0
    for i in range(len(a)):
        t += a[i]
    return t


@wasm(fuel=2000)
def d_spin(n: int) -> int:
    t = 0
    for i in range(n):
        t += i
    return t


def spin(n: int) -> int:
    t = 0
    for i in range(n):
        t += i
    return t


@wasm
def fill(a: list[int], n: int) -> int:
    b = [0] * n
    return len(b) + len(a)


@wasm
def shift(a: list[int], b: list[int]) -> int:
    a[0] = b[0]
    return 0
'''


def programs(mod) -> list:
    """(what the program does, its rule, the call, how it is recorded)"""
    import numpy as np
    import pandas as pd

    from pythscribe import wasm

    one = [1]
    return [
        ("an array of its type", mod.total, lambda: mod.total(np.array([1.0, 2.0])), ("decorator", "value", None)),
        ("an array of length zero", mod.total, lambda: mod.total(np.zeros(0)), ("decorator", "value", None)),
        ("another dtype", mod.total, lambda: mod.total(np.array([1, 2])), ("decorator", "refused", "argument-not-exact")),
        ("another dimension", mod.total, lambda: mod.total(np.zeros((2, 2))), ("decorator", "refused", "argument-not-exact")),
        ("every second item", mod.total, lambda: mod.total(np.zeros(4)[::2]), ("decorator", "refused", "argument-not-exact")),
        ("another byte order", mod.total, lambda: mod.total(np.zeros(2, dtype=">f8")), ("decorator", "refused", "argument-not-exact")),
        ("an int past 64 bits", mod.d_spin, lambda: mod.d_spin(2**70), ("decorator", "refused", "binding-not-modelled")),
        ("an int past 64 bits in a list", mod.fill, lambda: mod.fill([2**70], 1), ("decorator", "refused", "binding-not-modelled")),
        ("one list as two parameters", mod.shift, lambda: mod.shift(one, one), ("decorator", "refused", "binding-not-modelled")),
        ("the user's fuel, a decorated kernel", mod.d_spin, lambda: mod.d_spin(10**6), ("decorator", "stopped", None)),
        ("the user's fuel, one value", mod.spin, lambda: wasm(mod.spin, fuel=2000)(10**6), ("udf.scalar", "stopped", None)),
        ("the user's fuel, a column", mod.spin, lambda: pd.Series([10**6]).map(mod.spin, engine=wasm(fuel=2000)),
         ("Series.map", "stopped", None)),
        ("more memory than the sandbox has", mod.fill, lambda: mod.fill([1], 2**27), ("decorator", "stopped", None)),
        ("a list the sandbox cannot hold", mod.fill, lambda: mod.fill([1] * (40 * 10**6), 1), ("decorator", "stopped", None)),
        ("a missing argument", mod.total, lambda: mod.total(), None),
        ("a fuel that is no number of steps", mod.spin, lambda: wasm(mod.spin, fuel=-5)(1), None),
    ]


def program_rows(mod) -> tuple[int, list[str]]:
    wrong, all_ = [], programs(mod)
    for name, fn, call, want in all_:
        s = observe(fn, call)
        if [r[:3] for r in rows_of(s.records)] != ([want] if want else []) or s.body:
            wrong.append(f"{name}: {rows_of(s.records)}, body {s.body}, {s.out}")
    return len(all_), wrong


def test_an_array_whose_header_the_module_changed():
    """The same check before the call is the caller's mistake; after it, the module's."""
    import struct

    from pythscribe import decorators as D
    from pythscribe.runtime import array_buffer as AB

    good = struct.pack("<iiii", AB.DTYPE_TAG["float64"], 1, 2, 0) + bytes(16)
    assert AB.read_back_element_bytes(good, "float64", 1, 2) == bytes(16)
    bad = [good[:8], struct.pack("<iiii", AB.DTYPE_TAG["int32"], 1, 2, 0) + bytes(16), good[:4] + struct.pack("<i", 2) + good[8:],
           good[:12] + struct.pack("<i", 7) + good[16:], good[:8] + struct.pack("<i", 1) + good[12:], good[:-1]]
    for payload in bad:
        with pytest.raises(AB.ArrayReadBackError) as e:
            AB.read_back_element_bytes(payload, "float64", 1, 2)
        assert D.call_end(e.value) == FAILED


def test_programs(engine_env, folder):  # noqa: F811
    _, wrong = program_rows(H.load_rules(folder, PROGRAMS))
    assert not wrong, wrong


# ---------------------------------------------------------------- a warning the user's filter turns into an exception
def warning_rows(mod) -> tuple[int, list[str]]:
    """The fallback warning raised as an error: the record says what the call was doing."""
    import pandas as pd
    import polars as pl

    from pythscribe import wasm

    text, half = pd.Series(["a", None], dtype=object), pd.Series([1.5])
    frame, cells = pd.DataFrame({"x": [1.5]}), pd.DataFrame({"s": text})
    n, u = "kernel-not-compilable", "output-unrepresentable"
    rows = [  # (rule, call, the record)
        (mod.dec_rule, lambda f: half.map(f, engine=wasm), ("Series.map", "fallback", n)),
        (mod.dec_rule, lambda f: wasm(f)(half), ("udf.series", "fallback", n)),
        (mod.dec_rule, lambda f: wasm(f)(pl.Series([1.5])), ("udf.polars", "fallback", n)),
        (mod.dec_rule, lambda f: wasm(f)(1.5), ("udf.scalar", "fallback", n)),
        (mod.dec_row, lambda f: frame.apply(f, axis=1, engine=wasm), ("engine.apply.rows", "fallback", n)),
        (mod.dec_row, lambda f: wasm(f)(pl.DataFrame({"x": [1.5]}).to_struct("s")), ("udf.polars.rows", "fallback", n)),
        (mod.column_rule, lambda f: frame.apply(f, axis=0, engine=wasm), ("engine.apply", "fallback", "apply-axis-not-rows")),
        (mod.ident_s, lambda f: text.map(f, engine=wasm), ("Series.map", "fallback", u)),
        (mod.ident_s, lambda f: wasm(f)(text), ("udf.series", "fallback", u)),
        (mod.row_text, lambda f: cells.apply(f, axis=1, engine=wasm), ("engine.apply.rows", "fallback", u)),
        (mod.maybe_square, lambda f: wasm(f)(2**40), ("udf.scalar", "fallback", "binding-not-modelled")),
    ]
    from pythscribe.data import engine as E, run_records

    wrong = []
    for fn, call, want in rows:
        for u_ in list(E._UDF_REGISTRY):
            u_._fallback_warned.discard(want[2])
        run_records(reset=True)
        with warnings.catch_warnings(), H.Observer(fn) as o:
            warnings.simplefilter("error")
            try:
                out = call(fn)
            except Warning as e:
                out = type(e).__name__
        got = rows_of(r for r in run_records() if r["function"].endswith("." + fn.__qualname__))
        if out != "WasmEngineFallbackWarning" or [r[:4] for r in got] != [(*want, 1)] or o.body != got[0][5]:
            wrong.append(f"{want}: {got}, body {o.body}, {out!r}")
    return len(rows), wrong


def test_a_warning_raised_as_an_error(engine_env, folder, allow_fallback):  # noqa: F811
    _, wrong = warning_rows(H.load_rules(folder))
    assert not wrong, wrong


def test_control_the_warning_before_the_mark(engine_env, folder, allow_fallback, monkeypatch):  # noqa: F811
    from pythscribe.data import engine as E

    real = E._warn_fallback

    def first(*a):
        run = E._open_run()
        run.key = None  # (as it was: nothing marked yet when the warning goes out)
        return real(*a)

    monkeypatch.setattr(E, "_warn_fallback", first)
    n, wrong = warning_rows(H.load_rules(folder))
    assert len(wrong) == n


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        n_, wrong_ = matrix(load(Path(tmp)))
        p_, more_ = program_rows(H.load_rules(Path(tmp), PROGRAMS))
        w_, last_ = warning_rows(H.load_rules(Path(tmp)))
    print(f"exception kinds {len(kinds())}, places {len(places()) + 1}, entries 3: rows {n_}, as expected {n_ - len(wrong_)}")
    print(f"ordinary programs: {p_}, as expected {p_ - len(more_)}")
    print(f"the fallback warning raised as an error: {w_}, as expected {w_ - len(last_)}")
    print("\n".join((wrong_ + more_ + last_)[:20]))
    sys.exit(bool(wrong_ or more_ or last_))
