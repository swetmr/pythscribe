"""The compiler identity under replacements the stat signature cannot see, each with its paired control
(`PYTHSCRIBE_TEST_FAULT`). Generated cells: KIND x CACHE x POLICY.

Two stand-in compilers of EQUAL size and mtime differing in one byte ('A' delegates to the real compiler, 'B' refuses
every kernel; `test_e3_identity`'s drivers). A KIND is (the layout and its transition) x (WHEN the transition runs)
x (the stat model):

* WHEN, the timing axis -- every point between an observation and the decision it justifies:
  - `find`: inside the first discovery, after `find_pyths` chose its answer (the discovery race);
  - `find_each`: inside each of the first `_DISCOVERY_ATTEMPTS` discoveries (a location that never holds still);
  - `version`: inside the identity's version probe, after it returned (the version is the answer of other bytes);
  - `prespawn`: after the identity is made and before a verdict spawn (the first engine temp directory);
  - `spawn`: inside the verdict spawn, after its pre-run check and before the compiler runs;
  - `between`: after the warm call; `restart`: after the warm call, then every in-process memo is dropped (a new
    process), with the on-disk module cache kept.
* the stat model: POSIX, or Windows (`Python/fileutils.c:_Py_attribute_data_to_stat` + `Modules/posixmodule.c:
  win32_xstat`: `st_ctime` is the creation time, so dev, file id, size, mtime, creation time and mode), under which
  an in-place rewrite with its mtime restored is invisible.

CACHE: a remembered compile refusal, projection refusal, admitted module, pickled bytes, and a NEW request (a kernel
never asked before the transition). POLICY: `fallback="raise"` and the default policy.

Every cell's outcome is one of: the NEW compiler's answer (`right`), a loud `compiler-unavailable` refusal naming the
restart (`replaced`), or the OLD compiler's answer (`stale`). `REQUIRED` states what each cell must give. Never a value
other than CPython's (`engine="python"`); never `stale`, except where the owner's contract keeps a remembered module (a
stat-invisible rewrite after an admission: the module the process compiled keeps running, whose value is CPython's).

Controls: `discovery_unbracketed` (main's publication, observed after `find()` only: the old answer stands) and
`compiler_content_unchecked` (main's stat-only identity: the old compiler's refusal is raised as the new one's answer,
or the new bytes' verdict is kept under the old identity).
"""
from __future__ import annotations

import json
import os
import pickle
import subprocess
import tempfile
import warnings
import weakref

import pytest

from conftest import gate_import

pd = gate_import("pandas")

from m3_common import engine_apply_rows, engine_env, engine_map  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from test_e3_identity import _put, _role_bytes, driver  # noqa: E402,F401

POSIX = os.name != "nt"
# kind -> (layout, when, stat model)
KIND_TABLE = {
    "race_perm_earlier": ("perm_earlier", "find", "posix"),
    "race_perm_revoked": ("perm_revoked", "find", "posix"),
    "race_new_inode": ("new_inode", "find", "posix"),
    "race_persistent": ("toggle", "find_each", "posix"),
    "race_version": ("in_place", "version", "win"),
    "race_prespawn": ("in_place", "prespawn", "win"),
    "race_spawn": ("in_place", "spawn", "win"),
    "win_in_place": ("in_place", "between", "win"),
    "win_new_inode": ("new_inode", "between", "win"),
    "win_restart": ("in_place", "restart", "win"),
}
KINDS = tuple(KIND_TABLE)
CACHES = ("compile_refusal", "projection_refusal", "admission", "pickled_bytes", "new_request")
POLICIES = ("raise", "python")
SRC = '''def f(x: float) -> float:
    return x + 1.0


def g(x: float) -> float:
    return x + 2.0


def r(row) -> float:
    return row["a"] + 1.0
'''
T = 1_700_000_000_000_000_000
REPLACED = ["raise", "WasmEngineRefusal", "compiler-unavailable", True]


def _outcome(fn):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            v = fn()
            return ["ok", v.tolist() if hasattr(v, "tolist") else v]
        except BaseException as e:  # noqa: BLE001
            return ["raise", type(e).__name__, getattr(e, "reason", None),
                    bool(getattr(e, "compiler_replaced", False)) or "was replaced while this process runs" in str(e)]


def _win_sig_factory():
    """`os.stat` as Windows reports it: `st_ctime` is the creation time (`win32_xstat`), constant for one file id."""
    birth: dict = {}

    def _win_sig(p):
        try:
            st = os.stat(p)
        except (OSError, ValueError):
            return None
        b = birth.setdefault((st.st_dev, st.st_ino), st.st_ctime_ns)
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, b, st.st_mode)

    return _win_sig


def _plan(cache: str) -> tuple:
    return ("B", "A") if cache.endswith("refusal") else ("A", "B")


def _layout(layout: str, before: str, after: str, driver, tmp):
    a, b = tmp / "a", tmp / "b"
    a.mkdir()
    b.mkdir()
    pa, pb = a / "pyths", b / "pyths"
    if layout in ("perm_earlier", "toggle"):  # the earlier entry not executable; then made executable (toggled)
        _put(pa, _role_bytes(driver, after), 0o644, T)
        _put(pb, _role_bytes(driver, before), 0o755, T)
        state = [0o644]

        def go():
            state[0] = 0o755 if state[0] == 0o644 else 0o644
            os.chmod(pa, state[0])
            os.utime(pa, ns=(T, T))
    elif layout == "perm_revoked":
        _put(pa, _role_bytes(driver, before), 0o755, T)
        _put(pb, _role_bytes(driver, after), 0o755, T)

        def go():
            os.chmod(pa, 0o644)
            os.utime(pa, ns=(T, T))
    elif layout == "new_inode":
        _put(pa, _role_bytes(driver, before), 0o755, T)

        def go():
            tmpf = a / "pyths.new"
            _put(tmpf, _role_bytes(driver, after), 0o755, T)
            os.replace(tmpf, pa)
    else:  # in_place
        _put(pa, _role_bytes(driver, before), 0o755, T)

        def go():
            with open(pa, "r+b") as fh:
                fh.write(_role_bytes(driver, after))
            os.utime(pa, ns=(T, T))
    return f"{a}{os.pathsep}{b}", go


def _arm(when: str, go, monkeypatch) -> None:
    """Run `go` at the timing point `when` (once; `find_each`: on each of the first `_DISCOVERY_ATTEMPTS` finds)."""
    import pythscribe.build as B

    # (main makes one discovery attempt and has no `_DISCOVERY_ATTEMPTS`: the cell runs there too, for the sweep)
    left = [getattr(E, "_DISCOVERY_ATTEMPTS", 1) if when == "find_each" else 1]

    def fire():
        if left[0] > 0:
            left[0] -= 1
            go()

    if when in ("find", "find_each"):
        real = B.find_pyths

        def find():
            p = real()
            fire()
            return p

        monkeypatch.setattr(B, "find_pyths", find)
    elif when == "version":
        realv = B.pyths_version

        def version(p):
            v = realv(p)
            fire()
            return v

        monkeypatch.setattr(B, "pyths_version", version)
    elif when == "prespawn":
        realt = tempfile.mkdtemp

        def mkdtemp(*a, **kw):
            fire()
            return realt(*a, **kw)

        monkeypatch.setattr(E.tempfile, "mkdtemp", mkdtemp)
    elif when == "spawn":
        realr = subprocess.run

        def run(argv, *a, **kw):
            if left[0] > 0 and "compile" in [str(x) for x in argv]:
                fire()  # after `_spawn_compiler`'s pre-run check, before the compiler runs
            return realr(argv, *a, **kw)

        monkeypatch.setattr(E.subprocess, "run", run)


def _restart(monkeypatch) -> None:
    """A new process: every in-process memo dropped; the on-disk module cache (PYTHSCRIBE_CACHE) kept."""
    from pythscribe import _binding_proof as BP

    for name, fresh in (("_REFUSED", dict), ("_PROJ", dict), ("_PYTHS_ID", dict), ("_BINDINGS", dict),
                        ("_DISCOVERY", lambda: [None]), ("_UDFS", weakref.WeakKeyDictionary)):
        monkeypatch.setattr(E, name, fresh())
    monkeypatch.setattr(BP, "_PAYLOADS", {})


def cell(kind: str, cache: str, policy: str, driver, tmp, monkeypatch, import_source) -> dict:
    import pythscribe.build as B
    from pythscribe._pin import COMPILER_VERSION

    layout, when, model = KIND_TABLE[kind]
    before, after = _plan(cache)
    path, go = _layout(layout, before, after, driver, tmp)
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
    _restart(monkeypatch)
    if model == "win":
        monkeypatch.setattr(E, "_sig", _win_sig_factory())
    inside = when not in ("between", "restart")
    if inside:
        _arm(when, go, monkeypatch)
    opts = {} if policy == "python" else {"fallback": "raise"}
    want = {"f": [2.0], "g": [3.0]}
    s, df = pd.Series([1.0]), pd.DataFrame({"a": [1.0]})
    mods = [import_source(SRC, "c636")]
    holder: list = []

    def call(k="f"):
        m = mods[-1]
        if cache == "projection_refusal":
            return engine_apply_rows(df, m.r, engine=wasm(**opts))
        if cache == "pickled_bytes":
            if not holder:  # the warm call; its bytes pickled
                u = wasm(m.f, **opts)
                v = u(s)
                holder.append(pickle.dumps(u))
                return v
            return pickle.loads(holder[0])(s)
        return engine_map(s, getattr(m, k), engine=wasm(**opts))

    warm = _outcome(call)
    n0 = len(log.read_text().split()) if log.exists() else 0
    if when == "between":
        go()
    elif when == "restart":
        go()
        _restart(monkeypatch)
        mods.append(import_source(SRC, "c636r"))
    k = "g" if cache == "new_request" else "f"
    got = _outcome(lambda: call(k))
    log_all = log.read_text().split() if log.exists() else []
    # (a transition inside the warm call: the compilers asked are judged over the whole cell)
    asked = log_all[0 if inside else n0:]
    cpy = want[k]  # engine="python" (CPython) on the same input
    answer = {"A": ["ok", cpy], "B": ["raise", "WasmEngineRefusal", "kernel-not-compilable", False]}
    if policy == "python":
        answer["B"] = ["ok", cpy]  # the default policy returns CPython's result for a refusal

    # (pickling a UDF its compiler refuses is refused in both policies, `WasmUdf.__reduce__`'s gate: that refusal is
    # then the refusing compiler's answer under the default policy too)
    refusal = ["raise", "WasmEngineRefusal", "kernel-not-compilable", False]
    also = {"B": [refusal]} if cache == "pickled_bytes" and policy == "python" else {}

    def verdict(o, judged_asked):
        if o == REPLACED:
            return "replaced"
        if (o == answer[after] or o in also.get(after, ())) and (after in judged_asked
                                                                  or answer[after] == answer[before]):
            return "right"
        if o == answer[before] or o in also.get(before, ()):
            return "stale"
        return "other"

    row = {"kind": kind, "cache": cache, "policy": policy, "before": before, "after": after, "warm": warm,
           "got": got, "asked": asked, "cpython": ["ok", cpy], "verdict": verdict(got, asked),
           "warm_verdict": verdict(warm, log_all[:n0]),
           "contract_module": when == "between" and layout == "in_place" and cache in ("admission", "pickled_bytes"),
           "cpython_equal": got == ["ok", cpy], "fault": os.environ.get("PYTHSCRIBE_TEST_FAULT")}
    row["ok"] = _good(row)
    dump = os.environ.get("PYTHSCRIBE_SWEEP8_ROWS")
    if dump:
        with open(dump, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=repr) + "\n")
    return row


CELLS = [(k, c, p) for k in KINDS for c in CACHES for p in POLICIES]


def _good(r: dict) -> bool:
    """REQUIRED, per cell."""
    if r["got"][0] == "ok" and not r["cpython_equal"]:
        return False  # a wrong value, never allowed
    if r["warm"][0] == "ok" and r["warm"][1] not in ([2.0], [3.0]):
        return False
    layout, when, model = KIND_TABLE[r["kind"]]
    strict = r["policy"] == "raise"
    if when == "find" and strict and r["warm_verdict"] not in ("right",):
        return False  # a race inside discovery settles within the warm call (bounded retries)
    if when in ("prespawn", "spawn") and strict:
        # no verdict of the new bytes is ever made or kept under the old identity: the warm call is the restart
        # refusal, and the new compiler never ran before it (`prespawn`: refused before the spawn)
        if r["warm"] != REPLACED or (when == "prespawn" and r["after"] in r["asked"][:1]):
            return False
        return r["verdict"] in ("replaced",)
    if when == "between" and layout == "in_place" and strict and r["cache"] not in ("admission", "pickled_bytes"):
        # a stat-invisible rewrite meets a strict caller: the old compiler's remembered refusal, or a NEW verdict of
        # the new bytes under the old identity (two compilers under one key), is the loud restart refusal
        return r["verdict"] == "replaced"
    if when in ("version", "restart", "find_each") or (when == "between" and layout != "in_place"):
        return r["verdict"] == "right"  # a new identity: the compiler now in place answers
    if r["contract_module"]:
        return r["verdict"] in ("right", "replaced", "stale")
    return r["verdict"] in ("right", "replaced")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits and /proc/self/exe")
@pytest.mark.parametrize("kind,cache,policy", CELLS)
def test_636_identity_never_stale(kind, cache, policy, engine_env, driver, tmp_path, monkeypatch, import_source,
                                  allow_fallback):
    r = cell(kind, cache, policy, driver, tmp_path, monkeypatch, import_source)
    assert r["ok"], f"verdict {r['verdict']} (warm {r['warm_verdict']}): {r}"


# the cells where each control's mechanism (main's) answers with the OLD compiler under `fallback="raise"`
RACE_RED = [(k, c) for k in ("race_perm_earlier", "race_persistent") for c in ("compile_refusal", "projection_refusal")]
WIN_RED = [("win_in_place", c) for c in ("compile_refusal", "projection_refusal", "new_request")]


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits and /proc/self/exe")
@pytest.mark.parametrize("kind,cache", RACE_RED)
def test_control_636_discovery_unbracketed_is_red(kind, cache, engine_env, driver, tmp_path, monkeypatch,
                                                  import_source, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "discovery_unbracketed")
    r = cell(kind, cache, "raise", driver, tmp_path, monkeypatch, import_source)
    assert not r["ok"] and "stale" in (r["verdict"], r["warm_verdict"]), r  # RED: the old answer stands


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits and /proc/self/exe")
@pytest.mark.parametrize("kind,cache", WIN_RED)
def test_control_636_content_unchecked_is_red(kind, cache, engine_env, driver, tmp_path, monkeypatch, import_source,
                                              allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "compiler_content_unchecked")
    r = cell(kind, cache, "raise", driver, tmp_path, monkeypatch, import_source)
    assert r["verdict"] != "replaced" and not r["ok"], r  # RED: the old answer, or the new one under the old key


def test_636_hash_count(engine_env, import_source, monkeypatch, allow_fallback):
    """Cost model, judged by call count: a remembered refusal replayed under the default policy and a
    remembered module re-used hash nothing; a fresh strict refusal hashes once per side of its one spawn (2, plus the
    identity's 2 when the compiler is first identified); a strict REPLAY hashes nothing while the content seal holds
    (the authority is the seal's O(1) answer; `test_636_content_authority` rewrites the file). Control: a
    planted per-call hash is counted."""
    m = import_source("def bad(x: float) -> list:\n    return [x]\n\n\ndef ok(x: float) -> float:\n"
                      "    return x + 1.0\n\n\ndef bad2(x: float) -> list:\n    return [x, x]\n", "c636h")
    s = pd.Series([1.0, 2.0])
    calls = []
    orig = E._content_digest

    def counted(p):
        calls.append(p)
        return orig(p)

    monkeypatch.setattr(E, "_content_digest", counted)
    lax, ok, strict = wasm(m.bad), wasm(m.ok), wasm(m.bad, fallback="raise")
    _outcome(lambda: lax(s))
    _outcome(lambda: ok(s))
    calls.clear()
    for _ in range(5):
        assert _outcome(lambda: lax(s)) == ["ok", [[1.0], [2.0]]]
        assert _outcome(lambda: ok(s)) == ["ok", [2.0, 3.0]]
    assert calls == [], calls
    got = _outcome(lambda: strict(s))
    assert got[:3] == ["raise", "WasmEngineRefusal", "kernel-not-compilable"] and len(calls) == 0, (got, calls)
    calls.clear()
    fresh = wasm(m.bad2, fallback="raise")  # a new source: one bindings spawn + one compile spawn, 2 hashes each
    got = _outcome(lambda: fresh(s))
    assert got[:3] == ["raise", "WasmEngineRefusal", "kernel-not-compilable"] and len(calls) == 4, (got, calls)
    # control: a hash planted on every identity ask is seen by this counter
    calls.clear()
    monkeypatch.setattr(E, "_usable_compiler_identity", lambda o=E._usable_compiler_identity: (counted("x"), o())[1])
    _outcome(lambda: lax(s))
    assert calls, "vacuous: the counter does not see a per-call hash"


# ---- the identity's parts, one property each (the RED marker names the observed effect)
def _red(rid: str, observed: str):
    pytest.fail(f"RED[{rid}]: {observed}", pytrace=False)


def test_636_locations_are_the_probes_when_nothing_answers(monkeypatch, tmp_path):
    """Discovery observes exactly the locations `find_pyths` may consult: with no compiler anywhere, the locations
    observed before `find()` are the probes it consulted (absolute PATH entries only, never the cwd)."""
    import pythscribe.build as B

    empty = tmp_path / "none"
    empty.mkdir()
    monkeypatch.delenv(B.PYTHS_ENV, raising=False)
    monkeypatch.setattr(B, "_BUNDLED_DIR", empty)
    monkeypatch.setattr(B, "_REPO_ROOT", empty)
    monkeypatch.setenv("PATH", os.pathsep.join(["relbin", str(tmp_path / "abs"), ""]))
    locs = E._discovery_locations()
    probes = [p for p, _ in E._discovery_probes(tmp_path / "nowhere" / "pyths")]
    if locs != probes:
        _red("locations", f"observed {sorted(set(locs) ^ set(probes))} beyond the probes")


def test_636_identity_names_the_path():
    """Two locations holding equal bytes under equal stat signatures are two identities (which file answered)."""
    sig = (1, 2, 3, 4, 5, 0o755)
    a, b = E._identity_of("v", "/x/pyths", sig, "d" * 64), E._identity_of("v", "/y/pyths", sig, "d" * 64)
    if a == b:
        _red("identity_path", "one identity for two paths")


def test_636_unreadable_compiler_is_no_compiler(tmp_path, monkeypatch, engine_env):
    """A compiler whose bytes cannot be read (or that vanished after discovery answered) has no content digest, and
    no identity: `compiler-unavailable`."""
    for p in (tmp_path / "missing", tmp_path):
        got = E._content_digest(p)
        if got is not None:
            _red("unreadable", f"{p.name or 'a directory'} digests as {got[:12]}")
    _restart(monkeypatch)
    with monkeypatch.context() as mp:  # the answer vanished between `find()` and its stat: no compiler, no memo
        mp.setattr(E, "_sig", lambda p: None)
        got = _outcome(E._compiler_identity_full)
        if got[:3] != ["raise", "WasmEngineRefusal", "compiler-unavailable"] or E._DISCOVERY[0] is not None:
            _red("vanished", f"{got[:3]}, memo {'published' if E._DISCOVERY[0] is not None else 'empty'}")
    _restart(monkeypatch)
    monkeypatch.setattr(E, "_content_digest", lambda p: None)
    got = _outcome(E._compiler_identity_full)
    if got[:3] != ["raise", "WasmEngineRefusal", "compiler-unavailable"]:
        _red("unreadable", f"identity made: {got}")


def test_636_replaced_names_the_restart():
    """The replaced-compiler refusal is marked, routed as `compiler-unavailable`, and names the restart."""
    e = E._replaced("/x/pyths", "a" * 64, None)
    got = (getattr(e, "compiler_replaced", None), getattr(e, "reason", None), "restart the process" in str(e))
    if got != (True, "compiler-unavailable", True):
        _red("replaced_shape", f"(flag, reason, names restart) = {got}")


def test_636_identity_is_the_full_identity(engine_env, monkeypatch):
    """`_compiler_identity` (the pickle contract's and every remembered verdict's key) is the full identity's pair."""
    _restart(monkeypatch)
    full = E._compiler_identity_full()
    got = E._compiler_identity()
    if got != full[:2]:
        _red("identity_pair", f"{got[1]!r} is not the full identity {full[1]!r}")


def test_636_every_verdict_is_verified(engine_env, monkeypatch):
    """No verdict bypasses the content authority -- one made by this call's own spawn, raised directly or as the
    cause, is verified like a remembered one (a `content_verified` mark on it is not a bypass). While the seal holds
    the check reads nothing; once the channel reports a change and the bytes differ, every verdict gets the restart
    refusal."""
    _restart(monkeypatch)
    E._compiler_identity_full()
    reads = []
    real = E._content_digest
    monkeypatch.setattr(E, "_content_digest", lambda p: (reads.append(p), real(p))[1])

    def verdict(own):
        e = E._refuse("engine=wasm: refused", "kernel-not-compilable")
        e.compiler_verdict = True
        if own:
            e.content_verified = True  # (a mark claiming the verdict was made by this call's spawn: ignored)
        return e

    outer = verdict(False)
    outer.__cause__ = verdict(True)
    cases = (("own", verdict(True)), ("own-cause", outer), ("remembered", verdict(False)))
    for name, e in cases:
        got = _outcome(lambda e=e: E._verify_replayed(e))
        if got != ["ok", None] or reads:
            _red("own_verdict", f"{name} under a quiet seal: {got[:3]}, {len(reads)} reads")
    seal = E._PYTHS_ID[E._DISCOVERY[0][4]][2]
    monkeypatch.setattr(E, "_content_digest", lambda p: "f" * 64)  # the bytes now in place differ ...
    seal._stale = True  # ... and the channel reported it
    for name, e in cases:
        got = _outcome(lambda e=e: E._verify_replayed(e))
        if got != REPLACED:
            _red("own_verdict", f"{name}: {got[:3]}")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits")
def test_636_bindings_of_a_replaced_compiler(engine_env, driver, tmp_path, monkeypatch):
    """The bindings spawn is a verdict spawn: after a stat-invisible rewrite (the Windows stat model) the replaced
    compiler gives no payload (the compile path raises the restart refusal); the compiler now in place, in a new
    process, gives one."""
    import pythscribe.build as B
    from pythscribe._pin import COMPILER_VERSION

    pa = tmp_path / "pyths"
    _put(pa, _role_bytes(driver, "B"), 0o755, T)
    monkeypatch.setenv("PYTHS_DRIVER_REAL", os.environ[B.PYTHS_ENV])
    monkeypatch.setenv("PYTHS_DRIVER_VERSION", COMPILER_VERSION)
    monkeypatch.setenv("PYTHS_DRIVER_LOG", str(tmp_path / "driver.log"))
    monkeypatch.setenv(B.PYTHS_ENV, str(pa))
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(tmp_path / "cache"))
    _restart(monkeypatch)
    monkeypatch.setattr(E, "_sig", _win_sig_factory())
    E._compiler_identity_full()
    with open(pa, "r+b") as fh:
        fh.write(_role_bytes(driver, "A"))
    os.utime(pa, ns=(T, T))
    got = _outcome(lambda: E.bindings_payload(SRC))
    if got != ["ok", None]:
        _red("bindings_replaced", f"{got[0]} {str(got[1:])[:80]}")
    _restart(monkeypatch)
    assert E.bindings_payload(SRC), "vacuous: the compiler now in place gives no payload"
