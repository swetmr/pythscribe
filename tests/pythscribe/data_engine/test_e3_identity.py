"""Two boundaries of the kernel-validity authority, each with its paired control (`PYTHSCRIBE_TEST_FAULT`):

* DECORATION: the `@wasm` binding's kernel text and the observation it is validated against come from ONE read of
  the function's code. A deterministic two-thread schedule (events, no sleeps) pauses the decoration at each point
  between its reads (right after the observation; before the text is located; after it is located and before the
  binding is published) and stores a new `__code__` into the function there; after both threads finish, every lane
  returns CPython's value for the function as it now is (`decoration_observe_late`: the text located first and the
  observation taken after -- the binding pairs one code's text with another's state: RED).
* THE COMPILER IDENTITY: a decision remembered for one compiler (a compile refusal, a projection refusal, an admitted
  module, pickled bytes) is never used for another. Generated cases: the replacement (an earlier PATH entry made
  executable; the compiler in use made non-executable so a later entry answers; a new file renamed over the compiler;
  the compiler rewritten in place with its mtime restored; a mode change of the compiler in use) x the cache. The
  two compilers are native driver binaries of EQUAL size and mtime that differ in one byte: one delegates to the
  real compiler, the other refuses every kernel (`compiler_identity_reduced`: the identity without the path and the
  file -- the remembered decision of the other compiler answers: RED).
"""
from __future__ import annotations

import os
import pickle
import shutil
import subprocess
import sys
import threading
import warnings
from pathlib import Path

import pytest

from conftest import gate, gate_import

pd = gate_import("pandas")

from m3_common import engine_apply_rows, engine_env, engine_map  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402

POSIX = os.name != "nt"


def _quiet(fn):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return fn()


def _outcome(fn):
    try:
        v = _quiet(fn)
        return ("ok", v.tolist() if hasattr(v, "tolist") else v)
    except BaseException as e:  # noqa: BLE001
        return ("raise", type(e).__name__, getattr(e, "reason", None))


# ------------------------------------------------------------------------------------ decoration publication
PUB = '''from pythscribe import wasm


@wasm
def f(x: float) -> float:
    return x + 1.0
'''
ALT = "def g(x: float) -> float:\n    return x + 2.0\n"


# where thread 1 is paused inside `_apply`: right after the function's state is observed; before its text is
# located; after the text is located and before the binding is published (`signature_texts`, read from the located
# node; #634 moved the binding inventory out of the decoration, into the artifact the compiler writes)
POINTS = ("observe", "locate", "signature_texts")


def _publication(import_source, monkeypatch, point: str) -> dict:
    """Thread 1 imports a module whose `@wasm def f` is decorated; `_apply` is paused at `point` (the first time it is
    reached from `_apply`). Thread 2, released by that pause, stores `g.__code__` into the raw function and resumes
    thread 1. Both threads are joined before any call."""
    from pythscribe import _kernel_validity as KVm
    from pythscribe import decorators as D

    alt = import_source(ALT, "kvalt")
    paused, resume = threading.Event(), threading.Event()
    held: dict = {}
    owner, name = (KVm, "observe") if point == "observe" else (D, point)
    orig = getattr(owner, name)

    def hold(fn, text=None):
        held["raw"], held["text"] = fn, text
        paused.set()
        if not resume.wait(60):
            raise RuntimeError("schedule: thread 1 was never resumed")

    def hook(*a, **kw):
        caller = sys._getframe(1)
        if "raw" in held or caller.f_code.co_name != "_apply":
            return orig(*a, **kw)
        if point == "observe":  # after the observation returns
            r = orig(*a, **kw)
            hold(a[0])
            return r
        if point == "locate":  # before the text is located
            hold(a[0])
            return orig(*a, **kw)
        hold(caller.f_locals["fn"], a[0])  # signature_texts(node): the text is located, not yet published
        return orig(*a, **kw)

    monkeypatch.setattr(owner, name, hook)
    out: dict = {}

    def decorate():
        try:
            out["m"] = import_source(PUB, "kvpub")
        except BaseException as e:  # noqa: BLE001
            out["err"] = e

    def swap():
        if not paused.wait(60):
            out["err"] = RuntimeError("schedule: thread 1 never paused")
            resume.set()
            return
        held["raw"].__code__ = alt.g.__code__
        resume.set()

    t1, t2 = threading.Thread(target=decorate), threading.Thread(target=swap)
    t1.start()
    t2.start()
    t1.join(120)
    t2.join(120)
    monkeypatch.setattr(owner, name, orig)
    if "err" in out:
        return {"error": repr(out["err"]), "paused": "raw" in held}
    m = out["m"]
    s = pd.Series([1.0])
    b = D.binding_of(m.f)
    out.update(
        swapped=held["raw"].__code__ is alt.g.__code__ and held["raw"] is m.f.__wrapped__,
        text_a="x + 1.0" in (b.kernel_source or ""),
        want=m.f.__wrapped__(1.0),
        direct=[_outcome(lambda: m.f(1.0)), _outcome(lambda: m.f(1.0))],
        smap=_outcome(lambda: engine_map(s, m.f, engine=wasm)),
        udf=_outcome(lambda: wasm(m.f)(s)),
        scalar=_outcome(lambda: wasm(m.f)(1.0)),
        mode=b.mode,
    )
    return out


@pytest.mark.parametrize("point", POINTS)
def test_kv_decoration_publishes_one_observation(point, engine_env, import_source, monkeypatch, allow_fallback):
    r = _publication(import_source, monkeypatch, point)
    assert "error" not in r, r
    assert r["swapped"] and r["text_a"], "vacuous: the schedule did not store the new code at the pause point"
    assert r["want"] == 3.0
    assert r["direct"] == [("ok", 3.0), ("ok", 3.0)]
    assert r["smap"] == ("ok", [3.0]) and r["udf"] == ("ok", [3.0]) and r["scalar"] == ("ok", 3.0)


@pytest.mark.parametrize("point", ["locate", "signature_texts"])  # (the points between the two reads of that order)
def test_control_kv_decoration_observe_late_is_red(point, engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "decoration_observe_late")
    r = _publication(import_source, monkeypatch, point)
    assert "error" not in r and r["swapped"] and r["text_a"] and r["want"] == 3.0, r
    assert r["mode"] == "server" and r["direct"][1] == ("ok", 2.0)  # the old text's bytes run for the new code: RED


# ------------------------------------------------------------------------------------------ compiler identity
DRIVER_C = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
/* A stand-in compiler: its LAST byte names its role ('A' delegates to the real compiler, 'B' refuses every kernel),
   so the two copies have equal size. Every non-`--version` run is logged. */
int main(int argc, char **argv) {
    FILE *f = fopen("/proc/self/exe", "rb");
    if (!f) return 126;
    fseek(f, -1, SEEK_END);
    int role = fgetc(f);
    fclose(f);
    int version = argc > 1 && strcmp(argv[1], "--version") == 0;
    const char *log = getenv("PYTHS_DRIVER_LOG");
    if (log && !version) {
        FILE *l = fopen(log, "a");
        if (l) { fprintf(l, "%c\n", role); fclose(l); }
    }
    if (role == 'A') {
        const char *real = getenv("PYTHS_DRIVER_REAL");
        argv[0] = (char *)real;
        execv(real, argv);
        return 127;
    }
    if (version) { printf("pyths %s\n", getenv("PYTHS_DRIVER_VERSION")); return 0; }
    fprintf(stderr, "engine refusal [kernel-not-compilable]: this compiler refuses every kernel\n");
    return 1;
}
'''

KINDS = ("perm_earlier", "perm_revoked", "new_inode", "in_place", "chmod_in_use")
CACHES = ("compile_refusal", "projection_refusal", "admission", "pickled_bytes")
IDK = '''def f(x: float) -> float:
    return x + 1.0


def r(row) -> float:
    return row["a"] + 1.0
'''


@pytest.fixture(scope="module")
def driver(tmp_path_factory) -> Path:
    cc = shutil.which("cc") or shutil.which("gcc")
    gate(POSIX and cc is not None, "a C compiler (cc) builds the stand-in compiler drivers")
    d = tmp_path_factory.mktemp("driver")
    (d / "driver.c").write_text(DRIVER_C, encoding="utf-8")
    subprocess.run([cc, "-O1", "-o", str(d / "driver"), str(d / "driver.c")], check=True)
    return d / "driver"


def _role_bytes(driver: Path, role: str) -> bytes:
    return driver.read_bytes() + b"\0" * 64 + role.encode()


def _put(p: Path, data: bytes, mode: int, mtime_ns: int) -> None:
    p.write_bytes(data)
    os.chmod(p, mode)
    os.utime(p, ns=(mtime_ns, mtime_ns))


def _plan(kind: str, cache: str) -> tuple:
    """(before role, after role): a refusal cache is warmed under the refusing compiler, an admission under the
    delegating one; `chmod_in_use` keeps the compiler (only its mode changes)."""
    before, after = ("B", "A") if cache.endswith("refusal") else ("A", "B")
    if kind == "chmod_in_use":
        after = before
    return before, after


def _setup(kind: str, before: str, after: str, driver: Path, tmp: Path) -> tuple:
    """The PATH layout and the transition that replaces `before` by `after` (equal size, equal mtime)."""
    a, b = tmp / "a", tmp / "b"
    a.mkdir()
    b.mkdir()
    pa, pb = a / "pyths", b / "pyths"
    T = 1_700_000_000_000_000_000
    if kind == "perm_earlier":  # A's slot earlier on PATH, not executable; then made executable
        _put(pa, _role_bytes(driver, after), 0o644, T)
        _put(pb, _role_bytes(driver, before), 0o755, T)

        def go():
            os.chmod(pa, 0o755)
            os.utime(pa, ns=(T, T))
    elif kind == "perm_revoked":  # the earlier entry in use; then made non-executable, the later one answers
        _put(pa, _role_bytes(driver, before), 0o755, T)
        _put(pb, _role_bytes(driver, after), 0o755, T)

        def go():
            os.chmod(pa, 0o644)
            os.utime(pa, ns=(T, T))
    elif kind == "new_inode":  # a new file renamed over the compiler (same path, same size, same mtime)
        _put(pa, _role_bytes(driver, before), 0o755, T)

        def go():
            tmpf = a / "pyths.new"
            _put(tmpf, _role_bytes(driver, after), 0o755, T)
            os.replace(tmpf, pa)
    elif kind == "in_place":  # the same file rewritten in place, its mtime restored (same inode; ctime moves on POSIX,
        # not on Windows, where st_ctime is the creation time: these cases run on POSIX only)
        _put(pa, _role_bytes(driver, before), 0o755, T)

        def go():
            with open(pa, "r+b") as fh:
                fh.write(_role_bytes(driver, after))
            os.utime(pa, ns=(T, T))
    else:  # chmod_in_use: the compiler in use changes mode only
        _put(pa, _role_bytes(driver, before), 0o755, T)

        def go():
            os.chmod(pa, 0o700)
            os.utime(pa, ns=(T, T))
    return f"{a}{os.pathsep}{b}", go


def _identity_cell(kind: str, cache: str, driver: Path, tmp: Path, monkeypatch, import_source) -> dict:
    import pythscribe.build as B
    from pythscribe._pin import COMPILER_VERSION

    before, after = _plan(kind, cache)
    path, go = _setup(kind, before, after, driver, tmp)
    log = tmp / "driver.log"
    real = os.environ[B.PYTHS_ENV]
    monkeypatch.delenv(B.PYTHS_ENV)
    monkeypatch.setenv("PYTHS_DRIVER_REAL", real)
    monkeypatch.setenv("PYTHS_DRIVER_VERSION", COMPILER_VERSION)
    monkeypatch.setenv("PYTHS_DRIVER_LOG", str(log))
    monkeypatch.setenv("PATH", f"{path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(tmp / "cache"))
    empty = tmp / "none"
    empty.mkdir()
    monkeypatch.setattr(B, "_BUNDLED_DIR", empty)
    monkeypatch.setattr(B, "_REPO_ROOT", empty)
    for name, fresh in (("_REFUSED", dict), ("_PROJ", dict), ("_PYTHS_ID", dict), ("_DISCOVERY", lambda: [None])):
        monkeypatch.setattr(E, name, fresh())
    m = import_source(IDK, "kvid")
    s, df = pd.Series([1.0]), pd.DataFrame({"a": [1.0]})
    if cache == "projection_refusal":
        call = lambda: engine_apply_rows(df, m.r, engine=wasm(fallback="raise"))  # noqa: E731
    elif cache == "pickled_bytes":
        u = wasm(m.f, fallback="raise")
        holder: list = []

        def call():
            if not holder:  # the warm call; its bytes pickled
                v = u(s)
                holder.append(pickle.dumps(u))
                return v
            return pickle.loads(holder[0])(s)
    else:
        call = lambda: engine_map(s, m.f, engine=wasm(fallback="raise"))  # noqa: E731
    warm = _outcome(call)
    asked_before = log.read_text().split() if log.exists() else []
    go()
    got = _outcome(call)
    asked = (log.read_text().split() if log.exists() else [])[len(asked_before):]
    want_ok = ("ok", [2.0])
    row = {
        "kind": kind, "cache": cache, "before": before, "after": after, "warm": warm, "got": got, "asked": asked,
        "warm_ok": warm == (want_ok if before == "A" else ("raise", "WasmEngineRefusal", "kernel-not-compilable")),
        "fresh": after in asked,  # the compiler now in use was asked (no decision of the other one was reused)
        "right": got == (want_ok if after == "A" else ("raise", "WasmEngineRefusal", "kernel-not-compilable")),
    }
    dump = os.environ.get("PYTHSCRIBE_IDENTITY_ROWS")  # the evidence run writes every executed cell
    if dump:
        import json

        with open(dump, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({**row, "fault": os.environ.get("PYTHSCRIBE_TEST_FAULT")}, default=repr) + "\n")
    return row


CELLS = [(k, c) for k in KINDS for c in CACHES]


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits and /proc/self/exe")
@pytest.mark.parametrize("kind,cache", CELLS)
def test_kv_compiler_identity_distinguishes_replacements(kind, cache, engine_env, driver, tmp_path, monkeypatch,
                                                          import_source, allow_fallback):
    r = _identity_cell(kind, cache, driver, tmp_path, monkeypatch, import_source)
    assert r["warm_ok"], f"vacuous: the warm call was not the {r['before']} compiler's decision: {r}"
    assert r["fresh"] and r["right"], r


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits and /proc/self/exe")
@pytest.mark.parametrize("kind,cache", CELLS)
def test_control_kv_compiler_identity_reduced_is_red(kind, cache, engine_env, driver, tmp_path, monkeypatch,
                                                     import_source, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "compiler_identity_reduced")
    r = _identity_cell(kind, cache, driver, tmp_path, monkeypatch, import_source)
    assert r["warm_ok"], r
    assert not r["fresh"], f"the reduced identity did not reuse the other compiler's decision: {r}"  # RED
