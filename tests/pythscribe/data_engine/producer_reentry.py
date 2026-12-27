"""An Arrow C-data export released on a thread that is already inside the producer's own code (#630, floor M7), run
in a CHILD process.

The scenarios here can deadlock: the floor test's when the producer regresses, the control's by design (it plants a
plain lock around every release callback, the pre-#630 producer's design). A deadlocked thread never unwinds, so
whatever it planted (a replaced `ExportedArray.__arrow_c_array__`, a held lock) stays in its process for good; CPython
cannot stop or unwind another thread. So no scenario runs in the test process: each runs in a child started through
THE capped spawner (`tests/conformance/spawn.run_capped`), which terminates and reaps it on its timeout, and the test
process then checks that its own producer is untouched and still round-trips.

The child is `python -c CHILD_MAIN <package root> <cdata file> <mode...>` (`<package root>` holds the `pythscribe`
package; `<cdata file>` is the `_cdata.py` it must load; mode `sweep`, or `case <scenario> <lock|nolock>`).
Imports only the producer and its layout table (no pandas, numpy or pyarrow).
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCENARIOS = ("schema_only", "array_only", "both", "by_gc")
CASE_TIMEOUT = 300  # s: the spawner's backstop for one case child (start, imports and the scenario)
HANG_AFTER_ENTER = 10.0  # s after the child ENTERS the scenario (which returns in milliseconds): a deadlock
SWEEP_TIMEOUT = 180  # s: the spawner's backstop for the sweep child (under 1 s normally; each case has a 10 s deadline)
CASE_JOIN = 10.0  # s: one sweep case's deadline inside the sweep child
CHILD_CAP = 2 << 30  # the child's memory cap (it holds a few exported structs at a time)
PYTEST_CAP = 2 << 30


# ------------------------------------------------------------------------------------------------- the scenarios
def release_paths(cdata, layout):
    """(name, scenario): every way an exported struct's release callback can be made to run -- each capsule alone,
    both, and a cyclic-GC pass (what triggered it on CPython 3.12) freeing them."""
    import gc
    from array import array

    def export():
        return cdata.ExportedArray(layout.INT64, 2, array("q", [1, 2]).tobytes()).__arrow_c_array__()

    def schema_only():
        sc, ar = export()
        del sc
        del ar

    def array_only():
        sc, ar = export()
        del ar
        del sc

    def both():
        caps = export()
        del caps

    def by_gc():
        cyc = [export()]
        cyc.append(cyc)  # unreachable only through the collector
        del cyc
        gc.collect()

    return [("schema_only", schema_only), ("array_only", array_only), ("both", both), ("by_gc", by_gc)]


def inside_the_producer(cdata, layout, scenario, at, lock=None):
    """Export one array and drop both capsules; at the `at`-th line event in producer code run `scenario` on this
    thread (`at` = -1: only count the line events). `lock` is the control, the pre-#630 producer's design: every exported
    struct's release runs under that plain lock (a thunk swapped into the struct takes it, then calls the producer's
    release). Returns (line events, whether the scenario ran inside a release callback). It replaces the class's
    `__arrow_c_array__` while it runs: call it only in a child process."""
    import ctypes as C
    from array import array

    here = os.path.normcase(os.path.abspath(cdata.__file__))
    n, inside = [0], [False]

    def local(frame, event, arg):
        if event == "line":
            k, n[0] = n[0], n[0] + 1
            if k == at:
                # a release callback of any producer design (`release`; before #630 `_array_release` / `_schema_release`)
                inside[0] = frame.f_code.co_name.endswith("release")
                scenario()  # runs untraced (CPython suspends tracing inside a trace function)
        return local

    def call(frame, event, arg):
        return local if os.path.normcase(os.path.abspath(frame.f_code.co_filename)) == here else None

    real = cdata.ExportedArray.__arrow_c_array__
    keep = []
    if lock is not None:
        get = C.PYFUNCTYPE(C.c_void_p, C.py_object, C.c_char_p)(("PyCapsule_GetPointer", C.pythonapi))

        def locked_export(self, requested_schema=None):
            caps = real(self, requested_schema)
            for cap, name, cls, proto in ((caps[0], b"arrow_schema", cdata.ArrowSchema, cdata.SCHEMA_RELEASE),
                                          (caps[1], b"arrow_array", cdata.ArrowArray, cdata.ARRAY_RELEASE)):
                s = cls.from_address(get(cap, name))
                producer = proto(C.cast(s.release, C.c_void_p).value)

                @proto
                def under_lock(p, _producer=producer):
                    with lock:
                        _producer(p)
                keep.append(under_lock)
                s.release = under_lock
            return caps
        cdata.ExportedArray.__arrow_c_array__ = locked_export
    sys.settrace(call)
    try:
        caps = cdata.ExportedArray(layout.INT64, 2, array("q", [3, 4]).tobytes()).__arrow_c_array__()
        del caps
    finally:
        sys.settrace(None)
        cdata.ExportedArray.__arrow_c_array__ = real
    return n[0], inside[0]


def first_line_inside_a_release(cdata, layout) -> tuple[int, list]:
    """(line events of one export, the line events at which a scenario runs inside a release callback)."""
    lines = inside_the_producer(cdata, layout, None, -1)[0]
    return lines, [k for k in range(lines) if inside_the_producer(cdata, layout, lambda: None, k)[1]]


# ------------------------------------------------------------------------------------------------------ the child
def _say(*words) -> None:
    print(*words, flush=True)  # flushed at once: a child terminated on its timeout keeps what it said


def _child_sweep(cdata, layout) -> int:
    """Every scenario at every line event of producer code, each on a daemon thread with a deadline; the first case
    that does not finish is reported and the child exits at once (its planted state dies with it)."""
    import gc
    import threading

    lines, in_release = first_line_inside_a_release(cdata, layout)
    _say("LINES", lines)
    _say("IN_RELEASE", *in_release)
    gc.collect()
    _say("LIVE_BEFORE", cdata.live_exports())
    for name, scenario in release_paths(cdata, layout):
        for k in range(lines):
            t = threading.Thread(target=lambda: inside_the_producer(cdata, layout, scenario, k), daemon=True)
            t.start()
            t.join(CASE_JOIN)
            if t.is_alive():
                _say("HUNG", name, k)
                os._exit(1)
            _say("OK", name, k)  # the parent requires one per (scenario, line event): silence is never a pass
    gc.collect()
    _say("LIVE_AFTER", cdata.live_exports())
    _say("NONE_KEYS", len([k for k in cdata._CAPSULE_STRUCTS if k is None]))
    _say("SWEEP_DONE")
    return 0


def _child_case(cdata, layout, name: str, locked: bool) -> int:
    """One scenario, on the MAIN thread, at the first line event inside a release callback: it either returns or
    blocks for good, and then the parent's timeout terminates this process."""
    import threading

    at = first_line_inside_a_release(cdata, layout)[1][0]
    _say("AT", at)
    scenario = dict(release_paths(cdata, layout))[name]
    import faulthandler

    _say("ENTER", name)
    # the deadlock clock starts here, in the child, not at its spawn: a slow start is never a deadlock
    faulthandler.dump_traceback_later(HANG_AFTER_ENTER, exit=True)
    inside_the_producer(cdata, layout, scenario, at, threading.Lock() if locked else None)
    faulthandler.cancel_dump_traceback_later()
    _say("RETURNED", name)
    return 0


def _child(argv: list) -> int:
    root, want, mode, *rest = argv
    sys.path.insert(0, root)
    from pythscribe.data import _cdata as cdata
    from pythscribe.data import layout

    if os.path.normcase(os.path.realpath(cdata.__file__)) != os.path.normcase(os.path.realpath(want)):
        _say("WRONG_PRODUCER", cdata.__file__)
        return 2
    if mode == "sweep":
        return _child_sweep(cdata, layout)
    name, lock = rest
    return _child_case(cdata, layout, name, {"lock": True, "nolock": False}[lock])


# ----------------------------------------------------------------------------------------------------- the parent
def _spawn():
    path = os.path.join(HERE, os.pardir, os.pardir, "conformance")
    if path not in sys.path:
        sys.path.insert(0, path)
    import spawn  # noqa: E402  (THE capped spawner: Job Object on Windows, rlimit trampoline on POSIX)
    return spawn


def _producer_argv(*mode) -> list:
    from pythscribe.data import _cdata

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(_cdata.__file__))))
    return [sys.executable, "-c", CHILD_MAIN, HERE, root, os.path.abspath(_cdata.__file__), *mode]


# the child's entry: this module imported by path (it has no __main__ guard: it is not a gate entrypoint)
CHILD_MAIN = "import sys; sys.path.insert(0, sys.argv[1]); import producer_reentry as R; sys.exit(R._child(sys.argv[2:]))"


def scenario_verdict(name: str, locked: bool, timeout: float = CASE_TIMEOUT) -> str:
    """'returned' | 'deadlocked' | 'error: ...' for one scenario in its own child: 'deadlocked' only when the child
    entered the scenario, never returned, and the spawner terminated it on its timeout."""
    spawn = _spawn()
    return classify(*spawn.run_capped(_producer_argv("case", name, "lock" if locked else "nolock"),
                                      timeout=timeout, limit=CHILD_CAP))


HANG_BANNER = "Timeout ("  # the first line `faulthandler.dump_traceback_later` writes before it ends the process


def classify(rc: int, out: str, err: str) -> str:
    """One case child's verdict from what the spawner returned (see `scenario_verdict`)."""
    spawn = _spawn()
    said = out.split()
    entered, returned = "ENTER" in said, "RETURNED" in said
    if rc == 0 and entered and returned:
        return "returned"
    if entered and not returned and (rc == spawn.TIMEOUT_RC or (rc == 1 and HANG_BANNER in err)):
        return "deadlocked"
    return f"error: rc {rc}, out {out[-300:]!r}, err {err[-600:]!r}"


def scenario_verdicts(locked: bool, timeout: float = CASE_TIMEOUT) -> dict:
    """{scenario: verdict} for the four release paths, one child each, run four at a time."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=len(SCENARIOS)) as ex:
        return dict(zip(SCENARIOS, ex.map(lambda n: scenario_verdict(n, locked, timeout), SCENARIOS)))


def sweep(timeout: float = SWEEP_TIMEOUT) -> dict:
    """The floor sweep in one child: {'rc', 'lines', 'in_release', 'hung', 'ok', 'live', 'none_keys', 'done'};
    'ok' is the set of (scenario, line event) cases the child saw finish."""
    spawn = _spawn()
    rc, out, err = spawn.run_capped(_producer_argv("sweep"), timeout=timeout, limit=CHILD_CAP)
    got = {"rc": rc, "ok": set(), "hung": None, "done": False, "err": err[-600:]}
    for line in out.splitlines():
        head, *rest = line.split()
        if head == "LINES":
            got["lines"] = int(rest[0])
        elif head == "IN_RELEASE":
            got["in_release"] = [int(k) for k in rest]
        elif head in ("LIVE_BEFORE", "LIVE_AFTER"):
            got.setdefault("live", []).append(int(rest[0]))
        elif head == "NONE_KEYS":
            got["none_keys"] = int(rest[0])
        elif head == "HUNG":
            got["hung"] = (rest[0], int(rest[1]))
        elif head == "OK":
            got["ok"].add((rest[0], int(rest[1])))
        elif head == "SWEEP_DONE":
            got["done"] = True
    return got


def producer_intact(timeout: float = 10.0) -> list:
    """What is wrong with THIS process's producer after the children ran: the class's `__arrow_c_array__` must be the
    producer's own function, and a normal export -> `read_arrow` round-trip must finish and leave no live export."""
    import gc
    import struct
    import threading

    from pythscribe.data import _cdata as cd
    from pythscribe.data import layout as L

    bad = []
    f = cd.ExportedArray.__dict__.get("__arrow_c_array__")
    code = getattr(f, "__code__", None)
    if (getattr(f, "__qualname__", None) != "ExportedArray.__arrow_c_array__" or code is None
            or os.path.normcase(os.path.abspath(code.co_filename)) != os.path.normcase(os.path.abspath(cd.__file__))):
        bad.append(f"ExportedArray.__arrow_c_array__ is {getattr(f, '__qualname__', f)!r}, not the producer's")
    got = []

    def roundtrip():
        try:
            gc.collect()
            before = cd.live_exports()
            e = cd.ExportedArray(L.INT64, 3, struct.pack("<3q", 7, 0, -9), bytes([0b101]))
            col = cd.read_arrow(e, "r", cd.materialize)[0]
            gc.collect()
            got.append(((col.length, col.null_count, bytes(col.data)), before, cd.live_exports()))
        except BaseException as exc:  # reported, never left to the thread's excepthook
            got.append(exc)

    t = threading.Thread(target=roundtrip, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        bad.append(f"a normal export -> read_arrow round-trip did not finish in {timeout} s")
    elif isinstance(got[0], BaseException):
        bad.append(f"the round-trip raised {got[0]!r}")
    else:
        value, before, after = got[0]
        if value != (3, 1, struct.pack("<3q", 7, 0, -9)):
            bad.append(f"round-trip value {value!r}")
        if after != before:
            bad.append(f"live exports {before} -> {after} after the round-trip")
    return bad


def pytest_in_one_process(node_ids: list, timeout: float, env=None, cwd=None) -> tuple[int, str]:
    """`python -u -m pytest -v <node_ids>` in ONE child (the same test process for all of them), under the spawner's
    timeout: (rc, output). A hang is `spawn.TIMEOUT_RC`; unbuffered and verbose, so the output of a terminated child
    still names the test it hung in (pytest writes a test's node id before running it)."""
    spawn = _spawn()
    rc, out, err = spawn.run_capped([sys.executable, "-u", "-m", "pytest", "-v", "-p", "no:cacheprovider", *node_ids],
                                    cwd=cwd, env=env, timeout=timeout, limit=PYTEST_CAP)
    return rc, out + err
