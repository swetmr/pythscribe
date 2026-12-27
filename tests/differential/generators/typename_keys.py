"""A shared diffkit generator: the type-name authority vs Python attributes named like the runtime's metadata keys.

CPython names a type in its messages by `tp_name`, a C slot (`Objects/typeobject.c:type_new_set_name`); no attribute
of a class or an instance can change it. The JS runtime keeps its own type metadata on JS objects, so every key the
runtime READS is a place a Python attribute of the same name could occupy (REVIEW B1, "JS host names leak into Python
dispatch").

The case space is generated, never hand-listed:

  keys         every runtime-internal metadata key in the shipped runtime sources (`runtime/src/**/*.js`: the
               `__py<name>__` keys and `__tpname__`), plus every property the type-name path itself reads (the
               bodies of `runtime.js:__pyTypeName` and `runtime.js:pyType`), plus `__tpname__` (the key round 1 of
               #637 read; its mutant re-introduces the read), plus ONE control key no runtime code reads
               (`zz_probe_control`), which must equal CPython (it may never be pinned)
  placements   a class attribute and an instance attribute (set in `__init__`), each with a str and a bool value, and
               a class attribute of a `decimal.Decimal` SUBCLASS (named by its own name, as CPython's heap types
               are); plus a plain `Decimal` (the registered tp_name `decimal.Decimal`)
  observables  the messages that name a type (binary operator, len, attribute miss, subscript, iter, ordering, list
               index, unary operator) and `type(x).__name__`. (The call of a non-callable instance is not an axis:
               its message bypasses the authority on base and head alike, for every key and the control key;
               backlog in plans/decport2_evidence.md.)

One program per key and lane (`compile`: the package runtime; `run`: the inlined one). A class whose creation itself
fails is created inside each case, so its failure is that case's observation.

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/typename_keys.py

PINS: `typename_keys.pins.json`: rows that differ from CPython on main AND head alike (pre-existing, each with its
reason). `TYPENAME_KEYS_BOOTSTRAP=1` runs the rows unpinned.
"""
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

PINS = HERE / "typename_keys.pins.json"
LANES = ("compile", "run")
BOOTSTRAP = os.environ.get("TYPENAME_KEYS_BOOTSTRAP") == "1"
CONTROL = "zz_probe_control"
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_KEY_RE = re.compile(r"(?<![A-Za-z0-9_$])(__py[a-z0-9]+(?:_[a-z0-9]+)*__|__tpname__)(?![A-Za-z0-9_$])")
_PROP_RE = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)\b")


def _body(src: str, fn: str) -> str:
    i = src.index(f"export function {fn}(")
    return src[i: src.index("\n}\n", i)]


def keys() -> list:
    """The generated key axis (sorted), the control key last."""
    found = set()
    for p in sorted((REPO / "runtime" / "src").rglob("*.js")):
        if "node_modules" in p.parts or ".test." in p.name:
            continue
        found |= set(_KEY_RE.findall(p.read_text(encoding="utf-8")))
    rt = (REPO / "runtime" / "src" / "runtime.js").read_text(encoding="utf-8")
    for fn in ("__pyTypeName", "pyType"):
        code = "\n".join(l.split("//", 1)[0] for l in _body(rt, fn).splitlines())  # property reads, not comments
        found |= set(_PROP_RE.findall(code))
    found.add("__tpname__")
    import keyword
    out = sorted(k for k in found if _IDENT.match(k) and not keyword.iskeyword(k) and k != CONTROL)
    if len(out) < 20 or "__tpname__" not in out or "__name__" not in out:
        raise diffkit.DiffkitError(f"typename_keys: the key axis is implausibly small or lost a required key: {out}")
    return out + [CONTROL]


SETUP = r'''
def _x(f):
    try:
        v = f()
    except Exception as e:
        return ('raise', type(e).__name__, str(e))
    return ('value', repr(v) if type(v) in (str, int, bool, type(None)) else type(v).__name__)
'''

PLACEMENTS = {
    "cls_s": ("class", "'wrong'"),
    "cls_t": ("class", "True"),
    "inst_s": ("inst", "'wrong'"),
    "inst_t": ("inst", "True"),
    "decsub_s": ("decsub", "'wrong'"),
}

OBSERVE = {
    "add": "1 + {o}",
    "len": "len({o})",
    "miss": "{o}.missing",
    "sub": "{o}[0]",
    "iter": "iter({o})",
    "lt": "{o} < 1",
    "index": "[1][{o}]",
    "neg": "-{o}",
    "tname": "type({o}).__name__",
}


def _factory(fname: str, key: str, where: str, value: str) -> str:
    if where == "decsub":
        return f"def {fname}():\n    class MyDec(Decimal):\n        {key} = {value}\n    return MyDec('1.5')\n"
    if where == "class":
        return f"def {fname}():\n    class Example:\n        {key} = {value}\n    return Example()\n"
    return (f"def {fname}():\n    class Example:\n        def __init__(self):\n            self.{key} = {value}\n"
            f"    return Example()\n")


def _pins():
    if BOOTSTRAP or not PINS.is_file():
        return {}
    return json.loads(PINS.read_text(encoding="utf-8"))


def cases():
    pins = _pins()
    for cid in pins:
        if cid.startswith(f"tn.{CONTROL}."):
            raise diffkit.DiffkitError(f"typename_keys: the control key's row {cid} is pinned (it must equal CPython)")
    for ki, key in enumerate(keys()):
        setup = SETUP + "\n\nfrom decimal import Decimal\n\n\n"
        for pn, (where, value) in PLACEMENTS.items():
            setup += _factory(f"mk_{pn}", key, where, value) + "\n\n"
        for pn in PLACEMENTS:
            for on, ox in OBSERVE.items():
                cid = f"tn.{key}.{pn}.{on}"
                expr = ox.format(o=f"mk_{pn}()")
                yield diffkit.case(cid, f"_x(lambda: {expr})", setup=setup, lanes=LANES, group=f"typename_{ki:03d}",
                                   label=f"typename {key} {pn}: {expr}", pins=pins.get(cid, {}))
    # the registered tp_name itself: a Decimal (named `decimal.Decimal`, `_decimal.c:dec_spec`) through every reader
    for on, ox in OBSERVE.items():
        cid = f"tn.decimal.dec.{on}"
        expr = ox.format(o="Decimal('1.5')")
        yield diffkit.case(cid, f"_x(lambda: {expr})", setup=SETUP + "\nfrom decimal import Decimal\n", lanes=LANES,
                           group="typename_decimal", label=f"typename decimal: {expr}", pins=pins.get(cid, {}))
