#!/usr/bin/env python3
"""LINC: THE inclusion table (plans/PLAN_LINC.md §2), its generated twins and its equality gate.

    py -3.14 scripts/gen_linc.py --oracle     regenerate admission/cpython_names.json from the oracle (3.14.7 only)
    py -3.14 scripts/gen_linc.py --write      candidates from the BUILT runtime + binary -> admission/inclusion.json
                                              and every twin (run after `cargo build --release -p pyths_cli`)
    py -3.14 scripts/gen_linc.py --check      the `linc-table` gate: G1-G4 + G6 (exit 1 names the broken equality)
    py -3.14 scripts/gen_linc.py --check --evidence   also G5 (pretag: evidence names the current runtime hashes)
    python scripts/gen_linc.py --check --no-oracle    G1-G4 alone: the equalities any host can check. G6 and G5 hold
                                              only where the names and the sweep were recorded (CPython 3.14.7 on
                                              Linux, the sweep's own binary): release.sh's fast path on Windows

ONE source: admission/inclusion.json (generated here, never hand-edited). The table is
    candidates (what the built runtime IMPLEMENTS, by execution) ∩ CPython's names (R0)
    minus every name with a non-EQUAL cell in the committed sweep verdicts admission/linc_verdicts.json (R1).
Twins (byte-compared by G1): crates/pyths_codegen_js/src/linc_table.rs, runtime/src/linc_table.js (+ .map, + the
vendored pip payload copy), runtime/src/stdlib/<m>.facade.js (+ .map, + vendored), tests/linc/manifest.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ADM = REPO / "admission"
NAMES = ADM / "cpython_names.json"
TABLE = ADM / "inclusion.json"
VERDICTS = ADM / "linc_verdicts.json"
RT = REPO / "runtime" / "src"
VENDORED = REPO / "pythscribe" / "_runtime" / "pyths-runtime" / "src"
RS_TWIN = REPO / "crates" / "pyths_codegen_js" / "src" / "linc_table.rs"
JS_TWIN = RT / "linc_table.js"
MANIFEST = REPO / "tests" / "linc" / "manifest.json"
EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
PYTHS = Path(os.environ.get("PYTHS_BIN") or REPO / "target" / "release" / EXE)
ORACLE_VERSION = "3.14.7"

# Module-level dunders every module defines for itself: a bare `__name__` in a program is the MODULE's global, never
# the `builtins` attribute of the same name, so these are not builtin NAMES (axis B).
MODULE_GLOBAL_DUNDERS = ["__builtins__", "__doc__", "__file__", "__loader__", "__name__", "__package__", "__spec__"]

# dir() of an owner differs by platform for exactly these names (hand-declared: one oracle cannot introspect another
# platform). They are part of the COMPLEMENT on every platform (over-refusal is the safe side), and G6 allows the
# oracle's set to differ from the committed one only inside this list.
PLATFORM_VARIANT = {
    "sys": ["abiflags", "getdlopenflags", "setdlopenflags", "dllhandle", "getwindowsversion", "winver",
            "_enablelegacywindowsfsencoding", "_vpath", "getandroidapilevel"],
    "builtins": ["WindowsError"],
    # `unicodedata` is an extension module on some builds (win32: `__file__`, a loader INSTANCE) and built in on others
    # (python-build-standalone on Linux: no `__file__`, `__loader__` is the BuiltinImporter CLASS)
    "unicodedata": ["__file__", "__loader__"],
    # an owner of axis T (key `T:<owner>`): names only some platforms define (posix: `RLock._at_fork_reinit`)
    "T:type:functools.RLock": ["_at_fork_reinit"],
    "owners_optional": [],
}

# `OSError.winerror` exists on win32 only; the runtime carries the field on every platform (the errno translation
# of PC/errmap.h), so the name is a CPython name of every OSError class and instance: refused, never ABSENT and never
# an attribute the program stored.
def _oserror_owners():
    import builtins as _b
    return sorted(n for n in dir(_b) if isinstance(getattr(_b, n), type) and issubclass(getattr(_b, n), OSError)
                  and getattr(_b, n).__name__ == n and n != "WindowsError")


for _n in _oserror_owners():
    PLATFORM_VARIANT["T:" + _n] = ["winerror"]
    PLATFORM_VARIANT["T:type:" + _n] = ["winerror"]

# Probe values of the builtin-type owners (axis T): (owner, setup, expression). The SAME expression is evaluated by
# the oracle (its dir() is the owner's CPython name set) and compiled by the built binary (its implemented names are
# the candidates). An owner `type:X` is the class OBJECT X (names: dir(X) ∪ dir(type(X))).
_USER = ("class LincProbeC:\n    pass\ndef linc_probe_f():\n    'linc doc'\n    return 1\n"
         "def linc_probe_g():\n    yield 1\n"
         "class LincProbeD:\n    def linc_m(self):\n        'linc doc'\n        return 1\n"
         "async def linc_probe_co():\n    return 1\n"
         "linc_probe_co().close()\n"  # coroutine-protocol evidence: the probe is a Python coroutine object
         "import collections\nLincNT = collections.namedtuple('LincNT', 'linc_x linc_y', defaults=[5])\n")
VALUE_PROBES = [
    ("int", "", "1"), ("bool", "", "True"), ("float", "", "1.5"), ("str", "", "'a'"), ("bytes", "", "b'a'"),
    ("bytearray", "", "bytearray(b'a')"), ("list", "", "[1]"), ("tuple", "", "(1,)"), ("dict", "", "{1: 2}"),
    ("set", "", "{1}"), ("frozenset", "", "frozenset([1])"), ("range", "", "range(3)"), ("complex", "", "1j"),
    ("NoneType", "", "None"), ("object", "", "object()"), ("generator", "", "linc_probe_g()"),
    ("function", "", "linc_probe_f"), ("dict_keys", "", "{1: 2}.keys()"), ("dict_values", "", "{1: 2}.values()"),
    ("dict_items", "", "{1: 2}.items()"),
    ("userinstance", "", "LincProbeC()"), ("type:userclass", "", "LincProbeC"),
    ("type:int", "", "int"), ("type:bool", "", "bool"), ("type:float", "", "float"), ("type:str", "", "str"),
    ("type:bytes", "", "bytes"), ("type:bytearray", "", "bytearray"), ("type:list", "", "list"),
    ("type:tuple", "", "tuple"), ("type:dict", "", "dict"), ("type:set", "", "set"),
    ("type:frozenset", "", "frozenset"), ("type:range", "", "range"), ("type:complex", "", "complex"),
    ("type:object", "", "object"), ("type:type", "", "type"),
    # a namedtuple class is generated at run time: its class object and its instances have their own rows
    ("type:namedtuple", "", "LincNT"), ("namedtuple", "", "LincNT(1)"),
]
# More probe values of ONE owner (the candidates are what the runtime implements on ANY of them; the table records
# which value carries a name, and the sweep reads the name on that value). A method function carries the def-time
# `__qualname__` stamp a module-level def does not.
EXTRA_PROBES = {"function": ["LincProbeD.linc_m"]}
# Instances of standard-library classes (owner = `<module>.<Class>`, CPython's own name for the class).
INSTANCE_PROBES = {
    "collections.deque": "collections.deque([1])",
    "collections.Counter": "collections.Counter('ab')",
    "collections.OrderedDict": "collections.OrderedDict()",
    "collections.defaultdict": "collections.defaultdict(int)",
    "collections.ChainMap": "collections.ChainMap({})",
    "datetime.date": "datetime.date(2020, 1, 2)",
    "datetime.datetime": "datetime.datetime(2020, 1, 2)",
    "datetime.timedelta": "datetime.timedelta(1)",
    "datetime.time": "datetime.time(1, 2)",
    "decimal.Decimal": "decimal.Decimal('1.5')",
    "fractions.Fraction": "fractions.Fraction(1, 2)",
    "re.Pattern": "re.compile('a')",
    "re.Match": "re.match('a', 'a')",
    "random.Random": "random.Random(1)",
    "types.SimpleNamespace": "types.SimpleNamespace()",
    "string.Template": "string.Template('a')",
    "datetime.timezone": "datetime.timezone.utc",
    "json.JSONEncoder": "json.JSONEncoder()",
    "types.CoroutineType": "linc_probe_co()",
}


def die(msg: str) -> "NoReturn":
    print(f"[gen_linc] RED: {msg}", file=sys.stderr)
    raise SystemExit(1)


def run(cmd, **kw) -> subprocess.CompletedProcess:
    sys.path.insert(0, str(REPO / "tests" / "conformance"))
    import spawn  # THE capped spawn
    rc, out, err = spawn.run_capped([str(c) for c in cmd], timeout=600, **kw)
    return subprocess.CompletedProcess(cmd, rc, out, err)


def dumps(doc) -> str:
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=True) + "\n"


def identity_map(name: str, text: str) -> str:
    """The DX-4 identity source map of a runtime file (the shape of every committed `runtime/src/*.js.map`)."""
    n = len(text.splitlines())
    return json.dumps({"file": name, "ignoreList": [0], "mappings": ";".join(["AAAA"] + ["AACA"] * (n - 1)), "names": [],
                       "sourceRoot": "", "sources": [name], "version": 3, "x_google_ignoreList": [0]},
                      separators=(",", ":")) + chr(10)


# ============================================================================================= the binary's lists
def binary_lists() -> dict:
    """What the BUILT compiler implements (`pyths linc-candidates`): the shipped modules, the builtin names its mapping
    tables / emitter lower (asked for every name of dir(builtins)), the admitted builtin bases and dunders."""
    names = json.loads(NAMES.read_text(encoding="utf-8"))
    p = subprocess.run([str(PYTHS), "linc-candidates"], input="\n".join(names["builtins"]["dir"]), capture_output=True,
                       text=True, timeout=120)
    if p.returncode != 0:
        die(f"`{PYTHS} linc-candidates` failed: {p.stderr.strip()[:300]}")
    return json.loads(p.stdout)


# ============================================================================================= the oracle
def _obj_row(v) -> list:
    """Review r1 B1: CPython's observations of a callable OBJECT: [type name, repr, __name__]. A repr that carries an
    address (`... at 0x...`) is not a fixed text: recorded as None (the runtime refuses that observation) -- except a
    plain Python FUNCTION's (`<function compile at 0x7f...>`, Objects/funcobject.c::func_repr: `<function %U at %p>`
    of its `__qualname__`), which is the text every compiled function prints with the runtime's synthetic address
    (operators.js pyRepr's function arm)."""
    r = repr(v)
    m = re.fullmatch(r"<function (\S+) at 0x[0-9a-f]+>", r)
    if m is not None and type(v).__name__ == "function":
        return ["function", f"<function {m.group(1)} at 0x000000000000>", getattr(v, "__name__", None)]
    return [type(v).__name__, None if "0x" in r else r, getattr(v, "__name__", None)]


def oracle(modules: list[str]) -> dict:
    if sys.version.split()[0] != ORACLE_VERSION:
        die(f"the oracle is CPython {ORACLE_VERSION}; this interpreter is {sys.version.split()[0]}")
    import builtins
    import importlib
    import types
    mods = {}
    for m in modules:
        mod = importlib.import_module(m)
        d = dir(mod)
        star = sorted(mod.__all__) if hasattr(mod, "__all__") else sorted(n for n in vars(mod) if not n.startswith("_"))
        mods[m] = {
            "dir": d,
            "star": star,
            "classes": sorted(n for n in d if isinstance(getattr(mod, n, None), type)),
            "exceptions": sorted(n for n in d if isinstance(getattr(mod, n, None), type)
                                 and issubclass(getattr(mod, n), BaseException)),
            "callables": sorted(n for n in d if callable(getattr(mod, n, None))),
            "submodules": sorted(n for n in d if isinstance(getattr(mod, n, None), types.ModuleType)),
            "objects": {n: _obj_row(getattr(mod, n)) for n in sorted(d) if callable(getattr(mod, n, None))},
        }
    b = dir(builtins)
    owners = {}
    env: dict = {}
    exec(_USER + "".join(f"import {m}\n" for m in modules), env)
    probes = list(VALUE_PROBES) + [(o, "", e) for o, e in sorted(INSTANCE_PROBES.items())]
    for m in modules:
        for c in mods[m]["classes"]:
            # a module's own dunders (`__loader__` is the BuiltinImporter CLASS on a built-in module) are the module's
            # attributes (axis A), never a class owner
            if c not in mods[m]["exceptions"] and not (c.startswith("__") and c.endswith("__")):
                probes.append((f"type:{m}.{c}", "", f"{m}.{c}"))
    # exception INSTANCES (owner = the class's CPython name, `ValueError` / `json.JSONDecodeError`): the first
    # constructor call of this list CPython accepts is the probe expression
    def exc_probe(expr_cls: str):
        for args in ("()", "('m')", "('m', 'd', 0)", "('utf-8', b'a', 0, 1, 'r')", "('utf-8', 'a', 0, 1, 'r')",
                     "('a', 0, 1, 'r')", "('m', [ValueError('x')])"):
            try:
                eval(expr_cls + args, env)
                return expr_cls + args
            except Exception:
                continue
        return None
    for n in b:
        E = getattr(builtins, n)
        if isinstance(E, type) and issubclass(E, BaseException) and E.__name__ == n:
            e = exc_probe(n)
            if e is not None:
                probes.append((n, "", e))
    for m in modules:
        for c in mods[m]["exceptions"]:
            E = getattr(importlib.import_module(m), c)
            if E.__module__ != "builtins" and f"{m}.{c}" not in INSTANCE_PROBES and E.__name__ == c:
                e = exc_probe(f"{m}.{c}")
                if e is not None:
                    probes.append((f"{m}.{c}", "", e))
    # the type OBJECT of every builtin class (`slice`, `property`, `enumerate`, the exception classes, ...)
    have = {o for o, _s, _e in probes}
    for c in b:
        if isinstance(getattr(builtins, c), type) and c.isidentifier() and not c.startswith("_") \
                and f"type:{c}" not in have and c not in PLATFORM_VARIANT["builtins"] \
                and getattr(builtins, c).__name__ == c:  # an alias (`IOError`) is its class's row
            probes.append((f"type:{c}", "", c))
    import warnings
    warnings.simplefilter("ignore", RuntimeWarning)  # the coroutine probe is never awaited
    for owner, _setup, expr in probes:
        v = eval(expr, env)
        names = set(dir(v))
        if isinstance(v, type):
            names |= set(dir(type(v)))
        exprs = [expr] + EXTRA_PROBES.get(owner, [])
        for e2 in exprs[1:]:
            names |= set(dir(eval(e2, env)))
        if owner == "function":
            # the runtime represents these CPython callables as plain JS functions too: their names are the
            # owner's CPython names (a name off the table refuses; none is silently ABSENT)
            import functools
            for other in (len, functools.partial(int), [].append, (lambda: 0), env["LincProbeC"]().__init__):
                names |= set(dir(other))
        owners[owner] = {"expr": expr, "exprs": exprs, "names": sorted(names), "has_dict": _has_dict(v),
                         "callables": sorted(n for n in names if callable(_safe_getattr(v, n)))}
    return {
        "python": ORACLE_VERSION,
        "user_src": _USER,
        "platform": sys.platform,
        "platform_variant": PLATFORM_VARIANT,
        "module_type_dir": dir(types.ModuleType),
        "modules": mods,
        "builtins": {
            "dir": b,
            "module_globals": [n for n in MODULE_GLOBAL_DUNDERS if n in b],
            "exceptions": sorted(n for n in b if isinstance(getattr(builtins, n), type)
                                 and issubclass(getattr(builtins, n), BaseException)),
            "classes": sorted(n for n in b if isinstance(getattr(builtins, n), type)),
            "callables": sorted(n for n in b if callable(getattr(builtins, n))),
            "objects": {n: _obj_row(getattr(builtins, n)) for n in sorted(b) if callable(getattr(builtins, n))},
        },
        "owners": owners,
    }


def _has_dict(v) -> bool:
    """Does CPython keep a per-object attribute dictionary for this value: does a store of a NEW attribute succeed?
    (functions, heap class objects, instances of classes with a `__dict__` slot: yes; `int`, a list, a bound method,
    a generator, an immutable builtin type: no.) By execution, never a hand list."""
    try:
        setattr(v, "linc_probe_attr", 1)
    except Exception:
        return False
    try:
        delattr(v, "linc_probe_attr")
    except Exception:
        pass
    return True


def _safe_getattr(v, n):
    try:
        return getattr(v, n)
    except Exception:
        return None


def check_names_header(committed: dict) -> list[str]:
    """The three comparisons of G6 that no oracle run is needed for: the committed names were recorded for this
    version, with this file's probe sources and this file's platform allowance. `--no-oracle` keeps them, so an edit
    of the probes without a regenerated names file is RED on every host."""
    bad = []
    if committed.get("platform_variant") != PLATFORM_VARIANT:
        bad.append("G6: the committed platform_variant is not gen_linc.py's PLATFORM_VARIANT")
    if committed.get("python") != ORACLE_VERSION:
        bad.append(f"G6: committed for CPython {committed.get('python')}, oracle is {ORACLE_VERSION}")
    if committed.get("user_src") != _USER:
        bad.append("G6: the committed probe sources are not gen_linc.py's")
    return bad


def check_oracle(committed: dict, fresh: dict) -> list[str]:
    """G6: the committed CPython names == the oracle's, name for name. On another platform than the committed one a
    difference is allowed only inside PLATFORM_VARIANT (declared, and refused on every platform)."""
    bad = []

    def cmp(label, a, b, variant=()):
        a, b = set(a), set(b)
        diff = (a ^ b) - (set(variant) if committed["platform"] != fresh["platform"] else set())
        if diff:
            bad.append(f"G6 {label}: committed vs oracle differ on {sorted(diff)[:8]}")
    if committed.get("platform_variant") != PLATFORM_VARIANT:
        bad.append("G6: the committed platform_variant is not gen_linc.py's PLATFORM_VARIANT")
    if committed.get("python") != fresh["python"]:
        bad.append(f"G6: committed for CPython {committed.get('python')}, oracle is {fresh['python']}")
    for m in sorted(set(committed["modules"]) | set(fresh["modules"])):
        cm, fm = committed["modules"].get(m), fresh["modules"].get(m)
        if cm is None or fm is None:
            bad.append(f"G6 module {m}: present on one side only")
            continue
        for k in ("dir", "star", "classes", "exceptions", "callables", "submodules"):
            cmp(f"{m}.{k}", cm[k], fm[k], PLATFORM_VARIANT.get(m, ()))
        var = PLATFORM_VARIANT.get(m, ()) if committed["platform"] != fresh["platform"] else ()
        if {n: v for n, v in cm.get("objects", {}).items() if n not in var} != \
                {n: v for n, v in fm["objects"].items() if n not in var}:
            bad.append(f"G6 {m}.objects: committed vs oracle differ")
    if committed.get("user_src") != fresh["user_src"]:
        bad.append("G6: the committed probe sources are not gen_linc.py's")
    for k in ("dir", "exceptions", "classes", "callables", "module_globals"):
        cmp(f"builtins.{k}", committed["builtins"][k], fresh["builtins"][k], PLATFORM_VARIANT["builtins"])
    if committed["builtins"].get("objects") != fresh["builtins"]["objects"]:
        bad.append("G6 builtins.objects: committed vs oracle differ")
    cmp("module_type_dir", committed["module_type_dir"], fresh["module_type_dir"])
    for o in sorted(set(committed["owners"]) | set(fresh["owners"])):
        co, fo = committed["owners"].get(o), fresh["owners"].get(o)
        if co is None or fo is None:
            if not (o in PLATFORM_VARIANT["owners_optional"] and committed["platform"] != fresh["platform"]):
                bad.append(f"G6 owner {o}: present on one side only")
            continue
        cmp(f"owner {o}", co["names"], fo["names"], PLATFORM_VARIANT.get("T:" + o, ()))
        if co.get("has_dict") != fo["has_dict"] or co.get("exprs") != fo["exprs"]:
            bad.append(f"G6 owner {o}: the committed probe values / __dict__ observation differ from the oracle's")
    return bad


def NAMES_OF(owner: str) -> list:
    """CPython's names of a T owner (admission/cpython_names.json), [] when unknown."""
    try:
        return json.loads(NAMES.read_text(encoding="utf-8"))["owners"].get(owner, {}).get("names", [])
    except (OSError, ValueError):
        return []


# ============================================================================================= candidates
PROBE_MJS = r"""
import { pathToFileURL } from "node:url";
import path from "node:path";
const [repo, spec] = process.argv.slice(2);
const S = JSON.parse(spec.startsWith("@") ? (await import("node:fs")).readFileSync(spec.slice(1), "utf8") : spec);
const rt = await import(pathToFileURL(path.join(repo, "runtime/src/index.js")).href);
const out = { modules: {}, facades: {}, owners: {}, genclasses: [] };
const GenFn = Object.getPrototypeOf(function* () {});
for (const m of S.modules) {
  const ns = await import(pathToFileURL(path.join(repo, "runtime/src/stdlib", m + ".js")).href);
  out.modules[m] = Object.keys(ns).sort();
  // the exports the shim implements as GENERATOR functions (an instance is a JS generator object)
  for (const k of Object.keys(ns)) if (typeof ns[k] === "function" && Object.getPrototypeOf(ns[k]) === GenFn) out.genclasses.push(m + "." + k);
  try {
    const f = await import(pathToFileURL(path.join(repo, "runtime/src/stdlib", m + ".facade.js")).href);
    out.facades[m] = Object.keys(f).sort();
  } catch (e) { out.facades[m] = null; }
}
const prog = S.program ? await import(pathToFileURL(S.program).href) : { __lincProbes: () => [] };
for (const [owner, vs, names] of prog.__lincProbes(S.names)) {
  const got = [], reach = [], hostReach = [], via = {}, refusedPresent = [];
  vs.forEach((v, j) => {
    for (const n of names) if (!got.includes(n) && rt.__lincImplements(v, n)) { got.push(n); if (j > 0) via[n] = j; }
    // G3: the names REACHABLE through THE attribute authority (hasattr), over CPython's names of the owner
    for (const n of names) { try { if (!reach.includes(n) && rt.pyHasattr(v, n)) reach.push(n); } catch (e) { /* a refusal: not reachable */ } }
    // a name the shim declares present but refuses at its lookup (`__pyRefusedAttr`: hasattr True, as CPython's; the
    // read refuses by key): presence-only, as `__dir__`
    for (const n of names) if (!refusedPresent.includes(n) && rt.__pyRefusedPresent(v, n)) refusedPresent.push(n);
    // the introspected JS-reachable member set of the representation (review r1 B2): expected ABSENT
    const host = new Set();
    for (let o = Object(v); o !== null && o !== undefined; o = Object.getPrototypeOf(o)) for (const k of Object.getOwnPropertyNames(o)) host.add(k);
    for (const n of host) { if (names.includes(n) || hostReach.includes(n)) continue; try { if (rt.pyHasattr(v, n)) hostReach.push(n); } catch (e) {} }
  });
  out.owners[owner] = { implemented: got.sort(), reachable: reach.sort(), host_reachable: hostReach.sort(), via,
    refused_present: refusedPresent.sort() };
}
process.stdout.write(JSON.stringify(out));
"""


def probe_runtime(names: dict, modules: list[str], builtins_ok=None) -> dict:
    """Execute the BUILT runtime: every shim's namespace keys, and for every axis-T owner the CPython names its probe
    value implements (`__lincImplements`: the attribute authority's raw lookup, before the table is consulted)."""
    owners = names["owners"]
    lines = [names["user_src"]] + [f"import {m}\n" for m in modules]
    bclasses = set(names["builtins"]["classes"])
    with tempfile.TemporaryDirectory(prefix="linc-ns-") as td0:
        td0 = Path(td0)
        (td0 / "probe.mjs").write_text(PROBE_MJS, encoding="utf-8")
        p = run(["node", td0 / "probe.mjs", REPO, json.dumps({"modules": modules})], cwd=str(td0))
        if p.returncode != 0:
            die(f"the namespace probe failed: {p.stderr.strip()[:600]}")
        ns0 = json.loads(p.stdout)
        ns = ns0["modules"]

    evicted = load_verdicts().get("evict", {})
    implemented = set(binary_lists()["builtins"])
    bnames = set(names["builtins"]["dir"])

    def probeable(expr: str) -> bool:
        # a probe that names a module attribute needs the shim to export it (anything else compiles by itself)
        import re as _re
        if _re.fullmatch(r".*\.(keys|values|items)\(\)", expr):
            return False  # #543: a dict view cannot be held (an escaping view is refused at run time)
        if expr in bclasses and builtins_ok is not None and expr not in builtins_ok:
            return False  # a builtin class the compiler does not lower as a value: its type object has no candidates
        if not all(a in ns.get(m, ()) and f"A:{m}.{a}" not in evicted
                   for m, a in _re.findall(r"\b([a-z]+)\.([A-Za-z_]\w*)", expr) if m in ns):
            return False  # (an evicted name is off the table: the probe expression would be a compile refusal)
        # ... and a builtin name needs the compiler to implement it (`ExceptionGroup(...)` does not compile)
        return all(w in implemented for w in _re.findall(r"(?<![.\w'])([A-Za-z_]\w*)", expr) if w in bnames)

    def exprs_of(o):
        return owners[o].get("exprs") or [owners[o]["expr"]]
    order = sorted(o for o in owners if all(probeable(e) for e in exprs_of(o)))
    head = list(lines)
    with tempfile.TemporaryDirectory(prefix="linc-probe-") as td:
        td = Path(td)
        import re as _re2
        for _attempt in range(6):
            lines = head + [f"LINC_P{i}_{j} = {e}\n" for i, o in enumerate(order) for j, e in enumerate(exprs_of(o))]
            (td / "probe.ps").write_text("".join(lines), encoding="utf-8")
            p = run([PYTHS, "compile", td / "probe.ps"], cwd=str(td))
            if p.returncode == 0:
                break
            # the BINARY's embedded table (the previous generation's) refuses a name a probe expression uses: that
            # owner's value cannot be built by this binary, so it is unprobeable in this step (the two-step
            # regeneration converges: the next build embeds the table written now)
            off = set(_re2.findall(r"LINC:A:(\w+\.\w+)", p.stderr + p.stdout)) | set(
                "builtins." + b for b in _re2.findall(r"LINC:B:builtins\.(\w+)", p.stderr + p.stdout))
            drop = [o for o in order if any(
                (k.startswith("builtins.") and _re2.search(r"(?<![.\w'])" + _re2.escape(k[9:]) + r"\b", e))
                or (not k.startswith("builtins.") and k in e) for k in off for e in exprs_of(o))]
            if not drop:
                die(f"the probe program does not compile: {(p.stderr + p.stdout).strip()[:600]}")
            print(f"[gen_linc] note: the binary's embedded table refuses {sorted(off)[:6]}: {len(drop)} owner(s) "
                  f"unprobeable in this step (regenerate again after the rebuild)", file=sys.stderr)
            order = [o for o in order if o not in drop]
        else:
            die("the probe program does not compile after 6 attempts")
        mjs = td / "probe.run.mjs"
        p = run(["node", REPO / "tests" / "differential" / "rewire.mjs", td / "probe.js", mjs, REPO], cwd=str(td))
        if p.returncode != 0:
            die(f"rewire failed: {p.stderr.strip()[:300]}")
        body = mjs.read_text(encoding="utf-8")
        body += "\nexport function __lincProbes(N) { return [" + ", ".join(
            f"[{json.dumps(o)}, [" + ", ".join(f"LINC_P{i}_{j}" for j in range(len(exprs_of(o))))
            + f"], N[{json.dumps(o)}]]" for i, o in enumerate(order)) + "]; }\n"
        mjs.write_text(body, encoding="utf-8")
        (td / "probe.mjs").write_text(PROBE_MJS, encoding="utf-8")
        spec = {"modules": modules, "program": str(mjs), "names": {o: owners[o]["names"] for o in order}}
        (td / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
        p = run(["node", td / "probe.mjs", REPO, "@" + str(td / "spec.json")], cwd=str(td))
        if p.returncode != 0:
            die(f"the runtime probe failed: {p.stderr.strip()[:600]}")
        out = json.loads(p.stdout)
        for o in owners:  # an owner whose probe the runtime cannot build implements nothing (every read refuses)
            out["owners"].setdefault(o, {"implemented": [], "reachable": [], "host_reachable": [], "via": {}})
        out["unprobeable"] = sorted(set(owners) - set(order))
        out["genclasses"] = sorted(ns0.get("genclasses", ()))
        return out


def load_verdicts() -> dict:
    """R1: the committed sweep verdicts: {"evict": {"<axis>:<owner>.<name>": "<reason / cell id>"}, "run": {...}}."""
    if not VERDICTS.exists():
        return {"evict": {}, "run": None}
    return json.loads(VERDICTS.read_text(encoding="utf-8"))


# ============================================================================================= arity, host-only names
# The representations of the Python values at run time (the JS host prototypes behind a builtin value). ONE list:
# the sweep's host-call cells (`tests/differential/generators/linc.py`) read it from the table.
HOST_VALUE_PROTOS = {"list": ["Array"], "tuple": ["Array"], "range": ["Array"], "str": ["String"],
                     "dict": ["Object", "Map"], "set": ["Set"], "frozenset": ["Set"], "int": ["Number"],
                     "float": ["Number"], "bool": ["Boolean"],
                     "bytes": ["Uint8Array", "Object.getPrototypeOf(Uint8Array)"],
                     "bytearray": ["Uint8Array", "Object.getPrototypeOf(Uint8Array)"]}


def host_members() -> dict:
    """The function members of each host prototype of HOST_VALUE_PROTOS, introspected with node."""
    protos = sorted({p for ps in HOST_VALUE_PROTOS.values() for p in ps})
    js = ("const o={};for(const p of " + json.dumps(protos) + "){const P=eval(p).prototype;"
          "o[p]=Object.getOwnPropertyNames(P).filter(n=>{try{return typeof P[n]==='function'}catch(e){return false}});}"
          "console.log(JSON.stringify(o))")
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


def cpython_type_names(names: dict) -> set:
    """Every attribute name of every CPython owner the oracle recorded (types, instances, modules)."""
    cp = set(names["module_type_dir"])
    for row in names["owners"].values():
        cp |= set(row["names"])
    for row in names["modules"].values():
        cp |= set(row["dir"])
    return cp


def host_only_names(names: dict) -> list:
    """A method name that is HOST-ONLY for every Python type: a function member of a host prototype behind a Python
    value that is not a name of any CPython owner. `constructor` is the interop read the plan keeps (Q3)."""
    cp = cpython_type_names(names)
    mem = {n for ns in host_members().values() for n in ns}
    return sorted(n for n in mem - cp - {"constructor"} if n.isidentifier() and n.isascii())


def arity_record(v):
    """CPython's argument-COUNT bounds of a callable: [min, max_positional] (`None`: unbounded), or None when the
    oracle states no signature. `min` counts the parameters without a default; an argument fills at most one
    parameter, so `positional > max_positional` or `positional + keywords < min` is a TypeError whatever the values
    are. Each bound is VALIDATED on the callable itself (a call one argument short of `min`, one past
    `max_positional`, must raise TypeError); a bound the callable does not confirm is dropped."""
    import inspect
    try:
        sig = inspect.signature(v)
    except (ValueError, TypeError):
        return None
    P = inspect.Parameter
    ps = list(sig.parameters.values())
    mn = sum(1 for p in ps if p.default is P.empty
             and p.kind in (P.POSITIONAL_ONLY, P.POSITIONAL_OR_KEYWORD, P.KEYWORD_ONLY))
    mx = None if any(p.kind == P.VAR_POSITIONAL for p in ps) else \
        sum(1 for p in ps if p.kind in (P.POSITIONAL_ONLY, P.POSITIONAL_OR_KEYWORD))

    def rejects(n):
        try:
            v(*([None] * n))
        except TypeError:
            return True
        except BaseException:
            return False
        return False
    if mn > 0 and not rejects(mn - 1):
        mn = 0
    if mx is not None and not rejects(mx + 1):
        mx = None
    return None if (mn == 0 and mx is None) else [mn, mx]


# The oracle's own COUNT message (a TypeError raised for the number of arguments, not for a value).
_COUNT_MSG = re.compile(r"takes|expected|missing required|positional argument|arguments? \(|given|got \d|no arguments"
                        r"|at least|at most|exactly")
# One argument of every kind the call cells pass (none, int, str, list, tuple, float, dict, bytes, a callable).
_PROBE_PANEL = (None, 0, 1, "a", [1], (1, 2), 2.5, {}, b"a", len)
_PROBE_MAX = 6
# builtins whose call has an I/O or process effect: never called by the probe
ARITY_PROBE_EXEMPT = {"print", "input", "breakpoint", "help", "open", "exit", "quit"}


def arity_probe(v):
    """The second oracle source, for a callable whose oracle signature is absent (`inspect.signature` raises: a
    C-implemented `__new__` / `__init__` with `*args`, the builtin exception classes, `dict`, `vars`, `math.log`).
    A count k in 0..6 is REJECTED when EVERY call of a fixed panel of k-argument tuples (each kind of argument alone,
    and the kinds rotated) raises TypeError and at least one message is a count message: the count, not a value, is
    what CPython rejects. The record is [smallest accepted count, largest accepted count] (`None`: 6 is accepted);
    a callable whose rejected counts are not the two ends of one accepted interval (`type`: 1 or 3) gets NO record."""
    import warnings
    n = len(_PROBE_PANEL)
    rejected = {}
    for k in range(_PROBE_MAX + 1):
        tuples = [(x,) * k for x in _PROBE_PANEL] + [tuple(_PROBE_PANEL[(i + j) % n] for j in range(k)) for i in range(n)]
        all_te, count_msg = True, False
        for tp in tuples:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    v(*tp)
                all_te = False
            except TypeError as e:
                count_msg = count_msg or bool(_COUNT_MSG.search(str(e)))
            except BaseException:
                all_te = False
        rejected[k] = all_te and count_msg
    accepted = [k for k in range(_PROBE_MAX + 1) if not rejected[k]]
    if not accepted:
        return None
    mn, mx = min(accepted), max(accepted)
    if any(rejected[k] for k in range(mn, mx + 1)):
        return None
    mx = None if mx == _PROBE_MAX else mx
    return None if (mn == 0 and mx is None) else [mn, mx]


def arity_records(names: dict, A: dict, B: list) -> dict:
    """ONE record per callable entry of the table, from the oracle (this interpreter must be the oracle)."""
    if sys.version.split()[0] != ORACLE_VERSION:
        die(f"the arity records are the oracle's: run with CPython {ORACLE_VERSION} (this is {sys.version.split()[0]})")
    import builtins
    import importlib
    import warnings
    out = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for m in sorted(A):
            mod = importlib.import_module(m)
            for n in A[m]:
                if n in names["modules"][m]["objects"]:
                    r = arity_record(getattr(mod, n))
                    if r is None and callable(getattr(mod, n)):
                        r = arity_probe(getattr(mod, n))
                    if r is not None:
                        out[f"A:{m}.{n}"] = r
        for n in B:
            if n in names["builtins"]["objects"]:
                r = arity_record(getattr(builtins, n))
                if r is None and callable(getattr(builtins, n)) and n not in ARITY_PROBE_EXEMPT:
                    r = arity_probe(getattr(builtins, n))
                if r is not None:
                    out[f"B:builtins.{n}"] = r
    return dict(sorted(out.items()))


def build_table(names: dict, bl: dict, probe: dict) -> dict:
    ev = load_verdicts()
    evict = ev.get("evict", {})

    def keep(axis, owner, name):
        return f"{axis}:{owner}.{name}" not in evict and f"{axis}:{owner}.*" not in evict
    modules = sorted(m for m in bl["stdlib_modules"] if m in names["modules"] and keep("M", "-", m))
    A = {}
    for m in modules:
        cp = set(names["modules"][m]["dir"])
        # R0: candidates ∩ CPython; `__name__` is implemented by the generated facade itself
        A[m] = sorted(n for n in set(probe["modules"][m]) | {"__name__"} if n in cp and keep("A", m, n))
    bdir = set(names["builtins"]["dir"]) - set(names["builtins"]["module_globals"])
    # axis B: a builtin NAME the compiler lowers; one whose VALUE-read cell is not equal keeps its call form only
    # (the `#value` sub-key: `super`, `isinstance`, `bin`)
    # (a builtin whose CALL cells evict it leaves the axis: `B:builtins.<n>#call`; one whose VALUE read differs stays
    # as a call only: `B:builtins.<n>`)
    B = sorted(n for n in bl["builtins"] if n in bdir and f"B:builtins.{n}#call" not in evict)
    B_value_refused = sorted(n for n in B if not keep("B", "builtins", n))
    T, T_probe = {}, {}
    for o, row in names["owners"].items():
        cp = set(row["names"])
        T[o] = sorted(n for n in probe["owners"][o]["implemented"] if n in cp and keep("T", o, n))
        via = {n: j for n, j in sorted(probe["owners"][o].get("via", {}).items()) if n in T[o]}
        if via:
            T_probe[o] = via
    # axis K candidates: the builtin bases the compiler implements, and every standard-library class the runtime
    # registers AND the generator can construct (it has an instance probe, so the sweep judges subclassing on a
    # real instance); the sweep verdicts decide each (a class with a non-equal subclassing cell is evicted)
    kc = [f"{m}.{c}" for m in modules for c in names["modules"][m]["classes"]
          if c not in names["modules"][m]["exceptions"] and c in A[m] and f"{m}.{c}" in names["owners"]
          and probe["owners"][f"{m}.{c}"]["implemented"]]
    K = sorted(n for n in list(bl["bases"]) + kc if keep("K", "-", n))
    arity_oracle = arity_records(names, A, B)
    arity, arity_facade = {}, {}
    for k, (mn, mx) in arity_oracle.items():
        st = set(ev.get("arity_refuse", {}).get(k, ()))
        both = st | set(ev.get("arity_refuse_dyn", {}).get(k, ()))
        for sides, out in ((st, arity), (both, arity_facade)):
            r = [mn if "lo" in sides else 0, mx if "hi" in sides else None]
            if r != [0, None]:
                out[k] = r
    # the facade wraps a module FUNCTION, and a CPython class the shim implements as a GENERATOR function (its
    # instances are generator objects: the wrapper keeps the function's `prototype`, so `isinstance` and the
    # instances' class link are unchanged); any other class export keeps its identity
    arity_all = dict(arity_facade)
    gen = set(probe.get("genclasses", ()))
    arity_facade = {k: v for k, v in arity_facade.items()
                    if k.startswith("A:") and (k[2:].rsplit(".", 1)[1] not in names["modules"][k[2:].rsplit(".", 1)[0]]["classes"]
                                               or k[2:] in gen)}
    # every OTHER entry with a refused side (a class export, a builtin name): its `*` call is counted where the
    # compile tier emits it (`__lincStarArity`), and a builtin function read as a value is the counted wrapper
    # (`__lincBV`); the static and dynamic sides together, as the facade's
    arity_run = {k: v for k, v in sorted(arity_all.items()) if k not in arity_facade}
    return {
        "version": 1, "python": names["python"],
        "M": modules, "M_extra": sorted(bl["extra_modules"]), "M_from_only": sorted(bl["erased_from_modules"]),
        "A": A, "B": B, "B_value_refused": B_value_refused, "T": T, "T_probe": T_probe, "K": K,
        # type-object rows the COMPILE tier decides (C6) and the run-time tier does not govern: the builtin exception
        # classes (the differential observer reads `type(e).__str__` at run time). Their admitted names are judged by
        # the sweep's run-time cells; their complement by the static C6 cells only.
        "T_compile_only": sorted(f"type:{c}" for c in names["builtins"]["exceptions"] if f"type:{c}" in names["owners"]),
        "D": {"refused_defs": sorted(bl["dunder_defs"]), "refused_attrs": sorted(bl["dunder_attrs"])},
        "dir_refused": sorted(o for o in names["owners"] if not keep("T", o, "__dir__")),
        # owners whose probe VALUE cannot exist on head (its expression names a builtin / module attribute off the
        # table: a compile refusal). The sweep owes ONE cell for each: that refusal.
        "T_unbuildable": sorted(probe.get("unprobeable", ())),
        # admitted standard-library CLASSES (CPython: a type) the shim implements as generator functions: an instance
        # is a JS generator object, governed as `instance:<m>.<C>` (never CPython's `generator`)
        "T_genclass": sorted(x for x in probe.get("genclasses", ())
                             if x.split(".")[0] in A and x.split(".")[1] in A[x.split(".")[0]]
                             and names["modules"][x.split(".")[0]]["objects"].get(x.split(".")[1], [None])[0] == "type"),
        # review r1 B1: CPython's [type name, repr | null, __name__] of every admitted callable OBJECT (the runtime
        # answers these exactly or refuses the observation with the entry's key + `#type` / `#repr`)
        "O": {"A": {m: {n: names["modules"][m]["objects"][n] for n in A[m] if n in names["modules"][m]["objects"]}
                    for m in modules},
              "B": {n: names["builtins"]["objects"][n] for n in B if n in names["builtins"]["objects"]}},
        "X": [],
        # CPython's argument-count bounds of every callable entry, from the oracle
        # `arity_oracle`: the oracle's record of every callable entry. `arity`: the bounds the COMPILE tier refuses, the
        # sides (`lo`: fewer arguments than the minimum, `hi`: more positional arguments than the maximum) for which
        # the sweep recorded a STATIC call cell CPython rejects and the head accepts
        # (`admission/linc_verdicts.json::arity_refuse`, written by `tests/linc/verdicts.py --write`). A side whose
        # out-of-range cells are all loud keeps the runtime's own raise. Like an eviction, a refused side stays
        # refused (its cells no longer reach the callable).
        "arity_oracle": arity_oracle,
        "arity": arity,
        # the facade wrapper's bounds: the static sides plus the sides an escaped-value / star-call cell shows silent
        # (`arity_refuse_dyn`), for the module functions
        "arity_facade": arity_facade,
        # the run-time bounds of every other entry with a refused side (a class export, a builtin name): the counted
        # `*` call and the counted builtin value
        "arity_run": arity_run,
        # the method names that are host-only for every Python type
        "host_only": host_only_names(names),
        "host_value_protos": HOST_VALUE_PROTOS,
        "refused_domains": {"A:re.*#bytes": "a bytes pattern or subject (#554)"},
        "evicted": dict(sorted(evict.items())),
        "evidence": ev.get("run"),
    }


# ============================================================================================= twins
def complement(names: dict, table: dict) -> dict:
    """Per owner: the CPython names NOT on the table (their read REFUSES). Anything in neither set is ABSENT."""
    C = {"A": {}, "T": {}}
    mt = set(names["module_type_dir"])
    for m, row in names["modules"].items():
        cp = set(row["dir"]) | mt | set(names["platform_variant"].get(m, ()))
        C["A"][m] = sorted(cp - set(table["A"].get(m, ())))
    for o, row in names["owners"].items():
        C["T"][o] = sorted((set(row["names"]) | set(names["platform_variant"].get("T:" + o, ())))
                           - set(table["T"].get(o, ())))
    b = (set(names["builtins"]["dir"]) | set(names["platform_variant"]["builtins"])) - set(names["builtins"]["module_globals"])
    C["B"] = sorted(b - set(table["B"]))
    return C


def js_twin(names: dict, table: dict) -> str:
    C = complement(names, table)
    L = ["// GENERATED by scripts/gen_linc.py from admission/inclusion.json -- do not edit; regenerate (`--write`).",
         "// THE inclusion table of the runtime tier. `__lincDecide(axis, owner, name)` is",
         "// 1 (ADMITTED: on the table), 0 (REFUSED: a CPython name off the table) or undefined (ABSENT: not a CPython",
         "// name of the owner, so CPython's own AttributeError applies). A row is `[admitted names, refused names]`,",
         "// space-separated, split into a lookup object on its first use.",
         "import { __pyExcHost, __pyFnCall, __pyFnApply } from \"./runtime.js\"; // THE Python-call authority",
         "import { __pyRealmSlot } from \"./runtime.js\"; // a realm-wide slot: the global's, else this runtime copy's own",
         "import { PythscribeRefused } from \"./refused.js\";",
         "const __LINC_ROWS = {"]
    for m in sorted(names["modules"]):
        L.append(f"    {json.dumps('A:' + m)}: [{json.dumps(' '.join(table['A'].get(m, ())))}, {json.dumps(' '.join(C['A'][m]))}],")
    for o in sorted(names["owners"]):
        L.append(f"    {json.dumps('T:' + o)}: [{json.dumps(' '.join(table['T'].get(o, ())))}, {json.dumps(' '.join(C['T'][o]))}],")
    L.append(f"    \"B:builtins\": [{json.dumps(' '.join(table['B']))}, {json.dumps(' '.join(C['B']))}],")
    L.append(f"    \"K:-\": [{json.dumps(' '.join(table['K']))}, \"\"],")
    L.append("};")
    classes = {m: [c for c in names["modules"][m]["classes"] if c not in names["modules"][m]["exceptions"]
                   and c in table["A"].get(m, ())] for m in sorted(table["A"])}
    L.append("const __LINC_CLASSES_OF = " + json.dumps({m: c for m, c in classes.items() if c}, sort_keys=True) + ";")
    excs = {m: [c for c in names["modules"][m]["exceptions"] if c in table["A"].get(m, ())
                and f"{m}.{c}" in names["owners"]] for m in sorted(table["A"])}
    L.append("const __LINC_EXCS_OF = " + json.dumps({m: c for m, c in excs.items() if c}, sort_keys=True) + ";")
    L.append("const __LINC_OBJ = " + json.dumps(table["O"]["A"], sort_keys=True, separators=(",", ":")) + ";")
    L.append("const __LINC_OBJ_B = " + json.dumps(table["O"]["B"], sort_keys=True, separators=(",", ":")) + ";")
    L.append("const __LINC_ARITY_RUN = " + json.dumps(table["arity_run"], sort_keys=True, separators=(",", ":")) + ";")
    L.append("const __LINC_DIR_REFUSED = " + json.dumps({o: 1 for o in table["dir_refused"]}, sort_keys=True) + ";")
    # the owners whose CPython objects carry a per-object attribute dictionary (the oracle's observation)
    L.append("const __LINC_DICT_OWNERS = " + json.dumps({o: 1 for o in sorted(names["owners"])
                                                          if names["owners"][o].get("has_dict")}, sort_keys=True) + ";")
    L.append(JS_BODY.strip("\n"))
    L.append("")
    L.append("//# sourceMappingURL=linc_table.js.map")
    return "\n".join(L) + "\n"


JS_BODY = r"""
const __LINC_BUILT = Object.create(null);
function __lincRow(key) {
    let r = __LINC_BUILT[key];
    if (r === undefined) {
        const src = __LINC_ROWS[key];
        if (src === undefined) return (__LINC_BUILT[key] = null);
        r = Object.create(null);
        if (src[1] !== "") for (const n of __pyFnCall(__pyExcHost(src[1].split), src[1], " ")) r[n] = 0;
        if (src[0] !== "") for (const n of __pyFnCall(__pyExcHost(src[0].split), src[0], " ")) r[n] = 1;
        __LINC_BUILT[key] = r;
    }
    return r;
}
/** THE runtime decision: 1 ADMITTED, 0 REFUSED, undefined ABSENT. An owner with no row has no admitted name: every
 *  read of it refuses (fail closed). */
export function __lincDecide(axis, owner, name) {
    const r = __lincRowOf(axis, owner);
    if (r === null) return 0;
    return r[name];
}
// (the row of an (axis, owner), found without building the key string on every decision)
const __LINC_BY_AXIS = { A: Object.create(null), T: Object.create(null), B: Object.create(null), K: Object.create(null) };
export function __lincRowOf(axis, owner) {
    const c = __LINC_BY_AXIS[axis];
    let r = c[owner];
    if (r === undefined) r = c[owner] = __lincRow(axis + ":" + owner);
    return r;
}
/** Does the table have a row for this owner? */
export function __lincHasRow(axis, owner) {
    return __lincRowOf(axis, owner) !== null;
}
/** The owner's CPython names (admitted + refused), sorted: CPython's `dir()` of a builtin value / type. */
export function __lincNames(axis, owner) {
    const r = __lincRow(axis + ":" + owner);
    return r === null ? null : Object.keys(r).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
}
/** R2: is `dir()` of this owner CPython's list exactly (the sweep's verdict)? */
export function __lincDirExact(owner) {
    return __LINC_DIR_REFUSED[owner] !== 1;
}
/** Does CPython keep a per-object attribute dictionary (`__dict__`) for the values of this owner? */
export function __lincHasDict(owner) {
    return __LINC_DICT_OWNERS[owner] === 1;
}
/** THE refusal of a read off the table: key `LINC:<axis>:<owner>.<name>`. */
export function __lincRefuse(axis, owner, name, domain) {
    const q = (owner === "-" || owner === "builtins" ? "" : __pyFnCall(__pyExcHost(owner.replace), owner, /^type:/, "") + ".") + name;
    const key = "LINC:" + axis + ":" + owner + "." + name + (domain === undefined ? "" : "#" + domain);
    throw new PythscribeRefused(key + ": " + q + " is not supported by pythscribe (inclusion table; move it to @py / the server)");
}
// THE module / standard-library class registries: ONE per realm (a registry symbol), so the inline `pyths run`
// program, the package runtime and every facade agree on which namespace object is which module.
const __LINC_MODULES = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pythscribe.linc.modules"), () => (new WeakMap()));
const __LINC_CLASSES = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pythscribe.linc.classes"), () => (new WeakMap()));
// the callable OBJECTS of the table (a module's functions and classes, the builtin functions):
// function -> [axis, owner, name, CPython type name, CPython repr | null, CPython __name__]
const __LINC_EXCS = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pythscribe.linc.exceptions"), () => (new WeakMap()));
const __LINC_OBJS = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pythscribe.linc.objects"), () => (new WeakMap()));
// a standard-library CLASS the shim implements as a generator function: its instances are JS generator objects whose
// prototype is the function's own `prototype` (never CPython's `generator`): prototype -> [axis, owner, name, the class
// object the module exports (the facade's, registered last)]
const __LINC_GENS = ((k, make) => { const g = globalThis, v = g[k]; if (v !== undefined && v !== null) return v; const s = make(); try { g[k] = s; } catch { /* a global that takes no new property (non-extensible, sealed, frozen, the key read-only): this module keeps its own */ } return s; })(Symbol.for("pythscribe.linc.generators"), () => (new WeakMap()));
/** The table entry whose CPython CLASS this generator object is an instance of (undefined: a plain generator). */
export function __lincGenOf(g) {
    return __LINC_GENS.get(Object.getPrototypeOf(g));
}
function __lincRegisterObj(fn, axis, owner, name, row) {
    if (typeof fn !== "function") return;
    if (row[0] === "type" && fn.prototype !== undefined && fn.prototype !== null
        && Object.getPrototypeOf(fn) === Object.getPrototypeOf(function* () {})) __LINC_GENS.set(fn.prototype, [axis, owner, name, fn]);
    const old = __LINC_OBJS.get(fn);
    if (old === undefined) { __LINC_OBJS.set(fn, [axis, owner, name, row[0], row[1], row[2]]); return; }
    // ONE runtime function behind two CPython objects: an observation the two agree on stays; any other refuses
    if (old[3] !== row[0]) old[3] = null;
    if (old[4] !== row[1]) old[4] = null;
    if (old[5] !== row[2]) old[5] = null;
}
// The runtime modules hand over the function objects of their builtin names as THUNKS (`() => ({len: pyLen})`):
// the inline `pyths run` program concatenates the modules, so a registration at module-evaluation time would run
// before this table's own `const`s exist. `var` (hoisted, no initializer) is deliberate.
var __LINC_PENDING;
// (`= __LINC_BFN ?? null`: the same hoisted binding, never reset by this line; a VALUE from the start, so the
// reserved-name scanner's node probe sees a module binding and not `undefined`)
var __LINC_BFN = __LINC_BFN ?? null;
export function __lincRegisterBuiltins(thunk) {
    (__LINC_PENDING ??= []).push(thunk);
}
function __lincFlush() {
    void __lincRegisterBuiltins; // (the inline extraction keeps the registration entry wherever an observation exists)
    const ts = __LINC_PENDING;
    __LINC_PENDING = undefined;
    __LINC_BFN ??= Object.create(null);
    for (const t of ts) {
        const map = t();
        for (const n of Object.keys(map)) {
            const row = __LINC_OBJ_B[n];
            __LINC_BFN[n] = map[n];
            if (row !== undefined) __lincRegisterObj(map[n], "B", "builtins", n, row);
        }
    }
}
/** The registered function object of a builtin NAME (undefined: not registered in this program). */
export function __lincBuiltin(name) {
    if (__LINC_PENDING !== undefined) __lincFlush();
    return __LINC_BFN ? __LINC_BFN[name] : undefined;
}
/** The table's record of a callable object (undefined: not a callable of the table). */
export function __lincObjOf(fn) {
    if (__LINC_PENDING !== undefined) __lincFlush();
    return __LINC_OBJS.get(fn);
}
/** A facade registers its namespace (and the shim's own) under the module's CPython name, and the shim's classes
 *  under their CPython qualified name. */
export function __lincRegisterModule(ns, name, impl) {
    __LINC_MODULES.set(ns, name);
    __LINC_MODULES.set(impl, name);
    // (a namespace the ownership authority found unowned before it was registered is owned from now on)
    const forget = __pyRealmSlot(Symbol.for("pyths.made.stamp"))?.forget;
    if (forget !== undefined) { forget(ns); forget(impl); }
    const cs = __LINC_CLASSES_OF[name];
    if (cs !== undefined) {
        for (const c of cs) {
            const C = impl[c];
            if (typeof C === "function") __LINC_CLASSES.set(C, name + "." + c);
            // (a generator-implemented class the facade wraps for its count is the same class)
            if (typeof ns[c] === "function" && ns[c] !== C) __LINC_CLASSES.set(ns[c], name + "." + c);
        }
    }
    const es = __LINC_EXCS_OF[name];
    if (es !== undefined) {
        for (const c of es) { const C = impl[c]; if (typeof C === "function" && !__LINC_EXCS.has(C)) __LINC_EXCS.set(C, name + "." + c); }
    }
    const os = __LINC_OBJ[name];
    if (os !== undefined) for (const n of Object.keys(os)) {
        __lincRegisterObj(impl[n], "A", name, n, os[n]);
        // an export the facade wraps (`__lincArity`) is the same entry's object
        if (ns[n] !== impl[n]) __lincRegisterObj(ns[n], "A", name, n, os[n]);
    }
}
/** lincint M2: the object a FACTORY of the table returns (`functools.lru_cache(f)`, `operator.itemgetter(k)`)
 *  is an instance of a CPython class the runtime does not have. It is recorded under the factory's entry with no
 *  type, no repr and no name, so `type()` / `repr()` / `__name__` of it refuse with that entry's key (`#type`,
 *  `#repr`, `#name`), exactly like a table callable whose observation is not ported. */
export function __lincRegisterResult(fn, owner, name) {
    __LINC_OBJS.set(fn, ["A", owner, name, null, null, null]);
    return fn;
}
/** THE run-time arity check of a module's FUNCTION export. `min` / `max` are the
 *  oracle's argument-count bounds of the entry (`admission/inclusion.json::arity`; `max === null`: unbounded). A
 *  purely positional call whose count CPython rejects is refused with the entry's key (`#arity`); a call that
 *  carries the keyword carrier is the binder's (`__pyKwArgs`), as before. The compile tier refuses the same call at
 *  compile time when its shape is static (`linc.rs::arity_refusal`); this is the escaped value and the `*args` call. */
const __LINC_KW = Symbol.for("pyths.kwargs");
export function __lincArity(impl, owner, name, min, max) {
    return __lincArityWrap(impl, "A", owner, name, min, max);
}
function __lincArityWrap(impl, axis, owner, name, min, max) {
    const w = function () {
        const n = arguments.length;
        if (n < min || (max !== null && n > max)) {
            const last = n > 0 ? arguments[n - 1] : undefined;
            if (!(last !== null && typeof last === "object" && last[__LINC_KW] === true)) __lincRefuse(axis, owner, name, "arity");
        }
        return __pyFnApply(__pyExcHost(impl), this, arguments);
    };
    // the wrapper IS the entry's object: it carries the shim function's own metadata (its declared signature, its
    // standard-library stamp) and its name
    for (const k of Reflect.ownKeys(impl)) {
        if (k === "length" || k === "prototype" || k === "arguments" || k === "caller") continue;
        Object.defineProperty(w, k, Object.getOwnPropertyDescriptor(impl, k));
    }
    // a CPython class implemented as a GENERATOR function: the wrapper keeps its `prototype` (the instances' class
    // link: `isinstance`) and its own prototype (what tells a generator-implemented class apart)
    if (Object.getPrototypeOf(impl) === __LINC_GENFN) {
        Object.defineProperty(w, "prototype", { value: impl.prototype, writable: false });
        Object.setPrototypeOf(w, __LINC_GENFN);
    }
    return w;
}
const __LINC_GENFN = Object.getPrototypeOf(function* () {});
/** THE run-time count of a `*` call of a table entry the facade does not wrap (a class export, a builtin name). The
 *  compile tier, which knows the callee, emits `callee(...__lincStarArity(axis, owner, name, [args]))` for an entry
 *  with refused bounds (`admission/inclusion.json::arity_run`); a count outside them is refused with the entry's
 *  `#arity` key, otherwise the materialised argument list is the call's. */
export function __lincStarArity(axis, owner, name, args) {
    const b = __LINC_ARITY_RUN[axis + ":" + owner + "." + name];
    if (b !== undefined) {
        const n = args.length;
        if (n < b[0] || (b[1] !== null && n > b[1])) __lincRefuse(axis, owner, name, "arity");
    }
    return args;
}
/** THE value of a builtin FUNCTION name with refused bounds: one counting wrapper per function (memoised, so every
 *  read is the same object), registered as the same entry's object (its `type()`, `repr()`, `__name__` are the
 *  builtin's). A call through it whose count CPython rejects is refused with `LINC:B:builtins.<name>#arity`; the
 *  static call of the name is the compile tier's, and the runtime's own internal calls never see the wrapper. */
const __LINC_BV = new Map();
export function __lincBV(name, fn) {
    const b = __LINC_ARITY_RUN["B:builtins." + name];
    if (b === undefined) return fn;
    let w = __LINC_BV.get(fn);
    if (w === undefined) {
        w = __lincArityWrap(fn, "B", "builtins", name, b[0], b[1]);
        __LINC_BV.set(fn, w);
        const row = __LINC_OBJ_B[name];
        if (row !== undefined) __lincRegisterObj(w, "B", "builtins", name, row);
    }
    return w;
}
/** A shim registers a class it does not export under its CPython name (`re.Pattern`, `re.Match`). */
export function __lincRegisterClass(C, owner) {
    if (typeof C === "function") __LINC_CLASSES.set(C, owner);
}
/** The CPython module name of a registered namespace object (undefined: not a standard-library module). */
export function __lincModuleOf(ns) {
    return __LINC_MODULES.get(ns);
}
/** The CPython qualified name of a registered standard-library EXCEPTION class (undefined: not one). */
export function __lincExcOf(C) {
    return __LINC_EXCS.get(C);
}
/** The CPython qualified name of a registered standard-library class (undefined: not one). */
export function __lincClassOf(C) {
    return __LINC_CLASSES.get(C);
}
"""


def facade(m: str, table: dict, classes=()) -> str:
    L = [f"// GENERATED by scripts/gen_linc.py from admission/inclusion.json -- do not edit; regenerate (`--write`).",
         f"// THE module object of `{m}`: exactly the inclusion table's names (a name off the table is not a",
         "// property of this namespace, so every dynamic read reaches the attribute authority's miss arm).",
         f"import * as __impl from \"./{m}.js\";",
         f"import * as __self from \"./{m}.facade.js\";",
         "import { __lincRegisterModule, __lincArity } from \"../linc_table.js\";"]
    for n in table["A"].get(m, ()):
        if n == "__name__":
            L.append(f"export const __name__ = {json.dumps(m)};")  # the module's own name (CPython: `m.__name__`)
        elif f"A:{m}.{n}" in table.get("arity_facade", {}) and (n not in classes or f"{m}.{n}" in table.get("T_genclass", ())):
            mn, mx = table["arity_facade"][f"A:{m}.{n}"]
            L.append(f"export const {n} = __lincArity(__impl.{n}, {json.dumps(m)}, {json.dumps(n)}, {mn}, "
                     f"{'null' if mx is None else mx});")
        else:
            L.append(f"export const {n} = __impl.{n};")
    L.append(f"__lincRegisterModule(__self, {json.dumps(m)}, __impl);")
    L.append("")
    L.append(f"//# sourceMappingURL={m}.facade.js.map")
    return "\n".join(L) + "\n"


def rs_list(name: str, xs) -> str:
    return f"pub static {name}: &[&str] = &[" + ", ".join(json.dumps(x) for x in xs) + "];\n"


def rs_twin(names: dict, table: dict) -> str:
    C = complement(names, table)
    out = ["// GENERATED by scripts/gen_linc.py from admission/inclusion.json -- do not edit; regenerate (`--write`).\n",
           "// THE inclusion table of the compile tier. Read only through `crate::linc`.\n",
           "// Every list is sorted (binary search).\n\n"]
    out.append(rs_list("M", table["M"]))
    out.append(rs_list("M_EXTRA", table["M_extra"]))
    out.append(rs_list("M_FROM_ONLY", table["M_from_only"]))
    out.append(rs_list("B", table["B"]))
    out.append(rs_list("B_REFUSED", C["B"]))
    out.append(rs_list("B_VALUE_REFUSED", table["B_value_refused"]))
    out.append(rs_list("K", table["K"]))
    out.append(rs_list("K_CLASSES", sorted(f"{m}.{c}" for m in table["A"] for c in names["modules"][m]["classes"]
                                         if c not in names["modules"][m]["exceptions"] and c in table["A"][m])))
    out.append(rs_list("D_REFUSED_DEFS", table["D"]["refused_defs"]))
    out.append(rs_list("D_REFUSED_ATTRS", table["D"]["refused_attrs"]))

    def rows(name, adm, ref):
        s = f"pub static {name}: &[(&str, &[&str], &[&str])] = &[\n"
        for o in sorted(set(adm) | set(ref)):
            s += f"    ({json.dumps(o)}, &[" + ", ".join(json.dumps(x) for x in adm.get(o, ())) + "], &[" + \
                 ", ".join(json.dumps(x) for x in ref.get(o, ())) + "]),\n"
        return s + "];\n"
    out.append(rows("A", table["A"], C["A"]))
    out.append(rows("T", {o: v for o, v in table["T"].items() if o.startswith("type:")},
                    {o: v for o, v in C["T"].items() if o.startswith("type:")}))
    out.append("pub static ARITY: &[(&str, u32, i32)] = &[\n" + "".join(
        f"    ({json.dumps(k)}, {v[0]}, {-1 if v[1] is None else v[1]}),\n" for k, v in sorted(table["arity"].items()))
        + "];\n")
    out.append("pub static ARITY_RUN: &[(&str, u32, i32)] = &[\n" + "".join(
        f"    ({json.dumps(k)}, {v[0]}, {-1 if v[1] is None else v[1]}),\n" for k, v in sorted(table["arity_run"].items()))
        + "];\n")
    out.append(rs_list("HOST_ONLY", table["host_only"]))
    out.append(rows("STAR", {m: sorted(names["modules"][m]["star"]) for m in table["M"]}, {}))
    return "".join(out)


def manifest(names: dict, table: dict) -> str:
    """The sweep manifest (plan §5.1): every (axis, owner, name) the sweep owes cells for, with the expected decision
    COMPUTED from the table: `admitted` / `refused` (key) / per owner the complement. Generated BEFORE any run."""
    C = complement(names, table)
    rows = []
    for m in sorted(names["modules"]):
        for n in table["A"].get(m, ()):
            rows.append(["A", m, n, "admitted"])
        for n in C["A"][m]:
            rows.append(["A", m, n, "refused"])
    for o in sorted(names["owners"]):
        if o in table.get("T_unbuildable", ()):
            rows.append(["T", o, "__probe__", "unbuildable"])  # no value of this owner can exist: one cell, the refusal
            continue
        for n in table["T"].get(o, ()):
            rows.append(["T", o, n, "admitted"])
        for n in C["T"][o]:
            rows.append(["T", o, n, "refused"])
    for n in table["B"]:
        rows.append(["B", "builtins", n, "admitted"])
    for n in C["B"]:
        rows.append(["B", "builtins", n, "refused"])
    for m in sorted(names["modules"]):
        rows.append(["M", "-", m, "admitted" if m in table["M"] else "refused"])
    for n in table["D"]["refused_defs"]:
        rows.append(["D", "def", n, "refused"])
    for n in table["D"]["refused_attrs"]:
        rows.append(["D", "attr", n, "refused"])
    for n in sorted(set(table["K"]) | {f"{m}.{c}" for m in table["A"] for c in names["modules"][m]["classes"]
                                        if c not in names["modules"][m]["exceptions"] and c in table["A"][m]}):
        rows.append(["K", "-", n, "admitted" if n in table["K"] else "refused"])
    return dumps({"version": 1, "rows": rows})


def twins(names: dict, table: dict) -> dict[Path, str]:
    out: dict[Path, str] = {}
    js = js_twin(names, table)
    out[JS_TWIN] = js
    out[JS_TWIN.with_name("linc_table.js.map")] = identity_map("linc_table.js", js)
    for m in table["M"]:
        f = facade(m, table, set(names["modules"][m]["classes"]))
        out[RT / "stdlib" / f"{m}.facade.js"] = f
        out[RT / "stdlib" / f"{m}.facade.js.map"] = identity_map(f"{m}.facade.js", f)
    for p in list(out):
        out[VENDORED / p.relative_to(RT)] = out[p]
    out[RS_TWIN] = rs_twin(names, table)
    out[MANIFEST] = manifest(names, table)
    return out


def runtime_hashes() -> dict:
    h = {}
    for p in sorted(RT.rglob("*.js")):
        if p.name.endswith(".test.js") or ".facade." in p.name or p.name == "linc_table.js":
            continue
        h[p.relative_to(REPO).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return {"runtime_sha256": hashlib.sha256(json.dumps(h, sort_keys=True).encode()).hexdigest(),
            "binary_sha256": hashlib.sha256(PYTHS.read_bytes()).hexdigest() if PYTHS.exists() else None}


# ============================================================================================= the gate
def check(evidence: bool, oracle_too: bool = True) -> list[str]:
    bad: list[str] = []
    if not NAMES.exists() or not TABLE.exists():
        return ["G1: admission/cpython_names.json or admission/inclusion.json is missing"]
    names = json.loads(NAMES.read_text(encoding="utf-8"))
    table = json.loads(TABLE.read_text(encoding="utf-8"))
    # G1: every twin == the generator's output, byte for byte
    for p, text in twins(names, table).items():
        if not p.exists():
            bad.append(f"G1: twin {p.relative_to(REPO).as_posix()} is missing")
        elif p.read_bytes() != text.encode("utf-8"):
            bad.append(f"G1: twin {p.relative_to(REPO).as_posix()} differs from the generator's output")
    # G4: table ⊆ CPython's names (no host name is admitted)
    for m, ns in table["A"].items():
        extra = set(ns) - set(names["modules"].get(m, {}).get("dir", ()))
        if extra:
            bad.append(f"G4: A:{m} admits non-CPython names {sorted(extra)[:5]}")
    for o, ns in table["T"].items():
        extra = set(ns) - set(names["owners"].get(o, {}).get("names", ()))
        if extra:
            bad.append(f"G4: T:{o} admits non-CPython names {sorted(extra)[:5]}")
    extra = set(table["B"]) - set(names["builtins"]["dir"])
    if extra:
        bad.append(f"G4: B admits non-CPython names {sorted(extra)[:5]}")
    # G6: the committed CPython names == the oracle's
    if oracle_too:
        bad += check_oracle(names, oracle(sorted(names["modules"])))
    else:
        bad += check_names_header(names)
    # G2 + G3 need the built runtime and binary
    bl = binary_lists()
    probe = probe_runtime(names, sorted(names["modules"]), set(table["B"]) - set(table["B_value_refused"]))
    # G2: table ⊆ candidates of the BUILT runtime
    for m, ns in table["A"].items():
        miss = set(ns) - set(probe["modules"].get(m, ())) - {"__name__"}
        if miss:
            bad.append(f"G2: A:{m} admits names the runtime lacks: {sorted(miss)[:5]}")
    for o, ns in table["T"].items():
        miss = set(ns) - set(probe["owners"].get(o, {}).get("implemented", ()))
        if miss:
            bad.append(f"G2: T:{o} admits names the runtime does not implement: {sorted(miss)[:5]}")
    miss = set(table["B"]) - set(bl["builtins"])
    if miss:
        bad.append(f"G2: B admits names the compiler does not lower: {sorted(miss)[:5]}")
    miss = {k for k in table["K"] if "." not in k} - set(bl["bases"])
    if miss:
        bad.append(f"G2: K admits builtin bases the compiler does not implement: {sorted(miss)[:5]}")
    miss = set(table["M"]) - set(bl["stdlib_modules"])
    if miss:
        bad.append(f"G2: M admits modules the compiler does not ship: {sorted(miss)[:5]}")
    # G3: the user-visible surface == the table
    for m in table["M"]:
        keys = probe["facades"].get(m)
        if keys is None:
            bad.append(f"G3: module {m} has no loadable facade")
        elif set(keys) != set(table["A"].get(m, ())):
            bad.append(f"G3: facade {m} exports {sorted(set(keys) ^ set(table['A'].get(m, ())))[:5]} unlike the table")
    for o, ns in table["T"].items():
        got = probe["owners"].get(o, {})
        if o in table.get("T_compile_only", ()):
            continue  # not governed at run time (declared; listed in plans/LINC_V1_status.md)
        # (`__dir__` is present on every object -- `object.__dir__` -- wherever the owner's `dir()` is exact: the
        # table's presence-only name of every owner outside `dir_refused`, the rule `pyHasattr` and `pyDir` share)
        want = set(ns) | ({"__dir__"} if o not in set(table.get("dir_refused", ()))
                          and o not in set(table.get("T_unbuildable", ())) and "__dir__" in set(NAMES_OF(o)) else set())
        # (a name the shim declares present and refuses at its lookup, `__pyRefusedAttr`: hasattr answers True as
        # CPython does, the read refuses by key; never on the table, which lists implemented names)
        want |= set(got.get("refused_present", ())) - set(ns)
        if set(got.get("reachable", ())) != want:
            bad.append(f"G3: owner {o}: reachable names differ from the table on "
                       f"{sorted(set(got.get('reachable', ())) ^ want)[:5]}")
        if got.get("host_reachable"):
            bad.append(f"G3: owner {o}: host members reachable as Python attributes: {got['host_reachable'][:5]}")
    # G5 (pretag): the evidence names the CURRENT runtime + binary
    if evidence:
        ev = table.get("evidence") or {}
        cur = runtime_hashes()
        for k in ("runtime_sha256", "binary_sha256"):
            if ev.get(k) != cur[k]:
                bad.append(f"G5: evidence {k} {str(ev.get(k))[:12]} is not the current {str(cur[k])[:12]} (re-run the sweep)")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--oracle", action="store_true")
    g.add_argument("--write", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--hashes", action="store_true", help="print the current runtime + binary hashes (evidence)")
    g.add_argument("--twins", action="store_true",
                   help="rewrite every twin from the COMMITTED admission/*.json (no probe; the controls use it)")
    ap.add_argument("--evidence", action="store_true", help="with --check: also G5 (pretag)")
    ap.add_argument("--no-oracle", action="store_true",
                    help="with --check: G1-G4 alone (G6 needs CPython 3.14.7 on the platform the names were recorded on)")
    a = ap.parse_args(argv)
    if a.no_oracle and (a.evidence or not a.check):
        ap.error("--no-oracle goes with --check alone: G5 is the evidence of a sweep that G6's host ran")
    if a.hashes:
        print(json.dumps(runtime_hashes()))
        return 0
    if a.twins:
        names = json.loads(NAMES.read_text(encoding="utf-8"))
        table = json.loads(TABLE.read_text(encoding="utf-8"))
        for p, text in twins(names, table).items():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(text.encode("utf-8"))
        print("[gen_linc] rewrote the twins from admission/inclusion.json")
        return 0
    if a.oracle:
        ADM.mkdir(exist_ok=True)
        mods = sorted(json.loads(NAMES.read_text(encoding="utf-8"))["modules"]) if NAMES.exists() else None
        if mods is None:
            p = subprocess.run([str(PYTHS), "linc-candidates"], input="", capture_output=True, text=True, timeout=120)
            if p.returncode != 0:
                die(f"`pyths linc-candidates` failed: {p.stderr.strip()[:300]}")
            mods = sorted(json.loads(p.stdout)["stdlib_modules"])
        NAMES.write_text(dumps(oracle(mods)), encoding="utf-8", newline="\n")
        print(f"[gen_linc] wrote {NAMES.relative_to(REPO).as_posix()}")
        return 0
    if a.write:
        names = json.loads(NAMES.read_text(encoding="utf-8"))
        bl = binary_lists()
        if not JS_TWIN.exists():  # bootstrap: the runtime imports its table; the probe itself never consults it
            empty = {"A": {}, "B": [], "T": {}, "K": [], "dir_refused": []}
            JS_TWIN.write_bytes(js_twin(names, empty).encode("utf-8"))
        ev0 = load_verdicts().get("evict", {})
        bdir0 = set(names["builtins"]["dir"])
        probe = probe_runtime(names, sorted(names["modules"]),
                              {n for n in bl["builtins"] if n in bdir0 and f"B:builtins.{n}" not in ev0})
        table = build_table(names, bl, probe)
        TABLE.write_text(dumps(table), encoding="utf-8", newline="\n")
        for p, text in twins(names, table).items():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(text.encode("utf-8"))
        nA = sum(len(v) for v in table["A"].values())
        nT = sum(len(v) for v in table["T"].values())
        print(f"[gen_linc] wrote the table: M {len(table['M'])}, A {nA}, B {len(table['B'])}, T {nT} "
              f"({len(table['T'])} owners), K {len(table['K'])}, evicted {len(table['evicted'])}; cross-check: "
              f"shim-only exports dropped by R0: "
              f"{sorted(m + '.' + n for m in table['M'] for n in probe['modules'][m] if n not in names['modules'][m]['dir'])}")
        return 0
    bad = check(a.evidence, oracle_too=not a.no_oracle)
    for b in bad:
        print(f"[gen_linc] RED {b}")
    if bad:
        print(f"[gen_linc] linc-table: RED ({len(bad)} broken equalities)")
        return 1
    print("[gen_linc] linc-table: OK (G1 twins, G2 implemented, G3 surface, G4 CPython names"
          + (", G6 header; NOT RUN: G6 oracle, G5 evidence" if a.no_oracle else ", G6 oracle" + (", G5 evidence" if a.evidence else "")) + ")")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
