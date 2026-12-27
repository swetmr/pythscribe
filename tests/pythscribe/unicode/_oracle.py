"""The A.4-U oracle harness (spec 25-09-26-lib-full-unicode-strings, plan MU0 0.3 + 0.5).

- `require_oracle(ok, what)`: THE skip -> fail flip of this spec. It is `conftest.gate` (one predicate,
  PYTHSCRIBE_REQUIRE_ORACLE), so a required oracle that is missing is a FAILURE in the pip gate and release.sh
  (both export the variable) and a named skip in a developer's partial environment. No test of this spec calls
  `pytest.skip` directly (asserted by test_ucd_pin.py::test_no_bare_skip_in_the_unicode_tests).
- The CPython side: `find_interpreter(minor, exact)` + `run_python`; the promoted evidence generators
  (`cpython_expectations` = evidence/differential/gen_expect.py, `ucd_check.ctx_corpus` = gen_ctx.py).
- The host side: `pyths compile` + node / Bun / Deno, one process per program, a timeout on every child
  (<= 60 s), at most 4 children at a time (`run_parallel`).

PYTHSCRIBE_UNICODE_HIDE_ORACLES (test-only): a comma list of oracles to treat as absent ("3.14", "3.12", "node",
...). It exists so V-U1's REQUIRE_ORACLE control can prove the flip; it can only turn a required run RED.
"""
from __future__ import annotations

import functools
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import conftest

REPO = Path(__file__).resolve().parents[3]
UCD_TOOLS = REPO / "tools" / "ucd"
if str(UCD_TOOLS) not in sys.path:
    sys.path.insert(0, str(UCD_TOOLS))
import ucd_check  # noqa: E402,F401  (re-exported: ctx_corpus is the promoted gen_ctx.py)
import ucd_ref  # noqa: E402

SPEC = "spec 25-09-26-lib-full-unicode-strings"


def _load_pin():
    spec = importlib.util.spec_from_file_location("_unicode_pin", REPO / "pythscribe" / "_pin.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PIN = _load_pin()
PINNED_PYTHON = PIN.SEMANTICS_PIN["python"]          # "3.14.7"
HIDE_ENV = "PYTHSCRIBE_UNICODE_HIDE_ORACLES"
CHILD_TIMEOUT = 60
MAX_PARALLEL = 4
RUNTIME_SRC = REPO / "runtime" / "src"


def _oracle_env_module():
    spec = importlib.util.spec_from_file_location("_unicode_oracle_python", REPO / "tests" / "differential" / "oracle_python.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_ORACLE_ENV = _oracle_env_module()


def hidden(name: str) -> bool:
    return name in {x.strip() for x in os.environ.get(HIDE_ENV, "").split(",") if x.strip()}


def require_oracle(ok: bool, what: str) -> None:
    """The ONE skip -> fail flip (validation 'Required oracles'): fail under PYTHSCRIBE_REQUIRE_ORACLE=1, else skip."""
    conftest.gate(ok, f"{what} [{SPEC} required oracle]")


def child_env(extra: dict | None = None) -> dict:
    env = _ORACLE_ENV.oracle_env()          # PYTHONHASHSEED pinned last (the oracle ENV authority)
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    env.pop(HIDE_ENV, None)
    if extra:
        env.update(extra)
    return env


@functools.lru_cache(maxsize=None)
def _probe(cmd: tuple) -> str | None:
    try:
        r = subprocess.run([*cmd, "-c", "import platform; print(platform.python_version())"], capture_output=True,
                           text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _oracles_module():
    spec = importlib.util.spec_from_file_location("_unicode_oracles", REPO / "scripts" / "provision_oracles.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# scripts/provision_oracles.py: the ONE authority for the oracle versions (review r1 B2 + D1) -- PINS (Bun / Deno),
# CPYTHON_PINS (every minor at its EXACT patch), and the layout of a provisioned oracle root.
ORACLES = _oracles_module()
assert ORACLES.CPYTHON_PINS["3.14"] == PINNED_PYTHON, "provision_oracles.CPYTHON_PINS['3.14'] != SEMANTICS_PIN python"


def interpreter_candidates(minor: str) -> list[tuple]:
    """Where CPython `minor` may come from. Under PYTHSCRIBE_ORACLE_ROOT (the pip gate exports it) ONLY the provisioned
    interpreter -- never an ambient one; otherwise the running interpreter, the Windows launcher `py -X.Y`, or
    `pythonX.Y` on PATH."""
    root = os.environ.get(ORACLES.ORACLE_ROOT_ENV)
    if root:
        return [(str(ORACLES.cpython_exe(Path(root), minor)),)]
    cands = []
    if "%d.%d" % sys.version_info[:2] == minor:
        cands.append((sys.executable,))
    if shutil.which("py"):
        cands.append(("py", f"-{minor}"))
    w = shutil.which(f"python{minor}")
    if w:
        cands.append((w,))
    return cands


def find_interpreter(minor: str) -> list[str] | None:
    """The command of CPython `minor` at its PINNED patch (ORACLES.CPYTHON_PINS), verified by running it. An interpreter
    at another patch is never accepted: the oracle is the pinned build, not "some 3.12"."""
    want = ORACLES.CPYTHON_PINS.get(minor)
    if want is None or hidden(minor):
        return None
    for c in interpreter_candidates(minor):
        if _probe(c) == want:
            return list(c)
    return None


def oracle(minor: str = "3.14") -> list[str]:
    """A REQUIRED interpreter: CPython `minor` at its exact pinned patch (3.14.7 for the pin)."""
    cmd = find_interpreter(minor)
    want = ORACLES.CPYTHON_PINS.get(minor, "?")
    require_oracle(cmd is not None,
                   f"CPython {want} (the pinned {minor}) is not available: provision it with `python "
                   f"scripts/provision_oracles.py --venv DIR` and set {ORACLES.ORACLE_ROOT_ENV}=DIR/oracles, or "
                   f"install exactly {want} as `py -{minor}`")
    return cmd


def run_python(cmd, args, *, input_text=None, timeout=CHILD_TIMEOUT, env=None, cwd=None):
    return subprocess.run([*cmd, *args], input=input_text, capture_output=True, text=True, encoding="utf-8",
                          timeout=timeout, env=child_env(env), cwd=cwd or REPO)


# ------------------------------------------------------------------ gen_expect.py, promoted (the node sweep's input)
GEN_EXPECT = r'''
import json, sys, unicodedata
MAX = 0x110000
preds = ["isalpha", "isdigit", "isdecimal", "isnumeric", "isalnum", "isspace",
         "isupper", "islower", "istitle", "isprintable", "isidentifier"]
maps = ["lower", "upper", "casefold", "title", "capitalize", "swapcase"]
P = {p: [] for p in preds}; M = {m: {} for m in maps}; N = {f: {} for f in ("NFC", "NFD", "NFKC", "NFKD")}
for cp in range(MAX):
    ch = chr(cp)
    for p in preds:
        if getattr(ch, p)():
            P[p].append(cp)
    for m in maps:
        r = getattr(ch, m)()
        if r != ch:
            M[m][cp] = [ord(c) for c in r]
    for f in N:
        r = unicodedata.normalize(f, ch)
        if r != ch:
            N[f][cp] = [ord(c) for c in r]
json.dump({"version": sys.version.split()[0], "ucd": unicodedata.unidata_version,
           "preds": {p: len(v) for p, v in P.items()}, "maps": {m: len(v) for m, v in M.items()},
           "norm": {f: len(v) for f, v in N.items()}}, sys.stdout)
'''


def cpython_expectations(cmd) -> dict:
    """The per-cp expectation COUNTS of the pinned oracle (gen_expect.py, promoted; MU1's JS decoder sweep reads the
    full form)."""
    r = run_python(cmd, ["-c", GEN_EXPECT], timeout=180)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# ------------------------------------------------------------------ the host side
HOSTS = ("node", "bun", "deno")


def pyths_bin() -> str:
    cand = os.environ.get("PYTHSCRIBE_PYTHS") or ""
    if not cand:
        for p in (REPO / "target" / "release" / "pyths.exe", REPO / "target" / "release" / "pyths"):
            if p.is_file():
                cand = str(p)
                break
    cand = cand or shutil.which("pyths") or ""
    require_oracle(bool(cand) and Path(cand).is_file() and not hidden("pyths"),
                   "the `pyths` compiler (set PYTHSCRIBE_PYTHS or build target/release/pyths)")
    return cand


JS_HOSTS = ORACLES                     # PINS: the Bun / Deno versions (review r1 B2)


@functools.lru_cache(maxsize=None)
def host_version(host: str, exe: str) -> str | None:
    return JS_HOSTS.installed_version(host, exe)


def host_problem(host: str, exe: str | None) -> str | None:
    """Why `exe` is not the required `host` oracle (None = it is): absent, or (Bun / Deno) not the pinned version --
    the strict-xfail rows pin Bun 1.3.14's measured drift, so another build would misread as an XPASS or a new value."""
    if exe is None:
        return f"the JS host `{host}` is not on PATH"
    want = JS_HOSTS.PINS.get(host)
    if want is not None:
        got = host_version(host, exe)
        if got != want:
            return (f"the JS host `{host}` at {exe} is version {got!r}, not the pinned {want} "
                    f"(scripts/provision_oracles.py provisions it; the pip gate prepends it to PATH)")
    return None


def host_cmd(host: str) -> list[str]:
    exe = None if hidden(host) else shutil.which(host)
    why = host_problem(host, exe)
    require_oracle(why is None, why or "")
    if host == "deno":
        return [exe, "run", "--allow-read", "--allow-env", "--quiet"]
    return [exe]


_IMPORT_RES = (
    # #534 C6: the link prologue and the never-inline runtime modules (crm/<f>, crm_link, refused)
    (re.compile(r'(import\s+|from\s+)["\']pyths-runtime/(crm/[a-z0-9_]+|crm_link|refused)["\']'),
     lambda m: f'{m.group(1)}"{(RUNTIME_SRC / (m.group(2) + ".js")).as_uri()}"'),
    (re.compile(r'from\s+["\']pyths-runtime/stdlib/([A-Za-z0-9_]+)["\']'),
     lambda m: f'from "{(RUNTIME_SRC / "stdlib" / (m.group(1) + ".js")).as_uri()}"'),
    (re.compile(r'from\s+["\']pyths-runtime/asyncio["\']'), lambda m: f'from "{(RUNTIME_SRC / "asyncio.js").as_uri()}"'),
    (re.compile(r'from\s+["\']pyths-runtime(?:/react)?["\']'), lambda m: f'from "{(RUNTIME_SRC / "index.js").as_uri()}"'),
)


def compile_program(src: str, workdir: Path, name: str) -> Path:
    """`pyths compile` one program against the SHIPPED runtime (runtime/src, unmodified); the returned .mjs imports
    the runtime by file URL. A compile failure raises CompileError (the row then reports it as its outcome)."""
    ps = workdir / f"{name}.ps"
    ps.write_text(src, encoding="utf-8", newline="\n")
    r = subprocess.run([pyths_bin(), "compile", str(ps)], capture_output=True, text=True, encoding="utf-8",
                       timeout=CHILD_TIMEOUT, env=os.environ | {"PYTHS_NO_CACHE": "1"})
    js = ps.with_suffix(".js")
    if r.returncode != 0 or not js.is_file():
        raise CompileError((r.stderr or r.stdout).strip()[-2000:])
    text = js.read_text(encoding="utf-8")
    for rx, fn in _IMPORT_RES:
        text = rx.sub(fn, text)
    mjs = workdir / f"{name}.run.mjs"
    mjs.write_text(text, encoding="utf-8", newline="\n")
    return mjs


class CompileError(RuntimeError):
    pass


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def compile_outcome(e: CompileError) -> tuple:
    """A compile refusal as a deterministic, comparable row OUTCOME: ("compile", the first `error:` line, ANSI-free).
    The shipped compiler refusing a program (e.g. an unsupported stdlib name, refused at compile time by design) is a
    LOUD result a row can pin -- never a harness crash that hides the row's value."""
    lines = [_ANSI.sub("", ln).strip() for ln in str(e).splitlines()]
    first = next((ln for ln in lines if ln.startswith("error:")), next((ln for ln in lines if ln), ""))
    return ("compile", first)


def run_host(host: str, mjs: Path, prefix=(), timeout=CHILD_TIMEOUT):
    return subprocess.run([*host_cmd(host), *prefix, str(mjs)], capture_output=True, text=True, encoding="utf-8",
                          errors="surrogateescape", timeout=timeout, cwd=mjs.parent)


def run_parallel(fn, items, workers=MAX_PARALLEL):
    """Run `fn(item)` for every item with at most MAX_PARALLEL children alive (the validation process caps)."""
    with ThreadPoolExecutor(max_workers=min(workers, MAX_PARALLEL)) as ex:
        return list(ex.map(fn, items))


def scratch_dir(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=f"pyths_unicode_{prefix}_"))


# ------------------------------------------------------------------ the program shape (CPython and pyths alike)
# Every value crosses as JSON built from code points, so no row's result depends on `repr` of a str (D-S6), on the
# host's stdout encoding, or on a lone surrogate surviving console output.
PRELUDE = '''import json

def _u_enc(x):
    if isinstance(x, bool):
        return ["b", x]
    if x is None:
        return ["n"]
    if isinstance(x, str):
        return ["s", [ord(c) for c in x]]
    if isinstance(x, list) or isinstance(x, tuple):
        return ["l", [_u_enc(v) for v in x]]
    return ["r", [ord(c) for c in repr(x)]]

def _u_run(f):
    try:
        return ["ok", _u_enc(f())]
    except Exception as e:
        return ["err", type(e).__name__, [ord(c) for c in str(e)]]

def _u_run1(f, s):
    try:
        return ["ok", _u_enc(f(s))]
    except Exception as e:
        return ["err", type(e).__name__, [ord(c) for c in str(e)]]

def _u_s(cps):
    return "".join([chr(c) for c in cps])

_u_rows = []
'''
EPILOGUE = "\nprint(json.dumps(_u_rows))\n"


def row_program(rows) -> str:
    """rows: [(setup_lines, expr)] -> a program printing one JSON list (one outcome per row)."""
    parts = [PRELUDE]
    for i, (setup, expr) in enumerate(rows):
        body = "".join(f"    {line}\n" for line in setup) + f"    return {expr}\n"
        parts.append(f"def _u_row_{i}():\n{body}\n_u_rows.append(_u_run(_u_row_{i}))\n")
    parts.append(EPILOGUE)
    return "".join(parts)


def decode(v):
    """The JSON outcome -> a comparable Python value (strings rebuilt from code points)."""
    if v[0] == "ok":
        return ("ok", _dec(v[1]))
    return ("err", v[1], "".join(map(chr, v[2])))


def _dec(x):
    tag = x[0]
    if tag == "s" or tag == "r":
        return (tag, "".join(map(chr, x[1])))
    if tag == "l":
        return ("l", tuple(_dec(v) for v in x[1]))
    if tag == "b":
        return ("b", x[1])
    return ("n",)


def last_json_line(stdout: str):
    lines = [ln for ln in stdout.splitlines() if ln.strip().startswith("[")]
    if not lines:
        raise ValueError(f"no JSON result line in output: {stdout[-500:]!r}")
    return json.loads(lines[-1])


def run_rows_cpython(cmd, rows, workdir: Path, name: str):
    """The live CPython 3.14.7 outcome of each row (the program run as plain Python)."""
    py = workdir / f"{name}.py"
    py.write_text(row_program(rows), encoding="utf-8", newline="\n")
    r = run_python(cmd, ["-W", "ignore", str(py)], timeout=CHILD_TIMEOUT)
    if r.returncode != 0:
        raise RuntimeError(f"CPython failed on {name}: {r.stderr[-2000:]}")
    return [decode(v) for v in last_json_line(r.stdout)]


def run_rows_host(host, rows, workdir: Path, name: str, prefix=()):
    """The shipped runtime's outcome of each row on `host` (one compile, one host process). A compile failure or a
    crashed process gives every row the outcome ("harness", reason)."""
    try:
        mjs = compile_program(row_program(rows), workdir, f"{name}_{host}")
    except CompileError as e:
        if len(rows) == 1:
            return [compile_outcome(e)], ""
        return _run_rows_isolating_refusals(host, rows, workdir, name, prefix)
    try:
        r = run_host(host, mjs, prefix)
    except subprocess.TimeoutExpired:
        return [("harness", f"{host} timed out after {CHILD_TIMEOUT}s")] * len(rows), ""
    try:
        return [decode(v) for v in last_json_line(r.stdout)], r.stderr
    except (ValueError, json.JSONDecodeError):
        return [("harness", f"{host} exit {r.returncode}: {(r.stderr or r.stdout)[-1500:]}")] * len(rows), r.stderr


def _run_rows_isolating_refusals(host, rows, workdir: Path, name: str, prefix=()):
    """The grouped program did not compile: one row's compile refusal must not turn every other row of the group into
    a harness failure (review of the main merge: `re.error` / `decimal.InvalidOperation`, now refused at compile time,
    hid 18 + 2 SPOT rows). Each row is compiled ALONE to find the refused ones -- each gets its own compile outcome --
    and the remaining rows run again as ONE group program (their group context kept)."""
    refused = {}
    for i, row in enumerate(rows):
        try:
            compile_program(row_program([row]), workdir, f"{name}_{host}_r{i}")
        except CompileError as e:
            refused[i] = compile_outcome(e)
    keep = [i for i in range(len(rows)) if i not in refused]
    if not refused:      # no row is refused alone: the group itself does not compile -- report it on every row
        try:
            compile_program(row_program(rows), workdir, f"{name}_{host}")
        except CompileError as e:
            return [("harness", f"group compile error: {e}")] * len(rows), ""
    outs, err = (run_rows_host(host, [rows[i] for i in keep], workdir, f"{name}_k", prefix) if keep else ([], ""))
    merged = dict(zip(keep, outs))
    merged.update(refused)
    return [merged[i] for i in range(len(rows))], err


def show(o) -> str:
    """A short, ASCII-safe rendering of an outcome for failure messages and xfail reasons."""
    return ascii(o)[:400]
