"""#640: a module's binding inventory is accepted only when it equals the pinned compiler's answer for its source.

The record and its SHA-256 digest are bytes of the module, so a deliberate rewrite that recomputes the digest passes
#634's integrity check. The reader (`data.engine.authenticated_module_inventory`, the ONE reader of a module record)
compares the record with the compiler's own answer for the record's source. Each property has its paired control:

* every same-source rewrite of a record row (deleted, added, substituted) with the digest RECOMPUTED and the code
  sections unchanged is refused; control (`inventory_unauthenticated`, #634's reader): every one is admitted, and a
  deleted row is then never proven;
* the end-to-end witness: the engine's cached module loses `global abs`, digest recomputed; a second process with a
  module-level `abs` gets CPython's value (default) / a refusal (strict); control: the interpreter's abs, silently;
* an honest module is admitted, with the compiler asked once; control: a planted compiler answer with one more name
  refuses it (the comparison is live);
* ONE authority: no other code in the package reads a module record; control: a planted call is found.
* a record the compiler cannot authenticate is refused, for every way the compiler fails to answer (absent, not
  startable, exit 1, signal 9, timeout, an unparsable or empty answer), the honest record included, each row
  reaching its OWN failure reason; the stand-in compilers start through the repository's platform-aware fixture
  launcher; controls: the same bytes admitted when the compiler answers, the resealed record admitted under #634's
  reader, a stand-in that cannot start matches no other row's reason.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from conftest import gate_import

pd = gate_import("pandas")

from m3_common import engine_child_env, engine_env, release_pyths  # noqa: E402,F401
from _jit_cache import new_jit_cache  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
EXP = 4.4816890703380645

# the committed `edit_distance` kernel (the #634 r2 witness): a module the compiler routes to WASM
SRC = (ROOT / "examples" / "wasm-use-cases" / "__pythscribe__" / "edit_distance" / "edit_distance.ps").read_text(
    encoding="utf-8")


def _leb(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _reseal(rec: bytes) -> bytes:
    """The record with its digest line recomputed (SHA-256 of the format line and every line after the digest)."""
    lines = rec.split(b"\n", 2)
    body = lines[2]
    digest = hashlib.sha256(lines[0] + b"\n" + body).hexdigest().encode()
    return lines[0] + b"\ndigest " + digest + b"\n" + body


def _swap_section(data: bytes, old: bytes, new: bytes) -> bytes:
    from pythscribe import _binding_proof as bp

    hdr = lambda sec: bytes([0]) + _leb(len(bp.SECTION) + 1 + len(sec)) + _leb(len(bp.SECTION)) + bp.SECTION  # noqa: E731
    assert data.count(hdr(old) + old) == 1
    return data.replace(hdr(old) + old, hdr(new) + new)


def _module(tmp_path: Path, src: str) -> bytes:
    ps = tmp_path / "k.ps"
    ps.write_text(src, encoding="utf-8", newline="\n")
    p = subprocess.run([str(release_pyths()), "compile", str(ps), "--target", "wasm", "-o", str(tmp_path / "k.js"),
                        "--quiet"], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    return (tmp_path / "k.wasm").read_bytes()


def _rewrites(sec: bytes) -> dict:
    """Every same-source rewrite of one obligation row, kept in canonical order, digest recomputed: each row deleted;
    each builtin the kernel does NOT read added; each row substituted by a name sorting at the same place."""
    head, sep, rest = sec.partition(b"\nsource ")
    lines = head.split(b"\n")
    ob = [i for i, ln in enumerate(lines) if ln.startswith((b"global ", b"math "))]
    out = {}
    for i in ob:
        out[f"delete {lines[i].decode()}"] = lines[:i] + lines[i + 1:]
        kind, _, v = lines[i].partition(b" ")
        cand = lines[:i] + [kind + b" " + v + b"_"] + lines[i + 1:]
        block = [x for x in cand if x.startswith(kind + b" ")]
        if block == sorted(set(block)):
            out[f"substitute {lines[i].decode()}"] = cand
    have = {ln for ln in lines if ln.startswith(b"global ")}
    for extra in (b"global max", b"global min", b"global sum", b"global print"):
        if extra not in have:
            g = sorted(have | {extra})
            first = min(i for i in ob if lines[i].startswith(b"global "))
            rest_lines = [ln for ln in lines[first:] if not ln.startswith(b"global ")]
            out[f"add {extra.decode()}"] = lines[:first] + g + rest_lines
    return {k: _reseal(b"\n".join(v) + sep + rest) for k, v in out.items()}


def _refused(inv) -> bool:
    from pythscribe import _binding_proof as bp

    return inv[0][:1] == (bp.REFUSED,)


def test_every_resealed_rewrite_of_the_record_is_refused(engine_env, tmp_path, monkeypatch):
    from pythscribe import _binding_proof as bp
    from pythscribe.data import engine as E

    data = _module(tmp_path, SRC)
    [sec] = bp.custom_sections(data, bp.SECTION)
    honest = E.authenticated_module_inventory(data, SRC)
    assert {"len", "range"} <= set(honest[0]) and not _refused(honest), honest
    rewrites = _rewrites(sec)
    assert len(rewrites) >= 8, sorted(rewrites)
    admitted_by_634 = refused = 0
    for what, bad in rewrites.items():
        forged = _swap_section(data, sec, bad)
        old = bp.module_inventory(forged, SRC)  # #634's reader: the digest matches, so it is admitted
        admitted_by_634 += not _refused(old)
        inv = E.authenticated_module_inventory(forged, SRC)
        assert _refused(inv) and "pinned compiler" in inv[1][0], (what, inv)
        refused += 1
    assert admitted_by_634 == len(rewrites)  # every row is a live witness of the #640 hole
    # control: #634's reader (the fault) admits every rewrite, a deleted row then never proven
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "inventory_unauthenticated")
    loose = E.authenticated_module_inventory(_swap_section(data, sec, rewrites["delete global len"]), SRC)
    assert not _refused(loose) and "len" not in loose[0], loose
    g = {"len": lambda _: 0, "__builtins__": vars(__builtins__) if not isinstance(__builtins__, dict) else __builtins__}
    fn = type(_refused)(compile("def edit_distance(a, b):\n    return len(a)\n", "<k>", "exec").co_consts[0], g)
    assert bp.prove_function(fn, loose[0], loose[1])[5] is None  # RED: the shadowed len is admitted
    print(f"N640-REWRITES: rows {len(rewrites)} | admitted by #634's reader {admitted_by_634} | refused {refused}")


def test_the_decorator_artifact_reader_routes_through_the_authority(engine_env, tmp_path):
    from pythscribe import _binding_proof as bp
    from pythscribe import decorators as D

    data = _module(tmp_path, SRC)
    [sec] = bp.custom_sections(data, bp.SECTION)
    forged = _swap_section(data, sec, _rewrites(sec)["delete global len"])

    class Binding:
        kernel_source = SRC

    assert not _refused(D.artifact_inventory(Binding(), data))
    inv = D.artifact_inventory(Binding(), forged)
    assert _refused(inv) and "pinned compiler" in inv[1][0], inv


def test_the_decorator_reader_refuses_unreadable_bytes_and_a_missing_source(engine_env, tmp_path):
    from pythscribe import decorators as D

    data = _module(tmp_path, SRC)

    class Binding:
        kernel_source = SRC

    class NoSource:
        kernel_source = None

    inv = D.artifact_inventory(Binding(), None)
    assert _refused(inv) and "cannot be read" in inv[1][0], inv
    inv = D.artifact_inventory(NoSource(), data)
    assert _refused(inv) and "source is unavailable" in inv[1][0], inv
    assert not _refused(D.artifact_inventory(Binding(), data))  # control: the same bytes with their source


PICKLE_KERNEL = textwrap.dedent('''
    def a640p(x: float) -> float:
        return abs(x) + 0.5
''')


@pytest.mark.parametrize("fault", ["", "inventory_unauthenticated"])
def test_a_resealed_shipped_module_is_refused_by_the_pickle_gate(engine_env, tmp_path, monkeypatch, fault):
    """The pickle gate reads a UDF's recorded modules (`_shadow_inputs`): an unpickled UDF whose shipped module lost
    `global abs` (digest recomputed) is pickled again while `abs` is shadowed. The gate must refuse (the record is
    not the compiler's); control (#634's reader): the lossy record hides the shadow, and the UDF pickles without
    it, so the receiving process computes the interpreter's abs where the origin computes 7.5."""
    import builtins
    import importlib
    import pickle

    from pythscribe import _binding_proof as bp
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    (tmp_path / "kernels_640p.py").write_text(PICKLE_KERNEL, encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        sys.modules.pop("kernels_640p", None)
        mod = importlib.import_module("kernels_640p")
    finally:
        sys.path.remove(str(tmp_path))
    u = wasm(mod.a640p)
    assert u(pd.Series([1.5])).tolist() == [2.0]
    r = pickle.loads(pickle.dumps(u))
    forged = 0
    for key, (ident, sha, data) in list(r._bytes.items()):
        [sec] = bp.custom_sections(data, bp.SECTION)
        assert b"global abs\n" in sec
        r._bytes[key] = (ident, sha, _swap_section(data, sec, _reseal(sec.replace(b"global abs\n", b""))))
        forged += 1
    assert forged >= 1
    monkeypatch.setattr(builtins, "abs", lambda x: 7.0)
    assert r.python_fn(1.5) == 7.5  # the origin's value
    if not fault:
        with pytest.raises(WasmEngineRefusal) as e:
            pickle.dumps(r)
        assert e.value.reason == "kernel-not-compilable", str(e.value)
    else:  # RED: pickled, the shadow does not travel
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
        pickle.dumps(r)


def test_control_a_planted_compiler_answer_refuses_an_honest_module(engine_env, tmp_path, monkeypatch):
    """The comparison is live: the compiler's (planted) answer with one more name refuses the honest module."""
    from pythscribe import _binding_proof as bp
    from pythscribe.data import engine as E

    data = _module(tmp_path, SRC)
    [sec] = bp.custom_sections(data, bp.SECTION)
    planted = _rewrites(sec)["add global max"]
    monkeypatch.setattr(bp, "known_payload", lambda s: planted if s == SRC else None)
    assert _refused(E.authenticated_module_inventory(data, SRC))


# Every way the authority can fail to get the compiler's answer (owner decision 2026-12-08: refuse). Each kind is a
# stand-in compiler reached through the SHIPPED subprocess call (`compiler_bindings_answer`), not a patched return.
# A stand-in is a Python script started through the repository's ONE fixture launcher
# (`tools/evidence/factory.py::launcher`: a one-line `.cmd` on Windows, an executable `#!/bin/sh` that execs this
# interpreter on POSIX), so it starts natively on every platform; an extensionless shebang file is not startable on
# Windows (CreateProcess: WinError 193), which would make every row "could not be started".
_FAIL_SCRIPTS = {
    "exit-1": "import sys\nsys.exit(1)\n",
    "signal-9": "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n",
    # stdout/stderr are closed first: on Windows the killed process is the launcher's cmd.exe, and `subprocess.run`
    # reads the pipes to their end after the kill (Lib/subprocess.py::run), which this process must not hold open
    "timeout": "import os, time\nos.close(1)\nos.close(2)\ntime.sleep(30)\n",
    # bytes, not text: a text stdout writes CRLF on Windows, and the row pins the compiler's exact bytes
    "unparsable": "import sys\nsys.stdout.buffer.write(b'not a bindings record\\n')\n",
    "empty-stdout": "import sys\nsys.exit(0)\n",
}
FAIL_KINDS = ["absent", "oserror", *_FAIL_SCRIPTS]

# The failure each kind must REACH: the `why` the authority reports for it (`compiler_bindings_answer`), or for an
# answer it parses (`unparsable`, `empty-stdout`) the payload it got; and the refusal text the record then carries.
# A row passes only on its OWN reason, so a stand-in that fails to start can never satisfy another row.
_TIMEOUT = 2
_INTENDED = {
    "absent": (None, "no usable compiler (", "cannot be authenticated: no usable compiler ("),
    "oserror": (None, "the compiler could not be started (FileNotFoundError)",
                "cannot be authenticated: the compiler could not be started (FileNotFoundError)"),
    "exit-1": (None, "the compiler exited 1", "cannot be authenticated: the compiler exited 1;"),
    "signal-9": (None, "the compiler was killed by signal 9", "cannot be authenticated: the compiler was killed by signal 9;"),
    "timeout": (None, f"the compiler did not answer within {_TIMEOUT} s",
                f"cannot be authenticated: the compiler did not answer within {_TIMEOUT} s;"),
    "unparsable": (b"not a bindings record\n", "", "cannot be authenticated: the compiler's answer for its source does not parse"),
    "empty-stdout": (b"", "", "cannot be authenticated: the compiler's answer for its source does not parse"),
}
# Windows has no signal death (TerminateProcess sets an exit code; Lib/subprocess.py reports no negative returncode)
_POSIX_ONLY = {"signal-9": "a process killed by a signal exists on POSIX only"}


def _fixture_launcher(d: Path, name: str, script: Path) -> Path:
    """The repository's one fixture launcher (`tools/evidence/factory.py::launcher`) for this host."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.evidence.factory import launcher

    return launcher(d, name, script)


def _stand_in(kind: str, tmp_path: Path, monkeypatch):
    """Make the engine's compiler a stand-in that fails in `kind`'s way."""
    from pythscribe import _binding_proof as bp
    from pythscribe.data import engine as E

    monkeypatch.setattr(bp, "known_payload", lambda s: None)
    monkeypatch.setattr(E, "_BINDINGS", {})
    if kind == "absent":
        def none():
            raise E._refuse("engine=wasm: no pyths compiler (stand-in)", "compiler-unavailable")

        # the merge with #636: every compiler use goes through the content authority (`_compiler_identity_full`),
        # so the stand-in replaces that authority, not its 2-tuple view
        monkeypatch.setattr(E, "_compiler_identity_full", none)
        return
    if kind == "oserror":
        exe = tmp_path / "no-such-dir" / "pyths"  # does not exist: FileNotFoundError on every platform
    else:
        script = tmp_path / f"pyths_{kind.replace('-', '_')}.py"
        script.write_text(_FAIL_SCRIPTS[kind], encoding="utf-8")
        exe = _fixture_launcher(tmp_path, f"pyths-{kind}", script)
    # the stand-in's own content digest. For `oserror` it is None (the file does not exist): real discovery would
    # refuse such a compiler earlier; the None digest is injected so `_verify_content` passes and the spawn's OSError
    # handler is the one exercised
    digest = E._content_digest(exe)
    monkeypatch.setattr(E, "_compiler_identity_full", lambda: (exe, f"stand-in-{kind}", digest))
    monkeypatch.setattr(E, "_BINDINGS_TIMEOUT", _TIMEOUT)


@pytest.mark.parametrize("kind", FAIL_KINDS)
def test_a_record_the_compiler_cannot_authenticate_is_refused(engine_env, tmp_path, monkeypatch, kind):
    """No compiler answer, whatever the reason, admits nothing: the honest record AND a resealed one are refused,
    through all three readers' authority, each with its OWN failure reason (`_INTENDED`). Controls: the same bytes
    are admitted when the real compiler answers (the refusal is the failure's, not the record's), and under #634's
    reader (`inventory_unauthenticated`) the resealed record is admitted (the authority is what refuses it)."""
    from pythscribe import _binding_proof as bp
    from pythscribe.data import engine as E

    if kind in _POSIX_ONLY and os.name != "posix":
        pytest.skip(_POSIX_ONLY[kind])
    data = _module(tmp_path, SRC)
    [sec] = bp.custom_sections(data, bp.SECTION)
    resealed = _swap_section(data, sec, _rewrites(sec)["delete global len"])
    assert not _refused(E.authenticated_module_inventory(data, SRC))  # control: the compiler answers
    _stand_in(kind, tmp_path, monkeypatch)
    want_payload, want_why, want_refusal = _INTENDED[kind]
    payload, why = E.compiler_bindings_answer(SRC)
    assert payload == want_payload, (kind, payload, why)
    assert why.startswith(want_why) and (why == want_why or want_why.endswith("(")), (kind, why)
    for d in (data, resealed):
        inv = E.authenticated_module_inventory(d, SRC)
        assert _refused(inv) and want_refusal in inv[1][0], (kind, inv)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "inventory_unauthenticated")  # control: #634's reader
    assert not _refused(E.authenticated_module_inventory(resealed, SRC))
    print(f"N640-FAIL-KIND: {kind} | refused honest + resealed | reason {why or 'unparsable answer'}")


def test_control_a_stand_in_that_cannot_start_reaches_no_other_kinds_reason(engine_env, tmp_path, monkeypatch):
    """The intended-reason check is what makes each row mean its kind: a stand-in that cannot be started (the
    Windows WinError 193 arm of an extensionless shebang file, reproduced on every host by a missing file) reports
    `could not be started`, which matches NO other kind's intended reason."""
    from pythscribe.data import engine as E

    _stand_in("oserror", tmp_path, monkeypatch)
    payload, why = E.compiler_bindings_answer(SRC)
    others = [k for k, (p, w, _) in _INTENDED.items() if k != "oserror" and p == payload and why.startswith(w)
              and (why == w or w.endswith("("))]
    assert others == [], (why, others)


def test_the_fixture_launcher_is_platform_aware(tmp_path):
    """The stand-ins' launcher is the repository's one platform-aware launcher: a `.cmd` for Windows, an executable
    `#!/bin/sh` for POSIX; on this host it starts and runs the script under this interpreter. Control: the
    round-2 fixture (an extensionless `#!/bin/sh` file) is not a file Windows can start
    (`tools/evidence/factory.py::windows_start`, CPython's CreateProcess rule)."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.evidence.factory import launcher, windows_start

    script = tmp_path / "s.py"
    script.write_text("import sys\nsys.exit(7)\n", encoding="utf-8")
    (tmp_path / "nt").mkdir()
    nt = launcher(tmp_path / "nt", "pyths-x", script, platform="nt")
    assert nt.suffix == ".cmd" and windows_start([nt])[0] == "batch"
    host = _fixture_launcher(tmp_path, "pyths-x", script)
    assert subprocess.run([str(host)], capture_output=True, timeout=60).returncode == 7
    old = tmp_path / "pyths-r2"
    old.write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(OSError) as e:
        windows_start([old])
    assert e.value.errno == 193


def test_a_query_that_raises_refuses_the_record(engine_env, tmp_path, monkeypatch):
    """The authority's own guard: if asking the compiler raises anything (a defect in the query path, not one of the
    failure kinds it names), the record is refused with that reason, never admitted. Control: the same bytes are
    admitted when the query answers."""
    from pythscribe import _binding_proof as bp
    from pythscribe.data import engine as E

    data = _module(tmp_path, SRC)
    assert not _refused(E.authenticated_module_inventory(data, SRC))  # control
    monkeypatch.setattr(bp, "known_payload", lambda s: None)

    def boom(source):
        raise RuntimeError("stand-in defect in the query path")

    monkeypatch.setattr(E, "compiler_bindings_answer", boom)
    inv = E.authenticated_module_inventory(data, SRC)
    assert _refused(inv) and "could not be asked (RuntimeError)" in inv[1][0], inv


DECORATOR_DRIVER = textwrap.dedent('''
    import json, sys, warnings
    warnings.simplefilter("ignore")
    sys.path.insert(0, sys.argv[1])
    import kernels as m
    from pythscribe import binding_of
    from pythscribe.decorators import ModeError
    b = binding_of(m.edit_distance)
    try:
        out = {"call": ["ok", m.edit_distance([1, 2, 3], [1, 3], [0] * 3, [0] * 3)]}
    except ModeError as e:
        out = {"call": ["ModeError", str(e)[:600]]}
    out["python_calls"], out["server_calls"] = b.counts()
    print(json.dumps(out))
''')


@pytest.mark.parametrize("mode", ["auto", "server"])
def test_a_shipped_artifact_with_no_compiler_runs_python_under_auto_and_raises_mode_error_when_explicit(mode):
    """The `@wasm` decorator path on a SHIPPED artifact (the committed `examples/wasm-use-cases/__pythscribe__/`),
    in a fresh process: with no usable compiler its record cannot be authenticated, so under `auto` the call runs
    the Python body and under an explicit mode it raises `ModeError` naming the reason (the owner decision's two
    arms). Control: the same process shape with the pinned compiler runs the WASM kernel."""
    example = ROOT / "examples" / "wasm-use-cases"

    def run(pyths: str) -> dict:
        drop = ("PYTHSCRIBE_MODE", "PYTHSCRIBE_TEST_FAULT")
        env = {k: v for k, v in __import__("os").environ.items() if k not in drop}
        env.update(PYTHONPATH=str(ROOT), PYTHSCRIBE_PYTHS=pyths, PATH="/usr/bin:/bin")
        if mode != "auto":
            env["PYTHSCRIBE_MODE"] = mode
        p = subprocess.run([sys.executable, "-c", DECORATOR_DRIVER, str(example)], capture_output=True, text=True,
                           env=env, timeout=600)
        assert p.returncode == 0, p.stderr[-3000:]
        return json.loads(p.stdout.strip().splitlines()[-1])

    present = run(str(release_pyths()))
    assert present == {"call": ["ok", 1], "python_calls": 0, "server_calls": 1}, present  # control
    absent = run("/no/such/pyths")
    if mode == "auto":
        assert absent == {"call": ["ok", 1], "python_calls": 1, "server_calls": 0}, absent
    else:
        assert absent["call"][0] == "ModeError", absent
        assert "cannot be authenticated: no usable compiler" in absent["call"][1], absent
        assert absent["server_calls"] == 0, absent


def test_an_unauthenticated_record_falls_back_under_auto_and_raises_when_explicit(engine_env, allow_fallback,
                                                                                  tmp_path):
    """The refusal is the keyed one: with no usable compiler in the second process, a cached module of a kernel is
    not run; `engine=wasm` (auto fallback) returns the interpreter's value and `fallback="raise"` raises
    `WasmEngineRefusal`. Control: the same cache with the compiler present runs the module."""
    (tmp_path / "kernels_640c.py").write_text(CACHE_KERNELS, encoding="utf-8")
    cache = Path(new_jit_cache("n640-nocompiler"))
    first = _cache_run(tmp_path, cache, "clean")
    assert first["strict"] == ["ok", [EXP + 1.5]], first
    second = _cache_run(tmp_path, cache, "shadow", extra_env={"PYTHSCRIBE_PYTHS": str(tmp_path / "no-such-pyths")})
    assert second["strict"][0] == "refuse", second
    assert second["default"] == [EXP + 7.0], second  # CPython: the program's abs
    third = _cache_run(tmp_path, cache, "clean")  # control: the compiler is back, the module runs
    assert third["strict"] == ["ok", [EXP + 1.5]], third


CACHE_KERNELS = textwrap.dedent('''
    import math


    def k(x: float) -> float:
        return math.exp(x) + abs(x)
''')

CACHE_DRIVER = textwrap.dedent('''
    import json, sys, warnings
    warnings.simplefilter("ignore")
    sys.path.insert(0, sys.argv[1])
    import pandas as pd
    import kernels_640c as m
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal
    if sys.argv[2] == "shadow":
        m.abs = lambda x: 7.0
    out = {}
    try:
        out["strict"] = ["ok", pd.Series([1.5]).map(m.k, engine=wasm(fallback="raise")).tolist()]
    except WasmEngineRefusal as e:
        out["strict"] = ["refuse", str(e)[:400]]
    out["default"] = pd.Series([1.5]).map(m.k, engine=wasm).tolist()
    print(json.dumps(out))
''')


def _cache_run(tmp_path, cache: Path, mode: str, fault: str = "", extra_env: dict | None = None) -> dict:
    env = engine_child_env(cache)
    env.pop("PYTHSCRIBE_TEST_FAULT", None)
    if fault:
        env["PYTHSCRIBE_TEST_FAULT"] = fault
    env.update(extra_env or {})
    p = subprocess.run([sys.executable, "-c", CACHE_DRIVER, str(tmp_path), mode], capture_output=True, text=True,
                       env=env, timeout=600, cwd=str(tmp_path))
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("fault", ["", "inventory_unauthenticated"])
def test_a_resealed_cached_module_is_refused(engine_env, allow_fallback, tmp_path, fault):
    """The engine's on-disk module cache: a first process compiles the kernel; its cached module's record then loses
    `global abs` AND gets its digest recomputed; a second process with a module-level `abs` must not run it. Under
    the control (#634's reader) it computes the interpreter's abs: exp(1.5) + 1.5, where CPython gives exp(1.5) + 7."""
    from pythscribe import _binding_proof as bp

    (tmp_path / "kernels_640c.py").write_text(CACHE_KERNELS, encoding="utf-8")
    cache = Path(new_jit_cache("n640-reseal"))
    first = _cache_run(tmp_path, cache, "clean")
    assert first["strict"] == ["ok", [EXP + 1.5]], first
    edited = 0
    for p in cache.rglob("*.wasm"):
        data = p.read_bytes()
        found = bp.custom_sections(data, bp.SECTION)
        if len(found) != 1 or b"global abs\n" not in found[0]:
            continue
        p.write_bytes(_swap_section(data, found[0], _reseal(found[0].replace(b"global abs\n", b""))))
        edited += 1
    assert edited >= 1
    second = _cache_run(tmp_path, cache, "shadow", fault)
    clean = _cache_run(tmp_path, cache, "clean", fault)  # no shadow: the resealed module itself is not run
    if not fault:
        assert second["strict"][0] == "refuse", second
        assert second["default"] == [EXP + 7.0], second  # CPython: the program's abs
        assert clean["strict"][0] == "refuse" and "pinned compiler" in clean["strict"][1], clean
        assert clean["default"] == [EXP + 1.5], clean
    else:  # RED: the interpreter's abs, silently, in both modes
        assert second["strict"] == ["ok", [EXP + 1.5]] and second["default"] == [EXP + 1.5], second
        assert clean["strict"] == ["ok", [EXP + 1.5]], clean


def _readers(text: str, where: str) -> list[str]:
    """Calls of `module_inventory` outside the authority (and outside `_binding_proof`, which defines it)."""
    hits = []
    tree = ast.parse(text)
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name == "authenticated_module_inventory":
            for n in ast.walk(fn):
                n._in_authority = True  # type: ignore[attr-defined]
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and not getattr(n, "_in_authority", False):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
            if name == "module_inventory":
                hits.append(f"{where}:{n.lineno}")
    return hits


def test_one_authority_reads_module_records():
    pkg = ROOT / "pythscribe"
    hits = []
    for p in sorted(pkg.rglob("*.py")):
        if p.name == "_binding_proof.py" or "__pycache__" in p.parts:
            continue
        hits += _readers(p.read_text(encoding="utf-8"), p.relative_to(ROOT).as_posix())
    assert hits == [], hits
    # control: a planted second reader is found
    planted = "def f(d, s):\n    from pythscribe import _binding_proof as bp\n    return bp.module_inventory(d, s)\n"
    assert _readers(planted, "planted.py") == ["planted.py:3"]
