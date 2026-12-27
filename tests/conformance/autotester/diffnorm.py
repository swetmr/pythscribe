"""Differential plumbing + by-design normalizers for the vendored autotester.

Vendored (adapted) from reference-app `experiments/pbt-ps/differential.py` — the
run/retry plumbing and the ONLY normalizers the conformance gate may apply,
all documented by-design PythScribe deviations:

  * d1        — whole-float/bool repr unification (`1.0` -> `1`) and set/dict
                INTERNAL order (JS number/object model)
  * set_order — same multiset, different sequence order
  * ulp       — transcendental last-bit (<= 4 ULP) differences (JS Math vs libm)

Anything else is a REAL divergence. CPython is the oracle — resolved via
PYTHS_ORACLE_PYTHON (e.g. "py -3.14"); in CI, actions/setup-python pins plain
"python" AS the oracle (docs/python-oracle-policy.md). Transcrypt's own
expected outputs are never consulted (the model<->model trap).
"""
from __future__ import annotations

import math
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import spawn as _spawn  # noqa: E402  (tests/conformance/spawn.py — the ONE capped spawner)

ROOT = Path(__file__).resolve().parents[3]
_EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
PYTHS = os.environ.get("PYTHS_BIN") or next(
    (str(p) for p in (ROOT / "target" / "release" / _EXE,
                      ROOT / "target" / "debug" / _EXE) if p.exists()),
    str(ROOT / "target" / "release" / _EXE),
)
ORACLE = _spawn.oracle_argv()   # THE quote-aware splitter (backslashes literal; quoted spaced paths)
TIMEOUT = int(os.environ.get("PS_TIMEOUT", "45"))
SENTINEL = "__PS_PASS__"

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_INFRA = re.compile(r"(EAGAIN|ENOMEM|cannot allocate|resource temporarily unavailable|"
                    r"ETXTBSY|being used by another process|Access is denied|"
                    r"spawn \w+ E|EBUSY|The process cannot access the file)", re.I)
RETRIES = int(os.environ.get("PS_RETRY", "2"))


def run(cmd, timeout=None, env=None):
    """Through the ONE capped spawner (tests/conformance/spawn.py): 1 GiB/process Job Object (or
    rlimit) + timeout, whole tree reaped. A timeout keeps this runner's historical contract
    (-9, "", "TIMEOUT"); the memory cap returns spawn.RESOURCE_RC and the output budget
    spawn.OUTPUT_RC (captured prefix kept), neither retried."""
    is_oracle = bool(cmd) and cmd[0] in ORACLE
    try:
        if is_oracle:  # r1-codex B2: the ONE attesting oracle spawner (spawn.run_oracle)
            rc, out, err = _spawn.run_oracle(cmd, env=env, timeout=timeout or TIMEOUT)
        else:
            rc, out, err = _spawn.run_capped(cmd, env=env, timeout=timeout or TIMEOUT)
    except OSError as exc:  # an unspawnable ORACLE is an oracle_error (exit 3), never a crash
        if not is_oracle:
            raise
        return _spawn.SPAWN_FAIL_RC, "", f"ORACLE SPAWN FAILED: {exc}"
    if rc == _spawn.TIMEOUT_RC:
        return -9, "", "TIMEOUT"
    return rc, out, err


def _is_infra(rc, stderr):
    if rc in (_spawn.RESOURCE_RC, _spawn.OUTPUT_RC):  # deterministic caps: never retried
        return False
    return rc == -9 or (rc != 0 and bool(_INFRA.search(stderr or "")))


def run_robust(cmd, timeout=None, env=None):
    rc, out, err = run(cmd, timeout=timeout, env=env)
    tries = 0
    while _is_infra(rc, err) and tries < RETRIES:
        tries += 1
        rc, out, err = run(cmd, timeout=timeout, env=env)
    return rc, out, err


def real_error(stderr):
    stderr = _ANSI.sub("", stderr or "")
    lines = [l.strip() for l in stderr.splitlines() if l.strip()]
    for l in lines:
        if re.search(r"(ReferenceError|TypeError|RangeError|SyntaxError|Error \[|is not a function|"
                     r"is not defined|Cannot read|error:|panicked|not supported|Unexpected|Expected|"
                     r"ERR_MODULE_NOT_FOUND|No such|Unsupported)", l):
            return l[:200]
    for l in lines:
        if "Node.js execution failed" not in l and "Node.js v" not in l:
            return l[:200]
    return (lines[-1] if lines else "")[:200]


def norm_out(s):
    return (s or "").replace("\r\n", "\n").strip()


_EVAL_NS = {"inf": math.inf, "nan": math.nan, "True": True, "False": False, "None": None}


def _lit(line):
    # eval (not ast.literal_eval) is deliberate: repr lines may contain inf/nan
    # (Names, not literals). Input is stdout of testlets THIS harness runs,
    # locally; builtins are stripped. Same contained pattern as the source
    # harness (experiments/pbt-ps).
    try:
        return ("ok", eval(line, {"__builtins__": {}}, dict(_EVAL_NS)))
    except Exception:
        return ("raw", line)


def _num_norm(v):
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        return ("s", v)
    if isinstance(v, (list, tuple)):
        return ("seq", tuple(_num_norm(x) for x in v))
    if isinstance(v, (set, frozenset)):
        return ("set", frozenset(_num_norm(x) for x in v))
    if isinstance(v, dict):
        return ("map", frozenset((_num_norm(k), _num_norm(val)) for k, val in v.items()))
    if isinstance(v, complex):
        return ("c", v.real, v.imag)
    return ("o", repr(v))


def _multiset(v):
    n = _num_norm(v)
    def rec(x):
        if isinstance(x, tuple) and x and x[0] == "seq":
            return ("seq", tuple(sorted((rec(e) for e in x[1]), key=repr)))
        return x
    return rec(n)


def _ulp_close(a, b, n=4):
    if not (isinstance(a, float) or isinstance(b, float)):
        return False
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return False
    if a == b:
        return True
    if math.isnan(a) or math.isnan(b) or math.isinf(a) or math.isinf(b):
        return False
    return abs(a - b) <= n * math.ulp(max(abs(a), abs(b)))


def _ulp_eq_rec(a, b):
    if isinstance(a, (int, float, bool)) and isinstance(b, (int, float, bool)):
        return float(a) == float(b) or _ulp_close(a, b)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_ulp_eq_rec(x, y) for x, y in zip(a, b))
    return a == b


def classify_line(cpy, ps):
    # Named rules (tests/conformance/normalise.py RULES); `--mutant normal:<rule>` disables one.
    try:
        from normalise import DISABLED
    except ImportError:  # standalone use outside the harness
        DISABLED = set()
    ka, va = _lit(cpy); kb, vb = _lit(ps)
    if ka == "ok" and kb == "ok":
        if "d1" not in DISABLED and _num_norm(va) == _num_norm(vb):
            return "d1"
        if "set_order" not in DISABLED and _multiset(va) == _multiset(vb):
            return "set_order"
        if "ulp" not in DISABLED and _ulp_eq_rec(va, vb):
            return "ulp"
        return "real"
    return "real"


EXAMPLES, EXAMPLE_CHARS = 3, 200


def classify_outputs(out_py, out_ps):
    """(category, examples) for two diverging outputs; category in d1|set_order|ulp|real."""
    a = norm_out(out_py).splitlines(); b = norm_out(out_ps).splitlines()
    if a and a[-1] == SENTINEL: a = a[:-1]
    if b and b[-1] == SENTINEL: b = b[:-1]
    cats = set(); examples = []
    for i in range(max(len(a), len(b))):
        av = a[i] if i < len(a) else "<none>"
        bv = b[i] if i < len(b) else "<none>"
        if av == bv:
            continue
        c = classify_line(av, bv)
        cats.add(c)
        if len(examples) < EXAMPLES:  # r2 S2: bounded count AND length (no output-sized detail)
            examples.append((i, av[:EXAMPLE_CHARS], bv[:EXAMPLE_CHARS], c))
    for sev in ("real", "set_order", "ulp", "d1"):
        if sev in cats:
            return sev, examples
    return "d1", examples
