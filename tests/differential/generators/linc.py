"""LINC: THE generated sweep of the inclusion table (plans/PLAN_LINC.md §5.1). A DIFFKIT generator: it adds cases only.

Surface (no filter): every table entry ∪ every complement name of axes M, A, B, T and K, from
`admission/cpython_names.json` (the oracle's `dir()`) and `admission/inclusion.json` (the table), plus a set of JS host
member names CPython does not have (expected ABSENT: CPython's own AttributeError).
The EXPECTED outcome of a cell is COMPUTED from the table, never written by hand:
  * a table entry          -> EQUAL to CPython (no pin);
  * a complement name      -> REFUSED with its key: a run-time read returns the refusal through `linc_obs` (pinned to
                              exactly `("<refused>", "<key>: <qualname> is not supported ...")`), a static read is a
                              declared compile refusal with its exact first error line;
  * a non-CPython name     -> EQUAL (CPython's AttributeError / hasattr False / the getattr default).
Any other head observation (an "admitted-only" answer: a default, False, a table-only list) matches neither CPython
nor the pin and is RED.

    PYTHS_ORACLE_PYTHON="py -3.14" py -3.14 tests/differential/diffkit run --gen tests/differential/generators/linc.py
Shards (the environment variable LINC_CELLS, comma-separated; default `dyn,static`):
    dyn      run-time read paths P1-P5, P7, P11, P13, P14 of axes A and T, the admitted names of B, star imports, K
    static   compile-time refusals (one program per cell): axes M, A (m.x / alias / from-import / star), B
    obj      the object observations of admitted callables and modules (type name, repr): reported, review r1 B1
    call     the call cells of every admitted callable (arity 0-2 over a small catalogue): reported, review r1 B3
LINC_OWNERS=<regex> restricts the owners (a shard of a shard); the manifest `tests/linc/manifest.json` lists every
(axis, owner, name) the sweep owes cells for, and `tests/linc/verdicts.py` checks the run against it.
"""
from __future__ import annotations

import importlib
import inspect
import json
import keyword
import os
import dataclasses
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))  # tests/differential
sys.path.insert(0, str(HERE.parents[2]))  # tests (sweep_judge)
import diffkit  # noqa: E402
import sweep_judge as J  # noqa: E402

REPO = HERE.parents[3]
NAMES = json.loads((REPO / "admission" / "cpython_names.json").read_text(encoding="utf-8"))
TABLE = json.loads((REPO / "admission" / "inclusion.json").read_text(encoding="utf-8"))
CELLS = set((os.environ.get("LINC_CELLS") or "dyn,static").split(","))
OWNERS = re.compile(os.environ.get("LINC_OWNERS") or ".")
ENTRIES = re.compile(os.environ.get("LINC_ENTRIES") or ".")  # restricts the builtin NAMES of the call / obj shards
CALL_OWNERS = re.compile(os.environ.get("LINC_CALL_OWNERS") or ".")  # restricts the owners of the call shard only
BOTH = ("compile", "run")

# JS host member names (never Python attributes): expected ABSENT on every owner CPython does not define them on
HOST = ["constructor", "toString", "hasOwnProperty", "valueOf", "isPrototypeOf", "entries", "push", "forEach",
        "length", "prototype", "bind", "apply", "then", "next", "size", "has", "delete", "slice", "indexOf", "map",
        # the own host members of a JS function / error (never enumerable: the stored-attribute rule's other side)
        "name", "message", "stack",
        # runtime slots (`__py*`): never Python attributes, on a prototype or as an own stamp
        "__pysub__", "__pytuple__", "__pyparams__"]

HELPERS = '''
def linc_obs(f):
    try:
        return f()
    except BaseException as e:
        if type(e).__name__ == "PythscribeRefused":
            return ("<refused>", str(e))
        raise
LINC_D = ["linc-default"]
def linc_addr(s):
    # an object's identity address (`<function f at 0x7f..>`) is a per-run value of CPython itself: never observed
    import re as _re
    return _re.sub(r" at 0x[0-9a-fA-F]+", " at 0x", s) if isinstance(s, str) else s
'''


def refusal(axis: str, owner: str, name: str, domain: str | None = None) -> str:
    """THE refusal message (the twin of `linc_table.js::__lincRefuse` / `linc.rs::message`)."""
    q = ("" if owner in ("-", "builtins") else re.sub(r"^type:", "", owner) + ".") + name
    key = f"LINC:{axis}:{owner}.{name}" + ("" if domain is None else "#" + domain)
    return f"{key}: {q} is not supported by pythscribe (inclusion table; move it to @py / the server)"


_PIN_CACHE: dict = {}


def refused_pin(axis: str, owner: str, name: str) -> dict:
    msg = refusal(axis, owner, name)
    if msg not in _PIN_CACHE:
        obs = dict(J.observe_call(lambda: ("<refused>", msg), refs=[]))
        _PIN_CACHE[msg] = {"reason": f"off the inclusion table: {msg.split(': ')[0]}", "obs": obs}
    return {l: _PIN_CACHE[msg] for l in BOTH}


def compile_refusal(message: str) -> dict:
    # DIFFKIT keeps the first 300 characters of `<stage> rc=<n>: <first error line>` (core.harness_obs): the pin is
    # the same cut of the message, so the key and the read are compared exactly and a long tail by its prefix
    return {"compile": {"reason": "a static read off the inclusion table (C1-C3)",
                        "obs": {"kind": "<refused>", "stage": "pyths compile",
                                "message": ("error: " + message)[:300 - len("pyths compile rc=1: ")].strip()}}}


def brand_reserved(n: str) -> bool:
    """A runtime slot name (`__py...__`): since main's brand1 (`bf70c5ca6`) the compiler refuses every program that
    names one (`brand:<name>`), so its host row's answer is that compile refusal (sweep18b r2 A76)."""
    return n.startswith("__py") and n.endswith("__")


def brand_refusal(n: str) -> dict:
    """The compile-lane pin of a `hasattr` / `getattr` host row on a brand-reserved name (the twin of the compiler's
    `brand:` message for the attribute name of a setattr / delattr / getattr / hasattr call)."""
    return compile_refusal(f"brand:{n}: the attribute name '{n}' of a `setattr` / `delattr` / `getattr` / `hasattr` "
                           f"call: `{n}` is a property name the PythScribe runtime reserves to recognise its own "
                           "values, so a program cannot bind, store, delete or read it; rename it (for example "
                           "`py_flag`)")


def ident(n: str) -> bool:
    return n.isidentifier() and not keyword.iskeyword(n)


def simple(v) -> bool:
    return type(v) in (int, float, str, bool, bytes, type(None)) or (
        type(v) is tuple and all(type(x) in (int, float, str, bool) for x in v))


def cid(*parts: str) -> str:
    return ":".join(re.sub(r"[^A-Za-z0-9_.\-\[\]]", "_", p) for p in parts)


# ----------------------------------------------------------------------------------------------- the oracle's values
_ENV: dict = {}


def env() -> dict:
    if not _ENV:
        import warnings
        warnings.simplefilter("ignore", RuntimeWarning)  # the coroutine probe is never awaited
        exec(NAMES["user_src"] + "".join(f"import {m}\n" for m in NAMES["modules"]), _ENV)  # the committed probe sources only
    return _ENV


def owner_value(owner: str, j: int = 0):
    return eval(NAMES["owners"][owner]["exprs"][j], env())  # the committed probe expression of the owner


def obs_expr(read: str, value, strict: bool = False) -> str:
    """The observable of a read: the value itself when it is a plain datum, else whether it is callable. `strict`
    (the attributes of a class OBJECT, where a host class's own member can stand in for a descriptor): a value that
    is neither is observed by its type's name."""
    if simple(value):
        return read
    if strict and not callable(value):
        return f"type({read}).__name__"
    return f"callable({read})"


def complement(axis: str, owner: str) -> list[str]:
    if axis == "A":
        cp = set(NAMES["modules"][owner]["dir"]) | set(NAMES["module_type_dir"]) | set(
            NAMES["platform_variant"].get(owner, ()))
        return sorted(cp - set(TABLE["A"].get(owner, ())))
    return sorted((set(NAMES["owners"][owner]["names"]) | set(NAMES["platform_variant"].get("T:" + owner, ())))
                  - set(TABLE["T"].get(owner, ())))


def dyn_reads(target: str, axis: str, owner: str, name: str, admitted, value, group: str, setup: str, have_attrgetter):
    """The run-time read paths of one (owner, name): (path id, expression)."""
    lit = json.dumps(name)
    strict = owner.startswith("type:")
    out = [("P2", obs_expr(f"getattr({target}, {lit})", value, strict)),
           ("P2c", obs_expr(f"getattr({target}, {json.dumps(name[:1])} + {json.dumps(name[1:])})", value, strict)),
           ("P3", f"getattr({target}, {lit}, LINC_D) is LINC_D"),
           ("P4", f"hasattr({target}, {lit})")]
    # P1p: a STATIC attribute read through a parameter. `o.__class__` is lowered to `type(o)` (an X row: the construct
    # never reads the attribute; its own cell is `XC`), so it has no P1p cell.
    if ident(name) and name != "__class__" and not (name in TABLE["D"]["refused_attrs"]):
        out.append(("P1p", obs_expr(f"(lambda o: o.{name})({target})", value)))
    if admitted:
        if not simple(value):
            out.append(("P11", f"getattr({target}, {lit}) is getattr({target}, {lit})"))
        out.append(("P7", f"callable(getattr({target}, {lit}))"))
    if have_attrgetter:
        out.append(("P14", obs_expr(f"operator.attrgetter({lit})({target})", value)))
    for pid, e in out:
        yield diffkit.case(cid(axis, owner, name, pid), f"linc_obs(lambda: {e})", setup=setup, lanes=BOTH, group=group,
                           pins=None if admitted is not False else refused_pin(axis, owner, name),
                           label=f"{axis} {owner}.{name} {pid}")


def module_cases(m: str):
    adm = TABLE["A"].get(m, [])
    comp = complement("A", m)
    mod = importlib.import_module(m)
    have_ag = "attrgetter" in TABLE["A"].get("operator", ())
    setup = f"import {m}\n" + ("import operator\n" if have_ag and m != "operator" else "") + HELPERS + f"LINC_M = [{m}][0]\n"
    if "dyn" in CELLS:
        g = f"A.dyn.{m}"
        for n in adm:
            yield from dyn_reads("LINC_M", "A", m, n, True, getattr(mod, n), g, setup, have_ag)
            if ident(n):  # the static reads of an admitted name (one program per module)
                v = getattr(mod, n)
                yield diffkit.case(cid("A", m, n, "P1"), obs_expr(f"{m}.{n}", v), setup=setup, lanes=BOTH, group=g,
                                   label=f"A {m}.{n} static")
        for n in comp:
            yield from dyn_reads("LINC_M", "A", m, n, False, None, g, setup, have_ag)
        for n in HOST + sorted(set(json.loads(os.environ.get("LINC_SHIM_ONLY", "{}")).get(m, ()))):
            if n in adm or n in comp:
                continue
            hk = dict(lanes=("compile",), pins=brand_refusal(n)) if brand_reserved(n) else dict(lanes=BOTH)
            yield diffkit.case(cid("A", m, n, "host", "P4"), f"linc_obs(lambda: hasattr(LINC_M, {json.dumps(n)}))",
                               setup=setup, group=g, label=f"A {m}.{n} host hasattr", **hk)
            yield diffkit.case(cid("A", m, n, "host", "P3"),
                               f"linc_obs(lambda: getattr(LINC_M, {json.dumps(n)}, LINC_D) is LINC_D)",
                               setup=setup, group=g, label=f"A {m}.{n} host getattr default", **hk)
            yield diffkit.case(cid("A", m, n, "host", "P2"), f"linc_obs(lambda: getattr(LINC_M, {json.dumps(n)}))",
                               setup=setup, group=g, label=f"A {m}.{n} host getattr", **hk)
        # the refusal is a BaseException: `except Exception` never swallows it (§3.4), `except BaseException` does
        comp_ids = [n for n in comp if ident(n)]
        if comp_ids:
            n = comp_ids[0]
            esetup = setup + ("def linc_exc(f):\n    try:\n        return f()\n    except Exception:\n"
                              "        return 'caught-by-Exception'\n    except BaseException as e:\n"
                              "        return ('<refused>', str(e))\n"
                              "def linc_exc_alias(f):\n    B = BaseException\n    try:\n        return f()\n"
                              "    except (ValueError, B) as e:\n        return ('<refused>', str(e))\n")
            for pid, fn in (("E1", "linc_exc"), ("E2", "linc_exc_alias")):
                yield diffkit.case(cid("A", m, n, pid), f"{fn}(lambda: getattr(LINC_M, {json.dumps(n)}))", setup=esetup,
                                   lanes=BOTH, group=f"A.exc.{m}", pins=refused_pin("A", m, n),
                                   label=f"A {m}.{n} refusal vs except Exception ({pid})")
        # presence (C-6): dir / vars of a module refuse (never the table's view)
        for pid, e, key in (("P5", "dir(LINC_M)", "__dir__"), ("P5in", "'pi' in dir(LINC_M)", "__dir__"),
                            ("P13", "vars(LINC_M)", "__dict__"), ("P13in", "'pi' in vars(LINC_M)", "__dict__")):
            # P5 observes the LIST itself (a table-only list is neither CPython's nor the refusal: the control
            # `linc_presence_tableonly_dir`); `len(...) >= 0` would be True for any list
            yield diffkit.case(cid("A", m, key, pid), f"linc_obs(lambda: sorted({e}))" if pid == "P5"
                               else f"linc_obs(lambda: len({e}) >= 0)" if "in" not in pid
                               else f"linc_obs(lambda: {e})", setup=setup, lanes=BOTH, group=g,
                               pins=refused_pin("A", m, key), label=f"A {m} presence {pid}")
        # star import: CPython's star set; the admitted names are bound exactly
        star = [n for n in NAMES["modules"][m]["star"] if n in adm and ident(n)]
        if star:
            ssetup = f"from {m} import *\n" + HELPERS
            for n in star:
                yield diffkit.case(cid("A", m, n, "P6s"), obs_expr(n, getattr(mod, n)), setup=ssetup, lanes=BOTH,
                                   group=f"A.star.{m}", label=f"A {m}.{n} star-bound")
    if "static" in CELLS:
        for n in adm:  # the paired positive cells: an admitted static read compiles and is EQUAL
            if ident(n):
                yield diffkit.case(cid("A", m, n, "S0"), obs_expr(f"{m}.{n}", getattr(mod, n)), setup=f"import {m}\n",
                                   lanes=("compile",), group=f"A.static.{m}", label=f"A {m}.{n} static (admitted)")
        base = STATIC_BASE
        for n in comp:
            if not ident(n) or n in TABLE["D"]["refused_attrs"] or not hasattr(mod, n):
                continue
            k = f"LINC:A:{m}.{n}"
            yield diffkit.case(cid("A", m, n, "S1"), f"callable({m}.{n})", setup=f"import {m}\n", lanes=("compile",),
                               pins=compile_refusal(f"{k}: `{m}.{n}`: " + base.format(m=m, n=n)),
                               label=f"A {m}.{n} static read")
            # the CALL form `m.name(...)` (a capitalized name is emitted as a constructor call) reads the name too
            # (inside a lambda the oracle never calls: `sys.__breakpointhook__()` must not run in CPython)
            yield diffkit.case(cid("A", m, n, "S1c"), f"callable(lambda: {m}.{n}())", setup=f"import {m}\n", lanes=("compile",),
                               pins=compile_refusal(f"{k}: `{m}.{n}`: " + base.format(m=m, n=n)),
                               label=f"A {m}.{n} static call")
            # ... and the KEYWORD call form (its own emission arm: `m.f(...__pyKwArgs(m.f, ..))`)
            yield diffkit.case(cid("A", m, n, "S1k"), f"callable(lambda: {m}.{n}(1, linc_kw=2))", setup=f"import {m}\n",
                               lanes=("compile",), pins=compile_refusal(f"{k}: `{m}.{n}`: " + base.format(m=m, n=n)),
                               label=f"A {m}.{n} static keyword call")
            yield diffkit.case(cid("A", m, n, "S1a"), f"callable(linc_alias.{n})", setup=f"import {m} as linc_alias\n",
                               lanes=("compile",),
                               pins=compile_refusal(f"{k}: `linc_alias.{n}`: " + base.format(m=m, n=n)),
                               label=f"A {m}.{n} static read through an alias")
            names = ", ".join(TABLE["A"].get(m, ()))
            yield diffkit.case(cid("A", m, n, "S6"), f"callable({n})", setup=f"from {m} import {n}\n", lanes=("compile",),
                               pins=compile_refusal(
                                   f"{k}: `from {m} import {n}`: PythScribe's `{m}` module has no attribute '{n}' (not "
                                   f"supported yet, see the coverage policy in docs/known-limitations.md); the runtime ships only the commonly used surface "
                                   f"of the standard library, and an unsupported name is refused at compile time rather "
                                   f"than failing at load. Exported names: {names}."),
                               label=f"A {m}.{n} from-import")
        # review r1 B5: the star import crossed with a PRIOR user binding (CPython: the import rebinds the name), a
        # LATER one (the user's value wins) and BUILTIN shadowing (a star name that is also a builtin name): the
        # order of the two bindings is not modelled statically, so each form is the compile refusal `#star`
        # (lincint: ONE implementation and ONE key for the two sessions' arms)
        import builtins as _b
        fullstar = [n for n in sorted(NAMES["modules"][m]["star"]) if ident(n)]
        for n in dict.fromkeys(fullstar[:2] + [n for n in fullstar if hasattr(_b, n)][:2]):
            msg = (f"LINC:A:{m}.{n}#star: `from {m} import *` rebinds `{n}`, which this module also binds; the star "
                   f"import is bound exactly (CPython's star set) or refused (inclusion table). Import the names you "
                   f"need explicitly.")
            for pid, setup in (("S6prior", f"{n} = 2\nfrom {m} import *\n"), ("S6later", f"from {m} import *\n{n} = 2\n"),
                               ("S6fn", f"{n} = 2\nfrom {m} import *\ndef linc_star():\n    return {n}\n")):
                yield diffkit.case(cid("A", m, n, pid), "1", setup=setup, lanes=("compile",), pins=compile_refusal(msg),
                                   label=f"A {m}.{n} star import crossing a user binding ({pid})")
        for n in NAMES["modules"][m]["star"]:
            if n in adm or not ident(n):
                continue
            yield diffkit.case(cid("A", m, n, "S6s"), f"callable({n})", setup=f"from {m} import *\n", lanes=("compile",),
                               pins=compile_refusal(f"LINC:A:{m}.{n}: `{n}` (bound by `from {m} import *`) is not "
                                                    f"supported by pythscribe (inclusion table; move it to @py / the "
                                                    f"server)"),
                               label=f"A {m}.{n} read after a star import")


STATIC_BASE = ("PythScribe's `{m}` module has no attribute '{n}' (not supported yet, see the coverage policy in docs/known-limitations.md); the runtime "
               "ships only the commonly used surface of the standard library, and an unsupported name is refused at "
               "compile time rather than failing at run time")
BUILTIN_HINTS = {"open": " — file I/O is host-specific; use JS interop (fetch, node:fs) instead",
                 "input": " — use JS interop (window.prompt in the browser) instead",
                 "globals": " — compiled output has no runtime namespace object",
                 "locals": " — compiled output has no runtime namespace object",
                 "eval": " — PythScribe is an ahead-of-time compiler and does not run arbitrary Python at runtime",
                 "exec": " — PythScribe is an ahead-of-time compiler and does not run arbitrary Python at runtime",
                 "compile": " — PythScribe is an ahead-of-time compiler and does not run arbitrary Python at runtime"}


# #543: the dict view owners; a view kept beyond the expression that made it is refused (runtime.js::__pyViewEscape)
DICT_VIEW_OWNERS = ("dict_keys", "dict_values", "dict_items")


def escape_refusal(kind: str) -> str:
    """THE escaping-view refusal message (the twin of `runtime.js::__pyViewEscape`)."""
    return (f"LINC:T:{kind}.*#escape: a {kind} view kept beyond the expression that created it is not supported by "
            f"pythscribe (it would not follow later changes of its dict); consume it where it is made, e.g. "
            f"list(d.{kind[5:]}())")


def view_inline(owner: str, c):
    """#543: a dict view cannot be HELD across statements (`LINC_V = ...` is the escaping-view refusal), so the cells
    of a view owner build the view IN the expression that observes it: `LINC_V` stands for the owner's probe
    expression, re-made in each cell (`({1: 2}.keys()).name`: the view is the receiver of the read, consumed in
    place). The cell ids, their count and their expected outcomes are unchanged; only the probe value's binding."""
    expr = f"({NAMES['owners'][owner]['exprs'][0]})"
    bind = f"LINC_V = [{NAMES['owners'][owner]['exprs'][0]}][0]\n"
    return dataclasses.replace(c, expr=re.sub(r"\bLINC_V\b", expr, c.expr), setup=c.setup.replace(bind, ""))


def builtin_refusal(n: str) -> str:
    """THE first diagnostic of a read of the refused builtin `n` (the twin of `linc.rs::builtin_message`; the two
    exception-group names are refused first by #619's boundary pre-pass, whose text leads with the same key)."""
    if n in ("BaseExceptionGroup", "ExceptionGroup"):
        return (f"LINC:B:builtins.{n}: the builtin exception-group class `{n}` is not supported in PythScribe v0.2.10 "
                f"(boundary:exception-group; exception groups have no runtime)")
    return (f"LINC:B:builtins.{n}: builtin '{n}' is not supported yet (see the coverage policy in docs/known-limitations.md){BUILTIN_HINTS.get(n, '')}; "
            f"previously this compiled to a bare JS identifier and crashed at runtime with ReferenceError")


def unbuildable_cases():
    """An owner whose probe VALUE cannot exist on head (table key `T_unbuildable`): its expression names a module
    attribute or a builtin off the table, so building the value is a compile refusal. ONE cell per owner: exactly
    that refusal (the manifest row `__probe__`)."""
    bdir = set(NAMES["builtins"]["dir"])
    for o in TABLE.get("T_unbuildable", ()):
        if not OWNERS.search("T." + o):
            continue
        expr = NAMES["owners"][o]["expr"]
        msg = None
        for m, a in re.findall(r"\b([a-z]+)\.([A-Za-z_]\w*)", expr):
            if m in NAMES["modules"] and a not in TABLE["A"].get(m, ()):
                msg = f"LINC:A:{m}.{a}: `{m}.{a}`: " + STATIC_BASE.format(m=m, n=a)
                break
        if msg is None:
            for w in re.findall(r"(?<![.\w'])([A-Za-z_]\w*)", expr):
                if w in bdir and w not in TABLE["B"]:
                    msg = builtin_refusal(w)
                    break
        if msg is None and o in DICT_VIEW_OWNERS:
            # #543: a dict view cannot be HELD (an escaping view is refused at run time with its type's key)
            emsg = escape_refusal(o)
            # (a view of a NAMED dict: a fresh dict's view is exact wherever it goes and is not refused)
            yield diffkit.case(cid("T", o, "__probe__", "S0"), f"linc_obs(lambda: [LINC_DV.{o[5:]}()][0])",
                               setup=HELPERS + "LINC_DV = {1: 2}\n",
                               lanes=BOTH, pins={l: {"reason": "an escaping dict view (#543)",
                                                     "obs": dict(J.observe_call(lambda: ("<refused>", emsg), refs=[]))}
                                                 for l in BOTH},
                               label=f"T {o}: a view kept beyond its expression is refused")
            continue
        if msg is None:
            continue
        mods = sorted(set(re.findall(r"\b([a-z]+)\.", expr)) & set(TABLE["M"]))
        yield diffkit.case(cid("T", o, "__probe__", "S0"), "1",
                           setup="".join(f"import {m}\n" for m in mods) + f"LINC_V = [{expr}][0]\n", lanes=("compile",),
                           pins=compile_refusal(msg), label=f"T {o}: the owner's value cannot be built")


# the first call CPython accepts builds the instance (a predicate / function first argument before two iterables)
GENCLASS_ARGS = ["[1, 2]", "", "linc_gf, [(1, 2)]", "linc_gf, [1, 2]", "[1, 2], 2", "[1, 2], [3]", "2, [1, 2]", "1",
                 "'ab'", "[1, 2], 1, 2"]


def geninstance_cases():
    """An instance of an admitted standard-library CLASS the shim implements as a generator function (table key
    `T_genclass`, from the built runtime): governed as `instance:<m>.<C>`. A name CPython's class has is answered by
    the generator protocol where that is on the table (`__next__`, `__iter__`) and refuses otherwise; a name the class
    lacks (`send`, `gi_frame`: a generator's own) is ABSENT; `type()` / `repr()` of the instance refuse."""
    gen_row = set(TABLE["T"].get("generator", ()))
    gen_only = set(NAMES["owners"]["generator"]["names"])
    for qual in TABLE.get("T_genclass", ()):
        m, c = qual.split(".")
        owner = f"instance:{qual}"
        if not OWNERS.search("T." + owner) or f"type:{qual}" not in NAMES["owners"]:
            continue
        env_ = dict(env())
        exec("def linc_gf(*a):\n    return 1\n", env_)
        expr = None
        for args in GENCLASS_ARGS:
            try:
                v = eval(f"{qual}({args})", env_)
                expr = f"{qual}({args})"
                break
            except Exception:
                continue
        if expr is None:
            continue
        cls_names = set(NAMES["owners"][f"type:{qual}"]["names"])
        setup = f"import {m}\n" + CALL_HELPERS + f"def linc_gf(*a):\n    return 1\nLINC_V = [{expr}][0]\n"
        g = f"T.dyn.{owner}"
        for n in sorted(set(dir(v)) | (gen_only - cls_names)):
            if n in cls_names:
                adm = n in gen_row
                yield from dyn_reads("LINC_V", "T", owner, n, True if adm else False, getattr(v, n, None) if adm else None,
                                     g, setup, False)
            else:  # a generator's own name the class does not have: ABSENT (CPython's AttributeError)
                yield diffkit.case(cid("T", owner, n, "host", "P4"), f"linc_obs(lambda: hasattr(LINC_V, {json.dumps(n)}))",
                                   setup=setup, lanes=BOTH, group=g, label=f"T {owner}.{n} generator-only hasattr")
                yield diffkit.case(cid("T", owner, n, "host", "P2"), f"linc_call(lambda: getattr(LINC_V, {json.dumps(n)}))",
                                   setup=setup, lanes=BOTH, group=g, label=f"T {owner}.{n} generator-only getattr")
        for pid, e, dom in (("O.type", "type(LINC_V).__name__", "type"), ("O.repr", "repr(LINC_V)", "repr")):
            msg = refusal("A", m, c, dom)
            if msg not in _PIN_CACHE:
                _PIN_CACHE[msg] = {"reason": f"an object observation the runtime refuses: {msg.split(': ')[0]}",
                                   "obs": dict(J.observe_call(lambda: ("<refused>", msg), refs=[]))}
            yield diffkit.case(cid("T", owner, "__class__", pid), f"linc_obs(lambda: {e})", setup=setup, lanes=BOTH, group=g,
                               pins={l: _PIN_CACHE[msg] for l in BOTH}, label=f"T {owner} {pid}")
        yield diffkit.case(cid("T", owner, "__next__", "N"), "linc_call(lambda: [next(LINC_V), next(iter(LINC_V))])",
                           setup=setup, lanes=BOTH, group=g, label=f"T {owner} next() / iter()")


def owner_cases(owner: str):
    row = NAMES["owners"][owner]
    adm = TABLE["T"].get(owner, [])
    if not adm and not owner.startswith(("type:", "NoneType", "object", "function", "dict_", "userinstance")) \
            and owner not in ("functools.partial",):
        pass
    try:
        v = owner_value(owner)
    except Exception:
        return
    mods = sorted(set(re.findall(r"\b([a-z]+)\.", row["expr"])) & set(TABLE["M"]))
    # a probe that names a module attribute off the table cannot be built on head: the owner has no run-time cells
    for m, a in re.findall(r"\b([a-z]+)\.([A-Za-z_]\w*)", row["expr"]):
        if m in NAMES["modules"] and a not in TABLE["A"].get(m, ()):
            return
    # ... and one that names a builtin the compiler does not implement (`ExceptionGroup(...)`), likewise (the two
    # ECMAScript-named classes `ReferenceError` / `SyntaxError` are Python classes of the runtime since #619: swept)
    bdir = set(NAMES["builtins"]["dir"])
    for w in re.findall(r"(?<![.\w'])([A-Za-z_]\w*)", row["expr"]):
        if w in bdir and (w not in TABLE["B"] or w in TABLE.get("B_value_refused", ())):
            return
    setup = (NAMES["user_src"] + "".join(f"import {m}\n" for m in mods) + HELPERS
             + "".join(f"LINC_V{j or ''} = [{e}][0]\n" for j, e in enumerate(row["exprs"])))
    g = f"T.dyn.{owner}"
    via = TABLE.get("T_probe", {}).get(owner, {})
    for n in adm:
        # the probe value that CARRIES the name (the table's generated `T_probe`; the first value otherwise)
        j = via.get(n, 0)
        yield from dyn_reads(f"LINC_V{j or ''}", "T", owner, n, True, getattr(owner_value(owner, j), n), g, setup, False)
    if owner in TABLE.get("T_compile_only", ()):
        return  # the complement of a compile-only row is refused by C6 (the static cells), not at run time
    for n in complement("T", owner):
        yield from dyn_reads("LINC_V", "T", owner, n, False, None, g, setup, False)
    # PM: the METHOD CALL of a complement name, `o.name()` on an untyped receiver (the method-twin / inline call
    # path, #532 `deque.insert`): the read refuses before any call
    for n in complement("T", owner):
        if n in row["callables"] and ident(n) and n not in TABLE["D"]["refused_attrs"] and n != "__class__":
            yield diffkit.case(cid("T", owner, n, "PM"), f"linc_obs(lambda: LINC_V.{n}())", setup=setup, lanes=BOTH,
                               group=g, pins=refused_pin("T", owner, n), label=f"T {owner}.{n}() method call")
    cp = set(row["names"])
    for n in HOST:
        if n in cp:
            continue
        hk = dict(lanes=("compile",), pins=brand_refusal(n)) if brand_reserved(n) else dict(lanes=BOTH)
        yield diffkit.case(cid("T", owner, n, "host", "P4"), f"linc_obs(lambda: hasattr(LINC_V, {json.dumps(n)}))",
                           setup=setup, group=g, label=f"T {owner}.{n} host hasattr", **hk)
        yield diffkit.case(cid("T", owner, n, "host", "P3"),
                           f"linc_obs(lambda: getattr(LINC_V, {json.dumps(n)}, LINC_D) is LINC_D)",
                           setup=setup, group=g, label=f"T {owner}.{n} host getattr default", **hk)
    # SIBLING names: the other builtin value owners (the table's `host_value_protos`: list / tuple / range are
    # Arrays, set / frozenset Sets, bytes / bytearray byte arrays, int / float Numbers, dict, str, bool). A name
    # CPython defines on a sibling and NOT on this owner is absent here (`(1, 2).append`, `frozenset().add`,
    # `[1].keys`): the read must not be answered by the sibling's implementation, row or host prototype
    protos = TABLE.get("host_value_protos", {})
    sib = set()
    for o2 in protos:
        # (every builtin VALUE owner, not only the ones that share this owner's prototype: a name another owner's row
        # admits must not be answered here either, `[1].keys`, whichever row a faulty read consults)
        if o2 != owner and owner in protos and o2 in NAMES["owners"]:
            sib |= set(NAMES["owners"][o2]["names"])
    for n in sorted(sib - cp):
        if not ident(n):
            continue
        yield diffkit.case(cid("T", owner, n, "sib", "P4"), f"linc_obs(lambda: hasattr(LINC_V, {json.dumps(n)}))",
                           setup=setup, lanes=BOTH, group=g, label=f"T {owner}.{n} sibling hasattr")
        yield diffkit.case(cid("T", owner, n, "sib", "P3"),
                           f"linc_obs(lambda: getattr(LINC_V, {json.dumps(n)}, LINC_D) is LINC_D)",
                           setup=setup, lanes=BOTH, group=g, label=f"T {owner}.{n} sibling getattr default")
    # REPRESENTATION variants: the same owner in another run-time representation (an int past 2**53 is a BigInt, an
    # integral float is a boxed number). The owner classification must name the same owner: every admitted name is
    # present, every sibling name absent.
    for vexpr, tag in REP_VARIANTS.get(owner, ()):
        vsetup = setup + f"LINC_R{tag} = [{vexpr}][0]\n"
        for n in adm:
            if ident(n):
                yield diffkit.case(cid("T", owner, n, "rep", f"P4{tag}"),
                                   f"linc_obs(lambda: hasattr(LINC_R{tag}, {json.dumps(n)}))", setup=vsetup, lanes=BOTH,
                                   group=f"{g}.rep{tag}", label=f"T {owner}.{n} hasattr on {vexpr}")
        for n in sorted(sib - cp):
            if ident(n):
                yield diffkit.case(cid("T", owner, n, "sib", f"P4{tag}"),
                                   f"linc_obs(lambda: hasattr(LINC_R{tag}, {json.dumps(n)}))", setup=vsetup, lanes=BOTH,
                                   group=f"{g}.rep{tag}", label=f"T {owner}.{n} sibling hasattr on {vexpr}")
    if owner == "userinstance":
        # an own attribute whose name starts with an underscore, read twice (the second read of a compiled class's
        # instance takes the stamped path), and a class `__getattr__` answering a name the host object carries
        usetup = HELPERS + ("class LincU:\n    def __init__(self):\n        self._linc_p = 1\n        self.linc_q = 2\n"
                            "class LincG:\n    def __getattr__(self, n):\n        return 'ga:' + n\n"
                            "LINC_U = [LincU()][0]\nLINC_G = [LincG()][0]\n")
        yield diffkit.case(cid("T", owner, "_linc_p", "stored", "P2u"),
                           "linc_obs(lambda: (getattr(LINC_U, 'linc_q'), getattr(LINC_U, '_linc_p'), "
                           "getattr(LINC_U, '_linc_p'), LINC_U._linc_p, hasattr(LINC_U, '_linc_p')))",
                           setup=usetup, lanes=BOTH, group=f"{g}.u", label="T userinstance._linc_p own attribute, read twice")
        yield diffkit.case(cid("T", owner, "toString", "host", "P2g"),
                           "linc_obs(lambda: (getattr(LINC_G, 'toString'), getattr(LINC_G, 'linc_absent'), "
                           "LINC_G.entries, hasattr(LINC_G, 'valueOf')))",
                           setup=usetup, lanes=BOTH, group=f"{g}.u", label="T userinstance: __getattr__ answers a host name")
    # a name only SOME values of the owner carry (the table's `T_probe`: `__qualname__` of a function is the def-time
    # stamp of a method): read on the first probe value, which lacks it, the read REFUSES with the entry's key
    for n, j in sorted(via.items()):
        if j > 0 and n in adm:
            yield diffkit.case(cid("T", owner, n, "nostamp", "P2"), f"linc_obs(lambda: getattr(LINC_V, {json.dumps(n)}))",
                               setup=setup, lanes=BOTH, group=g, pins=refused_pin("T", owner, n),
                               label=f"T {owner}.{n} on a value without the stamp")
    if owner == "function":
        # a bound method forwards its function's metadata (Objects/classobject.c method_getattro)
        yield diffkit.case(cid("T", owner, "__qualname__", "bound", "P2"),
                           "linc_obs(lambda: (LincProbeD().linc_m.__qualname__, LincProbeD().linc_m.__doc__, "
                           "LincProbeD().linc_m.__name__))", setup=setup, lanes=BOTH, group=g,
                           label="T function metadata through a bound method")
        # a compiled function WITHOUT a docstring: `__doc__` is None (the generator probe has none)
        yield diffkit.case(cid("T", owner, "__doc__", "nodoc", "P2"),
                           "linc_obs(lambda: (linc_probe_g.__doc__ is None, getattr(linc_probe_g, '__doc__', 0)))",
                           setup=setup, lanes=BOTH, group=g, label="T function.__doc__ without a docstring")
    # the per-object attribute dictionary (C-3 / the gate's stored rule): an owner whose CPython objects carry a
    # `__dict__` reads back an attribute the program stored; any other owner refuses the store like CPython
    ssetup = setup + ("def linc_stored(o):\n    setattr(o, 'linc_tag', 7)\n    r = (getattr(o, 'linc_tag'), hasattr(o, 'linc_tag'),"
                      " getattr(o, 'linc_tag', LINC_D) is LINC_D)\n    delattr(o, 'linc_tag')\n"
                      "    return r + (hasattr(o, 'linc_tag'),)\n")
    if row.get("has_dict") and not owner.startswith("type:") or owner == "type:userclass":
        yield diffkit.case(cid("T", owner, "linc_tag", "stored", "P2"), "linc_obs(lambda: linc_stored(LINC_V))",
                           setup=ssetup, lanes=BOTH, group=g + ".stored", label=f"T {owner} stored attribute round trip")
    # X row `attr-read:__class__`: lowered to type(o); its generated cell (review r1 B6)
    yield diffkit.case(cid("T", owner, "__class__", "XC"), "linc_obs(lambda: (lambda o: o.__class__)(LINC_V) is type(LINC_V))",
                       setup=setup, lanes=BOTH, group=g, label=f"X {owner} o.__class__ is type(o)")
    if owner not in ("userinstance", "type:userclass", "function"):
        # presence: dir() is CPython's list exactly (strings only), or refused where the sweep evicted it
        # (a program of its own on every side, sweep18b A29: a group-mate's probe changes CPython's dir() --
        # `object.__getstate__` caches `type.__slotnames__` (typeobject.c object_getstate_default ->
        # _PyType_GetSlotNames) -- and a lane re-runs a refused group's cases alone while the oracle runs the group)
        yield diffkit.case(cid("T", owner, "__dir__", "P5"), "linc_obs(lambda: dir(LINC_V))", setup=setup, lanes=BOTH,
                           group=None, pins=refused_pin("T", owner, "__dir__") if owner in TABLE.get("dir_refused", ()) else None,
                           label=f"T {owner} dir()")


def builtin_cases():
    import builtins
    adm = TABLE["B"]
    value_refused = set(TABLE.get("B_value_refused", ()))
    if "dyn" in CELLS:
        for n in adm:
            if n in value_refused:
                continue  # admitted as a CALL only: its value read is the static `#value` refusal below
            v = getattr(builtins, n)
            e = f"{n} is {n}" if n in ("True", "False", "None", "NotImplemented", "Ellipsis") else obs_expr(n, v)
            yield diffkit.case(cid("B", "builtins", n, "P1"), e, setup="", lanes=BOTH, group="B.dyn",
                               label=f"B {n}")
    if "static" in CELLS:
        for n in sorted(value_refused):
            msg = (f"LINC:B:builtins.{n}#value: builtin '{n}' is supported as a call only; reading it as a value is "
                   f"not supported by pythscribe (inclusion table; move it to @py / the server)")
            yield diffkit.case(cid("B", "builtins", n, "S1v"), f"callable({n})", setup="", lanes=("compile",),
                               pins=compile_refusal(msg), label=f"B {n} value read (call-only builtin)")
    if "static" in CELLS:
        hints = BUILTIN_HINTS
        refused = sorted((set(NAMES["builtins"]["dir"]) | set(NAMES["platform_variant"]["builtins"]))
                         - set(NAMES["builtins"]["module_globals"]) - set(adm))
        for n in refused:
            if not ident(n) or n in ("ReferenceError", "SyntaxError") or not hasattr(builtins, n):
                continue  # the two ECMAScript globals are the JS-interop lane (linc.rs::JS_INTEROP_GLOBALS)
            msg = builtin_refusal(n)
            yield diffkit.case(cid("B", "builtins", n, "S1"), f"callable({n})", setup="", lanes=("compile",),
                               pins=compile_refusal(msg), label=f"B {n} static read")


def dunder_cases():
    """Axis D (C5): an object-model dunder defined in a class body / read as an attribute is a compile refusal with
    its key `LINC:D:def.<name>` / `LINC:D:attr.<name>` (one program per cell)."""
    if "static" not in CELLS or not OWNERS.search("D.-"):
        return
    tail = " is not supported in PythScribe v0.2.10 (boundary:object-model-dunder; planned for v0.2.11)"
    for n in TABLE["D"]["refused_defs"]:
        if not ident(n):
            continue
        yield diffkit.case(cid("D", "def", n, "S1"), "1", setup=f"class LincD:\n    def {n}(self, *a):\n        pass\n",
                           lanes=("compile",),
                           pins=compile_refusal(f"LINC:D:def.{n}: class `LincD` defines `{n}`: the object-model dunder "
                                                f"`{n}`" + tail), label=f"D def {n}")
    for n in TABLE["D"]["refused_attrs"]:
        if not ident(n):
            continue
        yield diffkit.case(cid("D", "attr", n, "S1"), "1", setup=f"def linc_d(o):\n    return o.{n}\n",
                           lanes=("compile",),
                           pins=compile_refusal(f"LINC:D:attr.{n}: the attribute `.{n}` (introspection of the object "
                                                f"model)" + tail), label=f"D attr {n}")


def type_static_cases():
    """C6: a static `T.attr` read on a builtin type OBJECT off the table is a compile refusal with its key."""
    if "static" not in CELLS:
        return
    for owner in sorted(NAMES["owners"]):
        t = owner[5:]
        if not owner.startswith("type:") or "." in t or t not in TABLE["B"] or not OWNERS.search("T." + owner):
            continue
        for n in complement("T", owner):
            if not ident(n) or n in TABLE["D"]["refused_attrs"] or n == "__class__":
                continue
            yield diffkit.case(cid("T", owner, n, "S1"), "1", setup=f"def linc_t():\n    return {t}.{n}\n",
                               lanes=("compile",), pins=compile_refusal(refusal("T", owner, n)),
                               label=f"T {owner}.{n} static read (C6)")
        if owner in TABLE.get("T_compile_only", ()):
            # lincint: a compile-only row is decided by its static cells alone, so the three names the loop above
            # leaves to other cells (`__class__`; the axis-D attributes) owe their cell HERE: on a builtin type the
            # type row is the specific owner of the read, so each is the row's own refusal (linc4)
            for n in complement("T", owner):
                if not ident(n) or not (n == "__class__" or n in TABLE["D"]["refused_attrs"]):
                    continue
                msg = refusal("T", owner, n)
                yield diffkit.case(cid("T", owner, n, "S1"), "1", setup=f"def linc_t():\n    return {t}.{n}\n",
                                   lanes=("compile",), pins=compile_refusal(msg),
                                   label=f"T {owner}.{n} static read (compile-only row)")


def module_axis_cases():
    if "static" not in CELLS:
        return
    supported = ", ".join(TABLE["M"])
    for mod in sorted(sys.stdlib_module_names):
        if mod in TABLE["M"] or mod in TABLE["M_extra"] or mod.startswith("_") or not ident(mod):
            continue
        hint = (f" — `from {mod} import …` is erased at compile time; use that form"
                if mod in ("typing", "dataclasses") else "")
        msg = (f"LINC:M:-.{mod}: `import {mod}`: standard-library module '{mod}' is not supported yet "
               f"(see the coverage policy in docs/known-limitations.md){hint}; PythScribe's runtime ships only the commonly used surface of the standard "
               f"library (supported modules: {supported}, asyncio) and an unsupported module is refused at compile time "
               f"rather than failing at load (ERR_MODULE_NOT_FOUND). A local module of the same name must use a relative "
               f"import (`from .{mod} import …`).")
        # the import is never EXECUTED by CPython (`antigravity`, `this`, `tkinter` have import-time effects)
        yield diffkit.case(cid("M", "-", mod, "S1"), "1", setup=f"if 0 > 1:\n    import {mod}\n", lanes=("compile",),
                           pins=compile_refusal(msg), label=f"M import {mod}")


def base_cases():
    """Axis K (R3): a standard-library class as a BASE, on every class-creation path (P8-P10), after resolution."""
    if "dyn" not in CELLS:
        return
    for m in TABLE["M"]:
        for c in NAMES["modules"][m]["classes"]:
            if c in NAMES["modules"][m]["exceptions"] or c not in TABLE["A"].get(m, ()):
                continue
            owner = f"{m}.{c}"
            if not OWNERS.search("K." + owner):
                continue
            admitted = owner in TABLE["K"]
            setup = (f"import {m}\n" + HELPERS + f"LINC_K = [{m}.{c}][0]\n"
                     "def linc_ident(x):\n    return x\n"
                     "class LincEntries:\n    def __mro_entries__(self, bases):\n        return (LINC_K,)\n"
                     "def linc_p9():\n    class C(linc_ident(LINC_K)):\n        pass\n    return C.__name__\n"
                     "def linc_p10():\n    class C(LincEntries()):\n        pass\n    return C.__name__\n")
            p0 = f"def linc_p0():\n    class C({m}.{c}):\n        pass\n    return C.__name__\n"
            paths = [("P8", "type('C', (LINC_K,), {}).__name__"), ("P9", "linc_p9()"), ("P10", "linc_p10()")]
            if admitted:
                setup += p0
                paths.insert(0, ("P0", "linc_p0()"))
                if "." in owner and owner in NAMES["owners"]:
                    paths += subclass_cells(owner, setup)
                    setup += SUBCLASS_SETUP.format(base=owner, args=_ctor_args(owner))
            elif "static" in CELLS:
                # C4: the STATIC base is a compile refusal (one program)
                yield diffkit.case(cid("K", "-", owner, "S0"), "linc_p0()", setup=f"import {m}\n" + p0, lanes=("compile",),
                                   pins=compile_refusal(f"LINC:K:-.{owner}: a class with the standard-library base "
                                                        f"`{owner}` is not supported by pythscribe (inclusion table; "
                                                        f"move it to @py / the server)"),
                                   label=f"K {owner} static base")
            for pid, e in paths:
                yield diffkit.case(cid("K", "-", owner, pid), f"linc_obs(lambda: {e})", setup=setup, lanes=BOTH,
                                   group=f"K.{owner}", pins=None if admitted else refused_pin("K", "-", owner),
                                   label=f"K {owner} {pid}")


# the subclass is a MODULE-LEVEL class statement with the static base (the form the compiler registers completely; a
# function-local class with a dynamic base has no `__mro__` of its own on main for ANY base: a compile-tier defect
# reported in plans/LINC_V1_status.md, not a property of the base). A raise is observed as plain data.
def builtin_base_cases():
    """Axis K of a BUILTIN base: the class OBJECT (and an instance) of a subclass never answers ABSENT for an admitted
    name of its base type (`S.difference` of a `class S(set)`: CPython's AttributeError there would be a third
    answer; a refusal is the table's own over-refusal and is not counted), and never answers a host member of the
    representation as present. One program per base."""
    if "dyn" not in CELLS:
        return
    helper = ("def linc_absent(o, names):\n    out = []\n    for n in names:\n        try:\n"
              "            if not hasattr(o, n):\n                out.append(n)\n"
              "        except BaseException as e:\n            if type(e).__name__ != 'PythscribeRefused':\n"
              "                raise\n    return out\n"
              "def linc_present(o, names):\n    out = []\n    for n in names:\n        try:\n"
              "            if hasattr(o, n):\n                out.append(n)\n"
              "        except BaseException as e:\n            if type(e).__name__ != 'PythscribeRefused':\n"
              "                raise\n    return out\n")
    for b in TABLE["K"]:
        if "." in b or b == "bool" or not OWNERS.search("K." + b) or ("type:" + b) not in TABLE["T"]:
            continue  # `bool` is not an acceptable base type in CPython (a TypeError on both sides: the P cells)
        tnames = [n for n in TABLE["T"]["type:" + b] if ident(n)]
        inames = [n for n in TABLE["T"].get(b, ()) if ident(n)]
        cp = set(NAMES["owners"]["type:" + b]["names"])
        host = [n for n in HOST if n not in cp]
        setup = (f"class LincS({b}):\n    pass\n" + HELPERS + helper
                 + f"LINC_TN = {tnames!r}\nLINC_IN = {inames!r}\nLINC_HOST = {host!r}\n")
        g = f"K.sub.{b}"
        for pid, e in (("KB1", "LincS.__name__"), ("KB2", "[c.__name__ for c in LincS.__mro__]"),
                       ("KB3", "linc_absent(LincS, LINC_TN)"), ("KB4", "linc_present(LincS, LINC_HOST)"),
                       ("KB5", "linc_absent(LincS(), LINC_IN)"), ("KB6", "linc_present(LincS(), LINC_HOST)")):
            # (id segment `sub`: a non-equal cell is a THIRD ANSWER of the subclass, never an eviction of the base)
            yield diffkit.case(cid("K", "-", b, "sub", pid), f"linc_obs(lambda: {e})", setup=setup, lanes=BOTH, group=g,
                               label=f"K {b} subclass class object {pid}")


SUBCLASS_SETUP = ("class LincK({base}):\n    def linc_extra(self):\n        return 41\n"
                  "def linc_ki():\n    return LincK{args}\n"
                  "def linc_store(x):\n    x.linc_tag = 7\n    return x.linc_tag\n"
                  "def linc_kobs(f):\n    try:\n        return f()\n    except BaseException as e:\n"
                  "        if type(e).__name__ == 'PythscribeRefused':\n            return ('<refused>', str(e))\n"
                  "        return ('<raise>', type(e).__name__)\n")


def _ctor_args(owner: str) -> str:
    e = NAMES["owners"][owner]["expr"]
    return e[len(owner):] if e.startswith(owner + "(") else "()"


def subclass_cells(owner: str, setup: str):
    """Axis K of a standard-library class: is SUBCLASSING faithful? A subclass with one added method, built from the
    owner's own probe arguments, observed on every generic observable of a subclass instance. A class with a
    non-equal cell leaves K (the verdicts' eviction), so its base refuses."""
    try:
        base = owner_value(owner)
        addr = " at 0x" in repr(base)
    except Exception:
        addr = True
    cells = [("KS1", "LincK.__name__"), ("KS2", "[c.__name__ for c in LincK.__mro__]"),
             ("KS3", "issubclass(LincK, LINC_K)"), ("KI1", "type(linc_ki()).__name__"),
             ("KI2", "isinstance(linc_ki(), LINC_K)"), ("KI3", "linc_ki().linc_extra()"),
             ("KI5", "linc_store(linc_ki())"), ("KI6", "type(linc_ki()) is LINC_K"),
             ("KI7", "linc_ki() == linc_ki()"), ("KI8", "hasattr(linc_ki(), 'linc_extra')")]
    if not addr:
        cells += [("KI4", "repr(linc_ki())"), ("KI9", "str(linc_ki())")]
    return [(pid, f"linc_kobs(lambda: {e})") for pid, e in cells]


CATALOGUE = ["0", "1", "-1", "2", "2.5", "-0.0", "float('nan')", "float('inf')", "True", "None", "'a'", "'ab'", "''",
             "b'a'", "[1]", "[3, 1, 2]", "()", "(1, 2)", "{}", "{'a': 1}", "255", "linc_f1", "LINC_IT()",
             "int", "'[1, 2]'", "'NFC'", "LincCallC()"]
SMALL = ["0", "1", "2", "2.5", "'a'", "'ab'", "[3, 1, 2]", "None", "linc_f1", "int", "'NFC'"]
TINY = ["1", "2", "'ab'", "[3, 1, 2]", "linc_f1"]
# builtins whose call has an I/O or process effect: no call cell (exempt from the "an entry with no call cell is off
# the table" rule, by name and reason)
CALL_EXEMPT = {"print": "writes stdout", "input": "reads stdin", "breakpoint": "debugger", "help": "pager",
               "open": "file I/O", "exit": "site builtin", "quit": "site builtin",
               "classmethod": "a decorator form only (the free call is the compile refusal `#value`)",
               "staticmethod": "a decorator form only (the free call is the compile refusal `#value`)",
               "super": "the zero-argument form inside a method only",
               "property": "the decorator form is the admitted use; a FREE call `property(f)` builds a plain object "
                           "(it iterates as a dict: silent). OPEN, listed in plans/LINC_V1_status.md; evicting the "
                           "name would leave lincrt2's `type:property` row without a value",
               "TypeError": "the builtin NAME TypeError is the JS global (#545 residual, compile tier): `TypeError(x)` "
                            "is CPython's only for one str argument. OPEN, listed in plans/LINC_V1_status.md"}
# `hash`: only an argument whose hash CPython defines by VALUE is a cell (a str / bytes hash is salted per process, an
# object's is its address)
HASH_OK = ("0", "1", "-1", "2", "2.5", "-0.0", "float('inf')", "True", "None", "()", "(1, 2)", "255", "[1]", "[3, 1, 2]",
           "{}", "{'a': 1}", "")
CALL_HELPERS = HELPERS + """
def linc_f1(*a):
    return 1
class LincCallC:
    def __init__(self):
        self.a = 1
def LINC_IT():
    return iter([1, 2])
def linc_simple(r):
    t = type(r)
    if t in (int, float, str, bool, bytes) or r is None:
        return True
    if t in (tuple, list):
        return all(linc_simple(x) for x in r)
    return False
def linc_call(f):
    # review r1 B3/B4: the RAW outcome of one call, as plain data: a value, CPython's type name of an object result,
    # the exception's type name and message, or the refusal
    try:
        r = f()
        try:
            simple = linc_simple(r)
        except BaseException:
            simple = False  # (classifying the result read its type, which refuses: an object; the CT cell judges that)
        if simple:
            if type(r) is str and " at 0x" in r:
                return ("<value with an address>", r.split(" at 0x")[0])
            return ("<value>", r)
        # an object result is observed by what it DOES: a set by its sorted members (its iteration order is the
        # implementation's), an iterable by its first items (an infinite iterator is cut), a class or a callable as
        # such (its repr belongs to ITS owner's cells, not to this entry), anything else by its repr when CPython's
        # repr is a fixed text. The result's TYPE is the `CT` cells' job.
        if isinstance(r, (set, frozenset)):
            return ("<set>", sorted([x if linc_simple(x) else "<object>" for x in r], key=repr))
        if isinstance(r, type) or callable(r):
            return ("<class or callable>",)
        try:
            it = iter(r)
        except TypeError:
            rr = repr(r)
            return ("<object>", rr) if " at 0x" not in rr else ("<object with an address>",)
        items = []
        for _ in range(6):
            try:
                items.append(next(it))
            except StopIteration:
                return ("<iterable>", "exhausted", [x if linc_simple(x) else "<object>" for x in items])
        return ("<iterable>", "more", [x if linc_simple(x) else "<object>" for x in items])
    except BaseException as e:
        if type(e).__name__ == "PythscribeRefused":
            return ("<refused>", str(e))
        return ("<raise>", type(e).__name__, str(e))
"""


CALL_HELPERS += """
def linc_rtype(f):
    # the TYPE of a call's result (cells `CT`): CPython's type name, the refusal, or the exception's TYPE when the call
    # raises (the message is the matching `C` cell's; the type is what tells an arity refusal's TypeError apart)
    try:
        return ("<type>", type(f()).__name__)
    except BaseException as e:
        if type(e).__name__ == "PythscribeRefused":
            return ("<refused>", str(e))
        return ("<raise>", type(e).__name__)
"""


# lincint M3: the catalogue has no COMPLEX value, so a `cmath` entry was judged on real arguments
# only. Every callable of `cmath` also owes these arity-1 cells (`C1.z<i>`): both signs of zero in each part, the
# branch cuts, the special values, a large and a subnormal magnitude, and ordinary points off the axes.
COMPLEX = ["(0.75+0.75j)", "(3+4j)", "(-3-4j)", "1j", "-1j", "complex(-0.0, 0.0)", "complex(0.0, -0.0)",
           "complex(-0.0, -0.0)", "complex(float('inf'), 1)", "complex(float('-inf'), 1)", "complex(float('nan'), 0)",
           "complex(1, float('inf'))", "complex(float('nan'), float('inf'))", "complex(1e308, 1e308)",
           "complex(1e-310, 1e-310)", "(0.5-2j)", "(-2+0j)", "complex(-2, -0.0)", "(1.5+0j)", "complex(1, 1e-200)",
           "(0.3+0.4j)", "(-0.6+0.8j)", "(2.5-1.25j)", "(1e5+1e-5j)", "complex(float('-inf'), float('-inf'))",
           "complex(float('inf'), float('-inf'))", "complex(float('-inf'), 0)", "complex(0, float('-inf'))",
           "complex(float('nan'), float('nan'))", "complex(1.7e308, 1.7e308)", "complex(-1.7e308, 1e308)",
           "complex(float('-inf'), float('nan'))", "complex(-0.0, float('inf'))"]


def _callee_object(axis: str, owner: str, n: str):
    import builtins
    return getattr(builtins, n) if axis == "B" else getattr(importlib.import_module(owner), n)


def _call_cells(axis: str, owner: str, n: str, callee: str, setup: str, pre: str = "", post: str = ""):
    g = f"{axis}.call.{owner}.{n}"

    def cell(pid, args, k=None):
        if n == "hash" and axis == "B" and args not in HASH_OK:
            return None
        # (a cell whose count the compile tier refuses is its own program: the refusal must not take the cells of an
        # admitted count with it, and a program of one case is never re-run case by case)
        if k is not None and rejected(k):
            return diffkit.case(cid(axis, owner, n, pid), f"linc_call(lambda: {pre}{callee}({args}){post})",
                                setup=setup, lanes=BOTH, label=f"{axis} {owner}.{n} call {pid} (refused count)")
        return diffkit.case(cid(axis, owner, n, pid), f"linc_call(lambda: {pre}{callee}({args}){post})", setup=setup,
                            lanes=BOTH, group=g, label=f"{axis} {owner}.{n} call {pid}")
    # the entry's arity record (the oracle's argument-count bounds). A static call
    # whose COUNT the record rejects is refused at compile time whatever the values are, so such a count owes ONE
    # cell (`CA.static.<k>`: the compile refusal with the entry's key; CPython must raise TypeError there) instead of
    # the catalogue's square / cube of values, which no longer reach the callable.
    rec = TABLE.get("arity", {}).get(f"{axis}:{owner}.{n}")          # the REFUSED bounds ([0, None]: none)
    orec = TABLE.get("arity_oracle", {}).get(f"{axis}:{owner}.{n}")  # CPython's bounds

    def rejected(k):
        return rec is not None and (k < rec[0] or (rec[1] is not None and k > rec[1]))

    def static_cell(k):
        a = ", ".join((CATALOGUE * 4)[:k])
        q = n if owner == "builtins" else f"{owner}.{n}"
        msg = (f"LINC:{axis}:{owner}.{n}#arity: {q}() is called with {k} argument(s); CPython rejects this argument "
               f"count (TypeError), and pythscribe refuses the call at compile time (inclusion table)")
        return diffkit.case(cid(axis, owner, n, f"CA.static.{k}"), f"linc_call(lambda: {pre}{callee}({a}){post})",
                            setup=setup, lanes=("compile",), pins=compile_refusal(msg), group=f"{g}.arity{k}",
                            label=f"{axis} {owner}.{n} static call, {k} argument(s): refused")
    out = [static_cell(k) for k in range(4) if rejected(k)]
    if rec is not None and rec[1] is not None and rec[1] + 1 > 3:
        out.append(static_cell(rec[1] + 1))
    # linc3 (owner 2026-11-12, "the manifest does not shrink"): a count the compile tier refuses still owes EVERY
    # value cell of the catalogue; each one is the compile refusal with the entry's `#arity` key (the verdict
    # REFUSED-ARITY), never a cell that is not generated
    out.append(cell("C0", "", 0))
    # CT: the type of the result, over the arity-0 / arity-1 calls
    out += [diffkit.case(cid(axis, owner, n, f"CT.{i}"), f"linc_rtype(lambda: {pre}{callee}({a}){post})", setup=setup,
                         lanes=BOTH, group=None if rejected(0 if a == "" else 1) else g,
                         label=f"{axis} {owner}.{n} result type CT.{i}")
            for i, a in enumerate([""] + CATALOGUE)]
    out += [cell(f"C1.{i}", a, 1) for i, a in enumerate(CATALOGUE)]
    if axis == "A" and owner == "cmath":
        out += [cell(f"C1.z{i}", a, 1) for i, a in enumerate(COMPLEX)]
    # the DYNAMIC arity cells: the callable as a VALUE and through a `*` operand (decided at the facade), one argument
    # short of CPython's minimum (`lo`), one past its positional maximum (`hi`) and exactly in range (`ok`)
    # ... for EVERY entry the oracle gives bounds: on a side that is not refused these cells are the evidence that
    # the runtime's own answer is loud (`tests/linc/verdicts.py`: an ERR-SILENT one adds the side to the refused
    # bounds); `CA.call.*` is the same count as a static call, where the compile tier does not refuse it
    if orec is not None:
        mn, mx = orec
        counts = [("lo", mn - 1)] if mn > 0 else []
        counts += [("hi", mx + 1)] if mx is not None else []
        counts += [("ok", mn)]
        # a refused side of a module FUNCTION is refused at the facade with the entry's key (pinned: the run-time
        # refusal); a class export and a builtin name's function object have no facade check (reported)
        frec = TABLE.get("arity_facade", {}).get(f"{axis}:{owner}.{n}")  # the facade wrapper's bounds
        for tag, k in counts:
            a = ", ".join((CATALOGUE * 4)[:k])
            if tag != "ok" and not rejected(k):
                out.append(cell(f"CA.call.{tag}", a))
            pin = None
            if tag != "ok" and frec is not None and (k < frec[0] or (frec[1] is not None and k > frec[1])):
                msg = refusal(axis, owner, n, "arity")
                if msg not in _PIN_CACHE:
                    _PIN_CACHE[msg] = {"reason": f"the arity refusal at the facade: {msg.split(': ')[0]}",
                                       "obs": dict(J.observe_call(lambda: ("<refused>", msg), refs=[]))}
                pin = {l: _PIN_CACHE[msg] for l in BOTH}
            out.append(diffkit.case(cid(axis, owner, n, f"CA.dyn.{tag}"),
                                    f"linc_call(lambda: {pre}(lambda g: g({a}))({callee}){post})", setup=setup, lanes=BOTH,
                                    group=g, pins=pin, label=f"{axis} {owner}.{n} escaped value, {k} argument(s)"))
            out.append(diffkit.case(cid(axis, owner, n, f"CA.star.{tag}"),
                                    f"linc_call(lambda: {pre}{callee}(*[{a}]){post})", setup=setup, lanes=BOTH,
                                    group=g, pins=pin, label=f"{axis} {owner}.{n} star call, {k} argument(s)"))
    # ... and a call that carries a KEYWORD-ONLY argument on top of the positional maximum: the keyword carrier is
    # one more raw argument for the facade's count, and the call is in range (the binder's, never the arity refusal)
    if orec is not None and orec[1] is not None:
        try:
            kwonly = [p.name for p in inspect.signature(_callee_object(axis, owner, n)).parameters.values()
                      if p.kind == inspect.Parameter.KEYWORD_ONLY]
        except (TypeError, ValueError):
            kwonly = []
        for kn in kwonly[:2]:
            a = ", ".join((CATALOGUE * 4)[:orec[1]] + [f"{kn}=0"])
            out.append(cell(f"CA.kw.{kn}", a))
    # ... and every required parameter by KEYWORD, where CPython's signature takes them by name: the binder reads the
    # callable's declared signature, which the facade's wrapper must carry
    if orec is not None:
        try:
            ps = list(inspect.signature(_callee_object(axis, owner, n)).parameters.values())
        except (TypeError, ValueError):
            ps = []
        req = [p for p in ps if p.default is inspect.Parameter.empty
               and p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.POSITIONAL_ONLY)]
        if req and all(p.kind == inspect.Parameter.POSITIONAL_OR_KEYWORD for p in req):
            a = ", ".join(f"{p.name}={v}" for p, v in zip(req, (CATALOGUE * 4)[1:]))
            out.append(cell("CA.kwall", a))
    out += [cell(f"C2.{i}.{j}", f"{a}, {b}", 2) for i, a in enumerate(SMALL) for j, b in enumerate(SMALL)]
    out += [cell(f"C3.{i}.{j}.{k}", f"{a}, {b}, {c}", 3) for i, a in enumerate(TINY) for j, b in enumerate(TINY)
            for k, c in enumerate(TINY)]
    yield from (c for c in out if c is not None)


def call_cases():
    """Review r1 B3: every admitted callable owes call cells whatever `inspect.signature` says: arity 0, arity 1 over
    the catalogue, arity 2 and 3 over reduced squares / cubes. `tests/linc/verdicts.py` gates admission on them: a
    cell where CPython returns and head differs evicts the entry, and an entry with no EQUAL returning cell is off
    the table."""
    import builtins
    for m in TABLE["M"]:
        mod = importlib.import_module(m)
        if not OWNERS.search("A." + m) or not CALL_OWNERS.search("A." + m):
            continue
        setup = f"import {m}\n" + CALL_HELPERS
        # `random`: every cell reseeds first, so the call is a function of its arguments
        pre, post = ("(random.seed(7), ", ")[1]") if m == "random" else ("", "")
        for n in TABLE["A"][m]:
            if callable(getattr(mod, n)) and ident(n):
                yield from _call_cells("A", m, n, f"{m}.{n}", setup, pre, post)
    if OWNERS.search("B.builtins") and CALL_OWNERS.search("B.builtins"):
        for n in TABLE["B"]:
            if not callable(getattr(builtins, n)) or n in CALL_EXEMPT or not ENTRIES.search(n):
                continue
            yield from _call_cells("B", "builtins", n, n, CALL_HELPERS)


def crossmodule_cases():
    """The attribute read keeps the module read LAST and the name admitted LAST on it. A name that one module admits
    and another refuses (`math.exp` / `cmath.exp`) is read twice on the first and then twice on the second: the second
    module's reads refuse with ITS key, whatever the first module's reads remembered."""
    seen = 0
    for ma in TABLE["M"]:
        for mb in TABLE["M"]:
            if ma == mb or not (OWNERS.search("A." + ma) and OWNERS.search("A." + mb)):
                continue
            for n in sorted(set(TABLE["A"][ma]) & set(complement("A", mb))):
                if not ident(n) or n.startswith("__") or not callable(getattr(importlib.import_module(mb), n, None)):
                    continue
                msg = refusal("A", mb, n)
                key = ("x2", msg)
                if key not in _PIN_CACHE:
                    _PIN_CACHE[key] = {"reason": f"off the inclusion table: {msg.split(': ')[0]}",
                                       "obs": dict(J.observe_call(lambda: (("<refused>", msg), ("<refused>", msg)), refs=[]))}
                setup = f"import {ma}\nimport {mb}\n" + HELPERS + f"LINC_MA = [{ma}][0]\nLINC_MB = [{mb}][0]\n"
                yield diffkit.case(
                    cid("A", mb, n, f"X2.{ma}"),
                    f"(getattr(LINC_MA, {json.dumps(n)}) is {ma}.{n}, getattr(LINC_MA, {json.dumps(n)}) is {ma}.{n}) and "
                    f"(linc_x2(lambda: getattr(LINC_MB, {json.dumps(n)})), linc_x2(lambda: getattr(LINC_MB, {json.dumps(n)})))",
                    setup=setup + "def linc_x2(f):\n    try:\n        return ('<value>', f().__name__)\n"
                                  "    except BaseException as e:\n"
                                  "        if type(e).__name__ == 'PythscribeRefused':\n"
                                  "            return ('<refused>', str(e))\n        raise\n",
                    lanes=BOTH, group=f"A.x2.{ma}.{mb}", pins={l: _PIN_CACHE[key] for l in BOTH},
                    label=f"A {mb}.{n} refused after {ma}.{n} was read twice")
                seen += 1
                if seen >= 40:
                    return


def obj_cases():
    """Review r1 B1: the observations of the OBJECT of an admitted module / callable (type, repr, str, __name__): each
    is CPython's answer exactly, or the refusal with the entry's key and the observation's domain."""
    import builtins

    def ported(rec, domain):
        """Does the table's record say the runtime answers this observation EXACTLY (the route `port`)? Else the cell
        is pinned to the refusal with the entry's key and this domain (the route `refuse`)."""
        if rec is None:
            return False
        if domain == "type":
            return rec[0] in ("builtin_function_or_method", "function", "type")
        return rec[1 if domain == "repr" else 2] is not None

    def opin(axis, owner, name, domain):
        msg = refusal(axis, owner, name, domain)
        if msg not in _PIN_CACHE:
            _PIN_CACHE[msg] = {"reason": f"an object observation the runtime refuses: {msg.split(': ')[0]}",
                               "obs": dict(J.observe_call(lambda: ("<refused>", msg), refs=[]))}
        return {l: _PIN_CACHE[msg] for l in BOTH}
    for m in TABLE["M"]:
        if not OWNERS.search("A." + m):
            continue
        mod = importlib.import_module(m)
        setup = f"import {m}\n" + HELPERS + f"LINC_M = [{m}][0]\n"
        g = f"A.obj.{m}"
        yield diffkit.case(cid("M", "-", m, "O.type"), "type(LINC_M).__name__", setup=setup, lanes=BOTH, group=g)
        yield diffkit.case(cid("M", "-", m, "O.typeis"), f"type(LINC_M) is type({m})", setup=setup, lanes=BOTH, group=g)
        yield diffkit.case(cid("M", "-", m, "O.is"), f"LINC_M is {m}", setup=setup, lanes=BOTH, group=g)
        yield diffkit.case(cid("M", "-", m, "O.isdict"), "isinstance(LINC_M, dict)", setup=setup, lanes=BOTH, group=g)
        for pid, e in (("O.repr", "repr(LINC_M)"), ("O.str", "str(LINC_M)"), ("O.fmt", "f'{LINC_M}'")):
            yield diffkit.case(cid("A", m, "__repr__", pid), f"linc_obs(lambda: {e})", setup=setup, lanes=BOTH, group=g,
                               pins=refused_pin("A", m, "__repr__"))
        for n in TABLE["A"][m]:
            if not callable(getattr(mod, n)) or not ident(n):
                continue
            rec = TABLE["O"]["A"].get(m, {}).get(n)
            for pid, e, dom in (("O.type", f"type({m}.{n}).__name__", "type"),
                                ("O.repr", f"linc_addr(repr({m}.{n}))", "repr"),
                                ("O.str", f"linc_addr(str({m}.{n}))", "repr"), ("O.fmt", f"linc_addr(f'{{{m}.{n}}}')", "repr"),
                                ("O.typed", f"type(getattr(LINC_M, {json.dumps(n)})).__name__", "type"),
                                ("O.name", f"getattr(LINC_M, {json.dumps(n)}).__name__", "name")):
                yield diffkit.case(cid("A", m, n, pid), f"linc_obs(lambda: {e})", setup=setup, lanes=BOTH, group=g,
                                   pins=None if ported(rec, dom) else opin("A", m, n, dom))
    if OWNERS.search("B.builtins"):
        vr = set(TABLE.get("B_value_refused", ()))
        for n in TABLE["B"]:
            v = getattr(builtins, n)
            if not callable(v) or n in vr or not ENTRIES.search(n):
                continue
            rec = TABLE["O"]["B"].get(n)
            for pid, e, dom in (("O.type", f"type({n}).__name__", "type"), ("O.repr", f"repr({n})", "repr"),
                                ("O.name", f"[{n}][0].__name__", "name")):
                yield diffkit.case(cid("B", "builtins", n, pid), f"linc_obs(lambda: {e})", setup=HELPERS, lanes=BOTH,
                                   group="B.obj", pins=None if ported(rec, dom) else opin("B", "builtins", n, dom))


# the other run-time representations of a builtin value owner: (expression, id tag)
REP_VARIANTS = {"int": [("2**70", "b")], "float": [("2.0", "i")]}

# ONE list: the table's (`scripts/gen_linc.py::HOST_VALUE_PROTOS`), the same the host-only name set is derived from
HOSTCALL_PROTOS = TABLE["host_value_protos"]


def hostcall_cases():
    """MEASUREMENT of the open contract question (plans/LINC_V1_status.md): an inline method CALL on an UNTYPED receiver
    (`x.entries()`) reads the JS member in emitted code and never reaches the gate. For every builtin value owner and
    every function member of its JS host prototypes (introspected with node) that CPython does not define on the owner:
    the call through an untyped parameter. CPython raises AttributeError; the cells are REPORTED (never gating): a
    cell where head returns is a silent wrong answer on a Python value."""
    import subprocess
    protos = sorted({p for ps in HOSTCALL_PROTOS.values() for p in ps})
    js = ("const o={};for(const p of " + json.dumps(protos) + "){const P=eval(p).prototype;"
          "o[p]=Object.getOwnPropertyNames(P).filter(n=>{try{return typeof P[n]==='function'}catch(e){return false}});}"
          "console.log(JSON.stringify(o))")
    members = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
    helper = HELPERS + ("def linc_hc(f):\n    try:\n        f()\n    except BaseException as e:\n"
                        "        if type(e).__name__ == 'PythscribeRefused':\n            return ('<refused>', str(e))\n"
                        "        return ('<raise>', type(e).__name__)\n    return ('<returned>',)\n"
                        "def linc_call0(o, n):\n    return o\n")
    for owner, ps in sorted(HOSTCALL_PROTOS.items()):
        if not OWNERS.search("T." + owner):
            continue
        row = NAMES["owners"][owner]
        cp = set(row["names"])
        names = sorted({n for p in ps for n in members[p]} - cp - {"constructor"})
        setup = helper + f"LINC_V = [{row['expr']}][0]\n"
        host_only = set(TABLE.get("host_only", ()))
        for n in names:
            if not ident(n):
                continue
            # a name that is host-only for EVERY Python type is refused at compile
            # time (the pinned refusal, one program per cell); a name that is also a CPython method of another type
            # stays as it was and is reported
            pin = compile_refusal(
                f"LINC:T:-.{n}#host: `.{n}()` is not a method of any Python type (it is a member of the JavaScript "
                f"host object behind the value, where CPython raises AttributeError); pythscribe refuses the call on "
                f"a receiver of unknown type at compile time (inclusion table). Call it on a JavaScript value, or use "
                f"the Python method.") if n in host_only else None
            lanes = ("compile",) if pin else BOTH
            yield diffkit.case(cid("T", owner, n, "HC0"), f"linc_hc(lambda: (lambda o: o.{n}())(LINC_V))", setup=setup,
                               lanes=lanes, pins=pin, group=f"T.hostcall.{owner}" + (f".{n}" if pin else ""),
                               label=f"T {owner}.{n}() inline, untyped")
            yield diffkit.case(cid("T", owner, n, "HC1"), f"linc_hc(lambda: (lambda o: o.{n}(linc_f0))(LINC_V))",
                               setup=setup + "def linc_f0(*a):\n    return 0\n", lanes=lanes, pins=pin,
                               group=f"T.hostcall1.{owner}" + (f".{n}" if pin else ""),
                               label=f"T {owner}.{n}(f) inline, untyped")


def port_cases():
    """The CPython ports and the refused domain this build added, as generated cells (`ports` shard):
    #527 `str(object=b'', encoding='utf-8', errors='strict')` in every positional / keyword shape, #542 `bytes(n)` /
    `bytearray(n)` at the size boundaries, #528 generator re-entry through next / send / throw / close, #554 every
    admitted `re` callable on bytes (the refused domain `A:re.*#bytes`)."""
    setup = CALL_HELPERS
    g = "P.str"
    objs = ["b'abc'", "'abc'", "5", "None", "bytearray(b'ab')", "b'\\xff'", "[1]"]
    encs = [None, "'utf-8'", "'ascii'", "1", "None", "'nope'"]
    errs = [None, "'strict'", "'ignore'", "1", "None", "'nope'"]
    for i, o in enumerate(objs):
        for j, e in enumerate(encs):
            for k, r in enumerate(errs):
                forms = []
                if e is not None or r is None:
                    forms.append(("pos", ", ".join(x for x in (o, e, r) if x is not None)))
                kw = ", ".join(x for x in (o, None if e is None else f"encoding={e}", None if r is None else f"errors={r}")
                               if x is not None)
                forms.append(("kw", kw))
                forms.append(("okw", ", ".join(x for x in (f"object={o}", None if e is None else f"encoding={e}",
                                                           None if r is None else f"errors={r}") if x is not None)))
                if e is not None:
                    forms.append(("mix", ", ".join(x for x in (o, e, None if r is None else f"errors={r}") if x is not None)))
                for tag, args in forms:
                    yield diffkit.case(cid("B", "builtins", "str", f"PS.{tag}.{i}.{j}.{k}"), f"linc_call(lambda: str({args}))",
                                       setup=setup, lanes=BOTH, group=g, label=f"str({args})")
    for i, args in enumerate(["b'abc', 'utf-8', 'strict', 1", "encoding='utf-8'", "errors='strict'", "", "object=5",
                              "b'a', 'utf-8', encoding='utf-8'", "b'a', nope=1", "b'a', 'utf-8', 'strict', errors='x'"]):
        yield diffkit.case(cid("B", "builtins", "str", f"PS.arity.{i}"), f"linc_call(lambda: str({args}))", setup=setup,
                           lanes=BOTH, group=g, label=f"str({args})")
    sizes = ["0", "1", "3", "-1", "2**63-1", "2**63", "2**63-33", "2**63-34", "-2**63", "-2**63-1", "10**30", "-10**30",
             "True", "2.5", "'a'", "None"]
    for ctor in ("bytes", "bytearray"):
        for i, n in enumerate(sizes):
            yield diffkit.case(cid("B", "builtins", ctor, f"PB.{i}"), f"linc_call(lambda: len({ctor}({n})))", setup=setup,
                               lanes=BOTH, group="P.bytes", label=f"len({ctor}({n}))")
    gsetup = setup + (
        "def linc_reenter(how):\n"
        "    box = [None]\n"
        "    def gen():\n"
        "        if how == 0:\n            yield next(box[0])\n"
        "        elif how == 1:\n            yield box[0].send(None)\n"
        "        elif how == 2:\n            yield box[0].throw(ValueError('x'))\n"
        "        elif how == 3:\n            yield box[0].close()\n"
        "        else:\n            yield [v for v in box[0]]\n"
        "    box[0] = gen()\n"
        "    return next(box[0])\n"
        "def linc_after(how):\n"
        "    box = [None]\n"
        "    def gen():\n"
        "        try:\n            yield next(box[0])\n        except ValueError as e:\n            yield str(e)\n"
        "        yield 7\n"
        "    box[0] = gen()\n"
        "    return [next(box[0]), next(box[0])]\n")
    for how in range(5):
        yield diffkit.case(cid("T", "generator", "__next__", f"PG.{how}"), f"linc_call(lambda: linc_reenter({how}))",
                           setup=gsetup, lanes=BOTH, group="P.gen", label=f"generator re-entry ({how})")
    yield diffkit.case(cid("T", "generator", "__next__", "PG.after"), "linc_call(lambda: linc_after(0))", setup=gsetup,
                       lanes=BOTH, group="P.gen", label="generator resumes after the re-entry error")
    # #532: a method CALL the builtin twin dispatches (`d.insert(0, 9)` on a deque: `insert` is a list twin) refuses
    # with the receiver's key; `args` of an error the HOST raised is `(message,)`
    if "insert" not in TABLE["T"].get("collections.deque", ()) and "deque" in TABLE["A"].get("collections", ()):
        dmsg = refusal("T", "collections.deque", "insert")
        if dmsg not in _PIN_CACHE:
            _PIN_CACHE[dmsg] = {"reason": "off the inclusion table: LINC:T:collections.deque.insert (#532)",
                                "obs": dict(J.observe_call(lambda: ("<refused>", dmsg), refs=[]))}
        dsetup = "import collections\n" + setup + "LINC_DQ = collections.deque([1])\n"
        for i, e in enumerate(["LINC_DQ.insert(0, 9)", "(lambda d: d.insert(0, 9))(LINC_DQ)"]):
            yield diffkit.case(cid("T", "collections.deque", "insert", f"PD.{i}"), f"linc_obs(lambda: {e})", setup=dsetup,
                               lanes=BOTH, group="P.deque", pins={l: _PIN_CACHE[dmsg] for l in BOTH}, label=e)
    asetup = setup + ("def linc_args(f):\n    try:\n        f()\n    except TypeError as e:\n        return e.args\n"
                      "    return 'no error'\n")
    for i, e in enumerate(["len(5)", "1 + 'a'", "[1][0][0]", "None()", "int([])"]):
        yield diffkit.case(cid("T", "TypeError", "args", f"PA.{i}"), f"linc_call(lambda: linc_args(lambda: {e}))",
                           setup=asetup, lanes=BOTH, group="P.args", label=f"args of the TypeError of {e}")
    # a callable of the table WITHOUT Python metadata (`len`, `math.sqrt`: plain JS functions) is governed like a
    # function: its host members (`bind`, `call`, `apply`, `length`) are not Python attributes
    fsetup = "import math\n" + setup + "LINC_FNS = [len, math.sqrt, abs]\n"
    for i in range(3):
        for h in ("bind", "call", "apply", "length", "prototype", "constructor"):
            yield diffkit.case(cid("T", "function", h, f"PF.{i}.has"), f"linc_obs(lambda: hasattr(LINC_FNS[{i}], '{h}'))",
                               setup=fsetup, lanes=BOTH, group="P.fn", label=f"hasattr(<builtin {i}>, '{h}')")
            yield diffkit.case(cid("T", "function", h, f"PF.{i}.get"),
                               f"linc_obs(lambda: getattr(LINC_FNS[{i}], '{h}', LINC_D) is LINC_D)", setup=fsetup, lanes=BOTH,
                               group="P.fn", label=f"getattr(<builtin {i}>, '{h}', default)")
    # the object a free `property(f)` call builds: its type is `property`; its repr (an address in CPython) refuses
    yield diffkit.case(cid("B", "builtins", "property", "PP.type"), "linc_call(lambda: type(property(linc_f1)).__name__)",
                       setup=setup, lanes=BOTH, group="P.property", label="type(property(f)).__name__")
    pmsg = refusal("B", "builtins", "property", "repr")
    if pmsg not in _PIN_CACHE:
        _PIN_CACHE[pmsg] = {"reason": "the repr of a property object carries an address in CPython: refused",
                            "obs": dict(J.observe_call(lambda: ("<refused>", pmsg), refs=[]))}
    yield diffkit.case(cid("B", "builtins", "property", "PP.repr"), "linc_obs(lambda: repr(property(linc_f1)))",
                       setup=setup, lanes=BOTH, group="P.property", pins={l: _PIN_CACHE[pmsg] for l in BOTH},
                       label="repr(property(f))")
    import re as _re
    rsetup = "import re\n" + CALL_HELPERS
    msg = ("LINC:A:re.*#bytes: re with a bytes pattern or subject is not supported by pythscribe (inclusion table; "
           "move it to @py / the server)")
    if msg not in _PIN_CACHE:
        _PIN_CACHE[msg] = {"reason": "the refused domain A:re.*#bytes (#554)",
                           "obs": dict(J.observe_call(lambda: ("<refused>", msg), refs=[]))}
    pin = {l: _PIN_CACHE[msg] for l in BOTH}
    import inspect
    for n in TABLE["A"].get("re", ()):
        fn = getattr(_re, n)
        if not callable(fn) or not ident(n) or isinstance(fn, type):
            continue
        try:
            req = [p.name for p in inspect.signature(fn).parameters.values()
                   if p.default is p.empty and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        except (TypeError, ValueError):
            continue
        # every REQUIRED text parameter in turn (and all of them) as bytes; the call's arity is always CPython's
        text = [i for i, q in enumerate(req) if q in ("pattern", "string", "repl")]
        shapes = [[i] for i in text] + ([text] if len(text) > 1 else [])
        for k, pos in enumerate(shapes):
            args = ", ".join("b'a'" if i in pos else "'a'" for i in range(len(req)))
            yield diffkit.case(cid("A", "re", n, f"PR.{k}"), f"linc_obs(lambda: linc_call(lambda: re.{n}({args})))",
                               setup=rsetup, lanes=BOTH, group=f"P.re.{n}", pins=pin, label=f"re.{n}({args})")



# lincint: the cells of the ports of this round that the shared catalogue cannot reach (a flags
# word, more than two integers, an unsorted input of several iterables, the observations of a factory's result).
# Family `PX.<i>` of the `ports` shard; each is a CALL cell of its entry (`verdicts.py::CALL`), so it gates
# admission like the catalogue cells: CPython's outcome, or the refusal with the entry's key.
INT_PORTS = {
    ("re", "compile"): (
        [f"repr(re.compile({p}, {f}))" for p in ("'a'", "'a.b'") for f in
         ("0", "1", "2", "8", "16", "32", "2 | 8", "2 | 8 | 16 | 32", "True", "False", "re.I", "re.M", "re.S",
          "512", "2 | 512", "2 ** 31 - 1")]
        + [f"re.compile('a', {f}).flags" for f in ("0", "2", "8", "16", "32", "re.I", "re.S", "True", "512")]
        + ["repr(re.compile('a' * 300, 8))[-24:]", "repr(re.compile('a' * 197 + \"'\", 2))[-24:]",
           "re.compile('a', 4)", "re.compile('a', 256 | 32)", "re.compile('a', 2.5)", "re.compile('a', None)",
           "re.compile('a', -1)", "re.compile('a', -2)", "re.compile('a', -5)", "re.compile('a', 2 ** 31)",
           "re.compile('a', 2 ** 31 - 1)", "re.compile('a', 2 ** 32)", "re.compile('a', 2 ** 70)",
           "re.compile('a', -(2 ** 70))", "re.compile('a', 2 ** 63)", "repr(re.compile('a', -(2 ** 31)))",
           "re.compile('a', -(2 ** 31)).findall('aA')", "re.findall('a', 'aA', 2 ** 40 + 2)",
           "re.compile('a', 2 ** 40 + 4)", "re.compile('a', 2 ** 40 + 256 + 32)", "re.compile('a', -(2 ** 40) - 1)",
           "re.compile('a', 'x')", "re.compile('a', [2])", "repr(re.compile(re.compile('a'), 0))",
           "re.compile(re.compile('a'), 2)", "re.compile(re.compile('a', 2), re.I)",
           "re.compile('A', 2).search('a') is not None", "re.compile('^a', 8).findall('b\\na\\na')",
           "re.compile('a.b', 16).findall('a\\nb')", "re.compile('a', 2).sub('x', 'aAa')",
           "re.compile('a', re.I).split('xAyaz')", "re.compile('A', 2 | 8 | 16).fullmatch('a') is not None"]),
    ("re", "findall"): ["re.findall('a', 'aA', 2)", "re.findall('a', 'aA', re.I)", "re.findall('^a', 'b\\na', 8)",
                        "re.findall('a.b', 'a\\nb', 16)", "re.findall('a', 'aA', 32)", "re.findall('a', 'aA', 1)",
                        "re.findall('a', 'aA', True)", "re.findall('a', 'aA', 2 | 8 | 16)",
                        "re.findall(re.compile('a'), 'aA', 2)", "re.findall(re.compile('a'), 'aA', 0)",
                        "re.findall('a', 'aA', 4)", "re.findall('a', 'aA', 2.5)", "re.findall('a', 'aA', flags=2)",
                        "re.findall('a$', 'a\\nba\\n')", "re.findall('a$', 'a\\nba\\n', re.M)",
                        "re.findall(r'^a|b$', 'a\\nb\\n')", "re.findall(r'\\Aa|b\\Z', 'a\\nb', re.M)",
                        "re.findall(r'\\d+$', '12\\n34\\n')", "re.compile('a$').findall('a\\n')"],
    ("re", "search"): ["re.search('A', 'xa', 2) is not None", "re.search('A', 'xa', 0) is not None",
                       "re.search('^a', 'b\\na', re.M) is not None", "re.search(re.compile('a'), 'a', 8)",
                       # RCA R3: `$`, `\\A`, `\\Z` are CPython's anchors, read outside a class and an escape
                       "re.search('a$', 'a\\n').span()", "re.search('a$', 'a\\n\\n')", "re.search('a$', 'a\\nb')",
                       "re.search('a$', 'b\\na\\n', re.M).span()", "re.search('$', 'a\\n').span()",
                       "re.search(r'\\Aab', 'ab').span()", "re.search(r'\\Aab', 'xab')", "re.search(r'\\Ab', 'a\\nb', re.M)",
                       "re.search(r'ab\\Z', 'ab').span()", "re.search(r'ab\\Z', 'ab\\n')", "re.search(r'a\\Z', 'a\\nb', re.M)",
                       "re.search(r'a\\$', 'a$').span()", "re.search(r'a\\$', 'a')", "re.search('[$]', 'a$').span()",
                       "re.search('[$]', 'a')", "re.search('[]a]', ']').span()", "re.search('[^]a]', 'a]b').span()",
                       "re.search(r'a\\\\$', 'a\\\\').span()", "re.search(r'[\\]$]$', ']\\n').span()",
                       "re.search('[a$]+$', 'a$a\\n').group()", "re.search(r'$\\n', 'a\\n').span()",
                       "re.search(r'(?P<x>a)(?P=x)$', 'aa\\n').groupdict()", "re.search(r'\\(?P<', '(P<').span()",
                       "re.search(r'\\\\A', 'x\\\\A').span()", "re.search(r'[\\\\A]+', 'A\\\\').span()"],
    ("re", "match"): ["re.match('A', 'ab', 2) is not None", "re.match('a.b', 'a\\nb', 16) is not None",
                      "re.match('A', 'ab', flags=re.I) is not None",
                      # RCA R2: ONE attempt of the whole pattern at position 0 (an alternation, a second line)
                      "re.match('a|b', 'xb')", "re.match('a|b', 'b').group()", "re.match('b|a', 'ab').group()",
                      "re.match('a|b', 'xa')", "re.match('a', 'b\\na', re.M)", "re.match('^a', 'b\\na', 8)",
                      "re.match('a', 'ba')", "re.match('', 'x').span()", "re.match('(a)|(b)', 'b').groups()",
                      "re.match('(?P<x>a)|b', 'a').groupdict()", "re.match('a|b', 'ba').span()",
                      "re.compile('a|b').match('xb')", "re.compile('a|b').match('bx').group()",
                      "re.compile('b', re.M).match('a\\nb')"],
    ("re", "fullmatch"): ["re.fullmatch('A', 'a', re.I) is not None", "re.fullmatch('a.', 'a\\n', re.S) is not None",
                          "re.fullmatch('a|ab', 'ab').group()", "re.fullmatch('a|bc', 'abc')",
                          "re.fullmatch('ab|a', 'a').group()", "re.fullmatch('a', 'ba')", "re.fullmatch('a', 'ab')",
                          "re.fullmatch('a', 'a\\nb', re.M)", "re.fullmatch('a', 'b\\na', re.M)",
                          "re.fullmatch('a|b', 'b').span()", "re.fullmatch('(a)|(bc)', 'bc').groups()",
                          "re.fullmatch('', '').span()", "re.fullmatch('', 'a')", "re.fullmatch('a*', 'aaa').group()",
                          "re.compile('a|bc').fullmatch('abc')", "re.compile('a|bc').fullmatch('bc').group()"],
    ("re", "finditer"): ["[m.group() for m in re.finditer('a', 'aAa', 2)]"],
    ("re", "split"): ["re.split('a', 'xAyaz', 0, 2)", "re.split('a', 'xAyaz', 1, re.I)", "re.split('a', 'xAyaz', flags=2)",
                      # RCA R4: CPython's pattern_split (an empty match splits; every group is appended, None when
                      # it took no part; the whole string is searched, never a slice of it)
                      "re.split('x*', 'axb')", "re.split('$', 'a\\nb')", "re.split('', 'ab')", "re.split('(x)*', 'axb')",
                      "re.split('(a)|b', 'xaybz')", "re.split('(a)|(b)', 'xaybz', 1)", "re.split('a', 'xaya', 1)",
                      "re.split('^a', 'aab', 5)", "re.split('a', 'bab', -1)", "re.split(r'\\b', 'a b', 2)",
                      "re.split(r'(?<=a)b', 'abab', 1)", "re.split('a', 'a')", "re.split('a', '')", "re.split('a', 'b')",
                      "re.split('(,)', 'a,b,c', 2)", "re.split(r'\\s+', ' a  b ')", "re.split('a', 'aaa', 2)",
                      "re.compile('(x)|y').split('axbyc')", "re.compile('x*').split('axb', 2)",
                      "re.split('x*', 'axb', maxsplit=1)", "re.split('(?P<k>,)|;', 'a,b;c')"],
    ("re", "sub"): ["re.sub('a', 'b', 'aA', 0, 2)", "re.sub('a', 'b', 'aA', flags=re.I)", "re.sub('^a', 'b', 'a\\na', 0, 8)",
                    "re.sub(re.compile('a'), 'b', 'aA', 0, 2)",
                    "re.sub('$', '!', 'a\\n')", "re.sub('$', '!', 'a')", "re.sub('x$', 'y', 'x\\nx\\n', flags=re.M)",
                    "re.sub(r'\\Aa', 'b', 'a\\na', 0, re.M)", "re.sub(r'a\\Z', 'b', 'a\\na\\n')"],
    ("re", "subn"): ["re.subn('a', 'b', 'aA', 0, 2)", "re.subn('a', 'b', 'aA', flags=re.I)"],
    ("math", "gcd"): [f"math.gcd({a})" for a in (
        "", "0", "-4", "12, 18", "12, 18, 24", "2, 2, 1", "0, 0", "0, 0, 0", "True, 6", "2 ** 70, 2 ** 65 * 3",
        "2 ** 70, 6, 4", "-2 ** 70", "2.5, 1", "'a'", "4, None", "6, 4.0", "1, 'a'", "7, 0, 21", "LINC_IX(12), 18",
        "-(2 ** 70), 6", "6, -(2 ** 70)", "-(2 ** 70), -(2 ** 65)", "0, 2 ** 70", "2 ** 70, 0")],
    ("math", "lcm"): [f"math.lcm({a})" for a in (
        "", "0", "-4", "4, 6", "4, 6, 10", "1, 1, 2", "0, 5", "5, 0, 3", "0, 'a'", "True, 6", "2 ** 60, 3",
        "2 ** 70, 6, 4", "-3, -5", "2.5, 1", "'a'", "4, None", "LINC_IX(4), 6", "-4, 6", "4, -6", "-4, 6, -10",
        "-(2 ** 70), 6", "6, -(2 ** 70)")],
    ("math", "hypot"): [f"math.hypot({a})" for a in (
        "", "-3", "3, 4", "1, 2.5", "2.5, 1", "0.1, 0.2, 0.3", "1e308, 1e308", "1e-320, 1e-320", "5e-324, 5e-324",
        "float('inf'), float('nan')", "float('nan'), float('-inf')", "float('nan'), 1", "1e-200, 1", "True, 2",
        "2 ** 70, 1", "3, 4, 12", "-0.0", "0.0, -0.0", "1e154, 1e154", "1.1, 2.2, 3.3, 4.4", "1e-310, 3e-310, 2e-310",
        "0.3, 0.4", "1e300, 1e-300", "3e-320", "'a'", "1, None", "2 ** 2000, 1", "1e-308, 1.5e-308",
        "2e-308, 2e-308", "6e-309, 7e-309", "1e-308, 1e-320")]
        + [f"math.hypot({a}, {b})" for a in ("0.75", "1.5", "7.3", "1e-5") for b in ("0.6", "2.25", "9.1", "123456.789")],
    ("math", "atanh"): ["math.copysign(1.0, math.atanh(float('nan')))", "math.copysign(1.0, math.atanh(-float('nan')))",
                        "math.atanh(0.5)", "math.atanh(-0.5)", "math.copysign(1.0, math.atanh(-0.0))", "math.atanh(0)",
                        "math.atanh(True) if False else math.atanh(0.999)"],
    ("operator", "pos"): [f"operator.pos({a})" for a in (
        "True", "False", "5", "-5", "2 ** 70", "2.5", "-0.0", "float('nan')", "'a'", "None", "[1]", "LincPos()", "1j")]
        + ["type(operator.pos(True)).__name__", "math.copysign(1.0, operator.pos(-0.0))"],
    ("itertools", "count"): [f"linc_take(itertools.count({a}))" for a in (
        "", "5", "True", "False", "-0.0", "0, 2.5", "2.5, True", "5, -2", "2 ** 62, 2 ** 62", "1, 1.0", "1.0", "0, 0",
        "'a'", "1, 'a'", "None", "2.5, 2.5", "10 ** 20", "0, True", "0, False", "2 ** 53, 1", "-(2 ** 53), -1",
        "start=3", "step=2", "3, step=-1", "start=2.5, step=2", "1j", "0, 1j", "LincPos()")]
        + ["len(linc_take(itertools.count(LINC_IX(3)), 1))", "len(linc_take(itertools.count(0, LINC_IX(3)), 1))",
           "linc_take(itertools.count(LincInt(5)))", "linc_take(itertools.count(LincInt(5), LincInt(1)))"]
        + ["[type(x).__name__ for x in linc_take(itertools.count(True, True))]",
           "[type(x).__name__ for x in linc_take(itertools.count(0, 2.5))]",
           "[type(x).__name__ for x in linc_take(itertools.count(2.0))]"],
    ("heapq", "merge"): [f"list(heapq.merge({a}))" for a in (
        "", "[]", "[], []", "[3, 1, 2]", "[1, 4, 7], [2, 5, 8], [0, 9]", "[3, 1], [2, 0], [5]", "[], [1]",
        "[1, 2], [1, 2], [1]", "'bd', 'ac'", "[5, 3, 1], [4, 2], reverse=True", "[1, 3, 5], [4, 2], reverse=True",
        "[1, 2], [1, 2], [1], reverse=True", "['bb', 'a'], ['ccc', 'dd'], key=len",
        "[(1, 'a'), (2, 'b')], [(1, 'c'), (2, 'd')], key=lambda t: t[0]",
        "['a', 'bb'], ['c', 'dd'], key=len, reverse=True", "[3, 2, 1], [3, 2, 1], key=lambda x: -x",
        "iter([1, 5]), iter([2, 3])", "(1, 3), [2], (0, 4)", "[1, 2], [1.0, 2.0]", "[2, 1], [1, 2], [0, 3], [5, 4]",
        "[1, 'a']", "[1], ['a']", "[1, 2], key=None", "[1, 2], reverse=0", "[2, 1], [3], reverse=1",
        "[9, 5], [8, 4], [7, 3], [6, 2], reverse=True", "[9, 1], [8, 2], [7, 3], [6, 4], [5, 5], reverse=True",
        "[1, 9], [2, 8], [3, 7], [4, 6], [5, 5]", "[5, 1], [5, 2], [5, 3], reverse=True",
        "[1, 3], [2, 4], reverse=0", "[1, 3], [2, 4], reverse=False", "[1, 3], [2, 4], reverse=None",
        "[3, 1], [4, 2], reverse='x'", "[3, 1], [4, 2], reverse=[0]")]
        + ["linc_take(heapq.merge(itertools.count(0, 2), itertools.count(1, 2)))"],
    ("functools", "lru_cache"): [
        "functools.lru_cache(linc_sq)(3)", "functools.lru_cache(maxsize=2)(linc_sq)(4)",
        "functools.lru_cache(None)(linc_sq)(5)", "linc_lru()", ("repr(functools.lru_cache(linc_sq))", "repr"),
        ("functools.lru_cache(linc_sq).__name__", "name"), ("type(functools.lru_cache(linc_sq)).__name__", "type"),
        ("type(functools.lru_cache(maxsize=2)(linc_sq)).__name__", "type"), "callable(functools.lru_cache(linc_sq))",
        "functools.lru_cache(linc_sq).__wrapped__ is linc_sq", "functools.lru_cache(1.5)", "functools.lru_cache('a')",
        "functools.lru_cache(maxsize=-1)(linc_sq)(3)", "functools.lru_cache(maxsize=0)(linc_sq)(3)",
        "functools.lru_cache(True)(linc_sq)(3)", "functools.lru_cache(2 ** 70)(linc_sq)(3)"],
    ("functools", "cache"): ["functools.cache(linc_sq)(3)", ("repr(functools.cache(linc_sq))", "repr"),
                             ("type(functools.cache(linc_sq)).__name__", "type"),
                             ("functools.cache(linc_sq).__name__", "name"),
                             "functools.cache(linc_sq).__wrapped__ is linc_sq"],
    ("functools", "partial"): [
        "functools.partial(linc_add, 1)(2)", "functools.partial(linc_add, 1, 2)()", "functools.partial(linc_add, b=5)(1)",
        "functools.partial(linc_add, 1, b=5)()", "functools.partial(linc_add, 1)(b=7)",
        ("repr(functools.partial(linc_add, 1))", "repr"), ("functools.partial(linc_add, 1).__name__", "name"),
        ("type(functools.partial(linc_add, 1)).__name__", "type"), "callable(functools.partial(linc_add))",
        "functools.partial(functools.partial(linc_add, 1), 2)()", "functools.partial(5)"],
    ("functools", "cmp_to_key"): [
        "sorted([3, 1, 2], key=functools.cmp_to_key(lambda a, b: a - b))",
        "sorted([3, 1, 2], key=functools.cmp_to_key(lambda a, b: b - a))",
        "sorted(['b', 'aa', 'c'], key=functools.cmp_to_key(lambda a, b: len(a) - len(b)))",
        ("repr(functools.cmp_to_key(linc_add))", "repr"), ("type(functools.cmp_to_key(linc_add)).__name__", "type"),
        "callable(functools.cmp_to_key(linc_add))"],
    ("functools", "wraps"): ["linc_wrapped().__wrapped__ is linc_sq", "linc_wrapped()(3)",
                             ("repr(functools.wraps(linc_sq))", "repr"),
                             ("type(functools.wraps(linc_sq)).__name__", "type"), "callable(functools.wraps(linc_sq))"],
    ("operator", "itemgetter"): [
        "operator.itemgetter(1)([5, 6, 7])", "operator.itemgetter(0, 2)([5, 6, 7])", "operator.itemgetter('a')({'a': 1})",
        "operator.itemgetter(-1)('abc')", "sorted([(2, 'a'), (1, 'b')], key=operator.itemgetter(0))",
        "operator.itemgetter(5)([1])", ("repr(operator.itemgetter(0))", "repr"),
        ("operator.itemgetter(0).__name__", "name"), ("type(operator.itemgetter(0)).__name__", "type"),
        ("type(operator.itemgetter(0, 1)).__name__", "type"), ("repr(operator.itemgetter(0, 1))", "repr"),
        "callable(operator.itemgetter(0))", "operator.itemgetter(slice(1, 3))([5, 6, 7, 8])"],
    ("operator", "attrgetter"): [
        "operator.attrgetter('a')(LincCallC())", "operator.attrgetter('a', 'a')(LincCallC())",
        "operator.attrgetter('real')(5)", "operator.attrgetter('zz')(LincCallC())",
        ("repr(operator.attrgetter('a'))", "repr"), ("type(operator.attrgetter('a')).__name__", "type"),
        ("type(operator.attrgetter('a', 'a')).__name__", "type"), "callable(operator.attrgetter('a'))"],
    ("types", "coroutine"): ["type(types.coroutine(int)).__name__", "types.coroutine(int)('5')",
                             "types.coroutine(linc_sq)(3)", "types.coroutine(linc_sq) is linc_sq",
                             "types.coroutine(LincCallC) is LincCallC", "type(types.coroutine(LincCallC)).__name__",
                             "types.coroutine(5)", "types.coroutine(linc_gen) is linc_gen",
                             "list(types.coroutine(linc_gen)())", "types.coroutine(linc_async) is linc_async",
                             "types.coroutine(linc_tagged).linc_tag", "types.coroutine(linc_tagged)(2)",
                             "types.coroutine(linc_genret)()"],
    ("cmath", "log"): [f"cmath.log({a})" for a in (
        "8, 2", "8, 2j", "-8, -2", "8, 0", "8, 1", "0, 2", "8, float('inf')", "float('inf'), 2", "8, float('nan')",
        "complex(float('inf'), 1), 1j", "1j, complex(0, float('inf'))", "2, complex(float('nan'), 1)", "8, 0.5",
        "(3+4j), (1+2j)", "(3+4j), (2+1j)", "1, 2", "8, True", "8, 'a'", "complex(float('inf'), float('inf')), 2")],
    ("cmath", "polar"): [f"cmath.polar({a})" for a in (
        "complex(float('nan'), 1)", "complex(1, float('nan'))", "complex(float('inf'), float('nan'))",
        "complex(float('nan'), float('-inf'))", "complex(1e308, 1e308)", "(3+4j)", "0j", "-1")],
    ("cmath", "isclose"): [f"cmath.isclose({a})" for a in (
        "1, 1 + 1e-10", "1, 2", "1, 2, rel_tol=-1", "1, 2, abs_tol=-1", "complex(float('inf'), 0), complex(float('inf'), 0)",
        "1j, 1.0000000001j, abs_tol=0.1", "float('inf'), 1", "complex(float('nan'), 0), complex(float('nan'), 0)",
        "1, 1.1, rel_tol=0.2", "1, 1.1, abs_tol=0.2", "(1+1j), (1+1.0000000001j)", "0, 1e-12, abs_tol=1e-9")],
    ("collections", "ChainMap"): [
        "'a' in collections.ChainMap({'a': 1})", "'z' in collections.ChainMap({'a': 1}, {'z': 2})",
        "0 in collections.ChainMap([5])", "5 in collections.ChainMap([5])", "'a' in collections.ChainMap(0)",
        "bool(collections.ChainMap({}))", "bool(collections.ChainMap([], {'a': 1}))", "bool(collections.ChainMap())",
        "bool(collections.ChainMap(0))", "collections.ChainMap([5])[0]", "collections.ChainMap({'a': 1}, {'b': 2})['b']",
        "collections.ChainMap({'a': 1})['zz']", "collections.ChainMap(0)['a']", "collections.ChainMap([5])['a']",
        "collections.ChainMap({'a': 1}).get('z', 9)", "collections.ChainMap({'a': 1}).get('a', 9)",
        "collections.ChainMap([5]).get(0)", "collections.ChainMap([5]).get(7)", "len(collections.ChainMap([1, 1, 2]))",
        "len(collections.ChainMap({'a': 1}, {'a': 2, 'b': 3}))", "len(collections.ChainMap(0))",
        "list(collections.ChainMap({'a': 1}, {'b': 2}).__iter__())", "list(iter(collections.ChainMap({'a': 1}, {'b': 2, 'a': 3})))",
        "type(iter(collections.ChainMap({'a': 1}))).__name__", "collections.ChainMap(0).__iter__()",
        "repr(collections.ChainMap({'a': 1}, [2]))", "list(collections.ChainMap('ab', 'bc'))",
        "collections.ChainMap({'a': 1}, {'a': 2}).maps[1]['a']",
        "collections.ChainMap(collections.ChainMap({'a': 1}), {'b': 2})['b']",
        "collections.ChainMap(collections.ChainMap({'a': 1}), {'b': 2})['zz']",
        "collections.ChainMap(collections.ChainMap({'a': 1}), {'b': 2}).get('b')"],
}
# lincint T1 (`type` as an object): one metatype, "is a type", and the callability of every type object
INT_PORTS_B = {
    "type": ["type(int) is type", "type(type) is type", "type(type(int)) is type", "type(LincCallC) is type",
             "type(None) is type(None)", "type(linc_sq) is type(linc_add)", "type(type(None)) is type",
             "type(type(linc_sq)) is type", "type(len) is type(abs)", "type(type(len)) is type", "{type(int): 1}[type]",
             "type(int) == type", "type(int) != type", "hash(type(int)) == hash(type)", "type(int).__name__",
             "type(None).__name__", "type(type(None)).__name__", "repr(type(int))", "repr(type(None))",
             "repr(type(linc_sq))", "repr(type(type(None)))", "type(int)('X', (), {}).__name__", "type(ValueError) is type",
             "type(type(ValueError('x'))) is type", "type(type({}.keys())) is type", "type(type(math)) is type",
             "type(None)()", "type(linc_sq)()", "type(None)(1)"],
    "isinstance": ["isinstance(type(None), type)", "isinstance(LincCallC, type)", "isinstance(int, type)",
                   "isinstance(5, type)", "isinstance(type, type)", "isinstance(linc_sq, type)",
                   "isinstance(type(linc_sq), type)", "isinstance(len, type)", "isinstance(type(len), type)",
                   "isinstance(LincCallC(), type)", "isinstance(None, type)", "isinstance('a', type)",
                   "isinstance([int], type)", "isinstance(int, (str, type))", "isinstance(5, (str, type))",
                   "isinstance(LincCallC, type(LincCallC))", "isinstance(int, type(int))", "isinstance(5, type(int))",
                   "isinstance(ValueError, type)", "isinstance(ValueError('x'), type)", "isinstance(math.sqrt, type)",
                   "isinstance(math, type)", "isinstance(type(math), type)", "isinstance({}.keys(), type)",
                   "isinstance(type({}.keys()), type)", "isinstance(LincPos, type)", "isinstance(object, type)",
                   "isinstance(object(), type)", "isinstance(bool, type)", "isinstance(True, type)",
                   "isinstance(lambda: 1, type)", "isinstance(type(lambda: 1), type)", "isinstance(list[int], type)",
                   "isinstance(range(3), range)", "isinstance([1], range)",
                   "isinstance({}, dict)", "isinstance(LincCallC(), dict)", "isinstance(bytearray(b'a'), bytearray)",
                   "isinstance(b'a', bytearray)", "isinstance(None, type(None))", "isinstance(0, type(None))",
                   "isinstance(..., type(...))", "isinstance(5, object)", "isinstance(iter([1]), type(iter([1])))",
                   "isinstance([1], type(iter([1])))", "isinstance(map(str, [1]), map)", "isinstance([1], map)",
                   "isinstance(LincCallC(), LincCallC)", "isinstance(LincSub(), LincCallC)", "isinstance(5, LincCallC)",
                   "isinstance(None, LincCallC)", "isinstance(5, (str, (float, int)))", "isinstance(5, (str, (float, list)))",
                   "isinstance({}.keys(), type({}.keys()))", "isinstance([1], type({}.keys()))",
                   "isinstance(ValueError('x'), Exception)", "isinstance(ValueError('x'), KeyError)",
                   "isinstance(linc_host_error(), TypeError)", "isinstance(linc_host_error(), ValueError)"],
    "callable": ["callable(type(None))", "callable(type(linc_sq))", "callable(type(int))", "callable(type(len))",
                 "callable(type({}.keys()))", "callable(type(math))", "callable(type(x for x in []))", "callable(None)",
                 "callable(LincCallC())", "callable(type)", "callable(type(type))", "callable(type(ValueError('x')))",
                 "callable(LincCallable())", "callable(LincCallAttr())", "callable(5)", "callable('a')", "callable(len)"],
}
INT_PORT_HELPERS = CALL_HELPERS + """
def linc_take(it, n=6):
    out = []
    for x in it:
        out.append(x)
        if len(out) == n:
            break
    return out
def linc_sq(x):
    return x * x
def linc_add(a, b=10):
    return a + b
class LincPos:
    def __pos__(self):
        return 'pos'
class LINC_IX:
    def __init__(self, v):
        self.v = v
    def __index__(self):
        return self.v
def linc_lru():
    calls = []
    def f(x):
        calls.append(x)
        return x + 1
    g = functools.lru_cache(maxsize=2)(f)
    out = [g(1), g(1), g(2), g(3), g(1)]
    i = g.cache_info()
    g.cache_clear()
    return (out, calls, i.hits, i.misses, i.maxsize, i.currsize, g.cache_info().currsize)
def linc_wrapped():
    @functools.wraps(linc_sq)
    def w(x):
        return linc_sq(x) + 1
    return w
class LincInt(int):
    pass
class LincSub(LincCallC):
    pass
class LincCallable:
    def __call__(self):
        return 1
class LincCallAttr:
    def __init__(self):
        self.__call__ = lambda: 1
def linc_gen():
    yield 1
    yield 2
def linc_genret():
    return linc_gen()
async def linc_async():
    return 1
def linc_tagged(x):
    return x + 1
linc_tagged.linc_tag = 'tag'
def linc_host_error():
    try:
        None()
    except TypeError as e:
        return e
"""


def int_port_cases():
    setup = "import re, math, cmath, collections, operator, itertools, heapq, functools, types\n" + INT_PORT_HELPERS
    for (m, n), exprs in INT_PORTS.items():
        if n not in TABLE["A"].get(m, ()) or not OWNERS.search("A." + m):
            continue  # (an evicted entry owes no cell: every read of it is the compile refusal)
        for i, e in enumerate(exprs):
            pins = None
            if isinstance(e, tuple):
                # an observation of the factory's RESULT that is refused by design (RCA M2): pinned to the refusal
                # with the entry's key and that observation's domain, so a result that answers instead is RED
                e, dom = e
                msg = refusal("A", m, n, dom)
                if msg not in _PIN_CACHE:
                    _PIN_CACHE[msg] = {"reason": f"an observation of the factory's result object, refused: {msg.split(': ')[0]}",
                                       "obs": dict(J.observe_call(lambda: ("<refused>", msg), refs=[]))}
                pins = {l: _PIN_CACHE[msg] for l in BOTH}
            yield diffkit.case(cid("A", m, n, f"PX.{i}"), f"linc_call(lambda: {e})", setup=setup, lanes=BOTH,
                               group=f"PX.{m}.{n}", pins=pins, label=f"A {m}.{n} port cell {i}: {e[:60]}")
    if OWNERS.search("B.builtins"):
        for n, exprs in INT_PORTS_B.items():
            if n not in TABLE["B"] or not ENTRIES.search(n):
                continue
            for i, e in enumerate(exprs):
                yield diffkit.case(cid("B", "builtins", n, f"PX.{i}"), f"linc_call(lambda: {e})", setup=setup, lanes=BOTH,
                                   group=f"PX.builtins.{n}", label=f"B {n} port cell {i}: {e[:60]}")

def cases():
    """Every cell of the selected shards. `LINC_ONLY_IDS=<json list of ids>` keeps only those ids: the mutant and
    coverage runs need a baseline with no red row (DIFFKIT refuses one), so they run the committed list of the
    cells that are CPython's answer or their pinned refusal (`tests/linc/mutant_rows.json`, written by
    `tests/linc/verdicts.py --green-ids`)."""
    only = os.environ.get("LINC_ONLY_IDS")
    keep = set(json.loads(Path(only).read_text(encoding="utf-8"))) if only else None
    for c in _all_cases():
        if keep is None or c.id in keep:
            yield c


def _all_cases():
    if "ports" in CELLS:
        yield from port_cases()
        yield from int_port_cases()
    if "hostcall" in CELLS:
        yield from hostcall_cases()
    if CELLS & {"dyn", "static"}:
        for m in sorted(NAMES["modules"]):
            if m in TABLE["M"] and OWNERS.search("A." + m):
                yield from module_cases(m)
        if "dyn" in CELLS:
            for o in sorted(NAMES["owners"]):
                if OWNERS.search("T." + o):
                    yield from (view_inline(o, c) for c in owner_cases(o)) if o in DICT_VIEW_OWNERS \
                        else owner_cases(o)
        if "dyn" in CELLS:
            yield from geninstance_cases()
            yield from crossmodule_cases()
        if OWNERS.search("B.builtins"):
            yield from builtin_cases()
        if OWNERS.search("M.-"):
            yield from module_axis_cases()
        if "static" in CELLS:
            yield from unbuildable_cases()
        yield from dunder_cases()
        yield from type_static_cases()
        yield from base_cases()
        yield from builtin_base_cases()
    if "call" in CELLS:
        yield from call_cases()
    if "obj" in CELLS:
        yield from obj_cases()
