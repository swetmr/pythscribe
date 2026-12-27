"""Tag item 1 (v0.2.10 plan §9, cloud task C6): the BUILT-WHEEL install leg of the M4 exit.

`test_m4_fresh_venv.py` runs the item-1 programs against `pip install -e <checkout>`; nothing installed the wheel a
user gets. This file does: the platform wheel is built the way the release legs build it (`python -m build --wheel`
from the TRACKED tree -- `conftest.export_clean_source_tree`, #602 -- with the release `pyths` staged at
`pythscribe/_bin/` and `PYTHSCRIBE_WHEEL_PLATFORM=<host tag>`, as cibuildwheel and `test_wheel_m1.py::dist` do), then
installed (NOT `-e`) into a FRESH venv with `pip install <wheel> "pandas<engine.pip_spec('pandas')>" polars` and
nothing else (the pandas range is read from `pythscribe.data.engine`, so the leg follows the R-A1-8 bound). The leg runs,
with no PYTHONPATH, no `PYTHSCRIBE_PYTHS` and no `node` on PATH:

  * the SAME exit-criteria program as the editable leg (`test_m4_fresh_venv.LEG`: the V-A2-5 apply property over 1000
    frames, the flagship `clean_row`, 3a overflow, pre-decorated reuse, the conditional warning, the probe);
  * (C6 r2 B1) EVERY M4 exit entry (`M4_EXIT_ENTRIES`, keyed by `pythscribe.data.admission`'s entry names) on the
    COMPILED path: each probe runs under `fallback="raise"` (a compile refusal raises; it never becomes the CPython
    oracle) AND must record batch crossings > 0 and 0 fallbacks on its UDF, AND equal CPython's own result. The probe
    block is GENERATED from `M4_EXIT_ENTRIES` and `entry_problems` checks the output against the same table, so a
    missing entry is a failure, not an omission; `M4_EXIT_ENTRIES` + `NOT_M4_EXIT` must partition
    `admission.ENTRIES`, so a new engine entry fails until it is classified.

A PREFLIGHT runs first in the child and exits 4 (the leg never runs) unless, in that child:
  * `pythscribe` imports from the venv's site-packages and NOT from this checkout,
  * the compiler `find_pyths()` resolves is the wheel's bundled `pythscribe/_bin/pyths`,
  * `pyarrow` is NOT installed (found without any blocker), and `node` is not on PATH;
a POSTFLIGHT then exits 4 if any `pythscribe.*` module the leg loaded came from outside site-packages.

(C6 r2 B2) The leg's environment is built by THE engine-child authority (`m3_common.engine_child_env`), so main's E3
mutation contract holds here too: a whole-suite run with `PYTHSCRIBE_TEST_FAULT=<suite fault>
PYTHSCRIBE_TEST_FAULT_KEEP=1` reaches the installed leg (and the guard's cross-process fallback log is carried); only
the checkout-pointing keys (`PYTHONPATH`, `PYTHSCRIBE_PYTHS`, the test-faults compiler) are then dropped.

(C6 r2 S1) Every build / install / leg subprocess runs under THE capped spawner (`tests/conformance/spawn.run_capped`:
a per-process memory rlimit / Job Object, a 4 MiB-per-stream output budget, a timeout, the tree killed on any of them);
on POSIX each build / install child also carries RLIMIT_FSIZE (`FILE_CAP`), pip's cache and the build's TMPDIR live
inside the fixture root, the root's free disk is checked before and its size bounded (`DISK_BUDGET`) after, and the
exported tree, the wheel and the venv are removed in `finally` blocks.

What a clean machine resolves for a bare `pip install pythscribe pandas` is pinned separately as a RED ratchet row
(`test_ratchet_clean_resolution_is_inside_the_pandas_bound`, strict xfail): on 2026-11-03 it resolves pandas 3.1.0,
which R-A1-8 refuses (C6 leg 1: pandas 3.1 drifts 9 oracle cells, so the bound stays). It flips to XPASS -- and so
fails, forcing its removal -- the day the bound covers what pip resolves.

Paired controls: at the preflight -- the checkout on PYTHONPATH (the leg secretly tests the source tree),
`PYTHSCRIBE_PYTHS=<checkout target/release/pyths>` (the dev compiler), a `node` on PATH, an importable `pyarrow`; for
B1 -- the leg generated WITHOUT each entry in turn (`entry_problems` names it), and a probe whose UDF never crossed;
for B2 -- `compile_always_refuses` kept through the parent's environment turns every entry RED in the installed leg,
and the env authority without KEEP still clears a stray fault.
"""
from __future__ import annotations

import contextlib

import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/: THE capped spawner
from conformance import spawn  # noqa: E402
from conftest import export_clean_source_tree, gate  # noqa: E402
from _jit_cache import new_jit_cache  # noqa: E402
from m3_common import DATA_ENGINE, REPO, TEST_FAULTS_ENV, engine_child_env, scrubbed_env  # noqa: E402
from test_m4_fresh_venv import LEG  # noqa: E402

from pythscribe.data import admission as A  # noqa: E402

BIN_NAME = "pyths.exe" if os.name == "nt" else "pyths"
DEV_BINARY = REPO / "target" / "release" / BIN_NAME

# ------------------------------------------------------------------------------------- S1: resource caps
BUILD_MEM = 4 << 30  # per build / install / leg process (RLIMIT_DATA on POSIX, a Job Object on Windows)
FILE_CAP = 1 << 30  # POSIX RLIMIT_FSIZE of each build / install child: no single file over 1 GiB
DISK_BUDGET = 3 << 30  # the fixture root (tree + dist + pip cache + build TMPDIR + venv) must stay under this
_FSIZE_TRAMPOLINE = ("import os, resource, sys\n"
                     "resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[1]), int(sys.argv[1])))\n"
                     "os.execv(sys.argv[2], sys.argv[2:])\n")


def _capped(cmd: list, *, cwd, env, timeout: int, fsize: bool = True) -> tuple[int, str, str]:
    """THE capped spawn (memory, output, timeout) of a build / install step, plus RLIMIT_FSIZE on POSIX."""
    cmd = [str(c) for c in cmd]
    if fsize and os.name != "nt":
        cmd = [sys.executable, "-I", "-S", "-c", _FSIZE_TRAMPOLINE, str(FILE_CAP), *cmd]
    return spawn.run_capped(cmd, cwd=str(cwd), env=env, timeout=timeout, limit=BUILD_MEM)


def _tree_bytes(p: Path) -> int:
    n = 0
    for dp, _, files in os.walk(p):
        for f in files:
            try:
                n += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return n


def _peak_children_mb() -> float | None:
    try:
        import resource
    except ImportError:  # Windows: no getrusage (the Job Object caps it; no reading here)
        return None
    return round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024, 1)  # Linux: KiB


def _tool_env(root: Path) -> dict:
    """The build / install environment: the checkout's keys dropped, pip's cache and TMPDIR inside `root`."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "VIRTUAL_ENV", "PIP_REQUIRE_VIRTUALENV")}
    tmp = root / "tmp"
    tmp.mkdir(exist_ok=True)
    env.update(PIP_CACHE_DIR=str(root / "pipcache"), TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp),
               PIP_DISABLE_PIP_VERSION_CHECK="1")
    return env


@contextmanager
def _removed_after(p: Path):
    try:
        yield p
    finally:
        shutil.rmtree(p, ignore_errors=True)


# ------------------------------------------------------------------------------------------- the fixtures
@pytest.fixture(scope="module")
def wheel_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("c6w")
    free = shutil.disk_usage(root).free
    gate(free > 2 * DISK_BUDGET, f"{free >> 20} MiB free under {root}: the built-wheel leg needs > {2 * DISK_BUDGET >> 20}")
    with _removed_after(root):
        yield root


@pytest.fixture(scope="module")
def built_wheel(wheel_root) -> Path:
    from pythscribe.build._native import host_wheel_tag

    gate(DEV_BINARY.is_file(), f"{DEV_BINARY} missing: `cargo build --release -p pyths_cli` first")
    tag = host_wheel_tag()
    gate(tag is not None, "this host is not a release wheel target")
    gate(shutil.which("git") is not None, "git is required to export the tracked tree")
    r = subprocess.run([sys.executable, "-c", "import build"], capture_output=True)
    gate(r.returncode == 0, "the `build` frontend is not installed in this interpreter")
    out = wheel_root / "dist"
    env = {**_tool_env(wheel_root), "PYTHSCRIBE_WHEEL_PLATFORM": tag}
    with _removed_after(wheel_root / "tree") as tree_dst:
        tree = export_clean_source_tree(tree_dst)
        (tree / "pythscribe" / "_bin").mkdir(exist_ok=True)
        shutil.copy2(DEV_BINARY, tree / "pythscribe" / "_bin" / BIN_NAME)  # what the cibuildwheel leg stages
        rc, so, se = _capped([sys.executable, "-m", "build", "--wheel", "--outdir", out, tree], cwd=tree, env=env,
                             timeout=900)
        assert rc == 0, (rc, so[-2000:], se[-3000:])
        print(f"[built-wheel] build: tree {_tree_bytes(tree) >> 20} MiB, peak child RSS so far "
              f"{_peak_children_mb()} MiB")
    shutil.rmtree(wheel_root / "tmp", ignore_errors=True)
    [whl] = out.glob("*.whl")
    assert whl.name.endswith(f"-py3-none-{tag}.whl"), whl.name
    return whl


@pytest.fixture(scope="module")
def wheel_venv(wheel_root, built_wheel) -> Path:
    """A fresh venv: `pip install <the built wheel> pandas polars`, nothing else (no -e, no pyarrow, no pytest)."""
    venv = wheel_root / "venv"
    env = _tool_env(wheel_root)
    rc, so, se = _capped([sys.executable, "-m", "venv", venv], cwd=wheel_root, env=env, timeout=300)
    assert rc == 0, (rc, se[-2000:])
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    rc, so, se = _capped([py, "-m", "pip", "install", "-q", built_wheel, _pandas_range(), "polars"], cwd=wheel_root,
                         env=env, timeout=1200)
    assert rc == 0, (rc, so[-2000:], se[-3000:])
    shutil.rmtree(wheel_root / "tmp", ignore_errors=True)
    used = _tree_bytes(wheel_root)
    print(f"[built-wheel] venv {_tree_bytes(venv) >> 20} MiB, fixture root {used >> 20} MiB (budget "
          f"{DISK_BUDGET >> 20}), peak child RSS {_peak_children_mb()} MiB")
    assert used < DISK_BUDGET, f"the built-wheel fixture used {used >> 20} MiB, over DISK_BUDGET"
    return py


def _pandas_range() -> str:
    from pythscribe.data import engine as E

    return "pandas" + E.pip_spec("pandas")


def _resolved_pandas(py: Path, root: Path) -> str:
    """What `pip install pandas` would install into this venv today (resolution only, nothing installed)."""
    rc, so, se = _capped([py, "-m", "pip", "install", "--dry-run", "--ignore-installed", "-q", "--report", "-",
                          "pandas"], cwd=root, env=_tool_env(root), timeout=600)
    assert rc == 0, (rc, se[-2000:])
    [v] = [i["metadata"]["version"] for i in json.loads(so)["install"] if i["metadata"]["name"].lower() == "pandas"]
    return v


# ------------------------------------------------------------------------------------------- the leg
PREFLIGHT = r'''
import importlib.util, json, os, shutil, sys, sysconfig
from pathlib import Path
_REPO = Path(os.environ["C6_CHECKOUT"]).resolve()
_SITE = Path(sysconfig.get_path("purelib")).resolve()
_pre = {"pyarrow_installed": importlib.util.find_spec("pyarrow") is not None, "node": shutil.which("node")}
import pythscribe
from pythscribe.build import find_pyths
_PKG = Path(pythscribe.__file__).resolve().parent
_comp = find_pyths().resolve()
_pre["pythscribe"], _pre["compiler"] = str(_PKG), str(_comp)
_pre["pkg_from_wheel"] = _PKG.is_relative_to(_SITE) and not _PKG.is_relative_to(_REPO)
_pre["compiler_bundled"] = _comp == (_PKG / "_bin" / ("pyths.exe" if os.name == "nt" else "pyths")).resolve()
if _pre["pyarrow_installed"] or _pre["node"] or not _pre["pkg_from_wheel"] or not _pre["compiler_bundled"]:
    print(json.dumps({"preflight": _pre})); sys.exit(4)
'''

POSTFLIGHT = r'''
_stray = sorted(n for n, m in list(sys.modules.items()) if (n == "pythscribe" or n.startswith("pythscribe."))
                and getattr(m, "__file__", None) and not Path(m.__file__).resolve().is_relative_to(_SITE))
if _stray:
    print(json.dumps({"postflight": _stray[:20]})); sys.exit(4)
'''

# B1: EVERY M4 exit entry, keyed by the admission table's entry name: (kernel, the engine call, CPython's own call).
# `KF` is the kernel's strict engine (`wasm(fallback="raise")`); `wasm`, `pd`, `pl` and `K` (m4_kernels) are in scope.
M4_EXIT_ENTRIES: dict[str, tuple[str, str, str]] = {
    A.SERIES_MAP: (
        "K.elementwise",
        'pd.Series(FLOATS, name="x").map(K.elementwise, engine=KF)',
        'pd.Series(FLOATS, name="x").map(K.elementwise)'),
    A.FRAME_APPLY: (
        "K.isum",
        'pd.DataFrame({"a": INTS_A, "b": INTS_B}).apply(K.isum, axis=1, engine=KF)',
        'pd.DataFrame({"a": INTS_A, "b": INTS_B}).apply(K.isum, axis=1)'),
    A.POLARS_BATCHES: (
        "K.per_elem",
        'pl.DataFrame({"x": FLOATS_NULL}).select(pl.col("x").map_batches(wasm(K.per_elem, fallback="raise")))'
        '.to_series()',
        'pl.DataFrame({"x": FLOATS_NULL}).select(pl.col("x").map_elements(K.per_elem, return_dtype=pl.Float64))'
        '.to_series()'),
}
# the NaN-sign probes of the edge sweep (C6 r2): CPython keeps a NEGATIVE NaN's sign through `x * 2.0` / `a * 2.0 + b`
# (math.copysign(1.0, r) == -1.0). A strict-xfail ratchet until nanprop (2026-11-06) turned Cranelift NaN
# canonicalization off; now a plain gate. Same entries, a -nan column.
NAN_SIGN_PROBES: dict[str, tuple[str, str, str]] = {
    A.SERIES_MAP: (
        "K.elementwise",
        'pd.Series([-float("nan")], name="x").map(K.elementwise, engine=KF)',
        'pd.Series([-float("nan")], name="x").map(K.elementwise)'),
    A.FRAME_APPLY: (
        "K.total",
        'pd.DataFrame({"a": [-float("nan")], "b": [0.0]}).apply(K.total, axis=1, engine=KF)',
        'pd.DataFrame({"a": [-float("nan")], "b": [0.0]}).apply(K.total, axis=1)'),
    A.POLARS_BATCHES: (
        "K.per_elem",
        'pl.DataFrame({"x": [-float("nan")]}).select(pl.col("x").map_batches(wasm(K.per_elem, fallback="raise")))'
        '.to_series()',
        'pl.DataFrame({"x": [-float("nan")]}).select(pl.col("x").map_elements(K.per_elem, return_dtype=pl.Float64))'
        '.to_series()'),
}
# the admission entries that are NOT item-1 / M4 exit entries, each with its reason
NOT_M4_EXIT: dict[str, str] = {
    A.POLARS_ELEMENTS: "`map_elements(wasm(f))` calls the UDF once per element (the scalar path, no batch crossing); "
                       "item 1 names `map_batches(wasm(f))` for polars",
}

ENTRY_PRELUDE = r'''
import pandas as pd
from pythscribe import wasm
from pythscribe.data import engine as E
import m4_kernels as K
try:
    import polars as pl
except ImportError:
    pl = None
# the edge catalogue (cloud_rules "Edge sweep"): signed zeros, inf, nan, the subnormal, 2**53 + 1, int64 ends that
# do not overflow the sum, polars null; compared by repr + type + dtype, so the sign of zero and NaN count
# (-nan is pinned separately: `test_nan_sign_through_every_m4_exit_entry`)
FLOATS = [1.5, -2.0, 0.25, 1e300, 0.0, -0.0, float("inf"), float("-inf"), float("nan"), 5e-324, 0.5]
FLOATS_NULL = FLOATS + [None]
INTS_A = [1, -2, 2**53 + 1, 2**62, -2**63, 0, 2**63 - 1]
INTS_B = [10, 20, 1, 2**62 - 1, 0, -1, 0]
def _seen(r):
    vals = r.to_list() if hasattr(r, "to_list") and not hasattr(r, "tolist") else r.tolist()
    import math
    return {"dtype": str(r.dtype), "values": [[type(v).__name__, repr(v),
            math.copysign(1.0, v) if isinstance(v, float) else None] for v in vals]}
def _probe(fn, run, ref):
    u = E.udf_for(fn, fallback="raise")
    c0, f0 = u.batch_crossings, u.fallbacks
    try:
        got = _seen(run())
    except Exception as ex:  # noqa: BLE001 -- a refusal under fallback="raise" IS the RED verdict
        return {"error": f"{type(ex).__name__}: {str(ex)[:300]}"}
    return {"crossings": u.batch_crossings - c0, "fallbacks": u.fallbacks - f0, "got": got, "want": _seen(ref())}
out["entries"] = {}
'''


def entries_program(entries: dict[str, tuple[str, str, str]]) -> str:
    """The leg's entry block, GENERATED from `entries` (B1): one `_probe` per entry, then the output line."""
    lines = [ENTRY_PRELUDE]
    for name, (kernel, run, ref) in entries.items():
        lines.append(f"KF = wasm(fallback='raise')\n"
                     f"out['entries'][{name!r}] = _probe({kernel}, lambda: {run}, lambda: {ref})\n")
    lines.append("print(json.dumps(out))\n")
    return "".join(lines)


def entry_problems(out: dict, entries: dict = M4_EXIT_ENTRIES) -> list[str]:
    """Every M4 exit entry must be present in the leg's output, have run COMPILED (crossings > 0, 0 fallbacks, no
    refusal under `fallback="raise"`) and equal CPython's own result. [] = green."""
    got = out.get("entries")
    if not isinstance(got, dict):
        return ["no `entries` in the leg output"]
    probs = [f"{e}: missing" for e in entries if e not in got]
    probs += [f"{e}: not an M4 exit entry" for e in got if e not in entries]
    for e in entries:
        v = got.get(e)
        if v is None:
            continue
        if "error" in v:
            probs.append(f"{e}: {v['error']}")
            continue
        if not v["crossings"] > 0:
            probs.append(f"{e}: 0 batch crossings (never ran compiled)")
        if v["fallbacks"] != 0:
            probs.append(f"{e}: {v['fallbacks']} fallback(s)")
        if v["got"] != v["want"]:
            probs.append(f"{e}: {v['got']!r} != CPython {v['want']!r}")
    return probs


def _leg_env(**extra: str) -> dict:
    """THE engine-child environment (`engine_child_env`: a kept whole-suite mutation fault and the fallback log
    survive, a stray per-test fault does not), minus everything that would point the child at this checkout."""
    env = engine_child_env(new_jit_cache("c6w"), base=scrubbed_env(no_node=True),
                           M4_EMPTY_ENGINE_CACHE=str(new_jit_cache("c6e")), M4_BLOCK_PYARROW="1",
                           C6_CHECKOUT=str(REPO), PYTHONNOUSERSITE="1")
    for k in ("PYTHONPATH", "VIRTUAL_ENV", "PYTHSCRIBE_PYTHS", TEST_FAULTS_ENV):
        env.pop(k, None)
    env.update(extra)
    return env


def _run(py: Path, tmp_path: Path, env: dict, program: str) -> subprocess.CompletedProcess:
    rc, so, se = spawn.run_capped([str(py), "-c", PREFLIGHT + program + POSTFLIGHT, str(DATA_ENGINE)],
                                  cwd=str(tmp_path), env=env, timeout=1800, limit=BUILD_MEM)
    return subprocess.CompletedProcess([], rc, so, se)


def _run_leg(py: Path, tmp_path: Path, env: dict, entries: dict = M4_EXIT_ENTRIES) -> subprocess.CompletedProcess:
    """The whole leg: preflight, the editable leg's exit program, the generated entry probes, postflight."""
    return _run(py, tmp_path, env, LEG + entries_program(entries))


def _run_entries(py: Path, tmp_path: Path, env: dict, entries: dict = M4_EXIT_ENTRIES) -> subprocess.CompletedProcess:
    """The entry probes alone (the B1 / B2 controls): preflight, the generated probes, postflight."""
    head = "out = {}\nsys.path.insert(0, sys.argv[1])\n"
    return _run(py, tmp_path, env, head + entries_program(entries))


def _out(r: subprocess.CompletedProcess) -> dict:
    assert r.returncode == 0, (r.returncode, r.stdout[-3000:], r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def _preflight(r: subprocess.CompletedProcess) -> dict:
    assert r.returncode == 4, (r.returncode, r.stdout[-2000:], r.stderr[-2000:])
    return json.loads(r.stdout.strip().splitlines()[-1])["preflight"]


# ------------------------------------------------------------------------------------------- the gate
def test_item1_on_the_built_wheel_without_pyarrow_and_without_node(wheel_venv, tmp_path):
    out = _out(_run_leg(wheel_venv, tmp_path, _leg_env()))
    venv = wheel_venv.parents[1]
    print(f"[built-wheel] pythscribe.__file__ {out['pythscribe']} (venv {venv})")
    print(f"[built-wheel] pandas {out['pandas']} polars {out['polars']} counts {out['counts']} reuse {out['reuse']} "
          f"warn {out['warn']} pl_frame {out['pl_frame']} pl_map_batches {out['pl_map_batches']}")
    print("[built-wheel] entries " + json.dumps({e: {k: v.get(k) for k in ("crossings", "fallbacks", "got")}
                                                  for e, v in out["entries"].items()}))
    assert Path(out["pythscribe"]).resolve().is_relative_to(venv.resolve()), out["pythscribe"]
    assert not Path(out["pythscribe"]).resolve().is_relative_to(REPO), out["pythscribe"]
    assert out["pyarrow_importable"] is False and out["node"] is None
    assert out["fails"] == [], out["fails"]
    assert out["counts"].get("mixed:ok", 0) >= 300 and out["counts"].get("homo:ok", 0) >= 300, out["counts"]
    assert out["flagship"] is True
    assert out["3a"] == [1, "q", "output-int64-overflow"]
    assert out["reuse"] == [True, 0, 1, True, 1], out["reuse"]
    assert out["warn"] == [0, 1], out["warn"]
    assert out["probe"] == [True, True]
    assert out["polars"] is not None, "the exit installs polars"
    assert out["pl_frame"] == ["entry-unregistered", True], out["pl_frame"]
    assert out["pl_map_batches"] == [3.0, 4.0], out["pl_map_batches"]
    assert entry_problems(out) == []  # B1: every M4 exit entry, compiled, == CPython


def test_m4_exit_entries_partition_the_admission_entries():
    """B1: a new engine entry (admission.ENTRIES) fails here until it is an M4 exit entry or excluded with a reason."""
    assert set(M4_EXIT_ENTRIES) | set(NOT_M4_EXIT) == set(A.ENTRIES), sorted(A.ENTRIES)
    assert not set(M4_EXIT_ENTRIES) & set(NOT_M4_EXIT)
    assert {A.SERIES_MAP, A.FRAME_APPLY, A.POLARS_BATCHES} <= set(M4_EXIT_ENTRIES)  # item 1's three, by name


# ------------------------------------------------------------------------------------------- paired controls
def test_control_checkout_on_pythonpath_fails_the_leg_first(wheel_venv, tmp_path):
    pre = _preflight(_run_entries(wheel_venv, tmp_path, _leg_env(PYTHONPATH=str(REPO))))
    assert pre["pkg_from_wheel"] is False and pre["pythscribe"].startswith(str(REPO.resolve())), pre


def test_control_dev_compiler_fails_the_leg_first(wheel_venv, tmp_path):
    gate(DEV_BINARY.is_file(), "the dev compiler is needed for this control")
    pre = _preflight(_run_entries(wheel_venv, tmp_path, _leg_env(PYTHSCRIBE_PYTHS=str(DEV_BINARY))))
    assert pre["pkg_from_wheel"] is True and pre["compiler_bundled"] is False, pre


def test_control_node_on_path_fails_the_leg_first(wheel_venv, tmp_path):
    node = shutil.which("node")
    gate(node is not None, "node is not on PATH here: the scrub control needs it present")
    env = _leg_env()
    env["PATH"] = os.pathsep.join([str(Path(node).parent), env.get("PATH", "")])
    pre = _preflight(_run_entries(wheel_venv, tmp_path, env))
    assert pre["node"] and pre["pkg_from_wheel"] is True, pre


def test_control_importable_pyarrow_fails_the_leg_first(wheel_venv, tmp_path):
    fake = tmp_path / "fakepa"
    (fake / "pyarrow").mkdir(parents=True)
    (fake / "pyarrow" / "__init__.py").write_text("")
    pre = _preflight(_run_entries(wheel_venv, tmp_path, _leg_env(PYTHONPATH=str(fake))))
    assert pre["pyarrow_installed"] is True and pre["pkg_from_wheel"] is True, pre


@pytest.mark.parametrize("dropped", sorted(M4_EXIT_ENTRIES))
def test_control_leg_without_an_entry_is_red(wheel_venv, tmp_path, dropped):
    """B1's control: the leg generated without `dropped` runs green for the rest, and `entry_problems` names it."""
    fewer = {e: v for e, v in M4_EXIT_ENTRIES.items() if e != dropped}
    out = _out(_run_entries(wheel_venv, tmp_path, _leg_env(), fewer))
    assert entry_problems(out, fewer) == []
    assert entry_problems(out) == [f"{dropped}: missing"]


def test_control_probe_that_never_crossed_is_red():
    """B1's control: a probe that ran without a crossing (or fell back, or diverged) is RED in `entry_problems`."""
    ok = {"crossings": 1, "fallbacks": 0, "got": [1], "want": [1]}
    good = {"entries": {e: dict(ok) for e in M4_EXIT_ENTRIES}}
    assert entry_problems(good) == []
    e = next(iter(M4_EXIT_ENTRIES))
    for mutant, why in (({"crossings": 0}, "0 batch crossings"), ({"fallbacks": 1}, "1 fallback"),
                        ({"got": [2]}, "!= CPython"), ({"error": "WasmEngineRefusal: x"}, "WasmEngineRefusal")):
        bad = {"entries": {**good["entries"], e: {**ok, **mutant}}}
        probs = entry_problems(bad)
        assert len(probs) == 1 and probs[0].startswith(e) and why in probs[0], probs


@contextlib.contextmanager
def _installed_test_marker(py: Path):
    """RELPREP2 R3: make the installed (release-built) package a TEST build for one test, by placing the marker the
    release wheel never ships next to its `__init__.py`; removed afterwards (the module-scoped venv stays a release
    install for every other test)."""
    from pythscribe.runtime.status import TEST_BUILD_MARKER

    r = subprocess.run([str(py), "-I", "-c", "import os, pythscribe; print(os.path.dirname(pythscribe.__file__))"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    m = Path(r.stdout.strip()) / TEST_BUILD_MARKER
    assert not m.exists(), f"the installed release wheel already carries {m}"
    m.write_text("test build (tests/pythscribe/data_engine/test_m4_built_wheel.py)\n", encoding="utf-8")
    try:
        yield m
    finally:
        m.unlink()


def test_release_wheel_ignores_a_kept_mutation_fault(wheel_venv, built_wheel, tmp_path, monkeypatch, allow_fallback):
    """RELPREP2 R3 (release rehearsal R3), SPOT: the INSTALLED release wheel does not honour PYTHSCRIBE_TEST_FAULT --
    the same KEPT `compile_always_refuses` that turns every entry RED in a test build (the control below) leaves
    the whole leg GREEN, because the wheel carries no test-build marker (setup.py refuses one)."""
    import zipfile

    from pythscribe.runtime.status import TEST_BUILD_MARKER

    assert f"pythscribe/{TEST_BUILD_MARKER}" not in zipfile.ZipFile(built_wheel).namelist()
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "compile_always_refuses")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT_KEEP", "1")
    env = _leg_env()
    assert env["PYTHSCRIBE_TEST_FAULT"] == "compile_always_refuses"
    out = _out(_run_leg(wheel_venv, tmp_path, env))
    assert entry_problems(out) == [], entry_problems(out)


def test_control_kept_mutation_fault_reaches_the_installed_leg(wheel_venv, tmp_path, monkeypatch, allow_fallback):
    """B2's control (main's E3 r3 S1 contract): a whole-suite run with `compile_always_refuses` KEPT reaches the
    installed leg through `_leg_env`, and every entry goes RED (a refusal under fallback="raise"). RELPREP2 R3: only
    in a TEST build (the marker is placed into the installed package for this test); the release wheel ignores the
    fault (`test_release_wheel_ignores_a_kept_mutation_fault`)."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "compile_always_refuses")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT_KEEP", "1")
    env = _leg_env()
    assert env["PYTHSCRIBE_TEST_FAULT"] == "compile_always_refuses" and env["PYTHSCRIBE_TEST_FAULT_KEEP"] == "1"
    with _installed_test_marker(wheel_venv):
        out = _out(_run_leg(wheel_venv, tmp_path, env))  # the WHOLE leg the gate runs
    probs = entry_problems(out)
    print(f"[built-wheel] compile_always_refuses kept: reuse {out['reuse']} 3a {out['3a']} entries {probs}")
    assert len(probs) == len(M4_EXIT_ENTRIES), probs
    for p in probs:
        entry = p.split(":", 1)[0]
        # polars 2.x, without a return_dtype, replaces the engine's refusal with its own inference error (no
        # __cause__; backlog): still RED, and with `return_dtype=` it is the engine's refusal (checked below)
        ok = ("every compile refused" in p or
              (entry == A.POLARS_BATCHES and "UDF called without return type" in p))
        assert ok, p
    typed = {A.POLARS_BATCHES: (M4_EXIT_ENTRIES[A.POLARS_BATCHES][0],
                                M4_EXIT_ENTRIES[A.POLARS_BATCHES][1].replace('fallback="raise"))',
                                                                            'fallback="raise"), return_dtype=pl.Float64)'),
                                M4_EXIT_ENTRIES[A.POLARS_BATCHES][2])}
    assert "return_dtype=pl.Float64" in typed[A.POLARS_BATCHES][1]
    with _installed_test_marker(wheel_venv):
        [p] = entry_problems(_out(_run_entries(wheel_venv, tmp_path, env, typed)), typed)
    assert "every compile refused" in p, p


def test_control_unkept_fault_is_cleared(monkeypatch):
    """B2's other arm (main's semantics, unchanged): a stray fault WITHOUT `KEEP=1` never reaches the leg."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "compile_always_refuses")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT_KEEP", raising=False)
    assert "PYTHSCRIBE_TEST_FAULT" not in _leg_env()


def test_control_capped_spawn_kills_an_oversized_build_step(tmp_path):
    """S1's control: a build / install step that outgrows the memory cap or the file cap is killed, never finished."""
    env = _tool_env(tmp_path)
    rc, _, se = _capped([sys.executable, "-c", f"b = bytearray({BUILD_MEM + (256 << 20)}); print(len(b))"],
                        cwd=tmp_path, env=env, timeout=120)
    assert rc == spawn.RESOURCE_RC and se.startswith("RESOURCE_LIMIT"), (rc, se[-500:])
    if os.name != "nt":
        big = tmp_path / "big.bin"
        rc, _, se = _capped([sys.executable, "-c", f"import os\nfd = os.open({str(big)!r}, os.O_WRONLY | os.O_CREAT)\n"
                                                   f"os.lseek(fd, {FILE_CAP}, 0)\nos.write(fd, b'x')"],
                            cwd=tmp_path, env=env, timeout=120)
        assert rc != 0 and "File too large" in se and big.stat().st_size <= FILE_CAP, (rc, se[-500:])


# ------------------------------------------------------------------------------------------- the ratchet
@pytest.mark.xfail(strict=True, reason="item 1 gap (C6): a clean `pip install pandas` resolves pandas 3.1.x, outside "
                                       "R-A1-8's pinned range; pandas 3.1 drifts 9 oracle cells, so the bound stays")
def test_ratchet_clean_resolution_is_inside_the_pandas_bound(wheel_venv, wheel_root):
    from pythscribe.data import engine as E

    v = _resolved_pandas(wheel_venv, wheel_root)
    print(f"[clean resolution] pandas {v}; bound {_pandas_range()}")
    assert E.version_refusal("pandas", v) is None, v


def test_ratchet_control_the_resolution_probe_reads_a_real_version(wheel_venv, wheel_root):
    """The ratchet's paired control: the probe returns a parseable pandas version >= the floor (an empty or broken
    resolution would also 'fail' the ratchet and keep it xfail vacuously)."""
    from pythscribe.data import engine as E

    v = _resolved_pandas(wheel_venv, wheel_root)
    assert E._ver(v) >= E.PANDAS_RANGES[0][0], v


def test_nan_sign_through_every_m4_exit_entry(wheel_venv, tmp_path):
    """C6 r2's NaN-sign ratchet, flipped by nanprop (owner Q-nanprop-1 = B, 2026-11-06: Cranelift NaN
    canonicalization off, spine I-13 / IC-5 amended): a negative NaN keeps its sign through `x * 2.0` /
    `a * 2.0 + b` on every M4 exit entry of the INSTALLED wheel, compiled (crossings > 0, 0 fallbacks), equal to
    CPython. Non-vacuous by construction: CPython's own result on each probe IS a negative NaN (asserted here), so a
    probe that stopped feeding -nan cannot pass on a positive NaN. The generated sweep over every op x path is
    `test_nanprop_sweep.py` (its paired control: `nan_canonicalization_on` turns these rows RED)."""
    assert set(NAN_SIGN_PROBES) == set(M4_EXIT_ENTRIES)
    out = _out(_run_entries(wheel_venv, tmp_path, _leg_env(), NAN_SIGN_PROBES))
    for e, v in out["entries"].items():
        assert "error" in v or v["want"]["values"] == [["float", "nan", -1.0]], (e, v.get("want"))
    probs = entry_problems(out, NAN_SIGN_PROBES)
    print(f"[nan sign] {probs}")
    assert probs == []
