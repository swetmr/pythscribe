"""#676: the user's code never runs while an engine frame is inside a handler (`pythscribe/data/engine.py` and
`pythscribe/data/remote.py`).

THE gate is the run-time sink (`engine_handler_sink`, driven by `engine_handler_probe.py --sink`): every driver runs
under every GENERATED operand variant (each special method CPython dispatches, x the plain / metaclass / descriptor /
`str`-subclass placements), and a `sys.monitoring` tool sees every start of Python code; a start of code outside the
committed module list (`engine_handler_sink.ALLOWED`) while an engine / remote frame is inside one of its own
handler regions is a RED row. Its paired controls plant user dispatch into a handler the drivers enter (Codex r7's
shadowed `_errors()` + metaclass `__bool__`, round 6's `__format__`, an attribute rebinding, `global type`, the
earlier rounds' ten dispatch shapes) and drop each module-list entry: each must be RED.

The static half (`engine_handler_gate.handler_problems`) is an advisory report only; its own tables and controls are
kept as tests of that report. The structural hand-off rule (`handoff_problems`) and the lifetime / cycle rows stay
gates.
"""
from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _dev_tree import dev_only
from conftest import REPO

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine_handler_gate as G  # noqa: E402

FILES = {"engine.py": REPO / "pythscribe" / "data" / "engine.py",
         "remote.py": REPO / "pythscribe" / "data" / "remote.py"}
PROBE = Path(__file__).resolve().with_name("engine_handler_probe.py")


def _src(label: str) -> str:
    return FILES[label].read_text(encoding="utf-8")


def _problems(sources: dict) -> list:
    return [p for label, src in sources.items() for p in G.handler_problems(src, label)]


# ------------------------------------------------------------------------------------------------ the static half
def test_the_static_scan_is_an_advisory_report(capsys):
    """Advisory only (round 8): what the static scan says about head is reported, not gated (the verdict is the
    sink's, below). Not vacuous: both files have handlers, and the scan sees them."""
    got = _problems({label: _src(label) for label in FILES})
    with capsys.disabled():
        print(f"\n[advisory] static handler scan: {len(got)} report(s)" + "".join(f"\n  {p}" for p in got[:20]))
    for label in FILES:
        tree = ast.parse(_src(label))
        handlers = [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)]
        assert len(handlers) >= {"engine.py": 80, "remote.py": 12}[label], (label, len(handlers))


def allow_list_slack(allowed: dict) -> list:
    """The allow-list entries no handler calls, and the handler callees it lacks."""
    used = set().union(*(G.handler_callees(_src(label)) for label in FILES))
    return sorted(f"unused: {k}" for k in set(allowed) - used) + sorted(f"missing: {k}" for k in used - set(allowed))


def test_the_allow_list_is_exactly_what_the_handlers_call():
    """A stale entry is slack the gate would admit later unseen; a missing one is RED below."""
    assert allow_list_slack(G.ALLOWED_IN_HANDLER) == []


@pytest.mark.parametrize("name", ["repr", "getattr", "_refuse"])
def test_control_a_stale_allow_list_entry_is_red(name):
    assert allow_list_slack({**G.ALLOWED_IN_HANDLER, name: "planted"}) == [f"unused: {name}"]


def test_every_admission_carries_its_reason():
    for table in (G.ALLOWED_IN_HANDLER, G.OWNED_RESULTS):
        assert all(isinstance(v, str) and v.strip() for v in table.values())
    assert all(isinstance(why, str) and why.strip() and stmt.strip() for stmt, why in G.OWNED_BINDINGS.values())
    assert set(G.ARITY_IN_HANDLER) <= set(G.ALLOWED_IN_HANDLER)
    assert set(G.SELF_METHODS) <= set(G.ALLOWED_IN_HANDLER)


@pytest.mark.parametrize("name", sorted(G.ALLOWED_IN_HANDLER))
def test_control_dropping_one_allow_list_entry_is_red(monkeypatch, name):
    """The allow-list is what the gate reads: with one entry removed, the shipped files are RED at that callee."""
    monkeypatch.setattr(G, "ALLOWED_IN_HANDLER", {k: v for k, v in G.ALLOWED_IN_HANDLER.items() if k != name})
    got = _problems({label: _src(label) for label in FILES})
    assert got and {p[0] for p in got} <= {"call-in-handler", "operand-in-handler", "except-class"}, got[:5]
    assert any(name in p[3] for p in got), (name, got[:5])


# ------------------------------------------------- the planted shapes (implicit dispatch on a user value)
UDF_FOR = "            caught = e  # unhashable: not remembered\n"
SEAL_TYPED = "        caught = e  # (worded after the handler: `str(e)` dispatches on the exception's class)\n"

# (id, file, anchor, planted statement(s) at the anchor's indent, the probe's driver, the user code the sink must
# see start inside the handler: a generated hook's code object, `<carrier>.<dunder>` or `<carrier>.descriptor(<name>)`)
PLANTS = [
    ("name read through getattr", "engine.py", UDF_FOR, 'getattr(fn, "__name__", None)', "udf_for",
     "UserCallable.__getattribute__"),
    ("attribute descriptor", "engine.py", UDF_FOR, "fn.__wrapped__", "udf_for", "UserCallable.__getattr__"),
    ("an attribute read bound to a local", "engine.py", UDF_FOR, "per = fn.__name__", "udf_for",
     "UserCallable.descriptor(__name__).__get__"),
    ("hash", "engine.py", UDF_FOR, "hash(fallback) if fallback is None else hash(fn)", "udf_for",
     "UserCallable.__hash__"),
    ("equality", "engine.py", UDF_FOR, "fn == fallback", "udf_for", "UserCallable.__eq__"),
    ("repr", "engine.py", UDF_FOR, "repr(fn)", "udf_for", "UserCallable.__repr__"),
    ("str", "engine.py", UDF_FOR, "str(fn)", "udf_for", "UserCallable.__str__"),
    ("__index__", "engine.py", UDF_FOR, "(0,)[fn]", "udf_for", "UserCallable.__index__"),
    ("len", "engine.py", UDF_FOR, "len(fn)", "udf_for", "UserCallable.__len__"),
    ("iteration", "engine.py", UDF_FOR, "for _ in fn:\n    pass", "udf_for", "UserCallable.__iter__"),
    ("attribute hook", "engine.py", UDF_FOR, "fn.planted = None", "udf_for", "UserCallable.__setattr__"),
    ("remote: the caught exception worded inside its handler", "remote.py", SEAL_TYPED, "str(e)",
     "remote seal", "UserError.__str__"),
]


def _planted_source(label: str, anchor: str, stmt: str) -> str:
    src = _src(label)
    assert src.count(anchor) == 1, f"the control's anchor moved: {anchor!r}"
    indent = anchor[:len(anchor) - len(anchor.lstrip(" "))]
    return src.replace(anchor, anchor + "".join(indent + ln + "\n" for ln in stmt.splitlines()))


@pytest.mark.parametrize("pid,label,anchor,stmt,driver,hook", PLANTS, ids=[p[0] for p in PLANTS])
def test_control_a_planted_dispatch_is_red_in_the_static_half(pid, label, anchor, stmt, driver, hook):
    got = G.handler_problems(_planted_source(label, anchor, stmt), label)
    assert got, pid


# shapes that run no user code but fall outside the rules' reasons (static half only: nothing to execute)
SHAPES = [
    ("type() of a value that is not the caught exception", "engine.py", UDF_FOR, "per = _TYPE_NAME(type(fn))"),
    ("os.close with two arguments", "engine.py", UDF_FOR, "os.close(fn, fn)"),
]


@pytest.mark.parametrize("pid,label,anchor,stmt", SHAPES, ids=[p[0] for p in SHAPES])
def test_control_a_shape_outside_the_rules_is_red_in_the_static_half(pid, label, anchor, stmt):
    assert G.handler_problems(_planted_source(label, anchor, stmt), label), pid


def _sink(tree: Path, out: Path, only: str = "", *extra: str, shards: int = 4) -> dict:
    """`engine_handler_probe.py --sink` on `tree`, in `shards` processes (each its own engine cache), merged."""
    procs, parts = [], []
    for i in range(shards):
        part = out.with_name(f"{out.stem}_{i}.json")
        cache = out.with_name(f"{out.stem}_cache_{i}")
        cache.mkdir(exist_ok=True)
        import os
        env = os.environ | {"PYTHSCRIBE_CACHE": str(cache)}
        procs.append(subprocess.Popen([sys.executable, "-I", str(PROBE), "--sink", str(tree), str(part),
                                       "--shard", f"{i}/{shards}", *extra, *([only] if only else [])],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env))
        parts.append(part)
    for pr in procs:
        _, err = pr.communicate(timeout=1800)
        assert pr.returncode == 0, err[-3000:]
    r = subprocess.run([sys.executable, "-I", str(PROBE), "--merge", str(out), *map(str, parts)],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(out.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def head_sink(tmp_path_factory) -> dict:  # (its users request `allow_fallback`: the drivers run the fallback)
    return _sink(REPO, tmp_path_factory.mktemp("sink") / "head.json")


def _tree_copy(dst: Path) -> Path:
    shutil.copytree(REPO / "pythscribe", dst / "pythscribe", ignore=shutil.ignore_patterns("__pycache__"))
    return dst


def _red_at(red: list, code: str, label: str) -> bool:
    return any(r["code"] == code and r["engine file"] == label for r in red)


@pytest.mark.parametrize("pid,label,anchor,stmt,driver,hook", PLANTS, ids=[p[0] for p in PLANTS])
def test_control_a_planted_dispatch_is_red_in_the_executed_half(tmp_path, allow_fallback, pid, label, anchor, stmt, driver, hook):
    tree = _tree_copy(tmp_path)
    (tree / "pythscribe" / "data" / label).write_text(_planted_source(label, anchor, stmt), encoding="utf-8")
    red = _sink(tree, tmp_path / "out.json", driver)["red"]
    assert _red_at(red, hook, label), (pid, sorted({r["code"] for r in red})[:20])


# ---------------------------------------------------------------------------------------------- the executed half
def test_no_user_code_runs_inside_an_engine_handler(head_sink, allow_fallback):
    """THE gate: no start of Python code outside `ALLOWED` while an engine / remote handler is active, over every
    generated operand variant and every driver."""
    assert head_sink["red"] == [], head_sink["red"][:10]
    import engine_handler_sink as S
    assert len(head_sink["variants"]) == len(S.operand_variants()) >= 200  # (not vacuous: every variant ran)


def test_every_variant_builds_its_operands_and_reaches_the_handlers(head_sink, allow_fallback):
    """Not GREEN by vacuity per variant: each variant's operands build (each carrier kind), and its drivers enter
    at least 90% of the engine / remote functions whose handlers the plain every-hook variant enters (a hook may
    change a path: `__eq__` on a `str` subclass, a metaclass hook on the class)."""
    assert head_sink["broken"] == [], head_sink["broken"]
    h = head_sink["handled"]
    base = {tuple(x) for x in h["plain | every hook"]}
    assert len(base) >= 60
    low = sorted((len({tuple(x) for x in v} & base), k) for k, v in h.items())
    assert set(h) == set(head_sink["variants"]) and low[0][0] >= 0.9 * len(base), low[:5]


def _region_function(label: str, line: int) -> str:
    tree = ast.parse(_src(label))
    fns = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
           and n.lineno <= line <= n.end_lineno]
    return min(fns, key=lambda n: n.end_lineno - n.lineno).name if fns else "<module>"


def test_the_probe_enters_the_handlers_it_judges(head_sink, allow_fallback):
    """Not GREEN by vacuity: EVERY handler region of both files ran (#676-11, round 7: the regions no earlier driver
    entered have their own `r7 ...` drivers; `plans/sweep13/regions_r7.md`). The one region that needs a working
    compiler (`_apply_rows`' metadata handler runs after the row kernel ran) may stay unentered without one."""
    entered = {(e[0], e[1]) for e in head_sink["entered"]}
    every = {(label, r[0]) for label in FILES for r in G.handler_regions(_src(label))}
    assert len(every) == head_sink["regions"]
    missing = sorted((label, line, _region_function(label, line)) for label, line in every - entered)
    from pythscribe import build as B
    try:
        B.find_pyths()
        allowed = set()
    except Exception:  # noqa: BLE001 -- no compiler in this environment
        allowed = {("engine.py", "_apply_rows")}
    assert {(m[0], m[2]) for m in missing} <= allowed and len(missing) <= len(allowed), missing
    assert len(head_sink["drivers"]) >= 120


@pytest.mark.parametrize("label", sorted(FILES))
def test_the_probe_reads_the_same_regions_as_the_static_half(label):
    regions = G.handler_regions(_src(label))
    tree = ast.parse(_src(label))
    n = sum(len(t.handlers) + bool(t.finalbody) for t in ast.walk(tree) if isinstance(t, (ast.Try, ast.TryStar)))
    assert len(regions) == n > 0


@pytest.mark.parametrize("mid", ["rows-oracle-in-handler", "polars-oracle-in-handler", "series-oracle-in-handler",
                                 "apply-oracle-in-handler"])
def test_control_an_oracle_back_inside_the_fallback_handler_is_red(mid):
    """The committed route mutants (the oracle run inside `except _FallBack` at each dispatcher): RED as a user call
    inside a handler, the version gate asked inside a `try`, and the signal raised outside a handler's decision."""
    table = REPO / "tests" / "differential" / "generators" / "version_route_relprep3.mutants.json"
    m = [m for m in json.loads(table.read_text(encoding="utf-8"))["mutants"] if m["id"] == mid]
    assert len(m) == 1 and _src("engine.py").count(m[0]["anchor"]) == 1, mid
    got = G.handler_problems(_src("engine.py").replace(m[0]["anchor"], m[0]["replacement"]), "engine.py")
    assert {"call-in-handler", "gate-in-try", "signal-outside-handler"} <= {p[0] for p in got}, got


# ------------------------------------------- the moved handlers keep no exception alive (no frame cycle)
# The probe's `--cycles` rows on main (the same drivers, the same patches): the frames whose OWN local holds an
# exception whose traceback runs through them. Head must leave exactly these (main's own `except ... as e` shapes,
# unchanged), and no row of a moved handler.
MAIN_CYCLES = {
    "_compile_step / _offer_compile [python]": ["_offer_compile:e"],
    "_compile_step / _offer_compile [raise]": ["_offer_compile:e"],
    "_k2_handed_a_series [role-undetermined]": ["_k2_handed_a_series:cause"],
    "_read_polars_rows [export]": ["_offer_compile:e", "_read_polars_rows:shape"],
    "_scalar (the call) [wasm_err_code]": ["WasmUdf._scalar:raised"],
    "_scalar_as_batch [domain]": ["_scalar_as_batch:r"],
    "map_polars (kernel / export / struct) [export]": ["_map_polars:export_failed", "_offer_compile:e"],
    "map_series (kernel / data / k2) [role-undetermined]": ["_k2_handed_a_series:cause"],
    "remote.Shipment (bundle / unit / bytes / kernel) [refusal]": ["Shipment.kernel:err"],
    "remote.Shipment (bundle / unit / bytes / kernel) [user exception]": ["Shipment.kernel:err"],
    "remote.bind_here [refusal]": ["bind_here:own"],
    # (round 7's drivers of the regions no earlier driver entered: main's own shapes, unchanged)
    "r7 polars row plan / values (refused) [plan]": ["_offer_compile:e", "_polars_row_plan:refused"],
    "r7 polars row plan / values (refused) [values]": ["_offer_compile:e", "_polars_row_values:refused"],
    "r7 replays (_replay_scalar / _rerun_row) [row]": ["_rerun_row.<locals>.rerun:got"],
    "r7 replays (_replay_scalar / _rerun_row) [scalar]": ["_replay_scalar:got"],
}


def _cycles(tree: Path, out: Path, only: str = "") -> dict:
    r = subprocess.run([sys.executable, "-I", str(PROBE), "--cycles", str(tree), str(out), *([only] if only else [])],
                       capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(out.read_text(encoding="utf-8"))


def test_every_driven_handler_leaves_the_frame_cycles_main_leaves(tmp_path, allow_fallback):
    got = _cycles(REPO, tmp_path / "cycles.json")
    assert len(got["drivers"]) >= 80
    assert got["cycles"] == MAIN_CYCLES


def test_control_a_moved_handler_that_keeps_its_exception_is_red(tmp_path, allow_fallback):
    """`got = e` with no clearing on exit, put back into both replays: the cycle rows name it."""
    tree = _tree_copy(tmp_path)
    src = _src("engine.py")
    n = src.count("        finally:\n            got = None  # (no frame -> traceback -> exception cycle")
    assert n == 2
    planted = src.replace("        finally:\n            got = None  # (no frame -> traceback -> exception cycle",
                          "        finally:\n            pass  # (no frame -> traceback -> exception cycle")
    (tree / "pythscribe" / "data" / "engine.py").write_text(planted, encoding="utf-8")
    got = _cycles(tree, tmp_path / "cycles.json", "replays")["cycles"]
    assert {fn for fns in got.values() for fn in fns} == {"_rerun.<locals>.rerun:got",
                                                          "_rerun_polars_row.<locals>.rerun:got"}, got


def _fail(*a, **k):
    raise ValueError("u")


@pytest.mark.parametrize("collector", ["gc enabled", "gc disabled"])
@pytest.mark.parametrize("given", ["memoryview", "bytearray"])
@pytest.mark.parametrize("want", ["other class", "same class"])
@pytest.mark.parametrize("replay", ["_rerun", "_rerun_polars_row"])
def test_a_replay_releases_its_input_buffer_on_return(monkeypatch, replay, want, given, collector):
    """Both moved replays: a column over an exported buffer, the replay's oracle raising;
    after the replay returns and the column is dropped, nothing holds the buffer (a resize succeeds, the refcount is
    back), without a cyclic collection."""
    import gc
    import struct

    from pythscribe.data import engine as E

    buf = bytearray(struct.pack("<q", 1))
    base = sys.getrefcount(buf)
    col = E.NormalizedColumn("x", E.L.INT64, 0, 1, 0, memoryview(buf) if given == "memoryview" else buf)
    etype = ValueError if want == "same class" else KeyError
    gc.collect()
    was = gc.isenabled()
    if collector == "gc disabled":
        gc.disable()
    try:
        if replay == "_rerun":
            with E._Run(E.udf_for(_fail), "udf.series"):  # (the body runs only inside an open call)
                got = E._rerun(_fail, col)(0, etype)
        else:
            monkeypatch.setattr(E, "_polars_one_row", _fail)
            got = E._rerun_polars_row(None, col, (), {})(0, etype)
        assert (type(got) is ValueError) if want == "same class" else got is None
        got = None
        del col
        assert sys.getrefcount(buf) == base
        buf.extend(b"12345678")  # (a BufferError while a memoryview export is alive)
    finally:
        if was:
            gc.enable()


# --------------------------------------------- the exact re-raise: the same exception, main's traceback and context
def _raises_injected(x):
    def injected_step(*a, **k):
        raise x
    return injected_step


@pytest.mark.parametrize("outer", ["none", "outer handled"])
@pytest.mark.parametrize("site", ["compiler_bindings_answer", "remote.compiled"])
def test_a_moved_bare_raise_re_raises_exactly_as_main(monkeypatch, site, outer):
    """Main's handler ended in a bare `raise` (`RERAISE`: no chaining, no traceback entry). Head re-raises after the
    handler through `_RETHROW` inside `with _AS_CAUGHT:`: the same object, with main's traceback (the site's `try`
    line, then the step that raised) and its own `__context__` (None, or the caller's handled exception)."""
    import traceback

    from pythscribe.data import engine as E, remote as R

    x = KeyboardInterrupt("injected") if site == "compiler_bindings_answer" else OSError("injected")
    if site == "compiler_bindings_answer":
        monkeypatch.setattr(E, "_compiler_identity_full", _raises_injected(x))
        call, line = (lambda: E.compiler_bindings_answer("def f(x):\n    return x\n# reraise\n"),
                      "pyths, ident, digest = _compiler_identity_full()")
    else:
        monkeypatch.setattr(E, "compile_engine", _raises_injected(x))
        call, line = (lambda: R.compiled("f", "def f(x):\n    return x\n# reraise\n", ["int"], "ident"),
                      "data, built, _ = E.compile_engine(name, source, list(lanes), with_identity=True)")
    got = want_context = None
    try:
        if outer == "none":
            call()
        else:
            try:
                raise LookupError("outer")
            except LookupError as o:
                want_context = o
                call()
    except BaseException as e:  # noqa: BLE001 -- the row
        got = e
    assert got is x
    frames = [(f.name, (f.line or "").strip()) for f in traceback.extract_tb(got.__traceback__)]
    fn = site.split(".")[-1]
    # the whole traceback, as main's: this test's call, the lambda, the site's `try` line, the step that raised
    assert [n for n, _ in frames] == ["test_a_moved_bare_raise_re_raises_exactly_as_main", "<lambda>", fn,
                                      "injected_step"], frames
    assert frames[-2:] == [(fn, line), ("injected_step", "raise x")], frames
    assert got.__context__ is want_context and got.__cause__ is None and not got.__suppress_context__


# ------------------------------------------------- round 7: the caught exception's lifetime at a moved statement
# A statement main ran inside a handler and head runs after it is handed the exception (`e, x = x, None; try: ...
# finally: e = None`), so it runs while the exception is held, in main's order, and the reference is dropped on
# every exit (`engine_handler_gate.handoff_problems`). The executed half is the probe's `--lifetime` rows: every
# moved site's driver with a finalizer on the injected exception, a buffer view held by it, both collector modes and
# a raising cleanup, against main (`plans/sweep13/r7_lifetime.sh`; the verdict and its controls below).
@pytest.mark.parametrize("label", sorted(FILES))
def test_every_kept_exception_is_handed_off(label):
    assert G.handoff_problems(_src(label), label) == []


CLEANUP_HEAD = ("    try:  # (the cleanup runs while the exception is held, as the `finally` ran; the reference is dropped"
                " on every\n        # exit, a cleanup that raises included: no frame -> exception -> traceback -> frame"
                " cycle)\n        shutil.rmtree(tmp, ignore_errors=True)\n        if caught is not None:\n"
                "            with _AS_CAUGHT:\n                _RETHROW(caught)\n    finally:\n        caught = None\n")
CLEANUP_R6 = ("    shutil.rmtree(tmp, ignore_errors=True)\n    if caught is not None:\n        e, caught = caught, None\n"
              "        try:\n            with _AS_CAUGHT:\n                _RETHROW(e)\n        finally:\n"
              "            e = None\n")


def test_control_round_6s_cleanup_shape_is_red():
    """Round 6 ran the cleanup BEFORE the hand-off: a cleanup that raised left the exception in the frame (Codex r6
    B2: the buffer it holds could not resize until a collection). RED at each of the three cleanup sites."""
    src = _src("engine.py")
    assert src.count(CLEANUP_HEAD) == 3
    got = G.handoff_problems(src.replace(CLEANUP_HEAD, CLEANUP_R6), "engine.py")
    assert sorted(p[1] for p in got) == ["compile_engine", "compiler_bindings_answer", "project_kernel_access"], got


@pytest.mark.parametrize("key", sorted(G.MAIN_KEEPS))
def test_control_dropping_one_main_keeps_entry_is_red(monkeypatch, key):
    """`MAIN_KEEPS` is what the gate reads, and every entry is used: without it that handler is RED."""
    monkeypatch.setattr(G, "MAIN_KEEPS", {k: v for k, v in G.MAIN_KEEPS.items() if k != key})
    got = [p for label in FILES for p in G.handoff_problems(_src(label), label)]
    assert got and {(p[1], p[3]) for p in got} == {key}, got


def test_control_a_handed_off_exception_not_cleared_is_red():
    src = _src("engine.py")
    anchor = "            try:\n                return WasmUdf(fn, fallback=fallback, skip_nulls=skip_nulls, fuel=fuel)\n" \
             "            finally:\n                e = None\n"
    assert src.count(anchor) == 1
    got = G.handoff_problems(src.replace(anchor, "            return WasmUdf(fn, fallback=fallback, "
                                                 "skip_nulls=skip_nulls, fuel=fuel)\n"), "engine.py")
    assert [(p[0], p[1]) for p in got] == [("hand-off", "udf_for")], got


# --------------------------------------- round 7: `_TYPE_NAME` answers an exact `str` (Codex r6 B3), and its controls
def test_type_name_is_an_exact_str_without_running_a_hook():
    sys.path.insert(0, str(REPO))
    from pythscribe.data import engine as E
    hits = []

    class Name(str):
        def __format__(self, spec):
            hits.append("__format__")
            return "hooked"

        def __str__(self):
            hits.append("__str__")
            return "hooked"
    T = type(Name("UserError"), (Exception,), {})
    got = E._TYPE_NAME(T)
    assert type(got) is str and got == "UserError" and f"{got}" == "UserError" and hits == []
    assert type(type.__dict__["__name__"].__get__(T)) is Name  # (not vacuous: the heap type keeps the subclass)


TYPE_NAME_DEF = ('_TYPE_NAME_GET = type.__dict__["__name__"].__get__\n_EXACT_STR = str.__dict__["__str__"]\n\n\n'
                 'def _TYPE_NAME(t: type) -> str:\n    return _EXACT_STR(_TYPE_NAME_GET(t))\n')
TYPE_NAME_R6 = '_TYPE_NAME = type.__dict__["__name__"].__get__\n'
# Codex r6's planted hook in `udf_for`'s handler and its two siblings: (id, statements at the handler's anchor,
# statements before the `try`, with round 6's `_TYPE_NAME`?, the hook the probe must see or None: GREEN)
B3 = [
    ("C1 the type name formatted (round 6 def)", 'planted = f"{_TYPE_NAME(type(e))}"', "", True,
     "UserStr.__format__"),
    ("C2 a shadowed _status_fault's result formatted", 'planted = f"{flag}"',
     "_status_fault = lambda: fn  # noqa: E731\nflag = _status_fault()", False, "UserCallable.__format__"),
    ("C3 the caught name rebound to a user object", 'e = fn\nplanted = f"{_TYPE_NAME(type(e))}"', "", True,
     "UserStr.__format__"),
]
B3_GREEN = [("C1 under the exact-str def", 'planted = f"{_TYPE_NAME(type(e))}"', "", False, None)]
UDF_FOR_TRY = "        caught = None\n        try:\n            per = _UDFS.setdefault(fn, {})\n"


def _b3_source(handler: str, before: str, r6_def: bool) -> str:
    src = _src("engine.py")
    if r6_def:
        assert src.count(TYPE_NAME_DEF) == 1
        src = src.replace(TYPE_NAME_DEF, TYPE_NAME_R6)
    if before:
        assert src.count(UDF_FOR_TRY) == 1
        src = src.replace(UDF_FOR_TRY, "".join("        " + ln + "\n" for ln in before.splitlines()) + UDF_FOR_TRY)
    assert src.count(UDF_FOR) == 1
    return src.replace(UDF_FOR, UDF_FOR + "".join("            " + ln + "\n" for ln in handler.splitlines()))


@pytest.mark.parametrize("pid,handler,before,r6_def,hook", B3 + B3_GREEN, ids=[p[0] for p in B3 + B3_GREEN])
def test_codex_b3_controls_in_the_static_half(pid, handler, before, r6_def, hook):
    got = G.handler_problems(_b3_source(handler, before, r6_def), "engine.py")
    assert bool(got) == (hook is not None or r6_def), (pid, got)


@pytest.mark.parametrize("pid,handler,before,r6_def,hook", B3 + B3_GREEN, ids=[p[0] for p in B3 + B3_GREEN])
def test_codex_b3_controls_in_the_executed_half(tmp_path, allow_fallback, pid, handler, before, r6_def, hook):
    tree = _tree_copy(tmp_path)
    (tree / "pythscribe" / "data" / "engine.py").write_text(_b3_source(handler, before, r6_def), encoding="utf-8")
    got = _sink(tree, tmp_path / "out.json", "udf_for")
    assert got["drivers"] and got["entered"], got  # (the handler ran: the driver's unhashable variants)
    red = got["red"]
    if hook is None:
        assert red == [], (pid, red[:5])
    else:
        assert _red_at(red, hook, "engine.py"), (pid, sorted({r["code"] for r in red})[:20])


# ---------------------------------------- round 7: the lifetime verdict's controls (each RED alone; CONTEXT pairs)
def test_the_lifetime_verdict_controls():
    sys.path.insert(0, str(PROBE.parent))
    import engine_handler_probe as P
    out, ok = P.lifetime_controls()
    assert ok, out


@dev_only("plans/sweep13/records/r7/lifetime_main.json")
def test_head_lifetime_rows_match_main():
    """The committed round-7 records (`plans/sweep13/records/r7/lifetime_*.json`, produced by
    `plans/sweep13/r7_lifetime.sh`): head has no REGRESSION row against main, round 6 has (sensitivity)."""
    sys.path.insert(0, str(PROBE.parent))
    import engine_handler_probe as P
    rec = REPO / "plans" / "sweep13" / "records" / "r7"
    m = json.loads((rec / "lifetime_main.json").read_text(encoding="utf-8"))["rows"]
    for name, want_red in (("head", False), ("r6", True)):
        h = json.loads((rec / f"lifetime_{name}.json").read_text(encoding="utf-8"))["rows"]
        assert len(h) >= 380 and set(h) == set(m)
        red = [k for k in m if P.lifetime_verdict(m[k], h[k]) == "REGRESSION" and not k.startswith("remote seal")]
        assert bool(red) == want_red, (name, red[:5])


@pytest.mark.parametrize("pid,handler,before", [
    ("C2 under the exact-str def", 'planted = f"{flag}"', "_status_fault = lambda: fn  # noqa: E731\nflag = _status_fault()"),
    ("C3 under the exact-str def", 'e = fn\nplanted = f"{_TYPE_NAME(type(e))}"', ""),
    ("the caught name rebound by a tuple", 'e, _ = fn, None\nplanted = f"{_TYPE_NAME(type(e))}"', ""),
    ("the caught name rebound in a for target", 'for e in (fn,):\n    pass\nplanted = f"{_TYPE_NAME(type(e))}"', ""),
])
def test_control_a_rebound_binding_is_red_in_the_static_half_under_the_exact_str_def(pid, handler, before):
    """The gate resolves the binding the handler actually uses, not the name: RED with no help from the def."""
    assert G.handler_problems(_b3_source(handler, before, False), "engine.py"), pid


# main's answers to Codex r6's lifetime witnesses (`plans/sweep13/r7_witness.py` run on main, 2d0c262d7)
MAIN_WITNESS = {
    "B1 the finalizer clears the annotation": {"entry": "udf.series", "finalizer ran": 1, "kind": "undetermined",
                                               "outcome": "returned", "refusal raised": True},
    "B1' the finalizer adds the annotation": {"class": "WasmEngineRefusal", "finalizer ran": 1, "kind": "K1",
                                              "outcome": "raised", "reason": "role-undetermined",
                                              "refusal raised": True},
    **{f"B2 a raising cleanup, gc {m}": {"class": "OSError", "context": "ValueError: encode refused (witness)",
                                         "message": "rmtree refused (witness)", "outcome": "raised", "resize": "ok"}
       for m in ("enabled", "disabled")},
}


@dev_only("plans/sweep13/r7_witness.py")
def test_codex_r6_lifetime_witnesses_answer_as_main(tmp_path):
    """B1 / B1': the moved kind read runs while the refusal is held (its finalizer after the read, as main);
    B2: after a cleanup's OSError the buffer resizes with no collection, as main. The one difference allowed is
    B2's `__context__` (the narrow contract: the cleanup's OSError is raised outside the handler, so unchained)."""
    script = REPO / "plans" / "sweep13" / "r7_witness.py"
    rows = {}
    r = subprocess.run([sys.executable, "-I", str(script), str(REPO)], capture_output=True, text=True, timeout=600,
                       cwd=tmp_path)
    assert r.returncode == 0, r.stderr[-3000:]
    for line in r.stdout.splitlines():
        row = json.loads(line)
        rows[row.pop("witness")] = row
    assert set(rows) == set(MAIN_WITNESS), sorted(rows)
    for k, want in MAIN_WITNESS.items():
        got = rows[k]
        if k.startswith("B2") and got.get("context") is None:
            got = dict(got, context=want["context"])
        assert got == want, (k, rows[k])


# round 7: each rule of the gate's binding provenance has its own control (the plant runs no user code in the handler
# itself, so only that rule can see it)
@pytest.mark.parametrize("pid,before", [
    ("the caught name rebound by a loop before the try", "for e in (fn,):\n    pass"),
    ("the caught name rebound by a tuple before the try", "e, _ = fn, None"),
    ("the caught name rebound by a with before the try", "with _UDFS_LOCK as e:\n    pass"),
])
def test_control_a_caught_name_bound_elsewhere_in_the_function_is_red(pid, before):
    assert G.handler_problems(_b3_source('planted = f"{_TYPE_NAME(type(e))}"', before, False), "engine.py"), pid


@pytest.mark.parametrize("pid,old,new", [
    ("the pinned def answers the getset's own object", "    return _EXACT_STR(_TYPE_NAME_GET(t))\n",
     "    return _TYPE_NAME_GET(t)\n"),
    ("str rebound at module level", "_EXACT_STR = str.__dict__[\"__str__\"]\n",
     "_EXACT_STR = str.__dict__[\"__str__\"]\nstr = type(\"S\", (str,), {})\n"),
    ("type rebound at module level", "_TYPE_NAME_GET = type.__dict__[\"__name__\"].__get__\n",
     "type = type(\"M\", (type,), {})\n_TYPE_NAME_GET = type.__dict__[\"__name__\"].__get__\n"),
    ("a pinned name declared global", "def _TYPE_NAME(t: type) -> str:\n",
     "def _patch():\n    global _EXACT_STR\n    _EXACT_STR = repr\n\n\ndef _TYPE_NAME(t: type) -> str:\n"),
])
def test_control_the_type_name_definition_changed_is_red(pid, old, new):
    src = _src("engine.py")
    assert src.count(old) == 1
    got = G.handler_problems(src.replace(old, new), "engine.py")
    assert any(p[0] == "type-name-binding" for p in got), (pid, got[:5])


def test_control_a_handler_callee_bound_twice_at_module_level_is_red():
    got = G.handler_problems(_src("engine.py") + "\n_errors = lambda: None  # noqa: E731\n", "engine.py")
    assert any("_errors" in p[3] for p in got), got[:5]


def test_control_a_cleanup_that_does_not_clear_is_red():
    src = _src("engine.py")
    planted = CLEANUP_HEAD.replace("    finally:\n        caught = None\n", "    finally:\n        pass\n")
    got = G.handoff_problems(src.replace(CLEANUP_HEAD, planted), "engine.py")
    assert sorted(p[1] for p in got) == ["compile_engine", "compiler_bindings_answer", "project_kernel_access"], got


# ---------------------------------------- round 8 (Codex r7 B1): the sink's own controls, each RED
UDF_FOR_PLANT_ANCHOR = "        caught = None\n        try:\n            per = _UDFS.setdefault(fn, {})\n"
# (id, statements before `udf_for`'s `try`, statements in its `except TypeError`, the user code the sink must see,
# whether the advisory static scan reports it)
R8_PLANTS = [
    ("Codex r7: a shadowed _errors() result and a metaclass __bool__",
     "_errors = lambda: fn  # noqa: E731\nD = _errors()\nflag = D.__class__", "if flag:\n    pass",
     "UserCallableMeta.__bool__", False),
    ("an attribute rebinding on an owned module", "_errors().planted_flag = fn",
     "if _errors().planted_flag:\n    pass", "UserCallable.__bool__", False),
    ("global type, rebound by a module helper", "_plant_type(fn)", "if type(e):\n    pass",
     "UserCallable.__bool__", False),
    ("global type, rebound in the function", "global type\ntype = lambda o: fn  # noqa: E731",
     "if type(e):\n    pass", "UserCallable.__bool__", True),
    # the user code starts under an allowed module's frame (`_collections_abc.Mapping.get` -> `self[key]`): the
    # sink walks past allowed frames to the engine's handler
    ("user code behind an allowed module's frame", "import _collections_abc",
     "_collections_abc.Mapping.get(fn, 'k')", "UserCallable.__getitem__", True),
]
PLANT_HELPER = "\n\ndef _plant_type(fn):\n    global type\n    type = lambda o: fn  # noqa: E731\n"


def _r8_source(before: str, handler: str) -> str:
    src = _src("engine.py")
    assert src.count(UDF_FOR_PLANT_ANCHOR) == 1 and src.count(UDF_FOR) == 1
    src = src.replace(UDF_FOR_PLANT_ANCHOR, "".join("        " + ln + "\n" for ln in before.splitlines())
                      + UDF_FOR_PLANT_ANCHOR)
    src = src.replace(UDF_FOR, UDF_FOR + "".join("            " + ln + "\n" for ln in handler.splitlines()))
    return src + PLANT_HELPER if "_plant_type" in before else src


@pytest.mark.parametrize("pid,before,handler,hook,static", R8_PLANTS, ids=[p[0] for p in R8_PLANTS])
def test_r8_plants_are_red_at_the_sink(tmp_path, allow_fallback, pid, before, handler, hook, static):
    """Each plant runs user code inside `udf_for`'s `except TypeError` through a binding a static scan resolves
    by spelling; the sink sees the user code start. The advisory static scan's answer is recorded, not gated."""
    src = _r8_source(before, handler)
    tree = _tree_copy(tmp_path)
    (tree / "pythscribe" / "data" / "engine.py").write_text(src, encoding="utf-8")
    got = _sink(tree, tmp_path / "out.json", "udf_for")
    assert got["entered"], got  # (the handler ran)
    assert _red_at(got["red"], hook, "engine.py"), (pid, sorted({r["code"] for r in got["red"]})[:20])
    assert bool(G.handler_problems(src, "engine.py")) == static, pid  # (advisory: what the static scan misses)


CODEX_R7_INPUT = """
import sys
sys.path.insert(0, sys.argv[1])
from pythscribe.data import engine as E
hits = []
class Meta(type):
    def __bool__(cls):
        hits.append(type(sys.exception()).__name__)
        return True
class C(metaclass=Meta):
    __hash__ = None
    def __call__(self, x):
        return x
E.udf_for(C())
print(hits)
"""


def test_codex_r7_b1_input_runs_no_user_code_in_a_handler(tmp_path):
    """Codex r7's concrete input: on head the metaclass `__bool__` never runs while an exception is handled; on the
    planted tree it runs inside the `TypeError` handler (the witness is not vacuous)."""
    script = tmp_path / "w.py"
    script.write_text(CODEX_R7_INPUT, encoding="utf-8")
    head = subprocess.run([sys.executable, "-I", str(script), str(REPO)], capture_output=True, text=True, timeout=300)
    assert head.returncode == 0 and head.stdout.strip() == "[]", (head.stdout, head.stderr[-2000:])
    tree = _tree_copy(tmp_path / "t")
    (tree / "pythscribe" / "data" / "engine.py").write_text(_r8_source(*R8_PLANTS[0][1:3]), encoding="utf-8")
    planted = subprocess.run([sys.executable, "-I", str(script), str(tree)], capture_output=True, text=True,
                             timeout=300)
    assert planted.stdout.strip() == "['TypeError']", (planted.stdout, planted.stderr[-2000:])


def test_every_allowed_module_is_needed(head_sink, allow_fallback):
    """The module list is exactly what the handlers call: an entry no handler run needs is a stale entry."""
    import engine_handler_sink as S
    assert sorted(S.ALLOWED) == head_sink["need"], (sorted(S.ALLOWED), head_sink["need"])
    assert all(isinstance(v, str) and v.strip() for v in S.ALLOWED.values())


@pytest.mark.parametrize("entry", sorted(__import__("engine_handler_sink").ALLOWED))
def test_control_dropping_an_allowed_module_is_red(tmp_path, allow_fallback, entry):
    got = _sink(REPO, tmp_path / "out.json", "", "--variants", "4", "--allow-drop", entry, shards=1)
    assert entry not in got["allowed"]
    assert any(r["module"] == entry for r in got["red"]), (entry, got["red"][:5])


# Round 9 (Codex r8 B3): main's finalizer rows BY IDENTITY -- (driver, code qualname, defining module, engine function,
# and, round 10 (Codex r9 B3), the exact handler clause: `<kind>#<ordinal among the function's handler regions>`) ->
# the largest number of times main ran it in one (driver, variant) run, over the sink's runs of main (2d0c262d7,
# 3.14.7 and 3.12.3, three runs each, the release compiler; `plans/sweep13/r10_finalizers.py`,
# `plans/sweep13/records/r10/main_finalizers.txt`). A finalizer runs where CPython drops the last reference, and which
# cyclic garbage a collection reaches varies between runs: the rule is per driver, per key, with multiplicity, never
# set inclusion over names.
MAIN_FINALIZERS = {
    ("WasmUdf entry points (user function raising the user's exception) [series]", 'Popen.__del__', 'subprocess', '_map_series', 'except#0'): 1,
    ('map_polars (kernel / export / struct) [kernel]', 'walk', 'ast', '_map_polars', 'except#3'): 1,
    ('map_series (kernel / data / k2) [kernel python]', 'Popen.__del__', 'subprocess', '_map_series', 'except#0'): 2,
    ('map_series (kernel / data / k2) [kernel python]', 'walk', 'ast', '_map_series', 'except#0'): 1,
    ('map_series (kernel / data / k2) [kernel raise]', 'walk', 'ast', '_map_series', 'except#0'): 1,
    ('r7 provenance answers (given) [row oracle]', 'FrameColumnApply.series_generator', 'pandas.core.apply', '_returned_given_row.<locals>.given', 'except#0'): 1,
    ('r7 provenance answers (given) [row oracle]', 'RangeIndex.__iter__', 'pandas.core.indexes.range', '_returned_given_row.<locals>.given', 'except#0'): 1,
}


def _foreign_finalizers(rows) -> list:
    """The finalizer rows main never ran inside a handler for the SAME driver with the same identity (code qualname
    and defining module, engine function, and -- round 10, Codex r9 B3 -- the exact handler clause: its kind and
    ordinal among the function's handler regions), or ran fewer times in one run: [(key, head count, main's)]."""
    out = []
    for r in rows:
        k = (r["driver"], r["code"], r["module"], r["engine"], r["clause"])
        if r["count"] > MAIN_FINALIZERS.get(k, 0):
            out.append((k, r["count"], MAIN_FINALIZERS.get(k, 0)))
    return sorted(set(out))


def test_control_a_variant_whose_operands_do_not_build_is_broken():
    """The anti-vacuity list is not vacuous: a variant whose classes cannot be built is reported."""
    import engine_handler_probe as PR
    import engine_handler_sink as S

    class Unbuildable(S.Operands):
        def cls(self, *a, **k):
            raise TypeError("no class")

    saved = PR.SINK[0], PR.OPS[0]
    PR.SINK[0], PR.OPS[0] = S.Sink({}, {}), Unbuildable(("plain", None, "every hook"), [])
    try:
        assert PR._carriers_broken("plain | every hook") == ["plain | every hook", "TypeError"]
    finally:
        PR.SINK[0], PR.OPS[0] = saved


def test_head_finalizers_inside_handlers_are_mains(head_sink, allow_fallback):
    assert _foreign_finalizers(head_sink["finalizers"]) == []


def _fin(driver, code, module, engine, clause, count=1):
    return {"driver": driver, "code": code, "module": module, "engine": engine,
            "region": [0, 0, clause.split("#")[0]], "clause": clause, "count": count, "variant": "v"}


def test_control_a_finalizer_main_never_ran_is_red():
    """Each identity field and the multiplicity: a row main has, changed in one field, is RED."""
    k = next(iter(sorted(MAIN_FINALIZERS)))
    assert _foreign_finalizers([_fin(*k, count=MAIN_FINALIZERS[k])]) == []
    for i, field in enumerate(("driver", "code", "module", "engine", "clause")):
        planted = list(k)
        planted[i] = planted[i] + " (planted)"
        assert _foreign_finalizers([_fin(*planted)]), field
    assert _foreign_finalizers([_fin(*k, count=MAIN_FINALIZERS[k] + 1)]), "multiplicity"
    # Codex r8 B3: the name tuple of main's `wasmtime` `Managed.__del__` (round 8's table), from another module
    assert _foreign_finalizers([_fin("_data_step [user exception]", "Managed.__del__", "user_plant", "_data_step",
                                     "except#0")])
    # Codex r9 B3: main's key with another clause of the same function (same kind)
    moved = list(k)
    moved[4] = "except#" + str(int(k[4].split("#")[1]) + 1)
    assert _foreign_finalizers([_fin(*moved)]), "clause"


CATALOGUE_AFTER_NUMPY = """
import json, sys
import numpy, pandas  # (extension types with their own special methods, loaded first)
sys.path.insert(0, sys.argv[1])
import engine_handler_sink as S
print(json.dumps(S.dunder_catalogue()))
"""


def test_the_catalogue_is_the_interpreters_alone(tmp_path):
    """The catalogue does not depend on what the calling process has loaded: computed in a process that imported
    numpy and pandas first, it is the one this process computes (each from a fresh `-I -S` interpreter)."""
    import engine_handler_sink as S
    script = tmp_path / "c.py"
    script.write_text(CATALOGUE_AFTER_NUMPY, encoding="utf-8")
    got = subprocess.run([sys.executable, str(script), str(Path(S.__file__).parent)], capture_output=True, text=True,
                         timeout=600, check=False)
    assert got.returncode == 0, got.stderr[-2000:]
    other = json.loads(got.stdout)
    assert other == S.dunder_catalogue() and "__array__" not in other


def test_the_operands_are_generated_from_cpython():
    """The catalogue is CPython's (introspected + documented), not a hand list: it holds every special method the
    statement categories name, `__bool__` on a metaclass (Codex r7) among the variants, and each placement."""
    import engine_handler_sink as S
    cat = S.dunder_catalogue()
    assert len(cat) >= 100
    for c, names in S.CATEGORIES.items():
        missing = [n for n in names if n not in cat]
        assert not missing, (c, missing)  # (a category name CPython does not dispatch is a stale table row)
    assert {"__aenter__", "__aexit__"} <= set(cat)  # (only the stdlib's protocols define them: `contextlib`)
    v = S.operand_variants()
    assert ("metaclass", "__bool__", "truthiness") in v and ("str subclass", "__format__", "format") in v
    assert {(p, None, "every hook") for p in ("plain", "metaclass", "str subclass")} <= set(v)
    assert {p for p, _, _ in v} == set(S.PLACEMENTS)
    attrs = S.attribute_names([_src(label) for label in FILES])
    assert {"__class__", "__name__", "reason", "args"} <= set(attrs) and len(attrs) > 100



# ---------------------------------------- round 9 (Codex r8): user code CPython reaches without a Python frame
# A run of one call under the sink, in a fresh interpreter: the sink's audit hook is registered FIRST (as the probe
# does), the tree imported, `SETUP` (the user's code) run, then `CALL` under the installed sink.
DIRECT = r'''
import json, sys
tree, here = sys.argv[1], sys.argv[2]
sys.path.insert(0, here)
import engine_handler_sink as S
S.install_audit_hook()
sys.path.insert(0, tree)
import engine_handler_gate as G
from pythscribe.data import engine as E, remote as R
regions = {m.__file__: G.handler_regions(open(m.__file__, encoding="utf-8").read()) for m in (E, R)}
hits = []
SETUP
sink = S.Sink(regions, S.ALLOWED)
sink.set_effect_logs([hits])
sink.install()
try:
    try:
        CALL
        outcome = "returned"
    except BaseException as e:
        outcome = "raised " + type(e).__name__
finally:
    sink.uninstall()
print(json.dumps({"red": sorted({r["code"] for r in sink.rows}), "hits": hits, "outcome": outcome,
                  "events": sorted({r["event"] for r in sink.rows}), "effect_samples": sink.effect_samples,
                  "fins": sorted({f["code"] for f in sink.finalizers})}))
'''


def _direct(tmp: Path, tree: Path, setup: str, call: str = "E.udf_for(C())") -> dict:
    script = tmp / "direct.py"
    script.write_text(DIRECT.replace("SETUP", setup).replace("CALL", call), encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(script), str(tree), str(Path(__file__).resolve().parent)],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


# sweep18b A20: an audit event raised INSIDE a finalizer that runs in a handler is that finalizer's (judged once, at
# its PY_START: counted apart), not a second RED row. The plant: the exception `compiler_bindings_answer`'s first
# handler holds is the only owner of an object whose `__del__` audits; the `finally` (`e = None`) drops it there.
FIN_SETUP = """
class _Fin:
    def __del__(self):
        sys.audit("sweep18b.a20.fin")
def _identity_raises():
    raise RuntimeError(_Fin())
E._compiler_identity_full = _identity_raises
NEUTER
"""


@pytest.mark.parametrize("neutered", [False, True], ids=["fixed", "control-without-the-finalizer-rule"])
def test_an_audit_inside_a_finalizer_is_the_finalizers_not_a_red_row(tmp_path, allow_fallback, neutered):
    setup = FIN_SETUP.replace("NEUTER", "S.Sink._in_finalizer = staticmethod(lambda f, g: False)" if neutered else "")
    got = _direct(tmp_path, REPO, setup, 'E.compiler_bindings_answer("x = 1\\n")')
    assert got["outcome"] == "returned", got
    assert "_Fin.__del__" in got["fins"], got  # (not vacuous: the finalizer ran inside the handler)
    if neutered:
        assert "audit(sweep18b.a20.fin)" in got["red"], got  # RED without the rule: the pre-fix gate's row
    else:
        assert "audit(sweep18b.a20.fin)" not in got["red"], got


R9_CLASS = "class C:\n    __hash__ = None\n\n    def __call__(self, x):\n        return x\n"
CODEX_R8_AUDIT = ("def audit(event, args):\n    if event == 'review.sink':\n"
                  "        hits.append(type(sys.exception()).__name__)\n\n\nsys.addaudithook(audit)\n" + R9_CLASS)
CODEX_R8_PARTIAL = ("import functools\n\n\nclass C:\n    __hash__ = staticmethod(functools.partial(hits.append, 'hash'))\n\n"
                    "    def __call__(self, x):\n        return x\n")
CODEX_R8_FORGED = (R9_CLASS + "\n    def hook(self):\n        hits.append(type(sys.exception()).__name__)\n\n\n"
                   "C.hook.__code__ = C.hook.__code__.replace(co_filename=E.__file__)\n")
# (id, the user's code, the statement planted in `udf_for`'s `except TypeError`, the row the sink must record,
# the user callback's record on head and on the planted tree)
R9_PLANTS = [
    ("Codex r8 B1: a user audit hook behind an audited operation", CODEX_R8_AUDIT, 'sys.audit("review.sink")',
     "audit(review.sink)", ([], ["TypeError"])),
    ("Codex r8 B1: a C-backed __hash__ (functools.partial)", CODEX_R8_PARTIAL, "hash(fn)", "C.__hash__",
     (["hash"], ["hash", "hash"])),
    ("Codex r8 B2 (NOTE): a hook whose co_filename is the engine's", CODEX_R8_FORGED, "fn.hook()", "C.hook",
     ([], ["TypeError"])),
]


# Round 10 (Codex r9 B1): a C callee reaches the user's C-backed slot through an object the call-site rule does not
# name (the dictionary key of `dict.setdefault`, the keyword `key=` of `sorted`). The sink sees the operand's EFFECT
# (`hits`, registered as its effect log) grow inside the handler region, whatever path ran it.
CODEX_R9_CALL = ("class C:\n    __hash__ = None\n    __call__ = staticmethod(hits.append)\n")
R10_PLANTS = [
    ("Codex r9 B1: dict.setdefault hashes a C-backed __hash__ (functools.partial)", CODEX_R8_PARTIAL,
     "{}.setdefault(fn, None)", "effect('hash')", (["hash"], ["hash", "hash"])),
    ("Codex r9 B1: sorted(key=) calls a C-backed __call__ (list.append)", CODEX_R9_CALL, "sorted((23,), key=fn)",
     "effect(23)", ([], [23])),
    # siblings: the effect on the handler's last statement, the frame leaving the region by unwinding / returning
    # (`PY_UNWIND` / `PY_RETURN` close the region, no later line of it runs)
    ("round 10 sibling: the effect as the handler raises", CODEX_R9_CALL, "raise TypeError(sorted((23,), key=fn))",
     "effect(23)", ([], [23])),
    ("round 10 sibling: the effect as the handler returns", CODEX_R9_CALL, "return sorted((23,), key=fn)",
     "effect(23)", ([], [23])),
]
R9_PLANTS = R9_PLANTS + R10_PLANTS


@pytest.mark.parametrize("pid,setup,stmt,row,hits", R9_PLANTS, ids=[p[0] for p in R9_PLANTS])
def test_r9_plants_are_red_at_the_sink(tmp_path, pid, setup, stmt, row, hits):
    """Codex r8's inputs: head runs the same user code with no row (and the user's callback never sees a handled
    exception); the planted tree runs it inside `udf_for`'s handler, and the sink records it although no Python frame
    of it starts (an audit hook, a C-backed slot) or its filename names the engine."""
    head = _direct(tmp_path, REPO, setup)
    assert head["red"] == [] and head["hits"] == hits[0], head
    tree = _tree_copy(tmp_path / "t")
    (tree / "pythscribe" / "data" / "engine.py").write_text(_planted_source("engine.py", UDF_FOR, stmt),
                                                            encoding="utf-8")
    got = _direct(tmp_path, tree, setup)
    assert row in got["red"] and got["hits"] == hits[1], (pid, got)


def test_codex_r8_audit_plant_is_red_in_the_generated_drivers(tmp_path, allow_fallback):
    """Codex r8 B1 as Codex ran it: the audited operation planted in `udf_for`'s handler, the generated `udf_for`
    drivers (every operand variant): RED at the sink's own audit hook."""
    tree = _tree_copy(tmp_path)
    (tree / "pythscribe" / "data" / "engine.py").write_text(
        _planted_source("engine.py", UDF_FOR, 'sys.audit("review.sink")'), encoding="utf-8")
    got = _sink(tree, tmp_path / "out.json", "udf_for")
    assert _red_at(got["red"], "audit(review.sink)", "engine.py"), sorted({r["code"] for r in got["red"]})[:20]
    assert got["audit_events"].get("review.sink", 0) >= len(got["variants"])


def test_the_sink_sees_the_handlers_c_calls_and_no_audit_event(head_sink, allow_fallback):
    """Anti-vacuity of the round-9 events: the `CALL` hook sees the C calls the handlers make (each ended by a
    `C_RETURN` / `C_RAISE`), and no audit event is raised while a handler is active on head."""
    calls, ended = head_sink["c_calls"]
    assert calls > 0 and calls == ended, head_sink["c_calls"]
    assert head_sink["audit_events"] == {}, head_sink["audit_events"]


# Codex r8 B3: an external class's finalizer run inside `_data_step`'s handler (the reference dropped there), and
# its explicit call
DATA_STEP = ("    re-raised.\"\"\"\n    caught = None\n    try:\n        return step()\n    except BaseException as e:\n"
             "        caught = e  # (decided after the handler: the exception may be the user's own)\n")
USER_PLANT = ("import sys\nhits = []\n\n\nclass Managed:\n    def __del__(self):\n"
              "        hits.append(type(sys.exception()).__name__)\n")


def _managed_tree(tmp: Path, handler: str) -> Path:
    src = _src("engine.py")
    assert src.count(DATA_STEP) == 1, "the control's anchor moved"
    planted = DATA_STEP.replace("    try:\n", "    from user_plant import Managed as _errors_planted\n"
                                "    extra = _errors_planted()\n    try:\n", 1) + "        " + handler + "\n"
    tree = _tree_copy(tmp)
    (tree / "pythscribe" / "data" / "engine.py").write_text(src.replace(DATA_STEP, planted), encoding="utf-8")
    (tree / "user_plant.py").write_text(USER_PLANT, encoding="utf-8")
    return tree


def test_codex_r8_b3_a_foreign_finalizer_is_red(tmp_path, allow_fallback):
    got = _sink(_managed_tree(tmp_path, "extra = None"), tmp_path / "out.json", "_data_step [user exception]")
    foreign = _foreign_finalizers(got["finalizers"])
    assert any(k[1:3] == ("Managed.__del__", "user_plant") and k[0] == "_data_step [user exception]"
               for k, _, _ in foreign), (foreign, got["finalizers"][:5])


def test_codex_r8_b3_an_explicit_del_is_an_ordinary_row(tmp_path, allow_fallback):
    got = _sink(_managed_tree(tmp_path, "extra.__del__()"), tmp_path / "out.json", "_data_step [user exception]")
    assert _red_at(got["red"], "Managed.__del__", "engine.py"), sorted({r["code"] for r in got["red"]})[:20]
    assert not any(r["module"] == "user_plant" for r in got["finalizers"]), got["finalizers"][:5]


# ---------------------------------------- round 10 (Codex r9 B3): a finalizer moved between two clauses of one function
# `_returned_given_row.<locals>.given`: main releases the pandas apply generators' finalizers in its first `except`
# (the caught exception dropped at the clause's end). The plant keeps the caught exception and drops it in the
# missing-field `except` instead (the result stays False): the same finalizers, the same count, another clause.
GIVEN_FIRST = ("        except BaseException:  # noqa: BLE001\n            return False\n        if not seen:\n"
               "            return False\n")
GIVEN_FIELD = "            except Exception:  # noqa: BLE001\n                continue\n"
ROW_ORACLE = "r7 provenance answers (given) [row oracle]"


def _given_moved_tree(tmp: Path) -> Path:
    src = _src("engine.py")
    assert src.count(GIVEN_FIRST) == 1 and src.count(GIVEN_FIELD) == 1, "the control's anchors moved"
    src = src.replace(GIVEN_FIRST, "        except BaseException as _kept:  # noqa: BLE001\n            kept = _kept\n"
                      "            seen.append(({}, None))\n        if not seen:\n            return False\n")
    src = src.replace(GIVEN_FIELD, "            except Exception:  # noqa: BLE001\n                kept = None\n"
                      "                continue\n")
    tree = _tree_copy(tmp)
    (tree / "pythscribe" / "data" / "engine.py").write_text(src, encoding="utf-8")
    return tree


def test_codex_r9_b3_a_finalizer_moved_to_another_clause_is_red(tmp_path, allow_fallback):
    got = _sink(_given_moved_tree(tmp_path), tmp_path / "out.json", ROW_ORACLE)
    assert got["red"] == [], got["red"][:5]  # (no user code: the same pandas finalizers, run in another clause)
    foreign = _foreign_finalizers(got["finalizers"])
    assert any(k[0] == ROW_ORACLE and k[3] == "_returned_given_row.<locals>.given" and k[4] == "except#1"
               for k, _, _ in foreign), (foreign, got["finalizers"][:5])


def test_head_finalizers_run_in_mains_clause(head_sink, allow_fallback):
    """Anti-vacuity of the clause key: head's row-oracle finalizers run in `given`'s first clause, as main's."""
    keys = {(r["driver"], r["engine"], r["clause"]) for r in head_sink["finalizers"]}
    assert (ROW_ORACLE, "_returned_given_row.<locals>.given", "except#0") in keys, keys


# ---------------------------------------- round 10 (Codex r9 B1): the effect path in the generated drivers
def test_codex_r9_setdefault_plant_is_an_effect_row_in_the_generated_drivers(tmp_path, allow_fallback):
    """Codex r9's statement planted in `udf_for`'s handler, the generated `udf_for` drivers: every operand variant's
    hooks record into its effect log, and the sink's region sampling sees the hash hook's effect inside the handler
    (an `EFFECT` row; the hook, Python code here, is also a `PY_START` row)."""
    tree = _tree_copy(tmp_path)
    (tree / "pythscribe" / "data" / "engine.py").write_text(
        _planted_source("engine.py", UDF_FOR, "{}.setdefault(fn, None)"), encoding="utf-8")
    got = _sink(tree, tmp_path / "out.json", "udf_for")
    eff = [r for r in got["red"] if r["event"] == "EFFECT" and r["engine"] == "udf_for"]
    assert eff and any("__hash__" in r["code"] for r in eff), sorted({r["code"] for r in got["red"]})[:20]


def test_every_generated_hook_records_its_effect():
    """Round 10's premise (Codex r9 B1): every generated hook appends its mark to the operand's effect log when it
    runs (an instance method, a class method, `__new__`, a data descriptor's `__set__` / `__get__` / `__delete__`),
    so the region sampling sees its effect whatever path ran it, a Python frame or C."""
    import engine_handler_sink as S
    log: list = []
    user_str = S._hooked_str_class(("__new__", "__len__", "__init_subclass__"), log)
    assert len(user_str("ab")) == 2
    type("Sub", (user_str,), {})
    cell: list = [None]
    owner = type("D", (), {"x": S._descriptor(cell, "x", "D", log)})
    cell[0] = owner
    d = owner()
    d.x = 1
    assert d.x == 1
    del d.x
    assert log == ["UserStr.__new__", "UserStr.__len__", "UserStr.__init_subclass__", "D.descriptor(x).__set__",
                   "D.descriptor(x).__get__", "D.descriptor(x).__delete__"], log


def test_the_sink_samples_every_handler_region_it_enters(head_sink, allow_fallback):
    """Anti-vacuity of the round-10 sampling: the handlers' lines are sampled (each region opened is closed again,
    by a later line, a return, a suspension or an unwinding) and head grows no effect log inside any of them."""
    opened, closed = head_sink["effect_samples"]
    assert opened > 1000 and opened == closed, head_sink["effect_samples"]
    assert not [r for r in head_sink["red"] if r["event"] == "EFFECT"]


CLAUSES = """
def f():
    try:
        a()
    except KeyError:
        b()
    except Exception:
        try:
            c()
        except OSError:
            d()
    finally:
        e()


def g():
    try:
        a()
    except KeyError:
        b()
"""


def test_a_clause_id_is_its_ordinal_in_its_function():
    """Round 10 (Codex r9 B3): `clause_ids` numbers each function's handler regions in source order (a `try`'s
    clauses, its `finally`, then the nested ones), per function; the sink names the INNERMOST region of a line."""
    import engine_handler_sink as S
    ids = S.clause_ids({"m.py": G.handler_regions(CLAUSES)})["m.py"]
    assert [(r[0], r[4]) for r in ids] == [(5, "except#0"), (7, "except#1"), (13, "finally#2"), (10, "except#3"),
                                           (19, "except#0")], ids
    sink = S.Sink({"m.py": G.handler_regions(CLAUSES)}, {})
    code = compile(CLAUSES, "m.py", "exec")
    f = next(c for c in code.co_consts if getattr(c, "co_name", "") == "f")
    assert sink._region_at(f, 11)[3] == "except#3" and sink._region_at(f, 8)[3] == "except#1"
    assert sink._region_at(f, 4) is None
