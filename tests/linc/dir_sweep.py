"""`dir()`: the generated sweep against CPython 3.14.7 (Python/bltinmodule.c::builtin_dir, Objects/object.c::PyObject_Dir,
Objects/typeobject.c::type_dir / object.__dir__).

Run by the `linc-binding` gate (`tests/linc/controls.py` calls `gate()`): the sweep on the shipped binary must be GREEN,
then each paired control (`controls()`) must turn it RED. A module, not an entry point.

A cell is (class base) x (class body) x (subject: the class, an instance, a subclass), plus a catalogue of builtin
values. Every cell is one program run by the shipped binary (`pyths run`) and by the oracle. Verdicts: EQUAL (the same
sorted list), REFUSED (a `LINC:` refusal: `dir()` refuses what the runtime cannot state exactly), SILENT (another list:
the failure this sweep exists to find). The gate: SILENT == 0 and at least one EQUAL cell per base.
The axes come from the decision's own inputs: the bases `__pyCompiledTypeDir` treats differently (none, a compiled
class, each builtin kind the runtime subclasses structurally, a box, the exception classes), the body forms whose names
land in a class `__dict__` (a data attribute, the method kinds, dunders the codegen renames, annotations and
`__slots__`, which refuse), and the instance `__dict__`.
"""
from __future__ import annotations

import itertools
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ORACLE = os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14").split()

BASES = {"none": "", "user": "Base", "list": "list", "dict": "dict", "set": "set", "frozenset": "frozenset",
         "bytes": "bytes", "bytearray": "bytearray", "tuple": "tuple", "int": "int", "str": "str", "float": "float",
         "exc": "Exception", "valueerror": "ValueError", "keyerror": "KeyError", "object": "object"}
BODIES = {
    "pass": "    pass\n",
    "attr": "    x = 1\n",
    "method": "    def f(self):\n        return 1\n",
    "static": "    @staticmethod\n    def s():\n        return 1\n",
    "classm": "    @classmethod\n    def c(cls):\n        return 1\n",
    "prop": "    @property\n    def p(self):\n        return 1\n",
    "str": "    def __str__(self):\n        return 's'\n",
    "repr": "    def __repr__(self):\n        return 'r'\n",
    "eq": "    def __eq__(self, o):\n        return True\n    __hash__ = None\n",
    "len": "    def __len__(self):\n        return 0\n",
    "iter": "    def __iter__(self):\n        return iter([])\n",
    "nested": "    class Inner:\n        pass\n",
    "init": "    def __init__(self, *a):\n        self.y = 2\n",
    "annot": "    z: int = 3\n",
    "slots": "    __slots__ = ('w',)\n",
    "dirover": "    def __dir__(self):\n        return ['b', 'a']\n",
}
SUBJECTS = {"cls": "C", "inst": "C()", "sub": "Sub", "subinst": "Sub()"}
VALUES = ["0", "1.5", "'a'", "b''", "bytearray()", "[]", "{}", "{'a': 1}", "dict(a=1)", "set()", "frozenset()", "(1,)",
          "range(3)", "None", "True", "1j", "len", "(lambda: 0)", "iter([])", "int", "str", "list", "dict", "type",
          "object", "Exception", "ValueError('m')", "KeyError", "slice(1)", "Ellipsis", "NotImplemented"]
PRELUDE = "class Base:\n    def b(self):\n        return 0\n"


# ---- `hasattr(x, "__dir__")` (Python/bltinmodule.c::builtin_hasattr -> PyObject_GetOptionalAttr) ---------------------
# The axes are the branches of `_PyObject_GenericGetAttrWithDict` / `slot_tp_getattr_hook` for a name whose only
# builtin definition is `object.__dir__`: what the class defines under that name (nothing; a function; a property that
# returns / raises AttributeError / raises another error; a non-data and a data descriptor, each returning or raising;
# a plain class attribute; a static / class method), an instance `__dict__` entry, a `__getattr__` hook (called only
# when the lookup fails), and where it is defined (the class or its base). `LOG` records every call: the count is part
# of the observation.
HAS_PRE = ("LOG = []\n"
           "class NonData:\n    def __init__(self, exc):\n        self.exc = exc\n"
           "    def __get__(self, o, t=None):\n        LOG.append('get')\n        if self.exc is not None:\n"
           "            raise self.exc('nd')\n        return 1\n"
           "class Data(NonData):\n    def __set__(self, o, v):\n        LOG.append('set')\n")
HAS_DEFS = {
    "none": "    pass\n",
    "method": "    def __dir__(self):\n        return ['m']\n",
    "prop_ret": "    @property\n    def __dir__(self):\n        LOG.append('p')\n        return 1\n",
    "prop_attrerr": "    @property\n    def __dir__(self):\n        LOG.append('p')\n        raise AttributeError('hidden')\n",
    "prop_valerr": "    @property\n    def __dir__(self):\n        LOG.append('p')\n        raise ValueError('boom')\n",
    "prop_keyerr": "    @property\n    def __dir__(self):\n        LOG.append('p')\n        raise KeyError('k')\n",
    "nondata_ret": "    __dir__ = NonData(None)\n",
    "nondata_attrerr": "    __dir__ = NonData(AttributeError)\n",
    "nondata_valerr": "    __dir__ = NonData(ValueError)\n",
    "data_ret": "    __dir__ = Data(None)\n",
    "data_attrerr": "    __dir__ = Data(AttributeError)\n",
    "data_valerr": "    __dir__ = Data(ValueError)\n",
    "attr_none": "    __dir__ = None\n",
    "attr_int": "    __dir__ = 5\n",
    "static": "    @staticmethod\n    def __dir__():\n        return []\n",
    "classm": "    @classmethod\n    def __dir__(cls):\n        return []\n",
    "getattr_only": "    def __getattr__(self, n):\n        LOG.append('ga:' + n)\n        raise AttributeError(n)\n",
    "getattr_ret": "    def __getattr__(self, n):\n        LOG.append('ga:' + n)\n        return 7\n",
    "prop_attrerr_getattr": ("    @property\n    def __dir__(self):\n        LOG.append('p')\n        raise AttributeError('hidden')\n"
                             "    def __getattr__(self, n):\n        LOG.append('ga:' + n)\n        return 7\n"),
    "prop_valerr_getattr": ("    @property\n    def __dir__(self):\n        LOG.append('p')\n        raise ValueError('boom')\n"
                            "    def __getattr__(self, n):\n        LOG.append('ga:' + n)\n        return 7\n"),
    "inst_attr": "    def __init__(self, *a):\n        setattr(self, '__dir__', 5)\n",
}
HAS_BASES = {"none": "", "user": "Base", "list": "list", "dict": "dict", "int": "int", "exc": "Exception"}
HAS_WHERE = {"own": ("C", "P"), "inherited": ("P", "C")}  # (the class that carries the definition, the other one)
HAS_SUBJECTS = {"inst": "C()", "cls": "C", "subinst": "Sub()", "sub": "Sub"}
# (`except Exception`: a refusal is not an Exception, it ends the program and the cell is REFUSED)
HAS_TAIL = ("def _h(f):\n    try:\n        return f()\n    except Exception as e:\n"
            "        return (type(e).__name__, str(e))\n")


def hasattr_cells():
    for (bn, base), (dn, body), (wn, _w), (sn, subj) in itertools.product(
            HAS_BASES.items(), HAS_DEFS.items(), HAS_WHERE.items(), HAS_SUBJECTS.items()):
        pbody, cbody = (body, "    pass\n") if wn == "inherited" else ("    pass\n", body)
        pre = HAS_PRE if "Data(" in body else "LOG = []\n"  # (the descriptor classes only where the cell uses them)
        src = (PRELUDE + pre + f"class P({base}):\n" + pbody + "class C(P):\n" + cbody
               + "class Sub(C):\n    q = 0\n" + HAS_TAIL
               + f"S = _h(lambda: {subj})\n"
               + "print([_h(lambda: hasattr(S, '__dir__')), _h(lambda: hasattr(S, '__dir__')), "
                 "_h(lambda: hasattr(S, 'absent')), LOG])\n")
        yield f"has.{bn}.{dn}.{wn}.{sn}", "hasattr", src


# ---- attribute NAMES vs item storage (Objects/object.c::PyObject_GenericSetAttr: the instance `__dict__`, never the
# items; Objects/typeobject.c::object___dir___impl: every `__dict__` key) ---------------------------------------------
# The axes: every receiver representation the runtime has (an ordinary instance; an instance of a subclass of each
# builtin the runtime subclasses; the exact builtin values, which have no `__dict__`) x the names that are item keys
# of SOME representation (array indices up to the array-index bound, canonical numeric strings) and their neighbours.
ATTR_RECV = {"plain": ("class C:\n    pass\n", "C()"),
             "list": ("class C(list):\n    pass\n", "C([1, 2, 3])"),
             "tuple": ("class C(tuple):\n    pass\n", "C((1, 2, 3))"),
             "dict": ("class C(dict):\n    pass\n", "C(a=1)"),
             "set": ("class C(set):\n    pass\n", "C([1])"),
             "frozenset": ("class C(frozenset):\n    pass\n", "C([1])"),
             "bytes": ("class C(bytes):\n    pass\n", "C(b'abc')"),
             "bytearray": ("class C(bytearray):\n    pass\n", "C(b'abc')"),
             "int": ("class C(int):\n    pass\n", "C(3)"),
             "str": ("class C(str):\n    pass\n", "C('abc')"),
             "float": ("class C(float):\n    pass\n", "C(1.5)"),
             "exc": ("class C(Exception):\n    pass\n", "C('m')"),
             "xlist": ("", "[1, 2, 3]"), "xtuple": ("", "(1, 2, 3)"), "xbytes": ("", "b'abc'"),
             "xbytearray": ("", "bytearray(b'abc')"), "xdict": ("", "{'a': 1}"), "xset": ("", "{1}"),
             "func": ("def C():\n    pass\n", "C")}
ATTR_NAMES = ["0", "1", "2", "3", "7", "123", "01", "-0", "-1", "1.5", "1e3", "NaN", "Infinity", "4294967294",
              "4294967295", "99999999999999999999", "length", "x", "", "\u00e9", "0x1",
              # the host's storage accessors, and names the TYPE defines (CPython: read-only where there is no __dict__)
              "size", "byteLength", "buffer", "__len__", "count", "__doc__"]


ATTR_TYPE_NAMES = ("__len__", "count", "__doc__")


def attrname_cells():
    for (rn, (pre, mk)), name in itertools.product(ATTR_RECV.items(), ATTR_NAMES):
        # a name the TYPE defines: generated for the exact builtin values (read-only vs no `__dict__`); on a subclass
        # instance it is the instance-shadows-method question, another mechanism (listed as backlog, not generated)
        if name in ATTR_TYPE_NAMES and not rn.startswith("x"):
            continue
        n = repr(name)
        # (the items / the value of the receiver, never an address)
        show = "def SHOW(r):\n    return repr(r)\n" if rn not in ("plain", "func") else "def SHOW(r):\n    return 'obj'\n"
        src = (pre + HAS_TAIL + show + f"r = {mk}\nout = []\n"
               f"out.append(_h(lambda: hasattr(r, {n})))\n"
               f"out.append(_h(lambda: setattr(r, {n}, 'V')))\n"
               "out.append(_h(lambda: SHOW(r)))\n"
               "out.append(_h(lambda: len(r)) if hasattr(r, '__len__') else None)\n"
               f"out.append(_h(lambda: {n} in dir(r)))\n"
               f"out.append(_h(lambda: getattr(r, {n}) == 'V'))\n"
               f"out.append(_h(lambda: hasattr(r, {n})))\n"
               f"out.append(_h(lambda: delattr(r, {n})))\n"
               f"out.append(_h(lambda: hasattr(r, {n})))\n"
               f"out.append(_h(lambda: {n} in dir(r)))\n"
               f"out.append(_h(lambda: delattr(r, {n})))\n"
               "out.append(_h(lambda: SHOW(r)))\n"
               "print(ascii(out))\n")
        yield f"attr.{rn}.{ATTR_NAMES.index(name)}", "attrname", src


def cells():
    for (bn, base), (kn, body), (sn, subj) in itertools.product(BASES.items(), BODIES.items(), SUBJECTS.items()):
        src = (PRELUDE + f"class C({base}):\n" + body + "class Sub(C):\n    q = 0\n"
               + f"print(dir({subj}))\n")
        yield f"{bn}.{kn}.{sn}", bn, src
    for i, v in enumerate(VALUES):
        yield f"value.{i}", "value", f"print(dir({v}))\n"
    yield from hasattr_cells()
    yield from attrname_cells()


def run(cmd, src, td, name):
    p = Path(td) / f"{name}.py"
    p.write_text(src, encoding="utf-8")
    try:
        from view_escape import run_tree
        r = run_tree(cmd + [str(p)], 60, cwd=td)
    except subprocess.TimeoutExpired:
        return "HANG", ""
    return ("OK" if r.returncode == 0 else "ERR"), r.stdout + "\n" + r.stderr


def refusal_key(text: str) -> str:
    """The key of the refusal a run ended with: the MESSAGE's key (a stack trace also quotes the source line that
    throws, with its template text), a compile error's, else the first `LINC:` key of the text."""
    import re
    for pat in (r"PythscribeRefused: (LINC:\S+?): ", r"error: (LINC:\S+?): ", r"(LINC:[A-Z]:[^\s:`$]+)"):
        m = re.search(pat, text)
        if m:
            return m.group(1)
    return ""


def classify(cid, base, src, binary, td):
    """(cell id, base, verdict, why, what CPython printed, what the head printed or its refusal key)."""
    name = cid.replace(".", "_")
    cs, co = run(ORACLE, src, td, "c_" + name)
    c1 = co.split("\n")[0]
    if cs != "OK":
        return cid, base, "CPYTHON-RAISES", "", "", ""  # (an instance a base cannot build without arguments: no cell)
    hs, ho = run([binary, "run"], src, td, "h_" + name)
    h1 = ho.split("\n")[0]
    if hs == "OK" and h1 == c1:
        return cid, base, "EQUAL", "", c1, h1
    if hs == "ERR" and ("LINC:" in ho):
        key = refusal_key(ho)
        return cid, base, "REFUSED", "", c1, key
    return cid, base, "SILENT" if hs == "OK" else "OTHER", ho.strip().split("\n")[0][:200], c1, h1[:300]


def sweep(binary: str, jobs: int = 4, family=None) -> dict:
    """`family`: only the cells of that family (a control re-runs the family its fault belongs to)."""
    todo = [c for c in cells() if family is None or FAMILY(c[1]) == family]
    with tempfile.TemporaryDirectory(prefix="dirsw-") as td, ThreadPoolExecutor(jobs) as ex:
        return {cid: {"base": b, "verdict": v, "why": w, "cpython": cpy, "head": head}
                for cid, b, v, w, cpy, head in ex.map(lambda c: classify(*c, binary, td), todo)}


def FAMILY(base: str) -> str:
    return base if base in ("hasattr", "attrname") else "dir"


PINS = REPO / "tests" / "linc" / "dir_sweep_pins.json"


def pinned() -> dict:
    """cell id -> pin id: the cells SILENT on main and here alike (each pin: mechanism, owner, remedy, release)."""
    import json
    return {c: p["id"] for p in json.loads(PINS.read_text(encoding="utf-8"))["pins"] for c in p["cells"]}


def verdict(res: dict) -> list[str]:
    pins = pinned()
    for cid, r in res.items():
        if cid in pins and r["verdict"] == "SILENT":
            r["verdict"] = "PINNED"
    bad = [f"{r['verdict']} {cid}: {r['why']}" for cid, r in sorted(res.items()) if r["verdict"] in ("SILENT", "OTHER")]
    # the ratchet: a pinned cell that is no longer silent must be unpinned (a pin never hides a fixed or a new state)
    bad += [f"XPASS {cid}: pinned ({pins[cid]}) but {r['verdict']}: unpin it" for cid, r in sorted(res.items())
            if cid in pins and r["verdict"] not in ("PINNED",)]
    bad += [f"STALE-PIN {cid}: not a cell of the sweep" for cid in sorted(pins)
            if res and cid not in res and FAMILY("hasattr") in {FAMILY(r["base"]) for r in res.values()}]
    for b in list(BASES) + ["value", "hasattr", "attrname"]:
        if not any(r["base"] == b and r["verdict"] == "EQUAL" for r in res.values()):
            bad.append(f"no EQUAL cell for base {b}")
    return bad


def summary(res: dict) -> str:
    from collections import Counter
    return ", ".join(f"{v}={n}" for v, n in sorted(Counter(r["verdict"] for r in res.values()).items()))


# the paired controls: each plants ONE fault in the runtime's dir() and the sweep must see it
FAULTS = [
    # hasattr answers before the lookup again (the linc4 pre-arm): the property cells go SILENT
    ("hasattr_dir_prearm_on", "if (!__pyDefinesName(obj, name)) return true;", "return true;", "hasattr"),
    # a property read through its CLASS runs its getter (the linc4 answer): CPython's type_getattro returns the property
    # itself (property_descr_get with no instance). Two authorities decide it and the fault is planted at BOTH (a list of
    # (anchor, replacement)): hasattr's class-entry rule and #621's property arm of the lookup. (sweep18b A62: the rule
    # alone dropped -- the former hasattr_class_entry_off -- is no fault: the lookup gives the same answer)
    ("class_property_getter_runs",
     [('if (o === "userclass" && !__pyClassEntryHasGet(obj, name)) return true;', ""),
      ("            return __pyPropertyOf(d);\n", "            return __pyFnCall(__pyExcHost(d.get), obj.prototype);\n")],
     None, "hasattr"),
    # the numeric filter back on every instance (the linc4 `dir()`): '123' vanishes
    # (anchors follow main's excm46h: host calls go through the trusted call primitive __pyFnCall)
    ("dir_numeric_filter_on", "if (!__pyFnCall(__pyExcHost(k.startsWith), k, \"__py\") && !__pyElemKey(x, k)) __pyFnCall(__pyExcHost(out.add), out, k);",
     "if (!__pyFnCall(__pyExcHost(k.startsWith), k, \"__py\") && !/^(0|[1-9][0-9]*)$/.test(k)) __pyFnCall(__pyExcHost(out.add), out, k);", "attrname"),
    # an attribute write lands in the items again
    ("setattr_elem_write_on", 'if (typeof obj === "object" && __pyElemKey(obj, name)) return __lincRefuse("B", "builtins", "setattr", "call");',
     "", "attrname"),
    # delattr of a value without a `__dict__` falls through to the host `delete` (returns None)
    ("delattr_nodict_off", 'if ((typeof obj !== "object" && typeof obj !== "function") || __pyNoInstanceDict(obj)) throw __pyNoDictAttrErr(obj, name);',
     "", "attrname"),
    # the read-only branch dropped (every name answers "no __dict__")
    ("nodict_readonly_off", "return names !== null && __pyFnCall(__pyExcHost(names.includes), names, name)", "return false", "attrname"),
    # the weakref descriptor rule dropped (added for every base, `set` / `tuple` / `int` / `bytes` included)
    ("dir_weakref_rule_off", 'if (!__PY_DIR_NO_WEAKREF.has(__pyClassBuiltinKind(B))) out.add("__weakref__");',
     'out.add("__weakref__");', "dir"),
    ("dir_instance_dict_off", 'if (!__pyFnCall(__pyExcHost(k.startsWith), k, "__py") && !__pyElemKey(x, k)) __pyFnCall(__pyExcHost(out.add), out, k);',
     'if (false) __pyFnCall(__pyExcHost(out.add), out, k);', "dir"),
]


def controls() -> int:
    rc = 0
    rt = REPO / "runtime" / "src" / "runtime.js"
    only = os.environ.get("DIRSW_CONTROL_ONLY")
    for fid, old, new, family in FAULTS:
        if only and fid not in only.split(","):
            continue
        orig = rt.read_bytes()
        env = dict(os.environ, CARGO_TARGET_DIR=str(REPO / "target" / "dir-sweep-controls"))
        try:
            text = orig.decode("utf-8")
            for o, n in (old if isinstance(old, list) else [(old, new)]):
                assert text.count(o) == 1, f"{fid}: anchor not unique"
                text = text.replace(o, n.rstrip("\n") + " /* FAULT " + fid + " */" + ("\n" if n.endswith("\n") else ""))
            rt.write_bytes(text.encode("utf-8"))
            subprocess.run(["cargo", "build", "--release", "-p", "pyths_cli"], cwd=REPO, env=env, check=True,
                           capture_output=True)
            res = sweep(str(Path(env["CARGO_TARGET_DIR"]) / "release" / "pyths"), family=family)
            verdict(res)  # (marks the pinned cells: a control is RED on a cell that is SILENT and not pinned)
        finally:
            rt.write_bytes(orig)
        silent = sum(1 for r in res.values() if r["verdict"] == "SILENT")
        print(f"[dir-sweep-control] {fid}: {'RED' if silent else 'NOT RED (control FAILED)'} ({silent} SILENT; {summary(res)})")
        rc |= 0 if silent else 1
    return rc


def gate(binary: str | None = None) -> int:
    binary = binary or str(REPO / "target" / "release" / "pyths")
    if not Path(binary).exists():
        print(f"[dir-sweep] RED: no binary at {binary}")
        return 1
    res = sweep(binary)
    bad = verdict(res)
    print(f"[dir-sweep] {len(res)} cells: {summary(res)}")
    for b in bad[:40]:
        print(f"[dir-sweep] RED {b}")
    print("[dir-sweep] " + ("RED" if bad else "GREEN: every dir() is CPython's list or a keyed refusal"))
    return (1 if bad else 0) + controls()
