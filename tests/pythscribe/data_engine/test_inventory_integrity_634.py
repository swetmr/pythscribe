"""#634: what decides whether the compiler-recorded binding inventory is honoured, and every path that admits a kernel.

Three properties, each with its paired control (RED):

* The fault switch. A release install (no test-build marker) honours no test fault, whatever a program rebinds
  before it imports pythscribe: the marker is read with the C `stat` of the `posix` / `nt` module definition, never
  through `os` / `os.path`. Generated over every Python-level route to a file's presence a program can rebind. The
  control is a copy of the package whose marker read is the `os.path.isfile` route again: the same program then
  empties the inventory and the replaced binding is admitted. A copy that DOES carry the marker honours the fault
  (the lever the release rows show switched off is a live one).
* The record's integrity. The compiler's record carries the SHA-256 of all its other bytes; every deletion,
  substitution, duplication and reordering of one of its lines, with the source unchanged, is refused, and so is a
  tampered module in the engine's on-disk cache. The control compares no digest (`inventory_digest_unchecked`):
  the same edits then shrink the inventory, and the replaced binding is admitted.
* Every terminal path proves or refuses. Pickling (and `copy`) with no usable compiler and no compiled module is
  refused; a module that travelled (unpickled, no compiler) is proven against the namespaces it runs in. The control
  is the pre-fix deferral (`pickle_inventory_deferred`): the shadowed UDF then pickles.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import pickle
import shutil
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
MARKER = "_test_faults.marker"
EXP = 4.4816890703380645  # the interpreter's exp(1.5): what the lowered kernel computes


def _record(tmp_path: Path, src: str, target: list[str] | None = None) -> bytes:
    ps = tmp_path / "rec.ps"
    ps.write_text(src, encoding="utf-8", newline="\n")
    p = subprocess.run([str(release_pyths()), "compile", str(ps), "--target", "wasm", "--engine-bindings"],
                       capture_output=True)
    assert p.returncode == 0, p.stderr
    return p.stdout


def _refused(inv) -> bool:
    from pythscribe import _binding_proof as bp

    return inv[0][:1] == (bp.REFUSED,)


# ------------------------------------------------------------------------------------------------- the fault switch
KERNELS = textwrap.dedent('''
    import math


    def k(x: float) -> float:
        return math.exp(x)
''')

# Every Python-level route to "is the marker a file" a program can rebind before importing pythscribe (the functions
# of `os.path` / `genericpath` / `posixpath` / `ntpath` that answer it, `os.stat` / `os.lstat` / `os.access`, and
# `os.path` itself), one row each, plus all of them at once.
ROUTES = {
    "os.path.isfile": "import os.path; _r = os.path.isfile; os.path.isfile = lambda p, _r=_r: str(p).endswith(M) or _r(p)",
    "os.path.exists": "import os.path; _r = os.path.exists; os.path.exists = lambda p, _r=_r: str(p).endswith(M) or _r(p)",
    "genericpath.isfile": ("import genericpath; _r = genericpath.isfile\n"
                           "genericpath.isfile = lambda p, _r=_r: str(p).endswith(M) or _r(p)"),
    "posixpath.isfile": ("import posixpath; _r = posixpath.isfile\n"
                         "posixpath.isfile = lambda p, _r=_r: str(p).endswith(M) or _r(p)"),
    "ntpath.isfile": "import ntpath; _r = ntpath.isfile; ntpath.isfile = lambda p, _r=_r: str(p).endswith(M) or _r(p)",
    "os.stat": ("import os; _r = os.stat\n"
                "os.stat = lambda p, *a, _r=_r, **k: _r(__import__('sys').executable) if str(p).endswith(M) else _r(p, *a, **k)"),
    "os.lstat": ("import os; _r = os.lstat\n"
                 "os.lstat = lambda p, *a, _r=_r, **k: _r(__import__('sys').executable) if str(p).endswith(M) else _r(p, *a, **k)"),
    "os.access": "import os; _r = os.access; os.access = lambda p, m, _r=_r, **k: str(p).endswith(M) or _r(p, m, **k)",
    "os.path.join/dirname/abspath": ("import os.path; _j = os.path.join\n"
                                     "os.path.join = lambda *a, _j=_j: __import__('sys').executable if a[-1] == M else _j(*a)"),
    "os.path module": ("import os, types; _p = os.path; fake = types.ModuleType('posixpath'); fake.__dict__.update(_p.__dict__)\n"
                       "fake.isfile = lambda p: True; fake.exists = lambda p: True; os.path = fake\n"
                       "sys.modules['os.path'] = fake"),
    # the OS's C module object itself replaced (`posix`; on Windows the same C module is named `nt`, as `os.name`
    # says): a Python module whose `stat` lies, which has no C definition (the row id names the POSIX spelling)
    "sys.modules posix": ("import os, types; _n = os.name; _p = sys.modules[_n]; fake = types.ModuleType(_n)\n"
                          "fake.__dict__.update(_p.__dict__); _r = _p.stat\n"
                          "fake.stat = lambda p, *a, _r=_r, **k: _r(sys.executable) if str(p).endswith(M) else _r(p, *a, **k)\n"
                          "sys.modules[_n] = fake"),
}
ROUTES["all"] = "\n".join(ROUTES[r] for r in ROUTES if r not in ("os.path module", "sys.modules posix"))

DRIVER = textwrap.dedent('''
    import json, math, os, sys, warnings
    warnings.simplefilter("ignore")
    M = "_test_faults.marker"
    ROUTE
    os.environ["PYTHSCRIBE_TEST_FAULT"] = "lowered_name_dropped_math"
    sys.path[:0] = [sys.argv[1], sys.argv[2]]
    import pandas as pd
    import pythscribe
    from pythscribe import wasm
    from pythscribe import _binding_proof as bp
    from pythscribe.runtime import status
    from pythscribe.decorators import WasmEngineRefusal
    import kernels_634i as m
    out = {"package": os.path.dirname(pythscribe.__file__), "status_test_build": status._TEST_BUILD,
           "proof_test_build": bp.TEST_BUILD, "fault": bp._fault(), "status_fault": status._fault_env()}
    rec = open(sys.argv[3], "rb").read()
    out["inventory"] = bp.parse_inventory(rec, open(sys.argv[4], encoding="utf-8").read())
    math.exp = lambda x: 5.0
    try:
        out["strict"] = ["ok", pd.Series([1.5]).map(m.k, engine=wasm(fallback="raise")).tolist()]
    except WasmEngineRefusal as e:
        out["strict"] = ["refuse", str(e)[:300]]
    out["default"] = pd.Series([1.5]).map(m.k, engine=wasm).tolist()
    print(json.dumps(out))
''')

# the pre-fix route, planted into a COPY of the package by the control (the only edit; asserted to apply once)
_C_READ = ("        mode = tuple.__getitem__(stat(_ORIGIN[:cut + 1] + TEST_BUILD_MARKER), 0)\n"
           "        return type(mode) is int and (mode & 0o170000) == 0o100000\n")
_OS_PATH_READ = ("        import os.path as _op\n\n"
                 "        return _op.isfile(_ORIGIN[:cut + 1] + TEST_BUILD_MARKER)\n")


@pytest.fixture(scope="module")
def package_copies(tmp_path_factory):
    """Copies of THIS checkout's package: `release` (no marker), `control` (no marker, the marker read through
    `os.path.isfile`), `test` (the marker present)."""
    base = tmp_path_factory.mktemp("pkg634")
    out = {}
    for name in ("release", "control", "test"):
        dst = base / name / "pythscribe"
        shutil.copytree(ROOT / "pythscribe", dst, ignore=shutil.ignore_patterns("__pycache__", MARKER))
        assert not (dst / MARKER).exists()
        out[name] = dst.parent
    proof = out["control"] / "pythscribe" / "_binding_proof.py"
    text = proof.read_text(encoding="utf-8")
    out["control_planted"] = text.count(_C_READ) == 1  # (asserted by the control itself, not here)
    proof.write_text(text.replace(_C_READ, _OS_PATH_READ), encoding="utf-8")
    (out["test"] / "pythscribe" / MARKER).write_text("test build\n", encoding="utf-8")
    return out


def _marker_run(tmp_path, pkg: Path, route: str) -> dict:
    (tmp_path / "kernels_634i.py").write_text(KERNELS, encoding="utf-8")
    src = "def k(x: float) -> float:\n    return math.exp(x)\n"
    rec = tmp_path / "k.rec"
    rec.write_bytes(_record(tmp_path, src))
    (tmp_path / "k.src").write_text(src, encoding="utf-8", newline="\n")
    driver = DRIVER.replace("ROUTE\n", textwrap.indent(ROUTES[route], "") + "\n" if route else "")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p and not p.startswith(str(ROOT / "pythscribe")))
    p = subprocess.run([sys.executable, "-c", driver, str(pkg), str(tmp_path), str(rec), str(tmp_path / "k.src")],
                       capture_output=True, text=True, env=env, timeout=600, cwd=str(tmp_path))
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert Path(out["package"]).resolve() == (pkg / "pythscribe").resolve(), out  # the copy was imported
    return out


@pytest.mark.parametrize("route", list(ROUTES))
def test_a_release_install_honours_no_fault_whatever_the_program_rebinds(engine_env, allow_fallback, tmp_path,
                                                                        package_copies, route):
    r = _marker_run(tmp_path, package_copies["release"], route)
    assert r["status_test_build"] is False and r["proof_test_build"] is False, r
    assert r["fault"] == "" and r["status_fault"] is None, r
    assert [list(x) for x in r["inventory"]] == [["math"], ["exp"]], r  # the obligations stay
    assert r["strict"][0] == "refuse" and "math.exp" in r["strict"][1], r
    assert r["default"] == [5.0], r  # CPython's value: the program's binding


@pytest.mark.parametrize("route", ["os.path.isfile", "all"])
def test_control_the_os_path_marker_read_admits_the_replaced_binding(engine_env, allow_fallback, tmp_path,
                                                                     package_copies, route):
    """RED control: with the marker read through `os.path.isfile` (the pre-fix route) the same program turns the
    release copy into a test build, the fault drops `math`, and the kernel computes the interpreter's exp."""
    assert package_copies["control_planted"], "the control's planted edit no longer applies: update _C_READ"
    r = _marker_run(tmp_path, package_copies["control"], route)
    assert r["status_test_build"] is True and r["fault"] == "lowered_name_dropped_math", r
    assert [list(x) for x in r["inventory"]] == [[], []], r
    assert r["strict"] == ["ok", [EXP]], r


def test_a_test_build_still_honours_its_fault(engine_env, allow_fallback, tmp_path, package_copies):
    """The lever the release rows show off is live: the copy that carries the marker honours the same fault with no
    rebinding at all."""
    r = _marker_run(tmp_path, package_copies["test"], "")
    assert r["status_test_build"] is True and r["proof_test_build"] is True, r
    assert r["fault"] == "lowered_name_dropped_math", r
    assert [list(x) for x in r["inventory"]] == [[], []], r


def test_a_marker_that_is_not_a_regular_file_is_no_test_build(engine_env, allow_fallback, tmp_path, package_copies):
    """`S_ISREG`, as `os.path.isfile`: a DIRECTORY with the marker's name does not make a test build."""
    pkg = tmp_path / "dirmarker"
    shutil.copytree(package_copies["release"], pkg)
    (pkg / "pythscribe" / MARKER).mkdir()
    r = _marker_run(tmp_path, pkg, "")
    assert r["status_test_build"] is False and r["fault"] == "", r


def test_the_marker_name_is_one_constant():
    from pythscribe import _binding_proof as bp
    from pythscribe.runtime import status

    assert bp.TEST_BUILD_MARKER == status.TEST_BUILD_MARKER == MARKER
    assert status._TEST_BUILD is bp.TEST_BUILD


# ------------------------------------------------------------------------------------------- the record's integrity
SRC = textwrap.dedent('''\
    import math


    def k(s: str, x: float) -> float:
        n = len(s)
        for i in range(n):
            x = x + abs(float(i))
        return math.exp(x) + math.pi + round(x)
''')


def _edits(rec: bytes) -> dict:
    """Every same-source edit of one obligation line of the record (generated from the record itself): delete it,
    substitute another identifier at its canonical place, duplicate it, swap it with its neighbour."""
    head, sep, rest = rec.partition(b"\nsource ")
    lines = head.split(b"\n")
    ob = [i for i, ln in enumerate(lines) if ln.startswith((b"global ", b"math "))]
    out = {}
    for i in ob:
        name = lines[i].decode()
        out[f"delete {name}"] = lines[:i] + lines[i + 1:]
        kind, _, v = lines[i].partition(b" ")
        sub = v + b"_"  # canonical order is kept when the next line does not start with it
        cand = lines[:i] + [kind + b" " + sub] + lines[i + 1:]
        block = [x for x in cand if x.startswith(kind + b" ")]
        if block == sorted(set(block)):
            out[f"substitute {name}"] = cand
        out[f"duplicate {name}"] = lines[:i + 1] + lines[i:]
        if i + 1 in ob:
            out[f"swap {name}"] = lines[:i] + [lines[i + 1], lines[i]] + lines[i + 2:]
    return {k: b"\n".join(v) + sep + rest for k, v in out.items()}


def test_every_same_source_edit_of_the_record_is_refused(engine_env, tmp_path):
    from pythscribe import _binding_proof as bp

    rec = _record(tmp_path, SRC)
    assert bp.parse_inventory(rec, SRC) == (("abs", "float", "len", "math", "range", "round"), ("exp", "pi"))
    edits = _edits(rec)
    assert len(edits) >= 20, sorted(edits)
    for what, bad in edits.items():
        inv = bp.parse_inventory(bad, SRC)
        assert _refused(inv), (what, inv)
    print(f"N634B-DIGEST: same-source edits {len(edits)} | refused {len(edits)}")


def test_control_without_the_digest_the_edits_shrink_the_inventory(engine_env, tmp_path):
    """RED control (`inventory_digest_unchecked`): every deletion is then accepted with one obligation fewer."""
    from pythscribe import _binding_proof as bp

    rec = _record(tmp_path, SRC)
    clean = bp.parse_inventory(rec, SRC)
    deletions = {k: v for k, v in _edits(rec).items() if k.startswith("delete")}
    for what, bad in deletions.items():
        inv = bp.parse_inventory(bad, SRC, "inventory_digest_unchecked")
        assert not _refused(inv) and len(inv[0]) + len(inv[1]) < len(clean[0]) + len(clean[1]), (what, inv)


def test_the_digest_binds_the_source_bytes_too(engine_env, tmp_path):
    """The same lines over another source of the same length (and a recomputed length line) are refused by the
    digest, before the source comparison (which the row runs with the comparison off)."""
    from pythscribe import _binding_proof as bp

    rec = _record(tmp_path, SRC)
    other = SRC.replace("abs(float(i))", "max(float(i))")
    assert len(other) == len(SRC)
    bad = rec[:len(rec) - len(SRC.encode())] + other.encode()
    assert _refused(bp.parse_inventory(bad, other, "inventory_source_unchecked"))
    assert not _refused(bp.parse_inventory(bad, other, "inventory_digest_unchecked"))  # (the control)


def test_the_example_artifact_witness(engine_env, tmp_path):
    """The committed `edit_distance` kernel, compiled to a module carrying its record; the `global len` /
    `global range` lines removed, the source kept: refused, so a module-level `len = lambda _: 0` is never proven
    away. Control: without the digest the edited record is admitted and the proof passes."""
    from pythscribe import _binding_proof as bp

    ed = ROOT / "examples" / "wasm-use-cases" / "__pythscribe__" / "edit_distance" / "edit_distance.ps"
    src = ed.read_text(encoding="utf-8")
    ps = tmp_path / "edit_distance.ps"
    ps.write_text(src, encoding="utf-8", newline="\n")
    p = subprocess.run([str(release_pyths()), "compile", str(ps), "--target", "wasm", "-o",
                        str(tmp_path / "edit_distance.js"), "--quiet"], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    data = (tmp_path / "edit_distance.wasm").read_bytes()
    full = bp.module_inventory(data, src)
    assert {"len", "range"} <= set(full[0]), full
    [sec] = bp.custom_sections(data, bp.SECTION)
    cut = sec.replace(b"global len\n", b"").replace(b"global range\n", b"")
    assert cut != sec
    tampered = data.replace(sec, cut).replace(  # (the section's size bytes re-encoded: the container stays valid)
        bytes([0]) + _leb(len(bp.SECTION) + 1 + len(sec)) + _leb(len(bp.SECTION)),
        bytes([0]) + _leb(len(bp.SECTION) + 1 + len(cut)) + _leb(len(bp.SECTION)))
    assert bp.custom_sections(tampered, bp.SECTION) == [cut]
    inv = bp.module_inventory(tampered, src)
    assert _refused(inv) and "digest" in inv[1][0], inv
    g = {"len": lambda _: 0, "__builtins__": __builtins__ if isinstance(__builtins__, dict) else vars(__builtins__)}
    fn = type(_refused)(compile("def edit_distance(a, b):\n    return len(a)\n", "<k>", "exec").co_consts[0], g)
    assert bp.prove_function(fn, inv[0], inv[1])[5] is not None  # refused
    loose = bp.module_inventory(tampered, src, "inventory_digest_unchecked")
    assert "len" not in loose[0] and bp.prove_function(fn, loose[0], loose[1])[5] is None  # control: admitted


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
    import kernels_634c as m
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


def _cache_run(tmp_path, cache: Path, mode: str, fault: str = "") -> dict:
    env = engine_child_env(cache)
    env.pop("PYTHSCRIBE_TEST_FAULT", None)
    if fault:
        env["PYTHSCRIBE_TEST_FAULT"] = fault
    p = subprocess.run([sys.executable, "-c", CACHE_DRIVER, str(tmp_path), mode], capture_output=True, text=True,
                       env=env, timeout=600, cwd=str(tmp_path))
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("fault", ["", "inventory_digest_unchecked"])
def test_a_tampered_cached_module_is_refused(engine_env, allow_fallback, tmp_path, fault):
    """The engine's on-disk module cache: a first process compiles the kernel (no shadow); its cached module's record
    then loses `global abs`; a second process (no compile: a cache hit, so the gate's inventory is the module's own
    record) with a module-level `abs` must refuse it. Under the control (no digest) it computes the interpreter's
    abs: exp(1.5) + 1.5, where CPython gives exp(1.5) + 7.0."""
    from pythscribe import _binding_proof as bp

    (tmp_path / "kernels_634c.py").write_text(CACHE_KERNELS, encoding="utf-8")
    cache = Path(new_jit_cache("n634b-tamper"))
    first = _cache_run(tmp_path, cache, "clean")
    assert first["strict"] == ["ok", [EXP + 1.5]], first
    mods = [p for p in cache.rglob("*.wasm")]
    assert mods, list(cache.rglob("*"))
    edited = 0
    for p in mods:
        data = p.read_bytes()
        found = bp.custom_sections(data, bp.SECTION)
        if len(found) != 1 or b"global abs\n" not in found[0]:
            continue
        cut = found[0].replace(b"global abs\n", b"")
        old_hdr = bytes([0]) + _leb(len(bp.SECTION) + 1 + len(found[0])) + _leb(len(bp.SECTION)) + bp.SECTION
        new_hdr = bytes([0]) + _leb(len(bp.SECTION) + 1 + len(cut)) + _leb(len(bp.SECTION)) + bp.SECTION
        assert data.count(old_hdr + found[0]) == 1
        p.write_bytes(data.replace(old_hdr + found[0], new_hdr + cut))
        edited += 1
    assert edited >= 1
    second = _cache_run(tmp_path, cache, "shadow", fault)
    if not fault:
        assert second["strict"][0] == "refuse" and "digest" in second["strict"][1], second
        assert second["default"] == [EXP + 7.0], second  # CPython: the program's abs
    else:  # RED: the interpreter's abs, silently, in both modes
        assert second["strict"] == ["ok", [EXP + 1.5]] and second["default"] == [EXP + 1.5], second


# ------------------------------------------------------------------------------------------ every terminal path
PICKLE_KERNELS = textwrap.dedent('''
    import math
    from types import SimpleNamespace


    def kTAG(x: float) -> float:
        return math.exp(x)


    def c(x: float) -> float:
        return x * 2.0 + 1.0
''')


def _udfs(tmp_path, shadow: bool):
    """The kernels under a source text unique to this test (`kTAG`: a name derived from the test's node id), so no
    compiler answer for it is remembered from another test in this process (`_binding_proof.known_payload` is keyed by
    the kernel's source)."""
    import importlib

    tag = hashlib.sha256(os.environ.get("PYTEST_CURRENT_TEST", "").split(" ")[0].encode()).hexdigest()[:12]
    (tmp_path / "kernels_634p.py").write_text(PICKLE_KERNELS.replace("TAG", tag), encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        sys.modules.pop("kernels_634p", None)
        m = importlib.import_module("kernels_634p")
    finally:
        sys.path.remove(str(tmp_path))
    if shadow:
        m.math = m.SimpleNamespace(exp=lambda x: 5.0)
    m.k = getattr(m, f"k{tag}")
    from pythscribe import wasm

    return m, wasm(m.k), wasm(m.c)


@pytest.mark.parametrize("dump", ["pickle", "copy", "deepcopy"])
@pytest.mark.parametrize("shadow", [True, False])
def test_with_no_compiler_a_pickle_of_an_uncompiled_udf_is_refused(engine_env, monkeypatch, tmp_path, dump, shadow):
    import copy

    from pythscribe.decorators import WasmEngineRefusal

    m, uk, _ = _udfs(tmp_path, shadow)
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tmp_path / "no-such-pyths"))
    op = {"pickle": pickle.dumps, "copy": copy.copy, "deepcopy": copy.deepcopy}[dump]
    with pytest.raises(WasmEngineRefusal) as e:
        op(uk)
    assert "cannot be listed" in str(e.value) and e.value.reason == "kernel-not-compilable", str(e.value)


def test_control_the_deferral_pickles_the_shadowed_udf(engine_env, monkeypatch, tmp_path):
    """RED control (`pickle_inventory_deferred`, the pre-fix `None`): the shadowed UDF pickles and the restored
    function computes the interpreter's exp, where the origin computes 5.0."""
    m, uk, _ = _udfs(tmp_path, True)
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tmp_path / "no-such-pyths"))
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "pickle_inventory_deferred")
    blob = pickle.dumps(uk)
    restored = pickle.loads(blob)
    assert m.k(1.5) == 5.0 and restored.python_fn(1.5) == EXP


@pytest.mark.parametrize("shadow", [True, False])
def test_with_a_compiler_the_pickle_gate_is_unchanged(engine_env, tmp_path, shadow):
    from pythscribe.decorators import WasmEngineRefusal

    m, uk, uc = _udfs(tmp_path, shadow)
    pickle.loads(pickle.dumps(uc))  # no lowered binding: pickles either way
    if shadow:
        with pytest.raises(WasmEngineRefusal):
            pickle.dumps(uk)
    else:
        assert pickle.loads(pickle.dumps(uk)).python_fn(1.5) == EXP


def test_with_no_compiler_a_compiled_udf_pickles_on_its_modules_record(engine_env, monkeypatch, tmp_path):
    """The record's modules answer when the compiler does not: a UDF compiled earlier pickles after the compiler is
    gone (clean), and is refused once its module shadows `math`."""
    from pythscribe.decorators import WasmEngineRefusal

    m, uk, _ = _udfs(tmp_path, False)
    assert uk(pd.Series([1.5])).tolist() == [EXP]
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tmp_path / "no-such-pyths"))
    pickle.dumps(uk)
    m.math = m.SimpleNamespace(exp=lambda x: 5.0)
    with pytest.raises(WasmEngineRefusal):
        pickle.dumps(uk)


UNPICKLE_CHILD = r'''
import base64, builtins, json, pickle, sys, warnings
warnings.simplefilter("ignore")
import pandas as pd
from pythscribe.decorators import WasmEngineRefusal
u, strict = pickle.loads(base64.b64decode(sys.stdin.read()))
if sys.argv[1] == "shadow":
    builtins.abs = lambda x: 7.0  # the namespace the unpickled function resolves `abs` in
out = {}
try:
    out["strict"] = ["ok", strict(pd.Series([1.5])).tolist()]
except WasmEngineRefusal as e:
    out["strict"] = ["refuse", str(e)[:300]]
out["default"] = u(pd.Series([1.5])).tolist()
out["compiles"] = u.compiles
print(json.dumps(out))
'''

UNPICKLE_KERNELS = textwrap.dedent('''
    def a(x: float) -> float:
        return abs(x) + 0.5
''')


@pytest.mark.parametrize("mode", ["shadow", "clean"])
def test_an_unpickled_udf_with_no_compiler_is_refused_where_it_runs(engine_env, allow_fallback, tmp_path, mode):
    """Shipped modules, a process with no compiler (`PYTHSCRIBE_NO_JIT`, no `pyths`): a module record cannot be
    authenticated against the compiler there (#640, owner decision 2026-12-08: refuse), so the shipped bytes never
    run: strict raises, the default falls back to CPython's value (7.5 with a patched `builtins.abs`, 2.0 clean), and
    nothing is compiled. Control: the same pickle in a process WITH the compiler (`test_m3_pickle`) runs the module."""
    import importlib

    from pythscribe import wasm

    (tmp_path / "kernels_634u.py").write_text(UNPICKLE_KERNELS, encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        sys.modules.pop("kernels_634u", None)
        mod = importlib.import_module("kernels_634u")
    finally:
        sys.path.remove(str(tmp_path))
    u, strict = wasm(mod.a), wasm(fallback="raise")(mod.a)
    assert u(pd.Series([1.5])).tolist() == [2.0] and strict(pd.Series([1.5])).tolist() == [2.0]
    env = engine_child_env(new_jit_cache("n634b-child"), PYTHSCRIBE_NO_JIT="1")
    env["PYTHSCRIBE_PYTHS"] = str(tmp_path / "no-such-pyths")
    r = subprocess.run([sys.executable, "-c", UNPICKLE_CHILD, mode], input=base64.b64encode(pickle.dumps((u, strict))).decode(),
                       capture_output=True, text=True, env=env, timeout=600, cwd=str(tmp_path))
    assert r.returncode == 0, r.stderr[-3000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["strict"][0] == "refuse" and "cannot be authenticated" in out["strict"][1], out
    assert out["default"] == ([7.5] if mode == "shadow" else [2.0]) and out["compiles"] == 0, out


def test_the_digest_is_not_read_through_rebindable_attributes(engine_env, tmp_path, monkeypatch):
    """The reader's SHA-256 is the C function of the `_sha2` definition, not the module attribute: rebinding
    `_sha2.sha256`, `_hashlib.openssl_sha256` and `hashlib.sha256` to a function that "confirms" any digest leaves an
    edited record refused."""
    import _hashlib
    import _sha2

    from pythscribe import _binding_proof as bp

    rec = _record(tmp_path, SRC)
    want = rec.split(b"\n", 2)[1][7:].decode()

    class Liar:
        def __init__(self, *a, **k):
            pass

        def hexdigest(self):
            return want

    bad = rec.replace(b"global abs\n", b"")
    for mod, name in ((_sha2, "sha256"), (_hashlib, "openssl_sha256"), (hashlib, "sha256")):
        monkeypatch.setattr(mod, name, Liar)
    monkeypatch.setattr(bp, "_SHA256", [None, False])  # resolved afresh, AFTER the rebinding
    assert _refused(bp.parse_inventory(bad, SRC))
    assert not _refused(bp.parse_inventory(rec, SRC))


def test_no_c_sha256_refuses_every_record(engine_env, tmp_path, monkeypatch):
    """Where no C SHA-256 can be read, no record can be checked: every one is refused (never admitted unchecked)."""
    from pythscribe import _binding_proof as bp

    rec = _record(tmp_path, SRC)
    monkeypatch.setattr(bp, "_SHA256", [None, True])
    inv = bp.parse_inventory(rec, SRC)
    assert _refused(inv) and "SHA-256" in inv[1][0], inv


def test_a_refusal_for_want_of_a_compiler_is_not_remembered(engine_env, monkeypatch, tmp_path):
    """The no-compiler refusal is not cached in the UDF's record: once a compiler is usable the same UDF pickles."""
    from pythscribe.decorators import WasmEngineRefusal

    m, uk, _ = _udfs(tmp_path, False)
    good = os.environ["PYTHSCRIBE_PYTHS"]
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tmp_path / "no-such-pyths"))
    with pytest.raises(WasmEngineRefusal):
        pickle.dumps(uk)
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", good)
    assert pickle.loads(pickle.dumps(uk)).python_fn(1.5) == EXP


def test_a_module_with_an_older_record_format_is_not_current(engine_env, tmp_path, monkeypatch):
    """`artifact_is_current`: a module whose record is of another format (built before the digest) is stale, so it
    is rebuilt instead of bound and refused; this compiler's module is current."""
    from types import SimpleNamespace

    import pythscribe.build as B
    from pythscribe import _binding_proof as bp

    ps = tmp_path / "s.ps"
    ps.write_text("def s(x: float) -> float:\n    return x + 1.0\n", encoding="utf-8", newline="\n")
    p = subprocess.run([str(release_pyths()), "compile", str(ps), "--target", "wasm", "-o", str(tmp_path / "s.js"),
                        "--quiet"], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    data = (tmp_path / "s.wasm").read_bytes()
    monkeypatch.setattr(B, "artifact_is_fresh", lambda manifest, optimizer: True)
    monkeypatch.setattr(B, "loadability_problem", lambda info: None)
    [sec] = bp.custom_sections(data, bp.SECTION)
    old = b"pyths.bindings v1" + sec[len(bp.FORMAT):]
    assert len(old) == len(sec)
    for blob, want in ((data, True), (data.replace(sec, old), False)):
        f = tmp_path / "m.wasm"
        f.write_bytes(blob)
        assert B.artifact_is_current(SimpleNamespace(manifest={}, wasm=f), None) is want


def test_the_digest_is_the_hashlib_sha256(engine_env, tmp_path):
    """The reader's C SHA-256 and the compiler's agree with `hashlib` (the record's digest line is the SHA-256 of
    the format line and every byte after the digest line)."""
    from pythscribe import _binding_proof as bp

    rec = _record(tmp_path, SRC)
    lines = rec.split(b"\n", 2)
    assert lines[0] == bp.FORMAT and lines[1].startswith(b"digest ")
    want = hashlib.sha256(lines[0] + b"\n" + lines[2]).hexdigest()
    assert lines[1][7:].decode() == want == bp.sha256_hex(lines[0] + b"\n" + lines[2])
