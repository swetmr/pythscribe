"""Generated differential rows: which `__getattr__` hook an attribute read falls back to, and which exceptions it
falls back on.

    python3.14 tests/differential/gen_attr_hook_621.py

writes `corpus.d/attr_hook_621.json` and its entry in `corpus.d/MANIFEST.json`.

CPython decides both in the type slot and in the exception matcher:

* `Objects/typeobject.c:_Py_slot_tp_getattr_hook`: the hook is `_PyType_LookupRef(type(obj), "__getattr__")`, the
  TYPE's entry (an instance attribute named `__getattr__` never selects it), taken BEFORE the generic lookup runs
  and held until it is called (a hook the getter installs is not consulted by that read; one it deletes still is);
  `call_attribute` binds it by its descriptor (a function binds the instance, a staticmethod is its function, a
  classmethod binds the type) and calls it with the name;
* `Objects/object.c:_PyObject_GenericGetAttrWithDict(..., suppress=1)` clears an AttributeError a data descriptor
  raised, and nothing else; `Python/errors.c:PyErr_GivenExceptionMatches` decides "is an AttributeError" by
  `PyType_IsSubtype` of the exception's class -- a KeyError whose `name` attribute says "AttributeError" is a
  KeyError, for the fallback, for `getattr(o, n, d)` / `hasattr` (`PyObject_GetOptionalAttr`) and for `except`.

Axes: the hook placement (none, the class, an instance attribute, a base class, installed by the getter, removed by
the getter, a staticmethod, a classmethod, a class-body value: a module-level function, a lambda, a `property()`
and one without a getter, a `@property`-decorated hook, a hook and a property hook assigned to the class after the
class statement) x what the read raises (an AttributeError, its subclass, a KeyError, a
KeyError with `name` / `name` + `obj` metadata, an AttributeError with `name` metadata, a user exception with
`name` metadata, an AttributeError and a name-tagged KeyError raised by the stdlib's runtime copy, and a genuinely
missing name) x the payload (no argument, one, several) x the attribute name (an ordinary one, a dict-view method
name and a list method name, which the method-call forwarders take) x the operation (`o.n`, `getattr(o, n)`, `getattr(o, n, d)`, `hasattr`,
`self.n` in a method, the call `o.n()` and the starred call `o.n(*())` (the method-twin
dispatch), which `except` clause catches the read, and a class overriding
`__getattribute__`). Observed: the value, or the exception's type, its `args` (for an exception the row built),
`str()` and whether it is the very object raised (`is`); for the `except` operation, the clause.

Every row is executed here first: a program that fails in CPython is a generator bug. Rows that differ for a
reason outside this surface are pinned with `_xfail` from `generators/attr_hook_621.pins.json`.
"""
import json
import pathlib
import sys

PLACEMENTS = {
    "none": ("", "", ""),
    "class": ("    def __getattr__(self, name):\n        return 'class:' + name\n", "", ""),
    "instance": ("", "", "o.__getattr__ = lambda name: 'inst:' + name\n"),
    "inherited": ("", "B", ""),
    "installed": ("", "", ""),  # the getter installs a class hook before it raises
    "removed": ("    def __getattr__(self, name):\n        return 'class:' + name\n", "", ""),  # the getter deletes it
    "static": ("    @staticmethod\n    def __getattr__(name):\n        return 'static:' + name\n", "", ""),
    "classm": ("    @classmethod\n    def __getattr__(cls, name):\n        return 'cm:' + cls.__name__ + ':' + name\n",
               "", ""),
    # a class-body VALUE (a module-level function, a lambda) and a property: `call_attribute`'s `tp_descr_get`
    "classval": ("    __getattr__ = _hook\n", "", ""),
    "lambda": ("    __getattr__ = lambda self, name: 'lam:' + name\n", "", ""),
    "prop": ("    def _hg(self):\n        return lambda name: 'prop:' + name\n    __getattr__ = property(_hg)\n", "", ""),
    "propnoget": ("    __getattr__ = property()\n", "", ""),
    "propdeco": ("    @property\n    def __getattr__(self):\n        return lambda name: 'pd:' + name\n", "", ""),
    # assigned to the class object after the class statement
    "assigned": ("", "", "P.__getattr__ = lambda self, name: 'as:' + name\n"),
    "assignedprop": ("    def _ag(self):\n        return lambda name: 'ap:' + name\n", "", "P.__getattr__ = property(P._ag)\n"),
}
# (what the getter does to the class before it raises)
GETTER_PRE = {
    "installed": "        P.__getattr__ = lambda self, name: 'late:' + name\n",
    "removed": "        del P.__getattr__\n",
}

PAYLOADS = [("none", ""), ("one", "'sentinel'"), ("many", "'a', 2, None")]

# kind -> (an expression building the exception from the payload `{a}`, whether the payload axis applies)
EXCS = {
    "ae": ("AttributeError({a})", True),
    "aesub": ("AE({a})", True),
    "key": ("KeyError({a})", True),
    "keyname": ("_tag(KeyError({a}), 'AttributeError')", True),
    "keyobj": ("_tag(KeyError({a}), 'AttributeError', obj=True)", True),
    "aename": ("_tag(AttributeError({a}), 'KeyError')", True),
    "username": ("_tag(U({a}), 'AttributeError')", True),
    # raised by the stdlib (under `pyths run`, the materialized runtime copy, not the program's inlined one)
    "foreignae": ("_cap(lambda: bisect.insort((1, 2), 3))", False),
    "foreignkey": ("_tag(_cap(lambda: collections.OrderedDict().move_to_end('k')), 'AttributeError')", False),
    "missing": (None, False),  # no descriptor: the name is genuinely missing
}

NAMES = [("plain", "x"), ("twin", "keys"), ("meth", "append")]

OPS = [
    ("dot", "o.{n}"),
    ("getattr", "getattr(o, '{n}')"),
    ("getattr_dflt", "getattr(o, '{n}', 'dflt')"),
    ("hasattr", "hasattr(o, '{n}')"),
    ("self", "o.read()"),
    ("call", "o.{n}()"),
    ("callstar", "o.{n}(*())"),
    ("except", "_clause(lambda: o.{n})"),
]

PRELUDE = (
    "import bisect\n"
    "import collections\n"
    "class AE(AttributeError):\n"
    "    pass\n"
    "class U(Exception):\n"
    "    pass\n"
    "_last = [None]\n"
    "_built = [False]\n"
    "def _cap(f):\n"
    "    try:\n"
    "        f()\n"
    "    except BaseException as e:\n"
    "        return e\n"
    "    raise RuntimeError('no exception')\n"
    "def _hook(self, name):\n"
    "    return 'fn:' + name\n"
    "def _tag(e, name, obj=False):\n"
    "    e.name = name\n"
    "    if obj:\n"
    "        e.obj = _last\n"
    "    return e\n"
    "def _show(v):\n"
    "    if v is None or isinstance(v, (bool, int, str)):\n"
    "        return repr(v)\n"
    "    return 'obj:' + type(v).__name__\n"
    "def _obs(f):\n"
    "    _last[0] = None\n"
    "    try:\n"
    "        v = f()\n"
    "    except BaseException as e:\n"
    "        mine = e is _last[0]\n"
    "        if mine and _built[0]:\n"
    "            return ['raise', type(e).__name__, repr(e.args), str(e), mine]\n"
    "        return ['raise', type(e).__name__, mine]\n"
    "    return ['ok', _show(v)]\n"
    "def _clause(f):\n"
    "    try:\n"
    "        return ['ok', _show(f())]\n"
    "    except AttributeError as e:\n"
    "        return ['except AttributeError', type(e).__name__]\n"
    "    except LookupError as e:\n"
    "        return ['except LookupError', type(e).__name__]\n"
    "    except Exception as e:\n"
    "        return ['except Exception', type(e).__name__]\n"
)


def program(pid, kid, payload, n, getattribute=False):
    hook, base, after = PLACEMENTS[pid]
    build, built = EXCS[kid]
    out = PRELUDE
    if pid == "inherited":
        out += "class B:\n    def __getattr__(self, name):\n        return 'base:' + name\n"
    out += f"_built[0] = {built}\n"
    out += f"class P({base}):\n" + hook
    if build is not None:
        out += (f"    @property\n    def {n}(self):\n" + GETTER_PRE.get(pid, "")
                + f"        e = {build.format(a=payload)}\n        _last[0] = e\n        raise e\n")
    if getattribute:
        out += "    def __getattribute__(self, name):\n        return object.__getattribute__(self, name)\n"
    out += f"    def read(self):\n        return self.{n}\n"
    out += "o = P()\n" + after
    return out


def rows():
    for pid in PLACEMENTS:
        for kid, (_build, built) in EXCS.items():
            for pyid, payload in (PAYLOADS if built else [("fixed", "")]):
                for nid, n in NAMES:
                    setup = program(pid, kid, payload, n)
                    for oid, op in OPS:
                        # (`_clause` observes the clause itself; every other operation is observed by `_obs`)
                        expr = op.format(n=n) if oid == "except" else f"_obs(lambda: {op.format(n=n)})"
                        yield {"id": f"ah621__{pid}__{kid}__{pyid}__{nid}__{oid}", "_setup": setup, "expr": expr}
                    # the `__getattribute__` override (a compile-time refusal in this release: pinned loud)
                    yield {"id": f"ah621__{pid}__{kid}__{pyid}__{nid}__getattribute",
                           "_setup": program(pid, kid, payload, n, getattribute=True),
                           "expr": f"_obs(lambda: o.{n})"}


def main():
    here = pathlib.Path(__file__).parent
    pins_path = here / "generators" / "attr_hook_621.pins.json"
    pins = json.loads(pins_path.read_text(encoding="utf-8")) if pins_path.exists() else {"reasons": {}, "rows": {}}
    reasons = pins["reasons"]
    out = []
    for row in rows():
        ns = {"__name__": "__main__"}
        exec(row["_setup"], ns)  # a CPython error here is a generator bug
        got = eval(row["expr"], ns)
        assert isinstance(got, list) and (got[0] in ("ok", "raise") or got[0].startswith("except ")), row["id"]
        # (an observation must not collapse to the observer's own value: a list shown as 'obj:list' saw nothing)
        assert "obj:list" not in repr(got), row["id"]
        r = pins["rows"].get(row["id"])
        if r is not None:
            row["_xfail"] = reasons[r]
        out.append(row)
    ids = [r["id"] for r in out]
    assert len(set(ids)) == len(ids)
    stale = set(pins["rows"]) - set(ids)
    assert not stale, f"pins name rows the generator does not make: {sorted(stale)[:5]}"
    dest = here / "corpus.d" / "attr_hook_621.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    xfails = [r["id"] for r in out if "_xfail" in r]
    manifest_path = dest.with_name("MANIFEST.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["corpora"][dest.name] = {"rows": len(out), "skips": [], "xfails": xfails}
    manifest_path.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                             newline="\n")
    print(f"{len(out)} rows, {len(xfails)} xfail -> {dest} (python {sys.version.split()[0]})")


if __name__ == "__main__":
    main()
