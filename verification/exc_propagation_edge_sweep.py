#!/usr/bin/env python3
"""A.5 exceptions fold -- the GENERATED EDGE SWEEP of the exception surface (C4 round 3; Codex C4 r2 BLOCKER at
`exc_propagation_shipped_binding.py:571`: messages were only bare raises or `"m"`, arguments were fixed, and `msg == ""`
emitted a bare `raise KeyError` where CPython's `raise KeyError("")` prints `KeyError: ''`).

The case space is GENERATED, never hand-picked, as the cross product of four axes:
  CLASSES      every arm of the shipped code table (`pyths_hir::exception_code`, parsed from the source of the tree this
               script lives in), plus a user subclass `U_<K>(K)` of each;
  ARGUMENTS    the catalogue `ARGS`: bare `raise K`, `K()`, `K("")`, `K("m")`, non-BMP, a lone surrogate, NUL, combining
               marks, an int, None, multiple args, a str-subclass instance;
  PATHS        `PATHS`: a raise in a function, in a method, through a nested try, a bare re-raise, `raise ... from`, an
               except-tuple -- each in the str-module glue kind (`@wasm def f(s: str) -> str`), the scalar glue kind
               (`def f(a: int) -> int`) and a catching probe (`def f(a: int) -> str` that observes in-program);
  OBSERVABLES  the escaping exception at each HOST: the js+wasm glue under node (`name`, `message`, constructor), the
               package runtime `pythscribe.runtime.ServerKernel` (the @wasm server path: `type`, `str(e)`, `repr(e)`,
               `e.args`, the MRO / isinstance chain), the inline `pyths run` path (the driver catches and prints
               `type | str | repr | args | isinstance chain`); the catching probe returns the caught HANDLER plus the
               same observables computed in-program. The Lean pin, where one exists, is the code-table decode bound by
               the binding's executed code-table leg (this sweep's rows on the planted codes are that leg's).
Every cell runs through the SHIPPED path (`pyths compile --target js+wasm`, `pyths run`, the emitted .wasm on the
server) against CPython 3.14.7 (`py -3.14`, a subprocess running the SAME source; `wasm` is the identity there).

A divergence is either FIXED-to-CPython (no pin) or a KNOWN-RED pin in `exc_edge_sweep_pins.json` (pre-existing on main
`d9a2a51a`, whose compiler and runtime sources are byte-identical to this branch's -- see EXC_EDGE_SWEEP_MAIN_VS_HEAD.md):
an unpinned divergence FAILS, and a pinned row that now equals CPython is a STALE PIN and FAILS (remove it in that change).

Paired RED controls (in-run, every mode):
  * `empty-msg-bare` -- the C4 r2 generator defect replanted: the SHIPPED source of the `K("")` cells is generated as the
    bare `raise K` (the oracle keeps `K("")`); every such catching-probe row must go RED (`args` `()` vs `('',)`);
  * `observable-dropped` -- the comparator with the `args` observable deleted from the expected side must go RED;
  * `row-dropped` -- the generated row set with one class removed must fail the coverage check;
  * `stale-pin` -- GREEN rows planted into the pins (one per observed host) must each be a STALE pin, and a pin naming
    no generated row must FAIL, through the run's own verdict (`judge`).
The `raise ... from` path also compares the cause (`type(e.__cause__).__name__`, `repr(e.__cause__)`) in the catching
probe, at `pyths run` and on the server.

Usage: python verification/exc_propagation_edge_sweep.py [--pyths PATH] [--no-glue] [--write-pins] [--json OUT]
                                                         [--mutant empty-msg-bare] [--limit N]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
# the CPython oracle: the interpreter the gate runs this file with (the binding spawns it with `sys.executable`, and
# the gate names that interpreter as `$ORACLE`), on every platform; the version check below pins it to 3.14.7
ORACLE_PY = [sys.executable]
PINS = HERE / "exc_edge_sweep_pins.json"
HIR_RS = REPO / "crates" / "pyths_hir" / "src" / "wasm_analysis.rs"
PAR, TIMEOUT = 4, 180

# ---- axis 1: the classes (generated from the shipped code table) ---------------------------------------------------


def code_table() -> list[tuple[int, str]]:
    txt = HIR_RS.read_text(encoding="utf-8")
    i = txt.index("fn exception_code")
    body = txt[i:txt.index("_ => return None", i)]
    rows = sorted((int(c), n) for n, c in re.findall(r'"([A-Za-z]+)"\s*=>\s*(\d+)', body))
    if len(rows) < 10:
        raise SystemExit(f"edge sweep: only {len(rows)} code-table arms parsed (the parser is stale)")
    return rows


def classes(rows) -> list[tuple[str, str]]:
    """(raised class, its builtin base): each code-table class, then a user subclass of each."""
    return [(n, n) for _, n in rows] + [(f"U_{n}", n) for _, n in rows]


# ---- axis 2: the argument catalogue --------------------------------------------------------------------------------
ARGS = {  # id -> the call's argument text (None: the bare class, `raise K`)
    # the lone surrogate is built at run time: a lone-surrogate str literal is refused at compile time
    # (`refusal:lone-surrogate-literal`), which would refuse every cell of the module that holds it
    "bare": None, "noargs": "", "empty": '""', "m": '"m"', "nonbmp": '"\\U0001d538"', "surrogate": "chr(0xD800)",
    "nul": '"a\\x00b"', "combining": '"e\\u0301"', "int": "42", "none": "None", "multi": '"a", 1', "strsub": 'S("m")',
}

# ---- axis 3: the access paths ----------------------------------------------------------------------------------------
OTHER = ["AssertionError", "ZeroDivisionError", "IndexError", "TypeError"]


def unrelated(base: str) -> list[str]:
    """Two builtin handler names that do NOT catch `base` (or its user subclass), by CPython's own MRO."""
    mro = {c.__name__ for c in getattr(__import__("builtins"), base).__mro__}
    return [o for o in OTHER if o not in mro][:2]


def raise_expr(cls: str, arg) -> str:
    return cls if arg is None else f"{cls}({arg})"


def path_body(path: str, cls: str, base: str, x: str, sent: str, i: int) -> tuple[list[str], list[str]]:
    """(module-level prelude lines, f's body lines at indent 0) for `path` raising expression `x`."""
    o1, o2 = unrelated(base)
    if path == "func":
        return [], [f"raise {x}"]
    if path == "method":
        return [f"class M{i}:", "    def go(self) -> None:", f"        raise {x}", ""], [f"M{i}().go()"]
    if path == "nested":
        return [], ["try:", "    try:", f"        raise {x}", f"    except {o1}:", f"        return {sent}",
                    f"except {o2}:", f"    return {sent}"]
    if path == "reraise":
        return [], ["try:", f"    raise {x}", f"except {cls}:", "    raise"]
    if path == "from":
        return [], [f'raise {x} from ValueError("c")']
    if path == "tuple":
        return [], ["try:", f"    raise {x}", f"except ({o1}, {cls}) as e:", "    raise e"]
    raise KeyError(path)


PATHS = ["func", "method", "nested", "reraise", "from", "tuple"]
KINDS = {  # probe kind -> (signature template, return-on-fallthrough, sentinel, the call's args)
    "str": ("@wasm\ndef {fn}(s: str) -> str:", "s", '"s"', ["a"]),
    "scalar": ("def {fn}(a: int) -> int:", "a", "-1", [3]),
    "catch": ("def {fn}(a: int) -> str:", '"no-raise"', '"sent"', [3]),
}
OBS_FN = ('def _obs(h: str, e: Exception) -> str:\n'
          '    return h + "|" + type(e).__name__ + "|" + str(e) + "|" + repr(e) + "|" + repr(e.args) + "|" + '
          'str(isinstance(e, Exception)) + str(isinstance(e, LookupError)) + str(isinstance(e, ArithmeticError))\n\n')
# the `raise ... from` path's extra observable (Fable C4 r3 SHOULD-FIX: the path was generated but its `__cause__` never
# compared): the cause's class and repr, appended on that path only (CPython: `ValueError|ValueError('c')`)
CAUSE = ' + "|" + type(e.__cause__).__name__ + "|" + repr(e.__cause__)'
OBSC_FN = 'def _obsc(h: str, e: Exception) -> str:\n    return _obs(h, e)' + CAUSE + '\n\n'


def prelude(rows, path: str | None = None) -> str:
    return ("class S(str):\n    pass\n\n" + "".join(f"class U_{n}({n}):\n    pass\n\n" for _, n in rows) + OBS_FN
            + (OBSC_FN if path == "from" else ""))


def gen_fn(kind: str, path: str, cls: str, base: str, arg, i: int, mutant: str | None) -> str:
    sig, fall, sent, _ = KINDS[kind]
    if mutant == "empty-msg-bare" and arg == '""':  # the C4 r2 generator defect, replanted (shipped side only)
        arg = None
    pre, body = path_body(path, cls, base, raise_expr(cls, arg), sent, i)
    fn = f"f{i}"
    if kind == "catch":
        ob = "_obsc" if path == "from" else "_obs"
        inner = ["try:"] + ["    " + b for b in body] + [
            "except (ArithmeticError, LookupError) as e:", f'    return {ob}("arith|lookup", e) + "|" + str(isinstance(e, '
            f'{base}))', f"except {cls} as e:", f'    return {ob}("{cls}", e) + "|" + str(isinstance(e, {base}))',
            "except Exception as e:", f'    return {ob}("Exception", e) + "|" + str(isinstance(e, {base}))']
        body = inner
    lines = pre + [sig.format(fn=fn)] + ["    " + b for b in body] + [f"    return {fall}", ""]
    return "\n".join(lines) + "\n"


def generate(rows, limit=None):
    """Every cell: {id, kind, path, cls, base, arg_id, arg, fn, args}."""
    cells, i = [], 0
    for kind in KINDS:
        for path in PATHS:
            for cls, base in classes(rows):
                for aid, arg in ARGS.items():
                    cells.append(dict(id=f"{kind}/{path}/{cls}/{aid}", kind=kind, path=path, cls=cls, base=base,
                                      arg_id=aid, arg=arg, fn=f"f{i}", i=i, args=KINDS[kind][3]))
                    i += 1
    return cells[:limit] if limit else cells


def select(cells, pattern):
    return [c for c in cells if re.search(pattern, c["id"])] if pattern else cells


# ---- the oracle: CPython 3.14.7 in a subprocess ---------------------------------------------------------------------
ORACLE = r'''
import json, sys, traceback
src = open(sys.argv[1], encoding="utf-8").read()
ns = {"wasm": lambda f: f}
exec(compile(src, "<sweep>", "exec"), ns)
out = {}
for fn, args in json.loads(open(sys.argv[2], encoding="utf-8").read()):
    try:
        out[fn] = {"ok": True, "v": ns[fn](*args)}
    except Exception as e:
        out[fn] = {"ok": False, "type": type(e).__name__, "str": str(e), "repr": repr(e), "args": repr(e.args),
                   "mro": [c.__name__ for c in type(e).__mro__], "line": traceback.format_exception_only(e)[-1].rstrip("\n"),
                   "cause": type(e.__cause__).__name__ if e.__cause__ is not None else None,
                   "cause_t": type(e.__cause__).__name__, "cause_r": repr(e.__cause__),
                   "obs": "drv|" + type(e).__name__ + "|" + str(e) + "|" + repr(e) + "|" + repr(e.args) + "|"
                          + str(isinstance(e, Exception)) + str(isinstance(e, LookupError)) + str(isinstance(e, ArithmeticError))}
print(json.dumps({"version": sys.version.split()[0], "out": out}))
'''

DRV = r"""
import { readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
// ROUTE probe (wasmfinal1 r2, review D): every WebAssembly instance the glue makes is wrapped so that each call of an
// exported function is counted by name; a row then states whether its function's WASM export actually ran (`wasm`)
// or the call was served by JavaScript (the JS twin after a boundary refusal, or a JS-routed function).
const calls = {};
const _inst = WebAssembly.instantiate;
WebAssembly.instantiate = async function (m, imp) {
  const r = await _inst.call(WebAssembly, m, imp);
  const wrap = (inst) => {
    const ex = {};
    for (const [k, v] of Object.entries(inst.exports))
      ex[k] = typeof v === "function" ? function (...a) { calls[k] = (calls[k] || 0) + 1; return v.apply(this, a); } : v;
    return { exports: ex };
  };
  return r instanceof WebAssembly.Instance ? wrap(r) : { module: r.module, instance: wrap(r.instance) };
};
const rt = await import("pyths-runtime");
const chainOf = (x) => {  // the raised object's class chain: its constructor, then each JS base class by name
  const chain = [];
  for (let c = x && x.constructor; typeof c === "function" && c !== Function.prototype; c = Object.getPrototypeOf(c)) chain.push(c.name);
  return chain;
};
// class identity (review C; #768 finding 1: read from the PROTOTYPE chain, never from `x.constructor`). `inst`: for each
// name of CPython's MRO, `x instanceof` the program's own class of that name (the module's export) or the runtime's
// builtin class; null = no such class to test against. `chain`: position i of the raised object's prototype chain is
// named mro[i] only if it IS the prototype of that class (then `Error`: Error.prototype); any other prototype is named
// "?<its own constructor's name, or anon>". `leaf`: the object's own prototype IS the prototype of the module's class
// `cls` (a subclass whose prototype lost its own `constructor`, or a same-named stranger, is not).
const classOf = (mod, n) => { const C = mod[n] ?? rt[n]; return typeof C === "function" ? C : null; };
const protoChain = (mod, x, mro) => {
  const names = [...mro, "Error"], want = [...mro.map((n) => classOf(mod, n)?.prototype), Error.prototype], out = [];
  let p = x === null || x === undefined ? null : Object.getPrototypeOf(Object(x));
  for (let i = 0; p && p !== Object.prototype && i < 64; p = Object.getPrototypeOf(p), i++) {
    if (i < want.length && want[i] !== undefined && p === want[i]) { out.push(names[i]); continue; }
    const own = Object.getOwnPropertyDescriptor(p, "constructor");
    out.push("?" + (own && typeof own.value === "function" ? own.value.name : "anon"));
  }
  return out;
};
const ident = (mod, x, cls, mro) => ({
  chain: protoChain(mod, x, mro),
  leaf: x !== null && x !== undefined && typeof mod[cls] === "function" && Object.getPrototypeOf(Object(x)) === mod[cls].prototype,
  inst: mro.map((n) => { const C = classOf(mod, n); return C ? x instanceof C : null; }) });
const obs = (mod, x, cls, mro) => ({ ok: false, name: x && x.name, ctor: x && x.constructor && x.constructor.name,
  msg: x && x.message, ...(mro ? ident(mod, x, cls, mro) : { chain: chainOf(x) }) });
const jobs = JSON.parse(await readFile(process.argv[2], "utf8"));
const res = {};
for (const [module, fn, args, id] of jobs) {
  let mod;
  try { mod = await import(pathToFileURL(module).href); }
  catch (e) { res[fn] = { ok: false, name: "ImportFailure", msg: String(e && e.message).slice(0, 200) }; continue; }
  const before = calls[fn] || 0;
  try { const v = mod[fn](...args); res[fn] = { ok: true, v: v === undefined ? null : v }; }
  catch (e) {
    res[fn] = obs(mod, e, id && id.cls, id && id.mro);
    if (id && id.plant) {
      // the identity controls, built from the REAL caught object: a wrong leaf class above the right chain; a chain of
      // unrelated constructors that only share the expected names; the right object with a wrong message
      const W = { Wrong: class extends e.constructor {} }.Wrong;
      const wl = new W(e.message);
      let B = Error;
      for (const n of [...id.mro].reverse()) B = { [n]: class extends B {} }[n];
      const sn = new B(e.message); Object.defineProperty(sn, "name", { value: e.name });
      const wm = new e.constructor(String(e.message) + "!");
      // #768 finding 1: a subclass whose prototype has its own `constructor` deleted (its instances inherit the
      // expected class's `constructor`)
      const L = { Wrong: class extends e.constructor {} }.Wrong;
      delete L.prototype.constructor;
      const lc = new L(e.message);
      res[fn].plants = { "wrong-leaf": obs(mod, wl, id.cls, id.mro), "same-name": obs(mod, sn, id.cls, id.mro),
                         "wrong-msg": obs(mod, wm, id.cls, id.mro), "lost-ctor": obs(mod, lc, id.cls, id.mro) };
    }
  }
  res[fn].wasm = (calls[fn] || 0) > before;
}
process.stdout.write(JSON.stringify(res));
"""


def sh(cmd, cwd=None, timeout=TIMEOUT):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="surrogateescape",
                              cwd=cwd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "TIMEOUT")


class Unit:
    """One compiled source module (a group of cells): its .ps, the js+wasm output, and per-host observations."""

    def __init__(self, d: Path, cells, src: str):
        self.d, self.cells, self.src = d, cells, src
        d.mkdir(parents=True, exist_ok=True)
        (d / "m.ps").write_text(src, encoding="utf-8", errors="surrogatepass")
        self.compile_err = None


def build_units(cells, rows, work: Path, mutant):
    """The str kind compiles PER FUNCTION (an explicit `@wasm` the compiler cannot honour refuses the whole module, so a
    refused cell is re-emitted without `@wasm`: its JS route is still observed). Other kinds: one module per path."""
    units = []
    for kind in KINDS:
        for path in PATHS:
            pre = prelude(rows, path)
            group = [c for c in cells if c["kind"] == kind and c["path"] == path]
            if not group:
                continue
            if kind == "str":
                for c in group:
                    units.append(Unit(work / f"{kind}_{path}_{c['i']}", [c],
                                      pre + gen_fn(kind, path, c["cls"], c["base"], c["arg"], c["i"], mutant)))
            else:
                units.append(Unit(work / f"{kind}_{path}", group, pre + "".join(
                    gen_fn(kind, path, c["cls"], c["base"], c["arg"], c["i"], mutant) for c in group)))
    return units


def compile_unit(pyths: Path, u: Unit):
    r = sh([str(pyths), "compile", str(u.d / "m.ps"), "--target", "js+wasm", "-o", str(u.d / "m.js")])
    if r.returncode != 0 and len(u.cells) == 1 and "cannot be honored" in (r.stderr or "") and \
            u.src.count("@wasm\n") == 1:
        u.route = "wasm-refused->js"
        (u.d / "m.ps").write_text(u.src.replace("@wasm\n", ""), encoding="utf-8", errors="surrogatepass")
        r = sh([str(pyths), "compile", str(u.d / "m.ps"), "--target", "js+wasm", "-o", str(u.d / "m.js")])
    if r.returncode != 0:
        u.compile_err = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or ["?"]
        u.compile_full = r.stderr or r.stdout or ""
    return u


def oracle_unit(u: Unit, oracle_src: str | None = None):
    """CPython on the ORACLE source (the un-mutated generator); `oracle_src` overrides it for the mutant control."""
    p = u.d / "oracle.py"
    p.write_text(oracle_src if oracle_src is not None else u.oracle_src, encoding="utf-8", errors="surrogatepass")
    (u.d / "oracle_jobs.json").write_text(json.dumps([[c["fn"], c["args"]] for c in u.cells]), encoding="utf-8")
    (u.d / "oracle_drv.py").write_text(ORACLE, encoding="utf-8")
    r = sh([*ORACLE_PY, "-I", "-X", "utf8", str(u.d / "oracle_drv.py"), str(p), str(u.d / "oracle_jobs.json")])
    if r.returncode != 0:
        raise RuntimeError(f"oracle failed for {u.d.name}: {r.stderr[-400:]}")
    o = json.loads(r.stdout)
    if o["version"] != "3.14.7":
        raise RuntimeError(f"oracle is CPython {o['version']}, not 3.14.7")
    u.cpy = o["out"]
    return u


def glue_unit(u: Unit):
    if u.compile_err:
        return u
    (u.d / "_drv.mjs").write_text(DRV, encoding="utf-8")
    def ident(c):  # a raising user-class cell: the class and CPython's MRO the glue object is checked against
        cp = u.cpy.get(c["fn"], {})
        if c.get("cls", "") == c.get("base", "") or cp.get("ok", True):
            return None
        return {"cls": c["cls"], "mro": [m for m in cp["mro"] if m != "object"], "plant": True}
    (u.d / "_jobs.json").write_text(json.dumps([[str(u.d / "m.js"), c["fn"], c["args"], ident(c)] for c in u.cells]),
                                    encoding="utf-8")
    r = sh([shutil.which("node"), "--no-warnings", str(u.d / "_drv.mjs"), str(u.d / "_jobs.json")], cwd=str(u.d))
    u.glue = json.loads(r.stdout) if r.returncode == 0 else {c["fn"]: {"ok": False, "name": "NodeFailure",
                                                                       "msg": (r.stderr or "")[-200:]} for c in u.cells}
    return u


def run_unit_inline(pyths: Path, u: Unit):
    """The inline `pyths run` path: the module plus a driver that calls every cell and prints one repr per line."""
    if u.cells[0]["kind"] == "str":
        return u  # the str kind's body is the scalar kind's; its inline route is covered there
    drv = ["", "def _main() -> None:"]
    for c in u.cells:
        a = ", ".join(repr(x) for x in c["args"])
        drv += ["    try:", f"        print(repr({c['fn']}({a})))", "    except Exception as e:",
                '        print(repr("drv|" + type(e).__name__ + "|" + str(e) + "|" + repr(e) + "|" + repr(e.args) + "|" + '
                'str(isinstance(e, Exception)) + str(isinstance(e, LookupError)) + str(isinstance(e, ArithmeticError))'
                + (CAUSE if c["path"] == "from" else "") + '))']
    drv += ["", "_main()", ""]
    p = u.d / "run.ps"
    p.write_text(u.src + "\n".join(drv), encoding="utf-8", errors="surrogatepass")
    r = sh([str(pyths), "run", str(p)], cwd=str(u.d))
    lines = (r.stdout or "").splitlines()
    u.inline = {c["fn"]: (lines[k] if k < len(lines) else f"<missing; exit {r.returncode}: "
                          f"{(r.stderr or '').strip().splitlines()[-1:]}>") for k, c in enumerate(u.cells)}
    # the CPython twin of the same driver, printed the same way
    q = u.d / "run_oracle.py"
    q.write_text("wasm = lambda f: f\n" + u.oracle_src + "\n".join(drv), encoding="utf-8", errors="surrogatepass")
    r2 = sh([*ORACLE_PY, "-I", "-X", "utf8", str(q)], cwd=str(u.d))
    l2 = (r2.stdout or "").splitlines()
    u.inline_cpy = {c["fn"]: (l2[k] if k < len(l2) else "<missing>") for k, c in enumerate(u.cells)}
    return u


def server_unit(u: Unit):
    from pythscribe.runtime import Sandbox, ServerKernel
    u.server = {}
    w = u.d / "m.wasm"
    if u.compile_err or not w.is_file():
        return u
    k = ServerKernel.from_wasm(w, name="m", sandbox=Sandbox(fuel=10_000_000))
    for c in u.cells:
        if c["fn"] not in k.exports:
            continue
        kind = c["kind"]
        pt, rt = (["str"], "str") if kind == "str" else (["int"], "str" if kind == "catch" else "int")
        try:
            r = k.call(c["fn"], pt, list(c["args"]), read_back=[], return_type=rt)
            u.server[c["fn"]] = {"ok": True, "v": r.value}
        except Exception as e:  # noqa: BLE001
            u.server[c["fn"]] = {"ok": False, "type": type(e).__name__, "str": str(e), "repr": repr(e),
                                 "args": repr(e.args), "mro": [x.__name__ for x in type(e).__mro__],
                                 "cause_t": type(e.__cause__).__name__, "cause_r": repr(e.__cause__)}
    return u


# ---- comparison: one row per (cell, host) ----------------------------------------------------------------------------


def expect(cpy: dict, host: str, drop: str | None = None, route: str = "wasm", cause: bool = False,
           user: tuple | None = None) -> dict:
    """The CPython observable set a host must reproduce (`drop`: the observable-dropped control). At the glue the two
    routes have two conventions, each bound to its CPython twin: a WASM-routed raise of a BUILTIN class surfaces as the
    bridge's `Error(name)` whose `message` is CPython's exception LINE (`Name` / `Name: str(e)`, `__check_err`; the
    binding's contract); a JS-routed raise surfaces as the pyths runtime's exception object, whose `message` is
    `str(e)`. A raise of a USER class (`user` = (class, builtin base)) runs on the JS route (a function that raises a
    class of its own module has no kernel, #761): its `message` is `str(e)` and its IDENTITY is CPython's:
    the object is an instance of the program's own class and of every class of CPython's MRO (`inst`), its own
    prototype IS the module's class's prototype (`leaf`), and its prototype chain, each position the prototype of the
    class of that name, is CPython's MRO in order from the class itself, then the JS `Error` root (`chain`; #768
    finding 1: read from prototypes, never from `constructor`)."""
    if cpy["ok"]:
        e = {"ok": True, "v": cpy["v"]}
    elif host == "glue" and user:
        mro = [m for m in cpy["mro"] if m != "object"]
        e = {"ok": False, "name": cpy["type"], "msg": cpy["str"], "chain": mro + ["Error"], "leaf": True,
             "inst": [True] * len(mro)}
    elif host == "glue":
        e = {"ok": False, "name": cpy["type"], "msg": cpy["line"] if route == "wasm" else cpy["str"]}
    elif host == "server":
        e = {"ok": False, "type": cpy["type"], "str": cpy["str"], "repr": cpy["repr"], "args": cpy["args"],
             "mro": [m for m in cpy["mro"] if m != "object"]}
        if cause:  # the `raise ... from` path: the cause's class and repr (the glue's Error carries no cause)
            e.update(cause_t=cpy["cause_t"], cause_r=cpy["cause_r"])
    else:
        raise KeyError(host)
    if drop:
        e.pop(drop, None)
    return e


def observed(o: dict, host: str, cause: bool = False, user: tuple | None = None) -> dict:
    if o.get("ok"):
        return {"ok": True, "v": o["v"]}
    if host == "glue" and user:
        return {"ok": False, "name": o.get("name"), "msg": o.get("msg"), "chain": o.get("chain"), "leaf": o.get("leaf"),
                "inst": o.get("inst")}
    if host == "glue":
        return {"ok": False, "name": o.get("name"), "msg": o.get("msg")}
    r = {"ok": False, "type": o["type"], "str": o["str"], "repr": o["repr"], "args": o["args"],
         "mro": [m for m in o["mro"] if m != "object"]}
    if cause:
        r.update(cause_t=o["cause_t"], cause_r=o["cause_r"])
    return r


def rows_of(units, glue: bool, drop=None) -> dict:
    """{row id: {"want": .., "got": .., "route": ..}} over every host that applies to every cell."""
    out = {}
    for u in units:
        for c in u.cells:
            cpy = u.cpy[c["fn"]]
            route = getattr(u, "route", None)
            if u.compile_err:
                out[c["id"] + "@compile"] = {"want": "compiles", "got": "compile-error: " + u.compile_err[0][:160],
                                             "route": "refused-loud"}
                continue
            onwasm = c["fn"] in getattr(u, "server", {})
            route = route or ("wasm" if onwasm else "js")
            if glue:
                g = u.glue.get(c["fn"], {"ok": False, "name": "Missing", "msg": None})
                if c["kind"] == "catch" and cpy["ok"]:
                    out[c["id"] + "@glue"] = {"want": _drop_v(cpy, drop) if drop else expect(cpy, "glue"),
                                              "got": observed(g, "glue"), "route": route}
                else:
                    user = (c["cls"], c["base"]) if c["cls"] != c["base"] else None
                    out[c["id"] + "@glue"] = {"want": expect(cpy, "glue", drop, route, user=user),
                                              "got": observed(g, "glue", user=user), "route": route}
                if c["arg_id"] == "surrogate":
                    # review D: a lone surrogate in a raised message is refused on WASM (`[raise-args]` for the
                    # `chr(0xD800)` call), so these rows are JavaScript-route rows; the measured route is compared
                    out[c["id"] + "@glue"]["want"] = {**out[c["id"] + "@glue"]["want"], "route": "js"}
                    out[c["id"] + "@glue"]["got"] = {**out[c["id"] + "@glue"]["got"],
                                                     "route": "wasm" if g.get("wasm") else "js"}
            if onwasm:
                cz = c["path"] == "from"
                out[c["id"] + "@server"] = {"want": expect(cpy, "server", drop, cause=cz),
                                            "got": observed(u.server[c["fn"]], "server", cz), "route": route}
            if hasattr(u, "inline"):
                out[c["id"] + "@inline"] = {"want": u.inline_cpy[c["fn"]], "got": u.inline[c["fn"]], "route": "inline"}
    return out


def _drop_v(cpy, drop):
    """The catching probe's value is the `|`-joined observable string; `args` is its 5th field."""
    v = cpy["v"].split("|")
    if drop == "args" and len(v) > 4:
        v[4] = "<dropped>"
    return {"ok": True, "v": "|".join(v)}


def classify(rows: dict, pins: dict):
    ok, red, fails, stale = [], [], [], []
    for rid, r in sorted(rows.items()):
        same = r["want"] == r["got"]
        pin = pins.get(rid)
        if same and pin is None:
            ok.append(rid)
        elif same:
            stale.append(rid)
        elif pin is not None and pin == r["got"]:
            red.append(rid)
        else:
            fails.append(rid)
    return ok, red, fails, stale


def judge(R: dict, pins: dict, glue: bool, full: bool):
    """The ratchet verdict (ONE authority, used by the run and by the `stale-pin` control): an unpinned divergence
    FAILS; a pinned row that equals CPython is a STALE pin and FAILS; in a full run a pin naming no generated row FAILS
    (a pin of a host this run did not observe -- `--no-glue`: the glue and inline arms -- is not stale)."""
    ok, red, bad, stale = classify(R, pins)
    fails = [f"{len(bad)} unpinned divergence(s)"] if bad else []
    fails += [f"{len(stale)} STALE pin(s) (row now equals CPython: remove it): {stale[:5]}"] if stale else []
    if full:
        missing = sorted(p for p in set(pins) - set(R) if glue or p.endswith(("@server", "@compile")))
        if missing:
            fails.append(f"{len(missing)} pin(s) name no generated row (stale): {missing[:3]}")
    return ok, red, bad, stale, fails


def coverage(cells, rows) -> list[str]:
    want = {(c["kind"], c["path"], c["cls"], c["arg_id"]) for c in cells}
    full = {(k, p, cls, a) for k in KINDS for p in PATHS for cls, _ in classes(rows) for a in ARGS}
    bad = []
    if want != full:
        bad.append(f"coverage: {len(full - want)} generated cell(s) missing (e.g. {sorted(full - want)[:2]})")
    return bad


class Peak(threading.Thread):
    """Peak RSS of this process plus its children (sampled every 0.2 s)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.peak, self.stop = 0, False

    def run(self):
        try:
            import psutil
        except ImportError:
            return
        me = psutil.Process()
        while not self.stop:
            try:
                tot = me.memory_info().rss + sum(c.memory_info().rss for c in me.children(recursive=True))
                self.peak = max(self.peak, tot)
            except Exception:  # noqa: BLE001 -- a child that exited mid-sample
                pass
            time.sleep(0.2)


def run_all(pyths: Path, cells, rows, work: Path, glue: bool, mutant=None, inline=True):
    oracle_units = build_units(cells, rows, work / "oracle_src", None)
    units = build_units(cells, rows, work / ("ship" if not mutant else f"ship_{mutant}"), mutant)
    for u, ou in zip(units, oracle_units):
        u.oracle_src = ou.src
    nm = work / "node_modules" / "pyths-runtime"  # ONE copy of this tree's JS runtime; node resolves it upward
    if glue and not nm.exists():
        shutil.copytree(REPO / "runtime", nm, ignore=shutil.ignore_patterns("node_modules", "test*", "*.md"))
    with ThreadPoolExecutor(PAR) as ex:
        list(ex.map(lambda u: compile_unit(pyths, u), units))
        list(ex.map(oracle_unit, units))
        if glue:
            list(ex.map(glue_unit, units))
        if inline:
            list(ex.map(lambda u: run_unit_inline(pyths, u), units))
    for u in units:
        server_unit(u)
    return units


# ---- the lone-surrogate family (wasmfinal1 r2, review D) --------------------------------------------------------------
# What is reachable today, checked exactly: (a) a lone surrogate passed IN as the str argument of a `@wasm` kernel and
# returned or raised from it, on every route the sweep has (glue under node, the server kernel, `pyths run`); (b) whether
# a lone surrogate can reach a WebAssembly `raise` message at all. Each row's id NAMES the route it must run on
# (`@glue:wasm`, `@glue:js-twin`, `@server:boundary-refused`, ...) and the measured route is part of the compared value,
# so a row that ran on another route than its id says is RED (control: `surrogate-guard-stripped`).
SURR_ARGS = {"lone": "\ud800", "mid": "a\udc00b", "wf": "\U0001d538"}  # wf: the well-formed positive control
SURR_OPS = {  # op -> (return annotation, body)
    "ret": ("str", ["return s"]),
    "cat": ("str", ['return s + "x"']),
    "len": ("int", ["return len(s)"]),
    "idx": ("str", ["return s[0]"]),
    # ValueError: its CPython line `ValueError: m` is the bridge's (KeyError's repr'd line is a separate, pinned gap)
    "raise": ("str", ["if len(s) == 1:", '    raise ValueError("m")', "return s"]),
    "raise-user": ("str", ["if len(s) == 1:", '    raise U_ValueError("m")', "return s"]),
}
SURR_MSG = {  # (b): the forms that would put a lone surrogate into a raised message, each under an explicit `@wasm`
    "raise-arg": ("str", ["raise KeyError(s)"]),
    "raise-chr": ("str", ["raise KeyError(chr(0xD800))"]),
    "raise-lit": ("str", ['raise KeyError("\\ud800")']),
    "make-chr": ("str", ["return s + chr(0xD800)"]),
}
SURR_PRE = "class U_ValueError(ValueError):\n    pass\n\n"
# #768 finding 2: the expected route of each form WITHOUT `@wasm`, fixed here and never derived from the compiler's
# result. `glue:js`: the module compiles and the function runs on JavaScript (value == CPython, WASM export not called);
# `compile:js`: the module is a keyed compile refusal (the `"\ud800"` literal is refused without `@wasm` too). A form
# that starts to be refused (or, for `raise-lit`, to compile) keeps its row id and turns RED.
SURR_MSG_JS_ROUTE = {"raise-arg": "glue:js", "raise-chr": "glue:js", "raise-lit": "compile:js", "make-chr": "glue:js"}


def surr_route(host: str, aid: str, op: str = "") -> str:
    """The route a surrogate-family row must run on (the A.4 R-A4-10 boundary rule: a lone surrogate never crosses).
    `raise-user` raises a class of its own module, so it has no kernel: JavaScript at the glue, no export on the server."""
    if host == "inline":
        return "inline"
    if op == "raise-user":
        return "js" if host == "glue" else "absent"
    if aid == "wf":
        return "wasm"
    return "js-twin" if host == "glue" else "boundary-refused"


def _surr_src(ops: dict, deco: bool, aids) -> str:
    out = [SURR_PRE]
    for op, (rt, body) in ops.items():
        for aid in aids:
            out += (["@wasm"] if deco else []) + [f"def {_sfn(op, aid)}(s: str) -> {rt}:"] + ["    " + b for b in body] + [""]
    return "\n".join(out) + "\n"


def _sfn(op: str, aid: str) -> str:
    return f"s_{op.replace('-', '_')}_{aid}"


def _refusal_key(stderr: str) -> str:
    t = re.sub(r"\x1b\[[0-9;]*m", "", stderr or "")
    m = re.search(r"refusal:[a-z-]+", t) or re.search(r"\[([A-Za-z0-9 .\-]+)\]", t)
    return (m.group(0) if m and m.group(0).startswith("refusal:") else m.group(1)) if m else "compiled"


def surrogate_rows(pyths: Path, work: Path, glue: bool, inline: bool = True, strip_guard: bool = False,
                   msg_only: bool = False, plant_refuse: frozenset = frozenset()) -> dict:
    """`msg_only`: only the (b) rows. `plant_refuse` (the #768 finding-2 control): the JavaScript-route compile of these
    (b) forms is treated as a keyed refusal `[planted-refusal]`, as a compiler change that starts refusing them would."""
    work.mkdir(parents=True, exist_ok=True)
    R: dict = {}
    if msg_only:
        return _surr_msg_rows(pyths, work, glue, R, plant_refuse)
    # (a) one module, every op x every argument (one function each: the route probe counts calls per export)
    cells = [(op, aid) for op in SURR_OPS for aid in SURR_ARGS]
    src = _surr_src(SURR_OPS, True, list(SURR_ARGS))
    u = Unit(work / "surr_in", [dict(fn=_sfn(op, aid), args=[SURR_ARGS[aid]], cls="U_ValueError" if op == "raise-user"
                                     else "ValueError", base="ValueError") for op, aid in cells], src)
    u.oracle_src = src
    compile_unit(pyths, u)
    if u.compile_err:
        for op, aid in cells:
            R[f"surr-in/{op}/{aid}@compile:wasm"] = {"want": "compiles", "got": "compile-error: " + u.compile_err[0][:160],
                                                     "route": "refused-loud"}
        return R
    oracle_unit(u)
    if strip_guard:  # the route control: the emitted glue with its lone-surrogate boundary guard removed
        g = u.d / "m.glue.js"
        t = g.read_text(encoding="utf-8")
        n = t.count("if (!__pyStrWellFormed(s)) throw")
        g.write_text(t.replace("if (!__pyStrWellFormed(s)) throw", "if (false) throw"), encoding="utf-8")
        if n == 0:
            raise RuntimeError("surrogate-guard-stripped control vacuous: no boundary guard in the emitted glue")
    if glue:
        glue_unit(u)
    server_unit_surr(u)
    for c, (op, aid) in zip(u.cells, cells):
        cpy, fn = u.cpy[c["fn"]], c["fn"]
        user = (c["cls"], c["base"]) if op == "raise-user" else None
        if glue:
            want_r = surr_route("glue", aid, op)
            g = u.glue.get(fn, {"ok": False, "name": "Missing", "msg": None})
            got_r = "wasm" if g.get("wasm") else "js" if op == "raise-user" else "js-twin"
            w = expect(cpy, "glue", route="wasm" if want_r == "wasm" else "js", user=user)
            o = observed(g, "glue", user=user if not cpy["ok"] else None)
            R[f"surr-in/{op}/{aid}@glue:{want_r}"] = {"want": {**w, "route": want_r}, "got": {**o, "route": got_r},
                                                       "route": got_r}
        want_r = surr_route("server", aid, op)
        s = u.server.get(fn)
        if s is None:
            got = {"route": "absent"}
        elif not s["ok"] and s["type"] == "StrBoundaryRefused":
            got = {"route": "boundary-refused", "type": s["type"]}
        else:
            got = {"route": "wasm", **observed(s, "server")}
        want = {"route": "boundary-refused", "type": "StrBoundaryRefused"} if want_r == "boundary-refused" else \
            {"route": "absent"} if want_r == "absent" else {"route": "wasm", **expect(cpy, "server")}
        R[f"surr-in/{op}/{aid}@server:{want_r}"] = {"want": want, "got": got, "route": got["route"]}
    if inline:
        lit = {"lone": "chr(0xD800)", "mid": '"a" + chr(0xDC00) + "b"', "wf": '"\\U0001d538"'}
        drv = ["", "def _main() -> None:"]
        for op, aid in cells:
            drv += ["    try:", f"        print(repr({_sfn(op, aid)}({lit[aid]})))", "    except Exception as e:",
                    '        print(repr("drv|" + type(e).__name__ + "|" + str(e) + "|" + repr(e.args)))']
        drv += ["", "_main()", ""]
        p = u.d / "run.ps"
        p.write_text(src + "\n".join(drv), encoding="utf-8", errors="surrogatepass")
        r = sh([str(pyths), "run", str(p)], cwd=str(u.d))
        lines = (r.stdout or "").splitlines()
        q = u.d / "run_oracle.py"
        q.write_text("wasm = lambda f: f\n" + src + "\n".join(drv), encoding="utf-8", errors="surrogatepass")
        l2 = (sh([*ORACLE_PY, "-I", "-X", "utf8", str(q)], cwd=str(u.d)).stdout or "").splitlines()
        for k, (op, aid) in enumerate(cells):
            R[f"surr-in/{op}/{aid}@inline:inline"] = {
                "want": l2[k] if k < len(l2) else "<missing>", "route": "inline",
                "got": lines[k] if k < len(lines) else f"<missing; exit {r.returncode}: {(r.stderr or '').strip()[-160:]}>"}
    return _surr_msg_rows(pyths, work, glue, R, plant_refuse)


def _surr_msg_rows(pyths: Path, work: Path, glue: bool, R: dict, plant_refuse: frozenset = frozenset()) -> dict:
    # (b) can a lone surrogate reach a WebAssembly `raise` message? Each form under an explicit `@wasm`, alone in its
    # module: the row's value is the compiler's keyed refusal (or `compiled`, which would make it a WASM row: RED)
    want_key = {"raise-arg": "A.4 str-form-not-admitted", "raise-chr": "raise-args",
                "raise-lit": "refusal:lone-surrogate-literal", "make-chr": "A.4 str-form-not-admitted"}
    for form, (rt, body) in SURR_MSG.items():
        d = work / f"surr_msg_{form}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "m.ps").write_text(_surr_src({form: (rt, body)}, True, ["lone"]), encoding="utf-8")
        r = sh([str(pyths), "compile", str(d / "m.ps"), "--target", "js+wasm", "-o", str(d / "m.js")])
        key = "compiled" if r.returncode == 0 else _refusal_key(r.stderr)
        R[f"surr-msg/{form}/lone@compile:refused"] = {"want": {"refused": want_key[form]}, "got": {"refused": key},
                                                      "route": "refused-loud" if r.returncode else "wasm"}
        # its JavaScript route (no `@wasm`): the expected route is SURR_MSG_JS_ROUTE[form], fixed in advance (#768
        # finding 2). `glue:js`: value == CPython and the function's WASM export must NOT run; `compile:js`: the keyed
        # refusal. Whatever the compiler does, the row keeps the id of its expected route.
        exp_r = SURR_MSG_JS_ROUTE[form]
        rid = f"surr-msg/{form}/lone@{exp_r}"
        srcj = _surr_src({form: (rt, body)}, False, ["lone"])
        fn = _sfn(form, "lone")
        uj = Unit(d / "js", [dict(fn=fn, args=[SURR_ARGS["lone"]], cls="KeyError", base="KeyError")], srcj)
        uj.oracle_src = srcj
        compile_unit(pyths, uj)
        if form in plant_refuse:
            uj.compile_err, uj.compile_full = ["error: [planted-refusal]"], "error: [planted-refusal]"
        refused = _refusal_key(uj.compile_full) if uj.compile_err else "compiled"
        if exp_r == "compile:js":
            R[rid] = {"want": {"refused": want_key[form]}, "got": {"refused": refused},
                      "route": "refused-loud" if uj.compile_err else "compiled"}
            continue
        if not glue:
            continue
        if uj.compile_err:  # expected to run on JavaScript, refused at compile time: RED on its own id
            oracle_unit(uj)
            R[rid] = {"want": {**expect(uj.cpy[fn], "glue", route="js"), "route": "js"},
                      "got": {"refused": refused, "route": "refused-loud"}, "route": "refused-loud"}
            continue
        oracle_unit(uj)
        glue_unit(uj)
        g = uj.glue.get(fn, {"ok": False, "name": "Missing", "msg": None})
        got_r = "wasm" if g.get("wasm") else "js"
        R[rid] = {"want": {**expect(uj.cpy[fn], "glue", route="js"), "route": "js"},
                  "got": {**observed(g, "glue"), "route": got_r}, "route": got_r}
    return R


def server_unit_surr(u: Unit):
    """The server kernel on the surrogate family (every function takes `s: str`)."""
    from pythscribe.runtime import Sandbox, ServerKernel
    u.server = {}
    w = u.d / "m.wasm"
    if not w.is_file():
        return u
    k = ServerKernel.from_wasm(w, name="m", sandbox=Sandbox(fuel=10_000_000))
    for c in u.cells:
        if c["fn"] not in k.exports:
            continue
        rt = "int" if "_len_" in c["fn"] else "str"
        try:
            u.server[c["fn"]] = {"ok": True, "v": k.call(c["fn"], ["str"], list(c["args"]), read_back=[],
                                                         return_type=rt).value}
        except Exception as e:  # noqa: BLE001
            u.server[c["fn"]] = {"ok": False, "type": type(e).__name__, "str": str(e), "repr": repr(e),
                                 "args": repr(e.args), "mro": [x.__name__ for x in type(e).__mro__]}
    return u


def compare(main_json: str, head_json: str) -> int:
    """Main vs head over the `--json` row dumps: every row whose observation or state changed, classified
    fixed (main diverged, head == CPython) / intended (both diverge, differently: listed for review) / REGRESSION
    (main == CPython, head diverges) / new (the row exists only on head) / dropped (only on main: a coverage loss)."""
    m = json.loads(Path(main_json).read_text(encoding="utf-8"))
    h = json.loads(Path(head_json).read_text(encoding="utf-8"))
    cls: dict[str, list[str]] = {"unchanged": [], "fixed": [], "intended": [], "REGRESSION": [], "new": [], "dropped": []}
    for rid in sorted(set(m) | set(h)):
        if rid not in m:
            cls["new"].append(rid)
        elif rid not in h:
            cls["dropped"].append(rid)
        elif m[rid]["got"] == h[rid]["got"] and m[rid]["want"] == h[rid]["want"]:
            cls["unchanged"].append(rid)
        elif h[rid]["want"] == h[rid]["got"]:
            cls["fixed"].append(rid)
        elif m[rid]["want"] == m[rid]["got"]:
            cls["REGRESSION"].append(rid)
        else:
            cls["intended"].append(rid)
    print("MAIN-VS-HEAD " + " ".join(f"{k}={len(v)}" for k, v in cls.items()))
    for k in ("REGRESSION", "dropped", "intended", "fixed", "new"):
        for rid in cls[k][:20]:
            print(f"  {k:10s} {rid}")
    return 1 if cls["REGRESSION"] or cls["dropped"] else 0


def main() -> int:
    if len(sys.argv) == 4 and sys.argv[1] == "--compare":
        return compare(sys.argv[2], sys.argv[3])
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", default=os.environ.get("PYTHSCRIBE_PYTHS", str(REPO / "target" / "release" / "pyths.exe")))
    ap.add_argument("--no-glue", action="store_true")
    ap.add_argument("--write-pins", action="store_true", help="record every current divergence as a KNOWN-RED pin")
    ap.add_argument("--json", help="write every row (want/got/route/state) to this file (the main-vs-head input)")
    ap.add_argument("--mutant", choices=["empty-msg-bare"], help="run the WHOLE sweep with the planted generator defect")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--filter", help="pilot only: run the cells whose id matches this regex (no coverage, no controls)")
    a = ap.parse_args()
    pyths = Path(a.pyths)
    if not pyths.is_file():
        print(f"BINARY MISSING: {pyths}")
        return 2
    glue = not a.no_glue
    if glue and shutil.which("node") is None:
        print("FAIL: node not found (pass --no-glue to run without the glue and inline arms)")
        return 1
    peak = Peak()
    peak.start()
    t0 = time.time()
    rows = code_table()
    cells = select(generate(rows, a.limit), a.filter)
    a.limit = a.limit or (1 if a.filter else None)
    fails = [] if a.limit else coverage(cells, rows)
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() and not a.write_pins else {}
    with tempfile.TemporaryDirectory(prefix="excsweep_") as td:
        work = Path(td)
        units = run_all(pyths, cells, rows, work, glue, a.mutant, inline=glue)
        R = rows_of(units, glue)
        surr = not a.mutant and (not a.limit or (a.filter and "surr" in a.filter))
        if surr:
            R.update(surrogate_rows(pyths, work / "surr", glue, inline=glue))
        if a.write_pins:
            pins = {rid: r["got"] for rid, r in R.items() if r["want"] != r["got"]}
            PINS.write_text(json.dumps(pins, indent=1, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8")
            print(f"PINS     wrote {len(pins)} KNOWN-RED pin(s) to {PINS.name}")
        ok, red, bad, stale, verdict = judge(R, pins, glue, full=not a.limit and not a.mutant)
        routes: dict = {}
        for r in R.values():
            routes[r["route"]] = routes.get(r["route"], 0) + 1
        for rid in bad[:40]:
            print(f"FAIL     {rid}: got {R[rid]['got']!r} != CPython {R[rid]['want']!r}"[:400])
        fails += verdict
        if a.json:
            Path(a.json).write_text(json.dumps({rid: {**r, "state": ("ok" if rid in ok else "known-red" if rid in red
                                                                     else "STALE" if rid in stale else "FAIL")}
                                                for rid, r in R.items()}, sort_keys=True, ensure_ascii=True),
                                    encoding="utf-8")
        print(f"SWEEP    cells={len(cells)} rows={len(R)} ok={len(ok)} known-red={len(red)} fail={len(bad)} "
              f"stale={len(stale)} routes={routes}")
        if surr:
            sr = {rid: r for rid, r in R.items() if rid.startswith(("surr-", "str/", "scalar/", "catch/"))
                  and ("surr-" in rid or "/surrogate@" in rid)}
            byr: dict = {}
            for rid, r in sr.items():
                k = rid.rsplit("@", 1)[1] if rid.startswith("surr-") else rid.rsplit("@", 1)[1] + ":" + str(
                    r["got"].get("route") if isinstance(r["got"], dict) else r["route"])
                byr[k] = byr.get(k, 0) + 1
            wasm_rows = sorted(rid for rid, r in sr.items() if isinstance(r["got"], dict) and r["got"].get("route") == "wasm"
                               and "/wf@" not in rid)
            msg_wasm = [rid for rid in sr if rid.startswith("surr-msg/") and rid.endswith("@compile:refused")
                        and R[rid]["got"].get("refused") == "compiled"]
            print(f"SURROGATE rows={len(sr)} by host:route={dict(sorted(byr.items()))}")
            print(f"SURROGATE lone surrogate on a WASM route: {len(wasm_rows)} row(s) {wasm_rows[:4]}; "
                  + ("surrogate message: JavaScript route only (every WASM raise form is a keyed refusal)"
                     if not msg_wasm else f"surrogate message REACHES WASM: {msg_wasm}"))
        # ---- paired RED controls (skipped under --mutant / --limit: those ARE the experiment) ----
        if surr and not a.mutant:
            # route control (review D): the emitted glue with its lone-surrogate boundary guard stripped; every
            # `@glue:js-twin` row now runs WebAssembly and must go RED on its route
            cR = surrogate_rows(pyths, work / "surr_ctl", glue, inline=False, strip_guard=True) if glue else {}
            need = [rid for rid in cR if rid.endswith("@glue:js-twin")]
            # #768 finding 3: a row counts only if it went RED for the PLANTED reason, its measured route moved from
            # `js-twin` to `wasm`; a row that differs for another reason (a KNOWN-RED value) does not count
            moved = [rid for rid in need if isinstance(cR[rid]["got"], dict) and cR[rid]["got"].get("route") == "wasm"]
            if not need or len(moved) != len(need):
                fails.append(f"PAIRED CONTROL FAILED: surrogate-guard-stripped moved {len(moved)} of {len(need)} "
                             f"js-twin rows to the WASM route (unmoved: {sorted(set(need) - set(moved))[:4]})")
            else:
                ex = need[0]
                print(f"RED-OK   control surrogate-guard-stripped: {len(moved)}/{len(need)} @glue:js-twin rows moved to "
                      f"the WASM route (e.g. {ex}: got {cR[ex]['got']} want {cR[ex]['want']})"[:400])
            # #768 finding 2: the three forms expected on `glue:js` are refused at compile time (planted); each must
            # keep its `@glue:js` id and go RED, and no `@compile:js` row may appear for them
            if glue:
                pf = frozenset(f for f, r in SURR_MSG_JS_ROUTE.items() if r == "glue:js")
                pR = surrogate_rows(pyths, work / "surr_ctl_refuse", glue, msg_only=True, plant_refuse=pf)
                ids = [f"surr-msg/{f}/lone@glue:js" for f in sorted(pf)]
                red = [i for i in ids if i in pR and pR[i]["want"] != pR[i]["got"]
                       and pR[i]["got"].get("refused") == "planted-refusal"]
                leak = [i for i in pR if i.endswith("@compile:js") and i.split("/")[1] in pf]
                if len(red) != len(ids) or leak:
                    fails.append(f"PAIRED CONTROL FAILED: planted-js-refusal left {len(ids) - len(red)} of {len(ids)} "
                                 f"@glue:js rows not RED; compile rows produced: {leak}")
                else:
                    print(f"RED-OK   control planted-js-refusal: {len(red)}/{len(ids)} @glue:js rows RED on their own id "
                          f"(e.g. {red[0]}: got {pR[red[0]]['got']}), 0 @compile:js rows for them"[:400])
        if glue and not a.mutant and not a.limit:
            # #761: no function that raises a class of its own module has a kernel (control: a row marked as a kernel)
            def kernels(rr):
                return sorted(rid for rid, r in rr.items() if "/U_" in rid and r["route"] == "wasm")
            own = [rid for rid in R if "/U_" in rid and rid.endswith("@glue")]
            planted = kernels({**R, **{rid: {**R[rid], "route": "wasm"} for rid in own[:1]}})
            if kernels(R) or len(planted) != 1:
                fails.append(f"own-class kernels: {len(kernels(R))} row(s) of an own exception class ran a kernel "
                             f"{kernels(R)[:3]}; the planted one was seen {len(planted)} time(s)")
            else:
                print(f"RED-OK   own-class kernels: 0 of {len(own)} own-class glue rows ran a kernel; the planted one is seen")
            # identity controls (review C): on every raising user-class glue row, the planted objects built
            # from the real caught object (wrong leaf above the right chain; same-named unrelated constructors; the
            # right object with a wrong message) must each go RED
            urows = []
            for u in units:
                for c in u.cells:
                    rid = c["id"] + "@glue"
                    if rid in R and isinstance(R[rid]["want"], dict) and "leaf" in R[rid]["want"]:
                        urows.append((rid, u.glue.get(c["fn"], {}), c))
            for pk in ("wrong-leaf", "same-name", "wrong-msg", "lost-ctor"):
                green = [rid for rid, g, c in urows if g is not None and (
                    "plants" not in g or observed(g["plants"][pk], "glue", user=(c["cls"], c["base"])) == R[rid]["want"])]
                n = sum(1 for _, g, _ in urows if g is not None)
                if not n or green:
                    fails.append(f"PAIRED CONTROL FAILED: identity {pk} left {len(green)} of {n} user-class glue rows GREEN")
                else:
                    rid, g, c = next(x for x in urows if x[1] is not None)
                    print(f"RED-OK   control identity {pk}: {n}/{n} user-class glue rows RED (e.g. {rid}: "
                          f"{observed(g['plants'][pk], 'glue', user=(c['cls'], c['base']))})"[:400])
        if not a.mutant and not a.limit:
            # the `K("")` cells of the catching probe (glue: `args` `('',)` vs `()`) and of the scalar function path
            # (server: the WASM-admitted twin); every such row the control can see must go RED
            sub = [c for c in cells if c["arg_id"] == "empty" and (c["kind"] == "catch" or
                                                                   (c["kind"], c["path"]) == ("scalar", "func"))]
            mu = run_all(pyths, sub, rows, work / "ctl", glue, "empty-msg-bare", inline=False)
            mR = rows_of(mu, glue)
            m_ok, _, m_bad, _ = classify(mR, pins)
            must = [rid for rid in mR if (rid.startswith("catch/") and rid.endswith("@glue")) or
                    (rid.endswith("@server") and "/U_" not in rid)]
            green = [rid for rid in must if rid in m_ok]
            if not m_bad or not must or green:
                fails.append(f"PAIRED CONTROL FAILED: empty-msg-bare left {len(green)} of {len(must)} rows GREEN "
                             f"(e.g. {green[:2]})")
            else:
                print(f"RED-OK   control empty-msg-bare: {len(must)}/{len(must)} required rows RED, {len(m_bad)}/{len(mR)} in all "
                      f"(e.g. {m_bad[0]}: {mR[m_bad[0]]['got']} vs {mR[m_bad[0]]['want']})"[:300])
            # the comparator with `args` deleted from the expected side: every row that compares `args` (a catching glue
            # row's 5th field, a raising server row) and is GREEN today must turn RED
            dR = rows_of(units, glue, drop="args")
            seen_args = [rid for rid, r in dR.items() if rid not in pins and R.get(rid, {}).get("want") == R.get(rid, {}).get("got")
                         and ((rid.endswith("@glue") and rid.startswith("catch/") and "|" in str(r["got"].get("v", "")))
                              or (rid.endswith("@server") and not r["got"].get("ok")))]
            d_ok = [rid for rid in seen_args if dR[rid]["want"] == dR[rid]["got"]]
            if d_ok or not seen_args:
                fails.append(f"PAIRED CONTROL FAILED: observable-dropped left {len(d_ok)} of {len(seen_args)} rows GREEN")
            else:
                print(f"RED-OK   control observable-dropped: {len(seen_args)}/{len(seen_args)} args-comparing rows RED "
                      "without `args`")
            # `stale-pin` (Fable C4 r3 SHOULD-FIX): GREEN rows planted into the pins (one per observed host, the pin ==
            # the row's own output) and a pin naming no generated row must each FAIL the same verdict the run uses
            hosts = sorted({rid.rsplit("@", 1)[1] for rid in ok})
            plant = [next(rid for rid in ok if rid.endswith("@" + h)) for h in hosts]
            ghost = "catch/func/NoSuchError/m@server"
            sp = {**pins, **{rid: R[rid]["got"] for rid in plant}, ghost: "stale-pin control"}
            _, _, _, s_stale, s_fails = judge(R, sp, glue, full=True)
            caught = [rid for rid in plant if rid in s_stale]
            if not plant or len(caught) != len(plant) or not any("STALE pin" in f for f in s_fails) \
                    or not any(ghost in f for f in s_fails):
                fails.append(f"PAIRED CONTROL FAILED: stale-pin caught {len(caught)} of {len(plant)} planted GREEN "
                             f"pins (hosts {hosts}); ghost pin {'caught' if any(ghost in f for f in s_fails) else 'MISSED'}")
            else:
                print(f"RED-OK   control stale-pin: {len(plant)}/{len(plant)} planted GREEN pins STALE ({plant}) "
                      f"+ the unobserved pin FAIL"[:300])
            # the `from` path's cause observable must actually be compared (not just generated): every catching-probe
            # `from` cell's glue row and every `from` cell's inline row carries CPython's cause in its expected value
            cz = [rid for rid in R if "/from/" in rid and "ValueError('c')" in str(R[rid]["want"])]
            need = sum(1 for c in cells if c["path"] == "from" and c["kind"] == "catch") * (2 if glue else 0)
            if len(cz) < need or (glue and not cz):
                fails.append(f"PAIRED CONTROL FAILED: cause observable compared on {len(cz)} rows (< {need})")
            else:
                print(f"CAUSE    {len(cz)} `from` rows compare type(e.__cause__).__name__ + repr(e.__cause__) "
                      f"(server: {sum(1 for r in cz if r.endswith('@server'))}; `raise ... from` is not WASM-admitted)")
            cut = [c for c in cells if c["cls"] != "KeyError"]
            if not coverage(cut, rows):
                fails.append("PAIRED CONTROL FAILED: row-dropped stayed GREEN (coverage vacuous)")
            else:
                print(f"RED-OK   control row-dropped -> {coverage(cut, rows)[0][:100]}")
    peak.stop = True
    print(f"PEAK-RAM {peak.peak / 2**20:.0f} MiB (this process + children); wall {time.time() - t0:.0f}s")
    if fails:
        print("FAIL:\n  " + "\n  ".join(fails))
        return 1
    print("EDGE SWEEP GREEN" + (f" ({len(red)} pinned KNOWN-RED rows)" if red else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
