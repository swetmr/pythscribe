"""diffkit core: cases, lanes, the id protocol, results files, the main-vs-head comparator (PLAN_DIFFKIT.md §3).

ONE rule per class (RCA_diffkit.md M1a-M1c):
  identity   a case id is unique at generation (`collect`), at output parsing (`parse_side`) and at results loading
             (`load_results`); a duplicate anywhere fails closed.
  domain     every verdict is over the UNION of both sides' (id, lane) keys; a key missing on either side is RED;
             an empty domain (0 cases, 0 records, 0 executed) is RED.
  equality   ONLY `sweep_judge.compare` / `equal` (exact on every field); a harness failure (program error, missing,
             duplicate, not compiled) is its own observation and equals only the identical failure (`same`).
  execution  (round 2, RCA_diffkit.md R2-M1/M2) a case is EXECUTED on a side only when that side printed exactly one
             observation line AND, after it, exactly one execution MARKER (`dk!<id>`, a statement after the case's
             show line); every executed observation carries `proc`, the side's PROCESS outcome (`ok`, or the
             normalized exit status + first error line). Silence is never an observation: a case without its marker
             is NOT EXECUTED and RED, a value pin can never match it, and a late crash (`proc` != ok) differs from
             CPython. The only pin that can stand for a non-execution is a declared REFUSAL with its exact message.
  routed     (relprep3) the `routed` lane's mirror of the `wasm` lane's `<not-compiled>`: a case the data engine did
             not ROUTE to the CPython oracle for a version reason is `<not-routed>`, a non-execution (`_routed_head`).
"""
from __future__ import annotations

import ast
import dataclasses
import hashlib
import importlib.util
import json
import ntpath
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

HERE = Path(__file__).resolve().parent
DIFF_DIR = HERE.parent
REPO = HERE.parents[2]
TESTS = REPO / "tests"
for _p in (str(TESTS), str(TESTS / "conformance")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import spawn  # noqa: E402 -- tests/conformance/spawn.py: THE capped spawn (#561)
import sweep_judge as J  # noqa: E402 -- THE shared exact judge (nanprop close-out); never forked

LANES = ("compile", "run", "wasm", "routed")
# the lanes that are CPython importing the tree's `pythscribe` (their programs are Python, run by the oracle interpreter)
PY_LANES = ("wasm", "routed")
NOT_ROUTED = "<not-routed>"
CPYTHON = "cpython"
PREFIX = "dk|"
MARK = "dk!"  # the execution marker: printed by the statement AFTER a case's show line (R2-M1)
UNCAUGHT = "dk?"  # an error a Python side survived, as CPython reported it on stderr (unraisable / thread): R3-M1
PROC_OK = "ok"
EXECUTED_KINDS = ("value", "raise")
REFUSED = "<refused>"
COV_WORK_MARKER = "WORK"  # in a per-work-directory coverage directory: the work directory's path
# the stages a side can fail at (`run_side`'s failure text is `<stage> rc=<n>: <first error line>`)
STAGES = ("cpython", "wasm", "routed", "pyths run", "pyths compile", "rewire", "node")
EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
TIMEOUT = int(os.environ.get("DIFFKIT_PROGRAM_TIMEOUT", "300"))
OUT_LIMIT = 256 << 20
JOBS = spawn.MAX_JOBS

# the builtin classes the JS lane names by identity (`_SJ_TYPES`; the same table as n569's r8 sweep, so the ported
# example observes exactly what it did)
JS_TYPE_NAMES = ["int", "float", "bool", "str", "bytes", "complex", "tuple", "list", "dict", "set", "frozenset",
                 "type(None)", "TypeError", "ValueError", "ZeroDivisionError", "OverflowError", "AttributeError",
                 "NameError", "IndexError", "KeyError", "RecursionError", "ArithmeticError", "LookupError",
                 "Exception", "RuntimeError", "UnboundLocalError", "NotImplementedError", "AssertionError"]


class DiffkitError(SystemExit):
    """A fail-closed stop: the message names the broken invariant; exit status 1."""

    def __init__(self, msg: str):
        super().__init__(f"[diffkit] FAIL CLOSED: {msg}")
        self.msg = msg


# ================================================================================================= cases
@dataclasses.dataclass(frozen=True)
class Pin:
    """A lane's KNOWN divergence: the reason and the EXACT observation the lane must still produce."""
    reason: str
    obs: dict


@dataclasses.dataclass(frozen=True)
class Case:
    """One generated (or corpus) row. `expr` is observed (`lambda: (expr)`) after `setup` on every lane in `lanes`.
    Cases sharing a `group` (and its setup) run in ONE program per lane; `group=None` is a program of its own.
    `wasm` names the setup's top-level kernels the `wasm` lane decorates `@wasm(fallback="raise")`."""
    id: str
    expr: str
    setup: str = ""
    lanes: tuple = ("compile",)
    pins: dict = dataclasses.field(default_factory=dict)
    group: str | None = None
    wasm: tuple = ()
    label: str = ""


_ID_RE = re.compile(r"^[A-Za-z0-9_.:\-\[\]=+*/%<>!&|^~(),@ '\"]+$")


def case(id: str, expr: str, setup: str = "", lanes: Sequence[str] = ("compile",), pins: dict | None = None,
         group: str | None = None, wasm: Sequence[str] = (), label: str = "") -> Case:
    """THE constructor generators call (validates eagerly; `collect` validates the whole space)."""
    ps = {}
    for lane, p in (pins or {}).items():
        if isinstance(p, Pin):
            ps[lane] = p
        elif isinstance(p, dict) and set(p) == {"reason", "obs"}:
            ps[lane] = Pin(p["reason"], p["obs"])
        else:
            raise DiffkitError(f"case {id!r}: pin for lane {lane!r} must be Pin(reason, obs) / {{reason, obs}}")
    return Case(id, expr, setup, tuple(lanes), ps, group, tuple(wasm), label or expr)


def collect(cases: Iterable[Case], source: str = "<generator>") -> list[Case]:
    """The validated case space: every id unique and printable, every lane known, every pin reasoned and exact,
    every group one setup. An EMPTY space fails closed (C2: nothing generated is nothing validated)."""
    out, seen, dup, setups = [], set(), [], {}
    for c in cases:
        if not isinstance(c, Case):
            raise DiffkitError(f"{source}: cases() yielded {type(c).__name__}, not diffkit.Case")
        if not c.id or not _ID_RE.match(c.id) or "\t" in c.id or "\n" in c.id:
            raise DiffkitError(f"{source}: case id {c.id!r} is empty or holds a tab / newline / unprintable")
        if c.id in seen:
            dup.append(c.id)
        seen.add(c.id)
        if not c.lanes or any(l not in LANES for l in c.lanes) or len(set(c.lanes)) != len(c.lanes):
            raise DiffkitError(f"{source}: case {c.id}: lanes {c.lanes!r} must be a non-empty subset of {LANES}")
        if ("wasm" in c.lanes) != bool(c.wasm):
            raise DiffkitError(f"{source}: case {c.id}: the wasm lane needs `wasm=(kernel names)` and only it")
        for lane, p in c.pins.items():
            if lane not in c.lanes:
                raise DiffkitError(f"{source}: case {c.id}: pin on lane {lane!r}, which the case does not run")
            if not isinstance(p.reason, str) or not p.reason.strip():
                raise DiffkitError(f"{source}: case {c.id}: the pin on {lane} has no reason")
            if not isinstance(p.obs, dict) or "kind" not in p.obs:
                raise DiffkitError(f"{source}: case {c.id}: the pin on {lane} has no exact observation")
            why = pin_error(p.obs)
            if why:
                raise DiffkitError(f"{source}: case {c.id}: the pin on {lane}: {why}")
        if c.group is not None:
            if setups.setdefault(c.group, c.setup) != c.setup:
                raise DiffkitError(f"{source}: group {c.group!r} holds two different setups")
        out.append(c)
    if dup:
        raise DiffkitError(f"{source}: duplicate case ids {sorted(set(dup))[:5]} (of {len(dup)}): the case space "
                           f"fails closed (n569 r7: a non-unique key overwrites rows)")
    if not out:
        raise DiffkitError(f"{source}: the case space is EMPTY (n569 r8: zero cases validate nothing)")
    return out


def is_refusal(obs: dict) -> bool:
    return obs.get("kind") == REFUSED


def pin_error(obs: dict) -> str | None:
    """Why a pin's observation is not a legal pin (None = legal). R2-M1: a pin names an EXECUTED outcome (`value` /
    `raise`, with `proc` absent or `ok`: a pin never declares a process failure) or an explicitly declared REFUSAL
    `{"kind": "<refused>", "stage": <a stage>, "message": <the exact first error line>}`. A harness observation
    (`<program error>`, `<missing>`, ..) is never a pin: non-execution is not an outcome."""
    k = obs.get("kind")
    if k in EXECUTED_KINDS:
        if obs.get("proc", PROC_OK) != PROC_OK:
            return f"a value pin declares a process failure ({obs.get('proc')!r}); a pin names only an executed outcome"
        return None
    if k == REFUSED:
        if set(obs) != {"kind", "stage", "message"} or obs["stage"] not in STAGES or not isinstance(obs["message"], str) \
                or not obs["message"].strip():
            return f"a refusal pin must be exactly {{kind, stage in {STAGES}, message (non-empty)}}: {obs!r}"
        return None
    return (f"kind {k!r} is not pinnable: a pin names an executed outcome (value / raise) or a declared refusal "
            f"({REFUSED!r} + stage + exact message); a non-execution never matches a pin")


def load_generator(path: str | Path) -> tuple[str, list[Case]]:
    """A generator module (`cases()` yielding diffkit.Case) by file path -> (name, the validated space)."""
    p = Path(path).resolve()
    if not p.is_file():
        raise DiffkitError(f"generator {path} does not exist")
    name = f"diffkit_gen_{p.stem}"
    spec = importlib.util.spec_from_file_location(name, p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    if not callable(getattr(mod, "cases", None)):
        raise DiffkitError(f"generator {path} defines no cases()")
    return p.stem, collect(mod.cases(), str(path))


def corpus_cases(repo: Path = REPO, node: str = "node") -> tuple[list[Case], list[str]]:
    """The corpus rows, loaded ONLY through `run.mjs --list-rows` (its MANIFEST ratchet is the one loader).
    Each row is its own program (as run.mjs runs it) on the `compile` lane (the lane run.mjs runs). A `_skip` row
    (cannot run at all; run.mjs re-verifies it) is returned in the second list, never silently."""
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "rows.json"
        r = subprocess.run([node, str(repo / "tests" / "differential" / "run.mjs"), "--list-rows", str(out)],
                           capture_output=True, text=True, encoding="utf-8", timeout=600)
        if r.returncode != 0:
            raise DiffkitError(f"run.mjs --list-rows failed (rc {r.returncode}): {(r.stderr or r.stdout)[-2000:]}")
        rows = json.loads(out.read_text(encoding="utf-8"))["rows"]
    cs, skipped = [], []
    for row in rows:
        if "_skip" in row:
            skipped.append(row["id"])
            continue
        # a row committed by `diffkit commit` names its lanes; every other row runs the lane run.mjs runs
        lanes = tuple(row.get("lanes", ("compile",)))
        cs.append(Case(f"corpus:{row['id']}", row["expr"], row.get("_setup", ""), lanes, {}, None, (),
                       f"{row['_corpus']} {row['id']}"))
    return collect(cs, "corpus (run.mjs --list-rows)"), skipped


def groups_of(cases: Sequence[Case]) -> list[list[Case]]:
    """Programs: one per group (in first-appearance order), one per ungrouped case."""
    order, by = [], {}
    for c in cases:
        k = ("g", c.group) if c.group is not None else ("c", c.id)
        if k not in by:
            by[k] = []
            order.append(k)
        by[k].append(c)
    return [by[k] for k in order]


# ================================================================================================= programs
def _user_classes(src: str) -> list[str]:
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    return [n.name for n in tree.body if isinstance(n, ast.ClassDef)]


def js_types(setup: str) -> str:
    ents = [f"'builtins.{t if t != 'type(None)' else 'NoneType'}': {t}" for t in JS_TYPE_NAMES]
    ents += [f"'__main__.{c}': {c}" for c in _user_classes(setup)]
    return "_SJ_TYPES = {" + ", ".join(ents) + "}\n"


def show_line(c: Case) -> str:
    """THE spelling of a case in every program: the judge's zero-arity show over `lambda: (expr)` (no value of
    the case crosses any harness container; nanprop r8-r10), then the EXECUTION MARKER statement (R2-M1): it runs
    only after the show line returned, so a case is executed only when both its line and its marker were printed."""
    return (f"_sj_show0({chr(10) + PREFIX + c.id!r}, lambda: ({c.expr}))\n"
            f"print({chr(10) + MARK + c.id!r}, flush=True)\n")


# Every protocol line starts on a FRESH line: the id the toolkit hands the observer begins with a newline, so a program
# whose own output ends without one (`print(x, end='')`) cannot swallow it. The program's OWN stdout (everything but
# the protocol lines) is a judged record of its own, `<first case id>#stdout`, per side: run.mjs compares a row's whole
# stdout, and so does the toolkit (a case observation never carries it, so a print never moves a value's verdict).
STDOUT_SUFFIX = "#stdout"
_PROTO_RE = re.compile("\n(?:" + re.escape(PREFIX) + "|" + re.escape(MARK) + "|" + re.escape(UNCAUGHT) + ")[^\n]*\n?")


def program_stdout(out: str) -> str:
    return _PROTO_RE.sub("", out or "")


def with_stdout(cases: Sequence[Case]) -> list[Case]:
    """The cases plus one stdout record per program (group), on every lane of the group, in a fixed order."""
    out = list(cases)
    for g in groups_of(cases):
        lanes = tuple(l for l in LANES if any(l in c.lanes for c in g))
        # a program every case of which DECLARES the same refusal on a lane is that refused program: its stdout record
        # carries the refusal (matched against the program's process outcome, exactly), else it would be RED forever
        pins = {}
        for l in lanes:
            ps = [c.pins.get(l) for c in g if l in c.lanes]
            if ps and all(p is not None and is_refusal(p.obs) and p.obs == ps[0].obs for p in ps):
                pins[l] = Pin(ps[0].reason, ps[0].obs)
        out.append(Case(g[0].id + STDOUT_SUFFIX, "", g[0].setup, lanes, pins, None, (), f"stdout of the program of {g[0].id}"))
    return out


def _py_head(repo: Path) -> str:
    return ("import json as _dk_json, sys as _dk_sys\n"
            f"_dk_sys.path.insert(0, {str(TESTS)!r})\n"
            "import sweep_judge as _SJ\n"
            "_dk_sys.path.pop(0)\n"
            "def _sj_show0(cid, f):\n    print(cid + '\\t' + _dk_json.dumps(_SJ.observe_call(f, refs=[])), flush=True)\n"
            # R3-M1: NO unraisable / thread hook is installed: CPython's own default hooks (C code that runs in every
            # phase, interpreter finalization included) write each report to stderr, which `run_side` judges
            )


def _wasm_head(repo: Path) -> str:
    # the Python-side lane: the tree's pythscribe, the row's kernels decorated @wasm(fallback="raise"); a call that
    # did not run compiled (the decorator's own resolution record) is `<not-compiled>`, never a pass
    return ("import json as _dk_json, sys as _dk_sys\n"
            f"_dk_sys.path.insert(0, {str(TESTS)!r})\n"
            "import sweep_judge as _SJ\n"
            "_dk_sys.path.pop(0)\n"
            f"_dk_sys.path.insert(0, {str(repo)!r})\n"
            "from pythscribe import wasm\n"
            "from pythscribe import decorators as _dk_D\n"
            "_dk_sys.path.pop(0)\n"
            "def _sj_show0(cid, f):\n"
            "    _dk_D._tls.last = None\n"
            "    o = _SJ.observe_call(f, refs=[])\n"
            "    rec = _dk_D.last_record() or {}\n"
            "    if rec.get('lane') != 'wasm':\n"
            "        o = {'kind': '<not-compiled>', 'detail': 'lane=' + repr(rec.get('lane')) + ' reason=' + repr(rec.get('reason'))}\n"
            "    print(cid + '\\t' + _dk_json.dumps(o), flush=True)\n")  # R3-M1: no hook (see `_py_head`)


def _routed_head(repo: Path) -> str:
    """THE `routed` lane (relprep3, RCA_relprep3.md M2): CPython importing the tree's `pythscribe`, for rows whose
    subject is the data engine's ROUTE to the CPython oracle (`engine=wasm` on pandas / polars under a host-library
    version the engine does not support). The mirror image of the `wasm` lane's rule: there a call that did not run
    compiled is `<not-compiled>`; here a case counts only when, DURING the case,

      * the engine admitted at least one fallback (its own log: one line per admitted fallback, `FALLBACK_LOG_ENV`),
      * every admitted fallback's reason is a version reason (`engine.VERSION_REASONS`),
      * no call crossed into a compiled kernel (`batch_crossings` of every UDF the engine created for the case; the
        registry is emptied before each case, so each case's UDFs, counters and once-per-reason warning are its own),
      * a `WasmEngineFallbackWarning` was issued,

    and is otherwise `<not-routed>`: a non-execution (RED; no value pin can match it), never a pass. So a tree that
    raises instead of routing, a route that silently ran compiled and a row that never reached the engine are all
    RED. The setup tells the sides apart by `globals().get("_DK_ROUTED", False)` (only this head defines it) and
    spells each engine entry beside its engine="python" twin; everything else is the same program on both sides."""
    return ("import json as _dk_json, os as _dk_os, sys as _dk_sys, warnings as _dk_warnings\n"
            f"_dk_sys.path.insert(0, {str(TESTS)!r})\n"
            "import sweep_judge as _SJ\n"
            "_dk_sys.path.pop(0)\n"
            f"_dk_sys.path.insert(0, {str(repo)!r})\n"
            "from pythscribe import wasm\n"
            "from pythscribe import decorators as _dk_D\n"
            "from pythscribe.data import engine as _dk_E\n"
            "_dk_sys.path.pop(0)\n"
            "_DK_ROUTED = True\n"
            "_dk_log_path = _dk_os.path.abspath('dk_fallbacks.jsonl')\n"
            "_dk_os.environ[_dk_E.FALLBACK_LOG_ENV] = _dk_log_path\n"
            "def _dk_admitted():\n"
            "    if not _dk_os.path.isfile(_dk_log_path):\n"
            "        return []\n"
            "    with open(_dk_log_path, encoding='utf-8') as fh:\n"
            "        return [_dk_json.loads(ln)['reason'] for ln in fh if ln.strip()]\n"
            "def _dk_route_problem(reasons, warned):\n"
            "    version = tuple(getattr(_dk_E, 'VERSION_REASONS', ()))\n"
            "    crossings = 0\n"
            "    for per in list(_dk_E._UDFS.values()):\n"
            "        for u in list(per.values()):\n"
            "            crossings += u.batch_crossings\n"
            "    n = 0\n"
            "    for x in warned:\n"
            "        if issubclass(x.category, _dk_D.WasmEngineFallbackWarning):\n"
            "            n += 1\n"
            "    other = [r for r in reasons if r not in version]\n"
            "    if reasons and not other and crossings == 0 and n >= 1:\n"
            "        return None\n"
            "    return ('admitted fallbacks=' + repr(reasons) + ' (version reasons ' + repr(sorted(version)) + ')'\n"
            "            + ' crossings=' + repr(crossings) + ' fallback warnings=' + repr(n))\n"
            "def _sj_show0(cid, f):\n"
            "    with _dk_E._UDFS_LOCK:\n"
            "        _dk_E._UDFS.clear()\n"
            "    before = len(_dk_admitted())\n"
            "    with _dk_warnings.catch_warnings(record=True) as warned:\n"
            "        _dk_warnings.simplefilter('always')\n"
            "        o = _SJ.observe_call(f, refs=[])\n"
            "    bad = _dk_route_problem(_dk_admitted()[before:], warned)\n"
            "    if bad is not None:\n"
            f"        o = {{'kind': {NOT_ROUTED!r}, 'detail': bad + ' outcome=' + str(o.get('type'))}}\n"
            "    print(cid + '\\t' + _dk_json.dumps(o), flush=True)\n")  # R3-M1: no hook (see `_py_head`)


def decorate_kernels(setup: str, names: Sequence[str]) -> str:
    """The setup with `@wasm(fallback="raise")` above each named TOP-LEVEL def (by AST line; a name that is not a
    top-level def is a generator error)."""
    tree = ast.parse(setup)
    lines = setup.splitlines(keepends=True)
    found = {}
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and n.name in names:
            first = min([n.lineno] + [d.lineno for d in n.decorator_list])
            found[n.name] = first
    missing = [n for n in names if n not in found]
    if missing:
        raise DiffkitError(f"wasm lane: kernels {missing} are not top-level defs of the setup")
    for name, ln in sorted(found.items(), key=lambda kv: -kv[1]):
        lines.insert(ln - 1, '@wasm(fallback="raise")\n')
    return "".join(lines)


def program(cs: Sequence[Case], side: str, repo: Path = REPO) -> str:
    """The program of one group for one side (`cpython` or a lane). The SAME setup and show lines on every side;
    only the observer head differs."""
    setup = cs[0].setup
    body = "".join(show_line(c) for c in cs)
    if side == CPYTHON:
        return _py_head(repo) + setup + "\n" + body
    if side == "wasm":
        kern = sorted({k for c in cs for k in c.wasm})
        return _wasm_head(repo) + decorate_kernels(setup, kern) + "\n" + body
    if side == "routed":
        return _routed_head(repo) + setup + "\n" + body
    return js_head() + setup + "\n" + js_types(setup) + body


def js_head() -> str:
    """THE JS lanes' observer head: the judge's own `JS_LANE_SHOW`, byte for byte (never forked; the controls run the
    judge's float-path whitelist over exactly this text)."""
    return J.JS_LANE_SHOW.strip("\n") + "\n\n"


# ================================================================================================= running
@dataclasses.dataclass(frozen=True)
class Build:
    """A build under test: its `pyths` binary and its tree (whose runtime/src the compile lane imports and whose
    pythscribe the wasm lane imports)."""
    name: str
    pyths: Path
    repo: Path
    env: tuple = ()  # extra (name, value) pairs for this build's children (the coverage runner's NODE_V8_COVERAGE)
    launcher: tuple = ()  # an explicit argv that executes `pyths` (`--pyths-launcher`); empty: `launch_prefix` decides


# the leading bytes of the executable images a host runs directly: Windows' CreateProcess runs a PE image (`MZ`); a
# POSIX kernel runs ELF / Mach-O
_NATIVE_MAGIC = {"win32": (b"MZ",),
                 "posix": (b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe",
                           b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")}
# the product's launch rule (`packages/*/pyths-safe.js` `asCommand` / `launcherBesideBinShim`): a `.js` launcher runs
# through Node; an npm shell shim (`.cmd` / `.bat` / `.ps1`) is never spawned (cmd.exe would re-parse its arguments),
# it is replaced by the package's `bin/pyths.js` beside it, at the places npm installs one
_JS_SUFFIXES = (".js", ".mjs", ".cjs")
_SHIM_SUFFIXES = (".cmd", ".bat", ".ps1")
_SHIM_LAUNCHERS = (("..", "pythscribe", "bin", "pyths.js"),                    # <x>/node_modules/.bin/pyths.cmd
                   ("node_modules", "pythscribe", "bin", "pyths.js"),          # global npm on Windows: <prefix>/pyths.cmd
                   ("..", "lib", "node_modules", "pythscribe", "bin", "pyths.js"))  # global npm on POSIX


def _head(path: Path, n: int = 256) -> bytes:
    with open(path, "rb") as fh:
        return fh.read(n)


def _shebang_argv(path: Path, line: bytes, platform: str) -> list[str]:
    """The interpreter argv of a `#!` script, read as the POSIX kernel reads it: `#!/usr/bin/env [-S] NAME ARGS` runs
    NAME found on PATH; `#!/abs/interp ARGS` runs that file. Resolved on THIS host (a modelled platform keeps NAME)."""
    words = line[2:].decode("utf-8", "replace").strip().split()
    if not words:
        raise DiffkitError(f"{path}: an empty #! line names no interpreter")
    interp, args = words[0], words[1:]
    if interp.rsplit("/", 1)[-1] == "env":
        args = args[1:] if args[:1] == ["-S"] else args
        if not args:
            raise DiffkitError(f"{path}: `#!{interp}` names no program")
        name, args = args[0], args[1:]
        if platform != sys.platform:
            return [name, *args]
        found = shutil.which(name)
        if found is None:
            raise DiffkitError(f"{path}: its interpreter `{name}` (#!{interp}) is not on PATH")
        return [found, *args]
    if platform == sys.platform and not os.path.isfile(interp):
        raise DiffkitError(f"{path}: its interpreter {interp} does not exist on this host; give the build "
                           f"`--pyths-launcher <interpreter>`")
    return [interp, *args]


def _node(platform: str) -> str:
    """The Node that runs a `.js` launcher: `node` on PATH (the Node every other diffkit spawn runs)."""
    found = shutil.which("node") if platform == sys.platform else "node"
    if found is None:
        raise DiffkitError("a .js pyths launcher needs `node` on PATH")
    return found


def launch_prefix(pyths: Path, platform: str = sys.platform) -> list[str]:
    """THE way this host executes a `pyths` file (no launcher given): the argv prefix ending with the file it runs.
    The same arms on every host (Linux runs what Windows runs):
    - a native image (PE on Windows, ELF / Mach-O on POSIX): run directly;
    - a `.js` / `.mjs` / `.cjs` launcher (the npm package's `bin/pyths.js`): through Node;
    - an npm shell shim (`.cmd` / `.bat` / `.ps1`): never spawned; the package's `bin/pyths.js` beside it, through
      Node (the product's own rule), else refused;
    - a `#!` script: through the interpreter its #! line names (POSIX would honour the line itself; Windows cannot);
    - anything else: refused, naming `--pyths-launcher`."""
    try:
        head = _head(pyths)
    except OSError as e:
        raise DiffkitError(f"cannot read {pyths}: {e}") from None
    if any(head.startswith(m) for m in _NATIVE_MAGIC["win32" if platform == "win32" else "posix"]):
        return [str(pyths)]
    suffix = Path(pyths).suffix.lower()
    if suffix in _JS_SUFFIXES:
        return [_node(platform), str(pyths)]
    if suffix in _SHIM_SUFFIXES:
        for rel in _SHIM_LAUNCHERS:
            js = Path(os.path.normpath(Path(pyths).parent.joinpath(*rel)))
            if js.is_file():
                return [_node(platform), str(js)]
        raise DiffkitError(f"refusing to spawn the shell shim {pyths} (cmd.exe would re-parse its arguments) and no "
                           f"pythscribe bin/pyths.js is installed beside it: pass the native binary as --pyths, or "
                           f"its interpreter with --pyths-launcher")
    if head.startswith(b"#!"):
        return _shebang_argv(pyths, head.split(b"\n", 1)[0].rstrip(b"\r"), platform) + [str(pyths)]
    raise DiffkitError(f"{pyths} is not a native executable for {platform}, a .js launcher, an npm shim or a #! "
                       f"script (leading bytes {head[:4]!r}): pass its interpreter with --pyths-launcher")


def runs_directly(pyths: Path, platform: str = sys.platform) -> bool:
    """The host executes `pyths` by itself, with no interpreter in front (what `pythscribe` does with
    PYTHSCRIBE_PYTHS): a native image, or on POSIX an executable `#!` script."""
    try:
        prefix = launch_prefix(pyths, platform)
    except DiffkitError:
        return False
    if prefix == [str(pyths)]:
        return True
    return (platform != "win32" and platform == sys.platform and _head(pyths).startswith(b"#!")
            and os.access(pyths, os.X_OK))


def build_argv(build: Build, *args, platform: str = sys.platform) -> list[str]:
    """THE argv that executes a build with `args` (every `pyths` spawn of every lane goes through it): its explicit
    launcher and `pyths`, else `launch_prefix`."""
    args = [str(a) for a in args]
    if build.launcher:
        return [str(x) for x in build.launcher] + [str(build.pyths)] + args
    return launch_prefix(Path(build.pyths), platform) + args


def oracle_cmd() -> list[str]:
    """THE oracle interpreter, resolved as `oracle_python.mjs` resolves it (PYTHS_ORACLE_PYTHON, default `python`)."""
    return spawn.split_command(os.environ.get("PYTHS_ORACLE_PYTHON") or "python")


# the oracle's env pin, as `oracle_python.mjs` applies it to every oracle spawn (#490s r5: str-set iteration order is
# load-bearing; PYTHS_ORACLE_HASHSEED is its control override): applied LAST to the CPython side and to the Python-side
# wasm lane, which runs the same interpreter
ORACLE_ENV_PIN = {"PYTHONHASHSEED": os.environ.get("PYTHS_ORACLE_HASHSEED", "0")}


def _first_error(text: str) -> str:
    plain = re.sub(r"\x1b\[[0-9;]*m", "", text or "")
    for line in plain.splitlines():
        if re.search(r"(Error|error)[:\[]", line):
            return line.strip()[:300]
    return (plain.strip().splitlines() or [""])[-1][:300]


def _cap(cmd, env=None, cwd=None, oracle=False):
    return spawn.run_capped([str(x) for x in cmd], cwd=cwd, env=env, timeout=TIMEOUT, oracle=oracle, out_limit=OUT_LIMIT)


def _with_reports(out: str | None, errs: Sequence[str | None]) -> str:
    """R3-M1 / R4-1: THE one authority of a side's survived errors: every report written to the stderr of every stage
    of EVERY side (CPython, the Python wasm lane, `pyths run`, `pyths compile`, `rewire`, node), on every exit status,
    finalization included, is a `dk?` protocol line after the side's stdout (in stage order)."""
    return (out or "") + "".join("\n" + UNCAUGHT + r + "\n" for e in errs for r in stderr_reports(e))


# the characters that end a path in a child's message (as main's normalizer read them), and its `:line:col` tail
_PATH_TAIL = r"""[^\s:'"()<>,]*(?::\d+)*"""
_PATH_END = r"""(?=$|[/\\\s:'"()<>,])"""


def work_roots(work: Path, build: Build | None) -> tuple[Path, ...]:
    """The directories whose paths differ between two runs of the same case (two builds, two sweeps): the side's
    work directory, the host temp directory (`pyths run` writes its program under `<tmp>/pyths-run-*`), and the
    build's tree and binary directory. Every other substring of a message is message content."""
    roots = [Path(work), Path(tempfile.gettempdir())]
    if build is not None:
        roots += [Path(build.repo), Path(build.pyths).parent]
    return tuple(roots)


def path_spellings(root, windows: bool = os.name == "nt") -> set[str]:
    """Every spelling a child prints a directory in: as given and (on this host) its realpath, each also with forward
    slashes (Node on Windows) and as a `file:` URL (V8 stack frames, ESM errors). `windows` is a parameter so either
    host's spellings are produced on the other (the controls)."""
    given = {str(root)} | ({os.path.realpath(str(root))} if windows == (os.name == "nt") else set())
    if windows:  # a drive letter is case-blind on every Windows volume (unlike a directory name): `c:` is `C:`
        given |= {g[0].swapcase() + g[1:] for g in given if g[1:2] == ":" and g[:1].isalpha()}
    out = set()
    for s in given:
        for t in {s, s.replace("\\", "/")}:
            out.add(t.rstrip("/\\") or t)
        out.add(_file_url(s, windows))  # Node's / V8's spelling: UTF-8 escapes on every host
        if not windows and os.name != "nt":
            out.add(_file_url(s, windows, os.fsencode))  # CPython's `Path.as_uri` on a POSIX host: its fs codec
    return {s for s in out if s and len(s) > 1}


def _file_url(path: str, windows: bool, encode=None) -> str | None:
    """The `file:` URL of an absolute path (drive kept, the rest percent-encoded: UTF-8 as Node and V8 spell it, or
    with `encode`), without its trailing slash; None for a relative path."""
    from urllib.parse import quote_from_bytes
    if windows:
        drive, rest = ntpath.splitdrive(path)
        rest = rest.replace("\\", "/")
        if drive[1:2] == ":" and rest.startswith("/"):
            url = "file:///" + drive + quote_from_bytes(rest.encode("utf-8"))
        elif drive.startswith("\\\\"):  # UNC: file://server/share/...
            url = "file:" + quote_from_bytes((drive.replace("\\", "/") + rest).encode("utf-8"))
        else:
            return None
    else:
        if not path.startswith("/"):
            return None
        url = "file://" + quote_from_bytes(encode(path) if encode else path.encode("utf-8", "surrogateescape"))
    return url.rstrip("/")


def work_path_normalizer(roots: Iterable, windows: bool = os.name == "nt") -> Callable[[str | None], str | None]:
    """THE reading of "this substring of a child's message is a work path": a path under one of `roots` (in any
    spelling a child prints it), with its `:line:col` tail, becomes `<path>`; nothing else changes (a backslash, a
    slash or a drive in a message is message content). Applied where the roots are known (`run_side`), so the
    comparison of two recorded outcomes is exact."""
    spell = sorted({s for r in roots for s in path_spellings(r, windows)}, key=len, reverse=True)
    rx = re.compile("(?:" + "|".join(re.escape(s) for s in spell) + ")" + _PATH_END + _PATH_TAIL)

    def norm(text: str | None) -> str | None:
        return None if text is None else rx.sub("<path>", text)
    return norm


def run_side(src: str, side: str, build: Build | None, work: Path) -> tuple[str, str | None]:
    """(stdout, None) or (stdout so far, the first error line) of one program on one side; every work path in the
    error line and in the stderr reports normalized (`work_path_normalizer` over `work_roots`)."""
    return _run_side(src, side, build, work, work_path_normalizer(work_roots(work, build)))


def _run_side(src: str, side: str, build: Build | None, work: Path, N: Callable) -> tuple[str, str | None]:
    work.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHS_NO_CACHE="1")
    if build is not None:
        env.update(dict(build.env))
    if "NODE_V8_COVERAGE" in env:
        # one report directory per work directory, naming it: a coverage report then says which program wrote it
        cov = Path(env["NODE_V8_COVERAGE"]) / hashlib.sha1(str(work).encode()).hexdigest()[:16]
        cov.mkdir(parents=True, exist_ok=True)
        (cov / COV_WORK_MARKER).write_text(str(work), encoding="utf-8")
        env["NODE_V8_COVERAGE"] = str(cov)
    if side == CPYTHON or side in PY_LANES:
        p = work / "prog.py"
        p.write_text(src, encoding="utf-8")
        if side in PY_LANES:
            # pythscribe runs PYTHSCRIBE_PYTHS directly: a launcher cannot cross that boundary
            if build.launcher or not runs_directly(Path(build.pyths)):
                raise DiffkitError(f"build {build.name}: the {side} lane runs `pyths` directly (no launcher): "
                                   f"{build.pyths} is not run directly by this host")
            env["PYTHSCRIBE_PYTHS"] = str(build.pyths)
            env["PYTHSCRIBE_CACHE"] = str(work / "cache")
        env.update(ORACLE_ENV_PIN)
        rc, out, err = _cap(oracle_cmd() + [str(p)], env=env, cwd=work, oracle=(side == CPYTHON))
        return _with_reports(out, [N(err)]), (None if rc == 0 else N(f"{side} rc={rc}: " + _first_error(err)))
    ps = work / "prog.ps"
    ps.write_text(src, encoding="utf-8")
    obs_env = dict(env)
    obs_env["NODE_OPTIONS"] = (env.get("NODE_OPTIONS", "") + f" --import {J.V8_OBSERVER.as_uri()}").strip()
    if side == "run":
        rc, out, err = _cap(build_argv(build, "run", ps), env=obs_env, cwd=work)
        return _with_reports(out, [N(err)]), (None if rc == 0 else N(f"pyths run rc={rc}: " + _first_error(err + out)))
    if side == "compile":
        rc, out, err = _cap(build_argv(build, "compile", ps), env=env, cwd=work)
        if rc != 0:
            return _with_reports("", [N(err)]), N(f"pyths compile rc={rc}: " + _first_error(err + out))
        errs = [err]
        mjs = work / "prog.run.mjs"
        rc, out, err = _cap(["node", DIFF_DIR / "rewire.mjs", work / "prog.js", mjs, build.repo, "--brand-audit"],
                            env=env, cwd=work)
        errs.append(err)
        if rc != 0:
            return _with_reports("", [N(e) for e in errs]), N(f"rewire rc={rc}: " + _first_error(err))
        rc, out, err = _cap(["node", "--import", J.V8_OBSERVER.as_uri(), mjs], env=env, cwd=work)
        errs.append(err)
        return _with_reports(out, [N(e) for e in errs]), (None if rc == 0 else N(f"node rc={rc}: " + _first_error(err)))
    raise DiffkitError(f"unknown side {side!r}")


def harness_obs(kind: str, detail: Any) -> dict:
    """A harness failure observation (`<program error>`, `<missing>`, `<duplicate>`, `<unknown-id>`,
    `<undecodable>`, `<not-compiled>`, `<not-routed>`, `<not-executed>`): never a value, equal only to the identical failure. Every
    harness kind is a NON-EXECUTION (`executed`)."""
    return {"kind": kind, "detail": str(detail)[:300]}


def executed(o: dict) -> bool:
    """THE execution rule (R2-M1): only an observation `parse_side` built from a line AND its marker is executed."""
    return o.get("kind") in EXECUTED_KINDS


def proc_token(err: str | None) -> str:
    """THE process outcome of a side (R2-M2): `ok`, or its failure (stage, exit status, first error line) as recorded
    (`run_side` already replaced its work paths: the same refusal on two builds names two work directories)."""
    return PROC_OK if err is None else _clip(str(err), 600)


def _clip(text: str, n: int) -> str:
    """`text` cut to `n` characters LOSSLESSLY for comparison (R4-1): a longer text keeps its prefix and a digest of
    the WHOLE text, so two outcomes that differ only past the cut still differ."""
    if len(text) <= n:
        return text
    return text[:n] + "...#" + hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


_STAGE_RE = re.compile(r"^(" + "|".join(re.escape(s) for s in STAGES) + r") rc=(-?\d+): (.*)$", re.S)


def failure_of(o: dict) -> tuple[str, str] | None:
    """(stage, first error line, work paths normalized by `run_side`) of a non-executed observation that carries its
    side's failure."""
    m = _STAGE_RE.match(str(o.get("detail", "")))
    return (m.group(1), m.group(3).strip()) if m else None


def refusal_matches(pin: dict, o: dict) -> bool:
    """A declared refusal pin matches ONLY a non-executed observation whose side failed at the pinned stage with
    EXACTLY the pinned message (a work path in it spelled `<path>`, as `run_side` records it)."""
    f = failure_of(o)
    return is_refusal(pin) and not executed(o) and f is not None and f == (pin["stage"], pin["message"].strip())


# CPython's own reports of an error the process SURVIVES (R3-M1): `PyErr_WriteUnraisable`'s default hook (every
# unraisable: `__del__`, atexit callbacks, GC callbacks, finalization) and `threading.excepthook`'s default
_REPORT_RE = re.compile(r"^(Exception ignored\b.*|Exception in thread\b.*)$")
_EXC_LINE_RE = re.compile(r"^([A-Za-z_][\w.]*)(?::(.*)|$)")
_GROUP_LINE_RE = re.compile(r"^  \| ([A-Za-z_][\w.]*)(?::(.*)|$)")  # an exception group's own line (depth 1, `  | `)
_ADDR_RE = re.compile(r"0x[0-9a-fA-F]+")
_CHAIN_LINES = ("Traceback (most recent call last):", "During handling of the above exception",
                "The above exception was the direct cause")


def stderr_reports(err: str | None) -> list[str]:
    """Every report written to stderr of an error the process survived, parsed into (PHASE, exception TYPE, MESSAGE)
    (R4-1) and spelled `<phase> -> <type>: <message>` (`<phase> -> <type>` when the message is empty): the phase is the
    report's header line (`Exception ignored while calling deallocator <..>`, `Exception ignored in atexit callback
    <..>`, `Exception in thread <..>`); the type and the message are the reported exception's own line (the last
    unindented exception line of the block; for an exception group, whose report is all indented, its own depth-1
    line `  | ExceptionGroup: ..`; `?` when neither is). Addresses and paths normalized, so two builds' runs compare.
    Judged on EVERY exit status of EVERY side (R3-M1 / R4-1)."""
    out, cur, typ, group = [], None, None, None
    norm = lambda t: _ADDR_RE.sub("<addr>", t)  # noqa: E731 -- work paths: `run_side` normalized them
    for ln in (re.sub(r"\x1b\[[0-9;]*m", "", err or "")).splitlines() + [None]:
        if ln is None or _REPORT_RE.match(ln):
            if cur is not None:
                t, msg = typ or group or ("?", "")
                out.append(norm(cur).rstrip(":") + " -> " + t + (": " + norm(msg) if msg else ""))
            cur, typ, group = ln, None, None
            continue
        g = _GROUP_LINE_RE.match(ln) if cur is not None and group is None else None
        if g:
            group = (g.group(1), (g.group(2) or "").strip())
        if cur is not None and not ln.startswith((" ", "\t")) and not ln.startswith(_CHAIN_LINES):
            m = _EXC_LINE_RE.match(ln)
            if m:
                typ = (m.group(1), (m.group(2) or "").strip())
    return [_clip(r.replace("\t", " "), 300) for r in out]


def side_failure(text: str, err: str | None) -> str | None:
    """THE failure of a side (R2-M2): its exit failure (`err`) and every uncaught error it reported WITHOUT a nonzero
    exit (`dk?` lines, built by `run_side` from CPython's own stderr reports: an exception in an atexit callback, a
    `__del__` at any time including interpreter finalization, a thread), or None for a clean process."""
    uncaught = [ln[len(UNCAUGHT):].replace("\t", " ") for ln in (text or "").splitlines() if ln.startswith(UNCAUGHT)]
    if uncaught:
        err = (err + "; " if err else "") + "uncaught " + "; ".join(sorted(set(uncaught)))
    return err


def parse_side(text: str, ids: Sequence[str], err: str | None, decode: Callable[[str], dict]) -> dict:
    """{id: observation} for EXACTLY `ids` (the id protocol): a line is `dk|<id> TAB <payload>`, a marker `dk!<id>`.
    A case is EXECUTED only with exactly one line and exactly one marker (R2-M1); its observation then carries
    `proc` (R2-M2: the side's process outcome, so a run that crashes or exits nonzero after its rows differs from a
    clean one). An id printed twice is `<duplicate>`; a line without its marker or a marker without its line is
    `<not-executed>` (with the side's failure); an UNKNOWN id makes every case of the program `<unknown-id>` (its
    output cannot be trusted to belong to its ids)."""
    want = set(ids)
    obs, dup, unknown, marks = {}, set(), set(), {}
    err = side_failure(text, err)
    for ln in (text or "").splitlines():
        if ln.startswith(MARK):
            cid = ln[len(MARK):]
            if cid not in want:
                unknown.add(cid)
            marks[cid] = marks.get(cid, 0) + 1
            continue
        if not ln.startswith(PREFIX):
            continue
        cid, tab, payload = ln[len(PREFIX):].partition("\t")
        if not tab:
            unknown.add(cid)
            continue
        if cid not in want:
            unknown.add(cid)
            continue
        if cid in obs or cid in dup:
            dup.add(cid)
            continue
        try:
            obs[cid] = decode(payload)
        except Exception as e:  # noqa: BLE001 -- an undecodable line is an observation of its own
            obs[cid] = harness_obs("<undecodable>", f"{type(e).__name__}: {payload[:200]}")
    if unknown:
        return {c: harness_obs("<unknown-id>", sorted(unknown)[:3]) for c in ids}
    out = {}
    proc = proc_token(err)
    for c in ids:
        m = marks.get(c, 0)
        if c in dup or m > 1:
            out[c] = harness_obs("<duplicate>", "the id was printed more than once")
        elif c not in obs:
            out[c] = harness_obs("<program error>", err) if err else harness_obs("<missing>", "no observation line")
        elif m == 0:
            out[c] = harness_obs("<not-executed>", err or "the observation line has no execution marker after it")
        elif executed(obs[c]):
            out[c] = dict(obs[c], proc=proc)
        else:
            out[c] = obs[c]  # a lane's own non-execution record (`<not-compiled>`)
    return out


def _decode_py(payload: str) -> dict:
    return json.loads(payload)


def decoder(side: str) -> Callable[[str], dict]:
    return _decode_py if side == CPYTHON or side in PY_LANES else J.decode_js_lane


def _work_dir(root: Path, build: str, side: str, key: str) -> Path:
    return root / build / side / hashlib.sha1(key.encode()).hexdigest()[:16]


def observe_group(cs: Sequence[Case], side: str, build: Build | None, root: Path, isolate: bool = True,
                  stdout_id: str | None = None) -> dict:
    """{case id: observation} of one group on one side. A program error on a JS / wasm side re-runs each case of the
    group ALONE (`isolate`), so one refused case never masks its group-mates; the CPython side is the oracle: a
    program error there is recorded on every case (and fails the run)."""
    ids = [c.id for c in cs]
    bname = build.name if build else CPYTHON
    out, err = run_side(program(cs, side, build.repo if build else REPO), side, build,
                        _work_dir(root, bname, side, "|".join(ids)))
    obs = parse_side(out, ids, err, decoder(side))
    text = program_stdout(out)
    if err and isolate and side != CPYTHON and len(cs) > 1:
        for c in cs:
            o1, e1 = run_side(program([c], side, build.repo), side, build, _work_dir(root, bname, side, "1|" + c.id))
            obs[c.id] = parse_side(o1, [c.id], e1, decoder(side))[c.id]
    if stdout_id is not None:
        obs[stdout_id] = dict(J.observe(text), proc=proc_token(side_failure(out, err)))  # judged with its outcome
    return obs


def harness_key(o: dict) -> tuple:
    """A harness failure's identity: its kind and its detail, EXACTLY. The detail is the failing tool's first error
    line with its work paths (`/tmp/diffkit_*/main/..` vs `../head/..`, and their `:line:col`) already replaced by
    `<path>` where they were known (`run_side`); every other character of the message is compared."""
    return (o.get("kind"), str(o.get("detail", "")), tuple(sorted(set(o) - {"kind", "detail"})))


def same(a: dict, b: dict) -> bool:
    """THE equality of two observations: the judge's (exact on every field) for values and raises; a harness
    failure equals only the identical failure (`harness_key`); a value never equals a failure."""
    va, vb = a.get("kind") in ("value", "raise"), b.get("kind") in ("value", "raise")
    if va and vb:
        return J.equal(a, b)
    if va or vb:
        return False
    return harness_key(a) == harness_key(b)


def run_cases(cases: Sequence[Case], builds: Sequence[Build], root: Path, jobs: int = JOBS,
              plants: Sequence[tuple] = ()) -> tuple[dict, dict]:
    """Run every case on CPython and on every (build, lane) it names. Returns ({id: cpython obs},
    {(build, lane): {id: obs}}). `plants`: (side, id, observation) replacing one observation (the controls)."""
    groups = groups_of(cases)
    want: dict = {}
    got: dict = {}
    tasks = [(g, CPYTHON, None, g[0].id + STDOUT_SUFFIX) for g in groups]
    for b in builds:
        for lane in LANES:
            for g in groups:
                sub = [c for c in g if lane in c.lanes]
                if sub:
                    tasks.append((sub, lane, b, g[0].id + STDOUT_SUFFIX))

    def one(t):
        g, side, b, sid = t
        return side, b, observe_group(g, side, b, root, stdout_id=sid)

    with ThreadPoolExecutor(max_workers=jobs) as ex:
        for side, b, obs in ex.map(one, tasks):
            if side == CPYTHON:
                want.update(obs)
            else:
                got.setdefault((b.name, side), {}).update(obs)
    for side, cid, o in plants:
        (want if side == CPYTHON else got.setdefault(side, {}))[cid] = o
    return want, got


# ================================================================================================= selection
def select_cases(args) -> tuple[str, list]:
    """THE case selection of every command: exactly one of `--gen` / `--corpus`, then `--only` / `--lanes` (an empty
    selection fails closed)."""
    if bool(args.gen) == bool(args.corpus):
        raise SystemExit("[diffkit] usage: exactly one of --gen <generator.py> / --corpus")
    if args.gen:
        source, cases = load_generator(args.gen)
    else:
        cases, skipped = corpus_cases()
        source = "corpus"
        if skipped:
            print(f"[diffkit] corpus: {len(skipped)} _skip rows not run here (run.mjs re-verifies them): {skipped[:5]}")
    if args.only:
        rx = re.compile(args.only)
        cases = [c for c in cases if rx.search(c.id)]
        if not cases:
            raise DiffkitError(f"--only {args.only!r} matches NO case: zero cases validate nothing (n569 r8)")
    if getattr(args, "lanes", None):
        keep = tuple(args.lanes.split(","))
        if any(l not in LANES for l in keep):
            raise SystemExit(f"[diffkit] usage: --lanes must name lanes of {LANES}")
        cases = [Case(c.id, c.expr, c.setup, tuple(l for l in c.lanes if l in keep),
                        {l: p for l, p in c.pins.items() if l in keep}, c.group, c.wasm if "wasm" in keep else (), c.label)
                 for c in cases if any(l in keep for l in c.lanes)]
        if not cases:
            raise DiffkitError(f"--lanes {args.lanes}: no case runs on those lanes")
    return source, cases


def make_build(name, pyths, repo, launcher=()) -> Build:
    """THE build resolution of every command: `--pyths` (default the tree's release binary) and its optional
    `--pyths-launcher` argv. Refused here, before any case runs, when this host has no way to execute it."""
    repo = Path(repo).resolve()
    pyths = Path(pyths).resolve() if pyths else repo / "target" / "release" / EXE
    if not pyths.is_file():
        raise DiffkitError(f"build {name}: no pyths binary at {pyths}")
    b = Build(name, pyths, repo, launcher=tuple(launcher or ()))
    try:
        build_argv(b)
    except DiffkitError as e:
        raise DiffkitError(e.msg if e.msg.startswith(f"build {name}:") else f"build {name}: {e.msg}") from None
    return b


# ================================================================================================= results files
# /2: a failure's text is recorded with its work paths already replaced (`run_side`) and compared exactly; a /1 file
# holds raw paths, so comparing it with a /2 file would report every refusal as changed: it is refused instead
RESULTS_SCHEMA = "diffkit.results/2"


def results_doc(cases: Sequence[Case], build: Build, want: dict, got: dict, source: str) -> dict:
    """One build's results: a record per (case, lane it runs), each with the CPython and the lane observation."""
    recs = []
    for c in cases:
        for lane in c.lanes:
            recs.append({"id": c.id, "lane": lane, "label": c.label, "cpython": want[c.id],
                         "got": got[(build.name, lane)][c.id],
                         "pin": dataclasses.asdict(c.pins[lane]) if lane in c.pins else None})
    return {"schema": RESULTS_SCHEMA, "build": build.name, "pyths": str(build.pyths), "repo": str(build.repo),
            "source": source, "cases": len(cases), "records": recs}


def write_results(path: Path, doc: dict) -> None:
    path.write_text(json.dumps(doc, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8")


def load_results(path: str | Path) -> dict:
    """{(id, lane): record} from a results file, failing CLOSED on a wrong schema, a duplicate (id, lane) or a
    record without both observations."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise DiffkitError(f"results file {path}: unreadable ({type(e).__name__}: {e})")
    if not isinstance(doc, dict) or doc.get("schema") != RESULTS_SCHEMA or not isinstance(doc.get("records"), list):
        raise DiffkitError(f"results file {path}: not a {RESULTS_SCHEMA} document (an empty or foreign file is RED)")
    out = {}
    for r in doc["records"]:
        if not isinstance(r, dict) or not {"id", "lane", "cpython", "got"} <= set(r):
            raise DiffkitError(f"results file {path}: a record lacks id / lane / cpython / got: {str(r)[:200]}")
        k = (r["id"], r["lane"])
        if k in out:
            raise DiffkitError(f"results file {path}: duplicate record {k} (one key, two rows: fail closed)")
        out[k] = r
    return out


# ================================================================================================= verdicts
GATE_COUNTS = ("equal", "pinned", "refused", "red", "not-executed", "xpass", "oracle-error")


def oracle_ok(w: dict) -> bool:
    """The oracle ran the case: executed AND its process exited cleanly (R2-M2: a CPython run that emits its rows and
    then exits nonzero did not run cleanly)."""
    return executed(w) and w.get("proc") == PROC_OK


def gate_head(cases: Sequence[Case], want: dict, got: dict, build: str) -> tuple[list, dict]:
    """head vs CPython, in this order (R2-M1/M2): CPython must have EXECUTED the case with `proc=ok` (else
    ORACLE-ERROR); a lane that did not execute it is NOT-EXECUTED (RED; no value pin can match it), unless the case
    declares a REFUSAL pin and the lane failed at exactly that stage with exactly that message (`refused`, never
    `equal`); an executed lane must equal CPython on every field (`proc` included: a late crash is RED) or match its
    value pin exactly. A pin whose lane now equals CPython is XPASS (RED: drop the pin deliberately); a refusal pin
    on a lane that executed is RED too. Returns (red rows, counts)."""
    red, n = [], {k: 0 for k in GATE_COUNTS}
    for c in cases:
        w = want[c.id]
        if not oracle_ok(w):
            n["oracle-error"] += 1
            red.append((c, "cpython", w, w, "ORACLE-ERROR (the oracle must execute the case and exit cleanly: a "
                                            "generator / setup bug)"))
            continue
        for lane in c.lanes:
            h = got[(build, lane)][c.id]
            pin = c.pins.get(lane)
            if pin and is_refusal(pin.obs) and c.id.endswith(STDOUT_SUFFIX) and executed(h):
                # the stdout record of a program refused as declared: its process outcome must BE that refusal
                if refusal_matches(pin.obs, harness_obs("<program error>", h.get("proc"))):
                    n["refused"] += 1
                else:
                    n["red"] += 1
                    red.append((c, lane, w, h, f"the refused program's outcome is not the declared refusal ({pin.reason})"))
                continue
            if not executed(h):
                if pin and is_refusal(pin.obs) and refusal_matches(pin.obs, h):
                    n["refused"] += 1
                else:
                    n["not-executed"] += 1
                    red.append((c, lane, w, h, "NOT-EXECUTED: the lane never executed the case expression" + (
                        f" (its pin ({pin.reason}) cannot match a non-execution)" if pin and not is_refusal(pin.obs)
                        else f" and its failure is not exactly the declared refusal ({pin.reason})" if pin else "")))
                continue
            if pin and is_refusal(pin.obs):
                n["xpass"] += 1
                red.append((c, lane, w, h, f"XPASS: declared a refusal ({pin.reason}) but the lane executed the case"))
            elif same(w, h):
                if pin:
                    n["xpass"] += 1
                    red.append((c, lane, w, h, f"XPASS: pinned ({pin.reason}) but now equals CPython"))
                else:
                    n["equal"] += 1
            elif pin and same(dict(pin.obs, proc=pin.obs.get("proc", PROC_OK)), h):
                n["pinned"] += 1
            else:
                n["red"] += 1
                red.append((c, lane, w, h, "differs from CPython" + (f" and from its pin ({pin.reason})" if pin else "")))
    return red, n


def executed_lanes(n: dict) -> int:
    """The case-lanes that EXECUTED on both sides (a refusal or a non-execution is not one)."""
    return n["equal"] + n["pinned"] + n["red"] + n["xpass"]


CHANGED_KINDS = ("FIXED", "INTENDED", "REGRESSION")
KINDS = ("same-ok", "PRE-EXISTING", "FIXED", "INTENDED", "REGRESSION", "MISSING", "ORACLE-DIFFERS", "ORACLE-ERROR")


def classify(w: dict, m: dict, h: dict, intended: dict | None = None) -> str:
    """One (id, lane): CPython `w`, main `m`, head `h` -> a kind. Changed rows are FIXED / INTENDED / REGRESSION:
    a change that is not a fix is a REGRESSION unless `intended` (reason + EXACTLY this head observation) says so."""
    mok, hok = same(m, w), same(h, w)
    if mok and hok:
        return "same-ok"
    if hok:
        return "FIXED"
    if same(m, h):
        return "PRE-EXISTING"
    # a row holds many observations: one that main has right and the head has not is a regression whatever else
    # of the row was already wrong on main, and no declaration covers it
    if intended is not None and same(intended["obs"], h) and not lost_observations(w, m, h):
        return "INTENDED"
    return "REGRESSION"


# ---- the observations INSIDE a row: ordered leaves (a row that differs from CPython on main for one leaf says
# nothing about its other leaves; the verdict on a changed row is decided leaf by leaf) -------------------------
ALIGN_LIMIT = 4_000_000  # cells of the alignment table of two sequences of different lengths


def _cells(v):
    """A Python literal as structure: a list / tuple is its elements, anything else one typed leaf."""
    if isinstance(v, (list, tuple)):
        return [_cells(x) for x in v]
    return f"{type(v).__name__}:{v!r}"


def _cells_of(text):
    """The elements of a string that is the literal of a list / tuple (a row observing the repr of its cells), as
    structure; None for any other string."""
    if not isinstance(text, str) or text[:1] not in ("[", "("):
        return None
    try:
        v = ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None
    return _cells(v) if isinstance(v, (list, tuple)) else None


def _unquote(text):
    """The string a `repr` text denotes, or None when it is not a string literal."""
    if not isinstance(text, str) or text[:1] not in ("'", '"'):
        return None
    try:
        v = ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None
    return v if isinstance(v, str) else None


def _structure(x):
    """A `deep` node as nested lists / dicts / leaves. A `str` node whose text is the literal of a list is that
    list's elements, in order."""
    if isinstance(x, dict):
        if set(x) == {"t", "r"} and x["t"] == "builtins.str":
            cells = _cells_of(_unquote(x["r"]))
            if cells is not None:
                return {"t": x["t"], "cells": cells}
        return {k: _structure(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_structure(v) for v in x]
    return x


def obs_structure(o: dict):
    """An observation as the tree its leaves are compared in: every judged field is a node; `deep` (canonical JSON)
    is parsed; the text of a string that is the literal of a list is that list's elements (`str`: the text itself,
    `repr`: the text it quotes). A harness failure is ONE leaf (its exact identity)."""
    if o.get("kind") not in ("value", "raise"):
        return {"harness": repr(harness_key(o))}
    out = {}
    for k, v in o.items():
        if k == "deep" and isinstance(v, str):
            try:
                v = _structure(json.loads(v))
            except ValueError:
                pass
        elif k in ("str", "repr") and o.get("type") == "builtins.str":
            cells = _cells_of(v if k == "str" else _unquote(v))
            v = v if cells is None else cells
        out[k] = v
    return out


def _align(w: list, x: list) -> list:
    """The (i, j) pairs of CPython's sequence `w` and a side's `x` that are compared: position by position when
    the lengths agree; else the longest common subsequence of equal elements (exact; the first maximal one in index
    order), and position by position inside a gap of the same length on both sides. An element that was inserted,
    deleted or moved out of order pairs with nothing."""
    n, m = len(w), len(x)
    if n == m:
        return [(i, i) for i in range(n)]
    if n * m > ALIGN_LIMIT:
        raise DiffkitError(f"a changed row holds sequences of {n} and {m} elements: too large to align (split the row)")
    kw = [json.dumps(v, sort_keys=True) for v in w]
    kx = [json.dumps(v, sort_keys=True) for v in x]
    L = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            L[i][j] = L[i + 1][j + 1] + 1 if kw[i] == kx[j] else max(L[i + 1][j], L[i][j + 1])
    pairs, i, j, gi, gj = [], 0, 0, 0, 0
    while i < n and j < m:
        if kw[i] == kx[j]:
            if i - gi == j - gj:
                pairs += [(gi + k, gj + k) for k in range(i - gi)]
            pairs.append((i, j))
            i, j = i + 1, j + 1
            gi, gj = i, j
        elif L[i + 1][j] >= L[i][j + 1]:
            i += 1
        else:
            j += 1
    if n - gi == m - gj:
        pairs += [(gi + k, gj + k) for k in range(n - gi)]
    return pairs


def _right(w, x, path: tuple, out: set) -> None:
    """Adds to `out` the paths of the leaves of CPython's structure `w` that the side's structure `x` has right."""
    if isinstance(w, dict) and isinstance(x, dict):
        # a node of CPython's with no container below it (a typed value: its type AND its text) is ONE leaf: the
        # side has it right only whole (never its type alone, whatever shape the side's node has)
        if not any(isinstance(v, (dict, list)) for v in w.values()):
            if json.dumps(w, sort_keys=True) == json.dumps(x, sort_keys=True) and J.UNOBSERVED not in w.values():
                out.add(path)
            return
        for k in w:
            if k in x:
                _right(w[k], x[k], path + (k,), out)
    elif isinstance(w, list) and isinstance(x, list):
        if not w and not x:
            out.add(path)
        for i, j in _align(w, x):
            _right(w[i], x[j], path + (i,), out)
    elif not isinstance(w, (dict, list)) and not isinstance(x, (dict, list)):
        if type(w) is type(x) and w == x and w != J.UNOBSERVED:
            out.add(path)


def lost_observations(w: dict, m: dict, h: dict) -> list:
    """The leaves of CPython's observation `w` (as paths, sorted) that main `m` has right and the head `h` has not."""
    W, rm, rh = obs_structure(w), set(), set()
    _right(W, obs_structure(m), (), rm)
    _right(W, obs_structure(h), (), rh)
    return sorted(rm - rh, key=repr)


def leaf_at(o: dict, path: tuple):
    """The node of observation `o` at a CPython leaf path, or None (for the report; alignment is not replayed)."""
    x = obs_structure(o)
    for k in path:
        try:
            x = x[k]
        except (KeyError, IndexError, TypeError):
            return None
    return x


def load_intended(path: str | Path | None) -> dict:
    """{(id, lane): {reason, obs}}: the declared intended changes (each with a reason and the exact head
    observation). Any other key in an entry is refused."""
    if not path:
        return {}
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {}
    for e in doc.get("intended", []):
        if set(e) != {"id", "lane", "reason", "obs"} or not str(e["reason"]).strip():
            raise DiffkitError(f"intended file {path}: entry {str(e)[:200]} must be exactly id / lane / reason / obs")
        out[(e["id"], e["lane"])] = e
    return out


def compare_results(main: dict, head: dict, intended: dict | None = None) -> tuple[list, dict]:
    """main vs head over the UNION of (id, lane). Returns ([(key, kind, w, m, h, label)], counts). A key on one side
    only is MISSING; the two runs' CPython observations must agree (else ORACLE-DIFFERS)."""
    intended = intended or {}
    keys = sorted(set(main) | set(head))
    rows, counts = [], {k: 0 for k in KINDS}
    lost = lost_rows = 0
    for k in keys:
        a, b = main.get(k), head.get(k)
        if a is None or b is None:
            kind = "MISSING"
            w = (a or b)["cpython"]
            m = a["got"] if a else harness_obs("<missing>", "no main record")
            h = b["got"] if b else harness_obs("<missing>", "no head record")
        else:
            w, m, h = b["cpython"], a["got"], b["got"]
            if not same(a["cpython"], b["cpython"]):
                kind = "ORACLE-DIFFERS"
            elif not oracle_ok(w):
                kind = "ORACLE-ERROR"  # the oracle did not run the row: nothing was compared (fail closed)
            else:
                kind = classify(w, m, h, intended.get(k))
                if kind == "REGRESSION":
                    n_lost = len(lost_observations(w, m, h))
                    lost_rows += 1 if n_lost else 0
                    lost += n_lost
        counts[kind] += 1
        rows.append((k, kind, w, m, h, (b or a).get("label", "")))
    stale = [k for k in intended if k not in {r[0] for r in rows if r[1] == "INTENDED"}]
    counts["stale-intended"] = len(stale)
    counts["lost-observations"] = lost
    counts["rows-with-lost-observations"] = lost_rows
    return rows, counts


def compare_verdict(counts: dict, n_keys: int, expect_unchanged: bool = False) -> list[str]:
    """The reasons the comparison is RED ([] = green)."""
    why = []
    if n_keys == 0:
        why.append("the union of (id, lane) keys is EMPTY: nothing was compared")
    for k in ("REGRESSION", "MISSING", "ORACLE-DIFFERS", "ORACLE-ERROR"):
        if counts.get(k):
            why.append(f"{counts[k]} {k}")
    if counts.get("lost-observations"):
        why.append(f"{counts['lost-observations']} observations main has right are lost on the head, in "
                   f"{counts['rows-with-lost-observations']} rows (a declaration never covers one)")
    if counts.get("stale-intended"):
        why.append(f"{counts['stale-intended']} intended entries match no changed row (stale)")
    if expect_unchanged and (counts.get("FIXED") or counts.get("INTENDED")):
        why.append(f"--expect-unchanged: {counts.get('FIXED', 0)} FIXED + {counts.get('INTENDED', 0)} INTENDED changed rows")
    return why


def show(o: dict) -> str:
    return json.dumps(o, sort_keys=True, ensure_ascii=True)[:500]
