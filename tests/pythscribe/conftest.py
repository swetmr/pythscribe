from __future__ import annotations

import contextlib
import importlib.util
import os
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DEMO_DIR = REPO / "examples" / "gradio-wasm"
DEMO_ARTIFACT_DIR = DEMO_DIR / "__pythscribe__" / "rms_gain"
sys.path.insert(0, str(Path(__file__).resolve().parent))
# tests/: _dev_tree, for the tests that read a file only the development tree has. The root comes with it, always:
# tests/ holds a directory called `pythscribe`, and in a process whose path has no other one (a test's child that runs
# outside the root; an editable install answers only after the path) that directory would be the package.
sys.path += [str(REPO), str(REPO / "tests")]

# THE pip suite's JIT cache root authority and its liveness guard (PYTHSCRIBE_CACHE; Windows MAX_PATH class):
# every test's root comes from `_jit_cache` (`new_jit_cache()` / the `jit_cache` fixture), never from tmp_path.
from _jit_cache import _jit_cache_authority, jit_cache, pytest_configure  # noqa: E402,F401

# C-12 (spec 25-09-26-lib-regex): the regex directory's collection-count authority, asserted from OUTSIDE it, so a
# conftest-level drop / ignore / skip of tests/pythscribe/regex goes RED (literal per-file counts in the module).
from _collection_guard import (  # noqa: E402,F401
    pytest_collection_finish, pytest_deselected, pytest_runtest_logreport)
from _collection_guard import pytest_sessionfinish as _c12_sessionfinish  # noqa: E402
from _collection_guard import pytest_sessionstart as _c12_sessionstart  # noqa: E402

# The suite reads node / pyths / child-Python output as text: it runs in Python's UTF-8 mode wherever the locale
# encoding is not UTF-8 (`_utf8_mode.py`; the entrypoints pass `-X utf8`). A top-level session started without it on
# such a host stops at its start, by name. A session a test starts itself (`PYTEST_CURRENT_TEST` is inherited from
# the parent test) is that test's subject and runs in the mode the test gives it.
import _utf8_mode  # noqa: E402


def utf8_session_problem(environ=None, utf8_mode=None, encoding=None) -> str | None:
    env = os.environ if environ is None else environ
    if "PYTEST_CURRENT_TEST" in env:
        return None
    return _utf8_mode.problem(utf8_mode, encoding)


def pytest_sessionstart(session) -> None:
    why = utf8_session_problem()
    if why is not None:
        raise pytest.UsageError(f"PIP-SUITE PRECONDITION: {why}")
    _c12_sessionstart(session)

# The PYTHSCRIBE_* / PYTHS_* env names: every family name not on `gate_env_allowlist.txt` (compared as the host
# compares names) is removed from the process environment here, before any test module is collected (so no copy of
# the environment, and no child process, can carry its value), and `os.environ` / its checked copies /
# `os.putenv` / a child's explicit environment (`subprocess`, `os.exec*`, `os.spawn*`, `os.posix_spawn*`) raise on
# one (`_gate_env.py`; controls in `test_gate_env_sink.py`).
import _gate_env  # noqa: E402

_gate_env.install()

# The package's text-mode child processes, checked at `subprocess.Popen` (`_spawn_text.py`; controls in
# `test_spawn_text.py`): every one goes through `pythscribe/_proc.py` with UTF-8.
import _spawn_text  # noqa: E402

_spawn_text.install()


def pytest_report_header(config):
    return f"gate-env: off-list PYTHSCRIBE_* / PYTHS_* names removed from the environment: {_gate_env.removed()}"


def _gate_env_session_guard(session) -> None:
    """An off-list name back in the process environment at session end (a write below every hook) is RED."""
    back = _gate_env.leaks()
    if not back:
        return
    tr = session.config.pluginmanager.get_plugin("terminalreporter")
    msg = f"GATE-ENV: RED, off-list names in the process environment at session end: {back}"
    if tr is not None:
        tr.write_line(msg, red=True)
    else:
        print(msg)
    if session.exitstatus == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def _spawn_text_session_guard(session) -> None:
    """A text-mode spawn of the package that `_spawn_text` refused during the session is RED at its end, also when
    the package caught the refusal."""
    bad = _spawn_text.violations()
    if not bad:
        return
    tr = session.config.pluginmanager.get_plugin("terminalreporter")
    msg = f"SPAWN-TEXT: RED, text-mode spawns of the package outside pythscribe/_proc.py: {sorted(set(bad))}"
    if tr is not None:
        tr.write_line(msg, red=True)
    else:
        print(msg)
    if session.exitstatus == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_sessionfinish(session, exitstatus) -> None:
    """C-12's session-end check, then the data engine floor leg's (asserted from OUTSIDE the leg's runner, so a
    skipped or emptied runner, or a child that ran fewer tests than the floor set, turns the session RED:
    `data_engine/floor_leg.py:session_guard`)."""
    _c12_sessionfinish(session, exitstatus)
    _gate_env_session_guard(session)
    _spawn_text_session_guard(session)
    sys.path.insert(0, str(Path(__file__).resolve().parent / "data_engine"))
    try:
        import floor_leg
    finally:
        sys.path.pop(0)
    floor_leg.session_guard(session)

# PYTHSCRIBE_REQUIRE_ORACLE=1: a missing prerequisite (node, playwright, the component, the
# demo artifact) is a FAILURE, not a skip. Without it (a developer's partial environment)
# the affected gates skip and say so. CI always sets it (review R1/B3: a suite that reports
# PASS with its oracle skipped must go RED). Its own negative control: test_gate_infra.py.
REQUIRE_ORACLE = os.environ.get("PYTHSCRIBE_REQUIRE_ORACLE", "").strip() not in ("", "0", "false", "no")
GATE_MISSING = "REQUIRED oracle prerequisite missing"


def gate(ok: bool, reason: str) -> None:
    if ok:
        return
    if REQUIRE_ORACLE:
        pytest.fail(f"{GATE_MISSING}: {reason}", pytrace=False)
    pytest.skip(reason)


def soft_perf(ok: bool, msg: str) -> None:
    """Speedup / latency / scaling numbers vary with the host CPU and load; the shipped wheels are
    byte-identical (reproducible build), so the CODE is identical and these numbers are NOT a correctness
    signal -- they must NEVER gate the release suite (user 2026-09-18; the recurring fanout/latency
    flakes). Record + WARN instead of asserting: a gross margin still surfaces in the warning, timing
    noise never turns the gate red. Keep the CORRECTNESS facts (results agree, sandbox contained,
    isomorphic, determinism, byte/size reductions) as hard asserts -- only the timing goes soft."""
    import warnings
    if not ok:
        warnings.warn(f"perf(non-blocking): {msg}", stacklevel=2)


def gate_import(modname: str):
    try:
        return importlib.import_module(modname)
    except ImportError as e:
        gate(False, f"{modname} not importable ({e})")
        raise  # unreachable


def gradio_serializer():
    """The JSON module Gradio itself serializes component values with: the one `ORJSONResponse._render` calls in
    `gradio.routes` (orjson in earlier 6.x releases, its fork meteorjson since). Taken from Gradio, never assumed by
    name, so the wire tests exercise exactly what Gradio puts on the wire; absent -> a gate failure, never a skip."""
    from _gradio_serializer import serializer_of

    mod = serializer_of(gate_import("gradio.routes"))
    gate(mod is not None, "cannot resolve the serializer gradio.routes.ORJSONResponse calls")
    return mod


def faults_pyths_candidates(environ=None, repo: Path = REPO) -> list[Path]:
    """Where the test-faults `pyths` is looked for, in order: `PYTHSCRIBE_PYTHS_TEST_FAULTS`, then
    `target/test-faults/release/pyths` with and without `.exe` (the gate scripts export the variable; a local build
    has the file)."""
    env = os.environ if environ is None else environ
    out = [Path(env["PYTHSCRIBE_PYTHS_TEST_FAULTS"])] if env.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") else []
    base = repo / "target" / "test-faults" / "release"
    return out + [base / "pyths", base / "pyths.exe"]


def faults_pyths(environ=None, repo: Path = REPO) -> Path:
    """THE resolver of the test-faults `pyths` (the oracle of the compiler-side RED controls): the first candidate
    that is a file. Gated, so a missing build skips (or fails under PYTHSCRIBE_REQUIRE_ORACLE)."""
    cands = faults_pyths_candidates(environ, repo)
    found = next((p for p in cands if p.is_file()), None)
    gate(found is not None, f"the test-faults pyths is the oracle of the compiler-side RED controls: {cands}")
    return found  # type: ignore[return-value]


def oracle_314() -> list[str]:
    """THE CPython 3.14 a test runs a program with, as an argv: PYTHS_ORACLE_PYTHON, else the platform's own name for it
    (`py -3.14` is the Windows launcher; no other system has it). Required, like every oracle."""
    sys.path.append(str(REPO / "tests" / "conformance"))
    try:
        from spawn import oracle_argv
    finally:
        sys.path.pop()
    argv = oracle_argv("py -3.14" if sys.platform == "win32" else "python3.14")
    exe = shutil.which(argv[0])
    gate(exe is not None, f"the CPython 3.14 oracle `{' '.join(argv)}` is required (PYTHS_ORACLE_PYTHON)")
    return [exe, *argv[1:]]


def gate_node() -> str:
    node = shutil.which("node")
    gate(bool(node), "node is required to run the compiled artifact")
    return node  # type: ignore[return-value]


def js_module_closure(entry: Path, root: Path = REPO) -> list[str]:
    """relfix r2: the repo-relative in-repo ES module closure of ``entry`` from THE derivation
    (tests/differential/rewire.mjs localModuleClosure: a whitelist that reads a form or refuses it by name)."""
    import json
    import subprocess
    rewire = (REPO / "tests" / "differential" / "rewire.mjs").as_uri()
    code = (f"import {{ localModuleClosure }} from {json.dumps(rewire)}; "
            f"console.log(JSON.stringify(localModuleClosure({json.dumps(str(entry))}, {json.dumps(str(root))})));")
    r = subprocess.run([gate_node(), "--input-type=module", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


def copy_js_closure(entry: Path, dest: Path, entry_text: str | None = None, root: Path = REPO) -> Path:
    """relfix r2 (Codex r1 SHOULD-FIX: single-module shim copies, e.g. test_gradio_callback_shim_err.py:121): copy
    ``entry``'s module closure into ``dest`` at its layout RELATIVE TO THE ENTRY'S DIRECTORY (the copy keeps the
    entry's own spelling, `./list_buffer.mjs`), optionally with the entry's text replaced (a mutant). A member outside
    the entry's directory cannot keep that layout: refused by name, never left out."""
    entry = Path(entry).resolve()
    for rel in js_module_closure(entry, root):
        src = (Path(root) / rel).resolve()
        assert src.is_relative_to(entry.parent), f"module closure member {rel} is outside {entry.parent}: this copy cannot carry it"
        dst = Path(dest) / src.relative_to(entry.parent)
        dst.parent.mkdir(parents=True, exist_ok=True)
        text = entry_text if (src == entry and entry_text is not None) else src.read_text(encoding="utf-8")
        dst.write_text(text, encoding="utf-8")
    return Path(dest) / entry.name


def copy_py_closure(entry: Path, dest: Path, *, isolated: bool = False, root: Path = REPO) -> Path:
    """relfix r2 (Codex r1 SHOULD-FIX: test_a4f_format.py:121 copied one executable module): copy ``entry``'s Python
    import closure (THE derivation, tests/differential/pyclosure.py: a whitelist that reads a form or refuses it by name)
    into ``dest`` at the layout relative to the entry's directory; a member outside it is refused by name."""
    pc = importlib.util.spec_from_file_location("_conftest_pyclosure", REPO / "tests" / "differential" / "pyclosure.py")
    mod = importlib.util.module_from_spec(pc)
    pc.loader.exec_module(mod)
    entry = Path(entry).resolve()
    root = Path(root).resolve()
    for rel in mod.closure(root, entry.relative_to(root).as_posix(), isolated=isolated):
        src = (root / rel).resolve()
        assert src.is_relative_to(entry.parent), f"import closure member {rel} is outside {entry.parent}: this copy cannot carry it"
        dst = Path(dest) / src.relative_to(entry.parent)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    return Path(dest) / entry.name


def import_module_from(path: Path, name: str | None = None):
    """Import a source file as a fresh module (each test module gets its own file so the
    static check reads real source, exactly as a user's app would)."""
    name = name or f"_pythscribe_t_{path.stem}_{abs(hash(str(path)))}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop(name, None)
    return mod


@pytest.fixture(autouse=True)
def _no_jit_by_default(monkeypatch):
    """Compile-on-first-call (`@wasm` with no pre-built artifact) is default-ON for users, but the
    rest of the suite pins the artifact/fallback machinery: with it on, a no-artifact ELIGIBLE
    kernel would compile to `server` on first call instead of taking the fallback path these tests
    assert. So the suite defaults it OFF; `test_compile_on_first_call.py` re-enables it to exercise
    the feature (and its paired negative controls)."""
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")


def fresh_digit_limit() -> int:
    """The int/str digit limit a FRESH interpreter starts with, from the startup sources in CPython's order
    (Python/initconfig.c `config_init_int_max_str_digits`): `-X int_max_str_digits=N`, else `PYTHONINTMAXSTRDIGITS`
    (unless the environment is ignored), else the compiled default `sys.int_info.default_max_str_digits`.
    NOT `sys.flags.int_max_str_digits`: `sys.set_int_max_str_digits` rewrites that flag too (Python/sysmodule.c)."""
    x = sys._xoptions.get("int_max_str_digits")
    if isinstance(x, str) and x.isdigit():
        return int(x)
    env = "" if sys.flags.ignore_environment else os.environ.get("PYTHONINTMAXSTRDIGITS", "")
    return int(env) if env.isdigit() else sys.int_info.default_max_str_digits


@contextlib.contextmanager
def default_digit_limit():
    """Run the body at `fresh_digit_limit()` and put back whatever the process held."""
    before = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(fresh_digit_limit())
    try:
        yield
    finally:
        sys.set_int_max_str_digits(before)


@pytest.fixture(autouse=True)
def _data_engine_default_digit_limit(request):
    """sweep18b A19: the data-engine tests compare against CPython at the digit limit a fresh interpreter has. In ONE
    pytest process the W1 helper `_w1_sweep.py` sets the limit to 0 at import (its oracle prints any int), and
    collection imports it before any test runs, so without this the e2 digit-limit tests saw 0 in a full-suite run.
    The E1 return-value tests (`test_e1*.py`) print the expected value in this process too (A95)."""
    path = Path(str(request.path))
    if "data_engine" not in path.parts and not path.name.startswith("test_e1"):
        yield
        return
    with default_digit_limit():
        yield


@pytest.fixture
def allow_fallback():
    """Opt-in (E3 r2 B3): this test's subject IS the engine's CPython fallback, so `_no_silent_engine_fallback`
    does not fail it."""
    return True


@pytest.fixture(autouse=True)
def _no_silent_engine_fallback(request):
    """E3 r2 B3 / r3 B4 (`_engine_fallback_guard.py`): a test during which `engine=wasm` silently ran the CPython
    oracle -- in this process or in a child process -- FAILS: its engine-vs-oracle comparison would be CPython vs
    CPython. Opt in with the `allow_fallback` fixture.

    Whole-suite mutation runs (r3 S1): `PYTHSCRIBE_TEST_FAULT=compile_always_refuses PYTHSCRIBE_TEST_FAULT_KEEP=1
    pytest tests/pythscribe/data_engine` keeps the fault through `engine_env` and into every engine child (the
    allow-list is `_engine_fallback_guard.SUITE_MUTATION_FAULTS`); the compile gates must go RED."""
    from _engine_fallback_guard import fallback_log

    with fallback_log() as log:
        yield
    why = log.verdict()
    if "allow_fallback" in request.fixturenames:
        return
    if why is not None:
        pytest.fail(why, pytrace=False)


@pytest.fixture
def import_source(tmp_path):
    """Write `source` to a temp .py file and import it. Returns the module (or raises)."""
    counter = {"n": 0}

    def _imp(source: str, stem: str = "mod"):
        counter["n"] += 1
        p = tmp_path / f"{stem}{counter['n']}.py"
        p.write_text(source, encoding="utf-8")
        return import_module_from(p)

    return _imp


def export_clean_source_tree(dst: Path) -> Path:
    """The TRACKED source tree exactly as on disk, exported to `dst` (#602) -- the ONE source a test builds an sdist
    (or a pure wheel) from. `git stash create` writes a commit object of the index + the working-tree edits of
    tracked files WITHOUT touching the tree, the index or the stash list (empty output = clean -> HEAD); `git
    archive` exports exactly its tracked paths. So no IGNORED or UNTRACKED dev artifact -- a staged
    `pythscribe/_bin/pyths.exe`, `build/`, `*.egg-info`, `target/` -- can reach the package under test, whatever the
    developer's checkout carries. (Untracked NEW source files are not exported: `git add` them first.)"""
    import subprocess

    made = subprocess.run(["git", "-C", str(REPO), "stash", "create"], capture_output=True, check=False, timeout=300)
    if made.returncode != 0:
        pytest.fail(f"git stash create failed: {made.stderr.decode(errors='replace')[-800:]}", pytrace=False)
    rev = made.stdout.decode().strip() or "HEAD"
    err = git_tree_at(rev, (), dst)
    if err is not None:
        pytest.fail(err, pytrace=False)
    return dst


def git_tree_at(ref: str, paths, dst: Path, repo: Path = REPO) -> str | None:
    """THE way a test unpacks a git tree (a commit's whole tree, or the `paths` of it) under `dst`: `git archive` run
    from an argument list -- no shell, so no shell grammar touches the ref or a path (`cmd.exe` takes `^` in
    `<rev>^1` as its escape character) -- and unpacked by `tarfile` with the "data" filter -- no external `tar`
    (on Windows, Git's GNU tar refuses a drive path and System32's bsdtar reads the tape device, not stdin). Returns
    None, or git's error text."""
    import subprocess
    import tarfile
    import tempfile

    dst.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile() as errf:
        proc = subprocess.Popen(["git", "-C", str(repo), "archive", "--format=tar", ref, *paths],
                                stdout=subprocess.PIPE, stderr=errf)
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|") as tf:
                tf.extractall(dst, filter="data")
        except tarfile.TarError as e:
            unpack = f"{type(e).__name__}: {e}"
        else:
            unpack = None
        finally:
            proc.stdout.close()
        rc = proc.wait(timeout=300)
        errf.seek(0)
        stderr = errf.read().decode(errors="replace").strip()
    if rc != 0:
        return f"git archive {ref} {' '.join(paths)} failed (rc {rc}): {stderr[-800:]}"
    if unpack is not None:
        return f"git archive {ref} {' '.join(paths)}: the archive did not unpack ({unpack})"
    return None


@pytest.fixture(scope="session")
def clean_source_tree(tmp_path_factory) -> Path:
    """Session-shared `export_clean_source_tree` (~155 MB, ~30 s on Windows; deleted at session end, pass or fail)."""
    root = tmp_path_factory.mktemp("clean-src")
    yield export_clean_source_tree(root / "tree")
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def demo_kernels():
    """The committed demo module (`examples/gradio-wasm/kernels.py`), imported for real."""
    return import_module_from(DEMO_DIR / "kernels.py", "kernels_demo_for_tests")


@pytest.fixture(scope="session")
def demo_artifact(demo_kernels):
    from pythscribe import binding_of

    b = binding_of(demo_kernels.rms_gain)
    gate(
        b.artifact is not None,
        f"demo artifact not usable (status={b.artifact_status}); run `python -m pythscribe.build examples/gradio-wasm/kernels.py`",
    )
    return b.artifact
