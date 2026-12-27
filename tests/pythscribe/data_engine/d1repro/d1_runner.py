"""The data-engine reproducibility runner: one canonical artifact per platform plus its manifest.

A library of its gate test_d1repro.py (no `__main__` guard: the pip-suite gate collects the test, which spawns
the runner). By hand, from this directory (or via `cli_argv()`):

    python -c "import sys, d1_runner as R; sys.exit(R.main(sys.argv[1:]))" --out DIR --seed N [--label NAME]
           [--unpin PIN ...] [--only PREFIX ...] [--cache-base DIR] [--progress]

The PARENT builds the pinned environment and runs a fresh CHILD process in it (the child is the run: a fresh
`PYTHSCRIBE_CACHE`, so every kernel is compiled in that process). The child checks every pin it was given
before it runs a cell, refuses (exit 3) when one does not hold, then writes

    DIR/<label>.cells           one line per cell, sorted by cell id: `<cell id>\\t<canonical observation>`
    DIR/<label>.manifest.json   every pin (value + comparison rule), the cell count and the artifact sha256
(every cell and the manifest are nodes of d1_schema's grammar; the child validates each one before it writes it)

`--unpin PIN` removes one pin from the child's environment (the pin-removal control); the manifest then
records that pin as UNPINNED and the comparator refuses the artifact. `--only` restricts the corpus to cell-id
prefixes (the controls use it). `--lock FILE` (the one-command producer passes its requirements lock)
makes "the installed distribution closure equals the lock" a pin the child refuses to run without. The observed
engine path is `engine=wasm` with `fallback="raise"` on every entry; the non-determinism control adds one cell
group through the default fallback (d1_policy.CONTROL_CELLS).

Every rule (which pins exist, their roles, the environment table, the required controls) is d1_policy's.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
RUNNER_VERSION = "d1repro-runner/4"
sys.path.insert(0, str(HERE))
import d1_policy as P  # noqa: E402

SEED_PIN = "PYTHONHASHSEED"
NO_COMPILE_ENV = ("PYTHSCRIBE_NO_JIT",)
FALLBACK_LOG_ENV = "PYTHSCRIBE_TEST_FALLBACK_LOG"  # == pythscribe.data.engine.FALLBACK_LOG_ENV (test_d1repro pins it)
LIBS = ("pandas", "polars", "numpy", "pyarrow", "wasmtime")
OPTIONAL_LIBS = ("pyarrow",)  # absent is a recorded value (it changes pandas' str backend, so it is an equal pin)
# installer tooling: present or not, it never runs in the cell loop (recorded with the platform dists)
INSTALLER_DISTS = frozenset({"pip", "setuptools", "wheel", "uv", "pythscribe"})
LOCK_DEFAULT = REPO / "plans" / "d1repro" / "requirements.lock"
# the non-determinism control (d1_policy.CONTROL_CELLS names its cells): a set of strings iterated in hash order
CONTROL_ID = P.CONTROL_ID
CONTROL_SRC = (
    "def k(x: str) -> str:\n"
    "    s = {'alpha', 'beta', 'gamma', 'delta', 'epsilon', 'zeta', 'eta', 'theta', 'iota', 'kappa',\n"
    "         'lambda', 'mu', 'nu', 'xi', 'omicron', 'pi', 'rho', 'sigma', 'tau', 'upsilon', x}\n"
    "    out = ''\n"
    "    for t in s:\n"
    "        out += t[:2]\n"
    "    return out"
)
CONTROL_DATA = P.CONTROL_DATA


def cli_argv(module: str) -> list[str]:
    """The argv prefix that runs `module.main(argv)` of this directory in a fresh interpreter."""
    boot = (f"import sys; sys.path.insert(0, {str(HERE)!r}); import {module} as M; "
            "raise SystemExit(M.main(sys.argv[1:]))")
    return [sys.executable, "-s", "-c", boot]


def lf_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


# ------------------------------------------------------------------------------------------------ parent
def child_env(seed: str | None, unpin: set[str], harness: dict | None = None) -> dict:
    """The run's environment: d1_policy's whitelist over this process's environment (the child imports this
    checkout's package, whatever else is installed; an inherited prebuilt-only switch or engine tunable is never
    passed on; fault-injection controls are, and are recorded)."""
    h = {"PYTHONPATH": str(REPO)}
    if os.environ.get("PYTHSCRIBE_PYTHS"):
        h["PYTHSCRIBE_PYTHS"] = os.environ["PYTHSCRIBE_PYTHS"]
    h.update(harness or {})
    env, _ = P.child_environment(os.environ.copy(), seed, unpin, h)
    return env


def removed_names(seed: str | None, unpin: set[str]) -> list[str]:
    return P.child_environment(os.environ.copy(), seed, unpin, {})[1]


def parent(args) -> int:
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    unpin = set(args.unpin or [])
    known = {n for n, (r, _) in P.ENV.items() if r in ("pin", "seed")}
    bad = unpin - known
    if bad:
        print(f"d1_runner: unknown pin(s) {sorted(bad)}; known: {sorted(known)}", file=sys.stderr)
        return 2
    run_dir = Path(tempfile.mkdtemp(prefix="d1r-", dir=args.cache_base))
    try:
        seed = None if SEED_PIN in unpin else str(args.seed)
        env = child_env(seed, unpin, {"PYTHSCRIBE_CACHE": str(run_dir / "cache"),
                                      "PYTHS_CACHE_DIR": str(run_dir / "pyths-cache"),
                                      FALLBACK_LOG_ENV: str(run_dir / "fallback.log")})
        (run_dir / "removed_names.json").write_text(json.dumps(removed_names(seed, unpin)), encoding="utf-8")
        cmd = [*cli_argv("d1_runner"), "--child", "--out", str(out), "--label",
               args.label, "--run-dir", str(run_dir), "--seed", str(args.seed)]
        if args.lock:
            cmd += ["--lock", str(Path(args.lock).resolve())]
        for p in sorted(unpin):
            cmd += ["--unpin", p]
        for p in args.only or []:
            cmd += ["--only", p]
        if args.progress:
            cmd.append("--progress")
        # every fallback the engine's authority admits is logged (one line each) to the run's own file, so the
        # child can count them per cell; the lines are then forwarded to an inherited log (the pip suite's guard)
        inherited = os.environ.get(FALLBACK_LOG_ENV)
        rc = subprocess.call(cmd, env=env, cwd=str(REPO))
        own = run_dir / "fallback.log"
        if inherited and own.is_file():
            with open(inherited, "ab") as fh:
                fh.write(own.read_bytes())
        return rc
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


# ------------------------------------------------------------------------------------------------ child
FP_PROBE_F64 = ((5e-324, "/", 2.0), (2.2250738585072014e-308, "/", 2.0), (5e-324, "*", 1.0), (1.0, "/", 3.0),
                (-1.0, "/", 3.0), (1.0, "+", 2.0 ** -53), (-1.0, "-", 2.0 ** -53), (1e308, "*", 10.0),
                (0.1, "+", 0.2), (1.0, "-", 1.0))


def fp_probe() -> dict:
    """Bit patterns of operations whose results depend on the floating-point environment: rounding mode
    (ties, direction), flush-to-zero (subnormal result) and denormals-are-zero (subnormal operand), through
    CPython floats, numpy float64 arrays (SIMD loops) and numpy float32."""
    import operator
    import struct

    import numpy as np

    ops = {"/": operator.truediv, "*": operator.mul, "+": operator.add, "-": operator.sub}
    py = [struct.pack(">d", ops[o](x, y)).hex() for x, o, y in FP_PROBE_F64]
    xs = np.array([x for x, _, _ in FP_PROBE_F64] * 4, dtype=np.float64)  # x4: long enough for the SIMD body
    ys = np.array([y for _, _, y in FP_PROBE_F64] * 4, dtype=np.float64)
    res = []
    for o in ("/", "*", "+", "-"):
        with np.errstate(all="ignore"):
            res.append(ops[o](xs, ys).view(np.uint64)[:len(FP_PROBE_F64)])
    n64 = ["%016x" % int(b) for r in res for b in r]
    with np.errstate(all="ignore"):
        f32 = (np.array([1e-45, 1.0, -1.0, 1.1754944e-38] * 8, dtype=np.float32)
               / np.array([2.0, 3.0, 3.0, 2.0] * 8, dtype=np.float32)).view(np.uint32)[:4]
    return {"python_f64": py, "numpy_f64": n64, "numpy_f32": ["%08x" % int(b) for b in f32]}


def dist_versions() -> dict:
    import importlib.metadata as md

    out = {}
    for d in md.distributions():
        name = (d.metadata["Name"] or "").lower().replace("_", "-")
        if name:
            out[name] = d.version
    return out


def read_lock(path: Path) -> dict:
    """{dist: version} of the lock's lines that apply to this platform (markers evaluated by `packaging` when it
    is installed; the lock's markers are `sys_platform == '...'` only, evaluated here otherwise)."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or "==" not in line:
            continue
        req, _, marker = line.partition(";")
        name, _, ver = req.strip().partition("==")
        marker = marker.strip()
        if marker:
            want = marker.replace(" ", "")
            if not want.startswith("sys_platform=="):
                raise ValueError(f"lock marker not understood: {marker!r}")
            if want.split("==", 1)[1].strip("'\"") != sys.platform:
                continue
        out[name.strip().lower().replace("_", "-")] = ver.strip()
    return out


def check_pins(args) -> tuple[dict, list[str]]:
    """Every pin's VALUE, as {name: {"value": ..., "rule": <d1_policy role>}}, and the list of pins that do not
    hold although they were requested (the child refuses to run on any)."""
    import locale
    import platform
    import random

    import numpy as np

    unpin = set(args.unpin or [])
    broken: list[str] = []
    pins: dict = {}

    def pin(name, value):
        role = P.role_of(name)
        if role is None:
            broken.append(f"pin {name} is not in d1_policy")
        pins[name] = {"value": value, "rule": role}

    # the environment: d1_policy's table, re-checked here (the parent built it from the same table)
    seed = os.environ.get(SEED_PIN)
    want_seed = None if SEED_PIN in unpin else str(args.seed)
    broken += P.env_violations(os.environ.copy(), unpin, want_seed)
    for name, value in P.env_pins(os.environ.copy(), unpin).items():
        pin(name, value)
    rn = Path(args.run_dir) / "removed_names.json"
    pin("env.removed_names", json.loads(rn.read_text(encoding="utf-8")) if rn.is_file() else "UNKNOWN")
    if SEED_PIN in unpin or seed is None:
        pin("seed.PYTHONHASHSEED", "UNPINNED")
    else:
        if not seed.isdigit():
            broken.append(f"PYTHONHASHSEED={seed!r} is not an explicit integer")
        pin("seed.PYTHONHASHSEED", seed)
    # the seed bound to behaviour: a str hash under this process's key (the comparator checks it against the seed)
    pin("seed.hash_probe", hash("d1repro hash-key probe"))
    pin("seed.hash_randomization_flag", sys.flags.hash_randomization)
    random.seed(0)
    np.random.seed(0)
    pin("seed.random", "random.seed(0); numpy.random.seed(0)")
    # the locale's MEANING: the C locale in-process for every category on every platform (the env spelling that
    # decided LC_CTYPE at start-up is recorded above, per platform)
    locale.setlocale(locale.LC_ALL, "C")
    cats = {n: locale.setlocale(getattr(locale, n)) for n in
            ("LC_CTYPE", "LC_COLLATE", "LC_TIME", "LC_MONETARY", "LC_NUMERIC")}
    pin("locale.categories", cats)
    if set(cats.values()) != {"C"}:
        broken.append(f"locale categories not C: {cats}")
    conv = locale.localeconv()
    pin("locale.conv", {k: conv[k] for k in sorted(conv)})
    pin("text.utf8_mode", sys.flags.utf8_mode)
    if "PYTHONUTF8" not in unpin and sys.flags.utf8_mode != 1:
        broken.append(f"utf8_mode={sys.flags.utf8_mode}")
    pin("text.filesystem_encoding", sys.getfilesystemencoding())
    pin("text.preferred_encoding", locale.getpreferredencoding(False))
    # runtime
    vi = sys.version_info
    pin("runtime.python", f"{vi.major}.{vi.minor}.{vi.micro}.{vi.releaselevel}.{vi.serial}")
    pin("runtime.implementation", sys.implementation.name)
    pin("runtime.build", sys.version)
    pin("runtime.float_repr_style", sys.float_repr_style)
    pin("runtime.float_info", repr(tuple(sys.float_info)))
    pin("runtime.maxunicode", sys.maxunicode)
    pin("runtime.byteorder", sys.byteorder)
    pin("runtime.int_max_str_digits", sys.get_int_max_str_digits())
    fl = sys.flags
    pin("runtime.flags", {k: int(getattr(fl, k)) for k in ("optimize", "dev_mode", "bytes_warning", "isolated",
                                                            "ignore_environment", "no_user_site", "safe_path",
                                                            "warn_default_encoding") if hasattr(fl, k)}
        | {"gil": int(getattr(sys, "_is_gil_enabled", lambda: True)())})
    if fl.optimize or fl.dev_mode:
        broken.append(f"interpreter flags optimize={fl.optimize} dev_mode={fl.dev_mode}")
    # the floating-point environment, numpy's error state, CPU features, thread pools, pandas options
    np.seterr(divide="warn", over="warn", under="ignore", invalid="warn")
    pin("fpenv.numpy_errstate", dict(sorted(np.geterr().items())))
    pin("fpenv.probe", fp_probe())
    try:
        from numpy._core import _multiarray_umath as mu
        feats = sorted(k for k, v in mu.__cpu_features__.items() if v)
        base = sorted(mu.__cpu_baseline__)
    except (ImportError, AttributeError):
        feats = base = "UNKNOWN"
    pin("cpu.numpy_features", feats)
    pin("cpu.numpy_baseline", base)
    import polars as pl
    pin("threads.polars", pl.thread_pool_size())
    try:
        import pyarrow as pa
        pa.set_cpu_count(1)
        pa.set_io_thread_count(1)
        pin("threads.pyarrow", [pa.cpu_count(), pa.io_thread_count()])
    except ImportError:
        pin("threads.pyarrow", "ABSENT")
    import pandas as pd
    opts = {}
    for o in ("future.infer_string", "compute.use_bottleneck", "compute.use_numexpr", "compute.use_numba",
              "mode.copy_on_write"):
        try:
            opts[o] = repr(pd.get_option(o))
        except Exception:  # an option this pandas does not have is a recorded absence
            opts[o] = "ABSENT"
    pin("options.pandas", opts)
    # imports: the versions the run imported (importlib.metadata), the full closure, and the lock
    dists = dist_versions()
    for lib in LIBS:
        v = dists.get(lib, "ABSENT")
        if v == "ABSENT" and lib not in OPTIONAL_LIBS:
            broken.append(f"{lib} not installed")
        pin(f"import.{lib}", v)
    for name, v in sorted(dists.items()):
        if name not in INSTALLER_DISTS and name not in P.PLATFORM_DISTS:
            pin(f"import.dist.{name}", v)
    pin("import.platform_dists", {n: dists[n] for n in sorted(dists) if n in P.PLATFORM_DISTS | INSTALLER_DISTS})
    if args.lock:
        lock = read_lock(Path(args.lock))
        have = {n: v for n, v in dists.items() if n not in INSTALLER_DISTS}
        diff = sorted(set(lock.items()) ^ set(have.items()))
        if diff:
            broken.append(f"installed distributions differ from the lock: {diff[:8]}")
        pin("import.lock", {"lock_sha256": lf_sha256(Path(args.lock)), "closure_matches": not diff})
    else:
        pin("import.lock", "NOT_USED")
    pkg_mod = importlib.import_module("pythscribe")
    pkg = Path(pkg_mod.__file__).resolve().parent
    pin("import.pythscribe", getattr(pkg_mod, "__version__", "UNKNOWN"))
    if pkg.parent != REPO:
        broken.append("pythscribe is not imported from this checkout")
    pin("import.pythscribe_from_checkout", pkg.parent == REPO)
    h = hashlib.sha256()
    for f in sorted(pkg.joinpath("data").glob("*.py")):
        h.update(f.name.encode() + b"\0" + f.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    pin("import.pythscribe.data_source_sha256", h.hexdigest())
    # compiler: the build-info stamp of the binary that ran (never typed), and the tree it came from
    pyths = os.environ.get("PYTHSCRIBE_PYTHS", "")
    stamp = "ABSENT"
    if pyths and Path(pyths).is_file():
        r = subprocess.run([pyths, "build-info"], capture_output=True, text=True)
        stamp = r.stdout.strip() if r.returncode == 0 else f"ERROR rc={r.returncode}"
    else:
        broken.append("PYTHSCRIBE_PYTHS is not a file")
    pin("compiler.build_info", stamp)

    def git(*a):
        r = subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else "UNKNOWN"

    pin("compiler.source_commit", git("rev-parse", "HEAD"))
    pin("compiler.tree_clean", git("status", "--porcelain", "--untracked-files=no") == "")
    # float and serialisation policy
    import d1_canon

    sc = d1_canon.selfcheck()
    if not sc["roundtrip_exact"]:
        broken.append("float policy self-check failed")
    pin("float.policy", sc)
    pin("serial.writer_sha256", lf_sha256(HERE / "d1_canon.py"))
    pin("serial.policy_sha256", lf_sha256(HERE / "d1_policy.py"))
    pin("serial.schema_sha256", lf_sha256(HERE / "d1_schema.py"))
    pin("serial.cdata_sha256", lf_sha256(HERE / "d1_cdata.py"))
    pin("serial.runner", RUNNER_VERSION)
    pin("serial.runner_sha256", lf_sha256(Path(__file__)))
    pin("engine.compiler_enabled", all(os.environ.get(n) is None for n in NO_COMPILE_ENV))
    pin("engine.observed", 'engine=wasm, fallback="raise" (control arm B: default fallback)')
    pin("engine.cache", "fresh per run (PYTHSCRIBE_CACHE in a new temp dir)"
        if Path(os.environ.get("PYTHSCRIBE_CACHE", "")).name == "cache" else "NOT FRESH")
    # platform: recorded, allowed to differ (the claim lists the platforms tested)
    pin("platform.sys_platform", sys.platform)
    pin("platform.machine", platform.machine())
    pin("platform.system", f"{platform.system()} {platform.release()}")
    # an observation that is absent (UNKNOWN / ERROR / NOT FRESH) is a refusal, never a value both sides share;
    # UNPINNED is the deliberate pin-removal control's record (the comparator refuses it)
    import d1_schema

    for name, p in sorted(pins.items()):
        s = d1_schema.sentinel(p["value"])
        if s and s != "UNPINNED":
            broken.append(f"pin {name} is {p['value']!r} (the observation is absent)")
        elif not s:  # every pin's value has the shape the policy requires of it, or the run does not start
            broken += P.pin_problems(name, p["value"])
    return pins, broken


def scrubber(run_dir: str, roots: list[str] | None = None, nt: bool | None = None):
    """Replace this run's host roots (the checkout, the run dir, temp, home, the interpreter prefixes, the
    compiler) by `<pathN>`, and normalise the separators of the path TAIL that follows a root (a Windows path and
    its POSIX twin then read the same). Nothing else in a message changes: a backslash outside a host path stays."""
    import re

    nt = (os.name == "nt") if nt is None else nt
    if roots is None:
        roots = [str(REPO), run_dir, tempfile.gettempdir(), os.path.expanduser("~"), sys.prefix, sys.base_prefix,
                 os.environ.get("PYTHSCRIBE_PYTHS", "")]
    norm = sorted({r.replace("\\", "/").rstrip("/") for r in roots if r and len(r) > 3}, key=len, reverse=True)
    pats = []
    for i, r in enumerate(norm):
        body = r"[\\/]+".join(re.escape(part) for part in r.split("/"))
        pats.append((re.compile(body + r"((?:[\\/]+[^\s'\"\\/:<>|*?]+)*[\\/]?)", re.I if nt else 0), f"<path{i}>"))

    def scrub(s: str) -> str:
        for p, rep in pats:
            s = p.sub(lambda m, rep=rep: rep + m.group(1).replace("\\", "/"), s)
        return s
    return scrub


def entries_for(kind: str) -> list[str]:
    """The engine entries a kernel kind admits (pinned to the engine's own registry by test_d1repro)."""
    return list(K1_ENTRIES) if kind == "K1" else list(K2_ENTRIES)


K1_ENTRIES = ("Series.map", "udf.series", "udf.polars", "udf.scalar")
K2_ENTRIES = ("engine.apply", "engine.apply.rows", "udf.polars.struct")


def to_pandas(d):
    import pandas as pd
    return d if isinstance(d, (pd.Series, pd.DataFrame)) else d.to_pandas()


def to_polars(d):
    import polars as pl
    # nan_to_null=False: a float NaN (with its payload) stays a NaN, never turns into a polars null
    return d if isinstance(d, (pl.Series, pl.DataFrame)) else pl.from_pandas(d, nan_to_null=False)


def prepare(entry: str, data):
    """The object the entry is handed (the dataset converted to the entry's library, once, deterministically)."""
    import polars as pl

    if entry in ("Series.map", "udf.series", "engine.apply", "engine.apply.rows", "Series.map[fallback=python]"):
        return to_pandas(data)
    if entry == "udf.polars":
        return to_polars(data)
    if entry == "udf.scalar":
        return to_pandas(data).tolist()  # Python scalars, as a caller passes them
    if entry == "udf.polars.struct":
        df = to_polars(data)
        return df.select(pl.struct(df.columns).alias("r")).to_series()
    raise ValueError(entry)


def drive(entry: str, fn, arg, wasm):
    """Run one engine entry on the prepared argument. Returns the entry's raw result."""
    if entry == "Series.map":
        return arg.map(fn, engine=wasm(fallback="raise"))
    if entry in ("udf.series", "udf.polars", "engine.apply.rows", "udf.polars.struct"):
        return wasm(fn, fallback="raise")(arg)
    if entry == "udf.scalar":
        u = wasm(fn, fallback="raise")
        return [u(v) for v in arg]
    if entry == "engine.apply":
        return arg.apply(fn, axis=1, engine=wasm(fallback="raise"))
    if entry == "Series.map[fallback=python]":
        return arg.map(fn, engine=wasm())
    raise ValueError(entry)


def exc_obs(e: BaseException, scrub) -> dict:
    """The exception graph of `e` (d1_canon), strings scrubbed of this run's host roots."""
    import d1_canon

    return d1_canon.exc_obs(e, scrub)


def cell_unobservable() -> list[str]:
    """The type names the writer met but could not observe exactly since the cell began (and reset)."""
    import d1_canon
    return sorted(set(d1_canon.take_unobservable()))


def input_digest(data) -> str:
    """sha256 of the input's canonical observation."""
    import d1_canon

    return hashlib.sha256(d1_canon.dump(d1_canon.observe(data)).encode()).hexdigest()


def cells_plan():
    """[(cell id, probe id, src, entry, dataset key)] in cell-id order, plus the corpus digest inputs."""
    import d1_corpus
    from d1_data import EDGE_FOR

    plan = []
    for p in d1_corpus.P:
        kind = "K2" if p["entry"] in ("apply", "polars_struct") else "K1"
        datasets = [p["data"]] + (list(EDGE_FOR.get(p["data"], ())) if kind == "K1" else [])
        for dk in datasets:
            for entry in entries_for(kind):
                plan.append((f"{p['id']}|{entry}|{dk}", p["id"], p["src"], entry, dk))
    for entry in P.CONTROL_ENTRIES:
        plan.append((f"{CONTROL_ID}|{entry}|{CONTROL_DATA}", CONTROL_ID, CONTROL_SRC, entry, CONTROL_DATA))
    ids = [c[0] for c in plan]
    assert len(ids) == len(set(ids)), "duplicate cell id"
    return sorted(plan)


def child(args) -> int:
    sys.path.insert(0, str(HERE))
    sys.set_int_max_str_digits(0)
    pins, broken = check_pins(args)
    if broken:
        print("d1_runner: REFUSED, pins do not hold: " + "; ".join(broken), file=sys.stderr)
        return 3
    import d1_canon
    import d1_data
    from pythscribe import wasm

    import d1_schema as S

    scrub = scrubber(args.run_dir)
    plan = cells_plan()
    if args.only:
        plan = [c for c in plan if any(c[0].startswith(p) for p in args.only)]
    # the inputs pin: the corpus (ids, entries, datasets, sources) and every dataset's canonical bytes
    corpus_sha = hashlib.sha256(d1_canon.dump([[c[0], c[2]] for c in plan]).encode()).hexdigest()
    d1_canon.take_unobservable()
    data_sha = {k: input_digest(v()) for k, v in sorted(d1_data.DATA.items())}
    if d1_canon.take_unobservable():
        print("d1_runner: REFUSED, a dataset holds a value the writer cannot observe exactly", file=sys.stderr)
        return 3
    pins["inputs.corpus_sha256"] = {"value": corpus_sha, "rule": "equal"}
    pins["inputs.datasets_sha256"] = {"value": hashlib.sha256(d1_canon.dump(data_sha).encode()).hexdigest(),
                                      "rule": "equal"}
    pins["inputs.only"] = {"value": sorted(args.only or []), "rule": "equal"}
    log = os.environ.get(FALLBACK_LOG_ENV)
    if not log:
        print(f"d1_runner: REFUSED, {FALLBACK_LOG_ENV} is not set (fallbacks could not be counted)", file=sys.stderr)
        return 3

    Path(log).touch()  # exists from the start: a missing log is never read as "no fallback"

    def fallbacks() -> int:
        with open(log, "rb") as fh:  # a log that vanished raises (the run fails), never counts 0
            return fh.read().count(b"\n")
    mods = Path(args.run_dir) / "mods"
    mods.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(mods))
    fns: dict = {}
    lines = []
    for n, (cid, pid, src, entry, dk) in enumerate(plan):
        d1_canon.take_unobservable()
        if pid not in fns:
            name = "k_" + hashlib.sha256(pid.encode()).hexdigest()[:16]
            (mods / f"{name}.py").write_text(src + "\n", encoding="utf-8")
            try:
                fns[pid] = ("ok", importlib.import_module(name).k, [])
            except BaseException as e:
                fns[pid] = ("load", exc_obs(e, scrub), d1_canon.take_unobservable())
        status, fn, load_unobs = fns[pid]
        base = {"entry": S.text(entry), "data": S.text(dk)}
        if status != "ok":
            kind, body = "cell.load_error", {"load_error": fn}
            unobs = list(load_unobs)  # the load error's own (the same observation in every cell of the kernel)
        else:
            try:  # the conversion to the entry's library is part of the cell (it raising is its observation)
                arg = prepare(entry, d1_data.DATA[dk]())
                digest = input_digest(arg)
                if d1_canon.take_unobservable():
                    raise RuntimeError(f"cell {cid}: the prepared input holds a value the writer cannot observe")
                ready = True
            except RuntimeError:
                raise
            except BaseException as e:
                kind, body, ready = "cell.input_error", {"input_error": exc_obs(e, scrub)}, False
            if ready:
                before = fallbacks()
                with warnings.catch_warnings(record=True) as w:
                    warnings.simplefilter("always")
                    try:
                        result = d1_canon.observe(drive(entry, fn, arg, wasm))
                    except BaseException as e:
                        result = exc_obs(e, scrub)
                kind = "cell.executed"
                warned = sorted({d1_canon.type_name(type(x.message)) for x in w})
                body = {"input_sha256": digest, "result": result, "n_warnings": len(warned),
                        "warnings": [S.text(x) for x in warned],
                        # calls that ran on the CPython oracle (the authority's log)
                        "fallbacks": fallbacks() - before}
            unobs = d1_canon.take_unobservable()
        # values the writer could not read exactly (comparator: RED)
        names = sorted(set(unobs))
        cell = S.make(kind, **base, **body, n_unobservable=len(names), unobservable=[S.text(x) for x in names])
        raw = d1_canon.dump(cell)
        probs = S.cell_problems(cid, raw.encode("utf-8"))
        if probs:  # the writer built a record its own grammar refuses: a harness bug, never an artifact
            print(f"d1_runner: FAILED, cell {cid} is not a valid record: {probs[:3]}", file=sys.stderr)
            return 4
        lines.append(cid + "\t" + raw + "\n")
        if args.progress and n % 200 == 0:
            print(f"[d1_runner] {n}/{len(plan)} {cid}", file=sys.stderr, flush=True)
    body = "".join(lines).encode("utf-8")
    out = Path(args.out)
    (out / f"{args.label}.cells").write_bytes(body)
    census: dict = {}
    n_unobs = 0
    for line in lines:
        raw = line.partition("\t")[2].encode()
        k = S.census_key(raw)  # the comparator recounts with the same key
        census[k] = census.get(k, 0) + 1
        n_unobs += bool(S.cell_unobservable(raw))
    controls = sorted(c[0] for c in plan if c[1] == CONTROL_ID)
    manifest = S.make("manifest", format=S.FORMAT, label=S.text(args.label), cells=len(lines),
                      n_outcomes=len(census), outcomes=[[S.text(k), census[k]] for k in sorted(census)],
                      cells_sha256=hashlib.sha256(body).hexdigest(),
                      n_control_cells=len(controls), control_cells=[S.text(c) for c in controls],
                      n_pins=len(pins),
                      pins=[S.pin(name, pins[name]["rule"], pins[name]["value"]) for name in sorted(pins)],
                      unobservable_cells=n_unobs)
    probs = S.manifest_problems(manifest)
    if probs:
        print(f"d1_runner: FAILED, the manifest is not a valid record: {probs[:3]}", file=sys.stderr)
        return 4
    (out / f"{args.label}.manifest.json").write_bytes(d1_canon.dump(manifest).encode("utf-8") + b"\n")
    print(f"D1RUN label={args.label} cells={len(lines)} pins={len(pins)} sha256={manifest['cells_sha256']}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--label", default=None)
    ap.add_argument("--unpin", action="append")
    ap.add_argument("--only", action="append")
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--run-dir")
    ap.add_argument("--progress", action="store_true")
    ap.add_argument("--lock", default=None, help="a requirements lock the installed closure must equal")
    ap.add_argument("--cache-base", default=None, help="parent dir of the run's fresh cache (default: the temp dir)")
    args = ap.parse_args(argv)
    if args.label is None:
        import platform
        args.label = f"{sys.platform}-{platform.machine().lower()}-seed{args.seed}"
    return child(args) if args.child else parent(args)

