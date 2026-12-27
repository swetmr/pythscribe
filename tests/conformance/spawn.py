"""The ONE way the conformance tooling runs a corpus program (or anything that executes one: the
CPython oracle, `pyths compile|run`, node) — with a hard MEMORY CAP on the child, a hard OUTPUT
BUDGET on what the parent captures, and a timeout, and no orphan surviving any of them.

Why (2026-09-24): uncapped CPython oracle runs of MicroPython memory-stress tests drove single
python.exe processes to 8 GB working set / 27-34 GB private commit on a 31.7 GB machine
(machine-wide paging; the likely cause of an earlier session crash). And (code review r1 B1) the
memory cap bounds only the CHILD: a child that merely PRINTS delivered 0.7-0.9 GB into the harness
parent within 4 s through `communicate()` (a plausible cause of a 5 GB python.exe harness). So the
parent reads each pipe in chunks into a bounded buffer (OUT_LIMIT bytes per stream); on overflow it
stops retaining, kills the whole tree and reports OUTPUT_RC.

  Windows  the child is created SUSPENDED, assigned to a fresh Job Object, then resumed, so nothing
           runs a single instruction outside the caps:
             JOB_OBJECT_LIMIT_PROCESS_MEMORY = MEM_LIMIT committed bytes PER PROCESS (inherited by
               every descendant, e.g. `py` launcher -> python.exe, `pyths run` -> node);
             JOB_OBJECT_LIMIT_JOB_MEMORY = 2 x MEM_LIMIT for the WHOLE PROGRAM
               tree (a compiled program is at most two processes, pyths -> node, so this is the
               per-program bound: 2 GiB, x MAX_JOBS = 8 GiB machine-wide for children);
             JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE.
           A completion port watches the job: on JOB_OBJECT_MSG_{PROCESS,JOB}_MEMORY_LIMIT the WHOLE
           job is terminated (killed by the cap, not left to limp on a MemoryError) and the result is
           RESOURCE_RC. After the child exits the watcher is stopped and the port is DRAINED (timeout
           0) before `hit` is read, so a limit message the watcher had not yet dequeued is never lost
           (r1 S1: otherwise the same program flips between RESOURCE_RC and its own MemoryError rc).
           The job handle is closed on every path, so KILL_ON_JOB_CLOSE reaps any survivor.
  POSIX    a tiny exec trampoline (`python -I -S -c <setrlimit; execvp>`) sets RLIMIT_AS = MEM_LIMIT
           for a CPython oracle (it reserves no large address space) and RLIMIT_DATA for everything
           else (V8/node reserve many GB of PROT_NONE address space for WASM guard regions, which
           RLIMIT_AS would refuse); the kind is decided from the CHILD's resolved executable in ONE
           place (`_address_space_cap`), so an `oracle=True` spawn of node gets RLIMIT_DATA, then execs the command — no `preexec_fn`, which Python documents
           as unsafe from a threaded parent (the pools here are 4 threads; r1 S2). rlimits are PER
           PROCESS (inherited by descendants); there is no per-program aggregate bound on POSIX.
           A new session + killpg reaps the tree on timeout / overflow. Allocation failure surfaces
           as MemoryError / a V8 OOM abort and is mapped to RESOURCE_RC from the stderr signature.
           Exercised on public CI (Linux) by tests/pythscribe/test_conformance_harness.py
           (test_s_*, test_t_output_*, test_t_posix_*); this Windows host cannot run it (WSL
           unavailable), so the POSIX branch is verified by CI only.

Result: (rc, stdout, stderr) text (CRLF -> LF), with three sentinel rcs:
  TIMEOUT_RC  (-9)  the timeout fired (partial stdout kept);          stderr starts "TIMEOUT"
  RESOURCE_RC (-8)  the memory cap fired;                              stderr starts "RESOURCE_LIMIT"
  OUTPUT_RC   (-7)  a stream exceeded OUT_LIMIT (the captured prefix,
                    <= OUT_LIMIT bytes, is kept);                      stderr starts "OUTPUT_LIMIT"
Precedence when several fire: RESOURCE_RC > OUTPUT_RC > TIMEOUT_RC.
Parent memory per running program is therefore O(2 x OUT_LIMIT); MAX_JOBS (4) is the ceiling on
concurrently running programs for every pool in this directory.
"""
from __future__ import annotations

import codecs
import os
import re
import shutil
import subprocess
import sys
import threading

MEM_LIMIT = 1 << 30  # 1 GiB committed memory per process
OUT_LIMIT = 4 << 20  # 4 MiB captured per stream (stdout, stderr)
MAX_JOBS = 4
TIMEOUT_RC = -9
RESOURCE_RC = -8
OUTPUT_RC = -7
# not returned by run_capped: the harness's rc for an ORACLE that could not be spawned at all
# (run_capped raises OSError; harness.run / diffnorm.run map it here -> `oracle_error`, exit 3)
SPAWN_FAIL_RC = -6
_GRACE = 5  # s to wait for the pipes to reach EOF after the direct child exited


def split_command(text: str) -> list[str]:
    r"""THE quote-aware splitter for an interpreter COMMAND string (PYTHS_ORACLE_PYTHON; #498/#482 r13, codex r12 C3):
    whitespace separates words, "..." / '...' group -- `"C:/Program Files/Python314/python.exe" -I` keeps the spaced
    path as ONE word -- and a backslash is LITERAL (`C:\Py\python.exe` keeps its separators). POSIX shlex.split eats
    backslashes; a bare str.split breaks a quoted path. An unbalanced quote raises ValueError (fail loud)."""
    import shlex
    lx = shlex.shlex(text, posix=True)
    lx.whitespace_split = True
    lx.escape = ""
    lx.commenters = ""
    return list(lx)


def split_build_paths(text: str, maxsplit: int = -1, windows: bool = os.name == "nt") -> list[str]:
    r"""THE splitter for a `:`-separated list of PATHS on a command line (`--build head=<pyths>:<tree>`,
    `--lane name=<pyths>:<repo>[:<fault>]`): `str.split(":", maxsplit)`, except that on Windows a drive colon stays
    in its field -- `C:\b\pyths.exe:C:\tree` is `['C:\b\pyths.exe', 'C:\tree']`, where a bare split gives `C` as the
    compiler (winfix1 M1). A drive colon: a field that starts with one ASCII letter, `:`, then `\` or `/`.
    On POSIX (`windows` False) it IS `text.split(":", maxsplit)`."""
    if not windows:
        return text.split(":", maxsplit)
    out: list[str] = []
    pos = 0
    while maxsplit < 0 or len(out) < maxsplit:
        drive = (len(text) > pos + 2 and text[pos].isascii() and text[pos].isalpha() and text[pos + 1] == ":"
                 and text[pos + 2] in "\\/")
        cut = text.find(":", pos + 2 if drive else pos)
        if cut < 0:
            break
        out.append(text[pos:cut])
        pos = cut + 1
    out.append(text[pos:])
    return out


def oracle_argv(default: str = "python") -> list[str]:
    """The oracle interpreter argv from PYTHS_ORACLE_PYTHON (unset / empty -> `default`), via split_command."""
    return split_command(os.environ.get("PYTHS_ORACLE_PYTHON") or default) or [default]


def jobs(requested: int | None = None) -> int:
    """Concurrency for a program pool: HARNESS_JOBS (or `requested`), never above MAX_JOBS.
    A HARNESS_JOBS that is not an integer is a ValueError with a clear message (the harness checks
    it with the arguments, before any build or program: a usage error, exit 64 -- r1-opus nit f)."""
    if requested:
        n = requested
    else:
        raw = os.environ.get("HARNESS_JOBS", str(MAX_JOBS))
        try:
            n = int(raw)
        except ValueError:
            raise ValueError(f"HARNESS_JOBS={raw!r} is not an integer (the number of programs run "
                             f"at once, 1..{MAX_JOBS})") from None
    return max(1, min(MAX_JOBS, n))


def _decode(buf: bytearray, truncated: bool) -> str:
    """UTF-8 text, CRLF -> LF. A TRUNCATED capture drops an incomplete trailing UTF-8 sequence
    (and a dangling CR) instead of inventing U+FFFD, so it stays an exact prefix of the program's
    real output (the scorers' `py_out.startswith(out)` rule depends on that)."""
    if truncated:
        s = codecs.getincrementaldecoder("utf-8")(errors="replace").decode(bytes(buf), final=False)
        s = s.replace("\r\n", "\n")
        return s[:-1] if s.endswith("\r") else s
    return bytes(buf).decode("utf-8", errors="replace").replace("\r\n", "\n")


class _Capture:
    """Read one pipe to EOF in chunks, retaining at most `budget` bytes; the first byte past the
    budget calls `overflow()` (which kills the tree). Past the budget, bytes are read and dropped
    so the (dying) child never blocks on a full pipe."""

    def __init__(self, stream, budget: int, overflow):
        self.buf = bytearray()
        self.over = False
        self._t = threading.Thread(target=self._pump, args=(stream, budget, overflow), daemon=True)
        self._t.start()

    def _pump(self, stream, budget, overflow):
        try:
            while True:
                chunk = stream.read1(65536)
                if not chunk:
                    return
                room = budget - len(self.buf)
                if len(chunk) <= room:
                    self.buf += chunk
                    continue
                if room > 0:
                    self.buf += chunk[:room]
                if not self.over:
                    self.over = True
                    overflow()
        except (OSError, ValueError):
            return
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def join(self, timeout=None) -> bool:
        self._t.join(timeout)
        return not self._t.is_alive()


def _collect(proc: subprocess.Popen, timeout, out_limit: int, kill):
    """Wait for `proc` under the timeout while both pipes are captured under the budget.
    Returns (rc, stdout_capture, stderr_capture, timed_out, overflowed)."""
    over = threading.Event()

    def overflow():
        if not over.is_set():
            over.set()
            kill()

    co = _Capture(proc.stdout, out_limit, overflow)
    ce = _Capture(proc.stderr, out_limit, overflow)
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill()  # the whole tree, not just the direct child
        proc.wait()
    # a descendant can hold the pipes open after the direct child exits: give it a grace period,
    # then reap the tree, so the parent never waits on (or buffers for) an orphan
    if not (co.join(_GRACE) and ce.join(_GRACE)):
        kill()
        co.join()
        ce.join()
    return proc.returncode, co, ce, timed_out, over.is_set()


def _result(rc, co, ce, timed_out, overflowed, hit, limit, out_limit):
    # r2 S1: ANY kill (memory cap, timeout, either stream's overflow) can cut a stream inside a
    # multi-byte character, so every sentinel decodes BOTH streams as truncated (exact prefix)
    killed = bool(hit or timed_out or overflowed or co.over or ce.over)
    out, err = _decode(co.buf, killed), _decode(ce.buf, killed)
    if hit:
        return RESOURCE_RC, out, f"RESOURCE_LIMIT: > {limit} bytes committed\n" + err
    if overflowed or co.over or ce.over:
        tripped = [n for n, c in (("stdout", co), ("stderr", ce)) if c.over]
        which = "+".join(tripped) + "".join(
            f" ({n} cut by the kill)" for n in ("stdout", "stderr") if n not in tripped)
        return OUTPUT_RC, out, f"OUTPUT_LIMIT: {which} > {out_limit} bytes captured\n" + err
    if timed_out:
        return TIMEOUT_RC, out, "TIMEOUT\n" + err
    return rc, out, err


# ---------------------------------------------------------------------------------------------
# Windows: Job Object
# ---------------------------------------------------------------------------------------------
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")
    _CREATE_SUSPENDED = 0x00000004
    _LIMIT_PROCESS_MEMORY = 0x00000100
    _LIMIT_JOB_MEMORY = 0x00000200
    _LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _JobObjectExtendedLimitInformation = 9
    _JobObjectAssociateCompletionPortInformation = 7
    _MSG_PROCESS_MEMORY_LIMIT = 9
    _MSG_JOB_MEMORY_LIMIT = 10
    _MEMORY_MSGS = (_MSG_PROCESS_MEMORY_LIMIT, _MSG_JOB_MEMORY_LIMIT)
    _MSG_ACTIVE_PROCESS_ZERO = 4
    _INVALID_HANDLE = wintypes.HANDLE(-1).value

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class _EXT_LIMIT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _BASIC_LIMIT),
                    ("IoInfo", _IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class _ASSOC_PORT(ctypes.Structure):
        _fields_ = [("CompletionKey", ctypes.c_void_p), ("CompletionPort", wintypes.HANDLE)]

    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             wintypes.DWORD)
    _k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _k32.CreateIoCompletionPort.restype = wintypes.HANDLE
    _k32.CreateIoCompletionPort.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p,
                                            wintypes.DWORD)
    _k32.GetQueuedCompletionStatus.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
                                               ctypes.POINTER(ctypes.c_void_p),
                                               ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD)
    _ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)

    def _check(ok, what: str):
        if not ok:
            raise OSError(ctypes.get_last_error(), f"spawn: {what} failed")
        return ok

    def _make_job(limit: int):
        job = _check(_k32.CreateJobObjectW(None, None), "CreateJobObjectW")
        info = _EXT_LIMIT()
        info.BasicLimitInformation.LimitFlags = (_LIMIT_PROCESS_MEMORY | _LIMIT_JOB_MEMORY
                                                 | _LIMIT_KILL_ON_JOB_CLOSE)
        info.ProcessMemoryLimit = limit
        info.JobMemoryLimit = 2 * limit
        _check(_k32.SetInformationJobObject(job, _JobObjectExtendedLimitInformation,
                                            ctypes.byref(info), ctypes.sizeof(info)),
               "SetInformationJobObject(limits)")
        port = _check(_k32.CreateIoCompletionPort(_INVALID_HANDLE, None, None, 1),
                      "CreateIoCompletionPort")
        assoc = _ASSOC_PORT(None, port)
        _check(_k32.SetInformationJobObject(job, _JobObjectAssociateCompletionPortInformation,
                                            ctypes.byref(assoc), ctypes.sizeof(assoc)),
               "SetInformationJobObject(port)")
        return job, port

    def _dequeue(port, wait_ms: int):
        msg, key, ov = wintypes.DWORD(), ctypes.c_void_p(), ctypes.c_void_p()
        if _k32.GetQueuedCompletionStatus(port, ctypes.byref(msg), ctypes.byref(key),
                                          ctypes.byref(ov), wait_ms):
            return msg.value
        return None

    def _watch(job, port, hit: threading.Event, done: threading.Event) -> None:
        while not done.is_set():
            m = _dequeue(port, 100)
            if m in _MEMORY_MSGS:
                hit.set()
                _k32.TerminateJobObject(job, 0xC0000017)  # STATUS_NO_MEMORY
            elif m == _MSG_ACTIVE_PROCESS_ZERO:
                return

    def _drain(port, hit: threading.Event) -> None:
        """r1 S1: after the watcher stopped, consume everything still queued (timeout 0)."""
        while True:
            m = _dequeue(port, 0)
            if m is None:
                return
            if m in _MEMORY_MSGS:
                hit.set()


def _cap_windows(proc: subprocess.Popen, limit: int):
    """Assign the (suspended) child to a capped job, start the watcher, resume the child."""
    job, port = _make_job(limit)
    _check(_k32.AssignProcessToJobObject(job, int(proc._handle)), "AssignProcessToJobObject")
    hit, done = threading.Event(), threading.Event()
    t = threading.Thread(target=_watch, args=(job, port, hit, done), daemon=True)
    t.start()
    _ntdll.NtResumeProcess(int(proc._handle))
    return job, port, hit, done, t


# ---------------------------------------------------------------------------------------------
# POSIX: exec trampoline (no preexec_fn)
# ---------------------------------------------------------------------------------------------
_TRAMPOLINE = ("import os, resource, sys\n"
               "lim = int(sys.argv[1])\n"
               "res = resource.RLIMIT_AS if sys.argv[2] == 'AS' else resource.RLIMIT_DATA\n"
               "resource.setrlimit(res, (lim, lim))\n"
               "os.execvp(sys.argv[3], sys.argv[3:])\n")


def _posix_argv(cmd, limit: int, is_oracle: bool) -> list:
    """`cmd` wrapped in the rlimit trampoline (see module doc). `is_oracle` is the CAP KIND, decided by
    `_address_space_cap` from the child, never by the caller's role flag alone."""
    return [sys.executable, "-I", "-S", "-c", _TRAMPOLINE, str(limit),
            "AS" if is_oracle else "DATA", *map(str, cmd)]


# The basename of a CPython interpreter's REAL executable (`python`, `python3`, `python3.14`, `python3.14t`).
_CPYTHON_EXE = re.compile(r"python(?:\d+(?:\.\d+)?t?)?(?:\.exe)?", re.IGNORECASE)


def _address_space_cap(cmd, cwd, path: str | None, oracle: bool) -> bool:
    """THE one place the POSIX cap kind is decided (RELPREP2 A1, release rehearsal A1): RLIMIT_AS only for a
    CPython ORACLE, decided from what the CHILD executes (its resolved realpath), never from the caller's
    `oracle=` flag alone. `oracle=True` is also how callers label a spawn whose child is `node` or `pyths run`
    (-> node), e.g. the regex harnesses; under RLIMIT_AS those V8/wasm hosts cannot reserve their WASM guard
    regions (`RangeError: WebAssembly.Memory(): could not allocate memory`). Every non-CPython child, and every
    non-oracle spawn, gets RLIMIT_DATA. The identity log (`_log_spawn`) keeps the caller's role unchanged."""
    if not oracle or not cmd:
        return False
    ident = exe_identity(cmd[0], cwd=cwd, path=path)
    if ident is None:
        return False
    return _CPYTHON_EXE.fullmatch(os.path.basename(ident[0])) is not None


def _missing_exe(exe: str, path: str | None) -> OSError:
    """The exception Popen itself raises for an unrunnable `exe`: PermissionError when the file
    exists but is not executable, FileNotFoundError when it does not exist."""
    cands = [exe] if os.path.dirname(exe) else [
        os.path.join(d, exe) for d in (path or os.defpath).split(os.pathsep) if d]
    if any(os.path.isfile(c) for c in cands):
        return PermissionError(13, "Permission denied", exe)
    return FileNotFoundError(2, "No such file or directory", exe)


# ---- subject-spawn identity (#561) -------------------------------------------------------------
# harness.emit refuses unless ONLY its bound private copy of the compiler ever ran (r1-codex B1). The log
# used to admit a spawn as a SUBJECT spawn only when cmd[0]'s basename was `pyths`/`pyths.exe`, so the same
# compiler bytes under any other name (cargo's `target/release/deps/pyths-<hash>`, a renamed copy) never
# entered it and the guard could not see them. Every spawn is now identified by WHAT it executes: the
# resolved executable's (normcase(realpath), sha256), and classified by that identity, never by its name:
#   oracle   run_capped(oracle=True): the CPython oracle, whose identity every program process attests
#            (run_oracle) and the harness re-probes;
#   tool     an allow-listed helper the harness runs (node, git), matched by IDENTITY: the spawn's
#            (realpath, sha256) must equal what that tool's bare name resolves to on the spawn's own PATH
#            (g1r2, Codex r1 B2: a stale compiler with other bytes merely NAMED `node` is not a tool);
#   subject  everything else, PLUS every oracle/tool spawn whose BYTES equal a subject spawn's or the
#            identity a caller asks about (a same-bytes compiler named `node` is a subject spawn).
# So a spawn is accepted as THE subject only when its identity equals the bound compiler's: any other
# non-oracle, non-tool identity (a stale compiler under any name, `node` included) is a subject spawn that
# is not the bound one, and harness.emit's guard refuses it -- an error, never a tool.
# The resolution is the one the spawn itself uses (PATH via shutil.which; a relative path with a directory
# part against `cwd` on POSIX). Windows CreateProcess also searches the parent's directory before PATH; the
# harness only spawns absolute subject paths, so that difference cannot pick another file there.
_TOOL_STEMS = frozenset({"node", "git"})
_subj_lock = threading.Lock()
_spawn_ids: dict[tuple[str, str], set[str]] = {}  # (normcase realpath, sha256) -> {roles it was spawned as}
_sha_cache: dict[tuple, str] = {}


def _sha256_file(path: str) -> str:
    """sha256 of the file's bytes, cached on (path, size, mtime_ns, inode, device): replacing the file (a new
    inode or mtime) is a new identity; the cache only spares re-hashing the same node binary every spawn."""
    import hashlib
    st = os.stat(path)
    key = (path, st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev)
    with _subj_lock:
        hit = _sha_cache.get(key)
    if hit:
        return hit
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    with _subj_lock:
        _sha_cache[key] = h.hexdigest()
    return h.hexdigest()


def exe_identity(exe, cwd=None, path: str | None = None) -> tuple[str, str] | None:
    """(normcase(realpath), sha256) of the file `exe` resolves to, as a spawn of it would resolve it; None
    when it resolves to no readable file (the spawn itself then fails, so nothing executed)."""
    exe = str(exe)
    if os.path.dirname(exe):
        if cwd is not None and not os.path.isabs(exe) and sys.platform != "win32":
            exe = os.path.join(str(cwd), exe)
        found = exe if os.path.isfile(exe) else shutil.which(exe, path=path)
    else:
        found = shutil.which(exe, path=path)
    if not found:
        return None
    real = os.path.realpath(found)
    try:
        return os.path.normcase(real), _sha256_file(real)
    except OSError:
        return None


def _tool_identities(path: str | None) -> set[tuple[str, str]]:
    """The identities the allow-listed tools' bare names resolve to on `path` (the spawn's own PATH): the
    ONLY identities that are tools. The name of what a spawn executes is never consulted."""
    return {i for t in _TOOL_STEMS if (i := exe_identity(t, path=path)) is not None}


def _role(ident: tuple[str, str], oracle: bool, path: str | None = None) -> str:
    if oracle:
        return "oracle"
    return "tool" if ident in _tool_identities(path) else "subject"


def _log_spawn(cmd, cwd, env, oracle: bool) -> None:
    if not cmd:
        return
    path = (env or os.environ).get("PATH")
    ident = exe_identity(cmd[0], cwd=cwd, path=path)
    if ident is None:
        return
    role = _role(ident, oracle, path)
    with _subj_lock:
        _spawn_ids.setdefault(ident, set()).add(role)


def subject_identities(bound: tuple[str, str] | None = None) -> list[tuple[str, str]]:
    """Every distinct (normcase realpath, sha256) this process ran as a SUBJECT (see the classification
    above). `bound` (the caller's own subject identity) also pulls in any oracle/tool spawn carrying the
    bound bytes. harness.emit refuses unless this is exactly [bound]."""
    with _subj_lock:
        ids = {k: set(v) for k, v in _spawn_ids.items()}
    subj = {k for k, roles in ids.items() if "subject" in roles}
    shas = {h for _, h in subj} | ({bound[1]} if bound else set())
    subj |= {k for k in ids if k[1] in shas}
    return sorted(subj)


def subject_spawns() -> list[str]:
    """The realpaths of subject_identities() (one per identity; a path whose bytes changed between spawns
    appears once per identity)."""
    return [p for p, _ in subject_identities()]


def run_capped(cmd, cwd=None, env=None, timeout=90, limit: int | None = None,
               oracle: bool = False, out_limit: int | None = None):
    """Run `cmd` under the memory cap, the output budget and the timeout; return
    (rc, stdout, stderr) (see module doc)."""
    limit = MEM_LIMIT if limit is None else limit
    out_limit = OUT_LIMIT if out_limit is None else out_limit
    _log_spawn(cmd, cwd, env, oracle)  # #561: every spawn, by the identity of what it executes
    if sys.platform == "win32":
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, creationflags=_CREATE_SUSPENDED)
        try:
            job, port, hit, done, t = _cap_windows(proc, limit)
        except Exception:
            proc.kill()
            proc.communicate()
            raise
        try:
            rc, co, ce, timed_out, overflowed = _collect(
                proc, timeout, out_limit, lambda: _k32.TerminateJobObject(job, 1))
        finally:
            done.set()
            t.join(timeout=2)
            _drain(port, hit)
            _k32.CloseHandle(job)  # KILL_ON_JOB_CLOSE: nothing in the job survives this
            _k32.CloseHandle(port)
        return _result(rc, co, ce, timed_out, overflowed, hit.is_set(), limit, out_limit)
    import signal
    # the trampoline would report a missing executable as its own exit; keep Popen's contract
    if shutil.which(str(cmd[0]), path=(env or os.environ).get("PATH")) is None:
        raise _missing_exe(str(cmd[0]), (env or os.environ).get("PATH"))
    as_cap = _address_space_cap(cmd, cwd, (env or os.environ).get("PATH"), oracle)
    proc = subprocess.Popen(_posix_argv(cmd, limit, as_cap), cwd=cwd, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)

    def kill():
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    rc, co, ce, timed_out, overflowed = _collect(proc, timeout, out_limit, kill)
    r = _result(rc, co, ce, timed_out, overflowed, False, limit, out_limit)
    if rc != 0 and not (timed_out or overflowed or co.over or ce.over):
        # no sentinel fired: is it the rlimit's allocation failure?
        e = r[2]
        last = (e.strip().splitlines() or [""])[-1]
        if (last.startswith("MemoryError") or "heap out of memory" in e
                or "process out of memory" in e  # V8 mmap failure (Fatal/Zone ... process out of memory)
                or "Cannot allocate memory" in e):
            return RESOURCE_RC, r[1], "RESOURCE_LIMIT (posix signature)\n" + e
    return r


# ---- oracle identity ATTESTATION (evidence spec r1-codex B2) ----------------------------------
# A probe before and after the run pins a PATHNAME; the interpreter behind it can change in
# between. So every oracle PROGRAM process attests its own identity: `run_oracle` puts a private
# directory holding ONLY `sitecustomize.py` (_HOOK) first on PYTHONPATH. `site` imports it before
# the program runs (no frame on the program's stack, no stdout/stderr byte); it writes
# (implementation, version_info, realpath(sys.executable), sys.version) to a per-spawn file, then
# erases every trace of itself — the two env vars, the PYTHONPATH entry (restored to the caller's
# value), its sys.path / path_importer_cache entries — and imports the interpreter's OWN
# sitecustomize, if any. With none, that import raises ImportError(name='sitecustomize'), which
# `site` ignores and importlib answers by removing the module from sys.modules: exactly the state
# of a run without the hook. The harness compares every attestation with the pinned identity
# (harness.attestation_problems); the program's output is untouched (SPOT: test_v_*).
ATTEST_FILE_ENV = "PYTHS_ORACLE_ATTEST_FILE"
ATTEST_PP_ENV = "PYTHS_ORACLE_ATTEST_PP"
_HOOK = '''\
# conformance-harness oracle attestation hook (tests/conformance/spawn.py, run_oracle)
import os, sys
_me = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
_out = os.environ.pop("PYTHS_ORACLE_ATTEST_FILE", None)
if "PYTHS_ORACLE_ATTEST_PP" in os.environ:
    os.environ["PYTHONPATH"] = os.environ.pop("PYTHS_ORACLE_ATTEST_PP")
else:
    os.environ.pop("PYTHONPATH", None)
for _p in [p for p in sys.path if os.path.normcase(os.path.abspath(p)) == _me]:
    sys.path.remove(_p)
    sys.path_importer_cache.pop(_p, None)
if _out:
    with open(_out + ".tmp", "w", encoding="utf-8") as _f:
        _f.write(repr((sys.implementation.name, tuple(sys.version_info),
                       os.path.realpath(sys.executable), sys.version)))
    os.replace(_out + ".tmp", _out)
del sys.modules["sitecustomize"]
import sitecustomize  # the interpreter's own; none -> ImportError(name='sitecustomize'), ignored by site
'''
_att_lock = threading.Lock()
_att: dict = {"dir": None, "seq": 0, "log": []}
_att_tls = threading.local()


def enable_attestation(directory: str) -> None:
    """Arm `run_oracle`: `directory` must be a fresh, private (owner-only) directory; the hook is
    written to it. Called once, by harness.pin_oracle."""
    with open(os.path.join(directory, "sitecustomize.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write(_HOOK)
    os.makedirs(os.path.join(directory, "att"), mode=0o700, exist_ok=True)
    with _att_lock:
        _att.update(dir=directory, seq=0, log=[])


def disable_attestation() -> None:
    with _att_lock:
        _att.update(dir=None, seq=0, log=[])


def attestation_log() -> list:
    """Every oracle program spawn since `enable_attestation`: (argv0, attestation-or-None)."""
    with _att_lock:
        return list(_att["log"])


def take_attestation():
    """The attestation of this THREAD's last `run_oracle` spawn (then cleared): a tuple, None (the
    process started but attested nothing), or the string 'unarmed' / 'nospawn'."""
    v = getattr(_att_tls, "last", "unarmed")
    _att_tls.last = "unarmed"
    return v


def _oracle_env(e: dict, d: str, out: str) -> dict:
    """The environment of one attested oracle program process: the caller's `e` with the hook
    directory `d` FIRST on PYTHONPATH and the two hook variables set. The hook restores the caller's
    PYTHONPATH exactly (ATTEST_PP_ENV) or removes it (unset).

    r1-opus SF1: only a NON-EMPTY caller PYTHONPATH is chained. CPython ignores an empty PYTHONPATH,
    but `d + os.pathsep + ""` has an empty trailing component, which getpath turns into the process
    cwd on sys.path -- a program-visible change the hook cannot undo (an autotester testlet run from
    the repo root could then import `tools`, `tests`, ... where plain CPython cannot). So an empty
    one is replaced by `d` alone and restored to "" by the hook (SPOT: test_v_*_empty_pythonpath*)."""
    e.pop(ATTEST_PP_ENV, None)
    pp = e.get("PYTHONPATH")
    if pp:
        e[ATTEST_PP_ENV] = pp
        e["PYTHONPATH"] = d + os.pathsep + pp
    elif pp is not None:  # set but empty
        e[ATTEST_PP_ENV] = ""
        e["PYTHONPATH"] = d
    else:
        e["PYTHONPATH"] = d
    e[ATTEST_FILE_ENV] = out
    return e


def run_oracle(cmd, cwd=None, env=None, timeout=90):
    """The ONE spawner of an oracle PROGRAM process (both scorers route through it; the identity
    probe does not — it is itself an attestation). Same contract as run_capped(oracle=True)."""
    with _att_lock:
        d = _att["dir"]
        _att["seq"] += 1
        seq = _att["seq"]
    if d is None:
        _att_tls.last = "unarmed"
        return run_capped(cmd, cwd=cwd, env=env, timeout=timeout, oracle=True)
    out = os.path.join(d, "att", f"{os.getpid()}-{seq}.txt")
    e = _oracle_env(dict(os.environ if env is None else env), d, out)
    _att_tls.last = "nospawn"
    r = run_capped(cmd, cwd=cwd, env=e, timeout=timeout, oracle=True)  # OSError: no process
    got = None
    try:
        with open(out, encoding="utf-8") as f:
            import ast
            got = ast.literal_eval(f.read())
        os.remove(out)
    except (OSError, ValueError, SyntaxError):
        got = None
    _att_tls.last = got
    with _att_lock:
        _att["log"].append((str(cmd[0]), got))
    return r
