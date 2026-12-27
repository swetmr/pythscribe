"""Generated sweep: every path that releases a struct exported by `pythscribe.data._cdata.ExportedArray`.

The contract is the Arrow C Data Interface's, as CPython-hosted consumers (pyarrow, polars) rely on it: each
exported struct is released EXACTLY ONCE on every path, the process completes, nothing stays registered after
a failed export, and a consumer reads back exactly the values the producer was given (judged bit-exact against
the CPython objects they encode).

Axes:
- release path: a consumer (`read_arrow`, its sink raising, pyarrow, polars); the capsule dropped by refcount;
  freed by the cyclic GC; a cyclic collection forced at EVERY line boundary of the producer and consumer code
  (`_cdata.py` frames) while garbage holding unconsumed capsules exists; an exception between export and
  consumption (traceback freed by refcount, or kept in a cycle); several threads exporting with capsule garbage;
  interpreter shutdown with the capsule held by each kind of binding the teardown clears (a capsule exported by a
  retired module generation included);
- module generations: the module reloaded / unloaded and re-imported 100 times, with no export outstanding and with
  exports outstanding across the reload or unload;
- failed export: an exception raised before EVERY line of `__arrow_c_array__`, and each `PyCapsule_New` refused;
- values (consumer rows): the edge catalogue per exported type x null positions x lengths 0 / 1 / n.
The line sets are generated from the code object under test (a dry run counts the line events), never listed.

Observables: completion (a hung child is killed and its row is HANG), exit code, stderr free of
`Exception ignored` / `Fatal Python error`, one release event per exported struct id (a counting thunk is swapped
into each exported struct, so every path that releases it is counted, interpreter teardown included), the registry
sizes after a collection, the values, and for generations the objects each module execution created that are still
alive (expected 0, as for any module that keeps nothing process-wide) and the growth of live ctypes function
pointers with the number of executions (expected 0).

Expectations come from CPython, never from the run under test. At teardown CPython either frees a container or keeps
it alive (a daemon thread's frame), and the sweep must release a struct exactly as often as CPython frees its
container: each shutdown row is therefore also run as an ORACLE child, in which `pythscribe.data._cdata` is an inert
plain-Python module and the container holds only a sentinel object whose `__del__` reports; the oracle's count is the
expected release count of the producer run.

Run: `main(["--repo", DIR, "--cdata", FILE, "--json", OUT])` (the test module calls `run`). `--cdata` loads another copy of
`_cdata.py` in place of the package's (the paired planted faults use it). Every child runs through the repository's
one capped spawner (`tests/conformance/spawn.run_capped`: a Job Object on Windows, an rlimit trampoline on POSIX)
with a hard timeout, and arms `faulthandler.dump_traceback_later` per row, a C watchdog that fires (and dumps the
hung stack) while the child is deadlocked, on every platform.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import struct
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CAP = 2 << 30
HANG_BANNER = "Timeout ("  # the first line `faulthandler.dump_traceback_later` writes before it exits the child
JOB_TIMEOUT = 600
IDLE_TIMEOUT = 60  # s without progress in ONE row (rows take well under 1 s): a hang, never a slow host
DEBUG_MALLOC = "debug"

INT64 = [0, 1, -1, 2**53, 2**53 + 1, 2**63 - 1, -2**63]
FLOAT64 = [0.0, -0.0, 0.5, -0.5, 1e300, 5e-324, math.inf, -math.inf, math.nan, -math.nan]
BOOL = [True, False]
UTF8 = ["", "a", "\U0001F600", "\x00", "é", "ascii ü 中"]  # a lone surrogate has no UTF-8 encoding
CATALOGUE = {"INT64": INT64, "FLOAT64": FLOAT64, "BOOL": BOOL, "UTF8": UTF8}
CONSUMERS = ("read_arrow", "read_arrow_sink_raises", "pyarrow", "polars")
OPTIONAL_CONSUMERS = ("pyarrow", "polars")
SHUTDOWN_HOLDERS = ("main_global", "main_cycle", "cdata_attr", "cdata_attr_module_alive", "builtins_attr",
                    "builtins_attr_with_module", "early_module", "daemon_thread", "retired_generation", "sys_attr",
                    "sys_attr_cycle")
GENERATIONS = 100
CDATA_NAME = "pythscribe.data._cdata"
# the oracle's stand-in for `_cdata`: a plain module whose functions and class reference its globals, as any module's
INERT_MODULE = "def f():\n    return K\nclass K:\n    def m(self):\n        return f\n"


def value_cases():
    """(case id, type, values-with-None) over the catalogue: the whole list, None at the first / a middle / the last
    position, a 1-element list per value, and the empty list."""
    for t, vals in CATALOGUE.items():
        yield f"{t}:all", t, list(vals)
        for pos in ("first", "mid", "last"):
            v = list(vals)
            v[{"first": 0, "mid": len(v) // 2, "last": len(v) - 1}[pos]] = None
            yield f"{t}:null_{pos}", t, v
        yield f"{t}:all_null", t, [None] * 3
        for i, x in enumerate(vals):
            yield f"{t}:one_{i}", t, [x]
        yield f"{t}:empty", t, []


# ------------------------------------------------------------------------------------------------- child
def debug_hooks_active(C) -> bool:
    """True iff CPython's debug memory hooks are installed (`PYTHONMALLOC=debug`). With them `_PyMem_DebugRawFree`
    fills every freed block with PYMEM_DEADBYTE (0xDD), so a release path reading memory a retired module execution
    freed (a capsule name, a struct string) never sees the old bytes, on any host: its row goes RED by itself, not by
    heap history. Observed, not read from the environment: `_PyMem_DebugRawAlloc` fills a fresh block with
    PYMEM_CLEANBYTE (0xCD), which no other allocator does."""
    alloc = C.PYFUNCTYPE(C.c_void_p, C.c_size_t)(("PyMem_Malloc", C.pythonapi))
    free = C.PYFUNCTYPE(None, C.c_void_p)(("PyMem_Free", C.pythonapi))
    p = alloc(64)
    try:
        return C.string_at(p, 64) == bytes([0xCD]) * 64
    finally:
        free(p)


def _child(args) -> None:  # noqa: C901 (one generated driver per path kind)
    import ctypes as C
    import faulthandler
    import gc
    import importlib
    import importlib.util
    import inspect
    import threading
    import types
    import weakref
    if not debug_hooks_active(C):
        os.write(2, b"CHILD debug memory hooks inactive\n")
        sys.exit(3)
    if args.no_optional:  # a host without the optional consumers (e.g. an interpreter with no pyarrow / polars wheel)
        for m in OPTIONAL_CONSUMERS:
            sys.modules[m] = None  # CPython's marker for "not importable": `import pyarrow` raises ModuleNotFoundError
    sys.path.insert(0, args.repo)
    import pythscribe.data  # noqa: F401  (the package the module under test lives in)
    from pythscribe.data import layout as L

    def load():
        """A fresh execution of the module under test, registered as the package's `_cdata`."""
        if args.oracle:
            mod = types.ModuleType(CDATA_NAME)
            exec(INERT_MODULE, mod.__dict__)
        elif args.cdata:
            spec = importlib.util.spec_from_file_location(CDATA_NAME, args.cdata, submodule_search_locations=None)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[CDATA_NAME] = mod
            spec.loader.exec_module(mod)
        else:
            mod = importlib.import_module(CDATA_NAME)
        sys.modules[CDATA_NAME] = mod
        pythscribe.data._cdata = mod
        return mod

    def unload():
        sys.modules.pop(CDATA_NAME, None)
        pythscribe.data.__dict__.pop("_cdata", None)

    def reload(mod):
        """`importlib.reload`: the module's code executed again in the same namespace. A `--cdata` copy is executed
        from its own file (`importlib.reload` would find the package's `_cdata.py` by name)."""
        if args.oracle:
            exec(INERT_MODULE, mod.__dict__)
            return mod
        if args.cdata:
            importlib.util.spec_from_file_location(CDATA_NAME, args.cdata).loader.exec_module(mod)
            return mod
        return importlib.reload(mod)

    CD = load()
    CDATA_FILE = None if args.oracle else os.path.normcase(os.path.abspath(CD.__file__))
    w = os.write

    def out(line: str) -> None:
        w(1, (line + "\n").encode())

    # counting thunks: swapped into every exported struct; immortal, and they read no global, so they also count
    # releases run during interpreter teardown
    incref = C.PYFUNCTYPE(None, C.py_object)(("Py_IncRef", C.pythonapi))

    # Both helpers below are built in a FRESH globals dict: a function keeps its globals alive, and an immortal
    # thunk defined here would otherwise keep this script's `__main__` namespace (a holder under test) alive.
    fresh: dict = {"__builtins__": __builtins__, "w": w}
    # The counting thunk calls the producer's callback by ADDRESS: holding the producer's thunk object would keep it
    # alive through teardown and hide a producer that fails to keep its own code alive. It uses only ctypes' own
    # prototypes and the private_data offset (an int), so it holds no object of any execution of the module under
    # test (the generations rows count those).
    # After the producer's callback returns, the struct must be marked released (`release == NULL`, the Arrow C Data
    # Interface's rule a consumer relies on); an unmarked struct is reported (`U`), with or without pyarrow installed.
    exec("def counting(tag, addr, private_at, release_at, proto, slot, incref, w):\n"
         "    @proto\n"
         "    def cnt(p, _w=w, _tag=tag, _proto=proto, _addr=addr, _at=private_at, _rel=release_at, _slot=slot):\n"
         "        pid = _slot(p + _at).value or 0\n"
         "        _w(1, b'R ' + _tag + b' %d\\n' % pid)\n"
         "        _proto(_addr)(p)\n"
         "        if _slot(p + _rel).value:\n"
         "            _w(1, b'U ' + _tag + b' %d\\n' % pid)\n"
         "    incref(cnt)\n"
         "    return cnt\n"
         "class Sentinel:\n"
         "    # the CPython oracle for teardown: its __del__ runs iff CPython frees the container it shares\n"
         "    def __del__(self, _w=w):\n"
         "        _w(1, b'D\\n')\n", fresh)
    fresh_counting = fresh["counting"]

    voidp_fn, slot = C.CFUNCTYPE(None, C.c_void_p), C.c_void_p.from_address
    addr_of = lambda f: C.cast(f, C.c_void_p).value  # noqa: E731
    # the ABI offsets of the two struct members the sweep reads (Arrow C Data Interface layout, 64-bit)
    at = {"S": (CD.ArrowSchema.release.offset, CD.ArrowSchema.private_data.offset),
          "A": (CD.ArrowArray.release.offset, CD.ArrowArray.private_data.offset)} if not args.oracle else {}
    cnt = {k: fresh_counting(k.encode(), addr_of(getattr(CD, "_schema_release" if k == "S" else "_array_release")),
                             at[k][1], at[k][0], voidp_fn, slot, incref, w) for k in at}
    get_ptr = C.PYFUNCTYPE(C.c_void_p, C.py_object, C.c_char_p)(("PyCapsule_GetPointer", C.pythonapi))
    get_valid = C.PYFUNCTYPE(C.c_int, C.py_object, C.c_char_p)(("PyCapsule_IsValid", C.pythonapi))

    def export(ea):
        sc, ac = ea.__arrow_c_array__()
        for k, cap, nm in (("S", sc, b"arrow_schema"), ("A", ac, b"arrow_array")):
            ptr = get_ptr(cap, nm)
            out(f"E {k} {slot(ptr + at[k][1]).value}")
            slot(ptr + at[k][0]).value = addr_of(cnt[k])
        return sc, ac

    class Producer:  # a PyCapsule producer whose capsules are counted
        def __init__(self, ea):
            self.ea = ea

        def __arrow_c_array__(self, requested_schema=None):
            return export(self.ea)

    def encode(t, vals):
        n = len(vals)
        validity = None
        if any(v is None for v in vals):
            bits = bytearray((n + 7) // 8)
            for i, v in enumerate(vals):
                if v is not None:
                    bits[i >> 3] |= 1 << (i & 7)
            validity = bytes(bits)
        if t == "INT64":
            return CD.ExportedArray(L.INT64, n, struct.pack(f"<{n}q", *[0 if v is None else v for v in vals]), validity)
        if t == "FLOAT64":
            return CD.ExportedArray(L.FLOAT64, n, struct.pack(f"<{n}d", *[0.0 if v is None else v for v in vals]),
                                    validity)
        if t == "BOOL":
            bits = bytearray((n + 7) // 8)
            for i, v in enumerate(vals):
                if v:
                    bits[i >> 3] |= 1 << (i & 7)
            return CD.ExportedArray(L.BOOL, n, bytes(bits), validity)
        offs, data = [0], b""
        for v in vals:
            data += (v or "").encode()
            offs.append(len(data))
        return CD.ExportedArray(L.UTF8, n, data, validity, struct.pack(f"<{n + 1}i", *offs))

    def key(v):  # bit-exact: the sign of zero and of NaN are part of the value
        if isinstance(v, float):
            return ("f", struct.pack("<d", v))
        return (type(v).__name__, v)

    def decode(col):
        n = col.length
        valid = [True] * n if col.validity is None else [bool(col.validity[i >> 3] >> (i & 7) & 1) for i in range(n)]
        data = bytes(col.data)
        if col.type_tag == L.INT64:
            vals = list(struct.unpack(f"<{n}q", data))
        elif col.type_tag == L.FLOAT64:
            vals = list(struct.unpack(f"<{n}d", data))
        elif col.type_tag == L.BOOL:
            vals = [bool(data[i >> 3] >> (i & 7) & 1) for i in range(n)]
        else:
            o = struct.unpack(f"<{n + 1}i", bytes(col.offsets))
            vals = [data[o[i]:o[i + 1]].decode() for i in range(n)]
        return [v if ok else None for v, ok in zip(vals, valid)]

    def consume(how, ea):
        p = Producer(ea)
        if how == "read_arrow":
            return CD.read_arrow(p, "x", lambda col: decode(CD.materialize(col)))[0]
        if how == "read_arrow_sink_raises":
            try:
                CD.read_arrow(p, "x", lambda col: 1 // 0)
            except ZeroDivisionError:
                return "raised"
            return "did not raise"
        if how == "pyarrow":
            import pyarrow as pa
            return pa.Array._import_from_c_capsule(*export(ea)).to_pylist()
        import polars as pl
        return pl.Series(p).to_list()

    class Cycle:
        def __init__(self, ea):
            self.me = self
            self.caps = export(ea)

    def small():
        return CD.ExportedArray(L.INT64, 4, (7).to_bytes(8, "little") * 4)

    def registry():  # the public count of unreleased exports, and the structs kept for live capsules
        return CD.live_exports(), len(CD._CAPSULE_STRUCTS)

    def arrow_capsules(tb):
        """DANGLING Arrow capsules reachable from a traceback's frames: a capsule whose struct the producer no longer
        keeps (its destructor would read freed memory). Capsules are not GC-tracked, so they are found through the
        frames' locals and the containers those hold. Frames still executing (the observer's own) are skipped: the
        failed call returned nothing to them, and reading `f_locals` of a running frame on CPython <= 3.12 caches a
        snapshot on it (`_PyFrame_GetLocals`) that would keep the exception, and so this traceback, alive."""
        running, f = set(), sys._getframe()
        while f is not None:
            running.add(id(f))
            f = f.f_back
        seen, found, todo = set(), 0, []
        while tb is not None:
            if id(tb.tb_frame) not in running:
                todo.extend(tb.tb_frame.f_locals.values())
            tb = tb.tb_next
        while todo:
            o = todo.pop()
            if id(o) in seen:
                continue
            seen.add(id(o))
            if type(o).__name__ == "PyCapsule":
                for nm in (b"arrow_schema", b"arrow_array"):
                    if get_valid(o, nm) and get_ptr(o, nm) not in CD._CAPSULE_STRUCTS:
                        found += 1
            elif type(o) in (tuple, list):
                todo.extend(o)
        return found

    class Injected(MemoryError):
        """The injected allocation failure: a MemoryError that can be weakly referenced, so a row can prove the
        observation freed it."""

    def failed_export(call, what):
        """`call()` must raise MemoryError; no capsule of the failed export reachable from the exception's traceback
        may point at a struct the clean-up already unregistered, and afterwards nothing stays registered. The registry
        is judged only once the exception is known to be freed: a retention by the observation itself must never read
        as one by the producer."""
        gc.collect()
        before = registry()
        try:
            call()
        except MemoryError as e:
            caps = arrow_capsules(e.__traceback__)
            exc = weakref.ref(e)
        else:
            return f"the {what} did not surface"
        gc.collect()
        if exc() is not None:
            return "the observation kept the exception alive"
        after = registry()
        if caps:
            return f"{caps} capsule(s) of the failed export alive in its traceback over an unregistered struct"
        return "ok" if after == before else f"registry {before} -> {after} after a {what}"

    def row(rid, fn):
        faulthandler.dump_traceback_later(IDLE_TIMEOUT, exit=True)  # re-armed per row: a hung row is killed
        out(f"BEGIN {rid}")
        try:
            detail = fn()
        except BaseException as e:  # a row's own failure is its observable
            detail = f"raised {type(e).__name__}: {e}"
        gc.collect()
        out(f"END {rid} {json.dumps(detail)}")

    def line_events(code_filter, body):
        """Count the line events `body` produces in frames whose code passes `code_filter` (a dry run)."""
        n = [0]

        def tr(frame, event, arg):
            if event == "line":
                n[0] += 1
            return tr
        sys.settrace(lambda f, e, a: tr if code_filter(f.f_code) else None)
        try:
            body()
        finally:
            sys.settrace(None)
        return n[0]

    def at_line(code_filter, k, action, body):
        """Run `body`, calling `action()` at the k-th line event of a frame whose code passes `code_filter`."""
        n = [0]
        fired = [False]

        def tr(frame, event, arg):
            if event == "line":
                if n[0] == k and not fired[0]:
                    fired[0] = True
                    n[0] += 1
                    action()
                else:
                    n[0] += 1
            return tr
        sys.settrace(lambda f, e, a: tr if code_filter(f.f_code) else None)
        threading.settrace(lambda f, e, a: tr if code_filter(f.f_code) else None)
        try:
            body()
        finally:
            sys.settrace(None)
            threading.settrace(None)
        return fired[0]

    def retired(snapshots, mod):
        """Objects created by earlier executions of `mod` (weak references taken from each execution's namespace)
        that are still alive and are not part of the current execution's namespace."""
        gc.collect()
        current = {id(v) for v in vars(mod).values()}
        return sum(1 for r in snapshots if r() is not None and id(r()) not in current)

    def snapshot(mod, into):
        for v in vars(mod).values():
            if isinstance(v, types.ModuleType):
                continue
            try:
                into.append(weakref.ref(v))
            except TypeError:
                pass  # not weak-referenceable (ints, bytes, dicts, ...)

    def census():  # live ctypes function pointers (callbacks and prototypes' instances) in the process
        gc.collect()
        return sum(1 for o in gc.get_objects() if isinstance(o, C._CFuncPtr))

    kind = args.kind
    start = args.start
    if kind == "consume":
        cases = [(c, how) for how in CONSUMERS for c in value_cases()]
        for (cid, t, vals), how in cases[start:]:
            def body(how=how, t=t, vals=vals):
                if how in ("pyarrow", "polars"):
                    try:
                        __import__(how)
                    except ImportError:
                        return "SKIP"
                got = consume(how, encode(t, vals))
                if how == "read_arrow_sink_raises":
                    return "ok" if got == "raised" else got
                return "ok" if [key(v) for v in got] == [key(v) for v in vals] else f"values {got!r} != {vals!r}"
            row(f"consume:{how}:{cid}", body)
    elif kind == "drop":
        rows = [("drop:refcount", lambda: (export(small()), "ok")[1]),
                ("drop:cycle_gc", lambda: (Cycle(small()), gc.collect(), "ok")[2])]

        def exc_between(keep_cycle):
            def f():
                caps = export(small())  # noqa: F841 (held by the frame the traceback keeps)
                raise ValueError("between export and consumption")
            try:
                f()
            except ValueError as e:
                if keep_cycle:
                    holder = Cycle.__new__(Cycle)
                    holder.me, holder.tb = holder, e.__traceback__
            return "ok"
        rows += [("drop:exception_between_export_and_consume", lambda: exc_between(False)),
                 ("drop:exception_traceback_in_cycle", lambda: exc_between(True))]

        def threads():
            gc.set_threshold(1, 1, 1)

            def work():
                for _ in range(300):
                    Cycle(small())
                    export(small())
                    consume("read_arrow", small())
            ts = [threading.Thread(target=work) for _ in range(4)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            gc.set_threshold(2000, 10, 10)
            return "ok"
        rows.append(("drop:four_threads_with_capsule_garbage", threads))

        def counted():
            gc.collect()
            before = CD.live_exports()
            caps = export(small())
            held = CD.live_exports()
            del caps
            gc.collect()
            after = CD.live_exports()
            return "ok" if (held, after) == (before + 2, before) else f"live_exports {before} -> {held} -> {after}"
        rows.append(("drop:live_exports_counts_unreleased_structs", counted))
        for rid, fn in rows[start:]:
            row(rid, fn)
    elif kind == "gc_at_line":
        in_cdata = lambda code: os.path.normcase(os.path.abspath(code.co_filename)) == CDATA_FILE  # noqa: E731

        def body():
            CD.read_arrow(Producer(small()), "x", lambda col: col.length)
            export(small())
            small().__arrow_c_array__()  # uncounted: a capsule whose destructor calls the producer's release
        gc.disable()  # only the forced collections run: the line axis is deterministic
        n = line_events(in_cdata, body)
        out(f"LINES {n}")
        for k in range(start, n):
            def r(k=k):
                for _ in range(3):
                    Cycle(small())  # garbage holding unconsumed capsules: its collection runs their destructors
                    holder = Cycle.__new__(Cycle)
                    holder.me, holder.caps = holder, small().__arrow_c_array__()
                    del holder
                fired = at_line(in_cdata, k, gc.collect, body)
                return "ok" if fired else "line not reached"
            row(f"gc_at_line:{k}", r)
    elif kind == "fault_at_line":
        target = CD.ExportedArray.__arrow_c_array__.__code__
        is_export = lambda code: code is target  # noqa: E731
        types = [("INT64", [1, None]), ("UTF8", ["a", None, ""])]
        rid0 = 0
        for t, vals in types:
            n = line_events(is_export, lambda: encode(t, vals).__arrow_c_array__())
            out(f"LINES {t} {n}")
            for k in range(n):
                if rid0 >= start:
                    def r(k=k, t=t, vals=vals):
                        ea = encode(t, vals)

                        def boom():
                            raise Injected("injected")
                        return failed_export(lambda: at_line(is_export, k, boom, lambda: ea.__arrow_c_array__()),
                                             "injected fault")
                    row(f"fault_at_line:{t}:{k}", r)
                rid0 += 1
        real = CD._api.PyCapsule_New
        for which in (1, 2):
            if rid0 >= start:
                def r(which=which):
                    calls = [0]

                    def refusing(*a):
                        calls[0] += 1
                        if calls[0] == which:
                            raise Injected("PyCapsule_New refused")
                        return real(*a)
                    CD._api.PyCapsule_New = refusing
                    try:
                        return failed_export(lambda: small().__arrow_c_array__(), "refused capsule")
                    finally:
                        CD._api.PyCapsule_New = real
                row(f"capsule_new_refused:{which}", r)
            rid0 += 1
    elif kind == "generations":
        state = {"mod": CD}
        CD = None  # the driver keeps only `state["mod"]`: a reference here would keep the first execution alive

        def again(how):
            """One more execution of the module under test, by reload or by unload + import."""
            if how == "reload":
                state["mod"] = reload(state["mod"])
            else:
                unload()
                state["mod"] = load()
            return state["mod"]

        def executions(how):
            def r():
                snaps: list = []
                snapshot(state["mod"], snaps)
                again(how)
                cf1 = census()
                for _ in range(GENERATIONS - 1):
                    snapshot(state["mod"], snaps)
                    again(how)
                cf = census()
                kept = retired(snaps, state["mod"])
                return "ok" if (kept, cf - cf1) == (0, 0) else (
                    f"after {GENERATIONS} {how}s: {kept} objects of retired executions alive, live ctypes callbacks "
                    f"+{cf - cf1} over the last {GENERATIONS - 1}")
            return r

        def outstanding(how, consumer_moves):
            def r():
                mod = state["mod"]
                ExportedArray, move_out, release = mod.ExportedArray, mod._move_out, mod._release
                Schema, Array = mod.ArrowSchema, mod.ArrowArray
                ea = ExportedArray(L.INT64, 4, (7).to_bytes(8, "little") * 4)
                caps = export(ea)
                moved = (move_out(caps[0], b"arrow_schema", Schema), move_out(caps[1], b"arrow_array", Array)) \
                    if consumer_moves else ()
                if consumer_moves:
                    caps = None  # the consumer dropped the capsules and kept the moved structs
                snaps: list = []
                snapshot(mod, snaps)
                del ea, mod, ExportedArray, move_out, Schema, Array
                new = again(how)
                # the new execution exports while the retired one's export is still outstanding: both must be told
                # apart (ids, registry entries) and each released once
                later = export(new.ExportedArray(L.INT64, 2, (5).to_bytes(8, "little") * 2))
                values = [C.c_int64.from_address(s.buffers[1] + 8 * i).value for s in moved[1:] for i in range(4)]
                for s in moved:  # released by the consumer AFTER the producer's module was retired
                    release(s)
                del release, moved, caps, later
                if values not in ([], [7] * 4):
                    return f"the moved array reads {values} after the new execution exported"
                kept = retired(snaps, new)
                live = new.live_exports()
                return "ok" if (kept, live) == (0, 0) else f"{kept} retired objects alive, live_exports {live}"
            return r
        def lost_first_import_race():
            """Another thread stores this interpreter's copy between `_producer`'s lookup and its `setdefault` (forced:
            a line tracer stores a competing copy when the `setdefault` line starts). The module must adopt the
            winner's copy, and the loser's must be freed (not pinned)."""
            mod = state["mod"]
            key, line = mod._PRODUCER_KEY, None
            src = inspect.getsource(mod._producer).splitlines()
            first = mod._producer.__code__.co_firstlineno
            line = next((first + i for i, t in enumerate(src) if "setdefault(" in t and "_PRODUCER_KEY" in t), None)
            if line is None:
                return "the lookup-then-setdefault step is gone from _producer"
            winner = types.FunctionType(mod._abi_code.__code__, {"__builtins__": __builtins__}, "_abi_code")(
                C, __import__("itertools").count, CDATA_NAME, b"arrow_schema", b"arrow_array")
            del sys.__dict__[key]  # as in an interpreter that has not imported the module yet
            seen: dict = {}

            def tr(frame, event, arg):
                if event == "line" and frame.f_lineno == line and key not in sys.__dict__:
                    seen["loser"] = weakref.ref(frame.f_locals["made"]["schema_release"])
                    sys.__dict__[key] = winner
                return tr
            sys.settrace(lambda f, e, a: tr if f.f_code.co_name == "_producer" else None)
            try:
                unload()
                state["mod"] = new = load()
            finally:
                sys.settrace(None)
            gc.collect()
            got = new.read_arrow(new.ExportedArray(L.INT64, 1, (3).to_bytes(8, "little")), "x",
                                 lambda col: bytes(col.data))
            checks = {"traced": "loser" in seen, "adopted": new._schema_release is winner["schema_release"],
                      "loser_freed": "loser" in seen and seen["loser"]() is None,
                      "round_trip": got == [(3).to_bytes(8, "little")], "live": new.live_exports() == 0}
            return "ok" if all(checks.values()) else f"checks {checks}"
        rows = [(f"generations:{how}_x{GENERATIONS}", executions(how)) for how in ("reload", "unload")]
        rows += [(f"generations:export_outstanding_across_{how}:{'consumer_holds_moved_structs' if m else 'capsules_dropped'}",
                  outstanding(how, m)) for how in ("reload", "unload") for m in (False, True)]
        rows.append(("generations:first_import_race_lost", lost_first_import_race))
        for rid, fn in rows[start:]:
            row(rid, fn)
    elif kind == "shutdown":
        holder = args.holder
        faulthandler.dump_traceback_later(IDLE_TIMEOUT, exit=True)  # stays armed through the teardown
        out(f"BEGIN shutdown:{holder}")
        # one container: CPython frees both or neither. The oracle's container holds only the sentinel.
        caps = [None if args.oracle else export(small()), fresh["Sentinel"]()]
        if holder == "main_global":
            sys.modules["__main__"].HELD = caps
        elif holder == "main_cycle":
            c = Cycle.__new__(Cycle)
            c.me, c.caps = c, caps
        elif holder == "cdata_attr":
            CD.zz_held = caps
        elif holder == "builtins_attr":
            import builtins
            builtins.zz_held = caps
        elif holder == "cdata_attr_module_alive":
            # the module object stays alive into the teardown phase that clears live modules' globals (one extra
            # reference, as a C extension holding the module keeps), and its own namespace holds the capsule: the
            # destructor runs after `_cdata`'s globals were replaced by None
            incref(CD)
            CD.zz_held = caps
        elif holder == "builtins_attr_with_module":
            # the module object itself stays alive into the teardown phase that clears live modules' globals,
            # and the capsule is freed after that
            import builtins
            builtins.zz_mod, builtins.zz_held = CD, caps
        elif holder == "early_module":
            sys.modules["zz_early_holder"].held = caps
        elif holder == "retired_generation":
            # exported by an execution of the module that a reload then retired
            CD = reload(CD)
            sys.modules["__main__"].HELD = caps
        elif holder == "sys_attr":
            # `sys` is cleared after every other module, `_`-prefixed names first (pylifecycle.c
            # finalize_clear_sys_builtins_dict -> _PyModule_ClearDict): this binding is freed after them
            sys.zz_held = caps
        elif holder == "sys_attr_cycle":
            # ... and a cycle it held is freed only by the LAST collection of the teardown
            c = Cycle.__new__(Cycle)
            c.me, c.caps = c, caps
            sys.zz_held = c
            del c
        elif holder == "daemon_thread":
            ev = threading.Event()

            def hold(c=caps):
                ev.set()
                threading.Event().wait()  # never returns: the thread still holds the capsule at exit
            threading.Thread(target=hold, daemon=True).start()
            ev.wait()
        del caps
        out(f"END shutdown:{holder} \"ok\"")  # the release events arrive during teardown


# ------------------------------------------------------------------------------------------------ parent
def _spawn(repo, cdata, kind, start=0, holder=None, oracle=False, optional=True):
    """Run one child through the repository's capped spawner; (rc or None if it hung, stdout, stderr, hung)."""
    sys.path.insert(0, os.path.join(REPO, "tests", "conformance"))
    import spawn  # noqa: E402  (THE capped spawner: Job Object on Windows, rlimit trampoline on POSIX)
    # the child imports this module by path (no `__main__` entrypoint: the module is a library of the tests)
    cmd = [sys.executable, "-c", f"import sys; sys.path.insert(0, {HERE!r}); import cdata_release_sweep as S; "
           "S.main(sys.argv[1:])", "--child", kind, "--repo", repo, "--start", str(start)]
    if cdata:
        cmd += ["--cdata", cdata]
    if holder:
        cmd += ["--holder", holder]
    if oracle:
        cmd += ["--oracle"]
    if not optional:
        cmd += ["--no-optional"]
    # every child runs under CPython's debug memory hooks: a read of freed Python memory is then deterministic (0xDD)
    # on every host, so a release path that keeps a pointer into a retired execution's memory goes RED by itself,
    # never by heap history (the child verifies the hooks by observation, `debug_hooks_active`)
    env = os.environ | dict(PYTHONMALLOC=DEBUG_MALLOC)
    if kind == "shutdown" and holder == "early_module":
        # a module imported BEFORE `_cdata` (cleared after it at teardown) holds the capsule
        tmp = tempfile.mkdtemp(prefix="cdata_sweep_early_")
        with open(os.path.join(tmp, "zz_early_holder.py"), "w") as f:
            f.write("held = None\n")
        env["PYTHONPATH"] = tmp
        cmd[2] = "import zz_early_holder; " + cmd[2]
    rc, so, se = spawn.run_capped(cmd, env=env, timeout=JOB_TIMEOUT, limit=CAP)
    # a row that makes no progress for IDLE_TIMEOUT seconds is killed by the child's own watchdog (faulthandler);
    # the spawner's timeout is the backstop
    hung = rc == spawn.TIMEOUT_RC or (rc != 0 and HANG_BANNER in se)
    return (None if hung else rc), so, se, hung


def _finalized(so: str) -> int:
    return sum(1 for ln in so.splitlines() if ln == "D")


def _judge_job(repo, cdata, kind, holder=None, stop_on_bad=False, optional=True):
    """Run one job, restarting after a hung or crashed row; return {row id: verdict}."""
    rows: dict[str, str] = {}
    start = 0
    oracle = None
    if kind == "shutdown":
        orc, oso, ose, ohung = _spawn(repo, None, kind, 0, holder, oracle=True, optional=optional)
        if orc != 0 or f"END shutdown:{holder}" not in oso:
            return {f"shutdown:{holder}": f"ORACLE FAILED rc={orc} hung={ohung} {ose[-300:]!r}"}
        oracle = _finalized(oso)
    while True:
        rc, so, se, hung = _spawn(repo, cdata, kind, start, holder, optional=optional)
        exported: dict[tuple, str] = {}
        released: dict[tuple, int] = {}
        unmarked: set = set()
        cur, ends, begun, finalized = None, {}, [], 0
        for ln in so.splitlines():
            parts = ln.split(" ", 2)
            if parts[0] == "BEGIN":
                cur = parts[1]
                begun.append(cur)
            elif parts[0] == "E":
                exported[(parts[1], parts[2])] = cur
            elif parts[0] == "R":
                released[(parts[1], parts[2])] = released.get((parts[1], parts[2]), 0) + 1
            elif parts[0] == "U":
                unmarked.add((parts[1], parts[2]))
            elif parts[0] == "D":
                finalized = finalized + 1
            elif parts[0] == "END":
                ends[parts[1]] = (json.loads(parts[2]), dict(released))
        bad_stderr = [x for x in se.splitlines() if "Exception ignored" in x or "Fatal Python error" in x
                      or x.startswith("Traceback")]
        for rid in begun:
            if rid not in ends:
                rows[rid] = "HANG" if hung else f"CRASH rc={rc}"
                continue
            detail, rel_at_end = ends[rid]
            ids = [k for k, r in exported.items() if r == rid]
            if detail == "SKIP":
                rows[rid] = "SKIP"
                continue
            verdict = "ok" if detail == "ok" else f"FAIL {detail}"
            if verdict == "ok":
                counts = released if kind == "shutdown" else rel_at_end
                # at teardown CPython frees a container or leaves it alive (a daemon thread's frame): the struct is
                # released exactly as often as CPython, run without the producer (the oracle child), finalizes it
                want = oracle if kind == "shutdown" else 1
                wrong = {f"{k[0]}{k[1]}": counts.get(k, 0) for k in ids if counts.get(k, 0) != want}
                if wrong:
                    verdict = f"FAIL release count per struct {wrong}"
                elif any(k in unmarked for k in ids):
                    verdict = "FAIL the release callback left the struct unmarked (release != NULL)"
                elif any(released.get(k, 0) > 1 for k in ids):
                    verdict = "FAIL released twice"
            if verdict == "ok" and kind == "shutdown" and finalized != oracle:
                verdict = f"FAIL the container was finalized {finalized} time(s), CPython without the producer: {oracle}"
            if verdict == "ok" and kind == "shutdown" and (rc != 0 or bad_stderr):
                verdict = f"FAIL rc={rc} stderr={bad_stderr[:2]}"
            if kind == "shutdown":
                NOTES[rid] = "freed at teardown" if oracle else "kept alive at teardown (no finaliser runs)"
            rows[rid] = verdict
        if kind != "shutdown" and rc == 0 and bad_stderr:
            for rid in begun:
                if rows.get(rid) == "ok":
                    rows[rid] = f"FAIL stderr {bad_stderr[:1]}"
        if kind != "shutdown" and begun and begun[-1] in ends and (hung or rc != 0):
            # every row ended, then the process did not complete (a crash or a hang at interpreter teardown, e.g. a
            # capsule destructor reading freed memory): the job is RED, never "all rows ok"
            rows[f"{kind}:exit"] = "HANG after the last row" if hung else f"FAIL exit rc={rc} {se[-300:]!r}"
            return rows
        if stop_on_bad and any(v not in ("ok", "SKIP") for v in rows.values()):
            return rows
        if hung or (rc not in (0, None) and begun and begun[-1] not in ends):
            # resume after the row that hung or crashed (rows run in the job's own index order)
            start += len(begun)
            if kind == "shutdown" or not begun:
                return rows
            continue
        if rc != 0 and not begun:
            rows[f"{kind}:job"] = f"CRASH rc={rc} {se[-300:]!r}"
        return rows


NOTES: dict[str, str] = {}


def run(repo: str, cdata: str | None, kinds=None, stop_on_bad: bool = False, optional: bool = True) -> dict:
    """`stop_on_bad`: return at the first RED job (the planted-fault controls only need one RED row). `optional=False`:
    the children run as on a host without pyarrow / polars (their rows SKIP)."""
    kinds = kinds or ["consume", "drop", "gc_at_line", "fault_at_line", "generations", "shutdown"]
    rows: dict[str, str] = {}
    t0 = time.time()
    for kind in kinds:
        if kind == "shutdown":
            for h in SHUTDOWN_HOLDERS:
                rows.update(_judge_job(repo, cdata, kind, h, stop_on_bad, optional))
                if stop_on_bad and any(v not in ("ok", "SKIP") for v in rows.values()):
                    break
        else:
            rows.update(_judge_job(repo, cdata, kind, stop_on_bad=stop_on_bad, optional=optional))
        if stop_on_bad and any(v not in ("ok", "SKIP") for v in rows.values()):
            break
    gens: dict[str, dict] = {}
    for rid, v in rows.items():
        g = gens.setdefault(rid.split(":")[0], {"rows": 0, "ok": 0, "skip": 0, "bad": 0})
        g["rows"] += 1
        g["ok" if v == "ok" else "skip" if v == "SKIP" else "bad"] += 1
    return {"rows": rows, "notes": dict(NOTES), "generators": gens, "seconds": round(time.time() - t0, 1),
            "total": len(rows), "bad": sum(g["bad"] for g in gens.values())}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--child")
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--cdata")
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--holder")
    ap.add_argument("--oracle", action="store_true")
    ap.add_argument("--no-optional", action="store_true")
    ap.add_argument("--kinds")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    if a.child:
        a.kind = a.child
        _child(a)
        return
    res = run(a.repo, a.cdata, a.kinds.split(",") if a.kinds else None)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(res, f, indent=1, sort_keys=True)
    for rid, v in res["rows"].items():
        if v != "ok":
            print(f"ROW {rid}: {v}")
    print(json.dumps({"generators": res["generators"], "total": res["total"], "bad": res["bad"],
                      "seconds": res["seconds"]}, sort_keys=True))

