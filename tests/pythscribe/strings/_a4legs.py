"""A.4 string differential harness -- the LEGS (spec 22-10-26-lib-a4-string-subset, plan A4-0 task 0.1).

  cpython    the pinned oracle CPython 3.14.7 (provision_oracles' root under PYTHSCRIBE_ORACLE_ROOT, else
             PYTHS_ORACLE_PYTHON / `py -3.14`, verified at the exact patch) runs the row programs.
  js         the JS twin (V-U14): the same program compiled by the shipped `pyths compile --target js`, run on node
             against the shipped runtime (runtime/src, imported by file URL).
  wasmtime   the WASM kernel on wasmtime: each kernel decorated with the pip `@wasm` (auto mode, compile on first
             call) in a child interpreter that has pythscribe + wasmtime; per row the outcome AND the lane that ran it
             (server = the WASM kernel ran; anything else = refused, with the binding's fallback reason).
  glue       the WASM kernel through the node glue: each kernel as a `.ps` `@wasm` function compiled with
             `pyths compile --target js+wasm`; a refusal is the compiler's "`@wasm` ... cannot be honored" error; an
             admitted kernel is called through its emitted glue on node.

Both WASM legs carry a POSITIVE CONTROL (a numeric kernel that IS admitted today): a leg that cannot see an admission
would report "refused" for everything, vacuously; it fails instead.

EVERY subprocess goes through ONE spawner, tests/conformance/spawn.py::run_capped (Job Object ~1 GiB per process on
Windows / rlimits on POSIX, a timeout, an output budget), with at most spawn.MAX_JOBS (4) children alive at once.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import tokenize
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests" / "conformance"))
import spawn  # noqa: E402  (THE capped spawner)

RUNTIME_SRC = REPO / "runtime" / "src"
PINNED_PYTHON = "3.14.7"
CHILD_TIMEOUT = 300
OUT_LIMIT = 16 << 20
BATCH = 160
_EXE = ".exe" if sys.platform == "win32" else ""


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ORACLES = _load(REPO / "scripts" / "provision_oracles.py", "_a4_provision_oracles")
assert ORACLES.CPYTHON_PINS["3.14"] == PINNED_PYTHON


def pool(fn, items):
    """Run fn over items with at most spawn.MAX_JOBS children alive (every fn spawns at most one at a time)."""
    with ThreadPoolExecutor(max_workers=spawn.jobs()) as ex:
        return list(ex.map(fn, items))


def run(cmd, *, cwd=None, env=None, timeout=CHILD_TIMEOUT, oracle=False):
    return spawn.run_capped([str(c) for c in cmd], cwd=None if cwd is None else str(cwd), env=env, timeout=timeout,
                            oracle=oracle, out_limit=OUT_LIMIT)


# ------------------------------------------------------------------------------------------------- prerequisites
def probe_version(cmd) -> str | None:
    try:
        rc, out, _ = run([*cmd, "-I", "-c", "import platform; print(platform.python_version())"], timeout=60,
                         oracle=True)
    except OSError:
        return None
    return out.strip() if rc == 0 else None


def minor_command(minor: str) -> tuple[list[str] | None, str]:
    """The command of CPython `minor` at its EXACT pinned patch (ORACLES.CPYTHON_PINS) -- the provisioned build
    under PYTHSCRIBE_ORACLE_ROOT, else (no root) the Windows launcher / pythonX.Y on PATH, verified by running it.
    (cmd, '') or (None, why)."""
    want = ORACLES.CPYTHON_PINS[minor]
    root = os.environ.get(ORACLES.ORACLE_ROOT_ENV)
    if root:
        cands = [[str(ORACLES.cpython_exe(Path(root), minor))]]
    else:
        cands = []
        if minor == "3.14" and os.environ.get("PYTHS_ORACLE_PYTHON"):
            cands.append(spawn.oracle_argv())
        if shutil.which("py"):
            cands.append(["py", f"-{minor}"])
        if shutil.which(f"python{minor}"):
            cands.append([shutil.which(f"python{minor}")])
    seen = []
    for c in cands:
        v = probe_version(c)
        if v == want:
            return c, ""
        seen.append(f"{' '.join(c)} -> {v or 'absent'}")
    where = f"{ORACLES.ORACLE_ROOT_ENV}={root}" if root else "no provisioned root"
    return None, f"CPython {want} (the pinned {minor}) is not provisioned here ({where}; probed: {'; '.join(seen) or 'none'})"


def oracle_command() -> tuple[list[str] | None, str]:
    return minor_command("3.14")


def pyths_bin() -> str | None:
    for env in ("PYTHSCRIBE_PYTHS", "PYTHS_BIN"):
        v = os.environ.get(env)
        if v and Path(v).is_file():
            return v
    p = REPO / "target" / "release" / f"pyths{_EXE}"
    if p.is_file():
        return str(p)
    return shutil.which("pyths")


def tf_pyths_bin() -> str | None:
    """The `--features pyths_cli/test-faults` compiler (`pyths --test-fault NAME`): PYTHSCRIBE_PYTHS_TEST_FAULTS, else
    target/test-faults/release/pyths (the build scripts/pip_suite_gate.sh makes). The codegen-side mutants of the A.4
    gates run through it; a release `pyths` has no `--test-fault` flag."""
    v = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS")
    if v and Path(v).is_file():
        return v
    p = REPO / "target" / "test-faults" / "release" / f"pyths{_EXE}"
    return str(p) if p.is_file() else None


def node_bin() -> str | None:
    return shutil.which("node")


# ------------------------------------------------------------------------------------------------- program text
# HTML-tag-named bindings are forbidden in .ps source (the "PSX intrinsic-tag naming rule"); the generator keeps
# the spec's spelling (`s`, `i`, ...) and the renderer renames them token-wise, so every emitted program complies.
RENAME = {"s": "sv", "u": "uv", "i": "ix", "b": "bv", "p": "part", "a": "head", "q": "qv"}


def rename(src: str) -> str:
    toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    edits = []
    for n, t in enumerate(toks):
        if t.type == tokenize.NAME and t.string in RENAME:
            prev = toks[n - 1] if n else None
            if prev is not None and prev.type == tokenize.OP and prev.string in (".", "!"):
                continue  # an attribute, or an f-string conversion (`{x!s}`): never a binding
            edits.append((t.start, t.end, RENAME[t.string]))
    lines = src.splitlines(keepends=True)
    for (r0, c0), (r1, c1), new in sorted(edits, reverse=True):
        assert r0 == r1
        ln = lines[r0 - 1]
        lines[r0 - 1] = ln[:c0] + new + ln[c1:]
    return "".join(lines)


def fn_name(kid: str) -> str:
    return "k_" + re.sub(r"\W", "_", kid)


def kernel_def(k, *, decorate: bool = False) -> str:
    params = ", ".join(f"{n}: {t}" for n, t in k.params)
    body = "".join(f"    {ln}\n" for ln in k.body)
    deco = "@wasm\n" if decorate else ""
    return rename(f"{deco}def {fn_name(getattr(k, 'kid', None) or k.sid)}({params}) -> {k.ret}:\n{body}")


def helpers_of(k) -> list[str]:
    return ["\n".join(h) + "\n" for h in getattr(k, "helpers", ())]


def lit(v) -> str:
    """A source literal for an argument value; strings are rebuilt from code points (no source-encoding dependence,
    NUL and astral code points included)."""
    if isinstance(v, str):
        return f"_u_s({[ord(c) for c in v]!r})" if v else "''"
    if isinstance(v, float):
        if v != v:
            return "float('nan')"
        if v in (float("inf"), float("-inf")):
            return f"float('{'-' if v < 0 else ''}inf')"
        return repr(v)
    return repr(v)


PRELUDE = '''import json

def _u_enc(x):
    if isinstance(x, bool):
        return ["b", x]
    if x is None:
        return ["n"]
    if isinstance(x, int):
        return ["i", str(x)]
    if isinstance(x, float):
        return ["f", repr(x)]
    if isinstance(x, str):
        return ["s", [ord(c) for c in x]]
    if isinstance(x, tuple):
        return ["t", [_u_enc(v) for v in x]]
    if isinstance(x, list):
        return ["l", [_u_enc(v) for v in x]]
    return ["r", [ord(c) for c in repr(x)]]

def _u_run(f):
    try:
        return ["ok", _u_enc(f())]
    except Exception as e:
        return ["err", type(e).__name__, [ord(c) for c in str(e)]]

def _u_s(cps):
    return "".join([chr(c) for c in cps])

_u_rows = []
'''
EPILOGUE = "\nprint('A4ROWS:' + json.dumps(_u_rows))\n"


def program(corpus, rows) -> str:
    kids, helpers = [], []
    for r in rows:
        if r.kid not in kids:
            kids.append(r.kid)
    parts = [PRELUDE]
    for kid in kids:
        for h in helpers_of(corpus.kernels[kid]):
            if h not in helpers:
                helpers.append(h)
    parts += [h + "\n" for h in helpers]
    parts += [kernel_def(corpus.kernels[kid]) + "\n" for kid in kids]
    for r in rows:
        parts.append(f"_u_rows.append(_u_run(lambda: {fn_name(r.kid)}({', '.join(lit(v) for v in r.args)})))\n")
    parts.append(EPILOGUE)
    return "".join(parts)


def decode_outcome(v):
    if v[0] == "ok":
        return ("ok", _dec(v[1]))
    if v[0] == "err":
        return ("err", v[1], "".join(map(chr, v[2])))
    return tuple(v)


def _dec(x):
    tag = x[0]
    if tag == "s":
        return ("s", "".join(map(chr, x[1])))
    if tag in ("l", "t"):
        return (tag, tuple(_dec(v) for v in x[1]))
    if tag == "n":
        return ("n",)
    return (tag, x[1])


def _rows_line(out: str):
    for ln in reversed(out.splitlines()):
        if ln.startswith("A4ROWS:"):
            return json.loads(ln[len("A4ROWS:"):])
    raise ValueError(f"no A4ROWS line in the output: {out[-600:]!r}")


def batches(rows, size=BATCH):
    return [rows[i:i + size] for i in range(0, len(rows), size)]


def harness_outcome(why: str):
    return ("harness", why)


# ------------------------------------------------------------------------------------------------- CPython leg
def oracle_env(extra=None) -> dict:
    env = os.environ | {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    env.update(extra or {})
    env["PYTHONHASHSEED"] = "0"
    return env


def run_cpython(cmd, corpus, rows, work: Path, tag="cpython") -> list:
    """Every row's outcome under the CPython command `cmd` (one process per batch)."""
    work.mkdir(parents=True, exist_ok=True)

    def one(ib):
        i, chunk = ib
        py = work / f"{tag}_{i}.py"
        py.write_text(program(corpus, chunk), encoding="utf-8", newline="\n")
        rc, out, err = run([*cmd, "-I", "-W", "ignore", str(py)], cwd=work, env=oracle_env(), oracle=True)
        try:
            return [decode_outcome(v) for v in _rows_line(out)]
        except (ValueError, json.JSONDecodeError):
            return [harness_outcome(f"{tag} rc={rc}: {(err or out)[-800:]}")] * len(chunk)
    return [o for part in pool(one, list(enumerate(batches(rows)))) for o in part]


# ------------------------------------------------------------------------------------------------- JS twin leg
_IMPORT_RES = (
    # #534 C6: the link prologue and the never-inline runtime modules (crm/<f>, crm_link, refused)
    (re.compile(r'(import\s+|from\s+)["\']pyths-runtime/(crm/[a-z0-9_]+|crm_link|refused)["\']'),
     lambda m: f'{m.group(1)}"{(RUNTIME_SRC / (m.group(2) + ".js")).as_uri()}"'),
    (re.compile(r'from\s+["\']pyths-runtime/stdlib/([A-Za-z0-9_]+)["\']'),
     lambda m: f'from "{(RUNTIME_SRC / "stdlib" / (m.group(1) + ".js")).as_uri()}"'),
    (re.compile(r'from\s+["\']pyths-runtime/asyncio["\']'), lambda m: f'from "{(RUNTIME_SRC / "asyncio.js").as_uri()}"'),
    (re.compile(r'from\s+["\']pyths-runtime(?:/react)?["\']'), lambda m: f'from "{(RUNTIME_SRC / "index.js").as_uri()}"'),
)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def rewire(js: Path) -> None:
    text = js.read_text(encoding="utf-8")
    for rx, fn in _IMPORT_RES:
        text = rx.sub(fn, text)
    js.write_text(text, encoding="utf-8", newline="\n")


def compile_ps(pyths: str, ps: Path, target: str, out_js: Path):
    env = os.environ | {"PYTHS_NO_CACHE": "1",
           "PYTHS_WASM_OPT": str((ps.parent / ".no-wasm-opt").resolve())}   # the compiler's own optimizer OFF
    rc, out, err = run([pyths, "compile", str(ps), "--target", target, "-o", str(out_js), "--no-dts", "--quiet"],
                       cwd=ps.parent, env=env)
    return rc, _ANSI.sub("", out + err)


def first_error(log: str) -> str:
    for ln in log.splitlines():
        ln = ln.strip()
        if ln.lower().startswith("error"):
            return ln[:300]
    return (log.strip().splitlines() or [""])[0][:300]


def run_js(pyths: str, node: str, corpus, rows, work: Path) -> list:
    """Every row's outcome on the shipped JS path. A batch that does not compile is retried kernel by kernel, so one
    refused kernel never hides the other rows (its own rows get the ("compile", reason) outcome)."""
    work.mkdir(parents=True, exist_ok=True)

    def run_chunk(name, chunk):
        d = work / name
        d.mkdir(parents=True, exist_ok=True)
        ps = d / f"{name}.ps"
        ps.write_text(program(corpus, chunk), encoding="utf-8", newline="\n")
        js = d / f"{name}.mjs"
        rc, log = compile_ps(pyths, ps, "js", js)
        if rc != 0 or not js.is_file():
            return None, first_error(log)
        rewire(js)
        nrc, out, err = run([node, str(js)], cwd=d)
        try:
            return [decode_outcome(v) for v in _rows_line(out)], ""
        except (ValueError, json.JSONDecodeError):
            return [harness_outcome(f"node rc={nrc}: {(err or out)[-800:]}")] * len(chunk), ""

    def one(ib):
        i, chunk = ib
        got, why = run_chunk(f"js_{i}", chunk)
        if got is not None:
            return got
        res = {}
        for kid in dict.fromkeys(r.kid for r in chunk):
            krows = [r for r in chunk if r.kid == kid]
            g2, why2 = run_chunk(f"js_{i}_{fn_name(kid)}", krows)
            for r, o in zip(krows, g2 if g2 is not None else [("compile", why2)] * len(krows)):
                res[r.rid] = o
        return [res[r.rid] for r in chunk]
    return [o for part in pool(one, list(enumerate(batches(rows)))) for o in part]


# ------------------------------------------------------------------------------------------------- WASM: pip/wasmtime
POSITIVE_CONTROL = ("pc_add", "def k_pc_add(x: int) -> int:\n    return x + 1\n", (41,), ("ok", ("i", "42")))

PIP_DRIVER = r'''
import json, sys, importlib
sys.path.insert(0, sys.argv[1])
mod = importlib.import_module(sys.argv[2])
from pythscribe import binding_of
calls = json.loads(open(sys.argv[3], encoding="utf-8").read())


def arg(rec):  # the JSON argument record (never evaluated source)
    tag, v = rec
    return ("".join(map(chr, v)) if tag == "s" else int(v) if tag == "i" else float(v) if tag == "f"
            else bool(v) if tag == "b" else None)


out = []
for name, rid, recs in calls:
    f = getattr(mod, name)
    args = [arg(r) for r in recs]
    o = mod._u_run(lambda: f(*args))
    b = binding_of(f)
    out.append([rid, o, b.mode, b.fallback_reason, (b._jit_reason or b.mode_reason or "")[:400]])
print("A4PIP:" + json.dumps(out))
'''


def _pip_module_text(corpus, kids, decorate=True) -> str:
    parts = ["from pythscribe import wasm\n", PRELUDE.replace("_u_rows = []\n", "")]
    helpers = []
    for kid in kids:
        for h in helpers_of(corpus.kernels[kid]):
            if h not in helpers:
                helpers.append(h)
    parts += [h + "\n" for h in helpers]
    parts.append("@wasm\n" + POSITIVE_CONTROL[1] + "\n")
    parts += [kernel_def(corpus.kernels[kid], decorate=decorate) + "\n" for kid in kids]
    return "".join(parts)


def run_wasmtime(corpus, rows, work: Path, python: str | None = None) -> tuple[list, dict]:
    """Per row: ("refused", reason) when the pip `@wasm` binding did not bind the server (WASM) lane, else the
    kernel's outcome on the WASM lane. Returns (outcomes, positive-control record)."""
    python = python or sys.executable
    pyths = pyths_bin()
    work.mkdir(parents=True, exist_ok=True)
    kids = list(dict.fromkeys(r.kid for r in rows))
    groups = [kids[i::spawn.jobs()] for i in range(spawn.jobs())]
    # a SHORT private JIT-cache root (removed below): the cache key puts the deepest artifact file ~165 chars below
    # the root, so a root under a long work dir passes Windows MAX_PATH and the kernel silently runs as Python
    # (numrepr_lanes.short_jit_cache, the same rule; here the positive control would then go RED, loudly)
    cache = Path(tempfile.mkdtemp(prefix="a4j_"))

    def one(ig):
        i, gk = ig
        if not gk:
            return {}, None
        modname = f"a4_pip_kernels_{i}"
        (work / f"{modname}.py").write_text(_pip_module_text(corpus, gk), encoding="utf-8", newline="\n")
        calls = [[fn_name("pc_add"), "pc_add", [_arg_record(v) for v in POSITIVE_CONTROL[2]]]]
        calls += [[fn_name(r.kid), r.rid, [_arg_record(v) for v in r.args]] for r in rows if r.kid in set(gk)]
        cf = work / f"{modname}.calls.json"
        cf.write_text(json.dumps(calls), encoding="utf-8", newline="\n")
        drv = work / "a4_pip_driver.py"
        drv.write_text(PIP_DRIVER, encoding="utf-8", newline="\n")
        env = os.environ | {"PYTHSCRIBE_CACHE": str(cache), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
               "PYTHONPATH": os.pathsep.join([str(REPO), os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep)}
        env.pop("PYTHSCRIBE_NO_JIT", None)
        env.pop("PYTHSCRIBE_MODE", None)
        env.pop("PYTHSCRIBE_DISABLE_ARTIFACTS", None)
        if pyths:
            env["PYTHSCRIBE_PYTHS"] = pyths
        rc, out, err = run([python, str(drv), str(work), modname, str(cf)], cwd=work, env=env, timeout=900)
        got = None
        for ln in reversed(out.splitlines()):
            if ln.startswith("A4PIP:"):
                got = json.loads(ln[len("A4PIP:"):])
                break
        if got is None:
            return {r.rid: harness_outcome(f"pip leg rc={rc}: {(err or out)[-800:]}") for r in rows
                    if r.kid in set(gk)}, {"mode": None, "why": (err or out)[-400:]}
        res, pc = {}, None
        for rid, o, mode, reason, why in got:
            rec = decode_outcome(o) if mode == "server" else ("refused", reason or "?", " ".join(_ANSI.sub("", why).split()))
            if rid == "pc_add":
                pc = {"mode": mode, "outcome": decode_outcome(o), "why": why}
            else:
                res[rid] = rec
        return res, pc
    try:
        parts = pool(one, list(enumerate(groups)))
    finally:
        shutil.rmtree(cache, ignore_errors=True)
    merged, pcs = {}, []
    for res, pc in parts:
        merged.update(res)
        if pc is not None:
            pcs.append(pc)
    outcomes = [merged.get(r.rid, harness_outcome("pip leg: row not run")) for r in rows]
    return outcomes, {"records": pcs}


# ------------------------------------------------------------------------------------------------- WASM: node glue
NODE_DRIVER = r'''
const [entry, callsPath] = process.argv.slice(2);
const fs = await import("node:fs");
const { pathToFileURL } = await import("node:url");
const mod = await import(pathToFileURL(entry).href);
const calls = JSON.parse(fs.readFileSync(callsPath, "utf8"));
const S = (cps) => String.fromCodePoint(...cps);
// A4-F: an int crosses as a BigInt (exact past 2**53) and a float keeps inf / nan (repr spellings)
const F = (t) => (t === "inf" ? Infinity : t === "-inf" ? -Infinity : t === "nan" ? NaN : Number(t));
function enc(x) {
  if (x === null || x === undefined) return ["n"];
  if (typeof x === "boolean") return ["b", x];
  if (typeof x === "bigint") return ["i", x.toString()];
  if (typeof x === "number") return Number.isInteger(x) ? ["i", String(x)] : ["f", String(x)];
  if (typeof x === "string") return ["s", Array.from(x, (c) => c.codePointAt(0))];
  if (Array.isArray(x)) return ["l", x.map(enc)];
  return ["r", Array.from(String(x), (c) => c.codePointAt(0))];
}
const out = [];
for (const [name, rid, args] of calls) {
  const vals = args.map((a) => (a[0] === "s" ? S(a[1]) : a[0] === "i" ? BigInt(a[1]) : a[0] === "f" ? F(a[1]) : a[1]));
  try { out.push([rid, ["ok", enc(mod[name](...vals))]]); }
  catch (e) { out.push([rid, ["err", (e && (e.__pyname__ || e.name)) || "Error", []]]); }
}
console.log("A4GLUE:" + JSON.stringify(out));
'''


def _arg_record(v):
    if isinstance(v, str):
        return ["s", [ord(c) for c in v]]
    if isinstance(v, bool):
        return ["b", v]
    if isinstance(v, int):
        return ["i", str(v)]
    if isinstance(v, float):
        return ["f", repr(v)]
    return ["n", None]


def run_glue(pyths: str, node: str, corpus, rows, work: Path) -> tuple[list, dict]:
    """Per row: ("refused", the compiler's reason) when `pyths compile --target js+wasm` refuses the kernel's `@wasm`,
    else the outcome of calling the emitted glue on node. Returns (outcomes, positive-control record)."""
    work.mkdir(parents=True, exist_ok=True)
    kids = list(dict.fromkeys(r.kid for r in rows))
    by_kid = {}
    for r in rows:
        by_kid.setdefault(r.kid, []).append(r)
    drv = work / "a4_glue_driver.mjs"
    drv.write_text(NODE_DRIVER, encoding="utf-8", newline="\n")

    def one(kid):
        d = work / fn_name(kid)
        d.mkdir(parents=True, exist_ok=True)
        if kid == "pc_add":
            src, krows = "@wasm\n" + POSITIVE_CONTROL[1], None
        else:
            k = corpus.kernels[kid]
            src = "".join(helpers_of(k)) + kernel_def(k, decorate=True)
            krows = by_kid[kid]
        ps = d / "k.ps"
        ps.write_text(src, encoding="utf-8", newline="\n")
        rc, log = compile_ps(pyths, ps, "js+wasm", d / "k.js")
        if rc != 0 or not (d / "k.wasm").is_file():
            why = first_error(log) if rc != 0 else "no .wasm emitted"
            return kid, [("refused", "compile", why)] * (len(krows) if krows else 1)
        rewire(d / "k.js")
        if (d / "k.glue.js").is_file():
            rewire(d / "k.glue.js")
        calls = ([[fn_name("pc_add"), "pc_add", [_arg_record(41)]]] if krows is None else
                 [[fn_name(kid), r.rid, [_arg_record(v) for v in r.args]] for r in krows])
        (d / "calls.json").write_text(json.dumps(calls), encoding="utf-8", newline="\n")
        # A4-F: the GLUE module's own entries (a float parameter takes ANY JS number as a float; the k.js re-exports
        # are the exact-float `__pyx$` entries, which reroute an integral float -- 2.0, 1e300 -- to the JS twin)
        entry = d / "k.glue.js" if (d / "k.glue.js").is_file() else d / "k.js"
        nrc, out, err = run([node, str(drv), str(entry), str(d / "calls.json")], cwd=d)
        for ln in reversed(out.splitlines()):
            if ln.startswith("A4GLUE:"):
                got = json.loads(ln[len("A4GLUE:"):])
                return kid, [decode_outcome(o) for _, o in got]
        return kid, [harness_outcome(f"glue node rc={nrc}: {(err or out)[-600:]}")] * (len(krows) if krows else 1)
    res = dict(pool(one, ["pc_add", *kids]))
    pc = res.pop("pc_add")[0]
    got = {}
    for kid in kids:
        for r, o in zip(by_kid[kid], res[kid]):
            got[r.rid] = o
    return [got.get(r.rid, harness_outcome("glue leg: row not run")) for r in rows], {"outcome": pc}
