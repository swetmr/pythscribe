"""#636: EVERY consumer of a remembered compiler verdict re-verifies the compiler's content through ONE
authority (`engine._compiler_identity_full`, kept O(1) by `engine._ContentSeal`).

The model: a compiler with bytes A is identified, a remote refusal and an
admitted record are warmed, then the bytes become B with the stat signature kept (an in-place rewrite with its mtime
restored, under Windows' stat model: `st_ctime` is the creation time, `Modules/posixmodule.c:win32_xstat`). The
rewrite is a REAL write to the file (the kernel's change channel sees what a real replacement does). Each of the
four consumers is probed FIRST in its own world (the poisoned identity is permanent, so a path probed second would
inherit the first one's detection):

  identity        `_compiler_identity()`                        -> the replacement refusal
  admitted        a strict UDF whose module was admitted        -> the replacement refusal (never the old module)
  remote          a worker's remembered compile refusal         -> marked `compiler_verdict` when replayed; after the
                                                                   rewrite, the replacement refusal
  strict_offer    `offer_fallback` of a replayed verdict        -> the replacement refusal

Each row prints `RED[auth636_<id>]: <observed>` on failure; its paired negative control
restores the earlier mechanism (one content check per spawn, a stat-keyed memo) for exactly that consumer.
"""
from __future__ import annotations

import os
import pickle
import sys
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
cloudpickle = gate_import("cloudpickle")

from m3_common import engine_env  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.data import remote as R  # noqa: E402
from test_636_compiler_identity import T, _restart, _win_sig_factory  # noqa: E402
from test_e3_identity import _put, _role_bytes, driver  # noqa: E402,F401

POSIX = os.name != "nt"
SRC = '''def f(x: float) -> float:
    return x + 1.0


def bad(x: float) -> list:
    return [x]


def row(r) -> float:
    return r["a"] + 1.0
'''
PATHS = ("identity", "admitted", "remote", "strict_offer")


def red(rid: str, observed: str):
    pytest.fail(f"RED[auth636_{rid}]: {observed}", pytrace=False)


def replaced(e) -> bool:
    return e is not None and getattr(e, "reason", None) == "compiler-unavailable" and (
        getattr(e, "compiler_replaced", False) or "was replaced while this process runs" in str(e))


def outcome(fn):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            return fn(), None
        except BaseException as e:  # noqa: BLE001 -- the refusal is the observable
            return None, e


class World:
    """One compiler file (the stand-in driver: 'A' delegates to the real compiler, 'B' refuses every kernel), named by
    PYTHSCRIBE_PYTHS, under Windows' stat model; every in-process memo fresh."""

    def __init__(self, driver, tmp, monkeypatch, import_source):
        import pythscribe.build as B
        from pythscribe._pin import COMPILER_VERSION

        d = tmp / "c"
        d.mkdir()
        self.path = d / "pyths"
        self.driver = driver
        _put(self.path, _role_bytes(driver, "A"), 0o755, T)
        monkeypatch.setenv("PYTHS_DRIVER_REAL", os.environ[B.PYTHS_ENV])
        monkeypatch.setenv("PYTHS_DRIVER_VERSION", COMPILER_VERSION)
        monkeypatch.setenv(B.PYTHS_ENV, str(self.path))
        monkeypatch.setenv("PYTHSCRIBE_CACHE", str(tmp / "cache"))
        _restart(monkeypatch)
        monkeypatch.setattr(E, "_sig", _win_sig_factory())
        self.reads: list = []
        orig = E._content_digest

        def counted(p):
            self.reads.append(str(p))
            return orig(p)

        monkeypatch.setattr(E, "_content_digest", counted)
        self.m = import_source(SRC, f"c636a_{tmp.name}")
        self.s = pd.Series([1.0, 2.0])

    def rewrite(self) -> None:
        """B's bytes in place (equal size), the mtime restored: every stat field Windows reports is kept."""
        before = E._sig(str(self.path))
        with open(self.path, "r+b") as fh:
            fh.write(_role_bytes(self.driver, "B"))
        os.utime(self.path, ns=(T, T))
        assert E._sig(str(self.path)) == before, "the model must keep the stat signature"

    def warm(self) -> dict:
        """The warm state: the identity, an admitted module (strict and default), a worker's remembered
        compile refusal (its record's replay and the outcome table's), and a replayed verdict to offer later."""
        m, s = self.m, self.s
        E._compiler_identity()
        out = {"strict": wasm(m.f, fallback="raise"), "lax": wasm(m.f)}
        for u in out.values():
            v, e = outcome(lambda u=u: u(s))
            assert e is None and v.tolist() == [2.0, 3.0], (v, e)
        ship = pickle.loads(cloudpickle.dumps(R.Shipment(m.bad, fallback="raise")))
        _, e1 = outcome(lambda: ship.kernel(["float"], entry="t636r2"))
        _, e2 = outcome(lambda: ship.kernel(["float"], entry="t636r2"))  # the record's replay
        other = pickle.loads(cloudpickle.dumps(R.Shipment(m.bad, fallback="raise")))
        _, e3 = outcome(lambda: other.kernel(["float"], entry="t636r2"))  # the outcome table's replay
        assert all(getattr(e, "reason", None) == "kernel-not-compilable" for e in (e1, e2, e3)), (e1, e2, e3)
        out.update(ship=ship, replay=e2, table=e3, marked=(E._compiler_verdict(e2), E._compiler_verdict(e3)))
        return out

    def probe(self, path: str, w: dict):
        """The consumer `path` after the rewrite: (its exception or None, content reads it made)."""
        n = len(self.reads)
        if path == "identity":
            _, e = outcome(E._compiler_identity)
        elif path == "admitted":
            _, e = outcome(lambda: w["strict"](self.s))
        elif path == "remote":
            _, e = outcome(lambda: w["ship"].kernel(["float"], entry="t636r2"))
        else:  # strict_offer: the remembered verdict offered to the strict worker UDF
            _, e = outcome(lambda: E.offer_fallback(w["ship"].udf, w["replay"], "udf.series", E.COMPILE)
                           or (_ for _ in ()).throw(w["replay"]))
        return e, len(self.reads) - n


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
@pytest.mark.parametrize("seal", ["kernel", "none"])
@pytest.mark.parametrize("path", PATHS)
def test_636_auth_every_consumer_verifies(path, seal, engine_env, driver, tmp_path, monkeypatch, import_source,
                                        allow_fallback):
    if seal == "none" and os.environ.get("PYTHSCRIBE_TEST_FAULT"):
        pytest.skip("the no-channel cell runs under its own fault only")
    if seal == "none":
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "compiler_seal_unavailable")
    world = World(driver, tmp_path, monkeypatch, import_source)
    w = world.warm()
    if path == "remote" and w["marked"] != (True, True):
        red("remote_marked", f"a replayed remote verdict is unmarked (record, table) = {w['marked']}")
    world.rewrite()
    e, reads = world.probe(path, w)
    if not replaced(e):
        red(path, f"after a stat-invisible rewrite: {type(e).__name__ if e else None} "
                  f"{getattr(e, 'reason', None)} (content reads {reads})")
    assert reads >= 1  # (the bytes were hashed again: the detection is the content's)
    # every later consumer gets the same refusal (the identity is poisoned for the process)
    for later in PATHS:
        e2, _ = world.probe(later, w)
        if not replaced(e2):
            red(f"{path}_then_{later}", f"{type(e2).__name__ if e2 else None} {getattr(e2, 'reason', None)}")
    # the default policy: CPython's exact value, the reason named
    v, e3 = outcome(lambda: w["lax"](world.s))
    if e3 is not None or v.tolist() != [2.0, 3.0]:
        red(f"{path}_default", f"the default policy: {type(e3).__name__ if e3 else v.tolist()}")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
def test_636_auth_steady_state_reads_nothing(engine_env, driver, tmp_path, monkeypatch, import_source, allow_fallback):
    """The authority's cost: while the seal holds, no consumer hashes the compiler (an admitted module, a replayed
    refusal, the identity, a strict offer). Without a channel (the control `compiler_seal_unavailable`) every
    identity ask hashes once: the counter sees it."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    w = world.warm()
    n = len(world.reads)
    for _ in range(5):
        E._compiler_identity()
        outcome(lambda: w["strict"](world.s))
        outcome(lambda: w["lax"](world.s))
        outcome(lambda: w["ship"].kernel(["float"], entry="t636r2"))
    got = len(world.reads) - n
    if got:
        red("steady_reads", f"{got} content reads in 20 clean consumer calls")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "compiler_seal_unavailable")
    hit = E._PYTHS_ID[E._DISCOVERY[0][4]]
    hit[2].close()  # (the channel gone: the same as a platform without one)
    n = len(world.reads)
    E._compiler_identity()
    assert len(world.reads) - n == 1, "vacuous: the counter does not see the no-channel hash"


@pytest.mark.skipif(not hasattr(os, "fork"), reason="fork")
@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
def test_636_auth_fork_child_has_its_own_channel(engine_env, driver, tmp_path, monkeypatch, import_source):
    """A forked child neither reads the parent's channel (inotify events are shared through the inherited
    descriptor: a child read steals them) nor trusts it: it re-arms its own and hashes once. The parent and the
    child both see a later stat-invisible rewrite."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    E._compiler_identity()
    go_r, go_w = os.pipe()
    back_r, back_w = os.pipe()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # (fork with threads running: the child only reads and writes pipes)
        pid = os.fork()
    if pid == 0:  # pragma: no cover - the child
        code = b"other"
        try:
            os.read(go_r, 1)
            _, e = outcome(E._compiler_identity)
            code = b"replaced" if replaced(e) else (b"stale" if e is None else b"other")
        finally:
            os.write(back_w, code)
            os._exit(0)
    world.rewrite()
    os.write(go_w, b"x")
    child = os.read(back_r, 16)
    os.waitpid(pid, 0)
    _, e = outcome(E._compiler_identity)
    parent = b"replaced" if replaced(e) else (b"stale" if e is None else b"other")
    if (child, parent) != (b"replaced", b"replaced"):
        red("fork", f"child {child.decode()}, parent {parent.decode()}")


# ---- the other platforms' channels, driven by fakes of their Python bindings (no such kernel here)
class _FakeKq:
    def __init__(self):
        self.reg, self.queue, self.closed = [], [], False

    def control(self, changes, nmax, timeout):
        if changes:
            self.reg.extend(changes)
        out, self.queue = self.queue[:nmax], self.queue[nmax:]
        return out

    def close(self):
        self.closed = True


class _FakeSelect:
    KQ_FILTER_VNODE, KQ_EV_ADD, KQ_EV_CLEAR = -4, 0x1, 0x20
    KQ_NOTE_WRITE, KQ_NOTE_EXTEND, KQ_NOTE_ATTRIB, KQ_NOTE_DELETE, KQ_NOTE_RENAME, KQ_NOTE_REVOKE = 2, 4, 8, 1, 32, 64

    def __init__(self):
        self.kq = _FakeKq()

    def kqueue(self):
        return self.kq

    @staticmethod
    def kevent(ident, filter, flags, fflags):
        return (ident, filter, flags, fflags)


def _bare_seal(path) -> E._ContentSeal:
    s = object.__new__(E._ContentSeal)
    s.path, s.kind, s._fd, s._poll, s._kq, s._h, s._stale = str(path), None, None, None, None, None, True
    return s


def test_636_auth_kqueue_channel(tmp_path):
    """macOS / BSD: the vnode filter watches writes, extensions, attribute changes, deletes, renames and revokes; an
    event makes the seal `changed` until the bytes are hashed again (`begin` drains, `settle` trusts)."""
    p = tmp_path / "pyths"
    p.write_bytes(b"A")
    sel = _FakeSelect()
    s = _bare_seal(p)
    s._arm_kqueue(sel)
    (ident, filt, flags, notes), = sel.kq.reg
    want = 2 | 4 | 8 | 1 | 32 | 64
    if (filt, notes & want, flags & 0x20) != (-4, want, 0x20):
        red("kqueue_notes", f"filter {filt}, notes {notes:#x} (want {want:#x}), flags {flags:#x}")
    s.settle()
    assert not s.changed()
    sel.kq.queue.append(("write",))
    if not s.changed() or not s.changed():  # (consumed by the first read, remembered until settled)
        red("kqueue_event", "an event was not reported until the bytes were hashed again")
    s.begin()
    s.settle()
    assert not s.changed()
    s.close()
    assert sel.kq.closed


class _FakeKernel32:
    def __init__(self):
        self.calls, self.closed = [], []

    def CreateFileW(self, path, access, share, sa, disposition, flags, template):
        self.calls.append((path, access, share, disposition))
        return 1234

    def CloseHandle(self, h):
        self.closed.append(h)


def test_636_auth_win32_channel(tmp_path):
    """Windows: the compiler held open for reading with no FILE_SHARE_WRITE: no writer can open it while the seal
    lives (an in-place rewrite cannot happen); deleting or renaming over it stays possible (a new file id)."""
    p = tmp_path / "pyths"
    k = _FakeKernel32()
    s = _bare_seal(p)
    s._arm_win32(k)
    (path, access, share, disposition), = k.calls
    if share & 0x2 or not share & 0x1 or (access, disposition) != (0x80000000, 3):
        red("win32_share", f"access {access:#x}, share {share:#x}, disposition {disposition}")
    s.settle()
    assert not s.changed()
    s.close()
    assert k.closed == [1234]


def test_636_auth_inotify_degrades_when_the_watch_ends(tmp_path, monkeypatch):
    """Linux: a watch the kernel ends (the file deleted or moved, a queue overflow) degrades the seal to hashing on
    every call, never to trusting a channel that no longer covers the file."""
    if not hasattr(os, "O_NONBLOCK") or not sys.platform.startswith("linux"):
        pytest.skip("inotify")
    p = tmp_path / "pyths"
    p.write_bytes(b"A")
    s = E._ContentSeal(p)
    assert s.kind == "inotify"
    s.begin()
    s.settle()
    assert not s.changed()
    os.replace(tmp_path / "pyths", tmp_path / "moved")
    if not s.changed():
        red("inotify_moved", "a moved file left the seal quiet")
    s.begin()
    s.settle()
    if s.kind is not None or not s.changed():
        red("inotify_degraded", f"kind {s.kind} after the watch ended")


# ---- witnesses: the contracts a consumer-level row cannot see, because the single authority answers first
def _ident_reads(world, n=1):
    k = len(world.reads)
    for _ in range(n):
        E._compiler_identity()
    return len(world.reads) - k


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
def test_636_auth_replays_are_marked_verdicts(engine_env, driver, tmp_path, monkeypatch, import_source, allow_fallback):
    """Every replay of a compiler verdict is a NEW refusal, marked `compiler_verdict`, with the verdict's own reason
    and message (VR1-3, CR1-2, M1, SC1-2): the mark is what the strict offer verifies before surfacing it."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    E._compiler_identity()
    strict = wasm(world.m.bad, fallback="raise")
    _, fresh = outcome(lambda: strict(world.s))
    _, cached = outcome(lambda: strict(world.s))
    got = [(E._compiler_verdict(e), getattr(e, "reason", None), str(e)) for e in (fresh, cached)]
    if got[0] != got[1] or not got[0][0] or got[0][1] != "kernel-not-compilable" or cached is fresh:
        red("replay_marked", f"fresh {got[0]}, cached {got[1]}")
    lax = wasm(world.m.bad)
    v, e = outcome(lambda: lax(1.0))
    assert e is None and v == [1.0], (v, e)
    memo = lax._current().verdict(("scalar", lax.fallback, "float"), E._usable_compiler_identity())
    if memo is R._kv.MISS or not E._compiler_verdict(memo) or getattr(memo, "reason", None) != "kernel-not-compilable":
        red("scalar_memo_marked", f"{memo!r} {getattr(memo, 'reason', None)}")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
def test_636_auth_usable_identity_contract(engine_env, driver, tmp_path, monkeypatch, import_source):
    """No usable compiler is None (U2); a replaced one is the replacement refusal, never an identity (U1, U3)."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    ident = E._usable_compiler_identity()
    assert type(ident) is str and ident
    world.rewrite()
    _, e = outcome(E._usable_compiler_identity)
    if not replaced(e):
        red("usable_replaced", f"{type(e).__name__ if e else None}")
    import pythscribe.build as B

    monkeypatch.setenv(B.PYTHS_ENV, str(tmp_path / "missing"))
    _restart(monkeypatch)
    v, e = outcome(E._usable_compiler_identity)
    if v is not None or e is not None:
        red("usable_none", f"no compiler: {v!r} {type(e).__name__ if e else None}")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
def test_636_auth_killed_compiler_gives_no_verdict(engine_env, driver, tmp_path, monkeypatch, import_source):
    """A compiler killed by a signal answered nothing: its refusal is neither marked nor remembered (M2): the next
    call runs the compiler again."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    E._compiler_identity()
    import subprocess

    runs = []

    def killed(argv, **kw):
        runs.append(argv)
        return subprocess.CompletedProcess(argv, -9, "" if kw.get("text") else b"", "" if kw.get("text") else b"")

    monkeypatch.setattr(E.subprocess, "run", killed)
    strict = wasm(world.m.f, fallback="raise")
    _, e1 = outcome(lambda: strict(world.s))
    n = len(runs)
    _, e2 = outcome(lambda: strict(world.s))
    if E._compiler_verdict(e1) or len(runs) == n:
        red("killed_remembered", f"marked {E._compiler_verdict(e1)}, runs {n} -> {len(runs)}")
    ship = pickle.loads(cloudpickle.dumps(R.Shipment(world.m.f, fallback="raise")))
    _, e3 = outcome(lambda: ship.kernel(["float"], entry="t636r2k"))
    n = len(runs)
    _, e4 = outcome(lambda: ship.kernel(["float"], entry="t636r2k"))
    if len(runs) == n:
        red("killed_remembered_remote", f"a worker replayed a killed compiler's refusal: {e4}")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
def test_636_auth_replaced_kind_is_undetermined(engine_env, driver, tmp_path, monkeypatch, import_source):
    """A replaced compiler gives the kind of NO compiler (a row kernel the projection read as K2 is then
    `undetermined`: the projection refuses `compiler-unavailable`), never the remembered kind, never raised, never
    guessed (KK1-3)."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    u = wasm(world.m.row)
    assert u.kernel_kind() == "K2", u.kind_why
    world.rewrite()
    u2 = wasm(world.m.row)
    k, e = outcome(u2.kernel_kind)
    if e is not None or k != "undetermined":
        red("replaced_kind", f"{k!r} {type(e).__name__ if e else None}")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
def test_636_auth_benign_event_is_hashed_once(engine_env, driver, tmp_path, monkeypatch, import_source):
    """An event that changed no byte (the mtime re-stamped) costs ONE hash, then the seal is trusted again (F8: the
    channel drained; F9 / T2: settled)."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    E._compiler_identity()
    os.utime(world.path, ns=(T, T))
    first, later = _ident_reads(world), _ident_reads(world, 3)
    if (first, later) != (1, 0):
        red("benign_event", f"content reads: {first} on the next call, {later} on the 3 after")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
def test_636_auth_replacement_is_permanent(engine_env, driver, tmp_path, monkeypatch, import_source):
    """The bytes put back (A -> B -> A, stat kept) do not un-poison the identity: verdicts the process took while B
    was in place cannot be told apart (F5)."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    E._compiler_identity()
    world.rewrite()
    _, e1 = outcome(E._compiler_identity)
    with open(world.path, "r+b") as fh:
        fh.write(_role_bytes(world.driver, "A"))
    os.utime(world.path, ns=(T, T))
    _, e2 = outcome(E._compiler_identity)
    if not (replaced(e1) and replaced(e2)):
        red("poison", f"{type(e1).__name__ if e1 else None} then {type(e2).__name__ if e2 else None}")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
@pytest.mark.parametrize("when", ["during_version", "after_last_read"])
def test_636_auth_write_while_identifying(when, engine_env, driver, tmp_path, monkeypatch, import_source):
    """A write while the identity is being made is never published as the identity's bytes: during the version run
    the second digest sees it (F1); after the last read the seal armed BEFORE the first read holds it as an event,
    and the next call refuses (F7)."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    if when == "during_version":
        B = E._build_mod()
        orig = B.pyths_version

        def version(p):
            v = orig(p)
            world.rewrite()
            return v

        monkeypatch.setattr(B, "pyths_version", version)
        _, e = outcome(E._compiler_identity)
    else:
        inner, calls = E._content_digest, []

        def digest(p):
            d = inner(p)
            calls.append(p)
            if len(calls) == 2:
                world.rewrite()
            return d

        monkeypatch.setattr(E, "_content_digest", digest)
        _, e0 = outcome(E._compiler_identity)
        assert e0 is None, e0
        _, e = outcome(E._compiler_identity)
    if not replaced(e):
        red(f"identifying_{when}", f"{type(e).__name__ if e else None}")


def test_636_auth_seal_unit(tmp_path):
    """The Linux channel on a plain file: an in-place write with no metadata change is an event (N1); a hash
    interrupted after `begin` (no `settle`) leaves the seal changed (B1); a seal without a channel is never trusted
    (S3)."""
    if not sys.platform.startswith("linux"):
        pytest.skip("inotify")
    p = tmp_path / "pyths"
    p.write_bytes(b"AAAA")
    s = E._ContentSeal(p)
    s.settle()
    assert not s.changed()
    with open(p, "r+b") as fh:
        fh.write(b"BBBB")
    if not s.changed():
        red("seal_write", "an in-place write left the seal unchanged")
    s.begin()  # (the hash that follows raises: no settle)
    if not s.changed():
        red("seal_interrupted", "a drained seal whose bytes were not hashed is trusted")
    s.close()
    s.settle()
    if not s.changed():
        red("seal_no_channel", "a seal without a channel is trusted")


def test_636_auth_kqueue_after_fork(tmp_path, monkeypatch):
    """A kqueue seal in a forked child (a kqueue is not inherited) is re-armed at its next use, never read (AF2)."""
    p = tmp_path / "pyths"
    p.write_bytes(b"A")
    sel = _FakeSelect()
    s = _bare_seal(p)
    s._arm_kqueue(sel)
    s.settle()
    s._after_fork()
    sel.kq.queue.append(("parent's",))
    armed = []
    monkeypatch.setattr(s.__class__, "_arm", lambda self: armed.append(1))
    ch, e = outcome(s.changed)
    if e is not None or not ch or sel.kq.queue != [("parent's",)]:
        red("kqueue_fork", f"kind {s.kind}: the child read the parent's queue, trusted it or failed "
                           f"({type(e).__name__ if e else None})")
    s.begin()
    if armed != [1]:
        red("kqueue_fork_rearm", "the child's seal was not re-armed")


@pytest.mark.skipif(not hasattr(os, "fork"), reason="fork")
@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
def test_636_auth_fork_child_trusts_its_own_channel(engine_env, driver, tmp_path, monkeypatch, import_source):
    """The child hashes once (its re-armed channel), then trusts it: 1 content read, then 0 (B4, AF3)."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    E._compiler_identity()
    back_r, back_w = os.pipe()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pid = os.fork()
    if pid == 0:  # pragma: no cover - the child
        msg = b"error"
        try:
            msg = f"{_ident_reads(world)},{_ident_reads(world, 3)}".encode()
        finally:
            os.write(back_w, msg)
            os._exit(0)
    got = os.read(back_r, 32).decode()
    os.waitpid(pid, 0)
    if got != "1,0":
        red("fork_steady", f"child content reads (first, next 3): {got}")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits (the stand-in driver)")
def test_636_auth_bindings_contract(engine_env, driver, tmp_path, monkeypatch, import_source):
    """The binding inventory is the answer of the compiler in place: None when that compiler fails (B1'), never
    another compiler's remembered payload (B2'), and None (not raised) when the compiler is replaced during its run
    (B3: the compile path raises the replacement itself)."""
    world = World(driver, tmp_path, monkeypatch, import_source)
    src = "def g(x: float) -> float:\n    return x + 2.0\n"
    assert E.bindings_payload(src)
    _put(world.path, _role_bytes(world.driver, "B"), 0o755, T + 10**9)  # (a visible replacement: a new identity)
    got = E.bindings_payload(src)
    if got is not None:
        red("bindings_other", f"the refusing compiler's inventory: {got[:40]!r}")
    _put(world.path, _role_bytes(world.driver, "A"), 0o755, T)  # (A back: its identity, re-verified by content)
    import subprocess

    real = subprocess.run

    def during(argv, **kw):
        if "--engine-bindings" in argv:
            world.rewrite()
        return real(argv, **kw)

    E._compiler_identity()
    monkeypatch.setattr(E.subprocess, "run", during)
    v, e = outcome(lambda: E.bindings_payload(src + "\n"))
    if v is not None or e is not None:
        red("bindings_replaced_during", f"{v!r:.40} {type(e).__name__ if e else None}")


# ---- the fork lifecycle of every lock the package takes (RCA R3-2)
_LOCK_CTORS = {"Lock", "RLock", "Condition", "Semaphore", "BoundedSemaphore", "Event", "Barrier", "allocate_lock"}


def _lock_sites(source: str) -> list:
    """Every call that makes a lock in `source`, outside `_process_lock`: (line, the callee as written)."""
    import ast

    tree = ast.parse(source)
    aliases = set()  # names imported from threading / _thread that make a lock
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module in ("threading", "_thread"):
            aliases.update(a.asname or a.name for a in n.names if a.name in _LOCK_CTORS)
    out = []

    def visit(node, inside):
        for ch in ast.iter_child_nodes(node):
            here = inside or (isinstance(ch, ast.FunctionDef) and ch.name == "_process_lock")
            if isinstance(ch, ast.Call) and not inside:
                f = ch.func
                if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) \
                        and f.value.id in ("threading", "_thread") and f.attr in _LOCK_CTORS:
                    out.append((ch.lineno, f"{f.value.id}.{f.attr}"))
                elif isinstance(f, ast.Name) and f.id in aliases:
                    out.append((ch.lineno, f.id))
            visit(ch, here)

    visit(tree, False)
    return out


def test_636_every_package_lock_is_made_by_the_registry():
    """Every lock constructor in `pythscribe/data/*.py` is the one inside `engine._process_lock` (which records the
    lock for the fork reset), and every lock object at module level in the package is recorded: a new lock made any
    other way is RED here before it can hang a fork child."""
    import glob
    import importlib
    import threading

    root = os.path.dirname(E.__file__)
    bad, scanned = [], 0
    for p in sorted(glob.glob(os.path.join(root, "*.py"))):
        with open(p, encoding="utf-8") as fh:
            sites = _lock_sites(fh.read())
        scanned += 1
        bad += [f"{os.path.basename(p)}:{ln} {callee}" for ln, callee in sites]
    lock_types = (type(threading.Lock()), type(threading.RLock()))
    loose = []
    for p in sorted(glob.glob(os.path.join(root, "*.py"))):
        name = os.path.splitext(os.path.basename(p))[0]
        try:
            mod = importlib.import_module(f"pythscribe.data.{name}" if name != "__init__" else "pythscribe.data")
        except Exception:  # noqa: BLE001 -- an adapter whose library is absent: its source was scanned above
            continue
        for attr, obj in vars(mod).items():
            if isinstance(obj, lock_types) and obj not in E._PROCESS_LOCKS:
                loose.append(f"{name}.{attr}")
    if scanned == 0 or len(E._PROCESS_LOCKS) < 7:
        red("lock_inventory", f"vacuous: {scanned} files scanned, {len(E._PROCESS_LOCKS)} locks recorded")
    if bad or loose:
        red("lock_inventory", f"made outside the registry: {bad}; module locks not recorded: {loose}")


def test_636_lock_scan_sees_every_constructor_form():
    """The scan itself (anti-vacuity): each constructor form is found outside `_process_lock`, none inside it."""
    src = ("import threading\nfrom threading import RLock as R2\nimport _thread\n"
           "def _process_lock():\n    return threading.Lock()\n"
           "A = threading.Lock()\nB = R2()\nC = _thread.allocate_lock()\nclass K:\n    def m(self):\n"
           "        self.c = threading.Condition()\n")
    got = [c for _, c in _lock_sites(src)]
    if got != ["threading.Lock", "R2", "_thread.allocate_lock", "threading.Condition"]:
        red("lock_scan", f"found {got}")


@pytest.mark.skipif(not hasattr(os, "fork"), reason="fork")
def test_636_fork_child_resets_every_lock_held_at_fork(engine_env, tmp_path):
    """Another parent thread holds the identity lock (and every other lock the package made: the module
    tables', a live UDF's, a shipment's) when `os.fork()` runs; the child must identify the compiler and take every
    one of those locks within a timeout (native fork, Linux)."""
    import select
    import signal
    import threading

    E._compiler_identity()  # the identity memo and its seal, in the parent
    p = tmp_path / "fk636.py"
    p.write_text("def f(x: float) -> float:\n    return x + 1.0\n", encoding="utf-8")
    ns: dict = {"__name__": "fk636"}
    exec(compile(p.read_text(encoding="utf-8"), str(p), "exec"), ns)
    ship = R.Shipment(ns["f"])
    u = ship.udf
    locks = list(E._PROCESS_LOCKS)
    must = {"identity": E._PYTHS_LOCK, "bindings": E._BINDINGS_LOCK, "outcomes": R._OUTCOMES_LOCK,
            "shipment": ship._lock, "udf": u._lock, "report": E._REPORT_LOCK}
    missing = [k for k, lk in must.items() if not any(lk is x for x in locks)]
    if missing:
        red("fork_locks", f"not recorded: {missing}")
    held, release = threading.Event(), threading.Event()

    def holder():
        for lk in locks:
            lk.acquire()
        held.set()
        release.wait(60)
        for lk in locks:
            lk.release()

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    assert held.wait(20)
    r, w = os.pipe()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # (fork with a thread holding locks: exactly the case under test)
        pid = os.fork()
    if pid == 0:  # pragma: no cover - the child
        msg = b"error"
        try:
            E._compiler_identity()
            stuck = []
            for k, lk in list(must.items()) + [(str(i), x) for i, x in enumerate(locks)]:
                if lk.acquire(timeout=2):
                    lk.release()
                else:
                    stuck.append(k)
            msg = b"ok" if not stuck else ("stuck " + ",".join(stuck)).encode()
        except BaseException as e:  # noqa: BLE001
            msg = repr(e).encode()[:200]
        finally:
            os.write(w, msg)
            os._exit(0)
    release.set()
    t.join(20)
    ready, _, _ = select.select([r], [], [], 60)
    if not ready:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        red("fork_locks", "the child hung (an inherited lock held at the fork was never reset)")
    got = os.read(r, 256)
    os.waitpid(pid, 0)
    if got != b"ok":
        red("fork_locks", f"child: {got.decode(errors='replace')}")
