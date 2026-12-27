"""The ONE policy authority of the reproducibility harness: what is pinned, with which role, on which platform.

The runner (d1_runner.py) produces VALUES; this module owns every RULE. The comparator (d1_compare.py) reads the
rule of a pin from here, never from the artifact, and refuses a manifest whose rule disagrees or that carries a pin
this module does not know.

Roles of a pin:
- `equal`      the claim's pins: compared by their value, which states the pin's MEANING (an effective locale,
               a version, a policy id), never a platform's spelling of how it was obtained;
- `seed`       an explicit integer, deliberately varied between runs (PYTHONHASHSEED);
- `hash-of-seed` a value derived from the seed by the process (the hash probe): equal exactly when the seeds are;
- `recorded`   per platform (platform, build string, CPU features, the locale's env spelling): present on both
               sides and never UNPINNED, not compared;
- `fault`      a deliberate fault-injection control: preserved into the run, recorded, and compared (two
               artifacts produced under different faults are not the same experiment).

Shape of a pin (`PIN_SHAPES`): every pin has the shape its value must have (a sha256, a version, an integer in a
range, a map with exactly these keys); `pin_problems(name, value)` checks it. The runner refuses to start on a pin
whose value has another shape and the comparator refuses a manifest that holds one, so `None`, `""`, `{}` or `[]`
in the place of an observation is RED on the pin itself.

The environment authority (`ENV`): every variable the package, the compiler or a governed library family can read
is classified here. `child_environment()` builds the run's environment from it (a whitelist, not a blacklist), and
`env_violations()` is the child's re-check of the same table.
"""
from __future__ import annotations

import os
import re

# ------------------------------------------------------------------------------------------- environment
# role -> meaning
#   pin       set to the value given (per platform when a dict {"posix": v, "nt": v}; None = not set there)
#   absent    removed by the parent; the child refuses if present (a tunable that changes bytes)
#   fault     preserved from the parent, recorded as a `fault` pin (ABSENT when unset)
#   harness   set by the runner itself for the run (paths of the run; identity pinned elsewhere)
#   tool-path preserved, not recorded by value (process start-up and tool resolution; the tools' identities are
#             pinned by `compiler.build_info` and `runtime.*`)
#   seed      the hash seed (`seed` role)
ENV: dict[str, tuple[str, object]] = {
    # pinned
    "PYTHONHASHSEED": ("seed", None),
    "PYTHONUTF8": ("pin", "1"),
    "TZ": ("pin", "UTC"),
    "POLARS_MAX_THREADS": ("pin", "1"),
    "OMP_NUM_THREADS": ("pin", "1"),
    "OPENBLAS_NUM_THREADS": ("pin", "1"),
    "MKL_NUM_THREADS": ("pin", "1"),
    "NUMEXPR_NUM_THREADS": ("pin", "1"),
    "RAYON_NUM_THREADS": ("pin", "1"),
    # the locale's env spelling: POSIX sets it (it decides LC_CTYPE at start-up, `_Py_SetLocaleFromEnv`); the
    # Windows CRT does not read it. Its MEANING (the effective categories) is the `locale.*` equal pins.
    "LC_ALL": ("pin", {"posix": "C.UTF-8", "nt": None}),
    "LANG": ("pin", {"posix": "C.UTF-8", "nt": None}),
    # tunables that change bytes: never inherited
    "PYTHSCRIBE_ENGINE_CHUNK_ROWS": ("absent", None),
    "PYTHSCRIBE_MODE": ("absent", None),
    "PYTHSCRIBE_FUEL": ("absent", None),
    "PYTHSCRIBE_NO_JIT": ("absent", None),
    "PYTHSCRIBE_DISABLE_ARTIFACTS": ("absent", None),
    "PYTHSCRIBE_RUNTIME_DIR": ("absent", None),
    "PYTHSCRIBE_LAUNCHER_PROBE": ("absent", None),
    "PYTHSCRIBE_EMBED_BINARY": ("absent", None),
    "PYTHSCRIBE_REQUIRE_EMBED": ("absent", None),
    "PYTHSCRIBE_REQUIRE_ORACLE": ("absent", None),
    "PYTHSCRIBE_REPRO_ARTIFACT_DIR": ("absent", None),
    "PYTHS_WASM_OPT": ("absent", None),
    "PYTHS_NO_CACHE": ("absent", None),
    "PYTHS_NODE": ("absent", None),
    "PYTHS_BIN": ("absent", None),
    "PYTHS_ORACLE_PYTHON": ("absent", None),
    "PYTHS_PROD_EXEC_PROFILE_DIR": ("absent", None),
    "PYTHS_REGEN_RESERVED_NAMES": ("absent", None),
    "PYTHS_REGEN_RUNTIME_MAPS": ("absent", None),
    "PYTHS_TEST_DRIVEREL_OVERRIDE": ("absent", None),
    "PYTHS_TEST_FWD_UNC_OVERRIDE": ("absent", None),
    "PYTHS_TEST_REL_OVERRIDE": ("absent", None),
    "PYTHS_BUILD_COMMIT": ("absent", None),
    "PYTHS_BUILD_DIRTY": ("absent", None),
    "ADMISSION_DELTA_LIST": ("absent", None),
    "ADMISSION_DUMP_OUT": ("absent", None),
    "NO_COLOR": ("absent", None),
    "PYTHONOPTIMIZE": ("absent", None),
    "PYTHONDEVMODE": ("absent", None),
    "PYTHONWARNINGS": ("absent", None),
    "PYTHONINTMAXSTRDIGITS": ("absent", None),
    "PYTHONIOENCODING": ("absent", None),
    "PYTHONSTARTUP": ("absent", None),
    "PYTHONHOME": ("absent", None),
    "PYTHONSAFEPATH": ("absent", None),
    "PYTHONNODEBUGRANGES": ("absent", None),
    "PYTHONCOERCECLOCALE": ("absent", None),
    "PYTHONLEGACYWINDOWSFSENCODING": ("absent", None),
    "PYTHONLEGACYWINDOWSSTDIO": ("absent", None),
    "PYTHONMALLOC": ("absent", None),
    "PYTHON_GIL": ("absent", None),
    "PYTHON_JIT": ("absent", None),
    "PYTHONUSERBASE": ("absent", None),
    "PYTHONNOUSERSITE": ("absent", None),
    "NPY_DISABLE_CPU_FEATURES": ("absent", None),
    "NPY_ENABLE_CPU_FEATURES": ("absent", None),
    "LANGUAGE": ("absent", None),
    # deliberate fault-injection controls (the `PYTHSCRIBE_TEST_FAULT` + `_KEEP` contract): preserved, recorded
    "PYTHSCRIBE_TEST_FAULT": ("fault", None),
    "PYTHSCRIBE_TEST_FAULT_KEEP": ("fault", None),
    "PYTHSCRIBE_TEST_COMPILER_FAULT": ("fault", None),
    "PYTHS_TEST_INJECT_HOST_IMPORT": ("fault", None),
    "PYTHS_SRE_FAULT_SELECTOR": ("fault", None),
    # set by the runner for the run
    "PYTHONPATH": ("harness", None),
    "PYTHSCRIBE_CACHE": ("harness", None),
    "PYTHS_CACHE_DIR": ("harness", None),
    "PYTHSCRIBE_TEST_FALLBACK_LOG": ("harness", None),
    "PYTHSCRIBE_PYTHS": ("harness", None),
    # process start-up and tool resolution (values are host paths)
    "PATH": ("tool-path", None),
    "PATHEXT": ("tool-path", None),
    "HOME": ("tool-path", None),
    "USERPROFILE": ("tool-path", None),
    "LOCALAPPDATA": ("tool-path", None),
    "XDG_CACHE_HOME": ("tool-path", None),
}
# names that look like env names in the scanned sources but are not variables (a constant's own name)
NOT_ENV = frozenset({"PYTHS_NODE_ENV"})
# every inherited variable in these families that ENV does not classify is removed from the run
GOVERNED_PREFIXES = ("PYTHON", "PYTHS", "POLARS_", "NPY_", "NUMPY_", "PANDAS_", "ARROW_", "PYARROW_", "OMP_",
                     "MKL_", "OPENBLAS_", "NUMEXPR_", "RAYON_", "WASMTIME_", "CRANELIFT_", "LC_", "GOTO",
                     "BLIS_", "VECLIB_")
GOVERNED_NAMES = frozenset({"LANG", "LANGUAGE", "TZ", "TZDIR", "NO_COLOR"})


def os_key(os_name: str | None = None) -> str:
    return "nt" if (os_name or os.name) == "nt" else "posix"


def pin_value(name: str, os_name: str | None = None):
    role, v = ENV[name]
    assert role == "pin", name
    return v[os_key(os_name)] if isinstance(v, dict) else v


def governed(name: str) -> bool:
    up = name.upper()  # Windows env names are case-insensitive
    return up in GOVERNED_NAMES or up.startswith(GOVERNED_PREFIXES)


def child_environment(parent: dict, seed: str | None, unpin: set[str], harness: dict,
                      os_name: str | None = None) -> tuple[dict, list[str]]:
    """The run's environment from the parent's: governed names only as ENV says; everything else (SYSTEMROOT,
    TEMP, ...) kept. Returns (env, names removed). `unpin` removes a pin (the pin-removal control)."""
    env: dict = {}
    removed: list[str] = []
    for k, v in parent.items():
        role = ENV.get(k, ("governed" if governed(k) else "free", None))[0]
        if role in ("fault", "tool-path", "free"):
            env[k] = v
        else:
            removed.append(k)
    for name, (role, _) in ENV.items():
        if name in unpin:
            env.pop(name, None)
        elif role == "pin":
            v = pin_value(name, os_name)
            if v is None:
                env.pop(name, None)
            else:
                env[name] = v
        elif role == "seed" and seed is not None:
            env[name] = seed
    env.update(harness)
    return env, sorted(set(removed) - set(harness) - {n for n, (r, _) in ENV.items() if r in ("pin", "seed", "harness")})


def env_violations(environ: dict, unpin: set[str], seed: str | None, os_name: str | None = None) -> list[str]:
    """The child's re-check of the table (names only in the messages: values may be host paths)."""
    bad = []
    for name, (role, _) in ENV.items():
        have = environ.get(name)
        if name in unpin:
            if have is not None:
                bad.append(f"env.{name} is set although its pin was removed")
        elif role == "pin":
            want = pin_value(name, os_name)
            if have != want:
                bad.append(f"env.{name}={have!r} (want {want!r})")
        elif role == "seed":
            if have != seed:
                bad.append(f"env.{name}={have!r} (want {seed!r})")
        elif role == "absent" and have is not None:
            bad.append(f"env.{name} is set (a byte-affecting tunable; the run removes it)")
    stray = sorted(k for k in environ if governed(k) and k not in ENV)
    if stray:
        bad.append(f"unclassified governed variable(s) set: {stray}")
    return bad


def env_pins(environ: dict, unpin: set[str], os_name: str | None = None) -> dict:
    """The env part of the manifest: {pin name: value} (the role is `role_of(name)`)."""
    out = {}
    for name, (role, _) in sorted(ENV.items()):
        if role == "pin":
            out[f"env.{name}"] = "UNPINNED" if name in unpin else environ.get(name, "ABSENT")
        elif role == "fault":
            out[f"env.{name}"] = environ.get(name, "ABSENT")
    out["env.absent"] = sorted(n for n, (r, _) in ENV.items() if r == "absent")
    out["env.governed_prefixes"] = sorted(GOVERNED_PREFIXES) + sorted(GOVERNED_NAMES)
    return out


# ------------------------------------------------------------------------------------------- pins
# every pin the manifest may carry, with its role (prefix entries end with '*')
PIN_ROLES: dict[str, str] = {
    "seed.PYTHONHASHSEED": "seed",
    "seed.hash_probe": "hash-of-seed",
    "seed.hash_randomization_flag": "recorded",
    "seed.random": "equal",
    "env.absent": "equal",
    "env.governed_prefixes": "equal",
    "env.removed_names": "recorded",
    "env.LC_ALL": "recorded",
    "env.LANG": "recorded",
    "locale.categories": "equal",
    "locale.conv": "equal",
    "text.utf8_mode": "equal",
    "text.filesystem_encoding": "equal",
    "text.preferred_encoding": "equal",
    "runtime.python": "equal",
    "runtime.implementation": "equal",
    "runtime.build": "recorded",
    "runtime.float_repr_style": "equal",
    "runtime.float_info": "equal",
    "runtime.maxunicode": "equal",
    "runtime.byteorder": "equal",
    "runtime.int_max_str_digits": "equal",
    "runtime.flags": "equal",
    "fpenv.probe": "equal",
    "fpenv.numpy_errstate": "equal",
    "cpu.numpy_features": "recorded",
    "cpu.numpy_baseline": "recorded",
    "threads.polars": "equal",
    "threads.pyarrow": "equal",
    "options.pandas": "equal",
    "import.pandas": "equal",
    "import.polars": "equal",
    "import.numpy": "equal",
    "import.pyarrow": "equal",
    "import.wasmtime": "equal",
    "import.pythscribe": "equal",
    "import.dist.*": "equal",
    "import.lock": "equal",
    "import.platform_dists": "recorded",
    "import.pythscribe.data_source_sha256": "equal",
    "import.pythscribe_from_checkout": "equal",
    "engine.compiler_enabled": "equal",
    "compiler.build_info": "equal",
    "compiler.source_commit": "equal",
    "compiler.tree_clean": "recorded",
    "float.policy": "equal",
    "serial.writer_sha256": "equal",
    "serial.policy_sha256": "equal",
    "serial.schema_sha256": "equal",
    "serial.cdata_sha256": "equal",
    "serial.runner": "equal",
    "serial.runner_sha256": "equal",
    "engine.observed": "equal",
    "engine.cache": "equal",
    "inputs.corpus_sha256": "equal",
    "inputs.datasets_sha256": "equal",
    "inputs.only": "equal",
    "platform.sys_platform": "recorded",
    "platform.machine": "recorded",
    "platform.system": "recorded",
}
for _n, (_r, _) in ENV.items():
    if _r == "pin" and f"env.{_n}" not in PIN_ROLES:
        PIN_ROLES[f"env.{_n}"] = "equal"
    elif _r == "fault":
        PIN_ROLES[f"env.{_n}"] = "fault"
# the pins every manifest must carry (a dist pin set is open-ended: covered by `import.lock` + the prefix)
REQUIRED_PINS = tuple(sorted(n for n in PIN_ROLES if not n.endswith("*")))
# platform-dependent distributions (a lock entry with an environment marker): recorded, not compared
PLATFORM_DISTS = frozenset({"colorama"})


# ------------------------------------------------------------------------------------------- pin shapes
# shape := ("re", pattern)                       a str matching the pattern in full
#          ("int", lo, hi) | ("bool",) | ("const", value)
#          ("list", shape, min, max)             a list of min..max items (max None: unbounded)
#          ("map", {key: shape})                 a dict with EXACTLY these keys
#          ("mapof", key shape, value shape, min) a dict of at least `min` entries
#          ("or", shape, ...)
_SHA = ("re", r"[0-9a-f]{64}")
_VERSION = ("re", r"[0-9]+(\.[0-9A-Za-z]+)*([+.-][0-9A-Za-z.]+)*")
_NAME = ("re", r"\S(.*\S)?")  # non-empty, no surrounding blanks
_ENVNAME = ("re", r"[A-Za-z_][A-Za-z0-9_]*")
_ABSENT = ("const", "ABSENT")
_HEX16, _HEX8 = ("re", r"[0-9a-f]{16}"), ("re", r"[0-9a-f]{8}")
_I64 = ("int", -2 ** 63, 2 ** 63 - 1)
_ERR = ("re", r"ignore|warn|raise|call|print|log")
PIN_SHAPES: dict[str, tuple] = {
    "seed.PYTHONHASHSEED": ("re", r"0|[1-9][0-9]*"),
    "seed.hash_probe": _I64,
    "seed.hash_randomization_flag": ("int", 0, 1),
    "seed.random": ("const", "random.seed(0); numpy.random.seed(0)"),
    "env.absent": ("list", _ENVNAME, 1, None),
    "env.governed_prefixes": ("list", _ENVNAME, 1, None),
    "env.removed_names": ("list", ("re", r"[^=\x00]+"), 0, None),
    "locale.categories": ("map", {k: _NAME for k in ("LC_CTYPE", "LC_COLLATE", "LC_TIME", "LC_MONETARY", "LC_NUMERIC")}),
    "locale.conv": ("mapof", _ENVNAME, ("or", ("re", r".*"), ("int", -1, 2 ** 31), ("list", ("int", -1, 2 ** 31), 0, None)), 10),
    "text.utf8_mode": ("int", 0, 1),
    "text.filesystem_encoding": _NAME,
    "text.preferred_encoding": _NAME,
    "runtime.python": ("re", r"[0-9]+\.[0-9]+\.[0-9]+\.(alpha|beta|candidate|final)\.[0-9]+"),
    "runtime.implementation": ("re", r"[a-z]+"),
    "runtime.build": ("re", r"[0-9]+\.[0-9]+\.[0-9]+\S* .+"),
    "runtime.float_repr_style": ("re", r"short|legacy"),
    "runtime.float_info": ("re", r"\(.+\)"),
    "runtime.maxunicode": ("const", 0x10FFFF),
    "runtime.byteorder": ("re", r"little|big"),
    "runtime.int_max_str_digits": ("int", 0, 2 ** 31),
    "runtime.flags": ("mapof", ("re", r"[a-z_]+"), ("int", 0, 9), 3),
    "fpenv.probe": ("map", {"python_f64": ("list", _HEX16, 10, 10), "numpy_f64": ("list", _HEX16, 40, 40),
                            "numpy_f32": ("list", _HEX8, 4, 4)}),
    "fpenv.numpy_errstate": ("map", {"divide": _ERR, "over": _ERR, "under": _ERR, "invalid": _ERR}),
    "cpu.numpy_features": ("list", ("re", r"[A-Za-z0-9_]+"), 1, None),
    "cpu.numpy_baseline": ("list", ("re", r"[A-Za-z0-9_]+"), 1, None),
    "threads.polars": ("int", 1, 4096),
    "threads.pyarrow": ("or", _ABSENT, ("list", ("int", 1, 4096), 2, 2)),
    "options.pandas": ("mapof", ("re", r"[a-z_.]+"), _NAME, 5),
    "import.pandas": _VERSION,
    "import.polars": _VERSION,
    "import.numpy": _VERSION,
    "import.pyarrow": ("or", _ABSENT, _VERSION),
    "import.wasmtime": _VERSION,
    "import.pythscribe": _VERSION,
    "import.dist.*": _VERSION,
    "import.lock": ("or", ("const", "NOT_USED"), ("map", {"lock_sha256": _SHA, "closure_matches": ("const", True)})),
    "import.platform_dists": ("mapof", _NAME, _VERSION, 0),
    "import.pythscribe.data_source_sha256": _SHA,
    "import.pythscribe_from_checkout": ("const", True),
    "engine.compiler_enabled": ("const", True),
    "compiler.build_info": ("re", r"\{.*\"commit\":\"[0-9a-f]{40}\".*\}"),
    "compiler.source_commit": ("re", r"[0-9a-f]{40}"),
    "compiler.tree_clean": ("bool",),
    "float.policy": ("map", {"policy": ("re", r"exact-storage/v[0-9]+"), "patterns": ("int", 1, 10 ** 6),
                             "roundtrip_exact": ("const", True)}),
    "serial.writer_sha256": _SHA,
    "serial.policy_sha256": _SHA,
    "serial.schema_sha256": _SHA,
    "serial.cdata_sha256": _SHA,
    "serial.runner": ("re", r"d1repro-runner/[0-9]+"),
    "serial.runner_sha256": _SHA,
    "engine.observed": _NAME,
    "engine.cache": _NAME,
    "inputs.corpus_sha256": _SHA,
    "inputs.datasets_sha256": _SHA,
    "inputs.only": ("list", _NAME, 0, None),
    "platform.sys_platform": ("re", r"[a-z0-9]+"),
    "platform.machine": ("re", r"[A-Za-z0-9_]+"),
    "platform.system": _NAME,
}
for _n, (_r, _v) in ENV.items():
    if _r == "pin":
        _vals = sorted({x for x in (_v.values() if isinstance(_v, dict) else [_v]) if x is not None})
        PIN_SHAPES[f"env.{_n}"] = ("or", *[("const", x) for x in _vals], *([_ABSENT] if isinstance(_v, dict) else []))
    elif _r == "fault":
        PIN_SHAPES[f"env.{_n}"] = ("or", _ABSENT, ("re", r".+"))
assert set(PIN_SHAPES) == set(PIN_ROLES), sorted(set(PIN_SHAPES) ^ set(PIN_ROLES))


def shape_problems(shape: tuple, v, where: str) -> list[str]:
    kind = shape[0]
    if kind == "re":
        ok = type(v) is str and re.fullmatch(shape[1], v, re.S) is not None
        return [] if ok else [f"{where}: {v!r:.60} is not a str matching {shape[1]!r:.60}"]
    if kind == "int":
        ok = type(v) is int and shape[1] <= v <= shape[2]
        return [] if ok else [f"{where}: {v!r:.60} is not an int in [{shape[1]}, {shape[2]}]"]
    if kind == "bool":
        return [] if type(v) is bool else [f"{where}: {v!r:.60} is not a bool"]
    if kind == "const":
        return [] if type(v) is type(shape[1]) and v == shape[1] else [f"{where}: {v!r:.60} is not {shape[1]!r:.60}"]
    if kind == "list":
        if type(v) is not list or len(v) < shape[2] or (shape[3] is not None and len(v) > shape[3]):
            return [f"{where}: {v!r:.60} is not a list of {shape[2]}..{shape[3]} item(s)"]
        return [p for i, x in enumerate(v) for p in shape_problems(shape[1], x, f"{where}[{i}]")]
    if kind == "map":
        if type(v) is not dict or set(v) != set(shape[1]):
            return [f"{where}: {v!r:.60} is not a map with exactly the keys {sorted(shape[1])}"]
        return [p for k in sorted(v) for p in shape_problems(shape[1][k], v[k], f"{where}.{k}")]
    if kind == "mapof":
        if type(v) is not dict or len(v) < shape[3]:
            return [f"{where}: {v!r:.60} is not a map of at least {shape[3]} entr(ies)"]
        return [p for k in sorted(v, key=repr) for p in shape_problems(shape[1], k, f"{where} key")
                + shape_problems(shape[2], v[k], f"{where}.{k}")]
    if kind == "or":
        return [] if any(not shape_problems(alt, v, where) for alt in shape[1:]) else [
            f"{where}: {v!r:.60} has none of the pin's {len(shape) - 1} admitted shapes"]
    raise ValueError(f"unknown shape {kind!r}")


def shape_of(name: str) -> tuple | None:
    if name in PIN_SHAPES:
        return PIN_SHAPES[name]
    for k, sh in PIN_SHAPES.items():
        if k.endswith("*") and name.startswith(k[:-1]):
            return sh
    return None


def pin_problems(name: str, value) -> list[str]:
    """[] when the pin's value has the shape the policy requires; otherwise why not."""
    sh = shape_of(name)
    if sh is None:
        return [f"pin {name}: not in the policy (d1_policy.PIN_SHAPES)"]
    return shape_problems(sh, value, f"pin {name}")


def role_of(name: str) -> str | None:
    if name in PIN_ROLES:
        return PIN_ROLES[name]
    for k, r in PIN_ROLES.items():
        if k.endswith("*") and name.startswith(k[:-1]):
            return r
    return None


# ------------------------------------------------------------------------------------------- controls
# The non-determinism control: one kernel iterating a `set` of strings, through every element entry and through
# the default (CPython-fallback) path. Every artifact must carry every one of these cells, executed.
CONTROL_ID = "ctl.nondet_set"
CONTROL_DATA = "tiers"
CONTROL_ENTRIES = ("Series.map", "udf.series", "udf.polars", "udf.scalar", "Series.map[fallback=python]")
ARM_B = "|Series.map[fallback=python]|"
CONTROL_CELLS = tuple(sorted(f"{CONTROL_ID}|{e}|{CONTROL_DATA}" for e in CONTROL_ENTRIES))
