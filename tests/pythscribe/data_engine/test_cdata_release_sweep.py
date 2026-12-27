"""The generated release-path sweep of the Arrow C-data producer (`cdata_release_sweep.py`), and its paired planted
faults: each fault is a copy of `pythscribe/data/_cdata.py` with one property of the release paths broken, and the
same sweep must go RED on it (a sweep that stays green on a broken producer proves nothing)."""
from __future__ import annotations

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cdata_release_sweep as SW  # noqa: E402

CDATA = os.path.join(SW.REPO, "pythscribe", "data", "_cdata.py")

# (name, the sweep kinds that judge the property, [(old, new) replacements on the producer's source])
# Round 1's ownership of the callbacks: each execution of the module builds its own code, bound to the module namespace,
# and pins it (the per-interpreter copy bypassed).
PER_EXECUTION_PINNED_CODE = [
    ("    found = sys.__dict__.get(_PRODUCER_KEY)\n", "    found = None\n"),
    ("    won = sys.__dict__.setdefault(_PRODUCER_KEY, made)", "    won = sys.__dict__[_PRODUCER_KEY] = made"),
    ('    build = types.FunctionType(_abi_code.__code__, {"__builtins__": builtins.__dict__}, "_abi_code")\n',
     "    build = _abi_code\n"),
]

PLANTED_FAULTS = [
    ("release_takes_a_plain_lock", ["gc_at_line"], [
        ("        null = proto()\n", "        null = proto()\n        lock = C._PLANTED_LOCK\n"),
        ("            s.release = null\n            drop(k, None)\n",
         "            with lock:\n                s.release = null\n                drop(k, None)\n"),
        ("            _LIVE[schema.private_data] = (fmt, nm)\n",
         "            with C._PLANTED_LOCK:\n                _LIVE[schema.private_data] = (fmt, nm)\n"),
        ("_ABI = _producer()\n", "import threading\nC._PLANTED_LOCK = threading.Lock()\n_ABI = _producer()\n"),
    ]),
    ("release_not_marked", ["drop", "fault_at_line", "consume"], [
        ("            s.release = null\n", "            pass\n"),
    ]),
    ("registered_before_the_buffer_copies", ["fault_at_line"], [
        ("        cbufs = [C.create_string_buffer(b, len(b))",
         "        _LIVE[-1] = (fmt, nm)\n        cbufs = [C.create_string_buffer(b, len(b))"),
        ("        sc = ac = None\n        try:\n",
         "        sc = ac = None\n        _LIVE.pop(-1, None)\n        try:\n"),
    ]),
    ("failed_export_not_undone", ["fault_at_line"], [
        ("            _release(arr)\n            _CAPSULE_STRUCTS.pop(sa, None)\n", "            _CAPSULE_STRUCTS.pop(sa, None)\n"),
    ]),
    ("failed_export_leaves_a_dangling_capsule", ["fault_at_line"], [
        ("            sc = ac = None  # a capsule already made", "            pass  # a capsule already made"),
    ]),
    ("destructor_keeps_the_struct_registered", ["fault_at_line"], [
        ("            drop(ptr, None)\n", "            pass\n"),
    ]),
    ("code_not_pinned", ["shutdown"], [
        ('        C.PYFUNCTYPE(None, C.py_object)(("Py_IncRef", C.pythonapi))(made)\n', "        pass\n"),
    ]),
    ("destructor_reads_module_globals", ["shutdown"], [
        ('    build = types.FunctionType(_abi_code.__code__, {"__builtins__": builtins.__dict__}, "_abi_code")\n',
         "    build = _abi_code\n"),
        ("            ptr = ptr_of(cap, name)\n", "            ptr = _capsule_ptr_raw(cap, name)\n"),
    ]),
    ("code_per_execution", ["generations"], PER_EXECUTION_PINNED_CODE[:2]),
    ("round1_pinning_restored_reload", ["generations"], PER_EXECUTION_PINNED_CODE),
    ("round1_pinning_restored_shutdown", ["shutdown"], PER_EXECUTION_PINNED_CODE),
    # the process does not complete: it dies at interpreter teardown after every row passed (rc 3)
    ("process_dies_at_teardown", ["drop"], [
        ("_ABI = _producer()\n", "import atexit, os\natexit.register(os._exit, 3)\n_ABI = _producer()\n"),
    ]),
    # ... or it hangs there (the child's watchdog ends it: a HANG, not a pass)
    ("process_hangs_at_teardown", ["drop"], [
        ("_ABI = _producer()\n", "import atexit, threading\natexit.register(threading.Event().wait)\n_ABI = _producer()\n"),
    ]),
    ("capsule_name_owned_by_the_execution", ["generations"], [
        ('_SCHEMA_NAME, _ARRAY_NAME = _ABI["schema_name"], _ABI["array_name"]\n',
         '_SCHEMA_NAME, _ARRAY_NAME = b"arrow_schema", b"arrow_array"\n'),
    ]),
]


def planted(tmp_path, name):
    _n, _kinds, reps = next(f for f in PLANTED_FAULTS if f[0] == name)
    with open(CDATA, encoding="utf-8") as f:  # universal newlines: the replacements are written with "\n"
        src = f.read()
    for old, new in reps:
        assert src.count(old) == 1, f"planted fault {name}: anchor {old!r} not found exactly once"
        src = src.replace(old, new)
    out = tmp_path / f"_cdata_{name}.py"
    out.write_text(src, encoding="utf-8")
    return str(out)


def test_cdata_release_sweep_all_paths_green():
    res = SW.run(SW.REPO, None)
    bad = {k: v for k, v in res["rows"].items() if v not in ("ok", "SKIP")}
    assert res["total"] > 400 and all(g["rows"] for g in res["generators"].values()), res["generators"]
    assert not bad, bad


def test_cdata_release_sweep_without_optional_consumers_skips_them():
    """The injection the controls below rely on: with it, every pyarrow / polars row is SKIP and the others still run."""
    res = SW.run(SW.REPO, None, ["consume"], optional=False)
    opt = {k: v for k, v in res["rows"].items() if k.split(":")[1] in SW.OPTIONAL_CONSUMERS}
    rest = {k: v for k, v in res["rows"].items() if k not in opt}
    assert opt and set(opt.values()) == {"SKIP"} and rest and set(rest.values()) == {"ok"}, res["generators"]


# every control must go RED whether or not the host has the optional consumers (the release host's `py -3.14` has no
# pyarrow wheel): "without" is injected in the children, so both arms run everywhere
@pytest.mark.parametrize("optional", ["with_optional_consumers", "without_optional_consumers"])
@pytest.mark.parametrize("name", [f[0] for f in PLANTED_FAULTS])
def test_cdata_release_sweep_planted_fault_goes_red(tmp_path, name, optional, record_property):
    record_property("control_required", "RED")
    kinds = next(f[1] for f in PLANTED_FAULTS if f[0] == name)
    res = SW.run(SW.REPO, planted(tmp_path, name), kinds, stop_on_bad=True, optional=optional.startswith("with_"))
    bad = {k: v for k, v in res["rows"].items() if v not in ("ok", "SKIP")}
    record_property("control_observed", "RED" if bad else "GREEN")
    assert bad, f"planted fault {name} stayed green on {kinds} ({optional}): {res['generators']}"



# The sweep's own detection, each with a planted fault in the SWEEP (a copy of `cdata_release_sweep.py`, run on the
# unmodified producer): (name, kinds, [(old, new)], the verdict text a RED row must carry, the CPython versions on which
# it must go RED; elsewhere it must stay green, by CPython's own semantics, stated in the name's comment).
SWEEP_FAULTS = [
    # an observation that keeps the exception (hence its traceback's frames and their capsules) alive
    ("observer_keeps_the_exception", ["fault_at_line"], [
        ("            exc = weakref.ref(e)\n",
         "            exc = weakref.ref(e)\n            sys.__dict__.setdefault('_sweep_kept', []).append(e)\n")],
     "the observation kept the exception alive", (0, 0)),
    # round 2's observer: reads `f_locals` of the frame handling the exception. CPython <= 3.12 caches the snapshot on
    # that frame (`_PyFrame_GetLocals`); 3.13+ returns an uncached proxy (PEP 667), so it is RED only below 3.13
    ("observer_reads_running_frames", ["fault_at_line"], [
        ("            if id(tb.tb_frame) not in running:\n", "            if True:\n")],
     "the observation kept the exception alive", (0, 0), (3, 13)),
    # children spawned without CPython's debug memory hooks: each refuses to run
    ("children_without_debug_memory_hooks", ["generations"], [
        ("    env = os.environ | dict(PYTHONMALLOC=DEBUG_MALLOC)\n",
         "    env = {k: v for k, v in os.environ.items() if k != 'PYTHONMALLOC'}\n")],
     "debug memory hooks inactive", (0, 0)),
]


def planted_sweep(tmp_path, name):
    """A copy of the sweep module with one detection property broken, importable on its own (its children import it)."""
    import importlib.util
    reps = next(f[2] for f in SWEEP_FAULTS if f[0] == name)
    with open(os.path.join(HERE, "cdata_release_sweep.py"), encoding="utf-8") as f:
        src = f.read()
    for old, new in reps + [('REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))\n', f"REPO = {SW.REPO!r}\n")]:
        assert src.count(old) == 1, f"planted sweep fault {name}: anchor {old!r} not found exactly once"
        src = src.replace(old, new)
    d = tmp_path / f"sweep_{name}"
    d.mkdir()
    (d / "cdata_release_sweep.py").write_text(src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(f"cdata_release_sweep_{name}", d / "cdata_release_sweep.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("name", [f[0] for f in SWEEP_FAULTS])
def test_cdata_release_sweep_detection_fault_goes_red(tmp_path, name, record_property):
    _n, kinds, _reps, verdict, red_from, *red_below = next(f for f in SWEEP_FAULTS if f[0] == name)
    must_be_red = red_from <= sys.version_info[:2] < (red_below[0] if red_below else (99, 0))
    record_property("control_required", "RED" if must_be_red else "GREEN")
    res = planted_sweep(tmp_path, name).run(SW.REPO, None, kinds, stop_on_bad=must_be_red)
    bad = {k: v for k, v in res["rows"].items() if v not in ("ok", "SKIP")}
    record_property("control_observed", "RED" if (any(verdict in v for v in bad.values()) if must_be_red else bad)
                    else "GREEN")
    if must_be_red:
        assert any(verdict in v for v in bad.values()), f"sweep fault {name} not RED with {verdict!r}: {bad or res['generators']}"
    else:
        assert not bad, f"sweep fault {name} on {sys.version_info[:2]}: CPython frees the exception here, yet {bad}"

# ------------------------------------------------------------------------------------------------ platform neutrality
# The release host is Windows. Extension modules of CPython v3.14.7's Windows build: the built-ins of `PC/config.c`
# and the `ExtensionModules` / `ExternalModules` of `PCbuild/pcbuild.proj` (plus `_socket`, built in both SSL arms),
# and the core modules every interpreter has built in (`builtins`, `sys`, `marshal`, `_warnings`).
WINDOWS_EXTENSIONS = frozenset("""
_abc _ast _bisect _blake2 _codecs _codecs_cn _codecs_hk _codecs_iso2022 _codecs_jp _codecs_kr _codecs_tw _collections
_contextvars _csv _datetime _functools _heapq _hmac _imp _interpchannels _interpqueues _interpreters _io _json _locale
_lsprof _md5 _multibytecodec _opcode _operator _pickle _random _sha1 _sha2 _sha3 _signal _sre _stat _statistics
_string _struct _suggestions _symtable _sysconfig _thread _tokenize _tracemalloc _types _typing _weakref _winapi array
atexit binascii cmath errno faulthandler gc itertools math mmap msvcrt nt time winreg xxsubtype zlib
_asyncio _decimal _elementtree _multiprocessing _overlapped pyexpat _queue _remote_debugging select unicodedata
winsound _uuid _wmi _zoneinfo _ctypes _bz2 _lzma _sqlite3 _zstd _socket _ssl _hashlib _tkinter
builtins sys marshal _warnings
""".split())
SWEEP_FILES = ("cdata_release_sweep.py", "test_cdata_release_sweep.py")

# A child that imports the given test modules while OUR files may not import an extension module that CPython's Windows
# build lacks. Two arms, one per way such a module can be absent, and the child reports which one it is on:
#   simulated  (POSIX)   the module exists here; a finder refuses it to OUR files only (the stdlib's own platform
#                        switches, e.g. `os` -> `posix`, are left alone: on Windows they take their own arm);
#   native     (Windows) no finder has the module, for any importer: `_find_and_load_unlocked`'s
#                        `ModuleNotFoundError("No module named ...", name=...)`. On POSIX this arm is INJECTED by
#                        `native_absent`: a finder that answers exactly that for every importer.
# The set of simulated modules is computed from this interpreter, never listed. The probe module (`resource`, the one
# POSIX-only module the sweep ever imported) tells the arm: blocked by the simulation, natively absent, or importable
# (a vacuous gate). `provide` injects an importable stub (the control of that last verdict).
_NEUTRAL_IMPORT = r"""
import importlib.abc, importlib.machinery, importlib.util, json, os, sys, types
cfg = json.loads(sys.argv[1])
win, ours, probe = set(cfg["win"]), cfg["ours"], cfg["probe"]
native_absent, provide = set(cfg["native_absent"]), set(cfg["provide"])
already = sorted(n for n in native_absent | provide if n in sys.modules)
if already:
    print("INJECTION IMPOSSIBLE already imported", *already)
    sys.exit(4)
class Native:  # CPython's own answer when no finder has the module, for every importer
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] in native_absent:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None
class Stub(importlib.abc.Loader):
    def find_spec(self, name, path=None, target=None):
        return importlib.machinery.ModuleSpec(name, self) if name in provide else None
    def create_module(self, spec):
        return types.ModuleType(spec.name)
    def exec_module(self, module):
        pass
for n in cfg["preload"]:  # loaded before the gate starts, as the interpreter's own startup may load one
    try:
        importlib.import_module(n)
    except ImportError:
        pass  # natively absent here (Windows)
sys.meta_path[:0] = [Stub(), Native()]  # a provided stub overrides an injected absence
built_in = set(sys.builtin_module_names) - native_absent  # natively absent: not compiled in either
def is_extension(name):
    if name in built_in:
        return True
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        return False
    return spec is not None and isinstance(spec.loader, importlib.machinery.ExtensionFileLoader)
posix_only = {n for n in sys.stdlib_module_names if n not in win and is_extension(n)}
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] not in posix_only:
            return None
        f = sys._getframe(1)
        while f is not None and f.f_code.co_filename.startswith("<frozen importlib"):
            f = f.f_back
        if f is not None and os.path.dirname(os.path.abspath(f.f_code.co_filename)) == ours:
            raise ModuleNotFoundError(f"{name} is not built on Windows", name=name)
        return None
sys.meta_path.insert(0, Block())
# an import already cached in sys.modules never reaches a finder: evict every simulated module, so an import of one by
# our files is refused even when the interpreter loaded it at startup (other importers re-import it normally)
for n in [n for n in sys.modules if n.partition(".")[0] in posix_only]:
    del sys.modules[n]
try:
    absent = importlib.util.find_spec(probe) is None
except ModuleNotFoundError:
    absent = True
print("ARM", "simulated" if probe in posix_only else "native" if absent else "importable")
sys.path.insert(0, ours)
try:
    for f in cfg["files"]:
        importlib.import_module(os.path.splitext(f)[0])
except ModuleNotFoundError as e:
    print("REFUSED", e.name)
    sys.exit(1)
print("IMPORTED", len(posix_only), " ".join(sorted(posix_only)))
"""
PROBE = "resource"
# the arms this host can run: its own, and on POSIX the Windows arm by injection
ARMS = ("host", "native_injected") if sys.platform != "win32" else ("host",)


def expected_arm(arm: str) -> str:
    """The arm a run must report, decided by the host and the injection, never read from the run."""
    return "native" if sys.platform == "win32" or arm == "native_injected" else "simulated"


def _import_neutral(directory: str, arm: str = "host", win=WINDOWS_EXTENSIONS, provide=(), preload=()) -> tuple[int, str]:
    sys.path.insert(0, os.path.join(SW.REPO, "tests", "conformance"))
    import spawn  # noqa: E402  (THE capped spawner)
    import json
    cfg = {"win": sorted(win), "ours": directory, "probe": PROBE, "files": list(SWEEP_FILES),
           "native_absent": [PROBE] if arm == "native_injected" else [], "provide": list(provide),
           "preload": list(preload)}
    rc, out, err = spawn.run_capped([sys.executable, "-c", _NEUTRAL_IMPORT, json.dumps(cfg)], cwd=directory, timeout=120)
    return rc, out + err


def neutral_verdict(rc: int, out: str, want_arm: str, want_refused: str | None = None) -> list:
    """What is wrong with one platform-gate run: the arm it ran on, and either a clean import that the gate made
    non-vacuous, or (a planted fault) a refusal of exactly `want_refused`, keyed on `ModuleNotFoundError.name`."""
    lines = out.splitlines()
    arm = next((ln.split()[1] for ln in lines if ln.startswith("ARM ")), None)
    refused = next((ln.split()[1] for ln in lines if ln.startswith("REFUSED ")), None)
    imported = next((ln.split()[1:] for ln in lines if ln.startswith("IMPORTED ")), None)
    bad = [] if arm == want_arm else [f"arm {arm}, expected {want_arm}"]
    if want_refused is not None:
        # the child prints REFUSED only on its failure path, right before exiting 1
        return bad + ([] if refused == want_refused else [f"rc {rc}, refused {refused}, expected {want_refused}"])
    # non-vacuity is the arm itself: "simulated" means the block refuses the probe to our files, "native" that no
    # importer can have it; "importable" (or no arm) never equals an expected arm
    return bad + ([] if rc == 0 and imported is not None else [f"rc {rc}, refused {refused}"])


def _spawns_only_through_the_capped_spawner(path: str) -> list:
    """Every module our sweep files import, minus what may start a process outside `spawn.run_capped`."""
    import ast
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    bad = []
    for node in ast.walk(tree):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
            [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        bad += [n for n in names if n.partition(".")[0] in ("subprocess", "multiprocessing", "pty")]
        if isinstance(node, ast.Attribute) and node.attr in ("fork", "forkpty", "execv", "execvp", "spawnv", "posix_spawn",
                                                            "system", "popen"):
            bad.append(node.attr)
    return bad


def _copy_sweep(tmp_path, name: str, edit=None) -> str:
    d = tmp_path / name
    d.mkdir()
    for f in SWEEP_FILES:
        with open(os.path.join(HERE, f), encoding="utf-8") as fh:
            src = fh.read()
        if edit and f == edit[0]:
            assert src.count(edit[1]) == 1, edit[1]
            src = src.replace(edit[1], edit[2])
        (d / f).write_text(src, encoding="utf-8")
    return str(d)


# the planted faults of the two properties: round 1's module-level `import resource`, and its `Popen(preexec_fn=...)`
PLATFORM_FAULTS = {
    "posix_only_import": ("cdata_release_sweep.py", "import argparse\n", "import argparse\nimport resource\n"),
    "posix_only_import_other": ("cdata_release_sweep.py", "import argparse\n", "import argparse\nimport grp\n"),
    "own_posix_spawn": ("cdata_release_sweep.py", "import argparse\n", "import argparse\nimport subprocess\n"),
}


@pytest.mark.parametrize("arm", ARMS)
def test_cdata_release_sweep_collects_without_posix_only_modules(tmp_path, arm):
    rc, out = _import_neutral(_copy_sweep(tmp_path, "head"), arm)
    assert neutral_verdict(rc, out, expected_arm(arm)) == [], out[-2000:]


def test_cdata_release_sweep_spawns_only_through_the_capped_spawner():
    assert {f: _spawns_only_through_the_capped_spawner(os.path.join(HERE, f)) for f in SWEEP_FILES} == \
        {f: [] for f in SWEEP_FILES}


@pytest.mark.parametrize("arm", ARMS)
def test_cdata_release_sweep_platform_faults_go_red(tmp_path, arm, record_property):
    record_property("control_required", "RED")
    # the second module is already imported when the gate starts (a cached import reaches no finder)
    for fault, module, preload in (("posix_only_import", PROBE, ()), ("posix_only_import_other", "grp", ("grp",))):
        rc, out = _import_neutral(_copy_sweep(tmp_path, fault, PLATFORM_FAULTS[fault]), arm, preload=preload)
        assert neutral_verdict(rc, out, expected_arm(arm), want_refused=module) == [], (fault, out[-2000:])
    d = _copy_sweep(tmp_path, "own_posix_spawn", PLATFORM_FAULTS["own_posix_spawn"])
    spawns = _spawns_only_through_the_capped_spawner(os.path.join(d, "cdata_release_sweep.py"))
    record_property("control_observed", "RED" if spawns == ["subprocess"] else "GREEN")
    assert spawns == ["subprocess"]


# the controls of the gate's own non-vacuity: a run in which `import resource` would SUCCEED for our files must fail the
# verdict, on every arm (a stub module provided) and, on POSIX, with a simulation that blocks nothing
VACUOUS = [("probe_importable", dict(win=WINDOWS_EXTENSIONS | set(sys.stdlib_module_names), provide=(PROBE,)))]
if sys.platform != "win32":  # on Windows the module is absent by nature: an empty simulation cannot make it importable
    VACUOUS.append(("simulation_blocks_nothing", dict(win=WINDOWS_EXTENSIONS | set(sys.stdlib_module_names))))


@pytest.mark.parametrize("name", [v[0] for v in VACUOUS])
@pytest.mark.parametrize("arm", ARMS)
def test_cdata_release_sweep_platform_gate_vacuity_goes_red(tmp_path, arm, name, record_property):
    record_property("control_required", "RED")
    kw = dict(next(v[1] for v in VACUOUS if v[0] == name))
    if arm == "native_injected" and "provide" not in kw:
        pytest.skip("the injected native arm makes the probe absent by itself; only a provided stub defeats it")
    rc, out = _import_neutral(_copy_sweep(tmp_path, "head"), arm, **kw)
    bad = neutral_verdict(rc, out, expected_arm(arm))
    record_property("control_observed", "RED" if bad != [] else "GREEN")
    assert bad != [], out[-2000:]
